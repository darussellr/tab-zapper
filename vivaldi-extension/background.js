// Tab Zapper bridge: sends the tab list to the local Tab Zapper app every couple
// of seconds and carries out the "close" / "show me" commands it sends back.
// Only talks to 127.0.0.1; nothing leaves your PC.

const SERVER = "http://127.0.0.1:47321";
const TICK_MS = 2000;
let busy = false;

async function sync() {
  if (busy) return;
  busy = true;
  try {
    // Calling a chrome.* API every tick also keeps this service worker awake.
    const [tabs, wins] = await Promise.all([
      chrome.tabs.query({}),
      chrome.windows.getAll({}),
    ]);
    const payload = {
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
        // Vivaldi-only: JSON string holding workspaceId, group (tab stack), etc.
        ext: t.vivExtData || t.extData || "",
      })),
    };
    const res = await fetch(SERVER + "/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) return;
    const cmd = await res.json();
    for (const id of cmd.close || []) {
      try { await chrome.tabs.remove(id); } catch (e) { /* already gone */ }
    }
    for (const id of cmd.focus || []) {
      try {
        const t = await chrome.tabs.update(id, { active: true });
        await chrome.windows.update(t.windowId, { focused: true });
      } catch (e) { /* tab gone */ }
    }
  } catch (e) {
    // App not running; try again next tick.
  } finally {
    busy = false;
  }
}

setInterval(sync, TICK_MS);
sync();

// If the browser ever puts the worker to sleep, these wake it back up.
chrome.alarms.create("tab-zapper-wake", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(sync);
chrome.runtime.onStartup.addListener(sync);
chrome.runtime.onInstalled.addListener(sync);
chrome.tabs.onActivated.addListener(sync);
chrome.tabs.onRemoved.addListener(sync);
chrome.tabs.onCreated.addListener(sync);
