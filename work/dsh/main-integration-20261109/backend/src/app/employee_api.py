"""Serve the self-only employee workbench over owner SSO and the task engine.
Registered routes reuse task mutations while applying employee identity checks.
Indexes only narrow candidates; ownership and current-session guards remain required.
"""
import hashlib,json,re
from typing import Literal,Annotated
from fastapi import Depends,Request,Query
from pydantic import Field
from sqlalchemy import select,text
from app import demo_mvp as m
from app import task_index
from app.models import Record,now
from app.service import unpack
from app.enterprise_directory import stable_id

VERSION='employee.v1';LIMIT=2000

def owned(value,user):
 """Check assignee identity, source and any delegated-task grant before exposing a record."""
 a=value.get('assignee',{})
 # Assignee equality alone cannot authorize a delegated actor after grants change.
 if user.get('leader_actor') and (value.get('two_person_actor') or value.get('trial_pair')):
  from app.delegate_grant import task_delegates
  from app.task_events import context
  if user['leader_actor'] not in task_delegates(value,context()[3]):return False
 return value.get('source_kind')==m.SOURCE and not value.get('acceptance_run_id') and a.get('id')==user['id'] and a.get('identity_evidence')=='dingtalk_readonly' and a.get('identity_organization_id')==user['identity_organization_id']

def task(db,identifier,user):
 """Load a task visible to this employee or return the standard not-found failure."""
 row=m._get(db,identifier,'task',user)
 if not owned(unpack(row),user):m.fail('NOT_FOUND',404)
 return row

def candidates(db,user,kinds,*,indexed=True,archived=None):
 """Rows of these kinds that can belong to this user, one query per path.

 task_index cannot express the task_delegates() grant check, so for a delegate
 employee it is only a superset pre-filter: owned() still decides every row.
 shadow_check passes indexed=False so its drift comparison does not read the
 index it is checking.  archived=False/True keeps active/history only; None
 keeps every row (the pre-item-7 default).
 """
 if indexed and task_index.available(db,m.ORG) and set(kinds)<=set(task_index.TASK_KINDS):
  return task_index.load_records(db,task_index.select_ids(db,organization_id=m.ORG,kinds=kinds,source_kind=m.SOURCE,assignee_id=user['id'],exclude_acceptance=True,assignee_identity_evidence='dingtalk_readonly',assignee_identity_organization_id=user['identity_organization_id'],archived=archived,archive_user_id=user['id']))
 rows=list(db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind.in_(kinds)).order_by(Record.created_at.desc(),Record.id)))
 if archived is None:return rows
 return [r for r in rows if (m.archive_mark(unpack(r),user) is not None)==archived]

def scoped(db,identifier,user):
 """Load a task or task_request the employee may see (same owned() scope)."""
 row=db.get(Record,identifier)
 if not row or row.organization_id!=m.ORG or row.kind not in ('task','task_request'):m.fail('NOT_FOUND',404)
 row=m._get(db,identifier,row.kind,user)
 if not owned(unpack(row),user):m.fail('NOT_FOUND',404)
 return row

def tasks(db,user,*,indexed=True,archived=None):
 """Return owned tasks in the requested archive scope, enforcing the response limit."""
 result=[r for r in candidates(db,user,('task',),indexed=indexed,archived=archived) if owned(unpack(r),user)]
 if len(result)>LIMIT:m.fail('EMPLOYEE_TASK_SET_TOO_LARGE',503)
 return result

def _stamp(value):
 """Convert datetime-like cursor values to their ISO representation."""
 return value.isoformat() if hasattr(value,'isoformat') else value

def _after(after_created,after_id):
 """Return a complete cursor pair or reject partially supplied cursor fields."""
 if after_created is None and after_id is None:return None
 if not after_created or not after_id:m.fail('INVALID_TASK_CURSOR')
 return (after_created,after_id)

def paged(db,user,kinds,*,archived,limit,after,accept):
 """One keyset page of this employee's records, newest created_at first.

 The default employee listing (no limit) keeps its historical full response.
 This helper is additive: task_index.select_page supplies the keyset, owned()
 and accept() still decide every returned row.  The cursor advances over the
 raw candidates (not just accepted rows), so filtered rows can never be
 skipped between pages.  Without the index the same ordering is applied in
 Python for small fallback databases.
 """
 after=_after(*after)
 if task_index.available(db,m.ORG) and set(kinds)<=set(task_index.TASK_KINDS):
  rows=[];cursor=after;batch=max(limit,100);more=False
  while len(rows)<limit:
   pairs=task_index.select_page(db,organization_id=m.ORG,kinds=kinds,source_kind=m.SOURCE,assignee_id=user['id'],exclude_acceptance=True,assignee_identity_evidence='dingtalk_readonly',assignee_identity_organization_id=user['identity_organization_id'],archived=archived,archive_user_id=user['id'],after=cursor,limit=batch)
   if not pairs:more=False;break
   by_id={r.id:r for r in task_index.load_records(db,[p[1] for p in pairs])}
   for pair in pairs:
    row=by_id.get(pair[1])
    if row is None or not owned(unpack(row),user):continue
    if not accept(row):continue
    rows.append(row)
    if len(rows)>=limit:
     return rows,(_stamp(pair[0]),pair[1]),True
   cursor=(pairs[-1][0],pairs[-1][1]);more=len(pairs)==batch
  if not rows:return [],None,False
  return rows,None,False
 all_rows=[r for r in candidates(db,user,kinds,indexed=False,archived=archived) if owned(unpack(r),user)]
 ordered=sorted(sorted(all_rows,key=lambda r:r.id),key=lambda r:str(getattr(r,'created_at','')),reverse=True)
 if after is not None:
  ordered=[r for r in ordered if str(getattr(r,'created_at',''))<after[0] or (str(getattr(r,'created_at',''))==after[0] and r.id>after[1])]
 result=[]
 for row in ordered:
  if not accept(row):continue
  result.append(row)
  if len(result)>=limit:break
 has_more=len(ordered)>len(result)
 nxt=(str(getattr(result[-1],'created_at','')),result[-1].id) if result and has_more else None
 return result,nxt,has_more

def reasons(value):
 """Return attention flags for unfinished tasks, including the 48-hour due window."""
 from datetime import datetime,timezone
 if value['status']=='completed':return []
 result=[]
 if value.get('current_blockers',{}).get('state') in ('reported','legacy_unresolved'):result.append('blocked')
 if value.get('due_at') and not value.get('no_due'):
  seconds=(m.aware(value['due_at'])-datetime.now(timezone.utc)).total_seconds()
  if seconds<0:result.append('overdue')
  # Due-soon means the next 48 hours, compared as aware instants.
  elif seconds<=172800:result.append('due_soon')
 if value['status']=='awaiting_acceptance':result.append('awaiting_acceptance')
 return result

def receipt(value):
 """Project explicit acknowledgment or the legacy evidence that work has started."""
 ack=value.get('acknowledgment')
 state='acknowledged' if ack else 'legacy_started' if value.get('progress') or value.get('reviews') or value.get('status')!='open' else 'unacknowledged'
 return {'state':state,'acknowledged_at':ack.get('at') if ack else None,'acknowledged_by':ack.get('actor') if ack else None}

def accepted(value):
 """True only for a completed task the leader accepted (not a request reply)."""
 return value.get('status')=='completed' and any(review.get('decision')=='accept' for review in value.get('reviews') or [])

def accepted_at(value):
 """Return the latest acceptance timestamp with completion/update fallbacks."""
 stamps=[review.get('updated_at') for review in value.get('reviews') or [] if review.get('decision')=='accept']
 return max((stamp for stamp in stamps if stamp),default=value.get('completed_at') or value.get('updated_at'))

def prompt_state(value,user):
 """Describe archive-prompt eligibility and dismissal for the current employee."""
 marks=value.get('archive_prompt_dismissed_for') or {}
 dismissed=bool(marks.get(user['id'])) if isinstance(marks,dict) else False
 archived=m.archive_mark(value,user) is not None
 return {'eligible':bool(accepted(value) and not archived and not dismissed),'dismissed':dismissed}

def view(row,user=None):
 """Add attention, acknowledgment and optional personal archive state to a task view."""
 value=m._view(row)
 if user is not None:
  value.update(m.archive_state(value,user))
  value['archive_prompt']=prompt_state(value,user)
 return {**value,'attention':reasons(value),'receipt':receipt(value)}

def inbox_rows(db,user,role="employee"):
 """Load notices bound to this recipient, role and owner scope."""
 return [r for r in db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice')) if unpack(r).get(role+'_inbox') is True and unpack(r).get('recipient_id')==user['id'] and unpack(r).get('owner_scope_sha256')==user['owner_scope_sha256']]

def sync_messages(db,user):
 """Materialize missing assignment, instruction and review notices with stable dedup keys."""
 events=[]
 for row in tasks(db,user):
  v=unpack(row);history=v.get('command_history',[])
  title=(history[0].get('before',{}).get('title') if history else None) or v['title']
  events.append((row.id,'assignment',0,{'at':row.created_at,'title':'收到任务','text':title}))
  for i,item in enumerate(history):events.append((row.id,'instruction',i,{'at':item.get('at',row.created_at),'title':'指令已更新','text':item.get('after',{}).get('title',v['title'])}))
  for i,item in enumerate(v.get('reviews',[])):
   leader=str((item.get('author') or {}).get('name') or '领导')
   if item['decision']=='accept':
    event_title='任务已验收完成'
    event_text=leader+'已确认「'+str(v.get('title') or '任务')+'」完成，任务已正式结束。可在 A1 中归档。'
   else:
    event_title='任务已退回补充'
    reason=str(item.get('reason') or '')
    event_text=leader+'已退回「'+str(v.get('title') or '任务')+'」，请补充后重新提交。'+('退回说明：'+reason if reason else '')
   events.append((row.id,'review',i,{'at':item.get('updated_at',row.created_at),'title':event_title,'text':event_text}))
 if len(events)>LIMIT:m.fail('EMPLOYEE_MESSAGE_SET_TOO_LARGE',503)
 existing={r.dedup for r in inbox_rows(db,user)}
 for task_id,kind,index,event in events:
  key='employee-inbox:'+hashlib.sha256(m.canonical([user['owner_scope_sha256'],user['id'],task_id,kind,index]).encode()).hexdigest()
  if key in existing:continue
  m._new(db,'mvp_notice',{'employee_inbox':True,'recipient_id':user['id'],'owner_scope_sha256':user['owner_scope_sha256'],'task_id':task_id,'message_type':kind,'title':event['title'],'message':event['text'],'occurred_at':event['at'],'read':False,'hidden':False,'delivery_verification':'workbench_only_no_external_send'},key)

def messages(db,user,role="employee"):
 """Return visible role-specific inbox items and their current revision."""
 rows=inbox_rows(db,user,role)
 if len(rows)>LIMIT:m.fail('EMPLOYEE_MESSAGE_SET_TOO_LARGE',503)
 revision=hashlib.sha256(m.canonical(sorted((r.id,r.version) for r in rows)).encode()).hexdigest();items=[]
 for row in rows:
  v=unpack(row)
  if role=='employee' and (user.get('leader_actor') or v.get('message_type') in ('reminder','supplemental_instruction')):
   task_row=db.get(Record,v['task_id'])
   if not task_row or task_row.organization_id!=m.ORG or task_row.kind not in ('task','task_request') or not owned(unpack(task_row),user):continue
  if v.get('hidden'):continue
  items.append({'id':row.id,'title':v['title'],'text':v['message'],'created_at':v['occurred_at'],'task_id':v['task_id'],'read':v['read'],**({k:v[k] for k in ('event_id','message_type','actor','task_title','instruction') if k in v})})
  if role=='leader':
   items[-1]['pinned_at']=v.get('pinned_at')
 items.sort(key=lambda v:(v.get('pinned_at') or '',v['created_at'],v['id']),reverse=True)
 return {'contract_version':VERSION,'items':items,'revision':revision,'complete':True,'total':len(items),'unread':sum(not v['read'] for v in items)}

class Bulk(m.Keyed):
 """Validate a revision-bound batch of message IDs for read or clear actions."""
 revision:str=Field(pattern=r'^[a-f0-9]{64}$')
 action:Literal['read','clear']
 ids:list[Annotated[str,Field(min_length=36,max_length=36,pattern=r'^[a-f0-9-]{36}$')]]=Field(min_length=1,max_length=200)

def review_fence(db,req):
 """Bind the newly exposed existing leader-review action to its real session."""
 from app import personal_auth
 personal_auth.authenticate(db,req,m.settings.instance_id);_,ctl=personal_auth.policy()
 expected={k:ctl[k] for k in ('generation','configuration_sha256')}
 def guard():
  """Reauthenticate the real session and reject policy or session-generation changes."""
  db.expire_all();personal_auth.authenticate(db,req,m.settings.instance_id);_,fresh=personal_auth.policy()
  row=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='personal_session',Record.dedup==personal_auth.sha(req.cookies.get(personal_auth.SESSION,''))))
  if not row or unpack(row).get('generation')!=expected['generation'] or any(fresh[k]!=expected[k] for k in expected):m.fail('AUTH_REQUIRED',401)
 guard();return expected,guard

def register(application,*,profile_provider=None):
 """Register personal-pilot employee routes and return their authentication dependency."""
 if m.settings.mode!='personal_pilot':return
 from app import personal_auth
 from app.personal_policy import scope_hash,authorization_commit
 from app.employee_profile import OwnerProfile
 provider=profile_provider or OwnerProfile()
 endpoints={r.path:r.endpoint for r in application.routes if hasattr(r,'endpoint')};progress=endpoints['/api/v1/demo-mvp/tasks/{identifier}/progress']
 def employee(req:Request,db=Depends(m.dbdep)):
  """Resolve the authenticated actor to an enabled employee and install session guards."""
  authenticated=personal_auth.authenticate(db,req,m.settings.instance_id)
  cfg,ctl=personal_auth.policy()
  delegated=authenticated.get('access_scope')=='delegated_owner_recipient'
  member=authenticated.get('access_scope')=='member'
  from app.delegate_grant import employee_for_actor
  if delegated:identifier=employee_for_actor(authenticated['id'])
  elif member:identifier=authenticated['member_id']
  else:identifier=stable_id('user',cfg['organization_id'],cfg['owner_user_id'])
  db.info.pop('delegate_assignee',None)
  from app.admin_center import member_access
  access=member_access(db,identifier)
  if not access['enabled']:m.fail('MEMBER_DISABLED',403)
  if access['role']=='viewer' and req.method not in ('GET','HEAD','OPTIONS'):m.fail('MEMBER_READ_ONLY',403)
  name=authenticated['name'];department=None
  from app.enterprise_directory import current,public_employee
  from app.directory_provider import DirectoryError
  try:
   _,_,_,snapshot=current(db,require_fresh=False);p=snapshot['payload']['employees'].get(identifier)
   if p and p['availability']=='present' and not snapshot['synthetic']:
    name=p['name'];deps=public_employee(p,snapshot['payload'])['departments'];department=deps[0]['name'] if len(deps)==1 else None
  except (ValueError,DirectoryError):pass
  user={'id':identifier,'role':'employee','name':name,'department':department,'identity_kind':'dingtalk_personal_pilot','organization_id':m.ORG,'identity_organization_id':cfg['organization_id'],'owner_scope_sha256':scope_hash(cfg)}
  if delegated:user.update(access_scope='delegated_owner_recipient',leader_actor=authenticated['id'],actor_binding_sha256=authenticated['actor_binding_sha256'])
  elif member:user.update(access_scope='member',member_id=identifier,actor_binding_sha256=authenticated['actor_binding_sha256'])
  expected={'generation':ctl['generation'],'configuration_sha256':ctl['configuration_sha256']}
  def session_guard():
   # Re-read the actual session after async/profile work or transactional writes.
   # Policy generation alone does not detect a concurrent single-session logout.
   """Revalidate actor/session identity after asynchronous work or before commit."""
   db.expire_all();actor=personal_auth.authenticate(db,req,m.settings.instance_id)
   db.info.pop('delegate_assignee',None)
   fresh,fresh_ctl=personal_auth.policy()
   session=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='personal_session',Record.dedup==personal_auth.sha(req.cookies.get(personal_auth.SESSION,''))))
   saved=unpack(session) if session else {}
   if saved.get('generation')!=expected['generation'] or any(fresh_ctl[k]!=expected[k] for k in expected) or actor['id']!=authenticated['id']:m.fail('AUTH_REQUIRED',401)
  db.info['employee_expected_authorization']=expected;db.info['employee_commit_guard']=session_guard
  session_guard()
  return user
 def check(db):
  """Require unchanged authorization and rerun the employee session guard."""
  _,ctl=personal_auth.policy();old=db.info['employee_expected_authorization']
  if any(ctl[k]!=old[k] for k in old):m.fail('AUTH_REQUIRED',401)
  db.info['employee_commit_guard']()
 from app.task_attachments import register as register_attachments
 register_attachments(application,'employee',employee)
 prefix='/api/v1/employee'
 @application.get(prefix+'/session')
 def session(user=Depends(employee)):
  """Describe this employee's session, workbench features and notification scope."""
  from app.owner_push import policy,effective_role_enabled
  enabled=effective_role_enabled(policy()[2],'employee')
  return {'contract_version':VERSION,'mode':'personal_pilot','scope':'self','organization':{'id':user['identity_organization_id']},'user':{k:user[k] for k in ('id','role','name','department','identity_kind','access_scope','actor_binding_sha256') if k in user},'can_switch_to_leader':True,'external_notifications_enabled':enabled,'notification_scope':('verified_member_self' if user.get('access_scope')=='member' else ('verified_two_person_self' if user.get('access_scope') else 'verified_owner_only')),'other_employee_delivery_enabled':False,'capabilities':{'tasks':True,'progress':True,'messages':True,'profile':True,'ack':True},'csrf_cookie':personal_auth.CSRF}
 @application.get(prefix+'/tasks')
 def listing(q:str=Query('',max_length=200),status:str='all',attention:str='all',scope:str='all',limit:int|None=Query(None,ge=1,le=200),after_created:str|None=None,after_id:str|None=None,user=Depends(employee),db=Depends(m.dbdep)):
  """List owned tasks with validated filters and optional keyset pagination."""
  if status not in ('all','open','in_progress','returned','awaiting_acceptance','completed') or attention not in ('all','needs_attention'):m.fail('INVALID_TASK_FILTER')
  archived=m.scope_archived(scope)
  def accept(row):
   """Apply text, status and attention filters to one employee-visible task."""
   v=view(row,user);content='\n'.join([v['title'],v.get('description') or '',v.get('current_blockers',{}).get('text') or '',*[p.get('content','')+' '+(p.get('artifact') or '') for p in v.get('progress',[])],*[h.get('after',{}).get('title','') for h in v.get('command_history',[])],*[r['reason'] for r in v.get('reviews',[])]])
   return (status=='all' or v['status']==status) and (attention=='all' or v['attention']) and q.casefold() in content.casefold()
  if limit is None:
   items=[]
   for row in tasks(db,user,archived=archived):
    if accept(row):items.append(view(row,user))
   check(db);return {'contract_version':VERSION,'items':items,'complete':True,'total':len(items)}
  rows,next_cursor,has_more=paged(db,user,('task',),archived=archived,limit=limit,after=(after_created,after_id),accept=accept)
  check(db)
  return {'contract_version':VERSION,'items':[view(r,user) for r in rows],'complete':not has_more,'total':None,'page_size':limit,'has_more':has_more,'next_created':next_cursor[0] if next_cursor else None,'next_id':next_cursor[1] if next_cursor else None}
 @application.get(prefix+'/tasks.csv')
 def export_tasks(scope:str='all',date_from:str|None=Query(None,alias='from'),date_to:str|None=Query(None,alias='to'),user=Depends(employee)):
  """Prepare and stream an employee-scoped CSV using the shared export service."""
  from app import task_export
  params=task_export.prepare(user,'employee',scope=scope,date_from=date_from,date_to=date_to)
  return task_export.response(params,user)
 @application.get(prefix+'/tasks/{identifier}')
 def detail(identifier:str,user=Depends(employee),db=Depends(m.dbdep)):
  """Return an owned task with its scoped attachment details."""
  from app.task_attachments import task_detail
  result=view(task(db,identifier,user),user)
  result.update(task_detail(db,identifier,user))
  check(db);return {'contract_version':VERSION,**result}
 @application.post(prefix+'/tasks/{identifier}/archive')
 def archive_task(identifier:str,body:m.KeyedVersion,user=Depends(employee),db=Depends(m.dbdep)):
  """Archive the employee's view with version and idempotency checks."""
  replay,context=m.archive_apply(db,user,identifier,body,archived=True,route_prefix='employee',require=lambda v: owned(v,user))
  if replay is not None:return replay
  key,signature,row=context
  return m._finish(db,key,signature,{'contract_version':VERSION,'item':view(row,user),'archived':True},expected_authorization=db.info.get('employee_expected_authorization'))
 @application.post(prefix+'/tasks/{identifier}/restore')
 def restore_task(identifier:str,body:m.KeyedVersion,user=Depends(employee),db=Depends(m.dbdep)):
  """Restore the employee's archived view with version and idempotency checks."""
  replay,context=m.archive_apply(db,user,identifier,body,archived=False,route_prefix='employee',require=lambda v: owned(v,user))
  if replay is not None:return replay
  key,signature,row=context
  return m._finish(db,key,signature,{'contract_version':VERSION,'item':view(row,user),'archived':False},expected_authorization=db.info.get('employee_expected_authorization'))
 @application.get(prefix+'/archive-prompts')
 def archive_prompts(limit:int=Query(20,ge=1,le=50),after_created:str|None=None,after_id:str|None=None,user=Depends(employee),db=Depends(m.dbdep)):
  """Accepted tasks this employee has neither archived nor dismissed.

  Candidates come from task_index (status completed, not archived for me) and
  the accepted-review / dismissal checks stay in Python.  Newest accepted first;
  the cursor is the accepted timestamp plus record id.
  """
  cursor=None
  if after_created is not None or after_id is not None:
   if not after_created or not after_id:m.fail('INVALID_TASK_CURSOR')
   cursor=(after_created,after_id)
  rows=[]
  for row in tasks(db,user,archived=False):
   value=unpack(row)
   if not accepted(value) or not prompt_state(value,user)['eligible']:continue
   rows.append(row)
  rows.sort(key=lambda row:(accepted_at(unpack(row)) or '',row.id),reverse=True)
  if cursor is not None:
   rows=[row for row in rows if (accepted_at(unpack(row)) or '')<cursor[0] or ((accepted_at(unpack(row)) or '')==cursor[0] and row.id>cursor[1])]
  page=rows[:limit];has_more=len(rows)>limit
  items=[{'id':row.id,'title':unpack(row).get('title'),'version':row.version,
          'issuer':(unpack(row).get('created_by') or {}).get('name') or '领导',
          'issuer_id':(unpack(row).get('created_by') or {}).get('id'),
          'accepted_at':accepted_at(unpack(row)),
          'completed_at':unpack(row).get('completed_at')} for row in page]
  check(db)
  return {'contract_version':VERSION,'items':items,'total':len(rows),'has_more':has_more,
          'next_created':items[-1]['accepted_at'] if has_more and items else None,
          'next_id':items[-1]['id'] if has_more and items else None}
 @application.post(prefix+'/tasks/{identifier}/archive-prompt/dismiss')
 def dismiss_archive_prompt(identifier:str,body:m.KeyedVersion,user=Depends(employee),db=Depends(m.dbdep)):
  """Persist a per-employee dismissal only for a version-matched accepted task."""
  row=task(db,identifier,user)
  key,signature,replay=m._request(db,user,'archive-prompt-dismiss:'+identifier,body)
  if replay is not None:return replay
  if row.version!=body.version:m.fail('VERSION_CONFLICT',409)
  value=unpack(row)
  if not accepted(value):m.fail('TASK_NOT_ARCHIVABLE',409)
  marks=value.get('archive_prompt_dismissed_for')
  marks=dict(marks) if isinstance(marks,dict) else {}
  changed=user['id'] not in marks
  if changed:
   marks[user['id']]=now();value['archive_prompt_dismissed_for']=marks
   m._cas(db,row,body.version,value)
   m._audit(db,'task_archive_prompt_dismissed',user,identifier)
  response={'contract_version':VERSION,'dismissed':True,'item':view(row,user)}
  return m._finish(db,key,signature,response,expected_authorization=db.info.get('employee_expected_authorization'))
 @application.post(prefix+'/tasks/{identifier}/ack')
 def acknowledge(identifier:str,body:m.KeyedVersion,user=Depends(employee),db=Depends(m.dbdep)):
  """Commit one acknowledgment for an eligible, unarchived owned task."""
  db.execute(text('BEGIN IMMEDIATE'));row=task(db,identifier,user)
  key,signature,replay=m._request(db,user,'employee-ack:'+identifier,body)
  if replay is not None:return replay
  value=unpack(row);m.reject_archived(value,user)
  if row.version!=body.version:m.fail('VERSION_CONFLICT',409)
  if value.get('acknowledgment') or value['status'] not in ('open','in_progress','returned'):m.fail('TASK_ACK_NOT_AVAILABLE',409)
  value['acknowledgment']={'at':now(),'actor':m.actor(user)};m._cas(db,row,row.version,value)
  from app.task_events import queue
  queue(db,row,'acknowledged',user);m._audit(db,'employee_task_acknowledged',user,row.id)
  return m._finish(db,key,signature,{'contract_version':VERSION,**view(row,user)},expected_authorization=db.info['employee_expected_authorization'])
 @application.get(prefix+'/tasks/{identifier}/ack-receipts/{idempotency_key}')
 def ack_receipt(identifier:str,idempotency_key:str,user=Depends(employee),db=Depends(m.dbdep)):
  """Recover a committed acknowledgment by request key without repeating it."""
  if not re.fullmatch(r'[A-Za-z0-9_-]{8,100}',idempotency_key):m.fail('INVALID_RECEIPT_KEY')
  task(db,identifier,user)
  # Query the original request identity; a missing receipt is not permission to replay.
  key=hashlib.sha256((user['id']+'\0employee-ack:'+identifier+'\0'+idempotency_key).encode()).hexdigest()
  row=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_idempotency',Record.dedup==key))
  if not row:m.fail('ACK_RECEIPT_NOT_FOUND_UNCONFIRMED',404)
  result=unpack(row)['response']
  if result.get('id')!=identifier:m.fail('RECEIPT_BINDING_INVALID',409)
  check(db)
  return {'contract_version':'employee-ack-receipt.v1','state':'committed','task_id':identifier,'idempotency_key':idempotency_key,'response':result}
 @application.post(prefix+'/tasks/{identifier}/progress')
 def update(identifier:str,body:m.Progress,user=Depends(employee),db=Depends(m.dbdep)):
  """Delegate owned-task progress to the existing engine with acknowledgment required."""
  if body.notify:m.fail('NOTIFICATIONS_DISABLED',403)
  task(db,identifier,user);db.info['employee_ack_required']=True;result=progress(identifier=identifier,body=body,user=user,db=db)
  return {'contract_version':VERSION,**result,'receipt':receipt(result)}
 @application.get(prefix+'/tasks/{identifier}/progress-receipts/{idempotency_key}')
 def progress_receipt(identifier:str,idempotency_key:str,user=Depends(employee),db=Depends(m.dbdep)):
  """Recover a bound progress response without reapplying the mutation."""
  if not re.fullmatch(r'[A-Za-z0-9_-]{8,100}',idempotency_key):m.fail('INVALID_RECEIPT_KEY')
  task(db,identifier,user)
  key=hashlib.sha256((user['id']+'\0progress:'+identifier+'\0'+idempotency_key).encode()).hexdigest()
  row=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_idempotency',Record.dedup==key))
  if not row:m.fail('PROGRESS_RECEIPT_NOT_FOUND_UNCONFIRMED',404)
  result=unpack(row)['response']
  if result.get('id')!=identifier:m.fail('RECEIPT_BINDING_INVALID',409)
  check(db)
  return {'contract_version':'employee-progress-receipt.v1','state':'committed','task_id':identifier,'idempotency_key':idempotency_key,'response':{'contract_version':VERSION,**result,'receipt':receipt(result)}}
 @application.get(prefix+'/requests')
 def list_requests(scope:str='all',limit:int|None=Query(None,ge=1,le=200),after_created:str|None=None,after_id:str|None=None,user=Depends(employee),db=Depends(m.dbdep)):
  """List owned task requests with archive scope and optional keyset pagination."""
  archived=m.scope_archived(scope)
  if limit is None:
   items=[{**m._view(row),**m.archive_state(unpack(row),user)} for row in candidates(db,user,('task_request',),archived=archived) if owned(unpack(row),user)]
   if len(items)>LIMIT:m.fail('EMPLOYEE_TASK_SET_TOO_LARGE',503)
   check(db)
   return {'items':items,'complete':True,'total':len(items)}
  rows,next_cursor,has_more=paged(db,user,('task_request',),archived=archived,limit=limit,after=(after_created,after_id),accept=lambda row:True)
  check(db)
  return {'items':[{**m._view(r),**m.archive_state(unpack(r),user)} for r in rows],'complete':not has_more,'total':None,'page_size':limit,'has_more':has_more,'next_created':next_cursor[0] if next_cursor else None,'next_id':next_cursor[1] if next_cursor else None}

 @application.get(prefix+'/requests/{identifier}')
 def request_detail(identifier:str,user=Depends(employee),db=Depends(m.dbdep)):
  """Return an owned task request with archive and attachment information."""
  row=m._get(db,identifier,'task_request',user)
  if not owned(unpack(row),user):m.fail('NOT_FOUND',404)
  from app.task_attachments import task_detail
  result={**m._view(row),**m.archive_state(unpack(row),user),**task_detail(db,identifier,user)}
  check(db)
  return result

 @application.post(prefix+'/requests/{identifier}/reply')
 def reply_request(identifier:str,body:m.Reply,user=Depends(employee),db=Depends(m.dbdep)):
  """Submit an owned request reply through the existing task engine."""
  db.execute(text('BEGIN IMMEDIATE'))
  row=m._get(db,identifier,'task_request',user)
  if not owned(unpack(row),user):m.fail('NOT_FOUND',404)
  reply=endpoints['/api/v1/demo-mvp/requests/{identifier}/reply']
  return reply(identifier=identifier,body=body,user=user,db=db)

 @application.get(prefix+'/requests/{identifier}/reply-receipts/{idempotency_key}')
 def reply_receipt(identifier:str,idempotency_key:str,user=Depends(employee),db=Depends(m.dbdep)):
  """Recover the committed reply only after checking employee ownership."""
  if not re.fullmatch(r'[A-Za-z0-9_-]{8,100}',idempotency_key):m.fail('INVALID_RECEIPT_KEY')
  row=m._get(db,identifier,'task_request',user)
  if not owned(unpack(row),user):m.fail('NOT_FOUND',404)
  key=hashlib.sha256((user['id']+'\0reply:'+identifier+'\0'+idempotency_key).encode()).hexdigest()
  saved=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_idempotency',Record.dedup==key))
  if not saved:m.fail('REQUEST_REPLY_NOT_FOUND_UNCONFIRMED',404)
  result=unpack(saved)['response']
  if result.get('id')!=identifier:m.fail('RECEIPT_BINDING_INVALID',409)
  check(db)
  return result

 @application.get(prefix+'/profile')
 async def profile(user=Depends(employee),db=Depends(m.dbdep)):
  """Return the owner's cached profile or a scoped actor fallback, then recheck session."""
  if user.get('access_scope'):
   result={'nickname':None,'display_name':user['name'],'avatar_url':None,'source':'unavailable','synced_at':None,'fallback_reason':'PROFILE_UNAVAILABLE'}
  else:
   cfg,ctl=personal_auth.policy();result=await provider.get(cfg,ctl,fallback=user['name'])
  check(db)
  return {'contract_version':VERSION,'employee_id':user['id'],**result}
 @application.get(prefix+'/messages')
 def listing_messages(user=Depends(employee),db=Depends(m.dbdep)):
  """Synchronize and return employee inbox state under the authorization commit guard."""
  db.execute(text('BEGIN IMMEDIATE'));sync_messages(db,user);result=messages(db,user)
  with authorization_commit(m.settings.state_dir):check(db);db.commit()
  return result
 @application.post(prefix+'/messages/bulk')
 def bulk(body:Bulk,user=Depends(employee),db=Depends(m.dbdep)):
  """Apply a revision-matched batch of inbox changes to visible messages only."""
  if len(set(body.ids))!=len(body.ids):m.fail('INVALID_MESSAGE_IDS')
  db.execute(text('BEGIN IMMEDIATE'));sync_messages(db,user)
  key,signature,replay=m._request(db,user,'employee-messages-bulk',body)
  if replay is not None:return replay
  before=messages(db,user)
  # Reject stale batch selections before applying any visible inbox mutation.
  if body.revision!=before['revision']:m.fail('MESSAGE_VERSION_CONFLICT',409)
  visible={v['id'] for v in before['items']}
  if any(identifier not in visible for identifier in body.ids):m.fail('NOT_FOUND',404)
  for row in inbox_rows(db,user):
   if row.id not in body.ids:continue
   v=unpack(row);v.update({'read':True,'read_at':now()} if body.action=='read' else {'hidden':True,'hidden_at':now()});m._cas(db,row,row.version,v)
  m._audit(db,'employee_messages_'+body.action,user,None,{'message_ids':body.ids})
  return m._finish(db,key,signature,messages(db,user),expected_authorization=db.info['employee_expected_authorization'])

 return employee
