"""Test removed external capture routes reject writes while owner phone recording works.
Use synthetic clients and WAV bytes to verify authorization and unchanged phone intake.
"""
from uuid import uuid4
from sqlalchemy import select
from test_personal_pilot import pilot
from test_ip_origin_migration import origin_pilot,IP
from test_leader_console import ok,wav_bytes,recording,upload as phone_upload
P='/api/v1/leader/capture-pairs';E='/api/v1/capture';L='/api/v1/leader/recordings'

def snapshot():
 """Return ordered records and versions to detect forbidden writes."""
 from app.models import Session,Record
 with Session() as db:return [(r.id,r.kind,r.data,r.version) for r in db.scalars(select(Record).order_by(Record.id))]

def test_removed_capture_routes_reject_before_writes(pilot):
 """Reject removed capture routes before any record writes."""
 c=pilot.login()[0];e=pilot.client();assert ok(c.get('/api/v1/auth/session'))['features']['external_capture_pairing'] is False
 assert ok(c.get('/api/v1/leader/config'))['features']['external_capture_pairing'] is False
 before=snapshot();ident=str(uuid4())
 r=c.post(P,json={'idempotency_key':uuid4().hex});assert r.status_code==403 and r.json()['error']['code']=='FEATURE_DISABLED',r.text
 assert e.post(E+'/claim',json={'pair_code':'ABCDE-FGHIJ'}).status_code==401
 assert e.get(E+'/session').status_code==401
 assert e.get('/capture/').status_code in (401,403,404)
 r=c.post(P+'/'+ident+'/approve',json={'idempotency_key':uuid4().hex,'version':1,'verification_code':'000000'});assert r.status_code==403 and r.json()['error']['code']=='FEATURE_DISABLED',r.text
 assert e.post(E+'/recordings',json={'idempotency_key':uuid4().hex,'pair_id':ident,'title':'synthetic','filename':'s.wav','mime_type':'audio/wav'}).status_code==401
 assert e.put(E+'/recordings/'+ident+'/audio',content=wav_bytes(),headers={'Content-Type':'audio/wav','X-A1-Version':'1','X-A1-Idempotency-Key':uuid4().hex}).status_code==401
 r=c.post(L+'/'+ident+'/confirm-capture',json={'idempotency_key':uuid4().hex,'version':1,'audio_sha256':'a'*64});assert r.status_code==403 and r.json()['error']['code']=='FEATURE_DISABLED',r.text
 assert snapshot()==before

def test_normal_owner_phone_recording_on_IP_still_works(origin_pilot):
 """Keep normal owner phone recording and playback usable on the IP origin."""
 lab=origin_pilot;c=lab.login(lab.client(base_url=IP))[0];cfg=ok(c.get('/api/v1/leader/config'));assert not cfg['features']['external_capture_pairing'] and cfg['features']['browser_recording'] and cfg['features']['audio_upload']
 result=ok(phone_upload(c,recording(c)));assert result['sha256'] and not result['capture_owner_confirmation_required'] and result['workflow']['code']=='ASR_NOT_CONFIGURED';assert c.get(result['audio_url']).content==wav_bytes()
