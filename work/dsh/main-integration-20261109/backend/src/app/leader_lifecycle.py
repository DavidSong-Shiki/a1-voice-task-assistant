"""Register leader inbox, revision, snapshot and read-only push-state routes.
These routes project existing task/message storage and reuse employee authorization.
Snapshot responses must validate both role guards and detect visible revision changes.
"""
import hashlib,re
from typing import Literal
from fastapi import Depends,Request
from fastapi.responses import JSONResponse
from sqlalchemy import and_,func,or_,select,text
from sqlalchemy.orm import aliased
from app import demo_mvp as m,personal_auth
from app.models import Record,now
from app.service import unpack
from app.employee_api import Bulk,inbox_rows,messages,review_fence

class LeaderBulk(Bulk):
 """Extend inbox batch actions with leader pin and unpin operations."""
 action:Literal['read','clear','pin','unpin']

def visible_revision(db,user,role):
 """Hash record versions visible to one role plus the current authorization identity."""
 from app.task_events import context
 cfg,ctl,scope,owner_id=context()
 employee_id=user['id'] if role=='employee' else owner_id
 actor_id=user['id']
 # Hash only role-visible rows so hidden work cannot drive another actor's polling state.
 field=lambda path:func.json_extract(Record.data,path)
 creator=field('$.created_by.id')==actor_id
 source=field('$.source_kind')==m.SOURCE

 def employee_task(record):
  """Build the SQL visibility predicate for employee tasks, including delegate pair rules."""
  value=lambda path:func.json_extract(record.data,path)
  pair=True
  if user.get('leader_actor'):
   creator=value('$.created_by.id')
   creator_actor=value('$.trial_pair[0]')
   pair=or_(and_(func.coalesce(value('$.two_person_actor'),'')=='',
                     or_(value('$.trial_pair').is_(None),value('$.trial_pair')=='[]')),
            and_(value('$.two_person_actor')==user['leader_actor'],creator=='pilot-owner'),
            and_(creator==creator_actor,creator.like('pilot-delegate-%'),creator!=user['leader_actor'],
                 value('$.trial_pair[1]')==user['leader_actor'],value('$.trial_pair[2]').is_(None)))
  return and_(pair,record.kind.in_(('task','task_request')),value('$.source_kind')==m.SOURCE,
              or_(value('$.acceptance_run_id').is_(None),value('$.acceptance_run_id')==''),
              value('$.assignee.id')==employee_id,value('$.assignee.identity_evidence')=='dingtalk_readonly',
              value('$.assignee.identity_organization_id')==cfg['organization_id'])

 not_hidden=func.coalesce(field('$.hidden'),0)==0
 inbox=and_(field(f'$.{role}_inbox')==1,field('$.recipient_id')==actor_id,
            field('$.owner_scope_sha256')==scope,not_hidden)
 if role=='employee':
  target=aliased(Record)
  task_visible=select(target.id).where(target.id==field('$.task_id'),target.organization_id==m.ORG,employee_task(target)).exists()
  inbox=and_(inbox,task_visible if user.get('leader_actor') else or_(field('$.message_type').is_(None),
                      field('$.message_type').not_in(('reminder','supplemental_instruction')),task_visible))
 outbox=and_(field('$.owner_push_outbox')==1,field('$.owner_scope_sha256')==scope,
             field('$.recipient_stable_id')==employee_id,field('$.roles[0]')==role)
 notices=and_(Record.kind=='mvp_notice',inbox if user.get('access_scope') and role=='leader' else or_(inbox,outbox))
 if role=='leader':
  work=and_(Record.kind.in_(('task','task_request','input','leader_recording','mvp_minutes_import','mvp_batch','mvp_source_policy')),source,creator)
  attention=and_(Record.kind=='leader_attention_event',source,creator,
                 field('$.owner_id')==actor_id,field('$.owner_scope_sha256')==scope,not_hidden)
  directory=and_(Record.kind=='leader_directory_control',field('$.owner_scope_sha256')==scope)
  visible=or_(work,notices,attention,directory)
 else:visible=or_(employee_task(Record),notices)
 attachment_task=aliased(Record)
 attached_task_scope=employee_task(attachment_task) if role=='employee' else and_(
  attachment_task.kind=='task',func.json_extract(attachment_task.data,'$.created_by.id')==actor_id)
 attached_visible=select(attachment_task.id).where(
  attachment_task.id==field('$.task_id'),attachment_task.organization_id==m.ORG,attached_task_scope).exists()
 visible=or_(visible,and_(Record.kind=='task_attachment',field('$.state')=='linked',
                         field('$.owner_scope_sha256')==scope,attached_visible))
 digest=hashlib.sha256(m.canonical([scope,ctl['generation'],ctl['configuration_sha256'],role]).encode())
 for identifier,version in db.execute(select(Record.id,Record.version).where(
      Record.organization_id==m.ORG,visible).order_by(Record.id)):
  digest.update(f'\0{identifier}:{version}'.encode())
 return digest.hexdigest()

def register(app,employee_auth):
 """Register guarded inbox, revision, snapshot, receipt and related workbench routes."""
 def owner(req:Request,db=Depends(m.dbdep)):
  """Authenticate a workspace actor and install policy/session commit guards."""
  user=personal_auth.authenticate(db,req,m.settings.instance_id);m._workspace(user)
  from app.personal_policy import scope_hash
  cfg,_=personal_auth.policy();user['owner_scope_sha256']=scope_hash(cfg)
  expected,guard=review_fence(db,req);db.info['employee_expected_authorization']=expected;db.info['employee_commit_guard']=guard
  return user
 # Capture each role's guard before the other dependency updates db.info.
 def snapshot_owner(user=Depends(owner),db=Depends(m.dbdep)):
  """Capture the leader's guard before employee dependencies replace shared session metadata."""
  return user,db.info['employee_commit_guard']
 @app.get('/api/v1/leader/workbench-snapshot')
 def workbench_snapshot(leader_scope=Depends(snapshot_owner),employee=Depends(employee_auth),db=Depends(m.dbdep)):
  """Return both roles' work only when revisions and both session guards remain valid."""
  from app.leader_console import scoped_items
  from app.employee_api import tasks,view,owned,LIMIT
  user,leader_guard=leader_scope
  employee_guard=db.info['employee_commit_guard']
  before=[visible_revision(db,user,'leader'),visible_revision(db,employee,'employee')]
  outgoing=scoped_items(db,user)
  incoming=[view(row,employee) for row in tasks(db,employee)]
  requests=[m._view(row) for row in db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='task_request').order_by(Record.created_at.desc())) if owned(unpack(row),employee)]
  if len(requests)>LIMIT:m.fail('EMPLOYEE_TASK_SET_TOO_LARGE',503)
  after=[visible_revision(db,user,'leader'),visible_revision(db,employee,'employee')]
  # Do not return independent reads as one snapshot if visible data changed between them.
  if before!=after:m.fail('WORKBENCH_SNAPSHOT_CHANGED',409)
  leader_guard();employee_guard()
  return JSONResponse({'contract_version':'workbench.snapshot.v1','revision':':'.join(after),
   'outgoing':outgoing,'tasks':incoming,'requests':requests,'complete':True,
   'totals':{'outgoing':len(outgoing),'tasks':len(incoming),'requests':len(requests)}},headers={'Cache-Control':'no-store'})
 from app.task_attachments import register as register_attachments
 register_attachments(app,'leader',owner)
 for role in ('leader','employee'):
  def make_revision(role,auth):
   """Bind a role and authentication dependency to its revision endpoint."""
   def revision(user=Depends(auth),db=Depends(m.dbdep)):
    """Return the visible revision after revalidating the current session."""
    value=visible_revision(db,user,role);db.info['employee_commit_guard']()
    return JSONResponse({'revision':value},headers={'Cache-Control':'no-store'})
   return revision
  app.add_api_route('/api/v1/'+role+'/revision',make_revision(role,employee_auth if role=='employee' else owner),methods=['GET'])
 from app.leader_task_messages import register as register_task_messages
 register_task_messages(app,owner)
 @app.get('/api/v1/leader/messages')
 def listing(user=Depends(owner),db=Depends(m.dbdep)):
  """Return leader inbox state after validating the current session."""
  result=messages(db,user,'leader');db.info['employee_commit_guard']();return result
 @app.post('/api/v1/leader/messages/bulk')
 def bulk(body:LeaderBulk,user=Depends(owner),db=Depends(m.dbdep)):
  """Apply one visible, revision-matched leader inbox batch under a write transaction."""
  if len(set(body.ids))!=len(body.ids):m.fail('INVALID_MESSAGE_IDS')
  db.execute(text('BEGIN IMMEDIATE'));key,signature,replay=m._request(db,user,'leader-messages-bulk',body)
  if replay is not None:
   db.info['employee_commit_guard']();return replay
  before=messages(db,user,'leader')
  if body.revision!=before['revision']:m.fail('MESSAGE_VERSION_CONFLICT',409)
  visible={x['id'] for x in before['items']}
  if any(identifier not in visible for identifier in body.ids):m.fail('NOT_FOUND',404)
  at=now()
  for row in inbox_rows(db,user,'leader'):
   if row.id not in body.ids:continue
   value=unpack(row)
   if body.action=='read':value.update(read=True,read_at=at)
   elif body.action=='clear':value.update(hidden=True,hidden_at=at)
   else:
    pinned=value.get('pinned_at')
    if bool(pinned)==(body.action=='pin'):continue
    value['pinned_at']=at if body.action=='pin' else None
   m._cas(db,row,row.version,value)
  m._audit(db,'leader_messages_'+body.action,user,None,{'message_ids':body.ids})
  return m._finish(db,key,signature,messages(db,user,'leader'),expected_authorization=db.info['employee_expected_authorization'])
 @app.get('/api/v1/leader/tasks/{identifier}/review-receipts/{idempotency_key}')
 def receipt(identifier:str,idempotency_key:str,user=Depends(owner),db=Depends(m.dbdep)):
  """Look up an existing creator-scoped review receipt without reapplying the review."""
  if not re.fullmatch('[a-f0-9-]{36}',idempotency_key):m.fail('INVALID_RECEIPT_KEY')
  m._get(db,identifier,'task',user,creator_only=True)
  key=hashlib.sha256((user['id']+'\0review:'+identifier+'\0'+idempotency_key).encode()).hexdigest()
  row=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_idempotency',Record.dedup==key))
  if not row:m.fail('REVIEW_RECEIPT_NOT_FOUND_UNCONFIRMED',404)
  value=unpack(row)
  if value.get('response',{}).get('id')!=identifier:m.fail('RECEIPT_BINDING_INVALID',409)
  db.info['employee_commit_guard']()
  return {'contract_version':'review-receipt.v1','task_id':identifier,'idempotency_key':idempotency_key,'state':'committed','request_sha256':value['signature'],'response':value['response']}
 for role in ('leader','employee'):
  def make_bulk_receipt(role,auth):
   """Bind a role and authentication dependency to a message-batch receipt lookup."""
   def bulk_receipt(idempotency_key:str,user=Depends(auth),db=Depends(m.dbdep)):
    """Return the committed role/actor-bound message-batch response by request key."""
    if not re.fullmatch('[a-f0-9-]{36}',idempotency_key):m.fail('INVALID_RECEIPT_KEY')
    actor_id=user['id']
    route=role+'-messages-bulk'
    key=hashlib.sha256((actor_id+'\0'+route+'\0'+idempotency_key).encode()).hexdigest()
    row=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_idempotency',Record.dedup==key))
    if not row:m.fail('MESSAGE_RECEIPT_NOT_FOUND_UNCONFIRMED',404)
    value=unpack(row);db.info['employee_commit_guard']()
    return {'contract_version':'message-bulk-receipt.v1','role':role,'idempotency_key':idempotency_key,'state':'committed','request_sha256':value['signature'],'response':value['response']}
   return bulk_receipt
  app.add_api_route('/api/v1/'+role+'/messages/bulk-receipts/{idempotency_key}',make_bulk_receipt(role,employee_auth if role=='employee' else owner),methods=['GET'])
 from app import owner_push
 for role in ('leader','employee'):
  def make_status(role,auth):
   """Bind role-specific authorization to a read-only push-status endpoint."""
   def status(user=Depends(auth),db=Depends(m.dbdep)):
    """Project role-scoped push status and recheck session validity."""
    result=owner_push.status(db,role,recipient=user['id'] if user.get('leader_actor') else None,actor_binding=user.get('actor_binding_sha256'));db.info['employee_commit_guard']();return result
   return status
  def make_receipts(role,auth):
   """Bind role-specific authorization to a read-only push-receipts endpoint."""
   def receipt_list(user=Depends(auth),db=Depends(m.dbdep)):
    """Return scoped push receipts after revalidating the session."""
    result=owner_push.receipts(db,role,recipient=user['id'] if user.get('leader_actor') else None);db.info['employee_commit_guard']();return result
   return receipt_list
  app.add_api_route('/api/v1/'+role+'/push/status',make_status(role,employee_auth if role=='employee' else owner),methods=['GET'])
  app.add_api_route('/api/v1/'+role+'/push/receipts',make_receipts(role,employee_auth if role=='employee' else owner),methods=['GET'])

 from app import unified_tasks
 unified_tasks.register(app,snapshot_owner,employee_auth)

 from app import user_feedback
 user_feedback.register(app,owner)
