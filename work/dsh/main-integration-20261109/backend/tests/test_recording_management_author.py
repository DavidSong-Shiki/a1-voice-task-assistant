"""Test reversible recording deletion with synthetic HTTPS owners, media, and providers.
Personal-pilot fixtures and event-controlled adapters expose in-flight deletion races.
Preserve media and existing tasks without restarting automation after restore.
"""
import asyncio,copy,threading
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from sqlalchemy import select
from test_personal_pilot import pilot
from test_leader_console import recording,upload,ok
L='/api/v1/leader'

def delete(c,items,key=None):
 """Request version-checked batch soft deletion with a supplied or unique idempotency key."""
 return c.post(L+'/recordings/delete',json={'idempotency_key':key or uuid4().hex,'items':[{'recording_id':r['id'],'version':r['version']} for r in items]})
def details(c,r):
 """Fetch and validate the current recording detail response."""
 return ok(c.get(L+'/recordings/'+r['id']))

def test_batch_delete_restore_preserves_media_backup_and_audit(pilot,tmp_path):
 """Delete and restore recordings idempotently while preserving audio, audit, and backup coverage."""
 from app.personal_backup import backup_personal,validate_backup_personal
 c=pilot.login()[0];a=ok(upload(c,recording(c)));b=recording(c);key=uuid4().hex;r=ok(delete(c,[a,b],key));assert r['operation']=='deleted' and r['tasks_preserved']
 assert all(v['deleted'] and v['deleted_by']['id']=='pilot-owner' for v in r['items']);assert ok(c.get(L+'/recordings'))['items']==[]
 assert len(ok(c.get(L+'/recordings?visibility=deleted'))['items'])==2 and len(ok(c.get(L+'/recordings?visibility=all'))['items'])==2
 assert ok(delete(c,[a,b],key))==r
 assert c.get(a['audio_url']).status_code==200
 assert upload(c,details(c,a)).status_code==409
 current=details(c,a);body={'idempotency_key':uuid4().hex,'version':current['version']};url=L+'/recordings/'+a['id']+'/restore';restored=ok(c.post(url,json=body))
 assert restored['operation']=='restored' and restored['automatic_processing_resumed'] is False and not restored['recording']['deleted']
 assert ok(c.post(url,json=body))==restored and len(ok(c.get(L+'/recordings'))['items'])==1
 assert any(v['event']=='recording_soft_deleted' for v in ok(c.get(L+'/history'))['items'])
 dest=tmp_path/'backup';backup_personal(pilot.state,dest,private_config=pilot.private_config);_,meta=validate_backup_personal(dest,private_config=pilot.private_config);assert meta['counts']['leader_recording']==2

def test_stale_or_foreign_batch_is_atomic_and_versions_do_not_leak(pilot):
 """Reject stale or foreign batch entries atomically without leaking foreign versions."""
 from app import demo_mvp as m
 from app.models import Session,Record
 from app.service import unpack
 c=pilot.login()[0];a=recording(c);b=recording(c);old={**b,'version':b['version']+10};r=delete(c,[a,old]);assert r.status_code==409 and r.json()['error']['details']['items']==[{'recording_id':b['id'],'code':'VERSION_CONFLICT','current_version':b['version']}]
 assert not details(c,a)['deleted'] and not details(c,b)['deleted']
 with Session() as db:
  row=db.get(Record,b['id']);v=unpack(row);v['created_by']={'id':'other-owner','name':'not visible'};m._cas(db,row,row.version,v);db.commit()
 r=delete(c,[a,b]);assert r.status_code==404 and r.json()['error']['details']['items']==[{'recording_id':b['id'],'code':'NOT_FOUND','current_version':None}]
 assert not details(c,a)['deleted']
 assert delete(c,[a,a]).status_code==422
 bad=pilot.client();bad.cookies.update(c.cookies);r=delete(bad,[a]);assert r.status_code==403

def test_existing_task_remains_and_deleted_mutations_fail(pilot):
 """Keep dispatched tasks unchanged and reject edits to deleted recordings."""
 from test_recording_workflow_author import client,fixture_asr,body as edit_body
 from test_person_selection_author import imported
 imported(pilot)
 c=client(pilot,fixture_asr);r=details(c,ok(upload(c,recording(c))));assert r['workflow']['state']=='succeeded';task=r['instruction']['resources'][0]['resource_id'];old=ok(c.get('/api/v1/demo-mvp/tasks/'+task));removed=ok(delete(c,[r]))['items'][0]
 assert removed['deleted'] and removed['dispatch']['resource_ids']==[task]
 assert ok(c.get('/api/v1/demo-mvp/tasks/'+task))['title']==old['title'] and ok(c.get('/api/v1/demo-mvp/tasks/'+task))['source_kind']==old['source_kind']
 assert c.post(L+'/recordings/'+r['id']+'/instruction',json=edit_body({**removed,'instruction':r['instruction']})).status_code==409
 assert c.post(L+'/recordings/'+r['id']+'/transcript',json={'idempotency_key':uuid4().hex,'version':removed['version'],'text':'合成'}).status_code==409
 assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1

def test_delete_then_restore_while_asr_inflight_cannot_dispatch_or_restart(pilot):
 """Prevent in-flight ASR from dispatching or restarting after deletion and restore."""
 from app import demo_mvp as m
 from app.recording_workflow import recover
 started=threading.Event();release=threading.Event();calls=[]
 async def asr(v):
  """Pause transcription while the owner deletes and restores the recording."""
  calls.append('asr');started.set();await asyncio.to_thread(release.wait,5);return {'text':'请安装部王志明完成合成检查，不设截止时间。','completeness':'full','audio_sha256':v['audio_sha256'],'evidence_kind':'synthetic_fixture'}
 async def model(v):
  """Fail if analysis is requested after deletion."""
  calls.append('model');raise AssertionError('must not parse after deletion')
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=asr,recording_analyzer=model);c=pilot.login()[0];r=recording(c)
 with ThreadPoolExecutor(max_workers=1) as pool:
  future=pool.submit(upload,c,r);assert started.wait(5)
  current=details(c,r);removed=ok(delete(c,[current]))['items'][0];assert removed['workflow']['state']=='cancelled'
  restored=ok(c.post(L+'/recordings/'+r['id']+'/restore',json={'idempotency_key':uuid4().hex,'version':removed['version']}))['recording'];assert restored['workflow']['code']=='RESTORED_RECORDING_MANUAL_REVIEW_REQUIRED'
  # Release the old ASR result only after restore; it must remain fenced from automatic dispatch.
  release.set();assert future.result(timeout=10).status_code==200
 asyncio.run(recover(pilot.app));final=details(c,r);assert final['workflow']['state']=='blocked' and calls==['asr'] and ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]
 assert c.get(final['audio_url']).status_code==200

def test_delete_during_model_preserves_no_task_and_no_provider_retry(pilot):
 """Prevent an in-flight model result from creating tasks or retrying after deletion."""
 from app import demo_mvp as m
 from app.recording_workflow import recover
 started=threading.Event();release=threading.Event();calls=[];text='请安装部王志明完成合成检查，不设截止时间。'
 async def asr(v):
  """Return a dispatchable synthetic transcript and record its call."""
  calls.append('asr');return {'text':text,'completeness':'full','audio_sha256':v['audio_sha256'],'evidence_kind':'synthetic_fixture'}
 async def model(v):
  """Pause analysis until deletion, then return a valid synthetic plan."""
  calls.append('model');started.set();await asyncio.to_thread(release.wait,5);return {'evidence_kind':'synthetic_fixture','plan':{'schema_version':'workbench.1','needs_attention':False,'actions':[{'category':'execution','speech_act':'direct','task_text':'合成检查','assignee_mention':'王志明','department_mention':'安装部','due_text':None,'no_due':True,'target_task_hint':None,'missing_fields':[],'evidence':[text]}]}}
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=asr,recording_analyzer=model);c=pilot.login()[0];r=recording(c)
 with ThreadPoolExecutor(max_workers=1) as pool:
  future=pool.submit(upload,c,r);assert started.wait(5);current=details(c,r);removed=ok(delete(c,[current]))['items'][0];release.set();assert future.result(timeout=10).status_code==200
 asyncio.run(recover(pilot.app));assert details(c,r)['deleted'] and calls==['asr','model'] and ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]
