self.addEventListener('install', (e) => {
  console.log('[Service Worker] Install');
});

self.addEventListener('fetch', (e) => {
  // يترك السيرفر يتعامل مع الطلبات بشكل طبيعي
});