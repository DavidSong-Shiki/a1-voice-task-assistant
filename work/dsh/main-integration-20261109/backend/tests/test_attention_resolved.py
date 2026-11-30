"""Exercise the leader recording attention-resolved endpoint and its allowlists.
Temporary pilot/member identities and synthetic wrap-up records isolate persistence.
Resolution must link existing owned tasks without creating tasks or sending notices;
rejected requests and idempotent replays must leave stored state unchanged."""
from uuid import uuid4
import pytest
from sqlalchemy import select
from test_personal_pilot import pilot
from test_member_ai_open import member_ai
from app_visibility_fake import visibility_fake  # noqa: F401
from test_leader_console import recording, ok, L


def seed(c, state='needs_attention', code='MULTI_ACTION_REVIEW_REQUIRED', deleted=False):
    """Seed a recording attention workflow and existing owned tasks for resolution."""
    from app import demo_mvp as m
    from app.models import Session, Record
    from app.service import unpack, dump
    item=recording(c)
    with Session() as db:
        row=db.get(Record,item['id']);value=unpack(row)
        value['workflow']={'state':state,'phase':'complete','code':code,'attention':{
            'reasons':['assignee'],'actions':[{'task_text':t,'assignee_mention':None,
            'due_text':None,'reasons':['assignee']} for t in ('核对进度','写工作报告')]}}
        value['deleted']=deleted;row.data=dump(value)
        ids=[m._new(db,'task',{'source_kind':m.SOURCE,'created_by':value['created_by'],
                             'title':t,'status':'open'}).id for t in ('核对进度','写工作报告')]
        db.commit()
    return ok(c.get(L+'/recordings/'+item['id'])),ids


def snapshot():
    """Snapshot relevant stored rows so rejected requests and replays can be checked for writes."""
    from app.models import Session, Record
    with Session() as db:
        return {r.id:(r.kind,r.version,r.data) for r in db.scalars(select(Record))
                if r.kind in ('task','leader_recording','audit','idempotency')}


def resolve(c,item,ids,**overrides):
    """Post a versioned attention resolution with fresh idempotency unless overridden."""
    return c.post(L+'/recordings/'+item['id']+'/attention-resolved',json={
        'version':item['version'],'idempotency_key':uuid4().hex,'task_ids':ids,**overrides})


def test_success_replay_cancel(pilot):
    """Resolve attention once, preserve tasks and reject subsequent dispatch cancellation."""
    from app.models import Session, Record
    from app.service import unpack
    c=pilot.login()[0];item,ids=seed(c);before=snapshot();key=uuid4().hex
    result=ok(resolve(c,item,ids,idempotency_key=key));row=result['recording']
    assert result['operation']=='attention_resolved' and result['external_notifications_sent'] is False
    assert row['version']==item['version']+1
    assert (row['workflow']['state'],row['workflow']['phase'],row['workflow']['code'])==('succeeded','complete','ATTENTION_RESOLVED_BY_ITEMS')
    assert row['workflow']['resolved_at'] and row['workflow']['resolved_task_ids']==ids
    assert row['workflow']['attention']==item['workflow']['attention']
    assert row['dispatch']=={'state':'dispatched_by_items','scope':'workbench_only',
                             'resource_ids':ids,'revision':0,'notifications_sent':False}
    # Resolution may change recording/audit state, but must not rewrite existing tasks.
    after=snapshot()
    assert {k:v for k,v in before.items() if v[0]=='task'}=={k:v for k,v in after.items() if v[0]=='task'}
    with Session() as db:
        audits=[unpack(r) for r in db.scalars(select(Record).where(Record.kind=='audit'))
                if unpack(r).get('event')=='recording_attention_resolved']
    assert len(audits)==1 and audits[0]['details']=={'task_ids':ids,'tasks_created':False}
    assert ok(resolve(c,item,ids,idempotency_key=key))==result and snapshot()==after
    assert c.post(L+'/recordings/'+item['id']+'/cancel-dispatch',json={
        'version':row['version'],'idempotency_key':uuid4().hex}).status_code==409
    assert snapshot()==after


@pytest.mark.parametrize('flow_state,code,deleted,override,expected',[
    ('needs_attention','MULTI_ACTION_REVIEW_REQUIRED',False,{'version':99},'VERSION_CONFLICT'),
    ('succeeded','MULTI_ACTION_REVIEW_REQUIRED',False,{},'RECORDING_NOT_AWAITING_ATTENTION'),
    ('needs_attention','OTHER',False,{},'RECORDING_NOT_AWAITING_ATTENTION'),
    ('needs_attention','MULTI_ACTION_REVIEW_REQUIRED',True,{},'RECORDING_DELETED')])
def test_state_unchanged(pilot,flow_state,code,deleted,override,expected):
    """Reject stale, deleted or non-attention recording states without changing storage."""
    c=pilot.login()[0];item,ids=seed(c,flow_state,code,deleted);before=snapshot()
    response=resolve(c,item,ids,**override)
    assert response.status_code==409 and response.json()['error']['code']==expected
    assert snapshot()==before


@pytest.mark.parametrize('invalid',['excess','duplicate','empty','over20','missing','foreign'])
def test_invalid_tasks_unchanged(pilot,invalid):
    """Reject invalid task lists or foreign resources without changing storage."""
    from app.models import Session, Record
    from app.service import unpack, dump
    c=pilot.login()[0];item,ids=seed(c)
    if invalid=='foreign':
        with Session() as db:
            row=db.get(Record,ids[-1]);value=unpack(row);value['created_by']={'id':'other'}
            row.data=dump(value);db.commit()
    values={'excess':ids+[str(uuid4())],'duplicate':[ids[0]]*2,'empty':[],
            'over20':[str(uuid4()) for _ in range(21)],'missing':[str(uuid4())],'foreign':ids}[invalid]
    before=snapshot();response=resolve(c,item,values)
    assert response.status_code==(404 if invalid in ('foreign','missing') else 422),response.text
    if invalid in ('excess','duplicate'):assert response.json()['error']['code']=='ATTENTION_TASKS_INVALID'
    assert snapshot()==before


def test_member_allowlists(member_ai):
    """Allow resolution only through the documented POST routes for each member scope."""
    from app.personal_auth import member_allowed, delegate_allowed, allowed
    c=member_ai['c'];item,ids=seed(c,code='MODEL_ATTENTION_REQUIRED')
    path=L+'/recordings/'+item['id']+'/attention-resolved'
    assert all(check('POST',path) for check in (member_allowed,delegate_allowed,allowed))
    assert not member_allowed('GET',path) and not allowed('GET',path)
    assert ok(resolve(c,item,ids))['recording']['workflow']['state']=='succeeded'


def test_anonymous(pilot):
    """Reject unauthenticated resolution without changing any relevant records."""
    c=pilot.login()[0];item,ids=seed(c);before=snapshot()
    assert resolve(pilot.client(),item,ids).status_code in (401,403)
    assert snapshot()==before
