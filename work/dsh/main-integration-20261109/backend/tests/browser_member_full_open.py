"""Synthetic browser bridge for the full-open member workspace and admin center.

Run explicitly with pytest -s; stop through POST /__stop. It serves the built
workbench and admin-center dists, proxies /api to in-process TestClients, and
switches between a member and the owner. No external transport is used.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit
import json
import mimetypes
import threading
from uuid import uuid4

from test_personal_pilot import pilot


def test_member_full_open_bridge(pilot):
    """Serve an opt-in member/admin preview with role switching and seeded task lifecycle states."""
    from test_admin_center import grant as enable_admin
    from test_admin_delegate_grant import prepare_real_directory
    from test_leader_console import ok

    people = [
        (pilot.cfg['owner_user_id'], '合成本人'),
        ('MEMBER-A', '合成成员甲'),
        ('MEMBER-B', '合成成员乙'),
        ('MEMBER-C', '合成成员丙'),
        ('MEMBER-D', '合成成员丁'),
        ('MEMBER-E', '合成成员戊'),
        ('MEMBER-F', '合成成员己'),
        ('MEMBER-G', '合成成员庚'),
    ]
    ids = prepare_real_directory(pilot, people)
    enable_admin(pilot)

    def login_as(native):
        """Create a logged-in test client for the selected synthetic native identity."""
        pilot.identity = {'organization_id': pilot.cfg['organization_id'], 'user_id': native}
        client, response = pilot.login()
        assert response.status_code == 200, response.text
        return client

    owner = login_as(pilot.cfg['owner_user_id'])
    member = login_as('MEMBER-A')
    peer_b = login_as('MEMBER-B')
    pilot.identity = {'organization_id': pilot.cfg['organization_id'],
                      'user_id': pilot.cfg['owner_user_id']}

    # One member is explicitly stopped so the admin table shows both states.
    stopped = ids['MEMBER-C']
    ok(owner.patch('/api/v1/admin/members/' + stopped, json={'version': 0, 'enabled': False}))

    def assign(client, assignee, title, due=None):
        """Create a task using current directory revisions and return its resource identifier."""
        people_result = ok(client.get('/api/v1/leader/employees?page_size=100'))
        body = {'idempotency_key': uuid4().hex, 'title': title,
                'assignee_id': assignee, 'no_due': due is None,
                **{k: people_result[k] for k in ('roster_revision', 'authorization_revision')}}
        if due:
            body['due_at'] = due
        response = ok(client.post('/api/v1/leader/assignments', json=body))
        return response['resource_id']

    first = assign(owner, ids['MEMBER-A'], '核对门店巡检照片', '2026-11-19T18:00:00+08:00')
    assign(owner, ids['MEMBER-A'], '提交本周客户回访清单')
    assign(peer_b, ids['MEMBER-A'], '确认周五培训场地')
    assign(member, ids['MEMBER-B'], '汇总项目周报', '2026-11-21T18:00:00+08:00')
    assign(member, ids['MEMBER-A'], '更新个人工作安排')
    review_task = assign(member, ids['MEMBER-A'], '验收演示：月度报表')

    # A has acknowledged and started one incoming task.
    incoming = ok(member.get('/api/v1/employee/tasks?limit=50'))
    item = next(value for value in incoming['items'] if value['id'] == first)
    key = uuid4().hex
    ok(member.post('/api/v1/employee/tasks/' + first + '/ack',
                   json={'idempotency_key': key, 'version': item['version']}))
    current = ok(member.get('/api/v1/employee/tasks/' + first))
    ok(member.post('/api/v1/employee/tasks/' + first + '/progress', json={
        'idempotency_key': uuid4().hex, 'version': current['version'],
        'content': '照片已核对 12 家，剩余 3 家下午补齐。', 'progress_percent': 45}))

    # A task created and submitted by the same member, used to capture the
    # creator-side 验收处理 sheet that full open now enables.
    review_item = ok(member.get('/api/v1/employee/tasks/' + review_task))
    ok(member.post('/api/v1/employee/tasks/' + review_task + '/ack',
                   json={'idempotency_key': uuid4().hex, 'version': review_item['version']}))
    review_item = ok(member.get('/api/v1/employee/tasks/' + review_task))
    ok(member.post('/api/v1/employee/tasks/' + review_task + '/progress', json={
        'idempotency_key': uuid4().hex, 'version': review_item['version'],
        'content': '月度报表已核对完成，等待验收。', 'progress_percent': 100,
        'artifact': '合成月度报表.pdf', 'submit_for_acceptance': True}))

    clients = {'member': member, 'owner': owner}
    state = {'active': 'member', 'events': [],
             'fixtures': {'member': ids['MEMBER-A'], 'owner': ids[pilot.cfg['owner_user_id']],
                          'peer': ids['MEMBER-B'], 'stopped': stopped, 'first_task': first,
                          'review_task': review_task}}
    lock = threading.Lock()
    frontend = Path(__file__).resolve().parents[2] / 'frontend' / 'dist'
    admin = Path(__file__).resolve().parents[4] / 'admin-center-return-20261109' / 'dist'
    assert frontend.is_dir(), frontend
    assert admin.is_dir(), admin

    class Handler(BaseHTTPRequestHandler):
        """Serve built preview assets and forward requests to the isolated test application."""
        def log_message(self, *_):
            """Suppress the HTTP server access log for this synthetic preview."""
            pass

        def respond(self, status, body, content_type='application/json', extra=None):
            """Write a complete uncached response with the supplied body and headers."""
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def static(self, root, relative):
            """Serve files confined to the selected build directory, with an index fallback."""
            target = (root / unquote(relative).lstrip('/')).resolve()
            # Resolve before containment checking so encoded traversal cannot escape the build root.
            if not target.is_relative_to(root.resolve()):
                self.respond(403, b'{}')
                return
            if not target.is_file():
                target = root / 'index.html'
            self.respond(200, target.read_bytes(),
                         mimetypes.guess_type(target.name)[0] or 'application/octet-stream')

        def do_GET(self):
            """Serve preview assets, evidence, or an API response according to the request path."""
            parsed = urlsplit(self.path)
            path = parsed.path
            if path == '/__health':
                self.respond(200, json.dumps({'ok': True, 'role': state['active']}).encode())
                return
            if path == '/__fixtures':
                self.respond(200, json.dumps(state['fixtures']).encode())
                return
            if path == '/__evidence':
                with lock:
                    payload = {'role': state['active'], 'requests': list(state['events']),
                               'synthetic_identity_and_provider': True,
                               'external_transport': 'forbidden'}
                self.respond(200, json.dumps(payload).encode())
                return
            if path.startswith('/api/'):
                self.api()
                return
            if path.startswith('/admin/'):
                self.static(admin, path.removeprefix('/admin/'))
                return
            if path.startswith('/leader/'):
                self.static(frontend, path.removeprefix('/leader/'))
                return
            if path.startswith('/employee/'):
                self.static(frontend, path.removeprefix('/employee/'))
                return
            self.respond(404, b'{}')

        def do_POST(self):
            """Handle preview controls or forward a POST request to the test application."""
            parsed = urlsplit(self.path)
            if parsed.path == '/__stop':
                self.respond(200, b'{"stopped":true}')
                # Shutdown must run outside the serving thread to avoid waiting on itself.
                threading.Thread(target=server.shutdown, daemon=True).start()
                return
            if parsed.path == '/__role':
                name = (parse_qs(parsed.query).get('name') or [''])[0]
                if name not in clients:
                    self.respond(400, b'{"error":"unknown role"}')
                    return
                state['active'] = name
                self.respond(200, json.dumps({'role': name}).encode())
                return
            if parsed.path.startswith('/api/'):
                self.api()
                return
            self.respond(404, b'{}')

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
            # Serialize use of the shared test client and its mutable session cookies.
            with lock:
                response = clients[state['active']].request(
                    self.command, self.path, content=body or None, headers=headers)
                state['events'].append({'method': self.command, 'path': self.path,
                                        'role': state['active'],
                                        'status': response.status_code})
            extra = {}
            if response.headers.get('location'):
                extra['Location'] = response.headers['location']
            self.respond(response.status_code, response.content,
                         response.headers.get('content-type', 'application/json'), extra)

    server = ThreadingHTTPServer(('127.0.0.1', 5335), Handler)
    print('SYNTHETIC_MEMBER_BRIDGE http://127.0.0.1:5335/leader/', flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
