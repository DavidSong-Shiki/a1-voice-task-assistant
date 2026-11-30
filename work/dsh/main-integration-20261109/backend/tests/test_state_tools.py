"""Test offline trial-state validation, online backup, restore, and legacy import.
Temporary WAL databases contain synthetic records and credential sentinels; writer threads
and filesystem races exercise snapshot consistency and destination protection.
Scrub sessions, retain business IDs, and validate actor mappings against the actual snapshot.
"""
import os
import importlib.util
import json
from pathlib import Path
import sqlite3
import threading
import pytest

SPEC=importlib.util.spec_from_file_location('trial_state_tools_platform',Path(__file__).resolve().parents[1]/'tools/state_cli.py')
s=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(s)
SCHEMA='''CREATE TABLE records(id TEXT PRIMARY KEY,organization_id TEXT,kind TEXT,dedup TEXT,data TEXT,version INTEGER,created_at TEXT,UNIQUE(organization_id,kind,dedup));
CREATE TABLE executions(id TEXT PRIMARY KEY,organization_id TEXT,input_id TEXT,state TEXT,payload TEXT,lease_owner TEXT,lease_expires TEXT,send_started BOOLEAN,attempts INTEGER,result TEXT);'''

def add(db,kind,identifier,data=None):
 """Insert a synthetic record with supplied data or default provenance and actors."""
 db.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?)',(identifier,s.ORG,kind,identifier,json.dumps(data or {'source_kind':'demo_mvp','synthetic':True,'created_by':{'id':'leader'},'assignee':{'id':'employee-a'}}),1,s.stamp()))

def source(tmp):
 """Prepare temporary WAL trial state with business records and private identity sentinels."""
 root=tmp/'source';state=s.prepare(root);db=sqlite3.connect(root/'data/trial.sqlite3')
 db.executescript(SCHEMA);db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA user_version=1')
 add(db,'trial_instance','instance',{'instance_id':state['instance_id']})
 add(db,'trial_account','account',{'password_hash':'SYNTHETIC_PRIVATE_HASH_619'})
 add(db,'trial_session','session',{'token':'SYNTHETIC_SESSION_SECRET_619'})
 add(db,'input','input-one');add(db,'task','task-one');db.commit()
 return root,db


def test_wal_online_backup_session_scrub_and_restore_new_identity(tmp_path):
 """Snapshot committed WAL, scrub credentials, and restore stable business IDs into a new instance."""
 root,db=source(tmp_path)
 # The original connection stays open with committed WAL frames.
 add(db,'mvp_receipt','receipt-latest');db.commit()
 before=s.sha(root/'data/trial.sqlite3')
 meta=s.backup(root,tmp_path/'backup')
 assert s.sha(root/'data/trial.sqlite3')==before
 snapshot=tmp_path/'backup/business.sqlite3'
 s.validate_backup(tmp_path/'backup')
 assert {x.name for x in snapshot.parent.iterdir()}=={'business.sqlite3','backup.json'}
 assert b'SYNTHETIC_SESSION_SECRET_619' not in snapshot.read_bytes()
 assert b'SYNTHETIC_PRIVATE_HASH_619' not in snapshot.read_bytes()
 assert meta['counts']=={'input':1,'mvp_receipt':1,'task':1}
 restored=s.restore(tmp_path/'backup',tmp_path/'restored')
 assert restored['instance_id']!=json.loads((root/'state.json').read_text())['instance_id']
 counts,actors=s.validate_db(tmp_path/'restored/data/trial.sqlite3',instance_id=restored['instance_id'])
 assert counts==meta['counts'] and actors==['employee-a','leader']
 required=json.loads((tmp_path/'restored/config/restore-actors-required.json').read_text())
 assert required['required_subject_ids']==actors
 with s.ro_db(tmp_path/'restored/data/trial.sqlite3') as con:
  assert con.execute("SELECT count(*) FROM records WHERE kind='trial_account'").fetchone()[0]==0
  assert con.execute("SELECT id FROM records WHERE kind='task'").fetchone()[0]=='task-one'
 db.close()


def test_concurrent_transactions_snapshot_consistent(tmp_path):
 """Snapshot complete input/task pairs consistently during concurrent writer transactions."""
 root,db=source(tmp_path);db.close();started=threading.Event()
 def writer():
  """Commit input/task pairs atomically during the online snapshot."""
  with sqlite3.connect(root/'data/trial.sqlite3') as connection:
   for i in range(30):
    connection.execute('BEGIN IMMEDIATE');add(connection,'input','pair-input-'+str(i));add(connection,'task','pair-task-'+str(i));connection.commit();started.set()
 thread=threading.Thread(target=writer);thread.start();started.wait(2)
 meta=s.backup(root,tmp_path/'backup');thread.join()
 # Each input/task pair commits together, so an online snapshot must never contain only half a pair.
 assert meta['counts']['input']==meta['counts']['task']
 s.validate_backup(tmp_path/'backup')
 assert {x.name for x in (tmp_path/'backup').iterdir()}=={'business.sqlite3','backup.json'}


def test_link_request_survives_validation_backup_and_restore(tmp_path):
 """Preserve a minutes-link request through validation, backup, and restore."""
 root,db=source(tmp_path)
 request={'source_kind':'demo_mvp','synthetic':True,'created_by':{'id':'leader'},
          'state':'authorization_required','source_url':'https://shanji.dingtalk.com/app/transcribes/synthetic-001',
          'real_request_count':0,'input_id':None,'recorded_at':None,'transcript_completeness':'unknown'}
 add(db,'mvp_minutes_import','link-request-one',request);db.commit()
 counts,actors=s.validate_db(root/'data/trial.sqlite3')
 assert counts['mvp_minutes_import']==1
 s.backup(root,tmp_path/'backup')
 restored=s.restore(tmp_path/'backup',tmp_path/'restored')
 counts,_=s.validate_db(tmp_path/'restored/data/trial.sqlite3',instance_id=restored['instance_id'])
 assert counts['mvp_minutes_import']==1
 with s.ro_db(tmp_path/'restored/data/trial.sqlite3') as connection:
  raw=connection.execute("SELECT data FROM records WHERE id='link-request-one'").fetchone()[0]
  assert json.loads(raw)==request
 db.close()

@pytest.mark.parametrize('change',['hash','version','unknown_kind','nonempty_execution'])
def test_invalid_state_or_backup_rejected_without_destination(tmp_path,change):
 """Reject invalid state or backup metadata before leaving a destination behind."""
 root,db=source(tmp_path)
 if change=='unknown_kind':add(db,'alien_record','alien');db.commit()
 if change=='nonempty_execution':db.execute("INSERT INTO executions(id) VALUES('not-empty')");db.commit()
 if change in ['unknown_kind','nonempty_execution']:
  with pytest.raises(s.StateError):s.backup(root,tmp_path/'backup')
  assert not (tmp_path/'backup').exists();db.close();return
 s.backup(root,tmp_path/'backup')
 if change=='hash':
  with (tmp_path/'backup/business.sqlite3').open('ab') as f:f.write(b'corrupt')
 else:
  p=tmp_path/'backup/backup.json';data=json.loads(p.read_text());data['schema_version']=2;p.write_text(json.dumps(data))
 with pytest.raises(s.StateError):s.restore(tmp_path/'backup',tmp_path/'restore')
 assert not (tmp_path/'restore').exists();db.close()


def test_overwrite_symlink_and_race_destination_never_replaced(tmp_path,monkeypatch):
 """Preserve occupied or competing destinations and reject symlink state."""
 root,db=source(tmp_path);out=tmp_path/'exists';out.mkdir();(out/'keep').write_text('preserve')
 with pytest.raises(s.StateError):s.backup(root,out)
 assert (out/'keep').read_text()=='preserve'
 link=tmp_path/'link';link.symlink_to(root,target_is_directory=True)
 with pytest.raises(s.StateError):s.validate_state(link)
 target=tmp_path/'race';original=Path.mkdir
 def race(self,*args,**kw):
  """Create a competing destination just before the original directory creation."""
  if self==target and not self.exists():
   original(self);(self/'other-owner').write_text('preserve')
  return original(self,*args,**kw)
 monkeypatch.setattr(Path,'mkdir',race)
 if os.name == 'nt':
  with pytest.raises(s.StateError,match='^DESTINATION_EXISTS$'):s.backup(root,target)
 else:
  with pytest.raises(FileExistsError):s.backup(root,target)
 assert (target/'other-owner').read_text()=='preserve';db.close()


def test_legacy_import_requires_actual_snapshot_actor_mapping(tmp_path,monkeypatch):
 """Validate actor mapping against the actual snapshot after a concurrent actor is added."""
 root,db=source(tmp_path);state=json.loads((root/'state.json').read_text());db.close()
 legacy=tmp_path/'legacy';legacy.mkdir()
 s.copy_online(root/'data/trial.sqlite3',legacy/'demo-mvp.db')
 with sqlite3.connect(legacy/'demo-mvp.db') as con:
  con.execute("DELETE FROM records WHERE substr(kind,1,6)='trial_'")
  add(con,'demo_mvp_instance','instance',{'instance_id':state['instance_id']});con.execute('PRAGMA user_version=0');con.commit()
 (legacy/'manifest.json').write_text(json.dumps({'version':1,'instance_id':state['instance_id'],'organization_id':s.ORG,'database':'demo-mvp.db','local_only':True}))
 mapping=tmp_path/'map.json';mapping.write_text(json.dumps({'format_version':1,'actor_map':{'leader':'leader','employee-a':'employee-a'}}))
 original=s.copy_online
 def concurrent_actor(source,dest,timeout=10):
  """Add an unmapped actor before copying to exercise snapshot-based mapping checks."""
  with sqlite3.connect(source) as con:add(con,'task','new-owner',{'source_kind':'demo_mvp','synthetic':True,'assignee':{'id':'employee-new'}});con.commit()
  return original(source,dest,timeout)
 # Inject a new actor at snapshot time to reject mappings validated only against an earlier source view.
 monkeypatch.setattr(s,'copy_online',concurrent_actor)
 with pytest.raises(s.StateError,match='SNAPSHOT_ACTOR_MAPPING_MISMATCH'):s.import_demo(legacy,tmp_path/'out',mapping)
 assert not (tmp_path/'out').exists()


def test_legacy_import_identity_mapping_and_source_preservation(tmp_path):
 """Import mapped legacy records without modifying the source database."""
 root,db=source(tmp_path);state=json.loads((root/'state.json').read_text());db.close()
 legacy=tmp_path/'legacy';legacy.mkdir();s.copy_online(root/'data/trial.sqlite3',legacy/'demo-mvp.db')
 with sqlite3.connect(legacy/'demo-mvp.db') as con:
  con.execute("DELETE FROM records WHERE substr(kind,1,6)='trial_'");add(con,'demo_mvp_instance','instance',{'instance_id':state['instance_id']});con.execute('PRAGMA user_version=0');con.commit()
 (legacy/'manifest.json').write_text(json.dumps({'version':1,'instance_id':state['instance_id'],'organization_id':s.ORG,'database':'demo-mvp.db','local_only':True}))
 mapping=tmp_path/'map.json';mapping.write_text(json.dumps({'format_version':1,'actor_map':{'leader':'leader','employee-a':'employee-a'}}))
 before=s.sha(legacy/'demo-mvp.db');meta=s.import_demo(legacy,tmp_path/'out',mapping)
 assert s.sha(legacy/'demo-mvp.db')==before and meta['counts']['task']==1
 assert 'demo_mvp_instance' in meta['removed_counts']
