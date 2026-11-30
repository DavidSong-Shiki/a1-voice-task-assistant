"""Check colloquial deadline normalization and recording workflow integration.
Fixed Beijing anchors and pilot/setup_live fakes cover aliases and missing clocks.
Explicit times take precedence; uncertain ranges and past times must not be guessed."""
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
import pytest
from fastapi import HTTPException
from test_personal_pilot import pilot
from test_live_model_author import setup_live,speak,L
from test_leader_console import ok
from test_recording_dispatch_coverage import action,plan
ANCHOR='2026-11-09T02:00:00+08:00'
@pytest.mark.parametrize('phrase,day,clock',[
 ('明天下午下班前',10,'17:00'),('明天早上上班前',10,'09:00'),('明天中午午饭前',10,'11:30'),
 ('明天下午',10,'17:00'),('明天上午',10,'12:00'),('明天早上',10,'12:00'),('明天早晨',10,'12:00'),
 ('今晚',9,'20:00'),('明晚',10,'20:00'),('明早',10,'12:00'),('今晨',9,'12:00'),
 ('今天内',9,'23:59'),('今天之内',9,'23:59'),('明天内',10,'23:59'),('当天',9,'23:59'),
 ('明天午饭前',10,'11:30'),('明天午餐前',10,'11:30'),('明天午饭后',10,'13:00'),
 ('收工前',9,'17:00'),('明儿下午',10,'17:00'),('大后天下午',12,'17:00'),
 ('本周五下午',13,'17:00'),('下周一上午',16,'12:00'),('这周天晚上',15,'20:00'),
 ('2026年11月10日晚上',10,'20:00')])
def test_aliases(setup,phrase,day,clock):
 """Normalize supported aliases to their specified Beijing date and clock."""
 from app.recording_workflow import model_deadline
 assert model_deadline(phrase,ANCHOR,source='请李晓峰'+phrase+'完成进度报告。')==f'2026-11-{day:02d}T{clock}:00+08:00'
@pytest.mark.parametrize('phrase,source',[
 ('明天下午','请李晓峰明天下午3点完成报告。'),('下午','请李晓峰明天下午完成报告。'),
 ('明天下午','请李晓峰大约明天下午完成报告。'),('明天下午','请李晓峰明天下午或后天上午完成报告。'),
 ('明天午饭后','请李晓峰明天午饭后开始检查设备。'),('明天晚上前','请李晓峰明天晚上前完成报告。'),
 ('明天下班','请李晓峰明天下班后完成报告。'),('今晚','请李晓峰今晚到明早检查设备。')])
def test_not_guessed(setup,phrase,source):
 """Reject uncertain, conflicting or non-deadline source phrases instead of guessing."""
 from app.recording_workflow import model_deadline
 with pytest.raises(HTTPException):model_deadline(phrase,ANCHOR,source=source)
def test_explicit_time_wins_and_past_stays_past(setup):
 """Prefer an explicit clock and reject a deadline already in the past."""
 from app.recording_workflow import model_deadline
 assert model_deadline('明天下午3点',ANCHOR,source='请李晓峰明天下午3点完成报告。').endswith('15:00:00+08:00')
 with pytest.raises(HTTPException) as error:model_deadline('下午','2026-11-09T18:00:00+08:00')
 assert error.value.detail=='DEADLINE_IN_PAST'
@pytest.mark.parametrize('spoken,title',[
 ('检查设备电源','检查设备电源'),('把进度报告完成','完成进度报告'),('把进度报告做完','完成进度报告'),
 ('把进度报告完成','把进度报告完成'),('把项目材料整理好','整理项目材料'),('帮忙检查设备电源','检查设备电源'),
])
@pytest.mark.parametrize('missing',['具体截止时刻','期限具体时刻','due_text'])
def test_real_workflow_colloquial_and_missing_clock(pilot,tmp_path,spoken,title,missing):
 """Dispatch colloquial recording text using the configured missing-clock period boundary."""
 def make(text):
  """Return a fake plan with the parameterized missing-clock field."""
  a=action(title,text,due='明天下午');a['missing_fields']=[missing];return plan(a,attention=True)
 lab=setup_live(pilot,tmp_path,plan_factory=make)
 item=speak(lab,'让李晓峰明天下午'+spoken+'。')
 assert item['workflow']['state']=='succeeded',item['workflow']
 task=ok(lab['c'].get(L+'/tasks/'+item['dispatch']['resource_ids'][0]))
 # Resolve tomorrow from recording creation in Beijing, not the machine's local date.
 day=datetime.fromisoformat(item['created_at']).astimezone(ZoneInfo('Asia/Shanghai'))+timedelta(days=1)
 assert datetime.fromisoformat(task['due_at'])==day.replace(hour=17,minute=0,second=0,microsecond=0)
 assert len(lab['calls'])==1
