"""Test completion timestamps, the admin overview trend and the completion backfill tool.
The employee/admin fixtures use shared temporary state; standalone SQLite databases
seed review/reply history and simulated concurrent updates for backfill checks.
Every record is synthetic; no real task, message, recording or database is touched.
Completion days use Asia/Shanghai, unknown times stay unknown, and backfill must
preserve concurrent changes and remain idempotent.
"""
import importlib.util
import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from freezegun import freeze_time
from sqlalchemy import create_engine, insert, select, update

from test_admin_center import admin, grant, make_task as make_admin_task  # noqa: F401
from test_employee_owner import acknowledge, body, employee  # noqa: F401
from test_leader_console import ok
from test_personal_pilot import pilot  # noqa: F401

P = '/api/v1/demo-mvp'
E = '/api/v1/employee'
A = '/api/v1/admin'
TZ = ZoneInfo('Asia/Shanghai')
BACKEND = Path(__file__).resolve().parents[1]
TOOL = BACKEND / 'tools' / 'backfill_completed_at.py'
SECRET_TITLE = '绝密标题合成'
SECRET_NAME = '绝密姓名合成'


def _stored(identifier):
    """Return the unpacked record and current optimistic-lock version."""
    from app.demo_mvp import unpack
    from app.models import Record, Session
    with Session() as db:
        row = db.get(Record, identifier)
        return unpack(row), row.version


def _submit(client, task):
    """Acknowledge, report progress, then submit for acceptance (personal API)."""
    progress = ok(client.post(E + '/tasks/' + task['id'] + '/progress',
                              json=body(task, progress_percent=100)))
    return ok(client.post(E + '/tasks/' + task['id'] + '/progress',
                          json=body(progress, submit_for_acceptance=True,
                                    artifact='合成成果')))


def _review(leader, task, decision):
    """Submit a versioned review decision and return the successful task response."""
    return ok(leader.post(P + '/tasks/' + task['id'] + '/review', json={
        'version': task['version'], 'decision': decision, 'reason': '合成理由',
        'idempotency_key': uuid4().hex,
    }))


def _force(identifier, changes, *, created_at=None):
    """Apply synthetic state changes through the real CAS helper."""
    from app.demo_mvp import _cas, unpack
    from app.models import Record, Session
    with Session() as db:
        row = db.get(Record, identifier)
        value = unpack(row)
        for key, item in changes.items():
            if item is None:
                value.pop(key, None)
            else:
                value[key] = item
        if created_at is not None:
            db.execute(update(Record).where(Record.id == identifier)
                       .values(created_at=created_at))
        _cas(db, row, row.version, value)
        db.commit()


def test_accept_records_completed_at(employee):
    """Accepting a submitted task must persist its review time as completed_at."""
    client = employee['c']
    task = acknowledge(client, employee['seed']())
    submitted = _submit(client, task)
    reviewed = _review(client, submitted, 'accept')
    value, _ = _stored(task['id'])
    assert value['status'] == 'completed'
    assert value['reviews'][-1]['updated_at'] == reviewed['reviews'][-1]['updated_at']
    assert value['completed_at'] == value['reviews'][-1]['updated_at']
    assert 'returned_at' not in value


def test_return_records_returned_at_without_completed_at(employee):
    """Returning a submitted task must set returned_at without marking completion."""
    client = employee['c']
    task = acknowledge(client, employee['seed']())
    submitted = _submit(client, task)
    reviewed = _review(client, submitted, 'return')
    value, _ = _stored(task['id'])
    assert value['status'] == 'returned'
    assert value['returned_at'] == reviewed['reviews'][-1]['updated_at']
    assert 'completed_at' not in value


def test_resubmitted_task_completes_at_final_accept(employee):
    """Final acceptance must set completion time while preserving the earlier return timestamp."""
    client = employee['c']
    task = acknowledge(client, employee['seed']())
    submitted = _submit(client, task)
    returned = _review(client, submitted, 'return')
    first_returned_at = _stored(task['id'])[0]['returned_at']
    resubmitted = ok(client.post(E + '/tasks/' + task['id'] + '/progress', json=body(
        returned, submit_for_acceptance=True, artifact='合成补充')))
    final = _review(client, resubmitted, 'accept')
    value, _ = _stored(task['id'])
    assert value['status'] == 'completed'
    assert value['completed_at'] == final['reviews'][-1]['updated_at']
    assert value['completed_at'] != first_returned_at
    assert value['returned_at'] == first_returned_at


def test_reply_records_completed_at_on_request(employee):
    """A request reply must complete the request at its submission timestamp."""
    client = employee['c']
    report = ok(employee['pilot'].draft(client, text='请合成本人汇报合成进度。')[0])
    confirmed = ok(client.post(P + '/inputs/' + report['id'] + '/confirm', json={
        'version': report['version'], 'manual_text_usable': True,
        'idempotency_key': uuid4().hex,
        'actions': [{'action_id': report['actions'][0]['action_id'], 'category': 'report',
                     'title': '合成汇报', 'assignee_id': employee['own'],
                     'no_due': True, 'notify': False}],
    }))
    request_id = confirmed['results'][0]['resource_id']
    _, version = _stored(request_id)
    ok(client.post(E + '/requests/' + request_id + '/reply', json={
        'version': version, 'content': '合成反馈', 'result': '合成汇报结果',
        'idempotency_key': uuid4().hex,
    }))
    value, _ = _stored(request_id)
    assert value['status'] == 'completed'
    assert value['completed_at'] == value['reply']['submitted_at']


@pytest.fixture
def clean_roster(state):
    """Earlier modules can leave a roster tied to an old policy generation."""
    path = state / 'config' / 'local-employee-roster.json'
    path.unlink(missing_ok=True)
    yield
    path.unlink(missing_ok=True)


def test_trend_counts_completion_day_not_creation_day(clean_roster, admin):
    """Overview buckets must count completion on acceptance day, separate from creation day."""
    pilot, client = admin
    task_id = make_admin_task(pilot, client)
    today = datetime.now(timezone.utc).astimezone(TZ).date()
    created_day = (today - timedelta(days=2)).isoformat()
    _force(task_id, {'status': 'awaiting_acceptance'},
           created_at=(today - timedelta(days=2)).isoformat() + 'T02:00:00+00:00')
    _, version = _stored(task_id)
    _review(client, {'id': task_id, 'version': version}, 'accept')
    payload = ok(client.get(A + '/overview?days=7'))
    trend = {item['date']: item for item in payload['trend']}
    assert trend[created_day]['created'] == 1
    assert trend[created_day]['completed'] == 0
    assert trend[today.isoformat()]['completed'] == 1
    assert payload['stats']['completion_basis'] == 'completed_at'
    assert payload['stats']['tasks_completed'] >= 1


def test_completion_buckets_by_asia_shanghai_day(clean_roster, admin):
    """A UTC evening completion must fall on the following Shanghai calendar day."""
    pilot, client = admin
    task_id = make_admin_task(pilot, client)
    _force(task_id, {'status': 'completed', 'completed_at': '2026-11-12T16:30:00Z'},
           created_at='2026-11-12T01:00:00Z')
    # Fix the reporting window so the previous UTC evening maps to Shanghai completion day.
    with freeze_time('2026-11-13 23:00:00+08:00', tick=True):
        frozen, _ = pilot.login()
        payload = ok(frozen.get(A + '/overview?days=2'))
    trend = {item['date']: item for item in payload['trend']}
    assert trend['2026-11-13']['completed'] == 1
    assert trend['2026-11-12']['completed'] == 0
    assert payload['stats']['tasks_completed'] == 1


def test_completed_task_without_timestamp_is_reported_unknown(clean_roster, admin):
    """Completed tasks without usable timestamps must increase unknown counts without daily completions."""
    pilot, client = admin
    task_id = make_admin_task(pilot, client)
    _force(task_id, {'status': 'completed'})
    payload = ok(client.get(A + '/overview?days=7'))
    assert payload['stats']['tasks_completed_unknown'] >= 1
    assert payload['stats']['tasks_completed'] == 0
    assert sum(item['completed'] for item in payload['trend']) == 0


def _task_value(reviews=None, **overrides):
    """Build a synthetic completed-task payload with optional reviews and field overrides."""
    value = {'source_kind': 'demo_mvp', 'synthetic': True, 'title': SECRET_TITLE,
             'assignee': {'id': 'employee-a', 'name': SECRET_NAME},
             'status': 'completed', 'reviews': [] if reviews is None else reviews}
    value.update(overrides)
    return value


def _insert(engine, kind, value, *, version=1, created_at='2026-11-01T00:00:00+00:00'):
    """Insert a synthetic record in the supplied engine and return its generated identifier."""
    from app.models import Record
    identifier = str(uuid4())
    with engine.begin() as conn:
        conn.execute(insert(Record).values(
            id=identifier, organization_id='demo-mvp-org', kind=kind, dedup=None,
            data=json.dumps(value, ensure_ascii=False), version=version,
            created_at=created_at,
        ))
    return identifier


def _backfill_db(tmp_path):
    """Create an isolated SQLite database with model tables and index triggers."""
    from app.models import Base
    from app.task_index import ensure_task_index
    path = tmp_path / 'backfill.sqlite3'
    engine = create_engine('sqlite:///' + str(path))
    Base.metadata.create_all(engine)
    ensure_task_index(engine)
    return engine, path


def _snapshot(engine):
    """Return stable record identifiers, versions and JSON bytes for write-detection assertions."""
    from app.models import Record
    with engine.connect() as conn:
        rows = conn.execute(select(Record).order_by(Record.id)).all()
    return [(row._mapping['id'], row._mapping['version'], row._mapping['data']) for row in rows]


def _row(engine, identifier):
    """Return decoded record data and version from an isolated database."""
    from app.models import Record
    with engine.connect() as conn:
        row = conn.execute(select(Record).where(Record.id == identifier)).one()
    return json.loads(row._mapping['data']), row._mapping['version']


def _seed_backfill(engine):
    """Seed valid, missing, naive and excluded completion evidence; return IDs and final acceptance time."""
    first_accept = '2026-11-01T03:00:00+00:00'
    last_accept = '2026-11-02T03:00:00+00:00'
    ids = {
        'task_accept': _insert(engine, 'task', _task_value([
            {'decision': 'return', 'updated_at': '2026-11-01T01:00:00+00:00'},
            {'decision': 'accept', 'updated_at': first_accept},
            {'decision': 'return', 'updated_at': '2026-11-02T01:00:00+00:00'},
            {'decision': 'accept', 'updated_at': last_accept},
        ])),
        'task_already': _insert(engine, 'task', _task_value(
            [{'decision': 'accept', 'updated_at': '2026-11-03T03:00:00+00:00'}],
            completed_at='2026-11-03T03:00:00+00:00')),
        'task_naive': _insert(engine, 'task', _task_value(
            [{'decision': 'accept', 'updated_at': '2026-11-04T03:00:00'}],
            completed_at='2026-11-04T03:00:00')),
        'task_naive_field': _insert(engine, 'task', _task_value(
            [{'decision': 'accept', 'updated_at': '2026-11-08T03:00:00+00:00'}],
            completed_at='2026-11-08T03:00:00')),
        'task_no_reviews': _insert(engine, 'task', _task_value([])),
        'task_running': _insert(engine, 'task', _task_value(
            [{'decision': 'accept', 'updated_at': '2026-11-05T03:00:00+00:00'}],
            status='awaiting_acceptance')),
        'task_acceptance_run': _insert(engine, 'task', _task_value(
            [{'decision': 'accept', 'updated_at': '2026-11-06T03:00:00+00:00'}],
            acceptance_run_id='synthetic-run')),
        'request_reply': _insert(engine, 'task_request', _task_value(
            [], reply={'submitted_at': '2026-11-07T03:00:00+00:00'})),
        'request_empty': _insert(engine, 'task_request', _task_value([])),
    }
    return ids, last_accept


def _run_tool(path, *args):
    """Run the completion backfill CLI against a temporary database and capture its output."""
    return subprocess.run([sys.executable, str(TOOL), '--database', str(path), *args],
                          capture_output=True, text=True)


def test_backfill_dry_run_writes_nothing(setup, tmp_path):
    """Dry-run must report fillable/unknown counts without changing records or exposing private fields."""
    engine, path = _backfill_db(tmp_path)
    ids, _ = _seed_backfill(engine)
    before = _snapshot(engine)
    result = _run_tool(path)
    assert result.returncode == 0, result.stderr
    counts = json.loads(result.stdout)
    assert counts['mode'] == 'dry-run'
    assert (counts['completed'], counts['already'], counts['missing'],
            counts['fillable'], counts['unknown'], counts['changed']) == (7, 1, 6, 3, 3, 0)
    # Compare both versions and serialized data to catch any dry-run database mutation.
    assert _snapshot(engine) == before
    assert SECRET_TITLE not in result.stdout + result.stderr
    assert SECRET_NAME not in result.stdout + result.stderr


def test_backfill_apply_is_idempotent(setup, tmp_path):
    """Apply must fill only supported completion evidence and perform no writes on a second run."""
    engine, path = _backfill_db(tmp_path)
    ids, last_accept = _seed_backfill(engine)
    first = _run_tool(path, '--apply')
    assert first.returncode == 0, first.stderr
    counts = json.loads(first.stdout)
    assert counts['mode'] == 'apply'
    assert counts['changed'] == 3 and counts['skipped'] == 0
    filled = _row(engine, ids['task_accept'])[0]
    assert filled['completed_at'] == last_accept
    assert 'completed_at' not in _row(engine, ids['task_no_reviews'])[0]
    assert 'completed_at' not in _row(engine, ids['request_empty'])[0]
    assert 'completed_at' not in _row(engine, ids['task_running'])[0]
    assert 'completed_at' not in _row(engine, ids['task_acceptance_run'])[0]
    after_first = _snapshot(engine)
    second = _run_tool(path, '--apply')
    assert second.returncode == 0, second.stderr
    counts = json.loads(second.stdout)
    assert counts['changed'] == 0 and counts['skipped'] == 0
    assert counts['already'] == 4
    assert counts['fillable'] == 0 and counts['unknown'] == 3
    assert _snapshot(engine) == after_first
    assert SECRET_TITLE not in first.stdout + second.stdout + first.stderr + second.stderr
    assert SECRET_NAME not in first.stdout + second.stdout + first.stderr + second.stderr


def test_backfill_skips_concurrently_changed_row(setup, tmp_path, monkeypatch, capsys):
    """Backfill must skip a version-changed record while updating the remaining eligible records."""
    engine, path = _backfill_db(tmp_path)
    _seed_backfill(engine)
    spec = importlib.util.spec_from_file_location('backfill_completed_at', TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    original = module.apply_rows
    raced = []

    def apply_with_race(conn, updates):
        # Pick a row still missing completed_at: the seeded set also has a naive
        # value that is rewritten, so the first update is not always observable.
        """Change one candidate's version through another connection before applying planned updates."""
        for row_id, _, _, _ in updates:
            stored = conn.execute('SELECT data FROM records WHERE id = ?', (row_id,)).fetchone()
            if 'completed_at' not in json.loads(stored[0]):
                raced.append(row_id)
                break
        assert raced, 'expected a fillable row without completed_at'
        # Commit outside the backfill connection so its saved candidate version becomes stale.
        with sqlite3.connect(str(path), timeout=30, isolation_level=None) as other:
            other.execute('UPDATE records SET version = version + 1 WHERE id = ?', (raced[0],))
        return original(conn, updates)

    monkeypatch.setattr(module, 'apply_rows', apply_with_race)
    assert module.main(['--database', str(path), '--apply']) == 0
    counts = json.loads(capsys.readouterr().out)
    assert counts['skipped'] == 1 and counts['changed'] == 2
    assert 'completed_at' not in _row(engine, raced[0])[0]
