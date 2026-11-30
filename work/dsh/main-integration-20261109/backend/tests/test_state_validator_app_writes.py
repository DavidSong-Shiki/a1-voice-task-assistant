"""Guard startup and backup validation against every record kind written by app paths.
Release 20261113 rejected app-written archive_job_run markers and visibility_* grant
metadata at startup or backup time; this regression must never recur.
Synthetic employee/pilot/member state and visibility fakes exercise both validators:
personal_backup.validate_personal_state and owner-scoped state_cli.validate_db;
unknown kinds must be reported alongside their offending rows.
Backup/validate/restore/personal_admin prepare must pass; no real task, message,
recording, account, directory or database is touched."""
import asyncio
import json
import sqlite3
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select

from app_visibility_fake import visibility_fake  # noqa: F401
from test_admin_center import A, grant
from test_admin_delegate_grant import enable
from test_employee_lifecycle_events import assignment
from test_employee_owner import acknowledge, body, employee  # noqa: F401
from test_leader_console import ok
from test_member_full_open import login, members  # noqa: F401
from test_owner_dual_push import adapter, box, grant as push_grant, latest
from test_personal_pilot import pilot, prepare_in_fresh_local_process  # noqa: F401

E = '/api/v1/employee'
P = '/api/v1/demo-mvp'
DB = 'data/trial.sqlite3'


def _database(state):
    """Return the SQLite database path inside a personal state directory."""
    return Path(state) / DB


def _known_kinds():
    """Return all explicitly registered validator kinds, including session and instance rows."""
    from tools import state_cli
    return (set(state_cli.BUSINESS)
            | set(state_cli.PERSONAL_IDENTITIES)
            | set(state_cli.PERSONAL_BUSINESS)
            | set(state_cli.DIRECTORY_BUSINESS)
            | {state_cli.PERSONAL_LEADER_GRANT, 'mvp_session', 'demo_mvp_instance'})


def _assert_every_kind_covered(state):
    """Every persisted kind must have a validator rule; fail loudly otherwise."""
    with sqlite3.connect(_database(state)) as db:
        rows = [(kind, identifier, dedup) for kind, identifier, dedup in db.execute(
            'SELECT kind, id, dedup FROM records ORDER BY kind, id')]
    kinds = {kind for kind, _identifier, _dedup in rows}
    unknown = sorted(kind for kind in kinds
                     if kind not in _known_kinds() and not kind.startswith('trial_'))
    assert not unknown, (
        'tools/state_cli.py validate_db has no rule for record kind(s) that the app '
        'just wrote: ' + ', '.join(unknown) + '. Add each kind to BUSINESS / '
        'PERSONAL_BUSINESS / DIRECTORY_BUSINESS (or a dedicated validation branch) in '
        'tools/state_cli.py so startup validation can never reject app-written data. '
        'Offending rows (kind, id, dedup): '
        + json.dumps([row for row in rows if row[0] in unknown], ensure_ascii=False))
    return kinds


def _validate_state(pilot, *, state=None, instance_id=None):
    """Assert personal startup validation and the raw validator both pass."""
    from app import demo_mvp as m
    from app.personal_backup import personal_scope, validate_personal_state
    from tools.state_cli import validate_db

    state = Path(state or pilot.state)
    instance_id = instance_id or m.settings.instance_id
    counts, _actors = validate_personal_state(state, private_config=pilot.private_config)
    # The raw validator needs the same owner binding as the personal wrapper.
    with personal_scope(pilot.private_config):
        direct, _direct_actors = validate_db(_database(state), instance_id=instance_id)
    assert direct == counts, (direct, counts)
    return counts, _assert_every_kind_covered(state)


def _review(client, task, decision):
    """Submit a versioned acceptance decision and return the successful task view."""
    return ok(client.post(P + '/tasks/' + task['id'] + '/review', json={
        'version': task['version'],
        'decision': decision,
        'reason': '合成验收理由',
        'idempotency_key': uuid4().hex,
    }))


def _complete_task(employee):
    """Drive the real personal task lifecycle: ack, progress, return, accept."""
    client = employee['c']
    task = assignment(employee)
    task = acknowledge(client, task)
    progress = ok(client.post(E + '/tasks/' + task['id'] + '/progress',
                              json=body(task, progress_percent=100)))
    submitted = ok(client.post(E + '/tasks/' + task['id'] + '/progress',
                               json=body(progress, submit_for_acceptance=True,
                                         artifact='合成成果')))
    returned = _review(client, submitted, 'return')
    resubmitted = ok(client.post(E + '/tasks/' + task['id'] + '/progress',
                                 json=body(returned, submit_for_acceptance=True,
                                           artifact='合成补充')))
    completed = _review(client, resubmitted, 'accept')
    assert completed['status'] == 'completed'
    return completed


def _admin_settings_open(client):
    """Enable approval through admin settings and return the previous settings view."""
    current = ok(client.get(A + '/settings'))
    ok(client.put(A + '/settings', json={
        'version': current['version'], 'require_approval': True}))
    return current


def _open_member_access(pilot, *extra):
    """Run the member-access tool against synthetic pilot state and return its JSON result."""
    import os
    import subprocess

    backend = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env.update({
        'A1_RUNTIME_MODE': 'personal_pilot',
        'PILOT_PRIVATE_CONFIG': str(pilot.private_config),
        'TRIAL_STATE_DIR': str(pilot.state),
        'TRIAL_DATABASE_PATH': str(_database(pilot.state)),
    })
    result = subprocess.run(
        [sys.executable, str(backend / 'tools/open_member_access.py'),
         '--state-dir', str(pilot.state),
         '--private-config', str(pilot.private_config), *extra],
        cwd=backend, env=env, text=True, capture_output=True, timeout=60)
    assert result.returncode == 0, (result.stdout, result.stderr)
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_task_lifecycle_admin_archive_scheduler_and_index_writes_validate(employee):
    """Lifecycle, admin archive/restore, scheduler markers and rebuilt indexes must all validate."""
    from app import archive_job, archive_scheduler, demo_mvp as m, task_index
    from app.models import Record, Session

    task = _complete_task(employee)
    pilot = employee['pilot']
    grant(pilot)
    admin = pilot.login()[0]

    _admin_settings_open(admin)
    archive_settings = ok(admin.get(A + '/archive-settings'))
    saved = ok(admin.put(A + '/archive-settings', json={
        'version': archive_settings['version'], 'auto_archive_days': 30}))
    assert saved['auto_archive_days'] == 30 and saved['enabled'] is True

    archived = ok(admin.post(A + '/tasks/' + task['id'] + '/archive', json={
        'version': task['version'], 'idempotency_key': uuid4().hex}))
    assert archived['archived'] is True
    restored = ok(admin.post(A + '/tasks/' + task['id'] + '/restore', json={
        'version': archived['item']['version'], 'idempotency_key': uuid4().hex}))
    assert restored['archived'] is False

    with Session() as db:
        # Two ticks exercise the durable once-per-day scheduler marker.
        first = archive_scheduler.tick(db)
        second = archive_scheduler.tick(db)
        markers = [m.unpack(row) for row in db.scalars(
            select(Record).where(Record.kind == 'archive_job_run'))]
    assert len(markers) == 1, markers
    assert markers[0]['days'] == 30 and markers[0]['archived'] == 0
    assert first.get('ran') is True, first
    assert second.get('ran') is False and second.get('reason') == 'already-ran', second

    future = datetime.now(timezone.utc) + timedelta(days=10)
    with Session() as db:
        report = archive_job.run(db, days=1, now_at=future, apply=True)
    assert report['archived'] == 1, report

    with sqlite3.connect(_database(pilot.state)) as db:
        task_index.ensure_task_index(db)
        task_index.rebuild_marks(db)
        db.commit()
        assert db.execute('SELECT COUNT(*) FROM task_index WHERE record_id=?',
                          (task['id'],)).fetchone()[0] == 1
        assert db.execute('SELECT COUNT(*) FROM task_archive_marks WHERE record_id=?',
                          (task['id'],)).fetchone()[0] >= 1

    counts, kinds = _validate_state(pilot)
    assert counts['archive_job_run'] == 1
    assert {'task', 'audit', 'mvp_idempotency', 'admin_access', 'admin_settings',
            'admin_audit', 'archive_job_run'} <= kinds


def test_every_record_kind_written_by_app_has_a_validator_rule(employee):
    """Enumerate record kinds left by app writes; an unlisted kind fails loudly."""
    from app import archive_scheduler
    from app.models import Session

    pilot = employee['pilot']
    assignment(employee)
    grant(pilot)
    admin = pilot.login()[0]
    _admin_settings_open(admin)
    archive_settings = ok(admin.get(A + '/archive-settings'))
    ok(admin.put(A + '/archive-settings', json={
        'version': archive_settings['version'], 'auto_archive_days': 30}))
    with Session() as db:
        assert archive_scheduler.tick(db).get('ran') is True

    counts, kinds = _validate_state(pilot)
    assert counts['archive_job_run'] == 1
    assert {'task', 'audit', 'admin_access', 'admin_settings', 'admin_audit',
            'archive_job_run'} <= kinds, sorted(kinds)


def test_owner_push_queue_receipts_and_worker_writes_validate(employee):
    """Outbox, fake dispatch/query receipts and worker heartbeat writes must pass validation."""
    from app import demo_mvp as m, owner_push as push, owner_push_worker as worker
    from app.models import Record, Session

    pilot = employee['pilot']
    client = employee['c']
    push_grant(employee)
    task = assignment(employee)
    sender, _calls = adapter(employee)

    pending = box('employee')
    dispatched = asyncio.run(push.dispatch_one(pending[0], pending[1], sender=sender))
    assert dispatched['state'] == 'accepted' and dispatched['delivery_state'] == 'unverified'
    current = latest(pending[0])
    queried = asyncio.run(push.query_one(current[0], current[1], sender=sender))
    assert queried['delivery_state'] == 'platform_reported_read'

    receipts = ok(client.get(E + '/push/receipts'))['items']
    receipt = next(item for item in receipts if item['id'] == pending[0])
    assert receipt['task_id'] == task['id']
    assert receipt['delivery_state'] == 'platform_reported_read'

    asyncio.run(worker.run(threading.Event(), sender=sender, max_ticks=1))
    with Session() as db:
        heartbeats = [m.unpack(row) for row in db.scalars(
            select(Record).where(Record.kind == 'mvp_notice'))
            if m.unpack(row).get('owner_push_worker_status')]
    assert heartbeats and heartbeats[-1]['owner_scope_sha256'] == push.policy()[2]['owner_scope_sha256']
    assert ok(client.get(E + '/push/status'))['worker']['state']

    counts, kinds = _validate_state(pilot)
    assert counts['task'] == 1 and counts['mvp_notice'] >= 2
    assert {'task', 'mvp_notice', 'audit'} <= kinds


def test_delegate_visibility_and_open_member_access_tool_writes_validate(
        members, visibility_fake):
    """Grant/revoke, pending/applied visibility and member-access tool writes must all validate."""
    from app import app_visibility
    from app.models import Session

    pilot = members['pilot']
    grant(pilot)
    admin = login(members, pilot.cfg['owner_user_id'])
    member = members['ids']['MEMBER-A']
    url = A + '/members/' + member
    enable(admin, member)

    granted = ok(admin.post(url + '/delegate/grant', json={
        'version': 0, 'idempotency_key': uuid4().hex}))
    assert granted['item']['delegate_version'] is not None
    revoked = ok(admin.post(url + '/delegate/revoke', json={
        'version': granted['item']['delegate_version'],
        'idempotency_key': uuid4().hex,
        'handover_mode': 'keep'}))
    assert revoked['visibility']['state'] == 'synced', revoked
    again = ok(admin.post(url + '/delegate/grant', json={
        'version': revoked['item']['delegate_slot_version'],
        'idempotency_key': uuid4().hex}))
    visibility_fake.fail_write = True
    pending = ok(admin.post(url + '/delegate/revoke', json={
        'version': again['item']['delegate_version'],
        'idempotency_key': uuid4().hex,
        'handover_mode': 'keep'}))
    assert pending['visibility']['state'] == 'pending', pending
    _validate_state(pilot)  # pending visibility_* metadata must validate
    visibility_fake.fail_write = False
    with Session() as db:
        assert app_visibility.apply(db, pilot.cfg)['pending_cleared'] == 1

    _admin_settings_open(admin)
    opened = _open_member_access(pilot, '--apply')
    assert opened['state'] == 'opened' and opened['changed'] is True
    assert opened['require_approval'] is False

    counts, kinds = _validate_state(pilot)
    assert counts['personal_leader_grant'] == 1
    assert counts['admin_audit'] >= 2
    assert {'personal_leader_grant', 'admin_access', 'admin_settings', 'admin_audit',
            'leader_directory_control', 'leader_directory_snapshot'} <= kinds


def test_personal_backup_restore_validation_accepts_app_writes(employee, tmp_path):
    """App writes must survive backup, validation, restore and fresh personal_admin preparation."""
    from app import archive_scheduler
    from app.models import Session
    from app.personal_backup import (backup_personal, restore_personal,
                                     validate_backup_personal)
    from tools.state_cli import StateError, validate_backup

    pilot = employee['pilot']
    _complete_task(employee)
    grant(pilot)
    admin = pilot.login()[0]
    _admin_settings_open(admin)
    archive_settings = ok(admin.get(A + '/archive-settings'))
    ok(admin.put(A + '/archive-settings', json={
        'version': archive_settings['version'], 'auto_archive_days': 30}))
    with Session() as db:
        assert archive_scheduler.tick(db).get('ran') is True

    destination = tmp_path / 'guard-backup'
    target = tmp_path / 'guard-restored'
    backup_personal(pilot.state, destination, private_config=pilot.private_config)
    _database_backup, meta = validate_backup_personal(
        destination, private_config=pilot.private_config)
    assert meta['source_kind'] == 'personal_pilot_business_backup'
    # The generic backup reader must not accept a personal-scoped backup format.
    with pytest.raises(StateError, match='UNSUPPORTED_BACKUP_VERSION'):
        validate_backup(destination)

    restore_personal(destination, target, private_config=pilot.private_config)
    state_doc = prepare_in_fresh_local_process(pilot, target)
    counts, kinds = _validate_state(
        pilot, state=target, instance_id=state_doc['instance_id'])
    assert counts['archive_job_run'] == 1
    assert counts['task'] == 1
    assert 'archive_job_run' in kinds
    with sqlite3.connect(_database(target)) as db:
        assert db.execute("SELECT COUNT(*) FROM records "
                          "WHERE kind='personal_session'").fetchone()[0] == 0
