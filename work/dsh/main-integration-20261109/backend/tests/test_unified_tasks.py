"""Check unified task list and detail projections against role-specific APIs.
The employee and personal-pilot fixtures seed isolated tasks and delegated users;
merged reads must preserve authorization, attention flags, and revision consistency."""
from uuid import uuid4
from test_employee_owner import employee
from test_personal_pilot import pilot
from test_leader_console import ok
URL='/api/v1/tasks'

def test_list_matches_snapshot_merge(employee):
 """Unified lists match authorized snapshot projections and prefer the received relationship for overlap."""
 c=employee['c'];own=employee['seed']();other=employee['seed'](employee['other'])
 snapshot=ok(c.get('/api/v1/leader/workbench-snapshot'))
 leader_id=ok(c.get('/api/v1/auth/session'))['user']['id']
 merged={v['id']:{**v,'relationship':'sent','sent_by_me':v.get('created_by',{}).get('id')==leader_id,'status':'pending_reply' if v['kind']!='execution' and v['status']=='open' else v['status']} for v in snapshot['outgoing']}
 # Received projections overwrite outgoing duplicates so self-assigned tasks appear once.
 for v in snapshot['tasks']+snapshot['requests']:
  merged[v['id']]={**v,'relationship':'received','sent_by_me':v.get('created_by',{}).get('id')==leader_id,'kind':v.get('request_kind') or 'execution','status':'pending_reply' if v.get('request_kind') and v['status']=='open' else v['status']}
 response=c.get(URL);data=ok(response);items={v['id']:v for v in data['items']}
 assert set(items)==set(merged)
 for identifier,expected in merged.items():
  for key in ('relationship','sent_by_me','kind','status'):assert items[identifier][key]==expected[key]
 assert items[own['id']]['relationship']=='received' and items[own['id']]['sent_by_me'] is True
 assert items[other['id']]['relationship']=='sent'
 assert data['total']==2 and data['complete'] is True and data['contract_version']=='tasks.v1'
 assert response.headers['cache-control']=='no-store'

def test_scope_filters(employee):
 """Active and history scopes return expected counts and invalid scopes are rejected."""
 c=employee['c'];employee['seed']();employee['seed'](employee['other'])
 assert ok(c.get(URL+'?scope=active'))['total']==2
 assert ok(c.get(URL+'?scope=history'))['total']==0
 assert 400<=c.get(URL+'?scope=bad').status_code<500

def test_detail_parity(employee):
 """Unified details match each authorized role projection and unknown identifiers return 404."""
 c=employee['c'];own=employee['seed']();other=employee['seed'](employee['other'])
 for task,role in ((own,'employee'),(other,'leader')):
  actual=ok(c.get(URL+'/'+task['id']))['item'];expected=ok(c.get('/api/v1/'+role+'/tasks/'+task['id']))
  assert actual['kind']=='execution'
  assert actual['status']=='open'
  assert actual['relationship']==('received' if role=='employee' else 'sent')
  assert actual['sent_by_me'] is True
  expected.pop('contract_version',None)
  expected.update(departure_case=None,kind='execution',status='open',relationship='received' if role=='employee' else 'sent',sent_by_me=True)
  if role=='employee':expected['attention']=[]
  assert actual==expected
 assert c.get(URL+'/'+str(uuid4())).status_code==404

def test_received_attention(employee):
 """Received tasks expose consistent overdue and due-soon flags in lists and details."""
 from datetime import datetime,timedelta,timezone
 from app import demo_mvp as m
 from app.models import Record
 from app.service import unpack
 c=employee['c'];overdue=employee['seed']();soon=employee['seed']();no_due=employee['seed']()
 # Use aware UTC timestamps so due flags compare instants rather than local clock strings.
 at=datetime.now(timezone.utc)
 with m.Session() as db:
  for task,due in ((overdue,at-timedelta(hours=1)),(soon,at+timedelta(hours=24))):
   row=db.get(Record,task['id']);value=unpack(row)
   value.update(due_at=due.isoformat(),no_due=False);m._cas(db,row,row.version,value)
  db.commit()
 items={v['id']:v for v in ok(c.get(URL))['items']}
 for task,attention in ((overdue,['overdue']),(soon,['due_soon']),(no_due,[])):
  assert items[task['id']]['relationship']=='received'
  assert items[task['id']]['attention']==attention
  assert ok(c.get(URL+'/'+task['id']))['item']['attention']==attention


def test_requires_session_and_read_only(employee):
 """Unified task reads require a session and reject collection writes."""
 c=employee['c'];assert c.post(URL,json={}).status_code in (401,403,405)
 c.cookies.clear()
 assert c.get(URL).status_code==401
 assert c.post(URL,json={}).status_code in (401,403,405)

def test_revision_change_409(employee,monkeypatch):
 """A revision change during aggregation rejects the unified task response with 409."""
 from app import leader_lifecycle as life
 original=life.visible_revision;calls=[]
 def revision(*args):
  """Inject a changed revision after the initial reads to simulate concurrent modification."""
  calls.append(1);return original(*args)+('changed' if len(calls)>2 else '')
 monkeypatch.setattr(life,'visible_revision',revision)
 response=employee['c'].get(URL)
 assert response.status_code==409 and 'TASKS_CHANGED' in response.text

def test_delegate_sees_nothing_of_owner(employee,monkeypatch):
 """A newly granted delegate cannot list or read the owner's existing task."""
 import sys
 import delegate_admin
 lab=employee['pilot'];owner_task=employee['seed']();lab.identity['user_id']='OTHER-SYNTHETIC-USER'
 monkeypatch.setattr(delegate_admin,'configure',lambda args:lab.cfg)
 monkeypatch.setattr(sys,'argv',['delegate_admin.py','grant','--state-dir','unused','--private-config','unused','--organization-id','synthetic','--owner-scope-sha256','unused','--expected-version','0','--review-ref','synthetic:isolated-test','--employee-id',employee['other']])
 delegate_admin.main()
 from test_owner_dual_push import grant as allow_notice
 allow_notice(employee)
 delegate,cfg=lab.bootstrap();response=delegate.post('/api/v1/auth/dingtalk',json={'code':'after-grant','login_nonce':cfg['login_nonce']})
 delegate.headers['X-CSRF-Token']=ok(response)['csrf_token']
 assert ok(delegate.get('/api/v1/auth/session'))['user']['access_scope']=='delegated_owner_recipient'
 assert ok(delegate.get(URL))['items']==[]
 assert delegate.get(URL+'/'+owner_task['id']).status_code==404
