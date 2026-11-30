"""Exercise isolated departure decisions through leader/task HTTP endpoints.
Synthetic member identities, admin grants and seeded tasks/requests cover
cancellation, archival, reassignment and custodian access without real providers.
Version checks and idempotency must preserve ownership, progress and case history."""
from uuid import uuid4
import pytest
from sqlalchemy import select
from test_personal_pilot import pilot  # noqa: F401
from test_member_full_open import members, login, set_policy  # noqa: F401
from test_admin_center import grant
from test_leader_console import ok
from test_member_employment import command

@pytest.fixture
def lab(members):
    """Provide an authenticated owner and enabled member policies for departure cases."""
    owner = login(members, members['pilot'].cfg['owner_user_id'])
    grant(members['pilot'])
    for identifier in members['ids'].values():
        set_policy(members, identifier)
    return {**members, 'client': owner}


def seed(lab, *, creator='pilot-owner', receiver=None, kind='task', status='awaiting_acceptance'):
    """Seed a task or request with preserved progress, acknowledgement and attachments."""
    from app import demo_mvp as m, enterprise_directory as directory
    with m.Session() as db:
        assignee = directory.assignment_member(db, receiver or lab['ids']['MEMBER-A'])
        row = m._new(db, kind, {'title': '离职合成任务', 'created_by': {'id': creator, 'name': '合成下派人'},
            'assignee': assignee, 'status': status, 'due_at': None, 'no_due': True,
            'progress_percent': 70, 'progress': [{'at': m.now(), 'content': '保留进度'}],
            'reviews': [], 'report_history': [], 'command_history': [], 'request_kind': 'report',
            'acknowledgment': {'at': m.now(), 'actor': {'id': assignee['id'], 'name': assignee['name']}},
            'reply': None, 'attachment_ids': ['synthetic-preserved']})
        result = m._view(row); db.commit(); return result


def depart(lab, identifier=None):
    """Confirm departure for the selected synthetic member and return its result."""
    return ok(command(lab['client'], '/departure', member_id=identifier or lab['ids']['MEMBER-A']))


def path(task):
    """Return the leader departure-resolution endpoint for a task."""
    return '/api/v1/leader/tasks/' + task['id'] + '/departure-resolution'


def payload(client, task, action='cancel_archive', **extra):
    """Build a resolution request from the current case and task versions."""
    result = ok(client.get(path(task)))
    return {'case_id': result['case']['id'], 'version': result['task_version'],
            'idempotency_key': uuid4().hex, 'action': action, **extra}


@pytest.mark.parametrize('kind', ['task', 'task_request'])
def test_cancel_archive_replay_and_resolved(lab, kind):
    """Cancel and archive once, replay idempotently and reject later resolution actions."""
    client = lab['client']; task = seed(lab, kind=kind); depart(lab)
    view = ok(client.get(path(task)))
    assert view['case']['status'] == 'pending' and len(view['actions']) == 2
    listing = ok(client.get('/api/v1/tasks'))
    assert next(item for item in listing['items'] if item['id'] == task['id'])['departure_case']['id'] == view['case']['id']
    assert ok(client.get('/api/v1/tasks/' + task['id']))['item']['departure_case']['status'] == 'pending'
    body = payload(client, task); result = ok(client.post(path(task), json=body))
    assert result['task']['status'] == 'cancelled' and result['task']['cancelled_at']
    assert result['task']['cancel_reason'] == 'member_departed' and result['case']['status'] == 'resolved'
    assert set(result['task']['archived_for']) == {'pilot-owner', lab['ids']['MEMBER-A']}
    assert all(mark['reason'] == 'member_departed' and mark['episode_id'] == view['case']['episode_id'] for mark in result['task']['archived_for'].values())
    assert ok(client.post(path(task), json=body)) == result
    response = client.post(path(task), json={**body, 'idempotency_key': uuid4().hex})
    assert response.status_code == 409 and 'CASE_RESOLVED' in response.text
    assert ok(client.get(path(task)))['actions'] == []


@pytest.mark.parametrize('kind', ['task', 'task_request'])
def test_reassign_preserves_and_new_receiver_gets_assignment(lab, kind):
    """Reassign while preserving history and notifying the eligible new receiver."""
    from app import demo_mvp as m
    from app.models import Record
    from app.service import unpack
    task = seed(lab, kind=kind); depart(lab)
    client = lab['client']; target = lab['ids']['MEMBER-B']
    body = payload(client, task, 'reassign', target_id=target)
    result = ok(client.post(path(task), json=body))
    # Replay the original command before inspecting reset acknowledgement and preserved history.
    assert ok(client.post(path(task), json=body)) == result
    value = result['task']
    assert value['assignee']['id'] == target and value['status'] == ('pending_reply' if kind == 'task_request' else 'open')
    assert value == ok(client.get('/api/v1/tasks/' + task['id']))['item']
    with m.Session() as db:
        assert unpack(db.get(Record, task['id']))['status'] == 'open'
    for key in ('created_by', 'id', 'created_at', 'progress', 'progress_percent', 'attachment_ids'):
        assert value[key] == task[key]
    assert value['acknowledgment'] is None
    assert value['reassign_history'][0]['from']['id'] == lab['ids']['MEMBER-A']
    assert value['reassign_history'][0]['to']['id'] == target and value['reassign_history'][0]['by']['id'] == 'pilot-owner'
    receiver = login(lab, 'MEMBER-B')
    assert ok(receiver.get('/api/v1/tasks/' + task['id']))['item']['assignee']['id'] == target
    with m.Session() as db:
        notices = [unpack(row) for row in db.scalars(select(Record).where(Record.kind == 'mvp_notice'))]
        assert any(item.get('employee_inbox') and item.get('recipient_id') == target and item.get('task_id') == task['id'] and item.get('message_type') == 'assignment' for item in notices)
        assert any(item.get('task_event_record') and item.get('type') == 'assignment' and item.get('task_id') == task['id'] for item in notices)


def test_errors_visibility_and_revoked(lab):
    """Enforce visibility, version, target eligibility and departure revocation boundaries."""
    task = seed(lab, receiver=lab['ids']['MEMBER-B']); depart(lab, lab['ids']['MEMBER-B'])
    client = lab['client']; body = payload(client, task)
    for native in ('MEMBER-A', 'MEMBER-C'):
        foreign = login(lab, native)
        assert foreign.get(path(task)).status_code == 404
        assert foreign.post(path(task), json=body).status_code == 404
    from app import demo_mvp as m
    from app.models import Record
    from app.service import unpack
    with m.Session() as db:
        row = db.get(Record, task['id']); value = unpack(row)
        value['assignee']['id'] = lab['ids']['MEMBER-A']
        m._cas(db, row, row.version, value); db.commit()
    other = login(lab, 'MEMBER-A')
    assert ok(other.get('/api/v1/tasks/' + task['id']))['item']['departure_case'] is None
    assert next(item for item in ok(other.get('/api/v1/tasks'))['items'] if item['id'] == task['id'])['departure_case'] is None
    conflict = client.post(path(task), json=body)
    assert conflict.status_code == 409 and 'VERSION_CONFLICT' in conflict.text
    body = payload(client, task, 'reassign')
    for target in (lab['ids']['MEMBER-A'], lab['ids']['MEMBER-B'], 'missing'):
        response = client.post(path(task), json={**body, 'target_id': target})
        assert response.status_code == 400 and 'TARGET_NOT_ASSIGNABLE' in response.text
    set_policy(lab, lab['ids']['MEMBER-C'], False)
    response = client.post(path(task), json={**body, 'target_id': lab['ids']['MEMBER-C']})
    assert response.status_code == 400 and 'TARGET_NOT_ASSIGNABLE' in response.text
    ok(command(client, '/departure/revoke', member_id=lab['ids']['MEMBER-B'], version=1, key='revoke-resolution-case'))
    response = client.post(path(task), json=body)
    assert response.status_code == 409 and 'CASE_REVOKED' in response.text
    assert ok(client.get(path(task)))['actions'] == []


def test_custodian_member_can_see_and_resolve(lab):
    """Allow the designated custodian to resolve without replacing the original creator."""
    task = seed(lab, creator=lab['ids']['MEMBER-A'], receiver=lab['ids']['MEMBER-B']); depart(lab)
    assert lab['client'].get(path(task)).status_code == 404
    ok(command(lab['client'], '/custodian', member_id=lab['ids']['MEMBER-A'], version=1,
               key='custodian-resolution', custodian_id=lab['ids']['MEMBER-C']))
    custodian = login(lab, 'MEMBER-C')
    assert ok(custodian.get(path(task)))['case']['role'] == 'creator'
    assert any(item['id'] == task['id'] for item in ok(custodian.get('/api/v1/tasks'))['items'])
    assert ok(custodian.get('/api/v1/tasks/' + task['id']))['item']['departure_case']
    response = ok(custodian.post(path(task), json=payload(custodian, task)))
    assert response['task']['created_by']['id'] == lab['ids']['MEMBER-A'] and response['task']['status'] == 'cancelled'


def test_allowlists_exact_methods():
    """Allow only GET and POST on the exact departure-resolution route."""
    from app import personal_auth as auth
    url = '/api/v1/leader/tasks/' + str(uuid4()) + '/departure-resolution'
    for allowed in (auth.allowed, auth.delegate_allowed, auth.member_allowed):
        assert allowed('GET', url) and allowed('POST', url)
        assert not allowed('DELETE', url)


def test_delegate_alias_maps_case_inbox_and_actions(lab, monkeypatch):
    """Map a delegate employee identity to case access, inbox and resolution actor."""
    import sys
    import delegate_admin
    from app.delegate_grant import actor_for_employee
    from test_departure_notifications import rows
    target = lab['ids']['MEMBER-C']
    monkeypatch.setattr(delegate_admin, 'configure', lambda args: lab['pilot'].cfg)
    monkeypatch.setattr(sys, 'argv', ['delegate_admin.py', 'grant', '--state-dir', 'unused',
        '--private-config', 'unused', '--organization-id', 'synthetic', '--owner-scope-sha256', 'unused',
        '--expected-version', '0', '--review-ref', 'synthetic:departure-test', '--employee-id', target])
    delegate_admin.main()
    actor = actor_for_employee(target)
    task = seed(lab, creator=actor); depart(lab)
    client = login(lab, 'MEMBER-C')
    assert ok(client.get('/api/v1/auth/session'))['user']['id'] == actor
    assert ok(client.get(path(task)))['case']['status'] == 'pending'
    assert [v for _, v in rows(task) if v.get('leader_inbox')][0]['recipient_id'] == actor
    assert any(item['task_id'] == task['id'] for item in ok(client.get('/api/v1/leader/messages'))['items'])
    result = ok(client.post(path(task), json=payload(client, task)))
    assert result['case']['resolution']['by']['id'] == actor
    assert lab['client'].get(path(task)).status_code == 404
