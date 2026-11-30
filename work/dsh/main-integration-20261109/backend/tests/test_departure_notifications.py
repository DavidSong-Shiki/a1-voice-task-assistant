"""Check departure notices persisted once per case and delivery channel.
Synthetic member/pilot state and departure helpers cover inbox routing and outbox
eligibility without external sends. Resolved/revoked cases must fence delivery,
while unknown send outcomes and attempt counts must remain intact."""
from sqlalchemy import select
from test_personal_pilot import pilot  # noqa: F401
from test_member_full_open import members, login  # noqa: F401
from test_departure_resolution import lab, seed, depart, path, payload  # noqa: F401
from test_member_employment import command
from test_leader_console import ok


def rows(task):
    """Return persisted notice IDs and payloads associated with one synthetic task."""
    from app import demo_mvp as m
    from app.models import Record
    from app.service import unpack
    with m.Session() as db:
        return [(row.id, unpack(row)) for row in db.scalars(select(Record).where(Record.kind == 'mvp_notice')) if unpack(row).get('task_id') == task['id']]


def test_once_per_case_inbox_and_blocked_outbox(lab):
    """Persist one inbox/outbox notice per departure case despite repeated notification."""
    from app import member_departure as departure, demo_mvp as m
    from app.models import Record
    task = seed(lab); first = depart(lab)
    case = ok(lab['client'].get(path(task)))['case']
    with m.Session() as db:
        departure.notify_case(db, db.get(Record, case['id']))
        departure.notify_case(db, db.get(Record, case['id']))
        db.commit()
    ok(command(lab['client'], '/departure', member_id=lab['ids']['MEMBER-A'], version=1, key='repeat-confirm-notice'))
    values = rows(task)
    inbox = [value for _, value in values if value.get('leader_inbox')]
    outbox = [value for _, value in values if value.get('owner_push_outbox')]
    assert len(inbox) == len(outbox) == 1
    assert inbox[0]['message_type'] == 'member_departed' and inbox[0]['recipient_id'] == 'pilot-owner'
    assert inbox[0]['url'] == '/app/?task_id=' + task['id']
    assert '【结束并归档】或【换人继续】' in inbox[0]['message'] and '尚未完成（待验收）' in inbox[0]['message']
    assert outbox[0]['state'] == 'blocked' and outbox[0]['blocked_code'] == 'EVENT_NOT_APPROVED'
    events = dict(values)
    assert events[outbox[0]['event_id']]['episode_id'] == first['member']['employment']['episode_id']
    messages = ok(lab['client'].get('/api/v1/leader/messages'))['items']
    assert len([item for item in messages if item.get('message_type') == 'member_departed' and item['task_id'] == task['id']]) == 1


def test_no_decider_then_custodian_notice(lab):
    """Wait for a custodian before notifying and block the outbox when the case is revoked."""
    task = seed(lab, creator=lab['ids']['MEMBER-A'], receiver=lab['ids']['MEMBER-B']); depart(lab)
    assert not rows(task)
    ok(command(lab['client'], '/custodian', member_id=lab['ids']['MEMBER-A'], version=1,
               key='custodian-notify-key', custodian_id=lab['ids']['MEMBER-C']))
    inbox = [value for _, value in rows(task) if value.get('leader_inbox')]
    assert len(inbox) == 1 and inbox[0]['recipient_id'] == lab['ids']['MEMBER-C']
    custodian = login(lab, 'MEMBER-C')
    assert any(item['task_id'] == task['id'] and item.get('message_type') == 'member_departed' for item in ok(custodian.get('/api/v1/leader/messages'))['items'])
    ok(command(lab['client'], '/departure/revoke', member_id=lab['ids']['MEMBER-A'], version=2, key='revoke-notify-key'))
    assert [v for _, v in rows(task) if v.get('owner_push_outbox')][0]['blocked_code'] == 'CASE_REVOKED'


def test_allowed_event_enters_outbox_and_send_fence(lab):
    """Queue an approved event but reject delivery once its departure case is resolved."""
    import pytest
    from app import demo_mvp as m, owner_push as push
    from app.models import Record
    from test_owner_daily import standing, save
    policy_path, policy = standing({'pilot': lab['pilot']})
    policy['allowed_events'].append('member_departed'); save(policy_path, policy)
    assert push.policy()[2]['code'] is None
    task = seed(lab); depart(lab)
    identifier, value = next((identifier, value) for identifier, value in rows(task) if value.get('owner_push_outbox'))
    assert value['state'] == 'pending'
    with m.Session() as db:
        cfg, _ctl, p, event = push.eligible(db, db.get(Record, identifier), for_send=False)
        wire = push.wire_payload(cfg, p, event)['msg']['action_card']
        assert wire['single_url'].endswith('/app/?task_id=' + task['id'])
        assert '【结束并归档】或【换人继续】' in wire['markdown']
    client = lab['client']; ok(client.post(path(task), json=payload(client, task)))
    with m.Session() as db:
        with pytest.raises(push.Rejected, match='CASE_RESOLVED'):
            push.eligible(db, db.get(Record, identifier), for_send=False)


def test_owner_directory_custodian_routes_to_owner_actor(lab):
    """Map owner directory identity to the owner actor for inbox and outbox routing."""
    task = seed(lab, creator=lab['ids']['MEMBER-A'], receiver=lab['ids']['MEMBER-B']); depart(lab)
    ok(command(lab['client'], '/custodian', member_id=lab['ids']['MEMBER-A'], version=1,
               key='custodian-owner-id', custodian_id=lab['owner']))
    assert [v for _, v in rows(task) if v.get('leader_inbox')][0]['recipient_id'] == 'pilot-owner'
    assert [v for _, v in rows(task) if v.get('owner_push_outbox')][0]['recipient_stable_id'] == lab['owner']
    assert ok(lab['client'].get(path(task)))['case']['status'] == 'pending'


def test_revoke_preserves_unknown_outcome(lab):
    """Preserve an unknown send outcome and attempt count when departure is revoked."""
    from app import demo_mvp as m
    from app.models import Record
    from app.service import unpack
    task = seed(lab); depart(lab)
    identifier = next(identifier for identifier, value in rows(task) if value.get('owner_push_outbox'))
    with m.Session() as db:
        row = db.get(Record, identifier); value = unpack(row)
        # Revocation cannot turn an uncertain external send into a safe-to-retry unsent notice.
        value.update(state='unknown', attempts=1); m._cas(db, row, row.version, value); db.commit()
    ok(command(lab['client'], '/departure/revoke', member_id=lab['ids']['MEMBER-A'], version=1, key='revoke-unknown-notify'))
    assert dict(rows(task))[identifier]['state'] == 'unknown'
    assert dict(rows(task))[identifier]['attempts'] == 1
