"""Test authorized fuzzy pronunciation rules with fictional directory names.
install and flow provide fresh pilot state, synthetic directory data and fake
speech/model results; direct phonetic helpers check dictionary boundaries.
Automatic binding requires rule-specific uniqueness and compatible evidence;
company ambiguity must include people excluded from assignable candidates.
"""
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
 """Match only the parameterized pronunciation combinations permitted by the fuzzy rule."""
 from app.person_phonetics import fuzzy_basis
 assert fuzzy_basis(mention,name)==basis


@pytest.mark.parametrize('mention,names,expected,rule',[
 ('张伟',('张威','测试别名'),'张威','fuzzy_tone_unique_id_auto'),
 ('饶静',('劳静','测试别名'),'劳静','near_rl_unique_id_auto'),
 ('黄明',('方明','测试别名'),'方明','fuzzy_fh_unique_id_auto'),
 ('张伟',('张伟','张威'),'张伟','exact_name_unique_id_auto'),
 ('张芳',('张帆','张访'),'张帆','near_nasal_retroflex_unique_id_auto'),
])
def test_automatic_and_priority(pilot,mention,names,expected,rule):
 """Create one task with the expected priority rule and automatic-binding audit."""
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
 ('刘洋',('牛洋','测试别名'),{'牛洋'}),
 ('张安',('张昂','测试别名'),{'张昂'}),
])
def test_manual_candidates(pilot,mention,names,expected):
 """Expose the expected candidate names without creating a task when selection is required."""
 install(pilot,names)
 c,r,calls,_=flow(pilot,'请'+mention+'完成合成检查，不设截止时间。',mention)
 assert r['workflow']['code']=='PERSON_SELECTION_REQUIRED' and r['instruction'] is None
 g=ok(c.get('/api/v1/leader/person-selections/'+r['id']))
 assert {p['name'] for p in g['candidates']}==expected
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[] and calls==['asr','model']


def test_fh_plus_tone_never_automatically_assigns(pilot):
 """Keep combined initial and tone differences out of automatic assignment."""
 install(pilot,('方敏','测试别名'))
 c,r,calls,_=flow(pilot,'请黄明完成合成检查，不设截止时间。','黄明')
 assert r['workflow']['state']=='needs_attention' and r['instruction'] is None
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[] and calls==['asr','model']


def test_wrong_department_never_automatically_assigns(pilot):
 """Prevent automatic assignment when the spoken department does not match."""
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
 """Distinguish suggestion-only initial changes from higher-priority pronunciation rules."""
 from app.person_phonetics import identity_basis,near_basis,suggestion_basis,fuzzy_basis,RULE_VERSION
 for mention,name in [('饶静','劳静'),('刘洋','牛洋')]:
  assert near_basis(mention,name) is None
  assert suggestion_basis(mention,name)=='near_pronunciation_dictionary_requires_explicit_owner_selection'
 assert near_basis('张芳','张帆')=='near_nasal_retroflex_toned'
 assert identity_basis('张芳','张访') is None and near_basis('张芳','张访') is None
 assert fuzzy_basis('张芳','张访')=='fuzzy_tone_unique'
 assert RULE_VERSION=='pypinyin-0.54.0-tone3-compatible-unique-id-auto-v6-rl-toneless'


def test_relaxed_basis_boundaries():
 """Limit relaxed matching by initial pair, name length and dictionary compatibility."""
 from app.person_phonetics import relaxed_basis,fuzzy_basis,identity_basis,suggestion_basis
 assert relaxed_basis('饶静','劳静')=='near_rl'
 assert relaxed_basis('刘洋','牛洋') is None
 assert relaxed_basis('张安','张昂') is None
 assert fuzzy_basis('许世','徐诗') is None and identity_basis('许世','徐诗') is None
 assert suggestion_basis('许世','徐诗')=='homophone_dictionary_requires_explicit_owner_selection'
 assert relaxed_basis('许世','徐诗')=='toneless_homophone'
 assert suggestion_basis('许世涵','徐诗涵')=='homophone_dictionary_requires_explicit_owner_selection'
 assert relaxed_basis('许世涵','徐诗涵') is None


def test_toneless_homophone_unique_auto(pilot):
 """Automatically bind a unique permitted toneless homophone and audit the active rule version."""
 from app.person_phonetics import RULE_VERSION
 install(pilot,('徐诗','测试别名'))
 c,r,calls,_=flow(pilot,'请许世完成合成检查，不设截止时间。','许世')
 assert r['workflow']['state']=='succeeded',r['workflow']
 assert r['instruction']['resources'][0]['assignee']['name']=='徐诗'
 from app.models import Session,Record
 from app.service import unpack
 with Session() as db:
  audit=[unpack(a)['details'] for a in db.scalars(select(Record).where(Record.kind=='audit')) if unpack(a).get('event')=='person_identity_resolved']
 assert len(audit)==1 and audit[0]['match_rule']=='toneless_homophone_unique_id_auto'
 assert audit[0]['rule_version']==RULE_VERSION and audit[0]['automatic_binding'] is True
 assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1 and calls==['asr','model']


@pytest.mark.parametrize('other',['劳景','饶佳'])
def test_rl_not_unique_requires_selection(pilot,other):
 """Require selection when a second relaxed or edit-distance candidate prevents uniqueness."""
 from app.person_phonetics import relaxed_basis,suggestion_basis
 from app.local_person_candidates import distance
 if other=='劳景':
  assert relaxed_basis('饶静',other)=='near_rl'
 else:
  assert suggestion_basis('饶静',other) is None and distance('饶静',other)==1
 install(pilot,('劳静',other))
 c,r,calls,_=flow(pilot,'请饶静完成合成检查，不设截止时间。','饶静')
 assert r['workflow']['code']=='PERSON_SELECTION_REQUIRED' and r['instruction'] is None
 g=ok(c.get('/api/v1/leader/person-selections/'+r['id']))
 assert {p['name'] for p in g['candidates']}=={'劳静',other}
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[] and calls==['asr','model']


def test_rl_auto_blocked_when_model_uncertain(pilot,tmp_path):
 """Require explicit selection for a relaxed match when the model marks the person uncertain."""
 from test_live_model_author import setup_live,speak
 from test_recording_dispatch_coverage import action,plan
 text='请饶静完成合成检查，不设截止时间。'
 entry=action('完成合成检查',text,person='饶静')
 entry['missing_fields']=['assignee']
 lab=setup_live(pilot,tmp_path,extra_install_members=({'userid':'synthetic-lao','name':'劳静'},),
                plan_factory=lambda _:plan(entry,attention=True))
 r=speak(lab,text)
 assert r['workflow']['code']=='PERSON_SELECTION_REQUIRED',r['workflow']
 from app.models import Session,Record
 from app.service import unpack
 with Session() as db:
  resolution=unpack(db.get(Record,r['id']))['workflow']['person_selection']['resolution']
 assert resolution['code']=='PERSON_EVIDENCE_NOT_UNIQUE'
 assert resolution['basis']==['model_person_uncertainty_requires_explicit_owner_selection']
 assert resolution['automatic_binding'] is False and resolution['selected_id'] is None
 assert r['dispatch']['resource_ids']==[]
 assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items']==[]
 assert len(lab['calls'])==1 and len(lab['asr_calls'])==1


def test_relaxed_department_mismatch_not_auto(pilot):
 """Reject relaxed binding when department evidence conflicts with the directory."""
 install(pilot,('劳静','测试别名'))
 text='请合成空部门饶静完成合成检查，不设截止时间。'
 c,r,calls,_=flow(pilot,text,'饶静',department_mention='合成空部门')
 assert r['workflow']['state']=='needs_attention' and r['instruction'] is None
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[] and calls==['asr','model']
 from app.models import Session
 from app.personal_auth import user
 from app.directory_recipients import resolve_entries
 from fastapi import HTTPException
 with Session() as db:
  with pytest.raises(HTTPException) as error:
   resolve_entries(db,user(pilot.cfg),text,[{}],mention='饶静')
 assert error.value.detail=='PERSON_RESOLUTION_REQUIRED'


@pytest.mark.parametrize('mention,target,other',[
 ('饶静','劳静','饶佳'),
 ('许世','徐诗','许佳'),
])
def test_relaxed_counts_company_not_assignable_only(pilot,mention,target,other):
 """Count disabled company identities for ambiguity without exposing them as assignable candidates."""
 from app.models import Session
 from app.directory_recipients import current_roster
 from app.local_person_candidates import distance
 from app.person_phonetics import relaxed_basis
 from test_admin_center import grant,A
 c=install(pilot,(target,other))
 assert relaxed_basis(mention,target) in ('near_rl','toneless_homophone')
 assert distance(mention,other)==1
 with Session() as db:
  blocked=next(p['id'] for p in current_roster(db)['people'] if p['name']==other)
 grant(pilot)
 ok(c.patch(A+'/members/'+blocked,json={'version':0,'enabled':False,'handover_mode':'keep'}))
 with Session() as db:
  roster=current_roster(db)
  assert blocked not in {p['id'] for p in roster['people']}
  # Disabled assignment permission must not erase an identity from company-wide ambiguity checks.
  assert blocked in {p['id'] for p in roster['company_people']}
  assert all(set(p)=={'id','name','aliases'} for p in roster['company_people'])
 c,r,calls,_=flow(pilot,'请'+mention+'完成合成检查，不设截止时间。',mention)
 assert r['workflow']['code']=='PERSON_SELECTION_REQUIRED' and r['instruction'] is None
 g=ok(c.get('/api/v1/leader/person-selections/'+r['id']))
 assert {p['name'] for p in g['candidates']}=={target}
 assert blocked not in {p['id'] for p in g['candidates']}
 assert 'company_people' not in str(g)
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[] and calls==['asr','model']


def test_relaxed_basis_dictionary_possible_readings():
 """Accept permitted dictionary readings without treating them as verified personal pronunciations."""
 from app.person_phonetics import relaxed_basis
 # 字典可能读音匹配，不是经核实的人名发音。
 assert relaxed_basis('若静','乐静')=='near_rl'
 assert relaxed_basis('饶长','劳常')=='near_rl'
