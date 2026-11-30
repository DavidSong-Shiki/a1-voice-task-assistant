"""Test multi-recipient recording dispatch through the personal pilot API.
The pilot and setup_live helpers provide temporary state and fake model/directory data.
Distinct recipients must keep their tasks; unresolved identities must save none.
Outbox assertions ensure these synthetic dispatches do not queue external messages.
"""
import pytest
import pytest
from test_recording_dispatch_coverage import action,plan,tasks
from test_live_model_author import setup_live,speak
from test_personal_pilot import pilot
from test_employee_lifecycle_events import outboxes

def test_two_distinct_recipients_keep_their_own_tasks(pilot,tmp_path):
    """Two resolved recipients must receive their own tasks without queued messages."""
    first='请李晓峰检查设备电源'
    second='请安装部王志明清点备用物料'
    a=action('检查设备电源',first)
    b=action('清点备用物料',second,person='王志明');b['department_mention']='安装部'
    lab=setup_live(pilot,tmp_path,plan_factory=lambda _:plan(a,b))
    item=speak(lab,first+'；'+second+'。')
    assert item['workflow']['state']=='succeeded',item['workflow']
    made=tasks(lab,item)
    from app.enterprise_directory import stable_id
    org=pilot.cfg['organization_id']
    assert {x['title']:x['assignee']['id'] for x in made}=={
        '检查设备电源':stable_id('user',org,'synthetic-c'),
        '清点备用物料':stable_id('user',org,'synthetic-a'),
    }
    assert outboxes()==[]


@pytest.mark.parametrize(('person','department','extra'), [
    ('王志明', None, ()),
    ('王志明', '安装部', ({'userid':'another-install','name':'王志明'},)),
    ('王志铭', '安装部', ()),
])
def test_department_must_resolve_identity_without_homophone_collision(pilot,tmp_path,person,department,extra):
    """Missing, duplicate or homophonic identities must require selection without dispatch."""
    first='请李晓峰检查设备电源'
    second=f'请{department or ""}{person}清点备用物料'
    second_action=action('清点备用物料',second,person=person)
    second_action['department_mention']=department
    lab=setup_live(pilot,tmp_path,extra_install_members=extra,
                   plan_factory=lambda _:plan(action('检查设备电源',first),second_action))
    item=speak(lab,first+'；'+second+'。')
    # One unresolved action blocks the whole multi-action dispatch to avoid partial assignment.
    assert item['workflow']['code']=='MULTI_ACTION_2_PERSON_SELECTION_REQUIRED',item['workflow']
    assert item['dispatch']['resource_ids']==[] and outboxes()==[]
