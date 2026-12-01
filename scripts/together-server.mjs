import {createServer} from 'node:http';
import {request as httpsRequest} from 'node:https';
import {pipeline} from 'node:stream';
import {createReadStream} from 'node:fs';
import {stat} from 'node:fs/promises';
import {resolve,extname,sep} from 'node:path';
const root=resolve('dist/client');
const types={'.html':'text/html; charset=utf-8','.js':'text/javascript; charset=utf-8','.mjs':'text/javascript; charset=utf-8','.css':'text/css; charset=utf-8','.json':'application/json','.webmanifest':'application/manifest+json','.wasm':'application/wasm','.svg':'image/svg+xml','.png':'image/png','.jpg':'image/jpeg','.ico':'image/x-icon'};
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
const server=createServer(async(req,res)=>{
 try{
  const url=new URL(req.url,'http://localhost');
  if(url.pathname.startsWith('/api/import/'))return proxy(req,res,url);
  if(!['GET','HEAD'].includes(req.method)){res.writeHead(405);res.end();return;}
  let p=decodeURIComponent(new URL(req.url,'http://localhost').pathname);
  if(p==='/healthz'){res.writeHead(200,{'Content-Type':'text/plain'});res.end('ok');return;}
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
server.listen(Number(process.env.PORT)||10000,'0.0.0.0');