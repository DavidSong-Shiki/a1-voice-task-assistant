"""Test the grant-wide unknown-delivery fuse without rerunning old lifecycle tests.
Synthetic transport, employee helpers, and a controlled clock isolate sender worker ticks.
Later role notifications must stay halted, including old grants without halt markers.
"""
import asyncio,json,threading
from uuid import uuid4
import httpx,pytest
from test_owner_dual_push import pilot,employee,grant,assignment,adapter,clock,body,ok,E

# Exact supervisor reproduction, retained without editing their evidence file.
def test_unknown_halts_following_role(employee,monkeypatch):
 """Halt later role notifications after an unknown send without another message POST."""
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


def test_pre_fix_unknown_without_marker_still_blocks(employee,monkeypatch):
 """Detect historical unknown outbox state even without newer grant halt markers."""
 from app import owner_push as push,owner_push_worker as worker,demo_mvp as m
 from app.models import Session
 grant(employee);clock(monkeypatch);assignment(employee);sender,calls=adapter(employee,timeout=True)
 asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))
 with Session() as db:
  row,value=push.grant_record(db,push.policy()[2])
  # Simulate an older persisted grant while retaining the unknown outbox result that must trip the fuse.
  for key in ('halted_unknown','halted_at','halt_reason','halt_outbox_id'):value.pop(key,None)
  m._cas(db,row,row.version,value);db.commit()
 assert asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))=={'state':'halted','code':'GRANT_HALTED_UNKNOWN'}
 assert sum(r.url.path.endswith('/asyncsend_v2') for r in calls)==1
