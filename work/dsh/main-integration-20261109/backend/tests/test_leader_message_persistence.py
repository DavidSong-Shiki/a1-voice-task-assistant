"""Test durable owner-only leader inbox and attention gestures.
The pilot fixture and synthetic attention seeds provide isolated records for
both messages and notifications, including a foreign-scope record.
Pinning and hiding must respect revisions and scope, survive app rebuilds,
and leave underlying tasks intact.
"""
from uuid import uuid4

import pytest
from test_attention_notifications_author import seed, listing
from test_leader_console import ok
from test_personal_pilot import pilot


@pytest.mark.parametrize('surface', ['messages', 'notifications'])
def test_owner_selection_and_pinning_are_durable(pilot, surface):
    """Persist scoped pin and clear actions across rebuilds while rejecting stale or foreign selections."""
    from app import demo_mvp as m
    from app.models import Session, Record
    from app.personal_auth import user
    from app.personal_policy import scope_hash
    from app.service import unpack

    endpoint = f'/api/v1/leader/{surface}'
    client = pilot.login()[0]
    targets = [seed(pilot) for _ in range(3)]
    if surface == 'messages':
        actor = user(pilot.cfg)
        with Session() as db:
            for target in targets:
                m._new(db, 'mvp_notice', {
                    'leader_inbox': True, 'recipient_id': actor['id'],
                    'owner_scope_sha256': scope_hash(pilot.cfg),
                    'title': '合成消息', 'message': '合成消息', 'occurred_at': '2026-11-05T00:00:00Z',
                    'task_id': target, 'read': False,
                })
            db.commit()

    def read():
        """Read the currently selected leader message or notification surface."""
        return ok(client.get(endpoint))

    def body(action, ids, snap):
        """Build a bulk action using the revision field required by the selected surface."""
        field = 'revision' if surface == 'messages' else 'expected_revision'
        return {'action': action, 'ids': ids, field: snap['revision'], 'idempotency_key': str(uuid4())}

    initial = read()
    selected = initial['items'][-1]['id']
    neighbor = initial['items'][0]['id']
    with Session() as db:
        row = db.get(Record, selected)
        foreign = m._new(db, row.kind, {**unpack(row), 'owner_scope_sha256': 'a'*64})
        # Only owner scope differs, isolating authorization from the copied notice content.
        foreign_id = foreign.id
        db.commit()
    old_cursor = listing(client, limit=1)['next_cursor'] if surface == 'notifications' else None
    request = body('pin', [selected], initial)
    without_csrf = pilot.login()[0]
    without_csrf.headers.pop('X-CSRF-Token')
    assert without_csrf.post(endpoint+'/bulk', json=request).status_code == 403
    assert pilot.client().post(endpoint+'/bulk', json=request).status_code == 401
    result = ok(client.post(endpoint+'/bulk', json=request))
    assert ok(client.get(endpoint+'/bulk-receipts/'+request['idempotency_key']))['response'] == result
    assert client.post(endpoint+'/bulk', json={**request, 'action':'clear'}).status_code == 409
    assert client.post(endpoint+'/bulk', json=body('clear', [neighbor], initial)).status_code == 409
    assert client.post(endpoint+'/bulk', json=body('clear', [neighbor, foreign_id], read())).status_code == 404
    assert read()['items'][0]['id'] == selected
    with Session() as db:
        foreign = db.get(Record, foreign_id)
        assert not unpack(foreign).get('hidden')
        db.delete(foreign)
        db.commit()

    if surface == 'notifications':
        assert client.get(endpoint, params={'cursor':old_cursor}).status_code == 409
        first = listing(client, limit=1)
        second = listing(client, limit=1, cursor=first['next_cursor'])
        third = listing(client, limit=1, cursor=second['next_cursor'])
        assert len({page['items'][0]['id'] for page in (first, second, third)}) == 3
    pilot.app = m.build_app(instance_id=m.settings.instance_id, personal_code_resolver=pilot.resolver)
    client = pilot.login()[0]
    assert read()['items'][0]['id'] == selected
    assert read()['items'][0]['pinned_at']
    ok(client.post(endpoint+'/bulk', json=body('unpin', [selected], read())))
    assert next(item for item in read()['items'] if item['id'] == selected)['pinned_at'] is None
    clear = body('clear', [selected], read())
    ok(client.post(endpoint+'/bulk', json=clear))
    ok(client.post(endpoint+'/bulk', json=clear))
    remaining = read()
    assert {item['id'] for item in remaining['items']} == {item['id'] for item in initial['items']} - {selected}
    ok(client.post(endpoint+'/bulk', json=body('clear', [item['id'] for item in remaining['items']], remaining)))
    assert read()['items'] == []
    if surface == 'notifications':
        seed(pilot)
        fresh = read()['items']
        assert len(fresh) == 1 and fresh[0]['id'] not in {item['id'] for item in initial['items']}
    with Session() as db:
        assert all(db.get(Record, target).kind == 'task' for target in targets)
        # Clear persists a hidden marker and retains the notice and its underlying task.
        assert unpack(db.get(Record, selected))['hidden'] is True
