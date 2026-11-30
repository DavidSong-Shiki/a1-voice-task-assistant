"""Test grant visibility metadata against the closed personal-state schema.
The admin center writes markers onto personal_leader_grant rows; databases
processed by visibility sync and reconciliation must pass startup/backup validation.
Temporary SQLite schemas, pilot/admin fixtures and visibility_fake isolate I/O.
Unknown keys and malformed metadata must remain invalid.
"""
import importlib.util
import json
from contextlib import contextmanager
from pathlib import Path
import sqlite3
from uuid import uuid4

import pytest

from test_admin_center import A, admin, ok  # noqa: F401
from test_personal_pilot import pilot  # noqa: F401
from app_visibility_fake import visibility_fake  # noqa: F401

pytestmark = pytest.mark.usefixtures('visibility_fake')

SPEC = importlib.util.spec_from_file_location(
    'trial_state_tools_grant_metadata', Path(__file__).resolve().parents[1] / 'tools/state_cli.py')
s = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(s)

SCHEMA = '''CREATE TABLE records(id TEXT PRIMARY KEY,organization_id TEXT,kind TEXT,dedup TEXT,data TEXT,version INTEGER,created_at TEXT,UNIQUE(organization_id,kind,dedup));
CREATE TABLE executions(id TEXT PRIMARY KEY,organization_id TEXT,input_id TEXT,state TEXT,payload TEXT,lease_owner TEXT,lease_expires TEXT,send_started BOOLEAN,attempts INTEGER,result TEXT);'''

HASH = 'f' * 64
ACTOR = 'pilot-delegate-' + 'a' * 64
ACTOR2 = 'pilot-delegate-' + 'b' * 64
AT = '2026-11-15T19:51:30.123456+00:00'


def insert(db, kind, identifier, data, dedup=None):
    """Insert a synthetic record with the validator's organization and timestamp."""
    db.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?)',
               (identifier, s.ORG, kind, identifier if dedup is None else dedup,
                json.dumps(data), 1, s.stamp()))


def grant(**extra):
    """Build a base leader grant with explicit test metadata overrides."""
    value = {'source_kind': 'demo_mvp', 'synthetic': True, 'enabled': False,
             'actor_id': ACTOR, 'name': '合成负责人',
             'review_ref': 'synthetic:grant-metadata'}
    value.update(extra)
    return value


def database(tmp_path, value):
    """Create a minimal personal SQLite database containing scope and grant records."""
    path = tmp_path / 'trial.sqlite3'
    with sqlite3.connect(path) as db:
        db.executescript(SCHEMA)
        db.execute('PRAGMA user_version=1')
        insert(db, 'personal_owner_scope', 'scope',
               {'source_kind': 'demo_mvp', 'synthetic': True, 'scope_sha256': HASH})
        insert(db, 'personal_leader_grant', 'grant', value, dedup=HASH)
        db.commit()
    return path


@contextmanager
def personal_scope():
    """Bind validator owner scope for the context and restore its previous value on exit."""
    token = s._PERSONAL_SCOPE.set({'organization_id': s.ORG, 'owner_scope_sha256': HASH})
    try:
        yield
    finally:
        # Restore context-local scope on errors too, preventing cross-test owner leakage.
        s._PERSONAL_SCOPE.reset(token)


@pytest.mark.parametrize('metadata', [
    {'visibility_synced_at': AT,
     'visibility_result': {'changed': True, 'added': 1, 'removed': 0}},
    {'visibility_synced_at': '2026-11-15T19:51:30Z',
     'visibility_result': {'changed': False, 'added': 0, 'removed': 0}},
    {'visibility_pending': True, 'visibility_pending_at': AT,
     'visibility_pending_code': 'DINGTALK_VISIBILITY_SYNC_PENDING'},
    {'visibility_pending': True,
     'visibility_pending_code': 'DINGTALK_VISIBILITY_BUSY'},
    {'visibility_synced_at': AT, 'visibility_superseded_at': AT},
], ids=['synced', 'synced-z', 'pending', 'pending-code-only', 'superseded'])
def test_app_written_grant_metadata_validates(tmp_path, metadata):
    """Accept each supported application-written visibility metadata shape."""
    path = database(tmp_path, grant(**metadata))
    with personal_scope():
        counts, actors = s.validate_db(path)
    assert counts['personal_leader_grant'] == 1
    assert counts['personal_owner_scope'] == 1


def test_grant_unknown_metadata_key_rejected(tmp_path):
    """Reject a grant carrying an unknown visibility metadata key."""
    path = database(tmp_path, grant(visibility_unknown=True))
    with personal_scope(), pytest.raises(s.StateError, match='PERSONAL_LEADER_GRANT_INVALID'):
        s.validate_db(path)


def test_grant_base_keys_stay_required(tmp_path):
    """Reject grants missing required base fields even when metadata is otherwise valid."""
    value = grant()
    del value['review_ref']
    path = database(tmp_path, value)
    with personal_scope(), pytest.raises(s.StateError, match='PERSONAL_LEADER_GRANT_INVALID'):
        s.validate_db(path)


@pytest.mark.parametrize('metadata', [
    {'visibility_pending': False},
    {'visibility_pending': 1},
    {'visibility_pending_at': 'not-a-timestamp'},
    {'visibility_pending_at': '2026-11-15T19:51:30'},
    {'visibility_pending_at': '2' * 65},
    {'visibility_pending_code': 'lower_case'},
    {'visibility_pending_code': 'A' * 65},
    {'visibility_synced_at': 123},
    {'visibility_superseded_at': '2026-13-40T99:99:99+00:00'},
    {'visibility_result': {'changed': True, 'added': 1, 'removed': 0, 'extra': 0}},
    {'visibility_result': {'changed': True, 'added': 1}},
    {'visibility_result': {'changed': True, 'added': '1', 'removed': 0}},
    {'visibility_result': {'changed': True, 'added': -1, 'removed': 0}},
    {'visibility_result': {'changed': 1, 'added': 0, 'removed': 0}},
    {'visibility_result': ['changed']},
], ids=['pending-false', 'pending-int', 'bad-time', 'naive-time', 'time-too-long',
        'code-lower', 'code-too-long', 'synced-not-str', 'bad-superseded',
        'result-extra', 'result-missing', 'result-added-str', 'result-added-negative',
        'result-changed-int', 'result-list'])
def test_malformed_grant_metadata_rejected(tmp_path, metadata):
    """Reject invalid visibility types, timestamps, codes and result structures."""
    path = database(tmp_path, grant(**metadata))
    with personal_scope(), pytest.raises(s.StateError, match='PERSONAL_LEADER_GRANT_INVALID'):
        s.validate_db(path)


def test_personal_backup_and_restore_preserve_visibility_metadata(tmp_path):
    """Preserve pending and synced metadata through restore while disabling restored grants."""
    root = tmp_path / 'state'
    state = s.prepare(root)
    path = root / 'data/trial.sqlite3'
    with sqlite3.connect(path) as db:
        db.executescript(SCHEMA)
        db.execute('PRAGMA user_version=1')
        insert(db, 'trial_instance', 'instance', {'instance_id': state['instance_id']})
        insert(db, 'personal_owner_scope', 'scope',
               {'source_kind': 'demo_mvp', 'synthetic': True, 'scope_sha256': HASH})
        insert(db, 'personal_leader_grant', 'grant-one', grant(
            visibility_pending=True, visibility_pending_at=AT,
            visibility_pending_code='DINGTALK_VISIBILITY_SYNC_PENDING'), dedup=HASH)
        insert(db, 'personal_leader_grant', 'grant-two', grant(
            enabled=True, actor_id=ACTOR2, name='合成负责人乙',
            review_ref='synthetic:grant-metadata-two', visibility_synced_at=AT,
            visibility_result={'changed': True, 'added': 1, 'removed': 0}), dedup=HASH + ':peer2')
        db.commit()
    with personal_scope():
        s.validate_db(path, instance_id=state['instance_id'])
        meta = s.backup(root, tmp_path / 'backup')
        restored = s.restore(tmp_path / 'backup', tmp_path / 'restored')
        counts, _ = s.validate_db(tmp_path / 'restored/data/trial.sqlite3',
                                  instance_id=restored['instance_id'])
    assert meta['counts']['personal_leader_grant'] == 2
    assert counts['personal_leader_grant'] == 2
    with s.ro_db(tmp_path / 'restored/data/trial.sqlite3') as db:
        values = {json.loads(raw)['name']: json.loads(raw) for raw, in
                  db.execute("SELECT data FROM records WHERE kind='personal_leader_grant'")}
    assert values['合成负责人']['visibility_pending'] is True
    assert values['合成负责人']['visibility_pending_code'] == 'DINGTALK_VISIBILITY_SYNC_PENDING'
    assert values['合成负责人乙']['visibility_result'] == {'changed': True, 'added': 1, 'removed': 0}
    # Restored visibility history must not silently restore the authority of a grant.
    assert all(value['enabled'] is False for value in values.values())


def test_database_written_by_visibility_sync_path_passes_personal_validation(admin, visibility_fake):
    """Validate actual application writes across grant, revoke, pending sync and reconciliation."""
    pilot, client = admin
    from app.models import Session
    from app import app_visibility
    from app.personal_backup import validate_personal_state
    from test_admin_delegate_grant import enable, grant_rows, prepare_real_directory

    def body(version):
        """Build a versioned delegation request with a fresh idempotency key."""
        return {'version': version, 'idempotency_key': uuid4().hex}

    ids = prepare_real_directory(pilot)
    enable(client, ids['peer1'])
    granted = client.post(A + '/members/' + ids['peer1'] + '/delegate/grant',
                          json=body(0))
    granted = ok(granted)
    validate_personal_state(pilot.state, private_config=pilot.private_config)

    revoked = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/revoke',
                             json={**body(granted['item']['delegate_version']),
                                   'handover_mode': 'keep'}))
    assert revoked['visibility']['state'] == 'synced'
    row = grant_rows(pilot)[0][1]
    assert row['visibility_result'] == {'changed': True, 'added': 0, 'removed': 1}
    validate_personal_state(pilot.state, private_config=pilot.private_config)

    again = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/grant',
                           json=body(revoked['item']['delegate_slot_version'])))
    visibility_fake.fail_write = True
    pending = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/revoke',
                             json={**body(again['item']['delegate_version']),
                                   'handover_mode': 'keep'}))
    assert pending['visibility']['state'] == 'pending'
    row = grant_rows(pilot)[0][1]
    assert row['visibility_pending'] is True
    assert row['visibility_pending_code'] == 'DINGTALK_VISIBILITY_SYNC_PENDING'
    assert isinstance(row['visibility_pending_at'], str)
    validate_personal_state(pilot.state, private_config=pilot.private_config)

    visibility_fake.fail_write = False
    with Session() as db:
        report = app_visibility.apply(db, pilot.cfg)
    assert report['pending_cleared'] == 1
    assert 'visibility_pending' not in grant_rows(pilot)[0][1]
    validate_personal_state(pilot.state, private_config=pilot.private_config)
