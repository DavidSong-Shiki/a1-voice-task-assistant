"""Test the 2026-10-26 department-prefix regression in transparent rule suggestions.
Load demo_rules directly with fixed-time synthetic sentences and no external services.
Title cleanup must preserve evidence and uncertainty without binding person identity.
"""
import importlib.util
from pathlib import Path
import pytest

spec=importlib.util.spec_from_file_location('experience_rules_under_test',Path(__file__).resolve().parents[1]/'src/app/demo_rules.py')
rules=importlib.util.module_from_spec(spec);spec.loader.exec_module(rules)
AT='2026-10-26T09:25:00+08:00'

@pytest.mark.parametrize('join',['','的'])
@pytest.mark.parametrize('department,name,verb,category,clock,expected',[
 ('安装部','小王','完成TEST-1026配电柜巡检，检查安装部双路电源和指示灯，记录结果并提交验收','execution','明天下午3点','2026-10-27T15:00:00+08:00'),
 ('安装部','小王','汇报TEST-1026配电柜巡检当前进度、阻塞和预计完成时间','report','今天下午5点','2026-10-26T17:00:00+08:00'),
 ('仓储部','小李','确认TEST-1026测试备件是否到货，型号PDU-T、数量2件','confirmation','今天下午4点','2026-10-26T16:00:00+08:00'),
])
def test_department_name_and_title_span_in_three_workflows(join,department,name,verb,category,clock,expected):
 """Parse qualified assignees while preserving titles, categories, deadlines, and evidence."""
 text='让'+department+join+name+clock+'前'+verb
 action=rules.parse_demo_text(text,entered_at=AT)['actions'][0]
 assert action['assignee_mention']==department+join+name
 assert action['title']==verb
 assert action['category']==category and action['due_at']==expected
 assert action['evidence']==[text]
 # Rule suggestions identify a literal mention, not an authorized directory identity.
 assert 'assignee_id' not in action and 'choices' not in action

@pytest.mark.parametrize('join',['','的'])
@pytest.mark.parametrize('request_verb,category',[('汇报','report'),('确认','confirmation'),('查询','query')])
def test_main_request_may_take_completion_as_object(join,request_verb,category):
 """Keep the main request category when completion is only its object."""
 text='让安装部'+join+'小王'+request_verb+'已经完成的安装部设备检查'
 action=rules.parse_demo_text(text,entered_at=AT)['actions'][0]
 assert action['category']==category
 assert action['title']==request_verb+'已经完成的安装部设备检查'
 assert action['evidence']==[text]

@pytest.mark.parametrize('text',[
 '我已经完成安装部设备检查，请小王汇报结果',
 '不要让安装部小王完成设备检查',
 '如果批准让安装部小王检查设备',
 '他说让安装部小王汇报设备进度',
 '更正让安装部小王安装设备',
 '请记录检查结果，不创建真实任务不发送消息',
])
def test_negation_condition_reported_and_completion_statement_remain_unknown(text):
 """Classify negation, conditions, reported speech, corrections, and completed statements as unknown."""
 action=rules.parse_demo_text(text,entered_at=AT)['actions'][0]
 assert action['category']=='unknown' and action['evidence']==[text]


def test_department_in_task_object_is_not_globally_removed():
 """Remove only the assignee span while keeping departments in the task object."""
 text='让小王明天下午3点检查安装部设备和采购部清单'
 action=rules.parse_demo_text(text,entered_at=AT)['actions'][0]
 assert action['title']=='检查安装部设备和采购部清单'
 assert action['assignee_mention']=='小王'
 assert '同名' in ''.join(action['issues'])
 assert action['evidence']==[text]


def test_multiple_mentions_do_not_delete_any_department_or_bind_identity():
 """Keep multiple person mentions unbound and preserve both departments for review."""
 text='请安装部小王确认采购部小王的设备清单'
 action=rules.parse_demo_text(text,entered_at=AT)['actions'][0]
 assert action['assignee_mention'] is None
 assert '安装部小王' in action['title'] and '采购部小王' in action['title']
 assert '多个人员' in ''.join(action['issues']) and action['evidence']==[text]


def test_day_only_deadline_stays_unknown_and_query_category_preserved():
 """Retain query classification and report a day-only weekday deadline as unresolved."""
 text='查询安装部小王周五前的检查进度'
 action=rules.parse_demo_text(text,entered_at=AT)['actions'][0]
 assert action['category']=='query' and action['due_at'] is None
 assert action['assignee_mention']=='安装部小王'
 assert '周几' in ''.join(action['issues'])
