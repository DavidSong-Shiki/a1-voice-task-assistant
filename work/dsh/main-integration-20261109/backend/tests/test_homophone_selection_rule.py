"""Test user rules through 2026-11-26 using fake recording and text providers.
Homophone ambiguity is counted company-wide. A spoken department orders its
people first but never narrows the homophone count or selects among homophones.
A literal name or verified alias with another company homophone requires
explicit selection. Pilot state and synthetic directory variants cover both
recording and text-command paths without real dispatch.
"""
import pytest

from test_employee_lifecycle_events import outboxes
from test_leader_console import ok
from test_live_model_author import setup_live, speak
from test_personal_pilot import pilot
from test_recording_dispatch_coverage import action, plan, tasks
from test_text_dispatch import (TextDirectory, final_text, post_text, setup_text,
                                text_plan)

L = '/api/v1/leader'


def person_id(pilot, userid):
    """Derive the stable synthetic user ID within the pilot organization."""
    from app.enterprise_directory import stable_id
    return stable_id('user', pilot.cfg['organization_id'], userid)


def test_single_company_homophone_without_department_binds(pilot, tmp_path):
    """Bind the sole company homophone without requiring a department or creating an outbox."""
    lab = setup_live(pilot, tmp_path, plan_factory=lambda text: plan(
        action('检查设备电源', text, person='李晓锋')))
    item = speak(lab, '请李晓锋检查设备电源。')
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    created, = tasks(lab, item)
    assert created['assignee']['id'] == person_id(pilot, 'synthetic-c')
    assert outboxes() == []


def test_single_company_homophone_with_matching_department_binds(pilot, tmp_path):
    """Bind the sole company homophone with compatible department evidence."""
    text = '请仓储部李晓锋检查设备电源。'
    entry = action('检查设备电源', text, person='李晓锋')
    entry['department_mention'] = '仓储部'
    lab = setup_live(pilot, tmp_path, plan_factory=lambda _: plan(entry))
    item = speak(lab, text)
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    created, = tasks(lab, item)
    assert created['assignee']['id'] == person_id(pilot, 'synthetic-c')
    assert outboxes() == []


def test_two_company_homophones_with_department_require_selection(pilot, tmp_path):
    """Order the spoken department first while retaining both company homophones for selection."""
    text = '请采购部王志铭清点备用物料。'
    entry = action('清点备用物料', text, person='王志铭')
    entry['department_mention'] = '采购部'
    lab = setup_live(pilot, tmp_path, plan_factory=lambda _: plan(entry))
    item = speak(lab, text)
    assert item['workflow']['state'] == 'needs_attention'
    assert item['workflow']['code'] == 'PERSON_SELECTION_REQUIRED'
    assert item['dispatch']['resource_ids'] == []
    group = ok(lab['c'].get(f'{L}/person-selections/{item["id"]}'))
    # The spoken department's person is listed first, but the company-wide
    # second homophone remains a real candidate: nothing is auto-selected.
    assert [candidate['id'] for candidate in group['candidates']] == [
        person_id(pilot, 'synthetic-b'), person_id(pilot, 'synthetic-a')]
    assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items'] == []
    assert outboxes() == []


def test_two_company_homophones_without_department_require_selection(pilot, tmp_path):
    """Expose both company homophones and create no task until selection."""
    text = '请王志铭清点备用物料。'
    lab = setup_live(pilot, tmp_path, plan_factory=lambda _: plan(
        action('清点备用物料', text, person='王志铭')))
    item = speak(lab, text)
    assert item['workflow']['code'] == 'PERSON_SELECTION_REQUIRED'
    group = ok(lab['c'].get(f'{L}/person-selections/{item["id"]}'))
    assert {candidate['id'] for candidate in group['candidates']} == {
        person_id(pilot, 'synthetic-a'), person_id(pilot, 'synthetic-b')}
    assert item['dispatch']['resource_ids'] == []
    assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items'] == []


def test_two_literal_names_with_department_bind_that_department(pilot, tmp_path):
    """Resolve identical literal names using the explicitly named department."""
    text = '请安装部王志明清点备用物料。'
    entry = action('清点备用物料', text, person='王志明')
    entry['department_mention'] = '安装部'
    lab = setup_live(pilot, tmp_path, plan_factory=lambda _: plan(entry))
    item = speak(lab, text)
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    created, = tasks(lab, item)
    assert created['assignee']['id'] == person_id(pilot, 'synthetic-a')


def test_unique_literal_name_binds_even_when_model_flags_uncertainty(pilot, tmp_path):
    """Bind a company-unique literal name despite the model's person-uncertainty flag."""
    lab = setup_live(pilot, tmp_path, attention=True)
    item = speak(lab, '请李晓峰完成合成检查，不设截止时间。')
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    assert 'person_selection' not in item['workflow']
    created, = tasks(lab, item)
    assert created['assignee']['id'] == person_id(pilot, 'synthetic-c')


def test_literal_name_with_company_homophone_requires_selection(pilot, tmp_path):
    """Require selection for a literal name when another company identity is a homophone."""
    extra = ({'userid': 'synthetic-feng', 'name': '李晓锋'},)
    lab = setup_live(pilot, tmp_path, extra_install_members=extra,
                     plan_factory=lambda text: plan(action('检查设备电源', text)))
    item = speak(lab, '请李晓峰检查设备电源。')
    assert item['workflow']['code'] == 'PERSON_SELECTION_REQUIRED', item['workflow']
    group = ok(lab['c'].get(f'{L}/person-selections/{item["id"]}'))
    assert {candidate['name'] for candidate in group['candidates']} == {'李晓峰', '李晓锋'}
    assert item['dispatch']['resource_ids'] == []
    assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items'] == []


class HomophoneTextDirectory(TextDirectory):
    """Supply repeated names across departments for text-command ambiguity tests."""
    async def members(self, department, cursor):
        """Return the same synthetic name in two departments and an unrelated third member."""
        people = {'2': [{'userid': 'text-a', 'name': '宋政良'}],
                  '3': [{'userid': 'text-b', 'name': '宋政良'}],
                  '4': [{'userid': 'wang-a', 'name': '王志明'}]}
        return {'list': people.get(department, []), 'has_more': False}


def test_text_dispatch_two_homophones_with_department_requires_selection(pilot, tmp_path, monkeypatch):
    """Keep text commands pending when a department still leaves two company homophones."""
    import test_text_dispatch as text_module
    monkeypatch.setattr(text_module, 'TextDirectory', HomophoneTextDirectory)
    lab = setup_text(pilot, tmp_path, plan_factory=lambda text: text_plan(
        text, assignee='宋正良', department='安装部'))
    c = lab['c']
    result = final_text(c, post_text(c, '请安装部宋正良完成合成检查，不设截止时间。'))
    assert result['state'] == 'needs_attention', result
    assert result['code'] == 'PERSON_SELECTION_REQUIRED'
    assert result['workflow']['code'] == 'PERSON_SELECTION_REQUIRED'
    assert result['resources'] == []
    assert ok(c.get('/api/v1/demo-mvp/tasks'))['items'] == []
    assert len(lab['calls']) == 1


@pytest.mark.parametrize('blocked',[False,True])
def test_alias_does_not_mask_company_homophone(pilot,blocked):
    """Count company homophones despite aliases or disabled assignment permissions."""
    import asyncio
    from test_enterprise_directory_author import Reader,grant
    from app.enterprise_directory import sync
    from test_directory_recipient_author import flow
    class Aliases(Reader):
        """Add synthetic aliases to exercise alias and company-homophone precedence."""
        async def members(self,department,cursor):
            """Give one synthetic member a literal name and another its homophone plus a matching alias."""
            page=await super().members(department,cursor)
            for member in page['list']:
                member['name']='陈宇' if member['userid']=='synthetic-u1' else '陈雨'
                if member['userid']=='synthetic-u2':member['aliases']=['陈宇']
            return page
    grant(pilot)
    asyncio.run(sync(Aliases(pilot.cfg['organization_id'])))
    # Assignment restrictions must not remove this identity from the company homophone count.
    if blocked:
        from test_admin_center import grant as admin_grant,A
        admin_grant(pilot)
        c=pilot.login()[0]
        hidden=person_id(pilot,'synthetic-u2')
        ok(c.patch(A+'/members/'+hidden,json={'version':0,'enabled':False,'handover_mode':'keep'}))
    c,item,_,_=flow(pilot,'请陈宇完成合成检查，不设截止时间。','陈宇')
    assert item['workflow']['code']=='PERSON_SELECTION_REQUIRED',item['workflow']
    group=ok(c.get(f'{L}/person-selections/{item["id"]}'))
    assert [p['name'] for p in group['candidates']]==(['陈宇'] if blocked else ['陈宇','陈雨'])
    assert len({p['id'] for p in group['candidates']})==len(group['candidates'])
    assert all('aliases' not in p for p in group['candidates'])
    assert item['instruction'] is None
    assert ok(c.get('/api/v1/demo-mvp/tasks'))['items']==[]


def test_plain_alias_without_homophone_still_auto(pilot):
    """Automatically bind a plain alias when no competing company homophone exists."""
    import asyncio
    from test_enterprise_directory_author import Reader,grant
    from app.enterprise_directory import sync
    from test_directory_recipient_author import flow
    class Aliases(Reader):
        """Add a plain alias to one synthetic member without changing directory names."""
        async def members(self,department,cursor):
            """Attach the plain alias to the first synthetic member and preserve other fields."""
            page=await super().members(department,cursor)
            for member in page['list']:
                if member['userid']=='synthetic-u1':member['aliases']=['小甲']
            return page
    grant(pilot)
    asyncio.run(sync(Aliases(pilot.cfg['organization_id'])))
    c,item,_,_=flow(pilot,'请小甲完成合成检查，不设截止时间。','小甲')
    assert item['workflow']['state']=='succeeded',item['workflow']
    assert item['instruction']['resources'][0]['assignee']['id']==person_id(pilot,'synthetic-u1')
    assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1


@pytest.mark.parametrize('literal_homophone',[False,True])
def test_text_relaxed_auto_and_literal_company_homophone(pilot,tmp_path,monkeypatch,literal_homophone):
    """Audit unique relaxed text binding but require selection for literal company homophones."""
    import test_text_dispatch as text_module
    from sqlalchemy import select
    from app.models import Session,Record
    from app.service import unpack
    class Names(TextDirectory):
        """Supply either an ambiguous homophone pair or a unique relaxed-match pair."""
        async def members(self,department,cursor):
            """Return two department-specific names chosen for relaxed matching or homophone ambiguity."""
            names=('陈宇','陈雨') if literal_homophone else ('劳静','测试别名')
            people={'2':[{'userid':'text-a','name':names[0]}],
                    '3':[{'userid':'text-b','name':names[1]}]}
            return {'list':people.get(department,[]),'has_more':False}
    monkeypatch.setattr(text_module,'TextDirectory',Names)
    mention='陈宇' if literal_homophone else '饶静'
    lab=setup_text(pilot,tmp_path,plan_factory=lambda text:text_plan(text,assignee=mention))
    c=lab['c']
    result=final_text(c,post_text(c,'请'+mention+'完成合成检查，不设截止时间。'))
    created=ok(c.get('/api/v1/demo-mvp/tasks'))['items']
    with Session() as db:
        audit=[unpack(a)['details'] for a in db.scalars(select(Record).where(Record.kind=='audit'))
               if unpack(a).get('event')=='person_identity_resolved']
        from app.directory_recipients import current_roster
        assert all(set(p)=={'id','name'} for p in current_roster(db)['company_people'])
    if literal_homophone:
        assert result['code']=='PERSON_SELECTION_REQUIRED',result
        assert result['resources']==[] and created==[] and audit==[]
    else:
        assert result['state']=='succeeded',result
        assert len(created)==1 and created[0]['assignee']['name']=='劳静'
        assert len(audit)==1 and audit[0]['match_rule']=='near_rl_unique_id_auto'
        assert audit[0]['automatic_binding'] is True and audit[0]['origin']=='keyboard_text'
        # Internal company-wide comparison data must not leak through returned audit details.
        assert 'company_people' not in str(audit)
    assert len(lab['calls'])==1
