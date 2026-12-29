#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wiiu_launcher.py — оркестратор Cemu для Windows, превращающий ПК в «консоль Wii U».

Что делает:
  1. Проверяет окружение: Cemu.exe, log.txt, mlc01, виртуальный дисплей (VDD / IddSampleDriver)
     и службу Sunshine. Если пути не найдены — спрашивает их и сохраняет в config.json.
  2. config.json: пути, настройки второго (виртуального) монитора, словарь titles,
     автоматически собранный сканированием mlc01\\sys\\title и mlc01\\usr\\title.
  3. Запускает Cemu.exe -f -g <men.rpx> (Wii U Menu), в реальном времени читает новые строки
     log.txt и при запросе запуска другого Title ID из titles перезапускает Cemu с нужным
     .rpx / .wua.
  4. На время перезапуска показывает bootTvTex.tga / bootDrcTex.tga из папки meta
     (Pillow + tkinter, полноэкранно, без рамок, topmost) на основном и втором мониторах
     и проигрывает bootSound.btsnd (raw PCM 48 kHz, 2 ch, 16-bit big-endian, без 8 байт заголовка).
  5. После старта Cemu находит окно "GamePad View", убирает рамки (WS_POPUP) и переносит
     его на второй (виртуальный) монитор.
  6. Опрашивает XInputGetStateEx (xinput1_4.dll, ординал 100) и по нажатию Guide (0x0400)
     закрывает игру и возвращает Wii U Menu.

Запуск:  run_wiiu_launcher.bat   (или python wiiu_launcher.py)
"""
from __future__ import annotations

import argparse
import copy
import ctypes
import ctypes.wintypes as wt
import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional

APP_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = APP_DIR / "config.json"
LOG_FILE = APP_DIR / "wiiu_launcher.log"

MENU_TITLE_ID = "00050010-10040200"
MII_MAKER_TITLE_ID = "00050010-1004A200"
GUIDE_BUTTON = 0x0400

# Названия, которые нужны даже если title_list_cache.xml отсутствует
KNOWN_TITLE_NAMES = {
    MENU_TITLE_ID: "Wii U Menu",
    MII_MAKER_TITLE_ID: "Mii Maker",
    "00050010-10047200": "System Settings",
    "00050010-10045200": "System Updater",
    "00050010-10048200": "Parental Controls",
    "00050010-10049200": "User Settings",
    "00050010-1004B200": "Wii U Chat",
    "00050010-1004C200": "Miiverse",
    "00050010-1004D200": "Internet Browser",
    "00050010-1004E200": "Safety",
    "00050010-1005A200": "amiibo Settings",
    "00050010-10062200": "Wii U Transfer Tool",
}

DEFAULT_CONFIG_TEMPLATE: dict[str, Any] = {
    "version": 1,
    "paths": {
        "cemu_exe": "",
        "cemu_dir": "",
        "log_file": "",
        "mlc01": "",
        "title_list_cache": "",
    },
    "menu_title_id": MENU_TITLE_ID,
    "cemu_args": ["-f"],
    "second_monitor": {
        "enabled": True,
        "width": 854,
        "height": 480,
        "refresh_rate": 60,
        "x": 1366,
        "y": 0,
        "auto_detect": True,
    },
    "virtual_display": {
        "installed": False,
        "driver": "",
        "service": "Xvdd",
        "service_state": "",
        "settings_file": "",
        "control_exe": "",
        "active_monitors": 0,
        "second_monitor_active": False,
    },
    "sunshine": {
        "installed": False,
        "service": "SunshineService",
        "service_state": "",
        "install_dir": "",
        "config": "",
        "output_name": "",
    },
    "boot_screens": {
        "enabled": True,
        "show_tv": True,
        "show_gamepad": True,
        "play_sound": True,
        "min_seconds": 2.0,
        "max_seconds": 20.0,
        "settle_seconds": 0.35,
        "sound_sample_rate": 48000,
        "sound_channels": 2,
        # Если bootTvTex/bootDrcTex пустые (чёрные) — собрать заставку из iconTex + bootLogoTex + названия
        "fallback": True,
    },
    "relaunch_menu_on_exit": True,
    "gyro_bridge": {
        "enabled": True,
    },
    "home_button": {
        "enabled": True,
        "poll_interval": 0.05,
        "debounce_seconds": 0.6,
    },
    "gamepad_window": {
        "title": "GamePad View",
        "title_patterns": ["GamePad View", "GamePad", "Окно GamePad", "геймпад"],
        "wait_seconds": 20,
        "borderless": True,
        "topmost": False,
    },
    # Апплеты (Home Menu, ошибки, браузер и т.п.) монтируются внутри игры — не переключаем на них
    "ignore_auto_switch_prefixes": ["00050030"],
    "titles": {},
}

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

TITLE_ID_DASH_RE = re.compile(r"\b([0-9A-Fa-f]{8})-([0-9A-Fa-f]{8})\b")
TITLE_ID_HEX16_RE = re.compile(r"\b([0-9A-Fa-f]{16})\b")
TITLE_ID_LINE_RE = re.compile(r"TitleId:\s*([0-9A-Fa-f]{8})-([0-9A-Fa-f]{8})", re.I)


# ---------------------------------------------------------------------------
# Логирование
# ---------------------------------------------------------------------------
def setup_logging(verbose: bool = False) -> logging.Logger:
    logger = logging.getLogger("wiiu_launcher")
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.handlers.clear()
    fmt = logging.Formatter("[%(asctime)s] %(levelname)-7s %(message)s", "%H:%M:%S")
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    logger.addHandler(sh)
    try:
        fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
        fh.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)-7s %(message)s"))
        logger.addHandler(fh)
    except OSError:
        pass
    return logger


# ---------------------------------------------------------------------------
# Конфиг
# ---------------------------------------------------------------------------
def load_config(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Не удалось прочитать {path}: {exc}")


def save_config(cfg: dict[str, Any], path: Path) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def merge_defaults(cfg: dict[str, Any]) -> dict[str, Any]:
    def merge(dst: dict[str, Any], src: dict[str, Any]) -> None:
        for key, value in src.items():
            if key not in dst:
                dst[key] = copy.deepcopy(value)
            elif isinstance(value, dict) and isinstance(dst[key], dict):
                merge(dst[key], value)

    merge(cfg, DEFAULT_CONFIG_TEMPLATE)
    return cfg


# ---------------------------------------------------------------------------
# Поиск окружения
# ---------------------------------------------------------------------------
def _iter_dirs(root: Path):
    try:
        for entry in root.iterdir():
            if entry.is_dir():
                yield entry
    except OSError:
        return


def discover_cemu_exe() -> Optional[Path]:
    home = Path.home()
    quick_roots = [home / "Desktop", home / "Documents", home / "Downloads", Path("C:/Games")]
    for base in quick_roots:
        for d in _iter_dirs(base):
            if "cemu" in d.name.lower():
                exe = d / "Cemu.exe"
                if exe.is_file():
                    return exe
    # ограниченный обход
    for base in quick_roots + [Path("C:/Program Files"), Path("C:/Program Files (x86)")]:
        if not base.is_dir():
            continue
        try:
            for dirpath, dirnames, filenames in os.walk(base):
                p = Path(dirpath)
                if len(p.parts) - len(base.parts) >= 3:
                    dirnames[:] = []
                if "Cemu.exe" in filenames:
                    return p / "Cemu.exe"
        except OSError:
            pass
    return None


def discover_mlc01(cemu_exe: Optional[Path]) -> Optional[Path]:
    candidates: list[Path] = []
    appdata_cemu = Path(os.environ.get("APPDATA", "")) / "Cemu"
    settings = appdata_cemu / "settings.xml"
    if settings.is_file():
        try:
            txt = settings.read_text(encoding="utf-8", errors="ignore")
            m = re.search(r"<mlc_path>(.*?)</mlc_path>", txt)
            if m and m.group(1).strip():
                candidates.append(Path(m.group(1).strip()))
        except OSError:
            pass
    candidates.append(appdata_cemu / "mlc01")
    if cemu_exe:
        candidates.append(cemu_exe.parent / "mlc01")
        candidates.append(cemu_exe.parent / "portable" / "mlc01")
    for c in candidates:
        if c.is_dir() and ((c / "sys" / "title").is_dir() or (c / "usr" / "title").is_dir()):
            return c
    return None


def discover_log_file(cemu_exe: Optional[Path]) -> tuple[Optional[Path], Path]:
    """Возвращает (существующий файл или None, путь по умолчанию)."""
    appdata_log = Path(os.environ.get("APPDATA", "")) / "Cemu" / "log.txt"
    candidates = [appdata_log]
    if cemu_exe:
        candidates.append(cemu_exe.parent / "log.txt")
    for c in candidates:
        if c.is_file():
            return c, c
    return None, appdata_log


def run_sc_query(service_name: str) -> tuple[int, str]:
    try:
        res = subprocess.run(
            ["sc.exe", "query", service_name],
            capture_output=True,
            text=True,
            encoding="oem",
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
            timeout=10,
        )
        return res.returncode, (res.stdout or "") + (res.stderr or "")
    except Exception as exc:  # noqa: BLE001
        return 1, str(exc)


def parse_service_state(output: str) -> str:
    m = re.search(r"\b(RUNNING|STOPPED|START_PENDING|STOP_PENDING|PAUSED|UNKNOWN)\b", output)
    return m.group(1) if m else ""


def detect_virtual_display(cfg: dict[str, Any]) -> dict[str, Any]:
    vd = cfg.setdefault("virtual_display", {})
    sysroot = Path(os.environ.get("SystemRoot", "C:/Windows"))
    driver_store = sysroot / "System32" / "DriverStore" / "FileRepository"
    packages: list[str] = []
    if driver_store.is_dir():
        for d in _iter_dirs(driver_store):
            low = d.name.lower()
            if re.search(r"(^|[^a-z])(idd|vdd|mttvdd|virtualdisplay|usbmmidd)", low):
                packages.append(d.name)
    settings_file = Path("C:/VirtualDisplayDriver/vdd_settings.xml")
    control_candidates = list(Path.home().joinpath("Desktop").glob("VDD.Control*")) if (Path.home() / "Desktop").is_dir() else []
    control_exe = ""
    for c in control_candidates:
        exe = c / "VDD Control.exe"
        if exe.is_file():
            control_exe = str(exe)
            break
    service_name = str(vd.get("service") or "Xvdd")
    rc, out = run_sc_query(service_name)
    service_state = parse_service_state(out) if rc == 0 else ""
    if rc != 0:
        # IddSampleDriver / usbmmidd ищутся как служба с другим именем — проверяем драйверы в DriverStore
        for name in ("usbmmidd", "IddSampleDriver"):
            rc2, out2 = run_sc_query(name)
            if rc2 == 0:
                service_name, service_state = name, parse_service_state(out2)
                break

    monitors = enumerate_monitors()
    installed = bool(packages) or rc == 0 or settings_file.is_file() or bool(control_exe)
    driver_name = ""
    if any("mttvdd" in p.lower() for p in packages) or service_state:
        driver_name = "MTT Virtual Display Driver (VDD)"
    elif any("idd" in p.lower() for p in packages):
        driver_name = "IddSampleDriver / Indirect Display Driver"

    vd.update(
        {
            "installed": installed,
            "driver": driver_name,
            "service": service_name,
            "service_state": service_state,
            "driver_packages": packages[:10],
            "settings_file": str(settings_file) if settings_file.is_file() else "",
            "control_exe": control_exe,
            "active_monitors": len(monitors),
            "second_monitor_active": len(monitors) >= 2,
        }
    )
    return vd


def detect_sunshine(cfg: dict[str, Any]) -> dict[str, Any]:
    sun = cfg.setdefault("sunshine", {})
    service_name = str(sun.get("service") or "SunshineService")
    rc, out = run_sc_query(service_name)
    state = parse_service_state(out) if rc == 0 else ""
    install_dir = Path("C:/Program Files/Sunshine")
    conf_path = install_dir / "config" / "sunshine.conf"
    output_name = ""
    if conf_path.is_file():
        try:
            for line in conf_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                if line.strip().startswith("output_name"):
                    output_name = line.split("=", 1)[1].strip() if "=" in line else ""
        except OSError:
            pass
    sun.update(
        {
            "installed": install_dir.is_dir() or rc == 0,
            "service": service_name,
            "service_state": state,
            "install_dir": str(install_dir) if install_dir.is_dir() else "",
            "config": str(conf_path) if conf_path.is_file() else "",
            "output_name": output_name,
        }
    )
    return sun


def ensure_environment(cfg: dict[str, Any], logger: logging.Logger) -> bool:
    """Проверяет пути в cfg['paths']; при необходимости ищет/спрашивает. Возвращает True, если что-то изменено."""
    paths = cfg.setdefault("paths", {})
    changed = False

    def ask(prompt: str) -> Optional[Path]:
        try:
            answer = input(prompt).strip().strip('"')
        except (EOFError, KeyboardInterrupt):
            return None
        return Path(answer) if answer else None

    # --- Cemu.exe ---
    cemu: Optional[Path] = Path(paths["cemu_exe"]) if paths.get("cemu_exe") else None
    if not (cemu and cemu.is_file()):
        logger.warning("Cemu.exe по пути из config.json не найден — ищу...")
        cemu = discover_cemu_exe()
        if not cemu:
            cemu = ask("Cemu.exe не найден. Введите полный путь к Cemu.exe: ")
        if not (cemu and cemu.is_file()):
            raise SystemExit("Cemu.exe не найден. Укажите путь в config.json -> paths.cemu_exe")
        paths["cemu_exe"] = str(cemu)
        paths["cemu_dir"] = str(cemu.parent)
        changed = True

    # --- mlc01 ---
    mlc: Optional[Path] = Path(paths["mlc01"]) if paths.get("mlc01") else None
    if not (mlc and mlc.is_dir()):
        logger.warning("mlc01 по пути из config.json не найдена — ищу...")
        mlc = discover_mlc01(cemu)
        if not mlc:
            mlc = ask("Папка mlc01 не найдена. Введите полный путь к папке mlc01: ")
        if not (mlc and mlc.is_dir()):
            raise SystemExit("Папка mlc01 не найдена. Укажите путь в config.json -> paths.mlc01")
        paths["mlc01"] = str(mlc)
        changed = True

    # --- log.txt ---
    log_path: Optional[Path] = Path(paths["log_file"]) if paths.get("log_file") else None
    if not (log_path and log_path.is_file()):
        existing, default_log = discover_log_file(cemu)
        if existing:
            log_path = existing
        else:
            logger.warning("log.txt пока не найден (Cemu создаст его при запуске): %s", default_log)
            if not paths.get("log_file"):
                log_path = default_log
            else:
                log_path = default_log
        paths["log_file"] = str(log_path)
        changed = True

    cache = Path(os.environ.get("APPDATA", "")) / "Cemu" / "title_list_cache.xml"
    desired_cache = str(cache) if cache.is_file() else ""
    if paths.get("title_list_cache", "") != desired_cache:
        paths["title_list_cache"] = desired_cache
        changed = True

    return changed


# ---------------------------------------------------------------------------
# Сканирование Title ID
# ---------------------------------------------------------------------------
def load_title_names(cache_path: Optional[Path]) -> dict[str, str]:
    names = dict(KNOWN_TITLE_NAMES)
    if cache_path and cache_path.is_file():
        try:
            root = ET.parse(cache_path).getroot()
            for t in root.findall(".//title"):
                raw = (t.get("titleId") or "").strip().upper()
                name = (t.findtext("name") or "").strip()
                if len(raw) == 16 and re.fullmatch(r"[0-9A-F]{16}", raw) and name:
                    names[f"{raw[:8]}-{raw[8:]}"] = name
        except (ET.ParseError, OSError):
            pass
    return names


def _meta_name(meta_dir: Path) -> str:
    mx = meta_dir / "meta.xml"
    if not mx.is_file():
        return ""
    try:
        txt = mx.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    for tag in ("longname_en", "shortname_en"):
        m = re.search(rf"<{tag}[^>]*>([^<]+)</{tag}>", txt)
        if m:
            return m.group(1).strip()
    return ""


def scan_titles(mlc01: Path, cache_path: Optional[Path]) -> dict[str, dict[str, Any]]:
    names = load_title_names(cache_path)
    titles: dict[str, dict[str, Any]] = {}
    for source in ("sys", "usr"):
        base = mlc01 / source / "title"
        if not base.is_dir():
            continue
        for hi_dir in sorted(_iter_dirs(base)):
            if not re.fullmatch(r"[0-9A-Fa-f]{8}", hi_dir.name):
                continue
            for lo_dir in sorted(_iter_dirs(hi_dir)):
                if not re.fullmatch(r"[0-9A-Fa-f]{8}", lo_dir.name):
                    continue
                tid = f"{hi_dir.name.upper()}-{lo_dir.name.upper()}"
                try:
                    rpx_files = sorted(lo_dir.rglob("*.rpx"))
                except OSError:
                    rpx_files = []
                if not rpx_files:
                    continue
                code_rpx = [p for p in rpx_files if any(part.lower() == "code" for part in p.parts)]
                rpx = (code_rpx or rpx_files)[0]
                meta_dir = lo_dir / "meta"
                name = names.get(tid) or _meta_name(meta_dir) or rpx.stem
                titles[tid] = {
                    "name": name,
                    "path": str(rpx),
                    "meta": str(meta_dir) if meta_dir.is_dir() else "",
                    "source": source,
                }

    # Архивы .wua / .wux внутри mlc01 (если есть)
    try:
        for dirpath, _dirnames, filenames in os.walk(mlc01):
            for fn in filenames:
                if not fn.lower().endswith((".wua", ".wux")):
                    continue
                p = Path(dirpath) / fn
                m = re.search(r"([0-9A-Fa-f]{16})", p.stem)
                if not m:
                    continue
                h = m.group(1).upper()
                tid = f"{h[:8]}-{h[8:]}"
                if tid not in titles:
                    titles[tid] = {
                        "name": names.get(tid, p.stem),
                        "path": str(p),
                        "meta": "",
                        "source": "wua",
                    }
    except OSError:
        pass

    return dict(sorted(titles.items()))


# ---------------------------------------------------------------------------
# WinAPI: DPI, мониторы, окна
# ---------------------------------------------------------------------------
user32 = ctypes.windll.user32
_winapi_ready = False

MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.c_void_p, wt.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)


class RECT(ctypes.Structure):
    _fields_ = [("left", wt.LONG), ("top", wt.LONG), ("right", wt.LONG), ("bottom", wt.LONG)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wt.DWORD),
        ("szDevice", wt.WCHAR * 32),
    ]


def init_winapi() -> None:
    global _winapi_ready
    if _winapi_ready:
        return
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:  # noqa: BLE001
            try:
                user32.SetProcessDPIAware()
            except Exception:  # noqa: BLE001
                pass

    user32.GetMonitorInfoW.argtypes = [wt.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
    user32.GetMonitorInfoW.restype = wt.BOOL
    user32.EnumDisplayMonitors.argtypes = [wt.HDC, ctypes.c_void_p, MONITORENUMPROC, wt.LPARAM]
    user32.EnumDisplayMonitors.restype = wt.BOOL
    user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    user32.FindWindowW.restype = wt.HWND
    user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsWindowVisible.restype = wt.BOOL
    user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
    user32.EnumWindows.restype = wt.BOOL
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowThreadProcessId.restype = wt.DWORD
    user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
    user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
    user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
    user32.SetWindowPos.argtypes = [
        wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT
    ]
    user32.SetWindowPos.restype = wt.BOOL
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wt.BOOL
    user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    user32.GetAncestor.restype = wt.HWND
    _winapi_ready = True


def force_topmost(hwnd: int) -> None:
    """Принудительно поднимает окно на самый верх (поверх полноэкранного Cemu)."""
    if not hwnd:
        return
    init_winapi()
    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_NOACTIVATE = 0x0010
    SWP_SHOWWINDOW = 0x0040
    HWND_TOPMOST = wt.HWND(-1)
    user32.SetWindowPos(
        hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW
    )


def enumerate_monitors() -> list[dict[str, Any]]:
    init_winapi()
    result: list[dict[str, Any]] = []

    def _cb(hmon, _hdc, _lprect, _lparam):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            result.append(
                {
                    "x": int(r.left),
                    "y": int(r.top),
                    "width": int(r.right - r.left),
                    "height": int(r.bottom - r.top),
                    "primary": bool(info.dwFlags & 1),
                    "device": info.szDevice,
                }
            )
        return True

    user32.EnumDisplayMonitors(0, None, MONITORENUMPROC(_cb), 0)
    result.sort(key=lambda m: (not m["primary"], m["x"], m["y"]))
    return result


def get_window_title(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def find_window_by_title(title: str, timeout: float = 0.0) -> Optional[int]:
    init_winapi()
    deadline = time.time() + max(0.0, timeout)
    while True:
        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            return int(hwnd)
        found: list[int] = []

        def _cb(h, _lparam):
            if user32.IsWindowVisible(h):
                t = get_window_title(h)
                if title.lower() in t.lower():
                    found.append(int(h))
                    return False
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
        if found:
            return found[0]
        if time.time() >= deadline:
            return None
        time.sleep(0.1)


def find_gamepad_window(pid: Optional[int], patterns: list[str], timeout: float = 0.0) -> Optional[int]:
    """Ищет окно GamePad View. Cemu локализует заголовок («Окно GamePad»), поэтому матчим по подстроке."""
    init_winapi()
    pats = [p.lower() for p in patterns if p]
    if not pats:
        pats = ["gamepad", "геймпад"]
    deadline = time.time() + max(0.0, timeout)
    while True:
        found: list[int] = []

        def _cb(h, _lparam):
            if not user32.IsWindowVisible(h):
                return True
            title = get_window_title(h).strip().lower()
            if not title or not any(p in title for p in pats):
                return True
            if pid is not None:
                wpid = wt.DWORD(0)
                user32.GetWindowThreadProcessId(h, ctypes.byref(wpid))
                if wpid.value != pid:
                    return True
            found.append(int(h))
            return False

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
        if found:
            return found[0]
        if time.time() >= deadline:
            return None
        time.sleep(0.1)


def find_cemu_main_window(pid: int, timeout: float) -> Optional[int]:
    init_winapi()
    deadline = time.time() + max(0.0, timeout)
    while True:
        found: list[int] = []

        def _cb(h, _lparam):
            wpid = wt.DWORD(0)
            user32.GetWindowThreadProcessId(h, ctypes.byref(wpid))
            if wpid.value == pid and user32.IsWindowVisible(h):
                t = get_window_title(h).strip()
                if t and t.lower() != "gamepad view":
                    found.append(int(h))
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
        if found:
            return found[0]
        if time.time() >= deadline:
            return None
        time.sleep(0.15)


def configure_gamepad_window(hwnd: int, rect: dict[str, Any], borderless: bool = True, topmost: bool = False) -> None:
    init_winapi()
    GWL_STYLE = -16
    WS_POPUP = 0x80000000
    WS_VISIBLE = 0x10000000
    SWP_FRAMECHANGED = 0x0020
    SWP_SHOWWINDOW = 0x0040
    SWP_NOACTIVATE = 0x0010
    HWND_TOPMOST = wt.HWND(-1)
    HWND_TOP = wt.HWND(0)
    SW_SHOW = 5

    if borderless:
        user32.SetWindowLongPtrW(hwnd, GWL_STYLE, WS_POPUP | WS_VISIBLE)
    insert_after = HWND_TOPMOST if topmost else HWND_TOP
    flags = SWP_FRAMECHANGED | SWP_SHOWWINDOW | SWP_NOACTIVATE
    user32.SetWindowPos(
        hwnd,
        insert_after,
        int(rect["x"]),
        int(rect["y"]),
        int(rect["width"]),
        int(rect["height"]),
        flags,
    )
    user32.ShowWindow(hwnd, SW_SHOW)


# ---------------------------------------------------------------------------
# XInput (Guide button, 0x0400) через XInputGetStateEx (ординал 100)
# ---------------------------------------------------------------------------
class XINPUT_GAMEPAD(ctypes.Structure):
    _fields_ = [
        ("wButtons", wt.WORD),
        ("bLeftTrigger", wt.BYTE),
        ("bRightTrigger", wt.BYTE),
        ("sThumbLX", wt.SHORT),
        ("sThumbLY", wt.SHORT),
        ("sThumbRX", wt.SHORT),
        ("sThumbRY", wt.SHORT),
    ]


class XINPUT_STATE(ctypes.Structure):
    _fields_ = [("dwPacketNumber", wt.DWORD), ("Gamepad", XINPUT_GAMEPAD)]


class XInputGuidePoller:
    def __init__(self, logger: logging.Logger):
        self.logger = logger
        self._get_state = None
        self.has_guide = False
        try:
            dll = ctypes.WinDLL("xinput1_4.dll")
            try:
                fn = dll[100]  # XInputGetStateEx — недокументированный ординал с Guide
                self.has_guide = True
            except Exception:  # noqa: BLE001
                fn = dll.XInputGetState
                self.logger.warning(
                    "xinput1_4.dll: ординал 100 (XInputGetStateEx) недоступен — кнопка Guide не будет видна"
                )
            fn.argtypes = [wt.DWORD, ctypes.POINTER(XINPUT_STATE)]
            fn.restype = wt.DWORD
            self._get_state = fn
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("XInput недоступен: %s", exc)

    def guide_pressed(self) -> bool:
        if self._get_state is None:
            return False
        state = XINPUT_STATE()
        for slot in range(4):
            if self._get_state(slot, ctypes.byref(state)) == 0:
                if state.Gamepad.wButtons & GUIDE_BUTTON:
                    return True
        return False


# ---------------------------------------------------------------------------
# Загрузочные экраны (Pillow + tkinter) и bootSound
# ---------------------------------------------------------------------------
def is_blank_image(path: Path, threshold: int = 8) -> bool:
    """True, если картинка отсутствует, не читается или практически однотонная/чёрная."""
    try:
        from PIL import Image

        with Image.open(path) as im:
            extrema = im.convert("RGB").getextrema()
        return all(hi <= threshold for (_lo, hi) in extrema)
    except Exception:  # noqa: BLE001
        return True


def _load_font(size: int, bold: bool = False):
    from PIL import ImageFont

    windir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    names = ["segoeuib.ttf", "arialbd.ttf", "arial.ttf"] if bold else ["segoeui.ttf", "arial.ttf"]
    for name in names:
        p = windir / name
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), max(8, size))
            except Exception:  # noqa: BLE001
                pass
    return ImageFont.load_default()


def build_fallback_splash(meta_dir: Path, width: int, height: int, title_name: str = ""):
    """Заставка в стиле Wii U для тайтлов, у которых bootTvTex/bootDrcTex чёрные.

    Синий градиент со свечением, надпись «Wii U», иконка приложения со скруглёнными
    углами и тенью, название, логотип Nintendo и точки загрузки.
    """
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    meta = Path(meta_dir)
    s = height / 720.0
    cx = width // 2

    # Фон: синий градиент в духе Wii U (ярко-синий сверху -> глубокий синий снизу)
    top = (0, 116, 214)
    bottom = (4, 20, 72)
    grad = Image.new("RGB", (1, max(2, height)))
    px = grad.load()
    for y in range(grad.height):
        t = y / max(1, grad.height - 1)
        px[0, y] = tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
    img = grad.resize((width, height)).convert("RGBA")

    # Мягкое свечение в центре
    glow = Image.new("L", (width, height), 0)
    rx = int(min(width, height) * 0.55)
    ry = int(height * 0.46)
    cy_icon = int(height * 0.43)
    ImageDraw.Draw(glow).ellipse((cx - rx, cy_icon - ry, cx + rx, cy_icon + ry), fill=95)
    glow = glow.filter(ImageFilter.GaussianBlur(max(8, int(90 * s))))
    light = Image.new("RGBA", (width, height), (90, 190, 255, 0))
    light.putalpha(glow)
    img = Image.alpha_composite(img, light)
    draw = ImageDraw.Draw(img)

    # Надпись «Wii U» сверху
    try:
        wii_font = _load_font(int(round(52 * s)), bold=True)
        wii_txt, u_txt = "Wii ", "U"
        w1 = draw.textlength(wii_txt, font=wii_font)
        w2 = draw.textlength(u_txt, font=wii_font)
        wy = int(height * 0.115)
        x0 = cx - (w1 + w2) / 2
        bbox = draw.textbbox((0, 0), "Wii U", font=wii_font)
        th = bbox[3] - bbox[1]
        ty = wy - th // 2 - bbox[1]
        draw.text((x0, ty), wii_txt, font=wii_font, fill=(255, 255, 255, 245))
        draw.text((x0 + w1, ty), u_txt, font=wii_font, fill=(126, 214, 255, 255))
    except Exception:  # noqa: BLE001
        pass

    # Иконка приложения с тенью
    icon_path = meta / "iconTex.tga"
    icon_drawn = False
    if icon_path.is_file():
        try:
            with Image.open(icon_path) as src:
                icon = src.convert("RGBA")
            target = max(64, int(round(232 * s)))
            k = target / max(icon.width, icon.height)
            icon = icon.resize((max(1, int(icon.width * k)), max(1, int(icon.height * k))), Image.Resampling.LANCZOS)
            radius = max(6, int(icon.width * 0.18))
            mask = Image.new("L", icon.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle(
                (0, 0, icon.width - 1, icon.height - 1), radius=radius, fill=255
            )
            alpha = ImageChops.multiply(icon.getchannel("A"), mask)
            ix = cx - icon.width // 2
            iy = cy_icon - icon.height // 2
            # Тень
            sh_pad = max(10, int(28 * s))
            shadow = Image.new("L", (icon.width + sh_pad * 2, icon.height + sh_pad * 2), 0)
            ImageDraw.Draw(shadow).rounded_rectangle(
                (sh_pad, sh_pad, sh_pad + icon.width - 1, sh_pad + icon.height - 1), radius=radius, fill=150
            )
            shadow = shadow.filter(ImageFilter.GaussianBlur(max(4, int(12 * s))))
            sh_layer = Image.new("RGBA", shadow.size, (0, 8, 30, 0))
            sh_layer.putalpha(shadow)
            img.alpha_composite(sh_layer, (ix - sh_pad, iy - sh_pad + int(10 * s)))
            img.paste(icon, (ix, iy), alpha)
            icon_drawn = True
        except Exception:  # noqa: BLE001
            pass

    # Название приложения
    if title_name:
        try:
            draw = ImageDraw.Draw(img)
            font_size = int(round(46 * s))
            font = _load_font(font_size, bold=True)
            max_w = int(width * 0.8)
            while font_size > 12 and draw.textlength(title_name, font=font) > max_w:
                font_size -= 2
                font = _load_font(font_size, bold=True)
            y = int(height * (0.675 if icon_drawn else 0.5))
            bbox = draw.textbbox((0, 0), title_name, font=font)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            tx = cx - tw // 2 - bbox[0]
            ty = y - th // 2 - bbox[1]
            draw.text((tx + max(1, int(2 * s)), ty + max(1, int(2 * s))), title_name, font=font, fill=(0, 10, 40, 140))
            draw.text((tx, ty), title_name, font=font, fill=(245, 248, 255, 255))
        except Exception:  # noqa: BLE001
            pass

    # Разделительная линия
    try:
        draw = ImageDraw.Draw(img)
        lw = max(60, int(140 * s))
        lh = max(2, int(4 * s))
        ly = int(height * 0.735)
        draw.rounded_rectangle((cx - lw // 2, ly - lh // 2, cx + lw // 2, ly + lh // 2), radius=lh, fill=(126, 214, 255, 200))
    except Exception:  # noqa: BLE001
        pass

    # Логотип Nintendo (из bootLogoTex.tga: белый на прозрачном)
    logo_path = meta / "bootLogoTex.tga"
    if logo_path.is_file():
        try:
            with Image.open(logo_path) as src:
                raw_logo = src.convert("RGBA")
            gray = raw_logo.convert("L")
            alpha_lut = [min(255, int((255 - v) * 1.9)) for v in range(256)]
            logo = Image.new("RGBA", raw_logo.size, (245, 247, 255, 0))
            logo.putalpha(gray.point(alpha_lut))
            target_w = max(80, int(round(250 * s)))
            k = target_w / max(1, logo.width)
            logo = logo.resize((target_w, max(1, int(round(logo.height * k)))), Image.Resampling.LANCZOS)
            y = int(height * 0.80)
            img.alpha_composite(logo, (cx - logo.width // 2, y - logo.height // 2))
        except Exception:  # noqa: BLE001
            pass

    # Точки загрузки (в Tk-окне они анимируются поверх картинки)
    try:
        draw = ImageDraw.Draw(img)
        r = max(3, int(round(6 * s)))
        step = max(14, int(round(24 * s)))
        dy = int(height * 0.905)
        for i in range(3):
            dx = cx + (i - 1) * step
            color = (255, 255, 255, 255) if i == 0 else (110, 170, 235, 180)
            draw.ellipse((dx - r, dy - r, dx + r, dy + r), fill=color)
    except Exception:  # noqa: BLE001
        pass

    return img.convert("RGB")


class SplashManager:
    """Tk-окна живут в отдельном потоке; общение через очередь."""

    def __init__(self, logger: logging.Logger):
        self.logger = logger
        self._queue: "queue.Queue[tuple]" = queue.Queue()
        self._ready = threading.Event()
        self._root = None
        self._tk = None
        self._windows: list[Any] = []
        self._images: list[Any] = []
        self._hwnds: list[int] = []
        self._dots: list[tuple[Any, list[int]]] = []
        self._anim_job = None
        self._top_job = None
        self._phase = 0
        self._thread = threading.Thread(target=self._tk_main, name="tk-splash", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=10)

    def _tk_main(self) -> None:
        try:
            import tkinter as tk

            self._tk = tk
            self._root = tk.Tk()
            self._root.withdraw()
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("tkinter недоступен — загрузочные экраны отключены: %s", exc)
            self._ready.set()
            return
        self._ready.set()
        self._root.after(40, self._poll)
        try:
            self._root.mainloop()
        except Exception:  # noqa: BLE001
            pass

    def _poll(self) -> None:
        root = self._root
        if root is None:
            return
        try:
            while True:
                cmd = self._queue.get_nowait()
                kind = cmd[0]
                if kind == "show":
                    self._show(*cmd[1:])
                elif kind == "hide":
                    self._hide()
                elif kind == "quit":
                    self._hide()
                    root.quit()
                    return
        except queue.Empty:
            pass
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("Splash: %s", exc)
        try:
            root.after(40, self._poll)
        except Exception:  # noqa: BLE001
            pass

    def _hide(self) -> None:
        root = self._root
        for job in (self._anim_job, self._top_job):
            if job is not None and root is not None:
                try:
                    root.after_cancel(job)
                except Exception:  # noqa: BLE001
                    pass
        self._anim_job = None
        self._top_job = None
        for win in self._windows:
            try:
                win.destroy()
            except Exception:  # noqa: BLE001
                pass
        self._windows.clear()
        self._images.clear()
        self._hwnds.clear()
        self._dots.clear()

    def _animate(self) -> None:
        """Переливание точек загрузки на заставке."""
        root = self._root
        if root is None or not self._dots:
            return
        self._phase = (self._phase + 1) % 3
        for canvas, dots in self._dots:
            try:
                for i, dot in enumerate(dots):
                    canvas.itemconfigure(
                        dot, fill=("#ffffff" if i == self._phase else "#6ea8d8")
                    )
            except Exception:  # noqa: BLE001
                pass
        try:
            self._anim_job = root.after(320, self._animate)
        except Exception:  # noqa: BLE001
            self._anim_job = None

    def _reassert_topmost(self) -> None:
        """Периодически поднимает заставку, чтобы полноэкранный Cemu её не перекрыл."""
        root = self._root
        if root is None or not self._windows:
            return
        for win, hwnd in zip(self._windows, self._hwnds):
            try:
                win.attributes("-topmost", True)
                win.lift()
            except Exception:  # noqa: BLE001
                pass
            try:
                force_topmost(hwnd)
            except Exception:  # noqa: BLE001
                pass
        try:
            self._top_job = root.after(200, self._reassert_topmost)
        except Exception:  # noqa: BLE001
            self._top_job = None

    def _show(
        self,
        meta_dir: Path,
        primary: Optional[dict[str, Any]],
        second: Optional[dict[str, Any]],
        show_tv: bool,
        show_gamepad: bool,
        title_name: str = "",
        fallback: bool = True,
    ) -> None:
        self._hide()
        if self._root is None or self._tk is None:
            return
        tk = self._tk
        try:
            from PIL import Image, ImageTk
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("Pillow недоступен — загрузочные экраны отключены: %s", exc)
            return
        meta = Path(meta_dir)
        targets: list[tuple[str, dict[str, Any]]] = []
        if show_tv and primary:
            targets.append(("bootTvTex.tga", primary))
        if show_gamepad and second:
            targets.append(("bootDrcTex.tga", second))
        for tex_name, mon in targets:
            img_path = meta / tex_name
            try:
                w, h = int(mon["width"]), int(mon["height"])
                img = None
                used_fallback = False
                if img_path.is_file() and not is_blank_image(img_path):
                    img = Image.open(img_path).convert("RGB").resize((w, h), Image.Resampling.LANCZOS)
                elif fallback:
                    img = build_fallback_splash(meta, w, h, title_name)
                    used_fallback = True
                    self.logger.info(
                        "Заставка %s: %s пустая/отсутствует — собрана в стиле Wii U из iconTex/bootLogoTex (%s)",
                        tex_name,
                        img_path.name,
                        title_name or meta,
                    )
                if img is None:
                    self.logger.info("Заставка %s пропущена: %s пустая/отсутствует", tex_name, img_path.name)
                    continue
                photo = ImageTk.PhotoImage(img)
                win = tk.Toplevel(self._root)
                win.overrideredirect(True)
                win.geometry(f"{w}x{h}+{int(mon['x'])}+{int(mon['y'])}")
                win.configure(bg="#041448")
                win.attributes("-topmost", True)
                canvas = tk.Canvas(win, width=w, height=h, highlightthickness=0, bd=0, bg="#041448")
                canvas.pack(fill="both", expand=True)
                canvas.create_image(0, 0, anchor="nw", image=photo)
                if used_fallback:
                    # Анимированные точки загрузки (как на заставке Wii U)
                    r = max(3, int(round(6 * h / 720.0)))
                    step = max(14, int(round(24 * h / 720.0)))
                    dy = int(h * 0.905)
                    cx = w // 2
                    dots: list[int] = []
                    for i in range(3):
                        dx = cx + (i - 1) * step
                        dots.append(
                            canvas.create_oval(
                                dx - r, dy - r, dx + r, dy + r,
                                fill=("#ffffff" if i == self._phase else "#6ea8d8"), outline="",
                            )
                        )
                    self._dots.append((canvas, dots))
                win.update_idletasks()
                win.lift()
                try:
                    init_winapi()
                    hwnd = int(user32.GetAncestor(win.winfo_id(), 2) or win.winfo_id())
                except Exception:  # noqa: BLE001
                    hwnd = 0
                self._windows.append(win)
                self._images.append(photo)
                self._hwnds.append(hwnd)
                force_topmost(hwnd)
            except Exception as exc:  # noqa: BLE001
                self.logger.warning("Не удалось показать %s: %s", img_path.name, exc)

        if self._windows:
            root = self._root
            try:
                self._anim_job = root.after(320, self._animate) if self._dots else None
                self._top_job = root.after(200, self._reassert_topmost)
            except Exception:  # noqa: BLE001
                pass

    def show(
        self,
        meta_dir: Path,
        primary: Optional[dict[str, Any]],
        second: Optional[dict[str, Any]],
        show_tv: bool = True,
        show_gamepad: bool = True,
        title_name: str = "",
        fallback: bool = True,
    ) -> None:
        self._queue.put(("show", Path(meta_dir), primary, second, show_tv, show_gamepad, title_name, fallback))

    def hide(self) -> None:
        self._queue.put(("hide",))

    def close(self) -> None:
        self._queue.put(("quit",))


class BootSoundPlayer:
    def __init__(self, logger: logging.Logger):
        self.logger = logger
        self._thread: Optional[threading.Thread] = None

    def play(self, btsnd_path: Path, samplerate: int = 48000, channels: int = 2) -> None:
        self.stop()
        self._thread = threading.Thread(
            target=self._play, args=(Path(btsnd_path), samplerate, channels), name="boot-sound", daemon=True
        )
        self._thread.start()

    def _play(self, path: Path, samplerate: int, channels: int) -> None:
        try:
            import numpy as np
            import sounddevice as sd

            raw = path.read_bytes()
            if len(raw) <= 8:
                return
            pcm = raw[8:]  # отбрасываем 8-байтовый заголовок .btsnd
            frame = 2 * channels
            pcm = pcm[: len(pcm) - (len(pcm) % frame)]
            if not pcm:
                return
            arr = np.frombuffer(pcm, dtype=">i2").astype(np.int16).reshape(-1, channels)
            sd.play(arr, samplerate=samplerate, blocking=True)
        except Exception as exc:  # noqa: BLE001
            self.logger.debug("bootSound не воспроизведён (%s): %s", path.name, exc)

    def stop(self) -> None:
        try:
            import sounddevice as sd

            sd.stop()
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------------------
# Разбор Title ID из строк лога Cemu
# ---------------------------------------------------------------------------
def extract_title_ids(line: str) -> list[str]:
    ids: list[str] = []

    def add(tid: str) -> None:
        if tid not in ids:
            ids.append(tid)

    for m in TITLE_ID_LINE_RE.finditer(line):
        add(f"{m.group(1).upper()}-{m.group(2).upper()}")
    if re.search(r"title|mount|launch|boot|rpx|wua|wux|game", line, re.I):
        for m in TITLE_ID_HEX16_RE.finditer(line):
            h = m.group(1).upper()
            add(f"{h[:8]}-{h[8:]}")
        for m in TITLE_ID_DASH_RE.finditer(line):
            add(f"{m.group(1).upper()}-{m.group(2).upper()}")
    return ids


# ---------------------------------------------------------------------------
# Оркестратор
# ---------------------------------------------------------------------------
class WiiULauncher:
    def __init__(self, cfg: dict[str, Any], config_path: Path, logger: logging.Logger, args: argparse.Namespace):
        self.cfg = cfg
        self.config_path = config_path
        self.logger = logger
        self.args = args
        self.monitors = enumerate_monitors()
        self.primary = next((m for m in self.monitors if m["primary"]), self.monitors[0] if self.monitors else None)
        self.second = self._pick_second_monitor()
        self.splash = SplashManager(logger)
        self.sound = BootSoundPlayer(logger)
        self.xinput = XInputGuidePoller(logger)
        self.proc: Optional[subprocess.Popen] = None
        self.current_title: Optional[str] = None
        self.log_offset = 0
        self._log_partial = b""
        self._stop = threading.Event()
        self.gyro_proc: Optional[subprocess.Popen] = None

    # ---- мониторы ----
    def _pick_second_monitor(self) -> Optional[dict[str, Any]]:
        sm = self.cfg.get("second_monitor", {})
        if not sm.get("enabled", True):
            return None
        if sm.get("auto_detect", True):
            others = [m for m in self.monitors if not m["primary"]]
            return others[0] if others else None
        return {
            "x": int(sm.get("x", 1366)),
            "y": int(sm.get("y", 0)),
            "width": int(sm.get("width", 854)),
            "height": int(sm.get("height", 480)),
            "primary": False,
            "device": "config",
        }

    # ---- лог ----
    def _seek_log_end(self) -> None:
        self._log_partial = b""
        try:
            self.log_offset = Path(self.cfg["paths"]["log_file"]).stat().st_size
        except OSError:
            self.log_offset = 0

    def _read_new_log_lines(self) -> list[str]:
        path = Path(self.cfg["paths"]["log_file"])
        try:
            size = path.stat().st_size
        except OSError:
            return []
        if size < self.log_offset:
            # Cemu перезаписал log.txt при старте
            self.log_offset = 0
            self._log_partial = b""
        if size == self.log_offset:
            return []
        try:
            with open(path, "rb") as f:
                f.seek(self.log_offset)
                chunk = f.read(size - self.log_offset)
            self.log_offset += len(chunk)
        except OSError:
            return []
        data = self._log_partial + chunk
        parts = data.split(b"\n")
        self._log_partial = parts.pop()
        return [raw.decode("utf-8", errors="replace").rstrip("\r") for raw in parts]

    # ---- Cemu ----
    def _find_meta_dir(self, title_id: str) -> Optional[Path]:
        mlc = Path(self.cfg["paths"]["mlc01"])
        hi, lo = title_id.split("-")
        for source in ("sys", "usr"):
            meta = mlc / source / "title" / hi / lo / "meta"
            if meta.is_dir():
                return meta
        return None

    def _stop_cemu(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is None:
            return
        if proc.poll() is None:
            self.logger.info("Останавливаю Cemu (PID %s)...", proc.pid)
            try:
                proc.terminate()
            except Exception:  # noqa: BLE001
                pass
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    proc.wait(timeout=3)
                except Exception:  # noqa: BLE001
                    pass
        if proc.poll() is None:
            subprocess.run(
                ["taskkill", "/F", "/PID", str(proc.pid), "/T"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )

    def _launch_title(self, title_id: str) -> bool:
        titles = self.cfg.get("titles", {})
        entry = titles.get(title_id)
        if not entry:
            self.logger.error("Title %s отсутствует в config.json -> titles", title_id)
            return False
        game_path = Path(entry["path"])
        if not game_path.is_file():
            self.logger.error("Файл для запуска не найден: %s", game_path)
            return False

        self.logger.info("=== Запуск %s — %s ===", title_id, entry.get("name", "?"))
        bs = self.cfg.get("boot_screens", {})
        meta_dir = Path(entry["meta"]) if entry.get("meta") else self._find_meta_dir(title_id)
        if meta_dir is not None and not meta_dir.is_dir():
            meta_dir = None
        title_name = str(entry.get("name", ""))
        splash_shown = False
        splash_start = 0.0

        # 1) Сначала поднимаем заставку поверх всего (в т.ч. поверх ещё работающего Cemu),
        #    и только потом останавливаем старый Cemu — переключение приложений не видно.
        if bs.get("enabled", True) and meta_dir is not None:
            has_assets = any(
                (meta_dir / n).is_file()
                for n in ("bootTvTex.tga", "bootDrcTex.tga", "iconTex.tga", "bootLogoTex.tga")
            )
            tv_ok = bool(bs.get("show_tv", True) and self.primary and has_assets)
            drc_ok = bool(bs.get("show_gamepad", True) and self.second and has_assets)
            if tv_ok or drc_ok:
                self.splash.show(
                    meta_dir,
                    self.primary,
                    self.second,
                    bool(bs.get("show_tv", True)),
                    bool(bs.get("show_gamepad", True)),
                    title_name,
                    bool(bs.get("fallback", True)),
                )
                splash_shown = True
                splash_start = time.time()
            if bs.get("play_sound", True) and (meta_dir / "bootSound.btsnd").is_file():
                self.sound.play(
                    meta_dir / "bootSound.btsnd",
                    int(bs.get("sound_sample_rate", 48000)),
                    int(bs.get("sound_channels", 2)),
                )
        else:
            self.splash.hide()
            self.sound.stop()

        self._stop_cemu()

        cemu_exe = Path(self.cfg["paths"]["cemu_exe"])
        cemu_args = [str(a) for a in self.cfg.get("cemu_args", ["-f"])]
        cmd = [str(cemu_exe)] + cemu_args + ["-g", str(game_path)]
        cwd = self.cfg["paths"].get("cemu_dir") or str(cemu_exe.parent)
        # Новый Cemu перезапишет log.txt — читаем его с начала
        self.log_offset = 0
        self._log_partial = b""
        try:
            self.proc = subprocess.Popen(
                cmd,
                cwd=cwd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
        except OSError as exc:
            self.logger.error("Не удалось запустить Cemu: %s", exc)
            self.splash.hide()
            self.sound.stop()
            return False

        self.current_title = title_id
        self.logger.info("Cemu запущен (PID %s): %s", self.proc.pid, " ".join(cmd))

        # Ждём главное окно Cemu (пока оно не появится — держим загрузочный экран)
        max_wait = float(bs.get("max_seconds", 20.0)) if splash_shown else 25.0
        main_hwnd = find_cemu_main_window(self.proc.pid, timeout=max(max_wait, 5.0))
        if main_hwnd:
            self.logger.info("Окно Cemu найдено (hwnd=0x%X)", main_hwnd)
        else:
            self.logger.warning("Главное окно Cemu не появилось за %.1f с", max_wait)

        if splash_shown:
            # Держим заставку, пока Cemu не напишет в log.txt, что тайтл загружен и запущен,
            # чтобы под ней не было видно чёрного окна/перезапуска эмулятора.
            run_seen = False
            loaded_at: Optional[float] = None
            deadline = time.time() + max_wait
            while time.time() < deadline and self.proc.poll() is None:
                for line in self._read_new_log_lines():
                    if "Run title" in line:
                        run_seen = True
                    elif "Loaded title" in line and loaded_at is None:
                        loaded_at = time.time()
                if run_seen:
                    break
                if loaded_at is not None and (time.time() - loaded_at) >= 0.7:
                    break
                time.sleep(0.05)
            if not run_seen and loaded_at is None:
                self.logger.warning(
                    "Cemu не сообщил о загрузке тайтла за %.1f с — снимаю заставку", max_wait
                )
            else:
                self.logger.info("Тайтл загружен Cemu — снимаю заставку")
            min_s = float(bs.get("min_seconds", 1.5))
            elapsed = time.time() - splash_start
            if elapsed < min_s:
                time.sleep(min_s - elapsed)
            # Небольшая пауза, чтобы первый кадр игры успел отрисоваться под заставкой
            settle = float(bs.get("settle_seconds", 0.35))
            if settle > 0:
                time.sleep(settle)
            self.splash.hide()
            self.sound.stop()

        # GamePad View -> второй (виртуальный) монитор
        gw = self.cfg.get("gamepad_window", {})
        if self.second is not None:
            patterns = list(gw.get("title_patterns") or [str(gw.get("title", "GamePad View"))])
            hwnd = find_gamepad_window(
                self.proc.pid if self.proc else None, patterns, timeout=float(gw.get("wait_seconds", 20))
            )
            if hwnd:
                configure_gamepad_window(
                    hwnd,
                    self.second,
                    borderless=bool(gw.get("borderless", True)),
                    topmost=bool(gw.get("topmost", False)),
                )
                self.logger.info(
                    "GamePad View '%s' (hwnd=0x%X) -> %sx%s+%s+%s (без рамок)",
                    get_window_title(hwnd),
                    hwnd,
                    self.second["width"],
                    self.second["height"],
                    self.second["x"],
                    self.second["y"],
                )
            else:
                self.logger.warning("Окно GamePad View не найдено за %.0f с", gw.get("wait_seconds", 20))
        else:
            self.logger.warning(
                "Второй (виртуальный) монитор не обнаружен — GamePad View не переносится. "
                "Включите VDD (Virtual Display Driver) и проверьте мониторы."
            )
        return True

    # ---- главный цикл ----
    def run(self) -> int:
        menu_id = str(self.cfg.get("menu_title_id") or MENU_TITLE_ID)
        titles = self.cfg.get("titles", {})
        self.logger.info("Мониторы: %s", ", ".join(
            f"{m['device']} {m['width']}x{m['height']}+{m['x']}+{m['y']}{' (основной)' if m['primary'] else ''}"
            for m in self.monitors
        ) or "не найдены")
        if self.second:
            self.logger.info("Второй монитор для GamePad: %sx%s+%s+%s", self.second["width"], self.second["height"], self.second["x"], self.second["y"])
        if menu_id not in titles:
            self.logger.error("Wii U Menu (%s) нет в titles — выполните: python wiiu_launcher.py --rescan", menu_id)
            return 1

        start_id = self.args.title or menu_id
        if start_id not in titles:
            self.logger.error("Title %s не найден в config.json -> titles", start_id)
            return 1
        self._start_gyro_bridge()
        if not self._launch_title(start_id):
            return 1

        hb = self.cfg.get("home_button", {})
        poll = max(0.02, float(hb.get("poll_interval", 0.05)))
        debounce = max(0.1, float(hb.get("debounce_seconds", 0.6)))
        ignore_prefixes = {str(p).upper() for p in self.cfg.get("ignore_auto_switch_prefixes", ["00050030"])}
        guide_prev = False
        last_guide = 0.0

        try:
            while not self._stop.is_set():
                # 1) новые строки log.txt
                requested: Optional[str] = None
                for line in self._read_new_log_lines():
                    for tid in extract_title_ids(line):
                        if tid == self.current_title:
                            continue
                        if tid != menu_id and tid.split("-")[0] in ignore_prefixes:
                            continue
                        if tid == menu_id or tid in titles:
                            requested = tid
                            break
                    if requested:
                        break
                if requested:
                    name = titles.get(requested, {}).get("name", "Wii U Menu")
                    self.logger.info("В логе запрос запуска %s (%s)", requested, name)
                    self._launch_title(requested)
                    guide_prev = False

                # 2) Cemu жив?
                if self.proc is not None and self.proc.poll() is not None:
                    code = self.proc.returncode
                    if self.current_title != menu_id and self.cfg.get("relaunch_menu_on_exit", True):
                        # Приложение/игра закрылись (в т.ч. через выход в меню) — возвращаем Wii U Menu
                        self.logger.info(
                            "Cemu завершил работу (код %s) на %s — возвращаю Wii U Menu",
                            code,
                            self.current_title,
                        )
                        self.proc = None
                        if self._launch_title(menu_id):
                            guide_prev = False
                            continue
                        self.logger.error("Не удалось перезапустить Wii U Menu — выходим")
                        break
                    self.logger.info("Cemu завершил работу (код %s) — выходим", code)
                    break

                # 3) кнопка Home (Guide)
                if hb.get("enabled", True):
                    pressed = self.xinput.guide_pressed()
                    now = time.time()
                    if pressed and not guide_prev and (now - last_guide) >= debounce:
                        last_guide = now
                        if self.current_title != menu_id:
                            self.logger.info("Нажата кнопка Home (Guide) — возврат в Wii U Menu")
                            self._launch_title(menu_id)
                            guide_prev = False
                            continue
                    guide_prev = pressed

                time.sleep(poll)
        except KeyboardInterrupt:
            self.logger.info("Прервано пользователем (Ctrl+C)")
        finally:
            self.shutdown()
        return 0

    def _start_gyro_bridge(self) -> None:
        """Запускает DSU-мост гироскопа (Switch -> Cemu) одним фоновым процессом."""
        if not self.cfg.get("gyro_bridge", {}).get("enabled", True):
            return
        script = APP_DIR / "wiiu_gyro_bridge.py"
        if not script.is_file():
            return
        try:
            self.gyro_proc = subprocess.Popen(
                [sys.executable, str(script)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW,
            )
            self.logger.info("Gyro bridge запущен: DSU 127.0.0.1:26760, motion UDP 26761")
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("Gyro bridge не запущен: %s", exc)

    def shutdown(self) -> None:
        self._stop.set()
        self.sound.stop()
        try:
            self.splash.close()
        except Exception:  # noqa: BLE001
            pass
        self._stop_cemu()
        if self.gyro_proc is not None:
            try:
                if self.gyro_proc.poll() is None:
                    self.gyro_proc.terminate()
            except Exception:  # noqa: BLE001
                pass
            self.gyro_proc = None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def print_report(cfg: dict[str, Any], logger: logging.Logger, monitors: list[dict[str, Any]]) -> None:
    p = cfg["paths"]
    logger.info("--- Окружение ---")
    logger.info("Cemu.exe : %s", p.get("cemu_exe"))
    logger.info("log.txt  : %s (%s)", p.get("log_file"), "есть" if Path(p.get("log_file", "")).is_file() else "появится при запуске")
    logger.info("mlc01    : %s", p.get("mlc01"))
    vd = cfg.get("virtual_display", {})
    logger.info(
        "Виртуальный дисплей: installed=%s, driver=%s, service=%s [%s], второй монитор активен=%s",
        vd.get("installed"),
        vd.get("driver") or "-",
        vd.get("service"),
        vd.get("service_state") or "-",
        vd.get("second_monitor_active"),
    )
    if vd.get("settings_file"):
        logger.info("  VDD settings: %s", vd.get("settings_file"))
    if vd.get("control_exe"):
        logger.info("  VDD Control : %s", vd.get("control_exe"))
    sun = cfg.get("sunshine", {})
    logger.info(
        "Sunshine: installed=%s, service=%s [%s], output_name=%s",
        sun.get("installed"),
        sun.get("service"),
        sun.get("service_state") or "-",
        sun.get("output_name") or "-",
    )
    logger.info("Мониторы сейчас: %s", ", ".join(
        f"{m['device']} {m['width']}x{m['height']}+{m['x']}+{m['y']}{' primary' if m['primary'] else ''}" for m in monitors
    ) or "нет")
    titles = cfg.get("titles", {})
    logger.info("Тайтлов в config.titles: %s", len(titles))
    for tid in (MENU_TITLE_ID, MII_MAKER_TITLE_ID):
        e = titles.get(tid)
        logger.info("  %s %s -> %s", tid, e.get("name") if e else "НЕ НАЙДЕН", e.get("path") if e else "-")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Cemu -> Wii U console launcher (Sunshine / virtual display)")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH), help="путь к config.json")
    parser.add_argument("--rescan", action="store_true", help="пересканировать mlc01 и обновить titles в config.json")
    parser.add_argument("--check", action="store_true", help="только проверить окружение и выйти")
    parser.add_argument("--no-splash", action="store_true", help="отключить загрузочные экраны и звук")
    parser.add_argument("--no-sound", action="store_true", help="отключить только bootSound")
    parser.add_argument("--no-gyro", action="store_true", help="не запускать DSU-мост гироскопа")
    parser.add_argument("--title", help="запустить указанный Title ID вместо Wii U Menu (отладка)")
    parser.add_argument("--test-splash", metavar="TITLE_ID", help="показать загрузочный экран тайтла N секунд и выйти")
    parser.add_argument("--test-seconds", type=float, default=2.0, help="длительность --test-splash")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args(argv)

    init_winapi()
    logger = setup_logging(args.verbose)
    config_path = Path(args.config)
    cfg = merge_defaults(load_config(config_path))

    changed = ensure_environment(cfg, logger)
    vd = detect_virtual_display(cfg)
    sun = detect_sunshine(cfg)
    monitors = enumerate_monitors()

    cache_path = Path(cfg["paths"]["title_list_cache"]) if cfg["paths"].get("title_list_cache") else None
    mlc01 = Path(cfg["paths"]["mlc01"])
    need_scan = args.rescan or not cfg.get("titles") or MENU_TITLE_ID not in cfg.get("titles", {})
    if need_scan:
        logger.info("Сканирую тайтлы в %s ...", mlc01)
        cfg["titles"] = scan_titles(mlc01, cache_path)
        changed = True

    if changed or args.rescan:
        save_config(cfg, config_path)
        logger.info("config.json сохранён: %s", config_path)

    print_report(cfg, logger, monitors)

    if args.check or args.rescan:
        return 0

    if args.test_splash:
        title = cfg["titles"].get(args.test_splash.upper())
        if not title:
            logger.error("Title %s не найден", args.test_splash)
            return 1
        meta = Path(title["meta"]) if title.get("meta") else None
        if not meta or not meta.is_dir():
            logger.error("meta-папка не найдена для %s", args.test_splash)
            return 1
        second = next((m for m in monitors if not m["primary"]), None)
        primary = next((m for m in monitors if m["primary"]), monitors[0] if monitors else None)
        splash = SplashManager(logger)
        splash.show(
            meta,
            primary,
            second,
            True,
            True,
            str(title.get("name", "")),
            bool(cfg.get("boot_screens", {}).get("fallback", True)),
        )
        if (meta / "bootSound.btsnd").is_file() and not args.no_sound:
            BootSoundPlayer(logger).play(meta / "bootSound.btsnd")
        time.sleep(max(0.2, args.test_seconds))
        splash.close()
        logger.info("--test-splash завершён")
        return 0

    if args.no_splash:
        cfg["boot_screens"]["enabled"] = False
    if args.no_sound:
        cfg["boot_screens"]["play_sound"] = False
    if args.no_gyro:
        cfg["gyro_bridge"]["enabled"] = False

    launcher = WiiULauncher(cfg, config_path, logger, args)
    return launcher.run()


if __name__ == "__main__":
    sys.exit(main())
