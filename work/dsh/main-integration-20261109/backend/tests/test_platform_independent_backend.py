"""Independently check trial-state tools and the Docker boundary.
Temporary WAL databases contain synthetic business records and private identity sentinels.
Snapshots must scrub credentials while preserving business IDs and deduplication data.
"""
import importlib.util
import json
from pathlib import Path
import sqlite3
from uuid import uuid4
import pytest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('reviewed_trial_state_cli',ROOT/'tools/state_cli.py')
T=importlib.util.module_from_spec(spec);spec.loader.exec_module(T)

def source(tmp_path):
    """Create synthetic WAL state with private sentinels and return its open database and inserter."""
    root=tmp_path/'source';state=T.prepare(root)
    path=root/'data/trial.sqlite3'
    db=sqlite3.connect(path)
    db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA wal_autocheckpoint=0');db.execute('PRAGMA user_version=1')
    db.execute('CREATE TABLE records(id TEXT PRIMARY KEY,organization_id TEXT,kind TEXT,dedup TEXT,data TEXT,version INTEGER,created_at TEXT)')
    db.execute('CREATE TABLE executions(id TEXT PRIMARY KEY,organization_id TEXT,input_id TEXT,state TEXT,payload TEXT,lease_owner TEXT,lease_expires TEXT,send_started INTEGER,attempts INTEGER,result TEXT)')
    def add(kind,data,dedup=None):
        """Insert a synthetic record with the fixture organization and supplied deduplication key."""
        db.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?)',(uuid4().hex,T.ORG,kind,dedup,json.dumps(data),1,'2026-10-23T00:00:00+00:00'))
    add('trial_instance',{'instance_id':state['instance_id']},'instance')
    add('trial_account',{'username':'PrivateIdentitySentinel','password_hash':'PrivateHashSentinel'},'account')
    add('trial_session',{'csrf_sha256':'PrivateSessionSentinel'},'session')
    add('mvp_session',{'token':'OldSessionSentinel'},'old-session')
    add('task',{'source_kind':'demo_mvp','synthetic':True,'title':'合成业务','created_by':{'id':'leader'},'assignee':{'id':'employee-a'},'status':'awaiting_acceptance'},'action')
    add('mvp_source',{'source_kind':'demo_mvp','synthetic':True,'input_id':'preserve-id'},'source')
    add('mvp_idempotency',{'source_kind':'demo_mvp','synthetic':True,'signature':'preserve-signature','response':{'task_id':'preserve-id'}},'request')
    db.commit()
    return root,state,db,add

def test_online_wal_snapshot_strips_identity_not_business_dedup(tmp_path):
    """Snapshot committed WAL business data while scrubbing identities and preserving deduplication."""
    root,state,db,add=source(tmp_path)
    try:
        add('mvp_receipt',{'source_kind':'demo_mvp','synthetic':True,'content':'committed in WAL','created_by':{'id':'leader'}},'latest');db.commit()
        assert (root/'data/trial.sqlite3-wal').is_file()
        backup=tmp_path/'backup';meta=T.backup(root,backup)
        assert meta['counts']['mvp_receipt']==1 and meta['sessions_included'] is False and meta['accounts_included'] is False
        with sqlite3.connect(backup/'business.sqlite3') as copy:
            kinds={v[0] for v in copy.execute('SELECT kind FROM records')}
            assert not any(v.startswith('trial_') or v=='mvp_session' for v in kinds)
            assert {'task','mvp_source','mvp_idempotency','mvp_receipt'}.issubset(kinds)
        # Scan physical backup bytes as well as live rows so deleted credential remnants are detected.
        raw=(backup/'business.sqlite3').read_bytes()
        for sentinel in ('PrivateIdentitySentinel','PrivateHashSentinel','PrivateSessionSentinel','OldSessionSentinel'):assert sentinel.encode() not in raw
        assert db.execute("SELECT count(*) FROM records WHERE kind='trial_account'").fetchone()[0]==1
    finally:db.close()

def test_restore_new_instance_requires_mapping_and_preserves_ids(tmp_path):
    """Restore stable business IDs into a new instance requiring actor mapping."""
    root,state,db,_=source(tmp_path)
    try:
        backup=tmp_path/'backup';T.backup(root,backup)
        restored=tmp_path/'restored';new=T.restore(backup,restored)
        assert new['instance_id']!=state['instance_id']
        flag=json.loads((restored/'config/restore-actors-required.json').read_text())
        assert set(flag['required_subject_ids'])=={'leader','employee-a'}
        with sqlite3.connect(restored/'data/trial.sqlite3') as copy:
            assert copy.execute("SELECT id FROM records WHERE kind='task'").fetchone()==db.execute("SELECT id FROM records WHERE kind='task'").fetchone()
            assert copy.execute("SELECT count(*) FROM records WHERE kind='trial_account'").fetchone()[0]==0
        with pytest.raises(T.StateError):T.restore(backup,restored)
    finally:db.close()

def test_hash_tamper_unknown_kind_and_active_execution_fail_closed(tmp_path):
    """Reject tampered backups, unknown kinds, and active executions before restore or export."""
    root,_,db,add=source(tmp_path)
    try:
        backup=tmp_path/'backup';T.backup(root,backup)
        with (backup/'business.sqlite3').open('ab') as f:f.write(b'Tamper')
        with pytest.raises(T.StateError):T.restore(backup,tmp_path/'bad-restore')
        assert not (tmp_path/'bad-restore').exists()
        add('unexpected_business',{'source_kind':'demo_mvp','synthetic':True});db.commit()
        with pytest.raises(T.StateError):T.backup(root,tmp_path/'unknown')
        db.execute("DELETE FROM records WHERE kind='unexpected_business'")
        db.execute("INSERT INTO executions(id,state) VALUES('unexpected','ready')");db.commit()
        with pytest.raises(T.StateError):T.backup(root,tmp_path/'active')
    finally:db.close()

def test_backup_rejects_symlink_and_existing_destination(tmp_path):
    """Reject symlink sources and occupied destinations while preserving existing files."""
    root,_,db,_=source(tmp_path)
    try:
        destination=tmp_path/'existing';destination.mkdir();(destination/'sentinel').write_text('keep')
        with pytest.raises(T.StateError):T.backup(root,destination)
        assert (destination/'sentinel').read_text()=='keep'
        link=tmp_path/'link';link.symlink_to(root,target_is_directory=True)
        with pytest.raises(T.StateError):T.backup(link,tmp_path/'not-created')
    finally:db.close()

def test_docker_context_and_compose_static_boundary():
    """Verify pinned Docker inputs and restricted loopback compose settings."""
    docker=(ROOT/'Dockerfile').read_text();ignore=(ROOT/'.dockerignore').read_text();compose=(ROOT/'compose.yaml').read_text()
    assert 'COPY . ' not in docker and 'COPY ../' not in docker
    assert 'USER 10001:10001' in docker and '@sha256:' in docker
    assert '--require-hashes' in docker and '--only-binary=:all:' in docker
    rules=[line.strip() for line in ignore.splitlines() if line.strip() and not line.lstrip().startswith('#')]
    assert rules and rules[0]=='**' and '!src/app/*.py' in rules and '!web/*.js' in rules
    assert {'**/__pycache__/**','**/*.py[cod]'}.issubset(rules)
    assert '!state' not in ignore and '!config/' not in ignore and '!work' not in ignore
    assert '127.0.0.1:${TRIAL_PORT:-8101}:8080' in compose
    assert 'read_only: true' in compose and 'cap_drop: [ALL]' in compose and 'no-new-privileges:true' in compose
    assert 'restart: "no"' in compose and 'proxy_headers=True' not in (ROOT/'runner.py').read_text()
