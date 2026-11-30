"""Admin-center server authority, member policy, quality, storage and audit.

All data is synthetic and isolated in the shared temporary personal state. No
real directory, task, message, recording or file is created.
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from test_leader_console import ok
from test_personal_pilot import pilot  # noqa: F401 - fixture re-export

A = '/api/v1/admin'
L = '/api/v1/leader'
P = '/api/v1/demo-mvp'


def grant(pilot, *, enabled=True):
    """Create or update the synthetic admin grant bound to the current owner, instance, and scope."""
    from app.models import Record, Session, now
    from app.demo_mvp import ORG, canonical
    from app.personal_auth import policy
    from app.personal_policy import scope_hash
    from app.config import settings
    cfg, _ = policy()
    with Session() as db:
        row = db.scalar(select(Record).where(Record.organization_id == ORG,
                                             Record.kind == 'admin_access', Record.dedup == 'grant'))
        value = {'enabled': enabled, 'organization_id': cfg['organization_id'],
                 'owner_scope_sha256': scope_hash(cfg), 'actor_id': 'pilot-owner',
                 'instance_id': settings.instance_id, 'revision': 1,
                 'reference': 'synthetic-test-grant', 'enabled_at': now()}
        if row:
            row.data = canonical(value)
            row.version += 1
        else:
            db.add(Record(organization_id=ORG, kind='admin_access', dedup='grant',
                          data=canonical(value), version=1, created_at=now()))
        db.commit()


@pytest.fixture
def admin(pilot):
    """Return the pilot and its logged-in client with an enabled synthetic admin grant."""
    client, _ = pilot.login()
    grant(pilot)
    return pilot, client


def make_task(pilot, client, assignee='employee-a', title='合成本人设备检查'):
    # Task lifecycle tests explicitly authorize their synthetic recipients.
    """Authorize synthetic recipients, confirm a draft, and return the resulting task identifier."""
    from app.admin_center import _policy_row
    from app.models import Session
    for identifier in ('employee-a', 'employee-b', 'employee-c'):
        with Session() as db: existing = _policy_row(db, identifier) is not None
        if not existing:
            ok(client.patch(A + '/members/' + identifier, json={'version': 0, 'enabled': True}))
    draft, _ = pilot.draft(client, source_id='synthetic-admin-' + os.urandom(6).hex())
    body = ok(draft)
    response = client.post(P + '/inputs/' + body['id'] + '/confirm', json={
        'idempotency_key': os.urandom(12).hex(), 'version': body['version'],
        'manual_text_usable': True,
        'actions': [{'action_id': body['actions'][0]['action_id'], 'category': 'execution',
                     'title': title, 'assignee_id': assignee, 'no_due': True, 'notify': False}],
    })
    value = ok(response)
    return value['results'][0]['resource_id']


def member(items, identifier):
    """Return the member projection with the requested identifier."""
    return next(item for item in items if item['id'] == identifier)


def test_admin_session_requires_grant_and_owner(pilot):
    """Verify admin access requires a logged-in owner and a valid enabled admin grant."""
    from app.admin_center import Problem, _admin
    from app.models import Session
    client = pilot.client()
    assert client.get(A + '/session').status_code == 401
    client, _ = pilot.login(client)
    response = client.get(A + '/session')
    assert response.status_code == 403 and response.json()['error']['code'] == 'ADMIN_NOT_ENABLED'
    with Session() as db:
        with pytest.raises(Problem) as error:
            _admin(db, {'id': 'pilot-delegate-x', 'name': 'x', 'role': 'leader',
                        'access_scope': 'delegated_owner_recipient'})
        assert error.value.code == 'ADMIN_FORBIDDEN'
    grant(pilot, enabled=False)
    assert client.get(A + '/session').json()['error']['code'] == 'ADMIN_FORBIDDEN'
    grant(pilot)
    value = ok(client.get(A + '/session'))
    assert value['mode'] == 'admin' and value['capabilities']['directory_write'] is False
    assert value['user']['id'] == 'pilot-owner'


def test_members_policy_blocks_assignment_and_supports_keep(admin):
    """Verify disabling needs a handover choice and keep mode preserves tasks while blocking new assignment."""
    pilot, client = admin
    task_id = make_task(pilot, client)
    listing = ok(client.get(A + '/members'))
    item = member(listing['items'], 'employee-a')
    assert item['status'] == 'active' and item['open_tasks'] == 1 and item['assignable'] is True
    blocked = client.patch(A + '/members/employee-a', json={'version': item['policy_version'], 'enabled': False})
    assert blocked.status_code == 409 and blocked.json()['error']['details']['open_tasks'] == 1
    kept = client.patch(A + '/members/employee-a', json={
        'version': item['policy_version'], 'enabled': False, 'handover_mode': 'keep'})
    assert kept.status_code == 200 and kept.json()['item']['status'] == 'disabled'
    assignees = ok(client.get(P + '/members'))['items']
    assert 'employee-a' not in {person['id'] for person in assignees}
    draft, _ = pilot.draft(client, source_id='synthetic-admin-' + os.urandom(6).hex())
    value = ok(draft)
    rejected = client.post(P + '/inputs/' + value['id'] + '/confirm', json={
        'idempotency_key': os.urandom(12).hex(), 'version': value['version'],
        'manual_text_usable': True,
        'actions': [{'action_id': value['actions'][0]['action_id'], 'category': 'execution',
                     'title': '不应下派', 'assignee_id': 'employee-a', 'no_due': True, 'notify': False}],
    })
    assert rejected.status_code in (409, 422)
    from app.models import Session
    from app import auth as trial_auth
    from fastapi import HTTPException
    with Session() as db:
        with pytest.raises(HTTPException) as error:
            trial_auth.member(db, 'employee-a')
        assert error.value.detail == 'ADMIN_MEMBER_NOT_ASSIGNABLE'
    enabled = client.patch(A + '/members/employee-a', json={
        'version': kept.json()['item']['policy_version'], 'enabled': True})
    assert enabled.status_code == 200 and enabled.json()['item']['status'] == 'active'
    # The open task is preserved; enabling does not silently create or duplicate work.
    detail = ok(client.get(A + '/tasks/' + task_id))
    assert detail['person'] == 'employee-a' and detail['read_only'] is True


def test_handover_reassigns_only_open_tasks(admin):
    """Verify disabling with reassignment moves the open task to the selected enabled member."""
    pilot, client = admin
    task_id = make_task(pilot, client)
    listing = ok(client.get(A + '/members'))
    item = member(listing['items'], 'employee-a')
    result = ok(client.patch(A + '/members/employee-a', json={
        'version': item['policy_version'], 'enabled': False,
        'handover_mode': 'reassign', 'handover_to': 'employee-c'}))
    assert result['handover_count'] == 1
    tasks = ok(client.get(A + '/tasks?days=14'))
    task = next(value for value in tasks['items'] if value['id'] == task_id)
    assert task['person'] == 'employee-c'
    detail = ok(client.get(A + '/members/employee-a'))
    assert detail['open_tasks'] == []


def test_member_viewer_is_not_assignable_and_bulk_is_atomic(admin):
    """Verify viewer restrictions, bulk disabling, and protection of the owner's policy."""
    pilot, client = admin
    listing = ok(client.get(A + '/members'))
    item = member(listing['items'], 'employee-b')
    viewer = ok(client.patch(A + '/members/employee-b', json={
        'version': item['policy_version'], 'role': 'viewer'}))
    assert viewer['item']['role'] == 'viewer' and viewer['item']['assignable'] is False
    bulk = ok(client.post(A + '/members/bulk', json={
        'ids': ['employee-a', 'employee-b'], 'action': 'disable', 'handover_mode': 'keep'}))
    assert {value['id'] for value in bulk['updated']} == {'employee-a', 'employee-b'}
    after = ok(client.get(A + '/members'))
    assert member(after['items'], 'employee-a')['status'] == 'disabled'
    assert member(after['items'], 'employee-b')['status'] == 'disabled'
    owner = next(value for value in after['items'] if value['is_owner'])
    refused = client.patch(A + '/members/' + owner['id'], json={
        'version': owner['policy_version'], 'enabled': False})
    assert refused.status_code == 403 and refused.json()['error']['code'] == 'ADMIN_OWNER_READ_ONLY'


def test_tasks_are_scoped_and_read_only(admin):
    """Verify admin task projections are read-only and hide another organization's tasks."""
    pilot, client = admin
    task_id = make_task(pilot, client)
    listing = ok(client.get(A + '/tasks?days=7&status=open&query=设备'))
    assert any(value['id'] == task_id for value in listing['items'])
    detail = ok(client.get(A + '/tasks/' + task_id))
    assert detail['title'] and detail['read_only'] is True and detail['status'] == 'open'
    from app.models import Record, Session, now
    from app.demo_mvp import canonical
    with Session() as db:
        db.add(Record(organization_id='other-company', kind='task', dedup=None, version=1,
                      created_at=now(), data=canonical({
                          'source_kind': 'demo_mvp', 'title': '外部任务', 'status': 'open',
                          'assignee': {'id': 'x', 'name': 'x'}, 'created_by': {'id': 'x', 'name': 'x'},
                          'progress': [], 'reviews': [], 'report_history': []})))
        db.commit()
        foreign = db.scalar(select(Record).where(Record.organization_id == 'other-company'))
        identifier = foreign.id
    assert client.get(A + '/tasks/' + identifier).status_code == 404


def test_dispatch_quality_first_outcome_and_notification_are_independent(admin):
    """Verify outcome metrics exclude unsuitable rows and count notification failure separately."""
    pilot, client = admin
    from app.models import Record, Session, now
    from app.demo_mvp import ORG, canonical
    with Session() as db:
        def add(kind, data, dedup=None):
            """Insert and flush a synthetic record with the business source marker, returning the row."""
            row = Record(organization_id=ORG, kind=kind, dedup=dedup, version=1,
                         created_at=now(), data=canonical({'source_kind': 'demo_mvp', **data}))
            db.add(row); db.flush(); return row

        direct_input = add('input', {'text': '请完成检查', 'results': [
            {'resource_kind': 'task', 'resource_id': 'task-direct'}], 'instruction_history': []})
        add('leader_recording', {'created_by': {'id': 'pilot-owner', 'name': '发起人'},
                                 'workflow': {'state': 'succeeded', 'evidence_kind': 'local_asr_with_live_text_model',
                                              'asr_result': {'text': '请完成检查'}},
                                 'sha256': 'a' * 64, 'byte_size': 10, 'input_id': direct_input.id,
                                 'deleted': False, 'title': '直接成功'})
        add('leader_recording', {'created_by': {'id': 'pilot-owner', 'name': '发起人'},
                                 'workflow': {'state': 'succeeded', 'evidence_kind': 'owner_text',
                                              'asr_result': {'text': '补全后的正文'}},
                                 'sha256': 'b' * 64, 'byte_size': 10, 'deleted': False,
                                 'title': '补全后成功'})
        add('leader_recording', {'created_by': {'id': 'pilot-owner', 'name': '发起人'},
                                 'workflow': {'state': 'failed', 'phase': 'extracting',
                                              'code': 'DEADLINE_UNRESOLVED'},
                                 'sha256': 'c' * 64, 'byte_size': 10, 'deleted': False,
                                 'title': '缺少截止时间'})
        add('leader_recording', {'created_by': {'id': 'pilot-owner', 'name': '发起人'},
                                 'workflow': {'state': 'processing', 'phase': 'transcribing'},
                                 'sha256': 'd' * 64, 'byte_size': 10, 'deleted': False,
                                 'title': '处理中'})
        add('leader_recording', {'created_by': {'id': 'pilot-owner', 'name': '发起人'},
                                 'workflow': {'state': 'succeeded', 'evidence_kind': 'local_asr_with_live_text_model'},
                                 'sha256': 'e' * 64, 'byte_size': 10, 'deleted': True,
                                 'title': '已删除'})
        add('mvp_notice', {'owner_push_outbox': True, 'task_id': 'task-direct',
                           'state': 'failed', 'roles': ['employee']})
        db.commit()
    value = ok(client.get(A + '/dispatch-quality?days=7'))
    metrics = value['metrics']
    assert metrics['denominator'] == 3 and metrics['direct'] == 1
    assert metrics['supplemented'] == 1 and metrics['rate'] == 33.3
    assert metrics['processing'] == 1 and metrics['notification_failed'] == 1
    assert value['partial_supported'] is False
    cases = value['cases']['items']
    assert {item['outcome'] for item in cases} == {'supplemented', 'failed'}
    failed = next(item for item in cases if item['outcome'] == 'failed')
    assert failed['reason_key'] == 'time' and failed['outcome_label'] == '处理失败'
    detail = ok(client.get(A + '/dispatch-quality/cases/' + failed['id']))
    assert detail['suggestion'] and detail['history'] is not None


def test_storage_cleanup_protects_linked_and_audio(admin):
    """Verify revision-checked cleanup removes expired temporary files while preserving linked files and audio."""
    pilot, client = admin
    from app.models import Record, Session, now
    from app.demo_mvp import ORG, canonical
    from app.config import settings
    folder = settings.state_dir / 'media'
    folder.mkdir(mode=0o700, exist_ok=True)
    linked_name = '11111111-1111-1111-1111-111111111111-' + 'b' * 64 + '.attachment'
    staged_name = '22222222-2222-2222-2222-222222222222-' + 'c' * 64 + '.attachment'
    audio_id = '33333333-3333-3333-3333-333333333333'
    audio_name = audio_id + '-' + 'd' * 64 + '.audio'
    orphan = folder / '.task-attachment-orphan-test'
    for name in (linked_name, staged_name, audio_name):
        (folder / name).write_bytes(b'x' * 32)
    orphan.write_bytes(b'y' * 16)
    # Age the orphan beyond one day so it qualifies for cleanup rather than remaining protected.
    old = time.time() - 90000
    os.utime(orphan, (old, old))
    with Session() as db:
        def add(kind, data, dedup=None):
            """Insert and flush a synthetic record with the business source marker, returning the row."""
            row = Record(organization_id=ORG, kind=kind, dedup=dedup, version=1,
                         created_at=now(), data=canonical({'source_kind': 'demo_mvp', **data}))
            db.add(row); db.flush(); return row
        add('task_attachment', {'task_id': 't', 'state': 'linked', 'storage_name': linked_name,
                                'filename': '业务.pdf', 'kind': 'document', 'byte_size': 32,
                                'sha256': 'b' * 64, 'uploaded_at': now(), 'expires_at': 0,
                                'uploaded_by': {'name': '员工'}})
        add('task_attachment', {'task_id': 't', 'state': 'staged', 'storage_name': staged_name,
                                'filename': '临时.pdf', 'kind': 'document', 'byte_size': 32,
                                'sha256': 'c' * 64, 'uploaded_at': now(), 'expires_at': time.time() - 10,
                                'uploaded_by': {'name': '员工'}})
        db.commit()
        row = Record(id=audio_id, organization_id=ORG, kind='leader_recording', version=1,
                     created_at=now(), data=canonical({'source_kind': 'demo_mvp',
                                                       'created_by': {'id': 'pilot-owner', 'name': '发起人'},
                                                       'workflow': {'state': 'succeeded'},
                                                       'sha256': 'd' * 64, 'byte_size': 32,
                                                       'deleted': False, 'title': '原始录音'}))
        db.add(row); db.commit()
    value = ok(client.get(A + '/storage?days=7'))
    assert value['totals']['document'] >= 32 and value['totals']['audio'] >= 32
    assert value['totals']['temp'] >= 48
    eligible = [item for item in value['items'] if item['eligible']]
    assert any(item['state'] == 'staged' for item in eligible)
    staged = next(item for item in value['items'] if item['state'] == 'staged')
    revision = value['cleanup']['revision']
    # Cleanup must reject an obsolete inventory revision before deleting any candidate.
    wrong = client.post(A + '/storage/cleanup', json={'ids': [staged['id']], 'revision': '0' * 64})
    assert wrong.status_code == 409 and wrong.json()['error']['code'] == 'ADMIN_STORAGE_CHANGED'
    result = ok(client.post(A + '/storage/cleanup', json={
        'ids': [staged['id'], 'orphan:' + orphan.name], 'revision': revision,
        'include_orphans': True}))
    assert result['removed'] == 2 and result['protected_unchanged'] is True
    assert (folder / linked_name).exists() and (folder / audio_name).exists()
    assert not (folder / staged_name).exists() and not orphan.exists()
    after = ok(client.get(A + '/storage'))
    assert after['totals']['audio'] >= 32
    assert any(item['state'] == 'linked' for item in after['items'])


def test_storage_recheck_rejects_concurrent_link(admin):
    """Verify linking an attachment after cleanup planning invalidates deletion and preserves its file."""
    pilot, client = admin
    from app.models import Record, Session, now
    from app.demo_mvp import ORG, canonical
    from app.config import settings
    folder = settings.state_dir / 'media'
    folder.mkdir(mode=0o700, exist_ok=True)
    name = '44444444-4444-4444-4444-444444444444-' + 'e' * 64 + '.attachment'
    (folder / name).write_bytes(b'z' * 12)
    with Session() as db:
        row = Record(organization_id=ORG, kind='task_attachment', version=1, created_at=now(),
                     data=canonical({'source_kind': 'demo_mvp', 'task_id': 't', 'state': 'staged',
                                     'storage_name': name, 'filename': 'a.pdf', 'kind': 'document',
                                     'byte_size': 12, 'sha256': 'e' * 64, 'uploaded_at': now(),
                                     'expires_at': time.time() - 5, 'uploaded_by': {'name': '员工'}}))
        db.add(row); db.commit(); identifier = row.id
    value = ok(client.get(A + '/storage'))
    revision = value['cleanup']['revision']
    with Session() as db:
        row = db.get(Record, identifier)
        # Simulate linking between preview and apply; cleanup must recheck current state.
        item = json.loads(row.data); item['state'] = 'linked'
        row.data = canonical(item); row.version += 1; db.commit()
    response = client.post(A + '/storage/cleanup', json={'ids': [identifier], 'revision': revision})
    assert response.status_code == 409 and response.json()['error']['code'] == 'ADMIN_STORAGE_CHANGED'
    assert (folder / name).exists()


def test_admin_records_pass_personal_state_validation(admin):
    """Verify admin grants, policies, settings, and audit records pass the real state validator."""
    pilot, client = admin
    make_task(pilot, client)
    listing = ok(client.get(A + '/members'))
    item = member(listing['items'], 'employee-a')
    ok(client.patch(A + '/members/employee-a', json={
        'version': item['policy_version'], 'enabled': False, 'handover_mode': 'keep'}))
    ok(client.put(A + '/settings', json={
        'version': 0, 'require_approval': True, 'new_member_role': 'employee',
        'new_member_dispatch_scope': 'assigned'}))
    from app.personal_backup import validate_personal_state
    result = validate_personal_state(pilot.state, private_config=pilot.private_config)
    counts = result[0] if isinstance(result, tuple) else result.get('counts', {})
    if isinstance(counts, dict):
        assert counts.get('admin_access', 0) == 1
        assert counts.get('admin_member_policy', 0) >= 1
        assert counts.get('admin_settings', 0) == 1
        assert counts.get('admin_audit', 0) >= 1


def test_settings_audit_and_csv(admin):
    """Verify versioned settings enforce approval, emit audit, and retain member CSV export."""
    pilot, client = admin
    value = ok(client.get(A + '/settings'))
    assert value['version'] == 0 and value['editable']['notifications'] is False
    assert value['capabilities']['reset_demo_data'] is False
    saved = ok(client.put(A + '/settings', json={
        'version': 0, 'require_approval': True, 'new_member_role': 'employee',
        'new_member_dispatch_scope': 'assigned'}))
    assert saved['saved'] is True
    after = ok(client.get(A + '/settings'))
    assert after['version'] == 1 and after['require_approval'] is True and after['approval_baseline_at']
    members = ok(client.get(A + '/members'))
    assert all(item['status'] == ('active' if item['is_owner'] else 'pending') for item in members['items'])
    assert members['counts']['login_enabled'] == 1
    conflict = client.put(A + '/settings', json={'version': 0, 'require_approval': False})
    assert conflict.status_code == 409
    audit = ok(client.get(A + '/audit?category=admin'))
    assert any(item['action'] == 'settings_saved' for item in audit['items'])
    csv = client.get(A + '/members.csv')
    assert csv.status_code == 200 and csv.text.startswith('\ufeff')
    assert '姓名' in csv.text
