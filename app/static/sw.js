// Service worker: the app shell is served from cache at once and refreshed in the background, so opening the app in
// a shop on a weak connection never waits on the network. API calls always go to the network.
// Bump CACHE whenever any shell file changes: that is what makes the "New version" prompt appear.
const CACHE = 'bookshelf-v19';
const SHELL = [
  '/', '/manifest.webmanifest', '/static/styles.css', '/static/theme.js', '/static/app.js',
  '/static/icon.svg', '/static/icon-192.png', '/static/icon-512.png', '/static/icon-maskable-512.png', '/static/vendor/zxing.min.js',
  '/static/js/api.js', '/static/js/batch.js', '/static/js/book.js', '/static/js/form.js', '/static/js/library.js', '/static/js/offline.js',
  '/static/js/router.js', '/static/js/scan.js', '/static/js/scanner.js', '/static/js/search.js', '/static/js/series.js',
  '/static/js/state.js', '/static/js/stats.js', '/static/js/swupdate.js', '/static/js/ui.js', '/static/js/util.js', '/static/js/wishlist.js',
];

// The new worker waits until the page says so, so a page never runs half old code and half new.
self.addEventListener('install', (e) => e.waitUntil(
  caches.open(CACHE).then((c) => c.addAll(SHELL.map((u) => new Request(u, { cache: 'reload' }))))));
self.addEventListener('message', (e) => { if (e.data === 'SKIP_WAITING') self.skipWaiting(); });
self.addEventListener('activate', (e) => e.waitUntil(
  caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))));

self.addEventListener('fetch', (e) => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin) return;
  const isPage = req.mode === 'navigate';
  if (!isPage && !SHELL.includes(url.pathname)) return;   // API, covers and everything else: plain network
  if (url.pathname.startsWith('/api/')) return;
  const key = isPage ? '/' : req.url;
  e.respondWith(caches.open(CACHE).then(async (cache) => {
    const cached = await cache.match(key);
    const refresh = fetch(isPage ? '/' : req).then((r) => {
      if (r.ok) cache.put(key, r.clone());
      return r;
    });
    if (cached) { refresh.catch(() => {}); return cached; }
    return refresh;
  }));
});
