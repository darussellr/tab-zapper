<p align="center">
  <img src="assets/icon.png" width="96" alt="Tab Zapper icon">
</p>

<h1 align="center">Tab Zapper ⚡</h1>

I have a tab problem. I built this instead of closing them myself.

Every 5 minutes, a small card slides onto your screen, picks the app or tab you've ignored
the longest, and asks one question:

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

Say yes, and it leaves that one alone until midnight. Say no, and it's gone. Apps with unsaved
work still get to ask about saving first, and the card never takes your keyboard, so you can
keep typing while it judges you.

## What it works on

- **Windows only, currently.**
- **Apps:** any normal app window.
- **Tabs:** just [Vivaldi](https://vivaldi.com), since that's what I use. You can probably change
  it to work with Chrome tabs if needed; `vivaldi-extension/` is a decent place to start.

Pinned tabs, stacked tabs, tabs in other workspaces, and whatever you're looking at are all
off limits. So are Vivaldi and Claude themselves.

## Setup

You'll need Python 3 and Pillow.

```powershell
git clone https://github.com/darussellr/tab-zapper.git
cd tab-zapper
pip install pillow
```

Double-click **Start Tab Zapper.cmd**, then restart Vivaldi once so it can see your tabs. To have
it start when you log in, put a shortcut to that file in your `shell:startup` folder.

```powershell
python tab_zapper.py --now     # show a card right now
python tab_zapper.py --list    # see what's on the chopping block
python tab_zapper.py --quit    # call it off
```

## Settings

`config.json` shows up the first time you run it. Changes apply on their own.

| Setting | Default | What it does |
|---|---|---|
| `interval_minutes` | `5` | Time between cards |
| `monitor` | `"secondary"` | `"secondary"`, `"primary"`, or a number counting from the left |
| `ignore_apps` | Vivaldi, Claude, … | Apps to never ask about, like `"spotify.exe"` |
| `ignore_title_contains` | `[]` | Skip windows with these words in the title |
| `include_windows` | `true` | Ask about apps |
| `include_vivaldi_tabs` | `true` | Ask about Vivaldi tabs |
| `include_pinned_tabs` | `false` | Ask about pinned tabs too |

## Worth knowing

**It edits a Vivaldi file.** Extensions can't see Vivaldi's workspaces, so Tab Zapper adds a small
script to Vivaldi's own `window.html`. It makes a backup first, and adds the script back after
updates. To undo it, quit Tab Zapper, set `"vivaldi_mod": false` in `config.json`, run
`python tab_zapper.py --remove-vivaldi-mod`, and restart Vivaldi.

**Your tabs stay on your PC.** The tab list only goes to `127.0.0.1`. The one thing it fetches
online is each tab's site icon. Titles of whatever you keep or close are saved to a local
`tab_zapper.log`, which is never uploaded.
