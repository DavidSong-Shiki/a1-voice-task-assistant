"""Check unlimited live-model ledger behavior with synthetic SQLite attempts.
A temporary initialized ledger exercises reservations, settlement and integrity.
Legacy count/cost caps no longer block unrelated requests, but claimed requests
must never be retried and scope metadata must still match."""
import json
import sqlite3
import pytest
from app import live_model_budget as b
from app.voice_model import ModelError

@pytest.fixture
def ledger(tmp_path):
 """Initialize a temporary ledger bound to a synthetic stage, account and owner scope."""
 cfg={'stage_id':'test','account_ref':'test','owner_scope_sha256':'a'*64,'pricing_ref':'test'}
 file=tmp_path/'ledger.sqlite3';b.initialize(file,cfg)
 return file,cfg

def test_unlimited_beyond_legacy_count_and_cap(ledger):
 """Allow attempts beyond legacy count and cost caps while retaining settlement totals."""
 file,cfg=ledger
 for i in range(b.MAX_REQUESTS+2):
  req={'recording_id':str(i),'audio_sha256':'a'*64,'input_sha256':'b'*64}
  key=b.reserve(file,cfg,req,b'wire')
  assert b.settle(file,cfg,key,usage={'prompt_tokens':b.INPUT_BOUND,'completion_tokens':b.OUTPUT_CAP,'total_tokens':b.INPUT_BOUND+b.OUTPUT_CAP})
 s=b.summary(file,cfg)
 assert s['attempt_count']==b.MAX_REQUESTS+2
 # The total uses the ledger's integer micro-CNY reservation unit, not floating-point currency.
 assert s['held_or_settled_micro_cny']==(b.MAX_REQUESTS+2)*b.RESERVE>b.CAP
 assert s['next_request_allowed'] and s['unlimited']
 assert s['remaining_micro_cny'] is None and s['request_limit'] is None
 assert s['cap_micro_cny']==s['legacy_cap_micro_cny']==b.CAP
 assert s['legacy_request_limit']==b.MAX_REQUESTS

def test_distinct_inflight_claims_allowed(ledger):
 """Allow distinct inflight requests but reject duplicate claims for the same request."""
 file,cfg=ledger;req={'recording_id':'one','audio_sha256':'a'*64,'input_sha256':'b'*64}
 b.reserve(file,cfg,req,b'wire');b.reserve(file,cfg,{**req,'recording_id':'two'},b'wire')
 with pytest.raises(ModelError,match='MODEL_ATTEMPT_ALREADY_CLAIMED_NO_RETRY'):b.reserve(file,cfg,req,b'wire')
 s=b.summary(file,cfg)
 assert s['attempt_count']==s['unknown_attempts']==2 and s['next_request_allowed']

def test_unknown_does_not_freeze_others(ledger):
 """Retain unknown reservations without freezing unrelated requests or permitting retries."""
 file,cfg=ledger;req={'recording_id':'one','audio_sha256':'a'*64,'input_sha256':'b'*64}
 key=b.reserve(file,cfg,req,b'wire')
 assert not b.settle(file,cfg,key,usage=None,code='SYNTHETIC_UNKNOWN')
 with sqlite3.connect(file) as db:
  assert db.execute('SELECT state,held_micro_cny,code FROM attempts WHERE key=?',(key,)).fetchone()==('unknown',b.RESERVE,'SYNTHETIC_UNKNOWN')
  assert json.loads(db.execute('SELECT data FROM metadata').fetchone()[0])['stop_code'] is None
 # An unknown outcome blocks retry of its own claim, not a distinct recording.
 b.reserve(file,cfg,{**req,'recording_id':'two'},b'wire')
 with pytest.raises(ModelError,match='MODEL_ATTEMPT_ALREADY_CLAIMED_NO_RETRY'):b.reserve(file,cfg,req,b'wire')

def test_legacy_unknown_stop_code_ignored(ledger):
 """Ignore only the obsolete unknown-budget stop code and enforce other stop codes."""
 file,cfg=ledger;req={'recording_id':'one','audio_sha256':'a'*64,'input_sha256':'b'*64}
 for code in ('MODEL_BUDGET_UNKNOWN_REQUIRES_REVIEW','SYNTHETIC_STOP'):
  with sqlite3.connect(file) as db:
   v=json.loads(db.execute('SELECT data FROM metadata').fetchone()[0]);v['stop_code']=code;db.execute('UPDATE metadata SET data=?',(json.dumps(v),))
  assert b.summary(file,cfg)['next_request_allowed']==(code=='MODEL_BUDGET_UNKNOWN_REQUIRES_REVIEW')
  if code=='MODEL_BUDGET_UNKNOWN_REQUIRES_REVIEW':b.reserve(file,cfg,req,b'wire')
  else:
   with pytest.raises(ModelError,match='SYNTHETIC_STOP'):b.reserve(file,cfg,{**req,'recording_id':'two'},b'wire')

def test_missing_or_tampered_ledger_still_fails(ledger,tmp_path):
 """Reject missing ledgers and tampered metadata despite unlimited aggregate spending."""
 file,cfg=ledger;req={'recording_id':'one','audio_sha256':'a'*64,'input_sha256':'b'*64}
 with pytest.raises(ModelError,match='MODEL_BUDGET_NOT_INITIALIZED'):b.reserve(tmp_path/'missing.sqlite3',cfg,req,b'wire')
 with sqlite3.connect(file) as db:
  v=json.loads(db.execute('SELECT data FROM metadata').fetchone()[0]);v['cap_micro_cny']+=1;db.execute('UPDATE metadata SET data=?',(json.dumps(v),))
 with pytest.raises(ModelError,match='MODEL_BUDGET_SCOPE_MISMATCH'):b.reserve(file,cfg,req,b'wire')
