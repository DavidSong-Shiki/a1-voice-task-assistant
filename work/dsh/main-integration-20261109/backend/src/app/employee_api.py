"""Self-only employee view over the existing owner SSO and task engine."""
import hashlib,json,re
from typing import Literal,Annotated
from fastapi import Depends,Request,Query
from pydantic import Field
from sqlalchemy import select,text
from app import demo_mvp as m
from app.models import Record,now
from app.service import unpack
from app.enterprise_directory import stable_id

VERSION='employee.v1';LIMIT=2000

def owned(value,user):
 a=value.get('assignee',{})
 if user.get('access_scope'):
  from app.delegate_grant import task_delegates
  from app.task_events import context
  if user['leader_actor'] not in task_delegates(value,context()[3]):return False
 return value.get('source_kind')==m.SOURCE and not value.get('acceptance_run_id') and a.get('id')==user['id'] and a.get('identity_evidence')=='dingtalk_readonly' and a.get('identity_organization_id')==user['identity_organization_id']

def task(db,identifier,user):
 row=m._get(db,identifier,'task',user)
 if not owned(unpack(row),user):m.fail('NOT_FOUND',404)
 return row

def tasks(db,user):
 result=[r for r in db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='task').order_by(Record.created_at.desc(),Record.id)) if owned(unpack(r),user)]
 if len(result)>LIMIT:m.fail('EMPLOYEE_TASK_SET_TOO_LARGE',503)
 return result

def reasons(value):
 from datetime import datetime,timezone
 if value['status']=='completed':return []
 result=[]
 if value.get('current_blockers',{}).get('state') in ('reported','legacy_unresolved'):result.append('blocked')
 if value.get('due_at') and not value.get('no_due'):
  seconds=(m.aware(value['due_at'])-datetime.now(timezone.utc)).total_seconds()
  if seconds<0:result.append('overdue')
  elif seconds<=172800:result.append('due_soon')
 if value['status']=='awaiting_acceptance':result.append('awaiting_acceptance')
 return result

def receipt(value):
 ack=value.get('acknowledgment')
 state='acknowledged' if ack else 'legacy_started' if value.get('progress') or value.get('reviews') or value.get('status')!='open' else 'unacknowledged'
 return {'state':state,'acknowledged_at':ack.get('at') if ack else None,'acknowledged_by':ack.get('actor') if ack else None}

def view(row):
 value=m._view(row);return {**value,'attention':reasons(value),'receipt':receipt(value)}

def inbox_rows(db,user,role="employee"):
 return [r for r in db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice')) if unpack(r).get(role+'_inbox') is True and unpack(r).get('recipient_id')==user['id'] and unpack(r).get('owner_scope_sha256')==user['owner_scope_sha256']]

def sync_messages(db,user):
 events=[]
 for row in tasks(db,user):
  v=unpack(row);history=v.get('command_history',[])
  title=(history[0].get('before',{}).get('title') if history else None) or v['title']
  events.append((row.id,'assignment',0,{'at':row.created_at,'title':'收到任务','text':title}))
  for i,item in enumerate(history):events.append((row.id,'instruction',i,{'at':item.get('at',row.created_at),'title':'指令已更新','text':item.get('after',{}).get('title',v['title'])}))
  for i,item in enumerate(v.get('reviews',[])):events.append((row.id,'review',i,{'at':item.get('updated_at',row.created_at),'title':'验收通过' if item['decision']=='accept' else '退回补充','text':item['reason']}))
 if len(events)>LIMIT:m.fail('EMPLOYEE_MESSAGE_SET_TOO_LARGE',503)
 existing={r.dedup for r in inbox_rows(db,user)}
 for task_id,kind,index,event in events:
  key='employee-inbox:'+hashlib.sha256(m.canonical([user['owner_scope_sha256'],user['id'],task_id,kind,index]).encode()).hexdigest()
  if key in existing:continue
  m._new(db,'mvp_notice',{'employee_inbox':True,'recipient_id':user['id'],'owner_scope_sha256':user['owner_scope_sha256'],'task_id':task_id,'message_type':kind,'title':event['title'],'message':event['text'],'occurred_at':event['at'],'read':False,'hidden':False,'delivery_verification':'workbench_only_no_external_send'},key)

def messages(db,user,role="employee"):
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
 revision:str=Field(pattern=r'^[a-f0-9]{64}$')
 action:Literal['read','clear']
 ids:list[Annotated[str,Field(min_length=36,max_length=36,pattern=r'^[a-f0-9-]{36}$')]]=Field(min_length=1,max_length=200)

def review_fence(db,req):
 """Bind the newly exposed existing leader-review action to its real session."""
 from app import personal_auth
 personal_auth.authenticate(db,req,m.settings.instance_id);_,ctl=personal_auth.policy()
 expected={k:ctl[k] for k in ('generation','configuration_sha256')}
 def guard():
  db.expire_all();personal_auth.authenticate(db,req,m.settings.instance_id);_,fresh=personal_auth.policy()
  row=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='personal_session',Record.dedup==personal_auth.sha(req.cookies.get(personal_auth.SESSION,''))))
  if not row or unpack(row).get('generation')!=expected['generation'] or any(fresh[k]!=expected[k] for k in expected):m.fail('AUTH_REQUIRED',401)
 guard();return expected,guard

def register(application,*,profile_provider=None):
 if m.settings.mode!='personal_pilot':return
 from app import personal_auth
 from app.personal_policy import scope_hash,authorization_commit
 from app.employee_profile import OwnerProfile
 provider=profile_provider or OwnerProfile()
 endpoints={r.path:r.endpoint for r in application.routes if hasattr(r,'endpoint')};progress=endpoints['/api/v1/demo-mvp/tasks/{identifier}/progress']
 def employee(req:Request,db=Depends(m.dbdep)):
  authenticated=personal_auth.authenticate(db,req,m.settings.instance_id)
  cfg,ctl=personal_auth.policy()
  delegated=authenticated.get('access_scope')
  from app.delegate_grant import employee_for_actor
  identifier=employee_for_actor(authenticated['id']) if delegated else stable_id('user',cfg['organization_id'],cfg['owner_user_id'])
  db.info.pop('delegate_assignee',None)
  from app.admin_center import member_access
  access=member_access(db,identifier)
  if not access['enabled']:m.fail('MEMBER_DISABLED',403)
  if access['role']=='viewer' and req.method not in ('GET','HEAD','OPTIONS'):m.fail('MEMBER_READ_ONLY',403)
  name=authenticated['name'];department=None
  from app.enterprise_directory import current,public_employee
  try:
   _,_,_,snapshot=current(db);p=snapshot['payload']['employees'].get(identifier)
   if p and p['availability']=='present' and not snapshot['synthetic']:
    name=p['name'];deps=public_employee(p,snapshot['payload'])['departments'];department=deps[0]['name'] if len(deps)==1 else None
  except ValueError:pass
  user={'id':identifier,'role':'employee','name':name,'department':department,'identity_kind':'dingtalk_personal_pilot','organization_id':m.ORG,'identity_organization_id':cfg['organization_id'],'owner_scope_sha256':scope_hash(cfg)}
  if delegated:user.update(access_scope=delegated,leader_actor=authenticated['id'],actor_binding_sha256=authenticated['actor_binding_sha256'])
  expected={'generation':ctl['generation'],'configuration_sha256':ctl['configuration_sha256']}
  def session_guard():
   # Re-read the actual session after async/profile work or transactional writes.
   # Policy generation alone does not detect a concurrent single-session logout.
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
  _,ctl=personal_auth.policy();old=db.info['employee_expected_authorization']
  if any(ctl[k]!=old[k] for k in old):m.fail('AUTH_REQUIRED',401)
  db.info['employee_commit_guard']()
 from app.task_attachments import register as register_attachments
 register_attachments(application,'employee',employee)
 prefix='/api/v1/employee'
 @application.get(prefix+'/session')
 def session(user=Depends(employee)):
  from app.owner_push import policy,effective_role_enabled
  enabled=effective_role_enabled(policy()[2],'employee')
  return {'contract_version':VERSION,'mode':'personal_pilot','scope':'self','organization':{'id':user['identity_organization_id']},'user':{k:user[k] for k in ('id','role','name','department','identity_kind','access_scope','actor_binding_sha256') if k in user},'can_switch_to_leader':True,'external_notifications_enabled':enabled,'notification_scope':'verified_two_person_self' if user.get('access_scope') else 'verified_owner_only','other_employee_delivery_enabled':False,'capabilities':{'tasks':True,'progress':True,'messages':True,'profile':True,'ack':True},'csrf_cookie':personal_auth.CSRF}
 @application.get(prefix+'/tasks')
 def listing(q:str=Query('',max_length=200),status:str='all',attention:str='all',user=Depends(employee),db=Depends(m.dbdep)):
  if status not in ('all','open','in_progress','returned','awaiting_acceptance','completed') or attention not in ('all','needs_attention'):m.fail('INVALID_TASK_FILTER')
  items=[]
  for row in tasks(db,user):
   v=view(row);content='\n'.join([v['title'],v.get('description') or '',v.get('current_blockers',{}).get('text') or '',*[p.get('content','')+' '+(p.get('artifact') or '') for p in v.get('progress',[])],*[h.get('after',{}).get('title','') for h in v.get('command_history',[])],*[r['reason'] for r in v.get('reviews',[])]])
   if (status=='all' or v['status']==status) and (attention=='all' or v['attention']) and q.casefold() in content.casefold():items.append(v)
  check(db);return {'contract_version':VERSION,'items':items,'complete':True,'total':len(items)}
 @application.get(prefix+'/tasks/{identifier}')
 def detail(identifier:str,user=Depends(employee),db=Depends(m.dbdep)):
  from app.task_attachments import task_detail
  result=view(task(db,identifier,user))
  result.update(task_detail(db,identifier,user))
  check(db);return {'contract_version':VERSION,**result}
 @application.post(prefix+'/tasks/{identifier}/ack')
 def acknowledge(identifier:str,body:m.KeyedVersion,user=Depends(employee),db=Depends(m.dbdep)):
  db.execute(text('BEGIN IMMEDIATE'));row=task(db,identifier,user)
  key,signature,replay=m._request(db,user,'employee-ack:'+identifier,body)
  if replay is not None:return replay
  value=unpack(row)
  if row.version!=body.version:m.fail('VERSION_CONFLICT',409)
  if value.get('acknowledgment') or value['status'] not in ('open','in_progress','returned'):m.fail('TASK_ACK_NOT_AVAILABLE',409)
  value['acknowledgment']={'at':now(),'actor':m.actor(user)};m._cas(db,row,row.version,value)
  from app.task_events import queue
  queue(db,row,'acknowledged',user);m._audit(db,'employee_task_acknowledged',user,row.id)
  return m._finish(db,key,signature,{'contract_version':VERSION,**view(row)},expected_authorization=db.info['employee_expected_authorization'])
 @application.get(prefix+'/tasks/{identifier}/ack-receipts/{idempotency_key}')
 def ack_receipt(identifier:str,idempotency_key:str,user=Depends(employee),db=Depends(m.dbdep)):
  if not re.fullmatch(r'[A-Za-z0-9_-]{8,100}',idempotency_key):m.fail('INVALID_RECEIPT_KEY')
  task(db,identifier,user)
  key=hashlib.sha256((user['id']+'\0employee-ack:'+identifier+'\0'+idempotency_key).encode()).hexdigest()
  row=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_idempotency',Record.dedup==key))
  if not row:m.fail('ACK_RECEIPT_NOT_FOUND_UNCONFIRMED',404)
  result=unpack(row)['response']
  if result.get('id')!=identifier:m.fail('RECEIPT_BINDING_INVALID',409)
  check(db)
  return {'contract_version':'employee-ack-receipt.v1','state':'committed','task_id':identifier,'idempotency_key':idempotency_key,'response':result}
 @application.post(prefix+'/tasks/{identifier}/progress')
 def update(identifier:str,body:m.Progress,user=Depends(employee),db=Depends(m.dbdep)):
  if body.notify:m.fail('NOTIFICATIONS_DISABLED',403)
  task(db,identifier,user);db.info['employee_ack_required']=True;result=progress(identifier=identifier,body=body,user=user,db=db)
  return {'contract_version':VERSION,**result,'receipt':receipt(result)}
 @application.get(prefix+'/tasks/{identifier}/progress-receipts/{idempotency_key}')
 def progress_receipt(identifier:str,idempotency_key:str,user=Depends(employee),db=Depends(m.dbdep)):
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
 def list_requests(user=Depends(employee),db=Depends(m.dbdep)):
  records=db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='task_request').order_by(Record.created_at.desc()))
  items=[m._view(row) for row in records if owned(unpack(row),user)]
  if len(items)>LIMIT:m.fail('EMPLOYEE_TASK_SET_TOO_LARGE',503)
  check(db)
  return {'items':items,'complete':True,'total':len(items)}

 @application.get(prefix+'/requests/{identifier}')
 def request_detail(identifier:str,user=Depends(employee),db=Depends(m.dbdep)):
  row=m._get(db,identifier,'task_request',user)
  if not owned(unpack(row),user):m.fail('NOT_FOUND',404)
  from app.task_attachments import task_detail
  result={**m._view(row),**task_detail(db,identifier,user)}
  check(db)
  return result

 @application.post(prefix+'/requests/{identifier}/reply')
 def reply_request(identifier:str,body:m.Reply,user=Depends(employee),db=Depends(m.dbdep)):
  db.execute(text('BEGIN IMMEDIATE'))
  row=m._get(db,identifier,'task_request',user)
  if not owned(unpack(row),user):m.fail('NOT_FOUND',404)
  reply=endpoints['/api/v1/demo-mvp/requests/{identifier}/reply']
  return reply(identifier=identifier,body=body,user=user,db=db)

 @application.get(prefix+'/requests/{identifier}/reply-receipts/{idempotency_key}')
 def reply_receipt(identifier:str,idempotency_key:str,user=Depends(employee),db=Depends(m.dbdep)):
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
  if user.get('access_scope'):
   result={'nickname':None,'display_name':user['name'],'avatar_url':None,'source':'unavailable','synced_at':None,'fallback_reason':'PROFILE_UNAVAILABLE'}
  else:
   cfg,ctl=personal_auth.policy();result=await provider.get(cfg,ctl,fallback=user['name'])
  check(db)
  return {'contract_version':VERSION,'employee_id':user['id'],**result}
 @application.get(prefix+'/messages')
 def listing_messages(user=Depends(employee),db=Depends(m.dbdep)):
  db.execute(text('BEGIN IMMEDIATE'));sync_messages(db,user);result=messages(db,user)
  with authorization_commit(m.settings.state_dir):check(db);db.commit()
  return result
 @application.post(prefix+'/messages/bulk')
 def bulk(body:Bulk,user=Depends(employee),db=Depends(m.dbdep)):
  if len(set(body.ids))!=len(body.ids):m.fail('INVALID_MESSAGE_IDS')
  db.execute(text('BEGIN IMMEDIATE'));sync_messages(db,user)
  key,signature,replay=m._request(db,user,'employee-messages-bulk',body)
  if replay is not None:return replay
  before=messages(db,user)
  if body.revision!=before['revision']:m.fail('MESSAGE_VERSION_CONFLICT',409)
  visible={v['id'] for v in before['items']}
  if any(identifier not in visible for identifier in body.ids):m.fail('NOT_FOUND',404)
  for row in inbox_rows(db,user):
   if row.id not in body.ids:continue
   v=unpack(row);v.update({'read':True,'read_at':now()} if body.action=='read' else {'hidden':True,'hidden_at':now()});m._cas(db,row,row.version,v)
  m._audit(db,'employee_messages_'+body.action,user,None,{'message_ids':body.ids})
  return m._finish(db,key,signature,messages(db,user),expected_authorization=db.info['employee_expected_authorization'])

 return employee
