"""Durable local ASR jobs exposed through leader transcription routes.
The bounded scheduler publishes signed worker requests and reconciles results;
provider I/O stays in the external signed worker. Reserve uploads durably before
publication and never treat an unknown remote outcome as permission to reupload."""
import hashlib
from pathlib import Path
import re
import time
from datetime import datetime,timezone
from fastapi import Depends,Query
from pydantic import Field
from sqlalchemy import select,text
from app import demo_mvp as m
from app.models import Session,Record,now
from app.service import unpack
from app.config import settings
from app.bridge_protocol import BridgeError,load_control,read_private,publish,signed,verified,private_dir,canonical

TERMINAL={'succeeded','needs_review','failed','unknown','cancelled','blocked'}
IDS=re.compile(r'^[A-Za-z0-9_-]{1,256}$')

class CreateJob(m.Keyed):
    """Validate the recording version and explicit remote-upload consent for a job."""
    version:int=Field(ge=1)
    remote_upload_consent:bool=False

class Versioned(m.Keyed):"""Require an idempotency key and current version for job mutations.""";version:int=Field(ge=1)

from app import asr_protocol

def root(state=None):
    """Return the private ASR spool for the selected or configured state directory."""
    return asr_protocol.root(state or settings.state_dir)

def configuration(state=None,instance=None):
    """Load ASR settings bound to the selected state and installation."""
    return asr_protocol.configuration(state or settings.state_dir,instance or settings.instance_id)

def capability():
    """Describe configured transcription availability and consent requirements."""
    if settings.mode=='personal_pilot':return {'provider':'not_configured','mode':'disabled','configured':False,'verified':False,'enabled':False,'notice':'当前版本仅保存录音并人工核对文字；未启用外部音频或自动转写','per_recording_consent_required':False,'external_upload_enabled':False}
    try:_,cfg=configuration()
    except (BridgeError,OSError,ValueError):
        return {'provider':'not_configured','mode':'disabled','configured':False,'verified':False,'enabled':False,'notice':'真实自动转写未配置，可保留音频并人工提供文字','per_recording_consent_required':True,'external_upload_enabled':False}
    fixture=cfg['mode']=='synthetic_fixture'
    trial=cfg.get('live_trial') is True
    enabled=fixture or (cfg['verified'] or trial) and cfg['upload_contract_enabled']
    return {'provider':'synthetic_fixture' if fixture else 'dws_minutes','mode':cfg['mode'],'configured':True,'verified':False if fixture else cfg['verified'],'enabled':bool(enabled),'notice':'合成转写演练，不是真实语音识别' if fixture else ('单样本真实试验，连接尚未完成验收，录音将上传至已绑定账号；仍须人工核对' if trial else ('真实连接尚未完成监督验证，不能上传' if not enabled else '将明确选定的录音上传至已绑定钉钉账号；仍需人工核对任务')),'per_recording_consent_required':not fixture,'external_upload_enabled':bool(enabled and not fixture),'trial_only':trial,'max_uploads':1 if trial else None}

def current_for(db,value):
    """Validate a job against the current bridge and account binding; return its actor."""
    from app.dws_import import bound
    from app import auth
    control,cfg=configuration()
    if any(value.get(k)!=control[k] for k in ('generation','binding_id','profile_ref','leader_id')):raise BridgeError('ASR_BINDING_REVOKED')
    account=db.get(Record,control['account_id'])
    if not account:raise BridgeError('ASR_BINDING_REVOKED')
    user=auth.public_account(unpack(account));bound(db,user,control)
    return control,cfg,user

def may_read(value):
    """Return whether explicit provider-pending evidence permits another bounded read."""
    return bool(value.get('state')=='pending' and value.get('code')=='ASR_PROVIDER_PENDING' and value.get('remote_task_uuid') and value.get('upload_outcome')=='complete' and value.get('read_resume_allowed') and value['read_attempts']<value['read_limit'] and time.time()<value['deadline'] and time.time()>=value.get('next_read_at',0))

def public(row,db,user):
    """Project a job and owned input with current binding and read-retry permissions."""
    v=unpack(row);active=False
    try:current_for(db,v);active=True
    except (BridgeError,OSError,ValueError):pass
    input_value=m._view(m._get(db,v['input_id'],'input',user,creator_only=True)) if v.get('input_id') else None
    return {'id':row.id,'version':row.version,'recording_id':v['recording_id'],'created_at':row.created_at,'updated_at':v['updated_at'],'deadline_at':datetime.fromtimestamp(v['deadline'],timezone.utc).isoformat(),'state':v['state'],'phase':v['phase'],
            'provider':{'name':'synthetic_fixture' if v['mode']=='synthetic_fixture' else 'dws_minutes','mode':v['mode'],'verified':v['provider_verified']},'source':{'audio_sha256':v['audio_sha256'],'byte_size':v['byte_size']},'remote':{'task_uuid':v.get('remote_task_uuid')},'input_id':v.get('input_id'),'input':input_value,'review_required':True,
            'source_chain':{'provider':'synthetic_fixture' if v['mode']=='synthetic_fixture' else 'dws_minutes','audio_sha256':v['audio_sha256'],'remote_id_origin':('synthetic_fixture' if v['mode']=='synthetic_fixture' else 'upload_response') if v.get('remote_task_uuid') else 'unknown','upload_attempt_id':v.get('upload_attempt_id'),'upload_outcome':v.get('upload_outcome','not_started'),'account_binding_verified':active,'account_binding_scope':'local_authorization_only','remote_ownership_verified':False,'upload_attempts':v.get('upload_attempts'),'complete_attempts':v.get('complete_attempts')},
            'transcript':{'completeness':'full' if v.get('input_id') else 'unknown','origin':'synthetic_fixture' if v['mode']=='synthetic_fixture' and v.get('input_id') else ('provider' if v.get('input_id') else 'unknown'),'pages':v.get('pages')},
            'error':{'code':v['code'],'message':v.get('message','转写尚未完成，请保留当前任务并核查')} if v.get('code') else None,'remote_outcome_unknown':v.get('remote_outcome_unknown',False),'read_attempts':v['read_attempts'],
            'retry':{'allowed':active and may_read(v),'kind':'read_only' if active and may_read(v) else None,'not_before':datetime.fromtimestamp(v['next_read_at'],timezone.utc).isoformat() if v.get('next_read_at') else None},
            'allowed_actions':{'refresh':True,'cancel':v['state'] not in ('succeeded','needs_review','failed','cancelled','blocked'),'resume_read':active and may_read(v) and v['state'] in ('pending','unknown')}}

def update(db,row,value,**changes):
    """Apply a versioned job update, preserving unknown outcomes for reserved uploads."""
    if value.get('upload_reserved') and changes.get('state') in TERMINAL and value.get('upload_outcome')!='complete' and changes.get('upload_outcome')!='complete':changes['upload_outcome']='unknown'
    value.update(changes,updated_at=now());m._cas(db,row,row.version,value)

def stop(db,row,value,state,code,message,**fields):
    """Persist a stopped job state and its audit entry in one commit."""
    update(db,row,value,state=state,code=code,message=message,**fields)
    m._audit(db,'asr_job_'+state,value['created_by'],row.id,details={'code':code,'phase':value['phase']})
    db.commit()

def emit(row,value,control):
    """Publish the job's existing signed attempt to the private worker spool."""
    publish(root()/'requests'/(value['pending']['attempt_id']+'.json'),signed(value['pending'],control['key']))

def reserve(db,row,value,control):
    """Commit a deterministic upload or read attempt before publishing it to the worker."""
    action=value['phase'];number=1 if action=='upload' else value['read_attempts']+1
    if action=='upload' and value.get('upload_reserved'):raise BridgeError('ASR_UPLOAD_OUTCOME_UNKNOWN')
    attempt=hashlib.sha256((row.id+':'+action+':'+str(number)).encode()).hexdigest()[:32]
    request={k:control[k] for k in ('instance_id','generation','binding_id','profile_ref','leader_id')}
    request.update(version=1,job_id=row.id,recording_id=value['recording_id'],resource_id=value.get('remote_task_uuid') or 'asr-provider',action=action,attempt_id=attempt,expires_at=min(int(time.time())+(120 if action=='upload' else 60),value['deadline']),audio_sha256=value['audio_sha256'],byte_size=value['byte_size'],mime_type=value['mime_type'],read_number=number if action=='read' else 0)
    fields={'pending':request,'state':'processing','code':None,'message':None,'read_resume_allowed':False}
    if action=='upload':fields.update(upload_reserved=True,upload_attempt_id=attempt,upload_outcome='unknown')
    else:fields.update(read_attempts=number)
    # Persist the reservation first: a publication failure must reuse this attempt.
    update(db,row,value,**fields);m._audit(db,'asr_'+action+'_reserved',value['created_by'],row.id,details={'attempt_id':attempt});db.commit()
    try:emit(row,value,control)
    except OSError:pass  # same durable request is republished; never a new upload

def import_result(db,row,value,result,user,control):
    """Verify transcript provenance and atomically attach an input to the recording."""
    from app.leader_console import audio_path
    from app.dws_import import actions
    from app.person_resolution import enrich
    recording=m._get(db,value['recording_id'],'leader_recording',user,creator_only=True);rv=unpack(recording)
    if rv.get('sha256')!=value['audio_sha256'] or rv.get('input_id'):raise BridgeError('ASR_RECORDING_CHANGED')
    path=audio_path(recording,rv)
    if hashlib.sha256(path.read_bytes()).hexdigest()!=value['audio_sha256']:raise BridgeError('ASR_RECORDING_CHANGED')
    transcript=result.get('transcript');metadata=result.get('metadata')
    if type(transcript) is not dict or type(metadata) is not dict or metadata.get('resource_id')!=value['remote_task_uuid'] or transcript.get('pagination_complete') is not True or transcript.get('endpoint_exhausted') is not True:raise BridgeError('ASR_TRANSCRIPT_UNVERIFIED')
    body=transcript.get('text')
    if type(body) is not str or not body.strip() or len(body)>10000 or type(transcript.get('pages')) is not int or not 1<=transcript['pages']<=5:raise BridgeError('ASR_TRANSCRIPT_UNVERIFIED')
    # Serialize import and recheck binding after file/provider validation to close races.
    db.commit();db.execute(text('BEGIN IMMEDIATE'));db.refresh(row);value=unpack(row)
    if value['state']!='processing':db.rollback();return
    current,_,user=current_for(db,value)
    if current['generation']!=control['generation']:raise BridgeError('ASR_BINDING_REVOKED')
    recording=m._get(db,value['recording_id'],'leader_recording',user,creator_only=True);rv=unpack(recording)
    if rv.get('input_id') or rv.get('sha256')!=value['audio_sha256']:raise BridgeError('ASR_RECORDING_CHANGED')
    input_body=m.NewInput(idempotency_key='asr-input-'+row.id,text=body,entered_at=now(),source_type='manual_text',source_id='asr-job:'+row.id,source_ref='asr-job:'+row.id,transcript_status='provided',transcript_completeness='full')
    created=m.create_text_input(input_body,user,db,commit=False);draft=m._get(db,created['id'],'input',user,creator_only=True);iv=unpack(draft)
    iv.update(actions=enrich(db,user,actions(body,iv['entered_at'])),recording_id=recording.id,asr_job_id=row.id,transcript_origin='synthetic_fixture' if value['mode']=='synthetic_fixture' else 'provider',transcription_provider='synthetic_fixture' if value['mode']=='synthetic_fixture' else 'dws_minutes',source_authenticity='synthetic_asr_response' if value['mode']=='synthetic_fixture' else 'dws_live_asr_read',provider_pagination_complete=True,provider_completeness_verified=False,recording_time_verified=False,audio_sha256=value['audio_sha256'],provider_task_uuid=value['remote_task_uuid'])
    m._cas(db,draft,draft.version,iv)
    incomplete=any(a.get('category') not in ('execution','report','confirmation','query') or a.get('category')!='query' and a.get('person_resolution',{}).get('status')!='unique' or a.get('due_text') and not a.get('due_at') or a.get('category')=='execution' and not a.get('due_at') for a in iv['actions'])
    state='needs_review' if incomplete else 'succeeded'
    rv.update(input_id=draft.id,transcript_origin=iv['transcript_origin'],transcription_state=state,asr_job_id=row.id,updated_at=now());m._cas(db,recording,recording.version,rv)
    update(db,row,value,state=state,phase='import',input_id=draft.id,pages=transcript['pages'],pending=None,code=None,message=None,read_resume_allowed=False)
    m._audit(db,'asr_transcript_imported',user,row.id,details={'input_id':draft.id,'origin':iv['transcript_origin'],'manual_approval_required':True});db.commit()

def reconcile(db,row,value,control,cfg,user):
    """Consume a bound signed result or republish the same unexpired attempt."""
    request=value['pending'];path=root()/'results'/(request['attempt_id']+'.json')
    if not path.exists():
        if time.time()>=request['expires_at']:
            return stop(db,row,value,'unknown','ASR_'+request['action'].upper()+'_OUTCOME_UNKNOWN','上次操作结果未知；未重传音频',remote_outcome_unknown=request['action']=='upload',read_resume_allowed=False,pending=None,next_read_at=int(time.time())+cfg['read_interval'])
        try:emit(row,value,control)
        except OSError:pass
        return
    result=verified(read_private(path,131072),control['key'])
    if result.get('request')!=request or result.get('mode')!=value['mode']:raise BridgeError('ASR_RESULT_BINDING_MISMATCH')
    status=result.get('status')
    if status=='complete' and request['action']=='upload':
        task=result.get('task_uuid')
        if type(task) is not str or not IDS.fullmatch(task) or result.get('size_bytes')!=value['byte_size'] or result.get('verified') is not True:raise BridgeError('ASR_UPLOAD_UNVERIFIED')
        update(db,row,value,remote_task_uuid=task,upload_outcome='complete',upload_attempts=result.get('upload_attempts'),complete_attempts=result.get('complete_attempts'),state='queued',phase='read',pending=None,next_read_at=int(time.time())+cfg['initial_read_delay'],remote_outcome_unknown=False,code=None);db.commit();return
    if status=='complete' and request['action']=='read':return import_result(db,row,value,result,user,control)
    if status=='pending' and request['action']=='read' and result.get('retryable') is True and result.get('evidence')=='explicit_provider_pending' and result.get('task_uuid')==value['remote_task_uuid']:
        if value['read_attempts']>=value['read_limit']:return stop(db,row,value,'failed','ASR_READ_BUDGET_EXHAUSTED','已达只读查询预算，未重传音频',pending=None)
        update(db,row,value,state='pending',pending=None,next_read_at=int(time.time())+cfg['read_interval'],read_resume_allowed=True,code='ASR_PROVIDER_PENDING',message='有明确转写处理中证据，等待同一对象的有界只读查询');db.commit();return
    code=result.get('code','ASR_PROVIDER_FAILED')
    if type(code) is not str or not re.fullmatch('[A-Z_]{1,100}',code):code='ASR_PROVIDER_FAILED'
    unknown=request['action']=='upload' or status=='unknown'
    fields={}
    if request['action']=='upload' and type(result.get('task_uuid')) is str and IDS.fullmatch(result['task_uuid']):fields.update(remote_task_uuid=result['task_uuid'],upload_attempts=result.get('upload_attempts'),complete_attempts=result.get('complete_attempts'))
    stop(db,row,value,'unknown' if unknown else 'failed',code,'远端结果未知，未重新上传' if unknown else '转写未完成，未生成指令草稿',pending=None,remote_outcome_unknown=request['action']=='upload',read_resume_allowed=False,next_read_at=int(time.time())+cfg['read_interval'],**fields)

def tick():
    """Refresh the binding lease and advance eligible jobs within durable attempt limits."""
    from app.binding_lease import refresh
    refresh()
    with Session() as db:
        rows=list(db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='asr_job').order_by(Record.created_at)))
        for row in rows:
            value=unpack(row)
            if value['state'] in TERMINAL:continue
            try:
                control,cfg,user=current_for(db,value)
                if time.time()>=value['deadline']:
                    stop(db,row,value,'unknown' if value.get('upload_reserved') and value.get('upload_outcome')!='complete' else 'failed','ASR_JOB_EXPIRED','转写期限已到，未重新上传',remote_outcome_unknown=bool(value.get('upload_reserved') and value.get('upload_outcome')!='complete'));continue
                if value.get('pending'):reconcile(db,row,value,control,cfg,user);return
                if value['phase']=='read' and time.time()<value.get('next_read_at',0):continue
                if value['phase']=='read' and value['read_attempts']>=value['read_limit']:stop(db,row,value,'failed','ASR_READ_BUDGET_EXHAUSTED','只读查询预算已用尽');continue
                from app.bridge_protocol import spool
                heartbeat=verified(read_private(spool(settings.state_dir)/'heartbeat.json',8192),control['key'])
                if heartbeat.get('generation')!=control['generation'] or heartbeat.get('expires_at',0)<=time.time():continue
                reserve(db,row,value,control);return
            except (BridgeError,OSError,m.HTTPException,ValueError,KeyError) as error:
                db.rollback();db.refresh(row);value=unpack(row)
                code=error.code if isinstance(error,BridgeError) else 'ASR_LOCAL_VALIDATION_FAILED'
                stop(db,row,value,'unknown' if value.get('upload_reserved') and value.get('upload_outcome')!='complete' else 'blocked',code,'来源绑定或本机状态未满足；未重新上传',remote_outcome_unknown=bool(value.get('upload_reserved') and value.get('upload_outcome')!='complete'))

def register(app,*,auth):
    """Install authenticated leader routes for transcription jobs and read-only recovery."""
    prefix='/api/v1/leader'

    @app.get(prefix+'/transcription-jobs')
    def jobs(recording_id:str|None=None,user=Depends(auth),db=Depends(m.dbdep)):
        """List the caller's ASR jobs, optionally restricted to one recording."""
        from app.leader_console import own_rows
        values=own_rows(db,user,('asr_job',))
        return {'items':[public(r,db,user) for r in values if not recording_id or unpack(r)['recording_id']==recording_id]}

    @app.get(prefix+'/transcription-jobs/{identifier}')
    def job(identifier:str,user=Depends(auth),db=Depends(m.dbdep)):
        """Return one leader-owned transcription job with current capabilities."""
        m._leader(user);return public(m._get(db,identifier,'asr_job',user,creator_only=True),db,user)

    @app.post(prefix+'/recordings/{identifier}/transcription-jobs')
    def create(identifier:str,body:CreateJob,user=Depends(auth),db=Depends(m.dbdep)):
        """Create or recover a recording's job after consent, binding and duplicate checks."""
        from app.leader_console import audio_path,own_rows
        from app.dws_import import bound
        m._leader(user);db.commit();db.execute(text('BEGIN IMMEDIATE'));recording=m._get(db,identifier,'leader_recording',user,creator_only=True);rv=unpack(recording);path=audio_path(recording,rv)
        key,signature,replay=m._request(db,user,'asr-create:'+identifier,body)
        if replay:return public(m._get(db,replay['id'],'asr_job',user,creator_only=True),db,user)
        # An unresolved upload blocks a new job even when its prior job is terminal.
        existing=own_rows(db,user,('asr_job',))
        for old in existing:
            saved=unpack(old)
            if saved['recording_id']==identifier:return m._finish(db,key,signature,public(old,db,user))
            if saved['audio_sha256']==rv['sha256'] and saved.get('remote_outcome_unknown'):m.fail('ASR_UPLOAD_OUTCOME_UNRESOLVED',409)
            if saved['audio_sha256']==rv['sha256'] and saved['state'] in ('queued','processing','pending','unknown'):m.fail('ASR_DUPLICATE_AUDIO_ACTIVE',409)
        if rv.get('input_id'):m.fail('RECORDING_ALREADY_IMPORTED',409)
        try:control,cfg=configuration()
        except (BridgeError,OSError,ValueError):m.fail('ASR_PROVIDER_NOT_CONFIGURED',409)
        try:bound(db,user,control)
        except BridgeError:m.fail('ASR_ACCOUNT_NOT_BOUND',403)
        cap=capability()
        if not cap['enabled']:m.fail('ASR_PROVIDER_NOT_VERIFIED',409)
        if cfg['mode']=='live_dws' and not body.remote_upload_consent:m.fail('REMOTE_UPLOAD_CONFIRMATION_REQUIRED')
        if cfg['allowed_audio_sha256'] and rv['sha256'] not in cfg['allowed_audio_sha256']:m.fail('ASR_AUDIO_OUTSIDE_SCOPE',403)
        if cfg.get('live_trial') and any(unpack(old).get('generation')==control['generation'] for old in existing):m.fail('ASR_TRIAL_UPLOAD_BUDGET_EXHAUSTED',409)
        if hashlib.sha256(path.read_bytes()).hexdigest()!=rv['sha256']:m.fail('AUDIO_FILE_UNAVAILABLE',409)
        if recording.version!=body.version:m.fail('VERSION_CONFLICT',409)
        value={k:control[k] for k in ('instance_id','generation','binding_id','profile_ref','leader_id')}
        value.update(created_by=m.actor(user),recording_id=identifier,audio_sha256=rv['sha256'],byte_size=rv['byte_size'],mime_type=rv['mime_type'],mode=cfg['mode'],provider_verified=cfg['verified'] if cfg['mode']=='live_dws' else False,state='queued',phase='upload',updated_at=now(),deadline=min(int(time.time())+cfg['job_ttl'],control['expires_at']),remote_task_uuid=None,upload_reserved=False,upload_outcome='not_started',remote_outcome_unknown=False,pending=None,input_id=None,read_attempts=0,read_limit=cfg['read_limit'],next_read_at=0,read_resume_allowed=False,code=None,message=None)
        row=m._new(db,'asr_job',value,hashlib.sha256(canonical([m.ORG,user['id'],identifier,rv['sha256']])).hexdigest());rv.update(asr_job_id=row.id,transcription_state='queued',updated_at=now());m._cas(db,recording,body.version,rv);m._audit(db,'asr_job_created',user,row.id,details={'mode':cfg['mode'],'audio_sha256':rv['sha256'],'remote_upload_consent':body.remote_upload_consent})
        return m._finish(db,key,signature,public(row,db,user))

    @app.post(prefix+'/transcription-jobs/{identifier}/cancel')
    def cancel(identifier:str,body:Versioned,user=Depends(auth),db=Depends(m.dbdep)):
        """Cancel the local job without assuming an issued remote operation was undone."""
        m._leader(user);row=m._get(db,identifier,'asr_job',user,creator_only=True);key,signature,replay=m._request(db,user,'asr-cancel:'+identifier,body)
        if replay:return public(row,db,user)
        db.commit();db.execute(text('BEGIN IMMEDIATE'));db.refresh(row);v=unpack(row)
        if row.version!=body.version:m.fail('VERSION_CONFLICT',409)
        if v['state'] in ('succeeded','needs_review','failed','cancelled','blocked'):m.fail('ASR_JOB_TERMINAL',409)
        try:
            control,_,_=current_for(db,v)
            if v.get('pending'):publish(root()/'cancel'/(v['pending']['attempt_id']+'.json'),signed(v['pending'],control['key']))
        except BridgeError:pass  # revoked/expired workers already fail closed
        except OSError:db.rollback();m.fail('ASR_CANCEL_NOT_CONFIRMED',503)
        update(db,row,v,state='cancelled',code='ASR_LOCAL_CANCELLED',message='本地已取消；已发出操作的远端结果不会被假定撤销',remote_outcome_unknown=bool(v.get('upload_reserved') and v.get('upload_outcome')!='complete'),read_resume_allowed=False)
        m._audit(db,'asr_job_cancelled',user,row.id);return m._finish(db,key,signature,public(row,db,user))

    @app.post(prefix+'/transcription-jobs/{identifier}/resume-read')
    def resume(identifier:str,body:Versioned,user=Depends(auth),db=Depends(m.dbdep)):
        """Queue another read only when current binding and explicit pending evidence allow it."""
        m._leader(user);row=m._get(db,identifier,'asr_job',user,creator_only=True);key,signature,replay=m._request(db,user,'asr-resume-read:'+identifier,body)
        if replay:return public(row,db,user)
        v=unpack(row)
        try:current_for(db,v)
        except (BridgeError,OSError):m.fail('ASR_BINDING_REVOKED',409)
        if row.version!=body.version:m.fail('VERSION_CONFLICT',409)
        if v['state'] not in ('pending','unknown') or not may_read(v):m.fail('ASR_READ_RESUME_NOT_ALLOWED',409)
        update(db,row,v,state='queued',phase='read',pending=None,code=None,message=None,read_resume_allowed=False);m._audit(db,'asr_read_resumed',user,row.id);return m._finish(db,key,signature,public(row,db,user))
