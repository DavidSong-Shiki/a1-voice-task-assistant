"""Test enterprise directory synchronization and owner-facing directory APIs.
Reader supplies a synthetic tree and paginated members; pilot supplies an HTTPS
owner session and isolated state, and MockTransport replaces provider HTTP.
Only complete, current, scope-bound snapshots may authorize new assignments;
failed or reviewed syncs must preserve prior history and snapshot integrity.
"""
import asyncio,copy,json
from uuid import uuid4
from datetime import datetime,timedelta,timezone
import pytest
from test_personal_pilot import pilot
from test_leader_console import ok
L='/api/v1/leader'

class Reader:
 """Provide a paginated synthetic directory with optional failures, removals and a read hook."""
 evidence_kind='synthetic_fixture'
 # Set the organization and failure controls and initialize observed page requests.
 def __init__(self,corp,*,fail=False,remove=None,hook=None):self.organization_id=corp;self.fail=fail;self.remove=remove or set();self.hook=hook;self.pages=[]
 async def children(self,parent):
  """Invoke the one-time competing-change hook and return copied child departments."""
  if self.hook:
   fn=self.hook;self.hook=None;fn()
  tree={'1':[{'dept_id':2,'parent_id':1,'name':'合成安装部'},{'dept_id':4,'parent_id':1,'name':'合成空部门'}],'2':[{'dept_id':3,'parent_id':2,'name':'合成安装子部门'}]}
  return copy.deepcopy(tree.get(parent,[]))
 async def members(self,department,cursor):
  """Return one synthetic member per page, applying configured removals or permission failure."""
  from app.directory_provider import DirectoryError
  self.pages.append((department,cursor))
  if self.fail and department=='3':raise DirectoryError('DIRECTORY_PERMISSION_UNAVAILABLE')
  a={'userid':'synthetic-u1','name':'合成员工甲','dept_id_list':[2,3],'active':True,'mobile':'MUST-NOT-PERSIST','email':'MUST-NOT-PERSIST'}
  b={'userid':'synthetic-u2','name':'合成员工乙','dept_id_list':[3],'active':False}
  values=([a] if department=='2' else [a,b] if department=='3' else [])
  values=[v for v in values if v['userid'] not in self.remove]
  return {'list':values[cursor:cursor+1],'has_more':cursor+1<len(values),'next_cursor':cursor+1 if cursor+1<len(values) else None}

def grant(pilot,**kw):
 """Authorize a synthetic full-directory read with optional policy overrides."""
 from app.enterprise_directory import authorize_all
 return authorize_all(authorization_ref='synthetic:enterprise-all-user-approved',synthetic=True,**kw)
def sync(pilot,**kw):
 """Run synchronization with a synthetic reader and return the result and observed reader."""
 from app.enterprise_directory import sync as run
 reader=Reader(pilot.cfg['organization_id'],**kw);result=asyncio.run(run(reader));return result,reader

def test_complete_tree_multi_membership_and_versioned_pagination(pilot):
 """Publish complete membership and revision-bound pages without persisting private contact fields."""
 grant(pilot);result,reader=sync(pilot);c=pilot.login()[0]
 assert result['counts']=={'employees':2,'departments':3,'memberships':3}
 assert ('3',0) in reader.pages and ('3',1) in reader.pages
 tree=ok(c.get(L+'/departments'));by_name={v['name']:v for v in tree['items']}
 assert by_name['合成安装部']['direct_employee_count']==1 and by_name['合成安装部']['subtree_employee_count']==2
 assert by_name['合成空部门']['subtree_employee_count']==0
 first=ok(c.get(L+'/employees',params={'page_size':1}));assert first['total']==2 and first['has_more']
 rev={k:first[k] for k in ('roster_revision','authorization_revision')}
 second=ok(c.get(L+'/employees',params={**rev,'page_size':1,'page':2}));assert first['items'][0]['id']!=second['items'][0]['id']
 all_people=ok(c.get(L+'/employees'));multi=next(v for v in all_people['items'] if v['name']=='合成员工甲');assert len(multi['departments'])==2
 # The minimum endpoint does not request activation/HR fields or infer them.
 inactive=next(v for v in all_people['items'] if v['name']=='合成员工乙');assert inactive['account_activated'] is None and inactive['assignable']
 child=by_name['合成安装子部门']['id'];parent=by_name['合成安装部']['id']
 assert ok(c.get(L+'/employees',params={'department_id':child}))['total']==2
 assert ok(c.get(L+'/employees',params={'department_id':parent,'include_descendants':'false'}))['total']==1
 assert ok(c.get(L+'/employees',params={'department_id':parent}))['total']==2
 assert ok(c.get(L+'/employees',params={'q':'员工甲'}))['total']==1
 assert ok(c.get(L+'/employees',params={'q':'不存在'}))['total']==0
 assert c.get(L+'/employees',params={'roster_revision':first['roster_revision']}).status_code==422
 assert c.get(L+'/employees',params={'department_id':'fake'}).status_code==422
 import os
 from pathlib import Path
 if os.environ.get('A1_DIRECTORY_DTO_OUTPUT'):
  dto={'evidence_kind':'synthetic_https_asgi','status':ok(c.get(L+'/directory/status')),'departments':tree,'employees_page1':first,'employees_page2':second,'multi_department_employee_detail':ok(c.get(L+'/employees/'+multi['id']))}
  Path(os.environ['A1_DIRECTORY_DTO_OUTPUT']).write_text(json.dumps(dto,ensure_ascii=False,indent=2)+'\n')
 from app.models import Session,Record
 from sqlalchemy import select
 with Session() as db:
  raw=''.join(r.data for r in db.scalars(select(Record).where(Record.kind.like('leader_directory_%'))))
  assert 'MUST-NOT-PERSIST' not in raw

def test_failure_retains_previous_complete_snapshot_but_blocks_assignment(pilot):
 """Retain the last complete snapshot on read failure and block assignment until recovery."""
 from app.directory_provider import DirectoryError
 from app.enterprise_directory import current
 from app.models import Session
 grant(pilot);first,_=sync(pilot)
 with pytest.raises(DirectoryError,match='PERMISSION_UNAVAILABLE'):sync(pilot,fail=True)
 with Session() as db:
  _,_,_,old=current(db,require_fresh=False);assert old['roster_revision']==first['roster_revision']
 c=pilot.login()[0];state=ok(c.get(L+'/directory/status'));assert state['state']=='permission_unavailable' and state['counts']['employees']==2
 assert c.get(L+'/employees').status_code==503
 recovered,_=sync(pilot);assert recovered['roster_revision']!=first['roster_revision']

def test_large_drop_stages_review_and_disappearance_never_deletes_history(pilot):
 """Require review for missing employees and preserve their pending-verification history."""
 from app.enterprise_directory import approve_staged,current
 from app.models import Session
 grant(pilot);first,_=sync(pilot);candidate,_=sync(pilot,remove={'synthetic-u2'})
 assert candidate['state']=='review_required' and candidate['active_roster_unchanged']
 with Session() as db:
  _,_,_,old=current(db,require_fresh=False);assert old['roster_revision']==first['roster_revision']
 # Review activates the reduced roster while retaining missing identities for audit.
 activated=approve_staged(candidate['sync_id'],review_ref='synthetic:inspected-one-missing');assert activated['counts']['employees']==1
 with Session() as db:
  _,_,_,now=current(db);missing=[v for v in now['payload']['employees'].values() if v['availability']=='pending_verification'];assert len(missing)==1
 c=pilot.login()[0];assert ok(c.get(L+'/employees'))['total']==1 and c.get(L+'/employees/'+missing[0]['id']).status_code==404

def test_authorization_change_during_read_never_activates_old_attempt(pilot):
 """Reject a sync whose authorization changes while reading the tree."""
 from app.directory_provider import DirectoryError
 grant(pilot);first,_=sync(pilot)
 with pytest.raises(DirectoryError,match='AUTHORIZATION_CHANGED'):
  sync(pilot,hook=lambda:grant(pilot,enabled=False))
 c=pilot.login()[0];assert c.get(L+'/employees').status_code==503
 assert ok(c.get(L+'/directory/status'))['authorization_revision']==2

def test_revision_or_authorization_changes_invalidate_old_pages(pilot):
 """Reject page requests carrying obsolete roster or authorization revisions."""
 grant(pilot);sync(pilot);c=pilot.login()[0];first=ok(c.get(L+'/employees'));old={k:first[k] for k in ('roster_revision','authorization_revision')}
 sync(pilot);assert c.get(L+'/employees',params=old).status_code==409
 current=ok(c.get(L+'/employees'));grant(pilot)
 assert c.get(L+'/employees',params={k:current[k] for k in old}).status_code==409

def test_scope_mismatch_and_cursor_loop_do_not_publish(pilot):
 """Reject foreign organization readers and looping pagination without publishing a roster."""
 from app.enterprise_directory import sync as run
 from app.directory_provider import DirectoryError
 grant(pilot);wrong=Reader('OTHER-CORP')
 with pytest.raises(DirectoryError,match='SCOPE_MISMATCH'):asyncio.run(run(wrong))
 class Loop(Reader):
  """Supply a repeating cursor to exercise pagination loop rejection."""
  # Return an unfinished empty page whose next cursor repeats the input cursor.
  async def members(self,department,cursor):return {'list':[],'has_more':True,'next_cursor':cursor}
 with pytest.raises(DirectoryError,match='CURSOR_LOOP'):asyncio.run(run(Loop(pilot.cfg['organization_id'])))
 c=pilot.login()[0];assert c.get(L+'/employees').status_code==503

def test_employee_detail_never_crosses_owner_or_auto_maps_old_names(pilot):
 """Show only owned identity-bound active tasks and require explicit legacy mapping."""
 from app import demo_mvp as m
 from app.personal_auth import user
 from app.models import Session
 grant(pilot);sync(pilot);c=pilot.login()[0];employee=ok(c.get(L+'/employees'))['items'][0];actor=user(pilot.cfg)
 with Session() as db:
  assignee={**employee,'identity_organization_id':pilot.cfg['organization_id']}
  for owner,status,identity in [('pilot-owner','open',True),('other-leader','open',True),('pilot-owner','completed',True),('pilot-owner','awaiting_acceptance',False)]:
   m._new(db,'task',{'created_by':{'id':owner,'name':'合成领导'},'assignee':assignee if identity else {'id':employee['id'],'name':employee['name'],'department':'合成部门'},'title':'合成有权任务','status':status,'input_id':None,'due_at':None,'no_due':True,'progress':[],'action_id':str(uuid4())})
  db.commit()
 detail=ok(c.get(L+'/employees/'+employee['id']));assert detail['tasks']['total']==1
 assert ok(c.get(L+'/directory/legacy-links'))['items'][0]['mapping_state']=='explicit_confirmation_required'
 assert ok(c.get(L+'/directory/status'))['legacy_links']['pending_mapping_count']==1
 assert pilot.client().get(L+'/employees').status_code==401
 assert c.get(L+'/employees/dt-user-'+'0'*64).status_code==404

def test_stale_snapshot_stops_new_assignment(pilot):
 """Expose an expired snapshot as stale and deny employee listing for assignment."""
 from app.models import Session,Record
 from app.service import unpack
 from app import demo_mvp as m
 from app.enterprise_directory import row_control
 grant(pilot);sync(pilot);c=pilot.login()[0]
 with Session() as db:
  ctl=unpack(row_control(db));row=db.get(Record,ctl['current_snapshot_id']);value=unpack(row);value['expires_at']=(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat();m._cas(db,row,row.version,value);db.commit()
 assert ok(c.get(L+'/directory/status'))['state']=='stale' and c.get(L+'/employees').status_code==503

def test_formal_manual_assignment_uses_stable_id_all_departments_and_frozen_revision(pilot):
 """Bind manual assignment to stable identity and reject drafts tied to an older roster."""
 grant(pilot);sync(pilot);c=pilot.login()[0]
 employee=next(p for p in ok(c.get(L+'/employees'))['items'] if len(p['departments'])==2)
 draft=ok(pilot.draft(c,text='请合成安装子部门合成员工甲完成合成检查，不设截止时间。')[0])
 assert draft['directory_binding']['roster_revision']
 body={'idempotency_key':uuid4().hex,'version':draft['version'],'manual_text_usable':True,'actions':[{'action_id':draft['actions'][0]['action_id'],'category':'execution','title':'合成明确任务','assignee_id':employee['id'],'no_due':True,'notify':False}]}
 result=ok(c.post('/api/v1/demo-mvp/inputs/'+draft['id']+'/confirm',json=body));resource=result['results'][0]['resource_id']
 detail=ok(c.get(L+'/employees/'+employee['id']));assert detail['tasks']['items'][0]['id']==resource
 assert len(detail['tasks']['items'][0]['assignee']['departments'])==2
 old_draft=ok(pilot.draft(c,text='请合成安装部合成员工甲完成另一合成检查，不设截止时间。')[0]);sync(pilot)
 body.update(idempotency_key=uuid4().hex,version=old_draft['version']);body['actions'][0]['action_id']=old_draft['actions'][0]['action_id']
 assert c.post('/api/v1/demo-mvp/inputs/'+old_draft['id']+'/confirm',json=body).status_code==409
 assert ok(c.get(L+'/employees/'+employee['id']))['tasks']['total']==1

def test_personal_backup_directory_round_trip_and_scope_corruption_rejected(pilot,tmp_path):
 """Restore directory memberships without sessions and reject corrupted owner scope."""
 from app.personal_backup import backup_personal,restore_personal,validate_backup_personal
 from tools.state_cli import backup,StateError,ro_db
 from contextlib import closing
 from app.models import Session,Record
 from app.enterprise_directory import row_control
 from app.service import unpack
 from app import demo_mvp as m
 grant(pilot);sync(pilot)
 with pytest.raises(StateError,match='UNKNOWN_RECORD_KIND'):backup(pilot.state,tmp_path/'trial-reject')
 path=tmp_path/'directory-backup';backup_personal(pilot.state,path,private_config=pilot.private_config)
 _,meta=validate_backup_personal(path,private_config=pilot.private_config);assert meta['counts']['leader_directory_snapshot']==1
 target=tmp_path/'restored';restore_personal(path,target,private_config=pilot.private_config)
 with closing(ro_db(target/'data/trial.sqlite3')) as db:
  data=json.loads(db.execute("SELECT data FROM records WHERE kind='leader_directory_snapshot'").fetchone()[0]);assert data['payload']['counts']['memberships']==3
  assert db.execute("SELECT count(*) FROM records WHERE kind='personal_session'").fetchone()[0]==0
 with Session() as db:
  ctl=row_control(db);value=unpack(ctl);value['directory_corp_id']='OTHER-CORP';m._cas(db,ctl,ctl.version,value);db.commit()
 with pytest.raises(StateError,match='DIRECTORY_BACKUP_OWNER_SCOPE_INVALID'):backup_personal(pilot.state,tmp_path/'cross-scope',private_config=pilot.private_config)

def test_official_reader_only_whitelisted_paths_and_sanitized_http_failure(pilot):
 """Enforce directory endpoint allowlists and sanitize permission failures over mock HTTP."""
 import httpx
 from app.directory_provider import DingTalkDirectoryReader,DirectoryError
 calls=[]
 # Return a synthetic access token without contacting an identity service.
 async def token():return 'SYNTHETIC-NOT-A-REAL-TOKEN'
 def handle(req):
  """Return a synthetic child department or a permission failure containing a leak sentinel."""
  calls.append(req)
  assert req.url.host=='oapi.dingtalk.com' and req.method=='POST'
  if req.url.path.endswith('/listsub'):return httpx.Response(200,json={'errcode':0,'result':[{'dept_id':2,'parent_id':1,'name':'合成部门'}]})
  return httpx.Response(403,json={'errmsg':'MUST-NOT-LEAK-SYNTHETIC-TOKEN'})
 async def run():
  """Exercise the official reader over mock HTTP and verify sanitized failures."""
  async with httpx.AsyncClient(transport=httpx.MockTransport(handle),follow_redirects=False) as client:
   reader=DingTalkDirectoryReader(organization_id=pilot.cfg['organization_id'],token_provider=token,client=client)
   assert (await reader.children('1'))[0]['dept_id']==2
   with pytest.raises(DirectoryError,match='PERMISSION_UNAVAILABLE') as error:await reader.members('2',0)
   assert 'MUST-NOT-LEAK' not in str(error.value)
   with pytest.raises(DirectoryError,match='PATH_DENIED'):await reader.request('/topapi/v2/user/get',{})
 asyncio.run(run());assert len(calls)==2

def test_actual_names_with_slashes_keep_real_parent_tree_and_full_paths(pilot):
 """Preserve literal slashes in names without changing department ancestry."""
 from app.enterprise_directory import sync as run
 class Slashed(Reader):
  """Supply a department name containing a literal slash."""
  async def children(self,parent):
   """Replace the child department name with a literal slash while keeping its parent ID."""
   values=await super().children(parent)
   for value in values:
    if value['dept_id']==3:value['name']='合成安装/特别小组'
   return values
 grant(pilot);asyncio.run(run(Slashed(pilot.cfg['organization_id'])));c=pilot.login()[0]
 tree=ok(c.get(L+'/departments'));node=next(d for d in tree['items'] if d['source_dept_id']=='3')
 assert node['source_parent_dept_id']=='2' and len(node['path'])==3 and node['path'][-1]['name']=='合成安装/特别小组'
 employee=next(p for p in ok(c.get(L+'/employees'))['items'] if len(p['departments'])==2)
 assert any(dep['path'][-1]['name']=='合成安装/特别小组' for dep in employee['departments'])

def test_synthetic_snapshot_never_becomes_official_on_new_real_grant(pilot):
 """Invalidate synthetic snapshot visibility when authorization switches to official evidence."""
 from app.enterprise_directory import authorize_all
 grant(pilot);sync(pilot);c=pilot.login()[0]
 authorize_all(authorization_ref='synthetic:test-switch-source-only',synthetic=False)
 state=ok(c.get(L+'/directory/status'));assert state['roster_revision'] is None and state['simulation'] is False
 assert c.get(L+'/employees').status_code==503

def test_atomic_activation_failure_preserves_previous_version_and_all_staged_rows(pilot,monkeypatch):
 """Roll back failed activation while preserving the prior revision and snapshot count."""
 from app import enterprise_directory as directory
 from app.directory_provider import DirectoryError
 from app.models import Session,Record
 from app.service import unpack
 from sqlalchemy import select
 grant(pilot);first,_=sync(pilot)
 original=directory._activate
 # Inject an activation failure before a replacement snapshot can commit.
 def fail(*args,**kwargs):raise DirectoryError('SYNTHETIC_ACTIVATION_FAILURE')
 monkeypatch.setattr(directory,'_activate',fail)
 with pytest.raises(DirectoryError,match='ACTIVATION_FAILURE'):sync(pilot)
 with Session() as db:
  _,_,_,still=directory.current(db,require_fresh=False);assert still['roster_revision']==first['roster_revision']
  assert len(list(db.scalars(select(Record).where(Record.kind=='leader_directory_snapshot'))))==1
 monkeypatch.setattr(directory,'_activate',original)

def test_operator_cli_is_explicit_scope_bound_and_never_dumps_employee_data(pilot):
 """Require matching owner scope for CLI status and suppress employee data and secrets."""
 import subprocess,sys,os
 from pathlib import Path
 root=Path(__file__).resolve().parents[1]
 common=[sys.executable,str(root/'directory_admin.py'),'status','--state-dir',str(pilot.state),'--private-config',str(pilot.private_config),'--organization-id',pilot.cfg['organization_id'],'--owner-scope-sha256',pilot.policy['owner_scope_sha256']]
 env=dict(os.environ);env['PYTHONPATH']=str(root/'src')
 result=subprocess.run(common,cwd=root,env=env,text=True,capture_output=True,timeout=15)
 assert result.returncode==0,result.stdout+result.stderr
 body=json.loads(result.stdout);assert body['result']['state']=='not_configured' and body['employee_data_dumped'] is False
 bad=common.copy();bad[-1]='0'*64;rejected=subprocess.run(bad,cwd=root,env=env,text=True,capture_output=True,timeout=15)
 assert rejected.returncode==2 and 'DIRECTORY_OPERATION_REJECTED' in rejected.stdout
 assert 'TEST-ONLY-SECRET' not in result.stdout+rejected.stdout

def test_reviewed_rollback_changes_revision_without_renewing_ttl_or_reviving_missing(pilot):
 """Rollback under review with a new revision while retaining expiry and missing-member restrictions."""
 from app.enterprise_directory import rollback_snapshot,approve_staged,row_control,current
 from app.models import Session
 from app.service import unpack
 grant(pilot);first,_=sync(pilot)
 with Session() as db:
  old_snapshot=unpack(row_control(db))['current_snapshot_id'];_,_,_,first_value=current(db);old_expiry=first_value['expires_at']
 missing,_=sync(pilot,remove={'synthetic-u2'});approve_staged(missing['sync_id'],review_ref='synthetic:reviewed-missing')
 rolled=rollback_snapshot(old_snapshot,review_ref='synthetic:reviewed-rollback')
 assert rolled['roster_revision']!=first['roster_revision'] and rolled['counts']['employees']==1
 with Session() as db:
  _,_,_,value=current(db);assert value['expires_at']==old_expiry
  assert sum(p['availability']=='pending_verification' for p in value['payload']['employees'].values())==1
 c=pilot.login()[0];assert ok(c.get(L+'/employees'))['total']==1

def test_interrupted_read_is_explicitly_abandoned_not_silently_restarted(pilot):
 """Require explicit abandonment of an interrupted sync before a new sync may run."""
 from app import enterprise_directory as d,demo_mvp as m
 from app.models import Session,now
 from app.service import unpack
 from app.directory_provider import DirectoryError
 grant(pilot);sync(pilot)
 with Session() as db:
  cfg,policy,user,ctl,cv=d.control(db)
  attempt=m._new(db,d.KINDS[1],{**d.common(cfg,user,True),'state':'running','started_at':now(),'deadline_at':(datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat(),'finished_at':None,'code':None,'authorization_revision':cv['authorization_revision'],'authorization_generation':policy['generation'],'snapshot_id':None})
  ident=attempt.id;cv.update(running_sync_id=ident,last_sync_id=ident);m._cas(db,ctl,ctl.version,cv);db.commit()
 c=pilot.login()[0];assert ok(c.get(L+'/directory/status'))['state']=='sync_failed'
 with pytest.raises(DirectoryError,match='SYNC_RUNNING'):sync(pilot)
 d.abandon_sync(ident,review_ref='synthetic:operator-verified-worker-stopped')
 assert sync(pilot)[0]['state']=='fresh'

def test_directory_freshness_is_rechecked_at_final_business_commit(pilot,monkeypatch):
 """Reject assignment when the directory expires before commit and persist no task."""
 from app import demo_mvp as m,enterprise_directory as directory
 from app.models import Session,Record
 from sqlalchemy import select
 grant(pilot);sync(pilot);c=pilot.login()[0];employee=next(p for p in ok(c.get(L+'/employees'))['items'] if p['name']=='合成员工甲')
 draft=ok(pilot.draft(c,text='请合成安装部合成员工甲完成合成检查，不设截止时间。')[0]);original=m._finish;real_clock=directory.datetime
 # Expire the directory only at commit so the earlier read and draft remain valid.
 class FutureClock(real_clock):
  """Advance directory time to force expiry at the final commit check."""
  # Return the real current time advanced by two days.
  @classmethod
  def now(cls,tz=None):return real_clock.now(tz)+timedelta(days=2)
 def expires_before_commit(*args,**kw):
  """Advance the directory clock immediately before the original finish operation."""
  monkeypatch.setattr(directory,'datetime',FutureClock);return original(*args,**kw)
 monkeypatch.setattr(m,'_finish',expires_before_commit)
 body={'idempotency_key':uuid4().hex,'version':draft['version'],'manual_text_usable':True,'actions':[{'action_id':draft['actions'][0]['action_id'],'category':'execution','title':'合成任务','assignee_id':employee['id'],'no_due':True,'notify':False}]}
 response=c.post('/api/v1/demo-mvp/inputs/'+draft['id']+'/confirm',json=body);assert response.status_code==409 and response.json()['error']['code']=='DIRECTORY_STALE'
 with Session() as db:assert not list(db.scalars(select(Record).where(Record.kind=='task')))

def test_reappearing_member_is_audited_as_change_not_silent_reactivation(pilot):
 """Record a returning member as an audited change after reviewed disappearance."""
 from app.enterprise_directory import approve_staged,current
 from app.models import Session
 grant(pilot);sync(pilot);missing,_=sync(pilot,remove={'synthetic-u2'});approve_staged(missing['sync_id'],review_ref='synthetic:reviewed-missing')
 sync(pilot)
 with Session() as db:
  _,_,_,value=current(db);assert len(value['change']['changed'])==1 and value['payload']['counts']['employees']==2

def test_minimum_listsimple_fields_and_request_department_build_multi_membership(pilot):
 """Use minimal list fields and observed departments to construct multiple memberships."""
 import httpx
 from app.directory_provider import DingTalkDirectoryReader
 from app.enterprise_directory import sync as run
 bodies=[]
 # Return a synthetic access token without contacting an identity service.
 async def token():return 'SYNTHETIC-TOKEN'
 def handle(req):
  """Validate minimal endpoint fields and return the same synthetic member in two departments."""
  body=json.loads(req.content);bodies.append((req.url.path,body))
  if req.url.path.endswith('/listsub'):
   result=[{'dept_id':2,'parent_id':1,'name':'合成甲部'},{'dept_id':3,'parent_id':1,'name':'合成乙部'}] if body['dept_id']==1 else []
  else:
   assert req.url.path=='/topapi/user/listsimple' and set(body)=={'dept_id','cursor','size','contain_access_limit','language'}
   assert body['size']==100 and body['language']=='zh_CN' and body['contain_access_limit'] is False
   rows=[] if body['dept_id']==1 else [{'userid':'minimum-u1','name':'最小合成人员'}]
   result={'list':rows,'has_more':False}
  return httpx.Response(200,json={'errcode':0,'result':result})
 async def case():
  """Collect a synthetic directory through the official reader using mock HTTP."""
  async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
   reader=DingTalkDirectoryReader(organization_id=pilot.cfg['organization_id'],token_provider=token,client=client)
   reader.evidence_kind='synthetic_fixture'  # MockTransport data must remain synthetic.
   return await run(reader)
 grant(pilot);result=asyncio.run(case());assert result['counts']=={'employees':1,'departments':2,'memberships':2}
 c=pilot.login()[0];person=ok(c.get(L+'/employees'))['items'][0];assert len(person['departments'])==2 and person['account_activated'] is None
 assert all('/v2/user/list' not in path for path,body in bodies)


def test_minimum_pages_require_explicit_closure_and_merge_observed_membership(pilot):
 """Merge observed memberships across closed pages and reject missing pagination proof."""
 from app.directory_provider import collect,DirectoryError
 class Minimum(Reader):
  """Provide minimal member fields over explicitly closed pages."""
  async def members(self,department,cursor):
   """Return two minimal member pages per populated department with an explicit final closure."""
   if department=='1' or department=='4':return {'list':[],'has_more':False}
   if cursor==0:return {'list':[{'userid':'u1','name':'合成甲'}],'has_more':True,'next_cursor':9}
   return {'list':[{'userid':'u2','name':'合成乙'}],'has_more':False}
 raw=asyncio.run(collect(Minimum(pilot.cfg['organization_id'])))
 assert raw['employees']['u1']['department_ids']==['2','3']
 assert raw['employees']['u2']['department_ids']==['2','3']
 assert raw['proof']['member_pages']==6 and raw['proof']['all_member_pages_closed']
 class Unclosed(Minimum):
  """Provide an unfinished page without a usable next cursor."""
  # Return an unfinished empty page without the next cursor required to advance.
  async def members(self,department,cursor):return {'list':[],'has_more':True}
 with pytest.raises(DirectoryError,match='CURSOR_LOOP'):asyncio.run(collect(Unclosed(pilot.cfg['organization_id'])))
 class NoClosure(Minimum):
  """Omit the required page-closure field."""
  # Return an empty page missing the required has_more closure flag.
  async def members(self,department,cursor):return {'list':[]}
 with pytest.raises(DirectoryError,match='PAGE_INVALID'):asyncio.run(collect(NoClosure(pilot.cfg['organization_id'])))

def test_membership_loss_without_employee_loss_requires_review(pilot):
 """Stage membership loss for review even when no employee disappears."""
 from app.enterprise_directory import sync as run,current
 from app.models import Session
 grant(pilot);first,_=sync(pilot)
 class Reduced(Reader):
  """Remove one membership while keeping the employee in another department."""
  async def members(self,department,cursor):
   """Remove the installation membership while retaining the original pages elsewhere."""
   if department=='2':return {'list':[],'has_more':False}
   return await super().members(department,cursor)
 result=asyncio.run(run(Reduced(pilot.cfg['organization_id'])))
 # Membership loss needs review even when the company employee count stays unchanged.
 assert result['state']=='review_required' and result['change_counts']['memberships_missing']==1 and result['change_counts']['missing']==0
 with Session() as db:assert current(db,require_fresh=False)[-1]['roster_revision']==first['roster_revision']
