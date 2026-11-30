"""Test robot links in a browser against real handlers with isolated fixture identity.
Synthetic employee tasks and requests pass through a loopback proxy to an authenticated ASGI client.
Serialize shared-client access and always shut down the local server.
"""
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from pathlib import Path
from threading import Thread,Lock
import os,subprocess
from test_personal_pilot import pilot
from test_employee_owner import employee
from test_unified_workbench import request


def test_robot_link_browser(employee,tmp_path):
 """Open synthetic robot-linked task and request variants through real handlers in a browser."""
 root=Path(__file__).resolve().parents[2]
 frontend=root/'frontend'
 c=employee['c'];task=employee['seed']();report=request(employee);confirmation=request(employee,kind='confirmation');legacy=request(employee,kind='confirmation',schema='free_text.v1')
 lock=Lock()
 class Handler(BaseHTTPRequestHandler):
  """Proxy loopback browser requests to the shared authenticated synthetic ASGI client."""
  def log_message(self,*a):
   """Suppress default HTTP request logging in the fixture proxy."""
   pass
  def handle_request(self):
   """Forward bytes under the client lock and return selected headers and response content."""
   body=self.rfile.read(int(self.headers.get('Content-Length','0')))
   headers={k:v for k,v in self.headers.items() if k.lower() in ('content-type','x-a1-filename')}
   # The threaded proxy shares one authenticated fixture client, so calls must be serialized.
   with lock:r=c.request(self.command,self.path,content=body,headers=headers,follow_redirects=False)
   self.send_response(r.status_code)
   for k,v in r.headers.items():
    if k.lower() in ('content-type','content-disposition','location','cache-control'):self.send_header(k,v)
   data=r.content
   self.send_header('Content-Length',str(len(data)));self.end_headers()
   try:self.wfile.write(data)
   except (BrokenPipeError,ConnectionResetError):pass
  do_GET=do_POST=do_PUT=do_DELETE=handle_request
 server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
 try:
  result=subprocess.run(['node',str(frontend/'checks/robot-link.mjs'),f'http://127.0.0.1:{server.server_port}',task['id'],report['id'],confirmation['id'],legacy['id']],capture_output=True,text=True,timeout=100,env=os.environ.copy())
  assert result.returncode==0,result.stdout+'\n'+result.stderr
 finally:server.shutdown();server.server_close()
