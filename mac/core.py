"""Tab Zapper's logic, with nothing Mac-specific in it: settings, the "keep until
midnight" list, the local server Vivaldi reports to, and when to show which card."""

import datetime as dt
import json
import logging
import os
import socketserver
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

log = logging.getLogger("tab_zapper")

DEFAULT_CONFIG = {
    "interval_minutes": 5,
    "first_popup_seconds": 30,
    "monitor": "secondary",        # "secondary", "primary", or a number (1, 2, ...)
    "include_pinned_tabs": False,
    "port": 47321,
}


# --------------------------------------------------------------------------
# Settings and "kept for today"
# --------------------------------------------------------------------------

class Config:
    def __init__(self, path):
        self.path, self._mtime = path, None
        self.data = dict(DEFAULT_CONFIG)
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as f:
                json.dump(DEFAULT_CONFIG, f, indent=2)
        self.reload()

    def reload(self):
        try:
            m = os.path.getmtime(self.path)
            if m == self._mtime:
                return
            self._mtime = m        # a broken file is reported once, not every second
            with open(self.path, encoding="utf-8") as f:
                self.data = {**DEFAULT_CONFIG, **json.load(f)}
        except Exception:
            log.exception("could not read config.json; using previous settings")

    def __getitem__(self, k):
        return self.data[k]


class KeptToday:
    """Tabs you answered "Yes" to. Cleared automatically when the date changes."""

    def __init__(self, path):
        self.path = path
        self.date, self.keys = self._today(), set()
        try:
            with open(path, encoding="utf-8") as f:
                s = json.load(f)
            if s.get("date") == self.date:
                self.keys = set(s.get("kept", []))
        except FileNotFoundError:
            pass
        except Exception:
            log.exception("could not read state.json")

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
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump({"date": self.date, "kept": sorted(self.keys)}, f, indent=1)
        except Exception:
            log.exception("could not save state.json")


# --------------------------------------------------------------------------
# Vivaldi bridge (fed by vivaldi-mod/tab-zapper-mod.js over 127.0.0.1)
# --------------------------------------------------------------------------

class Bridge:
    def __init__(self):
        self.lock = threading.Lock()
        self.tabs, self.windows = [], []
        self.last_sync = 0.0
        self.close_ids, self.focus_ids = [], []
        self.now_requested = False
        self.quit_requested = False

    def connected(self):
        return time.time() - self.last_sync < 15

    def update(self, payload):
        # Only the script inside Vivaldi can see workspaces. Without them we'd ask
        # about every tab in every workspace, so reports from anything else are ignored.
        if payload.get("source") != "vivaldi-ui":
            return {"close": [], "focus": []}
        with self.lock:
            if not self.last_sync:
                log.info("Vivaldi connected: %d tabs", len(payload.get("tabs", [])))
            closing = set(self.close_ids)
            self.tabs = [t for t in payload.get("tabs", []) if t.get("id") not in closing]
            self.windows = payload.get("windows", [])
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

    def snapshot(self):
        with self.lock:
            return list(self.tabs), list(self.windows)


def parse_ext(raw):
    """Vivaldi's extra tab info (workspace, stack, ...) arrives as a JSON string."""
    if isinstance(raw, dict):
        return raw
    try:
        v = json.loads(raw) if raw else {}
        return v if isinstance(v, dict) else {}
    except Exception:
        return {}


def ws_id(ext):
    v = ext.get("workspaceId")
    try:
        return int(round(float(v))) if v not in (None, "") else None
    except Exception:
        return None


class WorkspaceNames:
    def __init__(self, prefs_path):
        self.path, self._mtime, self.names = prefs_path, None, {}

    def get(self):
        try:
            m = os.path.getmtime(self.path)
            if m != self._mtime:
                with open(self.path, encoding="utf-8") as f:
                    lst = json.load(f).get("vivaldi", {}).get("workspaces", {}).get("list", [])
                self.names = {int(round(float(w["id"]))): f"{w.get('emoji', '')} {w.get('name', '')}".strip()
                              for w in lst if "id" in w}
                self._mtime = m
        except Exception:
            pass  # Vivaldi may be mid-write; keep the names we have
        return self.names


def tab_items(tabs, windows, names, include_pinned=False):
    """The tabs worth asking about, least recently used first."""
    normal = {w["id"] for w in windows if w.get("type") == "normal"}
    ext = {t["id"]: parse_ext(t.get("ext")) for t in tabs}
    # The workspace each window is showing = the workspace of its active tab.
    showing = {t["windowId"]: ws_id(ext[t["id"]]) for t in tabs if t.get("active")}
    items = []
    for t in tabs:
        e, win = ext[t["id"]], t["windowId"]
        if win not in normal or t.get("active"):
            continue
        if t.get("pinned") and not include_pinned:
            continue
        if e.get("group") or t.get("groupId", -1) != -1:   # in a tab stack
            continue
        if e.get("panelId"):                               # web panel
            continue
        ws = ws_id(e)
        if win not in showing or ws != showing[win]:
            continue
        url = t.get("url", "")
        items.append({
            "key": "tab:" + url, "id": t["id"], "title": t.get("title") or url, "url": url,
            "favicon": t.get("favIconUrl", ""),
            "where": names.get(ws, "No workspace") if ws is not None else "No workspace",
            "last_used": (t.get("lastAccessed") or 0) / 1000.0 or None,
        })
    items.sort(key=lambda i: i["last_used"] or 0)
    return items


# --------------------------------------------------------------------------
# Local server
# --------------------------------------------------------------------------

def make_handler(bridge, list_items):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj, code=200):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _from_website(self):
            """True for requests made by a web page, which has no business here."""
            host = (self.headers.get("Host") or "").split(":")[0]
            origin = self.headers.get("Origin") or ""
            return host not in ("127.0.0.1", "localhost") or origin == "null" \
                or origin.startswith(("http://", "https://"))

        def do_GET(self):
            if self._from_website():
                return self._send({"error": "forbidden"}, 403)
            if self.path == "/ping":
                return self._send({"app": "tab-zapper"})
            if self.path == "/debug":
                return self._send({"vivaldi_connected": bridge.connected(), "items": list_items()})
            self._send({"error": "not found"}, 404)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            if self._from_website():
                return self._send({"error": "forbidden"}, 403)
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

    return Handler


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # HTTPServer looks up the machine's full name here, which can take seconds on a Mac.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def call_running(port, path, method="POST"):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method,
                                 data=b"" if method == "POST" else None)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=3) as r:
        return json.loads(r.read() or b"{}")


# --------------------------------------------------------------------------
# What to show, and when
# --------------------------------------------------------------------------

def ago(ts, now=None):
    if not ts:
        return ""
    s = max(0, (now or time.time()) - ts)
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        return f"{int(s // 3600)} hr ago"
    d = int(s // 86400)
    return f"{d} day{'s' if d != 1 else ''} ago"


class Zapper:
    """Call tick() once a second. `view` draws the card; it needs
    show_item(item, count, forced), show_note(title, text, seconds) and hide()."""

    def __init__(self, cfg, bridge, kept, names, view, vivaldi_running, show_now=False, clock=time.time):
        self.cfg, self.bridge, self.kept, self.names = cfg, bridge, kept, names
        self.view, self.vivaldi_running, self.clock = view, vivaldi_running, clock
        self.current = None
        self.forced = False
        self.skipped = set()
        self.recently_closed = {}      # key -> time, so a slow close isn't asked about again
        self.warned = False
        self.next_pop = clock() + (1 if show_now else max(1, cfg["first_popup_seconds"]))
        self.explicit = show_now       # the next card was asked for, so always say something

    def items(self):
        tabs, windows = self.bridge.snapshot()
        return tab_items(tabs, windows, self.names.get(), self.cfg["include_pinned_tabs"])

    def candidates(self):
        now = self.clock()
        self.recently_closed = {k: t for k, t in self.recently_closed.items() if now - t < 90}
        return [i for i in self.items() if i["key"] not in self.skipped
                and i["key"] not in self.recently_closed and i["key"] not in self.kept]

    def tick(self):
        now = self.clock()
        self.cfg.reload()
        if self.bridge.connected():
            self.warned = False
        if self.bridge.now_requested:
            self.bridge.now_requested = False
            self.next_pop, self.explicit = now, True
        if now >= self.next_pop:
            self.next_pop = now + max(0.1, self.cfg["interval_minutes"]) * 60
            explicit, self.explicit = self.explicit, False
            self.pop(explicit)
        elif self.current and self.bridge.connected() and not self.bridge.has_tab(self.current["id"]):
            self.show_next()           # you closed it yourself

    def pop(self, explicit=False):
        """The timed card: on top of everything until you answer."""
        self.skipped.clear()
        if not self.bridge.connected():
            self.hide()
            if explicit or (not self.warned and self.vivaldi_running()):
                self.warned = True
                self.view.show_note("Can't see your tabs yet",
                                    "Restart Vivaldi. If that doesn't help, it probably just updated: "
                                    "run --install-vivaldi-mod again (see the README).", 12)
            return
        items = self.candidates()
        if not items:
            self.hide()
            if explicit:
                self.done()
            return
        if not (self.current and any(i["id"] == self.current["id"] for i in items)):
            self.current = items[0]
        self.forced = True
        self.view.show_item(self.current, len(items), True)

    def show_next(self):
        items = self.candidates()
        if not items:
            self.current = None
            self.done()
            return
        self.current = items[0]
        self.view.show_item(self.current, len(items), self.forced)

    def done(self):
        mins = f"{self.cfg['interval_minutes']:g}"
        self.view.show_note("All caught up", f"Nothing else to ask about. Next check in {mins} min.", 2.5)

    # Answers

    def decide(self, keep):
        item = self.current
        if not item:
            return
        if keep:
            self.kept.add(item["key"])
        else:
            self.recently_closed[item["key"]] = self.clock()
            self.bridge.close_tab(item["id"])
        log.info("%s: %s", "kept" if keep else "closed", item["title"])
        self.forced = False
        self.show_next()

    def skip(self):
        if self.current:
            self.skipped.add(self.current["key"])
        self.forced = False
        self.show_next()

    def show_me(self):
        if self.current:
            self.bridge.focus_tab(self.current["id"])

    def pause(self, minutes=60):
        self.next_pop = self.clock() + minutes * 60
        self.hide()

    def hide(self):
        self.current, self.forced = None, False
        self.view.hide()
