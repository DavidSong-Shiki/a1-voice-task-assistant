"""Verify role-scoped revision tokens for committed backend changes.
Employee and personal-pilot fixtures plus fake recording providers exercise
cross-session visibility; uncommitted or unrelated changes must not affect tokens."""
import re
from uuid import uuid4

from test_employee_owner import employee
from test_leader_console import ok
from test_live_model_author import setup_live, speak
from test_personal_pilot import pilot


def revision(client, role):
    """Return a role revision after checking its digest shape and no-store response contract."""
    result = client.get(f'/api/v1/{role}/revision')
    value = ok(result)
    assert result.headers['cache-control'] == 'no-store'
    assert set(value) == {'revision'} and re.fullmatch('[0-9a-f]{64}', value['revision'])
    return value['revision']


def test_two_sessions_observe_only_relevant_commits(employee):
    """Sessions observe relevant committed changes while unrelated writes and rolled-back edits stay invisible."""
    lab = employee['pilot']
    leader = employee['c']
    worker = lab.login()[0]
    leader_before = revision(leader, 'leader')
    employee_before = revision(worker, 'employee')
    employee['seed'](employee['other'])
    assert revision(leader, 'leader') != leader_before
    assert revision(worker, 'employee') == employee_before

    task = employee['seed']()
    employee_after = revision(worker, 'employee')
    assert employee_after != employee_before
    from app import demo_mvp as m
    from app.models import Record, Session
    from app.service import unpack
    with Session() as db:
        row = db.get(Record, task['id'])
        m._cas(db, row, row.version, {**unpack(row), 'title': '未提交'})
        # A revision must reflect committed state, even while another session has staged a write.
        assert revision(worker, 'employee') == employee_after
        db.rollback()
    assert revision(worker, 'employee') == employee_after
    leader_after = revision(leader, 'leader')
    ok(worker.post('/api/v1/employee/tasks/'+task['id']+'/ack', json={
        'version': task['version'], 'idempotency_key': str(uuid4())}))
    assert revision(leader, 'leader') != leader_after
    assert revision(worker, 'employee') != employee_after
    assert lab.client().get('/api/v1/employee/revision').status_code == 401
    ok(worker.post('/api/v1/auth/logout', json={}))
    assert worker.get('/api/v1/employee/revision').status_code == 401
    assert leader.get('/api/v1/leader/revision').status_code == 200


def test_automatic_recording_updates_both_role_revisions(pilot, tmp_path):
    """An automatically dispatched owner task changes both role revisions and repeated reads stay stable."""
    lab = setup_live(pilot, tmp_path, owner_recipient=True)
    watcher = pilot.login()[0]
    before = revision(watcher, 'leader')
    employee_before = revision(watcher, 'employee')
    item = speak(lab, '请仓储部李晓峰完成合成检查，不设截止时间。')
    assert item['workflow']['state'] == 'succeeded'
    after = revision(watcher, 'leader')
    assert after != before and revision(watcher, 'leader') == after
    assert revision(watcher, 'employee') != employee_before



def test_recording_deletion_and_message_read_clear_change_revision(employee):
    """Recording deletion and message creation, read, and clear each change the relevant revision."""
    from test_leader_console import recording
    from test_leader_task_messages import path, request
    from test_recording_management_author import delete

    leader = employee['c']
    worker = employee['pilot'].login()[0]
    item = recording(leader)
    before_delete = revision(leader, 'leader')
    ok(delete(leader, [item]))
    assert revision(leader, 'leader') != before_delete

    task = employee['seed']()
    before_message = revision(worker, 'employee')
    message = ok(leader.post(path(task), json=request(task)))
    assert revision(worker, 'employee') != before_message
    inbox = ok(worker.get('/api/v1/employee/messages'))
    for operation in ('read', 'clear'):
        before_operation = revision(worker, 'employee')
        inbox = ok(worker.post('/api/v1/employee/messages/bulk', json={
            'idempotency_key': str(uuid4()), 'revision': inbox['revision'], 'action': operation,
            'ids': [message['message_id']]}))
        assert revision(worker, 'employee') != before_operation
    assert all(row['id'] != message['message_id'] for row in inbox['items'])
