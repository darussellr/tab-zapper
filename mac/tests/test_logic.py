"""Everything that doesn't need a Mac. Run: python -m unittest discover -s mac/tests"""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core  # noqa: E402
import vivaldi  # noqa: E402

WINDOWS = [{"id": 1, "type": "normal"}, {"id": 9, "type": "popup"}]


def tab(id_, last=1000, ws=None, **kw):
    ext = {"workspaceId": ws} if ws is not None else {}
    ext.update(kw.pop("ext", {}))
    return {"id": id_, "windowId": 1, "title": f"T{id_}", "url": f"https://x.com/{id_}", "active": False,
            "pinned": False, "groupId": -1, "lastAccessed": last, "ext": json.dumps(ext) if ext else "", **kw}


class FakeView:
    def __init__(self):
        self.calls = []

    def show_item(self, item, count, forced):
        self.calls.append(("item", item["id"], count, forced))

    def show_note(self, title, text, seconds):
        self.calls.append(("note", title))

    def hide(self):
        self.calls.append(("hide",))


class Temp(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = t.name

    def path(self, *p):
        return os.path.join(self.dir, *p)


class TabRules(unittest.TestCase):
    def ids(self, tabs, **kw):
        return [i["id"] for i in core.tab_items(tabs, WINDOWS, {7: "Recipes"}, **kw)]

    def test_oldest_first_and_exclusions(self):
        tabs = [tab(1, active=True, ws=7), tab(2, 5000, ws=7), tab(3, 2000, ws=7), tab(4, ws=8), tab(5),
                tab(6, ws=7, pinned=True), tab(7, ws=7, ext={"group": "g"}), tab(8, ws=7, ext={"panelId": "p"}),
                tab(10, ws=7, windowId=9), tab(11, ws=7, groupId=3)]
        self.assertEqual(self.ids(tabs), [3, 2])
        self.assertEqual(self.ids(tabs, include_pinned=True), [6, 3, 2])

    def test_names_and_float_ids(self):
        tabs = [tab(1, active=True, ws=7.0), tab(2, ws="7")]
        self.assertEqual(core.tab_items(tabs, WINDOWS, {7: "Recipes"})[0]["where"], "Recipes")

    def test_no_workspace(self):
        self.assertEqual(self.ids([tab(1, active=True), tab(2), tab(3, ws=7)]), [2])


class Flow(Temp):
    def setUp(self):
        super().setUp()
        self.now, self.running = time.time(), True
        self.cfg = core.Config(self.path("config.json"))
        self.bridge, self.view = core.Bridge(), FakeView()
        self.kept = core.KeptToday(self.path("state.json"))
        self.z = core.Zapper(self.cfg, self.bridge, self.kept, core.WorkspaceNames("/none"), self.view,
                             lambda: self.running, clock=lambda: self.now)

    def sync(self, *tabs):
        return self.bridge.update({"source": "vivaldi-ui", "windows": WINDOWS, "tabs": list(tabs)})

    def last(self):
        return self.view.calls[-1]

    def test_a_round(self):
        tabs = [tab(1, active=True), tab(2, 1000), tab(3, 2000), tab(4, 3000)]
        self.sync(*tabs)
        self.z.tick()
        self.assertEqual(self.view.calls, [])
        self.now += 31
        self.z.tick()
        self.assertEqual(self.last(), ("item", 2, 3, True))
        self.z.decide(False)
        self.assertEqual(self.last(), ("item", 3, 2, False))
        self.assertEqual(self.sync(*tabs), {"close": [2], "focus": []})
        self.z.decide(True)
        self.assertEqual(self.last(), ("item", 4, 1, False))
        self.z.show_me()
        self.assertEqual(self.sync(*tabs)["focus"], [4])
        self.z.skip()
        self.assertEqual(self.last(), ("note", "All caught up"))
        self.now += 301                 # skipped comes back; kept doesn't; tab 2 never closed, so ask again
        self.sync(*tabs)
        self.z.tick()
        self.assertEqual(self.last(), ("item", 2, 2, True))
        self.assertIn("tab:https://x.com/3", core.KeptToday(self.path("state.json")))

    def test_closed_by_hand(self):
        self.sync(tab(1, active=True), tab(2), tab(3, 2000))
        self.now += 31
        self.z.tick()
        self.sync(tab(1, active=True), tab(3, 2000))
        self.z.tick()
        self.assertEqual(self.last()[:2], ("item", 3))

    def test_not_connected_warns_once(self):
        for _ in range(3):
            self.now += 301
            self.z.tick()
        self.assertEqual([c for c in self.view.calls if c[0] == "note"], [("note", "Can't see your tabs yet")])

    def test_vivaldi_closed_is_quiet_unless_asked(self):
        self.running = False
        self.now += 31
        self.z.tick()
        self.assertEqual(self.last(), ("hide",))
        self.bridge.now_requested = True
        self.z.tick()
        self.assertEqual(self.last()[0], "note")

    def test_pause(self):
        self.sync(tab(1, active=True), tab(2))
        self.z.pause()
        self.now += 3500
        self.z.tick()
        self.assertEqual(self.last(), ("hide",))
        self.bridge.now_requested = True    # asking for one overrides the pause
        self.z.tick()
        self.assertEqual(self.last()[0], "item")

    def test_bad_config_keeps_old_settings(self):
        with open(self.path("config.json"), "w") as f:
            f.write("{oops")
        os.utime(self.path("config.json"), (1, 1))
        with self.assertLogs("tab_zapper", "ERROR") as logs:
            self.cfg.reload()
            self.cfg.reload()
        self.assertEqual((self.cfg["interval_minutes"], len(logs.records)), (5, 1))

    def test_other_sources_ignored(self):
        self.bridge.update({"tabs": [tab(2)]})
        self.assertFalse(self.bridge.connected())


class Server(unittest.TestCase):
    def setUp(self):
        self.bridge = core.Bridge()
        self.srv = core.LocalServer(("127.0.0.1", 0), core.make_handler(self.bridge, lambda: []))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.port = self.srv.server_address[1]

    def status(self, path, origin=None, host=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=b"{}" if path != "/debug" else None)
        if origin:
            req.add_header("Origin", origin)
        if host:
            req.add_header("Host", host)
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=3) as r:
                return r.status
        except urllib.error.HTTPError as e:
            e.close()
            return e.code

    def test_websites_are_refused(self):
        self.assertEqual(self.status("/quit", origin="https://evil.example"), 403)
        self.assertEqual(self.status("/debug", host="evil.example"), 403)
        self.assertFalse(self.bridge.quit_requested)
        self.assertEqual(self.status("/sync", origin="chrome-extension://mpognobbkildjkofajifpdfhcoklimli"), 200)

    def test_commands(self):
        self.assertEqual(core.call_running(self.port, "/ping", "GET"), {"app": "tab-zapper"})
        core.call_running(self.port, "/now")
        self.assertTrue(self.bridge.now_requested)


class Mod(Temp):
    HTML = b"<html>\r\n<body>\n  <script src=\"bundle.js\"></script>\n</body>\n</html>\n"

    def setUp(self):
        super().setUp()
        fw = self.path("Vivaldi.app/Contents/Frameworks/Vivaldi Framework.framework/Versions")
        self.ui = os.path.join(fw, "8.3.1", "Resources", "vivaldi")
        os.makedirs(self.ui)
        os.symlink("8.3.1", os.path.join(fw, "Current"))
        self.html = os.path.join(self.ui, "window.html")
        with open(self.html, "wb") as f:
            f.write(self.HTML)
        self.dirs = vivaldi.ui_dirs([self.path("Vivaldi.app")])

    def test_round_trip(self):
        self.assertEqual(self.dirs, [os.path.realpath(self.ui)])
        self.assertFalse(vivaldi.installed(self.dirs))
        self.assertEqual(len(vivaldi.install(self.path("backups"), self.dirs)), 1)
        self.assertTrue(vivaldi.installed(self.dirs))
        self.assertEqual(vivaldi.install(self.path("backups"), self.dirs), [])
        with open(self.html, "rb") as f:
            self.assertEqual(f.read().count(vivaldi.MOD_TAG), 1)
        with open(self.path("backups", "window-8.3.1.html"), "rb") as f:
            self.assertEqual(f.read(), self.HTML)
        vivaldi.remove(self.dirs)
        with open(self.html, "rb") as f:
            self.assertEqual(f.read(), self.HTML)
        self.assertEqual(os.listdir(self.ui), ["window.html"])

    def test_no_vivaldi(self):
        with self.assertRaises(vivaldi.ModError):
            vivaldi.install(self.path("b"), [])


if __name__ == "__main__":
    unittest.main()
