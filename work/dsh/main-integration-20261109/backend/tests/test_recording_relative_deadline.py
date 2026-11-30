"""Test automatic deadlines anchored to the captured server timestamp.
Fixed timestamps and mocked personal-pilot providers cover Shanghai calendar boundaries.
Processing time must not shift deadlines; uncertain and conflicting timing stays in review.
"""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException
import pytest

from test_leader_console import ok
from test_live_model_author import L, setup_live, speak
from test_personal_pilot import pilot


@pytest.mark.parametrize(('anchor', 'phrase', 'expected'), [
    ('2026-12-31T15:59:59+00:00', '明天下午3点', '2027-01-01T15:00:00+08:00'),
    ('2026-12-31T16:00:00+00:00', '明天下午3点', '2027-01-02T15:00:00+08:00'),
    ('2026-01-30T10:00:00+08:00', '后天 晚上八点半前', '2026-02-01T20:30:00+08:00'),
    ('2026-11-05T02:06:21+08:00', '今天上午九点十五分', '2026-11-05T09:15:00+08:00'),
    ('2026-11-05T03:29:49+08:00', '明天早上10点', '2026-11-06T10:00:00+08:00'),
    ('2026-11-05T03:29:49+08:00', '明天早晨8点', '2026-11-06T08:00:00+08:00'),
    ('2026-11-05T03:29:49+08:00', '明天清晨6点', '2026-11-06T06:00:00+08:00'),
    ('2026-11-05T03:29:49+08:00', '明天中午12点', '2026-11-06T12:00:00+08:00'),
    ('2026-11-05T03:29:49+08:00', '明天凌晨2点', '2026-11-06T02:00:00+08:00'),
    ('2026-11-05T02:06:21+08:00', '明早九点十五分', '2026-11-06T09:15:00+08:00'),
    ('2026-11-05T02:06:21+08:00', '今晚八点半', '2026-11-05T20:30:00+08:00'),
])
def test_relative_deadline_is_deterministic(setup, monkeypatch, anchor, phrase, expected):
    """Resolve relative deadlines repeatedly from capture time without reading processing time."""
    from app import recording_workflow as workflow

    def processing_clock():
        """Fail if deadline resolution reads processing time instead of its capture anchor."""
        pytest.fail('deadline resolution must not read the processing clock')

    monkeypatch.setattr(workflow, 'now', processing_clock)
    assert workflow.model_deadline(phrase, anchor) == expected
    assert workflow.model_deadline(phrase, anchor) == expected


@pytest.mark.parametrize('phrase', [
    '尽快', '明天', '明天3点', '明天下午3点左右', '明天下午3点到5点',
    '明天早上10点左右', '明天夜间1点', '2026-11-06夜间15:00', '明天清晨6点左右', '明天中午10点', '明天凌晨12点', '明天早上12点', '明天下午3点60分', '明天下午13点', '明天晚上12点', '明天晚上12:00', '明天晚上十二点半', '周五下午3点', '今天上午1点',
])
def test_uncertain_or_past_deadline_is_not_invented(setup, phrase):
    """Reject uncertain, invalid, or past deadlines instead of inventing timestamps."""
    from app.recording_workflow import model_deadline

    with pytest.raises(HTTPException) as error:
        model_deadline(phrase, '2026-11-05T02:06:21+08:00')
    assert error.value.detail == ('DEADLINE_IN_PAST' if phrase == '今天上午1点' else 'DEADLINE_UNRESOLVED')


def test_mocked_live_workflow_dispatches_exact_relative_deadline(pilot, tmp_path):
    """Dispatch the exact next-day Shanghai deadline through the mocked workflow."""
    lab = setup_live(pilot, tmp_path, due_text='明天下午3点')
    recording = speak(lab, '请仓储部李晓峰明天下午3点完成合成检查。')
    assert recording['workflow']['state'] == 'succeeded', recording['workflow']
    # Convert the capture instant before advancing the local date, including UTC midnight boundaries.
    zone = ZoneInfo('Asia/Shanghai')
    at = datetime.fromisoformat(recording['created_at']).astimezone(zone)
    due = (at + timedelta(days=1)).replace(hour=15, minute=0, second=0, microsecond=0)
    task_id = recording['dispatch']['resource_ids'][0]
    task = ok(lab['c'].get(f'{L}/tasks/{task_id}'))
    assert datetime.fromisoformat(task['due_at']) == due
    assert len(lab['asr_calls']) == len(lab['calls']) == 1


@pytest.mark.parametrize('due_text', ['明天下午3点左右', '明天下午3点'])
def test_ambiguous_model_deadline_remains_in_review(pilot, tmp_path, due_text):
    """Keep approximate spoken timing unresolved even if the model supplies an exact time."""
    lab = setup_live(pilot, tmp_path, due_text=due_text)
    recording = speak(lab, '请仓储部李晓峰明天下午3点左右完成合成检查。')
    assert recording['workflow']['state'] == 'needs_attention'
    assert recording['workflow']['code'] == 'DEADLINE_UNRESOLVED'
    assert recording['dispatch']['resource_ids'] == []
    assert len(lab['calls']) == 1


def test_mocked_recording_with_saved_early_morning_plan_dispatches(pilot, tmp_path):
    """Dispatch an early-morning plan using the recording date and exact local time."""
    from test_recording_dispatch_coverage import action, plan

    phrase = '明天早上10点'
    source = f'让李晓峰{phrase}去检查机房。'
    lab = setup_live(pilot, tmp_path, plan_factory=lambda text: plan(action('去检查机房', text, due=phrase)))
    item = speak(lab, source)
    assert item['workflow']['state'] == 'succeeded', item['workflow']
    task_id, = item['dispatch']['resource_ids']
    task = ok(lab['c'].get(f'{L}/tasks/{task_id}'))
    anchor = datetime.fromisoformat(item['created_at']).astimezone(ZoneInfo('Asia/Shanghai'))
    assert datetime.fromisoformat(task['due_at']) == (anchor + timedelta(days=1)).replace(
        hour=10, minute=0, second=0, microsecond=0)
    assert task['assignee']['name'] == '李晓峰'
    assert len(lab['calls']) == len(lab['asr_calls']) == 1


@pytest.mark.parametrize(('source','code'), [
    ('陈雨，检查机房设备，明天上午，不，改成后天下午三点前。', None),
    ('陈雨，检查机房设备，明天上午不改成后天下午三点前。', 'DUE_CONFLICT'),
    ('陈雨，检查机房设备，明天上午和后天下午三点前。', 'DUE_CONFLICT'),
])
def test_only_explicitly_withdrawn_deadline_is_ignored(setup, source, code):
    """Ignore an earlier deadline only when explicitly withdrawn in the source."""
    from app.recording_workflow import model_deadline

    phrase = '后天下午三点前'
    anchor = '2026-11-05T10:00:00+08:00'
    if code is None:
        assert model_deadline(phrase, anchor, source=source, allow_correction=True) == '2026-11-07T15:00:00+08:00'
    else:
        with pytest.raises(HTTPException) as error:
            model_deadline(phrase, anchor, source=source, allow_correction=True)
        assert error.value.detail == code
