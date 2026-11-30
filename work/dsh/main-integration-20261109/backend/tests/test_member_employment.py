"""Employment admin contract and business gates, synthetic temporary state only.
Test member_employment admin commands and their login and assignment gates.
Temporary synthetic admin and directory fixtures exercise replay, custody, return confirmation, and offline state validation.
"""
from datetime import datetime, timedelta, timezone
import pytest
from test_admin_center import admin, A, member  # noqa: F401
from test_personal_pilot import pilot  # noqa: F401
from test_leader_console import ok


def command(client, suffix='', version=0, key='employment-key-01', member_id='employee-a', **extra):
    """Post a member employment command with explicit version and idempotency fields."""
    return client.post(A + '/members/' + member_id + suffix, json={
        'version': version, 'idempotency_key': key, **extra})


def test_confirm_replay_conflict_owner_and_gates(admin):
    """Protect the owner, replay matching commands, and block departed members until return confirmation."""
    _, client = admin
    owner = next(item for item in ok(client.get(A + '/members'))['items'] if item['is_owner'])
    assert command(client, '/departure', member_id=owner['id']).json()['error']['code'] == 'OWNER_DEPARTURE_FORBIDDEN'
    response = command(client, '/departure', reason='合成离职')
    data = ok(response)
    assert data['member']['status'] == 'return_pending'
    assert data['member']['employment']['version'] == 1
    assert ok(command(client, '/departure', reason='合成离职')) == data
    assert command(client, '/departure', key='different-key-01').json()['error']['code'] == 'VERSION_CONFLICT'
    assert command(client, '/departure', member_id='missing').status_code == 404
    assert client.patch(A + '/members/employee-a', json={'version': 0, 'enabled': True}).json()['error']['code'] == 'MEMBER_DEPARTED'
    assert client.post(A + '/members/bulk', json={'ids': ['employee-a'], 'action': 'enable'}).json()['error']['code'] == 'MEMBER_DEPARTED'
    from app.models import Session
    from app.admin_center import login_allowed, assignable, assignable_map
    with Session() as db:
        assert not login_allowed(db, 'employee-a')
        assert not assignable(db, 'employee-a')
        assert not assignable_map(db, ['employee-a'])['employee-a']
    # Directory reappearance alone is insufficient; explicit return confirmation restores employment.
    assert not data['member']['login_enabled']
    returned = ok(command(client, '/return-confirm', version=1, key='returned-key-01'))
    assert returned['member']['employment']['status'] == 'active'
    assert ok(command(client, '/return-confirm', version=1, key='returned-key-01')) == returned
    assert command(client, '/departure/revoke', version=2, key='revoked-key-02').json()['error']['code'] == 'MEMBER_NOT_DEPARTED'


@pytest.mark.parametrize('reason', [201 * 'x', 5, {}])
def test_invalid_reason(admin, reason):
    """Reject oversized or non-string departure reasons with the contract error."""
    _, client = admin
    response = command(client, '/departure', reason=reason)
    assert response.status_code == 400 and response.json()['error']['code'] == 'DEPARTURE_REASON_INVALID'


def test_absent_and_suggestion(admin, monkeypatch):
    """Suggest departure after seven absent days and clear the suggestion on confirmation."""
    _, client = admin
    from app import admin_center as a
    original = a._candidates
    def candidates(db, cfg):
        """Mark one synthetic candidate as missing for just over seven days."""
        result = original(db, cfg)
        for item in result:
            if item['id'] == 'employee-a':
                item.update(availability='pending_verification', missing_since=(datetime.now(timezone.utc)-timedelta(days=7, seconds=5)).isoformat())
        return result
    monkeypatch.setattr(a, '_candidates', candidates)
    listing = ok(client.get(A + '/members'))
    item = member(listing['items'], 'employee-a')
    assert item['status'] == 'absent' and item['employment']['absent_days'] == 7
    assert item['employment']['departure_suggested'] is True
    assert listing['counts']['absent'] == 1
    data = ok(command(client, '/departure'))
    assert data['member']['status'] == 'departed'
    assert not data['member']['employment']['departure_suggested']
    assert data['member']['employment']['missing_since']


def test_custodian_validation_and_version(admin):
    """Require an active valid custodian and preserve versioned command replay."""
    _, client = admin
    data = ok(command(client, '/departure'))
    ok(client.patch(A + '/members/employee-b', json={'version': 0, 'enabled': False}))
    for target in ('employee-a', 'unknown', 'employee-b'):
        response = command(client, '/custodian', version=1, key='custodian-' + target, custodian_id=target)
        assert response.status_code == 400 and response.json()['error']['code'] == 'CUSTODIAN_INVALID'
    ok(client.patch(A + '/members/employee-b', json={'version': 1, 'enabled': True}))
    data = ok(command(client, '/custodian', version=1, key='custodian-valid-01', custodian_id='employee-b'))
    assert data['member']['employment']['custodian']['id'] == 'employee-b'
    assert data['member']['employment']['version'] == 2
    assert ok(command(client, '/custodian', version=1, key='custodian-valid-01', custodian_id='employee-b')) == data
    ok(command(client, '/departure', member_id='employee-b', key='depart-other-key'))
    assert command(client, '/custodian', version=2, key='custodian-departed', custodian_id='employee-b').status_code == 400


def test_validator_new_kinds(admin):
    """Validate app-written employment records and reject malformed employment fields."""
    pilot, client = admin
    ok(command(client, '/departure'))
    from app.models import Session
    from app.service import unpack
    from app.member_employment import employment_row
    from tools.state_cli import validate_departure, StateError, ADMIN_BUSINESS
    from test_state_validator_app_writes import _validate_state
    assert {'admin_member_employment', 'admin_departure_case'} <= ADMIN_BUSINESS
    _validate_state(pilot)
    with Session() as db:
        row = employment_row(db, 'employee-a')
        value = unpack(row)
        validate_departure(row.kind, value, row.dedup)
        for field, bad in [('status', 'invalid'), ('reason', 201*'x'), ('confirmed_at', 'yesterday'), ('episode_id', 'bad'), ('confirmed_by', {})]:
            with pytest.raises(StateError):
                validate_departure(row.kind, {**value, field: bad}, row.dedup)


from test_member_full_open import members, login, attempt, set_policy  # noqa: E402,F401


def test_directory_member_login_and_existing_session_are_rejected(members):
    """Block new and existing departed-member sessions and restore access after confirmed return."""
    from test_admin_center import grant
    lab = members
    identifier = lab['ids']['MEMBER-A']
    set_policy(lab, identifier)
    member_client = login(lab, 'MEMBER-A')
    owner_client = login(lab, lab['pilot'].cfg['owner_user_id'])
    grant(lab['pilot'])
    data = ok(command(owner_client, '/departure', member_id=identifier))
    assert data['member']['status'] == 'return_pending'
    assert member_client.get('/api/v1/auth/session').status_code in (401, 403)
    _, denied = attempt(lab, 'MEMBER-A')
    assert denied.status_code in (401, 403)
    people = ok(owner_client.get('/api/v1/leader/employees?page_size=100'))
    assert next(item for item in people['items'] if item['id'] == identifier)['assignable'] is False
    from app.models import Session
    from app.directory_recipients import current_roster
    with Session() as db:
        assert identifier not in {item['id'] for item in current_roster(db)['people']}
    ok(command(owner_client, '/return-confirm', version=1, key='directory-return-key', member_id=identifier))
    assert login(lab, 'MEMBER-A').get('/api/v1/auth/session').status_code == 200


def test_delegate_departure_blocks_permission_gates(admin):
    """Apply departure cases, archival, and permission gates to delegated creator identities."""
    pilot, client = admin
    from test_admin_policy_gate import prepare_directory
    from app.delegate_grant import KIND, key, actor_id
    from app import demo_mvp as m
    from app.models import Session
    from app.admin_center import login_allowed, assignable
    ids = prepare_directory(pilot, [(pilot.cfg['owner_user_id'], '合成本人'), ('peer1', '合成负责人')])
    identifier = ids['peer1']
    with Session() as db:
        m._new(db, KIND, {'enabled': True, 'actor_id': actor_id(pilot.cfg['organization_id'], 'peer1'),
                         'name': '合成负责人'}, key(pilot.cfg, 1))
        db.commit()
        assert assignable(db, identifier)
    from app import admin_center as a, member_departure as d
    from app.models import Record
    from app.service import unpack
    delegate_actor = actor_id(pilot.cfg['organization_id'], 'peer1')
    with Session() as db:
        task_ids = []
        for status in ('open', 'completed'):
            row = a._record(db, 'task', {'source_kind': m.SOURCE, 'synthetic': True,
                'status': status, 'title': '合成负责人任务',
                'created_by': {'id': delegate_actor, 'name': '合成负责人'},
                'assignee': {'id': 'employee-a', 'name': '合成接收人'}})
            task_ids.append(row.id)
        db.commit()
    data = ok(command(client, '/departure', member_id=identifier))
    with Session() as db:
        cases = d.cases(db, data['member']['employment']['episode_id'])
        assert len(cases) == 1 and unpack(cases[0])['role'] == 'creator'
        assert set(unpack(db.get(Record, task_ids[1]))['archived_for']) == {delegate_actor}
    assert data['member']['role'] == 'delegate' and data['member']['status'] == 'return_pending'
    with Session() as db:
        assert not login_allowed(db, identifier) and not assignable(db, identifier)
    assert client.patch(A + '/members/' + identifier, json={'version': 0, 'enabled': True}).status_code == 409
