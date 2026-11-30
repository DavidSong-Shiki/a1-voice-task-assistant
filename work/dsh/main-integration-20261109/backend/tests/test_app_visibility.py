"""DingTalk micro-app visibility is owner + active delegate only.

These tests use the synthetic scope fixture; no provider or real directory is
contacted.  The grant/revoke endpoints are exercised through the admin client so
the ordering of the security-critical writes is covered as well.
"""
from uuid import uuid4

import pytest

from test_admin_center import A, admin, ok  # noqa: F401
from test_personal_pilot import pilot  # noqa: F401
from app_visibility_fake import visibility_fake  # noqa: F401

pytestmark = pytest.mark.usefixtures('visibility_fake')


def prepare(pilot):
    """Publish synthetic directory evidence used by delegate grant tests."""
    from test_admin_delegate_grant import prepare_real_directory
    return prepare_real_directory(pilot)


def enable(client, identifier):
    """Enable the selected member through the shared admin-policy helper."""
    from test_admin_delegate_grant import enable as do_enable
    do_enable(client, identifier)


def member(client, identifier):
    """Return the selected member projection through the shared grant-test helper."""
    from test_admin_delegate_grant import member as do_member
    return do_member(client, identifier)


def grant_rows(pilot):
    """Return persisted delegate grant rows for this pilot scope."""
    from test_admin_delegate_grant import grant_rows as do_rows
    return do_rows(pilot)


def grant_body(version=0):
    """Build a versioned grant payload with a fresh idempotency key."""
    return {'version': version, 'idempotency_key': uuid4().hex}


def test_grant_adds_member_and_preserves_department_and_hidden(admin, visibility_fake):
    """Verify granting adds the delegate while preserving owner, departments, and hidden state."""
    pilot, client = admin
    ids = prepare(pilot)
    visibility_fake.scope['departments'] = [101, 202]
    visibility_fake.scope['is_hidden'] = True
    enable(client, ids['peer1'])

    response = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/grant',
                              json=grant_body()))
    assert response['already_granted'] is False
    assert response['visibility']['state'] == 'synced'
    assert response['item']['is_delegate'] is True
    assert response['item']['delegate_visibility_pending'] is False

    owner = pilot.cfg['owner_user_id']
    body = visibility_fake.set_calls[-1]
    assert body == {
        'agentId': 123456789,
        'userVisibleScopes': [owner, 'peer1'],
        'deptVisibleScopes': [101, 202],
        'isHidden': True,
    }
    assert visibility_fake.scope == {
        'users': [owner, 'peer1'],
        'departments': [101, 202],
        'is_hidden': True,
    }
    rows = grant_rows(pilot)
    assert len(rows) == 1 and rows[0][1]['enabled'] is True
    assert rows[0][1]['actor_id'].startswith('pilot-delegate-')


def test_grant_failure_writes_no_grant_and_keeps_scope(admin, visibility_fake):
    """Verify a failed provider scope write leaves no grant or pending marker."""
    pilot, client = admin
    ids = prepare(pilot)
    enable(client, ids['peer1'])
    visibility_fake.fail_write = True

    response = client.post(A + '/members/' + ids['peer1'] + '/delegate/grant',
                           json=grant_body())
    assert response.status_code == 502
    assert response.json()['error']['code'] == 'DINGTALK_VISIBILITY_SYNC_FAILED'
    assert grant_rows(pilot) == []
    assert 'peer1' not in visibility_fake.scope['users']
    assert member(client, ids['peer1'])['delegate_visibility_pending'] is False


def test_grant_verify_failure_after_provider_add_compensates(admin, visibility_fake):
    """Verify failed provider read-back restores owner-only visibility and leaves no grant."""
    pilot, client = admin
    ids = prepare(pilot)
    enable(client, ids['peer1'])
    # The set lands, but the first read-back reports an empty user scope.
    visibility_fake.fail_verify = 1

    response = client.post(A + '/members/' + ids['peer1'] + '/delegate/grant',
                           json=grant_body())
    assert response.status_code == 502
    assert response.json()['error']['code'] == 'DINGTALK_VISIBILITY_SYNC_FAILED'
    assert grant_rows(pilot) == []
    assert visibility_fake.scope['users'] == [pilot.cfg['owner_user_id']]
    from test_admin_delegate_grant import audit_rows
    assert audit_rows('delegate_visibility_compensated', kind='admin_audit')


def test_grant_db_failure_after_provider_add_compensates(admin, visibility_fake, monkeypatch):
    """Verify a local grant transaction failure compensates the preceding provider scope addition."""
    pilot, client = admin
    ids = prepare(pilot)
    enable(client, ids['peer1'])
    from app import admin_center

    original = admin_center._audit

    def fail_after_grant(db, user, action, summary, target_id=None, details=None):
        """Inject a grant-audit failure after provider visibility was changed."""
        if action == 'delegate_granted':
            raise admin_center.Problem('TEST_GRANT_FAILURE', 500)
        return original(db, user, action, summary, target_id, details)

    monkeypatch.setattr(admin_center, '_audit', fail_after_grant)
    response = client.post(A + '/members/' + ids['peer1'] + '/delegate/grant',
                           json=grant_body())
    assert response.status_code == 500
    assert response.json()['error']['code'] == 'TEST_GRANT_FAILURE'
    assert grant_rows(pilot) == []
    assert 'peer1' not in visibility_fake.scope['users']
    from test_admin_delegate_grant import audit_rows
    assert audit_rows('delegate_visibility_compensated', kind='admin_audit')


def test_revoke_commits_before_visibility_and_retry_clears_pending(admin, visibility_fake):
    """Verify revoke persists despite sync failure and retry clears the pending visibility marker."""
    pilot, client = admin
    ids = prepare(pilot)
    enable(client, ids['peer1'])
    first = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/grant',
                           json=grant_body()))
    version = first['item']['delegate_version']

    # Local revocation must survive a provider failure so stale privileges cannot remain active.
    visibility_fake.fail_write = True
    revoked = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/revoke', json={
        'version': version,
        'idempotency_key': uuid4().hex,
        'handover_mode': 'keep',
    }))
    assert revoked['already_revoked'] is False
    assert revoked['visibility']['state'] == 'pending'
    assert revoked['visibility']['code'] == 'DINGTALK_VISIBILITY_SYNC_FAILED'
    assert revoked['item']['delegate_visibility_pending'] is True
    assert revoked['item']['login_enabled'] is True
    assert 'peer1' in visibility_fake.scope['users']

    visibility_fake.fail_write = False
    retry = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/revoke', json={
        'version': revoked['item']['delegate_slot_version'],
        'idempotency_key': uuid4().hex,
        'handover_mode': 'keep',
    }))
    assert retry['already_revoked'] is True
    assert retry['visibility']['state'] == 'synced'
    assert retry['item']['delegate_visibility_pending'] is False
    assert visibility_fake.scope['users'] == [pilot.cfg['owner_user_id']]
    assert grant_rows(pilot)[0][1].get('visibility_pending') is None


def test_visibility_never_removes_owner(admin, visibility_fake):
    """Verify scope alignment ignores requests to remove the owner."""
    pilot, _client = admin
    from app import app_visibility
    from app.delegate_grant import actor_id

    owner = pilot.cfg['owner_user_id']
    visibility_fake.scope['users'] = [owner, 'peer1']
    owner_actor = actor_id(pilot.cfg['organization_id'], owner)
    result = app_visibility.align(pilot.cfg, pilot.state,
                                  remove_actors=(owner_actor,))
    assert result['changed'] is False
    assert visibility_fake.scope['users'] == [owner, 'peer1']


def test_write_refuses_empty_user_scope(admin, visibility_fake):
    """Verify an empty user scope is rejected before any provider request."""
    pilot, _client = admin
    from app import app_visibility
    import httpx

    def no_request(_request):
        """Fail if unsafe scope validation reaches the provider transport."""
        pytest.fail('unsafe scope must not reach the provider')

    with httpx.Client(transport=httpx.MockTransport(no_request)) as client:
        with pytest.raises(app_visibility.VisibilityError) as error:
            app_visibility._write(
                client, 123456789, 'synthetic-token',
                {'users': [], 'departments': [101], 'is_hidden': False},
                pilot.cfg['owner_user_id'], [101], False)
    assert error.value.code == 'DINGTALK_VISIBILITY_UNSAFE'
    assert error.value.status == 409


def test_idempotent_replay_does_not_write_again(admin, visibility_fake):
    """Verify replaying a successful grant performs no further token or scope writes."""
    pilot, client = admin
    ids = prepare(pilot)
    enable(client, ids['peer1'])
    body = grant_body()
    first = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/grant', json=body))
    assert first['already_granted'] is False
    calls = len(visibility_fake.set_calls)
    tokens = visibility_fake.token_calls
    replay = ok(client.post(A + '/members/' + ids['peer1'] + '/delegate/grant', json=body))
    assert replay['already_granted'] is True
    assert len(visibility_fake.set_calls) == calls
    assert visibility_fake.token_calls == tokens


def test_reconcile_reports_and_applies_drift(admin, visibility_fake):
    """Verify reconciliation adds active delegates, removes revoked ones, and clears pending markers."""
    pilot, _client = admin
    ids = prepare(pilot)
    from app import app_visibility
    from app import demo_mvp as m
    from app.delegate_grant import KIND, actor_id, key
    from app.enterprise_directory import stable_id
    from app.models import Session
    from app.service import unpack

    org = pilot.cfg['organization_id']
    owner = pilot.cfg['owner_user_id']
    visibility_fake.scope['users'] = [owner, 'peer2']
    with Session() as db:
        m._new(db, KIND, {
            'enabled': True,
            'actor_id': actor_id(org, 'peer1'),
            'name': '合成负责人甲', 'review_ref': 'synthetic:item17-reconcile',
        }, key(pilot.cfg, 1))
        m._new(db, KIND, {
            'enabled': False,
            'actor_id': actor_id(org, 'peer2'),
            'name': '合成负责人乙', 'review_ref': 'synthetic:item17-reconcile',
            'visibility_pending': True,
            'visibility_pending_code': 'DINGTALK_VISIBILITY_SYNC_PENDING',
        }, key(pilot.cfg, 2))
        db.commit()
        before = app_visibility.status(db, pilot.cfg)
        assert before['aligned'] is False
        assert before['missing'] == 1 and before['extra'] == 1
        assert before['pending'] == 1
        report = app_visibility.apply(db, pilot.cfg)
        after = app_visibility.status(db, pilot.cfg)

    assert report['changed'] is True
    assert report['added'] == 1 and report['removed'] == 1
    assert report['pending_cleared'] == 1
    assert after['aligned'] is True and after['pending'] == 0
    assert set(visibility_fake.scope['users']) == {owner, 'peer1'}
    assert visibility_fake.scope['departments'] == [101]
    assert visibility_fake.scope['is_hidden'] is False
    assert stable_id('user', org, 'peer1') == ids['peer1']
    from app.delegate_grant import grants
    with Session() as db:
        rows = {unpack(row).get('name'): unpack(row) for row in grants(db, pilot.cfg)}
    assert rows['合成负责人乙'].get('visibility_pending') is None


def test_pending_clear_keeps_markers_changed_after_plan(admin, visibility_fake):
    """Verify pending-marker cleanup preserves a row changed after its reconciliation plan."""
    pilot, _client = admin
    prepare(pilot)
    from app import app_visibility
    from app import demo_mvp as m
    from app.delegate_grant import KIND, actor_id, key
    from app.models import Session
    from app.service import unpack

    with Session() as db:
        row = m._new(db, KIND, {
            'enabled': False,
            'actor_id': actor_id(pilot.cfg['organization_id'], 'peer2'),
            'name': '合成负责人乙', 'review_ref': 'synthetic:item17-pending',
            'visibility_pending': True,
            'visibility_pending_code': 'DINGTALK_VISIBILITY_SYNC_PENDING',
        }, key(pilot.cfg, 2))
        db.commit()
        # Capture the plan before a new row version makes its pending-marker cleanup stale.
        planned = app_visibility._plan(db, pilot.cfg)['pending_rows']
        value = unpack(row)
        value['visibility_result'] = {'changed': False}
        m._cas(db, row, row.version, value)
        db.commit()
        assert app_visibility._clear_pending(db, pilot.cfg, planned) == 0
        assert unpack(db.get(type(row), row.id)).get('visibility_pending') is True
