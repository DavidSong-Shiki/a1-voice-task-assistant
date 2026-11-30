"""Preserve the frozen confirmation and progress protocol on synthetic state.
Setup clients, direct legacy record fixtures, cached signatures, and synchronized
threads cover projections, replay compatibility, and optimistic concurrency."""
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
import pytest
from sqlalchemy import select
from test_auth import make_task,draft,P

def create_request(leader,kind='confirmation',linked=None):
    """Confirm a synthetic draft as a request and return its stored detail after successful creation."""
    d=draft(leader,'让小王确认测试备件到货' if kind=='confirmation' else '让小王汇报测试进度')
    r=leader.post(P+'/inputs/'+d['id']+'/confirm',json={'version':d['version'],'manual_text_usable':True,'idempotency_key':uuid4().hex,'actions':[{'action_id':d['actions'][0]['action_id'],'category':kind,'title':'合成核对事项','assignee_id':'employee-a','linked_task_id':linked}]})
    assert r.status_code==200
    return leader.get(P+'/requests/'+r.json()['results'][0]['resource_id']).json()

def reply_body(request,**kw):
    """Build a versioned synthetic reply payload with a fresh idempotency key and optional fields."""
    return {'version':request['version'],'idempotency_key':uuid4().hex,'content':'已核对合成型号和数量',**kw}
def progress_body(task,**kw):
    """Build a versioned progress payload with notifications disabled and optional overrides."""
    return {'version':task['version'],'idempotency_key':uuid4().hex,'content':'合成进展','notify':False,**kw}
def update(employee,task,**kw):
    """Submit a successful synthetic progress update and return its response and replayable body."""
    body=progress_body(task,**kw);r=employee.post(P+'/tasks/'+task['id']+'/progress',json=body)
    assert r.status_code==200
    return r.json(),body

def query(leader,task):
    """Confirm a query draft for a task and return its projected query result."""
    d=draft(leader,'查询测试任务进度')
    r=leader.post(P+'/inputs/'+d['id']+'/confirm',json={'version':d['version'],'manual_text_usable':True,'idempotency_key':uuid4().hex,'actions':[{'action_id':d['actions'][0]['action_id'],'category':'query','title':'查进度','linked_task_id':task['id']}]})
    assert r.status_code==200
    return r.json()['results'][0]['result']['result']

@pytest.mark.parametrize('outcome,label',[('confirmed','已确认'),('unconfirmed','无法核实'),('exception','核实有异常')])
def test_structured_confirmation_four_views_and_no_task_completion(setup,outcome,label):
    """Structured outcomes agree across four projections without completing tasks or duplicating replay effects."""
    _,login,_,_=setup;l,_=login('leader');e,_=login('employee-a');t=make_task(l)
    request=create_request(l,linked=t['id']);assert request['result_schema']=='confirmation.v1'
    body=reply_body(request,confirmation_outcome=outcome)
    r=e.post(P+'/requests/'+request['id']+'/reply',json=body);assert r.status_code==200
    answer=r.json()['reply'];receipt=l.get(P+'/receipts').json()['items'][0]
    task=l.get(P+'/tasks/'+t['id']).json();history=task['report_history'][-1];snapshot=query(l,task)['latest_report']
    for value in (answer,receipt,history,snapshot):
        assert value['confirmation_outcome']==outcome and value['result_schema']=='confirmation.v1'
        assert value['outcome_recorded'] is True and value['result']==label and value['submitted_at']==answer['submitted_at']
    assert receipt['actor']==answer['author'] and task['status']=='open' and task['progress_percent']==0
    assert len(l.get(P+'/tasks').json()['items'])==1
    assert e.post(P+'/requests/'+request['id']+'/reply',json=body).json()==r.json()
    assert len(l.get(P+'/notifications').json()['items'])==1

@pytest.mark.parametrize('changes',[{}, {'confirmation_outcome':'invalid'},{'confirmation_outcome':'confirmed','result':'conflicting free result'},{'confirmation_outcome':'confirmed','content':'   '}])
def test_new_confirmation_rejects_missing_invalid_conflicting_or_blank(setup,changes):
    """Invalid structured confirmation payloads return 422 and leave the request open."""
    _,login,_,_=setup;l,_=login('leader');e,_=login('employee-a');request=create_request(l)
    r=e.post(P+'/requests/'+request['id']+'/reply',json=reply_body(request,**changes))
    assert r.status_code==422
    assert l.get(P+'/requests/'+request['id']).json()['status']=='open'


def test_report_stays_free_text_and_rejects_confirmation_enum(setup):
    """Report replies retain free-text results and reject confirmation-only enum fields."""
    _,login,_,_=setup;l,_=login('leader');e,_=login('employee-a');request=create_request(l,'report')
    assert request['result_schema']=='free_text.v1'
    bad=e.post(P+'/requests/'+request['id']+'/reply',json=reply_body(request,result='报告结果',confirmation_outcome='confirmed'))
    assert bad.status_code==422
    r=e.post(P+'/requests/'+request['id']+'/reply',json=reply_body(request,result='报告结果'))
    assert r.status_code==200 and r.json()['reply']['confirmation_outcome'] is None

def legacy_request(leader):
    """Remove a request's result schema directly to reproduce a legacy stored record."""
    request=create_request(leader)
    from app.models import Session,Record
    with Session() as db:
        row=db.get(Record,request['id']);value=json.loads(row.data);value.pop('result_schema',None);row.data=json.dumps(value,ensure_ascii=False);db.commit()
    return request

def test_legacy_confirmation_free_text_remains_unstructured_no_get_write(setup):
    """Legacy confirmation replies stay unstructured and reading them does not rewrite stored state."""
    _,login,_,_=setup;l,_=login('leader');e,_=login('employee-a');request=legacy_request(l)
    r=e.post(P+'/requests/'+request['id']+'/reply',json=reply_body(request,result='已到货，旧文本不推分类'))
    assert r.status_code==200
    answer=r.json()['reply'];assert answer['confirmation_outcome'] is None and answer['outcome_recorded'] is False and answer['result_schema']=='legacy.free_text'
    from app.models import Session,Record
    with Session() as db:before=(db.get(Record,request['id']).data,db.get(Record,request['id']).version)
    assert l.get(P+'/requests/'+request['id']).json()['reply']['result']=='已到货，旧文本不推分类'
    with Session() as db:assert before==(db.get(Record,request['id']).data,db.get(Record,request['id']).version)

def test_blocker_set_keep_clear_eta_and_receipt_query_consistency(setup):
    """Blocker transitions preserve ETA and projection parity while replay creates no extra effects."""
    _,login,_,_=setup;l,_=login('leader');e,_=login('employee-a');task=make_task(l)
    assert task['current_blockers']['state']=='unknown' and task['current_expected_at'] is None
    task,_=update(e,task,blocker_action='set',blockers='备件未确认',expected_at='2026-10-27T14:00:00+08:00')
    original=task['current_blockers'].copy()
    task,_=update(e,task,blocker_action='keep',blockers=' ',expected_at='  ')
    assert task['current_blockers']==original and task['current_expected_at']=='2026-10-27T14:00:00+08:00'
    assert task['progress'][-1]['blockers']=='备件未确认' and task['progress'][-1]['expected_at']==task['current_expected_at']
    task,body=update(e,task,blocker_action='clear',blocker_resolution_note='已核对合成备件到齐')
    assert task['current_blockers']['state']=='cleared' and task['current_blockers']['text'] is None
    assert task['current_blockers']['resolution_note']=='已核对合成备件到齐'
    receipt=l.get(P+'/receipts').json()['items'][0]['result'];snapshot=query(l,task)
    for value in (receipt,snapshot):
        assert value['current_blockers']==task['current_blockers'] and value['current_expected_at']==task['current_expected_at']
    assert [h['action'] for h in task['blocker_history']]==['set','keep','clear']
    assert e.post(P+'/tasks/'+task['id']+'/progress',json=body).json()==task
    assert l.get(P+'/notifications').json()['items']==[]

@pytest.mark.parametrize('kw',[{'blocker_action':'set','blockers':'  '},{'blocker_action':'clear'}, {'blocker_action':'clear','blockers':'','blocker_resolution_note':'resolved'}, {'blocker_action':'keep','blockers':'new value'}, {'blocker_action':'set','blockers':'x','blocker_resolution_note':'invalid note'}, {'expected_at':'not-a-time'}])
def test_invalid_blocker_operations_no_business_write(setup,kw):
    """Invalid blocker operations fail validation without advancing the task version."""
    _,login,_,_=setup;l,_=login('leader');e,_=login('employee-a');task=make_task(l)
    r=e.post(P+'/tasks/'+task['id']+'/progress',json=progress_body(task,**kw));assert r.status_code==422
    assert l.get(P+'/tasks/'+task['id']).json()['version']==task['version']

def test_legacy_progress_projection_retains_unresolved_and_eta_without_writing(setup):
    """Legacy progress projects unresolved blockers and ETA without modifying its stored record."""
    _,login,_,_=setup;l,_=login('leader');task=make_task(l)
    from app.models import Session,Record
    with Session() as db:
        row=db.get(Record,task['id']);value=json.loads(row.data)
        for k in ('current_blockers','current_expected_at','expected_at_basis','blocker_history'):value.pop(k,None)
        value['progress']=[{'content':'first','blockers':'旧阻塞','expected_at':'2026-10-27T14:00:00+08:00','updated_at':'2026-10-26T00:00:00+00:00','author':{'id':'employee-a','name':'小王'}},{'content':'later empty','blockers':None,'expected_at':None,'updated_at':'2026-10-26T00:01:00+00:00'}]
        row.data=json.dumps(value,ensure_ascii=False);db.commit();before=(row.data,row.version)
    got=l.get(P+'/tasks/'+task['id']).json()
    assert got['current_blockers']['state']=='legacy_unresolved' and got['current_blockers']['text']=='旧阻塞'
    assert got['current_expected_at']=='2026-10-27T14:00:00+08:00' and got['expected_at_basis']=='legacy'
    with Session() as db:assert before==(db.get(Record,task['id']).data,db.get(Record,task['id']).version)

def old_signature_fixture(user,route,body,response):
    """Persist the historical user-and-route replay signature with its cached response."""
    from app.models import Session,Record
    from app.demo_mvp import canonical,ORG
    # Reproduce the historical signature exactly so replay tests exercise stored compatibility.
    key=hashlib.sha256((user+'\0'+route+'\0'+body['idempotency_key']).encode()).hexdigest()
    signature=hashlib.sha256(canonical(body).encode()).hexdigest()
    with Session() as db:
        db.add(Record(organization_id=ORG,kind='mvp_idempotency',dedup=key,data=json.dumps({'source_kind':'demo_mvp','synthetic':True,'signature':signature,'response':response})));db.commit()

def test_actual_legacy_progress_signature_replay_preserves_existing_none(setup):
    """A historical progress signature replays its cached response without changing task version."""
    _,login,_,_=setup;l,_=login('leader');e,_=login('employee-a');task=make_task(l)
    old={'idempotency_key':uuid4().hex,'version':task['version'],'content':'旧请求','blockers':None,'artifact':None,'expected_at':None,'progress_percent':None,'submit_for_acceptance':False,'notify':False}
    response={'legacy_cached_response':True,'id':task['id']};old_signature_fixture('employee-a','progress:'+task['id'],old,response)
    r=e.post(P+'/tasks/'+task['id']+'/progress',json=old)
    assert r.status_code==200 and r.json()==response
    assert l.get(P+'/tasks/'+task['id']).json()['version']==task['version']

def test_actual_legacy_reply_signature_replay_no_new_history(setup):
    """A historical reply signature replays its cached response while leaving the request open."""
    _,login,_,_=setup;l,_=login('leader');e,_=login('employee-a');request=legacy_request(l)
    old={'idempotency_key':uuid4().hex,'version':request['version'],'content':'旧答复','result':'自由结果'}
    response={'legacy_cached_response':True,'id':request['id']};old_signature_fixture('employee-a','reply:'+request['id'],old,response)
    r=e.post(P+'/requests/'+request['id']+'/reply',json=old)
    assert r.status_code==200 and r.json()==response
    assert l.get(P+'/requests/'+request['id']).json()['status']=='open'

def test_real_concurrent_clear_cas_once_and_new_payload_conflict(setup):
    """Concurrent blocker clears yield one success and one conflict with exactly one new history entry."""
    app,login,_,_=setup;l,_=login('leader');e,_=login('employee-a');task=make_task(l)
    task,_=update(e,task,blocker_action='set',blockers='待处理')
    # Race two clients with the same version so only one compare-and-swap may commit.
    barrier=Barrier(2)
    def send(i):
        """Use a separate authenticated client and synchronized start to race one blocker-clear update."""
        from fastapi.testclient import TestClient
        with TestClient(app) as c:
            c.cookies.update(e.cookies);c.headers['X-CSRF-Token']=e.headers['X-CSRF-Token'];barrier.wait()
            return c.post(P+'/tasks/'+task['id']+'/progress',json=progress_body(task,blocker_action='clear',blocker_resolution_note='并发解除'+str(i))).status_code
    with ThreadPoolExecutor(max_workers=2) as pool:codes=list(pool.map(send,[1,2]))
    assert sorted(codes)==[200,409]
    got=l.get(P+'/tasks/'+task['id']).json();assert len(got['blocker_history'])==2
