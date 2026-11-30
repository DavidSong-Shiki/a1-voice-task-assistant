"""Test the unified public workbench entry through the personal-auth application.
The pilot fixture supplies fake identity and local built HTML and assets.
Legacy entry redirects must preserve queries and must not expose retired pages.
"""
import re
from test_personal_pilot import pilot

TASK='11111111-1111-4111-8111-111111111111'

def test_root_redirects_to_app(pilot):
 """Verify the public root redirects to the unified workbench with status 307."""
 r=pilot.client().get('/',follow_redirects=False)
 assert r.status_code==307 and r.headers['location']=='/app/'

def test_root_redirect_keeps_query(pilot):
 """Verify root GET and HEAD redirects preserve the exact task query string."""
 c=pilot.client()
 for method in (c.get,c.head):
  for query in ('?task_id='+TASK+'&x=1',''):
   # Inspect the first response so automatic redirect following cannot hide a lost query.
   r=method('/'+query,follow_redirects=False)
   assert r.status_code==307
   assert r.headers['location']=='/app/'+query

def test_legacy_entries_redirect_with_query(pilot):
 """Verify legacy workbench entry paths redirect to the unified entry and preserve queries."""
 c=pilot.client()
 for path in ('/leader','/leader/','/leader/index.html','/employee','/employee/','/employee/index.html'):
  for query in ('','?task_id='+TASK+'&x=1'):
   r=c.get(path+query,follow_redirects=False)
   assert r.status_code==307 and r.headers['location']=='/app/'+query
 r=c.head('/leader/',follow_redirects=False)
 assert r.status_code==307 and r.headers['location']=='/app/'

def test_app_index_public(pilot):
 """Verify anonymous workbench HTML matches the built index, including task-link requests."""
 from app import demo_mvp as m
 c=pilot.client();c.cookies.clear()
 r=c.get('/app/',follow_redirects=False)
 assert r.status_code==200 and r.content==(m.ROOT/'web/app/index.html').read_bytes()
 assert c.get('/app/?task_id='+TASK,follow_redirects=False).status_code==200

def test_legacy_files_not_served(pilot):
 """Verify legacy scripts and capture pages are unavailable through old routes."""
 c=pilot.login()[0]
 for path in ('/leader/leader.js','/leader/capture.html','/employee/employee.js','/capture/'):
  r=c.get(path,follow_redirects=False)
  assert r.status_code in (401,403,404)

def test_app_assets_served(pilot):
 """Verify every asset referenced by the workbench HTML is publicly retrievable."""
 from app import demo_mvp as m
 c=pilot.client();html=(m.ROOT/'web/app/index.html').read_text()
 assets=re.findall(r'(?:src|href)="(/app/assets/[^" ]+)"',html)
 assert assets
 for path in assets:
  assert c.get(path,follow_redirects=False).status_code==200
