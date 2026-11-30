"""Single public workbench entry; fake identity only."""
import re
from test_personal_pilot import pilot

TASK='11111111-1111-4111-8111-111111111111'

def test_root_redirects_to_app(pilot):
 r=pilot.client().get('/',follow_redirects=False)
 assert r.status_code==307 and r.headers['location']=='/app/'

def test_root_redirect_keeps_query(pilot):
 c=pilot.client()
 for method in (c.get,c.head):
  for query in ('?task_id='+TASK+'&x=1',''):
   r=method('/'+query,follow_redirects=False)
   assert r.status_code==307
   assert r.headers['location']=='/app/'+query

def test_legacy_entries_redirect_with_query(pilot):
 c=pilot.client()
 for path in ('/leader','/leader/','/leader/index.html','/employee','/employee/','/employee/index.html'):
  for query in ('','?task_id='+TASK+'&x=1'):
   r=c.get(path+query,follow_redirects=False)
   assert r.status_code==307 and r.headers['location']=='/app/'+query
 r=c.head('/leader/',follow_redirects=False)
 assert r.status_code==307 and r.headers['location']=='/app/'

def test_app_index_public(pilot):
 from app import demo_mvp as m
 c=pilot.client();c.cookies.clear()
 r=c.get('/app/',follow_redirects=False)
 assert r.status_code==200 and r.content==(m.ROOT/'web/app/index.html').read_bytes()
 assert c.get('/app/?task_id='+TASK,follow_redirects=False).status_code==200

def test_legacy_files_not_served(pilot):
 c=pilot.login()[0]
 for path in ('/leader/leader.js','/leader/capture.html','/employee/employee.js','/capture/'):
  r=c.get(path,follow_redirects=False)
  assert r.status_code in (401,403,404)

def test_app_assets_served(pilot):
 from app import demo_mvp as m
 c=pilot.client();html=(m.ROOT/'web/app/index.html').read_text()
 assets=re.findall(r'(?:src|href)="(/app/assets/[^" ]+)"',html)
 assert assets
 for path in assets:
  assert c.get(path,follow_redirects=False).status_code==200
