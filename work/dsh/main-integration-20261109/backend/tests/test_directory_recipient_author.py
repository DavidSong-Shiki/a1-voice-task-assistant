"""Check recipient binding at the recording workflow's directory boundary.
Complete synthetic directory readers and in-process ASR/model fakes cover
selection, revision changes, ambiguity and approved synthetic uploads.
Full source evidence and server-owned scope must prevent stale or unsafe dispatch."""
import asyncio,copy,json
from uuid import uuid4
import pytest
from test_personal_pilot import pilot
from test_leader_console import ok,recording,upload
from test_recording_workflow_author import body as edit_body
from test_enterprise_directory_author import grant,sync,Reader
L='/api/v1/leader'

def directory_client(pilot):
 """Authorize and sync a synthetic directory, then return the leader client and employees."""
 grant(pilot);sync(pilot);c=pilot.login()[0];return c,ok(c.get(L+'/employees'))['items']
def selected(c,employee):
 """Return a recipient binding tied to current roster and authorization revisions."""
 state=ok(c.get(L+'/directory/status'));return {'employee_id':employee['id'],**{k:state[k] for k in ('roster_revision','authorization_revision')}}
def flow(pilot,text,mention,selection=None,**action):
 """Run fake-provider recording flow and return detail, call history and upload result."""
 from app import demo_mvp as m
 calls=[]
 async def asr(v):
     """Return the supplied transcript bound to the requested audio digest."""
     calls.append('asr');return {'text':text,'completeness':'full','audio_sha256':v['audio_sha256'],'evidence_kind':'synthetic_fixture'}
 async def model(v):
  """Return a synthetic plan with the requested recipient and action overrides."""
  calls.append('model');return {'evidence_kind':'synthetic_fixture','plan':{'schema_version':'workbench.1','needs_attention':False,'actions':[{'category':'execution','speech_act':'direct','task_text':'合成检查','assignee_mention':mention,'department_mention':None,'due_text':None,'no_due':True,'target_task_hint':None,'missing_fields':[],'evidence':[text],**action}]}}
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=asr,recording_analyzer=model)
 c=pilot.login()[0];r=recording(c,**({'recipient_selection':selection} if selection else {}));saved=ok(upload(c,r));return c,ok(c.get(L+'/recordings/'+r['id'])),calls,saved

def test_binding_saved_full_departments_replay_and_public_revision(pilot,tmp_path):
 """Preserve full departments and replay binding while exposing staleness after sync."""
 c,people=directory_client(pilot);person=next(p for p in people if len(p['departments'])==2);b=selected(c,person);key=uuid4().hex
 r=recording(c,idempotency_key=key,recipient_selection=b)
 assert r['recipient_selection']['state']=='valid' and len(r['recipient_selection']['employee']['departments'])==2
 assert recording(c,idempotency_key=key,recipient_selection=b)['id']==r['id']
 other=next(p for p in people if p['id']!=person['id'])
 assert c.post(L+'/recordings',json={'idempotency_key':key,'title':'合成本地录音','filename':'synthetic.wav','mime_type':'audio/wav','duration_ms':20,'recipient_selection':selected(c,other)}).status_code==409
 sync(pilot);view=ok(c.get(L+'/recordings/'+r['id']))['recipient_selection'];assert view['state']=='stale' and view['employee'] is None
 from app.personal_backup import backup_personal,validate_backup_personal
 dest=tmp_path/'bound';backup_personal(pilot.state,dest,private_config=pilot.private_config);_,meta=validate_backup_personal(dest,private_config=pilot.private_config);assert meta['counts']['leader_recording']==1

def test_missing_person_rejected_and_old_binding_hidden(pilot):
 """Reject removed recipients and hide unavailable details from old bindings."""
 c,people=directory_client(pilot);person=next(p for p in people if p['name']=='合成员工乙');b=selected(c,person);r=recording(c,recipient_selection=b)
 from app.enterprise_directory import approve_staged
 attempt,_=sync(pilot,remove={'synthetic-u2'});approve_staged(attempt['sync_id'],review_ref='synthetic:review')
 assert ok(c.get(L+'/recordings/'+r['id']))['recipient_selection']=={**b,'state':'unavailable','employee':None}
 response=c.post(L+'/recordings',json={'idempotency_key':uuid4().hex,'title':'合成','filename':'synthetic.wav','mime_type':'audio/wav','recipient_selection':b});assert response.status_code==404

def test_unique_full_source_automatically_creates_only_one_task(pilot):
 """Create one task for an unambiguous source recipient without sending notices."""
 c,people=directory_client(pilot);c,r,calls,_=flow(pilot,'请合成员工甲完成合成检查，不设截止时间。','合成员工甲')
 assert r['workflow']['state']=='succeeded',r['workflow'];assert r['instruction']['resources'][0]['assignee']['name']=='合成员工甲'
 assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1 and calls==['asr','model']
 assert ok(c.get('/api/v1/demo-mvp/notifications'))['items']==[]

def test_explicit_recipient_without_source_person_can_bind(pilot):
 """Use explicit preselection only when the source does not name a recipient."""
 c,people=directory_client(pilot);person=people[0];b=selected(c,person)
 c,r,calls,_=flow(pilot,'请完成合成检查，不设截止时间。',None,b)
 assert r['workflow']['state']=='succeeded',r['workflow'];assert r['instruction']['resources'][0]['assignee']['id']==person['id']
 assert r['recipient_selection']['state']=='valid' and calls==['asr','model']

@pytest.mark.parametrize('text,mention',[('请合成员工乙完成合成检查，不设截止时间。','合成员工乙'),('请合成员工甲和合成员工乙完成合成检查，不设截止时间。','合成员工甲')])
def test_source_conflict_cannot_be_overridden_by_preselection(pilot,text,mention):
 """Reject source recipients that conflict with the preselected person."""
 c,people=directory_client(pilot);person=next(p for p in people if p['name']=='合成员工甲')
 c,r,calls,_=flow(pilot,text,mention,selected(c,person));assert r['workflow']['code']=='PERSON_RECIPIENT_CONFLICT',r['workflow']
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]

def test_full_source_conditional_cannot_be_hidden_by_model_evidence(pilot):
 """Reject conditional source wording even when model evidence omits the condition."""
 c,people=directory_client(pilot);text='如果批准，请合成员工甲完成合成检查，不设截止时间。'
 c,r,calls,_=flow(pilot,text,'合成员工甲',evidence=['请合成员工甲完成合成检查，不设截止时间。'])
 assert r['workflow']['code']=='NON_DIRECT_OR_UNCERTAIN_ACTION' and ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]

def test_sync_changed_at_model_boundary_never_dispatches_old_recording(pilot):
 """Block dispatch when roster synchronization occurs during model analysis."""
 from app import demo_mvp as m
 c,people=directory_client(pilot);calls=[];text='请合成员工甲完成合成检查，不设截止时间。'
 async def asr(v):
     """Return synthetic ASR text and record the call."""
     calls.append('asr');return {'text':text,'completeness':'full','audio_sha256':v['audio_sha256'],'evidence_kind':'synthetic_fixture'}
 async def model(v):
  """Refresh the synthetic directory before returning the action plan."""
  from app.enterprise_directory import sync as run
  calls.append('model');await run(Reader(pilot.cfg['organization_id']))
  return {'evidence_kind':'synthetic_fixture','plan':{'schema_version':'workbench.1','needs_attention':False,'actions':[{'category':'execution','speech_act':'direct','task_text':'合成','assignee_mention':'合成员工甲','department_mention':None,'due_text':None,'no_due':True,'target_task_hint':None,'missing_fields':[],'evidence':[text]}]}}
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=asr,recording_analyzer=model)
 c=pilot.login()[0];r=ok(upload(c,recording(c)));r=ok(c.get(L+'/recordings/'+r['id']));assert r['workflow']['code']=='DIRECTORY_VERSION_CHANGED',r['workflow']
 # Provider checkpoints may exist, but a changed roster must fence the task write.
 assert calls==['asr','model'] and ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]

def test_manual_refresh_updates_original_task_id_without_reassign(pilot):
 """Refresh recipient revisions in place without changing task identity or assignee."""
 c,people=directory_client(pilot);person=next(p for p in people if p['name']=='合成员工甲');b=selected(c,person)
 c,r,calls,_=flow(pilot,'请完成合成检查，不设截止时间。',None,b);assert r['workflow']['state']=='succeeded',r['workflow']
 original=r['instruction']['resources'][0]['resource_id'];sync(pilot)
 request=edit_body(r,'请完成合成复查，不设截止时间。');url=L+'/recordings/'+r['id']+'/instruction'
 assert c.post(url,json=request).status_code==409
 request['recipient_selection']=selected(c,person);result=ok(c.post(url,json=request));assert result['operation']=='updated' and result['resources'][0]['resource_id']==original
 assert result['recording']['recipient_history'][-1]['before']['roster_revision']==b['roster_revision']
 assert ok(c.post(url,json=request))==result
 other=next(p for p in people if p['id']!=person['id']);new=edit_body(result['recording'],'请完成合成复查，不设截止时间。');new['recipient_selection']=selected(c,other)
 assert c.post(url,json=new).status_code==409
 assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1 and calls==['asr','model']

def test_homonym_waits_then_explicit_choice_uses_same_checkpoints(pilot):
 """Wait on homonym ambiguity and reuse checkpoints after explicit selection."""
 from app.enterprise_directory import sync as run
 class Twins(Reader):
  """Provide synthetic members with identical display names."""
  async def members(self,department,cursor):
   """Return a member page with deliberately identical names for selection testing."""
   page=await super().members(department,cursor)
   # Force equal names so only an explicit candidate choice can authorize dispatch.
   for p in page['list']:p['name']='同名合成人员'
   return page
 grant(pilot);asyncio.run(run(Twins(pilot.cfg['organization_id'])))
 c,r,calls,_=flow(pilot,'请同名合成人员完成合成检查，不设截止时间。','同名合成人员');assert r['workflow']['code']=='PERSON_SELECTION_REQUIRED',r['workflow']
 g=ok(c.get(L+'/person-selections/'+r['id']));assert len(g['candidates'])==2 and g['authorization_revision']==1
 request={'idempotency_key':uuid4().hex,'recording_version':g['recording_version'],'selection_version':g['selection_version'],'roster_revision':g['roster_revision'],'authorization_revision':g['authorization_revision'],'action_id':g['action_id'],'candidate_id':g['candidates'][0]['id']}
 result=ok(c.post(L+'/person-selections/'+r['id']+'/select',json=request));assert result['selection']['state']=='applied'
 assert ok(c.post(L+'/person-selections/'+r['id']+'/select',json=request))==result and calls==['asr','model']
 assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1

def test_directory_authorization_revision_revoked_at_provider_boundary(pilot):
 """Block dispatch if directory authorization is revoked during model analysis."""
 from app import demo_mvp as m
 c,people=directory_client(pilot);text='请合成员工甲完成合成检查，不设截止时间。'
 async def asr(v):
     """Return fixed synthetic text bound to the input audio digest."""
     return {'text':text,'completeness':'full','audio_sha256':v['audio_sha256'],'evidence_kind':'synthetic_fixture'}
 async def model(v):
  """Revoke directory authorization before returning a synthetic plan."""
  grant(pilot,enabled=False)
  return {'evidence_kind':'synthetic_fixture','plan':{'schema_version':'workbench.1','needs_attention':False,'actions':[{'category':'execution','speech_act':'direct','task_text':'合成','assignee_mention':'合成员工甲','department_mention':None,'due_text':None,'no_due':True,'target_task_hint':None,'missing_fields':[],'evidence':[text]}]}}
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=asr,recording_analyzer=model)
 c=pilot.login()[0];r=ok(upload(c,recording(c)));r=ok(c.get(L+'/recordings/'+r['id']));assert r['workflow']['state']!='succeeded'
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[] and c.get(r['audio_url']).status_code==200

def test_test_provider_never_targets_formal_directory(pilot):
 """Reject synthetic model dispatch against directory state marked as formal evidence."""
 from app import demo_mvp as m
 from app.enterprise_directory import authorize_all,sync as run
 class Formal(Reader):
     """Mark fake reader results as formal evidence without a real corporate read."""
     evidence_kind='dingtalk_readonly'
 # Fake reader/config only, not a real corporate read or permission grant.
 authorize_all(authorization_ref='synthetic:scope-boundary-test',synthetic=False)
 asyncio.run(run(Formal(pilot.cfg['organization_id'])))
 c,r,calls,_=flow(pilot,'请合成员工甲完成合成检查，不设截止时间。','合成员工甲')
 assert r['workflow']['code']=='SYNTHETIC_MODEL_REAL_DIRECTORY_FORBIDDEN'
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[] and c.get(r['audio_url']).status_code==200

@pytest.mark.parametrize('missing', [['assignee'],['assignee','due']])
def test_preselection_fills_only_sole_missing_assignee(pilot,missing):
 """Fill only a sole missing assignee from preselection, retaining other attention needs."""
 from app import demo_mvp as m
 c,people=directory_client(pilot);b=selected(c,people[0]);text='请完成合成检查，不设截止时间。'
 async def asr(v):
     """Return fixed synthetic text for recipient preselection testing."""
     return {'text':text,'completeness':'full','audio_sha256':v['audio_sha256'],'evidence_kind':'synthetic_fixture'}
 async def model(v):
     """Return a synthetic plan with the parameterized missing fields."""
     return {'evidence_kind':'synthetic_fixture','plan':{'schema_version':'workbench.1','needs_attention':True,'actions':[{'category':'execution','speech_act':'direct','task_text':'合成检查','assignee_mention':None,'department_mention':None,'due_text':None,'no_due':True,'target_task_hint':None,'missing_fields':missing,'evidence':[text]}]}}
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=asr,recording_analyzer=model)
 c=pilot.login()[0];r=ok(upload(c,recording(c,recipient_selection=b)));r=ok(c.get(L+'/recordings/'+r['id']))
 assert (r['workflow']['state']=='succeeded')==(missing==['assignee']),r['workflow']
 if missing!=['assignee']:assert r['workflow']['code']=='MODEL_ATTENTION_REQUIRED'

def test_known_approved_synthetic_audio_upload_requires_dedicated_state(pilot):
 """Reject approved synthetic audio when directory state is not isolated."""
 from app.enterprise_directory import authorize_all,sync as run
 from pathlib import Path
 # This test reads only an already approved public synthetic WAV, never media.
 path=Path(__file__).resolve().parent/'fixtures/automation/single-absolute.wav'
 assert path.is_file()
 class Formal(Reader):
     """Mark fake reader data as formal evidence to exercise scope rejection."""
     evidence_kind='dingtalk_readonly'
 authorize_all(authorization_ref='synthetic:scope-boundary',synthetic=False);asyncio.run(run(Formal(pilot.cfg['organization_id'])))
 c=pilot.login()[0];r=recording(c);response=upload(c,r,data=path.read_bytes())
 assert response.status_code==409 and response.json()['error']['code']=='SYNTHETIC_AUDIO_REQUIRES_ISOLATED_STATE'
 assert ok(c.get(L+'/recordings/'+r['id']))['audio_url'] is None
 assert ok(c.get(L+'/config'))['validation']['synthetic_audio_upload_enabled'] is False

def test_formal_history_cannot_be_relabelled_synthetic_for_replay(pilot):
 """Keep formal-history state ineligible for later synthetic replay."""
 from app.enterprise_directory import authorize_all,sync as run
 class Formal(Reader):
     """Mark fake reader data as formal to establish historical scope."""
     evidence_kind='dingtalk_readonly'
 authorize_all(authorization_ref='synthetic:prior-formal-scope',synthetic=False);asyncio.run(run(Formal(pilot.cfg['organization_id'])))
 grant(pilot);sync(pilot)
 c,r,calls,_=flow(pilot,'请合成员工甲完成合成检查，不设截止时间。','合成员工甲')
 assert r['workflow']['code']=='SYNTHETIC_AUDIO_REQUIRES_ISOLATED_STATE' and ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]
 assert not ok(c.get(L+'/config'))['validation']['synthetic_audio_upload_enabled']

def test_unknown_body_fields_cannot_switch_scope_and_dto_is_server_owned(pilot,tmp_path):
 """Reject client-owned scope fields and expose only server-derived validation scope."""
 import os
 from pathlib import Path
 c,people=directory_client(pilot);person=people[0];b=selected(c,person)
 assert c.post(L+'/recordings',json={'idempotency_key':uuid4().hex,'title':'合成','filename':'synthetic.wav','mime_type':'audio/wav','synthetic':True}).status_code==422
 c,r,calls,saved=flow(pilot,'请完成合成检查，不设截止时间。',None,b)
 config=ok(c.get(L+'/config'));assert config['features']['recipient_selection'] and config['validation']['synthetic_audio_upload_enabled']
 assert r['validation_scope']=='isolated_synthetic_directory'
 if os.getenv('A1_RECIPIENT_DTO_OUTPUT'):
  Path(os.environ['A1_RECIPIENT_DTO_OUTPUT']).write_text(json.dumps({'evidence_kind':'synthetic_https_asgi','leader_config':config,'recipient_create_request':b,'audio_upload_result':saved,'recording_detail':r},ensure_ascii=False,indent=2)+'\n')

def test_omitted_recipient_extensions_preserve_legacy_idempotency_signatures(pilot):
 """Preserve legacy idempotency payloads when optional extensions are omitted."""
 from app.leader_console import RecordingCreate
 from app.recording_workflow import Instruction
 from app.person_selections import Select
 old_create={'idempotency_key':uuid4().hex,'title':'合成','filename':'synthetic.wav','mime_type':'audio/wav','duration_ms':None}
 old_edit={'idempotency_key':uuid4().hex,'version':1,'input_version':None,'resource_versions':{},'text':'合成'}
 old_select={'idempotency_key':uuid4().hex,'recording_version':1,'selection_version':1,'roster_revision':'a'*64,'action_id':str(uuid4()),'candidate_id':'synthetic-a'}
 for cls,value in [(RecordingCreate,old_create),(Instruction,old_edit),(Select,old_select)]:
  assert cls(**value).model_dump()==value
 # True extensions must participate in signatures; a changed target cannot replay.
 selected_create={**old_create,'recipient_selection':{'employee_id':'dt-user-'+'b'*64,'roster_revision':'a'*64,'authorization_revision':1}}
 assert RecordingCreate(**selected_create).model_dump()==selected_create


def test_desktop_synthetic_upload_requires_approved_audio_and_isolated_draft(pilot):
 """Accept only approved synthetic bytes in an isolated draft without dispatching work."""
 from pathlib import Path
 import hashlib,os
 c,_=directory_client(pilot)
 cap=ok(c.get(L+'/config'))['validation']
 assert cap['synthetic_audio_upload_enabled'] and cap['instance_id'] and cap['notifications_to_employees'] is False
 assert cap['live_model_requests_enabled'] is False
 row=recording(c)
 endpoint=f"{L}/recordings/{row['id']}/audio"
 headers={'Content-Type':'audio/wav','X-A1-Idempotency-Key':uuid4().hex,
          'X-A1-Version':str(row['version']),'X-A1-Synthetic-Audio':'1'}
 approved=(Path(__file__).parent/'fixtures/automation/single-absolute.wav').read_bytes()
 response=c.put(endpoint,content=approved+b'changed',headers=headers)
 assert response.status_code==409
 assert response.json()['error']['code']=='SYNTHETIC_AUDIO_NOT_APPROVED'
 assert ok(c.get(f"{L}/recordings/{row['id']}"))['audio_url'] is None
 saved=ok(c.put(endpoint,content=approved,headers=headers))
 readback=c.get(endpoint)
 assert readback.status_code==200 and readback.content==approved
 assert saved['sha256']==hashlib.sha256(approved).hexdigest()
 assert saved['workflow']['code']=='ASR_NOT_CONFIGURED'
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]
 if dest:=os.getenv('A1_DESKTOP_UPLOAD_PROOF'):
  Path(dest).write_text(json.dumps({'evidence_kind':'real_app_https_asgi_synthetic_identity','capability':cap,
   'unapproved_status':response.status_code,'unapproved_code':response.json()['error']['code'],
   'approved_sha256':saved['sha256'],'approved_bytes':len(approved),'readback_bytes':len(readback.content),
   'recording_version':saved['version'],'workflow_code':saved['workflow']['code'],'local_tasks':0},ensure_ascii=False,indent=2)+'\n')


def test_manual_input_preserves_explicit_no_due_without_auto_dispatch(pilot):
 """Keep explicit no-deadline manual input as a draft without creating a task."""
 c,_=directory_client(pilot)
 value,_=pilot.draft(c,text='请合成员工甲检查设备，不设截止时间。')
 draft=ok(value)
 action,=draft['actions']
 assert draft['state']=='draft'
 assert action['no_due'] and action['due_at'] is None
 assert 'due_at_or_explicit_no_due' not in action['missing_fields']
 assert '截止时间' not in action['title']
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]


def test_duplicate_verified_alias_shows_candidates_without_binding(pilot):
 """Require selection for duplicate verified aliases without exposing alias internals."""
 from app.enterprise_directory import sync as directory_sync
 class Aliases(Reader):
  """Provide synthetic members sharing one verified alias."""
  async def members(self,department,cursor):
   """Return a member page with shared aliases to force recipient ambiguity."""
   page=await super().members(department,cursor)
   for member in page['list']:member['aliases']=['小甲']
   return page
 grant(pilot)
 asyncio.run(directory_sync(Aliases(pilot.cfg['organization_id'])))
 c,r,_,_=flow(pilot,'请小甲完成合成检查，不设截止时间。','小甲')
 assert r['workflow']['code']=='PERSON_SELECTION_REQUIRED',r['workflow']
 group=ok(c.get(f"{L}/person-selections/{r['id']}"))
 assert len(group['candidates'])==2
 assert all('aliases' not in candidate for candidate in group['candidates'])
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]
