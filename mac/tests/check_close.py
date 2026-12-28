"""Used by check_vivaldi.sh. Says "No, close it" to a real Vivaldi tab and checks that
the tab, and only that tab, goes away."""

import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core  # noqa: E402
import vivaldi  # noqa: E402


class NoCard:
    def show_item(self, *a): pass
    def show_note(self, *a): pass
    def hide(self): pass


def wait(what, check):
    for _ in range(60):
        if check():
            return
        time.sleep(0.5)
    sys.exit(f"gave up waiting for {what}")


tmp = tempfile.mkdtemp()
bridge, cfg = core.Bridge(), core.Config(tmp + "/config.json")
z = core.Zapper(cfg, bridge, core.KeptToday(tmp + "/state.json"), core.WorkspaceNames(vivaldi.PREFS), NoCard(),
                vivaldi.running)
server = core.LocalServer(("127.0.0.1", cfg["port"]), core.make_handler(bridge, z.items))
threading.Thread(target=server.serve_forever, daemon=True).start()

wait("a tab to close", lambda: any("example" in i["url"] for i in z.items()))
z.current = next(i for i in z.items() if "example" in i["url"])
gone, before = z.current["id"], {t["id"] for t in bridge.snapshot()[0]}
z.decide(False)
wait("Vivaldi to pick up the request", lambda: not bridge.close_ids)
time.sleep(6)                           # a few more reports from Vivaldi
after = {t["id"] for t in bridge.snapshot()[0]}
assert bridge.connected() and after == before - {gone}, (before, gone, after)
print(f"closed one tab, {len(after)} left alone")
