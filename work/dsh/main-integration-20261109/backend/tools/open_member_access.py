#!/usr/bin/env python3
"""Open personal workbench access to the company directory (Item 17).
Dry run by default; --apply sets admin_settings.require_approval to False.
Present, non-synthetic directory members default to enabled unless explicit policy stops them.
Only settings are written; member policy and owner/delegate grants remain unchanged.
The owner cannot be stopped. Print counts only, never member names or identifiers."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def configure(state_dir: Path, private_config: Path) -> None:
    # docker exec inherits the container's configured env, not the variables
    # personal_runner sets inside PID 1, so this operator command must install
    # the same complete runtime env itself (TRIAL_INSTANCE_ID and origins are
    # required by app.config). Reuse directory_admin's validated setup path.
    """Install the validated owner-bound environment used by directory maintenance."""
    sys.path[:0] = [str(ROOT), str(ROOT / 'src')]
    from tools.state_cli import safe_path, validate_state
    from app.personal_policy import active, scope_hash
    from directory_admin import configure as configure_directory
    state, _ = validate_state(state_dir)
    private = safe_path(private_config)
    cfg, _ = active(state, private)
    configure_directory(argparse.Namespace(
        state_dir=state, private_config=private,
        organization_id=cfg['organization_id'],
        owner_scope_sha256=scope_hash(cfg),
    ))


def counts(db, cfg) -> dict:
    """Return aggregate directory login and approval-setting counts without member identifiers."""
    from app import admin_center
    candidates = admin_center._candidates(db, cfg)
    views = admin_center._member_views(db, cfg, candidates)
    present = [item for item in views
               if item.get('availability') == 'present' and not item.get('synthetic')]
    return {
        'directory_members': len(views),
        'present_members': len(present),
        'login_enabled': sum(item.get('login_enabled') is True for item in views),
        'login_disabled_present': sum(item.get('login_enabled') is not True for item in present),
        'settings_version': admin_center._settings(db)['version'],
        'require_approval': admin_center._settings(db)['require_approval'],
    }


def main(argv=None) -> int:
    """Preview or disable approval while preserving other settings and recording an audit."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state-dir', required=True, type=Path)
    parser.add_argument('--private-config', required=True, type=Path)
    parser.add_argument('--apply', action='store_true',
                        help='write the settings record (default: dry run)')
    args = parser.parse_args(argv)
    if not args.state_dir.is_dir() or not args.private_config.is_file():
        parser.error('state dir or private config not found')
    configure(args.state_dir.resolve(), args.private_config.resolve())
    sys.path[:0] = [str(ROOT), str(ROOT / 'src')]

    from sqlalchemy import text
    from app import admin_center
    from app import demo_mvp as m
    from app.models import Record, Session, now
    from app.personal_auth import policy, user

    with Session() as db:
        cfg, _ = policy()
        before = counts(db, cfg)
        result = {'apply': bool(args.apply), 'changed': False, **before}
        if not args.apply or before['require_approval'] is False:
            result['state'] = 'already_open' if before['require_approval'] is False else 'dry_run'
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            return 0
        # Reload settings under the write lock so the update preserves their current values.
        db.execute(text('BEGIN IMMEDIATE'))
        row = admin_center._settings_row(db)
        current = admin_center._settings(db)
        if row is None:
            # No stored settings: the default is already open. Nothing to flip.
            db.rollback()
            result['state'] = 'already_open'
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            return 0
        value = {
            'require_approval': False,
            'new_member_role': current['new_member_role'],
            'new_member_view_scope': current['new_member_view_scope'],
            'new_member_dispatch_scope': current['new_member_dispatch_scope'],
            'note': current['note'],
            'approval_baseline_at': current['approval_baseline_at'],
            'auto_archive_days': current['auto_archive_days'],
            'auto_archive_effective_at': current['auto_archive_effective_at'],
            'updated_at': now(), 'updated_by': m.actor(user(cfg, db)),
            'organization_id': cfg['organization_id'],
            'owner_scope_sha256': admin_center._cfg_scope()[2],
        }
        m._cas(db, row, row.version, value)
        admin_center._scope_cache_clear(db)
        admin_center._audit(db, user(cfg, db), 'member_access_opened',
                            '开通企业通讯录成员工作台登录', None,
                            {'require_approval': False,
                             'present_members': before['present_members'],
                             'login_enabled_before': before['login_enabled']})
        db.commit()
        after = counts(db, cfg)
        result.update(after, changed=True, state='opened')
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0


if __name__ == '__main__':
    raise SystemExit(main())
