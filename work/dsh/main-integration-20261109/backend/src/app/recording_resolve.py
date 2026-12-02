"""Atomically dispatch exact, leader-reviewed items for an attention recording."""
from datetime import datetime, timezone

from fastapi import Depends
from pydantic import Field
from sqlalchemy import text

from app import demo_mvp as m
from app.models import now
from app.service import unpack
from app.text_dispatch import create_dispatch_input


class ResolveItem(m.Strict):
    title: str = Field(min_length=1, max_length=1000)
    assignee_id: str = Field(min_length=1, max_length=128)
    due_at: str | None = None
    no_due: bool = False


class Resolve(m.Keyed):
    recording_version: int = Field(ge=1)
    roster_revision: str = Field(min_length=64, max_length=64)
    authorization_revision: int = Field(ge=1)
    items: list[ResolveItem] = Field(min_length=1, max_length=10)


def register(app, *, auth):
    """Install the same authenticated manual-write surface as instruction edits."""
    @app.post('/api/v1/leader/recordings/{identifier}/resolve')
    def resolve(identifier: str, body: Resolve, user=Depends(auth), db=Depends(m.dbdep)):
        from app.directory_provider import DirectoryError
        from app.enterprise_directory import current, row_control, version_guard
        from app.delegate_grant import assignee, check_assignee
        from app.leader_console import recording_view
        from app.recording_workflow import card, instruction

        m._workspace(user)
        db.execute(text('BEGIN IMMEDIATE'))
        row = m._get(db, identifier, 'leader_recording', user, creator_only=True)
        value = unpack(row)
        if value.get('deleted'):
            m.fail('NOT_FOUND', 404)
        key, signature, replay = m._request(db, user, 'recording-resolve:' + identifier, body)
        if replay is not None:
            return replay
        if row.version != body.recording_version:
            m.fail('VERSION_CONFLICT', 409)
        flow = value.get('workflow') or {}
        if flow.get('state') != 'needs_attention':
            m.fail('RECORDING_NOT_RESOLVABLE', 409)
        if value.get('capture_owner_confirmation_required'):
            m.fail('CAPTURE_OWNER_CONFIRMATION_REQUIRED', 409)
        if row_control(db) is not None:
            try:
                _, _, control, snapshot = current(db)
                version_guard(control, snapshot, roster_revision=body.roster_revision,
                              authorization_revision=body.authorization_revision)
            except DirectoryError as error:
                m.fail(str(error), 409)
            db.info['directory_guard'] = {
                'roster_revision': snapshot['roster_revision'],
                'authorization_revision': control['authorization_revision']}
        prepared = []
        for item in body.items:
            title = m.nonblank(item.title)
            m.member(db, item.assignee_id, member_scope=user.get('role') == 'member')
            if assignee(db) is not None and user.get('role') != 'member':
                check_assignee(db, item.assignee_id)
            if item.due_at is not None:
                due = m.aware(item.due_at)
                if item.no_due:
                    m.fail('DUE_CONFLICT')
                if due <= datetime.now(timezone.utc):
                    m.fail('DEADLINE_IN_PAST')
            elif not item.no_due:
                m.fail('DUE_CONFIRMATION_REQUIRED')
            prepared.append({'action_id': m.uid(), 'category': 'execution',
                             'title': title, 'assignee_id': item.assignee_id,
                             # Exact UI choices do not infer recipients from task titles.
                             'evidence': [''],
                             'due_at': item.due_at, 'no_due': item.no_due})
        previous = instruction(db, user, m._view(row))
        if previous and (previous['state'] != 'draft' or previous['resources']):
            m.fail('RECORDING_NOT_RESOLVABLE', 409)
        content = '\n'.join(item['title'] for item in prepared)
        if previous:
            input_row = m._get(db, previous['input_id'], 'input', user, creator_only=True)
        else:
            input_row = create_dispatch_input(db, user, content, now(), prepared,
                                             source_id='recording-resolve-' + row.id)
        iv = unpack(input_row)
        iv.update(text=content, actions=prepared, recording_id=row.id,
                  instruction_revision=0, instruction_origin='owner_resolve',
                  provider='owner_resolve',
                  transcript_status='provided', transcript_completeness='full',
                  directory_binding=dict(db.info.get('directory_guard') or {}))
        m._cas(db, input_row, input_row.version, iv)
        m.confirm_business(input_row.id, m.Confirm(
            idempotency_key='resolve-confirm-' + row.id, version=input_row.version,
            manual_text_usable=False, actions=[card(item) for item in prepared]),
            user, db, confirmation_method='human', commit=False)
        if flow.get('person_selection'):
            group = flow['person_selection']
            group.update(state='superseded', version=group['version'] + 1, resolved_at=now())
        flow.update(state='succeeded', phase='complete', code=None,
                    evidence_kind='owner_resolve', deadline_at=None)
        value.update(input_id=input_row.id, workflow=flow, updated_at=now())
        m._cas(db, row, body.recording_version, value)
        m._audit(db, 'recording_resolved', user, row.id,
                 details={'input_id': input_row.id, 'item_count': len(prepared)})
        expected = None
        if m.settings.mode == 'personal_pilot':
            from app.personal_auth import policy
            _, control = policy()
            expected = {'generation': control['generation'],
                        'configuration_sha256': control['configuration_sha256']}
        return m._finish(db, key, signature, recording_view(row, db, user, detail=True),
                         expected_authorization=expected)
