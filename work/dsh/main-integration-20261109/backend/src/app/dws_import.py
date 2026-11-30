"""Application side of the signed spool, used by minutes-link import routes.
No CLI subprocess or network access occurs here; the bridge consumes signed files.
Keep account, generation, source and deadline checks bound to the same attempt.
"""
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import re
import secrets
import time

from sqlalchemy import select, text as sqltext

from app import demo_mvp as m
from app.config import settings
from app.models import Record, now
from app.service import unpack
from app.bridge_protocol import (BridgeError, load_control, publish, read_private,
                                 signed, spool, verified)


def configuration():
    """Load a safe bridge configuration, or return None when unavailable."""
    try:
        return load_control(settings.state_dir, settings.instance_id)
    except (BridgeError, OSError, ValueError):
        return None


def capabilities():
    """Describe configured bridge mode without starting an external read."""
    control = configuration()
    return {'enabled': control is not None, 'mode': control['mode'] if control else 'disabled',
            'external_writes': False, 'explicit_source_only': True}


def bound(db, user, control):
    """Require the current leader account and authorization version to match the bridge."""
    row = db.get(Record, control['account_id'])
    if row is not None:
        db.refresh(row)
    account = unpack(row) if row else {}
    if (user['id'] != control['leader_id'] or not row or row.kind != 'trial_account'
            or row.organization_id != m.ORG or account.get('enabled') is not True
            or account.get('subject_id') != user['id'] or account.get('role') != 'leader'
            or account.get('auth_version') != control['account_auth_version']):
        raise BridgeError('LEADER_BINDING_REQUIRED')


def request_for(value, control):
    """Build the immutable attempt envelope used in signed spool messages."""
    return {'version': 1, 'instance_id': settings.instance_id,
            'generation': value['bridge_generation'], 'binding_id': value['binding_id'],
            'leader_id': value['created_by']['id'], 'resource_id': value['candidate_resource_id'],
            'attempt_id': value['attempt_id'], 'expires_at': value['read_expires_at']}


def check_generation(value, control):
    """Reject revoked bridge bindings and sources outside the approved resource set."""
    if value['bridge_generation'] != control['generation'] or value['binding_id'] != control['binding_id'] or value['profile_ref'] != control['profile_ref']:
        raise BridgeError('BRIDGE_REVOKED')
    if value['candidate_resource_id'] not in control['allowed_resource_ids']:
        raise BridgeError('SOURCE_NOT_APPROVED')


def cancellation(value, control):
    """Publish a signed cancellation for the existing authorized attempt."""
    check_generation(value, control)
    root = spool(settings.state_dir)
    publish(root / 'cancel' / (value['attempt_id'] + '.json'), signed(request_for(value, control), control['key']))


def emit(value, control):
    """Publish the same signed read attempt without creating a new attempt identity."""
    check_generation(value, control)
    root = spool(settings.state_dir)
    publish(root / 'requests' / (value['attempt_id'] + '.json'), signed(request_for(value, control), control['key']))


def start(db, row, user, body, *, deadline=None):
    """Claim one authorized import attempt, commit it and publish its spool request."""
    # Serialize attempt decisions so concurrent requests cannot claim separate reads.
    db.execute(sqltext('BEGIN IMMEDIATE')); db.refresh(row)
    value = unpack(row)
    key, signature, replay = m._request(db, user, 'dws-fetch:' + row.id, body)
    if replay is not None or value.get('attempt_id') or value.get('input_id'):
        db.commit()
        return reconcile(db, row, user)
    if value['state'] != 'authorization_required':
        m.fail('IMPORT_STOPPED_NO_AUTOMATIC_RETRY', 409)
    try:
        control = load_control(settings.state_dir, settings.instance_id)
        bound(db, user, control)
        if value['candidate_resource_id'] not in control['allowed_resource_ids']:
            raise BridgeError('SOURCE_NOT_APPROVED')
        root = spool(settings.state_dir)
        heartbeat = verified(read_private(root / 'heartbeat.json', 8192), control['key'])
        if (heartbeat.get('generation') != control['generation'] or heartbeat.get('binding_id') != control['binding_id']
                or type(heartbeat.get('expires_at')) is not int or heartbeat['expires_at'] <= time.time()):
            raise BridgeError('BRIDGE_OFFLINE')
    except BridgeError as error:
        m.fail(error.code, 409)
    except (OSError, ValueError):
        m.fail('BRIDGE_DISABLED_OR_OFFLINE', 409)
    value.update(state='queued', code='DWS_READ_QUEUED', request_only=False,
                 attempt_id=secrets.token_hex(16), bridge_generation=control['generation'],
                 binding_id=control['binding_id'], profile_ref=control['profile_ref'],
                 source_read_mode=control['mode'], queued_at=now(),
                 real_request_count=None if control['mode']=='live_dws' else 0,
                 provider_http_request_count='not_observed',real_cli_commands_started=0,
                 read_expires_at=min(int(time.time()) + 60, control['expires_at'], deadline if deadline is not None else control['expires_at']),
                 automatic_retry_allowed=False, list_fallback_allowed=False)
    m._cas(db, row, row.version, value)
    m._audit(db, 'dws_read_requested', user, row.id, details={'profile_ref': control['profile_ref'], 'mode': control['mode']})
    m._finish(db, key, signature, m._view(row))
    # DB first, deterministic file second. Reconciliation repairs this crash gap
    # with exactly the same attempt, never by issuing another CLI attempt.
    try:
        emit(value, control)
    except (BridgeError, OSError):
        pass
    return m._view(row)


def actions(text, acquired_at):
    """Parse imported text into reviewable actions without guessing relative deadlines."""
    from app.demo_rules import parse_demo_text
    from app.batch_contract import normalize_dates
    normalized=normalize_dates(text)
    parsed = parse_demo_text(normalized, entered_at=acquired_at, tz='Asia/Shanghai')
    items = []
    for entry in parsed.get('actions', []):
        relative = bool(re.search(r'今天|明天|后天|本周|下周|星期|周[一二三四五六日天]', entry.get('due_text') or text))
        issues = list(entry.get('issues', []))
        # Import time is not recording time, so relative dates require human review.
        if relative:
            issues = [v for v in issues if '录入锚点' not in v and '不晚于录入时间' not in v]
            issues.append('原始录音时间未知，相对日期不能按导入时间换算；请人工填写期限')
        items.append({'action_id': m.uid(), 'category': entry.get('category', 'unknown'),
                      'title': entry.get('title') or text, 'assignee_mention': entry.get('assignee_mention'),
                      'due_at': None if relative else entry.get('due_at'), 'due_text': entry.get('due_text'), 'no_due': entry.get('no_due',False),
                      'linked_task_hint': entry.get('linked_task_hint'), 'evidence': entry.get('evidence', []),
                      'missing_fields': entry.get('missing_fields', []), 'issues': issues, 'rule_normalization':'explicit_calendar_v1' if normalized!=text else None})
    if not items or len(items) > 20:
        raise BridgeError('RULE_DRAFT_REQUIRES_REVIEW')
    return items


def validate_complete(result, value, control):
    """Validate a complete signed result's binding, transcript limits and acquisition time."""
    if result.get('request') != request_for(value, control) or result.get('profile_ref') != control['profile_ref'] or result.get('mode') != control['mode']:
        raise BridgeError('RESULT_BINDING_MISMATCH')
    if result.get('status') != 'complete' or result.get('code') != 'DWS_READ_COMPLETE':
        raise BridgeError('DWS_READ_FAILED')
    metadata = result.get('metadata'); transcript = result.get('transcript')
    if type(metadata) is not dict or type(transcript) is not dict:
        raise BridgeError('RESULT_SHAPE_INVALID')
    if metadata.get('resource_id') != value['candidate_resource_id'] or metadata.get('source_url') != value['source_url']:
        raise BridgeError('SOURCE_ID_MISMATCH')
    if metadata.get('recorded_at') is not None or metadata.get('recording_time_verified') is not False:
        raise BridgeError('UNVERIFIED_RECORDING_TIME')
    text = transcript.get('text')
    if (type(text) is not str or not text.strip() or len(text) > 10000
            or transcript.get('pagination_complete') is not True or transcript.get('endpoint_exhausted') is not True
            or type(transcript.get('pages')) is not int or not 1 <= transcript['pages'] <= 5
            or type(result.get('commands_started')) is not int or result['commands_started'] != 2):
        raise BridgeError('DWS_TRANSCRIPT_INCOMPLETE')
    try:
        acquired = datetime.fromisoformat(result['acquired_at'])
        queued = datetime.fromisoformat(value['queued_at'])
        if acquired.tzinfo is None or not queued <= acquired or acquired.timestamp() > value['read_expires_at']:
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise BridgeError('READ_DEADLINE_EXCEEDED') from None
    return metadata, transcript


def create_draft(db, row, value, result, control, user):
    """Reuse or create a content-bound draft from a validated bridge result."""
    metadata, transcript = validate_complete(result, value, control)
    body = transcript['text']; digest = hashlib.sha256(body.encode()).hexdigest()
    # Bind deduplication to actor and source; a changed transcript must not replace a draft.
    source_key = hashlib.sha256(m.canonical([m.ORG, user['id'], 'dws_minutes', value['candidate_resource_id']]).encode()).hexdigest()
    source = db.scalar(select(Record).where(Record.organization_id == m.ORG, Record.kind == 'mvp_source', Record.dedup == source_key))
    if source:
        saved = unpack(source)
        if saved['text_sha256'] != digest:
            raise BridgeError('SOURCE_CONTENT_CONFLICT')
        draft = m._get(db, saved['input_id'], 'input', user, creator_only=True)
    else:
        from app.person_resolution import enrich
        acquired = result['acquired_at']
        draft = m._new(db, 'input', {'text': body, 'entered_at': acquired,
            'source_type': 'dws_minutes', 'source_id': value['candidate_resource_id'],
            'source_ref': value['source_url'], 'source_canonical_id': value['candidate_resource_id'],
            'acquired_at': acquired, 'received_at': now(), 'transcript_recorded_at': None,
            'transcript_status': 'provided', 'transcript_completeness': 'full',
            'permission_declaration': 'server_bound_dws_read', 'timezone': 'Asia/Shanghai',
            'source_authenticity': 'dws_live_read' if control['mode'] == 'live_dws' else 'synthetic_dws_response',
            'source_read_mode': control['mode'], 'profile_ref': control['profile_ref'],
            'provider_start_time_ms': metadata['provider_start_time_ms'],
            'provider_pagination_complete': True, 'provider_completeness_verified': False,
            'recording_time_verified': False, 'semantic_completeness': 'unknown',
            'text_sha256': digest, 'provider_title': metadata['title'],
            'provider_duration_ms': metadata['duration_ms'], 'state': 'draft',
            'created_by': m.actor(user), 'provider': 'local_rules',
            'actions': enrich(db,user,actions(body,acquired)), 'results': []})
        m._new(db, 'mvp_source', {'input_id': draft.id, 'text_sha256': digest}, source_key)
        m._audit(db, 'dws_draft_created', user, draft.id, details={'import_id': row.id,
                 'profile_ref': control['profile_ref'], 'mode': control['mode'], 'text_sha256': digest})
    value.update(state='draft_ready', code='DWS_DRAFT_READY', input_id=draft.id,
                 acquired_at=result['acquired_at'], text_sha256=digest,
                 provider_title=metadata['title'], provider_duration_ms=metadata['duration_ms'],
                 transcript_completeness='full', pagination_complete=True,
                 recorded_at=None, recording_time_verified=False,
                 source_read_mode=control['mode'], cli_commands_started=2,
                 real_request_count=None if control['mode'] == 'live_dws' else 0,
                 real_cli_commands_started=2 if control['mode'] == 'live_dws' else 0,
                 identity_verified=False, profile_binding_verified=True,
                 authorization_proven=control['mode'] == 'live_dws', provider_http_request_count='not_observed')
    return value


def view(db,row,user):
    """Project import status with the linked draft's current confirmation state."""
    result=m._view(row)
    if result.get('input_id'):
        draft=m._get(db,result['input_id'],'input',user,creator_only=True)
        result['input_state']=unpack(draft)['state']
        result['input_confirmation_method']=unpack(draft).get('confirmation_method','human')
    return result


def reconcile(db, row, user):
    """Reconcile signed spool progress/results with the existing import attempt."""
    # Serialize attempt decisions so concurrent requests cannot claim separate reads.
    db.execute(sqltext('BEGIN IMMEDIATE')); db.refresh(row)
    value = unpack(row)
    if not value.get('attempt_id') or value['state'] not in ('queued', 'reading', 'cancelled'):
        db.commit(); return view(db,row,user)
    try:
        control = load_control(settings.state_dir, settings.instance_id)
        bound(db, user, control); check_generation(value, control)
        if value['state'] == 'cancelled':
            cancellation(value, control)
            db.commit(); return m._view(row)
        root = spool(settings.state_dir); result_path = root / 'results' / (value['attempt_id'] + '.json')
        # A result is usable only after signature and original attempt binding checks.
        if result_path.exists():
            result = verified(read_private(result_path), control['key'])
            if (type(result) is not dict or result.get('request') != request_for(value, control)
                    or result.get('mode') != control['mode'] or result.get('profile_ref') != control['profile_ref']):
                raise BridgeError('RESULT_BINDING_MISMATCH')
            if result.get('status') == 'complete':
                value = create_draft(db, row, value, result, control, user)
            else:
                # Error text is never copied or interpreted as an instruction.
                code = result.get('code')
                allowed = {'READ_OUTCOME_UNKNOWN', 'READ_CANCELLED', 'READ_DEADLINE_EXCEEDED',
                    'DWS_COMMAND_FAILED', 'DWS_BASIC_FAILED', 'DWS_BASIC_INCOMPLETE', 'SOURCE_ID_MISMATCH',
                    'DWS_METADATA_INVALID', 'SOURCE_METADATA_MISMATCH', 'DWS_TRANSCRIPT_FAILED',
                    'DWS_TRANSCRIPT_INCOMPLETE', 'DWS_TRANSCRIPT_EMPTY_OR_INVALID', 'DWS_TRANSCRIPT_COUNT_MISMATCH',
                    'TEXT_PROJECTION_INCOMPLETE', 'TEXT_LIMIT_EXCEEDED', 'PARAGRAPH_ID_CONFLICT',
                    'DWS_OUTPUT_LIMIT_EXCEEDED', 'DWS_BINARY_CHANGED', 'BRIDGE_READ_FAILED',
                    'BRIDGE_REVOKED', 'LEADER_BINDING_REVOKED', 'AUTHORIZATION_EXPIRED', 'INVALID_JSON'}
                value.update(state='cancelled' if code == 'READ_CANCELLED' else 'failed',
                             code=code if code in allowed else 'DWS_READ_FAILED',
                             cli_commands_started=result.get('commands_started'),
                             real_request_count=None if control['mode'] == 'live_dws' else 0)
        elif time.time() >= value['read_expires_at']:
            cancellation(value, control)
            raise BridgeError('READ_DEADLINE_EXCEEDED')
        else:
            emit(value, control)
            progress = root / 'progress' / (value['attempt_id'] + '.json')
            if progress.exists():
                report = verified(read_private(progress, 8192), control['key'])
                if report.get('request') != request_for(value, control):
                    raise BridgeError('RESULT_BINDING_MISMATCH')
                count=report.get('commands_started')
                if type(count) is not int or not 0<=count<=2:
                    raise BridgeError('RESULT_SHAPE_INVALID')
                value.update(state='reading', code='DWS_READING',cli_commands_started=count,
                             real_cli_commands_started=count if control['mode']=='live_dws' else 0)
    except BridgeError as error:
        value.update(state='failed' if value['state'] != 'cancelled' else 'cancelled', code=error.code)
    except (OSError, ValueError):
        value.update(state='failed' if value['state'] != 'cancelled' else 'cancelled', code='BRIDGE_DISABLED_OR_UNSAFE')
    if value != unpack(row):
        m._cas(db, row, row.version, value)
        if value['state'] in ('failed', 'cancelled'):
            m._audit(db, 'dws_import_stopped', user, row.id, details={'code': value['code']})
    db.commit()
    return view(db,row,user)


def cancel(db, row, user):
    """Persist cancellation and notify the bridge without retrying the read."""
    # Serialize attempt decisions so concurrent requests cannot claim separate reads.
    db.execute(sqltext('BEGIN IMMEDIATE')); db.refresh(row)
    value = unpack(row)
    if value.get('input_id') or value['state'] in ('failed', 'cancelled'):
        db.commit(); return m._view(row)
    value.update(state='cancelled', code='READ_CANCELLED', automatic_retry_allowed=False)
    m._cas(db, row, row.version, value); m._audit(db, 'dws_import_cancelled', user, row.id)
    db.commit()
    control = configuration()
    if control and value.get('attempt_id'):
        try:
            cancellation(value, control)
        except (BridgeError, OSError):
            pass
    return m._view(row)
