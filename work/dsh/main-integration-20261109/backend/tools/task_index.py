#!/usr/bin/env python3
"""Check or rebuild task_index against task/task_request records using app.task_index.
Check defaults to read-only JSON counts: scanned/index rows, missing, extra and column mismatches.
Exit 1 on drift and 2 for a missing index or unusable database.
Rebuild --apply installs missing index/triggers and repopulates in 500-row BEGIN IMMEDIATE batches.
Equal rows are not rewritten; without --apply report planned writes and removals only."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = BACKEND_DIR / 'src'
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from app.task_index import (  # noqa: E402
    COLUMNS,
    DEFAULT_BATCH_SIZE,
    TASK_KINDS,
    ensure_task_index,
    expected_marks,
    expected_row,
    rebuild_marks,
)

_COLUMN_LIST = ', '.join(COLUMNS)
_COMPARE_COLUMNS = tuple(column for column in COLUMNS if column != 'record_id')
_PLACEHOLDERS = ', '.join('?' for _ in COLUMNS)

_SELECT_RECORDS = (
    'SELECT id, organization_id, kind, data, created_at FROM records'
    " WHERE kind IN ('task', 'task_request') AND id > ? ORDER BY id LIMIT ?"
)
_SELECT_EXISTING = (
    f'SELECT {_COLUMN_LIST} FROM task_index WHERE record_id IN ({{}})'
)
_UPSERT = (
    f'INSERT OR REPLACE INTO task_index ({_COLUMN_LIST}) VALUES ({_PLACEHOLDERS})'
)
_DELETE_ORPHANS = (
    'DELETE FROM task_index WHERE NOT EXISTS ('
    ' SELECT 1 FROM records WHERE records.id = task_index.record_id'
    " AND records.kind IN ('task', 'task_request'))"
)


class RecordDataError(Exception):
    """A task record's data column is not a JSON object."""


def parse_data(data):
    """Decode a task data object or raise a dedicated record-data error."""
    try:
        value = json.loads(data)
    except (TypeError, ValueError) as exc:
        raise RecordDataError('task record data is not valid JSON') from exc
    if not isinstance(value, dict):
        raise RecordDataError('task record data is not a JSON object')
    return value


def index_installed(conn):
    """Return whether the database contains the task_index table."""
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'task_index'"
    ).fetchone() is not None


def iter_records(conn, batch_size):
    """Yield task record batches in primary-key order."""
    after = ''
    while True:
        rows = conn.execute(_SELECT_RECORDS, (after, batch_size)).fetchall()
        if not rows:
            return
        yield rows
        after = rows[-1][0]


def load_index(conn):
    """Return indexed task rows keyed by record ID."""
    rows = conn.execute(f'SELECT {_COLUMN_LIST} FROM task_index').fetchall()
    return {row[0]: dict(zip(COLUMNS, row)) for row in rows}


def marks_installed(conn):
    """Return whether the database contains per-user archive marks."""
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'task_archive_marks'"
    ).fetchone() is not None


def load_marks(conn):
    """Return archive timestamps keyed by record and user, or None if the table is absent."""
    if not marks_installed(conn):
        return None
    rows = conn.execute(
        'SELECT record_id, user_id, archived_at FROM task_archive_marks').fetchall()
    return {(row[0], row[1]): row[2] for row in rows}


def inspect_marks_drift(conn, batch_size):
    """Compare task_archive_marks with records.data (counts only)."""
    marks = load_marks(conn)
    if marks is None:
        return {'marks_installed': False, 'marks_missing': 0, 'marks_extra': 0,
                'marks_mismatched': 0, 'mark_drift': 0}
    expected = {}
    for rows in iter_records(conn, batch_size):
        for record_id, _org, _kind, data, _created_at in rows:
            for mark in expected_marks(record_id, parse_data(data)):
                expected[(mark['record_id'], mark['user_id'])] = mark['archived_at']
    missing = len(set(expected) - set(marks))
    extra = len(set(marks) - set(expected))
    mismatched = sum(1 for key in set(expected) & set(marks)
                     if expected[key] != marks[key])
    return {'marks_installed': True, 'marks_missing': missing, 'marks_extra': extra,
            'marks_mismatched': mismatched, 'mark_drift': missing + extra + mismatched}


def inspect_drift(conn, batch_size):
    """Compare every task record with task_index; counts only, no ids/names."""
    index = load_index(conn)
    seen = set()
    records = 0
    missing = 0
    mismatched_rows = 0
    by_column = {column: 0 for column in _COMPARE_COLUMNS}
    for rows in iter_records(conn, batch_size):
        for record_id, org, kind, data, created_at in rows:
            records += 1
            value = parse_data(data)
            seen.add(record_id)
            actual = index.get(record_id)
            if actual is None:
                missing += 1
                continue
            expected = expected_row(record_id, org, kind, value, created_at)
            mismatched = False
            for column in _COMPARE_COLUMNS:
                if actual[column] != expected[column]:
                    by_column[column] += 1
                    mismatched = True
            if mismatched:
                mismatched_rows += 1
    extra = len(set(index) - seen)
    marks = inspect_marks_drift(conn, batch_size)
    drift = missing + extra + mismatched_rows + marks['mark_drift']
    return {
        'records': records,
        'index_rows': len(index),
        'missing': missing,
        'extra': extra,
        'mismatched': mismatched_rows,
        'mismatched_columns': {k: v for k, v in by_column.items() if v},
        **marks,
        'drift': drift,
        'ok': drift == 0,
    }


def check(conn, batch_size):
    """Return drift counts and the appropriate success, drift or missing-schema exit status."""
    if not index_installed(conn):
        return {'installed': False, 'ok': False, 'error': 'task_index is not installed'}, 2
    report = {'installed': True, **inspect_drift(conn, batch_size)}
    if not report['marks_installed']:
        report.update(ok=False, error='task_archive_marks is not installed')
        return report, 2
    return report, 0 if report['ok'] else 1


def count_records(conn):
    """Count task and task-request source records."""
    return conn.execute(
        "SELECT COUNT(*) FROM records WHERE kind IN ('task', 'task_request')"
    ).fetchone()[0]


def rebuild_dry_run(conn, batch_size):
    """Report planned index and archive-mark changes without writing."""
    if not index_installed(conn):
        records = count_records(conn)
        return {'installed': False, 'records': records,
                'planned_writes': records, 'planned_deletes': 0}
    report = inspect_drift(conn, batch_size)
    return {
        'installed': True,
        'records': report['records'],
        'planned_writes': report['missing'] + report['mismatched'],
        'planned_deletes': report['extra'],
        'planned_marks': report['mark_drift'],
    }


def apply_batches(conn, batch_size):
    """Repopulate index rows in id order, one short transaction per batch."""
    written = 0
    batches = 0
    after = ''
    while True:
        conn.execute('BEGIN IMMEDIATE')
        try:
            rows = conn.execute(_SELECT_RECORDS, (after, batch_size)).fetchall()
            if not rows:
                conn.commit()
                break
            ids = [row[0] for row in rows]
            existing_rows = conn.execute(
                _SELECT_EXISTING.format(', '.join('?' for _ in ids)), ids
            ).fetchall()
            # Compare full stored tuples so repeated rebuilds leave already-correct rows untouched.
            existing = {row[0]: row for row in existing_rows}
            updates = []
            for record_id, org, kind, data, created_at in rows:
                value = parse_data(data)
                expected = expected_row(record_id, org, kind, value, created_at)
                values = tuple(expected[column] for column in COLUMNS)
                if existing.get(record_id) != values:
                    updates.append(values)
            if updates:
                conn.executemany(_UPSERT, updates)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        written += len(updates)
        batches += 1
        after = rows[-1][0]
    # Remove orphaned index rows in a separate short write transaction after the batched upserts.
    conn.execute('BEGIN IMMEDIATE')
    try:
        removed = conn.execute(_DELETE_ORPHANS).rowcount
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return {'batches': batches, 'written': written, 'removed': removed}


def rebuild(conn, batch_size, apply):
    """Preview rebuilding or apply bounded index repairs and archive-mark synchronization."""
    if not apply:
        return {'mode': 'rebuild-dry-run', **rebuild_dry_run(conn, batch_size)}, 0
    ensure_task_index(conn)
    marks = inspect_marks_drift(conn, batch_size)
    marks_written = 0
    if marks['mark_drift']:
        conn.execute('BEGIN IMMEDIATE')
        try:
            rebuild_marks(conn)
            marks_written = conn.execute(
                'SELECT COUNT(*) FROM task_archive_marks').fetchone()[0]
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    report = apply_batches(conn, batch_size)
    return {'mode': 'rebuild-apply', 'installed': True, **report,
            'marks_written': marks_written}, 0


def main(argv=None):
    """Open the explicit database in the selected access mode and report check or rebuild results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', nargs='?', default='check',
                        choices=('check', 'rebuild'),
                        help='check (default) or rebuild')
    parser.add_argument('--database', required=True,
                        help='explicit SQLite database path (no default)')
    parser.add_argument('--apply', action='store_true',
                        help='rebuild: write the index (default: dry run)')
    parser.add_argument('--batch-size', type=int, default=DEFAULT_BATCH_SIZE,
                        help='rows per read/write batch (default: %(default)s)')
    args = parser.parse_args(argv)
    if args.batch_size < 1:
        parser.error('--batch-size must be positive')
    if args.command == 'check' and args.apply:
        parser.error('--apply is only valid with rebuild')
    path = Path(args.database)
    if not path.is_file():
        parser.error('database not found: ' + args.database)
    if args.apply:
        conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    else:
        conn = sqlite3.connect(
            path.resolve().as_uri() + '?mode=ro', uri=True,
            timeout=30, isolation_level=None)
    try:
        if args.command == 'check':
            report, code = check(conn, args.batch_size)
        else:
            report, code = rebuild(conn, args.batch_size, args.apply)
    except RecordDataError:
        report = {'error': 'invalid_task_record_data', 'ok': False}
        code = 2
    finally:
        conn.close()
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
