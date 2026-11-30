"""Register specified-link intake and controlled application-side DWS import routes.
Only exact supplied references enter the local import flow; preview performs no read.
Source references alone prove neither provider identity nor content authorization.
"""
import hashlib
import re

from fastapi import Depends
from pydantic import Field
from sqlalchemy import select, func

from app.models import Record
from app.service import unpack
from app import demo_mvp as m


class LinkRequest(m.Keyed):
    """Validate a keyed request containing one bounded minutes link."""
    source_url: str = Field(min_length=1, max_length=512)


def candidate_id(url):
    # Exact documented form only. No URL dereference, decoding or redirects.
    """Extract an ID only from the exact supported DingTalk minutes URL shape."""
    match = re.fullmatch(
        r'https://shanji\.dingtalk\.com/app/transcribes/([A-Za-z0-9_-]{1,256})',
        url,
        flags=re.ASCII,
    )
    if match is None:
        m.fail('INVALID_MINUTES_LINK')
    return match.group(1)


def persist_stop_status(db, row, *, expected_version, projection):
    """Internal handoff for a future authorized bridge; never an HTTP write API.

    It records only a conservative stop, not identity/ACL proof or successful
    content retrieval. Counters/evidence from real calls remain separate.
    """
    states = {'access_range_denied': 'ACCESS_RANGE_DENIED',
              'target_not_located': 'TARGET_NOT_LOCATED',
              'remote_tool_error': 'MCP_TOOL_ERROR',
              'response_unverified': 'SUCCESS_SCHEMA_UNVERIFIED'}
    state = projection.get('state')
    if row.kind != 'mvp_minutes_import' or row.organization_id != m.ORG:
        m.fail('NOT_FOUND', 404)
    if state not in states or projection.get('code') != states[state]:
        m.fail('INVALID_IMPORT_STOP')
    value = unpack(row)
    if value.get('input_id') is not None:
        m.fail('IMPORT_ALREADY_HAS_DRAFT', 409)
    value.update(state=state, code=states[state], automatic_retry_allowed=False,
                 list_fallback_allowed=False, draft_allowed=False)
    m._cas(db, row, expected_version, value)
    m._audit(db, 'minutes_import_stopped', value['created_by'], row.id,
             details={'code': states[state]})
    db.commit()
    return m._view(row)


def create_link_request(body,user,db):
    """Create or reuse an actor/source-bound local request without fetching content."""
    m._leader(user)
    target = candidate_id(body.source_url)
    key, signature, replay = m._request(db, user, 'minutes-import', body)
    if replay is not None:
        # Reuse identity but return the current stop state, never resurrect
        # a stale authorization_required snapshot after a remote refusal.
        return m._view(m._get(db, replay['id'], 'mvp_minutes_import', user, creator_only=True))
    source_key = hashlib.sha256(m.canonical([m.ORG, user['id'], target]).encode()).hexdigest()
    row = db.scalar(select(Record).where(
        Record.organization_id == m.ORG,
        Record.kind == 'mvp_minutes_import',
        Record.dedup == source_key,
    ))
    # Deduplicate the supplied source per actor without making any remote ownership claim.
    if row is None:
        row = m._new(db, 'mvp_minutes_import', {
            'source_url': body.source_url,
            'candidate_resource_id': target,
            'created_by': m.actor(user),
            'state': 'authorization_required',
            'code': 'AUTHORIZATION_REQUIRED',
            'request_only': True,
            'real_request_count': 0,
            'identity_verified': False,
            'authorization_proven': False,
            'transcript_completeness': 'unknown',
            'recorded_at': None,
            'input_id': None,
        }, source_key)
        m._audit(db, 'minutes_import_requested', user, row.id)
    return m._finish(db, key, signature, m._view(row))


def register(app, *, prefix, auth, dbdep):
    """Register authenticated preview, read, cancel, status and listing routes for imports."""
    @app.get(prefix + '/minutes-imports/{identifier}/preview')
    def preview(identifier: str, user=Depends(auth), db=Depends(dbdep)):
        """Describe bounded bridge commands without reading content or restarting a stopped import."""
        from app.dws_import import configuration
        m._leader(user)
        row = m._get(db, identifier, 'mvp_minutes_import', user, creator_only=True)
        if unpack(row)['state'] != 'authorization_required':
            return {'preview_only': True, 'real_request_count': 0,
                    'blocked': True, 'code': unpack(row)['code'],
                    'automatic_retry_allowed': False, 'list_fallback_allowed': False}
        target = unpack(row)['candidate_resource_id']; control = configuration()
        return {'preview_only': True, 'real_request_count': 0, 'adapter': 'dws-v1.0.65',
                'binding_configured': control is not None,
                'profile_ref': control['profile_ref'] if control and control['leader_id'] == user['id'] else None,
                'metadata_command': ['minutes', '+detail', '--id', target, '--artifacts', 'basic'],
                'transcript_command': ['minutes', '+transcript', '--id', target, '--direction', '0', '--page-limit', '5'],
                'automatic_retries': 0, 'external_writes': False}

    @app.post(prefix + '/minutes-imports/{identifier}/fetch')
    def fetch(identifier: str, body: m.Keyed, user=Depends(auth), db=Depends(dbdep)):
        """Start the explicit creator-owned import through the controlled signed bridge."""
        from app.dws_import import start
        m._leader(user)
        row = m._get(db, identifier, 'mvp_minutes_import', user, creator_only=True)
        return start(db, row, user, body)

    @app.post(prefix + '/minutes-imports/{identifier}/cancel')
    def cancel(identifier: str, body: m.Keyed, user=Depends(auth), db=Depends(dbdep)):
        """Cancel the creator-owned import without issuing another content read."""
        from app.dws_import import cancel as cancel_read
        m._leader(user)
        row = m._get(db, identifier, 'mvp_minutes_import', user, creator_only=True)
        return cancel_read(db, row, user)

    @app.get(prefix + '/minutes-imports/{identifier}')
    def status(identifier: str, user=Depends(auth), db=Depends(dbdep)):
        """Reconcile the creator-owned import with its signed bridge progress/result."""
        from app.dws_import import reconcile
        m._leader(user)
        row = m._get(db, identifier, 'mvp_minutes_import', user, creator_only=True)
        return reconcile(db, row, user)

    @app.post(prefix + '/minutes-imports')
    def request_import(body: LinkRequest, user=Depends(auth), db=Depends(dbdep)):
        """Accept one specified link into the local authorization-required import flow."""
        return create_link_request(body,user,db)

    @app.get(prefix + '/minutes-imports')
    def list_imports(user=Depends(auth), db=Depends(dbdep)):
        """Reconcile up to 50 recent creator-owned imports without broad source discovery."""
        from app.dws_import import reconcile
        m._leader(user)
        # Requests contain only the local actor and exact user-supplied reference.
        # Provider subject/account binding has NOT been established by this.
        rows = list(db.scalars(select(Record).where(
            Record.organization_id == m.ORG,
            Record.kind == 'mvp_minutes_import',
            func.json_extract(Record.data, '$.created_by.id') == user['id'],
        ).order_by(Record.created_at.desc()).limit(50)))
        return {'items': [reconcile(db, row, user) for row in rows
                          if unpack(row).get('created_by', {}).get('id') == user['id']]}
