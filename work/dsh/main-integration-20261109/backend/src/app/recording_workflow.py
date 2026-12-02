"""Owner-scoped recording automation and atomic instruction updates for the workbench.
Audio upload queues work; guarded ASR and model checkpoints feed person selection and confirmation.
No provider is enabled by default; preserve source hashes, authorization and resource versions.
Recovery must not repeat a persisted provider claim whose result is missing."""
import asyncio,copy,re,time,threading,unicodedata
from datetime import datetime,timezone
from fastapi import Depends
from pydantic import Field
from sqlalchemy import text
from app import demo_mvp as m
from app.models import now
from app.local_asr import AsrError, failure_details
from app.service import unpack
from app.voice_model import ModelError
from app.personal_policy import authorization_commit

from app.directory_recipients import RecipientKeyed

class Instruction(RecipientKeyed):
    """Validate instruction text, recording version and related resource version anchors."""
    version:int=Field(ge=1)
    input_version:int|None=None
    resource_versions:dict[str,int]=Field(default_factory=dict)
    text:str=Field(min_length=1,max_length=10000)

TERMINAL={'cancelled','blocked','succeeded','needs_attention','failed','unknown'}
EDITABLE={'open','in_progress','returned'}

def capability(adapter=None,analyzer=None):
    """Describe configured providers, live-model budget gates and bounded processing timings."""
    live=getattr(analyzer,'evidence_kind',None)=='live_model_transcript'
    budget_status=analyzer.status() if live else None
    return {'instruction_update_enabled':True,'scope':'workbench_only','notifications_enabled':False,
            'asr_configured':adapter is not None,'model_configured':analyzer is not None,'automatic_recording_dispatch_enabled':adapter is not None and analyzer is not None and (not live or budget_status['live_model_requests_enabled']),
            'provider_evidence':('local_asr_with_live_text_model' if live else 'local_asr_with_approved_model_replay' if getattr(adapter,'evidence_kind',None)=='local_asr' and getattr(analyzer,'evidence_kind',None)=='approved_result_replay' else ('synthetic_fixture' if adapter is not None else 'not_configured')),
            'live_model_requests_enabled':bool(live and budget_status['live_model_requests_enabled']),'model_budget':budget_status,'queue_seconds':300,'processing_seconds':180,'asr_timeout_seconds':60,'model_timeout_seconds':45,
            'automatic_dispatch_blocked_code':budget_status.get('code') if live else None,
            'polling_budget':{'interval_ms':1500,'max_reads':120,'max_seconds':180}}

def resources(db,user,iv):
    """Return caller-owned resources after validating their input and action bindings."""
    output=[]
    for result in iv.get('results',[]):
        if result.get('resource_kind') not in ('task','task_request'):continue
        row=m._get(db,result['resource_id'],result['resource_kind'],user,creator_only=True);v=unpack(row)
        if v.get('input_id')!=iv['id'] or v.get('action_id')!=result.get('action_id'):m.fail('BINDING_INTEGRITY_ERROR',409)
        output.append({'action_id':v['action_id'],'resource_kind':row.kind,'resource_id':row.id,'version':row.version,
                       'category':'execution' if row.kind=='task' else v['request_kind'],
                       **{k:v.get(k) for k in ('status','title','assignee','due_at','no_due')}})
    return output

def instruction(db,user,rv):
    """Return the recording's bound input, revision, resources and query receipts."""
    if not rv.get('input_id'):return None
    row=m._get(db,rv['input_id'],'input',user,creator_only=True);v=m._view(row)
    if v.get('recording_id')!=rv['id']:m.fail('BINDING_INTEGRITY_ERROR',409)
    return {'input_id':row.id,'version':row.version,'state':v['state'],'text':v['text'],
            'revision':v.get('instruction_revision',0),'resources':resources(db,user,v),
            'history':v.get('instruction_history',[]),'query_receipts':[item for item in v.get('results',[]) if item.get('resource_kind')=='query_receipt'],'origin':v.get('instruction_origin',v.get('transcript_origin','manual'))}

def extend(view,db,user,*,detail=False):
    """Add safe workflow and dispatch projections to a recording view, hiding internal evidence."""
    current=instruction(db,user,view)
    linked=current['resources'] if current else []
    dispatch={'state':('updated' if current and current['revision'] else 'dispatched') if linked and current['state']=='confirmed' else 'not_dispatched',
              'scope':'workbench_only','resource_ids':[v['resource_id'] for v in linked],
              'revision':current['revision'] if current else 0,'notifications_sent':False}
    if view.get('workflow'):workflow=copy.deepcopy(view['workflow'])
    elif linked and current['state']=='confirmed':workflow={'state':'succeeded','phase':'complete','code':None,'evidence_kind':'legacy_workbench_assignment','deadline_at':None}
    else:workflow={'state':'awaiting_audio' if not view.get('sha256') else 'blocked','phase':None,'code':None if not view.get('sha256') else 'LEGACY_RECORDING_NOT_QUEUED','evidence_kind':'not_automatically_processed','deadline_at':None}
    if workflow['state']=='processing' and workflow.get('phase')=='queued' and workflow.get('queue_deadline_epoch',float('inf'))<time.time():workflow.update(state='failed',code='QUEUE_TIMEOUT')
    elif workflow['state']=='processing' and workflow.get('deadline_epoch',float('inf'))<time.time():workflow.update(state='unknown',code='PROCESSING_INTERRUPTED_OR_DEADLINE')
    if workflow.get('code')=='ATTENTION_RESOLVED_BY_ITEMS':
        dispatch={'state':'dispatched_by_items','scope':'workbench_only','resource_ids':workflow.get('resolved_task_ids',[]),'revision':0,'notifications_sent':False}
    workflow.setdefault('phase',None)
    workflow.update(terminal=workflow['state'] in TERMINAL,retry_allowed=False)
    if workflow.get('person_selection'):
        group=workflow['person_selection'];workflow['person_selection']={'id':view['id'],'state':group['state'],'url':'/api/v1/leader/person-selections/'+view['id']}
    if detail:
        saved=workflow.get('asr_result')
        view['transcript']={'text':saved['text'],'completeness':saved['completeness'],'evidence_kind':saved['evidence_kind'],'provider':saved.get('provider')} if saved else None
        view['instruction']=current
    # Return progress to the UI without exposing internal claims, authorization or identity evidence.
    for key in ('asr_claim','model_claim','asr_result','model_result','authorization_generation','authorization_configuration_sha256','person_binding_evidence','delegate_actor_id','delegate_grant_version','delegate_live_text_authorized','trial_grant_snapshot','member_actor_id','member_live_authorized'):
        workflow.pop(key,None)
    view.update(workflow=workflow,dispatch=dispatch)
    return view

def bind_task_reference(db,user,entry,source):
    # Automatic linking requires a literal stable task ID. Titles and model
    # hints alone can be ambiguous and must be resolved in the review UI.
    """Bind a literal authorized stable task ID or require explicit task selection."""
    evidence='\n'.join(entry.get('evidence') or [source])
    identifiers=set(re.findall(r'(?<![a-f0-9-])[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}(?![a-f0-9-])',evidence,re.I))
    if len(identifiers)>1:m.fail('TASK_SELECTION_REQUIRED',409)
    if identifiers:
        identifier=next(iter(identifiers)).lower()
        m._get(db,identifier,'task',user,creator_only=True)
        entry['linked_task_id']=identifier
    elif entry['category']=='query' or entry.get('linked_task_hint'):
        m.fail('TASK_SELECTION_REQUIRED',409)


def parse(db,user,content,model_plan=None,prepared_actions=None,*,entered_at=None):
    """Compile actions and require supported kinds, resolved people and consistent future deadlines."""
    from app.dws_import import actions
    from app.person_resolution import enrich
    from app.bridge_protocol import BridgeError
    if prepared_actions is not None:parsed=copy.deepcopy(prepared_actions)
    elif model_plan is not None:
        parsed=compile_model(db,user,content,model_plan,entered_at=entered_at)
    else:
        try:parsed=enrich(db,user,actions(content,now()))
        except (BridgeError,ValueError):m.fail('INSTRUCTION_PARSE_UNRESOLVED')
    for entry in parsed:
        if entry['category'] not in ('execution','report','confirmation','query'):m.fail('ACTION_KIND_UNSUPPORTED')
        if entry['category']!='execution':
            bind_task_reference(db,user,entry,content)
        if entry['category']=='query':
            entry.update(assignee_id=None,no_due=False,due_at=None)
            continue
        resolution=entry['person_resolution']
        if resolution['status']!='unique' or not resolution['selected_id']:m.fail('PERSON_RESOLUTION_REQUIRED')
        entry['assignee_id']=resolution['selected_id']
        evidence='\n'.join(entry.get('evidence') or [content])
        from app.demo_rules import EXPLICIT_NO_DUE
        no_due=bool(EXPLICIT_NO_DUE.search(evidence))
        if entry.get('due_at'):
            if no_due:m.fail('DUE_CONFLICT')
            if m.aware(entry['due_at'])<=datetime.now(timezone.utc):m.fail('DEADLINE_IN_PAST')
        elif entry.get('due_text') or entry['category']=='execution' and not (no_due or entry.get('unspecified_due_allowed')):
            m.fail('DEADLINE_UNRESOLVED')
        entry['no_due']=no_due or not entry.get('due_at') and entry.get('unspecified_due_allowed',False)
    return parsed

def deadline_correction(source,due_text):
    """Return the action clause only for an explicit single deadline replacement."""
    if not source or not due_text:
        return None
    from app.demo_rules import CLOCK,DATE
    # Require a separately punctuated withdrawal. In particular, “不改成”
    # without a pause is not evidence that the old date was withdrawn.
    match=re.fullmatch(rf'(?P<action>[^。！？；;]+?)[，,]\s*'
                       rf'{DATE}(?:上午|下午|晚上|早上|中午|凌晨|{CLOCK})?'
                       rf'\s*[，,]\s*不\s*[，,]\s*(?:改成|改为)\s*'
                       rf'{re.escape(due_text)}[。！!\s]*',source.strip())
    return match['action'] if match else None


def model_deadline(due_text,entered_at,*,source=None,allow_correction=False):
    """Resolve a source-supported deadline while rejecting conflicts, approximations and past times."""
    from app.demo_rules import CLOCK,CLOCK_PERIOD,DATE,parse_demo_due
    from app.batch_contract import normalize_dates
    from app.bridge_protocol import BridgeError
    from app.work_time import normalize_work_deadline
    correction=deadline_correction(source,due_text) if source and allow_correction else None
    checked_source=correction+'，'+due_text if correction else source
    try:
        work_time=normalize_work_deadline(due_text,entered_at,source=checked_source)
    except ValueError as error:m.fail(str(error))
    colloquial={'今早':'今天上午','明早':'明天上午','今晚':'今天晚上','明晚':'明天晚上'}
    normalized=re.sub(r'^(今早|明早|今晚|明晚)(?=\s*[0-9零〇一二两三四五六七八九十])',
                      lambda match:colloquial[match[0]],work_time or due_text.strip())
    # These phrases denote the same morning period. Night spans a date
    # boundary and stays unresolved unless the speaker names a precise period.
    if re.search(r'夜间|深夜|半夜',normalized):m.fail('DEADLINE_UNRESOLVED')
    normalized=re.sub(r'早晨|清晨','早上',normalized)
    # 点钟 is a clock suffix, not a duration. Keep the source evidence unchanged.
    normalized=re.sub(r'(?<=[点])钟(?=之前|以前|前|截止|$)','',normalized)
    has_relative_day=re.search(r'今天|明天|后天|本周|下周|星期|周[一二三四五六日天]',normalized)
    if has_relative_day:
        # The demo parser finds date/clock substrings. For automatic relative
        # deadlines require the whole phrase, so approximate or compound times
        # cannot silently become a single exact deadline.
        relative=rf'(?:截至\s*)?(?:今天|明天|后天)\s*(?={CLOCK_PERIOD}){CLOCK}\s*(?:之前|前|截止)?'
        if not re.fullmatch(relative,normalized):m.fail('DEADLINE_UNRESOLVED')
        if source:
            phrase=re.escape(due_text)
            approximate=r'(?:大概|大约|差不多|约)\s*'
            tail=rf'\s*(?:左右|上下|前后|多|半|[零〇一二两三四五六七八九十\d]+分|(?:到|至)\s*{CLOCK})'
            if re.search(approximate+phrase+'|'+phrase+tail,checked_source):m.fail('DEADLINE_UNRESOLVED')
    try:
        if source:
            action=deadline_correction(source,due_text) if allow_correction else None
            normalized_source=normalize_dates(action+'，'+due_text if action else source)
            if len(re.findall(DATE,normalized_source))>1 or len(re.findall(CLOCK,normalized_source))>1:
                m.fail('DUE_CONFLICT')
        due=parse_demo_due(normalize_dates(normalized),entered_at=entered_at,include_past=True)['due_at']
    except (BridgeError,ValueError,OverflowError):m.fail('DEADLINE_UNRESOLVED')
    if due is None:m.fail('DEADLINE_UNRESOLVED')
    # The shared parser maps 晚上12 to noon. Require clarification instead.
    if has_relative_day and '晚上' in normalized and datetime.fromisoformat(due).hour==12:
        m.fail('DEADLINE_UNRESOLVED')
    if m.aware(due)<=m.aware(entered_at):m.fail('DEADLINE_IN_PAST')
    return due

def model_attention(plan,*,entered_at=None,source=None):
    """Extract bounded manual-review reasons and action summaries from a validated plan."""
    allowed={'assignee','task','due_vague','target_task','conflict','incomplete','unspecified'}
    actions=[];reasons=[]
    for candidate in plan['actions']:
        missing=candidate.get('missing_fields',[])
        codes=list(dict.fromkeys(code for code in missing if code in allowed))
        if missing and not codes:codes=['unspecified']
        actions.append({**{key:candidate.get(key) for key in ('task_text','assignee_mention','due_text')},'reasons':codes})
        if entered_at is not None:
            actions[-1]['due_at']=None
            if candidate.get('due_text') and 'due_vague' not in codes:
                try:actions[-1]['due_at']=model_deadline(candidate['due_text'],entered_at,source=source)
                except m.HTTPException:pass
        reasons.extend(code for code in codes if code not in reasons)
    if not reasons:
        reasons=['unspecified']
        for action in actions:action['reasons']=['unspecified']
    return {'reasons':reasons,'actions':actions}

def compile_model(db,user,content,model_plan,*,entered_at,allow_unresolved=False):
    """Validate model evidence against source text and enrich supported actions with local identity rules."""
    from app.voice_model import validate,ModelError
    from app.person_resolution import enrich
    try:plan=validate(m.json.dumps(model_plan,ensure_ascii=False),content)
    except ModelError:m.fail('MODEL_CANDIDATE_INVALID')
    if plan.needs_attention:
        error=m.HTTPException(422,'MODEL_ATTENTION_REQUIRED')
        error.attention=model_attention(plan.model_dump(),entered_at=entered_at,source=content)
        raise error
    entries=[]
    for candidate in plan.actions:
        if candidate.speech_act not in ('direct','correction') or candidate.missing_fields:
            error=m.HTTPException(422,'MODEL_ATTENTION_REQUIRED')
            error.attention=model_attention(plan.model_dump(),entered_at=entered_at,source=content)
            raise error
        evidence='\n'.join(candidate.evidence)
        for phrase in (candidate.assignee_mention,candidate.department_mention,candidate.due_text,candidate.target_task_hint):
            if phrase and phrase not in evidence:m.fail('MODEL_CANDIDATE_INVALID')
        due=model_deadline(candidate.due_text,entered_at,source=content,allow_correction=candidate.speech_act=='correction') if candidate.due_text else None
        entry={'action_id':m.uid(),'category':candidate.category,'title':candidate.task_text,'evidence':candidate.evidence,'due_at':due,'due_text':candidate.due_text,'no_due':candidate.no_due,'missing_fields':candidate.missing_fields,'issues':[],'assignee_mention':candidate.assignee_mention,'linked_task_hint':candidate.target_task_hint}
        entry=enrich(db,user,[entry])[0]
        resolution=entry['person_resolution']
        if not allow_unresolved:
            if candidate.assignee_mention and resolution.get('matched_name')!=candidate.assignee_mention:m.fail('PERSON_RESOLUTION_REQUIRED')
            from app.person_resolution import department_names
            if candidate.department_mention and any(candidate.department_mention not in department_names(p) for p in resolution.get('candidates',[])):m.fail('PERSON_RESOLUTION_REQUIRED')
        entries.append(entry)
    return entries

def card(entry):
    """Project a prepared action into an internal confirmation card with notifications disabled."""
    return {'action_id':entry['action_id'],'category':entry['category'],'title':entry['title'],
            'assignee_id':entry['assignee_id'],'due_at':entry.get('due_at'),'no_due':entry['no_due'],'notify':False,'linked_task_id':entry.get('linked_task_id')}

def apply_instruction(db,user,row,body,*,origin,commit=True,model_plan=None,prepared_actions=None):
    """Atomically create or revise bound instructions and resources after scope and version checks."""
    from app.leader_console import recording_view
    rv=m._view(row)
    from app.recording_management import active
    active(rv)
    if rv.get('capture_owner_confirmation_required'):m.fail('CAPTURE_OWNER_CONFIRMATION_REQUIRED',409)
    from app.enterprise_directory import row_control
    from app.directory_recipients import bind,resolve_entries
    formal=row_control(db) is not None
    previous_recipient=copy.deepcopy(rv.get('recipient_selection'))
    if body.recipient_selection is not None:
        rv['recipient_selection']=bind(db,body.recipient_selection)
        rv['directory_context']={k:rv['recipient_selection'][k] for k in ('roster_revision','authorization_revision')}
    elif formal and rv.get('recipient_selection'):bind(db,rv['recipient_selection'])
    if origin!='owner_text':assert_authorization(rv.get('workflow',{}))
    key,signature,replay=m._request(db,user,'recording-instruction:'+row.id,body)
    if replay is not None:return replay
    if row.version!=body.version:m.fail('VERSION_CONFLICT',409)
    if body.recipient_selection is not None:
        fields=('employee_id','roster_revision','authorization_revision')
        before={k:previous_recipient[k] for k in fields} if previous_recipient else None
        after={k:rv['recipient_selection'][k] for k in fields}
        if before!=after:
            rv.setdefault('recipient_history',[]).append({'before':before,'after':after,'at':now(),'actor':m.actor(user)})
            m._audit(db,'recording_recipient_bound',user,row.id,details={'before':before,'after':after})
    if not rv.get('sha256'):m.fail('AUDIO_NOT_SAVED',409)
    if len(body.resource_versions)>20 or any(type(v) is not int or v<1 for v in body.resource_versions.values()):m.fail('RESOURCE_VERSION_REQUIRED')
    current=instruction(db,user,rv)
    if current:
        if current['version']!=body.input_version:m.fail('VERSION_CONFLICT',409)
        if {v['resource_id']:v['version'] for v in current['resources']}!=body.resource_versions:m.fail('VERSION_CONFLICT',409)
    elif body.input_version is not None or body.resource_versions:m.fail('BINDING_INTEGRITY_ERROR',409)
    if formal and prepared_actions is None and model_plan is None:
        from app.dws_import import actions
        from app.person_resolution import enrich
        prepared_actions=enrich(db,user,actions(body.text,now()))
        # Only recordings have a trusted original capture anchor.
        from app.work_time import PHRASE
        from app.batch_contract import normalize_dates
        spans=list(PHRASE.finditer(normalize_dates(body.text)))
        for entry in prepared_actions:
            due_text=entry.get('due_text')
            if len(prepared_actions)==1 and len(spans)==1:
                phrase=spans[0].group().strip()
                if due_text and phrase.startswith(due_text):due_text=phrase
            if due_text:
                if rv.get('recording_time_verified') is False and re.search(r'今天|明天|后天|本周|这周|下周|星期|周[一二三四五六日天]',due_text):m.fail('DEADLINE_UNRESOLVED')
                entry['due_at']=model_deadline(due_text,row.created_at,source=body.text)
                entry['due_text']=due_text
        if not (len(prepared_actions)==1 and prepared_actions[0]['category']=='query'):
            resolve_entries(db,user,body.text,prepared_actions,saved=rv.get('recipient_selection'))
    parsed=parse(db,user,body.text,model_plan,prepared_actions,entered_at=row.created_at)
    if user.get('access_scope')=='delegated_owner_recipient':
        from app.delegate_grant import check_assignee
        for entry in parsed:
            if entry['category']!='query':check_assignee(db,entry['assignee_id'])
    # Updates must preserve the action-to-resource mapping and expected resource versions.
    if current and current['state']=='confirmed':
        if any(entry['category']=='query' for entry in parsed):m.fail('QUERY_ALREADY_RECORDED',409)
        old=current['resources']
        if len(old)!=len(parsed):m.fail('ACTION_SET_CHANGE_UNSUPPORTED',409)
        keyed={}
        for item in old:
            pair=(item['category'],item['assignee']['id'])
            if pair in keyed:m.fail('UPDATE_MAPPING_AMBIGUOUS',409)
            keyed[pair]=item
        used=set()
        for entry in parsed:
            pair=(entry['category'],entry['assignee_id'])
            if pair not in keyed:m.fail('ACTION_SET_CHANGE_UNSUPPORTED',409)
            previous=keyed[pair]
            if previous['resource_id'] in used:m.fail('UPDATE_MAPPING_AMBIGUOUS',409)
            if previous['status'] not in EDITABLE:m.fail('RESOURCE_NOT_EDITABLE',409)
            entry['action_id']=previous['action_id'];used.add(previous['resource_id'])
            resource=m._get(db,previous['resource_id'],previous['resource_kind'],user,creator_only=True);value=unpack(resource)
            if formal:
                person=m.member(db,entry['assignee_id'],member_scope=user.get('role')=='member')
                if any(value.get('assignee',{}).get(k)!=person.get(k) for k in ('identity_evidence','identity_organization_id')):m.fail('TASK_IDENTITY_SCOPE_MISMATCH',409)
            if resource.kind=='task_request' and value.get('linked_task_id')!=entry.get('linked_task_id'):
                m.fail('TASK_SELECTION_CONFLICT',409)
            changes={k:card(entry)[k] for k in ('title','due_at','no_due')}
            value.setdefault('command_history',[]).append({'at':now(),'actor':m.actor(user),'origin':origin,'before':{k:value.get(k) for k in changes},'after':copy.deepcopy(changes),'instruction_revision':current['revision']+1})
            value.update(changes,updated_at=now());m._cas(db,resource,previous['version'],value)
            from app.task_events import queue
            queue(db,resource,'instruction',user)
        input_row=m._get(db,current['input_id'],'input',user,creator_only=True);iv=unpack(input_row)
        iv.setdefault('instruction_history',[]).append({'revision':current['revision'],'text':iv['text'],'actions':copy.deepcopy(iv['actions']),'changed_at':now(),'changed_by':m.actor(user),'origin':origin})
        iv.update(text=body.text,actions=parsed,confirmed_actions=[card(v) for v in parsed],instruction_revision=current['revision']+1,instruction_origin=origin,updated_at=now())
        m._cas(db,input_row,body.input_version,iv);operation='updated'
    else:
        if current:
            input_row=m._get(db,current['input_id'],'input',user,creator_only=True);iv=unpack(input_row)
            if iv['state']!='draft':m.fail('INPUT_NOT_EDITABLE',409)
            iv.setdefault('instruction_history',[]).append({'revision':current['revision'],'text':iv['text'],'changed_at':now(),'changed_by':m.actor(user),'origin':origin})
            if formal:iv['directory_binding']=dict(db.info['directory_guard'])
            iv.update(text=body.text,actions=parsed,transcript_status='provided',transcript_completeness='full',instruction_origin=origin)
            m._cas(db,input_row,body.input_version,iv)
        else:
            source=m.NewInput(idempotency_key='workflow-source-'+row.id,text=body.text,entered_at=now(),source_id='recording-workflow-'+row.id,source_type='manual_text',transcript_status='provided',transcript_completeness='full')
            created=m.create_text_input(source,user,db,commit=False);input_row=m._get(db,created['id'],'input',user,creator_only=True);iv=unpack(input_row)
            iv.update(actions=parsed,recording_id=row.id,instruction_revision=0,instruction_origin=origin,original_transcript=body.text if origin in ('synthetic_fixture','local_asr_model') else None,transcript_origin=origin,source_type='local_recording_asr' if origin=='local_asr_model' else 'manual_text',source_authenticity='local_audio_sha_bound_asr' if origin=='local_asr_model' else ('synthetic_asr_response' if origin=='synthetic_fixture' else 'owner_provided_text'),provider_completeness_verified=origin in ('synthetic_fixture','local_asr_model'),recording_time_verified=False)
            m._cas(db,input_row,input_row.version,iv)
        m.confirm_business(input_row.id,m.Confirm(idempotency_key='workflow-confirm-'+row.id,version=input_row.version,manual_text_usable=False,actions=[card(v) for v in parsed]),user,db,confirmation_method='human' if user.get('access_scope') and origin=='owner_text' else 'automatic_workbench',commit=False)
        rv['input_id']=input_row.id;operation='created'
    flow=copy.deepcopy(rv.get('workflow',{}));overall=('local_asr_with_live_text_model' if flow.get('model_execution')=='live_deepseek_transcript' else 'local_asr_with_approved_model_replay') if origin=='local_asr_model' and flow.get('model_execution') in ('approved_synthetic_replay','live_deepseek_transcript') else origin
    if flow.get('person_selection'):
        flow['person_selection'].update(state='applied' if origin=='owner_selection' else 'superseded',resolved_at=now())
    flow.update(state='succeeded',phase='complete',code=None,evidence_kind=overall,deadline_at=None)
    rv.update(workflow=flow,updated_at=now())
    for entry in parsed:
        evidence=entry.get('person_binding_evidence') or entry.get('person_resolution',{})
        if evidence.get('rule_version') and evidence.get('directory_revision'):
            m._audit(db,'person_identity_resolved',user,row.id,details={k:evidence.get(k) for k in ('original_mention','rule_version','match_rule','directory_revision','authorization_revision','organization_id','original_text_sha256','full_identity_candidate_count')}|{'selected_id':entry['assignee_id'],'automatic_binding':origin!='owner_selection' and evidence.get('automatic_binding') is True,'origin':origin})
    m._cas(db,row,body.version,rv);m._audit(db,'recording_instruction_'+operation,user,row.id,details={'input_id':rv['input_id'],'scope':'workbench_only','notifications_sent':False,'origin':origin})
    try:
        from app.admin_center import observe_outcome
        observe_outcome(db,row,rv,state='succeeded',code=None,manual=origin in ('owner_text','owner_selection'),source=origin,phase='complete')
    except Exception:pass
    recording=recording_view(row,db,user,detail=True)
    result={'recording':recording,'instruction':recording['instruction'],'operation':operation,'resources':recording['instruction']['resources'],'external_notifications_sent':False}
    if origin!='owner_text':
        assert_authorization(flow)
        if flow.get('deadline_epoch',float('inf'))<=time.time():m.fail('PROCESSING_DEADLINE_EXCEEDED',409)
    expected_control={'generation':flow.get('authorization_generation'),'configuration_sha256':flow.get('authorization_configuration_sha256')} if origin!='owner_text' else None
    if expected_control and flow.get('person_roster_revision'):expected_control['roster_revision']=flow['person_roster_revision']
    if expected_control and expected_control['configuration_sha256'] is None:expected_control.pop('configuration_sha256')
    return m._finish(db,key,signature,result,expected_authorization=expected_control) if commit else result

def queue_after_audio(db,user,row,adapter,analyzer,*,commit=True):
    """Queue an untouched recording with provider, actor and authorization checkpoints."""
    from app.leader_console import recording_view
    value=unpack(row)
    if value.get('deleted') or value.get('workflow') or value.get('input_id'):return False
    if adapter is None:
        value['workflow']={'state':'blocked','phase':None,'code':'ASR_NOT_CONFIGURED','evidence_kind':'not_configured','deadline_at':None}
        m._cas(db,row,row.version,value);(db.commit() if commit else None);return False
    grant=db.info.get('delegate_grant_guard')
    live_fields={'delegate_actor_id':grant[0],'delegate_grant_version':grant[1]} if grant else {}
    if 'pair_owner_revision' in db.info:live_fields['trial_grant_snapshot']=db.info['pair_owner_revision']
    delegated=user.get('access_scope')=='delegated_owner_recipient'
    member=user.get('role')=='member' and user.get('access_scope')=='member'
    if member:live_fields['member_actor_id']=user['id']
    if getattr(analyzer,'evidence_kind',None)=='live_model_transcript':
        try:
            live_fields.update(analyzer.preflight(row,user,db))
            if delegated:live_fields['delegate_live_text_authorized']=True
            if member:live_fields['member_live_authorized']=True
        except ModelError as error:
            if not (delegated or member):
                value['workflow']={'state':'blocked','phase':None,'code':str(error),'evidence_kind':'live_model_not_requested','deadline_at':None}
                m._cas(db,row,row.version,value);(db.commit() if commit else None);return False
    # Queue waiting and provider processing have separate 300-second and 180-second budgets.
    queued=time.time();deadline=queued+300+180
    value['workflow']={'state':'processing','phase':'queued','code':None,'evidence_kind':'synthetic_fixture' if getattr(adapter,'evidence_kind','synthetic_fixture')=='synthetic_fixture' else 'local_asr',
                       'deadline_epoch':deadline,'queue_deadline_epoch':queued+300,'queued_at':datetime.fromtimestamp(queued,timezone.utc).isoformat(),'deadline_at':datetime.fromtimestamp(deadline,timezone.utc).isoformat(),'audio_sha256':value['sha256'],**live_fields}
    if m.settings.mode=='personal_pilot':
        from app.personal_auth import policy
        _,control=policy();value['workflow']['authorization_generation']=control['generation'];value['workflow']['authorization_configuration_sha256']=control['configuration_sha256']
    m._cas(db,row,row.version,value);(db.commit() if commit else None);return True


def assert_authorization(flow):
    """Reject automation whose saved personal authorization no longer matches active policy."""
    if m.settings.mode!='personal_pilot':return
    from app.personal_auth import policy
    try:_,control=policy()
    except m.HTTPException:m.fail('AUTOMATION_AUTHORIZATION_CHANGED',409)
    if control['generation']!=flow.get('authorization_generation') or flow.get('authorization_configuration_sha256',control['configuration_sha256'])!=control['configuration_sha256']:
        m.fail('AUTOMATION_AUTHORIZATION_CHANGED',409)

def bind_delegated_workflow(db,flow,user):
    """Recheck member or delegated actor authority and install transaction guards."""
    if m.settings.mode!='personal_pilot':return
    from app.delegate_grant import active, restrict, restrict_owner, grants, revision_snapshot
    from app.personal_auth import policy
    cfg,_=policy()
    if user.get('role')=='member' and user.get('access_scope')=='member':
        from app.personal_auth import directory_member,member_login_allowed
        assert_authorization(flow)
        if (user.get('member_id')!=user['id'] or flow.get('member_actor_id')!=user['id']
                or not directory_member(db,cfg,user['id']) or not member_login_allowed(db,user['id'])):
            m.fail('AUTOMATION_AUTHORIZATION_CHANGED',409)
        db.info['member_workflow']=(flow,user)
        return
    actor=flow.get('delegate_actor_id');revision=flow.get('delegate_grant_version')
    snapshot=flow.get('trial_grant_snapshot')
    current=revision_snapshot(db,cfg)
    if (snapshot is not None and snapshot!=current) or (snapshot is None and len(current)>1):
        m.fail('AUTOMATION_AUTHORIZATION_CHANGED',409)
    if user.get('access_scope'):
        if actor!=user['id'] or type(revision) is not int or not active(db,cfg,actor,revision):
            m.fail('DELEGATE_GRANT_REVOKED',403)
        restrict(db,cfg,actor,revision)
    else:
        restrict_owner(db,cfg)
        if grants(db,cfg) and snapshot is None and (not actor or db.info.get('delegate_grant_guard')!=(actor,revision)):
            m.fail('AUTOMATION_AUTHORIZATION_CHANGED',409)


def checkpoint(db,row,value,expected,**fields):
    """Persist workflow fields only at the expected version under a fresh authorization check."""
    assert_authorization(value['workflow'])
    if row.version!=expected:raise ModelChanged()
    value['workflow'].update(fields);m._cas(db,row,expected,value)
    with authorization_commit(m.settings.state_dir):
        assert_authorization(value['workflow'])
        if db.info.get('member_workflow'):bind_delegated_workflow(db,value['workflow'],db.info['member_workflow'][1])
        db.commit()
    return row.version

class ModelChanged(Exception):"""Signal a concurrent recording or source change that must win over automation.""";pass

_provider_gate=threading.Lock()

async def run_queued(identifier,user,adapter,analyzer):
    # Nonblocking acquisition works across ASGI test portals as well as the
    # single production event loop, without abandoned executor-thread locks.
    """Serialize provider work while continuing to check queue expiry and actor authority."""
    while not _provider_gate.acquire(blocking=False):
        from app.models import Session
        with Session() as db:
            row=m._get(db,identifier,'leader_recording',user,creator_only=True);value=unpack(row);flow=value.get('workflow',{})
            if value.get('deleted') or flow.get('state')!='processing':return
            try:bind_delegated_workflow(db,flow,user)
            except m.HTTPException:return
            if flow.get('phase')=='queued' and time.time()>=flow['queue_deadline_epoch']:
                flow.update(state='failed',code='QUEUE_TIMEOUT');m._cas(db,row,row.version,value);db.commit();return
        await asyncio.sleep(.05)
    try:await _run_queued(identifier,user,adapter,analyzer)
    finally:_provider_gate.release()

async def _run_queued(identifier,user,adapter,analyzer):
    """Run checkpointed ASR, model and application stages, preserving terminal uncertainty and edits."""
    from app.models import Session
    from app.leader_console import audio_path
    with Session() as db:
        row=m._get(db,identifier,'leader_recording',user,creator_only=True);value=unpack(row);flow=value.get('workflow',{})
        if value.get('deleted') or flow.get('state')!='processing':return
        expected=row.version
        asr_started=None
        try:
            # A durable supplier claim without a durable result is unknown,
            # including after restart/price expiry. Never issue that stage again.
            if (flow.get('asr_claim') and not flow.get('asr_result')) or (flow.get('model_claim') and not flow.get('model_result')):raise TimeoutError()
            assert_authorization(flow)
            bind_delegated_workflow(db,flow,user)
            if user.get('access_scope') and (flow.get('member_live_authorized' if user.get('role')=='member' else 'delegate_live_text_authorized') is not True or getattr(analyzer,'evidence_kind',None)!='live_model_transcript'):analyzer=None
            if getattr(analyzer,'evidence_kind',None)=='live_model_transcript':
                if flow.get('live_stage_id')!=analyzer.cfg['stage_id'] or flow.get('live_profile_sha256')!=analyzer.sha:m.fail('LIVE_EXPLICIT_NEW_TRIGGER_REQUIRED',409)
                analyzer.preflight(row,user,db)
            if flow.get('audio_sha256')!=value['sha256']:raise ModelChanged()
            if flow.get('phase')=='queued':
                if time.time()>=flow['queue_deadline_epoch']:m.fail('QUEUE_TIMEOUT',409)
                ready=getattr(adapter,'ready',None)
                while ready is not None and not await ready():
                    if time.time()>=flow['queue_deadline_epoch']:m.fail('QUEUE_TIMEOUT',409)
                    await asyncio.sleep(1)
                if time.time()>=flow['queue_deadline_epoch']:m.fail('QUEUE_TIMEOUT',409)
                process_deadline=time.time()+180
                expected=checkpoint(db,row,value,expected,process_started_at=now(),deadline_epoch=process_deadline,deadline_at=datetime.fromtimestamp(process_deadline,timezone.utc).isoformat())
            if time.time()>=flow['deadline_epoch']:
                if flow.get('asr_claim') and not flow.get('asr_result') or flow.get('model_claim') and not flow.get('model_result'):raise TimeoutError()
                m.fail('PROCESSING_DEADLINE_EXCEEDED',409)
            if not flow.get('asr_result'):
                if flow.get('asr_claim'):raise TimeoutError()
                asr_started=time.monotonic()
                # This in-process retry budget is shared across stages through the persisted retry marker.
                for attempt in (1,2):
                    expected=checkpoint(db,row,value,expected,phase='transcribing',asr_claim={'at':now(),'attempts':attempt})
                    try:
                        result=await asyncio.wait_for(adapter({'recording_id':row.id,'audio_sha256':value['sha256'],'audio_path':str(audio_path(row,value)),'mime_type':value['mime_type'],'byte_size':value['byte_size']}),timeout=min(60,max(.01,flow['deadline_epoch']-time.time())))
                        if type(result) is not dict or result.get('evidence_kind') not in ('synthetic_fixture','local_asr') or result.get('audio_sha256')!=value['sha256'] or result.get('completeness')!='full' or type(result.get('text')) is not str or not 0<len(result['text'].strip())<=10000:raise AsrError('ASR_RESPONSE_INVALID','response_validation')
                        break
                    except Exception as error:
                        code,category=failure_details(error)
                        if isinstance(error,m.HTTPException) or category in ('local_validation','service_rejection') or flow.get('retry') or time.time()>=flow['deadline_epoch']:raise
                        db.expire_all();row=m._get(db,identifier,'leader_recording',user,creator_only=True)
                        expected=checkpoint(db,row,value,expected,retry={'count':1,'reason':code})
                db.expire_all();row=m._get(db,identifier,'leader_recording',user,creator_only=True)
                expected=checkpoint(db,row,value,expected,asr_result=result,phase='extracting',asr_finished_at=now(),asr_elapsed_ms=round((time.monotonic()-asr_started)*1000))
            else:result=flow['asr_result']
            if len(''.join(char for char in result['text'] if not char.isspace() and not unicodedata.category(char).startswith('P')))<4:
                m.fail('TRANSCRIPT_TOO_SHORT')
            if user.get('access_scope') and analyzer is None:
                checkpoint(db,row,value,expected,state='needs_attention',phase=None,code='MEMBER_MANUAL_CONFIRMATION_REQUIRED' if user.get('role')=='member' else 'DELEGATE_MANUAL_CONFIRMATION_REQUIRED')
                try:
                    from app.admin_center import observe_outcome
                    observe_outcome(db,row,unpack(row),state='needs_attention',code='MEMBER_MANUAL_CONFIRMATION_REQUIRED' if user.get('role')=='member' else 'DELEGATE_MANUAL_CONFIRMATION_REQUIRED',manual=True,source='automatic',phase=None)
                except Exception:pass
                return
            if time.time()>=flow['deadline_epoch']:m.fail('PROCESSING_DEADLINE_EXCEEDED',409)
            if analyzer is None:m.fail('MODEL_NOT_CONFIGURED',409)
            if not flow.get('model_result'):
                if flow.get('model_claim'):raise TimeoutError()
                for attempt in (1,2):
                    expected=checkpoint(db,row,value,expected,phase='extracting',model_claim={'at':now(),'attempts':attempt})
                    try:
                        model=await asyncio.wait_for(analyzer({'text':result['text'],'input_sha256':m.hashlib.sha256(result['text'].encode()).hexdigest(),'recording_id':row.id,'audio_sha256':value['sha256']}),timeout=min(45,max(.01,flow['deadline_epoch']-time.time())))
                        if type(model) is not dict or model.get('evidence_kind') not in ('synthetic_fixture','real_model_synthetic_text','approved_result_replay','live_model_transcript') or type(model.get('plan')) is not dict:raise ValueError()
                        from app.voice_model import validate
                        plan=validate(m.json.dumps(model['plan'],ensure_ascii=False),result['text'])
                        code='MODEL_ATTENTION_REQUIRED' if plan.needs_attention and all(not action.missing_fields for action in plan.actions) else None
                        if code is None or flow.get('retry'):break
                    except (TimeoutError,ModelError) as error:
                        code='MODEL_PROVIDER_RESULT_UNKNOWN' if isinstance(error,TimeoutError) else str(error)
                        if code!='MODEL_PROVIDER_RESULT_UNKNOWN' or flow.get('retry') or time.time()>=flow['deadline_epoch']:raise
                    db.expire_all();row=m._get(db,identifier,'leader_recording',user,creator_only=True)
                    expected=checkpoint(db,row,value,expected,retry={'count':1,'reason':code})
                db.expire_all();row=m._get(db,identifier,'leader_recording',user,creator_only=True)
                expected=checkpoint(db,row,value,expected,model_result=model,phase='applying',asr_evidence_kind=result['evidence_kind'],model_evidence_kind=model['evidence_kind'],model_execution=model.get('model_execution','synthetic_fixture' if model['evidence_kind']=='synthetic_fixture' else 'recorded_real_model_result'))
            else:model=flow['model_result']
            db.expire_all();row=m._get(db,identifier,'leader_recording',user,creator_only=True)
            if row.version!=expected:raise ModelChanged()
            if time.time()>=flow['deadline_epoch']:m.fail('PROCESSING_DEADLINE_EXCEEDED',409)
            origin='synthetic_fixture' if result['evidence_kind']=='synthetic_fixture' else 'local_asr_model'
            from app.person_selections import prepare_automatic
            prepared=prepare_automatic(db,user,row)
            expected=row.version
            if prepared is None:return
            apply_instruction(db,user,row,Instruction(idempotency_key='automatic-'+row.id,version=expected,text=result['text']),origin=origin,model_plan=model['plan'],prepared_actions=prepared)
        except ModelChanged:
            db.rollback() # The owner's concurrent edit wins; no retry or overwrite.
        except Exception as error:
            db.rollback()
            # Revocation must stop work, not prevent recording its terminal state.
            # This writes only the already-owned recording; never dispatches or retries.
            if isinstance(error,m.HTTPException) and error.detail=='AUTOMATION_AUTHORIZATION_CHANGED':
                # A fresh status-only transaction cannot carry rolled-back business
                # changes or the revoked actor's business commit guard.
                with Session() as terminal_db:
                    row=m._get(terminal_db,identifier,'leader_recording',user,creator_only=True)
                    value=unpack(row)
                    if row.version==expected and value.get('workflow',{}).get('state')=='processing':
                        value['workflow'].update(state='blocked',code='AUTOMATION_AUTHORIZATION_CHANGED')
                        m._cas(terminal_db,row,expected,value);terminal_db.commit()
                return
            try:bind_delegated_workflow(db,flow,user)
            except m.HTTPException:return
            row=m._get(db,identifier,'leader_recording',user,creator_only=True);value=unpack(row)
            if row.version==expected:
                is_validation=isinstance(error,(m.HTTPException,ModelError))
                code=str(error.detail) if isinstance(error,m.HTTPException) else (str(error) if isinstance(error,ModelError) else 'PROVIDER_RESULT_UNKNOWN')
                state='failed' if code in ('QUEUE_TIMEOUT','PROCESSING_DEADLINE_EXCEEDED') else ('blocked' if code in ('MODEL_NOT_CONFIGURED','MODEL_INPUT_NOT_APPROVED_NO_REQUEST','AUTOMATION_AUTHORIZATION_CHANGED') else ('needs_attention' if is_validation else 'unknown'))
                if code.startswith(('MODEL_BUDGET_','MODEL_REQUEST_LIMIT','MODEL_PRICING_','MODEL_KEY_','LIVE_')):state='blocked'
                if code in ('MODEL_PROVIDER_RESULT_UNKNOWN','MODEL_PROVIDER_REVISION_UNKNOWN','MODEL_USAGE_OUT_OF_BOUNDS','MODEL_RESPONSE_TOO_LARGE'):state='unknown'
                saved_flow=value['workflow']
                if asr_started is not None and saved_flow.get('phase')=='transcribing':
                    if isinstance(error,m.HTTPException) and error.detail in ('AUDIO_NOT_SAVED','AUDIO_FILE_UNAVAILABLE'):
                        code,category='AUDIO_FILE_UNAVAILABLE','local_validation'
                    else:
                        code,category=failure_details(error)
                    state='blocked' if category in ('local_validation','service_rejection') else 'unknown'
                    saved_flow.update(asr_failure_category=category,asr_finished_at=now(),
                                      asr_elapsed_ms=round((time.monotonic()-asr_started)*1000))
                if code in ('MODEL_ATTENTION_REQUIRED','MULTI_ACTION_REVIEW_REQUIRED') and saved_flow.get('model_result',{}).get('plan',{}).get('actions'):
                    saved_flow['attention']=getattr(error,'attention',None) or model_attention(saved_flow['model_result']['plan'])
                # Persist a terminal result only if the recording still has our expected version.
                saved_flow.update(state=state,code=code)
                try:
                    from app.admin_center import observe_outcome
                    observe_outcome(db,row,value,state=state,code=code,manual=False,source='automatic',phase=saved_flow.get('phase'))
                except Exception:pass
                m._cas(db,row,row.version,value);db.commit()

async def recover(application):
    """Resume eligible processing records for current actors without repeating uncheckpointed outcomes."""
    from app.models import Session,Record
    from sqlalchemy import select
    adapter=getattr(application.state,'recording_transcriber',None);analyzer=getattr(application.state,'recording_analyzer',None)
    if adapter is None:return
    live=getattr(analyzer,'evidence_kind',None)=='live_model_transcript'
    # Only known queued work/checkpointed stages can proceed; consumed unknown
    # provider attempts become unknown, never re-upload/re-extract automatically.
    if m.settings.mode!='personal_pilot':return
    from app.personal_auth import policy,user as owner
    cfg,_=policy();user=owner(cfg)
    with Session() as db:
        identifiers=[r.id for r in db.scalars(select(Record).where(Record.kind=='leader_recording')) if not unpack(r).get('deleted') and unpack(r).get('created_by',{}).get('id')==user['id'] and unpack(r).get('workflow',{}).get('state')=='processing']
    from app.delegate_grant import grants, active
    from app.personal_auth import delegate_user
    from app.personal_auth import directory_member,member_login_allowed,member_user
    member_work=[]
    with Session() as db:
        for row in db.scalars(select(Record).where(Record.kind=='leader_recording')):
            value=unpack(row);flow=value.get('workflow',{});creator=value.get('created_by',{}).get('id')
            if value.get('deleted') or flow.get('state')!='processing' or flow.get('member_live_authorized') is not True or flow.get('member_actor_id')!=creator:continue
            employee=directory_member(db,cfg,creator)
            if employee and member_login_allowed(db,creator):member_work.append((row.id,member_user(cfg,employee)))
    for identifier,member in member_work:
        await run_queued(identifier,member,adapter,analyzer)
    delegated=[]
    with Session() as db:
        for grant in grants(db,cfg):
            actor=unpack(grant)['actor_id']
            current=active(db,cfg,actor)
            if not current:continue
            delegate=delegate_user(cfg,actor,*current)
            delegated.extend((r.id,delegate) for r in db.scalars(select(Record).where(Record.kind=='leader_recording'))
                if not (v:=unpack(r)).get('deleted') and v.get('created_by',{}).get('id')==actor
                and v.get('workflow',{}).get('state')=='processing'
                and v['workflow'].get('delegate_grant_version')==current[1])
    for identifier,delegate in delegated:
        await run_queued(identifier,delegate,adapter,analyzer)
    for identifier in identifiers:
        if live:
            with Session() as db:
                row=db.get(Record,identifier);flow=unpack(row).get('workflow',{})
                if flow.get('live_stage_id')!=analyzer.cfg['stage_id'] or flow.get('live_profile_sha256')!=analyzer.sha:continue
        await run_queued(identifier,user,adapter,analyzer)


def register(app,*,auth):
    """Install the authenticated manual instruction-update route."""
    @app.post('/api/v1/leader/recordings/{identifier}/instruction')
    def save(identifier:str,body:Instruction,user=Depends(auth),db=Depends(m.dbdep)):
        """Apply owner-provided text at the expected version, rejecting scoped edits during processing."""
        m._workspace(user);db.execute(text('BEGIN IMMEDIATE'))
        row=m._get(db,identifier,'leader_recording',user,creator_only=True)
        if user.get('access_scope') and unpack(row).get('workflow',{}).get('state')=='processing':
            m.fail('RECORDING_PROCESSING',409)
        return apply_instruction(db,user,row,body,origin='owner_text')
