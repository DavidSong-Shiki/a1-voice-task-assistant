"""Opt-in acceptance using actual fixed UDS ASR, synthetic audio, and model replay.
Personal-pilot state and a fake directory isolate identity and business data.
Never discover services, load corporate private data, or request a live model.
Run only with A1_RECIPIENT_ACTUAL_ASR_SOCKET=/run/asr/service.sock explicitly set.
"""
import asyncio,hashlib,json,os
from pathlib import Path
from uuid import uuid4
import httpx,pytest
from test_personal_pilot import pilot
from test_leader_console import ok,recording,upload
from test_recording_workflow_author import body as edit_body
from test_enterprise_directory_author import Reader,grant
_REAL_HTTPX_UDS_HANDLE=httpx.AsyncHTTPTransport.handle_async_request
# Real socket use is permitted only by the exact explicit opt-in; normal test runs stay offline.
pytestmark=pytest.mark.skipif(os.getenv('A1_RECIPIENT_ACTUAL_ASR_SOCKET')!='/run/asr/service.sock',reason='actual fixed ASR socket not explicitly authorized')

def test_actual_uploaded_synthetic_audio_directory_and_single_action(pilot,monkeypatch,tmp_path):
 """With explicit socket opt-in, verify real ASR replay, recipient selection, and deadline blocking."""
 from app import demo_mvp as m
 from app.enterprise_directory import sync
 from app.local_asr import LocalAsr
 from app.automation_profile import ApprovedModelReplay
 from app.models import Session,Record
 from app.service import unpack,dump
 from sqlalchemy import select
 from datetime import datetime,timedelta,timezone
 from app import models,recording_workflow
 # Cover both Record.created_at's retained now() default and the past-due check.
 fixed=datetime(2026,10,30,8,tzinfo=timezone(timedelta(hours=8)))
 class FixedDatetime(datetime):
  """Provide a fixed recording/deadline calendar after directory synchronization."""
  @classmethod
  def now(cls,tz=None):
   """Return the fixed instant in the requested timezone or as a naive value."""
   return fixed.astimezone(tz) if tz is not None else fixed.replace(tzinfo=None)
 # Only this fixed Unix socket transport is restored; native identity remains fake.
 async def fixed_uds_only(transport,request):
  """Delegate only approved ASR host and endpoint requests to the captured real UDS transport."""
  assert request.url.host=='asr.internal' and request.url.path in ('/healthz','/v1/transcribe')
  return await _REAL_HTTPX_UDS_HANDLE(transport,request)
 monkeypatch.setattr(httpx.AsyncHTTPTransport,'handle_async_request',fixed_uds_only)
 class ApprovedDirectory(Reader):
  """Provide two synthetic departments with ambiguous same-name employees."""
  async def children(self,parent):
   """Return the two synthetic departments only for the root department."""
   return [{'dept_id':2,'parent_id':1,'name':'安装部'},{'dept_id':3,'parent_id':1,'name':'采购部'}] if parent=='1' else []
  async def members(self,department,cursor):
   """Return a same-name synthetic employee per approved department without pagination."""
   return {'list':[{'userid':'synthetic-a' if department=='2' else 'synthetic-b','name':'王志明'}] if department in ('2','3') else [],'has_more':False}
 grant(pilot);asyncio.run(sync(ApprovedDirectory(pilot.cfg['organization_id'])))
 # Sync must finish with real timestamps before fixing recording/deadline time.
 monkeypatch.setattr(models,'datetime',FixedDatetime)
 monkeypatch.setattr(recording_workflow,'datetime',FixedDatetime)
 manifest=Path(__file__).resolve().parents[1]/'src/app/approved-synthetic-model-results.json'
 replay=ApprovedModelReplay(manifest,hashlib.sha256(manifest.read_bytes()).hexdigest());asr=LocalAsr('/run/asr/service.sock');calls=[]
 async def transcriber(request):
  """Call fixed-socket ASR and record audio/text digests and provider evidence."""
  result=await asr(request);calls.append({'audio_sha256':request['audio_sha256'],'text_sha256':hashlib.sha256(result['text'].encode()).hexdigest(),'evidence_kind':result['evidence_kind'],'provider':result['provider']});return result
 transcriber.evidence_kind='local_asr'
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=transcriber,recording_analyzer=replay)
 c=pilot.login()[0];L='/api/v1/leader';fixtures=Path(__file__).parent/'fixtures/automation';proof={'evidence_kind':'actual_uds_asr_synthetic_audio_and_directory_approved_model_replay','live_model_calls':0,'real_identity_calls':0,'notifications_to_employees':0,'state_instance_id':m.settings.instance_id}
 r=recording(c);key=uuid4().hex;ok(upload(c,r,data=(fixtures/'single-absolute.wav').read_bytes(),key=key));detail=ok(c.get(L+'/recordings/'+r['id']))
 assert detail['workflow']['state']=='succeeded',detail['workflow'];task=detail['instruction']['resources'][0]['resource_id'];assert detail['workflow']['model_execution']=='approved_synthetic_replay'
 replay_upload=ok(upload(c,r,data=(fixtures/'single-absolute.wav').read_bytes(),key=key));assert len(calls)==1 and replay_upload['id']==r['id']
 edited=ok(c.post(L+'/recordings/'+r['id']+'/instruction',json=edit_body(detail,'请安装部王志明在2026-10-31下午4点前完成合成设备复查。')));assert edited['resources'][0]['resource_id']==task
 proof['unique']={'recording_id':r['id'],'task_id':task,'duplicate_upload_no_new_asr':True,'updated_same_id':True}
 ambiguous=recording(c);ok(upload(c,ambiguous,data=(fixtures/'ambiguous-person-must-block.wav').read_bytes()));g=ok(c.get(L+'/person-selections/'+ambiguous['id']));assert len(g['candidates'])==2
 assert any(n.get('type')=='person_selection' for n in ok(c.get(L+'/notifications'))['items'])
 selected=ok(c.post(L+'/person-selections/'+ambiguous['id']+'/select',json={'idempotency_key':uuid4().hex,'recording_version':g['recording_version'],'selection_version':g['selection_version'],'roster_revision':g['roster_revision'],'authorization_revision':g['authorization_revision'],'action_id':g['action_id'],'candidate_id':g['candidates'][0]['id']}));assert selected['selection']['state']=='applied'
 proof['ambiguous']={'recording_id':ambiguous['id'],'candidates':2,'internal_bell':True,'explicit_choice_dispatched':True}
 bad=recording(c)
 with Session() as db:
  row=db.get(Record,bad['id']);value=unpack(row)
  value['recording_time_verified']=False;row.data=dump(value);db.commit()
 ok(upload(c,bad,data=(fixtures/'unknown-anchor-must-block.wav').read_bytes()));failed=ok(c.get(L+'/recordings/'+bad['id']));assert failed['workflow']['code']=='DEADLINE_UNRESOLVED' and c.get(failed['audio_url']).status_code==200
 proof['blocked']={'recording_id':bad['id'],'code':failed['workflow']['code'],'audio_preserved':True}
 assert len(calls)==3 and len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==2 and ok(c.get('/api/v1/demo-mvp/notifications'))['items']==[]
 with Session() as db:
  proof['record_counts']={kind:len(list(db.scalars(select(Record).where(Record.kind==kind)))) for kind in ('leader_recording','task','task_request','mvp_notice')}
  assert all(unpack(row).get('validation_scope')=='isolated_synthetic_directory' for row in db.scalars(select(Record).where(Record.kind=='leader_recording')))
 proof['actual_asr_calls']=calls;proof['model_result_kind']='approved_result_replay';target=Path(os.getenv('A1_RECIPIENT_ASR_PROOF',str(tmp_path/'actual-asr-proof.json')));target.write_text(json.dumps(proof,ensure_ascii=False,indent=2)+'\n')
