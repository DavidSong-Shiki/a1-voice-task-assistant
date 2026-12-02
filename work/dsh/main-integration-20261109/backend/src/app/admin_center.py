"""Server-authoritative admin center for the single-owner personal installation.
Registered by the personal app; supplies admin routes and business permission gates.
The browser is never trusted for identity, scope, or eligibility: owner sessions
are re-checked against a durable admin grant, record queries are organization-bound,
and member/file/task actions are validated in the transaction that commits them."""
import csv
import hashlib
import io
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import Depends, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import Field
from sqlalchemy import select, text

from app import app_visibility
from app import demo_mvp as m
from app import task_index, task_trend
from app import member_employment
from app.models import Record, Session, now
from app.service import unpack

TZ = ZoneInfo('Asia/Shanghai')
ORG = m.ORG
SOURCE = 'admin_center'
ACCESS = 'admin_access'
POLICY = 'admin_member_policy'
SETTINGS = 'admin_settings'
AUDIT = 'admin_audit'
OBSERVATION = 'admin_recording_observation'

STATUS_LABELS = {
    'open': '待处理', 'in_progress': '进行中', 'returned': '待补全',
    'awaiting_acceptance': '待验收', 'completed': '已完成', 'cancelled': '已取消',
}
TERMINAL_RECORDING = {'cancelled', 'blocked', 'succeeded', 'needs_attention', 'failed', 'unknown'}
DEFAULT_POLICY = {
    'enabled': True, 'role': 'employee', 'view_scope': 'self',
    'dispatch_scope': 'assigned', 'note': None,
}
MESSAGES = {
    'ADMIN_MODE_REQUIRED': '管理中心只在内测模式可用。',
    'ADMIN_NOT_ENABLED': '管理中心尚未启用。',
    'ADMIN_FORBIDDEN': '当前账号没有管理中心权限。',
    'ADMIN_OWNER_READ_ONLY': '所有者账号不能在此停用或降级。',
    'ADMIN_DELEGATE_READ_ONLY': '负责人权限由“撤销负责人权限”管理，不能在此修改成员设置。',
    'ADMIN_DELEGATE_NOT_FOUND': '该成员当前不是已授权的负责人。',
    'ADMIN_DELEGATE_SCOPE_CHANGED': '授权范围已变化，请刷新后重试。',
    'ADMIN_DELEGATE_SLOTS_FULL': '负责人席位已满（2/2），且与原成员绑定；当前版本不支持改授其他成员。',
    'ADMIN_DELEGATE_REAL_DIRECTORY_REQUIRED': '负责人授权仅支持企业钉钉通讯录中在职的真实成员，模拟账号不能授权。',
    'ADMIN_DELEGATE_DIRECTORY_UNAVAILABLE': '企业通讯录暂时不可用，请稍后重试。',
    'ADMIN_DELEGATE_IDENTITY_DUPLICATE': '该成员已占用另一个负责人席位，请先修复授权数据。',
    'AUTHORIZATION_COMMIT_BUSY': '授权操作正在进行，请稍后重试。',
    'ADMIN_MEMBER_UNKNOWN': '成员不在当前企业目录中。',
    'ADMIN_MEMBER_HAS_OPEN_TASKS': '该成员还有未完成任务，请先选择保留或交接。',
    'ADMIN_MEMBER_NOT_ASSIGNABLE': '该成员已停用、只读或不可下派。',
    'ADMIN_MEMBER_TARGET_INVALID': '交接目标不可用或与原成员相同。',
    'ADMIN_VERSION_CONFLICT': '记录已更新，请刷新后重试。',
    'ADMIN_STORAGE_CHANGED': '文件状态已变化，请刷新后重试。',
    'ADMIN_CLEANUP_NOT_ALLOWED': '所选文件不在可清理范围。',
    'ADMIN_EXPORT_TOO_LARGE': '导出范围过大，请缩小筛选条件。',
    'ADMIN_INVALID_FILTER': '筛选条件不正确。',
    'ADMIN_SCOPE_MISMATCH': '企业范围不一致，已拒绝访问。',
    'DINGTALK_VISIBILITY_NOT_CONFIGURED': '钉钉微应用可见范围尚未配置，无法同步。',
    'DINGTALK_VISIBILITY_SYNC_FAILED': '钉钉工作台可见范围同步失败，请稍后重试。',
    'DINGTALK_VISIBILITY_BUSY': '可见范围同步正在进行，请稍后重试。',
    'DINGTALK_VISIBILITY_UNSAFE': '可见范围数据不安全，已停止同步。',
    'DINGTALK_VISIBILITY_SYNC_PENDING': '钉钉工作台可见范围待同步，请点击“重试同步”。',
}


class Problem(Exception):
    """Carry a public admin error code, status, message, and optional details."""
    def __init__(self, code, status=400, details=None, message=None):
        """Store the error metadata and select its default public message."""
        self.code = code
        self.status = status
        self.details = details
        self.message = message or MESSAGES.get(code, code)


def _problem(code, status=400, details=None, message=None):
    """Raise a structured admin error for the registered exception handler."""
    raise Problem(code, status, details, message)


def _truth(value):
    """Return whether a value is the boolean True rather than merely truthy."""
    return value is True


def _record(db, kind, data, dedup=None):
    """Add and flush an organization-bound record without committing the transaction."""
    row = Record(organization_id=ORG, kind=kind, dedup=dedup,
                 data=m.canonical(data), version=1, created_at=now())
    db.add(row)
    db.flush()
    return row


def _audit(db, user, action, summary, target_id=None, details=None):
    """Append an admin audit entry bound to the current owner and organization scope."""
    cfg, _, scope = _cfg_scope()
    _record(db, AUDIT, {
        'action': action, 'actor': m.actor(user), 'target_id': target_id,
        'summary': summary, 'details': details or {}, 'at': now(),
        'organization_id': cfg['organization_id'], 'owner_scope_sha256': scope,
    })


def _cfg_scope():
    """Read personal authorization configuration and return its owner-scope hash."""
    from app.personal_auth import policy
    from app.personal_policy import scope_hash
    cfg, ctl = policy()
    return cfg, ctl, scope_hash(cfg)


def _grant(db):
    """Load the current organization admin-access grant row."""
    return db.scalar(select(Record).where(
        Record.organization_id == ORG, Record.kind == ACCESS, Record.dedup == 'grant'))


def _admin_check(db, user):
    """Require an unscoped owner leader session and a matching enabled durable admin grant."""
    if m.settings.mode != 'personal_pilot':
        _problem('ADMIN_MODE_REQUIRED', 403)
    if user.get('access_scope') or user.get('id') != 'pilot-owner' or user.get('role') != 'leader':
        _problem('ADMIN_FORBIDDEN', 403)
    cfg, ctl, scope = _cfg_scope()
    row = _grant(db)
    if row is None:
        _problem('ADMIN_NOT_ENABLED', 403)
    value = unpack(row)
    # A grant from another owner, instance, or organization must never authorize this session.
    if (value.get('enabled') is not True
            or value.get('organization_id') != cfg['organization_id']
            or value.get('owner_scope_sha256') != scope
            or value.get('actor_id') != user['id']
            or value.get('instance_id') != m.settings.instance_id):
        _problem('ADMIN_FORBIDDEN', 403)
    return cfg, ctl, scope, value


def _admin(db, user):
    """Validate administrator access and remove the session pair restriction for admin queries."""
    result = _admin_check(db, user)
    # Admin composition is not limited to the two-person counterpart pair; the
    # session-level pair restriction must not hide company members from admins.
    db.info.pop('delegate_assignee', None)
    return result


def can_open_admin(db, user):
    """Read-only mirror of the admin authorization for the session payload.

    Never raises and never writes: a normal valid session must keep 200 with
    false instead of turning into 403 or creating an access/policy record.
    """
    if type(user) is not dict:
        return False
    try:
        _admin_check(db, user)
    except Exception:
        return False
    return True


def _parse(value):
    """Parse an ISO timestamp only when it contains timezone information."""
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed if parsed.tzinfo else None
    except (TypeError, ValueError):
        return None


def _day(value):
    """Return a timestamp day in Asia/Shanghai, or None when parsing fails."""
    parsed = _parse(value)
    return parsed.astimezone(TZ).date().isoformat() if parsed else None


def _now_day():
    """Return the current Shanghai calendar date."""
    return datetime.now(timezone.utc).astimezone(TZ).date()


def _completion_at(kind, value):
    """Completion time: the recorded field, else the same source the backfill verifies.

    Execution tasks complete at their last accepted review; task_request records
    complete at reply.submitted_at. Never inferred from created_at or unrelated fields.
    """
    stored = _parse(value.get('completed_at'))
    if stored is not None:
        return stored
    if kind == 'task':
        accepted = [item for item in value.get('reviews') or []
                    if isinstance(item, dict) and item.get('decision') == 'accept']
        return _parse(accepted[-1].get('updated_at')) if accepted else None
    reply = value.get('reply') or {}
    return _parse(reply.get('submitted_at')) if isinstance(reply, dict) else None


def _owner_id(cfg):
    """Derive the directory-stable identifier of the configured owner."""
    from app.enterprise_directory import stable_id
    return stable_id('user', cfg['organization_id'], cfg['owner_user_id'])


def _scope_cache_clear(db):
    """Invalidate session-local effective member policy caches after a policy change."""
    db.info.pop('admin_policy_cache', None)
    db.info.pop('admin_policy_defaults', None)


# ---------------------------------------------------------------- member policy

def _policy_row(db, member_id):
    """Load an explicit member policy within the application organization."""
    return db.scalar(select(Record).where(
        Record.organization_id == ORG, Record.kind == POLICY, Record.dedup == member_id))


def _policy_defaults(db):
    """Effective policy for a member with no explicit admin_member_policy row.

    The approval switch and the new-member role/scope are applied here, in the
    business gate itself, so they work without an administrator opening the
    overview or members page first. Owner and delegate slots keep their own
    command paths and never inherit these defaults.
    """
    # Cache only in this DB session; policy writes explicitly invalidate these defaults.
    cached = db.info.get('admin_policy_defaults')
    if cached is not None:
        return cached
    settings = _settings(db)
    try:
        cfg, _, _ = _cfg_scope()
    except Exception:
        cfg = None
    owner = _owner_id(cfg) if cfg is not None else None
    delegates = _delegate_ids(db, cfg) if cfg is not None else frozenset()
    approval = settings['require_approval']
    result = {
        'owner': owner, 'delegates': delegates,
        'policy': {
            'enabled': not approval,
            'role': settings['new_member_role'],
            'view_scope': settings['new_member_view_scope'],
            'dispatch_scope': settings['new_member_dispatch_scope'],
            'note': '待管理员开通' if approval else None,
            'version': 0, 'source': 'settings',
            'origin': 'approval_required' if approval else 'settings_default',
            'invalid': False,
        },
    }
    db.info['admin_policy_defaults'] = result
    return result


def _policy_from_row(defaults, member_id, row):
    """Combine identity defaults and explicit member policy, failing closed on invalid data."""
    if member_id == defaults['owner']:
        # The owner can never be stopped, even by a stray policy row.
        return {**DEFAULT_POLICY, 'version': 0, 'source': 'identity',
                'origin': 'owner', 'invalid': False}
    if row is None:
        if member_id in defaults['delegates']:
            return {**DEFAULT_POLICY, 'version': 0, 'source': 'identity',
                    'origin': 'delegate', 'invalid': False}
        return dict(defaults['policy'])
    value = unpack(row)
    valid = (type(value.get('enabled')) is bool
             and value.get('role') in ('employee', 'viewer')
             and value.get('view_scope') == 'self'
             and value.get('dispatch_scope') in ('assigned', 'none'))
    if not valid:
        # Fail closed: a corrupted policy must never silently re-enable.
        return {'enabled': False, 'role': 'viewer', 'view_scope': 'self',
                'dispatch_scope': 'none', 'note': None, 'version': row.version,
                'source': 'invalid', 'origin': None, 'invalid': True}
    return {'enabled': value['enabled'], 'role': value['role'],
            'view_scope': value['view_scope'],
            'dispatch_scope': value['dispatch_scope'],
            'note': value.get('note'), 'origin': value.get('origin'),
            'version': row.version,
            'source': 'policy', 'invalid': False}

def _policy(db, member_id):
    """Return the cached effective policy for one member, loading it on first access."""
    cache = db.info.setdefault('admin_policy_cache', {})
    if member_id in cache:
        return cache[member_id]
    defaults = _policy_defaults(db)
    row = None if member_id == defaults['owner'] else _policy_row(db, member_id)
    result = _policy_from_row(defaults, member_id, row)
    cache[member_id] = result
    return result


def assignable(db, member_id):
    """Business-side gate: may this member receive a new assignment?"""
    policy = _policy(db, member_id)
    return (not member_employment.blocked(db, member_id)
            and policy['enabled'] and policy['role'] == 'employee'
            and policy['dispatch_scope'] == 'assigned' and not policy['invalid'])


def assignable_map(db, member_ids):
    """Batch form of assignable(): one policy query for a directory page."""
    ids = [member_id for member_id in member_ids if isinstance(member_id, str)]
    if not ids:
        return {}
    defaults = _policy_defaults(db)
    rows = {row.dedup: row for row in db.scalars(select(Record).where(
        Record.organization_id == ORG, Record.kind == POLICY,
        Record.dedup.in_(ids))).all()}
    departed = {row.dedup for row in db.scalars(select(Record).where(
        Record.organization_id == ORG, Record.kind == member_employment.KIND,
        Record.dedup.in_(ids))) if unpack(row).get('status') != 'active'}
    cache = db.info.setdefault('admin_policy_cache', {})
    result = {}
    for member_id in ids:
        policy = cache.get(member_id)
        if policy is None:
            policy = _policy_from_row(defaults, member_id, rows.get(member_id))
            cache[member_id] = policy
        result[member_id] = (member_id not in departed and policy['enabled'] and policy['role'] == 'employee'
                             and policy['dispatch_scope'] == 'assigned'
                             and not policy['invalid'])
    return result


def member_access(db, member_id):
    """Return effective member permissions with employment blocking applied."""
    policy = _policy(db, member_id)
    if member_employment.blocked(db, member_id):
        return {**policy, 'enabled': False}
    return policy


def login_allowed(db, member_id):
    """May this directory member open a workbench session?

    Owner is always allowed. Everyone else, including a delegate, must have a
    present directory record (checked by the caller) and an enabled, non-invalid
    task-permission policy; an explicit disabled row always wins.
    """
    if not isinstance(member_id, str):
        return False
    try:
        cfg, _, _ = _cfg_scope()
    except Exception:
        return False
    if member_id == _owner_id(cfg):
        return True
    if member_employment.blocked(db, member_id):
        return False
    policy = _policy(db, member_id)
    return policy['enabled'] is True and policy.get('invalid') is not True


def _save_policy(db, cfg, scope, user, member_id, data, row):
    """Persist a scoped member policy with version checking and invalidate cached policies."""
    value = {
        'member_id': member_id, 'organization_id': cfg['organization_id'],
        'owner_scope_sha256': scope, **data,
        'updated_at': now(), 'updated_by': m.actor(user),
    }
    value.setdefault('origin', 'admin')
    if row is not None:
        m._cas(db, row, row.version, value)
    else:
        _record(db, POLICY, value, member_id)
    _scope_cache_clear(db)


# ------------------------------------------------------------------- directory

def _directory_state(db):
    """Read directory status and snapshot without requiring freshness, retaining failure codes."""
    from app.enterprise_directory import current, row_control, status
    from app.directory_provider import DirectoryError
    result = {'configured': False, 'snapshot': None, 'control': None,
              'status': None, 'error': None}
    try:
        result['status'] = status(db)
    except Exception:
        result['status'] = None
    try:
        if row_control(db) is not None:
            _, _, control, snapshot = current(db, require_fresh=False)
            result.update(configured=True, snapshot=snapshot, control=control)
    except DirectoryError as error:
        result['error'] = str(error)
    except Exception:
        result['error'] = 'DIRECTORY_UNAVAILABLE'
    return result


def _candidates(db, cfg):
    """Compose directory or local member candidates and ensure the owner is represented."""
    items = []
    state = _directory_state(db)
    if state['snapshot'] is not None:
        payload = state['snapshot']['payload']
        departments = payload['departments']
        for identifier, person in payload['employees'].items():
            names = [departments[d]['name'] for d in person['department_ids'] if d in departments]
            items.append({
                'id': identifier, 'name': person['name'],
                'department': names[0] if len(names) == 1 else (' / '.join(names) if names else None),
                'departments': names, 'availability': person['availability'],
                'missing_since': person.get('missing_since'),
                'account_activated': person.get('account_activated'),
                'identity_source': person.get('identity_source', 'dingtalk'),
                'source': 'directory', 'synthetic': state['snapshot'].get('synthetic', False),
            })
    else:
        roster_seen = set()
        try:
            from app.local_roster import public_people
            for person in public_people():
                roster_seen.add(person['id'])
                items.append({
                    'id': person['id'], 'name': person['name'],
                    'department': person.get('department'), 'departments': [],
                    'availability': 'present', 'account_activated': True,
                    'identity_source': 'local_roster', 'source': 'roster', 'synthetic': True,
                })
        except Exception:
            pass
        for row in db.scalars(select(Record).where(Record.organization_id == ORG, Record.kind == 'trial_account')):
            value = unpack(row)
            identifier = value.get('subject_id')
            if not identifier or identifier in roster_seen or value.get('role') != 'employee':
                continue
            if value.get('enabled') is not True:
                continue
            items.append({
                'id': identifier, 'name': value.get('name') or identifier,
                'department': value.get('department'), 'departments': [],
                'availability': 'present', 'account_activated': True,
                'identity_source': 'simulation_member', 'source': 'local', 'synthetic': True,
            })
    owner = _owner_id(cfg)
    if not any(item['id'] == owner for item in items):
        items.insert(0, {'id': owner, 'name': cfg['display_name'], 'department': None,
                         'departments': [], 'availability': 'present',
                         'account_activated': True, 'identity_source': 'dingtalk_personal_pilot',
                         'source': 'owner', 'synthetic': False})
    return items


def _delegate_index(db, cfg):
    """Index enabled delegate grants by directory member ID, or return an empty index on failure."""
    try:
        from app.delegate_grant import employee_for_actor, grants
        result = {}
        for row in grants(db, cfg):
            value = unpack(row)
            if value.get('enabled') is True:
                result[employee_for_actor(value['actor_id'])] = row
        return result
    except Exception:
        return {}


def _delegate_ids(db, cfg):
    """Return the member identifiers with enabled delegate grants."""
    return set(_delegate_index(db, cfg))


def _delegate_row(db, cfg, identifier):
    """Return the newest grant row for a member, including a revoked row."""
    try:
        from app.delegate_grant import employee_for_actor, grants
        rows = []
        for row in grants(db, cfg):
            value = unpack(row)
            actor = value.get('actor_id')
            if isinstance(actor, str) and actor.startswith('pilot-delegate-') \
                    and employee_for_actor(actor) == identifier:
                rows.append((row, value))
        rows.sort(key=lambda pair: (pair[1].get('enabled') is True, pair[0].version), reverse=True)
        return rows[0] if rows else (None, None)
    except Exception:
        return None, None


def _grant_slots(db, cfg):
    """Return the occupied grant slots as (slot, row, value), including revoked rows."""
    from app.delegate_grant import lookup
    result = []
    for slot in (1, 2):
        row = lookup(db, cfg, slot)
        if row is not None:
            result.append((slot, row, unpack(row)))
    return result


def _grant_slot_index(slots):
    """Map member identifiers to their grant slot, including revoked rows."""
    from app.delegate_grant import employee_for_actor
    result = {}
    for slot, row, value in slots:
        actor = value.get('actor_id')
        if isinstance(actor, str) and actor.startswith('pilot-delegate-'):
            result[employee_for_actor(actor)] = (slot, row, value)
    return result


def _real_directory_member(item):
    """Require a present, nonsynthetic member from the DingTalk directory."""
    return (item.get('source') == 'directory' and item.get('synthetic') is False
            and item.get('identity_source') == 'dingtalk'
            and item.get('availability') == 'present')


def _revoke_replay(db, grant_id, idempotency_key):
    """Find the durable revoke audit matching a grant and idempotency key."""
    for row in db.scalars(select(Record).where(
            Record.organization_id == ORG, Record.kind == 'audit').order_by(Record.created_at.desc())):
        value = unpack(row)
        details = value.get('details') if isinstance(value.get('details'), dict) else {}
        if (value.get('event') == 'personal_leader_revoke'
                and value.get('resource_id') == grant_id
                and details.get('idempotency_key') == idempotency_key):
            return value
    return None


def _settings_row(db):
    """Load the organization admin settings record."""
    return db.scalar(select(Record).where(
        Record.organization_id == ORG, Record.kind == SETTINGS, Record.dedup == 'settings'))


def _settings(db):
    """Merge validated stored settings with defaults and include the current row version."""
    row = _settings_row(db)
    value = unpack(row) if row else {}
    defaults = {
        'require_approval': False, 'new_member_role': 'employee',
        'new_member_view_scope': 'self', 'new_member_dispatch_scope': 'assigned',
        'approval_baseline_at': None, 'note': None, 'auto_archive_days': 90,
        'auto_archive_effective_at': None,
    }
    if value.get('require_approval') is True:
        defaults['require_approval'] = True
    if value.get('new_member_role') in ('employee', 'viewer'):
        defaults['new_member_role'] = value['new_member_role']
    if value.get('new_member_view_scope') == 'self':
        defaults['new_member_view_scope'] = 'self'
    if value.get('new_member_dispatch_scope') in ('assigned', 'none'):
        defaults['new_member_dispatch_scope'] = value['new_member_dispatch_scope']
    if isinstance(value.get('approval_baseline_at'), str):
        defaults['approval_baseline_at'] = value['approval_baseline_at']
    if isinstance(value.get('note'), str):
        defaults['note'] = value['note']
    if isinstance(value.get('auto_archive_effective_at'), str):
        defaults['auto_archive_effective_at'] = value['auto_archive_effective_at']
    if 'auto_archive_days' in value:
        stored = value['auto_archive_days']
        if stored is None:
            defaults['auto_archive_days'] = None
        elif isinstance(stored, int) and not isinstance(stored, bool) and 30 <= stored <= 365:
            defaults['auto_archive_days'] = stored
    defaults['version'] = row.version if row else 0
    return defaults


def establish_auto_archive_effective(db, at=None):
    """Persist the non-retroactive start of an enabled auto-archive window.

    A fresh install has the documented default of 90 days but no stored
    settings row, so the first scheduled check records "now" as the effective
    start.  Existing rows that were saved before this field existed get the
    same one-time anchor.  Returns the effective timestamp, or None when the
    setting is off.
    """
    stamp = at.isoformat() if hasattr(at, 'isoformat') else (at or now())
    db.execute(text('BEGIN IMMEDIATE'))
    try:
        row = _settings_row(db)
        current = _settings(db)
        if current['auto_archive_days'] is None:
            db.rollback()
            return None
        if current['auto_archive_effective_at']:
            db.rollback()
            return current['auto_archive_effective_at']
        cfg, _, scope = _cfg_scope()
        value = {
            'require_approval': current['require_approval'],
            'new_member_role': current['new_member_role'],
            'new_member_view_scope': current['new_member_view_scope'],
            'new_member_dispatch_scope': current['new_member_dispatch_scope'],
            'note': current['note'],
            'approval_baseline_at': current['approval_baseline_at'],
            'auto_archive_days': current['auto_archive_days'],
            'auto_archive_effective_at': stamp,
            'updated_at': now(), 'updated_by': 'system:auto_archive',
            'organization_id': cfg['organization_id'], 'owner_scope_sha256': scope,
        }
        if row is None:
            _record(db, SETTINGS, value, 'settings')
        else:
            m._cas(db, row, row.version, value)
        db.commit()
        return stamp
    except Exception:
        db.rollback()
        raise


def _sync_new_members(db, cfg, scope, user, candidates):
    """Discovery is read-only; missing policies use fail-closed defaults."""
    return _settings(db)


def _activity_index(db):
    """Index each member by their latest recorded task or notice activity timestamp."""
    latest = {}

    def touch(identifier, stamp):
        """Keep the latest nonempty activity timestamp for one member identifier."""
        if not identifier or not stamp:
            return
        if identifier not in latest or stamp > latest[identifier]:
            latest[identifier] = stamp

    for row in db.scalars(select(Record).where(
            Record.organization_id == ORG, Record.kind.in_(('task', 'task_request')))):
        value = unpack(row)
        if value.get('source_kind') != m.SOURCE:
            continue
        assignee = (value.get('assignee') or {}).get('id')
        for entry in value.get('progress', []) or []:
            touch((entry.get('author') or {}).get('id'), entry.get('updated_at'))
        acknowledgment = value.get('acknowledgment') or {}
        touch((acknowledgment.get('actor') or {}).get('id'), acknowledgment.get('at'))
        if row.kind == 'task_request' and value.get('reply'):
            touch((value['reply'].get('author') or {}).get('id'), value['reply'].get('submitted_at'))
        for entry in value.get('command_history', []) or []:
            touch((entry.get('actor') or {}).get('id'), entry.get('at'))
        touch(assignee, row.created_at)
        touch((value.get('created_by') or {}).get('id'), row.created_at)
    for row in db.scalars(select(Record).where(Record.organization_id == ORG, Record.kind == 'mvp_notice')):
        value = unpack(row)
        if value.get('read') is True:
            touch(value.get('recipient_id'), value.get('read_at'))
    return latest


def _open_task_index(db):
    """Group unfinished business tasks by assignee, excluding acceptance-run records."""
    result = {}
    for row in db.scalars(select(Record).where(
            Record.organization_id == ORG, Record.kind.in_(('task', 'task_request')))):
        value = unpack(row)
        if value.get('source_kind') != m.SOURCE or value.get('acceptance_run_id'):
            continue
        if value.get('status') in ('completed', 'cancelled'):
            continue
        identifier = (value.get('assignee') or {}).get('id')
        if identifier:
            result.setdefault(identifier, []).append(row)
    return result


def _open_tasks(db, member_id):
    """Return unfinished business task rows assigned to one member."""
    return _open_task_index(db).get(member_id, [])


def _member_views(db, cfg, candidates):
    """Combine policy, employment, activity, and delegate slots into admin member views."""
    activity = _activity_index(db)
    open_index = _open_task_index(db)
    delegate_index = _delegate_index(db, cfg)
    delegates = set(delegate_index)
    grant_slots = _grant_slots(db, cfg)
    grant_index = _grant_slot_index(grant_slots)
    # Revoked slots remain occupied because a slot is permanently bound to its original member.
    slots_used = len(grant_slots)
    owner = _owner_id(cfg)
    views = []
    for item in candidates:
        policy = _policy(db, item['id'])
        is_owner = item['id'] == owner
        if is_owner:
            status, role = 'active', 'admin'
        elif item['id'] in delegates:
            # A delegate is still a directory member: an explicit disabled row or
            # an absent directory entry wins over the grant.
            if not policy['enabled'] or policy.get('invalid') or item['availability'] != 'present':
                status, role = 'disabled', 'delegate'
            else:
                status, role = 'active', 'delegate'
        elif not policy['enabled']:
            status = 'pending' if policy.get('origin') == 'approval_required' else 'disabled'
            role = 'viewer' if policy['role'] == 'viewer' else 'employee'
        elif item['availability'] != 'present':
            status, role = 'pending', policy['role']
        else:
            status, role = 'active', policy['role']
        if item['id'] in delegates and not is_owner:
            role = 'delegate'
        employment = member_employment.view(db, item)
        if not is_owner:
            if employment['status'] in ('departed', 'return_pending'):
                status = employment['status']
            elif item['availability'] != 'present':
                status = 'absent'
        open_rows = open_index.get(item['id'], [])
        can_assign = item['availability'] == 'present' and assignable(db, item['id'])
        grant_slot = grant_index.get(item['id'])
        pending = bool(grant_slot and grant_slot[2].get('enabled') is not True
                       and grant_slot[2].get('visibility_pending') is True)
        grantable, grant_blocker = False, None
        if not is_owner and item['id'] not in delegates:
            if grant_slot is None and slots_used >= 2:
                grant_blocker = 'slots_full'
            elif not _real_directory_member(item):
                grant_blocker = 'real_directory'
            elif not can_assign:
                grant_blocker = 'task_permission'
            else:
                grantable = True
        views.append({
            'id': item['id'], 'name': item['name'],
            'department': item['department'], 'departments': item['departments'],
            'status': status, 'role': role, 'employment': employment,
            'role_label': {'admin': '管理员', 'delegate': '负责人', 'viewer': '只读', 'employee': '员工'}[role],
            'view_scope': policy['view_scope'], 'dispatch_scope': policy['dispatch_scope'],
            'assignable': can_assign,
            'login_enabled': is_owner or (
                policy['enabled'] and not policy['invalid']
                and employment['status'] == 'active'
                and item['availability'] == 'present' and not item.get('synthetic', False)),
            'availability': item['availability'],
            'account_activated': item.get('account_activated'),
            'identity_source': item.get('identity_source'),
            'source': item['source'], 'synthetic': item.get('synthetic', False),
            'is_owner': is_owner, 'is_delegate': item['id'] in delegates,
            'last_active': activity.get(item['id']),
            'open_tasks': len(open_rows),
            'open_task_ids': [row.id for row in open_rows],
            'policy_version': policy['version'], 'policy_source': policy['source'],
            'policy_invalid': policy['invalid'], 'note': policy['note'],
            'delegate_version': delegate_index[item['id']].version if item['id'] in delegate_index else None,
            'delegate_slot': grant_slot[0] if grant_slot else None,
            'delegate_slot_version': grant_slot[1].version if grant_slot else None,
            'delegate_slots_used': slots_used,
            'delegate_grantable': grantable,
            'delegate_grant_blocker': grant_blocker,
            'delegate_visibility_pending': pending,
            'delegate_visibility_pending_code': (
                grant_slot[2].get('visibility_pending_code') if pending else None),
            'delegate_visibility_pending_at': (
                grant_slot[2].get('visibility_pending_at') if pending else None),
        })
    return views


def _grant_plan(db, cfg, identifier, body):
    """Validate a grant without writing; safe to run in a preflight transaction."""
    candidates = _candidates(db, cfg)
    item = next((candidate for candidate in candidates if candidate['id'] == identifier), None)
    if item is None:
        _problem('ADMIN_MEMBER_UNKNOWN', 404)
    if identifier == _owner_id(cfg):
        _problem('ADMIN_OWNER_READ_ONLY', 403)
    slots = _grant_slots(db, cfg)
    slot_index = _grant_slot_index(slots)
    own = slot_index.get(identifier)
    if own is not None and own[2].get('enabled') is True:
        return {'item': item, 'slot': own[0], 'own': own, 'row': own[1],
                'value': own[2], 'version': own[1].version, 'already': True,
                'review_ref': own[2].get('review_ref'), 'person': None,
                'actor': own[2].get('actor_id'), 'native': None}
    if own is None and len(slots) >= 2:
        _problem('ADMIN_DELEGATE_SLOTS_FULL', 409, {
            'slots': 2, 'used': len(slots),
            'members': [{'slot': slot, 'name': value.get('name'),
                         'enabled': value.get('enabled') is True}
                        for slot, _row, value in slots],
            'hint': '负责人席位固定为 2 个并已绑定原成员；如需恢复原负责人，请在该成员详情中重新授予。',
        })
    if not _real_directory_member(item):
        _problem('ADMIN_DELEGATE_REAL_DIRECTORY_REQUIRED', 422, {
            'member_id': identifier,
            'hint': '仅企业钉钉通讯录中在职的真实成员可以成为负责人。',
        })
    from app.directory_provider import DirectoryError
    from app.enterprise_directory import assignment_member
    try:
        person = assignment_member(db, identifier)
    except DirectoryError as error:
        code = str(error.args[0]) if error.args else 'DIRECTORY_UNAVAILABLE'
        if code == 'ADMIN_MEMBER_NOT_ASSIGNABLE':
            _problem('ADMIN_MEMBER_NOT_ASSIGNABLE', 422, {
                'member_id': identifier,
                'hint': '请先启用任务权限（员工角色、仅被下派）后再授予负责人。',
            })
        if code == 'DIRECTORY_EMPLOYEE_UNAVAILABLE':
            _problem('ADMIN_DELEGATE_REAL_DIRECTORY_REQUIRED', 422, {
                'member_id': identifier,
                'hint': '成员不在最新的企业通讯录中或已离职。',
            })
        _problem('ADMIN_DELEGATE_DIRECTORY_UNAVAILABLE', 409, {'directory_code': code})
    if person.get('identity_evidence') != 'dingtalk_readonly':
        _problem('ADMIN_DELEGATE_REAL_DIRECTORY_REQUIRED', 422, {
            'member_id': identifier,
            'hint': '模拟账号不能授予负责人权限。',
        })
    from app.delegate_grant import actor_for_employee
    actor = actor_for_employee(identifier)
    other = next(((slot, row, value) for slot, row, value in slots
                  if slot != (own[0] if own is not None else None)), None)
    if other is not None and other[2].get('actor_id') == actor:
        _problem('ADMIN_DELEGATE_IDENTITY_DUPLICATE', 409)
    if own is not None:
        if body.version != own[1].version:
            _problem('ADMIN_VERSION_CONFLICT', 409)
        slot = own[0]
    else:
        if body.version != 0:
            _problem('ADMIN_VERSION_CONFLICT', 409)
        slot = 1 if all(existing[0] != 1 for existing in slots) else 2
    native = app_visibility.native_identifier(db, identifier, cfg)
    return {'item': item, 'slot': slot, 'own': own,
            'row': own[1] if own is not None else None,
            'value': own[2] if own is not None else None,
            'version': own[1].version if own is not None else 0,
            'already': False, 'review_ref': None, 'person': person,
            'actor': actor, 'native': native}


def _visibility_target_added(visibility, error=None):
    """Whether this grant attempt may have added the target to the provider."""
    if isinstance(visibility, dict) and visibility.get('target_added') is True:
        return True
    details = getattr(error, 'details', None)
    return isinstance(details, dict) and details.get('target_added') is True


def _compensate_visibility(cfg, user, actor):
    """Best-effort removal after a grant failed before its DB commit."""
    if not isinstance(actor, str) or not actor:
        return
    try:
        from app.delegate_grant import active
        with app_visibility.lock(m.settings.state_dir):
            # Re-check under the same lock a successful grant takes before its
            # DB commit, so compensation cannot remove a re-granted delegate.
            with Session() as check:
                if active(check, cfg, actor):
                    return
            app_visibility.align(cfg, m.settings.state_dir, remove_actors=(actor,),
                                 _locked=True)
        with Session() as audit_db:
            audit_db.execute(text('BEGIN IMMEDIATE'))
            _audit(audit_db, user, 'delegate_visibility_compensated',
                   '负责人授权失败，已回退钉钉工作台可见范围', None,
                   {'via': 'admin_center'})
            audit_db.commit()
    except Exception:
        try:
            with Session() as audit_db:
                audit_db.execute(text('BEGIN IMMEDIATE'))
                _audit(audit_db, user, 'delegate_visibility_compensation_pending',
                       '负责人授权失败，钉钉工作台可见范围回退待处理', None,
                       {'via': 'admin_center'})
                audit_db.commit()
        except Exception:
            pass


def _revoke_visibility(cfg, user, grant_id, actor):
    """Remove one revoked delegate from the micro-app; never fail the revoke."""
    if not isinstance(actor, str) or not actor.startswith('pilot-delegate-'):
        return {'state': 'pending', 'code': 'DINGTALK_VISIBILITY_SYNC_PENDING',
                'message': MESSAGES['DINGTALK_VISIBILITY_SYNC_PENDING']}
    try:
        with app_visibility.lock(m.settings.state_dir):
            # A grant that is re-enabled while the revoke was in flight keeps its
            # visibility; only a still-revoked row may be removed.
            with Session() as check:
                row = check.get(Record, grant_id)
                if row is None or row.organization_id != ORG:
                    return {'state': 'pending', 'code': 'DINGTALK_VISIBILITY_SYNC_PENDING',
                            'message': MESSAGES['DINGTALK_VISIBILITY_SYNC_PENDING']}
                current = unpack(row)
                if current.get('enabled') is True:
                    if current.get('visibility_pending') is True:
                        with Session() as db:
                            db.execute(text('BEGIN IMMEDIATE'))
                            row = db.get(Record, grant_id)
                            if row is not None:
                                value = unpack(row)
                                if value.get('enabled') is True and value.get('visibility_pending') is True:
                                    for key in ('visibility_pending', 'visibility_pending_at',
                                                'visibility_pending_code'):
                                        value.pop(key, None)
                                    value['visibility_superseded_at'] = now()
                                    m._cas(db, row, row.version, value)
                                    _audit(db, user, 'delegate_visibility_superseded',
                                           '负责人已重新授予，保留钉钉工作台可见范围', grant_id,
                                           {'via': 'admin_center'})
                                    db.commit()
                    return {'state': 'skipped'}
                if current.get('visibility_pending') is not True:
                    return {'state': 'synced'}
            result = app_visibility.align(cfg, m.settings.state_dir,
                                           remove_actors=(actor,), _locked=True)
            with Session() as db:
                db.execute(text('BEGIN IMMEDIATE'))
                row = db.get(Record, grant_id)
                if row is None:
                    db.rollback()
                    return {'state': 'pending', 'code': 'DINGTALK_VISIBILITY_SYNC_PENDING',
                            'message': MESSAGES['DINGTALK_VISIBILITY_SYNC_PENDING']}
                value = unpack(row)
                if value.get('enabled') is True:
                    db.rollback()
                    return {'state': 'skipped'}
                if value.get('visibility_pending') is True:
                    for key in ('visibility_pending', 'visibility_pending_at',
                                'visibility_pending_code'):
                        value.pop(key, None)
                    value['visibility_synced_at'] = now()
                    value['visibility_result'] = {'changed': result['changed'],
                                                  'added': result['added'],
                                                  'removed': result['removed']}
                    m._cas(db, row, row.version, value)
                    _audit(db, user, 'delegate_visibility_synced',
                           '钉钉工作台可见范围已同步', grant_id,
                           {'added': result['added'], 'removed': result['removed'],
                            'via': 'admin_center'})
                    db.commit()
                else:
                    db.rollback()
            return {'state': 'synced'}
    except app_visibility.VisibilityError as error:
        try:
            with Session() as db:
                db.execute(text('BEGIN IMMEDIATE'))
                _audit(db, user, 'delegate_visibility_pending',
                       '钉钉工作台可见范围待同步', grant_id,
                       {'code': error.code, 'via': 'admin_center'})
                db.commit()
        except Exception:
            pass
        return {'state': 'pending', 'code': error.code, 'message': error.message}
    except Exception:
        return {'state': 'pending', 'code': 'DINGTALK_VISIBILITY_SYNC_PENDING',
                'message': MESSAGES['DINGTALK_VISIBILITY_SYNC_PENDING']}


def _member_filter(views, query, department, status):
    """Filter member views by search text, department, and effective status."""
    query = (query or '').strip().casefold()
    result = []
    for view in views:
        if department and department != '全部部门' and view['department'] != department and department not in (view['departments'] or []):
            continue
        if status and status not in ('all', '全部') and view['status'] != status:
            continue
        if query:
            haystack = '\n'.join(str(view.get(k) or '') for k in ('name', 'department', 'role_label', 'id')).casefold()
            if query not in haystack:
                continue
        result.append(view)
    return result


def _paginate(items, page, page_size):
    """Return a one-based page slice and the total item count."""
    total = len(items)
    start = (page - 1) * page_size
    return items[start:start + page_size], total


def _member_counts(views):
    """Count member status, login availability, and assignment eligibility."""
    return {
        'all': len(views),
        **{status: sum(v['status'] == status for v in views)
           for status in ('absent', 'departed', 'return_pending')},
        'login_enabled': sum(v.get('login_enabled') is True for v in views),
        'active': sum(v['status'] == 'active' for v in views),
        'disabled': sum(v['status'] == 'disabled' for v in views),
        'pending': sum(v['status'] == 'pending' for v in views),
        'assignable': sum(v['assignable'] for v in views),
    }


# ----------------------------------------------------------------------- tasks

def _attention(value):
    """Flag active tasks that are overdue, due within 48 hours, or blocked."""
    flags = []
    active = value.get('status') not in ('completed', 'cancelled')
    due = _parse(value.get('due_at')) if value.get('due_at') else None
    if active and due is not None:
        at = datetime.now(timezone.utc)
        if due < at:
            flags.append('overdue')
        elif due <= at + timedelta(hours=48):
            flags.append('due_soon')
    if active and (value.get('current_blockers') or {}).get('state') in (
            'reported', 'active', 'set', 'blocked', 'legacy_unresolved'):
        flags.append('blocked')
    return flags


def _task_rows(db, *, archived=None):
    """Task-like rows of this organization, narrowed by task_index when possible.

    task_index only supplies candidates; _task_records keeps its Python
    source_kind/acceptance/archive filter so the returned set never widens.
    archived=False/True keeps active/history only; None keeps every row.
    """
    if task_index.available(db, ORG):
        return task_index.load_records(db, task_index.select_ids(
            db, organization_id=ORG, kinds=('task', 'task_request'),
            source_kind=m.SOURCE, exclude_acceptance=True, archived=archived,
            archive_org=True))
    return db.scalars(select(Record).where(
        Record.organization_id == ORG, Record.kind.in_(('task', 'task_request')))
        .order_by(Record.created_at.desc(), Record.id))


def _admin_task_row(db, identifier):
    """Load one business task in this organization, excluding acceptance-run records."""
    row = db.get(Record, identifier)
    if row is None or row.organization_id != ORG or row.kind not in ('task', 'task_request'):
        _problem('NOT_FOUND', 404)
    value = unpack(row)
    if value.get('source_kind') != m.SOURCE or value.get('acceptance_run_id'):
        _problem('NOT_FOUND', 404)
    return row


def _task_records(db, *, archived=None):
    """Yield task rows and payloads after enforcing source and requested archive scope."""
    for row in _task_rows(db, archived=archived):
        value = unpack(row)
        if value.get('source_kind') != m.SOURCE or value.get('acceptance_run_id'):
            continue
        if archived is not None and (m.archive_org_mark(value) is not None) != archived:
            continue
        yield row, value


def _recording_index(db):
    """Map input record IDs to their originating recording IDs."""
    result = {}
    for row in db.scalars(select(Record).where(
            Record.organization_id == ORG, Record.kind == 'input')):
        value = unpack(row)
        if value.get('recording_id'):
            result[row.id] = value['recording_id']
    return result


def _attachment_counts(db):
    """Count linked attachments by task ID within this organization."""
    counts = {}
    for row in db.scalars(select(Record).where(
            Record.organization_id == ORG, Record.kind == 'task_attachment')):
        value = unpack(row)
        if value.get('state') != 'linked':
            continue
        counts[value.get('task_id')] = counts.get(value.get('task_id'), 0) + 1
    return counts


def _task_view(row, value, recordings, attachments):
    """Build a task summary with attention flags, source links, and organization archive state."""
    status = value.get('status') or 'open'
    attention = _attention(value)
    return {
        'id': row.id, 'title': value.get('title'),
        'kind': 'execution' if row.kind == 'task' else value.get('request_kind') or 'request',
        'status': status, 'status_label': STATUS_LABELS.get(status, status),
        'person': (value.get('assignee') or {}).get('id'),
        'person_name': (value.get('assignee') or {}).get('name'),
        'department': (value.get('assignee') or {}).get('department'),
        'created_by': value.get('created_by'),
        'created_at': row.created_at, 'updated_at': value.get('updated_at'),
        'due_at': value.get('due_at'), 'no_due': value.get('no_due') is True,
        'progress_percent': value.get('progress_percent', 0),
        'attention': attention, 'overdue': 'overdue' in attention,
        'blockers': (value.get('current_blockers') or {}).get('text'),
        'input_id': value.get('input_id'),
        'recording_id': recordings.get(value.get('input_id')),
        'attachments': attachments.get(row.id, 0),
        'archived_at': (m.archive_org_mark(value) or {}).get('at'),
        'archived_by': (m.archive_org_mark(value) or {}).get('by'),
        'archived': m.archive_org_mark(value) is not None,
        'version': row.version,
    }


def _task_matches(view, *, days, department, status, query, now_at):
    """Match a task view against recency, department, status, and search filters."""
    created = _parse(view['created_at'])
    if days:
        threshold = now_at - timedelta(days=days)
        if created is None or created < threshold:
            return False
    if department and department != '全部部门' and view['department'] != department:
        return False
    if status and status not in ('all', '全部状态'):
        if status == 'overdue':
            if not view['overdue']:
                return False
        elif status in STATUS_LABELS:
            if view['status'] != status:
                return False
        elif view['status_label'] != status:
            return False
    if query:
        needle = query.strip().casefold()
        haystack = '\n'.join(str(view.get(k) or '') for k in ('id', 'title', 'person_name', 'department')).casefold()
        if needle not in haystack:
            return False
    return True



def _task_detail(db, row, value, user):
    """Compose task details with linked attachment metadata and a bounded audit timeline."""
    recordings = _recording_index(db)
    attachments = []
    for attachment in db.scalars(select(Record).where(
            Record.organization_id == ORG, Record.kind == 'task_attachment')):
        item = unpack(attachment)
        if item.get('task_id') != row.id or item.get('state') != 'linked':
            continue
        attachments.append({k: item.get(k) for k in (
            'filename', 'media_type', 'byte_size', 'sha256', 'kind',
            'uploaded_at', 'uploaded_by', 'event_type')})
    timeline = []
    resource_ids = {row.id}
    if value.get('input_id'):
        resource_ids.add(value['input_id'])
    for audit in db.scalars(select(Record).where(Record.organization_id == ORG, Record.kind == 'audit')
                            .order_by(Record.created_at.desc())):
        item = unpack(audit)
        if item.get('resource_id') in resource_ids:
            timeline.append({'at': audit.created_at, 'event': item.get('event'),
                             'actor': item.get('actor'), 'details': item.get('details')})
        if len(timeline) >= 100:
            break
    for audit in db.scalars(select(Record).where(Record.organization_id == ORG, Record.kind == AUDIT)
                            .order_by(Record.created_at.desc())):
        item = unpack(audit)
        if item.get('target_id') == row.id:
            timeline.append({'at': audit.created_at, 'event': item.get('action'),
                             'actor': item.get('actor'), 'details': item.get('details')})
        if len(timeline) >= 120:
            break
    timeline.sort(key=lambda item: item['at'] or '', reverse=True)
    return {
        **_task_view(row, value, recordings, {}),
        'description': value.get('description'),
        'progress': value.get('progress', []),
        'reviews': value.get('reviews', []),
        'command_history': value.get('command_history', []),
        'report_history': value.get('report_history', []),
        'acknowledgment': value.get('acknowledgment'),
        'attachments': attachments,
        'timeline': timeline,
        'read_only': True,
    }


# ------------------------------------------------------------ recording quality

REASON_BUCKETS = (
    ('time', ('DEADLINE_', 'DUE_CONFLICT', 'TIME_')),
    ('person', ('PERSON_', 'TASK_SELECTION_REQUIRED', 'EXISTING_TASK_PERSON_SELECTION_UNSUPPORTED')),
    ('scope', ('DELEGATE_', 'DIRECTORY_', 'ADMIN_MEMBER_', 'TASK_IDENTITY_SCOPE_MISMATCH', 'AUTHORIZATION_')),
    ('audio', ('ASR_', 'AUDIO_')),
    ('timeout', ('QUEUE_TIMEOUT', 'PROCESSING_DEADLINE', 'PROCESSING_INTERRUPTED', 'PROVIDER_RESULT_UNKNOWN', 'MODEL_PROVIDER_RESULT_UNKNOWN', 'MODEL_PROVIDER_REVISION_UNKNOWN')),
    ('model', ('MODEL_', 'LIVE_')),
)
REASON_LABELS = {
    'time': '截止时间未明确', 'person': '接收人存在歧义', 'scope': '下派权限不足',
    'audio': '音频无法转写', 'timeout': '任务创建超时/结果待核对',
    'model': '模型或预算不可用', 'unknown': '其他原因',
}
SUGGESTIONS = {
    'time': '由发起人补充明确截止时间；可在词库中增加已确认的时间表达。',
    'person': '在录音详情中选择具体人员，确认后继续处理。',
    'scope': '核对发起人的可下派范围、接收人是否已停用或只读。',
    'audio': '检查原始音频是否清晰，重试转写或补充文字。',
    'timeout': '先核对是否已创建任务，避免重复下派；确认未创建后再处理。',
    'model': '核对模型配置与预算状态，无需重录原录音。',
    'unknown': '打开录音详情核对处理记录与任务状态。',
}


def _reason(code):
    """Classify a workflow code into a dispatch-quality reason bucket and label."""
    text = str(code or '')
    for key, prefixes in REASON_BUCKETS:
        if any(text.startswith(prefix) for prefix in prefixes):
            return key, REASON_LABELS[key]
    if not text:
        return 'unknown', '首次原因未保留'
    return 'unknown', REASON_LABELS['unknown']


def _observation(db, recording_id):
    """Return a recording first-outcome observation if one has been stored."""
    row = db.scalar(select(Record).where(
        Record.organization_id == ORG, Record.kind == OBSERVATION,
        Record.dedup == 'first:' + recording_id))
    return unpack(row) if row else None


def observe_outcome(db, row, value, *, state, code, manual, source, phase=None):
    """Best-effort durable first outcome; never changes the business transaction."""
    try:
        if not row or row.kind != 'leader_recording':
            return
        existing = _observation(db, row.id)
        if existing is not None:
            return
        if state not in TERMINAL_RECORDING and state != 'owner_text':
            return
        if existing is None:
            cfg, _, scope = _cfg_scope()
            _record(db, OBSERVATION, {
                'recording_id': row.id, 'state': state, 'code': code,
                'phase': phase, 'manual': bool(manual), 'source': source,
                'at': now(), 'workflow_version': row.version,
                'organization_id': cfg['organization_id'], 'owner_scope_sha256': scope,
            }, 'first:' + row.id)
    except Exception:
        pass


def _notification_state(db, resource_ids):
    """Summarize related outbox notices with failure and uncertainty taking precedence."""
    if not resource_ids:
        return 'none'
    states = []
    for row in db.scalars(select(Record).where(Record.organization_id == ORG, Record.kind == 'mvp_notice')):
        value = unpack(row)
        if value.get('owner_push_outbox') is True and value.get('task_id') in resource_ids:
            states.append(value.get('state'))
    if not states:
        return 'none'
    if any(state in ('failed', 'blocked') for state in states):
        return 'failed'
    if any(state == 'unknown' for state in states):
        return 'unknown'
    if all(state == 'accepted' for state in states):
        return 'accepted'
    return 'pending'


def _quality_rows(db):
    """Join recordings and their task results into first-outcome and current-quality views."""
    result = []
    title_index = {}
    for row, value in _task_records(db):
        title_index[row.id] = value.get('title')
    for row in db.scalars(select(Record).where(
            Record.organization_id == ORG, Record.kind == 'leader_recording')
            .order_by(Record.created_at.desc(), Record.id)):
        value = unpack(row)
        flow = value.get('workflow') or {}
        state = flow.get('state')
        observation = _observation(db, row.id)
        input_value = {}
        if value.get('input_id'):
            input_row = db.get(Record, value['input_id'])
            if input_row is not None and input_row.kind == 'input':
                input_value = unpack(input_row)
        resources = [item.get('resource_id') for item in (input_value.get('results') or [])
                     if item.get('resource_kind') in ('task', 'task_request')]
        edits = input_value.get('instruction_history') or []
        selection = flow.get('person_selection') or {}
        manual = bool(edits) or (selection.get('state') == 'applied') or flow.get('evidence_kind') in ('owner_text', 'owner_resolve') or input_value.get('instruction_origin') == 'owner_resolve'
        deleted = value.get('deleted') is True
        if deleted:
            continue
        if state == 'processing':
            outcome = 'processing'
        elif state == 'cancelled':
            outcome = 'cancelled'
        # Recovery success must not rewrite a failed or manually supplemented first outcome.
        elif state == 'succeeded':
            first_succeeded = (observation is None or observation.get('state') == 'succeeded') and not manual
            outcome = 'direct' if first_succeeded else 'supplemented'
        elif state == 'needs_attention':
            outcome = 'pending'
        elif state == 'failed':
            outcome = 'failed'
        elif state == 'blocked':
            outcome = 'blocked'
        elif state == 'unknown':
            outcome = 'unknown'
        else:
            outcome = 'other'
        code = (observation or {}).get('code') if observation else flow.get('code')
        if outcome == 'supplemented' and not code:
            code = (selection.get('blocked_code') or (selection.get('resolution') or {}).get('code')
                    or (input_value.get('person_binding_evidence') or {}).get('code'))
        reason_key, reason_label = _reason(code)
        if outcome == 'supplemented' and not code:
            reason_label = '首次原因未保留'
        notification = _notification_state(db, resources)
        transcript = None
        saved = flow.get('asr_result')
        if isinstance(saved, dict) and isinstance(saved.get('text'), str):
            transcript = saved['text']
        elif isinstance(input_value.get('original_transcript'), str):
            transcript = input_value['original_transcript']
        elif isinstance(input_value.get('text'), str):
            transcript = input_value['text']
        result.append({
            'id': row.id, 'created_at': row.created_at,
            'date': _day(row.created_at),
            'person': (value.get('created_by') or {}).get('name'),
            'creator_id': (value.get('created_by') or {}).get('id'),
            'state': state,
            'phase': (observation or {}).get('phase') or flow.get('phase'),
            'code': code,
            'evidence_kind': flow.get('evidence_kind'),
            'origin': flow.get('evidence_kind'),
            'manual': manual, 'outcome': outcome,
            'outcome_label': {
                'direct': '直接下派成功', 'supplemented': '人工补全后已下派',
                'pending': '待补全', 'failed': '处理失败', 'blocked': '处理受阻',
                'unknown': '结果待核对', 'cancelled': '已取消', 'processing': '处理中',
                'other': '待核对',
            }[outcome],
            'reason_key': reason_key, 'reason_label': reason_label,
            'transcript': transcript,
            'resource_ids': resources, 'resource_count': len(resources),
            'multi_task': len(resources) > 1,
            'titles': [title_index.get(identifier) for identifier in resources],
            'notification': notification,
            'input_id': value.get('input_id'),
            'duration_ms': value.get('duration_ms'),
            'asr_failure_category': flow.get('asr_failure_category'),
            'first_observed': observation is not None,
            'has_audio': bool(value.get('sha256')),
        })
    return result


def _quality_metrics(rows):
    """Calculate direct-dispatch rates and issue counts using eligible terminal outcomes."""
    # Processing and cancelled recordings do not belong in the first-outcome denominator.
    terminal = [row for row in rows if row['outcome'] in (
        'direct', 'supplemented', 'pending', 'failed', 'blocked', 'unknown')]
    direct = [row for row in terminal if row['outcome'] == 'direct']
    supplemented = [row for row in terminal if row['outcome'] == 'supplemented']
    processing = [row for row in rows if row['outcome'] == 'processing']
    cancelled = [row for row in rows if row['outcome'] == 'cancelled']
    labels = {
        'MODEL_ATTENTION_REQUIRED': '指令需核对',
        'DEADLINE_UNRESOLVED': '时间无法确定',
        'PERSON_RESOLUTION_REQUIRED': '接收人需确认',
        'PERSON_SELECTION_REQUIRED': '接收人需确认',
        'TRANSCRIPT_TOO_SHORT': '录音太短',
        'QUEUE_TIMEOUT': '排队超时',
        'PROVIDER_RESULT_UNKNOWN': '服务无结果',
        'MODEL_PROVIDER_RESULT_UNKNOWN': '服务无结果',
    }
    counts = {}
    for row in terminal:
        if row['outcome'] != 'direct':
            code = row.get('code') or 'UNKNOWN'
            counts[code] = counts.get(code, 0) + 1
    by_code = [
        {'code': code, 'label': labels.get(code, '转写失败' if code.startswith('ASR_') else code),
         'count': count}
        for code, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    ]
    return {
        'by_code': by_code,
        'denominator': len(terminal), 'direct': len(direct),
        'supplemented': len(supplemented),
        'not_direct': len(terminal) - len(direct),
        'rate': round(len(direct) / len(terminal) * 100, 1) if terminal else None,
        'processing': len(processing), 'cancelled': len(cancelled),
        'notification_failed': sum(row['notification'] == 'failed' for row in terminal),
        'notification_unknown': sum(row['notification'] == 'unknown' for row in terminal),
        'multi_task': sum(row['multi_task'] for row in terminal),
    }


def _quality_trend(rows, days):
    """Return daily Shanghai quality counts and direct-dispatch percentages."""
    today = _now_day()
    series = []
    for index in range(days - 1, -1, -1):
        day = (today - timedelta(days=index)).isoformat()
        current = [row for row in rows if row['date'] == day and row['outcome'] in (
            'direct', 'supplemented', 'pending', 'failed', 'blocked', 'unknown')]
        direct = sum(row['outcome'] == 'direct' for row in current)
        series.append({
            'date': day, 'total': len(current), 'direct': direct,
            'rate': round(direct / len(current) * 100, 1) if current else None,
            'supplemented': sum(row['outcome'] == 'supplemented' for row in current),
            'failed': sum(row['outcome'] in ('failed', 'blocked', 'unknown', 'pending') for row in current),
        })
    return series


# --------------------------------------------------------------------- storage

ATTACHMENT_FILE = re.compile(r'[a-f0-9-]{36}-[a-f0-9]{64}\.attachment')
AUDIO_FILE = re.compile(r'[a-f0-9-]{36}-[a-f0-9]{64}\.audio')
TEMP_FILE = re.compile(r'\.(?:task-attachment-|upload-)[A-Za-z0-9_-]+')


def _media_dir():
    """Return the configured state directory for stored media files."""
    return m.settings.state_dir / 'media'


def _size_of(path, fallback=0):
    """Read a regular nonsymlink file size, falling back when the file is unavailable."""
    try:
        if path.is_file() and not path.is_symlink():
            return path.stat().st_size
    except OSError:
        pass
    return fallback or 0


def _storage_scan(db):
    """Return real files grouped by category with eligibility evaluated server-side."""
    folder = _media_dir()
    attachments = []
    referenced = set()
    for row in db.scalars(select(Record).where(
            Record.organization_id == ORG, Record.kind == 'task_attachment')):
        value = unpack(row)
        name = value.get('storage_name')
        if name:
            referenced.add(name)
        if value.get('state') not in ('staged', 'linked', 'discarded', 'cleanup_pending', 'cleaned'):
            continue
        path = folder / name if name and ATTACHMENT_FILE.fullmatch(name) else None
        size = _size_of(path, value.get('byte_size') or 0) if path else 0
        expired = False
        try:
            expired = float(value.get('expires_at') or 0) <= datetime.now(timezone.utc).timestamp()
        except (TypeError, ValueError):
            expired = True
        state = value.get('state')
        eligible = (state == 'cleanup_pending'
                    or state == 'discarded' and path is not None and path.is_file()
                    or state == 'staged' and expired and path is not None and path.is_file())
        category = 'photo' if value.get('kind') == 'photo' else 'document'
        if state == 'staged':
            category = 'temp'
        attachments.append({
            'id': row.id, 'name': value.get('filename') or name,
            'category': category, 'kind': value.get('kind'),
            'state': state, 'bytes': size,
            'owner': (value.get('uploaded_by') or {}).get('name'),
            'at': value.get('uploaded_at') or row.created_at,
            'cleaned_at': value.get('cleaned_at'),
            'discarded_at': value.get('discarded_at'),
            'task_id': value.get('task_id'), 'version': row.version,
            'storage_name': name, 'eligible': eligible,
            'protected_reason': None if eligible else (
                '业务关联原件' if state == 'linked' else
                '临时文件保留中' if state == 'staged' else
                '文件已释放' if state == 'cleaned' else '记录不可清理'),
            'missing': path is not None and not path.is_file() and state != 'cleaned',
        })
    audio = []
    for row in db.scalars(select(Record).where(
            Record.organization_id == ORG, Record.kind == 'leader_recording')):
        value = unpack(row)
        if not value.get('sha256'):
            continue
        name = row.id + '-' + value['sha256'] + '.audio'
        referenced.add(name)
        path = folder / name
        audio.append({
            'id': row.id, 'name': '原始录音 · ' + (value.get('title') or row.id),
            'category': 'audio', 'state': 'linked' if not value.get('deleted') else 'deleted',
            'bytes': _size_of(path, value.get('byte_size') or 0),
            'owner': (value.get('created_by') or {}).get('name'),
            'at': row.created_at, 'task_id': None, 'version': row.version,
            'storage_name': name, 'eligible': False,
            'protected_reason': '原始录音保留', 'missing': not path.is_file(),
        })
    orphans = []
    if folder.is_dir() and not folder.is_symlink():
        # Allow one day for unfinished uploads before treating orphan temporary files as reclaimable.
        cutoff = datetime.now(timezone.utc).timestamp() - 86400
        for path in folder.iterdir():
            try:
                if not path.is_file() or path.is_symlink() or path.name in referenced:
                    continue
                stat = path.stat()
                if TEMP_FILE.match(path.name):
                    orphans.append({
                        'id': 'orphan:' + path.name, 'name': path.name,
                        'category': 'temp', 'state': 'orphan',
                        'bytes': stat.st_size, 'owner': None,
                        'at': datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                        'task_id': None, 'version': 0, 'storage_name': path.name,
                        'eligible': stat.st_mtime < cutoff,
                        'protected_reason': None if stat.st_mtime < cutoff else '临时文件保留中',
                        'missing': False,
                    })
            except OSError:
                continue
    return attachments, audio, orphans


def _storage_items(db):
    """Flatten attachment, audio, and orphan scan results into one inventory."""
    attachments, audio, orphans = _storage_scan(db)
    return [*attachments, *audio, *orphans]


def _storage_totals(items):
    """Sum bytes and counts by category, excluding missing and cleaned files."""
    present = [item for item in items if not item['missing'] and item['state'] != 'cleaned']
    totals = {'all': 0, 'photo': 0, 'document': 0, 'audio': 0, 'temp': 0}
    counts = {'all': 0, 'photo': 0, 'document': 0, 'audio': 0, 'temp': 0}
    for item in present:
        totals['all'] += item['bytes']
        totals[item['category']] = totals.get(item['category'], 0) + item['bytes']
        counts['all'] += 1
        counts[item['category']] = counts.get(item['category'], 0) + 1
    return totals, counts


def _storage_trend(items, days):
    """Reconstruct daily storage totals from upload and cleanup times in Shanghai."""
    today = _now_day()
    series = []
    for index in range(days - 1, -1, -1):
        day = (today - timedelta(days=index)).isoformat()
        # Historical storage snapshots use the end of the Shanghai day, independent of host time.
        end = datetime.fromisoformat(day + 'T23:59:59.999999+08:00')
        totals = {'photo': 0, 'document': 0, 'audio': 0, 'temp': 0}
        added = removed = 0
        for item in items:
            at = _parse(item['at'])
            if at is None or at > end or item['missing']:
                continue
            cleaned = _parse(item.get('cleaned_at'))
            if cleaned is not None and cleaned <= end:
                if _day(item.get('cleaned_at')) == day:
                    removed += item['bytes']
                continue
            totals[item['category']] = totals.get(item['category'], 0) + item['bytes']
            if _day(item['at']) == day:
                added += item['bytes']
        series.append({'date': day, **totals, 'total': sum(totals.values()),
                       'added': added, 'removed': removed})
    return series


def _cleanup_revision(items):
    """Hash eligible item identities and versions to detect stale cleanup selections."""
    eligible = sorted((item['id'], item['version'], item['state'], item['storage_name'], item['bytes'])
                      for item in items if item['eligible'])
    return hashlib.sha256(m.canonical(eligible).encode()).hexdigest()


# ---------------------------------------------------------------------- routes

class MemberPatch(m.Strict):
    """Validate partial member policy updates and an optional unfinished-task handover choice."""
    version: int | None = Field(default=None, ge=0)
    enabled: bool | None = None
    role: Literal['employee', 'viewer'] | None = None
    view_scope: Literal['self'] | None = None
    dispatch_scope: Literal['assigned', 'none'] | None = None
    note: str | None = Field(default=None, max_length=500)
    handover_mode: Literal['keep', 'reassign'] | None = None
    handover_to: str | None = Field(default=None, max_length=128)


class DelegateRevoke(m.Strict):
    """Require a version and idempotency key for revocation, with an optional task handover."""
    version: int = Field(ge=0)
    idempotency_key: str = Field(min_length=8, max_length=100)
    handover_mode: Literal['keep', 'reassign'] | None = None
    handover_to: str | None = Field(default=None, max_length=128)


class DelegateGrant(m.Strict):
    """Require a grant version and idempotency key for a delegate authorization request."""
    version: int = Field(ge=0)
    idempotency_key: str = Field(min_length=8, max_length=100)


class MembersBulk(m.Strict):
    """Validate a bounded member enable/disable batch and optional shared handover target."""
    ids: list[str] = Field(min_length=1, max_length=200)
    action: Literal['enable', 'disable']
    handover_mode: Literal['keep', 'reassign'] | None = None
    handover_to: str | None = Field(default=None, max_length=128)


class Cleanup(m.Strict):
    """Validate selected cleanup IDs, inventory revision, and explicit orphan-file opt-in."""
    ids: list[str] = Field(min_length=1, max_length=500)
    revision: str = Field(pattern=r'^[a-f0-9]{64}$')
    include_orphans: bool = False


class SettingsBody(m.Strict):
    """Validate versioned defaults for approval and newly discovered member permissions."""
    version: int = Field(ge=0)
    require_approval: bool
    new_member_role: Literal['employee', 'viewer'] = 'employee'
    new_member_view_scope: Literal['self'] = 'self'
    new_member_dispatch_scope: Literal['assigned', 'none'] = 'assigned'
    note: str | None = Field(default=None, max_length=500)


class ArchiveSettingsBody(m.Strict):
    """Accept a versioned archive retention period or None to disable scheduling."""
    version: int = Field(ge=0)
    auto_archive_days: int | None


def _csv(filename, header, rows):
    """Return an uncached UTF-8 CSV download with spreadsheet-safe cell values."""
    def cell(value):
        """Convert a CSV value to text and neutralize leading spreadsheet formula characters."""
        text = '' if value is None else str(value)
        # Prevent exported user text from becoming a spreadsheet formula when opened.
        if text[:1] in ('=', '+', '-', '@', '\t', '\r'):
            text = "'" + text
        return text
    stream = io.StringIO()
    stream.write('\ufeff')
    writer = csv.writer(stream, lineterminator='\r\n')
    writer.writerow(header)
    writer.writerows([[cell(value) for value in row] for row in rows])
    return Response(stream.getvalue(), media_type='text/csv; charset=utf-8', headers={
        'Content-Disposition': "attachment; filename*=UTF-8''" + quote(filename),
        'Cache-Control': 'no-store',
    })


def register(app, *, auth):
    """Mount the admin UI and register protected routes and shared business permission hooks."""
    @app.exception_handler(Problem)
    async def problem_handler(_, error):
        """Serialize structured admin errors with optional details and their HTTP status."""
        body = {'error': {'code': error.code, 'message': error.message}}
        if error.details is not None:
            body['error']['details'] = error.details
        return JSONResponse(body, status_code=error.status)

    def admin_user(req: Request, db=Depends(m.dbdep)):
        """Authenticate a request and enforce the durable owner-only admin grant."""
        user = auth(req, db)
        _admin(db, user)
        return user

    prefix = '/api/v1/admin'
    from app import member_departure
    member_departure.register(app, prefix, admin_user)
    from fastapi.staticfiles import StaticFiles
    static = m.ROOT / 'web/admin'
    if static.is_dir():
        app.mount('/admin', StaticFiles(directory=static, html=True), name='admin-center')

    @app.get(prefix + '/session')
    def session(user=Depends(admin_user), db=Depends(m.dbdep)):
        """Return administrator identity, access metadata, and supported admin capabilities."""
        cfg, ctl, scope, grant = _admin(db, user)
        settings = _settings(db)
        return {
            'mode': 'admin', 'user': user,
            'organization': {'id': cfg['organization_id'], 'name': '当前企业'},
            'access': {'enabled': True, 'version': grant.get('revision', 1),
                       'enabled_at': grant.get('enabled_at')},
            'settings_version': settings['version'],
            'capabilities': {
                'members': True, 'tasks': True, 'storage': True,
                'dispatch_quality': True, 'settings': True, 'export': True,
                'cleanup': True, 'handover': True,
                'new_leader_roles': False, 'directory_write': False,
                'external_push_control': False,
            },
            'data_from': None,
        }

    # ------------------------------------------------------------------ overview
    @app.get(prefix + '/overview')
    def overview(days: int = Query(7, ge=1, le=14), user=Depends(admin_user), db=Depends(m.dbdep)):
        """Aggregate member, task, quality, and recent-audit data for the admin overview page."""
        cfg, ctl, scope, grant = _admin(db, user)
        candidates = _candidates(db, cfg)
        settings = _sync_new_members(db, cfg, scope, user, candidates)
        views = _member_views(db, cfg, candidates)
        counts = _member_counts(views)
        now_at = datetime.now(timezone.utc)
        window_start = now_at - timedelta(days=days)
        today = now_at.astimezone(TZ).date()
        recordings = _recording_index(db)
        attachments = _attachment_counts(db)
        tasks = []
        # The fixed-range chart comes from task_index; the loop below only
        # buckets in Python when the index is unavailable.
        trend_data = task_trend.admin_sql(db, days, now_at)
        created_by_day = {}
        completed_by_day = {}
        tasks_completed = 0
        completed_unknown = 0
        for row, value in _task_records(db):
            view = _task_view(row, value, recordings, attachments)
            tasks.append(view)
            if trend_data is not None:
                continue
            created = _parse(view['created_at'])
            created_day = _day(view['created_at'])
            if created_day is not None:
                created_by_day[created_day] = created_by_day.get(created_day, 0) + 1
            if view['status'] != 'completed':
                continue
            completed_at = _completion_at(row.kind, value)
            if completed_at is None or created is None or completed_at < created or completed_at > now_at:
                completed_unknown += 1
                continue
            day = completed_at.astimezone(TZ).date().isoformat()
            completed_by_day[day] = completed_by_day.get(day, 0) + 1
            if completed_at >= window_start:
                tasks_completed += 1
        in_window = [view for view in tasks if (_parse(view['created_at']) or now_at) >= window_start]
        completed_in_window = sum(view['status'] == 'completed' for view in in_window)
        completion_rate = (round(completed_in_window * 100 / len(in_window), 1)
                           if in_window else None)
        overdue = sum(view['overdue'] for view in tasks)
        if trend_data is None:
            trend = []
            for index in range(days - 1, -1, -1):
                day = (today - timedelta(days=index)).isoformat()
                trend.append({'date': day, 'created': created_by_day.get(day, 0),
                              'completed': completed_by_day.get(day, 0)})
        else:
            trend = trend_data['trend']
            tasks_completed = trend_data['tasks_completed']
            completed_unknown = trend_data['completed_unknown']
        departments = {}
        for view in views:
            name = '管理空间' if view['is_owner'] else (view['department'] or '未分配部门')
            entry = departments.setdefault(name, {'name': name, 'total': 0, 'enabled': 0, 'tasks': 0})
            entry['total'] += 1
            entry['enabled'] += view['status'] == 'active'
        for view in in_window:
            name = view['department'] or '未分配部门'
            departments.setdefault(name, {'name': name, 'total': 0, 'enabled': 0, 'tasks': 0})
            departments[name]['tasks'] += 1
        quality = _quality_rows(db)
        recent = []
        for row in db.scalars(select(Record).where(Record.organization_id == ORG, Record.kind == AUDIT)
                              .order_by(Record.created_at.desc()).limit(5)):
            value = unpack(row)
            recent.append({'id': row.id, 'at': row.created_at, 'action': value.get('action'),
                           'summary': value.get('summary'), 'actor': value.get('actor')})
        return {
            'scope': {'organization_id': cfg['organization_id'],
                      'visibility': 'organization_owner_only', 'data_from': None},
            'attention': {
                'pending_members': counts['pending'] + counts['disabled'],
                'overdue_tasks': overdue,
                'dispatch_issues': sum(item['outcome'] in ('failed', 'blocked', 'unknown', 'pending') for item in quality),
                'notification_failures': sum(item['notification'] == 'failed' for item in quality),
            },
            'stats': {
                'members_total': counts['all'], 'opened_members': counts['active'],
                'assignable_members': counts['assignable'],
                'active_members': sum(1 for view in views if view['last_active'] and (_parse(view['last_active']) or now_at) >= now_at - timedelta(days=7)),
                'tasks_created': len(in_window), 'tasks_completed': tasks_completed,
                'tasks_completed_created_in_window': completed_in_window,
                'completion_rate': completion_rate,
                'completion_rate_basis': 'created_in_window_status_completed',
                'tasks_completed_unknown': completed_unknown,
                'completion_basis': 'completed_at',
                'tasks_overdue': overdue,
            },
            'trend': trend, 'departments': list(departments.values()),
            'recent': recent,
            'settings': {'require_approval': settings['require_approval']},
        }

    # ------------------------------------------------------------------- members
    @app.get(prefix + '/members.csv')
    def members_csv(query: str = Query('', max_length=200), department: str = Query('', max_length=80),
                    status: str = Query('all', max_length=16), user=Depends(admin_user), db=Depends(m.dbdep)):
        """Export filtered member permissions and activity with a size cap and audit entry."""
        cfg, ctl, scope, grant = _admin(db, user)
        candidates = _candidates(db, cfg)
        _sync_new_members(db, cfg, scope, user, candidates)
        views = _member_filter(_member_views(db, cfg, candidates), query, department, status)
        if len(views) > 5000:
            _problem('ADMIN_EXPORT_TOO_LARGE', 413, {'total': len(views)})
        _audit(db, user, 'export_members', f'导出成员 {len(views)} 人', None, {'count': len(views)})
        db.commit()
        return _csv('A1-成员清单.csv', ['姓名', '部门', '状态', '角色', '数据范围', '下派范围', '未完成任务', '最近使用'],
                    [[v['name'], v['department'] or '', {'active': '已开通', 'disabled': '已停用', 'pending': '待核对'}[v['status']],
                      v['role_label'], '仅本人', '仅被下派' if v['dispatch_scope'] == 'assigned' else '不可下派',
                      v['open_tasks'], v['last_active'] or ''] for v in views])

    @app.get(prefix + '/members')
    def members(query: str = Query('', max_length=200), department: str = Query('', max_length=80),
                status: str = Query('all', max_length=16), page: int = Query(1, ge=1),
                page_size: int = Query(50, ge=1, le=100), user=Depends(admin_user), db=Depends(m.dbdep)):
        """Return paginated member views, status counts, departments, and approval settings."""
        cfg, ctl, scope, grant = _admin(db, user)
        candidates = _candidates(db, cfg)
        settings = _sync_new_members(db, cfg, scope, user, candidates)
        views = _member_views(db, cfg, candidates)
        counts = _member_counts(views)
        filtered = _member_filter(views, query, department, status)
        items, total = _paginate(filtered, page, page_size)
        departments = sorted({name for view in views for name in ([view['department']] if view['department'] else [])})
        return {
            'items': items, 'total': total, 'page': page, 'page_size': page_size,
            'counts': counts, 'departments': departments,
            'settings': {'require_approval': settings['require_approval'],
                         'version': settings['version']},
        }

    @app.patch(prefix + '/members/{identifier}')
    def update_member(identifier: str, body: MemberPatch, user=Depends(admin_user), db=Depends(m.dbdep)):
        """Apply a versioned member policy change and require a handover choice when reducing access."""
        cfg, ctl, scope, grant = _admin(db, user)
        db.execute(text('BEGIN IMMEDIATE'))
        candidates = _candidates(db, cfg)
        item = next((candidate for candidate in candidates if candidate['id'] == identifier), None)
        if item is None:
            _problem('ADMIN_MEMBER_UNKNOWN', 404)
        if identifier == _owner_id(cfg):
            _problem('ADMIN_OWNER_READ_ONLY', 403)
        if body.enabled is True and member_employment.blocked(db, identifier):
            _problem('MEMBER_DEPARTED', 409)
        if identifier in _delegate_ids(db, cfg):
            _problem('ADMIN_DELEGATE_READ_ONLY', 403)
        row = _policy_row(db, identifier)
        current = _policy(db, identifier)
        version = body.version if body.version is not None else 0
        if (row is None and version != 0) or (row is not None and version != row.version):
            _problem('ADMIN_VERSION_CONFLICT', 409)
        next_enabled = current['enabled'] if body.enabled is None else body.enabled
        next_role = current['role'] if body.role is None else body.role
        next_view = current['view_scope'] if body.view_scope is None else body.view_scope
        next_dispatch = current['dispatch_scope'] if body.dispatch_scope is None else body.dispatch_scope
        # Reducing access requires an explicit decision about unfinished work before it can commit.
        reducing = (current['enabled'] and not next_enabled) or (current['role'] != 'viewer' and next_role == 'viewer')
        open_rows = _open_tasks(db, identifier)
        if reducing and open_rows and not body.handover_mode:
            _problem('ADMIN_MEMBER_HAS_OPEN_TASKS', 409, {
                'open_tasks': len(open_rows),
                'task_ids': [row.id for row in open_rows],
                'hint': '请选择“保留现有任务”或“交接给其他成员”。',
            })
        if reducing and open_rows and body.handover_mode == 'reassign':
            if not body.handover_to or body.handover_to == identifier:
                _problem('ADMIN_MEMBER_TARGET_INVALID', 422)
        _save_policy(db, cfg, scope, user, identifier, {
            'enabled': next_enabled, 'role': next_role, 'view_scope': next_view,
            'dispatch_scope': next_dispatch, 'note': body.note if body.note is not None else current['note'],
        }, row)
        handed = 0
        if reducing and open_rows and body.handover_mode == 'reassign':
            handed = _reassign(db, cfg, user, identifier, body.handover_to, open_rows)
        _audit(db, user, 'member_updated', item['name'] + ' · 成员策略已更新', identifier, {
            'before': {k: current[k] for k in ('enabled', 'role', 'view_scope', 'dispatch_scope')},
            'after': {'enabled': next_enabled, 'role': next_role,
                      'view_scope': next_view, 'dispatch_scope': next_dispatch},
            'handover': body.handover_mode, 'handover_count': handed,
        })
        db.commit()
        updated_views = _member_views(db, cfg, _candidates(db, cfg))
        updated = next((view for view in updated_views if view['id'] == identifier), None)
        return {'item': updated, 'handover_count': handed}

    @app.post(prefix + '/members/{identifier}/delegate/revoke')
    def revoke_delegate(identifier: str, body: DelegateRevoke, user=Depends(admin_user), db=Depends(m.dbdep)):
        """Commit a versioned delegate revocation and handover before reconciling tile visibility."""
        cfg, ctl, scope, grant = _admin(db, user)
        db.execute(text('BEGIN IMMEDIATE'))
        candidates = _candidates(db, cfg)
        item = next((candidate for candidate in candidates if candidate['id'] == identifier), None)
        if item is None:
            _problem('ADMIN_MEMBER_UNKNOWN', 404)
        if identifier == _owner_id(cfg):
            _problem('ADMIN_OWNER_READ_ONLY', 403)
        row, value = _delegate_row(db, cfg, identifier)
        if row is None:
            _problem('ADMIN_DELEGATE_NOT_FOUND', 404)
        current_version = row.version
        if value.get('enabled') is not True:
            # A retried confirmation is a no-op.  The grant row version is the
            # primary key; the audit replay lookup covers a retry that raced a
            # later operator grant/revoke cycle.
            if _revoke_replay(db, row.id, body.idempotency_key) is not None \
                    or body.version == current_version:
                db.commit()
                visibility = (_revoke_visibility(cfg, user, row.id, value.get('actor_id'))
                              if value.get('visibility_pending') is True
                              else {'state': 'synced'})
                updated_views = _member_views(db, cfg, _candidates(db, cfg))
                updated = next((view for view in updated_views if view['id'] == identifier), None)
                return {'item': updated, 'handover_count': 0,
                        'review_ref': value.get('review_ref'), 'already_revoked': True,
                        'visibility': visibility}
            _problem('ADMIN_VERSION_CONFLICT', 409)
        if body.version != current_version:
            _problem('ADMIN_VERSION_CONFLICT', 409)
        open_rows = _open_tasks(db, identifier)
        if open_rows and not body.handover_mode:
            _problem('ADMIN_MEMBER_HAS_OPEN_TASKS', 409, {
                'open_tasks': len(open_rows),
                'task_ids': [task.id for task in open_rows],
                'hint': '请选择“保留现有任务”或“交接给其他成员”。',
            })
        if open_rows and body.handover_mode == 'reassign' and (
                not body.handover_to or body.handover_to == identifier):
            _problem('ADMIN_MEMBER_TARGET_INVALID', 422)
        try:
            from app.personal_auth import policy as read_policy
            from app.personal_policy import PolicyError, authorization_commit, scope_hash
            with authorization_commit(m.settings.state_dir):
                fresh, fresh_ctl = read_policy()
                if fresh_ctl != ctl or scope_hash(fresh) != scope:
                    _problem('ADMIN_DELEGATE_SCOPE_CHANGED', 409)
                audit = m._new(db, 'audit', {
                    'event': 'personal_leader_revoke',
                    'actor': m.actor(user),
                    'resource_id': row.id,
                    'details': {
                        'member_id': identifier, 'member_name': item['name'],
                        'actor_id': value.get('actor_id'), 'grant_version': current_version,
                        'idempotency_key': body.idempotency_key, 'via': 'admin_center',
                    },
                })
                review_ref = 'admin-center:' + audit.id
                value['enabled'] = False
                value['review_ref'] = review_ref
                # The revoke is committed before any provider call.  A failed
                # removal leaves this durable marker for retry/reconcile.
                value['visibility_pending'] = True
                value['visibility_pending_at'] = now()
                value['visibility_pending_code'] = 'DINGTALK_VISIBILITY_SYNC_PENDING'
                m._cas(db, row, body.version, value)
                handed = 0
                if open_rows and body.handover_mode == 'reassign':
                    handed = _reassign(db, cfg, user, identifier, body.handover_to, open_rows)
                audit_value = unpack(audit)
                audit_value['details'].update({
                    'review_ref': review_ref, 'grant_version': row.version,
                    'handover': body.handover_mode, 'handover_count': handed,
                })
                m._cas(db, audit, audit.version, audit_value)
                _audit(db, user, 'delegate_revoked', item['name'] + ' · 负责人权限已撤销',
                       identifier, {'grant_version': row.version, 'review_ref': review_ref,
                                    'handover': body.handover_mode, 'handover_count': handed})
                _scope_cache_clear(db)
                # This request authenticated as the owner (or a delegate) and the
                # middleware pinned the pre-revoke grant snapshot.  The revoke is
                # the authorization change those guards protect, so drop the
                # stale guard instead of failing the commit it just performed.
                db.info.pop('delegate_grant_guard', None)
                db.info.pop('pair_owner_revision', None)
                db.commit()
        except Problem:
            db.rollback()
            raise
        except PolicyError:
            db.rollback()
            _problem('AUTHORIZATION_COMMIT_BUSY', 503)
        visibility = _revoke_visibility(cfg, user, row.id, value.get('actor_id'))
        updated_views = _member_views(db, cfg, _candidates(db, cfg))
        updated = next((view for view in updated_views if view['id'] == identifier), None)
        return {'item': updated, 'handover_count': handed,
                'review_ref': review_ref, 'already_revoked': False,
                'visibility': visibility}

    @app.post(prefix + '/members/{identifier}/delegate/grant')
    def grant_delegate(identifier: str, body: DelegateGrant, user=Depends(admin_user), db=Depends(m.dbdep)):
        """Align tile visibility, revalidate the grant, and compensate visibility on commit failure."""
        cfg, ctl, scope, grant = _admin(db, user)
        from app.personal_policy import PolicyError, authorization_commit, scope_hash
        db.execute(text('BEGIN IMMEDIATE'))
        try:
            plan = _grant_plan(db, cfg, identifier, body)
            db.commit()
        except Problem:
            db.rollback()
            raise
        except app_visibility.VisibilityError as error:
            db.rollback()
            _problem(error.code, error.status, error.details, error.message)
        if plan['already']:
            updated_views = _member_views(db, cfg, _candidates(db, cfg))
            updated = next((view for view in updated_views if view['id'] == identifier), None)
            return {'item': updated, 'slot': plan['slot'],
                    'review_ref': plan['review_ref'], 'already_granted': True,
                    'visibility': {'state': 'synced', 'changed': False}}
        visibility = None
        try:
            with app_visibility.lock(m.settings.state_dir):
                visibility = app_visibility.align(
                    cfg, m.settings.state_dir,
                    add_native=(plan['native'],), _locked=True)
                # Provider I/O happened outside the DB write transaction; revalidate its preflight snapshot.
                db.execute(text('BEGIN IMMEDIATE'))
                try:
                    fresh = _grant_plan(db, cfg, identifier, body)
                    if fresh['already']:
                        db.commit()
                        updated_views = _member_views(db, cfg, _candidates(db, cfg))
                        updated = next((view for view in updated_views if view['id'] == identifier), None)
                        return {'item': updated, 'slot': fresh['slot'],
                                'review_ref': fresh['review_ref'],
                                'already_granted': True,
                                'visibility': {'state': 'synced',
                                               'changed': bool(visibility.get('changed'))}}
                    if fresh['slot'] != plan['slot'] or fresh['version'] != plan['version'] \
                            or fresh['native'] != plan['native']:
                        db.rollback()
                        _problem('ADMIN_VERSION_CONFLICT', 409)
                    item, own = fresh['item'], fresh['own']
                    actor, slot, person = fresh['actor'], fresh['slot'], fresh['person']
                    from app.delegate_grant import KIND, key
                    from app.personal_auth import policy as read_policy
                    with authorization_commit(m.settings.state_dir):
                        fresh_policy, fresh_ctl = read_policy()
                        if fresh_ctl != ctl or scope_hash(fresh_policy) != scope:
                            _problem('ADMIN_DELEGATE_SCOPE_CHANGED', 409)
                        audit = m._new(db, 'audit', {
                            'event': 'personal_leader_grant',
                            'actor': m.actor(user),
                            'resource_id': own[1].id if own is not None else None,
                            'details': {
                                'member_id': identifier, 'member_name': item['name'],
                                'actor_id': actor, 'slot': slot,
                                'grant_version': own[1].version if own is not None else 0,
                                'idempotency_key': body.idempotency_key, 'via': 'admin_center',
                            },
                        })
                        review_ref = 'admin-center:' + audit.id
                        if own is not None:
                            next_value = dict(own[2])
                            next_value.update({'enabled': True, 'actor_id': actor,
                                               'name': person.get('name') or item['name'],
                                               'review_ref': review_ref})
                            for stale in ('visibility_pending', 'visibility_pending_at',
                                          'visibility_pending_code'):
                                next_value.pop(stale, None)
                            next_value['visibility_synced_at'] = now()
                            m._cas(db, own[1], body.version, next_value)
                            row = own[1]
                        else:
                            row = m._new(db, KIND, {
                                'enabled': True, 'actor_id': actor,
                                'name': person.get('name') or item['name'],
                                'review_ref': review_ref,
                                'visibility_synced_at': now(),
                            }, key(cfg, slot))
                        audit_value = unpack(audit)
                        audit_value['resource_id'] = row.id
                        audit_value['details'].update({'review_ref': review_ref,
                                                       'grant_version': row.version})
                        m._cas(db, audit, audit.version, audit_value)
                        _audit(db, user, 'delegate_granted', item['name'] + ' · 负责人权限已授予',
                               identifier, {'grant_version': row.version, 'review_ref': review_ref,
                                            'slot': slot,
                                            'visibility': {'added': visibility.get('added', 0),
                                                           'removed': visibility.get('removed', 0)}})
                        _scope_cache_clear(db)
                        # The request authenticated as the owner and the grant itself is
                        # the authorization change, so discard any pre-change guard.
                        db.info.pop('delegate_grant_guard', None)
                        db.info.pop('pair_owner_revision', None)
                        db.commit()
                except BaseException:
                    db.rollback()
                    raise
        except PolicyError:
            db.rollback()
            if _visibility_target_added(visibility):
                _compensate_visibility(cfg, user, plan.get('actor'))
            _problem('AUTHORIZATION_COMMIT_BUSY', 503)
        except Problem as error:
            db.rollback()
            if _visibility_target_added(visibility, error):
                _compensate_visibility(cfg, user, plan.get('actor'))
            raise
        except app_visibility.VisibilityError as error:
            db.rollback()
            if _visibility_target_added(visibility, error):
                _compensate_visibility(cfg, user, plan.get('actor'))
            _problem(error.code, error.status, error.details, error.message)
        except Exception as error:
            db.rollback()
            if _visibility_target_added(visibility, error):
                _compensate_visibility(cfg, user, plan.get('actor'))
            raise
        updated_views = _member_views(db, cfg, _candidates(db, cfg))
        updated = next((view for view in updated_views if view['id'] == identifier), None)
        return {'item': updated, 'slot': slot, 'review_ref': review_ref,
                'already_granted': False,
                'visibility': {'state': 'synced',
                               'changed': bool(visibility.get('changed'))}}

    @app.post(prefix + '/members/bulk')
    def bulk_members(body: MembersBulk, user=Depends(admin_user), db=Depends(m.dbdep)):
        """Atomically enable or disable selected members, handling required unfinished-task handovers."""
        cfg, ctl, scope, grant = _admin(db, user)
        if len(set(body.ids)) != len(body.ids):
            _problem('ADMIN_INVALID_FILTER', 422, {'field': 'ids'})
        db.execute(text('BEGIN IMMEDIATE'))
        candidates = {candidate['id']: candidate for candidate in _candidates(db, cfg)}
        owner = _owner_id(cfg)
        if owner in body.ids:
            _problem('ADMIN_OWNER_READ_ONLY', 403)
        if body.action == 'enable' and any(member_employment.blocked(db, identifier) for identifier in body.ids):
            _problem('MEMBER_DEPARTED', 409)
        delegates = _delegate_ids(db, cfg)
        if any(identifier in delegates for identifier in body.ids):
            _problem('ADMIN_DELEGATE_READ_ONLY', 403)
        unknown = [identifier for identifier in body.ids if identifier not in candidates]
        if unknown:
            _problem('ADMIN_MEMBER_UNKNOWN', 404, {'ids': unknown})
        transitions = [identifier for identifier in body.ids
                       if body.action == 'disable' and _policy(db, identifier)['enabled']]
        open_total = sum(len(_open_tasks(db, identifier)) for identifier in transitions)
        if body.action == 'disable' and open_total and not body.handover_mode:
            _problem('ADMIN_MEMBER_HAS_OPEN_TASKS', 409, {'open_tasks': open_total})
        if body.action == 'disable' and open_total and body.handover_mode == 'reassign':
            if not body.handover_to or body.handover_to in body.ids:
                _problem('ADMIN_MEMBER_TARGET_INVALID', 422)
        updated = []
        handed = 0
        for identifier in body.ids:
            row = _policy_row(db, identifier)
            current = _policy(db, identifier)
            data = {'enabled': body.action == 'enable', 'role': current['role'],
                    'view_scope': current['view_scope'],
                    'dispatch_scope': current['dispatch_scope'], 'note': current['note']}
            _save_policy(db, cfg, scope, user, identifier, data, row)
            open_rows = _open_tasks(db, identifier)
            if body.action == 'disable' and open_rows and body.handover_mode == 'reassign' and current['enabled']:
                handed += _reassign(db, cfg, user, identifier, body.handover_to, open_rows)
            updated.append({'id': identifier, 'name': candidates[identifier]['name']})
        _audit(db, user, 'members_bulk_' + body.action,
               f'批量{"开通" if body.action == "enable" else "停用"} {len(updated)} 人', None,
               {'ids': body.ids, 'handover': body.handover_mode, 'handover_count': handed})
        db.commit()
        return {'updated': updated, 'handover_count': handed}

    @app.get(prefix + '/members/{identifier}')
    def member_detail(identifier: str, user=Depends(admin_user), db=Depends(m.dbdep)):
        """Return a member permission view, up to 20 open tasks, and recent admin history."""
        cfg, ctl, scope, grant = _admin(db, user)
        candidates = _candidates(db, cfg)
        item = next((candidate for candidate in candidates if candidate['id'] == identifier), None)
        if item is None:
            _problem('ADMIN_MEMBER_UNKNOWN', 404)
        view = next(view for view in _member_views(db, cfg, candidates) if view['id'] == identifier)
        tasks = []
        for row in _open_tasks(db, identifier)[:20]:
            value = unpack(row)
            tasks.append({'id': row.id, 'title': value.get('title'),
                          'status': value.get('status'), 'due_at': value.get('due_at')})
        history = []
        for row in db.scalars(select(Record).where(Record.organization_id == ORG, Record.kind == AUDIT)
                              .order_by(Record.created_at.desc())):
            value = unpack(row)
            if value.get('target_id') == identifier:
                history.append({'at': row.created_at, 'action': value.get('action'),
                                'summary': value.get('summary')})
            if len(history) >= 20:
                break
        return {'item': view, 'open_tasks': tasks, 'history': history}

    # --------------------------------------------------------------------- tasks
    @app.get(prefix + '/tasks.csv')
    def tasks_csv(days: int = Query(7, ge=1, le=14), department: str = Query('', max_length=80),
                  status: str = Query('all', max_length=24), query: str = Query('', max_length=200),
                  user=Depends(admin_user), db=Depends(m.dbdep)):
        """Export filtered recent task summaries with a row cap and an admin audit entry."""
        cfg, ctl, scope, grant = _admin(db, user)
        now_at = datetime.now(timezone.utc)
        recordings = _recording_index(db)
        attachments = _attachment_counts(db)
        rows = []
        for row, value in _task_records(db):
            view = _task_view(row, value, recordings, attachments)
            if _task_matches(view, days=days, department=department, status=status, query=query, now_at=now_at):
                rows.append(view)
        if len(rows) > 5000:
            _problem('ADMIN_EXPORT_TOO_LARGE', 413, {'total': len(rows)})
        _audit(db, user, 'export_tasks', f'导出任务 {len(rows)} 项', None, {'count': len(rows), 'days': days})
        db.commit()
        return _csv('A1-任务数据.csv', ['编号', '任务', '类型', '执行人', '部门', '状态', '截止时间', '创建时间'],
                    [[v['id'], v['title'], v['kind'], v['person_name'] or '', v['department'] or '',
                      v['status_label'], v['due_at'] or '', v['created_at']] for v in rows])

    @app.get(prefix + '/tasks')
    def tasks(days: int = Query(7, ge=1, le=14), department: str = Query('', max_length=80),
              status: str = Query('all', max_length=24), query: str = Query('', max_length=200),
              scope: str = 'all',
              page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
              user=Depends(admin_user), db=Depends(m.dbdep)):
        """Return paginated tasks and summaries for the selected active or archived scope."""
        _admin(db, user)
        archived = m.scope_archived(scope)
        now_at = datetime.now(timezone.utc)
        recordings = _recording_index(db)
        attachments = _attachment_counts(db)
        rows = []
        all_views = []
        for row, value in _task_records(db, archived=archived):
            view = _task_view(row, value, recordings, attachments)
            all_views.append(view)
            # History is the complete archived set: the 1-14 day recency filter
            # only applies to current (all/active) work.  Paging keeps it small.
            match_days = None if archived is True else days
            if _task_matches(view, days=match_days, department=department, status=status, query=query, now_at=now_at):
                rows.append(view)
        items, total = _paginate(rows, page, page_size)
        window = all_views if archived is True else [
            view for view in all_views
            if (_parse(view['created_at']) or now_at) >= now_at - timedelta(days=days)]
        return {
            'items': items, 'total': total, 'page': page, 'page_size': page_size,
            'summary': {
                'created': len(window),
                'in_progress': sum(view['status'] == 'in_progress' for view in window),
                'awaiting_acceptance': sum(view['status'] == 'awaiting_acceptance' for view in window),
                'overdue': sum(view['overdue'] for view in window),
            },
            'departments': sorted({view['department'] for view in all_views if view['department']}),
        }

    @app.get(prefix + '/tasks/{identifier}')
    def task_detail(identifier: str, user=Depends(admin_user), db=Depends(m.dbdep)):
        """Return business task details only after organization, kind, and source validation."""
        _admin(db, user)
        row = db.get(Record, identifier)
        if row is None or row.organization_id != ORG or row.kind not in ('task', 'task_request'):
            _problem('NOT_FOUND', 404)
        value = unpack(row)
        if value.get('source_kind') != m.SOURCE:
            _problem('NOT_FOUND', 404)
        return _task_detail(db, row, value, user)

    @app.post(prefix + '/tasks/{identifier}/archive')
    def archive_task(identifier: str, body: m.KeyedVersion, user=Depends(admin_user),
                     db=Depends(m.dbdep)):
        """Idempotently apply organization archival and commit its response with the mutation."""
        _admin(db, user)
        row = _admin_task_row(db, identifier)
        key, signature, replay = m._request(db, user, 'admin-archive:' + identifier, body)
        # Replay the stored response before mutating so repeated confirmations remain idempotent.
        if replay is not None:
            return replay
        changed = m.archive_mutate(db, row, user, body, True, org=True)
        if changed:
            _audit(db, user, 'task_archived', '归档任务', identifier,
                   {'status': unpack(row).get('status')})
        response = {'item': _task_view(row, unpack(row), _recording_index(db), _attachment_counts(db)),
                    'archived': True}
        m._new(db, 'mvp_idempotency', {'signature': signature, 'response': response}, key)
        db.commit()
        return response

    @app.post(prefix + '/tasks/{identifier}/restore')
    def restore_task(identifier: str, body: m.KeyedVersion, user=Depends(admin_user),
                     db=Depends(m.dbdep)):
        """Idempotently remove organization archival and commit its response with the mutation."""
        _admin(db, user)
        row = _admin_task_row(db, identifier)
        key, signature, replay = m._request(db, user, 'admin-restore:' + identifier, body)
        # Replay the stored response before mutating so repeated confirmations remain idempotent.
        if replay is not None:
            return replay
        changed = m.archive_mutate(db, row, user, body, False, org=True)
        if changed:
            _audit(db, user, 'task_restored', '恢复任务', identifier,
                   {'status': unpack(row).get('status')})
        response = {'item': _task_view(row, unpack(row), _recording_index(db), _attachment_counts(db)),
                    'archived': False}
        m._new(db, 'mvp_idempotency', {'signature': signature, 'response': response}, key)
        db.commit()
        return response

    @app.get(prefix + '/export/tasks.csv')
    def export_tasks_csv(scope: str = 'all', date_from: str | None = Query(None, alias='from'),
                         date_to: str | None = Query(None, alias='to'), user=Depends(admin_user)):
        """Prepare an admin task export and return the task-export module response."""
        from app import task_export
        params = task_export.prepare(user, 'admin', scope=scope, date_from=date_from, date_to=date_to)
        return task_export.response(params, user)

    # -------------------------------------------------------- dispatch quality
    @app.get(prefix + '/dispatch-quality.csv')
    def quality_csv(days: int = Query(7, ge=1, le=14), reason: str = Query('all', max_length=24),
                    outcome: str = Query('all', max_length=24), user=Depends(admin_user),
                    db=Depends(m.dbdep)):
        """Export filtered recordings that did not dispatch directly, with a size cap and audit."""
        _admin(db, user)
        rows = _quality_rows(db)
        window = [row for row in rows if (_parse(row['created_at']) or datetime.now(timezone.utc)) >= datetime.now(timezone.utc) - timedelta(days=days)]
        cases = [row for row in window if row['outcome'] != 'direct'
                 and (outcome != 'all' or row['outcome'] != 'processing')
                 and (reason == 'all' or row['reason_key'] == reason)
                 and (outcome == 'all' or row['outcome'] == outcome)]
        if len(cases) > 5000:
            _problem('ADMIN_EXPORT_TOO_LARGE', 413, {'total': len(cases)})
        _audit(db, user, 'export_dispatch_cases', f'导出录音案例 {len(cases)} 条', None, {'count': len(cases)})
        db.commit()
        return _csv('A1-录音未直接成功.csv',
                    ['录音编号', '日期', '发起人', '首次原因', '当前结果', '失败环节', '代码', '通知状态'],
                    [[row['id'], row['date'], row['person'] or '', row['reason_label'],
                      row['outcome_label'], row['phase'] or '', row['code'] or '',
                      {'failed': '通知失败', 'unknown': '通知待核对', 'accepted': '通知已接受',
                       'pending': '通知待发送', 'none': '无外部通知'}[row['notification']]] for row in cases])

    @app.get(prefix + '/dispatch-quality')
    def dispatch_quality(days: int = Query(7, ge=1, le=14), reason: str = Query('all', max_length=24),
                         outcome: str = Query('all', max_length=24), page: int = Query(1, ge=1),
                         page_size: int = Query(50, ge=1, le=100),
                         user=Depends(admin_user), db=Depends(m.dbdep)):
        """Return quality metrics, filtered cases, notification issues, and daily trends."""
        _admin(db, user)
        rows = _quality_rows(db)
        now_at = datetime.now(timezone.utc)
        window = [row for row in rows if (_parse(row['created_at']) or now_at) >= now_at - timedelta(days=days)]
        metrics = _quality_metrics(window)
        cases = [row for row in window if row['outcome'] != 'direct'
                 and (outcome != 'all' or row['outcome'] != 'processing')
                 and (reason == 'all' or row['reason_key'] == reason)
                 and (outcome == 'all' or row['outcome'] == outcome)]
        items, total = _paginate(cases, page, page_size)
        notifications = [{
            'id': row['id'], 'date': row['date'], 'person': row['person'],
            'state': row['notification'], 'outcome_label': row['outcome_label'],
            'resource_ids': row['resource_ids'],
        } for row in window if row['notification'] in ('failed', 'unknown')]
        return {
            'window_days': days, 'metrics': metrics, 'trend': _quality_trend(window, days),
            'cases': {'items': items, 'total': total, 'page': page, 'page_size': page_size},
            'notifications': notifications,
            'reasons': [{'key': key, 'label': label} for key, label in REASON_LABELS.items()],
            'notes': [
                '分母为已结束首次处理的录音；处理中与已取消不计入。',
                '人工补全后的成功不回填首次成功率；通知状态独立统计。',
                '当前任务引擎按事务创建，不存在业务部分成功；多任务录音单独计数。',
            ],
            'partial_supported': False,
        }

    @app.get(prefix + '/dispatch-quality/cases/{identifier}')
    def quality_case(identifier: str, user=Depends(admin_user), db=Depends(m.dbdep)):
        """Return one visible recording case with its processing history and suggested follow-up."""
        _admin(db, user)
        row = db.get(Record, identifier)
        if row is None or row.organization_id != ORG or row.kind != 'leader_recording':
            _problem('NOT_FOUND', 404)
        rows = {item['id']: item for item in _quality_rows(db)}
        item = rows.get(identifier)
        if item is None:
            _problem('NOT_FOUND', 404)
        value = unpack(row)
        flow = value.get('workflow') or {}
        input_value = {}
        if value.get('input_id'):
            input_row = db.get(Record, value['input_id'])
            if input_row is not None and input_row.kind == 'input':
                input_value = unpack(input_row)
        history = []
        for entry in input_value.get('instruction_history') or []:
            history.append({'at': entry.get('changed_at'), 'kind': 'instruction_updated',
                            'text': entry.get('text'), 'actor': entry.get('changed_by')})
        selection = flow.get('person_selection')
        if selection:
            history.append({'at': selection.get('created_at'), 'kind': 'person_selection',
                            'state': selection.get('state'), 'mention': selection.get('mention')})
        for key in ('queued_at', 'process_started_at', 'asr_finished_at'):
            if flow.get(key):
                history.append({'at': flow[key], 'kind': key, 'text': None, 'actor': None})
        history.sort(key=lambda item: item.get('at') or '', reverse=True)
        return {
            **item,
            'suggestion': SUGGESTIONS[item['reason_key']],
            'history': history,
            'tasks': [{'id': task_id, 'title': item['titles'][index] if index < len(item['titles']) else None}
                      for index, task_id in enumerate(item['resource_ids'])],
            'audio_available': bool(value.get('sha256')) and not value.get('deleted'),
            'notification': item['notification'],
        }

    # ------------------------------------------------------------------- storage
    @app.get(prefix + '/storage.csv')
    def storage_csv(days: int = Query(7, ge=1, le=14), category: str = Query('all', max_length=16),
                    user=Depends(admin_user), db=Depends(m.dbdep)):
        """Export server media inventory metadata with a row cap and audit entry."""
        _admin(db, user)
        items = _storage_items(db)
        if category and category != 'all':
            items = [item for item in items if item['category'] == category]
        if len(items) > 5000:
            _problem('ADMIN_EXPORT_TOO_LARGE', 413, {'total': len(items)})
        _audit(db, user, 'export_storage', f'导出文件清单 {len(items)} 个', None, {'count': len(items)})
        db.commit()
        return _csv('A1-文件占用.csv', ['编号', '名称', '类型', '状态', '大小(字节)', '所属人', '时间', '关联任务', '可清理'],
                    [[item['id'], item['name'], item['category'], item['state'], item['bytes'],
                      item['owner'] or '', item['at'] or '', item['task_id'] or '',
                      '是' if item['eligible'] else '否'] for item in items])

    @app.get(prefix + '/storage')
    def storage(days: int = Query(7, ge=1, le=14), category: str = Query('all', max_length=16),
                eligible: bool = Query(False), page: int = Query(1, ge=1),
                page_size: int = Query(50, ge=1, le=100), user=Depends(admin_user),
                db=Depends(m.dbdep)):
        """Return paginated media inventory, storage totals, trends, and cleanup revision."""
        _admin(db, user)
        items = _storage_items(db)
        totals, counts = _storage_totals(items)
        filtered = [item for item in items if (category == 'all' or item['category'] == category)
                    and (not eligible or item['eligible'])]
        paged, total = _paginate(filtered, page, page_size)
        reclaimable = [item for item in items if item['eligible']]
        disk = None
        folder = _media_dir()
        try:
            import shutil
            usage = shutil.disk_usage(folder if folder.is_dir() else m.settings.state_dir)
            disk = {'total': usage.total, 'free': usage.free, 'used': usage.used}
        except OSError:
            pass
        return {
            'totals': totals, 'counts': counts,
            'items': paged, 'total': total, 'page': page, 'page_size': page_size,
            'trend': _storage_trend(items, days),
            'cleanup': {'count': len(reclaimable), 'bytes': sum(item['bytes'] for item in reclaimable),
                        'revision': _cleanup_revision(items)},
            'disk': disk,
            'notes': [
                '仅统计服务端文件，不代表手机或钉钉本机缓存。',
                '业务关联附件与原始录音永久只读；只清理过期临时文件、已解除关联文件和超时上传残留。',
            ],
        }

    @app.post(prefix + '/storage/cleanup')
    def cleanup(body: Cleanup, user=Depends(admin_user), db=Depends(m.dbdep)):
        """Validate cleanup eligibility, mark pending work, delete files, and finalize matching tokens."""
        _admin(db, user)
        folder = _media_dir()
        if not folder.is_dir() or folder.is_symlink():
            _problem('ADMIN_STORAGE_CHANGED', 409)
        db.execute(text('BEGIN IMMEDIATE'))
        current = {item['id']: item for item in _storage_items(db)}
        # Reject stale previews before marking or deleting any selected file.
        if body.revision != _cleanup_revision(list(current.values())):
            db.rollback()
            _problem('ADMIN_STORAGE_CHANGED', 409)
        targets = []
        for identifier in body.ids:
            item = current.get(identifier)
            if item is None or not item['eligible']:
                _problem('ADMIN_CLEANUP_NOT_ALLOWED', 422, {'id': identifier})
            if identifier.startswith('orphan:') and not body.include_orphans:
                _problem('ADMIN_CLEANUP_NOT_ALLOWED', 422, {'id': identifier})
            targets.append(item)
        # Persist pending state first so filesystem failures leave recoverable cleanup work.
        token = m.uid()
        for item in targets:
            if item['id'].startswith('orphan:'):
                continue
            row = db.get(Record, item['id'])
            if row is None or row.organization_id != ORG or row.kind != 'task_attachment':
                _problem('ADMIN_CLEANUP_NOT_ALLOWED', 422, {'id': item['id']})
            value = unpack(row)
            if value.get('state') == 'linked':
                _problem('ADMIN_CLEANUP_NOT_ALLOWED', 422, {'id': item['id']})
            value.update(state='cleanup_pending', cleanup_token=token, cleanup_started_at=now())
            m._cas(db, row, row.version, value)
        db.commit()

        removed = []
        failed = []
        for item in targets:
            name = item['storage_name']
            if not (ATTACHMENT_FILE.fullmatch(name or '') or TEMP_FILE.match(name or '')):
                failed.append({'id': item['id'], 'code': 'ADMIN_CLEANUP_NOT_ALLOWED'})
                continue
            path = folder / name
            try:
                if not path.is_file() or path.is_symlink():
                    failed.append({'id': item['id'], 'code': 'ADMIN_FILE_MISSING'})
                    continue
                if not item['id'].startswith('orphan:') and item['bytes'] and path.stat().st_size != item['bytes']:
                    failed.append({'id': item['id'], 'code': 'ADMIN_FILE_CHANGED'})
                    continue
                path.unlink()
                removed.append(item)
            except OSError:
                failed.append({'id': item['id'], 'code': 'ADMIN_FILE_UNAVAILABLE'})

        db.execute(text('BEGIN IMMEDIATE'))
        for item in removed:
            if item['id'].startswith('orphan:'):
                continue
            row = db.get(Record, item['id'])
            if row is None:
                continue
            value = unpack(row)
            # Only this cleanup attempt may finalize the row; a newer attempt owns its own token.
            if value.get('state') != 'cleanup_pending' or value.get('cleanup_token') != token:
                continue
            value.update(state='cleaned', cleaned_at=now(), cleaned_bytes=item['bytes'])
            value.pop('cleanup_token', None)
            m._cas(db, row, row.version, value)
        _audit(db, user, 'storage_cleanup',
               f'清理 {len(removed)} 个文件，释放 {sum(item["bytes"] for item in removed)} 字节',
               None, {'ids': [item['id'] for item in removed], 'failed': failed,
                      'bytes': sum(item['bytes'] for item in removed),
                      'protected': 'linked attachments and recordings are never eligible'})
        db.commit()
        return {'removed': len(removed), 'bytes': sum(item['bytes'] for item in removed),
                'failed': failed, 'protected_unchanged': True}

    # ------------------------------------------------------------------ settings
    @app.get(prefix + '/archive-settings')
    def archive_settings(user=Depends(admin_user), db=Depends(m.dbdep)):
        """Return the effective automatic archive period, activation anchor, and supported limits."""
        _admin(db, user)
        value = _settings(db)
        days = value['auto_archive_days']
        return {'version': value['version'], 'auto_archive_days': days,
                'auto_archive_effective_at': value['auto_archive_effective_at'],
                'default_days': 90, 'minimum_days': 30, 'maximum_days': 365,
                'enabled': days is not None}

    @app.put(prefix + '/archive-settings')
    def save_archive_settings(body: ArchiveSettingsBody, user=Depends(admin_user),
                              db=Depends(m.dbdep)):
        """Save versioned archive settings while preserving other admin settings."""
        cfg, ctl, scope, grant = _admin(db, user)
        days = body.auto_archive_days
        if days is not None and not 30 <= days <= 365:
            _problem('ADMIN_INVALID_FILTER', 422, {'field': 'auto_archive_days'})
        db.execute(text('BEGIN IMMEDIATE'))
        row = _settings_row(db)
        current = _settings(db)
        if body.version != current['version']:
            _problem('ADMIN_VERSION_CONFLICT', 409)
        effective_at = current['auto_archive_effective_at']
        if days is None:
            effective_at = None
        elif current['auto_archive_days'] is None or not effective_at:
            # Enabling (or the first save) starts the non-retroactive window now.
            effective_at = now()
        value = {
            'require_approval': current['require_approval'],
            'new_member_role': current['new_member_role'],
            'new_member_view_scope': current['new_member_view_scope'],
            'new_member_dispatch_scope': current['new_member_dispatch_scope'],
            'note': current['note'],
            'approval_baseline_at': current['approval_baseline_at'],
            'auto_archive_days': days,
            'auto_archive_effective_at': effective_at,
            'updated_at': now(), 'updated_by': m.actor(user),
            'organization_id': cfg['organization_id'], 'owner_scope_sha256': scope,
        }
        if row is None:
            _record(db, SETTINGS, value, 'settings')
        else:
            m._cas(db, row, row.version, value)
        _scope_cache_clear(db)
        _audit(db, user, 'archive_setting_saved', '保存自动归档设置', None,
               {'auto_archive_days': days})
        db.commit()
        value = _settings(db)
        return {'saved': True, 'version': value['version'],
                'auto_archive_days': value['auto_archive_days'],
                'auto_archive_effective_at': value['auto_archive_effective_at'],
                'default_days': 90, 'minimum_days': 30, 'maximum_days': 365,
                'enabled': value['auto_archive_days'] is not None}

    @app.get(prefix + '/settings')
    def settings(user=Depends(admin_user), db=Depends(m.dbdep)):
        """Return editable member defaults and read-only directory, timing, and push configuration."""
        cfg, ctl, scope, grant = _admin(db, user)
        value = _settings(db)
        state = _directory_state(db)
        try:
            from app.owner_push import policy as push_policy
            _, _, push = push_policy()
            notification = {'configured': push.get('enabled') is True, 'code': push.get('code'),
                            'allowed_events': push.get('allowed_events'),
                            'per_role_limit': push.get('per_role_limit'),
                            'expires_at': push.get('expires_at'), 'source': 'private_owner_push_policy',
                            'editable': False}
        except Exception:
            notification = {'configured': False, 'code': 'POLICY_UNAVAILABLE', 'editable': False}
        return {
            'version': value['version'], 'require_approval': value['require_approval'],
            'new_member_role': value['new_member_role'],
            'new_member_view_scope': value['new_member_view_scope'],
            'new_member_dispatch_scope': value['new_member_dispatch_scope'],
            'note': value['note'], 'approval_baseline_at': value['approval_baseline_at'],
            'auto_archive_days': value['auto_archive_days'],
            'editable': {'require_approval': True, 'new_member_role': True,
                         'new_member_view_scope': False, 'new_member_dispatch_scope': True,
                         'auto_archive_days': False,
                         'time_defaults': False, 'notifications': False, 'directory': False},
            'time_defaults': {
                'work_start': '09:00', 'lunch': '12:00', 'afternoon': '17:00',
                'evening': '20:00', 'lunch_before': '11:30', 'lunch_during': '12:30',
                'lunch_after': '13:00', 'end_of_day': '23:59',
                'source': 'work_time.py 代码规则', 'editable': False,
                'note': '明确钟点优先；过期不自动顺延。修改规则需要发布新版本。',
            },
            'notification': notification,
            'directory': {'state': (state['status'] or {}).get('state'),
                          'configured': state['configured'],
                          'counts': (state['status'] or {}).get('counts'),
                          'synced_at': (state['status'] or {}).get('synced_at'),
                          'expires_at': (state['status'] or {}).get('expires_at'),
                          'synthetic': (state['status'] or {}).get('simulation'),
                          'editable': False},
            'capabilities': {'reset_demo_data': False, 'local_simulation': False},
        }

    @app.put(prefix + '/settings')
    def save_settings(body: SettingsBody, user=Depends(admin_user), db=Depends(m.dbdep)):
        """Save versioned new-member defaults while preserving archive settings and auditing changes."""
        cfg, ctl, scope, grant = _admin(db, user)
        db.execute(text('BEGIN IMMEDIATE'))
        row = _settings_row(db)
        current = _settings(db)
        if body.version != current['version']:
            _problem('ADMIN_VERSION_CONFLICT', 409)
        value = {
            'require_approval': body.require_approval,
            'new_member_role': body.new_member_role,
            'new_member_view_scope': 'self',
            'new_member_dispatch_scope': body.new_member_dispatch_scope,
            'note': body.note,
            'approval_baseline_at': current['approval_baseline_at'],
            'auto_archive_days': current['auto_archive_days'],
            'auto_archive_effective_at': current['auto_archive_effective_at'],
            'updated_at': now(), 'updated_by': m.actor(user),
            'organization_id': cfg['organization_id'], 'owner_scope_sha256': scope,
        }
        if body.require_approval and not current['approval_baseline_at']:
            value['approval_baseline_at'] = now()
            # Do not turn previously implicit defaults into permanent grants.
        if row is None:
            _record(db, SETTINGS, value, 'settings')
        else:
            m._cas(db, row, row.version, value)
        _scope_cache_clear(db)
        _audit(db, user, 'settings_saved', '保存管理设置', None, {
            'require_approval': body.require_approval,
            'new_member_role': body.new_member_role,
            'new_member_dispatch_scope': body.new_member_dispatch_scope,
        })
        db.commit()
        return {'saved': True, 'version': _settings(db)['version']}

    # --------------------------------------------------------------------- audit
    @app.get(prefix + '/audit.csv')
    def audit_csv(category: str = Query('admin', max_length=16), query: str = Query('', max_length=200),
                  user=Depends(admin_user), db=Depends(m.dbdep)):
        """Export filtered admin or business audit entries with a row cap and export audit."""
        _admin(db, user)
        rows = _audit_rows(db, category)
        if query:
            needle = query.strip().casefold()
            rows = [row for row in rows if needle in m.canonical(row).casefold()]
        if len(rows) > 5000:
            _problem('ADMIN_EXPORT_TOO_LARGE', 413, {'total': len(rows)})
        _audit(db, user, 'export_audit', f'导出记录 {len(rows)} 条', None, {'count': len(rows), 'category': category})
        db.commit()
        return _csv('A1-操作记录.csv', ['时间', '类别', '动作', '摘要', '操作人', '对象'],
                    [[row['at'], row['category'], row['action'], row['summary'],
                      (row.get('actor') or {}).get('name') or '', row.get('target_id') or ''] for row in rows])

    @app.get(prefix + '/audit')
    def audit(category: str = Query('admin', max_length=16), query: str = Query('', max_length=200),
              page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
              user=Depends(admin_user), db=Depends(m.dbdep)):
        """Return paginated admin or business audit history matching the requested category and text."""
        _admin(db, user)
        rows = _audit_rows(db, category)
        if query:
            needle = query.strip().casefold()
            rows = [row for row in rows if needle in m.canonical(row).casefold()]
        items, total = _paginate(rows, page, page_size)
        return {'items': items, 'total': total, 'page': page, 'page_size': page_size,
                'category': category}

    def _audit_rows(db, category):
        """Load the complete selected audit categories and merge them in reverse time order."""
        if category not in ('admin', 'business', 'all'):
            _problem('ADMIN_INVALID_FILTER', 422, {'field': 'category'})
        rows = []
        # No LIMIT: a silent 5000-row cutoff made /audit totals and audit.csv
        # wrong.  Columns are selected instead of whole ORM rows so a large
        # audit trail does not fill the session identity map.
        if category in ('admin', 'all'):
            for row_id, at, data in db.execute(
                    select(Record.id, Record.created_at, Record.data)
                    .where(Record.organization_id == ORG, Record.kind == AUDIT)
                    .order_by(Record.created_at.desc())):
                value = json.loads(data)
                rows.append({'id': row_id, 'at': at, 'category': 'admin',
                             'action': value.get('action'), 'summary': value.get('summary'),
                             'actor': value.get('actor'), 'target_id': value.get('target_id'),
                             'details': value.get('details')})
        if category in ('business', 'all'):
            for row_id, at, data in db.execute(
                    select(Record.id, Record.created_at, Record.data)
                    .where(Record.organization_id == ORG, Record.kind == 'audit')
                    .order_by(Record.created_at.desc())):
                value = json.loads(data)
                if value.get('source_kind') != m.SOURCE:
                    continue
                rows.append({'id': row_id, 'at': at, 'category': 'business',
                             'action': value.get('event'), 'summary': value.get('event'),
                             'actor': value.get('actor'), 'target_id': value.get('resource_id'),
                             'details': value.get('details')})
        rows.sort(key=lambda item: item['at'] or '', reverse=True)
        return rows

    from app.native_audio_probe import register as register_native_audio
    register_native_audio(app, admin_user)

    from app import admin_password
    admin_password.register(app)
    from app import admin_model
    admin_model.register(app, admin_user)
    from app import admin_ai_usage
    admin_ai_usage.register(app, admin_user)
    from app import user_feedback
    user_feedback.register_admin(app, admin_user)
    return {'assignable': assignable, 'member_access': member_access, 'observe_outcome': observe_outcome}


def _reassign(db, cfg, user, member_id, target_id, task_rows):
    """Reassign task rows to an eligible member, record histories, and queue instruction notices."""
    if not target_id or target_id == member_id:
        _problem('ADMIN_MEMBER_TARGET_INVALID', 422)
    if not assignable(db, target_id):
        _problem('ADMIN_MEMBER_TARGET_INVALID', 422)
    try:
        person = m.member(db, target_id)
    except m.HTTPException:
        _problem('ADMIN_MEMBER_TARGET_INVALID', 422)
    new_assignee = {'id': person['id'], 'name': person['name'],
                    'department': person.get('department'),
                    'identity_evidence': person.get('identity_evidence'),
                    'identity_organization_id': person.get('identity_organization_id')}
    if person.get('departments'):
        new_assignee['departments'] = person['departments']
    count = 0
    for row in task_rows:
        value = unpack(row)
        old = value.get('assignee') or {}
        value.setdefault('command_history', []).append({
            'at': now(), 'actor': m.actor(user), 'origin': 'admin_handover',
            'before': {'assignee': {'id': old.get('id'), 'name': old.get('name')}},
            'after': {'assignee': {'id': new_assignee['id'], 'name': new_assignee['name']}},
        })
        value.setdefault('handover_history', []).append({
            'at': now(), 'from': {'id': old.get('id'), 'name': old.get('name')},
            'to': {'id': new_assignee['id'], 'name': new_assignee['name']},
            'actor': m.actor(user),
        })
        value.update(assignee=new_assignee, updated_at=now())
        m._cas(db, row, row.version, value)
        from app.task_events import queue
        # Queue the assignee change with the task mutation so handover and notices stay consistent.
        queue(db, row, 'instruction', user)
        count += 1
    from app.task_events import flush
    flush(db)
    return count
