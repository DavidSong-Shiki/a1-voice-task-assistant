"""Bound-leader approval for newly uploaded source files, separate from TEST transport scope.
Import and snapshot operations use signed bridge metadata and existing business confirmation.
Live all-source capture is deliberately disabled here; text cannot grant source authority.
A pagination snapshot alone is not an incremental source event."""
from datetime import datetime,timezone
import hashlib
import re
import time
from sqlalchemy import select,text

from app import demo_mvp as m,auth,dws_import
from app.models import Record,now
from app.service import unpack
from app.bridge_protocol import BridgeError,canonical,verified,load_control
from app.config import settings
from app.batch_contract import instant


def register_policy(db,control,user,*,dispatch_mode='source_auto',source_label='已绑定领导听记来源'):
    """Replace enabled policies for this binding and persist explicit new-file approval."""
    if dispatch_mode not in ('source_auto','human'):raise BridgeError('INVALID_SOURCE_MODE')
    dws_import.bound(db,user,control)
    db.execute(text('BEGIN IMMEDIATE'))
    for old in db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_source_policy')):
        prior=unpack(old)
        if prior.get('enabled') and prior.get('binding_id')==control['binding_id']:
            prior.update(enabled=False,replaced_at=now());m._cas(db,old,old.version,prior)
    value={'enabled':True,'created_by':m.actor(user),'dispatch_mode':dispatch_mode,
           'source_label':source_label,'profile_ref':control['profile_ref'],'binding_id':control['binding_id'],
           'generation':control['generation'],'effective_at':int(time.time()),'high_watermark':int(time.time()),
           'authorization_basis':'user_explicit_bound_leader_source','real_capture_enabled':False,
           'scope':'bound_source_all_new_minutes','pagination_is_incremental_event':False}
    row=m._new(db,'mvp_source_policy',value);m._audit(db,'bound_source_policy_registered',user,row.id,
           details={'dispatch_mode':dispatch_mode,'real_capture_enabled':False})
    db.commit();return row


def eligible(policy,event,control):
    """Return the source decision code after checking binding, upload evidence and resource ID."""
    if not policy.get('enabled'):return 'SOURCE_POLICY_DISABLED'
    for key in ('profile_ref','binding_id','generation'):
        if policy.get(key)!=control[key] or event.get(key)!=control[key]:return 'SOURCE_BINDING_UNKNOWN'
    if event.get('leader_id')!=control['leader_id']:return 'SOURCE_BINDING_UNKNOWN'
    if control['mode']=='live_dws' and not policy.get('real_capture_enabled'):return 'SOURCE_LIVE_CAPTURE_UNVERIFIED'
    evidence=event.get('time_evidence')
    if evidence!='verified_uploaded_at_v1' and not (control['mode']=='synthetic_fixture' and evidence=='synthetic_uploaded_at'):
        return 'SOURCE_TIME_UNVERIFIED'
    uploaded=event.get('uploaded_at')
    if type(uploaded) is not int:return 'SOURCE_TIME_UNVERIFIED'
    if uploaded<policy['effective_at']:return 'SOURCE_BEFORE_ENABLE'
    # Permit only a five-second future skew, never arbitrary future upload timestamps.
    if uploaded>time.time()+5:return 'SOURCE_TIME_UNVERIFIED'
    resource=event.get('resource_id')
    if type(resource) is not str or not re.fullmatch('[A-Za-z0-9_-]{1,256}',resource):return 'SOURCE_ID_INVALID'
    return 'SOURCE_NEW_ALLOWED'


def cards(db,user,value):
    """Build confirmation cards only for direct, resolved actions with valid task and deadline evidence."""
    from app.person_resolution import resolve
    result=[]
    for action in value['actions']:
        kind=action['category'];evidence='\n'.join(action.get('evidence') or [value['text']])
        if kind not in ('execution','report','confirmation','query'):raise BridgeError('SOURCE_COMMAND_UNCLEAR')
        if not re.search(r'(?:^|[。；;\n])\s*(请|让|安排|麻烦|查询|查一下)',evidence):raise BridgeError('SOURCE_COMMAND_UNCLEAR')
        person=resolve(db,user,evidence)
        contexts=person.get('context_task_ids',[])
        if person['status']=='conflict':raise BridgeError('SOURCE_PERSON_UNRESOLVED')
        if kind=='query' and not contexts:
            for row in db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='task')):
                target=unpack(row)
                if target.get('created_by',{}).get('id')==user['id'] and (row.id in evidence or len(target.get('title',''))>=4 and target['title'] in evidence):contexts.append(row.id)
        if kind!='query' and person['status']!='unique':raise BridgeError('SOURCE_PERSON_UNRESOLVED')
        if len(contexts)>1:raise BridgeError('SOURCE_TASK_UNRESOLVED')
        linked=contexts[0] if contexts and kind!='execution' else None
        if kind=='query' and linked is None:raise BridgeError('SOURCE_TASK_UNRESOLVED')
        due=action.get('due_at');no_due=bool(re.search(r'明确不设期限|不设截止时间',evidence))
        if action.get('due_text') and not due:raise BridgeError('SOURCE_DEADLINE_UNRESOLVED')
        if kind=='execution' and not due and not no_due:raise BridgeError('SOURCE_DEADLINE_UNRESOLVED')
        if due and instant(due).timestamp()<=time.time():raise BridgeError('SOURCE_DEADLINE_PASSED')
        result.append(m.Card(action_id=action['action_id'],category=kind,title=action['title'],
                    assignee_id=person['selected_id'] if kind!='query' else None,due_at=due,
                    no_due=no_due if kind=='execution' else False,linked_task_id=linked,notify=False))
    if not result:raise BridgeError('SOURCE_COMMAND_UNCLEAR')
    return result


def process_import(db,policy_row,envelope,control):
    """Verify a source event, deduplicate its content and confirm or hold the imported draft."""
    current=load_control(settings.state_dir,settings.instance_id)
    if current['generation']!=control['generation']:raise BridgeError('SOURCE_BINDING_UNKNOWN')
    control=current
    db.refresh(policy_row)
    event=verified(envelope,control['key']);policy=unpack(policy_row)
    if type(event) is not dict:raise BridgeError('INVALID_SOURCE_EVENT')
    decision=eligible(policy,event,control)
    user=auth.public_account(unpack(db.get(Record,control['account_id'])))
    dws_import.bound(db,user,control)
    if decision!='SOURCE_NEW_ALLOWED':
        m._audit(db,'source_event_held',user,policy_row.id,details={'code':decision})
        db.commit();return {'state':'held','code':decision,'body_read_authorized':False}
    key=hashlib.sha256(canonical([m.ORG,user['id'],event['resource_id']])).hexdigest()
    old=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_policy_event',Record.dedup==key))
    draft=m._get(db,event['input_id'],'input',user,creator_only=True);value=unpack(draft)
    if value.get('source_id')!=event['resource_id'] or value.get('profile_ref')!=control['profile_ref'] or value.get('provider_pagination_complete') is not True:
        raise BridgeError('SOURCE_IMPORT_UNVERIFIED')
    digest=hashlib.sha256(value['text'].encode()).hexdigest()
    # Repeated source IDs are idempotent only if their imported text is unchanged.
    if old:
        saved=unpack(old)
        if saved['text_sha256']!=digest:raise BridgeError('SOURCE_CONTENT_CONFLICT')
        return saved
    record={'created_by':m.actor(user),'policy_id':policy_row.id,'resource_id':event['resource_id'],
            'uploaded_at':event['uploaded_at'],'input_id':draft.id,'text_sha256':digest,
            'state':'pending_review','code':'HUMAN_CONFIRMATION_REQUIRED','confirmation_method':'human_required'}
    # Re-read both draft and policy under the write transaction before auto-confirming.
    db.commit();db.execute(text('BEGIN IMMEDIATE'));db.refresh(draft);value=unpack(draft)
    db.refresh(policy_row);policy=unpack(policy_row)
    current=load_control(settings.state_dir,settings.instance_id)
    decision=eligible(policy,event,current)
    if current['generation']!=control['generation'] or decision!='SOURCE_NEW_ALLOWED':
        db.rollback();raise BridgeError(decision if decision!='SOURCE_NEW_ALLOWED' else 'SOURCE_BINDING_UNKNOWN')
    dws_import.bound(db,user,current)
    try:
        if policy['dispatch_mode']=='source_auto':
            selected=cards(db,user,value)
            body=m.Confirm(idempotency_key='source-policy-'+key[:50],version=draft.version,manual_text_usable=False,actions=selected)
            m.confirm_business(draft.id,body,user,db,confirmation_method='source_policy_auto_confirm',batch_id=policy_row.id,commit=False)
            record.update(state='confirmed',code='SOURCE_POLICY_AUTO_CONFIRMED',confirmation_method='source_policy_auto_confirm')
    except (BridgeError,m.HTTPException) as error:
        db.rollback();record.update(code=error.code if isinstance(error,BridgeError) else 'SOURCE_REQUIRED_FIELDS_UNRESOLVED')
    m._new(db,'mvp_policy_event',record,key);m._audit(db,'source_policy_event_recorded',user,policy_row.id,
             details={'code':record['code'],'confirmation_method':record['confirmation_method'],'resource_id':event['resource_id']})
    current=load_control(settings.state_dir,settings.instance_id)
    if current['generation']!=control['generation']:
        db.rollback();raise BridgeError('SOURCE_BINDING_UNKNOWN')
    db.commit();return record


def commit_snapshot(db,policy_row,envelope,control):
    """Advance the watermark only for a signed complete snapshot of already processed resources."""
    current=load_control(settings.state_dir,settings.instance_id)
    if current['generation']!=control['generation']:raise BridgeError('SOURCE_BINDING_UNKNOWN')
    db.refresh(policy_row)
    if not unpack(policy_row).get('enabled'):raise BridgeError('SOURCE_POLICY_DISABLED')
    snapshot=verified(envelope,control['key'])
    for key in ('profile_ref','binding_id','generation'):
        if snapshot.get(key)!=control[key]:raise BridgeError('SOURCE_BINDING_UNKNOWN')
    if snapshot.get('endpoint_exhausted') is not True:raise BridgeError('SOURCE_SNAPSHOT_INCOMPLETE')
    resources=snapshot.get('resource_ids');window_end=snapshot.get('window_end')
    if type(resources) is not list or len(resources)>10 or not all(type(r) is str for r in resources) or len(set(resources))!=len(resources):raise BridgeError('SOURCE_SNAPSHOT_INVALID')
    if type(snapshot.get('count')) is not int or snapshot['count']!=len(resources):raise BridgeError('SOURCE_SNAPSHOT_INVALID')
    value=unpack(policy_row)
    if type(window_end) is not int or window_end<value['high_watermark'] or window_end>time.time()+5:raise BridgeError('SOURCE_WATERMARK_INVALID')
    # Advancing the watermark cannot skip a listed resource that has no processed event.
    processed=[unpack(r) for r in db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_policy_event'))]
    for resource in resources:
        if not any(v.get('policy_id')==policy_row.id and v['resource_id']==resource for v in processed):raise BridgeError('SOURCE_SNAPSHOT_UNPROCESSED')
    value.update(high_watermark=window_end,last_snapshot_id=snapshot['snapshot_id'],
                 overlap_seconds=30,pagination_is_incremental_event=False)
    m._cas(db,policy_row,policy_row.version,value);db.commit()
