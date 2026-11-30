"""Owner-bound asynchronous DingTalk outbox used by task events and the sender worker.
Validate current policy, identity, directory, channel and quota before sending.
Unknown results halt further sends; startup never launches a worker or sends notices."""
import hashlib,json,re
from unicodedata import category
from datetime import datetime,timezone,timedelta
import httpx
from sqlalchemy import select,text
from app import demo_mvp as m
from app.models import Record,Session,now
from app.service import unpack
from app.personal_policy import private_bytes,decode,authorization_commit

OTHER_EMPLOYEE_DELIVERY_ENABLED=False
EVENT_ROLES={'member_departed':'leader','assignment':'employee','instruction':'employee','returned':'employee','accepted':'employee','acknowledged':'leader','progress':'leader','submitted':'leader'}
BRIEF={'member_departed':'员工离职待处理','assignment':'新任务待接收','instruction':'任务指令有更新','returned':'任务已退回补充','accepted':'任务已验收完成','acknowledged':'任务已接收','progress':'任务进度有更新','submitted':'成果待验收'}
TASK_MESSAGE_EVENTS={'reminder','supplemental_instruction'}
EVENT_ROLES.update(dict.fromkeys(TASK_MESSAGE_EVENTS,'employee'))
BRIEF.update({'reminder':'领导催办','supplemental_instruction':'领导补充指令'})
class PushError(ValueError):"""Represent a transport or receipt failure whose outcome may be uncertain.""";pass
class Rejected(PushError):"""Represent a definitive rejection that proves no message was sent.""";pass # Definitive no-send failure only, never a transport ambiguity.

def context():
 """Return the active task-event configuration, authorization, scope and owner."""
 from app.task_events import context
 return context()

def policy():
 """Load and validate the private push policy, returning a disabled policy on failure."""
 cfg,ctl,scope,owner=context();path=m.settings.state_dir/'config/owner-push-policy.json'
 if not path.exists():return cfg,ctl,{'enabled':False,'code':'NOT_CONFIGURED'}
 try:
  from uuid import UUID
  raw=private_bytes(path);p=decode(raw)
  if p.get('version')==3:
   from app.owner_push_daily import decode_policy
   return cfg,ctl,decode_policy(p,raw,cfg,ctl,scope)
  keys={'version','enabled','worker_enabled','grant_id','owner_scope_sha256','authorization_generation','authorization_configuration_sha256','agent_id','agent_binding_ref','authorization_ref','authorized_after','expires_at','allowed_events','max_attempts','per_role_limit','min_interval_seconds','max_event_age_seconds','accepted_receiver_delivery','member_receiver_delivery'}
  if not keys-{'accepted_receiver_delivery','member_receiver_delivery'}<=set(p) or set(p)-keys or type(p['version']) is not int or p['version']!=2 or any(type(p[k]) is not bool for k in ('enabled','worker_enabled')) or type(p['agent_id']) is not int or not 0<p['agent_id']<2**63:raise ValueError()
  if type(p['grant_id']) is not str or str(UUID(p['grant_id']))!=p['grant_id']:raise ValueError()
  if p['owner_scope_sha256']!=scope or p['authorization_generation']!=ctl['generation'] or p['authorization_configuration_sha256']!=ctl['configuration_sha256']:raise ValueError()
  for k in ('agent_binding_ref','authorization_ref'):
   if type(p[k]) is not str or not 1<=len(p[k])<=160 or any(ord(c)<32 for c in p[k]):raise ValueError()
  if type(p['allowed_events']) is not list or not p['allowed_events'] or len(set(p['allowed_events']))!=len(p['allowed_events']) or not set(p['allowed_events'])<=(set(EVENT_ROLES)-TASK_MESSAGE_EVENTS):raise ValueError()
  if type(p['per_role_limit']) is not dict or set(p['per_role_limit'])!={'leader','employee'}:raise ValueError()
  if any(type(n) is not int or not 0<=n<=5 for n in p['per_role_limit'].values()):raise ValueError()
  for k,lo,hi in (('max_attempts',1,10),('min_interval_seconds',30,3600),('max_event_age_seconds',30,300)):
   if type(p[k]) is not int or not lo<=p[k]<=hi:raise ValueError()
  start=datetime.fromisoformat(p['authorized_after']);end=datetime.fromisoformat(p['expires_at']);at=datetime.now(timezone.utc)
  if not timedelta(0)<end-start<=timedelta(hours=4) or not start<=at<end:raise ValueError()
  # Switches may change without creating a new grant; allowance settings may not.
  settings={k:v for k,v in p.items() if k not in ('enabled','worker_enabled','accepted_receiver_delivery','member_receiver_delivery')}
  return cfg,ctl,{**p,'policy_sha256':hashlib.sha256(raw).hexdigest(),'grant_settings_sha256':hashlib.sha256(m.canonical(settings).encode()).hexdigest(),'code':None if p['enabled'] else 'SWITCH_DISABLED'}
 except (ValueError,KeyError,TypeError,OSError):return cfg,ctl,{'enabled':False,'mode':'owner_daily' if isinstance(locals().get('p'),dict) and p.get('mode')=='owner_daily' else 'short_window','code':'POLICY_INVALID_OR_EXPIRED'}

def accepted_receiver_enabled(p):
 """Return whether explicit completion delivery to assignees is enabled."""
 return p.get('accepted_receiver_delivery') is True

def member_receiver_enabled(p):
 """Return whether the ordinary-member delivery switch is explicitly enabled."""
 return p.get('member_receiver_delivery') is True

def member_receiver_identity(cfg,task,role):
 """Return the role-specific member identity only with the required task evidence."""
 assignee=task.get('assignee') or {};creator=(task.get('created_by') or {}).get('id')
 if task.get('two_person_actor') or task.get('trial_pair'):return None
 if role=='employee':
  identifier=assignee.get('id')
  if assignee.get('identity_evidence')!='dingtalk_readonly' or assignee.get('identity_organization_id')!=cfg['organization_id']:return None
 else:
  identifier=creator
  if not isinstance(identifier,str) or not identifier.startswith('dt-user-'):return None
 return identifier

def member_receiver_target(db,cfg,task,role):
 """Enqueue-time check for an ordinary member receiver (switch is checked by caller)."""
 identifier=member_receiver_identity(cfg,task,role)
 if not identifier:return None
 from app.enterprise_directory import current,stable_id
 from app.directory_provider import DirectoryError
 from app.admin_center import login_allowed
 try:
  _,_,_,snapshot=current(db,require_fresh=False);person=snapshot['payload']['employees'][identifier];native=person['source_user_id']
  if snapshot['synthetic'] or person['availability']!='present' or stable_id('user',cfg['organization_id'],native)!=identifier:return None
 except (DirectoryError,ValueError,KeyError,TypeError):return None
 if not login_allowed(db,identifier):return None
 return identifier

def accepted_receiver_identity(cfg,task):
 """Return the assignee stable id only when its own identity evidence is verified."""
 assignee=task.get('assignee') or {};identifier=assignee.get('id')
 if task.get('two_person_actor') or task.get('trial_pair'):return None
 if assignee.get('identity_evidence')!='dingtalk_readonly' or assignee.get('identity_organization_id')!=cfg['organization_id']:return None
 return identifier if isinstance(identifier,str) and identifier else None

def accepted_receiver_target(db,cfg,task):
 """Enqueue-time check: verified identity plus a current, non-synthetic directory person."""
 identifier=accepted_receiver_identity(cfg,task)
 if not identifier:return None
 from app.enterprise_directory import current,stable_id
 from app.directory_provider import DirectoryError
 try:
  _,_,_,snapshot=current(db,require_fresh=False);person=snapshot['payload']['employees'][identifier];native=person['source_user_id']
  if snapshot['synthetic'] or person['availability']!='present' or stable_id('user',cfg['organization_id'],native)!=identifier:return None
 except (DirectoryError,ValueError,KeyError,TypeError):return None
 return identifier

def reject_receiver_outbox(db,row,code='RECEIVER_DELIVERY_DISABLED'):
 """Definitive no-send settlement for a queued receiver item after the switch is off."""
 v=unpack(row)
 if v.get('state')!='pending' or v.get('recipient_stable_id')==context()[3]:return False
 v.update(state='failed',blocked_code=code,settled_at=now())
 m._cas(db,row,row.version,v)
 m._audit(db,'owner_push_receiver_rejected',{'id':'pilot-owner','role':'leader','name':'本人通知'},row.id,{'claim':v.get('claim'),'channel':v.get('notice_channel'),'code':code})
 db.commit()
 return True

def role_enabled(p,role):
 """Return whether the policy enables at least one event and allowance for this role."""
 return p['enabled'] and p['per_role_limit'][role]>0 and any(EVENT_ROLES[k]==role for k in p['allowed_events'])

def effective_role_enabled(p,role,db=None):
 """Check role switches against the persistent daily or short-window control."""
 if not role_enabled(p,role):return False
 if p.get('mode')!='owner_daily':
  from app.owner_push_daily import short_mode_allowed
  if db is None:
   with Session() as current:return effective_role_enabled(p,role,current)
  try:short_mode_allowed(db);return True
  except Rejected:return False
 from app.owner_push_daily import summary
 if db is None:
  with Session() as current:return effective_role_enabled(p,role,current)
 state=summary(db,p)
 return state.get('enabled') is True and state.get('global_halted') is False and not state.get('blocked_code')

def enqueue(db,event,roles,owner,ctl):
 """Reuse or create an event-and-recipient outbox entry with current activation and channel."""
 # One event-recipient pair has one outbox entry even when enqueue is repeated.
 v=unpack(event);key='owner-push:'+hashlib.sha256(m.canonical([v['owner_scope_sha256'],event.id,owner]).encode()).hexdigest()
 existing=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice',Record.dedup==key))
 if existing:return existing
 from app.owner_push_daily import activation_snapshot
 activation=activation_snapshot(db)
 from app.owner_robot import selection
 channel,channel_epoch,_=selection(db)
 return m._new(db,'mvp_notice',{'daily_activation_id':activation,'notice_channel_epoch':channel_epoch,'notice_channel':channel,'owner_push_outbox':True,'owner_scope_sha256':v['owner_scope_sha256'],'authorization_generation':ctl['generation'],'authorization_configuration_sha256':ctl['configuration_sha256'],'event_id':event.id,'task_id':v['task_id'],'recipient_stable_id':owner,'roles':sorted(set(roles)),'owner_role_pilot_version':2,'event_type':v['type'],'state':'pending','blocked_code':None,'provider_task_id':None,'delivery_state':'unverified','attempts':0,'created_at':now(),'claim':None,'attempt_history':[]},key)

def rows(db,role,*,enforce_limit=True,recipient=None):
 """Return scoped outbox rows for a recipient and role, optionally enforcing a size bound."""
 _,_,scope,owner=context()
 result=[r for r in db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice')) if (v:=unpack(r)).get('owner_push_outbox') is True and v.get('owner_scope_sha256')==scope and v.get('recipient_stable_id')==(recipient or owner) and role in v.get('roles',[])]
 if enforce_limit and len(result)>2000:m.fail('PUSH_RECEIPT_SET_TOO_LARGE',503)
 return result

def projection(db,row,role):
 """Return the displayed state and rejection code without consuming send quota."""
 v=unpack(row);state=v['state'];code=v.get('blocked_code')
 if state=='pending':
  try:
   _,_,grant,event=eligible(db,row);reserve_quota(db,grant,event['recipient_role'],cache=True)
  except Rejected as error:state='blocked';code=str(error)
 return state,code

def status(db,role,*,recipient=None,actor_binding=None):
 """Build recipient-scoped counts, policy switches and worker status for the workbench."""
 from app.task_events import binding
 _,_,p=policy();counts={s:0 for s in ('pending','blocked','sending','accepted','unknown','failed')}
 for r in rows(db,role,enforce_limit=False,recipient=recipient):
  state,_=projection(db,r,role);counts[state]=counts.get(state,0)+1
 from app.owner_push_worker import status as worker_status
 from app.owner_push_daily import summary
 return {'mode':p.get('mode','short_window'),'daily':None if recipient else summary(db,p),'worker':None if recipient else worker_status(db),'contract_version':'owner-push.v2','scope':'self','role':role,'owner_only':True,'actor_binding_sha256':actor_binding or binding(),**({'audience':'verified_pair_self'} if recipient else {}),'leader_push_enabled':effective_role_enabled(p,'leader',db),'owner_employee_push_enabled':effective_role_enabled(p,'employee',db),'other_employee_delivery_enabled':False,'accepted_receiver_delivery_enabled':accepted_receiver_enabled(p),'member_receiver_delivery_enabled':member_receiver_enabled(p),'transport_status':'configured_not_verified' if p['enabled'] else 'not_configured','blocked_code':p.get('code'),'delivery_semantics':'platform_accepted_not_delivery','counts':counts}

def receipts(db,role,*,recipient=None):
 """Return safe receipt summaries for the selected role and recipient."""
 items=[]
 for row in rows(db,role,recipient=recipient):
  v=unpack(row);state,code=projection(db,row,role)
  items.append({'id':row.id,'version':row.version,'event_id':v['event_id'],'task_id':v['task_id'],'role':v['roles'][0] if len(v['roles'])==1 else 'invalid','event_type':v.get('event_type'),'state':state,'blocked_code':code,'channel':v.get('provider_channel',v.get('notice_channel','work_notice')),'provider_task_id':v['provider_task_id'] if v.get('provider_channel')!='robot_dm' else None,'delivery_state':v['delivery_state'],'attempts':v['attempts']})
 return {'items':items,'complete':True,'total':len(items)}

def eligible(db,row,*,for_send=True):
 """Validate the outbox and current authority; return configuration, policy and event."""
 cfg,ctl,p=policy();_,_,scope,owner=context();v=unpack(row) if row else {}
 if not row or row.organization_id!=m.ORG or v.get('owner_push_outbox') is not True or v.get('owner_scope_sha256')!=scope:raise Rejected('OWNER_SCOPE_MISMATCH')
 if v.get('owner_role_pilot_version')!=2:raise Rejected('OLD_OUTBOX_NO_BACKFILL')
 if not p['enabled']:raise Rejected(p.get('code') or 'PUSH_DISABLED')
 if v['authorization_generation']!=ctl['generation'] or v['authorization_configuration_sha256']!=ctl['configuration_sha256']:raise Rejected('AUTHORIZATION_CHANGED')
 event=db.get(Record,v['event_id']);ev=unpack(event) if event else {};task=db.get(Record,v['task_id']);tv=unpack(task) if task else {}
 role=EVENT_ROLES.get(ev.get('type'))
 if not event or event.organization_id!=m.ORG or not ev.get('task_event_record') or ev.get('task_id')!=v['task_id'] or ev.get('owner_scope_sha256')!=scope or v.get('roles')!=[role] or ev.get('recipient_role')!=role:raise Rejected('EVENT_SCOPE_MISMATCH')
 if ev.get('authorization_generation')!=ctl['generation'] or ev.get('authorization_configuration_sha256')!=ctl['configuration_sha256']:raise Rejected('EVENT_AUTHORIZATION_CHANGED')
 if not task or task.organization_id!=m.ORG or task.kind!=ev.get('resource_kind','task') or task.kind not in ('task','task_request') or tv.get('source_kind')!=m.SOURCE or tv.get('acceptance_run_id'):raise Rejected('TASK_SCOPE_MISMATCH')
 from app.task_events import route
 departure=None
 if ev.get('type')=='member_departed':
  from app import member_departure as departure_module, member_employment
  case=db.get(Record,ev.get('case_id')) if ev.get('case_id') else None
  departure=unpack(case) if case else {}
  if (not case or case.organization_id!=m.ORG or case.kind!=departure_module.KIND
      or departure.get('task_id')!=task.id or departure.get('episode_id')!=ev.get('episode_id')):raise Rejected('EVENT_SCOPE_MISMATCH')
  if departure.get('status')!='pending':raise Rejected('CASE_REVOKED' if departure.get('status')=='revoked' else 'CASE_RESOLVED')
  employment=member_employment.employment_row(db,departure.get('departed_member_id'))
  employment_value=unpack(employment) if employment else {}
  if employment_value.get('episode_id')!=departure.get('episode_id') or employment_value.get('status') not in ('departed','return_pending'):raise Rejected('CASE_REVOKED')
  if tv.get('status') in m.ARCHIVED_STATUSES:raise Rejected('TASK_NOT_ACTIVE')
 inbox,target,revisions=route(db,cfg,owner,tv,role,departure_case=departure)
 delivery=target
 if departure is not None:
  from app.admin_center import login_allowed
  if not inbox or ev.get('recipient_id')!=inbox or v.get('recipient_stable_id')!=target or ev.get('owner_recipient_eligible') is not True:raise Rejected('TASK_SCOPE_MISMATCH')
  if target!=owner and (not member_receiver_enabled(p) or not login_allowed(db,target)):raise Rejected('RECEIVER_DELIVERY_DISABLED')
 elif target:
  if ev.get('owner_recipient_eligible') is not True or v.get('recipient_stable_id')!=target or ev.get('recipient_id')!=inbox:
   raise Rejected('TASK_SCOPE_MISMATCH')
  if tv.get('two_person_actor') or tv.get('trial_pair'):
   expected=ev.get('trial_grant_versions')
   if expected is None and tv.get('two_person_actor') and type(ev.get('delegate_grant_version')) is int:
    expected={tv['two_person_actor']:ev['delegate_grant_version']}
   if not expected or (for_send and revisions!=expected):
    raise Rejected('DELEGATE_GRANT_REVOKED')
   actor=tv['created_by']['id'] if role=='employee' else tv['assignee']['id']
   if ev.get('actor',{}).get('id')!=actor:raise Rejected('EVENT_SCOPE_MISMATCH')
 elif ev.get('type')=='accepted' and role=='employee' and accepted_receiver_enabled(p):
  # Explicit, default-off operator switch: the accepted completion event alone may
  # address the task assignee, and only with re-verified identity and directory.
  # A member inbox may already name that receiver; an older event may not.
  receiver=accepted_receiver_identity(cfg,tv)
  if not receiver or v.get('recipient_stable_id')!=receiver or ev.get('recipient_id') not in (None,receiver):
   raise Rejected('TASK_SCOPE_MISMATCH')
  delivery=receiver
 elif v.get('recipient_stable_id')!=owner:
  # Ordinary member receiver. The switch is default off and is re-read on every
  # send; the task creator/assignee relationship, directory and member policy are
  # re-verified now, never trusted from enqueue time.
  if not member_receiver_enabled(p):raise Rejected('RECEIVER_DELIVERY_DISABLED')
  receiver=member_receiver_identity(cfg,tv,role)
  if not receiver or v.get('recipient_stable_id')!=receiver or ev.get('recipient_id')!=receiver:
   raise Rejected('TASK_SCOPE_MISMATCH')
  from app.admin_center import login_allowed
  if not login_allowed(db,receiver):raise Rejected('RECEIVER_DELIVERY_DISABLED')
  delivery=receiver
 else:
  raise Rejected('TASK_SCOPE_MISMATCH')
 if ev['type'] in TASK_MESSAGE_EVENTS:
  from app.leader_task_messages import ACTIVE
  if p.get('mode')!='owner_daily':raise Rejected('EVENT_NOT_APPROVED')
  if for_send and tv.get('status') not in ACTIVE:raise Rejected('TASK_NOT_ACTIVE')
 if ev['type'] not in p['allowed_events'] or not role_enabled(p,role):raise Rejected('EVENT_NOT_APPROVED')
 from app.enterprise_directory import current, stable_id
 from app.directory_provider import DirectoryError
 try:
  _,_,_,snapshot=current(db)
  person=snapshot['payload']['employees'][delivery]
  native=person['source_user_id']
  if snapshot['synthetic'] or person['availability']!='present' or stable_id('user',cfg['organization_id'],native)!=delivery:
   raise ValueError()
 except (DirectoryError,ValueError,KeyError,TypeError):raise Rejected('OWNER_DIRECTORY_NOT_CURRENT') from None
 if target==owner and native!=cfg['owner_user_id']:raise Rejected('OWNER_DIRECTORY_NOT_VERIFIED')
 p={**p,'recipient_user_id':native}
 # Receipt queries may inspect an old send, but a new send must satisfy today's gates.
 if for_send:
  assert_grant_not_halted(db,p)
  from app.owner_robot import selection,robot_config,ROBOT
  channel,epoch,binding=selection(db)
  if v.get('notice_channel_epoch')!=epoch:raise Rejected('EVENT_BEFORE_NOTICE_CHANNEL_CUTOVER')
  if v.get('notice_channel','work_notice')!=channel:raise Rejected('EVENT_NOTICE_CHANNEL_MISMATCH')
  if channel==ROBOT:
   if p.get('mode')!='owner_daily':raise Rejected('DAILY_POLICY_REQUIRED')
   code,current_binding=robot_config()
   if binding!=current_binding:raise Rejected('OWNER_ROBOT_BINDING_CHANGED')
   p={**p,'robot_code':code,'robot_binding':binding}
  p={**p,'notice_channel':channel,'notice_channel_epoch':epoch}
  try:
   at=datetime.fromisoformat(ev['occurred_at']);age=datetime.now(timezone.utc)-at
   if at<datetime.fromisoformat(p['authorized_after']):raise Rejected('EVENT_BEFORE_APPROVAL')
   if p.get('mode')=='owner_daily':
    from app.owner_push_daily import eligible_event
    eligible_event(db,p,v,ev)
   else:
    _,grant=grant_record(db,p)
    if at<datetime.fromisoformat(grant['approved_at']):raise Rejected('EVENT_BEFORE_GRANT_APPROVAL')
   if age<timedelta(0) or age>timedelta(seconds=p['max_event_age_seconds']):raise Rejected('EVENT_EXPIRED_NO_BACKFILL')
  except Rejected:raise
  except (ValueError,TypeError):raise Rejected('EVENT_TIME_INVALID') from None
 # Older outbox events lack a title snapshot. Use the already verified task.
 return cfg,ctl,p,{**ev,'task_title':ev.get('task_title') or tv.get('title')}

def grant_record(db,p):
 """Load the approved short-window ledger and reject changed settings or invalid counters."""
 row=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice',Record.dedup=='owner-push-grant:'+p['grant_id']))
 if not row:raise Rejected('GRANT_LEDGER_MISSING_APPROVAL_REQUIRED')
 v=unpack(row)
 if not v.get('owner_push_grant') or v.get('owner_scope_sha256')!=p['owner_scope_sha256'] or v.get('grant_settings_sha256')!=p['grant_settings_sha256']:raise Rejected('GRANT_SETTINGS_CHANGED_NEW_APPROVAL_REQUIRED')
 if type(v.get('used_total')) is not int or v['used_total']<0 or type(v.get('used_by_role')) is not dict or set(v['used_by_role'])!={'employee','leader'} or any(type(n) is not int or n<0 for n in v['used_by_role'].values()) or sum(v['used_by_role'].values())!=v['used_total']:raise Rejected('GRANT_LEDGER_INVALID')
 return row,v

def approve_grant():
 # Explicit local operator step, never called by web app, dispatch or worker.
 """Explicitly approve a short-window grant without recreating previously consumed allowance."""
 _,_,p=policy()
 if p.get('mode')=='owner_daily':raise Rejected('DAILY_APPROVAL_OPERATION_REQUIRED')
 if not p['enabled']:raise Rejected(p.get('code') or 'PUSH_DISABLED')
 with Session() as db:
  db.execute(text('BEGIN IMMEDIATE'))
  from app.owner_push_daily import assert_owner_not_halted
  assert_owner_not_halted(db)
  from app.owner_push_daily import short_mode_allowed
  short_mode_allowed(db)
  try:row,v=grant_record(db,p);return {'id':row.id,'state':'already_approved','used_total':v['used_total']}
  except Rejected as error:
   if str(error)!='GRANT_LEDGER_MISSING_APPROVAL_REQUIRED':raise
  for row in db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='audit')):
   value=unpack(row)
   if value.get('event')=='owner_push_grant_approved' and value.get('resource_id')==p['grant_id']:raise Rejected('GRANT_LEDGER_MISSING_PREVIOUSLY_APPROVED')
  for row in db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice')):
   if any(x.get('grant_id')==p['grant_id'] for x in unpack(row).get('attempt_history',[])):raise Rejected('GRANT_LEDGER_MISSING_WITH_EXISTING_CLAIMS')
  row=m._new(db,'mvp_notice',{'owner_push_grant':True,'grant_id':p['grant_id'],'owner_scope_sha256':p['owner_scope_sha256'],'grant_settings_sha256':p['grant_settings_sha256'],'approved_at':now(),'used_total':0,'used_by_role':{'employee':0,'leader':0},'last_claim_at':None},'owner-push-grant:'+p['grant_id'])
  m._audit(db,'owner_push_grant_approved',{'id':'pilot-owner','role':'leader','name':'本人通知'},p['grant_id'],{'max_attempts':p['max_attempts'],'per_role_limit':p['per_role_limit'],'grant_settings_sha256':p['grant_settings_sha256']})
  with authorization_commit(m.settings.state_dir):
   if policy()[2].get('policy_sha256')!=p['policy_sha256']:raise Rejected('GRANT_CHANGED_DURING_APPROVAL')
   db.commit()
  return {'id':row.id,'state':'approved','used_total':0}

def assert_grant_not_halted(db,p):
 """Reject grants blocked by persistent halts or unresolved historical attempts."""
 from app.owner_push_daily import assert_owner_not_halted,approved
 try:assert_owner_not_halted(db)
 except Rejected as error:
  if str(error)=='OWNER_GLOBAL_HALTED_UNKNOWN' and p.get('mode')!='owner_daily':raise Rejected('GRANT_HALTED_UNKNOWN') from None
  raise
 if p.get('mode')=='owner_daily':approved(db,p);return
 from app.owner_push_daily import short_mode_allowed
 short_mode_allowed(db)
 _,value=grant_record(db,p)
 if value.get('halted_unknown') is True:raise Rejected('GRANT_HALTED_UNKNOWN')
 # v1 records, or a crash before a separate halt marker was introduced, still
 # carry the reserved grant in their persisted attempt history. Never reset it.
 for row in db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice')):
  v=unpack(row)
  if not v.get('owner_push_outbox') or v.get('owner_scope_sha256')!=p['owner_scope_sha256'] or v.get('state')!='unknown':continue
  attempts=v.get('attempt_history',[])
  if any(x.get('grant_id')==p['grant_id'] for x in attempts):raise Rejected('GRANT_HALTED_UNKNOWN')

def halt_unknown_grant(db,outbox,identifier,reason):
 """Persist owner and grant halts while preserving the consumed allowance."""
 from app.owner_push_daily import halt_owner
 halt_owner(db,outbox,identifier,reason)
 attempts=outbox.get('attempt_history',[])
 grant_id=attempts[-1].get('grant_id') if attempts else None
 if not grant_id:return # Legacy unknown is retained, never assigned a guessed grant.
 row=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice',Record.dedup=='owner-push-grant:'+grant_id))
 if not row:return # Missing ledger already fails closed; never recreate allowance.
 v=unpack(row)
 if not v.get('owner_push_grant') or v.get('owner_scope_sha256')!=outbox.get('owner_scope_sha256'):raise Rejected('UNKNOWN_GRANT_SCOPE_MISMATCH')
 if v.get('halted_unknown') is not True:
  v.update(halted_unknown=True,halted_at=now(),halt_reason=reason,halt_outbox_id=identifier)
  m._cas(db,row,row.version,v)
  m._audit(db,'owner_push_grant_halted_unknown',{'id':'pilot-owner','role':'leader','name':'本人通知'},grant_id,{'outbox_id':identifier,'reason':reason,'allowance_preserved':True})

def reserve_quota(db,p,role,*,cache=False):
 """Check daily or short-window allowance and send spacing without consuming it."""
 if p.get('mode')=='owner_daily':
  from app.owner_push_daily import quota
  return quota(db,p,role)
 row,v=grant_record(db,p);assert_grant_not_halted(db,p)
 if v['used_total']>=p['max_attempts'] or v['used_by_role'][role]>=p['per_role_limit'][role]:raise Rejected('GRANT_LIMIT_REACHED')
 if v['last_claim_at'] and datetime.now(timezone.utc)-datetime.fromisoformat(v['last_claim_at'])<timedelta(seconds=p['min_interval_seconds']):raise Rejected('SEND_INTERVAL_NOT_REACHED')
 return row,v

def consume_quota(db,p,role):
 """Charge one attempt to the selected role within the caller's transaction."""
 if p.get('mode')=='owner_daily':
  from app.owner_push_daily import consume
  return consume(db,p,role)
 row,v=reserve_quota(db,p,role);v['used_total']+=1;v['used_by_role'][role]+=1;v['last_claim_at']=datetime.now(timezone.utc).isoformat();m._cas(db,row,row.version,v)

def card_task_name(value):
 """Return a bounded single-line task name escaped for card Markdown."""
 if not isinstance(value,str):return '任务名称暂不可用'
 # Keep task data on one Markdown line, with no markup or directional controls.
 name=' '.join(''.join(' ' if c.isspace() else c for c in value if c.isspace() or not category(c).startswith('C')).split())
 if not name:return '任务名称暂不可用'
 if len(name)>100:name=name[:99]+'…'
 name=name.replace('&','&amp;').replace('<','&lt;').replace('>','&gt;')
 return re.sub(r'([\\`*_{}\[\]()#+.!|~:\-])',lambda match:'\\'+match[0],name)

def wire_payload(cfg,p,event):
 """Build a single-recipient work-notice card from validated event fields."""
 from uuid import UUID
 role=EVENT_ROLES[event['type']];identifier=str(UUID(event['task_id']))
 if identifier!=event['task_id'] or event.get('recipient_role')!=role:raise Rejected('EVENT_LINK_INVALID')
 recipient=p.get('recipient_user_id',cfg['owner_user_id'])
 if not recipient or any(c in recipient for c in ',; \t\r\n'):raise Rejected('OWNER_USER_ID_NOT_SINGLE')
 heading=event['title'] if event.get('resource_kind')=='task_request' else BRIEF[event['type']]
 if event['type']=='member_departed':
  name=card_task_name(event.get('departed_member_name'))
  date=card_task_name(event.get('departed_date'))
  status=card_task_name(event.get('task_status'))
  deadline=card_task_name(event.get('deadline'))
  markdown=('## '+heading+'\n\n'+(name if name!='任务名称暂不可用' else '该同事')+
            (' 已于 '+date+' 确认离职' if date!='任务名称暂不可用' else '已确认离职')+'。你下派的「'+
            card_task_name(event.get('task_title'))+'」尚未完成（'+(status if status!='任务名称暂不可用' else '状态暂不可用')+
            ('，截止 '+deadline if deadline!='任务名称暂不可用' else '，未设截止时间')+
            '）。请在任务详情里选择【结束并归档】或【换人继续】。')
 elif event['type']=='accepted':
  # Build the completion message from safe fields only: never echo an arbitrary
  # event message (it may contain transcript text) into the bot card.
  leader=card_task_name((event.get('actor') or {}).get('name') or '领导')
  markdown=('## '+heading+'\n\n'+leader+'已确认「'+card_task_name(event.get('task_title'))+
            '」完成，任务已正式结束。可在 A1 中归档。')
 else:
  markdown='## '+heading+'\n\n任务：'+card_task_name(event.get('task_title'))
 markdown+='\n\n[遇到问题？点此反馈]('+cfg['public_origin']+'/app/?feedback=1)'
 return {'agent_id':p['agent_id'],'userid_list':recipient,'to_all_user':False,'enable_id_trans':False,'msg':{'msgtype':'action_card','action_card':{'title':'A1：'+heading,'markdown':markdown,'single_title':'查看任务','single_url':cfg['public_origin']+'/app/?task_id='+identifier}}}

class DingTalkNotice:
 """Send work notices and query exact receipts without redirects or transport retries."""
 def __init__(self,*,transport=None):
  """Store an optional HTTP transport for work-notice requests."""
  self.transport=transport
 async def client_token(self,client,cfg):
  """Fetch a bounded app token or reject before the message send boundary."""
  from app.personal_policy import secret
  try:
   r=await client.post('https://api.dingtalk.com/v1.0/oauth2/accessToken',json={'appKey':cfg['client_id'],'appSecret':secret(cfg)})
   if r.status_code!=200 or len(r.content)>65536:raise ValueError()
   data=r.json()
   if type(data) is not dict:raise ValueError()
   token=data.get('accessToken')
   if type(token) is not str or not token or len(token)>8192:raise ValueError()
   return token
  except (httpx.HTTPError,ValueError,TypeError,KeyError):raise Rejected('TOKEN_UNAVAILABLE_BEFORE_SEND') from None
 async def send(self,cfg,p,event,guard):
  """Send one guarded notice and return its platform task ID; ambiguous replies remain unknown."""
  async with httpx.AsyncClient(transport=self.transport or httpx.AsyncHTTPTransport(retries=0),timeout=8,follow_redirects=False,trust_env=False) as client:
   token=await self.client_token(client,cfg);guard() # Last live authorization check before irreversible POST.
   data=wire_payload(cfg,p,event)
   # Token is query-only; nested msg and booleans stay JSON, no redirects/retry.
   r=await client.post('https://oapi.dingtalk.com/topapi/message/corpconversation/asyncsend_v2',params={'access_token':token},json=data)
   if r.status_code!=200 or len(r.content)>65536:raise PushError('SEND_RESULT_UNKNOWN')
   d=r.json()
   if type(d.get('errcode')) is int and d['errcode']!=0 and not d.get('task_id'):raise Rejected('PLATFORM_REJECTED:'+str(d['errcode']))
   if type(d.get('errcode')) is not int or d['errcode']!=0 or type(d.get('task_id')) is not int or d['task_id']<=0:raise PushError('SEND_RESULT_UNKNOWN')
   return str(d['task_id'])
 async def query(self,cfg,p,task_id,guard=lambda:None):
  """Query the known platform task ID and return only explicit recipient receipt states."""
  async with httpx.AsyncClient(transport=self.transport or httpx.AsyncHTTPTransport(retries=0),timeout=8,follow_redirects=False,trust_env=False) as client:
   token=await self.client_token(client,cfg);guard()
   r=await client.post('https://oapi.dingtalk.com/topapi/message/corpconversation/getsendresult',params={'access_token':token},json={'agent_id':p['agent_id'],'task_id':int(task_id)})
   if r.status_code!=200 or len(r.content)>65536:raise PushError('QUERY_UNVERIFIED')
   d=r.json()
   if type(d.get('errcode')) is not int or d['errcode']!=0 or type(d.get('send_result')) is not dict:raise PushError('QUERY_UNVERIFIED')
   result=d['send_result'];owner=p.get('recipient_user_id',cfg['owner_user_id'])
   def contains(key):
    """Return whether a provider result list explicitly names the intended recipient."""
    values=result.get(key,[])
    if isinstance(values,dict):values=values.get('string',[])
    return type(values) is list and owner in values
   if any(contains(k) for k in ('failed_user_id_list','invalid_user_id_list','forbidden_user_id_list')):return 'platform_reported_failure'
   if contains('read_user_id_list'):return 'platform_reported_read'
   if contains('unread_user_id_list'):return 'platform_reported_unread'
   return 'unverified' # Absence is never evidence of delivery.

def dispatch_payload(cfg,p,event):
 """Build the payload for the selected robot or work-notice transport."""
 if 'robot_code' in p:
  from app.owner_robot import robot_payload
  return robot_payload(cfg,p,event,p['robot_code'])
 return wire_payload(cfg,p,event)

async def dispatch_one(identifier,version,*,sender=None,_lease=None,can_send=lambda:True):
 """Persist a quota-backed claim, send once under the sender lease, and settle the result."""
 if _lease is None:
  from app.owner_push_lock import sender_lock
  with sender_lock() as lease:return await dispatch_one(identifier,version,sender=sender,_lease=lease,can_send=can_send)
 with Session() as db:
  db.execute(text('BEGIN IMMEDIATE'));row=db.get(Record,identifier)
  if not row or row.version!=version:raise Rejected('VERSION_CONFLICT')
  try:cfg,ctl,p,event=eligible(db,row)
  except Rejected as error:
   if str(error)=='RECEIVER_DELIVERY_DISABLED':reject_receiver_outbox(db,row,str(error))
   raise
  v=unpack(row)
  if v['state']!='pending':raise Rejected('ONLY_PENDING_CAN_SEND')
  channel=p['notice_channel']
  if sender is None:
   from app.owner_robot import RobotNotice
   sender=RobotNotice(p['robot_code']) if 'robot_code' in p else DingTalkNotice()
  # Charge and persist the claim before network I/O so a crash cannot restore allowance.
  reservation_meta=consume_quota(db,p,event['recipient_role'])
  from app.owner_push_daily import claim_fields
  reservation_meta=reservation_meta or claim_fields(p)
  claim=m.uid();v.update(state='sending',claim=claim,claimed_at=now(),attempts=v['attempts']+1,policy_sha256=p['policy_sha256'],provider_agent_id=p['agent_id'],provider_channel=channel,provider_robot_binding=p.get('robot_binding'));v['attempt_history'].append({'claim':claim,'at':now(),'state':'sending','role':event['recipient_role'],'channel':channel,**reservation_meta,'grant_id':p['grant_id'],'grant_settings_sha256':p['grant_settings_sha256'],'payload_sha256':hashlib.sha256(m.canonical(dispatch_payload(cfg,p,event)).encode()).hexdigest()})
  m._cas(db,row,row.version,v)
  with authorization_commit(m.settings.state_dir):eligible(db,row);db.commit()
 def guard():
  """Recheck claim, payload and live authorization immediately before the provider call."""
  with Session() as db:
   if not can_send():raise Rejected('OPERATOR_STOPPED_BEFORE_SEND')
   current=db.get(Record,identifier);fc,_,fresh,fe=eligible(db,current)
   if hashlib.sha256(m.canonical(dispatch_payload(fc,fresh,fe)).encode()).hexdigest()!=unpack(current)['attempt_history'][-1]['payload_sha256']:raise Rejected('PAYLOAD_CHANGED_BEFORE_SEND')
   if unpack(current).get('claim')!=claim or unpack(current).get('state')!='sending' or fresh['policy_sha256']!=p['policy_sha256'] or fresh['notice_channel_epoch']!=p['notice_channel_epoch']:raise Rejected('AUTHORIZATION_CHANGED_BEFORE_SEND')
 # Only an explicit no-send rejection is retryable; all other failures retain uncertainty.
 state='unknown';task_id=None;code='SEND_RESULT_UNKNOWN'
 try:task_id=await sender.send(cfg,p,event,guard);state='accepted';code=None
 except Rejected as error:state='failed';code=str(error)
 except Exception:pass
 with Session() as db:
  db.execute(text('BEGIN IMMEDIATE'));row=db.get(Record,identifier);v=unpack(row)
  if v.get('claim')!=claim or not (v['state']=='sending' or v['state']=='unknown' and v.get('blocked_code')=='SENDER_INTERRUPTED_NO_RETRY'):raise PushError('CLAIM_CHANGED_NO_RETRY')
  # Settlement and the persistent halt share a transaction to close the crash window.
  if state=='unknown':halt_unknown_grant(db,v,identifier,'SEND_RESULT_UNKNOWN')
  v.update(state=state,provider_task_id=task_id,blocked_code=code,settled_at=now());v['attempt_history'][-1].update(state=state,code=code,provider_task_id=task_id)
  m._cas(db,row,row.version,v);m._audit(db,'owner_push_'+state,{'id':'pilot-owner','role':'leader','name':'本人通知'},identifier,{'claim':claim,'channel':channel,'provider_task_id':task_id if channel=='work_notice' else None});db.commit()
 return {'id':identifier,'state':state,'channel':channel,'provider_task_id':task_id if channel=='work_notice' else None,'delivery_state':'unverified'}

def retry_failed(identifier,version):
 """Return only a definitively failed work notice to pending after current validation."""
 with Session() as db:
  db.execute(text('BEGIN IMMEDIATE'));row=db.get(Record,identifier)
  if not row or row.version!=version:raise Rejected('VERSION_CONFLICT')
  eligible(db,row);v=unpack(row)
  if v.get('blocked_code')=='RECEIVER_DELIVERY_DISABLED':raise Rejected('RECEIVER_DELIVERY_DISABLED')
  if v.get('provider_channel')=='robot_dm':raise Rejected('ROBOT_ATTEMPT_NO_RETRY')
  if v['state']!='failed' or v['provider_task_id']:raise Rejected('UNKNOWN_OR_ACCEPTED_MUST_NOT_RETRY')
  v.update(state='pending',blocked_code=None);m._cas(db,row,row.version,v)
  m._audit(db,'owner_push_retry_authorized',{'id':'pilot-owner','role':'leader','name':'本人通知'},identifier,{'previous_claim':v.get('claim'),'provider_called':False})
  with authorization_commit(m.settings.state_dir):eligible(db,row);db.commit()

async def query_one(identifier,version,*,sender=None):
 """Query and persist an exact accepted receipt without sending another message."""
 with Session() as db:
  row=db.get(Record,identifier)
  if not row or row.version!=version:raise Rejected('VERSION_CONFLICT')
  cfg,ctl,p,event=eligible(db,row,for_send=False);v=unpack(row)
  if v.get('provider_agent_id')!=p['agent_id']:raise Rejected('PROVIDER_AGENT_BINDING_CHANGED')
  if v['state']!='accepted' or not v['provider_task_id']:raise Rejected('KNOWN_TASK_ID_REQUIRED_NO_LIST_INFERENCE')
  known=v['provider_task_id']
  from app.owner_robot import ROBOT,RobotNotice,robot_config
  binding=v.get('provider_robot_binding')
  if v.get('provider_channel')==ROBOT:
   code,current_binding=robot_config()
   if not binding or binding!=current_binding:raise Rejected('OWNER_ROBOT_BINDING_CHANGED')
   sender=sender or RobotNotice(code)
 def guard():
  """Recheck receipt identity, policy and robot binding before querying the provider."""
  with Session() as db:
   row=db.get(Record,identifier);_,_,fresh,_=eligible(db,row,for_send=False)
   if row.version!=version or unpack(row).get('provider_task_id')!=known or fresh['policy_sha256']!=p['policy_sha256'] or fresh['recipient_user_id']!=p['recipient_user_id']:raise Rejected('QUERY_AUTHORIZATION_CHANGED')
   if binding and robot_config()[1]!=binding:raise Rejected('OWNER_ROBOT_BINDING_CHANGED')
 result=await (sender or DingTalkNotice()).query(cfg,p,known,guard)
 with Session() as db:
  db.execute(text('BEGIN IMMEDIATE'));row=db.get(Record,identifier)
  if row.version!=version or unpack(row)['provider_task_id']!=known:raise Rejected('VERSION_CONFLICT')
  eligible(db,row,for_send=False);v=unpack(row);v.update(delivery_state=result,queried_at=now());m._cas(db,row,row.version,v)
  m._audit(db,'owner_push_query',{'id':'pilot-owner','role':'leader','name':'本人通知'},identifier,{'provider_task_id':known if not binding else None,'delivery_state':result})
  with authorization_commit(m.settings.state_dir):
   eligible(db,row,for_send=False)
   if binding and robot_config()[1]!=binding:raise Rejected('OWNER_ROBOT_BINDING_CHANGED')
   db.commit()
 return {'id':identifier,'state':'accepted','delivery_state':result}

def recover_sending(identifier,version,*,_lease=None):
 """Freeze an interrupted sender claim as unknown under the exclusive sender lease."""
 if _lease is None:
  from app.owner_push_lock import sender_lock
  with sender_lock() as lease:return recover_sending(identifier,version,_lease=lease)
 # Explicit operator recovery of a dead sender: freeze as unknown, NEVER resend.
 with Session() as db:
  db.execute(text('BEGIN IMMEDIATE'));row=db.get(Record,identifier)
  if not row or row.version!=version:raise Rejected('VERSION_CONFLICT')
  v=unpack(row);_,_,scope,owner=context()
  if not v.get('owner_push_outbox') or v.get('owner_scope_sha256')!=scope or v['state']!='sending':raise Rejected('SENDING_RECOVERY_REJECTED')
  halt_unknown_grant(db,v,identifier,'SENDER_INTERRUPTED_NO_RETRY')
  v.update(state='unknown',blocked_code='SENDER_INTERRUPTED_NO_RETRY',recovered_at=now())
  if v.get('attempt_history'):v['attempt_history'][-1]['recovery']={'at':v['recovered_at'],'state':'unknown','code':'SENDER_INTERRUPTED_NO_RETRY'}
  m._cas(db,row,row.version,v)
  m._audit(db,'owner_push_interrupted_unknown',{'id':'pilot-owner','role':'leader','name':'本人通知'},identifier,{'claim':v.get('claim'),'provider_called':False,'retry_allowed':False})
  with authorization_commit(m.settings.state_dir):context();db.commit()
