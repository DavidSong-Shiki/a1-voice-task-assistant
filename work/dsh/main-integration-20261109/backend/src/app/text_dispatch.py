"""Keyboard natural-language direct LLM dispatch + exact structured assignment.

Text commands run through the live analyzer's guarded budget/transport/policy
(LiveAnalyzer.analyze_text) and reuse compile_model / resolve_entries
(person_resolution) / parse / confirm_business for the same truthful progress as
voice, but never upload audio or run ASR/local rules. The exact structured
assignment form bypasses the LLM entirely: server-generated action ids, existing
person authorization (member/check_assignee) and Card confirm validation.
"""
import asyncio, copy, hashlib, json, re, time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Literal
from fastapi import Depends, BackgroundTasks
from pydantic import Field
from sqlalchemy import text
from app import demo_mvp as m
from app.models import Session, Record, now, uid
from app.service import unpack
from app.voice_model import ModelError, validate

TERMINAL = {'succeeded', 'needs_attention', 'blocked', 'unknown', 'cancelled', 'failed'}
STATUS_MAP = {
    'draft': 'draft', 'processing': 'processing', 'succeeded': 'dispatched',
    'needs_attention': 'needs_review', 'blocked': 'blocked', 'unknown': 'unknown',
    'cancelled': 'cancelled', 'failed': 'failed',
}

REVIEW_REASONS = {
    'MODEL_ATTENTION_REQUIRED': '指令信息不完整或需人工核对',
    'MODEL_CANDIDATE_INVALID': '模型候选结果无效，需人工核对',
    'PERSON_RESOLUTION_REQUIRED': '负责人不明确或未匹配，需人工选择',
    'PERSON_SELECTION_REQUIRED': '负责人不唯一，需人工选择',
    'PERSON_EVIDENCE_NOT_UNIQUE': '负责人证据不唯一，需人工选择',
    'PERSON_RECIPIENT_CONFLICT': '原文负责人与选择冲突，需人工核对',
    'PERSON_DIRECTORY_CHANGED_REVIEW': '目录已变化，需重新核对负责人',
    'DEADLINE_UNRESOLVED': '截止时间不明确，需人工补填',
    'DEADLINE_IN_PAST': '截止时间已过期，需人工核对',
    'DUE_CONFLICT': '截止时间存在冲突，需人工核对',
    'DUE_CONFIRMATION_REQUIRED': '缺少截止时间或明确不设截止',
    'MULTI_ACTION_REVIEW_REQUIRED': '多条指令需人工逐条确认',
    'ACTION_KIND_UNSUPPORTED': '指令类型不支持自动下派，需人工处理',
    'TASK_SELECTION_REQUIRED': '需要选择关联任务',
    'TIMEZONE_REQUIRED': '录入时间缺少时区',
    'INPUT_TIME_OR_INSTRUCTION_REQUIRES_REVIEW': '录入时间或指令需核对',
}

# Fields never exposed on the public text_command/assignment view.
HIDDEN = ('model_claim', 'model_result', 'authorization_configuration_sha256',
          'authorization_generation', 'delegate_actor_id', 'delegate_grant_version',
          'delegate_live_text_authorized', 'live_profile_sha256', 'live_stage_id',
          'member_actor_id', 'member_live_authorized', 'trial_grant_snapshot', 'person_binding_evidence', 'person_roster_revision')


class TextCommandCreate(m.Keyed):
    """Validate an idempotent keyboard command and its client-supplied entry time."""
    text: str = Field(min_length=1, max_length=10000)
    entered_at: str


class TextCommandConfirm(m.Keyed):
    """Validate versioned actions for manual command confirmation."""
    version: int = Field(ge=1)
    manual_text_usable: bool = False
    actions: list[m.Card] = Field(min_length=1, max_length=20)


class TextCommandCancel(m.Keyed):
    """Validate the version required for an idempotent cancellation."""
    version: int = Field(ge=1)


class AssignmentCreate(m.Keyed):
    """Validate an exact assignment with directory and authorization revisions."""
    title: str = Field(min_length=1, max_length=1000)
    assignee_id: str = Field(min_length=1, max_length=128)
    due_at: str | None = None
    no_due: bool = False
    category: Literal['execution'] = 'execution'
    roster_revision: str = Field(min_length=64, max_length=64)
    authorization_revision: int = Field(ge=1)


def entered_anchor(value):
    """tz-aware, bounded server anchor against clock tampering."""
    parsed = m.aware(value)
    at = datetime.now(timezone.utc)
    if parsed < at - timedelta(days=1) or parsed > at + timedelta(minutes=5):
        m.fail('ENTERED_AT_OUT_OF_RANGE', 422)
    return parsed.astimezone(ZoneInfo('Asia/Shanghai')).isoformat()


def directory_context(db):
    """Capture validated directory revisions for guarded dispatch writes."""
    from app.enterprise_directory import row_control, current, version_guard
    from app.directory_provider import DirectoryError
    if row_control(db) is None:
        return None
    try:
        _, _, cv, snapshot = current(db)
        binding = {'roster_revision': snapshot['roster_revision'],
                   'authorization_revision': cv['authorization_revision']}
        version_guard(cv, snapshot, **binding)
        db.info['directory_guard'] = binding
        return binding
    except DirectoryError as error:
        m.fail(str(error), 409)


def classify_state(code):
    """Map processing errors to failed, unknown, blocked or review states."""
    if code in ('QUEUE_TIMEOUT', 'PROCESSING_DEADLINE_EXCEEDED'):
        return 'failed'
    if code in ('MODEL_PROVIDER_RESULT_UNKNOWN', 'MODEL_PROVIDER_REVISION_UNKNOWN',
                'MODEL_USAGE_OUT_OF_BOUNDS', 'MODEL_RESPONSE_TOO_LARGE',
                'MODEL_OUTPUT_INCOMPLETE', 'MODEL_UNEXPECTED_REASONING_OR_TOOL',
                'PROVIDER_RESULT_UNKNOWN'):
        return 'unknown'
    if code in ('MODEL_NOT_CONFIGURED', 'MODEL_INPUT_NOT_APPROVED_NO_REQUEST',
                'MODEL_INPUT_INVALID', 'MODEL_CONFIG_INVALID',
                'MODEL_INPUT_TOKEN_BOUND_EXCEEDED'):
        return 'blocked'
    if code.startswith(('MODEL_BUDGET', 'MODEL_REQUEST_LIMIT', 'MODEL_PRICING',
                        'MODEL_KEY', 'LIVE_', 'DIRECTORY_', 'DELEGATE_', 'ADMIN_',
                        'ROSTER_', 'AUTOMATION_', 'FEATURE_', 'CAPTURE_',
                        'CSRF_', 'ORIGIN_', 'JSON_', 'HTTPS_', 'AUTH_')):
        return 'blocked'
    return 'needs_attention'


def compile_text_entries(db, user, content, plan, entered_at):
    """Compile one LLM action into confirmed-card-ready entries reusing voice."""
    from app.recording_workflow import compile_model, parse
    from app.directory_recipients import resolve_entries, spoken_deadline_hint, relax_soft_due, SOFT_TIMING
    from app.person_selections import apply_resolution
    from app.demo_rules import EXPLICIT_NO_DUE
    try:
        validate(m.json.dumps(plan, ensure_ascii=False), content)
    except ModelError:
        m.fail('MODEL_CANDIDATE_INVALID')
    plan = relax_soft_due(plan)
    if plan.get('needs_attention'):
        m.fail('MODEL_ATTENTION_REQUIRED')
    actions = plan.get('actions') or []
    if len(actions) != 1:
        m.fail('MULTI_ACTION_REVIEW_REQUIRED')
    action = actions[0]
    if action.get('speech_act') not in ('direct', 'correction') or action.get('missing_fields'):
        m.fail('MODEL_ATTENTION_REQUIRED')
    if action.get('category') not in ('execution', 'report', 'confirmation', 'query'):
        m.fail('ACTION_KIND_UNSUPPORTED')
    soft = None
    if re.fullmatch(SOFT_TIMING, action.get('due_text') or ''):
        soft = action['due_text']
        action = {**action, 'due_text': None}
        plan = {**plan, 'actions': [action]}
    entries = compile_model(db, user, content, plan, entered_at=entered_at, allow_unresolved=True)
    entry = entries[0]
    if entry['category'] == 'query':
        return parse(db, user, content, prepared_actions=[entry], entered_at=entered_at)
    # Match voice's "no deadline mentioned" allowance before the full-source bind.
    if entry['category'] == 'execution' and not entry.get('due_text') and not EXPLICIT_NO_DUE.search(content):
        checked = re.sub(re.escape(soft) + r'(?!\s*(?:内|以内|之内|后|以后|之后|前|以前|之前))', '', content, count=1) if soft else content
        if spoken_deadline_hint(checked):
            m.fail('DEADLINE_UNRESOLVED')
        entry['unspecified_due_allowed'] = True
    resolution = resolve_entries(db, user, content, entries, saved=None,
                                 mention=action.get('assignee_mention'),
                                 speech_act=action.get('speech_act'))
    if not resolution.get('automatic_binding'):
        m.fail('PERSON_SELECTION_REQUIRED')
    if entry.get('selection_blocked_code') and resolution.get('automatic_binding'):
        m.fail(entry['selection_blocked_code'])
    prepared = apply_resolution(entries, resolution, resolution['selected_id'])
    return parse(db, user, content, prepared_actions=prepared, entered_at=entered_at)


def create_dispatch_input(db, user, content, entered_at, prepared, *, source_id):
    """Persist prepared text actions as a draft input with source and directory bindings."""
    key = hashlib.sha256(m.canonical([m.ORG, user['id'], 'manual_text', source_id]).encode()).hexdigest()
    row = m._new(db, 'input', {
        'text': content, 'entered_at': entered_at, 'source_type': 'manual_text',
        'source_id': source_id, 'source_ref': None, 'acquired_at': None,
        'transcript_recorded_at': None, 'transcript_status': 'provided',
        'transcript_completeness': 'full',
        'permission_declaration': 'user_declared_local_demo',
        'timezone': 'Asia/Shanghai', 'source_canonical_id': source_id,
        'received_at': now(), 'provider_completeness_verified': False,
        'recording_time_verified': False, 'source_authenticity': 'owner_provided_text',
        'state': 'draft', 'created_by': m.actor(user), 'provider': 'live_model',
        'actions': prepared, 'results': [],
        'directory_binding': dict(db.info.get('directory_guard') or {}),
    })
    m._new(db, 'mvp_source', {'input_id': row.id, 'text_sha256': hashlib.sha256(content.encode()).hexdigest()}, key)
    m._audit(db, 'draft_created', user, row.id)
    return row


def resource_snapshot(db, user, results):
    """Return current task snapshots for results still visible to the creator."""
    out = []
    for r in results or []:
        if r.get('resource_kind') not in ('task', 'task_request'):
            continue
        try:
            row = m._get(db, r['resource_id'], r['resource_kind'], user, creator_only=True)
            v = m._view(row)
            out.append({'action_id': r.get('action_id'), 'resource_kind': row.kind,
                        'resource_id': row.id,
                        'category': 'execution' if row.kind == 'task' else v.get('request_kind'),
                        'status': v.get('status'), 'title': v.get('title'),
                        'assignee': v.get('assignee'), 'due_at': v.get('due_at'),
                        'no_due': v.get('no_due'), 'task_saved': True,
                        'external_delivery': 'not_sent'})
        except m.HTTPException:
            continue
    return out


def _commit_dispatch(db, row, user, view, flow):
    """Commit dispatch after policy, event and directory guards pass."""
    if m.settings.mode != 'personal_pilot':
        db.commit()
        return view
    from app.personal_policy import authorization_commit
    from app.recording_workflow import assert_authorization, bind_delegated_workflow
    from app.enterprise_directory import validate_write_guard
    from app.directory_provider import DirectoryError
    from app.task_events import flush
    with authorization_commit(m.settings.state_dir):
        assert_authorization(flow)
        flush(db)
        if user.get('role') == 'member':bind_delegated_workflow(db, flow, user)
        try:
            validate_write_guard(db)
        except DirectoryError as error:
            m.fail(str(error), 409)
        db.commit()
    return view


def apply_text_command(db, user, row, content, plan, entered_at, *, commit=True):
    """Compile and confirm a model plan, persist its resources and optionally commit."""
    from app.recording_workflow import card as recording_card
    prepared = compile_text_entries(db, user, content, plan, entered_at)
    input_row = create_dispatch_input(db, user, content, entered_at, prepared,
                                      source_id='text-command-' + row.id)
    result = m.confirm_business(input_row.id, m.Confirm(
        idempotency_key='text-command-confirm-' + row.id, version=input_row.version,
        manual_text_usable=False, actions=[recording_card(v) for v in prepared]),
        user, db, confirmation_method='automatic_workbench', commit=False)
    value = unpack(row)
    flow = copy.deepcopy(value.get('workflow') or {})
    flow.update(state='succeeded', phase='complete', code=None, deadline_at=None,
                evidence_kind='live_model_transcript')
    resources = resource_snapshot(db, user, result.get('results'))
    value.update(workflow=flow, state='succeeded', input_id=input_row.id,
                 results=result.get('results'), resources=resources, dispatched_at=now())
    for entry in prepared:
        evidence = entry.get('person_binding_evidence') or entry.get('person_resolution') or {}
        if evidence.get('rule_version') and evidence.get('directory_revision'):
            m._audit(db, 'person_identity_resolved', user, row.id,
                     details={k: evidence.get(k) for k in
                              ('original_mention', 'rule_version', 'match_rule',
                               'directory_revision', 'authorization_revision',
                               'organization_id', 'original_text_sha256',
                               'full_identity_candidate_count')}
                             | {'selected_id': entry['assignee_id'],
                                'automatic_binding': True, 'origin': 'keyboard_text'})
    m._cas(db, row, row.version, value)
    m._audit(db, 'text_command_dispatched', user, row.id,
             details={'input_id': input_row.id, 'scope': 'workbench_only',
                      'notifications_sent': False, 'external_delivery': 'not_sent'})
    view = text_command_view(row, db, user)
    if commit:
        return _commit_dispatch(db, row, user, view, flow)
    return view


def text_command_view(row, db=None, user=None):
    """Return a public command view with private workflow fields removed."""
    value = m._view(row)
    value.update(deleted=bool(value.get('deleted')))
    flow = copy.deepcopy(value.get('workflow') or {})
    for key in HIDDEN:
        flow.pop(key, None)
    if flow.get('person_selection'):
        flow['person_selection'] = {'id': row.id, 'state': flow['person_selection'].get('state')}
    value['workflow'] = flow
    state = value.get('state', 'draft')
    value['status'] = STATUS_MAP.get(state, state)
    value['task_saved'] = state == 'succeeded' and bool(value.get('resources'))
    value['external_delivery'] = 'not_sent'
    value['notifications_sent'] = False
    value['resources'] = value.get('resources') or []
    value['code'] = flow.get('code')
    if state == 'needs_attention':
        value['reason'] = REVIEW_REASONS.get(value['code'], value['code'])
    return value


def assignment_view(row, db=None, user=None):
    """Return assignment persistence status and workbench resource snapshots."""
    value = m._view(row)
    value.update(deleted=bool(value.get('deleted')))
    value['task_saved'] = value.get('resource_id') is not None
    value['external_delivery'] = 'not_sent'
    value['notifications_sent'] = False
    value['resources'] = value.get('resources') or []
    return value


def block_revoked_command(identifier, user, expected, code):
    """Maintenance-only terminalization; never applies tasks or rebinds authority.

    A fresh transaction cannot inherit a revoked business-write guard. The
    original actor, version and processing state fence concurrent cancellation
    and completed dispatch. Only the command's failure metadata is written.
    """
    with Session() as db:
        db.execute(text('BEGIN IMMEDIATE'))
        row = m._get(db, identifier, 'text_command', user, creator_only=True)
        value = unpack(row)
        flow = value.get('workflow') or {}
        if row.version != expected or value.get('deleted') or flow.get('state') != 'processing':
            return
        if value.get('input_id') or value.get('resources'):
            return
        flow.update(state='blocked', phase=None, code=code, deadline_at=None)
        value.update(workflow=flow, state='blocked')
        m._cas(db, row, expected, value)
        m._audit(db, 'text_command_authorization_blocked', user, row.id,
                 details={'code': code, 'notifications_sent': False})
        db.commit()


async def run_text_command(identifier, user, analyzer):
    """Resume guarded processing without repeating an unresolved provider attempt."""
    from app.recording_workflow import checkpoint, assert_authorization, bind_delegated_workflow, ModelChanged
    with Session() as db:
        row = m._get(db, identifier, 'text_command', user, creator_only=True)
        value = unpack(row)
        flow = value.get('workflow', {})
        if value.get('deleted') or flow.get('state') != 'processing':
            return
        db.info['directory_guard'] = value.get('directory_context')
        expected = row.version
        try:
            # A durable claim without a result is uncertain; never issue the request again.
            if flow.get('model_claim') and not flow.get('model_result'):
                flow.update(state='unknown', phase=None, code='MODEL_PROVIDER_RESULT_UNKNOWN')
                value.update(workflow=flow, state='unknown')
                m._cas(db, row, row.version, value)
                db.commit()
                return
            assert_authorization(flow)
            bind_delegated_workflow(db, flow, user)
            if getattr(analyzer, 'evidence_kind', None) != 'live_model_transcript':
                m.fail('MODEL_NOT_CONFIGURED', 409)
            if flow.get('live_stage_id') != analyzer.cfg['stage_id'] or flow.get('live_profile_sha256') != analyzer.sha:
                m.fail('LIVE_EXPLICIT_NEW_TRIGGER_REQUIRED', 409)
            if flow.get('phase') == 'queued' and time.time() >= flow['queue_deadline_epoch']:
                m.fail('QUEUE_TIMEOUT', 409)
            if time.time() >= flow['deadline_epoch']:
                if flow.get('model_claim') and not flow.get('model_result'):
                    raise TimeoutError()
                m.fail('PROCESSING_DEADLINE_EXCEEDED', 409)
            content = value['text']
            if not flow.get('model_result'):
                if flow.get('model_claim'):
                    raise TimeoutError()
                # Persist the attempt before contacting the provider so recovery cannot replay it.
                expected = checkpoint(db, row, value, expected, phase='extracting',
                                      model_claim={'at': now(), 'attempts': 1})
                model = await asyncio.wait_for(analyzer.analyze_text(
                    {'text': content, 'input_sha256': hashlib.sha256(content.encode()).hexdigest(),
                     'text_command_id': row.id}),
                    timeout=min(45, max(.01, flow['deadline_epoch'] - time.time())))
                if type(model) is not dict or model.get('evidence_kind') != 'live_model_transcript' or type(model.get('plan')) is not dict:
                    raise ValueError()
                db.expire_all()
                row = m._get(db, identifier, 'text_command', user, creator_only=True)
                value = unpack(row)
                flow = value.get('workflow', {})
                expected = checkpoint(db, row, value, expected, model_result=model,
                                      phase='applying', model_evidence_kind=model['evidence_kind'],
                                      model_execution=model.get('model_execution', 'live_deepseek_transcript'))
            else:
                model = flow['model_result']
            db.expire_all()
            row = m._get(db, identifier, 'text_command', user, creator_only=True)
            value = unpack(row)
            if row.version != expected:
                raise ModelChanged()
            if time.time() >= flow['deadline_epoch']:
                m.fail('PROCESSING_DEADLINE_EXCEEDED', 409)
            apply_text_command(db, user, row, value['text'], model['plan'], value['entered_at'], commit=True)
        except ModelChanged:
            db.rollback()
        except Exception as error:
            db.rollback()
            try:
                bind_delegated_workflow(db, flow, user)
            except m.HTTPException as authorization_error:
                db.rollback()
                block_revoked_command(identifier, user, expected, str(authorization_error.detail))
                return
            row = m._get(db, identifier, 'text_command', user, creator_only=True)
            value = unpack(row)
            if row.version == expected:
                code = str(error.detail) if isinstance(error, m.HTTPException) else (
                    str(error) if isinstance(error, ModelError) else 'PROVIDER_RESULT_UNKNOWN')
                state = classify_state(code)
                saved_flow = value.get('workflow') or {}
                saved_flow.update(state=state, code=code)
                value.update(workflow=saved_flow, state=state)
                m._cas(db, row, row.version, value)
                db.commit()


async def recover_text(application):
    """Resume commands only for owners, members and delegates still authorized."""
    if m.settings.mode != 'personal_pilot':
        return
    analyzer = getattr(application.state, 'recording_analyzer', None)
    if getattr(analyzer, 'evidence_kind', None) != 'live_model_transcript':
        return
    from sqlalchemy import select
    from app.personal_auth import policy, user as owner
    from app.delegate_grant import grants, active
    from app.personal_auth import delegate_user
    cfg, _ = policy()
    user = owner(cfg)
    with Session() as db:
        ids = [r.id for r in db.scalars(select(Record).where(Record.kind == 'text_command'))
               if not unpack(r).get('deleted')
               and unpack(r).get('created_by', {}).get('id') == user['id']
               and unpack(r).get('workflow', {}).get('state') == 'processing']
    for identifier in ids:
        await run_text_command(identifier, user, analyzer)
    from app.personal_auth import directory_member,member_login_allowed,member_user
    member_work=[]
    with Session() as db:
        for row in db.scalars(select(Record).where(Record.kind=='text_command')):
            value=unpack(row);flow=value.get('workflow',{});creator=value.get('created_by',{}).get('id')
            if value.get('deleted') or flow.get('state')!='processing' or flow.get('member_live_authorized') is not True or flow.get('member_actor_id')!=creator:continue
            employee=directory_member(db,cfg,creator)
            if employee and member_login_allowed(db,creator):member_work.append((row.id,member_user(cfg,employee)))
    for identifier,member in member_work:
        await run_text_command(identifier,member,analyzer)
    delegated = []
    with Session() as db:
        for grant in grants(db, cfg):
            actor = unpack(grant)['actor_id']
            current = active(db, cfg, actor)
            if not current:
                continue
            delegate = delegate_user(cfg, actor, *current)
            delegated.extend((r.id, delegate) for r in db.scalars(select(Record).where(Record.kind == 'text_command'))
                             if not unpack(r).get('deleted')
                             and unpack(r).get('created_by', {}).get('id') == actor
                             and unpack(r).get('workflow', {}).get('state') == 'processing'
                             and unpack(r).get('workflow', {}).get('delegate_grant_version') == current[1])
    for identifier, delegate in delegated:
        await run_text_command(identifier, delegate, analyzer)


def capability(analyzer):
    """Describe model availability and exact assignment support for the workbench."""
    live = getattr(analyzer, 'evidence_kind', None) == 'live_model_transcript'
    budget_status = analyzer.status() if live else None
    enabled = bool(live and budget_status and budget_status.get('live_model_requests_enabled') is True)
    return {
        'text_command_dispatch_enabled': enabled,
        'structured_assignment_enabled': True,
        'provider_evidence': 'live_model_transcript' if live else 'not_configured',
        'automatic_dispatch_blocked_code': (budget_status.get('code') if live and budget_status else None),
        'model_budget': budget_status,
        'scope': 'workbench_only',
        'external_delivery': 'not_sent',
        'single_item_only': True,
    }


def register(app, *, auth):
    """Register authenticated text command and exact assignment endpoints."""
    @app.post('/api/v1/leader/text-commands')
    def create_text_command(body: TextCommandCreate, background_tasks: BackgroundTasks,
                            user=Depends(auth), db=Depends(m.dbdep)):
        """Persist an idempotent command and queue model work after preflight succeeds."""
        m._workspace(user)
        db.execute(text('BEGIN IMMEDIATE'))
        content = m.nonblank(body.text)
        entered_at = entered_anchor(body.entered_at)
        key, signature, replay = m._request(db, user, 'text-command', body)
        if replay is not None:
            return replay
        analyzer = getattr(app.state, 'recording_analyzer', None)
        context = directory_context(db) if getattr(analyzer, 'evidence_kind', None) == 'live_model_transcript' else None
        row = m._new(db, 'text_command', {
            'text': content, 'text_sha256': hashlib.sha256(content.encode()).hexdigest(),
            'request_key': body.idempotency_key,
            'entered_at': entered_at, 'source_type': 'keyboard_text',
            'created_by': m.actor(user), 'state': 'draft', 'workflow': {},
            'input_id': None, 'results': [], 'resources': [],
            'directory_context': context, 'external_delivery': 'not_sent',
            'notifications_sent': False,
        })
        value = unpack(row)
        if getattr(analyzer, 'evidence_kind', None) != 'live_model_transcript':
            value.update(state='blocked',
                         workflow={'state': 'blocked', 'phase': None,
                                   'code': 'MODEL_NOT_CONFIGURED',
                                   'evidence_kind': 'live_model_not_requested', 'deadline_at': None})
            m._cas(db, row, row.version, value)
            m._audit(db, 'text_command_blocked', user, row.id, details={'code': 'MODEL_NOT_CONFIGURED'})
            return m._finish(db, key, signature, text_command_view(row, db, user))
        live_fields = {}
        if 'pair_owner_revision' in db.info:
            live_fields['trial_grant_snapshot'] = copy.deepcopy(db.info['pair_owner_revision'])
        grant = db.info.get('delegate_grant_guard')
        if grant:
            live_fields['delegate_actor_id'] = grant[0]
            live_fields['delegate_grant_version'] = grant[1]
        delegated = user.get('access_scope') == 'delegated_owner_recipient'
        try:
            live_fields.update(analyzer.preflight_text(row, user, db, entered_at))
            if delegated:
                live_fields['delegate_live_text_authorized'] = True
            if user.get('role') == 'member' and user.get('access_scope') == 'member':
                live_fields.update(member_actor_id=user['id'], member_live_authorized=True)
        except ModelError as error:
            value.update(state='blocked',
                         workflow={'state': 'blocked', 'phase': None, 'code': str(error),
                                   'evidence_kind': 'live_model_not_requested', 'deadline_at': None})
            m._cas(db, row, row.version, value)
            m._audit(db, 'text_command_blocked', user, row.id, details={'code': str(error)})
            return m._finish(db, key, signature, text_command_view(row, db, user))
        queued = time.time()
        # Queue wait gets 30 seconds within a 150-second end-to-end processing window.
        deadline = queued + 150
        workflow = {'state': 'processing', 'phase': 'queued', 'code': None,
                    'evidence_kind': 'live_model_transcript',
                    'deadline_epoch': deadline, 'queue_deadline_epoch': queued + 30,
                    'queued_at': datetime.fromtimestamp(queued, timezone.utc).isoformat(),
                    'deadline_at': datetime.fromtimestamp(deadline, timezone.utc).isoformat(),
                    **live_fields}
        expected_authorization = None
        if m.settings.mode == 'personal_pilot':
            from app.personal_auth import policy
            _, control = policy()
            workflow['authorization_generation'] = control['generation']
            workflow['authorization_configuration_sha256'] = control['configuration_sha256']
            expected_authorization = {'generation': control['generation'],
                                      'configuration_sha256': control['configuration_sha256']}
        value.update(workflow=workflow, state='processing')
        m._cas(db, row, row.version, value)
        m._audit(db, 'text_command_queued', user, row.id)
        view = text_command_view(row, db, user)
        m._finish(db, key, signature, view, expected_authorization=expected_authorization)
        background_tasks.add_task(run_text_command, row.id, user, analyzer)
        return view

    @app.get('/api/v1/leader/text-commands')
    def list_text_commands(user=Depends(auth), db=Depends(m.dbdep)):
        """Return command views belonging to the authorized workspace actor."""
        from app.leader_console import own_rows
        m._workspace(user)
        items = [text_command_view(r, db, user)
                 for r in own_rows(db, user, ('text_command',))]
        return {'items': items, 'scope': 'workbench_only'}

    @app.get('/api/v1/leader/text-commands/{identifier}')
    def get_text_command(identifier: str, user=Depends(auth), db=Depends(m.dbdep)):
        """Return one command owned by the authorized workspace actor."""
        m._workspace(user)
        return text_command_view(m._get(db, identifier, 'text_command', user, creator_only=True), db, user)

    @app.post('/api/v1/leader/text-commands/{identifier}/cancel')
    def cancel_text_command(identifier: str, body: TextCommandCancel,
                            user=Depends(auth), db=Depends(m.dbdep)):
        """Cancel processing at the expected version before task resources exist."""
        m._workspace(user)
        db.execute(text('BEGIN IMMEDIATE'))
        row = m._get(db, identifier, 'text_command', user, creator_only=True)
        key, signature, replay = m._request(db, user, 'text-command-cancel:' + identifier, body)
        if replay is not None:
            return replay
        # Fence cancellation against background work that has advanced the command.
        if row.version != body.version:
            m.fail('VERSION_CONFLICT', 409)
        value = unpack(row)
        if value.get('deleted'):
            m.fail('RECORDING_DELETED', 409)
        flow = value.get('workflow') or {}
        if flow.get('state') != 'processing':
            m.fail('TEXT_COMMAND_NOT_PROCESSING', 409)
        if value.get('input_id') or value.get('resources'):
            m.fail('TEXT_COMMAND_ALREADY_DISPATCHED', 409)
        flow.update(state='cancelled', phase='complete', code='OWNER_CANCELLED_DISPATCH',
                    deadline_at=None, cancelled_at=now())
        value.update(workflow=flow, state='cancelled')
        m._cas(db, row, row.version, value)
        m._audit(db, 'text_command_dispatch_cancelled', user, row.id,
                 details={'tasks_preserved': True, 'external_delivery': 'not_sent'})
        return m._finish(db, key, signature,
                         {**text_command_view(row, db, user), 'operation': 'dispatch_cancelled',
                          'tasks_preserved': True, 'external_notifications_sent': False})

    @app.post('/api/v1/leader/assignments')
    def create_assignment(body: AssignmentCreate, user=Depends(auth), db=Depends(m.dbdep)):
        """Create an exact assignment and task using current recipient and policy guards."""
        m._workspace(user)
        db.execute(text('BEGIN IMMEDIATE'))
        key, signature, replay = m._request(db, user, 'assignment', body)
        if replay is not None:
            return replay
        title = m.nonblank(body.title)
        from app.enterprise_directory import current, version_guard, row_control
        from app.directory_provider import DirectoryError
        from app.delegate_grant import assignee as assigned_scope, pair_markers
        from app.task_events import context, queue
        if row_control(db) is not None:
            try:
                _, _, cv, snapshot = current(db)
                version_guard(cv, snapshot, roster_revision=body.roster_revision,
                              authorization_revision=body.authorization_revision)
            except DirectoryError as error:
                m.fail(str(error), 409)
            db.info['directory_guard'] = {'roster_revision': snapshot['roster_revision'],
                                          'authorization_revision': cv['authorization_revision']}
        person = m.member(db, body.assignee_id, member_scope=user.get('role') == 'member')
        if assigned_scope(db) is not None and user.get('role') != 'member':
            from app.delegate_grant import check_assignee
            check_assignee(db, body.assignee_id)
        due_at = body.due_at
        if due_at:
            m.aware(due_at)
            if body.no_due:
                m.fail('DUE_CONFLICT')
            if m.aware(due_at) <= datetime.now(timezone.utc):
                m.fail('DEADLINE_IN_PAST')
        elif not body.no_due:
            m.fail('DUE_CONFIRMATION_REQUIRED')
        action_id = m.uid()
        assignment = m._new(db, 'assignment', {
            'request_key': body.idempotency_key,
            'title': title, 'assignee_id': body.assignee_id, 'category': body.category,
            'due_at': due_at, 'no_due': body.no_due, 'created_by': m.actor(user),
            'directory_context': dict(db.info.get('directory_guard') or {}),
            'state': 'succeeded', 'resource_id': None, 'resources': [],
            'external_delivery': 'not_sent', 'notifications_sent': False,
        })
        data = {'confirmation_method': 'automatic_workbench', 'title': title,
                'assignee': person, 'created_by': m.actor(user), 'due_at': due_at,
                'no_due': body.no_due, 'status': 'open', 'input_id': None,
                'action_id': action_id}
        if m.settings.mode == 'personal_pilot' and user.get('role') != 'member':
            cfg, _, _, owner = context()
            markers = pair_markers(db, cfg, user['id'], body.assignee_id, owner)
            if markers:
                if len(markers) == 1:
                    data['two_person_actor'] = markers[0]
                else:
                    data['trial_pair'] = markers
        data.update(progress_percent=0, progress=[], reviews=[], report_history=[])
        data.update(m._progress_projection(data))
        task = m._new(db, 'task', data, action_id)
        queue(db, task, 'assignment', user)
        m._receipt(db, kind='assigned', creator=m.actor(user), author=m.actor(user),
                   content=title, task_id=task.id, event_id=action_id + ':assigned',
                   reply_metadata={'confirmation_method': 'automatic_workbench'})
        resource = {'action_id': action_id, 'resource_kind': 'task', 'resource_id': task.id,
                    'category': 'execution', 'status': 'open', 'title': title,
                    'assignee': person, 'due_at': due_at, 'no_due': body.no_due,
                    'task_saved': True, 'external_delivery': 'not_sent'}
        av = unpack(assignment)
        av.update(resource_id=task.id, resources=[resource])
        m._cas(db, assignment, assignment.version, av)
        m._audit(db, 'assignment_created', user, assignment.id,
                 details={'task_id': task.id, 'scope': 'workbench_only',
                          'notifications_sent': False, 'external_delivery': 'not_sent'})
        expected_authorization = None
        if m.settings.mode == 'personal_pilot':
            from app.personal_auth import policy
            _, control = policy()
            expected_authorization = {'generation': control['generation'],
                                      'configuration_sha256': control['configuration_sha256']}
        return m._finish(db, key, signature, assignment_view(assignment, db, user),
                         expected_authorization=expected_authorization)

    @app.get('/api/v1/leader/assignments')
    def list_assignments(user=Depends(auth), db=Depends(m.dbdep)):
        """Return exact assignments belonging to the authorized workspace actor."""
        from app.leader_console import own_rows
        m._workspace(user)
        return {'items': [assignment_view(r, db, user)
                          for r in own_rows(db, user, ('assignment',))],
                'scope': 'workbench_only'}

    @app.get('/api/v1/leader/assignments/{identifier}')
    def get_assignment(identifier: str, user=Depends(auth), db=Depends(m.dbdep)):
        """Return one exact assignment owned by the authorized workspace actor."""
        m._workspace(user)
        return assignment_view(m._get(db, identifier, 'assignment', user, creator_only=True), db, user)
