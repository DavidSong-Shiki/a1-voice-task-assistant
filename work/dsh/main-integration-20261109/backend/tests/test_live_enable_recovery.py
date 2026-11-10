"""Incremental synthetic-only checkpoint/restart proof. No real providers."""
import asyncio,json
from datetime import datetime,timedelta,timezone
import pytest
from test_personal_pilot import pilot
from test_live_model_author import setup_live,speak,L
from test_leader_console import recording,upload,ok

def restart(pilot,lab):
 from app.live_model import LiveAnalyzer
 a=LiveAnalyzer(lab['profile'],pilot.state,transport=lab['analyzer'].transport)
 pilot.app.state.recording_analyzer=a
 return a

def save_flow(identifier,**fields):
 from app.models import Session,Record
 from app import demo_mvp as m
 from app.service import unpack
 with Session() as db:
  row=db.get(Record,identifier);v=unpack(row);v['workflow'].update(fields);m._cas(db,row,row.version,v);db.commit()

def test_enable_missing_invalid_and_immutable_without_budget_reset(pilot,tmp_path):
 from app import live_enable_checkpoint as e,live_model_budget as b
 from app.voice_model import ModelError
 lab=setup_live(pilot,tmp_path);a=lab['analyzer'];file=e.path(lab['cfg']);raw=file.read_bytes()
 ledger=lab['budget_file'].read_bytes();anchor=b.anchor_path(lab['budget_file']).read_bytes()
 before=b.summary(lab['budget_file'],lab['cfg']);floor=a.activation_after()
 assert restart(pilot,lab).activation_after()==floor
 with pytest.raises(ModelError,match='ALREADY_EXISTS'):e.create(lab['cfg'],enabled_after=floor.isoformat(),enable_ref='synthetic:second')
 file.unlink();assert not a.status()['live_model_requests_enabled']
 assert ok(lab['c'].get(L+'/config'))['workflow']['automatic_dispatch_blocked_code']=='LIVE_ENABLE_CHECKPOINT_REQUIRED'
 file.write_text('{}');file.chmod(0o600);assert a.status()['code']=='LIVE_ENABLE_CHECKPOINT_INVALID'
 file.write_bytes(raw)
 lab['cfg'].update(pricing_verified_at=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat(),pricing_valid_until=(datetime.now(timezone.utc)+timedelta(hours=2)).isoformat(),pricing_ref='synthetic:renewal')
 lab['profile'].write_text(json.dumps(lab['cfg']));renewed=restart(pilot,lab)
 assert renewed.sha==a.sha and renewed.activation_after()==floor and renewed.status()['live_model_requests_enabled']
 assert file.read_bytes()==raw and b.anchor_path(lab['budget_file']).read_bytes()==anchor
 assert b.summary(lab['budget_file'],lab['cfg'])==before and lab['budget_file'].read_bytes()==ledger
 assert not lab['calls'] and not lab['asr_calls']

def test_config_uses_directory_freshness_and_price_failure(pilot,tmp_path):
 from app.enterprise_directory import authorize_all
 lab=setup_live(pilot,tmp_path);c=lab['c']
 cfg=ok(c.get(L+'/config'));assert cfg['directory']['state']=='fresh' and cfg['directory']['simulation'] is False
 assert cfg['workflow']['automatic_recording_dispatch_enabled']
 at=datetime.now(timezone.utc);lab['cfg'].update(pricing_verified_at=(at-timedelta(hours=2)).isoformat(),pricing_valid_until=(at-timedelta(hours=1)).isoformat());lab['profile'].write_text(json.dumps(lab['cfg']));restart(pilot,lab)
 flow=ok(c.get(L+'/config'))['workflow'];assert not flow['automatic_recording_dispatch_enabled'] and flow['automatic_dispatch_blocked_code']=='MODEL_PRICING_CONFIRMATION_EXPIRED'
 authorize_all(authorization_ref='synthetic:disable-directory',synthetic=False,enabled=False)
 cfg=ok(c.get(L+'/config'));assert not cfg['workflow']['automatic_recording_dispatch_enabled'] and cfg['directory']['state']!='fresh'
 assert not lab['calls'] and not lab['asr_calls']

def test_old_draft_before_enable_rejected_new_record_restart_succeeds(pilot,tmp_path):
 from app.models import Session,Record
 lab=setup_live(pilot,tmp_path);old=recording(lab['c']);floor=lab['analyzer'].activation_after()
 with Session() as db:
  row=db.get(Record,old['id']);row.created_at=(floor-timedelta(seconds=1)).isoformat();db.commit()
 assert ok(upload(lab['c'],old))['workflow']['code']=='LIVE_NEW_RECORDING_REQUIRED'
 assert not lab['calls'] and not lab['asr_calls']
 restart(pilot,lab)
 r=speak(lab,'请李晓峰完成合成检查，不设截止时间。')
 assert r['workflow']['state']=='succeeded' and len(lab['calls'])==len(lab['asr_calls'])==1

def test_accepted_queue_survives_restart_and_task_created_once(pilot,tmp_path,monkeypatch):
 from app import recording_workflow as w
 lab=setup_live(pilot,tmp_path)
 original=w.run_queued
 async def pending(*args):pass
 monkeypatch.setattr(w,'run_queued',pending)
 r=recording(lab['c']);ok(upload(lab['c'],r));lab['texts'].append('请李晓峰完成合成检查，不设截止时间。')
 assert not lab['calls'] and not lab['asr_calls']
 restart(pilot,lab);monkeypatch.setattr(w,'run_queued',original)
 asyncio.run(w.recover(pilot.app));asyncio.run(w.recover(pilot.app))
 assert ok(lab['c'].get(L+'/recordings/'+r['id']))['workflow']['state']=='succeeded'
 assert len(lab['calls'])==len(lab['asr_calls'])==1
 assert len(ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items'])==1

@pytest.mark.parametrize('saved_field',['asr_result','model_result'])
def test_durable_result_resumes_next_stage_without_repeating_supplier(pilot,tmp_path,monkeypatch,saved_field):
 from app import recording_workflow as w
 lab=setup_live(pilot,tmp_path);original_run=w.run_queued
 async def pending(*args):pass
 monkeypatch.setattr(w,'run_queued',pending)
 r=recording(lab['c']);ok(upload(lab['c'],r));lab['texts'].append('请李晓峰完成合成检查，不设截止时间。')
 class SyntheticPowerLoss(BaseException):pass
 original_checkpoint=w.checkpoint
 def interrupted(*args,**fields):
  version=original_checkpoint(*args,**fields)
  if saved_field in fields:raise SyntheticPowerLoss()
  return version
 monkeypatch.setattr(w,'run_queued',original_run);monkeypatch.setattr(w,'checkpoint',interrupted)
 from app.personal_auth import user
 with pytest.raises(SyntheticPowerLoss):asyncio.run(w.run_queued(r['id'],user(pilot.cfg),pilot.app.state.recording_transcriber,lab['analyzer']))
 assert len(lab['asr_calls'])==1 and len(lab['calls'])==(1 if saved_field=='model_result' else 0)
 monkeypatch.setattr(w,'checkpoint',original_checkpoint);restart(pilot,lab)
 asyncio.run(w.recover(pilot.app));asyncio.run(w.recover(pilot.app))
 assert len(lab['asr_calls'])==len(lab['calls'])==1
 assert ok(lab['c'].get(L+'/recordings/'+r['id']))['workflow']['state']=='succeeded'
 assert len(ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items'])==1

@pytest.mark.parametrize('phase',['asr','model'])
def test_interrupted_claim_never_replayed_even_when_price_expired(pilot,tmp_path,monkeypatch,phase):
 from app import recording_workflow as w,live_model_budget as b
 lab=setup_live(pilot,tmp_path)
 async def pending(*args):pass
 original=w.run_queued;monkeypatch.setattr(w,'run_queued',pending)
 r=recording(lab['c']);ok(upload(lab['c'],r))
 fields={'phase':'transcribing','asr_claim':{'attempts':1}}
 if phase=='model':
  fields.update(phase='extracting',asr_result={'text':'合成','completeness':'full','evidence_kind':'local_asr','audio_sha256':'a'*64},model_claim={'attempts':1})
  b.reserve(lab['budget_file'],lab['cfg'],{'recording_id':r['id'],'audio_sha256':'a'*64,'input_sha256':'b'*64},b'wire')
 save_flow(r['id'],**fields);before=b.summary(lab['budget_file'],lab['cfg'])
 at=datetime.now(timezone.utc);lab['cfg'].update(pricing_verified_at=(at-timedelta(hours=2)).isoformat(),pricing_valid_until=(at-timedelta(hours=1)).isoformat());lab['profile'].write_text(json.dumps(lab['cfg']))
 restart(pilot,lab);monkeypatch.setattr(w,'run_queued',original)
 asyncio.run(w.recover(pilot.app));asyncio.run(w.recover(pilot.app))
 state=ok(lab['c'].get(L+'/recordings/'+r['id']))['workflow']
 assert state['state']=='unknown' and state['retry_allowed'] is False
 assert not lab['calls'] and not lab['asr_calls'] and b.summary(lab['budget_file'],lab['cfg'])==before
