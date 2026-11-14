"""Daily auto-archive scheduler (Asia/Shanghai).

The personal_pilot app has no cron, so the workflow lifespan starts one
asyncio task that checks every five minutes whether the local clock has reached
03:30 and whether today's run marker already exists.  The real work runs in a
threadpool because archive_job is synchronous.

Idempotence is layered: a records row with kind "archive_job_run" and dedup
"YYYY-MM-DD" is written after a successful run, and archive_job itself uses a
version CAS plus keyset batches, so a retry or a second process cannot archive
the same task twice.  The admin setting must be enabled; the first check
persists its effective timestamp, so enabling never archives older history
retroactively.
"""
import asyncio
import logging
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app import admin_center, archive_job, demo_mvp as m
from app.models import Record, Session

LOG = logging.getLogger(__name__)
TZ = ZoneInfo('Asia/Shanghai')
RUN_AT = time(3, 30)
MARKER_KIND = 'archive_job_run'
CHECK_SECONDS = 300


def local_now(now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('now must be timezone-aware')
    return now.astimezone(TZ)


def due_day(now=None):
    """The Asia/Shanghai date whose 03:30 run is due, or None before 03:30."""
    local = local_now(now)
    if local.time() < RUN_AT:
        return None
    return local.date().isoformat()


def next_run_at(now=None):
    """The next 03:30 Asia/Shanghai instant (today if still ahead)."""
    local = local_now(now)
    candidate = datetime.combine(local.date(), RUN_AT, tzinfo=TZ)
    if candidate <= local:
        candidate += timedelta(days=1)
    return candidate


def marker_exists(db, day):
    return db.scalar(select(Record).where(
        Record.organization_id == m.ORG, Record.kind == MARKER_KIND,
        Record.dedup == day)) is not None


def tick(db, now=None):
    """Run today's archive once if due, enabled and not already recorded.

    Returns a small decision dict for tests and logs.  A run failure leaves no
    marker, so the next five-minute check retries; archive_job is idempotent.
    """
    day = due_day(now)
    if day is None:
        return {'ran': False, 'reason': 'before-run-time', 'day': None}
    setting = admin_center._settings(db)
    if setting['auto_archive_days'] is None:
        return {'ran': False, 'reason': 'disabled', 'day': day}
    if marker_exists(db, day):
        return {'ran': False, 'reason': 'already-ran', 'day': day}
    if not setting['auto_archive_effective_at']:
        stamp = admin_center.establish_auto_archive_effective(db, at=now)
        return {'ran': False, 'reason': 'effective-started', 'day': day,
                'effective_at': stamp}
    result = archive_job.run(db, now_at=now, apply=True)
    if result.get('effective_missing'):
        return {'ran': False, 'reason': 'effective-missing', 'day': day,
                'result': result}
    marker = Record(
        organization_id=m.ORG, kind=MARKER_KIND, dedup=day,
        data=m.dump({'day': day, 'archived': result['archived'],
                     'skipped': result['skipped'], 'days': result['days'],
                     'finished_at': m.now()}),
        created_at=m.now())
    db.add(marker)
    # The marker and its counts-only audit commit together: a failed audit must
    # not leave a marker that suppresses tomorrow's retry (and vice versa).
    m._audit(db, 'auto_archive_daily', archive_job.AUTO_ACTOR, None, {
        'archived': result['archived'], 'skipped': result['skipped'],
        'days': result['days']})
    try:
        db.commit()
    except Exception:
        db.rollback()
        # Another process won the marker; its run already covered today.
        if marker_exists(db, day):
            return {'ran': False, 'reason': 'already-ran', 'day': day}
        raise
    return {'ran': True, 'reason': 'archived', 'day': day, 'result': result}


def tick_session(now=None):
    db = Session()
    try:
        return tick(db, now)
    finally:
        db.close()


async def loop():
    from starlette.concurrency import run_in_threadpool

    while True:
        try:
            decision = await run_in_threadpool(tick_session)
            if decision.get('ran'):
                LOG.info('auto archive ran for %s: %s', decision['day'],
                         decision.get('result'))
        except asyncio.CancelledError:
            raise
        except Exception:
            LOG.exception('auto archive check failed; will retry')
        await asyncio.sleep(CHECK_SECONDS)
