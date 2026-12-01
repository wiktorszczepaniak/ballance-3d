"""Read only Ballance asset types from the supplied archive using libarchive."""
import ctypes as C
import ctypes.util
import pathlib
import os

L=C.CDLL(ctypes.util.find_library('archive'))
P=C.c_void_p
for n, restype, argtypes in [
 ('archive_read_new',P,[]),('archive_read_support_filter_all',C.c_int,[P]),
 ('archive_read_support_format_all',C.c_int,[P]),
 ('archive_read_open_filename',C.c_int,[P,C.c_char_p,C.c_size_t]),
 ('archive_read_next_header',C.c_int,[P,C.POINTER(P)]),
 ('archive_entry_pathname',C.c_char_p,[P]),('archive_entry_size',C.c_longlong,[P]),
 ('archive_entry_filetype',C.c_uint,[P]),('archive_entry_symlink',C.c_char_p,[P]),
 ('archive_entry_hardlink',C.c_char_p,[P]),('archive_read_data',C.c_ssize_t,[P,P,C.c_size_t]),
 ('archive_read_data_skip',C.c_int,[P]),('archive_read_free',C.c_int,[P]),
 ('archive_error_string',C.c_char_p,[P])]:
 f=getattr(L,n);f.restype=restype;f.argtypes=argtypes

def entries(src, callback):
 a=L.archive_read_new(); e=P()
 try:
  L.archive_read_support_filter_all(a);L.archive_read_support_format_all(a)
  if L.archive_read_open_filename(a,os.fsencode(src),65536)<0:raise ValueError(L.archive_error_string(a))
  while True:
   rc=L.archive_read_next_header(a,C.byref(e))
   if rc==1:break
   if rc<0:raise ValueError(L.archive_error_string(a))
   raw=L.archive_entry_pathname(e).decode('utf-8','surrogateescape').replace('\\','/')
   path=pathlib.PurePosixPath(raw)
   if path.is_absolute() or '..' in path.parts or any(':' in p for p in path.parts):raise ValueError('Unsafe archive path')
   if L.archive_entry_filetype(e)==0o100000 and not L.archive_entry_symlink(e) and not L.archive_entry_hardlink(e):
    callback(a,path,L.archive_entry_size(e))
   L.archive_read_data_skip(a)
 finally:L.archive_read_free(a)

def extract(src,dest):
 roots=[]
 entries(src,lambda a,p,s:roots.append(p.parent) if p.name.lower()=='base.cmo' else None)
 if len(roots)!=1:raise ValueError('Expected exactly one Ballance installation')
 root=roots[0];total=0;count=0;buf=C.create_string_buffer(65536);seen=set()
 def extract_one(a,p,size):
  nonlocal total,count
  if not p.is_relative_to(root):return
  rel=p.relative_to(root);parts=rel.parts
  if not parts:return
  if len(parts)==1 and parts[0].lower() not in ('base.cmo','database.tdb'):return
  if len(parts)>1 and parts[0].lower() not in ('3d entities','3d_entities','textures','sounds','text'):return
  if rel.suffix.lower() not in ('.nmo','.cmo','.tdb','.tga','.bmp','.avi','.wav','.txt'):return
  key=str(rel).lower()
  if key in seen:raise ValueError('Duplicate file')
  seen.add(key);total+=size;count+=1
  if size<0 or total>400*1024**2 or count>3000:raise ValueError('Archive too large')
  target=dest.joinpath(*parts);target.parent.mkdir(parents=True,exist_ok=True)
  written=0
  with target.open('xb') as f:
   while True:
    n=L.archive_read_data(a,buf,len(buf))
    if n==0:break
    if n<0:raise ValueError(L.archive_error_string(a))
    written+=n
    if written>size:raise ValueError('Invalid entry size')
    f.write(buf.raw[:n])
  if written!=size:raise ValueError('Truncated file')
 entries(src,extract_one)
 if not (dest/'base.cmo').is_file():raise ValueError('Missing base.cmo')
 return count,total
