// SCP Theme Reader service worker. __VERSION__ is replaced by the build.
const V = '__VERSION__', SHELL = 'shell-' + V, DATA = 'scp-data', FONTS = 'fonts';
const CORE = ['./', 'index.html', 'catalog.json', 'tags.json', 'manifest.webmanifest', 'icons/icon-192.png', 'icons/icon-512.png'];

self.addEventListener('install', e => {
  e.waitUntil(
    caches.open(SHELL)
      .then(c => c.addAll(CORE.map(u => new Request(u, { cache: 'reload' }))))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', e => {
  e.waitUntil(
    caches.keys()
      .then(ks => Promise.all(ks.filter(k => k.startsWith('shell-') && k !== SHELL).map(k => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

const cacheFirst = async (req, name) => {
  const c = await caches.open(name), hit = await c.match(req);
  if (hit) return hit;
  try {
    const res = await fetch(req);
    if (res.ok || res.type === 'opaque') c.put(req, res.clone());
    return res;
  } catch {
    return Response.error();
  }
};

const staleWhileRevalidate = (e, req, name) => {
  e.respondWith(
    caches.open(name).then(async c => {
      const hit = await c.match(req);
      const net = fetch(req).then(res => {
        if (res.ok || res.type === 'opaque') c.put(req, res.clone());
        return res;
      });
      if (hit) {
        e.waitUntil(net.catch(() => {}));
        return hit;
      }
      return net.catch(() => Response.error());
    })
  );
};

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const u = new URL(req.url);
  if (u.origin === location.origin) {
    if (/\/img\/[0-9a-f]+\.webp$/.test(u.pathname)) return e.respondWith(cacheFirst(req, DATA));
    if (/\/a\/[^/]+\.json$/.test(u.pathname)) return staleWhileRevalidate(e, req, DATA);
    if (req.mode === 'navigate') {
      return e.respondWith(
        caches.open(SHELL).then(c => c.match('index.html')).then(h => h || fetch(req))
      );
    }
    return e.respondWith(
      caches.open(SHELL).then(c => c.match(req, { ignoreSearch: true })).then(h => h || fetch(req))
    );
  }
  if (/fonts\.(googleapis|gstatic)\.com$/.test(u.hostname)) return staleWhileRevalidate(e, req, FONTS);
});
