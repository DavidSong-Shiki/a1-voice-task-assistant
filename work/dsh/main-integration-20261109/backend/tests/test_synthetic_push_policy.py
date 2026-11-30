"""Test the Windows synthetic push-policy CLI with offline owner-admin subprocesses.
The pilot fixture supplies temporary state and private configuration; policy_path
cleans up the installed policy. Identity gates must refuse writes before admin runs.
All configurations and secrets are synthetic, including relocated CLI probes.
"""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest
from test_personal_pilot import pilot

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / 'deploy/windows/synthetic_push_policy.py'


def cli(pilot, operation, *, state=None, private=None):
    """Run the offline policy CLI and return its exit code and sanitized JSON response."""
    from app.models import engine
    # Hand the offline maintenance subprocess sole ownership of SQLite handles.
    # Closing idle pooled connections also checkpoints the parent's WAL first.
    engine.dispose()
    result = subprocess.run(
        [sys.executable, str(TOOL), operation,
         '--state-dir', str(state or pilot.state),
         '--private-config', str(private or pilot.private_config)],
        cwd=ROOT, capture_output=True, text=True, timeout=180,
    )
    assert result.stderr == ''
    assert len(result.stdout.splitlines()) == 1
    assert 'TEST-ONLY-SECRET-NOT-A-CREDENTIAL' not in result.stdout
    return result.returncode, json.loads(result.stdout)


@pytest.fixture
def policy_path(pilot):
    """Yield the pilot policy path and remove any installed file after the test."""
    path = pilot.state / 'config/owner-push-policy.json'
    yield path
    path.unlink(missing_ok=True)


def test_install_enables_owner_daily_and_control(pilot, policy_path):
    """Installing the policy must enable daily delivery, limits and worker control."""
    from app import owner_push as push, owner_push_daily as daily
    from app.models import Session
    assert cli(pilot, 'install')[0] == 0
    policy = push.policy()[2]
    assert policy['mode'] == 'owner_daily' and policy['enabled'] is True
    assert policy['worker_enabled'] is True
    assert policy['daily_total_limit'] == 10
    assert policy['daily_role_limits'] == {'employee': 5, 'leader': 5}
    if os.name != 'nt':
        assert stat.S_IMODE(policy_path.stat().st_mode) == 0o600
    with Session() as db:
        assert daily.control(db, required=True)[1]['daily_enabled'] is True


def test_second_install_preserves_existing_policy(pilot, policy_path):
    """A second install must refuse replacement and leave policy bytes unchanged."""
    assert cli(pilot, 'install')[0] == 0
    before = policy_path.read_bytes()
    code, result = cli(pilot, 'install')
    assert code == 2 and result['code'] == 'POLICY_EXISTS'
    assert policy_path.read_bytes() == before


def test_remove_deletes_policy_and_disables_control(pilot, policy_path):
    """Removing the owned policy must delete it and disable daily delivery control."""
    from app import owner_push as push, owner_push_daily as daily
    from app.models import Session
    assert cli(pilot, 'install')[0] == 0
    assert cli(pilot, 'remove')[0] == 0
    assert not policy_path.exists()
    assert push.policy()[2]['enabled'] is False
    with Session() as db:
        assert daily.control(db, required=True)[1]['daily_enabled'] is False


@pytest.mark.parametrize('operation', ['install', 'remove'])
@pytest.mark.parametrize('gate', ['organization', 'restore-drill'])
def test_synthetic_only_gates_before_state_access(pilot, tmp_path, operation, gate):
    """Non-synthetic or restore-drill targets must be refused without touching state."""
    from app.bridge_protocol import publish
    from app.models import engine
    state = tmp_path / ('restore-drill-empty' if gate == 'restore-drill' else 'untouched-state')
    private = pilot.private_config
    if gate == 'organization':
        private = pilot.private_config.parent / 'non-synthetic.json'
        publish(private, {**pilot.cfg, 'organization_id': 'ding123'})
    engine.dispose()
    before = {p.relative_to(pilot.state): p.read_bytes()
              for p in pilot.state.rglob('*') if p.is_file()}
    code, result = cli(pilot, operation, state=state, private=private)
    assert code == 2 and result['code'] == 'SYNTHETIC_ONLY'
    assert not state.exists()
    assert before == {p.relative_to(pilot.state): p.read_bytes()
                      for p in pilot.state.rglob('*') if p.is_file()}


def test_remove_preserves_foreign_policy(pilot, policy_path):
    """Removing a foreign policy must be refused without disabling its control row."""
    from app.bridge_protocol import publish
    from app import owner_push_daily as daily
    from app.models import Session
    assert cli(pilot, 'install')[0] == 0
    foreign = json.loads(policy_path.read_bytes())
    foreign['authorization_ref'] = 'operator:other-policy'
    publish(policy_path, foreign, replace=True)
    before = policy_path.read_bytes()
    code, result = cli(pilot, 'remove')
    assert code == 2 and result['code'] == 'NOT_OURS'
    assert policy_path.read_bytes() == before
    with Session() as db:
        assert daily.control(db, required=True)[1]['daily_enabled'] is True


@pytest.mark.parametrize('operation', ['install', 'remove'])
@pytest.mark.parametrize('mismatch', ['configuration', 'scope', 'instance'])
def test_unbound_state_has_no_writes_or_admin(pilot, tmp_path, monkeypatch, capsys,
                                             operation, mismatch):
    """Configuration, scope or instance mismatches must block admin calls and all writes."""
    import importlib.util
    from app.bridge_protocol import publish
    from app.models import engine
    engine.dispose()
    private = pilot.private_config
    if mismatch == 'configuration':
        private = pilot.private_config.parent / 'another-test-config.json'
        publish(private, {**pilot.cfg, 'organization_id': 'TEST-another'})
    else:
        control_path = pilot.state / 'config/personal-policy.json'
        control = json.loads(control_path.read_bytes())
        control['owner_scope_sha256' if mismatch == 'scope' else 'instance_id'] = 'unbound'
        publish(control_path, control, replace=True)
    before = {p.relative_to(pilot.state): p.read_bytes()
              for p in pilot.state.rglob('*') if p.is_file()}
    before_entries = {p.relative_to(pilot.state) for p in pilot.state.rglob('*')}
    config = pilot.state / 'config'
    # Metadata snapshots also catch a rewrite that happens to preserve file contents.
    before_config = {(p.name, p.stat().st_size, p.stat().st_mtime_ns)
                     for p in config.iterdir() if p.is_file()}
    spec = importlib.util.spec_from_file_location('synthetic_policy_probe', TOOL)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    calls = []

    def forbidden_admin(*args):
        """Record and fail any admin call that should have been blocked by identity checks."""
        calls.append(args)
        raise AssertionError('admin must not be called')

    monkeypatch.setattr(tool, 'admin', forbidden_admin)
    assert tool.main([operation, '--state-dir', str(pilot.state),
                      '--private-config', str(private), '--app-root', str(ROOT)]) == 2
    assert json.loads(capsys.readouterr().out) == {'state': 'blocked', 'code': 'STATE_CONFIG_UNBOUND'}
    assert calls == []
    # Also exercise the real CLI/admin boundary from the review probe.
    assert cli(pilot, operation, private=private) == (2, {'state': 'blocked', 'code': 'STATE_CONFIG_UNBOUND'})
    assert before_entries == {p.relative_to(pilot.state) for p in pilot.state.rglob('*')}
    assert before == {p.relative_to(pilot.state): p.read_bytes()
                      for p in pilot.state.rglob('*') if p.is_file()}
    assert before_config == {(p.name, p.stat().st_size, p.stat().st_mtime_ns)
                             for p in config.iterdir() if p.is_file()}


@pytest.mark.parametrize('explicit_root', [True, False])
def test_relocated_cli_imports_from_app_root(pilot, tmp_path, explicit_root):
    """A relocated CLI must need an explicit app root and fail safely without one."""
    import os
    import shutil
    from app.models import engine
    engine.dispose()
    relocated = tmp_path / 'standalone/deploy/synthetic_push_policy.py'
    relocated.parent.mkdir(parents=True)
    shutil.copyfile(TOOL, relocated)
    # Remove inherited imports so only the explicit deployed app root can resolve the app.
    env = {k: v for k, v in os.environ.items() if k != 'PYTHONPATH'}
    args = [sys.executable, str(relocated), 'install', '--state-dir', str(pilot.state),
            '--private-config', str(pilot.private_config)]
    if explicit_root:
        args += ['--app-root', str(ROOT)]
    result = subprocess.run(args, cwd=tmp_path, env=env, capture_output=True,
                            text=True, timeout=180)
    assert result.stderr == ''
    report = json.loads(result.stdout)
    if explicit_root:
        assert result.returncode == 0 and report['state'] == 'installed'
        assert cli(pilot, 'remove')[0] == 0
    else:
        assert result.returncode == 2
        assert report == {'state': 'blocked', 'code': 'APP_IMPORT_FAILED'}
        assert not (pilot.state / 'config/owner-push-policy.json').exists()
