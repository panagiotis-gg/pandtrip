// What the phone keeps for the travel day: the latest snapshot from the server, changes waiting to
// be sent, and changes the server couldn't apply because someone else changed the same thing.
// Logging out wipes all of it.
window.travelStore = (() => {
  "use strict";

  const NAME = "trips-offline";

  const open = () =>
    new Promise((resolve, reject) => {
      const request = indexedDB.open(NAME, 1);
      request.onupgradeneeded = () => {
        request.result.createObjectStore("meta");
        request.result.createObjectStore("queue", { keyPath: "op_id" });
        request.result.createObjectStore("conflicts", { keyPath: "op_id" });
      };
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });

  const run = async (store, mode, action) => {
    const db = await open();
    return new Promise((resolve, reject) => {
      const transaction = db.transaction(store, mode);
      const request = action(transaction.objectStore(store));
      transaction.oncomplete = () => {
        db.close();
        resolve(request && request.result);
      };
      transaction.onerror = () => reject(transaction.error);
    });
  };

  // Changes keep the order they were made in, which is the order they're sent in.
  const byTime = (entries) => entries.sort((a, b) => a.made_at - b.made_at);

  return {
    getSnapshot: () => run("meta", "readonly", (s) => s.get("snapshot")),
    setSnapshot: (data) => run("meta", "readwrite", (s) => s.put(data, "snapshot")),
    queued: async () => byTime(await run("queue", "readonly", (s) => s.getAll())),
    enqueue: (op) => run("queue", "readwrite", (s) => s.put({ made_at: Date.now(), ...op })),
    dequeue: (opId) => run("queue", "readwrite", (s) => s.delete(opId)),
    conflicts: async () => byTime(await run("conflicts", "readonly", (s) => s.getAll())),
    addConflict: (entry) => run("conflicts", "readwrite", (s) => s.put(entry)),
    dropConflict: (opId) => run("conflicts", "readwrite", (s) => s.delete(opId)),
    wipe: () =>
      new Promise((resolve) => {
        const request = indexedDB.deleteDatabase(NAME);
        request.onsuccess = request.onerror = request.onblocked = () => resolve();
      }),
  };
})();
