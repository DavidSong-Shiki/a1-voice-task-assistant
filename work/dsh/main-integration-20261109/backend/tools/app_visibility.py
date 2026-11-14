"""Read or reconcile the DingTalk micro-app workspace visibility.

check is read-only and prints counts only (never native userids). apply performs
the bounded owner-preserving update and is explicitly confirmed with --apply.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]


def main():
    parser = argparse.ArgumentParser(
        description='Check or reconcile owner + active 负责人 micro-app visibility')
    parser.add_argument('operation', choices=['check', 'apply'], nargs='?', default='check')
    for field in ('state-dir', 'private-config', 'organization-id', 'owner-scope-sha256'):
        parser.add_argument('--' + field, required=True)
    parser.add_argument('--apply', action='store_true',
                        help='confirm the write; required for the apply operation')
    args = parser.parse_args()
    if args.operation == 'apply' and not args.apply:
        print(json.dumps({'state': 'blocked', 'code': 'APPLY_CONFIRMATION_REQUIRED',
                          'secrets_included': False, 'employee_data_dumped': False}))
        return 2
    try:
        from directory_admin import configure
        cfg = configure(args)
        from app import app_visibility
        from app.models import Session
        with Session() as db:
            if args.operation == 'check':
                result = app_visibility.status(db, cfg)
            else:
                result = app_visibility.apply(db, cfg)
        aligned = bool(result.get('aligned'))
        print(json.dumps({'operation': args.operation, 'aligned': aligned,
                          'result': result, 'secrets_included': False,
                          'employee_data_dumped': False}, ensure_ascii=False))
        return 0 if aligned else 1
    except BaseException as error:
        code = error.code if getattr(error, 'code', None) else 'VISIBILITY_OPERATION_REJECTED'
        print(json.dumps({'state': 'blocked', 'code': code,
                          'secrets_included': False,
                          'employee_data_dumped': False}, ensure_ascii=False))
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
