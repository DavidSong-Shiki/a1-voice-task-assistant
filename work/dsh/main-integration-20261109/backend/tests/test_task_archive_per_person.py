"""Test per-person archive marks, archive prompts and acceptance notices (item 13).
The employee/admin fixtures use shared temporary personal state; standalone SQLite
fixtures exercise the index tool. All tasks, reviews, notices and outboxes are synthetic.
One user's archive or dismissal must not change the other user's view.
No external provider is called.
"""
import io
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import select, text

from test_admin_center import admin
from test_employee_lifecycle_events import assignment, outboxes
from test_employee_owner import acknowledge, body, employee
from test_leader_console import ok
from test_personal_pilot import pilot  # noqa: F401 - fixture re-export
from test_task_completion_trend import _force, _review, _stored, _submit
from test_task_index import BACKEND, RECORDS_SCHEMA, _json, _run_tool, _seed_database

A = '/api/v1/admin'
L = '/api/v1/leader'
E = '/api/v1/employee'
P = '/api/v1/demo-mvp'


def _key():
    """Return a fresh idempotency key for a synthetic write."""
    return uuid4().hex


def _accept(task_id, *, at=None, decision='accept'):
    """Give a synthetic completed task an acceptance review without providers."""
    stamp = at or datetime.now(timezone.utc).isoformat()
    _force(task_id, {
        'status': 'completed' if decision == 'accept' else 'returned',
        'completed_at': stamp if decision == 'accept' else None,
        'reviews': [{'decision': decision, 'reason': '合成验收理由',
                     'author': {'id': 'pilot-owner', 'name': '合成领导'},
                     'updated_at': stamp}],
    })


def _marks_row(identifier):
    """Return ordered user archive marks for one persisted record."""
    from app.models import Session
    with Session() as db:
        return db.execute(text(
            'SELECT user_id, archived_at FROM task_archive_marks'
            ' WHERE record_id=:id ORDER BY user_id'), {'id': identifier}).all()


def test_per_person_archive_keeps_the_other_party_active(employee):
    """Archiving/restoring for one party must preserve the other party's archive state."""
    lab = employee
    client = lab['c']
    task = lab['seed']()
    _accept(task['id'])
    _, version = _stored(task['id'])
    leader = ok(client.post(L + '/tasks/' + task['id'] + '/archive',
                            json={'version': version, 'idempotency_key': _key()}))
    assert leader['archived'] is True
    value, version = _stored(task['id'])
    assert lab['own'] not in value['archived_for']
    assert 'pilot-owner' in value['archived_for']

    # The leader's personal filter must not hide the task from the receiver.
    active = ok(client.get(E + '/tasks?scope=active'))
    assert task['id'] in {item['id'] for item in active['items']}
    detail = ok(client.get(E + '/tasks/' + task['id']))
    assert detail['archived'] is False and detail['archive_prompt']['eligible'] is True
    employee_history = ok(client.get(E + '/tasks?scope=history'))
    assert task['id'] not in {item['id'] for item in employee_history['items']}

    archived = ok(client.post(E + '/tasks/' + task['id'] + '/archive',
                              json={'version': version, 'idempotency_key': _key()}))
    assert archived['archived'] is True
    value, version = _stored(task['id'])
    assert set(value['archived_for']) == {lab['own'], 'pilot-owner'}
    leader_history = ok(client.get(L + '/tasks?scope=history'))
    assert task['id'] in {item['id'] for item in leader_history['items']}
    employee_history = ok(client.get(E + '/tasks?scope=history'))
    assert task['id'] in {item['id'] for item in employee_history['items']}

    # Restoring one person keeps the other person's mark intact.
    restored = ok(client.post(L + '/tasks/' + task['id'] + '/restore',
                              json={'version': version, 'idempotency_key': _key()}))
    assert restored['archived'] is False
    value, version = _stored(task['id'])
    assert set(value['archived_for']) == {lab['own']}
    assert task['id'] in {item['id'] for item in ok(client.get(L + '/tasks?scope=active'))['items']}
    assert task['id'] in {item['id'] for item in ok(client.get(E + '/tasks?scope=history'))['items']}
    assert task['id'] not in {item['id'] for item in ok(client.get(E + '/tasks?scope=active'))['items']}


def test_legacy_shared_archive_reads_for_both_parties_and_restore_migrates(employee):
    """Restoring legacy shared history must migrate marks while keeping the other party archived."""
    lab = employee
    client = lab['c']
    task = lab['seed']()
    _force(task['id'], {'status': 'completed',
                        'completed_at': datetime.now(timezone.utc).isoformat(),
                        'archived_at': datetime.now(timezone.utc).isoformat(),
                        'archived_by': {'id': 'synthetic-archiver', 'name': '合成归档人'}})
    # Legacy data has no archived_for; both people see history until one restores.
    for prefix in (L, E):
        history = ok(client.get(prefix + '/tasks?scope=history'))
        assert task['id'] in {item['id'] for item in history['items']}
    _, version = _stored(task['id'])
    restored = ok(client.post(E + '/tasks/' + task['id'] + '/restore',
                              json={'version': version, 'idempotency_key': _key()}))
    assert restored['archived'] is False
    value, version = _stored(task['id'])
    assert 'archived_at' not in value and 'archived_by' not in value
    assert value['archived_for']['pilot-owner']['legacy'] is True
    assert lab['own'] not in value['archived_for']
    # The creator still sees history after the employee's restore.
    assert task['id'] in {item['id'] for item in ok(client.get(L + '/tasks?scope=history'))['items']}
    assert task['id'] in {item['id'] for item in ok(client.get(E + '/tasks?scope=active'))['items']}
    assert task['id'] not in {item['id'] for item in ok(client.get(E + '/tasks?scope=history'))['items']}
    _, version = _stored(task['id'])
    ok(client.post(L + '/tasks/' + task['id'] + '/restore',
                   json={'version': version, 'idempotency_key': _key()}))
    value, _ = _stored(task['id'])
    assert value['archived_for'] == {}
    assert task['id'] in {item['id'] for item in ok(client.get(L + '/tasks?scope=active'))['items']}


def test_personal_archive_blocks_only_that_person(employee):
    """An employee archive mark must block their writes while leaving leader review available."""
    lab = employee
    client = lab['c']
    task = lab['seed']()
    _, version = _stored(task['id'])
    acknowledged = acknowledge(client, {**task, 'version': version})
    submitted = _submit(client, acknowledged)
    stamp = datetime.now(timezone.utc).isoformat()
    _force(task['id'], {
        'status': 'awaiting_acceptance',
        'archived_for': {lab['own']: {'at': stamp, 'by': {'id': lab['own'], 'name': '合成员工'}}},
        'archived_at': stamp,
        'archived_by': {'id': lab['own'], 'name': '合成员工'},
        'completed_at': None,
    })
    _, version = _stored(task['id'])
    blocked = client.post(E + '/tasks/' + task['id'] + '/progress', json={
        'version': version, 'idempotency_key': _key(), 'content': '合成进度', 'notify': False})
    assert blocked.status_code == 409
    assert blocked.json()['error']['code'] == 'TASK_ARCHIVED'

    # The leader has no mark and may still review the same row.
    reviewed = ok(client.post(P + '/tasks/' + task['id'] + '/review', json={
        'version': version, 'idempotency_key': _key(), 'decision': 'accept',
        'reason': '合成验收'}))
    assert reviewed['status'] == 'completed'
    employee_detail = ok(client.get(E + '/tasks/' + task['id']))
    assert employee_detail['archived'] is True
    leader_detail = ok(client.get(L + '/tasks/' + task['id']))
    assert leader_detail['archived'] is False


def test_archive_prompts_listing_pagination_archive_and_dismiss(employee):
    """Eligible prompts must page in acceptance order and disappear after archive or dismissal."""
    lab = employee
    client = lab['c']
    now = datetime.now(timezone.utc)
    tasks = [lab['seed']() for _ in range(3)]
    stamps = [(now - timedelta(hours=index)).isoformat() for index in range(3)]
    for task, stamp in zip(tasks, stamps):
        _accept(task['id'], at=stamp)
    listed = ok(client.get(E + '/archive-prompts?limit=2'))
    assert listed['total'] == 3 and listed['has_more'] is True
    assert len(listed['items']) == 2
    assert [item['id'] for item in listed['items']] == [tasks[0]['id'], tasks[1]['id']]
    assert listed['items'][0]['issuer'] == '合成领导'
    assert listed['items'][0]['accepted_at'] == stamps[0]
    page_two = ok(client.get(E + '/archive-prompts', params={
        'limit': 2, 'after_created': listed['next_created'], 'after_id': listed['next_id']}))
    assert [item['id'] for item in page_two['items']] == [tasks[2]['id']]
    assert page_two['has_more'] is False
    assert client.get(E + '/archive-prompts?limit=0').status_code == 422
    assert client.get(E + '/archive-prompts?limit=51').status_code == 422

    # Archive the first and dismiss the second; neither ever prompts again.
    first_version = listed['items'][0]['version']
    archived = ok(client.post(E + '/tasks/' + tasks[0]['id'] + '/archive',
                              json={'version': first_version, 'idempotency_key': _key()}))
    assert archived['archived'] is True
    second_version = listed['items'][1]['version']
    dismissed = ok(client.post(E + '/tasks/' + tasks[1]['id'] + '/archive-prompt/dismiss',
                               json={'version': second_version, 'idempotency_key': _key()}))
    assert dismissed['dismissed'] is True
    assert dismissed['item']['archive_prompt'] == {'eligible': False, 'dismissed': True}
    rest = ok(client.get(E + '/archive-prompts'))
    assert rest['total'] == 1 and rest['items'][0]['id'] == tasks[2]['id']
    detail = ok(client.get(E + '/tasks/' + tasks[0]['id']))
    assert detail['archive_prompt']['eligible'] is False
    # A dismiss is per user and persisted on the task value.
    stored, _ = _stored(tasks[1]['id'])
    assert stored['archive_prompt_dismissed_for'][lab['own']]
    assert lab['own'] not in stored.get('archived_for', {})


def test_archive_prompt_dismiss_cas_idempotency_and_validation(employee):
    """Dismissal must validate eligibility/version and avoid duplicate changes or audits."""
    lab = employee
    client = lab['c']
    open_task = lab['seed']()
    refused = client.post(E + '/tasks/' + open_task['id'] + '/archive-prompt/dismiss',
                          json={'version': open_task['version'], 'idempotency_key': _key()})
    assert refused.status_code == 409
    assert refused.json()['error']['code'] == 'TASK_NOT_ARCHIVABLE'

    task = lab['seed']()
    _accept(task['id'])
    _, version = _stored(task['id'])
    stale = client.post(E + '/tasks/' + task['id'] + '/archive-prompt/dismiss',
                        json={'version': version - 1, 'idempotency_key': _key()})
    assert stale.status_code == 409
    assert stale.json()['error']['code'] == 'VERSION_CONFLICT'
    payload = {'version': version, 'idempotency_key': _key()}
    first = ok(client.post(E + '/tasks/' + task['id'] + '/archive-prompt/dismiss', json=payload))
    repeated = ok(client.post(E + '/tasks/' + task['id'] + '/archive-prompt/dismiss', json=payload))
    assert repeated == first
    # A new key after the state is already set must not bump the version.
    current = ok(client.get(E + '/tasks/' + task['id']))
    again = ok(client.post(E + '/tasks/' + task['id'] + '/archive-prompt/dismiss',
                           json={'version': current['version'], 'idempotency_key': _key()}))
    assert again['item']['version'] == current['version']
    events = _audit_events('task_archive_prompt_dismissed')
    assert events == 1


def _audit_events(name):
    """Count organization-scoped audit rows matching an event name."""
    from app import demo_mvp as m
    from app.models import Record, Session
    from app.service import unpack
    with Session() as db:
        return sum(1 for row in db.scalars(select(Record).where(
            Record.organization_id == m.ORG, Record.kind == 'audit'))
            if unpack(row).get('event') == name)


def test_accept_enqueues_one_notice_and_one_outbox_for_receiver(employee):
    """Acceptance must create one receiver notice/outbox and reject repeated review transitions."""
    lab = employee
    client = lab['c']
    task = assignment(lab)
    acknowledged = acknowledge(client, task)
    submitted = _submit(client, acknowledged)
    reviewed = ok(client.post(P + '/tasks/' + task['id'] + '/review', json={
        'version': submitted['version'], 'idempotency_key': _key(),
        'decision': 'accept', 'reason': '合成验收'}))
    assert reviewed['status'] == 'completed'

    from app import demo_mvp as m
    from app.models import Record, Session
    from app.service import unpack
    with Session() as db:
        events = [unpack(row) for row in db.scalars(select(Record).where(
            Record.organization_id == m.ORG, Record.kind == 'mvp_notice'))
            if unpack(row).get('task_event_record') and unpack(row).get('task_id') == task['id']
            and unpack(row).get('type') == 'accepted']
        inbox = [unpack(row) for row in db.scalars(select(Record).where(
            Record.organization_id == m.ORG, Record.kind == 'mvp_notice'))
            if unpack(row).get('employee_inbox') and unpack(row).get('task_id') == task['id']
            and unpack(row).get('message_type') == 'review']
    assert len(events) == 1
    assert events[0]['title'] == '任务已验收完成'
    assert any(item['title'] == '任务已验收完成' and item['message'] == events[0]['message']
               for item in inbox)
    leader_name = events[0]['actor']['name']
    assert events[0]['message'] == leader_name + '已确认「合成双端闭环任务」完成，任务已正式结束。可在 A1 中归档。'
    accepted = [row for row in outboxes() if row[2].get('event_type') == 'accepted']
    assert len(accepted) == 1
    assert accepted[0][2]['roles'] == ['employee']
    assert accepted[0][2]['recipient_stable_id'] == lab['own']

    # Replaying the same review request must not add another event or outbox.
    repeated = client.post(P + '/tasks/' + task['id'] + '/review', json={
        'version': submitted['version'], 'idempotency_key': _key(),
        'decision': 'accept', 'reason': '合成验收'})
    assert repeated.status_code == 409
    assert repeated.json()['error']['code'] == 'TASK_NOT_AWAITING_ACCEPTANCE'
    assert len([row for row in outboxes() if row[2].get('event_type') == 'accepted']) == 1


def test_return_enqueues_returned_not_accepted(employee):
    """Returning a task must queue a returned event without any accepted event."""
    lab = employee
    client = lab['c']
    task = assignment(lab)
    acknowledged = acknowledge(client, task)
    submitted = _submit(client, acknowledged)
    returned = _review(client, submitted, 'return')
    assert returned['status'] == 'returned'
    assert not [row for row in outboxes() if row[2].get('event_type') == 'accepted'
                and row[2].get('task_id') == task['id']]
    returned_boxes = [row for row in outboxes()
                      if row[2].get('event_type') == 'returned'
                      and row[2].get('recipient_stable_id') == lab['own']]
    assert len(returned_boxes) == 1


def test_admin_org_history_any_mark_and_csv_current_user(employee, admin):
    """Admin history must honor any mark while CSV uses only the acting user's mark."""
    lab = employee
    employee_client = lab['c']
    task = lab['seed']()
    _accept(task['id'])
    _, version = _stored(task['id'])
    ok(employee_client.post(E + '/tasks/' + task['id'] + '/archive',
                            json={'version': version, 'idempotency_key': _key()}))
    admin_pilot, admin_client = admin
    history = ok(admin_client.get(A + '/tasks?days=14&scope=history&page_size=100'))
    assert task['id'] in {item['id'] for item in history['items']}
    # The leader has not archived it, so their active list still contains it.
    assert task['id'] in {item['id'] for item in ok(employee_client.get(L + '/tasks?scope=active'))['items']}
    # CSV uses the acting user's mark: leader history has no row, employee history has it.
    from zoneinfo import ZoneInfo
    today = datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    leader_csv = employee_client.get(L + '/tasks.csv?scope=history&from=' + today + '&to=' + today)
    assert task['id'] not in leader_csv.text
    employee_csv = employee_client.get(E + '/tasks.csv?scope=history&from=' + today + '&to=' + today)
    assert task['id'] in employee_csv.text


def test_auto_archive_marks_both_parties(admin):
    """Automatic archival must persist system-owned marks for both task participants."""
    from app import archive_job
    from app.models import Session
    pilot_fixture, client = admin
    task = _raw_completed_task_for_auto_archive()
    with Session() as db:
        result = archive_job.run(db, days=90, now_at=datetime.now(timezone.utc), apply=True)
    assert result['archived'] >= 1
    value, _ = _stored(task)
    assert set(value['archived_for']) == {'pilot-owner', 'employee-a'}
    assert value['archived_by']['id'] == 'system:auto_archive'
    assert len(_marks_row(task)) == 2


def _raw_completed_task_for_auto_archive():
    """Insert a synthetic task completed 100 days ago and return its identifier."""
    from app import demo_mvp as m
    from app.models import Session
    now = datetime.now(timezone.utc)
    with Session() as db:
        data = {
            'title': '合成自动归档任务', 'assignee': {'id': 'employee-a', 'name': '合成员工',
                                                    'department': '合成部门'},
            'created_by': {'id': 'pilot-owner', 'name': '合成领导'},
            'due_at': None, 'no_due': True, 'status': 'completed',
            'completed_at': (now - timedelta(days=100)).isoformat(),
            'input_id': None, 'action_id': m.uid(),
            'confirmation_method': 'automatic_workbench',
            'progress_percent': 0, 'progress': [], 'reviews': [],
            'report_history': [], 'command_history': [],
        }
        data.update(m._progress_projection(data))
        row = m._new(db, 'task', data)
        identifier = row.id
        db.commit()
        return identifier


def test_task_archive_marks_tool_drift_and_rebuild(tmp_path):
    """The index tool must migrate legacy marks, detect drift and repair them idempotently."""
    path = tmp_path / 'marks.sqlite3'
    legacy = {
        'source_kind': 'demo_mvp', 'synthetic': True, 'status': 'completed',
        'title': '合成本地归档',
        'created_by': {'id': 'leader-a', 'name': '合成领导'},
        'assignee': {'id': 'employee-a', 'name': '合成员工'},
        'archived_at': '2026-11-01T00:00:00+00:00',
        'archived_by': {'id': 'leader-a', 'name': '合成领导'},
    }
    personal = {
        'source_kind': 'demo_mvp', 'synthetic': True, 'status': 'completed',
        'title': '合成个人归档',
        'created_by': {'id': 'leader-b', 'name': '合成领导'},
        'assignee': {'id': 'employee-b', 'name': '合成员工'},
        'archived_for': {'employee-b': {'at': '2026-11-02T00:00:00+00:00',
                                        'by': {'id': 'employee-b'}}},
    }
    legacy_null = {
        'source_kind': 'demo_mvp', 'synthetic': True, 'status': 'completed',
        'title': '合成空值归档',
        'created_by': {'id': 'leader-c', 'name': '合成领导'},
        'assignee': {'id': 'employee-c', 'name': '合成员工'},
        'archived_for': None,
        'archived_at': '2026-11-03T00:00:00+00:00',
    }
    _seed_database(path, [
        ('legacy', 'task', legacy, '2026-11-01T00:00:00+00:00'),
        ('personal', 'task', personal, '2026-11-02T00:00:00+00:00'),
        ('legacy-null', 'task', legacy_null, '2026-11-03T00:00:00+00:00'),
        ('active', 'task', {'source_kind': 'demo_mvp', 'status': 'open',
                            'created_by': {'id': 'leader-a'},
                            'assignee': {'id': 'employee-a'}},
         '2026-11-04T00:00:00+00:00'),
    ])
    assert _run_tool(path, 'check').returncode == 2
    first = _run_tool(path, 'rebuild', '--apply')
    assert first.returncode == 0
    assert _json(first)['written'] == 4
    assert _run_tool(path, 'check').returncode == 0
    conn = sqlite3.connect(path)
    marks = dict(conn.execute('SELECT user_id, archived_at FROM task_archive_marks'
                              " WHERE record_id='legacy'").fetchall())
    assert marks == {'leader-a': '2026-11-01T00:00:00+00:00',
                     'employee-a': '2026-11-01T00:00:00+00:00'}
    assert conn.execute('SELECT user_id FROM task_archive_marks'
                        " WHERE record_id='personal'").fetchall() == [('employee-b',)]
    assert conn.execute('SELECT COUNT(*) FROM task_archive_marks'
                        " WHERE record_id='legacy-null'").fetchone()[0] == 2
    conn.close()
    # A raw update re-syncs marks through the trigger.
    conn = sqlite3.connect(path)
    changed = {**legacy, 'archived_for': {'leader-a': {'at': '2026-11-05T00:00:00+00:00'}}}
    conn.execute('UPDATE records SET data=?, version=2 WHERE id=?',
                 (json.dumps(changed), 'legacy'))
    conn.commit()
    conn.close()
    assert _run_tool(path, 'check').returncode == 0
    # Corrupt one mark and add an extra row; check reports drift and rebuild repairs it.
    conn = sqlite3.connect(path)
    conn.execute("UPDATE task_archive_marks SET archived_at='wrong' WHERE record_id='personal'")
    conn.execute("INSERT INTO task_archive_marks VALUES ('extra','user-x','2026-01-01')")
    conn.commit()
    conn.close()
    report = _json(_run_tool(path, 'check'))
    assert report['mark_drift'] == 2 and report['marks_mismatched'] == 1 and report['marks_extra'] == 1
    repaired = _json(_run_tool(path, 'rebuild', '--apply'))
    assert repaired['marks_written'] == 4
    assert _run_tool(path, 'check').returncode == 0
    second = _json(_run_tool(path, 'rebuild', '--apply'))
    assert second['marks_written'] == 0 and second['written'] == 0
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM task_archive_marks WHERE record_id='extra'").fetchone()[0] == 0
    conn.close()
