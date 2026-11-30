"""Retain helpers for the isolated HTTPS external-capture pairing lifecycle.
Fake SSO identities and synthetic WAV bytes avoid real microphones and providers.
The personal_policy.py external_capture_pairing feature is disabled; its original
tests were removed on 2026-11-24 and must be restored before reenabling it."""
from uuid import uuid4
from sqlalchemy import select
from test_personal_pilot import pilot
from test_leader_console import ok,wav_bytes
# These endpoint helpers are retained for a disabled feature, not active lifecycle coverage.
P='/api/v1/leader/capture-pairs';E='/api/v1/capture';L='/api/v1/leader/recordings'

def pair(pilot,selection=None):
 """Create and claim a synthetic pair, returning both clients and pairing state."""
 c=pilot.login()[0];x=ok(c.post(P,json={'idempotency_key':uuid4().hex,**({'recipient_selection':selection} if selection else {})}));e=pilot.client();claim=ok(e.post(E+'/claim',json={'pair_code':x['pair_code']}));e.headers['X-CSRF-Token']=claim['csrf_token'];return c,e,x,claim

def approve(c,x,claim):
 """Approve a claimed pair using its current version and verification code."""
 p=ok(c.get(P+'/'+x['pair']['id']))['pair'];return ok(c.post(P+'/'+p['id']+'/approve',json={'idempotency_key':uuid4().hex,'version':p['version'],'verification_code':claim['verification_code']}))
def draft(e,x):
 """Create an external recording draft and return it with the request body."""
 body={'pair_id':x['pair']['id'],'idempotency_key':uuid4().hex,'title':'合成外部录音','filename':'sample.wav','mime_type':'audio/wav'}
 return ok(e.post(E+'/recordings',json=body)),body

def upload(e,r,key=None):
    """Upload generated WAV bytes with the recording version and a supplied or fresh key."""
    return e.put(E+'/recordings/'+r['id']+'/audio',content=wav_bytes(),headers={'Content-Type':'audio/wav','X-A1-Version':str(r['version']),'X-A1-Idempotency-Key':key or uuid4().hex})

def approve_expired(c,x,claim):
 """Attempt approval only after asserting that the pair has expired."""
 p=ok(c.get(P+'/'+x['pair']['id']))['pair'];assert p['state']=='expired'
 return c.post(P+'/'+p['id']+'/approve',json={'idempotency_key':uuid4().hex,'version':p['version'],'verification_code':claim['verification_code']})
