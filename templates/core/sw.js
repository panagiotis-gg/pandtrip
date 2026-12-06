{% load static %}// Keeps the app's own files, the offline page, and the travel-day screen's empty page. Trip data
// never goes in this cache: it lives in IndexedDB, which logging out wipes, and the Today page's
// HTML holds none of it.
const CACHE = "static-v3";
const OFFLINE_URL = "{% url 'offline' %}";
const TODAY_URL = "{% url 'travel:today' %}";
const PRECACHE = [
  OFFLINE_URL,
  "{% static 'vendor/bootstrap/bootstrap.min.css' %}",
  "{% static 'vendor/htmx/htmx.min.js' %}",
  "{% static 'css/app.css' %}",
  "{% static 'js/theme.js' %}",
  "{% static 'js/app.js' %}",
  "{% static 'js/travel-logic.js' %}",
  "{% static 'js/travel-store.js' %}",
  "{% static 'js/travel-sync.js' %}",
  "{% static 'js/today.js' %}",
  "{% static 'icons/icon-192.png' %}",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll(PRECACHE)).then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
      // Phones stop an idle worker, and starting it again would hold up every tap on a link.
      // Preloading sends the page request while the worker starts.
      .then(() => self.registration.navigationPreload?.enable())
      .then(() => self.clients.claim()),
  );
});

// The Today page from the network when possible, kept for next time; the kept one without a
// connection. A redirect (to log in) is never kept, so the kept page is always the real one.
function todayPage(event) {
  return Promise.resolve(event.preloadResponse)
    .then((preloaded) => preloaded || fetch(event.request))
    .then((response) => {
      if (response.ok && !response.redirected) {
        const copy = response.clone();
        caches.open(CACHE).then((cache) => cache.put(TODAY_URL, copy));
        return response;
      }
      if (response.status >= 500) throw new Error("server down");
      return response;
    })
    .catch(() => caches.match(TODAY_URL).then((kept) => kept || caches.match(OFFLINE_URL)));
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;
  const url = new URL(request.url);

  if (request.mode === "navigate") {
    if (url.origin === self.location.origin && url.pathname === TODAY_URL) {
      event.respondWith(todayPage(event));
      return;
    }
    // A server error counts too, because the app being down looks the same to whoever needs it.
    event.respondWith(
      Promise.resolve(event.preloadResponse)
        .then((preloaded) => preloaded || fetch(request))
        .then((response) => (response.status >= 500 ? caches.match(OFFLINE_URL) : response))
        .catch(() => caches.match(OFFLINE_URL)),
    );
    return;
  }

  if (url.origin === self.location.origin && url.pathname.startsWith("{% get_static_prefix %}")) {
    event.respondWith(
      fetch(request)
        .then((response) => {
          if (response.ok) {
            const copy = response.clone();
            caches.open(CACHE).then((cache) => cache.put(request, copy));
          }
          return response;
        })
        .catch(() => caches.match(request)),
    );
  }
});

// The morning summary. The server sends only a title, a line and where to open.
self.addEventListener("push", (event) => {
  let data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (error) {
    data = {};
  }
  event.waitUntil(
    self.registration.showNotification(data.title || "", {
      body: data.body || "",
      icon: "{% static 'icons/icon-192.png' %}",
      data: { url: data.url || TODAY_URL },
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL(event.notification.data?.url || TODAY_URL, self.location.origin);
  // Only ever open this app's own pages.
  const url = target.origin === self.location.origin ? target.href : TODAY_URL;
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((windows) => {
      const open = windows.find((client) => client.url.startsWith(self.location.origin));
      return open ? open.navigate(url).then((client) => client && client.focus()) : self.clients.openWindow(url);
    }),
  );
});
