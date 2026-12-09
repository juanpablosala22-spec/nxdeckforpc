# -*- coding: utf-8 -*-
"""
NXDeck para Linux: deteccion de programas y ROMs, emuladores y caratulas.

Este modulo NO depende de Kivy: se puede probar solo (python3 linux_platform.py --scan).
Reemplaza en Linux al sistema de "importar apps" de Android:

  * Programas  -> archivos .desktop (XDG, Flatpak, Snap) con su icono.
  * Archivos   -> ROMs por extension / carpeta; al abrirlos se lanza el emulador del sistema.
  * Caratulas  -> primero las que ya tengas junto a la ROM (o de ES-DE/EmulationStation),
                  despues las de libretro-thumbnails (cache local en ~/.cache/nxdeck).

Personalizacion: ~/.config/nxdeck/emulators.json
    {"gba": ["mgba-qt", "-f", "{rom}"], "psx": ["duckstation-qt", "-batch", "--", "{rom}"]}
"""
import difflib
import hashlib
import html as _html
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

IMG_EXTS = (".png", ".jpg", ".jpeg", ".webp")
THUMBS_BASE = os.environ.get("NXDECK_THUMBS_URL", "https://thumbnails.libretro.com").rstrip("/")
COVER_KINDS = ("Named_Boxarts", "Named_Titles", "Named_Snaps")
INDEX_MAX_AGE = 30 * 24 * 3600


# ─────────────────────────────────────────────────────────────────────────────
# Rutas
# ─────────────────────────────────────────────────────────────────────────────
def home():
    return os.path.expanduser("~")


def _xdg(var, default):
    return os.environ.get(var) or os.path.join(home(), default)


def config_dir():
    return os.path.join(_xdg("XDG_CONFIG_HOME", ".config"), "nxdeck")


def cache_dir():
    return os.path.join(_xdg("XDG_CACHE_HOME", ".cache"), "nxdeck")


def data_dir():
    return os.path.join(_xdg("XDG_DATA_HOME", ".local/share"), "nxdeck")


def _mkdir(p):
    os.makedirs(p, exist_ok=True)
    return p


# ─────────────────────────────────────────────────────────────────────────────
# Sistemas y emuladores
# ─────────────────────────────────────────────────────────────────────────────
# lib  = nombre de la carpeta en thumbnails.libretro.com
# exts = extensiones propias del sistema; aliases = nombres de carpeta tipicos (sin espacios)
# emus = emuladores en orden de preferencia ("retroarch:<core>" usa RetroArch)
SYSTEMS = {
    "nes": dict(label="NES", lib="Nintendo - Nintendo Entertainment System",
                exts=[".nes", ".fds", ".unf", ".unif"], aliases=["nes", "famicom", "fc"],
                emus=["mesen", "retroarch:nestopia_libretro", "retroarch:fceumm_libretro"]),
    "snes": dict(label="SNES", lib="Nintendo - Super Nintendo Entertainment System",
                 exts=[".sfc", ".smc", ".fig", ".swc"], aliases=["snes", "sfc", "superfamicom", "supernintendo"],
                 emus=["snes9x", "retroarch:snes9x_libretro", "retroarch:bsnes_libretro"]),
    "gb": dict(label="Game Boy", lib="Nintendo - Game Boy",
               exts=[".gb"], aliases=["gb", "gameboy"],
               emus=["mgba", "retroarch:gambatte_libretro"]),
    "gbc": dict(label="Game Boy Color", lib="Nintendo - Game Boy Color",
                exts=[".gbc"], aliases=["gbc", "gameboycolor"],
                emus=["mgba", "retroarch:gambatte_libretro"]),
    "gba": dict(label="Game Boy Advance", lib="Nintendo - Game Boy Advance",
                exts=[".gba"], aliases=["gba", "gameboyadvance"],
                emus=["mgba", "retroarch:mgba_libretro"]),
    "n64": dict(label="Nintendo 64", lib="Nintendo - Nintendo 64",
                exts=[".n64", ".z64", ".v64"], aliases=["n64", "nintendo64"],
                emus=["mupen64plus", "retroarch:mupen64plus_next_libretro"]),
    "nds": dict(label="Nintendo DS", lib="Nintendo - Nintendo DS",
                exts=[".nds"], aliases=["nds", "ds", "nintendods"],
                emus=["melonds", "desmume", "retroarch:melonds_libretro"]),
    "3ds": dict(label="Nintendo 3DS", lib="Nintendo - Nintendo 3DS",
                exts=[".3ds", ".cci", ".cxi", ".3dsx", ".cia"], aliases=["3ds", "n3ds", "nintendo3ds"],
                emus=["azahar"]),
    "gc": dict(label="GameCube", lib="Nintendo - GameCube",
               exts=[".gcm", ".gcz", ".rvz", ".iso", ".ciso"], aliases=["gc", "gamecube", "ngc"],
               emus=["dolphin"], need_hint=[".iso", ".rvz", ".ciso"]),
    "wii": dict(label="Wii", lib="Nintendo - Wii",
                exts=[".wbfs", ".wad", ".rvz", ".iso"], aliases=["wii"],
                emus=["dolphin"], need_hint=[".iso", ".rvz"]),
    "wiiu": dict(label="Wii U", lib="Nintendo - Wii U",
                 exts=[".wux", ".wud", ".wua", ".rpx"], aliases=["wiiu"],
                 emus=["cemu"]),
    "switch": dict(label="Switch", lib="Nintendo - Nintendo Switch",
                   exts=[".nsp", ".xci", ".nca"], aliases=["switch", "nsw", "nintendoswitch"],
                   emus=["eden", "ryujinx"]),
    "psx": dict(label="PlayStation", lib="Sony - PlayStation",
                exts=[".cue", ".chd", ".pbp", ".iso", ".img", ".m3u"], aliases=["psx", "ps1", "psone", "playstation"],
                emus=["duckstation", "retroarch:pcsx_rearmed_libretro", "retroarch:swanstation_libretro"],
                need_hint=[".iso", ".img", ".chd", ".m3u"]),
    "ps2": dict(label="PlayStation 2", lib="Sony - PlayStation 2",
                exts=[".iso", ".chd", ".cso", ".gz", ".bin"], aliases=["ps2", "playstation2"],
                emus=["pcsx2"], need_hint=[".iso", ".chd", ".cso", ".gz", ".bin"]),
    "psp": dict(label="PSP", lib="Sony - PlayStation Portable",
                exts=[".cso", ".pbp", ".iso"], aliases=["psp", "playstationportable"],
                emus=["ppsspp", "retroarch:ppsspp_libretro"], need_hint=[".iso", ".pbp"]),
    "genesis": dict(label="Mega Drive / Genesis", lib="Sega - Mega Drive - Genesis",
                    exts=[".md", ".gen", ".smd", ".bin"], aliases=["genesis", "megadrive", "md", "segagenesis"],
                    emus=["retroarch:genesis_plus_gx_libretro", "retroarch:picodrive_libretro"],
                    need_hint=[".bin"]),
    "mastersystem": dict(label="Master System", lib="Sega - Master System - Mark III",
                         exts=[".sms"], aliases=["mastersystem", "sms"],
                         emus=["retroarch:genesis_plus_gx_libretro", "retroarch:picodrive_libretro"]),
    "gamegear": dict(label="Game Gear", lib="Sega - Game Gear",
                     exts=[".gg"], aliases=["gamegear", "gg"],
                     emus=["retroarch:genesis_plus_gx_libretro"]),
    "segacd": dict(label="Sega CD", lib="Sega - Mega-CD - Sega CD",
                   exts=[".cue", ".chd", ".iso"], aliases=["segacd", "megacd"],
                   emus=["retroarch:genesis_plus_gx_libretro", "retroarch:picodrive_libretro"],
                   need_hint=[".cue", ".chd", ".iso"]),
    "saturn": dict(label="Saturn", lib="Sega - Saturn",
                   exts=[".cue", ".chd", ".iso", ".mdf"], aliases=["saturn", "segasaturn"],
                   emus=["retroarch:mednafen_saturn_libretro", "retroarch:yabasanshiro_libretro"],
                   need_hint=[".cue", ".chd", ".iso", ".mdf"]),
    "dreamcast": dict(label="Dreamcast", lib="Sega - Dreamcast",
                      exts=[".gdi", ".cdi", ".chd"], aliases=["dreamcast", "dc"],
                      emus=["flycast", "retroarch:flycast_libretro"], need_hint=[".chd"]),
    "pce": dict(label="PC Engine", lib="NEC - PC Engine - TurboGrafx 16",
                exts=[".pce"], aliases=["pce", "pcengine", "tg16", "turbografx16"],
                emus=["retroarch:mednafen_pce_fast_libretro", "retroarch:mednafen_pce_libretro"]),
    "atari2600": dict(label="Atari 2600", lib="Atari - 2600",
                      exts=[".a26"], aliases=["atari2600", "2600"],
                      emus=["retroarch:stella_libretro"]),
    "xbox": dict(label="Xbox", lib="Microsoft - Xbox",
                 exts=[".iso"], aliases=["xbox"], emus=["xemu"], need_hint=[".iso"]),
}

# Catalogo de emuladores independientes ({rom} se reemplaza al lanzar).
EMULATORS = {
    "mgba": dict(label="mGBA", bins=["mgba-qt", "mgba"], flatpak="io.mgba.mGBA",
                 appimage=["mgba"], args=["-f", "{rom}"]),
    "melonds": dict(label="melonDS", bins=["melonDS", "melonds"], flatpak="net.kuribo64.melonDS",
                    appimage=["melonds"], args=["{rom}"]),
    "desmume": dict(label="DeSmuME", bins=["desmume"], flatpak="org.desmume.DeSmuME", args=["{rom}"]),
    "snes9x": dict(label="Snes9x", bins=["snes9x-gtk", "snes9x"], flatpak="com.snes9x.Snes9x",
                   appimage=["snes9x"], args=["{rom}"]),
    "mesen": dict(label="Mesen", bins=["mesen", "Mesen"], appimage=["mesen"], args=["{rom}"]),
    "mupen64plus": dict(label="Mupen64Plus", bins=["mupen64plus", "mupen64plus-ui-console"],
                        args=["--fullscreen", "{rom}"]),
    "dolphin": dict(label="Dolphin", bins=["dolphin-emu"], flatpak="org.DolphinEmu.dolphin-emu",
                    appimage=["dolphin"], args=["-b", "-e", "{rom}"]),
    "azahar": dict(label="Azahar / Lime3DS", bins=["azahar", "lime3ds", "lime3ds-gui", "citra-qt", "citra"],
                   flatpak="org.azahar_emu.Azahar", appimage=["azahar", "lime3ds", "citra"], args=["{rom}"]),
    "cemu": dict(label="Cemu", bins=["cemu", "Cemu"], flatpak="info.cemu.Cemu",
                 appimage=["cemu"], args=["-f", "-g", "{rom}"]),
    "eden": dict(label="Eden / Yuzu", bins=["eden", "yuzu", "suyu"], appimage=["eden", "yuzu", "suyu"],
                 args=["-f", "-g", "{rom}"]),
    "ryujinx": dict(label="Ryujinx", bins=["ryujinx", "Ryujinx"], appimage=["ryujinx"], args=["{rom}"]),
    "duckstation": dict(label="DuckStation", bins=["duckstation-qt", "duckstation-nogui"],
                        flatpak="org.duckstation.DuckStation", appimage=["duckstation"],
                        args=["-batch", "-fullscreen", "--", "{rom}"]),
    "pcsx2": dict(label="PCSX2", bins=["pcsx2-qt", "pcsx2", "PCSX2"], flatpak="net.pcsx2.PCSX2",
                  appimage=["pcsx2"], args=["-batch", "-fullscreen", "--", "{rom}"]),
    "ppsspp": dict(label="PPSSPP", bins=["PPSSPPSDL", "ppsspp", "PPSSPPQt"], flatpak="org.ppsspp.PPSSPP",
                   appimage=["ppsspp"], args=["{rom}"]),
    "flycast": dict(label="Flycast", bins=["flycast"], flatpak="org.flycast.Flycast",
                    appimage=["flycast"], args=["{rom}"]),
    "xemu": dict(label="xemu", bins=["xemu"], flatpak="app.xemu.xemu", appimage=["xemu"],
                 args=["-dvd_path", "{rom}"]),
}

RETROARCH = dict(label="RetroArch", bins=["retroarch"], flatpak="org.libretro.RetroArch")

_AMBIGUOUS_EXTS = None


def _ext_map():
    """extension -> lista de sistemas que la usan."""
    global _AMBIGUOUS_EXTS
    if _AMBIGUOUS_EXTS is None:
        m = {}
        for key, s in SYSTEMS.items():
            for e in s["exts"]:
                m.setdefault(e, []).append(key)
        _AMBIGUOUS_EXTS = m
    return _AMBIGUOUS_EXTS


def _norm_alias(s):
    return re.sub(r"[^a-z0-9]+", "", str(s).lower())


def _alias_map():
    m = {}
    for key, s in SYSTEMS.items():
        m[_norm_alias(key)] = key
        m[_norm_alias(s["label"])] = key
        for a in s["aliases"]:
            m[_norm_alias(a)] = key
    return m


def guess_system(path, root=None):
    """Sistema de una ROM: primero por nombre de carpeta (gba/, ps2/, 'Game Boy Advance'/...),
    si no por extension cuando es inequivoca."""
    ext = os.path.splitext(path)[1].lower()
    amap = _alias_map()
    d = os.path.dirname(path)
    root = os.path.abspath(root) if root else None
    hinted = None
    while d and d != os.path.dirname(d):
        name = _norm_alias(os.path.basename(d))
        if name in amap:
            hinted = amap[name]
            break
        if root and os.path.abspath(d) == root:
            break
        d = os.path.dirname(d)
    if hinted:
        s = SYSTEMS[hinted]
        if ext in s["exts"] or ext in (".zip", ".7z"):
            return hinted
        return None
    systems = _ext_map().get(ext, [])
    if len(systems) == 1:
        s = SYSTEMS[systems[0]]
        if ext in s.get("need_hint", []):
            return None
        return systems[0]
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Deteccion de emuladores
# ─────────────────────────────────────────────────────────────────────────────
def _user_overrides():
    p = os.path.join(config_dir(), "emulators.json")
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _flatpak_installed(app_id):
    if not app_id or not shutil.which("flatpak"):
        return False
    for base in ("/var/lib/flatpak/app", os.path.join(home(), ".local/share/flatpak/app")):
        if os.path.isdir(os.path.join(base, app_id)):
            return True
    return False


def _appimage_dirs():
    return [os.path.join(home(), p) for p in
            ("Applications", "AppImages", ".local/bin", "Games/Emulators", "Emulators", "Downloads")]


def _find_appimage(hints):
    hints = [h.lower() for h in (hints or [])]
    if not hints:
        return None
    for d in _appimage_dirs():
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for n in names:
            low = n.lower()
            if low.endswith(".appimage") and any(h in low for h in hints):
                p = os.path.join(d, n)
                if os.access(p, os.X_OK):
                    return p
    return None


def _find_bin(names):
    for n in names or []:
        p = shutil.which(n)
        if p:
            return p
    return None


def _retroarch_cmd():
    """Comando base de RetroArch (nativo o Flatpak) o None."""
    p = _find_bin(RETROARCH["bins"])
    if p:
        return [p]
    if _flatpak_installed(RETROARCH["flatpak"]):
        return ["flatpak", "run", RETROARCH["flatpak"]]
    ap = _find_appimage(["retroarch"])
    if ap:
        return [ap]
    return None


def _find_core(core):
    fname = core if core.endswith(".so") else core + ".so"
    dirs = [
        os.path.join(home(), ".config/retroarch/cores"),
        os.path.join(home(), ".var/app/org.libretro.RetroArch/config/retroarch/cores"),
        "/usr/lib/libretro", "/usr/lib64/libretro", "/usr/lib/x86_64-linux-gnu/libretro",
        "/usr/local/lib/libretro", "/usr/lib/retroarch/cores", "/usr/share/libretro/cores",
    ]
    for d in dirs:
        p = os.path.join(d, fname)
        if os.path.exists(p):
            return p
    return None


def resolve_emulator(emu_key):
    """Plantilla de comando para un emulador ('{rom}' queda sin reemplazar) o None.
    Devuelve (etiqueta, argv_plantilla)."""
    if emu_key.startswith("retroarch:"):
        base = _retroarch_cmd()
        core = _find_core(emu_key.split(":", 1)[1])
        if base and core:
            return ("RetroArch", base + ["-f", "-L", core, "{rom}"])
        return None
    e = EMULATORS.get(emu_key)
    if not e:
        return None
    p = _find_bin(e.get("bins"))
    if p:
        return (e["label"], [p] + e["args"])
    if e.get("flatpak") and _flatpak_installed(e["flatpak"]):
        return (e["label"], ["flatpak", "run", e["flatpak"]] + e["args"])
    ap = _find_appimage(e.get("appimage"))
    if ap:
        return (e["label"], [ap] + e["args"])
    return None


def find_emulator(system):
    """(etiqueta, plantilla) del emulador a usar para un sistema, o None.
    Respeta ~/.config/nxdeck/emulators.json."""
    ov = _user_overrides().get(system)
    if isinstance(ov, list) and ov:
        return ("personalizado", [str(x) for x in ov])
    for emu in SYSTEMS.get(system, {}).get("emus", []):
        r = resolve_emulator(emu)
        if r:
            return r
    return None


def detect_emulators():
    """{sistema: etiqueta del emulador} para los sistemas que ya tienen emulador."""
    out = {}
    for sysk in SYSTEMS:
        r = find_emulator(sysk)
        if r:
            out[sysk] = r[0]
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Programas (.desktop)
# ─────────────────────────────────────────────────────────────────────────────
_FIELD_CODES = set("fFuUdDnNickvm")
_CAT_TAGS = [("Game", "Juego"), ("AudioVideo", "Multimedia"), ("Network", "Internet"),
             ("Development", "Desarrollo"), ("Graphics", "Gráficos"), ("Office", "Oficina"),
             ("System", "Sistema"), ("Utility", "Utilidad")]
_SKIP_CATS = {"Settings", "DesktopSettings", "Screensaver", "ConsoleOnly"}


def _desktop_dirs():
    dirs = []
    dh = _xdg("XDG_DATA_HOME", ".local/share")
    dirs.append(os.path.join(dh, "applications"))
    for d in (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":"):
        if d:
            dirs.append(os.path.join(d, "applications"))
    dirs += ["/var/lib/flatpak/exports/share/applications",
             os.path.join(home(), ".local/share/flatpak/exports/share/applications"),
             "/var/lib/snapd/desktop/applications"]
    seen, out = set(), []
    for d in dirs:
        if d not in seen:
            seen.add(d)
            out.append(d)
    return out


def parse_desktop_file(path):
    """Devuelve dict con las claves de [Desktop Entry] (Name ya localizado) o None."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    entry, inside = {}, False
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            inside = (line == "[Desktop Entry]")
            continue
        if inside and "=" in line:
            k, v = line.split("=", 1)
            entry[k.strip()] = v.strip()
    if not entry:
        return None
    lang = (os.environ.get("LANGUAGE") or os.environ.get("LANG") or "en").split(":")[0].split(".")[0]
    for key in (f"Name[{lang}]", f"Name[{lang.split('_')[0]}]"):
        if key in entry:
            entry["Name"] = entry[key]
            break
    return entry


def parse_exec(exec_str):
    """Exec= -> argv, sin codigos de campo (%f %u ...)."""
    try:
        parts = shlex.split(exec_str)
    except ValueError:
        parts = exec_str.split()
    argv = []
    for tok in parts:
        tok = tok.replace("%%", "\0")
        if len(tok) == 2 and tok[0] == "%" and tok[1] in _FIELD_CODES:
            continue
        tok = re.sub(r"%[fFuUdDnNickvm]", "", tok).replace("\0", "%")
        if tok:
            argv.append(tok)
    return argv


_ICON_SIZES = ["512x512", "256x256", "192x192", "128x128", "96x96", "64x64", "48x48", "scalable"]


def _data_dirs():
    """XDG_DATA_HOME + XDG_DATA_DIRS (en ese orden)."""
    out = [_xdg("XDG_DATA_HOME", ".local/share")]
    out += [d for d in (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":") if d]
    return out


def _icon_roots():
    roots = [os.path.join(home(), ".icons")]
    roots += [os.path.join(d, "icons") for d in _data_dirs()]
    roots += ["/usr/share/icons", "/usr/local/share/icons",
              "/var/lib/flatpak/exports/share/icons",
              os.path.join(home(), ".local/share/flatpak/exports/share/icons"),
              "/var/lib/snapd/desktop/icons"]
    seen, out = set(), []
    for r in roots:
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def find_icon(name):
    """Ruta de un icono PNG/JPG (Kivy no carga SVG ni XPM) o None."""
    if not name:
        return None
    if os.path.isabs(name):
        return name if name.lower().endswith((".png", ".jpg", ".jpeg", ".webp")) and os.path.exists(name) else None
    best = None
    for size in _ICON_SIZES[:-1]:
        for root in _icon_roots():
            try:
                themes = sorted(os.listdir(root), key=lambda t: (t != "hicolor", t))
            except OSError:
                continue
            for theme in themes:
                for sub in (f"{size}/apps", f"{size}@2x/apps", f"apps/{size.split('x')[0]}"):
                    p = os.path.join(root, theme, sub, name + ".png")
                    if os.path.exists(p):
                        best = p
                        break
                if best:
                    break
            if best:
                break
        if best:
            return best
    for d in [os.path.join(x, "pixmaps") for x in _data_dirs()] + ["/usr/share/pixmaps"]:
        for ext in (".png", ".jpg"):
            p = os.path.join(d, name + ext)
            if os.path.exists(p):
                return p
    return None


def scan_desktop_apps():
    """Programas instalados a partir de los .desktop. Devuelve lista de dicts."""
    seen, apps = set(), []
    for d in _desktop_dirs():
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for fn in names:
            if not fn.endswith(".desktop") or fn in seen:
                continue
            e = parse_desktop_file(os.path.join(d, fn))
            if not e or e.get("Type", "Application") != "Application":
                continue
            seen.add(fn)
            if e.get("NoDisplay", "").lower() == "true" or e.get("Hidden", "").lower() == "true":
                continue
            if e.get("Terminal", "").lower() == "true":
                continue
            cats = [c for c in e.get("Categories", "").split(";") if c]
            if _SKIP_CATS.intersection(cats):
                continue
            tryexec = e.get("TryExec")
            if tryexec and not (shutil.which(tryexec) or os.path.exists(tryexec)):
                continue
            argv = parse_exec(e.get("Exec", ""))
            name = e.get("Name")
            if not argv or not name or fn.startswith("nxdeck"):
                continue
            tag = next((label for cat, label in _CAT_TAGS if cat in cats), "Programa")
            apps.append({
                "id": fn[:-8],
                "name": name,
                "exec": argv,
                "cwd": e.get("Path") or None,
                "icon_name": e.get("Icon", ""),
                "tag": tag,
                "game": "Game" in cats,
            })
    apps.sort(key=lambda a: (not a["game"], a["name"].lower()))
    return apps


# ─────────────────────────────────────────────────────────────────────────────
# ROMs
# ─────────────────────────────────────────────────────────────────────────────
_SKIP_DIRS = {"media", "images", "covers", "boxart", "downloaded_media", "bios", "saves", "states",
              "screenshots", "manuals", "savestates", "gamelists", "cheats", "shaders", "themes"}


def default_rom_dirs():
    c = ["ROMs", "Roms", "roms", "Games/ROMs", "Games/roms", "Emulation/roms", "RetroPie/roms",
         "Juegos/ROMs", "Juegos/roms"]
    return [os.path.join(home(), p) for p in c if os.path.isdir(os.path.join(home(), p))]


def scan_roms(rom_dirs, max_files=20000, max_depth=5):
    roms, total = [], 0
    seen_paths = set()
    for root in rom_dirs:
        root = os.path.abspath(os.path.expanduser(root))
        if not os.path.isdir(root):
            continue
        base_depth = root.rstrip(os.sep).count(os.sep)
        for dp, dns, fns in os.walk(root):
            depth = dp.rstrip(os.sep).count(os.sep) - base_depth
            dns[:] = [d for d in dns if not d.startswith(".") and d.lower() not in _SKIP_DIRS]
            if depth >= max_depth:
                dns[:] = []
            stems = {os.path.splitext(f)[0] for f in fns if f.lower().endswith(".cue")}
            for fn in sorted(fns):
                if fn.startswith("."):
                    continue
                total += 1
                if total > max_files:
                    return roms
                p = os.path.join(dp, fn)
                ext = os.path.splitext(fn)[1].lower()
                if ext == ".bin" and os.path.splitext(fn)[0] in stems:
                    continue  # pista de un .cue: se lista el .cue
                sysk = guess_system(p, root)
                if not sysk or p in seen_paths:
                    continue
                seen_paths.add(p)
                roms.append({"path": p, "system": sysk, "name": os.path.splitext(fn)[0]})
    roms.sort(key=lambda r: (SYSTEMS[r["system"]]["label"], r["name"].lower()))
    return roms


# ─────────────────────────────────────────────────────────────────────────────
# Caratulas
# ─────────────────────────────────────────────────────────────────────────────
def _safe_name(s):
    return re.sub(r"[^\w\-. ()\[\]]+", "_", s)[:150]


def libretro_name(stem):
    """Los nombres de libretro-thumbnails reemplazan &*/:`<>?\\| por '_'."""
    return re.sub(r'[&*/:`<>?\\|"]', "_", stem)


def cached_cover_path(system, stem):
    return os.path.join(cache_dir(), "covers", system, _safe_name(stem) + ".png")


def local_cover(path, system=None):
    """Caratula que ya tengas junto a la ROM o en carpetas de ES-DE / EmulationStation / nxdeck."""
    d = os.path.dirname(path)
    stem = os.path.splitext(os.path.basename(path))[0]
    dirs = [d]
    for sub in ("covers", "boxart", "boxarts", "Boxart", "images", "Images", "media/covers", "media/boxart",
                "media/box2dfront", "downloaded_images", "media"):
        dirs.append(os.path.join(d, sub))
    if system:
        for base in (os.path.join(home(), "ES-DE", "downloaded_media"),
                     os.path.join(home(), ".emulationstation", "downloaded_media"),
                     os.path.join(home(), "Emulation", "tools", "downloaded_media")):
            dirs.append(os.path.join(base, system, "covers"))
            dirs.append(os.path.join(base, system, "miximages"))
    dirs.append(os.path.join(data_dir(), "covers"))
    for dd in dirs:
        for suffix in ("", "-image", "-thumb", "-boxart"):
            for ext in IMG_EXTS:
                p = os.path.join(dd, stem + suffix + ext)
                if os.path.isfile(p):
                    return p
    return None


def find_cover(info):
    """Caratula ya disponible (local o en cache) para una entrada 'linux' tipo rom, o None."""
    if info.get("kind") != "rom":
        return None
    p = local_cover(info["path"], info.get("system"))
    if p:
        return p
    stem = os.path.splitext(os.path.basename(info["path"]))[0]
    cp = cached_cover_path(info.get("system", ""), stem)
    return cp if os.path.isfile(cp) else None


def _http_get(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": "NXDeck-Linux"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _read_json_cache(path, max_age):
    try:
        if time.time() - os.path.getmtime(path) < max_age:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return None


def _links(html_text, want_dirs):
    out = []
    for h in re.findall(r'href="([^"]+)"', html_text):
        h = _html.unescape(urllib.parse.unquote(h))
        if h.startswith(("?", "#", "/", "..", "http")):
            continue
        if want_dirs and h.endswith("/"):
            out.append(h.rstrip("/"))
        elif not want_dirs and h.lower().endswith(".png"):
            out.append(h)
    return out


_index_lock = threading.Lock()


def libretro_systems():
    p = os.path.join(_mkdir(os.path.join(cache_dir(), "thumbs")), "_systems.json")
    with _index_lock:
        d = _read_json_cache(p, INDEX_MAX_AGE)
        if d is None:
            d = _links(_http_get(THUMBS_BASE + "/").decode("utf-8", "replace"), True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(d, f)
    return d


def resolve_lib_dir(system):
    """Nombre real de la carpeta de libretro para un sistema (con coincidencia aproximada)."""
    want = SYSTEMS[system]["lib"]
    names = libretro_systems()
    if want in names:
        return want
    m = difflib.get_close_matches(want, names, n=1, cutoff=0.6)
    return m[0] if m else None


def cover_index(libdir, kind):
    p = os.path.join(_mkdir(os.path.join(cache_dir(), "thumbs")),
                     _safe_name(libdir + "__" + kind) + ".json")
    with _index_lock:
        d = _read_json_cache(p, INDEX_MAX_AGE)
        if d is None:
            url = f"{THUMBS_BASE}/{urllib.parse.quote(libdir)}/{kind}/"
            d = _links(_http_get(url, timeout=40).decode("utf-8", "replace"), False)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(d, f)
    return d


def _norm_title(s):
    s = re.sub(r"[\(\[].*?[\)\]]", "", s)
    s = s.lower().replace("&", " and ")
    s = re.sub(r",\s*(the|a|an)\b", "", s)
    s = re.sub(r"^(the|a|an)\s+", "", s.strip())
    return re.sub(r"[^a-z0-9]+", "", s)


_REGION_PREF = ["usa", "world", "europe", "japan", "spain", "australia", "brazil"]
_BAD_TAGS = ("beta", "proto", "demo", "sample", "unl", "pirate", "hack", "bios")


def _tags(name):
    return [t.strip().lower() for g in re.findall(r"\(([^)]*)\)", name) for t in g.split(",")]


def match_cover_name(stem, names):
    """Elige el archivo de libretro que corresponde a la ROM (o None)."""
    exact = libretro_name(stem) + ".png"
    if exact in names:
        return exact
    low = {n.lower(): n for n in names}
    if exact.lower() in low:
        return low[exact.lower()]
    key = _norm_title(stem)
    if not key:
        return None
    by_key = {}
    for n in names:
        by_key.setdefault(_norm_title(os.path.splitext(n)[0]), []).append(n)
    cands = by_key.get(key)
    if not cands:
        close = difflib.get_close_matches(key, list(by_key.keys()), n=1, cutoff=0.88)
        if not close:
            return None
        cands = by_key[close[0]]
    want = set(_tags(stem))

    def score(n):
        t = _tags(n)
        s = 0
        if want and want.issubset(set(t)):
            s += 20
        for i, r in enumerate(_REGION_PREF):
            if r in t:
                s += 10 - i
                break
        if any(b in x for x in t for b in _BAD_TAGS):
            s -= 15
        return s

    return max(cands, key=score)


def fetch_cover(info, kinds=COVER_KINDS):
    """Descarga la caratula de una entrada rom a la cache. Devuelve la ruta o None."""
    if info.get("kind") != "rom":
        return None
    system = info["system"]
    stem = os.path.splitext(os.path.basename(info["path"]))[0]
    dest = cached_cover_path(system, stem)
    if os.path.isfile(dest):
        return dest
    libdir = resolve_lib_dir(system)
    if not libdir:
        return None
    for kind in kinds:
        try:
            names = cover_index(libdir, kind)
        except Exception:
            continue
        name = match_cover_name(stem, names)
        if not name:
            continue
        try:
            data = _http_get(f"{THUMBS_BASE}/{urllib.parse.quote(libdir)}/{kind}/{urllib.parse.quote(name)}")
        except Exception:
            continue
        if not data.startswith(b"\x89PNG"):
            continue
        _mkdir(os.path.dirname(dest))
        tmp = dest + ".part"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, dest)
        return dest
    return None


def fetch_covers_bulk(infos, progress=None, workers=4):
    """Descarga en paralelo las caratulas que falten. progress(hechas, total, descargadas)."""
    todo = [i for i in infos if i.get("kind") == "rom" and not find_cover(i)]
    total, state = len(todo), {"done": 0, "ok": 0}
    if not todo:
        return 0
    lock = threading.Lock()

    def work(i):
        try:
            ok = bool(fetch_cover(i))
        except Exception:
            ok = False
        with lock:
            state["done"] += 1
            state["ok"] += 1 if ok else 0
            d, o = state["done"], state["ok"]
        if progress:
            progress(d, total, o)

    # primero se descargan los indices en un solo hilo para no pedirlos varias veces a la vez
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        list(ex.map(work, todo))
    return state["ok"]


# ─────────────────────────────────────────────────────────────────────────────
# Biblioteca (lo que ve el launcher) y lanzamiento
# ─────────────────────────────────────────────────────────────────────────────
def _entry_id(kind, key):
    return f"lnx.{kind}." + (re.sub(r"[^\w.\-]+", "_", key) if kind == "app" else
                             hashlib.sha1(key.encode("utf-8")).hexdigest()[:12])


def scan_library(rom_dirs=None, with_apps=True, with_roms=True):
    """Devuelve (entradas, diag). Cada entrada tiene el formato del launcher y una clave 'linux'."""
    entries, diag = [], []
    emus = {}
    if with_apps:
        apps = scan_desktop_apps()
        for a in apps:
            entries.append({
                "name": a["name"], "icon": "android_app", "color": [0.12, 0.36, 0.78, 1],
                "pkg": _entry_id("app", a["id"]), "pc": None, "imported": True,
                "linux": {"kind": "app", "exec": a["exec"], "cwd": a["cwd"], "tag": a["tag"],
                          "icon": find_icon(a["icon_name"])},
            })
        diag.append(f"Programas: {len(apps)}")
    if with_roms:
        dirs = list(default_rom_dirs())
        for d in rom_dirs or []:
            d = os.path.abspath(os.path.expanduser(d))
            if d not in dirs:
                dirs.append(d)
        roms = scan_roms(dirs)
        emus = detect_emulators()
        for r in roms:
            s = SYSTEMS[r["system"]]
            entries.append({
                "name": r["name"], "icon": "android_app", "color": [0.08, 0.09, 0.13, 1],
                "pkg": _entry_id("rom", r["path"]), "pc": None, "imported": True,
                "linux": {"kind": "rom", "path": r["path"], "system": r["system"],
                          "tag": s["label"] + ("" if r["system"] in emus else " · sin emulador"),
                          "emu": emus.get(r["system"])},
            })
        diag.append(f"ROMs: {len(roms)} en {len(dirs)} carpeta(s)")
        diag.append("Emuladores: " + (", ".join(sorted(set(emus.values()))) or "ninguno detectado"))
    return entries, diag


def build_command(info):
    """argv para lanzar una entrada 'linux'; None si no se puede (p. ej. sin emulador)."""
    if info.get("kind") == "app":
        return list(info.get("exec") or []) or None
    if info.get("kind") == "rom":
        r = find_emulator(info["system"])
        if not r:
            return None
        return [a.replace("{rom}", info["path"]) for a in r[1]]
    return None


_ACTIVE_PROCS = {}
_LAST_PROC_KEY = None
_PROCS_LOCK = threading.Lock()


def stop_for_key(key=None):
    """Detiene el proceso activo asociado a `key` (o el último lanzado si `key` es None)."""
    global _LAST_PROC_KEY
    target_key = key or _LAST_PROC_KEY
    proc = None
    with _PROCS_LOCK:
        if target_key and target_key in _ACTIVE_PROCS:
            proc = _ACTIVE_PROCS.pop(target_key)
        elif _ACTIVE_PROCS:
            k, proc = _ACTIVE_PROCS.popitem()
            if k == _LAST_PROC_KEY:
                _LAST_PROC_KEY = None
        if target_key == _LAST_PROC_KEY:
            _LAST_PROC_KEY = None

    if proc is None:
        return False
    try:
        if proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception:
                proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except Exception:
                    proc.kill()
        return True
    except Exception:
        return False


def stop_current():
    return stop_for_key(None)


def launch(info):
    """Lanza el programa o la ROM. Devuelve (Popen, None) o (None, motivo)."""
    argv = build_command(info)
    if not argv:
        if info.get("kind") == "rom":
            return None, f"No hay emulador para {SYSTEMS.get(info.get('system'), {}).get('label', 'este sistema')}"
        return None, "Programa sin comando"
    try:
        log = open(os.path.join(_mkdir(cache_dir()), "launch.log"), "ab")
        log.write(("\n[%s] %s\n" % (time.strftime("%H:%M:%S"), " ".join(shlex.quote(a) for a in argv))).encode())
        proc = subprocess.Popen(argv, cwd=info.get("cwd") or None, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=log, start_new_session=True)
        key = info.get("stat_key") or info.get("path") or " ".join(argv)
        with _PROCS_LOCK:
            _ACTIVE_PROCS[key] = proc
            _LAST_PROC_KEY = key
        return proc, None
    except Exception as e:
        return None, str(e)


# ─────────────────────────────────────────────────────────────────────────────
# Sistema (bateria)
# ─────────────────────────────────────────────────────────────────────────────
def get_battery():
    """(porcentaje, cargando) de la primera bateria, o None si es un equipo sin bateria."""
    base = "/sys/class/power_supply"
    try:
        for n in sorted(os.listdir(base)):
            p = os.path.join(base, n)
            try:
                with open(os.path.join(p, "type")) as f:
                    if f.read().strip() != "Battery":
                        continue
                with open(os.path.join(p, "capacity")) as f:
                    pct = int(f.read().strip())
                with open(os.path.join(p, "status")) as f:
                    st = f.read().strip()
                return pct, st in ("Charging", "Full")
            except (OSError, ValueError):
                continue
    except OSError:
        pass
    return None


if __name__ == "__main__":
    # Prueba rapida desde la terminal: python3 linux_platform.py --scan [carpeta_roms ...]
    if "--scan" in sys.argv:
        extra = [a for a in sys.argv[1:] if not a.startswith("--")]
        ents, dg = scan_library(extra)
        print(" | ".join(dg))
        for e in ents[:60]:
            l = e["linux"]
            print(f"- [{l['kind']}] {e['name']}  ({l.get('tag')})")
        if "--covers" in sys.argv:
            n = fetch_covers_bulk([e["linux"] for e in ents],
                                  progress=lambda d, t, o: print(f"  caratulas {d}/{t} (descargadas {o})", end="\r"))
            print(f"\nCaratulas descargadas: {n}")
