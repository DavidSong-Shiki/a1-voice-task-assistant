"""Browser against the real application handlers with isolated fixture identity."""
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from pathlib import Path
from threading import Thread,Lock
import json,subprocess,mimetypes
from test_personal_pilot import pilot
from test_employee_owner import employee
from test_unified_workbench import request


def test_robot_link_browser(employee,tmp_path):
 root=Path(__file__).resolve().parents[4]
 frontend=root/'work/leader-v2-robot-microapp-link-20261109'
 c=employee['c'];task=employee['seed']();report=request(employee);confirmation=request(employee,kind='confirmation');legacy=request(employee,kind='confirmation',schema='free_text.v1')
 lock=Lock()
 class Handler(BaseHTTPRequestHandler):
  def log_message(self,*a):pass
  def handle_request(self):
   if self.path.startswith('/api/'):
    body=self.rfile.read(int(self.headers.get('Content-Length','0')))
    headers={k:v for k,v in self.headers.items() if k.lower() in ('content-type','x-a1-filename')}
    with lock:r=c.request(self.command,self.path,content=body,headers=headers)
    self.send_response(r.status_code)
    for k,v in r.headers.items():
     if k.lower() in ('content-type','content-disposition'):self.send_header(k,v)
    data=r.content
   else:
    pathname=self.path.split('?')[0]
    if pathname.startswith('/employee/') and pathname!='/employee/':self.send_error(404);return
    name=pathname.removeprefix('/leader/').removeprefix('/employee/')
    file=frontend/'dist'/('index.html' if not name else name)
    if not file.is_file():self.send_error(404);return
    data=file.read_bytes();self.send_response(200);self.send_header('Content-Type',mimetypes.guess_type(str(file))[0] or 'application/octet-stream')
   self.send_header('Content-Length',str(len(data)));self.end_headers()
   try:self.wfile.write(data)
   except (BrokenPipeError,ConnectionResetError):pass
  do_GET=do_POST=do_PUT=do_DELETE=handle_request
 server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
 try:
  result=subprocess.run(['node',str(root/'outputs/acceptance/robot-microapp-link-20261109/browser.mjs'),f'http://127.0.0.1:{server.server_port}',task['id'],report['id'],confirmation['id'],legacy['id']],capture_output=True,text=True,timeout=100)
  assert result.returncode==0,result.stdout+'\n'+result.stderr
 finally:server.shutdown();server.server_close()
