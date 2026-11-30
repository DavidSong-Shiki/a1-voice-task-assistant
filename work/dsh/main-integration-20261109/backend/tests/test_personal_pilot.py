"""Exercise personal-pilot authentication, owner isolation, policy fencing, and backups.
HTTPS ASGI clients use fake identities and a fresh temporary DB/member seed.
Personal settings, policy, and identity injection stay local to this module.
No real identity exchange, secret, organization, provider, or external network is used.
"""
import copy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select

from test_leader_console import recording, upload, wav_bytes, ok


P = '/api/v1/demo-mvp'
L = '/api/v1/leader'
ORIGIN = 'https://pilot.example.invalid'
SESSION = '__Host-a1_personal_session'
CSRF = '__Host-a1_personal_csrf'


class Pilot:
    """Hold isolated policy, fake identity, and tracked HTTPS clients for personal tests."""
    def __repr__(self):
        """Return a safe fixture label without exposing secrets or configuration."""
        return '<Pilot: temporary policy, mock identity, no external network>'

    def client(self, *, base_url=ORIGIN, peer='127.0.0.1'):
        """Create and track an ASGI client with a configured peer and trusted origin."""
        from fastapi.testclient import TestClient
        client = TestClient(self.app, base_url=base_url, client=(peer, 45678))
        client.headers['Origin'] = ORIGIN
        self.clients.append(client)
        return client

    def bootstrap(self, client=None):
        """Return a client and its validated authentication bootstrap response."""
        client = client or self.client()
        return client, ok(client.get('/api/v1/auth/config'))

    def login(self, client=None, *, code=None):
        """Exchange a synthetic code and install the returned CSRF token on the client."""
        client, cfg = self.bootstrap(client)
        response = client.post('/api/v1/auth/dingtalk', json={
            'code': code or 'synthetic-code-' + uuid4().hex,
            'login_nonce': cfg['login_nonce'],
        })
        value = ok(response)
        client.headers['X-CSRF-Token'] = value['csrf_token']
        return client, response

    def draft(self, client, **overrides):
        """Submit uniquely keyed synthetic input and return its response and request body."""
        body = {'text': '请安装部王志明在2026-10-28下午3点前完成合成本人设备检查。',
                'entered_at': datetime.now(timezone(timedelta(hours=8))).isoformat(),
                'source_id': 'synthetic-personal-' + uuid4().hex, 'idempotency_key': uuid4().hex,
                **overrides}
        return client.post(P + '/inputs', json=body), body

    def confirm(self, client, draft, *, notify=False, key=None):
        """Confirm the first draft action for the fixture employee with optional notification."""
        return client.post(P + '/inputs/' + draft['id'] + '/confirm', json={
            'idempotency_key': key or uuid4().hex, 'version': draft['version'],
            'manual_text_usable': True,
            'actions': [{'action_id': draft['actions'][0]['action_id'], 'category': 'execution',
                         'title': '合成本人设备检查', 'assignee_id': 'employee-a',
                         'no_due': True, 'notify': notify}],
        })


@pytest.fixture
def pilot(setup, tmp_path, monkeypatch):
    """Yield fake identity and owner-bound policy on temporary state, then close clients and remove policy files."""
    from app import config, demo_mvp as m, personal_auth, personal_policy, leader_console, asr_jobs, auth as trial_auth
    from app.models import Session, Record
    from app.service import unpack, dump
    from app.bridge_protocol import publish

    _, _, _, state = setup
    # Preserve a genuinely valid old trial session to prove it is never fallback
    # authentication for the new personal app.
    lab = Pilot()
    lab.state, lab.clients, lab.exchange_calls = state, [], []
    with Session() as db:
        old_account = next(row for row in db.scalars(select(Record).where(Record.kind == 'trial_account'))
                           if unpack(row)['subject_id'] == 'leader')
        _, token, csrf = trial_auth.issue_session(db, old_account, config.settings.instance_id)
        lab.trial_cookies = {'a1_trial_session': token, 'a1_trial_csrf': csrf}
    lab.identity = {'organization_id': 'TEST-FIXED-CORP', 'user_id': 'TEST-ONLY-OWNER-UID'}
    lab.exchange_error = False
    private = tmp_path / 'synthetic-personal-private'
    private.mkdir(mode=0o700)
    lab.secret_file = private / 'fake-app-secret.txt'
    lab.secret_file.write_text('TEST-ONLY-SECRET-NOT-A-CREDENTIAL')
    lab.secret_file.chmod(0o600)
    lab.private_config = private / 'personal-config.json'
    lab.cfg = {'version': 1, 'enabled': True, 'organization_id': lab.identity['organization_id'],
               'owner_user_id': lab.identity['user_id'], 'client_id': 'TEST-CLIENT-ID',
               'app_secret_file': str(lab.secret_file), 'app_corp_binding_ref': 'TEST-app-corp-binding',
               'owner_identity_binding_ref': 'TEST-owner-binding', 'public_origin': ORIGIN,
               'display_name': '合成个人内测者', 'session_seconds': 1800,
               'trusted_proxy_ips': ['127.0.0.1']}
    publish(lab.private_config, lab.cfg)
    cfg, digest = personal_policy.configuration(lab.private_config)
    lab.policy = {'version': 1, 'generation': secrets.token_hex(16),
                  'configuration_sha256': digest, 'owner_scope_sha256': personal_policy.scope_hash(cfg),
                  'instance_id': config.settings.instance_id}
    publish(state / 'config/personal-policy.json', lab.policy, replace=True)
    publish(state / 'config/personal-state.json', {'version': 1,
            'instance_id': config.settings.instance_id, 'owner_scope_sha256': personal_policy.scope_hash(cfg)}, replace=True)
    monkeypatch.setenv('PILOT_PRIVATE_CONFIG', str(lab.private_config))
    previous = config.settings
    current = replace(previous, mode='personal_pilot', allowed_origins=(ORIGIN,), secure_cookies=True)
    # All previously imported app modules hold the same immutable settings value;
    # replacing references keeps the global engine at conftest's fresh test DB.
    for name, module in list(sys.modules.items()):
        if name.startswith('app') and getattr(module, 'settings', None) is previous:
            monkeypatch.setattr(module, 'settings', current)

    async def resolver(code, configured, policy):
        """Record the synthetic code and return copied identity or raise the injected exchange failure."""
        lab.exchange_calls.append(code)
        if lab.exchange_error:
            raise RuntimeError('TEST-PRIVATE-PROVIDER-TOKEN-MUST-NOT-LEAK')
        return copy.deepcopy(lab.identity)

    async def forbid_async(*_args, **_kwargs):
        """Fail if a test attempts native identity or external asynchronous HTTP."""
        pytest.fail('Personal tests must never call native identity or external HTTP')

    def forbid_sync(*_args, **_kwargs):
        """Fail if a test attempts real synchronous HTTP transport."""
        pytest.fail('Personal tests must never use a real HTTP transport')

    from app.personal_identity import NativeIdentity
    # Block both identity and HTTP transport seams so injected adapters cannot escape the fixture.
    monkeypatch.setattr(NativeIdentity, 'resolve', forbid_async)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, 'handle_async_request', forbid_async)
    monkeypatch.setattr(httpx.HTTPTransport, 'handle_request', forbid_sync)
    lab.resolver = resolver
    with Session() as db:
        for row in db.scalars(select(Record).where(Record.kind == 'trial_account')):
            value = unpack(row)
            names = {'employee-a': '王志明', 'employee-b': '王志明', 'employee-c': '李晓峰'}
            if value['subject_id'] in names:
                value['name'] = names[value['subject_id']]
                row.data = dump(value)
        m._new(db, 'personal_owner_scope', {'scope_sha256': personal_policy.scope_hash(cfg)})
        db.commit()
    lab.app = m.build_app(instance_id=current.instance_id, personal_code_resolver=resolver)
    yield lab
    for client in lab.clients:
        client.close()
    for name in ('personal-policy.json', 'personal-state.json'):
        (state / 'config' / name).unlink(missing_ok=True)


def test_bootstrap_and_mock_login_hide_owner_secret_and_use_secure_host_cookies(pilot):
    """Verify mock login hides private owner settings and issues secure host cookies."""
    client, cfg = pilot.bootstrap()
    assert cfg['mode'] == 'personal_pilot' and cfg['status'] == 'ready'
    assert cfg['features']['recording'] is True and cfg['features']['audio_upload'] is True
    assert cfg['features']['asr'] is False and cfg['features']['external_audio_upload'] is False
    assert pilot.cfg['owner_user_id'] not in json.dumps(cfg)
    assert 'TEST-ONLY-SECRET' not in json.dumps(cfg) and str(pilot.private_config) not in json.dumps(cfg)
    client, response = pilot.login(client)
    assert SESSION in client.cookies and CSRF in client.cookies
    assert response.json()['user']['id'] == 'pilot-owner'
    assert response.json()['user']['role'] == 'leader'
    for header in response.headers.get_list('set-cookie'):
        if header.startswith(SESSION + '='):
            assert 'HttpOnly' in header and 'Secure' in header and 'SameSite=strict' in header
            assert 'Path=/' in header and 'Domain=' not in header
    session = ok(client.get('/api/v1/auth/session'))
    assert session['organization']['id'] == pilot.cfg['organization_id']
    assert session['organization']['name'] == '企业通讯录'
    assert 'simulation' not in session and 'simulation' not in response.json()


@pytest.mark.parametrize('identity', [
    {'organization_id': 'TEST-WRONG-CORP', 'user_id': 'TEST-ONLY-OWNER-UID'},
    {'organization_id': 'TEST-FIXED-CORP', 'user_id': 'TEST-OTHER-UID'},
])
def test_only_fixed_org_and_single_owner_identity_are_accepted(pilot, identity):
    """Reject identities outside the configured organization and single-owner binding."""
    pilot.identity = identity
    client, cfg = pilot.bootstrap()
    response = client.post('/api/v1/auth/dingtalk', json={'code': uuid4().hex, 'login_nonce': cfg['login_nonce']})
    assert response.status_code == 403 and response.json()['error']['code'] == 'IDENTITY_NOT_ALLOWED'
    assert client.get('/api/v1/auth/session').status_code == 401


@pytest.mark.parametrize('extra', [{'role': 'leader'}, {'organization_id': 'TEST-FIXED-CORP'}, {'userId': 'TEST-ONLY-OWNER-UID'}])
def test_browser_cannot_supply_role_or_external_identity(pilot, extra):
    """Reject browser-supplied roles or identities before invoking identity exchange."""
    client, cfg = pilot.bootstrap()
    response = client.post('/api/v1/auth/dingtalk', json={'code': uuid4().hex, 'login_nonce': cfg['login_nonce'], **extra})
    assert response.status_code == 422 and pilot.exchange_calls == []


@pytest.mark.parametrize('case', ['wrong_nonce', 'missing_login_cookie', 'expired'])
def test_login_nonce_is_bound_to_cookie_and_five_minute_challenge(pilot, case):
    """Reject wrong, missing-cookie, or expired login challenges before exchange."""
    from app.models import Session, Record
    from app.service import unpack, dump
    client, cfg = pilot.bootstrap()
    nonce = cfg['login_nonce']
    if case == 'wrong_nonce': nonce = 'X' * 32
    elif case == 'missing_login_cookie': client.cookies.clear()
    else:
        with Session() as db:
            row = db.scalar(select(Record).where(Record.kind == 'personal_login_challenge'))
            value = unpack(row)
            value['expires_at'] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
            row.data = dump(value);db.commit()
    response = client.post('/api/v1/auth/dingtalk', json={'code': uuid4().hex, 'login_nonce': nonce})
    assert response.status_code == 401
    assert response.json()['error']['code'] == 'LOGIN_CHALLENGE_INVALID'
    assert pilot.exchange_calls == []


def test_code_and_nonce_cannot_be_replayed_even_with_new_challenge(pilot):
    """Reject replayed codes and nonces even after a fresh challenge is issued."""
    client, cfg = pilot.bootstrap()
    code = uuid4().hex
    body = {'code': code, 'login_nonce': cfg['login_nonce']}
    assert client.post('/api/v1/auth/dingtalk', json=body).status_code == 200
    assert client.post('/api/v1/auth/dingtalk', json=body).status_code == 401
    client, fresh = pilot.bootstrap(client)
    response = client.post('/api/v1/auth/dingtalk', json={'code': code, 'login_nonce': fresh['login_nonce']})
    assert response.status_code == 409 and response.json()['error']['code'] == 'LOGIN_REPLAY'
    # A fresh challenge cannot authorize a code already consumed by an earlier exchange.
    assert pilot.exchange_calls == [code]


def test_failed_exchange_reserves_code_and_never_exposes_provider_error(pilot):
    """Reserve failed exchange codes and hide private provider errors."""
    pilot.exchange_error = True
    client, cfg = pilot.bootstrap()
    code = uuid4().hex
    response = client.post('/api/v1/auth/dingtalk', json={'code': code, 'login_nonce': cfg['login_nonce']})
    assert response.status_code == 401 and response.json()['error']['code'] == 'DINGTALK_AUTH_FAILED'
    assert 'TEST-PRIVATE' not in response.text
    _, cfg = pilot.bootstrap(client)
    response = client.post('/api/v1/auth/dingtalk', json={'code': code, 'login_nonce': cfg['login_nonce']})
    assert response.status_code == 409 and len(pilot.exchange_calls) == 1


@pytest.mark.parametrize('bad_csrf', [None, 'invalid-csrf'])
def test_writes_require_session_bound_csrf(pilot, bad_csrf):
    """Reject writes without the correct session-bound CSRF token."""
    client, _ = pilot.login()
    if bad_csrf is None: del client.headers['X-CSRF-Token']
    else: client.headers['X-CSRF-Token'] = bad_csrf
    response, _ = pilot.draft(client)
    assert response.status_code == 403 and response.json()['error']['code'] == 'CSRF_REQUIRED'


@pytest.mark.parametrize('origin', [None, 'https://foreign.example.invalid'])
def test_exact_https_origin_is_required_for_writes(pilot, origin):
    """Reject writes without the exact configured HTTPS Origin."""
    client, _ = pilot.login()
    if origin is None: del client.headers['Origin']
    else: client.headers['Origin'] = origin
    response, _ = pilot.draft(client)
    assert response.status_code == 403 and response.json()['error']['code'] == 'ORIGIN_REJECTED'


def test_forwarded_headers_from_untrusted_peer_cannot_claim_https_or_identity(pilot):
    """Reject an untrusted peer forging forwarding and identity headers."""
    client = pilot.client(base_url='http://pilot.example.invalid', peer='203.0.113.20')
    client.headers.update({'X-Forwarded-Proto': 'https', 'X-Forwarded-For': '127.0.0.1',
                           'X-User-Id': pilot.cfg['owner_user_id'], 'X-Corp-Id': pilot.cfg['organization_id']})
    response = client.get('/api/v1/auth/config')
    assert response.status_code == 403 and response.json()['error']['code'] == 'HTTPS_REQUIRED'


def test_valid_old_trial_cookie_and_identity_headers_are_not_personal_authentication(pilot):
    """Reject old trial cookies and identity headers as personal authentication."""
    client = pilot.client()
    for name, value in pilot.trial_cookies.items(): client.cookies.set(name, value)
    client.headers.update({'X-User-Id': 'pilot-owner', 'X-Role': 'leader',
                           'X-Organization-Id': pilot.cfg['organization_id']})
    assert client.get('/api/v1/auth/session').status_code == 401
    assert client.get(L + '/tasks').status_code == 401


@pytest.mark.parametrize('method,path', [
    ('GET', '/api/v1/trial/auth/demo-options'), ('POST', '/api/v1/trial/auth/login'),
    ('POST', '/api/v1/trial/auth/demo-login'), ('GET', '/web/demo-mvp.js'),
])
def test_old_trial_demo_routes_and_assets_are_server_side_404(pilot, method, path):
    """Keep old trial demo routes and assets unavailable to personal clients."""
    client = pilot.client()
    response = client.request(method, path, json={} if method == 'POST' else None)
    assert response.status_code == 404


@pytest.mark.parametrize('method,path', [
    ('GET', L + '/transcription-jobs'), ('GET', P + '/minutes-imports'),
    ('GET', P + '/source-policies'),
    ('POST', L + '/recordings/' + '0' * 36 + '/transcription-jobs'),
    ('POST', L + '/transcription-jobs/' + '0' * 36 + '/read-reviews'),
])
def test_unaccepted_asr_import_review_and_source_features_are_server_disabled(pilot, method, path):
    """Reject unaccepted ASR, import, review, and source features on the server."""
    client, _ = pilot.login()
    response = client.request(method, path, json={} if method == 'POST' else None)
    assert response.status_code == 403 and response.json()['error']['code'] == 'FEATURE_DISABLED'


def test_owner_recording_save_replay_and_playback_stay_local(pilot):
    """Preserve local audio bytes across upload replay and authenticated playback."""
    client, _ = pilot.login()
    draft = recording(client)
    key = uuid4().hex
    saved = ok(upload(client, draft, key=key))
    assert ok(upload(client, draft, key=key))['sha256'] == saved['sha256']
    response = client.get(L + '/recordings/' + saved['id'] + '/audio')
    assert response.status_code == 200 and response.content == wav_bytes()
    assert saved['transcription_state'] == 'not_configured'


def test_failed_audio_save_can_retry_without_duplicate_recording(pilot):
    """Allow valid audio retry after failure without creating a duplicate recording."""
    client, _ = pilot.login()
    draft = recording(client)
    assert upload(client, draft, b'not-audio').status_code in (400, 415, 422)
    fresh = ok(client.get(L + '/recordings/' + draft['id']))
    saved = ok(upload(client, fresh))
    assert saved['sha256'] == hashlib.sha256(wav_bytes()).hexdigest()
    assert len(ok(client.get(L + '/recordings'))['items']) == 1


def test_foreign_creator_resource_cannot_be_read_even_with_forged_identity_header(pilot):
    """Hide foreign recordings, audio, inputs, and tasks despite forged headers."""
    from app import demo_mvp as m
    from app.models import Session, Record
    from app.service import unpack, dump
    client, _ = pilot.login()
    saved = ok(upload(client, recording(client)))
    with Session() as db:
        audio = db.get(Record, saved['id'])
        value = unpack(audio);value['created_by'] = {'id': 'foreign-owner', 'name': '合成另一主体'}
        audio.data = dump(value)
        task = m._new(db, 'task', {'title': '不可泄露的合成他人任务',
            'created_by': value['created_by'], 'assignee': {'id': 'employee-a', 'name': '王志明'},
            'status': 'open', 'progress': [], 'reviews': [], 'report_history': [], 'progress_percent': 0})
        foreign_input = m._new(db, 'input', {'text': '合成另一主体原文', 'state': 'draft',
                              'created_by': value['created_by'], 'actions': [], 'results': []})
        ident, input_id, input_version = task.id, foreign_input.id, foreign_input.version
        db.commit()
    client.headers['X-User-Id'] = 'foreign-owner'
    assert client.get(L + '/tasks/' + ident).status_code == 404
    assert client.get(L + '/recordings/' + saved['id']).status_code == 404
    assert client.get(L + '/recordings/' + saved['id'] + '/audio').status_code == 404
    assert client.get(P + '/inputs/' + input_id).status_code == 404
    response = client.post(P + '/inputs/' + input_id + '/confirm', json={
        'idempotency_key': uuid4().hex, 'version': input_version, 'manual_text_usable': True,
        'actions': [{'action_id': str(uuid4()), 'category': 'execution', 'title': '不能越权确认',
                     'assignee_id': 'employee-a', 'no_due': True, 'notify': False}],
    })
    assert response.status_code == 404
    assert ok(client.get(L + '/tasks'))['items'] == []


def test_manual_confirm_is_idempotent_simulation_and_notify_true_is_disabled(pilot):
    """Keep manual confirmation idempotent and reject notification-enabled confirmation."""
    client, _ = pilot.login()
    response, body = pilot.draft(client)
    draft = ok(response)
    assert ok(client.post(P + '/inputs', json=body))['id'] == draft['id']
    assert pilot.confirm(client, draft, notify=True).status_code == 403
    key = uuid4().hex
    first = ok(pilot.confirm(client, draft, key=key))
    assert ok(pilot.confirm(client, draft, key=key))['results'] == first['results']
    assert ok(client.get(L + '/tasks'))['total'] == 1
    assert 'simulation' not in ok(client.get(L + '/config'))


def test_logout_revokes_server_session_including_stolen_cookie_replay(pilot):
    """Revoke logged-out sessions so copied cookies cannot authenticate."""
    client, _ = pilot.login()
    token = client.cookies.get(SESSION)
    assert client.post('/api/v1/auth/logout', json={}).status_code == 200
    replay = pilot.client();replay.cookies.set(SESSION, token)
    assert replay.get('/api/v1/auth/session').status_code == 401


def test_stop_and_old_policy_json_restore_cannot_revive_generation_but_same_owner_can_activate(pilot):
    """Fence stopped generations after policy restore and preserve same-owner tasks on reactivation."""
    from app.personal_admin import stop_personal, activate_personal
    from app.bridge_protocol import publish
    client, _ = pilot.login()
    draft = ok(pilot.draft(client)[0])
    task_id = ok(pilot.confirm(client, draft))['results'][0]['resource_id']
    stop_personal(pilot.state)
    assert client.get('/api/v1/auth/session').status_code == 503
    # Restoring old policy bytes must not undo the durable generation fence.
    publish(pilot.state / 'config/personal-policy.json', pilot.policy, replace=True)
    assert client.get('/api/v1/auth/config').json()['status'] == 'stopped'
    new = activate_personal(pilot.state, private_config=pilot.private_config)
    assert new['generation'] != pilot.policy['generation']
    assert client.get('/api/v1/auth/session').status_code == 401
    fresh, _ = pilot.login()
    assert ok(fresh.get(L + '/tasks/' + task_id))['id'] == task_id


def test_secret_rotation_permanently_fences_old_policy_even_when_old_secret_is_restored(pilot):
    """Keep old policy stopped after secret rotation even if the old secret returns."""
    client, _ = pilot.login()
    original = pilot.secret_file.read_text()
    pilot.secret_file.write_text('TEST-ROTATED-SECRET')
    assert ok(client.get('/api/v1/auth/config'))['status'] == 'stopped'
    pilot.secret_file.write_text(original)
    assert ok(client.get('/api/v1/auth/config'))['status'] == 'stopped'


def test_business_state_cannot_be_activated_for_different_actual_owner_scope(pilot):
    """Reject activation for a different owner while retaining existing business records."""
    from app.personal_admin import activate_personal
    from app.personal_policy import PolicyError
    from app.bridge_protocol import publish
    client, _ = pilot.login()
    draft = ok(pilot.draft(client)[0])
    changed = {**pilot.cfg, 'owner_user_id': 'TEST-DIFFERENT-OWNER'}
    publish(pilot.private_config, changed, replace=True)
    with pytest.raises(PolicyError, match='IDENTITY_SCOPE_CHANGE_REQUIRES_NEW_STATE'):
        activate_personal(pilot.state, private_config=pilot.private_config)
    from app.models import Session, Record
    with Session() as db:
        assert db.get(Record, draft['id']) is not None


def test_rebuilt_app_keeps_saved_audio_and_business_without_new_task(pilot):
    """Preserve saved audio and one task when rebuilding the app."""
    from app.demo_mvp import build_app
    from app.config import settings
    client, _ = pilot.login()
    saved = ok(upload(client, recording(client)))
    draft = ok(pilot.draft(client)[0])
    first = ok(pilot.confirm(client, draft))
    pilot.app = build_app(instance_id=settings.instance_id, personal_code_resolver=pilot.resolver)
    rebuilt = pilot.client();rebuilt.cookies.update(client.cookies)
    assert rebuilt.get(L + '/recordings/' + saved['id'] + '/audio').content == wav_bytes()
    assert ok(rebuilt.get(L + '/tasks'))['total'] == 1
    assert ok(rebuilt.get(L + '/tasks/' + first['results'][0]['resource_id']))['id'] == first['results'][0]['resource_id']


def prepare_in_fresh_local_process(pilot, target):
    """Run only the offline app admin against a new test directory, not DWS."""
    root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env.update(PYTHONPATH=str(root / 'src'), PYTHONDONTWRITEBYTECODE='1')
    result = subprocess.run([sys.executable, '-B', '-m', 'app.personal_admin', 'prepare',
                             '--state-dir', str(target), '--private-config', str(pilot.private_config)],
                            cwd=root, env=env, capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads((target / 'state.json').read_text())


def test_real_personal_initializer_creates_backup_valid_owner_scope(pilot, tmp_path):
    """Verify the offline initializer creates an owner scope accepted by backup validation."""
    from app.personal_backup import validate_personal_state
    target = tmp_path / 'fresh-personal-initialized'
    prepare_in_fresh_local_process(pilot, target)
    counts, _ = validate_personal_state(target, private_config=pilot.private_config)
    assert counts['personal_owner_scope'] == 1


def test_personal_business_and_audio_backup_restore_strip_sessions_and_keep_owner_binding(pilot, tmp_path):
    """Preserve owner-bound business and audio while stripping sessions from backup and restore."""
    from tools.state_cli import backup, restore, validate_backup, ro_db, StateError
    from app.personal_backup import backup_personal, restore_personal, validate_backup_personal
    from contextlib import closing
    client, _ = pilot.login()
    saved = ok(upload(client, recording(client)))
    draft = ok(pilot.draft(client)[0])
    task_id = ok(pilot.confirm(client, draft))['results'][0]['resource_id']
    destination = tmp_path / 'personal-business-backup'
    rejected_export = tmp_path / 'default-trial-export'
    with pytest.raises(StateError, match='UNKNOWN_RECORD_KIND'):
        backup(pilot.state, rejected_export)
    assert not rejected_export.exists()
    backup_personal(pilot.state, destination, private_config=pilot.private_config)
    database, meta = validate_backup_personal(destination, private_config=pilot.private_config)
    assert meta['source_kind'] == 'personal_pilot_business_backup'
    assert meta['organization_id'] == pilot.cfg['organization_id']
    assert meta['owner_scope_sha256'] == pilot.policy['owner_scope_sha256']
    with pytest.raises(StateError, match='UNSUPPORTED_BACKUP_VERSION'):
        validate_backup(destination)
    rejected_restore = tmp_path / 'default-trial-restore'
    with pytest.raises(StateError, match='UNSUPPORTED_BACKUP_VERSION'):
        restore(destination, rejected_restore)
    assert not rejected_restore.exists()
    assert meta['sessions_included'] is False and meta['accounts_included'] is False
    with closing(ro_db(database)) as db:
        kinds = {row[0] for row in db.execute('SELECT DISTINCT kind FROM records')}
        assert 'personal_owner_scope' in kinds
        assert not kinds & {'personal_session', 'personal_login_challenge', 'personal_auth_code',
                            'personal_rate', 'personal_auth_audit'}
    target = tmp_path / 'personal-restored'
    restore_personal(destination, target, private_config=pilot.private_config)
    assert (target / 'media' / (saved['id'] + '-' + saved['sha256'] + '.audio')).read_bytes() == wav_bytes()
    prepare_in_fresh_local_process(pilot, target)
    with closing(ro_db(target / 'data/trial.sqlite3')) as db:
        assert db.execute('SELECT count(*) FROM records WHERE id=?', (task_id,)).fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM records WHERE kind='personal_session'").fetchone()[0] == 0
        scopes = [json.loads(row[0])['scope_sha256'] for row in db.execute("SELECT data FROM records WHERE kind='personal_owner_scope'")]
        assert scopes == [pilot.policy['owner_scope_sha256']]


def test_personal_backup_rejects_wrong_corp_owner_and_app_scope(pilot, tmp_path):
    """Reject export, validation, and restore when corporation, owner, or app scope differs."""
    from app.personal_backup import backup_personal, validate_backup_personal, restore_personal
    from app.bridge_protocol import publish
    from tools.state_cli import StateError
    destination = tmp_path / 'scope-bound-backup'
    backup_personal(pilot.state, destination, private_config=pilot.private_config)
    for field in ('organization_id', 'owner_user_id', 'client_id'):
        alternate = pilot.private_config.parent / (field + '-wrong.json')
        publish(alternate, {**pilot.cfg, field: 'TEST-DIFFERENT-' + field})
        rejected_export = tmp_path / (field + '-export')
        with pytest.raises(StateError, match='PERSONAL_OWNER_SCOPE_MISMATCH'):
            backup_personal(pilot.state, rejected_export, private_config=alternate)
        assert not rejected_export.exists()
        with pytest.raises(StateError, match='PERSONAL_OWNER_SCOPE_MISMATCH'):
            validate_backup_personal(destination, private_config=alternate)
        rejected_restore = tmp_path / (field + '-restore')
        with pytest.raises(StateError, match='PERSONAL_OWNER_SCOPE_MISMATCH'):
            restore_personal(destination, rejected_restore, private_config=alternate)
        assert not rejected_restore.exists()
    # Failed scope checks must reset the explicit context, not poison a later call.
    validate_backup_personal(destination, private_config=pilot.private_config)
