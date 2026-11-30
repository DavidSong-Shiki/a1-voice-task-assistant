"""Send immutable task messages from the leader workbench and recover their receipts.
Events, inbox items and optional push outbox rows share the committed request identity.
Receipt lookup must never send again; current push state is projected separately.
"""
import hashlib
import re
from typing import Literal

from fastapi import Depends
from pydantic import Field
from sqlalchemy import select, text

from app import demo_mvp as m, owner_push
from app.models import Record, now
from app.service import unpack
from app.task_events import context

KINDS = {
    'reminder': '领导催办',
    'supplemental_instruction': '领导补充指令',
}
ACTIVE = {'open', 'in_progress', 'returned', 'awaiting_acceptance'}
UUID_PATTERN = r'^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$'
VERSION = 'leader-task-message.v1'


class Send(m.TaskAttachmentFields):
    """Validate a versioned reminder or supplemental instruction and optional attachments."""
    version: int = Field(ge=1)
    idempotency_key: str = Field(pattern=UUID_PATTERN)
    kind: Literal['reminder', 'supplemental_instruction']
    content: str | None = Field(default=None, max_length=2000)


def visible_task(db, identifier, user):
    """Load a creator-owned task eligible for leader/member messaging."""
    row = m._get(db, identifier, 'task', user, creator_only=True)
    value = unpack(row)
    if value.get('acceptance_run_id') or user.get('role') not in ('leader', 'member'):
        m.fail('NOT_FOUND', 404)
    return row, value


def response(db, committed):
    """Project the immutable committed response with the outbox's current push status."""
    data = dict(committed)
    outbox_id = data.pop('outbox_id')
    if outbox_id:
        row = db.get(Record, outbox_id)
        if not row:
            m.fail('TASK_MESSAGE_OUTBOX_MISSING', 503)
        state, code = owner_push.projection(db, row, 'employee')
        data['push'] = {'state': state, 'blocked_code': code}
    return data


def register(app, owner):
    """Register guarded task-message submission and original-receipt lookup routes."""
    path = '/api/v1/leader/tasks/{identifier}/messages'

    @app.post(path)
    def send(identifier: str, body: Send, user=Depends(owner), db=Depends(m.dbdep)):
        """Commit an immutable message event and eligible inbox/outbox rows exactly once per key."""
        content = body.content.strip() if body.content is not None else None
        if body.kind == 'supplemental_instruction' and not content:
            m.field_error({'content': 'REQUIRED'})
        if body.kind == 'reminder' and body.attachment_ids:
            m.field_error({'attachment_ids': 'UNEXPECTED'})
        if body.kind == 'reminder' and body.content is not None:
            m.field_error({'content': 'UNEXPECTED'})

        db.execute(text('BEGIN IMMEDIATE'))
        row, task = visible_task(db, identifier, user)
        cfg, ctl, scope, owner_id = context()
        route = f'leader-task-message:{scope}:{identifier}'
        key, signature, replay = m._request(db, user, route, body)
        guard = db.info['employee_commit_guard']
        # Replays reuse immutable event/inbox identities while reporting current delivery state.
        if replay is not None:
            guard()
            return response(db, replay)
        if row.version != body.version:
            m.fail('VERSION_CONFLICT', 409)
        # A stale UI cannot append a new instruction after the task closes.
        if task.get('status') not in ACTIVE:
            m.fail('TASK_NOT_ACTIVE', 409)

        from app.task_events import route as event_route
        recipient, target, grant_versions = event_route(db,cfg,owner_id,task,'employee')
        eligible = recipient is not None
        occurred_at = now()
        actor = {**m.actor(user), 'role': 'leader'}
        title = KINDS[body.kind]
        event = m._new(db, 'mvp_notice', {
            'task_event_record': True, 'task_id': identifier, 'version': row.version,
            'type': body.kind, 'actor': actor, 'owner_scope_sha256': scope,
            **({'trial_grant_versions': grant_versions} if grant_versions else {}),
            'authorization_generation': ctl['generation'],
            'authorization_configuration_sha256': ctl['configuration_sha256'],
            'recipient_role': 'employee', 'recipient_id': recipient,
            'owner_recipient_eligible': eligible, 'occurred_at': occurred_at,
            'title': title, 'task_title': task['title'],
            'message': content if eligible else None,
        }, 'leader-task-message-event:' + key)

        if body.attachment_ids:
            from app.task_attachments import link
            link(db,identifier,event,user,body.attachment_ids)
        inbox = outbox = None
        push = {'state': 'blocked', 'blocked_code': 'RECIPIENT_OUT_OF_SCOPE'}
        # Persisting an inbox item does not authorize external delivery; outbox policy is separate.
        if eligible:
            inbox = m._new(db, 'mvp_notice', {
                'employee_inbox': True, 'recipient_id': recipient, 'owner_scope_sha256': scope,
                'task_id': identifier, 'event_id': event.id, 'message_type': body.kind,
                'title': title, 'message': content or task['title'], 'actor': actor,
                'task_title': task['title'], 'instruction': content, 'occurred_at': occurred_at,
                'read': False, 'hidden': False,
                'delivery_verification': 'workbench_persisted_external_unverified',
            }, 'leader-task-message-inbox:' + key)
            _, _, policy = owner_push.policy()
            push = {'state': 'blocked', 'blocked_code': 'EVENT_NOT_APPROVED'}
            if (policy['enabled'] and policy.get('mode') == 'owner_daily'
                    and body.kind in policy['allowed_events'] and target
                    and (not (task.get('two_person_actor') or task.get('trial_pair')) or grant_versions)):
                outbox = owner_push.enqueue(db, event, ['employee'], target, ctl)
            elif (not target and recipient != owner_id and owner_push.member_receiver_enabled(policy)
                  and owner_push.member_receiver_target(db, cfg, task, 'employee') == recipient):
                outbox = owner_push.enqueue(db, event, ['employee'], recipient, ctl)

        committed = {
            'contract_version': VERSION, 'state': 'committed', 'task_id': identifier,
            'idempotency_key': body.idempotency_key, 'kind': body.kind, 'event_id': event.id,
            'message_id': inbox.id if inbox else None,
            'in_app_state': 'persisted' if inbox else 'recipient_out_of_scope',
            'outbox_id': outbox.id if outbox else None, 'push': push,
        }
        m._audit(db, 'leader_task_message', user, identifier, {
            'event_id': event.id, 'kind': body.kind, 'in_app_state': committed['in_app_state'],
        })
        result = response(db, committed)
        m._finish(db, key, signature, committed,
                  expected_authorization=db.info['employee_expected_authorization'])
        return result

    @app.get(path + '/receipts/{idempotency_key}')
    def receipt(identifier: str, idempotency_key: str, user=Depends(owner), db=Depends(m.dbdep)):
        """Recover the original scoped message request and project its current push state."""
        if not re.fullmatch(UUID_PATTERN, idempotency_key):
            m.fail('INVALID_RECEIPT_KEY')
        visible_task(db, identifier, user)
        _, _, scope, _ = context()
        route = f'leader-task-message:{scope}:{identifier}'
        key = hashlib.sha256((user['id'] + '\0' + route + '\0' + idempotency_key).encode()).hexdigest()
        row = db.scalar(select(Record).where(
            Record.organization_id == m.ORG, Record.kind == 'mvp_idempotency', Record.dedup == key,
        ))
        if not row:
            m.fail('TASK_MESSAGE_RECEIPT_NOT_FOUND_UNCONFIRMED', 404)
        result = response(db, unpack(row)['response'])
        db.info['employee_commit_guard']()
        return result
