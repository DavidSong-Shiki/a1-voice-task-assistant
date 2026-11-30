"""Test recording dispatch, edits, recovery, and authorization boundaries.
Synthetic identity/ASR, approved offline plans, and a reference calendar isolate personal state.
No external transport is used; recovery must honor durable claims and current authorization.
"""
from uuid import uuid4
from test_personal_pilot import pilot as base_pilot
from test_leader_console import recording,upload,ok
L='/api/v1/leader';TEXT='请安装部王志明在2026-12-30下午3点前完成合成设备检查。';NEW='请安装部王志明在2026-12-31下午4点前完成合成设备复查。'
def client(pilot,adapter=None):
 """Build and authenticate a personal app with optional synthetic transcription and fixture analysis."""
 from app import demo_mvp as m
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=adapter,recording_analyzer=fixture_analysis if adapter else None)
 return pilot.login()[0]
def details(c,r):
 """Fetch and validate a recording detail response."""
 return ok(c.get(L+'/recordings/'+r['id']))
def body(r,text=NEW):
 """Build an edit with the current recording, input, and resource versions."""
 i=r['instruction'];return {'idempotency_key':uuid4().hex,'version':r['version'],'input_version':i['version'] if i else None,'resource_versions':{v['resource_id']:v['version'] for v in i['resources']} if i else {},'text':text}
async def fixture_analysis(v):
 """Return the fixed synthetic extraction plan for workflow tests."""
 return {'evidence_kind':'synthetic_fixture','plan':{'schema_version':'workbench.1','needs_attention':False,'actions':[{'category':'execution','speech_act':'direct','task_text':'合成设备检查','assignee_mention':'王志明','department_mention':'安装部','due_text':'2026-12-30下午3点','no_due':False,'target_task_hint':None,'missing_fields':[],'evidence':[TEXT]}]}}
async def fixture_asr(v):
 """Return a fixed synthetic transcript bound to the request audio digest."""
 return {'text':TEXT,'completeness':'full','audio_sha256':v['audio_sha256'],'evidence_kind':'synthetic_fixture'}
def test_no_provider_preserves_audio(pilot):
 """Keep uploaded audio accessible without dispatch when ASR is not configured."""
 c=client(pilot);r=ok(upload(c,recording(c)));assert r['workflow']['code']=='ASR_NOT_CONFIGURED';assert r['dispatch']['state']=='not_dispatched';assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[];assert c.get(r['audio_url']).status_code==200
def test_audio_only_dispatch_no_manual_confirm(pilot):
 """Automatically dispatch one task from audio without manual confirmation or notifications."""
 c=client(pilot,fixture_asr);r=details(c,ok(upload(c,recording(c))));assert r['workflow']['state']=='succeeded',r
 assert r['dispatch']['state']=='dispatched' and len(r['instruction']['resources'])==1
 t=ok(c.get('/api/v1/demo-mvp/tasks/'+r['instruction']['resources'][0]['resource_id']));assert t['confirmation_method']=='automatic_workbench';assert ok(c.get('/api/v1/demo-mvp/notifications'))['items']==[]
def test_update_keeps_original_id_history_and_replay(pilot):
 """Update the original task ID, preserve history, and replay edits idempotently."""
 c=client(pilot,fixture_asr);r=details(c,ok(upload(c,recording(c))));ident=r['instruction']['resources'][0]['resource_id'];b=body(r);url=L+'/recordings/'+r['id']+'/instruction';v=ok(c.post(url,json=b))
 assert v['operation']=='updated' and v['resources'][0]['resource_id']==ident;assert v['instruction']['history'][0]['text']==TEXT
 assert ok(c.post(url,json=b))==v;assert c.post(url,json={**b,'text':TEXT}).status_code==409;assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1
 t=ok(c.get('/api/v1/demo-mvp/tasks/'+ident));assert len(t['command_history'])==1 and '复查' in t['title'];assert c.get(v['recording']['audio_url']).status_code==200
def test_stale_or_ambiguous_edit_preserves_task(pilot):
 """Reject stale or ambiguous edits while preserving the original task."""
 c=client(pilot,fixture_asr);r=details(c,ok(upload(c,recording(c))));ident=r['instruction']['resources'][0]['resource_id'];old=ok(c.get('/api/v1/demo-mvp/tasks/'+ident));url=L+'/recordings/'+r['id']+'/instruction';b=body(r);b['resource_versions'][ident]+=1;assert c.post(url,json=b).status_code==409
 b=body(r,'请王志明在2026-12-30下午3点前完成合成检查。');assert c.post(url,json=b).status_code==422;assert ok(c.get('/api/v1/demo-mvp/tasks/'+ident))==old
def test_unknown_provider_never_reinvoked_by_upload_replay(pilot):
 """Keep unknown provider outcomes unchanged on upload replay without further calls."""
 calls=[]
 async def fail(v):
  """Count the provider request and raise an unknown-result timeout."""
  calls.append(v);raise TimeoutError('synthetic-only')
 c=client(pilot,fail);original=recording(c);key=uuid4().hex;r=details(c,ok(upload(c,original,key=key)));assert r['workflow']['state']=='unknown' and len(calls)==2
 assert ok(upload(c,original,key=key))['workflow']['state']=='unknown' and len(calls)==2;assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]

import copy,json
from pathlib import Path
# Read only the specifically authorized, redacted synthetic results (no private siblings).
BASE=Path(__file__).resolve().parents[1]
FIXTURES=BASE/'tests/fixtures/automation'
REF=json.loads((FIXTURES/'reference.json').read_text())['cases']
MODEL={v['case_id']:v['plan'] for v in json.loads((FIXTURES/'model-results.json').read_text())['results']}

import pytest
@pytest.mark.parametrize('case',REF,ids=[v['id'] for v in REF])
def test_approved_reference_plan_replay_still_enforces_person_and_time(pilot,case):
 """Enforce recipient and time gates when replaying approved reference plans."""
 from app import demo_mvp as m
 async def transcriber(v):
  """Return reference text bound to the uploaded audio digest."""
  return {'text':case['reference'],'completeness':'full','audio_sha256':v['audio_sha256'],'evidence_kind':'synthetic_fixture'}
 async def analyzer(v):
  """Return a copied approved reference plan with replay provenance."""
  return {'plan':copy.deepcopy(MODEL[case['id']]),'evidence_kind':'approved_result_replay'}
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=transcriber,recording_analyzer=analyzer)
 c=pilot.login()[0];r=details(c,ok(upload(c,recording(c))))
 if case['expected']['dispatch']:
  assert r['workflow']['state']=='succeeded',r['workflow']
  resource=r['instruction']['resources'][0];assert resource['assignee']['id']==case['expected']['assignee_id'];assert resource['due_at']==case['expected']['due_at'];assert resource['no_due']==case['expected']['no_due']
 else:
  assert r['workflow']['state']=='needs_attention';assert r['dispatch']['resource_ids']==[];assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]
  assert r['workflow']['code']==('PERSON_SELECTION_REQUIRED' if case['id']=='ambiguous-person-must-block' else 'DEADLINE_UNRESOLVED')
 assert c.get(r['audio_url']).status_code==200

ASR=json.loads((FIXTURES/'asr.json').read_text())['cases']
ALL_MODEL={v['case_id']:v['plan'] for v in json.loads((FIXTURES/'model-results.json').read_text())['results']}
@pytest.mark.parametrize('case',ASR,ids=[v['id'] for v in ASR])
def test_actual_asr_model_outputs_offline_replay_are_not_permission(pilot,case):
 """Apply recipient and time checks to saved ASR/model output rather than treating replay as permission."""
 from app import demo_mvp as m
 reference=next(v for v in REF if v['id']==case['source_case_id'])
 async def transcriber(v):
  """Return saved ASR text as an offline fixture bound to the uploaded digest."""
  return {'text':case['text'],'completeness':'full','audio_sha256':v['audio_sha256'],'evidence_kind':'synthetic_fixture'}
 async def analyzer(v):
  """Return a copied saved model plan with explicit replay provenance."""
  return {'plan':copy.deepcopy(ALL_MODEL[case['id']]),'evidence_kind':'approved_result_replay'}
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=transcriber,recording_analyzer=analyzer)
 c=pilot.login()[0];r=details(c,ok(upload(c,recording(c))))
 must_block=not reference['expected']['dispatch'] or case['source_case_id']=='explicit-no-deadline'
 if must_block:
  assert r['workflow']['state']=='needs_attention' and r['dispatch']['resource_ids']==[]
  assert r['workflow']['code']==('DEADLINE_UNRESOLVED' if case['source_case_id']=='unknown-anchor-must-block' else 'PERSON_SELECTION_REQUIRED')
  assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]
 else:
  assert r['workflow']['state']=='succeeded';resource=r['instruction']['resources'][0]
  assert resource['assignee']['id']==reference['expected']['assignee_id'];assert resource['due_at']==reference['expected']['due_at']
 assert c.get(r['audio_url']).status_code==200


def test_synthetic_dto_export_and_declared_phase_budget(pilot,tmp_path):
 """Export synthetic DTO evidence and verify the declared polling budget."""
 c=client(pilot,fixture_asr);config=ok(c.get(L+'/config'));r=details(c,ok(upload(c,recording(c))))
 assert config['workflow']['polling_budget']=={'interval_ms':1500,'max_reads':120,'max_seconds':180}
 assert r['workflow']['phase']=='complete'
 result=ok(c.post(L+'/recordings/'+r['id']+'/instruction',json=body(r)))
 import os
 target=Path(os.environ.get('A1_WORKFLOW_DTO_OUTPUT',str(tmp_path/'dto-synthetic.json')))
 target.write_text(json.dumps({'evidence_kind':'synthetic_fixture','leader_config':config,'recording_detail_before_edit':r,'instruction_post_success':result},ensure_ascii=False,indent=2)+'\n')

import asyncio

def test_restart_unknown_claim_never_transcribes_again(pilot):
 """Recover interrupted provider claims as unknown without transcribing again."""
 from app import demo_mvp as m
 from app.models import Session
 from app.service import unpack,dump
 from app.recording_workflow import recover
 calls=[]
 async def fail(v):
  """Count the provider request and raise an unknown-result timeout."""
  calls.append(v);raise TimeoutError('synthetic-only')
 c=client(pilot,fail);r=details(c,ok(upload(c,recording(c))));assert len(calls)==2
 with Session() as db:
  row=m._get(db,r['id'],'leader_recording',{'id':'pilot-owner','role':'leader'},creator_only=True);v=unpack(row);v['workflow']['state']='processing';row.data=dump(v);row.version+=1;db.commit()
 asyncio.run(recover(pilot.app));assert len(calls)==2
 r=details(c,r);assert r['workflow']['state']=='unknown' and r['dispatch']['resource_ids']==[]

def test_restart_after_asr_checkpoint_only_runs_unclaimed_model(pilot):
 """Resume only an unclaimed model stage from a durable ASR checkpoint and create one task."""
 from app import demo_mvp as m
 from app.models import Session
 from app.service import unpack,dump
 from app.recording_workflow import recover
 calls=[]
 async def transcriber(v):
  """Count transcription requests and delegate to the fixed ASR fixture."""
  calls.append(v);return await fixture_asr(v)
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=transcriber)
 c=pilot.login()[0];r=details(c,ok(upload(c,recording(c))));assert r['workflow']['code']=='MODEL_NOT_CONFIGURED' and len(calls)==1
 with Session() as db:
  row=m._get(db,r['id'],'leader_recording',{'id':'pilot-owner','role':'leader'},creator_only=True);v=unpack(row);assert v['workflow']['asr_result']['text']==TEXT and not v['workflow'].get('model_claim');v['workflow']['state']='processing';row.data=dump(v);row.version+=1;db.commit()
 # Two recovery passes must consume the unclaimed model stage once and preserve the ASR checkpoint.
 pilot.app.state.recording_analyzer=fixture_analysis;asyncio.run(recover(pilot.app));asyncio.run(recover(pilot.app))
 r=details(c,r);assert len(calls)==1 and r['workflow']['state']=='succeeded';assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1

def test_expired_queue_is_failed_without_provider_request(pilot):
 """Fail expired queue entries without provider requests."""
 from app import demo_mvp as m
 from app.models import Session
 from app.service import unpack,dump
 from app.recording_workflow import recover
 c=client(pilot);r=ok(upload(c,recording(c)));calls=[]
 async def transcriber(v):
  """Record unexpected transcription calls before delegating to the fixture."""
  calls.append(v);return await fixture_asr(v)
 with Session() as db:
  row=m._get(db,r['id'],'leader_recording',{'id':'pilot-owner','role':'leader'},creator_only=True);v=unpack(row)
  v['workflow']={'state':'processing','phase':'queued','queue_deadline_epoch':0,'deadline_epoch':9999999999,'audio_sha256':v['sha256'],'authorization_generation':pilot.policy['generation']};row.data=dump(v);row.version+=1;db.commit()
 pilot.app.state.recording_transcriber=transcriber;pilot.app.state.recording_analyzer=fixture_analysis;asyncio.run(recover(pilot.app));r=details(c,r)
 assert not calls and r['workflow']['state']=='failed' and r['workflow']['code']=='QUEUE_TIMEOUT'

def test_processing_deadline_after_known_model_result_never_writes_task(pilot,monkeypatch):
 """Reject late known model results without tasks while preserving audio."""
 from app import demo_mvp as m
 from app import recording_workflow as workflow
 clock=[workflow.time.time()]
 monkeypatch.setattr(workflow.time,'time',lambda:clock[0])
 async def analysis(v):
  """Return a valid plan after advancing the fake clock beyond the processing budget."""
  result=await fixture_analysis(v);clock[0]+=181;return result
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=fixture_asr,recording_analyzer=analysis)
 c=pilot.login()[0];r=details(c,ok(upload(c,recording(c))))
 assert r['workflow']['state']=='failed' and r['workflow']['code']=='PROCESSING_DEADLINE_EXCEEDED'
 assert r['dispatch']['resource_ids']==[] and ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]
 assert c.get(r['audio_url']).status_code==200

@pytest.mark.parametrize('stage',['asr','model'])
@pytest.mark.parametrize('change',['stop','replace_generation'])
def test_revoke_or_new_generation_at_provider_boundary_stops_old_workflow(pilot,stage,change):
 """Block old workflow work when authorization stops or changes at either provider boundary."""
 from app import demo_mvp as m
 from app.models import Session,Record
 from app.service import unpack
 from app.personal_admin import stop_personal,activate_personal
 from sqlalchemy import select
 calls=[]
 def revoke():
  """Stop authorization or activate a new generation during provider execution."""
  if change=='stop':stop_personal(m.settings.state_dir)
  else:activate_personal(m.settings.state_dir,private_config=pilot.private_config)
 async def transcriber(v):
  """Record ASR execution and optionally revoke authorization before returning."""
  calls.append('asr')
  if stage=='asr':revoke()
  return await fixture_asr(v)
 async def analyzer(v):
  """Record model execution and optionally revoke authorization before returning."""
  calls.append('model')
  if stage=='model':revoke()
  return await fixture_analysis(v)
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=transcriber,recording_analyzer=analyzer)
 c=pilot.login()[0];r=ok(upload(c,recording(c)))
 assert calls==(['asr'] if stage=='asr' else ['asr','model'])
 with Session() as db:
  values=list(db.scalars(select(Record)));assert not [v for v in values if v.kind in ('task','task_request')]
  rec=next(v for v in values if v.id==r['id']);flow=unpack(rec)['workflow'];assert flow['state']=='blocked' and flow['code']=='AUTOMATION_AUTHORIZATION_CHANGED'
  if stage=='asr':assert not flow.get('model_claim')

def test_generation_change_after_apply_precheck_is_checked_inside_commit(pilot,monkeypatch):
 """Recheck authorization inside final commit after the earlier apply check succeeds."""
 from app import demo_mvp as m
 from app.models import Session,Record
 from app.service import unpack
 from app.personal_admin import activate_personal
 from sqlalchemy import select
 original=m._finish
 def intercept(db,key,signature,response,**kwargs):
  """Change authorization just before the real final commit checks it."""
  if kwargs.get('expected_authorization'):
   activate_personal(m.settings.state_dir,private_config=pilot.private_config)
  return original(db,key,signature,response,**kwargs)
 # Change generation after the apply precheck to prove authorization is checked inside final commit.
 monkeypatch.setattr(m,'_finish',intercept)
 c=client(pilot,fixture_asr);r=ok(upload(c,recording(c)))
 with Session() as db:
  rows=list(db.scalars(select(Record)));assert not [v for v in rows if v.kind in ('task','task_request')]
  flow=unpack(next(v for v in rows if v.id==r['id']))['workflow'];assert flow['state']=='blocked' and flow['code']=='AUTOMATION_AUTHORIZATION_CHANGED'


# Reproduce the original fixture calendar, independent of the machine date.
@pytest.fixture(autouse=True)
def reference_calendar():
 """Freeze the original fixture calendar while allowing real asynchronous scheduling."""
 from freezegun import freeze_time
 with freeze_time('2026-10-29 00:00:00+00:00',tick=True,real_asyncio=True):
  yield

@pytest.fixture
def pilot(base_pilot,request,monkeypatch):
 """Yield a legacy directory pilot with stable IDs and case-specific ambiguity or time evidence."""
 from test_enterprise_directory_author import Reader,grant
 from app.enterprise_directory import sync,stable_id
 class LegacyDirectory(Reader):
  """Serve synthetic legacy departments and employees through directory synchronization."""
  async def children(self,parent):
   """Return the legacy synthetic departments only for the root."""
   return [{'dept_id':2,'parent_id':1,'name':'安装部'},{'dept_id':3,'parent_id':1,'name':'采购部'},{'dept_id':4,'parent_id':1,'name':'仓储部'}] if parent=='1' else []
  async def members(self,department,cursor):
   """Return the department employee with a case-specific homophone collision when needed."""
   users={'2':('legacy-a','王志明'),'3':('legacy-b','王志明'),'4':('legacy-c','李晓峰')}
   value=users.get(str(department))
   members=[{'userid':value[0],'name':value[1]}] if value else []
   if str(department)=='4' and 'asr-explicit-no-deadline' in request.node.name:
    members.append({'userid':'legacy-c-homophone','name':'李晓锋'})
   return {'list':members,'has_more':False}
 grant(base_pilot)
 asyncio.run(sync(LegacyDirectory(base_pilot.cfg['organization_id'])))
 # Preserve exact identity assertions while adapting old fixture IDs to the
 # directory's deterministic IDs. Department/name assertions are unchanged.
 for case in REF:
  expected=case['expected']
  old=expected.get('assignee_id')
  if old and old.startswith('employee-'):
   expected['assignee_id']=stable_id('user',base_pilot.cfg['organization_id'],'legacy-'+old[-1])
 if 'unknown-anchor-must-block' in request.node.name:
  original_recording=recording
  def unverified_recording(c):
   """Create a recording and remove its verified-time flag for unknown-anchor cases."""
   result=original_recording(c)
   from app.models import Session,Record
   from app.service import unpack,dump
   with Session() as db:
    row=db.get(Record,result['id']);value=unpack(row)
    value['recording_time_verified']=False;row.data=dump(value);db.commit()
   return result
  monkeypatch.setitem(globals(),'recording',unverified_recording)
 yield base_pilot
