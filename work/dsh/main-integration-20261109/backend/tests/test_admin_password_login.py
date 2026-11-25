"""Isolated password-login coverage; no production writes or external network."""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
import pytest
from sqlalchemy import select
from test_admin_center import grant
from test_personal_pilot import pilot, SESSION  # noqa: F401

A = '/api/v1/admin'
PASSWORD = 'Abcdefgh1'

@pytest.fixture
def configured(pilot):
    from app.admin_password import make_config
    path = pilot.private_config.parent / 'admin-password.json'
    path.write_text(json.dumps(make_config('admin', PASSWORD)))
    path.chmod(0o600)
    grant(pilot)
    return pilot, path

def login(client, username='admin', password=PASSWORD):
    return client.post(A + '/auth/login', json={'username': username, 'password': password})

def test_correct_password(configured):
    pilot, _ = configured
    client = pilot.client()
    response = login(client)
    assert response.status_code == 200
    assert response.json()['mode'] == 'admin' and response.json()['csrf_token']
    assert client.get(A + '/session').status_code == 200

def test_invalid_credentials(configured):
    pilot, _ = configured
    client = pilot.client()
    for username, password in [('admin', 'incorrect'), ('wrong-user', PASSWORD)]:
        response = login(client, username, password)
        assert response.status_code == 401
        assert response.json()['error']['code'] == 'ADMIN_LOGIN_INVALID'

def test_global_lock_and_expiry(configured):
    from app.models import Record, Session
    from app.personal_auth import sha, stamp
    from app.service import unpack
    pilot, _ = configured
    client = pilot.client()
    for _ in range(5):
        assert login(client, password='incorrect').status_code == 401
    response = login(pilot.client(peer='127.0.0.2'))
    assert response.status_code == 429
    assert response.json()['error']['code'] == 'ADMIN_LOGIN_LOCKED'
    assert response.json()['retry_after_seconds'] > 0
    with Session() as db:
        row = db.scalar(select(Record).where(Record.kind == 'personal_rate', Record.dedup == sha('admin_password_failures')))
        value = unpack(row); value['locked_until'] = stamp(-1)
        row.data = json.dumps(value); db.commit()
    assert login(client).status_code == 200

def test_unconfigured_or_unsafe_file(configured):
    pilot, path = configured
    client = pilot.client()
    if os.name != 'nt':
        path.chmod(0o644)
        response = login(client)
        assert response.status_code == 503 and response.json()['error']['code'] == 'ADMIN_PASSWORD_NOT_CONFIGURED'
    path.unlink()
    response = login(client)
    assert response.status_code == 503 and response.json()['error']['code'] == 'ADMIN_PASSWORD_NOT_CONFIGURED'

def test_password_session_boundary(configured):
    pilot, _ = configured
    client = pilot.client()
    assert login(client).status_code == 200
    response = client.get('/api/v1/leader/tasks')
    assert response.status_code == 403 and response.json()['error']['code'] == 'FEATURE_DISABLED'
    response = client.get('/api/v1/auth/session')
    assert response.status_code == 200
    assert 'admin_password_login' not in response.json()['user']

def test_admin_grant_still_required(configured):
    pilot, _ = configured
    grant(pilot, enabled=False)
    client = pilot.client()
    assert login(client).status_code == 200
    assert client.get(A + '/session').status_code == 403

def test_logout_and_csrf(configured):
    pilot, _ = configured
    client = pilot.client()
    response = login(client)
    assert client.post(A + '/auth/logout', json={}).status_code == 403
    client.headers['X-CSRF-Token'] = response.json()['csrf_token']
    response = client.post(A + '/auth/logout', json={})
    assert response.status_code == 200 and response.json() == {'ok': True}
    assert client.get(A + '/session').status_code == 401
    native, _ = pilot.login()
    assert native.post(A + '/auth/logout', json={}).status_code == 200
    assert native.get(A + '/session').status_code == 401

def test_cross_site_origin(configured):
    pilot, _ = configured
    client = pilot.client()
    client.headers['Origin'] = 'https://other.example.invalid'
    response = login(client)
    assert response.status_code == 403 and response.json()['error']['code'] == 'ORIGIN_REJECTED'

def test_audit_has_no_credentials(configured):
    from app.models import Record, Session
    from app.service import unpack
    pilot, _ = configured
    client = pilot.client()
    for _ in range(10):
        assert login(client).status_code == 200
    assert login(client).status_code == 429
    client = pilot.client(peer='127.0.0.2')
    for _ in range(5):
        assert login(client, password='incorrect').status_code == 401
    assert login(client).status_code == 429
    with Session() as db:
        audits = [unpack(row) for row in db.scalars(select(Record).where(Record.kind == 'personal_auth_audit'))]
    assert {v['outcome'] for v in audits} == {'success', 'invalid', 'locked', 'throttled'}
    for value in audits:
        assert value['event'] == 'admin_password_login'
        assert PASSWORD not in json.dumps(value) and 'incorrect' not in json.dumps(value)
        assert 'admin' not in json.dumps({k: v for k, v in value.items() if k != 'event'})
        assert not {'username', 'password', 'ip'} & value.keys()

def test_cli(tmp_path):
    from app.admin_password import read_config, verify
    path = tmp_path / 'x.json'
    for _ in range(2):
        result = subprocess.run([sys.executable, '-m', 'app.admin_password', 'set', '--file', str(path)],
                                input=PASSWORD + '\n', text=True, capture_output=True, env=os.environ.copy())
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout) == {'ok': True, 'username': 'admin'}
        assert PASSWORD not in result.stdout + result.stderr
        if os.name != 'nt':
            assert path.stat().st_mode & 0o777 == 0o600
        assert verify(read_config(path), 'admin', PASSWORD)

def test_session_lasts_twelve_hours(configured):
    from app.models import Record, Session
    from app.personal_auth import sha
    from app.service import unpack
    pilot, _ = configured
    client = pilot.client()
    before = datetime.now(timezone.utc)
    response = login(client)
    assert response.status_code == 200
    with Session() as db:
        row = db.scalar(select(Record).where(Record.kind == 'personal_session', Record.dedup == sha(client.cookies[SESSION])))
        expiry = datetime.fromisoformat(unpack(row)['expires_at'])
    assert before + timedelta(hours=12) <= expiry <= datetime.now(timezone.utc) + timedelta(hours=12)
    assert all('Max-Age=43200' in cookie for cookie in response.headers.get_list('set-cookie'))
