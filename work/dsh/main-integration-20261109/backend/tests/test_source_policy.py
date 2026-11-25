"""Non-TEST titles are allowed by product policy, only signed synthetic events."""
import os
import copy
import time
from datetime import datetime,timedelta,timezone
import pytest
from test_dws_import import bridge,records


def setup_policy(b,mode='source_auto'):
    from app.models import Session,Record
    from app import auth
    from app.service import unpack
    from app.source_policy import register_policy
    with Session() as db:
        account=db.get(Record,b['host'].control['account_id']);user=auth.public_account(unpack(account))
        row=register_policy(db,b['host'].control,user,dispatch_mode=mode)
        return row.id


def event(b,job):
    control=b['host'].control
    return {k:control[k] for k in ('generation','binding_id','profile_ref','leader_id')}|{
        'resource_id':job['candidate_resource_id'],'input_id':job['input_id'],
        'uploaded_at':int(time.time()),'time_evidence':'synthetic_uploaded_at','title':'设备检查指令（非TEST标题）'}


def complete_draft(b,text):
    from app.bridge_protocol import publish
    from test_dws_import import transcript,RESOURCE
    publish(b['fixtures']/'transcript.json',transcript(RESOURCE,text),replace=True)
    return b['run'](b['start']())


def process(b,policy_id,proof):
    from app.models import Session,Record
    from app.bridge_protocol import signed
    from app.source_policy import process_import
    with Session() as db:return process_import(db,db.get(Record,policy_id),signed(proof,b['host'].control['key']),b['host'].control)


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_all_new_bound_source_not_limited_to_test_titles(bridge):
    policy=setup_policy(bridge)
    due=datetime.now(timezone(timedelta(hours=8)))+timedelta(days=30)
    job=complete_draft(bridge,f'请安装部王志明在{due.year}-{due.month:02d}-{due.day:02d}下午3点前完成合成设备检查。')
    result=process(bridge,policy,event(bridge,job))
    assert result['state']=='confirmed' and result['confirmation_method']=='source_policy_auto_confirm'
    from app.service import unpack
    value=unpack(records('input')[0])
    assert value['confirmation_actor']['type']=='bound_source_policy'
    assert value['manual_text_usable_confirmed'] is False
    assert len(records('task'))==1
    assert process(bridge,policy,event(bridge,job))['state']=='confirmed'
    assert len(records('task'))==1
    assert any(unpack(r)['event']=='source_policy_auto_confirm' for r in records('audit'))


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_manual_mode_remains_optional(bridge):
    policy=setup_policy(bridge,'human');job=complete_draft(bridge,'请安装部王志明在2026-10-27下午3点前完成合成检查。')
    result=process(bridge,policy,event(bridge,job))
    assert result['state']=='pending_review' and not records('task')


@pytest.mark.parametrize('change,expected',[
    ('old','SOURCE_BEFORE_ENABLE'),('unknown_source','SOURCE_BINDING_UNKNOWN'),('unverified_time','SOURCE_TIME_UNVERIFIED')])
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_unknown_or_historical_source_does_not_authorize_body_or_dispatch(bridge,change,expected):
    policy=setup_policy(bridge)
    proof=event(bridge,{'candidate_resource_id':'arbitrary-source','input_id':'never-read-this-body'})
    if change=='old':proof['uploaded_at']-=3600
    if change=='unknown_source':proof['binding_id']='unknown'
    if change=='unverified_time':proof['time_evidence']='provider_start_time_only'
    result=process(bridge,policy,proof)
    assert result['code']==expected and result['body_read_authorized'] is False
    assert not records('input') and not records('task')


@pytest.mark.parametrize('text,code',[
    ('请王志明在2026-10-27下午3点前完成合成设备检查。','SOURCE_PERSON_UNRESOLVED'),
    ('请安装部王志明明天下午3点前完成合成设备检查。','SOURCE_DEADLINE_UNRESOLVED'),
    ('安装部王志明已经完成合成设备检查。','SOURCE_COMMAND_UNCLEAR'),
])
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_ambiguity_missing_fields_and_non_command_wait_for_review(bridge,text,code):
    policy=setup_policy(bridge);job=complete_draft(bridge,text)
    result=process(bridge,policy,event(bridge,job))
    assert result['state']=='pending_review' and result['code']==code
    assert not records('task') and not records('task_request')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_revocation_blocks_even_previously_signed_source_event(bridge):
    policy=setup_policy(bridge);job=complete_draft(bridge,'请安装部王志明在2026-10-27下午3点前完成合成设备检查。')
    from app.bridge_protocol import publish,BridgeError
    publish(bridge['state']/'config/dws-bridge.json',{'enabled':False},replace=True)
    with pytest.raises(BridgeError):process(bridge,policy,event(bridge,job))
    assert not records('task')
