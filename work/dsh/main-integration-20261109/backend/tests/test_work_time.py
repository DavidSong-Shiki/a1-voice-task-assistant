"""Test fixed work-period deadlines in grounding and recording dispatch.
Setup/pilot fixtures and fake model/ASR plans resolve spoken dates relative to
recording time in Asia/Shanghai; ambiguous or past deadlines must remain rejected."""
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
import pytest
from fastapi import HTTPException
from test_personal_pilot import pilot
from test_live_model_author import setup_live,speak,L
from test_leader_console import ok
from test_recording_dispatch_coverage import action,plan
ANCHOR='2026-11-08T08:00:00+08:00'
@pytest.mark.parametrize('phrase,expected',[
 ('明天上班前','2026-11-09T09:00:00+08:00'),('明天下班之前','2026-11-09T17:00:00+08:00'),
 ('明天中午','2026-11-09T12:00:00+08:00'),('后天午休前','2026-11-10T11:30:00+08:00'),
 ('明天午休结束前','2026-11-09T12:30:00+08:00'),('明天午休期间','2026-11-09T12:30:00+08:00'),
 ('明天午休','2026-11-09T12:30:00+08:00'),('明天午休开始前','2026-11-09T11:30:00+08:00'),
 ('下班前','2026-11-08T17:00:00+08:00'),('上班','2026-11-08T09:00:00+08:00'),
 ('2026-12-31下班前','2026-12-31T17:00:00+08:00'),('今天中午前','2026-11-08T12:00:00+08:00'),
])
def test_fixed_work_times(setup,phrase,expected):
 """Supported work-period phrases resolve to exact local deadlines from the fixed recording anchor."""
 from app.recording_workflow import model_deadline
 assert model_deadline(phrase,ANCHOR,source='请李晓峰'+phrase+'完成检查。')==expected
@pytest.mark.parametrize('phrase,source',[
 ('明天下班后','请李晓峰明天下班后检查。'),('明天下班','请李晓峰明天下班后检查。'),
 ('明天下班前','请李晓峰大约明天下班前完成。'),('明天中午','请李晓峰明天中午左右完成。'),
 ('明天午休','请李晓峰明天午休前完成。'),('明天午休前','请李晓峰明天午休前半小时完成。'),
 ('下班前','请李晓峰明天下班前完成。'),('明天下班前','请李晓峰明天下班前或后天中午完成。'),
 ('明天上班到下班','请李晓峰明天上班到下班检查。'),('明天中午10点','请李晓峰明天中午10点完成。'),
])
def test_uncertain_work_times_do_not_become_deadlines(setup,phrase,source):
 """Ambiguous or source-inconsistent work-period phrases raise rather than inventing deadlines."""
 from app.recording_workflow import model_deadline
 with pytest.raises(HTTPException):model_deadline(phrase,ANCHOR,source=source)
def test_local_day_and_past_do_not_roll_forward(setup):
 """UTC anchors use the Shanghai calendar day and past local deadlines are rejected."""
 from app.recording_workflow import model_deadline
 # This UTC instant is already the next calendar year in Shanghai.
 assert model_deadline('下班前','2026-12-31T16:01:00+00:00')=='2027-01-01T17:00:00+08:00'
 with pytest.raises(HTTPException) as error:model_deadline('下班前','2026-11-08T18:00:00+08:00')
 assert error.value.detail=='DEADLINE_IN_PAST'
@pytest.mark.parametrize('phrase,hour,minute',[('明天下班前',17,0),('明天中午',12,0),('明天午休前',11,30),('明天午休期间',12,30)])
def test_recording_dispatch_with_work_time(pilot,tmp_path,phrase,hour,minute):
 """Fake recording dispatch creates one task with the expected next-day work-period deadline."""
 lab=setup_live(pilot,tmp_path,plan_factory=lambda text:plan(action('检查设备电源',text,due=phrase)))
 item=speak(lab,'请李晓峰'+phrase+'检查设备电源。')
 assert item['workflow']['state']=='succeeded',item['workflow']
 task=ok(lab['c'].get(L+'/tasks/'+item['dispatch']['resource_ids'][0]))
 day=datetime.fromisoformat(item['created_at']).astimezone(ZoneInfo('Asia/Shanghai'))+timedelta(days=1)
 assert datetime.fromisoformat(task['due_at'])==day.replace(hour=hour,minute=minute,second=0,microsecond=0)
 assert len(lab['calls'])==len(lab['asr_calls'])==1
@pytest.mark.parametrize('missing,success',[(['due_at'],True),(['assignee_mention','due_at'],False)])
def test_only_time_uncertainty_can_be_resolved_by_fixed_rules(pilot,tmp_path,missing,success):
 """Fixed rules resolve missing time alone but cannot resolve a missing assignee."""
 def candidate(text):
  """Build a model plan with the selected missing fields for work-period resolution."""
  a=action('检查设备电源',text,due='明天下班前');a['missing_fields']=missing
  return plan(a,attention=True)
 lab=setup_live(pilot,tmp_path,plan_factory=candidate)
 item=speak(lab,'请李晓峰明天下班前检查设备电源。')
 assert (item['workflow']['state']=='succeeded')==success,item['workflow']

@pytest.mark.parametrize('phrase',['明天上班前','明天午休期间'])
def test_model_cannot_omit_a_spoken_work_deadline(pilot,tmp_path,phrase):
 """A model plan omitting a spoken deadline requires attention and creates no dispatched resources."""
 lab=setup_live(pilot,tmp_path,plan_factory=lambda text:plan(action('检查设备电源',text)))
 item=speak(lab,'请李晓峰'+phrase+'检查设备电源。')
 assert item['workflow']['state']=='needs_attention'
 assert item['workflow']['code']=='DEADLINE_UNRESOLVED'
 assert item['dispatch']['resource_ids']==[]

def test_explicit_calendar_work_deadline(setup):
 """An explicit calendar date with a work-period phrase resolves to that day's closing time."""
 from app.recording_workflow import model_deadline
 phrase='2026年12月31日下班前'
 assert model_deadline(phrase,ANCHOR,source='请李晓峰'+phrase+'完成检查。')=='2026-12-31T17:00:00+08:00'

def test_prompt_preserves_work_words_as_source_evidence():
 """The model prompt preserves work-period wording as deadline evidence within the token bound."""
 from app.voice_model import request_payload
 payload,wire,upper=request_payload('请测试账号2明天下班前检查设备电源。')
 system=payload['messages'][0]['content']
 assert '上班前、下班前' in system
 assert 'due_text照抄原文' in system
 assert upper<=64000


def test_multiple_tasks_keep_their_own_work_deadlines(pilot,tmp_path):
 """Separate actions retain their respective opening and closing deadlines in one recording."""
 first='请李晓峰明天上班前检查设备电源'
 second='请李晓峰明天下班前清点备用物料'
 lab=setup_live(pilot,tmp_path,plan_factory=lambda _:plan(
  action('检查设备电源',first,due='明天上班前'),action('清点备用物料',second,due='明天下班前')))
 item=speak(lab,first+'；'+second+'。')
 assert item['workflow']['state']=='succeeded',item['workflow']
 tasks=[ok(lab['c'].get(L+'/tasks/'+identifier)) for identifier in item['dispatch']['resource_ids']]
 assert {datetime.fromisoformat(t['due_at']).hour for t in tasks}=={9,17}
