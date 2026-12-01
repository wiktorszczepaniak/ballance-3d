const CACHE='ballance-together-original-v1', READY='/__together_pack_ready__';
let caseIndex;
async function lookup(cache, pathname){
 const direct=await cache.match(pathname);
 if(direct)return direct;
 if(!pathname.startsWith('/original/'))return undefined;
 async function index(){
  const map=new Map();
  for(const key of await cache.keys()){
   const path=new URL(key.url).pathname;
   if(!path.startsWith('/original/'))continue;
   const lower=path.toLowerCase();
   if(map.has(lower)&&map.get(lower)!==path)map.set(lower,null);
   else if(!map.has(lower))map.set(lower,path);
  }
  return map;
 }
 caseIndex??=index();
 let match=(await caseIndex).get(pathname.toLowerCase());
 let hit=match?await cache.match(match):undefined;
 if(!hit){caseIndex=index();match=(await caseIndex).get(pathname.toLowerCase());hit=match?await cache.match(match):undefined;}
 return hit;
}
self.addEventListener('install',e=>e.waitUntil(self.skipWaiting()));
self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()));
self.addEventListener('fetch',e=>{
 const u=new URL(e.request.url);
 if(e.request.method!=='GET'||u.origin!==self.location.origin||!u.pathname.startsWith('/original/'))return;
 e.respondWith((async()=>{
  const cache=await caches.open(CACHE);
  const response=await lookup(cache,u.pathname);
  if(!response||!await cache.match(READY))return new Response('Import your local pack at /',{status:404});
  const range=e.request.headers.get('Range');
  if(!range)return response;
  const bytes=await response.arrayBuffer(),size=bytes.byteLength,m=/^bytes=(\d*)-(\d*)$/.exec(range);
  const bad=()=>new Response(null,{status:416,headers:{'Content-Range':'bytes */'+size}});
  if(!m||(!m[1]&&!m[2]))return bad();
  const start=m[1]?Number(m[1]):Math.max(0,size-Number(m[2]));
  const end=m[1]&&m[2]?Math.min(size-1,Number(m[2])):size-1;
  if(start>=size||start>end)return bad();
  const headers=new Headers(response.headers);headers.set('Content-Range','bytes '+start+'-'+end+'/'+size);headers.set('Content-Length',String(end-start+1));headers.set('Accept-Ranges','bytes');
  return new Response(bytes.slice(start,end+1),{status:206,headers});
 })());
});