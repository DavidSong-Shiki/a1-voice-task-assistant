"""Test offline people-task purging with linked synthetic SQLite records and media.
Temporary schemas, selected/unrelated graphs, and injected failures exercise plan and apply.
Refused operations must preserve source bytes; successful purges retain audit evidence.
No HTTP or external delivery is used.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest
from sqlalchemy import create_engine
from app.task_index import ensure_task_index

SCRIPT = Path(__file__).resolve().parents[1] / 'tools' / 'purge_people_tasks.py'
spec = importlib.util.spec_from_file_location('purge_people_tasks', SCRIPT)
purge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(purge)


def sha(path):
    """Return the file SHA-256 digest for preservation comparisons."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def add(db, identifier, kind, value, org='org'):
    """Insert a synthetic record with stable version and timestamp."""
    db.execute('INSERT INTO records VALUES (?,?,?,?,?,?,?)',
               (identifier, org, kind, None, json.dumps(value), 1, '2026-11-30T00:00:00+00:00'))


@pytest.fixture
def fixture(tmp_path, state):
    """Build selected and unrelated graphs with indexes, executions, and media."""
    from app.models import Base
    database = tmp_path / 'app.sqlite'
    engine = create_engine('sqlite:///' + str(database))
    Base.metadata.create_all(engine)
    ensure_task_index(engine)
    engine.dispose()
    media = tmp_path / 'media'
    media.mkdir()
    with sqlite3.connect(database) as db:
        for identifier, kind, data in [
            ('task-selected-1', 'task', {'created_by': {'id': 'person'}, 'assignee': {'id': 'other'}, 'input_id': 'input-selected-1', 'archived_for': {'person': {'at': '2026-11-30'}}}),
            ('task-selected-2', 'task', {'created_by': {'id': 'other'}, 'assignee': {'id': 'person'}}),
            ('request-selected-1', 'task_request', {'created_by': {'id': 'person'}, 'assignee': {'id': 'other'}, 'input_id': 'input-selected-1'}),
            ('input-selected-1', 'input', {'recording_id': 'recording-selected-1'}),
            ('text-selected-1', 'text_command', {'input_id': 'input-selected-1', 'resources': [{'resource_id': 'task-selected-1'}]}),
            ('source-selected-1', 'mvp_source', {'input_id': 'input-selected-1'}),
            ('recording-selected-1', 'leader_recording', {'sha256': 'a' * 64, 'input_id': 'input-selected-1'}),
            ('asr-selected-1', 'asr_job', {'recording_id': 'recording-selected-1', 'input_id': 'input-selected-1'}),
            ('receipt-selected-1', 'mvp_receipt', {'task_id': 'task-selected-1'}),
            ('receipt-selected-2', 'mvp_receipt', {'request_id': 'request-selected-1'}),
            ('notice-selected-1', 'mvp_notice', {'task_id': 'task-selected-1', 'state': 'pending', 'owner_push_outbox': True}),
            ('notice-selected-2', 'mvp_notice', {'receipt_id': 'receipt-selected-1', 'state': 'simulated_sent'}),
            ('notice-selected-3', 'mvp_notice', {'event_id': 'notice-selected-1', 'state': 'accepted'}),
            ('state-selected-1', 'leader_attention_state', {'resource_id': 'task-selected-1'}),
            ('event-selected-1', 'leader_attention_event', {'resource_id': 'task-selected-1'}),
            ('state-selected-2', 'leader_attention_state', {'resource_id': 'recording-selected-1'}),
            ('event-selected-2', 'leader_attention_event', {'resource_id': 'recording-selected-1'}),
            ('attachment-selected-1', 'task_attachment', {'task_id': 'task-selected-1', 'storage_name': 'selected.bin'}),
            ('assignment-selected-1', 'assignment', {'resource_id': 'task-selected-2', 'resources': [{'resource_id': 'task-selected-2'}]}),
            ('idem-selected-1', 'mvp_idempotency', {'response': {'results': [{'resource_id': 'task-selected-1'}]}}),
            ('idem-selected-2', 'mvp_idempotency', {'response': {'id': 'input-selected-1'}}),
            ('idem-selected-3', 'mvp_idempotency', {'response': {'id': 'recording-selected-1'}}),
            ('idem-selected-4', 'mvp_idempotency', {'response': {'id': 'asr-selected-1'}}),
            ('idem-selected-6', 'mvp_idempotency', {'response': {'receipt_id': 'receipt-selected-1'}}),
            ('idem-selected-7', 'mvp_idempotency', {'response': {'id': 'notice-selected-2'}}),
            ('idem-selected-5', 'mvp_idempotency', {'response': {'id': 'attachment-selected-1'}}),
            ('observation-selected-1', 'admin_recording_observation', {'recording_id': 'recording-selected-1'}),
            ('audit-original-1', 'audit', {'resource_id': 'task-selected-1', 'event': 'created'}),
            ('task-unrelated-1', 'task', {'created_by': {'id': 'other'}, 'assignee': {'id': 'other'}, 'title': 'PRIVATE TASK TITLE', 'input_id': 'input-unrelated-1', 'archived_for': {'other': {'at': '2026-11-30'}}}),
            ('input-unrelated-1', 'input', {}),
            ('receipt-unrelated-1', 'mvp_receipt', {'task_id': 'task-unrelated-1'}),
            ('notice-unrelated-1', 'mvp_notice', {'task_id': 'task-unrelated-1'}),
            ('attachment-unrelated-1', 'task_attachment', {'task_id': 'task-unrelated-1', 'storage_name': 'unrelated.bin'}),
            ('idem-unrelated-1', 'mvp_idempotency', {'response': {'id': 'task-unrelated-1'}}),
        ]:
            add(db, identifier, kind, data)
        db.execute("INSERT INTO executions (id,organization_id,input_id,state,payload,send_started,attempts,result) VALUES ('execution-selected-1','org','input-selected-1','ready','{}',0,0,'{}')")
        db.execute("INSERT INTO executions (id,organization_id,input_id,state,payload,send_started,attempts,result) VALUES ('execution-unrelated-1','org','input-unrelated-1','ready','{}',0,0,'{}')")
    for name in ('selected.bin', 'recording-selected-1-' + 'a' * 64 + '.audio', 'unrelated.bin'):
        (media / name).touch()
    return database, tmp_path


def run(fixture, *extra, apply=False, out_name='plan.json'):
    """Invoke purge with fixture paths and return its exit code and optional JSON plan."""
    database, state = fixture
    out = state / out_name
    args = ['--database', str(database), '--state-dir', str(state), '--person-id', 'person', '--out', str(out)]
    if apply:
        args += ['--apply', '--expect-tasks', '2', '--expect-requests', '1']
    code = purge.main(args + list(extra))
    return code, json.loads(out.read_text()) if out.exists() else None


def content(database):
    """Return raw database rows keyed by record ID for exact comparisons."""
    with sqlite3.connect(database) as db:
        return {row[0]: row for row in db.execute('SELECT * FROM records')}


def unchanged(fixture, action):
    """Run a refused operation and assert unchanged database and media bytes."""
    before = sha(fixture[0])
    files = {p.name: p.read_bytes() for p in (fixture[1] / 'media').iterdir()}
    code, plan = action()
    assert code == 2
    assert not plan['apply']['committed']
    assert sha(fixture[0]) == before
    assert files == {p.name: p.read_bytes() for p in (fixture[1] / 'media').iterdir()}
    return plan


@pytest.mark.parametrize('missing_media', [False, True])
def test_apply_purges_all_linked(fixture, missing_media):
    """Purge the selected linked graph and indexes while preserving unrelated rows and media."""
    if missing_media:
        (fixture[1] / 'media' / 'selected.bin').unlink()
    code, plan = run(fixture, apply=True)
    assert code == 0
    assert plan['apply']['committed']
    assert plan['post_check'] == {'ok': True, 'references': []}
    assert set(plan['record_ids']) == {'task', 'task_request', 'input', 'text_command', 'mvp_source', 'leader_recording', 'asr_job', 'mvp_receipt', 'mvp_notice', 'leader_attention_state', 'leader_attention_event', 'task_attachment', 'assignment', 'mvp_idempotency', 'admin_recording_observation'}
    assert all('-selected-' not in identifier for identifier in content(fixture[0]))
    with sqlite3.connect(fixture[0]) as db:
        assert db.execute('SELECT record_id FROM task_index').fetchall() == [('task-unrelated-1',)]
        assert db.execute('SELECT record_id FROM task_archive_marks').fetchall() == [('task-unrelated-1',)]
        assert db.execute('SELECT id FROM executions').fetchall() == [('execution-unrelated-1',)]
    assert {p.name for p in (fixture[1] / 'media').iterdir()} == {'unrelated.bin'}
    assert 'PRIVATE TASK TITLE' not in json.dumps(plan)
    assert hashlib.sha256(plan['audit_plan'].encode()).hexdigest() == plan['apply']['audit_plan_sha256']
    if missing_media:
        assert next(f for f in plan['files'] if f['path'].endswith('/selected.bin'))['status'] == 'missing'


def test_audit_kept_and_written(fixture):
    """Retain the original audit and append a purge audit tied to the plan digest."""
    old = content(fixture[0])['audit-original-1']
    code, plan = run(fixture, apply=True)
    assert code == 0
    rows = content(fixture[0])
    assert rows['audit-original-1'] == old
    audits = [json.loads(r[4]) for r in rows.values() if r[2] == 'audit']
    assert len(audits) == 2
    audit = next(v for v in audits if v.get('action') == 'people_tasks_purged')
    assert set(audit) == {'source_kind', 'synthetic', 'event', 'action', 'actor', 'resource_id', 'details', 'time'}
    audit = audit['details']
    assert audit['person_ids'] == ['person']
    assert audit['plan_sha256'] == hashlib.sha256(plan['audit_plan'].encode()).hexdigest()


def test_audit_passes_startup_provenance(fixture):
    """Write audit provenance and actor details accepted by the startup provenance rule."""
    assert run(fixture, apply=True)[0] == 0
    data = next(json.loads(r[4]) for r in content(fixture[0]).values()
                if r[2] == 'audit' and r[0] != 'audit-original-1')
    assert data['source_kind'] == 'demo_mvp'
    assert data['synthetic'] is True
    assert data['event'] == 'people_tasks_purged'
    # Same rejection condition as tools/state_cli.py validate_db; no startup import.
    assert not (not isinstance(data, dict) or data.get('source_kind') != 'demo_mvp'
                or data.get('synthetic') is not True)
    assert data['actor'] == {'id': 'pilot-owner', 'role': 'operator', 'via': 'lead_offline_tool'}
    assert data['resource_id'] is None
    assert set(data['details']) == {'person_ids', 'delete_counts', 'table_delete_counts', 'plan_sha256'}


@pytest.mark.parametrize('reverse_link', [False, True])
def test_source_ref_only_recording_purged(fixture, reverse_link):
    """Purge source_ref-linked recording media with or without a reverse link."""
    with sqlite3.connect(fixture[0]) as db:
        db.execute("UPDATE records SET data=? WHERE id='input-selected-1'",
                   (json.dumps({'source_ref': 'local-recording:recording-selected-1'}),))
        if not reverse_link:
            db.execute("UPDATE records SET data=? WHERE id='recording-selected-1'",
                       (json.dumps({'sha256': 'a' * 64}),))
    code, plan = run(fixture, apply=True)
    assert code == 0
    assert plan['apply']['committed']
    assert 'recording-selected-1' not in content(fixture[0])
    audio = fixture[1] / 'media' / ('recording-selected-1-' + 'a' * 64 + '.audio')
    assert not audio.exists()
    assert next(f for f in plan['files'] if f['path'] == str(audio))['status'] == 'deleted'
    assert plan['post_check'] == {'ok': True, 'references': []}


def test_recording_link_conflict_blocks(fixture):
    """Reject conflicting recording links without changing database or media."""
    with sqlite3.connect(fixture[0]) as db:
        add(db, 'recording-conflict-1', 'leader_recording', {})
        db.execute("UPDATE records SET data=? WHERE id='input-selected-1'",
                   (json.dumps({'recording_id': 'recording-selected-1',
                                'source_ref': 'local-recording:recording-conflict-1'}),))
    plan = unchanged(fixture, lambda: run(fixture, apply=True))
    assert 'RECORDING_LINK_CONFLICT:input-selected-1' in plan['blockers']


def test_minutes_policy_reservation_purged(fixture):
    """Purge linked minutes, policy events, and reservations while preserving unrelated policies."""
    linked = [
        ('minutes-selected-1', 'mvp_minutes_import', {'input_id': 'input-selected-1'}),
        ('policy-selected-1', 'mvp_policy_event', {'input_id': 'input-selected-1'}),
        ('reservation-selected-1', 'report_reservation', {'completed_task_id': 'task-selected-1'}),
    ]
    preserved = [
        ('policy-unrelated-1', 'mvp_policy_event', {'input_id': 'input-unrelated-1'}),
        ('source-policy-1', 'mvp_source_policy', {'enabled': True}),
    ]
    with sqlite3.connect(fixture[0]) as db:
        for identifier, kind, value in linked + preserved:
            add(db, identifier, kind, value)
    before = content(fixture[0])
    code, plan = run(fixture, apply=True)
    assert code == 0
    assert plan['apply']['committed']
    after = content(fixture[0])
    for identifier, kind, _ in linked:
        assert identifier not in after
        assert plan['record_ids'][kind] == [identifier]
        assert plan['delete_counts'][kind] == 1
    for identifier, _, _ in preserved:
        assert after[identifier] == before[identifier]
    assert plan['post_check'] == {'ok': True, 'references': []}


def test_unrelated_task_untouched(fixture):
    """Preserve unrelated records and media during an applied purge."""
    before = content(fixture[0])
    assert run(fixture, apply=True)[0] == 0
    after = content(fixture[0])
    for identifier, row in before.items():
        if 'unrelated' in identifier:
            assert after[identifier] == row
    assert (fixture[1] / 'media' / 'unrelated.bin').is_file()


def test_dry_run_writes_nothing(fixture):
    """Keep dry-run source bytes unchanged, including direct CLI use from another directory."""
    before = sha(fixture[0])
    files = list((fixture[1] / 'media').iterdir())
    code, plan = run(fixture)
    assert code == 0
    assert before == sha(fixture[0]) == plan['db_sha256_before'] == plan['db_sha256_after']
    assert files == list((fixture[1] / 'media').iterdir())
    assert not plan['apply']['committed']
    # Direct CLI works from an unrelated cwd without PYTHONPATH.
    result = subprocess.run([sys.executable, str(SCRIPT), '--database', str(fixture[0]), '--state-dir', str(fixture[1]), '--person-id', 'person', '--out', str(fixture[1] / 'standalone.json')], cwd='/tmp', capture_output=True, text=True)
    assert result.returncode == 0
    assert len(result.stdout.splitlines()) == 1
    assert json.loads(result.stdout)['exit_code'] == 0


def test_expect_mismatch_aborts(fixture):
    """Reject absent or mismatched expected counts without changes."""
    for suffix, extra in [('wrong', ['--expect-tasks', '3']), ('missing', [])]:
        if suffix == 'wrong':
            plan = unchanged(fixture, lambda: run(fixture, *extra, apply=True, out_name=suffix + '.json'))
        else:
            plan = unchanged(fixture, lambda: run(fixture, '--apply', out_name=suffix + '.json'))
        assert any('EXPECT' in b for b in plan['blockers'])


def test_mixed_input_aborts(fixture):
    """Reject an input shared with an unselected task in plan and apply modes."""
    with sqlite3.connect(fixture[0]) as db:
        add(db, 'task-mixed-1', 'task', {'created_by': {'id': 'other'}, 'input_id': 'input-selected-1'})
    assert any(b.startswith('MIXED_INPUT') for b in run(fixture)[1]['blockers'])
    unchanged(fixture, lambda: run(fixture, apply=True, out_name='apply.json'))


def test_sending_notice_aborts(fixture):
    """Reject a selected notice currently sending in plan and apply modes."""
    with sqlite3.connect(fixture[0]) as db:
        db.execute("UPDATE records SET data=? WHERE id='notice-selected-1'", (json.dumps({'task_id': 'task-selected-1', 'state': 'sending'}),))
    assert any(b.startswith('NOTICE_SENDING') for b in run(fixture)[1]['blockers'])
    unchanged(fixture, lambda: run(fixture, apply=True, out_name='apply.json'))


def test_locked_db_aborts(fixture):
    """Reject a locked database without modifying records or media."""
    with sqlite3.connect(fixture[0]) as lock:
        # Hold the SQLite write reservation so apply must refuse without partially purging records.
        lock.execute('BEGIN IMMEDIATE')
        plan = unchanged(fixture, lambda: run(fixture, apply=True))
        assert 'OperationalError' in plan['blockers']


def test_media_delete_failure_reported(fixture, monkeypatch):
    """Report media deletion failure separately after committing the database purge."""
    original = Path.unlink
    def fail(path, *args, **kwargs):
        """Fail deletion of selected.bin only and delegate other unlink calls."""
        if path.name == 'selected.bin':
            raise PermissionError('synthetic')
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'unlink', fail)
    code, plan = run(fixture, apply=True)
    assert code == 3
    # File cleanup can fail after commit; report that failure without implying the rows were restored.
    assert plan['apply']['committed']
    assert 'task-selected-1' not in content(fixture[0])
    assert next(f for f in plan['files'] if f['path'].endswith('/selected.bin'))['status'] == 'failed'
    assert plan['post_check']['ok']


def test_out_exists_refused(fixture):
    """Refuse an occupied output path without overwriting it or modifying the database."""
    out = fixture[1] / 'plan.json'
    out.write_text('DO NOT OVERWRITE')
    before = sha(fixture[0])
    code, _ = run_existing(fixture)
    assert code == 2
    assert out.read_text() == 'DO NOT OVERWRITE'
    assert sha(fixture[0]) == before


def run_existing(fixture):
    """Attempt apply with an already occupied plan output path."""
    return purge.main(['--database', str(fixture[0]), '--state-dir', str(fixture[1]), '--person-id', 'person', '--out', str(fixture[1] / 'plan.json'), '--apply', '--expect-tasks', '2', '--expect-requests', '1']), None


def test_unknown_person_refused(fixture):
    """Reject a person with no matching tasks without modifying source state."""
    plan = unchanged(fixture, lambda: run_unknown(fixture))
    assert 'NO_MATCHING_TASKS' in plan['blockers']


def run_unknown(fixture):
    """Run a dry plan for an unmatched person and return exit code and JSON."""
    out = fixture[1] / 'unknown.json'
    code = purge.main(['--database', str(fixture[0]), '--state-dir', str(fixture[1]), '--person-id', 'unknown', '--out', str(out)])
    return code, json.loads(out.read_text())
