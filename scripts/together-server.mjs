import * as gateCrypto from 'node:crypto';
import {createServer} from 'node:http';
import {request as httpsRequest} from 'node:https';
import {pipeline,Readable} from 'node:stream';
import {createReadStream,existsSync} from 'node:fs';
import {createGzip} from 'node:zlib';
import {stat,realpath} from 'node:fs/promises';
import {timingSafeEqual,createHmac} from 'node:crypto';
import {resolve,extname,sep} from 'node:path';
const root=resolve('dist/client');
const types={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.mjs':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8','.json':'application/json','.webmanifest':'application/manifest+json','.wasm':'application/wasm','.svg':'image/svg+xml','.png':'image/png','.jpg':'image/jpeg','.ico':'image/x-icon'};
// Optional server-hosted converted pack; never enable on a public endpoint
// without appropriate distribution rights. Keep the pack outside the git tree.
const staged=resolve('.local/hosted-pack');
const packRoot=process.env.BALLANCE_PACK_DIR ? resolve(process.env.BALLANCE_PACK_DIR) : existsSync(resolve(staged,'.verified-pack.json'))?staged:null;
const invite=process.env.BALLANCE_INVITE_TOKEN || '';
const proxyToken=process.env.BALLANCE_PACK_PROXY_TOKEN || '';
const remotePack=!packRoot && proxyToken.length>=32;
const enabled=Boolean((packRoot||remotePack) && invite.length>=24);
const cookieValue=enabled?createHmac('sha256',invite).update('ballance-pack-access-v1').digest('hex'):'';
const equal=(a,b)=>{const x=Buffer.from(a||''),y=Buffer.from(b||'');return x.length===y.length&&timingSafeEqual(x,y);};
const authorized=req=>enabled&&equal(req.headers.cookie?.split(';').map(x=>x.trim()).find(x=>x.startsWith('ballance_access='))?.slice(16),cookieValue);
async function packState(){
 if(!enabled)return {state:'disabled'};
 if(remotePack){
  try{const r=await fetch(importer+'/hosted/status',{headers:{'X-Pack-Token':proxyToken},signal:AbortSignal.timeout(12000)});if(r.ok)return await r.json();return {state:'error',progress:'Prywatny magazyn niedostępny (HTTP '+r.status+')'};}
  catch{return {state:'queued',progress:'Uruchamianie magazynu assetów'};}
 }
 return {state:await localPackReady()?'ready':'queued'};
}
async function packReady(){return (await packState()).state==='ready';}
async function localPackReady(){
 if(!packRoot)return false;
 try{await Promise.all(['manifest.json','data-arrays.json','ui-data.json','install/files.json','graphs/intro.json','level_01.json'].map(async name=>{if(!(await stat(resolve(packRoot,name))).isFile())throw Error('missing');}));return true;}catch{return false;}
}
function json(res,status,data,headers={}){
 res.writeHead(status,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store',...headers});res.end(JSON.stringify(data));
}
async function servePack(req,res,p){
 if(!authorized(req))return json(res,403,{error:'Prywatny pakiet niedostępny'});
 if(remotePack){
  try{
   const encoded=p.slice('/original/'.length).split('/').map(encodeURIComponent).join('/');
   const headers={'X-Pack-Token':proxyToken,'Accept-Encoding':'identity'};
   if(req.headers.range)headers.Range=req.headers.range;
   const response=await fetch(importer+'/hosted/file/'+encoded,{method:req.method,headers,signal:AbortSignal.timeout(120000)});
   const out={'Cache-Control':response.ok?'private, max-age=3600':'no-store','X-Content-Type-Options':'nosniff'};
   for(const key of ['content-type','content-length','content-range','accept-ranges']){const value=response.headers.get(key);if(value)out[key]=value;}
   res.writeHead(response.status,out);
   if(req.method==='HEAD'||!response.body)return res.end();
   pipeline(Readable.fromWeb(response.body),res,()=>{});return;
  }catch{if(res.headersSent)return res.destroy();return json(res,503,{error:'Magazyn assetów chwilowo niedostępny'});}
 }
 const base=await realpath(packRoot),file=await realpath(resolve(base,'.'+p.slice('/original'.length)));
 if(!file.startsWith(base+sep))return json(res,403,{error:'Invalid path'});
 const info=await stat(file);
 if(!info.isFile())return json(res,404,{error:'Missing asset'});
 const extra={'.ogg':'audio/ogg','.m4a':'audio/mp4','.wav':'audio/wav','.bmp':'image/bmp','.avi':'video/x-msvideo','.txt':'text/plain; charset=windows-1252'};
 const headers={'Content-Type':types[extname(file)]||extra[extname(file)]||'application/octet-stream','Cache-Control':'private, max-age=86400','Accept-Ranges':'bytes','X-Content-Type-Options':'nosniff'};
 const gzip=req.method==='GET'&&!req.headers.range&&info.size>1024&&['.json','.txt','.js','.svg'].includes(extname(file))&&/\bgzip\b/.test(req.headers['accept-encoding']||'');
 if(gzip){res.writeHead(200,{...headers,'Content-Encoding':'gzip','Vary':'Accept-Encoding'});pipeline(createReadStream(file),createGzip(),res,()=>{});return;}
 let start=0,end=info.size-1,status=200;
 if(req.headers.range){
  const m=/^bytes=(\d*)-(\d*)$/.exec(req.headers.range);
  if(!m||(!m[1]&&!m[2])){res.writeHead(416,{'Content-Range':'bytes */'+info.size});return res.end();}
  start=m[1]?Number(m[1]):Math.max(0,info.size-Number(m[2]));
  end=m[1]&&m[2]?Math.min(end,Number(m[2])):end;
  if(start>=info.size||start>end){res.writeHead(416,{'Content-Range':'bytes */'+info.size});return res.end();}
  status=206;headers['Content-Range']='bytes '+start+'-'+end+'/'+info.size;
 }
 headers['Content-Length']=Math.max(0,end-start+1);
 res.writeHead(status,headers);
 if(req.method==='HEAD'||!info.size)return res.end();
 createReadStream(file,{start,end}).on('error',()=>res.destroy()).pipe(res);
}
const importer='https://ballance-private-importer.onrender.com';
const origin='https://ballance-together.onrender.com';
function proxy(req,res,url){
 const method=req.method;
 const path=url.pathname.slice('/api/import'.length);
 const valid=(method==='GET'&&(path==='/healthz'||/^\/jobs\/[A-Za-z0-9_-]+(?:\/file\/.+)?$/.test(path)))||(method==='POST'&&path==='/jobs')||(method==='DELETE'&&/^\/jobs\/[A-Za-z0-9_-]+$/.test(path));
 function fail(status,error){if(res.headersSent){res.destroy();return;}res.writeHead(status,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store'});res.end(JSON.stringify({error}));}
 if(!valid)return fail(404,'Nieprawidłowy adres importu');
 if((method==='POST'||method==='DELETE')&&req.headers.origin!==origin)return fail(403,'Nieprawidłowe źródło żądania');
 if(method==='POST'&&Number(req.headers['content-length'])!==59106148)return fail(400,'Wybierz oryginalne archiwum Ballance (59 106 148 bajtów).');
 const headers={Origin:origin,Accept:'application/json, */*','Accept-Encoding':'identity'};
 if(method==='POST'){headers['Content-Length']=req.headers['content-length'];headers['Content-Type']='application/octet-stream';}
 const upstream=httpsRequest(importer+path,{method,headers,timeout:180000},up=>{
  console.log('Importer',method,path==='/healthz'?'health':path==='/jobs'?'upload':'session',up.statusCode);
  const out={'Cache-Control':'no-store','Content-Type':up.headers['content-type']||'application/octet-stream'};
  for(const key of ['content-length','content-range','accept-ranges'])if(up.headers[key])out[key]=up.headers[key];
  res.writeHead(up.statusCode||502,out);pipeline(up,res,()=>{});
 });
 upstream.on('timeout',()=>upstream.destroy(new Error('timeout')));
 upstream.on('error',e=>{console.warn('Importer connection:',e.code||e.message);fail(502,'Konwerter chwilowo nie odpowiada. Spróbuj ponownie.');});
 res.on('close',()=>{if(!res.writableEnded)upstream.destroy();});
 if(method==='POST'){req.on('aborted',()=>upstream.destroy());req.pipe(upstream);}else upstream.end();
}
/* GRAHUBA_ACCESS_GATE_V1: independent server-side access control */
const grahubaGate=(()=>{
 const code=process.env.GRAHUBA_ACCESS_CODE||'';
 const key=gateCrypto.randomBytes(32),cookieName='grahuba_access';
 let failures=0, resetAt=0;
 const sign=v=>gateCrypto.createHmac('sha256',key).update(v).digest('hex');
 const equal=(a,b)=>{const x=Buffer.from(a),y=Buffer.from(b);return x.length===y.length&&gateCrypto.timingSafeEqual(x,y)};
 function authorized(req){
  if(!code)return true;
  const raw=(req.headers.cookie||'').split(';').map(s=>s.trim()).find(s=>s.startsWith(cookieName+'='))?.slice(cookieName.length+1)||'';
  const [expires,nonce,mac,...rest]=raw.split('.');
  return !rest.length&&/^\d{13}$/.test(expires||'')&&Number(expires)>Date.now()&&/^[a-f0-9]{32}$/.test(nonce||'')&&/^[a-f0-9]{64}$/.test(mac||'')&&equal(mac,sign(expires+'.'+nonce));
 }
 const esc=s=>s.replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
 function nextPath(raw){
  if(typeof raw!=='string'||raw.length>2048||!raw.startsWith('/')||raw.startsWith('//')||/[\r\n\\]/.test(raw))return '/';
  try{const u=new URL(raw,'http://grahuba.local');if(u.origin!=='http://grahuba.local'||u.pathname.startsWith('//')||u.pathname.startsWith('/__grahuba/'))return '/';return u.pathname+u.search}catch{return '/'}
 }
 const headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff','X-Robots-Tag':'noindex, nofollow','Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"};
 function page(res,next,status=200,message=''){
  res.writeHead(status,{...headers,'Content-Type':'text/html; charset=utf-8'});
  res.end('<!doctype html><html lang="pl"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>GRAHUBA BUBA | Prywatna rozgrywka</title><style>*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;background:radial-gradient(ellipse at top,#301722,#0b0b0e 60%);color:#fff;font:16px system-ui,sans-serif}main{width:min(420px,calc(100% - 32px));padding:32px;background:#17171d;border:1px solid #ffffff20;border-radius:16px;box-shadow:0 20px 70px #0008}b{color:#fa3754;letter-spacing:2px;font-size:12px}h1{font-size:30px;margin:12px 0}p,label{color:#bbb}input,button{display:block;width:100%;margin:12px 0;padding:14px;border:1px solid #ffffff40;border-radius:7px;font:inherit}input{background:#0b0b0e;color:#fff;letter-spacing:4px}button{background:white;color:#111;font-weight:800;cursor:pointer}small{color:#ff8597}</style><main><b>GRAHUBA BUBA</b><h1>Podaj hasło</h1><p>Prywatna rozgrywka dla zaproszonych graczy.</p><form method="post" action="/__grahuba/login"><input type="hidden" name="next" value="'+esc(next)+'"><label for="password">Kod dostępu</label><input id="password" name="password" type="password" inputmode="numeric" autocomplete="off" required autofocus><small role="alert">'+esc(message)+'</small><button type="submit">▶ GRAJ</button></form></main></html>');
 }
 function http(req,res){
  if(!code)return false;
  const u=new URL(req.url,'http://grahuba.local');
  if((req.method==='GET'||req.method==='HEAD')&&['/health','/healthz'].includes(u.pathname))return false;
  if(u.pathname==='/__grahuba/login'){
   if(req.method!=='POST'){res.writeHead(405,headers);res.end();return true}
   if(req.headers['sec-fetch-site']==='cross-site'){res.writeHead(403,headers);res.end();return true}
   if(Date.now()>resetAt){failures=0;resetAt=Date.now()+60000}
   if(failures>=8){page(res,'/',429,'Za dużo prób. Spróbuj za minutę.');return true}
   let body='',tooLarge=false;
   req.setEncoding('utf8');
   req.on('data',chunk=>{if(tooLarge)return;body+=chunk;if(body.length>2048){tooLarge=true;body='';res.writeHead(413,headers);res.end()}});
   req.on('end',()=>{if(tooLarge)return;const form=new URLSearchParams(body);const next=nextPath(form.get('next'));
    if(failures>=8){page(res,next,429,'Za dużo prób. Spróbuj za minutę.');return}
    if(!equal(form.get('password')||'',code)){failures++;page(res,next,401,'Nieprawidłowe hasło.');return}
    const value=(Date.now()+43200000)+'.'+gateCrypto.randomBytes(16).toString('hex');
    res.writeHead(303,{...headers,Location:next,'Set-Cookie':cookieName+'='+value+'.'+sign(value)+'; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=43200'});res.end();
   });
   req.on('error',()=>{if(!res.headersSent)res.writeHead(400,headers);if(!res.writableEnded)res.end()});
   return true;
  }
  if(authorized(req))return false;
  if(req.method==='GET'&&(u.pathname==='/'||u.pathname.endsWith('.html')||(req.headers.accept||'').includes('text/html')||req.headers['sec-fetch-mode']==='navigate'))page(res,nextPath(req.url));
  else{res.writeHead(401,{...headers,'Content-Type':'text/plain; charset=utf-8'});res.end('Podaj hasło na stronie gry.')}
  return true;
 }
 return {http,authorized};
})();

const server=createServer(async(req,res)=>{
 try{
  if(grahubaGate.http(req,res))return;
  const url=new URL(req.url,'http://localhost');
  if(url.pathname==='/api/pack/status'&&req.method==='GET'){
   if(!authorized(req))return json(res,200,{ready:false,authorized:false});
   const state=await packState();return json(res,200,{...state,ready:state.state==='ready',authorized:true});
  }
  if(url.pathname==='/api/pack/join'&&req.method==='POST'){
   if(!enabled||req.headers.origin!==origin)return json(res,403,{error:'Prywatny pakiet niedostępny'});
   let body='';for await(const chunk of req){body+=chunk;if(body.length>1024)return json(res,400,{error:'Invalid invitation'});}
   let token;try{token=JSON.parse(body).token;}catch{return json(res,400,{error:'Invalid invitation'});}
   if(typeof token!=='string'||!equal(token,invite))return json(res,403,{error:'Nieprawidłowe zaproszenie'});
   return json(res,200,{authorized:true},{'Set-Cookie':'ballance_access='+cookieValue+'; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=2592000'});
  }
  if(url.pathname.startsWith('/api/import/'))return proxy(req,res,url);
  if(!['GET','HEAD'].includes(req.method)){res.writeHead(405);res.end();return;}
  let p=decodeURIComponent(new URL(req.url,'http://localhost').pathname);
  if(p==='/healthz'){res.writeHead(200,{'Content-Type':'text/plain'});res.end('ok');return;}
  if(p.startsWith('/original/'))return await servePack(req,res,p);
  if(p==='/')p='/together.html';
  const file=resolve(root,'.'+p);
  if(!file.startsWith(root+sep)){res.writeHead(403);res.end();return;}
  const info=await stat(file);
  if(!info.isFile())throw Error('not found');
  res.writeHead(200,{'Content-Type':types[extname(file)]||'application/octet-stream','Content-Length':info.size,'Cache-Control':p.startsWith('/assets/')?'public,max-age=31536000,immutable':'no-cache','X-Content-Type-Options':'nosniff'});
  if(req.method==='HEAD'){res.end();return;}
  createReadStream(file).on('error',()=>res.destroy()).pipe(res);
 }catch{res.writeHead(404);res.end('Not found');}
});
server.requestTimeout=300000;
server.listen(Number(process.env.PORT)||10000,'0.0.0.0',()=>console.log('Ballance asset mode:',packRoot?'staged build':remotePack?'remote fallback':'local imports'));