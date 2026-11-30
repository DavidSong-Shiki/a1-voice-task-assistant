"""Test leader v1 console regressions using temporary synthetic accounts and audio.
The users fixture provides two leaders and one employee; WAV bytes are generated
in memory. No microphone, provider, model or runtime service is used.
Business tasks use the existing input/confirmation API, not a second engine.
Leader visibility, audio integrity and manual-transcript provenance must hold.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import io
from uuid import uuid4
import wave

import pytest


L = '/api/v1/leader'
P = '/api/v1/demo-mvp'
# Date filters use China-local calendar days rather than UTC dates.
CHINA = timezone(timedelta(hours=8))
# The upload contract uses MiB measured in bytes rather than decimal megabytes.
MAX_AUDIO = 20 * 1024 * 1024


def ok(response):
    """Assert a successful HTTP response and return its JSON payload."""
    assert response.status_code == 200, response.text[:1500]
    return response.json()


def wav_bytes(sample=0):
    """Generate a short mono PCM WAV fixture with the requested sample value."""
    stream = io.BytesIO()
    with wave.open(stream, 'wb') as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(int(sample).to_bytes(2, 'little', signed=True) * 160)
    return stream.getvalue()


def recording(client, **overrides):
    """Create synthetic recording metadata through the leader API."""
    return ok(client.post(L + '/recordings', json={
        'idempotency_key': uuid4().hex, 'title': '合成本地录音',
        'filename': 'synthetic.wav', 'mime_type': 'audio/wav',
        'duration_ms': 20, **overrides,
    }))


def upload(client, item, data=None, *, key=None, version=None, mime='audio/wav'):
    """Upload fixture audio with explicit version and idempotency headers."""
    return client.put(L + '/recordings/' + item['id'] + '/audio',
                      content=wav_bytes() if data is None else data,
                      headers={'Content-Type': mime,
                               'X-A1-Idempotency-Key': key or uuid4().hex,
                               'X-A1-Version': str(item['version'] if version is None else version)})


def transcribe(client, item, text='请安装部小王完成合成录音设备检查。', **overrides):
    """Submit a manual transcript for saved audio with optional payload overrides."""
    return client.post(L + '/recordings/' + item['id'] + '/transcript', json={
        'idempotency_key': uuid4().hex, 'version': item['version'],
        'text': text, **overrides,
    })


def make_task(client, *, title='合成巡检', person='employee-a', kind='execution', due=None):
    """Create a task or request through the existing draft and confirmation APIs."""
    department = {'employee-a': '安装部', 'employee-b': '采购部', 'employee-c': '仓储部'}[person]
    name = '小李' if person == 'employee-c' else '小王'
    draft = ok(client.post(P + '/inputs', json={
        'text': f'请{department}{name}完成合成巡检。',
        'entered_at': datetime.now(CHINA).isoformat(),
        'source_id': 'synthetic-leader-' + uuid4().hex,
        'idempotency_key': uuid4().hex,
    }))
    result = ok(client.post(P + '/inputs/' + draft['id'] + '/confirm', json={
        'version': draft['version'], 'manual_text_usable': True,
        'idempotency_key': uuid4().hex,
        'actions': [{'action_id': draft['actions'][0]['action_id'], 'category': kind,
                     'title': title, 'assignee_id': person, 'due_at': due,
                     'no_due': kind == 'execution' and due is None, 'notify': False}],
    }))
    return result['results'][0]['resource_id']


@pytest.fixture
def users(setup):
    """Provide isolated clients for two leaders and an employee plus their shared fixture state."""
    app, login, _, state = setup
    leader, _ = login('leader')
    other, _ = login('leader2')
    employee, _ = login('employee-a')
    return {'app': app, 'leader': leader, 'other': other, 'employee': employee, 'state': state}


def test_leader_config_and_recording_creation_never_claim_real_asr(users):
    """Expose unconfigured transcription and create only recording metadata without tasks or inputs."""
    client = users['leader']
    config = ok(client.get(L + '/config'))
    assert config['contract_version'] == 'leader.v2'
    assert config['scope']['visibility'] == 'created_by_current_leader'
    assert config['recording']['max_bytes'] == MAX_AUDIO
    assert config['recording']['transcription_provider'] == 'not_configured'
    assert config['recording']['external_upload_enabled'] is False
    item = recording(client)
    assert item['audio_url'] is None and item['input_id'] is None
    assert ok(client.get(P + '/inputs'))['items'] == []
    assert ok(client.get(L + '/tasks'))['total'] == 0


@pytest.mark.parametrize('path', ['/config', '/tasks', '/overview', '/attention', '/history', '/recordings'])
def test_employee_cannot_use_leader_reads(users, path):
    """Deny each leader-only read endpoint to an employee."""
    assert users['employee'].get(L + path).status_code == 403


def test_private_tasks_and_audio_are_not_visible_to_other_leader_or_employee(users):
    """Prevent other users from reading or changing private leader tasks and recordings."""
    owner = users['leader']
    task_id = make_task(owner, title='仅领导一可见合成任务')
    item = ok(upload(owner, recording(owner)))
    for viewer in (users['other'], users['employee']):
        assert viewer.get(L + '/tasks/' + task_id).status_code in (403, 404)
        for suffix in ('', '/audio'):
            response = viewer.get(L + '/recordings/' + item['id'] + suffix)
            assert response.status_code in (403, 404)
            assert wav_bytes() not in response.content
        assert upload(viewer, item, wav_bytes(2)).status_code in (403, 404)
        assert transcribe(viewer, item).status_code in (403, 404)
    other_tasks = ok(users['other'].get(L + '/tasks'))
    assert other_tasks['items'] == [] and other_tasks['total'] == 0
    assert ok(users['other'].get(L + '/recordings'))['items'] == []
    history = ok(users['other'].get(L + '/history'))
    assert task_id not in str(history) and item['id'] not in str(history)


def test_authorization_and_filters_run_before_pagination(users):
    """Exclude foreign rows before totals and page slicing so owned matches fill each page."""
    owner, other = users['leader'], users['other']
    # More foreign rows than one page: unauthorized rows must not eat page slots
    # or inflate total/summary even when matching the same query.
    for index in range(3):
        make_task(other, title=f'分页同词外部合成{index}')
    own = {make_task(owner, title=f'分页同词本人合成{index}') for index in range(2)}
    observed = []
    for page in (1, 2):
        result = ok(owner.get(L + '/tasks', params={
            'q': '分页同词', 'page': page, 'page_size': 1,
        }))
        assert result['total'] == 2 and len(result['items']) == 1
        observed.append(result['items'][0]['id'])
    assert set(observed) == own and len(set(observed)) == 2
    assert ok(owner.get(L + '/tasks', params={'q': '分页同词', 'page': 3, 'page_size': 1}))['items'] == []


def test_name_id_department_kind_and_china_date_filters(users):
    """Filter owned tasks by identity, department, kind and inclusive China-local calendar dates."""
    owner = users['leader']
    target_date = datetime.now(CHINA).date() + timedelta(days=4)
    selected = make_task(owner, title='日期边界合成', person='employee-c',
                         due=target_date.isoformat() + 'T00:05:00+08:00')
    make_task(owner, title='其他日期合成', person='employee-b',
              due=(target_date + timedelta(days=1)).isoformat() + 'T00:05:00+08:00')
    report = make_task(owner, title='同日汇报合成', kind='report',
                       due=target_date.isoformat() + 'T23:55:00+08:00')
    for params in ({'q': selected}, {'q': '小李'}, {'person_id': 'employee-c'},
                   {'department': '仓储部'}):
        result = ok(owner.get(L + '/tasks', params=params))
        assert {i['id'] for i in result['items']} == {selected}
    result = ok(owner.get(L + '/tasks', params={
        'due_from': target_date.isoformat(), 'due_to': target_date.isoformat(),
    }))
    assert {i['id'] for i in result['items']} == {selected, report}
    assert {i['id'] for i in ok(owner.get(L + '/tasks', params={'kind': 'report'}))['items']} == {report}


def test_blocked_attention_uses_current_blocker_and_detail_keeps_history(users):
    """Update attention from the current blocker while retaining progress and timeline history."""
    owner, employee = users['leader'], users['employee']
    task_id = make_task(owner)
    task = ok(owner.get(P + '/tasks/' + task_id))
    updated = ok(employee.post(P + '/tasks/' + task_id + '/progress', json={
        'version': task['version'], 'idempotency_key': uuid4().hex,
        'content': '合成等待备件', 'blocker_action': 'set', 'blockers': '合成备件未到',
        'progress_percent': 20, 'notify': False,
    }))
    result = ok(owner.get(L + '/tasks', params={'attention': 'blocked'}))
    assert {i['id'] for i in result['items']} == {task_id}
    detail = ok(owner.get(L + '/tasks/' + task_id))
    assert detail['timeline'] and detail['progress']
    assert 'blocked' in detail['attention']
    ok(employee.post(P + '/tasks/' + task_id + '/progress', json={
        'version': updated['version'], 'idempotency_key': uuid4().hex,
        'content': '合成备件到货', 'blocker_action': 'clear',
        'blocker_resolution_note': '合成阻碍已经排除', 'notify': False,
    }))
    assert ok(owner.get(L + '/tasks', params={'attention': 'blocked'}))['items'] == []


def test_audio_upload_replay_and_changed_bytes_conflict_without_overwrite(users):
    """Replay identical audio safely and reject changed bytes without overwriting saved content."""
    client = users['leader']
    draft = recording(client)
    key = uuid4().hex
    audio = wav_bytes()
    saved = ok(upload(client, draft, audio, key=key))
    assert saved['state'] == 'audio_saved'
    assert saved['byte_size'] == len(audio)
    assert saved['sha256'] == hashlib.sha256(audio).hexdigest()
    replay = ok(upload(client, draft, audio, key=key))
    assert replay['id'] == saved['id'] and replay['sha256'] == saved['sha256']
    assert upload(client, saved, wav_bytes(1), key=key).status_code == 409
    current = ok(client.get(L + '/recordings/' + saved['id']))
    assert current['sha256'] == saved['sha256']
    downloaded = client.get(L + '/recordings/' + saved['id'] + '/audio')
    assert downloaded.status_code == 200 and downloaded.content == audio


@pytest.mark.parametrize('data,mime', [
    (b'not an audio file', 'audio/wav'),
    (wav_bytes(), 'audio/ogg'),
    (b'', 'audio/wav'),
])
def test_invalid_audio_cannot_be_downloaded_and_draft_can_retry(users, data, mime):
    """Reject invalid media without publishing audio and allow a later valid upload."""
    client = users['leader']
    item = recording(client)
    rejected = upload(client, item, data, mime=mime)
    assert rejected.status_code in (400, 413, 415, 422)
    current = ok(client.get(L + '/recordings/' + item['id']))
    assert current['audio_url'] is None and current.get('sha256') in (None, '')
    assert client.get(L + '/recordings/' + item['id'] + '/audio').status_code in (404, 409)
    recovered = ok(upload(client, current))
    assert recovered['state'] == 'audio_saved'


def test_audio_over_twenty_mib_is_rejected_before_publication(users):
    """Reject audio over the byte limit without exposing a downloadable file."""
    client = users['leader']
    item = recording(client)
    too_big = wav_bytes() + bytes(MAX_AUDIO + 1)
    assert upload(client, item, too_big).status_code == 413
    current = ok(client.get(L + '/recordings/' + item['id']))
    assert current['audio_url'] is None
    assert client.get(L + '/recordings/' + item['id'] + '/audio').status_code in (404, 409)


def test_transcript_requires_saved_audio_and_never_pretends_to_be_asr(users):
    """Require saved audio and label manual transcripts honestly without dispatching tasks."""
    client = users['leader']
    item = recording(client)
    assert transcribe(client, item).status_code in (409, 422)
    saved = ok(upload(client, item))
    result = ok(transcribe(client, saved))
    rec, draft = result['recording'], result['input']
    assert rec['transcript_origin'] == 'manual'
    assert rec['transcription_state'] in ('not_configured', 'manual_provided')
    assert rec['input_id'] == draft['id'] and draft['state'] == 'draft'
    assert draft['provider_completeness_verified'] is False
    assert rec['id'] in (draft.get('source_id'), draft.get('recording_id'))
    assert ok(client.get(L + '/tasks'))['total'] == 0
    assert ok(client.get(P + '/tasks'))['items'] == []
    assert ok(client.get(P + '/requests'))['items'] == []


def test_changed_transcript_conflicts_without_overwriting_existing_draft(users):
    """Reject a changed transcript while preserving the original draft and empty task list."""
    client = users['leader']
    saved = ok(upload(client, recording(client)))
    first = ok(transcribe(client, saved))
    original = first['input']
    response = transcribe(client, first['recording'], text='请采购部小王检查另一项合成设备。')
    assert response.status_code == 409
    persisted = ok(client.get(P + '/inputs/' + original['id']))
    assert persisted['text'] == original['text'] and persisted['state'] == 'draft'
    assert ok(client.get(L + '/tasks'))['total'] == 0


def test_relative_deadline_does_not_use_upload_time_as_recording_anchor(users):
    """Leave relative deadlines unresolved when the original recording time is unverified."""
    client = users['leader']
    saved = ok(upload(client, recording(client)))
    result = ok(transcribe(client, saved, text='请安装部小王明天下午3点前完成合成设备检查。'))
    draft = result['input']
    assert draft['state'] == 'draft'
    assert draft['recording_time_verified'] is False
    assert draft['transcript_recorded_at'] is None
    assert draft['actions']
    assert all(action.get('due_at') is None for action in draft['actions'])
    assert any('原始录音时间未知' in issue
               for action in draft['actions'] for issue in action.get('issues', []))
    assert ok(client.get(L + '/tasks'))['total'] == 0


def test_saved_audio_survives_application_rebuild(users):
    """Recover saved recording metadata and bytes after rebuilding the application."""
    from fastapi.testclient import TestClient
    from app.demo_mvp import build_app

    client = users['leader']
    saved = ok(upload(client, recording(client)))
    rebuilt = TestClient(build_app(instance_id='trial-author-instance'))
    rebuilt.cookies.update(client.cookies)
    try:
        persisted = ok(rebuilt.get(L + '/recordings/' + saved['id']))
        assert persisted['sha256'] == saved['sha256'] and persisted['state'] == 'audio_saved'
        response = rebuilt.get(L + '/recordings/' + saved['id'] + '/audio')
        assert response.status_code == 200 and response.content == wav_bytes()
    finally:
        rebuilt.close()


@pytest.mark.parametrize('damage', ['missing', 'wrong_size', 'same_size_wrong_hash'])
def test_missing_or_corrupted_audio_fails_closed_in_private_fixture(users, damage):
    """Return a controlled unavailable error for missing, truncated or hash-mismatched fixture audio."""
    client = users['leader']
    saved = ok(upload(client, recording(client)))
    # Only the fixture's newly generated media file is removed/corrupted.
    path = users['state'] / 'media' / (saved['id'] + '-' + saved['sha256'] + '.audio')
    assert path.is_file()
    if damage == 'missing':
        path.unlink()
    elif damage == 'wrong_size':
        path.write_bytes(b'short synthetic corruption')
    else:
        changed = bytearray(wav_bytes())
        # Preserve length to distinguish hash validation from a size-only integrity check.
        changed[-1] ^= 1
        path.write_bytes(changed)
    response = client.get(L + '/recordings/' + saved['id'] + '/audio')
    assert response.status_code == 409
    assert response.json()['error']['code'] == 'AUDIO_FILE_UNAVAILABLE'
    assert response.headers.get('content-type', '').startswith('application/json')

