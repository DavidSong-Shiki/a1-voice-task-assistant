"""Run one-shot isolated acceptance inside the fixed candidate image, mounted read-only.
Use synthetic identity, exact approved TTS audio, actual private local ASR and approved model-result replay.
This is neither a server nor a production authentication mode; forbid paid external calls."""
import argparse,asyncio,hashlib,json,os,sys,time
from pathlib import Path
SOURCE=Path('/opt/pilot');sys.path[:0]=[str(SOURCE),str(SOURCE/'src')]

def main():
 """Verify approved ASR cases, edit idempotency and record counts with synthetic identity and model replay."""
 p=argparse.ArgumentParser();p.add_argument('--evidence-root',required=True);p.add_argument('--audio-root',required=True);a=p.parse_args()
 if os.geteuid()==0:raise ValueError('NONROOT_REQUIRED')
 root=Path(a.evidence_root);audio=Path(a.audio_root)
 if not root.is_absolute() or not audio.is_absolute() or any(x.is_symlink() for x in (root,*root.parents,audio,*audio.parents)):raise ValueError('UNSAFE_PATH')
 root.mkdir(mode=0o700,exist_ok=False);private=root/'private';private.mkdir(mode=0o700);secret=private/'fake-secret';secret.write_text('SYNTHETIC-NOT-A-REAL-CREDENTIAL', encoding='utf-8');secret.chmod(0o600)
 origin='https://synthetic-acceptance.example.invalid'
 cfg={'version':1,'enabled':True,'organization_id':'synthetic-asr-acceptance','owner_user_id':'synthetic-acceptance-owner','client_id':'synthetic-acceptance-app','app_secret_file':str(secret),'app_corp_binding_ref':'synthetic-app-evidence','owner_identity_binding_ref':'synthetic-owner-evidence','public_origin':origin,'display_name':'合成隔离验收','session_seconds':900,'trusted_proxy_ips':['127.0.0.1']}
 config=private/'config.json';config.write_text(json.dumps(cfg), encoding='utf-8');config.chmod(0o600)
 from app.personal_admin import initialize_personal
 initialize_personal(root/'state',private_config=config)
 from app import demo_mvp as m
 from app.models import Session,Record
 from app.service import unpack
 from app.local_asr import LocalAsr
 from app.automation_profile import ApprovedModelReplay
 import app,httpx
 if Path(app.__file__).resolve()!=SOURCE/'src/app/__init__.py':raise ValueError('WRONG_SOURCE')
 manifest=SOURCE/'src/app/approved-synthetic-model-results.json';entries=json.loads(manifest.read_text(encoding='utf-8'))['cases'];replay=ApprovedModelReplay(str(manifest),hashlib.sha256(manifest.read_bytes()).hexdigest())
 # Enforce a no-paid-network boundary even if future app code changes.
 original_send=httpx.AsyncClient.send
 async def local_only(self,request,*args,**kwargs):
  """Allow only the private ASR host through the acceptance HTTP client."""
  if request.url.host!='asr.internal':raise RuntimeError('ACCEPTANCE_FORBIDS_EXTERNAL_NETWORK')
  return await original_send(self,request,*args,**kwargs)
 httpx.AsyncClient.send=local_only
 # Return the fixed synthetic owner identity for the acceptance login.
 async def identity(*_args):return {'organization_id':cfg['organization_id'],'user_id':cfg['owner_user_id']}
 application=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=identity,recording_transcriber=LocalAsr(),recording_analyzer=replay)
 from fastapi.testclient import TestClient
 from sqlalchemy import select
 def value(response):
  """Require HTTP success and return the decoded JSON response."""
  if response.status_code!=200:raise ValueError('HTTP_'+str(response.status_code))
  return response.json()
 result={'evidence_kind':'actual_local_asr_with_approved_synthetic_model_replay','synthetic_identity':True,'actual_phone_audio':False,'live_model_requests':0,'external_notifications':0,'cases':[]}
 with TestClient(application,base_url=origin,client=('127.0.0.1',12345)) as c:
  c.headers['Origin']=origin;bootstrap=value(c.get('/api/v1/auth/config'));login=value(c.post('/api/v1/auth/dingtalk',json={'code':'synthetic-acceptance-code','login_nonce':bootstrap['login_nonce']}));c.headers['X-CSRF-Token']=login['csrf_token']
  for case_id in ('asr-single-absolute','asr-explicit-no-deadline'):
   sample=next(v for v in entries if v['case_id']==case_id);file=audio/(case_id.removeprefix('asr-')+'.wav');raw=file.read_bytes()
   if hashlib.sha256(raw).hexdigest()!=sample['audio_sha256']:raise ValueError('APPROVED_AUDIO_HASH_MISMATCH')
   rec=value(c.post('/api/v1/leader/recordings',json={'idempotency_key':'capture-'+case_id,'title':'合成隔离ASR验收','filename':file.name,'mime_type':'audio/wav'}));at=time.monotonic()
   value(c.put('/api/v1/leader/recordings/'+rec['id']+'/audio',content=raw,headers={'Content-Type':'audio/wav','X-A1-Version':str(rec['version']),'X-A1-Idempotency-Key':'upload-'+case_id}))
   detail=value(c.get('/api/v1/leader/recordings/'+rec['id']));status=detail['workflow']['state']
   assert status==('succeeded' if case_id=='asr-single-absolute' else 'needs_attention')
   if case_id=='asr-explicit-no-deadline':assert detail['workflow']['code']=='PERSON_RESOLUTION_REQUIRED' and detail['dispatch']['resource_ids']==[]
   else:valid=detail
   assert c.get(detail['audio_url']).status_code==200
   result['cases'].append({'case_id':case_id,'audio_sha256':sample['audio_sha256'],'state':status,'code':detail['workflow']['code'],'resources':len(detail['dispatch']['resource_ids']),'wall_seconds':time.monotonic()-at})
  current=valid['instruction'];resource=current['resources'][0];ident=resource['resource_id'];payload={'idempotency_key':'explicit-owner-edit-once','version':valid['version'],'input_version':current['version'],'resource_versions':{v['resource_id']:v['version'] for v in current['resources']},'text':'请安装部王志明在2026年10月31日下午4点前完成合成设备复查。'};url='/api/v1/leader/recordings/'+valid['id']+'/instruction'
  updated=value(c.post(url,json=payload));assert updated['operation']=='updated' and updated['resources'][0]['resource_id']==ident
  # A repeated key must return the same edit result without creating a second task.
  assert value(c.post(url,json=payload))==updated
  # The same key with different content must be rejected rather than overwrite prior evidence.
  assert c.post(url,json={**payload,'text':'变更同key的合成请求'}).status_code==409
  with Session() as db:
   rows=list(db.scalars(select(Record)));counts={k:sum(r.kind==k for r in rows) for k in ('leader_recording','input','task','task_request','mvp_notice')}
   assert counts=={'leader_recording':2,'input':1,'task':1,'task_request':0,'mvp_notice':0}
  result.update(aggregate=counts,original_task_id_preserved=True,same_key_replay_no_duplicate=True,changed_payload_same_key_rejected=True,history_preserved=bool(updated['instruction']['history']))
 path=root/'result.json';fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
 with os.fdopen(fd,'w', encoding='utf-8') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
 print(json.dumps({'state':'passed','evidence_kind':result['evidence_kind'],'actual_asr_cases':2,'live_model_requests':0,'task_count':1,'evidence_file':str(path)}))
if __name__=='__main__':main()
