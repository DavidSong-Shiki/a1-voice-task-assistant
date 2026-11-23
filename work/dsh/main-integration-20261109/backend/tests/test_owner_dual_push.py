"""Owner-only notification pilot; every provider request uses MockTransport."""
import asyncio,json,threading
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import httpx,pytest
from sqlalchemy import select
from test_personal_pilot import pilot
from test_employee_owner import employee,body
from test_employee_lifecycle_events import assignment,outboxes
from test_leader_console import ok
E='/api/v1/employee';L='/api/v1/leader'

def grant(employee,**extra):
 from app import personal_auth
 from app.personal_policy import scope_hash
 _,ctl=personal_auth.policy();at=datetime.now(timezone.utc)
 p={'version':2,'enabled':True,'worker_enabled':True,'grant_id':str(uuid4()),'owner_scope_sha256':scope_hash(employee['pilot'].cfg),'authorization_generation':ctl['generation'],'authorization_configuration_sha256':ctl['configuration_sha256'],'agent_id':123,'agent_binding_ref':'synthetic:binding','authorization_ref':'synthetic:owner-only','authorized_after':(at-timedelta(seconds=1)).isoformat(),'expires_at':(at+timedelta(minutes=15)).isoformat(),'allowed_events':['assignment','instruction','returned','accepted','submitted','progress'],'max_attempts':2,'per_role_limit':{'employee':1,'leader':1},'min_interval_seconds':30,'max_event_age_seconds':120,**extra}
 path=employee['pilot'].state/'config/owner-push-policy.json';save(path,p)
 from app import owner_push as push
 push.approve_grant();return path,p
def save(path,p):path.write_text(json.dumps(p));path.chmod(0o600)
def clock(monkeypatch):
 from app import owner_push as push
 class Clock:
  offset=0
  @classmethod
  def now(cls,tz=None):return datetime.now(tz)+timedelta(seconds=cls.offset)
  fromisoformat=staticmethod(datetime.fromisoformat)
 monkeypatch.setattr(push,'datetime',Clock);return Clock
def box(role):return next(v for v in outboxes() if v[2]['roles']==[role] and v[2]['state']=='pending')
def latest(identifier):return next(v for v in outboxes() if v[0]==identifier)
def adapter(employee,*,timeout=False,on_token=None):
 from app import owner_push as push
 calls=[]
 def wire(req):
  calls.append(req)
  if req.url.path.endswith('/accessToken'):
   if on_token:on_token()
   return httpx.Response(200,json={'accessToken':'SYNTHETIC-TOKEN'})
  assert req.headers['content-type'].startswith('application/json') and req.url.params['access_token']=='SYNTHETIC-TOKEN'
  d=json.loads(req.content);assert 'access_token' not in d and type(d['agent_id']) is int
  if req.url.path.endswith('/getsendresult'):
   assert type(d['task_id']) is int
   return httpx.Response(200,json={'errcode':0,'send_result':{'read_user_id_list':[employee['pilot'].cfg['owner_user_id']]}})
  assert d['userid_list']==employee['pilot'].cfg['owner_user_id'] and d['to_all_user'] is False and d['enable_id_trans'] is False and 'dept_id_list' not in d
  assert d['msg']['msgtype']=='action_card' and '合成本人' not in req.content.decode()
  if timeout:raise httpx.ReadTimeout('synthetic response lost')
  return httpx.Response(200,json={'errcode':0,'task_id':700+sum(x.url.path.endswith('/asyncsend_v2') for x in calls)})
 return push.DingTalkNotice(transport=httpx.MockTransport(wire)),calls

def test_two_roles_json_privacy_exact_query_and_event_dedup(employee,monkeypatch):
 from app import owner_push as push,personal_auth
 from app.models import Session,Record
 c=employee['c'];grant(employee);clk=clock(monkeypatch);t=assignment(employee);sender,calls=adapter(employee)
 s=ok(c.get(E+'/session'));assert s['external_notifications_enabled'] is True and s['notification_scope']=='verified_owner_only' and s['other_employee_delivery_enabled'] is False
 b=box('employee');r=asyncio.run(push.dispatch_one(b[0],b[1],sender=sender));assert r['state']=='accepted' and r['delivery_state']=='unverified'
 request=next(x for x in calls if x.url.path.endswith('/asyncsend_v2'));assert json.loads(request.content)['msg']['action_card']['single_url'].endswith('/employee/?task_id='+t['id'])
 current=latest(b[0]);assert asyncio.run(push.query_one(current[0],current[1],sender=sender))['delivery_state']=='platform_reported_read'
 with Session() as db:
  push.enqueue(db,db.get(Record,current[2]['event_id']),['employee'],employee['own'],personal_auth.policy()[1]);db.commit()
 assert len(outboxes())==1
 t=ok(c.post(E+'/tasks/'+t['id']+'/ack',json={'idempotency_key':uuid4().hex,'version':t['version']}))
 t=ok(c.post(E+'/tasks/'+t['id']+'/progress',json=body(t,submit_for_acceptance=True,artifact='合成成果')))
 leader=next(v for v in outboxes() if v[2].get('event_type')=='submitted');clk.offset=31
 assert asyncio.run(push.dispatch_one(leader[0],leader[1],sender=sender))['state']=='accepted'
 sent=[json.loads(x.content) for x in calls if x.url.path.endswith('/asyncsend_v2')];assert len(sent)==2 and sent[-1]['msg']['action_card']['single_url'].endswith('/leader/?task_id='+t['id'])
 s=ok(c.get(L+'/push/status'));assert s['contract_version']=='owner-push.v2' and s['other_employee_delivery_enabled'] is False and s['owner_employee_push_enabled'] is True

def test_default_off_whitelist_history_role_and_foreign_task_no_redirect(employee,monkeypatch):
 from app import owner_push as push,demo_mvp as m,task_events
 from app.models import Session,Record
 from app.service import unpack
 (employee['pilot'].state/'config/owner-push-policy.json').unlink(missing_ok=True)
 sender,calls=adapter(employee);t=assignment(employee);b=box('employee')
 with pytest.raises(push.Rejected,match='NOT_CONFIGURED'):asyncio.run(push.dispatch_one(b[0],b[1],sender=sender))
 path,p=grant(employee,allowed_events=['submitted'])
 with pytest.raises(push.Rejected,match='EVENT_NOT_APPROVED'):asyncio.run(push.dispatch_one(b[0],b[1],sender=sender))
 p['allowed_events']=['assignment'];p['authorized_after']=datetime.now(timezone.utc).isoformat();save(path,p)
 with pytest.raises(push.Rejected,match='EVENT_BEFORE_APPROVAL'):asyncio.run(push.dispatch_one(b[0],b[1],sender=sender))
 path,p=grant(employee,allowed_events=['assignment']);t=assignment(employee);b=next(v for v in outboxes() if v[2]['task_id']==t['id'] and v[2]['roles']==['employee']);clk=clock(monkeypatch);clk.offset=130
 with pytest.raises(push.Rejected,match='EVENT_EXPIRED'):asyncio.run(push.dispatch_one(b[0],b[1],sender=sender))
 clk.offset=0
 with Session() as db:
  row=db.get(Record,b[0]);v=unpack(row);v['roles']=['leader'];m._cas(db,row,row.version,v);db.commit()
 current=latest(b[0])
 with pytest.raises(push.Rejected,match='EVENT_SCOPE'):asyncio.run(push.dispatch_one(current[0],current[1],sender=sender))
 with Session() as db:
  row=db.get(Record,b[0]);v=unpack(row);v['roles']=['employee'];m._cas(db,row,row.version,v)
  task=db.get(Record,t['id']);v=unpack(task);v['assignee']['id']=employee['other'];m._cas(db,task,task.version,v);db.commit()
 current=latest(b[0])
 with pytest.raises(push.Rejected,match='TASK_NOT_ASSIGNED_TO_OWNER'):asyncio.run(push.dispatch_one(current[0],current[1],sender=sender))
 foreign=employee['seed'](employee['other']);count=len(outboxes())
 with Session() as db:
  task_events.queue(db,db.get(Record,foreign['id']),'assignment',{'id':'pilot-owner','role':'leader','name':'合成领导'});task_events.flush(db);db.commit()
 assert len(outboxes())==count and not calls

def test_persistent_quota_interval_toggle_and_edit_cannot_reset_spend(employee,monkeypatch):
 from app import owner_push as push
 c=employee['c'];path,p=grant(employee);clk=clock(monkeypatch);t=assignment(employee);sender,calls=adapter(employee)
 b=box('employee');asyncio.run(push.dispatch_one(b[0],b[1],sender=sender))
 t=ok(c.post(E+'/tasks/'+t['id']+'/ack',json={'idempotency_key':uuid4().hex,'version':t['version']}));t=ok(c.post(E+'/tasks/'+t['id']+'/progress',json=body(t,progress_percent=10)))
 b=next(v for v in outboxes() if v[2].get('event_type')=='progress')
 with pytest.raises(push.Rejected,match='INTERVAL'):asyncio.run(push.dispatch_one(b[0],b[1],sender=sender))
 clk.offset=31;asyncio.run(push.dispatch_one(b[0],b[1],sender=sender))
 ok(c.post(E+'/tasks/'+t['id']+'/progress',json=body(t,progress_percent=20)));new=next(v for v in outboxes() if v[2].get('event_type')=='progress' and v[0]!=b[0])
 p['enabled']=False;save(path,p);p['enabled']=True;save(path,p);clk.offset=62
 with pytest.raises(push.Rejected,match='LIMIT'):asyncio.run(push.dispatch_one(new[0],new[1],sender=sender))
 p['max_attempts']=4;save(path,p)
 with pytest.raises(push.Rejected,match='GRANT_SETTINGS_CHANGED'):asyncio.run(push.dispatch_one(new[0],new[1],sender=sender))
 assert sum(x.url.path.endswith('/asyncsend_v2') for x in calls)==2

def test_unknown_restart_and_single_sender_never_resend(employee):
 from app import owner_push as push,owner_push_worker as worker,demo_mvp as m
 from app.owner_push_lock import sender_lock
 from app.models import Session,Record
 from app.service import unpack
 grant(employee);assignment(employee);b=box('employee');sender,calls=adapter(employee,timeout=True)
 assert asyncio.run(push.dispatch_one(b[0],b[1],sender=sender))['state']=='unknown';current=latest(b[0])
 for fn in (lambda:push.retry_failed(current[0],current[1]),lambda:asyncio.run(push.dispatch_one(current[0],current[1],sender=sender)),lambda:asyncio.run(push.query_one(current[0],current[1],sender=sender))):
  with pytest.raises(push.Rejected):fn()
 asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))
 with sender_lock():
  with pytest.raises(push.Rejected,match='SENDER_ALREADY_RUNNING'):asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))
 grant(employee);assignment(employee);interrupted=box('employee')
 class ProcessExit(BaseException):pass
 class InterruptedSender:
  async def send(self,cfg,p,event,guard):guard();raise ProcessExit()
 with pytest.raises(ProcessExit):asyncio.run(push.dispatch_one(interrupted[0],interrupted[1],sender=InterruptedSender()))
 assert latest(interrupted[0])[2]['state']=='sending'
 asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))
 assert latest(interrupted[0])[2]['state']=='unknown' and latest(interrupted[0])[2]['blocked_code']=='SENDER_INTERRUPTED_NO_RETRY'

 assert sum(x.url.path.endswith('/asyncsend_v2') for x in calls)==1

def test_worker_dispatch_query_and_disable(employee):
 from app import owner_push_worker as worker
 c=employee['c'];path,p=grant(employee);assignment(employee);sender,calls=adapter(employee)
 asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))
 assert sum(x.url.path.endswith('/asyncsend_v2') for x in calls)==1 and sum(x.url.path.endswith('/getsendresult') for x in calls)==1
 assert ok(c.get(E+'/push/receipts'))['items'][0]['delivery_state']=='platform_reported_read'
 p['enabled']=False;save(path,p)
 assert asyncio.run(worker.run(threading.Event(),sender=sender,max_ticks=1))['state']=='disabled'
 assert ok(c.get(E+'/push/status'))['worker']['state']=='disabled'
 from app.personal_backup import validate_personal_state
 validate_personal_state(employee['pilot'].state,private_config=employee['pilot'].private_config)

def test_switch_revoked_during_token_prevents_message_post(employee):
 from app import owner_push as push
 path,p=grant(employee);assignment(employee);b=box('employee')
 def revoke():p['enabled']=False;save(path,p)
 sender,calls=adapter(employee,on_token=revoke)
 assert asyncio.run(push.dispatch_one(b[0],b[1],sender=sender))['state']=='failed'
 assert len(calls)==1 and calls[0].url.path.endswith('/accessToken')


def test_all_event_previews_use_visible_headings_and_role_bound_links(employee):
 from app import owner_push as push
 cfg=employee['pilot'].cfg
 for kind,role in push.EVENT_ROLES.items():
  if kind=='member_departed':continue
  identifier=str(uuid4());event={'type':kind,'recipient_role':role,'task_id':identifier,'title':'PRIVATE-EVENT-TITLE','task_title':'合成任务名','message':'PRIVATE-NAME-TRANSCRIPT'}
  payload=push.wire_payload(cfg,{'agent_id':123},event);raw=json.dumps(payload)
  card=payload['msg']['action_card']
  expected=(f'## {push.BRIEF[kind]}\n\n领导已确认「合成任务名」完成，任务已正式结束。可在 A1 中归档。'
            if kind=='accepted' else f'## {push.BRIEF[kind]}\n\n任务：合成任务名')
  assert card['markdown'].split('\n\n[遇到问题？点此反馈](', 1)[0]==expected
  assert card['single_title']=='查看任务'
  assert 'PRIVATE' not in raw and payload['msg']['action_card']['single_url'].endswith('/'+role+'/?task_id='+identifier)
  assert payload['userid_list']==cfg['owner_user_id'] and payload['to_all_user'] is False

def test_member_departed_card_preview(employee):
 from app import owner_push as push
 cfg=employee['pilot'].cfg;identifier=str(uuid4())
 assert push.EVENT_ROLES['member_departed']=='leader'
 event={'type':'member_departed','recipient_role':'leader','task_id':identifier,
        'title':'PRIVATE-EVENT-TITLE','message':'PRIVATE-NAME-TRANSCRIPT','task_title':'合成任务名',
        'departed_member_name':'合成同事','departed_date':'2026-11-23','task_status':'待验收','deadline':'11-24 18:00'}
 expected=('## 员工离职待处理\n\n合成同事 已于 '+r'2026\-11\-23'+
           ' 确认离职。你下派的「合成任务名」尚未完成（待验收，截止 '+r'11\-24 18\:00'+
           '）。请在任务详情里选择【结束并归档】或【换人继续】。')
 for fields in ({}, {'departed_member_name':None,'departed_date':None,'task_status':None,'deadline':None},
                {'departed_member_name':'','departed_date':'','task_status':'','deadline':''},
                {'departed_member_name':' \n ','departed_date':' \n ','task_status':' \n ','deadline':' \n '},
                {'departed_member_name':'合成*[同事]'}):
  preview={**event,**fields}
  payload=push.wire_payload(cfg,{'agent_id':123},preview);raw=json.dumps(payload)
  card=payload['msg']['action_card']
  if not fields:assert card['markdown'].split('\n\n[遇到问题？点此反馈](', 1)[0]==expected
  elif fields['departed_member_name']=='合成*[同事]':
   assert card['markdown'].split('\n\n[遇到问题？点此反馈](', 1)[0]==expected.replace('合成同事',r'合成\*\[同事\]')
  else:
   assert '任务名称暂不可用' not in card['markdown'] and '该同事已确认离职' in card['markdown']
   assert '已于' not in card['markdown'] and '未设截止时间' in card['markdown']
  assert card['single_title']=='查看任务'
  assert 'PRIVATE' not in raw and payload['msg']['action_card']['single_url'].endswith('/app/?task_id='+identifier)
  assert payload['userid_list']==cfg['owner_user_id'] and payload['to_all_user'] is False
 missing={key:value for key,value in event.items() if key not in ('departed_member_name','departed_date','task_status','deadline')}
 assert push.wire_payload(cfg,{'agent_id':123},missing)==push.wire_payload(cfg,{'agent_id':123},{**event,'departed_member_name':None,'departed_date':None,'task_status':None,'deadline':None})

def test_card_task_name_escapes_markup_and_handles_missing_and_long_values():
 from app.owner_push import card_task_name
 value='\n# 标题 ![图](https://example.invalid) <img> &\u202e'
 safe=card_task_name(value)
 assert safe.startswith(r'\# 标题 \!\[图\]\(https\:')
 assert '&lt;img&gt; &amp;' in safe and '\n' not in safe and '\u202e' not in safe
 assert card_task_name(None)==card_task_name(' \n ')=='任务名称暂不可用'
 assert card_task_name('长'*120)=='长'*99+'…'

def test_grant_missing_never_reinitializes_and_backup_keeps_spent(employee,tmp_path):
 import sqlite3
 from app import owner_push as push
 from app.models import Session,Record
 from app.personal_backup import backup_personal,validate_backup_personal,restore_personal
 c=employee['c'];path,p=grant(employee);t=assignment(employee);b=box('employee');sender,calls=adapter(employee)
 asyncio.run(push.dispatch_one(b[0],b[1],sender=sender))
 pilot=employee['pilot'];backup=tmp_path/'backup';restored=tmp_path/'restored'
 backup_personal(pilot.state,backup,private_config=pilot.private_config);validate_backup_personal(backup,private_config=pilot.private_config);restore_personal(backup,restored,private_config=pilot.private_config)
 with sqlite3.connect(restored/'data/trial.sqlite3') as db:
  data=[json.loads(r[0]) for r in db.execute("SELECT data FROM records WHERE kind='mvp_notice'")]
  assert next(v for v in data if v.get('owner_push_grant') and v['grant_id']==p['grant_id'])['used_total']==1
 assert not (restored/'config/owner-push-policy.json').exists()
 with Session() as db:
  row,_=push.grant_record(db,push.policy()[2]);db.delete(row);db.commit()
 with pytest.raises(push.Rejected,match='GRANT_LEDGER_MISSING'):push.approve_grant()
 t=ok(c.post(E+'/tasks/'+t['id']+'/ack',json={'idempotency_key':uuid4().hex,'version':t['version']}))
 ok(c.post(E+'/tasks/'+t['id']+'/progress',json=body(t,progress_percent=10)));new=next(v for v in outboxes() if v[2].get('event_type')=='progress')
 with pytest.raises(push.Rejected,match='GRANT_LEDGER_MISSING'):asyncio.run(push.dispatch_one(new[0],new[1],sender=sender))
 assert sum(x.url.path.endswith('/asyncsend_v2') for x in calls)==1


def test_malformed_token_is_known_no_message_failure(employee):
 from app import owner_push as push
 grant(employee);assignment(employee);b=box('employee');calls=[]
 def malformed(req):calls.append(req);return httpx.Response(200,json=[])
 sender=push.DingTalkNotice(transport=httpx.MockTransport(malformed))
 assert asyncio.run(push.dispatch_one(b[0],b[1],sender=sender))['state']=='failed'
 assert len(calls)==1 and calls[0].url.path.endswith('/accessToken')
 assert latest(b[0])[2]['blocked_code']=='TOKEN_UNAVAILABLE_BEFORE_SEND'

def test_worker_stop_before_message_and_failed_state_are_truthful(employee,monkeypatch):
 from app import owner_push_worker as worker
 c=employee['c'];grant(employee);assignment(employee);stop=threading.Event()
 sender,calls=adapter(employee,on_token=stop.set)
 asyncio.run(worker.run(stop,sender=sender))
 assert len(calls)==1 and calls[0].url.path.endswith('/accessToken')
 item=ok(c.get(E+'/push/receipts'))['items'][0]
 assert item['state']=='failed' and item['blocked_code']=='OPERATOR_STOPPED_BEFORE_SEND'
 async def broken(*args,**kwargs):raise RuntimeError('synthetic worker failure')
 monkeypatch.setattr(worker,'tick',broken)
 with pytest.raises(RuntimeError):asyncio.run(worker.run(threading.Event(),sender=sender))
 status=ok(c.get(E+'/push/status'))['worker']
 assert status['state']=='failed' and status['code']=='WORKER_FAILED_NO_RETRY'

def test_invalid_grant_id_fails_closed(employee):
 from app import owner_push as push
 path,p=grant(employee);p['grant_id']=123;save(path,p)
 assert push.policy()[2]['enabled'] is False
