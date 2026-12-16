// Minimal service worker for installing as an app. It caches only the UI files; session data always comes from the network.
const CACHE = "ccb-v6";
const SHELL = ["/", "/manifest.webmanifest", "/icon-180.png", "/icon-192.png", "/icon-512.png", "/keepawake.mp4"];
self.addEventListener("install", e => { e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL))); self.skipWaiting(); });
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))));
  self.clients.claim();
});
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (u.origin !== location.origin || u.pathname.startsWith("/api/")) return;
  e.respondWith(fetch(e.request).then(r => { const c = r.clone(); caches.open(CACHE).then(x => x.put(e.request, c)); return r; })
    .catch(() => caches.match(e.request)));
});
// Notifications from the server. Every push must show one, or iOS drops the subscription
self.addEventListener("push", e => {
  let d = {};
  try { d = e.data.json(); } catch (x) {}
  e.waitUntil(self.registration.showNotification(d.title || "cc-board", {body: d.body || "", tag: d.id || "ccb", renotify: true, icon: "/icon-192.png", data: {id: d.id || ""}}));
});
self.addEventListener("notificationclick", e => {
  e.notification.close();
  const id = (e.notification.data || {}).id || "";
  e.waitUntil(self.clients.matchAll({type: "window", includeUncontrolled: true}).then(ws => {
    const w = ws.find(c => c.visibilityState === "visible") || ws[0];
    if (!w) return self.clients.openWindow("/" + (id ? "?chat=" + encodeURIComponent(id) : ""));
    w.postMessage({chat: id});
    return w.focus();
  }));
});
