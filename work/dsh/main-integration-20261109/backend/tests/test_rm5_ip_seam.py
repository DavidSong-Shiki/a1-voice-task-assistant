"""Only the designated-IP x RM5 capture/management seam, no real providers."""
from uuid import uuid4
from test_personal_pilot import pilot
from test_ip_origin_migration import origin_pilot,IP
from test_leader_console import ok,wav_bytes
P='/api/v1/leader/capture-pairs';E='/api/v1/capture';L='/api/v1/leader/recordings'

def paired(lab):
 c=lab.login(lab.client(base_url=IP))[0];e=lab.client(base_url=IP)
 session=ok(c.get('/api/v1/auth/session'));cfg=ok(c.get('/api/v1/leader/config'))
 assert session['features']['external_capture_pairing'] and cfg['features']['external_capture_pairing']
 assert session['features']['recording_management'] and cfg['features']['recording_management']
 assert session['features']['external_notifications'] is False and cfg['workflow']['live_model_requests_enabled'] is False
 assert lab.app.state.recording_transcriber is None and lab.app.state.recording_analyzer is None
 pair=ok(c.post(P,json={'idempotency_key':uuid4().hex}));assert pair['external_url']==IP+'/capture/'
 claim=ok(e.post(E+'/claim',json={'pair_code':pair['pair_code']}));e.headers['X-CSRF-Token']=claim['csrf_token']
 current=ok(c.get(P+'/'+pair['pair']['id']))['pair'];assert claim['verification_code']==current['verification_code']
 ok(c.post(P+'/'+current['id']+'/approve',json={'idempotency_key':uuid4().hex,'version':current['version'],'verification_code':claim['verification_code']}))
 return c,e,pair

def test_designated_ip_capture_confirm_delete_restore_keeps_owner_gate(origin_pilot):
 c,e,pair=paired(origin_pilot);r=ok(e.post(E+'/recordings',json={'idempotency_key':uuid4().hex,'pair_id':pair['pair']['id'],'title':'synthetic RM5 IP','filename':'synthetic.wav','mime_type':'audio/wav','duration_ms':20}))
 result=ok(e.put(E+'/recordings/'+r['id']+'/audio',content=wav_bytes(),headers={'Content-Type':'audio/wav','X-A1-Version':str(r['version']),'X-A1-Idempotency-Key':uuid4().hex}));assert result['audio_saved'] and result['requires_owner_confirmation']
 assert e.get('/api/v1/auth/session').status_code==401 and e.get('/api/v1/leader/tasks').status_code==401
 detail=ok(c.get(L+'/'+r['id']));assert detail['workflow']['code']=='CAPTURE_OWNER_CONFIRMATION_REQUIRED'
 body={'idempotency_key':uuid4().hex,'version':detail['version'],'audio_sha256':detail['sha256']};confirmed=ok(c.post(L+'/'+r['id']+'/confirm-capture',json=body));assert not confirmed['automatic_processing_queued'] and confirmed['recording']['workflow']['code']=='ASR_NOT_CONFIGURED';assert ok(c.post(L+'/'+r['id']+'/confirm-capture',json=body))==confirmed
 detail=ok(c.get(L+'/'+r['id']));deleted=ok(c.post(L+'/delete',json={'idempotency_key':uuid4().hex,'items':[{'recording_id':r['id'],'version':detail['version']}]}))['items'][0];assert deleted['deleted'] and not ok(c.get(L))['items']
 restored=ok(c.post(L+'/'+r['id']+'/restore',json={'idempotency_key':uuid4().hex,'version':deleted['version']}));assert restored['recording']['id']==r['id'] and not restored['automatic_processing_resumed']
 assert c.get(restored['recording']['audio_url']).content==wav_bytes()
 assert not ok(c.get('/api/v1/demo-mvp/tasks'))['items'] and not ok(c.get('/api/v1/demo-mvp/notifications'))['items']

def test_ip_capture_keeps_host_origin_csrf_and_parent_logout_fence(origin_pilot):
 c,e,pair=paired(origin_pilot)
 assert e.get(E+'/session',headers={'Host':'47.242.109.219:443'}).status_code==200
 assert e.get(E+'/session',headers={'Host':'47.242.109.220'}).status_code==403
 body={'idempotency_key':uuid4().hex,'pair_id':pair['pair']['id'],'title':'synthetic','filename':'x.wav','mime_type':'audio/wav'}
 assert e.post(E+'/recordings',json=body,headers={'Origin':'https://47.242.109.220'}).status_code==403
 assert e.post(E+'/recordings',json=body,headers={'X-CSRF-Token':'wrong'}).status_code==403
 ok(c.post('/api/v1/auth/logout',json={}));assert e.get(E+'/session').status_code==401
