"""Test disabled external capture intake while owner phone recording remains usable.
Personal-pilot and capture-pairing fixtures simulate previously valid old leases.
Disabling the capability must block writes without losing saved media or audit history.
"""
import json,threading
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
from sqlalchemy import select
from test_personal_pilot import pilot
from test_ip_origin_migration import origin_pilot,IP
from test_leader_console import ok,wav_bytes,recording,upload as phone_upload
from test_capture_pairing_author import pair,approve,draft,upload as external_upload
P='/api/v1/leader/capture-pairs';E='/api/v1/capture';L='/api/v1/leader/recordings'

def snapshot():
 """Return ordered records and versions to detect forbidden writes."""
 from app.models import Session,Record
 with Session() as db:return [(r.id,r.kind,r.data,r.version) for r in db.scalars(select(Record).order_by(Record.id))]
def enable_old(monkeypatch):
 """Enable old capture pairing temporarily so tests can seed valid historical leases."""
 from app.personal_policy import FEATURES
 monkeypatch.setitem(FEATURES,'external_capture_pairing',True);return FEATURES

def blocked(r):
 """Assert the disabled-capability error on a capture intake response."""
 assert r.status_code==403 and r.json()['error']['code']=='CAPTURE_PAIRING_DISABLED',r.text

def test_closed_default_blocks_all_intake_before_writes(pilot):
 """Reject disabled capture intake routes before any record writes."""
 c=pilot.login()[0];e=pilot.client();assert ok(c.get('/api/v1/auth/session'))['features']['external_capture_pairing'] is False
 assert ok(c.get('/api/v1/leader/config'))['features']['external_capture_pairing'] is False
 before=snapshot();ident=str(uuid4())
 blocked(c.post(P,json={'idempotency_key':uuid4().hex}));blocked(e.post(E+'/claim',json={'pair_code':'ABCDE-FGHIJ'}));blocked(e.get(E+'/session'));assert e.get('/capture/').status_code in (401,403,404)
 blocked(c.post(P+'/'+ident+'/approve',json={'idempotency_key':uuid4().hex,'version':1,'verification_code':'000000'}))
 blocked(e.post(E+'/recordings',json={'idempotency_key':uuid4().hex,'pair_id':ident,'title':'synthetic','filename':'s.wav','mime_type':'audio/wav'}))
 blocked(e.put(E+'/recordings/'+ident+'/audio',content=wav_bytes(),headers={'Content-Type':'audio/wav','X-A1-Version':'1','X-A1-Idempotency-Key':uuid4().hex}))
 blocked(c.post(L+'/'+ident+'/confirm-capture',json={'idempotency_key':uuid4().hex,'version':1,'audio_sha256':'a'*64}));assert snapshot()==before

def test_existing_approved_lease_cannot_create_and_owner_can_revoke(pilot,monkeypatch):
 """Block existing lease intake while allowing the owner to revoke it."""
 features=enable_old(monkeypatch);c,e,x,claim=pair(pilot);approve(c,x,claim);features['external_capture_pairing']=False
 before=snapshot();blocked(e.get(E+'/session'));blocked(e.post(E+'/recordings',json={'idempotency_key':uuid4().hex,'pair_id':x['pair']['id'],'title':'synthetic','filename':'s.wav','mime_type':'audio/wav'}));assert snapshot()==before
 p=ok(c.get(P+'/'+x['pair']['id']))['pair'];assert p['state']=='disabled' and p['stored_state']=='ready' and p['capability_enabled'] is False
 assert c.get('/api/v1/auth/session').status_code==200
 revoked=ok(c.post(P+'/'+p['id']+'/revoke',json={'idempotency_key':uuid4().hex,'version':p['version']}))['pair'];assert revoked['state']=='revoked' and revoked['stored_state']=='revoked'
 from app.models import Session,Record
 with Session() as db:assert db.scalar(select(Record.id).where(Record.kind=='capture_lease')) and db.get(Record,p['id'])

def test_old_code_and_created_draft_reject_claim_or_upload_without_data_loss(pilot,monkeypatch):
 """Reject old codes and draft uploads without losing stored records."""
 features=enable_old(monkeypatch);c=pilot.login()[0];unused=ok(c.post(P,json={'idempotency_key':uuid4().hex}));c,e,x,claim=pair(pilot);approve(c,x,claim);r,_=draft(e,x);features['external_capture_pairing']=False;before=snapshot()
 blocked(pilot.client().post(E+'/claim',json={'pair_code':unused['pair_code']}));blocked(external_upload(e,r));assert snapshot()==before
 detail=ok(c.get(L+'/'+r['id']));assert detail['sha256'] is None and detail['capture_owner_confirmation_required']

def test_saved_old_media_audit_and_management_remain_but_confirm_is_closed(pilot,monkeypatch):
 """Retain old audio, audit, and management access while blocking confirmation."""
 features=enable_old(monkeypatch);c,e,x,claim=pair(pilot);approve(c,x,claim);r,_=draft(e,x);ok(external_upload(e,r));detail=ok(c.get(L+'/'+r['id']));features['external_capture_pairing']=False;before=snapshot()
 blocked(c.post(L+'/'+r['id']+'/confirm-capture',json={'idempotency_key':uuid4().hex,'version':detail['version'],'audio_sha256':detail['sha256']}));assert snapshot()==before
 assert c.get(detail['audio_url']).content==wav_bytes()
 removed=ok(c.post(L+'/delete',json={'idempotency_key':uuid4().hex,'items':[{'recording_id':r['id'],'version':detail['version']}]}))['items'][0]
 restored=ok(c.post(L+'/'+r['id']+'/restore',json={'idempotency_key':uuid4().hex,'version':removed['version']}));assert not restored['automatic_processing_resumed'] and c.get(restored['recording']['audio_url']).content==wav_bytes()
 assert not ok(c.get('/api/v1/demo-mvp/tasks'))['items']
 from app.models import Session,Record
 with Session() as db:
  events=[json.loads(r.data).get('event') for r in db.scalars(select(Record).where(Record.kind=='audit'))];assert 'capture_audio_saved' in events and 'recording_restored' in events


def test_disable_during_upload_blocks_stream_end_commit(pilot,monkeypatch):
 """Reject upload completion if capture is disabled while the stream is in flight."""
 features=enable_old(monkeypatch);c,e,x,claim=pair(pilot);approve(c,x,claim);r,_=draft(e,x);started=threading.Event();release=threading.Event()
 def stream():
  """Pause between audio chunks so capability can be disabled before commit."""
  yield wav_bytes()[:20];started.set();assert release.wait(5);yield wav_bytes()[20:]
 # Hold the stream open across capability withdrawal to exercise the commit-time gate.
 with ThreadPoolExecutor(max_workers=1) as pool:
  future=pool.submit(e.put,E+'/recordings/'+r['id']+'/audio',content=stream(),headers={'Content-Type':'audio/wav','X-A1-Version':str(r['version']),'X-A1-Idempotency-Key':uuid4().hex});assert started.wait(5);features['external_capture_pairing']=False;release.set();blocked(future.result(timeout=8))
 detail=ok(c.get(L+'/'+r['id']));assert detail['sha256'] is None and detail['input_id'] is None
 p=ok(c.get(P+'/'+x['pair']['id']))['pair'];assert p['stored_state']=='uploading' and p['state']=='disabled'


def test_disable_at_final_owner_confirm_rolls_back_everything(pilot,monkeypatch):
 """Roll back confirmation if capture is disabled after projection, with no provider calls."""
 from app import attention_notifications
 features=enable_old(monkeypatch);c,e,x,claim=pair(pilot);approve(c,x,claim);r,_=draft(e,x);ok(external_upload(e,r));detail=ok(c.get(L+'/'+r['id']));before=snapshot();calls=[]
 async def provider(_):
  """Fail if disabled confirmation attempts to invoke a provider."""
  calls.append('provider');raise AssertionError('disabled confirmation must not queue')
 pilot.app.state.recording_transcriber=provider;pilot.app.state.recording_analyzer=provider
 original=attention_notifications.sync
 def disable_after_projection(*args,**kwargs):
  """Disable capture after non-initial projection to exercise final authorization."""
  result=original(*args,**kwargs)
  if not kwargs.get('initializing'):features['external_capture_pairing']=False
  return result
 # Withdraw authorization after projection so the final check must roll back its pending writes.
 monkeypatch.setattr(attention_notifications,'sync',disable_after_projection)
 blocked(c.post(L+'/'+r['id']+'/confirm-capture',json={'idempotency_key':uuid4().hex,'version':detail['version'],'audio_sha256':detail['sha256']}));assert snapshot()==before and calls==[]


def test_normal_owner_phone_recording_on_IP_still_works(origin_pilot):
 """Keep normal owner phone recording and playback usable on the IP origin."""
 lab=origin_pilot;c=lab.login(lab.client(base_url=IP))[0];cfg=ok(c.get('/api/v1/leader/config'));assert not cfg['features']['external_capture_pairing'] and cfg['features']['browser_recording'] and cfg['features']['audio_upload']
 result=ok(phone_upload(c,recording(c)));assert result['sha256'] and not result['capture_owner_confirmation_required'] and result['workflow']['code']=='ASR_NOT_CONFIGURED';assert c.get(result['audio_url']).content==wav_bytes()
