"""Install or remove an offline synthetic-only standing owner push policy.
Call fixed owner_push_admin operations after binding configuration to state.
Reject real organizations and restore-drill paths; never relay child output."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]

AUTHORIZATION_REF = 'synthetic:owner-daily'


def admin(operation, args, cfg):
    """Only fixed offline admin operations; never relay child output."""
    from app.personal_policy import scope_hash

    try:
        result = subprocess.run(
            [sys.executable, str(args.app_root / 'owner_push_admin.py'), operation,
             '--state-dir', str(args.state_dir),
             '--private-config', str(args.private_config),
             '--organization-id', cfg['organization_id'],
             '--owner-scope-sha256', scope_hash(cfg)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60,
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def operate(args):
    """Bind synthetic configuration to state before installing or removing an owned daily policy."""
    from app.personal_policy import configuration, decode, private_bytes, scope_hash
    from app import platform_fs as pfs

    # Read-only gates precede every state write or admin subprocess.
    try:
        cfg, digest = configuration(args.private_config)
    except Exception:
        return {'state': 'blocked', 'code': 'STATE_CONFIG_UNBOUND'}, 2
    organization = cfg.get('organization_id') if isinstance(cfg, dict) else None
    if (not isinstance(organization, str)
            or not re.match(r'^(SYNTHETIC|TEST)-', organization)
            or 'restore-drill' in str(args.state_dir).casefold()
            or 'restore-drill' in str(args.state_dir.resolve()).casefold()):
        return {'state': 'blocked', 'code': 'SYNTHETIC_ONLY'}, 2
    if any(p.is_symlink() for p in (args.state_dir, *args.state_dir.parents)):
        return {'state': 'blocked', 'code': 'UNSAFE_STATE_PATH'}, 2
    path = args.state_dir / 'config' / 'owner-push-policy.json'
    if path.parent.is_symlink():
        return {'state': 'blocked', 'code': 'UNSAFE_STATE_PATH'}, 2

    try:
        state = decode(private_bytes(args.state_dir / 'state.json'))
        ctl = decode(private_bytes(path.parent / 'personal-policy.json'))
        if (ctl['configuration_sha256'] != digest
                or ctl['owner_scope_sha256'] != scope_hash(cfg)
                or not state['instance_id']
                or ctl['instance_id'] != state['instance_id']):
            return {'state': 'blocked', 'code': 'STATE_CONFIG_UNBOUND'}, 2
    except Exception:
        return {'state': 'blocked', 'code': 'STATE_CONFIG_UNBOUND'}, 2

    if args.operation == 'remove':
        # Check ownership before touching even the daily-control record.
        if path.exists() or path.is_symlink():
            policy = decode(private_bytes(path))
            if not isinstance(policy, dict) or policy.get('authorization_ref') != AUTHORIZATION_REF:
                return {'state': 'blocked', 'code': 'NOT_OURS'}, 2
        disabled = admin('daily-disable', args, cfg)
        path.unlink(missing_ok=True)
        return ({'state': 'removed' if disabled else 'blocked',
                 'code': None if disabled else 'DAILY_DISABLE_FAILED',
                 'policy_removed': True, 'daily_disabled': disabled}, 0 if disabled else 2)

    if path.exists() or path.is_symlink():
        return {'state': 'blocked', 'code': 'POLICY_EXISTS'}, 2
    policy = {
        'version': 3, 'mode': 'owner_daily', 'enabled': True, 'worker_enabled': True,
        'authorization_id': str(uuid4()), 'owner_scope_sha256': scope_hash(cfg),
        'authorization_generation': ctl['generation'],
        'authorization_configuration_sha256': ctl['configuration_sha256'],
        'agent_id': 123, 'agent_binding_ref': 'synthetic:same-app',
        'authorization_ref': AUTHORIZATION_REF,
        # Place the synthetic authorization just before creation so immediate fixture events are eligible.
        'authorized_after': (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
        'expires_at': None,
        'allowed_events': ['assignment', 'instruction', 'returned', 'accepted', 'submitted', 'progress'],
        'daily_total_limit': 10, 'daily_role_limits': {'employee': 5, 'leader': 5},
        'min_interval_seconds': 30, 'max_event_age_seconds': 120,
    }
    # Exclusive creation prevents a second installer overwriting an existing policy.
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | pfs.NOFOLLOW, 0o600)
    except FileExistsError:
        return {'state': 'blocked', 'code': 'POLICY_EXISTS'}, 2
    stage = 'POLICY_WRITE_FAILED'
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(policy, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        for operation, stage in (('approve-daily', 'APPROVE_DAILY_FAILED'),
                                 ('daily-enable', 'DAILY_ENABLE_FAILED')):
            if not admin(operation, args, cfg):
                raise RuntimeError(stage)
    except Exception:
        disabled = admin('daily-disable', args, cfg)
        path.unlink(missing_ok=True)
        return {'state': 'blocked', 'code': stage, 'policy_removed': True,
                'daily_disabled': disabled}, 2
    return {'state': 'installed', 'mode': 'owner_daily', 'daily_enabled': True}, 0


def main(argv=None):
    """Resolve explicit paths, load the selected application and print a sanitized operation result."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('install', 'remove'))
    parser.add_argument('--state-dir', required=True, type=Path)
    parser.add_argument('--private-config', required=True, type=Path)
    parser.add_argument('--app-root', type=Path, default=ROOT)
    args = parser.parse_args(argv)
    args.state_dir = args.state_dir.absolute()
    args.private_config = args.private_config.absolute()
    args.app_root = args.app_root.absolute()
    sys.path.insert(0, str(args.app_root / 'src'))
    try:
        from app.personal_policy import configuration, decode, private_bytes, scope_hash
        from app import platform_fs
    except ImportError:
        print(json.dumps({'state': 'blocked', 'code': 'APP_IMPORT_FAILED'}))
        return 2
    try:
        result, code = operate(args)
    except Exception:
        result, code = {'state': 'blocked', 'code': 'SYNTHETIC_POLICY_REJECTED'}, 2
    print(json.dumps(result, ensure_ascii=False))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
