"""Tab Zapper: every few minutes, a card on the right side of your screen asks
"Still using this?" about one open window or Vivaldi tab. Yes keeps it for the
rest of the day, No closes it, and the next one comes up.

Run:   pythonw tab_zapper.py          (no console)
       python  tab_zapper.py --now    (show a card right away)
       python  tab_zapper.py --list   (print what it would ask about)
       python  tab_zapper.py --quit   (stop the running copy)
       python  tab_zapper.py --remove-vivaldi-mod   (take the script back out of Vivaldi)
"""

import base64
import ctypes
import datetime as dt
import io
import json
import logging
import os
import queue
import sys
import threading
import time
import urllib.parse
import urllib.request
from ctypes import wintypes as wt
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
STATE_PATH = os.path.join(APP_DIR, "state.json")
LOG_PATH = os.path.join(APP_DIR, "tab_zapper.log")

DEFAULT_CONFIG = {
    "interval_minutes": 5,
    "first_popup_seconds": 30,
    "monitor": "secondary",            # "secondary", "primary", or a number (1, 2, ...)
    "include_windows": True,
    "include_vivaldi_tabs": True,
    "include_pinned_tabs": False,
    "vivaldi_mod": True,               # keep the workspace-aware script installed in Vivaldi
    "ignore_apps": [
        "vivaldi.exe", "claude.exe",
        "textinputhost.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe",
        "searchhost.exe", "lockapp.exe",
    ],
    "ignore_title_contains": [],
    "vivaldi_preferences": os.path.join(
        os.environ.get("LOCALAPPDATA", ""), "Vivaldi", "User Data", "Default", "Preferences"),
    "port": 47321,
}

logging.basicConfig(filename=LOG_PATH, level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("tab_zapper")


# --------------------------------------------------------------------------
# Config and "kept for today" state
# --------------------------------------------------------------------------

class Config:
    def __init__(self):
        self._mtime = None
        self.data = dict(DEFAULT_CONFIG)
        if not os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_CONFIG, f, indent=2)
        self.reload()

    def reload(self):
        try:
            m = os.path.getmtime(CONFIG_PATH)
            if m == self._mtime:
                return
            with open(CONFIG_PATH, encoding="utf-8") as f:
                user = json.load(f)
            self.data = {**DEFAULT_CONFIG, **user}
            self.data["ignore_apps"] = [a.lower() for a in self.data.get("ignore_apps", [])]
            self._mtime = m
        except Exception:
            log.exception("could not read config.json; using previous settings")

    def __getitem__(self, k):
        return self.data[k]


class KeptToday:
    """Items you answered "Yes" to. Cleared automatically when the date changes."""

    def __init__(self):
        self.date, self.keys = self._today(), set()
        try:
            with open(STATE_PATH, encoding="utf-8") as f:
                s = json.load(f)
            if s.get("date") == self.date:
                self.keys = set(s.get("kept", []))
        except Exception:
            pass

    @staticmethod
    def _today():
        return dt.date.today().isoformat()

    def _roll(self):
        if self.date != self._today():
            self.date, self.keys = self._today(), set()

    def __contains__(self, key):
        self._roll()
        return key in self.keys

    def add(self, key):
        self._roll()
        self.keys.add(key)
        try:
            with open(STATE_PATH, "w", encoding="utf-8") as f:
                json.dump({"date": self.date, "kept": sorted(self.keys)}, f, indent=1)
        except Exception:
            log.exception("could not save state.json")


# --------------------------------------------------------------------------
# Win32
# --------------------------------------------------------------------------

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32")
dwmapi = ctypes.WinDLL("dwmapi")
version_dll = ctypes.WinDLL("version")

HWND, HDC, HANDLE = wt.HWND, wt.HDC, wt.HANDLE
LONG_PTR = ctypes.c_ssize_t
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, HWND, wt.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


def _sig(fn, args, res=None):
    fn.argtypes = args
    if res is not None:
        fn.restype = res


_sig(user32.EnumWindows, [WNDENUMPROC, wt.LPARAM], wt.BOOL)
_sig(user32.IsWindowVisible, [HWND], wt.BOOL)
_sig(user32.IsWindow, [HWND], wt.BOOL)
_sig(user32.IsIconic, [HWND], wt.BOOL)
_sig(user32.IsHungAppWindow, [HWND], wt.BOOL)
_sig(user32.GetWindow, [HWND, wt.UINT], HWND)
_sig(user32.GetWindowLongPtrW, [HWND, ctypes.c_int], LONG_PTR)
_sig(user32.SetWindowLongPtrW, [HWND, ctypes.c_int, LONG_PTR], LONG_PTR)
_sig(user32.GetWindowTextLengthW, [HWND], ctypes.c_int)
_sig(user32.GetWindowTextW, [HWND, wt.LPWSTR, ctypes.c_int], ctypes.c_int)
_sig(user32.GetClassNameW, [HWND, wt.LPWSTR, ctypes.c_int], ctypes.c_int)
_sig(user32.GetWindowThreadProcessId, [HWND, ctypes.POINTER(wt.DWORD)], wt.DWORD)
_sig(user32.GetForegroundWindow, [], HWND)
_sig(user32.SetForegroundWindow, [HWND], wt.BOOL)
_sig(user32.ShowWindow, [HWND, ctypes.c_int], wt.BOOL)
_sig(user32.PostMessageW, [HWND, wt.UINT, wt.WPARAM, wt.LPARAM], wt.BOOL)
_sig(user32.SetWindowPos, [HWND, HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT], wt.BOOL)
_sig(user32.GetWindowRect, [HWND, ctypes.POINTER(wt.RECT)], wt.BOOL)
_sig(user32.PrintWindow, [HWND, HDC, wt.UINT], wt.BOOL)
_sig(user32.GetDC, [HWND], HDC)
_sig(user32.ReleaseDC, [HWND, HDC], ctypes.c_int)
_sig(user32.EnumDisplayMonitors, [HDC, ctypes.c_void_p, MONITORENUMPROC, wt.LPARAM], wt.BOOL)
_sig(user32.GetMonitorInfoW, [wt.HMONITOR, ctypes.POINTER(MONITORINFO)], wt.BOOL)
_sig(gdi32.CreateCompatibleDC, [HDC], HDC)
_sig(gdi32.CreateCompatibleBitmap, [HDC, ctypes.c_int, ctypes.c_int], wt.HBITMAP)
_sig(gdi32.SelectObject, [HDC, wt.HGDIOBJ], wt.HGDIOBJ)
_sig(gdi32.DeleteObject, [wt.HGDIOBJ], wt.BOOL)
_sig(gdi32.DeleteDC, [HDC], wt.BOOL)
_sig(gdi32.GetDIBits, [HDC, wt.HBITMAP, wt.UINT, wt.UINT, ctypes.c_void_p, ctypes.c_void_p, wt.UINT], ctypes.c_int)
_sig(dwmapi.DwmGetWindowAttribute, [HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD], ctypes.c_long)
_sig(kernel32.OpenProcess, [wt.DWORD, wt.BOOL, wt.DWORD], HANDLE)
_sig(kernel32.QueryFullProcessImageNameW, [HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)], wt.BOOL)
_sig(kernel32.CloseHandle, [HANDLE], wt.BOOL)
_sig(version_dll.GetFileVersionInfoSizeW, [wt.LPCWSTR, ctypes.POINTER(wt.DWORD)], wt.DWORD)
_sig(version_dll.GetFileVersionInfoW, [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p], wt.BOOL)
_sig(version_dll.VerQueryValueW, [ctypes.c_void_p, wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                  ctypes.POINTER(wt.UINT)], wt.BOOL)

GW_OWNER = 4
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 0x80, 0x40000, 0x08000000
WM_CLOSE = 0x0010
SW_HIDE, SW_RESTORE = 0, 9
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x10, 0x40
HWND_TOPMOST, HWND_NOTOPMOST = HWND(-1), HWND(-2)
DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14
PW_RENDERFULLCONTENT = 2
IGNORE_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                  "Windows.UI.Core.CoreWindow", "TopLevelWindowForOverflowXamlIsland",
                  "XamlExplorerHostIslandWindow"}


def _text(fn, hwnd, n=512):
    buf = ctypes.create_unicode_buffer(n)
    fn(hwnd, buf, n)
    return buf.value


def window_title(hwnd):
    n = user32.GetWindowTextLengthW(hwnd)
    return _text(user32.GetWindowTextW, hwnd, n + 1) if n > 0 else ""


def is_cloaked(hwnd):
    v = ctypes.c_int(0)
    dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(v), ctypes.sizeof(v))
    return v.value != 0


def process_path(pid):
    h = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(1024)
        return buf.value if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else ""
    finally:
        kernel32.CloseHandle(h)


_desc_cache = {}


def app_name(path):
    """'C:\\...\\WINWORD.EXE' -> 'Microsoft Word' (from the exe's version info)."""
    if not path:
        return "Unknown app"
    if path in _desc_cache:
        return _desc_cache[path]
    name = os.path.splitext(os.path.basename(path))[0]
    try:
        size = version_dll.GetFileVersionInfoSizeW(path, None)
        if size:
            buf = ctypes.create_string_buffer(size)
            if version_dll.GetFileVersionInfoW(path, 0, size, buf):
                p, ln = ctypes.c_void_p(), wt.UINT()
                langs = []
                if version_dll.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(p), ctypes.byref(ln)) \
                        and ln.value >= 4:
                    arr = ctypes.cast(p, ctypes.POINTER(ctypes.c_ushort))
                    langs.append((arr[0], arr[1]))
                langs += [(0x0409, 0x04B0), (0x0409, 0x04E4)]
                for lang, cp in langs:
                    key = f"\\StringFileInfo\\{lang:04x}{cp:04x}\\FileDescription"
                    if version_dll.VerQueryValueW(buf, key, ctypes.byref(p), ctypes.byref(ln)) and ln.value > 1:
                        desc = ctypes.wstring_at(p, ln.value).rstrip("\x00").strip()
                        if desc:
                            name = desc
                            break
    except Exception:
        pass
    _desc_cache[path] = name
    return name


def list_windows(cfg, own_pid):
    out = []
    ignore_apps = set(cfg["ignore_apps"])
    ignore_titles = [t.lower() for t in cfg["ignore_title_contains"]]

    def cb(hwnd, _):
        try:
            if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, GW_OWNER):
                return True
            ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
            if ex & WS_EX_TOOLWINDOW and not ex & WS_EX_APPWINDOW:
                return True
            if is_cloaked(hwnd):  # hidden UWP shells, windows on other virtual desktops
                return True
            title = window_title(hwnd).strip()
            if not title or any(t in title.lower() for t in ignore_titles):
                return True
            cls = _text(user32.GetClassNameW, hwnd, 256)
            if cls in IGNORE_CLASSES:
                return True
            r = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            if not user32.IsIconic(hwnd) and (r.right - r.left < 80 or r.bottom - r.top < 60):
                return True
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == own_pid:
                return True
            path = process_path(pid.value)
            exe = os.path.basename(path).lower() if path else ""
            if exe in ignore_apps:
                return True
            out.append({"hwnd": hwnd, "title": title, "exe": exe, "path": path, "pid": pid.value})
        except Exception:
            log.exception("window enum")
        return True

    user32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def capture_window(hwnd, max_w, max_h):
    """Grab a picture of a window (even if covered). Returns a PIL image or None."""
    from PIL import Image
    if user32.IsIconic(hwnd) or user32.IsHungAppWindow(hwnd):
        return None
    wr = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(wr))
    w, h = wr.right - wr.left, wr.bottom - wr.top
    if w <= 0 or h <= 0 or w * h > 40_000_000:
        return None
    screen = user32.GetDC(None)
    mem = gdi32.CreateCompatibleDC(screen)
    bmp = gdi32.CreateCompatibleBitmap(screen, w, h)
    old = gdi32.SelectObject(mem, bmp)
    try:
        ok = user32.PrintWindow(hwnd, mem, PW_RENDERFULLCONTENT)
        gdi32.SelectObject(mem, old)
        if not ok:
            return None
        bmi = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=w, biHeight=-h,
                               biPlanes=1, biBitCount=32, biCompression=0)
        buf = ctypes.create_string_buffer(w * h * 4)
        if not gdi32.GetDIBits(mem, bmp, 0, h, buf, ctypes.byref(bmi), 0):
            return None
    finally:
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(None, screen)
    img = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    fb = wt.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(fb), ctypes.sizeof(fb)) == 0:
        box = (max(0, fb.left - wr.left), max(0, fb.top - wr.top),
               min(w, fb.right - wr.left), min(h, fb.bottom - wr.top))
        if box[2] > box[0] and box[3] > box[1]:
            img = img.crop(box)
    if img.convert("L").getbbox() is None:  # all black: app doesn't support capture
        return None
    img.thumbnail((max_w, max_h))
    return img


def close_window(hwnd):
    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)


def focus_window(hwnd):
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)


def monitors():
    found = []

    def cb(hmon, _hdc, _rect, _lp):
        mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        user32.GetMonitorInfoW(hmon, ctypes.byref(mi))
        w = mi.rcWork
        found.append({"primary": bool(mi.dwFlags & 1),
                      "work": (w.left, w.top, w.right, w.bottom)})
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    return found


def pick_monitor(choice):
    mons = monitors() or [{"primary": True, "work": (0, 0, 1920, 1040)}]
    primary = next((m for m in mons if m["primary"]), mons[0])
    if isinstance(choice, int) and 1 <= choice <= len(mons):
        return sorted(mons, key=lambda m: m["work"][0])[choice - 1]
    if choice == "primary":
        return primary
    others = [m for m in mons if not m["primary"]]
    return others[0] if others else primary


# --------------------------------------------------------------------------
# Vivaldi bridge (fed by the extension over http://127.0.0.1)
# --------------------------------------------------------------------------

class Bridge:
    def __init__(self):
        self.lock = threading.Lock()
        self.tabs, self.windows = [], []
        self.last_sync = 0.0
        self.last_ui_sync = 0.0
        self.close_ids, self.focus_ids = [], []
        self.has_ext_data = None
        self.now_requested = False
        self.quit_requested = False

    def fresh(self):
        return time.time() - self.last_sync < 15

    def update(self, payload):
        with self.lock:
            # The Vivaldi UI mod sees workspaces; the plain extension doesn't. While the
            # mod is reporting, ignore the extension's tab list (but still hand it commands).
            if payload.get("source") == "vivaldi-ui":
                if not self.last_ui_sync:
                    log.info("Vivaldi UI mod connected")
                self.last_ui_sync = time.time()
            elif time.time() - self.last_ui_sync < 15:
                cmd = {"close": self.close_ids, "focus": self.focus_ids}
                self.close_ids, self.focus_ids = [], []
                return cmd
            closing = set(self.close_ids)
            self.tabs = [t for t in payload.get("tabs", []) if t.get("id") not in closing]
            self.windows = payload.get("windows", [])
            had = self.has_ext_data
            self.has_ext_data = any(t.get("ext") for t in self.tabs)
            if had is None:
                log.info("Vivaldi connected: %d tabs, workspace data %s",
                         len(self.tabs), "found" if self.has_ext_data else "NOT found")
            self.last_sync = time.time()
            cmd = {"close": self.close_ids, "focus": self.focus_ids}
            self.close_ids, self.focus_ids = [], []
            return cmd

    def close_tab(self, tab_id):
        with self.lock:
            self.close_ids.append(tab_id)
            self.tabs = [t for t in self.tabs if t["id"] != tab_id]

    def focus_tab(self, tab_id):
        with self.lock:
            self.focus_ids.append(tab_id)

    def has_tab(self, tab_id):
        with self.lock:
            return any(t["id"] == tab_id for t in self.tabs)


MOD_FILE = "tab-zapper-mod.js"
MOD_TAG = f'<script src="{MOD_FILE}"></script>'
MOD_SOURCE = os.path.join(APP_DIR, "vivaldi-mod", MOD_FILE)


def vivaldi_ui_dirs():
    """Every installed Vivaldi version's UI folder (an update leaves a new one)."""
    app = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Vivaldi", "Application")
    out = []
    try:
        for name in os.listdir(app):
            d = os.path.join(app, name, "resources", "vivaldi")
            if os.path.isfile(os.path.join(d, "window.html")):
                out.append(d)
    except OSError:
        pass
    return out


def ensure_vivaldi_mod():
    """Add the Tab Zapper script to Vivaldi's window.html (again after updates).
    Returns True if anything changed, meaning Vivaldi needs a restart to load it."""
    changed = False
    try:
        with open(MOD_SOURCE, encoding="utf-8") as f:
            src = f.read()
    except OSError:
        log.error("mod source missing: %s", MOD_SOURCE)
        return False
    for d in vivaldi_ui_dirs():
        try:
            target = os.path.join(d, MOD_FILE)
            cur = open(target, encoding="utf-8").read() if os.path.exists(target) else None
            if cur != src:
                with open(target, "w", encoding="utf-8", newline="\n") as f:
                    f.write(src)
                changed = True
            html_path = os.path.join(d, "window.html")
            html = open(html_path, encoding="utf-8").read()
            if MOD_TAG not in html:
                backup = html_path + ".before-tab-zapper"
                if not os.path.exists(backup):
                    with open(backup, "w", encoding="utf-8", newline="") as f:
                        f.write(html)
                html = html.replace("</body>", f"  {MOD_TAG}\n</body>", 1) if "</body>" in html \
                    else html + "\n" + MOD_TAG + "\n"
                with open(html_path, "w", encoding="utf-8", newline="") as f:
                    f.write(html)
                changed = True
            if changed:
                log.info("installed Vivaldi mod in %s", d)
        except Exception:
            log.exception("could not install Vivaldi mod in %s", d)
    return changed


def remove_vivaldi_mod():
    for d in vivaldi_ui_dirs():
        html_path = os.path.join(d, "window.html")
        try:
            html = open(html_path, encoding="utf-8").read()
            if MOD_TAG in html:
                html = html.replace(f"  {MOD_TAG}\n", "").replace(MOD_TAG, "")
                with open(html_path, "w", encoding="utf-8", newline="") as f:
                    f.write(html)
            target = os.path.join(d, MOD_FILE)
            if os.path.exists(target):
                os.remove(target)
            print("Removed from", d)
        except Exception as e:
            print("Could not clean", d, e)


def parse_ext(raw):
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw) if raw else {}
    except Exception:
        return {}


def ws_id(ext):
    v = ext.get("workspaceId")
    try:
        return int(round(float(v))) if v not in (None, "") else None
    except Exception:
        return None


class WorkspaceNames:
    def __init__(self):
        self._mtime, self.names = None, {}

    def get(self, path):
        try:
            m = os.path.getmtime(path)
            if m != self._mtime:
                with open(path, encoding="utf-8") as f:
                    prefs = json.load(f)
                lst = prefs.get("vivaldi", {}).get("workspaces", {}).get("list", [])
                self.names = {int(round(float(w["id"]))): (w.get("emoji", "") + " " + w.get("name", "")).strip()
                              for w in lst if "id" in w}
                self._mtime = m
        except Exception:
            pass
        return self.names


# --------------------------------------------------------------------------
# Deciding what to ask about
# --------------------------------------------------------------------------

class Collector:
    def __init__(self, cfg, bridge):
        self.cfg, self.bridge = cfg, bridge
        self.ws_names = WorkspaceNames()
        self.focus_seen = {}            # hwnd -> last time it was the foreground window
        self.started = time.time()
        self.own_pid = os.getpid()

    def tab_items(self):
        if not (self.cfg["include_vivaldi_tabs"] and self.bridge.fresh()):
            return []
        with self.bridge.lock:
            tabs = list(self.bridge.tabs)
            normal_windows = {w["id"] for w in self.bridge.windows if w.get("type") == "normal"}
            use_ws = self.bridge.has_ext_data
        if not use_ws:
            return []  # without workspace info we'd ask about every tab in every workspace
        names = self.ws_names.get(self.cfg["vivaldi_preferences"])
        for t in tabs:
            t["_ext"] = parse_ext(t.get("ext"))
        # The workspace each window is showing = the workspace of its active tab.
        showing = {t["windowId"]: ws_id(t["_ext"]) for t in tabs if t.get("active")}
        items = []
        for t in tabs:
            ext = t["_ext"]
            if t["windowId"] not in normal_windows or t.get("active"):
                continue
            if t.get("pinned") and not self.cfg["include_pinned_tabs"]:
                continue
            if ext.get("group") or t.get("groupId", -1) != -1:      # in a tab stack
                continue
            if ext.get("panelId"):                                   # web panel
                continue
            ws = ws_id(ext)
            if t["windowId"] not in showing or ws != showing[t["windowId"]]:
                continue
            url = t.get("url", "")
            la = (t.get("lastAccessed") or 0) / 1000.0
            items.append({
                "kind": "tab", "key": "tab:" + url, "id": t["id"],
                "title": t.get("title") or url, "url": url, "favicon": t.get("favIconUrl", ""),
                "where": names.get(ws, "No workspace") if ws is not None else "No workspace",
                "last_used": la or None,
            })
        return items

    def window_items(self):
        if not self.cfg["include_windows"]:
            return []
        fg = user32.GetForegroundWindow()
        items = []
        for w in list_windows(self.cfg, self.own_pid):
            if w["hwnd"] == fg:
                continue  # you're looking at it right now
            items.append({
                "kind": "window", "key": f"win:{w['exe']}:{w['hwnd']}", "hwnd": w["hwnd"],
                "title": w["title"], "exe": w["exe"],
                "app": w["title"] if w["exe"] == "applicationframehost.exe" else app_name(w["path"]),
                "last_used": self.focus_seen.get(w["hwnd"]),
            })
        return items

    def candidates(self, skip_keys):
        items = [i for i in self.tab_items() + self.window_items() if i["key"] not in skip_keys]
        # Least recently used first. Windows we haven't seen focused count as "since start".
        items.sort(key=lambda i: i["last_used"] or self.started - 1)
        return items

    def still_exists(self, item):
        if item["kind"] == "window":
            return bool(user32.IsWindow(item["hwnd"])) and user32.IsWindowVisible(item["hwnd"])
        return not self.bridge.fresh() or self.bridge.has_tab(item["id"])


# --------------------------------------------------------------------------
# Local server
# --------------------------------------------------------------------------

def make_handler(bridge, collector_ref):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj, code=200):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/ping":
                return self._send({"app": "tab-zapper"})
            if self.path == "/debug":
                c = collector_ref[0]
                items = c.candidates(set()) if c else []
                for i in items:
                    i.pop("hwnd", None)
                return self._send({"vivaldi_connected": bridge.fresh(),
                                   "workspace_data": bridge.has_ext_data, "items": items})
            self._send({"error": "not found"}, 404)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            if self.path == "/sync":
                try:
                    return self._send(bridge.update(json.loads(raw or b"{}")))
                except Exception:
                    log.exception("bad /sync")
                    return self._send({"close": [], "focus": []})
            if self.path == "/now":
                bridge.now_requested = True
                return self._send({"ok": True})
            if self.path == "/quit":
                bridge.quit_requested = True
                return self._send({"ok": True})
            self._send({"error": "not found"}, 404)

    return H


class ExclusiveServer(ThreadingHTTPServer):
    """Python's default sets SO_REUSEADDR, which on Windows lets a second copy
    bind the same port. Claim it exclusively so only one Tab Zapper runs."""
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        import socket
        self.socket.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", -5), 1)
        super().server_bind()


def call_running(port, path, method="POST"):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                 data=b"" if method == "POST" else None)
    with urllib.request.urlopen(req, timeout=3) as r:
        return json.loads(r.read() or b"{}")


# --------------------------------------------------------------------------
# The card
# --------------------------------------------------------------------------

BG = "#1b1c21"
SURFACE = "#24262d"
TEXT = "#f1f1f4"
MUTED = "#9a9ca8"
FAINT = "#6c6f7b"
ACCENT = "#f5a524"
EDGE = "#3a3c45"
RED, RED_HOVER = "#d93f45", "#ec4d53"
BTN, BTN_HOVER = "#30323a", "#3c3f49"


def ago(ts):
    if not ts:
        return ""
    s = max(0, time.time() - ts)
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        h = s / 3600
        return f"{h:.0f} hr ago" if h >= 2 else "1 hr ago"
    d = int(s // 86400)
    return f"{d} day{'s' if d != 1 else ''} ago"


class Card:
    def __init__(self, cfg, bridge, collector, kept, show_now):
        import tkinter as tk
        from PIL import ImageTk  # noqa: F401  (fail early if Pillow missing)
        self.tk = tk
        self.cfg, self.bridge, self.c, self.kept = cfg, bridge, collector, kept

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.overrideredirect(True)
        self.root.configure(bg=EDGE)
        self.root.report_callback_exception = lambda *a: log.error("UI error", exc_info=a)
        self.S = self.root.winfo_fpixels("1i") / 96.0
        self.W = self.px(384)
        self.root.attributes("-alpha", 0.0)
        self.root.geometry("10x10+-32000+-32000")
        self.root.deiconify()
        self.root.update_idletasks()
        self.hwnd = int(self.root.wm_frame(), 16)
        ex = user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
        # NOACTIVATE: clicking the card never steals keyboard focus from what you're typing in.
        user32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        user32.ShowWindow(self.hwnd, SW_HIDE)

        self.stripe = tk.Frame(self.root, bg=ACCENT, width=self.px(4))
        self.stripe.pack(side="left", fill="y")
        self.body = tk.Frame(self.root, bg=BG)
        self.body.pack(side="left", fill="both", expand=True, padx=(0, 1), pady=1)

        self.visible = False
        self.forced = False
        self.current = None
        self.skipped = set()
        self.recently_closed = {}       # key -> time; so a "save changes?" prompt doesn't re-ask instantly
        self.paused_until = 0.0
        self.mod_checked = 0.0
        self.show_more = False
        self.hide_job = None
        self.images = {}
        self.ui_queue = queue.Queue()
        self.favicons = {}

        first = 1 if show_now else max(1, cfg["first_popup_seconds"])
        self.next_pop = time.time() + first
        self.root.after(1000, self.tick)
        self.root.after(100, self.drain_ui_queue)

    def px(self, v):
        return int(round(v * self.S))

    # ---------------- scheduling ----------------

    def tick(self):
        try:
            now = time.time()
            fg = user32.GetForegroundWindow()
            if fg and fg != self.hwnd:
                self.c.focus_seen[fg] = now
            if self.bridge.quit_requested:
                self.root.destroy()
                return
            self.cfg.reload()
            if self.cfg["vivaldi_mod"] and now - self.mod_checked > 3600:
                self.mod_checked = now
                ensure_vivaldi_mod()  # puts it back after a Vivaldi update
            if self.bridge.now_requested:
                self.bridge.now_requested = False
                self.paused_until = 0
                self.pop()
            elif now >= self.next_pop:
                if now >= self.paused_until:
                    self.pop()
                self.next_pop = now + self.cfg["interval_minutes"] * 60
            elif self.visible and self.current and not self.c.still_exists(self.current):
                self.show_next()  # you closed it yourself
        except Exception:
            log.exception("tick")
        self.root.after(1000, self.tick)

    def candidates(self):
        now = time.time()
        self.recently_closed = {k: t for k, t in self.recently_closed.items() if now - t < 90}
        skip = set(self.skipped) | set(self.recently_closed)
        return [i for i in self.c.candidates(skip) if i["key"] not in self.kept]

    def pop(self):
        """The timed, forceful one: on top of everything until you answer."""
        self.skipped.clear()
        items = self.candidates()
        if not items:
            if self.visible and not self.current:
                self.hide()
            return
        keys = [i["key"] for i in items]
        if not (self.visible and self.current and self.current["key"] in keys):
            self.current = items[0]
        self.render(self.current, len(items))
        self.show(forced=True)

    def show_next(self):
        items = self.candidates()
        if not items:
            self.current = None
            self.render_done()
            return
        self.current = items[0]
        self.render(self.current, len(items))
        self.show(forced=self.forced)

    # ---------------- actions ----------------

    def decide(self, keep):
        item = self.current
        if not item:
            return
        if keep:
            self.kept.add(item["key"])
            log.info("kept: %s", item["title"])
        else:
            self.recently_closed[item["key"]] = time.time()
            if item["kind"] == "tab":
                self.bridge.close_tab(item["id"])
            else:
                close_window(item["hwnd"])
            log.info("closed: %s", item["title"])
        self.forced = False
        self.show_next()

    def skip(self):
        if self.current:
            self.skipped.add(self.current["key"])
        self.forced = False
        self.show_next()

    def show_me(self):
        item = self.current
        if not item:
            return
        if item["kind"] == "tab":
            self.bridge.focus_tab(item["id"])
        else:
            focus_window(item["hwnd"])

    def pause(self, minutes=60):
        self.paused_until = time.time() + minutes * 60
        self.next_pop = self.paused_until
        self.hide()

    def open_settings(self):
        try:
            os.startfile(CONFIG_PATH)
        except Exception:
            log.exception("open settings")

    def quit(self):
        self.root.destroy()

    def toggle_more(self):
        self.show_more = not self.show_more
        if self.current:
            self.render(self.current, self._count)
            self.place()

    # ---------------- window ----------------

    def place(self):
        self.root.update_idletasks()
        h = self.root.winfo_reqheight()
        l, t, r, b = pick_monitor(self.cfg["monitor"])["work"]
        x = r - self.W - self.px(18)
        y = t + max(self.px(18), int((b - t - h) * 0.42))
        self.root.geometry(f"{self.W}x{h}+{x}+{y}")
        self.root.update_idletasks()
        r = wt.RECT()
        user32.GetWindowRect(self.hwnd, ctypes.byref(r))
        log.debug("place %sx%s+%s+%s -> tk %s, win32 %s iconic=%s", self.W, h, x, y, self.root.winfo_geometry(),
                  (r.left, r.top, r.right, r.bottom), user32.IsIconic(self.hwnd))
        return x, y, h

    def show(self, forced):
        if self.hide_job:
            self.root.after_cancel(self.hide_job)
            self.hide_job = None
        self.forced = forced
        self.stripe.configure(bg=ACCENT if forced else EDGE)
        self.place()
        z = HWND_TOPMOST if forced else HWND_NOTOPMOST
        ok = user32.SetWindowPos(self.hwnd, z, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
        log.debug("show forced=%s ok=%s err=%s ex=%s", forced, ok, ctypes.get_last_error(),
                  hex(user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)))
        if not self.visible:
            self.visible = True
            self.fade(0)
        else:
            self.root.attributes("-alpha", 0.98)

    def fade(self, step):
        if not self.visible:
            return
        a = min(0.98, 0.15 + step * 0.12)
        self.root.attributes("-alpha", a)
        if a < 0.98:
            self.root.after(16, self.fade, step + 1)

    def hide(self):
        self.visible = False
        self.current = None
        self.forced = False
        self.show_more = False
        self.root.attributes("-alpha", 0.0)
        user32.ShowWindow(self.hwnd, SW_HIDE)

    # ---------------- drawing ----------------

    def fonts(self):
        return {
            "eyebrow": ("Segoe UI Semibold", 8),
            "small": ("Segoe UI", 9),
            "src": ("Segoe UI", 9),
            "title": ("Segoe UI Semibold", 12),
            "btn": ("Segoe UI Semibold", 10),
            "link": ("Segoe UI", 9),
        }

    def button(self, parent, text, cmd, bg, hover, fg=TEXT, font=None, padx=12, pady=8):
        tk = self.tk
        b = tk.Label(parent, text=text, bg=bg, fg=fg, font=font or self.fonts()["btn"],
                     padx=self.px(padx), pady=self.px(pady), cursor="hand2")
        b.bind("<Enter>", lambda e: b.configure(bg=hover))
        b.bind("<Leave>", lambda e: b.configure(bg=bg))
        b.bind("<ButtonRelease-1>", lambda e: cmd())
        return b

    def link(self, parent, text, cmd, fg=MUTED):
        tk = self.tk
        b = tk.Label(parent, text=text, bg=BG, fg=fg, font=self.fonts()["link"], cursor="hand2")
        b.bind("<Enter>", lambda e: b.configure(fg=TEXT))
        b.bind("<Leave>", lambda e: b.configure(fg=fg))
        b.bind("<ButtonRelease-1>", lambda e: cmd())
        return b

    def clear(self):
        for w in self.body.winfo_children():
            w.destroy()

    def render(self, item, count):
        tk, F, P = self.tk, self.fonts(), self.px
        self._count = count
        self.clear()
        pad = P(16)
        inner = self.W - pad * 2 - P(5)

        head = tk.Frame(self.body, bg=BG)
        head.pack(fill="x", padx=pad, pady=(pad, 0))
        tk.Label(head, text="STILL USING THIS?", font=F["eyebrow"], fg=ACCENT, bg=BG).pack(side="left")
        tk.Label(head, text=f"{count} to review", font=F["small"], fg=FAINT, bg=BG).pack(side="right")

        if item["kind"] == "tab":
            src = f"Vivaldi tab  ·  {item['where']}"
        else:
            src = f"Window  ·  {item['app']}"
        tk.Label(self.body, text=src, font=F["src"], fg=MUTED, bg=BG, anchor="w",
                 wraplength=inner, justify="left").pack(fill="x", padx=pad, pady=(P(4), P(10)))

        # Preview
        if item["kind"] == "window":
            box_w, box_h = inner, int(inner * 9 / 16)
            box = tk.Frame(self.body, bg=SURFACE, width=box_w, height=box_h)
            box.pack(padx=pad)
            box.pack_propagate(False)
            lbl = tk.Label(box, bg=SURFACE, fg=FAINT, font=F["small"], text="Getting a preview…")
            lbl.pack(expand=True)
            self.load_thumbnail(item, lbl, box_w, box_h)
        else:
            row = tk.Frame(self.body, bg=SURFACE)
            row.pack(fill="x", padx=pad)
            ico = tk.Label(row, bg=SURFACE)
            ico.pack(side="left", padx=P(12), pady=P(12))
            host = urllib.parse.urlparse(item["url"]).netloc or item["url"][:40]
            tk.Label(row, text=host, font=F["small"], fg=MUTED, bg=SURFACE, anchor="w").pack(
                side="left", fill="x", expand=True)
            self.load_favicon(item, ico)

        title = item["title"]
        if len(title) > 150:
            title = title[:147] + "…"
        tk.Label(self.body, text=title, font=F["title"], fg=TEXT, bg=BG, anchor="w", justify="left",
                 wraplength=inner).pack(fill="x", padx=pad, pady=(P(12), 0))
        used = ago(item.get("last_used"))
        if item["kind"] == "window" and not item.get("last_used"):
            used = "not opened since Tab Zapper started"
        elif used:
            used = "Last used " + used
        if used:
            tk.Label(self.body, text=used, font=F["small"], fg=FAINT, bg=BG, anchor="w").pack(
                fill="x", padx=pad, pady=(P(2), 0))

        btns = tk.Frame(self.body, bg=BG)
        btns.pack(fill="x", padx=pad, pady=(P(14), 0))
        btns.columnconfigure(0, weight=1, uniform="b")
        btns.columnconfigure(1, weight=1, uniform="b")
        self.button(btns, "Yes, keep it", lambda: self.decide(True), BTN, BTN_HOVER).grid(
            row=0, column=0, sticky="ew", padx=(0, P(4)))
        self.button(btns, "No, close it", lambda: self.decide(False), RED, RED_HOVER).grid(
            row=0, column=1, sticky="ew", padx=(P(4), 0))

        foot = tk.Frame(self.body, bg=BG)
        foot.pack(fill="x", padx=pad, pady=(P(10), P(4) if self.show_more else pad))
        self.link(foot, "Show me", self.show_me).pack(side="left")
        tk.Label(foot, text="  ·  ", fg=FAINT, bg=BG, font=F["link"]).pack(side="left")
        self.link(foot, "Skip", self.skip).pack(side="left")
        self.link(foot, "•••", self.toggle_more).pack(side="right")
        tk.Label(foot, text="  ", bg=BG).pack(side="right")
        self.link(foot, "Hide", self.hide).pack(side="right")

        if self.show_more:
            more = tk.Frame(self.body, bg=BG)
            more.pack(fill="x", padx=pad, pady=(0, pad))
            self.link(more, "Pause 1 hour", self.pause).pack(side="left")
            tk.Label(more, text="  ·  ", fg=FAINT, bg=BG, font=F["link"]).pack(side="left")
            self.link(more, "Settings", self.open_settings).pack(side="left")
            tk.Label(more, text="  ·  ", fg=FAINT, bg=BG, font=F["link"]).pack(side="left")
            self.link(more, "Quit Tab Zapper", self.quit).pack(side="left")
            note = self.vivaldi_note()
            if note:
                tk.Label(self.body, text=note, font=F["small"], fg=FAINT, bg=BG, anchor="w",
                         wraplength=inner, justify="left").pack(fill="x", padx=pad, pady=(0, pad))

    def vivaldi_note(self):
        if not self.cfg["include_vivaldi_tabs"]:
            return ""
        if not self.bridge.fresh() or not self.bridge.has_ext_data:
            return "Vivaldi tabs: waiting for Vivaldi. Restart Vivaldi once to load the Tab Zapper mod."
        return "Vivaldi tabs: connected."

    def render_done(self):
        tk, F, P = self.tk, self.fonts(), self.px
        self.clear()
        pad = P(16)
        tk.Label(self.body, text="All caught up", font=F["title"], fg=TEXT, bg=BG, anchor="w").pack(
            fill="x", padx=pad, pady=(pad, 0))
        mins = self.cfg["interval_minutes"]
        tk.Label(self.body, text=f"Nothing else to ask about. Next check in {mins} min.",
                 font=F["small"], fg=MUTED, bg=BG, anchor="w").pack(fill="x", padx=pad, pady=(P(2), pad))
        self.stripe.configure(bg=EDGE)
        self.place()
        self.hide_job = self.root.after(2500, self.hide)

    # ---------------- images (loaded off the UI thread) ----------------

    def drain_ui_queue(self):
        try:
            while True:
                fn = self.ui_queue.get_nowait()
                try:
                    fn()
                except Exception:
                    log.exception("ui update")
        except queue.Empty:
            pass
        self.root.after(100, self.drain_ui_queue)

    def _set_image(self, label, key, pil):
        from PIL import ImageTk
        if not label.winfo_exists():
            return
        photo = ImageTk.PhotoImage(pil)
        self.images[key] = photo   # keep a reference or Tk drops it
        if len(self.images) > 40:
            self.images.pop(next(iter(self.images)))
        label.configure(image=photo, text="")

    def load_thumbnail(self, item, label, w, h):
        def work():
            try:
                img = capture_window(item["hwnd"], w, h)
            except Exception:
                log.exception("capture")
                img = None
            if img is None:
                msg = "Minimized — no preview" if user32.IsIconic(item["hwnd"]) else "No preview for this window"
                self.ui_queue.put(lambda: label.winfo_exists() and label.configure(text=msg))
            else:
                self.ui_queue.put(lambda: self._set_image(label, "thumb", img))
        threading.Thread(target=work, daemon=True).start()

    def load_favicon(self, item, label):
        from PIL import Image, ImageDraw
        size = self.px(28)
        url = item.get("favicon") or ""

        def letter():
            host = urllib.parse.urlparse(item["url"]).netloc.replace("www.", "") or "?"
            img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 4, fill=(70, 73, 85, 255))
            try:
                from PIL import ImageFont
                font = ImageFont.truetype("segoeuib.ttf", int(size * 0.55))
            except Exception:
                font = None
            d.text((size / 2, size / 2), host[0].upper(), fill=(240, 240, 244, 255), anchor="mm", font=font)
            return img

        if url in self.favicons:
            self._set_image(label, "fav", self.favicons[url])
            return
        self._set_image(label, "fav", letter())
        if not url.startswith(("http://", "https://", "data:image")):
            return

        def work():
            try:
                if url.startswith("data:"):
                    data = base64.b64decode(url.split(",", 1)[1])
                else:
                    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req, timeout=3) as r:
                        data = r.read(512_000)
                img = Image.open(io.BytesIO(data)).convert("RGBA")
                img.thumbnail((size, size), Image.LANCZOS)
                self.favicons[url] = img
                self.ui_queue.put(lambda: self._set_image(label, "fav", img))
            except Exception:
                pass  # keep the letter icon
        threading.Thread(target=work, daemon=True).start()

    def run(self):
        self.root.mainloop()


# --------------------------------------------------------------------------

def main():
    args = set(sys.argv[1:])
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    cfg = Config()
    port = cfg["port"]

    if "--remove-vivaldi-mod" in args:
        remove_vivaldi_mod()
        print('Also set "vivaldi_mod": false in config.json, or Tab Zapper will add it back.')
        return

    if "--quit" in args or "--now" in args or "--list" in args:
        try:
            if "--quit" in args:
                call_running(port, "/quit")
                print("Tab Zapper stopped.")
                return
            if "--list" in args:
                d = call_running(port, "/debug", "GET")
                print(f"Vivaldi connected: {d['vivaldi_connected']}  workspace data: {d['workspace_data']}")
                for i in d["items"]:
                    where = i.get("where") or i.get("app")
                    print(f"  [{i['kind']:6}] {ago(i.get('last_used')):>12}  {where[:22]:22}  {i['title'][:70]}")
                return
            call_running(port, "/now")
            print("Asked the running Tab Zapper to show a card now.")
            return
        except OSError:
            if "--quit" in args:
                print("Tab Zapper isn't running.")
                return
            if "--list" in args:
                c = Collector(cfg, Bridge())
                print("(Tab Zapper isn't running, so Vivaldi tabs aren't listed.)")
                for i in c.candidates(set()):
                    print(f"  [window] {i['app'][:22]:22}  {i['title'][:70]}")
                return
            # --now with nothing running: start it and show a card right away.

    bridge = Bridge()
    collector_ref = [None]
    try:
        server = ExclusiveServer(("127.0.0.1", port), make_handler(bridge, collector_ref))
    except OSError:
        log.info("port %s busy; another copy is probably running", port)
        print("Tab Zapper is already running (or port is in use).")
        return
    threading.Thread(target=server.serve_forever, daemon=True).start()

    collector = Collector(cfg, bridge)
    collector_ref[0] = collector
    log.info("started (pid %s)", os.getpid())
    try:
        Card(cfg, bridge, collector, KeptToday(), show_now="--now" in args).run()
    finally:
        server.shutdown()
        log.info("stopped")


if __name__ == "__main__":
    main()
