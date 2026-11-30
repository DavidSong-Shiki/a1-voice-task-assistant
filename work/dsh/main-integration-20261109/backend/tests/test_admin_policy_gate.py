"""Admin policy gate: approval/defaults at the business layer, not admin pages.

All identities, directories and databases are synthetic and isolated. These
tests never touch the real directory, production state or external providers.
"""
import asyncio
import copy
import os

import pytest
from sqlalchemy import func, select

from test_admin_center import A, P, admin, grant, member, ok  # noqa: F401
from test_personal_pilot import pilot  # noqa: F401 - fixture re-export


class DirectoryReader:
    """Provide a paginated synthetic directory for business-layer approval checks."""
    evidence_kind = 'synthetic_fixture'

    def __init__(self, corp, people):
        """Bind the fake directory to its organization and a copied list of people."""
        self.organization_id = corp
        self.people = list(people)

    async def children(self, parent):
        """Return a copy of the synthetic department tree for the requested parent."""
        tree = {'1': [{'dept_id': 2, 'parent_id': 1, 'name': '合成安装部'}]}
        return copy.deepcopy(tree.get(parent, []))

    async def members(self, department, cursor):
        """Return one member per page from the synthetic department with cursor metadata."""
        values = []
        if department == '2':
            values = [{'userid': userid, 'name': name, 'dept_id_list': [2], 'active': True}
                      for userid, name in self.people]
        return {'list': values[cursor:cursor + 1], 'has_more': cursor + 1 < len(values),
                'next_cursor': cursor + 1 if cursor + 1 < len(values) else None}


def prepare_directory(pilot, people):
    """Authorize a synthetic directory and publish one complete snapshot."""
    from app.enterprise_directory import authorize_all, stable_id, sync
    authorize_all(authorization_ref='synthetic:admin-policy-gate', synthetic=True)
    asyncio.run(sync(DirectoryReader(pilot.cfg['organization_id'], people)))
    return {userid: stable_id('user', pilot.cfg['organization_id'], userid)
            for userid, _name in people}


class PresentDirectoryReader(DirectoryReader):
    """Reuse synthetic directory responses with the evidence required by member login checks."""
    evidence_kind = 'dingtalk_readonly'


def prepare_present_directory(pilot, people):
    """Publish a present, non-synthetic roster for member/delegate login tests."""
    from app.enterprise_directory import authorize_all, stable_id, sync
    authorize_all(authorization_ref='synthetic:admin-policy-present', synthetic=False)
    asyncio.run(sync(PresentDirectoryReader(pilot.cfg['organization_id'], people)))
    return {userid: stable_id('user', pilot.cfg['organization_id'], userid)
            for userid, _name in people}


def counts():
    """Return per-kind record counts for the current business organization."""
    from app import demo_mvp as m
    from app.models import Record, Session
    with Session() as db:
        return dict(db.execute(
            select(Record.kind, func.count())
            .where(Record.organization_id == m.ORG).group_by(Record.kind)).all())


def test_directory_new_member_blocks_dispatch_and_employee_access_without_admin_visit(admin):
    """Verify newly discovered unapproved members are blocked before any admin listing is requested."""
    pilot, client = admin
    initial = [('synthetic-u1', '合成员工甲')]
    prepare_directory(pilot, initial)
    ok(client.put(A + '/settings', json={
        'version': 0, 'require_approval': True,
        'new_member_role': 'employee', 'new_member_dispatch_scope': 'assigned'}))
    # The member appears only after the approval baseline was taken. No admin
    # overview/members request happens before the gates below.
    ids = prepare_directory(pilot, initial + [('synthetic-u3', '合成员工丙')])
    new_id = ids['synthetic-u3']

    from app import auth as trial_auth
    from app.admin_center import assignable, member_access
    from app.models import Session
    from fastapi import HTTPException
    with Session() as db:
        assert assignable(db, new_id) is False
        assert member_access(db, new_id)['enabled'] is False
        assert new_id not in {person['id'] for person in trial_auth.members(db)}
        with pytest.raises(HTTPException) as error:
            trial_auth.member(db, new_id)
        assert error.value.detail == 'ADMIN_MEMBER_NOT_ASSIGNABLE'

    draft = ok(pilot.draft(client, text='请合成安装部合成员工甲完成合成检查，不设截止时间。')[0])
    rejected = client.post(P + '/inputs/' + draft['id'] + '/confirm', json={
        'idempotency_key': os.urandom(12).hex(), 'version': draft['version'],
        'manual_text_usable': True,
        'actions': [{'action_id': draft['actions'][0]['action_id'], 'category': 'execution',
                     'title': '不应派给未开通成员', 'assignee_id': new_id,
                     'no_due': True, 'notify': False}],
    })
    assert rejected.status_code == 409
    assert rejected.json()['error']['code'] == 'ADMIN_MEMBER_NOT_ASSIGNABLE'

    listing = ok(client.get(A + '/members'))
    item = member(listing['items'], new_id)
    assert item['status'] == 'pending' and item['assignable'] is False
    assert item['policy_source'] == 'settings' and item['policy_version'] == 0 and item['role'] == 'employee'
    enabled = ok(client.patch(A + '/members/' + new_id, json={
        'version': item['policy_version'], 'enabled': True,
        'role': 'employee', 'dispatch_scope': 'assigned'}))
    assert enabled['item']['status'] == 'active' and enabled['item']['assignable'] is True
    with Session() as db:
        assert assignable(db, new_id) is True


def test_settings_defaults_apply_to_new_directory_member_without_admin_visit(admin):
    """Verify new members inherit viewer defaults at the business gate before admin pages are read."""
    pilot, client = admin
    ok(client.put(A + '/settings', json={
        'version': 0, 'require_approval': False,
        'new_member_role': 'viewer', 'new_member_dispatch_scope': 'none'}))
    ids = prepare_directory(pilot, [('synthetic-u1', '合成员工甲')])
    new_id = ids['synthetic-u1']

    from app import auth as trial_auth
    from app.admin_center import assignable, member_access
    from app.models import Session
    with Session() as db:
        access = member_access(db, new_id)
        assert access['enabled'] is True and access['role'] == 'viewer'
        assert access['dispatch_scope'] == 'none' and access['source'] == 'settings'
        assert assignable(db, new_id) is False
        assert new_id not in {person['id'] for person in trial_auth.members(db)}

    listing = ok(client.get(A + '/members'))
    item = member(listing['items'], new_id)
    assert item['status'] == 'active' and item['role'] == 'viewer'
    assert item['dispatch_scope'] == 'none' and item['assignable'] is False


def test_enabling_approval_preserves_explicit_viewer_without_widening(admin):
    """Verify changing approval defaults preserves explicit viewer and dispatch restrictions."""
    pilot, client = admin
    ok(client.put(A + '/settings', json={
        'version': 0, 'require_approval': False,
        'new_member_role': 'viewer', 'new_member_dispatch_scope': 'none'}))
    ok(client.patch(A + '/members/employee-a', json={'version': 0, 'enabled': True, 'role': 'viewer', 'dispatch_scope': 'none'}))
    ok(client.put(A + '/settings', json={
        'version': 1, 'require_approval': True,
        'new_member_role': 'employee', 'new_member_dispatch_scope': 'assigned'}))
    listing = ok(client.get(A + '/members'))
    item = member(listing['items'], 'employee-a')
    assert item['role'] == 'viewer' and item['dispatch_scope'] == 'none'
    assert item['assignable'] is False


def test_toggle_does_not_reopen_explicitly_disabled_member(admin):
    """Verify toggling approval cannot re-enable an explicitly disabled member."""
    pilot, client = admin
    listing = ok(client.get(A + '/members'))
    item = member(listing['items'], 'employee-a')
    ok(client.patch(A + '/members/employee-a', json={
        'version': item['policy_version'], 'enabled': False}))
    ok(client.put(A + '/settings', json={
        'version': 0, 'require_approval': True,
        'new_member_role': 'employee', 'new_member_dispatch_scope': 'assigned'}))
    ok(client.put(A + '/settings', json={
        'version': 1, 'require_approval': False,
        'new_member_role': 'employee', 'new_member_dispatch_scope': 'assigned'}))
    from app.admin_center import assignable
    from app.models import Session
    with Session() as db:
        assert assignable(db, 'employee-a') is False
    after = ok(client.get(A + '/members'))
    assert member(after['items'], 'employee-a')['status'] == 'disabled'


def test_session_capability_matches_admin_grant_without_writes(pilot):
    """Verify session capabilities track grant validity and scope without writing on reads."""
    from app import demo_mvp as m
    from app.models import Record, Session
    from app.service import unpack
    client, _ = pilot.login()
    before = counts()
    session = ok(client.get('/api/v1/auth/session'))
    assert session['capabilities'] == {'can_open_admin': False}
    assert counts() == before, 'session GET must not write records'
    assert client.get(A + '/session').status_code == 403

    grant(pilot)
    session = ok(client.get('/api/v1/auth/session'))
    assert session['capabilities']['can_open_admin'] is True
    assert client.get(A + '/session').status_code == 200

    # An already issued session reflects revocation on its next request.
    grant(pilot, enabled=False)
    session = ok(client.get('/api/v1/auth/session'))
    assert session['capabilities']['can_open_admin'] is False
    assert client.get(A + '/session').json()['error']['code'] == 'ADMIN_FORBIDDEN'

    # Scope mismatch: organization and instance are part of the real check.
    with Session() as db:
        row = db.scalar(select(Record).where(Record.kind == 'admin_access', Record.dedup == 'grant'))
        value = unpack(row)
        mismatch = {**value, 'enabled': True, 'instance_id': 'synthetic-other-instance'}
        m._cas(db, row, row.version, mismatch)
        db.commit()
    session = ok(client.get('/api/v1/auth/session'))
    assert session['capabilities']['can_open_admin'] is False
    assert client.get(A + '/session').json()['error']['code'] == 'ADMIN_FORBIDDEN'

    with Session() as db:
        row = db.scalar(select(Record).where(Record.kind == 'admin_access', Record.dedup == 'grant'))
        value = unpack(row)
        m._cas(db, row, row.version, {**value, 'instance_id': m.settings.instance_id})
        db.commit()
    session = ok(client.get('/api/v1/auth/session'))
    assert session['capabilities']['can_open_admin'] is True


def test_delegate_session_cannot_open_admin(pilot):
    """Verify an authenticated delegate receives no admin capability or endpoint access."""
    from app import demo_mvp as m
    from app.delegate_grant import actor_id
    from app.personal_policy import scope_hash
    native = 'OTHER-SYNTHETIC-USER'
    prepare_present_directory(pilot, [(pilot.cfg['owner_user_id'], '合成本人'), (native, '其他合成员工')])
    pilot.identity['user_id'] = native
    identifier = actor_id(pilot.cfg['organization_id'], native)
    with m.Session() as db:
        m._new(db, 'personal_leader_grant', {
            'enabled': True, 'actor_id': identifier, 'name': '合成委托领导'},
            scope_hash(pilot.cfg))
        db.commit()
    delegate, _ = pilot.login()
    session = ok(delegate.get('/api/v1/auth/session'))
    assert session['user']['id'] == identifier
    assert session['capabilities'] == {'can_open_admin': False}
    assert delegate.get(A + '/session').status_code == 403


def test_policy_cache_invalidates_after_policy_save(admin):
    """Verify policy changes update assignability within the same database session."""
    pilot, client = admin
    from app.admin_center import _cfg_scope, _policy_row, _save_policy, assignable
    from app.models import Session
    # Full open defaults require_approval to False; this test exercises cache
    # invalidation while the approval baseline is still enabled.
    ok(client.put(A + '/settings', json={'version': 0, 'require_approval': True}))
    with Session() as db:
        assert assignable(db, 'employee-a') is False
        cfg, _ctl, scope = _cfg_scope()
        # Recheck in the same session to detect stale cached authorization after a save.
        _save_policy(db, cfg, scope, {'id': 'pilot-owner', 'name': '合成管理员'}, 'employee-a', {'enabled': True, 'role': 'employee', 'view_scope': 'self', 'dispatch_scope': 'assigned', 'note': None}, None)
        assert assignable(db, 'employee-a') is True
        row = _policy_row(db, 'employee-a')
        _save_policy(db, cfg, scope, {'id': 'pilot-owner', 'name': '合成管理员'},
                     'employee-a', {'enabled': False, 'role': 'employee',
                                    'view_scope': 'self', 'dispatch_scope': 'assigned',
                                    'note': None}, row)
        assert assignable(db, 'employee-a') is False
        db.rollback()


def test_member_policy_version_conflict_is_rejected(admin):
    """Verify a stale member policy version cannot overwrite a newer role change."""
    pilot, client = admin
    listing = ok(client.get(A + '/members'))
    item = member(listing['items'], 'employee-a')
    ok(client.patch(A + '/members/employee-a', json={
        'version': item['policy_version'], 'role': 'viewer'}))
    # Reusing the pre-update version must not overwrite a concurrently changed role.
    stale = client.patch(A + '/members/employee-a', json={
        'version': item['policy_version'], 'role': 'employee'})
    assert stale.status_code == 409
    assert stale.json()['error']['code'] == 'ADMIN_VERSION_CONFLICT'
