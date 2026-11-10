"""Opt-in browser bridge: real local FastAPI/SQLite, synthetic login and model.

Run explicitly with pytest -s; stop through POST /__stop. Never production.
External HTTP transports are disabled by the personal-pilot fixture.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import mimetypes
import threading
from urllib.parse import urlsplit, unquote

from test_personal_pilot import pilot
from test_employee_owner import employee


def test_browser_bridge(employee, tmp_path):
    pilot=employee['pilot']
    from app import demo_mvp as m
    from app.models import Record, Session
    from app.service import unpack
    for title in ('检查机房设备并提交巡检记录','整理本周项目报告','核对设备检修清单'):
        task=employee['seed']()
        with Session() as db:
            row=db.get(Record,task['id']);value=unpack(row)
            value.update(title=title,created_by={'id':'preview-leader','name':'演示负责人'})
            m._cas(db,row,row.version,value);db.commit()
    lab = {'c':employee['c'],'calls':[]}
    client = lab['c']
    root = Path(__file__).resolve().parents[2] / 'frontend' / 'dist'
    assert root.is_dir(), root
    lock = threading.Lock()
    events = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def respond(self, status, body, content_type='application/json'):
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlsplit(self.path).path
            if path == '/__evidence':
                self.respond(200, json.dumps({'requests': events, 'model_calls': len(lab['calls']),
                    'synthetic_identity_and_provider': True, 'external_transport': 'forbidden'}).encode())
                return
            if path.startswith('/api/'):
                self.api()
                return
            relative = unquote(path).removeprefix('/leader/').removeprefix('/employee/').lstrip('/')
            target = (root / relative).resolve()
            if not target.is_relative_to(root.resolve()):
                self.respond(403, b'{}')
                return
            if not target.is_file():
                target = root / 'index.html'
            self.respond(200, target.read_bytes(), mimetypes.guess_type(target.name)[0] or 'application/octet-stream')

        def do_POST(self):
            if self.path == '/__stop':
                self.respond(200, b'{"stopped":true}')
                threading.Thread(target=server.shutdown, daemon=True).start()
                return
            self.api()

        def do_PATCH(self):
            self.api()

        def do_DELETE(self):
            self.api()

        def api(self):
            if not self.path.startswith('/api/'):
                self.respond(404, b'{}')
                return
            body = self.rfile.read(int(self.headers.get('Content-Length', '0')))
            headers = {'Content-Type': self.headers.get('Content-Type', 'application/json')}
            with lock:
                response = client.request(self.command, self.path, content=body or None, headers=headers)
                events.append({'method': self.command, 'path': self.path, 'status': response.status_code})
            self.respond(response.status_code, response.content, response.headers.get('content-type', 'application/json'))

    server = ThreadingHTTPServer(('127.0.0.1', 5332), Handler)
    print('SYNTHETIC_BROWSER_BRIDGE http://127.0.0.1:5332/leader/', flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
