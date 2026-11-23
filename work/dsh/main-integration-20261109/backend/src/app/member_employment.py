"""Explicit member employment, independent of directory availability and policy."""
from datetime import datetime, timezone
from sqlalchemy import select
from app import demo_mvp as m
from app.models import Record
from app.service import unpack

KIND = 'admin_member_employment'


def directory_id(identifier):
    """Resolve existing workbench actor aliases to the member-policy identity."""
    if isinstance(identifier, str) and identifier.startswith('pilot-delegate-'):
        from app.delegate_grant import employee_for_actor
        return employee_for_actor(identifier)
    if identifier == 'pilot-owner':
        from app import admin_center as a
        return a._owner_id(a._cfg_scope()[0])
    return identifier


def employment_row(db, member_id):
    member_id = directory_id(member_id)
    return db.scalar(select(Record).where(
        Record.organization_id == m.ORG, Record.kind == KIND, Record.dedup == member_id))


def blocked(db, member_id):
    row = employment_row(db, member_id)
    return row is not None and unpack(row).get('status') != 'active'


def view(db, candidate):
    from app import admin_center as a
    from app.member_departure import cases, custodian
    row = employment_row(db, candidate['id'])
    value = unpack(row) if row else {}
    status = value.get('status', 'active')
    if status == 'departed' and candidate['availability'] == 'present':
        status = 'return_pending'
    missing = candidate.get('missing_since') or value.get('missing_since')
    at = a._parse(missing)
    days = max(0, (datetime.now(timezone.utc) - at).days) if at else None
    absent = candidate['availability'] != 'present'
    return {'status': status, 'version': row.version if row else 0,
            'episode_id': value.get('episode_id'), 'confirmed_at': value.get('confirmed_at'),
            'confirmed_by_name': (value.get('confirmed_by') or {}).get('name'),
            'missing_since': missing, 'absent_days': days if absent else None,
            'departure_suggested': status == 'active' and absent and days is not None and days >= 7,
            'pending_cases': sum(unpack(case)['status'] == 'pending'
                                 for case in cases(db, value.get('episode_id'))),
            'custodian': custodian(db, candidate['id'], value.get('episode_id'))}
