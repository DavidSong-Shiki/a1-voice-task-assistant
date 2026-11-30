"""Test authorized homophone identity rules over fresh synthetic pilot state.
install supplies renamed directory members and flow uses fake speech/model providers.
Identity binding must preserve source evidence, stable-ID uniqueness and current
roster revisions; unsafe or ambiguous evidence must require manual selection.
"""
import asyncio,json,copy,hashlib
from uuid import uuid4
import pytest
from sqlalchemy import select
from test_personal_pilot import pilot
from test_enterprise_directory_author import Reader,grant
from test_directory_recipient_author import flow
from test_leader_console import ok
L='/api/v1/leader'

def install(pilot,names=('宋政良','陈国南')):
 """Synchronize the requested synthetic names and return the pilot's leader client."""
 from app.enterprise_directory import sync
 class Names(Reader):
  """Replace fixture member names while preserving their stable identities and memberships."""
  async def members(self,department,cursor):
   """Return a fixture page with each member's configured synthetic name."""
   page=await super().members(department,cursor)
   for p in page['list']:p['name']=names[0 if p['userid']=='synthetic-u1' else 1]
   return page
 grant(pilot);asyncio.run(sync(Names(pilot.cfg['organization_id'])))
 return pilot.login()[0]


def test_tone_sets_require_intersection_at_every_position():
 """Require compatible toned readings at every character position for identity matching."""
 from app.person_phonetics import identity_basis
 assert identity_basis('宋正良','宋政良')=='strict_toned_homophone'
 assert identity_basis('曾国良','增国梁')=='compatible_toned_homophone'
 assert identity_basis('单明','善明')=='compatible_toned_homophone'
 assert identity_basis('夕燕飞','习艳飞') is None
 assert identity_basis('陈国南','陈国蓝') is None
 assert identity_basis('张子鸣','张之鸣') is None


def test_single_strict_homophone_multi_department_auto_audits_raw_source(pilot):
 """Bind one multi-department homophone identity while preserving raw evidence and audit hashes."""
 install(pilot);text='请宋正良完成合成验收清单检查，不设截止时间。'
 c,r,calls,_=flow(pilot,text,'宋正良',task_text='完成合成验收清单检查')
 assert r['workflow']['state']=='succeeded' and not r['workflow'].get('person_selection')
 tasks=ok(c.get('/api/v1/demo-mvp/tasks'))['items'];assert len(tasks)==1
 assert tasks[0]['assignee']['name']=='宋政良' and len(tasks[0]['assignee']['departments'])==2
 from app.models import Session,Record
 from app.service import unpack
 with Session() as db:
  v=unpack(db.get(Record,r['id']));assert v['workflow']['asr_result']['text']==text
  assert v['workflow']['model_result']['plan']['actions'][0]['assignee_mention']=='宋正良'
  audit=[unpack(a)['details'] for a in db.scalars(select(Record).where(Record.kind=='audit')) if unpack(a).get('event')=='person_identity_resolved']
  assert len(audit)==1 and audit[0]['automatic_binding'] is True
  assert audit[0]['original_mention']=='宋正良' and audit[0]['selected_id']==tasks[0]['assignee']['id']
  assert audit[0]['directory_revision'] and audit[0]['authorization_revision'] and audit[0]['rule_version'].endswith('auto-v6-rl-toneless')
  # Hash the untouched source so identity normalization remains traceable.
  assert audit[0]['original_text_sha256']==hashlib.sha256(text.encode()).hexdigest()
 assert calls==['asr','model'] and ok(c.get('/api/v1/demo-mvp/notifications'))['items']==[]


@pytest.mark.parametrize(('names','mention'),[(('宋政良','宋政良'),'宋政良'),(('陈雨','陈羽'),'陈宇')])
def test_multiple_stable_ids_pending_even_with_narrowed_upstream(pilot,monkeypatch,names,mention):
 """Use the complete roster to require selection despite a narrowed upstream member list."""
 c=install(pilot,names)
 from app import auth
 from app.directory_recipients import current_roster
 from app.models import Session
 with Session() as db:people=current_roster(db)['people']
 # Simulate an upstream exact resolver narrowed to one ID; formal full roster is still two.
 monkeypatch.setattr(auth,'members',lambda db:[people[-1]])
 c,r,calls,_=flow(pilot,'请'+mention+'完成合成检查，不设截止时间。',mention)
 assert r['workflow']['code']=='PERSON_SELECTION_REQUIRED' and r['instruction'] is None
 g=ok(c.get(L+'/person-selections/'+r['id']));assert len({p['id'] for p in g['candidates']})==2
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[] and calls==['asr','model']


@pytest.mark.parametrize('mention,name',[('陈国南','陈国蓝'),('张子鸣','张之鸣')])
def test_near_edit_or_different_tone_still_manual(pilot,mention,name):
 """Keep nonidentity spelling variants in manual selection even with one candidate."""
 install(pilot,(name,'测试别名'))
 c,r,calls,_=flow(pilot,'请'+mention+'完成合成检查，不设截止时间。',mention)
 assert r['workflow']['code']=='PERSON_SELECTION_REQUIRED' and r['instruction'] is None
 g=ok(c.get(L+'/person-selections/'+r['id']));assert len(g['candidates'])==1
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]


@pytest.mark.parametrize('text,mention',[('请周大勇完成合成检查，不设截止时间。','周大勇'),('不要让宋正良完成合成检查，不设截止时间。','宋正良'),('如果批准，请宋正良完成合成检查，不设截止时间。','宋正良')])
def test_no_candidate_negative_or_conditional_never_creates_task(pilot,text,mention):
 """Create no task for absent candidates, negative instructions or conditional instructions."""
 install(pilot);c,r,calls,_=flow(pilot,text,mention)
 assert r['workflow']['state']=='needs_attention' and r['instruction'] is None
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[] and calls==['asr','model']


def test_stale_directory_or_wrong_selected_id_rejected(pilot):
 """Reject saved selections bound to another recipient or an obsolete roster revision."""
 c=install(pilot)
 from app.models import Session
 from app.directory_recipients import resolve_entries,current_roster
 from app.personal_auth import user
 from fastapi import HTTPException
 with Session() as db:
  roster=current_roster(db);other=next(p for p in roster['people'] if p['name']=='陈国南')
  bad={'employee_id':other['id'],'roster_revision':roster['revision'],'authorization_revision':roster['authorization_revision']}
  with pytest.raises(HTTPException):resolve_entries(db,user(pilot.cfg),'请宋正良完成合成检查，不设截止时间。',[{}],saved=bad,mention='宋正良')
  bad['roster_revision']='0'*64
  with pytest.raises(HTTPException):resolve_entries(db,user(pilot.cfg),'请宋正良完成合成检查，不设截止时间。',[{}],saved=bad,mention='宋正良')


def test_same_id_duplicate_department_rows_are_one_person():
 """Merge memberships for one stable identity and reject cross-organization identity conflicts."""
 from app.person_phonetics import unique_people
 a={'id':'id-a','name':'宋政良','identity_organization_id':'corp','identity_evidence':'dingtalk_readonly','departments':[{'id':'a','name':'部门甲'}]}
 b=copy.deepcopy(a);b['departments']=[{'id':'b','name':'部门乙'}]
 # Merge memberships only when stable identity and organization agree.
 people=unique_people([a,b]);assert len(people)==1 and len(people[0]['departments'])==2
 bad=copy.deepcopy(b);bad['identity_organization_id']='other'
 with pytest.raises(ValueError,match='DIRECTORY_IDENTITY_CONFLICT'):unique_people([a,bad])


def test_stale_full_directory_never_autobinds(pilot):
 """Reject automatic recipient resolution when the complete directory has expired."""
 install(pilot)
 from app.models import Session,Record
 from app import enterprise_directory as d,demo_mvp as m
 from app.directory_recipients import resolve_entries
 from app.personal_auth import user
 from app.service import unpack
 from datetime import datetime,timezone,timedelta
 from fastapi import HTTPException
 with Session() as db:
  _,_,cv,_=d.current(db);row=db.get(Record,cv['current_snapshot_id']);v=unpack(row)
  v['expires_at']=(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat();m._cas(db,row,row.version,v);db.commit()
 with Session() as db:
  with pytest.raises(HTTPException,match='DIRECTORY_STALE'):resolve_entries(db,user(pilot.cfg),'请宋正良完成合成检查，不设截止时间。',[{}],mention='宋正良')


@pytest.mark.parametrize(('names','mention','expected'),[
 (('陈雨','测试别名'),'陈宇','陈雨'),
])
def test_compatible_unique_and_exact_priority(pilot,names,mention,expected):
 """Automatically bind the unique compatible homophone from the synthetic roster."""
 install(pilot,names)
 c,r,_,_=flow(pilot,'请'+mention+'完成合成检查，不设截止时间。',mention)
 assert r['workflow']['state']=='succeeded',r['workflow']
 assert r['instruction']['resources'][0]['assignee']['name']==expected


def test_literal_compatible_company_homophone_requires_selection(pilot):
 """Require selection when a literal name has another compatible company homophone."""
 install(pilot,('陈雨','陈宇'))
 c,r,calls,_=flow(pilot,'请陈宇完成合成检查，不设截止时间。','陈宇')
 assert r['workflow']['code']=='PERSON_SELECTION_REQUIRED' and r['instruction'] is None
 g=ok(c.get(L+'/person-selections/'+r['id']))
 assert {p['name'] for p in g['candidates']}=={'陈雨','陈宇'}
 assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[] and calls==['asr','model']
