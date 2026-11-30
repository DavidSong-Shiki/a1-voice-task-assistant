"""Test leader task messages and employee progress receipts over isolated state.
The employee fixture supplies synthetic identities; standing policy fixtures and
the mock sender adapter exercise explicit push opt-in and unknown outcomes.
Message replay must preserve receipts without mutating tasks, and unknown sends
must block further external dispatch while in-app messages remain durable.
"""
import asyncio
import json
from uuid import uuid4

from fastapi.testclient import TestClient

from test_employee_owner import E, body, employee
from test_leader_console import ok
from test_owner_daily import save, standing
from test_owner_dual_push import adapter
from test_personal_pilot import pilot


def path(task):
    """Return the leader message endpoint for the supplied task."""
    return '/api/v1/leader/tasks/' + task['id'] + '/messages'


def request(task, kind='reminder', **fields):
    """Build a versioned task-message request with a fresh idempotency key."""
    return {'idempotency_key': str(uuid4()), 'version': task['version'], 'kind': kind, **fields}


def test_message_commit_replay_lookup_scope_and_task_immutability(employee):
    """Persist task messages with exact receipts and scope checks without changing task fields."""
    c = employee['c']
    task = employee['seed']()
    url = path(task)
    req = request(task, 'supplemental_instruction', content='  合成补充要求  ')
    receipt_url = url + '/receipts/' + req['idempotency_key']
    assert c.get(receipt_url).json()['error']['code'] == 'TASK_MESSAGE_RECEIPT_NOT_FOUND_UNCONFIRMED'
    assert c.post(url, json={**req, 'content': '  '}).status_code == 422
    assert c.post(url, json={**req, 'version': task['version'] + 1}).status_code == 409
    with TestClient(employee['pilot'].app, base_url='https://pilot.example.invalid') as anonymous:
        assert anonymous.get(receipt_url).status_code == 401
    token = c.headers.pop('X-CSRF-Token')
    assert c.post(url, json=req).status_code == 403
    c.headers['X-CSRF-Token'] = token
    confirmed = ok(c.post(url, json=req))
    assert confirmed['state'] == 'committed' and confirmed['in_app_state'] == 'persisted'
    assert confirmed['push'] == {'state': 'blocked', 'blocked_code': 'EVENT_NOT_APPROVED'}
    assert ok(c.post(url, json=req)) == ok(c.get(receipt_url)) == confirmed
    assert c.post(url, json={**req, 'content': '不同内容'}).json()['error']['code'] == 'IDEMPOTENCY_CONFLICT'
    reminder = ok(c.post(url, json=request(task)))
    assert reminder['message_id'] != confirmed['message_id']
    messages = {item['id']: item for item in ok(c.get(E + '/messages'))['items']}
    assert messages[confirmed['message_id']]['instruction'] == '合成补充要求'
    assert messages[reminder['message_id']]['instruction'] is None
    for result in (confirmed, reminder):
        message = messages[result['message_id']]
        assert message['task_id'] == task['id'] and message['task_title'] == task['title']
        assert message['actor']['id'] == 'pilot-owner' and message['actor']['name']
    current = ok(c.get(E + '/tasks/' + task['id']))
    # A supplemental message is an inbox event, so it must not change these task fields.
    for name in ('version', 'assignee', 'title', 'command_history'):
        assert current[name] == task[name]
    other = employee['seed'](employee['other'])
    blocked = ok(c.post(path(other), json=request(other)))
    assert blocked['in_app_state'] == 'persisted' and blocked['message_id']
    assert c.get(E + '/tasks/' + other['id']).status_code == 404
    assert all(item['task_id'] != other['id'] for item in ok(c.get(E + '/messages'))['items'])


def test_completed_gate_and_employee_progress_fields_and_receipt(employee):
    """Validate progress fields, preserve the original receipt and reject messages for completed tasks."""
    c = employee['c']
    task = employee['seed']()
    employee_url = E + '/tasks/' + task['id']
    task = ok(c.post(employee_url + '/ack', json={
        'version': task['version'], 'idempotency_key': str(uuid4()),
    }))
    invalid = body(task, content=' ', submit_for_acceptance=True, blocker_action='set',
                   expected_at='tomorrow')
    result = c.post(employee_url + '/progress', json=invalid)
    assert result.status_code == 422
    assert result.json()['error']['fields'] == {
        'content': 'REQUIRED', 'blockers': 'REQUIRED',
        'expected_at': 'TIMEZONE_REQUIRED', 'artifact': 'REQUIRED',
    }
    req = body(task, submit_for_acceptance=True, artifact='合成文件')
    receipt_url = employee_url + '/progress-receipts/' + req['idempotency_key']
    assert c.get(receipt_url).json()['error']['code'] == 'PROGRESS_RECEIPT_NOT_FOUND_UNCONFIRMED'
    submitted = ok(c.post(employee_url + '/progress', json=req))
    assert ok(c.get(receipt_url))['response'] == submitted
    reviewed = ok(c.post('/api/v1/demo-mvp/tasks/' + task['id'] + '/review', json={
        'version': submitted['version'], 'idempotency_key': str(uuid4()),
        'decision': 'accept', 'reason': '合成完成',
    }))
    assert c.post(path(task), json=request(reviewed)).json()['error']['code'] == 'TASK_NOT_ACTIVE'
    assert ok(c.get(receipt_url))['response']['status'] == 'awaiting_acceptance'


def test_explicit_daily_opt_in_mock_unknown_and_same_request_lookup(employee):
    """Require explicit event approval and preserve one unknown mock send across replay and receipt lookup."""
    from app import owner_push as push, owner_push_daily as daily
    from test_employee_lifecycle_events import outboxes

    c = employee['c']
    task = employee['seed']()
    policy_path, policy = standing(employee)
    baseline = ok(c.post(path(task), json=request(task)))
    assert baseline['push']['blocked_code'] == 'EVENT_NOT_APPROVED'
    daily.disable()
    policy.update(authorization_id=str(uuid4()), allowed_events=['reminder', 'supplemental_instruction'])
    save(policy_path, policy)
    daily.approve()
    daily.enable()

    first_req = request(task, 'supplemental_instruction', content='合成私密指令')
    first = ok(c.post(path(task), json=first_req))
    assert first['push']['state'] == 'pending'
    box = next(row for row in outboxes() if row[2]['event_id'] == first['event_id'])
    sender, calls = adapter(employee, timeout=True)
    result = asyncio.run(push.dispatch_one(box[0], box[1], sender=sender))
    assert result['state'] == 'unknown'
    wire = next(r for r in calls if r.url.path.endswith('/asyncsend_v2'))
    assert json.loads(wire.content)['msg']['action_card']['single_url'].endswith('/app/?task_id=' + task['id'])
    card = json.loads(wire.content)['msg']['action_card']
    assert card['markdown'].split('\n\n[遇到问题？点此反馈](', 1)[0] == '## 领导补充指令\n\n任务：' + task['title']
    # The external card links to private content instead of embedding the instruction itself.
    assert '合成私密指令' not in wire.content.decode()
    receipt = path(task) + '/receipts/' + first_req['idempotency_key']
    assert ok(c.get(receipt))['push']['state'] == 'unknown'
    assert ok(c.post(path(task), json=first_req))['event_id'] == first['event_id']
    later = ok(c.post(path(task), json=request(task)))
    assert later['in_app_state'] == 'persisted'
    assert later['push'] == {'state': 'blocked', 'blocked_code': 'OWNER_GLOBAL_HALTED_UNKNOWN'}
    assert len(outboxes()) == 2
    assert sum(r.url.path.endswith('/asyncsend_v2') for r in calls) == 1
