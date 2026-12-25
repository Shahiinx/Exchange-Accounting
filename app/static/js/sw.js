/* Service Worker — Exchange-Accounting
   - الملفات الثابتة (CSS/JS/خطوط/أيقونات): من الكاش أولاً.
   - الصفحات: من الشبكة دائماً (البيانات المالية لازم تكون حديثة)، ولو مافي اتصال
     بتظهر صفحة "غير متصل". */
const VERSION = 'ea-v4';
const STATIC = [
  '/static/css/app.css?v=4', '/static/js/app.js?v=4', '/static/js/theme.js?v=4',
  '/static/vendor/alpine.min.js?v=4', '/static/vendor/htmx.min.js?v=4',
  '/static/icons/icon-192.png', '/offline',
];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.addAll(STATIC)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (e) => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;

  if (url.pathname.startsWith('/static/')) {
    e.respondWith(caches.match(req).then((hit) => hit || fetch(req).then((res) => {
      if (res.ok) { const copy = res.clone(); caches.open(VERSION).then((c) => c.put(req, copy)); }
      return res;
    })));
    return;
  }
  if (req.mode === 'navigate') {
    e.respondWith(fetch(req).catch(() => caches.match('/offline')));
  }
});
