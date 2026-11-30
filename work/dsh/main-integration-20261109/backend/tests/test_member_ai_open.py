"""Member AI paths use isolated directories and mock provider transport only.
Exercise member text and recording workflows through the leader API.
The member_ai fixture supplies isolated directory identities and mock model transport; authorization must be rechecked before task creation.
"""
import asyncio
import json
from uuid import uuid4

import pytest
from sqlalchemy import select

from test_personal_pilot import pilot
from test_text_dispatch import setup_text, text_plan, post_text, final_text
from test_leader_console import ok, recording, upload
from app_visibility_fake import visibility_fake  # noqa: F401

L = '/api/v1/leader'
D = '/api/v1/demo-mvp'
TEXT = '请李晓峰完成合成检查，不设截止时间。'


@pytest.fixture
def member_ai(pilot, tmp_path):
    """Build a logged-in member client with stable directory IDs and a mock text planner."""
    from app.enterprise_directory import stable_id
    lab = setup_text(pilot, tmp_path, plan_factory=lambda t: text_plan(t, assignee='李晓峰'))
    lab['pilot'] = pilot
    lab['a'] = stable_id('user', pilot.cfg['organization_id'], 'song-zl')
    lab['b'] = stable_id('user', pilot.cfg['organization_id'], 'li-xf')
    pilot.identity = {'organization_id': pilot.cfg['organization_id'], 'user_id': 'song-zl'}
    lab['c'] = pilot.login()[0]
    return lab


def test_member_ai_method_allowlist(member_ai):
    """Accept only member-supported methods and UUID routes, and reject privileged surfaces."""
    from app.personal_auth import member_allowed
    ident = str(uuid4())
    routes = {
        'GET': [L+'/recordings', L+'/recordings/'+ident, L+'/recordings/'+ident+'/audio',
                L+'/text-commands', L+'/text-commands/'+ident, D+'/inputs', D+'/inputs/'+ident,
                D+'/members', L+'/person-selections', L+'/person-selections/'+ident],
        'POST': [L+'/recordings', L+'/recordings/delete', L+'/text-commands',
                 L+'/text-commands/'+ident+'/cancel', D+'/inputs',
                 *[L+'/recordings/'+ident+'/'+v for v in ('restore','cancel-dispatch','transcript','instruction')],
                 *[D+'/inputs/'+ident+'/'+v for v in ('confirm','review-directory','delete')],
                 L+'/person-selections/'+ident+'/select'],
        'PUT': [L+'/recordings/'+ident+'/audio'],
    }
    for method, paths in routes.items():
        for path in paths:
            assert member_allowed(method, path), (method,path)
            assert not member_allowed('DELETE', path), path
            if ident in path:
                assert not member_allowed(method, path.replace(ident,'invalid-uuid'))
    assert not member_allowed('GET',D+'/session')
    for method in ('GET','POST','PUT','DELETE'):
        for path in (L+'/capture-pairs', L+'/capture-pairs/'+ident,
                     L+'/recordings/'+ident+'/confirm-capture', L+'/transcription-jobs',
                     L+'/recordings/'+ident+'/transcription-jobs', '/api/v1/admin/overview',
                     L+'/push/status', D+'/source-policies', D+'/test-batches'):
            assert not member_allowed(method,path), (method,path)
            response=member_ai['c'].request(method,path,json={} if method!='GET' else None)
            assert response.status_code==403, response.text


def test_member_natural_command_pipeline(member_ai):
    """Create one task as the member while keeping internal authorization fields private."""
    lab = member_ai
    result = final_text(lab['c'],post_text(lab['c'],TEXT))
    assert result['state']=='succeeded', result
    assert result['created_by']['id']==lab['a']
    assert result['resources'][0]['assignee']['id']==lab['b']
    assert len(lab['calls'])==1
    assert not {'member_actor_id','member_live_authorized'} & result['workflow'].keys()
    from app.models import Session, Record
    from app.service import unpack
    with Session() as db:
        task=unpack(db.get(Record,result['resources'][0]['resource_id']))
        assert task['created_by']['id']==lab['a'] and task['assignee']['id']==lab['b']
        flow=unpack(db.get(Record,result['id']))['workflow']
        assert flow['member_actor_id']==lab['a'] and flow['member_live_authorized'] is True
        assert not any(k.startswith('delegate_') for k in flow)


def test_member_recording_live_pipeline(member_ai):
    """Dispatch a member recording through fake ASR and one mocked model request."""
    lab=member_ai
    async def asr(request):
        """Return the synthetic transcript bound to the requested audio digest."""
        return {'text':TEXT,'completeness':'full','audio_sha256':request['audio_sha256'],'evidence_kind':'local_asr'}
    lab['pilot'].app.state.recording_transcriber=asr
    item=ok(upload(lab['c'],recording(lab['c'])))
    result=ok(lab['c'].get(L+'/recordings/'+item['id']))
    assert result['workflow']['state']=='succeeded', result
    assert result['created_by']['id']==lab['a']
    assert result['instruction']['resources'][0]['assignee']['id']==lab['b']
    assert len(lab['calls'])==1
    assert not {'member_actor_id','member_live_authorized'} & result['workflow'].keys()


def test_member_ai_creator_isolation(member_ai):
    """Hide a member's recordings, commands, and inputs from all other identities."""
    lab=member_ai;c=lab['c'];pilot=lab['pilot']
    command=final_text(c,post_text(c,TEXT));rec=recording(c)
    from app import demo_mvp as m
    from app.delegate_grant import key,actor_for_employee
    from app.models import Session
    with Session() as db:
        m._new(db,'personal_leader_grant',{'enabled':True,'actor_id':actor_for_employee(lab['b']),'name':'李晓峰'},key(pilot.cfg))
        db.commit()
    # A different ordinary member, the delegate, and the owner each remain isolated.
    for native in ('wang-a','li-xf',pilot.cfg['owner_user_id']):
        pilot.identity={'organization_id':pilot.cfg['organization_id'],'user_id':native}
        other=pilot.login()[0]
        for path in (L+'/recordings/'+rec['id'], L+'/text-commands/'+command['id'], D+'/inputs/'+command['input_id']):
            assert other.get(path).status_code==404, path
        assert other.post(L+'/text-commands/'+command['id']+'/cancel',json={'idempotency_key':uuid4().hex,'version':command['version']}).status_code==404
        assert other.post(D+'/inputs/'+command['input_id']+'/delete',json={'idempotency_key':uuid4().hex,'version':1}).status_code==404
        for resource in ('recordings','text-commands'):
            assert ok(other.get(L+'/'+resource))['items']==[]


@pytest.mark.parametrize('window', ['queued','result','commit'])
@pytest.mark.parametrize('kind', ['text','recording'])
def test_member_background_revoked(member_ai, monkeypatch, window, kind):
    """Revoke permission at each background checkpoint and require no task to commit."""
    from app import personal_auth as auth, text_dispatch as td, recording_workflow as rw, task_events
    lab=member_ai;enabled=[True]
    original=auth.member_login_allowed
    monkeypatch.setattr(auth,'member_login_allowed',lambda db,identifier: enabled[0] and original(db,identifier))
    async def asr(request):
        """Return the synthetic transcript bound to the requested audio digest."""
        return {'text':TEXT,'completeness':'full','audio_sha256':request['audio_sha256'],'evidence_kind':'local_asr'}
    lab['pilot'].app.state.recording_transcriber=asr
    # Authorization can change after enqueue, after analysis, or while flushing events.
    if window=='queued':
        target=td if kind=='text' else rw
        name='run_text_command' if kind=='text' else 'run_queued'
        original_run=getattr(target,name)
        async def revoke(*args):
            """Revoke member permission before invoking the original background runner."""
            enabled[0]=False
            await original_run(*args)
        monkeypatch.setattr(target,name,revoke)
    elif window=='result':
        name='analyze_text' if kind=='text' else '__call__'
        if kind=='text':
            original_analyze=lab['analyzer'].analyze_text
            async def analyze(request):
                """Return the original analysis after revoking permission to exercise result-time authorization."""
                result=await original_analyze(request);enabled[0]=False;return result
            monkeypatch.setattr(lab['analyzer'],'analyze_text',analyze)
        else:
            cls=type(lab['analyzer']);original_analyze=cls.__call__
            async def analyze(self,request):
                """Return the original analysis after revoking permission to exercise result-time authorization."""
                result=await original_analyze(self,request);enabled[0]=False;return result
            monkeypatch.setattr(cls,'__call__',analyze)
    else:
        original_flush=task_events.flush
        def flush(db):
            """Revoke permission after flushing pending task events to exercise commit-time authorization."""
            pending=bool(db.info.get('task_event_buffer'))
            original_flush(db)
            if pending:enabled[0]=False
        monkeypatch.setattr(task_events,'flush',flush)
    if kind=='text':post_text(lab['c'],TEXT)
    else:ok(upload(lab['c'],recording(lab['c'])))
    assert enabled[0] is False
    from app.models import Session,Record
    with Session() as db:
        assert list(db.scalars(select(Record).where(Record.kind=='task')))==[]
    assert len(lab['calls'])==(0 if window=='queued' else 1)


@pytest.mark.parametrize('kind,checkpoint', [(k,c) for k in ('text','recording') for c in ('queued','result','claim','revoked','unauthorized')] + [('recording','asr')])
def test_member_recovery_no_replay(member_ai, monkeypatch, kind, checkpoint):
    """Recover stored checkpoints without replaying a claimed or unauthorized model attempt."""
    from app import text_dispatch as td, recording_workflow as rw
    from app.models import Session,Record
    from app.service import unpack,dump
    lab=member_ai
    async def asr(request):
        """Return the synthetic transcript bound to the requested audio digest."""
        return {'text':TEXT,'completeness':'full','audio_sha256':request['audio_sha256'],'evidence_kind':'local_asr'}
    lab['pilot'].app.state.recording_transcriber=asr
    target=td if kind=='text' else rw
    name='run_text_command' if kind=='text' else 'run_queued'
    original=getattr(target,name)
    async def pause(*args):
     """Leave the queued workflow untouched so recovery can be exercised explicitly."""
     pass
    monkeypatch.setattr(target,name,pause)
    item=post_text(lab['c'],TEXT) if kind=='text' else ok(upload(lab['c'],recording(lab['c'])))
    with Session() as db:
        row=db.get(Record,item['id']);value=unpack(row);flow=value['workflow']
        # Persist checkpoints directly to model restart states without replaying providers.
        if kind=='recording' and checkpoint in ('result','claim','asr'):
            flow['asr_claim']={'attempts':1};flow['asr_result']={'text':TEXT,'completeness':'full','audio_sha256':value['sha256'],'evidence_kind':'local_asr'}
        if checkpoint in ('result','claim'):flow['model_claim']={'attempts':1}
        # A missing authorization checkpoint must never inherit permission from the current session.
        if checkpoint=='unauthorized':flow.pop('member_live_authorized')
        if checkpoint=='result':flow['model_result']={'plan':text_plan(TEXT,assignee='李晓峰'),'evidence_kind':'live_model_transcript'}
        row.data=dump(value);db.commit()
    monkeypatch.setattr(target,name,original)
    if checkpoint=='revoked':
        from app import personal_auth
        monkeypatch.setattr(personal_auth,'member_login_allowed',lambda db,identifier:False)
    asyncio.run(td.recover_text(lab['pilot'].app) if kind=='text' else rw.recover(lab['pilot'].app))
    with Session() as db:
        flow=unpack(db.get(Record,item['id']))['workflow']
        assert flow['state']==('processing' if checkpoint in ('revoked','unauthorized') else 'unknown' if checkpoint=='claim' else 'succeeded'),flow
        if checkpoint in ('revoked','unauthorized','claim'):
            assert list(db.scalars(select(Record).where(Record.kind=='task')))==[]
    assert len(lab['calls'])==(1 if checkpoint in ('queued','asr') else 0)


# Delegate regression is covered by the required tests/test_delegated_leader.py run,
# test_delegate_isolation_assignment_receipt_and_revoke covers structured text dispatch.


def test_delegate_unchanged(member_ai):
    """Preserve delegated dispatch and creator identity after enabling ordinary member workflows."""
    from app import demo_mvp as m
    from app.delegate_grant import key,actor_for_employee
    from app.models import Session
    lab=member_ai;pilot=lab['pilot']
    from test_text_dispatch import TextDirectory
    from app.enterprise_directory import sync
    class Directory(TextDirectory):
        """Extend the fake text directory with the configured owner's identity."""
        async def members(self,department,cursor):
            """Return the base directory page with the owner added to the installation department."""
            result=await super().members(department,cursor)
            if department=='2':result['list'].append({'userid':pilot.cfg['owner_user_id'],'name':'合成所有者'})
            return result
    asyncio.run(sync(Directory(pilot.cfg['organization_id'])))
    with Session() as db:
        m._new(db,'personal_leader_grant',{'enabled':True,'actor_id':actor_for_employee(lab['a']),'name':'宋政良'},key(pilot.cfg))
        db.commit()
    delegate=pilot.login()[0]
    # Delegate may still dispatch to its original authorized recipient set.
    text='请合成所有者完成合成检查，不设截止时间。'
    plan=text_plan(text,assignee='合成所有者')
    original=lab['analyzer'].transport
    import httpx
    def provider(request):
        """Record the mock request and return the owner-assignment plan with synthetic usage."""
        lab['calls'].append(request)
        return httpx.Response(200,json={'model':'deepseek-flash','usage':{'prompt_tokens':100,'completion_tokens':200,'total_tokens':300},'choices':[{'finish_reason':'stop','message':{'content':json.dumps(plan,ensure_ascii=False)}}]})
    lab['analyzer'].transport=httpx.MockTransport(provider)
    try:
        result=final_text(delegate,post_text(delegate,text))
    finally:
        lab['analyzer'].transport=original
    assert result['state']=='succeeded',result
    assert result['created_by']['id']==actor_for_employee(lab['a'])
    from app.enterprise_directory import stable_id
    assert result['resources'][0]['assignee']['id']==stable_id('user',pilot.cfg['organization_id'],pilot.cfg['owner_user_id'])
    assert len(lab['calls'])==1


@pytest.mark.parametrize('unavailable', ['preflight_error', 'non_live'])
@pytest.mark.parametrize('revoked', [False, True])
def test_member_recording_manual_fallback_when_model_unavailable(member_ai, monkeypatch, unavailable, revoked):
    """Keep authorized ASR for manual review when no live model is available, but stop revoked members."""
    from app import personal_auth as auth, recording_workflow as rw
    from app.models import Session, Record
    from app.service import unpack
    lab=member_ai;asr_calls=[];preflight_calls=[]
    async def asr(request):
        """Return the synthetic transcript bound to the requested audio digest."""
        asr_calls.append(request)
        return {'text':TEXT,'completeness':'full','audio_sha256':request['audio_sha256'],'evidence_kind':'local_asr'}
    lab['pilot'].app.state.recording_transcriber=asr
    if unavailable=='preflight_error':
        def preflight(*args):
            """Record the preflight attempt and simulate an unconfigured model key."""
            preflight_calls.append(args)
            raise rw.ModelError('MODEL_KEY_NOT_CONFIGURED')
        monkeypatch.setattr(lab['analyzer'],'preflight',preflight)
    else:
        monkeypatch.setattr(lab['analyzer'],'evidence_kind','synthetic_fixture')
    if revoked:
        original_run=rw.run_queued
        async def revoke(*args):
            """Revoke member permission before invoking the original background runner."""
            monkeypatch.setattr(auth,'member_login_allowed',lambda db,identifier:False)
            await original_run(*args)
        monkeypatch.setattr(rw,'run_queued',revoke)
    item=ok(upload(lab['c'],recording(lab['c'])))
    with Session() as db:
        flow=unpack(db.get(Record,item['id']))['workflow']
        assert flow['member_actor_id']==lab['a']
        assert flow.get('member_live_authorized') is not True
        if revoked:
            assert flow['code']=='AUTOMATION_AUTHORIZATION_CHANGED',flow
            assert asr_calls==[]
            assert 'asr_result' not in flow
        else:
            assert flow['state']=='needs_attention',flow
            assert flow['code']=='MEMBER_MANUAL_CONFIRMATION_REQUIRED',flow
            assert flow['asr_result']['text']==TEXT
            assert len(asr_calls)==1
        assert list(db.scalars(select(Record).where(Record.kind=='task')))==[]
    assert len(preflight_calls)==(1 if unavailable=='preflight_error' else 0)
    assert lab['calls']==[]
