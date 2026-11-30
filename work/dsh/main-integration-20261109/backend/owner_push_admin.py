"""Run one explicit owner-bound outbox operation or the explicitly requested worker.
Delegate sending, queries and recovery to application push modules after scope validation.
Operations are fixed: no shell commands or bulk send; unknown sends are not retried here."""
import argparse,asyncio,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent;sys.path[:0]=[str(ROOT),str(ROOT/'src')]
def watch_stop_file(path, stop, interval=1.0):
 """Signal cooperative worker shutdown when the deployment stop file appears."""
 while not stop.is_set():
  if path.exists():
   stop.set();return
  stop.wait(interval)

def main():
 """Dispatch a validated fixed push operation or run the cooperative sender worker."""
 p=argparse.ArgumentParser();p.add_argument('operation',choices=['preview','dispatch-one','query-one','retry-failed','recover-sending','run-worker','approve-grant','approve-daily','daily-enable','daily-disable','channel-robot','channel-work'])
 p.add_argument('--state-dir',required=True);p.add_argument('--private-config',required=True);p.add_argument('--organization-id',required=True);p.add_argument('--owner-scope-sha256',required=True)
 p.add_argument('--outbox-id');p.add_argument('--expected-version',type=int);a=p.parse_args()
 try:
  from directory_admin import configure
  configure(a)
  from app import owner_push as push
  from app.models import Session
  if a.operation=='run-worker':
   import signal,threading
   from app.owner_push_worker import run
   stop=threading.Event()
   for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,lambda *_:stop.set())
   stop_file=Path(a.state_dir)/'config'/'owner-push-worker.stop'
   # Honor a deployment drain request even when it predates worker startup.
   if stop_file.exists():stop.set()
   threading.Thread(target=watch_stop_file,args=(stop_file,stop),daemon=True).start()
   result=asyncio.run(run(stop))
  elif a.operation in ('approve-daily','daily-enable','daily-disable'):
   from app import owner_push_daily as daily
   result={'approve-daily':daily.approve,'daily-enable':daily.enable,'daily-disable':daily.disable}[a.operation]()
  elif a.operation in ('channel-robot','channel-work'):
   from app.owner_robot import switch,ROBOT,WORK
   result=switch(ROBOT if a.operation=='channel-robot' else WORK)
  elif a.operation=='approve-grant':result=push.approve_grant()
  elif a.operation=='preview':
   from app.owner_robot import selection
   with Session() as db:
    channel,epoch,_=selection(db)
    result={'status':push.status(db,'leader'),'receipts':push.receipts(db,'leader'),'employee_status':push.status(db,'employee'),'employee_receipts':push.receipts(db,'employee'),'evidence_kind':'local_outbox_preview_no_provider_call','channel':channel,'channel_epoch':epoch}
  else:
   from uuid import UUID
   if str(UUID(a.outbox_id))!=a.outbox_id or not a.expected_version or a.expected_version<1:raise ValueError()
   if a.operation=='dispatch-one':result=asyncio.run(push.dispatch_one(a.outbox_id,a.expected_version))
   elif a.operation=='query-one':result=asyncio.run(push.query_one(a.outbox_id,a.expected_version))
   elif a.operation=='retry-failed':push.retry_failed(a.outbox_id,a.expected_version);result={'state':'pending','provider_called':False}
   # An interrupted send has an unknown result; recovery must not silently enqueue a resend.
   else:push.recover_sending(a.outbox_id,a.expected_version);result={'state':'unknown','retry_allowed':False,'provider_called':False}
  print(json.dumps(result,ensure_ascii=False));return 0
 except Exception as error:
  print(json.dumps({'state':'blocked','code':str(error) if type(error).__name__ in ('Rejected','PushError') else 'OWNER_PUSH_OPERATION_REJECTED','secrets_printed':False}));return 2
if __name__=='__main__':raise SystemExit(main())
