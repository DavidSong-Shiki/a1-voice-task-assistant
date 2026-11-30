"""Persistent local accounts and revocable sessions used by trial authentication.
Password login and optional loopback demo login share rate limits and session checks.
No identity-provider access occurs here; current account versions, instance binding
and CSRF checks determine whether a saved session remains usable."""
from app import platform_fs as pfs
import hashlib
import json
import secrets
import os
import stat
import re
from urllib.parse import urlsplit
from datetime import datetime,timedelta,timezone
from fastapi import HTTPException
from sqlalchemy import select,update,text
from app.models import Record,now,uid
from app.config import settings
from app.security import username,verify_password,DUMMY_HASH

ORG='demo-mvp-org'
DEFAULT_ACTORS=[{'subject_id':'leader','role':'leader','name':'林总','department':None},
 {'subject_id':'leader2','role':'leader','name':'周总','department':None},
 {'subject_id':'employee-a','role':'employee','name':'小王','department':'安装部'},
 {'subject_id':'employee-b','role':'employee','name':'小王','department':'采购部'},
 {'subject_id':'employee-c','role':'employee','name':'小李','department':'仓储部'}]

def sha(value):
    """Return the SHA-256 digest of a UTF-8 string for stored lookup keys."""
    return hashlib.sha256(value.encode()).hexdigest()
def data(row):
    """Decode a record's JSON payload."""
    return json.loads(row.data)
def fail(code,status=401):
    """Raise an authentication HTTP error with the supplied code and status."""
    raise HTTPException(status,code)
def new(db,kind,value,dedup=None):
    """Insert and flush a local-auth record without committing the caller's transaction."""
    row=Record(organization_id=ORG,kind=kind,data=json.dumps(value,ensure_ascii=False),dedup=dedup);db.add(row);db.flush();return row

def public_account(account):
    """Project account identity without password or session secrets."""
    return {'id':account['subject_id'],'name':account['name'],'role':account['role'],
            'department':account.get('department'),'organization_id':ORG,'identity_kind':'local_trial_account'}

def current_account(db,identifier):
    """Return an enabled, structurally valid local account record or None."""
    row=db.get(Record,identifier)
    if not row or row.organization_id!=ORG or row.kind!='trial_account':return None
    value=data(row)
    if value.get('enabled') is not True or value.get('role') not in ('leader','employee') or value.get('organization_id')!=ORG:return None
    if type(value.get('auth_version')) is not int or value['auth_version']<1 or type(value.get('subject_id')) is not str or not value['subject_id'] or type(value.get('name')) is not str:return None
    return row

def member(db,subject,*,member_scope=False):
    """Resolve an assignable recipient through applicable delegate and directory restrictions."""
    from app.delegate_grant import assignee, check_assignee
    from app.admin_center import assignable
    # Full open: an ordinary member may assign any present, enabled directory
    # member. The owner/delegate pair restriction remains untouched everywhere
    # except this explicit actor-scoped bypass.
    if not member_scope:check_assignee(db,subject)
    if not assignable(db,subject):fail('ADMIN_MEMBER_NOT_ASSIGNABLE',409)
    if not member_scope and assignee(db) is not None:
        from app.enterprise_directory import assignment_member
        from app.directory_provider import DirectoryError
        try:
            person=assignment_member(db,subject)
        except DirectoryError as error:fail(str(error),409)
        if person.get('identity_evidence')!='dingtalk_readonly':fail('DELEGATE_REAL_DIRECTORY_REQUIRED',409)
        return person
    if settings.mode=='personal_pilot':
        from app.enterprise_directory import row_control,assignment_member
        from app.directory_provider import DirectoryError
        if row_control(db) is not None:
            try:return assignment_member(db,subject)
            except DirectoryError as error:fail(str(error),404 if str(error)=='DIRECTORY_EMPLOYEE_UNAVAILABLE' else 409)
    if settings.mode=='personal_pilot' and (settings.state_dir/'config/local-employee-roster.json').exists():
        from app.local_roster import public_people
        for person in public_people():
            if person['id']==subject:return person
        fail('MEMBER_SELECTION_REQUIRED',422)
    for row in db.scalars(select(Record).where(Record.organization_id==ORG,Record.kind=='trial_account')):
        value=data(row)
        if value.get('subject_id')==subject and value.get('enabled') is True and value.get('role')=='employee':
            return {k:public_account(value)[k] for k in ('id','name','department')}
    fail('MEMBER_SELECTION_REQUIRED',422)

def members(db):
    """List available employees from the active grant, directory, roster or trial accounts."""
    from app.delegate_grant import assignee
    from app.admin_center import assignable
    allowed=assignee(db)
    if allowed is not None:return [member(db,identifier) for identifier in sorted(allowed) if assignable(db,identifier)]
    if settings.mode=='personal_pilot':
        from app.enterprise_directory import row_control,current,assignment_member
        from app.directory_provider import DirectoryError
        if row_control(db) is not None:
            try:
                _,_,_,value=current(db)
                return [assignment_member(db,key) for key,person in value['payload']['employees'].items() if person['availability']=='present' and assignable(db,key)]
            except DirectoryError as error:fail(str(error),409)
    if settings.mode=='personal_pilot' and (settings.state_dir/'config/local-employee-roster.json').exists():
        from app.local_roster import public_people
        return public_people()
    return [public_account(data(row)) for row in db.scalars(select(Record).where(Record.organization_id==ORG,Record.kind=='trial_account')) if data(row).get('enabled') is True and data(row).get('role')=='employee' and assignable(db,data(row).get('subject_id'))]

WINDOW_SECONDS=900
FAILURE_LIMIT=5
PEER_FAILURE_LIMIT=30

def _limit(db,key,at):
    """Load a login counter, resetting its in-memory window when expired."""
    row=db.scalar(select(Record).where(Record.organization_id==ORG,Record.kind=='trial_login_limit',Record.dedup==key))
    value=data(row) if row else {'window_start':at,'failures':0}
    if at-value['window_start']>=WINDOW_SECONDS:value={'window_start':at,'failures':0}
    return row,value

def _save_limit(db,row,value,key):
    """Persist a counter with version protection or create its first record."""
    if row:
        changed=db.execute(update(Record).where(Record.id==row.id,Record.version==row.version).values(data=json.dumps(value),version=Record.version+1)).rowcount
        if not changed:db.rollback();fail('LOGIN_FAILED')
    else:new(db,'trial_login_limit',value,key)

def issue_session(db,row,instance_id,*,prior_token=None,method='password',demo=None):
    """Rotate any prior session and commit a new hashed-token session and audit."""
    account=data(row)
    if prior_token:
        old=db.scalar(select(Record).where(Record.organization_id==ORG,Record.kind=='trial_session',Record.dedup==sha(prior_token)))
        if old:
            previous=data(old);previous['revoked']=True;old.data=json.dumps(previous);old.version+=1
    token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(24)
    session={'account_id':row.id,'auth_version':account['auth_version'],'instance_id':instance_id,
        'csrf_sha256':sha(csrf),'expires_at':(datetime.now(timezone.utc)+timedelta(hours=settings.session_hours)).isoformat(),'revoked':False,'method':method}
    if demo:session.update(demo_generation=demo[0],demo_option_id=demo[1])
    new(db,'trial_session',session,sha(token))
    new(db,'trial_auth_audit',{'event':'demo_login_succeeded' if method=='demo_quick' else 'login_succeeded','account_ref':row.dedup,'at':now()})
    db.commit()
    return public_account(account),token,csrf

def login(db,*,login_name,password,client_host,instance_id,prior_token=None):
    """Authenticate a password under serialized account and network-peer rate limits."""
    # Serialize counter reads and writes so concurrent logins cannot bypass throttling.
    db.execute(text('BEGIN IMMEDIATE'))
    normalized=username(login_name)
    identity_hash=sha(normalized or 'invalid')
    at=datetime.now(timezone.utc).timestamp()
    # Actual network peer only; forwarded identity headers are never consulted.
    keys=[('account:'+identity_hash,FAILURE_LIMIT),('peer_total:'+sha(client_host or 'unknown'),PEER_FAILURE_LIMIT)]
    limits=[(*_limit(db,key,at),key,maximum) for key,maximum in keys]
    if any(value['failures']>=maximum for _,value,_,maximum in limits):fail('LOGIN_THROTTLED',429)
    row=db.scalar(select(Record).where(Record.organization_id==ORG,Record.kind=='trial_account',Record.dedup==identity_hash)) if normalized else None
    account=data(row) if row else None
    valid=verify_password(password,account.get('password_hash','') if account else DUMMY_HASH)
    if not valid or not account or current_account(db,row.id) is None:
        for limit,value,key,_ in limits:
            value['failures']+=1;_save_limit(db,limit,value,key)
        new(db,'trial_auth_audit',{'event':'login_failed','account_ref':identity_hash,'at':now()})
        db.commit();fail('LOGIN_FAILED')
    for limit,value,key,_ in limits:
        _save_limit(db,limit,{'window_start':at,'failures':0} if key.startswith('account:') else value,key)
    return issue_session(db,row,instance_id,prior_token=prior_token)

def demo_configuration():
    """Absent/invalid/private config or non-loopback mode always disables demo auth."""
    try:
        if settings.mode!='local_trial' or not settings.allowed_origins:return None
        for origin in settings.allowed_origins:
            url=urlsplit(origin)
            if url.scheme!='http' or url.hostname not in ('127.0.0.1','localhost') or not url.port:return None
        parent=settings.state_dir/'config';path=parent/'demo-quick-login.json'
        if parent.is_symlink() or not pfs.private_mode(parent.stat().st_mode):return None
        fd=os.open(path,os.O_RDONLY|pfs.NOFOLLOW)
        with os.fdopen(fd,'r', encoding='utf-8') as stream:
            info=os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or not pfs.private_mode(info.st_mode) or info.st_size>65536:return None
            def pairs(items):
                """Reject duplicate JSON keys while decoding the private demo-login configuration."""
                result={}
                for key,value in items:
                    if key in result:raise ValueError()
                    result[key]=value
                return result
            value=json.load(stream,object_pairs_hook=pairs)
        if type(value) is not dict or set(value)!={'format_version','enabled','instance_id','generation','options'}:return None
        if type(value['format_version']) is not int or value['format_version']!=1 or value['enabled'] is not True or value['instance_id']!=settings.instance_id:return None
        if type(value['generation']) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}',value['generation']):return None
        if type(value['options']) is not list or not 1<=len(value['options'])<=20:return None
        ids=set();accounts=set()
        for item in value['options']:
            if type(item) is not dict or set(item)!={'option_id','account_id'}:return None
            if type(item['option_id']) is not str or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}',item['option_id']):return None
            if type(item['account_id']) is not str or not 1<=len(item['account_id'])<=100:return None
            if item['option_id'] in ids or item['account_id'] in accounts:return None
            ids.add(item['option_id']);accounts.add(item['account_id'])
        return value
    except (OSError,ValueError,TypeError,KeyError):return None

def demo_config_for_request(request):
    """Require enabled demo configuration and an explicitly allowed request host."""
    config=demo_configuration()
    if not config or request.headers.get('host') not in {urlsplit(x).netloc for x in settings.allowed_origins}:fail('DEMO_LOGIN_DISABLED',404)
    return config

def demo_account(db,identifier):
    """Return an active account only when its identity is explicitly local-trial."""
    row=current_account(db,identifier)
    return row if row and data(row).get('identity_kind')=='local_trial' else None

def demo_options(db,request):
    """Expose display fields for configured demo options whose accounts remain active."""
    config=demo_config_for_request(request);options=[]
    for item in config['options']:
        row=demo_account(db,item['account_id'])
        if row:
            public=public_account(data(row))
            options.append({'option_id':item['option_id'],**{key:public[key] for key in ('name','department','role')}})
    return options

def demo_login(db,request,option_id,instance_id):
    """Issue a rate-limited session for a configured demo option and generation."""
    config=demo_config_for_request(request)
    db.execute(text('BEGIN IMMEDIATE'))
    key='demo_peer:'+sha(request.client.host if request.client else 'unknown')
    limit,value=_limit(db,key,datetime.now(timezone.utc).timestamp())
    if value['failures']>=PEER_FAILURE_LIMIT:fail('LOGIN_THROTTLED',429)
    item=next((x for x in config['options'] if secrets.compare_digest(x['option_id'],option_id)),None)
    row=demo_account(db,item['account_id']) if item else None
    if not row:
        value['failures']+=1;_save_limit(db,limit,value,key)
        new(db,'trial_auth_audit',{'event':'demo_login_failed','at':now()});db.commit();fail('DEMO_PERSON_UNAVAILABLE')
    return issue_session(db,row,instance_id,prior_token=request.cookies.get('a1_trial_session'),method='demo_quick',demo=(config['generation'],option_id))

def authenticate(db,request,instance_id):
    """Validate session revocation, expiry, account version, instance and write CSRF."""
    row=db.scalar(select(Record).where(Record.organization_id==ORG,Record.kind=='trial_session',Record.dedup==sha(request.cookies.get('a1_trial_session',''))))
    if not row:fail('AUTH_REQUIRED')
    session=data(row)
    if session.get('revoked') is not False or session.get('instance_id')!=instance_id or session.get('expires_at','')<now():fail('AUTH_REQUIRED')
    account_row=current_account(db,session.get('account_id'))
    if not account_row:fail('AUTH_REQUIRED')
    account=data(account_row)
    # Account changes invalidate saved sessions without requiring token enumeration.
    if account.get('auth_version')!=session.get('auth_version'):fail('AUTH_REQUIRED')
    if session.get('method')=='demo_quick':
        config=demo_configuration()
        if account.get('identity_kind')!='local_trial' or not config or config['generation']!=session.get('demo_generation') or not any(x['option_id']==session.get('demo_option_id') and x['account_id']==account_row.id for x in config['options']):fail('AUTH_REQUIRED')
    if request.method not in ('GET','HEAD','OPTIONS') and session.get('csrf_sha256')!=sha(request.headers.get('X-CSRF-Token','')):fail('CSRF_REQUIRED',403)
    return public_account(account)

def logout(db,request):
    """Revoke the matching saved session and commit the revocation."""
    row=db.scalar(select(Record).where(Record.organization_id==ORG,Record.kind=='trial_session',Record.dedup==sha(request.cookies.get('a1_trial_session',''))))
    if row:
        value=data(row);value['revoked']=True;row.data=json.dumps(value);row.version+=1
        new(db,'trial_auth_audit',{'event':'logout','at':now()});db.commit()
