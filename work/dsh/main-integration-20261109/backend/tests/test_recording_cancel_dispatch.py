"""Test owner cancellation of in-flight recording transcription or model analysis.
Personal-pilot clients and event-controlled synthetic providers expose cancellation races.
Cancellation must retain audio while preventing task creation and provider retries.
"""
import asyncio,threading,pytest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from test_personal_pilot import pilot
from test_leader_console import recording,upload,ok
from test_recording_management_author import details
L='/api/v1/leader'

@pytest.mark.parametrize("stage",["asr","model"])
def test_cancel_during_model_preserves_no_task_and_no_provider_retry(pilot,stage):
 """Cancel in-flight ASR or model work without tasks or recovery-driven provider retries."""
 from app import demo_mvp as m
 from app.recording_workflow import recover
 started=threading.Event();release=threading.Event();calls=[];text='请安装部王志明完成合成检查，不设截止时间。'
 async def asr(v):
  """Record transcription and optionally pause it for in-flight cancellation."""
  calls.append('asr')
  if stage=='asr':started.set();await asyncio.to_thread(release.wait,5)
  return {'text':text,'completeness':'full','audio_sha256':v['audio_sha256'],'evidence_kind':'synthetic_fixture'}
 async def model(v):
  """Pause analysis until cancellation, then return an otherwise dispatchable plan."""
  calls.append('model');started.set();await asyncio.to_thread(release.wait,5);return {'evidence_kind':'synthetic_fixture','plan':{'schema_version':'workbench.1','needs_attention':False,'actions':[{'category':'execution','speech_act':'direct','task_text':'合成检查','assignee_mention':'王志明','department_mention':'安装部','due_text':None,'no_due':True,'target_task_hint':None,'missing_fields':[],'evidence':[text]}]}}
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=asr,recording_analyzer=model);c=pilot.login()[0];r=recording(c)
 # Cancel while the provider is paused, then release its otherwise valid result to test the stale-result gate.
 with ThreadPoolExecutor(max_workers=1) as pool:
  future=pool.submit(upload,c,r);assert started.wait(5);current=details(c,r);removed=ok(c.post(L+'/recordings/'+r['id']+'/cancel-dispatch',json={'idempotency_key':uuid4().hex,'version':current['version']}))['recording'];release.set();assert future.result(timeout=10).status_code==200
 asyncio.run(recover(pilot.app));assert not details(c,r)['deleted'] and details(c,r)['workflow']['code']=='OWNER_CANCELLED_DISPATCH' and calls==(['asr'] if stage=='asr' else ['asr','model']) and ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]


def test_cancel_state_version_owner_replay_and_media(pilot):
 """Enforce state, version, and CSRF checks while replaying cancellation and retaining audio."""
 from app import demo_mvp as m
 from app.models import Session,Record
 from app.service import unpack
 c=pilot.login()[0];r=ok(upload(c,recording(c)))
 url=L+'/recordings/'+r['id']+'/cancel-dispatch'
 body={'idempotency_key':uuid4().hex,'version':r['version']}
 assert c.post(url,json=body).status_code==409
 with Session() as db:
  row=db.get(Record,r['id']);v=unpack(row);v['workflow']={'state':'processing','phase':'queued'};m._cas(db,row,row.version,v);db.commit()
 current=details(c,r)
 assert c.post(url,json=body).status_code==409
 body={'idempotency_key':uuid4().hex,'version':current['version']}
 bad=pilot.client();bad.cookies.update(c.cookies);assert bad.post(url,json=body).status_code==403
 result=ok(c.post(url,json=body));assert result['operation']=='dispatch_cancelled' and not result['recording']['deleted']
 assert ok(c.post(url,json=body))==result
 assert c.get(result['recording']['audio_url']).status_code==200
 assert details(c,r)['workflow']['state']=='cancelled'
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]


def test_cancel_cannot_touch_foreign_or_dispatched_recording(pilot):
 """Reject cancellation of dispatched or foreign recordings without exposing foreign resources."""
 from app import demo_mvp as m
 from app.models import Session,Record
 from app.service import unpack
 c=pilot.login()[0];r=recording(c);url=L+'/recordings/'+r['id']+'/cancel-dispatch'
 with Session() as db:
  row=db.get(Record,r['id']);v=unpack(row);v['workflow']={'state':'processing'};v['input_id']='already-dispatched';m._cas(db,row,row.version,v);db.commit();version=row.version
 assert c.post(url,json={'idempotency_key':uuid4().hex,'version':version}).status_code==409
 with Session() as db:
  row=db.get(Record,r['id']);v=unpack(row);v['created_by']={'id':'other-owner'};m._cas(db,row,row.version,v);db.commit();version=row.version
 assert c.post(url,json={'idempotency_key':uuid4().hex,'version':version}).status_code==404
