# -*- coding: utf-8 -*-
"""
Servicio del menu flotante de NXDeck (corre como servicio de python-for-android).

Notas importantes:
- El servicio corre en OTRO proceso: no hay PythonActivity ni Kivy. Todo el UI se hace
  con vistas nativas de Android, y SIEMPRE en el hilo principal (Handler + Looper.getMainLooper()).
- Colores ARGB como 0xCC0AB9E6 no entran en un int de Java (con signo): se convierten con argb().
"""
import time
import datetime
import traceback

from jnius import autoclass, cast, PythonJavaClass, java_method

PythonService = autoclass('org.kivy.android.PythonService')
Context = autoclass('android.content.Context')
WindowManager = autoclass('android.view.WindowManager')
LayoutParams = autoclass('android.view.WindowManager$LayoutParams')
PixelFormat = autoclass('android.graphics.PixelFormat')
Gravity = autoclass('android.view.Gravity')
Button = autoclass('android.widget.Button')
TextView = autoclass('android.widget.TextView')
LinearLayout = autoclass('android.widget.LinearLayout')
LLParams = autoclass('android.widget.LinearLayout$LayoutParams')
GradientDrawable = autoclass('android.graphics.drawable.GradientDrawable')
Intent = autoclass('android.content.Intent')
IntentFilter = autoclass('android.content.IntentFilter')
AudioManager = autoclass('android.media.AudioManager')
Settings = autoclass('android.provider.Settings')
SettingsSystem = autoclass('android.provider.Settings$System')
Uri = autoclass('android.net.Uri')
BuildVersion = autoclass('android.os.Build$VERSION')
Looper = autoclass('android.os.Looper')
Handler = autoclass('android.os.Handler')
InputDevice = autoclass('android.view.InputDevice')

WRAP = -2  # ViewGroup.LayoutParams.WRAP_CONTENT

# ── Log (logcat: tag NXDeckOverlay + archivo overlay_log.txt que lee la app) ──
Log = autoclass('android.util.Log')
LOG_TAG = "NXDeckOverlay"
_LOG_PATH = None


def _log_path():
    global _LOG_PATH
    if _LOG_PATH is None:
        try:
            _LOG_PATH = str(PythonService.mService.getFilesDir().getAbsolutePath()) + "/overlay_log.txt"
        except Exception:
            _LOG_PATH = ""
    return _LOG_PATH


def log(msg, reset=False):
    try:
        Log.i(LOG_TAG, str(msg))
    except Exception:
        pass
    path = _log_path()
    if not path:
        return
    try:
        with open(path, "w" if reset else "a", encoding="utf-8") as f:
            f.write(datetime.datetime.now().strftime("%H:%M:%S ") + str(msg) + "\n")
    except Exception:
        pass


def log_exc(where=""):
    import re
    tb = re.sub(r'File "[^"]*/([^/"]+)"', r'File "\1"', traceback.format_exc())
    log("ERROR " + where + "\n" + tb)


JString = autoclass('java.lang.String')


def cs(text):
    """str -> CharSequence de Java (setText tiene varias sobrecargas y falla con str plano)."""
    return cast('java.lang.CharSequence', JString(text))


def set_text(view, text):
    """setText con varios intentos: pyjnius a veces no resuelve la sobrecarga con str."""
    last = None
    for make in (lambda: cs(text), lambda: JString(text), lambda: text):
        try:
            view.setText(make())
            return
        except Exception as e:
            last = e
    raise last


def argb(v):
    """0xAARRGGBB -> int con signo (lo que espera Java)."""
    return v - 0x100000000 if v > 0x7FFFFFFF else v


# ── Puentes Python -> Java ────────────────────────────────────────────────
_keep = set()  # evita que el recolector borre los proxies mientras Java los usa


class PyRunnable(PythonJavaClass):
    __javainterfaces__ = ['java/lang/Runnable']

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        _keep.add(self)

    @java_method('()V')
    def run(self):
        try:
            self.fn()
        except Exception:
            log_exc()
        finally:
            _keep.discard(self)


class OnClick(PythonJavaClass):
    __javainterfaces__ = ['android/view/View$OnClickListener']

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    @java_method('(Landroid/view/View;)V')
    def onClick(self, v):
        try:
            self.fn()
        except Exception:
            log_exc()


class OnTouch(PythonJavaClass):
    __javainterfaces__ = ['android/view/View$OnTouchListener']

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    @java_method('(Landroid/view/View;Landroid/view/MotionEvent;)Z')
    def onTouch(self, v, event):
        try:
            return bool(self.fn(v, event))
        except Exception:
            log_exc()
            return False


class OverlayManager:
    MENU_W_DP = 270
    BTN_DP = 56

    def __init__(self):
        self.service = PythonService.mService
        self.wm = self.service.getSystemService(Context.WINDOW_SERVICE)
        self.handler = Handler(Looper.getMainLooper())
        self.density = float(self.service.getResources().getDisplayMetrics().density)
        self.alive = True

        self.floating_btn = None
        self.btn_params = None
        self.menu_layout = None
        self.menu_params = None
        self.menu_visible = False
        self._last_outside = 0.0
        self._listeners = []  # referencias a listeners para que no los borre el GC

        self.lbl_time = self.lbl_bat = self.lbl_temp = None
        self.lbl_net = self.lbl_pad = self.lbl_vol = self.lbl_bri = None

    # ── utilidades ────────────────────────────────────────────────────────
    def dp(self, v):
        return int(v * self.density + 0.5)

    def post(self, fn, delay_ms=0):
        r = PyRunnable(fn)
        if delay_ms > 0:
            self.handler.postDelayed(r, delay_ms)
        else:
            self.handler.post(r)

    def _window_type(self):
        return (LayoutParams.TYPE_APPLICATION_OVERLAY
                if BuildVersion.SDK_INT >= 26 else LayoutParams.TYPE_PHONE)

    def _rounded(self, color, radius_dp, oval=False):
        d = GradientDrawable()
        if oval:
            d.setShape(1)  # OVAL
        else:
            d.setCornerRadius(float(self.dp(radius_dp)))
        d.setColor(argb(color))
        return d

    def _screen(self):
        dm = self.service.getResources().getDisplayMetrics()
        return int(dm.widthPixels), int(dm.heightPixels)

    # ── arranque ──────────────────────────────────────────────────────────
    def start(self):
        log("OverlayManager listo (densidad %.2f), publicando boton" % self.density)
        self.post(self.show_floating_button)

    # ── boton flotante (arrastrable) ──────────────────────────────────────
    def show_floating_button(self):
        if self.floating_btn is not None:
            return
        size = self.dp(self.BTN_DP)

        btn = TextView(self.service)
        set_text(btn, u"\u2302")
        btn.setTextSize(24.0)
        btn.setTextColor(argb(0xFFFFFFFF))
        btn.setGravity(Gravity.CENTER)
        btn.setBackground(self._rounded(0xCC0AB9E6, 0, oval=True))

        params = LayoutParams(
            size, size, self._window_type(),
            LayoutParams.FLAG_NOT_FOCUSABLE | LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT,
        )
        params.gravity = Gravity.TOP | Gravity.LEFT
        params.x = self.dp(12)
        params.y = self.dp(80)

        state = {"dx": 0.0, "dy": 0.0, "px": 0, "py": 0, "moved": False}
        slop = self.dp(8)

        def on_touch(v, ev):
            a = ev.getAction()
            if a == 0:  # DOWN
                state.update(dx=ev.getRawX(), dy=ev.getRawY(),
                             px=params.x, py=params.y, moved=False)
                return True
            if a == 2:  # MOVE
                mx = ev.getRawX() - state["dx"]
                my = ev.getRawY() - state["dy"]
                if abs(mx) > slop or abs(my) > slop:
                    state["moved"] = True
                if state["moved"]:
                    params.x = int(state["px"] + mx)
                    params.y = int(state["py"] + my)
                    self.wm.updateViewLayout(btn, params)
                    if self.menu_visible:
                        self._place_menu()
                return True
            if a == 1:  # UP
                if not state["moved"]:
                    self.toggle_menu()
                return True
            return False

        lst = OnTouch(on_touch)
        self._listeners.append(lst)
        btn.setOnTouchListener(lst)

        self.floating_btn = btn
        self.btn_params = params
        self.wm.addView(btn, params)
        log("Boton flotante agregado en (%d, %d)" % (params.x, params.y))

    # ── menu ──────────────────────────────────────────────────────────────
    def toggle_menu(self):
        if self.menu_visible:
            self.hide_menu()
        elif time.time() - self._last_outside > 0.35:
            self.show_menu()

    def _tv(self, text, size=14.0, bold=False, color=0xFFFFFFFF):
        t = TextView(self.service)
        set_text(t, text)
        t.setTextSize(size)
        t.setTextColor(argb(color))
        if bold:
            t.setTypeface(t.getTypeface(), 1)
        return t

    def _btn(self, text, fn, bg=0xFF2A2A38, fg=0xFFFFFFFF):
        b = Button(self.service)
        set_text(b, text)
        b.setAllCaps(False)
        b.setTextColor(argb(fg))
        b.setBackground(self._rounded(bg, 10))
        b.setPadding(self.dp(10), 0, self.dp(10), 0)
        lst = OnClick(fn)
        self._listeners.append(lst)
        b.setOnClickListener(lst)
        return b

    def _row_with_buttons(self, label, on_minus, on_plus):
        row = LinearLayout(self.service)
        row.setOrientation(LinearLayout.HORIZONTAL)
        row.setGravity(Gravity.CENTER_VERTICAL)
        lbl = self._tv(label)
        row.addView(lbl, LLParams(0, WRAP, 1.0))
        size = self.dp(44)
        for txt, fn in ((u"\u2212", on_minus), (u"+", on_plus)):
            b = self._btn(txt, fn)
            lp = LLParams(size, size)
            lp.setMargins(self.dp(6), 0, 0, 0)
            row.addView(b, lp)
        return row, lbl

    def show_menu(self):
        if self.menu_layout is not None:
            return
        pad = self.dp(14)

        menu = LinearLayout(self.service)
        menu.setOrientation(LinearLayout.VERTICAL)
        menu.setBackground(self._rounded(0xF01A1A24, 16))
        menu.setPadding(pad, pad, pad, pad)

        def add(view, top=6):
            lp = LLParams(-1, WRAP)
            lp.setMargins(0, self.dp(top), 0, 0)
            menu.addView(view, lp)

        add(self._tv("NXDeck", 17.0, bold=True), 0)
        self.lbl_time = self._tv("")
        self.lbl_bat = self._tv("")
        self.lbl_temp = self._tv("")
        self.lbl_net = self._tv("")
        self.lbl_pad = self._tv("")
        for v in (self.lbl_time, self.lbl_bat, self.lbl_temp, self.lbl_net, self.lbl_pad):
            add(v)

        row_vol, self.lbl_vol = self._row_with_buttons(
            "", lambda: self.change_volume(-1), lambda: self.change_volume(+1))
        add(row_vol, 10)
        row_bri, self.lbl_bri = self._row_with_buttons(
            "", lambda: self.change_brightness(-1), lambda: self.change_brightness(+1))
        add(row_bri, 6)

        home = self._btn("Volver al Launcher", self.return_to_launcher, bg=0xFF0AB9E6)
        lp = LLParams(-1, self.dp(44))
        lp.setMargins(0, self.dp(12), 0, 0)
        menu.addView(home, lp)

        close = self._btn("Cerrar Overlay", self.stop_service, bg=0xFF3A1F24, fg=0xFFFF7777)
        lp = LLParams(-1, self.dp(44))
        lp.setMargins(0, self.dp(8), 0, 0)
        menu.addView(close, lp)

        # tocar fuera del menu lo cierra
        def on_menu_touch(v, ev):
            if ev.getAction() == 4:  # ACTION_OUTSIDE
                self._last_outside = time.time()
                self.hide_menu()
                return True
            return False

        lst = OnTouch(on_menu_touch)
        self._listeners.append(lst)
        menu.setOnTouchListener(lst)

        params = LayoutParams(
            self.dp(self.MENU_W_DP), WRAP, self._window_type(),
            LayoutParams.FLAG_NOT_FOCUSABLE
            | LayoutParams.FLAG_NOT_TOUCH_MODAL
            | LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH,
            PixelFormat.TRANSLUCENT,
        )
        params.gravity = Gravity.TOP | Gravity.LEFT

        self.menu_layout = menu
        self.menu_params = params
        self._place_menu(add_view=True)
        self.menu_visible = True
        log("Menu mostrado")
        self.update_stats()
        self.post(self._tick, 1000)

    def _place_menu(self, add_view=False):
        sw, sh = self._screen()
        mw = self.dp(self.MENU_W_DP)
        gap = self.dp(8)
        bx, by = self.btn_params.x, self.btn_params.y
        x = bx + self.dp(self.BTN_DP) + gap
        if x + mw > sw:
            x = max(0, bx - gap - mw)
        y = max(0, min(by, sh - self.dp(380)))
        self.menu_params.x = x
        self.menu_params.y = y
        if add_view:
            self.wm.addView(self.menu_layout, self.menu_params)
        else:
            self.wm.updateViewLayout(self.menu_layout, self.menu_params)

    def hide_menu(self):
        self.menu_visible = False
        if self.menu_layout is not None:
            try:
                self.wm.removeView(self.menu_layout)
            except Exception:
                log_exc()
            self.menu_layout = None
        self.lbl_time = self.lbl_bat = self.lbl_temp = None
        self.lbl_net = self.lbl_pad = self.lbl_vol = self.lbl_bri = None

    def _tick(self):
        if not (self.alive and self.menu_visible and self.menu_layout is not None):
            return
        self.update_stats()
        self.post(self._tick, 1000)

    # ── datos del sistema ─────────────────────────────────────────────────
    def _set(self, lbl, text):
        if lbl is not None:
            set_text(lbl, text)

    def update_stats(self):
        # hora
        self._set(self.lbl_time, u"\U0001F552 " + datetime.datetime.now().strftime("%H:%M"))

        # bateria + temperatura
        try:
            bi = self.service.registerReceiver(None, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
            level = bi.getIntExtra("level", -1)
            scale = bi.getIntExtra("scale", -1)
            status = bi.getIntExtra("status", -1)
            temp = bi.getIntExtra("temperature", 0)
            if level >= 0 and scale > 0:
                pct = int(level * 100 / float(scale))
                chg = u" \u00b7 Cargando" if status in (2, 5) else ""
                self._set(self.lbl_bat, u"\U0001F50B Bater\u00eda: %d%%%s" % (pct, chg))
            if temp > 0:
                self._set(self.lbl_temp, u"\U0001F321 Temperatura: %.1f \u00b0C" % (temp / 10.0))
        except Exception:
            self._set(self.lbl_bat, u"\U0001F50B Bater\u00eda: n/d")

        # red
        try:
            cm = self.service.getSystemService(Context.CONNECTIVITY_SERVICE)
            info = cm.getActiveNetworkInfo()
            if info is not None and info.isConnected():
                t = info.getType()
                txt = "Wi-Fi" if t == 1 else ("Datos m\u00f3viles" if t == 0 else "Conectado")
            else:
                txt = "Sin conexi\u00f3n"
            self._set(self.lbl_net, u"\U0001F4F6 Red: " + txt)
        except Exception:
            self._set(self.lbl_net, u"\U0001F4F6 Red: n/d")

        # mandos conectados (InputDevice, no solo emparejados)
        try:
            names = []
            for did in InputDevice.getDeviceIds():
                d = InputDevice.getDevice(did)
                if d is None or d.isVirtual():
                    continue
                src = d.getSources()
                if (src & 0x401) == 0x401 or (src & 0x01000010) == 0x01000010:
                    names.append(str(d.getName()))
            if names:
                extra = " (+%d)" % (len(names) - 1) if len(names) > 1 else ""
                self._set(self.lbl_pad, u"\U0001F3AE Mando: " + names[0] + extra)
            else:
                self._set(self.lbl_pad, u"\U0001F3AE Mando: ninguno conectado")
        except Exception:
            self._set(self.lbl_pad, u"\U0001F3AE Mando: n/d")

        # volumen
        try:
            self._set(self.lbl_vol, u"\U0001F50A Volumen: %d%%" % self._volume_pct())
        except Exception:
            self._set(self.lbl_vol, u"\U0001F50A Volumen: n/d")

        # brillo
        try:
            pct = self._brightness_pct()
            note = "" if SettingsSystem.canWrite(self.service) else " (toc\u00e1 para dar permiso)"
            self._set(self.lbl_bri, u"\u2600 Brillo: %d%%%s" % (pct, note))
        except Exception:
            self._set(self.lbl_bri, u"\u2600 Brillo: n/d")

    # ── volumen ───────────────────────────────────────────────────────────
    def _audio(self):
        return self.service.getSystemService(Context.AUDIO_SERVICE)

    def _volume_pct(self):
        am = self._audio()
        cur = am.getStreamVolume(AudioManager.STREAM_MUSIC)
        mx = max(1, am.getStreamMaxVolume(AudioManager.STREAM_MUSIC))
        return int(cur * 100 / float(mx))

    def change_volume(self, direction):
        try:
            am = self._audio()
            mx = am.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
            cur = am.getStreamVolume(AudioManager.STREAM_MUSIC)
            new = max(0, min(mx, cur + direction))
            am.setStreamVolume(AudioManager.STREAM_MUSIC, new, 0)
        except Exception:
            log_exc()
        self.update_stats()

    # ── brillo ────────────────────────────────────────────────────────────
    def _brightness_pct(self):
        res = self.service.getContentResolver()
        val = SettingsSystem.getInt(res, SettingsSystem.SCREEN_BRIGHTNESS, 128)
        return int(val * 100 / 255.0)

    def change_brightness(self, direction):
        try:
            if not SettingsSystem.canWrite(self.service):
                self._open_write_settings()
                return
            res = self.service.getContentResolver()
            cur = SettingsSystem.getInt(res, SettingsSystem.SCREEN_BRIGHTNESS, 128)
            new = max(5, min(255, cur + direction * 26))  # pasos de ~10%
            SettingsSystem.putInt(res, SettingsSystem.SCREEN_BRIGHTNESS_MODE, 0)  # manual
            SettingsSystem.putInt(res, SettingsSystem.SCREEN_BRIGHTNESS, new)
        except Exception:
            log_exc()
        self.update_stats()

    def _open_write_settings(self):
        try:
            i = Intent(Settings.ACTION_MANAGE_WRITE_SETTINGS,
                       Uri.parse("package:" + str(self.service.getPackageName())))
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            self.hide_menu()
            self.service.startActivity(i)
        except Exception:
            log_exc()

    # ── acciones ──────────────────────────────────────────────────────────
    def return_to_launcher(self):
        self.hide_menu()
        try:
            pm = self.service.getPackageManager()
            intent = pm.getLaunchIntentForPackage(self.service.getPackageName())
            if intent is not None:
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_REORDER_TO_FRONT)
                self.service.startActivity(intent)
        except Exception:
            log_exc()

    def stop_service(self):
        self.alive = False
        self.hide_menu()
        if self.floating_btn is not None:
            try:
                self.wm.removeView(self.floating_btn)
            except Exception:
                log_exc()
            self.floating_btn = None
        try:
            self.service.stopSelf()
        except Exception:
            log_exc()


# p4a puede ejecutar el servicio con un __name__ distinto de '__main__': se arranca siempre.
overlay = None
try:
    log("Servicio overlay iniciando (SDK %s)" % BuildVersion.SDK_INT, reset=True)
    overlay = OverlayManager()
    overlay.start()
except Exception:
    log_exc("arranque")

while overlay is not None and overlay.alive:
    time.sleep(0.5)
log("Servicio overlay terminado")
