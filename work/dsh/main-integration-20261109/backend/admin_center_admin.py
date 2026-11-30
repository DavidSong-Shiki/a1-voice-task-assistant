"""Grant or disable installation-owner access to the admin center.
This explicit CLI validates personal state and scope before writing an audited grant.
It provides no HTTP service or daemon and never prints secrets."""
import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]


def configure(args):
    """Validate state and owner binding, install the runtime environment and return scope metadata."""
    from tools.state_cli import validate_state, safe_path, validate_db
    from app.personal_policy import active, scope_hash
    from app.personal_backup import personal_scope
    state, manifest = validate_state(args.state_dir)
    private = safe_path(args.private_config)
    cfg, policy = active(state, private)
    # Bind this maintenance process to the same installation before importing database models.
    if policy['instance_id'] != manifest['instance_id']:
        raise ValueError('INSTANCE_MISMATCH')
    if private.is_relative_to(state) or safe_path(cfg['app_secret_file']).is_relative_to(state):
        raise ValueError('PRIVATE_CONFIG_LOCATION_REJECTED')
    if cfg['organization_id'] != args.organization_id and args.organization_id:
        raise ValueError('ORGANIZATION_MISMATCH')
    if args.owner_scope_sha256 and scope_hash(cfg) != args.owner_scope_sha256:
        raise ValueError('OWNER_SCOPE_MISMATCH')
    with personal_scope(private):
        validate_db(state / 'data/trial.sqlite3', instance_id=manifest['instance_id'])
    # Prevent inherited runtime or proxy settings from redirecting this explicit operation.
    for key in list(os.environ):
        if key.startswith(('A1_', 'TRIAL_', 'DWS_', 'DEEPSEEK_', 'PILOT_')) or key.upper() in (
                'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'PYTHONPATH', 'PYTHONHOME'):
            os.environ.pop(key, None)
    os.environ.update(A1_RUNTIME_MODE='personal_pilot', PILOT_PRIVATE_CONFIG=str(private),
                      TRIAL_STATE_DIR=str(state), TRIAL_DATABASE_PATH=str(state / 'data/trial.sqlite3'),
                      TRIAL_INSTANCE_ID=manifest['instance_id'],
                      TRIAL_ALLOWED_ORIGINS=cfg['public_origin'], TRIAL_SECURE_COOKIES='true')
    return cfg, manifest, scope_hash(cfg)


def main():
    """Report or update the owner admin grant with an audit record and a safe JSON result."""
    parser = argparse.ArgumentParser(description='One explicit admin-center access grant; never schedules work')
    parser.add_argument('operation', choices=['status', 'enable', 'disable', 'scope'])
    parser.add_argument('--state-dir', required=True)
    parser.add_argument('--private-config', required=True)
    parser.add_argument('--organization-id')
    parser.add_argument('--owner-scope-sha256')
    parser.add_argument('--reference')
    args = parser.parse_args()
    try:
        cfg, manifest, scope = configure(args)
        if args.operation == 'scope':
            print(json.dumps({'owner_scope_sha256': scope,
                              'secrets_included': False}, ensure_ascii=False))
            return 0
        from sqlalchemy import select, text
        from app.models import Session, Record, now
        from app.service import unpack
        from app.demo_mvp import ORG, canonical
        kind = 'admin_access'
        with Session() as db:
            # Serialize grant revisions and their audit records in the same write transaction.
            db.execute(text('BEGIN IMMEDIATE'))
            row = db.scalar(select(Record).where(
                Record.organization_id == ORG, Record.kind == kind, Record.dedup == 'grant'))
            if args.operation == 'status':
                if row is None:
                    print(json.dumps({'state': 'not_enabled', 'enabled': False, 'secrets_included': False}))
                    return 0
                value = unpack(row)
                print(json.dumps({
                    'state': 'enabled' if value.get('enabled') is True else 'disabled',
                    'enabled': value.get('enabled') is True,
                    'actor_id': value.get('actor_id'),
                    'revision': value.get('revision'),
                    'enabled_at': value.get('enabled_at'),
                    'secrets_included': False,
                }, ensure_ascii=False))
                return 0
            if args.operation in ('enable', 'disable') and not args.reference:
                raise ValueError('REFERENCE_REQUIRED')
            enabled = args.operation == 'enable'
            old = unpack(row) if row else None
            value = {
                'enabled': enabled, 'organization_id': cfg['organization_id'],
                'owner_scope_sha256': scope, 'actor_id': 'pilot-owner',
                'instance_id': manifest['instance_id'],
                'reference': args.reference or (old or {}).get('reference'),
                'revision': (old or {}).get('revision', 0) + 1,
                'enabled_at': now() if enabled else (old or {}).get('enabled_at'),
                'disabled_at': None if enabled else now(),
                'updated_at': now(),
                'enabled_by': 'operator-cli',
                'history': (*((old or {}).get('history') or []), {
                    'revision': (old or {}).get('revision', 0),
                    'enabled': (old or {}).get('enabled'),
                    'reference': (old or {}).get('reference'),
                    'replaced_at': now(),
                }) if old else [],
            }
            if row is not None:
                row.data = canonical(value)
                row.version += 1
                grant_id = row.id
            else:
                created = Record(organization_id=ORG, kind=kind, dedup='grant',
                                 data=canonical(value), version=1, created_at=now())
                db.add(created)
                db.flush()
                grant_id = created.id
            db.add(Record(organization_id=ORG, kind='audit', data=canonical({
                'event': 'admin_access_enabled' if enabled else 'admin_access_disabled',
                'actor': {'id': 'operator-cli', 'name': '运维命令'},
                'resource_id': grant_id,
                'details': {'revision': value['revision'], 'reference': value['reference'],
                            'organization_id': cfg['organization_id']},
                'organization_id': cfg['organization_id'], 'owner_scope_sha256': scope,
                'source_kind': 'demo_mvp', 'synthetic': True,
            }), dedup=None, created_at=now()))
            db.commit()
            print(json.dumps({'state': 'enabled' if enabled else 'disabled',
                              'revision': value['revision'],
                              'secrets_included': False}, ensure_ascii=False))
            return 0
    except BaseException as error:
        if isinstance(error, KeyboardInterrupt):
            code = 'ADMIN_GRANT_INTERRUPTED'
        else:
            code = str(error) if isinstance(error, ValueError) else 'ADMIN_GRANT_REJECTED'
        print(json.dumps({'state': 'blocked', 'code': code, 'secrets_included': False}))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
