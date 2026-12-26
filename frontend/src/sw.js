/**
 * Keeps the program itself on the device, so it opens without a network.
 * It never touches /api/: measurements and their age are the page's own business.
 * The build replaces the two constants, see vite.config.ts.
 */
const FILES = self.__FILES__;
const CACHE = "tenerife-app-" + self.__VERSION__;

self.addEventListener("install", (event) => {
  // All files or none: a half-stored version is never used.
  event.waitUntil(
    caches
      .open(CACHE)
      .then((cache) => cache.addAll(FILES.map((file) => new Request(file, { cache: "reload" }))))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((names) =>
        Promise.all(
          names
            .filter((name) => name.startsWith("tenerife-app-") && name !== CACHE)
            .map((name) => caches.delete(name)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const { method, mode, url } = event.request;
  const { origin, pathname } = new URL(url);
  if (method !== "GET" || origin !== self.location.origin) return;
  const file = mode === "navigate" ? "/" : pathname;
  if (file !== "/" && !FILES.includes(file)) return;
  if (mode === "navigate" && pathname !== "/") return;
  event.respondWith(
    caches
      .open(CACHE)
      .then((cache) => cache.match(file))
      .then((stored) => stored ?? fetch(event.request)),
  );
});
