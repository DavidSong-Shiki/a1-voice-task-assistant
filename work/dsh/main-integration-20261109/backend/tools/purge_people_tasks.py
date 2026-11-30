#!/usr/bin/env python3
"""Purge people-linked tasks offline using only the standard library.
Default to read-only planning; stop all writers before apply and avoid application startup imports.
Hash exact pre-commit plan bytes for the audit and embed them as audit_plan in the final plan.
Reject shared links and preserve unrelated records before removing media after commit."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from urllib.parse import quote
from uuid import uuid4


def encode(value):
    """Encode deterministic, indented JSON bytes with a terminating newline."""
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()


def digest(path):
    """Return the SHA-256 of the database file for plan evidence."""
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def intersects(value, identifiers):
    """Match schema ID fields exactly, never titles, content or substrings."""
    if isinstance(value, list):
        return any(intersects(item, identifiers) for item in value)
    if not isinstance(value, dict):
        return False
    fields = {'id', 'resource_id', 'task_id', 'request_id', 'input_id',
              'recording_id', 'asr_job_id', 'job_id', 'event_id', 'attachment_id', 'receipt_id'}
    for key, item in value.items():
        if key in fields and isinstance(item, str) and item in identifiers:
            return True
        if key in ('resource_ids', 'attachment_ids') and isinstance(item, list):
            if any(isinstance(i, str) and i in identifiers for i in item):
                return True
        if isinstance(item, (dict, list)) and intersects(item, identifiers):
            return True
    return False


def snapshot(db):
    """Read record objects and related tables in deterministic order from the current transaction."""
    rows = {}
    for row in db.execute('SELECT * FROM records ORDER BY id'):
        item = dict(row)
        item['value'] = json.loads(item['data'])
        if not isinstance(item['value'], dict):
            raise ValueError('NON_OBJECT_RECORD_DATA')
        rows[item['id']] = item
    tables = {name: [dict(r) for r in db.execute(f'SELECT * FROM {name} ORDER BY 1, 2')]
              for name in ('task_index', 'task_archive_marks', 'executions')}
    return rows, tables


def residual(rows, tables, deleted):
    # Deliberately broad post-check: text containment, including JSON keys/URLs.
    # This is never used to select records for deletion.
    """Report surviving textual references to deleted IDs without selecting additional deletions."""
    result = []
    for row in rows.values():
        if row['kind'] != 'audit' and row['id'] not in deleted:
            hits = sorted(i for i in deleted if i in row['data'])
            if hits:
                result.append({'table': 'records', 'id': row['id'], 'kind': row['kind'], 'deleted_ids': hits})
    for table, records in tables.items():
        for row in records:
            raw = json.dumps(row, sort_keys=True)
            hits = sorted(i for i in deleted if i in raw)
            if hits:
                result.append({'table': table, 'id': row.get('id', row.get('record_id')), 'deleted_ids': hits})
    return result


def make_plan(rows, tables, people, state):
    """Build the exact deletion closure, media list and blockers without changing state."""
    blockers = []
    def recording_link(identifier, value):
        """Resolve the recording link and flag disagreement between explicit and legacy references."""
        recording_id = value.get('recording_id')
        source_ref = value.get('source_ref') or ''
        fallback = source_ref.removeprefix('local-recording:') if source_ref.startswith('local-recording:') else None
        if recording_id and fallback is not None and recording_id != fallback:
            blockers.append('RECORDING_LINK_CONFLICT:' + identifier)
        return recording_id or fallback

    tasks = {i for i, r in rows.items() if r['kind'] in ('task', 'task_request')
             and any((r['value'].get(k) or {}).get('id') in people for k in ('created_by', 'assignee'))}
    if not tasks:
        blockers.append('NO_MATCHING_TASKS')
    organizations = {rows[i]['organization_id'] for i in tasks}
    if len(organizations) != 1:
        blockers.append('TASK_ORGANIZATION_NOT_SINGLE')
    inputs = {rows[i]['value'].get('input_id') for i in tasks} - {None, ''}
    if any(i not in rows or rows[i]['kind'] != 'input' for i in inputs):
        blockers.append('INPUT_LINK_INVALID')
    inputs &= {i for i, r in rows.items() if r['kind'] == 'input'}
    recordings = {recording_link(i, rows[i]['value']) for i in inputs} - {None, ''}
    if any(i not in rows or rows[i]['kind'] != 'leader_recording' for i in recordings):
        blockers.append('RECORDING_LINK_INVALID')
    recordings &= {i for i, r in rows.items() if r['kind'] == 'leader_recording'}
    for i, row in rows.items():
        v = row['value']
        if row['kind'] in ('task', 'task_request') and i not in tasks and v.get('input_id') in inputs:
            blockers.append('MIXED_INPUT:' + i)
        if row['kind'] == 'input' and i not in inputs and recording_link(i, v) in recordings:
            blockers.append('SHARED_RECORDING:' + i)
    jobs = {i for i, r in rows.items() if r['kind'] == 'asr_job'
            and (r['value'].get('recording_id') in recordings or r['value'].get('input_id') in inputs)}
    deleted = tasks | inputs | recordings | jobs
    related = tasks | inputs | recordings | jobs
    for i, row in rows.items():
        v, kind = row['value'], row['kind']
        linked = False
        if kind in ('mvp_receipt', 'mvp_notice', 'task_attachment'):
            linked = v.get('task_id') in tasks or v.get('request_id') in tasks
        elif kind in ('leader_attention_state', 'leader_attention_event'):
            linked = v.get('resource_id') in tasks | recordings
        elif kind == 'assignment':
            linked = v.get('resource_id') in tasks or intersects(v.get('resources'), tasks)
        elif kind == 'text_command':
            linked = v.get('input_id') in inputs or intersects(v.get('resources'), tasks) or intersects(v.get('results'), tasks)
        elif kind in ('mvp_source', 'mvp_minutes_import', 'mvp_policy_event'):
            linked = v.get('input_id') in inputs
        elif kind == 'report_reservation':
            linked = v.get('completed_task_id') in tasks
        elif kind == 'admin_recording_observation':
            linked = v.get('recording_id') in recordings
        if linked:
            deleted.add(i)
    # Legacy notices link through receipt_id, newer outbox/inbox through event_id.
    # Idempotent snapshots can in turn reference those subordinate record IDs.
    while True:
        more = {i for i, r in rows.items() if
                (r['kind'] == 'mvp_idempotency' and intersects(r['value'].get('response'), deleted | related))
                or (r['kind'] == 'mvp_notice' and
                    (r['value'].get('receipt_id') in deleted or r['value'].get('event_id') in deleted))} - deleted
        if not more:
            break
        deleted |= more
    if any(rows[i]['organization_id'] not in organizations for i in deleted):
        blockers.append('CROSS_ORGANIZATION_LINK')
    for i in deleted:
        if rows[i]['kind'] == 'mvp_notice' and rows[i]['value'].get('state') == 'sending':
            blockers.append('NOTICE_SENDING:' + i)
    groups = defaultdict(list)
    for i in sorted(deleted):
        groups[rows[i]['kind']].append(i)
    table_ids = {name: sorted({r['record_id'] for r in tables[name] if r['record_id'] in tasks})
                 for name in ('task_index', 'task_archive_marks')}
    table_ids['executions'] = sorted(r['id'] for r in tables['executions'] if r['input_id'] in inputs)
    table_counts = {name: sum(r['record_id'] in tasks for r in tables[name])
                    for name in ('task_index', 'task_archive_marks')}
    table_counts['executions'] = len(table_ids['executions'])
    surviving_tables = {name: [r for r in records if
                               (r['id'] not in table_ids[name] if name == 'executions' else r['record_id'] not in tasks)]
                        for name, records in tables.items()}
    remaining = residual(rows, surviving_tables, deleted | set(table_ids['executions']))
    if remaining:
        blockers.append('SURVIVING_REFERENCES')
    media = state / 'media'
    files = set()
    for i in deleted:
        r, v = rows[i], rows[i]['value']
        name = None
        if r['kind'] == 'task_attachment':
            name = v.get('storage_name')
        elif r['kind'] == 'leader_recording' and v.get('sha256'):
            name = i + '-' + v['sha256'] + '.audio'
        if name is None:
            continue
        if not isinstance(name, str) or not name or Path(name).name != name or name in ('.', '..') or '/' in name or '\\' in name:
            blockers.append('UNSAFE_MEDIA_NAME:' + i)
            continue
        path = media / name
        if media.is_symlink() or path.is_symlink() or path.resolve().parent != media.resolve():
            blockers.append('UNSAFE_MEDIA_PATH:' + i)
            continue
        if any(j not in deleted and r2['kind'] == 'task_attachment' and r2['value'].get('storage_name') == name
               for j, r2 in rows.items()):
            blockers.append('SHARED_MEDIA:' + i)
        files.add(str(path))
    return {'person_ids': sorted(people), 'record_ids': dict(groups),
            'delete_counts': {k: len(v) for k, v in groups.items()}, 'table_ids': table_ids,
            'table_delete_counts': table_counts, 'files': [{'path': p, 'status': 'planned'} for p in sorted(files)],
            'blockers': sorted(set(blockers)), 'preflight_references': remaining,
            'organization_id': next(iter(organizations)) if len(organizations) == 1 else None}


def main(argv=None):
    """Plan or apply an explicitly counted offline purge and report commit and media cleanup outcomes."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--database', required=True)
    parser.add_argument('--state-dir', required=True)
    parser.add_argument('--person-id', action='append', required=True)
    parser.add_argument('--expect-tasks', type=int)
    parser.add_argument('--expect-requests', type=int)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    database, state, out = (Path(p).expanduser().absolute() for p in (args.database, args.state_dir, args.out))
    plan = {'apply': {'requested': args.apply, 'committed': False}, 'post_check': None, 'blockers': []}
    db = None
    output = None
    code = 2
    try:
        if out.exists() or out.is_symlink():
            raise ValueError('OUT_EXISTS')
        if not database.is_file() or not state.is_dir() or database.is_symlink() or state.is_symlink():
            raise ValueError('DATABASE_OR_STATE_INVALID')
        # The explicit database must belong to the supplied state tree.
        if not database.resolve().is_relative_to(state.resolve()):
            raise ValueError('DATABASE_OUTSIDE_STATE')
        if not all(p.strip() for p in args.person_id):
            raise ValueError('PERSON_ID_EMPTY')
        db_paths = {Path(str(database.resolve()) + suffix) for suffix in ('', '-wal', '-shm', '-journal')}
        if out.resolve() in db_paths or out.resolve().is_relative_to((state / 'media').resolve()):
            raise ValueError('OUT_TARGET_UNSAFE')
        before_hash = digest(database)
        db = sqlite3.connect('file:' + quote(str(database.resolve())) + '?mode=ro', uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute('BEGIN')
        rows, tables = snapshot(db)
        plan.update(make_plan(rows, tables, set(args.person_id), state))
        db.close()
        db = None
        plan['db_sha256_before'] = before_hash
        plan['db_sha256_after'] = digest(database)
        if args.apply:
            if args.expect_tasks is None or args.expect_requests is None:
                plan['blockers'].append('EXPECT_COUNTS_REQUIRED')
            elif (args.expect_tasks, args.expect_requests) != (plan['delete_counts'].get('task', 0), plan['delete_counts'].get('task_request', 0)):
                plan['blockers'].append('EXPECT_COUNTS_MISMATCH')
        # Exclusive creation protects both normal files and racing/symlink outputs.
        output = out.open('xb')
        code = 2 if 'NO_MATCHING_TASKS' in plan['blockers'] else 0
        if args.apply and plan['blockers']:
            code = 2
        elif args.apply:
            db = sqlite3.connect('file:' + quote(str(database.resolve())) + '?mode=rw', uri=True, timeout=5)
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA busy_timeout=5000')
            db.execute('BEGIN IMMEDIATE')
            fresh_rows, fresh_tables = snapshot(db)
            if (fresh_rows, fresh_tables) != (rows, tables):
                raise ValueError('DATABASE_CHANGED_SINCE_PLAN')
            fresh_plan = make_plan(fresh_rows, fresh_tables, set(args.person_id), state)
            if fresh_plan != {k: plan[k] for k in fresh_plan}:
                raise ValueError('PLAN_CHANGED')
            # Persist the precise bytes being authorized, before modifying SQLite.
            audit_bytes = encode(plan)
            output.write(audit_bytes)
            output.flush()
            os.fsync(output.fileno())
            audit_hash = hashlib.sha256(audit_bytes).hexdigest()
            deleted = {i for ids in plan['record_ids'].values() for i in ids}
            before_counts = Counter(r['kind'] for r in rows.values())
            # Explicit table deletes precede records because index triggers delete too.
            for name in ('task_index', 'task_archive_marks', 'executions'):
                column = 'id' if name == 'executions' else 'record_id'
                db.executemany(f'DELETE FROM {name} WHERE {column}=?', [(i,) for i in plan['table_ids'][name]])
            db.executemany('DELETE FROM records WHERE id=?', [(i,) for i in sorted(deleted)])
            at = datetime.now(timezone.utc).isoformat()
            audit = {'source_kind': 'demo_mvp', 'synthetic': True,
                     'event': 'people_tasks_purged', 'action': 'people_tasks_purged',
                     'actor': {'id': 'pilot-owner', 'role': 'operator', 'via': 'lead_offline_tool'},
                     'resource_id': None,
                     'details': {'person_ids': plan['person_ids'], 'delete_counts': plan['delete_counts'],
                                 'table_delete_counts': plan['table_delete_counts'], 'plan_sha256': audit_hash},
                     'time': at}
            db.execute('INSERT INTO records (id,organization_id,kind,dedup,data,version,created_at) VALUES (?,?,?,NULL,?,1,?)',
                       (str(uuid4()), plan['organization_id'], 'audit', json.dumps(audit, sort_keys=True), at))
            after_rows, after_tables = snapshot(db)
            expected = before_counts.copy()
            expected.subtract(plan['delete_counts'])
            expected['audit'] += 1
            if Counter(r['kind'] for r in after_rows.values()) != +expected:
                raise ValueError('RECORD_COUNTS_MISMATCH')
            for name in tables:
                if len(after_tables[name]) != len(tables[name]) - plan['table_delete_counts'][name]:
                    raise ValueError('TABLE_COUNTS_MISMATCH:' + name)
            # Verify preserved rows too, including original audit data.
            if any(after_rows.get(i) != r for i, r in rows.items() if i not in deleted):
                raise ValueError('PRESERVED_RECORD_CHANGED')
            for name, old_rows in tables.items():
                column = 'id' if name == 'executions' else 'record_id'
                expected_rows = [r for r in old_rows if r[column] not in plan['table_ids'][name]]
                if after_tables[name] != expected_rows:
                    raise ValueError('PRESERVED_TABLE_CHANGED:' + name)
            # Commit verified record deletion before unlinking media; file failures must report a partial outcome.
            db.commit()
            plan['apply'].update(committed=True, audit_plan_sha256=audit_hash)
            plan['audit_plan'] = audit_bytes.decode()
            code = 0
            for item in plan['files']:
                try:
                    path = Path(item['path'])
                    if path.is_symlink() or path.parent.is_symlink() or path.resolve().parent != (state / 'media').resolve():
                        raise OSError('unsafe path')
                    path.unlink()
                    item['status'] = 'deleted'
                except FileNotFoundError:
                    item['status'] = 'missing'
                except OSError:
                    item['status'] = 'failed'
                    code = 3
            db.execute('BEGIN')
            after_rows, after_tables = snapshot(db)
            leftovers = residual(after_rows, after_tables, deleted | set(plan['table_ids']['executions']))
            plan['post_check'] = {'ok': not leftovers, 'references': leftovers}
            if leftovers:
                code = 3
        plan['db_sha256_after'] = digest(database)
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as error:
        code = 3 if plan['apply']['committed'] else 2
        # Error codes, not raw DB/JSON/file content, keep the plan free of titles.
        message = str(error) if isinstance(error, ValueError) else type(error).__name__
        plan['blockers'].append(message)
    finally:
        if db is not None:
            db.close()  # rolls back every uncommitted failure
        if output is not None:
            if database.is_file():
                plan['db_sha256_after'] = digest(database)
            plan['exit_code'] = code
            output.seek(0)
            output.truncate()
            output.write(encode(plan))
            output.close()
    print(json.dumps({'exit_code': code, 'committed': plan['apply']['committed'],
                      'delete_counts': plan.get('delete_counts', {}), 'blockers': plan['blockers']}, sort_keys=True))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
