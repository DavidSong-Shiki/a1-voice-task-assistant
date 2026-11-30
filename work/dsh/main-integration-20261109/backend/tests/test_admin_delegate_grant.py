"""Admin-center grant of a personal delegate seat.

All identities, directories and audit rows are synthetic and isolated in the
test state.  No external provider or real directory is called.
"""
import asyncio
import copy
from uuid import uuid4

import pytest
from sqlalchemy import select

from test_admin_center import A, admin, ok  # noqa: F401
from app_visibility_fake import visibility_fake  # noqa: F401

pytestmark = pytest.mark.usefixtures('visibility_fake')
from test_admin_policy_gate import prepare_directory
from test_personal_pilot import pilot  # noqa: F401

PEOPLE = [
    ('peer1', '合成负责人甲'), ('peer2', '合成负责人乙'),
    ('peer3', '合成负责人丙'),
]


class RealDirectoryReader:
    """A fake reader whose evidence claims the production DingTalk directory."""
    evidence_kind = 'dingtalk_readonly'

    def __init__(self, corp, people):
        """Bind the fake reader to its organization and a copied list of synthetic people."""
        self.organization_id = corp
        self.people = list(people)

    async def children(self, parent):
        """Return a copied synthetic department tree for the requested parent."""
        tree = {'1': [{'dept_id': 2, 'parent_id': 1, 'name': '合成安装部'}]}
        return copy.deepcopy(tree.get(parent, []))

    async def members(self, department, cursor):
        """Return one synthetic member per page with cursor metadata."""
        values = []
        if department == '2':
            values = [{'userid': userid, 'name': name, 'dept_id_list': [2], 'active': True}
                      for userid, name in self.people]
        return {'list': values[cursor:cursor + 1], 'has_more': cursor + 1 < len(values),
                'next_cursor': cursor + 1 if cursor + 1 < len(values) else None}


def prepare_real_directory(pilot, people=None):
    """Publish one complete snapshot that counts as a real DingTalk directory."""
    from app.enterprise_directory import authorize_all, stable_id, sync
    people = people or [(pilot.cfg['owner_user_id'], '合成所有者')] + PEOPLE
    authorize_all(authorization_ref='synthetic:item16-grant', synthetic=False)
    asyncio.run(sync(RealDirectoryReader(pilot.cfg['organization_id'], people)))
    return {userid: stable_id('user', pilot.cfg['organization_id'], userid)
            for userid, _name in people}


def enable(client, identifier):
    """Create an enabled member policy only when no explicit policy row exists."""
    from app.admin_center import _policy_row
    from app.models import Session
    with Session() as db:
        exists = _policy_row(db, identifier) is not None
    if not exists:
        ok(client.patch(A + '/members/' + identifier, json={'version': 0, 'enabled': True}))


def member(client, identifier):
    """Fetch and return the requested member from the admin listing."""
    result = ok(client.get(A + '/members?page_size=100'))
    return next(item for item in result['items'] if item['id'] == identifier)


def delegate_client(pilot, native):
    """Log in as the synthetic delegate and restore the pilot owner identity afterward."""
    pilot.identity['user_id'] = native
    try:
        client, _ = pilot.login()
        return client
    finally:
        pilot.identity['user_id'] = pilot.cfg['owner_user_id']


def grant_rows(pilot):
    """Return delegate grant rows and unpacked data for the current pilot scope."""
    from app.delegate_grant import grants
    from app.models import Session
    from app.service import unpack
    with Session() as db:
        return [(row, unpack(row)) for row in grants(db, pilot.cfg)]


def audit_rows(name, kind='audit'):
    """Return unpacked business or admin audit rows matching the requested event name."""
    from app.models import Record, Session
    from app.service import unpack
    key = 'action' if kind == 'admin_audit' else 'event'
    with Session() as db:
        return [unpack(row) for row in db.scalars(select(Record).where(Record.kind == kind))
                if unpack(row).get(key) == name]


def test_admin_grant_revoked_slot_restores_login_and_keeps_old_session_dead(admin):
    """Verify regrant reuses the slot and restores fresh login without reviving old sessions."""
    pilot, client = admin
    ids = prepare_real_directory(pilot)
    enable(client, ids['peer1'])
    person = member(client, ids['peer1'])
    assert person['delegate_grantable'] is True
    assert person['delegate_slots_used'] == 0 and person['delegate_slot'] is None

    key = uuid4().hex
    granted = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/grant', json={
        'version': 0, 'idempotency_key': key}))
    assert granted['already_granted'] is False and granted['slot'] == 1
    assert granted['review_ref'].startswith('admin-center:')
    item = granted['item']
    assert item['is_delegate'] is True and item['role'] == 'delegate'
    assert item['login_enabled'] is True and item['delegate_version'] >= 1
    assert item['delegate_slot'] == 1 and item['delegate_slots_used'] == 1
    assert item['delegate_grantable'] is False

    delegate = delegate_client(pilot, 'peer1')
    assert ok(delegate.get('/api/v1/employee/session'))['user']['id'] == ids['peer1']

    revoked = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/revoke', json={
        'version': item['delegate_version'], 'idempotency_key': uuid4().hex,
        'handover_mode': 'keep'}))
    assert revoked['item']['login_enabled'] is True
    assert revoked['item']['delegate_slot'] == 1
    revoked_version = revoked['item']['delegate_slot_version']
    assert delegate.get('/api/v1/employee/session').status_code == 401

    again = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/grant', json={
        'version': revoked_version, 'idempotency_key': uuid4().hex}))
    assert again['already_granted'] is False and again['slot'] == 1
    assert again['item']['delegate_version'] > revoked_version
    assert again['item']['login_enabled'] is True
    # The pre-revoke browser session is bound to the old grant version and must
    # stay invalid even though the same member is authorized again.
    assert delegate.get('/api/v1/employee/session').status_code == 401

    fresh = delegate_client(pilot, 'peer1')
    assert ok(fresh.get('/api/v1/employee/session'))['user']['id'] == ids['peer1']

    rows = grant_rows(pilot)
    assert len(rows) == 1 and rows[0][1]['enabled'] is True
    assert rows[0][0].version == again['item']['delegate_version']
    events = audit_rows('personal_leader_grant')
    assert len(events) == 2
    latest = events[-1]
    assert latest['actor']['id'] == 'pilot-owner'
    assert latest['resource_id'] == rows[0][0].id
    assert latest['details']['member_id'] == ids['peer1']
    assert latest['details']['slot'] == 1
    assert latest['details']['via'] == 'admin_center'
    assert latest['details']['review_ref'] == again['review_ref']
    admin_events = audit_rows('delegate_granted', kind='admin_audit')
    assert any(row['target_id'] == ids['peer1'] for row in admin_events)


def test_admin_grant_uses_empty_slot_and_refuses_full_slots(admin):
    """Verify grants fill fixed slots and revoked slots remain reserved for their original members."""
    pilot, client = admin
    ids = prepare_real_directory(pilot)
    for native in ('peer1', 'peer2', 'peer3'):
        enable(client, ids[native])
    first = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/grant', json={
        'version': 0, 'idempotency_key': uuid4().hex}))
    assert first['slot'] == 1
    second = ok(client.post(A + '/members/' + ids['peer2'] + '/delegate/grant', json={
        'version': 0, 'idempotency_key': uuid4().hex}))
    assert second['slot'] == 2
    assert member(client, ids['peer2'])['delegate_slots_used'] == 2

    blocked = client.post(A + '/members/' + ids['peer3'] + '/delegate/grant', json={
        'version': 0, 'idempotency_key': uuid4().hex})
    assert blocked.status_code == 409
    assert blocked.json()['error']['code'] == 'ADMIN_DELEGATE_SLOTS_FULL'
    details = blocked.json()['error']['details']
    assert details['slots'] == 2 and details['used'] == 2
    assert {row['slot'] for row in details['members']} == {1, 2}
    # Revoking an enabled seat does not free it; the copy must not recommend it.
    assert '不支持改授其他成员' in blocked.json()['error']['message']
    assert '恢复原负责人' in details['hint']
    assert '撤销一位' not in blocked.json()['error']['message'] + details['hint']
    assert member(client, ids['peer3'])['is_delegate'] is False

    # A revoked row still owns its fixed slot; it cannot be reassigned.
    revoked = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/revoke', json={
        'version': first['item']['delegate_version'], 'idempotency_key': uuid4().hex,
        'handover_mode': 'keep'}))
    still_full = client.post(A + '/members/' + ids['peer3'] + '/delegate/grant', json={
        'version': 0, 'idempotency_key': uuid4().hex})
    assert still_full.status_code == 409
    assert still_full.json()['error']['code'] == 'ADMIN_DELEGATE_SLOTS_FULL'

    back = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/grant', json={
        'version': revoked['item']['delegate_slot_version'], 'idempotency_key': uuid4().hex}))
    assert back['slot'] == 1 and back['item']['is_delegate'] is True
    blocked_after = member(client, ids['peer3'])
    assert blocked_after['delegate_grantable'] is False
    assert blocked_after['delegate_grant_blocker'] == 'slots_full'


def test_admin_grant_is_idempotent_and_rejects_stale_versions(admin):
    """Verify replay produces one audit and stale slot versions cannot create or restore grants."""
    pilot, client = admin
    ids = prepare_real_directory(pilot)
    enable(client, ids['peer1'])
    enable(client, ids['peer2'])
    body = {'version': 0, 'idempotency_key': uuid4().hex}
    first = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/grant', json=body))
    replay = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/grant', json=body))
    assert replay['already_granted'] is True
    assert replay['review_ref'] == first['review_ref']
    assert replay['slot'] == first['slot']
    assert len(audit_rows('personal_leader_grant')) == 1

    stale_empty = client.post(A + '/members/' + ids['peer2'] + '/delegate/grant', json={
        'version': 1, 'idempotency_key': uuid4().hex})
    assert stale_empty.status_code == 409
    assert stale_empty.json()['error']['code'] == 'ADMIN_VERSION_CONFLICT'
    assert member(client, ids['peer2'])['delegate_grantable'] is True

    revoked = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/revoke', json={
        'version': first['item']['delegate_version'], 'idempotency_key': uuid4().hex,
        'handover_mode': 'keep'}))
    stale_row = client.post(A + '/members/' + ids['peer1'] + '/delegate/grant', json={
        'version': first['item']['delegate_version'], 'idempotency_key': uuid4().hex})
    assert stale_row.status_code == 409
    assert stale_row.json()['error']['code'] == 'ADMIN_VERSION_CONFLICT'
    assert len(audit_rows('personal_leader_grant')) == 1
    assert member(client, ids['peer1'])['is_delegate'] is False
    assert revoked['item']['delegate_slot_version'] > first['item']['delegate_version']


def test_admin_grant_refuses_owner_and_non_admin(admin):
    """Verify the owner cannot become a delegate and delegates cannot grant seats to others."""
    pilot, client = admin
    ids = prepare_real_directory(pilot)
    owner = client.post(A + '/members/' + ids[pilot.cfg['owner_user_id']] + '/delegate/grant', json={
        'version': 0, 'idempotency_key': uuid4().hex})
    assert owner.status_code == 403 and owner.json()['error']['code'] == 'ADMIN_OWNER_READ_ONLY'

    enable(client, ids['peer1'])
    ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/grant', json={
        'version': 0, 'idempotency_key': uuid4().hex}))
    delegate = delegate_client(pilot, 'peer1')
    denied = delegate.post(A + '/members/' + ids['peer2'] + '/delegate/grant', json={
        'version': 0, 'idempotency_key': uuid4().hex})
    assert denied.status_code == 403
    assert denied.json()['error']['code'] in ('ADMIN_FORBIDDEN', 'FEATURE_DISABLED')
    assert member(client, ids['peer2'])['is_delegate'] is False


def test_admin_grant_refuses_non_real_and_unassignable_members(admin):
    """Verify grants require an assignable member and directory evidence marked as real."""
    pilot, client = admin
    ids = prepare_real_directory(pilot)
    ok(client.patch(A + '/members/' + ids['peer1'], json={'version': 0, 'enabled': False}))
    pending = member(client, ids['peer1'])
    assert pending['delegate_grantable'] is False
    assert pending['delegate_grant_blocker'] == 'task_permission'
    refused = client.post(A + '/members/' + ids['peer1'] + '/delegate/grant', json={
        'version': 0, 'idempotency_key': uuid4().hex})
    assert refused.status_code == 422
    assert refused.json()['error']['code'] == 'ADMIN_MEMBER_NOT_ASSIGNABLE'
    assert '任务权限' in refused.json()['error']['details']['hint']

    synthetic = prepare_directory(pilot, [(pilot.cfg['owner_user_id'], '合成所有者')] + PEOPLE)
    enable(client, synthetic['peer2'])
    person = member(client, synthetic['peer2'])
    assert person['delegate_grantable'] is False
    assert person['delegate_grant_blocker'] == 'real_directory'
    denied = client.post(A + '/members/' + synthetic['peer2'] + '/delegate/grant', json={
        'version': 0, 'idempotency_key': uuid4().hex})
    assert denied.status_code == 422
    assert denied.json()['error']['code'] == 'ADMIN_DELEGATE_REAL_DIRECTORY_REQUIRED'
    assert grant_rows(pilot) == []
