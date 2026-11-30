"""Explicit single-process sender for the owner-bound push outbox.
Invoked by sender operations, never by web-application startup.
Recover interrupted claims as unknown and honor persistent policy and stop signals."""
import asyncio,hashlib
from datetime import datetime,timezone,timedelta
from sqlalchemy import select,text,func
from app import demo_mvp as m,owner_push as push
from app.models import Session,Record,now
from app.service import unpack
from app.owner_push_lock import sender_lock

def heartbeat(state,code=None,*,persistent=False):
 """Persist scoped worker state and liveness metadata in its own transaction."""
 _,_,scope,_=push.context()
 with Session() as db:
  db.execute(text('BEGIN IMMEDIATE'));key='owner-push-worker:'+scope
  row=db.scalar(select(Record).where(Record.kind=='mvp_notice',Record.organization_id==m.ORG,Record.dedup==key))
  value={'owner_push_worker_status':True,'owner_scope_sha256':scope,'state':state,'code':code,'at':now(),'persistent':persistent}
  if row:m._cas(db,row,row.version,{**unpack(row),**value})
  else:m._new(db,'mvp_notice',value,key)
  db.commit()

def status(db):
 """Return the worker heartbeat, marking active or persistent states stale after 90 seconds."""
 _,_,scope,_=push.context();row=db.scalar(select(Record).where(Record.kind=='mvp_notice',Record.organization_id==m.ORG,Record.dedup=='owner-push-worker:'+scope))
 if not row:return {'state':'not_running','at':None,'code':None}
 value=unpack(row);state=value['state']
 # Ninety seconds without a heartbeat indicates lost liveness, not a delivery outcome.
 if (state in ('running','waiting') or value.get('persistent') is True and state in ('disabled','halted')) and (datetime.now(timezone.utc)-datetime.fromisoformat(value['at'])).total_seconds()>90:state='stale'
 return {'state':state,'at':value['at'],'code':value['code']}

def pending_ids():
 """Return ordered IDs and versions of scoped sending claims requiring recovery."""
 _,_,scope,owner=push.context()
 with Session() as db:
  return [(r.id,r.version) for r in db.scalars(select(Record).where(Record.kind=='mvp_notice',Record.organization_id==m.ORG).order_by(Record.created_at,Record.id)) if (v:=unpack(r)).get('owner_push_outbox') and v.get('owner_scope_sha256')==scope and v.get('state')=='sending']

async def tick(lease,stop,*,sender=None):
 """Select and send one eligible notice, then query its exact receipt without resending."""
 _,_,p=push.policy()
 from app import owner_push_daily as daily
 daily.observe_switches(p)
 if not p['enabled'] or not p.get('worker_enabled'):return {'state':'disabled','code':p.get('code') or 'WORKER_SWITCH_DISABLED'}
 selected=None;blocked=None
 with Session() as db:
  try:push.assert_grant_not_halted(db,p)
  except push.Rejected as error:
   return {'state':'halted' if str(error) in ('GRANT_HALTED_UNKNOWN','OWNER_GLOBAL_HALTED_UNKNOWN') else 'waiting','code':str(error)}
  # Existing projection enforces the same physical owner and bounded receipt set.
  if daily.daily(p):
   _,control=daily.approved(db,p)
   if not control['daily_enabled']:return {'state':'disabled','code':'DAILY_DISABLED'}
   _,_,scope,owner=push.context()
   candidates=db.scalars(select(Record).where(Record.kind=='mvp_notice',Record.organization_id==m.ORG,func.json_extract(Record.data,'$.owner_push_outbox')==1,func.json_extract(Record.data,'$.state')=='pending',func.json_extract(Record.data,'$.owner_scope_sha256')==scope,func.json_extract(Record.data,'$.daily_activation_id')==control['activation_id'],Record.created_at>=(daily.at()-timedelta(seconds=p['max_event_age_seconds'])).isoformat()))
   all_rows={r.id:r for r in candidates}
  else:
   _,_,scope,_=push.context()
   candidates=db.scalars(select(Record).where(Record.kind=='mvp_notice',Record.organization_id==m.ORG,
                      func.json_extract(Record.data,'$.owner_push_outbox')==1,
                      func.json_extract(Record.data,'$.state')=='pending',
                      func.json_extract(Record.data,'$.owner_scope_sha256')==scope).limit(2000))
   all_rows={r.id:r for r in candidates}
  for row in sorted(all_rows.values(),key=lambda r:(r.created_at,r.id)):
   if unpack(row)['state']!='pending':continue
   try:
    _,_,grant,event=push.eligible(db,row);push.reserve_quota(db,grant,event['recipient_role'])
   except push.Rejected as error:
    if str(error)=='RECEIVER_DELIVERY_DISABLED':push.reject_receiver_outbox(db,row,str(error))
    blocked=str(error);continue
   selected=(row.id,row.version);break
 if not selected:return {'state':'waiting','code':blocked or 'NO_ELIGIBLE_NEW_EVENT'}
 if stop.is_set():return {'state':'stopped','code':None}
 try:result=await push.dispatch_one(*selected,sender=sender,_lease=lease,can_send=lambda:not stop.is_set())
 except push.Rejected as error:return {'state':'waiting','code':str(error)}
 if result['state']=='unknown':return {'state':'halted','code':'OWNER_GLOBAL_HALTED_UNKNOWN' if daily.daily(p) else 'GRANT_HALTED_UNKNOWN'}
 # Query only the exact accepted receipt; query failure never authorizes a resend.
 if result['state']=='accepted' and not stop.is_set():
  with Session() as db:version=db.get(Record,selected[0]).version
  try:await push.query_one(selected[0],version,sender=sender)
  except Exception:return {'state':'running','code':'EXACT_RECEIPT_QUERY_UNVERIFIED_NO_RESEND'}
 return {'state':'running','code':result['state']}

async def run(stop,*,sender=None,max_ticks=None,interval=5):
 """Hold the sender lease through recovery and polling, persisting final worker state."""
 from app import owner_push_daily as daily
 with sender_lock() as lease:
  for identifier,version in pending_ids():push.recover_sending(identifier,version,_lease=lease)
  _,_,initial=push.policy();persistent=daily.daily(initial);mode=initial.get('mode','short_window')
  halted_code=None
  if initial['enabled']:
   with Session() as db:
    try:push.assert_grant_not_halted(db,initial)
    except push.Rejected as error:
     if str(error) in ('GRANT_HALTED_UNKNOWN','OWNER_GLOBAL_HALTED_UNKNOWN'):halted_code=str(error)
  if halted_code and not persistent:
   heartbeat('halted',halted_code);return {'state':'halted','code':halted_code}
  heartbeat('halted' if halted_code else 'running',halted_code,persistent=persistent);ticks=0;final_state='stopped';final_code=None
  try:
   while not stop.is_set():
    _,_,current=push.policy()
    if current.get('mode','short_window')!=mode:
     daily.disable('POLICY_MODE_CHANGED');result={'state':'disabled','code':'MODE_CHANGE_RESTART_REQUIRED'}
    else:result=await tick(lease,stop,sender=sender)
    heartbeat(result['state'],result['code'],persistent=persistent);ticks+=1
    # Daily mode keeps observing switches while disabled or halted; short mode exits.
    terminal=result['state'] in ('disabled','stopped','halted') and not persistent
    if terminal or max_ticks is not None and ticks>=max_ticks:
     final_state=result['state'] if result['state'] in ('disabled','halted') else 'stopped';final_code=result['code'];return result
    for _ in range(max(1,int(interval*2))):
     if stop.is_set():break
     await asyncio.sleep(.5)
   return {'state':'stopped','code':None}
  except Exception:
   final_state='failed';final_code='WORKER_FAILED_NO_RETRY';raise
  finally:heartbeat(final_state,final_code,persistent=persistent)
