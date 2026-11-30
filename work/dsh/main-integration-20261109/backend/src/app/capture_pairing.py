"""Single-use, explicitly owner-approved external capture routes.
These routes delegate recording capture only, never a general authenticated session.
Capabilities are ephemeral private identity rows stripped from business backups.
Consume the upload attempt before reading bytes; query unknown writes without replay."""
from app import platform_fs as pfs
import copy,hashlib,json,os,re,secrets
from datetime import datetime,timedelta,timezone
from fastapi import Depends,Request,BackgroundTasks
from fastapi.responses import FileResponse,JSONResponse
from pydantic import Field
from sqlalchemy import select,text
from app import demo_mvp as m,personal_auth as a
from app.models import Record,now
from app.service import unpack
from app.directory_recipients import RecipientKeyed
from app.recording_management import active
from app.personal_policy import FEATURES

COOKIE='__Host-a1_capture';CSRF='__Host-a1_capture_csrf'
def capability_enabled():
    """Return whether policy explicitly enables external capture pairing."""
    return FEATURES.get('external_capture_pairing') is True
def require_enabled():
    """Reject capture access when the feature flag is disabled."""
    if not capability_enabled():m.fail('CAPTURE_PAIRING_DISABLED',403)

UUID=r'[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}'
def utc():
    """Return the current timezone-aware UTC clock."""
    return datetime.now(timezone.utc)
def expired(v):
    """Return whether a stored ISO expiry has passed."""
    return datetime.fromisoformat(v)<=utc()
def update(db,row,value):
    """Apply a pairing or recording payload with record-version protection."""
    m._cas(db,row,row.version,value)
def one(db,kind,ident=None,dedup=None):
    """Find one organization-scoped record by ID or deduplication key and kind."""
    stmt=select(Record).where(Record.organization_id==m.ORG,Record.kind==kind)
    return db.scalar(stmt.where(Record.id==ident) if ident else stmt.where(Record.dedup==dedup))
def required(row):
    """Decode a required capability record or report it unavailable."""
    if row is None:m.fail('CAPTURE_PAIR_UNAVAILABLE',404)
    return unpack(row)
def owner(db,req):
    """Authenticate the owner and return policy plus the matching personal session."""
    cfg,p=a.policy();a.authenticate(db,req,m.settings.instance_id)
    row=one(db,'personal_session',dedup=a.sha(req.cookies.get(a.SESSION,'')))
    return cfg,p,row

def check_pair(db,pair,*,capture=True):
    """Validate pairing scope, revocation and, for capture, parent-session and lease expiry."""
    if capture:require_enabled()
    v=required(pair);cfg,p=a.policy()
    if any(v.get(k)!=p[k] for k in ('generation','configuration_sha256','owner_scope_sha256','instance_id')):m.fail('CAPTURE_OWNER_SESSION_INVALID',401)
    if v['state']=='revoked':m.fail('CAPTURE_PAIR_REVOKED',403)
    if capture:
        parent=one(db,'personal_session',v['parent_session_id']);pv=unpack(parent) if parent else {}
        if not parent or pv.get('revoked') is not False or expired(pv['expires_at']) or pv.get('generation')!=p['generation'] or pv.get('owner_sha256')!=a.sha(cfg['owner_user_id']) or pv.get('organization_id')!=cfg['organization_id'] or pv.get('instance_id')!=p['instance_id']:m.fail('CAPTURE_OWNER_SESSION_INVALID',401)
        deadline=v.get('lease_expires_at') if v['state'] not in ('waiting_claim','waiting_approval') else v['expires_at']
        if not deadline or expired(deadline):m.fail('CAPTURE_PAIR_EXPIRED',401)
    return v

def auth_capture(db,req):
    """Authenticate the capture lease and enforce double-submit and hashed CSRF checks."""
    require_enabled()
    token=req.cookies.get(COOKIE,'')
    if not token or len(token)>256:m.fail('CAPTURE_AUTH_REQUIRED',401)
    lease=one(db,'capture_lease',dedup=a.sha(token));lv=required(lease)
    pair=one(db,'capture_pairing',lv['pair_id']);v=check_pair(db,pair)
    if v.get('lease_id')!=lease.id:m.fail('CAPTURE_AUTH_REQUIRED',401)
    if req.method not in ('GET','HEAD'):
        csrf=req.cookies.get(CSRF,'');header=req.headers.get('X-CSRF-Token','')
        if not csrf or len(csrf)>256 or not secrets.compare_digest(csrf,header) or a.sha(csrf)!=lv.get('csrf_sha256'):m.fail('CSRF_REQUIRED',403)
    return pair,v,lease,lv

def public(db,row):
    """Project pairing status and recipient validity without exposing capture credentials."""
    from app.directory_recipients import public as recipient
    v=required(row);state=v['state']
    enabled=capability_enabled()
    if not enabled and state!='revoked':state='disabled'
    elif state!='revoked':
        try:check_pair(db,row)
        except m.HTTPException:state='expired'
    return {'id':row.id,'version':row.version,'state':state,'stored_state':v['state'],'capability_enabled':enabled,'expires_at':v['expires_at'],'lease_expires_at':v.get('lease_expires_at'),'verification_code':v.get('verification_code'),'recording_id':v.get('recording_id'),'recipient_selection':recipient(db,v.get('recipient_selection'))}

def limited(db,pair):
    """Return only minimal recording metadata permitted to the external capture client."""
    v=unpack(pair);ident=v.get('recording_id')
    if not ident:return None
    row=one(db,'leader_recording',ident);rv=required(row)
    return {'id':row.id,'version':row.version,'mime_type':rv['mime_type'],'audio_saved':bool(rv.get('sha256')),'requires_owner_confirmation':not bool(rv.get('capture_confirmed_at'))}

def commit(db,guard):
    """Recheck policy, caller guard and directory authorization before committing."""
    from app.personal_policy import authorization_commit
    with authorization_commit(m.settings.state_dir):
        a.policy();guard()
        from app.enterprise_directory import validate_write_guard
        from app.directory_provider import DirectoryError
        try:validate_write_guard(db)
        except DirectoryError as error:m.fail(str(error),409)
        db.commit()

def idem(db,scope,key,body):
    """Validate a scoped capture idempotency key and return any saved pairing reference."""
    digest=a.sha(scope+'\0'+key);signature=a.sha(m.canonical(body));row=one(db,'capture_idempotency',dedup=digest)
    if row and unpack(row)['signature']!=signature:m.fail('IDEMPOTENCY_CONFLICT',409)
    return digest,signature,unpack(row).get('pair_id') if row else None

def saved_idem(db,key,sig,pair):
    """Save a capture mutation's signature and pairing reference without committing."""
    m._new(db,'capture_idempotency',{'signature':sig,'pair_id':pair.id},key)
def owner_pair(db,req,ident):
    """Load a pairing only within the authenticated owner's instance and policy scope."""
    cfg,p,parent=owner(db,req);row=one(db,'capture_pairing',ident);v=required(row)
    if v['owner_scope_sha256']!=p['owner_scope_sha256'] or v['instance_id']!=p['instance_id']:m.fail('CAPTURE_PAIR_UNAVAILABLE',404)
    return row,v,cfg,p,parent

def external_path(method,path):
    """Identify the narrow set of routes allowed to an external capture client."""
    return (method=='POST' and path in ('/api/v1/capture/claim','/api/v1/capture/recordings') or method=='GET' and path=='/api/v1/capture/session' or method=='PUT' and re.fullmatch('/api/v1/capture/recordings/'+UUID+'/audio',path) is not None)

class PairCreate(RecipientKeyed):"""Accept an optional version-bound recipient selection for a new capture pair.""";pass
class Version(m.Keyed):"""Require a current version and idempotency key for pairing mutations.""";version:int=Field(ge=1)
class Approve(Version):"""Require the six-digit verification code when approving a claimed pairing.""";verification_code:str=Field(pattern=r'^\d{6}$')
class Claim(m.Strict):"""Validate the human-readable pairing code presented by an external client.""";pair_code:str=Field(pattern=r'^[A-Z2-9]{5}-[A-Z2-9]{5}$')
class Create(m.Keyed):
    """Validate metadata for the single recording created under a capture pair."""
    pair_id:str=Field(pattern='^'+UUID+'$')
    title:str=Field(min_length=1,max_length=200)
    filename:str=Field(min_length=1,max_length=200)
    mime_type:str=Field(min_length=1,max_length=100)
    duration_ms:int|None=Field(default=None,ge=0,le=3600000)
class Confirm(RecipientKeyed):
    """Require the saved audio hash and version for owner confirmation of capture."""
    version:int=Field(ge=1)
    audio_sha256:str=Field(pattern=r'^[a-f0-9]{64}$')

def register(app,*,auth):
    """Install owner pairing management and narrowly scoped external capture routes."""
    @app.post('/api/v1/leader/capture-pairs')
    def create_pair(body:PairCreate,req:Request,user=Depends(auth),db=Depends(m.dbdep)):
        """Create a short-lived pairing and bind any explicit recipient under owner scope."""
        require_enabled()
        db.execute(text('BEGIN IMMEDIATE'));cfg,p,parent=owner(db,req)
        k,s,prior=idem(db,'pair-create:'+p['owner_scope_sha256'],body.idempotency_key,body.model_dump())
        if prior:
            row=one(db,'capture_pairing',prior);v=check_pair(db,row)
            return {'pair':public(db,row),'pair_code':v['pair_code'],'external_url':cfg['public_origin']+'/capture/'}
        from app.directory_recipients import bind
        from app.enterprise_directory import row_control,current
        selected=bind(db,body.recipient_selection) if body.recipient_selection else None;context=None
        if row_control(db) is not None:
            _,_,cv,snapshot=current(db);context={'roster_revision':snapshot['roster_revision'],'authorization_revision':cv['authorization_revision']}
        code=''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(10));code=code[:5]+'-'+code[5:]
        v={k:p[k] for k in ('generation','configuration_sha256','owner_scope_sha256','instance_id')}
        v.update(state='waiting_claim',expires_at=a.stamp(120),lease_expires_at=None,parent_session_id=parent.id,pair_code=code,recipient_selection=selected,directory_context=context,created_by=m.actor(user),recording_id=None,lease_id=None,verification_code=None)
        row=m._new(db,'capture_pairing',v,a.sha(code));saved_idem(db,k,s,row);m._audit(db,'capture_pair_created',user,row.id)
        result={'pair':public(db,row),'pair_code':code,'external_url':cfg['public_origin']+'/capture/'}
        commit(db,lambda:check_pair(db,row));return result

    @app.get('/api/v1/leader/capture-pairs/{identifier}')
    def get_pair(identifier:str,req:Request,user=Depends(auth),db=Depends(m.dbdep)):
        """Return the authenticated owner's pairing status."""
        row,*_=owner_pair(db,req,identifier);return {'pair':public(db,row)}

    @app.post('/api/v1/leader/capture-pairs/{identifier}/approve')
    def approve(identifier:str,body:Approve,req:Request,user=Depends(auth),db=Depends(m.dbdep)):
        """Approve the claimed code and bound its lease by the parent session and ten minutes."""
        require_enabled()
        db.execute(text('BEGIN IMMEDIATE'));row,v,cfg,p,parent=owner_pair(db,req,identifier)
        k,s,prior=idem(db,'pair-approve:'+identifier,body.idempotency_key,body.model_dump());check_pair(db,row)
        if prior:return {'pair':public(db,row)}
        if row.version!=body.version:m.fail('VERSION_CONFLICT',409)
        if v['parent_session_id']!=parent.id or v['state']!='waiting_approval' or not secrets.compare_digest(v['verification_code'] or '',body.verification_code):m.fail('CAPTURE_APPROVAL_INVALID',409)
        v.update(state='ready',lease_expires_at=min(datetime.fromisoformat(unpack(parent)['expires_at']),utc()+timedelta(seconds=600)).isoformat());update(db,row,v);saved_idem(db,k,s,row);m._audit(db,'capture_pair_approved',user,row.id)
        result={'pair':public(db,row)};commit(db,lambda:check_pair(db,row));return result

    @app.post('/api/v1/leader/capture-pairs/{identifier}/revoke')
    def revoke(identifier:str,body:Version,req:Request,user=Depends(auth),db=Depends(m.dbdep)):
        """Idempotently revoke an owner-scoped pairing with version protection."""
        db.execute(text('BEGIN IMMEDIATE'));row,v,*_=owner_pair(db,req,identifier)
        k,s,prior=idem(db,'pair-revoke:'+identifier,body.idempotency_key,body.model_dump())
        if prior:return {'pair':public(db,row)}
        if row.version!=body.version:m.fail('VERSION_CONFLICT',409)
        v.update(state='revoked');update(db,row,v);saved_idem(db,k,s,row);m._audit(db,'capture_pair_revoked',user,row.id)
        result={'pair':public(db,row)};commit(db,lambda:owner(db,req));return result

    @app.post('/api/v1/capture/claim')
    def claim(body:Claim,req:Request,db=Depends(m.dbdep)):
        """Consume an unclaimed code and issue capture-only cookies pending owner approval."""
        require_enabled()
        # Persist rate accounting even for invalid codes, independently of claim CAS.
        db.execute(text('BEGIN IMMEDIATE'));a.rate(db,req,'capture-claim',10);db.commit()
        db.execute(text('BEGIN IMMEDIATE'));row=one(db,'capture_pairing',dedup=a.sha(body.pair_code));v=check_pair(db,row)
        if v['state']!='waiting_claim':m.fail('CAPTURE_CODE_ALREADY_CLAIMED',409)
        token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(24)
        lease=m._new(db,'capture_lease',{'pair_id':row.id,'csrf_sha256':a.sha(csrf)},a.sha(token))
        v.update(state='waiting_approval',verification_code=f'{secrets.randbelow(1000000):06d}',lease_id=lease.id);update(db,row,v)
        result={'pair_id':row.id,'state':v['state'],'verification_code':v['verification_code'],'expires_at':v['expires_at'],'csrf_token':csrf}
        commit(db,lambda:check_pair(db,row));response=JSONResponse(result)
        response.set_cookie(COOKIE,token,max_age=720,secure=True,httponly=True,samesite='strict',path='/')
        response.set_cookie(CSRF,csrf,max_age=720,secure=True,samesite='strict',path='/');return response

    @app.get('/api/v1/capture/session')
    def session(req:Request,db=Depends(m.dbdep)):
        """Return the capture lease's current pairing state and limited recording view."""
        row,v,_,_=auth_capture(db,req)
        return {'pair_id':row.id,'state':v['state'],'verification_code':v['verification_code'],'expires_at':v.get('lease_expires_at') or v['expires_at'],'recording':limited(db,row)}

    @app.post('/api/v1/capture/recordings')
    def create(body:Create,req:Request,db=Depends(m.dbdep)):
        """Create the pair's sole recording, blocked until explicit owner confirmation."""
        from app.leader_console import MIMES
        db.execute(text('BEGIN IMMEDIATE'));pair,v,lease,lv=auth_capture(db,req)
        if pair.id!=body.pair_id:m.fail('CAPTURE_PAIR_UNAVAILABLE',404)
        k,s,prior=idem(db,'capture-create:'+pair.id,body.idempotency_key,body.model_dump())
        if prior:return limited(db,pair)
        if v['state']!='ready':m.fail('CAPTURE_RECORDING_ALREADY_CREATED' if v.get('recording_id') else 'CAPTURE_PAIR_NOT_APPROVED',409)
        mime=body.mime_type.split(';')[0].strip().lower()
        if mime not in MIMES:m.fail('AUDIO_MIME_UNSUPPORTED',422)
        m.nonblank(body.title);m.nonblank(body.filename)
        value=body.model_dump(exclude={'idempotency_key','pair_id'});value.update(mime_type=mime,state='draft',byte_size=None,sha256=None,created_by=copy.deepcopy(v['created_by']),updated_at=now(),transcription_state='not_configured',transcript_origin=None,input_id=None,validation_scope='workbench',recipient_selection=copy.deepcopy(v.get('recipient_selection')),directory_context=copy.deepcopy(v.get('directory_context')),capture_pair_id=pair.id,capture_owner_confirmation_required=True,workflow={'state':'blocked','phase':None,'code':'CAPTURE_OWNER_CONFIRMATION_REQUIRED','deadline_at':None,'evidence_kind':'not_requested'})
        from app.synthetic_validation import isolated
        if isolated(db):value['validation_scope']='isolated_synthetic_directory'
        row=m._new(db,'leader_recording',value);v.update(recording_id=row.id,state='recording_created');update(db,pair,v);saved_idem(db,k,s,pair)
        m._audit(db,'capture_recording_created',a.user(a.policy()[0]),row.id)
        result=limited(db,pair);commit(db,lambda:auth_capture(db,req));return result

    @app.put('/api/v1/capture/recordings/{identifier}/audio')
    async def upload(identifier:str,req:Request,db=Depends(m.dbdep)):
        """Consume one upload attempt, save validated audio and recheck the lease before commit."""
        from app.leader_console import MIMES,MAX_BYTES,audio_dir,magic
        db.execute(text('BEGIN IMMEDIATE'));pair,v,lease,lv=auth_capture(db,req)
        if v.get('recording_id')!=identifier:m.fail('NOT_FOUND',404)
        if v['state']!='recording_created':m.fail('CAPTURE_UPLOAD_SAVED' if v['state'] in ('uploaded','confirmed') else 'CAPTURE_UPLOAD_ALREADY_STARTED',409)
        row=one(db,'leader_recording',identifier);rv=required(row);active(rv)
        mime=req.headers.get('content-type','').split(';')[0].strip().lower()
        if mime not in MIMES or mime!=rv['mime_type']:m.fail('AUDIO_MIME_UNSUPPORTED',422)
        key=req.headers.get('X-A1-Idempotency-Key','')
        if not 8<=len(key)<=100:m.fail('IDEMPOTENCY_KEY_REQUIRED',422)
        try:version=int(req.headers.get('X-A1-Version',''));length=int(req.headers.get('content-length','0'))
        except ValueError:m.fail('INVALID_AUDIO_HEADERS',422)
        if version!=row.version:m.fail('VERSION_CONFLICT',409)
        if length>MAX_BYTES:m.fail('AUDIO_TOO_LARGE',413)
        # Consume the sole attempt before reading bytes; failures require state lookup.
        v.update(state='uploading',upload_key_sha256=a.sha(key));update(db,pair,v)
        commit(db,lambda:auth_capture(db,req))
        folder=audio_dir();temp=folder/('.upload-'+secrets.token_hex(16));size=0;digest=hashlib.sha256();prefix=b''
        try:
            fd=os.open(temp,os.O_CREAT|os.O_EXCL|os.O_WRONLY|pfs.NOFOLLOW,0o600)
            with os.fdopen(fd,'wb') as stream:
                async for chunk in req.stream():
                    size+=len(chunk)
                    if size>MAX_BYTES:m.fail('AUDIO_TOO_LARGE',413)
                    if len(prefix)<32:prefix=(prefix+chunk)[:32]
                    digest.update(chunk);stream.write(chunk)
                stream.flush();os.fsync(stream.fileno())
            if not size:m.fail('AUDIO_EMPTY',422)
            if not magic(prefix,mime):m.fail('AUDIO_FORMAT_INVALID',422)
            # Streaming can outlive approval: reload identity, lease and version before saving.
            db.rollback();db.expire_all();db.execute(text('BEGIN IMMEDIATE'));pair,v,_,_=auth_capture(db,req)
            if v.get('recording_id')!=identifier or v['state']!='uploading' or v.get('upload_key_sha256')!=a.sha(key):m.fail('CAPTURE_UPLOAD_ALREADY_STARTED',409)
            row=one(db,'leader_recording',identifier);rv=required(row);active(rv)
            if row.version!=version:m.fail('VERSION_CONFLICT',409)
            from app.synthetic_validation import approved_audio,require_isolated
            if approved_audio(digest.hexdigest()):require_isolated(db)
            dest=folder/(identifier+'-'+digest.hexdigest()+'.audio')
            os.link(temp,dest)
            rv.update(state='audio_saved',byte_size=size,sha256=digest.hexdigest(),updated_at=now());update(db,row,rv)
            v.update(state='uploaded');update(db,pair,v);m._audit(db,'capture_audio_saved',a.user(a.policy()[0]),row.id,details={'byte_size':size,'sha256':digest.hexdigest(),'requires_owner_confirmation':True})
            result=limited(db,pair);commit(db,lambda:auth_capture(db,req));return result
        finally:temp.unlink(missing_ok=True)

    @app.post('/api/v1/leader/recordings/{identifier}/confirm-capture')
    def confirm(identifier:str,body:Confirm,req:Request,background_tasks:BackgroundTasks,user=Depends(auth),db=Depends(m.dbdep)):
        """Verify owner approval and audio identity before queuing authorized recording processing."""
        require_enabled()
        from app.leader_console import recording_view,audio_path
        from app.recording_workflow import queue_after_audio,run_queued
        db.execute(text('BEGIN IMMEDIATE'));owner(db,req);row=m._get(db,identifier,'leader_recording',user,creator_only=True);rv=unpack(row);active(rv)
        pair,v,*_=owner_pair(db,req,rv.get('capture_pair_id'));check_pair(db,pair,capture=False)
        k,s,replay=m._request(db,user,'confirm-capture:'+identifier,body)
        if replay is not None:return replay
        if row.version!=body.version:m.fail('VERSION_CONFLICT',409)
        if v['state']!='uploaded' or v.get('recording_id')!=row.id or rv.get('capture_owner_confirmation_required') is not True or rv.get('input_id') or rv.get('workflow',{}).get('code')!='CAPTURE_OWNER_CONFIRMATION_REQUIRED':m.fail('CAPTURE_CONFIRMATION_UNAVAILABLE',409)
        if rv.get('sha256')!=body.audio_sha256:m.fail('AUDIO_CONTENT_CONFLICT',409)
        path=audio_path(row,rv)
        if hashlib.sha256(path.read_bytes()).hexdigest()!=body.audio_sha256:m.fail('AUDIO_FILE_UNAVAILABLE',409)
        if body.recipient_selection:
            original=rv.get('recipient_selection') or {}
            if body.recipient_selection.employee_id!=original.get('employee_id'):m.fail('CAPTURE_RECIPIENT_CHANGED',409)
            from app.directory_recipients import bind
            rv['recipient_selection']=bind(db,body.recipient_selection)
            fields=('employee_id','roster_revision','authorization_revision')
            before={k:original[k] for k in fields};after={k:rv['recipient_selection'][k] for k in fields}
            if before!=after:
                rv.setdefault('recipient_history',[]).append({'before':before,'after':after,'at':now(),'actor':m.actor(user)})
                m._audit(db,'recording_recipient_bound',user,row.id,details={'before':before,'after':after})
            rv['directory_context']={k:rv['recipient_selection'][k] for k in ('roster_revision','authorization_revision')}
        elif rv.get('recipient_selection'):
            from app.directory_recipients import bind
            bind(db,rv['recipient_selection'])
        rv.update(capture_owner_confirmation_required=False,capture_confirmed_at=now(),workflow=None);update(db,row,rv)
        transcriber=app.state.recording_transcriber;analyzer=app.state.recording_analyzer
        queued=queue_after_audio(db,user,row,transcriber,analyzer,commit=False)
        v.update(state='confirmed');update(db,pair,v);m._audit(db,'capture_owner_confirmed',user,row.id,details={'automatic_processing_queued':queued})
        result={'recording':recording_view(row,db,user,detail=True),'operation':'capture_confirmed','automatic_processing_queued':queued}
        db.info['capture_commit_guard']=lambda:(require_enabled(),owner(db,req),check_pair(db,pair,capture=False))
        result=m._finish(db,k,s,result)
        # Start processing only after the owner-confirmed transaction has committed.
        if queued:background_tasks.add_task(run_queued,row.id,user,transcriber,analyzer)
        return result
