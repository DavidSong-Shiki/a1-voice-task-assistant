"""Test full-name recipient resolution through draft and confirmation APIs.
The setup fixture uses isolated trial accounts; fullnames assigns full synthetic
names while preserving the historical alias cases in the wider suite.
Only owned confirmed task context is trusted, and conflicting evidence must
require resolution before a task or request can be created.
"""
import pytest
from sqlalchemy import select

P='/api/v1/demo-mvp'


@pytest.fixture
def fullnames(setup):
    """Rename isolated trial employees to full synthetic names and return a leader client."""
    from app.models import Session,Record
    from app.service import unpack,dump
    with Session() as db:
        for row in db.scalars(select(Record).where(Record.kind=='trial_account')):
            value=unpack(row)
            names={'employee-a':'王志明','employee-b':'王志明','employee-c':'李晓峰'}
            if value['subject_id'] in names:
                value['name']=names[value['subject_id']];row.data=dump(value)
        db.commit()
    _,login,_,_=setup
    client,_=login('leader')
    return client


def draft(client,text):
    """Create a synthetic full-name input and return its successful draft response."""
    response=client.post(P+'/inputs',json={'text':text,'entered_at':'2026-10-26T14:00:00+08:00',
                         'source_id':'synthetic-fullname-test','idempotency_key':'synthetic-fullname-input'})
    assert response.status_code==200,response.json()
    return response.json()


def confirm(client,value,person,category='execution',linked=None):
    """Submit the selected person and optional linked task for draft confirmation."""
    return client.post(P+'/inputs/'+value['id']+'/confirm',json={'version':value['version'],'manual_text_usable':True,
        'idempotency_key':'synthetic-fullname-confirm','actions':[{'action_id':value['actions'][0]['action_id'],
        'category':category,'title':'合成全名交办事项','assignee_id':person,'no_due':category=='execution','linked_task_id':linked}]})


def task(owner='leader'):
    """Seed an open confirmed-context task for the requested synthetic leader."""
    from app import demo_mvp as m
    from app.models import Session
    with Session() as db:
        row=m._new(db,'task',{'title':'合成已确认配电巡检事项','assignee':{'id':'employee-a','name':'王志明','department':'安装部'},
                            'created_by':{'id':owner,'name':'合成领导'},'status':'open'})
        ident=row.id;db.commit();return ident


def test_unique_full_name_is_rule_preselected_and_still_requires_confirm(fullnames):
    """Preselect a unique full name without creating tasks until explicit confirmation."""
    value=draft(fullnames,'请李晓峰检查合成仓储测试设备')
    person=value['actions'][0]['person_resolution']
    assert person['status']=='unique' and person['selected_id']=='employee-c'
    assert person['provider']=='local_rules_directory'
    assert fullnames.get(P+'/tasks').json()['items']==[]
    assert confirm(fullnames,value,'employee-c').status_code==200


def test_explicit_department_resolves_homonym_without_dropping_object_department(fullnames):
    """Use the recipient department to disambiguate while preserving the task object's department."""
    value=draft(fullnames,'请采购部的王志明核对安装部的合成设备清单')
    action=value['actions'][0]
    assert action['person_resolution']['selected_id']=='employee-b'
    assert '安装部' in action['title'] and not action['title'].startswith('采购部')
    assert any('原文明示部门：采购部' in b for b in action['person_resolution']['basis'])
    assert confirm(fullnames,value,'employee-a').status_code==422
    assert confirm(fullnames,value,'employee-b').status_code==200


def test_insufficient_context_requires_candidate_choice(fullnames):
    """Require an explicit choice between same-name candidates before task creation."""
    value=draft(fullnames,'请王志明检查合成测试设备')
    person=value['actions'][0]['person_resolution']
    assert person['status']=='ambiguous' and person['selected_id'] is None
    assert {p['id'] for p in person['candidates']}=={'employee-a','employee-b'}
    assert confirm(fullnames,value,None).status_code==422
    assert fullnames.get(P+'/tasks').json()['items']==[]
    result=confirm(fullnames,value,'employee-b')
    assert result.status_code==200
    assert result.json()['person_confirmations'][0]['method']=='leader_explicit_selection'


def test_confirmed_task_context_resolves_same_name(fullnames):
    """Resolve a homonym using an owned referenced task and accept the matching report link."""
    ident=task()
    value=draft(fullnames,'请王志明就任务'+ident+'汇报合成检查进度')
    person=value['actions'][0]['person_resolution']
    assert person['status']=='unique' and person['selected_id']=='employee-a'
    assert person['context_task_ids']==[ident]
    assert confirm(fullnames,value,'employee-a','report',ident).status_code==200


def test_conflicting_department_and_context_is_not_guessed(fullnames):
    """Reject confirmation when spoken department and confirmed task identity conflict."""
    ident=task()
    value=draft(fullnames,'请采购部的王志明就任务'+ident+'汇报合成检查进度')
    person=value['actions'][0]['person_resolution']
    assert person['status']=='conflict' and person['selected_id'] is None
    result=confirm(fullnames,value,'employee-a','report',ident)
    assert result.status_code==422 and result.json()['error']['code']=='PERSON_EVIDENCE_CONFLICT'


def test_another_leaders_task_is_not_trusted_context(fullnames):
    """Ignore another leader's task as identity evidence and keep the name ambiguous."""
    # A task outside the caller's ownership cannot establish trusted recipient context.
    ident=task(owner='leader2')
    value=draft(fullnames,'请王志明就任务'+ident+'汇报合成检查进度')
    assert value['actions'][0]['person_resolution']['status']=='ambiguous'
    assert not value['actions'][0]['person_resolution']['context_task_ids']


def test_conflicting_department_mentions_stay_unresolved(fullnames):
    """Keep conflicting recipient department mentions unresolved and reject confirmation."""
    value=draft(fullnames,'请安装部王志明和采购部王志明检查合成设备')
    assert value['actions'][0]['person_resolution']['status']=='conflict'
    assert value['actions'][0]['person_resolution']['selected_id'] is None
    assert confirm(fullnames,value,'employee-a').status_code==422


def test_client_cannot_supply_verified_model_or_person(fullnames):
    """Reject client-injected model verification and recipient-resolution fields."""
    response=fullnames.post(P+'/inputs',json={'text':'请王志明检查合成设备','entered_at':'2026-10-26T14:00:00+08:00',
        'source_id':'synthetic-person-spoof','idempotency_key':'synthetic-person-spoof',
        'person_resolution':{'status':'unique','selected_id':'employee-a'},'model_verified':True})
    assert response.status_code==422


def test_explicit_task_id_cannot_redirect_to_another_same_persons_task(fullnames):
    """Reject redirecting a report to a different task even when its assignee matches."""
    # Matching assignees do not authorize replacing an explicitly referenced task ID.
    first=task();second=task()
    value=draft(fullnames,'请王志明就任务'+first+'汇报合成检查进度')
    response=confirm(fullnames,value,'employee-a','report',second)
    assert response.status_code==422 and response.json()['error']['code']=='TASK_SELECTION_CONFLICT'
    response=confirm(fullnames,value,'employee-a','report',first)
    assert response.status_code==200
