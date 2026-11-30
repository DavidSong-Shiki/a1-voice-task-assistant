"""Test prompt-v5 directory context and soft-deadline handling in text and recording dispatch.
Synthetic current directory snapshots and mocked model plans exercise shared recipient rules.
Supported soft timing may become no-deadline work; unresolved explicit timing stays in review.
"""
import json
from datetime import datetime
import pytest
from app.voice_model import ModelError,PROMPT_VERSION,SYSTEM,request_payload
from test_personal_pilot import pilot
from test_homophone_auto_rule import install


def context():
 """Return synthetic capture-time context with duplicate directory names."""
 return {'recorded_at':'2026-11-17 周二 09:30','speaker_role':'负责人','directory_names':['王强','李明','王强']}


def test_legacy_user_message():
 """Keep the legacy user payload unchanged without optional context."""
 payload,_,_=request_payload('检查设备')
 assert json.loads(payload['messages'][1]['content'])=={'text':'检查设备'}


def test_context_user_message():
 """Include context with sorted and deduplicated directory names."""
 payload,_,_=request_payload('检查设备',context=context())
 assert json.loads(payload['messages'][1]['content'])=={'text':'检查设备',**context(),'directory_names':['李明','王强']}


@pytest.mark.parametrize('change',[
 lambda c:c.pop('recorded_at'),lambda c:c.update(extra=True),
 lambda c:c.update(speaker_role='管理员'),lambda c:c.update(directory_names=['王'*81]),
])
def test_invalid_context(change):
 """Reject missing, extra, invalid-role, or oversized context values."""
 value=context();change(value)
 with pytest.raises(ModelError,match='^MODEL_INPUT_INVALID$'):
  request_payload('检查设备',context=value)


def test_prompt_v5():
 """Verify the v5 version and constrained missing-field prompt instructions."""
 assert PROMPT_VERSION=='a1-workbench-extraction-5-directory'
 assert 'missing_fields必须从下列代码中选' in SYSTEM


def test_large_directory_bound():
 """Keep the large-directory estimate within the supported budget."""
 value=context();value['directory_names']=['王'+chr(0x4e00+i//100)+chr(0x4e00+i%100) for i in range(2000)]
 _,_,upper=request_payload('检'*1000,context=value)
 assert upper<=64000


def test_directory_context_reads_present_names(pilot):
 """Read available current directory names and format Shanghai time and role."""
 from app.live_model import directory_context
 from app.enterprise_directory import current,digest
 from app.models import Session,Record
 from app.service import unpack
 from app import demo_mvp as m
 install(pilot,('王强','李明'))
 with Session() as db:
  assert directory_context(db,{'role':'leader'},'2026-11-17T01:30:00')['directory_names']==['李明','王强']
  _,_,cv,snapshot=current(db)
  row=db.get(Record,cv['current_snapshot_id']);value=unpack(row)
  next(p for p in value['payload']['employees'].values() if p['name']=='李明')['availability']='pending_verification'
  # Keep the snapshot digest valid so the test isolates availability filtering rather than corruption.
  value['content_sha256']=digest(value['payload']);m._cas(db,row,row.version,value);db.commit()
 with Session() as db:
  assert directory_context(db,{'role':'member'},datetime(2026,11,17,1,30))=={'recorded_at':'2026-11-17 周二 09:30','speaker_role':'成员','directory_names':['王强']}


def test_long_directory_name_accepted():
 """Accept names at the length limit and reject longer names."""
 value=context();value['directory_names']=['王'*80,'Mary Ann']
 payload,_,_=request_payload('检查设备',context=value)
 assert json.loads(payload['messages'][1]['content'])['directory_names']==sorted(value['directory_names'])
 value['directory_names']=['王'*81]
 with pytest.raises(ModelError,match='^MODEL_INPUT_INVALID$'):
  request_payload('检查设备',context=value)


def test_relax_soft_due_unit():
 """Relax only supported soft deadlines without changing the original plan."""
 from app.directory_recipients import relax_soft_due,DUE_MISSING
 from test_recording_dispatch_coverage import action,plan
 for due,missing,relaxed in [('尽快',['due_vague'],True),('回头',['due_vague'],False),('尽快',['due_vague','assignee'],False),('尽快',['due_vague',*sorted(DUE_MISSING)],True)]:
  original=plan({**action('检查电源','请李晓峰检查电源',due=due),'missing_fields':missing},attention=True)
  result=relax_soft_due(original)
  if relaxed:
   assert result['actions'][0]['missing_fields']==[]
   assert result['needs_attention'] is False
   assert original['actions'][0]['missing_fields']==missing
  else:assert result==original


def test_recording_soft_due_vague_dispatches(pilot,tmp_path):
 """Dispatch supported soft urgency from recordings without a deadline."""
 from test_live_model_author import setup_live,speak
 from test_recording_dispatch_coverage import action,plan,tasks,outboxes
 source='请，帮我通知李晓峰，尽快检查电源并提交记录'
 lab=setup_live(pilot,tmp_path,plan_factory=lambda text:plan(
  {**action('检查电源并提交记录',text,due='尽快'),'missing_fields':['due_vague']},attention=True))
 item=speak(lab,source)
 assert item['workflow']['state']=='succeeded',item['workflow']
 task,=tasks(lab,item)
 assert task['due_at'] is None and task['no_due']
 assert outboxes()==[]


def test_recording_vague_due_still_blocks(pilot,tmp_path,record_property):
 """Keep unsupported vague recording timing in review without tasks or outboxes."""
 from test_live_model_author import setup_live,speak
 from test_recording_dispatch_coverage import action,plan,outboxes
 source='请，帮我通知李晓峰，回头检查电源并提交记录'
 lab=setup_live(pilot,tmp_path,plan_factory=lambda text:plan(
  {**action('检查电源并提交记录',text,due='回头'),'missing_fields':['due_vague']},attention=True))
 item=speak(lab,source)
 record_property('actual_workflow_code',item['workflow']['code'])
 print('recording_vague_due_actual_code='+item['workflow']['code'])
 assert item['workflow']['code']!='succeeded',item['workflow']
 assert item['workflow']['state']!='succeeded',item['workflow']
 assert item['dispatch']['resource_ids']==[]
 assert outboxes()==[]


def test_text_soft_due_vague_dispatches(pilot,tmp_path):
 """Dispatch supported soft timing from text without a deadline."""
 from test_text_dispatch import setup_text,post_text,final_text,text_plan
 lab=setup_text(pilot,tmp_path,plan_factory=lambda text:text_plan(
  text,task_text='检查电源',assignee='李晓峰',due_text='尽快',needs_attention=True,missing_fields=['due_vague']))
 item=final_text(lab['c'],post_text(lab['c'],'让李晓峰尽快检查电源'))
 assert item['state']=='succeeded',item
 task,=item['resources']
 assert task['due_at'] is None and task['no_due']


def test_text_compound_soft_deadline_blocks(pilot,tmp_path):
 """Keep compound vague text timing unresolved without tasks."""
 from test_text_dispatch import setup_text,post_text,final_text,text_plan,ok
 lab=setup_text(pilot,tmp_path,plan_factory=lambda text:text_plan(
  text,task_text='检查电源',assignee='李晓峰',due_text=None,needs_attention=False,missing_fields=[]))
 item=final_text(lab['c'],post_text(lab['c'],'让李晓峰这两天内检查电源'))
 assert item['state']=='needs_attention',item
 assert item['workflow']['code']=='DEADLINE_UNRESOLVED',item
 assert item['resources']==[]
 assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items']==[]


def test_text_soft_then_explicit_still_checks(pilot,tmp_path,record_property):
 """Keep combined soft and explicit text timing out of automatic dispatch."""
 from test_text_dispatch import setup_text,post_text,final_text,text_plan,ok
 lab=setup_text(pilot,tmp_path,plan_factory=lambda text:text_plan(
  text,task_text='检查电源',assignee='李晓峰',due_text='尽快'))
 item=final_text(lab['c'],post_text(lab['c'],'让李晓峰尽快检查电源，明天之前'))
 record_property('actual_workflow_code',item['workflow']['code'])
 print('text_soft_then_explicit_actual_code='+item['workflow']['code'])
 assert item['state']!='succeeded',item
 assert item['resources']==[]
 assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items']==[]


def test_text_soft_due_only_dispatches(pilot,tmp_path):
 """Dispatch supported availability wording without inventing a deadline."""
 from test_text_dispatch import setup_text,post_text,final_text,text_plan
 lab=setup_text(pilot,tmp_path,plan_factory=lambda text:text_plan(
  text,task_text='检查电源',assignee='李晓峰',due_text='有空'))
 item=final_text(lab['c'],post_text(lab['c'],'让李晓峰有空检查电源'))
 assert item['state']=='succeeded',item
 task,=item['resources']
 assert task['due_at'] is None and task['no_due']


def test_relax_soft_due_multi_action():
 """Keep batch attention when only one action qualifies for deadline relaxation."""
 from app.directory_recipients import relax_soft_due
 from test_recording_dispatch_coverage import action
 original={'needs_attention':True,'actions':[
  {**action('检查电源','让李晓峰尽快检查电源',due='尽快'),'missing_fields':['due_vague']},
  {**action('检查设备','让李晓峰回头检查设备',due='回头'),'missing_fields':['due_vague']},
 ]}
 result=relax_soft_due(original)
 assert result['actions'][0]['missing_fields']==[]
 # Relaxing one supported urgency phrase must not clear review requirements on another action.
 assert result['actions'][1]==original['actions'][1]
 assert result['needs_attention'] is True
