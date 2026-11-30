"""Import explicit local rosters for the synthetic workbench capability.
This stage accepts synthetic fixtures only, with no remote directory, guessed IDs,
account creation or model transmission. Preserve owner binding and bounded expiry.
"""
from app import platform_fs as pfs
import argparse,hashlib,json,os,re,tempfile
from pathlib import Path
from datetime import datetime,timezone,timedelta
from app.personal_policy import active,scope_hash,authorization_commit

# Represent a fixed local roster validation or authorization failure.
class RosterError(ValueError):pass

# Serialize roster state deterministically for its revision digest.
def canonical(value):return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'))
def stamp(value):
    """Parse a timezone-aware roster expiry or reject the supplied value."""
    try:
        result=datetime.fromisoformat(value.replace('Z','+00:00'))
        if result.tzinfo is None:raise ValueError()
        return result
    except (ValueError,TypeError,AttributeError):raise RosterError('ROSTER_EXPIRY_INVALID') from None

def validate_people(people):
    """Validate bounded synthetic people entries and require unique explicit IDs."""
    if type(people) is not list or not 0<len(people)<=500:raise RosterError('ROSTER_INCOMPLETE')
    ids=set()
    for p in people:
        if type(p) is not dict or set(p)!={'id','name','department','active','authorized'}:raise RosterError('ROSTER_FORMAT_INVALID')
        if not isinstance(p['id'],str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}',p['id']) or p['id'] in ids:raise RosterError('ROSTER_ID_INVALID')
        ids.add(p['id'])
        if any(type(p[k]) is not str or not 1<=len(p[k])<=80 for k in ('name','department')):raise RosterError('ROSTER_FORMAT_INVALID')
        if type(p['active']) is not bool or type(p['authorized']) is not bool:raise RosterError('ROSTER_FORMAT_INVALID')
    return people

def import_roster(state,private_config,document,*,authority_ref,expires_at):
    """Operator-only function; no public import route. Never infers live consent."""
    cfg,control=active(state,private_config)
    if type(document) is not dict or set(document)!={'format','synthetic','people'} or document['format']!='a1-explicit-local-roster.1':raise RosterError('ROSTER_FORMAT_INVALID')
    if document['synthetic'] is not True:raise RosterError('REAL_ROSTER_AUTHORIZATION_REQUIRED')
    if not isinstance(authority_ref,str) or not authority_ref.startswith('synthetic:') or len(authority_ref)>200:raise RosterError('ROSTER_AUTHORITY_REQUIRED')
    validate_people(document['people']);expires=stamp(expires_at);at=datetime.now(timezone.utc)
    if not at<expires<=at+timedelta(hours=24):raise RosterError('ROSTER_EXPIRY_INVALID')
    value={'format':'a1-local-roster-state.1','synthetic':True,'authority_ref':authority_ref,'imported_at':at.isoformat(),'expires_at':expires.isoformat(),'organization_id':cfg['organization_id'],'owner_scope_sha256':scope_hash(cfg),'authorization_generation':control['generation'],'people':document['people']}
    payload=canonical(value).encode();value['revision']=hashlib.sha256(payload).hexdigest()
    path=Path(state)/'config/local-employee-roster.json'
    # Recheck the grant under the commit lock before publishing roster bytes atomically.
    with authorization_commit(Path(state)):
        _,current=active(state,private_config)
        if current['generation']!=control['generation']:raise RosterError('ROSTER_AUTHORIZATION_CHANGED')
        fd,temp=tempfile.mkstemp(prefix='.roster-',dir=path.parent)
        try:
            pfs.chmod_private(fd)
            with os.fdopen(fd,'w', encoding='utf-8') as stream:stream.write(canonical(value));stream.flush();os.fsync(stream.fileno())
            os.replace(temp,path)
        finally:
            if os.path.exists(temp):os.unlink(temp)
    return {'revision':value['revision'],'count':len(value['people']),'synthetic':True,'expires_at':value['expires_at']}

def load():
    """Load the private synthetic roster and verify digest, policy binding and expiry."""
    from app import demo_mvp as m
    from app.personal_auth import policy
    cfg,control=policy();path=m.settings.state_dir/'config/local-employee-roster.json'
    if not path.exists():raise RosterError('ROSTER_NOT_CONFIGURED')
    if path.is_symlink() or not pfs.private_mode(path.stat().st_mode):raise RosterError('ROSTER_SOURCE_UNSAFE')
    try: value=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,UnicodeError,ValueError): raise RosterError('ROSTER_FORMAT_INVALID') from None
    if type(value) is not dict: raise RosterError('ROSTER_FORMAT_INVALID')
    revision=value.pop('revision',None)
    if hashlib.sha256(canonical(value).encode()).hexdigest()!=revision:raise RosterError('ROSTER_CONTENT_CHANGED')
    if value.get('format')!='a1-local-roster-state.1' or value.get('synthetic') is not True:raise RosterError('REAL_ROSTER_AUTHORIZATION_REQUIRED')
    if value.get('owner_scope_sha256')!=scope_hash(cfg) or value.get('organization_id')!=cfg['organization_id'] or value.get('authorization_generation')!=control['generation']:raise RosterError('ROSTER_AUTHORIZATION_CHANGED')
    if stamp(value['expires_at'])<=datetime.now(timezone.utc):raise RosterError('ROSTER_EXPIRED')
    validate_people(value['people']);value['revision']=revision;return value

def public_people():
    """Return only active authorized synthetic people, mapping roster errors to API failures."""
    try:return [{k:p[k] for k in ('id','name','department')} for p in load()['people'] if p['active'] and p['authorized']]
    except RosterError as error:
        from app import demo_mvp as m
        m.fail(str(error),409)

def capability():
    """Describe roster readiness without treating synthetic evidence as real authorization."""
    try:
        value=load();return {'ready':True,'source_kind':'explicit_synthetic_roster','synthetic':True,'revision':value['revision'],'expires_at':value['expires_at'],'real_directory_verified':False,'real_import_authorized':False,'single_action_only':True}
    except RosterError as error:return {'ready':False,'code':str(error),'source_kind':'not_ready','real_directory_verified':False,'real_import_authorized':False,'single_action_only':True}

def main():
    """Run the explicit synthetic roster-import command with supplied authority and expiry."""
    parser=argparse.ArgumentParser();parser.add_argument('operation',choices=['import']);parser.add_argument('--state-dir',required=True);parser.add_argument('--private-config',required=True);parser.add_argument('--file',required=True);parser.add_argument('--authority-ref',required=True);parser.add_argument('--expires-at',required=True);a=parser.parse_args()
    try: data=json.loads(Path(a.file).read_text(encoding='utf-8'))
    except (OSError,UnicodeError,ValueError): print('{"state":"blocked","code":"ROSTER_IMPORT_FILE_INVALID"}'); raise SystemExit(2)
    print(json.dumps(import_roster(a.state_dir,a.private_config,data,authority_ref=a.authority_ref,expires_at=a.expires_at)))
if __name__=='__main__':main()
