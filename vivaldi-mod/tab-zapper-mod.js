// Tab Zapper mod. Runs inside Vivaldi's own interface (window.html), where each
// tab's workspace and stack are visible. Sends the tab list to the Tab Zapper app
// on 127.0.0.1 every couple of seconds and carries out its close / show commands.
// Installed and kept up to date by tab_zapper.py. Nothing leaves your PC.
(function () {
  if (window.__tabZapperMod) return;
  window.__tabZapperMod = true;

  const SERVER = "http://127.0.0.1:47321";
  const TICK_MS = 2000;
  let busy = false;

  function q(fn, arg) {
    return new Promise((resolve) => {
      try { fn(arg, (r) => { void chrome.runtime.lastError; resolve(r || []); }); }
      catch (e) { resolve([]); }
    });
  }

  async function sync() {
    if (busy || !window.chrome || !chrome.tabs) return;
    busy = true;
    try {
      const [tabs, wins] = await Promise.all([
        q(chrome.tabs.query.bind(chrome.tabs), {}),
        q(chrome.windows.getAll.bind(chrome.windows), {}),
      ]);
      const payload = {
        source: "vivaldi-ui",
        focusedWindowId: (wins.find((w) => w.focused) || {}).id ?? -1,
        windows: wins.map((w) => ({ id: w.id, type: w.type, state: w.state })),
        tabs: tabs.map((t) => ({
          id: t.id,
          windowId: t.windowId,
          title: t.title || "",
          url: t.url || t.pendingUrl || "",
          favIconUrl: t.favIconUrl || "",
          active: !!t.active,
          pinned: !!t.pinned,
          groupId: t.groupId ?? -1,
          lastAccessed: t.lastAccessed || 0,
          ext: t.vivExtData || "",
        })),
      };
      const res = await fetch(SERVER + "/sync", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) return;
      const cmd = await res.json();
      for (const id of cmd.close || []) chrome.tabs.remove(id, () => void chrome.runtime.lastError);
      for (const id of cmd.focus || []) {
        chrome.tabs.update(id, { active: true }, (t) => {
          void chrome.runtime.lastError;
          if (t) chrome.windows.update(t.windowId, { focused: true }, () => void chrome.runtime.lastError);
        });
      }
    } catch (e) {
      // Tab Zapper isn't running; try again next tick.
    } finally {
      busy = false;
    }
  }

  setInterval(sync, TICK_MS);
  setTimeout(sync, 1500);
})();
