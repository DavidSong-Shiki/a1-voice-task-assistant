"""Scheme 1 contract, using isolated synthetic recordings and mock providers."""
import asyncio
import sqlite3
import time

import pytest
from test_personal_pilot import pilot as base_pilot

from test_leader_console import recording, upload, ok
from test_recording_workflow_author import (
    pilot, reference_calendar, fixture_asr, fixture_analysis, details, TEXT, L,
)


def workflow_client(pilot, asr=fixture_asr, analyzer=fixture_analysis):
    from app import demo_mvp as m
    pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,
                          recording_transcriber=asr,recording_analyzer=analyzer)
    return pilot.login()[0]


def record(c):
    return details(c,ok(upload(c,recording(c))))


@pytest.mark.parametrize('missing,expected', [
    (['conflict','incomplete'],['conflict','incomplete']),
    (['unrecognized'],['unspecified']),
])
def test_attention_reasons_and_literal_fields(pilot,missing,expected):
    async def analyzer(request):
        model=await fixture_analysis(request)
        model['plan']['needs_attention']=True
        model['plan']['actions'][0]['missing_fields']=missing
        return model
    c=workflow_client(pilot,analyzer=analyzer);item=record(c);flow=item['workflow']
    assert (flow['state'],flow['code'])==('needs_attention','MODEL_ATTENTION_REQUIRED')
    assert flow['attention']=={'reasons':expected,'actions':[{
        'task_text':'合成设备检查','assignee_mention':'王志明','due_text':'2026-12-30下午3点','reasons':expected}]}
    assert item['dispatch']['resource_ids']==[]


def test_unspecified_attention_retries_once_then_succeeds(pilot):
    calls=[]
    async def analyzer(request):
        calls.append(request)
        model=await fixture_analysis(request)
        if len(calls)==1:
            model['plan']['needs_attention']=True
            model['plan']['actions'][0]['missing_fields']=[]
        return model
    c=workflow_client(pilot,analyzer=analyzer);flow=record(c)['workflow']
    assert flow['state']=='succeeded' and len(calls)==2
    assert flow['retry']=={'count':1,'reason':'MODEL_ATTENTION_REQUIRED'}


def test_free_text_attention_does_not_retry(pilot):
    calls=[]
    async def analyzer(request):
        calls.append(request)
        model=await fixture_analysis(request)
        model['plan']['needs_attention']=True
        model['plan']['actions'][0]['missing_fields']=['具体截止时刻']
        return model
    c=workflow_client(pilot,analyzer=analyzer);item=record(c);flow=item['workflow']
    assert (flow['state'],flow['code'])==('needs_attention','MODEL_ATTENTION_REQUIRED')
    assert len(calls)==1 and 'retry' not in flow
    assert flow['attention']['reasons']==['unspecified']
    assert item['dispatch']['resource_ids']==[]


def test_asr_timeout_retries_once_then_succeeds(pilot):
    calls=[]
    async def asr(request):
        calls.append(request)
        if len(calls)==1:raise TimeoutError('synthetic')
        return await fixture_asr(request)
    c=workflow_client(pilot,asr=asr);item=record(c)
    assert item['workflow']['state']=='succeeded' and len(calls)==2
    assert item['workflow']['retry']=={'count':1,'reason':'ASR_REQUEST_TIMEOUT'}


@pytest.mark.parametrize('stage',['asr','model','model_timeout','attention'])
def test_second_failure_keeps_terminal_state_and_never_recovers(pilot,stage):
    from app.voice_model import ModelError
    from app.recording_workflow import recover
    calls=[]
    async def failing(request):
        calls.append(request)
        if stage in ('asr','model_timeout'):raise TimeoutError('synthetic')
        if stage=='model':raise ModelError('MODEL_PROVIDER_RESULT_UNKNOWN')
        model=await fixture_analysis(request);model['plan']['needs_attention']=True
        model['plan']['actions'][0]['missing_fields']=[]
        return model
    c=workflow_client(pilot,asr=failing if stage=='asr' else fixture_asr,
                      analyzer=fixture_analysis if stage=='asr' else failing)
    item=record(c);flow=item['workflow']
    assert flow['state']==('needs_attention' if stage=='attention' else 'unknown')
    assert flow['code']=={'asr':'ASR_REQUEST_TIMEOUT','model':'MODEL_PROVIDER_RESULT_UNKNOWN',
                          'model_timeout':'PROVIDER_RESULT_UNKNOWN','attention':'MODEL_ATTENTION_REQUIRED'}[stage]
    assert flow['retry']['count']==1 and len(calls)==2
    assert item['dispatch']['resource_ids']==[]
    asyncio.run(recover(pilot.app))
    details(c,item)
    assert len(calls)==2


@pytest.mark.parametrize('category,code',[('local_validation','AUDIO_PATH_REJECTED'),
                                          ('service_rejection','AUDIO_DECODE_FAILED')])
def test_known_asr_rejection_does_not_retry(pilot,category,code):
    from app.local_asr import AsrError
    calls=[]
    async def asr(request):
        calls.append(request);raise AsrError(code,category)
    c=workflow_client(pilot,asr=asr);flow=record(c)['workflow']
    assert flow['state']=='blocked' and flow['code']==code and len(calls)==1
    assert 'retry' not in flow


@pytest.mark.parametrize('text',['嗯。',' 一，二！三？ \n','，。！？；、,.!?'])
def test_short_transcript_skips_model_and_observes_outcome(pilot,monkeypatch,text):
    from app import admin_center
    calls=[];outcomes=[]
    original=admin_center.observe_outcome
    def observe(*args,**kwargs):
        outcomes.append(kwargs)
        return original(*args,**kwargs)
    monkeypatch.setattr(admin_center,'observe_outcome',observe)
    async def asr(request):
        result=await fixture_asr(request);result['text']=text;return result
    async def analyzer(request):
        calls.append(request);return await fixture_analysis(request)
    c=workflow_client(pilot,asr=asr,analyzer=analyzer);flow=record(c)['workflow']
    assert (flow['state'],flow['code'])==('needs_attention','TRANSCRIPT_TOO_SHORT')
    assert not calls and 'retry' not in flow
    assert any(v.get('code')=='TRANSCRIPT_TOO_SHORT' for v in outcomes)


def test_queue_positions_are_global_and_return_only_a_number(pilot,monkeypatch):
    from app import demo_mvp as m
    from app.models import Session,Record
    from app.service import unpack,dump
    c=workflow_client(pilot,asr=None,analyzer=None)
    first=recording(c);second=recording(c)
    at=time.time()
    from app import recording_workflow as workflow
    monkeypatch.setattr(workflow.time,'time',lambda:at)
    with Session() as db:
        for index,item in enumerate((first,second)):
            row=db.get(Record,item['id']);value=unpack(row)
            # A different creator remains invisible to the requesting owner.
            if index==0:value['created_by']['id']='synthetic-other-owner'
            value['workflow']={'state':'processing','phase':'queued','queued_at':str(index),
                               'queue_deadline_epoch':at+300,'deadline_epoch':at+480}
            row.data=dump(value)
        db.commit()
        user={'id':'pilot-owner','role':'leader'}
        from app.leader_console import recording_view
        assert recording_view(db.get(Record,first['id']),db,user)['workflow']['queue_position']==0
    flow=details(c,second)['workflow']
    assert flow['queue_position']==1 and type(flow['queue_position']) is int
    listing=ok(c.get(L+'/recordings'))
    assert next(v for v in listing['items'] if v['id']==second['id'])['workflow']['queue_position']==1
    assert first['id'] not in str(listing)


def test_queue_deadline_is_300_seconds_and_processing_budget_is_180(pilot,monkeypatch):
    from app.models import Session,Record
    from app.service import unpack
    from app import recording_workflow as workflow
    from app import demo_mvp as m
    c=workflow_client(pilot,asr=None,analyzer=None);item=ok(upload(c,recording(c)))
    with Session() as db:
        row=db.get(Record,item['id']);value=unpack(row);value.pop('workflow');row.data=m.canonical(value);db.commit()
        assert workflow.queue_after_audio(db,{'id':'pilot-owner','role':'leader'},row,fixture_asr,fixture_analysis)
        flow=unpack(row)['workflow'];queued=flow['queue_deadline_epoch']-300
        assert flow['deadline_epoch']==queued+480
    clock=[queued+299];monkeypatch.setattr(workflow.time,'time',lambda:clock[0])
    assert details(c,item)['workflow']['state']=='processing'
    clock[0]=queued+301
    assert details(c,item)['workflow']['code']=='QUEUE_TIMEOUT'
    asyncio.run(workflow.run_queued(item['id'],{'id':'pilot-owner','role':'leader'},fixture_asr,fixture_analysis))
    assert details(c,item)['workflow']['code']=='QUEUE_TIMEOUT'
    cap=workflow.capability(fixture_asr,fixture_analysis)
    assert (cap['queue_seconds'],cap['processing_seconds'])==(300,180)


def test_model_retry_uses_distinct_budget_keys(pilot,tmp_path):
    from test_live_model_author import setup_live,speak
    from app import live_model_budget as budget
    calls=[]
    def plan(text):
        calls.append(text)
        return {'schema_version':'workbench.1','needs_attention':len(calls)==1,'actions':[{
            'category':'execution','speech_act':'direct','task_text':'完成合成检查','assignee_mention':'李晓峰',
            'department_mention':None,'due_text':None,'no_due':True,'target_task_hint':None,
            'missing_fields':[],'evidence':[text]}]}
    lab=setup_live(pilot,tmp_path,plan_factory=plan)
    item=speak(lab,'请李晓峰完成合成检查，不设截止时间。')
    assert item['workflow']['state']=='succeeded' and len(lab['calls'])==2
    assert item['workflow']['retry']=={'count':1,'reason':'MODEL_ATTENTION_REQUIRED'}
    with sqlite3.connect(lab['budget_file']) as db:
        rows=db.execute('SELECT key,recording_id FROM attempts ORDER BY started_at').fetchall()
    assert len(rows)==2 and rows[0][0]!=rows[1][0]
    assert {v[1] for v in rows}=={item['id'],item['id']+':retry1'}
    assert budget.summary(lab['budget_file'],lab['cfg'])['attempt_count']==2
