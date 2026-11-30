"""Admin-center revoke of a personal delegate grant.

All identities, directories, tasks and audit rows are synthetic and isolated in
the test state.  No external provider is called.
"""
import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import select

from test_admin_center import A, P, admin, ok  # noqa: F401
from app_visibility_fake import visibility_fake  # noqa: F401

pytestmark = pytest.mark.usefixtures('visibility_fake')
from test_owner_dual_push import adapter, employee, grant  # noqa: F401
from test_admin_policy_gate import prepare_directory
from test_personal_pilot import pilot  # noqa: F401

PEOPLE = [
    ('peer1', '合成负责人甲'), ('peer2', '合成负责人乙'),
    ('employee-a', '合成员工甲'), ('employee-b', '合成员工乙'),
]


def seed(pilot):
    """Publish the fake directory and persist two active synthetic delegate slots."""
    from app import demo_mvp as m
    from app.delegate_grant import KIND, actor_id, key
    from app.models import Session
    from test_admin_delegate_grant import prepare_real_directory
    ids = prepare_real_directory(pilot, [(pilot.cfg['owner_user_id'], '合成所有者')] + PEOPLE)
    with Session() as db:
        for slot, native in enumerate(('peer1', 'peer2'), 1):
            m._new(db, KIND, {
                'enabled': True,
                'actor_id': actor_id(pilot.cfg['organization_id'], native),
                'name': native, 'review_ref': 'synthetic:item15-revoke',
            }, key(pilot.cfg, slot))
        db.commit()
    return ids


def enable(client, identifier):
    """Create an enabled member policy only if the member has no explicit policy row."""
    from app.admin_center import _policy_row
    from app.models import Session
    with Session() as db:
        exists = _policy_row(db, identifier) is not None
    if not exists:
        ok(client.patch(A + '/members/' + identifier, json={'version': 0, 'enabled': True}))


def make_task(pilot, ids, assignee, title='合成撤销检查'):
    """Insert one open task directly: the synthetic directory cannot satisfy the
    production delegate-assignment directory requirement, and handover only
    needs the persisted task shape."""
    from app import demo_mvp as m
    from app.models import Session
    names = {'peer1': '合成负责人甲', 'peer2': '合成负责人乙'}
    with Session() as db:
        row = m._new(db, 'task', {
            'title': title, 'status': 'open',
            'created_by': {'id': ids[pilot.cfg['owner_user_id']], 'name': '合成所有者'},
            'assignee': {'id': ids[assignee], 'name': names[assignee],
                         'identity_evidence': 'synthetic_fixture',
                         'identity_organization_id': pilot.cfg['organization_id']},
        }, 'synthetic-item15-task-' + uuid4().hex)
        db.commit()
        return row.id


def delegate_client(pilot, native):
    """Log in as the selected synthetic delegate and restore the pilot owner identity."""
    pilot.identity['user_id'] = native
    client, _ = pilot.login()
    pilot.identity['user_id'] = pilot.cfg['owner_user_id']
    return client


def member(client, identifier):
    """Return the requested member projection from the admin listing."""
    result = ok(client.get(A + '/members?page_size=100'))
    return next(item for item in result['items'] if item['id'] == identifier)


def outbox_count():
    """Count external owner-push notice rows without dispatching them."""
    from app.models import Record, Session
    from app.service import unpack
    with Session() as db:
        return sum(1 for row in db.scalars(select(Record).where(Record.kind == 'mvp_notice'))
                   if unpack(row).get('owner_push_outbox') is True)


def test_admin_revoke_delegate_keeps_member_login_and_audits(admin):
    """Verify revoke invalidates the delegate session, permits fresh member login, and records audits."""
    pilot, client = admin
    ids = seed(pilot)
    enable(client, ids['employee-a'])
    delegate = delegate_client(pilot, 'peer1')
    assert ok(delegate.get('/api/v1/employee/session'))['user']['id'] == ids['peer1']
    person = member(client, ids['peer1'])
    assert person['is_delegate'] is True and person['delegate_version'] >= 1
    before = outbox_count()
    key = uuid4().hex
    response = client.post(A + '/members/' + ids['peer1'] + '/delegate/revoke', json={
        'version': person['delegate_version'], 'idempotency_key': key,
        'handover_mode': 'keep',
    })
    value = ok(response)
    assert value['already_revoked'] is False
    assert value['review_ref'].startswith('admin-center:')
    assert value['handover_count'] == 0
    item = value['item']
    assert item['id'] == ids['peer1']
    assert item['is_delegate'] is False and item['role'] != 'delegate'
    assert item['login_enabled'] is True and item['delegate_version'] is None
    assert delegate.get('/api/v1/employee/session').status_code == 401

    pilot.identity['user_id'] = 'peer1'
    fresh, boot = pilot.bootstrap()
    member_login = fresh.post('/api/v1/auth/dingtalk', json={
        'code': 'synthetic-revoked-login', 'login_nonce': boot['login_nonce']})
    pilot.identity['user_id'] = pilot.cfg['owner_user_id']
    assert member_login.status_code == 200
    actor = member_login.json()['user']
    assert actor['role'] == 'member' and actor['access_scope'] == 'member'
    assert actor['id'] == ids['peer1']

    from app.delegate_grant import KIND, key as grant_key
    from app.models import Record, Session
    from app.service import unpack
    with Session() as db:
        grant_row = db.scalar(select(Record).where(Record.kind == KIND,
                                                   Record.dedup == grant_key(pilot.cfg, 1)))
        grant = unpack(grant_row)
        assert grant['enabled'] is False and grant['actor_id'].startswith('pilot-delegate-')
        assert grant['review_ref'].startswith('admin-center:')
        business = [unpack(row) for row in db.scalars(select(Record).where(Record.kind == 'audit'))]
        revoke = [row for row in business if row.get('event') == 'personal_leader_revoke']
        assert len(revoke) == 1
        details = revoke[0]['details']
        assert details['idempotency_key'] == key and details['via'] == 'admin_center'
        assert revoke[0]['actor']['id'] == 'pilot-owner'
        assert revoke[0]['resource_id'] == grant_row.id
        admin_rows = [unpack(row) for row in db.scalars(select(Record).where(Record.kind == 'admin_audit'))]
        assert any(row.get('action') == 'delegate_revoked' and row.get('target_id') == ids['peer1']
                   for row in admin_rows)
    assert outbox_count() == before


def test_admin_revoke_is_idempotent_and_rejects_stale_version(admin):
    """Verify revoke replay avoids duplicate work and a stale version produces no extra audit."""
    pilot, client = admin
    ids = seed(pilot)
    person = member(client, ids['peer1'])
    body = {'version': person['delegate_version'], 'idempotency_key': uuid4().hex,
            'handover_mode': 'keep'}
    first = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/revoke', json=body))
    second = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/revoke', json=body))
    assert second['already_revoked'] is True
    assert second['review_ref'] == first['review_ref']
    assert second['handover_count'] == 0

    from app.models import Record, Session
    from app.service import unpack
    with Session() as db:
        before = len([row for row in db.scalars(select(Record).where(Record.kind == 'audit'))
                      if unpack(row).get('event') == 'personal_leader_revoke'])
    stale = client.post(A + '/members/' + ids['peer1'] + '/delegate/revoke', json={
        'version': 0, 'idempotency_key': uuid4().hex, 'handover_mode': 'keep'})
    assert stale.status_code == 409 and stale.json()['error']['code'] == 'ADMIN_VERSION_CONFLICT'
    with Session() as db:
        after = len([row for row in db.scalars(select(Record).where(Record.kind == 'audit'))
                     if unpack(row).get('event') == 'personal_leader_revoke'])
    assert after == before


def test_admin_revoke_refuses_owner_and_non_admin(admin):
    """Verify owner grants are immutable and delegates cannot revoke other delegates."""
    pilot, client = admin
    ids = seed(pilot)
    owner_id = ids[pilot.cfg['owner_user_id']]
    owner = client.post(A + '/members/' + owner_id + '/delegate/revoke', json={
        'version': 0, 'idempotency_key': uuid4().hex})
    assert owner.status_code == 403 and owner.json()['error']['code'] == 'ADMIN_OWNER_READ_ONLY'
    delegate = delegate_client(pilot, 'peer1')
    denied = delegate.post(A + '/members/' + ids['peer2'] + '/delegate/revoke', json={
        'version': 0, 'idempotency_key': uuid4().hex})
    # Delegate sessions are stopped by the path allow-list before the admin
    # dependency, but the request is refused either way.
    assert denied.status_code == 403
    assert denied.json()['error']['code'] in ('ADMIN_FORBIDDEN', 'FEATURE_DISABLED')
    assert member(client, ids['peer2'])['is_delegate'] is True


def test_admin_revoke_requires_handover_and_can_reassign(admin):
    """Verify open tasks block revoke until an explicit handover reassigns them without push."""
    pilot, client = admin
    ids = seed(pilot)
    enable(client, ids['employee-a'])
    task_id = make_task(pilot, ids, 'peer2')
    person = member(client, ids['peer2'])
    before = outbox_count()
    assert person['open_tasks'] >= 1
    blocked = client.post(A + '/members/' + ids['peer2'] + '/delegate/revoke', json={
        'version': person['delegate_version'], 'idempotency_key': uuid4().hex})
    assert blocked.status_code == 409
    assert blocked.json()['error']['code'] == 'ADMIN_MEMBER_HAS_OPEN_TASKS'
    assert task_id in blocked.json()['error']['details']['task_ids']
    done = ok(client.post(A + '/members/' + ids['peer2'] + '/delegate/revoke', json={
        'version': person['delegate_version'], 'idempotency_key': uuid4().hex,
        'handover_mode': 'reassign', 'handover_to': ids['employee-a'],
    }))
    assert done['handover_count'] == 1
    from app.models import Record, Session
    from app.service import unpack
    with Session() as db:
        task = unpack(db.get(Record, task_id))
        assert task['assignee']['id'] == ids['employee-a']
        assert task['command_history'][-1]['origin'] == 'admin_handover'
        assert task['handover_history'][-1]['to']['id'] == ids['employee-a']
    assert outbox_count() == before


def test_admin_revoke_keep_leaves_tasks_assigned(admin):
    """Verify keep mode revokes the delegate without changing the task assignee."""
    pilot, client = admin
    ids = seed(pilot)
    task_id = make_task(pilot, ids, 'peer1')
    person = member(client, ids['peer1'])
    done = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/revoke', json={
        'version': person['delegate_version'], 'idempotency_key': uuid4().hex,
        'handover_mode': 'keep',
    }))
    assert done['handover_count'] == 0
    from app.models import Record, Session
    from app.service import unpack
    with Session() as db:
        assert unpack(db.get(Record, task_id))['assignee']['id'] == ids['peer1']


def test_pair_route_stops_after_revoke_without_new_outbox(admin):
    """A pair task keeps its inbox but loses the owner-push route, and a queued
    event after revoke must not enqueue a new owner_push row."""
    pilot, client = admin
    ids = seed(pilot)
    from app import demo_mvp as m
    from app.delegate_grant import actor_for_employee
    from app.models import Record, Session
    from app.service import unpack
    from app.task_events import context, flush, queue, route
    pair_actor = actor_for_employee(ids['peer1'])
    with Session() as db:
        row = m._new(db, 'task', {
            'title': '合成双人撤销检查', 'status': 'open',
            'created_by': {'id': 'pilot-owner', 'name': '合成所有者'},
            'assignee': {'id': ids['peer1'], 'name': '合成负责人甲',
                         'identity_evidence': 'dingtalk_readonly',
                         'identity_organization_id': pilot.cfg['organization_id']},
            'two_person_actor': pair_actor,
        }, 'synthetic-item15-pair-' + uuid4().hex)
        db.commit()
        task_id = row.id
    with Session() as db:
        task = unpack(db.get(Record, task_id))
        cfg, _, scope, owner = context()
        before_inbox, before_target, before_revisions = route(db, cfg, owner, task, 'employee')
        assert before_revisions == {pair_actor: member(client, ids['peer1'])['delegate_version']}
        assert before_target == ids['peer1']
        client.post(A + '/members/' + ids['peer1'] + '/delegate/revoke', json={
            'version': before_revisions[pair_actor], 'idempotency_key': uuid4().hex,
            'handover_mode': 'keep'})
        db.expire_all()
        task = unpack(db.get(Record, task_id))
        after_inbox, after_target, after_revisions = route(db, cfg, owner, task, 'employee')
        assert after_inbox == before_inbox
        assert after_target == before_target
        assert after_revisions is None
        count = outbox_count()
        queue(db, db.get(Record, task_id), 'instruction', {'id': 'pilot-owner', 'name': '合成所有者'})
        flush(db)
        db.commit()
        assert outbox_count() == count


def test_pending_owner_push_blocks_without_sending_after_revoke(employee):
    """A pending owner-push built while the grant was active must re-project as
    blocked after revocation, and the sender must not be called."""
    from app import demo_mvp as m
    from app import owner_push as push
    from app import task_events
    from app.delegate_grant import KIND, actor_id, key as grant_key, lookup
    from app.models import Record, Session
    from app.service import unpack

    pilot = employee['pilot']
    cfg = pilot.cfg
    grant(employee)
    with Session() as db:
        actor = actor_id(cfg['organization_id'], 'OTHER-SYNTHETIC-USER')
        m._new(db, KIND, {
            'enabled': True, 'actor_id': actor, 'name': '其他合成员工',
            'review_ref': 'synthetic:item15-push',
        }, grant_key(cfg, 1))
        db.commit()
    task = employee['seed'](employee['other'])
    with Session() as db:
        row = db.get(Record, task['id'])
        value = unpack(row)
        value['two_person_actor'] = actor
        m._cas(db, row, row.version, value)
        task_events.queue(db, row, 'instruction', {'id': 'pilot-owner', 'name': '合成领导'})
        task_events.flush(db)
        db.commit()
    with Session() as db:
        outbox = [unpack(row) for row in db.scalars(select(Record).where(
            Record.organization_id == m.ORG, Record.kind == 'mvp_notice'))]
        pending = [value for value in outbox
                   if value.get('owner_push_outbox') is True and value.get('task_id') == task['id']]
        assert len(pending) == 1 and pending[0]['state'] == 'pending'
        push_row = db.scalar(select(Record).where(
            Record.organization_id == m.ORG, Record.kind == 'mvp_notice',
            Record.dedup.like('owner-push:%')))
        assert push_row is not None
        granted = lookup(db, cfg)
        grant_value = unpack(granted)
        grant_value['enabled'] = False
        m._cas(db, granted, granted.version, grant_value)
        db.commit()
    with Session() as db:
        state, code = push.projection(db, db.get(Record, push_row.id), 'employee')
    assert state == 'blocked' and code == 'DELEGATE_GRANT_REVOKED'
    sender, calls = adapter(employee)
    with pytest.raises(push.Rejected, match='DELEGATE_GRANT_REVOKED'):
        asyncio.run(push.dispatch_one(push_row.id, push_row.version, sender=sender))
    assert calls == []
