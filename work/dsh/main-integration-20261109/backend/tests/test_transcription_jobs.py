"""Exercise ASR v2 job boundaries through leader API clients and synthetic audio.
The fixture host, signed bridge files, and controlled clock drive worker states;
never execute real DWS. Worker/race coverage uses the explicit fixture/admin
seam when provided; placeholder skips do not count as verification."""
import os
import copy
import hashlib
import shutil
import time
from uuid import uuid4

import pytest

from test_leader_console import users, recording, upload, ok, wav_bytes
from test_dws_import import module, records


L = '/api/v1/leader'


def start_job(client, item, **overrides):
    """Submit a versioned transcription request, defaulting to no remote upload consent."""
    return client.post(L + '/recordings/' + item['id'] + '/transcription-jobs', json={
        'idempotency_key': uuid4().hex,
        'version': item['version'],
        'remote_upload_consent': False,
        **overrides,
    })


def test_unconfigured_provider_cannot_create_a_transcription_job(users):
    """An unconfigured provider rejects job creation without creating jobs or tasks."""
    client = users['leader']
    capability = ok(client.get(L + '/config'))['recording']['transcription']
    assert capability['provider'] == 'not_configured'
    assert capability['mode'] == 'disabled' and capability['configured'] is False
    assert capability['enabled'] is False and capability['external_upload_enabled'] is False
    item = ok(upload(client, recording(client)))
    response = start_job(client, item)
    assert response.status_code == 409
    assert response.json()['error']['code'] == 'ASR_PROVIDER_NOT_CONFIGURED'
    assert ok(client.get(L + '/transcription-jobs'))['items'] == []
    assert ok(client.get(L + '/tasks'))['total'] == 0


@pytest.mark.parametrize('forbidden', [
    {'provider': 'dws_minutes'},
    {'profile': 'synthetic-other-account'},
    {'url': 'https://example.invalid/forbidden'},
    {'task_uuid': 'synthetic-unapproved-remote-object'},
])
def test_client_cannot_select_transcription_identity_or_remote_target(users, forbidden):
    """Client-supplied provider identity or remote targets are rejected before job creation."""
    client = users['leader']
    item = ok(upload(client, recording(client)))
    response = start_job(client, item, **forbidden)
    assert response.status_code == 422
    assert ok(client.get(L + '/transcription-jobs'))['items'] == []


def test_other_leader_or_employee_cannot_start_job_for_owner_audio(users):
    """Foreign leaders and employees cannot start or list the owner's transcription jobs."""
    item = ok(upload(users['leader'], recording(users['leader'])))
    for viewer in (users['other'], users['employee']):
        assert start_job(viewer, item, remote_upload_consent=True).status_code in (403, 404)
    assert ok(users['other'].get(L + '/transcription-jobs'))['items'] == []
    assert users['employee'].get(L + '/transcription-jobs').status_code == 403


COMPLETE = {'state': 'complete', 'text': '请安装部小王在2026-10-28下午3点前完成合成检查。', 'pages': 1}


@pytest.fixture
def asr(users, tmp_path, monkeypatch):
    """Yield a synthetic bridge host with controlled responses, time, and bounded job-driving helpers."""
    from app.bridge_protocol import publish
    from app.asr_jobs import tick

    fixtures = tmp_path / 'asr-fixtures'
    fixtures.mkdir(mode=0o700)
    path = fixtures / 'asr-fixture.json'
    publish(path, {'default': {'upload': {'state': 'complete'}, 'reads': [COMPLETE]}})
    host_config = tmp_path / 'synthetic-asr-host.json'
    module('asr_admin').configure_asr(
        users['state'], host_config=host_config, fixture_dir=fixtures,
        profile='synthetic-corp:synthetic-user', read_limit=3, read_interval=20,
        initial_read_delay=0, job_ttl=600,
    )
    clock = [time.time()]
    monkeypatch.setattr(time, 'time', lambda: clock[0])
    tick()
    host = module('asr_host').ASRHost(host_config)
    host.step()

    def select(upload_result=None, reads=None):
        """Replace the fixture upload result and read sequence used by the host."""
        publish(path, {'default': {'upload': upload_result or {'state': 'complete'},
                                   'reads': reads if reads is not None else [COMPLETE]}}, replace=True)

    def advance(seconds=21):
        """Advance the fake clock and refresh the signed lease before stepping the host."""
        clock[0] += seconds
        tick()  # refresh the signed account lease before the worker heartbeat
        host.step()

    def current(job):
        """Return the owner's current public projection of a transcription job."""
        return ok(users['leader'].get(L + '/transcription-jobs/' + job['id']))

    def drive(job, until=('succeeded', 'needs_review', 'pending', 'unknown', 'failed', 'blocked'), steps=6):
        """Step reconciliation and host work until an expected state appears within the step bound."""
        for _ in range(steps):
            tick(); host.step(); tick()
            value = current(job)
            if value['state'] in until:
                return value
        raise AssertionError('bounded synthetic drive did not reach expected state: ' + str(value))

    yield {**users, 'host': host, 'host_config': host_config, 'select': select,
           'advance': advance, 'current': current, 'drive': drive, 'clock': clock}
    # Only the setup fixture's generated synthetic state is cleaned up.
    for name in ('asr-settings.json', 'dws-bridge.json'):
        (users['state'] / 'config' / name).unlink(missing_ok=True)
    for name in ('asr-bridge', 'import-bridge'):
        shutil.rmtree(users['state'] / name, ignore_errors=True)


def create(asr, *, sample=0, key=None):
    """Upload synthetic audio and return its recording, transcription job, and replayable request body."""
    item = ok(upload(asr['leader'], recording(asr['leader']), wav_bytes(sample)))
    body = {'idempotency_key': key or uuid4().hex, 'version': item['version'],
            'remote_upload_consent': False}
    job = ok(start_job(asr['leader'], item, **body))
    return item, job, body


def action(asr, job, name, **body):
    """Submit a versioned job action with a fresh idempotency key."""
    return asr['leader'].post(L + '/transcription-jobs/' + job['id'] + '/' + name, json={
        'idempotency_key': uuid4().hex, 'version': job['version'], **body,
    })


def assert_no_dispatch(asr):
    """Assert that transcription created neither execution tasks nor task requests."""
    assert ok(asr['leader'].get(L + '/tasks'))['total'] == 0
    assert not records('task') and not records('task_request')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_one_job_per_recording_and_server_audio_hash_with_strict_owner_scope(asr):
    """Repeated creation keeps one hash-bound job whose reads and actions remain owner-scoped."""
    item, job, body = create(asr)
    assert job['source']['audio_sha256'] == hashlib.sha256(wav_bytes()).hexdigest()
    assert job['source']['byte_size'] == len(wav_bytes())
    assert ok(start_job(asr['leader'], item, **body))['id'] == job['id']
    duplicate = start_job(asr['leader'], item, idempotency_key=uuid4().hex)
    assert duplicate.status_code == 409 or ok(duplicate)['id'] == job['id']
    assert len(ok(asr['leader'].get(L + '/transcription-jobs'))['items']) == 1
    for viewer in (asr['other'], asr['employee']):
        assert viewer.get(L + '/transcription-jobs/' + job['id']).status_code in (403, 404)
        for name in ('cancel', 'resume-read'):
            assert viewer.post(L + '/transcription-jobs/' + job['id'] + '/' + name,
                               json={'idempotency_key': uuid4().hex, 'version': job['version']}).status_code in (403, 404)
    assert ok(asr['other'].get(L + '/transcription-jobs'))['items'] == []


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_synthetic_complete_creates_one_labeled_review_draft_and_no_dispatch(asr):
    """A complete synthetic transcript creates one labeled review draft and never dispatches tasks."""
    _, job, _ = create(asr)
    value = asr['drive'](job)
    assert value['state'] in ('succeeded', 'needs_review') and value['review_required'] is True
    assert value['provider'] == {'name': 'synthetic_fixture', 'mode': 'synthetic_fixture', 'verified': False}
    assert value['transcript']['origin'] == 'synthetic_fixture'
    assert value['transcript']['completeness'] == 'full'
    draft = value['input']
    assert draft['state'] == 'draft' and draft['transcript_origin'] == 'synthetic_fixture'
    assert draft['recording_time_verified'] is False and draft['provider_completeness_verified'] is False
    assert len(records('input')) == 1
    # Reconciliation is local and must not reserve another upload or draft.
    asr['drive'](job)
    assert len(records('input')) == 1
    assert [e['operation'] for e in asr['host'].events] == ['upload', 'read']
    assert_no_dispatch(asr)


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_upload_unknown_without_id_never_reuploads_or_allows_read_or_sha_bypass(asr):
    # State-category replay of the supervisor public projection, not private wire.
    """An unknown upload outcome forbids retries, read resumption, and duplicate-audio bypasses."""
    asr['select'](upload_result={'state': 'unknown', 'code': 'ASR_UPLOAD_OUTCOME_UNKNOWN'})
    item, job, body = create(asr)
    value = asr['drive'](job)
    assert value['state'] == 'unknown' and value['remote_outcome_unknown'] is True
    assert value['remote']['task_uuid'] is None and value['input_id'] is None
    assert value['allowed_actions']['resume_read'] is False and value['retry']['allowed'] is False
    asr['advance']()
    value = asr['current'](job)
    assert action(asr, value, 'resume-read').status_code == 409
    assert ok(start_job(asr['leader'], item, **body))['id'] == job['id']
    same_audio = ok(upload(asr['leader'], recording(asr['leader'])))
    response = start_job(asr['leader'], same_audio)
    assert response.status_code == 409
    assert [e['operation'] for e in asr['host'].events] == ['upload']
    assert not records('input')
    cancelled = ok(action(asr, asr['current'](job), 'cancel'))
    assert cancelled['state'] == 'cancelled' and cancelled['remote_outcome_unknown'] is True
    assert_no_dispatch(asr)


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_only_explicit_pending_can_resume_same_id_read_after_interval(asr):
    """Verified pending reads resume only after the interval and reuse the same remote identifier."""
    from app.asr_jobs import root
    from app.bridge_protocol import read_private

    asr['select'](reads=[{'state': 'pending', 'retryable': True,
                         'evidence': 'explicit_provider_pending'}, COMPLETE])
    _, job, _ = create(asr)
    pending = asr['drive'](job)
    assert pending['state'] == 'pending' and pending['remote']['task_uuid']
    assert pending['allowed_actions']['resume_read'] is False
    assert action(asr, pending, 'resume-read').status_code == 409
    asr['advance']()
    pending = asr['current'](job)
    assert pending['allowed_actions']['resume_read'] is True
    resumed = ok(action(asr, pending, 'resume-read'))
    done = asr['drive'](resumed)
    assert done['input_id'] and done['remote'] == pending['remote']
    assert [e['operation'] for e in asr['host'].events] == ['upload', 'read', 'read']
    reads = [read_private(p)['payload'] for p in (root() / 'requests').glob('*.json')
             if read_private(p)['payload']['action'] == 'read']
    assert len(reads) == 2 and {r['resource_id'] for r in reads} == {pending['remote']['task_uuid']}
    assert_no_dispatch(asr)


@pytest.mark.parametrize('read', [
    {'state': 'unknown', 'code': 'ASR_TRANSCRIPT_EMPTY_UNCLASSIFIED'},
    {'state': 'complete', 'text': '', 'pages': 1},
    {'state': 'pending', 'retryable': True, 'evidence': 'unverified_wait_elapsed'},
])
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_empty_unknown_or_unverified_wait_never_grants_read_resume(asr, read):
    """Empty or unverified responses cannot create drafts or authorize further reads."""
    asr['select'](reads=[read])
    _, job, _ = create(asr)
    value = asr['drive'](job)
    assert value['state'] not in ('succeeded', 'needs_review', 'pending')
    assert value['input_id'] is None and value['transcript']['completeness'] == 'unknown'
    asr['advance']()
    value = asr['current'](job)
    assert value['allowed_actions']['resume_read'] is False
    assert value['retry']['allowed'] is False
    assert action(asr, value, 'resume-read').status_code == 409
    assert not records('input')
    assert_no_dispatch(asr)


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_pending_read_budget_is_bounded_and_never_restarts_upload(asr):
    """Pending reads stop at the configured attempt budget without repeating the upload."""
    asr['select'](reads=[{'state': 'pending', 'retryable': True,
                         'evidence': 'explicit_provider_pending'}])
    _, job, _ = create(asr)
    value = asr['drive'](job)
    for _ in range(2):
        asr['advance']()
        value = ok(action(asr, asr['current'](job), 'resume-read'))
        value = asr['drive'](value)
    assert value['state'] == 'failed' and value['read_attempts'] == 3
    assert value['allowed_actions']['resume_read'] is False
    operations = [e['operation'] for e in asr['host'].events]
    assert operations.count('upload') == 1 and operations.count('read') == 3
    assert_no_dispatch(asr)


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_expired_read_request_without_result_cannot_resume_by_elapsed_time(asr):
    """An expired unprocessed read stays unknown and cannot resume merely because time passed."""
    from app.asr_jobs import tick, root
    from app.bridge_protocol import read_private

    _, job, _ = create(asr)
    # Upload completes, then a read is reserved but the worker never processes it.
    tick(); asr['host'].step(); tick(); tick()
    requests = [read_private(p)['payload'] for p in (root() / 'requests').glob('*.json')]
    reads = [request for request in requests if request['action'] == 'read']
    assert len(reads) == 1
    read = reads[0]
    assert not (root() / 'results' / (read['attempt_id'] + '.json')).exists()
    asr['clock'][0] = read['expires_at'] + 1
    tick()
    value = asr['current'](job)
    assert value['state'] == 'unknown' and value['remote']['task_uuid']
    assert value['input_id'] is None
    asr['clock'][0] += 21
    tick()
    value = asr['current'](job)
    assert value['allowed_actions']['resume_read'] is False
    assert value['retry']['allowed'] is False
    assert action(asr, value, 'resume-read').status_code == 409
    assert [event['operation'] for event in asr['host'].events] == ['upload']
    assert not records('input')
    assert_no_dispatch(asr)


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_cancel_before_host_work_performs_no_upload(asr):
    """Cancellation before host execution prevents uploads and draft creation."""
    from app.asr_jobs import tick

    _, job, _ = create(asr)
    cancelled = ok(action(asr, job, 'cancel'))
    assert cancelled['state'] == 'cancelled' and cancelled['remote_outcome_unknown'] is False
    tick(); asr['host'].step(); tick()
    assert asr['host'].events == [] and not records('input')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_cancel_after_upload_started_preserves_unknown_and_rejects_late_result(asr, monkeypatch):
    """Cancellation during upload preserves uncertainty and prevents late draft creation."""
    from app.asr_jobs import tick

    _, job, _ = create(asr)
    host = asr['host']
    original_fixture = host.fixture
    cancelled = []

    def cancel_after_start(request):
        """Cancel the job on the first upload callback before returning the original fixture result."""
        if request['action'] == 'upload' and not cancelled:
            cancelled.append(ok(action(asr, asr['current'](job), 'cancel')))
        return original_fixture(request)

    monkeypatch.setattr(host, 'fixture', cancel_after_start)
    tick(); host.step(); tick()
    value = asr['current'](job)
    assert cancelled and value['state'] == 'cancelled'
    assert value['remote_outcome_unknown'] is True
    assert value['input_id'] is None and not records('input')
    assert [e['operation'] for e in host.events] == ['upload']


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_revocation_between_request_and_execution_blocks_old_authority(asr):
    """Revoking bridge control before execution blocks stale authority without host operations."""
    from app.asr_jobs import tick
    from app.bridge_protocol import revoke_control, BridgeError

    _, job, _ = create(asr)
    tick()
    revoke_control(asr['state'])
    with pytest.raises(BridgeError):
        asr['host'].step()
    tick()
    value = asr['current'](job)
    assert value['state'] in ('unknown', 'blocked')
    assert asr['host'].events == [] and not records('input')
    assert value['allowed_actions']['resume_read'] is False


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_claim_without_result_after_host_restart_never_repeats_upload(asr):
    """A persisted claim without a result becomes unknown after restart rather than uploading again."""
    from app.asr_jobs import tick, root
    from app.bridge_protocol import publish, read_private

    _, job, _ = create(asr)
    tick()
    requests = list((root() / 'requests').glob('*.json'))
    assert len(requests) == 1
    publish(root() / 'claimed' / requests[0].name, read_private(requests[0]))
    restarted = module('asr_host').ASRHost(asr['host_config'])
    restarted.step(); tick()
    value = asr['current'](job)
    assert value['state'] == 'unknown' and value['remote_outcome_unknown'] is True
    assert restarted.events == [] and asr['host'].events == []
    assert value['remote']['task_uuid'] is None and not records('input')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_revoked_pending_job_cannot_resume_after_wait(asr):
    """Revoked authority prevents a pending job from resuming even after its read interval."""
    from app.bridge_protocol import revoke_control
    from app.asr_jobs import tick

    asr['select'](reads=[{'state': 'pending', 'retryable': True,
                         'evidence': 'explicit_provider_pending'}])
    _, job, _ = create(asr)
    pending = asr['drive'](job)
    assert pending['state'] == 'pending'
    asr['clock'][0] += 21
    revoke_control(asr['state'])
    tick()
    value = asr['current'](job)
    assert value['allowed_actions']['resume_read'] is False
    assert action(asr, value, 'resume-read').status_code == 409
    assert [e['operation'] for e in asr['host'].events] == ['upload', 'read']


@pytest.mark.parametrize('pages', [0, 6])
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_invalid_transcript_page_budget_cannot_import_complete_draft(asr, pages):
    """Out-of-budget transcript page counts prevent draft import and task dispatch."""
    asr['select'](reads=[{**COMPLETE, 'pages': pages}])
    _, job, _ = create(asr)
    value = asr['drive'](job)
    assert value['state'] not in ('succeeded', 'needs_review') and value['input_id'] is None
    assert not records('input')
    assert_no_dispatch(asr)
