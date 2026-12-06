/* Service worker של מסך שיבוץ. ה-scope הוא /shibutz/ בלבד.
   כל שינוי בקבצי האפליקציה: להעלות את מספר הגרסה ב-CACHE.
   שינוי אייקון: גם להעלות את ?v= בכתובות האייקונים (כאן, ב-index.html וב-manifest),
   כי ה-CDN של Render שומר אייקונים לשבוע לפי הכתובת. */
'use strict';

var CACHE = 'shibutz-v10';
var PRECACHE = [
  '/shibutz/',
  '/shibutz/manifest.webmanifest',
  '/shibutz/icon-192.png?v=4',
  '/shibutz/icon-512.png?v=4',
  '/shibutz/icon-maskable-512.png?v=4'
];

self.addEventListener('install', function (event) {
  event.waitUntil(
    caches.open(CACHE)
      .then(function (cache) { return cache.addAll(PRECACHE); })
      .then(function () { return self.skipWaiting(); })
  );
});

self.addEventListener('activate', function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(keys
        .filter(function (k) { return k.indexOf('shibutz-') === 0 && k !== CACHE; })
        .map(function (k) { return caches.delete(k); }));
    }).then(function () { return self.clients.claim(); })
  );
});

self.addEventListener('fetch', function (event) {
  var req = event.request;
  if (req.method !== 'GET') return;

  var url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.indexOf('/shibutz/') !== 0) return;
  if (url.pathname.indexOf('/shibutz/api/') === 0) return; // רשת בלבד

  // ניווט: רשת קודם, ובלי רשת – מה-cache
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req).then(function (res) {
        if (res.ok) {
          var copy = res.clone();
          caches.open(CACHE).then(function (c) { c.put('/shibutz/', copy); });
        }
        return res;
      }).catch(function () {
        return caches.match('/shibutz/');
      })
    );
    return;
  }

  // אייקונים ו-manifest: cache קודם
  event.respondWith(
    caches.match(req).then(function (hit) { return hit || fetch(req); })
  );
});
