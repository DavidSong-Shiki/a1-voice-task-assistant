"""Operate singleton owner-bound leader grant records through an explicit maintenance CLI.
Reuse directory_admin setup and the application authorization-commit gate.
Slots retain their identity and writes require a reviewed expected version."""
import argparse
import json
import re

from directory_admin import configure


def main():
    """Inspect, grant or revoke a fixed leader slot under scope and expected-version checks."""
    parser = argparse.ArgumentParser()
    parser.add_argument('operation', choices=['status', 'grant', 'revoke'])
    for field in ('state-dir', 'private-config', 'organization-id', 'owner-scope-sha256'):
        parser.add_argument('--' + field, required=True)
    parser.add_argument('--expected-version', type=int)
    parser.add_argument('--review-ref')
    parser.add_argument('--employee-id')
    parser.add_argument('--slot',type=int,choices=(1,2),default=1)
    args = parser.parse_args()
    cfg = configure(args)
    from sqlalchemy import text
    from app import demo_mvp as m
    from app.delegate_grant import actor_for_employee, key, lookup
    from app.models import Session
    from app.personal_auth import policy
    from app.personal_policy import authorization_commit, scope_hash
    _, expected = policy()
    with Session() as db:
        if args.operation != 'status':
            db.execute(text('BEGIN IMMEDIATE'))
        row = lookup(db, cfg, args.slot)
        value = m.unpack(row) if row else {}
        version = row.version if row else 0
        if args.operation != 'status':
            # Require both review evidence and a current version so stale approvals cannot change grants.
            if args.expected_version != version or not re.fullmatch(r'[A-Za-z0-9._:-]{1,100}', args.review_ref or ''):
                raise SystemExit('GRANT_REVIEW_OR_VERSION_REQUIRED')
            if args.operation == 'grant':
                from app.enterprise_directory import assignment_member, stable_id
                employee_id = args.employee_id or ''
                owner = stable_id('user', cfg['organization_id'], cfg['owner_user_id'])
                if not re.fullmatch(r'dt-user-[a-f0-9]{64}', employee_id) or employee_id == owner or value.get('enabled'):
                    raise SystemExit('GRANT_IDENTITY_INVALID_OR_ALREADY_ENABLED')
                person = assignment_member(db, employee_id)
                if person['identity_evidence'] != 'dingtalk_readonly':
                    raise SystemExit('GRANT_REAL_DIRECTORY_REQUIRED')
                actor=actor_for_employee(employee_id)
                other=lookup(db,cfg,3-args.slot)
                if other and m.unpack(other)['actor_id']==actor:
                    raise SystemExit('GRANT_IDENTITY_ALREADY_REGISTERED')
                if row and value['actor_id']!=actor:
                    raise SystemExit('GRANT_SLOT_IDENTITY_FIXED')
                value = {'enabled': True, 'actor_id': actor, 'name': person['name']}
            elif not value.get('enabled'):
                raise SystemExit('GRANT_NOT_ENABLED')
            else:
                value['enabled'] = False
            value['review_ref'] = args.review_ref
            # Recheck authorization under the commit gate to catch configuration changes during the operation.
            with authorization_commit(m.settings.state_dir):
                fresh, control = policy()
                if control != expected or scope_hash(fresh) != scope_hash(cfg):
                    raise SystemExit('GRANT_SCOPE_CHANGED')
                if row:
                    m._cas(db, row, version, value)
                else:
                    row = m._new(db, 'personal_leader_grant', value, key(cfg,args.slot))
                m._audit(db, 'personal_leader_' + args.operation, {'id': 'pilot-owner', 'name': 'owner'}, row.id,
                         {'grant_version': row.version, 'actor_id': value['actor_id'], 'review_ref': args.review_ref})
                db.commit()
            version = row.version
        print(json.dumps({'enabled': value.get('enabled', False), 'version': version}))


if __name__ == '__main__':
    main()
