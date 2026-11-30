"""Tone-preserving nasal/retroflex matching with synthetic directory providers.
Test person_phonetics matching and directory recipient binding priority.
Synthetic directory providers and the flow fixture verify tone-preserving near matches while retaining manual choice for ambiguity.
"""
import pytest
from test_homophone_auto_rule import install
from test_personal_pilot import pilot
from test_directory_recipient_author import flow
from test_leader_console import ok


@pytest.mark.parametrize('mention,name',[
 ('张帆','张芳'),('王建','王将'),('黄光','黄关'),('李静','李进'),
 ('林森','林生'),('陈成','陈晨'),('程程','陈晨'),
])
def test_near_toned_pairs(mention,name):
 """Recognize the supported tone-preserving nasal and retroflex name pairs."""
 from app.person_phonetics import near_basis
 assert near_basis(mention,name)=='near_nasal_retroflex_toned'


@pytest.mark.parametrize('mention,name',[
 ('陈国南','陈国蓝'),('张安','张昂'),('程静森','陈进生'),
])
def test_excluded_pairs(mention,name):
 """Exclude unsupported consonant changes and combinations from automatic near matching."""
 from app.person_phonetics import near_basis
 assert near_basis(mention,name) is None


@pytest.mark.parametrize('names,expected,rule',[
 (('张芳','测试别名'),'张芳','near_nasal_retroflex_unique_id_auto'),
 (('张凡','张芳'),'张凡','compatible_toned_unique_id_auto'),
 (('张帆','张芳'),'张帆','exact_name_unique_id_auto'),
])
def test_unique_and_priority(pilot,names,expected,rule):
 """Bind the unique highest-priority identity once and record the selected match rule."""
 install(pilot,names)
 c,r,calls,_=flow(pilot,'请张帆完成合成检查，不设截止时间。','张帆')
 assert r['workflow']['state']=='succeeded',r['workflow']
 assert r['instruction']['resources'][0]['assignee']['name']==expected
 from app.models import Session,Record
 from app.service import unpack
 from sqlalchemy import select
 with Session() as db:
  audit=[unpack(a)['details'] for a in db.scalars(select(Record).where(Record.kind=='audit')) if unpack(a).get('event')=='person_identity_resolved']
 assert len(audit)==1 and audit[0]['match_rule']==rule
 # The audit rule must identify the actual winning identity match, not merely the near-name fallback.
 assert audit[0]['automatic_binding'] is True
 assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1 and calls==['asr','model']


@pytest.mark.parametrize('names,mention,expected',[
 (('张芳','张方'),'张帆',{'张芳','张方'}),
 (('陈国蓝','测试别名'),'陈国南',{'陈国蓝'}),
])
def test_ambiguous_or_n_l_remains_manual(pilot,names,mention,expected):
 """Require manual selection for ambiguous near names or unsupported n/l substitutions."""
 install(pilot,names)
 c,r,calls,_=flow(pilot,'请'+mention+'完成合成检查，不设截止时间。',mention)
 assert r['workflow']['code']=='PERSON_SELECTION_REQUIRED' and r['instruction'] is None
 g=ok(c.get('/api/v1/leader/person-selections/'+r['id']))
 assert {p['name'] for p in g['candidates']}==expected
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[] and calls==['asr','model']
