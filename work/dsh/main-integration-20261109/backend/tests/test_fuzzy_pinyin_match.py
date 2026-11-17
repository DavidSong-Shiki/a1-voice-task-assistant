"""Authorized fuzzy rules over fictional names and isolated synthetic providers."""
import pytest
from sqlalchemy import select
from test_homophone_auto_rule import install
from test_personal_pilot import pilot
from test_directory_recipient_author import flow
from test_leader_console import ok


@pytest.mark.parametrize('mention,name,basis',[
 ('张伟','张威','fuzzy_tone_unique'),
 ('黄明','方明','fuzzy_fh'),
 ('黄明','方敏',None),
 ('胡晓明','符晓明',None),
 ('饶静','劳静',None),
 ('刘洋','牛洋',None),
 ('张安','张昂',None),
])
def test_fuzzy_boundaries(mention,name,basis):
 from app.person_phonetics import fuzzy_basis
 assert fuzzy_basis(mention,name)==basis


@pytest.mark.parametrize('mention,names,expected,rule',[
 ('张伟',('张威','测试别名'),'张威','fuzzy_tone_unique_id_auto'),
 ('黄明',('方明','测试别名'),'方明','fuzzy_fh_unique_id_auto'),
 ('张伟',('张伟','张威'),'张伟','exact_name_unique_id_auto'),
 ('张芳',('张帆','张访'),'张帆','near_nasal_retroflex_unique_id_auto'),
])
def test_automatic_and_priority(pilot,mention,names,expected,rule):
 install(pilot,names)
 c,r,calls,_=flow(pilot,'请'+mention+'完成合成检查，不设截止时间。',mention)
 assert r['workflow']['state']=='succeeded',r['workflow']
 assert r['instruction']['resources'][0]['assignee']['name']==expected
 from app.models import Session,Record
 from app.service import unpack
 with Session() as db:
  audit=[unpack(a)['details'] for a in db.scalars(select(Record).where(Record.kind=='audit')) if unpack(a).get('event')=='person_identity_resolved']
 assert len(audit)==1 and audit[0]['match_rule']==rule
 assert audit[0]['automatic_binding'] is True
 assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1 and calls==['asr','model']


@pytest.mark.parametrize('mention,names,expected',[
 ('张伟',('张威','章薇'),{'张威','章薇'}),
 ('胡晓明',('符晓明','测试别名'),{'符晓明'}),
 ('饶静',('劳静','测试别名'),{'劳静'}),
 ('刘洋',('牛洋','测试别名'),{'牛洋'}),
 ('张安',('张昂','测试别名'),{'张昂'}),
])
def test_manual_candidates(pilot,mention,names,expected):
 install(pilot,names)
 c,r,calls,_=flow(pilot,'请'+mention+'完成合成检查，不设截止时间。',mention)
 assert r['workflow']['code']=='PERSON_SELECTION_REQUIRED' and r['instruction'] is None
 g=ok(c.get('/api/v1/leader/person-selections/'+r['id']))
 assert {p['name'] for p in g['candidates']}==expected
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[] and calls==['asr','model']


def test_fh_plus_tone_never_automatically_assigns(pilot):
 install(pilot,('方敏','测试别名'))
 c,r,calls,_=flow(pilot,'请黄明完成合成检查，不设截止时间。','黄明')
 assert r['workflow']['state']=='needs_attention' and r['instruction'] is None
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[] and calls==['asr','model']


def test_wrong_department_never_automatically_assigns(pilot):
 install(pilot,('张威','测试别名'))
 c,r,calls,_=flow(pilot,'请合成空部门张伟完成合成检查，不设截止时间。','张伟')
 assert r['workflow']['state']=='needs_attention' and r['instruction'] is None
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[] and calls==['asr','model']
 # The workflow may stop at its model gate; also check the recipient rule itself.
 from app.models import Session
 from app.personal_auth import user
 from app.directory_recipients import resolve_entries
 with Session() as db:
  resolution=resolve_entries(db,user(pilot.cfg),'请合成空部门张伟完成合成检查，不设截止时间。',[{}],mention='张伟')
 assert resolution['automatic_binding'] is False and resolution['selected_id'] is None
 assert resolution['match_rule']=='multiple_compatible_ids_manual'


def test_candidate_only_initials_and_priority_readings():
 from app.person_phonetics import identity_basis,near_basis,suggestion_basis,fuzzy_basis,RULE_VERSION
 for mention,name in [('饶静','劳静'),('刘洋','牛洋')]:
  assert near_basis(mention,name) is None
  assert suggestion_basis(mention,name)=='near_pronunciation_dictionary_requires_explicit_owner_selection'
 assert near_basis('张芳','张帆')=='near_nasal_retroflex_toned'
 assert identity_basis('张芳','张访') is None and near_basis('张芳','张访') is None
 assert fuzzy_basis('张芳','张访')=='fuzzy_tone_unique'
 assert RULE_VERSION=='pypinyin-0.54.0-tone3-compatible-unique-id-auto-v5-fuzzy'
