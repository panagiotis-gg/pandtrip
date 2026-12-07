// Keeps the phone's copy of the trips up to date: sends changes made on the phone, then fetches a
// fresh snapshot. Runs on every signed-in page while online, and whenever the connection returns.
// iPhones can't sync in the background, so changes go out the next time the app is open online.
window.travelSync = (() => {
  "use strict";

  const store = window.travelStore;
  const logic = window.travelLogic;
  const config = document.getElementById("travel-config");
  let running = null;
  // False after the server couldn't be reached, though the phone may still think it's online.
  let reachable = true;

  const csrfToken = () => {
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  };

  const announce = () => document.dispatchEvent(new CustomEvent("travel:updated"));

  async function send() {
    const ops = await store.queued();
    if (!ops.length) return true;
    const response = await fetch(config.dataset.syncUrl, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
      body: JSON.stringify({ ops: ops.map(({ made_at, ...op }) => op) }),
    });
    if (response.status === 401) return false;
    if (!response.ok) throw new Error(`sync ${response.status}`);
    const { results } = await response.json();
    for (const result of results) {
      const op = ops.find((entry) => entry.op_id === result.op_id);
      if (!op || result.status === "retry") continue;
      if (result.status === "conflict" || result.status === "rejected") {
        await store.addConflict({
          op_id: op.op_id,
          made_at: op.made_at,
          op,
          status: result.status,
          current: result.current || null,
          message: result.message || "",
        });
      }
      await store.dequeue(op.op_id);
    }
    return true;
  }

  async function refresh() {
    const response = await fetch(config.dataset.snapshotUrl, { credentials: "same-origin" });
    if (response.status === 401) return;
    if (!response.ok) throw new Error(`snapshot ${response.status}`);
    const fresh = await response.json();
    const stored = await store.getSnapshot();
    if (stored && stored.user_id !== fresh.user_id) {
      // Someone else signed in on this phone: nothing of the last person's stays.
      await store.wipe();
    }
    // Changes still waiting are shown on top of what the server sent.
    for (const op of await store.queued()) logic.applyLocal(fresh, op);
    fresh.synced_at = Date.now();
    await store.setSnapshot(fresh);
  }

  async function syncNow() {
    if (!config || !navigator.onLine) return;
    if (running) return running;
    running = (async () => {
      try {
        if (await send()) await refresh();
        reachable = true;
      } catch (error) {
        // Offline after all, or the server is asleep: try again when the page next opens.
        reachable = false;
      } finally {
        running = null;
        announce();
      }
    })();
    return running;
  }

  // A change made on the phone: shown at once, sent when possible.
  async function record(op) {
    const entry = { op_id: crypto.randomUUID(), ...op };
    const snapshot = await store.getSnapshot();
    if (snapshot) await store.setSnapshot(logic.applyLocal(snapshot, entry));
    await store.enqueue(entry);
    announce();
    syncNow();
  }

  if (config) {
    // Asks the phone not to clear this app's storage when space runs low.
    if (navigator.storage && navigator.storage.persist) navigator.storage.persist();
    window.addEventListener("online", syncNow);
    syncNow();
  }

  // Logging out wipes the phone's copy before leaving, since it holds places and pins.
  document.addEventListener("submit", async (event) => {
    const form = event.target;
    if (!form.matches("[data-logout]") || form.dataset.wiped) return;
    event.preventDefault();
    await store.wipe();
    if ("caches" in window) {
      // Only the kept Today and map pages go; the app's own files and the offline page hold
      // nothing personal, and the offline page must stay for the next person.
      const names = await caches.keys();
      const pages = [config.dataset.todayUrl, config.dataset.mapUrl].filter(Boolean);
      await Promise.all(
        names.map(async (name) => {
          const cache = await caches.open(name);
          await Promise.all(pages.map((page) => cache.delete(page)));
        }),
      );
    }
    form.dataset.wiped = "1";
    form.submit();
  });

  return { syncNow, record, reachable: () => reachable && navigator.onLine };
})();
