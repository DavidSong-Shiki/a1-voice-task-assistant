"""Test natural instructions through the mocked formal-directory recording workflow.
Personal-pilot and setup_live fixtures supply synthetic ASR text, plans, and recipients.
Preserve grounded titles and deadlines, hold uncertain batches atomically, and avoid replay duplicates.
"""
import pytest

from test_employee_lifecycle_events import outboxes
from test_leader_console import ok, recording, upload
from test_live_model_author import L, setup_live, speak
from test_personal_pilot import pilot


def action(title, evidence, *, person='李晓峰', due=None):
    """Build a grounded synthetic action with optional recipient and deadline wording."""
    return {'category': 'execution', 'speech_act': 'direct', 'task_text': title,
            'assignee_mention': person, 'department_mention': None, 'due_text': due,
            'no_due': False, 'target_task_hint': None, 'missing_fields': [], 'evidence': [evidence]}


def plan(*actions, attention=False):
    """Wrap actions in the workbench schema with a selected attention flag."""
    return {'schema_version': 'workbench.1', 'needs_attention': attention, 'actions': list(actions)}


def tasks(lab, item):
    """Fetch dispatched task views in recording resource order."""
    return [ok(lab['c'].get(f'{L}/tasks/{identifier}')) for identifier in item['dispatch']['resource_ids']]


def test_merges_grounded_deliverable_despite_broad_attention_flag(pilot, tmp_path):
    """Merge grounded work and its deliverable into one located task despite broad attention."""
    due = '明天下午3点'
    source = f'李晓峰{due}到东区检查设备电源并提交记录。'
    lab = setup_live(pilot, tmp_path, plan_factory=lambda text: plan(
        action('检查设备电源', text, due=due), action('提交记录', text, due=due), attention=True))
    item = speak(lab, source)
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    created, = tasks(lab, item)
    assert created['title'] == '到东区检查设备电源并提交记录'
    assert created['due_at'] and not created['no_due']
    assert len(lab['calls']) == 2


def test_independent_commands_are_atomic_and_upload_replay_does_not_duplicate(pilot, tmp_path):
    """Create independent commands atomically and reuse their result on upload replay."""
    first = '请李晓峰检查设备电源'
    second = '请李晓峰清点备用物料'
    source = f'{first}；{second}。'
    lab = setup_live(pilot, tmp_path, plan_factory=lambda _: plan(
        action('检查设备电源', first), action('清点备用物料', second)))
    c = lab['c']
    lab['texts'].append(source)
    original = recording(c)
    ok(upload(c, original, key='multi-action-upload'))
    item = ok(c.get(f'{L}/recordings/{original["id"]}'))
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    created = tasks(lab, item)
    assert {task['title'] for task in created} == {'检查设备电源', '清点备用物料'}
    assert all(task['due_at'] is None and task['no_due'] for task in created)
    ok(upload(c, original, key='multi-action-upload'))
    assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items']) == 2
    # Upload replay must reuse durable processing results instead of invoking either provider again.
    assert len(lab['calls']) == len(lab['asr_calls']) == 1
    assert outboxes() == []


def test_ambiguous_second_person_holds_the_complete_batch(pilot, tmp_path):
    """Hold the complete batch when its second recipient needs selection."""
    first = '请李晓峰检查设备电源'
    second = '请王志明清点备用物料'
    lab = setup_live(pilot, tmp_path, plan_factory=lambda _: plan(
        action('检查设备电源', first), action('清点备用物料', second, person='王志明')))
    item = speak(lab, f'{first}；{second}。')
    assert item['workflow']['code'] == 'MULTI_ACTION_2_PERSON_SELECTION_REQUIRED', item['workflow']
    assert item['dispatch']['resource_ids'] == []
    assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items'] == []
    notices = ok(lab['c'].get(f'{L}/notifications'))['items']
    assert any(n['type'] == 'recording_review' and n['recording_id'] == item['id'] for n in notices)


@pytest.mark.parametrize(('source', 'title', 'person', 'attention', 'code'), [
    ('请李晓峰今晚检查设备电源。', '检查设备电源', '李晓峰', False, 'DEADLINE_UNRESOLVED'),
    ('请李晓峰检查一下。', '检查一下', '李晓峰', False, 'MODEL_ATTENTION_REQUIRED'),
    ('请李晓峰检查设备电源。', '检查设备电源', '李晓峰', True, 'MODEL_ATTENTION_REQUIRED'),
    ('不要李晓峰检查设备电源。', '检查设备电源', '李晓峰', False, 'NON_DIRECT_OR_UNCERTAIN_ACTION'),
    ('李晓峰不用检查设备电源。', '检查设备电源', '李晓峰', False, 'NON_DIRECT_OR_UNCERTAIN_ACTION'),
    ('检查设备电源。', '检查设备电源', None, False, 'PERSON_RESOLUTION_REQUIRED'),
])
def test_uncertain_commands_remain_visible_for_review(pilot, tmp_path, source, title, person, attention, code):
    """Keep uncertain instructions visible for review without dispatching resources."""
    lab = setup_live(pilot, tmp_path, plan_factory=lambda text: plan(action(title, text, person=person), attention=attention))
    item = speak(lab, source)
    assert item['workflow']['state'] == 'needs_attention'
    assert item['workflow']['code'] == code
    assert item['dispatch']['resource_ids'] == []


def test_unique_strict_homophone_with_no_spoken_due_is_automatic(pilot, tmp_path):
    """Resolve a unique strict homophone automatically without inventing a deadline."""
    lab = setup_live(pilot, tmp_path, plan_factory=lambda text: plan(action('检查设备电源', text, person='李晓锋')))
    item = speak(lab, '请李晓锋检查设备电源。')
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    created, = tasks(lab, item)
    assert created['assignee']['name'] == '李晓峰'
    assert created['due_at'] is None and created['no_due']



def test_duplicate_commands_in_same_recording_require_review(pilot, tmp_path):
    """Require review for duplicate commands in one recording."""
    clause = '请李晓峰检查设备电源'
    lab = setup_live(pilot, tmp_path, plan_factory=lambda _: plan(
        action('检查设备电源', clause), action('检查设备电源', clause)))
    item = speak(lab, f'{clause}；{clause}。')
    assert item['workflow']['code'] == 'MULTI_ACTION_2_DUPLICATE'
    assert item['dispatch']['resource_ids'] == []


def test_no_deadline_merge_preserves_deliverable_and_original_location(pilot, tmp_path):
    """Merge a deliverable without losing location or inventing a deadline."""
    lab = setup_live(pilot, tmp_path, plan_factory=lambda text: plan(
        action('检查设备电源', text), action('提交记录', text, person=None)))
    item = speak(lab, '李晓峰到东区检查设备电源并提交记录。')
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    created, = tasks(lab, item)
    assert created['title'] == '到东区检查设备电源并提交记录'
    assert created['due_at'] is None and created['no_due']


@pytest.mark.parametrize('full_title', [True, False])
def test_direct_reminder_to_complete_specific_task_can_have_no_deadline(pilot, tmp_path, full_title):
    """Dispatch a specific direct reminder without requiring an unspoken deadline."""
    source = '提醒李晓锋完成锁屏测试'
    lab = setup_live(pilot, tmp_path, plan_factory=lambda text: plan(
        action(text if full_title else '完成锁屏测试', text, person='李晓锋')))
    item = speak(lab, source)
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    created, = tasks(lab, item)
    assert created['title'] == '完成锁屏测试'
    assert created['assignee']['name'] == '李晓峰'
    assert created['due_at'] is None and created['no_due']
    assert outboxes() == []


@pytest.mark.parametrize(('source', 'person', 'due'), [
    ('提醒李晓峰明天下午3点左右完成锁屏测试', '李晓峰', '明天下午3点左右'),
    ('提醒李晓峰完成锁屏测试今晚', '李晓峰', None),
    ('提醒李晓峰完成锁屏测试半小时内', '李晓峰', None),
    ('提醒王志明完成锁屏测试', '王志明', None),
    ('我们讨论过提醒李晓峰完成锁屏测试', '李晓峰', None),
    ('提醒李晓峰不用完成锁屏测试', '李晓峰', None),
    ('提醒李晓峰一下', '李晓峰', None),
    ('提醒李晓峰完成任务', '李晓峰', None),
])
def test_reminder_does_not_bypass_review(pilot, tmp_path, source, person, due):
    """Keep vague, ambiguous, indirect, or negated reminders in review without tasks or outboxes."""
    lab = setup_live(pilot, tmp_path, plan_factory=lambda text: plan(action(text, text, person=person, due=due)))
    item = speak(lab, source)
    assert item['workflow']['state'] == 'needs_attention'
    if person == '王志明':
        assert item['workflow']['code'] == 'PERSON_SELECTION_REQUIRED'
    elif due or source.endswith(('今晚', '半小时内')):
        assert item['workflow']['code'] == 'DEADLINE_UNRESOLVED'
    assert item['dispatch']['resource_ids'] == []
    assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items'] == []
    assert outboxes() == []


@pytest.mark.parametrize(('source', 'specs', 'titles'), [
    ('让李晓峰检查电源', [('检查电源', '李晓峰')], ['检查电源']),
    ('叫李晓峰去检查电源', [('叫李晓峰去检查电源', '李晓峰')], ['检查电源']),
    ('安排李晓峰到东区检查电源', [('检查电源', '李晓峰')], ['到东区检查电源']),
    ('帮我通知李晓峰去完成锁屏测试', [('完成锁屏测试', '李晓峰')], ['完成锁屏测试']),
    ('李晓峰检查电源之后再清点物料', [('检查电源', '李晓峰'), ('清点物料', None)], ['检查电源之后再清点物料']),
    ('李晓峰检查电源并清点物料', [('检查电源并清点物料', '李晓峰')], ['检查电源并清点物料']),
    ('叫李晓峰检查电源；通知李晓峰清点物料', [('检查电源', '李晓峰'), ('清点物料', '李晓峰')], ['检查电源', '清点物料']),
])
def test_grounded_colloquial_commands_share_the_no_deadline_rule(pilot, tmp_path, source, specs, titles):
    """Apply no-deadline rules to grounded colloquial commands and preserve their titles."""
    evidence = source.split('；') if '；' in source else [source] * len(specs)
    lab = setup_live(pilot, tmp_path, plan_factory=lambda _: plan(*[
        action(title, text, person=person) for (title, person), text in zip(specs, evidence)]))
    item = speak(lab, source)
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    created = tasks(lab, item)
    assert {task['title'] for task in created} == set(titles)
    assert all(task['due_at'] is None and task['no_due'] for task in created)
    assert outboxes() == []


@pytest.mark.parametrize(('source', 'title', 'person', 'code'), [
    ('叫李晓峰明早检查电源，不设截止时间', '检查电源', '李晓峰', 'DEADLINE_UNRESOLVED'),
    ('让李晓峰检查电源', '更换电源', '李晓峰', 'DEADLINE_UNRESOLVED'),
    ('帮我通知李晓峰检查一下', '检查一下', '李晓峰', 'MODEL_ATTENTION_REQUIRED'),
    ('通知李晓峰', '通知李晓峰', '李晓峰', 'DEADLINE_UNRESOLVED'),
    ('叫张伟检查电源', '检查电源', '张伟', 'PERSON_RESOLUTION_REQUIRED'),
    ('让他检查电源', '检查电源', None, 'PERSON_RESOLUTION_REQUIRED'),
])
def test_colloquial_wrappers_cannot_fill_missing_business_facts(pilot, tmp_path, source, title, person, code):
    """Keep missing business facts unresolved despite colloquial command wrappers."""
    lab = setup_live(pilot, tmp_path, plan_factory=lambda text: plan(action(title, text, person=person)))
    item = speak(lab, source)
    assert item['workflow']['state'] == 'needs_attention'
    assert item['workflow']['code'] == code
    assert item['dispatch']['resource_ids'] == []
    assert outboxes() == []


def test_grounded_no_deadline_does_not_require_model_deadline_field(pilot, tmp_path):
    """Allow grounded no-deadline work despite a model-reported missing deadline."""
    lab = setup_live(pilot, tmp_path, plan_factory=lambda text: plan(
        {**action('检查电源', text), 'missing_fields': ['due_text']}, attention=True))
    item = speak(lab, '帮我通知李晓峰检查电源')
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    created, = tasks(lab, item)
    assert created['no_due'] and created['due_at'] is None


def test_preselected_employee_can_supply_an_omitted_subject(pilot):
    """Use an explicitly preselected employee when the source omits its subject."""
    from test_directory_recipient_author import directory_client, flow, selected

    client, people = directory_client(pilot)
    bound = selected(client, people[0])
    _, item, _, _ = flow(pilot, '请完成合成检查', None, bound, no_due=False)
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    assert item['instruction']['resources'][0]['assignee']['id'] == bound['employee_id']


@pytest.mark.parametrize(('source', 'title', 'speech', 'due', 'result'), [
    ('请，帮我通知李晓峰，尽快检查电源并提交记录', '检查电源并提交记录', 'direct', '尽快', '尽快检查电源并提交记录'),
    ('叫李晓峰检查电源，方便时', '检查电源', 'direct', None, '检查电源方便时'),
    ('请李晓峰不是检查电源，是清点物料', '清点物料', 'correction', None, '清点物料'),
    ('请李晓峰检查电源改为清点物料', '清点物料', 'correction', None, '清点物料'),
    ('请李晓峰不是检查电源，是清点物料', '检查电源', 'correction', None, 'NON_DIRECT_OR_UNCERTAIN_ACTION'),
    ('请李晓峰检查电源？', '检查电源', 'direct', None, 'NON_DIRECT_OR_UNCERTAIN_ACTION'),
    ('取消李晓峰检查电源', '检查电源', 'direct', None, 'NON_DIRECT_OR_UNCERTAIN_ACTION'),
    ('明天提醒李晓峰检查电源', '检查电源', 'direct', None, 'RECORDING_SCHEDULE_UNSUPPORTED'),
    ('让李晓峰每天检查电源', '检查电源', 'direct', None, 'RECORDING_SCHEDULE_UNSUPPORTED'),
    ('让李晓峰明天下午3点开始检查电源', '检查电源', 'direct', '明天下午3点', 'RECORDING_SCHEDULE_UNSUPPORTED'),
])
def test_combined_intent_and_time_boundaries(pilot, tmp_path, source, title, speech, due, result):
    """Enforce intent and scheduling boundaries while preserving valid soft timing and corrections."""
    lab = setup_live(pilot, tmp_path, plan_factory=lambda text: plan(
        {**action(title, text, due=due), 'speech_act': speech}))
    item = speak(lab, source)
    assert item['transcript']['text'] == source
    if result.isascii():
        assert item['workflow']['code'] == result, item['workflow']
        assert item['dispatch']['resource_ids'] == []
    else:
        assert item['workflow']['state'] == 'succeeded', item['workflow']
        task, = tasks(lab, item)
        assert task['title'] == result
        assert task['due_at'] is None and task['no_due']
    assert outboxes() == []


def test_comma_separated_distinct_employees_keep_their_tasks(pilot, tmp_path):
    """Bind comma-separated tasks to their distinct employees."""
    first, second = '叫李晓峰检查电源', '请安装部王志明清点物料'
    lab = setup_live(pilot, tmp_path, plan_factory=lambda _: plan(
        action('检查电源', first),
        {**action('清点物料', second, person='王志明'), 'department_mention': '安装部'}))
    item = speak(lab, first + '，' + second)
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    assert {(task['title'], task['assignee']['name']) for task in tasks(lab, item)} == {
        ('检查电源', '李晓峰'), ('清点物料', '王志明')}


@pytest.mark.parametrize(('due', 'suffix', 'code'), [
    ('2020-01-01下午3点', '', 'DEADLINE_IN_PAST'),
    ('明天下午3点', '，后天下午4点前', 'DUE_CONFLICT'),
    ('明天下午3点', '，不设截止时间', 'DUE_CONFLICT'),
])
def test_deadline_review_reports_past_or_conflicting_time(pilot, tmp_path, due, suffix, code):
    """Report past or conflicting deadlines without dispatching tasks."""
    lab = setup_live(pilot, tmp_path, plan_factory=lambda text: plan(action('检查电源', text, due=due)))
    item = speak(lab, f'请李晓峰{due}检查电源{suffix}')
    assert item['workflow']['code'] == code, item['workflow']
    assert item['dispatch']['resource_ids'] == []


@pytest.mark.parametrize('model_echo', [None, '不设截止时间'])
def test_spoken_post_name_politeness_and_no_due(pilot, tmp_path, model_echo):
    """Remove post-name politeness while preserving explicit no-deadline semantics."""
    lab = setup_live(pilot, tmp_path, plan_factory=lambda text: plan(
        {**action('检查设备电源并提交记录', text, due=model_echo), 'no_due':True}))
    item = speak(lab, '李晓峰，麻烦你检查设备电源并提交记录，不设截止时间。')
    assert item['workflow']['state']=='succeeded', item['workflow']
    task, = tasks(lab,item)
    assert task['title']=='检查设备电源并提交记录' and task['no_due'] and task['due_at'] is None


def test_deadline_correction_keeps_action_and_creates_one_task(pilot, tmp_path):
    """Apply an explicit deadline correction to one task without losing its action title."""
    due='后天下午三点前'
    lab = setup_live(pilot,tmp_path,plan_factory=lambda text:plan(
        {**action('检查设备电源，后天下午三点前完成',text,due=due),'speech_act':'correction'}))
    item=speak(lab,'李晓峰，检查设备电源，明天上午，不，改成后天下午三点前。')
    assert item['workflow']['state']=='succeeded',item['workflow']
    task,=tasks(lab,item)
    assert task['title']=='检查设备电源' and task['due_at'] and not task['no_due']
    assert outboxes()==[]


def test_asr_joined_negation_and_correction_cannot_create_task(pilot,tmp_path):
    """Block joined negation and correction rather than creating a task."""
    lab=setup_live(pilot,tmp_path,plan_factory=lambda text:plan(
        action('检查设备电源',text),{**action('修改期限',text,due='后天下午三点前'),'category':'update'}))
    item=speak(lab,'李晓峰，检查设备电源，明天上午不改成后天下午三点前。')
    assert item['workflow']['code']=='NON_DIRECT_OR_UNCERTAIN_ACTION'
    assert item['dispatch']['resource_ids']==[] and outboxes()==[]


def test_model_evidence_diagnostics_keep_public_code_and_hide_values(caplog):
    """Expose safe evidence diagnostics without logging ungrounded field values."""
    from app.voice_model import ModelError,validate
    import json

    source='请李晓峰检查电源'
    for field in ('department_mention','target_task_hint'):
        candidate={**action('检查电源',source),field:'不应写入诊断的原文外字段'}
        with pytest.raises(ModelError,match='^MODEL_EVIDENCE_INVALID$'):
            validate(json.dumps(plan(candidate)),source)
        assert f'action=1 field={field} reason=not_verbatim' in caplog.text
    assert '不应写入诊断的原文外字段' not in caplog.text


@pytest.mark.parametrize('missing,expected', [
    (['会议具体时间','会议地点或形式'], 'succeeded'),
    (['会议具体时间','assignee_identity'], 'needs_attention'),
    (['会议名称','会议地点或形式'], 'needs_attention'),
])
def test_named_meeting_assignment_separates_execution_details(pilot,tmp_path,missing,expected):
    """Allow delegated meeting details while retaining essential identity and task checks."""
    source='李晓峰，安排项目协调会并发会议安排，明天上午，不，改成后天下午三点前。'
    lab=setup_live(pilot,tmp_path,plan_factory=lambda text:plan({
        **action('安排项目协调会并发会议安排，改成后天下午三点前',text,due='后天下午三点前'),
        'speech_act':'correction','missing_fields':missing,
    },attention=True))
    item=speak(lab,source)
    assert item['workflow']['state']==expected,item['workflow']
    if expected=='succeeded':
        task,=tasks(lab,item)
        assert task['title']=='安排项目协调会并发会议安排'
        assert task['due_at'] and not task['no_due']
    else:
        assert item['dispatch']['resource_ids']==[]
    assert outboxes()==[]


@pytest.mark.parametrize('person,success',[('王志明',False),('李晓峰',True)])
def test_shared_no_deadline_marker_preserves_atomic_batch(pilot,tmp_path,person,success):
    """Apply a shared no-deadline marker atomically and hold ambiguous-recipient batches."""
    first='李晓峰负责检查设备电源'
    second=person+'清点备用物料'
    lab=setup_live(pilot,tmp_path,plan_factory=lambda _:plan(
        {**action('检查设备电源',first),'no_due':True},
        {**action('清点备用物料',second,person=person),'no_due':True}))
    item=speak(lab,f'{first}，{second}，都不设期限。')
    if success:
        assert item['workflow']['state']=='succeeded',item['workflow']
        created=tasks(lab,item)
        assert len(created)==2 and all(t['no_due'] and t['due_at'] is None for t in created)
    else:
        assert item['workflow']['code']=='MULTI_ACTION_2_PERSON_SELECTION_REQUIRED',item['workflow']
        assert not item['dispatch']['resource_ids']
    assert outboxes()==[]


def test_fixed_period_still_requires_same_name_selection(pilot,tmp_path):
    """Require same-name selection before dispatching a fixed-period deadline at 17:00."""
    source='王志明明天下午检查设备电源。'
    candidate=action('检查设备电源',source,person='王志明',due='明天下午')
    candidate['missing_fields']=['due_text']
    lab=setup_live(pilot,tmp_path,plan_factory=lambda _:plan(candidate,attention=True))
    item=speak(lab,source)
    assert item['workflow']['code']=='PERSON_SELECTION_REQUIRED',item['workflow']
    c=lab['c'];route=f'{L}/person-selections/{item["id"]}'
    choice=ok(c.get(route))
    assert len(choice['candidates'])==2
    assert choice['blocked_code'] is None
    body={key:choice[key] for key in ('recording_version','selection_version','action_id','roster_revision','authorization_revision')}
    body.update(idempotency_key='select-period-17-clock',candidate_id=choice['candidates'][0]['id'])
    response=c.post(route+'/select',json=body)
    assert response.status_code==200,response.json()
    tasks=ok(c.get('/api/v1/demo-mvp/tasks'))['items']
    assert len(tasks)==1
    from datetime import datetime
    assert datetime.fromisoformat(tasks[0]['due_at']).hour==17
    assert outboxes()==[]


@pytest.mark.parametrize(('source','title','missing'),[
 ('李晓峰抽空整理项目交接资料。','整理项目交接资料',['项目名称','期限']),
 ('李晓峰抽空安排项目协调会并发会议安排。','安排项目协调会并发会议安排',['会议时间','参会人员','项目名称']),
 ('李晓峰负责跟进空调维修并反馈结果。','负责跟进空调维修并反馈结果',[]),
])
def test_bounded_delegated_details_do_not_block_grounded_assignment(pilot,tmp_path,source,title,missing):
    """Allow bounded delegated details without blocking grounded no-deadline work."""
    candidate=action(title,source);candidate['missing_fields']=missing
    lab=setup_live(pilot,tmp_path,plan_factory=lambda _:plan(candidate,attention=bool(missing)))
    item=speak(lab,source)
    assert item['workflow']['state']=='succeeded',item['workflow']
    created,=tasks(lab,item)
    assert created['title'] in ('抽空整理项目交接资料','抽空安排项目协调会并发会议安排','跟进空调维修并反馈结果')
    assert created['no_due'] and created['due_at'] is None
    assert outboxes()==[]


@pytest.mark.parametrize(('separator','followup','missing'),[
 ('，','整理结果发给我',[]),
 ('。','汇总结果',['汇总对象']),
 ('','把结果发我',['结果来源']),
])
def test_result_followup_links_to_unique_preceding_task_and_replay_is_atomic(
        pilot,tmp_path,separator,followup,missing):
    """Persist a follow-up link to its unique preceding task without duplicate work on replay."""
    first='李晓峰负责检查设备电源'
    second='陈宇'+followup
    source=f'{first}{separator}{second}都不设期限。'
    later={**action(followup,second,person='陈宇'),'missing_fields':missing}
    lab=setup_live(pilot,tmp_path,extra_install_members=[{'userid':'synthetic-chen','name':'陈雨'}],
                   plan_factory=lambda _:plan(action('检查设备电源',first),later,attention=bool(missing)))
    c=lab['c'];lab['texts'].append(source);row=recording(c);key='result-context-original'
    ok(upload(c,row,key=key))
    item=ok(c.get(f'{L}/recordings/{row["id"]}'))
    assert item['workflow']['state']=='succeeded',item['workflow']
    created=tasks(lab,item)
    assert [(t['title'],t['assignee']['name']) for t in created]==[
        ('检查设备电源','李晓峰'),(followup,'陈雨')]
    assert all(t['no_due'] and t['due_at'] is None for t in created)
    from app.models import Record,Session
    from app.service import unpack
    with Session() as db:
        persisted=unpack(db.get(Record,item['instruction']['input_id']))['actions']
    # Assert persisted antecedent provenance so later replay cannot silently rebind the follow-up task.
    context=persisted[1]['result_context']
    assert context['antecedent_action_index']==1
    assert context['antecedent_title']==persisted[0]['title']
    assert context['antecedent_source']==first and context['followup_source']==second
    ok(upload(c,row,key=key))
    assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==2
    assert len(lab['calls'])==1 and len(lab['asr_calls'])==1
    assert outboxes()==[]


@pytest.mark.parametrize(('first_title','second_title','missing','person','code'),[
 ('检查设备电源并清点备用物料','整理结果发给我',[],'陈宇','MULTI_ACTION_2_REVIEW_REQUIRED'),
 ('检查设备电源','整理另一份结果发给我',[],'陈宇','MULTI_ACTION_2_REVIEW_REQUIRED'),
 ('检查设备电源','整理结果发给我',['结果来源','未知条件'],'陈宇','MULTI_ACTION_2_REVIEW_REQUIRED'),
 ('检查设备电源','整理结果发给我',[],'周大勇','MULTI_ACTION_2_PERSON_RESOLUTION_REQUIRED'),
 (None,'整理结果发给我',[],'陈宇','MODEL_ATTENTION_REQUIRED'),
])
def test_result_followup_refuses_missing_or_conflicting_context(
        pilot,tmp_path,first_title,second_title,missing,person,code):
    """Reject follow-ups with missing, conflicting, or unresolved antecedent context."""
    second=person+second_title
    later={**action(second_title,second,person=person),'missing_fields':missing}
    first='李晓峰负责'+first_title if first_title else None
    actions=[action(first_title,first),later] if first else [later]
    source='，'.join(part for part in (first,second) if part)+'。'
    lab=setup_live(pilot,tmp_path,extra_install_members=[{'userid':'synthetic-chen','name':'陈雨'}],
                   plan_factory=lambda _:plan(*actions,attention=bool(missing)))
    item=speak(lab,source)
    assert item['workflow']['code']==code,item['workflow']
    assert item['dispatch']['resource_ids']==[]
    assert outboxes()==[]
