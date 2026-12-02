"""Persist workbench inputs, tasks, receipts and local workflow routes in Record storage.
Originally the local-only demo workflow, this module also supplies the shared
business operations and app factory used by the personal runtime. It does not
implement model execution, the production gateway, event intake or credential loader.
Keep provenance, actor access, version checks and idempotent responses together;
record mutations and queued task events must cross the same authorization commit."""
import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from contextlib import asynccontextmanager
import threading
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
import re

from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, OperationalError

from app.models import Base, Record, Session, engine, now, uid
from app.service import record, unpack, dump, task_view
from app.config import settings
from app import auth as trial_auth

ORG='demo-mvp-org'
SOURCE='demo_mvp'
ROOT=Path(__file__).resolve().parents[2]

class Strict(BaseModel):"""Reject extra fields and implicit type coercion in workflow request models.""";model_config=ConfigDict(extra='forbid',strict=True)
class Login(Strict):
    """Validate bounded local-account login credentials."""
    username:str=Field(min_length=1,max_length=64)
    password:str=Field(min_length=1,max_length=256)
class Logout(Strict):"""Represent the strict empty local logout request.""";pass
class DemoLogin(Strict):
    """Validate an opaque configured demo-login option ID."""
    option_id:str=Field(min_length=16,max_length=100,pattern=r'^[A-Za-z0-9_-]+$')
class Keyed(Strict):"""Require a bounded idempotency key for workflow mutations.""";idempotency_key:str=Field(min_length=8,max_length=100)
class SourceMode(Keyed):
    """Validate a versioned source-policy dispatch mode change."""
    version:int=Field(ge=1)
    dispatch_mode:Literal['source_auto','human']
class NewInput(Keyed):
    """Validate manually supplied text, timestamps and declared transcript provenance."""
    text:str=Field(min_length=1,max_length=10000)
    entered_at:str
    source_type:Literal['manual_text','dingtalk_ui_manual']='manual_text'
    source_id:str=Field(min_length=1,max_length=300)
    source_ref:str|None=Field(default=None,max_length=2000)
    acquired_at:str|None=None
    transcript_recorded_at:str|None=None
    transcript_status:Literal['provided','partial','unknown']='provided'
    transcript_completeness:Literal['full','partial','unknown']='unknown'
    permission_declaration:Literal['user_declared_local_demo']='user_declared_local_demo'
    timezone:Literal['Asia/Shanghai']='Asia/Shanghai'
class Card(Strict):
    """Describe one reviewed action with explicit recipient, deadline and task-link choices."""
    action_id:str
    category:Literal['report','confirmation','execution','query']
    title:str=Field(min_length=1,max_length=1000)
    assignee_id:str|None=None
    due_at:str|None=None
    no_due:bool=False
    linked_task_id:str|None=None
    notify:bool=False
class Confirm(Keyed):
    """Require a versioned complete set of reviewed action cards."""
    manual_text_usable:bool=False
    version:int=Field(ge=1)
    actions:list[Card]=Field(min_length=1,max_length=20)
class TaskAttachmentFields(Keyed):
    """Carry bounded attachment references alongside a mutation's idempotency key."""
    attachment_ids:list[Annotated[str,Field(pattern=r"^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$")]]=Field(default_factory=list,max_length=9)
class Progress(TaskAttachmentFields):
    """Validate employee progress, blocker operations and optional acceptance submission."""
    version:int=Field(ge=1)
    content:str=Field(min_length=1,max_length=3000)
    blockers:str|None=Field(default=None,max_length=3000)
    blocker_action:Literal['keep','set','clear']|None=None
    blocker_resolution_note:str|None=Field(default=None,max_length=3000)
    artifact:str|None=Field(default=None,max_length=3000)
    expected_at:str|None=None
    progress_percent:int|None=Field(default=None,ge=0,le=100)
    submit_for_acceptance:bool=False
    notify:bool=False
class KeyedVersion(Keyed):
    """Require a current record version for an idempotent mutation."""
    version:int=Field(ge=1)
class Review(TaskAttachmentFields):
    """Validate an acceptance or return decision with its reason and attachments."""
    version:int=Field(ge=1)
    decision:Literal['accept','return']
    reason:str=Field(min_length=1,max_length=2000)
class Reply(TaskAttachmentFields):
    """Validate report text or a structured confirmation outcome and attachments."""
    version:int=Field(ge=1)
    content:str=Field(min_length=1,max_length=3000)
    result:str|None=Field(default=None,max_length=3000)
    confirmation_outcome:Literal['confirmed','unconfirmed','exception']|None=None

def fail(code,status=422):
    """Raise a workflow HTTP error using the supplied code and status."""
    raise HTTPException(status,code)
def field_error(fields):
    """Raise structured field-validation errors when invalid fields were collected."""
    if fields:fail({'code':'FIELD_VALIDATION_FAILED','fields':fields})
def aware(value):
    """Parse a supplied timestamp and require an explicit timezone."""
    try:
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        if parsed.tzinfo is None:raise ValueError()
        return parsed
    except (AttributeError,ValueError,TypeError):fail('TIMEZONE_REQUIRED')
def nonblank(value):
    """Return trimmed nonempty text or reject a missing or whitespace-only value."""
    if not value or not value.strip():fail('TEXT_REQUIRED')
    return value.strip()
def canonical(value):
    """Serialize deterministic JSON for source and idempotency hashing."""
    return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False)
def member(db,value,*,member_scope=False):
    """Resolve a recipient through trial-auth assignment rules and optional member scope."""
    return trial_auth.member(db,value,member_scope=member_scope)
def actor(user):
    """Project the stable ID and display name stored with business actions."""
    return {k:user[k] for k in ('id','name')}
def dbdep():
    """Yield a request database session that closes when dependency processing ends."""
    with Session() as db:yield db

def _new(db,kind,data,dedup=None):
    """Insert an organization-scoped record with the workflow's required provenance fields."""
    return record(db,kind,{'source_kind':SOURCE,'synthetic':True,**data},dedup,ORG)
CONFIRMATION_LABELS={'confirmed':'已确认','unconfirmed':'无法核实','exception':'核实有异常'}

def _reply_projection(entry,default_schema='legacy.free_text'):
    """Project legacy or structured replies without inventing confirmation outcomes."""
    result=dict(entry)
    schema=result.get('result_schema',default_schema)
    outcome=result.get('confirmation_outcome') if schema=='confirmation.v1' else None
    recorded=outcome in CONFIRMATION_LABELS
    result.update(result_schema=schema,confirmation_outcome=outcome if recorded else None,outcome_recorded=recorded)
    return result

def _progress_projection(value):
    """Read-time legacy projection. Empty historical input never proves clearance."""
    if all(key in value for key in ('current_blockers','current_expected_at','expected_at_basis','blocker_history')):
        return {key:value[key] for key in ('current_blockers','current_expected_at','expected_at_basis','blocker_history')}
    blockers={'state':'unknown','text':None,'changed_at':None,'changed_by':None,'resolution_note':None}
    eta=None;history=[]
    for item in value.get('progress',[]):
        text=item.get('blockers')
        if isinstance(text,str) and text.strip():
            blockers={'state':'legacy_unresolved','text':text.strip(),'changed_at':item.get('updated_at'),'changed_by':item.get('author'),'resolution_note':None}
            history.append({'action':'legacy_observation','effective_state':'legacy_unresolved','effective_text':text.strip(),'resolution_note':None,'actor':item.get('author'),'at':item.get('updated_at'),'progress_entry_id':item.get('id')})
        expected=item.get('expected_at')
        if isinstance(expected,str) and expected.strip():
            try:
                parsed=datetime.fromisoformat(expected.strip().replace('Z','+00:00'))
                if parsed.tzinfo is not None:eta=expected.strip()
            except (ValueError,TypeError):pass
    return {'current_blockers':blockers,'current_expected_at':eta,'expected_at_basis':'legacy' if eta else 'unknown','blocker_history':history}

def _task_projection(value):
    """Project task blockers and report history consistently for old and new records."""
    result={**value,**_progress_projection(value)}
    result['report_history']=[_reply_projection(item) for item in value.get('report_history',[])]
    return result

def _view(row):
    """Project workflow record kinds with compatible reply and draft-deletion fields."""
    value=task_view(row)
    if row.kind=='input':
        value['can_delete']=bool(value.get('state')=='draft' and not value.get('deleted') and not value.get('results') and not value.get('confirmed_actions'))
    if row.kind=='task':return _task_projection(value)
    if row.kind=='task_request':
        schema=value.get('result_schema','legacy.free_text')
        value['result_schema']=schema
        if value.get('reply') is not None:value['reply']=_reply_projection(value['reply'],schema)
    elif row.kind=='mvp_receipt' and value.get('type')=='request_result':
        value=_reply_projection(value)
        value.setdefault('submitted_at',None)
    return value

def _validate_employee_progress(body):
    """Collect field-specific progress, blocker and submission validation errors."""
    fields={}
    if not body.content.strip():fields['content']='REQUIRED'
    if body.blocker_action=='set' and not (body.blockers or '').strip():fields['blockers']='REQUIRED'
    if body.blocker_action=='clear' and not (body.blocker_resolution_note or '').strip():fields['blocker_resolution_note']='REQUIRED'
    if body.blocker_action in ('keep','clear') and body.blockers is not None:
        if body.blocker_action=='clear' or body.blockers.strip():fields['blockers']='BLOCKER_OPERATION_CONFLICT'
    if body.blocker_action!='clear' and body.blocker_resolution_note is not None:
        fields['blocker_resolution_note']='BLOCKER_OPERATION_CONFLICT'
    if body.expected_at and body.expected_at.strip():
        try:aware(body.expected_at.strip())
        except HTTPException as error:fields['expected_at']=error.detail
    if body.submit_for_acceptance and not (body.artifact or '').strip():fields['artifact']='REQUIRED'
    field_error(fields)

def _apply_progress(value,body,user):
    """Derive effective blockers, ETA, progress entry and audit detail without writing."""
    current=_progress_projection(value)
    before=dict(current['current_blockers']);blockers=dict(before)
    action=body.blocker_action or ('set' if body.blockers and body.blockers.strip() else 'keep')
    if action=='keep':
        if (body.blocker_action is not None and body.blockers and body.blockers.strip()) or body.blocker_resolution_note is not None:fail('BLOCKER_OPERATION_CONFLICT')
    elif action=='set':
        text=nonblank(body.blockers)
        if body.blocker_resolution_note is not None:fail('BLOCKER_OPERATION_CONFLICT')
    elif body.blockers is not None:fail('BLOCKER_OPERATION_CONFLICT')
    else:nonblank(body.blocker_resolution_note)
    timestamp=now();entry_id=uid()
    if action=='set':blockers={'state':'reported','text':text,'changed_at':timestamp,'changed_by':actor(user),'resolution_note':None}
    elif action=='clear':blockers={'state':'cleared','text':None,'changed_at':timestamp,'changed_by':actor(user),'resolution_note':body.blocker_resolution_note.strip()}
    expected=current['current_expected_at'];basis=current['expected_at_basis']
    if body.expected_at and body.expected_at.strip():
        expected=body.expected_at.strip();aware(expected);basis='explicit'
    history=list(current['blocker_history'])
    history.append({'action':action,'effective_state':blockers['state'],'effective_text':blockers['text'],'resolution_note':body.blocker_resolution_note.strip() if action=='clear' else None,'actor':actor(user),'at':timestamp,'progress_entry_id':entry_id})
    effective={'current_blockers':blockers,'current_expected_at':expected,'expected_at_basis':basis,'blocker_history':history}
    entry={**body.model_dump(exclude={'version','idempotency_key'}),'id':entry_id,'blocker_action':action,'submitted_blockers':body.blockers,'submitted_expected_at':body.expected_at,'blockers':blockers['text'],'expected_at':expected,'current_blockers':blockers,'current_expected_at':expected,'expected_at_basis':basis,'author':actor(user),'updated_at':timestamp}
    return effective,entry,{'blocker_action':action,'before':before,'after':blockers,'resolution_note':entry['blocker_resolution_note'],'at':timestamp}

def _get(db,identifier,kind,user,*,creator_only=False):
    """Load a source-matched record only within the caller's creator or assignee access."""
    row=db.get(Record,identifier)
    if not row or row.organization_id!=ORG or row.kind!=kind:fail('NOT_FOUND',404)
    value=unpack(row)
    if value.get('source_kind')!=SOURCE:fail('NOT_FOUND',404)
    if creator_only or user['role']=='leader':allowed=value.get('created_by',{}).get('id')==user['id']
    else:allowed=value.get('assignee',{}).get('id')==user['id']
    if not allowed:fail('NOT_FOUND',404)
    return row

def _recording_link(value):
    """The recording a draft came from, if any; missing link means already detached."""
    recording_id=value.get('recording_id')
    source_ref=value.get('source_ref') or ''
    if not recording_id and source_ref.startswith('local-recording:'):
        recording_id=source_ref.removeprefix('local-recording:')
    return recording_id

def _recording_busy(db,user,identifier,value):
    """A linked recording still processing or with an unknown outcome blocks deletion."""
    recording_id=_recording_link(value)
    if not recording_id:return False
    try:recording=_get(db,recording_id,'leader_recording',user,creator_only=True)
    except HTTPException as error:
        if error.status_code==404:return False
        raise
    recorded=unpack(recording)
    return recorded.get('input_id')==identifier and not recorded.get('deleted') and (recorded.get('workflow') or {}).get('state') in ('processing','unknown')

def _deletable(db,user,row):
    """Return whether an untouched draft can be deleted without interrupting recording work."""
    value=unpack(row)
    if value.get('state')!='draft' or value.get('deleted') or value.get('results') or value.get('confirmed_actions'):return False
    return not _recording_busy(db,user,row.id,value)

def _input_view(db,user,row):
    """Project an input with deletion eligibility based on its linked recording state."""
    value=_view(row);value['can_delete']=_deletable(db,user,row)
    return value

def _leader(user):
    """Require the leader role for owner-only workflow operations."""
    if user['role']!='leader':fail('LEADER_REQUIRED',403)

def _workspace(user):
    """Leader OR ordinary enterprise member: only the whitelisted workbench paths.

    This is never a replacement for _leader on admin or other owner-only
    surfaces; every caller must be reviewed with the route.
    """
    if user.get('role') not in ('leader','member') or user.get('role') is None:fail('LEADER_REQUIRED',403)
def _employee_task(row,user):
    """Require the employee role and the task's exact assignee identity."""
    if user['role']!='employee' or unpack(row).get('assignee',{}).get('id')!=user['id']:fail('ASSIGNEE_REQUIRED',403)

def _request(db,user,route,body):
    """Bind an idempotency key to actor, route and payload, returning a matching saved response."""
    if settings.mode=='personal_pilot' and user.get('role')=='member':db.info['member_actor']=user
    if settings.mode=='personal_pilot' and user.get('role')=='leader':
        from app.attention_notifications import ensure
        ensure(db,user);db.info['workbench_actor']=user
    key=hashlib.sha256((user['id']+'\0'+route+'\0'+body.idempotency_key).encode()).hexdigest()
    payload=body.model_dump()
    # Omitted optional fields retain historical idempotency signatures.
    additions=('blocker_action','blocker_resolution_note') if isinstance(body,Progress) else ('confirmation_outcome',) if isinstance(body,Reply) else ()
    for field in additions:
        if payload[field] is None:payload.pop(field)
    if payload.get('attachment_ids')==[]:payload.pop('attachment_ids')
    signature=hashlib.sha256(canonical(payload).encode()).hexdigest()
    existing=db.scalar(select(Record).where(Record.organization_id==ORG,Record.kind=='mvp_idempotency',Record.dedup==key))
    if existing:
        value=unpack(existing)
        if value['signature']!=signature:fail('IDEMPOTENCY_CONFLICT',409)
        return key,signature,value['response']
    return key,signature,None

def _finish(db,key,signature,response,*,expected_authorization=None):
    """Persist the response and commit business writes under current authorization fences."""
    if settings.mode=='personal_pilot':
        from app.personal_auth import policy
        from app.personal_policy import authorization_commit,PolicyError
        def check():
            """Recheck current policy, member access and any expected roster or authorization version."""
            _,current=policy()
            if db.info.get('member_actor'):
                from app.personal_auth import directory_member,member_login_allowed
                actor=db.info['member_actor']
                cfg,_=policy()
                if actor.get('access_scope')!='member' or actor.get('member_id')!=actor['id'] or not directory_member(db,cfg,actor['id']) or not member_login_allowed(db,actor['id']):fail('AUTOMATION_AUTHORIZATION_CHANGED',409)
            if expected_authorization and (current['generation']!=expected_authorization['generation'] or expected_authorization.get('configuration_sha256',current['configuration_sha256'])!=current['configuration_sha256']):fail('AUTOMATION_AUTHORIZATION_CHANGED',409)
            if expected_authorization and expected_authorization.get('roster_revision'):
                from app.local_roster import load,RosterError
                try:roster=load()
                except RosterError as error:fail(str(error),409)
                if roster['revision']!=expected_authorization['roster_revision']:fail('ROSTER_REVISION_CHANGED',409)
        try:
            check();_new(db,'mvp_idempotency',{'signature':signature,'response':response},key)
            with authorization_commit(settings.state_dir):
                check()
                from app.enterprise_directory import validate_write_guard
                from app.directory_provider import DirectoryError
                try:validate_write_guard(db)
                except DirectoryError as error:fail(str(error),409)
                if db.info.get('workbench_actor'):
                    from app.attention_notifications import sync
                    sync(db,db.info['workbench_actor'])
                from app.task_events import flush
                flush(db)
                check()
                if db.info.get('capture_commit_guard'):db.info['capture_commit_guard']()
                if db.info.get('employee_commit_guard'):db.info['employee_commit_guard']()
                # Final decision boundary: no projection callbacks or policy
                # I/O after this directory fence, while both writer and
                # authorization gate remain held through the atomic commit.
                if db.info.get('member_workflow'):
                    from app.recording_workflow import bind_delegated_workflow
                    bind_delegated_workflow(db,*db.info['member_workflow'])
                try:validate_write_guard(db)
                except DirectoryError as error:fail(str(error),409)
                db.commit()
        except PolicyError:fail('AUTHORIZATION_COMMIT_BUSY',503)
    else:
        _new(db,'mvp_idempotency',{'signature':signature,'response':response},key);db.commit()
    return response

def _cas(db,row,version,value):
    """Update a workflow row only at the expected version, rejecting concurrent changes."""
    changed=db.execute(update(Record).where(Record.id==row.id,Record.organization_id==ORG,Record.version==version).values(data=dump(value),version=Record.version+1)).rowcount
    if not changed:db.rollback();fail('VERSION_CONFLICT',409)
    db.expire(row)

def _receipt(db,*,kind,creator,author,content,task_id=None,request_id=None,result=None,event_id=None,reply_metadata=None):
    """Create a provenance-tagged receipt for an assignment, query or workflow action."""
    return _new(db,'mvp_receipt',{'type':kind,'created_by':creator,'actor':author,'content':content,'result':result,'task_id':task_id,'request_id':request_id,**(reply_metadata or {})},event_id)

def _notice(db,receipt,recipient,message,event_id,*,title=None):
    """Store a local simulated notification linked to a receipt and event identity."""
    data={'receipt_id':receipt.id,'recipient_id':recipient,'state':'simulated_sent','message':message,'delivery_verification':'local_simulation_only'}
    if title is not None:data['title']=title
    return _new(db,'mvp_notice',data,event_id)

def _audit(db,event,user,resource_id,details=None):
    """Append an actor-attributed workflow audit record without committing."""
    _new(db,'audit',{'event':event,'actor':actor(user),'resource_id':resource_id,**({'details':details} if details is not None else {})})

SCOPES=('all','active','history')
ARCHIVED_STATUSES=('completed','cancelled')

def scope_archived(scope):
    """Map a supported task-list scope to its archive filter."""
    if scope not in SCOPES:fail('INVALID_TASK_FILTER')
    return {'all':None,'active':False,'history':True}[scope]

def _archive_marks(value):
    """Per-user archive marks; None means the legacy shared label is authoritative."""
    marks=value.get('archived_for')
    return marks if isinstance(marks,dict) else None

def _legacy_mark(value):
    """Project the legacy shared archive label when a timestamp exists."""
    at=value.get('archived_at')
    if not at:return None
    return {'at':at,'by':value.get('archived_by'),'legacy':True}

def archive_mark(value,user):
    """The current user's archive mark, or None when this person has not archived.

    A legacy shared archived_at is readable as archived for both parties while no
    per-user archive_for object exists.  Once archived_for exists (even empty) it
    is authoritative, so restoring one person never unarchives the other.
    """
    uid=(user or {}).get('id')
    marks=_archive_marks(value)
    if marks is not None:
        mark=marks.get(uid)
        return mark if isinstance(mark,dict) else None
    return _legacy_mark(value)

def archive_state(value,user):
    """Response fields for the acting user's archive state."""
    mark=archive_mark(value,user)
    return {'archived':mark is not None,
            'archived_at':mark.get('at') if mark else None,
            'archived_by':mark.get('by') if mark else None}

def archive_org_mark(value):
    """Org-level archive state: legacy label or any person's mark."""
    marks=_archive_marks(value)
    if marks:
        latest=max((mark for mark in marks.values() if isinstance(mark,dict)),
                   key=lambda mark:mark.get('at') or '',default=None)
        if latest:return latest
    return _legacy_mark(value)

def archive_parties(value):
    """Creator and assignee ids, in stable order and without duplicates."""
    result=[]
    for actor_value in (value.get('created_by') or {},value.get('assignee') or {}):
        uid=actor_value.get('id')
        if uid and uid not in result:result.append(uid)
    return result

def reject_archived(value,user=None):
    """Block writes only for a person who archived the task for themselves.

    user=None keeps the legacy shared check for old call sites.  A per-person
    archive is a personal view filter: the other party may keep working.
    """
    blocked=bool(value.get('archived_at') or value.get('archived_for')) if user is None else archive_mark(value,user) is not None
    if blocked:fail('TASK_ARCHIVED',409)

def terminal_task(value,status,at):
    """Set a terminal task status and its matching timestamp in one place."""
    if status not in ('completed','cancelled'):raise ValueError('TERMINAL_STATUS_REQUIRED')
    value['status']=status;value[status+'_at']=at
    return value

def any_task_row(db,identifier,user,*,creator_only=False):
    """Load a task or task_request row through the caller's existing scope check."""
    row=db.get(Record,identifier)
    if not row or row.organization_id!=ORG or row.kind not in ('task','task_request'):fail('NOT_FOUND',404)
    return _get(db,identifier,row.kind,user,creator_only=creator_only)

def archive_mutate(db,row,user,body,archived,*,org=False):
    """Apply or clear archive marks with CAS; True only when data changed.

    Individual archives write value['archived_for'][user.id] and keep a legacy
    archived_at/archived_by label on the first archive for old readers.  An
    explicit archived_for object is authoritative (even when empty), so a
    restore only affects the acting person and never the other party.  Org
    operations (admin, auto-archive) mark both parties and keep the shared label.
    Repeating the requested state is an idempotent no-op: no version bump and no
    second audit entry.  Archived tasks stay readable and are never deleted.
    """
    value=unpack(row)
    marks=_archive_marks(value)
    timestamp=now();actor_value=actor(user);uid=user['id']
    if org:
        parties=archive_parties(value)
        if archived:
            if value.get('status') not in ARCHIVED_STATUSES:fail('TASK_NOT_ARCHIVABLE',409)
            pending=[party for party in parties if archive_mark(value,{'id':party}) is None]
            legacy=_legacy_mark(value)
            if not pending and (marks is not None or legacy is not None):
                return False
            if not parties and not legacy:
                pending=[]
            if not pending and not legacy:
                # A task without visible parties still gets one shared label.
                pass
            else:
                new_marks=dict(marks or {})
                for party in pending:
                    new_marks[party]={'at':timestamp,'by':actor_value}
                value['archived_for']=new_marks
            if not value.get('archived_at'):
                value['archived_at']=timestamp;value['archived_by']=actor_value
        else:
            if marks is None and not value.get('archived_at'):return False
            value['archived_for']={}
            value.pop('archived_at',None);value.pop('archived_by',None)
            value['restored_at']=timestamp;value['restored_by']=actor_value
        _cas(db,row,body.version,value)
        return True
    if archived:
        if archive_mark(value,user) is not None:return False
        if value.get('status') not in ARCHIVED_STATUSES:fail('TASK_NOT_ARCHIVABLE',409)
        new_marks=dict(marks or {})
        new_marks[uid]={'at':timestamp,'by':actor_value}
        value['archived_for']=new_marks
        if not value.get('archived_at'):
            value['archived_at']=timestamp;value['archived_by']=actor_value
    else:
        mark=archive_mark(value,user)
        if mark is None:return False
        if marks is None:
            # Migrate the shared legacy label to the other party so restoring
            # this person does not silently unarchive the other party.
            new_marks={}
            for party in archive_parties(value):
                if party!=uid:new_marks[party]={'at':mark.get('at'),'by':mark.get('by'),'legacy':True}
        else:
            new_marks=dict(marks)
        new_marks.pop(uid,None)
        value['archived_for']=new_marks
        value.pop('archived_at',None);value.pop('archived_by',None)
        value['restored_at']=timestamp;value['restored_by']=actor_value
    _cas(db,row,body.version,value)
    return True

def archive_apply(db,user,identifier,body,*,archived,creator_only=False,route_prefix='employee',require=None,org=False):
    """Shared permission + idempotency + audit path for archive/restore routes.

    Returns (replay, context).  replay is the stored response for a repeated
    idempotency key; otherwise context is (key, signature, row).  require is
    the caller's extra Python scope check (employee owned()); a row outside it
    is hidden as NOT_FOUND, matching the list endpoints.
    """
    row=any_task_row(db,identifier,user,creator_only=creator_only)
    if require is not None and not require(unpack(row)):fail('NOT_FOUND',404)
    route=route_prefix+('-archive:' if archived else '-restore:')+identifier
    key,signature,replay=_request(db,user,route,body)
    if replay is not None:return replay,None
    changed=archive_mutate(db,row,user,body,archived,org=org)
    if changed:_audit(db,'task_archived' if archived else 'task_restored',user,identifier,{'status':unpack(row).get('status')})
    return None,(key,signature,row)

def confirm_business(identifier,body,user,db,*,confirmation_method='human',batch_id=None,commit=True):
    """Validate all reviewed actions before creating tasks, requests or query receipts."""
    if settings.mode=='personal_pilot' and any(a.notify for a in body.actions):fail('FEATURE_DISABLED',403)
    _workspace(user);row=_get(db,identifier,'input',user,creator_only=True)
    from app.delegate_grant import check_assignee
    from app.delegate_grant import assignee as assigned_scope
    if assigned_scope(db) is not None and user.get('role')!='member':
        for card in body.actions:
            if card.category!='query':check_assignee(db,card.assignee_id)
    key,signature,replay=_request(db,user,'confirm:'+identifier,body)
    if settings.mode=='personal_pilot':
        from app.enterprise_directory import row_control,current,version_guard
        from app.directory_provider import DirectoryError
        if row_control(db) is not None:
            try:
                _,_,cv,directory=current(db)
                for card in body.actions:
                    if card.category!='query':member(db,card.assignee_id,member_scope=user.get('role')=='member')
                frozen=unpack(row).get('directory_binding')
                if not frozen:fail('DIRECTORY_REVIEW_REQUIRED',409)
                version_guard(cv,directory,**frozen)
            except DirectoryError as error:fail(str(error),409)
    if replay is not None:return replay
    value=unpack(row)
    if (value['transcript_status']!='provided' or value['transcript_completeness']!='full') and not body.manual_text_usable:fail('MANUAL_TRANSCRIPT_CONFIRMATION_REQUIRED')
    if value['state']!='draft':fail('ALREADY_CONFIRMED',409)
    if row.version!=body.version:fail('VERSION_CONFLICT',409)
    ids=[a['action_id'] for a in value['actions']]
    if len(set(c.action_id for c in body.actions))!=len(ids) or set(c.action_id for c in body.actions)!=set(ids):fail('ACTION_SET_MISMATCH')
    # Validate the complete action set before creating any business result records.
    validated=[];person_confirmations=[]
    for card in body.actions:
        nonblank(card.title)
        target=None
        if card.linked_task_id:target=_get(db,card.linked_task_id,'task',user,creator_only=True)
        if card.category!='query':
            from app.person_resolution import validate_selection
            original_action=next(a for a in value['actions'] if a['action_id']==card.action_id)
            person_confirmation=validate_selection(db,user,original_action,card.assignee_id,target)
            if confirmation_method in ('test_auto_confirm','source_policy_auto_confirm'):
                label='测试策略' if confirmation_method=='test_auto_confirm' else '绑定来源策略'
                person_confirmation.update(method='test_policy_rule_selection' if confirmation_method=='test_auto_confirm' else 'bound_source_policy_rule_selection',confirmation_method=confirmation_method)
                person_confirmation['basis']=[text.replace('仍须领导确认','已由'+label+'批准（非人工）') for text in person_confirmation.get('basis',[])]
            if confirmation_method=='automatic_workbench':
                person_confirmation.update(method='automatic_authorized_rules',basis=[v.replace('仍须领导确认','程序自动校验；非人工确认') for v in person_confirmation.get('basis',[])])
            person_confirmations.append(person_confirmation)
        if card.category!='execution':
            from app.person_resolution import validate_task_reference
            original_action=next(a for a in value['actions'] if a['action_id']==card.action_id)
            validate_task_reference(db,user,original_action,target)
        if card.due_at:
            aware(card.due_at)
            if card.no_due:fail('DUE_CONFLICT')
        if card.category=='execution':
            member(db,card.assignee_id,member_scope=user.get('role')=='member')
            if card.linked_task_id:fail('EXECUTION_CANNOT_COPY_LINKED_TASK')
            if not card.due_at and not card.no_due:fail('DUE_CONFIRMATION_REQUIRED')
        elif card.category in ('report','confirmation'):
            if original_action.get('due_text') and not card.due_at and not card.no_due:fail('DUE_CONFIRMATION_REQUIRED')
            member(db,card.assignee_id,member_scope=user.get('role')=='member')
            if target and unpack(target)['assignee']['id']!=card.assignee_id:fail('LINKED_ASSIGNEE_MISMATCH')
        elif not target:fail('TASK_SELECTION_REQUIRED')
        validated.append((card,target))
    results=[]
    for card,target in validated:
        if card.category=='query':
            data=_task_projection(unpack(target))
            rec=_receipt(db,kind='query',creator=actor(user),author=actor(user),content=data['title'],task_id=target.id,result={'status':data['status'],'progress_percent':data['progress_percent'],'latest_progress':data['progress'][-1] if data['progress'] else None,'latest_report':data['report_history'][-1] if data['report_history'] else None,'current_blockers':data['current_blockers'],'current_expected_at':data['current_expected_at'],'expected_at_basis':data['expected_at_basis']},event_id=card.action_id)
            results.append({'action_id':card.action_id,'category':card.category,'resource_kind':'query_receipt','resource_id':rec.id,'task_id':target.id,'message':'查询快照已保存，未新增派单','result':unpack(rec)})
            continue
        data={'confirmation_method':confirmation_method,'test_batch_id':batch_id if confirmation_method=='test_auto_confirm' else None,'source_policy_id':batch_id if confirmation_method=='source_policy_auto_confirm' else None,'title':card.title.strip(),'assignee':member(db,card.assignee_id,member_scope=user.get('role')=='member'),'created_by':actor(user),'due_at':card.due_at,'no_due':card.no_due,'status':'open','input_id':row.id,'action_id':card.action_id}
        if settings.mode=='personal_pilot' and user.get('role')!='member':
            from app.delegate_grant import pair_markers
            from app.task_events import context
            cfg,_,_,owner=context()
            markers=pair_markers(db,cfg,user['id'],card.assignee_id,owner)
            if markers:
                if len(markers)==1:data['two_person_actor']=markers[0]
                else:data['trial_pair']=markers
        if card.category=='execution':
            data.update(progress_percent=0,progress=[],reviews=[],report_history=[])
            data.update(_progress_projection(data));kind='task'
        else:data.update(request_kind=card.category,linked_task_id=card.linked_task_id,reply=None,result_schema='confirmation.v1' if card.category=='confirmation' else 'free_text.v1');kind='task_request'
        task=_new(db,kind,data,card.action_id)
        from app.task_events import queue
        queue(db,task,'assignment',user)
        rec=_receipt(db,kind='assigned',creator=actor(user),author=actor(user),content=card.title,task_id=task.id if kind=='task' else card.linked_task_id,request_id=task.id if kind=='task_request' else None,event_id=card.action_id+':assigned',reply_metadata={'confirmation_method':confirmation_method,'test_batch_id':batch_id if confirmation_method=='test_auto_confirm' else None,'source_policy_id':batch_id if confirmation_method=='source_policy_auto_confirm' else None})
        if card.notify:_notice(db,rec,card.assignee_id,'收到本地模拟事项：'+card.title,card.action_id+':assigned')
        results.append({'action_id':card.action_id,'category':card.category,'resource_kind':kind,'resource_id':task.id,'task_id':task.id if kind=='task' else card.linked_task_id,'message':'已保存本地模拟执行任务' if kind=='task' else ('已创建工作台事项' if confirmation_method=='automatic_workbench' else '已创建模拟钉钉待办')})
    value.update(state='confirmed',confirmation_method=confirmation_method,confirmation_actor={'type':'test_policy' if confirmation_method=='test_auto_confirm' else 'bound_source_policy','policy_id':batch_id,'policy_version':1} if confirmation_method in ('test_auto_confirm','source_policy_auto_confirm') else ({'type':'automatic_workbench','id':user['id'],'scope':'workbench_only'} if confirmation_method=='automatic_workbench' else {'type':'human','id':user['id']}),manual_text_usable_confirmed=body.manual_text_usable,manual_text_confirmation={'actor':actor(user),'confirmed_at':now(),'scope':'visible_text_for_local_demo_only'} if body.manual_text_usable else None,confirmed_actions=[c.model_dump() for c in body.actions],person_confirmations=person_confirmations,results=results,confirmed_at=now())
    _cas(db,row,body.version,value);_audit(db,confirmation_method if confirmation_method in ('test_auto_confirm','source_policy_auto_confirm') else 'input_confirmed',user,row.id,details={'confirmation_method':confirmation_method,'batch_id':batch_id})
    response=_input_view(db,user,row)
    if commit:return _finish(db,key,signature,response)
    _new(db,'mvp_idempotency',{'signature':signature,'response':response},key)
    return response

def delete_business(identifier,body,user,db):
    """Soft-delete one draft owned by the caller. Never removes records or source rows."""
    from sqlalchemy import text
    _workspace(user)
    expected_authorization=None
    if settings.mode=='personal_pilot':
        from app.personal_auth import policy
        _,control=policy();expected_authorization={k:control[k] for k in ('generation','configuration_sha256')}
    db.execute(text('BEGIN IMMEDIATE'))
    row=_get(db,identifier,'input',user,creator_only=True)
    key,signature,replay=_request(db,user,'input-delete:'+identifier,body)
    if replay is not None:return replay
    value=unpack(row)
    if value.get('state')!='draft' or value.get('deleted') or value.get('results') or value.get('confirmed_actions'):
        fail('INPUT_NOT_EDITABLE',409)
    if row.version!=body.version:fail('VERSION_CONFLICT',409)
    if _recording_busy(db,user,identifier,value):fail('INPUT_RECORDING_BUSY',409)
    value.update(state='deleted',deleted=True,deleted_at=now(),deleted_by=actor(user),deleted_from_state='draft')
    _cas(db,row,body.version,value)
    _audit(db,'draft_deleted',user,row.id,details={'from_state':'draft','recording_id':_recording_link(value),'deleted_version':body.version+1})
    return _finish(db,key,signature,_input_view(db,user,row),expected_authorization=expected_authorization)

def create_text_input(body,user,db,*,commit=True):
    """Deduplicate an owned text source and create a locally parsed, enriched draft."""
    _workspace(user);nonblank(body.text);nonblank(body.source_id);aware(body.entered_at)
    for time_value in (body.acquired_at,body.transcript_recorded_at):
        if time_value:aware(time_value)
    key,signature,replay=_request(db,user,'input',body)
    if replay is not None:return replay
    stable_source=body.source_id
    if body.source_type=='dingtalk_ui_manual' and body.source_ref:
        try:
            parsed_ref=urlsplit(body.source_ref)
            if parsed_ref.scheme=='https' and parsed_ref.netloc=='shanji.dingtalk.com' and re.fullmatch(r'/app/transcribes/[A-Za-z0-9_-]+',parsed_ref.path):
                stable_source='url:'+parsed_ref.path
        except ValueError:fail('INVALID_SOURCE_REFERENCE')
    source_key=hashlib.sha256(canonical([ORG,user['id'],body.source_type,stable_source]).encode()).hexdigest()
    source_row=db.scalar(select(Record).where(Record.organization_id==ORG,Record.kind=='mvp_source',Record.dedup==source_key))
    if source_row:
        old=unpack(source_row)
        # Reusing a source cannot silently replace the text behind an existing draft.
        if old['text_sha256']!=hashlib.sha256(body.text.encode()).hexdigest():fail('SOURCE_CONTENT_CONFLICT',409)
        existing=_get(db,old['input_id'],'input',user,creator_only=True)
        response=_input_view(db,user,existing)
        if commit:return _finish(db,key,signature,response)
        _new(db,'mvp_idempotency',{'signature':signature,'response':response},key);return response
    from app.demo_rules import parse_demo_text
    try:parsed=parse_demo_text(body.text,entered_at=body.entered_at,tz='Asia/Shanghai')
    except (ValueError,OverflowError):fail('INPUT_TIME_OR_INSTRUCTION_REQUIRES_REVIEW')
    actions=[]
    if len(parsed.get('actions',[]))>20:fail('ACTION_LIMIT_EXCEEDED')
    for item in parsed.get('actions',[]):
        actions.append({'action_id':uid(),'category':item.get('category','unknown'),'title':item.get('title') or body.text,'assignee_mention':item.get('assignee_mention'),'due_at':item.get('due_at'),'due_text':item.get('due_text'),'no_due':item.get('no_due',False),'linked_task_hint':item.get('linked_task_hint'),'evidence':item.get('evidence',[]),'missing_fields':item.get('missing_fields',[]),'issues':item.get('issues',[])})
    if not actions:actions=[{'action_id':uid(),'category':'unknown','title':body.text,'assignee_mention':None,'due_at':None,'due_text':None,'linked_task_hint':None,'evidence':[body.text],'missing_fields':['category','assignee'],'issues':['请人工补全分类和对象']}]
    from app.person_resolution import enrich
    actions=enrich(db,user,actions)
    row=_new(db,'input',{**body.model_dump(exclude={'idempotency_key'}),'source_canonical_id':stable_source,'received_at':now(),'provider_completeness_verified':False,'recording_time_verified':False,'source_authenticity':'operator_assertion_only','state':'draft','created_by':actor(user),'provider':'local_rules','actions':actions,'results':[],**({'directory_binding':dict(db.info['directory_guard'])} if db.info.get('directory_guard') else {})})
    _new(db,'mvp_source',{'input_id':row.id,'text_sha256':hashlib.sha256(body.text.encode()).hexdigest()},source_key)
    _audit(db,'draft_created',user,row.id)
    response=_input_view(db,user,row)
    if commit:return _finish(db,key,signature,response)
    _new(db,'mvp_idempotency',{'signature':signature,'response':response},key);return response

@asynccontextmanager
async def app_lifespan(application):
    """Start the bounded trial scheduler thread and join it during shutdown."""
    from app.batch_scheduler import run
    stopping=threading.Event()
    worker=threading.Thread(target=run,args=(stopping,),daemon=True,name='bounded-test-batch')
    worker.start()
    try:yield
    finally:
        stopping.set();worker.join()

@asynccontextmanager
async def workflow_lifespan(application):
    """Start personal recovery and maintenance tasks, cancelling them on shutdown."""
    import asyncio
    from app.recording_workflow import recover
    from app.text_dispatch import recover_text
    from app.attention_notifications import initialize_for_current_owner
    initialize_for_current_owner()
    from app.task_attachments import sweep
    from app.archive_scheduler import loop as archive_loop
    task=asyncio.create_task(recover(application))
    text=asyncio.create_task(recover_text(application))
    from app.user_feedback import feedback_sweep;feedback=asyncio.create_task(feedback_sweep())
    attachments=asyncio.create_task(sweep())
    archive=asyncio.create_task(archive_loop())
    try:yield
    finally:
        for worker in (task,text,attachments,archive,feedback):worker.cancel()
        await asyncio.gather(task,text,attachments,archive,feedback,return_exceptions=True)

def build_app(*,instance_id:str,personal_code_resolver=None,recording_transcriber=None,recording_analyzer=None,employee_profile_provider=None):
    """Build the instance-bound FastAPI app and register mode-appropriate workbench modules."""
    if not isinstance(instance_id,str) or not instance_id:raise ValueError('INSTANCE_REQUIRED')
    if instance_id!=settings.instance_id:raise ValueError('TRIAL_INSTANCE_MISMATCH')
    # Account initialization, schema creation and migrations are explicit CLI work.
    app=FastAPI(title='A1 任务工作台' if settings.mode=='personal_pilot' else '本地工作台 · 受控读取与模拟业务',docs_url=None,redoc_url=None,openapi_url=None,lifespan=workflow_lifespan if settings.mode=='personal_pilot' else app_lifespan)
    prefix='/api/v1/demo-mvp'
    @app.exception_handler(HTTPException)
    async def http_error(req,exc):
        """Translate workflow HTTP errors into the public error envelope."""
        if exc.status_code==422 and isinstance(exc.detail,dict) and exc.detail.get('code')=='FIELD_VALIDATION_FAILED':
            return JSONResponse({'error':{**exc.detail,'message':'请检查表单字段'}},status_code=422)
        return JSONResponse({'error':{'code':str(exc.detail),'message':'录入时间或指令需核对' if exc.detail=='INPUT_TIME_OR_INSTRUCTION_REQUIRES_REVIEW' else str(exc.detail)}},status_code=exc.status_code)
    @app.exception_handler(RequestValidationError)
    async def validation(req,exc):
        """Return safe request errors with field details only for supported forms."""
        if settings.mode=='personal_pilot' and req.method=='POST':
            parts=req.url.path.split('/')
            allowed_fields=()
            if parts[1:5]==['api','v1','employee','tasks'] and parts[-1]=='progress':
                allowed_fields=Progress.model_fields
            elif parts[1:5]==['api','v1','leader','tasks'] and parts[-1]=='messages':
                allowed_fields=('content','version','kind','idempotency_key','attachment_ids')
            fields={item['loc'][1]:item['type'].upper() for item in exc.errors()
                    if len(item['loc'])==2 and item['loc'][0]=='body' and item['loc'][1] in allowed_fields}
            if fields:return JSONResponse({'error':{'code':'FIELD_VALIDATION_FAILED','message':'请检查表单字段','fields':fields}},status_code=422)
        return JSONResponse({'error':{'code':'INVALID_REQUEST','message':'请检查表单字段'}},status_code=422)
    @app.exception_handler(IntegrityError)
    async def duplicate(req,exc):
        """Translate uniqueness conflicts into a refresh-required concurrent-conflict response."""
        return JSONResponse({'error':{'code':'CONCURRENT_CONFLICT','message':'记录已更新，请刷新'}},status_code=409)
    @app.exception_handler(OperationalError)
    async def busy(req,exc):
        """Translate database operational conflicts into a refresh-required response."""
        return JSONResponse({'error':{'code':'CONCURRENT_CONFLICT','message':'记录正在更新，请刷新'}},status_code=409)
    @app.middleware('http')
    async def security(req,call_next):
        """Enforce local-trial origin, content type and CSRF rules plus response security headers."""
        if settings.mode=='personal_pilot':return await call_next(req)
        if req.method=='POST' and req.url.path==prefix+'/session':
            return JSONResponse({'error':{'code':'NOT_FOUND','message':'记录不存在'}},status_code=404)
        if req.method not in ('GET','HEAD','OPTIONS'):
            if req.headers.get('origin') and req.headers['origin'] not in settings.allowed_origins:
                return JSONResponse({'error':{'code':'ORIGIN_REJECTED'}},status_code=403)
            if req.headers.get('sec-fetch-site')=='cross-site':return JSONResponse({'error':{'code':'ORIGIN_REJECTED'}},status_code=403)
            raw_audio=req.method=='PUT' and re.fullmatch(r'/api/v1/leader/recordings/[a-f0-9-]{36}/audio',req.url.path) is not None
            if not raw_audio and not req.headers.get('content-type','').lower().startswith('application/json'):
                return JSONResponse({'error':{'code':'JSON_REQUIRED'}},status_code=415)
            if req.url.path not in ('/api/v1/trial/auth/login','/api/v1/trial/auth/demo-login',prefix+'/session'):
                cookie=req.cookies.get('a1_trial_csrf','');provided=req.headers.get('X-CSRF-Token','')
                if not cookie or not secrets.compare_digest(cookie,provided):return JSONResponse({'error':{'code':'CSRF_REQUIRED'}},status_code=403)
        response=await call_next(req)
        response.headers['Cache-Control']='no-store';response.headers['X-Content-Type-Options']='nosniff'
        response.headers['X-Frame-Options']='DENY';response.headers['Referrer-Policy']='no-referrer'
        return response
    def auth(req:Request,db=Depends(dbdep)):
        """Authenticate the active runtime and attach owner grant restrictions where applicable."""
        if settings.mode=='personal_pilot':
            from app.personal_auth import authenticate
            user=authenticate(db,req,instance_id)
            if not user.get('access_scope'):
                from app.delegate_grant import restrict_owner
                from app.personal_auth import policy
                restrict_owner(db,policy()[0])
            return user
        return trial_auth.authenticate(db,req,instance_id)
    @app.get('/')
    def home():
        """Serve the local demo page or a preparation-status response when absent."""
        path=ROOT/'web/demo-mvp.html'
        return FileResponse(path) if path.is_file() else JSONResponse({'mode':'local_trial','message':'本地演示页面准备中'})
    @app.get('/web/{name}')
    def asset(name:str):
        """Serve only explicitly allowlisted local demo assets."""
        if name not in ('demo-mvp.js','demo-mvp.css','style.css'):fail('NOT_FOUND',404)
        path=ROOT/'web'/name
        if not path.is_file():fail('NOT_FOUND',404)
        return FileResponse(path)
    @app.get(prefix+'/health')
    def health(db=Depends(dbdep)):
        """Check the persisted instance marker and expose bounded bridge capability status."""
        marker=db.scalar(select(Record).where(Record.organization_id==ORG,Record.kind=='trial_instance',Record.dedup=='instance'))
        if not marker or unpack(marker).get('instance_id')!=instance_id:fail('TRIAL_INSTANCE_MISMATCH',503)
        from app.dws_import import capabilities
        bridge=capabilities()
        return {'mode':'local_trial','instance_id':instance_id,'all_external_services_mocked':bridge['mode']!='live_dws','persistence':'sqlite_record','transport_online_verified':False,'dws_import':bridge}
    @app.get(prefix+'/config')
    def config():
        """Return runtime-specific workflow features and authentication capabilities."""
        if settings.mode=='personal_pilot':
            from app.personal_policy import FEATURES
            return {'mode':'personal_pilot','simulation':True,'features':FEATURES,'capabilities':{'persistent_workflow':True,'password_login':False,'demo_quick_login':False,'external_writes_enabled':False}}
        from app.dws_import import capabilities
        bridge=capabilities()
        return {'mode':'local_trial','all_external_services_mocked':bridge['mode']!='live_dws','capabilities':{'persistent_workflow':True,'password_login':True,'demo_quick_login':trial_auth.demo_configuration() is not None,'dws_import':bridge}}
    def login_response(user,token,csrf):
        """Build a local login response and issue session and CSRF cookies."""
        res=JSONResponse({'mode':'local_trial','csrf_token':csrf,'user':user,'synthetic_business':True})
        res.set_cookie('a1_trial_session',token,httponly=True,samesite='strict',secure=settings.secure_cookies,max_age=28800)
        res.set_cookie('a1_trial_csrf',csrf,samesite='strict',secure=settings.secure_cookies,max_age=28800)
        return res
    @app.get('/api/v1/trial/auth/demo-options')
    def demo_options(req:Request,db=Depends(dbdep)):
        """List the configured and currently usable local demo identities."""
        return {'mode':'local_trial','demo_only':True,'options':trial_auth.demo_options(db,req)}
    @app.post('/api/v1/trial/auth/demo-login')
    def demo_login(body:DemoLogin,req:Request,db=Depends(dbdep)):
        """Authenticate a demo option and return cookies, masking database conflicts."""
        try:user,token,csrf=trial_auth.demo_login(db,req,body.option_id,instance_id)
        except (IntegrityError,OperationalError):db.rollback();fail('LOGIN_FAILED',401)
        return login_response(user,token,csrf)
    @app.post('/api/v1/trial/auth/login')
    def login(body:Login,req:Request,db=Depends(dbdep)):
        """Authenticate local credentials and return session cookies or a stable failure."""
        try:user,token,csrf=trial_auth.login(db,login_name=body.username,password=body.password,client_host=req.client.host if req.client else None,instance_id=instance_id,prior_token=req.cookies.get('a1_trial_session'))
        except (IntegrityError,OperationalError):db.rollback();fail('LOGIN_FAILED',401)
        return login_response(user,token,csrf)
    @app.post('/api/v1/trial/auth/logout')
    def logout(body:Logout,req:Request,user=Depends(auth),db=Depends(dbdep)):
        """Revoke the local session and remove its cookies."""
        trial_auth.logout(db,req)
        res=JSONResponse({'state':'logged_out','mode':'local_trial'})
        res.delete_cookie('a1_trial_session',httponly=True,samesite='strict',secure=settings.secure_cookies)
        res.delete_cookie('a1_trial_csrf',samesite='strict',secure=settings.secure_cookies)
        return res
    @app.get(prefix+'/session')
    def session(user=Depends(auth)):
        """Return the current runtime's authenticated identity and capability projection."""
        if settings.mode=='personal_pilot':
            from app.personal_auth import policy,payload
            cfg,_=policy();return payload(cfg,user)
        from app.dws_import import capabilities
        return {'mode':'local_trial','user':user,'organization':{'id':ORG,'name':'隔离合成企业'},'all_external_services_mocked':capabilities()['mode']!='live_dws'}
    @app.post(prefix+'/source-policies/{identifier}/mode')
    def source_mode(identifier:str,body:SourceMode,user=Depends(auth),db=Depends(dbdep)):
        """Change an owned enabled source policy using idempotency and version protection."""
        _leader(user);row=_get(db,identifier,'mvp_source_policy',user,creator_only=True)
        key,signature,replay=_request(db,user,'source-mode:'+identifier,body)
        if replay is not None:return _view(row)
        value=unpack(row)
        if not value.get('enabled'):fail('SOURCE_POLICY_DISABLED')
        value.update(dispatch_mode=body.dispatch_mode,mode_changed_at=now())
        _cas(db,row,body.version,value);_audit(db,'source_policy_mode_changed',user,row.id,details={'dispatch_mode':body.dispatch_mode})
        return _finish(db,key,signature,_view(row))
    @app.get(prefix+'/source-policies')
    def source_policies(user=Depends(auth),db=Depends(dbdep)):
        """List source policies created by the current leader."""
        _leader(user)
        return {'items':[_view(r) for r in db.scalars(select(Record).where(Record.organization_id==ORG,Record.kind=='mvp_source_policy')) if unpack(r).get('created_by',{}).get('id')==user['id']]}
    @app.get(prefix+'/test-batches')
    def batches(user=Depends(auth),db=Depends(dbdep)):
        """Return the current leader's entries from the latest twenty batch records."""
        _leader(user)
        return {'items':[_view(r) for r in db.scalars(select(Record).where(Record.organization_id==ORG,Record.kind=='mvp_batch').order_by(Record.created_at.desc()).limit(20)) if unpack(r).get('created_by',{}).get('id')==user['id']]}
    @app.get(prefix+'/members')
    def members(user=Depends(auth),db=Depends(dbdep)):
        """Return recipients resolved through current assignment rules."""
        return {'items':[member(db,value['id']) for value in trial_auth.members(db)]}
    @app.post(prefix+'/inputs')
    def new_input(body:NewInput,user=Depends(auth),db=Depends(dbdep)):
        """Create or recover an owned text-input draft through the shared business operation."""
        return create_text_input(body,user,db)
    @app.get(prefix+'/inputs')
    def inputs(user=Depends(auth),db=Depends(dbdep)):
        """List provenance-matched inputs created by the current workbench actor."""
        _workspace(user)
        return {'items':[_input_view(db,user,r) for r in db.scalars(select(Record).where(Record.organization_id==ORG,Record.kind=='input').order_by(Record.created_at.desc())) if unpack(r).get('source_kind')==SOURCE and unpack(r).get('created_by',{}).get('id')==user['id']]}
    @app.get(prefix+'/inputs/{identifier}')
    def get_input(identifier:str,user=Depends(auth),db=Depends(dbdep)):
        """Return one owned input with current deletion eligibility."""
        _workspace(user);return _input_view(db,user,_get(db,identifier,'input',user,creator_only=True))
    @app.post(prefix+'/inputs/{identifier}/review-directory')
    def review_directory(identifier:str,body:KeyedVersion,user=Depends(auth),db=Depends(dbdep)):
        """Re-enrich an editable draft against a guarded current directory snapshot."""
        from sqlalchemy import text
        from app.enterprise_directory import current, version_guard
        from app.directory_provider import DirectoryError
        from app.person_resolution import enrich
        _workspace(user)
        db.execute(text('BEGIN IMMEDIATE'))
        row=_get(db,identifier,'input',user,creator_only=True)
        key,signature,replay=_request(db,user,'directory-review:'+identifier,body)
        if replay is not None:return replay
        value=unpack(row)
        if value['state']!='draft' or value.get('results') or value.get('confirmed_actions'):
            fail('INPUT_NOT_EDITABLE',409)
        recording_id=value.get('recording_id')
        source_ref=value.get('source_ref') or ''
        if not recording_id and source_ref.startswith('local-recording:'):
            recording_id=source_ref.removeprefix('local-recording:')
        if recording_id:
            recording=_get(db,recording_id,'leader_recording',user,creator_only=True)
            rv=unpack(recording)
            if rv.get('input_id')!=identifier or rv.get('deleted') or rv.get('workflow',{}).get('state') in ('processing','unknown'):
                fail('DIRECTORY_REVIEW_RECORDING_NOT_SAFE',409)
        try:
            _,_,control,snapshot=current(db)
            binding={'roster_revision':snapshot['roster_revision'],'authorization_revision':control['authorization_revision']}
            version_guard(control,snapshot,**binding)
        except DirectoryError as error:fail(str(error),409)
        db.info['directory_guard']=binding
        old=value.get('directory_binding')
        actions=[{k:v for k,v in action.items() if k not in ('person_resolution','assignee_id')}
                 for action in value['actions']]
        value['actions']=enrich(db,user,actions)
        value['directory_binding']=binding
        _cas(db,row,body.version,value)
        _audit(db,'input_directory_reviewed',user,row.id,{'before':old,'after':binding})
        return _finish(db,key,signature,_input_view(db,user,row))
    @app.post(prefix+'/inputs/{identifier}/delete')
    def delete_input(identifier:str,body:KeyedVersion,user=Depends(auth),db=Depends(dbdep)):
        """Soft-delete an eligible draft through the shared business operation."""
        return delete_business(identifier,body,user,db)
    @app.post(prefix+'/inputs/{identifier}/confirm')
    def confirm(identifier:str,body:Confirm,user=Depends(auth),db=Depends(dbdep)):
        """Confirm a draft through the shared validated business operation."""
        return confirm_business(identifier,body,user,db)
    def collection(kind,user,db):
        """List workflow records visible to the current creator or assignee."""
        values=[]
        for row in db.scalars(select(Record).where(Record.organization_id==ORG,Record.kind==kind).order_by(Record.created_at.desc())):
            v=unpack(row)
            if v.get('source_kind')!=SOURCE:continue
            allowed=v.get('created_by',{}).get('id')==user['id'] if user['role']=='leader' else v.get('assignee',{}).get('id')==user['id']
            if allowed:values.append(_view(row))
        return {'items':values}
    @app.get(prefix+'/tasks')
    def tasks(user=Depends(auth),db=Depends(dbdep)):
        """List execution tasks within the authenticated actor's scope."""
        return collection('task',user,db)
    @app.get(prefix+'/tasks/{identifier}')
    def get_task(identifier:str,user=Depends(auth),db=Depends(dbdep)):
        """Return one accessible execution task projection."""
        return _view(_get(db,identifier,'task',user))
    @app.get(prefix+'/requests')
    def requests(user=Depends(auth),db=Depends(dbdep)):
        """List report and confirmation requests within the authenticated actor's scope."""
        return collection('task_request',user,db)
    @app.get(prefix+'/requests/{identifier}')
    def get_request(identifier:str,user=Depends(auth),db=Depends(dbdep)):
        """Return one accessible report or confirmation request."""
        return _view(_get(db,identifier,'task_request',user))
    @app.post(prefix+'/tasks/{identifier}/progress')
    def progress(identifier:str,body:Progress,user=Depends(auth),db=Depends(dbdep)):
        """Save employee progress or acceptance submission with receipts and queued events."""
        row=_get(db,identifier,'task',user);_employee_task(row,user)
        key,signature,replay=_request(db,user,'progress:'+identifier,body)
        if replay is not None:return replay
        value=unpack(row);reject_archived(value,user)
        if db.info.get('employee_ack_required'):
            _validate_employee_progress(body)
            from app.employee_api import receipt
            if receipt(value)['state']=='unacknowledged':fail('TASK_ACK_REQUIRED',409)
        if value['status'] in ('awaiting_acceptance','completed'):fail('TASK_NOT_EDITABLE',409)
        nonblank(body.content)
        if body.submit_for_acceptance:nonblank(body.artifact)
        effective,entry,blocker_audit=_apply_progress(value,body,user)
        percent=value['progress_percent'] if body.progress_percent is None else body.progress_percent
        entry['progress_percent']=percent
        if body.attachment_ids:entry['attachment_ids']=body.attachment_ids
        value.update(effective)
        value['progress'].append(entry);value['progress_percent']=percent
        value['status']='awaiting_acceptance' if body.submit_for_acceptance else 'in_progress'
        _cas(db,row,body.version,value)
        event_id=uid();rec=_receipt(db,kind='submission' if body.submit_for_acceptance else 'progress',creator=value['created_by'],author=actor(user),content=body.content,task_id=identifier,result={'progress_percent':percent,'blockers':effective['current_blockers']['text'],'artifact':body.artifact,'status':value['status'],'current_blockers':effective['current_blockers'],'current_expected_at':effective['current_expected_at'],'expected_at_basis':effective['expected_at_basis']},event_id=event_id)
        if body.notify:_notice(db,rec,value['created_by']['id'],'员工更新：'+value['title'],event_id)
        from app.task_events import queue
        queue(db,row,'submitted' if body.submit_for_acceptance else 'progress',user,attachment_ids=body.attachment_ids)
        _audit(db,'task_progress',user,identifier,blocker_audit)
        return _finish(db,key,signature,_view(row),expected_authorization=db.info.get('employee_expected_authorization'))
    @app.post(prefix+'/tasks/{identifier}/review')
    def review(identifier:str,body:Review,req:Request,user=Depends(auth),db=Depends(dbdep)):
        """Apply an owner-only acceptance or return through the shared review operation."""
        return review_business(identifier,body,req,user,db,require_leader=True)
    @app.post(prefix+'/requests/{identifier}/reply')
    def reply(identifier:str,body:Reply,user=Depends(auth),db=Depends(dbdep)):
        """Complete an assigned request and atomically update permitted linked task history."""
        row=_get(db,identifier,'task_request',user);_employee_task(row,user)
        key,signature,replay=_request(db,user,'reply:'+identifier,body)
        if replay is not None:return replay
        value=unpack(row);reject_archived(value,user);nonblank(body.content)
        schema=value.get('result_schema','legacy.free_text')
        if value.get('request_kind')=='confirmation' and schema=='confirmation.v1':
            if body.confirmation_outcome is None:fail('CONFIRMATION_OUTCOME_REQUIRED')
            if body.result is not None:fail('SERVER_GENERATED_RESULT')
            result=CONFIRMATION_LABELS[body.confirmation_outcome];outcome=body.confirmation_outcome
        else:
            if body.confirmation_outcome is not None:fail('CONFIRMATION_OUTCOME_NOT_ALLOWED')
            nonblank(body.result);result=body.result;outcome=None
        if value['status']!='open':fail('REQUEST_COMPLETED',409)
        submitted_at=now()
        entry={**body.model_dump(exclude={'version','idempotency_key'}),'result':result,'result_schema':schema,'confirmation_outcome':outcome,'outcome_recorded':outcome is not None,'author':actor(user),'submitted_at':submitted_at}
        value['reply']=entry;terminal_task(value,'completed',submitted_at)
        _cas(db,row,body.version,value)
        from app.member_departure import completed
        completed(db,row)
        if value['linked_task_id']:
            target=db.get(Record,value['linked_task_id'])
            if not target or target.kind!='task' or target.organization_id!=ORG:fail('LINKED_TASK_UNAVAILABLE',409)
            task=unpack(target)
            if task.get('source_kind')!=SOURCE or task['created_by']['id']!=value['created_by']['id'] or task['assignee']['id']!=user['id']:fail('LINKED_TASK_UNAVAILABLE',409)
            task['report_history'].append({'request_id':identifier,**entry});_cas(db,target,target.version,task)
        rec=_receipt(db,kind='request_result',creator=value['created_by'],author=actor(user),content=body.content,request_id=identifier,task_id=value['linked_task_id'],result=result,event_id=identifier+':reply',reply_metadata={key:entry[key] for key in ('result_schema','confirmation_outcome','outcome_recorded','submitted_at')})
        _notice(db,rec,value['created_by']['id'],'模拟待办结果：'+value['title']+('；'+result if outcome is not None else ''),identifier+':reply')
        from app.task_events import queue
        queue(db,row,'submitted',user,attachment_ids=body.attachment_ids)
        _audit(db,'request_replied',user,identifier)
        return _finish(db,key,signature,_view(row),expected_authorization=db.info.get('employee_expected_authorization'))
    @app.get(prefix+'/receipts')
    def receipts(user=Depends(auth),db=Depends(dbdep)):
        """List receipts created for the current leader."""
        _leader(user)
        return {'items':[_view(r) for r in db.scalars(select(Record).where(Record.organization_id==ORG,Record.kind=='mvp_receipt').order_by(Record.created_at.desc())) if unpack(r).get('created_by',{}).get('id')==user['id']]}
    @app.get(prefix+'/notifications')
    def notices(user=Depends(auth),db=Depends(dbdep)):
        """List recipient-facing local notices while excluding internal delivery records."""
        return {'items':[_view(r) for r in db.scalars(select(Record).where(Record.organization_id==ORG,Record.kind=='mvp_notice').order_by(Record.created_at.desc())) if unpack(r).get('recipient_id')==user['id'] and not unpack(r).get('task_event_record') and not unpack(r).get('owner_push_outbox') and not unpack(r).get('owner_push_worker_status') and not unpack(r).get('owner_push_grant')]}
    from app.minutes_link_import import register
    register(app, prefix=prefix, auth=auth, dbdep=dbdep)
    app.state.recording_transcriber=recording_transcriber
    app.state.recording_analyzer=recording_analyzer
    from app.recording_workflow import register as register_workflow
    register_workflow(app,auth=auth)
    from app.text_dispatch import register as register_text_dispatch
    register_text_dispatch(app,auth=auth)
    from app.directory_routes import register as register_directory
    register_directory(app,auth=auth)
    from app.person_selections import register as register_people
    register_people(app,auth=auth)
    from app.attention_notifications import register as register_notifications
    register_notifications(app,auth=auth)
    from app.recording_management import register as register_recording_management
    register_recording_management(app,auth=auth)
    from app.recording_resolve import register as register_recording_resolve; register_recording_resolve(app, auth=auth)
    from app.leader_console import register as register_leader
    register_leader(app,auth=auth)
    from app.asr_jobs import register as register_asr
    register_asr(app,auth=auth)
    from app.admin_center import register as register_admin
    register_admin(app,auth=auth)
    if settings.mode=='personal_pilot':
        from app.employee_api import register as register_employee
        employee_auth=register_employee(app,profile_provider=employee_profile_provider)
        from app.leader_lifecycle import register as register_lifecycle
        register_lifecycle(app,employee_auth)
        from app.capture_pairing import register as register_capture
        register_capture(app,auth=auth)
        from app.personal_auth import install
        install(app,identity_resolver=personal_code_resolver)
    return app


def review_business(identifier,body,req,user,db,*,require_leader):
    """Accept or return an awaiting task through creator or active custodian scope.

    The owner/delegate route keeps its original _leader gate; the member route
    calls this with require_leader=False after _workspace and gets the same
    creator lookup with active custodian fallback, CAS, receipts and task_events behaviour.
    """
    expected=None
    if settings.mode=='personal_pilot':
        from app.employee_api import review_fence
        expected,db.info['employee_commit_guard']=review_fence(db,req)
    if require_leader:_leader(user)
    else:_workspace(user)
    try:
        row=_get(db,identifier,'task',user,creator_only=True)
    except HTTPException as error:
        from app.member_departure import custodian_case
        if error.status_code!=404 or custodian_case(db,user,identifier) is None:raise
        row=db.get(Record,identifier)
        if not row or row.organization_id!=ORG or row.kind!='task' or unpack(row).get('source_kind')!=SOURCE:raise
    key,signature,replay=_request(db,user,'review:'+identifier,body)
    if replay is not None:return replay
    value=unpack(row);reject_archived(value,user);nonblank(body.reason)
    if value['status']!='awaiting_acceptance':fail('TASK_NOT_AWAITING_ACCEPTANCE',409)
    timestamp=now()
    entry={**body.model_dump(exclude={'version','idempotency_key','attachment_ids'}),'author':actor(user),'updated_at':timestamp}
    if body.attachment_ids:entry['attachment_ids']=body.attachment_ids
    value['reviews'].append(entry)
    if body.decision=='accept':terminal_task(value,'completed',timestamp)
    else:value['status']='returned';value['returned_at']=timestamp
    _cas(db,row,body.version,value)
    if body.decision=='accept':
        from app.member_departure import completed
        completed(db,row)
    rec=_receipt(db,kind='review',creator=actor(user),author=actor(user),content=body.reason,task_id=identifier,result={'decision':body.decision},event_id=uid())
    leader=str((entry.get('author') or {}).get('name') or '领导')
    if body.decision=='accept':
        notice_title='任务已验收完成'
        notice_message=leader+'已确认「'+value['title']+'」完成，任务已正式结束。可在 A1 中归档。'
    else:
        notice_title='任务已退回补充'
        notice_message=leader+'已退回「'+value['title']+'」，请补充后重新提交。退回说明：'+body.reason
    # Owner and approved delegate pairs already receive the transactional
    # task_events inbox notice; keep exactly one in-app notice per receiver.
    duplicate_inbox=False
    if settings.mode=='personal_pilot':
        from app.task_events import context,route
        task_cfg,_,_,task_owner=context()
        duplicate_inbox=route(db,task_cfg,task_owner,value,'employee')[0] is not None
    if not duplicate_inbox:_notice(db,rec,value['assignee']['id'],notice_message,rec.id,title=notice_title)
    from app.task_events import queue
    queue(db,row,'accepted' if body.decision=='accept' else 'returned',user,attachment_ids=body.attachment_ids)
    _audit(db,'task_review',user,identifier)
    return _finish(db,key,signature,_view(row),expected_authorization=expected)
