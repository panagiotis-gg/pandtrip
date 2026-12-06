{% load static %}// For now this caches only the app's own files and the offline page. Keeping trips on the phone
// arrives in M6, in IndexedDB rather than this cache, so logging out can wipe it.
const CACHE = "static-v1";
const OFFLINE_URL = "{% url 'offline' %}";
const PRECACHE = [
  OFFLINE_URL,
  "{% static 'vendor/bootstrap/bootstrap.min.css' %}",
  "{% static 'css/app.css' %}",
  "{% static 'js/theme.js' %}",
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

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  if (request.mode === "navigate") {
    // A server error counts too, because the app being down looks the same to whoever needs it.
    event.respondWith(
      Promise.resolve(event.preloadResponse)
        .then((preloaded) => preloaded || fetch(request))
        .then((response) => (response.status >= 500 ? caches.match(OFFLINE_URL) : response))
        .catch(() => caches.match(OFFLINE_URL)),
    );
    return;
  }

  const url = new URL(request.url);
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
