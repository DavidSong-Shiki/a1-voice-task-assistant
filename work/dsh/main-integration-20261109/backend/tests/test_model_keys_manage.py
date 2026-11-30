"""Synthetic v2 key lifecycle; all provider probes use MockTransport.
Test admin_model key management and model_settings schema migration.
Synthetic settings directories, admin sessions, and MockTransport probes protect secret redaction, provider binding, and locked version checks.
"""
import hashlib
import json

import pytest
from test_personal_pilot import pilot  # noqa: F401
from test_model_switch import (A, KEY, body, configure, isolated_settings, mock_probe,
                               setup_switch)  # noqa: F401
from test_admin_center import grant
from test_admin_password_login import configured, login  # noqa: F401


@pytest.fixture
def managed(pilot, tmp_path, monkeypatch):
    """Prepare isolated model settings, admin permission, and a recording mock probe."""
    lab = setup_switch(pilot, tmp_path, monkeypatch)
    grant(pilot)
    lab['probes'] = mock_probe(monkeypatch)
    return lab


def test_two_keys_selection_snapshot_status_and_redaction(managed):
    """Switch between stored keys while keeping snapshots current and public responses secret-free."""
    from app import model_settings
    c = managed['c']; c.headers['Content-Type'] = 'application/json'
    first = c.get(A).json()['keys'][0]['id']
    other = 'SYNTHETIC-OTHER-KEY-xy98'
    response = c.post(A + '/activate', json=body(version=1, api_key=other, key_name=' Second '))
    assert response.status_code == 200, response.text
    data = response.json(); second = data['active']['key_id']
    assert first != second and len(data['keys']) == 2
    assert data['keys'][1]['name'] == 'Second'
    assert response.headers['cache-control'] == 'no-store'
    assert KEY not in c.get(A).text and other not in c.get(A).text
    assert model_settings.snapshot(None)['key'] == other
    assert managed['analyzer'].status()['live_model_requests_enabled']
    response = c.post(A + '/activate', json=body(version=2, api_key='', key_id=first))
    assert response.status_code == 200 and response.json()['active']['key_id'] == first
    assert model_settings.snapshot(None)['key'] == KEY
    assert managed['probes'][-1].headers['authorization'] == 'Bearer ' + KEY
    assert [entry['in_use'] for entry in response.json()['keys']] == [True, False]


@pytest.mark.parametrize('name', ['', '   ', 'x' * 31, ' SECOND '])
def test_rename_validation_and_success(managed, name):
    """Reject invalid or duplicate names and audit a trimmed rename without probing again."""
    from app import model_settings
    c = managed['c']; c.headers['Content-Type'] = 'application/json'
    first = c.get(A).json()['keys'][0]['id']
    assert c.post(A + '/activate', json=body(version=1, key_name='Second')).status_code == 200
    before = (managed['settings_folder'] / 'settings.json').read_bytes()
    response = c.patch(A + '/keys/' + first, json={'version': 2, 'name': name})
    assert response.status_code == 400 and response.json()['error']['code'] == 'MODEL_KEY_NAME_INVALID'
    assert (managed['settings_folder'] / 'settings.json').read_bytes() == before
    response = c.patch(A + '/keys/' + first, json={'version': 2, 'name': '  Primary  '})
    assert response.status_code == 200 and response.json()['version'] == 3
    assert response.headers['cache-control'] == 'no-store'
    assert response.json()['keys'][0]['name'] == 'Primary'
    assert len(managed['probes']) == 1
    audit = model_settings.load()['audit'][-1]
    assert (audit['action'], audit['key_id'], audit['name']) == ('rename', first, 'Primary')
    assert KEY not in json.dumps(model_settings.load()['audit'])


def test_delete_in_use_unused_stale_and_not_found(managed):
    """Protect the active key and distinguish successful removal, stale versions, and missing keys."""
    from app import model_settings
    c = managed['c']; c.headers['Content-Type'] = 'application/json'; first = c.get(A).json()['active']['key_id']
    response = c.delete(A + '/keys/' + first, params={'version': 1})
    assert response.status_code == 409 and response.json()['error']['code'] == 'MODEL_KEY_IN_USE'
    second = c.post(A + '/activate', json=body(version=1)).json()['active']['key_id']
    response = c.delete(A + '/keys/' + first, params={'version': 2})
    assert response.status_code == 200 and response.json()['version'] == 3
    assert response.headers['cache-control'] == 'no-store'
    assert [entry['id'] for entry in response.json()['keys']] == [second]
    value = model_settings.load()
    assert first not in [entry['id'] for entry in value['keys']]
    assert value['audit'][-1]['action'] == 'delete'
    for method in ('delete', 'patch'):
        response = (c.delete(A + '/keys/' + first, params={'version': 2}) if method == 'delete'
                    else c.patch(A + '/keys/' + second, json={'version': 2, 'name': 'Stale'}))
        assert response.status_code == 409 and response.json()['error']['code'] == 'VERSION_CONFLICT'
    response = c.delete(A + '/keys/' + first, params={'version': 3})
    assert response.status_code == 404 and response.json()['error']['code'] == 'MODEL_KEY_NOT_FOUND'
    assert len(managed['probes']) == 1


def test_legacy_immutable(pilot, tmp_path, monkeypatch):
    """Refuse rename and deletion of the unsaved legacy key without creating settings."""
    lab = setup_switch(pilot, tmp_path, monkeypatch, activate=True); grant(pilot)
    c = lab['c']; c.headers['Content-Type'] = 'application/json'
    assert c.get(A).json()['keys'][0]['id'] == 'legacy'
    for response in (c.patch(A + '/keys/legacy', json={'version': 0, 'name': 'Renamed'}),
                     c.delete(A + '/keys/legacy', params={'version': 0})):
        assert response.status_code == 404 and response.json()['error']['code'] == 'MODEL_KEY_NOT_FOUND'
    assert not (lab['settings_folder'] / 'settings.json').exists()


def test_v1_read_migrates_stably_and_next_save_writes_v2(tmp_path, monkeypatch):
    """Migrate v1 settings deterministically in memory and write v2 only on a later save."""
    from app import model_settings
    folder = configure(tmp_path, monkeypatch)
    value = json.loads((folder / 'settings.json').read_text())
    at = value['checked_at']
    v1 = {**value, 'schema_version': 1, 'active': {'provider': 'qwen', 'model': 'qwen3.8-flash'},
          'keys': {'qwen': {'key': KEY, 'updated_at': at}},
          'audit': [{'at': at, 'actor': 'owner', 'from': {'provider': 'deepseek', 'model': 'deepseek-flash'},
                     'to': {'provider': 'qwen', 'model': 'qwen3.8-flash'}, 'result': 'ok'}]}
    file = folder / 'settings.json'; file.write_text(json.dumps(v1)); file.chmod(0o600)
    before = file.read_bytes(); migrated = model_settings.load()
    assert migrated['schema_version'] == 2 and migrated == model_settings.load()
    assert migrated['active']['key_id'] == 'k_' + hashlib.sha256(b'qwen').hexdigest()[:12]
    assert migrated['keys'][0]['name'] == '默认' and migrated['audit'][0]['action'] == 'activate'
    # Reading may project v1 data into v2, but must not rewrite secrets on disk.
    assert file.read_bytes() == before and model_settings.snapshot(None)['key'] == KEY
    migrated['version'] += 1; model_settings.save(migrated, expected_version=1)
    assert json.loads(file.read_text()) == migrated


def test_limit_twenty_and_new_name_validation(managed):
    """Cap stored keys at twenty and reject invalid names before additional probes."""
    c = managed['c']; c.headers['Content-Type'] = 'application/json'
    for version in range(1, 20):
        response = c.post(A + '/activate', json=body(version=version, key_name=f'Key {version}'))
        assert response.status_code == 200, response.text
    assert len(response.json()['keys']) == 20
    for name, code in [('Extra', 'MODEL_KEY_LIMIT'), (' key 1 ', 'MODEL_KEY_NAME_INVALID'), ('', 'MODEL_KEY_NAME_INVALID'), ('x' * 31, 'MODEL_KEY_NAME_INVALID')]:
        response = c.post(A + '/activate', json=body(version=20, key_name=name))
        assert response.status_code == 400 and response.json()['error']['code'] == code
    assert len(managed['probes']) == 19 and c.get(A).json()['version'] == 20


def test_selection_must_match_provider(managed):
    """Reject missing or cross-provider key selections without probing."""
    c = managed['c']; c.headers['Content-Type'] = 'application/json'; first = c.get(A).json()['active']['key_id']
    for payload, code in [(body(version=1, api_key=''), 'MODEL_KEY_INVALID'),
                          (body(version=1, api_key='', key_id='k_' + '0' * 12), 'MODEL_KEY_NOT_FOUND'),
                          (body(version=1, api_key='', key_id=first, provider='deepseek', model='deepseek-flash'), 'MODEL_KEY_NOT_FOUND')]:
        response = c.post(A + '/activate', json=payload)
        assert response.json()['error']['code'] == code
    assert not managed['probes']


def test_patch_delete_admin_csrf_and_password_session(configured, tmp_path, monkeypatch):
    """Require an authenticated admin password session and CSRF for key mutations."""
    from app.personal_auth import allowed
    pilot, _ = configured; configure(tmp_path, monkeypatch)
    c = pilot.client(); key_id = 'k_' + hashlib.sha256(b'qwen').hexdigest()[:12]
    url = A + '/keys/' + key_id
    assert allowed('PATCH', url) and allowed('DELETE', url)
    assert c.patch(url, json={'version': 1, 'name': 'Owner'}).status_code in (401, 403)
    assert c.delete(url, params={'version': 1}).status_code in (401, 403)
    response = login(c)
    assert response.status_code == 200
    csrf = response.json()['csrf_token']
    c.headers['Content-Type'] = 'application/json'
    assert c.patch(url, json={'version': 1, 'name': 'Owner'}).status_code == 403
    assert c.delete(url, params={'version': 1}).status_code == 403
    c.headers['X-CSRF-Token'] = csrf
    response = c.patch(url, json={'version': 1, 'name': 'Owner'})
    assert response.status_code == 200, response.text
    response = c.delete(url, params={'version': 2})
    assert response.status_code == 409 and response.json()['error']['code'] == 'MODEL_KEY_IN_USE'


def test_manage_rechecks_version_inside_save_lock(managed, monkeypatch):
    """Reject stale rename and delete operations after an intervening locked save."""
    from app import model_settings
    c = managed['c']; c.headers['Content-Type'] = 'application/json'; first = c.get(A).json()['active']['key_id']
    assert c.post(A + '/activate', json=body(version=1)).status_code == 200
    original = model_settings.save
    # Inject the race at save time so the write lock must enforce the version again.
    def concurrent_save(value, *, expected_version):
        """Commit a competing version before attempting the caller's stale save."""
        current = model_settings.load(); current['version'] += 1
        original(current, expected_version=expected_version)
        original(value, expected_version=expected_version)
    monkeypatch.setattr(model_settings, 'save', concurrent_save)
    for response in (c.patch(A + '/keys/' + first, json={'version': 2, 'name': 'Lost'}),
                     c.delete(A + '/keys/' + first, params={'version': 3})):
        assert response.status_code == 409 and response.json()['error']['code'] == 'VERSION_CONFLICT'
    value = model_settings.load()
    assert value['version'] == 4 and value['keys'][0]['name'] == '默认' and len(value['keys']) == 2
