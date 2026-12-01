// Stage the validated private original pack into the deployment artifact.
// This script runs on the build machine, never in a player's browser.
import {mkdir,rm,rename,stat,readFile,writeFile} from 'node:fs/promises';
import {createWriteStream} from 'node:fs';
import {resolve,dirname,sep} from 'node:path';
import {pipeline} from 'node:stream/promises';
import {Readable} from 'node:stream';
const token=process.env.BALLANCE_PACK_PROXY_TOKEN;
if(!token){console.log('No private pack configured; standard local build');process.exit(0);}
const base='https://ballance-private-importer.onrender.com';
const expected='6a6f426f18e4b0d98010c80e5880c7fe4d0c8a60a2b7f32bfc05ba5fd662f230';
const out=resolve('.local/hosted-pack'),temp=out+'.staging';
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const headers={'X-Pack-Token':token,'Accept-Encoding':'identity'};
const deadline=Date.now()+25*60*1000;
let files,last='',errors=0;
while(Date.now()<deadline){
 try{
  const r=await fetch(base+'/hosted/status',{headers,signal:AbortSignal.timeout(30000)});
  if(!r.ok)throw Error('HTTP '+r.status);
  const state=await r.json();
  if(state.progress!==last){last=state.progress;console.log('Private pack:',last);}
  if(state.state==='error'&&++errors>=12)throw new Error('Conversion failed: '+state.progress);
  if(state.state==='ready'){
   const index=await fetch(base+'/hosted/index',{headers,signal:AbortSignal.timeout(30000)});
   if(!index.ok)throw Error('Index HTTP '+index.status);
   const data=await index.json();
   if(data.sourceSha256!==expected||!Array.isArray(data.files))throw Error('Invalid pack index');
   files=data.files;break;
  }
 }catch(e){if(++errors>=24)throw e;console.log('Pack status retry:',e.message);}
 await sleep(5000);
}
if(!files||!files.length||files.length>5000)throw Error('No complete private pack');
let bytes=0;const paths=new Set();
for(const f of files){
 if(typeof f.path!=='string'||f.path.split('/').some(s=>!s||s==='.'||s==='..'||s.includes('\\'))||!Number.isSafeInteger(f.size)||f.size<0||paths.has(f.path))throw Error('Invalid asset index');
 paths.add(f.path);bytes+=f.size;
}
if(bytes>800*1024**2)throw Error('Private pack exceeds limit');
await rm(temp,{recursive:true,force:true});await mkdir(temp,{recursive:true});
let next=0,done=0,totalBytes=0;
async function worker(){
 for(;;){
  const f=files[next++];if(!f)return;
  const target=resolve(temp,f.path);
  if(!target.startsWith(temp+sep))throw Error('Invalid path');
  await mkdir(dirname(target),{recursive:true});
  for(let n=0;;n++){
   try{
    const response=await fetch(base+'/hosted/file/'+f.path.split('/').map(encodeURIComponent).join('/'),{headers,signal:AbortSignal.timeout(120000)});
    if(!response.ok||!response.body)throw Error('Asset HTTP '+response.status);
    await pipeline(Readable.fromWeb(response.body),createWriteStream(target));
    if((await stat(target)).size!==f.size)throw Error('Incomplete file');
    break;
   }catch(e){if(n>=4)throw Error('Asset '+f.path+': '+e.message);await sleep(2000*(n+1));}
  }
  done++;totalBytes+=f.size;
  if(done%100===0||done===files.length)console.log('Staged',done+'/'+files.length,Math.round(totalBytes/1048576)+' MiB');
 }
}
await Promise.all(Array.from({length:5},worker));
const required=['manifest.json','data-arrays.json','camera-data.json','collision-data.json','object-data.json','player-data.json','ui-data.json','install/files.json','graphs/intro.json','graphs/base.json',...Array.from({length:12},(_,i)=>'level_'+String(i+1).padStart(2,'0')+'.json')];
for(const name of required)JSON.parse(await readFile(resolve(temp,name),'utf8'));
await writeFile(resolve(temp,'.verified-pack.json'),JSON.stringify({sourceSha256:expected,files:files.length,bytes}));
await rm(out,{recursive:true,force:true});await rename(temp,out);
console.log('PRIVATE PACK VERIFIED:',files.length,'files;',bytes,'bytes; 12 levels; intro/base graphs');
