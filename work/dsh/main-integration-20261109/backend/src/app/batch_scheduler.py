"""Advance bounded armed test batches through local discovery and import state.
The application lifespan runs this scheduler; signed spool files delegate remote I/O.
No remote calls, model calls, passwords or command-line execution occur here.
Automatic confirmation requires all targets to validate in one transaction."""
from datetime import datetime,timezone
import hashlib
from pathlib import Path
import time

from fastapi import HTTPException
from sqlalchemy import select,text

from app import demo_mvp as m,auth
from app.models import Session,Record,now
from app.config import settings
from app.service import unpack
from app.bridge_protocol import BridgeError,load_control,publish,read_private,signed,spool,verified
from app.batch_contract import load_batch,normalized_hash,instant
from app import dws_import

TERMINAL={'complete','stopped','expired','awaiting_human'}


def stop(db,row,code,control=None):
    """Stop or expire a batch and cancel its still-active child imports where possible."""
    value=unpack(row)
    for target in value['targets']:
        if target.get('import_id'):
            child=db.get(Record,target['import_id'])
            if child:
                item=unpack(child)
                if item['state'] in ('queued','reading'):
                    item.update(state='cancelled',code='BATCH_STOPPED')
                    m._cas(db,child,child.version,item)
                    if control:
                        try:dws_import.cancellation(item,control)
                        except (BridgeError,OSError):pass
    value.update(state='expired' if code=='BATCH_EXPIRED' else 'stopped',code=code,stopped_at=now())
    m._cas(db,row,row.version,value);m._audit(db,'test_batch_stopped',value['created_by'],row.id,details={'code':code})
    db.commit()


def policy_cards(db,user,draft,target):
    """Build a no-notification confirmation only for an exact approved target match."""
    from app.person_resolution import resolve
    value=unpack(draft)
    if value['state']!='draft' or value.get('provider_pagination_complete') is not True or value.get('transcript_completeness')!='full':raise BridgeError('AUTO_CONFIRM_INCOMPLETE')
    if normalized_hash(value['text'])!=normalized_hash(target['text']):raise BridgeError('AUTO_CONFIRM_TEXT_MISMATCH')
    if len(value['actions'])!=1:raise BridgeError('AUTO_CONFIRM_ACTION_AMBIGUOUS')
    action=value['actions'][0]
    if action['category']!=target['category']:raise BridgeError('AUTO_CONFIRM_CATEGORY_MISMATCH')
    person=resolve(db,user,'\n'.join(action.get('evidence') or [value['text']]))
    if person['status']!='unique' or person['selected_id']!=target['assignee_id']:raise BridgeError('AUTO_CONFIRM_PERSON_UNRESOLVED')
    if not action.get('due_at') or instant(action['due_at'])!=instant(target['due_at']):raise BridgeError('AUTO_CONFIRM_DEADLINE_UNRESOLVED')
    if instant(action['due_at']).timestamp()<=time.time():raise BridgeError('AUTO_CONFIRM_DEADLINE_PASSED')
    return m.Confirm(idempotency_key='batch-confirm-'+hashlib.sha256((draft.id+target['title']).encode()).hexdigest()[:40],
                     version=draft.version,manual_text_usable=False,
                     actions=[m.Card(action_id=action['action_id'],category=target['category'],title=action['title'],
                                     assignee_id=person['selected_id'],due_at=action['due_at'],no_due=False,notify=False)])


def auto_confirm(db,row,cfg,control,user):
    """Validate every draft and commit the authorized synthetic batch atomically."""
    db.execute(text('BEGIN IMMEDIATE'));db.refresh(row)
    value=unpack(row)
    if not cfg['test_auto_confirm']:
        value.update(state='awaiting_human',code='HUMAN_CONFIRMATION_REQUIRED');m._cas(db,row,row.version,value);db.commit();return
    if not value.get('snapshot_all_found'):raise BridgeError('AUTO_CONFIRM_DISCOVERY_UNRESOLVED')
    if time.time()>=cfg['deadline']:raise BridgeError('BATCH_EXPIRED')
    dws_import.bound(db,user,control)
    # Validate all three before any business writes. One transaction means a
    # later failure cannot leave a partially dispatched batch.
    pairs=[];expected={t['title']:t for t in cfg['manifest']['targets']}
    for target in value['targets']:
        draft=m._get(db,target['input_id'],'input',user,creator_only=True)
        pairs.append((draft,policy_cards(db,user,draft,expected[target['title']])))
    for draft,body in pairs:
        m.confirm_business(draft.id,body,user,db,confirmation_method='test_auto_confirm',batch_id=row.id,commit=False)
    value.update(state='complete',code='TEST_AUTO_CONFIRM_COMPLETE',completed_at=now(),confirmation_actor='test_policy')
    for target in value['targets']:target['state']='auto_confirmed'
    m._cas(db,row,row.version,value);m._audit(db,'test_batch_auto_confirmed',user,row.id,details={'confirmation_method':'test_auto_confirm','policy_version':1})
    current=load_control(settings.state_dir,settings.instance_id)
    if current['generation']!=control['generation']:raise BridgeError('BRIDGE_REVOKED')
    load_batch(settings.state_dir,current)
    db.commit()


def publish_reserved(db,row,request,control):
    """Publish an existing discovery attempt and record local publication failures."""
    try:publish(spool(settings.state_dir)/'batch-requests'/(request['attempt_id']+'.json'),signed(request,control['key']))
    except OSError:
        db.refresh(row);value=unpack(row)
        if value.get('code')!='LOCAL_PUBLICATION_PENDING':
            value.update(state='waiting_publication',code='LOCAL_PUBLICATION_PENDING')
            m._cas(db,row,row.version,value);db.commit()


def request_round(db,row,cfg,control):
    """Reserve one deterministic discovery round within the six-round budget."""
    db.execute(text('BEGIN IMMEDIATE'));db.refresh(row);value=unpack(row)
    if value.get('pending_round') is not None:return db.commit()
    number=value['rounds_requested']
    # Discovery retries consume a durable finite budget, including reserved rounds.
    if number>=6:return stop(db,row,'BATCH_TARGETS_NOT_FOUND',control)
    attempt=hashlib.sha256((row.id+':'+str(number)).encode()).hexdigest()[:32]
    request={'version':1,'instance_id':cfg['instance_id'],'generation':cfg['generation'],'binding_id':cfg['binding_id'],
             'leader_id':cfg['leader_id'],'resource_id':'batch-'+row.id,'attempt_id':attempt,
             'expires_at':min(int(time.time())+45,cfg['deadline']),'batch_id':row.id,'round':number}
    value.update(state='discovering',code='DISCOVERY_QUEUED',pending_round=request,rounds_requested=number+1,next_due=int(time.time())+20)
    m._cas(db,row,row.version,value);m._audit(db,'test_discovery_requested',value['created_by'],row.id,details={'round':number,'attempt_id':attempt})
    db.commit();publish_reserved(db,row,request,control)


def collect_round(db,row,cfg,control):
    """Reconcile a signed discovery result without accepting ambiguous or unapproved targets."""
    db.execute(text('BEGIN IMMEDIATE'));db.refresh(row);value=unpack(row);request=value['pending_round'];root=spool(settings.state_dir)
    path=root/'batch-results'/(request['attempt_id']+'.json')
    if not path.exists():
        if time.time()>=request['expires_at']:return stop(db,row,'DISCOVERY_OUTCOME_UNKNOWN',control)
        db.commit();publish_reserved(db,row,request,control);return
    result=verified(read_private(path,131072),control['key'])
    if (result.get('request')!=request or result.get('profile_ref')!=cfg['profile_ref'] or result.get('mode')!=control['mode']):raise BridgeError('DISCOVERY_RESULT_BINDING_MISMATCH')
    if result.get('status')!='complete' or result.get('endpoint_exhausted') is not True:
        code=result.get('code','DISCOVERY_STOPPED')
        import re
        if type(code) is not str or not re.fullmatch('[A-Z_]{1,80}',code):code='DISCOVERY_STOPPED'
        return stop(db,row,code,control)
    matches=result.get('matches')
    if type(matches) is not list or len(matches)>3:raise BridgeError('DISCOVERY_RESULT_INVALID')
    by_title={v['title']:v for v in matches}
    if len(by_title)!=len(matches):raise BridgeError('DISCOVERY_TITLE_AMBIGUOUS')
    titles={v['title'] for v in value['targets']}
    if not set(by_title)<=titles:raise BridgeError('DISCOVERY_UNAPPROVED_TARGET')
    for target in value['targets']:
        if target['title'] not in by_title:continue
        match=by_title[target['title']]
        if target.get('resource_id') and target['resource_id']!=match['resource_id']:raise BridgeError('DISCOVERY_TITLE_AMBIGUOUS')
        target.update(resource_id=match['resource_id'],source_url=match['source_url'],
                      found_at=target.get('found_at') or int(time.time()),state='waiting_read')
    value.update(pending_round=None,state='waiting_read' if set(by_title)==titles else 'waiting_discovery',code='DISCOVERY_ROUND_COMPLETE',
                 snapshot_all_found=set(by_title)==titles,last_snapshot_at=now(),
                 non_target_count=value.get('non_target_count',0)+result.get('non_target_count',0))
    m._cas(db,row,row.version,value);db.commit()


def tick():
    """Advance one eligible batch step after checking binding, deadline and worker heartbeat."""
    from app.binding_lease import refresh
    refresh()
    with Session() as db:
        rows=list(db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='mvp_batch')))
        for row in rows:
            value=unpack(row)
            if value['state'] in TERMINAL:continue
            control=None
            try:
                control=load_control(settings.state_dir,settings.instance_id);cfg=load_batch(settings.state_dir,control)
                if cfg['batch_id']!=row.id:raise BridgeError('BATCH_REPLACED')
                account=db.get(Record,control['account_id'])
                if account is None:raise BridgeError('LEADER_BINDING_REVOKED')
                user=auth.public_account(unpack(account))
                dws_import.bound(db,user,control)
                if value.get('pending_round'):
                    collect_round(db,row,cfg,control);return
                if value.get('snapshot_all_found'):
                    for target in value['targets']:
                        if target['state']=='draft_ready':continue
                        if time.time()<target['found_at']+cfg['manifest']['min_read_delay']:continue
                        if not target.get('import_id'):
                            from app.minutes_link_import import create_link_request,LinkRequest
                            request=create_link_request(LinkRequest(source_url=target['source_url'],idempotency_key='batch-link-'+hashlib.sha256((row.id+target['resource_id']).encode()).hexdigest()[:40]),user,db)
                            db.execute(text('BEGIN IMMEDIATE'));db.refresh(row);latest=unpack(row)
                            chosen=next(t for t in latest['targets'] if t['title']==target['title']);chosen.update(import_id=request['id'],state='reading')
                            m._cas(db,row,row.version,latest);db.commit();return
                        child=m._get(db,target['import_id'],'mvp_minutes_import',user,creator_only=True)
                        result=dws_import.start(db,child,user,m.Keyed(idempotency_key='batch-fetch-'+row.id+'-'+target['resource_id'][:24]),deadline=cfg['deadline']) if unpack(child)['state']=='authorization_required' else dws_import.reconcile(db,child,user)
                        if result['state'] in ('failed','cancelled'):raise BridgeError('BATCH_TARGET_READ_STOPPED')
                        if result.get('input_id'):
                            db.execute(text('BEGIN IMMEDIATE'));db.refresh(row);latest=unpack(row)
                            chosen=next(t for t in latest['targets'] if t['title']==target['title']);chosen.update(input_id=result['input_id'],state='draft_ready')
                            m._cas(db,row,row.version,latest);db.commit()
                        return
                    db.refresh(row);value=unpack(row)
                    if all(t['state']=='draft_ready' for t in value['targets']):auto_confirm(db,row,cfg,control,user)
                    return
                if time.time()<value['next_due']:continue
                try:
                    heartbeat=verified(read_private(spool(settings.state_dir)/'heartbeat.json',8192),control['key'])
                    if heartbeat.get('generation')!=control['generation'] or heartbeat.get('expires_at',0)<=time.time():raise BridgeError('HOST_NOT_RUNNING')
                except (OSError,BridgeError):
                    if value['state']!='waiting_host':
                        value.update(state='waiting_host',code='HOST_NOT_RUNNING');m._cas(db,row,row.version,value);db.commit()
                    continue
                request_round(db,row,cfg,control);return
            except (BridgeError,HTTPException,OSError,ValueError,TypeError,KeyError) as error:
                db.rollback();db.refresh(row)
                code=error.code if isinstance(error,BridgeError) else ('BATCH_'+str(error.detail) if isinstance(error,HTTPException) else 'BATCH_VALIDATION_FAILED')
                stop(db,row,code,control);return


def run(stopping):
    """Run batch and ASR ticks until stopped, logging only bounded error-class diagnostics."""
    while not stopping.wait(0.5):
        try:
            tick()
            from app.asr_jobs import tick as tick_asr
            tick_asr()
        except Exception as error:
            # No free retry of CLI calls: durable attempts/claims remain intact.
            # A later local tick reconciles the exact same attempt only.
            # Fixed diagnostic class only; never emit source text or credentials.
            import json
            print(json.dumps({'component':'bounded_test_batch','state':'scheduler_error','error_type':type(error).__name__}),flush=True)
            continue
