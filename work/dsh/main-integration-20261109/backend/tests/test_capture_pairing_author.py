"""Isolated HTTPS fake-SSO lifecycle; no real mic, provider, company or network."""
from uuid import uuid4
from sqlalchemy import select
from test_personal_pilot import pilot
from test_leader_console import ok,wav_bytes
P='/api/v1/leader/capture-pairs';E='/api/v1/capture';L='/api/v1/leader/recordings'

def pair(pilot,selection=None):
 c=pilot.login()[0];x=ok(c.post(P,json={'idempotency_key':uuid4().hex,**({'recipient_selection':selection} if selection else {})}));e=pilot.client();claim=ok(e.post(E+'/claim',json={'pair_code':x['pair_code']}));e.headers['X-CSRF-Token']=claim['csrf_token'];return c,e,x,claim

def approve(c,x,claim):
 p=ok(c.get(P+'/'+x['pair']['id']))['pair'];return ok(c.post(P+'/'+p['id']+'/approve',json={'idempotency_key':uuid4().hex,'version':p['version'],'verification_code':claim['verification_code']}))
def draft(e,x):
 body={'pair_id':x['pair']['id'],'idempotency_key':uuid4().hex,'title':'合成外部录音','filename':'sample.wav','mime_type':'audio/wav'}
 return ok(e.post(E+'/recordings',json=body)),body

def upload(e,r,key=None):return e.put(E+'/recordings/'+r['id']+'/audio',content=wav_bytes(),headers={'Content-Type':'audio/wav','X-A1-Version':str(r['version']),'X-A1-Idempotency-Key':key or uuid4().hex})

def test_explicit_approval_one_capture_owner_confirm_no_general_access(pilot):
 c,e,x,claim=pair(pilot)
 assert 'HttpOnly' in e.cookies.get('__Host-a1_capture','') or e.cookies.get('__Host-a1_capture')
 assert e.get('/api/v1/auth/session').status_code==401 and e.get('/api/v1/leader/employees').status_code==401
 assert e.post(E+'/recordings',json={'pair_id':x['pair']['id'],'idempotency_key':uuid4().hex,'title':'合成','filename':'x.wav','mime_type':'audio/wav'}).status_code==409
 assert pilot.client().post(E+'/claim',json={'pair_code':x['pair_code']}).status_code==409
 approve(c,x,claim);r,body=draft(e,x);assert ok(e.post(E+'/recordings',json=body))==r
 assert e.post(E+'/recordings',json={**body,'idempotency_key':uuid4().hex}).status_code==409
 saved=ok(upload(e,r));assert saved['audio_saved'] and saved['requires_owner_confirmation']
 assert set(saved)=={'id','version','mime_type','audio_saved','requires_owner_confirmation'}
 assert upload(e,r).status_code==409
 detail=ok(c.get(L+'/'+r['id']));assert detail['workflow']['code']=='CAPTURE_OWNER_CONFIRMATION_REQUIRED'
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]
 body={'idempotency_key':uuid4().hex,'version':detail['version'],'audio_sha256':detail['sha256']}
 result=ok(c.post(L+'/'+r['id']+'/confirm-capture',json=body));assert result['operation']=='capture_confirmed' and result['automatic_processing_queued'] is False
 assert result['recording']['workflow']['code']=='ASR_NOT_CONFIGURED'
 assert ok(c.post(L+'/'+r['id']+'/confirm-capture',json=body))==result
 assert c.post(L+'/'+r['id']+'/confirm-capture',json={**body,'idempotency_key':uuid4().hex}).status_code==409

def test_logout_revoke_csrf_and_expiry_fail_closed(pilot):
 from app.models import Session,Record
 from app import demo_mvp as m
 from app.service import unpack
 c,e,x,claim=pair(pilot);approve(c,x,claim);r,_=draft(e,x)
 bad=pilot.client();bad.cookies.update(e.cookies);assert upload(bad,r).status_code==403
 assert c.post('/api/v1/auth/logout',json={}).status_code==200
 assert e.get(E+'/session').status_code==401 and upload(e,r).status_code==401
 c,e,x,claim=pair(pilot);p=approve(c,x,claim)['pair'];assert c.post(P+'/'+p['id']+'/revoke',json={'idempotency_key':uuid4().hex,'version':p['version']}).status_code==200
 assert e.get(E+'/session').status_code==403
 c,e,x,claim=pair(pilot)
 with Session() as db:
  row=db.get(Record,x['pair']['id']);v=unpack(row);v['expires_at']='2000-01-01T00:00:00+00:00';m._cas(db,row,row.version,v);db.commit()
 assert e.get(E+'/session').status_code==401
 assert approve_expired(c,x,claim).status_code==401

def approve_expired(c,x,claim):
 p=ok(c.get(P+'/'+x['pair']['id']))['pair'];assert p['state']=='expired'
 return c.post(P+'/'+p['id']+'/approve',json={'idempotency_key':uuid4().hex,'version':p['version'],'verification_code':claim['verification_code']})

def test_unknown_invalid_upload_consumed_and_backup_strips_capabilities(pilot,tmp_path):
 from app.personal_backup import backup_personal,validate_backup_personal
 import sqlite3
 c,e,x,claim=pair(pilot);approve(c,x,claim);r,_=draft(e,x)
 response=e.put(E+'/recordings/'+r['id']+'/audio',content=b'not-wave',headers={'Content-Type':'audio/wav','X-A1-Version':str(r['version']),'X-A1-Idempotency-Key':uuid4().hex})
 assert response.status_code==422
 session=ok(e.get(E+'/session'));assert session['state']=='uploading' and session['recording']['audio_saved'] is False
 assert upload(e,r).status_code==409
 dest=tmp_path/'capture-backup';backup_personal(pilot.state,dest,private_config=pilot.private_config);validate_backup_personal(dest,private_config=pilot.private_config)
 with sqlite3.connect(dest/'business.sqlite3') as db:assert db.execute("select count(*) from records where kind like 'capture_%'").fetchone()[0]==0

def test_external_body_cannot_supply_identity_or_recipient(pilot):
 c,e,x,claim=pair(pilot);approve(c,x,claim)
 assert e.post(E+'/recordings',json={'pair_id':x['pair']['id'],'idempotency_key':uuid4().hex,'title':'合成','filename':'x.wav','mime_type':'audio/wav','created_by':{'id':'other'}}).status_code==422
 assert e.post('/api/v1/capture/anything',json={}).status_code==401

def test_confirm_is_only_processing_trigger_and_replay_does_not_repeat(pilot):
 from app import demo_mvp as m
 from test_person_selection_author import imported
 from test_recording_workflow_author import fixture_asr,fixture_analysis
 calls=[];imported(pilot)
 async def asr(value):calls.append('asr');return await fixture_asr(value)
 async def model(value):calls.append('model');return await fixture_analysis(value)
 pilot.app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=pilot.resolver,recording_transcriber=asr,recording_analyzer=model)
 c,e,x,claim=pair(pilot);approve(c,x,claim);r,_=draft(e,x);ok(upload(e,r));assert calls==[]
 detail=ok(c.get(L+'/'+r['id']));assert c.post(L+'/'+r['id']+'/transcript',json={'idempotency_key':uuid4().hex,'version':detail['version'],'text':'合成'}).status_code==409
 assert c.post(L+'/'+r['id']+'/instruction',json={'idempotency_key':uuid4().hex,'version':detail['version'],'text':'请安装部王志明完成合成检查，不设截止时间。','input_version':None,'resource_versions':{}}).status_code==409
 assert c.put(L+'/'+r['id']+'/audio',content=wav_bytes(),headers={'Content-Type':'audio/wav','X-A1-Version':str(detail['version']),'X-A1-Idempotency-Key':uuid4().hex}).status_code==409
 body={'idempotency_key':uuid4().hex,'version':detail['version'],'audio_sha256':detail['sha256']};response=ok(c.post(L+'/'+r['id']+'/confirm-capture',json=body));assert response['automatic_processing_queued'] is True
 detail=ok(c.get(L+'/'+r['id']));assert detail['workflow']['state']=='succeeded' and calls==['asr','model']
 assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1
 assert ok(c.post(L+'/'+r['id']+'/confirm-capture',json=body))==response and calls==['asr','model']
 assert ok(c.get('/api/v1/demo-mvp/notifications'))['items']==[]

def test_revoke_during_stream_and_concurrent_attempt_cannot_save(pilot):
 import threading
 from concurrent.futures import ThreadPoolExecutor
 c,e,x,claim=pair(pilot);approve(c,x,claim);r,_=draft(e,x);started=threading.Event();release=threading.Event()
 def stream():
  yield wav_bytes()[:20];started.set();assert release.wait(5);yield wav_bytes()[20:]
 def first():return e.put(E+'/recordings/'+r['id']+'/audio',content=stream(),headers={'Content-Type':'audio/wav','X-A1-Version':str(r['version']),'X-A1-Idempotency-Key':uuid4().hex})
 with ThreadPoolExecutor(max_workers=1) as pool:
  future=pool.submit(first);assert started.wait(5);assert upload(e,r).status_code==409
  p=ok(c.get(P+'/'+x['pair']['id']))['pair'];assert c.post(P+'/'+p['id']+'/revoke',json={'idempotency_key':uuid4().hex,'version':p['version']}).status_code==200
  release.set();assert future.result(timeout=8).status_code==403
 detail=ok(c.get(L+'/'+r['id']));assert detail['sha256'] is None and detail['input_id'] is None and ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]

def test_static_capture_has_only_capture_entry_and_exact_assets(pilot):
 from pathlib import Path
 from app import demo_mvp as m
 import hashlib
 c=pilot.client();response=c.get('/capture/');assert response.status_code==200
 assert 'leader.js' not in response.text and 'fixture' not in response.text and 'external-capture-entry.js' in response.text
 for name in ('capture.html','desktop-pairing.js','external-capture-entry.js','external-capture.css','external-capture.js','pairing-service.js','recording-management.js'):
  raw=(m.ROOT/'web/leader-mobile'/name).read_bytes();r=c.get('/leader/'+name);assert r.status_code==200 and hashlib.sha256(r.content).digest()==hashlib.sha256(raw).digest()
 assert c.get('/api/v1/capture/session').status_code==401

def test_stale_target_refresh_is_explicit_same_id_and_unselected_stays_unselected(pilot):
 from test_directory_recipient_author import directory_client,selected,sync
 c,people=directory_client(pilot);target=people[0];other=people[1];original=selected(c,target)
 c,e,x,claim=pair(pilot,original);approve(c,x,claim);r,_=draft(e,x);ok(upload(e,r));sync(pilot)
 detail=ok(c.get(L+'/'+r['id']));assert detail['recipient_selection']['state']=='stale'
 body={'idempotency_key':uuid4().hex,'version':detail['version'],'audio_sha256':detail['sha256']}
 assert c.post(L+'/'+r['id']+'/confirm-capture',json=body).status_code==409
 assert c.post(L+'/'+r['id']+'/confirm-capture',json={**body,'recipient_selection':selected(c,other)}).status_code==409
 result=ok(c.post(L+'/'+r['id']+'/confirm-capture',json={**body,'recipient_selection':selected(c,target)}))
 assert result['recording']['recipient_selection']['state']=='valid' and result['recording']['recipient_history'][-1]['before']==original
 c,e,x,claim=pair(pilot);approve(c,x,claim);r,_=draft(e,x);ok(upload(e,r));detail=ok(c.get(L+'/'+r['id']))
 body={'idempotency_key':uuid4().hex,'version':detail['version'],'audio_sha256':detail['sha256']}
 assert c.post(L+'/'+r['id']+'/confirm-capture',json={**body,'recipient_selection':selected(c,target)}).status_code==409
 assert ok(c.post(L+'/'+r['id']+'/confirm-capture',json=body))['recording']['recipient_selection'] is None
