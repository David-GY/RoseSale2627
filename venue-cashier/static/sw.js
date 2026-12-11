const VERSION='rose-shell-6';
self.addEventListener('install',event=>event.waitUntil((async()=>{const cache=await caches.open(VERSION);await cache.addAll(['/static/style.css','/static/cashier-venue.css','/static/cashier-venue.css?v=walkthrough','/static/walkthrough.js','/static/app.js','/static/offline.js']);const previous=await caches.match('/');if(previous)await cache.put('/',previous);})()));
// No skipWaiting: an update waits for every existing app tab to close.
self.addEventListener('activate',event=>event.waitUntil(self.clients.claim()));
self.addEventListener('fetch',event=>{
  const url=new URL(event.request.url);
  if(url.origin!==location.origin||event.request.method!=='GET'||url.pathname.startsWith('/api/'))return;
  if(url.pathname==='/') {
    event.respondWith(fetch(event.request).then(async response=>{
      if(response.ok && !response.redirected) await (await caches.open(VERSION)).put('/',response.clone());
      return response;
    }).catch(async()=> (await (await caches.open(VERSION)).match('/')) || new Response('First-time setup requires connectivity. Use numbered paper fallback.',{status:503})));
  } else if(url.pathname.startsWith('/static/')) event.respondWith(caches.open(VERSION).then(cache=>cache.match(event.request)).then(cached=>cached||fetch(event.request)));
});
