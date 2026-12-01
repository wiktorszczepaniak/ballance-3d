"""Ephemeral one-user conversion service. No original asset is committed or publicly listed."""
import hashlib
import hmac
import json
import mimetypes
import os
import pathlib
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
    if line.startswith('STEP '):update(job,progress=line)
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
 except Exception as e:
  shutil.rmtree(job['dir'],ignore_errors=True)
  update(job,state='error',progress=str(e)[:1800],finished=time.time())
 finally:
  try:subprocess.run(['wineserver','-k'],timeout=10,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  except Exception:pass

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
 def do_GET(self):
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
