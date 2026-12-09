#!/usr/bin/env python3
"""
NXDeck Linux Overlay (HUD flotante persistente con contador de FPS, atajo Select+Start y control con mando).
"""

import argparse
import os
import re
import select
import shutil
import signal
import struct
import subprocess
import threading
import time
import tkinter as tk


def _find_gamepad_events():
    devs = []
    by_id = "/dev/input/by-id"
    if os.path.isdir(by_id):
        try:
            for fn in sorted(os.listdir(by_id)):
                low = fn.lower()
                if "joystick" in low or "gamepad" in low:
                    p = os.path.realpath(os.path.join(by_id, fn))
                    if os.path.exists(p) and p not in devs:
                        devs.append(p)
        except OSError:
            pass
    try:
        with open("/proc/bus/input/devices", "r", encoding="utf-8", errors="replace") as f:
            blocks = f.read().split("\n\n")
        for blk in blocks:
            low = blk.lower()
            if any(k in low for k in ("gamepad", "joystick", "controller", "ipega", "shanwan", "sony", "playstation", "sixaxis", "dualshock")):
                for m in re.finditer(r"\bevent(\d+)\b", blk):
                    ep = f"/dev/input/event{m.group(1)}"
                    if os.path.exists(ep) and ep not in devs:
                        devs.append(ep)
    except OSError:
        pass
    return devs


class FpsMonitor:
    """Lee FPS de /tmp/nxdeck_fps si existe o estima desde DRM/vblank/interrupciones."""

    def __init__(self):
        self._fps = 0
        self._source = "panel"
        self._last_t = time.monotonic()
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def get_fps(self) -> int:
        return int(self._fps)

    def get_source(self) -> str:
        return self._source

    def _read_refresh_hz(self) -> int:
        try:
            for root, _, files in os.walk("/sys/class/drm"):
                if "modes" in files:
                    p = os.path.join(root, "modes")
                    with open(p, "r", encoding="utf-8", errors="replace") as f:
                        first = f.readline().strip()
                        m = re.search(r"@(\d+)", first)
                        if m:
                            return max(1, int(m.group(1)))
        except Exception:
            pass
        return 60

    def _read_drm_irq_count(self) -> int | None:
        try:
            total = 0
            found = False
            with open("/proc/interrupts", "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    low = line.lower()
                    if any(k in low for k in ("drm", "amdgpu", "i915", "nouveau", "vblank")):
                        nums = [int(x) for x in re.findall(r"\b\d+\b", line)]
                        if nums:
                            total += sum(nums)
                            found = True
            return total if found else None
        except Exception:
            return None

    def _loop(self):
        hz_base = self._read_refresh_hz()
        prev_irq = self._read_drm_irq_count()
        prev_irq_t = time.monotonic()
        self._fps = hz_base

        while not self._stop.is_set():
            time.sleep(0.5)
            now = time.monotonic()
            dt = now - self._last_t
            if dt >= 0.5:
                fps_val = None
                try:
                    if os.path.isfile("/tmp/nxdeck_fps"):
                        with open("/tmp/nxdeck_fps", "r", encoding="utf-8") as f:
                            raw = f.read().strip()
                            if raw:
                                fps_val = min(60, max(0, int(float(raw))))
                                self._source = "nxdeck_fps"
                except Exception:
                    pass

                if fps_val is None:
                    cur_irq = self._read_drm_irq_count()
                    irq_dt = now - prev_irq_t
                    if prev_irq is not None and cur_irq is not None and irq_dt > 0.25 and cur_irq >= prev_irq:
                        rate = (cur_irq - prev_irq) / irq_dt
                        if 5 <= rate <= 60:
                            fps_val = int(round(rate))
                            self._source = "drm_irq"
                    prev_irq = cur_irq
                    prev_irq_t = now

                if fps_val is None:
                    fps_val = min(60, hz_base)
                    self._source = f"panel {hz_base}Hz"

                self._fps = fps_val
                self._last_t = now


class GamepadOverlayWatcher:
    """Escucha Select+Start para abrir/cerrar y D-Pad/Stick/A/B para navegar el mini menú."""

    SELECT_CODES = {314, 158}
    START_CODES = {315, 163, 28}
    BTN_A = {304}
    BTN_B = {305}
    BTN_UP = {544}
    BTN_DOWN = {545}

    def __init__(self, on_toggle_menu, on_nav_up, on_nav_down, on_confirm, on_cancel):
        self._on_toggle_menu = on_toggle_menu
        self._on_nav_up = on_nav_up
        self._on_nav_down = on_nav_down
        self._on_confirm = on_confirm
        self._on_cancel = on_cancel
        self._stop = threading.Event()
        self._thread = None
        self._select_held = False
        self._start_held = False
        self._fired_in_hold = False
        self._last_fire = 0.0
        self._last_axis_nav = 0.0

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _emit_ui(self, fn):
        try:
            fn()
        except Exception:
            pass

    def _loop(self):
        fmt = "qqHHi"
        sz = struct.calcsize(fmt)
        while not self._stop.is_set():
            devs = _find_gamepad_events()
            fds = []
            for d in devs:
                try:
                    fd = os.open(d, os.O_RDONLY | os.O_NONBLOCK)
                    fds.append(fd)
                except OSError:
                    pass
            if not fds:
                time.sleep(1.5)
                continue
            try:
                deadline = time.monotonic() + 2.0
                while not self._stop.is_set() and time.monotonic() < deadline:
                    r, _, _ = select.select(fds, [], [], 0.2)
                    for fd in r:
                        try:
                            data = os.read(fd, sz * 16)
                        except OSError:
                            continue
                        for off in range(0, len(data) - len(data) % sz, sz):
                            _, _, etype, ecode, eval_ = struct.unpack(fmt, data[off:off + sz])
                            if etype == 1:  # EV_KEY
                                pressed = eval_ != 0
                                if ecode in self.SELECT_CODES:
                                    self._select_held = pressed
                                elif ecode in self.START_CODES:
                                    self._start_held = pressed

                                if not self._select_held or not self._start_held:
                                    self._fired_in_hold = False
                                elif not self._fired_in_hold:
                                    now = time.monotonic()
                                    if now - self._last_fire > 0.35:
                                        self._last_fire = now
                                        self._fired_in_hold = True
                                        self._emit_ui(self._on_toggle_menu)
                                        continue

                                if eval_ == 1 and not (self._select_held and self._start_held):
                                    if ecode in self.BTN_UP:
                                        self._emit_ui(self._on_nav_up)
                                    elif ecode in self.BTN_DOWN:
                                        self._emit_ui(self._on_nav_down)
                                    elif ecode in self.BTN_A:
                                        self._emit_ui(self._on_confirm)
                                    elif ecode in self.BTN_B:
                                        self._emit_ui(self._on_cancel)

                            elif etype == 3:  # EV_ABS
                                if ecode == 17:  # ABS_HAT0Y (-1 up, +1 down)
                                    if eval_ < 0:
                                        self._emit_ui(self._on_nav_up)
                                    elif eval_ > 0:
                                        self._emit_ui(self._on_nav_down)
                                elif ecode == 1:  # ABS_Y left stick
                                    now = time.monotonic()
                                    if now - self._last_axis_nav > 0.22:
                                        if eval_ < -16000:
                                            self._last_axis_nav = now
                                            self._emit_ui(self._on_nav_up)
                                        elif eval_ > 16000:
                                            self._last_axis_nav = now
                                            self._emit_ui(self._on_nav_down)
            finally:
                for fd in fds:
                    try:
                        os.close(fd)
                    except OSError:
                        pass


class NxDeckOverlayApp:
    def __init__(self, parent_pid: int | None = None):
        self.parent_pid = parent_pid
        self.root = tk.Tk()
        self.root.title("NXDeck Overlay")
        self.root.overrideredirect(True)
        try:
            self.root.attributes("-topmost", True)
        except Exception:
            pass
        self.root.configure(bg="#14171f")

        self._btn_x = 24
        self._btn_y = 24
        self._drag_start_x = 0
        self._drag_start_y = 0
        self._moved_during_drag = False
        self._menu_open = False
        self._closing = False
        self._menu_buttons = []
        self._focus_idx = 0

        self.fps_mon = FpsMonitor()
        self.fps_mon.start()

        self.pad_watcher = GamepadOverlayWatcher(
            on_toggle_menu=self._request_toggle_menu,
            on_nav_up=self._request_nav_up,
            on_nav_down=self._request_nav_down,
            on_confirm=self._request_confirm,
            on_cancel=self._request_cancel,
        )
        self.pad_watcher.start()

        self._build_ui()
        self._position_button_only()
        self._schedule_ticks()

    def _build_ui(self):
        self.main_frame = tk.Frame(self.root, bg="#14171f", highlightbackground="#0ab9e6", highlightthickness=2)
        self.main_frame.pack(fill="both", expand=True)

        top_row = tk.Frame(self.main_frame, bg="#14171f")
        top_row.pack(fill="x", padx=4, pady=4)

        self.btn_home = tk.Button(
            top_row,
            text="⌂",
            font=("Sans", 13, "bold"),
            bg="#0ab9e6",
            fg="#ffffff",
            activebackground="#35cbff",
            activeforeground="#ffffff",
            relief="flat",
            width=3,
            command=self._on_home_btn_click,
        )
        self.btn_home.pack(side="left")
        self.btn_home.bind("<ButtonPress-1>", self._start_drag, add="+")
        self.btn_home.bind("<B1-Motion>", self._do_drag, add="+")
        self.btn_home.bind("<ButtonRelease-1>", self._end_drag, add="+")

        self.lbl_fps_badge = tk.Label(
            top_row,
            text="FPS: --",
            font=("Monospace", 10, "bold"),
            bg="#1e2430",
            fg="#00e676",
            padx=6,
            pady=2,
        )
        self.lbl_fps_badge.pack(side="left", padx=(6, 0))

        self.menu_panel = tk.Frame(self.main_frame, bg="#1b202c", padx=8, pady=8)

        self.lbl_clock = tk.Label(
            self.menu_panel,
            text="--:--",
            font=("Sans", 12, "bold"),
            bg="#1b202c",
            fg="#ffffff",
        )
        self.lbl_clock.pack(anchor="w")

        self.lbl_fps_detail = tk.Label(
            self.menu_panel,
            text="FPS: --",
            font=("Monospace", 10, "bold"),
            bg="#1b202c",
            fg="#00e676",
        )
        self.lbl_fps_detail.pack(anchor="w", pady=(2, 6))

        btn_vol_up = tk.Button(
            self.menu_panel, text="Volumen +", bg="#2a3142", fg="#ffffff",
            relief="flat", command=lambda: self._run_cmd(["pactl", "set-sink-volume", "@DEFAULT_SINK@", "+5%"])
        )
        btn_vol_up.pack(fill="x", pady=2)

        btn_vol_dn = tk.Button(
            self.menu_panel, text="Volumen -", bg="#2a3142", fg="#ffffff",
            relief="flat", command=lambda: self._run_cmd(["pactl", "set-sink-volume", "@DEFAULT_SINK@", "-5%"])
        )
        btn_vol_dn.pack(fill="x", pady=2)

        btn_back = tk.Button(
            self.menu_panel, text="Volver a NXDeck", bg="#0ab9e6", fg="#ffffff",
            relief="flat", font=("Sans", 10, "bold"), command=self._focus_nxdeck
        )
        btn_back.pack(fill="x", pady=(6, 2))

        btn_close = tk.Button(
            self.menu_panel, text="Ocultar / Cerrar", bg="#3b2329", fg="#ffb3b3",
            relief="flat", command=self.quit_overlay
        )
        btn_close.pack(fill="x", pady=2)

        self._menu_buttons = [btn_vol_up, btn_vol_dn, btn_back, btn_close]
        self._update_menu_focus_visual()

    def _update_menu_focus_visual(self):
        for idx, b in enumerate(self._menu_buttons):
            if idx == self._focus_idx:
                b.config(highlightbackground="#4ee2ff", highlightcolor="#4ee2ff", highlightthickness=2, bg="#0b7fa0")
            else:
                default_bg = "#3b2329" if idx == len(self._menu_buttons) - 1 else "#2a3142"
                b.config(highlightthickness=0, bg=default_bg)

    def _run_cmd(self, cmd):
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

    def _focus_nxdeck(self):
        if self.parent_pid and self.parent_pid > 0:
            try:
                os.kill(self.parent_pid, signal.SIGUSR1)
            except ProcessLookupError:
                pass
            except Exception:
                pass
        # Intentos de traer ventana al frente en X11 / KDE / Wayland
        for cmd in (
            ["wmctrl", "-a", "NXDeck"],
            ["xdotool", "search", "--name", "NXDeck", "windowactivate"],
        ):
            if shutil.which(cmd[0]):
                self._run_cmd(cmd)
                break
        if shutil.which("kdotool"):
            self._run_cmd(["kdotool", "search", "--name", "NXDeck", "windowactivate"])
        self._position_button_only()

    def _start_drag(self, event):
        self._drag_start_x = event.x_root - self._btn_x
        self._drag_start_y = event.y_root - self._btn_y
        self._moved_during_drag = False

    def _do_drag(self, event):
        nx = event.x_root - self._drag_start_x
        ny = event.y_root - self._drag_start_y
        if abs(nx - self._btn_x) > 4 or abs(ny - self._btn_y) > 4:
            self._moved_during_drag = True
        self._btn_x = max(0, nx)
        self._btn_y = max(0, ny)
        self.root.geometry(f"+{self._btn_x}+{self._btn_y}")

    def _end_drag(self, event):
        pass

    def _on_home_btn_click(self):
        if self._moved_during_drag:
            self._moved_during_drag = False
            return
        self.toggle_menu()

    def _request_toggle_menu(self):
        try:
            self.root.after(0, self.toggle_menu)
        except Exception:
            pass

    def _request_nav_up(self):
        def _do():
            if self._menu_open and self._menu_buttons:
                self._focus_idx = (self._focus_idx - 1) % len(self._menu_buttons)
                self._update_menu_focus_visual()
        try:
            self.root.after(0, _do)
        except Exception:
            pass

    def _request_nav_down(self):
        def _do():
            if self._menu_open and self._menu_buttons:
                self._focus_idx = (self._focus_idx + 1) % len(self._menu_buttons)
                self._update_menu_focus_visual()
        try:
            self.root.after(0, _do)
        except Exception:
            pass

    def _request_confirm(self):
        def _do():
            if self._menu_open and self._menu_buttons:
                btn = self._menu_buttons[self._focus_idx]
                btn.invoke()
        try:
            self.root.after(0, _do)
        except Exception:
            pass

    def _request_cancel(self):
        def _do():
            if self._menu_open:
                self._position_button_only()
        try:
            self.root.after(0, _do)
        except Exception:
            pass

    def _position_button_only(self):
        self._menu_open = False
        self.menu_panel.pack_forget()
        self.root.update_idletasks()
        self.root.geometry(f"+{self._btn_x}+{self._btn_y}")
        try:
            self.root.attributes("-topmost", True)
            self.root.lift()
        except Exception:
            pass

    def toggle_menu(self):
        if self._closing:
            return
        if self._menu_open:
            self._position_button_only()
        else:
            self._menu_open = True
            self._focus_idx = 0
            self._update_menu_focus_visual()
            self.menu_panel.pack(fill="both", expand=True)
            self.root.update_idletasks()
            self.root.geometry(f"+{self._btn_x}+{self._btn_y}")
            try:
                self.root.attributes("-topmost", True)
                self.root.lift()
            except Exception:
                pass

    def _schedule_ticks(self):
        def _tick():
            if self._closing:
                return
            fps = self.fps_mon.get_fps()
            src = self.fps_mon.get_source()
            self.lbl_fps_badge.config(text=f"FPS: {fps}")
            self.lbl_fps_detail.config(text=f"FPS: {fps} ({src})")
            self.lbl_clock.config(text=time.strftime("%H:%M:%S"))
            try:
                self.root.attributes("-topmost", True)
            except Exception:
                pass
            self.root.after(400, _tick)

        self.root.after(100, _tick)

    def quit_overlay(self):
        self._closing = True
        self.fps_mon.stop()
        self.pad_watcher.stop()
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self):
        try:
            self.root.mainloop()
        finally:
            self.fps_mon.stop()
            self.pad_watcher.stop()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--parent", type=int, default=0)
    args = parser.parse_args()
    app = NxDeckOverlayApp(parent_pid=args.parent)
    app.run()


if __name__ == "__main__":
    main()
