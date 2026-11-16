"""Unified read-only task surface over existing authorized role views."""
from datetime import datetime,timezone
from fastapi import Depends,HTTPException
from fastapi.responses import JSONResponse
from app import demo_mvp as m,employee_api,leader_console,leader_lifecycle
from app.service import unpack


def received_attention(value):
 if 'attention' in value:return value['attention']
 if value.get('status') in ('completed','replied','cancelled','terminated') or not value.get('due_at'):return []
 due=(m.aware(value['due_at'])-datetime.now(timezone.utc)).total_seconds()
 return ['overdue'] if due<0 else ['due_soon'] if due<=172800 else []


def register(app,snapshot_owner,employee_auth):
 @app.get('/api/v1/tasks')
 def listing(scope:str='all',leader_scope=Depends(snapshot_owner),employee=Depends(employee_auth),db=Depends(m.dbdep)):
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
  ordered=sorted(items.values(),key=lambda value:value['id'])
  ordered.sort(key=lambda value:value.get('created_at') or '',reverse=True)
  after=[leader_lifecycle.visible_revision(db,user,'leader'),leader_lifecycle.visible_revision(db,employee,'employee')]
  if before!=after:m.fail('TASKS_CHANGED',409)
  leader_guard();employee_guard()
  return JSONResponse({'contract_version':'tasks.v1','scope':scope,'revision':':'.join(after),'items':ordered,'total':len(ordered),'complete':True},headers={'Cache-Control':'no-store'})

 @app.get('/api/v1/tasks/{identifier}')
 def detail(identifier:str,leader_scope=Depends(snapshot_owner),employee=Depends(employee_auth),db=Depends(m.dbdep)):
  user,leader_guard=leader_scope
  employee_guard=db.info['employee_commit_guard']
  endpoints={r.path:r.endpoint for r in app.routes if hasattr(r,'endpoint')}
  for path,actor,relationship in (('/api/v1/employee/tasks/{identifier}',employee,'received'),('/api/v1/employee/requests/{identifier}',employee,'received'),('/api/v1/leader/tasks/{identifier}',user,'sent')):
   try:value=dict(endpoints[path](identifier=identifier,user=actor,db=db))
   except HTTPException as error:
    if error.status_code!=404:raise
    continue
   value.pop('contract_version',None)
   if relationship=='received':value['attention']=received_attention(value)
   kind=(value.get('request_kind') or 'execution') if relationship=='received' else value.get('kind')
   value.update(kind=kind,status='pending_reply' if kind!='execution' and value['status']=='open' else value['status'],relationship=relationship,sent_by_me=value.get('created_by',{}).get('id')==user['id'])
   leader_guard();employee_guard()
   return {'contract_version':'tasks.v1','item':value}
  m.fail('NOT_FOUND',404)
