"""Synthetic model switching; no network, real tasks, or credentials.
Test model_settings activation and live_model dispatch across providers.
Temporary settings and budget ledgers use synthetic keys and MockTransport only; failed probes or stale versions must preserve settings.
"""
import os
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
import httpx
import pytest
from test_personal_pilot import pilot  # noqa: F401
from test_live_model_author import setup_live, speak
from test_admin_center import grant
from test_admin_password_login import configured, login  # noqa: F401
from test_text_dispatch import post_text, final_text

A = '/api/v1/admin/model'
KEY = 'SYNTHETIC-QWEN-KEY-ab12'

@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch):
    """Remove inherited model settings configuration before each test."""
    monkeypatch.delenv('A1_MODEL_SETTINGS_DIR', raising=False)


def configure(tmp_path, monkeypatch, model='qwen3.8-flash'):
    """Save a private synthetic Qwen settings file and return its isolated directory."""
    from app import model_settings
    folder = tmp_path / 'model-settings'
    folder.mkdir(mode=0o700, exist_ok=True)
    monkeypatch.setenv('A1_MODEL_SETTINGS_DIR', str(folder))
    at = datetime.now(timezone.utc).isoformat()
    model_settings.save({'schema_version': 1, 'version': 1,
        'active': {'provider': 'qwen', 'model': model},
        'keys': {'qwen': {'key': KEY, 'updated_at': at}},
        'checked_at': at, 'status': 'ok', 'audit': []})
    return folder


def setup_switch(pilot, tmp_path, monkeypatch, *, revision=None, due=None, activate=False, model='qwen3.8-flash'):
    """Build a synthetic recording lab with optional activation and a Qwen mock transport."""
    lab = setup_live(pilot, tmp_path)
    folder = tmp_path / 'model-settings'
    folder.mkdir(mode=0o700)
    monkeypatch.setenv('A1_MODEL_SETTINGS_DIR', str(folder))
    if not activate:
        configure(tmp_path, monkeypatch, model)
    calls = []
    def provider(req):
        """Validate the Qwen dispatch wire request and return a synthetic plan with usage."""
        body = json.loads(req.content); calls.append(body)
        assert str(req.url) == 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions'
        assert req.headers['Authorization'] == 'Bearer ' + KEY
        assert body['model'] == model and body['enable_thinking'] is False and 'thinking' not in body
        assert set(body) == {'model', 'stream', 'enable_thinking', 'temperature', 'max_tokens', 'response_format', 'messages', 'user_id'}
        text = json.loads(body['messages'][-1]['content'])['text']
        plan = {'schema_version': 'workbench.1', 'needs_attention': False, 'actions': [
            {'category': 'execution', 'speech_act': 'direct', 'task_text': '完成合成检查',
             'assignee_mention': '李晓峰', 'department_mention': None, 'due_text': due,
             'no_due': due is None, 'target_task_hint': None, 'missing_fields': [], 'evidence': [text]}]}
        return httpx.Response(200, json={'model': revision or body['model'],
            'usage': {'prompt_tokens': 101, 'completion_tokens': 203, 'total_tokens': 304},
            'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(plan, ensure_ascii=False)}}]})
    lab['analyzer'].transport = httpx.MockTransport(provider)
    lab.update(qwen_calls=calls, settings_folder=folder)
    return lab


def rows(lab):
    """Read budget attempt rows in their recorded start order."""
    with sqlite3.connect(lab['budget_file']) as db:
        db.row_factory = sqlite3.Row
        return list(db.execute('SELECT * FROM attempts ORDER BY started_at'))


def body(**kwargs):
    """Build an overridable synthetic model activation payload."""
    return {'version': 0, 'provider': 'qwen', 'model': 'qwen3.8-flash', 'api_key': KEY, 'key_name': '新 Key', **kwargs}


def mock_probe(monkeypatch, *, status=200, timeout=False, revision=None, finish='stop', during=None, non_json=False):
    """Install a configurable activation transport and return its captured requests."""
    from app import admin_model
    calls = []
    def provider(req):
        """Validate the activation probe and simulate the configured response or failure."""
        calls.append(req); payload = json.loads(req.content)
        assert str(req.url) == 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions'
        assert payload['enable_thinking'] is False and 'thinking' not in payload
        assert payload['messages'] == [{'role': 'system', 'content': '只输出JSON'}, {'role': 'user', 'content': '返回 {"ok":true}'}]
        assert payload['max_tokens'] == 32 and payload['stream'] is False and payload['temperature'] == 0
        if timeout: raise httpx.ReadTimeout('synthetic timeout')
        if during: during()
        if non_json: return httpx.Response(status, text='not JSON')
        return httpx.Response(status, json={'model': revision or payload['model'],
            'choices': [{'finish_reason': finish, 'message': {'content': '{"ok":true}'}}]})
    monkeypatch.setattr(admin_model, 'TRANSPORT', httpx.MockTransport(provider))
    return calls


def test_legacy_recording_wire_and_ledger_unchanged(pilot, tmp_path):
    """Preserve legacy DeepSeek request fields and ledger accounting."""
    lab = setup_live(pilot, tmp_path)
    assert speak(lab, '请李晓峰完成合成检查，不设截止时间。')['workflow']['state'] == 'succeeded'
    assert set(lab['calls'][0]) == {'model', 'stream', 'thinking', 'temperature', 'max_tokens', 'response_format', 'messages', 'user_id'}
    assert lab['calls'][0]['thinking'] == {'type': 'disabled'}
    assert rows(lab)[0]['pricing_json'] is None and rows(lab)[0]['held_micro_cny'] == 1800


@pytest.mark.parametrize('model,in_cents,out_cents', [('qwen3.8-flash', 80, 270), ('qwen3.7-plus', 200, 800)])
@pytest.mark.parametrize('route', ['recording', 'text'])
def test_qwen_dispatch_and_pricing(pilot, tmp_path, monkeypatch, route, model, in_cents, out_cents):
    """Use one settings snapshot per dispatch and settle usage with the selected Qwen pricing."""
    lab = setup_switch(pilot, tmp_path, monkeypatch, model=model)
    from app import model_settings
    snapshots = []
    original = model_settings.snapshot
    def snapshot(file):
        """Capture each settings snapshot while returning the original value unchanged."""
        snap = original(file); snapshots.append(snap); return snap
    monkeypatch.setattr(model_settings, 'snapshot', snapshot)
    text = '请李晓峰完成合成检查，不设截止时间。'
    result = speak(lab, text) if route == 'recording' else final_text(lab['c'], post_text(lab['c'], text))
    assert result['workflow']['state'] == 'succeeded', result
    assert len(lab['qwen_calls']) == 1 and len(snapshots) == 1
    from app.models import Session, Record
    from app.service import unpack
    with Session() as db:
        saved = unpack(db.get(Record, result['id']))['workflow']['model_result']
    assert (saved['provider'], saved['requested_model'], saved['response_model'], saved['settings_version']) == ('qwen', model, model, 1)
    row = rows(lab)[0]
    assert json.loads(row['pricing_json']) == {'provider': 'qwen', 'model': model, 'in_cents': in_cents, 'out_cents': out_cents}
    # Add 99 before integer division to round the token charge up to whole micro-CNY.
    assert row['held_micro_cny'] == (101 * in_cents + 203 * out_cents + 99) // 100
    assert len(lab['c'].get('/api/v1/demo-mvp/tasks').json()['items']) == 1


def test_revision_mismatch_never_dispatches(pilot, tmp_path, monkeypatch):
    """Keep unknown model revisions charged as unknown and create no tasks."""
    lab = setup_switch(pilot, tmp_path, monkeypatch, revision='qwen-unexpected')
    result = speak(lab, '请李晓峰完成合成检查，不设截止时间。')
    assert result['workflow']['code'] == 'MODEL_PROVIDER_REVISION_UNKNOWN'
    assert lab['c'].get('/api/v1/demo-mvp/tasks').json()['items'] == []
    # An unknown response model retains the conservative reservation because settlement is unverified.
    assert all(row['state'] == 'unknown' and row['held_micro_cny'] == (2_000_000 * 80 + 4096 * 270 + 99) // 100 for row in rows(lab))


@pytest.mark.parametrize('damage', ['json', pytest.param('permissions', marks=pytest.mark.skipif(os.name == 'nt', reason='POSIX 权限位；Windows 由部署 NTFS ACL 保护'))])
def test_invalid_settings_fail_closed(pilot, tmp_path, monkeypatch, damage):
    """Reject malformed or insecure settings before provider calls or budget reservations."""
    lab = setup_switch(pilot, tmp_path, monkeypatch)
    file = lab['settings_folder'] / 'settings.json'
    if damage == 'json': file.write_text('{broken')
    else: file.chmod(0o644)
    result = speak(lab, '请李晓峰完成合成检查，不设截止时间。')
    assert result['workflow']['code'] == 'MODEL_SETTINGS_INVALID'
    assert not lab['qwen_calls'] and not lab['calls'] and not rows(lab)


def test_mixed_legacy_and_qwen_ledger(pilot, tmp_path, monkeypatch):
    """Retain legacy ledger entries while reserving and settling Qwen usage with explicit pricing."""
    from app import live_model_budget as budget
    lab = setup_live(pilot, tmp_path)
    assert speak(lab, '请李晓峰完成合成检查，不设截止时间。')['workflow']['state'] == 'succeeded'
    configure(tmp_path, monkeypatch)
    req = {'recording_id': 'synthetic-qwen', 'audio_sha256': 'a' * 64, 'input_sha256': 'b' * 64}
    claim = budget.reserve(lab['budget_file'], lab['cfg'], req, b'wire', pricing={'provider': 'qwen', 'model': 'qwen3.8-flash', 'in_cents': 80, 'out_cents': 270})
    assert rows(lab)[1]['held_micro_cny'] == (2_000_000 * 80 + 4096 * 270 + 99) // 100
    assert budget.settle(lab['budget_file'], lab['cfg'], claim, usage={'prompt_tokens': 101, 'completion_tokens': 203, 'total_tokens': 304})
    assert rows(lab)[0]['held_micro_cny'] == 1800 and rows(lab)[0]['pricing_json'] is None
    summary = budget.summary(lab['budget_file'], lab['cfg'])
    assert summary['attempt_count'] == 2 and summary['held_or_settled_micro_cny'] == 1800 + (101 * 80 + 203 * 270 + 99) // 100


def test_admin_get_authority_configuration_and_redaction(pilot, tmp_path, monkeypatch):
    """Require admin configuration and redact key material from uncached status responses."""
    lab = setup_live(pilot, tmp_path); c = lab['c']
    assert c.get(A).status_code == 403
    grant(pilot)
    assert c.get(A).status_code == 503
    assert c.post(A + '/activate', json=body()).status_code == 503
    folder = tmp_path / 'model-settings'; folder.mkdir(mode=0o700)
    monkeypatch.setenv('A1_MODEL_SETTINGS_DIR', str(folder))
    response = c.get(A); data = response.json()
    assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
    assert data['version'] == 0 and data['active'] == {'provider': 'deepseek', 'model': 'deepseek-flash', 'key_id': 'legacy'}
    assert data['status'] == 'unverified' and data['checked_at'] is None
    assert Path(lab['cfg']['api_key_file']).read_text() not in response.text
    assert data['keys'][0]['in_use']
    Path(lab['cfg']['api_key_file']).unlink()
    assert c.get(A).json()['keys'] == []


def test_activate_then_recording(pilot, tmp_path, monkeypatch):
    """Persist a verified private activation and use it for the next recording dispatch."""
    from app import model_settings
    lab = setup_switch(pilot, tmp_path, monkeypatch, activate=True); grant(pilot)
    calls = mock_probe(monkeypatch)
    response = lab['c'].post(A + '/activate', json=body())
    assert response.status_code == 200, response.text
    assert response.json()['version'] == 1 and KEY not in response.text
    assert len(calls) == 1 and calls[0].headers['Authorization'] == 'Bearer ' + KEY
    if os.name != 'nt':
        assert (lab['settings_folder'] / 'settings.json').stat().st_mode & 0o777 == 0o600
    assert lab['c'].get(A).json()['active'] == {'provider': 'qwen', 'model': 'qwen3.8-flash', 'key_id': response.json()['keys'][0]['id']}
    value = model_settings.load()
    assert value['audit'][0]['actor'] == 'pilot-owner' and KEY not in json.dumps(value['audit'])
    assert speak(lab, '请李晓峰完成合成检查，不设截止时间。')['workflow']['state'] == 'succeeded'
    assert len(rows(lab)) == 1  # Probe requests do not enter the ledger.


@pytest.mark.parametrize('failure,expected,code', [
    ({'status': 401}, 400, 'MODEL_KEY_INVALID'), ({'status': 403}, 400, 'MODEL_KEY_INVALID'),
    ({'timeout': True}, 502, 'MODEL_UNREACHABLE'), ({'status': 429}, 502, 'MODEL_UNREACHABLE'),
    ({'status': 503}, 502, 'MODEL_UNREACHABLE'), ({'revision': 'different'}, 502, 'MODEL_UNREACHABLE'),
    ({'finish': 'length'}, 502, 'MODEL_UNREACHABLE'), ({'non_json': True}, 502, 'MODEL_UNREACHABLE')])
def test_failed_probe_preserves_settings(pilot, tmp_path, monkeypatch, failure, expected, code):
    """Leave settings bytes unchanged for every injected activation probe failure."""
    lab = setup_switch(pilot, tmp_path, monkeypatch); grant(pilot)
    file = lab['settings_folder'] / 'settings.json'; before = file.read_bytes()
    mock_probe(monkeypatch, **failure)
    response = lab['c'].post(A + '/activate', json=body(version=1))
    assert response.status_code == expected and response.json()['error']['code'] == code
    assert file.read_bytes() == before


def test_activation_validation_csrf_and_key_isolation(pilot, tmp_path, monkeypatch):
    """Validate activation inputs and CSRF before probing and keep selected keys private."""
    lab = setup_switch(pilot, tmp_path, monkeypatch); grant(pilot)
    calls = mock_probe(monkeypatch); c = lab['c']
    for payload, status, code in [
        (body(), 409, 'VERSION_CONFLICT'),
        (body(version=1, provider='doubao', model='anything'), 400, 'MODEL_PROVIDER_INVALID'),
        (body(version=1, model='qwen-max'), 400, 'MODEL_PROVIDER_INVALID'),
        (body(version=1, api_key='bad'), 400, 'MODEL_KEY_INVALID'),
        (body(version=1, provider='deepseek', model='deepseek-flash', api_key=''), 400, 'MODEL_KEY_INVALID')]:
        response = c.post(A + '/activate', json=payload)
        assert response.status_code == status and response.json()['error']['code'] == code
    assert not calls
    csrf = c.headers.pop('X-CSRF-Token')
    assert c.post(A + '/activate', json=body(version=1)).status_code == 403
    c.headers['X-CSRF-Token'] = csrf
    response = c.post(A + '/activate', json=body(version=1, api_key='', key_id=c.get(A).json()['active']['key_id']))
    assert response.status_code == 200 and response.json()['version'] == 2
    assert calls[0].headers['Authorization'] == 'Bearer ' + KEY and KEY not in c.get(A).text


def test_no_cross_provider_legacy_key(pilot, tmp_path, monkeypatch):
    """Refuse using an empty Qwen key as a request to reuse the legacy DeepSeek credential."""
    lab = setup_switch(pilot, tmp_path, monkeypatch, activate=True); grant(pilot)
    calls = mock_probe(monkeypatch)
    response = lab['c'].post(A + '/activate', json=body(api_key=''))
    assert response.status_code == 400 and response.json()['error']['code'] == 'MODEL_KEY_INVALID'
    assert not calls and not (lab['settings_folder'] / 'settings.json').exists()


def test_successful_probe_rechecks_version_under_lock(pilot, tmp_path, monkeypatch):
    """Reject activation when settings change during an otherwise successful probe."""
    from app import model_settings
    lab = setup_switch(pilot, tmp_path, monkeypatch); grant(pilot)
    def concurrent_update():
        """Save a competing settings version while activation is awaiting its probe result."""
        value = model_settings.load(); value['version'] += 1
        model_settings.save(value, expected_version=1)
    # A successful probe does not authorize overwriting settings changed while the request was in flight.
    mock_probe(monkeypatch, during=concurrent_update)
    response = lab['c'].post(A + '/activate', json=body(version=1))
    assert response.status_code == 409 and response.json()['error']['code'] == 'VERSION_CONFLICT'
    assert model_settings.load()['version'] == 2


def test_admin_password_session_get(configured, tmp_path, monkeypatch):
    """Permit model status reads through an authenticated admin password session."""
    pilot, _ = configured
    folder = tmp_path / 'model-settings'; folder.mkdir(mode=0o700)
    monkeypatch.setenv('A1_MODEL_SETTINGS_DIR', str(folder))
    c = pilot.client(); assert login(c).status_code == 200
    response = c.get(A)
    assert response.status_code == 200 and response.json()['version'] == 0
    assert response.json()['keys'] == []


@pytest.mark.parametrize('route', ['recording', 'text'])
@pytest.mark.parametrize('text,due,code', [
    ('请李晓峰今天内完成合成检查，但也要明天下班前，哪个都行。', '今天内', 'DUE_CONFLICT'),
    ('请李晓峰等一阵子完成合成检查。', '等一阵子', 'DEADLINE_UNRESOLVED')])
def test_qualification_conflicting_and_vague_due_never_dispatch(pilot, tmp_path, monkeypatch, route, text, due, code):
    """Keep conflicting or unresolved deadlines from dispatching on either input route."""
    lab = setup_switch(pilot, tmp_path, monkeypatch, due=due, model='qwen3.7-plus' if code == 'DEADLINE_UNRESOLVED' else 'qwen3.8-flash')
    result = speak(lab, text) if route == 'recording' else final_text(lab['c'], post_text(lab['c'], text))
    assert result['workflow']['code'] == code, result
    assert lab['c'].get('/api/v1/demo-mvp/tasks').json()['items'] == []


def test_deepseek_legacy_key_activation_and_replacement(pilot, tmp_path, monkeypatch):
    """Activate the legacy key, replace it privately, and preserve DeepSeek ledger semantics."""
    from app import admin_model, model_settings
    lab = setup_live(pilot, tmp_path); grant(pilot)
    folder = tmp_path / 'model-settings'; folder.mkdir(mode=0o700)
    monkeypatch.setenv('A1_MODEL_SETTINGS_DIR', str(folder))
    legacy = Path(lab['cfg']['api_key_file']).read_text()
    replacement = 'SYNTHETIC-REPLACEMENT-KEY-cd34'
    calls = []
    def provider(req):
        """Validate the DeepSeek activation wire fields and return a synthetic successful probe."""
        payload = json.loads(req.content); calls.append(req)
        assert str(req.url) == 'https://api.deepseek.com/chat/completions'
        assert payload['thinking'] == {'type': 'disabled'} and 'enable_thinking' not in payload
        return httpx.Response(200, json={'model': 'deepseek-flash', 'choices': [{'finish_reason': 'stop', 'message': {'content': '{"ok":true}'}}]})
    monkeypatch.setattr(admin_model, 'TRANSPORT', httpx.MockTransport(provider))
    c = lab['c']
    for version, supplied, expected in [(0, '', legacy), (1, replacement, replacement)]:
        response = c.post(A + '/activate', json=body(version=version, provider='deepseek', model='deepseek-flash', api_key=supplied, key_id='legacy'))
        assert response.status_code == 200 and response.json()['version'] == version + 1
        assert calls[-1].headers['Authorization'] == 'Bearer ' + expected
        assert expected not in response.text
    assert next(entry['key'] for entry in model_settings.load()['keys'] if entry['id'] == model_settings.load()['active']['key_id']) == replacement
    assert speak(lab, '请李晓峰完成合成检查，不设截止时间。')['workflow']['state'] == 'succeeded'
    assert rows(lab)[0]['pricing_json'] is None


def test_first_activation_timeout_does_not_create_settings(pilot, tmp_path, monkeypatch):
    """Leave the settings directory unconfigured when the first activation probe times out."""
    lab = setup_switch(pilot, tmp_path, monkeypatch, activate=True); grant(pilot)
    mock_probe(monkeypatch, timeout=True)
    response = lab['c'].post(A + '/activate', json=body())
    assert response.status_code == 502 and response.json()['error']['code'] == 'MODEL_UNREACHABLE'
    assert not (lab['settings_folder'] / 'settings.json').exists()
