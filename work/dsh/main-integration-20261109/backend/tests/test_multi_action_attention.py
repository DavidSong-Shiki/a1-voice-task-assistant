"""Multi-action attention survives recording detail/list serialization.
Test recording_workflow attention serialization through list and detail APIs.
The workflow_client fixture uses in-process ASR and analyzer fakes; unresolved multi-action recipients must not create tasks.
"""
from test_personal_pilot import pilot as base_pilot
from test_recording_workflow_author import pilot, reference_calendar, fixture_asr, L
from test_scheme1_workflow import workflow_client, record
from test_leader_console import ok


def test_multi_action_missing_assignees_attention(pilot):
    """Preserve both missing-assignee actions in list and detail responses without dispatching."""
    text = '那好，您明天看一下项目的进度，然后写一份工作报告给我。'

    async def asr(request):
        """Replace the fixture transcript with the synthetic multi-action utterance."""
        return {**await fixture_asr(request), 'text': text}

    async def analyzer(request):
        """Return two execution actions with missing assignees and explicit attention requirements."""
        return {'evidence_kind': 'synthetic_fixture', 'plan': {
            'schema_version': 'workbench.1', 'needs_attention': True,
            'actions': [{
                'category': 'execution', 'speech_act': 'direct',
                'task_text': title, 'assignee_mention': None,
                'department_mention': None, 'due_text': due,
                'no_due': False, 'target_task_hint': None,
                'missing_fields': ['assignee'], 'evidence': [text],
            } for title, due in [('看一下项目的进度', '明天'), ('写一份工作报告给我', None)]]}}

    c = workflow_client(pilot, asr=asr, analyzer=analyzer)
    item = record(c)
    assert (item['workflow']['state'], item['workflow']['code']) == (
        'needs_attention', 'MULTI_ACTION_REVIEW_REQUIRED')
    attention = item['workflow']['attention']
    assert len(attention['actions']) == 2
    assert all('assignee' in action['reasons'] for action in attention['actions'])
    # Attention serialization must not turn unresolved actions into dispatched resources.
    assert item['dispatch']['resource_ids'] == []
    assert ok(c.get('/api/v1/demo-mvp/tasks'))['items'] == []
    listing = ok(c.get(L + '/recordings'))
    listed = next(value for value in listing['items'] if value['id'] == item['id'])
    assert listed['workflow']['attention'] == attention
    assert ok(c.get(L + '/recordings/' + item['id']))['workflow']['attention'] == attention
