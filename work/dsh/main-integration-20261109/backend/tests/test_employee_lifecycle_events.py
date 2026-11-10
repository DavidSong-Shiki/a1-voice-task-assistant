"""New ACK + transactional two-role inbox/outbox seams only; all enterprise I/O fake."""
import asyncio,json,hashlib
from uuid import uuid4
from datetime import datetime,timedelta,timezone
import pytest,httpx
from sqlalchemy import select
from test_personal_pilot import pilot
from test_employee_owner import employee,body
from test_leader_console import ok
E='/api/v1/employee';L='/api/v1/leader';P='/api/v1/demo-mvp'

def assignment(employee):
 c=employee['c'];pilot=employee['pilot']
 response,_=pilot.draft(c,text='请合成本人完成合成任务，不设截止时间。')
 d=ok(response)
 payload={'idempotency_key':uuid4().hex,'version':d['version'],'manual_text_usable':True,'actions':[{'action_id':d['actions'][0]['action_id'],'category':'execution','title':'合成双端闭环任务','assignee_id':employee['own'],'no_due':True,'notify':False}]}
 result=ok(c.post(P+'/inputs/'+d['id']+'/confirm',json=payload))
 return ok(c.get(E+'/tasks/'+result['results'][0]['resource_id']))

def outboxes():
 from app.models import Session,Record
 from app.service import unpack
 with Session() as db:return [(r.id,r.version,unpack(r)) for r in db.scalars(select(Record).where(Record.kind=='mvp_notice')) if unpack(r).get('owner_push_outbox')]

def enable(employee,*,employee_limit=1):
 from test_owner_dual_push import grant
 return grant(employee,allowed_events=['assignment','acknowledged','progress'],
              authorized_after=(datetime.now(timezone.utc)-timedelta(seconds=15)).isoformat(),
              per_role_limit={'employee':employee_limit,'leader':1})[0]


def test_ack_full_two_role_chain_transactional_events_and_receipts(employee):
 c=employee['c'];t=assignment(employee)
 assert t['receipt']['state']=='unacknowledged'
 assert c.post(E+'/tasks/'+t['id']+'/progress',json=body(t,progress_percent=1)).status_code==409
 assert len(ok(c.get(E+'/messages'))['items'])==1
 ack={'idempotency_key':uuid4().hex,'version':t['version']}
 t=ok(c.post(E+'/tasks/'+t['id']+'/ack',json=ack));assert t['status']=='open' and t['receipt']['state']=='acknowledged'
 assert ok(c.post(E+'/tasks/'+t['id']+'/ack',json=ack))==t
 assert len(ok(c.get(L+'/messages'))['items'])==1
 payload=body(t,progress_percent=100);progress=ok(c.post(E+'/tasks/'+t['id']+'/progress',json=payload));assert progress['status']=='in_progress'
 assert ok(c.post(E+'/tasks/'+t['id']+'/progress',json=payload))==progress
 assert c.post(E+'/tasks/'+t['id']+'/progress',json=body(t)).status_code==409
 submitted=ok(c.post(E+'/tasks/'+t['id']+'/progress',json=body(progress,submit_for_acceptance=True,artifact='合成成果')))
 assert submitted['status']=='awaiting_acceptance'
 original={'idempotency_key':str(uuid4()),'version':submitted['version'],'decision':'return','reason':'合成补充要求'}
 returned=ok(c.post(P+'/tasks/'+t['id']+'/review',json=original));assert returned['status']=='returned'
 receipt=ok(c.get(L+'/tasks/'+t['id']+'/review-receipts/'+original['idempotency_key']))
 assert receipt['response']==returned and receipt['state']=='committed'
 assert receipt['request_sha256']==hashlib.sha256(json.dumps(original,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
 assert c.get(L+'/tasks/'+t['id']+'/review-receipts/'+str(uuid4())).status_code==404
 assert ok(c.post(P+'/tasks/'+t['id']+'/review',json=original))==returned
 resubmitted=ok(c.post(E+'/tasks/'+t['id']+'/progress',json=body(returned,submit_for_acceptance=True,artifact='补充成果')))
 final=ok(c.post(P+'/tasks/'+t['id']+'/review',json={'idempotency_key':uuid4().hex,'version':resubmitted['version'],'decision':'accept','reason':'合成验收通过'}));assert final['status']=='completed'
 leader=ok(c.get(L+'/messages'));emp=ok(c.get(E+'/messages'))
 assert [m['message_type'] for m in leader['items']].count('acknowledged')==1 and leader['total']==4
 assert emp['total']==3 # assignment, return, accept; legacy GET projection does not duplicate.
 clear={'idempotency_key':uuid4().hex,'revision':leader['revision'],'action':'clear','ids':[leader['items'][0]['id']]}
 assert ok(c.post(L+'/messages/bulk',json=clear))['total']==3
 assert ok(c.get(E+'/tasks/'+t['id']))['status']=='completed'
 boxes=outboxes();assert len(boxes)==7 and len({v['event_id'] for _,_,v in boxes})==7
 assert all(v['recipient_stable_id']==employee['own'] for _,_,v in boxes)
 receipts=ok(c.get(E+'/push/receipts'))['items']
 assert len(receipts)==3 and all(v['state']=='blocked' and v['blocked_code']=='NOT_CONFIGURED' for v in receipts)
 assert ok(c.get(E+'/push/status'))['owner_employee_push_enabled'] is False


def test_ack_foreign_task_repeat_key_and_session_fence(employee,monkeypatch):
 c=employee['c'];foreign=employee['seed'](employee['other']);b={'idempotency_key':uuid4().hex,'version':foreign['version']}
 assert c.post(E+'/tasks/'+foreign['id']+'/ack',json=b).status_code==404
 t=assignment(employee);b={'idempotency_key':uuid4().hex,'version':t['version']}
 from app import demo_mvp as m
 from app.models import Session,Record
 from app.service import unpack
 before=len(outboxes());original=m._finish
 def fail_final(db,key,sig,result,**kw):
  def deny():m.fail('AUTH_REQUIRED',401)
  db.info['employee_commit_guard']=deny
  return original(db,key,sig,result,**kw)
 monkeypatch.setattr(m,'_finish',fail_final)
 assert c.post(E+'/tasks/'+t['id']+'/ack',json=b).status_code==401
 with Session() as db:assert not unpack(db.get(Record,t['id'])).get('acknowledgment')
 assert len(outboxes())==before # event/inboxes/outbox roll back with the business write.


def test_owner_push_dedup_accept_query_and_employee_hard_off(employee):
 c=employee['c'];t=assignment(employee);enable(employee,employee_limit=0)
 t=ok(c.post(E+'/tasks/'+t['id']+'/ack',json={'idempotency_key':uuid4().hex,'version':t['version']}))
 from app import owner_push as push
 from app.models import Session,Record
 from app.service import unpack
 boxes=outboxes();employee_box=next(x for x in boxes if x[2]['roles']==['employee']);leader_box=next(x for x in boxes if x[2]['roles']==['leader'])
 requests=[]
 def transport(req):
  requests.append(req)
  if req.url.path.endswith('/accessToken'):return httpx.Response(200,json={'accessToken':'SYNTHETIC-TOKEN'})
  data=json.loads(req.content)
  if req.url.path.endswith('/getsendresult'):return httpx.Response(200,json={'errcode':0,'send_result':{'read_user_id_list':[employee['pilot'].cfg['owner_user_id']]}})
  assert data['userid_list']==employee['pilot'].cfg['owner_user_id'] and data['to_all_user'] is False and 'dept_id_list' not in data
  return httpx.Response(200,json={'errcode':0,'task_id':123456})
 sender=push.DingTalkNotice(transport=httpx.MockTransport(transport))
 with pytest.raises(push.Rejected,match='EVENT_NOT_APPROVED'):asyncio.run(push.dispatch_one(employee_box[0],employee_box[1],sender=sender))
 result=asyncio.run(push.dispatch_one(leader_box[0],leader_box[1],sender=sender));assert result['state']=='accepted' and result['delivery_state']=='unverified'
 with pytest.raises(push.Rejected):asyncio.run(push.dispatch_one(leader_box[0],leader_box[1],sender=sender))
 current=next(x for x in outboxes() if x[0]==leader_box[0])
 q=asyncio.run(push.query_one(current[0],current[1],sender=sender));assert q['delivery_state']=='platform_reported_read'
 assert sum(r.url.path.endswith('/asyncsend_v2') for r in requests)==1
 # A repeated event for the same physical recipient gets no second outbox.
 with Session() as db:
  row=db.get(Record,leader_box[0]);v=unpack(row);event=db.get(Record,v['event_id'])
  from app.personal_auth import policy
  push.enqueue(db,event,['employee','leader'],employee['own'],policy()[1]);db.commit()
 assert len(outboxes())==2


def test_unknown_never_resends_and_known_rejection_can_explicitly_recover(employee):
 c=employee['c'];t=assignment(employee);enable(employee)
 t=ok(c.post(E+'/tasks/'+t['id']+'/ack',json={'idempotency_key':uuid4().hex,'version':t['version']}))
 from app import owner_push as push
 box=next(x for x in outboxes() if x[2]['roles']==['leader']);posts=[]
 def rejected(req):
  if req.url.path.endswith('/accessToken'):return httpx.Response(200,json={'accessToken':'SYNTHETIC-TOKEN'})
  return httpx.Response(200,json={'errcode':60011,'errmsg':'synthetic rejected'})
 assert asyncio.run(push.dispatch_one(box[0],box[1],sender=push.DingTalkNotice(transport=httpx.MockTransport(rejected))))['state']=='failed'
 current=next(x for x in outboxes() if x[0]==box[0]);push.retry_failed(current[0],current[1])
 assert next(x for x in outboxes() if x[0]==box[0])[2]['state']=='pending'
 # Exercise an unknown result on a distinct new event and approved grant.
 enable(employee)
 ok(c.post(E+'/tasks/'+t['id']+'/progress',json=body(t,progress_percent=10)))
 new=next(x for x in outboxes() if x[2]['event_type']=='progress')
 def timeout(req):
  if req.url.path.endswith('/accessToken'):return httpx.Response(200,json={'accessToken':'SYNTHETIC-TOKEN'})
  posts.append(req);raise httpx.ReadTimeout('synthetic unknown')
 sender=push.DingTalkNotice(transport=httpx.MockTransport(timeout))
 assert asyncio.run(push.dispatch_one(new[0],new[1],sender=sender))['state']=='unknown'
 current=next(x for x in outboxes() if x[0]==new[0])
 with pytest.raises(push.Rejected):push.retry_failed(current[0],current[1])
 with pytest.raises(push.Rejected):asyncio.run(push.dispatch_one(current[0],current[1],sender=sender))
 with pytest.raises(push.Rejected,match='OWNER_GLOBAL_HALTED_UNKNOWN'):enable(employee)
 assert len(posts)==1


def test_exact_bulk_receipts_are_role_bound_and_preserve_original_response(employee):
 c=employee['c'];t=assignment(employee)
 ok(c.post(E+'/tasks/'+t['id']+'/ack',json={'idempotency_key':uuid4().hex,'version':t['version']}))
 for prefix,role,other in ((E,'employee',L),(L,'leader',E)):
  messages=ok(c.get(prefix+'/messages'))
  payload={'idempotency_key':str(uuid4()),'revision':messages['revision'],'action':'read','ids':[messages['items'][0]['id']]}
  response=ok(c.post(prefix+'/messages/bulk',json=payload))
  receipt=ok(c.get(prefix+'/messages/bulk-receipts/'+payload['idempotency_key']))
  assert receipt['role']==role and receipt['response']==response
  assert receipt['request_sha256']==hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
  assert c.get(other+'/messages/bulk-receipts/'+payload['idempotency_key']).status_code==404
  assert c.get(prefix+'/messages/bulk-receipts/'+str(uuid4())).status_code==404


def test_new_event_outbox_backup_restore_and_interrupted_sender_never_resend(employee,tmp_path):
 import sqlite3
 from app import owner_push as push,demo_mvp as m
 from app.personal_backup import backup_personal,validate_backup_personal,restore_personal
 from fastapi.testclient import TestClient
 c=employee['c'];t=assignment(employee);enable(employee)
 ok(c.post(E+'/tasks/'+t['id']+'/ack',json={'idempotency_key':uuid4().hex,'version':t['version']}))
 box=next(x for x in outboxes() if x[2]['roles']==['leader'])
 class SimulatedProcessExit(BaseException):pass
 class Interrupted:
  async def send(self,*args):raise SimulatedProcessExit()
 with pytest.raises(SimulatedProcessExit):asyncio.run(push.dispatch_one(box[0],box[1],sender=Interrupted()))
 pending=next(x for x in outboxes() if x[0]==box[0]);assert pending[2]['state']=='sending' and pending[2]['attempts']==1
 rebuilt=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=employee['pilot'].resolver)
 fresh=TestClient(rebuilt,base_url='https://pilot.example.invalid');fresh.cookies.update(dict(c.cookies));fresh.headers.update(c.headers)
 assert any(v['id']==box[0] and v['state']=='sending' for v in ok(fresh.get(L+'/push/receipts'))['items']);fresh.close()
 push.recover_sending(pending[0],pending[1]);current=next(x for x in outboxes() if x[0]==box[0]);assert current[2]['state']=='unknown'
 with pytest.raises(push.Rejected):asyncio.run(push.dispatch_one(current[0],current[1],sender=Interrupted()))
 with pytest.raises(push.Rejected):push.retry_failed(current[0],current[1])
 backup=tmp_path/'backup';restored=tmp_path/'restored';p=employee['pilot']
 backup_personal(p.state,backup,private_config=p.private_config);validate_backup_personal(backup,private_config=p.private_config);restore_personal(backup,restored,private_config=p.private_config)
 with sqlite3.connect(restored/'data/trial.sqlite3') as db:
  values=[json.loads(r[0]) for r in db.execute("SELECT data FROM records WHERE kind='mvp_notice'")]
  assert len([v for v in values if v.get('task_event_record')])==2
  assert len([v for v in values if v.get('owner_push_outbox')])==2
  assert next(v for v in values if v.get('owner_push_outbox') and v['roles']==['leader'])['state']=='unknown'
  assert db.execute("SELECT COUNT(*) FROM records WHERE kind='personal_session'").fetchone()[0]==0
 assert not (restored/'config/owner-push-policy.json').exists() # No grant travels with business backup.


def test_outbox_rechecks_grant_after_token_and_preserves_late_known_result(employee):
 c=employee['c'];t=assignment(employee);policy_path=enable(employee)
 t=ok(c.post(E+'/tasks/'+t['id']+'/ack',json={'idempotency_key':uuid4().hex,'version':t['version']}))
 from app import owner_push as push
 from app.models import Session
 box=next(x for x in outboxes() if x[2]['roles']==['leader']);calls=[]
 def revoke_before_send(req):
  calls.append(req.url.path)
  assert req.url.path.endswith('/accessToken')
  p=json.loads(policy_path.read_text());p['enabled']=False;policy_path.write_text(json.dumps(p))
  return httpx.Response(200,json={'accessToken':'SYNTHETIC-TOKEN'})
 result=asyncio.run(push.dispatch_one(box[0],box[1],sender=push.DingTalkNotice(transport=httpx.MockTransport(revoke_before_send))))
 assert result['state']=='failed' and len(calls)==1 # No message request after revoked grant.
 enable(employee)
 ok(c.post(E+'/tasks/'+t['id']+'/progress',json=body(t,progress_percent=10)))
 new=next(x for x in outboxes() if x[2]['roles']==['leader'] and x[0]!=box[0])
 class LateKnown:
  async def send(self,cfg,p,event,guard):
   guard()
   reserved=next(x for x in outboxes() if x[0]==new[0])
   with pytest.raises(push.Rejected,match='SENDER_ALREADY_RUNNING'):
    push.recover_sending(reserved[0],reserved[1])
   # Inject the recovered state under the held lease to test late settlement.
   push.recover_sending(reserved[0],reserved[1],_lease=lease)
   return '777' # Simulated provider response after operator interruption, no provider called.
 from app.owner_push_lock import sender_lock
 with sender_lock() as lease:
  assert asyncio.run(push.dispatch_one(new[0],new[1],sender=LateKnown(),_lease=lease))['provider_task_id']=='777'
 current=next(x for x in outboxes() if x[0]==new[0]);assert current[2]['state']=='accepted'
 # A row from another grant must display blocked, not pending, even under a valid fresh policy.
 ok(c.post(E+'/tasks/'+t['id']+'/progress',json=body(ok(c.get(E+'/tasks/'+t['id'])),progress_percent=20)))
 pending=next(x for x in outboxes() if x[2]['event_type']=='progress' and x[0]!=new[0])
 from app import demo_mvp as m
 from app.models import Record
 from app.service import unpack
 with Session() as db:
  row=db.get(Record,pending[0]);v=unpack(row);v['authorization_generation']='old-synthetic-grant';m._cas(db,row,row.version,v);db.commit()
 receipts=ok(c.get(L+'/push/receipts'))['items'];assert next(v for v in receipts if v['id']==pending[0])['blocked_code']=='AUTHORIZATION_CHANGED'
