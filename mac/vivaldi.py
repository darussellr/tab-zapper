"""Adds the Tab Zapper script to Vivaldi.app, and takes it back out.

Vivaldi's interface is a web page (window.html) inside the app. We copy our script next
to it and add one <script> line. Removing it restores the file byte for byte."""

import errno
import glob
import os
import shutil
import subprocess

MOD_FILE = "tab-zapper-mod.js"
MOD_TAG = f'<script src="{MOD_FILE}"></script>'.encode()
MOD_SOURCE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vivaldi-mod", MOD_FILE)
APPS = ["/Applications/Vivaldi.app", os.path.expanduser("~/Applications/Vivaldi.app")]
PREFS = os.path.expanduser("~/Library/Application Support/Vivaldi/Default/Preferences")


class ModError(Exception):
    """Something the person can fix; the message says how."""


def running():
    return subprocess.run(["pgrep", "-x", "Vivaldi"], capture_output=True).returncode == 0


def activate():
    subprocess.Popen(["open", "-b", "com.vivaldi.Vivaldi"])


def ui_dirs(apps=None):
    """The interface folder of every installed Vivaldi version."""
    found = []
    for app in apps or APPS:
        pattern = os.path.join(glob.escape(app), "Contents", "Frameworks", "Vivaldi Framework.framework",
                               "Versions", "*", "Resources", "vivaldi", "window.html")
        for html in sorted(glob.glob(pattern)):
            d = os.path.realpath(os.path.dirname(html))    # "Current" links to a real version
            if d not in found:
                found.append(d)
    return found


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _write(path, data):
    with open(path, "wb") as f:
        f.write(data)


def _explain(e):
    if e.errno == errno.EPERM:
        return ModError(
            "macOS blocked the change to Vivaldi.app.\n"
            "Open System Settings > Privacy & Security > App Management, turn on the app you're\n"
            "running this from (usually Terminal), then quit and reopen it and try again.")
    if e.errno == errno.EACCES:
        return ModError("Your Mac account isn't allowed to change Vivaldi.app. It may have been installed by\n"
                        "a different account; dragging a fresh copy into Applications fixes that.")
    return ModError(f"Couldn't change Vivaldi.app: {e}")


def installed(dirs=None):
    """True if every installed version has the current script."""
    dirs = ui_dirs() if dirs is None else dirs
    try:
        src = _read(MOD_SOURCE)
        return bool(dirs) and all(
            MOD_TAG in _read(os.path.join(d, "window.html")) and _read(os.path.join(d, MOD_FILE)) == src
            for d in dirs)
    except OSError:
        return False


def install(backup_dir, dirs=None):
    """Returns the folders that were changed."""
    dirs = ui_dirs() if dirs is None else dirs
    if not dirs:
        raise ModError("Couldn't find Vivaldi in your Applications folder.")
    src, changed = _read(MOD_SOURCE), []
    for d in dirs:
        if installed([d]):
            continue
        html_path, js_path = os.path.join(d, "window.html"), os.path.join(d, MOD_FILE)
        try:
            html = _read(html_path)
            if MOD_TAG not in html:
                at = html.rfind(b"</body>")
                if at < 0:
                    raise ModError("Vivaldi's window.html doesn't look the way it used to, so nothing was changed.")
                # .../Versions/<version>/Resources/vivaldi -> <version>
                version = os.path.basename(os.path.dirname(os.path.dirname(d)))
                keep = os.path.join(backup_dir, f"window-{version}.html")
                if not os.path.exists(keep):
                    os.makedirs(backup_dir, exist_ok=True)
                    shutil.copyfile(html_path, keep)
                _write(js_path, src)
                _write(html_path, html[:at] + MOD_TAG + html[at:])
            else:
                _write(js_path, src)
        except OSError as e:
            raise _explain(e) from e
        changed.append(d)
    return changed


def remove(dirs=None):
    """Returns the folders that were changed."""
    changed = []
    for d in ui_dirs() if dirs is None else dirs:
        html_path, js_path = os.path.join(d, "window.html"), os.path.join(d, MOD_FILE)
        try:
            html = _read(html_path)
            if MOD_TAG in html:
                _write(html_path, html.replace(MOD_TAG, b""))
                changed.append(d)
            if os.path.exists(js_path):
                os.remove(js_path)
        except OSError as e:
            raise _explain(e) from e
    return changed
