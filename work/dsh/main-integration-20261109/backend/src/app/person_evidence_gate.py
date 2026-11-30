"""Fail-closed server gate for the isolated person-resolver prototype.
Person selection supplies server-created roster and plan checkpoints to local resolution.
TrustAnchor must come from server configuration, never a request or model result.
This module neither dispatches tasks nor accesses an enterprise directory."""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from app.local_person_candidates import Person, Alias, Roster, resolve


@dataclass(frozen=True)
class TrustAnchor:
    """Bind a local roster's path, content, scope, authorization revision and expiry."""
    path: Path
    content_sha256: str
    organization_id: str
    owner_id: str
    acl_revision: str
    authorized_ids: frozenset[str]
    expires_at: datetime


@dataclass(frozen=True)
class ActionEvidence:
    """Describe source-bound action and person spans with an optional attached department."""
    action_id: str
    source_sha256: str
    action_span: tuple[int, int]
    person_span: tuple[int, int]
    speech_act: str
    department_span: tuple[int, int] | None = None


@dataclass(frozen=True)
class PlanAnchor:
    """Bind a local plan checkpoint to its content hash and input, recording and resource versions."""
    path: Path
    content_sha256: str
    input_version: int
    recording_version: int
    resource_versions: tuple[tuple[str, int], ...]


def validate_plan(anchor, source_text, evidence):
    """Verify the immutable checkpoint and require one complete source-wide action."""
    if anchor is None or anchor.path.is_symlink() or not anchor.path.is_file():
        raise ValueError('TRUSTED_PLAN_REQUIRED')
    # Pin file content to the server-held hash before trusting any checkpoint fields.
    raw = anchor.path.read_bytes()
    if sha256(raw).hexdigest() != anchor.content_sha256:
        raise ValueError('PLAN_CHECKPOINT_CHANGED')
    plan = json.loads(raw)
    if (plan.get('format') != 'a1-person-single-action-checkpoint.1'
            or plan.get('input_version') != anchor.input_version
            or plan.get('recording_version') != anchor.recording_version
            or plan.get('resource_versions') != dict(anchor.resource_versions)
            or plan.get('source_sha256') != sha256(source_text.encode()).hexdigest()):
        raise ValueError('PLAN_REVISION_CHANGED')
    actions = plan.get('actions', [])
    # Temporary deliberate restriction: no automatic segmentation of multi-action
    # speech. Only one complete source-wide action can use this prototype gate.
    if len(actions) != 1 or actions[0].get('action_span') != [0, len(source_text)]:
        raise ValueError('COMPLETE_SINGLE_ACTION_REQUIRED')
    stored = actions[0]
    for field in ('action_id', 'speech_act'):
        if stored.get(field) != getattr(evidence, field):
            raise ValueError('ACTION_CHECKPOINT_MISMATCH')
    for field in ('action_span', 'person_span', 'department_span'):
        actual = getattr(evidence, field)
        if stored.get(field) != (list(actual) if actual is not None else None):
            raise ValueError('ACTION_CHECKPOINT_MISMATCH')
    return sha256(raw).hexdigest()


def load_roster(anchor, *, at=None):
    """Load a hash-bound, unexpired roster and derive its authorization-sensitive revision."""
    at = at or datetime.now(timezone.utc)
    if (at.tzinfo is None or anchor.expires_at.tzinfo is None
            or at >= anchor.expires_at or not anchor.acl_revision):
        raise ValueError('ROSTER_EXPIRED_OR_UNVERSIONED')
    if anchor.path.is_symlink() or not anchor.path.is_file():
        raise ValueError('ROSTER_SOURCE_INVALID')
    raw = anchor.path.read_bytes()
    if sha256(raw).hexdigest() != anchor.content_sha256:
        raise ValueError('ROSTER_CONTENT_CHANGED')
    value = json.loads(raw)
    if set(value) != {'format', 'organization_id', 'owner_id', 'people', 'aliases'}:
        raise ValueError('ROSTER_FORMAT_INVALID')
    if (value['format'] != 'a1-local-roster.1'
            or value['organization_id'] != anchor.organization_id
            or value['owner_id'] != anchor.owner_id):
        raise ValueError('ROSTER_SCOPE_MISMATCH')
    people = tuple(Person(**p) for p in value['people'])
    if (len({p.id for p in people}) != len(people)
            or any(not p.id or not p.name or p.organization_id != anchor.organization_id for p in people)
            or not anchor.authorized_ids.issubset({p.id for p in people})):
        raise ValueError('ROSTER_INCOMPLETE_OR_CONFLICTED')
    if any(type(p.active) is not bool for p in people):
        raise ValueError('ROSTER_ACTIVE_INVALID')
    aliases = tuple(Alias(**a) for a in value['aliases'])
    # ACL and expiry changes invalidate evidence even when roster bytes are unchanged.
    revision = sha256(json.dumps({'content':anchor.content_sha256,
                                 'acl_revision':anchor.acl_revision,
                                 'authorized_ids':sorted(anchor.authorized_ids),
                                 'expires_at':anchor.expires_at.isoformat()},sort_keys=True).encode()).hexdigest()
    return Roster(revision,anchor.organization_id,anchor.owner_id,people,
                  anchor.authorized_ids,True,True,aliases)


def resolve_verified(anchor, *, source_text, evidence, plan_anchor=None, original_assignee_id=None, at=None):
    """Validate source spans and server checkpoints before resolving the local person evidence."""
    checkpoint_sha = validate_plan(plan_anchor, source_text, evidence)
    roster = load_roster(anchor, at=at)
    if not evidence.action_id or sha256(source_text.encode()).hexdigest() != evidence.source_sha256:
        raise ValueError('ORIGINAL_EVIDENCE_CHANGED')
    a, b = evidence.action_span
    s, e = evidence.person_span
    if (any(type(n) is not int for n in (a,b,s,e))
            or not 0 <= a <= s < e <= b <= len(source_text)):
        raise ValueError('PERSON_SPAN_OUTSIDE_ACTION')
    action_text = source_text[a:b]
    # Conservative blocker supplements existing pipeline speech/intent gates.
    # It cannot promote a blocked/conditional model plan into a direct command.
    if evidence.speech_act not in ('direct','correction') or re.search(
            r'不要|别让|不让|取消|如果|假如|要是|是否|据说|说过|曾经|[“”「」『』"]',action_text):
        raise ValueError('NON_DIRECT_OR_UNCERTAIN_ACTION')
    mention = source_text[s:e]
    # Repeated mentions may have conflicting qualification; require clarification.
    if action_text.count(mention) != 1:
        raise ValueError('PERSON_SPAN_AMBIGUOUS')
    department = None
    if evidence.department_span is not None:
        d, f = evidence.department_span
        if (type(d) is not int or type(f) is not int or not a <= d < f <= s
                or not re.fullmatch(r'(?:的)?(?:工程师|经理|负责人)?', source_text[f:s])):
            raise ValueError('DEPARTMENT_SPAN_NOT_ATTACHED')
        department = source_text[d:f]
    result = resolve(roster,owner_id=anchor.owner_id,organization_id=anchor.organization_id,
                     source_text=action_text,mention=mention,department=department,
                     original_assignee_id=original_assignee_id)
    # The public gate keeps hashes for the full immutable source + scoped action.
    result.update(original_text_sha256=evidence.source_sha256,action_id=evidence.action_id,
                  action_span=[a,b],person_span=[s,e],
                  plan_checkpoint_sha256=checkpoint_sha,
                  action_text_sha256=sha256(action_text.encode()).hexdigest())
    return result
