"""Test title and capture-time deadline preservation during person selection and owner edits.
Synthetic directory names, a reference calendar, and mocked recording providers isolate the workflow.
Exclude deadline phrases from titles and reject unresolved multi-action edits without tasks.
"""
from datetime import datetime
from uuid import uuid4

import pytest

from test_personal_pilot import pilot
from test_recording_workflow_author import reference_calendar
from test_homophone_auto_rule import install
from test_directory_recipient_author import flow
from test_leader_console import ok


def test_selection_title_excludes_work_deadline(pilot):
    """Keep model titles free of timing text after manual recipient selection."""
    install(pilot, ('郝灵', '测试别名'))
    c, item, calls, _ = flow(
        pilot, '让浩林今天下班前提交一份测试计划。', '浩林',
        task_text='提交一份测试计划', due_text='今天下班前', no_due=False)
    assert item['workflow']['code'] == 'PERSON_SELECTION_REQUIRED', item['workflow']
    assert ok(c.get('/api/v1/demo-mvp/tasks'))['items'] == []
    group = ok(c.get('/api/v1/leader/person-selections/' + item['id']))
    candidate = next(p for p in group['candidates'] if p['name'] == '郝灵')
    body = {key: group[key] for key in (
        'recording_version', 'selection_version', 'roster_revision',
        'authorization_revision', 'action_id')}
    body.update(idempotency_key=uuid4().hex, candidate_id=candidate['id'])
    result = ok(c.post('/api/v1/leader/person-selections/' + item['id'] + '/select', json=body))
    task_id = result['resources'][0]['resource_id']
    task = ok(c.get('/api/v1/demo-mvp/tasks/' + task_id))
    assert task['title'] == '提交一份测试计划'
    assert datetime.fromisoformat(task['due_at']) == datetime.fromisoformat('2026-10-29T17:00:00+08:00')
    # Manual person selection must reuse the captured plan and deadline without another provider request.
    assert calls == ['asr', 'model']


@pytest.mark.parametrize('text,due_at', [
    ('让郝灵今天下班前提交一份测试计划。', '2026-10-29T17:00:00+08:00'),
    ('让郝灵2026年11月19日15:30前提交一份测试计划。', '2026-11-19T15:30:00+08:00'),
    ('让郝灵提交一份测试计划，不设截止时间。', None),
])
def test_owner_text_title_excludes_deadline(pilot, text, due_at):
    """Strip timing from owner-text titles while preserving deadlines or explicit no-deadline state."""
    from test_recording_workflow_author import body, client, details, L
    from test_leader_console import recording, upload

    install(pilot, ('郝灵', '石林'))
    c = client(pilot)
    item = details(c, ok(upload(c, recording(c))))
    result = ok(c.post(L + '/recordings/' + item['id'] + '/instruction', json=body(item, text)))
    task = ok(c.get('/api/v1/demo-mvp/tasks/' + result['resources'][0]['resource_id']))
    assert task['title'] == '提交一份测试计划'
    assert task['no_due'] == (due_at is None)
    assert (datetime.fromisoformat(task['due_at']) if task['due_at'] else None) == (
        datetime.fromisoformat(due_at) if due_at else None)
    assert result['instruction']['origin'] == 'owner_text'
    from app.models import Record, Session
    from app.service import unpack
    with Session() as db:
        assert unpack(db.get(Record, result['instruction']['input_id']))['provider'] == 'local_rules'


def test_owner_text_multiple_card_actions(pilot):
    """Reject multi-action owner edits with unresolved timing without tasks."""
    from test_recording_workflow_author import body, client, details, L
    from test_leader_console import recording, upload

    install(pilot, ('郝灵', '石林'))
    c = client(pilot)
    item = details(c, ok(upload(c, recording(c))))
    text = '让郝灵明天看一下项目的进度；让石林明天下班前写一份工作报告给我。'
    response = c.post(L + '/recordings/' + item['id'] + '/instruction', json=body(item, text))
    assert response.status_code == 422, response.text
    assert response.json()['error']['code'] == 'DEADLINE_UNRESOLVED', response.text
    assert ok(c.get('/api/v1/demo-mvp/tasks'))['items'] == []
