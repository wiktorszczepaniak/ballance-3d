"""Ephemeral one-user conversion service. No original asset is committed or publicly listed."""
import hashlib
import hmac
import json
import mimetypes
import os
import pathlib
import re
from urllib.parse import quote
import secrets
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit
from collections import deque
from safe_archive import extract

ROOT=pathlib.Path('/app')
ORIGIN=os.environ.get('APP_ORIGIN','https://ballance-together.onrender.com')
EXPECTED=os.environ.get('EXPECTED_SHA256','')
SIZE=int(os.environ.get('EXPECTED_SIZE','0'))
LOCK=threading.RLock()
JOB=None
TTL=1800
TIMEOUT=900
HOSTED=None
SOURCE_ID=os.getenv('BALLANCE_DRIVE_FILE_ID','')
PROXY_TOKEN=os.getenv('BALLANCE_PACK_PROXY_TOKEN','')
DRIVE_KEY=os.getenv('BALLANCE_DRIVE_SERVICE_ACCOUNT','')
HOSTED_ENABLED=bool(SOURCE_ID and DRIVE_KEY and len(PROXY_TOKEN)>=32 and EXPECTED and SIZE)

def update(job,**kwargs):
 with LOCK:job.update(kwargs)

def clean(job):
 global JOB
 with LOCK:
  if JOB is not job:return
  shutil.rmtree(job['dir'],ignore_errors=True)
  JOB=None

def expire():
 with LOCK:
  if JOB and JOB['state'] in ('ready','error') and time.time()-JOB.get('finished',0)>TTL:
   clean(JOB)

def win(path):
 return 'Z:'+str(path).replace('/','\\')

def convert(job):
 try:
  folder=job['dir']; game=folder/'game'; pack=folder/'pack'; work=folder/'work'
  game.mkdir();pack.mkdir();work.mkdir()
  update(job,state='converting',progress='Rozpakowywanie archiwum')
  count,total=extract(folder/'source.rar',game)
  (folder/'source.rar').unlink()
  vendor=ROOT/'vendor/bmap-win-x64'
  args=['xvfb-run','-a','wine','/opt/winpython/python.exe',win(ROOT/'scripts/prepare-original.py'),
        '--game',win(game),'--library',win(vendor/'BMap.dll'),'--dump-chunks',win(vendor/'dump-chunks.exe'),
        '--output',win(pack),'--work',win(work),'--no-ffmpeg']
  update(job,progress='Inicjalizacja konwertera Wine')
  env=os.environ.copy();env['PYTHONUTF8']='1'
  for key in ('BALLANCE_DRIVE_SERVICE_ACCOUNT','BALLANCE_PACK_PROXY_TOKEN'):env.pop(key,None)
  process=subprocess.Popen(args,cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                           text=True,encoding='utf-8',errors='replace',start_new_session=True)
  timed=threading.Event()
  def abort():
   if process.poll() is None:
    timed.set()
    try:os.killpg(process.pid,signal.SIGKILL)
    except ProcessLookupError:pass
  timer=threading.Timer(TIMEOUT,abort);timer.start()
  tail=deque(maxlen=8)
  try:
   for line in process.stdout:
    line=line.strip()
    if line:tail.append(line[:300])
    if line.startswith('STEP '):
     update(job,progress=line)
     if job is HOSTED:print('Hosted build:',line,flush=True)
   code=process.wait()
  finally:timer.cancel()
  if timed.is_set():raise ValueError('Przekroczono limit czasu konwersji')
  if code!=0:raise ValueError('Importer zakończył się błędem: '+' | '.join(tail))
  # The provided portable distribution's appsettings.bat declares these defaults.
  # Do not execute anything from the game archive.
  install=pack/'install/files.json'
  meta=json.loads(install.read_text(encoding='utf-8'))
  registry=meta.setdefault('registry',{})
  for key,val in {'Language':1,'FullScreen':1,'VideoDriver':0,'VideoMode':41943520}.items():
   if not any(k.lower()==key.lower() for k in registry):registry[key]=val
  install.write_text(json.dumps(meta,indent=2),encoding='utf-8')
  required=['manifest.json','data-arrays.json','ui-data.json','install/files.json']+[f'level_{i:02d}.json' for i in range(1,13)]
  if not all((pack/p).is_file() for p in required):raise ValueError('Niekompletny pakiet po konwersji')
  # Graph loader requests lowercase paths; Windows preserves the source's mixed case.
  docs=['base','Intro','Language','Sound','Menu','Gameplay','AnimTrafo','Camera','Levelinit','Balls','MenuLevel','Musicfiles','P_Extra_Life','P_Extra_Point','P_Modul_01','P_Modul_34','PC_TwoFlames','PS_FourFlames','PE_Balloon','P_Trafo_Stone','P_Trafo_Wood','P_Ball_Paper','P_Ball_Stone','P_Ball_Wood','P_Box','P_Dome','Tutorial','P_Modul_03','P_Modul_08','P_Modul_17','P_Modul_18','P_Modul_19','P_Modul_25','P_Modul_26','P_Modul_29','P_Modul_30','P_Modul_37','P_Modul_41','P_Trafo_Paper']+[f'Level_{i:02d}' for i in range(1,13)]
  for directory in ('graphs','objects'):
   files_by_name={p.stem.casefold():p for p in (pack/directory).glob('*.json')}
   missing=[doc for doc in docs if doc.casefold() not in files_by_name]
   if missing:raise ValueError('Niekompletny eksport '+directory+': '+', '.join(missing))
   for doc in docs:
    source=files_by_name[doc.casefold()]
    target=source.with_name((doc.lower() if directory=='graphs' else doc)+'.json')
    data=json.loads(source.read_text(encoding='utf-8'))
    if directory=='graphs' and not all(k in data for k in ('nodes','roots','links')):
     raise ValueError('Nieprawidłowy graf: '+doc)
    if directory=='objects' and not isinstance(data.get('objects'),list):
     raise ValueError('Nieprawidłowa tabela obiektów: '+doc)
    if source!=target:source.rename(target)

  files=[{'path':p.relative_to(pack).as_posix(),'size':p.stat().st_size} for p in sorted(pack.rglob('*')) if p.is_file()]
  if len(files)>5000 or sum(f['size'] for f in files)>800*1024**2:raise ValueError('Pakiet wyjściowy za duży')
  shutil.rmtree(game,ignore_errors=True);shutil.rmtree(work,ignore_errors=True)
  update(job,state='ready',progress='Pakiet gotowy',files=files,finished=time.time())
  if job is HOSTED:print('Hosted build ready:',len(files),'files',sum(f['size'] for f in files),'bytes',flush=True)
 except Exception as e:
  shutil.rmtree(job['dir'],ignore_errors=True)
  update(job,state='error',progress=str(e)[:1800],finished=time.time())
  if job is HOSTED:print('Hosted conversion failed:',str(e)[:500],flush=True)
 finally:
  try:subprocess.run(['wineserver','-k'],timeout=10,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  except Exception:pass

def fetch_hosted(job):
 try:
  from google.oauth2.service_account import Credentials
  from google.auth.transport.requests import AuthorizedSession
  credentials=Credentials.from_service_account_info(json.loads(DRIVE_KEY),scopes=['https://www.googleapis.com/auth/drive.readonly'])
  update(job,progress='Pobieranie archiwum z prywatnego Dysku')
  digest=hashlib.sha256();total=0
  with AuthorizedSession(credentials) as session:
   with session.get('https://www.googleapis.com/drive/v3/files/'+quote(SOURCE_ID,safe=''),params={'alt':'media'},stream=True,timeout=(20,120)) as response:
    if response.status_code!=200:raise ValueError('Drive HTTP '+str(response.status_code))
    with (job['dir']/'source.rar').open('wb') as out:
     for block in response.iter_content(65536):
      total+=len(block)
      if total>SIZE:raise ValueError('Nieprawidłowy rozmiar archiwum')
      digest.update(block);out.write(block)
  if total!=SIZE or not hmac.compare_digest(digest.hexdigest(),EXPECTED):raise ValueError('Nieprawidłowa suma kontrolna archiwum')
  convert(job)
 except Exception as e:
  shutil.rmtree(job['dir'],ignore_errors=True)
  # Do not expose credentials or request contents in errors.
  update(job,state='error',progress='Nie udało się odczytać prywatnego źródła ('+type(e).__name__+')',finished=time.time())
  print('Hosted source failed:',type(e).__name__,flush=True)

def hosted_job():
 global HOSTED
 with LOCK:
  if HOSTED and HOSTED['state']=='error' and time.time()-HOSTED.get('finished',0)>120:
   HOSTED=None
  if HOSTED is None:
   if JOB and JOB['state'] in ('uploading','queued','converting'):return None
   HOSTED={'dir':pathlib.Path(tempfile.mkdtemp(prefix='ballance-hosted-')),'state':'queued','progress':'Przygotowanie serwera'}
   threading.Thread(target=fetch_hosted,args=(HOSTED,),daemon=True).start()
  return HOSTED

class Handler(BaseHTTPRequestHandler):
 def log_message(self,fmt,*args):pass # URLs contain private job tokens.
 def setup(self):
  super().setup();self.connection.settimeout(120)
 def headers_common(self):
  self.send_header('Cache-Control','no-store')
  self.send_header('X-Content-Type-Options','nosniff')
  if self.headers.get('Origin')==ORIGIN:
   self.send_header('Access-Control-Allow-Origin',ORIGIN)
   self.send_header('Vary','Origin')
 def reply(self,status,data):
  body=json.dumps(data,ensure_ascii=False).encode('utf-8')
  self.send_response(status);self.headers_common()
  self.send_header('Content-Type','application/json; charset=utf-8')
  self.send_header('Content-Length',str(len(body)));self.end_headers()
  self.wfile.write(body)
 def do_OPTIONS(self):
  if self.headers.get('Origin')!=ORIGIN:return self.reply(403,{'error':'Origin not permitted'})
  self.send_response(204);self.headers_common()
  self.send_header('Access-Control-Allow-Methods','GET,POST,DELETE,OPTIONS')
  self.send_header('Access-Control-Allow-Headers','Content-Type')
  self.send_header('Access-Control-Max-Age','600');self.end_headers()
 def do_POST(self):
  global JOB
  expire()
  if self.path!='/jobs' or self.headers.get('Origin')!=ORIGIN:return self.reply(403,{'error':'Origin not permitted'})
  if not EXPECTED or not SIZE:return self.reply(503,{'error':'Importer not configured'})
  try:size=int(self.headers.get('Content-Length','0'))
  except ValueError:size=0
  if size!=SIZE or size>100*1024**2:return self.reply(400,{'error':'Wybierz dokładnie dostarczone archiwum Ballance.'})
  with LOCK:
   if HOSTED and HOSTED['state'] in ('queued','converting'):return self.reply(409,{'error':'Konwerter przygotowuje pakiet serwerowy'})
   if JOB:return self.reply(409,{'error':'Konwerter zajęty. Dokończ bieżący import lub spróbuj po wygaśnięciu sesji.'})
   job={'id':secrets.token_urlsafe(32),'dir':pathlib.Path(tempfile.mkdtemp(prefix='ballance-job-')),
        'state':'uploading','progress':'Odbieranie archiwum'}
   JOB=job
  try:
   digest=hashlib.sha256();remaining=size
   with (job['dir']/'source.rar').open('wb') as out:
    while remaining:
     data=self.rfile.read(min(remaining,65536))
     if not data:raise ValueError('Niepełny upload')
     out.write(data);digest.update(data);remaining-=len(data)
   if not hmac.compare_digest(digest.hexdigest(),EXPECTED):
    clean(job);return self.reply(400,{'error':'To inne archiwum niż zweryfikowana kopia.'})
   update(job,state='queued',progress='Uruchamianie importera')
   threading.Thread(target=convert,args=(job,),daemon=True).start()
   self.reply(202,{'id':job['id']})
  except Exception:
   clean(job)
   try:self.reply(400,{'error':'Nie udało się przesłać archiwum'})
   except Exception:pass
 def get_job(self):
  parts=urlsplit(self.path).path.split('/')
  if len(parts)<3 or parts[1]!='jobs':return None,parts
  with LOCK:
   if not JOB or not hmac.compare_digest(parts[2],JOB['id']):return None,parts
   return JOB,parts
 def hosted_get(self,head=False):
  if not HOSTED_ENABLED or not hmac.compare_digest(self.headers.get('X-Pack-Token',''),PROXY_TOKEN):return self.reply(403,{'error':'Not authorized'})
  path=urlsplit(self.path).path
  job=hosted_job()
  if not job:return self.reply(200,{'state':'queued','progress':'Konwerter zajęty'})
  if path=='/hosted/status':return self.reply(200,{'state':job['state'],'progress':job['progress']})
  if path=='/hosted/index':
   if job['state']!='ready':return self.reply(503,{'error':'Pack not ready'})
   return self.reply(200,{'files':job['files'],'sourceSha256':EXPECTED})
  if not path.startswith('/hosted/file/') or job['state']!='ready':return self.reply(503,{'error':'Pack not ready'})
  pack=(job['dir']/'pack').resolve()
  file=(pack/unquote(path[len('/hosted/file/'):])).resolve()
  if not file.is_relative_to(pack) or not file.is_file():return self.reply(404,{'error':'Missing asset'})
  size=file.stat().st_size;start=0;end=size-1;status=200
  range_header=self.headers.get('Range')
  if range_header:
   match=re.fullmatch(r'bytes=(\d*)-(\d*)',range_header)
   if not match or not any(match.groups()):return self.reply(416,{'error':'Invalid range'})
   start=int(match[1]) if match[1] else max(0,size-int(match[2]))
   end=min(end,int(match[2])) if match[1] and match[2] else end
   if start>=size or start>end:return self.reply(416,{'error':'Invalid range'})
   status=206
  self.send_response(status)
  self.send_header('Cache-Control','private, max-age=3600')
  self.send_header('Content-Type',mimetypes.guess_type(file.name)[0] or 'application/octet-stream')
  self.send_header('Content-Length',str(max(0,end-start+1)))
  self.send_header('Accept-Ranges','bytes')
  if status==206:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
  self.end_headers()
  if head:return
  try:
   with file.open('rb') as src:
    src.seek(start);remaining=end-start+1
    while remaining>0:
     block=src.read(min(65536,remaining))
     if not block:break
     self.wfile.write(block);remaining-=len(block)
  except (BrokenPipeError,ConnectionResetError):pass
 def do_HEAD(self):
  if self.path.startswith('/hosted/file/'):return self.hosted_get(True)
  self.send_response(405);self.end_headers()
 def do_GET(self):
  if self.path.startswith('/hosted/'):return self.hosted_get()
  expire()
  if self.path in ('/','/healthz'):return self.reply(200,{'service':'ballance-importer','ready':bool(EXPECTED and SIZE)})
  if self.headers.get('Origin')!=ORIGIN:return self.reply(403,{'error':'Origin not permitted'})
  job,parts=self.get_job()
  if not job:return self.reply(404,{'error':'Sesja wygasła lub nie istnieje'})
  if len(parts)==3:
   with LOCK:
    data={k:job[k] for k in ('state','progress')}
    if job['state']=='ready':data['files']=job['files']
   return self.reply(200,data)
  if len(parts)>4 and parts[3]=='file' and job['state']=='ready':
   pack=(job['dir']/'pack').resolve()
   file=(pack/unquote('/'.join(parts[4:]))).resolve()
   if not file.is_relative_to(pack) or not file.is_file():return self.reply(404,{'error':'File not found'})
   self.send_response(200);self.headers_common()
   self.send_header('Content-Type',mimetypes.guess_type(file.name)[0] or 'application/octet-stream')
   self.send_header('Content-Length',str(file.stat().st_size));self.end_headers()
   try:
    with file.open('rb') as src:shutil.copyfileobj(src,self.wfile,65536)
   except (BrokenPipeError,ConnectionResetError):pass
   return
  self.reply(404,{'error':'Not found'})
 def do_DELETE(self):
  if self.headers.get('Origin')!=ORIGIN:return self.reply(403,{'error':'Origin not permitted'})
  job,parts=self.get_job()
  if not job:return self.reply(404,{'error':'Not found'})
  if len(parts)!=3 or job['state'] not in ('ready','error'):return self.reply(409,{'error':'Job running'})
  clean(job);self.reply(200,{'ok':True})
def janitor():
 while True:
  time.sleep(60);expire()
threading.Thread(target=janitor,daemon=True).start()
ThreadingHTTPServer(('0.0.0.0',int(os.getenv('PORT','10000'))),Handler).serve_forever()
