"""
NXDeck / Qlaunch UI — Launcher Android / Multiplataforma
Código completo, integrado y corregido (main.py).
"""

import datetime
import subprocess
import os
import platform
import webbrowser
import math
import shutil
import json
import urllib.request
import urllib.error
import threading
import time
import signal
import sys

try:
    import linux_platform as _lp
except Exception:
    _lp = None

from kivy.config import Config
Config.set("graphics", "maxfps", "60")
Config.set("input", "mouse", "mouse,multitouch_on_demand")

from kivy.app import App
from kivy.uix.screenmanager import ScreenManager, Screen, FadeTransition
from kivy.uix.floatlayout import FloatLayout
from kivy.uix.scrollview import ScrollView
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.widget import Widget
from kivy.uix.button import Button
from kivy.uix.checkbox import CheckBox
from kivy.uix.slider import Slider
from kivy.uix.textinput import TextInput
from kivy.core.window import Window
from kivy.core.image import Image as CoreImage
from kivy.core.audio import SoundLoader
from kivy.clock import Clock
from kivy.animation import Animation
from kivy.graphics import (
    Color, RoundedRectangle, Rectangle, Line,
    Ellipse, Triangle
)
from kivy.properties import NumericProperty, BooleanProperty
from kivy.utils import get_color_from_hex
from kivy.metrics import dp
from kivy.uix.behaviors import ButtonBehavior

# En Android platform.system() devuelve "Linux", asi que hay que detectarlo aparte
try:
    from kivy.utils import platform as _kivy_platform
except Exception:
    _kivy_platform = ""
IS_ANDROID = (
    _kivy_platform == "android"
    or "ANDROID_ARGUMENT" in os.environ
    or "ANDROID_PRIVATE" in os.environ
    or "ANDROID_STORAGE" in os.environ
)
IS_PC = (not IS_ANDROID) and platform.system() in ("Windows", "Darwin", "Linux")

if IS_PC:
    Window.fullscreen = "auto"
    Window.borderless = True

APP_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_DIR = os.path.join(APP_DIR, "assets", "icons")
_ICON_TEX_CACHE = {}
_ANDROID_PKG_TEX_CACHE = {}

CURRENT_VERSION = "0.5.0"  # el workflow la reemplaza con el tag al publicar (vX.Y.Z)
# Texto que se muestra en Ajustes > Acerca de. Cambialo en cada version.
WHATS_NEW = "Novedades: prueba de actualización OTA. Si ves este texto, la actualización funcionó."
GITHUB_OWNER = "juanpablosala22-spec"
GITHUB_REPO = "NXDECK-1.0.0.0.1"


def _get_app_config():
    try:
        app = App.get_running_app()
        if app and hasattr(app, "config_data"):
            return app.config_data or {}
    except Exception:
        pass
    return {}


_SOUND_CACHE = {}

def play_sound(filename):
    cfg = _get_app_config()
    if not cfg.get("sound_enabled", True):
        return
    try:
        if filename not in _SOUND_CACHE:
            p = os.path.join(APP_DIR, "assets", "sounds", filename)
            if os.path.exists(p):
                snd = SoundLoader.load(p)
                if snd:
                    _SOUND_CACHE[filename] = snd
        snd = _SOUND_CACHE.get(filename)
        if snd:
            snd.stop()
            snd.play()
    except Exception:
        pass


def is_pc_mode():
    cfg = _get_app_config()
    force = (cfg.get("force_mode") or "auto").lower()
    if force == "pc":
        return True
    if force in ("android", "celular", "mobile"):
        return False
    return IS_PC


def is_linux_desktop():
    return bool(is_pc_mode() and platform.system() == "Linux" and _lp is not None)


_LINUX_PAD_STATE = {
    "stop": None,
    "thread": None,
    "hat": [0, 0],
}


def _linux_dispatch_key(kivy_key, pressed):
    def _ui(dt):
        try:
            app = App.get_running_app()
            cur = app.root.current if (app and app.root) else ""
            if pressed:
                Window.dispatch("on_key_down", kivy_key, 0, "", [])
            else:
                Window.dispatch("on_key_up", kivy_key, 0)
        except Exception:
            pass
    Clock.schedule_once(_ui, 0)


def _linux_dispatch_axis(axisid, val):
    def _ui(dt):
        try:
            Window.dispatch("on_joy_axis", 0, axisid, float(val))
        except Exception:
            pass
    Clock.schedule_once(_ui, 0)


def _linux_dispatch_hat(hx, hy):
    def _ui(dt):
        try:
            Window.dispatch("on_joy_hat", 0, 0, (int(hx), int(hy)))
        except Exception:
            pass
    Clock.schedule_once(_ui, 0)


def _find_linux_input_devices():
    devs = []
    # Prefer /dev/input/by-id/*event-joystick or /dev/input/js0
    by_id = "/dev/input/by-id"
    if os.path.isdir(by_id):
        try:
            for fn in sorted(os.listdir(by_id)):
                if "joystick" in fn.lower() or "gamepad" in fn.lower():
                    p = os.path.realpath(os.path.join(by_id, fn))
                    if os.path.exists(p) and p not in devs:
                        devs.append(p)
        except OSError:
            pass
    # Also parse /proc/bus/input/devices for gamepad/joystick handlers
    try:
        with open("/proc/bus/input/devices", "r", encoding="utf-8", errors="replace") as f:
            blocks = f.read().split("\n\n")
        for blk in blocks:
            low = blk.lower()
            if any(k in low for k in ("gamepad", "joystick", "controller", "ipega", "shanwan", "sony")):
                for m in __import__("re").finditer(r"\bevent(\d+)\b", blk):
                    ep = f"/dev/input/event{m.group(1)}"
                    if os.path.exists(ep) and ep not in devs:
                        devs.append(ep)
    except OSError:
        pass
    if os.path.exists("/dev/input/js0") and "/dev/input/js0" not in devs:
        devs.append("/dev/input/js0")
    return devs


def _read_evdev_loop(path, stop_ev):
    import struct
    # struct input_event on 64-bit Linux: timeval (16 bytes: sec, usec) + type (H) + code (H) + value (i) = 24 bytes
    fmt_64 = "qqHHi"
    sz_64 = struct.calcsize(fmt_64)
    # Common Linux input event codes (EV_KEY=1, EV_ABS=3)
    BTN_MAP = {
        304: 0,     # BTN_SOUTH / A
        305: 1,     # BTN_EAST / B
        307: 2,     # BTN_NORTH / X
        308: 3,     # BTN_WEST / Y
        310: 4,     # BTN_TL / LB
        311: 5,     # BTN_TR / RB
        312: 6,     # BTN_TL2 / LT
        313: 7,     # BTN_TR2 / RT
        314: 8,     # BTN_SELECT
        315: 9,     # BTN_START
        316: 9,     # BTN_MODE / HOME
        317: 10,    # BTN_THUMBL
        318: 11,    # BTN_THUMBR
        544: 12,    # BTN_DPAD_UP
        545: 13,    # BTN_DPAD_DOWN
        546: 14,    # BTN_DPAD_LEFT
        547: 15,    # BTN_DPAD_RIGHT
    }
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return
    try:
        import select
        while not stop_ev.is_set():
            r, _, _ = select.select([fd], [], [], 0.25)
            if not r:
                continue
            try:
                data = os.read(fd, sz_64 * 16)
            except BlockingIOError:
                continue
            except OSError:
                break
            if not data:
                break
            for off in range(0, len(data) - len(data) % sz_64, sz_64):
                _, _, etype, ecode, eval_ = struct.unpack(fmt_64, data[off:off + sz_64])
                if etype == 1:  # EV_KEY
                    bid = BTN_MAP.get(ecode)
                    if bid is not None:
                        if eval_ == 1:
                            _linux_dispatch_key(0, True)
                            def _bdown(dt, b=bid):
                                try:
                                    Window.dispatch("on_joy_button_down", 0, b)
                                except Exception:
                                    pass
                            Clock.schedule_once(_bdown, 0)
                        elif eval_ == 0:
                            def _bup(dt, b=bid):
                                try:
                                    Window.dispatch("on_joy_button_up", 0, b)
                                except Exception:
                                    pass
                            Clock.schedule_once(_bup, 0)
                elif etype == 3:  # EV_ABS
                    if ecode in (0, 1, 2, 3):
                        # normalize roughly from [-32768..32767] or [0..255]
                        if eval_ > 255 or eval_ < -255:
                            norm = max(-1.0, min(1.0, eval_ / 32768.0))
                        else:
                            norm = max(-1.0, min(1.0, (eval_ - 127.5) / 127.5))
                        if abs(norm) < 0.08:
                            norm = 0.0
                        _linux_dispatch_axis(ecode, norm)
                    elif ecode == 16:  # ABS_HAT0X
                        _LINUX_PAD_STATE["hat"][0] = -1 if eval_ < 0 else (1 if eval_ > 0 else 0)
                        _linux_dispatch_hat(_LINUX_PAD_STATE["hat"][0], _LINUX_PAD_STATE["hat"][1])
                    elif ecode == 17:  # ABS_HAT0Y
                        # Linux HAT0Y: -1 is up, +1 is down; Kivy hat y: +1 is up, -1 is down
                        _LINUX_PAD_STATE["hat"][1] = 1 if eval_ < 0 else (-1 if eval_ > 0 else 0)
                        _linux_dispatch_hat(_LINUX_PAD_STATE["hat"][0], _LINUX_PAD_STATE["hat"][1])
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def start_linux_controller_fallback():
    if not is_linux_desktop():
        return
    if _LINUX_PAD_STATE["thread"] and _LINUX_PAD_STATE["thread"].is_alive():
        return
    devs = [d for d in _find_linux_input_devices() if "/event" in d]
    if not devs:
        return
    stop_ev = threading.Event()
    _LINUX_PAD_STATE["stop"] = stop_ev
    th = threading.Thread(target=_read_evdev_loop, args=(devs[0], stop_ev), daemon=True)
    _LINUX_PAD_STATE["thread"] = th
    th.start()


def stop_linux_controller_fallback():
    ev = _LINUX_PAD_STATE.get("stop")
    if ev:
        ev.set()
    _LINUX_PAD_STATE["stop"] = None
    _LINUX_PAD_STATE["thread"] = None



def _linux_cover_for(data):
    if not isinstance(data, dict):
        return None
    linfo = data.get("linux")
    if not isinstance(linfo, dict):
        return None
    if linfo.get("kind") == "rom":
        try:
            cov = _lp.find_cover(linfo)
            if cov and os.path.isfile(cov):
                return cov
        except Exception:
            pass
    elif linfo.get("kind") == "app":
        ic = linfo.get("icon")
        if ic and os.path.isfile(ic):
            return ic
    return None



# ── Paleta Qlaunch Horizon OS ────────────────────────────────────────────────
BG          = get_color_from_hex("#ebebeb")
SURFACE     = get_color_from_hex("#ffffff")
CARD_BG     = get_color_from_hex("#ffffff")
DIVIDER     = get_color_from_hex("#cdcdcd")
TEXT_MAIN   = get_color_from_hex("#2d2d2d")
TEXT_SUB    = get_color_from_hex("#6e6e6e")
SEL_CYAN    = get_color_from_hex("#0ab9e6")
SEL_PULSE   = get_color_from_hex("#4ee2ff")
NRED        = get_color_from_hex("#e60012")
NBLU        = get_color_from_hex("#0ab9e6")
NYLW        = get_color_from_hex("#ffcc00")
NGRN        = get_color_from_hex("#00c851")
NORG        = get_color_from_hex("#ff6600")
WHITE       = (1, 1, 1, 1)
BLACK       = (0, 0, 0, 1)


def apply_theme_from_config():
    cfg = _get_app_config()
    dark_mode = bool(cfg.get("dark_mode", False))

    global BG, SURFACE, CARD_BG, DIVIDER, TEXT_MAIN, TEXT_SUB, SEL_CYAN, SEL_PULSE

    if not dark_mode:
        BG        = get_color_from_hex("#ebebeb")
        SURFACE   = get_color_from_hex("#ffffff")
        CARD_BG   = get_color_from_hex("#ffffff")
        DIVIDER   = get_color_from_hex("#cccccc")
        TEXT_MAIN = get_color_from_hex("#2d2d2d")
        TEXT_SUB  = get_color_from_hex("#6e6e6e")
        SEL_CYAN  = get_color_from_hex("#0ab9e6")
        SEL_PULSE = get_color_from_hex("#5ce6ff")
    else:
        BG        = get_color_from_hex("#2d2d2d")
        SURFACE   = get_color_from_hex("#383838")
        CARD_BG   = get_color_from_hex("#1f1f1f")
        DIVIDER   = get_color_from_hex("#4d4d4d")
        TEXT_MAIN = get_color_from_hex("#ffffff")
        TEXT_SUB  = get_color_from_hex("#b0b0b0")
        SEL_CYAN  = get_color_from_hex("#14d4ff")
        SEL_PULSE = get_color_from_hex("#80ecff")

    try:
        Window.clearcolor = BG
    except Exception:
        pass


# ─────────────────────────────────────────────────────────────────────────────
# UTILIDADES NATIVAS (ANDROID + CLIMA + ACTUALIZACIONES OTA)
# ─────────────────────────────────────────────────────────────────────────────

def _icon_texture(name):
    if not name:
        return None
    if name in _ICON_TEX_CACHE:
        return _ICON_TEX_CACHE[name]
    try:
        for ext in (".png", ".jpg", ".jpeg"):
            p = os.path.join(ICON_DIR, f"{name}{ext}")
            if os.path.exists(p):
                tex = CoreImage(p).texture
                _ICON_TEX_CACHE[name] = tex
                return tex
    except Exception:
        pass
    _ICON_TEX_CACHE[name] = None
    return None


def _android_package_texture(pkg_name):
    if not pkg_name:
        return None
    base_pkg = pkg_name.split("/", 1)[0]
    if base_pkg in _ANDROID_PKG_TEX_CACHE:
        return _ANDROID_PKG_TEX_CACHE[base_pkg]

    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Bitmap = autoclass("android.graphics.Bitmap")
        BitmapConfig = autoclass("android.graphics.Bitmap$Config")
        Canvas = autoclass("android.graphics.Canvas")
        ByteArrayOutputStream = autoclass("java.io.ByteArrayOutputStream")
        CompressFormat = autoclass("android.graphics.Bitmap$CompressFormat")

        context = PythonActivity.mActivity
        pm = context.getPackageManager()
        drawable = pm.getApplicationIcon(base_pkg)

        size = 192
        bmp = Bitmap.createBitmap(size, size, BitmapConfig.ARGB_8888)
        canvas = Canvas(bmp)
        drawable.setBounds(0, 0, size, size)
        drawable.draw(canvas)

        stream = ByteArrayOutputStream()
        bmp.compress(CompressFormat.PNG, 100, stream)
        byte_arr = bytes(stream.toByteArray())

        from io import BytesIO
        im = CoreImage(BytesIO(byte_arr), ext="png")
        _ANDROID_PKG_TEX_CACHE[base_pkg] = im.texture
        return im.texture
    except Exception:
        _ANDROID_PKG_TEX_CACHE[base_pkg] = None
        return None


def get_battery_info():
    if is_linux_desktop():
        b = _lp.get_battery()
        if b is not None:
            return b
        return 100, True
    if IS_PC:
        return 85, True
    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Intent = autoclass("android.content.Intent")
        IntentFilter = autoclass("android.content.IntentFilter")

        context = PythonActivity.mActivity
        ifilter = IntentFilter(Intent.ACTION_BATTERY_CHANGED)
        bat_intent = context.registerReceiver(None, ifilter)
        level = bat_intent.getIntExtra("level", -1)
        scale = bat_intent.getIntExtra("scale", -1)
        status = bat_intent.getIntExtra("status", -1)
        BatteryManager = autoclass("android.os.BatteryManager")
        is_charging = (status == BatteryManager.BATTERY_STATUS_CHARGING or status == BatteryManager.BATTERY_STATUS_FULL)

        if level >= 0 and scale > 0:
            pct = int((level / float(scale)) * 100)
            return pct, is_charging
    except Exception:
        pass
    return 100, False


def fetch_weather_data(callback):
    def worker():
        try:
            url = "https://api.open-meteo.com/v1/forecast?latitude=-31.5374&longitude=-68.5364&current_weather=true"
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=6, context=_ssl_context()) as resp:
                data = json.loads(resp.read().decode())
                cw = data.get("current_weather", {})
                temp = cw.get("temperature", 22)
                code = cw.get("weathercode", 0)
                icon = "☀️" if code == 0 else ("⛅" if code in [1, 2, 3] else ("🌧️" if code >= 50 else "🌤️"))
                res = f"{icon} {int(temp)}°C"
                Clock.schedule_once(lambda dt: callback(res), 0)
        except Exception:
            Clock.schedule_once(lambda dt: callback("⛅ 22°C"), 0)

    threading.Thread(target=worker, daemon=True).start()


# Apps conocidas: se prueban una a una si los metodos de escaneo general no devuelven nada
KNOWN_APPS = [
    ("com.google.android.youtube", "YouTube"),
    ("com.netflix.mediaclient", "Netflix"),
    ("com.spotify.music", "Spotify"),
    ("com.android.chrome", "Chrome"),
    ("org.mozilla.firefox", "Firefox"),
    ("com.disney.disneyplus", "Disney+"),
    ("com.amazon.avod.thirdpartyclient", "Prime Video"),
    ("tv.twitch.android.app", "Twitch"),
    ("com.discord", "Discord"),
    ("com.whatsapp", "WhatsApp"),
    ("com.google.android.apps.youtube.music", "YouTube Music"),
    ("com.microsoft.xboxone.smartglass", "Xbox"),
    ("com.limelight", "Moonlight"),
    ("com.valvesoftware.steamlink", "Steam Link"),
    ("com.playstation.remoteplay", "PS Remote Play"),
    ("com.retroarch", "RetroArch"),
    ("com.retroarch.aarch64", "RetroArch (64 bits)"),
    ("org.dolphinemu.dolphinemu", "Dolphin"),
    ("org.ppsspp.ppsspp", "PPSSPP"),
    ("xyz.aethersx2.android", "AetherSX2"),
    ("com.winlator", "Winlator"),
    ("com.android.vending", "Play Store"),
]


def _pkg_base(p):
    return str(p or "").split("/", 1)[0]


def _make_app_entry(pkg, label, activity=""):
    return {
        "name": label or pkg,
        "icon": "android_app",
        "color": [0.12, 0.36, 0.78, 1],
        "pkg": f"{pkg}/{activity}" if activity else pkg,
        "pc": None,
        "imported": True,
    }


def scan_installed_apps():
    """Devuelve (apps, diag). Prueba 3 estrategias; diag explica que paso en cada una."""
    apps, diag = [], []
    if IS_PC:
        return apps, ["IS_PC=True (modo PC)"]

    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Intent = autoclass("android.content.Intent")
        context = PythonActivity.mActivity
        pm = context.getPackageManager()
        my_pkg = str(context.getPackageName())
        try:
            diag.append("API " + str(autoclass("android.os.Build$VERSION").SDK_INT))
        except Exception:
            pass
    except Exception as e:
        return apps, [f"init: {e}"]

    seen = set()

    def add(pkg, label, activity=""):
        if not pkg or pkg == my_pkg or pkg in seen:
            return
        seen.add(pkg)
        apps.append(_make_app_entry(pkg, label, activity))

    # A: todas las actividades con categoria LAUNCHER
    try:
        intent = Intent(Intent.ACTION_MAIN)
        intent.addCategory(Intent.CATEGORY_LAUNCHER)
        lst = pm.queryIntentActivities(intent, 0)
        n = lst.size() if lst is not None else 0
        diag.append(f"A:{n}")
        errs = 0
        for i in range(n):
            try:
                ri = lst.get(i)
                ai = ri.activityInfo
                pkg = str(ai.packageName)
                act = str(ai.name) if ai.name else ""
                try:
                    label = str(ri.loadLabel(pm).toString())
                except Exception:
                    label = pkg
                add(pkg, label, act)
            except Exception as e:
                errs += 1
                if errs == 1:
                    diag.append(f"A item: {e}")
    except Exception as e:
        diag.append(f"A fallo: {e}")

    # B: todos los paquetes instalados que tengan intent de lanzamiento
    if not apps:
        try:
            infos = pm.getInstalledApplications(0)
            n = infos.size() if infos is not None else 0
            diag.append(f"B:{n}")
            errs = 0
            for i in range(n):
                try:
                    ai = infos.get(i)
                    pkg = str(ai.packageName)
                    if pm.getLaunchIntentForPackage(pkg) is None:
                        continue
                    add(pkg, str(pm.getApplicationLabel(ai).toString()))
                except Exception as e:
                    errs += 1
                    if errs == 1:
                        diag.append(f"B item: {e}")
        except Exception as e:
            diag.append(f"B fallo: {e}")

    # C: catalogo de apps conocidas
    if not apps:
        found = 0
        for pkg, name in KNOWN_APPS:
            try:
                if pm.getLaunchIntentForPackage(pkg) is not None:
                    add(pkg, name)
                    found += 1
            except Exception:
                pass
        diag.append(f"C:{found}")

    apps.sort(key=lambda x: x["name"].lower())
    return apps, diag


def get_installed_android_apps():
    apps, _ = scan_installed_apps()
    return apps


def resolve_package_entry(pkg):
    """Valida un paquete escrito a mano. Devuelve (entrada, error)."""
    pkg = _pkg_base(str(pkg).strip())
    if not pkg or "." not in pkg:
        return None, "Escribi el nombre del paquete (ej: com.limelight)"
    if IS_PC:
        return _make_app_entry(pkg, pkg), None
    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        pm = PythonActivity.mActivity.getPackageManager()
        if pm.getLaunchIntentForPackage(pkg) is None:
            return None, f"'{pkg}' no esta instalada o no se puede abrir"
        try:
            label = str(pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0)).toString())
        except Exception:
            label = pkg
        return _make_app_entry(pkg, label), None
    except Exception as e:
        return None, f"Error: {e}"


_OVERLAY_PENDING = {"v": False}
OVERLAY_SERVICE_CLASS = "org.nxdeck.nxdeck.ServiceOverlay"


def _overlay_start_service():
    from jnius import autoclass
    PythonActivity = autoclass("org.kivy.android.PythonActivity")
    ServiceOverlay = autoclass(OVERLAY_SERVICE_CLASS)
    ServiceOverlay.start(PythonActivity.mActivity, "")


_LINUX_OVERLAY_PROC = {"proc": None}


def _start_linux_overlay():
    overlay_script = os.path.join(APP_DIR, "overlay_linux.py")
    if not os.path.isfile(overlay_script):
        print("No se encontró overlay_linux.py en", APP_DIR)
        return
    proc = _LINUX_OVERLAY_PROC.get("proc")
    if proc is not None and proc.poll() is None:
        return
    # En un bundle PyInstaller, sys.executable es NXDeck y no puede ejecutar
    # directamente un .py. El overlay se lanza con Python del sistema.
    python_cmd = "python3" if getattr(sys, "frozen", False) else sys.executable
    cmd = [python_cmd, overlay_script, "--parent", str(os.getpid())]
    _LINUX_OVERLAY_PROC["proc"] = subprocess.Popen(cmd, start_new_session=True)


def request_and_start_overlay():
    """Pide el permiso de superposicion si falta; si ya esta, arranca el servicio."""
    if is_linux_desktop():
        try:
            _start_linux_overlay()
        except Exception as e:
            print(f"Error al iniciar el overlay de Linux: {e}")
        return
    if IS_PC:
        print("El menú flotante overlay solo funciona en Android.")
        return
    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Settings = autoclass("android.provider.Settings")
        Uri = autoclass("android.net.Uri")
        Intent = autoclass("android.content.Intent")
        context = PythonActivity.mActivity

        # Android 13+: sin este permiso la notificacion del servicio no se muestra
        try:
            from android.permissions import request_permissions
            request_permissions(["android.permission.POST_NOTIFICATIONS"])
        except Exception:
            pass

        if not Settings.canDrawOverlays(context):
            _OVERLAY_PENDING["v"] = True  # al volver de Ajustes se arranca solo (on_resume)
            intent = Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                            Uri.parse("package:" + context.getPackageName()))
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(intent)
        else:
            _OVERLAY_PENDING["v"] = False
            _overlay_start_service()
    except Exception as e:
        print(f"Error al iniciar el overlay: {e}")


def resume_overlay_if_pending():
    if IS_PC or not _OVERLAY_PENDING["v"]:
        return
    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Settings = autoclass("android.provider.Settings")
        if Settings.canDrawOverlays(PythonActivity.mActivity):
            _OVERLAY_PENDING["v"] = False
            _overlay_start_service()
    except Exception as e:
        print(f"Error al reanudar el overlay: {e}")


def stop_overlay():
    if is_linux_desktop():
        proc = _LINUX_OVERLAY_PROC.get("proc")
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        _LINUX_OVERLAY_PROC["proc"] = None
        return
    if IS_PC:
        return
    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        ServiceOverlay = autoclass(OVERLAY_SERVICE_CLASS)
        ServiceOverlay.stop(PythonActivity.mActivity)
    except Exception as e:
        print(f"Error al detener el overlay: {e}")


def read_overlay_log():
    if IS_PC:
        return "Solo disponible en Android."
    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        path = str(PythonActivity.mActivity.getFilesDir().getAbsolutePath()) + "/overlay_log.txt"
        if not os.path.exists(path):
            return "Sin registro todavía: el servicio nunca arrancó (revisá permisos / que el APK incluya el servicio)."
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            txt = f.read().strip()
        return txt[-1500:] or "El registro está vacío."
    except Exception as e:
        return f"No se pudo leer el registro: {e}"


def request_write_settings():
    """Permiso para que el menu flotante pueda cambiar el brillo."""
    if IS_PC:
        return
    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Settings = autoclass("android.provider.Settings")
        Uri = autoclass("android.net.Uri")
        Intent = autoclass("android.content.Intent")
        context = PythonActivity.mActivity
        intent = Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS,
                        Uri.parse("package:" + context.getPackageName()))
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        context.startActivity(intent)
    except Exception as e:
        print(f"Error al pedir permiso de brillo: {e}")


def _ssl_context():
    """Contexto SSL con CA de certifi (en Android no hay CA del sistema para Python)."""
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _version_tuple(v):
    import re
    nums = re.findall(r"\d+", str(v or ""))
    return tuple(int(n) for n in nums) or (0,)


def check_github_update(current_version, repo_owner, repo_name, callback):
    """callback(has_update, latest_tag_o_error, apk_url). has_update=None => hubo error."""
    def worker():
        try:
            url = f"https://api.github.com/repos/{repo_owner}/{repo_name}/releases/latest"
            req = urllib.request.Request(url, headers={
                "User-Agent": "NXDeck-App",
                "Accept": "application/vnd.github+json",
            })
            with urllib.request.urlopen(req, timeout=10, context=_ssl_context()) as response:
                data = json.loads(response.read().decode())

            raw_tag = str(data.get("tag_name", "")).strip()
            latest_tag = raw_tag.lstrip("vV").strip()

            apk_url = ""
            for asset in data.get("assets", []):
                if str(asset.get("name", "")).lower().endswith(".apk"):
                    apk_url = asset.get("browser_download_url") or ""
                    break

            has_update = bool(latest_tag) and _version_tuple(latest_tag) > _version_tuple(current_version)
            Clock.schedule_once(lambda dt: callback(has_update, latest_tag, apk_url), 0)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                msg = f"No se encontró {repo_owner}/{repo_name} o no tiene releases publicadas."
            else:
                msg = f"GitHub respondió HTTP {e.code}."
            print(f"Error al comprobar actualizaciones: {e}")
            Clock.schedule_once(lambda dt: callback(None, msg, ""), 0)
        except Exception as e:
            print(f"Error al comprobar actualizaciones: {e}")
            msg = f"Sin conexión o error SSL: {e}"
            Clock.schedule_once(lambda dt: callback(None, msg, ""), 0)

    threading.Thread(target=worker, daemon=True).start()


def download_and_install_update(apk_url, on_progress_callback):
    def worker():
        try:
            app = App.get_running_app()
            save_path = os.path.join(app.user_data_dir, "update.apk")

            req = urllib.request.Request(apk_url, headers={"User-Agent": "NXDeck-App"})
            with urllib.request.urlopen(req, timeout=30, context=_ssl_context()) as resp, open(save_path, "wb") as out:
                total = int(resp.headers.get("Content-Length") or 0)
                done = 0
                last_pct = -1
                while True:
                    chunk = resp.read(64 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
                    done += len(chunk)
                    if total > 0:
                        pct = min(100, int(done * 100 / total))
                        if pct != last_pct:
                            last_pct = pct
                            Clock.schedule_once(lambda dt, p=pct: on_progress_callback(f"Descargando... {p}%"), 0)

            Clock.schedule_once(lambda dt: on_progress_callback("Descarga completa. Abriendo instalador..."), 0)

            def report(msg):
                Clock.schedule_once(lambda dt: on_progress_callback(msg), 0)

            ok = False
            try:
                ok = install_apk_session(save_path, report)
            except Exception as e:
                print(f"Instalación por sesión falló: {e}")
                report(f"Instalador: {str(e)[:100]}")
            if not ok:
                ok = _trigger_android_installer(save_path)
            if not ok:
                _open_url_android(apk_url)
                report("Abriendo la descarga en el navegador...")
        except Exception as e:
            print(f"Error en la actualización: {e}")
            Clock.schedule_once(lambda dt: on_progress_callback("Error al descargar la actualización."), 0)

    threading.Thread(target=worker, daemon=True).start()


def _open_url_android(url):
    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Intent = autoclass("android.content.Intent")
        Uri = autoclass("android.net.Uri")
        intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        PythonActivity.mActivity.startActivity(intent)
    except Exception as e:
        print(f"No se pudo abrir el navegador: {e}")


_INSTALL_ACTION = "org.nxdeck.INSTALL_RESULT"
_install_receiver = {"br": None, "cb": None}


def install_apk_session(apk_path, report):
    """Instala el APK con PackageInstaller (no necesita FileProvider).
    report(msg) informa el resultado real (incluye el motivo si Android lo rechaza).
    Devuelve True si la sesion quedo enviada o si se pidio un permiso al usuario."""
    if IS_PC:
        return True
    from jnius import autoclass, cast
    from android.broadcast import BroadcastReceiver

    PythonActivity = autoclass("org.kivy.android.PythonActivity")
    Intent = autoclass("android.content.Intent")
    PendingIntent = autoclass("android.app.PendingIntent")
    SessionParams = autoclass("android.content.pm.PackageInstaller$SessionParams")
    BuildVersion = autoclass("android.os.Build$VERSION")

    ctx = PythonActivity.mActivity
    pm = ctx.getPackageManager()

    # Android 8+: el usuario tiene que permitir "instalar apps desconocidas" para NXDeck
    if BuildVersion.SDK_INT >= 26 and not pm.canRequestPackageInstalls():
        Settings = autoclass("android.provider.Settings")
        Uri = autoclass("android.net.Uri")
        i = Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + ctx.getPackageName()))
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        ctx.startActivity(i)
        report("Permití 'instalar apps desconocidas' para NXDeck y volvé a buscar actualizaciones.")
        return True

    _install_receiver["cb"] = report  # el receptor siempre usa el ultimo report

    def on_result(context, intent):
        try:
            status = intent.getIntExtra("android.content.pm.extra.STATUS", -999)
            msg = str(intent.getStringExtra("android.content.pm.extra.STATUS_MESSAGE") or "")
            cb = _install_receiver["cb"] or (lambda m: None)
            if status == -1:  # STATUS_PENDING_USER_ACTION: Android pide confirmar
                confirm = cast("android.content.Intent", intent.getParcelableExtra("android.intent.extra.INTENT"))
                confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                ctx.startActivity(confirm)
            elif status == 0:
                cb("Actualización instalada.")
            else:
                cb(f"No se pudo instalar (código {status}): {msg[:140]}")
        except Exception as e:
            print(f"Error en el resultado de instalación: {e}")

    if _install_receiver["br"] is None:
        br = BroadcastReceiver(on_result, actions=[_INSTALL_ACTION])
        br.start()
        _install_receiver["br"] = br

    installer = pm.getPackageInstaller()
    params = SessionParams(SessionParams.MODE_FULL_INSTALL)
    sid = installer.createSession(params)
    session = installer.openSession(sid)
    try:
        size = os.path.getsize(apk_path)
        out = session.openWrite("nxdeck_update", 0, size)
        with open(apk_path, "rb") as f:
            while True:
                chunk = f.read(64 * 1024)
                if not chunk:
                    break
                try:
                    out.write(chunk, 0, len(chunk))
                except Exception:
                    signed = [b - 256 if b > 127 else b for b in chunk]  # por si esta version de pyjnius no acepta bytes
                    out.write(signed, 0, len(signed))
        session.fsync(out)
        out.close()

        try:
            flags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_MUTABLE
        except Exception:
            flags = PendingIntent.FLAG_UPDATE_CURRENT
            if BuildVersion.SDK_INT >= 31:
                flags |= 0x02000000
        result_intent = Intent(_INSTALL_ACTION)
        result_intent.setPackage(ctx.getPackageName())
        pending = PendingIntent.getBroadcast(ctx, sid, result_intent, flags)
        session.commit(pending.getIntentSender())
    except Exception:
        try:
            session.abandon()
        except Exception:
            pass
        raise
    finally:
        try:
            session.close()
        except Exception:
            pass
    return True


def _trigger_android_installer(apk_path):
    if IS_PC:
        print("La instalación automática de APKs solo funciona en Android.")
        return True
    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Intent = autoclass("android.content.Intent")
        Uri = autoclass("android.net.Uri")
        File = autoclass("java.io.File")
        BuildVersion = autoclass("android.os.Build$VERSION")
        FileProvider = autoclass("androidx.core.content.FileProvider")

        context = PythonActivity.mActivity
        file_obj = File(apk_path)

        intent = Intent(Intent.ACTION_VIEW)
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)

        if BuildVersion.SDK_INT >= 24:
            authority = context.getPackageName() + ".fileprovider"
            uri = FileProvider.getUriForFile(context, authority, file_obj)
            intent.setDataAndType(uri, "application/vnd.android.package-archive")
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        else:
            uri = Uri.fromFile(file_obj)
            intent.setDataAndType(uri, "application/vnd.android.package-archive")

        context.startActivity(intent)
        return True
    except Exception as e:
        print(f"No se pudo abrir el instalador de Android: {e}")
        return False


# ─────────────────────────────────────────────────────────────────────────────
# LANZADOR DE APLICACIONES PC / ANDROID
# ─────────────────────────────────────────────────────────────────────────────

PC_APPS = {
    "retroarch": {
        "paths": [
            r"C:\Program Files\RetroArch\retroarch.exe",
            r"C:\Program Files (x86)\RetroArch\retroarch.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\RetroArch\retroarch.exe"),
        ],
        "which": ["retroarch", "retroarch.exe"],
        "url": "https://www.retroarch.com/",
    },
    "dolphin": {
        "paths": [
            r"C:\Program Files\Dolphin Emulator\Dolphin.exe",
            r"C:\Program Files (x86)\Dolphin Emulator\Dolphin.exe",
        ],
        "which": ["dolphin-emu", "dolphin", "Dolphin.exe"],
        "url": "https://dolphin-emu.org/",
    },
    "ppsspp": {
        "paths": [
            r"C:\Program Files\PPSSPP\PPSSPPWindows64.exe",
            r"C:\Program Files\PPSSPP\PPSSPPWindows.exe",
            r"C:\Program Files (x86)\PPSSPP\PPSSPPWindows.exe",
        ],
        "which": ["ppsspp", "PPSSPPWindows64.exe", "PPSSPPWindows.exe"],
        "url": "https://www.ppsspp.org/",
    },
    "mupen": {
        "paths": [],
        "which": ["mupen64plus-ui-console", "mupen64plus"],
        "url": "https://mupen64plus.org/",
    },
    "mgba": {
        "paths": [
            r"C:\Program Files\mGBA\mGBA.exe",
            r"C:\Program Files (x86)\mGBA\mGBA.exe",
        ],
        "which": ["mgba", "mGBA.exe"],
        "url": "https://mgba.io/",
    },
    "steamlink": {
        "paths": [],
        "which": ["steam", "steam.exe"],
        "url": "https://store.steampowered.com/remoteplay",
    },
    "moonlight": {
        "paths": [
            r"C:\Program Files\Moonlight Game Streaming\Moonlight.exe",
            r"C:\Program Files (x86)\Moonlight Game Streaming\Moonlight.exe",
        ],
        "which": ["moonlight", "moonlight.exe", "moonlight-qt"],
        "url": "https://moonlight-stream.org/",
    },
}


def _launch_pc_app(app_key):
    spec = PC_APPS.get(app_key) or {}
    for p in spec.get("paths", []):
        if p and os.path.isabs(p) and os.path.exists(p):
            try:
                return subprocess.Popen([p])
            except Exception:
                pass
    for n in spec.get("which", []):
        exe = shutil.which(n) if n else None
        if exe:
            try:
                return subprocess.Popen([exe])
            except Exception:
                pass
    url = spec.get("url")
    if url:
        try:
            webbrowser.open(url)
            return True
        except Exception:
            pass
    play_sound("Error.wav")
    return False


# ─────────────────────────────────────────────────────────────────────────────
# RECIENTES Y TIEMPO DE JUEGO
# ─────────────────────────────────────────────────────────────────────────────
RECENT_MAX = 40
_PT_BACKFILL_MS = 7 * 24 * 3600 * 1000


def _stat_key(data):
    pkg = data.get("pkg") or ""
    if pkg:
        return pkg.split("/", 1)[0]
    return str(data.get("pc") or data.get("name") or "")


def format_playtime(ms):
    mins = int(ms // 60000)
    if mins < 1:
        return "menos de 1 min"
    h, m = divmod(mins, 60)
    if h == 0:
        return f"{m} min"
    if m == 0:
        return f"{h} h"
    return f"{h} h {m} min"


def _accumulate(events, totals, active, cursor, now):
    """Suma tiempo en primer plano por paquete.
    events: [(ts_ms, tipo, pkg, clase)] ordenados. tipo 1=resumed, 2=paused, 23=stopped,
    16=pantalla apagada, 26=apagado. active: [[pkg, clase], ...] abiertas en la pasada anterior.
    Devuelve (totals, active) para guardar y seguir en la proxima pasada."""
    act = {(p, c) for p, c in active}
    cnt, since = {}, {}
    for p, c in act:
        cnt[p] = cnt.get(p, 0) + 1
        since[p] = cursor
    for ts, et, pkg, cls in events:
        if et == 1:
            if (pkg, cls) not in act:
                act.add((pkg, cls))
                if cnt.get(pkg, 0) == 0:
                    since[pkg] = ts
                cnt[pkg] = cnt.get(pkg, 0) + 1
        elif et in (2, 23):
            if (pkg, cls) in act:
                act.discard((pkg, cls))
                cnt[pkg] -= 1
                if cnt[pkg] == 0:
                    totals[pkg] = totals.get(pkg, 0) + max(0, ts - since[pkg])
        elif et in (16, 26):
            for p in [p for p, n in cnt.items() if n > 0]:
                totals[p] = totals.get(p, 0) + max(0, ts - since[p])
                cnt[p] = 0
            act.clear()
    for p, n in cnt.items():
        if n > 0:
            totals[p] = totals.get(p, 0) + max(0, now - since[p])
    return totals, [[p, c] for p, c in sorted(act)]


def usage_access_granted():
    if IS_PC:
        return False
    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Context = autoclass("android.content.Context")
        ctx = PythonActivity.mActivity
        ops = ctx.getSystemService(Context.APP_OPS_SERVICE)
        uid = ctx.getApplicationInfo().uid
        return ops.checkOpNoThrow("android:get_usage_stats", uid, ctx.getPackageName()) == 0
    except Exception as e:
        print(f"Error comprobando acceso de uso: {e}")
        return False


def request_usage_access():
    if IS_PC:
        return
    try:
        from jnius import autoclass
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        Settings = autoclass("android.provider.Settings")
        Intent = autoclass("android.content.Intent")
        intent = Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS)
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        PythonActivity.mActivity.startActivity(intent)
    except Exception as e:
        print(f"Error al pedir acceso de uso: {e}")


def _query_usage_events(begin, end):
    from jnius import autoclass
    PythonActivity = autoclass("org.kivy.android.PythonActivity")
    Event = autoclass("android.app.usage.UsageEvents$Event")
    usm = PythonActivity.mActivity.getSystemService("usagestats")
    evs = usm.queryEvents(begin, end)
    e = Event()
    out = []
    while evs.hasNextEvent():
        evs.getNextEvent(e)
        t = int(e.getEventType())
        if t in (1, 2, 16, 23, 26):
            out.append((int(e.getTimeStamp()), t, str(e.getPackageName() or ""), str(e.getClassName() or "")))
    out.sort(key=lambda x: x[0])
    return out


_ACTIVE_SESSIONS = {}  # stat_key -> start_ms
_PC_PROCS = {}         # stat_key -> subprocess.Popen


def _commit_active_session(stat_key, now_ms=None):
    if not stat_key:
        return 0
    start_ms = _ACTIVE_SESSIONS.pop(stat_key, None)
    if start_ms is None:
        return 0
    end_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    elapsed = max(0, end_ms - int(start_ms))
    if elapsed > 0:
        app = App.get_running_app()
        if app and hasattr(app, "config_data"):
            pt = dict(app.config_data.get("playtime_ms") or {})
            pt[stat_key] = int(pt.get(stat_key) or 0) + elapsed
            app.config_data["playtime_ms"] = pt
            app.save_config()
    return elapsed


def _commit_all_active_sessions():
    now_ms = int(time.time() * 1000)
    for k in list(_ACTIVE_SESSIONS.keys()):
        _commit_active_session(k, now_ms)


def _start_session_timer(stat_key):
    if not stat_key:
        return
    now_ms = int(time.time() * 1000)
    if stat_key in _ACTIVE_SESSIONS:
        _commit_active_session(stat_key, now_ms)
    _ACTIVE_SESSIONS[stat_key] = now_ms


def _register_pc_proc(stat_key, proc):
    if stat_key and proc is not None:
        _PC_PROCS[stat_key] = proc


def stop_launched_game(data):
    key = _stat_key(data) if data else ""
    _commit_active_session(key)
    stopped = False

    if is_linux_desktop() and _lp:
        try:
            if hasattr(_lp, "stop_for_key"):
                stopped = bool(_lp.stop_for_key(key)) or stopped
            elif hasattr(_lp, "stop_current"):
                stopped = bool(_lp.stop_current()) or stopped
        except Exception:
            pass

    proc = _PC_PROCS.pop(key, None)
    if proc is not None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2.0)
                except Exception:
                    proc.kill()
            stopped = True
        except Exception:
            pass

    return stopped


def record_launch(data):
    """Pone la app lanzada primera en la fila (se guarda el orden de recientes)."""
    try:
        key = _stat_key(data)
        app = App.get_running_app()
        if not key or not app:
            return
        order = [k for k in (app.config_data.get("recent_order") or []) if k != key]
        order.insert(0, key)
        app.config_data["recent_order"] = order[:RECENT_MAX]
        app.save_config()

        def _reorder(dt):
            try:
                app.root.get_screen("home").reload_games(select_first=True)
            except Exception:
                pass

        Clock.schedule_once(_reorder, 0.6)
    except Exception as e:
        print(f"Error registrando lanzamiento: {e}")


def launch(data):
    action = data.get("action")
    if action:
        try:
            app = App.get_running_app()
            if app and hasattr(app, "handle_action"):
                if app.handle_action(action, data):
                    return
        except Exception:
            pass

    record_launch(data)
    skey = _stat_key(data)

    linfo = data.get("linux")
    if is_linux_desktop() and isinstance(linfo, dict):
        linfo_run = dict(linfo)
        linfo_run["stat_key"] = skey
        proc, err = _lp.launch(linfo_run)
        if err or proc is None:
            play_sound("Error.wav")
            try:
                app = App.get_running_app()
                st = app.root.get_screen("settings") if app and app.root else None
                if st and hasattr(st, "_toast_msg"):
                    st._toast_msg(err or "No se pudo abrir el elemento.")
            except Exception:
                pass
        else:
            _start_session_timer(skey)
            _register_pc_proc(skey, proc)
        return

    if is_pc_mode():
        pc = data.get("pc")
        if not pc:
            play_sound("Error.wav")
            return
        if pc.startswith("http"):
            webbrowser.open(pc)
            _start_session_timer(skey)
        elif pc in PC_APPS:
            res = _launch_pc_app(pc)
            if res:
                _start_session_timer(skey)
                if hasattr(res, "poll"):
                    _register_pc_proc(skey, res)
        elif pc == "discord":
            paths = [
                os.path.expandvars(r"%LOCALAPPDATA%\Discord\Update.exe"),
                "/usr/bin/discord",
                "/Applications/Discord.app/Contents/MacOS/Discord",
            ]
            for p in paths:
                if os.path.exists(p):
                    if "Update.exe" in p:
                        proc = subprocess.Popen([p, "--processStart", "Discord.exe"])
                    else:
                        proc = subprocess.Popen([p])
                    _start_session_timer(skey)
                    _register_pc_proc(skey, proc)
                    return
            play_sound("Error.wav")
        elif pc == "explorer":
            if platform.system() == "Windows":
                proc = subprocess.Popen(["explorer"])
            elif platform.system() == "Darwin":
                proc = subprocess.Popen(["open", os.path.expanduser("~")])
            else:
                proc = subprocess.Popen(["xdg-open", os.path.expanduser("~")])
            _start_session_timer(skey)
            _register_pc_proc(skey, proc)
    else:
        pkg = data.get("pkg")
        if not pkg:
            play_sound("Error.wav")
            return
        try:
            from jnius import autoclass
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            Intent = autoclass("android.content.Intent")
            context = PythonActivity.mActivity
            pm = context.getPackageManager()

            if "/" in pkg:
                package_name, activity = pkg.split("/", 1)
                if activity.startswith("."):
                    activity = package_name + activity
            else:
                package_name = pkg
                activity = None

            intent = pm.getLaunchIntentForPackage(package_name)
            if intent is None and activity:
                ComponentName = autoclass("android.content.ComponentName")
                intent = Intent(Intent.ACTION_MAIN)
                intent.addCategory(Intent.CATEGORY_LAUNCHER)
                intent.setComponent(ComponentName(package_name, activity))

            if intent is not None:
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED)
                context.startActivity(intent)
            else:
                play_sound("Error.wav")
        except Exception:
            try:
                subprocess.Popen(
                    ["am", "start", "-n", pkg],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:
                play_sound("Error.wav")


# ─────────────────────────────────────────────────────────────────────────────
# DIBUJO VECTORIAL DE ÍCONOS
# ─────────────────────────────────────────────────────────────────────────────

def draw_icon_on(canvas, name, cx, cy, size, light=False, pkg=None):
    s = size
    h = s * 0.50
    q = s * 0.25
    e = s * 0.11
    fg = get_color_from_hex("#2d2d2d") if light else WHITE

    if pkg and not is_pc_mode():
        native_tex = _android_package_texture(pkg)
        if native_tex is not None:
            with canvas:
                Color(1, 1, 1, 1)
                RoundedRectangle(texture=native_tex, pos=(cx - h, cy - h), size=(s, s), radius=[dp(8)])
            return

    tex = _icon_texture(name)
    with canvas:
        if tex is not None:
            Color(1, 1, 1, 1)
            Rectangle(texture=tex, pos=(cx - h, cy - h), size=(s, s))
            return

        if name == "retroarch":
            Color(*WHITE)
            Triangle(points=[cx-q*0.65, cy-h*0.55, cx-q*0.65, cy+h*0.55, cx+h*0.65, cy])
        elif name == "dolphin":
            Color(*WHITE)
            Ellipse(pos=(cx-q*1.0, cy-e*1.0), size=(s*0.62, e*2.1))
            Color(0.07, 0.55, 0.90, 1)
            Ellipse(pos=(cx-q*0.52, cy-e*0.55), size=(s*0.32, e*1.1))
            Color(*WHITE)
            Line(points=[cx-q*0.10, cy-e*0.15, cx+h*0.48, cy+e*0.48], width=dp(2.4))
        elif name == "ppsspp":
            Color(*WHITE)
            for xo in [-q*0.85, 0, q*0.85]:
                Rectangle(pos=(cx+xo-e, cy-h*0.45), size=(e*2, s*0.55))
            Rectangle(pos=(cx-q*0.85, cy+e*0.8), size=(s*0.50, e*1.4))
        elif name == "mupen":
            Color(0.92, 0.15, 0.15, 1)
            Ellipse(pos=(cx-e*1.2, cy-e*0.4), size=(e*2.4, e*2.4))
            Color(*WHITE)
            Ellipse(pos=(cx-h*0.65, cy+e*0.5), size=(e*2.0, e*2.0))
            Ellipse(pos=(cx+h*0.30, cy+e*0.5), size=(e*2.0, e*2.0))
        elif name == "mgba":
            Color(*WHITE)
            Rectangle(pos=(cx-q*0.75, cy-e*0.3), size=(s*0.42, e*1.5))
            Color(0.15, 0.85, 0.35, 1)
            Ellipse(pos=(cx+q*0.20, cy-e*1.4), size=(e*2.6, e*2.6))
        elif name == "drastic":
            Color(0.05, 0.78, 0.95, 1)
            RoundedRectangle(pos=(cx-h+e*2, cy+e*1.1), size=(s-e*4, h*0.64), radius=[dp(6)])
            RoundedRectangle(pos=(cx-h+e*2, cy-h*0.60), size=(s-e*4, h*0.64), radius=[dp(6)])
        elif name == "yuzu":
            Color(*WHITE)
            Line(circle=(cx-q*0.32, cy, q*0.70), width=dp(2.8))
            Line(circle=(cx+q*0.32, cy, q*0.70), width=dp(2.8))
        elif name == "steam":
            Color(*WHITE)
            Ellipse(pos=(cx-q*0.78, cy-q*0.78), size=(s*0.52, s*0.52))
            Color(0.10, 0.17, 0.27, 1)
            Ellipse(pos=(cx-q*0.40, cy-q*0.40), size=(s*0.26, s*0.26))
            Color(*WHITE)
            Line(points=[cx-q*0.02, cy+q*0.10, cx+h*0.42, cy+h*0.22], width=dp(3.0))
            Ellipse(pos=(cx+h*0.18, cy+h*0.04), size=(s*0.22, s*0.22))
        elif name == "moonlight":
            Color(0.95, 0.88, 0.30, 1)
            Ellipse(pos=(cx-q*0.85, cy-q*0.85), size=(s*0.56, s*0.56))
            Color(0.08, 0.08, 0.22, 1)
            Ellipse(pos=(cx-q*0.22, cy-q*0.88), size=(s*0.52, s*0.52))
        elif name == "discord":
            Color(*WHITE)
            RoundedRectangle(pos=(cx-h*0.72, cy-h*0.52), size=(s*0.72, s*0.52), radius=[dp(10)])
            Color(0.32, 0.37, 0.85, 1)
            Ellipse(pos=(cx-q*0.75, cy-e*0.3), size=(e*2.2, e*2.2))
            Ellipse(pos=(cx+q*0.22, cy-e*0.3), size=(e*2.2, e*2.2))
        elif name == "android_app":
            Color(1, 1, 1, 0.90)
            RoundedRectangle(pos=(cx-h*0.72, cy-h*0.72), size=(s*0.72, s*0.72), radius=[dp(12)])
            Color(0.15, 0.15, 0.20, 0.85)
            Triangle(points=[cx-q*0.45, cy-q*0.55, cx-q*0.45, cy+q*0.55, cx+q*0.65, cy])
        elif name == "news":
            Color(*NRED)
            RoundedRectangle(pos=(cx-h*0.78, cy-h*0.55), size=(s*0.78, s*0.62), radius=[dp(6)])
            Triangle(points=[cx-q*0.5, cy-h*0.55, cx-q*0.1, cy-h*0.55, cx-q*0.55, cy-h*0.85])
            Color(*WHITE)
            Rectangle(pos=(cx-q*0.9, cy+e*0.2), size=(s*0.44, e*1.2))
            Rectangle(pos=(cx-q*0.9, cy-e*1.4), size=(s*0.30, e*1.2))
        elif name == "shop":
            Color(*NORG)
            RoundedRectangle(pos=(cx-h*0.72, cy-h*0.78), size=(s*0.72, s*0.68), radius=[dp(5)])
            Line(points=[cx-q*0.48, cy+e*0.6, cx-q*0.48, cy+h*0.68,
                         cx+q*0.48, cy+h*0.68, cx+q*0.48, cy+e*0.6], width=dp(2.4))
        elif name == "gallery_dock":
            Color(*NBLU)
            RoundedRectangle(pos=(cx-h*0.76, cy-h*0.76), size=(s*0.76, s*0.76), radius=[dp(6)])
            Color(*WHITE)
            Ellipse(pos=(cx-q*0.85, cy+e*0.8), size=(e*2.4, e*2.4))
            Triangle(points=[cx-h*0.56, cy-h*0.48, cx-e*0.4, cy+e*1.4, cx+q*0.5, cy-h*0.48])
            Triangle(points=[cx-e*0.2, cy-h*0.48, cx+q*0.6, cy+e*0.6, cx+h*0.56, cy-h*0.48])
        elif name == "controllers":
            Color(*fg)
            RoundedRectangle(pos=(cx-h*0.76, cy-h*0.72), size=(h*0.64, s*0.72), radius=[dp(7), 0, 0, dp(7)])
            RoundedRectangle(pos=(cx+h*0.12, cy-h*0.72), size=(h*0.64, s*0.72), radius=[0, dp(7), dp(7), 0])
            col_in = SURFACE if light else BG
            Color(*col_in)
            Ellipse(pos=(cx-h*0.54, cy+e*1.2), size=(e*1.8, e*1.8))
            Ellipse(pos=(cx+h*0.26, cy-e*1.4), size=(e*1.8, e*1.8))
        elif name == "apps_import":
            Color(*NGRN)
            Line(points=[cx-h*0.62, cy, cx+h*0.62, cy], width=dp(3.0))
            Line(points=[cx, cy-h*0.62, cx, cy+h*0.62], width=dp(3.0))
        elif name == "settings":
            Color(*fg)
            Ellipse(pos=(cx-h*0.68, cy-h*0.68), size=(s*0.68, s*0.68))
            for ang in range(0, 360, 45):
                r = math.radians(ang)
                tx = cx + math.cos(r) * h * 0.72
                ty = cy + math.sin(r) * h * 0.72
                Ellipse(pos=(tx-e*1.1, ty-e*1.1), size=(e*2.2, e*2.2))
            col_in = SURFACE if light else BG
            Color(*col_in)
            Ellipse(pos=(cx-q*0.62, cy-q*0.62), size=(s*0.31, s*0.31))
        elif name == "power_blue":
            Color(*fg)
            Line(circle=(cx, cy, h*0.62), width=dp(2.6), angle_start=45, angle_end=315)
            Line(points=[cx, cy+e*0.8, cx, cy+h*0.75], width=dp(2.6))
        else:
            Color(*fg)
            RoundedRectangle(pos=(cx-h*0.7, cy-h*0.7), size=(s*0.7, s*0.7), radius=[dp(6)])


# ─────────────────────────────────────────────────────────────────────────────
# DATOS BASE
# ─────────────────────────────────────────────────────────────────────────────

DEFAULT_GAMES = []

DOCK = [
    {"name": "Noticias",       "icon": "news",         "pkg": "com.google.android.apps.magazines", "pc": "https://news.google.com", "action": "news"},
    {"name": "Nintendo eShop", "icon": "shop",         "pkg": "com.android.vending",               "pc": "https://play.google.com"},
    {"name": "Álbum",          "icon": "gallery_dock", "pkg": "com.google.android.apps.photos",    "pc": "explorer"},
    {"name": "Mandos",         "icon": "controllers",  "pkg": None, "pc": None, "action": "controller_test"},
    {"name": "Importar Apps",  "icon": "apps_import",  "pkg": None, "pc": None, "action": "import_apps"},
    {"name": "Configuración",  "icon": "settings",     "pkg": None, "pc": None, "action": "settings"},
    {"name": "Modo reposo",    "icon": "power_blue",   "pkg": None, "pc": None, "action": "quit"},
]


# ─────────────────────────────────────────────────────────────────────────────
# COMPONENTES UI PRINCIPALES (GameTile & DockIcon)
# ─────────────────────────────────────────────────────────────────────────────

class GameTile(ButtonBehavior, Widget):
    selected = BooleanProperty(False)
    pulse_alpha = NumericProperty(1.0)

    BASE_SIZE = dp(215)
    SEL_SIZE  = dp(232)

    def __init__(self, data, **kwargs):
        super().__init__(**kwargs)
        self.data = data
        self.size_hint = (None, None)
        self.size = (self.BASE_SIZE, self.BASE_SIZE)
        self._pulse_anim = None
        self.bind(
            pos=self._redraw,
            size=self._redraw,
            selected=self._redraw,
            pulse_alpha=self._redraw,
        )

    def _redraw(self, *a):
        self.canvas.before.clear()
        cx = self.center_x
        cy = self.center_y
        pad_out = dp(6)

        with self.canvas.before:
            Color(0, 0, 0, 0.16 if not self.selected else 0.26)
            RoundedRectangle(
                pos=(self.x + dp(2), self.y - dp(4)),
                size=(self.width, self.height),
                radius=[dp(6)],
            )

            if self.selected:
                Color(SEL_CYAN[0], SEL_CYAN[1], SEL_CYAN[2], 0.30 * self.pulse_alpha)
                RoundedRectangle(
                    pos=(self.x - pad_out - dp(3), self.y - pad_out - dp(3)),
                    size=(self.width + (pad_out + dp(3)) * 2, self.height + (pad_out + dp(3)) * 2),
                    radius=[dp(10)],
                )
                Color(SEL_CYAN[0], SEL_CYAN[1], SEL_CYAN[2], 0.75 + 0.25 * self.pulse_alpha)
                Line(
                    rounded_rectangle=[
                        self.x - pad_out,
                        self.y - pad_out,
                        self.width + pad_out * 2,
                        self.height + pad_out * 2,
                        dp(8),
                    ],
                    width=dp(3.2),
                )

            cover_path = _linux_cover_for(self.data) if is_linux_desktop() else None
            if cover_path:
                Color(1, 1, 1, 1)
                RoundedRectangle(source=cover_path, pos=self.pos, size=self.size, radius=[dp(5)])
            else:
                Color(*self.data.get("color", [0.15, 0.35, 0.75, 1]))
                RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(5)])

                linfo = self.data.get("linux") if is_linux_desktop() else None
                custom_icon = linfo.get("icon") if isinstance(linfo, dict) and linfo.get("icon") and os.path.isfile(linfo.get("icon")) else None
                if custom_icon:
                    isz = min(self.width, self.height) * 0.62
                    Color(1, 1, 1, 1)
                    RoundedRectangle(source=custom_icon, pos=(cx - isz * 0.5, cy - isz * 0.5), size=(isz, isz), radius=[dp(8)])
                else:
                    icon_sz = min(self.width, self.height) * (0.72 if self.data.get("pkg") and not is_pc_mode() else 0.48)
                    draw_icon_on(
                        self.canvas.before,
                        self.data.get("icon", "android_app"),
                        cx,
                        cy,
                        size=icon_sz,
                        pkg=self.data.get("pkg"),
                    )

    def on_selected(self, *a):
        if self._pulse_anim:
            self._pulse_anim.cancel(self)
            self._pulse_anim = None

        if self.selected:
            Animation(size=(self.SEL_SIZE, self.SEL_SIZE), duration=0.12, t="out_quad").start(self)
            self._pulse_anim = (
                Animation(pulse_alpha=0.35, duration=0.65, t="in_out_sine")
                + Animation(pulse_alpha=1.0, duration=0.65, t="in_out_sine")
            )
            self._pulse_anim.repeat = True
            self._pulse_anim.start(self)
        else:
            self.pulse_alpha = 1.0
            Animation(size=(self.BASE_SIZE, self.BASE_SIZE), duration=0.10, t="out_quad").start(self)


class DockIcon(ButtonBehavior, Widget):
    selected = BooleanProperty(False)

    def __init__(self, data, **kwargs):
        super().__init__(**kwargs)
        self.data = data
        self.size_hint = (None, None)
        self.size = (dp(62), dp(62))
        self.bind(pos=self._redraw, size=self._redraw, selected=self._redraw)

    def _redraw(self, *a):
        self.canvas.before.clear()
        r  = dp(26) if not self.selected else dp(28)
        cx = self.center_x
        cy = self.center_y

        with self.canvas.before:
            Color(0, 0, 0, 0.14)
            Ellipse(pos=(cx - r + dp(1), cy - r - dp(2)), size=(r * 2, r * 2))

            Color(*SURFACE)
            Ellipse(pos=(cx - r, cy - r), size=(r * 2, r * 2))

            if self.selected:
                Color(*SEL_CYAN)
                Line(circle=(cx, cy, r + dp(3)), width=dp(2.6))

            is_light = not bool(_get_app_config().get("dark_mode", False))
            draw_icon_on(
                self.canvas.before,
                self.data["icon"],
                cx,
                cy,
                size=r * 1.05,
                light=is_light,
            )


# ─────────────────────────────────────────────────────────────────────────────
# HOME SCREEN (Pantalla Principal)
# ─────────────────────────────────────────────────────────────────────────────


def _format_hours_played(ms):
    try:
        val_ms = max(0, int(ms or 0))
    except Exception:
        val_ms = 0
    hours = val_ms / 3600000.0
    if val_ms < 60000:
        return "0.0 h (menos de 1 min)"
    return f"{hours:.1f} h ({format_playtime(val_ms)})"


def _resolve_game_version(data):
    if not isinstance(data, dict):
        return "No especificada"
    for k in ("version", "ver", "app_version"):
        v = data.get(k)
        if v:
            return str(v)
    linfo = data.get("linux")
    if isinstance(linfo, dict):
        for k in ("version", "ver"):
            if linfo.get(k):
                return str(linfo[k])
        if linfo.get("kind") == "rom":
            return "ROM / Emulador"
    pkg = data.get("pkg") or ""
    if pkg and not is_pc_mode():
        base = pkg.split("/", 1)[0]
        try:
            from jnius import autoclass
            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            pm = PythonActivity.mActivity.getPackageManager()
            pi = pm.getPackageInfo(base, 0)
            ver_name = str(pi.versionName or "").strip()
            if ver_name:
                return ver_name
        except Exception:
            pass
    if data.get("pc"):
        return "PC / Web"
    return "No especificada"


def _get_game_playtime_ms(data):
    key = _stat_key(data)
    cfg = _get_app_config()
    pt_map = cfg.get("playtime_ms") or {}
    if key and key in pt_map:
        return int(pt_map.get(key) or 0)
    # Fallback by exact name if present
    name = str((data or {}).get("name") or "")
    for k, v in pt_map.items():
        if name and name.lower() in str(k).lower():
            return int(v or 0)
    return 0

class HomeScreen(Screen):
    game_sel = NumericProperty(0)
    dock_sel = NumericProperty(0)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._gtiles = []
        self._dicons = []
        self._games_data = []
        self._focus  = "games"
        self._root = None
        self._stick_cooldown = 0.0
        self._build()
        Window.bind(on_key_down=self._key)
        Window.bind(on_joy_button_down=self._joy_down,
                    on_joy_hat=self._joy_hat,
                    on_joy_axis=self._joy_axis)
        Window.bind(size=lambda *a: self._reflow())

    def _build(self):
        W = Window.width
        H = Window.height
        root = FloatLayout()
        self._root = root

        with root.canvas.before:
            self._bg_col = Color(*BG)
            self._bg = Rectangle(pos=root.pos, size=root.size)
        root.bind(pos=lambda *a: setattr(self._bg, "pos", root.pos),
                  size=lambda *a: setattr(self._bg, "size", root.size))

        self._build_topbar(root, W, H)

        self._sel_title = Label(
            text="",
            font_size=dp(20),
            bold=True,
            color=SEL_CYAN,
            halign="left",
            valign="middle",
            size_hint=(None, None),
            size=(W - dp(120), dp(34)),
        )
        self._sel_title.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        root.add_widget(self._sel_title)

        self.scroll = ScrollView(
            size_hint=(None, None),
            do_scroll_x=True,
            do_scroll_y=False,
            bar_width=0,
        )
        self.grid = GridLayout(
            rows=1,
            spacing=dp(18),
            padding=[dp(64), dp(18), dp(64), dp(18)],
            size_hint=(None, 1),
        )
        self.grid.bind(minimum_width=self.grid.setter("width"))
        self.scroll.add_widget(self.grid)
        root.add_widget(self.scroll)

        self._dock_tooltip = Label(
            text="",
            font_size=dp(13),
            bold=True,
            color=SEL_CYAN,
            halign="center",
            size_hint=(None, None),
            size=(dp(240), dp(24)),
            opacity=0,
        )
        root.add_widget(self._dock_tooltip)

        self._build_dock(root, W, H)

        self._footer_line = Widget(size_hint=(None, None))
        root.add_widget(self._footer_line)

        self._con_icon = Widget(size_hint=(None, None), size=(dp(34), dp(22)))
        root.add_widget(self._con_icon)

        self._hints = Label(
            text="(X / START) Info    (Y) Importar    (A) Iniciar",
            font_size=dp(13),
            bold=True,
            color=TEXT_MAIN,
            halign="right",
            valign="middle",
            size_hint=(None, None),
            size=(dp(360), dp(28)),
        )
        self._hints.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        root.add_widget(self._hints)

        self.add_widget(root)
        self.reload_games()
        self._reflow()

    def reload_games(self, select_first=False):
        cfg = _get_app_config()
        imported = cfg.get("imported_apps") or []
        hidden = set(cfg.get("hidden_apps") or [])

        combined = []
        seen_pkgs = set()

        for g in DEFAULT_GAMES:
            key = g.get("pkg") or g.get("name")
            if key in hidden:
                continue
            combined.append(g)
            if g.get("pkg"):
                seen_pkgs.add(g["pkg"].split("/", 1)[0])

        for imp in imported:
            pkg = imp.get("pkg") or ""
            base = pkg.split("/", 1)[0]
            if pkg in hidden or base in hidden or base in seen_pkgs:
                continue
            seen_pkgs.add(base)
            combined.append(imp)

        order = cfg.get("recent_order") or []
        if order:
            rank = {k: i for i, k in enumerate(order)}
            combined.sort(key=lambda g: rank.get(_stat_key(g), 10 ** 6))  # estable: el resto conserva su orden

        self._games_data = combined
        if select_first:
            self.game_sel = 0
        self.grid.clear_widgets()
        self._gtiles.clear()

        for g in self._games_data:
            t = GameTile(data=g)
            t.bind(on_press=lambda tile=t: self._game_press(tile))
            self._gtiles.append(t)
            self.grid.add_widget(t)

        if self._gtiles:
            self.game_sel = min(self.game_sel, len(self._gtiles) - 1)
        else:
            self.game_sel = 0

        if select_first:
            try:
                self.scroll.scroll_x = 0
            except Exception:
                pass
        self._update_games()
        self._update_dock()

    def refresh_playtime(self):
        """Suma el tiempo de juego nuevo (UsageStats) en segundo plano y refresca el titulo."""
        if IS_PC or getattr(self, "_pt_busy", False) or not usage_access_granted():
            return
        app = App.get_running_app()
        if not app:
            return
        cfg = app.config_data
        snap_totals = dict(cfg.get("playtime_ms") or {})
        snap_active = list(cfg.get("pt_active") or [])
        snap_cursor = int(cfg.get("pt_cursor") or 0)
        self._pt_busy = True

        def worker():
            res = None
            try:
                now = int(time.time() * 1000)
                cursor = snap_cursor or (now - _PT_BACKFILL_MS)
                events = _query_usage_events(cursor + 1 if snap_cursor else cursor, now)
                totals, active = _accumulate(events, snap_totals, snap_active, cursor, now)
                res = (totals, active, now)
            except Exception as e:
                print(f"Error actualizando tiempo de juego: {e}")
            Clock.schedule_once(lambda dt: self._apply_playtime(res), 0)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_playtime(self, res):
        self._pt_busy = False
        app = App.get_running_app()
        if not res or not app:
            return
        totals, active, now = res
        app.config_data["playtime_ms"] = {k: v for k, v in totals.items() if v > 0}
        app.config_data["pt_active"] = active
        app.config_data["pt_cursor"] = now
        app.save_config()
        self._update_games()

    def _reflow(self):
        if not self._root:
            return

        W = Window.width
        H = Window.height
        TOP_H    = dp(58)
        FOOTER_H = dp(44)
        DOCK_H   = dp(84)
        TITLE_H  = dp(36)

        if hasattr(self, "_avatar"):
            self._avatar.pos = (dp(28), H - TOP_H + dp(8))
            self._redraw_avatar()

        if hasattr(self, "_bat_w"):
            self._bat_w.pos = (W - dp(50), H - TOP_H + dp(17))
            self._redraw_bat()
        if hasattr(self, "_wifi_w"):
            self._wifi_w.pos = (W - dp(82), H - TOP_H + dp(16))
            self._redraw_wifi()
        if hasattr(self, "_clk"):
            self._clk.pos = (W - dp(145), H - TOP_H + dp(14))
            self._clk.color = TEXT_MAIN
        if hasattr(self, "_date_lbl"):
            self._date_lbl.pos = (W - dp(265), H - TOP_H + dp(14))
            self._date_lbl.color = TEXT_SUB
        if hasattr(self, "_weather_lbl"):
            self._weather_lbl.pos = (W - dp(365), H - TOP_H + dp(14))
            self._weather_lbl.color = TEXT_MAIN

        tile_area_h = GameTile.SEL_SIZE + dp(36)
        scroll_y = FOOTER_H + DOCK_H + dp(14)
        if scroll_y + tile_area_h + TITLE_H > H - TOP_H:
            scroll_y = max(FOOTER_H + DOCK_H, (H - TOP_H - tile_area_h) * 0.5)

        if hasattr(self, "scroll"):
            self.scroll.size = (W, tile_area_h)
            self.scroll.pos = (0, scroll_y)

        if hasattr(self, "_sel_title"):
            self._sel_title.size = (W - dp(128), TITLE_H)
            self._sel_title.pos = (dp(64), scroll_y + tile_area_h + dp(2))
            self._sel_title.color = SEL_CYAN

        if self._dicons:
            n = len(self._dicons)
            gap = dp(76)
            x0 = W / 2 - (n - 1) * gap / 2
            dock_y = FOOTER_H + dp(14)
            for i, ic in enumerate(self._dicons):
                ic.pos = (x0 + i * gap - ic.width / 2, dock_y)
            self._update_dock_tooltip()

        if hasattr(self, "_footer_line"):
            self._footer_line.canvas.clear()
            with self._footer_line.canvas:
                Color(*DIVIDER)
                Line(points=[dp(24), FOOTER_H, W - dp(24), FOOTER_H], width=dp(1.2))

        if hasattr(self, "_con_icon"):
            self._con_icon.pos = (dp(32), dp(11))
            self._redraw_console_icon()

        if hasattr(self, "_hints"):
            self._hints.pos = (W - dp(392), dp(8))
            self._hints.color = TEXT_MAIN

    def _redraw_avatar(self):
        self._avatar.canvas.clear()
        with self._avatar.canvas:
            Color(*WHITE)
            Ellipse(pos=(self._avatar.x - dp(2), self._avatar.y - dp(2)),
                    size=(self._avatar.width + dp(4), self._avatar.height + dp(4)))
            Color(*NYLW)
            Ellipse(pos=self._avatar.pos, size=self._avatar.size)
            cx = self._avatar.center_x
            cy = self._avatar.center_y
            Color(0.22, 0.12, 0.02, 1)
            Ellipse(pos=(cx - dp(6), cy + dp(2)), size=(dp(4.5), dp(4.5)))
            Ellipse(pos=(cx + dp(2), cy + dp(2)), size=(dp(4.5), dp(4.5)))
            Line(points=[cx - dp(6), cy - dp(4), cx - dp(2), cy - dp(8), cx + dp(2), cy - dp(8), cx + dp(6), cy - dp(4)], width=dp(1.6))

    def _redraw_wifi(self):
        self._wifi_w.canvas.clear()
        with self._wifi_w.canvas:
            Color(*TEXT_MAIN)
            Line(circle=(self._wifi_w.center_x, self._wifi_w.y + dp(3), dp(14)), width=dp(1.6),
                 angle_start=25, angle_end=155)
            Line(circle=(self._wifi_w.center_x, self._wifi_w.y + dp(3), dp(9)), width=dp(1.6),
                 angle_start=30, angle_end=150)
            Line(circle=(self._wifi_w.center_x, self._wifi_w.y + dp(3), dp(4)), width=dp(1.6),
                 angle_start=35, angle_end=145)
            Ellipse(pos=(self._wifi_w.center_x - dp(2), self._wifi_w.y), size=(dp(4), dp(4)))

    def _redraw_bat(self):
        self._bat_w.canvas.clear()
        pct, charging = get_battery_info()
        with self._bat_w.canvas:
            Color(*TEXT_MAIN)
            Line(rounded_rectangle=[self._bat_w.x, self._bat_w.y + dp(2),
                                    dp(24), dp(13), dp(2)], width=dp(1.5))
            Rectangle(pos=(self._bat_w.x + dp(24), self._bat_w.y + dp(5.5)), size=(dp(3), dp(6)))
            Color(0.15, 0.78, 0.25, 1) if not charging else Color(0.10, 0.60, 0.95, 1)
            fill_w = max(dp(2), dp(19) * (pct / 100.0))
            RoundedRectangle(pos=(self._bat_w.x + dp(2.5), self._bat_w.y + dp(4.5)),
                             size=(fill_w, dp(8)), radius=[dp(1)])

    def _redraw_console_icon(self):
        self._con_icon.canvas.clear()
        x, y = self._con_icon.pos
        with self._con_icon.canvas:
            Color(*TEXT_MAIN)
            RoundedRectangle(pos=(x, y), size=(dp(7), dp(20)), radius=[dp(3), 0, 0, dp(3)])
            Line(rectangle=[x + dp(9), y + dp(1), dp(16), dp(18)], width=dp(1.3))
            RoundedRectangle(pos=(x + dp(27), y), size=(dp(7), dp(20)), radius=[0, dp(3), dp(3), 0])

    def _build_topbar(self, root, W, H):
        TOP_H = dp(58)
        self._avatar = Widget(size_hint=(None, None), size=(dp(42), dp(42)),
                              pos=(dp(28), H - TOP_H + dp(8)))
        self._redraw_avatar()
        root.add_widget(self._avatar)

        self._weather_lbl = Label(
            text="☀️ --°C",
            font_size=dp(14),
            bold=True,
            color=TEXT_MAIN,
            size_hint=(None, None),
            size=(dp(95), dp(24)),
            halign="right",
            valign="middle"
        )
        self._weather_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        root.add_widget(self._weather_lbl)

        self._date_lbl = Label(
            text="",
            font_size=dp(14),
            bold=True,
            color=TEXT_SUB,
            size_hint=(None, None),
            size=(dp(110), dp(24)),
            halign="right",
            valign="middle"
        )
        self._date_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        root.add_widget(self._date_lbl)

        self._clk = Label(
            text="00:00",
            font_size=dp(18),
            bold=True,
            color=TEXT_MAIN,
            size_hint=(None, None),
            size=(dp(64), dp(24)),
            halign="center",
            valign="middle"
        )
        self._clk.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        root.add_widget(self._clk)

        self._wifi_w = Widget(size_hint=(None, None), size=(dp(24), dp(20)))
        self._redraw_wifi()

        self._bat_w = Widget(size_hint=(None, None), size=(dp(30), dp(18)))
        self._redraw_bat()

        for w in [self._wifi_w, self._bat_w]:
            root.add_widget(w)

        Clock.schedule_interval(self._tick, 1)
        Clock.schedule_interval(lambda dt: self._redraw_bat(), 30)
        
        fetch_weather_data(self._update_weather_text)
        Clock.schedule_interval(lambda dt: fetch_weather_data(self._update_weather_text), 900)
        self._tick(0)

    def _update_weather_text(self, text):
        if hasattr(self, "_weather_lbl"):
            self._weather_lbl.text = text

    def _tick(self, dt):
        now = datetime.datetime.now()
        self._clk.text = now.strftime("%H:%M")
        
        days = ["Lun.", "Mar.", "Mié.", "Jue.", "Vie.", "Sáb.", "Dom."]
        months = ["ene.", "feb.", "mar.", "abr.", "may.", "jun.", "jul.", "ago.", "sep.", "oct.", "nov.", "dic."]
        d_name = days[now.weekday()]
        m_name = months[now.month - 1]
        self._date_lbl.text = f"{d_name} {now.day} {m_name}"

    def _build_dock(self, root, W, H):
        for d in DOCK:
            ic = DockIcon(data=d)
            ic.bind(on_press=lambda ico=ic: self._dock_press(ico))
            self._dicons.append(ic)
            root.add_widget(ic)

    def _update_games(self):
        for i, t in enumerate(self._gtiles):
            t.selected = (i == self.game_sel) and (self._focus == "games")

        if self._gtiles and self._focus == "games":
            gdata = self._gtiles[self.game_sel].data
            ttxt = gdata.get("name", "")
            ms = (_get_app_config().get("playtime_ms") or {}).get(_stat_key(gdata), 0)
            if ms >= 60000:
                ttxt += f"   -   {format_playtime(ms)} jugados"
            self._sel_title.text = ttxt
            self._sel_title.opacity = 1
        else:
            self._sel_title.opacity = 0

        tile_w = GameTile.BASE_SIZE + dp(18)
        total  = len(self._gtiles) * tile_w + dp(128)
        vis    = self.scroll.width
        if total > vis and len(self._gtiles) > 1:
            target = max(0.0, self.game_sel * tile_w - vis * 0.30)
            sv = min(max(target / (total - vis), 0.0), 1.0)
            Animation(scroll_x=sv, duration=0.16, t="out_quad").start(self.scroll)

    def _update_dock(self):
        for i, ic in enumerate(self._dicons):
            ic.selected = (i == self.dock_sel) and (self._focus == "dock")
        self._update_dock_tooltip()

    def _update_dock_tooltip(self):
        if not hasattr(self, "_dock_tooltip") or not self._dicons:
            return
        if self._focus == "dock":
            ic = self._dicons[self.dock_sel]
            self._dock_tooltip.text = ic.data.get("name", "")
            self._dock_tooltip.center_x = ic.center_x
            self._dock_tooltip.y = ic.top + dp(6)
            self._dock_tooltip.opacity = 1
        else:
            self._dock_tooltip.opacity = 0

    def _game_press(self, tile):
        play_sound("Run Title.wav")
        self.game_sel = self._gtiles.index(tile)
        self._focus = "games"
        self._update_games()
        self._update_dock()
        launch(tile.data)

    def _dock_press(self, icon):
        action = icon.data.get("action")
        if action == "news":
            play_sound("News.wav")
        elif action == "quit":
            play_sound("Turn Off.wav")
            Clock.schedule_once(lambda dt: launch(icon.data), 0.5)
            return
        elif action == "controller_test":
            play_sound("Controller.wav")
        else:
            play_sound("Enter & Back.wav")

        self.dock_sel = self._dicons.index(icon)
        self._focus = "dock"
        self._update_games()
        self._update_dock()
        launch(icon.data)

    def _nav_left(self):
        play_sound("moverse entre tarjetas.wav")
        if self._focus == "games" and self._gtiles:
            self.game_sel = max(self.game_sel - 1, 0)
            self._update_games()
        elif self._focus == "dock":
            self.dock_sel = max(self.dock_sel - 1, 0)
            self._update_dock()

    def _nav_right(self):
        play_sound("moverse entre tarjetas.wav")
        if self._focus == "games" and self._gtiles:
            self.game_sel = min(self.game_sel + 1, len(self._gtiles) - 1)
            self._update_games()
        elif self._focus == "dock":
            self.dock_sel = min(self.dock_sel + 1, len(self._dicons) - 1)
            self._update_dock()

    def _nav_down(self):
        play_sound("moverse entre tarjetas.wav")
        if self._focus == "games":
            self._focus = "dock"
            self._update_games()
            self._update_dock()

    def _nav_up(self):
        play_sound("moverse entre tarjetas.wav")
        if self._focus == "dock":
            self._focus = "games"
            self._update_games()
            self._update_dock()

    def _activate_selected(self):
        if self._focus == "games" and self._gtiles:
            launch(self._gtiles[self.game_sel].data)
        elif self._focus == "dock" and self._dicons:
            launch(self._dicons[self.dock_sel].data)


    def _open_game_info_modal(self, data):
        if not data:
            return
        self._close_game_info_modal()
        play_sound("Enter & Back.wav")

        skey = _stat_key(data)
        was_running = skey in _ACTIVE_SESSIONS
        _commit_active_session(skey)
        if was_running:
            _start_session_timer(skey)
        self.refresh_playtime()

        ver_txt = _resolve_game_version(data)
        ms_played = _get_game_playtime_ms(data)
        hours_txt = _format_hours_played(ms_played)
        title_txt = data.get("name") or "Juego"

        backdrop = FloatLayout(size_hint=(1, 1), pos=(0, 0))
        with backdrop.canvas.before:
            Color(0, 0, 0, 0.68)
            bg_rect = Rectangle(pos=backdrop.pos, size=backdrop.size)
        backdrop.bind(pos=lambda inst, val, r=bg_rect: setattr(r, "pos", val),
                      size=lambda inst, val, r=bg_rect: setattr(r, "size", val))

        card = BoxLayout(
            orientation="vertical",
            spacing=dp(10),
            padding=[dp(22), dp(18), dp(22), dp(18)],
            size_hint=(None, None),
            size=(min(Window.width * 0.62, dp(520)), min(Window.height * 0.62, dp(330))),
            pos_hint={"center_x": 0.5, "center_y": 0.5},
        )
        with card.canvas.before:
            Color(*SURFACE)
            r_rect = RoundedRectangle(pos=card.pos, size=card.size, radius=[dp(12)])
            Color(*SEL_CYAN)
            l_line = Line(rounded_rectangle=[card.x, card.y, card.width, card.height, dp(12)], width=dp(2.0))

        def _sync_card(*_a):
            r_rect.pos = card.pos
            r_rect.size = card.size
            l_line.rounded_rectangle = [card.x, card.y, card.width, card.height, dp(12)]

        card.bind(pos=_sync_card, size=_sync_card)

        lbl_info = Label(
            text=f"INFO — {title_txt}",
            font_size=dp(18),
            bold=True,
            color=SEL_CYAN,
            size_hint=(1, None),
            height=dp(30),
            halign="left",
            valign="middle",
        )
        lbl_info.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        card.add_widget(lbl_info)

        lbl_ver = Label(
            text=f"Versión: {ver_txt}",
            font_size=dp(15),
            bold=True,
            color=TEXT_MAIN,
            size_hint=(1, None),
            height=dp(26),
            halign="left",
            valign="middle",
        )
        lbl_ver.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        card.add_widget(lbl_ver)

        lbl_hours = Label(
            text=f"HORAS JUGADAS: {hours_txt}",
            font_size=dp(16),
            bold=True,
            color=NGRN,
            size_hint=(1, None),
            height=dp(32),
            halign="left",
            valign="middle",
        )
        lbl_hours.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        card.add_widget(lbl_hours)

        spacer = Widget(size_hint=(1, 1))
        card.add_widget(spacer)

        btn_close = Button(
            text="Cerrar el juego",
            size_hint=(1, None),
            height=dp(46),
            background_normal="",
            background_color=NRED,
            color=WHITE,
            bold=True,
            font_size=dp(15),
        )
        btn_close.bind(on_release=lambda *a, g=data: self._close_game_info_modal(stop_active=True, game_data=g))
        card.add_widget(btn_close)

        backdrop.add_widget(card)
        self._info_modal = backdrop
        self._info_modal_data = data
        if self._root:
            self._root.add_widget(backdrop)

    def _close_game_info_modal(self, stop_active=False, game_data=None):
        target_data = game_data if game_data is not None else getattr(self, "_info_modal_data", None)
        modal = getattr(self, "_info_modal", None)
        if modal is not None:
            try:
                if self._root and modal.parent:
                    self._root.remove_widget(modal)
            except Exception:
                pass
            self._info_modal = None
            self._info_modal_data = None
        if stop_active:
            play_sound("Enter & Back.wav")
            try:
                stop_launched_game(target_data)
            except Exception:
                pass
            try:
                self._update_games()
                if self._root:
                    Window.raise_window()
            except Exception:
                pass

    def _key(self, window, key, scancode, codepoint, modifier):
        if self.manager and self.manager.current != "home":
            return False
        if getattr(self, "_info_modal", None) is not None:
            if key in (27, 13, ord('z'), ord('x'), ord('h'), ord(' '), 1073741924, 1073741925, 1073741922, 1073741944):
                self._close_game_info_modal()
                return True
            return True
        cp = (codepoint or "").lower()
        if key in (ord('x'), ord('X'), ord('h'), ord('H'), 1073741922, 1073741944) or cp in ("x", "h"):
            if self._gtiles:
                self._focus = "games"
                self._update_games()
                self._update_dock()
                self._open_game_info_modal(self._gtiles[self.game_sel].data)
                return True

        if key in (275, ord('d'), 1073741931):
            self._nav_right()
        elif key in (276, ord('a'), 1073741930):
            self._nav_left()
        elif key in (274, ord('s'), 1073741929):
            self._nav_down()
        elif key in (273, ord('w'), 1073741928):
            self._nav_up()
        elif key in (13, ord('z'), ord(' '), 1073741925):
            self._activate_selected()
        elif key in (ord('y'), 1073741921):
            launch({"action": "import_apps"})
        elif key in (ord('q'), 1073741939):
            if self._focus == "games" and self._gtiles:
                self.game_sel = max(self.game_sel - 3, 0)
                self._update_games()
        elif key in (ord('e'), 1073741940):
            if self._focus == "games" and self._gtiles:
                self.game_sel = min(self.game_sel + 3, len(self._gtiles) - 1)
                self._update_games()
        elif key in (27, 1073741924):
            if self._focus == "dock":
                self._nav_up()
        else:
            return False
        return True

    def _joy_down(self, window, stickid, buttonid):
        if self.manager and self.manager.current != "home":
            return
        if getattr(self, "_info_modal", None) is not None:
            if buttonid in (0, 1, 2, 3, 9):
                self._close_game_info_modal()
            return
        if buttonid == 0:
            self._activate_selected()
        elif buttonid == 1:
            self._nav_up()
        elif buttonid in (2, 7, 8, 9, 10):
            if self._gtiles:
                self._focus = "games"
                self._update_games()
                self._update_dock()
                self._open_game_info_modal(self._gtiles[self.game_sel].data)
        elif buttonid == 3:
            launch({"action": "import_apps"})
        elif buttonid == 4:
            if self._focus == "games" and self._gtiles:
                self.game_sel = max(self.game_sel - 3, 0)
                self._update_games()
        elif buttonid == 5:
            if self._focus == "games" and self._gtiles:
                self.game_sel = min(self.game_sel + 3, len(self._gtiles) - 1)
                self._update_games()
        elif buttonid == 11:
            self._nav_up()
        elif buttonid == 12:
            self._nav_down()
        elif buttonid == 13:
            self._nav_left()
        elif buttonid == 14:
            self._nav_right()

    def _joy_hat(self, window, stickid, hatid, value):
        if self.manager and self.manager.current != "home":
            return
        x, y = value
        if x < 0:
            self._nav_left()
        elif x > 0:
            self._nav_right()
        if y > 0:
            self._nav_up()
        elif y < 0:
            self._nav_down()

    def _joy_axis(self, window, stickid, axisid, value):
        if self.manager and self.manager.current != "home":
            return
        norm = value / 32768.0 if abs(value) > 1.5 else float(value)
        if abs(norm) < 0.55:
            return

        now = Clock.get_time()
        if now - self._stick_cooldown < 0.18:
            return
        self._stick_cooldown = now

        if axisid == 0:
            if norm < 0:
                self._nav_left()
            else:
                self._nav_right()
        elif axisid == 1:
            if norm < 0:
                self._nav_up()
            else:
                self._nav_down()

    def on_enter(self):
        play_sound("Home.wav")
        _commit_all_active_sessions()
        self.reload_games()
        self.refresh_playtime()
        self.opacity = 0
        Animation(opacity=1, duration=0.35).start(self)

    def apply_theme(self):
        try:
            self._bg_col.rgba = BG
        except Exception:
            pass
        for t in self._gtiles:
            t._redraw()
        for ic in self._dicons:
            ic._redraw()
        self._reflow()


# ─────────────────────────────────────────────────────────────────────────────
# PANTALLA DE IMPORTAR APPS
# ─────────────────────────────────────────────────────────────────────────────

class ImportAppsScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._installed = []
        self._selected_idx = 0
        self._rows = []
        self._scan_id = 0
        self._build()
        Window.bind(on_key_down=self._key, on_joy_button_down=self._joy_down, on_joy_hat=self._joy_hat)

    # ── construccion ──────────────────────────────────────────────────────
    def _build(self):
        root = FloatLayout()
        with root.canvas.before:
            self._bg_col = Color(*BG)
            self._bg = Rectangle(pos=root.pos, size=root.size)
        root.bind(pos=lambda *a: setattr(self._bg, "pos", root.pos),
                  size=lambda *a: setattr(self._bg, "size", root.size))

        top = BoxLayout(orientation="horizontal", size_hint=(1, None), height=dp(56),
                        padding=[dp(24), dp(10)], pos_hint={"top": 1})
        self._title = Label(text="Importar Aplicaciones Instaladas", font_size=dp(18), bold=True,
                            color=TEXT_MAIN, halign="left", valign="middle")
        self._title.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        top.add_widget(self._title)

        btn_back = Button(text="(B) Volver", size_hint=(None, 1), width=dp(130),
                          background_normal="", background_color=SEL_CYAN, color=WHITE, bold=True)
        btn_back.bind(on_release=lambda *a: self._go_back())
        top.add_widget(btn_back)
        root.add_widget(top)

        self._info = Label(
            text="", font_size=dp(13), color=TEXT_SUB, size_hint=(0.88, None), height=dp(34),
            pos_hint={"center_x": 0.5, "top": 0.89}, halign="center", valign="middle",
        )
        self._info.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        root.add_widget(self._info)

        self._scroll = ScrollView(size_hint=(0.88, 0.56), pos_hint={"center_x": 0.5, "y": 0.20})
        self._list_box = GridLayout(cols=1, spacing=dp(8), size_hint_y=None, padding=[dp(8), dp(8)])
        self._list_box.bind(minimum_height=self._list_box.setter("height"))
        self._scroll.add_widget(self._list_box)
        root.add_widget(self._scroll)

        # Barra inferior: añadir por paquete + reescanear
        bottom = BoxLayout(orientation="horizontal", size_hint=(0.88, None), height=dp(46),
                           spacing=dp(8), pos_hint={"center_x": 0.5, "y": 0.05})
        self._pkg_input = TextInput(
            hint_text="Paquete manual (ej: com.limelight)", multiline=False,
            write_tab=False, font_size=dp(14), padding=[dp(10), dp(12)],
        )
        self._pkg_input.bind(on_text_validate=lambda *a: self._add_manual())
        bottom.add_widget(self._pkg_input)

        btn_add = Button(text="+ Añadir", size_hint=(None, 1), width=dp(110),
                         background_normal="", background_color=NGRN, color=WHITE, bold=True)
        btn_add.bind(on_release=lambda *a: self._add_manual())
        bottom.add_widget(btn_add)

        btn_rescan = Button(text="Reescanear", size_hint=(None, 1), width=dp(120),
                            background_normal="", background_color=SEL_CYAN, color=WHITE, bold=True)
        btn_rescan.bind(on_release=lambda *a: self._scan_apps())
        bottom.add_widget(btn_rescan)
        root.add_widget(bottom)

        self.add_widget(root)

    def apply_theme(self):
        self._bg_col.rgba = BG
        self._title.color = TEXT_MAIN
        self._info.color = TEXT_SUB
        self._populate()

    def on_enter(self):
        play_sound("enter-User.wav")
        self._scan_apps()

    # ── escaneo (en segundo plano) ────────────────────────────────────────
    def _scan_apps(self):
        self._scan_id += 1
        sid = self._scan_id
        pc = is_pc_mode()
        self._info.text = "Escaneando aplicaciones..."

        def worker():
            try:
                if is_linux_desktop():
                    extra_dirs = (_get_app_config().get("rom_dirs") or [])
                    apps, diag = _lp.scan_library(rom_dirs=extra_dirs, with_apps=True, with_roms=True)
                elif pc:
                    apps = [
                        _make_app_entry("com.android.chrome", "Google Chrome"),
                        _make_app_entry("com.google.android.youtube", "YouTube"),
                        _make_app_entry("com.spotify.music", "Spotify"),
                    ]
                    for a in apps:
                        a["pc"] = {"com.android.chrome": "https://google.com",
                                   "com.google.android.youtube": "https://youtube.com",
                                   "com.spotify.music": "https://open.spotify.com"}[a["pkg"]]
                    diag = ["modo PC"]
                else:
                    apps, diag = scan_installed_apps()
            except Exception as e:
                apps, diag = [], [f"scan: {e}"]
            Clock.schedule_once(lambda dt: self._apply_scan(sid, apps, diag), 0)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_scan(self, sid, apps, diag):
        if sid != self._scan_id:
            return
        cfg = _get_app_config()
        scanned = {_pkg_base(a["pkg"]) for a in apps}
        # las ya importadas que no salieron en el escaneo (ej: añadidas a mano) siguen visibles
        extras = [x for x in (cfg.get("imported_apps") or []) if _pkg_base(x.get("pkg")) not in scanned]
        self._installed = list(apps) + extras
        self._selected_idx = 0
        if apps:
            self._info.text = f"{len(apps)} aplicaciones encontradas. Elegi las que querés ver en el menú."
        else:
            self._info.text = ("No se encontraron aplicaciones.  " + " | ".join(diag))[:260]
        self._populate()

    # ── lista ─────────────────────────────────────────────────────────────
    def _imported_bases(self):
        cfg = _get_app_config()
        return {_pkg_base(x.get("pkg")) for x in (cfg.get("imported_apps") or [])}

    def _populate(self):
        self._list_box.clear_widgets()
        self._rows = []
        imported = self._imported_bases()

        for idx, app_item in enumerate(self._installed):
            is_added = _pkg_base(app_item["pkg"]) in imported
            row = BoxLayout(orientation="horizontal", size_hint_y=None, height=dp(52),
                            padding=[dp(14), dp(6)], spacing=dp(12))
            with row.canvas.before:
                bg_color = Color(*SURFACE)
                bg_rect = RoundedRectangle(pos=row.pos, size=row.size, radius=[dp(8)])
            row.bind(pos=lambda inst, val, r=bg_rect: setattr(r, "pos", val),
                     size=lambda inst, val, r=bg_rect: setattr(r, "size", val))

            lbl = Label(text=app_item["name"], font_size=dp(15), color=TEXT_MAIN,
                        halign="left", valign="middle")
            lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
            row.add_widget(lbl)

            status_btn = Button(
                size_hint=(None, 1), width=dp(135), background_normal="", color=WHITE, bold=True,
            )
            status_btn.bind(on_release=lambda *a, i=idx: self._toggle_app(i))
            row.add_widget(status_btn)

            self._list_box.add_widget(row)
            self._rows.append({"row": row, "bg": bg_color, "lbl": lbl, "btn": status_btn})
            self._style_btn(idx, is_added)

        self._select(self._selected_idx, scroll=False)

    def _style_btn(self, idx, is_added):
        btn = self._rows[idx]["btn"]
        btn.text = "✓ En el menú" if is_added else "+ Añadir"
        btn.background_color = NGRN if is_added else (0.30, 0.30, 0.36, 1)

    def _select(self, idx, scroll=True):
        if not self._rows:
            return
        idx = max(0, min(idx, len(self._rows) - 1))
        self._selected_idx = idx
        for i, r in enumerate(self._rows):
            sel = (i == idx)
            r["bg"].rgba = SEL_CYAN if sel else SURFACE
            r["lbl"].color = WHITE if sel else TEXT_MAIN
            r["lbl"].bold = sel
        if scroll:
            row = self._rows[idx]["row"]
            Clock.schedule_once(lambda dt: self._scroll.scroll_to(row, padding=dp(12), animate=False), 0)

    def _move(self, delta):
        if not self._installed:
            return
        play_sound("moverse entre tarjetas.wav")
        self._select(self._selected_idx + delta)

    # ── añadir / quitar ───────────────────────────────────────────────────
    def _toggle_app(self, idx):
        if idx < 0 or idx >= len(self._installed):
            return
        item = self._installed[idx]
        app = App.get_running_app()
        if not app:
            return
        base = _pkg_base(item["pkg"])
        imported = list(app.config_data.get("imported_apps") or [])
        if any(_pkg_base(x.get("pkg")) == base for x in imported):
            imported = [x for x in imported if _pkg_base(x.get("pkg")) != base]
            added = False
        else:
            imported.append(dict(item))
            added = True
        app.config_data["imported_apps"] = imported
        app.save_config()
        self._select(idx, scroll=False)
        self._style_btn(idx, added)
        self._info.text = f"{item['name']}: {'añadida al menú' if added else 'quitada del menú'}"
        try:
            home = self.manager.get_screen("home") if self.manager else None
            if home and hasattr(home, "reload_games"):
                home.reload_games()
        except Exception:
            pass

    def _add_manual(self):
        entry, err = resolve_package_entry(self._pkg_input.text)
        if err:
            play_sound("Error.wav")
            self._info.text = err
            return
        app = App.get_running_app()
        if not app:
            return
        base = _pkg_base(entry["pkg"])
        imported = list(app.config_data.get("imported_apps") or [])
        if not any(_pkg_base(x.get("pkg")) == base for x in imported):
            imported.append(entry)
            app.config_data["imported_apps"] = imported
            app.save_config()
        self._pkg_input.text = ""
        self._pkg_input.focus = False
        if not any(_pkg_base(x["pkg"]) == base for x in self._installed):
            self._installed.append(entry)
        self._populate()
        self._info.text = f"{entry['name']}: añadida al menú"
        try:
            home = self.manager.get_screen("home") if self.manager else None
            if home and hasattr(home, "reload_games"):
                home.reload_games()
        except Exception:
            pass

    # ── entrada de teclado / mando ────────────────────────────────────────
    def _key(self, window, key, scancode, codepoint, modifier):
        if self.manager and self.manager.current != "import_apps":
            return False
        if self._pkg_input.focus:
            if key == 27:
                self._pkg_input.focus = False
                return True
            return False
        play_sound("moverse entre tarjetas.wav")
        if key in (274, ord('s')):
            self._move(1)
        elif key in (273, ord('w')):
            self._move(-1)
        elif key in (13, ord('z'), ord(' ')):
            self._toggle_app(self._selected_idx)
        elif key == 27:
            self._go_back()
        else:
            return False
        return True

    def _joy_down(self, window, stickid, buttonid):
        if self.manager and self.manager.current != "import_apps":
            return
        if buttonid == 0:
            self._toggle_app(self._selected_idx)
        elif buttonid == 1:
            self._go_back()
        elif buttonid == 3:
            self._scan_apps()
        elif buttonid == 11:
            self._move(-1)
        elif buttonid == 12:
            self._move(1)

    def _joy_hat(self, window, stickid, hatid, value):
        if self.manager and self.manager.current != "import_apps":
            return
        _, y = value
        if y > 0:
            self._move(-1)
        elif y < 0:
            self._move(1)

    def _go_back(self):
        play_sound("Enter & Back.wav")
        self._pkg_input.focus = False
        if self.manager:
            self.manager.current = "home"


# ─────────────────────────────────────────────────────────────────────────────
# PANTALLA DE AJUSTES REMASTERIZADA (SettingsScreen)
# ─────────────────────────────────────────────────────────────────────────────

class SettingsScreen(Screen):
    CATEGORIES = [
        ("internet",   "Internet y Conectividad"),
        ("bluetooth",  "Mandos y Bluetooth"),
        ("pantalla",   "Pantalla y Tema"),
        ("audio",      "Sonido y Volumen"),
        ("overlay",    "Menú Flotante (Overlay)"),
        ("sistema",    "Sistema y Rendimiento"),
        ("acerca",     "Acerca de NXDeck"),
    ]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._cat_idx = 0
        self._toast = None
        self._cat_buttons = []
        self._build()
        Window.bind(size=lambda *a: self._reflow())
        Window.bind(on_key_down=self._key, on_joy_button_down=self._joy_down, on_joy_hat=self._joy_hat)

    def on_enter(self):
        play_sound("enter-Settings.wav")

    def _build(self):
        root = FloatLayout()

        with root.canvas.before:
            self._bg_col = Color(*BG)
            self._bg = Rectangle(pos=root.pos, size=root.size)
        root.bind(pos=lambda *a: setattr(self._bg, "pos", root.pos),
                  size=lambda *a: setattr(self._bg, "size", root.size))

        TOP_H = dp(56)
        self._title = Label(
            text="Configuración de la Consola",
            font_size=dp(19),
            bold=True,
            color=TEXT_MAIN,
            size_hint=(None, None),
            size=(dp(360), TOP_H),
            pos=(dp(32), Window.height - TOP_H),
            halign="left",
            valign="middle",
        )
        self._title.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        root.add_widget(self._title)

        self._btn_back = Button(
            text="(B) Volver",
            size_hint=(None, None),
            size=(dp(124), dp(38)),
            pos=(Window.width - dp(156), Window.height - TOP_H + dp(9)),
            background_normal="",
            background_color=SEL_CYAN,
            color=WHITE,
            bold=True,
        )
        self._btn_back.bind(on_release=lambda *a: self._go_back())
        root.add_widget(self._btn_back)

        self._body = BoxLayout(
            orientation="horizontal",
            spacing=dp(20),
            padding=[dp(32), dp(14), dp(32), dp(24)],
            size_hint=(1, None),
        )
        root.add_widget(self._body)

        self._left_scroll = ScrollView(size_hint=(None, 1), width=dp(270), bar_width=0)
        self._left = BoxLayout(orientation="vertical", spacing=dp(8), size_hint_y=None)
        self._left.bind(minimum_height=self._left.setter("height"))
        self._left_scroll.add_widget(self._left)
        self._body.add_widget(self._left_scroll)

        self._right_scroll = ScrollView(size_hint=(1, 1), bar_width=dp(4))
        self._right = BoxLayout(orientation="vertical", spacing=dp(14), padding=[dp(22), dp(20), dp(22), dp(20)], size_hint_y=None)
        self._right.bind(minimum_height=self._right.setter("height"))
        self._right_scroll.add_widget(self._right)

        with self._right.canvas.before:
            self._right_col = Color(*SURFACE)
            self._right_bg = RoundedRectangle(pos=self._right.pos, size=self._right.size, radius=[dp(10)])
        self._right.bind(pos=lambda *a: setattr(self._right_bg, "pos", self._right.pos),
                         size=lambda *a: setattr(self._right_bg, "size", self._right.size))
        self._body.add_widget(self._right_scroll)

        for idx, (_, label) in enumerate(self.CATEGORIES):
            b = Button(
                text=label,
                size_hint=(1, None),
                height=dp(46),
                background_normal="",
                bold=True,
                font_size=dp(14),
            )
            b.bind(on_release=lambda btn, i=idx: self._select_cat_idx(i))
            self._left.add_widget(b)
            self._cat_buttons.append(b)

        self._toast = Label(
            text="",
            font_size=dp(13),
            bold=True,
            color=WHITE,
            size_hint=(None, None),
            size=(dp(460), dp(36)),
            pos=(Window.width / 2 - dp(230), dp(18)),
            opacity=0,
        )
        with self._toast.canvas.before:
            Color(0.10, 0.10, 0.14, 0.85)
            self._toast_bg = RoundedRectangle(pos=self._toast.pos, size=self._toast.size, radius=[dp(8)])
        self._toast.bind(pos=lambda *a: setattr(self._toast_bg, "pos", self._toast.pos),
                         size=lambda *a: setattr(self._toast_bg, "size", self._toast.size))
        root.add_widget(self._toast)

        self.add_widget(root)
        self._select_cat_idx(0)
        self._reflow()

    def _reflow(self):
        W = Window.width
        H = Window.height
        TOP_H = dp(56)
        self._body.size = (W, max(H - TOP_H - dp(8), dp(10)))
        self._body.pos = (0, 0)
        self._title.pos = (dp(32), H - TOP_H)
        self._btn_back.pos = (W - dp(156), H - TOP_H + dp(9))
        self._toast.pos = (W / 2 - self._toast.width / 2, dp(18))

    def apply_theme(self):
        self._bg_col.rgba = BG
        self._right_col.rgba = SURFACE
        self._title.color = TEXT_MAIN
        self._select_cat_idx(self._cat_idx)

    def _toast_msg(self, msg):
        Animation.cancel_all(self._toast)
        self._toast.text = msg
        self._toast.opacity = 1
        Animation(opacity=0, duration=1.8).start(self._toast)

    def _select_cat_idx(self, idx):
        self._cat_idx = idx % len(self.CATEGORIES)
        play_sound("moverse entre tarjetas.wav")
        for i, b in enumerate(self._cat_buttons):
            active = (i == self._cat_idx)
            b.background_color = SEL_CYAN if active else SURFACE
            b.color = WHITE if active else TEXT_MAIN
        self._build_detail(self.CATEGORIES[self._cat_idx][0])

    def _build_detail(self, cat):
        self._right.clear_widgets()

        def header(text):
            lbl = Label(text=text, font_size=dp(18), bold=True, color=TEXT_MAIN,
                        size_hint=(1, None), height=dp(36), halign="left", valign="middle")
            lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
            self._right.add_widget(lbl)

        def row_button(text, on_press, accent=False):
            b = Button(
                text=text,
                size_hint=(1, None),
                height=dp(46),
                background_normal="",
                background_color=SEL_CYAN if accent else (0.26, 0.28, 0.34, 1),
                color=WHITE,
                bold=True,
            )
            b.bind(on_release=lambda *a: on_press())
            self._right.add_widget(b)
            return b

        def row_toggle(text, value, on_change):
            row = BoxLayout(orientation="horizontal", size_hint=(1, None), height=dp(44), spacing=dp(10))
            lbl = Label(text=text, font_size=dp(15), color=TEXT_MAIN, size_hint=(1, 1), halign="left", valign="middle")
            lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
            row.add_widget(lbl)
            cb = CheckBox(active=bool(value), size_hint=(None, None), size=(dp(32), dp(32)))
            cb.bind(active=lambda inst, v: on_change(bool(v)))
            row.add_widget(cb)
            self._right.add_widget(row)

        def row_slider(text, value_0_1, on_change):
            box = BoxLayout(orientation="vertical", size_hint=(1, None), height=dp(72), spacing=dp(4))
            lbl = Label(text=text, font_size=dp(14), color=TEXT_MAIN, size_hint=(1, None), height=dp(24), halign="left")
            lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
            box.add_widget(lbl)
            sld = Slider(min=0.0, max=1.0, value=float(value_0_1), step=0.02, size_hint=(1, None), height=dp(38))
            sld.bind(value=lambda inst, v: on_change(float(v)))
            box.add_widget(sld)
            self._right.add_widget(box)

        cfg = _get_app_config()

        if cat == "internet":
            header("Configuración de Red e Internet")
            row_button("Abrir ajustes Wi-Fi del dispositivo", lambda: self._open_system("wifi"), accent=True)
            row_button("Abrir ajustes de red generales", lambda: self._open_system("network"))

        elif cat == "bluetooth":
            header("Mandos y Periféricos Bluetooth")
            row_button("Abrir ajustes Bluetooth (Emparejar Mandos)", lambda: self._open_system("bluetooth"), accent=True)
            row_button("Probar botones y sticks del mando (Tester)", lambda: launch({"action": "controller_test"}))

        elif cat == "pantalla":
            header("Pantalla, Brillo y Temas")
            row_toggle("Tema Oscuro (Estilo Horizon Black)", cfg.get("dark_mode", False), self._set_launcher_dark)
            
            def _br(v):
                app = App.get_running_app()
                if app:
                    app.config_data["brightness"] = float(v)
                    app.set_system_brightness(v)

            row_slider("Brillo del Sistema", float(cfg.get("brightness", 0.80)), _br)
            row_button("Abrir ajustes de pantalla nativos", lambda: self._open_system("display"))

        elif cat == "audio":
            header("Sonido y Volumen")
            row_toggle("Efectos de sonido de interfaz", cfg.get("sound_enabled", True), self._set_sound_enabled)
            row_button("Abrir ajustes de volumen del sistema", lambda: self._open_system("sound") if hasattr(self, "_open_system") else self._toast_msg("No disponible"))

        elif cat == "overlay":
            header("Menú Flotante sobre Juegos (Overlay)")
            row_button("Activar Menú Flotante y Permisos", lambda: request_and_start_overlay(), accent=True)
            row_button("Detener Menú Flotante", lambda: stop_overlay())
            row_button("Permiso para controlar el brillo", lambda: request_write_settings())

            diag_lbl = Label(
                text="", font_size=dp(11), color=TEXT_SUB, size_hint=(1, None), height=dp(320),
                halign="left", valign="top",
            )
            diag_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
            row_button("Ver diagnóstico del Menú Flotante",
                       lambda: setattr(diag_lbl, "text", read_overlay_log()))
            self._right.add_widget(diag_lbl)
            
            info_lbl = Label(
                text="El menú flotante muestra hora, batería, temperatura, red y mando conectado, y permite subir o bajar volumen y brillo sin salir de tus juegos. Tocá el botón ⌂ para abrirlo y arrastralo para moverlo.",
                font_size=dp(13), color=TEXT_SUB, size_hint=(1, None), height=dp(60), halign="left", valign="top"
            )
            info_lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
            self._right.add_widget(info_lbl)

        elif cat == "sistema":
            header("Sistema y Plataforma")
            row_button("Escanear e importar apps instaladas", lambda: launch({"action": "import_apps"}), accent=True)

            lbl = Label(text="Modo de ejecución del Launcher:", font_size=dp(14), color=TEXT_SUB,
                        size_hint=(1, None), height=dp(24), halign="left")
            lbl.bind(size=lambda inst, val: setattr(inst, "text_size", val))
            self._right.add_widget(lbl)

            row = BoxLayout(orientation="horizontal", size_hint=(1, None), height=dp(44), spacing=dp(10))
            for m_key, m_lbl in [("auto", "Auto"), ("pc", "PC"), ("android", "Android")]:
                active = (cfg.get("force_mode") or "auto").lower() == m_key
                btn = Button(
                    text=m_lbl,
                    background_normal="",
                    background_color=SEL_CYAN if active else (0.26, 0.28, 0.34, 1),
                    color=WHITE,
                    bold=True,
                )
                btn.bind(on_release=lambda *a, mk=m_key: self._set_mode(mk))
                row.add_widget(btn)
            self._right.add_widget(row)
            row_button("Activar tiempo de juego (permiso de uso)", lambda: request_usage_access(), accent=True)
            row_button("Reiniciar tiempo de juego", lambda: self._reset_playtime())
            row_button("Guardar configuración actual", lambda: self._save())

        elif cat == "acerca":
            header("Acerca de NXDeck y Actualizaciones")
            desc = Label(
                text=f"NXDeck v{CURRENT_VERSION}\nLauncher estilo consola desarrollado con Kivy y Python.\n\n{WHATS_NEW}\n\nComprueba si hay nuevas versiones publicadas en GitHub.",
                font_size=dp(14), color=TEXT_MAIN, size_hint=(1, None), height=dp(190), halign="left", valign="top"
            )
            desc.bind(size=lambda inst, val: setattr(inst, "text_size", val))
            self._right.add_widget(desc)

            def check_updates_action():
                self._toast_msg("Buscando actualizaciones...")
                def cb(has_update, new_version, apk_url):
                    if has_update is None:
                        self._toast_msg(f"No se pudo comprobar: {new_version}")
                    elif has_update:
                        self._toast_msg(f"¡Nueva versión v{new_version} disponible! Descargando...")
                        if apk_url:
                            download_and_install_update(apk_url, lambda msg: self._toast_msg(msg))
                        else:
                            self._toast_msg("No se encontró el archivo APK en la release.")
                    else:
                        self._toast_msg(f"Tu launcher está actualizado (v{CURRENT_VERSION}, última publicada v{new_version}).")
                
                check_github_update(CURRENT_VERSION, GITHUB_OWNER, GITHUB_REPO, cb)

            row_button("Buscar actualizaciones (OTA)", check_updates_action, accent=True)

    def _open_system(self, kind):
        app = App.get_running_app()
        if not app or not app.open_system_settings(kind):
            play_sound("Error.wav")
            self._toast_msg("Acceso directo no disponible en este dispositivo.")

    def _reset_playtime(self):
        app = App.get_running_app()
        if not app:
            return
        app.config_data["playtime_ms"] = {}
        app.config_data["pt_active"] = []
        app.config_data["pt_cursor"] = int(time.time() * 1000)
        app.save_config()
        play_sound("Enter & Back.wav")
        self._toast_msg("Tiempo de juego reiniciado.")

    def _set_sound_enabled(self, v):
        play_sound("Enter & Back.wav")
        app = App.get_running_app()
        if not app:
            return
        app.config_data["sound_enabled"] = bool(v)
        app.save_config()
        self._toast_msg(f"Efectos de sonido: {'ACTIVADOS' if v else 'DESACTIVADOS'}")

    def _set_launcher_dark(self, v):
        play_sound("Enter & Back.wav")
        app = App.get_running_app()
        if not app:
            return
        app.config_data["dark_mode"] = bool(v)
        app.save_config()
        apply_theme_from_config()
        app.refresh_screens()

    def _set_mode(self, mode):
        play_sound("Enter & Back.wav")
        app = App.get_running_app()
        if not app:
            return
        app.config_data["force_mode"] = mode
        app.save_config()
        self._select_cat_idx(self._cat_idx)
        self._toast_msg(f"Modo cambiado a: {mode.upper()}")

    def _save(self):
        play_sound("Enter & Back.wav")
        app = App.get_running_app()
        if app:
            app.save_config()
            self._toast_msg("Configuración guardada correctamente.")

    def _key(self, window, key, scancode, codepoint, modifier):
        if self.manager and self.manager.current != "settings":
            return False
        if key in (274, ord('s')):
            self._select_cat_idx(self._cat_idx + 1)
        elif key in (273, ord('w')):
            self._select_cat_idx(self._cat_idx - 1)
        elif key == 27:
            self._go_back()
        else:
            return False
        return True

    def _joy_down(self, window, stickid, buttonid):
        if self.manager and self.manager.current != "settings":
            return
        if buttonid == 1:
            self._go_back()
        elif buttonid == 11:
            self._select_cat_idx(self._cat_idx - 1)
        elif buttonid == 12:
            self._select_cat_idx(self._cat_idx + 1)

    def _joy_hat(self, window, stickid, hatid, value):
        if self.manager and self.manager.current != "settings":
            return
        _, y = value
        if y > 0:
            self._select_cat_idx(self._cat_idx - 1)
        elif y < 0:
            self._select_cat_idx(self._cat_idx + 1)

    def _go_back(self):
        play_sound("Enter & Back.wav")
        if self.manager:
            self.manager.current = "home"


# ─────────────────────────────────────────────────────────────────────────────
# PANTALLA DE BOOT (Animación de Inicio)
# ─────────────────────────────────────────────────────────────────────────────

class BootScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        root = FloatLayout()
        with root.canvas.before:
            Color(0.90, 0.00, 0.07, 1)
            self._bg = Rectangle(pos=root.pos, size=root.size)
        root.bind(pos=lambda *a: setattr(self._bg, "pos", root.pos),
                  size=lambda *a: setattr(self._bg, "size", root.size))

        self._logo = Widget(size_hint=(None, None), size=(dp(92), dp(92)),
                            pos_hint={"center_x": 0.5, "center_y": 0.55},
                            opacity=0)
        self._logo.bind(pos=self._redraw_logo, size=self._redraw_logo)

        self._txt = Label(text="NINTENDO SWITCH", font_size=dp(20), bold=True,
                          color=WHITE, pos_hint={"center_x": 0.5, "center_y": 0.36},
                          opacity=0)

        root.add_widget(self._logo)
        root.add_widget(self._txt)
        self.add_widget(root)

    def _redraw_logo(self, *a):
        self._logo.canvas.clear()
        x, y = self._logo.pos
        w, h = self._logo.size
        with self._logo.canvas:
            Color(*WHITE)
            Line(rounded_rectangle=[x + dp(4), y + dp(6), w * 0.40, h - dp(12), dp(14), 0, 0, dp(14)], width=dp(4.0))
            Ellipse(pos=(x + dp(14), y + h * 0.62), size=(dp(12), dp(12)))
            RoundedRectangle(pos=(x + w * 0.52, y + dp(6)), size=(w * 0.40, h - dp(12)), radius=[0, dp(14), dp(14), 0])
            Color(0.90, 0.00, 0.07, 1)
            Ellipse(pos=(x + w * 0.65, y + h * 0.34), size=(dp(12), dp(12)))

    def on_enter(self):
        Clock.schedule_once(self._anim, 0.25)

    def _anim(self, dt):
        Animation(opacity=1, duration=0.45, t="out_back").start(self._logo)
        Clock.schedule_once(lambda dt: Animation(opacity=1, duration=0.35).start(self._txt), 0.35)
        Clock.schedule_once(self._go, 1.8)

    def _go(self, dt):
        anim = Animation(opacity=0, duration=0.35)
        anim.bind(on_complete=lambda *a: setattr(self.manager, "current", "home"))
        anim.start(self)


class ButtonBehaviorLabel(ButtonBehavior, Label):
    pass


# ─────────────────────────────────────────────────────────────────────────────
# PANTALLA DE PRUEBA DE MANDOS REMASTERIZADA (ControllerTestScreen)
# ─────────────────────────────────────────────────────────────────────────────

class ControllerTestScreen(Screen):
    KEYMAP = {
        273: "up",    274: "down",  275: "right", 276: "left",
        13:  "a",     27:  "b",     ord('x'): "x", ord('y'): "y",
        ord(' '): "a",
        1073741928: "up",   1073741929: "down",
        1073741930: "left", 1073741931: "right",
        1073741925: "a",    1073741924: "b",
        1073741922: "x",    1073741921: "y",
        1073741939: "lb",   1073741940: "rb",
        1073741941: "lt",   1073741942: "rt",
        1073741943: "select", 1073741944: "start",
        1073741945: "l3",   1073741946: "r3",
    }

    _JOY_BTN = {
        0: "a", 1: "b", 2: "x", 3: "y",
        4: "lb", 5: "rb", 6: "lt", 7: "rt",
        8: "select", 9: "start",
        10: "l3", 11: "r3",
        12: "up", 13: "down", 14: "left", 15: "right",
    }

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._pressed = set()
        self._btn_labels = {}
        self._last_pressed = "Ninguno"
        self._ls = [0.0, 0.0]
        self._rs = [0.0, 0.0]
        self._build()

        Window.bind(on_key_down=self._kdown, on_key_up=self._kup)
        try:
            Window.bind(
                on_joy_button_down=self._joy_down,
                on_joy_button_up=self._joy_up,
                on_joy_hat=self._joy_hat,
                on_joy_axis=self._joy_axis,
            )
        except Exception:
            pass

    def on_enter(self):
        play_sound("Controller.wav")
        self._pressed.clear()
        self._ls = [0.0, 0.0]
        self._rs = [0.0, 0.0]
        self._last_pressed = "Ninguno"
        self._status.text = "Presiona cualquier botón o mueve los sticks"
        self._status.color = TEXT_MAIN
        self._redraw_pad()

    def _build(self):
        root = FloatLayout()

        with root.canvas.before:
            self._bg_col = Color(*BG)
            self._bg = Rectangle(pos=root.pos, size=root.size)
        root.bind(pos=lambda *a: setattr(self._bg, "pos", root.pos),
                  size=lambda *a: setattr(self._bg, "size", root.size))

        topbar = BoxLayout(
            orientation="horizontal",
            size_hint=(1, None),
            height=dp(56),
            padding=[dp(28), dp(10)],
            pos_hint={"top": 1},
        )
        self._title = Label(
            text="Probar dispositivos de control",
            font_size=dp(19),
            bold=True,
            color=TEXT_MAIN,
            halign="left",
            valign="middle",
        )
        self._title.bind(size=lambda inst, val: setattr(inst, "text_size", val))
        topbar.add_widget(self._title)

        btn_back = Button(
            text="Volver",
            size_hint=(None, 1),
            width=dp(120),
            background_normal="",
            background_color=SEL_CYAN,
            color=WHITE,
            bold=True,
        )
        btn_back.bind(on_release=lambda *a: self._go_back())
        topbar.add_widget(btn_back)
        root.add_widget(topbar)

        self._status = Label(
            text="Presiona cualquier botón o mueve los sticks",
            font_size=dp(15),
            bold=True,
            color=TEXT_MAIN,
            halign="center",
            valign="middle",
            size_hint=(1, None),
            height=dp(30),
            pos_hint={"center_x": 0.5, "top": 0.89},
        )
        root.add_widget(self._status)

        self._pad = Widget(size_hint=(0.90, 0.68), pos_hint={"center_x": 0.5, "center_y": 0.48})
        self._pad.bind(pos=self._redraw_pad, size=self._redraw_pad)
        root.add_widget(self._pad)

        labels_cfg = ["A", "B", "X", "Y", "L", "R", "ZL", "ZR", "-", "+"]
        for name in labels_cfg:
            lbl = Label(
                text=name,
                font_size=dp(12),
                bold=True,
                color=WHITE,
                halign="center",
                valign="middle",
                size_hint=(None, None),
                size=(dp(36), dp(36)),
            )
            root.add_widget(lbl)
            self._btn_labels[name.lower()] = lbl

        self._stick_info = Label(
            text="Stick Izq: (0.00, 0.00)    |    Stick Der: (0.00, 0.00)",
            font_size=dp(13),
            bold=True,
            color=TEXT_SUB,
            halign="center",
            size_hint=(1, None),
            height=dp(26),
            pos_hint={"center_x": 0.5, "y": 0.07},
        )
        root.add_widget(self._stick_info)

        self._hint = Label(
            text="Toca 'Volver' o mantén ESC / B para regresar al menú",
            font_size=dp(12),
            color=TEXT_SUB,
            halign="center",
            size_hint=(1, None),
            height=dp(22),
            pos_hint={"center_x": 0.5, "y": 0.025},
        )
        root.add_widget(self._hint)

        self.add_widget(root)

    def apply_theme(self):
        self._bg_col.rgba = BG
        self._title.color = TEXT_MAIN
        self._status.color = TEXT_MAIN
        self._stick_info.color = TEXT_SUB
        self._hint.color = TEXT_SUB
        self._redraw_pad()

    def _redraw_pad(self, *a):
        pw = self._pad
        pw.canvas.clear()
        if pw.width <= 10 or pw.height <= 10:
            return

        cx, cy = pw.center_x, pw.center_y
        unit = min(pw.width * 0.46, pw.height * 0.52)

        body_w = unit * 1.95
        body_h = unit * 1.05
        bx = cx - body_w / 2
        by = cy - body_h / 2

        c_body   = (0.16, 0.17, 0.20, 1)
        c_grip   = (0.13, 0.14, 0.17, 1)
        c_idle   = (0.24, 0.25, 0.30, 1)
        c_border = (0.32, 0.34, 0.40, 1)

        with pw.canvas:
            Color(0, 0, 0, 0.22)
            RoundedRectangle(pos=(bx + dp(3), by - dp(6)), size=(body_w, body_h), radius=[unit * 0.28])

            for key, gx in [("lt", bx + body_w * 0.10), ("rt", bx + body_w * 0.72)]:
                active = key in self._pressed
                Color(*(SEL_CYAN if active else (0.20, 0.21, 0.25, 1)))
                RoundedRectangle(
                    pos=(gx, by + body_h * 0.96),
                    size=(body_w * 0.18, unit * 0.14),
                    radius=[dp(10), dp(10), 0, 0],
                )
                self._pos_label("zl" if key == "lt" else "zr", gx + body_w * 0.09, by + body_h * 1.03, active)

            for key, gx in [("lb", bx + body_w * 0.08), ("rb", bx + body_w * 0.70)]:
                active = key in self._pressed
                Color(*(SEL_CYAN if active else (0.26, 0.27, 0.32, 1)))
                RoundedRectangle(
                    pos=(gx, by + body_h * 0.88),
                    size=(body_w * 0.22, unit * 0.12),
                    radius=[dp(8)],
                )
                self._pos_label("l" if key == "lb" else "r", gx + body_w * 0.11, by + body_h * 0.94, active)

            Color(*c_grip)
            Ellipse(pos=(bx + body_w * 0.02, by - unit * 0.14), size=(unit * 0.62, unit * 0.78))
            Ellipse(pos=(bx + body_w * 0.66, by - unit * 0.14), size=(unit * 0.62, unit * 0.78))

            Color(*c_body)
            RoundedRectangle(pos=(bx, by), size=(body_w, body_h), radius=[unit * 0.26])
            Color(*c_border)
            Line(rounded_rectangle=[bx, by, body_w, body_h, unit * 0.26], width=dp(1.5))

            Color(0.12, 0.13, 0.15, 1)
            RoundedRectangle(
                pos=(cx - unit * 0.32, by + body_h * 0.22),
                size=(unit * 0.64, body_h * 0.68),
                radius=[dp(12)],
            )

            for key, sx, lbl_k in [("select", cx - unit * 0.18, "-"), ("start", cx + unit * 0.18, "+")]:
                active = key in self._pressed
                sy = by + body_h * 0.72
                r_btn = unit * 0.055
                Color(*(SEL_CYAN if active else c_idle))
                Ellipse(pos=(sx - r_btn, sy - r_btn), size=(r_btn * 2, r_btn * 2))
                self._pos_label(lbl_k, sx, sy, active)

            ls_cx = bx + body_w * 0.22
            ls_cy = by + body_h * 0.62
            self._draw_stick(ls_cx, ls_cy, unit, self._ls, "l3" in self._pressed)

            dp_cx = bx + body_w * 0.34
            dp_cy = by + body_h * 0.32
            arm = unit * 0.085
            Color(0.11, 0.12, 0.14, 1)
            RoundedRectangle(pos=(dp_cx - arm * 0.55, dp_cy - arm * 1.55), size=(arm * 1.1, arm * 3.1), radius=[dp(4)])
            RoundedRectangle(pos=(dp_cx - arm * 1.55, dp_cy - arm * 0.55), size=(arm * 3.1, arm * 1.1), radius=[dp(4)])

            dpad_dirs = [
                ("up",    dp_cx, dp_cy + arm * 1.05),
                ("down",  dp_cx, dp_cy - arm * 1.05),
                ("left",  dp_cx - arm * 1.05, dp_cy),
                ("right", dp_cx + arm * 1.05, dp_cy),
            ]
            for d_key, dx, dy in dpad_dirs:
                if d_key in self._pressed:
                    Color(*SEL_CYAN)
                    RoundedRectangle(pos=(dx - arm * 0.45, dy - arm * 0.45), size=(arm * 0.9, arm * 0.9), radius=[dp(3)])

            ab_cx = bx + body_w * 0.78
            ab_cy = by + body_h * 0.60
            dist = unit * 0.165
            r_face = unit * 0.078
            face_btns = [
                ("x", ab_cx, ab_cy + dist, (0.08, 0.58, 0.95, 1)),
                ("b", ab_cx, ab_cy - dist, (0.95, 0.62, 0.08, 1)),
                ("y", ab_cx - dist, ab_cy, (0.12, 0.80, 0.32, 1)),
                ("a", ab_cx + dist, ab_cy, (0.92, 0.14, 0.20, 1)),
            ]
            for f_key, fx, fy, active_col in face_btns:
                active = f_key in self._pressed
                Color(*(active_col if active else c_idle))
                Ellipse(pos=(fx - r_face, fy - r_face), size=(r_face * 2, r_face * 2))
                Color(*c_border)
                Line(circle=(fx, fy, r_face), width=dp(1.2))
                self._pos_label(f_key, fx, fy, active)

            rs_cx = bx + body_w * 0.66
            rs_cy = by + body_h * 0.32
            self._draw_stick(rs_cx, rs_cy, unit, self._rs, "r3" in self._pressed)

    def _draw_stick(self, scx, scy, unit, vec, pressed):
        r_base = unit * 0.155
        r_cap  = unit * 0.105
        Color(0.10, 0.11, 0.13, 1)
        Ellipse(pos=(scx - r_base, scy - r_base), size=(r_base * 2, r_base * 2))
        Color(0.28, 0.30, 0.36, 1)
        Line(circle=(scx, scy, r_base), width=dp(1.3))

        ox = vec[0] * (r_base - r_cap * 0.55)
        oy = -vec[1] * (r_base - r_cap * 0.55)
        moved = pressed or abs(vec[0]) > 0.12 or abs(vec[1]) > 0.12

        Color(*(SEL_CYAN if moved else (0.24, 0.25, 0.30, 1)))
        Ellipse(pos=(scx + ox - r_cap, scy + oy - r_cap), size=(r_cap * 2, r_cap * 2))
        Color(0.14, 0.15, 0.18, 1)
        Line(circle=(scx + ox, scy + oy, r_cap * 0.72), width=dp(1.2))

    def _pos_label(self, key, x, y, active):
        lbl = self._btn_labels.get(key)
        if not lbl:
            return
        lbl.center_x = x
        lbl.center_y = y
        lbl.color = WHITE if active else (0.78, 0.80, 0.85, 1)

    def _press(self, name):
        if not name:
            return
        self._pressed.add(name)
        self._last_pressed = name.upper()
        self._status.text = f"Botón presionado: {self._last_pressed}"
        self._status.color = SEL_CYAN
        self._redraw_pad()

    def _release(self, name):
        if not name:
            return
        self._pressed.discard(name)
        if not self._pressed:
            self._status.text = f"Último botón: {self._last_pressed}"
            self._status.color = TEXT_MAIN
        self._redraw_pad()

    def _kdown(self, window, key, scancode, codepoint, modifier):
        if self.manager and self.manager.current != "controller_test":
            return False
        if key == 27 and "b" not in self._pressed:
            Clock.schedule_once(lambda dt: self._go_back(), 0.05)
            return True
        self._press(self.KEYMAP.get(key))
        return True

    def _kup(self, window, key, *a):
        if self.manager and self.manager.current != "controller_test":
            return False
        self._release(self.KEYMAP.get(key))
        return False

    def _joy_down(self, window, stickid, buttonid):
        if self.manager and self.manager.current != "controller_test":
            return
        self._press(self._JOY_BTN.get(buttonid))

    def _joy_up(self, window, stickid, buttonid):
        if self.manager and self.manager.current != "controller_test":
            return
        self._release(self._JOY_BTN.get(buttonid))

    def _joy_hat(self, window, stickid, hatid, value):
        if self.manager and self.manager.current != "controller_test":
            return
        x, y = value
        for btn, cond in [("left", x < 0), ("right", x > 0), ("up", y > 0), ("down", y < 0)]:
            if cond:
                self._press(btn)
            else:
                self._release(btn)

    def _joy_axis(self, window, stickid, axisid, value):
        if self.manager and self.manager.current != "controller_test":
            return
        norm = max(-1.0, min(1.0, value / 32768.0 if abs(value) > 1.5 else float(value)))
        if abs(norm) < 0.08:
            norm = 0.0

        if axisid == 0:
            self._ls[0] = norm
        elif axisid == 1:
            self._ls[1] = norm
        elif axisid == 2:
            self._rs[0] = norm
        elif axisid == 3:
            self._rs[1] = norm
        elif axisid == 4:
            self._press("lt") if norm > 0.45 else self._release("lt")
        elif axisid == 5:
            self._press("rt") if norm > 0.45 else self._release("rt")

        self._stick_info.text = (
            f"Stick Izq: ({self._ls[0]:+.2f}, {-self._ls[1]:+.2f})    |    "
            f"Stick Der: ({self._rs[0]:+.2f}, {-self._rs[1]:+.2f})"
        )
        self._redraw_pad()

    def _go_back(self):
        play_sound("Enter & Back.wav")
        if self.manager:
            self.manager.current = "home"


# ─────────────────────────────────────────────────────────────────────────────
# APLICACIÓN PRINCIPAL
# ─────────────────────────────────────────────────────────────────────────────


def enforce_60fps_cap():
    try:
        Config.set("graphics", "maxfps", "60")
        from kivy.core.window import Window as _W
        if hasattr(_W, "maxfps"):
            _W.maxfps = 60
    except Exception:
        pass

class SwitchLauncherApp(App):
    title = "NXDeck"

    def _config_path(self):
        return os.path.join(self.user_data_dir, "config.json")

    def load_config(self):
        default = {
            "force_mode": "auto",
            "dark_mode": False,
            "brightness": 0.80,
            "imported_apps": [],
            "hidden_apps": [],
            "sound_enabled": True,
        }
        try:
            with open(self._config_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                default.update(data)
        except Exception:
            pass
        self.config_data = default

    def save_config(self):
        try:
            os.makedirs(self.user_data_dir, exist_ok=True)
            with open(self._config_path(), "w", encoding="utf-8") as f:
                json.dump(self.config_data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def refresh_screens(self):
        try:
            for name in ("home", "settings", "controller_test", "import_apps"):
                s = self.root.get_screen(name)
                if hasattr(s, "apply_theme"):
                    s.apply_theme()
        except Exception:
            pass

    def handle_action(self, action, data=None):
        if action in ("settings", "controller_test", "import_apps"):
            try:
                self.root.current = action
                return True
            except Exception:
                return False
        if action == "quit":
            try:
                self.stop()
                return True
            except Exception:
                return False
        return False

    def open_system_settings(self, kind):
        kind = (kind or "").lower()
        if not kind:
            return False

        if platform.system() == "Windows":
            uri_map = {
                "wifi": "ms-settings:network-wifi",
                "network": "ms-settings:network",
                "bluetooth": "ms-settings:bluetooth",
                "display": "ms-settings:display",
            }
            uri = uri_map.get(kind)
            if uri:
                try:
                    os.startfile(uri)
                    return True
                except Exception:
                    return False

        if not IS_PC:
            action_map = {
                "wifi": "android.settings.WIFI_SETTINGS",
                "network": "android.settings.WIRELESS_SETTINGS",
                "bluetooth": "android.settings.BLUETOOTH_SETTINGS",
                "display": "android.settings.DISPLAY_SETTINGS",
            }
            act = action_map.get(kind)
            if act:
                try:
                    from jnius import autoclass
                    PythonActivity = autoclass("org.kivy.android.PythonActivity")
                    Intent = autoclass("android.content.Intent")
                    intent = Intent(act)
                    intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    PythonActivity.mActivity.startActivity(intent)
                    return True
                except Exception:
                    try:
                        subprocess.Popen(["am", "start", "-a", act],
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        return True
                    except Exception:
                        return False
        return False

    def set_system_brightness(self, value_0_1):
        try:
            v = max(0.0, min(1.0, float(value_0_1)))
        except Exception:
            return False

        if not IS_PC:
            level = int(round(255 * v))
            try:
                subprocess.Popen(
                    ["settings", "put", "system", "screen_brightness", str(level)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return True
            except Exception:
                return False
        return False

    def build(self):
        self.load_config()
        apply_theme_from_config()
        sm = ScreenManager(transition=FadeTransition(duration=0.28))
        sm.add_widget(BootScreen(name="boot"))
        sm.add_widget(HomeScreen(name="home"))
        sm.add_widget(SettingsScreen(name="settings"))
        sm.add_widget(ControllerTestScreen(name="controller_test"))
        sm.add_widget(ImportAppsScreen(name="import_apps"))
        sm.current = "boot"
        return sm

    def on_resume(self):
        resume_overlay_if_pending()
        _commit_all_active_sessions()
        try:
            self.root.get_screen("home").refresh_playtime()
        except Exception:
            pass
        return True

    def on_start(self):
        if is_linux_desktop():
            try:
                request_and_start_overlay()
            except Exception as e:
                print(f"Error auto-iniciando overlay en Linux: {e}")
        try:
            from android.runnable import run_on_ui_thread
            from jnius import autoclass
            View = autoclass("android.view.View")

            @run_on_ui_thread
            def _fs():
                act = autoclass("org.kivy.android.PythonActivity").mActivity
                d = act.getWindow().getDecorView()
                f = (View.SYSTEM_UI_FLAG_FULLSCREEN
                     | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                     | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY)
                d.setSystemUiVisibility(f)

            _fs()
        except Exception:
            pass


if __name__ == "__main__":
    app_inst = SwitchLauncherApp()
    if platform.system() == "Linux" and hasattr(signal, "SIGUSR1"):
        def _bring_to_front(*_a):
            def _do(dt):
                try:
                    if IS_PC:
                        Window.borderless = True
                        Window.fullscreen = "auto"
                    Window.raise_window()
                    if app_inst.root:
                        app_inst.root.current = "home"
                except Exception:
                    pass
            Clock.schedule_once(_do, 0)
        try:
            signal.signal(signal.SIGUSR1, _bring_to_front)
        except Exception:
            pass
    try:
        start_linux_controller_fallback()
        app_inst.run()
    finally:
        _commit_all_active_sessions()
        stop_linux_controller_fallback()
        stop_overlay()