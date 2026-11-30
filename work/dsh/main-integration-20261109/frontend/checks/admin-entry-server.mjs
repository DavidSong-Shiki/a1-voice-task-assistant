/**
 * Serve built workbench and admin pages with synthetic session and API responses.
 * Used by admin-entry.mjs to exercise capability revocation, failures, and probe races.
 * Keep identities synthetic and bind this fixture server to loopback.
 */
// Isolated fixture server for admin entry + return navigation checks.
// Serves the built leader/admin apps locally and mocks the session contract.
// No production access, no real identities or business data.
import {createServer} from 'node:http';
import {readFile} from 'node:fs/promises';
import {extname, join, resolve, dirname} from 'node:path';
import {fileURLToPath} from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const leaderDist = resolve(here, '../dist');
const adminDist = resolve(here, '../../admin-center-return-20261109/dist');
const port = Number(process.env.PORT || 5310);
const stamp = '2026-11-09T10:00:00+08:00';
const binding = 'a'.repeat(64);
const owner = {id: 'fixture-leader', name: '测试负责人', role: 'leader', department: '测试部门'};
const employee = {id: 'fixture-employee', role: 'employee'};
const features = {};
let sessionCalls = 0;
let mode = process.env.CAPABILITY_MODE || 'allow';

const json = /** Send the fixture response as JSON with the supplied status. */(res, status, value, headers = {}) => {
  res.writeHead(status, {'Content-Type': 'application/json', 'Cache-Control': 'no-store', ...headers});
  res.end(JSON.stringify(value));
};
const cookie = 'Set-Cookie';
const csrf = '__Host-a1_personal_csrf=fixture-csrf; Path=/; SameSite=Strict';

/** Return capabilities for the selected fixture mode and session-call number. */
function capability(call) {
  if (mode === 'missing') return undefined;
  if (mode === 'deny') return {can_open_admin: false};
  if (mode === 'revoke') return {can_open_admin: call === 1};
  if (mode === 'probe-race') return {can_open_admin: call !== 3};
  if (mode === 'probe-fail') return {can_open_admin: true};
  if (mode === 'probe-401') return {can_open_admin: true};
  return {can_open_admin: true};
}
const sessionBody = /** Build a synthetic session, omitting capabilities when testing a missing grant. */(caps) => ({
  mode: 'personal_pilot', user: owner, features, actor_binding_sha256: binding,
  ...(caps ? {capabilities: caps} : {}),
});

const page = /** Return an empty fixture page with the requested page number. */(n) => ({items: [], total: 0, page: n, page_size: 100});

const server = createServer(/** Serve built pages and synthetic API routes, returning fixture errors for unexpected failures. */async (req, res) => {
  try {
    const url = new URL(req.url, 'http://localhost');
    const path = url.pathname;

    if (path === '/') { res.writeHead(302, {Location: '/leader/'}); return res.end(); }
    if (path === '/__mode') { mode = url.searchParams.get('value') || mode; return json(res, 200, {mode}); }
    if (path === '/__state') return json(res, 200, {mode, sessionCalls});

    if (!path.startsWith('/api/')) {
      if (path === '/leader/' || path === '/admin/') {
        const file = join(path === '/leader/' ? leaderDist : adminDist, 'index.html');
        res.writeHead(200, {'Content-Type': 'text/html', 'Cache-Control': 'no-store', [cookie]: csrf});
        return res.end(await readFile(file));
      }
      const match = path.match(/^\/(leader|admin)\/assets\/([\w.-]+\.(?:js|css))$/);
      if (!match) { res.writeHead(404); return res.end(); }
      const dist = match[1] === 'leader' ? leaderDist : adminDist;
      const type = match[2].endsWith('.js') ? 'text/javascript' : 'text/css';
      res.writeHead(200, {'Content-Type': type, 'Cache-Control': 'no-store'});
      return res.end(await readFile(join(dist, 'assets', match[2])));
    }

    // --- auth / workspace contract ---
    if (path === '/api/v1/auth/session') {
      sessionCalls += 1;
      if (mode === 'fail') return json(res, 503, {error: {code: 'UNAVAILABLE'}});
      if (mode === 'probe-hang' && sessionCalls > 1) return; // never answers: client timeout path
      // Delay an older allowed response until the client can issue a newer denied probe.
      if (mode === 'probe-race' && sessionCalls === 2) {
        setTimeout(/** Send a delayed allowed probe result to exercise stale-response rejection. */() => { try { json(res, 200, sessionBody(capability(2))); } catch {} }, 1500);
        return;
      }
      if (mode === 'probe-401' && sessionCalls > 1) return json(res, 401, {error: {code: 'AUTH_REQUIRED'}});
      if (mode === 'probe-fail' && sessionCalls > 1) return json(res, 503, {error: {code: 'UNAVAILABLE'}});
      const caps = capability(sessionCalls);
      return json(res, 200, sessionBody(caps));
    }
    if (path === '/api/v1/auth/config') return json(res, 200, {mode: 'personal_pilot', status: 'stopped'});
    if (path === '/api/v1/leader/config') return json(res, 200, {
      contract_version: 'leader.v2', runtime_mode: 'personal_pilot', user: owner,
      scope: {visibility: 'created_by_current_leader'}, features, workflow: {},
      recording: {allowed_mime_types: ['audio/webm'], max_bytes: 2000000},
    });
    if (path === '/api/v1/employee/session') return json(res, 200, {
      contract_version: 'employee.v1', scope: 'self', user: employee,
    });
    if (path === '/api/v1/leader/revision' || path === '/api/v1/employee/revision') return json(res, 200, {revision: 'fixture-1'});
    if (path === '/api/v1/leader/tasks') return json(res, 200, page(Number(url.searchParams.get('page')) || 1));
    if (path === '/api/v1/employee/tasks' || path === '/api/v1/employee/requests') return json(res, 200, {items: [], complete: true, total: 0});
    if (path === '/api/v1/employee/profile') return json(res, 200, {
      contract_version: 'employee.v1', employee_id: employee.id, nickname: '测试', display_name: '测试负责人',
      source: 'fixture', synced_at: stamp,
    });
    if (path === '/api/v1/leader/notifications') return json(res, 200, {unread_count: 0});
    if (path === '/api/v1/leader/overview') return json(res, 200, {counts: {}});
    if (path === '/api/v1/leader/attention') return json(res, 200, {items: []});

    // --- admin contract (empty but well formed) ---
    if (path === '/api/v1/admin/session') return json(res, 200, {
      user: {id: owner.id, name: owner.name, role: 'leader'},
      organization: {id: 'fixture-org', name: '测试公司'},
      features: {},
    });
    if (path === '/api/v1/admin/overview') return json(res, 200, {
      recent: [],
      attention: {pending_members: 0, overdue_tasks: 0, dispatch_issues: 0, notification_failures: 0},
      stats: {active_members: 0, tasks_created: 0, tasks_overdue: 0, tasks_completed: 0},
    });
    if (path === '/api/v1/admin/settings') return json(res, 200, {});
    if (path === '/api/v1/admin/members') return json(res, 200, {
      items: [], total: 0,
      meta: {counts: {all: 0, active: 0, pending: 0, disabled: 0, assignable: 0}, departments: []},
    });
    if (path === '/api/v1/admin/tasks') return json(res, 200, {items: [], total: 0, meta: {departments: []}});
    if (path === '/api/v1/admin/dispatch-quality') return json(res, 200, {cases: {items: [], total: 0}, meta: {}});
    if (path === '/api/v1/admin/storage') return json(res, 200, {items: [], total: 0, meta: {}});
    if (path === '/api/v1/admin/audit') return json(res, 200, {items: [], total: 0});

    json(res, 404, {error: {code: 'NOT_FOUND'}});
  } catch (error) {
    json(res, 500, {error: {code: 'FIXTURE_ERROR', message: String(error)}});
  }
});

server.listen(port, '127.0.0.1', /** Announce fixture readiness to the parent browser-check process. */() => console.log(`fixture ${mode} listening on ${port}`));
