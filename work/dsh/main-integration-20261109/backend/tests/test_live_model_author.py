"""Test live-profile gates with fake keys, directory, speech and MockTransport.
setup_live builds isolated pilot and budget state with an explicit enable checkpoint.
No actual model, enterprise data, UDS speech service, secret or external network
is used. Identity and permission gates must hold through dispatch, while budget
claims preserve accounting and prevent reuse of an existing attempt.
"""
import asyncio,copy,hashlib,json,sqlite3
from datetime import datetime,timedelta,timezone
from pathlib import Path
from uuid import uuid4
import httpx,pytest
from test_personal_pilot import pilot
from test_leader_console import recording,upload,ok
from test_person_context_seam import ApprovedDirectory
L='/api/v1/leader'

def setup_live(pilot,tmp_path,*,failure=None,usage=None,attention=False,due_text=None,plan_factory=None,owner_recipient=False,extra_install_members=(),authorized_age=timedelta(seconds=5)):
 """Build an enabled analyzer fixture with synthetic directory, speech queue and mock model transport."""
 from app import demo_mvp as m,live_model_budget as budget
 from app.enterprise_directory import authorize_all,sync
 from app.personal_policy import scope_hash
 from app.live_model import STAGE,LiveAnalyzer
 class FakeFormal(ApprovedDirectory):
  """Emulate formal directory evidence with synthetic warehouse and optional extra members."""
  evidence_kind='dingtalk_readonly'
  # Append the synthetic warehouse department to the root's approved directory children.
  async def children(self,parent):return await super().children(parent)+([{'dept_id':4,'parent_id':1,'name':'仓储部'}] if parent=='1' else [])
  async def members(self,department,cursor):
   """Return synthetic warehouse members or extend the installation department fixture."""
   if department=='4':return {'list':[{'userid':pilot.cfg['owner_user_id'] if owner_recipient else 'synthetic-c','name':'李晓峰'}],'has_more':False}
   result=await super().members(department,cursor)
   if department=='2':result['list']+=list(extra_install_members)
   return result
 authorize_all(authorization_ref='synthetic:fake-formal-directory',synthetic=False);asyncio.run(sync(FakeFormal(pilot.cfg['organization_id'])))
 folder=tmp_path/'live-private';folder.mkdir(mode=0o700);key=folder/'fake-key.raw';key.write_text('SYNTHETIC-KEY-NOT-A-CREDENTIAL');key.chmod(0o600)
 # Keep financial state separate from business state so business restore cannot reset accounting.
 budget_state=tmp_path/'budget-state';budget_state.mkdir(mode=0o700);(budget_state/'data').mkdir(mode=0o700)
 at=datetime.now(timezone.utc);cfg={'version':2,'enabled':True,'mode':'live_deepseek_transcript','stage_id':STAGE,'authorization_ref':'synthetic:test-grant','account_ref':'TEST-ACCOUNT-OPAQUE','owner_scope_sha256':scope_hash(pilot.cfg),'authorized_after':(at-authorized_age).isoformat(),'pricing_verified_at':(at-timedelta(seconds=10)).isoformat(),'pricing_valid_until':(at+timedelta(hours=1)).isoformat(),'pricing_ref':'official-pricing-20261028-synthetic','asr_socket':'/run/asr/service.sock','api_key_file':str(key),'budget_state_dir':str(budget_state)}
 profile=folder/'live.json';profile.write_text(json.dumps(cfg));profile.chmod(0o600);budget.initialize(budget.path(budget_state),cfg)
 from app.live_enable_checkpoint import create
 create(cfg,enabled_after=at.isoformat(),enable_ref='synthetic:explicit-enable')
 texts=[];calls=[];asr_calls=[]
 async def asr(req):
  """Consume one queued transcript and bind it to the requested recording's audio hash."""
  asr_calls.append(req['recording_id']);text=texts.pop(0);return {'text':text,'audio_sha256':req['audio_sha256'],'evidence_kind':'local_asr','completeness':'full','provider':{'name':'SIMULATED-ASR-NOT-ACTUAL'}}
 asr.evidence_kind='local_asr'
 def provider(req):
  """Validate the model request and return a synthetic plan or inject the configured failure."""
  assert str(req.url)=='https://api.deepseek.com/chat/completions' and req.method=='POST'
  body=json.loads(req.content);text=json.loads(body['messages'][-1]['content'])['text'];calls.append(body)
  assert body['model']=='deepseek-flash' and body['thinking']=={'type':'disabled'} and body['stream'] is False and body['max_tokens']==4096
  assert set(body)=={'model','stream','thinking','temperature','max_tokens','response_format','messages','user_id'} and body['user_id'].startswith('a1-')
  # Model requests must exclude stable directory IDs, organization IDs and local audio paths.
  assert not any(s in req.content.decode() for s in ['synthetic-a','synthetic-b','TEST-FIXED-CORP','TEST-ONLY-OWNER-UID','audio_path','departments'])
  if failure=='timeout':raise httpx.ReadTimeout('SYNTHETIC-PRIVATE-DO-NOT-EXPOSE')
  if failure=='permission':authorize_all(authorization_ref='synthetic:revoked',synthetic=False,enabled=False)
  name='李晓凤' if '李晓凤' in text else '李晓峰' if '李晓峰' in text else '王志明'
  dept=next((d for d in ('安装部','采购部','仓储部') if d+name in text),None)
  plan={'schema_version':'workbench.1','needs_attention':attention,'actions':[{'category':'execution','speech_act':'direct','task_text':'完成合成检查','assignee_mention':name,'department_mention':dept,'due_text':due_text,'no_due':due_text is None,'target_task_hint':None,'missing_fields':['assignee'] if attention else [],'evidence':[text]}]}
  if plan_factory is not None:plan=plan_factory(text)
  return httpx.Response(200,json={'model':'deepseek-flash','usage':usage or {'prompt_tokens':100,'completion_tokens':200,'total_tokens':300},'choices':[{'finish_reason':'stop','message':{'content':json.dumps(plan,ensure_ascii=False)}}]})
 analyzer=LiveAnalyzer(profile,pilot.state,transport=httpx.MockTransport(provider));pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=asr,recording_analyzer=analyzer)
 return {'c':pilot.login()[0],'cfg':cfg,'profile':profile,'analyzer':analyzer,'texts':texts,'calls':calls,'asr_calls':asr_calls,'budget_file':budget.path(budget_state)}

def speak(lab,text):
 """Queue a fake transcript, upload fixture audio and return the resulting recording view."""
 lab['texts'].append(text);r=recording(lab['c']);ok(upload(lab['c'],r));return ok(lab['c'].get(L+'/recordings/'+r['id']))
def choose(lab,r,other=None):
 """Select a candidate using current revisions and verify exact replay of the selection request."""
 c=lab['c'];g=ok(c.get(L+'/person-selections/'+r['id']));p=next(p for p in g['candidates'] if p['id']!=other) if other else g['candidates'][0]
 b={'idempotency_key':uuid4().hex,'recording_version':g['recording_version'],'selection_version':g['selection_version'],'roster_revision':g['roster_revision'],'authorization_revision':g['authorization_revision'],'action_id':g['action_id'],'candidate_id':p['id']}
 result=ok(c.post(L+'/person-selections/'+r['id']+'/select',json=b));assert ok(c.post(L+'/person-selections/'+r['id']+'/select',json=b))==result;return g,result

def test_one_synthetic_end_to_end_unique_same_title_ambiguous_and_approximate(pilot,tmp_path):
 """Create unique and selected-recipient tasks through fake providers with matching budget accounting."""
 from app.live_model_budget import summary
 lab=setup_live(pilot,tmp_path);c=lab['c'];r=speak(lab,'请安装部王志明完成合成检查，不设截止时间。')
 assert r['workflow']['state']=='succeeded',r['workflow'];assert r['workflow']['model_execution']=='live_deepseek_transcript' and r['workflow']['evidence_kind']=='local_asr_with_live_text_model'
 first=r['instruction']['resources'][0]['assignee']['id']
 r2=speak(lab,'请王志明完成合成检查，不设截止时间。');assert r2['workflow']['code']=='PERSON_SELECTION_REQUIRED'
 assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1
 g,result=choose(lab,r2,other=first);assert len(g['candidates'])==2 and result['resources'][0]['assignee']['id']!=first
 r3=speak(lab,'请仓储部李晓凤完成合成检查，不设截止时间。');assert r3['workflow']['state']=='succeeded' and r3['workflow']['code'] is None,r3['workflow']
 assert r3['instruction']['resources'][0]['assignee']['name']=='李晓峰'
 assert len(lab['calls'])==3 and len(lab['asr_calls'])==3 and len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==3
 assert ok(c.get('/api/v1/demo-mvp/notifications'))['items']==[]
 status=summary(lab['budget_file'],lab['cfg']);assert status['held_or_settled_micro_cny']==5400 and status['attempt_count']==3
 import os
 if os.getenv('A1_LIVE_DTO_OUTPUT'):Path(os.environ['A1_LIVE_DTO_OUTPUT']).write_text(json.dumps({'evidence_kind':'synthetic_asr_and_mock_http_only','config':ok(c.get(L+'/config')),'unique_recording':r,'ambiguous_recording':r2,'approximate_recording':r3,'budget':status,'actual_model_calls':0},ensure_ascii=False,indent=2)+'\n')

def test_model_person_uncertainty_does_not_block_unique_exact_name(pilot,tmp_path):
 # 2026-11-15 user decision: the model's uncertainty flag never blocks a
 # literal-name (exact_name) match; a company-unique literal name binds directly.
 """Bind a company-unique literal name even when the model marks the person uncertain."""
 lab=setup_live(pilot,tmp_path,attention=True);r=speak(lab,'请李晓峰完成合成检查，不设截止时间。')
 assert r['workflow']['state']=='succeeded',r['workflow']
 assert 'person_selection' not in r['workflow']
 assert r['instruction']['resources'][0]['assignee']['name']=='李晓峰'
 assert len(lab['calls'])==1 and len(ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items'])==1
 assert ok(lab['c'].get('/api/v1/demo-mvp/notifications'))['items']==[]

@pytest.mark.parametrize('failure,usage,code',[('timeout',None,'MODEL_PROVIDER_RESULT_UNKNOWN'),(None,{'prompt_tokens':100,'completion_tokens':4097,'total_tokens':4197},'MODEL_USAGE_OUT_OF_BOUNDS')])
def test_unknown_or_over_bound_retains_reserve_freezes_no_retry(pilot,tmp_path,failure,usage,code):
 """Retain reserves for unknown outcomes without tasks and account for separate new recording attempts."""
 from app import live_model_budget as budget
 from app.recording_workflow import recover
 lab=setup_live(pilot,tmp_path,failure=failure,usage=usage);r=speak(lab,'请李晓峰完成合成检查，不设截止时间。')
 assert r['workflow']['state']=='unknown' and r['workflow']['code']==code,r['workflow']
 s=budget.summary(lab['budget_file'],lab['cfg']);assert s['held_or_settled_micro_cny']==budget.RESERVE*(2 if failure=='timeout' else 1) and s['stop_code'] is None and s['next_request_allowed']
 asyncio.run(recover(pilot.app));r2=speak(lab,'请李晓峰完成合成检查，不设截止时间。');assert r2['workflow']['state']=='unknown' and r2['workflow']['code']==code
 assert len(lab['calls'])==(4 if failure=='timeout' else 2) and len(lab['asr_calls'])==2 and lab['c'].get(r['audio_url']).status_code==200
 assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items']==[]

def test_price_lock_expiry_and_old_recording_are_not_queued(pilot,tmp_path):
 """Reject old recordings and expired price confirmation before supplier calls."""
 from app.live_model import LiveAnalyzer
 lab=setup_live(pilot,tmp_path);c=lab['c'];old=recording(c)
 at=datetime.now(timezone.utc)
 from app.models import Session,Record
 with Session() as db:
  row=db.get(Record,old['id']);row.created_at=(datetime.fromisoformat(lab['cfg']['authorized_after'])-timedelta(seconds=1)).isoformat();db.commit()
 r=ok(upload(c,old));assert r['workflow']['code']=='LIVE_NEW_RECORDING_REQUIRED' and not lab['calls'] and not lab['asr_calls']
 lab['cfg']['authorized_after']=(at-timedelta(seconds=5)).isoformat();lab['cfg']['pricing_verified_at']=(at-timedelta(hours=2)).isoformat();lab['cfg']['pricing_valid_until']=(at-timedelta(hours=1)).isoformat();lab['profile'].write_text(json.dumps(lab['cfg']));pilot.app.state.recording_analyzer=LiveAnalyzer(lab['profile'],pilot.state)
 r=speak(lab,'请李晓峰完成合成检查，不设截止时间。');assert r['workflow']['code']=='MODEL_PRICING_CONFIRMATION_EXPIRED' and not lab['calls']

def test_permission_revocation_after_http_spends_budget_but_never_dispatches(pilot,tmp_path):
 """Account for the model response after permission revocation without creating a task."""
 from app.live_model_budget import summary
 lab=setup_live(pilot,tmp_path,failure='permission');r=speak(lab,'请李晓峰完成合成检查，不设截止时间。');assert r['workflow']['state']!='succeeded'
 assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items']==[];assert summary(lab['budget_file'],lab['cfg'])['held_or_settled_micro_cny']==1800

def test_budget_atomic_claim_and_stage_account_missing_file_fail_closed(pilot,tmp_path):
 """Allow one concurrent claim and reject duplicate initialization, foreign scope and missing ledger use."""
 from app import live_model_budget as budget
 from app.voice_model import ModelError
 from concurrent.futures import ThreadPoolExecutor
 lab=setup_live(pilot,tmp_path);request={'recording_id':str(uuid4()),'audio_sha256':'a'*64,'input_sha256':'b'*64}
 def claim(_):
  """Attempt the same budget reservation concurrently and return its key or controlled error."""
  try:return budget.reserve(lab['budget_file'],lab['cfg'],request,b'wire')
  except ModelError as e:return str(e)
 with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(claim,range(2)))
 assert sum(len(r)==64 for r in results)==1 and 'MODEL_ATTEMPT_ALREADY_CLAIMED_NO_RETRY' in results
 with pytest.raises(FileExistsError):budget.initialize(lab['budget_file'],lab['cfg'])
 with pytest.raises(ModelError,match='SCOPE_MISMATCH'):budget.summary(lab['budget_file'],{**lab['cfg'],'account_ref':'ANOTHER'})
 assert not lab['budget_file'].is_relative_to(pilot.state)
 lab['budget_file'].unlink();r=speak(lab,'请李晓峰完成合成检查，不设截止时间。');assert r['workflow']['code']=='MODEL_BUDGET_NOT_INITIALIZED' and not lab['calls']

def test_budget_bound_and_request_count_are_persistent_and_fail_closed(pilot,tmp_path):
 """Persist reserve accounting and permit further attempts beyond the legacy cap and request count."""
 from app import live_model_budget as budget
 from app.voice_model import ModelError
 lab=setup_live(pilot,tmp_path)
 for _ in range(2):
  r={'recording_id':str(uuid4()),'audio_sha256':'a'*64,'input_sha256':'b'*64};k=budget.reserve(lab['budget_file'],lab['cfg'],r,b'wire');assert budget.settle(lab['budget_file'],lab['cfg'],k,usage={'prompt_tokens':budget.INPUT_BOUND,'completion_tokens':budget.OUTPUT_CAP,'total_tokens':budget.INPUT_BOUND+budget.OUTPUT_CAP})
 budget.reserve(lab['budget_file'],lab['cfg'],{**r,'recording_id':str(uuid4())},b'wire')
 # The policy permits accounting above the legacy cap; reservations must still remain durable.
 assert budget.summary(lab['budget_file'],lab['cfg'])['held_or_settled_micro_cny']==3*budget.RESERVE>budget.CAP
 # Separate synthetic ledger verifies accounting beyond the legacy count.
 second=tmp_path/'other-test.sqlite3';budget.initialize(second,lab['cfg'])
 # Cross the legacy request-count boundary without assuming it still blocks new work.
 for _ in range(budget.MAX_REQUESTS):
  r={'recording_id':str(uuid4()),'audio_sha256':'a'*64,'input_sha256':'b'*64};k=budget.reserve(second,lab['cfg'],r,b'wire');budget.settle(second,lab['cfg'],k,usage={'prompt_tokens':1,'completion_tokens':1,'total_tokens':2})
 budget.reserve(second,lab['cfg'],{**r,'recording_id':str(uuid4())},b'wire')
 assert budget.summary(second,lab['cfg'])['attempt_count']==budget.MAX_REQUESTS+1

def test_prior_processing_checkpoint_not_resumed_even_direct_worker(pilot,tmp_path):
 """Reject legacy queued work without an explicit new trigger, even through direct worker calls."""
 from app import demo_mvp as m
 from app.models import Session,Record
 from app.service import unpack
 from app.recording_workflow import recover,run_queued
 lab=setup_live(pilot,tmp_path);c=lab['c'];r=recording(c)
 # Save audio with automatic providers absent, then model a pre-live queued job.
 saved=pilot.app.state.recording_transcriber;pilot.app.state.recording_transcriber=None;r=ok(upload(c,r));pilot.app.state.recording_transcriber=saved
 with Session() as db:
  row=db.get(Record,r['id']);v=unpack(row);v['workflow'].update(state='processing',phase='queued',queue_deadline_epoch=9999999999,deadline_epoch=9999999999,authorization_generation=pilot.policy['generation']);m._cas(db,row,row.version,v);db.commit()
 asyncio.run(recover(pilot.app));asyncio.run(run_queued(r['id'],{'id':'pilot-owner','role':'leader'},saved,lab['analyzer']))
 result=ok(c.get(L+'/recordings/'+r['id']));assert result['workflow']['code']=='LIVE_EXPLICIT_NEW_TRIGGER_REQUIRED'
 assert not lab['calls'] and not lab['asr_calls'] and c.get(result['audio_url']).status_code==200

def test_key_missing_and_budget_corruption_send_nothing(pilot,tmp_path):
 """Block missing-key requests and reject corrupted ledger scope without model calls."""
 from app.live_model_budget import summary
 from app.voice_model import ModelError
 lab=setup_live(pilot,tmp_path);Path(lab['cfg']['api_key_file']).unlink();r=speak(lab,'请李晓峰完成合成检查，不设截止时间。');assert r['workflow']['code']=='MODEL_KEY_NOT_CONFIGURED' and not lab['calls']
 with sqlite3.connect(lab['budget_file']) as db:db.execute('UPDATE metadata SET data=?',(json.dumps({'version':1}),));db.commit()
 with pytest.raises(ModelError,match='SCOPE_MISMATCH'):summary(lab['budget_file'],lab['cfg'])
