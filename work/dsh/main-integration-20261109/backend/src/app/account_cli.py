"""Explicit offline account provisioning for local trial state directories.
The command-line entrypoint uses the offline database gate before account writes.
Credentials are saved in private files and are never printed."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys

_NOFOLLOW=getattr(os,'O_NOFOLLOW',0)|getattr(os,'O_BINARY',0)
_WINDOWS=os.name=='nt'

SRC=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(SRC.parent))
from tools.database_gate import offline_database

def pairs(items):
    """Build a JSON object while rejecting duplicate keys."""
    result={}
    for key,value in items:
        if key in result:raise ValueError('INVALID_JSON')
        result[key]=value
    return result

def private_json(path):
    """Read bounded private JSON after rejecting symlinks and unsafe permissions."""
    path=Path(path)
    if any(p.is_symlink() for p in [path,*path.parents]):raise ValueError('UNSAFE_PRIVATE_FILE')
    # Check the opened descriptor as well as the path before trusting private JSON.
    descriptor=os.open(path,os.O_RDONLY|_NOFOLLOW)
    try:
        stat=os.fstat(descriptor)
        if (not _WINDOWS and stat.st_mode & 0o077) or stat.st_size>65536:raise ValueError('UNSAFE_PRIVATE_FILE')
        with os.fdopen(descriptor,'r', encoding='utf-8') as file:descriptor=None;return json.load(file,object_pairs_hook=pairs)
    finally:
        if descriptor is not None:os.close(descriptor)

def configure(state_dir):
    """Validate the state manifest and bind imports and environment to that instance."""
    state=Path(state_dir).absolute()
    if any(p.is_symlink() for p in [state,*state.parents]):raise ValueError('UNSAFE_STATE')
    manifest=private_json(state/'state.json')
    if set(manifest)!={'format_version','schema_version','app_snapshot_version','instance_id','source_kind'} or manifest['source_kind']!='local_trial':raise ValueError('INVALID_STATE')
    if any(type(manifest[k]) is not int or manifest[k]!=1 for k in ('format_version','schema_version','app_snapshot_version')):raise ValueError('INVALID_VERSION')
    if type(manifest['instance_id']) is not str or not manifest['instance_id']:raise ValueError('INVALID_STATE')
    if not (state/'data').is_dir() or not (state/'config').is_dir():raise ValueError('INVALID_STATE')
    if any((not _WINDOWS and p.stat().st_mode & 0o077) for p in (state,state/'data',state/'config')):raise ValueError('PRIVATE_DIRECTORY_REQUIRED')
    database=state/'data/trial.sqlite3'
    if database.is_symlink():raise ValueError('UNSAFE_STATE')
    # Imported settings are process-bound; rebinding them could target a different instance.
    if 'app.config' in sys.modules:
        bound=sys.modules['app.config'].settings
        if bound.state_dir!=state.resolve() or bound.instance_id!=manifest['instance_id']:raise ValueError('FRESH_PROCESS_REQUIRED')
    os.environ.update(TRIAL_STATE_DIR=str(state),TRIAL_DATABASE_PATH=str(database),TRIAL_INSTANCE_ID=manifest['instance_id'])
    # Direct script use must resolve this snapshot, not the root project's app.
    sys.path.insert(0,str(SRC))
    if 'app' in sys.modules and not Path(sys.modules['app'].__file__).resolve().is_relative_to(SRC):raise ValueError('WRONG_APP_PACKAGE')
    return state,manifest

def save_private(path,value):
    """Exclusively create and fsync private JSON, returning its device/inode identity."""
    # Exclusive creation prevents overwriting credentials from an earlier provisioning run.
    if path.exists() or path.is_symlink():raise ValueError('CREDENTIAL_FILE_ALREADY_EXISTS')
    if any(p.is_symlink() for p in path.parents):raise ValueError('UNSAFE_PRIVATE_FILE')
    descriptor=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|_NOFOLLOW,0o600)
    with os.fdopen(descriptor,'w', encoding='utf-8') as file:
        json.dump(value,file,ensure_ascii=False,indent=2);file.write('\n');file.flush();os.fsync(file.fileno())
        return (os.fstat(file.fileno()).st_dev,os.fstat(file.fileno()).st_ino)

def actor_mapping(path,required):
    """Validate an explicit actor map covering existing subjects, or use fresh-state defaults."""
    from app.auth import DEFAULT_ACTORS
    if path is None:
        if required:raise ValueError('EXPLICIT_ACTOR_MAP_REQUIRED')
        return DEFAULT_ACTORS,'local_synthetic_defaults'
    value=private_json(path)
    if type(value) is not dict or set(value)!={'format_version','actors'} or type(value['format_version']) is not int or value['format_version']!=1 or type(value['actors']) is not list or not 1<=len(value['actors'])<=100:raise ValueError('INVALID_ACTOR_MAP')
    actors=[];ids=set()
    for entry in value['actors']:
        if type(entry) is not dict or set(entry)!={'subject_id','role','name','department'}:raise ValueError('INVALID_ACTOR_MAP')
        if entry['role'] not in ('leader','employee') or type(entry['subject_id']) is not str or not 1<=len(entry['subject_id'])<=100 or entry['subject_id'] in ids:raise ValueError('INVALID_ACTOR_MAP')
        if type(entry['name']) is not str or not entry['name'].strip() or len(entry['name'])>100 or (entry['department'] is not None and (type(entry['department']) is not str or len(entry['department'])>100)):raise ValueError('INVALID_ACTOR_MAP')
        ids.add(entry['subject_id']);actors.append(entry)
    if not set(required).issubset(ids):raise ValueError('ACTOR_MAP_INCOMPLETE')
    return actors,hashlib.sha256(Path(path).read_bytes()).hexdigest()

def required_actors(db):
    """Collect creator and assignee subject IDs that existing business records reference."""
    from sqlalchemy import select
    from app.models import Record
    result=set()
    for row in db.scalars(select(Record).where(Record.kind.in_(['input','task','task_request','mvp_receipt']))):
        value=json.loads(row.data)
        for key in ('created_by','assignee'):
            if isinstance(value.get(key),dict) and type(value[key].get('id')) is str:result.add(value[key]['id'])
    return result


def validate_existing_database(path,instance_id):
    """Reject unsupported schemas, execution state, or mismatched instance markers."""
    if not path.exists():return
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as db:
        version=db.execute('PRAGMA user_version').fetchone()[0]
        tables={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        if version==0 and not tables:return
        if version!=1 or not {'records','executions'}<=tables or tables-{'records','executions','task_index','task_index_meta','task_archive_marks'}:raise ValueError('UNSUPPORTED_DATABASE')
        expected={'id','organization_id','kind','dedup','data','version','created_at'}
        if {row[1] for row in db.execute('PRAGMA table_info(records)')}!=expected:raise ValueError('UNSUPPORTED_DATABASE')
        excols={'id','organization_id','input_id','state','payload','lease_owner','lease_expires','send_started','attempts','result'}
        if {row[1] for row in db.execute('PRAGMA table_info(executions)')}!=excols or db.execute('SELECT count(*) FROM executions').fetchone()[0]:raise ValueError('UNSUPPORTED_DATABASE')
        if db.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('INVALID_DATABASE')
        rows=list(db.execute('SELECT organization_id,kind,dedup,data FROM records'))
        if any(row[0]!='demo-mvp-org' for row in rows):raise ValueError('ORGANIZATION_MISMATCH')
        markers=[json.loads(raw).get('instance_id') for _,kind,dedup,raw in rows if kind=='trial_instance' and dedup=='instance']
        if rows and markers!=[instance_id]:raise ValueError('INSTANCE_MISMATCH')


def remove_created_private(path,identity):
    """Remove a created credential file only if its filesystem identity still matches."""
    try:
        stat=path.lstat()
        if (stat.st_dev,stat.st_ino)==identity and not path.is_symlink():path.unlink()
    except OSError:pass

@offline_database
def initialize(state_dir,actor_map=None):
    """Provision accounts offline and save credentials privately before committing the database."""
    state,manifest=configure(state_dir)
    from sqlalchemy import select,text
    from app.models import Base,engine,Session,Record
    from app.auth import new,ORG
    from app.task_index import ensure_task_index
    from app.security import password_hash
    output=state/'config/initial-credentials.json'
    if output.exists() or output.is_symlink():raise ValueError('CREDENTIAL_FILE_ALREADY_EXISTS')
    validate_existing_database(state/'data/trial.sqlite3',manifest['instance_id'])
    os.umask(0o077)
    Base.metadata.create_all(engine)
    ensure_task_index(engine)
    with engine.connect() as connection:connection.exec_driver_sql('PRAGMA user_version=1');connection.commit()
    with Session() as db:
        db.execute(text('BEGIN IMMEDIATE'))
        if db.scalar(select(Record.id).where(Record.kind=='trial_account')):raise ValueError('ACCOUNTS_ALREADY_INITIALIZED')
        required=required_actors(db)
        restore_flag=state/'config/restore-actors-required.json'
        if restore_flag.exists():
            flag=private_json(restore_flag)
            if type(flag) is not dict or set(flag)!={'format_version','required_subject_ids'} or flag['format_version']!=1 or type(flag['required_subject_ids']) is not list or any(type(v) is not str for v in flag['required_subject_ids']):raise ValueError('INVALID_RESTORE_REQUIREMENT')
            required.update(flag['required_subject_ids'])
            if actor_map is None:raise ValueError('EXPLICIT_ACTOR_MAP_REQUIRED')
        actors,mapping_ref=actor_mapping(actor_map,required)
        credentials=[]
        marker=db.scalar(select(Record).where(Record.organization_id==ORG,Record.kind=='trial_instance',Record.dedup=='instance'))
        if marker and json.loads(marker.data).get('instance_id')!=manifest['instance_id']:raise ValueError('INSTANCE_MISMATCH')
        if not marker:new(db,'trial_instance',{'instance_id':manifest['instance_id']},'instance')
        for entry in actors:
            login_name='user-'+secrets.token_hex(6);password=secrets.token_urlsafe(24)
            new(db,'trial_account',{**entry,'username':login_name,'organization_id':ORG,'enabled':True,'auth_version':1,'password_hash':password_hash(password),'identity_kind':'local_trial','mapping_reference':mapping_ref},hashlib.sha256(login_name.encode()).hexdigest())
            credentials.append({'username':login_name,'password':password,'subject_id':entry['subject_id'],'role':entry['role'],'name':entry['name'],'department':entry['department']})
        identity=save_private(output,{'format_version':1,'instance_id':manifest['instance_id'],'identity_kind':'local_trial_only','accounts':credentials})
        # If the DB commit fails, remove only the exact credential file created above.
        try:db.commit()
        except BaseException:
            remove_created_private(output,identity);raise
    (state/'data/trial.sqlite3').chmod(0o600)
    return {'state':'initialized','accounts':len(credentials),'credentials_file':str(output),'passwords_printed':False}

@offline_database
def account_change(state_dir,login_name,operation):
    """Enable, disable, or reset a local account and increment its authentication version."""
    state,manifest=configure(state_dir)
    validate_existing_database(state/'data/trial.sqlite3',manifest['instance_id'])
    from sqlalchemy import select,text
    from app.models import Session,Record
    from app.auth import ORG,new
    from app.security import username,password_hash
    normalized=username(login_name)
    if normalized is None:raise ValueError('ACCOUNT_NOT_FOUND')
    with Session() as db:
        db.execute(text('BEGIN IMMEDIATE'))
        row=db.scalar(select(Record).where(Record.organization_id==ORG,Record.kind=='trial_account',Record.dedup==hashlib.sha256(normalized.encode()).hexdigest()))
        if row is None:raise ValueError('ACCOUNT_NOT_FOUND')
        # Every account change invalidates sessions bound to the old authentication version.
        value=json.loads(row.data);value['auth_version']+=1
        output=None
        if operation=='disable':value['enabled']=False
        elif operation=='enable':value['enabled']=True
        elif operation=='reset-password':
            password=secrets.token_urlsafe(24);value['password_hash']=password_hash(password)
            output=state/'config'/('reset-credentials-'+secrets.token_hex(8)+'.json')
            save_private(output,{'format_version':1,'accounts':[{'username':normalized,'password':password,'subject_id':value['subject_id']}]})
        else:raise ValueError('INVALID_OPERATION')
        row.data=json.dumps(value,ensure_ascii=False);row.version+=1
        new(db,'trial_auth_audit',{'event':'account_'+operation,'account_ref':row.dedup});db.commit()
        return {'state':'updated','operation':operation,'credentials_file':str(output) if output else None,'passwords_printed':False}

@offline_database
def demo_login_configuration(state_dir,enabled,subjects=None):
    """Atomically replace the quick-login configuration for explicitly allowed local accounts."""
    state,manifest=configure(state_dir)
    validate_existing_database(state/'data/trial.sqlite3',manifest['instance_id'])
    from app.models import Session,Record
    from app.auth import current_account,ORG
    from sqlalchemy import select
    subjects=subjects or []
    if enabled and (not 1<=len(subjects)<=20 or len(set(subjects))!=len(subjects)):raise ValueError('EXPLICIT_DEMO_WHITELIST_REQUIRED')
    options=[]
    if enabled:
        with Session() as db:
            rows=list(db.scalars(select(Record).where(Record.organization_id==ORG,Record.kind=='trial_account')))
            for subject in subjects:
                matches=[r for r in rows if json.loads(r.data).get('subject_id')==subject]
                if len(matches)!=1 or not current_account(db,matches[0].id) or json.loads(matches[0].data).get('identity_kind')!='local_trial':raise ValueError('LOCAL_DEMO_ACCOUNT_REQUIRED')
                options.append({'option_id':secrets.token_urlsafe(18),'account_id':matches[0].id})
    path=state/'config/demo-quick-login.json'
    if path.is_symlink():raise ValueError('UNSAFE_PRIVATE_FILE')
    if path.exists():private_json(path)
    temporary=state/'config'/('.demo-quick-'+secrets.token_hex(12)+'.json')
    try:
        save_private(temporary,{'format_version':1,'enabled':enabled,'instance_id':manifest['instance_id'],'generation':secrets.token_urlsafe(24),'options':options})
        # Publish a complete generation so readers never see a partially written whitelist.
        os.replace(temporary,path)
    finally:
        if temporary.exists():temporary.unlink()
    return {'state':'enabled' if enabled else 'disabled','demo_people':len(options),'config_file':str(path),'passwords_printed':False}

def main():
    """Parse offline account commands and print only credential-free operation results."""
    parser=argparse.ArgumentParser(description='Offline local trial account administration; secrets are never printed.')
    sub=parser.add_subparsers(dest='operation',required=True)
    init=sub.add_parser('init');init.add_argument('--state-dir',required=True);init.add_argument('--actor-map')
    for operation in ('disable','enable','reset-password'):
        command=sub.add_parser(operation);command.add_argument('--state-dir',required=True);command.add_argument('--username',required=True)
    for operation in ('demo-login-enable','demo-login-disable'):
        command=sub.add_parser(operation);command.add_argument('--state-dir',required=True)
        if operation=='demo-login-enable':command.add_argument('--subjects',nargs='+',required=True)
    args=parser.parse_args()
    try:
        if args.operation=='init':result=initialize(args.state_dir,args.actor_map)
        elif args.operation.startswith('demo-login-'):result=demo_login_configuration(args.state_dir,args.operation=='demo-login-enable',getattr(args,'subjects',None))
        else:result=account_change(args.state_dir,args.username,args.operation)
        print(json.dumps(result,ensure_ascii=False))
    except Exception:
        print(json.dumps({'state':'blocked','code':'ACCOUNT_OPERATION_REJECTED','passwords_printed':False}));raise SystemExit(2) from None

if __name__=='__main__':main()
