"""V3 member delivery: isolated synthetic policies, identities and task events.
Test owner_push daily policy decoding and member receiver outbox creation.
Synthetic employee and members fixtures supply policy files and task events; switch changes must not reset the grant settings hash.
"""
from test_personal_pilot import pilot
from test_employee_owner import employee
from test_owner_daily import timebox, standing, save
from test_member_full_open import members, login, assign, notices


def test_v3_member_switch_decodes_and_excluded_from_hash(employee, timebox):
    """Enable delivery only for boolean true without changing the grant settings hash."""
    from app import owner_push as push
    path, p = standing(employee)
    decoded = [push.policy()[2]]
    for value in (True, 'true'):
        p['member_receiver_delivery'] = value
        save(path, p)
        decoded.append(push.policy()[2])
    assert all(value['code'] is None for value in decoded)
    assert [push.member_receiver_enabled(value) for value in decoded] == [False, True, False]
    # Changing the receiver switch must not invalidate approved grant settings or reset accounting.
    assert len({value['grant_settings_sha256'] for value in decoded}) == 1


def test_v3_limit_1000_accepted(employee, timebox):
    """Accept the exact supported 1000-limit policy and reject mixed limit combinations."""
    from app import owner_push as push
    path, p = standing(employee)
    p.update(daily_total_limit=1000, daily_role_limits={'employee': 1000, 'leader': 1000})
    save(path, p)
    decoded = push.policy()[2]
    assert decoded['code'] is None
    assert decoded['per_role_limit'] == {'employee': 1000, 'leader': 1000}
    p['daily_role_limits'] = {'employee': 50, 'leader': 50}
    save(path, p)
    assert push.policy()[2]['code'] == 'POLICY_INVALID_OR_EXPIRED'
    p.update(daily_total_limit=999, daily_role_limits={'employee': 1000, 'leader': 1000})
    save(path, p)
    assert push.policy()[2]['code'] == 'POLICY_INVALID_OR_EXPIRED'


def test_v3_interval_and_age_bounds(employee, timebox):
    """Accept supported event age and interval bounds and reject values outside them."""
    from app import owner_push as push
    path, p = standing(employee)
    p.update(min_interval_seconds=1, max_event_age_seconds=900)
    save(path, p)
    assert push.policy()[2]['code'] is None
    p['min_interval_seconds'] = 0
    save(path, p)
    assert push.policy()[2]['code'] == 'POLICY_INVALID_OR_EXPIRED'
    p.update(min_interval_seconds=1, max_event_age_seconds=901)
    save(path, p)
    assert push.policy()[2]['code'] == 'POLICY_INVALID_OR_EXPIRED'


def test_v3_member_switch_enqueues_member_receiver(members):
    """Create member external outboxes only when enabled while always retaining employee inbox notices."""
    from app import owner_push_daily as daily
    lab = members
    b = lab['ids']['MEMBER-B']
    ca = login(lab, 'MEMBER-A')
    path, p = standing({'pilot': lab['pilot']}, enable=False)
    p.update(member_receiver_delivery=False, daily_total_limit=1000,
             daily_role_limits={'employee': 1000, 'leader': 1000})
    save(path, p)
    daily.approve()
    daily.enable()
    first, _ = assign(ca, b, '合成每日成员推送关闭')
    assert notices(owner_push_outbox=True, recipient_stable_id=b, task_id=first) == []
    assert len(notices(employee_inbox=True, recipient_id=b, task_id=first)) == 1

    p['member_receiver_delivery'] = True
    save(path, p)
    second, _ = assign(ca, b, '合成每日成员推送打开')
    boxes = notices(owner_push_outbox=True, recipient_stable_id=b, task_id=second)
    assert len(boxes) == 1 and boxes[0]['event_type'] == 'assignment'
    assert boxes[0]['roles'] == ['employee'] and boxes[0]['state'] == 'pending'
    assert len(notices(employee_inbox=True, recipient_id=b, task_id=second)) == 1
