"""Serve scoped leader views and private local audio intake for the workbench.
Local upload intake does not run ASR; committed audio is queued through recording_workflow.
Native recording routes use the shared DingTalk configuration and download helpers.
Keep creator checks, content hashes and exclusive file publication intact.
"""
from app import platform_fs as pfs
from datetime import datetime,timedelta,timezone
import hashlib
import os
from pathlib import Path
import re
import secrets
from zoneinfo import ZoneInfo

from fastapi import Depends,Request,Query,BackgroundTasks
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from sqlalchemy import select

from app import demo_mvp as m
from app import task_index, task_trend
from app.models import Record,now
from app.service import unpack
from app.config import settings
from app.bridge_protocol import private_dir,safe_path

MAX_BYTES=20*1024*1024
MIMES=('audio/webm','audio/ogg','audio/wav','audio/x-wav','audio/mp4','audio/mpeg')
TZ=ZoneInfo('Asia/Shanghai')

from app.directory_recipients import RecipientKeyed

class RecordingCreate(RecipientKeyed):
    """Validate recording metadata and optional recipient selection before draft creation."""
    title:str=Field(min_length=1,max_length=200)
    filename:str=Field(min_length=1,max_length=200)
    mime_type:str=Field(min_length=1,max_length=100)
    duration_ms:int|None=Field(default=None,ge=0,le=3600000)

class NativeAudio(m.Keyed):
    """Validate a versioned native-media upload request with an idempotency key."""
    version:int=Field(ge=1,strict=True)
    media_id:str=Field(min_length=1,max_length=512,pattern=r'^@',strict=True)

class Transcript(m.Keyed):
    """Validate a versioned manual transcript submission."""
    version:int=Field(ge=1)
    text:str=Field(min_length=1,max_length=10000)

class Upload(m.Keyed):
    """Represent verified upload metadata used to bind the idempotency request signature."""
    version:int=Field(ge=1)
    sha256:str
    size:int
    mime_type:str

def own_rows(db,user,kinds,*,indexed=True,archived=None):
    """Rows created by this leader, optionally narrowed by task_index first.

    The task_index query only supplies candidates: the same Python check below
    decides what is returned on both paths.  shadow_check passes indexed=False
    so its drift comparison does not read the index it is checking.
    archived=False/True adds an active/history filter; None keeps every row.
    """
    m._workspace(user)
    if indexed and task_index.available(db,m.ORG) and set(kinds)<=set(task_index.TASK_KINDS):
        rows=task_index.load_records(db,task_index.select_ids(db,organization_id=m.ORG,kinds=kinds,
                                                             source_kind=m.SOURCE,creator_id=user['id'],
                                                             archived=archived,
                                                             archive_user_id=user['id']))
    else:
        rows=db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind.in_(kinds)).order_by(Record.created_at.desc(),Record.id))
    return [r for r in rows
            if unpack(r).get('source_kind')==m.SOURCE and unpack(r).get('created_by',{}).get('id')==user['id']
            and (archived is None or (m.archive_mark(unpack(r),user) is not None)==archived)]

def boundary(value,end=False):
    """Parse a date filter as a Shanghai day boundary or an aware timestamp."""
    if value is None:return None
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):
        # Date-only filters cover the Shanghai calendar day, including its final microsecond.
        try:return datetime.fromisoformat(value).replace(tzinfo=TZ)+(timedelta(days=1,microseconds=-1) if end else timedelta())
        except ValueError:m.fail('INVALID_DATE_FILTER')
    return m.aware(value)

def updated(value,created):
    """Return the latest known task, progress, review or reply timestamp."""
    stamps=[created,value.get('confirmed_at'),value.get('updated_at')]
    for entry in [*value.get('progress',[]),*value.get('reviews',[]),*value.get('report_history',[])]:
        stamps.extend([entry.get('updated_at'),entry.get('at'),entry.get('submitted_at'),entry.get('reviewed_at')])
    if value.get('reply'):stamps.append(value['reply'].get('submitted_at'))
    return max((s for s in stamps if s),key=lambda s:m.aware(s))

def attention(value):
    """Return overdue, due-soon and blocker flags for active work."""
    flags=[];active=value.get('status') not in ('completed','cancelled')
    if active and value.get('due_at'):
        due=m.aware(value['due_at']);at=datetime.now(timezone.utc)
        if due<at:flags.append('overdue')
        elif due<=at+timedelta(hours=48):flags.append('due_soon')
    if active and value.get('current_blockers',{}).get('state') in ('reported','active','set','blocked','legacy_unresolved'):flags.append('blocked')
    return flags

def source(db,user,value):
    """Resolve creator-scoped input/recording provenance and any local audio link."""
    ident=value.get('input_id');result={'input_id':ident,'recording_id':None,'source_type':None,'source_id':None,'recorded_at':None,'recording_time_verified':False,'audio_url':None}
    if ident:
        row=m._get(db,ident,'input',user,creator_only=True);v=unpack(row)
        result.update(source_type=v.get('source_type'),source_id=v.get('source_id'),recording_id=v.get('recording_id'),recorded_at=v.get('transcript_recorded_at'),recording_time_verified=v.get('recording_time_verified',False),text=v.get('text'),transcript_origin=v.get('transcript_origin','manual' if v.get('source_type')=='manual_text' else 'unknown'),provider_completeness_verified=v.get('provider_completeness_verified',False))
        if v.get('recording_id'):
            rec=m._get(db,v['recording_id'],'leader_recording',user,creator_only=True)
            result['recording_deleted']=unpack(rec).get('deleted',False)
            if unpack(rec).get('sha256'):result['audio_url']='/api/v1/leader/recordings/'+rec.id+'/audio'
    return result

def item(db,user,row):
    """Project a task/request with personal archive state, attention and source details."""
    value=m._view(row);value['kind']='execution' if row.kind=='task' else value['request_kind']
    value.update(m.archive_state(value,user))
    value['attention']=attention(value);value['updated_at']=updated(value,row.created_at);value['source']=source(db,user,value)
    return value

# Return projected tasks and requests created by the current workspace actor.
def scoped_items(db,user,archived=None):return [item(db,user,r) for r in own_rows(db,user,('task','task_request'),archived=archived)]

def counts(db,user,items):
    """Count work kinds, attention flags and draft inputs within the actor's scope."""
    result={k:0 for k in ('execution','report','confirmation','overdue','due_soon','blocked','needs_review')}
    for v in items:
        result[v['kind']]+=1
        for key in v['attention']:result[key]+=1
    result['needs_review']=sum(unpack(r)['state']=='draft' for r in own_rows(db,user,('input',)))
    return result

def recording_view(row,db=None,user=None,*,detail=False):
    """Project recording workflow, recipient selection and optional queue position."""
    value=m._view(row)
    value.update(deleted=bool(value.get('deleted')),deleted_at=value.get('deleted_at'),deleted_by=value.get('deleted_by'),capture_pair_id=value.get('capture_pair_id'),capture_owner_confirmation_required=bool(value.get('capture_owner_confirmation_required')))
    if db is not None:
        from app.directory_recipients import public
        value['recipient_selection']=public(db,value.get('recipient_selection'))
    value['audio_url']='/api/v1/leader/recordings/'+row.id+'/audio' if value.get('sha256') else None
    if db is not None:
        from app.recording_workflow import extend
        value=extend(value,db,user,detail=detail)
        if value['workflow']['state']=='processing' and value['workflow'].get('phase')=='queued':
            queued=[]
            for candidate in db.scalars(select(Record).where(Record.kind=='leader_recording',Record.organization_id==row.organization_id)):
                saved=unpack(candidate);flow=saved.get('workflow') or {}
                if not saved.get('deleted') and flow.get('state')=='processing' and flow.get('phase')=='queued':
                    queued.append((flow.get('queued_at',''),candidate.id))
            queued.sort()
            value['workflow']['queue_position']=next(index for index,(_,identifier) in enumerate(queued) if identifier==row.id)
    return value

# Return the private local media directory, creating it when needed.
def audio_dir():return private_dir(Path(settings.state_dir)/'media',create=True)

def audio_path(row,value):
    """Resolve the bound audio file and require its recorded byte size."""
    if not value.get('sha256'):m.fail('AUDIO_NOT_SAVED',409)
    path=safe_path(audio_dir()/(row.id+'-'+value['sha256']+'.audio'))
    if not path.is_file() or path.stat().st_size!=value['byte_size']:m.fail('AUDIO_FILE_UNAVAILABLE',409)
    return path

def magic(prefix,mime):
    """Check a supported MIME type against its expected audio container signature."""
    if mime in ('audio/wav','audio/x-wav'):return len(prefix)>=12 and prefix[:4]==b'RIFF' and prefix[8:12]==b'WAVE'
    if mime=='audio/webm':return prefix[:4]==b'\x1aE\xdf\xa3'
    if mime=='audio/ogg':return prefix[:4]==b'OggS'
    if mime=='audio/mp4':return len(prefix)>=12 and prefix[4:8]==b'ftyp'
    return prefix[:3]==b'ID3' or len(prefix)>=2 and prefix[0]==255 and prefix[1]&224==224

def history(db,user):
    """Return audit entries whose resources are visible to this creator."""
    visible={r.id for r in own_rows(db,user,('input','task','task_request','leader_recording','mvp_minutes_import','mvp_source_policy','mvp_batch'))}
    result=[]
    for r in db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind=='audit').order_by(Record.created_at.desc(),Record.id)):
        v=unpack(r)
        if v.get('source_kind')==m.SOURCE and v.get('resource_id') in visible:result.append(m._view(r))
    return result

def save_audio(app,db,user,row,value,version,key,signature,temp,size,digest,background_tasks,*,source=None):
    """Publish content exclusively, persist its binding and queue eligible transcription work."""
    folder=temp.parent
    if value.get('sha256'):
        if value['sha256']!=digest:m.fail('AUDIO_CONTENT_CONFLICT',409)
        audio_path(row,value)
        return m._finish(db,key,signature,recording_view(row,db,user))
    if row.version!=version:m.fail('VERSION_CONFLICT',409)
    dest=folder/(row.id+'-'+digest+'.audio')
    # Atomic, exclusive publication; an interrupted prior upload can be
    # adopted only after hash/size verification of the same content.
    try:os.link(temp,dest)
    except FileExistsError:
        if dest.is_symlink() or dest.stat().st_size!=size or hashlib.sha256(dest.read_bytes()).hexdigest()!=digest:m.fail('AUDIO_CONTENT_CONFLICT',409)
    if source:value['audio_source']=source
    value.update(state='audio_saved',byte_size=size,sha256=digest,updated_at=now())
    m._cas(db,row,version,value);m._audit(db,'recording_audio_saved',user,row.id,details={'byte_size':size,'sha256':digest,**({'source':source} if source else {})})
    m._finish(db,key,signature,recording_view(row,db,user))
    from app.recording_workflow import queue_after_audio,run_queued
    transcriber=getattr(app.state,'recording_transcriber',None);analyzer=getattr(app.state,'recording_analyzer',None)
    if queue_after_audio(db,user,row,transcriber,analyzer):background_tasks.add_task(run_queued,row.id,user,transcriber,analyzer)
    return recording_view(row,db,user)

def register(app,*,auth):
    """Mount the workbench and register authenticated leader views and audio endpoints."""
    prefix='/api/v1/leader'

    app_static=m.ROOT/'web/app'
    if app_static.is_dir():app.mount('/app',StaticFiles(directory=app_static,html=True),name='app')

    @app.get(prefix+'/native-audio/config')
    def native_config(url:str=Query(''),user=Depends(auth)):
        """Return native-recording JSAPI configuration for an authenticated workspace actor."""
        m._workspace(user)
        from app.native_audio import config_response
        return config_response(url)

    @app.get(prefix+'/config')
    def config(user=Depends(auth),db=Depends(m.dbdep)):
        """Describe actor-scoped capabilities and current guards for recording/text workflows."""
        m._workspace(user)
        from app.asr_jobs import capability
        cap=capability()
        from app.synthetic_validation import capability as validation_capability
        validation=validation_capability(db)
        from app.recording_workflow import capability as workflow_capability
        from app.attention_notifications import POLLING
        notifications={'enabled':m.settings.mode=='personal_pilot','scope':'workbench_only','external_push':False,'polling':POLLING}
        workflow=workflow_capability(getattr(app.state,'recording_transcriber',None),getattr(app.state,'recording_analyzer',None))
        if getattr(getattr(app.state,'recording_analyzer',None),'evidence_kind',None)=='approved_result_replay' and not validation['synthetic_audio_upload_enabled']:
            workflow.update(automatic_recording_dispatch_enabled=False,automatic_dispatch_blocked_code='SYNTHETIC_AUDIO_REQUIRES_ISOLATED_STATE')
        if m.settings.mode=='personal_pilot':
            from app.personal_policy import FEATURES
            from app.personal_auth import policy
            if user['id']=='pilot-owner':
                from app.personal_auth import user as owner_user
                user=owner_user(policy()[0],db)
            from app.local_roster import capability as people_capability
            from app.directory_routes import visible_status
            directory=visible_status(db,user)
            if getattr(getattr(app.state,'recording_analyzer',None),'evidence_kind',None)=='live_model_transcript':
                from app.voice_model import ModelError
                try:workflow['live_recording_created_after']=app.state.recording_analyzer.activation_after().isoformat()
                except ModelError as error:
                    workflow.update(live_recording_created_after=None,automatic_recording_dispatch_enabled=False,automatic_dispatch_blocked_code=str(error))
                if directory.get('state')!='fresh' or directory.get('simulation') is not False:
                    workflow['automatic_recording_dispatch_enabled']=False
                    workflow['automatic_dispatch_blocked_code']=('LIVE_REAL_DIRECTORY_REQUIRED' if directory.get('state')=='fresh' else {'stale':'DIRECTORY_STALE','permission_unavailable':'DIRECTORY_PERMISSION_UNAVAILABLE','sync_failed':'DIRECTORY_SYNC_FAILED'}.get(directory.get('state'),'DIRECTORY_NOT_READY'))
            if user.get('access_scope') in ('delegated_owner_recipient','member') and getattr(getattr(app.state,'recording_analyzer',None),'evidence_kind',None)!='live_model_transcript':
                workflow.update(automatic_recording_dispatch_enabled=False,automatic_dispatch_blocked_code='MEMBER_MANUAL_CONFIRMATION_REQUIRED' if user.get('role')=='member' else 'DELEGATE_MANUAL_CONFIRMATION_REQUIRED')
            from app.delegate_grant import assignee
            from app.text_dispatch import capability as text_dispatch_capability
            return {'contract_version':'leader.v2','validation':validation,'workflow':workflow,'notifications':notifications,'directory':directory,'people':people_capability(),'text_dispatch':text_dispatch_capability(getattr(app.state,'recording_analyzer',None)),'runtime_mode':'personal_pilot','user':user,'scope':{'visibility':'created_by_current_member' if user.get('role')=='member' else 'created_by_current_leader',**({'assignment':'authorized_people_including_self'} if user.get('role')!='member' and assignee(db) is not None else {})},'features':FEATURES,'recording':{'max_bytes':MAX_BYTES,'allowed_mime_types':list(MIMES),'transcription_provider':cap['provider'],'external_upload_enabled':False,'transcription':cap}}
        return {'contract_version':'leader.v2','validation':validation,'workflow':workflow,'notifications':notifications,'user':user,'scope':{'organization_id':m.ORG,'visibility':'created_by_current_leader'},'recording':{'max_bytes':MAX_BYTES,'allowed_mime_types':list(MIMES),'transcription_provider':cap['provider'],'external_upload_enabled':cap['external_upload_enabled'],'transcription':cap}}

    @app.get(prefix+'/tasks')
    def tasks(q:str=Query('',max_length=200),status:str='all',person_id:str|None=None,department:str|None=None,due_from:str|None=None,due_to:str|None=None,attention_filter:str=Query('all',alias='attention'),kind:str='all',scope:str='all',page:int=Query(1,ge=1),page_size:int=Query(50,ge=1,le=100),user=Depends(auth),db=Depends(m.dbdep)):
        """Filter and paginate creator-scoped work while returning scope-wide summary counts."""
        archived=m.scope_archived(scope)
        values=scoped_items(db,user,archived);summary=counts(db,user,values);lower=boundary(due_from);upper=boundary(due_to,True)
        if lower and upper and lower>upper:m.fail('INVALID_DATE_FILTER')
        if kind not in ('all','execution','report','confirmation') or attention_filter not in ('all','overdue','due_soon','blocked'):m.fail('INVALID_TASK_FILTER')
        def match(v):
            """Apply the requested search, assignee, kind, attention and deadline filters."""
            a=v.get('assignee',{});due=m.aware(v['due_at']) if v.get('due_at') else None
            return ((not q or q.casefold() in '\n'.join(str(x) for x in [v['id'],v['title'],a.get('name','')]).casefold())
                    and (status=='all' or v['status']==status) and (not person_id or a.get('id')==person_id)
                    and (not department or a.get('department')==department) and (kind=='all' or v['kind']==kind)
                    and (attention_filter=='all' or attention_filter in v['attention'])
                    and (not lower or due is not None and due>=lower) and (not upper or due is not None and due<=upper))
        values=[v for v in values if match(v)]
        return {'items':values[(page-1)*page_size:page*page_size],'total':len(values),'page':page,'page_size':page_size,'summary':summary}

    @app.get(prefix+'/overview')
    def overview(user=Depends(auth),db=Depends(m.dbdep)):
        """Return creator-scoped work counts and visibility metadata."""
        return {'counts':counts(db,user,scoped_items(db,user)),'scope':{'organization_id':m.ORG,'visibility':'created_by_current_member' if user.get('role')=='member' else 'created_by_current_leader'},'transcription_provider':'not_configured'}

    @app.get(prefix+'/trend')
    def trend(user=Depends(auth),db=Depends(m.dbdep)):
        # The fixed range the leader screen shows is the current Monday-Sunday
        # week, so this endpoint takes no days parameter.
        """Return this actor's current-week completion trend using recorded completion timestamps."""
        m._workspace(user)
        result=task_trend.leader(db,user)
        return {'contract_version':'leader.trend.v1','range':'current_week',
                'days':result['trend'],
                'stats':{'tasks_completed':result['tasks_completed'],
                         'tasks_completed_unknown':result['completed_unknown'],
                         'completion_basis':'completed_at'},
                'scope':{'organization_id':m.ORG,'visibility':'created_by_current_member' if user.get('role')=='member' else 'created_by_current_leader'}}

    @app.get(prefix+'/attention')
    def needs_attention(drafts_only:bool=Query(False),user=Depends(auth),db=Depends(m.dbdep)):
        """Return flagged work and draft inputs requiring review."""
        all_items=scoped_items(db,user);values=[] if drafts_only else [{**v,'reason':v['attention']} for v in all_items if v['attention']]
        for r in own_rows(db,user,('input',)):
            v=m._view(r)
            if v['state']=='draft':values.append({**v,'kind':'draft','title':v['text'][:90],'status':'needs_review','reason':['needs_review']})
        return {'items':values,'counts':counts(db,user,all_items)}

    @app.get(prefix+'/tasks.csv')
    def export_tasks(scope:str='all',date_from:str|None=Query(None,alias='from'),date_to:str|None=Query(None,alias='to'),user=Depends(auth)):
        """Prepare and stream a creator-scoped CSV through the shared export service."""
        from app import task_export
        params=task_export.prepare(user,'leader',scope=scope,date_from=date_from,date_to=date_to)
        return task_export.response(params,user)

    @app.get(prefix+'/tasks/{identifier}')
    def detail(identifier:str,user=Depends(auth),db=Depends(m.dbdep)):
        """Return creator-scoped work with its audit timeline and supported attachment details."""
        m._workspace(user);row=db.get(Record,identifier)
        if row is None or row.kind not in ('task','task_request'):m.fail('NOT_FOUND',404)
        row=m._get(db,identifier,row.kind,user,creator_only=True);value=item(db,user,row)
        value['timeline']=[v for v in history(db,user) if v['resource_id'] in (identifier,value.get('input_id'))]
        if m.settings.mode=='personal_pilot' and row.kind in ('task','task_request'):
            from app.task_attachments import task_detail
            value.update(task_detail(db,identifier,user))
        return value

    @app.post(prefix+'/tasks/{identifier}/review')
    def review_task(identifier:str,body:m.Review,req:Request,user=Depends(auth),db=Depends(m.dbdep)):
        """Submit a workspace review through the existing business/session checks."""
        m._workspace(user)
        return m.review_business(identifier,body,req,user,db,require_leader=False)

    @app.post(prefix+'/tasks/{identifier}/archive')
    def archive_task(identifier:str,body:m.KeyedVersion,user=Depends(auth),db=Depends(m.dbdep)):
        """Archive this creator's view with version and idempotency protection."""
        m._workspace(user)
        replay,context=m.archive_apply(db,user,identifier,body,archived=True,creator_only=True,route_prefix='leader')
        if replay is not None:return replay
        key,signature,row=context
        return m._finish(db,key,signature,{'item':item(db,user,row),'archived':True})

    @app.post(prefix+'/tasks/{identifier}/restore')
    def restore_task(identifier:str,body:m.KeyedVersion,user=Depends(auth),db=Depends(m.dbdep)):
        """Restore this creator's view with version and idempotency protection."""
        m._workspace(user)
        replay,context=m.archive_apply(db,user,identifier,body,archived=False,creator_only=True,route_prefix='leader')
        if replay is not None:return replay
        key,signature,row=context
        return m._finish(db,key,signature,{'item':item(db,user,row),'archived':False})

    @app.get(prefix+'/history')
    def dispatch_history(q:str=Query('',max_length=200),page:int=Query(1,ge=1),page_size:int=Query(50,ge=1,le=100),user=Depends(auth),db=Depends(m.dbdep)):
        """Search and paginate audit history for the current creator's visible resources."""
        values=history(db,user)
        if q:values=[v for v in values if q.casefold() in m.canonical(v).casefold()]
        return {'items':values[(page-1)*page_size:page*page_size],'total':len(values),'page':page,'page_size':page_size}

    @app.get(prefix+'/recordings')
    def recordings(visibility:str=Query('active',max_length=16),user=Depends(auth),db=Depends(m.dbdep)):
        """List creator-owned recordings in the requested deletion visibility scope."""
        if visibility not in ('active','deleted','all'):m.fail('INVALID_RECORDING_VISIBILITY',422)
        rows=own_rows(db,user,('leader_recording',))
        return {'items':[recording_view(r,db,user) for r in rows if visibility=='all' or bool(unpack(r).get('deleted'))==(visibility=='deleted')],'visibility':visibility}

    @app.post(prefix+'/recordings')
    def create(body:RecordingCreate,user=Depends(auth),db=Depends(m.dbdep)):
        """Create or replay a recording draft bound to recipient and directory context."""
        m._workspace(user);m.nonblank(body.title);m.nonblank(body.filename)
        mime=body.mime_type.split(';')[0].strip().lower()
        if mime not in MIMES:m.fail('AUDIO_MIME_UNSUPPORTED')
        from app.directory_recipients import bind
        from app.enterprise_directory import row_control,current
        from app.directory_provider import DirectoryError
        selected=bind(db,body.recipient_selection) if body.recipient_selection else None
        context=None
        if row_control(db) is not None:
            try:
                _,_,cv,snapshot=current(db);context={'roster_revision':snapshot['roster_revision'],'authorization_revision':cv['authorization_revision']}
            except DirectoryError as error:m.fail(str(error),409)
        key,signature,replay=m._request(db,user,'recording-create',body)
        if replay:return recording_view(m._get(db,replay['id'],'leader_recording',user,creator_only=True),db,user)
        from app.synthetic_validation import isolated
        value=body.model_dump(exclude={'idempotency_key','recipient_selection'});value.update(validation_scope='isolated_synthetic_directory' if isolated(db) else 'workbench',recipient_selection=selected,directory_context=context,mime_type=mime,state='draft',byte_size=None,sha256=None,created_by=m.actor(user),updated_at=now(),transcription_state='not_configured',transcript_origin=None,input_id=None)
        row=m._new(db,'leader_recording',value);m._audit(db,'recording_draft_created',user,row.id)
        return m._finish(db,key,signature,recording_view(row,db,user))

    @app.get(prefix+'/recordings/{identifier}')
    def get_recording(identifier:str,user=Depends(auth),db=Depends(m.dbdep)):
        """Return a creator-owned recording with detailed workflow state."""
        m._workspace(user);return recording_view(m._get(db,identifier,'leader_recording',user,creator_only=True),db,user,detail=True)

    @app.put(prefix+'/recordings/{identifier}/audio')
    async def upload(identifier:str,req:Request,background_tasks:BackgroundTasks,user=Depends(auth),db=Depends(m.dbdep)):
        """Stream a bounded local upload, verify its content and publish it idempotently."""
        m._workspace(user);row=m._get(db,identifier,'leader_recording',user,creator_only=True);value=unpack(row)
        from app.recording_management import active
        active(value)
        # Paired captures have a separate ownership/confirmation protocol.
        if value.get('capture_pair_id'):m.fail('CAPTURE_UPLOAD_ROUTE_REQUIRED',409)
        from app.synthetic_validation import approved_audio,require_isolated
        synthetic_header=req.headers.get('X-A1-Synthetic-Audio')
        if synthetic_header not in (None,'1'):m.fail('INVALID_SYNTHETIC_AUDIO_HEADER')
        if synthetic_header:
            require_isolated(db)
            if value.get('validation_scope')!='isolated_synthetic_directory':
                m.fail('SYNTHETIC_AUDIO_REQUIRES_ISOLATED_STATE',409)
        mime=req.headers.get('content-type','').split(';')[0].strip().lower()
        if mime not in MIMES or mime!=value['mime_type']:m.fail('AUDIO_MIME_UNSUPPORTED')
        try:version=int(req.headers.get('X-A1-Version',''))
        except ValueError:m.fail('VERSION_REQUIRED')
        if version<1:m.fail('VERSION_REQUIRED')
        key_value=req.headers.get('X-A1-Idempotency-Key','')
        if not 8<=len(key_value)<=100:m.fail('IDEMPOTENCY_KEY_REQUIRED')
        try:length=int(req.headers.get('content-length','0'))
        except ValueError:m.fail('INVALID_AUDIO_SIZE')
        if length>MAX_BYTES:m.fail('AUDIO_TOO_LARGE',413)
        # Exclusive no-follow temporary files prevent following an existing path.
        folder=audio_dir();temp=folder/('.upload-'+secrets.token_hex(16));fd=os.open(temp,os.O_CREAT|os.O_EXCL|os.O_WRONLY|pfs.NOFOLLOW,0o600)
        size=0;digest=hashlib.sha256();prefix_bytes=b''
        try:
            with os.fdopen(fd,'wb') as stream:
                async for chunk in req.stream():
                    size+=len(chunk)
                    if size>MAX_BYTES:m.fail('AUDIO_TOO_LARGE',413)
                    if len(prefix_bytes)<32:prefix_bytes=(prefix_bytes+chunk)[:32]
                    digest.update(chunk);stream.write(chunk)
                stream.flush();os.fsync(stream.fileno())
            if not size:m.fail('AUDIO_EMPTY')
            if not magic(prefix_bytes,mime):m.fail('AUDIO_FORMAT_INVALID')
            approved=approved_audio(digest.hexdigest())
            if approved:require_isolated(db)
            if synthetic_header and not approved:m.fail('SYNTHETIC_AUDIO_NOT_APPROVED',409)
            body=Upload(idempotency_key=key_value,version=version,sha256=digest.hexdigest(),size=size,mime_type=mime)
            key,signature,replay=m._request(db,user,'recording-audio:'+identifier,body)
            if replay:
                audio_path(row,value);return recording_view(row,db,user)
            return save_audio(app,db,user,row,value,version,key,signature,temp,size,body.sha256,background_tasks)
        finally:temp.unlink(missing_ok=True)

    @app.post(prefix+'/recordings/{identifier}/native-audio')
    def native_upload(identifier:str,body:NativeAudio,background_tasks:BackgroundTasks,user=Depends(auth),db=Depends(m.dbdep)):
        """Download bounded DingTalk audio, normalize its Ogg ending and save the verified bytes."""
        m._workspace(user);row=m._get(db,identifier,'leader_recording',user,creator_only=True);value=unpack(row)
        from app.recording_management import active
        active(value)
        # Paired captures have a separate ownership/confirmation protocol.
        if value.get('capture_pair_id'):m.fail('CAPTURE_UPLOAD_ROUTE_REQUIRED',409)
        if value['mime_type']!='audio/ogg':m.fail('AUDIO_MIME_UNSUPPORTED')
        key,signature,replay=m._request(db,user,'recording-native:'+identifier,body)
        if replay:return recording_view(row,db,user)
        from app.native_audio import download_chunks
        import httpx
        # Exclusive no-follow temporary files prevent following an existing path.
        folder=audio_dir();temp=folder/('.upload-'+secrets.token_hex(16))
        normalized_temp=None
        fd=os.open(temp,os.O_CREAT|os.O_EXCL|os.O_WRONLY|pfs.NOFOLLOW,0o600)
        size=0;digest=hashlib.sha256();prefix_bytes=b''
        chunks=download_chunks(body.media_id)
        try:
            with os.fdopen(fd,'wb') as stream:
                try:
                    response=next(chunks)
                    if response.status_code!=200 or 'json' in response.headers.get('content-type','').lower():
                        m.fail('NATIVE_AUDIO_DOWNLOAD_FAILED',502)
                    for chunk in chunks:
                        size+=len(chunk)
                        if size>MAX_BYTES:m.fail('AUDIO_TOO_LARGE',413)
                        if len(prefix_bytes)<32:prefix_bytes=(prefix_bytes+chunk)[:32]
                        digest.update(chunk);stream.write(chunk)
                except (httpx.HTTPError,OSError,ValueError,TypeError,KeyError):
                    m.fail('NATIVE_AUDIO_DOWNLOAD_FAILED',502)
                stream.flush();os.fsync(stream.fileno())
            if not size:m.fail('AUDIO_EMPTY')
            if prefix_bytes.lstrip().startswith(b'{'):m.fail('NATIVE_AUDIO_DOWNLOAD_FAILED',502)
            if not magic(prefix_bytes,'audio/ogg'):m.fail('AUDIO_FORMAT_INVALID',422)
            from app.ogg_normalize import normalize_trailing_empty_eos
            original=temp.read_bytes()
            normalized=normalize_trailing_empty_eos(original)
            # Stored size and hash must describe normalized bytes, not the downloaded original.
            if normalized!=original:
                candidate=folder/('.upload-'+secrets.token_hex(16))
                fd=os.open(candidate,os.O_CREAT|os.O_EXCL|os.O_WRONLY|pfs.NOFOLLOW,0o600)
                normalized_temp=candidate
                with os.fdopen(fd,'wb') as stream:
                    stream.write(normalized);stream.flush();os.fsync(stream.fileno())
                size=len(normalized);digest=hashlib.sha256(normalized)
            return save_audio(app,db,user,row,value,body.version,key,signature,normalized_temp if normalized_temp is not None else temp,size,digest.hexdigest(),background_tasks,source='dingtalk_native')
        finally:
            try:chunks.close()
            finally:
                temp.unlink(missing_ok=True)
                if normalized_temp is not None:normalized_temp.unlink(missing_ok=True)

    @app.get(prefix+'/recordings/{identifier}/audio')
    def audio(identifier:str,user=Depends(auth),db=Depends(m.dbdep)):
        """Serve creator-owned audio only after verifying its stored content hash."""
        m._workspace(user);row=m._get(db,identifier,'leader_recording',user,creator_only=True);v=unpack(row);path=audio_path(row,v)
        if hashlib.sha256(path.read_bytes()).hexdigest()!=v['sha256']:m.fail('AUDIO_FILE_UNAVAILABLE',409)
        return FileResponse(path,media_type=v['mime_type'],headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'})

    @app.post(prefix+'/recordings/{identifier}/transcript')
    def transcript(identifier:str,body:Transcript,user=Depends(auth),db=Depends(m.dbdep)):
        """Bind manual text to saved audio and create or reuse a human-review draft."""
        m._workspace(user);row=m._get(db,identifier,'leader_recording',user,creator_only=True);value=unpack(row)
        from app.recording_management import active
        active(value)
        if value.get('capture_owner_confirmation_required'):m.fail('CAPTURE_OWNER_CONFIRMATION_REQUIRED',409)
        audio_path(row,value);m.nonblank(body.text)
        key,signature,replay=m._request(db,user,'recording-transcript:'+identifier,body)
        if replay:return {'recording':recording_view(row,db,user),'input':m._view(m._get(db,replay['input']['id'],'input',user,creator_only=True))}
        if value.get('input_id'):
            old=m._get(db,value['input_id'],'input',user,creator_only=True)
            if unpack(old)['text']!=body.text:m.fail('SOURCE_CONTENT_CONFLICT',409)
            return m._finish(db,key,signature,{'recording':recording_view(row,db,user),'input':m._view(old)})
        if row.version!=body.version:m.fail('VERSION_CONFLICT',409)
        # Reuse the existing parser/authorization/confirmation engine. Parsing
        # a manual transcript never proves ASR or recording completeness.
        input_body=m.NewInput(idempotency_key='recording-text-'+hashlib.sha256(identifier.encode()).hexdigest()[:48],text=body.text,entered_at=now(),source_id='recording-'+identifier,source_ref='local-recording:'+identifier,source_type='manual_text',transcript_status='provided',transcript_completeness='unknown')
        result=m.create_text_input(input_body,user,db)
        draft=m._get(db,result['id'],'input',user,creator_only=True);iv=unpack(draft)
        from app.dws_import import actions as parse_recorded_text
        from app.person_resolution import enrich
        iv['actions']=enrich(db,user,parse_recorded_text(body.text,iv['entered_at']))
        iv.update(recording_id=identifier,transcript_origin='manual',source_authenticity='local_recording_manual_transcript',audio_sha256=value['sha256'],provider_completeness_verified=False,recording_time_verified=False)
        m._cas(db,draft,draft.version,iv)
        db.refresh(row);value=unpack(row)
        value.update(state='transcript_provided',input_id=draft.id,transcript_origin='manual',transcription_state='manual_provided',updated_at=now())
        m._cas(db,row,body.version,value);m._audit(db,'recording_manual_transcript_provided',user,row.id,details={'input_id':draft.id,'origin':'manual'})
        return m._finish(db,key,signature,{'recording':recording_view(row,db,user),'input':m._view(draft)})
