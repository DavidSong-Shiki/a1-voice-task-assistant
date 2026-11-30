"""Validate, back up and restore sessionless business state using explicit paths.
Used by operator CLIs and application startup validation without application imports.
Enforce record provenance, scope and media integrity; backups exclude reusable identities."""
import argparse
from collections import Counter
from contextvars import ContextVar
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import shutil
from pathlib import Path
import sqlite3
import tempfile
import time
from uuid import uuid4
try:
 from tools.database_gate import database_owner
except ModuleNotFoundError:
 from database_gate import database_owner

WINDOWS=os.name=='nt'

BUSINESS = frozenset({'input','task','task_request','mvp_source','mvp_idempotency','audit','mvp_receipt','mvp_notice','mvp_minutes_import','mvp_batch','mvp_source_policy','mvp_policy_event','leader_recording','asr_job','archive_job_run','personal_owner_scope'})
PERSONAL_IDENTITIES=frozenset({'personal_session','personal_login_challenge','personal_auth_code','personal_rate','personal_auth_audit','capture_pairing','capture_lease','capture_idempotency'})
ATTENTION_BUSINESS=frozenset({'leader_attention_state','leader_attention_event'})
PERSONAL_LEADER_GRANT='personal_leader_grant'
ADMIN_BUSINESS=frozenset({'user_feedback','user_feedback_file','admin_access','admin_member_policy','admin_settings','admin_audit','admin_recording_observation','admin_member_employment','admin_departure_case'})
# Text dispatch records share the existing personal provenance and owner-scope checks.
PERSONAL_BUSINESS=ATTENTION_BUSINESS|{'task_attachment',PERSONAL_LEADER_GRANT,'text_command','assignment'}|ADMIN_BUSINESS
try:
 from tools.directory_validation import KINDS as DIRECTORY_BUSINESS,validate as validate_directory
except ModuleNotFoundError:
 from directory_validation import KINDS as DIRECTORY_BUSINESS,validate as validate_directory
_PERSONAL_SCOPE=ContextVar('explicit_personal_backup_scope',default=None)
ORG='demo-mvp-org'
STATE_KEYS={'format_version','schema_version','app_snapshot_version','instance_id','source_kind'}
BACKUP_KEYS={'format_version','schema_version','app_snapshot_version','source_kind','instance_id','started_at','completed_at','database','sha256','size','counts','removed_counts','required_subject_ids','sessions_included','accounts_included'}
# Represent a rejected state, backup or restore invariant.
class StateError(ValueError):pass

def validate_attention(records,personal):
 """Validate attention owners, resource states and event epochs against business records."""
 if personal is None:raise StateError('UNKNOWN_RECORD_KIND')
 grants={identifier:data for identifier,(kind,data) in records.items() if kind==PERSONAL_LEADER_GRANT}
 actors={'pilot-owner',*(grant['actor_id'] for grant in grants.values())}
 for kind,data in records.values():
  if (kind=='audit' and data.get('event')=='personal_leader_grant' and data.get('resource_id') in grants
      and data.get('actor',{}).get('id')=='pilot-owner'):
   actor=data.get('details',{}).get('actor_id')
   if isinstance(actor,str) and re.fullmatch(r'pilot-delegate-[a-f0-9]{64}',actor):actors.add(actor)
 allowed={'overdue','due_soon','blocked','person_selection','recording_review'}
 owners={};states={};events=[]
 # Check whether a resource ID has the required lowercase UUID shape.
 def valid_id(value):return isinstance(value,str) and re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',value)
 def timestamp(value,nullable=False):
  """Validate a timezone-aware timestamp with the requested null policy."""
  if value is None and nullable:return
  if not isinstance(value,str):raise StateError('ATTENTION_TIMESTAMP_INVALID')
  try:
   at=datetime.fromisoformat(value.replace('Z','+00:00'))
   if at.tzinfo is None:raise ValueError()
  except ValueError:raise StateError('ATTENTION_TIMESTAMP_INVALID') from None
 for ident,(kind,data) in records.items():
  if kind not in ATTENTION_BUSINESS:continue
  actor=data.get('owner_id')
  if ((actor not in actors and not (isinstance(actor,str) and re.fullmatch(r'dt-user-[a-f0-9]{64}',actor)))
      or data.get('created_by',{}).get('id')!=actor
      or data.get('owner_scope_sha256')!=personal['owner_scope_sha256'] or data.get('scope')!='workbench_only'):
   raise StateError('ATTENTION_OWNER_SCOPE_INVALID')
  if kind=='leader_attention_state' and data.get('record_type')=='owner':
   if type(data.get('revision')) is not int or data['revision']<0:raise StateError('ATTENTION_REVISION_INVALID')
   if actor in owners:raise StateError('ATTENTION_OWNER_STATE_REQUIRED')
   timestamp(data.get('initialized_at'));owners[actor]=data;continue
  resource=data.get('resource_id');resource_kind=data.get('resource_kind')
  if not valid_id(resource) or resource_kind not in ('task','task_request','leader_recording'):raise StateError('ATTENTION_RESOURCE_INVALID')
  target=records.get(resource)
  if target is None or target[0]!=resource_kind or target[1].get('created_by',{}).get('id')!=actor:raise StateError('ATTENTION_RESOURCE_INVALID')
  if type(data.get('epoch')) is not int or data['epoch']<0 or type(data.get('active')) is not bool:raise StateError('ATTENTION_EPOCH_INVALID')
  if type(data.get('reasons')) is not list or not set(data['reasons']).issubset(allowed):raise StateError('ATTENTION_REASON_INVALID')
  if kind=='leader_attention_state':
   if data.get('record_type')!='resource' or resource in states:raise StateError('ATTENTION_STATE_INVALID')
   timestamp(data.get('observed_at'));states[resource]=(ident,data)
  else:
   if data['epoch']<1 or data.get('event_kind') not in ('current_attention','entered_attention'):raise StateError('ATTENTION_EVENT_INVALID')
   if type(data.get('read')) is not bool or type(data.get('hidden')) is not bool:raise StateError('ATTENTION_FLAGS_INVALID')
   if (data['read']!=(data.get('read_at') is not None) or data['hidden']!=(data.get('hidden_at') is not None)):raise StateError('ATTENTION_FLAGS_INVALID')
   if type(data.get('born_revision')) is not int or data['born_revision']<1:raise StateError('ATTENTION_REVISION_INVALID')
   for field in ('observed_at','updated_at'):timestamp(data.get(field))
   for field in ('read_at','hidden_at','occurred_at','resolved_at'):timestamp(data.get(field),True)
   events.append((ident,data))
 if not owners or any(data['owner_id'] not in owners for _,data in [*states.values(),*events]):
  raise StateError('ATTENTION_OWNER_STATE_REQUIRED')
 # Allow only one event per resource epoch and forbid events newer than their owner revision.
 episodes=set()
 for ident,data in events:
  state=states.get(data['resource_id']);episode=(data['resource_id'],data['epoch'])
  if not state or data['epoch']>state[1]['epoch'] or episode in episodes or data['born_revision']>owners[data['owner_id']]['revision']:raise StateError('ATTENTION_RELATION_INVALID')
  episodes.add(episode)
 for ident,data in states.values():
  event=records.get(data.get('event_id'))
  if data['epoch']==0:
   if data.get('event_id') is not None or data['active']:raise StateError('ATTENTION_RELATION_INVALID')
  elif not event or event[0]!='leader_attention_event' or event[1].get('owner_id')!=data['owner_id'] or event[1].get('resource_id')!=data['resource_id'] or event[1].get('epoch')!=data['epoch']:raise StateError('ATTENTION_RELATION_INVALID')

# Return the current UTC timestamp in ISO format.
def stamp():return datetime.now(timezone.utc).isoformat()
# Serialize state metadata deterministically as compact JSON.
def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def sha(path):
 """Return a file SHA-256 using bounded reads."""
 h=hashlib.sha256()
 with path.open('rb') as f:
  for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
 return h.hexdigest()
def safe_path(value):
 """Return an absolute expanded path after rejecting symlinks in its ancestry."""
 p=Path(value).expanduser().absolute()
 if any(x.is_symlink() for x in [p,*p.parents]):raise StateError('SYMLINK_REJECTED')
 return p

def read_json(path):
 """Read manifest JSON while rejecting duplicate keys and normalizing parsing failures."""
 def pairs(items):
  """Build a JSON object while rejecting repeated keys."""
  out={}
  for k,v in items:
   if k in out:raise StateError('DUPLICATE_KEY')
   out[k]=v
  return out
 try:return json.loads(path.read_text(encoding='utf-8'),object_pairs_hook=pairs)
 except (OSError,ValueError,TypeError):raise StateError('INVALID_MANIFEST') from None

def validate_state(path):
 """Validate state version, instance metadata and required directories."""
 root=safe_path(path)
 value=read_json(safe_path(root/'state.json'))
 if (not isinstance(value,dict) or set(value)!=STATE_KEYS or any(type(value.get(k)) is not int or value[k]!=1 for k in ['format_version','schema_version','app_snapshot_version'])
     or value['source_kind']!='local_trial' or not isinstance(value['instance_id'],str) or not 1<=len(value['instance_id'])<=100):raise StateError('UNSUPPORTED_STATE_VERSION')
 for name in ['data','config','logs','backups']:
  p=safe_path(root/name)
  if not p.is_dir():raise StateError('STATE_DIRECTORY_MISSING')
 return root,value

def private_json(path,value):
 """Exclusively create and flush a private JSON metadata file."""
 fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|(getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_BINARY',0)),0o600)
 with os.fdopen(fd,'w', encoding='utf-8') as f:f.write(canonical(value)+'\n');f.flush();os.fsync(f.fileno())

def prepare(path,*,instance_id=None):
 """Create a new private state layout and return its fresh instance manifest."""
 target=safe_path(path)
 if target.exists():raise StateError('DESTINATION_EXISTS')
 target.mkdir(mode=0o700,parents=True)
 for name in ['config','data','logs','backups']:(target/name).mkdir(mode=0o700)
 state={'format_version':1,'schema_version':1,'app_snapshot_version':1,'instance_id':instance_id or uuid4().hex,'source_kind':'local_trial'}
 private_json(target/'state.json',state)
 return state

def ro_db(path):
 """Open an existing safe database in read-only and query-only mode."""
 p=safe_path(path)
 if not p.is_file():raise StateError('DATABASE_MISSING')
 db=sqlite3.connect(p.as_uri()+'?mode=ro',uri=True,timeout=2)
 db.execute('PRAGMA query_only=ON')
 return db

GRANT_REQUIRED_KEYS=frozenset({'source_kind','synthetic','enabled','actor_id','name','review_ref'})
GRANT_OPTIONAL_KEYS=frozenset({'visibility_pending','visibility_pending_at','visibility_pending_code','visibility_synced_at','visibility_superseded_at','visibility_result'})

def grant_timestamp(value):
 """Return whether grant metadata contains a bounded timezone-aware timestamp."""
 if not isinstance(value,str) or not 1<=len(value)<=64:return False
 try:at=datetime.fromisoformat(value.replace('Z','+00:00'))
 except ValueError:return False
 return at.tzinfo is not None and at.utcoffset() is not None

def grant_metadata(data):
 # Optional admin-center/app-visibility markers; the six semantic keys stay required.
 """Validate required grant keys and optional visibility synchronization metadata."""
 if not GRANT_REQUIRED_KEYS<=set(data) or set(data)-GRANT_REQUIRED_KEYS-GRANT_OPTIONAL_KEYS:return False
 if 'visibility_pending' in data and data['visibility_pending'] is not True:return False
 if 'visibility_pending_at' in data and not grant_timestamp(data['visibility_pending_at']):return False
 if 'visibility_pending_code' in data and (not isinstance(data['visibility_pending_code'],str) or not re.fullmatch(r'[A-Z_]{1,64}',data['visibility_pending_code'])):return False
 for key in ('visibility_synced_at','visibility_superseded_at'):
  if key in data and not grant_timestamp(data[key]):return False
 if 'visibility_result' in data:
  result=data['visibility_result']
  if (not isinstance(result,dict) or set(result)!={'changed','added','removed'} or type(result['changed']) is not bool
      or type(result['added']) is not int or result['added']<0 or type(result['removed']) is not int or result['removed']<0):return False
 return True

def validate_departure(kind,data,dedup):
 """Validate employment episodes and departure-case resolution structure."""
 def timestamp(value,nullable=False):
  """Return whether a timestamp is timezone-aware or is an explicitly allowed null."""
  if value is None:return nullable
  if not isinstance(value,str):return False
  try:return datetime.fromisoformat(value.replace('Z','+00:00')).tzinfo is not None
  except ValueError:return False
 def actor(value,nullable=False):
  """Return whether an actor has the exact required shape or is an allowed null."""
  return value is None and nullable or (isinstance(value,dict) and set(value)=={'id','name'} and all(isinstance(value[k],str) and value[k] for k in ('id','name')))
 # Return whether an identifier is a nonempty string.
 def identifier(value):return isinstance(value,str) and bool(value)
 if not isinstance(data,dict):raise StateError('ADMIN_DEPARTURE_INVALID')
 episode=data.get('episode_id')
 if not isinstance(episode,str) or not re.fullmatch(r'dep_[a-f0-9]{12}',episode):raise StateError('ADMIN_DEPARTURE_EPISODE_INVALID')
 if kind=='admin_member_employment':
  fields={'status','episode_id','confirmed_at','confirmed_by','reason','missing_since','revoked_at','revoked_by','returned_at','returned_by'}
  if (set(data)!=fields or not identifier(dedup) or data.get('status') not in ('active','departed','return_pending')
      or not timestamp(data.get('confirmed_at')) or not actor(data.get('confirmed_by'))
      or not (data.get('reason') is None or isinstance(data['reason'],str) and len(data['reason'])<=200)
      or any(not timestamp(data.get(k),True) for k in ('missing_since','revoked_at','returned_at'))
      or any(not actor(data.get(k),True) for k in ('revoked_by','returned_by'))
      or any((data.get(prefix+'_at') is None)!=(data.get(prefix+'_by') is None) for prefix in ('revoked','returned'))):
   raise StateError('ADMIN_MEMBER_EMPLOYMENT_INVALID')
 else:
  fields={'episode_id','task_id','task_kind','departed_member_id','role','decider_id','status','created_at','resolution'}
  if (set(data)!=fields or not identifier(data.get('task_id')) or dedup!=episode+':'+data['task_id']
      or data.get('task_kind') not in ('task','task_request') or not identifier(data.get('departed_member_id'))
      or data.get('role') not in ('assignee','creator') or data.get('status') not in ('pending','resolved','revoked')
      or not (data.get('decider_id') is None or identifier(data['decider_id'])) or not timestamp(data.get('created_at'))):
   raise StateError('ADMIN_DEPARTURE_CASE_INVALID')
  resolution=data.get('resolution')
  if data['status']=='resolved':
   if (not isinstance(resolution,dict) or set(resolution)!={'action','at','by','target'}
       or resolution.get('action') not in ('cancel_archive','reassign','closed_normally') or not timestamp(resolution.get('at'))
       or (resolution.get('by') is not None if resolution.get('action')=='closed_normally' else not actor(resolution.get('by'))) or not actor(resolution.get('target'),True)
       or (resolution['action']=='reassign' and resolution['target'] is None)
       or (resolution['action'] in ('cancel_archive','closed_normally') and resolution['target'] is not None)):
    raise StateError('ADMIN_DEPARTURE_CASE_INVALID')
  elif resolution is not None:raise StateError('ADMIN_DEPARTURE_CASE_INVALID')

def validate_db(path,*,instance_id=None,legacy=False,sessionless=False):
 """Validate schema, provenance, scope and record relations; return counts and referenced actors."""
 try:
  with closing(ro_db(path)) as db:
   if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise StateError('DATABASE_INTEGRITY_FAILED')
   version=db.execute('PRAGMA user_version').fetchone()[0]
   if version!=1 and not (legacy and version==0):raise StateError('UNSUPPORTED_SCHEMA_VERSION')
   tables={x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
   if not {'records','executions'}<=tables or tables-{'records','executions','task_index','task_index_meta','task_archive_marks'}:raise StateError('UNSUPPORTED_DATABASE_TABLES')
   required={'id','organization_id','kind','dedup','data','version','created_at'}
   if {x[1] for x in db.execute('PRAGMA table_info(records)')}!=required:raise StateError('UNSUPPORTED_RECORD_SCHEMA')
   if {x[1] for x in db.execute('PRAGMA table_info(executions)')}!={'id','organization_id','input_id','state','payload','lease_owner','lease_expires','send_started','attempts','result'}:raise StateError('UNSUPPORTED_EXECUTION_SCHEMA')
   if db.execute('SELECT count(*) FROM executions').fetchone()[0]:raise StateError('EXECUTIONS_NOT_EMPTY')
   rows=list(db.execute('SELECT id,organization_id,kind,data,dedup,version FROM records'))
   counts=Counter();actors=set();personal=_PERSONAL_SCOPE.get();owner_scopes=0;business_records={};grant_keys=set();grant_actors=set()
   found=None
   # Validate each kind according to its provenance contract; personal records require explicit scope context.
   for ident,org,kind,raw,dedup,revision in rows:
    if org!=ORG:raise StateError('ORGANIZATION_MISMATCH')
    if kind in PERSONAL_IDENTITIES and personal is None:raise StateError('UNKNOWN_RECORD_KIND')
    if kind=='personal_owner_scope' and personal is None:raise StateError('UNKNOWN_RECORD_KIND')
    if kind.startswith('trial_') or kind=='mvp_session' or personal is not None and kind in PERSONAL_IDENTITIES or (legacy and kind=='demo_mvp_instance'):
     if sessionless:raise StateError('IDENTITY_IN_BACKUP')
     if kind=='trial_instance' or (legacy and kind=='demo_mvp_instance'):found=json.loads(raw).get('instance_id')
     continue
    if kind not in BUSINESS and not (personal is not None and kind in PERSONAL_BUSINESS|DIRECTORY_BUSINESS):raise StateError('UNKNOWN_RECORD_KIND')
    data=json.loads(raw)
    if kind=='archive_job_run':
     if (not isinstance(data,dict) or set(data)!={'day','archived','skipped','days','finished_at'}
         or type(data.get('day')) is not str or type(data.get('archived')) is not int or data.get('archived')<0
         or type(data.get('skipped')) is not int or data.get('skipped')<0 or type(data.get('days')) is not int
         or not 1<=data.get('days')<=365 or type(data.get('finished_at')) is not str):
      raise StateError('ARCHIVE_JOB_RUN_INVALID')
    elif kind in DIRECTORY_BUSINESS:
     if not isinstance(data,dict) or data.get('source_kind')!='dingtalk_directory' or type(data.get('synthetic')) is not bool:raise StateError('UNSUPPORTED_RECORD_PROVENANCE')
    elif kind in ('admin_member_employment','admin_departure_case'):
     validate_departure(kind,data,dedup)
    elif kind in ADMIN_BUSINESS:
     if (not isinstance(data,dict) or data.get('organization_id')!=personal['organization_id']
         or data.get('owner_scope_sha256')!=personal['owner_scope_sha256']):
      raise StateError('ADMIN_RECORD_SCOPE_INVALID')
     if kind=='admin_access':
      if data.get('actor_id')!='pilot-owner' or type(data.get('enabled')) is not bool:raise StateError('ADMIN_ACCESS_INVALID')
     elif kind=='admin_member_policy':
      if (not isinstance(data.get('member_id'),str) or type(data.get('enabled')) is not bool
          or data.get('role') not in ('employee','viewer') or data.get('view_scope')!='self'
          or data.get('dispatch_scope') not in ('assigned','none')):
       raise StateError('ADMIN_MEMBER_POLICY_INVALID')
     elif kind=='admin_settings':
      if type(data.get('require_approval')) is not bool:raise StateError('ADMIN_SETTINGS_INVALID')
     elif kind=='admin_audit':
      if not isinstance(data.get('action'),str) or not isinstance(data.get('at'),str):raise StateError('ADMIN_AUDIT_INVALID')
     elif kind=='admin_recording_observation':
      if not isinstance(data.get('recording_id'),str) or not isinstance(data.get('state'),str):raise StateError('ADMIN_OBSERVATION_INVALID')
    elif not isinstance(data,dict) or data.get('source_kind')!='demo_mvp' or data.get('synthetic') is not True:raise StateError('UNSUPPORTED_RECORD_PROVENANCE')
    business_records[ident]=(kind,data)
    if kind=='personal_owner_scope':
     owner_scopes+=1
     if data.get('scope_sha256')!=personal['owner_scope_sha256']:raise StateError('PERSONAL_OWNER_SCOPE_MISMATCH')
    if kind==PERSONAL_LEADER_GRANT:
     # Restoring an active leader grant would reuse authorization from another runtime.
     if sessionless and data.get('enabled') is True:raise StateError('ACTIVE_LEADER_GRANT_IN_BACKUP')
     if (dedup in grant_keys or dedup not in (personal['owner_scope_sha256'],personal['owner_scope_sha256']+':peer2') or type(revision) is not int or revision<1
         or not grant_metadata(data)
         or type(data['enabled']) is not bool
         or not isinstance(data['actor_id'],str) or not re.fullmatch(r'pilot-delegate-[a-f0-9]{64}',data['actor_id'])
         or not isinstance(data['name'],str) or not 1<=len(data['name'])<=80
         or not isinstance(data['review_ref'],str) or not re.fullmatch(r'[A-Za-z0-9._:-]{1,100}',data['review_ref'])):
      raise StateError('PERSONAL_LEADER_GRANT_INVALID')
     if data['actor_id'] in grant_actors:raise StateError('PERSONAL_LEADER_GRANT_INVALID')
     grant_keys.add(dedup);grant_actors.add(data['actor_id'])
    counts[kind]+=1
    def walk(v):
     """Collect actor IDs recursively from known identity fields for restore requirements."""
     if isinstance(v,dict):
      for key,item in v.items():
       if key in {'created_by','assignee','author','actor'} and isinstance(item,dict) and isinstance(item.get('id'),str):actors.add(item['id'])
       if key in {'recipient_id','assignee_id','created_by_user_id'} and isinstance(item,str):actors.add(item)
       walk(item)
     elif isinstance(v,list):
      for item in v:walk(item)
    walk(data)
   for ident,(kind,attachment) in business_records.items():
    if kind!='task_attachment':continue
    state=attachment.get('state')
    if state not in ('staged','linked','discarded') or attachment.get('owner_scope_sha256')!=personal['owner_scope_sha256']:
     raise StateError('ATTACHMENT_METADATA_INVALID')
    if state=='linked':
     task_kind,_=business_records.get(attachment.get('task_id'),(None,{}))
     event_kind,event=business_records.get(attachment.get('event_id'),(None,{}))
     if (task_kind!='task' or event_kind!='mvp_notice' or event.get('task_event_record') is not True
         or event.get('task_id')!=attachment['task_id'] or event.get('type')!=attachment.get('event_type')
         or event.get('owner_scope_sha256')!=attachment['owner_scope_sha256']):
      raise StateError('ATTACHMENT_EVENT_INVALID')
    elif sessionless:raise StateError('STAGED_ATTACHMENT_IN_BACKUP')
   if personal is not None and owner_scopes!=1:raise StateError('PERSONAL_OWNER_SCOPE_REQUIRED')
   if any(kind in ATTENTION_BUSINESS for kind,_ in business_records.values()):validate_attention(business_records,personal)
   if any(kind in DIRECTORY_BUSINESS for kind,_ in business_records.values()):validate_directory(business_records,personal,StateError)
   if instance_id is not None and found!=instance_id:raise StateError('INSTANCE_MARKER_MISMATCH')
   if db.execute('PRAGMA foreign_key_check').fetchone():raise StateError('DATABASE_FOREIGN_KEY_FAILED')
   return dict(sorted(counts.items())),sorted(actors)
 except StateError:raise
 except (sqlite3.Error,ValueError,TypeError):raise StateError('INVALID_DATABASE') from None

def copy_online(source,dest,timeout=10):
 """Copy a read-only SQLite source to a new private file with a bounded backup duration."""
 started=time.monotonic()
 def progress(status,remaining,total):
  """Abort the online backup when its elapsed deadline is exceeded."""
  if time.monotonic()-started>timeout:raise StateError('BACKUP_DEADLINE_EXCEEDED')
 dest.touch(mode=0o600,exist_ok=False)
 try:
  with closing(ro_db(source)) as src,closing(sqlite3.connect(dest)) as dst:
   src.backup(dst,pages=64,progress=progress,sleep=.01);dst.commit()
 except StateError:raise
 except sqlite3.Error:raise StateError('BACKUP_DATABASE_FAILED') from None


def _strip_copy(database,*,legacy=False):
 """Remove reusable identities and disable leader grants in the private backup copy only."""
 db=sqlite3.connect(database)
 try:
  # backup() preserves the source WAL journal mode. Normalize only this private
  # copy before deleting identities so its main file is the complete final DB.
  if db.execute('PRAGMA journal_mode=DELETE').fetchone()[0]!='delete':raise StateError('BACKUP_JOURNAL_NORMALIZATION_FAILED')
  personal=sorted(PERSONAL_IDENTITIES) if _PERSONAL_SCOPE.get() is not None else []
  predicate="substr(kind,1,6)='trial_' OR kind='mvp_session'"+(' OR kind IN ('+','.join('?' for _ in personal)+')' if personal else '')+(" OR kind='demo_mvp_instance'" if legacy else '')
  if _PERSONAL_SCOPE.get() is not None:
   predicate+=" OR (kind='task_attachment' AND json_extract(data,'$.state') IN ('staged','discarded'))"
  removed=dict(db.execute('SELECT kind,count(*) FROM records WHERE '+predicate+' GROUP BY kind',personal))
  db.execute('DELETE FROM records WHERE '+predicate,personal)
  if _PERSONAL_SCOPE.get() is not None:
   # Retain the disabled marker so a restore cannot reopen broad assignment.
   db.execute("UPDATE records SET data=json_set(data,'$.enabled',json('false')), version=version+1 "
              "WHERE kind=? AND json_extract(data,'$.enabled')=1",(PERSONAL_LEADER_GRANT,))
  db.execute('PRAGMA user_version=1');db.commit();db.execute('VACUUM');db.commit()
  return removed
 finally:db.close()


def _fsync_file(path):
 """Flush file data using a Windows-compatible writable handle when needed."""
 with open(path,'r+b' if WINDOWS else 'rb') as stream:os.fsync(stream.fileno())


def _fsync_dir(path):
 """Flush directory metadata on platforms that support directory handles."""
 if WINDOWS:return
 descriptor=os.open(path,os.O_RDONLY)
 try:os.fsync(descriptor)
 finally:os.close(descriptor)


def _publish(staging,target):
 """Flush a staged tree and publish it without replacing a preexisting destination."""
 if target.exists():raise StateError('DESTINATION_EXISTS')
 for p in staging.rglob('*'):
  if p.is_file():
   _fsync_file(p)
 _fsync_dir(staging)
 # Reserve the previously absent destination exclusively; never replace an
 # existing directory, even an empty one. Only this new empty reservation is
 # replaced by the complete staged tree. A crash may leave an empty directory.
 if WINDOWS:
  try:target.mkdir(mode=0o700)
  except FileExistsError:raise StateError('DESTINATION_EXISTS') from None
  target.rmdir()
  try:os.rename(staging,target)
  except FileExistsError:raise StateError('DESTINATION_EXISTS') from None
 else:
  target.mkdir(mode=0o700)
  os.rename(staging,target)
 _fsync_dir(target.parent)


def backup(state_dir,output):
 """Acquire state ownership, validate the source and produce a sessionless business backup."""
 root=safe_path(state_dir)
 try:
  with database_owner(root):
   root,state=validate_state(root);source=safe_path(root/'data/trial.sqlite3')
   validate_db(source,instance_id=state['instance_id'])
   return _backup_source(source,output,state,False)
 except ValueError as error:raise StateError(str(error)) from None

def _backup_source(source,output,state,legacy,expected_actors=None):
 """Validate and strip a private snapshot, copy its media and publish backup metadata."""
 target=safe_path(output)
 if target.exists():raise StateError('DESTINATION_EXISTS')
 target.parent.mkdir(parents=True,exist_ok=True)
 staging=Path(tempfile.mkdtemp(prefix='.trial-backup-',dir=target.parent));staging.chmod(0o700)
 started=stamp()
 try:
  dbpath=staging/'business.sqlite3';copy_online(source,dbpath)
  # Validate the snapshot, not just a different-in-time live source.
  validate_db(dbpath,legacy=legacy)
  removed=_strip_copy(dbpath,legacy=legacy)
  counts,actors=validate_db(dbpath,sessionless=True)
  if expected_actors is not None and set(actors)!=set(expected_actors):raise StateError('SNAPSHOT_ACTOR_MAPPING_MISMATCH')
  meta={'format_version':1,'schema_version':1,'app_snapshot_version':1,'source_kind':'local_trial_business_backup','instance_id':state['instance_id'],
        'started_at':started,'completed_at':stamp(),'database':'business.sqlite3','sha256':sha(dbpath),'size':dbpath.stat().st_size,
        'counts':counts,'removed_counts':removed,'required_subject_ids':actors,'sessions_included':False,'accounts_included':False}
  personal=_PERSONAL_SCOPE.get()
  # Personal backups carry the organization and owner scope needed to reject cross-owner restores.
  if personal is not None:meta.update(source_kind='personal_pilot_business_backup',organization_id=personal['organization_id'],owner_scope_sha256=personal['owner_scope_sha256'])
  copy_media(dbpath,source.parent.parent/'media',staging,export_manifest=True)
  private_json(staging/'backup.json',meta);_publish(staging,target)
  return meta
 except Exception:
  # Remove only files inside this tool-created private temporary directory.
  # Never unlink the source, an old destination, or any prior backup.
  for child in staging.iterdir() if staging.exists() else []:
   if child.name in {'business.sqlite3','business.sqlite3-wal','business.sqlite3-shm','business.sqlite3-journal','backup.json'} and not child.is_dir():child.unlink()
  if staging.exists() and not any(staging.iterdir()):staging.rmdir()
  raise

def media_inventory(database):
 """Return bounded validated filenames, sizes and hashes for referenced recording and attachment media."""
 result={}
 with closing(ro_db(database)) as db:
  rows=db.execute("SELECT id,kind,data FROM records WHERE kind='leader_recording' OR (kind='task_attachment' AND json_extract(data,'$.state')='linked')").fetchall()
 # Bound media exports to 1,000 objects, 20 MiB each and 1 GiB in aggregate.
 if len(rows)>1000:raise StateError('MEDIA_COUNT_LIMIT')
 for ident,kind,raw in rows:
  value=json.loads(raw)
  if kind=='leader_recording' and not value.get('sha256'):continue
  digest=value['sha256'];size=value.get('byte_size')
  if not re.fullmatch('[a-f0-9-]{36}',ident) or type(digest) is not str or not re.fullmatch('[a-f0-9]{64}',digest) or type(size) is not int or not 0<size<=20971520:raise StateError('MEDIA_METADATA_INVALID')
  name=ident+'-'+digest+('.attachment' if kind=='task_attachment' else '.audio')
  if kind=='task_attachment' and value.get('storage_name')!=name:raise StateError('MEDIA_METADATA_INVALID')
  result[name]={'sha256':digest,'size':size}
 if sum(v['size'] for v in result.values())>1073741824:raise StateError('MEDIA_TOTAL_LIMIT')
 return result

def check_media(database,folder):
 """Verify every referenced media file against its recorded size and digest."""
 expected=media_inventory(database)
 for name,metadata in expected.items():
  path=safe_path(Path(folder)/name)
  if not path.is_file() or path.stat().st_size!=metadata['size'] or sha(path)!=metadata['sha256']:raise StateError('MEDIA_INTEGRITY_FAILED')
 return expected

def copy_media(database,folder,destination,export_manifest=False):
 """Copy validated referenced media into a private destination and optionally export its manifest."""
 expected=check_media(database,folder)
 if expected:
  target=Path(destination)/'media';target.mkdir(mode=0o700)
  for name in expected:
   dest=target/name;shutil.copyfile(safe_path(Path(folder)/name),dest);dest.chmod(0o600)
   _fsync_file(dest)
  if export_manifest:private_json(Path(destination)/'media.json',{'version':1,'files':expected})

def validate_backup(path):
 """Validate backup metadata, database digest, business records and media before restore."""
 root=safe_path(path);meta=read_json(safe_path(root/'backup.json'))
 personal=_PERSONAL_SCOPE.get();expected_keys=BACKUP_KEYS|({'organization_id','owner_scope_sha256'} if personal is not None else set())
 if (not isinstance(meta,dict) or set(meta)!=expected_keys or any(type(meta.get(k)) is not int or meta[k]!=1 for k in ['format_version','schema_version','app_snapshot_version'])
     or meta['source_kind']!=('personal_pilot_business_backup' if personal is not None else 'local_trial_business_backup') or meta['database']!='business.sqlite3' or meta['sessions_included'] is not False or meta['accounts_included'] is not False):raise StateError('UNSUPPORTED_BACKUP_VERSION')
 if personal is not None and any(meta[k]!=personal[k] for k in ('organization_id','owner_scope_sha256')):raise StateError('PERSONAL_OWNER_SCOPE_MISMATCH')
 database=safe_path(root/'business.sqlite3')
 if not database.is_file() or type(meta['size']) is not int or database.stat().st_size!=meta['size'] or sha(database)!=meta['sha256']:raise StateError('BACKUP_HASH_MISMATCH')
 counts,actors=validate_db(database,sessionless=True)
 if counts!=meta['counts'] or actors!=meta['required_subject_ids']:raise StateError('BACKUP_MANIFEST_MISMATCH')
 expected=check_media(database,root/'media')
 if expected and read_json(safe_path(root/'media.json'))!={'version':1,'files':expected}:raise StateError('MEDIA_MANIFEST_MISMATCH')
 return database,meta

def restore(backup_dir,state_dir):
 """Build a new state instance from a validated backup and require explicit actor restoration."""
 database,meta=validate_backup(backup_dir);target=safe_path(state_dir)
 if target.exists():raise StateError('DESTINATION_EXISTS')
 target.parent.mkdir(parents=True,exist_ok=True)
 staging=Path(tempfile.mkdtemp(prefix='.trial-restore-',dir=target.parent));staging.rmdir()
 state=prepare(staging)
 copy_online(database,staging/'data/trial.sqlite3')
 copy_media(database,Path(backup_dir)/'media',staging)
 with closing(sqlite3.connect(staging/'data/trial.sqlite3')) as db:
  db.execute('INSERT INTO records(id,organization_id,kind,dedup,data,version,created_at) VALUES(?,?,?,?,?,?,?)',(str(uuid4()),ORG,'trial_instance','instance',canonical({'instance_id':state['instance_id']}),1,stamp()));db.commit()
 # A restored instance must explicitly recover actor bindings instead of inheriting live sessions.
 private_json(staging/'config/restore-actors-required.json',{'format_version':1,'required_subject_ids':meta['required_subject_ids']})
 private_json(staging/'config/restore-provenance.json',{'format_version':1,'source_backup_sha256':meta['sha256'],'source_instance_id':meta['instance_id'],'restored_at':stamp()})
 validate_db(staging/'data/trial.sqlite3',instance_id=state['instance_id'])
 _publish(staging,target)
 return state


def import_demo(source_state,output,actor_map):
 """Convert a validated legacy snapshot only when all actor IDs have explicit identity mappings."""
 source=safe_path(source_state);manifest=read_json(safe_path(source/'manifest.json'))
 if (manifest.get('version')!=1 or manifest.get('organization_id')!=ORG or manifest.get('database')!='demo-mvp.db' or manifest.get('local_only') is not True):raise StateError('UNSUPPORTED_LEGACY_STATE')
 dbpath=safe_path(source/'demo-mvp.db');validate_db(dbpath,legacy=True,instance_id=manifest['instance_id'])
 mapping=read_json(safe_path(actor_map))
 _,required=validate_db(dbpath,legacy=True)
 if (not isinstance(mapping,dict) or set(mapping)!={'format_version','actor_map'} or mapping['format_version']!=1 or not isinstance(mapping['actor_map'],dict)
     or set(mapping['actor_map'])!=set(required) or any(k!=v for k,v in mapping['actor_map'].items())):raise StateError('EXPLICIT_STABLE_ACTOR_MAPPING_REQUIRED')
 # v1 intentionally permits only explicit identity mappings. Renaming actor IDs
 # would require coordinated rewrite of nested history and idempotency payloads.
 return _backup_source(dbpath,output,{'instance_id':manifest['instance_id']},True,expected_actors=mapping['actor_map'])


def main():
 """Dispatch explicit state operations and emit a sanitized completion or rejection result."""
 p=argparse.ArgumentParser(description='Explicit sessionless local trial state tools')
 sub=p.add_subparsers(dest='command',required=True)
 a=sub.add_parser('prepare');a.add_argument('--state-dir',required=True)
 a=sub.add_parser('backup');a.add_argument('--state-dir',required=True);a.add_argument('--output',required=True)
 a=sub.add_parser('restore');a.add_argument('--backup',required=True);a.add_argument('--state-dir',required=True)
 a=sub.add_parser('import-demo-snapshot');a.add_argument('--source-state',required=True);a.add_argument('--output',required=True);a.add_argument('--actor-map',required=True)
 args=p.parse_args()
 try:
  if args.command=='prepare':prepare(args.state_dir)
  elif args.command=='backup':backup(args.state_dir,args.output)
  elif args.command=='restore':restore(args.backup,args.state_dir)
  else:import_demo(args.source_state,args.output,args.actor_map)
  print(canonical({'state':'completed','operation':args.command}))
 except (StateError,OSError,sqlite3.Error):
  print(canonical({'state':'failed','code':'STATE_OPERATION_REJECTED','operation':args.command}));raise SystemExit(2) from None
if __name__=='__main__':main()
