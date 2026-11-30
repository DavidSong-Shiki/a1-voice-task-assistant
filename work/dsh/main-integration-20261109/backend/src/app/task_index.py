"""SQLite-maintained index of task/task_request JSON records for role list endpoints.
Three records triggers synchronize all ORM, raw, bulk and delete writers within
one statement and transaction; schema changes are additive and never alter records.
Request WHERE clauses avoid json_extract. available/select_ids/load_records select
candidate IDs in plain SQL, load primary keys, then retain Python permission checks.
shadow_check compares SQL selection with independent Python filtering in tests."""
from __future__ import annotations

import json
import logging
import sqlite3

TASK_KINDS = ('task', 'task_request')
SCHEMA_VERSION = 5
TRIGGER_VERSION = 5
DEFAULT_BATCH_SIZE = 500

# record_id is the records.id primary key; every other value is extracted from
# the record data JSON, except organization_id/kind/created_at, which are record
# columns.  Timestamps stay byte-for-byte the ISO strings the application wrote.
COLUMNS = (
    'record_id', 'organization_id', 'kind', 'status', 'source_kind',
    'synthetic', 'acceptance_run_id_present', 'creator_id', 'assignee_id',
    'assignee_identity_evidence', 'assignee_identity_organization_id',
    'assignee_department', 'created_at', 'due_at', 'completed_at',
    'cancelled_at', 'archived_at', 'updated_at',
)

# Column definitions used only for additive upgrades of an older index table.
COLUMN_DDL = {
    'organization_id': 'TEXT',
    'kind': 'TEXT',
    'status': 'TEXT',
    'source_kind': 'TEXT',
    'synthetic': 'INTEGER',
    'acceptance_run_id_present': 'INTEGER',
    'creator_id': 'TEXT',
    'assignee_id': 'TEXT',
    'assignee_identity_evidence': 'TEXT',
    'assignee_identity_organization_id': 'TEXT',
    'assignee_department': 'TEXT',
    'created_at': 'TEXT',
    'due_at': 'TEXT',
    'completed_at': 'TEXT',
    'cancelled_at': 'TEXT',
    'archived_at': 'TEXT',
    'updated_at': 'TEXT',
}

TRIGGER_NAMES = ('task_index_records_ai', 'task_index_records_au', 'task_index_records_ad')

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS task_index (
    record_id TEXT PRIMARY KEY,
    organization_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT,
    source_kind TEXT,
    synthetic INTEGER NOT NULL DEFAULT 0,
    acceptance_run_id_present INTEGER NOT NULL DEFAULT 0,
    creator_id TEXT,
    assignee_id TEXT,
    assignee_identity_evidence TEXT,
    assignee_identity_organization_id TEXT,
    assignee_department TEXT,
    created_at TEXT NOT NULL,
    due_at TEXT,
    completed_at TEXT,
    cancelled_at TEXT,
    archived_at TEXT,
    updated_at TEXT
)
"""

_CREATE_META = """
CREATE TABLE IF NOT EXISTS task_index_meta (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
)
"""

# Per-person archive marks, maintained from records.data.archived_for by the
# same triggers.  The legacy shared archived_at seeds a mark for creator and
# assignee until an explicit archived_for object exists.
_CREATE_MARKS = """
CREATE TABLE IF NOT EXISTS task_archive_marks (
    record_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    archived_at TEXT,
    PRIMARY KEY (record_id, user_id)
)
"""

_CREATE_MARKS_INDEX = (
    "CREATE INDEX IF NOT EXISTS task_archive_marks_user "
    "ON task_archive_marks (user_id, archived_at)"
)

_CREATE_INDEXES = (
    """CREATE INDEX IF NOT EXISTS task_index_org_creator
       ON task_index (organization_id, creator_id, status, created_at, record_id)""",
    """CREATE INDEX IF NOT EXISTS task_index_org_assignee
       ON task_index (organization_id, assignee_id, status, created_at, record_id)""",
    """CREATE INDEX IF NOT EXISTS task_index_org_kind_completed
       ON task_index (organization_id, kind, status, completed_at)""",
    """CREATE INDEX IF NOT EXISTS task_index_org_archived
       ON task_index (organization_id, archived_at)""",
)

_COLUMN_LIST = ', '.join(COLUMNS)
_INSERT_VALUES = """
        NEW.id,
        NEW.organization_id,
        NEW.kind,
        json_extract(NEW.data, '$.status'),
        json_extract(NEW.data, '$.source_kind'),
        CASE WHEN json_extract(NEW.data, '$.synthetic') = 1 THEN 1 ELSE 0 END,
        CASE WHEN COALESCE(json_extract(NEW.data, '$.acceptance_run_id'), '') = ''
             THEN 0 ELSE 1 END,
        json_extract(NEW.data, '$.created_by.id'),
        json_extract(NEW.data, '$.assignee.id'),
        json_extract(NEW.data, '$.assignee.identity_evidence'),
        json_extract(NEW.data, '$.assignee.identity_organization_id'),
        json_extract(NEW.data, '$.assignee.department'),
        NEW.created_at,
        json_extract(NEW.data, '$.due_at'),
        json_extract(NEW.data, '$.completed_at'),
        json_extract(NEW.data, '$.cancelled_at'),
        json_extract(NEW.data, '$.archived_at'),
        json_extract(NEW.data, '$.updated_at')
"""

_CREATE_TRIGGER_INSERT = f"""
CREATE TRIGGER IF NOT EXISTS task_index_records_ai
AFTER INSERT ON records
WHEN NEW.kind IN ('task', 'task_request')
BEGIN
    INSERT OR REPLACE INTO task_index ({_COLUMN_LIST})
    VALUES ({_INSERT_VALUES});
END
"""

# A kind change must remove the old row, so the update trigger deletes first and
# only re-inserts when the new kind is task-like.  OLD/NEW guards skip unrelated
# record updates (accounts, notices, receipts, ...).
_CREATE_TRIGGER_UPDATE = f"""
CREATE TRIGGER IF NOT EXISTS task_index_records_au
AFTER UPDATE ON records
WHEN OLD.kind IN ('task', 'task_request') OR NEW.kind IN ('task', 'task_request')
BEGIN
    DELETE FROM task_index WHERE record_id IN (OLD.id, NEW.id);
    INSERT OR REPLACE INTO task_index ({_COLUMN_LIST})
    SELECT
        NEW.id,
        NEW.organization_id,
        NEW.kind,
        json_extract(NEW.data, '$.status'),
        json_extract(NEW.data, '$.source_kind'),
        CASE WHEN json_extract(NEW.data, '$.synthetic') = 1 THEN 1 ELSE 0 END,
        CASE WHEN COALESCE(json_extract(NEW.data, '$.acceptance_run_id'), '') = ''
             THEN 0 ELSE 1 END,
        json_extract(NEW.data, '$.created_by.id'),
        json_extract(NEW.data, '$.assignee.id'),
        json_extract(NEW.data, '$.assignee.identity_evidence'),
        json_extract(NEW.data, '$.assignee.identity_organization_id'),
        json_extract(NEW.data, '$.assignee.department'),
        NEW.created_at,
        json_extract(NEW.data, '$.due_at'),
        json_extract(NEW.data, '$.completed_at'),
        json_extract(NEW.data, '$.cancelled_at'),
        json_extract(NEW.data, '$.archived_at'),
        json_extract(NEW.data, '$.updated_at')
    WHERE NEW.kind IN ('task', 'task_request');
END
"""

_CREATE_TRIGGER_DELETE = """
CREATE TRIGGER IF NOT EXISTS task_index_records_ad
AFTER DELETE ON records
BEGIN
    DELETE FROM task_index WHERE record_id = OLD.id;
END
"""

_CREATE_TRIGGERS = (_CREATE_TRIGGER_INSERT, _CREATE_TRIGGER_UPDATE, _CREATE_TRIGGER_DELETE)

# Archive marks are kept in a separate trigger set so the task_index triggers
# stay readable.  archived_for (an object) is authoritative once present; an
# absent/null archived_for falls back to the legacy shared archived_at for both
# creator and assignee.
_CREATE_MARKS_INSERT = """
CREATE TRIGGER IF NOT EXISTS task_archive_marks_records_ai
AFTER INSERT ON records
WHEN NEW.kind IN ('task', 'task_request')
BEGIN
    INSERT OR REPLACE INTO task_archive_marks (record_id, user_id, archived_at)
    SELECT NEW.id, je.key, json_extract(je.value, '$.at')
    FROM json_each(json_extract(NEW.data, '$.archived_for')) AS je
    WHERE json_type(NEW.data, '$.archived_for') = 'object'
      AND json_extract(je.value, '$.at') IS NOT NULL
    UNION
    SELECT NEW.id, party.value, json_extract(NEW.data, '$.archived_at')
    FROM json_each(json_array(json_extract(NEW.data, '$.created_by.id'),
                              json_extract(NEW.data, '$.assignee.id'))) AS party
    WHERE COALESCE(json_type(NEW.data, '$.archived_for'), 'null') <> 'object'
      AND json_extract(NEW.data, '$.archived_at') IS NOT NULL
      AND party.value IS NOT NULL;
END
"""

_CREATE_MARKS_UPDATE = """
CREATE TRIGGER IF NOT EXISTS task_archive_marks_records_au
AFTER UPDATE ON records
WHEN OLD.kind IN ('task', 'task_request') OR NEW.kind IN ('task', 'task_request')
BEGIN
    DELETE FROM task_archive_marks WHERE record_id IN (OLD.id, NEW.id);
    INSERT OR REPLACE INTO task_archive_marks (record_id, user_id, archived_at)
    SELECT NEW.id, je.key, json_extract(je.value, '$.at')
    FROM json_each(json_extract(NEW.data, '$.archived_for')) AS je
    WHERE NEW.kind IN ('task', 'task_request')
      AND json_type(NEW.data, '$.archived_for') = 'object'
      AND json_extract(je.value, '$.at') IS NOT NULL
    UNION
    SELECT NEW.id, party.value, json_extract(NEW.data, '$.archived_at')
    FROM json_each(json_array(json_extract(NEW.data, '$.created_by.id'),
                              json_extract(NEW.data, '$.assignee.id'))) AS party
    WHERE NEW.kind IN ('task', 'task_request')
      AND COALESCE(json_type(NEW.data, '$.archived_for'), 'null') <> 'object'
      AND json_extract(NEW.data, '$.archived_at') IS NOT NULL
      AND party.value IS NOT NULL;
END
"""

_CREATE_MARKS_DELETE = """
CREATE TRIGGER IF NOT EXISTS task_archive_marks_records_ad
AFTER DELETE ON records
BEGIN
    DELETE FROM task_archive_marks WHERE record_id = OLD.id;
END
"""

_MARKS_TRIGGER_NAMES = ('task_archive_marks_records_ai', 'task_archive_marks_records_au',
                        'task_archive_marks_records_ad')

_MARKS_TRIGGERS = (_CREATE_MARKS_INSERT, _CREATE_MARKS_UPDATE, _CREATE_MARKS_DELETE)

# Seed from existing records when upgrading (or when the marks table was never
# populated).  Idempotent: INSERT OR REPLACE, and only non-null marks survive.
_SEED_MARKS = """
INSERT OR REPLACE INTO task_archive_marks (record_id, user_id, archived_at)
SELECT r.id, je.key, json_extract(je.value, '$.at')
FROM records AS r, json_each(json_extract(r.data, '$.archived_for')) AS je
WHERE r.kind IN ('task', 'task_request')
  AND json_type(r.data, '$.archived_for') = 'object'
  AND json_extract(je.value, '$.at') IS NOT NULL
UNION
SELECT r.id, party.value, json_extract(r.data, '$.archived_at')
FROM records AS r, json_each(json_array(json_extract(r.data, '$.created_by.id'),
                                        json_extract(r.data, '$.assignee.id'))) AS party
WHERE r.kind IN ('task', 'task_request')
  AND COALESCE(json_type(r.data, '$.archived_for'), 'null') <> 'object'
  AND json_extract(r.data, '$.archived_at') IS NOT NULL
  AND party.value IS NOT NULL
"""

_non_sqlite_logged = False


def _dialect_name(target):
    """Identify SQLite connections or return the SQLAlchemy dialect name."""
    if isinstance(target, sqlite3.Connection):
        return 'sqlite'
    return getattr(getattr(target, 'dialect', None), 'name', None)


def _execute(conn, sql):
    """Execute driver SQL through either a native SQLite or SQLAlchemy connection."""
    if isinstance(conn, sqlite3.Connection):
        return conn.execute(sql)
    return conn.exec_driver_sql(sql)


def _row_value(conn, sql):
    """Return the first column of the first SQL result row, or None."""
    row = _execute(conn, sql).fetchone()
    return None if row is None else row[0]


def _install(conn):
    """Add index schema and versioned triggers without committing the caller transaction."""
    _execute(conn, _CREATE_TABLE)
    _execute(conn, _CREATE_META)
    previous_schema = _row_value(conn, "SELECT v FROM task_index_meta WHERE k = 'schema_version'")
    # Add missing columns before creating indexes: an older index table may not
    # have every indexed column yet.
    existing = {row[1] for row in _execute(conn, 'PRAGMA table_info(task_index)').fetchall()}
    for column, ddl in COLUMN_DDL.items():
        if column not in existing:
            _execute(conn, f'ALTER TABLE task_index ADD COLUMN {column} {ddl}')
    # Additive: the marks table and its covering index are created on every
    # install (IF NOT EXISTS), so old state directories upgrade in place.  A
    # newly created table is always backfilled, even if a previous schema
    # version was already recorded.
    marks_created = _row_value(conn, "SELECT 1 FROM sqlite_master WHERE type = 'table'"
                                    " AND name = 'task_archive_marks'") is None
    _execute(conn, _CREATE_MARKS)
    _execute(conn, _CREATE_MARKS_INDEX)
    for statement in _CREATE_INDEXES:
        _execute(conn, statement)
    _execute(conn, "INSERT OR REPLACE INTO task_index_meta (k, v) VALUES ('schema_version', '%d')"
             % SCHEMA_VERSION)
    version = _row_value(conn, "SELECT v FROM task_index_meta WHERE k = 'trigger_version'")
    if version != str(TRIGGER_VERSION):
        for name in TRIGGER_NAMES + _MARKS_TRIGGER_NAMES:
            _execute(conn, f'DROP TRIGGER IF EXISTS {name}')
    for statement in _CREATE_TRIGGERS + _MARKS_TRIGGERS:
        _execute(conn, statement)
    # Upgrading from schema 2 (or a never-seeded marks table) backfills the
    # marks once; routine installs do not re-scan records.
    if marks_created or previous_schema != str(SCHEMA_VERSION):
        _execute(conn, _SEED_MARKS)
    _execute(conn, "INSERT OR REPLACE INTO task_index_meta (k, v) VALUES ('trigger_version', '%d')"
             % TRIGGER_VERSION)


def ensure_task_index(target):
    """Install/upgrade task_index and its triggers; return False when not SQLite.

    Accepts a SQLAlchemy Engine/Connection or a sqlite3.Connection.  DDL is
    additive and idempotent.  Trigger replacement is keyed on the stored
    trigger_version in task_index_meta, so a newer version drops and recreates
    old triggers in the same transaction.  Non-SQLite targets are a logged
    no-op (once per process).
    """
    global _non_sqlite_logged
    name = _dialect_name(target)
    if name != 'sqlite':
        if not _non_sqlite_logged:
            logging.getLogger(__name__).info(
                'task_index skipped: %s is not SQLite', name or 'unknown database')
            _non_sqlite_logged = True
        return False
    if isinstance(target, sqlite3.Connection):
        if target.in_transaction:
            _install(target)
            return True
        target.execute('BEGIN IMMEDIATE')
        try:
            _install(target)
            target.commit()
        except BaseException:
            target.rollback()
            raise
        return True
    if hasattr(target, 'begin') and hasattr(target, 'dialect'):
        in_transaction = getattr(target, 'in_transaction', None)
        if callable(in_transaction) and in_transaction():
            # The caller owns this transaction; do not commit or roll it back.
            _install(target)
            return True
        with target.begin() as conn:
            _install(conn)
        return True
    _install(target)
    return True


def _nested(value, *path):
    """Read a nested dictionary path, returning None when an intermediate value is absent."""
    for key in path:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def expected_row(record_id, organization_id, kind, data, created_at):
    """The task_index row the triggers should maintain for one records row."""
    value = data
    if isinstance(value, (str, bytes, bytearray)):
        value = json.loads(value)
    if not isinstance(value, dict):
        value = {}
    acceptance = value.get('acceptance_run_id')
    return {
        'record_id': record_id,
        'organization_id': organization_id,
        'kind': kind,
        'status': value.get('status'),
        'source_kind': value.get('source_kind'),
        'synthetic': 1 if value.get('synthetic') == 1 else 0,
        'acceptance_run_id_present': 0 if acceptance is None or acceptance == '' else 1,
        'creator_id': _nested(value, 'created_by', 'id'),
        'assignee_id': _nested(value, 'assignee', 'id'),
        'assignee_identity_evidence': _nested(value, 'assignee', 'identity_evidence'),
        'assignee_identity_organization_id': _nested(value, 'assignee', 'identity_organization_id'),
        'assignee_department': _nested(value, 'assignee', 'department'),
        'created_at': created_at,
        'due_at': value.get('due_at'),
        'completed_at': value.get('completed_at'),
        'cancelled_at': value.get('cancelled_at'),
        'archived_at': value.get('archived_at'),
        'updated_at': value.get('updated_at'),
    }


def rebuild_marks(conn):
    """Repopulate task_archive_marks from records (rebuild/repair path)."""
    _execute(conn, 'DELETE FROM task_archive_marks')
    _execute(conn, _SEED_MARKS)


def expected_marks(record_id, data):
    """The task_archive_marks rows the triggers should maintain for a record."""
    value = data
    if isinstance(value, (str, bytes, bytearray)):
        value = json.loads(value)
    if not isinstance(value, dict):
        value = {}
    marks = value.get('archived_for')
    result = {}
    if isinstance(marks, dict):
        for user_id, mark in marks.items():
            at = mark.get('at') if isinstance(mark, dict) else None
            if user_id and at:
                result[str(user_id)] = at
    elif value.get('archived_at'):
        for user_id in (value.get('created_by') or {}).get('id'), (value.get('assignee') or {}).get('id'):
            if user_id:
                result[str(user_id)] = value.get('archived_at')
    return [{'record_id': record_id, 'user_id': user_id, 'archived_at': at}
            for user_id, at in sorted(result.items())]


def shadow_check(db, user):
    """Compare current Python task filtering with an equivalent index query.

    Leaders use leader_console.own_rows; employees use employee_api.owned via
    tasks().  Both are asked for their Python-only path (indexed=False): if the
    comparison read the index it would agree with itself even when the index has
    drifted.  Returns sorted ids and the set differences.  An employee with
    access_scope (delegate grant) is reported as not expressible because
    task_delegates() evaluates the live directory grant snapshot outside the
    record; that path must keep its Python post-filter.  The list endpoints use
    select_ids(); shadow_check only compares the two results.
    """
    from sqlalchemy import text
    from app import demo_mvp as m

    role = user.get('role')
    if role == 'leader':
        from app import leader_console
        python_ids = {row.id for row in leader_console.own_rows(db, user, TASK_KINDS,
                                                               indexed=False)}
        sql = """SELECT record_id FROM task_index
                 WHERE organization_id = :org AND kind IN ('task', 'task_request')
                   AND source_kind = :source AND creator_id = :creator"""
        params = {'org': m.ORG, 'source': m.SOURCE, 'creator': user['id']}
        conditions = ('organization_id, task kinds, source_kind, created_by.id '
                      '(same as leader_console.own_rows)')
    elif role == 'employee':
        if user.get('access_scope'):
            return {
                'role': 'employee',
                'expressible': False,
                'reason': 'delegate_grants',
                'detail': ('employee_api.owned evaluates task_delegates() against live '
                           'directory grants that are not stored on the record'),
            }
        from app import employee_api
        python_ids = {row.id for row in employee_api.tasks(db, user, indexed=False)}
        sql = """SELECT record_id FROM task_index
                 WHERE organization_id = :org AND kind = 'task' AND source_kind = :source
                   AND acceptance_run_id_present = 0 AND assignee_id = :assignee
                   AND assignee_identity_evidence = 'dingtalk_readonly'
                   AND assignee_identity_organization_id = :identity_org"""
        params = {'org': m.ORG, 'source': m.SOURCE, 'assignee': user['id'],
                  'identity_org': user['identity_organization_id']}
        conditions = ('organization_id, kind=task, source_kind, no acceptance_run_id, '
                      'assignee.id, identity_evidence=dingtalk_readonly, '
                      'identity_organization_id (same as employee_api.owned)')
    else:
        raise ValueError('shadow_check requires a leader or employee user')
    index_ids = set(db.execute(text(sql), params).scalars())
    return {
        'role': role,
        'expressible': True,
        'conditions': conditions,
        'python_ids': sorted(python_ids),
        'index_ids': sorted(index_ids),
        'python_count': len(python_ids),
        'index_count': len(index_ids),
        'missing_from_index': sorted(python_ids - index_ids),
        'extra_in_index': sorted(index_ids - python_ids),
        'identical': python_ids == index_ids,
    }

# --- list selection ---------------------------------------------------------
# One plain SQL statement selects candidate record ids, then load_records()
# loads exactly those rows.  Only equality/IN conditions on indexed columns are
# used here: no json_extract, no joins, no OFFSET.  Callers keep their Python
# permission checks on the loaded rows, so a narrower index query can never
# widen what a caller sees.

SELECT_CHUNK = 500
LIST_ORDER = (('created_at', 'desc'), ('id', 'asc'))

_HEALTH_KEY = 'task_index_health'
_unbuilt_warned = False


def _warn_unbuilt(organization_id):
    """Log the missing backfill warning at most once per process."""
    global _unbuilt_warned
    if _unbuilt_warned:
        return
    _unbuilt_warned = True
    logging.getLogger(__name__).warning(
        'task_index has no rows for organization %r while task records exist; '
        'keeping the Python list path. Run "python tools/task_index.py rebuild '
        '--apply" once to backfill it.', organization_id)


def _usable(db, organization_id):
    """Check that SQLite has a usable organization index rather than an unseeded table."""
    from sqlalchemy import text

    bind = db.get_bind()
    if getattr(getattr(bind, 'dialect', None), 'name', None) != 'sqlite':
        return False
    table = db.execute(text(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'task_index'")).first()
    if table is None:
        return False
    indexed = db.execute(text(
        'SELECT 1 FROM task_index WHERE organization_id = :organization_id LIMIT 1'),
        {'organization_id': organization_id}).first()
    if indexed is not None:
        return True
    # Triggers only maintain rows written after installation, so an installed but
    # never rebuilt index is empty while the records table still has tasks.
    stored = db.execute(text(
        'SELECT 1 FROM records WHERE organization_id = :organization_id '
        "AND kind IN ('task', 'task_request') LIMIT 1"),
        {'organization_id': organization_id}).first()
    if stored is None:
        return True
    _warn_unbuilt(organization_id)
    return False


def available(db, organization_id):
    """True when this session may select list candidates from task_index.

    Probed once per Session and cached there.  False means the caller keeps its
    previous Python filtering path: the database is not SQLite, the table is
    missing (an older state directory), or the table is empty for this
    organization although task-like records exist (installed but never rebuilt).
    Never raises for those cases.
    """
    info = db.info
    key = (_HEALTH_KEY, organization_id)
    if key not in info:
        info[key] = _usable(db, organization_id)
    return info[key]


def _where(*, organization_id, kinds, source_kind=None, creator_id=None,
           assignee_id=None, exclude_acceptance=False,
           assignee_identity_evidence=None,
           assignee_identity_organization_id=None, archived=None,
           archive_user_id=None, archive_org=False):
    """Equality clauses shared by select_ids() and select_page().

    archive_user_id evaluates that user's per-person mark from
    task_archive_marks.  Without it, archived keeps the legacy shared
    archived_at semantics used by callers that have not migrated yet.
    """
    if not kinds or not set(kinds) <= set(TASK_KINDS):
        raise ValueError(f'task_index: unsupported kinds {kinds!r}')
    if archived not in (None, True, False):
        raise ValueError('task_index: archived must be True, False or None')
    clauses = ['organization_id = :organization_id',
               'kind IN (%s)' % ', '.join("'%s'" % kind for kind in sorted(set(kinds)))]
    params = {'organization_id': organization_id}
    for column, value in (('source_kind', source_kind), ('creator_id', creator_id),
                          ('assignee_id', assignee_id),
                          ('assignee_identity_evidence', assignee_identity_evidence),
                          ('assignee_identity_organization_id',
                           assignee_identity_organization_id)):
        if value is None:
            continue
        clauses.append(f'{column} = :{column}')
        params[column] = value
    if exclude_acceptance:
        clauses.append('acceptance_run_id_present = 0')
    if archive_org and archived is not None:
        any_mark = ('EXISTS (SELECT 1 FROM task_archive_marks AS am '
                    'WHERE am.record_id = task_index.record_id '
                    'AND am.archived_at IS NOT NULL)')
        if archived:
            clauses.append(f'({any_mark} OR archived_at IS NOT NULL)')
        else:
            clauses.append(f'(NOT {any_mark} AND archived_at IS NULL)')
    elif archive_user_id is not None and archived is not None:
        mark = ('EXISTS (SELECT 1 FROM task_archive_marks AS am '
                'WHERE am.record_id = task_index.record_id '
                'AND am.user_id = :archive_user_id AND am.archived_at IS NOT NULL)')
        clauses.append(mark if archived else f'NOT {mark}')
        params['archive_user_id'] = archive_user_id
    elif archived is True:
        clauses.append('archived_at IS NOT NULL')
    elif archived is False:
        clauses.append('archived_at IS NULL')
    return clauses, params


def select_ids(db, *, organization_id, kinds=TASK_KINDS, source_kind=None,
               creator_id=None, assignee_id=None, exclude_acceptance=False,
               assignee_identity_evidence=None,
               assignee_identity_organization_id=None, archived=None,
               archive_user_id=None, archive_org=False):
    """Candidate record ids for a list endpoint; unordered, plain SQL only.

    archived=False/True filter the acting user's mark when archive_user_id is
    given, any mark/legacy archived_at when archive_org is true, and otherwise
    fall back to the legacy shared archived_at column.  archived=None applies no
    archive filter (the pre-item-7 default).
    """
    from sqlalchemy import text

    clauses, params = _where(
        organization_id=organization_id, kinds=kinds, source_kind=source_kind,
        creator_id=creator_id, assignee_id=assignee_id,
        exclude_acceptance=exclude_acceptance,
        assignee_identity_evidence=assignee_identity_evidence,
        assignee_identity_organization_id=assignee_identity_organization_id,
        archived=archived, archive_user_id=archive_user_id, archive_org=archive_org)
    sql = 'SELECT record_id FROM task_index WHERE ' + ' AND '.join(clauses)
    return list(db.execute(text(sql), params).scalars())


def select_page(db, *, organization_id, kinds=TASK_KINDS, source_kind=None,
                creator_id=None, assignee_id=None, exclude_acceptance=False,
                assignee_identity_evidence=None,
                assignee_identity_organization_id=None, archived=None,
                archive_user_id=None, archive_org=False,
                created_from=None, created_to=None, after=None, limit=200):
    """One keyset page of (created_at, record_id), newest first, id ascending.

    after is the last (created_at, record_id) pair already returned.  The
    record_id tie-break keeps identical created_at values pageable without
    OFFSET.  created_from/created_to are compared as stored ISO strings, so
    callers must normalise them to the application's UTC timestamp format.
    """
    from sqlalchemy import text

    if limit < 1:
        raise ValueError('task_index: limit must be positive')
    clauses, params = _where(
        organization_id=organization_id, kinds=kinds, source_kind=source_kind,
        creator_id=creator_id, assignee_id=assignee_id,
        exclude_acceptance=exclude_acceptance,
        assignee_identity_evidence=assignee_identity_evidence,
        assignee_identity_organization_id=assignee_identity_organization_id,
        archived=archived, archive_user_id=archive_user_id, archive_org=archive_org)
    if created_from is not None:
        clauses.append('created_at >= :created_from')
        params['created_from'] = created_from
    if created_to is not None:
        clauses.append('created_at <= :created_to')
        params['created_to'] = created_to
    if after is not None:
        clauses.append('(created_at < :after_created OR (created_at = :after_created AND record_id > :after_id))')
        params['after_created'], params['after_id'] = after
    params['limit'] = limit
    sql = ('SELECT record_id, created_at FROM task_index WHERE ' + ' AND '.join(clauses)
           + ' ORDER BY created_at DESC, record_id ASC LIMIT :limit')
    return [(row[1], row[0]) for row in db.execute(text(sql), params).all()]


def load_records(db, ids, order=LIST_ORDER):
    """Load exactly the given record ids in `order`, one query per 500 ids.

    The order matches the previous ORM queries so responses stay identical; the
    stable sorts run only when more than one chunk was loaded.
    """
    from sqlalchemy import select
    from app.models import Record

    ids = list(ids)
    if not ids:
        return []
    clauses = [getattr(Record, name).desc() if direction == 'desc'
               else getattr(Record, name).asc() for name, direction in order]
    rows = []
    for start in range(0, len(ids), SELECT_CHUNK):
        rows.extend(db.scalars(select(Record).where(
            Record.id.in_(ids[start:start + SELECT_CHUNK])).order_by(*clauses)))
    if len(ids) > SELECT_CHUNK:
        for name, direction in reversed(order):
            rows.sort(key=lambda row: getattr(row, name), reverse=direction == 'desc')
    return rows

