"""Test task_index triggers, its check/rebuild tool and shadow comparisons.
The employee fixture exercises real app writes in shared temporary state;
standalone SQLite fixtures cover schema upgrades and deliberate index drift.
Every record is synthetic; no real task, message, recording or database is touched.
The index must match the Python projection across lifecycle changes and raw writes.
"""
import json
import sqlite3
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select, text, update

from test_employee_owner import acknowledge, body, employee  # noqa: F401
from test_leader_console import ok
from test_personal_pilot import pilot  # noqa: F401
from test_task_completion_trend import _force, _review, _stored, _submit

P = '/api/v1/demo-mvp'
E = '/api/v1/employee'
BACKEND = Path(__file__).resolve().parents[1]
TOOL = BACKEND / 'tools' / 'task_index.py'
SECRET_TITLE = '绝密索引标题'
SECRET_NAME = '绝密索引姓名'

RECORDS_SCHEMA = (
    'CREATE TABLE records (id TEXT PRIMARY KEY, organization_id TEXT, kind TEXT,'
    ' dedup TEXT, data TEXT, version INTEGER, created_at TEXT,'
    ' UNIQUE (organization_id, kind, dedup))'
)


def _snapshot():
    """Every task-like record mapped through the same Python projection."""
    from app.models import Record, Session
    from app.task_index import COLUMNS, expected_row
    with Session() as db:
        records = db.scalars(select(Record).where(
            Record.kind.in_(('task', 'task_request')))).all()
        actual_rows = db.execute(text(
            'SELECT ' + ', '.join(COLUMNS) + ' FROM task_index')).all()
    actual = {row[0]: dict(zip(COLUMNS, row)) for row in actual_rows}
    expected = {row.id: expected_row(
        row.id, row.organization_id, row.kind, row.data, row.created_at)
        for row in records}
    assert actual == expected
    return expected


def _index_ids():
    """Return all record identifiers currently projected into task_index."""
    from app.models import Session
    with Session() as db:
        return set(db.execute(text('SELECT record_id FROM task_index')).scalars())


def _seed_database(path, rows):
    """Create a minimal isolated records database from explicit synthetic rows."""
    conn = sqlite3.connect(path)
    conn.execute(RECORDS_SCHEMA)
    for identifier, kind, value, created_at in rows:
        conn.execute(
            'INSERT INTO records VALUES (?, ?, ?, ?, ?, ?, ?)',
            (identifier, 'demo-mvp-org', kind, None,
             json.dumps(value, ensure_ascii=False), 1, created_at),
        )
    conn.commit()
    conn.close()


def _run_tool(path, *args):
    """Run the index CLI against a temporary database and capture its process result."""
    return subprocess.run(
        [sys.executable, str(TOOL), '--database', str(path), *args],
        cwd=BACKEND, capture_output=True, text=True,
    )


def _json(result):
    """Require CLI output and decode its JSON report, showing stderr on failure."""
    assert result.stdout.strip(), result.stderr
    return json.loads(result.stdout)


def test_app_database_has_index_and_install_is_idempotent(state):
    """Index installation must retain current triggers and atomically replace stale trigger versions."""
    from app.models import engine
    from app.task_index import TRIGGER_NAMES, TRIGGER_VERSION, ensure_task_index
    expected_names = {
        'task_index', 'task_index_meta',
        'task_index_org_creator', 'task_index_org_assignee',
        'task_index_org_kind_completed', 'task_index_org_archived',
        *TRIGGER_NAMES,
    }
    with engine.connect() as conn:
        names = {row[0] for row in conn.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE name LIKE 'task_index%'")}
        before = conn.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger'"
            " AND name LIKE 'task_index%' ORDER BY name").all()
    assert expected_names <= names

    assert ensure_task_index(engine) is True
    with engine.connect() as conn:
        after = conn.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger'"
            " AND name LIKE 'task_index%' ORDER BY name").all()
        version = conn.exec_driver_sql(
            "SELECT v FROM task_index_meta WHERE k='trigger_version'").scalar()
    assert before == after and version == str(TRIGGER_VERSION)

    # A stale stored version replaces every trigger in one transaction.
    with engine.begin() as conn:
        conn.exec_driver_sql('DROP TRIGGER task_index_records_ai')
        conn.exec_driver_sql(
            'CREATE TRIGGER task_index_records_ai AFTER INSERT ON records'
            ' BEGIN SELECT 1; END')
        conn.exec_driver_sql(
            "UPDATE task_index_meta SET v='0' WHERE k='trigger_version'")
    ensure_task_index(engine)
    with engine.connect() as conn:
        sql = conn.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger'"
            " AND name='task_index_records_ai'").scalar()
        version = conn.exec_driver_sql(
            "SELECT v FROM task_index_meta WHERE k='trigger_version'").scalar()
    assert 'json_extract' in sql and version == str(TRIGGER_VERSION)


def test_ensure_task_index_skips_non_sqlite_targets():
    """A non-SQLite dialect fake must be skipped without installing the SQLite index."""
    from types import SimpleNamespace
    from app.task_index import ensure_task_index
    target = SimpleNamespace(dialect=SimpleNamespace(name='postgresql'))
    assert ensure_task_index(target) is False


def test_install_upgrades_old_index_table(tmp_path):
    """An old index schema must gain required columns and working triggers idempotently."""
    from app.task_index import COLUMNS, ensure_task_index
    path = tmp_path / 'old-index.sqlite3'
    conn = sqlite3.connect(path)
    conn.execute(RECORDS_SCHEMA)
    conn.execute('CREATE TABLE task_index (record_id TEXT PRIMARY KEY,'
                 ' organization_id TEXT NOT NULL, kind TEXT NOT NULL,'
                 ' created_at TEXT NOT NULL)')
    conn.commit()
    assert ensure_task_index(conn) is True
    assert ensure_task_index(conn) is True
    conn.execute(
        'INSERT INTO records VALUES (?, ?, ?, ?, ?, ?, ?)',
        ('old-task', 'demo-mvp-org', 'task', None,
         json.dumps({'source_kind': 'demo_mvp', 'synthetic': True,
                     'status': 'open'}), 1, '2026-11-01T00:00:00+00:00'))
    conn.commit()
    columns = {row[1] for row in conn.execute('PRAGMA table_info(task_index)')}
    assert set(COLUMNS) <= columns
    assert 'cancelled_at' in columns
    assert conn.execute(
        'SELECT record_id, status, source_kind, synthetic FROM task_index').fetchone() == (
            'old-task', 'open', 'demo_mvp', 1)
    conn.close()


def test_real_task_lifecycle_and_raw_updates_keep_index_equal(employee):
    """Lifecycle transitions and raw record edits/deletes must keep index projections identical."""
    from app.demo_mvp import dump, unpack
    from app.models import Record, Session, now
    client = employee['c']
    task = acknowledge(client, employee['seed']())
    assert _snapshot()[task['id']]['status'] == 'open'

    submitted = _submit(client, task)
    assert _snapshot()[task['id']]['status'] == 'awaiting_acceptance'
    returned = _review(client, submitted, 'return')
    assert _snapshot()[task['id']]['status'] == 'returned'
    resubmitted = ok(client.post(
        E + '/tasks/' + task['id'] + '/progress',
        json=body(returned, submit_for_acceptance=True, artifact='合成补充')))
    _review(client, resubmitted, 'accept')
    completed = _snapshot()[task['id']]
    assert completed['status'] == 'completed'
    assert completed['completed_at'] == _stored(task['id'])[0]['completed_at']

    # A raw update(Record), as used by modules outside demo_mvp.
    with Session() as db:
        row = db.get(Record, task['id'])
        value = unpack(row)
        value['status'] = 'in_progress'
        value['index_ignored_key'] = '合成忽略'
        db.execute(update(Record).where(Record.id == task['id']).values(
            data=dump(value), version=Record.version + 1))
        db.commit()
    assert _snapshot()[task['id']]['status'] == 'in_progress'

    # A kind change removes the index row; changing it back restores it.
    with Session() as db:
        row = db.get(Record, task['id'])
        db.execute(update(Record).where(Record.id == task['id']).values(kind='notice'))
        db.commit()
    assert task['id'] not in _index_ids()
    with Session() as db:
        db.execute(update(Record).where(Record.id == task['id']).values(kind='task'))
        db.commit()
    assert task['id'] in _snapshot()

    # A primary-key update moves the index row with records.id.
    renamed = 'task-renamed-' + uuid4().hex
    with Session() as db:
        db.execute(update(Record).where(Record.id == task['id']).values(id=renamed))
        db.commit()
    assert task['id'] not in _index_ids()
    assert renamed in _snapshot()
    task = {**task, 'id': renamed}

    # Non-task inserts/delete never create an index row.
    with Session() as db:
        notice = Record(organization_id='demo-mvp-org', kind='notice',
                        data=dump({'source_kind': 'demo_mvp'}), created_at=now())
        db.add(notice)
        db.commit()
        notice_id = notice.id
    assert notice_id not in _index_ids()
    with Session() as db:
        db.delete(db.get(Record, notice_id))
        db.commit()
    assert notice_id not in _index_ids()

    # Delete of a task removes the index row.
    with Session() as db:
        db.delete(db.get(Record, task['id']))
        db.commit()
    assert task['id'] not in _index_ids()


def test_request_reply_keeps_index_equal(employee):
    """Replying to a request must update indexed status and completion time consistently."""
    client = employee['c']
    report = ok(employee['pilot'].draft(client, text='请合成本人汇报合成进度。')[0])
    confirmed = ok(client.post(P + '/inputs/' + report['id'] + '/confirm', json={
        'version': report['version'], 'manual_text_usable': True,
        'idempotency_key': uuid4().hex,
        'actions': [{'action_id': report['actions'][0]['action_id'], 'category': 'report',
                     'title': SECRET_TITLE, 'assignee_id': employee['own'],
                     'no_due': True, 'notify': False}],
    }))
    request_id = confirmed['results'][0]['resource_id']
    _, version = _stored(request_id)
    open_row = _snapshot()[request_id]
    assert open_row['kind'] == 'task_request' and open_row['status'] == 'open'
    assert open_row['assignee_id'] == employee['own']

    ok(client.post(E + '/requests/' + request_id + '/reply', json={
        'version': version, 'content': '合成反馈', 'result': '合成汇报结果',
        'idempotency_key': uuid4().hex,
    }))
    completed = _snapshot()[request_id]
    stored, _ = _stored(request_id)
    assert completed['status'] == 'completed'
    assert completed['completed_at'] == stored['reply']['submitted_at']


def test_check_and_rebuild_tool(tmp_path):
    """The CLI must detect/repair missing, extra and mismatched index rows without leaking fields."""
    path = tmp_path / 'index-tool.sqlite3'
    value = {
        'source_kind': 'demo_mvp', 'synthetic': True, 'status': 'open',
        'title': SECRET_TITLE,
        'created_by': {'id': 'leader-a', 'name': SECRET_NAME},
        'assignee': {'id': 'employee-a', 'name': SECRET_NAME},
        'due_at': '2026-11-01T00:00:00+08:00',
    }
    _seed_database(path, [
        ('t1', 'task', value, '2026-11-01T00:00:00+00:00'),
        ('t2', 'task_request', {**value, 'status': 'completed'}, '2026-11-02T00:00:00+00:00'),
        ('n1', 'notice', {'source_kind': 'demo_mvp'}, '2026-11-01T00:00:00+00:00'),
    ])

    result = _run_tool(path, 'check')
    assert result.returncode == 2
    assert _json(result)['installed'] is False
    # Maintenance reports must expose counts without echoing synthetic private field sentinels.
    assert SECRET_TITLE not in result.stdout and SECRET_NAME not in result.stdout

    result = _run_tool(path, 'rebuild')
    assert result.returncode == 0
    report = _json(result)
    assert report['planned_writes'] == 2 and report['planned_deletes'] == 0

    result = _run_tool(path, 'rebuild', '--apply')
    assert result.returncode == 0
    report = _json(result)
    assert report['written'] == 2 and report['removed'] == 0
    assert SECRET_TITLE not in result.stdout and SECRET_NAME not in result.stdout

    result = _run_tool(path, 'check')
    assert result.returncode == 0
    assert _json(result)['drift'] == 0
    assert SECRET_TITLE not in result.stdout and SECRET_NAME not in result.stdout

    # Idempotent on a second apply.
    result = _run_tool(path, 'rebuild', '--apply')
    assert result.returncode == 0 and _json(result)['written'] == 0

    # Triggers installed on the pre-existing data keep the index current.
    conn = sqlite3.connect(path)
    conn.execute('UPDATE records SET data = ?, version = 2 WHERE id = ?',
                 (json.dumps({**value, 'status': 'completed',
                              'completed_at': '2026-11-03T00:00:00+08:00'},
                             ensure_ascii=False), 't1'))
    conn.commit()
    conn.close()
    result = _run_tool(path, 'check')
    assert result.returncode == 0 and _json(result)['drift'] == 0

    # Corrupt and add one extra row: check reports counts, exit 1.
    conn = sqlite3.connect(path)
    conn.execute("UPDATE task_index SET status='wrong' WHERE record_id='t1'")
    conn.execute('INSERT INTO task_index (record_id, organization_id, kind, created_at)'
                 " VALUES ('extra', 'demo-mvp-org', 'task', 'x')")
    conn.commit()
    conn.close()
    result = _run_tool(path, 'check')
    assert result.returncode == 1
    report = _json(result)
    assert report['mismatched'] == 1
    assert report['mismatched_columns'] == {'status': 1}
    assert report['extra'] == 1 and report['missing'] == 0

    result = _run_tool(path, 'rebuild', '--apply')
    assert result.returncode == 0 and _json(result)['written'] == 1
    assert _json(result)['removed'] == 1
    result = _run_tool(path, 'check')
    assert result.returncode == 0 and _json(result)['drift'] == 0

    # A missing index row is reported and repaired.
    conn = sqlite3.connect(path)
    conn.execute("DELETE FROM task_index WHERE record_id='t2'")
    conn.commit()
    conn.close()
    result = _run_tool(path, 'check')
    assert result.returncode == 1 and _json(result)['missing'] == 1
    assert _run_tool(path, 'rebuild', '--apply').returncode == 0
    assert _run_tool(path, 'check').returncode == 0

    # Deleting a record is mirrored by the trigger.
    conn = sqlite3.connect(path)
    conn.execute("DELETE FROM records WHERE id='t2'")
    conn.commit()
    conn.close()
    assert _run_tool(path, 'check').returncode == 0


def test_shadow_check_matches_leader_and_employee_filters(employee):
    """Shadow comparisons must match role filters and report delegate grants as unexpressible."""
    from app import demo_mvp as m
    from app.models import Record, Session
    from app.task_index import shadow_check

    lab = employee
    open_task = lab['seed']()
    done = lab['seed']()
    _force(done['id'], {'status': 'completed',
                        'completed_at': '2026-11-05T00:00:00+00:00',
                        'reviews': [{'decision': 'accept',
                                     'updated_at': '2026-11-05T00:00:00+00:00'}]})
    returned = lab['seed']()
    _force(returned['id'], {'status': 'returned',
                            'returned_at': '2026-11-06T00:00:00+00:00'})
    acceptance = lab['seed']()
    _force(acceptance['id'], {'acceptance_run_id': 'synthetic-run'})
    non_synthetic = lab['seed']()
    _force(non_synthetic['id'], {'synthetic': False})
    other_creator = lab['seed']()
    _force(other_creator['id'], {'created_by': {'id': 'someone-else', 'name': '合成他人'}})
    other_source = lab['seed']()
    _force(other_source['id'], {'source_kind': 'text_dispatch'})
    no_identity = lab['seed']()
    _force(no_identity['id'], {'assignee': {'id': lab['own'], 'name': '合成员工'}})

    assignee = _stored(open_task['id'])[0]['assignee']
    with Session() as db:
        other_org = Record(
            organization_id='other-org', kind='task', version=1,
            data=m.dump({'source_kind': m.SOURCE, 'synthetic': True, 'status': 'open',
                         'created_by': {'id': 'pilot-owner', 'name': '合成领导'},
                         'assignee': assignee}),
            created_at=m.now())
        db.add(other_org)
        db.commit()
        other_org_id = other_org.id

    report = ok(lab['pilot'].draft(lab['c'], text='请合成本人汇报合成进度。')[0])
    request = ok(lab['c'].post(P + '/inputs/' + report['id'] + '/confirm', json={
        'version': report['version'], 'manual_text_usable': True,
        'idempotency_key': uuid4().hex,
        'actions': [{'action_id': report['actions'][0]['action_id'], 'category': 'report',
                     'title': SECRET_TITLE, 'assignee_id': lab['own'],
                     'no_due': True, 'notify': False}],
    }))['results'][0]['resource_id']

    leader = {'id': 'pilot-owner', 'name': '合成领导', 'role': 'leader'}
    employee_user = {'id': lab['own'], 'name': '合成员工', 'role': 'employee',
                     'identity_organization_id': lab['pilot'].cfg['organization_id']}
    with Session() as db:
        leader_result = shadow_check(db, leader)
        employee_result = shadow_check(db, employee_user)
        delegate_result = shadow_check(
            db, {**employee_user, 'access_scope': 'delegated_owner_recipient'})

    assert leader_result['expressible'] is True
    assert leader_result['identical'] is True
    assert leader_result['python_ids'] == leader_result['index_ids']
    assert employee_result['expressible'] is True
    assert employee_result['identical'] is True
    assert employee_result['python_ids'] == employee_result['index_ids']
    assert delegate_result == {
        'role': 'employee', 'expressible': False, 'reason': 'delegate_grants',
        'detail': ('employee_api.owned evaluates task_delegates() against live '
                   'directory grants that are not stored on the record'),
    }

    leader_ids = set(leader_result['index_ids'])
    assert {open_task['id'], done['id'], returned['id'], acceptance['id'],
            non_synthetic['id'], no_identity['id'], request} <= leader_ids
    assert {other_creator['id'], other_source['id'], other_org_id}.isdisjoint(leader_ids)

    employee_ids = set(employee_result['index_ids'])
    assert {open_task['id'], done['id'], returned['id'],
            non_synthetic['id'], other_creator['id']} <= employee_ids
    assert {acceptance['id'], no_identity['id'], other_source['id'],
            other_org_id, request}.isdisjoint(employee_ids)
