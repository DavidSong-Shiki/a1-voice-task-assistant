"""Grant-wide unknown fuse: synthetic transport only, no old lifecycle rerun."""
import asyncio,json,threading
from uuid import uuid4
import httpx,pytest
from test_owner_dual_push import pilot,employee,grant,assignment,adapter,clock,body,ok,E

# Exact supervisor reproduction, retained without editing their evidence file.
def test_unknown_halts_following_role(employee,monkeypatch):
 from app import owner_push_worker as worker
 from app.owner_push_lock import sender_lock
 grant(employee);clk=clock(monkeypatch);task=assignment(employee);sender,calls=adapter(employee,timeout=True)
 stop=threading.Event()
 with sender_lock() as lease:
  first=asyncio.run(worker.tick(lease,stop,sender=sender))
  c=employee['c'];task=ok(c.post(E+'/tasks/'+task['id']+'/ack',json={'idempotency_key':uuid4().hex,'version':task['version']}))
  ok(c.post(E+'/tasks/'+task['id']+'/progress',json=body(task,submit_for_acceptance=True,artifact='合成验收')))
  clk.offset=31
  second=asyncio.run(worker.tick(lease,stop,sender=sender))
 count=sum(r.url.path.endswith('/asyncsend_v2') for r in calls)
 assert count==1,{'message_posts':count,'first':first,'second':second}
 assert first==second=={'state':'halted','code':'GRANT_HALTED_UNKNOWN'}

@pytest.mark.parametrize('interrupted',[False,True],ids=['unknown-response','restart-sending'])
def test_grant_fuse_survives_restart_manual_send_and_switch(employee,monkeypatch,interrupted):
 from app import owner_push as push,owner_push_worker as worker
 from app.owner_push_lock import sender_lock
 from app.models import Session,Record
 from app.service import unpack
 path,p=grant(employee);clk=clock(monkeypatch);task=assignment(employee);sender,calls=adapter(employee,timeout=True)
 class ProcessExit(BaseException):pass
 if interrupted:
  calls=[]
  def crash(req):
   calls.append(req)
   if req.url.path.endswith('/accessToken'):return httpx.Response(200,json={'accessToken':'SYNTHETIC-TOKEN'})
   raise ProcessExit() # Reserved sending, mock POST made, no settlement persisted.
  sender=push.DingTalkNotice(transport=httpx.MockTransport(crash))
 with sender_lock() as lease:
  if interrupted:
   with pytest.raises(ProcessExit):asyncio.run(worker.tick(lease,threading.Event(),sender=sender))
  else:assert asyncio.run(worker.tick(lease,threading.Event(),sender=sender))['state']=='halted'
 c=employee['c'];task=ok(c.post(E+'/tasks/'+task['id']+'/ack',json={'idempotency_key':uuid4().hex,'version':task['version']}))
 ok(c.post(E+'/tasks/'+task['id']+'/progress',json=body(task,submit_for_acceptance=True,artifact='跨角色合成验收')))
 clk.offset=31
 for _ in range(2):assert asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))=={'state':'halted','code':'GRANT_HALTED_UNKNOWN'}
 with Session() as db:
  ledger,value=push.grant_record(db,push.policy()[2]);assert value['halted_unknown'] is True and value['used_total']==1
  rows=[(r,unpack(r)) for r in db.query(Record).filter(Record.kind=='mvp_notice')]
  pending=next(r for r,v in rows if v.get('owner_push_outbox') and v.get('event_type')=='submitted')
  identifier,version=pending.id,pending.version
  assert any(v.get('owner_push_outbox') and v.get('state')=='unknown' and v.get('attempt_history',[])[-1].get('grant_id')==p['grant_id'] for r,v in rows)
 with pytest.raises(push.Rejected,match='GRANT_HALTED_UNKNOWN'):asyncio.run(push.dispatch_one(identifier,version,sender=sender))
 p['enabled']=False;path.write_text(json.dumps(p));p['enabled']=True;path.write_text(json.dumps(p))
 assert push.approve_grant()['state']=='already_approved'
 assert asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))['state']=='halted'
 with Session() as db:assert push.grant_record(db,push.policy()[2])[1]['used_total']==1
 assert sum(r.url.path.endswith('/asyncsend_v2') for r in calls)==1
 assert ok(c.get(E+'/push/status'))['worker']['state']=='halted'

def test_pre_fix_unknown_without_marker_still_blocks(employee,monkeypatch):
 from app import owner_push as push,owner_push_worker as worker,demo_mvp as m
 from app.models import Session
 grant(employee);clock(monkeypatch);assignment(employee);sender,calls=adapter(employee,timeout=True)
 asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))
 with Session() as db:
  row,value=push.grant_record(db,push.policy()[2])
  for key in ('halted_unknown','halted_at','halt_reason','halt_outbox_id'):value.pop(key,None)
  m._cas(db,row,row.version,value);db.commit()
 assert asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))=={'state':'halted','code':'GRANT_HALTED_UNKNOWN'}
 assert sum(r.url.path.endswith('/asyncsend_v2') for r in calls)==1
