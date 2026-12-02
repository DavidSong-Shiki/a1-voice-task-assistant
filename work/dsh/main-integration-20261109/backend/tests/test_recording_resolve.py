"""Exact recording resolution against isolated synthetic ASGI state; no network."""
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from test_personal_pilot import pilot
from test_leader_console import ok, recording
from test_text_dispatch import setup_directory
from test_member_full_open import members, login
from test_state_validator_app_writes import _validate_state
from app_visibility_fake import visibility_fake
from test_admin_password_login import configured

L = '/api/v1/leader'


def change_record(identifier, **updates):
    from app import demo_mvp as m
    from app.models import Session, Record
    from app.service import unpack
    with Session() as db:
        row = db.get(Record, identifier)
        value = unpack(row)
        value.update(updates)
        m._cas(db, row, row.version, value)
        db.commit()
        return row.version


def pending(c, **updates):
    r = recording(c)
    version = change_record(r['id'], workflow={'state': 'needs_attention', 'phase': 'complete',
                                             'code': 'DEADLINE_UNRESOLVED'}, **updates)
    return r['id'], version


def request_body(people, version):
    person = next(p for p in people['items'] if p['name'] == '宋政良')
    return {'idempotency_key': uuid4().hex, 'recording_version': version,
            **{k: people[k] for k in ('roster_revision', 'authorization_revision')},
            'items': [{'title': '王志明的材料由领导指定的人核对', 'assignee_id': person['id'],
                       'due_at': (datetime.now(timezone.utc) + timedelta(days=2)).isoformat(),
                       'no_due': False}]}


def snapshot():
    from app.models import Session, Record
    with Session() as db:
        return sorted((r.id, r.kind, r.version, r.data) for r in db.scalars(select(Record)))


@pytest.fixture
def lab(pilot):
    lab = setup_directory(pilot)
    identifier, version = pending(lab['c'])
    return lab['c'], identifier, request_body(lab['people'], version)


def post(c, identifier, body):
    return c.post(f'{L}/recordings/{identifier}/resolve', json=body)


@pytest.mark.parametrize('count', [1, 2])
def test_exact_items_links_notifications_get_and_startup(lab, pilot, count):
    from app.models import Session, Record
    from app.service import unpack
    c, identifier, body = lab
    if count == 2:
        body['items'].append({**body['items'][0], 'title': '第二条精确事项', 'due_at': None, 'no_due': True})
    result = ok(post(c, identifier, body))
    assert result['workflow']['state'] == 'succeeded'
    assert result['workflow']['code'] is None
    assert result['dispatch']['state'] in ('dispatched', 'dispatched_by_items')
    assert result == ok(c.get(f'{L}/recordings/{identifier}'))
    resources = result['instruction']['resources']
    assert len(resources) == count
    with Session() as db:
        for expected, resource in zip(body['items'], resources):
            task = unpack(db.get(Record, resource['resource_id']))
            assert task['title'] == resource['title'] == expected['title']
            assert task['assignee']['id'] == resource['assignee']['id'] == expected['assignee_id']
            assert task['due_at'] == resource['due_at'] == expected['due_at']
            assert task['input_id'] == result['instruction']['input_id']
            assert resource['version'] == 1 and resource['category'] == 'execution'
            events = [unpack(r) for r in db.scalars(select(Record).where(Record.kind == 'mvp_notice'))
                      if unpack(r).get('task_event_record') and unpack(r).get('task_id') == resource['resource_id']]
            assert len(events) == 1 and events[0]['type'] == 'assignment'
        from sqlalchemy import text
        assert db.execute(text('SELECT COUNT(*) FROM task_index WHERE record_id IN (' +
                               ','.join(':i' + str(i) for i in range(count)) + ')'),
                          {'i' + str(i): r['resource_id'] for i, r in enumerate(resources)}).scalar() == count
    _validate_state(pilot)


def test_replay_and_conflict(lab):
    c, identifier, body = lab
    result = ok(post(c, identifier, body))
    before = snapshot()
    assert ok(post(c, identifier, body)) == result
    assert snapshot() == before
    body['items'][0]['title'] = '不同内容'
    response = post(c, identifier, body)
    assert response.status_code == 409 and response.json()['error']['code'] == 'IDEMPOTENCY_CONFLICT'
    assert snapshot() == before


@pytest.mark.parametrize('flow_state', ['succeeded', 'processing', 'failed', 'unknown', 'cancelled'])
def test_state_gate_no_write(lab, flow_state):
    c, identifier, body = lab
    body['recording_version'] = change_record(identifier, workflow={'state': flow_state})
    before = snapshot()
    response = post(c, identifier, body)
    assert response.status_code == 409 and response.json()['error']['code'] == 'RECORDING_NOT_RESOLVABLE'
    assert snapshot() == before


def test_version_gate(lab):
    c, identifier, body = lab
    body['recording_version'] -= 1
    before = snapshot()
    response = post(c, identifier, body)
    assert response.status_code == 409 and response.json()['error']['code'] == 'VERSION_CONFLICT'
    assert snapshot() == before


@pytest.mark.parametrize('alter', ['roster', 'authorization', 'unknown', 'inactive', 'not_assignable', 'past', 'both', 'neither', 'naive'])
def test_assignment_validation_parity_atomic(lab, pilot, alter):
    c, identifier, body = lab
    item = body['items'][0]
    if alter == 'roster': body['roster_revision'] = '0' * 64
    if alter == 'authorization': body['authorization_revision'] += 1
    if alter == 'unknown': item['assignee_id'] = 'dt-user-' + '0' * 64
    if alter == 'not_assignable':
        from test_admin_center import grant
        grant(pilot)
        ok(c.patch('/api/v1/admin/members/' + item['assignee_id'],
                   json={'version': 0, 'role': 'viewer'}))
    if alter == 'inactive':
        from app import enterprise_directory as d
        from app.models import Session, Record
        from app.service import unpack
        with Session() as db:
            _, _, control, _ = d.current(db)
            row = db.get(Record, control['current_snapshot_id'])
            value = unpack(row)
            value['payload']['employees'][item['assignee_id']]['availability'] = 'pending_verification'
            value['content_sha256'] = d.digest(value['payload'])
            from app import demo_mvp as m
            m._cas(db, row, row.version, value)
            db.commit()
    if alter == 'past': item['due_at'] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    if alter == 'both': item['no_due'] = True
    if alter == 'neither': item.update(due_at=None, no_due=False)
    if alter == 'naive': item['due_at'] = '2030-01-01T12:00:00'
    exact = c.post(L + '/assignments', json={**item, 'idempotency_key': uuid4().hex,
                  **{k: body[k] for k in ('roster_revision', 'authorization_revision')}})
    before = snapshot()
    response = post(c, identifier, body)
    assert response.status_code == exact.status_code and response.status_code >= 400
    assert response.json()['error']['code'] == exact.json()['error']['code']
    assert snapshot() == before


@pytest.mark.parametrize('kind', ['other', 'deleted', 'missing'])
def test_ownership_and_deleted(lab, kind):
    c, identifier, body = lab
    if kind == 'other': change_record(identifier, created_by={'id': 'another-leader', 'name': '另一领导'})
    if kind == 'deleted': change_record(identifier, deleted=True)
    if kind == 'missing': identifier = str(uuid4())
    before = snapshot()
    response = post(c, identifier, body)
    assert response.status_code == 404 and response.json()['error']['code'] == 'NOT_FOUND'
    assert snapshot() == before


def test_selection_closed_and_old_choice_rejected(pilot):
    from test_person_selection_author import imported, setup_flow, selection_body
    imported(pilot)
    c, r, calls = setup_flow(pilot, '请王志明完成合成检查，不设截止时间。', '王志明')
    group = ok(c.get(L + '/person-selections/' + r['id']))
    # Exact assignment supports the same synthetic local roster as normal selection.
    body = {'idempotency_key': uuid4().hex, 'recording_version': r['version'],
            'roster_revision': group['roster_revision'], 'authorization_revision': 1,
            'items': [{'title': '领导确认内容', 'assignee_id': 'employee-a', 'no_due': True}]}
    result = ok(post(c, r['id'], body))
    assert result['workflow']['person_selection']['state'] == 'superseded'
    before = snapshot()
    old = c.post(L + '/person-selections/' + r['id'] + '/select', json=selection_body(group))
    assert old.status_code == 409
    assert snapshot() == before and calls == ['asr', 'model']


@pytest.mark.parametrize('role', ['owner', 'member', 'delegate', 'anonymous'])
def test_instruction_resolve_permission_boundary(members, visibility_fake, role):
    from app.personal_auth import allowed, member_allowed, delegate_allowed
    if role == 'owner':
        c = login(members, members['pilot'].cfg['owner_user_id'])
    elif role == 'member':
        c = login(members, 'MEMBER-A')
    elif role == 'delegate':
        from test_admin_center import grant
        from test_admin_delegate_grant import enable
        grant(members['pilot'])
        admin = login(members, members['pilot'].cfg['owner_user_id'])
        identifier = members['ids']['MEMBER-A']
        enable(admin, identifier)
        ok(admin.post('/api/v1/admin/members/' + identifier + '/delegate/grant',
                      json={'version': 0, 'idempotency_key': uuid4().hex}))
        c = login(members, 'MEMBER-A')
    else:
        c = members['pilot'].client()
    identifier = str(uuid4())
    instruction = c.post(L + '/recordings/' + identifier + '/instruction', json={})
    resolved = post(c, identifier, {})
    if role == 'anonymous':
        assert instruction.status_code == resolved.status_code == 401
        assert instruction.json()['error']['code'] == resolved.json()['error']['code']
    else:
        assert instruction.status_code == resolved.status_code == 422
        identifier, version = pending(c)
        people = ok(c.get(L + '/employees'))
        assignee_id = members['ids']['MEMBER-A'] if role == 'member' else members['owner']
        result = ok(post(c, identifier, {
            'idempotency_key': uuid4().hex, 'recording_version': version,
            **{k: people[k] for k in ('roster_revision', 'authorization_revision')},
            'items': [{'title': '角色权限合成核对', 'assignee_id': assignee_id, 'no_due': True}]}))
        assert result['instruction']['resources'][0]['assignee']['id'] == assignee_id
    for boundary in (allowed, member_allowed, delegate_allowed):
        assert boundary('POST', L + '/recordings/' + identifier + '/instruction')
        assert boundary('POST', L + '/recordings/' + identifier + '/resolve')


def test_password_admin_without_instruction_permission_gets_same_403(configured):
    from test_admin_password_login import login as admin_login
    pilot, _ = configured
    c = pilot.client()
    response = ok(admin_login(c))
    c.headers['X-CSRF-Token'] = response['csrf_token']
    identifier = str(uuid4())
    instruction = c.post(L + '/recordings/' + identifier + '/instruction', json={})
    resolved = post(c, identifier, {})
    assert instruction.status_code == resolved.status_code == 403
    assert instruction.json()['error']['code'] == resolved.json()['error']['code'] == 'FEATURE_DISABLED'


def test_invalid_second_item_rolls_back_entire_resolution(lab):
    c, identifier, body = lab
    body['items'].append({**body['items'][0], 'due_at': None, 'no_due': False})
    before = snapshot()
    response = post(c, identifier, body)
    assert response.status_code == 422
    assert snapshot() == before


@pytest.mark.parametrize('observed', [False, True])
@pytest.mark.parametrize('quality_marker', ['both', 'origin', 'evidence'])
def test_human_resolve_confirmation_and_quality(lab, observed, quality_marker):
    from app import demo_mvp as m
    from app.models import Session, Record
    from app.service import unpack
    from app.admin_center import _quality_rows, _observation, observe_outcome
    c, identifier, body = lab
    first = None
    if observed:
        with Session() as db:
            row = db.get(Record, identifier)
            observe_outcome(db, row, unpack(row), state='needs_attention',
                            code='DEADLINE_UNRESOLVED', manual=False, source='workflow')
            db.commit()
            first = _observation(db, identifier)
            assert first is not None
    result = ok(post(c, identifier, body))
    with Session() as db:
        input_row = db.get(Record, result['instruction']['input_id'])
        value = unpack(input_row)
        assert value['confirmation_method'] == 'human'
        assert value['confirmation_actor'] == {'type': 'human', 'id': value['created_by']['id']}
        assert value['person_confirmations'] == [{
            'assignee_id': body['items'][0]['assignee_id'],
            'method': 'leader_explicit_selection',
            'basis': ['未匹配授权目录中的完整姓名；请领导明确选择授权人员'],
            'provider': 'local_rules_directory'}]
        for resource in result['instruction']['resources']:
            task = unpack(db.get(Record, resource['resource_id']))
            assert task['confirmation_method'] == 'human'
        # Each quality signal must independently identify explicit human resolution.
        if quality_marker == 'evidence':
            value.pop('instruction_origin')
            m._cas(db, input_row, input_row.version, value)
        if quality_marker == 'origin':
            row = db.get(Record, identifier)
            recording_value = unpack(row)
            recording_value['workflow'].pop('evidence_kind')
            m._cas(db, row, row.version, recording_value)
        quality = next(r for r in _quality_rows(db) if r['id'] == identifier)
        assert quality['manual'] is True
        assert quality['outcome'] == 'supplemented'
        if observed:
            assert quality['code'] == 'DEADLINE_UNRESOLVED'
            assert _observation(db, identifier) == first


def test_legacy_unlinked_assignment_requires_frontend_recovery(lab):
    """Review R1 probe: old random request keys carry no recording association."""
    c, identifier, body = lab
    body['recording_version'] = change_record(identifier, workflow={
        'state': 'needs_attention', 'phase': 'complete', 'code': 'MULTI_ACTION_REVIEW_REQUIRED',
        'attention': {'reasons': [], 'actions': [
            {'task_text': body['items'][0]['title'], 'assignee_mention': None, 'due_text': None, 'reasons': []},
            {'task_text': '尚未下派的第二项', 'assignee_mention': None, 'due_text': None, 'reasons': []}]}})
    key = uuid4().hex
    old = ok(c.post(L + '/assignments', json={
        **body['items'][0], 'idempotency_key': key,
        **{k: body[k] for k in ('roster_revision', 'authorization_revision')}}))
    from app.models import Session, Record
    from app.service import unpack
    with Session() as db:
        assignment = unpack(db.get(Record, old['id']))
        task = unpack(db.get(Record, old['resource_id']))
        assert assignment['request_key'] == key and identifier not in key
        assert not any(assignment.get(k) for k in ('recording_id', 'source_id', 'source_ref', 'input_id'))
        assert task['input_id'] is None
    pytest.skip('Legacy assignments use random UUID request_key and no recording/source link; '
                'server cannot identify this recording without guessing. Frontend legacy recovery guard is required.')
