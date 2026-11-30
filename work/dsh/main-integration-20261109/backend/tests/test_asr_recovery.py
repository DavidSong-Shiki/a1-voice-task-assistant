"""Incremental recovery tests using only temporary state and signed fake receipts.
The fixtures exercise ASR admin/host seams with fake identity and transport.
RecoveryLab forbids Host.run; capture_lab permits only an allowlisted local child.
No real provider action is allowed. New offline recovery API cases are added
only after the integrator freezes them."""
import os
import copy
import hashlib
import json
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Timer
import time
from uuid import uuid4

import pytest

from test_leader_console import users, recording, upload, ok, wav_bytes
from test_dws_import import module, records


L = '/api/v1/leader'
FULL_TEXT = '请安装部小王在2026-10-28下午3点前完成合成恢复检查。'
_LOCAL_POPEN = subprocess.Popen


class RecoveryLab:
    """Hold isolated recording clients, signed bridge receipts and a controllable host."""
    def __repr__(self):
        """Return a representation that identifies the synthetic recovery boundary."""
        return '<RecoveryLab: isolated synthetic state; provider I/O forbidden>'

    def get(self, job):
        """Fetch and unwrap the current transcription job from the leader API."""
        return ok(self.leader.get(L + '/transcription-jobs/' + job['id']))

    def tick(self):
        """Advance the application-side ASR scheduler once."""
        from app.asr_jobs import tick
        tick()

    def requests(self, action=None):
        """Read private request payloads, optionally filtered by action."""
        from app.bridge_protocol import read_private
        values = [(path, read_private(path)['payload'])
                  for path in (self.spool / 'requests').glob('*.json')]
        return [(path, value) for path, value in values
                if action is None or value['action'] == action]

    def create(self, sample=0):
        """Upload synthetic audio and create a transcription job without remote consent."""
        item = ok(upload(self.leader, recording(self.leader), wav_bytes(sample)))
        job = ok(self.leader.post(L + '/recordings/' + item['id'] + '/transcription-jobs', json={
            'idempotency_key': uuid4().hex, 'version': item['version'],
            'remote_upload_consent': False,
        }))
        return item, job

    def reserve_read(self):
        """Drive a new job until exactly one read request is reserved."""
        item, job = self.create()
        self.tick(); self.host.step(); self.tick(); self.tick()
        reads = self.requests('read')
        assert len(reads) == 1
        return item, job, reads[0]

    def result(self, request_path):
        """Read the signed result payload corresponding to a bridge request."""
        from app.bridge_protocol import read_private
        return read_private(self.spool / 'results' / request_path.name)['payload']

    def replace_result(self, request_path, payload):
        """Replace a bridge result using the fixture's signing key."""
        from app.bridge_protocol import publish, signed
        publish(self.spool / 'results' / request_path.name,
                signed(payload, self.control['key']), replace=True)

    def no_dispatch(self):
        """Assert that recovery has created neither tasks nor task requests."""
        assert not records('task') and not records('task_request')


@pytest.fixture
def recovery_lab(users, tmp_path, monkeypatch):
    """Build temporary synthetic bridge state and prohibit real provider execution."""
    from app.bridge_protocol import publish, load_control
    from app.asr_jobs import root

    lab = RecoveryLab()
    lab.leader, lab.other, lab.employee = users['leader'], users['other'], users['employee']
    lab.state = users['state']  # conftest session state lives in this run's new --basetemp
    lab.fixture_dir = tmp_path / 'synthetic-recovery-provider'
    lab.fixture_dir.mkdir(mode=0o700)
    publish(lab.fixture_dir / 'asr-fixture.json', {'default': {
        'upload': {'state': 'complete'},
        'reads': [{'state': 'complete', 'text': FULL_TEXT, 'pages': 1}],
    }})
    lab.host_config = tmp_path / 'synthetic-recovery-host.json'
    module('asr_admin').configure_asr(
        lab.state, host_config=lab.host_config, fixture_dir=lab.fixture_dir,
        profile='synthetic-corp:synthetic-recovery-user', read_limit=3,
        read_interval=20, initial_read_delay=0, job_ttl=600,
    )
    lab.control = load_control(lab.state)
    assert lab.control['mode'] == 'synthetic_fixture'
    lab.clock = [time.time()]
    monkeypatch.setattr(time, 'time', lambda: lab.clock[0])
    host_type = module('asr_host').ASRHost

    def forbid_provider(*_args, **_kwargs):
        """Fail immediately if recovery reaches the real provider boundary."""
        pytest.fail('Recovery test must never invoke the real provider/CLI boundary')

    monkeypatch.setattr(host_type, 'run', forbid_provider)
    lab.host_type = host_type
    lab.tick()
    lab.host = host_type(lab.host_config)
    lab.host.step()
    lab.spool = root()
    yield lab
    # These are only this pytest process's generated synthetic directories/files.
    for name in ('asr-settings.json', 'dws-bridge.json'):
        (lab.state / 'config' / name).unlink(missing_ok=True)
    for name in ('asr-bridge', 'import-bridge'):
        shutil.rmtree(lab.state / name, ignore_errors=True)


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_recovery_environment_uses_independent_synthetic_admin_and_host(recovery_lab):
    """Ensure the recovery fixture exposes only unverified synthetic capabilities."""
    lab = recovery_lab
    capability = ok(lab.leader.get(L + '/config'))['recording']['transcription']
    assert capability['mode'] == 'synthetic_fixture'
    assert capability['verified'] is False and capability['external_upload_enabled'] is False
    assert lab.host.events == [] and lab.requests() == []


@pytest.mark.parametrize('field,wrong', [
    ('recording_id', '00000000-0000-0000-0000-000000000000'),
    ('audio_sha256', '0' * 64),
    ('leader_id', 'leader2'),
    ('generation', '0' * 32),
])
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_signed_upload_receipt_must_match_original_reserved_claim(recovery_lab, field, wrong):
    """Reject a signed upload receipt whose claim fields differ from the reservation."""
    lab = recovery_lab
    _, job = lab.create()
    lab.tick()
    path, request = lab.requests('upload')[0]
    mismatched = {**request, field: wrong}
    # Valid local test HMAC but a different claim binding must be rejected.
    lab.replace_result(path, {'request': mismatched, 'mode': 'synthetic_fixture',
                             'status': 'complete', 'task_uuid': 'synthetic-wrong-origin',
                             'size_bytes': request['byte_size'], 'verified': True})
    lab.tick()
    value = lab.get(job)
    assert value['state'] in ('unknown', 'blocked')
    assert value['remote']['task_uuid'] is None and value['input_id'] is None
    assert lab.host.events == [] and not records('input')
    lab.no_dispatch()


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_late_upload_success_receipt_cannot_rewrite_original_unknown_job(recovery_lab):
    """Keep an expired unknown upload unchanged when a late success receipt arrives."""
    lab = recovery_lab
    _, job = lab.create()
    lab.tick()
    path, request = lab.requests('upload')[0]
    lab.clock[0] = request['expires_at'] + 1
    lab.tick()
    before = lab.get(job)
    assert before['state'] == 'unknown' and before['remote_outcome_unknown'] is True
    lab.replace_result(path, {'request': request, 'mode': 'synthetic_fixture',
                             'status': 'complete', 'task_uuid': 'synthetic-late-object',
                             'size_bytes': request['byte_size'], 'verified': True})
    lab.tick()
    restarted = lab.host_type(lab.host_config)
    restarted.step(); lab.tick()
    after = lab.get(job)
    assert after['state'] == 'unknown' and after['version'] == before['version']
    assert after['remote_outcome_unknown'] is True and after['remote']['task_uuid'] is None
    assert restarted.events == [] and lab.host.events == []
    assert not records('input')
    lab.no_dispatch()


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_reserved_audio_hash_cannot_be_changed_before_worker_reads_file(recovery_lab):
    """Reject audio changed after its digest was reserved, without importing input."""
    lab = recovery_lab
    item, job = lab.create()
    lab.tick()
    path = lab.state / 'media' / (item['id'] + '-' + item['sha256'] + '.audio')
    changed = bytearray(wav_bytes())
    changed[-1] ^= 1
    assert len(changed) == item['byte_size']
    path.write_bytes(changed)  # corrupt only this test's freshly generated file
    lab.host.step(); lab.tick()
    value = lab.get(job)
    assert value['state'] not in ('succeeded', 'needs_review')
    assert value['input_id'] is None and lab.host.events == []
    assert not records('input')
    lab.no_dispatch()


@pytest.mark.parametrize('invalid', ['mode', 'resource', 'pagination', 'endpoint'])
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_read_receipt_provenance_and_completeness_cannot_be_injected(recovery_lab, invalid):
    """Reject read receipts with invalid provenance or incomplete transcript evidence."""
    lab = recovery_lab
    _, job, (path, _) = lab.reserve_read()
    lab.host.step()
    payload = copy.deepcopy(lab.result(path))
    if invalid == 'mode':
        payload['mode'] = 'live_dws'
    elif invalid == 'resource':
        payload['metadata']['resource_id'] = 'synthetic-unrelated-task'
    elif invalid == 'pagination':
        payload['transcript']['pagination_complete'] = False
    else:
        payload['transcript']['endpoint_exhausted'] = False
    lab.replace_result(path, payload)
    lab.tick()
    value = lab.get(job)
    assert value['state'] not in ('succeeded', 'needs_review')
    assert value['input_id'] is None and not records('input')
    lab.no_dispatch()


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_duplicate_completed_receipt_does_not_duplicate_source_or_import_audit(recovery_lab):
    """Replay a completed receipt without duplicating input, source or import audit records."""
    from app.service import unpack

    lab = recovery_lab
    _, job, (path, _) = lab.reserve_read()
    lab.host.step(); lab.tick()
    before = lab.get(job)
    assert before['input_id'] and before['input']['state'] == 'draft'
    audit_ids = {row.id for row in records('audit')
                 if unpack(row).get('event') == 'asr_transcript_imported'}
    input_ids = {row.id for row in records('input')}
    source_ids = {row.id for row in records('mvp_source')}
    payload = lab.result(path)
    lab.replace_result(path, payload)
    lab.tick(); lab.host.step(); lab.tick()
    after = lab.get(job)
    assert after['version'] == before['version'] and after['input_id'] == before['input_id']
    assert {row.id for row in records('input')} == input_ids
    assert {row.id for row in records('mvp_source')} == source_ids
    assert {row.id for row in records('audit')
            if unpack(row).get('event') == 'asr_transcript_imported'} == audit_ids
    assert len(audit_ids) == len(input_ids) == 1
    lab.no_dispatch()


class MockLiveLab(RecoveryLab):
    """Exercise live-mode transitions with synthetic identity and transport only."""
    def __repr__(self):
        """Return a representation that makes the mocked transport boundary explicit."""
        return '<MockLiveLab: live-mode state machine, fake identity and transport, zero external calls>'

    def create(self, sample=0):
        """Create a synthetic recording job with explicit remote-upload consent."""
        item = ok(upload(self.leader, recording(self.leader), wav_bytes(sample)))
        job = ok(self.leader.post(L + '/recordings/' + item['id'] + '/transcription-jobs', json={
            'idempotency_key': uuid4().hex, 'version': item['version'],
            'remote_upload_consent': True,
        }))
        return item, job

    def drive(self, job, steps=6):
        """Drive a job through bounded host/scheduler steps until a terminal state is reached."""
        for _ in range(steps):
            self.tick(); self.host.step(); self.tick()
            value = self.get(job)
            if value['state'] in ('succeeded', 'needs_review', 'unknown', 'failed', 'blocked'):
                return value
        raise AssertionError('bounded mock-live drive did not finish')


@pytest.fixture
def mock_live(users, tmp_path, monkeypatch):
    """Build live-mode trial state with fake binding, responses and a frozen clock."""
    from app.bridge_protocol import publish, load_control, read_private
    from app.asr_jobs import root
    from test_dws_import import basic, transcript

    lab = MockLiveLab()
    lab.app = users['app']
    lab.leader, lab.other, lab.employee = users['leader'], users['other'], users['employee']
    lab.state = users['state']
    lab.fixture_dir = tmp_path / 'mock-identity-fixture'
    lab.fixture_dir.mkdir(mode=0o700)
    lab.host_config = tmp_path / 'mock-live-host.json'
    lab.sha = hashlib.sha256(wav_bytes()).hexdigest()
    admin = module('asr_admin')
    native_bind = module('admin').configure

    def synthetic_identity_bind(state, **kwargs):
        # Exercise configure_asr's actual live_trial validation and config output;
        # replace only the native credential/pinned-CLI binding with local fake
        # identities. No real config_dir, binary checks, or credentials are used.
        """Replace native binding with synthetic credentials while retaining live-trial validation."""
        kwargs['fixture_dir'] = lab.fixture_dir
        kwargs['config_dir'] = None
        result = native_bind(state, **kwargs)
        control = read_private(state / 'config/dws-bridge.json')
        host = read_private(lab.host_config)
        control['mode'] = host['mode'] = 'live_dws'
        host['fixture_dir'] = None
        publish(state / 'config/dws-bridge.json', control, replace=True)
        publish(lab.host_config, host, replace=True)
        return result

    monkeypatch.setattr(admin, 'configure', synthetic_identity_bind)
    lab.admin = admin
    lab.authorization = dict(
        host_config=lab.host_config, profile='synthetic-corp:synthetic-live-trial',
        live_trial=True, verified=False, upload_contract_enabled=True,
        verification_ref='TEST-ONLY-authorized-single-new-sample',
        allowed_audio_sha256=[lab.sha], read_limit=3, read_interval=20,
        initial_read_delay=0, job_ttl=600,
    )
    admin.configure_asr(lab.state, **lab.authorization)
    lab.control = load_control(lab.state)
    assert lab.control['mode'] == 'live_dws'
    lab.clock = [time.time()]
    monkeypatch.setattr(time, 'time', lambda: lab.clock[0])
    lab.calls = []
    lab.behavior = {'unknown_upload': False, 'basic_failure': False}
    host_type = module('asr_host').ASRHost

    def mock_run(_host, request, kind):
        """Return controlled upload, metadata or transcript results and record each fake call."""
        from app.bridge_protocol import BridgeError
        lab.calls.append({'kind': kind, 'job_id': request['job_id'],
                          'attempt_id': request['attempt_id'],
                          'resource_id': request['resource_id']})
        remote = 'test-live-response-' + request['job_id']
        if kind == 'asr-upload':
            if lab.behavior['unknown_upload']:
                raise BridgeError('DWS_COMMAND_FAILED')
            # Fixed v1.0.65 +upload is legacy-only: RuntimeContext.Output writes
            # this business map directly. Earlier ok/outcome/data wrapping was
            # an unverified test assumption; its frozen source is retained.
            response = {
                'operation': 'minutes.upload', 'complete': True, 'verified': True,
                'taskUuid': remote, 'sizeBytes': request['byte_size'],
                'uploadAttempts': 1, 'completeAttempts': 2,
            }
            hook = lab.behavior.get('after_upload_response')
            if hook:
                hook(request)
            return response
        if kind == 'basic':
            if lab.behavior['basic_failure']:
                raise BridgeError('DWS_COMMAND_FAILED')
            return basic(request['resource_id'])
        assert kind == 'transcript'
        return transcript(request['resource_id'], FULL_TEXT)

    def forbid_process(*_args, **_kwargs):
        """Fail immediately if a mock-live scenario attempts to launch a real process."""
        pytest.fail('Mock-live tests must never execute a real subprocess/CLI')

    monkeypatch.setattr(host_type, 'run', mock_run)
    monkeypatch.setattr(subprocess, 'Popen', forbid_process)
    lab.host_type = host_type
    lab.tick()
    lab.host = host_type(lab.host_config)
    lab.host.step()
    lab.spool = root()
    yield lab
    for name in ('asr-settings.json', 'dws-bridge.json'):
        (lab.state / 'config' / name).unlink(missing_ok=True)
    for name in ('asr-bridge', 'import-bridge'):
        shutil.rmtree(lab.state / name, ignore_errors=True)


@pytest.mark.parametrize('invalid', [
    {'allowed_audio_sha256': []},
    {'allowed_audio_sha256': ['0' * 64, '1' * 64]},
    {'verification_ref': ''},
    {'upload_contract_enabled': False},
    {'verified': True},
])
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_live_trial_configuration_requires_unique_sha_explicit_authorization_and_write_gate(mock_live, invalid):
    """Reject trial configuration without one authorized digest and the explicit write gate."""
    lab = mock_live
    with pytest.raises((ValueError, RuntimeError)):
        lab.admin.configure_asr(lab.state, **{**lab.authorization, **invalid})
    assert lab.calls == []


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_unverified_trial_is_explicit_single_sample_and_still_requires_consent(mock_live):
    """Expose a one-sample unverified trial but reject uploads without per-recording consent."""
    lab = mock_live
    cap = ok(lab.leader.get(L + '/config'))['recording']['transcription']
    assert cap['provider'] == 'dws_minutes' and cap['mode'] == 'live_dws'
    assert cap['verified'] is False and cap['enabled'] is True
    assert cap['trial_only'] is True and cap['max_uploads'] == 1
    assert cap['external_upload_enabled'] is True and cap['per_recording_consent_required'] is True
    assert '单样本' in cap['notice'] and '未' in cap['notice']
    item = ok(upload(lab.leader, recording(lab.leader)))
    response = lab.leader.post(L + '/recordings/' + item['id'] + '/transcription-jobs', json={
        'idempotency_key': uuid4().hex, 'version': item['version'],
        'remote_upload_consent': False,
    })
    assert response.status_code == 422
    assert response.json()['error']['code'] == 'REMOTE_UPLOAD_CONFIRMATION_REQUIRED'
    assert lab.calls == []


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_trial_scope_rejects_audio_outside_authorized_sha(mock_live):
    """Reject audio outside the authorized trial digest before any provider call."""
    lab = mock_live
    item = ok(upload(lab.leader, recording(lab.leader), wav_bytes(1)))
    response = lab.leader.post(L + '/recordings/' + item['id'] + '/transcription-jobs', json={
        'idempotency_key': uuid4().hex, 'version': item['version'],
        'remote_upload_consent': True,
    })
    assert response.status_code == 403
    assert lab.calls == []


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_live_mode_upload_and_read_wire_yields_provider_review_draft_with_source_chain(mock_live):
    """Import a mocked live transcript as a review draft with its full source chain."""
    lab = mock_live
    _, job = lab.create()
    value = lab.drive(job)
    assert value['state'] in ('succeeded', 'needs_review') and value['review_required'] is True
    assert value['provider'] == {'name': 'dws_minutes', 'mode': 'live_dws', 'verified': False}
    expected_id = 'test-live-response-' + job['id']
    chain = value['source_chain']
    assert chain['provider'] == 'dws_minutes' and chain['audio_sha256'] == lab.sha
    assert chain['remote_id_origin'] == 'upload_response'
    assert chain['upload_attempt_id'] and chain['upload_outcome'] == 'complete'
    assert chain['account_binding_verified'] is True
    assert value['remote']['task_uuid'] == expected_id
    assert value['transcript']['origin'] == 'provider' and value['transcript']['completeness'] == 'full'
    draft = value['input']
    assert draft['state'] == 'draft' and draft['transcript_origin'] == 'provider'
    assert draft['transcription_provider'] == 'dws_minutes'
    assert draft['source_authenticity'] == 'dws_live_asr_read'
    assert draft['provider_task_uuid'] == expected_id and draft['audio_sha256'] == lab.sha
    assert draft['recording_time_verified'] is False
    assert [c['kind'] for c in lab.calls] == ['asr-upload', 'basic', 'transcript']
    assert {c['resource_id'] for c in lab.calls if c['kind'] != 'asr-upload'} == {expected_id}
    # This is mocked transport, not an assertion that real ASR is verified.
    lab.no_dispatch()


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_trial_generation_rejects_second_recording_even_after_first_succeeded(mock_live):
    """Keep same-recording replay idempotent while rejecting a second trial recording."""
    lab = mock_live
    item, job = lab.create()
    assert lab.drive(job)['input_id']
    # Same recording remains idempotent before the generation budget rejection.
    same = lab.leader.post(L + '/recordings/' + item['id'] + '/transcription-jobs', json={
        'idempotency_key': uuid4().hex, 'version': item['version'],
        'remote_upload_consent': True,
    })
    assert ok(same)['id'] == job['id']
    second = ok(upload(lab.leader, recording(lab.leader)))
    response = lab.leader.post(L + '/recordings/' + second['id'] + '/transcription-jobs', json={
        'idempotency_key': uuid4().hex, 'version': second['version'],
        'remote_upload_consent': True,
    })
    assert response.status_code == 409
    assert response.json()['error']['code'] == 'ASR_TRIAL_UPLOAD_BUDGET_EXHAUSTED'
    assert sum(c['kind'] == 'asr-upload' for c in lab.calls) == 1


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_concurrent_recording_requests_cannot_create_two_jobs_for_one_trial_generation(mock_live):
    """Allow exactly one concurrent job reservation for a trial generation."""
    from fastapi.testclient import TestClient

    lab = mock_live
    items = [ok(upload(lab.leader, recording(lab.leader))) for _ in range(2)]
    barrier = Barrier(2)

    def compete(item):
        """Submit one synchronized recording request using a separate authenticated client."""
        client = TestClient(lab.app)
        client.cookies.update(lab.leader.cookies)
        client.headers['X-CSRF-Token'] = lab.leader.headers['X-CSRF-Token']
        try:
            barrier.wait(timeout=5)
            return client.post(L + '/recordings/' + item['id'] + '/transcription-jobs', json={
                'idempotency_key': uuid4().hex, 'version': item['version'],
                'remote_upload_consent': True,
            })
        finally:
            client.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(compete, items))
    assert sorted(response.status_code for response in responses) == [200, 409]
    assert len(ok(lab.leader.get(L + '/transcription-jobs'))['items']) == 1
    assert lab.calls == []


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_host_persistent_scope_claim_blocks_different_job_after_worker_rebuild(mock_live):
    """Keep a persisted trial claim effective after rebuilding the worker."""
    from app.bridge_protocol import publish, signed, read_private

    lab = mock_live
    _, job = lab.create()
    lab.tick(); lab.host.step(); lab.tick()
    first_path, first_request = lab.requests('upload')[0]
    assert sum(c['kind'] == 'asr-upload' for c in lab.calls) == 1
    second_job = str(uuid4())
    forged = {**first_request, 'job_id': second_job,
              'attempt_id': hashlib.sha256((second_job + ':upload:1').encode()).hexdigest()[:32]}
    second_path = lab.spool / 'requests' / (forged['attempt_id'] + '.json')
    publish(second_path, signed(forged, lab.control['key']))
    # Rebuilding the worker must not erase the persistent single-upload claim.
    restarted = lab.host_type(lab.host_config)
    restarted.step()
    result = read_private(lab.spool / 'results' / second_path.name)['payload']
    assert result['status'] != 'complete'
    assert result['code'] == 'ASR_TRIAL_UPLOAD_BUDGET_EXHAUSTED'
    assert sum(c['kind'] == 'asr-upload' for c in lab.calls) == 1


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_uploaded_remote_id_is_checkpointed_and_retained_when_following_basic_fails(mock_live):
    """Retain the upload checkpoint and remote identifier when the following read fails."""
    from app.bridge_protocol import read_private, verified

    lab = mock_live
    lab.behavior['basic_failure'] = True
    _, job = lab.create()
    lab.tick(); lab.host.step(); lab.tick()
    path = lab.spool / 'checkpoints' / (job['id'] + '.json')
    checkpoint = verified(read_private(path), lab.control['key'])
    expected_id = 'test-live-response-' + job['id']
    assert checkpoint['task_uuid'] == expected_id and checkpoint['audio_sha256'] == lab.sha
    assert checkpoint['job_id'] == job['id'] and checkpoint['generation'] == lab.control['generation']
    assert [call['kind'] for call in lab.calls] == ['asr-upload']
    value = lab.drive(job)
    assert value['state'] in ('unknown', 'failed', 'blocked') and value['input_id'] is None
    assert value['remote']['task_uuid'] == expected_id
    assert value['source_chain']['remote_id_origin'] == 'upload_response'
    assert value['allowed_actions']['resume_read'] is False
    assert sum(c['kind'] == 'asr-upload' for c in lab.calls) == 1
    lab.no_dispatch()


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_revocation_after_mock_upload_response_keeps_checkpoint_but_never_imports(mock_live):
    """Retain the upload checkpoint after revocation without importing the transcript."""
    from app.bridge_protocol import revoke_control, read_private, verified

    lab = mock_live
    lab.behavior['after_upload_response'] = lambda _: revoke_control(lab.state)
    _, job = lab.create()
    lab.tick(); lab.host.step(); lab.tick()
    checkpoint = verified(read_private(lab.spool / 'checkpoints' / (job['id'] + '.json')),
                          lab.control['key'])
    assert checkpoint['task_uuid'] == 'test-live-response-' + job['id']
    assert checkpoint['audio_sha256'] == lab.sha
    value = lab.get(job)
    assert value['state'] in ('unknown', 'blocked')
    assert value['remote_outcome_unknown'] is True
    assert value['allowed_actions']['resume_read'] is False
    assert value['input_id'] is None and not records('input')
    assert [call['kind'] for call in lab.calls] == ['asr-upload']
    lab.no_dispatch()


@pytest.mark.parametrize('field,wrong', [
    ('task_uuid', 'synthetic-unrelated-task'),
    ('audio_sha256', '0' * 64),
    ('job_id', '00000000-0000-0000-0000-000000000000'),
    ('generation', '0' * 32),
])
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_live_read_requires_checkpoint_bound_to_remote_id_sha_job_and_generation(mock_live, field, wrong):
    """Reject reads when any remote identifier, digest, job or generation binding is altered."""
    from app.bridge_protocol import read_private, verified, publish, signed

    lab = mock_live
    _, job = lab.create()
    lab.tick(); lab.host.step(); lab.tick()
    path = lab.spool / 'checkpoints' / (job['id'] + '.json')
    checkpoint = verified(read_private(path), lab.control['key'])
    checkpoint[field] = wrong
    publish(path, signed(checkpoint, lab.control['key']), replace=True)
    value = lab.drive(job)
    assert value['state'] not in ('succeeded', 'needs_review') and value['input_id'] is None
    assert [call['kind'] for call in lab.calls] == ['asr-upload']
    lab.no_dispatch()


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_mock_live_unknown_never_reuploads_and_trial_budget_survives_new_recording(mock_live):
    """Keep unknown uploads unretried and preserve the trial budget across recordings."""
    lab = mock_live
    lab.behavior['unknown_upload'] = True
    _, job = lab.create()
    value = lab.drive(job)
    assert value['state'] == 'unknown' and value['remote_outcome_unknown'] is True
    assert value['remote']['task_uuid'] is None and value['input_id'] is None
    assert value['source_chain']['remote_id_origin'] == 'unknown'
    assert value['source_chain']['upload_outcome'] == 'unknown'
    next_item = ok(upload(lab.leader, recording(lab.leader)))
    response = lab.leader.post(L + '/recordings/' + next_item['id'] + '/transcription-jobs', json={
        'idempotency_key': uuid4().hex, 'version': next_item['version'],
        'remote_upload_consent': True,
    })
    assert response.status_code == 409
    restarted = lab.host_type(lab.host_config)
    restarted.step(); lab.tick()
    assert sum(c['kind'] == 'asr-upload' for c in lab.calls) == 1
    assert not records('input')
    lab.no_dispatch()


def upload_business():
    """Synthetic values with the exact map keys returned by alignment.go:432."""
    return {'operation': 'minutes.upload', 'complete': True,
            'sessionId': 'TEST-PRIVATE-SESSION-ONLY', 'taskUuid': 'test-returned-task',
            'sizeBytes': 364, 'uploadAttempts': 1, 'completeAttempts': 2, 'verified': True}


def test_pinned_upload_success_is_top_level_business_map_not_search_envelope():
    """Accept the pinned top-level upload business map and retain its identifier and size."""
    from app.asr_result import upload_payload

    payload = upload_business()
    result = upload_payload(payload)
    assert result['operation'] == 'minutes.upload'
    assert result['taskUuid'] == payload['taskUuid'] and result['sizeBytes'] == 364


@pytest.mark.parametrize('shape', [
    {'ok': True, 'outcome': 'success', 'data': upload_business()},
    {'ok': False, 'outcome': 'failure', 'data': upload_business()},
    {**upload_business(), 'ok': False, 'outcome': 'failure'},
    {**upload_business(), 'error': {'reason': 'write_outcome_unknown'}},
    {'data': upload_business()},
    {'data': {'data': upload_business()}},
    {'result': upload_business()},
    {**upload_business(), 'operation': 'minutes.upload_and_analyze'},
    [upload_business()],
])
def test_unproven_envelopes_and_explicit_failure_cannot_fallback_to_business_map(shape):
    """Reject unproven wrappers, explicit failures and unsupported upload shapes."""
    from app.asr_result import upload_payload
    from app.bridge_protocol import BridgeError

    with pytest.raises(BridgeError, match='ASR_UPLOAD_UNVERIFIED'):
        upload_payload(shape)


@pytest.fixture
def capture_lab(mock_live, tmp_path, monkeypatch):
    """Run only an allowlisted local Python child, never the configured CLI.

    This exercises the real Host.run subprocess/capture path. No DWS process or
    network command is executed; native identity binding is still simulated.
    """
    lab = mock_live
    dummy = tmp_path / 'non-executable-synthetic-binary-hash-input'
    dummy.write_bytes(b'TEST ONLY: never executed')
    lab.host.config.update(binary=str(dummy), binary_sha256=hashlib.sha256(dummy.read_bytes()).hexdigest(),
                           binary_assets=[], dws_config_dir=str(tmp_path / 'unused-synthetic-config'))
    lab.child = {'case': 'success', 'stderr': b'TEST-PRIVATE-STDERR-CANARY', 'sleep': 0}
    lab.launched = []
    allowed = []

    def command(request, kind):
        """Build an allowlisted child command for the requested synthetic capture failure mode."""
        assert kind == 'asr-upload', 'capture tests must stop before basic/transcript'
        business = {**upload_business(), 'taskUuid': 'test-live-response-' + request['job_id'],
                    'sizeBytes': request['byte_size']}
        case = lab.child['case']
        if case == 'invalid_json':
            stdout = b'{TEST-PRIVATE-INVALID-JSON'
        elif case == 'wrong_shape':
            stdout = b'{"unexpected":"TEST-PRIVATE-WRONG-SHAPE"}'
        else:
            stdout = json.dumps(business).encode()
        code = ('import sys,time\n'
                'sys.stdout.buffer.write(' + repr(stdout) + ');sys.stdout.flush()\n'
                'sys.stderr.buffer.write(' + repr(lab.child['stderr']) + ');sys.stderr.flush()\n'
                'time.sleep(' + repr(lab.child['sleep']) + ')\n'
                'sys.exit(' + ('7' if case == 'nonzero' else '0') + ')\n')
        argv = [sys.executable, '-B', '-c', code]
        allowed.append(argv)
        lab.expected_stdout = stdout
        return argv

    def only_local_python(argv, *args, **kwargs):
        """Launch only a previously allowlisted Python command with shell execution disabled."""
        assert argv in allowed and argv[0] == sys.executable and argv[1:3] == ['-B', '-c']
        assert kwargs.get('shell') is False
        lab.launched.append('allowlisted-local-python')
        return _LOCAL_POPEN(argv, *args, **kwargs)

    monkeypatch.setattr(lab.host, 'command', command)
    monkeypatch.setattr(subprocess, 'Popen', only_local_python)
    real_run = module('host').Host.run
    monkeypatch.setattr(lab.host, 'run', lambda request, kind: real_run(lab.host, request, kind))
    return lab


def assert_private_capture(lab, request, *, returncode, complete):
    """Assert that captured bytes and metadata remain private and outside business state."""
    from app.bridge_protocol import read_private

    directory = lab.host_config.parent / 'command-results' / (request['attempt_id'] + '-asr-upload')
    assert not directory.is_relative_to(lab.state)
    assert directory.stat().st_mode & 0o777 == 0o700
    for name in ('stdout.bin', 'stderr.bin', 'meta.json'):
        assert (directory / name).stat().st_mode & 0o777 == 0o600
    assert (directory / 'stdout.bin').read_bytes() == lab.expected_stdout
    assert (directory / 'stderr.bin').read_bytes() == lab.child['stderr']
    metadata = read_private(directory / 'meta.json')
    assert metadata['private_only'] is True and metadata['state'] == 'captured'
    assert metadata['complete_output'] is complete
    if returncode is not None:
        assert metadata['returncode'] == returncode
    assert not list(lab.state.rglob('stdout.bin')) and not list(lab.state.rglob('stderr.bin'))
    return directory


@pytest.mark.parametrize('case', ['success', 'nonzero', 'invalid_json', 'wrong_shape'])
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_command_capture_precedes_decode_status_and_upload_shape_validation(capture_lab, case):
    """Persist private output before validating exit status, JSON or upload response shape."""
    lab = capture_lab
    lab.child['case'] = case
    _, job = lab.create()
    lab.tick()
    _, request = lab.requests('upload')[0]
    lab.host.step(); lab.tick()
    assert_private_capture(lab, request, returncode=7 if case == 'nonzero' else 0, complete=True)
    value = lab.get(job)
    if case == 'success':
        assert value['remote']['task_uuid'] == 'test-live-response-' + job['id']
    else:
        assert value['state'] == 'unknown' and value['input_id'] is None
    public = json.dumps(value)
    assert 'TEST-PRIVATE' not in public and 'command-results' not in public
    assert len(lab.launched) == 1 and not records('input')
    lab.no_dispatch()


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_command_capture_keeps_partial_output_when_deadline_interrupts_child(capture_lab):
    """Keep partial private output when the authorization deadline interrupts a child."""
    lab = capture_lab
    lab.child['sleep'] = 10
    _, job = lab.create()
    lab.tick()
    _, request = lab.requests('upload')[0]
    # The child writes its bounded bytes immediately. Advance only the fake
    # authorization clock while it remains alive; no real ten-second wait.
    timer = Timer(0.3, lambda: lab.clock.__setitem__(0, lab.clock[0] + 130))
    timer.start()
    try:
        lab.host.step()
    finally:
        timer.cancel(); timer.join()
    lab.tick()
    assert_private_capture(lab, request, returncode=None, complete=False)
    value = lab.get(job)
    assert value['state'] == 'unknown' and value['input_id'] is None
    assert 'TEST-PRIVATE' not in json.dumps(value)
    assert len(lab.launched) == 1
    lab.no_dispatch()


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_capture_reservation_failure_stops_before_launch_or_success(capture_lab, monkeypatch):
    """Stop before launching a child if private capture reservation fails."""
    lab = capture_lab

    def unavailable(*_args):
        """Simulate failure to allocate private command capture storage."""
        raise OSError('TEST synthetic private capture allocation unavailable')

    monkeypatch.setattr(lab.host, 'begin_capture', unavailable)
    _, job = lab.create()
    lab.tick(); lab.host.step(); lab.tick()
    value = lab.get(job)
    assert value['state'] == 'unknown' and value['input_id'] is None
    assert lab.launched == [] and value['remote']['task_uuid'] is None
    lab.no_dispatch()


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_capture_persistence_failure_cannot_continue_to_decode_or_following_read(capture_lab, monkeypatch):
    """Leave upload outcome unknown if captured metadata cannot be persisted."""
    lab = capture_lab
    capture_globals = lab.host.finish_capture.__func__.__globals__
    original_publish = capture_globals['publish']

    def reject_captured_metadata(path, payload, **kwargs):
        """Reject only completed capture metadata while allowing other publications."""
        if path.name == 'meta.json' and payload.get('state') == 'captured':
            raise OSError('TEST synthetic capture metadata persistence failure')
        return original_publish(path, payload, **kwargs)

    monkeypatch.setitem(capture_globals, 'publish', reject_captured_metadata)
    _, job = lab.create()
    lab.tick(); lab.host.step(); lab.tick()
    value = lab.get(job)
    assert value['state'] == 'unknown' and value['input_id'] is None
    assert len(lab.launched) == 1 and value['remote']['task_uuid'] is None
    assert 'TEST synthetic' not in json.dumps(value)
    lab.no_dispatch()
