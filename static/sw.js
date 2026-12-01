const CACHE_NAME = "smart-v2";
const OFFLINE_LIMIT = 5 * 60 * 1000;

const APP_FILES = [
  "/",
  "/static/manifest.json",
  "/static/smart-192.png",
  "/static/smart-512.png"
];

self.addEventListener("install", event => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then(cache => cache.addAll(APP_FILES))
  );
  self.skipWaiting();
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys().then(keys =>
      Promise.all(
        keys.filter(key => key !== CACHE_NAME)
          .map(key => caches.delete(key))
      )
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", event => {
  const request = event.request;

  if (request.method !== "GET") return;

  const url = new URL(request.url);

  if (url.origin !== self.location.origin) return;

  if (
    url.pathname.startsWith("/static/uploads/") ||
    url.pathname.startsWith("/account") ||
    url.pathname.startsWith("/inbox") ||
    url.pathname.startsWith("/conversation") ||
    url.pathname.startsWith("/notifications")
  ) return;

  event.respondWith(
    fetch(request).then(response => {
      if (response.ok && response.type === "basic") {
        const copy = response.clone();

        caches.open(CACHE_NAME).then(cache => {
          cache.put(request, copy);
          cache.put(
            request.url + "#saved",
            new Response(String(Date.now()))
          );
        });
      }

      return response;
    }).catch(async () => {
      const saved = await caches.match(request.url + "#saved");

      if (!saved) {
        return new Response("SMART is offline. Please reconnect.", {
          status: 503,
          headers: { "Content-Type": "text/plain" }
        });
      }

      const savedAt = Number(await saved.text());

      if (Date.now() - savedAt > OFFLINE_LIMIT) {
        return new Response("Your 5-minute offline access has expired. Reconnect to SMART.", {
          status: 503,
          headers: { "Content-Type": "text/plain" }
        });
      }

      return await caches.match(request);
    })
  );
});
