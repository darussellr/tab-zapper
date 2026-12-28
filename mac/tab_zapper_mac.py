"""Tab Zapper for Mac: every few minutes, a card asks "Still using this?" about one
Vivaldi tab. Vivaldi tabs only for now; it doesn't ask about other apps.

  python tab_zapper_mac.py                         start it (Ctrl-C stops it)
  python tab_zapper_mac.py --now                   show a card right away
  python tab_zapper_mac.py --list                  print what it would ask about
  python tab_zapper_mac.py --quit                  stop the running copy
  python tab_zapper_mac.py --install-vivaldi-mod   let it see Vivaldi's tabs (quit Vivaldi first)
  python tab_zapper_mac.py --remove-vivaldi-mod    undo that
  python tab_zapper_mac.py --start-at-login        run it now and every time you log in
  python tab_zapper_mac.py --no-start-at-login     undo that
"""

import logging
import os
import plistlib
import subprocess
import sys
import threading
import time

import vivaldi
from core import Bridge, Config, KeptToday, LocalServer, WorkspaceNames, Zapper, ago, call_running, make_handler

DATA_DIR = os.path.expanduser("~/Library/Application Support/Tab Zapper")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
STATE_PATH = os.path.join(DATA_DIR, "state.json")
LOG_PATH = os.path.join(DATA_DIR, "tab_zapper.log")
AGENT = "com.github.darussellr.tab-zapper"
AGENT_PATH = os.path.expanduser(f"~/Library/LaunchAgents/{AGENT}.plist")
FLAGS = {"--now", "--list", "--quit", "--install-vivaldi-mod", "--remove-vivaldi-mod",
         "--start-at-login", "--no-start-at-login"}

log = logging.getLogger("tab_zapper")


def install_mod():
    if vivaldi.installed():
        return "Vivaldi is already set up. If tabs aren't showing, restart Vivaldi."
    if vivaldi.running():
        raise vivaldi.ModError("Quit Vivaldi first (Cmd-Q), then run this again.")
    vivaldi.install(os.path.join(DATA_DIR, "backups"))
    return "Done. Open Vivaldi and Tab Zapper will be able to see your tabs."


def remove_mod():
    if vivaldi.running():
        raise vivaldi.ModError("Quit Vivaldi first (Cmd-Q), then run this again.")
    return "Removed from Vivaldi." if vivaldi.remove() else "It wasn't installed, so there was nothing to remove."


def stop_running(port):
    """Stops a running copy, if there is one, and waits for it to let go of the port."""
    try:
        call_running(port, "/quit")
    except OSError:
        return False
    for _ in range(25):
        time.sleep(0.2)
        try:
            call_running(port, "/ping", "GET")
        except OSError:
            break
    return True


def start_at_login(port):
    os.makedirs(os.path.dirname(AGENT_PATH), exist_ok=True)
    with open(AGENT_PATH, "wb") as f:
        plistlib.dump({
            "Label": AGENT,
            "ProgramArguments": [sys.executable, os.path.abspath(__file__)],
            "RunAtLoad": True,
            "ProcessType": "Interactive",
            "LimitLoadToSessionType": "Aqua",
        }, f)
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", f"{domain}/{AGENT}"], capture_output=True)
    stop_running(port)
    r = subprocess.run(["launchctl", "bootstrap", domain, AGENT_PATH], capture_output=True, text=True)
    if r.returncode:
        return f"It'll start the next time you log in, but couldn't be started now: {r.stderr.strip()}"
    return "Tab Zapper is running (look for the ⚡ in your menu bar) and will start when you log in."


def no_start_at_login():
    if os.path.exists(AGENT_PATH):
        os.remove(AGENT_PATH)
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{AGENT}"], capture_output=True)
    return "Tab Zapper won't start at login anymore."


def print_list(port):
    try:
        d = call_running(port, "/debug", "GET")
    except OSError:
        print("Tab Zapper isn't running, so it can't see your tabs yet.")
        return
    print(f"Vivaldi connected: {'yes' if d['vivaldi_connected'] else 'no'}. {len(d['items'])} tabs to ask about.")
    for i in d["items"]:
        print(f"  {ago(i['last_used']):>12}  {i['where'][:22]:22}  {i['title'][:70]}")


def run_app(cfg, show_now):
    from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
    from Foundation import NSTimer
    from PyObjCTools import AppHelper

    from card import Card, MenuBar

    bridge, names, zapper_ref = Bridge(), WorkspaceNames(vivaldi.PREFS), []
    try:
        server = LocalServer(("127.0.0.1", cfg["port"]),
                             make_handler(bridge, lambda: zapper_ref[0].items() if zapper_ref else []))
    except OSError:
        print("Tab Zapper is already running, or something else is using its port.")
        return 1
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("started (pid %s)", os.getpid())

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)     # no Dock icon

    def stop():
        log.info("stopped")
        AppHelper.stopEventLoop()

    def show_me():
        zapper.show_me()
        vivaldi.activate()

    def settings():
        subprocess.Popen(["open", "-t", CONFIG_PATH])

    def ask_now():
        bridge.now_requested = True

    card = Card(cfg, show_me, settings, stop)
    zapper = Zapper(cfg, bridge, KeptToday(STATE_PATH), names, card, vivaldi.running, show_now)
    card.zapper = zapper
    zapper_ref.append(zapper)
    menu = MenuBar([("Ask me now", ask_now), ("Pause 1 Hour", zapper.pause), ("Settings…", settings), None,
                    ("Quit Tab Zapper", stop)])

    def tick(_timer):
        try:
            if bridge.quit_requested:
                bridge.quit_requested = False
                return stop()
            zapper.tick()
            menu.set_status("Vivaldi: connected" if bridge.connected() else "Vivaldi: not connected")
        except Exception:
            log.exception("tick")

    NSTimer.scheduledTimerWithTimeInterval_repeats_block_(1.0, True, tick)
    print("Tab Zapper is running. Look for the ⚡ in your menu bar.", flush=True)
    AppHelper.runEventLoop(installInterrupt=True)
    return 0


def main(argv):
    args = set(argv)
    if args - FLAGS:
        print(__doc__)
        return 0 if args <= {"-h", "--help"} else 2
    os.makedirs(DATA_DIR, exist_ok=True)
    logging.basicConfig(filename=LOG_PATH, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = Config(CONFIG_PATH)
    port = cfg["port"]
    try:
        if "--install-vivaldi-mod" in args:
            print(install_mod())
        elif "--remove-vivaldi-mod" in args:
            print(remove_mod())
        elif "--start-at-login" in args:
            print(start_at_login(port))
        elif "--no-start-at-login" in args:
            print(no_start_at_login())
        elif "--list" in args:
            print_list(port)
        elif "--quit" in args:
            print("Tab Zapper stopped." if stop_running(port) else "Tab Zapper isn't running.")
        else:
            if "--now" in args:
                try:
                    call_running(port, "/now")
                    print("Asked the running Tab Zapper for a card.")
                    return 0
                except OSError:
                    pass                # nothing running: start it and show a card right away
            return run_app(cfg, "--now" in args)
    except vivaldi.ModError as e:
        print(e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
