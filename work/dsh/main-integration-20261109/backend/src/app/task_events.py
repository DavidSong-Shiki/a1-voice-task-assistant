"""Transactional task changes produce existing inbox records and an independent push outbox.
Business write paths queue events, then flush them within their transaction.
Verified routing and authorization revisions must gate inbox and external delivery."""
import hashlib
from sqlalchemy import select
from app import demo_mvp as m
from app.models import Record,now
from app.service import unpack

EMPLOYEE_EVENTS={'assignment','instruction','returned','accepted'}
LEADER_EVENTS={'acknowledged','progress','submitted','member_departed'}
TITLES={'member_departed':'员工离职待处理','assignment':'收到任务','instruction':'指令已更新','returned':'任务已退回补充','accepted':'任务已验收完成','acknowledged':'员工已接收任务','progress':'员工更新进度','submitted':'待领导验收'}

def context():
 """Return the active policy, authorization control, scope hash and stable owner ID."""
 from app.personal_auth import policy
 from app.personal_policy import scope_hash
 from app.enterprise_directory import stable_id
 cfg,ctl=policy();scope=scope_hash(cfg)
 return cfg,ctl,scope,stable_id('user',cfg['organization_id'],cfg['owner_user_id'])

def binding():
 """Hash the scope and authorization revision into one policy binding."""
 _,ctl,scope,_=context()
 return hashlib.sha256(m.canonical([scope,ctl['generation'],ctl['configuration_sha256']]).encode()).hexdigest()

def queue(db,row,kind,user,*,attachment_ids=()):
 """Buffer a supported task event for transactional notice creation during flush."""
 if m.settings.mode!='personal_pilot' or row.kind not in ('task','task_request'):
  if attachment_ids:m.fail('FEATURE_DISABLED',403)
  return
 if row.kind=='task_request' and (kind not in ('assignment','submitted') or attachment_ids and kind!='submitted'):m.fail('INVALID_TASK_EVENT')
 if kind not in EMPLOYEE_EVENTS|LEADER_EVENTS:m.fail('INVALID_TASK_EVENT')
 db.info.setdefault('task_event_buffer',[]).append(({'task_id':row.id,'version':row.version,'type':kind,'actor':m.actor(user),**({'resource_kind':'task_request'} if row.kind=='task_request' else {})},user,attachment_ids))

def flush(db):
 """Persist deduplicated events, attachment links, inbox notices and eligible push entries."""
 pending=db.info.pop('task_event_buffer',[])
 if not pending:return
 cfg,ctl,scope,owner=context()
 for item,user,attachment_ids in pending:
  row=db.get(Record,item['task_id']);v=unpack(row) if row else {}
  if not row or row.kind not in ('task','task_request') or v.get('source_kind')!=m.SOURCE or v.get('acceptance_run_id'):
   if attachment_ids:m.fail('ATTACHMENT_NOT_FOUND',404)
   continue
  # Scope, event type and task version make repeated flushes idempotent.
  key='task-event:'+hashlib.sha256(m.canonical([scope,row.id,item['type'],item['version']]).encode()).hexdigest()
  if db.scalar(select(Record.id).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice',Record.dedup==key)):continue
  role='employee' if item['type'] in EMPLOYEE_EVENTS else 'leader'
  recipient,target,revisions=route(db,cfg,owner,v,role)
  if revisions:item['trial_grant_versions']=revisions
  eligible=recipient is not None
  title=TITLES[item['type']];text=v['title']
  if item['type']=='accepted':
   leader=(item.get('actor') or {}).get('name') or '领导'
   text=leader+'已确认「'+str(v.get('title') or '任务')+'」完成，任务已正式结束。可在 A1 中归档。'
  if item['type']=='returned':
   leader=(item.get('actor') or {}).get('name') or '领导'
   reason=str(((v.get('reviews') or [{}])[-1] or {}).get('reason') or '')
   text=leader+'已退回「'+str(v.get('title') or '任务')+'」，请补充后重新提交。'+(('退回说明：'+reason) if reason else '')
  if item['type']=='progress':text+=' · '+str(v.get('progress_percent',0))+'%（仍在处理）'
  if row.kind=='task_request':
   title='收到汇报请求' if item['type']=='assignment' and v['request_kind']=='report' else ('收到确认请求' if item['type']=='assignment' else '收到事项回复')
  elif item['type']=='submitted':text+=' · 已提交成果，等待验收'
  event=m._new(db,'mvp_notice',{'task_event_record':True,**item,'owner_scope_sha256':scope,'authorization_generation':ctl['generation'],'authorization_configuration_sha256':ctl['configuration_sha256'],'recipient_role':role,'recipient_id':recipient if eligible else None,'owner_recipient_eligible':eligible,'occurred_at':now(),'title':title,'task_title':v['title'],'message':text},key)
  # Attachment state and its event must commit together with the surrounding write.
  if attachment_ids:
   from app.task_attachments import link
   link(db,row.id,event,user,attachment_ids)
  if not eligible:
   # No inbox without a verified route. The one exception is the explicit,
   # default-off accepted-completion switch, which may enqueue the assignee only
   # after re-verifying identity and the current non-synthetic directory.
   if item['type']=='accepted' and role=='employee':
    from app.owner_push import accepted_receiver_enabled, accepted_receiver_target, enqueue, policy
    receiver=accepted_receiver_target(db,cfg,v)
    if receiver and receiver!=owner and accepted_receiver_enabled(policy()[2]):enqueue(db,event,['employee'],receiver,ctl)
   continue
  if role=='employee':
   kind='assignment' if item['type']=='assignment' else 'instruction' if item['type']=='instruction' else 'review'
   index=0 if kind=='assignment' else len(v.get('command_history',[]))-1 if kind=='instruction' else len(v.get('reviews',[]))-1
   notice_key='employee-inbox:'+hashlib.sha256(m.canonical([scope,recipient,row.id,kind,index]).encode()).hexdigest()
  else:kind=item['type'];notice_key='leader-inbox:'+hashlib.sha256(m.canonical([scope,recipient,event.id]).encode()).hexdigest()
  if not db.scalar(select(Record.id).where(Record.organization_id==m.ORG,Record.kind=='mvp_notice',Record.dedup==notice_key)):
   m._new(db,'mvp_notice',{role+'_inbox':True,'recipient_id':recipient,'owner_scope_sha256':scope,'task_id':row.id,'event_id':event.id,'message_type':kind,'title':title,'message':text,'occurred_at':unpack(event)['occurred_at'],'read':False,'hidden':False,'delivery_verification':'workbench_persisted_external_unverified'},notice_key)
  if target and (not (v.get('two_person_actor') or v.get('trial_pair')) or revisions):
   from app.owner_push import enqueue
   enqueue(db,event,[role],target,ctl)
  elif not target and recipient!=owner:
   # In-app notices above are always written for verified members. The external
   # push switches are independent and default off. The accepted-completion
   # switch keeps its original meaning for an ordinary receiver; the member
   # switch covers the remaining member events.
   from app.owner_push import accepted_receiver_enabled,accepted_receiver_target,enqueue,member_receiver_enabled,member_receiver_target,policy
   p=policy()[2];receiver=None
   if item['type']=='accepted' and role=='employee' and accepted_receiver_enabled(p):
    receiver=accepted_receiver_target(db,cfg,v)
   if receiver is None and member_receiver_enabled(p):
    receiver=member_receiver_target(db,cfg,v,role)
   if receiver==recipient:enqueue(db,event,[role],receiver,ctl)


def route(db,cfg,owner,task,role,*,departure_case=None):
 """Map a task role to its inbox and, for the approved pair, its push target."""
 from app.delegate_grant import active, employee_for_actor, task_delegates
 if departure_case is not None:
  from app.member_employment import directory_id
  decider=departure_case.get('decider_id')
  physical=directory_id(decider)
  if physical==owner:decider='pilot-owner'
  elif physical and physical.startswith('dt-user-'):
   from app.delegate_grant import actor_for_employee
   actor=actor_for_employee(physical)
   decider=actor if active(db,cfg,actor) else physical
  return decider,physical,None
 creator=task.get('created_by',{}).get('id')
 assignee=task.get('assignee',{})
 verified=(assignee.get('identity_evidence')=='dingtalk_readonly'
           and assignee.get('identity_organization_id')==cfg['organization_id'])
 peers=task_delegates(task,owner) if verified else ()
 if peers:
  grants={actor:active(db,cfg,actor) for actor in peers}
  revisions={actor:grant[1] for actor,grant in grants.items() if grant} if all(grants.values()) else None
  inbox=assignee['id'] if role=='employee' else creator
  physical=assignee['id'] if role=='employee' else (owner if creator=='pilot-owner' else employee_for_actor(creator))
  return inbox,physical,revisions
 if creator=='pilot-owner':
  if role=='leader':return creator,owner if verified and assignee.get('id')==owner else None,None
  if verified and assignee.get('id')==owner:return owner,owner,None
  if verified:return assignee['id'],None,None
 if role=='employee' and verified:
  return assignee['id'],None,None
 if role=='leader' and isinstance(creator,str) and creator.startswith('dt-user-'):
  return creator,None,None
 return None,None,None
