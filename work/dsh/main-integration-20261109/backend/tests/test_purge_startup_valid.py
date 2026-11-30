"""Verify offline purges preserve real personal startup validation.
Employee and personal-pilot fixtures complete tasks using synthetic app writes in temporary state.
The real validator must accept apply results and still reject missing audit provenance.
No external delivery is used.
"""
import json
import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest

from test_employee_owner import employee  # noqa: F401
from test_personal_pilot import pilot  # noqa: F401
from test_state_validator_app_writes import _complete_task, _database, _validate_state
from tools import purge_people_tasks, state_cli


def _apply_to_completed_task(employee):
    """Complete a task, plan and apply its purge, and validate state before and after."""
    task = _complete_task(employee)
    pilot = employee['pilot']
    _validate_state(pilot)
    database = _database(pilot.state)
    person_id = task['assignee']['id']
    assert person_id == employee['own']
    # The shared state fixture survives between tests; each plan is exclusive.
    suffix = uuid4().hex
    dry_out = Path(pilot.state) / f'purge-startup-dry-{suffix}.json'
    apply_out = Path(pilot.state) / f'purge-startup-apply-{suffix}.json'
    args = ['--database', str(database), '--state-dir', str(pilot.state),
            '--person-id', person_id]
    assert purge_people_tasks.main(args + ['--out', str(dry_out)]) == 0
    plan = json.loads(dry_out.read_text())
    assert not plan['blockers'], plan
    assert task['id'] in plan['record_ids']['task']
    assert plan['delete_counts']['task'] >= 1
    assert {'input', 'mvp_source', 'mvp_notice', 'mvp_receipt', 'mvp_idempotency'} <= set(plan['record_ids'])
    assert purge_people_tasks.main(args + [
        '--out', str(apply_out), '--apply',
        '--expect-tasks', str(plan['delete_counts'].get('task', 0)),
        '--expect-requests', str(plan['delete_counts'].get('task_request', 0)),
    ]) == 0
    applied = json.loads(apply_out.read_text())
    assert applied['apply']['committed'] is True
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT id FROM records WHERE id=?', (task['id'],)).fetchone() is None
    # Validate through the real startup contract after apply, beyond the purge tool reference checks.
    _validate_state(pilot)
    return pilot, applied


def test_purge_apply_keeps_personal_state_startup_valid(employee):
    """Apply a purge to a completed synthetic task and keep startup validation passing."""
    _apply_to_completed_task(employee)


def test_startup_validation_catches_audit_without_provenance(employee):
    """Prove real startup validation rejects a purge audit after provenance is removed."""
    from app import demo_mvp as m
    from app.personal_backup import personal_scope

    pilot, applied = _apply_to_completed_task(employee)
    with sqlite3.connect(_database(pilot.state)) as db:
        audits = [(identifier, json.loads(raw)) for identifier, raw in db.execute(
            "SELECT id, data FROM records WHERE kind='audit'")]
        matching = [(identifier, data) for identifier, data in audits
                    if data.get('action') == 'people_tasks_purged'
                    and data['details']['plan_sha256'] == applied['apply']['audit_plan_sha256']]
        assert len(matching) == 1
        identifier, data = matching[0]
        assert data.pop('source_kind') == 'demo_mvp'
        assert data['synthetic'] is True
        db.execute('UPDATE records SET data=? WHERE id=?', (json.dumps(data), identifier))
    with personal_scope(pilot.private_config):
        with pytest.raises(state_cli.StateError, match='^UNSUPPORTED_RECORD_PROVENANCE$'):
            state_cli.validate_db(_database(pilot.state), instance_id=m.settings.instance_id)
