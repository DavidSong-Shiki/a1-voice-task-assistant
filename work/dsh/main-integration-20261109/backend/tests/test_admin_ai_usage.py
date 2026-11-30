"""Test read-only admin model usage aggregation against an isolated SQLite ledger.
The pilot admin fixture, fixed clock, and connection probes use synthetic data.
No model calls, network requests, or production data are used.
"""
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from test_personal_pilot import pilot  # noqa: F401
from test_admin_center import grant

A = '/api/v1/admin/ai-usage'
AT = '2026-11-30T04:00:00+00:00'


@pytest.fixture
def usage(pilot, tmp_path, monkeypatch):
    """Provide a fixed-clock admin client with an isolated synthetic model-budget ledger."""
    from app import admin_ai_usage as module, live_model_budget as budget
    class Clock(datetime):
        """Freeze usage aggregation time to make daily and monthly boundaries deterministic."""
        @classmethod
        def now(cls, tz=None):
            """Return the fixed usage clock converted to the requested timezone."""
            return datetime(2026, 11, 30, 12, tzinfo=timezone.utc).astimezone(tz)
    monkeypatch.setattr(module, 'datetime', Clock)
    state = tmp_path / 'usage # ledger?'
    (state / 'data').mkdir(parents=True)
    file = budget.path(state)
    cfg = {'stage_id': 'test', 'account_ref': 'test', 'owner_scope_sha256': 'a' * 64, 'pricing_ref': 'test'}
    budget.initialize(file, cfg)
    pilot.app.state.recording_analyzer = SimpleNamespace(budget_state=state)
    client, _ = pilot.login()
    grant(pilot)
    return SimpleNamespace(pilot=pilot, c=client, file=file, module=module)


def attempt(lab, identifier='missing', *, state='settled', cost=100, tokens=30, at=AT, usage=None):
    """Insert a synthetic ledger attempt with configurable accounting and malformed-row inputs."""
    payload = usage if usage is not None else (json.dumps({'prompt_tokens': 10, 'completion_tokens': tokens - 10,
                                                          'total_tokens': tokens}) if state == 'settled' else None)
    with sqlite3.connect(lab.file) as db:
        key = str(db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0])
        db.execute('INSERT INTO attempts(key,recording_id,audio_sha256,text_sha256,request_sha256,pricing_ref,state,held_micro_cny,usage_json,started_at) VALUES(?,?,?,?,?,?,?,?,?,?)',
                   (key, identifier, 'a', 'b', 'c', 'test', state, cost, payload, at))


def owner(kind, identifier, creator, *, org=None):
    """Persist a source record used to resolve usage ownership within an organization."""
    from app.models import Session, Record
    from app.demo_mvp import ORG
    with Session() as db:
        db.add(Record(id=identifier, organization_id=org or ORG, kind=kind,
                      data=json.dumps({'created_by': creator})))
        db.commit()


def test_ai_usage_requires_admin(pilot, tmp_path, monkeypatch):
    """Verify unauthenticated and unauthorized requests cannot open the usage ledger."""
    from app import admin_ai_usage
    def forbidden(*args, **kwargs):
        """Fail the test if the protected ledger operation is reached."""
        pytest.fail('unauthorized request opened ledger')
    monkeypatch.setattr(admin_ai_usage.budget, 'path', forbidden)
    c = pilot.client()
    assert c.get(A).status_code == 401
    c, _ = pilot.login(c)
    assert c.get(A).status_code == 403


def test_ai_usage_cost_only_settled(usage):
    """Verify costs and tokens include only settled usage while unresolved attempts remain counted."""
    attempt(usage, cost=123, tokens=40)
    # Reserved amounts are exposure, not settled spend, and must not inflate cost totals.
    attempt(usage, state='unknown', cost=4_000_000)
    attempt(usage, state='reserved', cost=4_000_000)
    response = usage.c.get(A)
    assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
    data = response.json()
    expected = {'calls': 3, 'tokens': 40, 'cost_micro_cny': 123, 'unknown_calls': 2}
    assert data['totals'] == dict(today=expected, month=expected, range=expected)
    assert data['daily'][-1] == {'date': '2026-11-30', **expected}
    assert len(data['daily']) == 30 and data['daily'][0]['date'] == '2026-11-01'
    assert all(row['calls'] == row['tokens'] == row['cost_micro_cny'] == row['unknown_calls'] == 0
               for row in data['daily'][:-1])
    assert data['by_source'][1] == {'source': 'text', 'calls': 0, 'tokens': 0, 'cost_micro_cny': 0}
    assert data['currency'] == 'CNY' and data['timezone'] == 'Asia/Shanghai' and data['skipped_rows'] == 0


def test_ai_usage_beijing_day_boundary(usage):
    """Verify Shanghai day boundaries and exclusion of ledger timestamps later than now."""
    # Shanghai midnight is 16:00 UTC on the preceding calendar day.
    attempt(usage, at='2026-11-29T16:30:00Z')
    attempt(usage, at='2026-11-29T15:59:59+00:00')
    attempt(usage, at='2026-11-30T13:00:00+00:00')  # future, outside "to now"
    data = usage.c.get(A).json()
    assert data['totals']['today']['calls'] == 1
    assert data['daily'][-2]['calls'] == data['daily'][-1]['calls'] == 1
    assert data['totals']['range']['calls'] == 2


def test_ai_usage_member_and_source(usage):
    """Verify scoped ownership, retry attribution, source totals, and the sorted member limit."""
    owner('text_command', 'text-a', {'id': 'alice', 'name': '甲'})
    owner('leader_recording', 'rec-a', {'id': 'bob', 'name': '乙'})
    owner('leader_recording', 'no-name', {'id': 'no-name'})
    owner('leader_recording', 'foreign', {'id': 'foreign', 'name': '外部'}, org='another-org')
    owner('task', 'wrong-kind', {'id': 'wrong', 'name': '错误类型'})
    for identifier, cost in [('text-command:text-a', 200), ('rec-a', 100), ('rec-a:retry1', 100),
                             ('missing', 25), ('no-name', 10), ('foreign', 0), ('wrong-kind', 0)]:
        attempt(usage, identifier, cost=cost)
    data = usage.c.get(A).json()
    members = data['by_member']
    assert [row['id'] for row in members] == ['bob', 'alice', None, 'no-name']
    assert members[0] == {'id': 'bob', 'name': '乙', 'calls': 2, 'tokens': 60, 'cost_micro_cny': 200}
    assert members[1]['name'] == '甲'
    assert members[2]['name'] == '已删除的记录' and members[2]['calls'] == 3
    assert members[3]['name'] == 'no-name'
    assert data['by_source'] == [
        {'source': 'recording', 'calls': 6, 'tokens': 180, 'cost_micro_cny': 235},
        {'source': 'text', 'calls': 1, 'tokens': 30, 'cost_micro_cny': 200}]
    # The member cap is applied after cost/call sorting.
    for i in range(51):
        identifier = 'extra-' + str(i)
        owner('leader_recording', identifier, {'id': identifier})
        attempt(usage, identifier, cost=1000 + i)
    members = usage.c.get(A).json()['by_member']
    assert len(members) == 50 and members[0]['id'] == 'extra-50' and members[-1]['id'] == 'extra-1'


def test_ai_usage_month_total(usage):
    """Verify month totals remain independent of the selected shorter chart range."""
    attempt(usage, cost=500, at='2026-11-01T00:00:00+00:00')
    attempt(usage, cost=700, at='2026-10-31T15:59:59+00:00')
    attempt(usage, cost=100)
    data = usage.c.get(A + '?days=7').json()
    assert data['totals']['month'] == {'calls': 2, 'tokens': 60, 'cost_micro_cny': 600, 'unknown_calls': 0}
    assert data['totals']['range']['cost_micro_cny'] == 100
    assert len(data['daily']) == 7 and data['daily'][0]['date'] == '2026-11-24'


def test_ai_usage_unavailable_and_bad_rows(usage):
    """Verify missing or unreadable ledgers degrade safely and malformed rows are skipped."""
    analyzer = usage.pilot.app.state.recording_analyzer
    del usage.pilot.app.state.recording_analyzer
    assert usage.c.get(A).json() == {'available': False, 'reason': 'NO_LIVE_MODEL', 'days': 30}
    usage.pilot.app.state.recording_analyzer = SimpleNamespace(budget_state=usage.file.parent / 'missing')
    assert usage.c.get(A + '?days=7').json() == {'available': False, 'reason': 'LEDGER_MISSING', 'days': 7}
    assert not (usage.file.parent / 'missing').exists()
    usage.pilot.app.state.recording_analyzer = analyzer
    attempt(usage)
    attempt(usage, usage='{broken')
    attempt(usage, cost=-1)
    attempt(usage, tokens=-2)
    attempt(usage, usage='[]')
    attempt(usage, at='bad-date')
    attempt(usage, at='2026-11-30T04:00:00')
    attempt(usage, state='invalid')
    attempt(usage, usage='{"prompt_tokens":true,"completion_tokens":1,"total_tokens":2}')
    attempt(usage, at='9999-12-31T23:59:59+00:00')
    attempt(usage, cost=1.5)
    for pricing in ('{broken', '{"in_cents":-1,"out_cents":2}'):
        attempt(usage)
        with sqlite3.connect(usage.file) as db:
            db.execute('UPDATE attempts SET pricing_json=? WHERE key=(SELECT key FROM attempts ORDER BY CAST(key AS INTEGER) DESC LIMIT 1)', (pricing,))
    data = usage.c.get(A).json()
    assert data['available'] and data['skipped_rows'] == 12 and data['totals']['range']['calls'] == 1
    usage.file.write_bytes(b'not a sqlite database')
    assert usage.c.get(A).json() == {'available': False, 'reason': 'LEDGER_UNREADABLE', 'days': 30}


def test_ai_usage_is_read_only(usage, monkeypatch):
    """Verify aggregation preserves ledger bytes, avoids writer locks, and closes connections."""
    from app import live_model_budget as budget
    attempt(usage)
    with sqlite3.connect(usage.file) as db:
        db.execute('ALTER TABLE attempts DROP COLUMN pricing_json')
    before = hashlib.sha256(usage.file.read_bytes()).hexdigest()
    files_before = set(usage.file.parent.iterdir())
    original = sqlite3.connect
    active = []
    class ReadConnection(sqlite3.Connection):
        """Probe writer availability during reads and capture connections for teardown assertions."""
        def execute(self, sql, *args, **kwargs):
            """Execute a read and prove another connection can immediately acquire a write reservation."""
            result = super().execute(sql, *args, **kwargs)
            # A zero-timeout writer detects a read transaction that would retain a database lock.
            with original(usage.file, timeout=0) as writer:
                writer.execute('BEGIN IMMEDIATE')
                writer.rollback()
            active.append(self)
            return result
    def connect(*args, **kwargs):
        """Require the read-only URI and bounded timeout, then return an instrumented connection."""
        assert args[0].endswith('?mode=ro') and kwargs['uri'] is True and kwargs['timeout'] == 2
        return original(*args, factory=ReadConnection, **kwargs)
    def forbidden(*args, **kwargs):
        """Fail the test if the protected ledger operation is reached."""
        pytest.fail('mutating budget helper called')
    # These budget helpers may initialize or mutate state, so the read endpoint must bypass them.
    for name in ('connect', 'summary', 'totals', 'reserve', 'settle'):
        monkeypatch.setattr(budget, name, forbidden)
    monkeypatch.setattr(usage.module.sqlite3, 'connect', connect)
    assert usage.c.get(A).json()['available']
    assert active
    for connection in active:
        with pytest.raises(sqlite3.ProgrammingError):
            connection.cursor()
    assert hashlib.sha256(usage.file.read_bytes()).hexdigest() == before
    assert set(usage.file.parent.iterdir()) == files_before


def test_ai_usage_days_validation(usage):
    """Verify only supported exact day-range values are accepted."""
    for value in ('0', '1', '8', '31', '-7', 'abc', '7.0', '', '030'):
        response = usage.c.get(A, params={'days': value})
        assert response.status_code == 400 and response.json()['error']['code'] == 'INVALID_RANGE'
    for days in (7, 30, 90):
        data = usage.c.get(A, params={'days': days}).json()
        assert data['available'] and data['days'] == days and len(data['daily']) == days


def test_ai_usage_missing_column_unreadable(usage):
    """Verify an incompatible ledger schema returns unavailable without modifying the database."""
    attempt(usage)
    with sqlite3.connect(usage.file) as db:
        db.execute('ALTER TABLE attempts DROP COLUMN started_at')
    before = hashlib.sha256(usage.file.read_bytes()).hexdigest()
    response = usage.c.get(A)
    assert response.status_code == 200
    assert response.json() == {'available': False, 'reason': 'LEDGER_UNREADABLE', 'days': 30}
    assert hashlib.sha256(usage.file.read_bytes()).hexdigest() == before


def test_ai_usage_retry_shares_owner_lookup(usage, monkeypatch):
    """Verify retries share one source-owner lookup while both attempts contribute usage."""
    from app.models import Session, Record
    owner('leader_recording', 'rec', {'id': 'bob', 'name': '乙'})
    attempt(usage, 'rec')
    attempt(usage, 'rec:retry1')
    calls = []
    original = Session.class_.get
    def get(self, entity, identifier, *args, **kwargs):
        """Count source-record lookups while preserving the session's normal retrieval behavior."""
        if entity is Record and identifier == 'rec':
            calls.append(identifier)
        return original(self, entity, identifier, *args, **kwargs)
    monkeypatch.setattr(Session.class_, 'get', get)
    response = usage.c.get(A)
    assert response.status_code == 200
    assert calls == ['rec']
    assert response.json()['by_member'] == [
        {'id': 'bob', 'name': '乙', 'calls': 2, 'tokens': 60, 'cost_micro_cny': 200}]
