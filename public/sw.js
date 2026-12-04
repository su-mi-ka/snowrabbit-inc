importScripts("./orchestration-config.js");
const scope = new URL(self.registration.scope);
const namespace = "orgboard-shell:" + scope.pathname + ":";
const shellVersion = "orgboard-shell-v28";
const CACHE = scope.pathname === "/" ? shellVersion : namespace + shellVersion;
const SHELL = ["./", "./index.html", "./styles.css", "./i18n.js", "./app.js", "./connection.js", "./manifest.webmanifest", "./icon.svg",
  "./orchestration.html", "./orchestration.css", "./orchestration-config.js", "./orchestration-data.js", "./orchestration.js"];
const apiPrefix = new URL("./api/", scope).pathname;
function isBoardAsset(url) {
  return url.origin === scope.origin && url.pathname.startsWith(scope.pathname) && !url.pathname.startsWith(apiPrefix);
}

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    await cache.addAll(SHELL);
    const images = [FlowConfig.icon, ...Object.values(FlowConfig.sampleAgents || {}).map(agent => agent.icon)];
    const paths = new Set();
    for (const path of images) {
      if (typeof path !== "string" || !path) continue;
      try {
        const url = new URL(path, self.location.href);
        if (isBoardAsset(url)) paths.add(url.href);
      } catch { /* An unavailable custom image uses its initials. */ }
    }
    await Promise.allSettled([...paths].map(path => cache.add(path)));
  })());
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then(keys => Promise.all(keys.filter(key => key !== CACHE &&
      (key.startsWith(namespace) || (scope.pathname === "/" && /^orgboard-shell-v\d+$/.test(key))))
      .map(key => caches.delete(key))))
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (!isBoardAsset(url)) return;
  if (event.request.method !== "GET") return;
  const controller = new AbortController();
  const deadline = setTimeout(() => controller.abort(), 8000);
  event.respondWith(
    fetch(event.request, {signal: controller.signal}).then((res) => {
      const copy = res.clone();
      if (res.ok) caches.open(CACHE).then((cache) => cache.put(event.request, copy));
      return res;
    }).catch(async () => {
      const cache = await caches.open(CACHE);
      const hit = await cache.match(event.request);
      if (hit) return hit;
      if (event.request.mode !== "navigate") return Response.error();
      const legacy = new URL("./orchestration.html", scope);
      const shell = url.pathname === legacy.pathname ? legacy.href : scope.href;
      return (await cache.match(shell)) || Response.error();
    })
      .finally(() => clearTimeout(deadline))
  );
});
