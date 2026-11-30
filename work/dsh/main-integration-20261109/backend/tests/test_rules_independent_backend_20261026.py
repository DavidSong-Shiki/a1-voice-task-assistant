"""Independently check the frozen title-only rule improvement in demo_rules.
Parameterized synthetic sentences cover execution, report, confirmation, query, and negation.
Removing a unique person span must retain category and literal evidence without binding identity.
"""
import pytest
from app.demo_rules import parse_demo_text

@pytest.mark.parametrize('text,category,removed,retained',[
 ('让安装部小王明天下午3点前完成TEST-1026巡检，检查安装部标识','execution','安装部小王','检查安装部标识'),
 ('让安装部的小王汇报已经完成的TEST巡检及采购部后续事项','report','安装部的小王','采购部后续事项'),
 ('请仓储部小李确认TEST备件是否到货，型号PDU-T数量2件','confirmation','仓储部小李','型号PDU-T数量2件'),
 ('查询安装部小王的TEST巡检进度','query','安装部小王','TEST巡检进度'),
 ('不要让安装部小王完成TEST巡检','unknown','安装部小王','TEST巡检'),
])
def test_nonauthor_unique_person_span_title_does_not_change_category_or_evidence(text,category,removed,retained):
    """Remove only the unique person span while retaining category, task content, and literal evidence."""
    action=parse_demo_text(text,entered_at='2026-10-26T10:00:00+08:00')['actions'][0]
    assert action['category']==category
    assert removed not in action['title'] and retained in action['title']
    assert action['assignee_mention']==removed and action['evidence']==[text]
    # Title cleanup must not turn a textual person mention into an identity binding.
    assert 'assignee_id' not in action
