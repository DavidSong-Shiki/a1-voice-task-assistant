"""Classify departures, add archive marks and expose admin/resolution operations.
Admin member controls and task completion call these transactional helpers.
Cases belong to an employment episode; revoked or closed cases cannot reopen work.
Only queued departure notices may be cancelled when custody or employment changes.
"""
from uuid import uuid4
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Literal
from fastapi import Depends
from pydantic import Field
from sqlalchemy import select, text
from app import demo_mvp as m
from app.models import Record, now
from app.service import unpack
from app import member_employment as e

KIND = 'admin_departure_case'


class Command(m.Strict):
    """Require a version and idempotency key for employment mutations."""
    version: int = Field(ge=0)
    idempotency_key: str = Field(min_length=8, max_length=100)


class Departure(Command):
    """Carry the optional reason for a confirmed departure."""
    reason: object = None


class Custodian(Command):
    """Identify the proposed custodian for a departure episode."""
    custodian_id: str = Field(min_length=1, max_length=128)


def notify_case(db, case_row):
    """Create one decider-specific departure event, inbox item and policy-gated outbox record."""
    from app import task_events, owner_push, admin_center as a
    value = unpack(case_row)
    if not value.get('decider_id') or value['status'] != 'pending':
        return
    # A custody change can notify a new decider once without duplicating the old recipient's event.
    recipient_key = case_row.id + ':' + value['decider_id']
    key = 'departure-event:' + recipient_key
    if db.scalar(select(Record.id).where(Record.organization_id == m.ORG,
                                        Record.kind == 'mvp_notice', Record.dedup == key)):
        return
    task = db.get(Record, value['task_id'])
    if not task or task.organization_id != m.ORG:
        return
    task_value = unpack(task)
    cfg, ctl, scope, owner = task_events.context()
    recipient, target, _ = task_events.route(db, cfg, owner, task_value, 'leader', departure_case=value)
    employment = e.employment_row(db, value['departed_member_id'])
    employment_value = unpack(employment) if employment else {}
    name = next((item['name'] for item in a._candidates(db, cfg)
                 if item['id'] == value['departed_member_id']), value['departed_member_id'])
    departed_at = employment_value.get('confirmed_at') or value['created_at']
    date = datetime.fromisoformat(departed_at).astimezone(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d')
    status = {'open': '待接收', 'in_progress': '进行中', 'returned': '已退回',
              'awaiting_acceptance': '待验收'}.get(task_value['status'], task_value['status'])
    due = task_value.get('due_at')
    deadline = ('，截止 ' + datetime.fromisoformat(due).astimezone(ZoneInfo('Asia/Shanghai')).strftime('%m-%d %H:%M')) if due else ''
    message = (f'{name} 已于 {date} 确认离职。你下派的「{task_value["title"]}」尚未完成（{status}{deadline}）。'
               '请在任务详情里选择【结束并归档】或【换人继续】。')
    at = now()
    event = m._new(db, 'mvp_notice', {
        'task_event_record': True, 'type': 'member_departed', 'task_id': task.id,
        'resource_kind': task.kind, 'version': task.version, 'case_id': case_row.id,
        'episode_id': value['episode_id'], 'actor': employment_value.get('confirmed_by'),
        'owner_scope_sha256': scope, 'authorization_generation': ctl['generation'],
        'authorization_configuration_sha256': ctl['configuration_sha256'],
        'recipient_role': 'leader', 'recipient_id': recipient, 'owner_recipient_eligible': True,
        'occurred_at': at, 'title': '员工离职待处理', 'task_title': task_value['title'],
        'message': message, 'departed_member_name': name, 'departed_date': date,
        'task_status': status, 'deadline': deadline.removeprefix('，截止 ') if due else None,
        'url': '/app/?task_id=' + task.id}, key)
    m._new(db, 'mvp_notice', {'leader_inbox': True, 'recipient_id': recipient,
        'owner_scope_sha256': scope, 'task_id': task.id, 'event_id': event.id,
        'message_type': 'member_departed', 'title': '员工离职待处理', 'message': message,
        'url': '/app/?task_id=' + task.id, 'occurred_at': at, 'read': False, 'hidden': False,
        'delivery_verification': 'workbench_persisted_external_unverified'}, 'departure-inbox:' + recipient_key)
    outbox = owner_push.enqueue(db, event, ['leader'], target, ctl)
    policy = owner_push.policy()[2]
    if 'member_departed' not in policy.get('allowed_events', []):
        data = unpack(outbox)
        data.update(state='blocked', blocked_code='EVENT_NOT_APPROVED')
        m._cas(db, outbox, outbox.version, data)


def cases(db, episode_id):
    """Return all departure cases belonging to an employment episode."""
    if not episode_id:
        return []
    return [row for row in db.scalars(select(Record).where(
        Record.organization_id == m.ORG, Record.kind == KIND))
        if unpack(row).get('episode_id') == episode_id]


def custodian(db, member_id, episode_id):
    """Recover the latest audited custodian choice for the member's episode."""
    from app import admin_center as a
    if not episode_id:
        return None
    for row in db.scalars(select(Record).where(
            Record.organization_id == m.ORG, Record.kind == a.AUDIT)
            .order_by(Record.created_at.desc(), Record.id.desc())):
        value = unpack(row)
        details = value.get('details') or {}
        if (value.get('target_id') == member_id and value.get('action') == 'member_departure_custodian'
                and details.get('episode_id') == episode_id):
            return details.get('custodian')
    return None


def archive(db, row, member_id, employment):
    """Add departure archive marks for eligible parties while preserving legacy marks."""
    value = unpack(row)
    if value.get('status') not in m.ARCHIVED_STATUSES:
        return False
    assignee = (value.get('assignee') or {}).get('id')
    creator = (value.get('created_by') or {}).get('id')
    parties = (m.archive_parties(value) if e.directory_id(assignee) == e.directory_id(member_id)
               else [creator if e.directory_id(creator) == e.directory_id(member_id) else member_id])
    marks = dict(value.get('archived_for') or {})
    # Preserve legacy shared archives when introducing per-person marks.
    if m._archive_marks(value) is None and m._legacy_mark(value):
        marks = {party: m._legacy_mark(value) for party in m.archive_parties(value)}
    changed = False
    for party in parties:
        if party and m.archive_mark(value, {'id': party}) is None:
            marks[party] = {'at': now(), 'by': employment['confirmed_by'],
                            'reason': 'member_departed', 'episode_id': employment['episode_id']}
            changed = True
    if changed:
        value['archived_for'] = marks
        m._cas(db, row, row.version, value)
    return changed


def completed(db, row):
    """Called in the completion transaction; no commit or external delivery."""
    value = unpack(row)
    if value.get('status') != 'completed':
        return
    for member_id in m.archive_parties(value):
        employment = e.employment_row(db, member_id)
        if employment and unpack(employment).get('status') in ('departed', 'return_pending'):
            archive(db, row, member_id, unpack(employment))
    for case in db.scalars(select(Record).where(Record.organization_id == m.ORG, Record.kind == KIND)):
        data = unpack(case)
        if data.get('task_id') == row.id and data.get('status') == 'pending':
            data.update(status='resolved', resolution={'action': 'closed_normally', 'at': now(),
                                                        'by': None, 'target': None})
            m._cas(db, case, case.version, data)
            cancel_case_outbox(db, case.id)


def process(db, member_id, employment):
    """Archive closed work and create stable episode-bound cases for unfinished work."""
    from app import admin_center as a
    result = {'archived': 0, 'cases': 0, 'custody_required': 0}
    for row, value in a._task_records(db):
        assignee = (value.get('assignee') or {}).get('id')
        creator = (value.get('created_by') or {}).get('id')
        if member_id not in (e.directory_id(assignee), e.directory_id(creator)):
            continue
        if value.get('status') in m.ARCHIVED_STATUSES:
            result['archived'] += int(archive(db, row, member_id, employment))
            continue
        role = 'assignee' if e.directory_id(assignee) == member_id else 'creator'
        decider = creator if role == 'assignee' and e.directory_id(creator) != member_id and not e.blocked(db, creator) else None
        if role == 'creator':
            receiver = custodian(db, member_id, employment['episode_id'])
            decider = receiver['id'] if receiver else None
            result['custody_required'] += 1
        key = employment['episode_id'] + ':' + row.id
        case = db.scalar(select(Record).where(Record.organization_id == m.ORG,
                                             Record.kind == KIND, Record.dedup == key))
        if case is None:
            case = a._record(db, KIND, {
                'episode_id': employment['episode_id'], 'task_id': row.id, 'task_kind': row.kind,
                'departed_member_id': member_id, 'role': role, 'decider_id': decider,
                'status': 'pending', 'created_at': now(), 'resolution': None}, key)
            notify_case(db, case)
        result['cases'] += 1
    return result


def cancel_case_outbox(db, case_id):
    """Cancel only cancellable departure notices for one case."""
    cancel_outbox(db, None, case_id=case_id)


def cancel_outbox(db, episode_id, *, case_id=None):
    """Cancel only queued departure notices; preserve unknown/sending outcomes.

    Follow the existing outbox event_id back to its episode-bearing event/case.
    BE-B creates notices; BE-A never enqueues or retries delivery.
    """
    for row in db.scalars(select(Record).where(
            Record.organization_id == m.ORG, Record.kind == 'mvp_notice')):
        value = unpack(row)
        if (value.get('owner_push_outbox') is not True
                or value.get('event_type') != 'member_departed'
                or value.get('state') not in ('pending', 'blocked')):
            continue
        event = db.get(Record, value.get('event_id')) if value.get('event_id') else None
        if (event is not None and event.organization_id == m.ORG
                and (unpack(event).get('case_id') == case_id if case_id is not None
                     else unpack(event).get('episode_id') == episode_id)):
            value.update(state='blocked', blocked_code='CASE_REVOKED')
            m._cas(db, row, row.version, value)


def preview(db, candidate):
    """Count assigned/created open and closed work without changing employment."""
    from app import admin_center as a
    counts = dict.fromkeys(('assigned_closed', 'assigned_open', 'created_closed', 'created_open'), 0)
    for row, value in a._task_records(db):
        closed = value.get('status') in m.ARCHIVED_STATUSES
        for field, prefix in (('assignee', 'assigned'), ('created_by', 'created')):
            if e.directory_id((value.get(field) or {}).get('id')) == candidate['id']:
                counts[prefix + ('_closed' if closed else '_open')] += 1
    return {'member_id': candidate['id'], 'name': candidate['name'],
            'employment': e.view(db, candidate), 'counts': counts}


def mutate(db, user, identifier, body, action):
    """Apply an idempotent versioned admin employment action and audit its stored response."""
    from app import admin_center as a
    cfg, _, _, _ = a._admin(db, user)
    db.execute(text('BEGIN IMMEDIATE'))
    candidates = a._candidates(db, cfg)
    candidate = next((item for item in candidates if item['id'] == identifier), None)
    if candidate is None:
        a._problem('MEMBER_NOT_FOUND', 404)
    audit_action = 'member_departure_' + action
    for audit in db.scalars(select(Record).where(Record.organization_id == m.ORG, Record.kind == a.AUDIT)):
        data = unpack(audit)
        details = data.get('details') or {}
        if (data.get('target_id') == identifier and data.get('action') == audit_action
                and (data.get('actor') or {}).get('id') == user['id']
                and details.get('idempotency_key') == body.idempotency_key):
            db.commit()
            return details['response']
    if identifier == a._owner_id(cfg):
        a._problem('OWNER_DEPARTURE_FORBIDDEN', 403)
    row = e.employment_row(db, identifier)
    if body.version != (row.version if row else 0):
        a._problem('VERSION_CONFLICT', 409)
    value = unpack(row) if row else {}
    result = None
    details = {'idempotency_key': body.idempotency_key}
    if action == 'confirm':
        if body.reason is not None and (not isinstance(body.reason, str) or len(body.reason) > 200):
            a._problem('DEPARTURE_REASON_INVALID', 400)
        details['reason'] = body.reason
        if value.get('status') in ('departed', 'return_pending'):
            # The episode remains stable even with a different retry key.
            result = process(db, identifier, value)
        else:
            value = {'status': 'departed', 'episode_id': 'dep_' + uuid4().hex[:12],
                     'confirmed_at': now(), 'confirmed_by': m.actor(user), 'reason': body.reason,
                     'missing_since': candidate.get('missing_since'), 'revoked_at': None,
                     'revoked_by': None, 'returned_at': None, 'returned_by': None}
            if row:
                m._cas(db, row, row.version, value)
            else:
                row = a._record(db, e.KIND, value, identifier)
            result = process(db, identifier, value)
    else:
        if not row or value.get('status') not in ('departed', 'return_pending'):
            a._problem('MEMBER_NOT_DEPARTED', 409)
        if action == 'custodian':
            target = next((item for item in candidates if item['id'] == body.custodian_id), None)
            if (not target or target['id'] == identifier or target['availability'] != 'present'
                    or not a.assignable(db, target['id'])):
                a._problem('CUSTODIAN_INVALID', 400)
            details.update(episode_id=value['episode_id'], custodian={'id': target['id'], 'name': target['name']})
            for case in cases(db, value['episode_id']):
                data = unpack(case)
                if data['role'] == 'creator' and data['status'] == 'pending':
                    if data.get('decider_id') != target['id']:
                        cancel_case_outbox(db, case.id)
                    data['decider_id'] = target['id']
                    m._cas(db, case, case.version, data)
                    notify_case(db, case)
        else:
            value['status'] = 'active'
            prefix = 'revoked' if action == 'revoke' else 'returned'
            value[prefix + '_at'] = now()
            value[prefix + '_by'] = m.actor(user)
            if action in ('revoke', 'return'):
                count = 0
                for case in cases(db, value['episode_id']):
                    data = unpack(case)
                    if data['status'] == 'pending':
                        data['status'] = 'revoked'
                        m._cas(db, case, case.version, data)
                        count += 1
                cancel_outbox(db, value['episode_id'])
                if action == 'revoke':
                    result = {'cases_revoked': count}
        m._cas(db, row, row.version, value)
    # Write the custodian audit first so the returned member projects the choice.
    audit = a._record(db, a.AUDIT, {
        'action': audit_action, 'actor': m.actor(user), 'target_id': identifier,
        'summary': audit_action, 'details': details, 'at': now(),
        'organization_id': cfg['organization_id'], 'owner_scope_sha256': a._cfg_scope()[2]})
    response = {'member': next(item for item in a._member_views(db, cfg, candidates) if item['id'] == identifier)}
    if result is not None:
        response['result'] = result
    data = unpack(audit)
    data['details']['response'] = response
    audit.data = m.canonical(data)
    db.commit()
    return response


def register(app, prefix, admin_user):
    """Register admin preview, departure, return and custodian mutation routes."""
    from app import admin_center as a

    @app.get(prefix + '/members/{identifier}/departure-preview')
    def departure_preview(identifier: str, user=Depends(admin_user), db=Depends(m.dbdep)):
        """Return a known member's employment impact without applying changes."""
        cfg, _, _, _ = a._admin(db, user)
        candidate = next((item for item in a._candidates(db, cfg) if item['id'] == identifier), None)
        if candidate is None:
            a._problem('MEMBER_NOT_FOUND', 404)
        return preview(db, candidate)

    @app.post(prefix + '/members/{identifier}/departure')
    def departure(identifier: str, body: Departure, user=Depends(admin_user), db=Depends(m.dbdep)):
        """Confirm the member's departure through the shared versioned mutation path."""
        return mutate(db, user, identifier, body, 'confirm')

    @app.post(prefix + '/members/{identifier}/departure/revoke')
    def revoke(identifier: str, body: Command, user=Depends(admin_user), db=Depends(m.dbdep)):
        """Revoke a departure and pending cases through the shared mutation path."""
        return mutate(db, user, identifier, body, 'revoke')

    @app.post(prefix + '/members/{identifier}/return-confirm')
    def returned(identifier: str, body: Command, user=Depends(admin_user), db=Depends(m.dbdep)):
        """Confirm return to active employment through the shared mutation path."""
        return mutate(db, user, identifier, body, 'return')

    @app.post(prefix + '/members/{identifier}/custodian')
    def set_custodian(identifier: str, body: Custodian, user=Depends(admin_user), db=Depends(m.dbdep)):
        """Record an eligible custodian and update pending creator cases."""
        return mutate(db, user, identifier, body, 'custodian')


class Resolution(Command):
    """Validate a case-bound choice to end/archive work or reassign it."""
    case_id: str = Field(min_length=1, max_length=128)
    action: Literal['cancel_archive', 'reassign']
    target_id: str | None = Field(default=None, max_length=128)


def visible_cases(db, user):
    """Return cases whose designated decider resolves to the current member identity."""
    return [row for row in db.scalars(select(Record).where(
        Record.organization_id == m.ORG, Record.kind == KIND).order_by(Record.created_at.desc(), Record.id.desc()))
        if unpack(row).get('decider_id') and e.directory_id(unpack(row)['decider_id']) == e.directory_id(user['id'])]


def custodian_case(db, user, task_id):
    """Return a pending creator case only for the current departed employment episode."""
    for case in visible_cases(db, user):
        value = unpack(case)
        if value.get('task_id') != task_id or value.get('role') != 'creator' or value.get('status') != 'pending':
            continue
        employment = e.employment_row(db, value['departed_member_id'])
        current = unpack(employment) if employment else {}
        if current.get('episode_id') == value['episode_id'] and current.get('status') in ('departed', 'return_pending'):
            return case
    return None


def case_view(db, row):
    """Project case details with member identity and the episode's departure time."""
    from app import admin_center as a
    value = unpack(row)
    cfg, _, _ = a._cfg_scope()
    name = next((item['name'] for item in a._candidates(db, cfg)
                 if item['id'] == value['departed_member_id']), value['departed_member_id'])
    employment = e.employment_row(db, value['departed_member_id'])
    data = unpack(employment) if employment else {}
    return {'id': row.id, 'episode_id': value['episode_id'], 'status': value['status'],
            'role': value['role'], 'departed_member': {'id': value['departed_member_id'], 'name': name},
            'departed_at': data.get('confirmed_at') if data.get('episode_id') == value['episode_id'] else value['created_at'], 'resolution': value.get('resolution')}


def summary(db, row):
    """Return compact departure-case state for task views."""
    value = case_view(db, row)
    return {key: value[key] for key in ('id', 'status', 'role')} | {'departed_member_name': value['departed_member']['name']}


def register_resolution(app, snapshot_owner, employee_auth):
    """Register guarded task departure-resolution read and mutation routes."""
    path = '/api/v1/leader/tasks/{identifier}/departure-resolution'

    def lookup(db, identifier, user, case_id=None):
        """Load a task/request and a case visible to the current designated decider."""
        row = db.get(Record, identifier)
        case = next((case for case in visible_cases(db, user)
                     if unpack(case)['task_id'] == identifier and (case_id is None or case.id == case_id)), None)
        if (not row or row.organization_id != m.ORG or row.kind not in ('task', 'task_request')
                or unpack(row).get('source_kind') != m.SOURCE or case is None):
            m.fail('NOT_FOUND', 404)
        return row, case

    @app.get(path)
    def get_resolution(identifier: str, leader_scope=Depends(snapshot_owner), db=Depends(m.dbdep)):
        """Return current case details and actions allowed by task/case state."""
        user, guard = leader_scope
        row, case = lookup(db, identifier, user)
        task = unpack(row)
        actions = []
        if unpack(case)['status'] == 'pending' and task.get('status') not in ('completed', 'cancelled', 'terminated', 'replied'):
            actions = ['cancel_archive'] if row.kind == 'task_request' and task.get('linked_task_id') else ['cancel_archive', 'reassign']
        response = {'case': case_view(db, case), 'task_version': row.version,
                    'actions': actions}
        guard()
        return response

    @app.post(path)
    def resolve(identifier: str, body: Resolution, leader_scope=Depends(snapshot_owner), employee=Depends(employee_auth), db=Depends(m.dbdep)):
        """Resolve a current pending case once, closing or reassigning version-matched work."""
        from app import admin_center as a
        from app.task_events import queue
        user, guard = leader_scope
        db.execute(text('BEGIN IMMEDIATE'))
        row, case = lookup(db, identifier, user, body.case_id)
        key, signature, replay = m._request(db, user, 'departure-resolution:' + identifier, body)
        if replay is not None:
            guard()
            return replay
        value = unpack(case)
        employment = e.employment_row(db, value['departed_member_id'])
        current = unpack(employment) if employment else {}
        # Old cases cannot act on a later departure or a member whose departure was revoked.
        if current.get('episode_id') != value['episode_id'] or current.get('status') not in ('departed', 'return_pending'):
            m.fail('CASE_REVOKED', 409)
        task = unpack(row)
        if task.get('status') in ('completed', 'cancelled', 'terminated', 'replied') and (value['status'] == 'pending' or (value.get('resolution') or {}).get('action') == 'closed_normally'):
            m.fail('TASK_ALREADY_CLOSED', 409)
        if value['status'] != 'pending':
            m.fail('CASE_RESOLVED' if value['status'] == 'resolved' else 'CASE_REVOKED', 409)
        if row.version != body.version:
            m.fail('VERSION_CONFLICT', 409)
        task = unpack(row)
        at = now()
        target = None
        if body.action == 'cancel_archive':
            m.terminal_task(task, 'cancelled', at)
            task['cancel_reason'] = 'member_departed'
            marks = dict(task.get('archived_for') or {})
            if m._archive_marks(task) is None and m._legacy_mark(task):
                marks = {party: m._legacy_mark(task) for party in m.archive_parties(task)}
            for party in m.archive_parties(task):
                if m.archive_mark(task, {'id': party}) is None:
                    marks[party] = {'at': at, 'by': m.actor(user), 'reason': 'member_departed',
                                    'episode_id': value['episode_id']}
            task['archived_for'] = marks
        else:
            if row.kind == 'task_request' and task.get('linked_task_id'):
                m.fail('LINKED_REQUEST_REASSIGN_UNSUPPORTED', 409)
            old = task.get('assignee') or {}
            if (not body.target_id or e.directory_id(body.target_id) == e.directory_id(old.get('id'))
                    or e.blocked(db, body.target_id) or not a.assignable(db, body.target_id)):
                m.fail('TARGET_NOT_ASSIGNABLE', 400)
            try:
                target = m.member(db, body.target_id, member_scope=user.get('role') == 'member')
            except m.HTTPException:
                m.fail('TARGET_NOT_ASSIGNABLE', 400)
            task.setdefault('reassign_history', []).append({'from': old, 'to': target, 'by': m.actor(user), 'at': at})
            # Acceptance belongs to the previous assignee; the replacement must receive work anew.
            task.update(assignee=target, status='open', acknowledgment=None, updated_at=at)
            if row.kind == 'task_request':
                task['reply'] = None
        m._cas(db, row, row.version, task)
        if body.action == 'reassign':
            queue(db, row, 'assignment', user)
        value.update(status='resolved', resolution={'action': body.action, 'at': at,
                                                   'by': m.actor(user), 'target': {'id': target['id'], 'name': target['name']} if target else None})
        m._cas(db, case, case.version, value)
        m._audit(db, 'member_departure_resolution', user, identifier, {'case_id': case.id, **value['resolution']})
        guard()
        detail = next(route.endpoint for route in app.routes if route.path == '/api/v1/tasks/{identifier}')
        task_view = detail(identifier=identifier, leader_scope=leader_scope, employee=employee, db=db)['item']
        return m._finish(db, key, signature, {'task': task_view, 'case': case_view(db, case)})
