"""Server-authoritative admin center for the single-owner personal installation.

The admin surface never trusts the browser for identity, scope or eligibility:
the owner session is re-checked against a durable admin grant, every record query
is organization-bound, and member/file/task actions are validated again inside
the transaction that commits them.
"""
import csv
import hashlib
import io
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

from app import demo_mvp as m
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
    'ADMIN_DELEGATE_READ_ONLY': '负责人授权由现有委派命令管理，管理中心只读展示。',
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
}


class Problem(Exception):
    def __init__(self, code, status=400, details=None, message=None):
        self.code = code
        self.status = status
        self.details = details
        self.message = message or MESSAGES.get(code, code)


def _problem(code, status=400, details=None, message=None):
    raise Problem(code, status, details, message)


def _truth(value):
    return value is True


def _record(db, kind, data, dedup=None):
    row = Record(organization_id=ORG, kind=kind, dedup=dedup,
                 data=m.canonical(data), version=1, created_at=now())
    db.add(row)
    db.flush()
    return row


def _audit(db, user, action, summary, target_id=None, details=None):
    cfg, _, scope = _cfg_scope()
    _record(db, AUDIT, {
        'action': action, 'actor': m.actor(user), 'target_id': target_id,
        'summary': summary, 'details': details or {}, 'at': now(),
        'organization_id': cfg['organization_id'], 'owner_scope_sha256': scope,
    })


def _cfg_scope():
    from app.personal_auth import policy
    from app.personal_policy import scope_hash
    cfg, ctl = policy()
    return cfg, ctl, scope_hash(cfg)


def _grant(db):
    return db.scalar(select(Record).where(
        Record.organization_id == ORG, Record.kind == ACCESS, Record.dedup == 'grant'))


def _admin_check(db, user):
    if m.settings.mode != 'personal_pilot':
        _problem('ADMIN_MODE_REQUIRED', 403)
    if user.get('access_scope') or user.get('id') != 'pilot-owner' or user.get('role') != 'leader':
        _problem('ADMIN_FORBIDDEN', 403)
    cfg, ctl, scope = _cfg_scope()
    row = _grant(db)
    if row is None:
        _problem('ADMIN_NOT_ENABLED', 403)
    value = unpack(row)
    if (value.get('enabled') is not True
            or value.get('organization_id') != cfg['organization_id']
            or value.get('owner_scope_sha256') != scope
            or value.get('actor_id') != user['id']
            or value.get('instance_id') != m.settings.instance_id):
        _problem('ADMIN_FORBIDDEN', 403)
    return cfg, ctl, scope, value


def _admin(db, user):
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
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed if parsed.tzinfo else None
    except (TypeError, ValueError):
        return None


def _day(value):
    parsed = _parse(value)
    return parsed.astimezone(TZ).date().isoformat() if parsed else None


def _now_day():
    return datetime.now(timezone.utc).astimezone(TZ).date()


def _owner_id(cfg):
    from app.enterprise_directory import stable_id
    return stable_id('user', cfg['organization_id'], cfg['owner_user_id'])


def _scope_cache_clear(db):
    db.info.pop('admin_policy_cache', None)
    db.info.pop('admin_policy_defaults', None)


# ---------------------------------------------------------------- member policy

def _policy_row(db, member_id):
    return db.scalar(select(Record).where(
        Record.organization_id == ORG, Record.kind == POLICY, Record.dedup == member_id))


def _policy_defaults(db):
    """Effective policy for a member with no explicit admin_member_policy row.

    The approval switch and the new-member role/scope are applied here, in the
    business gate itself, so they work without an administrator opening the
    overview or members page first. Owner and delegate slots keep their own
    command paths and never inherit these defaults.
    """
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


def _policy(db, member_id):
    cache = db.info.setdefault('admin_policy_cache', {})
    if member_id in cache:
        return cache[member_id]
    defaults = _policy_defaults(db)
    row = None
    if member_id == defaults['owner']:
        result = {**DEFAULT_POLICY, 'version': 0, 'source': 'identity',
                  'origin': 'owner', 'invalid': False}
    elif member_id in defaults['delegates']:
        result = {**DEFAULT_POLICY, 'version': 0, 'source': 'identity',
                  'origin': 'delegate', 'invalid': False}
    else:
        row = _policy_row(db, member_id)
        if row is None:
            result = dict(defaults['policy'])
        else:
            value = unpack(row)
            valid = (type(value.get('enabled')) is bool
                     and value.get('role') in ('employee', 'viewer')
                     and value.get('view_scope') == 'self'
                     and value.get('dispatch_scope') in ('assigned', 'none'))
            if not valid:
                # Fail closed: a corrupted policy must never silently re-enable.
                result = {'enabled': False, 'role': 'viewer', 'view_scope': 'self',
                          'dispatch_scope': 'none', 'note': None, 'version': row.version,
                          'source': 'invalid', 'origin': None, 'invalid': True}
            else:
                result = {'enabled': value['enabled'], 'role': value['role'],
                          'view_scope': value['view_scope'],
                          'dispatch_scope': value['dispatch_scope'],
                          'note': value.get('note'), 'origin': value.get('origin'),
                          'version': row.version,
                          'source': 'policy', 'invalid': False}
    cache[member_id] = result
    return result


def assignable(db, member_id):
    """Business-side gate: may this member receive a new assignment?"""
    policy = _policy(db, member_id)
    return (policy['enabled'] and policy['role'] == 'employee'
            and policy['dispatch_scope'] == 'assigned' and not policy['invalid'])


def member_access(db, member_id):
    return _policy(db, member_id)


def _save_policy(db, cfg, scope, user, member_id, data, row):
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


def _delegate_ids(db, cfg):
    try:
        from app.delegate_grant import employee_for_actor, grants
        result = set()
        for row in grants(db, cfg):
            value = unpack(row)
            if value.get('enabled') is True:
                result.add(employee_for_actor(value['actor_id']))
        return result
    except Exception:
        return set()


def _settings_row(db):
    return db.scalar(select(Record).where(
        Record.organization_id == ORG, Record.kind == SETTINGS, Record.dedup == 'settings'))


def _settings(db):
    row = _settings_row(db)
    value = unpack(row) if row else {}
    defaults = {
        'require_approval': True, 'new_member_role': 'employee',
        'new_member_view_scope': 'self', 'new_member_dispatch_scope': 'assigned',
        'approval_baseline_at': None, 'note': None,
    }
    if value.get('require_approval') is False:
        defaults['require_approval'] = False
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
    defaults['version'] = row.version if row else 0
    return defaults


def _sync_new_members(db, cfg, scope, user, candidates):
    """Discovery is read-only; missing policies use fail-closed defaults."""
    return _settings(db)


def _activity_index(db):
    latest = {}

    def touch(identifier, stamp):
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
    return _open_task_index(db).get(member_id, [])


def _member_views(db, cfg, candidates):
    activity = _activity_index(db)
    open_index = _open_task_index(db)
    delegates = _delegate_ids(db, cfg)
    owner = _owner_id(cfg)
    views = []
    for item in candidates:
        policy = _policy(db, item['id'])
        is_owner = item['id'] == owner
        if is_owner:
            status, role = 'active', 'admin'
        elif item['id'] in delegates:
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
        open_rows = open_index.get(item['id'], [])
        views.append({
            'id': item['id'], 'name': item['name'],
            'department': item['department'], 'departments': item['departments'],
            'status': status, 'role': role,
            'role_label': {'admin': '管理员', 'delegate': '负责人', 'viewer': '只读', 'employee': '员工'}[role],
            'view_scope': policy['view_scope'], 'dispatch_scope': policy['dispatch_scope'],
            'assignable': item['availability'] == 'present' and assignable(db, item['id']),
            'login_enabled': is_owner or item['id'] in delegates,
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
        })
    return views


def _member_filter(views, query, department, status):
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
    total = len(items)
    start = (page - 1) * page_size
    return items[start:start + page_size], total


def _member_counts(views):
    return {
        'all': len(views),
        'login_enabled': sum(v.get('login_enabled') is True for v in views),
        'active': sum(v['status'] == 'active' for v in views),
        'disabled': sum(v['status'] == 'disabled' for v in views),
        'pending': sum(v['status'] == 'pending' for v in views),
        'assignable': sum(v['assignable'] for v in views),
    }


# ----------------------------------------------------------------------- tasks

def _attention(value):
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


def _task_records(db):
    for row in db.scalars(select(Record).where(
            Record.organization_id == ORG, Record.kind.in_(('task', 'task_request')))
            .order_by(Record.created_at.desc(), Record.id)):
        value = unpack(row)
        if value.get('source_kind') != m.SOURCE or value.get('acceptance_run_id'):
            continue
        yield row, value


def _recording_index(db):
    result = {}
    for row in db.scalars(select(Record).where(
            Record.organization_id == ORG, Record.kind == 'input')):
        value = unpack(row)
        if value.get('recording_id'):
            result[row.id] = value['recording_id']
    return result


def _attachment_counts(db):
    counts = {}
    for row in db.scalars(select(Record).where(
            Record.organization_id == ORG, Record.kind == 'task_attachment')):
        value = unpack(row)
        if value.get('state') != 'linked':
            continue
        counts[value.get('task_id')] = counts.get(value.get('task_id'), 0) + 1
    return counts


def _task_view(row, value, recordings, attachments):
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
        'version': row.version,
    }


def _task_matches(view, *, days, department, status, query, now_at):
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
    text = str(code or '')
    for key, prefixes in REASON_BUCKETS:
        if any(text.startswith(prefix) for prefix in prefixes):
            return key, REASON_LABELS[key]
    if not text:
        return 'unknown', '首次原因未保留'
    return 'unknown', REASON_LABELS['unknown']


def _observation(db, recording_id):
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
        manual = bool(edits) or (selection.get('state') == 'applied') or flow.get('evidence_kind') == 'owner_text'
        deleted = value.get('deleted') is True
        if deleted:
            continue
        if state == 'processing':
            outcome = 'processing'
        elif state == 'cancelled':
            outcome = 'cancelled'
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
    terminal = [row for row in rows if row['outcome'] in (
        'direct', 'supplemented', 'pending', 'failed', 'blocked', 'unknown')]
    direct = [row for row in terminal if row['outcome'] == 'direct']
    supplemented = [row for row in terminal if row['outcome'] == 'supplemented']
    processing = [row for row in rows if row['outcome'] == 'processing']
    cancelled = [row for row in rows if row['outcome'] == 'cancelled']
    return {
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
    return m.settings.state_dir / 'media'


def _size_of(path, fallback=0):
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
    attachments, audio, orphans = _storage_scan(db)
    return [*attachments, *audio, *orphans]


def _storage_totals(items):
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
    today = _now_day()
    series = []
    for index in range(days - 1, -1, -1):
        day = (today - timedelta(days=index)).isoformat()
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
    eligible = sorted((item['id'], item['version'], item['state'], item['storage_name'], item['bytes'])
                      for item in items if item['eligible'])
    return hashlib.sha256(m.canonical(eligible).encode()).hexdigest()


# ---------------------------------------------------------------------- routes

class MemberPatch(m.Strict):
    version: int | None = Field(default=None, ge=0)
    enabled: bool | None = None
    role: Literal['employee', 'viewer'] | None = None
    view_scope: Literal['self'] | None = None
    dispatch_scope: Literal['assigned', 'none'] | None = None
    note: str | None = Field(default=None, max_length=500)
    handover_mode: Literal['keep', 'reassign'] | None = None
    handover_to: str | None = Field(default=None, max_length=128)


class MembersBulk(m.Strict):
    ids: list[str] = Field(min_length=1, max_length=200)
    action: Literal['enable', 'disable']
    handover_mode: Literal['keep', 'reassign'] | None = None
    handover_to: str | None = Field(default=None, max_length=128)


class Cleanup(m.Strict):
    ids: list[str] = Field(min_length=1, max_length=500)
    revision: str = Field(pattern=r'^[a-f0-9]{64}$')
    include_orphans: bool = False


class SettingsBody(m.Strict):
    version: int = Field(ge=0)
    require_approval: bool
    new_member_role: Literal['employee', 'viewer'] = 'employee'
    new_member_view_scope: Literal['self'] = 'self'
    new_member_dispatch_scope: Literal['assigned', 'none'] = 'assigned'
    note: str | None = Field(default=None, max_length=500)


def _csv(filename, header, rows):
    def cell(value):
        text = '' if value is None else str(value)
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
    @app.exception_handler(Problem)
    async def problem_handler(_, error):
        body = {'error': {'code': error.code, 'message': error.message}}
        if error.details is not None:
            body['error']['details'] = error.details
        return JSONResponse(body, status_code=error.status)

    def admin_user(req: Request, db=Depends(m.dbdep)):
        user = auth(req, db)
        _admin(db, user)
        return user

    prefix = '/api/v1/admin'
    from fastapi.staticfiles import StaticFiles
    static = m.ROOT / 'web/admin'
    if static.is_dir():
        app.mount('/admin', StaticFiles(directory=static, html=True), name='admin-center')

    @app.get(prefix + '/session')
    def session(user=Depends(admin_user), db=Depends(m.dbdep)):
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
        cfg, ctl, scope, grant = _admin(db, user)
        candidates = _candidates(db, cfg)
        settings = _sync_new_members(db, cfg, scope, user, candidates)
        views = _member_views(db, cfg, candidates)
        counts = _member_counts(views)
        now_at = datetime.now(timezone.utc)
        recordings = _recording_index(db)
        attachments = _attachment_counts(db)
        tasks = [_task_view(row, value, recordings, attachments) for row, value in _task_records(db)]
        in_window = [view for view in tasks if (_parse(view['created_at']) or now_at) >= now_at - timedelta(days=days)]
        completed = sum(view['status'] == 'completed' for view in in_window)
        overdue = sum(view['overdue'] for view in tasks)
        trend = []
        for index in range(days - 1, -1, -1):
            day = (_now_day() - timedelta(days=index)).isoformat()
            created_that_day = [view for view in tasks if _day(view['created_at']) == day]
            done_that_day = [view for view in created_that_day if view['status'] == 'completed']
            trend.append({'date': day, 'created': len(created_that_day), 'completed': len(done_that_day)})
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
                'tasks_created': len(in_window), 'tasks_completed': completed,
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
        cfg, ctl, scope, grant = _admin(db, user)
        db.execute(text('BEGIN IMMEDIATE'))
        candidates = _candidates(db, cfg)
        item = next((candidate for candidate in candidates if candidate['id'] == identifier), None)
        if item is None:
            _problem('ADMIN_MEMBER_UNKNOWN', 404)
        if identifier == _owner_id(cfg):
            _problem('ADMIN_OWNER_READ_ONLY', 403)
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

    @app.post(prefix + '/members/bulk')
    def bulk_members(body: MembersBulk, user=Depends(admin_user), db=Depends(m.dbdep)):
        cfg, ctl, scope, grant = _admin(db, user)
        if len(set(body.ids)) != len(body.ids):
            _problem('ADMIN_INVALID_FILTER', 422, {'field': 'ids'})
        db.execute(text('BEGIN IMMEDIATE'))
        candidates = {candidate['id']: candidate for candidate in _candidates(db, cfg)}
        owner = _owner_id(cfg)
        if owner in body.ids:
            _problem('ADMIN_OWNER_READ_ONLY', 403)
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
              page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
              user=Depends(admin_user), db=Depends(m.dbdep)):
        _admin(db, user)
        now_at = datetime.now(timezone.utc)
        recordings = _recording_index(db)
        attachments = _attachment_counts(db)
        rows = []
        all_views = []
        for row, value in _task_records(db):
            view = _task_view(row, value, recordings, attachments)
            all_views.append(view)
            if _task_matches(view, days=days, department=department, status=status, query=query, now_at=now_at):
                rows.append(view)
        items, total = _paginate(rows, page, page_size)
        window = [view for view in all_views if (_parse(view['created_at']) or now_at) >= now_at - timedelta(days=days)]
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
        _admin(db, user)
        row = db.get(Record, identifier)
        if row is None or row.organization_id != ORG or row.kind not in ('task', 'task_request'):
            _problem('NOT_FOUND', 404)
        value = unpack(row)
        if value.get('source_kind') != m.SOURCE:
            _problem('NOT_FOUND', 404)
        return _task_detail(db, row, value, user)

    # -------------------------------------------------------- dispatch quality
    @app.get(prefix + '/dispatch-quality.csv')
    def quality_csv(days: int = Query(7, ge=1, le=14), reason: str = Query('all', max_length=24),
                    outcome: str = Query('all', max_length=24), user=Depends(admin_user),
                    db=Depends(m.dbdep)):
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
        _admin(db, user)
        folder = _media_dir()
        if not folder.is_dir() or folder.is_symlink():
            _problem('ADMIN_STORAGE_CHANGED', 409)
        db.execute(text('BEGIN IMMEDIATE'))
        current = {item['id']: item for item in _storage_items(db)}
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
    @app.get(prefix + '/settings')
    def settings(user=Depends(admin_user), db=Depends(m.dbdep)):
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
            'editable': {'require_approval': True, 'new_member_role': True,
                         'new_member_view_scope': False, 'new_member_dispatch_scope': True,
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
        _admin(db, user)
        rows = _audit_rows(db, category)
        if query:
            needle = query.strip().casefold()
            rows = [row for row in rows if needle in m.canonical(row).casefold()]
        items, total = _paginate(rows, page, page_size)
        return {'items': items, 'total': total, 'page': page, 'page_size': page_size,
                'category': category}

    def _audit_rows(db, category):
        if category not in ('admin', 'business', 'all'):
            _problem('ADMIN_INVALID_FILTER', 422, {'field': 'category'})
        rows = []
        if category in ('admin', 'all'):
            for row in db.scalars(select(Record).where(Record.organization_id == ORG, Record.kind == AUDIT)
                                  .order_by(Record.created_at.desc()).limit(5000)):
                value = unpack(row)
                rows.append({'id': row.id, 'at': row.created_at, 'category': 'admin',
                             'action': value.get('action'), 'summary': value.get('summary'),
                             'actor': value.get('actor'), 'target_id': value.get('target_id'),
                             'details': value.get('details')})
        if category in ('business', 'all'):
            for row in db.scalars(select(Record).where(Record.organization_id == ORG, Record.kind == 'audit')
                                  .order_by(Record.created_at.desc()).limit(5000)):
                value = unpack(row)
                if value.get('source_kind') != m.SOURCE:
                    continue
                rows.append({'id': row.id, 'at': row.created_at, 'category': 'business',
                             'action': value.get('event'), 'summary': value.get('event'),
                             'actor': value.get('actor'), 'target_id': value.get('resource_id'),
                             'details': value.get('details')})
        rows.sort(key=lambda item: item['at'] or '', reverse=True)
        return rows

    return {'assignable': assignable, 'member_access': member_access, 'observe_outcome': observe_outcome}


def _reassign(db, cfg, user, member_id, target_id, task_rows):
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
        queue(db, row, 'instruction', user)
        count += 1
    from app.task_events import flush
    flush(db)
    return count
