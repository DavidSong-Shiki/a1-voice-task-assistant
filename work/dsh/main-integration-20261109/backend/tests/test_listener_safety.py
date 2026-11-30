"""Test synthetic listener safety with no providers, containers or existing state.
Agent 1.1 owns this file; setup reuses the temporary bridge fixture.
The BEGIN hook commits a competing policy change immediately before the write
transaction, rather than only changing policy before process_import starts.
Revoked bindings and stale automatic-confirmation policies must never revive
or create tasks, requests or notices.
"""
import os
import copy

import pytest

from test_dws_import import bridge, records
from test_source_policy import setup_policy, complete_draft, event


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_revoke_survives_old_control_snapshot_republication(bridge):
    """Keep revoked binding epochs invalid even after an old enabled control snapshot is republished."""
    from app.bridge_protocol import (
        BridgeError, load_control, publish, revoke_control, approve_resources,
    )

    state = bridge['state']
    snapshot = copy.deepcopy(load_control(state))
    revoke_control(state)
    # Reproduce the old discovery writer restoring a complete enabled JSON.
    publish(state / 'config/dws-bridge.json', snapshot, replace=True)
    with pytest.raises(BridgeError):
        load_control(state)
    # Extending resource IDs must not provide another way to revive that epoch.
    with pytest.raises(BridgeError):
        approve_resources(state, ['synthetic-after-revocation'])
    with pytest.raises(BridgeError):
        bridge['host'].active()
    assert not records('task') and not records('task_request')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_resource_approval_preserves_active_binding(bridge):
    """Extend approved resource IDs without changing the active binding or generation."""
    from app.bridge_protocol import approve_resources, load_control

    state = bridge['state']
    before = load_control(state)
    approve_resources(state, ['synthetic-new-approved-source'])
    after = load_control(state)
    for key in ('generation', 'binding_id', 'profile_ref', 'leader_id', 'account_id'):
        assert after[key] == before[key]
    assert set(after['allowed_resource_ids']) == set(before['allowed_resource_ids']) | {
        'synthetic-new-approved-source'
    }


@pytest.mark.parametrize('change', ['human_mode', 'disabled'])
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_policy_change_before_write_transaction_blocks_stale_auto_confirm(bridge, monkeypatch, change):
    """Observe a competing policy change at transaction entry and block stale auto-confirmation."""
    from app.models import Session, Record
    from app.service import unpack, dump
    from app.bridge_protocol import signed, BridgeError
    from app.source_policy import process_import

    policy_id = setup_policy(bridge, 'source_auto')
    job = complete_draft(
        bridge, '请安装部王志明在2026-10-27下午3点前完成合成设备检查。'
    )
    proof = event(bridge, job)
    control = bridge['host'].control
    changed = []
    with Session() as db:
        policy = db.get(Record, policy_id)
        original_execute = db.execute

        def execute_with_competing_change(statement, *args, **kwargs):
            """Commit a separate policy change at BEGIN IMMEDIATE before forwarding the statement."""
            if str(statement).strip().upper() == 'BEGIN IMMEDIATE' and not changed:
                # process_import has committed its initial read transaction.
                # A separate session commits the competing mode/revocation now.
                with Session() as competing:
                    current = competing.get(Record, policy_id)
                    value = unpack(current)
                    if change == 'human_mode':
                        value['dispatch_mode'] = 'human'
                    else:
                        value['enabled'] = False
                    current.data = dump(value)
                    current.version += 1
                    competing.commit()
                changed.append(change)
            return original_execute(statement, *args, **kwargs)

        monkeypatch.setattr(db, 'execute', execute_with_competing_change)
        try:
            result = process_import(db, policy, signed(proof, control['key']), control)
        except BridgeError as error:
            assert change == 'disabled'
            assert error.code == 'SOURCE_POLICY_DISABLED'
            db.rollback()
        else:
            assert result['state'] != 'confirmed', result
            if change == 'human_mode':
                assert result['state'] == 'pending_review', result
            else:
                assert result['code'] == 'SOURCE_POLICY_DISABLED', result
    # Prove the transaction-entry hook ran; an earlier rejection would not cover this race.
    assert changed == [change], 'the competing change hook was never reached'
    assert not records('task') and not records('task_request')
    assert not records('mvp_notice')
