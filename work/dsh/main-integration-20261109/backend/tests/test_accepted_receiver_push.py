"""Test accepted-completion delivery to verified receivers through task review APIs.
Synthetic employee fixtures and a mock DingTalk transport isolate all sends.
Receiver delivery defaults off; internal inbox delivery remains independent.
"""
import asyncio,copy,json
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import httpx,pytest
from sqlalchemy import select
from test_personal_pilot import pilot
from test_employee_owner import employee
from test_owner_dual_push import grant,save
from test_leader_console import ok
E='/api/v1/employee';L='/api/v1/leader';P='/api/v1/demo-mvp'

def task_for(employee,identifier,title='合成接收人验收任务',**overrides):
 """Persist a synthetic task awaiting acceptance for the chosen receiver, applying explicit overrides."""
 from app import demo_mvp as m,enterprise_directory as d
 with m.Session() as db:
  person=d.assignment_member(db,identifier)
  data={'title':title,'assignee':person,'created_by':{'id':'pilot-owner','name':'合成领导'},'due_at':None,'no_due':True,'status':'awaiting_acceptance','input_id':None,'action_id':m.uid(),'confirmation_method':'automatic_workbench','progress_percent':100,'progress':[],'reviews':[],'report_history':[],'command_history':[]}
  data.update(overrides);data.update(m._progress_projection(data))
  row=m._new(db,'task',data);v=m._view(row);db.commit();return v

def review(employee,task,**kw):
 """Submit a versioned review request and return the successful task response."""
 body={'idempotency_key':uuid4().hex,'version':task['version'],'decision':'accept','reason':'合成验收通过',**kw}
 return ok(employee['c'].post(P+'/tasks/'+task['id']+'/review',json=body))

def notices(**match):
 """Return unpacked notice rows matching every supplied field."""
 from app import demo_mvp as m
 from app.service import unpack
 with m.Session() as db:
  return [unpack(r) for r in db.scalars(select(m.Record).where(m.Record.kind=='mvp_notice')) if all(unpack(r).get(k)==v for k,v in match.items())]

def receiver_boxes(identifier):
 """Return identifiers, versions, and data for the receiver's external push outbox rows."""
 from app import demo_mvp as m
 from app.service import unpack
 with m.Session() as db:
  return [(r.id,r.version,unpack(r)) for r in db.scalars(select(m.Record).where(m.Record.kind=='mvp_notice')) if unpack(r).get('owner_push_outbox') and unpack(r).get('recipient_stable_id')==identifier]

def legacy_review_notices(identifier):
 """Return legacy receipt notices addressed to the selected receiver."""
 return [r for r in notices(recipient_id=identifier) if r.get('receipt_id')]

def review_notices_for(identifier,task_title):
 """Filter the receiver's legacy review notices by task title."""
 return [r for r in legacy_review_notices(identifier) if task_title in r.get('message','')]

def inbox_messages(identifier):
 """Return the receiver's internal employee inbox messages."""
 return [r for r in notices(employee_inbox=True,recipient_id=identifier)]

def sender(native):
 """Return a mock DingTalk sender and captured requests for the expected native recipient."""
 from app import owner_push as push
 calls=[]
 def wire(req):
  """Return synthetic token/send responses and assert the send targets the expected recipient."""
  calls.append(req)
  if req.url.path.endswith('/accessToken'):return httpx.Response(200,json={'accessToken':'SYNTHETIC-TOKEN'})
  assert req.headers['content-type'].startswith('application/json') and req.url.params['access_token']=='SYNTHETIC-TOKEN'
  d=json.loads(req.content);assert d['userid_list']==native
  return httpx.Response(200,json={'errcode':0,'task_id':901})
 return push.DingTalkNotice(transport=httpx.MockTransport(wire)),calls

def test_switch_off_keeps_non_owner_receiver_in_app_only(employee):
 """Verify accepted tasks create an inbox message without external push when delivery is disabled."""
 c=employee['c'];sender_id=employee['other'];t=task_for(employee,sender_id)
 result=review(employee,t);assert result['status']=='completed'
 assert receiver_boxes(sender_id)==[]
 # The member inbox is always written for a verified receiver; the switch only
 # controls the external push. The legacy receipt notice is replaced by it.
 assert legacy_review_notices(sender_id)==[]
 items=inbox_messages(sender_id);assert len(items)==1
 leader=result['reviews'][-1]['author']['name']
 assert items[0]['title']=='任务已验收完成'
 assert items[0]['message']==leader+'已确认「'+t['title']+'」完成，任务已正式结束。可在 A1 中归档。'
 assert ok(c.get(L+'/push/status'))['accepted_receiver_delivery_enabled'] is False

def test_switch_on_enqueues_exactly_one_and_sends_to_verified_receiver(employee):
 """Verify enabled receiver delivery deduplicates the outbox and sends one correctly addressed card."""
 from app import owner_push as push,personal_auth
 c=employee['c'];sender_id=employee['other']
 grant(employee,accepted_receiver_delivery=True)
 t=task_for(employee,sender_id);accepted=review(employee,t)
 boxes=receiver_boxes(sender_id);assert len(boxes)==1
 b=boxes[0];assert b[2]['event_type']=='accepted' and b[2]['roles']==['employee'] and b[2]['state']=='pending'
 assert ok(c.get(L+'/push/status'))['accepted_receiver_delivery_enabled'] is True
 with push.Session() as db:
  _,_,p,event=push.eligible(db,db.get(push.Record,b[0]),for_send=False)
 assert p['recipient_user_id']=='OTHER-SYNTHETIC-USER' and event['type']=='accepted'
 from app.models import Record
 with push.Session() as db:
  # Requeue the same event to prove deduplication before exercising the sender.
  push.enqueue(db,db.get(Record,b[2]['event_id']),['employee'],sender_id,personal_auth.policy()[1]);db.commit()
 assert len(receiver_boxes(sender_id))==1
 transport,calls=sender('OTHER-SYNTHETIC-USER')
 result=asyncio.run(push.dispatch_one(b[0],b[1],sender=transport));assert result['state']=='accepted'
 sent=[x for x in calls if x.url.path.endswith('/asyncsend_v2')];assert len(sent)==1
 card=json.loads(sent[0].content)['msg']['action_card']
 assert card['single_url'].endswith('/app/?task_id='+t['id'])
 leader=accepted['reviews'][-1]['author']['name']
 assert leader+'已确认「'+t['title']+'」完成' in card['markdown']

def test_unverified_absent_and_synthetic_directory_never_enqueue(employee,monkeypatch):
 """Verify unsafe receiver evidence prevents external enqueue while preserving internal notification."""
 from app import demo_mvp as m,enterprise_directory as d,owner_push as push
 grant(employee,accepted_receiver_delivery=True)
 # Unverified native identity.
 with m.Session() as db:
  person=d.assignment_member(db,employee['other']);unverified={**person,'identity_evidence':'synthetic_fixture'}
 t=task_for(employee,employee['other'],title='合成未验证任务',assignee=unverified)
 review(employee,t);assert receiver_boxes(employee['other'])==[];assert len(review_notices_for(employee['other'],t['title']))==1
 # Verified identity absent from the current directory.
 with m.Session() as db:
  person=d.assignment_member(db,employee['other']);absent={**person,'id':'dt-user-'+'0'*64}
 t=task_for(employee,employee['other'],title='合成目录缺失任务',assignee=absent)
 review(employee,t);assert receiver_boxes(absent['id'])==[];assert len(inbox_messages(absent['id']))==1
 # Synthetic directory snapshot is never accepted.
 real=d.current
 def synthetic(db,*,require_fresh=True):
  """Mark a copied current directory snapshot as synthetic for the eligibility check."""
  cfg,user,cv,value=real(db,require_fresh=require_fresh);value=copy.deepcopy(value);value['synthetic']=True
  return cfg,user,cv,value
 monkeypatch.setattr(d,'current',synthetic)
 t=task_for(employee,employee['other'],title='合成目录任务')
 review(employee,t);assert receiver_boxes(employee['other'])==[];assert len(review_notices_for(employee['other'],t['title']))==1

def test_switch_off_after_enqueue_rejects_definitively(employee):
 """Verify disabling delivery permanently fails a queued notice without sending or allowing retries."""
 from app import owner_push as push
 path,p=grant(employee,accepted_receiver_delivery=True)
 t=task_for(employee,employee['other']);review(employee,t)
 boxes=receiver_boxes(employee['other']);assert len(boxes)==1
 # Eligibility is checked at send time, so disabling delivery also blocks queued work.
 p['accepted_receiver_delivery']=False;save(path,p)
 transport,calls=sender('OTHER-SYNTHETIC-USER')
 with pytest.raises(push.Rejected,match='RECEIVER_DELIVERY_DISABLED'):asyncio.run(push.dispatch_one(boxes[0][0],boxes[0][1],sender=transport))
 assert calls==[]
 failed=receiver_boxes(employee['other'])[0]
 assert failed[2]['state']=='failed' and failed[2]['blocked_code']=='RECEIVER_DELIVERY_DISABLED'
 # Even if the operator turns the switch back on, the settled item is not resent.
 p['accepted_receiver_delivery']=True;save(path,p)
 with pytest.raises(push.Rejected,match='RECEIVER_DELIVERY_DISABLED'):push.retry_failed(failed[0],failed[1])
 with pytest.raises(push.Rejected,match='ONLY_PENDING_CAN_SEND'):asyncio.run(push.dispatch_one(failed[0],failed[1],sender=transport))
 assert calls==[]
 assert receiver_boxes(employee['other'])[0][2]['state']=='failed'

def test_returned_and_non_accept_events_never_push_non_owner(employee):
 """Verify returned and unrelated events never externally push to a non-owner receiver."""
 from app import demo_mvp as m,task_events
 grant(employee,accepted_receiver_delivery=True)
 t=task_for(employee,employee['other'],title='合成退回任务')
 result=review(employee,t,decision='return',reason='请补充合成材料');assert result['status']=='returned'
 assert receiver_boxes(employee['other'])==[]
 items=inbox_messages(employee['other']);assert len(items)==1
 leader=result['reviews'][-1]['author']['name']
 assert items[0]['title']=='任务已退回补充'
 assert items[0]['message']==leader+'已退回「'+t['title']+'」，请补充后重新提交。退回说明：请补充合成材料'
 open_task=task_for(employee,employee['other'],title='合成非验收事件任务',status='open')
 with m.Session() as db:
  actor={'id':'pilot-owner','name':'合成领导','role':'leader'}
  task_events.queue(db,db.get(m.Record,open_task['id']),'assignment',actor);task_events.flush(db);db.commit()
  task_events.queue(db,db.get(m.Record,open_task['id']),'instruction',actor);task_events.flush(db);db.commit()
 assert receiver_boxes(employee['other'])==[]

def test_owner_receiver_behaviour_unchanged_with_switch_on(employee):
 """Verify enabling receiver delivery preserves owner routing and one internal inbox message."""
 from app import owner_push as push
 grant(employee,accepted_receiver_delivery=True);t=task_for(employee,employee['own'],title='合成本人任务')
 review(employee,t)
 boxes=receiver_boxes(employee['own']);assert len(boxes)==1 and boxes[0][2]['roles']==['employee'] and boxes[0][2]['event_type']=='accepted'
 assert legacy_review_notices(employee['own'])==[]
 assert len(inbox_messages(employee['own']))==1
 with push.Session() as db:
  _,_,p,_=push.eligible(db,db.get(push.Record,boxes[0][0]),for_send=False)
 assert p['recipient_user_id']==employee['pilot'].cfg['owner_user_id']

def test_policy_decoders_accept_optional_key_without_breaking_existing_files(employee):
 """Verify the optional delivery flag defaults off and enables only for a boolean true value."""
 from app import owner_push as push
 path,p=grant(employee)
 assert push.policy()[2]['enabled'] is True and push.accepted_receiver_enabled(push.policy()[2]) is False
 p['accepted_receiver_delivery']=True;save(path,p)
 decoded=push.policy()[2];assert decoded['enabled'] is True and decoded['code'] is None and push.accepted_receiver_enabled(decoded) is True
 p['accepted_receiver_delivery']='true';save(path,p)
 decoded=push.policy()[2];assert decoded['enabled'] is True and decoded['code'] is None and push.accepted_receiver_enabled(decoded) is False

def test_daily_policy_decoder_accepts_optional_key(employee):
 """Verify daily policy decoding preserves the optional boolean delivery flag semantics."""
 from app import owner_push_daily as daily,personal_auth
 from app.personal_policy import scope_hash
 cfg,ctl=personal_auth.policy();at=datetime.now(timezone.utc)
 base={'version':3,'mode':'owner_daily','enabled':True,'worker_enabled':True,'authorization_id':str(uuid4()),'owner_scope_sha256':scope_hash(cfg),'authorization_generation':ctl['generation'],'authorization_configuration_sha256':ctl['configuration_sha256'],'agent_id':123,'agent_binding_ref':'synthetic:binding','authorization_ref':'synthetic:owner-only','authorized_after':(at-timedelta(seconds=10)).isoformat(),'expires_at':None,'allowed_events':['accepted'],'daily_total_limit':10,'daily_role_limits':{'employee':5,'leader':5},'min_interval_seconds':30,'max_event_age_seconds':120}
 raw=json.dumps(base).encode();decoded=daily.decode_policy(dict(base),raw,cfg,ctl,base['owner_scope_sha256'])
 assert daily.push().accepted_receiver_enabled(decoded) is False
 with_key={**base,'accepted_receiver_delivery':True};decoded=daily.decode_policy(with_key,json.dumps(with_key).encode(),cfg,ctl,base['owner_scope_sha256'])
 assert daily.push().accepted_receiver_enabled(decoded) is True
 bad={**base,'accepted_receiver_delivery':'true'}
 decoded=daily.decode_policy(bad,json.dumps(bad).encode(),cfg,ctl,base['owner_scope_sha256'])
 assert daily.push().accepted_receiver_enabled(decoded) is False
