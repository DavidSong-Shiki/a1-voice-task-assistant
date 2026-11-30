"""Test weekday deadlines, recipient recovery, and self-assignment access.
Mocked recording/model workflows use synthetic directory members and delegated leaders.
Keep ambiguous identities and past deadlines blocked rather than guessing.
"""
from datetime import datetime
import pytest
from fastapi import HTTPException
from test_personal_pilot import pilot
from test_live_model_author import setup_live,speak,L
from test_recording_dispatch_coverage import action,plan
from test_leader_console import ok

@pytest.mark.parametrize('phrase',['周五下班前','星期五下班前','礼拜五下班前'])
def test_bare_weekday_fixed_deadline(phrase):
 """Normalize bare weekday work deadlines to the same week at 17:00."""
 from app.work_time import normalize_work_deadline
 assert normalize_work_deadline(phrase,'2026-11-09T13:00:00+08:00',source='让宋正良'+phrase+'给我提交一份工作周报。')=='2026-11-13下午05:00'

@pytest.mark.parametrize('missing',[[],['assignee_mention']])
def test_missing_mention_recovered_from_explicit_source(pilot,tmp_path,missing):
 """Recover an omitted model recipient from an explicit unambiguous source mention."""
 def candidate(text):
  """Build a plan with an omitted recipient and partial evidence to test source-based recovery."""
  a=action('检查设备电源',text,due='明天下班之前');a['assignee_mention']=None
  a['evidence']=['明天下班之前检查设备电源'];a['missing_fields']=missing
  return plan(a,attention=bool(missing))
 lab=setup_live(pilot,tmp_path,plan_factory=candidate)
 item=speak(lab,'要李晓峰，明天下班之前检查设备电源。')
 assert item['workflow']['state']=='succeeded',item['workflow'].get('code')
 assert len(item['dispatch']['resource_ids'])==1

def test_self_task_markers():
 """Keep self-assignment delegate markers unique and readable by the same actor."""
 from app.delegate_grant import task_marker,task_delegates,actor_for_employee
 recipient='dt-user-'+'a'*64;actor=actor_for_employee(recipient)
 assert task_marker(actor,recipient,'owner')==[actor]
 assert task_delegates({'created_by':{'id':actor},'assignee':{'id':recipient},'two_person_actor':actor},'owner')==(actor,)


def test_self_assignment_access_and_progress_all_three(pilot,tmp_path):
 """Allow three leaders to progress their own self-tasks while denying other leaders access."""
 from uuid import uuid4
 from app import demo_mvp as m,enterprise_directory as directory
 from app.delegate_grant import actor_id,key
 from test_employee_owner import acknowledge,body
 lab=setup_live(pilot,tmp_path,owner_recipient=True,plan_factory=lambda text:plan(action('提交报告', '明天下班之前提交报告',person=None,due='明天下班之前')),extra_install_members=[{'userid':'synthetic-test-two','name':'测试账号2'}])
 cfg=pilot.cfg;natives=[cfg['owner_user_id'],'synthetic-a','synthetic-test-two']
 names=['李晓峰','王志明','测试账号2'];actors=['pilot-owner',*(actor_id(cfg['organization_id'],n) for n in natives[1:])]
 ids=[directory.stable_id('user',cfg['organization_id'],n) for n in natives]
 with m.Session() as db:
  for slot in (1,2):m._new(db,'personal_leader_grant',{'enabled':True,'actor_id':actors[slot],'name':names[slot],'review_ref':'synthetic:self'},key(cfg,slot))
  db.commit()
 clients=[lab['c']]
 for native in natives[1:]:pilot.identity['user_id']=native;clients.append(pilot.login()[0])
 for i,c in enumerate(clients):
  assert ids[i] in {p['id'] for p in ok(c.get(L+'/employees'))['items']}
  name='安装部王志明' if i==1 else names[i]
  draft=ok(pilot.draft(c,text='请'+name+'完成自我任务测试，不设截止时间。')[0])
  req={'idempotency_key':uuid4().hex,'version':draft['version'],'manual_text_usable':True,'actions':[{'action_id':draft['actions'][0]['action_id'],'category':'execution','title':'自我任务测试','assignee_id':ids[i],'no_due':True,'notify':False}]}
  result=ok(c.post('/api/v1/demo-mvp/inputs/'+draft['id']+'/confirm',json=req))
  task_id=result['results'][0]['task_id'];task=ok(c.get('/api/v1/employee/tasks/'+task_id))
  task=acknowledge(c,task)
  assert ok(c.post('/api/v1/employee/tasks/'+task_id+'/progress',json=body(task,progress_percent=30)))['progress_percent']==30
  for j,other in enumerate(clients):
   if i!=j:assert other.get('/api/v1/employee/tasks/'+task_id).status_code==404

 lab['c']=clients[2]
 clip=speak(lab,'要测试账号2，明天下班之前提交报告。')
 assert clip['workflow']['state']=='succeeded',clip['workflow'].get('code')
 resource=clip['dispatch']['resource_ids'][0]
 assert ok(clients[2].get('/api/v1/employee/tasks/'+resource))['assignee']['id']==ids[2]


def test_weekday_and_unique_toned_name_full_workflow(pilot,tmp_path):
 """Resolve a unique toned-name variant and dispatch a Friday deadline at 17:00."""
 from datetime import datetime,timezone,timedelta
 now=datetime.now(timezone(timedelta(hours=8)))
 # Choose a future Friday so this workflow case tests name resolution rather than past-deadline rejection.
 phrase='周五下班前' if now.weekday()<4 or (now.weekday()==4 and now.hour<17) else '下周五下班前'
 lab=setup_live(pilot,tmp_path,extra_install_members=[{'userid':'synthetic-song','name':'宋政良'}],plan_factory=lambda text:plan(action('给我提交一份工作周报',text,person='宋正良',due=phrase)))
 clip=speak(lab,f'让宋正良{phrase}给我提交一份工作周报。')
 assert clip['workflow']['state']=='succeeded',clip['workflow'].get('code')
 task=ok(lab['c'].get(L+'/tasks/'+clip['dispatch']['resource_ids'][0]))
 assert task['assignee']['name']=='宋政良'
 assert datetime.fromisoformat(task['due_at']).weekday()==4
 assert datetime.fromisoformat(task['due_at']).hour==17


def test_bare_weekday_in_past_never_rolls_forward(pilot,tmp_path):
 """Reject a past bare weekday instead of rolling it into another week."""
 setup_live(pilot,tmp_path)
 from app.recording_workflow import model_deadline
 with pytest.raises(HTTPException) as error:
  model_deadline('周五下班前','2026-11-15T10:00:00+08:00',source='让李晓峰周五下班前提交报告。')
 assert error.value.detail=='DEADLINE_IN_PAST'


def test_homophone_collision_still_requires_selection(pilot,tmp_path):
 """Keep colliding homophones in review without dispatching tasks."""
 lab=setup_live(pilot,tmp_path,extra_install_members=[{'userid':'synthetic-song1','name':'宋政良'},{'userid':'synthetic-song2','name':'宋正梁'}],plan_factory=lambda text:plan(action('给我提交一份工作周报',text,person='宋正良',due='周五下班前')))
 clip=speak(lab,'让宋正良周五下班前给我提交一份工作周报。')
 assert clip['workflow']['state']=='needs_attention'
 assert clip['dispatch']['resource_ids']==[]


@pytest.mark.parametrize('source',['不要李晓峰明天下班之前检查设备电源。','如果李晓峰明天下班之前检查设备电源。','要李晓峰和王志明明天下班之前检查设备电源。'])
def test_missing_mention_does_not_bypass_uncertainty(pilot,tmp_path,source):
 """Do not let omitted-recipient recovery bypass negation, conditions, or multiple people."""
 lab=setup_live(pilot,tmp_path,plan_factory=lambda text:plan(action('检查设备电源',text,person=None,due='明天下班之前')))
 clip=speak(lab,source)
 assert clip['workflow']['state']=='needs_attention'
 assert clip['dispatch']['resource_ids']==[]
