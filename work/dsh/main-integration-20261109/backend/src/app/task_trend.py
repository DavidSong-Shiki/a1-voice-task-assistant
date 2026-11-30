"""Fixed-range task_index chart counts replace all-task Python bucketing for admin
7/14-day views and the leader Monday-Sunday week using constant GROUP BY queries.
models.now writes UTC +00:00 ISO strings; legacy values may use Z, offsets or no zone.
SQL returns NULL for naive or SQLite-unreadable timestamps, matching admin_center._parse;
_residual_counts uses Python helpers to preserve the original exact results.
Archives remain in history. Admin scope mirrors admin_center._task_records (organization,
task/task_request, demo_mvp, no acceptance_run_id); leader scope mirrors
leader_console.own_rows (organization, task/task_request, demo_mvp, created_by)."""
from __future__ import annotations

import json
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app import demo_mvp as m
from app import task_index

TZ = ZoneInfo('Asia/Shanghai')

_ADMIN_SCOPE = (
    "{p}organization_id = :org AND {p}kind IN ('task', 'task_request') "
    "AND {p}source_kind = :source AND {p}acceptance_run_id_present = 0"
)
_LEADER_SCOPE = (
    "{p}organization_id = :org AND {p}kind IN ('task', 'task_request') "
    "AND {p}source_kind = :source AND {p}creator_id = :creator"
)


def _aware_sql(column):
    """A tz-aware ISO string that admin_center._parse can read.

    Only an uppercase Z or a +/- offset in the time part counts.  SQLite also
    accepts lowercase z, but Python's fromisoformat does not, so including it
    would make the SQL path count rows the Python path drops.
    """
    return (
        f"(typeof({column}) = 'text' AND (substr({column}, -1) = 'Z' "
        f"OR instr(substr({column}, 11), '+') > 0 "
        f"OR instr(substr({column}, 11), '-') > 0))"
    )


def _day_sql(column):
    """Shanghai calendar day of a stored ISO timestamp (NULL when unusable)."""
    return (
        f"CASE WHEN {_aware_sql(column)} AND datetime({column}) IS NOT NULL "
        f"THEN date(datetime({column}, '+8 hours')) END"
    )


def _params(now_at, window_start, creator=None):
    """Build aggregate query parameters with optional leader ownership scoping."""
    params = {
        'org': m.ORG,
        'source': m.SOURCE,
        'now': now_at.isoformat(),
        'window': window_start.isoformat(),
    }
    if creator is not None:
        params['creator'] = creator
    return params


def _result(day_list, created, completed, tasks_completed, unknown):
    """Fill requested calendar buckets and attach completion totals and unknown counts."""
    trend = []
    for day in day_list:
        key = day.isoformat()
        trend.append({'date': key, 'created': created.get(key, 0),
                      'completed': completed.get(key, 0)})
    return {'trend': trend, 'tasks_completed': tasks_completed,
            'completed_unknown': unknown}


def _sql_counts(db, scope, params, now_at, window_start):
    """Constant-number-of-statements aggregates.

    Rows whose timestamps cannot be compared exactly (same-second ties caused
    by SQLite dropping fractional seconds) or cannot be parsed by SQLite are
    deliberately left to _residual_counts so the Python epoch/microsecond
    ordering still decides.
    """
    created_sql = _day_sql('created_at')
    completed_sql = _day_sql('completed_at')
    ambiguous = (
        "datetime(completed_at) = datetime(created_at) "
        "OR datetime(completed_at) = datetime(:now) "
        "OR datetime(completed_at) = datetime(:window)"
    )

    created = {}
    for day, count in db.execute(text(
            f"SELECT {created_sql} AS day, COUNT(*) FROM task_index "
            f"WHERE {scope} GROUP BY day"), params):
        if day is not None:
            created[str(day)] = int(count)

    base = (f"{scope} AND status = 'completed' "
            f"AND {created_sql} IS NOT NULL AND {completed_sql} IS NOT NULL")
    completed = {}
    tasks_completed = 0
    for day, count, in_window in db.execute(text(
            f"SELECT {completed_sql} AS day, COUNT(*), "
            f"SUM(CASE WHEN datetime(completed_at) >= datetime(:window) "
            f"THEN 1 ELSE 0 END) "
            f"FROM task_index WHERE {base} AND NOT ({ambiguous}) "
            f"AND datetime(completed_at) >= datetime(created_at) "
            f"AND datetime(completed_at) <= datetime(:now) GROUP BY day"), params):
        completed[str(day)] = int(count)
        tasks_completed += int(in_window or 0)

    unknown = db.execute(text(
        f"SELECT COUNT(*) FROM task_index WHERE {base} AND NOT ({ambiguous}) "
        f"AND NOT (datetime(completed_at) >= datetime(created_at) "
        f"AND datetime(completed_at) <= datetime(:now))"), params).scalar_one()
    return created, completed, tasks_completed, int(unknown)


def _residual_counts(db, scope, params, now_at, window_start, created):
    """Resolve rows the day expression cannot prove, with the Python helpers.

    This is what keeps naive/mixed timestamps and the accept-review/reply
    completion fallbacks identical to the pre-SQL code.
    """
    from app import admin_center

    created_sql = _day_sql('ti.created_at')
    completed_sql = _day_sql('ti.completed_at')
    ambiguous = (
        "ti.status = 'completed' AND ("
        "datetime(ti.completed_at) = datetime(ti.created_at) "
        "OR datetime(ti.completed_at) = datetime(:now) "
        "OR datetime(ti.completed_at) = datetime(:window))"
    )
    rows = db.execute(text(
        f"SELECT ti.record_id, ti.kind, r.data, ti.created_at, ti.status, "
        f"{created_sql} AS created_day "
        f"FROM task_index ti JOIN records r ON r.id = ti.record_id "
        f"WHERE {scope.format(p='ti.')} AND ({created_sql} IS NULL "
        f"OR (ti.status = 'completed' AND {completed_sql} IS NULL) "
        f"OR ({ambiguous}))"), params)

    completed = {}
    tasks_completed = 0
    unknown = 0
    for _record_id, kind, data, created_raw, status, created_day in rows:
        value = json.loads(data)
        day = admin_center._day(created_raw)
        # Only add what the SQL aggregate did not already count; an ambiguous
        # completion still has its created day counted there exactly once.
        if created_day is None and day is not None:
            created[day] = created.get(day, 0) + 1
        if status != 'completed':
            continue
        completion = admin_center._completion_at(kind, value)
        instant = admin_center._parse(created_raw)
        if (completion is None or instant is None or completion < instant
                or completion > now_at):
            unknown += 1
            continue
        bucket = completion.astimezone(TZ).date().isoformat()
        completed[bucket] = completed.get(bucket, 0) + 1
        if completion >= window_start:
            tasks_completed += 1
    return completed, tasks_completed, unknown


def admin_sql(db, days, now_at=None):
    """Admin overview trend from task_index, or None when the index is cold.

    The caller keeps using its existing Python loop in the None case.
    """
    if not task_index.available(db, m.ORG):
        return None
    now_at = now_at or datetime.now(timezone.utc)
    today = now_at.astimezone(TZ).date()
    window_start = now_at - timedelta(days=days)
    params = _params(now_at, window_start)
    created, completed, tasks_completed, unknown = _sql_counts(
        db, _ADMIN_SCOPE.format(p=''), params, now_at, window_start)
    extra, extra_completed, extra_unknown = _residual_counts(
        db, _ADMIN_SCOPE, params, now_at, window_start, created)
    completed.update({day: completed.get(day, 0) + count
                      for day, count in extra.items()})
    day_list = [today - timedelta(days=index)
                for index in range(days - 1, -1, -1)]
    return _result(day_list, created, completed,
                   tasks_completed + extra_completed, unknown + extra_unknown)


def admin_python(db, days, now_at=None):
    """Reference/fallback version of admin_sql, using the original helpers."""
    from app import admin_center

    now_at = now_at or datetime.now(timezone.utc)
    today = now_at.astimezone(TZ).date()
    window_start = now_at - timedelta(days=days)
    created = {}
    completed = {}
    tasks_completed = 0
    unknown = 0
    for row, value in admin_center._task_records(db):
        instant = admin_center._parse(row.created_at)
        day = admin_center._day(row.created_at)
        if day is not None:
            created[day] = created.get(day, 0) + 1
        if (value.get('status') or 'open') != 'completed':
            continue
        completion = admin_center._completion_at(row.kind, value)
        if (completion is None or instant is None or completion < instant
                or completion > now_at):
            unknown += 1
            continue
        bucket = completion.astimezone(TZ).date().isoformat()
        completed[bucket] = completed.get(bucket, 0) + 1
        if completion >= window_start:
            tasks_completed += 1
    day_list = [today - timedelta(days=index)
                for index in range(days - 1, -1, -1)]
    return _result(day_list, created, completed, tasks_completed, unknown)


def admin(db, days, now_at=None):
    """Return the admin trend using SQL when available and the Python fallback otherwise."""
    result = admin_sql(db, days, now_at)
    return result if result is not None else admin_python(db, days, now_at)


def _week_dates(now_at):
    """Return the Monday-through-Sunday dates for the current Shanghai week."""
    today = now_at.astimezone(TZ).date()
    monday = today - timedelta(days=today.weekday())
    return [monday + timedelta(days=index) for index in range(7)]


def _week_start(day_list):
    """Return Shanghai midnight at the start of the supplied week."""
    return datetime.combine(day_list[0], time.min, tzinfo=TZ)


def leader_sql(db, user, now_at=None):
    """Current Monday-Sunday leader trend from task_index, or None.

    Scope mirrors leader_console.own_rows: demo_mvp tasks/requests created by
    this leader, archived included.
    """
    if not task_index.available(db, m.ORG):
        return None
    now_at = now_at or datetime.now(timezone.utc)
    day_list = _week_dates(now_at)
    window_start = _week_start(day_list)
    params = _params(now_at, window_start, user['id'])
    created, completed, tasks_completed, unknown = _sql_counts(
        db, _LEADER_SCOPE.format(p=''), params, now_at, window_start)
    extra, extra_completed, extra_unknown = _residual_counts(
        db, _LEADER_SCOPE, params, now_at, window_start, created)
    completed.update({day: completed.get(day, 0) + count
                      for day, count in extra.items()})
    return _result(day_list, created, completed,
                   tasks_completed + extra_completed, unknown + extra_unknown)


def leader_python(db, user, now_at=None):
    """Reference/fallback version of leader_sql, using the original helpers."""
    from app import admin_center, leader_console

    now_at = now_at or datetime.now(timezone.utc)
    day_list = _week_dates(now_at)
    window_start = _week_start(day_list)
    created = {}
    completed = {}
    tasks_completed = 0
    unknown = 0
    for row in leader_console.own_rows(db, user, ('task', 'task_request')):
        value = json.loads(row.data)
        instant = admin_center._parse(row.created_at)
        day = admin_center._day(row.created_at)
        if day is not None:
            created[day] = created.get(day, 0) + 1
        if (value.get('status') or 'open') != 'completed':
            continue
        completion = admin_center._completion_at(row.kind, value)
        if (completion is None or instant is None or completion < instant
                or completion > now_at):
            unknown += 1
            continue
        bucket = completion.astimezone(TZ).date().isoformat()
        completed[bucket] = completed.get(bucket, 0) + 1
        if completion >= window_start:
            tasks_completed += 1
    return _result(day_list, created, completed, tasks_completed, unknown)


def leader(db, user, now_at=None):
    """Return the leader trend using SQL when available and the Python fallback otherwise."""
    result = leader_sql(db, user, now_at)
    return result if result is not None else leader_python(db, user, now_at)
