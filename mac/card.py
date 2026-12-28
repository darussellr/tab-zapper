"""The card and the menu bar icon, drawn with AppKit."""

import base64
import threading
import urllib.parse

import objc
from AppKit import (
    NSAttributedString, NSBackingStoreBuffered, NSBezierPath, NSButton, NSColor, NSFloatingWindowLevel, NSFont,
    NSFontAttributeName, NSFontWeightRegular, NSFontWeightSemibold, NSForegroundColorAttributeName,
    NSGraphicsContext, NSImage, NSImageScaleProportionallyUpOrDown, NSImageView, NSLineBreakByTruncatingTail,
    NSLineBreakByWordWrapping, NSMenu, NSMenuItem, NSNormalWindowLevel, NSPanel, NSRectFill, NSScreen,
    NSStatusBar, NSTextAlignmentLeft, NSTextAlignmentRight, NSTextField, NSVariableStatusItemLength, NSView,
    NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel,
)
from Foundation import NSData, NSMakeRect, NSObject, NSURL
from PyObjCTools import AppHelper

from core import ago

W, PAD = 380, 18


def rgb(hex_, alpha=1.0):
    r, g, b = (int(hex_[i:i + 2], 16) / 255.0 for i in (1, 3, 5))
    return NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, alpha)


BG, SURFACE, EDGE = "#1b1c21", "#24262d", "#3a3c45"
TEXT, MUTED, FAINT = "#f1f1f4", "#9a9ca8", "#7c7f8b"
ACCENT, RED, BTN = "#f5a524", "#d93f45", "#30323a"


def font(size, bold=False):
    return NSFont.systemFontOfSize_weight_(size, NSFontWeightSemibold if bold else NSFontWeightRegular)


# --------------------------------------------------------------------------
# Small AppKit pieces
# --------------------------------------------------------------------------

class CardView(NSView):
    """Rounded dark card with a colored stripe down the left side."""
    stripe = ACCENT

    def isFlipped(self):
        return True

    def drawRect_(self, _rect):
        b = self.bounds()
        shape = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, 10, 10)
        rgb(BG).set()
        shape.fill()
        NSGraphicsContext.saveGraphicsState()
        shape.addClip()
        rgb(self.stripe).set()
        NSRectFill(NSMakeRect(0, 0, 5, b.size.height))
        NSGraphicsContext.restoreGraphicsState()


class RoundedBox(NSView):
    def isFlipped(self):
        return True

    def drawRect_(self, _rect):
        rgb(SURFACE).set()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(self.bounds(), 6, 6).fill()


class ZapButton(NSButton):
    """A flat button that works on the first click, even though the card never
    becomes the active window."""
    fill = None
    ink = TEXT
    callback = None

    def acceptsFirstMouse_(self, _event):
        return True

    def drawRect_(self, _rect):
        b, down = self.bounds(), self.isHighlighted()
        if self.fill:
            rgb(self.fill, 0.7 if down else 1.0).set()
            NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(b, 6, 6).fill()
        s = NSAttributedString.alloc().initWithString_attributes_(self.title(), {
            NSFontAttributeName: self.font(),
            NSForegroundColorAttributeName: rgb(TEXT if down else self.ink)})
        size = s.size()
        s.drawAtPoint_(((b.size.width - size.width) / 2, (b.size.height - size.height) / 2))

    def fire_(self, _sender):
        if self.callback:
            self.callback()


class MenuTarget(NSObject):
    callback = None

    def fire_(self, _sender):
        self.callback()


def label(parent, text, size, color, x, y, w, bold=False, right=False, lines=1):
    """Adds text and returns its height."""
    t = NSTextField.labelWithString_(text)
    t.setFont_(font(size, bold))
    t.setTextColor_(rgb(color))
    t.setAlignment_(NSTextAlignmentRight if right else NSTextAlignmentLeft)
    cell = t.cell()
    if lines == 1:
        cell.setLineBreakMode_(NSLineBreakByTruncatingTail)
    else:
        cell.setWraps_(True)
        cell.setLineBreakMode_(NSLineBreakByWordWrapping)
        cell.setTruncatesLastVisibleLine_(True)
        t.setMaximumNumberOfLines_(lines)
    t.setPreferredMaxLayoutWidth_(w)
    h = t.intrinsicContentSize().height     # allows for wrapping and the line limit
    t.setFrame_(NSMakeRect(x, y, w, h))
    parent.addSubview_(t)
    return h


def button(parent, text, callback, x, y, w, h, size=13, bold=True, fill=None, ink=TEXT):
    b = ZapButton.alloc().initWithFrame_(NSMakeRect(x, y, w, h))
    b.setBordered_(False)
    b.setTitle_(text)
    b.setFont_(font(size, bold))
    b.fill, b.ink, b.callback = fill, ink, callback
    b.setTarget_(b)
    b.setAction_("fire:")
    parent.addSubview_(b)
    return b


def link(parent, text, callback, x, y, right=False):
    """A text-only button. x is its left edge, or its right edge if right=True."""
    width = NSAttributedString.alloc().initWithString_attributes_(
        text, {NSFontAttributeName: font(12)}).size().width + 10
    left = x - width if right else x
    button(parent, text, callback, left, y, width, 22, size=12, bold=False, ink=MUTED)
    return left if right else left + width


def pick_screen(choice):
    screens = list(NSScreen.screens())
    if not screens:
        return None
    if isinstance(choice, int) and not isinstance(choice, bool) and 1 <= choice <= len(screens):
        return sorted(screens, key=lambda s: s.frame().origin.x)[choice - 1]
    if choice == "primary" or len(screens) == 1:
        return screens[0]           # the one with the menu bar
    return screens[1]


# --------------------------------------------------------------------------
# The card
# --------------------------------------------------------------------------

class Card:
    def __init__(self, cfg, on_show_me, on_settings, on_quit):
        self.cfg = cfg
        self.on_show_me, self.on_settings, self.on_quit = on_show_me, on_settings, on_quit
        self.zapper = None              # set by the app once both exist
        self.visible = self.more = False
        self.shown = None               # (item, count, forced)
        self.generation = 0             # goes up with every change, so old timers do nothing
        self.icons = {}

        # Nonactivating: clicking the card never takes the keyboard from what you're typing in.
        self.panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, W, 200), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered, False)
        self.panel.setReleasedWhenClosed_(False)
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(NSColor.clearColor())
        self.panel.setHasShadow_(True)
        self.panel.setHidesOnDeactivate_(False)
        self.panel.setBecomesKeyOnlyIfNeeded_(True)
        self.panel.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary)

    # What the Zapper calls

    def show_item(self, item, count, forced):
        self.shown = (item, count, forced)
        v = self._view(ACCENT if forced else EDGE)
        x, inner, y = PAD + 4, W - PAD * 2 - 4, 16

        label(v, f"{count} to review", 11, FAINT, x + inner / 2, y, inner / 2, right=True)
        y += label(v, "STILL USING THIS?", 11, ACCENT, x, y, inner / 2, bold=True) + 4
        y += label(v, f"Vivaldi tab  ·  {item['where']}", 12, MUTED, x, y, inner) + 10

        box = RoundedBox.alloc().initWithFrame_(NSMakeRect(x, y, inner, 48))
        v.addSubview_(box)
        host = urllib.parse.urlparse(item["url"]).netloc or item["url"][:60]
        icon = NSImageView.alloc().initWithFrame_(NSMakeRect(12, 11, 26, 26))
        icon.setImageScaling_(NSImageScaleProportionallyUpOrDown)
        box.addSubview_(icon)
        letter = self._letter(box, host)
        label(box, host, 12, MUTED, 50, 16, inner - 62)
        self._load_icon(item.get("favicon") or "", icon, letter)
        y += 48 + 12

        y += label(v, item["title"], 15, TEXT, x, y, inner, bold=True, lines=3) + 2
        used = ago(item.get("last_used"))
        if used:
            y += label(v, "Last used " + used, 11, FAINT, x, y, inner)
        y += 14

        half, z = (inner - 8) / 2, self.zapper
        button(v, "Yes, keep it", lambda: z.decide(True), x, y, half, 34, fill=BTN)
        button(v, "No, close it", lambda: z.decide(False), x + half + 8, y, half, 34, fill=RED)
        y += 34 + 8

        nxt = link(v, "Show me", self.on_show_me, x - 5, y)
        link(v, "Skip", z.skip, nxt + 4, y)
        left = link(v, "•••", self._toggle_more, x + inner + 5, y, right=True)
        link(v, "Hide", z.hide, left - 2, y, right=True)
        y += 22
        if self.more:
            y += 2
            nxt = link(v, "Pause 1 hour", z.pause, x - 5, y)
            nxt = link(v, "Settings", self.on_settings, nxt + 4, y)
            link(v, "Quit Tab Zapper", self.on_quit, nxt + 4, y)
            y += 22
        self._present(v, y + 12, forced)

    def show_note(self, title, text, seconds):
        self.shown = None
        v = self._view(EDGE)
        x, inner, y = PAD + 4, W - PAD * 2 - 4, 16
        y += label(v, title, 15, TEXT, x, y, inner, bold=True) + 3
        y += label(v, text, 12, MUTED, x, y, inner, lines=5)
        self._present(v, y + 16, True)
        gen = self.generation
        AppHelper.callLater(seconds, lambda: self.generation == gen and self.hide())

    def hide(self):
        self.generation += 1
        self.visible = self.more = False
        self.shown = None
        self.panel.orderOut_(None)

    # Window

    def _view(self, stripe):
        v = CardView.alloc().initWithFrame_(NSMakeRect(0, 0, W, 10))
        v.stripe = stripe
        return v

    def _present(self, view, height, forced):
        self.generation += 1
        screen = pick_screen(self.cfg["monitor"])
        if screen is None:
            return
        area = screen.visibleFrame()
        x = area.origin.x + area.size.width - W - 18
        y = area.origin.y + (area.size.height - height) * 0.58      # Mac screens count up from the bottom
        view.setFrame_(NSMakeRect(0, 0, W, height))
        self.panel.setFrame_display_(NSMakeRect(x, y, W, height), False)
        self.panel.setContentView_(view)
        self.panel.setLevel_(NSFloatingWindowLevel if forced else NSNormalWindowLevel)
        self.panel.invalidateShadow()
        if forced or not self.visible:
            self.panel.orderFrontRegardless()
        self.visible = True

    def _toggle_more(self):
        if self.shown:
            self.more = not self.more
            self.show_item(*self.shown)

    # Site icons

    def _letter(self, box, host):
        t = NSTextField.labelWithString_((host.replace("www.", "") or "?")[:1].upper())
        t.setFont_(font(16, True))
        t.setTextColor_(rgb(MUTED))
        t.setFrame_(NSMakeRect(18, 13, 26, 22))
        box.addSubview_(t)
        return t

    def _load_icon(self, url, view, letter):
        def use(image):
            view.setImage_(image)
            letter.setHidden_(True)

        if url in self.icons:
            return use(self.icons[url])

        def ready(data):                # back on the main thread
            image = NSImage.alloc().initWithData_(data) if data else None
            if image and image.isValid():
                if len(self.icons) > 60:
                    self.icons.pop(next(iter(self.icons)))
                self.icons[url] = image
                use(image)

        def fetch():
            with objc.autorelease_pool():
                AppHelper.callAfter(ready, NSData.dataWithContentsOfURL_(NSURL.URLWithString_(url)))

        if url.startswith("data:image") and "," in url:
            head, body = url.split(",", 1)
            try:
                raw = base64.b64decode(body) if ";base64" in head else urllib.parse.unquote_to_bytes(body)
                ready(NSData.dataWithBytes_length_(raw, len(raw)))
            except ValueError:
                pass
        elif url.startswith(("http://", "https://")) and NSURL.URLWithString_(url):
            threading.Thread(target=fetch, daemon=True).start()


# --------------------------------------------------------------------------
# Menu bar icon
# --------------------------------------------------------------------------

class MenuBar:
    def __init__(self, actions):
        """actions: list of (title, callback), or None for a divider."""
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        self.item.button().setTitle_("⚡")
        self.item.button().setToolTip_("Tab Zapper")
        menu = NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)
        self.status = menu.addItemWithTitle_action_keyEquivalent_("", None, "")
        self.status.setEnabled_(False)
        menu.addItem_(NSMenuItem.separatorItem())
        self.targets = []               # AppKit doesn't keep these alive for us
        for a in actions:
            if a is None:
                menu.addItem_(NSMenuItem.separatorItem())
                continue
            target = MenuTarget.alloc().init()
            target.callback = a[1]
            self.targets.append(target)
            menu.addItemWithTitle_action_keyEquivalent_(a[0], "fire:", "").setTarget_(target)
        self.item.setMenu_(menu)

    def set_status(self, text):
        if self.status.title() != text:
            self.status.setTitle_(text)
