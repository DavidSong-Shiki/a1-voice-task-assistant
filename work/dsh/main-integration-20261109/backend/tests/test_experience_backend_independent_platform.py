"""Independently test workflow improvements and legacy APIs in fresh synthetic state.
prepare_state and invoke run isolated subprocess scenarios using the shared
COMMON source string and existing authentication setup.
Confirmation receipts must agree across views, and legacy reads and replays
must not mutate stored history or duplicate business writes.
"""
import os
import pytest
import json
import textwrap
from test_auth_independent_platform import prepare_state, invoke, SETUP

# This executable fixture string defines draft, confirm, task and request helpers plus a record counter.
COMMON='''
from uuid import uuid4
from app.models import Record,Session
from sqlalchemy import select,func
import hashlib
async def draft(c,text):
 response=await c.post(P+'/inputs',json={'text':text,'entered_at':'2026-10-26T09:25:00+08:00','source_id':uuid4().hex,'idempotency_key':uuid4().hex})
 assert response.status_code==200
 return response.json()
async def confirm(c,d,category,linked=None):
 response=await c.post(P+'/inputs/'+d['id']+'/confirm',json={'version':d['version'],'idempotency_key':uuid4().hex,'manual_text_usable':True,'actions':[{'action_id':d['actions'][0]['action_id'],'category':category,'title':'独立核对设备检查','assignee_id':None if category=='query' else 'employee-a','due_at':None,'no_due':category=='execution','linked_task_id':linked,'notify':False}]})
 assert response.status_code==200
 return response.json()
async def task(c):
 d=await draft(c,'让安装部小王完成设备检查')
 assert d['actions'][0]['title']=='完成设备检查'
 value=await confirm(c,d,'execution')
 return (await c.get(P+'/tasks/'+value['results'][0]['resource_id'])).json()
async def request(c,category,linked):
 d=await draft(c,'让安装部小王确认设备状态' if category=='confirmation' else '让安装部小王汇报设备进度')
 value=await confirm(c,d,category,linked)
 return (await c.get(P+'/requests/'+value['results'][0]['resource_id'])).json()
def count(kind):
 with Session() as db:return db.scalar(select(func.count()).select_from(Record).where(Record.kind==kind))
'''

def code(root,body):
 """Run a scenario body after the shared subprocess setup and helper source."""
 assert body.startswith(COMMON)
 # A separate process prevents imported application state from leaking between legacy scenarios.
 setup=SETUP.replace('__STATE__',repr(str(root)))
 tail=textwrap.dedent(body[len(COMMON):])
 return invoke(['-c',setup+COMMON+'\nasync def test():\n'+textwrap.indent(tail,' ')+'\nasyncio.run(test())\n'])


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_all_confirmation_outcomes_agree_across_reply_receipt_history_query(tmp_path):
 """Preserve each confirmation outcome across reply replay, receipt, history and query views."""
 root=prepare_state(tmp_path)
 code(root,COMMON+'''
 leader=await client('leader');employee=await client('employee-a');t=await task(leader)
 for outcome in ['confirmed','unconfirmed','exception']:
  r=await request(leader,'confirmation',t['id']);assert r['result_schema']=='confirmation.v1'
  body={'version':r['version'],'idempotency_key':uuid4().hex,'content':'本地检查事实说明','confirmation_outcome':outcome}
  response=await employee.post(P+'/requests/'+r['id']+'/reply',json=body);assert response.status_code==200
  reply=response.json()['reply'];assert reply['confirmation_outcome']==outcome and reply['outcome_recorded'] is True
  assert isinstance(reply['result'],str) and reply['result']
  assert (await employee.post(P+'/requests/'+r['id']+'/reply',json=body)).json()==response.json()
  receipts=(await leader.get(P+'/receipts')).json()['items'];receipt=next(x for x in receipts if x['type']=='request_result' and x['request_id']==r['id'])
  for key in ['result_schema','confirmation_outcome','outcome_recorded','submitted_at']:assert receipt[key]==reply[key]
  assert receipt['content']==reply['content'] and receipt['result']==reply['result'] and receipt['actor']['id']==reply['author']['id']
  current=(await leader.get(P+'/tasks/'+t['id'])).json();history=current['report_history'][-1]
  for key in ['result_schema','confirmation_outcome','outcome_recorded','content','result','submitted_at']:assert history[key]==reply[key]
  query=await draft(leader,'查询设备检查进度');q=await confirm(leader,query,'query',t['id'])
  latest=q['results'][0]['result']['result']['latest_report']
  assert latest['confirmation_outcome']==outcome and latest['result']==reply['result']
  assert current['status']=='open' and current['progress_percent']==0 and current['current_blockers']['state']=='unknown'
 assert count('task')==1 and count('task_request')==3
 ''')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_confirmation_validation_report_free_text_and_acl(tmp_path):
 """Reject invalid or foreign confirmations while retaining free-text report results."""
 root=prepare_state(tmp_path)
 code(root,COMMON+'''
 leader=await client('leader');employee=await client('employee-a');other=await client('employee-b');t=await task(leader)
 r=await request(leader,'confirmation',t['id']);base={'version':r['version'],'idempotency_key':uuid4().hex,'content':'检查说明'}
 for extra in [{},{'confirmation_outcome':'invalid'},{'confirmation_outcome':'confirmed','result':'冲突自由文本'},{'confirmation_outcome':'confirmed','content':'   '}]:
  response=await employee.post(P+'/requests/'+r['id']+'/reply',json={**base,**extra});assert response.status_code==422
 assert (await other.post(P+'/requests/'+r['id']+'/reply',json={**base,'confirmation_outcome':'confirmed'})).status_code==404
 assert (await employee.get(P+'/requests/'+r['id'])).json()['status']=='open'
 report=await request(leader,'report',t['id']);body={'version':report['version'],'idempotency_key':uuid4().hex,'content':'进度40%','result':'等待备件'}
 assert (await employee.post(P+'/requests/'+report['id']+'/reply',json={**body,'confirmation_outcome':'confirmed'})).status_code==422
 response=await employee.post(P+'/requests/'+report['id']+'/reply',json=body);assert response.status_code==200
 assert response.json()['reply']['result']=='等待备件' and response.json()['reply']['confirmation_outcome'] is None
 ''')


# The embedded progress helper sends explicit blocker actions; its executable string is kept unchanged.
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_blocker_keep_clear_eta_and_submission_never_auto_resolve(tmp_path):
 """Preserve blockers and ETA unless explicitly changed, including submission and acceptance."""
 root=prepare_state(tmp_path)
 code(root,COMMON+'''
 leader=await client('leader');employee=await client('employee-a');t=await task(leader);tid=t['id']
 assert t['current_blockers']['state']=='unknown' and t['current_expected_at'] is None
 async def progress(value,**extra):
  body={'version':value['version'],'idempotency_key':uuid4().hex,'content':'检查进行中','progress_percent':40,'blockers':None,'artifact':None,'expected_at':None,'submit_for_acceptance':False,'notify':False,**extra}
  response=await employee.post(P+'/tasks/'+tid+'/progress',json=body);assert response.status_code==200
  return response.json()
 t=await progress(t,blocker_action='set',blockers='备件尚未到货',expected_at='2026-10-27T14:00:00+08:00')
 changed=t['current_blockers'].copy();eta=t['current_expected_at']
 t=await progress(t,blocker_action='keep',expected_at='   ')
 assert t['current_blockers']==changed and t['current_expected_at']==eta
 assert t['progress'][-1]['submitted_expected_at']=='   ' and t['progress'][-1]['expected_at']==eta
 t=await progress(t,blocker_action='clear',blocker_resolution_note='已核对替代备件入库')
 assert t['current_blockers']['state']=='cleared' and t['current_blockers']['text'] is None
 assert t['current_blockers']['resolution_note']=='已核对替代备件入库' and t['current_expected_at']==eta
 t=await progress(t,blocker_action='set',blockers='需补编号标签')
 t=await progress(t,blocker_action='keep',progress_percent=100,artifact='本地成果记录',submit_for_acceptance=True)
 assert t['status']=='awaiting_acceptance' and t['current_blockers']['state']=='reported'
 accepted=await leader.post(P+'/tasks/'+tid+'/review',json={'version':t['version'],'idempotency_key':uuid4().hex,'decision':'accept','reason':'成果核对通过'})
 assert accepted.status_code==200 and accepted.json()['current_blockers']['text']=='需补编号标签'
 assert (await leader.get(P+'/notifications')).json()['items']==[]
 receipts=(await leader.get(P+'/receipts')).json()['items'];latest=next(x for x in receipts if x['type']=='submission')
 assert latest['result']['current_blockers']['text']=='需补编号标签' and latest['result']['current_expected_at']==eta
 ''')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_legacy_null_does_not_clear_and_get_is_read_only(tmp_path):
 """Project legacy blockers and ETA without writes and preserve them on null updates."""
 root=prepare_state(tmp_path)
 code(root,COMMON+'''
 leader=await client('leader');employee=await client('employee-a');t=await task(leader);tid=t['id']
 with Session() as db:
  row=db.get(Record,tid);v=json.loads(row.data)
  for field in ['current_blockers','current_expected_at','expected_at_basis','blocker_history']:v.pop(field,None)
  v['progress']=[{'content':'旧检查','blockers':'旧备件阻塞','expected_at':'2026-10-27T14:00:00+08:00','author':{'id':'employee-a','name':'小王'},'updated_at':'2026-10-26T09:00:00+08:00'}, {'content':'旧后续更新','blockers':None,'expected_at':None,'author':{'id':'employee-a','name':'小王'},'updated_at':'2026-10-26T10:00:00+08:00'}]
  row.data=json.dumps(v,ensure_ascii=False);db.commit();before=(row.data,row.version)
 current=(await leader.get(P+'/tasks/'+tid)).json()
 assert current['current_blockers']['state']=='legacy_unresolved' and current['current_blockers']['text']=='旧备件阻塞'
 assert current['current_expected_at']=='2026-10-27T14:00:00+08:00' and current['expected_at_basis']=='legacy'
 with Session() as db:
  row=db.get(Record,tid);assert (row.data,row.version)==before
 body={'version':current['version'],'idempotency_key':uuid4().hex,'content':'旧客户端空字段更新','blockers':None,'expected_at':None,'notify':False}
 result=await employee.post(P+'/tasks/'+tid+'/progress',json=body);assert result.status_code==200
 assert result.json()['current_blockers']['state']=='legacy_unresolved' and result.json()['current_expected_at']==current['current_expected_at']
 ''')


# The embedded fixture reconstructs the historical canonical hash to exercise pre-upgrade replay.
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_real_legacy_progress_signature_replays_unchanged_and_new_action_conflicts(tmp_path):
 """Replay the exact legacy progress response and reject a changed action without new receipts."""
 root=prepare_state(tmp_path)
 code(root,COMMON+'''
 leader=await client('leader');employee=await client('employee-a');t=await task(leader);tid=t['id']
 old={'idempotency_key':'old-progress-key-001','version':t['version'],'content':'旧请求','blockers':None,'artifact':None,'expected_at':None,'progress_percent':None,'submit_for_acceptance':False,'notify':False}
 canonical=lambda value:json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False)
 key=hashlib.sha256(('employee-a'+'\\0'+'progress:'+tid+'\\0'+old['idempotency_key']).encode()).hexdigest()
 signature=hashlib.sha256(canonical(old).encode()).hexdigest();cached={'legacy_cached_response':True,'id':tid,'version':t['version']}
 with Session() as db:
  db.add(Record(organization_id='demo-mvp-org',kind='mvp_idempotency',dedup=key,data=json.dumps({'source_kind':'demo_mvp','synthetic':True,'signature':signature,'response':cached})));db.commit()
 receipts=count('mvp_receipt')
 response=await employee.post(P+'/tasks/'+tid+'/progress',json=old);assert response.status_code==200 and response.json()==cached
 response=await employee.post(P+'/tasks/'+tid+'/progress',json={**old,'blocker_action':'keep'});assert response.status_code==409
 assert count('mvp_receipt')==receipts and (await leader.get(P+'/tasks/'+tid)).json()['version']==t['version']
 ''')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_legacy_confirmation_free_text_read_and_reply_signature_not_reclassified(tmp_path):
 """Keep legacy confirmations free-text and replay old reply signatures unchanged."""
 root=prepare_state(tmp_path)
 code(root,COMMON+'''
 leader=await client('leader');employee=await client('employee-a');t=await task(leader);r=await request(leader,'confirmation',t['id'])
 with Session() as db:
  row=db.get(Record,r['id']);value=json.loads(row.data);value.pop('result_schema',None);row.data=json.dumps(value,ensure_ascii=False);db.commit();before=(row.data,row.version)
 projected=(await leader.get(P+'/requests/'+r['id'])).json();assert projected['result_schema']=='legacy.free_text'
 with Session() as db:
  row=db.get(Record,r['id']);assert (row.data,row.version)==before
 payload={'version':projected['version'],'idempotency_key':'legacy-free-reply-001','content':'旧格式核对记录','result':'已到货'}
 response=await employee.post(P+'/requests/'+r['id']+'/reply',json=payload);assert response.status_code==200
 reply=response.json()['reply'];assert reply['result']=='已到货' and reply['confirmation_outcome'] is None and reply['outcome_recorded'] is False
 assert reply['result_schema']=='legacy.free_text'
 assert (await leader.get(P+'/tasks/'+t['id'])).json()['status']=='open'
 # Construct a pre-upgrade canonical signature and exact cached response.
 r2=await request(leader,'report',t['id']);old={'idempotency_key':'old-reply-key-001','version':r2['version'],'content':'旧报告','result':'旧结果'}
 canonical=lambda value:json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False)
 key=hashlib.sha256(('employee-a'+'\\0'+'reply:'+r2['id']+'\\0'+old['idempotency_key']).encode()).hexdigest()
 cached={'legacy_reply_cached':True,'id':r2['id']}
 with Session() as db:
  db.add(Record(organization_id='demo-mvp-org',kind='mvp_idempotency',dedup=key,data=json.dumps({'source_kind':'demo_mvp','synthetic':True,'signature':hashlib.sha256(canonical(old).encode()).hexdigest(),'response':cached})));db.commit()
 receipts=count('mvp_receipt')
 replay=await employee.post(P+'/requests/'+r2['id']+'/reply',json=old);assert replay.status_code==200 and replay.json()==cached
 assert count('mvp_receipt')==receipts
 ''')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_invalid_clear_and_concurrent_progress_are_atomic(tmp_path):
 """Reject invalid blocker updates atomically and converge concurrent replay on one progress record."""
 root=prepare_state(tmp_path)
 code(root,COMMON+'''
 leader=await client('leader');employee=await client('employee-a');t=await task(leader);tid=t['id']
 base={'version':t['version'],'idempotency_key':uuid4().hex,'content':'现场检查','blockers':None,'expected_at':None,'notify':False}
 for extra in [{'blocker_action':'clear'},{'blocker_action':'clear','blocker_resolution_note':'   '},{'blocker_action':'clear','blocker_resolution_note':'已解除','blockers':'新阻塞'},{'blocker_action':'keep','blockers':'不可忽略'},{'blocker_action':'set','blockers':'新阻塞','blocker_resolution_note':'冲突'},{'blocker_action':'set','blockers':'新阻塞','expected_at':'2026-10-27T14:00:00'}]:
  before=count('mvp_receipt');response=await employee.post(P+'/tasks/'+tid+'/progress',json={**base,**extra});assert response.status_code==422
  assert count('mvp_receipt')==before and (await leader.get(P+'/tasks/'+tid)).json()['version']==t['version']
 payload={**base,'idempotency_key':uuid4().hex,'blocker_action':'set','blockers':'待验配件'}
 before=count('mvp_receipt')
 a,b=await asyncio.gather(employee.post(P+'/tasks/'+tid+'/progress',json=payload),employee.post(P+'/tasks/'+tid+'/progress',json=payload))
 assert a.status_code in [200,409] and b.status_code in [200,409]
 replay=await employee.post(P+'/tasks/'+tid+'/progress',json=payload);assert replay.status_code==200
 assert count('mvp_receipt')==before+1
 current=(await leader.get(P+'/tasks/'+tid)).json();assert len(current['progress'])==1 and len(current['blocker_history'])==1
 ''')
