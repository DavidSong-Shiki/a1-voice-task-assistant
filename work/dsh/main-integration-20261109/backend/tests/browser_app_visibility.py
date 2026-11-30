"""Opt-in browser bridge for ITEM 17 app visibility (synthetic data only).

Run explicitly with pytest -s; stop through POST /__stop.  The bridge serves the
built admin center and forwards the browser's own session/CSRF cookies to the
local FastAPI test client.  DingTalk is replaced by the visibility_fake fixture;
no external transport is touched.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, unquote
import json
import mimetypes
import threading
from uuid import uuid4

from sqlalchemy import delete

from test_admin_center import admin, ok  # noqa: F401
from test_admin_delegate_grant import enable, prepare_real_directory
from test_personal_pilot import pilot  # noqa: F401
from app_visibility_fake import visibility_fake  # noqa: F401

A = '/api/v1/admin'
PORT = 5337


def _cookie_headers(client):
    """Serialize test-client cookies, keeping the CSRF cookie readable by the browser."""
    headers = []
    for name, value in client.cookies.items():
        flags = '; Path=/; Secure; SameSite=Lax'
        if name != '__Host-a1_personal_csrf':
            flags += '; HttpOnly'
        headers.append(f'{name}={value}{flags}')
    return headers


def test_app_visibility_bridge(admin, visibility_fake):  # noqa: F811
    """Serve an opt-in admin preview with selectable mock visibility synchronization scenarios."""
    from app import demo_mvp as m
    from app.delegate_grant import KIND
    from app.models import Record, Session
    from app.service import unpack

    pilot, client = admin
    ids = prepare_real_directory(pilot)
    for name in ('peer1', 'peer2', 'peer3'):
        enable(client, ids[name])

    root = Path(__file__).resolve().parents[4] / 'admin-center-return-20261109' / 'dist'
    assert root.is_dir(), root
    lock = threading.RLock()
    events = []
    scenario = {'name': 'grant'}

    def clear():
        """Remove synthetic grants and restore the mock provider to its owner-only scope."""
        with Session() as db:
            db.execute(delete(Record).where(Record.kind == KIND))
            db.commit()
        visibility_fake.scope = {
            'users': [pilot.cfg['owner_user_id']],
            'departments': [101],
            'is_hidden': False,
        }
        visibility_fake.set_calls.clear()
        visibility_fake.fail_token = False
        visibility_fake.fail_read = False
        visibility_fake.fail_write = False
        visibility_fake.fail_verify = False
        visibility_fake.verified = False

    def seed(name):
        """Prepare grant, revoke, or pending-sync state using the real local admin endpoints."""
        clear()
        if name not in ('revoke', 'pending'):
            return
        granted = ok(client.post(
            A + '/members/' + ids['peer1'] + '/delegate/grant',
            json={'version': 0, 'idempotency_key': uuid4().hex}))
        if name != 'pending':
            return
        visibility_fake.fail_write = True
        revoked = ok(client.post(
            A + '/members/' + ids['peer1'] + '/delegate/revoke',
            json={'version': granted['item']['delegate_version'],
                  'idempotency_key': uuid4().hex, 'handover_mode': 'keep'}))
        assert revoked['visibility']['state'] == 'pending', revoked
        visibility_fake.fail_write = False

    class Handler(BaseHTTPRequestHandler):
        """Serve built preview assets and forward requests to the isolated test application."""
        def log_message(self, *_):
            """Suppress the HTTP server access log for this synthetic preview."""
            pass

        def respond(self, status, body, content_type='application/json', cookies=()):
            """Write a complete uncached response with the supplied body and headers."""
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            for header in cookies:
                self.send_header('Set-Cookie', header)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            """Serve preview assets, evidence, or an API response according to the request path."""
            parsed = urlsplit(self.path)
            path = parsed.path
            if path == '/__evidence':
                with lock:
                    rows = []
                    with Session() as db:
                        for row in db.query(Record).filter(Record.kind == KIND).all():
                            value = unpack(row)
                            rows.append({'slot': value.get('slot'), 'enabled': value.get('enabled'),
                                         'pending': value.get('visibility_pending') is True,
                                         'version': row.version})
                    self.respond(200, json.dumps({
                        'requests': events, 'scenario': scenario['name'], 'grants': rows,
                        'visible_users': len(visibility_fake.scope['users']),
                        'set_calls': len(visibility_fake.set_calls),
                        'synthetic_identity_and_provider': True,
                        'external_transport': 'forbidden'}).encode())
                return
            if path == '/__scenario':
                name = parse_qs(parsed.query).get('name', ['grant'])[0]
                if name not in ('grant', 'revoke', 'pending'):
                    self.respond(400, b'{"error":"unknown scenario"}')
                    return
                with lock:
                    seed(name)
                    scenario['name'] = name
                    events.clear()
                self.respond(200, json.dumps({'scenario': name}).encode())
                return
            if path.startswith('/api/'):
                self.api()
                return
            relative = unquote(path).removeprefix('/leader/').removeprefix('/employee/').removeprefix('/admin/').lstrip('/')
            target = (root / relative).resolve()
            # Resolve before containment checking so encoded traversal cannot escape the build root.
            if not target.is_relative_to(root.resolve()):
                self.respond(403, b'{}')
                return
            if not target.is_file():
                target = root / 'index.html'
            self.respond(200, target.read_bytes(),
                         mimetypes.guess_type(target.name)[0] or 'application/octet-stream',
                         _cookie_headers(client) if path in ('/admin', '/admin/') else ())

        def do_POST(self):
            """Handle preview controls or forward a POST request to the test application."""
            path = urlsplit(self.path).path
            if path == '/__stop':
                self.respond(200, b'{"stopped":true}')
                # Shutdown must run outside the serving thread to avoid waiting on itself.
                threading.Thread(target=server.shutdown, daemon=True).start()
                return
            self.api()

        def do_PATCH(self):
            """Forward a PATCH request to the isolated test application."""
            self.api()

        def do_DELETE(self):
            """Forward a DELETE request to the isolated test application."""
            self.api()

        def api(self):
            """Forward an API request under the shared client lock and record its response status."""
            if not self.path.startswith('/api/'):
                self.respond(404, b'{}')
                return
            body = self.rfile.read(int(self.headers.get('Content-Length', '0')))
            headers = {'Content-Type': self.headers.get('Content-Type', 'application/json')}
            # Use the browser's actual session and CSRF pair so authorization failures remain observable.
            if self.headers.get('Cookie'):
                headers['Cookie'] = self.headers['Cookie']
            if self.headers.get('X-CSRF-Token'):
                headers['X-CSRF-Token'] = self.headers['X-CSRF-Token']
            # Serialize use of the shared test client and its mutable session cookies.
            with lock:
                response = client.request(self.command, self.path, content=body or None, headers=headers)
                events.append({'method': self.command, 'path': self.path, 'status': response.status_code})
            self.respond(response.status_code, response.content,
                         response.headers.get('content-type', 'application/json'))

    server = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    print('SYNTHETIC_ADMIN_VISIBILITY_BRIDGE http://127.0.0.1:%d/admin/' % PORT, flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
