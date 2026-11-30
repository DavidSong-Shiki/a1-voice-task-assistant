"""Bounded local handler timings; synthetic identity and no enterprise calls.
Profile mobile startup API handlers locally with synthetic employee identity.
The employee fixture and SQL/auth instrumentation exclude network latency and enterprise calls; nested timing spans must not be added together.
"""
import functools,json,statistics,time
from pathlib import Path
from sqlalchemy import event
from test_personal_pilot import pilot
from test_employee_owner import employee

def test_startup_read_profile(employee,monkeypatch):
 """Record five local timing samples per endpoint with zero and twenty synthetic tasks."""
 from app import personal_auth as auth
 from app.models import engine
 counts={'policy':0,'authenticate':0,'sql':0};parts={'policy':0.,'authenticate':0.}
 for name in ('policy','authenticate'):
  original=getattr(auth,name)
  # Bind each original function in defaults so loop-created wrappers do not share the last target.
  def wrapper(*args,_name=name,_original=original,**kwargs):
   """Count and time the wrapped auth function while retaining its original return or exception."""
   counts[_name]+=1;start=time.perf_counter()
   try:return _original(*args,**kwargs)
   finally:parts[_name]+=(time.perf_counter()-start)*1000
  monkeypatch.setattr(auth,name,wrapper)
 def sql(*args):
  """Count each SQL execution observed by the temporary engine listener."""
  counts['sql']+=1
 event.listen(engine,'before_cursor_execute',sql)
 endpoints=['/api/v1/auth/config','/api/v1/auth/session','/api/v1/employee/session','/api/v1/employee/tasks','/api/v1/employee/messages','/api/v1/employee/push/status','/api/v1/leader/config','/api/v1/leader/overview','/api/v1/leader/tasks','/api/v1/leader/recordings','/api/v1/leader/notifications','/api/v1/leader/push/status']
 results=[]
 try:
  for size in (0,20):
   if size:
    for _ in range(size):employee['seed']()
   for endpoint in endpoints:
    samples=[]
    for _ in range(5):
     for k in counts:counts[k]=0
     for k in parts:parts[k]=0.
     start=time.perf_counter();response=employee['c'].get(endpoint);elapsed=(time.perf_counter()-start)*1000
     assert response.status_code==200,(endpoint,response.status_code)
     samples.append({'total_ms':round(elapsed,3),'counts':dict(counts),'nested_policy_ms':round(parts['policy'],3),'authenticate_inclusive_ms':round(parts['authenticate'],3),'response_bytes':len(response.content)})
    results.append({'synthetic_task_count':size,'endpoint':endpoint,'n':5,'median_ms':round(statistics.median(x['total_ms'] for x in samples),3),'max_ms':max(x['total_ms'] for x in samples),'samples':samples})
 # Detach the SQL listener even if a timed request fails, avoiding cross-test instrumentation.
 finally:event.remove(engine,'before_cursor_execute',sql)
 output=Path(__file__).resolve().parents[5]/'outputs/backend/mobile-startup-20261103/server-profile.json'
 output.parent.mkdir(parents=True,exist_ok=True)
 output.write_text(json.dumps({'evidence_kind':'local_TestClient_handler_timing_synthetic_identity_roster','baseline_source_sha256':'7c4d9ecb970cce7a017b968e488959cc73196ed546f88300dc80c3f1434417fa','network_RTT_included':False,'DingTalk_SDK_or_auth_provider_included':False,'real_enterprise_calls':0,'note':'policy time is nested inside authenticate; do not sum overlapping spans. First sample not discarded. Small sample; not production latency.','results':results},indent=2)+'\n')
