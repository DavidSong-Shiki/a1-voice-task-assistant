#!/usr/bin/env python3
"""Backfill completed_at on completed execution tasks and completed requests offline.
Dry runs print JSON counts and write nothing; --apply requires an explicit database path.
There is no default database. Use only the last accepted task review or reply.submitted_at.
Never infer completion from created_at; preserve concurrent edits with version checks."""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path

ORG = 'demo-mvp-org'
SOURCE = 'demo_mvp'
DEFAULT_BATCH_SIZE = 200


def parse_timestamp(value):
    """Return a tz-aware datetime, or None when value is not one."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def completion_source(kind, value):
    """The raw timestamp string the record completed at, or None."""
    if kind == 'task':
        accepted = [item for item in value.get('reviews') or []
                    if isinstance(item, dict) and item.get('decision') == 'accept']
        return accepted[-1].get('updated_at') if accepted else None
    reply = value.get('reply')
    return reply.get('submitted_at') if isinstance(reply, dict) else None


def iter_batches(conn, batch_size):
    """Yield (id, version, kind, data) scan batches in primary-key order."""
    after = ''
    while True:
        rows = conn.execute(
            "SELECT id, version, kind, data FROM records"
            " WHERE organization_id = ? AND kind IN ('task', 'task_request')"
            ' AND id > ? ORDER BY id LIMIT ?',
            (ORG, after, batch_size),
        ).fetchall()
        if not rows:
            return
        yield rows
        after = rows[-1][0]


def apply_rows(conn, updates):
    """Write one batch in a short transaction; count rows a concurrent edit won."""
    changed = 0
    skipped = 0
    # Reserve the writer slot, then keep each update conditional on the version observed during scanning.
    conn.execute('BEGIN IMMEDIATE')
    try:
        for row_id, version, kind, value in updates:
            cursor = conn.execute(
                'UPDATE records SET data = ?, version = version + 1'
                ' WHERE id = ? AND organization_id = ? AND kind = ? AND version = ?',
                (json.dumps(value, ensure_ascii=False), row_id, ORG, kind, version),
            )
            if cursor.rowcount == 1:
                changed += 1
            else:
                skipped += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return changed, skipped


def main(argv=None):
    """Scan eligible completed records and optionally write source-backed timestamps in versioned batches."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True,
                        help='explicit SQLite database path (no default)')
    parser.add_argument('--apply', action='store_true',
                        help='write missing timestamps (default: dry run)')
    parser.add_argument('--batch-size', type=int, default=DEFAULT_BATCH_SIZE,
                        help='rows per write transaction (default: %(default)s)')
    args = parser.parse_args(argv)
    if args.batch_size < 1:
        parser.error('--batch-size must be positive')
    path = Path(args.database)
    if not path.is_file():
        parser.error('database not found: ' + args.database)
    if args.apply:
        conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    else:
        conn = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True,
                               timeout=30, isolation_level=None)
    counts = {'completed': 0, 'already': 0, 'missing': 0,
              'fillable': 0, 'unknown': 0, 'changed': 0, 'skipped': 0}
    try:
        for rows in iter_batches(conn, args.batch_size):
            updates = []
            for row_id, version, kind, data in rows:
                try:
                    value = json.loads(data)
                except (TypeError, ValueError):
                    continue
                if not isinstance(value, dict):
                    continue
                # Restrict repair to application task records and exclude acceptance-run fixtures.
                if value.get('source_kind') != SOURCE or value.get('acceptance_run_id'):
                    continue
                if value.get('status') != 'completed':
                    continue
                counts['completed'] += 1
                if parse_timestamp(value.get('completed_at')) is not None:
                    counts['already'] += 1
                    continue
                counts['missing'] += 1
                timestamp = completion_source(kind, value)
                if parse_timestamp(timestamp) is None:
                    counts['unknown'] += 1
                    continue
                counts['fillable'] += 1
                if args.apply:
                    updated = dict(value)
                    updated['completed_at'] = timestamp
                    updates.append((row_id, version, kind, updated))
            if updates:
                changed, skipped = apply_rows(conn, updates)
                counts['changed'] += changed
                counts['skipped'] += skipped
    finally:
        conn.close()
    report = {'mode': 'apply' if args.apply else 'dry-run', **counts}
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
