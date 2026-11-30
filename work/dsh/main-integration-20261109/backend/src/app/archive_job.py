"""Batched auto-archive for completed/cancelled demo-mvp tasks, excluding acceptance runs.
The personal_pilot lifespan calls archive_scheduler once per Shanghai day; the manual
backend/tools/auto_archive.py entrypoint defaults to a dry run. Completion uses
cancelled_at, completed_at, updated_at, then created_at, and must be older than
auto_archive_days. The scheduled auto_archive_effective_at gate prevents bulk
history archival on enable/shorten; explicit days deliberately bypasses that gate.
Skip fully archived tasks; use BEGIN IMMEDIATE, version CAS without conflict retries,
and one counts-only audit event per applied batch."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_, select, text, update

from app import admin_center, demo_mvp as m, task_index
from app.models import Record
from app.service import unpack

BATCH = 200
AUTO_ACTOR = {'id': 'system:auto_archive', 'name': '自动归档'}
KINDS = ('task', 'task_request')


def _completion_stamp(value, created_at):
    """Choose the cancellation, completion, update, or creation timestamp in that order."""
    return (value.get('cancelled_at') or value.get('completed_at')
            or value.get('updated_at') or created_at)


def _archived_for_all(value):
    """True when every archive party already has a mark (legacy covers both)."""
    parties = m.archive_parties(value)
    marks = value.get('archived_for')
    if isinstance(marks, dict):
        return bool(parties) and all(
            isinstance(marks.get(user_id), dict) and marks[user_id].get('at')
            for user_id in parties)
    return bool(value.get('archived_at'))


def _eligible(value, created_at, cutoff, not_before=None):
    """Check source, terminal status, archive marks, and completion time against the window."""
    if value.get('source_kind') != m.SOURCE or value.get('acceptance_run_id'):
        return False
    if _archived_for_all(value):
        return False
    if value.get('status') not in ('completed', 'cancelled'):
        return False
    try:
        stamp = m.aware(_completion_stamp(value, created_at))
        if not_before is not None and stamp < not_before:
            return False
        return stamp < cutoff
    except Exception:
        return False


def _index_page(db, after, limit, cutoff, not_before=None):
    """Fetch an ordered index candidate page after the optional keyset cursor."""
    sql = (
        "SELECT record_id, created_at FROM task_index WHERE "
        "organization_id = :organization_id AND kind IN ('task','task_request') "
        "AND source_kind = :source_kind AND acceptance_run_id_present = 0 "
        "AND status IN ('completed','cancelled') "
        "AND ("
        "  (creator_id IS NULL OR NOT EXISTS (SELECT 1 FROM task_archive_marks am "
        "    WHERE am.record_id = task_index.record_id AND am.user_id = task_index.creator_id)) "
        "  OR (assignee_id IS NULL OR NOT EXISTS (SELECT 1 FROM task_archive_marks am "
        "    WHERE am.record_id = task_index.record_id AND am.user_id = task_index.assignee_id))"
        ") "
        "AND COALESCE(cancelled_at, completed_at, updated_at, created_at) < :cutoff"
    )
    if not_before is not None:
        sql += (" AND COALESCE(cancelled_at, completed_at, updated_at, created_at) "
                ">= :not_before")
    params = {'organization_id': m.ORG, 'source_kind': m.SOURCE,
              'cutoff': cutoff.isoformat(), 'limit': limit}
    if not_before is not None:
        params['not_before'] = not_before.isoformat()
    # The timestamp/ID cursor stays stable as earlier batches add archive marks.
    if after is not None:
        sql += (" AND (created_at < :after_created OR "
                "(created_at = :after_created AND record_id > :after_id))")
        params.update(after_created=after[0], after_id=after[1])
    sql += ' ORDER BY created_at DESC, record_id ASC LIMIT :limit'
    return [(row[1], row[0]) for row in db.execute(text(sql), params)]


def _fallback_page(db, after, limit, cutoff):
    """Fetch a keyset page of task rows when the task index is unavailable."""
    query = select(Record).where(
        Record.organization_id == m.ORG, Record.kind.in_(KINDS),
    ).order_by(Record.created_at.desc(), Record.id.asc()).limit(limit)
    if after is not None:
        query = query.where(or_(
            Record.created_at < after[0],
            and_(Record.created_at == after[0], Record.id > after[1]),
        ))
    rows = list(db.scalars(query))
    return [(row.created_at, row.id) for row in rows], rows


def _archive_value(value, archive_at):
    """Copy a task payload and add missing party marks while retaining legacy archive fields."""
    updated = dict(value)
    marks = dict(value.get('archived_for')) if isinstance(value.get('archived_for'), dict) else {}
    # Preserve existing party timestamps while filling only missing archive marks.
    for user_id in m.archive_parties(value):
        marks.setdefault(user_id, {'at': archive_at, 'by': AUTO_ACTOR})
    updated['archived_for'] = marks
    # Keep the legacy shared fields for older readers; task_archive_marks is
    # authoritative once archived_for exists.
    updated['archived_at'] = archive_at
    updated['archived_by'] = AUTO_ACTOR
    return updated


def run(db, *, days=None, now_at=None, apply=False, batch_size=BATCH):
    """Archive eligible tasks in batches, or report what would be archived.

    ``days is None`` reads the org setting; an explicit stored ``None`` means
    auto-archive is off. The caller owns the Session; dry runs never commit.
    """
    if batch_size < 1:
        raise ValueError('batch_size must be positive')
    if now_at is None:
        now_at = datetime.now(timezone.utc)
    elif not isinstance(now_at, datetime):
        now_at = m.aware(now_at)
    if now_at.tzinfo is None:
        raise ValueError('now_at must be timezone-aware')
    explicit_days = days is not None
    effective_at = None
    if days is None:
        setting = admin_center._settings(db)
        days = setting['auto_archive_days']
        effective_at = setting['auto_archive_effective_at']
        if days is None:
            return {'enabled': False, 'days': None, 'apply': bool(apply), 'archived': 0,
                    'skipped': 0, 'scanned': 0, 'batches': 0, 'effective_at': None}
        if not effective_at:
            # A legacy enabled setting has no start time. Do not guess one and
            # archive history in bulk; the admin must save the setting once.
            return {'enabled': True, 'days': days, 'apply': bool(apply), 'archived': 0,
                    'skipped': 0, 'scanned': 0, 'batches': 0,
                    'effective_at': None, 'effective_missing': True}
    elif not isinstance(days, int) or isinstance(days, bool) or days < 1:
        raise ValueError('days must be a positive integer')
    cutoff = now_at - timedelta(days=days)
    not_before = None if explicit_days else m.aware(effective_at)
    archive_at = now_at.isoformat()
    indexed = task_index.available(db, m.ORG)
    total_archived = 0
    total_skipped = 0
    scanned = 0
    batches = 0
    after = None
    while True:
        db.rollback()
        if apply:
            # Serialise each batch against other writers before reading it, so a
            # concurrent archive/update cannot interleave between read and CAS.
            db.execute(text('BEGIN IMMEDIATE'))
        if indexed:
            pairs = _index_page(db, after, batch_size, cutoff, not_before)
            rows = task_index.load_records(db, [record_id for _, record_id in pairs]) if pairs else []
        else:
            pairs, rows = _fallback_page(db, after, batch_size, cutoff)
        if not pairs:
            db.rollback()
            break
        batches += 1
        scanned += len(rows)
        changed = 0
        skipped = 0
        for row in rows:
            value = unpack(row)
            if not _eligible(value, row.created_at, cutoff, not_before):
                continue
            if not apply:
                changed += 1
                continue
            # A lost version race is counted as skipped instead of overwriting newer task data.
            result = db.execute(update(Record).where(
                Record.id == row.id, Record.organization_id == m.ORG,
                Record.version == row.version,
            ).values(data=m.dump(_archive_value(value, archive_at)),
                     version=Record.version + 1))
            if result.rowcount:
                changed += 1
            else:
                skipped += 1
        total_archived += changed
        total_skipped += skipped
        if apply and changed:
            m._audit(db, 'tasks_auto_archived', AUTO_ACTOR, None, {
                'archived': changed, 'skipped': skipped, 'days': days,
                'cutoff': cutoff.isoformat(),
            })
        if apply:
            db.commit()
        else:
            db.rollback()
        after = pairs[-1]
        if len(pairs) < batch_size:
            break
    return {'enabled': True, 'days': days, 'apply': bool(apply),
            'archived': total_archived, 'skipped': total_skipped,
            'scanned': scanned, 'batches': batches, 'cutoff': cutoff.isoformat(),
            'effective_at': effective_at,
            **({'effective_missing': False} if not explicit_days else {})}
