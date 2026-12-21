/* CS Learning Mentor OS — Service Worker
 * - Never intercepts /api/* (preserves real-time SSE streaming & HttpOnly auth)
 * - Network-First for HTML navigations (guarantees fresh Vite asset hashes when online)
 * - Cache-First for immutable hashed /assets/* bundles
 * - Stale-While-Revalidate for manifest & PWA icons
 */

const SHELL_CACHE = 'cs-mentor-shell-v2';
const ASSET_CACHE = 'cs-mentor-assets-v2';
const MAX_ASSET_ENTRIES = 80;

const PRECACHE_URLS = [
  '/manifest.webmanifest',
  '/favicon.svg',
  '/favicon-32x32.png',
  '/apple-touch-icon.png',
  '/pwa-192x192.png',
  '/pwa-512x512.png',
  '/pwa-maskable-512x512.png',
];

const OFFLINE_FALLBACK_HTML = `<!doctype html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <meta name="theme-color" content="#191919" />
  <title>CS Learning Mentor · 離線狀態</title>
  <style>
    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100dvh;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 24px;
      background: #191919;
      color: rgba(255, 255, 255, 0.9);
      font-family: ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", "Inter", "Noto Sans TC", sans-serif;
    }
    .card {
      max-width: 360px;
      width: 100%;
      background: #202020;
      border: 1px solid rgba(255, 255, 255, 0.09);
      border-radius: 10px;
      padding: 24px;
      text-align: center;
    }
    h1 { font-size: 16px; margin: 0 0 8px; font-weight: 600; }
    p { font-size: 13px; line-height: 1.6; color: rgba(255, 255, 255, 0.6); margin: 0 0 18px; }
    button {
      background: #2383e2;
      color: #fff;
      border: none;
      border-radius: 6px;
      padding: 8px 16px;
      font-size: 13px;
      font-weight: 500;
      cursor: pointer;
    }
  </style>
</head>
<body>
  <div class="card">
    <h1>目前處於離線狀態</h1>
    <p>CS Learning Mentor 需要連線至伺服器同步 SQLite 學習紀錄與導師對話，請確認網路後重試。</p>
    <button onclick="location.reload()">重新連線</button>
  </div>
</body>
</html>`;

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((cache) => cache.addAll(PRECACHE_URLS).catch(() => {}))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((k) => k !== SHELL_CACHE && k !== ASSET_CACHE)
            .map((k) => caches.delete(k))
        )
      )
      .then(() => self.clients.claim())
  );
});

self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
});

async function trimCache(cacheName, maxItems) {
  const cache = await caches.open(cacheName);
  const keys = await cache.keys();
  if (keys.length > maxItems) {
    await Promise.all(keys.slice(0, keys.length - maxItems).map((k) => cache.delete(k)));
  }
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Never intercept backend API, Auth, Whisper, or SSE streams
  if (url.pathname.startsWith('/api/') || url.pathname === '/api') {
    return;
  }

  // 1. HTML Document Navigations -> Network-First (no-store) with offline fallback
  if (req.mode === 'navigate') {
    event.respondWith(
      (async () => {
        try {
          const fresh = await fetch(req, { cache: 'no-store' });
          if (fresh && fresh.ok) {
            const cache = await caches.open(SHELL_CACHE);
            cache.put('/', fresh.clone()).catch(() => {});
          }
          return fresh;
        } catch {
          const cache = await caches.open(SHELL_CACHE);
          const cached = await cache.match('/');
          if (cached) return cached;
          return new Response(OFFLINE_FALLBACK_HTML, {
            status: 200,
            headers: { 'Content-Type': 'text/html; charset=utf-8' },
          });
        }
      })()
    );
    return;
  }

  // 2. Immutable Vite content-hashed bundles (/assets/*) -> Cache-First
  if (url.pathname.startsWith('/assets/')) {
    event.respondWith(
      (async () => {
        const cache = await caches.open(ASSET_CACHE);
        const hit = await cache.match(req);
        if (hit) return hit;
        const net = await fetch(req);
        if (net && net.ok && net.status === 200) {
          cache.put(req, net.clone()).then(() => trimCache(ASSET_CACHE, MAX_ASSET_ENTRIES)).catch(() => {});
        }
        return net;
      })()
    );
    return;
  }

  // 3. Static PWA icons & manifest -> Stale-While-Revalidate
  if (PRECACHE_URLS.includes(url.pathname)) {
    event.respondWith(
      (async () => {
        const cache = await caches.open(SHELL_CACHE);
        const cached = await cache.match(req);
        const fetchPromise = fetch(req)
          .then((net) => {
            if (net && net.ok) {
              cache.put(req, net.clone()).catch(() => {});
            }
            return net;
          })
          .catch(() => null);
        return cached || (await fetchPromise) || Response.error();
      })()
    );
  }
});
