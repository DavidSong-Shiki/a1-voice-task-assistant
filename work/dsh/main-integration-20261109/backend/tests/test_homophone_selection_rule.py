"""User rule 2026-11-15: homophone ambiguity is counted company-wide.

A spoken department only orders that department's people first; it never
narrows the homophone count and never auto-selects. A literal name or verified
alias always wins over a homophone. Both the recording path and the text-command
path are covered.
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
    from app.enterprise_directory import stable_id
    return stable_id('user', pilot.cfg['organization_id'], userid)


def test_single_company_homophone_without_department_binds(pilot, tmp_path):
    lab = setup_live(pilot, tmp_path, plan_factory=lambda text: plan(
        action('检查设备电源', text, person='李晓锋')))
    item = speak(lab, '请李晓锋检查设备电源。')
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    created, = tasks(lab, item)
    assert created['assignee']['id'] == person_id(pilot, 'synthetic-c')
    assert outboxes() == []


def test_single_company_homophone_with_matching_department_binds(pilot, tmp_path):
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
    text = '请安装部王志明清点备用物料。'
    entry = action('清点备用物料', text, person='王志明')
    entry['department_mention'] = '安装部'
    lab = setup_live(pilot, tmp_path, plan_factory=lambda _: plan(entry))
    item = speak(lab, text)
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    created, = tasks(lab, item)
    assert created['assignee']['id'] == person_id(pilot, 'synthetic-a')


def test_unique_literal_name_binds_even_when_model_flags_uncertainty(pilot, tmp_path):
    lab = setup_live(pilot, tmp_path, attention=True)
    item = speak(lab, '请李晓峰完成合成检查，不设截止时间。')
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    assert 'person_selection' not in item['workflow']
    created, = tasks(lab, item)
    assert created['assignee']['id'] == person_id(pilot, 'synthetic-c')


def test_literal_name_beats_company_homophone(pilot, tmp_path):
    extra = ({'userid': 'synthetic-feng', 'name': '李晓锋'},)
    lab = setup_live(pilot, tmp_path, extra_install_members=extra,
                     plan_factory=lambda text: plan(action('检查设备电源', text)))
    item = speak(lab, '请李晓峰检查设备电源。')
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    created, = tasks(lab, item)
    assert created['assignee']['id'] == person_id(pilot, 'synthetic-c')


class HomophoneTextDirectory(TextDirectory):
    async def members(self, department, cursor):
        people = {'2': [{'userid': 'text-a', 'name': '宋政良'}],
                  '3': [{'userid': 'text-b', 'name': '宋政良'}],
                  '4': [{'userid': 'wang-a', 'name': '王志明'}]}
        return {'list': people.get(department, []), 'has_more': False}


def test_text_dispatch_two_homophones_with_department_requires_selection(pilot, tmp_path, monkeypatch):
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
