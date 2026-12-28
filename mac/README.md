# Tab Zapper for Mac 🍎⚡

The same nagging card, now in Mac form. **Vivaldi tabs only** for now: it won't ask about your
other apps yet. It's also new, so expect a rough edge or two.

## Setup

Put it in your home folder, not Documents or Downloads (macOS is protective of those):

```bash
git clone -b mac https://github.com/darussellr/tab-zapper.git ~/tab-zapper
cd ~/tab-zapper
python3 -m venv .venv
.venv/bin/pip install -r mac/requirements.txt
```

Quit Vivaldi with **Cmd-Q**, then let Tab Zapper see its tabs:

```bash
.venv/bin/python mac/tab_zapper_mac.py --install-vivaldi-mod
```

If macOS blocks that, it'll tell you which switch to flip. Then open Vivaldi and start it:

```bash
.venv/bin/python mac/tab_zapper_mac.py --start-at-login
```

Look for the ⚡ in your menu bar. **Ask me now** gets you a card right away; otherwise the first
one shows up in about 30 seconds. **Settings…** opens the settings file.

## When Vivaldi updates

Updates wipe out the script that lets Tab Zapper see your tabs. If it says it can't see them,
quit Vivaldi and run `--install-vivaldi-mod` again.

## Undoing it

Quit Vivaldi, then:

```bash
.venv/bin/python mac/tab_zapper_mac.py --no-start-at-login
.venv/bin/python mac/tab_zapper_mac.py --remove-vivaldi-mod
```

That puts Vivaldi back exactly how it was. If Vivaldi ever refuses to open, reinstall it; your
tabs and settings live somewhere else and should be left alone.

## Where things live

Settings, today's "keep" answers, and a log of what you kept or closed are in
`~/Library/Application Support/Tab Zapper`. None of it leaves your Mac. The only thing fetched
online is each tab's site icon.
