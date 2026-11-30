"""Check synthetic HTTP regressions for departure review findings 1 through 6.
Shared departure fixtures, direct mutations and the real state validator cover
normal closure, employment changes, custodians and linked requests without delivery.
Closed tasks and obsolete employment episodes must not regain resolution authority."""
from uuid import uuid4
import pytest
from test_personal_pilot import pilot  # noqa: F401
from test_member_full_open import members, login  # noqa: F401
from test_departure_resolution import lab, seed, depart, path, payload  # noqa: F401
from test_departure_notifications import rows
from test_member_employment import command
from test_leader_console import ok
from test_state_validator_app_writes import _validate_state


def patch_task(task, **updates):
    """Persist controlled task mutations through the application's versioned update helper."""
    from app import demo_mvp as m
    from app.models import Record
    from app.service import unpack
    with m.Session() as db:
        row = db.get(Record, task['id']); value = unpack(row)
        value.update(updates); m._cas(db, row, row.version, value); db.commit()


def review(client, task, version, *, owner=False):
    """Submit acceptance through the owner or leader endpoint and return the raw response."""
    prefix = '/api/v1/demo-mvp' if owner else '/api/v1/leader'
    return client.post(prefix + '/tasks/' + task['id'] + '/review', json={
        'version': version, 'decision': 'accept', 'reason': '合成验收', 'idempotency_key': uuid4().hex})


def custody(lab, target, version=1):
    """Set the departed member's custodian with a versioned employment command."""
    return ok(command(lab['client'], '/custodian', member_id=lab['ids']['MEMBER-A'],
                      version=version, key=uuid4().hex, custodian_id=target))


@pytest.mark.parametrize('action', ['cancel_archive', 'reassign'])
def test_normal_acceptance_closes_case_and_rejects_resolution(lab, action):
    """Close the case on normal acceptance and reject later departure resolution."""
    task = seed(lab); depart(lab)
    body = payload(lab['client'], task, action, target_id=lab['ids']['MEMBER-B'])
    accepted = ok(review(lab['client'], task, body['version'], owner=True))
    snapshot = ok(lab['client'].get(path(task)))
    assert snapshot['case']['status'] == 'resolved'
    resolution = snapshot['case']['resolution']
    assert resolution['action'] == 'closed_normally' and resolution['by'] is None and resolution['target'] is None
    assert snapshot['actions'] == []
    response = lab['client'].post(path(task), json={**body, 'version': accepted['version']})
    assert response.status_code == 409 and 'TASK_ALREADY_CLOSED' in response.text
    assert ok(lab['client'].get('/api/v1/tasks/' + task['id']))['item']['status'] == 'completed'
    assert all(v['state'] == 'blocked' and v['blocked_code'] == 'CASE_REVOKED'
               for _, v in rows(task) if v.get('owner_push_outbox'))
    _validate_state(lab['pilot'])


@pytest.mark.parametrize('status', ['completed', 'cancelled', 'terminated', 'replied'])
def test_terminal_pending_case_cannot_be_processed(lab, status):
    """Reject resolution of terminal tasks even if their departure case is pending."""
    task = seed(lab); depart(lab); body = payload(lab['client'], task)
    patch_task(task, status=status)
    snapshot = ok(lab['client'].get(path(task)))
    assert snapshot['actions'] == []
    response = lab['client'].post(path(task), json={**body, 'version': snapshot['task_version']})
    assert response.status_code == 409 and 'TASK_ALREADY_CLOSED' in response.text
    _validate_state(lab['pilot'])


def test_return_revokes_old_custodian_and_outbox(lab):
    """Revoke old custodian actions and outbox eligibility after a member returns."""
    task = seed(lab, creator=lab['ids']['MEMBER-A'], receiver=lab['ids']['MEMBER-B']); depart(lab)
    custody(lab, lab['ids']['MEMBER-C']); client = login(lab, 'MEMBER-C'); body = payload(client, task)
    ok(command(lab['client'], '/return-confirm', member_id=lab['ids']['MEMBER-A'], version=2, key=uuid4().hex))
    response = client.post(path(task), json=body)
    assert response.status_code == 409 and 'CASE_REVOKED' in response.text
    assert ok(client.get(path(task)))['case']['status'] == 'revoked'
    assert all(v['blocked_code'] == 'CASE_REVOKED' for _, v in rows(task) if v.get('owner_push_outbox'))
    _validate_state(lab['pilot'])


@pytest.mark.parametrize('employment_update', [{'status': 'active'}, {'episode_id': 'dep_abcdef123456'}])
def test_stale_pending_case_employment_fence(lab, employment_update):
    """Reject stale employment episodes before resolution or custodian acceptance."""
    from app import demo_mvp as m, member_employment as e
    from app.service import unpack
    task = seed(lab, creator=lab['ids']['MEMBER-A'], receiver=lab['ids']['MEMBER-B']); depart(lab)
    custody(lab, lab['ids']['MEMBER-C']); client = login(lab, 'MEMBER-C'); body = payload(client, task)
    with m.Session() as db:
        row = e.employment_row(db, lab['ids']['MEMBER-A']); value = unpack(row)
        # A pending case must match the current departure episode, not merely its stored case status.
        value.update(employment_update); m._cas(db, row, row.version, value); db.commit()
    response = client.post(path(task), json=body)
    assert response.status_code == 409 and 'CASE_REVOKED' in response.text
    assert review(client, task, body['version']).status_code == 404
    _validate_state(lab['pilot'])


def test_custodian_accepts_preserving_creator_and_closes_case(lab):
    """Let the current custodian accept while preserving the creator and closing the case."""
    task = seed(lab, creator=lab['ids']['MEMBER-A'], receiver=lab['ids']['MEMBER-B']); depart(lab)
    custody(lab, lab['ids']['MEMBER-C']); client = login(lab, 'MEMBER-C')
    detail = ok(client.get('/api/v1/tasks/' + task['id']))['item']
    assert detail['status'] == 'awaiting_acceptance'
    assert review(lab['client'], task, detail['version'], owner=True).status_code == 404
    accepted = ok(review(client, task, detail['version']))
    assert accepted['created_by']['id'] == lab['ids']['MEMBER-A']
    assert accepted['reviews'][-1]['author']['id'] == lab['ids']['MEMBER-C']
    snapshot = ok(client.get(path(task)))
    assert snapshot['case']['status'] == 'resolved' and snapshot['case']['resolution']['action'] == 'closed_normally'
    assert snapshot['actions'] == []
    _validate_state(lab['pilot'])


def test_linked_request_reassign_rejected(lab):
    """Reject reassignment of linked requests while keeping cancellation available."""
    linked = seed(lab); task = seed(lab, kind='task_request', status='open')
    patch_task(task, linked_task_id=linked['id']); depart(lab)
    assert ok(lab['client'].get(path(task)))['actions'] == ['cancel_archive']
    body = payload(lab['client'], task, 'reassign', target_id=lab['ids']['MEMBER-B'])
    response = lab['client'].post(path(task), json=body)
    assert response.status_code == 409 and 'LINKED_REQUEST_REASSIGN_UNSUPPORTED' in response.text
    assert ok(lab['client'].get(path(task)))['case']['status'] == 'pending'
    _validate_state(lab['pilot'])


def test_reply_completes_request_and_archives_departed_creator(lab):
    """Complete a replied request, archive its departed creator and close the case."""
    task = seed(lab, creator=lab['ids']['MEMBER-A'], receiver=lab['ids']['MEMBER-B'], kind='task_request', status='open')
    patch_task(task, linked_task_id=None, result_schema='legacy.free_text'); depart(lab)
    custody(lab, lab['ids']['MEMBER-C']); client = login(lab, 'MEMBER-B')
    detail = ok(client.get('/api/v1/tasks/' + task['id']))['item']
    result = ok(client.post('/api/v1/employee/requests/' + task['id'] + '/reply', json={
        'version': detail['version'], 'content': '合成汇报', 'result': '合成结果', 'idempotency_key': uuid4().hex}))
    assert result['status'] == 'completed'
    assert result['archived_for'][lab['ids']['MEMBER-A']]['reason'] == 'member_departed'
    custodian = login(lab, 'MEMBER-C'); snapshot = ok(custodian.get(path(task)))
    assert snapshot['case']['resolution']['action'] == 'closed_normally' and snapshot['actions'] == []
    _validate_state(lab['pilot'])


def test_custodian_switch_notifies_new_recipient_and_blocks_old(lab):
    # Fixture D uses the active owner's directory identity.
    """Notify a new custodian once and block old delivery without touching unrelated cases."""
    from app import demo_mvp as m
    from app.models import Record
    from app.service import unpack
    task = seed(lab, creator=lab['ids']['MEMBER-A'], receiver=lab['ids']['MEMBER-B'])
    # Keep an unrelated case as a control against broad notice invalidation during custodian changes.
    unrelated = seed(lab, receiver=lab['ids']['MEMBER-C'])
    depart(lab, lab['ids']['MEMBER-C']); unrelated_before = rows(unrelated)
    # Restore C's employment so C can receive custody; preserve unrelated notice for isolation check.
    ok(command(lab['client'], '/return-confirm', member_id=lab['ids']['MEMBER-C'], version=1, key=uuid4().hex))
    unrelated_before = rows(unrelated); depart(lab)
    custody(lab, lab['ids']['MEMBER-C'])
    old = next(identifier for identifier, v in rows(task) if v.get('owner_push_outbox') and v.get('recipient_stable_id') == lab['ids']['MEMBER-C'])
    with m.Session() as db:
        row = db.get(Record, old); value = unpack(row)
        value.update(state='pending', blocked_code=None); m._cas(db, row, row.version, value); db.commit()
    custody(lab, lab['owner'], version=2); custody(lab, lab['owner'], version=3)
    values = dict(rows(task))
    assert values[old]['state'] == 'blocked' and values[old]['blocked_code'] == 'CASE_REVOKED'
    inbox = [v for v in values.values() if v.get('leader_inbox')]
    assert len(inbox) == 2 and {v['recipient_id'] for v in inbox} == {lab['ids']['MEMBER-C'], 'pilot-owner'}
    assert len([v for v in values.values() if v.get('owner_push_outbox')]) == 2
    assert rows(unrelated) == unrelated_before
    _validate_state(lab['pilot'])
