"""Two source-conflict boundaries raised during independent review."""
import pytest
from test_personal_pilot import pilot
from test_homophone_auto_rule import install
from test_directory_recipient_author import flow
from test_leader_console import ok

@pytest.mark.parametrize('text,mention',[
 ('请不存在部门宋正良完成合成检查，不设截止时间。','宋正良'),
 ('请不存在部宋正良完成合成检查，不设截止时间。','宋正良'),
 ('请采购部宋正良完成合成检查，不设截止时间。','宋正良'),
 ('请宋政良完成宋正良的合成检查，不设截止时间。','宋正良'),
])
def test_explicit_unknown_department_or_mismatched_existing_mention_cannot_auto(pilot,text,mention):
 install(pilot);c,r,calls,_=flow(pilot,text,mention)
 assert r['workflow']['state']=='needs_attention',r['workflow']
 assert r['instruction'] is None and ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]
 assert calls==['asr','model']
