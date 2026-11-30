"""Test owner-only employee APIs with fake native identity, directory and profile.
The pilot fixture supplies isolated state; employee seeds owner and foreign tasks.
No providers are used. Ownership, CSRF and session validity must be enforced
again at commit, and hiding messages must never delete tasks.
"""
import asyncio,copy,json
from uuid import uuid4
import pytest,httpx
from sqlalchemy import select
from test_personal_pilot import pilot
from test_leader_console import ok

E='/api/v1/employee';P='/api/v1/demo-mvp'

@pytest.fixture
def employee(pilot):
 """Build an owner employee session with isolated directory, profile and task seeding."""
 from app import demo_mvp as m,enterprise_directory as d
 class Directory:
  """Supply owner and foreign synthetic identities in one department."""
  evidence_kind='dingtalk_readonly'
  organization_id=pilot.cfg['organization_id']
  # Return the single synthetic child department under the root.
  async def children(self,parent):return [{'dept_id':2,'parent_id':1,'name':'合成部门'}] if parent=='1' else []
  # Return the owner and foreign member only for the fixture department.
  async def members(self,department,cursor):return {'list':[{'userid':pilot.cfg['owner_user_id'],'name':'合成本人'},{'userid':'OTHER-SYNTHETIC-USER','name':'其他合成员工'}] if department=='2' else [],'has_more':False}
 d.authorize_all(authorization_ref='synthetic:self-test',synthetic=False);asyncio.run(d.sync(Directory()))
 class Profile:
  """Provide an unavailable-profile fallback without external calls."""
  # Return the supplied display fallback with unavailable profile fields.
  async def get(self,cfg,ctl,*,fallback):return {'nickname':None,'display_name':fallback,'avatar_url':None,'source':'unavailable','synced_at':None,'fallback_reason':'PROFILE_UNAVAILABLE'}
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,employee_profile_provider=Profile());c=pilot.login()[0]
 own=d.stable_id('user',pilot.cfg['organization_id'],pilot.cfg['owner_user_id']);other=d.stable_id('user',pilot.cfg['organization_id'],'OTHER-SYNTHETIC-USER')
 # Lifecycle/isolation fixtures explicitly authorize their synthetic recipient.
 from app.admin_center import _save_policy,_cfg_scope
 with m.Session() as db:
  cfg,ctl,scope=_cfg_scope()
  _save_policy(db,cfg,scope,{'id':'pilot-owner','name':'合成管理员'},other,{'enabled':True,'role':'employee','view_scope':'self','dispatch_scope':'assigned','note':'synthetic fixture approval'},None);db.commit()
 def seed(identifier=own):
  """Persist a synthetic task for the requested stable recipient ID."""
  with m.Session() as db:
   person=d.assignment_member(db,identifier);at=m.now();source=m._new(db,'input',{'created_by':{'id':'pilot-owner','name':'合成领导'},'text':'合成派发','state':'confirmed','actions':[],'results':[]});action_id=m.uid()
   data={'title':'合成任务','assignee':person,'created_by':{'id':'pilot-owner','name':'合成领导'},'due_at':None,'no_due':True,'status':'open','input_id':source.id,'action_id':action_id,'confirmation_method':'automatic_workbench','progress_percent':0,'progress':[],'reviews':[],'report_history':[],'command_history':[]};data.update(m._progress_projection(data))
   row=m._new(db,'task',data);v=m._view(row);db.commit();return v
 return {'c':c,'own':own,'other':other,'seed':seed,'pilot':pilot}

# Build a versioned progress request with a fresh idempotency key.
def body(task,**kw):return {'version':task['version'],'idempotency_key':uuid4().hex,'content':'合成本人进度','notify':False,**kw}

def acknowledge(client,task):
 """Acknowledge the supplied task and return its successful response."""
 return ok(client.post(E+'/tasks/'+task['id']+'/ack',json={'idempotency_key':uuid4().hex,'version':task['version']}))


def test_owner_mapping_empty_state_scope_and_profile_fallback(employee):
 """Map the owner to self scope, hide foreign tasks and return safe profile fallbacks."""
 lab=employee;c=lab['c'];s=ok(c.get(E+'/session'))
 assert s['user']['id']==lab['own'] and s['user']['role']=='employee' and s['scope']=='self'
 assert ok(c.get('/api/v1/auth/session'))['user']['role']=='leader'
 assert ok(c.get(E+'/tasks'))=={'contract_version':'employee.v1','items':[],'complete':True,'total':0}
 other=lab['seed'](lab['other']);assert c.get(E+'/tasks/'+other['id']).status_code==404
 assert c.post(E+'/tasks/'+other['id']+'/progress',json=body(other)).status_code==404
 assert ok(c.get(E+'/tasks'))['items']==[]
 t=lab['seed']();assert ok(c.get(E+'/tasks'))['items'][0]['id']==t['id']
 assert ok(c.get(E+'/tasks?q=不存在'))['total']==0
 assert c.post(E+'/tasks/'+t['id']+'/progress',json=body(t,employee_id=lab['other'])).status_code==422
 assert c.post(E+'/tasks/'+t['id']+'/progress',json=body(t,notify=True)).status_code==403
 profile=ok(c.get(E+'/profile'));assert profile['nickname'] is None and profile['avatar_url'] is None and profile['synced_at'] is None and profile['fallback_reason']

def test_progress100_submit_return_supplement_accept_and_idempotency(employee):
 """Keep 100 percent progress distinct from submission and enforce replay and review transitions."""
 c=employee['c'];t=acknowledge(c,employee['seed']());payload=body(t,progress_percent=100,blocker_action='set',blockers='合成待料')
 result=ok(c.post(E+'/tasks/'+t['id']+'/progress',json=payload));assert result['status']=='in_progress' and result['progress_percent']==100
 assert ok(c.post(E+'/tasks/'+t['id']+'/progress',json=payload))==result
 assert c.post(E+'/tasks/'+t['id']+'/progress',json=body(t)).status_code==409
 assert c.post(E+'/tasks/'+t['id']+'/progress',json=body(result,submit_for_acceptance=True)).status_code==422
 submitted=ok(c.post(E+'/tasks/'+t['id']+'/progress',json=body(result,submit_for_acceptance=True,artifact='合成成果',blocker_action='clear',blocker_resolution_note='材料已齐')));assert submitted['status']=='awaiting_acceptance'
 for decision,status in [('return','returned'),('accept','completed')]:
  reviewed=ok(c.post(P+'/tasks/'+t['id']+'/review',json={'version':submitted['version'],'idempotency_key':uuid4().hex,'decision':decision,'reason':'合成验收'}));assert reviewed['status']==status
  if status=='returned':submitted=ok(c.post(E+'/tasks/'+t['id']+'/progress',json=body(reviewed,submit_for_acceptance=True,artifact='合成补充')))
 final=ok(c.get(E+'/tasks/'+t['id']));assert final['status']=='completed' and len(final['reviews'])==2
 assert c.post(E+'/tasks/'+t['id']+'/progress',json=body(final)).status_code==409

def test_self_messages_revision_read_hide_persistence_and_no_task_delete(employee):
 """Enforce message revisions and ownership while read and clear actions leave tasks intact."""
 from app import demo_mvp as m
 from app.models import Record,Session
 from app.personal_policy import scope_hash
 c=employee['c'];t=employee['seed']();outside=employee['seed'](employee['other'])
 first=ok(c.get(E+'/messages'));assert first['total']==first['unread']==1
 payload={'idempotency_key':uuid4().hex,'revision':first['revision'],'action':'read','ids':[first['items'][0]['id']]}
 read=ok(c.post(E+'/messages/bulk',json=payload));assert read['unread']==0 and read['revision']!=first['revision']
 assert ok(c.post(E+'/messages/bulk',json=payload))==read
 assert c.post(E+'/messages/bulk',json={**payload,'idempotency_key':uuid4().hex}).status_code==409
 with Session() as db:
  foreign=m._new(db,'mvp_notice',{'employee_inbox':True,'recipient_id':employee['other'],'owner_scope_sha256':scope_hash(employee['pilot'].cfg),'task_id':outside['id'],'title':'他人消息','message':'不可见','occurred_at':m.now(),'read':False,'hidden':False});foreign_id=foreign.id;db.commit()
 assert c.post(E+'/messages/bulk',json={'idempotency_key':uuid4().hex,'revision':read['revision'],'action':'clear','ids':[foreign_id]}).status_code==404
 cleared=ok(c.post(E+'/messages/bulk',json={'idempotency_key':uuid4().hex,'revision':read['revision'],'action':'clear','ids':[first['items'][0]['id']]}));assert cleared['items']==[]
 assert ok(c.get(E+'/messages'))['items']==[] and ok(c.get(E+'/tasks/'+t['id']))['status']=='open'
 with Session() as db:
  row=db.get(Record,t['id']);v=m.unpack(row);v['command_history']=[{'at':m.now(),'after':{'title':'合成新指令'}}];m._cas(db,row,row.version,v);db.commit()
 assert ok(c.get(E+'/messages'))['total']==1

def test_revocation_during_progress_rolls_back_and_wrong_owner_ssocsrf(employee,monkeypatch):
 """Roll back progress on authorization changes and reject a missing CSRF token."""
 from app import demo_mvp as m,personal_auth
 c=employee['c'];t=acknowledge(c,employee['seed']());original=m._apply_progress;original_policy=personal_auth.policy
 def revoke(*args):
  """Apply progress, then expose a changed authorization generation before the final commit."""
  value=original(*args);cfg,ctl=personal_auth.policy();monkeypatch.setattr(personal_auth,'policy',lambda:(cfg,{**ctl,'generation':'f'*32}));return value
 # Revoke after progress calculation to test the final commit fence as well as entry checks.
 monkeypatch.setattr(m,'_apply_progress',revoke)
 assert c.post(E+'/tasks/'+t['id']+'/progress',json=body(t,progress_percent=80)).status_code==409
 monkeypatch.setattr(personal_auth,'policy',original_policy);monkeypatch.setattr(m,'_apply_progress',original);assert ok(c.get(E+'/tasks/'+t['id']))['progress_percent']==0
 token=c.headers.pop('X-CSRF-Token');assert c.post(E+'/messages/bulk',json={'idempotency_key':uuid4().hex,'revision':'a'*64,'action':'read','ids':[str(uuid4())]}).status_code==403;c.headers['X-CSRF-Token']=token

def test_profile_only_calls_fixed_owner_and_unsafe_avatar_partial_or_permission_fallback(employee):
 """Query only the fixed owner, suppress unsafe profile fields and handle permission failure."""
 from app.employee_profile import OwnerProfile
 pilot=employee['pilot'];cfg=pilot.cfg;calls=[]
 def handler(request):
  """Emulate owner profile lookup while checking the fixed endpoint and user."""
  calls.append(request)
  if request.url.path.endswith('/accessToken'):return httpx.Response(200,json={'accessToken':'SYNTHETIC-ONLY-TOKEN'})
  assert request.url.host=='oapi.dingtalk.com' and json.loads(request.content)=={'userid':cfg['owner_user_id'],'language':'zh_CN'}
  return httpx.Response(200,json={'errcode':0,'result':{'userid':cfg['owner_user_id'],'name':'合成实名','avatar':'https://attacker.invalid/photo.png','mobile':'NOT-RETURNED'}})
 p=OwnerProfile(transport=httpx.MockTransport(handler));result=asyncio.run(p.get(cfg,pilot.policy,fallback='后备显示'))
 assert result['display_name']=='合成实名' and result['nickname'] is None and result['avatar_url'] is None and result['fallback_reason']=='PROFILE_FIELDS_PARTIAL'
 assert 'mobile' not in result and len(calls)==2
 denied=OwnerProfile(transport=httpx.MockTransport(lambda r:httpx.Response(403,json={'errcode':60011})))
 result=asyncio.run(denied.get(cfg,pilot.policy,fallback='后备显示'));assert result['source']=='unavailable' and result['synced_at'] is None and result['display_name']=='后备显示'

def test_message_hidden_state_survives_app_rebuild_and_existing_backup_restore(employee,tmp_path):
 """Persist hidden messages and tasks across rebuild and restore while excluding sessions."""
 import sqlite3
 from app import demo_mvp as m
 from app.personal_backup import backup_personal,validate_backup_personal,restore_personal
 from fastapi.testclient import TestClient
 c=employee['c'];t=employee['seed']();first=ok(c.get(E+'/messages'))
 ok(c.post(E+'/messages/bulk',json={'idempotency_key':uuid4().hex,'revision':first['revision'],'action':'clear','ids':[first['items'][0]['id']]}))
 app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=employee['pilot'].resolver)
 fresh=TestClient(app,base_url='https://pilot.example.invalid');fresh.cookies.update(dict(c.cookies));fresh.headers.update(c.headers)
 assert ok(fresh.get(E+'/messages'))['items']==[];fresh.close()
 backup=tmp_path/'employee-backup';restore=tmp_path/'employee-restored'
 backup_personal(employee['pilot'].state,backup,private_config=employee['pilot'].private_config);validate_backup_personal(backup,private_config=employee['pilot'].private_config)
 restore_personal(backup,restore,private_config=employee['pilot'].private_config)
 with sqlite3.connect(restore/'data/trial.sqlite3') as db:
  messages=[json.loads(r[0]) for r in db.execute("SELECT data FROM records WHERE kind='mvp_notice'")]
  assert any(v.get('employee_inbox') and v.get('hidden') for v in messages)
  assert db.execute('SELECT COUNT(*) FROM records WHERE id=?',(t['id'],)).fetchone()[0]==1
  assert db.execute("SELECT COUNT(*) FROM records WHERE kind='personal_session'").fetchone()[0]==0

def test_concurrent_single_session_logout_prevents_progress_commit(employee,monkeypatch):
 """Reject progress after concurrent logout and preserve the previous percentage."""
 from app import demo_mvp as m,personal_auth
 from app.models import Session,Record
 from app.service import unpack
 c=employee['c'];t=acknowledge(c,employee['seed']());original=m._apply_progress
 def logout(*args):
  """Revoke the active session after progress calculation but before its commit."""
  result=original(*args)
  with Session() as db:
   # Commit logout independently so the in-flight progress transaction must detect it.
   row=db.scalar(select(Record).where(Record.kind=='personal_session',Record.dedup==personal_auth.sha(c.cookies[personal_auth.SESSION])));v=unpack(row);v['revoked']=True;m._cas(db,row,row.version,v);db.commit()
  return result
 monkeypatch.setattr(m,'_apply_progress',logout)
 assert c.post(E+'/tasks/'+t['id']+'/progress',json=body(t,progress_percent=90)).status_code==401
 with Session() as db:assert unpack(db.get(Record,t['id']))['progress_percent']==0

def test_newly_exposed_leader_review_also_rejects_concurrent_logout(employee,monkeypatch):
 """Reject acceptance after concurrent logout and retain the awaiting-acceptance state."""
 from app import demo_mvp as m,personal_auth
 from app.models import Session,Record
 from app.service import unpack
 c=employee['c'];t=acknowledge(c,employee['seed']());submitted=ok(c.post(E+'/tasks/'+t['id']+'/progress',json=body(t,submit_for_acceptance=True,artifact='合成待验成果')))
 original=m._request
 def revoke(db,user,route,payload):
  """Revoke the current session in a separate transaction before handling the review request."""
  if route.startswith('review:'):
   with Session() as other:
    row=other.scalar(select(Record).where(Record.kind=='personal_session',Record.dedup==personal_auth.sha(c.cookies[personal_auth.SESSION])));v=unpack(row);v['revoked']=True;m._cas(other,row,row.version,v);other.commit()
  return original(db,user,route,payload)
 monkeypatch.setattr(m,'_request',revoke)
 response=c.post(P+'/tasks/'+t['id']+'/review',json={'version':submitted['version'],'idempotency_key':uuid4().hex,'decision':'accept','reason':'合成意见'})
 assert response.status_code==401
 with Session() as db:assert unpack(db.get(Record,t['id']))['status']=='awaiting_acceptance'
