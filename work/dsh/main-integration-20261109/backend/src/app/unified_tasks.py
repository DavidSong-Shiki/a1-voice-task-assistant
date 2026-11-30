"""Unified read-only task surface over existing authorized role views.
The workbench reads sent and received tasks through the registered tasks API.
Role guards and visible revisions must remain valid before returning a snapshot."""
from datetime import datetime,timezone
from fastapi import Depends,HTTPException
from fastapi.responses import JSONResponse
from app import demo_mvp as m,employee_api,leader_console,leader_lifecycle
from app.service import unpack
from app.models import Record
from app import member_departure as departure


def received_attention(value):
 """Preserve supplied attention or derive overdue and two-day deadline warnings."""
 if 'attention' in value:return value['attention']
 if value.get('status') in ('completed','replied','cancelled','terminated') or not value.get('due_at'):return []
 due=(m.aware(value['due_at'])-datetime.now(timezone.utc)).total_seconds()
 return ['overdue'] if due<0 else ['due_soon'] if due<=172800 else []


def register(app,snapshot_owner,employee_auth):
 """Register unified reads backed by role authorization and departure views."""
 departure.register_resolution(app,snapshot_owner,employee_auth)
 @app.get('/api/v1/tasks')
 def listing(scope:str='all',leader_scope=Depends(snapshot_owner),employee=Depends(employee_auth),db=Depends(m.dbdep)):
  """Merge sent and received tasks into a guarded, revision-consistent complete list."""
  user,leader_guard=leader_scope
  employee_guard=db.info['employee_commit_guard']
  archived=m.scope_archived(scope)
  before=[leader_lifecycle.visible_revision(db,user,'leader'),leader_lifecycle.visible_revision(db,employee,'employee')]
  outgoing=leader_console.scoped_items(db,user,archived)
  incoming=[employee_api.view(row,employee) for row in employee_api.tasks(db,employee,archived=archived)]
  requests=[{**m._view(row),**m.archive_state(unpack(row),employee)} for row in employee_api.candidates(db,employee,('task_request',),archived=archived) if employee_api.owned(unpack(row),employee)]
  if len(requests)>employee_api.LIMIT:m.fail('EMPLOYEE_TASK_SET_TOO_LARGE',503)
  items={}
  for value in outgoing:
   items[value['id']]={**value,'status':'pending_reply' if value.get('kind')!='execution' and value['status']=='open' else value['status'],'relationship':'sent','sent_by_me':value.get('created_by',{}).get('id')==user['id']}
  for value in incoming+requests:
   items[value['id']]={**value,'attention':received_attention(value),'kind':value.get('request_kind') or 'execution','status':'pending_reply' if value.get('request_kind') and value['status']=='open' else value['status'],'relationship':'received','sent_by_me':value.get('created_by',{}).get('id')==user['id']}
  case_map={}
  for case in reversed(departure.visible_cases(db,user)):
   identifier=unpack(case)['task_id'];case_map[identifier]=case
   if identifier not in items:
    row=db.get(Record,identifier)
    if row and row.organization_id==m.ORG and row.kind in ('task','task_request'):
     value=m._view(row)
     if archived is not None and bool(m.archive_mark(value,user))!=archived:continue
     items[identifier]={**value,**m.archive_state(value,user),'kind':value.get('request_kind') or 'execution','status':'pending_reply' if row.kind=='task_request' and value['status']=='open' else value['status'],'attention':received_attention(value),'relationship':'sent','sent_by_me':value.get('created_by',{}).get('id')==user['id']}
  for identifier,value in items.items():
   value['departure_case']=departure.summary(db,case_map[identifier]) if identifier in case_map else None
  ordered=sorted(items.values(),key=lambda value:value['id'])
  ordered.sort(key=lambda value:value.get('created_at') or '',reverse=True)
  after=[leader_lifecycle.visible_revision(db,user,'leader'),leader_lifecycle.visible_revision(db,employee,'employee')]
  # Reject a mixed snapshot if either role's visible task revision changed during assembly.
  if before!=after:m.fail('TASKS_CHANGED',409)
  leader_guard();employee_guard()
  return JSONResponse({'contract_version':'tasks.v1','scope':scope,'revision':':'.join(after),'items':ordered,'total':len(ordered),'complete':True},headers={'Cache-Control':'no-store'})

 @app.get('/api/v1/tasks/{identifier}')
 def detail(identifier:str,leader_scope=Depends(snapshot_owner),employee=Depends(employee_auth),db=Depends(m.dbdep)):
  """Resolve a visible task through role endpoints or an authorized departure case."""
  user,leader_guard=leader_scope
  employee_guard=db.info['employee_commit_guard']
  endpoints={r.path:r.endpoint for r in app.routes if hasattr(r,'endpoint')}
  for path,actor,relationship in (('/api/v1/employee/tasks/{identifier}',employee,'received'),('/api/v1/employee/requests/{identifier}',employee,'received'),('/api/v1/leader/tasks/{identifier}',user,'sent')):
   try:value=dict(endpoints[path](identifier=identifier,user=actor,db=db))
   # Only absence permits trying another role view; other authorization errors propagate.
   except HTTPException as error:
    if error.status_code!=404:raise
    continue
   value.pop('contract_version',None)
   if relationship=='received':value['attention']=received_attention(value)
   kind=(value.get('request_kind') or 'execution') if relationship=='received' else value.get('kind')
   case=next((case for case in departure.visible_cases(db,user) if unpack(case)['task_id']==identifier),None)
   value['departure_case']=departure.summary(db,case) if case else None
   value.update(kind=kind,status='pending_reply' if kind!='execution' and value['status']=='open' else value['status'],relationship=relationship,sent_by_me=value.get('created_by',{}).get('id')==user['id'])
   leader_guard();employee_guard()
   return {'contract_version':'tasks.v1','item':value}
  case=next((case for case in departure.visible_cases(db,user) if unpack(case)['task_id']==identifier),None)
  row=db.get(Record,identifier) if case else None
  if row and row.organization_id==m.ORG and row.kind in ('task','task_request'):
   value=m._view(row);kind=value.get('request_kind') or 'execution'
   value.update(m.archive_state(value,user))
   value.update(kind=kind,status='pending_reply' if kind!='execution' and value['status']=='open' else value['status'],relationship='sent',sent_by_me=False,attention=received_attention(value),departure_case=departure.summary(db,case))
   leader_guard();employee_guard()
   return {'contract_version':'tasks.v1','item':value}
  m.fail('NOT_FOUND',404)
