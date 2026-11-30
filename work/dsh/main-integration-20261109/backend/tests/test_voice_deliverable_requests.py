"""Test spoken deliverable grounding and recording-based deadline resolution.
Synthetic pilot sessions and fake model/ASR plans drive the isolated workflow;
ambiguous or unspoken instructions must not dispatch tasks or enqueue messages."""
import pytest
@pytest.mark.parametrize('title',['给我一份报告','给我发一份项目报告','发给我工作周报','交给我耗材清单','给我提交一份工作周报','给我一份总结','给我一份本周的总结','给我发一份项目计划','交给我会议纪要','给我一份工作日报','发给我销售数据','给我一份项目汇总','给我一份PPT','给我一份施工材料','给我一份交接文档','给我一张统计表格','给我一份人员名单'])
def test_deliverable(setup,title):
 """Spoken deliverable titles and relative deadlines ground exactly while uncertain prefixes are rejected."""
 from app.directory_recipients import grounded_command_title
 from app.recording_workflow import model_deadline
 text='让测试账号2，明天下午'+title+'。'
 c=dict(category='execution',speech_act='direct',task_text=title,assignee_mention='测试账号2',department_mention=None,due_text='明天下午',target_task_hint=None,evidence=[text])
 assert grounded_command_title(c,text)==title
 assert model_deadline('明天下午','2026-11-09T11:35:15+00:00',source=text)=='2026-11-10T17:00:00+08:00'
 for prefix in ['不要','如果有空就','他说','可能要']:
  assert grounded_command_title(c,prefix+text) is None

def test_deliverable_uncertain_suffix_rejected(setup):
 """An uncertain deliverable suffix prevents title grounding."""
 from app.directory_recipients import grounded_command_title
 title='给我一份总结吧'
 text='让测试账号2，明天下午给我一份总结吧。'
 c=dict(category='execution',speech_act='direct',task_text=title,assignee_mention='测试账号2',department_mention=None,due_text='明天下午',target_task_hint=None,evidence=[text])
 assert grounded_command_title(c,text) is None

def test_deliverable_title_must_be_spoken(setup):
 """A candidate title absent from the spoken source is rejected."""
 from app.directory_recipients import grounded_command_title
 title='给我一份总结'
 text='让测试账号2，明天下午给我一份周报。'
 c=dict(category='execution',speech_act='direct',task_text=title,assignee_mention='测试账号2',department_mention=None,due_text='明天下午',target_task_hint=None,evidence=[text])
 assert grounded_command_title(c,text) is None

from test_personal_pilot import pilot
from test_live_model_author import setup_live,speak
from test_recording_dispatch_coverage import action,plan,tasks
from test_employee_lifecycle_events import outboxes
@pytest.mark.parametrize('title',['给我一份报告','给我发一份项目报告','交给我耗材清单','给我一份本周的总结'])
def test_deliverable_full_isolated_pipeline(pilot,tmp_path,title):
 """A grounded deliverable creates the exact titled task and deadline without outgoing messages."""
 lab=setup_live(pilot,tmp_path,plan_factory=lambda text:plan(action(title,text,due='明天下午')))
 item=speak(lab,'请李晓峰明天下午'+title+'。')
 assert item['workflow']['state']=='succeeded',item['workflow']
 created,=tasks(lab,item)
 assert created['title']==title
 assert created['due_at'].endswith('17:00:00+08:00')
 assert outboxes()==[]
 assert len(lab['calls'])==1

def test_manual_relative_deadline_uses_recording_anchor(pilot,tmp_path):
 """A manual edit reuses the task and recording-time anchor and replays idempotently."""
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
 # Resolve relative days from recording creation in Shanghai, including after a manual edit.
 expected=(datetime.fromisoformat(item['created_at']).astimezone(ZoneInfo('Asia/Shanghai'))+timedelta(days=2)).replace(hour=17,minute=0,second=0,microsecond=0)
 assert datetime.fromisoformat(task['due_at'])==expected

@pytest.mark.parametrize('phrase',['明天下午5点钟之前','明天下午五点钟前','明天下午5点钟'])
def test_clock_suffix_pipeline(pilot,tmp_path,phrase):
 """Supported clock suffixes resolve to the expected local deadline without outgoing messages."""
 lab=setup_live(pilot,tmp_path,plan_factory=lambda text:plan(action('给我一份项目报告',text,due=phrase)))
 item=speak(lab,'请李晓峰'+phrase+'给我一份项目报告。')
 assert item['workflow']['state']=='succeeded',item['workflow']
 task,=tasks(lab,item)
 assert task['due_at'].endswith('17:00:00+08:00')
 assert outboxes()==[]


def test_weekly_journal_keeps_original_words(pilot,tmp_path):
 """A weekly journal task retains its spoken title and resolves the workday deadline."""
 lab=setup_live(pilot,tmp_path,plan_factory=lambda text:plan(action('给我一份周记',text,due='下周五下班之前')))
 item=speak(lab,'请李晓峰下周五下班之前给我一份周记。')
 assert item['workflow']['state']=='succeeded',item['workflow']
 task,=tasks(lab,item)
 assert task['title']=='给我一份周记'
 assert task['due_at'].endswith('17:00:00+08:00')
 assert outboxes()==[]


@pytest.mark.parametrize('title',['给我一份你上次说的那个文件','给我那份报告','给我一份之前的总结'])
def test_deliverable_vague_reference_rejected(setup,title):
 """Vague references to unspecified prior deliverables fail title and action grounding."""
 from app.directory_recipients import grounded_action,grounded_command_title
 text='让测试账号2，明天下午'+title+'。'
 c=action(title,text,person='测试账号2',due='明天下午')
 assert grounded_command_title(c,text) is None
 assert not grounded_action(c,text)

@pytest.mark.parametrize('title',['给我一份总结再给我一份计划','给我一份总结'])
@pytest.mark.parametrize('text',['让测试账号2，明天下午给我一份总结再给我一份计划。','让测试账号2，明天下午给我一份总结，再给我一份计划。','让测试账号2，明天下午给我一份总结，还要一份计划。'])
def test_deliverable_double_request_rejected(setup,title,text):
 """Multiple deliverables in one source cannot ground a single candidate action."""
 from app.directory_recipients import grounded_action,grounded_command_title
 c=action(title,text,person='测试账号2',due='明天下午')
 assert grounded_command_title(c,text) is None
 assert not grounded_action(c,text)

@pytest.mark.parametrize('question',['能不能','可不可以','有没有'])
def test_deliverable_question_source_rejected(setup,question):
 """Question wording prevents a deliverable from grounding as a direct instruction."""
 from app.directory_recipients import grounded_action
 title='给我一份总结'
 text='让测试账号2，明天下午'+question+title+'。'
 c=action(title,text,person='测试账号2',due='明天下午')
 assert not grounded_action(c,text)

def test_deliverable_kefou_question_rejected(setup):
 """The alternative question marker prevents both title and action grounding."""
 from app.directory_recipients import grounded_action,grounded_command_title
 title='给我一份总结'
 text='让测试账号2，明天下午可否给我一份总结。'
 c=dict(category='execution',speech_act='direct',task_text=title,assignee_mention='测试账号2',department_mention=None,due_text='明天下午',target_task_hint=None,evidence=[text])
 assert grounded_command_title(c,text) is None
 assert grounded_action(c,text) is False

@pytest.mark.parametrize('text',['李晓峰，明天下午能不能给我一份总结。','李晓峰，明天下午给我一份总结再给我一份计划。','李晓峰，明天下午可否给我一份总结。'])
def test_deliverable_question_pipeline_needs_review(pilot,tmp_path,text):
 """Questions and combined requests stop automatic dispatch without creating tasks or messages."""
 from test_leader_console import ok
 lab=setup_live(pilot,tmp_path,plan_factory=lambda source:plan(action('给我一份总结',source,due='明天下午')))
 item=speak(lab,text)
 assert item['workflow']['state']!='succeeded',item['workflow']
 assert not (item.get('dispatch') or {}).get('resource_ids',[])
 assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items']==[]
 assert outboxes()==[]

@pytest.mark.parametrize('title',['给我一份报告','给我发一份项目报告','发给我工作周报','交给我耗材清单','给我提交一份工作周报','给我一份总结','给我一份本周的总结','给我发一份项目计划','交给我会议纪要','给我一份工作日报','发给我销售数据','给我一份项目汇总','给我一份PPT','给我一份施工材料','给我一份交接文档','给我一张统计表格','给我一份人员名单'])
def test_deliverable_opener_count_for_existing_prefixes(setup,title):
 """Supported deliverable prefixes count as one opener and remain valid direct actions."""
 from app.directory_recipients import DELIVERABLE_OPENER,grounded_action
 text='让测试账号2，明天下午'+title+'。'
 assert len(DELIVERABLE_OPENER.findall(title))==1
 assert len(DELIVERABLE_OPENER.findall(text))==1
 assert grounded_action(action(title,text,person='测试账号2',due='明天下午'),text)

@pytest.mark.parametrize('title',['给我一份再融资计划','给我一份再生材料','给我一份可否决事项清单','给我一份发给客户的文件','给我一份研发以及测试计划'])
def test_deliverable_legal_modifiers_accepted(setup,title):
 """Legitimate title modifiers remain accepted despite containing words used by ambiguity checks."""
 from app.directory_recipients import grounded_command_title
 text='让测试账号2，明天下午'+title+'。'
 c=dict(category='execution',speech_act='direct',task_text=title,assignee_mention='测试账号2',department_mention=None,due_text='明天下午',target_task_hint=None,evidence=[text])
 assert grounded_command_title(c,text)==title
