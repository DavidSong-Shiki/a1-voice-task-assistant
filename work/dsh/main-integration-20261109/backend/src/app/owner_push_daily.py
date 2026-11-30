"""Owner-only standing authorization, daily quota and persistent global halt.
Called by the push outbox, worker and explicit operator approval operations.
Uses the existing private business ledger and audit format, with Shanghai day boundaries.
No network, scheduler, automatic authorization renewal or application startup hook."""
import hashlib,json
from datetime import datetime,date,timezone,timedelta
from zoneinfo import ZoneInfo
from uuid import UUID,uuid4
from sqlalchemy import select,text
from app import demo_mvp as m
from app.models import Session,Record
from app.service import unpack
from app.personal_policy import authorization_commit
DAY_ZONE=ZoneInfo('Asia/Shanghai')

def push():
 """Import the push module lazily to share its policy, clock and rejection type."""
 from app import owner_push
 return owner_push

def at():
 """Return the push clock's current timezone-aware UTC instant."""
 return push().datetime.now(timezone.utc)
def daily(p):
 """Return whether the policy selects owner daily authorization."""
 return p.get('mode')=='owner_daily'
def key():
 """Return the persistent control deduplication key for the active owner."""
 return 'owner-push-control:'+push().context()[3]
def all_notices(db):
 """Return notice-ledger rows in the application's organization."""
 return db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice'))
def reject(code):
 """Raise the shared definitive push rejection with the supplied code."""
 raise push().Rejected(code)

def decode_policy(p,raw,cfg,ctl,scope):
 """Validate a bound daily policy and derive immutable grant and raw-policy hashes."""
 keys={'version','mode','enabled','worker_enabled','authorization_id','owner_scope_sha256','authorization_generation','authorization_configuration_sha256','agent_id','agent_binding_ref','authorization_ref','authorized_after','expires_at','allowed_events','daily_total_limit','daily_role_limits','min_interval_seconds','max_event_age_seconds','accepted_receiver_delivery','member_receiver_delivery'}
 if not keys-{'accepted_receiver_delivery','member_receiver_delivery'}<=set(p) or set(p)-keys or type(p['version']) is not int or p['version']!=3 or p['mode']!='owner_daily':raise ValueError()
 if any(type(p[k]) is not bool for k in ('enabled','worker_enabled')):raise ValueError()
 if type(p['authorization_id']) is not str or str(UUID(p['authorization_id']))!=p['authorization_id']:raise ValueError()
 if p['owner_scope_sha256']!=scope or p['authorization_generation']!=ctl['generation'] or p['authorization_configuration_sha256']!=ctl['configuration_sha256']:raise ValueError()
 if type(p['agent_id']) is not int or not 0<p['agent_id']<2**63:raise ValueError()
 for k in ('agent_binding_ref','authorization_ref'):
  if type(p[k]) is not str or not 1<=len(p[k])<=160 or any(ord(c)<32 for c in p[k]):raise ValueError()
 if type(p['allowed_events']) is not list or not p['allowed_events'] or len(set(p['allowed_events']))!=len(p['allowed_events']) or not set(p['allowed_events'])<=set(push().EVENT_ROLES):raise ValueError()
 if type(p['daily_total_limit']) is not int or p['daily_total_limit'] not in (10,50,1000) or type(p['daily_role_limits']) is not dict or set(p['daily_role_limits'])!={'leader','employee'} or any(type(v) is not int or v!=(5 if p['daily_total_limit']==10 else p['daily_total_limit']) for v in p['daily_role_limits'].values()):raise ValueError()
 for k,lo,hi in (('min_interval_seconds',1,3600),('max_event_age_seconds',30,900)):
  if type(p[k]) is not int or not lo<=p[k]<=hi:raise ValueError()
 start=datetime.fromisoformat(p['authorized_after'])
 if start.tzinfo is None or start>at():raise ValueError()
 if p['expires_at'] is not None:
  end=datetime.fromisoformat(p['expires_at'])
  if end.tzinfo is None or end<=at() or end<=start:raise ValueError()
 # Operational switches do not alter the immutable allowance approval hash.
 settings={k:v for k,v in p.items() if k not in ('enabled','worker_enabled','accepted_receiver_delivery','member_receiver_delivery')}
 return {**p,'grant_id':p['authorization_id'],'per_role_limit':p['daily_role_limits'],'policy_sha256':hashlib.sha256(raw).hexdigest(),'grant_settings_sha256':hashlib.sha256(m.canonical(settings).encode()).hexdigest(),'code':None if p['enabled'] else 'SWITCH_DISABLED'}

def control(db,*,required=False):
 """Load validated owner control, refusing to treat a lost ledger as new approval."""
 owner=push().context()[3];identifier=key()
 row=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice',Record.dedup==identifier))
 if row:
  v=unpack(row)
  if v.get('record_type')!='owner_daily_control' or not v.get('owner_push_grant') or v.get('owner_stable_id')!=owner or type(v.get('global_halted')) is not bool or type(v.get('daily_enabled')) is not bool:reject('OWNER_CONTROL_INVALID')
  try:
   if v.get('last_day') is not None:date.fromisoformat(v['last_day'])
   for field in ('last_observed_at','last_claim_at','approved_at','activated_at'):
    if v.get(field) is not None and datetime.fromisoformat(v[field]).tzinfo is None:raise ValueError()
  except (ValueError,TypeError):reject('OWNER_CONTROL_INVALID')
  if v['daily_enabled']:
   try:
    if type(v.get('activation_id')) is not str or str(UUID(v['activation_id']))!=v['activation_id'] or datetime.fromisoformat(v['activated_at']).tzinfo is None:raise ValueError()
   except (ValueError,TypeError,KeyError):reject('OWNER_CONTROL_INVALID')
  return row,v
 # A lost control is never a fresh approval or a zero allowance.
 for r in all_notices(db):
  v=unpack(r)
  if v.get('record_type')=='owner_daily_quota' and v.get('owner_stable_id')==owner:reject('OWNER_CONTROL_MISSING')
 for r in db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='audit')):
  v=unpack(r)
  if v.get('event') in ('owner_daily_approved','owner_push_global_halted_unknown') and v.get('resource_id')==identifier:reject('OWNER_CONTROL_MISSING')
 if required:reject('DAILY_APPROVAL_REQUIRED')
 return None,None

def legacy_unknown(db):
 """Detect unresolved owner attempts or halted grants in older ledger records."""
 _,_,scope,owner=push().context();grant_ids=set();grants=[]
 for r in all_notices(db):
  v=unpack(r)
  if v.get('owner_push_outbox') and v.get('recipient_stable_id')==owner:
   grant_ids.update(a.get('grant_id') for a in v.get('attempt_history',[]) if a.get('grant_id'))
   if v.get('state')=='unknown':return True
  if v.get('owner_push_grant') and v.get('halted_unknown') is True:grants.append(v)
 return any(v.get('owner_scope_sha256')==scope or v.get('grant_id') in grant_ids for v in grants)

def assert_owner_not_halted(db):
 """Reject sending when either current control or historical evidence records a halt."""
 _,v=control(db)
 if v and v['global_halted'] or legacy_unknown(db):reject('OWNER_GLOBAL_HALTED_UNKNOWN')

def blank_control():
 """Build disabled, unapproved owner control without granting send allowance."""
 return {'owner_push_grant':True,'record_type':'owner_daily_control','owner_stable_id':push().context()[3],'global_halted':False,'daily_enabled':False,'authorization_id':None,'settings_sha256':None,'activation_id':None,'activated_at':None,'last_day':None,'last_claim_at':None,'last_observed_at':None}

def halt_owner(db,outbox,identifier,reason):
 """Persist an irreversible unknown-result halt without resetting counters."""
 if outbox.get('recipient_stable_id')!=push().context()[3]:reject('UNKNOWN_OWNER_SCOPE_MISMATCH')
 row,v=control(db)
 if row is None:v=blank_control()
 if not v['global_halted']:
  v.update(global_halted=True,daily_enabled=False,halted_at=at().isoformat(),halt_reason=reason,halt_outbox_id=identifier)
  if row:m._cas(db,row,row.version,v)
  else:row=m._new(db,'mvp_notice',v,key())
  m._audit(db,'owner_push_global_halted_unknown',{'id':'pilot-owner','role':'leader','name':'本人通知'},key(),{'outbox_id':identifier,'reason':reason,'allowance_preserved':True})

def short_mode_allowed(db):
 """Reject short-window operations after daily authorization has been established."""
 _,v=control(db)
 if v and v.get('authorization_id'):reject('OWNER_DAILY_MODE_REQUIRED')

def seed_today(db):
 # Initial migration only: verified existing attempts consume today's allowance.
 """Seed Shanghai-day counters from deduplicated, validated historical attempts."""
 _,_,scope,owner=push().context();current=at();day=current.astimezone(DAY_ZONE).date().isoformat();seen={};grant_counts={};grants=[];last=None
 for row in all_notices(db):
  v=unpack(row)
  if v.get('owner_push_grant') and v.get('grant_id') and v.get('owner_scope_sha256')==scope:grants.append(v)
  if not v.get('owner_push_outbox') or v.get('recipient_stable_id')!=owner:continue
  for attempt in v.get('attempt_history',[]):
   claim=attempt.get('claim');role=attempt.get('role') or (v.get('roles',[None])[0] if len(v.get('roles',[]))==1 else None)
   try:
    instant=datetime.fromisoformat(attempt.get('reserved_at') or attempt['at'])
    if type(claim) is not str or not claim or role not in ('employee','leader') or instant.tzinfo is None or instant>current:raise ValueError()
   except (ValueError,TypeError,KeyError):reject('DAILY_HISTORY_REVIEW_REQUIRED')
   signature=(role,instant.isoformat(),attempt.get('grant_id'))
   if claim in seen:
    if seen[claim]!=signature:reject('DAILY_HISTORY_CONFLICT')
    continue
   seen[claim]=signature
   if attempt.get('grant_id'):grant_counts[attempt['grant_id']]=grant_counts.get(attempt['grant_id'],0)+1
   if last is None or instant>last:last=instant
 for v in grants:
  if type(v.get('used_total')) is not int or v['used_total']!=grant_counts.get(v['grant_id'],0):reject('DAILY_HISTORY_INCOMPLETE')
 counts={'employee':0,'leader':0}
 for role,instant,_ in seen.values():
  if datetime.fromisoformat(instant).astimezone(DAY_ZONE).date().isoformat()==day:counts[role]+=1
 value={'owner_push_grant':True,'record_type':'owner_daily_quota','owner_stable_id':owner,'day':day,'timezone':'Asia/Shanghai','used_total':sum(counts.values()),'used_by_role':counts,'migration_seed':True}
 if db.scalar(select(Record.id).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice',Record.dedup==key()+':day:'+day)):reject('DAILY_CONTROL_HISTORY_INCONSISTENT')
 m._new(db,'mvp_notice',value,key()+':day:'+day)
 return day,last.isoformat() if last else None

def approved(db,p):
 """Return control only when its approval matches the current authorization and settings."""
 row,v=control(db,required=True)
 if v.get('authorization_id')!=p['authorization_id'] or v.get('settings_sha256')!=p['grant_settings_sha256']:reject('DAILY_AUTHORIZATION_APPROVAL_REQUIRED')
 return row,v

def _commit(db,p):
 """Commit only while the authorization gate confirms the exact policy is unchanged."""
 with authorization_commit(m.settings.state_dir):
  if push().policy()[2].get('policy_sha256')!=p['policy_sha256']:reject('DAILY_POLICY_CHANGED')
  db.commit()

def approve():
 """Approve changed daily settings under the sender lock without resetting history or enabling sends."""
 from app.owner_push_lock import sender_lock
 from app.owner_push_worker import pending_ids
 _,_,p=push().policy()
 if not daily(p):reject('DAILY_POLICY_REQUIRED')
 with sender_lock() as lease:
  for identifier,version in pending_ids():push().recover_sending(identifier,version,_lease=lease)
  with Session() as db:
   db.execute(text('BEGIN IMMEDIATE'));assert_owner_not_halted(db);row,v=control(db)
   if v and v.get('authorization_id')==p['authorization_id'] and v.get('settings_sha256')==p['grant_settings_sha256']:
    return {'state':'already_approved','activation_id':v.get('activation_id'),'daily_enabled':v['daily_enabled']}
   if row is None:v=blank_control()
   if not v.get('authorization_id'):
    v['last_day'],v['last_claim_at']=seed_today(db);v['last_observed_at']=at().isoformat()
   v.update(authorization_id=p['authorization_id'],settings_sha256=p['grant_settings_sha256'],approved_at=at().isoformat(),daily_enabled=False)
   if row:m._cas(db,row,row.version,v)
   else:row=m._new(db,'mvp_notice',v,key())
   m._audit(db,'owner_daily_approved',{'id':'pilot-owner','role':'leader','name':'本人通知'},key(),{'authorization_id':p['authorization_id'],'daily_total_limit':p['daily_total_limit'],'daily_role_limits':p['daily_role_limits'],'counters_and_halt_preserved':True})
   _commit(db,p);return {'state':'approved_disabled','daily_enabled':False}

def enable():
 """Enable an approved daily policy with a fresh activation ID and unchanged allowance."""
 _,_,p=push().policy()
 if not daily(p) or not p['enabled'] or not p['worker_enabled']:reject('DAILY_SWITCH_DISABLED')
 with Session() as db:
  db.execute(text('BEGIN IMMEDIATE'));assert_owner_not_halted(db);row,v=approved(db,p)
  if v['daily_enabled']:return {'state':'already_enabled','activation_id':v['activation_id'],'activated_at':v['activated_at']}
  _clock(v);v.update(daily_enabled=True,activation_id=str(uuid4()),activated_at=at().isoformat(),last_observed_at=at().isoformat())
  m._cas(db,row,row.version,v);m._audit(db,'owner_daily_enabled',{'id':'pilot-owner','role':'leader','name':'本人通知'},key(),{'activation_id':v['activation_id'],'activated_at':v['activated_at'],'allowance_preserved':True});_commit(db,p)
  return {'state':'enabled','activation_id':v['activation_id'],'activated_at':v['activated_at']}

def disable(reason='OPERATOR_DISABLED'):
 """Disable daily sending while retaining its activation history and consumed quota."""
 with Session() as db:
  db.execute(text('BEGIN IMMEDIATE'));row,v=control(db)
  if row is None:return {'state':'disabled','control_initialized':False}
  if v['daily_enabled']:
   v.update(daily_enabled=False,disabled_at=at().isoformat());m._cas(db,row,row.version,v)
   m._audit(db,'owner_daily_disabled',{'id':'pilot-owner','role':'leader','name':'本人通知'},key(),{'reason':reason,'allowance_preserved':True});db.commit()
  return {'state':'disabled','activation_id':v.get('activation_id')}

def observe_switches(p):
 """Persist disabled control when policy or worker switches no longer permit daily mode."""
 if not daily(p) or not p['enabled'] or not p.get('worker_enabled'):disable('POLICY_SWITCH_DISABLED')

def activation_snapshot(db):
 """Return the currently approved active enable period, or None if unavailable."""
 _,_,p=push().policy()
 if not daily(p) or not p['enabled'] or not p['worker_enabled']:return None
 try:
  assert_owner_not_halted(db);_,v=approved(db,p)
  return v['activation_id'] if v['daily_enabled'] else None
 except push().Rejected:return None

def eligible_event(db,p,outbox,event):
 """Require the event and outbox to belong to the current daily enable period."""
 assert_owner_not_halted(db);_,v=approved(db,p)
 if not v['daily_enabled']:reject('DAILY_DISABLED')
 if not outbox.get('daily_activation_id') or outbox['daily_activation_id']!=v.get('activation_id'):reject('EVENT_NOT_IN_ACTIVE_ENABLE_PERIOD')
 if datetime.fromisoformat(event['occurred_at'])<max(datetime.fromisoformat(p['authorized_after']),datetime.fromisoformat(v['approved_at']),datetime.fromisoformat(v['activated_at'])):reject('EVENT_BEFORE_DAILY_ENABLE')
 _clock(v)

def _clock(v,instant=None):
 """Reject UTC or Shanghai-day clock regression against persisted observations."""
 current=instant or at()
 if v.get('last_observed_at') and current<datetime.fromisoformat(v['last_observed_at']):reject('OWNER_DAILY_CLOCK_REGRESSION')
 if v.get('last_day') and current.astimezone(DAY_ZONE).date().isoformat()<v['last_day']:reject('OWNER_DAILY_CLOCK_REGRESSION')

def quota(db,p,role,*,instant=None):
 """Return validated daily counters and control after checking limits and send spacing."""
 assert_owner_not_halted(db);control_row,v=approved(db,p)
 if not v['daily_enabled']:reject('DAILY_DISABLED')
 current=instant or at();_clock(v,current);day=current.astimezone(DAY_ZONE).date().isoformat();identifier=key()+':day:'+day
 row=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice',Record.dedup==identifier))
 if row:
  q=unpack(row)
  if q.get('record_type')!='owner_daily_quota' or q.get('owner_stable_id')!=v['owner_stable_id'] or q.get('day')!=day or type(q.get('used_total')) is not int or q['used_total']<0 or type(q.get('used_by_role')) is not dict or set(q['used_by_role'])!={'employee','leader'} or any(type(n) is not int or n<0 for n in q['used_by_role'].values()) or sum(q['used_by_role'].values())!=q['used_total']:reject('DAILY_QUOTA_INVALID')
 else:
  # A missing already-observed day is ledger loss, not a fresh zero allowance.
  if v.get('last_day') and v['last_day']>=day:reject('DAILY_QUOTA_MISSING')
  q={'owner_push_grant':True,'record_type':'owner_daily_quota','owner_stable_id':v['owner_stable_id'],'day':day,'timezone':'Asia/Shanghai','used_total':0,'used_by_role':{'employee':0,'leader':0}}
 if q['used_total']>=p['daily_total_limit'] or q['used_by_role'][role]>=p['daily_role_limits'][role]:reject('OWNER_DAILY_LIMIT_REACHED')
 if v.get('last_claim_at') and current-datetime.fromisoformat(v['last_claim_at'])<timedelta(seconds=p['min_interval_seconds']):reject('SEND_INTERVAL_NOT_REACHED')
 return control_row,v,row,q,identifier

def consume(db,p,role):
 """Persist one role's daily attempt and clock observations in the caller's transaction."""
 # Quota and control advance together inside the sender's claim transaction.
 current=at();c,v,row,q,identifier=quota(db,p,role,instant=current);q['used_total']+=1;q['used_by_role'][role]+=1
 if row:m._cas(db,row,row.version,q)
 else:m._new(db,'mvp_notice',q,identifier)
 v.update(last_day=q['day'],last_claim_at=current.isoformat(),last_observed_at=current.isoformat());m._cas(db,c,c.version,v)
 return {'mode':'owner_daily','daily_day':q['day'],'reserved_at':current.isoformat()}

def summary(db,p):
 """Project daily control, counters and blocking reasons without granting allowance."""
 result={'enabled':False,'global_halted':False,'timezone':'Asia/Shanghai'}
 try:
  _,v=control(db)
  result={'global_halted':bool(v and v['global_halted']),'enabled':bool(v and v['daily_enabled']),'activation_id':v.get('activation_id') if v else None,'activated_at':v.get('activated_at') if v else None,'timezone':'Asia/Shanghai'}
  try:assert_owner_not_halted(db)
  except push().Rejected as e:
   result['blocked_code']=str(e)
   if str(e)=='OWNER_GLOBAL_HALTED_UNKNOWN':result['global_halted']=True
  if not daily(p):return result
  _,v=approved(db,p);_clock(v)
  day=at().astimezone(DAY_ZONE).date().isoformat();r=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice',Record.dedup==key()+':day:'+day))
  if not r and v.get('last_day') and v['last_day']>=day:reject('DAILY_QUOTA_MISSING')
  q=unpack(r) if r else {'used_total':0,'used_by_role':{'employee':0,'leader':0}}
  if type(q.get('used_total')) is not int or q['used_total']<0 or type(q.get('used_by_role')) is not dict or set(q['used_by_role'])!={'employee','leader'} or any(type(n) is not int or n<0 for n in q['used_by_role'].values()) or sum(q['used_by_role'].values())!=q['used_total']:reject('DAILY_QUOTA_INVALID')
  result.update(day=day,ledger_initialized=r is not None,limit_total=p['daily_total_limit'],limit_by_role=p['daily_role_limits'],used_total=q['used_total'],used_by_role=q['used_by_role'])
  try:assert_owner_not_halted(db)
  except push().Rejected as e:result['blocked_code']=str(e)
  return result
 except push().Rejected as e:
  result.update(enabled=False,blocked_code=str(e))
  if str(e)=='OWNER_GLOBAL_HALTED_UNKNOWN':result['global_halted']=True
  elif str(e) in ('OWNER_CONTROL_MISSING','OWNER_CONTROL_INVALID'):result['global_halted']=None
  return result


def claim_fields(p):
 """Return mode and Shanghai-day metadata for a persisted send attempt."""
 return {'mode':p.get('mode','short_window'),'daily_day':at().astimezone(DAY_ZONE).date().isoformat() if daily(p) else None}
