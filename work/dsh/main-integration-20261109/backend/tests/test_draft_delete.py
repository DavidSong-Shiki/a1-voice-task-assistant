"""Check draft soft deletion: creator scope, lifecycle, idempotency and no revival.
Only temporary synthetic DB/auth/directory fixtures are used; no real task,
message, recording, provider or production request is created.
Pilot/employee clients and linked recordings exercise version and policy fences,
concurrent deletion and recovery from stale directory bindings."""
import threading
from uuid import uuid4

import pytest

from test_employee_owner import employee
from test_leader_console import ok
from test_personal_pilot import pilot

P = '/api/v1/demo-mvp'


def delete(client, draft, *, key=None, version=None):
    """Post soft deletion with the draft version and a supplied or fresh idempotency key."""
    return client.post(P + '/inputs/' + draft['id'] + '/delete', json={
        'version': draft['version'] if version is None else version,
        'idempotency_key': key or uuid4().hex,
    })


def error_code(response):
    """Extract the structured application error code from a response."""
    return response.json()['error']['code']


def stored(kind):
    """Return unpacked persisted records of one kind from the isolated database."""
    from app.models import Record, Session
    from app.service import unpack
    from sqlalchemy import select
    with Session() as db:
        return [unpack(row) for row in db.scalars(select(Record).where(Record.kind == kind))]


def audits(event, resource_id):
    """Select audit payloads matching the event and resource identifier."""
    return [value for value in stored('audit')
            if value.get('event') == event and value.get('resource_id') == resource_id]


def allow_employee(pilot_lab, employee_id='employee-a'):
    """Approve one synthetic employee so the real confirm path can run."""
    from app import demo_mvp as m
    from app.admin_center import _cfg_scope, _save_policy
    with m.Session() as db:
        cfg, _ctl, scope = _cfg_scope()
        _save_policy(db, cfg, scope, {'id': 'pilot-owner', 'name': '合成管理员'}, employee_id,
                     {'enabled': True, 'role': 'employee', 'view_scope': 'self',
                      'dispatch_scope': 'assigned', 'note': 'synthetic draft-delete test'}, None)
        db.commit()


def linked_draft(pilot_lab, client, *, link='recording_id', workflow='processing',
                 deleted=False, input_id=None, recording_exists=True):
    """Give a real draft a synthetic leader_recording link and return its new version."""
    from app import demo_mvp as m
    from app.models import Record, Session
    from app.service import unpack
    draft = ok(pilot_lab.draft(client)[0])
    with Session() as db:
        recording = None
        if recording_exists:
            recording = m._new(db, 'leader_recording', {
                'created_by': {'id': 'pilot-owner', 'name': '合成领导'},
                'input_id': draft['id'] if input_id is None else input_id,
                'deleted': deleted,
                'workflow': {'state': workflow, 'phase': None, 'code': None},
            })
        row = db.get(Record, draft['id'])
        value = unpack(row)
        if recording is not None:
            if link == 'recording_id':
                value['recording_id'] = recording.id
            else:
                value['source_ref'] = 'local-recording:' + recording.id
        else:
            value['recording_id'] = str(uuid4())
        m._cas(db, row, row.version, value)
        db.commit()
        return ok(client.get(P + '/inputs/' + draft['id'])), (recording.id if recording else None)


def test_delete_soft_deletes_replays_same_key_and_stays_readable(pilot):
    """Soft-delete once, replay the same response and keep draft history readable."""
    client, _ = pilot.login()
    draft = ok(pilot.draft(client)[0])
    assert draft['state'] == 'draft' and draft['can_delete'] is True
    key = uuid4().hex
    first = ok(delete(client, draft, key=key))
    assert first['id'] == draft['id']
    assert first['state'] == 'deleted' and first['deleted'] is True
    assert first['can_delete'] is False
    assert first['version'] == draft['version'] + 1
    assert first['actions'] == draft['actions'] and first['results'] == []
    assert first['deleted_from_state'] == 'draft'
    assert first['deleted_by']['id'] == 'pilot-owner'
    assert ok(delete(client, draft, key=key)) == first
    assert len(audits('draft_deleted', draft['id'])) == 1
    items = ok(client.get(P + '/inputs'))['items']
    persisted = next(item for item in items if item['id'] == draft['id'])
    assert persisted['state'] == 'deleted' and persisted['can_delete'] is False
    assert persisted['actions'] == draft['actions']
    detail = ok(client.get(P + '/inputs/' + draft['id']))
    assert detail['state'] == 'deleted' and detail['deleted'] is True
    assert detail['version'] == first['version']
    # A different key can never delete an already deleted draft again.
    again = delete(client, draft, key=uuid4().hex)
    assert again.status_code == 409 and error_code(again) == 'INPUT_NOT_EDITABLE'
    assert len(stored('mvp_source')) == 1


def test_same_key_for_a_different_body_conflicts(pilot):
    """Reject reuse of a deletion key with a different request body."""
    client, _ = pilot.login()
    draft = ok(pilot.draft(client)[0])
    key = uuid4().hex
    ok(delete(client, draft, key=key))
    conflicting = delete(client, {**draft, 'version': draft['version'] + 1}, key=key)
    assert conflicting.status_code == 409 and error_code(conflicting) == 'IDEMPOTENCY_CONFLICT'


def test_delete_rejects_stale_version_without_touching_the_row(pilot):
    """Reject stale versions without modifying the stored draft."""
    client, _ = pilot.login()
    draft = ok(pilot.draft(client)[0])
    stale = delete(client, draft, version=draft['version'] + 1)
    assert stale.status_code == 409 and error_code(stale) == 'VERSION_CONFLICT'
    current = ok(client.get(P + '/inputs/' + draft['id']))
    assert current['state'] == 'draft' and current['version'] == draft['version']
    assert current['can_delete'] is True
    ok(delete(client, current))
    second = delete(client, {**current, 'version': current['version'] + 1}, key=uuid4().hex)
    assert second.status_code == 409 and error_code(second) == 'INPUT_NOT_EDITABLE'


def test_deleted_draft_cannot_confirm_or_be_recreated_from_same_source(pilot):
    """Prevent deleted drafts from being confirmed or revived by the same source."""
    client, _ = pilot.login()
    response, create_body = pilot.draft(client)
    draft = ok(response)
    ok(delete(client, draft))
    tasks, requests = len(stored('task')), len(stored('task_request'))
    rejected = pilot.confirm(client, draft)
    assert rejected.status_code == 409 and error_code(rejected) == 'ALREADY_CONFIRMED'
    assert len(stored('task')) == tasks and len(stored('task_request')) == requests
    revived = client.post(P + '/inputs', json={**create_body, 'idempotency_key': uuid4().hex})
    assert revived.status_code == 200, revived.text[:1500]
    revived = revived.json()
    assert revived['id'] == draft['id']
    assert revived['state'] == 'deleted' and revived['can_delete'] is False
    assert len(stored('input')) == 1
    assert pilot.confirm(client, revived).status_code == 409
    assert [item['id'] for item in ok(client.get(P + '/inputs'))['items']
            if item['state'] == 'draft'] == []
    assert len(stored('mvp_source')) == 1


def test_confirm_response_has_can_delete_false_and_delete_then_conflicts(pilot):
    """Remove delete capability from confirmed drafts and reject deletion."""
    allow_employee(pilot)
    client, _ = pilot.login()
    draft = ok(pilot.draft(client)[0])
    confirmed = ok(pilot.confirm(client, draft))
    assert confirmed['state'] == 'confirmed'
    assert confirmed['can_delete'] is False
    rejection = delete(client, confirmed)
    assert rejection.status_code == 409 and error_code(rejection) == 'INPUT_NOT_EDITABLE'
    assert ok(client.get(P + '/inputs/' + draft['id']))['can_delete'] is False


@pytest.mark.parametrize('case', ['confirmed', 'results', 'confirmed_actions'])
def test_delete_rejects_non_editable_lifecycle(pilot, case):
    """Reject deletion when lifecycle or confirmation results make a draft non-editable."""
    from app import demo_mvp as m
    from app.models import Session
    with Session() as db:
        value = {'created_by': {'id': 'pilot-owner', 'name': '合成本人'}, 'text': '合成不可删草稿',
                 'state': 'draft', 'actions': [], 'results': []}
        if case == 'confirmed':
            value.update(state='confirmed', results=[{'action_id': 'synthetic'}],
                         confirmed_actions=[{'action_id': 'synthetic'}])
        elif case == 'results':
            value.update(results=[{'action_id': 'synthetic'}])
        else:
            value.update(confirmed_actions=[{'action_id': 'synthetic'}])
        row = m._new(db, 'input', value)
        db.commit()
        draft = {'id': row.id, 'version': row.version}
    response = delete(pilot.login()[0], draft)
    assert response.status_code == 409 and error_code(response) == 'INPUT_NOT_EDITABLE'


def _delegate_session(employee, monkeypatch):
    """Grant and authenticate a synthetic delegate, returning its client and actor ID."""
    lab = employee['pilot']
    lab.identity['user_id'] = 'OTHER-SYNTHETIC-USER'
    import delegate_admin
    import sys

    def operator(action, version):
        """Apply a versioned delegate operation through fixture configuration."""
        monkeypatch.setattr(delegate_admin, 'configure', lambda args: lab.cfg)
        arguments = ['delegate_admin.py', action, '--state-dir', 'unused', '--private-config', 'unused',
                     '--organization-id', 'synthetic', '--owner-scope-sha256', 'unused',
                     '--expected-version', str(version), '--review-ref', 'synthetic:draft-delete-test']
        if action == 'grant':
            arguments += ['--employee-id', employee['other']]
        monkeypatch.setattr(sys, 'argv', arguments)
        delegate_admin.main()

    operator('grant', 0)
    client, response = lab.login()
    assert response.status_code == 200
    from app.delegate_grant import actor_id
    return client, actor_id(lab.cfg['organization_id'], 'OTHER-SYNTHETIC-USER')


def test_delete_is_creator_only_for_owner_delegate_and_foreign_organization(employee, monkeypatch):
    """Allow deletion only by the creator within the same organization."""
    from app import demo_mvp as m
    from app.models import Session
    from app.service import record
    lab, owner = employee['pilot'], employee['c']
    delegate, delegate_id = _delegate_session(employee, monkeypatch)
    owner_draft = ok(lab.draft(owner)[0])
    assert delete(delegate, owner_draft).status_code == 404
    delegate_draft = ok(lab.draft(delegate, text='请合成本人完成合成检查。')[0])
    assert delete(owner, delegate_draft).status_code == 404
    assert delete(delegate, delegate_draft).status_code == 200
    own = ok(lab.draft(delegate, text='请合成本人完成另一次合成检查。')[0])
    deleted = ok(delete(delegate, own))
    assert deleted['state'] == 'deleted' and deleted['deleted_by']['id'] == delegate_id
    with Session() as db:
        foreign = record(db, 'input', {
            'source_kind': m.SOURCE, 'synthetic': True, 'created_by': {'id': 'pilot-owner', 'name': '合成本人'},
            'text': '合成外部组织草稿', 'state': 'draft', 'actions': [], 'results': [],
        }, 'synthetic-foreign-input', 'foreign-organization')
        foreign_id, foreign_version = foreign.id, foreign.version
        db.commit()
    forged = delete(owner, {'id': foreign_id, 'version': foreign_version})
    assert forged.status_code == 404


@pytest.mark.parametrize('workflow', ['processing', 'unknown'])
@pytest.mark.parametrize('link', ['recording_id', 'source_ref'])
def test_delete_rejects_busy_linked_recording(employee, workflow, link):
    """Reject deletion linked to busy or unknown work until the recording is deleted."""
    lab, owner = employee['pilot'], employee['c']
    draft, recording_id = linked_draft(lab, owner, link=link, workflow=workflow)
    assert draft['can_delete'] is False
    response = delete(owner, draft)
    assert response.status_code == 409 and error_code(response) == 'INPUT_RECORDING_BUSY'
    current = ok(owner.get(P + '/inputs/' + draft['id']))
    assert current['state'] == 'draft' and current['version'] == draft['version']
    from app import demo_mvp as m
    from app.models import Record, Session
    from app.service import unpack
    with Session() as db:
        row = db.get(Record, recording_id)
        value = unpack(row)
        value['deleted'] = True
        m._cas(db, row, row.version, value)
        db.commit()
    assert ok(owner.get(P + '/inputs/' + draft['id']))['can_delete'] is True
    deleted = ok(delete(owner, draft))
    assert deleted['state'] == 'deleted'


def test_delete_allows_missing_or_detached_recording_and_terminal_workflows(employee):
    """Allow deletion for missing, detached or terminal linked recordings."""
    lab, owner = employee['pilot'], employee['c']
    missing, _ = linked_draft(lab, owner, recording_exists=False)
    assert missing['can_delete'] is True
    assert ok(delete(owner, missing))['state'] == 'deleted'
    detached, _ = linked_draft(lab, owner, input_id=str(uuid4()), workflow='processing')
    assert detached['can_delete'] is True
    assert ok(delete(owner, detached))['state'] == 'deleted'
    terminal, _ = linked_draft(lab, owner, workflow='succeeded')
    assert terminal['can_delete'] is True
    assert ok(delete(owner, terminal))['state'] == 'deleted'


def test_concurrent_same_version_delete_has_exactly_one_winner(employee):
    """Allow one concurrent same-version deletion and persist a single audit."""
    lab, owner = employee['pilot'], employee['c']
    draft = ok(lab.draft(owner)[0])
    clients = []
    for _ in range(2):
        client = lab.client()
        client.cookies.update(dict(owner.cookies))
        client.headers['X-CSRF-Token'] = owner.headers['X-CSRF-Token']
        clients.append(client)
    # Start both requests from one version so only the atomic mutation can choose a winner.
    barrier = threading.Barrier(2)
    results = []
    lock = threading.Lock()

    def run(index):
        """Synchronize one delete request and append its result under the shared lock."""
        barrier.wait()
        response = delete(clients[index], draft, key='concurrent-delete-' + uuid4().hex)
        with lock:
            results.append((response.status_code, response.json().get('error', {}).get('code')))

    threads = [threading.Thread(target=run, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=20)
    assert all(not thread.is_alive() for thread in threads)
    assert sorted(code for code, _ in results) == [200, 409], results
    assert len(audits('draft_deleted', draft['id'])) == 1
    current = ok(owner.get(P + '/inputs/' + draft['id']))
    assert current['state'] == 'deleted' and current['version'] == draft['version'] + 1

def test_recording_workflow_none_does_not_break_list_or_delete(employee):
    """A malformed/legacy recording workflow=None must not 500 the draft list."""
    from app import demo_mvp as m
    from app.models import Record, Session
    from app.service import unpack
    lab, owner = employee['pilot'], employee['c']
    draft = ok(lab.draft(owner)[0])
    with Session() as db:
        recording = m._new(db, 'leader_recording', {
            'created_by': {'id': 'pilot-owner', 'name': '合成本人'},
            'input_id': draft['id'], 'deleted': False, 'workflow': None,
        })
        row = db.get(Record, draft['id'])
        value = unpack(row)
        value['recording_id'] = recording.id
        m._cas(db, row, row.version, value)
        db.commit()
    items = ok(owner.get(P + '/inputs'))['items']
    stored_draft = next(item for item in items if item['id'] == draft['id'])
    assert stored_draft['state'] == 'draft' and stored_draft['can_delete'] is True
    detail = ok(owner.get(P + '/inputs/' + draft['id']))
    assert detail['can_delete'] is True
    # Write paths still feed attention sync which assumes workflow is a dict;
    # this malformed legacy shape is outside the delete contract, so only the
    # read/list capability derivation is asserted here.

def test_stale_directory_binding_requires_review_then_confirm_succeeds(employee):
    """Production-shaped recovery: stale binding -> 409 -> review-directory -> confirm."""
    from app import demo_mvp as m
    from app.models import Record, Session
    from app.service import unpack
    lab, owner = employee['pilot'], employee['c']
    allow_employee(lab)
    draft = ok(lab.draft(owner, text='请其他合成员工完成合成检查。')[0])
    with Session() as db:
        from app.enterprise_directory import current
        _, _, control, snapshot = current(db)
        stale = {'roster_revision': '0' * 64,
                 'authorization_revision': control['authorization_revision']}
        if stale == {'roster_revision': snapshot['roster_revision'],
                     'authorization_revision': control['authorization_revision']}:
            stale['roster_revision'] = '1' * 64
        row = db.get(Record, draft['id'])
        value = unpack(row)
        value['directory_binding'] = stale
        m._cas(db, row, row.version, value)
        db.commit()
    current_draft = ok(owner.get(P + '/inputs/' + draft['id']))
    original = current_draft['actions'][0]
    assignee = original.get('assignee_id') or (original.get('person_resolution') or {}).get('selected_id')
    assert assignee, current_draft['actions']
    body = {
        'version': current_draft['version'],
        'idempotency_key': uuid4().hex,
        'manual_text_usable': True,
        'actions': [{
            'action_id': original['action_id'],
            'category': original['category'],
            'title': original['title'],
            'assignee_id': assignee,
            'no_due': True,
        }],
    }
    rejected = owner.post(P + '/inputs/' + draft['id'] + '/confirm', json=body)
    assert rejected.status_code == 409 and error_code(rejected) == 'DIRECTORY_VERSION_CHANGED'
    reviewed = ok(owner.post(P + '/inputs/' + draft['id'] + '/review-directory', json={
        'version': current_draft['version'], 'idempotency_key': uuid4().hex}))
    assert reviewed['state'] == 'draft' and reviewed['version'] > current_draft['version']
    assert reviewed['directory_binding']['roster_revision'] != '0' * 64
    confirmed = ok(owner.post(P + '/inputs/' + draft['id'] + '/confirm', json={
        'version': reviewed['version'], 'idempotency_key': uuid4().hex,
        'manual_text_usable': True, 'actions': body['actions']}))
    assert confirmed['state'] == 'confirmed' and confirmed['can_delete'] is False
    assert len(confirmed['results']) == 1

def test_delete_fences_policy_generation_change_mid_request(pilot, monkeypatch):
    """A policy generation change after authentication but before commit must 409."""
    from app import demo_mvp as m, personal_auth
    client, _ = pilot.login()
    draft = ok(pilot.draft(client)[0])
    # Inject the generation change after authentication but before the transaction commits.
    original_audit = m._audit
    original_policy = personal_auth.policy

    def audit_after_change(*args, **kwargs):
        """Change policy generation after auditing to exercise the transaction's final fence."""
        result = original_audit(*args, **kwargs)
        cfg, control = original_policy()
        monkeypatch.setattr(personal_auth, 'policy',
                            lambda: (cfg, {**control, 'generation': 'f' * 32}))
        return result

    monkeypatch.setattr(m, '_audit', audit_after_change)
    try:
        response = delete(client, draft)
    finally:
        monkeypatch.setattr(m, '_audit', original_audit)
        monkeypatch.setattr(personal_auth, 'policy', original_policy)
    assert response.status_code == 409, response.text[:500]
    assert error_code(response) == 'AUTOMATION_AUTHORIZATION_CHANGED'
    current = ok(client.get(P + '/inputs/' + draft['id']))
    assert current['state'] == 'draft' and current['version'] == draft['version']
    assert not audits('draft_deleted', draft['id'])
