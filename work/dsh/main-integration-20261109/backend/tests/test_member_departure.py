"""Departure task classification, replay, archive preservation and completion.
Test member_departure through admin commands and task review hooks.
Synthetic admin state and task matrices cover archival, custody, replay, and validator compatibility without external notifications.
"""
import pytest
from sqlalchemy import text
from test_admin_center import admin, A  # noqa: F401
from test_personal_pilot import pilot  # noqa: F401
from test_leader_console import ok
from test_member_employment import command


def add_tasks():
    """Seed task and task-request combinations across creator, assignee, and terminal states."""
    from app.models import Session
    from app import admin_center as a
    from app import demo_mvp as m
    ids = []
    with Session() as db:
        for kind in ('task', 'task_request'):
            for role in ('assignee', 'creator'):
                for status in ('completed', 'cancelled', 'awaiting_acceptance', 'open'):
                    value = {'source_kind': m.SOURCE, 'synthetic': True, 'title': '合成任务', 'status': status,
                             'assignee': {'id': 'employee-a' if role == 'assignee' else 'employee-b', 'name': '合成'},
                             'created_by': {'id': 'employee-a' if role == 'creator' else 'employee-c', 'name': '合成'}}
                    row = a._record(db, kind, value)
                    ids.append((row.id, kind, role, status))
        db.commit()
    return ids


def test_four_categories_replay_custodian_revoke(admin, monkeypatch):
    """Classify departures once, update custodians, and revoke cases without clearing unknown sends."""
    pilot, client = admin
    ids = add_tasks()
    from app import member_departure as d
    from app.models import Session, Record
    from app.service import unpack
    notified = []
    monkeypatch.setattr(d, 'notify_case', lambda db, row: notified.append(row.id))
    preview = ok(client.get(A + '/members/employee-a/departure-preview'))
    assert preview['counts'] == {'assigned_closed': 4, 'assigned_open': 4, 'created_closed': 4, 'created_open': 4}
    data = ok(command(client, '/departure'))
    assert data['result'] == {'archived': 8, 'cases': 8, 'custody_required': 4}
    episode = data['member']['employment']['episode_id']
    assert len(notified) == 8
    assert ok(command(client, '/departure')) == data
    repeated = ok(command(client, '/departure', version=1, key='repeat-new-key-01'))
    assert repeated['member']['employment']['episode_id'] == episode
    assert len(notified) == 8
    with Session() as db:
        assert len(d.cases(db, episode)) == 8
        for identifier, kind, role, status in ids:
            value = unpack(db.get(Record, identifier))
            if status in ('completed', 'cancelled'):
                marks = value['archived_for']
                assert set(marks) == ({'employee-a', 'employee-c'} if role == 'assignee' else {'employee-a'})
                assert all(mark['reason'] == 'member_departed' and mark['episode_id'] == episode for mark in marks.values())
            else:
                assert 'archived_for' not in value
        for case in d.cases(db, episode):
            value = unpack(case)
            assert value['decider_id'] == ('employee-c' if value['role'] == 'assignee' else None)
    ok(client.patch(A + '/members/employee-b', json={'version': 0, 'enabled': True}))
    data = ok(command(client, '/custodian', version=1, key='custody-case-key-01', custodian_id='employee-b'))
    assert len(notified) == 12
    with Session() as db:
        for case in d.cases(db, episode):
            value = unpack(case)
            if value['role'] == 'creator':
                assert value['decider_id'] == 'employee-b'
    with Session() as db:
        case = d.cases(db, episode)[0]
        from app import admin_center as a
        outboxes = [a._record(db, 'mvp_notice', {
            'source_kind': 'demo_mvp', 'synthetic': True, 'owner_push_outbox': True,
            'event_type': 'member_departed', 'event_id': case.id, 'state': state})
            for state in ('pending', 'unknown')]
        outbox_ids = [row.id for row in outboxes]
        db.commit()
    # Revocation blocks pending sends but cannot reinterpret an unknown external outcome.
    revoked = ok(command(client, '/departure/revoke', version=2, key='revoke-case-key-01'))
    assert revoked['result'] == {'cases_revoked': 8}
    assert ok(command(client, '/departure/revoke', version=2, key='revoke-case-key-01')) == revoked
    with Session() as db:
        assert all(unpack(case)['status'] == 'revoked' for case in d.cases(db, episode))
        assert unpack(db.get(Record, outbox_ids[0]))['state'] == 'blocked'
        assert unpack(db.get(Record, outbox_ids[0]))['blocked_code'] == 'CASE_REVOKED'
        assert unpack(db.get(Record, outbox_ids[1]))['state'] == 'unknown'
        assert 'archived_for' in unpack(db.get(Record, ids[0][0]))
    from test_state_validator_app_writes import _validate_state
    _validate_state(pilot)


def test_complete_hook_preserves_manual_and_legacy(admin):
    """Preserve existing archive marks and make departure completion archival idempotent."""
    _, client = admin
    from app.models import Session, Record
    from app import demo_mvp as m, member_departure as d
    from app.service import unpack
    ids = add_tasks()
    with Session() as db:
        row = db.get(Record, ids[0][0])
        value = unpack(row)
        value['archived_for'] = {'employee-c': {'at': 'manual-time', 'by': {'id': 'employee-c', 'name': '合成'}}}
        m._cas(db, row, row.version, value)
        row = db.get(Record, ids[1][0])
        value = unpack(row)
        value.update(archived_at='legacy-time', archived_by={'id': 'employee-c', 'name': '合成'})
        m._cas(db, row, row.version, value)
        db.commit()
    ok(command(client, '/departure'))
    with Session() as db:
        row = db.get(Record, ids[0][0])
        assert unpack(row)['archived_for']['employee-c']['at'] == 'manual-time'
        assert unpack(db.get(Record, ids[1][0]))['archived_at'] == 'legacy-time'
        for identifier, _, role, status in ids:
            if status != 'awaiting_acceptance':
                continue
            row = db.get(Record, identifier)
            value = unpack(row)
            m.terminal_task(value, 'completed', '2026-11-23T00:00:00+00:00')
            m._cas(db, row, row.version, value)
            d.completed(db, row)
            marks = unpack(row)['archived_for']
            assert set(marks) == ({'employee-a', 'employee-c'} if role == 'assignee' else {'employee-a'})
            # Repeated completion must leave the already archived record version unchanged.
            version = row.version
            d.completed(db, row)
            assert row.version == version
        db.commit()


def test_self_assignee_and_departed_creator_have_no_decider(admin):
    """Leave cases undecided when the potential decider is the departing member or already departed."""
    _, client = admin
    from app import admin_center as a, demo_mvp as m, member_departure as d
    from app.models import Session
    from app.service import unpack
    ok(command(client, '/departure', member_id='employee-c', key='creator-depart-key'))
    with Session() as db:
        for creator in ('employee-a', 'employee-c'):
            a._record(db, 'task', {'source_kind': m.SOURCE, 'status': 'open', 'title': '合成',
                                  'assignee': {'id': 'employee-a', 'name': '合成'}, 'created_by': {'id': creator, 'name': '合成'}})
        db.commit()
    data = ok(command(client, '/departure'))
    with Session() as db:
        cases = d.cases(db, data['member']['employment']['episode_id'])
        assert len(cases) == 2 and all(unpack(case)['decider_id'] is None for case in cases)


def test_case_validator(admin):
    """Accept app-created departure cases and reject invalid status, task, role, resolution, or date fields."""
    _, client = admin
    add_tasks()
    data = ok(command(client, '/departure'))
    from app import member_departure as d
    from app.models import Session
    from app.service import unpack
    from tools.state_cli import validate_departure, StateError
    with Session() as db:
        row = d.cases(db, data['member']['employment']['episode_id'])[0]
        value = unpack(row)
        validate_departure(row.kind, value, row.dedup)
        for field, bad in [('status', 'bad'), ('task_kind', 'input'), ('role', 'bad'), ('resolution', {}), ('created_at', 'bad')]:
            with pytest.raises(StateError):
                validate_departure(row.kind, {**value, field: bad}, row.dedup)


def test_review_endpoint_runs_departure_completion_hook(admin):
    """Archive the completed departed-member task and its index marks once through task review."""
    pilot, client = admin
    from test_admin_center import make_task
    from app.models import Session, Record
    from app import demo_mvp as m
    from app.service import unpack
    task_id = make_task(pilot, client)
    with Session() as db:
        row = db.get(Record, task_id)
        value = unpack(row)
        value['status'] = 'awaiting_acceptance'
        m._cas(db, row, row.version, value)
        version = row.version
        db.commit()
    ok(command(client, '/departure'))
    payload = {'version': version, 'idempotency_key': 'completion-review-key',
               'decision': 'accept', 'reason': '合成验收'}
    response = ok(client.post('/api/v1/demo-mvp/tasks/' + task_id + '/review', json=payload))
    assert response['status'] == 'completed'
    assert ok(client.post('/api/v1/demo-mvp/tasks/' + task_id + '/review', json=payload)) == response
    with Session() as db:
        value = unpack(db.get(Record, task_id))
        assert set(value['archived_for']) == {'employee-a', 'pilot-owner'}
        marks = db.execute(text('SELECT user_id FROM task_archive_marks WHERE record_id=:id'), {'id': task_id}).scalars().all()
        assert set(marks) == {'employee-a', 'pilot-owner'}
