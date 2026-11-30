"""Exercise the minutes-import API and bridge host with synthetic wire fixtures.
The setup fixture supplies isolated accounts and state; bridge publishes signed
fixture responses and refreshes the binding lease. No real DWS calls occur.
Retries, revocation and reconciliation must never duplicate drafts or tasks.
"""
import os
import copy
import importlib.util
import json
from pathlib import Path
import shutil
import time

import pytest
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
P = '/api/v1/demo-mvp'
RESOURCE = 'synthetic-dws-0001'
LINK = 'https://shanji.dingtalk.com/app/transcribes/' + RESOURCE
TEXT = '请安装部的王志明明天下午3点前检查测试设备，并记录检查结果。'


def module(name):
    """Load a bridge script by name from the backend bridge directory."""
    spec = importlib.util.spec_from_file_location('dws_test_' + name, ROOT / 'bridge' / (name + '.py'))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


def basic(resource=RESOURCE):
    """Build a successful basic-detail wire fixture bound to one resource."""
    return {'complete': True, 'failureCount': 0, 'taskUuid': resource,
            'basic': {'success': True, 'dingOpenErrcode': 0, 'errorMsg': 'ok',
                      'result': {'taskUuid': resource, 'title': '合成隔离演练', 'duration': 18000,
                                 'startTime': 1792993789000,
                                 'url': 'https://shanji.dingtalk.com/app/transcribes/' + resource}}}


def transcript(resource=RESOURCE, text=TEXT):
    """Build a complete single-page transcript fixture for one resource."""
    return {'ok': True, 'outcome': 'success',
            'data': {'taskUuid': resource, 'direction': '0', 'complete': True, 'pages': 1,
                     'paragraphCount': 1, 'duplicateCount': 0,
                     'paragraphList': [{'paragraphId': 123, 'paragraph': text}]},
            'meta': {'count': 1, 'pagination': {'endpoint_exhausted': True, 'pages': 1, 'items': 1}}}


@pytest.fixture
def bridge(setup, tmp_path):
    """Provide an isolated signed bridge host, leader client and job helpers."""
    from app.bridge_protocol import publish
    app, login, accounts, state = setup
    from app.models import Session,Record
    from app.service import unpack,dump
    with Session() as db:
        for row in db.scalars(select(Record).where(Record.kind=='trial_account')):
            value=unpack(row);names={'employee-a':'王志明','employee-b':'王志明','employee-c':'李晓峰'}
            if value['subject_id'] in names:value['name']=names[value['subject_id']];row.data=dump(value)
        db.commit()
    fixtures = tmp_path / 'fixtures'; fixtures.mkdir(mode=0o700)
    publish(fixtures / 'basic.json', basic()); publish(fixtures / 'transcript.json', transcript())
    config = tmp_path / 'host.json'
    admin = module('admin')
    admin.configure(state, host_config=config, leader='leader', profile='synthetic-corp:synthetic-user',
                    allowed_ids=[RESOURCE], fixture_dir=fixtures)
    from app.binding_lease import refresh
    refresh()
    host = module('host').Host(config); host.heartbeat()
    client, _ = login('leader')
    def request():
        """Create or retrieve the leader's synthetic minutes-import job."""
        response = client.post(P+'/minutes-imports', json={'source_url': LINK, 'idempotency_key': 'synthetic-source-request'})
        assert response.status_code == 200
        return response.json()
    def start(job=None):
        """Queue a fetch for the supplied job or a newly requested job."""
        job = job or request()
        response = client.post(P+'/minutes-imports/'+job['id']+'/fetch', json={'idempotency_key': 'synthetic-fetch-request'})
        assert response.status_code == 200, response.json()
        return response.json()
    def run(job):
        """Refresh the binding lease, process the queued request and return job state."""
        refresh()
        host.process(host.root / 'requests' / (job['attempt_id'] + '.json'))
        return client.get(P+'/minutes-imports/'+job['id']).json()
    yield {'app': app, 'client': client, 'login': login, 'state': state,
           'fixtures': fixtures, 'config': config, 'host': host, 'request': request,
           'start': start, 'run': run}
    (state / 'config/dws-bridge.json').unlink(missing_ok=True)
    shutil.rmtree(state / 'import-bridge', ignore_errors=True)


def records(kind):
    """Return persisted fixture records of the requested kind."""
    from app.models import Session, Record
    with Session() as db:
        return list(db.scalars(select(Record).where(Record.kind == kind)))


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_first_integrated_draft_and_existing_simulated_flow(bridge):
    """Import one synthetic draft, then confirm, submit and accept its task with one receipt."""
    b = bridge; c = b['client']
    job = b['start'](); assert job['state'] == 'queued'
    result = b['run'](job)
    assert result['state'] == 'draft_ready', result
    assert result['real_request_count'] == 0
    draft = c.get(P+'/inputs/'+result['input_id']).json()
    assert draft['source_authenticity'] == 'synthetic_dws_response'
    assert draft['source_type'] == 'dws_minutes' and draft['provider'] == 'local_rules'
    assert draft['text'] == TEXT and draft['transcript_recorded_at'] is None
    assert draft['provider_start_time_ms'] == 1792993789000
    # Provider metadata is not a verified recording-time anchor for relative deadlines.
    assert draft['recording_time_verified'] is False
    assert draft['actions'][0]['due_at'] is None
    assert any('相对日期' in value for value in draft['actions'][0]['issues'])
    assert len(records('input')) == 1 and not records('task')
    action = draft['actions'][0]
    confirmed = c.post(P+'/inputs/'+draft['id']+'/confirm', json={
        'idempotency_key': 'synthetic-confirm-key', 'version': draft['version'],
        'actions': [{'action_id': action['action_id'], 'category': 'execution',
                     'title': '合成设备检查', 'assignee_id': 'employee-a', 'no_due': True, 'notify': False}]})
    assert confirmed.status_code == 200, confirmed.json()
    assert c.get(P+'/minutes-imports/'+job['id']).json()['input_state']=='confirmed'
    assert not records('mvp_notice')
    task_id = confirmed.json()['results'][0]['resource_id']
    employee, _ = b['login']('employee-a')
    task = employee.get(P+'/tasks/'+task_id).json()
    response = employee.post(P+'/tasks/'+task_id+'/progress', json={
        'idempotency_key': 'synthetic-progress-key', 'version': task['version'],
        'content': '检查完成，合成反馈', 'artifact': '合成检查结果', 'progress_percent': 100, 'submit_for_acceptance': True})
    assert response.status_code == 200, response.json()
    task = c.get(P+'/tasks/'+task_id).json()
    response = c.post(P+'/tasks/'+task_id+'/review', json={
        'idempotency_key': 'synthetic-review-key', 'version': task['version'], 'decision': 'accept', 'reason': '合成验收通过'})
    assert response.status_code == 200, response.json()
    assert response.json()['status'] == 'completed'
    assert len(records('mvp_notice')) == 1  # Existing mandatory acceptance receipt.


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_duplicate_fetch_and_reconciliation_create_one_draft(bridge):
    """Repeated fetches and host reconciliation must preserve one attempt and one draft."""
    b = bridge; first = b['start']()
    c = b['client']
    again = c.post(P+'/minutes-imports/'+first['id']+'/fetch', json={'idempotency_key': 'different-fetch-key'}).json()
    assert again['attempt_id'] == first['attempt_id']
    result = b['run'](first)
    b['host'].process(b['host'].root/'requests'/(first['attempt_id']+'.json'))
    assert c.get(P+'/minutes-imports/'+first['id']).json()['input_id'] == result['input_id']
    assert b['start']()['input_id'] == result['input_id']
    assert len(records('input')) == len(records('mvp_source')) == 1
    assert len(list((b['host'].root/'claimed').glob('*.json'))) == 1


@pytest.mark.parametrize('change,code', [
    ('partial', 'DWS_TRANSCRIPT_INCOMPLETE'), ('wrong_id', 'SOURCE_ID_MISMATCH'),
    ('empty', 'DWS_TRANSCRIPT_EMPTY_OR_INVALID'), ('missing_text', 'TEXT_PROJECTION_INCOMPLETE'),
    ('too_long', 'TEXT_LIMIT_EXCEEDED'), ('false_ok', 'DWS_TRANSCRIPT_FAILED'),
    ('missing_endpoint', 'DWS_TRANSCRIPT_INCOMPLETE'),
])
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_failed_or_partial_body_never_creates_draft(bridge, change, code):
    """Reject incomplete or invalid transcript variants with the expected code and no draft."""
    from app.bridge_protocol import publish
    t = transcript()
    if change == 'partial': t['data']['complete'] = False
    if change == 'wrong_id': t['data']['taskUuid'] = 'another-source'
    if change == 'empty': t['data'].update(paragraphList=[], paragraphCount=0)
    if change == 'missing_text': del t['data']['paragraphList'][0]['paragraph']
    if change == 'too_long': t['data']['paragraphList'][0]['paragraph'] = '字'*10001
    if change == 'false_ok': t['ok'] = False
    if change == 'missing_endpoint': del t['meta']['pagination']['endpoint_exhausted']
    publish(bridge['fixtures']/'transcript.json', t, replace=True)
    result = bridge['run'](bridge['start']())
    assert result['state'] == 'failed' and result['code'] == code
    assert not records('input') and not records('task')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_wrong_basic_stops_before_transcript(bridge):
    """Reject a mismatched basic resource before reading its transcript."""
    from app.bridge_protocol import publish
    value = basic(); value['basic']['result']['taskUuid'] = 'wrong-object'
    publish(bridge['fixtures']/'basic.json', value, replace=True)
    result = bridge['run'](bridge['start']())
    assert result['code'] == 'SOURCE_ID_MISMATCH'
    assert bridge['host'].calls == 1 and not records('input')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_cancelled_result_cannot_create_late_draft(bridge):
    """Cancel a queued import and verify processing creates no draft or host call."""
    b = bridge; job = b['start']()
    result = b['client'].post(P+'/minutes-imports/'+job['id']+'/cancel', json={'idempotency_key': 'cancel-synthetic-key'})
    assert result.status_code == 200
    assert b['run'](job)['state'] == 'cancelled'
    assert b['host'].calls == 0 and not records('input')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_revoke_discards_result_and_does_not_retry(bridge):
    """Discard a completed result after bridge revocation without issuing another attempt."""
    from app.bridge_protocol import publish
    b = bridge; job = b['start']()
    b['host'].process(b['host'].root/'requests'/(job['attempt_id']+'.json'))
    publish(b['state']/'config/dws-bridge.json', {'enabled': False}, replace=True)
    result = b['client'].get(P+'/minutes-imports/'+job['id']).json()
    assert result['state'] == 'failed' and not records('input')
    assert b['start']()['attempt_id'] == job['attempt_id']


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_cross_user_csrf_profile_and_flag_injection_rejected(bridge):
    """Reject foreign users, invalid CSRF and injected execution fields before queue publication."""
    b = bridge; job = b['request']()
    second, _ = b['login']('leader2'); employee, _ = b['login']('employee-a')
    path = P+'/minutes-imports/'+job['id']+'/fetch'
    assert second.post(path, json={'idempotency_key': 'second-fetch-key'}).status_code == 404
    assert employee.post(path, json={'idempotency_key': 'employee-fetch-key'}).status_code == 403
    assert b['client'].post(path, json={'idempotency_key': 'inject-key', 'profile': 'other', 'command': 'rm'}).status_code == 422
    assert b['client'].post(path, json={'idempotency_key': 'csrf-key'}, headers={'X-CSRF-Token': 'wrong'}).status_code == 403
    own = second.post(P+'/minutes-imports', json={'source_url': LINK, 'idempotency_key': 'second-own-key'}).json()
    assert second.post(P+'/minutes-imports/'+own['id']+'/fetch', json={'idempotency_key': 'unbound-fetch-key'}).status_code == 409
    assert not list((b['host'].root/'requests').glob('*.json'))


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_claimed_host_restart_is_unknown_and_never_reissues(bridge):
    """Treat a preexisting claim as an unknown read outcome without replaying it."""
    from app.bridge_protocol import publish, signed, read_private, verified
    b = bridge; job = b['start'](); h = b['host']
    request = verified(read_private(h.root/'requests'/(job['attempt_id']+'.json')), h.control['key'])
    # A durable claim without a result is an unknown read; recovery must not issue it again.
    publish(h.root/'claimed'/(job['attempt_id']+'.json'), signed(request, h.control['key']))
    result = b['run'](job)
    assert result['state'] == 'failed' and result['code'] == 'READ_OUTCOME_UNKNOWN'
    assert h.calls == 0 and not records('input')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_queue_publish_crash_gap_repaired_with_same_attempt(bridge, monkeypatch):
    """Repair failed request publication using the existing attempt and create one draft."""
    from app import dws_import
    b = bridge
    emit = dws_import.emit
    def fail(*args):
        """Inject a local queue-publication failure before any request file is written."""
        raise OSError('injected local publication interruption')
    monkeypatch.setattr(dws_import, 'emit', fail)
    job = b['start']()
    assert not list((b['host'].root/'requests').glob('*.json'))
    monkeypatch.setattr(dws_import, 'emit', emit)
    repaired = b['client'].get(P+'/minutes-imports/'+job['id']).json()
    assert repaired['attempt_id'] == job['attempt_id']
    assert len(list((b['host'].root/'requests').glob('*.json'))) == 1
    assert b['run'](job)['state'] == 'draft_ready'


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_tampered_result_is_rejected(bridge):
    """Reject a modified signed transcript without persisting an input."""
    from app.bridge_protocol import publish, read_private
    b = bridge; job = b['start'](); h = b['host']
    path = h.root/'results'/(job['attempt_id']+'.json')
    h.process(h.root/'requests'/(job['attempt_id']+'.json'))
    result = read_private(path); result['payload']['transcript']['text'] = '伪造正文'
    publish(path, result, replace=True)
    response = b['client'].get(P+'/minutes-imports/'+job['id']).json()
    assert response['code'] == 'SIGNATURE_INVALID' and not records('input')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_account_revocation_blocks_host_and_result(bridge):
    """Invalidate the binding lease after account revocation and prevent host reads."""
    from app.models import Session, Record
    from app.service import unpack, dump
    from app.bridge_protocol import BridgeError
    b = bridge; job = b['start']()
    with Session() as db:
        row = db.get(Record, b['host'].control['account_id'])
        value = unpack(row); value['auth_version'] += 1; row.data = dump(value); db.commit()
    from app.binding_lease import refresh
    refresh()  # application scheduler observes revocation, before the next read
    with pytest.raises(BridgeError, match='LEADER_BINDING_REVOKED'):
        b['host'].process(b['host'].root/'requests'/(job['attempt_id']+'.json'))
    assert b['host'].calls == 0 and not records('input')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_parallel_clicks_and_polling_are_one_attempt_and_draft(bridge):
    """Concurrent fetches and polls must converge on one attempt and one input."""
    from concurrent.futures import ThreadPoolExecutor
    b = bridge; job = b['request'](); path = P+'/minutes-imports/'+job['id']
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda n:b['client'].post(path+'/fetch', json={'idempotency_key': 'parallel-key-'+str(n)}), range(2)))
    assert [r.status_code for r in replies] == [200, 200]
    assert replies[0].json()['attempt_id'] == replies[1].json()['attempt_id']
    queued = replies[0].json()
    b['host'].process(b['host'].root/'requests'/(queued['attempt_id']+'.json'))
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(lambda _:b['client'].get(path), range(2)))
    assert [r.status_code for r in replies] == [200, 200]
    assert replies[0].json()['input_id'] == replies[1].json()['input_id']
    assert len(records('input')) == 1


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_draft_transaction_interruption_does_not_duplicate(bridge, monkeypatch):
    """Roll back an interrupted draft transaction and create one input after recovery."""
    from app import demo_mvp as m
    from sqlalchemy.exc import OperationalError
    b = bridge; job = b['start'](); h = b['host']
    h.process(h.root/'requests'/(job['attempt_id']+'.json'))
    original = m._cas
    def interrupted(db, row, version, value):
        """Fail the draft-ready transition to test transaction rollback."""
        # Fail at the state transition so input and source creation must roll back together.
        if row.kind == 'mvp_minutes_import' and value.get('state') == 'draft_ready':
            raise OperationalError('synthetic interruption', {}, Exception())
        return original(db, row, version, value)
    monkeypatch.setattr(m, '_cas', interrupted)
    assert b['client'].get(P+'/minutes-imports/'+job['id']).status_code == 409
    assert not records('input') and not records('mvp_source')
    monkeypatch.setattr(m, '_cas', original)
    assert b['client'].get(P+'/minutes-imports/'+job['id']).json()['state'] == 'draft_ready'
    assert len(records('input')) == 1


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_late_result_stops_without_draft(bridge):
    """Reject a signed result acquired after the read deadline without creating a draft."""
    from app.bridge_protocol import publish, read_private, signed
    b = bridge; job = b['start'](); h = b['host']
    h.process(h.root/'requests'/(job['attempt_id']+'.json'))
    path = h.root/'results'/(job['attempt_id']+'.json')
    result = read_private(path)['payload']
    from datetime import datetime, timezone
    result['acquired_at'] = datetime.fromtimestamp(job['read_expires_at']+1, timezone.utc).isoformat()
    publish(path, signed(result, h.control['key']), replace=True)
    result = b['client'].get(P+'/minutes-imports/'+job['id']).json()
    assert result['code'] == 'READ_DEADLINE_EXCEEDED' and not records('input')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_changed_existing_source_is_not_overwritten(bridge):
    """Preserve confirmed source content when a new transcript conflicts with it."""
    import hashlib
    from app import demo_mvp as m
    from app.models import Session
    b = bridge; job = b['start']()
    with Session() as db:
        old = m._new(db, 'input', {'text': '原来正文保留', 'state': 'confirmed', 'created_by': {'id':'leader','name':'领导'}})
        key = hashlib.sha256(m.canonical([m.ORG, 'leader', 'dws_minutes', RESOURCE]).encode()).hexdigest()
        m._new(db, 'mvp_source', {'input_id':old.id, 'text_sha256':hashlib.sha256('原来正文保留'.encode()).hexdigest()}, key)
        old_id=old.id; db.commit()
    result = b['run'](job)
    assert result['code'] == 'SOURCE_CONTENT_CONFLICT'
    from app.service import unpack
    assert len(records('input')) == 1 and unpack(records('input')[0])['text'] == '原来正文保留'


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_exact_profile_and_commands_are_not_browser_controlled(bridge):
    """Require fixed CLI argument arrays and reject commands outside the allowlist."""
    h = bridge['host']; request = {'resource_id': RESOURCE}
    basic_args = h.command(request, 'basic'); transcript_args = h.command(request, 'transcript')
    assert basic_args == [h.config['binary'],'minutes','+detail','--id',RESOURCE,'--artifacts','basic',
                          '--profile','synthetic-corp:synthetic-user','--format','json','--timeout','20']
    assert transcript_args == [h.config['binary'],'minutes','+transcript','--id',RESOURCE,'--direction','0','--page-limit','5',
                               '--profile','synthetic-corp:synthetic-user','--format','json','--timeout','20']
    from app.bridge_protocol import BridgeError
    with pytest.raises(BridgeError, match='COMMAND_FORBIDDEN'):
        h.command(request, 'list')


@pytest.mark.parametrize('profile', ['--recommend', 'a,b', 'a;echo bad', '$(date)', 'profile\nother'])
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_admin_rejects_ambiguous_or_injected_profile(bridge, profile, tmp_path):
    """Reject non-exact or injected profiles during bridge configuration."""
    from app.bridge_protocol import BridgeError
    with pytest.raises(BridgeError, match='EXACT_PROFILE_REQUIRED'):
        module('admin').configure(bridge['state'], host_config=tmp_path/'invalid.json', leader='leader',
                                 profile=profile, allowed_ids=[RESOURCE], fixture_dir=bridge['fixtures'])


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_signed_request_cannot_add_cli_flags(bridge):
    """Reject extra flags even when the request has a valid signature."""
    from app.bridge_protocol import read_private,publish,signed,BridgeError
    b=bridge;job=b['start']();h=b['host'];path=h.root/'requests'/(job['attempt_id']+'.json')
    payload=read_private(path)['payload'];payload['flags']=['--recommend','--yes']
    publish(path,signed(payload,h.control['key']),replace=True)
    with pytest.raises(BridgeError,match='INVALID_BRIDGE_REQUEST'):
        h.process(path)
    assert h.calls==0 and not records('input')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_business_backup_keeps_pending_request_but_not_bridge_authorization(bridge,tmp_path):
    """Restore the pending business record while excluding bridge secrets and authorization."""
    b=bridge;b['start']()
    spec=importlib.util.spec_from_file_location('dws_backup_tools',ROOT/'tools/state_cli.py')
    tools=importlib.util.module_from_spec(spec);spec.loader.exec_module(tools)
    output=tmp_path/'backup';tools.backup(b['state'],output)
    assert {p.name for p in output.iterdir()}=={'business.sqlite3','backup.json'}
    # Business backups must retain pending work without carrying its execution authority.
    assert b['host'].control['key'].encode() not in (output/'business.sqlite3').read_bytes()
    restored=tmp_path/'restored';tools.restore(output,restored)
    assert not (restored/'config/dws-bridge.json').exists()
    assert not (restored/'import-bridge').exists()
    counts,_=tools.validate_db(restored/'data/trial.sqlite3')
    assert counts['mvp_minutes_import']==1
