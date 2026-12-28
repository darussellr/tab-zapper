"""Needs a Mac. Draws the real card with made-up tabs, clicks its buttons, and saves
pictures of it. Run: python mac/tests/check_card.py <folder for the pictures>"""

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from AppKit import (  # noqa: E402
    NSApplication, NSApplicationActivationPolicyAccessory, NSBitmapImageFileTypePNG, NSEvent,
    NSEventTypeLeftMouseDown, NSEventTypeLeftMouseUp)
from Foundation import NSDate, NSMakePoint, NSRunLoop  # noqa: E402

import core  # noqa: E402
from card import Card, MenuBar, ZapButton  # noqa: E402

out = sys.argv[1]
os.makedirs(out, exist_ok=True)
app = NSApplication.sharedApplication()
app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
app.finishLaunching()
tmp = tempfile.mkdtemp()
cfg, bridge = core.Config(tmp + "/config.json"), core.Bridge()
names = core.WorkspaceNames("/none")
names.names = {7: "🍳 Recipes"}
clicked = []
card = Card(cfg, lambda: clicked.append("show"), lambda: clicked.append("settings"), lambda: clicked.append("quit"))
z = core.Zapper(cfg, bridge, core.KeptToday(tmp + "/state.json"), names, card, lambda: True)
card.zapper = z
menu = MenuBar([("Ask me now", lambda: clicked.append("ask")), None, ("Quit", lambda: None)])
menu.set_status("Vivaldi: connected")


def pump(seconds=0.4):
    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(seconds))


def snap(name):
    pump()
    v = card.panel.contentView()
    rep = v.bitmapImageRepForCachingDisplayInRect_(v.bounds())
    v.cacheDisplayInRect_toBitmapImageRep_(v.bounds(), rep)
    rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {}).writeToFile_atomically_(
        os.path.join(out, name + ".png"), True)


def find(title):
    return next(b for b in card.panel.contentView().subviews() if isinstance(b, ZapButton) and b.title() == title)


def click(title):
    """A real mouse click, delivered to a card that isn't the active window."""
    b = find(title)
    f = b.convertRect_toView_(b.bounds(), None)
    at = NSMakePoint(f.origin.x + f.size.width / 2, f.origin.y + f.size.height / 2)
    make = NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_
    now, win = time.monotonic(), card.panel.windowNumber()
    app.postEvent_atStart_(make(NSEventTypeLeftMouseUp, at, 0, now, win, None, 0, 1, 0.0), False)
    card.panel.sendEvent_(make(NSEventTypeLeftMouseDown, at, 0, now, win, None, 0, 1, 1.0))
    pump()


def tab(i, title, url, hours, **kw):
    return {"id": i, "windowId": 1, "title": title, "url": url, "lastAccessed": (time.time() - hours * 3600) * 1000,
            "ext": '{"workspaceId": 7}', "groupId": -1, **kw}


bridge.update({"source": "vivaldi-ui", "windows": [{"id": 1, "type": "normal"}], "tabs": [
    tab(1, "Active", "https://a.com", 0, active=True),
    tab(2, "37 Ways to Cook a Potato", "https://www.potatoes.example/37-ways", 150),
    tab(3, "A very long title that goes on and on, the way some news sites like to do it, well past the point "
           "where anyone is still reading, and then keeps going for another line or two just to be sure about it",
        "https://news.example/a", 30, favIconUrl="data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC"
        "9zdmciIHdpZHRoPSIzMiIgaGVpZ2h0PSIzMiI+PGNpcmNsZSBjeD0iMTYiIGN5PSIxNiIgcj0iMTYiIGZpbGw9IiNmNWE1MjQiLz48L3N2Zz4="),
    tab(4, "Inbox", "https://mail.example/", 2)]})

z.pop()
snap("1-card")
assert card.panel.isVisible() and not card.panel.isKeyWindow() and not app.isActive(), "card took focus"
click("•••")
snap("2-more")
click("Show me")
click("Settings")
assert clicked == ["show", "settings"], clicked
click("No, close it")
assert bridge.close_ids == [2] and z.current["id"] == 3, (bridge.close_ids, z.current)
snap("3-long-title")
click("Yes, keep it")
assert z.current["id"] == 4 and "tab:https://news.example/a" in z.kept
click("Skip")
snap("4-done")
assert z.current is None and card.panel.isVisible()
pump(3)
assert not card.panel.isVisible(), "the note should put itself away"
bridge.last_sync = 0
z.pop(explicit=True)
snap("5-not-connected")
menu.targets[0].fire_(None)
assert clicked[-1] == "ask" and not app.isActive()
print("card OK")
