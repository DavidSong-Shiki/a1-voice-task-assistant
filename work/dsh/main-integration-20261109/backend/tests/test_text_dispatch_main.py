"""Test receipt identity, grant snapshots and cancellation during text dispatch.
The pilot fixture and setup_text/setup_directory helpers use isolated SQLite state,
a synthetic directory and a mocked provider; no real provider is invoked.
Grant revocation and cancellation must win before task creation, and receipt
visibility must stay scoped to the actor who submitted the command.
"""
from uuid import uuid4
from test_personal_pilot import pilot
from test_leader_console import ok
from test_text_dispatch import setup_text, setup_directory, post_text, final_text, L


def test_receipt_identity_survives_normalized_timestamp(pilot, tmp_path):
    """Text receipts must preserve request keys while normalizing timestamps to Shanghai time."""
    lab = setup_text(pilot, tmp_path)
    key = uuid4().hex
    receipt = final_text(lab['c'], post_text(lab['c'], '请宋政良完成合成检查。', key=key))
    assert receipt['request_key'] == key
    assert receipt['entered_at'].endswith('+08:00')
    assert ok(lab['c'].get(L + '/text-commands'))['items'][0]['request_key'] == key


def test_exact_receipt_identity_distinguishes_identical_tasks(pilot):
    """Identical assignment fields with distinct keys must produce distinguishable tasks/receipts."""
    lab = setup_directory(pilot)
    c, people = lab['c'], lab['people']
    person = next(p for p in people['items'] if p['name'] == '宋政良')
    body = dict(title='同名合成任务', assignee_id=person['id'], no_due=True,
                category='execution', **{k: people[k] for k in ('roster_revision', 'authorization_revision')})
    keys = [uuid4().hex, uuid4().hex]
    receipts = [ok(c.post(L + '/assignments', json={**body, 'idempotency_key': key})) for key in keys]
    assert [r['request_key'] for r in receipts] == keys
    assert receipts[0]['resource_id'] != receipts[1]['resource_id']
    listed = ok(c.get(L + '/assignments'))['items']
    assert {r['request_key'] for r in listed} == set(keys)


def setup_two_grants(pilot, tmp_path, monkeypatch, *, plan_factory=None):
    """Add the owner to the fake roster, install two grants and return their revision snapshot."""
    from test_text_dispatch import TextDirectory
    original_members = TextDirectory.members
    async def members(directory, department, cursor):
        """Extend the synthetic installation department with the pilot owner identity."""
        result = await original_members(directory, department, cursor)
        if department == '2':
            result['list'].append({'userid': pilot.cfg['owner_user_id'], 'name': '合成本人'})
        return result
    monkeypatch.setattr(TextDirectory, 'members', members)
    lab = setup_text(pilot, tmp_path, plan_factory=plan_factory)
    from app import demo_mvp as m
    from app.models import Session, Record
    from app.delegate_grant import key, actor_id, KIND, revision_snapshot
    from sqlalchemy import select
    with Session() as db:
        for slot, native in enumerate(('song-zl', 'li-xf'), 1):
            m._new(db, KIND, {'enabled': True, 'name': {'song-zl': '宋政良', 'li-xf': '李晓峰'}[native], 'actor_id': actor_id(pilot.cfg['organization_id'], native)}, key(pilot.cfg, slot))
        db.commit()
        expected = revision_snapshot(db, pilot.cfg)
    return lab, expected


def test_owner_text_with_two_grants_captures_snapshot(pilot, tmp_path, monkeypatch):
    """Dispatch must persist its grant snapshot internally without exposing it in the public receipt."""
    from app import demo_mvp as m
    from app.models import Session, Record
    from sqlalchemy import select
    lab, expected = setup_two_grants(pilot, tmp_path, monkeypatch)
    receipt = final_text(lab['c'], post_text(lab['c'], '请宋政良完成合成检查。'))
    assert receipt['state'] == 'succeeded', receipt
    assert len(lab['calls']) == 1
    # Authorization evidence stays durable internally without becoming part of the public receipt.
    assert 'trial_grant_snapshot' not in receipt['workflow']
    with Session() as db:
        row = db.scalar(select(Record).where(Record.id == receipt['id']))
        assert m.unpack(row)['workflow']['trial_grant_snapshot'] == expected


def test_revocation_during_model_prevents_task_commit(pilot, tmp_path, monkeypatch):
    """Revoking a captured grant during analysis must block task creation."""
    from app import demo_mvp as m
    from app.models import Session
    from app.delegate_grant import lookup
    from test_text_dispatch import text_plan
    def revoke(text):
        """Revoke a grant during mocked analysis, then return the synthetic model plan."""
        with Session() as db:
            row = lookup(db, pilot.cfg)
            value = m.unpack(row)
            value['enabled'] = False
            m._cas(db, row, row.version, value)
            db.commit()
        return text_plan(text)
    lab, _ = setup_two_grants(pilot, tmp_path, monkeypatch, plan_factory=revoke)
    receipt = final_text(lab['c'], post_text(lab['c'], '请宋政良完成合成检查。'))
    assert receipt['state'] == 'blocked', receipt
    assert not receipt['resources']
    assert len(lab['calls']) == 1
    assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items'] == []


def test_cancel_during_model_wins_without_task_or_overwrite(pilot, tmp_path):
    """Cancellation during analysis must prevent task creation and survive a stale revocation update."""
    from app import demo_mvp as m
    from app.models import Session, Record
    from sqlalchemy import select
    from test_text_dispatch import text_plan
    from app.text_dispatch import block_revoked_command
    cancelled = {}
    def cancel(text):
        """Persist cancellation during mocked analysis before returning the model plan."""
        with Session() as db:
            row = db.scalar(select(Record).where(Record.kind == 'text_command'))
            value = m.unpack(row)
            cancelled.update(id=row.id, old_version=row.version)
            value['workflow'].update(state='cancelled', code='OWNER_CANCELLED_DISPATCH')
            value['state'] = 'cancelled'
            m._cas(db, row, row.version, value)
            db.commit()
        return text_plan(text)
    lab = setup_text(pilot, tmp_path, plan_factory=cancel)
    receipt = final_text(lab['c'], post_text(lab['c'], '请宋政良完成合成检查。'))
    assert receipt['state'] == 'cancelled'
    # A late revocation handler holds the pre-cancellation version and must not overwrite the terminal state.
    block_revoked_command(cancelled['id'], {'id': 'pilot-owner'}, cancelled['old_version'], 'DELEGATE_GRANT_REVOKED')
    after = ok(lab['c'].get(L + '/text-commands/' + receipt['id']))
    assert after['state'] == 'cancelled' and after['version'] == receipt['version']
    assert ok(lab['c'].get('/api/v1/demo-mvp/tasks'))['items'] == []
    assert len(lab['calls']) == 1


def test_delegate_receipts_are_actor_scoped(pilot, tmp_path, monkeypatch):
    """Owner queries must not expose another delegate's assignment or text receipts."""
    lab, _ = setup_two_grants(pilot, tmp_path, monkeypatch)
    pilot.identity['user_id'] = 'song-zl'
    delegate, bootstrap = pilot.bootstrap()
    login = ok(delegate.post('/api/v1/auth/dingtalk', json={
        'code': 'synthetic-text-delegate', 'login_nonce': bootstrap['login_nonce']}))
    delegate.headers['X-CSRF-Token'] = login['csrf_token']
    assert delegate.get(L + '/departments').status_code == 403
    people = ok(delegate.get(L + '/employees'))
    person = next(p for p in people['items'] if p['name'] == '李晓峰')
    key = uuid4().hex
    assignment = ok(delegate.post(L + '/assignments', json={
        'idempotency_key': key, 'title': '合成委托任务', 'assignee_id': person['id'],
        'no_due': True, 'category': 'execution',
        **{k: people[k] for k in ('roster_revision', 'authorization_revision')}}))
    assert assignment['request_key'] == key
    assert lab['c'].get(L + '/assignments/' + assignment['id']).status_code == 404
    assert ok(lab['c'].get(L + '/assignments'))['items'] == []
    text = final_text(delegate, post_text(delegate, '请宋政良完成合成检查。'))
    assert text['state'] == 'succeeded', text
    assert lab['c'].get(L + '/text-commands/' + text['id']).status_code == 404
    assert ok(lab['c'].get(L + '/text-commands'))['items'] == []
