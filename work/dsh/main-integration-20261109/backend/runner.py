"""Standalone local trial launcher. Never imports the repository's app package."""
import argparse
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import socket
import sys
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
from tools.state_cli import validate_state,validate_db,prepare,safe_path,StateError
from tools.database_gate import database_owner


def install_guard(*,container=False,port=8080):
 def local(host):
  if host=='localhost':return True
  try:return ipaddress.ip_address(str(host)).is_loopback
  except ValueError:return False
 original_connect=socket.socket.connect;original_ex=socket.socket.connect_ex
 original_bind=socket.socket.bind;original_sendto=socket.socket.sendto
 original_sendmsg=getattr(socket.socket,'sendmsg',None);original_resolve=socket.getaddrinfo
 def valid(sock,address):return sock.family==socket.AF_UNIX or isinstance(address,tuple) and local(address[0])
 def connect(sock,address):
  if not valid(sock,address):raise PermissionError('TRIAL_NETWORK_BLOCKED')
  return original_connect(sock,address)
 def connect_ex(sock,address):
  if not valid(sock,address):raise PermissionError('TRIAL_NETWORK_BLOCKED')
  return original_ex(sock,address)
 def bind(sock,address):
  if not valid(sock,address) and not (container and isinstance(address,tuple) and address[0]=='0.0.0.0' and address[1]==port):raise PermissionError('TRIAL_BIND_BLOCKED')
  return original_bind(sock,address)
 def sendto(sock,data,*args):
  if not args or not valid(sock,args[-1]):raise PermissionError('TRIAL_NETWORK_BLOCKED')
  return original_sendto(sock,data,*args)
 def sendmsg(sock,buffers,ancdata=(),flags=0,address=None):
  if address is not None and not valid(sock,address):raise PermissionError('TRIAL_NETWORK_BLOCKED')
  if address is None:return original_sendmsg(sock,buffers,ancdata,flags)
  return original_sendmsg(sock,buffers,ancdata,flags,address)
 def resolve(host,*args,**kw):
  if not local(host) and not (container and host=='0.0.0.0'):raise PermissionError('TRIAL_DNS_BLOCKED')
  return original_resolve(host,*args,**kw)
 def hostname(host):
  if not local(host):raise PermissionError('TRIAL_DNS_BLOCKED')
  return '127.0.0.1' if host=='localhost' else host
 def nameinfo(address,flags):
  if not isinstance(address,tuple) or not local(address[0]):raise PermissionError('TRIAL_DNS_BLOCKED')
  return ('localhost',str(address[1]))
 socket.socket.connect=connect;socket.socket.connect_ex=connect_ex;socket.socket.bind=bind
 socket.socket.sendto=sendto
 if original_sendmsg:socket.socket.sendmsg=sendmsg
 socket.getaddrinfo=resolve;socket.gethostbyname=hostname
 socket.gethostbyname_ex=lambda host:(host,[],[hostname(host)])
 socket.getnameinfo=nameinfo
 def reverse(host):return (hostname(host),[],[hostname(host)])
 socket.gethostbyaddr=reverse
 import httpx
 def deny(*args,**kwargs):raise PermissionError('TRIAL_REAL_HTTP_BLOCKED')
 async def deny_async(*args,**kwargs):raise PermissionError('TRIAL_REAL_HTTP_BLOCKED')
 httpx.HTTPTransport.handle_request=deny;httpx.AsyncHTTPTransport.handle_async_request=deny_async


def configure(path,origins):
 if any(x=='app' or x.startswith('app.') for x in sys.modules):raise StateError('TRIAL_REQUIRES_FRESH_PROCESS')
 root,state=validate_state(path)
 database=safe_path(root/'data/trial.sqlite3')
 validate_db(database,instance_id=state['instance_id'])
 allowed=[]
 for origin in origins:
  value=urlsplit(origin)
  if value.scheme!='http' or value.hostname not in {'127.0.0.1','localhost'} or value.username is not None or value.password is not None or value.path or value.query or value.fragment or value.port is None:
   raise StateError('INVALID_LOCAL_ORIGIN')
  if origin!=f'http://{value.hostname}:{value.port}':raise StateError('INVALID_LOCAL_ORIGIN')
  allowed.append(origin)
 if not allowed:raise StateError('ORIGIN_REQUIRED')
 for key in list(os.environ):
  if key.startswith(('A1_','DEEPSEEK_','PG','DWS_','TRIAL_')) or any(x in key.upper() for x in ['SECRET','TOKEN','PASSWORD','API_KEY']) or key.upper() in {'HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','NO_PROXY','PYTHONPATH','PYTHONHOME'}:os.environ.pop(key,None)
 os.environ.update(TRIAL_STATE_DIR=str(root),TRIAL_DATABASE_PATH=str(database),TRIAL_INSTANCE_ID=state['instance_id'],TRIAL_ALLOWED_ORIGINS=','.join(allowed),TRIAL_SECURE_COOKIES='false')
 sys.path.insert(0,str(ROOT/'src'))
 return root,state,allowed


def build(state,origins):
 from app.demo_mvp import build_app
 import app
 if Path(app.__file__).resolve()!=ROOT/'src/app/__init__.py':raise StateError('WRONG_APP_PACKAGE')
 application=build_app(instance_id=state['instance_id'])
 from fastapi.responses import JSONResponse
 hosts={urlsplit(x).netloc for x in origins}
 @application.middleware('http')
 async def boundary(request,call_next):
  if request.headers.get('host') not in hosts:return JSONResponse({'error':{'code':'HOST_REJECTED'}},status_code=403)
  origin=request.headers.get('origin')
  if origin is not None and origin not in origins:return JSONResponse({'error':{'code':'ORIGIN_REJECTED'}},status_code=403)
  if request.method not in {'GET','HEAD','OPTIONS'} and request.headers.get('sec-fetch-site')=='cross-site':return JSONResponse({'error':{'code':'ORIGIN_REJECTED'}},status_code=403)
  return await call_next(request)
 return application


def main():
 parser=argparse.ArgumentParser(description='Isolated password-login local trial; no external services')
 parser.add_argument('--state-dir',required=True);parser.add_argument('--port',type=int,default=8101)
 parser.add_argument('--container',action='store_true');parser.add_argument('--allowed-origin',action='append',default=[])
 parser.add_argument('--prepare-only',action='store_true')
 args=parser.parse_args();descriptor=None;owner=None
 if not 1024<=args.port<=65535:parser.error('unprivileged port required')
 try:
  if args.container and os.geteuid()==0:raise StateError('NON_ROOT_CONTAINER_REQUIRED')
  if args.prepare_only:
   prepare(args.state_dir);print(json.dumps({'state':'prepared','accounts_initialized':False}));return
  origins=args.allowed_origin or [f'http://127.0.0.1:{args.port}',f'http://localhost:{args.port}']
  candidate=database_owner(args.state_dir);candidate.__enter__();owner=candidate
  root,state,origins=configure(args.state_dir,origins)
  lock=safe_path(root/'data/instance.lock');descriptor=os.open(lock,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
  try:fcntl.flock(descriptor,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except OSError:raise StateError('INSTANCE_ALREADY_RUNNING') from None
  install_guard(container=args.container,port=args.port)
  application=build(state,origins)
  import uvicorn
  print(json.dumps({'state':'local_trial_ready','instance_id':state['instance_id'],'local_only':True}),flush=True)
  uvicorn.run(application,host='0.0.0.0' if args.container else '127.0.0.1',port=args.port,proxy_headers=False,access_log=False,log_level='warning',timeout_graceful_shutdown=10)
 except Exception:
  print(json.dumps({'state':'blocked','code':'TRIAL_STARTUP_REJECTED'}),flush=True);raise SystemExit(2) from None
 finally:
  if descriptor is not None:os.close(descriptor)
  if owner is not None:owner.__exit__(None,None,None)
if __name__=='__main__':main()
