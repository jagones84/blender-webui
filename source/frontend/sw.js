/* Blender Web UI service worker.
 *
 * Strategy: NETWORK-FIRST for everything. The network answer is always
 * what gets served; the cache is only an offline fallback for the app
 * shell (page, manifest, icons) and is never consulted while the network
 * responds, so this worker can never serve a stale version of the app.
 * /api/ and /files/ traffic (live scene state, GLB, renders) is passed
 * through untouched, and so are cross-origin requests (three.js CDN).
 */
const CACHE = "blender-shell-v1";
const SHELL = [
  "/",
  "/static/manifest.webmanifest",
  "/static/icon-192.png",
  "/static/icon-512.png",
  "/static/icon-maskable-512.png"
];

self.addEventListener("install", (event) => {
  // Precache the shell best-effort: a single failed entry must not
  // block the install (installability only needs a fetch handler).
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    await Promise.all(SHELL.map(async (url) => {
      try {
        const res = await fetch(url);
        if (res.ok) await cache.put(url, res);
      } catch (err) { /* offline at install time: fallback stays empty */ }
    }));
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)));
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return; // mutations: straight to network
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return; // CDN etc.: untouched
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/files/")) return;
  event.respondWith((async () => {
    try {
      const res = await fetch(req);
      if (res.ok && SHELL.indexOf(url.pathname) >= 0) {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => {});
      }
      return res;
    } catch (err) {
      const hit = await caches.match(req, { ignoreSearch: true });
      if (hit) return hit;
      throw err;
    }
  })());
});
