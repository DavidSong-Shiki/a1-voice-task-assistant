"""Check synthetic full-directory dispatch for owners, delegates and members.
The members fixture and visibility fake supply isolated login/assignment flows;
opened grants one synthetic delegate admin access without external sends.
Recipient policy must still reject disabled members regardless of creator role."""
from uuid import uuid4
import pytest
from test_personal_pilot import pilot  # noqa: F401
from test_member_full_open import members, login, assign, set_policy, A, E, L
from test_leader_console import ok
from app_visibility_fake import visibility_fake  # noqa: F401

@pytest.fixture
def opened(members, visibility_fake):
    """Grant a synthetic delegate and return owner/delegate clients with member state."""
    from test_admin_center import grant
    grant(members['pilot'])
    owner = login(members, members['pilot'].cfg['owner_user_id'])
    ok(owner.post(A + '/members/' + members['ids']['MEMBER-A'] + '/delegate/grant',
                  json={'version': 0, 'idempotency_key': uuid4().hex}))
    return members, owner, login(members, 'MEMBER-A')


def test_full_directory(opened):
    """Expose the complete synthetic directory to owner and delegate."""
    lab, owner, delegate = opened
    for client in (owner, delegate):
        people = ok(client.get(L + '/employees?page_size=100'))
        assert people['total'] == len(lab['ids'])
        assert {p['id'] for p in people['items']} == set(lab['ids'].values())
    assert owner.get(L + '/departments').status_code == 200
    status = ok(owner.get(L + '/directory/status'))
    assert 'counts' in status and status.get('dispatch_scope') != 'owner_recipient_only'

@pytest.mark.parametrize('creator', ['owner', 'delegate'])
def test_non_delegate_assignment(opened, creator):
    """Allow ordinary assignment to non-delegates with employee visibility."""
    lab, owner, delegate = opened
    client = owner if creator == 'owner' else delegate
    identifier, _ = assign(client, lab['ids']['MEMBER-B'], '合成全员下派')
    task = ok(client.get(L + '/tasks/' + identifier))
    assert not task.get('two_person_actor') and not task.get('trial_pair')
    recipient = login(lab, 'MEMBER-B')
    assert identifier in {t['id'] for t in ok(recipient.get(E + '/tasks'))['items']}


def test_owner_to_delegate(opened):
    """Mark owner-to-delegate work with its two-person actor and employee visibility."""
    lab, owner, delegate = opened
    identifier, _ = assign(owner, lab['ids']['MEMBER-A'], '合成双人下派')
    from app.delegate_grant import actor_for_employee
    task = ok(owner.get(L + '/tasks/' + identifier))
    assert task['two_person_actor'] == actor_for_employee(lab['ids']['MEMBER-A'])
    assert identifier in {t['id'] for t in ok(delegate.get(E + '/tasks'))['items']}


def test_member_to_delegate(opened):
    """Treat member-to-delegate work as ordinary assignment without two-person scope flags."""
    lab, _owner, delegate = opened
    member = login(lab, 'MEMBER-B')
    identifier, _ = assign(member, lab['ids']['MEMBER-A'], '合成成员派给负责人')
    task = ok(member.get(L + '/tasks/' + identifier))
    assert not task.get('two_person_actor') and not task.get('trial_pair')
    assert identifier in {t['id'] for t in ok(delegate.get(E + '/tasks'))['items']}

@pytest.mark.parametrize('creator', ['owner', 'delegate'])
def test_disabled_recipient(opened, creator):
    """Reject disabled recipients for both owner and delegate assignment."""
    lab, owner, delegate = opened
    b = lab['ids']['MEMBER-B']
    # Directory visibility does not grant assignment permission when member policy is disabled.
    set_policy(lab, b, enabled=False)
    client = owner if creator == 'owner' else delegate
    people = ok(client.get(L + '/employees'))
    response = client.post(L + '/assignments', json={
        'idempotency_key': uuid4().hex, 'title': '合成停用拒绝', 'assignee_id': b,
        'no_due': True, **{k: people[k] for k in ('roster_revision', 'authorization_revision')}})
    assert response.status_code == 409, response.text
    assert response.json()['error']['code'] == 'ADMIN_MEMBER_NOT_ASSIGNABLE'
