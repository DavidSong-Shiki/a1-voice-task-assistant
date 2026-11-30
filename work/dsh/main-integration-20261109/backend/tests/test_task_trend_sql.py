"""Test SQL chart counts for fixed admin/leader ranges (item 10).
Temporary SQLite trend_db fixtures and synthetic admin/users fixtures compare
SQL with retained Python responses, including zero-filled days, ordering and
unknown-completion fields. No real task or message is touched.
Shanghai date boundaries, permission scopes and fallback behavior must agree.
"""
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from freezegun import freeze_time
from sqlalchemy import create_engine, event, text, update
from sqlalchemy.orm import sessionmaker

from test_admin_center import admin, grant, make_task as make_admin_task  # noqa: F401
from test_leader_console import ok, users  # noqa: F401
from test_personal_pilot import pilot  # noqa: F401

A = '/api/v1/admin'
L = '/api/v1/leader'
TZ = ZoneInfo('Asia/Shanghai')
NOW = datetime(2026, 11, 13, 14, 0, tzinfo=timezone.utc)  # 22:00 Shanghai, Friday
LEADER = {'id': 'leader-1', 'role': 'leader'}


@pytest.fixture
def clean_roster(state):
    """Remove stale roster state before and after tests to isolate policy generations."""
    path = state / 'config' / 'local-employee-roster.json'
    path.unlink(missing_ok=True)
    yield
    path.unlink(missing_ok=True)


@pytest.fixture
def trend_db(state, tmp_path):
    """Yield a temporary indexed SQLite session and always close its session/engine."""
    from app import task_index
    from app.models import Base

    engine = create_engine('sqlite:///' + str(tmp_path / 'trend.sqlite3'))
    Base.metadata.create_all(engine)
    task_index.ensure_task_index(engine)
    db = sessionmaker(engine, expire_on_commit=False)()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def _add(db, identifier, *, created_at='2026-11-12T03:00:00+00:00', kind='task',
         creator='leader-1', status='open', completed_at=None, archived_at=None,
         reviews=None, reply=None, source_kind='demo_mvp', organization_id=None,
         acceptance_run_id=None):
    """Insert one configurable synthetic task-like record and commit its index projection."""
    from app import demo_mvp as m
    from app.models import Record

    value = {'status': status, 'source_kind': source_kind, 'synthetic': True,
             'created_by': {'id': creator}}
    if completed_at is not None:
        value['completed_at'] = completed_at
    if archived_at is not None:
        value['archived_at'] = archived_at
    if reviews is not None:
        value['reviews'] = reviews
    if reply is not None:
        value['reply'] = reply
    if acceptance_run_id is not None:
        value['acceptance_run_id'] = acceptance_run_id
    db.add(Record(id=identifier, organization_id=organization_id or m.ORG,
                  kind=kind, dedup=None, data=json.dumps(value), version=1,
                  created_at=created_at))
    db.commit()


def _seed_rich(db):
    # +00:00 crossing Shanghai midnight.
    """Seed timestamp boundaries, legacy fallbacks, unknown completions and out-of-scope rows."""
    _add(db, 'utc_cross', created_at='2026-11-12T16:00:00+00:00',
         status='completed', completed_at='2026-11-13T10:00:00+00:00')
    # Z crossing Shanghai midnight.
    _add(db, 'z_cross', created_at='2026-11-11T15:59:59Z',
         status='completed', completed_at='2026-11-12T16:00:00Z')
    # +08:00 with the accept-review fallback (no stored completed_at).
    _add(db, 'review_fallback', created_at='2026-11-10T09:00:00+08:00',
         status='completed', reviews=[
             {'decision': 'return', 'updated_at': '2026-11-10T10:00:00+08:00'},
             {'decision': 'accept', 'updated_at': '2026-11-10T18:00:00+08:00'},
         ])
    # task_request with the reply fallback.
    _add(db, 'reply_fallback', kind='task_request',
         created_at='2026-11-09T01:00:00+00:00', status='completed',
         reply={'submitted_at': '2026-11-09T02:00:00+00:00'})
    # Archived history still counts.
    _add(db, 'archived', created_at='2026-11-08T01:00:00+00:00',
         status='completed', completed_at='2026-11-08T02:00:00+00:00',
         archived_at='2026-11-09T00:00:00+00:00')
    _add(db, 'archived_week', created_at='2026-11-12T01:00:00+00:00',
         status='completed', completed_at='2026-11-12T02:00:00+00:00',
         archived_at='2026-11-13T00:00:00+00:00')
    # Whole-second ties are left to the residual/Python path.
    _add(db, 'same_second', created_at='2026-11-12T03:00:00.123456+00:00',
         status='completed', completed_at='2026-11-12T03:00:00.654321+00:00')
    # Completion exactly at the window boundary and exactly at now.
    _add(db, 'window_edge', created_at='2026-11-01T00:00:00+00:00',
         status='completed', completed_at='2026-11-06T14:00:00+00:00')
    _add(db, 'now_edge', created_at='2026-11-01T00:00:00+00:00',
         status='completed', completed_at='2026-11-13T14:00:00+00:00')
    # Completed but unusable completion instants: unknown, never bucketed.
    _add(db, 'no_timestamp', created_at='2026-11-07T01:00:00+00:00',
         status='completed')
    _add(db, 'before_created', created_at='2026-11-07T05:00:00+00:00',
         status='completed', completed_at='2026-11-07T04:00:00+00:00')
    _add(db, 'after_now', created_at='2026-11-07T01:00:00+00:00',
         status='completed', completed_at='2026-11-14T01:00:00+00:00')
    _add(db, 'naive_completed', created_at='2026-11-06T01:00:00+00:00',
         status='completed', completed_at='2026-11-06T03:00:00')
    # Out-of-scope rows: accept run, other source, other org, other leader.
    _add(db, 'acceptance_run', created_at='2026-11-06T01:00:00+00:00',
         status='completed', completed_at='2026-11-06T02:00:00+00:00',
         acceptance_run_id='synthetic-run')
    _add(db, 'other_source', created_at='2026-11-06T01:00:00+00:00',
         status='completed', completed_at='2026-11-06T02:00:00+00:00',
         source_kind='other')
    _add(db, 'other_org', organization_id='other-org',
         created_at='2026-11-06T01:00:00+00:00', status='completed',
         completed_at='2026-11-06T02:00:00+00:00')
    _add(db, 'other_creator', creator='leader-2',
         created_at='2026-11-06T03:00:00+00:00', status='completed',
         completed_at='2026-11-06T04:00:00+00:00')
    # Naive created_at: both paths drop it rather than assuming UTC.
    _add(db, 'naive_created', created_at='2026-11-12T16:30:00')


def _by_day(result):
    """Map trend buckets by date for direct count assertions."""
    return {item['date']: item for item in result['trend']}


@pytest.mark.parametrize('days', [1, 7, 14])
def test_admin_sql_matches_python(trend_db, days):
    """SQL admin trends must equal Python results for each supported day range."""
    from app import task_trend

    _seed_rich(trend_db)
    assert task_trend.admin_sql(trend_db, days, NOW) == task_trend.admin_python(trend_db, days, NOW)


@pytest.mark.parametrize('now_at', [NOW, NOW + timedelta(days=7), NOW - timedelta(days=2)])
def test_leader_sql_matches_python(trend_db, now_at):
    """SQL leader trends must equal Python results across shifted current-week windows."""
    from app import task_trend

    _seed_rich(trend_db)
    assert task_trend.leader_sql(trend_db, LEADER, now_at) == task_trend.leader_python(trend_db, LEADER, now_at)


@pytest.mark.parametrize('created_at,expected', [
    ('2026-11-12T15:59:59+00:00', '2026-11-12'),
    ('2026-11-12T16:00:00+00:00', '2026-11-13'),
    ('2026-11-12T16:00:00Z', '2026-11-13'),
    ('2026-11-12T23:59:59+08:00', '2026-11-12'),
    ('2026-11-13T00:00:00+08:00', '2026-11-13'),
    ('2026-11-12T16:00:00+0800', '2026-11-12'),
    ('2026-11-12T16:00:00+08', '2026-11-12'),
])
def test_created_day_crosses_shanghai_midnight(trend_db, created_at, expected):
    """Supported timestamp offsets must bucket creation on the correct Shanghai date."""
    from app import task_trend

    _add(trend_db, 'one', created_at=created_at)
    result = task_trend.admin_sql(trend_db, 7, NOW)
    counts = {item['date']: item['created'] for item in result['trend']}
    assert counts[expected] == 1
    assert sum(counts.values()) == 1
    assert result == task_trend.admin_python(trend_db, 7, NOW)


@pytest.mark.parametrize('completed_at,expected', [
    ('2026-11-12T15:59:59+00:00', '2026-11-12'),
    ('2026-11-12T16:00:00+00:00', '2026-11-13'),
    ('2026-11-12T16:00:00Z', '2026-11-13'),
    ('2026-11-12T23:59:59+08:00', '2026-11-12'),
    ('2026-11-13T00:00:00+08:00', '2026-11-13'),
    ('2026-11-12T16:00:00+0800', '2026-11-12'),
    ('2026-11-12T16:00:00+08', '2026-11-12'),
])
def test_completed_day_crosses_shanghai_midnight(trend_db, completed_at, expected):
    """Supported timestamp offsets must bucket completion on the correct Shanghai date."""
    from app import task_trend

    _add(trend_db, 'one', created_at='2026-11-01T00:00:00+00:00',
         status='completed', completed_at=completed_at)
    result = task_trend.admin_sql(trend_db, 7, NOW)
    counts = {item['date']: item['completed'] for item in result['trend']}
    assert counts[expected] == 1
    assert sum(counts.values()) == 1
    assert result == task_trend.admin_python(trend_db, 7, NOW)


def test_naive_timestamps_are_not_silently_utc(trend_db):
    """Naive timestamps must be excluded or unknown rather than silently treated as UTC."""
    from app import task_trend

    # Without an offset, no reliable Shanghai day can be inferred from this timestamp.
    _add(trend_db, 'naive_created', created_at='2026-11-12T16:30:00')
    _add(trend_db, 'naive_completed', created_at='2026-11-01T00:00:00+00:00',
         status='completed', completed_at='2026-11-12T16:30:00')
    result = task_trend.admin_sql(trend_db, 7, NOW)
    assert sum(item['created'] for item in result['trend']) == 0
    assert result['tasks_completed'] == 0
    assert result['completed_unknown'] == 1
    assert result == task_trend.admin_python(trend_db, 7, NOW)


def test_archived_tasks_stay_in_trends(trend_db):
    """Archived tasks must still contribute to both admin and leader historical counts."""
    from app import task_trend

    _add(trend_db, 'archived', created_at='2026-11-12T03:00:00+00:00',
         status='completed', completed_at='2026-11-12T04:00:00+00:00',
         archived_at='2026-11-13T00:00:00+00:00')
    stored = trend_db.execute(text(
        'SELECT archived_at FROM task_index WHERE record_id = :id'),
        {'id': 'archived'}).scalar_one()
    assert stored == '2026-11-13T00:00:00+00:00'
    admin_result = task_trend.admin_sql(trend_db, 7, NOW)
    assert _by_day(admin_result)['2026-11-12'] == {
        'date': '2026-11-12', 'created': 1, 'completed': 1}
    leader_result = task_trend.leader_sql(trend_db, LEADER, NOW)
    assert _by_day(leader_result)['2026-11-12']['created'] == 1
    assert _by_day(leader_result)['2026-11-12']['completed'] == 1


def test_empty_index_is_zero_filled(trend_db):
    """An empty trend must return ordered daily zero buckets without unknown completions."""
    from app import task_trend

    result = task_trend.admin(trend_db, 7, NOW)
    assert [item['date'] for item in result['trend']] == [
        (NOW.astimezone(TZ).date() - timedelta(days=index)).isoformat()
        for index in range(6, -1, -1)]
    assert all(item['created'] == 0 and item['completed'] == 0 for item in result['trend'])
    assert result['tasks_completed'] == 0
    assert result['completed_unknown'] == 0


def test_fallback_when_index_unavailable(trend_db, monkeypatch):
    """Unavailable SQL aggregation must return no result and public wrappers must use Python parity."""
    from app import task_index, task_trend

    _seed_rich(trend_db)
    sql_result = task_trend.admin_sql(trend_db, 7, NOW)
    leader_sql_result = task_trend.leader_sql(trend_db, LEADER, NOW)
    monkeypatch.setattr(task_index, 'available', lambda db, organization_id: False)
    assert task_trend.admin_sql(trend_db, 7, NOW) is None
    assert task_trend.leader_sql(trend_db, LEADER, NOW) is None
    assert task_trend.admin(trend_db, 7, NOW) == sql_result
    assert task_trend.leader(trend_db, LEADER, NOW) == leader_sql_result


def _build_db(path, count):
    """Create a temporary indexed database with a chosen number of completed tasks."""
    from app import task_index
    from app.models import Base

    engine = create_engine('sqlite:///' + str(path))
    Base.metadata.create_all(engine)
    task_index.ensure_task_index(engine)
    db = sessionmaker(engine, expire_on_commit=False)()
    for index in range(count):
        _add(db, 'task-%d' % index, created_at='2026-11-12T03:00:00+00:00',
             status='completed', completed_at='2026-11-12T04:00:00+00:00')
    return engine, db


def _statement_count(db, call):
    """Return the number of SQL statements used by a call, removing the listener afterward."""
    engine = db.get_bind()
    statements = []

    def before(conn, cursor, statement, parameters, context, executemany):
        """Record each SQL statement executed during a measured trend call."""
        statements.append(statement)

    event.listen(engine, 'before_cursor_execute', before)
    try:
        call()
    finally:
        event.remove(engine, 'before_cursor_execute', before)
    return len(statements)


def test_query_count_is_constant(state, tmp_path):
    """SQL trend query counts must stay bounded and equal as task counts grow."""
    from app import task_trend

    engines = []
    sessions = []
    try:
        for name, count in (('small', 2), ('large', 40)):
            engine, db = _build_db(tmp_path / (name + '.sqlite3'), count)
            engines.append(engine)
            sessions.append(db)
        admin_counts = [_statement_count(db, lambda db=db: task_trend.admin_sql(db, 7, NOW))
                        for db in sessions]
        leader_counts = [_statement_count(db, lambda db=db: task_trend.leader_sql(db, LEADER, NOW))
                         for db in sessions]
    finally:
        for db in sessions:
            db.close()
        for engine in engines:
            engine.dispose()
    # The six-statement ceiling guards against per-record work in aggregation queries.
    assert admin_counts[0] == admin_counts[1] <= 6
    assert leader_counts[0] == leader_counts[1] <= 6


def _update_task(identifier, *, created_at=None, **changes):
    """Apply synthetic record changes with CAS and optionally override creation time."""
    from app.demo_mvp import _cas, unpack
    from app.models import Record, Session

    with Session() as db:
        row = db.get(Record, identifier)
        value = unpack(row)
        value.update(changes)
        if created_at is not None:
            db.execute(update(Record).where(Record.id == identifier)
                       .values(created_at=created_at))
        _cas(db, row, row.version, value)
        db.commit()


def test_admin_overview_endpoint_matches_python(clean_roster, admin):
    """The admin overview endpoint must expose Python-equivalent counts and completion metadata."""
    from app import task_trend
    from app.models import Session

    pilot_client, client = admin
    first = make_admin_task(pilot_client, client)
    _update_task(first, created_at='2026-11-12T16:00:00Z',
                 status='completed', completed_at='2026-11-13T10:00:00Z')
    second = make_admin_task(pilot_client, client, title='合成未完成时间任务')
    _update_task(second, created_at='2026-11-11T01:00:00+00:00', status='completed')
    with freeze_time('2026-11-13 23:00:00+08:00'):
        frozen, _ = pilot_client.login()
        payload = ok(frozen.get(A + '/overview?days=14'))
        with Session() as db:
            reference = task_trend.admin_python(db, 14)
    assert payload['trend'] == reference['trend']
    assert payload['stats']['completion_basis'] == 'completed_at'
    assert payload['stats']['tasks_completed'] == reference['tasks_completed']
    assert payload['stats']['tasks_completed_unknown'] == reference['completed_unknown']


def test_admin_overview_falls_back_when_index_unavailable(clean_roster, admin, monkeypatch):
    """The overview endpoint must preserve trend/stats when SQL aggregation becomes unavailable."""
    from app import task_trend

    pilot_client, client = admin
    task_id = make_admin_task(pilot_client, client)
    _update_task(task_id, created_at='2026-11-12T16:00:00Z',
                 status='completed', completed_at='2026-11-13T10:00:00Z')
    with freeze_time('2026-11-13 23:00:00+08:00'):
        payload_sql = ok(client.get(A + '/overview?days=7'))
        calls = []

        def unavailable(db, days, now_at=None):
            """Record the requested range and simulate unavailable SQL aggregation."""
            calls.append(days)
            return None

        monkeypatch.setattr(task_trend, 'admin_sql', unavailable)
        frozen, _ = pilot_client.login()
        payload_fallback = ok(frozen.get(A + '/overview?days=7'))
    assert calls == [7]
    assert payload_fallback['trend'] == payload_sql['trend']
    assert payload_fallback['stats'] == payload_sql['stats']


def test_leader_trend_endpoint_matches_python(users):
    """Leader trend responses must match scoped Python counts and deny employee access."""
    from app import task_trend
    from app.models import Session

    # Seed directly: the fixed-chart endpoint reads the index, not a create flow.
    with Session() as db:
        _add(db, 'trend-own', creator='leader',
             created_at='2026-11-11T09:00:00+08:00', status='completed',
             completed_at='2026-11-11T10:00:00+08:00',
             archived_at='2026-11-12T00:00:00+08:00')
        _add(db, 'trend-other', creator='leader2',
             created_at='2026-11-11T09:00:00+08:00', status='completed',
             completed_at='2026-11-11T10:00:00+08:00')
    with freeze_time('2026-11-13 23:00:00+08:00'):
        payload = ok(users['leader'].get(L + '/trend'))
        with Session() as db:
            reference = task_trend.leader_python(
                db, {'id': 'leader', 'role': 'leader'})
    assert payload['contract_version'] == 'leader.trend.v1'
    assert payload['range'] == 'current_week'
    assert payload['days'] == reference['trend']
    assert payload['stats']['tasks_completed'] == reference['tasks_completed']
    assert payload['stats']['tasks_completed_unknown'] == reference['completed_unknown']
    assert len(payload['days']) == 7
    assert sum(item['created'] for item in payload['days']) == 1
    assert users['employee'].get(L + '/trend').status_code == 403
