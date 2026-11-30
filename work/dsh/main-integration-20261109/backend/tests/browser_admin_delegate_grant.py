"""Opt-in browser bridge for ITEM 16 delegate grant (synthetic data only).

Run explicitly with pytest -s; stop through POST /__stop.  The bridge serves the
built admin center and forwards the browser's own session/CSRF cookies to the
real local FastAPI test client, so the grant/revoke flows exercise the actual
endpoints.  External transports remain disabled by the personal-pilot fixture.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import mimetypes
import threading
from urllib.parse import urlsplit, unquote
from uuid import uuid4

from sqlalchemy import select

from test_admin_center import admin, ok  # noqa: F401
from test_admin_delegate_grant import enable, prepare_real_directory
from test_personal_pilot import pilot  # noqa: F401

A = '/api/v1/admin'


def _cookie_headers(client):
    """Serialize test-client cookies, keeping the CSRF cookie readable by the browser."""
    headers = []
    for name, value in client.cookies.items():
        flags = '; Path=/; Secure; SameSite=Lax'
        if name != '__Host-a1_personal_csrf':
            flags += '; HttpOnly'
        headers.append(f'{name}={value}{flags}')
    return headers


def test_admin_delegate_grant_bridge(admin):  # noqa: F811
    """Serve an opt-in grant preview with one active and one revoked delegate slot."""
    from app import demo_mvp as m
    from app.delegate_grant import KIND, key as grant_key
    from app.models import Record, Session
    from app.service import unpack

    pilot, client = admin
    ids = prepare_real_directory(pilot)
    for name in ('peer1', 'peer2', 'peer3'):
        enable(client, ids[name])
    first = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/grant',
                           json={'version': 0, 'idempotency_key': uuid4().hex}))
    second = ok(client.post(A + '/members/' + ids['peer2'] + '/delegate/grant',
                            json={'version': 0, 'idempotency_key': uuid4().hex}))
    ok(client.post(A + '/members/' + ids['peer2'] + '/delegate/revoke',
                   json={'version': second['item']['delegate_version'],
                         'idempotency_key': uuid4().hex, 'handover_mode': 'keep'}))
    assert first['slot'] == 1 and second['slot'] == 2

    root = Path(__file__).resolve().parents[4] / 'admin-center-return-20261109' / 'dist'
    assert root.is_dir(), root
    lock = threading.Lock()
    events = []

    def reset_delegate():
        """Restore the two synthetic slots to their initial enabled states."""
        with Session() as db:
            for slot, enabled in ((1, True), (2, False)):
                row = db.scalar(select(Record).where(Record.kind == KIND,
                                                     Record.dedup == grant_key(pilot.cfg, slot)))
                assert row is not None, slot
                value = unpack(row)
                value['enabled'] = enabled
                value['review_ref'] = 'synthetic:item16-browser-reset'
                m._cas(db, row, row.version, value)
            db.commit()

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
            path = urlsplit(self.path).path
            if path == '/__evidence':
                self.respond(200, json.dumps({'requests': events, 'synthetic_identity_and_provider': True,
                                              'external_transport': 'forbidden'}).encode())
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
            self.respond(200, target.read_bytes(), mimetypes.guess_type(target.name)[0] or 'application/octet-stream',
                         _cookie_headers(client) if path in ('/admin', '/admin/') else ())

        def do_POST(self):
            """Handle preview controls or forward a POST request to the test application."""
            path = urlsplit(self.path).path
            if path == '/__stop':
                self.respond(200, b'{"stopped":true}')
                # Shutdown must run outside the serving thread to avoid waiting on itself.
                threading.Thread(target=server.shutdown, daemon=True).start()
                return
            if path == '/__reset':
                reset_delegate()
                self.respond(200, b'{"reset":true}')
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

    server = ThreadingHTTPServer(('127.0.0.1', 5335), Handler)
    print('SYNTHETIC_ADMIN_GRANT_BRIDGE http://127.0.0.1:5335/admin/', flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
