"""Daily auto-archive scheduling decisions (Asia/Shanghai, 03:30).

The fake archive_job keeps this module free of real timer waits; every record
is synthetic and lives in the per-test temporary personal state.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from test_admin_center import admin  # noqa: F401 - fixture re-export
from test_leader_console import ok
from test_personal_pilot import pilot  # noqa: F401 - fixture re-export

A = '/api/v1/admin'
TZ = ZoneInfo('Asia/Shanghai')


def at(day, hour, minute=0):
    """Return a fixed November fixture timestamp in the Shanghai timezone."""
    return datetime(2026, 11, day, hour, minute, tzinfo=TZ)


def test_due_day_and_next_run_are_shanghai_local(setup):
    """Verify the 03:30 boundary and next-run calculation use the Shanghai calendar day."""
    from app import archive_scheduler
    assert archive_scheduler.due_day(at(13, 3, 29)) is None
    assert archive_scheduler.due_day(at(13, 3, 30)) == '2026-11-13'
    assert archive_scheduler.next_run_at(at(13, 3, 31)) == at(14, 3, 30)
    assert archive_scheduler.next_run_at(at(13, 3, 29)) == at(13, 3, 30)
    # 19:30 UTC is already the next Shanghai day.
    assert archive_scheduler.due_day(
        datetime(2026, 11, 13, 19, 30, tzinfo=ZoneInfo('UTC'))) == '2026-11-14'


def test_tick_is_idempotent_per_day_and_audits_counts(admin, monkeypatch):
    """Verify one daily run writes a marker and count-only audit, then skips repeated ticks."""
    from app import archive_scheduler
    from app.models import Record, Session
    pilot, client = admin
    saved = ok(client.put(A + '/archive-settings',
                          json={'version': 0, 'auto_archive_days': 90}))
    assert saved['auto_archive_effective_at']
    calls = []

    def fake(db, *, now_at=None, apply=False):
        """Record the archive invocation and return deterministic synthetic archive counts."""
        calls.append((now_at, apply))
        return {'enabled': True, 'days': 90, 'apply': True, 'archived': 2,
                'skipped': 1, 'effective_missing': False}

    monkeypatch.setattr(archive_scheduler.archive_job, 'run', fake)
    with Session() as db:
        before = archive_scheduler.tick(db, at(13, 3, 29))
    assert before == {'ran': False, 'reason': 'before-run-time', 'day': None}
    with Session() as db:
        first = archive_scheduler.tick(db, at(13, 3, 30))
    assert first['ran'] is True and first['day'] == '2026-11-13'
    assert calls == [(at(13, 3, 30), True)]
    with Session() as db:
        marker = db.query(Record).filter_by(
            kind=archive_scheduler.MARKER_KIND, dedup='2026-11-13').one()
        from app.service import unpack
        assert unpack(marker)['archived'] == 2
        # A new tick on the same Shanghai day must observe the persisted completion marker.
        second = archive_scheduler.tick(db, at(13, 4, 0))
    assert second['reason'] == 'already-ran' and len(calls) == 1
    with Session() as db:
        events = [unpack(row) for row in db.query(Record).filter_by(
            organization_id=marker.organization_id, kind='audit').all()]
    daily = [event for event in events if event.get('event') == 'auto_archive_daily']
    assert daily and daily[-1]['details'] == {'archived': 2, 'skipped': 1, 'days': 90}
    assert 'title' not in daily[-1]['details']


def test_tick_establishes_effective_start_for_the_default_setting(admin):
    """Verify the first tick establishes the default effective start and disabled settings skip work."""
    from app import archive_scheduler
    from app.models import Session
    pilot, client = admin
    with Session() as db:
        started = archive_scheduler.tick(db, at(13, 3, 30))
    assert started['reason'] == 'effective-started' and started['ran'] is False
    assert started['effective_at'] == at(13, 3, 30).isoformat()
    saved = ok(client.get(A + '/archive-settings'))
    assert saved['auto_archive_effective_at'] == at(13, 3, 30).isoformat()
    ok(client.put(A + '/archive-settings',
                  json={'version': saved['version'], 'auto_archive_days': None}))
    with Session() as db:
        disabled = archive_scheduler.tick(db, at(13, 3, 30))
    assert disabled['reason'] == 'disabled' and disabled['ran'] is False


def test_tick_failure_leaves_no_marker_for_retry(admin, monkeypatch):
    """Verify a failed archive job leaves no daily marker so a later tick can retry."""
    from app import archive_scheduler
    from app.models import Session
    pilot, client = admin
    ok(client.put(A + '/archive-settings',
                  json={'version': 0, 'auto_archive_days': 90}))
    calls = []

    def broken(db, *, now_at=None, apply=False):
        """Record the archive attempt and raise a synthetic job failure."""
        calls.append(now_at)
        raise RuntimeError('synthetic failure')

    monkeypatch.setattr(archive_scheduler.archive_job, 'run', broken)
    with Session() as db:
        with pytest.raises(RuntimeError):
            archive_scheduler.tick(db, at(13, 3, 30))
        # Failed work must not consume the daily slot and prevent a later retry.
        assert archive_scheduler.marker_exists(db, '2026-11-13') is False
    assert len(calls) == 1
