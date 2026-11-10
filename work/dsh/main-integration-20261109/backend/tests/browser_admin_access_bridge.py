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
from test_text_dispatch import setup_text


def test_admin_access_bridge(pilot, tmp_path):
    from test_admin_center import grant
    from test_admin_policy_gate import prepare_directory
    from app.delegate_grant import KIND, key, actor_id
    from app.models import Session
    from app import demo_mvp as m
    grant(pilot)
    prepare_directory(pilot, [(pilot.cfg['owner_user_id'], '合成本人'), ('peer1','合成甲'), ('peer2','合成乙')]+[(f'user{i}',f'合成员工{i}') for i in range(12)])
    with Session() as db:
        for slot,native in enumerate(('peer1','peer2'),1):
            m._new(db,KIND,{'enabled':True,'actor_id':actor_id(pilot.cfg['organization_id'],native),'name':native},key(pilot.cfg,slot))
        db.commit()
    lab = {'c': pilot.login()[0], 'calls': []}
    client = lab['c']
    root = Path(__file__).resolve().parents[4] / 'admin-center-return-20261109' / 'dist'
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
            relative = unquote(path).removeprefix('/leader/').removeprefix('/employee/').removeprefix('/admin/').lstrip('/')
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

    server = ThreadingHTTPServer(('127.0.0.1', 5333), Handler)
    print('SYNTHETIC_BROWSER_BRIDGE http://127.0.0.1:5333/leader/', flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
