<p align="center">
  <img src="assets/icon.png" width="96" alt="Tab Zapper icon">
</p>

<h1 align="center">Tab Zapper ⚡</h1>

<p align="center"><i>For people with 47 tabs open. (You know who you are.)</i></p>

Every 5 minutes, a little card slides onto your screen, points at the window or
[Vivaldi](https://vivaldi.com) tab you've ignored the longest, and asks:

```text
┌──────────────────────────────────────┐
│ STILL USING THIS?       12 to review │
│ Vivaldi tab · Recipes                │
│                                      │
│ 37 Ways to Cook a Potato             │
│ Last used 6 days ago                 │
│                                      │
│  [ Yes, keep it ]  [ No, close it ]  │
│  Show me · Skip             Hide ••• │
└──────────────────────────────────────┘
```

- **Yes, keep it:** it's safe until midnight.
- **No, close it:** zap. ⚡ Apps with unsaved work still get to ask about saving.

It never steals your keyboard focus, so you can keep typing while it judges you.

## Get zapping

You need Windows, Python 3, and Pillow:

```powershell
git clone https://github.com/darussellr/tab-zapper.git
cd tab-zapper
pip install pillow
```

Double-click **Start Tab Zapper.cmd**, then restart Vivaldi once so it can see your tabs.
To start it at login, put a shortcut to that file in your `shell:startup` folder.

```powershell
python tab_zapper.py --now     # show a card right now
python tab_zapper.py --list    # see who's on the chopping block
python tab_zapper.py --quit    # mercy
```

## What's safe from the zapper

Pinned tabs, stacked tabs, tabs in other workspaces, and whatever you're looking at.
Vivaldi and Claude windows are left alone too.

## Settings

A `config.json` appears the first time you run it. Edits apply on their own.

| Setting | Default | What it does |
|---|---|---|
| `interval_minutes` | `5` | Time between cards |
| `monitor` | `"secondary"` | `"secondary"`, `"primary"`, or a number counting from the left |
| `ignore_apps` | Vivaldi, Claude, … | Apps to never ask about, like `"spotify.exe"` |
| `ignore_title_contains` | `[]` | Skip windows with these words in the title |
| `include_windows` | `true` | Ask about app windows |
| `include_vivaldi_tabs` | `true` | Ask about Vivaldi tabs |
| `include_pinned_tabs` | `false` | Ask about pinned tabs too |

## Good to know

**It edits Vivaldi.** Extensions can't see Vivaldi workspaces, so Tab Zapper adds a small
script to Vivaldi's own `window.html`. It saves a backup first and re-adds the script after
updates. To undo it, quit Tab Zapper, set `"vivaldi_mod": false` in `config.json`, run
`python tab_zapper.py --remove-vivaldi-mod`, and restart Vivaldi.

**It stays on your PC.** Your tab list only goes to `127.0.0.1`. The one thing it fetches
online is each tab's site icon. Titles of things you keep or close are saved in a local
`tab_zapper.log`.

`vivaldi-extension/` is an older approach that can't see workspaces. You don't need it.
