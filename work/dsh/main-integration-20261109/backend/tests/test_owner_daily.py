"""Daily-control incrementals; synthetic ledger/events and MockTransport only.
Test owner_push_daily quotas, activation cutoffs, and worker recovery.
Synthetic ledgers and events, controllable clocks, and MockTransport isolate delivery; unknown outcomes and consumed quotas must survive restarts and policy changes.
"""
import asyncio,json,threading
from datetime import datetime,timezone,timedelta
from uuid import uuid4
import pytest,httpx
from sqlalchemy import select,text
from test_personal_pilot import pilot
from test_employee_owner import employee
from test_owner_dual_push import grant,adapter

@pytest.fixture
def timebox(monkeypatch):
 """Install a fixed, advanceable clock for push accounting and shared grant fixtures."""
 from app import owner_push as push
 class Clock:
  """Provide deterministic UTC instants with explicit advancement for quota tests."""
  value=datetime(2026,11,3,15,50,tzinfo=timezone.utc)
  @classmethod
  def now(cls,tz=None):
   """Return the controlled instant in the requested zone or as a naive datetime."""
   return cls.value.astimezone(tz) if tz else cls.value.replace(tzinfo=None)
  fromisoformat=staticmethod(datetime.fromisoformat)
  @classmethod
  def step(cls,seconds=31):
   """Advance the controlled clock by the requested number of seconds."""
   cls.value+=timedelta(seconds=seconds)
 monkeypatch.setattr(push,'datetime',Clock)
 import test_owner_dual_push
 monkeypatch.setattr(test_owner_dual_push,'datetime',Clock)
 return Clock

def standing(employee,*,enable=True):
 """Write and approve an isolated daily policy, optionally enabling delivery immediately."""
 from app import personal_auth,owner_push_daily as daily
 from app.personal_policy import scope_hash
 _,ctl=personal_auth.policy();now=daily.at()
 p={'version':3,'mode':'owner_daily','enabled':True,'worker_enabled':True,'authorization_id':str(uuid4()),'owner_scope_sha256':scope_hash(employee['pilot'].cfg),'authorization_generation':ctl['generation'],'authorization_configuration_sha256':ctl['configuration_sha256'],'agent_id':123,'agent_binding_ref':'synthetic:same-app','authorization_ref':'synthetic:owner-daily','authorized_after':(now-timedelta(seconds=1)).isoformat(),'expires_at':None,'allowed_events':['assignment','instruction','returned','accepted','submitted','progress'],'daily_total_limit':10,'daily_role_limits':{'employee':5,'leader':5},'min_interval_seconds':30,'max_event_age_seconds':120}
 path=employee['pilot'].state/'config/owner-push-policy.json';save(path,p);daily.approve()
 if enable:daily.enable()
 return path,p

def save(path,p):
 """Write a synthetic policy file with owner-only permissions."""
 path.write_text(json.dumps(p));path.chmod(0o600)
def charge(role):
 """Consume one role's quota in an immediate SQLite transaction and commit it."""
 from app import owner_push as push
 from app.models import Session
 with Session() as db:
  # Reserve the SQLite writer before consuming allowance so competing sends cannot overspend.
  db.execute(text('BEGIN IMMEDIATE'));push.consume_quota(db,push.policy()[2],role);db.commit()

def emit(employee,kind='assignment'):
 # Controlled fixture for notification accounting only, not a task-flow test.
 """Seed a synthetic task event and align its outbox timestamps with the controlled clock."""
 from app import demo_mvp as m,task_events,owner_push_daily as daily
 from app.models import Session,Record
 from app.service import unpack
 task=employee['seed']();role='leader' if kind in ('submitted','progress') else 'employee'
 with Session() as db:
  row=db.get(Record,task['id']);task_events.queue(db,row,kind,{'id':'pilot-owner' if role=='employee' else employee['own'],'role':'leader' if role=='employee' else 'employee','name':'合成测试'})
  task_events.flush(db);db.commit()
 with Session() as db:
  row=next(r for r in db.scalars(select(Record).where(Record.kind=='mvp_notice')) if (v:=unpack(r)).get('owner_push_outbox') and v.get('task_id')==task['id'])
  v=unpack(row);v['created_at']=daily.at().isoformat();m._cas(db,row,row.version,v);row.created_at=daily.at().isoformat()
  event=db.get(Record,v['event_id']);ev=unpack(event);ev['occurred_at']=daily.at().isoformat();m._cas(db,event,event.version,ev);db.commit();return row.id,row.version

def data():
 """Read the daily summary for the current synthetic push policy."""
 from app import owner_push as push,owner_push_daily as daily
 from app.models import Session
 with Session() as db:return daily.summary(db,push.policy()[2])

def test_daily_10_total_5_each_persistent_and_exact_policy(employee,timebox):
 """Enforce total and role limits without resetting spent counts on repeated approval or enable."""
 from app import owner_push as push,owner_push_daily as daily
 path,p=standing(employee)
 for _ in range(5):charge('employee');timebox.step()
 with pytest.raises(push.Rejected,match='DAILY_LIMIT'):charge('employee')
 for _ in range(5):charge('leader');timebox.step()
 assert data()['used_total']==10 and data()['used_by_role']=={'employee':5,'leader':5}
 with pytest.raises(push.Rejected,match='DAILY_LIMIT'):charge('leader')
 old=daily.enable();assert old['state']=='already_enabled' and data()['used_total']==10
 daily.approve();assert data()['used_total']==10
 p['daily_total_limit']=11;save(path,p);assert push.policy()[2]['enabled'] is False


def test_shanghai_rollover_and_new_authorization_keep_existing_day(employee,timebox):
 """Roll quotas at Shanghai midnight while preserving today's spend across new authorization."""
 from app import owner_push_daily as daily
 path,p=standing(employee);timebox.value=datetime(2026,11,3,15,59,tzinfo=timezone.utc)
 charge('employee');first=data();assert first['day']=='2026-11-03' and first['used_total']==1
 # Shanghai midnight occurs at 16:00 UTC; counters belong to the local calendar day.
 timebox.step(120);assert data()['day']=='2026-11-04' and data()['used_total']==0 and data()['ledger_initialized'] is False
 charge('leader');assert data()['used_total']==1
 p['authorization_id']=str(uuid4());save(path,p);daily.approve();assert data()['used_total']==1 and data()['enabled'] is False
 daily.enable();assert data()['used_by_role']=={'employee':0,'leader':1}
 from app.models import Session,Record
 from app.service import unpack
 with Session() as db:assert len([r for r in db.scalars(select(Record).where(Record.kind=='mvp_notice')) if unpack(r).get('record_type')=='owner_daily_quota'])==2


def test_missing_quota_control_and_clock_regression_fail_closed(employee,timebox):
 """Reject backward time and missing ledger or control records instead of recreating allowance."""
 from app import owner_push as push,owner_push_daily as daily
 from app.models import Session,Record
 standing(employee);charge('employee');timebox.step(-1)
 with pytest.raises(push.Rejected,match='CLOCK_REGRESSION'):charge('leader')
 timebox.step(32)
 with Session() as db:
  row=db.scalar(select(Record).where(Record.dedup==daily.key()+':day:'+data()['day']));db.delete(row);db.commit()
 with pytest.raises(push.Rejected,match='DAILY_QUOTA_MISSING'):charge('leader')
 assert data()['blocked_code']=='DAILY_QUOTA_MISSING' and 'used_total' not in data()
 with Session() as db:
  row,_=daily.control(db,required=True);db.delete(row);db.commit()
 with pytest.raises(push.Rejected,match='OWNER_CONTROL_MISSING'):daily.approve()


def test_restart_preserves_enable_cutoff_and_pending_new_event(employee,timebox):
 """Retain activation metadata across worker restarts and send a pending event only once."""
 from app import owner_push_worker as worker
 path,p=standing(employee);before=data();event=emit(employee);timebox.step(1);sender,calls=adapter(employee)
 asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))
 after=data();assert after['activation_id']==before['activation_id'] and after['activated_at']==before['activated_at'] and after['used_total']==1
 from app.models import Session,Record
 from app.service import unpack
 with Session() as db:
  attempt=unpack(db.get(Record,event[0]))['attempt_history'][-1]
  assert attempt['daily_day']==before['day'] and attempt['reserved_at']
 asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))
 assert sum(r.url.path.endswith('/asyncsend_v2') for r in calls)==1


def test_disable_enable_new_cutoff_no_replay_and_worker_stays_waiting(employee,timebox):
 """Create a fresh activation cutoff and exclude pre-cutoff events after re-enabling."""
 from app import owner_push_worker as worker,owner_push_daily as daily
 path,p=standing(employee);old=data();old_id,_=emit(employee);daily.disable();timebox.step(1);emit(employee)
 sender,calls=adapter(employee)
 result=asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=2,interval=0));assert result['state']=='disabled' and not calls
 assert employee['c'].get('/api/v1/employee/session').json()['external_notifications_enabled'] is False
 assert employee['c'].get('/api/v1/employee/push/status').json()['owner_employee_push_enabled'] is False
 timebox.step(1);daily.enable();new=data();assert new['activation_id']!=old['activation_id']
 assert employee['c'].get('/api/v1/employee/session').json()['external_notifications_enabled'] is True
 from app import owner_push as push,personal_auth
 from app.models import Session,Record
 from app.service import unpack
 with Session() as db:
  row=db.get(Record,old_id);event=db.get(Record,unpack(row)['event_id'])
  same=push.enqueue(db,event,['employee'],employee['own'],personal_auth.policy()[1]);db.commit()
  assert same.id==old_id and unpack(same)['daily_activation_id']==old['activation_id']
 asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1));assert not calls
 emit(employee);asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))
 assert sum(r.url.path.endswith('/asyncsend_v2') for r in calls)==1 and data()['used_total']==1


def test_unknown_global_survives_day_restart_new_daily_and_short_authorization(employee,timebox):
 """Keep unknown delivery globally halted across days, restarts, and authorization replacement."""
 from app import owner_push as push,owner_push_worker as worker,owner_push_daily as daily
 path,p=standing(employee);emit(employee);sender,calls=adapter(employee,timeout=True)
 assert asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))['state']=='halted'
 assert data()['global_halted'] is True and data()['used_total']==1
 # A new day or new authorization cannot make an uncertain external send safe to repeat.
 timebox.step(86400);emit(employee,'submitted')
 assert asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=2,interval=0))['state']=='halted'
 p['authorization_id']=str(uuid4());save(path,p)
 with pytest.raises(push.Rejected,match='OWNER_GLOBAL_HALTED_UNKNOWN'):daily.approve()
 with pytest.raises(push.Rejected,match='OWNER_GLOBAL_HALTED_UNKNOWN'):daily.enable()
 with pytest.raises(push.Rejected,match='OWNER_GLOBAL_HALTED_UNKNOWN'):grant(employee)
 assert sum(r.url.path.endswith('/asyncsend_v2') for r in calls)==1
 from app.models import Session,Record
 from app.service import unpack
 with Session() as db:
  quotas=[unpack(r) for r in db.scalars(select(Record).where(Record.kind=='mvp_notice')) if unpack(r).get('record_type')=='owner_daily_quota']
  assert len(quotas)==1 and quotas[0]['used_total']==1


def test_sending_restart_global_halt_and_quota_preserved(employee,timebox):
 """Treat interrupted sending as unknown on restart without releasing the charged quota."""
 from app import owner_push as push,owner_push_worker as worker,owner_push_daily as daily
 standing(employee);identifier,version=emit(employee);calls=[]
 # Simulate abrupt process termination outside ordinary exception handling.
 class ProcessExit(BaseException):pass
 def transport(req):
  """Return a mock token then interrupt the message request to leave an uncertain send."""
  calls.append(req)
  if req.url.path.endswith('/accessToken'):return httpx.Response(200,json={'accessToken':'SYNTHETIC-TOKEN'})
  raise ProcessExit()
 sender=push.DingTalkNotice(transport=httpx.MockTransport(transport))
 with pytest.raises(ProcessExit):asyncio.run(push.dispatch_one(identifier,version,sender=sender))
 assert data()['used_total']==1
 assert asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))['state']=='halted'
 assert data()['global_halted'] is True and data()['used_total']==1
 assert sum(r.url.path.endswith('/asyncsend_v2') for r in calls)==1


def test_short_window_positive_quota_compatibility(employee,timebox):
 """Preserve short-window grant limits without creating daily quota records."""
 from app import owner_push as push
 path,p=grant(employee);charge('employee');timebox.step();charge('leader')
 with pytest.raises(push.Rejected,match='GRANT_LIMIT_REACHED'):charge('employee')
 assert push.policy()[2]['version']==2 and push.policy()[2].get('mode')!='owner_daily'
 from app.models import Session,Record
 from app.service import unpack
 with Session() as db:assert not any(unpack(r).get('record_type')=='owner_daily_quota' for r in db.scalars(select(Record).where(Record.kind=='mvp_notice')))

def test_daily_backup_preserves_counters_activation_and_no_policy(employee,timebox,tmp_path):
 """Restore synthetic quota and activation records while excluding the delivery policy file."""
 import sqlite3
 from app.personal_backup import backup_personal,validate_backup_personal,restore_personal
 standing(employee);charge('employee');before=data();p=employee['pilot'];backup=tmp_path/'backup';restored=tmp_path/'restored'
 backup_personal(p.state,backup,private_config=p.private_config);validate_backup_personal(backup,private_config=p.private_config);restore_personal(backup,restored,private_config=p.private_config)
 with sqlite3.connect(restored/'data/trial.sqlite3') as db:
  records=[json.loads(r[0]) for r in db.execute("SELECT data FROM records WHERE kind='mvp_notice'")]
  control=next(v for v in records if v.get('record_type')=='owner_daily_control')
  assert control['activation_id']==before['activation_id'] and control['last_day']==before['day']
  assert next(v for v in records if v.get('record_type')=='owner_daily_quota')['used_total']==1
 assert not (restored/'config/owner-push-policy.json').exists()

def test_daily_single_sender_and_operator_disable_not_blocked_by_sender_lock(employee,timebox):
 """Refuse a second sender while allowing the operator to disable delivery under its lock."""
 from app import owner_push as push,owner_push_daily as daily,owner_push_worker as worker
 from app.owner_push_lock import sender_lock
 standing(employee);sender,calls=adapter(employee)
 with sender_lock():
  with pytest.raises(push.Rejected,match='SENDER_ALREADY_RUNNING'):asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))
  assert daily.disable()['state']=='disabled'
 assert data()['enabled'] is False and not calls

def test_daily_disable_during_token_blocks_post_without_refund(employee,timebox):
 """Stop before message POST when disabled during token acquisition without refunding quota."""
 from app import owner_push as push,owner_push_daily as daily
 standing(employee);identifier,version=emit(employee)
 sender,calls=adapter(employee,on_token=daily.disable)
 assert asyncio.run(push.dispatch_one(identifier,version,sender=sender))['state']=='failed'
 assert len(calls)==1 and calls[0].url.path.endswith('/accessToken')
 assert data()['used_total']==1 and data()['enabled'] is False

def test_midnight_transaction_charges_frozen_reservation_day(employee,timebox,monkeypatch):
 """Charge the reservation's original Shanghai day even if the clock crosses midnight mid-transaction."""
 from app import owner_push as push,owner_push_daily as daily
 from app.models import Session,Record
 from app.service import unpack
 standing(employee);timebox.value=datetime(2026,11,3,15,59,59,tzinfo=timezone.utc)
 # Freeze the reservation instant even if quota lookup straddles the local day boundary.
 original=daily.quota
 def cross_midnight(*args,**kwargs):
  """Advance time after quota lookup to expose reservation-day rollover races."""
  result=original(*args,**kwargs);timebox.step(2);return result
 monkeypatch.setattr(daily,'quota',cross_midnight)
 with Session() as db:
  db.execute(text('BEGIN IMMEDIATE'));meta=push.consume_quota(db,push.policy()[2],'employee');db.commit()
  # Both the ledger key and receipt metadata must retain the pre-midnight reservation day.
  assert meta['daily_day']=='2026-11-03' and meta['reserved_at'].startswith('2026-11-03T15:59:59')
  q=unpack(db.scalar(select(Record).where(Record.dedup==daily.key()+':day:2026-11-03')))
  assert q['used_total']==1
 assert data()['day']=='2026-11-04' and data()['ledger_initialized'] is False

def test_initial_migration_seeds_verified_same_day_short_attempts(employee,timebox):
 """Carry verified same-day short-window attempts into the first daily quota ledger."""
 from app import owner_push as push,demo_mvp as m,owner_push_daily as daily
 from app.models import Session,Record
 from app.service import unpack
 _,short=grant(employee,per_role_limit={'employee':2,'leader':0});identifier,_=emit(employee)
 with Session() as db:
  row=db.get(Record,identifier);v=unpack(row)
  v.update(state='failed',attempts=2,attempt_history=[{'claim':str(uuid4()),'at':(daily.at()-timedelta(seconds=s)).isoformat(),'role':'employee','grant_id':short['grant_id']} for s in (60,30)])
  m._cas(db,row,row.version,v)
  ledger,value=push.grant_record(db,push.policy()[2]);value.update(used_total=2,used_by_role={'employee':2,'leader':0});m._cas(db,ledger,ledger.version,value);db.commit()
 standing(employee);assert data()['used_total']==2 and data()['used_by_role']=={'employee':2,'leader':0}
 for _ in range(3):charge('employee');timebox.step()
 with pytest.raises(push.Rejected,match='DAILY_LIMIT'):charge('employee')

def test_daily_owner_cannot_switch_to_short_window_to_reset_limit(employee,timebox):
 """Prevent switching a daily owner to short-window grants to reset spent allowance."""
 from app import owner_push as push,owner_push_daily as daily,owner_push_worker as worker
 path,p=standing(employee);charge('employee');sender,calls=adapter(employee)
 with pytest.raises(push.Rejected,match='OWNER_DAILY_MODE_REQUIRED'):grant(employee)
 asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))
 save(path,p);daily.approve();daily.enable()
 assert data()['used_total']==1 and not calls


def test_upgrade_to_50_preserves_spend_and_shared_ceiling(employee,timebox):
 """Require reapproval for a limit upgrade while preserving spend and the shared total ceiling."""
 timebox.value=datetime(2026,11,3,12,0,tzinfo=timezone.utc)
 from app import owner_push as push,owner_push_daily as daily
 path,p=standing(employee)
 for _ in range(5):charge('employee');timebox.step()
 p.update(daily_total_limit=50,daily_role_limits={'employee':50,'leader':50});save(path,p)
 assert data()['blocked_code']=='DAILY_AUTHORIZATION_APPROVAL_REQUIRED'
 daily.approve();assert data()['used_total']==5 and data()['enabled'] is False
 daily.enable();assert data()['limit_total']==50 and data()['used_by_role']=={'employee':5,'leader':0}
 for _ in range(44):charge('employee');timebox.step()
 charge('leader');timebox.step()
 assert data()['used_total']==50
 for role in ('employee','leader'):
  with pytest.raises(push.Rejected,match='OWNER_DAILY_LIMIT_REACHED'):charge(role)
 daily.approve();daily.enable();assert data()['used_total']==50
 p['daily_total_limit']=51;save(path,p);assert push.policy()[2]['enabled'] is False
