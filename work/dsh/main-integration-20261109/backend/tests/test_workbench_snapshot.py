"""Synthetic-only aggregate read parity and fail-closed checks."""
from test_employee_owner import employee
from test_personal_pilot import pilot
from test_leader_console import ok

URL='/api/v1/leader/workbench-snapshot'

def test_snapshot_matches_authorized_lists(employee):
 c=employee['c'];employee['seed']();employee['seed'](employee['other'])
 data=ok(c.get(URL))
 assert data['complete'] is True and data['contract_version']=='workbench.snapshot.v1'
 assert data['outgoing']==ok(c.get('/api/v1/leader/tasks?page_size=100'))['items']
 assert data['tasks']==ok(c.get('/api/v1/employee/tasks'))['items']
 assert data['requests']==ok(c.get('/api/v1/employee/requests'))['items']
 assert data['totals']=={'outgoing':2,'tasks':1,'requests':0}
 assert c.get(URL).headers['cache-control']=='no-store'

def test_snapshot_rejects_revision_change(employee,monkeypatch):
 from app import leader_lifecycle as life
 original=life.visible_revision;calls=[]
 def revision(*args):
  calls.append(1);return original(*args)+('changed' if len(calls)>2 else '')
 monkeypatch.setattr(life,'visible_revision',revision)
 assert employee['c'].get(URL).status_code==409

def test_snapshot_requires_session_and_is_read_only(employee):
 c=employee['c'];c.cookies.clear()
 assert c.get(URL).status_code==401
 assert c.post(URL,json={}).status_code in (401,403,405)

def test_snapshot_does_not_skip_owner_guard(employee,monkeypatch):
 from app import leader_lifecycle as life
 from app import demo_mvp as m
 original=life.review_fence
 def fence(*args):
  expected,guard=original(*args)
  def reject():m.fail('AUTH_REQUIRED',401)
  return expected,reject
 monkeypatch.setattr(life,'review_fence',fence)
 assert employee['c'].get(URL).status_code==401
