// Service worker do PWA: guarda o app (abre mesmo com o servidor fora) e mostra o push dos alarmes.
const CACHE = "minnie-v2";
const SHELL = [
  "/",
  "/app.css",
  "/app.js",
  "/audio.js",
  "/i18n.js",
  "/mic-worklet.js",
  "/manifest.webmanifest",
  "/sounds/confirm.wav",
];
const NO_CACHE = ["/api/", "/ws", "/health", "/ca.crt"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

// rede primeiro (o app atualiza sozinho), cache se o servidor estiver fora
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  if (NO_CACHE.some((p) => url.pathname.startsWith(p))) return;
  e.respondWith(
    fetch(e.request)
      .then((resp) => {
        if (resp.ok) {
          const copy = resp.clone();
          caches.open(CACHE).then((c) => c.put(e.request, copy));
        }
        return resp;
      })
      .catch(() => caches.match(e.request, { ignoreSearch: true }).then((r) => r || caches.match("/"))),
  );
});

self.addEventListener("push", (e) => {
  let data = {};
  try {
    data = e.data ? e.data.json() : {};
  } catch {
    data = { body: e.data?.text() };
  }
  e.waitUntil(
    self.registration.showNotification(data.title || "Minnie", {
      body: data.body || "",
      tag: data.tag || "minnie",
      renotify: true,
      requireInteraction: true,
      vibrate: [400, 150, 400, 150, 400],
      icon: "/icons/icon-192.png",
      badge: "/icons/badge-96.png",
      data: { url: data.url || "/" },
    }),
  );
});

self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = new URL(e.notification.data?.url || "/", location.origin).href;
  e.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((list) => {
      const open = list.find((c) => c.url.startsWith(location.origin));
      return open ? open.focus() : self.clients.openWindow(url);
    }),
  );
});

// o navegador trocou a assinatura: registra a nova no servidor
self.addEventListener("pushsubscriptionchange", (e) => {
  e.waitUntil(
    fetch("/api/info")
      .then((r) => r.json())
      .then((info) => {
        const b64 = info.push_key;
        const s = atob((b64 + "=".repeat((4 - (b64.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/"));
        const key = Uint8Array.from(s, (c) => c.charCodeAt(0));
        return self.registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
      })
      .then((sub) => fetch("/api/push/subscribe", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(sub.toJSON()),
      })),
  );
});
