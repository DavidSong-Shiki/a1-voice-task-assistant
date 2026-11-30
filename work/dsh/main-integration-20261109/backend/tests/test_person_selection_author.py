"""Server adapters use only explicit synthetic roster and in-process providers.
Test person-selection authorization and checkpoint continuation in recording APIs.
An explicit synthetic local roster and in-process ASR/model fakes exercise ambiguity, stale choices, concurrency, and backup; selection must not rerun providers.
"""
import copy
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import pytest
from test_personal_pilot import pilot
from test_leader_console import recording,upload,ok
L='/api/v1/leader'
@pytest.fixture(autouse=True)
def clean_roster(pilot):
 """Remove the local roster before and after each test to prevent inherited identity evidence."""
 path=pilot.state/'config/local-employee-roster.json';path.unlink(missing_ok=True)
 yield
 path.unlink(missing_ok=True)


def imported(pilot, *, revoke=None):
 """Import a synthetic authorized roster, optionally revoking one employee's permission."""
 from app.local_roster import import_roster
 people=[{'id':'employee-a','name':'王志明','department':'安装部','active':True,'authorized':True},{'id':'employee-b','name':'王志明','department':'采购部','active':True,'authorized':True},{'id':'employee-c','name':'李晓峰','department':'安装部','active':True,'authorized':True}]
 if revoke:
  for p in people:
   if p['id']==revoke:p['authorized']=False
 return import_roster(pilot.state,pilot.private_config,{'format':'a1-explicit-local-roster.1','synthetic':True,'people':people},authority_ref='synthetic:author-test',expires_at=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat())

def setup_flow(pilot,text,mention,department=None):
 """Run one synthetic recording through in-process ASR and model adapters and return its observed calls."""
 from app import demo_mvp as m
 calls=[]
 async def asr(v):
  """Record the fake ASR call and return the supplied text bound to the audio digest."""
  calls.append('asr');return {'text':text,'completeness':'full','audio_sha256':v['audio_sha256'],'evidence_kind':'synthetic_fixture'}
 async def model(v):
  """Record the fake model call and return one action with the requested name and department."""
  calls.append('model');return {'evidence_kind':'synthetic_fixture','plan':{'schema_version':'workbench.1','needs_attention':False,'actions':[{'category':'execution','speech_act':'direct','task_text':'合成检查','assignee_mention':mention,'department_mention':department,'due_text':None,'no_due':True,'target_task_hint':None,'missing_fields':[],'evidence':[text]}]}}
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=asr,recording_analyzer=model)
 c=pilot.login()[0];r=ok(upload(c,recording(c)));return c,ok(c.get(L+'/recordings/'+r['id'])),calls

def selection_body(group):
 """Build a versioned manual choice for employee-a from the current selection group."""
 return {'idempotency_key':uuid4().hex,'recording_version':group['recording_version'],'selection_version':group['selection_version'],'roster_revision':group['roster_revision'],'action_id':group['action_id'],'candidate_id':'employee-a'}

def test_unique_original_department_automatically_dispatches_once(pilot):
 """Automatically dispatch one department-qualified identity with one ASR and one model call."""
 imported(pilot);c,r,calls=setup_flow(pilot,'请安装部王志明完成合成检查，不设截止时间。','王志明','安装部')
 assert r['workflow']['state']=='succeeded',r
 assert r['instruction']['resources'][0]['assignee']['id']=='employee-a'
 assert calls==['asr','model'];assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1

def test_homonym_selection_continues_original_checkpoints_once(pilot):
 """Apply a manual homonym choice once and preserve original text without rerunning providers."""
 imported(pilot);c,r,calls=setup_flow(pilot,'请王志明完成合成检查，不设截止时间。','王志明')
 assert r['workflow']['code']=='PERSON_SELECTION_REQUIRED',r
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]
 group=ok(c.get(L+'/person-selections/'+r['id']));assert len(group['candidates'])==2
 import os,json
 from pathlib import Path
 capture={'evidence_kind':'synthetic_asgi','selection_pending':group,'notifications_pending':ok(c.get(L+'/notifications'))}
 body=selection_body(group);result=ok(c.post(L+'/person-selections/'+r['id']+'/select',json=body))
 assert result['selection']['state']=='applied' and len(result['resources'])==1
 capture['selection_post_success']=result
 if os.environ.get('A1_PERSON_DTO_OUTPUT'):Path(os.environ['A1_PERSON_DTO_OUTPUT']).write_text(json.dumps(capture,ensure_ascii=False,indent=2)+'\n')
 assert ok(c.post(L+'/person-selections/'+r['id']+'/select',json=body))==result
 assert calls==['asr','model'] and len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1
 assert ok(c.get(L+'/person-selections'))['items']==[]
 assert ok(c.get(L+'/recordings/'+r['id']))['transcript']['text']=='请王志明完成合成检查，不设截止时间。'

def test_near_name_only_candidate_still_waits_and_original_text_is_not_rewritten(pilot):
 """Keep a near-name candidate pending and retain the original unresolved wording."""
 imported(pilot);c,r,calls=setup_flow(pilot,'请理晓峰完成合成检查，不设截止时间。','理晓峰')
 assert r['workflow']['code']=='PERSON_SELECTION_REQUIRED'
 group=ok(c.get(L+'/person-selections/'+r['id']));assert [p['id'] for p in group['candidates']]==['employee-c']
 assert '理晓峰' in group['original_text'] and not group['dispatched']
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]

def test_roster_change_hides_candidates_and_rejects_old_choice(pilot):
 """Hide stale choices and reject confirmation after the selected employee loses authorization."""
 imported(pilot);c,r,calls=setup_flow(pilot,'请王志明完成合成检查，不设截止时间。','王志明');group=ok(c.get(L+'/person-selections/'+r['id']));body=selection_body(group)
 imported(pilot,revoke='employee-a')
 assert ok(c.get(L+'/person-selections/'+r['id']))['candidates']==[]
 assert c.post(L+'/person-selections/'+r['id']+'/select',json=body).status_code==404
 assert calls==['asr','model'] and ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]

def test_absent_roster_never_falls_back_to_seeded_directory(pilot):
 """Require an explicitly configured roster rather than silently trusting seeded identities."""
 c,r,calls=setup_flow(pilot,'请安装部王志明完成合成检查，不设截止时间。','王志明','安装部')
 assert r['workflow']['state']!='succeeded' and r['workflow']['code']=='ROSTER_NOT_CONFIGURED'
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]

def test_real_directory_document_is_not_imported_without_authority(pilot):
 """Reject a real-directory import without the required explicit authorization."""
 from app.local_roster import import_roster,RosterError
 with pytest.raises(RosterError,match='REAL_ROSTER_AUTHORIZATION_REQUIRED'):
  import_roster(pilot.state,pilot.private_config,{'format':'a1-explicit-local-roster.1','synthetic':False,'people':[]},authority_ref='synthetic:test',expires_at=(datetime.now(timezone.utc)+timedelta(hours=1)).isoformat())

def test_clear_message_keeps_unresolved_selection_and_pending_backup(pilot,tmp_path):
 """Clear attention notices without deleting pending selection state from the app or backup."""
 from app.personal_backup import backup_personal,validate_backup_personal
 imported(pilot);c,r,calls=setup_flow(pilot,'请王志明完成合成检查，不设截止时间。','王志明')
 notices=ok(c.get(L+'/notifications'));assert notices['items'][0]['type']=='person_selection' and notices['items'][0]['task_id'] is None
 ok(c.post(L+'/notifications/clear-all',json={'idempotency_key':uuid4().hex,'expected_revision':notices['revision']}))
 assert ok(c.get(L+'/notifications'))['items']==[] and len(ok(c.get(L+'/person-selections'))['items'])==1
 dest=tmp_path/'pending-backup';backup_personal(pilot.state,dest,private_config=pilot.private_config)
 _,meta=validate_backup_personal(dest,private_config=pilot.private_config);assert meta['counts']['leader_attention_event']==1

def test_owner_edit_fences_old_selection_and_wrong_candidate_cannot_write(pilot):
 """Reject unrelated candidates and invalidate old selection versions after an instruction edit."""
 imported(pilot);c,r,calls=setup_flow(pilot,'请王志明完成合成检查，不设截止时间。','王志明')
 group=ok(c.get(L+'/person-selections/'+r['id']));body=selection_body(group);wrong={**body,'candidate_id':'employee-c'}
 assert c.post(L+'/person-selections/'+r['id']+'/select',json=wrong).status_code==409
 from test_recording_workflow_author import body as edit_body
 edited=ok(c.post(L+'/recordings/'+r['id']+'/instruction',json=edit_body(r,'请安装部王志明完成合成复查，不设截止时间。')))
 assert len(edited['resources'])==1
 assert c.post(L+'/person-selections/'+r['id']+'/select',json=body).status_code==409
 assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1 and calls==['asr','model']

def test_concurrent_distinct_keys_apply_only_once(pilot):
 """Allow one of two concurrent distinct-key confirmations and create only one task."""
 from concurrent.futures import ThreadPoolExecutor
 imported(pilot);c,r,calls=setup_flow(pilot,'请王志明完成合成检查，不设截止时间。','王志明')
 group=ok(c.get(L+'/person-selections/'+r['id']));body=selection_body(group)
 def send(n):
  """Submit a fresh-key confirmation from an independent client sharing the authenticated session."""
  other=pilot.client();other.cookies.update(c.cookies);other.headers['X-CSRF-Token']=c.headers['X-CSRF-Token']
  return other.post(L+'/person-selections/'+r['id']+'/select',json={**body,'idempotency_key':str(uuid4())}).status_code
 # Distinct idempotency keys still compete for one versioned selection, so only one may commit.
 with ThreadPoolExecutor(max_workers=2) as pool:statuses=list(pool.map(send,range(2)))
 assert sorted(statuses)==[200,409]
 assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1 and calls==['asr','model']

def test_no_provider_failure_or_unknown_restarts_the_original_attempt(pilot):
 """Recover a pending selection without calling ASR or the model again."""
 from app import demo_mvp as m
 from app.recording_workflow import recover
 import asyncio
 imported(pilot);c,r,calls=setup_flow(pilot,'请王志明完成合成检查，不设截止时间。','王志明')
 asyncio.run(recover(pilot.app));assert calls==['asr','model']
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]

def test_permission_filter_does_not_prove_same_name_identity(pilot):
 """Keep same-name identity unresolved even when permission filtering leaves fewer candidates."""
 # Permission filtering does not prove which same-name person the speaker intended.
 imported(pilot,revoke='employee-b')
 c,r,calls=setup_flow(pilot,'请王志明完成合成检查，不设截止时间。','王志明')
 assert r['dispatch']['state']=='not_dispatched'
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]
