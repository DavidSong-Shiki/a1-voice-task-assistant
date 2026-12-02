"""Native H5 sessions for the owner, explicitly delegated actors and directory members.
Installed on the personal FastAPI app to gate requests and expose login and session routes.
Bind sessions to instance and authorization generation, with CSRF and replay protection.
Never authenticate a trial cookie or an identity supplied in a request header."""
import hashlib,json,os,re,secrets
from datetime import datetime,timedelta,timezone
from pathlib import Path
from fastapi import Depends,Request
from fastapi.responses import JSONResponse,FileResponse,RedirectResponse
from pydantic import Field
from sqlalchemy import select,text
from app import demo_mvp as m
from app.config import settings
from app.models import Record,Session,now
from app.service import unpack
from app.personal_policy import active,PolicyError,FEATURES
from app.personal_identity import NativeIdentity,IdentityError

SESSION='__Host-a1_personal_session';CSRF='__Host-a1_personal_csrf';LOGIN='__Host-a1_personal_login'
def sha(value):
    """Return the SHA-256 hex digest of a string for stored token and binding comparisons."""
    return hashlib.sha256(value.encode()).hexdigest()
def stamp(seconds=0):
    """Return an ISO-formatted UTC timestamp offset by the requested seconds."""
    return (datetime.now(timezone.utc)+timedelta(seconds=seconds)).isoformat()
def fail(code,status=401):
    """Raise the application's structured authentication or boundary error."""
    m.fail(code,status)
def policy():
    """Load active private authorization and require the running instance to match."""
    try:
        cfg,p=active(settings.state_dir,os.environ['PILOT_PRIVATE_CONFIG'])
        if p['instance_id']!=settings.instance_id:raise PolicyError('AUTH_NOT_CONFIGURED')
        return cfg,p
    except (PolicyError,OSError,ValueError,TypeError,KeyError) as error:
        fail(str(error) if isinstance(error,PolicyError) else 'AUTH_NOT_CONFIGURED',503)

def user(cfg,db=None):
    """Build the bound owner principal, optionally using verified directory display metadata."""
    actor={'id':'pilot-owner','name':cfg['display_name'],'role':'leader','department':None,
           'organization_id':m.ORG,'identity_kind':'dingtalk_personal_pilot','can_switch_to_employee':True}
    if db is None:return actor
    from app.enterprise_directory import current, stable_id
    from app.directory_provider import DirectoryError
    try:
        _,_,_,snapshot=current(db,require_fresh=False)
    except DirectoryError:
        return actor
    identifier=stable_id('user',cfg['organization_id'],cfg['owner_user_id'])
    member=snapshot['payload']['employees'].get(identifier)
    if not snapshot['synthetic'] and member and member['availability']=='present':
        actor.update(name=member['name'],display_name=member['name'])
    return actor

def member_user(cfg,employee):
    """An ordinary enterprise-directory member, never a name-derived identity."""
    identifier=employee['id']
    department=employee.get('department_name')
    return {'id':identifier,'name':employee['name'],'display_name':employee['name'],
            'role':'member','department':department,'organization_id':m.ORG,
            'identity_kind':'dingtalk_directory_member','access_scope':'member',
            'member_id':identifier,'can_switch_to_employee':True,
            'actor_binding_sha256':sha(json.dumps([cfg['organization_id'],identifier]))}

def directory_member(db,cfg,identifier):
    """Return a present, non-synthetic member of the bound enterprise directory, or None.
    The current snapshot need not be fresh, accepting a documented revocation delay.
    Directory unavailability never falls back to names or request headers."""
    from app.enterprise_directory import current
    from app.directory_provider import DirectoryError
    try:
        _,_,_,snapshot=current(db,require_fresh=False)
    except DirectoryError:
        return None
    if snapshot.get('synthetic'):
        return None
    payload=snapshot.get('payload',{})
    employee=payload.get('employees',{}).get(identifier)
    if not employee or employee.get('availability')!='present':
        return None
    departments=payload.get('departments',{})
    names=[departments[d]['name'] for d in employee.get('department_ids',[]) if d in departments]
    return {**employee,'department_name':names[0] if len(names)==1 else ('、'.join(names) if names else None)}

def member_login_allowed(db,identifier):
    """Return the current administrator-controlled login permission for this member."""
    from app.admin_center import login_allowed
    return login_allowed(db,identifier)

def payload(cfg, actor=None):
    """Build public session configuration and the actor's authorization binding hash."""
    from app.task_events import binding
    actor=actor or user(cfg)
    digest=actor.get('actor_binding_sha256') or binding()
    return {'mode':'personal_pilot','user':actor or user(cfg),'organization':{'id':cfg['organization_id'],'name':'企业通讯录','source':'enterprise_directory'},'features':dict(FEATURES),'external_writes_enabled':False,'actor_binding_sha256':digest}

def authenticate(db,req,instance_id):
    """Validate session, generation and CSRF, then recheck the actor's current access."""
    cfg,p=policy();token=req.cookies.get(SESSION,'')
    if not token or len(token)>256:fail('AUTH_REQUIRED')
    row=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='personal_session',Record.dedup==sha(token)))
    if not row:fail('AUTH_REQUIRED')
    v=unpack(row)
    try:expired=datetime.fromisoformat(v['expires_at'])<=datetime.now(timezone.utc)
    except (ValueError,KeyError,TypeError):fail('AUTH_REQUIRED')
    if expired or v.get('revoked') is not False or v.get('generation')!=p['generation'] or v.get('instance_id')!=instance_id or v.get('organization_id')!=cfg['organization_id'] or v.get('owner_sha256')!=sha(cfg['owner_user_id']):fail('AUTH_REQUIRED')
    # Mutations need both a matching double-submit token and its session-bound hash.
    if req.method not in ('GET','HEAD','OPTIONS'):
        cookie=req.cookies.get(CSRF,'');header=req.headers.get('X-CSRF-Token','')
        if not cookie or len(cookie)>256 or not secrets.compare_digest(cookie,header) or sha(cookie)!=v.get('csrf_sha256'):fail('CSRF_REQUIRED',403)
    if v.get('admin_password_login') is True:
        req.state.admin_password_session=True
        return user(cfg,db)
    identifier=v.get('delegate_actor_id')
    if identifier:
        from app.delegate_grant import active, employee_for_actor, restrict
        grant=active(db,cfg,identifier,v.get('delegate_grant_version'))
        if not grant or type(v.get('delegate_grant_version')) is not int:fail('AUTH_REQUIRED')
        restrict(db,cfg,identifier,grant[1])
        employee_identifier=employee_for_actor(identifier)
        if not directory_member(db,cfg,employee_identifier) or not member_login_allowed(db,employee_identifier):fail('AUTH_REQUIRED')
        return delegate_user(cfg,identifier,*grant)
    member_id=v.get('member_employee_id')
    if member_id:
        if v.get('member_login') is not True or type(member_id) is not str or not member_id.startswith('dt-user-'):fail('AUTH_REQUIRED')
        employee=directory_member(db,cfg,member_id)
        if not employee or not member_login_allowed(db,member_id):fail('AUTH_REQUIRED')
        return member_user(cfg,employee)
    # Resolve display metadata from the already-bound directory; identity and
    # authorization remain the authenticated pilot-owner, never name-derived.
    return user(cfg,db)

def delegate_user(cfg,identifier,grant,revision):
    """Build a delegated owner principal bound to the grant revision."""
    binding=sha(json.dumps([cfg['organization_id'],identifier,revision]))
    return {**user(cfg),'id':identifier,'name':grant['name'],'display_name':grant['name'],'access_scope':'delegated_owner_recipient',
            'actor_binding_sha256':binding,'can_switch_to_employee':True}

def member_allowed(method,path):
    """Exact ordinary-member surface: own employee work plus tasks they created."""
    uid=r'[a-f0-9-]{36}'
    if path=='/api/v1/leader/native-audio/config':return method=='GET'
    if re.fullmatch(r'/api/v1/leader/recordings/'+uid+r'/native-audio',path):return method=='POST'
    if method=='GET' and (path=='/api/v1/tasks' or re.fullmatch('/api/v1/tasks/'+uid,path)):return True
    if method=='GET' and path in ('/api/v1/feedback/capabilities','/api/v1/feedback/mine'):return True
    if method=='POST' and path=='/api/v1/feedback':return True
    if method in ('PUT','DELETE') and re.fullmatch('/api/v1/feedback/files/'+uid,path):return True
    if method in ('GET','POST') and re.fullmatch('/api/v1/leader/tasks/'+uid+'/departure-resolution',path):return True
    if path in ('/api/v1/auth/session','/api/v1/auth/logout'):return True
    if path.startswith('/api/v1/employee/'):return True
    from app.task_attachments import ROUTE
    if method in ('GET','PUT','DELETE') and re.fullmatch(ROUTE,path):return True
    if method=='GET' and (re.fullmatch(r'/api/v1/leader/(?:recordings(?:/'+uid+r'(?:/audio)?)?|text-commands(?:/'+uid+r')?|person-selections(?:/'+uid+r')?)',path)
                          or re.fullmatch(r'/api/v1/demo-mvp/(?:inputs(?:/'+uid+r')?|members)',path)):return True
    if method=='POST' and (re.fullmatch(r'/api/v1/leader/(?:recordings(?:/delete|/'+uid+r'/(?:restore|cancel-dispatch|transcript|instruction|resolve|attention-resolved))?|text-commands(?:/'+uid+r'/cancel)?|person-selections/'+uid+r'/select)',path)
                           or re.fullmatch(r'/api/v1/demo-mvp/inputs(?:/'+uid+r'/(?:confirm|review-directory|delete))?',path)):return True
    if method=='PUT' and re.fullmatch(r'/api/v1/leader/recordings/'+uid+r'/audio',path):return True
    fixed=('/api/v1/leader/config','/api/v1/leader/tasks','/api/v1/leader/tasks.csv',
           '/api/v1/leader/overview','/api/v1/leader/trend','/api/v1/leader/attention',
           '/api/v1/leader/history','/api/v1/leader/workbench-snapshot','/api/v1/leader/revision',
           '/api/v1/leader/directory/status','/api/v1/leader/directory/legacy-links',
           '/api/v1/leader/departments','/api/v1/leader/employees','/api/v1/leader/assignments',
           '/api/v1/leader/messages','/api/v1/leader/notifications')
    if method=='GET' and (path in fixed
                          or path=='/api/v1/leader/attachments/capabilities'
                          or re.fullmatch(r'/api/v1/leader/employees/dt-user-[a-f0-9]{64}',path)
                          or re.fullmatch(r'/api/v1/leader/tasks/'+uid+r'(?:/(?:messages(?:/receipts/[A-Za-z0-9_-]{8,100})?|review-receipts/[A-Za-z0-9_-]{8,100}))?',path)
                          or re.fullmatch(r'/api/v1/leader/(?:messages|notifications)/bulk-receipts/[A-Za-z0-9_-]{8,100}',path)):return True
    if method=='POST' and (path in ('/api/v1/leader/assignments','/api/v1/leader/messages/bulk',
                                    '/api/v1/leader/notifications/read-all',
                                    '/api/v1/leader/notifications/clear-all','/api/v1/leader/notifications/bulk')
                           or re.fullmatch(r'/api/v1/leader/notifications/'+uid+r'/read',path)
                           or re.fullmatch(r'/api/v1/leader/tasks/'+uid+r'/(?:messages|archive|restore|review)',path)):return True
    return False

def delegate_allowed(method,path):
    """Return whether the method and path belong to the delegated workbench surface."""
    uid=r'[a-f0-9-]{36}'
    if path=='/api/v1/leader/native-audio/config':return method=='GET'
    if re.fullmatch(r'/api/v1/leader/recordings/'+uid+r'/native-audio',path):return method=='POST'
    if method=='GET' and (path=='/api/v1/tasks' or re.fullmatch('/api/v1/tasks/'+uid,path)):return True
    if method=='GET' and path in ('/api/v1/feedback/capabilities','/api/v1/feedback/mine'):return True
    if method=='POST' and path=='/api/v1/feedback':return True
    if method in ('PUT','DELETE') and re.fullmatch('/api/v1/feedback/files/'+uid,path):return True
    if method in ('GET','POST') and re.fullmatch('/api/v1/leader/tasks/'+uid+'/departure-resolution',path):return True
    if path in ('/api/v1/auth/session','/api/v1/auth/logout'):return True
    if path.startswith('/api/v1/demo-mvp/'):
        if method=='GET' and path.rsplit('/',1)[-1] in ('members','tasks','requests'):return True
        return re.fullmatch(r'/api/v1/demo-mvp/(?:session|inputs(?:/'+uid+r'(?:/confirm|/review-directory|/delete)?)?|tasks/'+uid+r'/review)',path) is not None
    leader='/api/v1/leader/'
    if path.startswith('/api/v1/employee/'):return True
    if not path.startswith(leader):return False
    resource=path.removeprefix(leader)
    return resource in ('config','tasks','overview','attention','history','workbench-snapshot','revision','directory/status','text-commands','assignments') or any(
        re.fullmatch(pattern,resource) for pattern in (
            r'employees(?:/dt-user-[a-f0-9]{64})?',
            r'recordings(?:/delete|/'+uid+r'(?:/(?:audio|restore|cancel-dispatch|transcript|instruction|resolve|attention-resolved))?)?',
            r'text-commands(?:/'+uid+r'(?:/cancel)?)?',
            r'assignments(?:/'+uid+r')?',
            r'tasks/'+uid+r'(?:/(?:attachments/'+uid+r'|messages(?:/receipts/'+uid+r')?|review-receipts/'+uid+r'))?',
            r'attachments/capabilities',
            r'messages(?:/bulk|/bulk-receipts/'+uid+r')?',
            r'notifications(?:/(?:read-all|clear-all|bulk|bulk-receipts/'+uid+r'|'+uid+r'/read))?',
        ))


def connection(req,cfg,*,health=False):
    """Enforce the configured host, HTTPS and same-origin request boundary."""
    peer=req.client.host if req.client else ''
    if health and peer in cfg['trusted_proxy_ips']:return
    expected=cfg['public_origin'].split('://',1)[1]
    if req.headers.get('host','').lower() not in (expected,expected+':443'):fail('HOST_REJECTED',403)
    # Forwarded HTTPS is trusted only from the explicitly configured loopback proxies.
    secure=req.url.scheme=='https' or peer in cfg['trusted_proxy_ips'] and req.headers.get('X-Forwarded-Proto')=='https'
    if not secure:fail('HTTPS_REQUIRED',403)
    origin=req.headers.get('origin')
    if origin and origin!=cfg['public_origin']:fail('ORIGIN_REJECTED',403)
    if req.headers.get('sec-fetch-site')=='cross-site':fail('ORIGIN_REJECTED',403)
    if req.method not in ('GET','HEAD','OPTIONS') and origin!=cfg['public_origin']:fail('ORIGIN_REJECTED',403)

def allowed(method,path):
    """Return whether an owner request matches the enabled personal-mode API surface."""
    if path.startswith('/api/v1/admin/'):return True
    from app.task_attachments import ROUTE
    if method=='GET' and path in ('/api/v1/leader/attachments/capabilities','/api/v1/employee/attachments/capabilities'):return True
    if method in ('GET','PUT','DELETE') and re.fullmatch(ROUTE,path):return True
    uid=r'[a-f0-9-]{36}'
    if path=='/api/v1/leader/native-audio/config':return method=='GET'
    if re.fullmatch(r'/api/v1/leader/recordings/'+uid+r'/native-audio',path):return method=='POST'
    if method=='GET' and (path=='/api/v1/tasks' or re.fullmatch('/api/v1/tasks/'+uid,path)):return True
    if method=='GET' and path in ('/api/v1/feedback/capabilities','/api/v1/feedback/mine'):return True
    if method=='POST' and path=='/api/v1/feedback':return True
    if method in ('PUT','DELETE') and re.fullmatch('/api/v1/feedback/files/'+uid,path):return True
    if method in ('GET','POST') and re.fullmatch('/api/v1/leader/tasks/'+uid+'/departure-resolution',path):return True
    if method=='GET' and path in ('/api/v1/leader/revision','/api/v1/employee/revision','/api/v1/leader/workbench-snapshot'):return True
    if method=='GET' and (path in ('/api/v1/leader/messages','/api/v1/leader/push/status','/api/v1/leader/push/receipts','/api/v1/employee/push/status','/api/v1/employee/push/receipts') or re.fullmatch('/api/v1/leader/tasks/'+uid+'/review-receipts/'+uid,path)):return True
    if method=='GET' and re.fullmatch('/api/v1/(?:(?:leader|employee)/messages|leader/notifications)/bulk-receipts/'+uid,path):return True
    if method=='POST' and (path=='/api/v1/leader/messages/bulk' or re.fullmatch('/api/v1/leader/tasks/'+uid+'/messages',path)):return True
    if method=='GET' and re.fullmatch('/api/v1/leader/tasks/'+uid+'/messages/receipts/'+uid,path):return True
    if method=='GET' and re.fullmatch('/api/v1/employee/(?:tasks/'+uid+'/(?:progress|ack)-receipts|requests/'+uid+'/reply-receipts)/[A-Za-z0-9_-]{8,100}',path):return True
    if method=='GET' and path in ('/api/v1/leader/tasks.csv','/api/v1/employee/tasks.csv'):return True
    if method=='GET' and path=='/api/v1/employee/archive-prompts':return True
    if method=='POST' and re.fullmatch(r'/api/v1/(?:leader|employee)/tasks/'+uid+r'/(?:archive|restore)',path):return True
    if method=='POST' and re.fullmatch(r'/api/v1/employee/tasks/'+uid+r'/archive-prompt/dismiss',path):return True
    if method=='GET' and (path in ('/api/v1/employee/session','/api/v1/employee/tasks','/api/v1/employee/profile','/api/v1/employee/messages','/api/v1/employee/requests') or re.fullmatch('/api/v1/employee/(?:tasks|requests)/'+uid,path)):return True
    if method=='POST' and (path=='/api/v1/employee/messages/bulk' or re.fullmatch('/api/v1/employee/requests/'+uid+'/reply',path) or re.fullmatch('/api/v1/employee/tasks/'+uid+'/(?:progress|ack)',path) or re.fullmatch('/api/v1/demo-mvp/tasks/'+uid+'/review',path)):return True
    if method=='POST' and (path=='/api/v1/leader/capture-pairs' or re.fullmatch(r'/api/v1/leader/capture-pairs/[a-f0-9-]{36}/(?:approve|revoke)',path) or re.fullmatch(r'/api/v1/leader/recordings/[a-f0-9-]{36}/confirm-capture',path)):return True
    if method=='GET' and re.fullmatch(r'/api/v1/leader/capture-pairs/[a-f0-9-]{36}',path):return True
    uid=r'[a-f0-9-]{36}'
    if method=='GET':
        if path in ('/api/v1/auth/session','/api/v1/leader/config','/api/v1/leader/tasks','/api/v1/leader/overview','/api/v1/leader/attention','/api/v1/leader/history','/api/v1/leader/recordings','/api/v1/leader/notifications','/api/v1/leader/person-selections','/api/v1/leader/directory/status','/api/v1/leader/directory/legacy-links','/api/v1/leader/departments','/api/v1/leader/employees','/api/v1/leader/text-commands','/api/v1/leader/assignments'):return True
        if re.fullmatch(r'/api/v1/leader/employees/dt-user-[a-f0-9]{64}',path):return True
        if re.fullmatch(r'/api/v1/leader/person-selections/'+uid,path):return True
        if re.fullmatch(r'/api/v1/leader/(?:tasks|recordings|text-commands|assignments)/'+uid+r'(?:/audio)?',path):return True
        if path in tuple('/api/v1/demo-mvp/'+v for v in ('config','session','members','inputs','tasks','requests','receipts','notifications')):return True
        if method=='GET' and path.rsplit('/',1)[-1] in ('members','tasks','requests'):return True
        return re.fullmatch(r'/api/v1/demo-mvp/(?:inputs|tasks|requests)/'+uid,path) is not None
    if method=='POST':
        return re.fullmatch(r'/api/v1/leader/person-selections/'+uid+r'/select',path) is not None or path in ('/api/v1/leader/notifications/read-all','/api/v1/leader/notifications/clear-all','/api/v1/leader/notifications/bulk','/api/v1/leader/text-commands','/api/v1/leader/assignments') or re.fullmatch(r'/api/v1/leader/notifications/'+uid+r'/read',path) is not None or path in ('/api/v1/auth/logout','/api/v1/demo-mvp/inputs','/api/v1/leader/recordings','/api/v1/leader/recordings/delete') or re.fullmatch(r'/api/v1/demo-mvp/inputs/'+uid+r'/(?:confirm|review-directory|delete)',path) is not None or re.fullmatch(r'/api/v1/leader/recordings/'+uid+r'/(?:transcript|instruction|resolve|restore|cancel-dispatch|attention-resolved)',path) is not None or re.fullmatch(r'/api/v1/leader/text-commands/'+uid+r'/(?:cancel)',path) is not None
    return method=='PUT' and re.fullmatch(r'/api/v1/leader/recordings/'+uid+r'/audio',path) is not None

def rate(db,req,kind,maximum,*,identity=None):
    """Apply a fixed-window throttle, using identity for a non-peer key when supplied.
    Keep the per-peer login bound high so shared company NAT does not lock out the directory;
    challenge and verified-identity bounds remain tight."""
    peer=req.client.host if req.client else 'unknown';key=sha(kind+':'+(identity or peer));at=datetime.now(timezone.utc).timestamp()
    row=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='personal_rate',Record.dedup==key));v=unpack(row) if row else {'start':at,'count':0}
    if at-v['start']>=60:v={'start':at,'count':0}
    if v['count']>=maximum:fail('AUTH_THROTTLED',429)
    v['count']+=1
    if row:row.data=json.dumps(v);row.version+=1
    else:m._new(db,'personal_rate',v,key)

class Code(m.Strict):
    """Validate a bounded native authorization code and its login challenge nonce."""
    code:str=Field(min_length=1,max_length=512)
    login_nonce:str=Field(min_length=16,max_length=128)
class Empty(m.Strict):"""Require a strict empty request body for logout.""";pass

def install(app,*,identity_resolver=None):
    """Install personal-mode request boundaries and login routes with an optional identity resolver."""
    native=NativeIdentity()
    resolver=identity_resolver or native.resolve
    app.state.personal_identity_is_mock=identity_resolver is not None

    @app.middleware('http')
    async def boundary(req,call_next):
        """Gate connection, session and role access before handlers and add protective response headers."""
        try:
            path=req.url.path
            if path=='/':return RedirectResponse('/app/'+('?'+req.url.query if req.url.query else ''),307)
            if req.method in ('GET','HEAD') and path in ('/leader','/leader/','/leader/index.html','/employee','/employee/','/employee/index.html'):
                return RedirectResponse('/app/'+('?' + req.url.query if req.url.query else ''),307)
            if path.startswith('/api/v1/trial/') or path.startswith('/web/') or path in ('/api/v1/demo/session','/api/v1/demo-mvp/session') and req.method!='GET':fail('NOT_FOUND',404)
            public_asset=(req.method in ('GET','HEAD') and (path.startswith('/app/') or path.startswith('/admin/') or path in ('/app','/employee','/leader','/admin','/assets/dingtalk-sdk.js')))
            if not public_asset:
                if path=='/api/v1/auth/config' and req.method=='GET':
                    try:cfg,_=policy();connection(req,cfg)
                    except m.HTTPException as exc:
                        if exc.status_code!=503:raise
                else:
                    cfg,_=policy();connection(req,cfg,health=path=='/healthz')
                    from app.capture_pairing import external_path
                    if not (external_path(req.method,path) or path=='/healthz' and req.method=='GET' or path in ('/api/v1/auth/dingtalk','/api/v1/admin/auth/login') and req.method=='POST'):
                        with Session() as db:actor=authenticate(db,req,settings.instance_id)
                        if getattr(req.state,'admin_password_session',False) and not path.startswith('/api/v1/admin/') and path!='/api/v1/auth/session':fail('FEATURE_DISABLED',403)
                        scope=actor.get('access_scope')
                        if scope=='delegated_owner_recipient' and not delegate_allowed(req.method,path):fail('FEATURE_DISABLED',403)
                        if scope=='member' and not member_allowed(req.method,path):fail('FEATURE_DISABLED',403)
                        if scope!='member' and not allowed(req.method,path):fail('FEATURE_DISABLED',403)
                if req.method not in ('GET','HEAD','OPTIONS'):
                    raw=req.method=='PUT' and re.fullmatch(r'/api/v1/(?:leader|capture)/recordings/[a-f0-9-]{36}/audio',path)
                    from app.task_attachments import ROUTE
                    raw=raw or req.method in ('PUT','DELETE') and re.fullmatch(ROUTE,path)
                    raw=raw or req.method in ('PUT','DELETE') and re.fullmatch(r'/api/v1/feedback/files/[a-f0-9-]{36}',path)
                    if not raw and not req.headers.get('content-type','').lower().startswith('application/json'):fail('JSON_REQUIRED',415)
            response=await call_next(req)
        except m.HTTPException as error:response=JSONResponse({'error':{'code':str(error.detail),'message':str(error.detail)}},status_code=error.status_code)
        feedback_download=req.method=='GET' and re.fullmatch(r'/api/v1/admin/feedback/[a-f0-9-]{36}/files/[a-f0-9-]{36}',req.url.path)
        response.headers.update({'Cache-Control':'private, no-store' if feedback_download else 'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer','X-Frame-Options':'DENY'})
        return response

    @app.get('/assets/dingtalk-sdk.js')
    def sdk():
        """Serve the bundled DingTalk browser SDK used by the H5 login page."""
        return FileResponse(m.ROOT/'vendor/dingtalk.open.js',media_type='application/javascript')

    @app.get('/healthz')
    def health(db=Depends(m.dbdep)):
        """Check local database and policy readiness without probing native identity online."""
        db.execute(text('SELECT 1'));policy()
        return {'status':'ready','mode':'personal_pilot','external_writes_enabled':False,'identity_status':'configured_not_health_probed'}

    @app.get('/api/v1/auth/config')
    def bootstrap(req:Request,db=Depends(m.dbdep)):
        """Return public login configuration and persist a short-lived cookie-bound challenge."""
        result={'mode':'personal_pilot','enabled':False,'status':'not_configured','client_id':None,'corp_id':None,'login_nonce':None,'sdk':{'url':'/assets/dingtalk-sdk.js','api':'dd.requestAuthCode','version':'3.1.0'},'session':{'csrf_cookie':CSRF},'features':dict(FEATURES)}
        try:cfg,p=policy()
        except m.HTTPException as error:
            result['status']='stopped' if error.detail=='PILOT_STOPPED' else 'not_configured';return result
        db.execute(text('BEGIN IMMEDIATE'));rate(db,req,'bootstrap',600)
        cookie=secrets.token_urlsafe(32);nonce=secrets.token_urlsafe(32)
        m._new(db,'personal_login_challenge',{'cookie_sha256':sha(cookie),'nonce_sha256':sha(nonce),'generation':p['generation'],'expires_at':stamp(300),'used':False},sha(cookie));db.commit()
        result.update(enabled=True,status='ready',client_id=cfg['client_id'],corp_id=cfg['organization_id'],login_nonce=nonce)
        response=JSONResponse(result);response.set_cookie(LOGIN,cookie,max_age=300,secure=True,httponly=True,samesite='strict',path='/');return response

    @app.post('/api/v1/auth/dingtalk')
    async def login(body:Code,req:Request,db=Depends(m.dbdep)):
        """Consume a challenge and code once, resolve native identity and create a bound secure session."""
        cfg,p=policy();db.execute(text('BEGIN IMMEDIATE'));rate(db,req,'login',300)
        cookie=req.cookies.get(LOGIN,'')
        rate(db,req,'login-challenge',10,identity=sha(cookie) if cookie else None)
        challenge=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind=='personal_login_challenge',Record.dedup==sha(cookie))) if cookie else None
        v=unpack(challenge) if challenge else {}
        if not challenge or v.get('used') is not False or v.get('generation')!=p['generation'] or v.get('nonce_sha256')!=sha(body.login_nonce) or datetime.fromisoformat(v['expires_at'])<=datetime.now(timezone.utc):fail('LOGIN_CHALLENGE_INVALID')
        code_hash=sha(settings.instance_id+':'+body.code)
        if db.scalar(select(Record.id).where(Record.kind=='personal_auth_code',Record.dedup==code_hash)):fail('LOGIN_REPLAY',409)
        v['used']=True;challenge.data=json.dumps(v);challenge.version+=1
        # Consume the challenge and code before provider I/O to prevent concurrent replay.
        m._new(db,'personal_auth_code',{'generation':p['generation'],'reserved_at':now()},code_hash);db.commit()
        try:identity=await resolver(body.code,cfg,p)
        except IdentityError as error:fail('IDENTITY_NOT_ALLOWED',403) if str(error)=='IDENTITY_NOT_ALLOWED' else fail('DINGTALK_AUTH_FAILED')
        except Exception:fail('DINGTALK_AUTH_FAILED')
        if type(identity) is not dict or identity.get('organization_id')!=cfg['organization_id']:fail('IDENTITY_NOT_ALLOWED',403)
        db.execute(text('BEGIN IMMEDIATE'));fresh,fp=policy()
        # Identity exchange may outlive a policy change; old authority cannot create a session.
        if fp['generation']!=p['generation'] or fp['configuration_sha256']!=p['configuration_sha256']:fail('PILOT_STOPPED',503)
        native_id=identity.get('user_id')
        actor=user(fresh,db);binding={}
        if type(native_id) is not str or not native_id:fail('IDENTITY_NOT_ALLOWED',403)
        rate(db,req,'login-identity',10,identity=cfg['organization_id']+':'+native_id)
        if native_id!=cfg['owner_user_id']:
            from app.delegate_grant import active,actor_id,employee_for_actor
            from app.enterprise_directory import stable_id
            from app.admin_center import member_access
            identifier=actor_id(cfg['organization_id'],native_id)
            grant=active(db,fresh,identifier)
            if grant:
                employee_identifier=employee_for_actor(identifier)
                if not directory_member(db,fresh,employee_identifier) or not member_login_allowed(db,employee_identifier):fail('IDENTITY_NOT_ALLOWED',403)
                actor=delegate_user(cfg,identifier,*grant)
                binding={'delegate_actor_id':identifier,'delegate_grant_version':grant[1]}
            else:
                member_identifier=stable_id('user',cfg['organization_id'],native_id)
                employee=directory_member(db,fresh,member_identifier)
                access=member_access(db,member_identifier)
                if not employee or access['enabled'] is not True or access.get('invalid'):fail('IDENTITY_NOT_ALLOWED',403)
                actor=member_user(fresh,employee)
                binding={'member_employee_id':member_identifier,'member_login':True,'member_access_version':access['version']}
        prior=req.cookies.get(SESSION)
        if prior:
            old=db.scalar(select(Record).where(Record.kind=='personal_session',Record.dedup==sha(prior)))
            if old:ov=unpack(old);ov['revoked']=True;old.data=json.dumps(ov);old.version+=1
        token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(24)
        m._new(db,'personal_session',{'generation':p['generation'],'instance_id':settings.instance_id,'organization_id':cfg['organization_id'],'owner_sha256':sha(cfg['owner_user_id']),'csrf_sha256':sha(csrf),'expires_at':stamp(cfg['session_seconds']),'revoked':False,**binding},sha(token))
        audit={'event':'identity_verified','identity_evidence':'mock_transport' if app.state.personal_identity_is_mock else 'native_h5_code','at':now(),'generation':p['generation'],'actor_id':actor['id'],'login_scope':actor.get('access_scope') or 'owner'}
        if actor.get('member_id'):audit['member_id']=actor['member_id']
        m._new(db,'personal_auth_audit',audit);db.commit()
        response=JSONResponse({'mode':'personal_pilot','user':actor,'csrf_token':csrf,**({'actor_binding_sha256':actor['actor_binding_sha256']} if actor.get('access_scope') else {})})
        response.set_cookie(SESSION,token,max_age=cfg['session_seconds'],secure=True,httponly=True,samesite='strict',path='/');response.set_cookie(CSRF,csrf,max_age=cfg['session_seconds'],secure=True,samesite='strict',path='/');response.delete_cookie(LOGIN,secure=True,httponly=True,samesite='strict',path='/');return response

    @app.get('/api/v1/auth/session')
    def session(req:Request,db=Depends(m.dbdep)):
        """Return the authenticated principal, public configuration and administrator capability."""
        actor=authenticate(db,req,settings.instance_id);cfg,_=policy()
        principal=user(cfg,db) if actor['id']=='pilot-owner' else actor
        result=payload(cfg,principal)
        from app.admin_center import can_open_admin
        result['capabilities']={'can_open_admin':can_open_admin(db,actor)}
        return result

    @app.post('/api/v1/auth/logout')
    def logout(body:Empty,req:Request,db=Depends(m.dbdep)):
        """Revoke the authenticated session and clear its session and CSRF cookies."""
        authenticate(db,req,settings.instance_id);row=db.scalar(select(Record).where(Record.kind=='personal_session',Record.dedup==sha(req.cookies[SESSION])))
        v=unpack(row);v['revoked']=True;row.data=json.dumps(v);row.version+=1;db.commit()
        response=JSONResponse({'mode':'personal_pilot','state':'logged_out'});response.delete_cookie(SESSION,secure=True,httponly=True,samesite='strict',path='/');response.delete_cookie(CSRF,secure=True,samesite='strict',path='/');return response
