import pytest
@pytest.mark.parametrize('title',['给我一份报告','给我发一份项目报告','发给我工作周报','交给我耗材清单','给我提交一份工作周报'])
def test_deliverable(setup,title):
 from app.directory_recipients import grounded_command_title
 from app.recording_workflow import model_deadline
 text='让测试账号2，明天下午'+title+'。'
 c=dict(category='execution',speech_act='direct',task_text=title,assignee_mention='测试账号2',department_mention=None,due_text='明天下午',target_task_hint=None,evidence=[text])
 assert grounded_command_title(c,text)==title
 assert model_deadline('明天下午','2026-11-09T11:35:15+00:00',source=text)=='2026-11-10T17:00:00+08:00'
 for prefix in ['不要','如果有空就','他说','可能要']:
  assert grounded_command_title(c,prefix+text) is None

from test_personal_pilot import pilot
from test_live_model_author import setup_live,speak
from test_recording_dispatch_coverage import action,plan,tasks
from test_employee_lifecycle_events import outboxes
@pytest.mark.parametrize('title',['给我一份报告','给我发一份项目报告','交给我耗材清单'])
def test_deliverable_full_isolated_pipeline(pilot,tmp_path,title):
 lab=setup_live(pilot,tmp_path,plan_factory=lambda text:plan(action(title,text,due='明天下午')))
 item=speak(lab,'请李晓峰明天下午'+title+'。')
 assert item['workflow']['state']=='succeeded',item['workflow']
 created,=tasks(lab,item)
 assert created['title']==title
 assert created['due_at'].endswith('17:00:00+08:00')
 assert outboxes()==[]
 assert len(lab['calls'])==1

def test_manual_relative_deadline_uses_recording_anchor(pilot,tmp_path):
 from test_recording_workflow_author import body
 from test_leader_console import ok
 from test_live_model_author import L
 lab=setup_live(pilot,tmp_path,plan_factory=lambda text:plan(action('检查设备电源',text,due='明天下午')))
 item=speak(lab,'请李晓峰明天下午检查设备电源。')
 request=body(item,'请李晓峰后天下午检查设备电源。')
 response=lab['c'].post(L+'/recordings/'+item['id']+'/instruction',json=request)
 assert response.status_code==200,response.text
 updated=ok(response)
 assert updated['instruction']['resources'][0]['resource_id']==item['instruction']['resources'][0]['resource_id']
 assert outboxes()==[]

 assert lab['c'].post(L+'/recordings/'+item['id']+'/instruction',json=request).json()==response.json()
 from datetime import datetime,timedelta
 from zoneinfo import ZoneInfo
 task=ok(lab['c'].get(L+'/tasks/'+updated['instruction']['resources'][0]['resource_id']))
 expected=(datetime.fromisoformat(item['created_at']).astimezone(ZoneInfo('Asia/Shanghai'))+timedelta(days=2)).replace(hour=17,minute=0,second=0,microsecond=0)
 assert datetime.fromisoformat(task['due_at'])==expected

@pytest.mark.parametrize('phrase',['明天下午5点钟之前','明天下午五点钟前','明天下午5点钟'])
def test_clock_suffix_pipeline(pilot,tmp_path,phrase):
 lab=setup_live(pilot,tmp_path,plan_factory=lambda text:plan(action('给我一份项目报告',text,due=phrase)))
 item=speak(lab,'请李晓峰'+phrase+'给我一份项目报告。')
 assert item['workflow']['state']=='succeeded',item['workflow']
 task,=tasks(lab,item)
 assert task['due_at'].endswith('17:00:00+08:00')
 assert outboxes()==[]


def test_weekly_journal_keeps_original_words(pilot,tmp_path):
 lab=setup_live(pilot,tmp_path,plan_factory=lambda text:plan(action('给我一份周记',text,due='下周五下班之前')))
 item=speak(lab,'请李晓峰下周五下班之前给我一份周记。')
 assert item['workflow']['state']=='succeeded',item['workflow']
 task,=tasks(lab,item)
 assert task['title']=='给我一份周记'
 assert task['due_at'].endswith('17:00:00+08:00')
 assert outboxes()==[]
