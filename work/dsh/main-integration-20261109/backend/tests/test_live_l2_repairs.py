"""Test the L2 missing-ledger anchor and independent pricing renewal boundaries.
setup_live supplies fake keys, directory and model transport in temporary state;
a file-open hook simulates interruption between durable claim and ledger creation.
Missing ledgers must not reset stage claims, and repricing must preserve the
original authorization fingerprint, duplicate claims and financial history.
"""
import json,sqlite3
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import pytest
from test_personal_pilot import pilot
from test_live_model_author import setup_live

def test_missing_ledger_or_interrupted_stage_cannot_reinitialize(pilot,tmp_path,monkeypatch):
 """Keep durable stage anchors authoritative after ledger removal or interrupted initialization."""
 from app import live_model_budget as b
 from app.voice_model import ModelError
 lab=setup_live(pilot,tmp_path);request={'recording_id':str(uuid4()),'audio_sha256':'a'*64,'input_sha256':'b'*64};key=b.reserve(lab['budget_file'],lab['cfg'],request,b'wire');b.settle(lab['budget_file'],lab['cfg'],key,code='unknown')
 # Removing the ledger must not erase the independent durable marker that prevents a budget reset.
 marker=b.anchor_path(lab['budget_file']);before=marker.read_bytes();lab['budget_file'].unlink()
 with pytest.raises(ModelError,match='STAGE_ALREADY'):b.initialize(lab['budget_file'],lab['cfg'])
 assert marker.read_bytes()==before and not lab['budget_file'].exists()
 with pytest.raises(ModelError,match='STAGE_ALREADY'):b.initialize(lab['budget_file'].with_name('alternate.sqlite3'),lab['cfg'])
 # Simulate power loss after the durable claim and before SQLite initialization.
 interrupted_root=tmp_path/'interrupted-stage';interrupted_root.mkdir();interrupted=interrupted_root/'interrupted.sqlite3';original=b.os.open
 def fail_after_claim(path,flags,*args,**kwargs):
  """Fail only the fixture ledger open after its durable stage claim exists."""
  if str(path)==str(interrupted):raise OSError('synthetic interrupted')
  return original(path,flags,*args,**kwargs)
 monkeypatch.setattr(b.os,'open',fail_after_claim)
 with pytest.raises(OSError):b.initialize(interrupted,lab['cfg'])
 monkeypatch.setattr(b.os,'open',original)
 assert b.anchor_path(interrupted).exists()
 with pytest.raises(ModelError,match='STAGE_ALREADY'):b.initialize(interrupted,lab['cfg'])

def test_reprice_keeps_initial_authorization_anchor_claims_and_ledger(pilot,tmp_path):
 """Renew prices without resetting authorization or budget and reject stale or future-dated profiles."""
 from app import live_model_budget as b
 from app.live_model import LiveAnalyzer
 from app.voice_model import ModelError
 lab=setup_live(pilot,tmp_path,authorized_age=timedelta(hours=5));original_authorized=lab['cfg']['authorized_after'];auth_fingerprint=lab['analyzer'].sha
 request={'recording_id':str(uuid4()),'audio_sha256':'a'*64,'input_sha256':'b'*64};key=b.reserve(lab['budget_file'],lab['cfg'],request,b'wire');b.settle(lab['budget_file'],lab['cfg'],key,usage={'prompt_tokens':100,'completion_tokens':200,'total_tokens':300})
 before=b.summary(lab['budget_file'],lab['cfg']);anchor=b.anchor_path(lab['budget_file']).read_bytes()
 # Renewal after the original authorization time's five-minute window.
 # Initial authorization age is fixed in the synthetic fixture, not rewritten after enable.
 lab['profile'].write_text(json.dumps(lab['cfg']));old=LiveAnalyzer(lab['profile'],pilot.state)
 base_sha=old.sha;initial=lab['cfg']['authorized_after'];at=datetime.now(timezone.utc)
 lab['cfg'].update(pricing_verified_at=(at-timedelta(seconds=1)).isoformat(),pricing_valid_until=(at+timedelta(hours=2)).isoformat(),pricing_ref='official-confirmed-renewal')
 lab['profile'].write_text(json.dumps(lab['cfg']));new=LiveAnalyzer(lab['profile'],pilot.state)
 # Price renewal changes the raw profile hash without creating a new authorization identity.
 assert new.cfg['authorized_after']==initial and new.sha==base_sha and new.raw_sha!=old.raw_sha
 assert new.status()['live_model_requests_enabled'] and b.summary(lab['budget_file'],lab['cfg'])==before and b.anchor_path(lab['budget_file']).read_bytes()==anchor
 with pytest.raises(ModelError,match='PROFILE_CHANGED'):old.policy_check()
 with pytest.raises(ModelError,match='ALREADY_CLAIMED'):b.reserve(lab['budget_file'],lab['cfg'],request,b'wire')
 future={**lab['cfg'],'pricing_verified_at':(at+timedelta(hours=1)).isoformat(),'pricing_valid_until':(at+timedelta(hours=2)).isoformat()};lab['profile'].write_text(json.dumps(future))
 with pytest.raises(ModelError,match='TIME_IN_FUTURE'):LiveAnalyzer(lab['profile'],pilot.state)
