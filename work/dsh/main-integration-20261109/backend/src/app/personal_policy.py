"""Private, fail-closed owner policy shared by personal authentication and state tools.
Validate private configuration, bind activation to its digest and permanently fence revocations.
A short filesystem gate serializes authorization changes against business commits.
Credentials never belong in public configuration; provider I/O stays outside the gate."""
from app import platform_fs as pfs
import hashlib,ipaddress,json,os,re,stat
from pathlib import Path
from urllib.parse import urlsplit

FEATURES={'manual_text':True,'simulated_tasks':True,'browser_recording':True,'recording':True,'recording_management':True,'external_capture_pairing':False,'audio_upload':True,'external_audio_upload':False,'asr':False,'read_review':False,'enterprise_directory':False,'external_notifications':False,'fixture':False,'internal_attention_notifications':True,'person_selection':True,'assignable_employees':True,'recipient_selection':True}
class PolicyError(ValueError):"""Report invalid private configuration, revoked policy or an unavailable authorization gate.""";pass

def private_bytes(path,limit=16384):
    """Read a bounded absolute private regular file while rejecting symbolic-link paths."""
    path=Path(path)
    if not path.is_absolute() or any(p.is_symlink() for p in (path,*path.parents)):raise PolicyError('AUTH_NOT_CONFIGURED')
    with os.fdopen(os.open(path,os.O_RDONLY|pfs.NOFOLLOW),'rb') as stream:
        info=os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not pfs.private_mode(info.st_mode):raise PolicyError('AUTH_NOT_CONFIGURED')
        raw=stream.read(limit+1)
    if len(raw)>limit:raise PolicyError('AUTH_NOT_CONFIGURED')
    return raw

def decode(raw):
    """Decode policy JSON while rejecting duplicate object keys and malformed input."""
    def pairs(items):
        """Build one JSON object, rejecting repeated keys instead of silently overriding them."""
        out={}
        for k,v in items:
            # Duplicate policy keys must not let parsers disagree about the approved value.
            if k in out:raise PolicyError('AUTH_NOT_CONFIGURED')
            out[k]=v
        return out
    try:return json.loads(raw,object_pairs_hook=pairs)
    except (ValueError,TypeError):raise PolicyError('AUTH_NOT_CONFIGURED') from None

def secret(cfg):
    """Read and validate the private app secret without exposing it in public settings."""
    value=private_bytes(cfg['app_secret_file'],4096).decode().strip()
    if not value or len(value)>2048:raise PolicyError('AUTH_NOT_CONFIGURED')
    return value

def configuration(path,*,verify_secret=True):
    """Validate exact private settings and return them with a configuration-and-secret digest."""
    raw=private_bytes(path);cfg=decode(raw)
    keys={'version','enabled','organization_id','owner_user_id','client_id','app_secret_file','app_corp_binding_ref','owner_identity_binding_ref','public_origin','display_name','session_seconds','trusted_proxy_ips'}
    if type(cfg) is not dict or set(cfg)!=keys or type(cfg['version']) is not int or cfg['version']!=1 or cfg['enabled'] is not True:raise PolicyError('AUTH_NOT_CONFIGURED')
    for key in ('organization_id','owner_user_id','client_id','app_corp_binding_ref','owner_identity_binding_ref','display_name'):
        v=cfg[key]
        if type(v) is not str or not 1<=len(v)<=500 or v.strip()!=v or any(ord(c)<32 for c in v) or 'CHANGE_ME' in v:raise PolicyError('AUTH_NOT_CONFIGURED')
    if type(cfg['public_origin']) is not str:raise PolicyError('AUTH_NOT_CONFIGURED')
    parsed=urlsplit(cfg['public_origin'])
    if parsed.scheme!='https' or not parsed.hostname or parsed.netloc!=parsed.hostname or parsed.path or parsed.query or parsed.fragment or not re.fullmatch('[a-z0-9.-]{1,253}',parsed.hostname) or '.' not in parsed.hostname:raise PolicyError('AUTH_NOT_CONFIGURED')
    try:ip=ipaddress.IPv4Address(parsed.hostname)
    except ValueError:
        # Numeric final labels can be interpreted as noncanonical IPv4 by browsers.
        if re.fullmatch(r'(?:[0-9]+|0x[0-9a-f]+)',parsed.hostname.rstrip('.').rsplit('.',1)[-1]):raise PolicyError('AUTH_NOT_CONFIGURED')
    else:
        if str(ip)!=parsed.hostname or not ip.is_global or ip.is_multicast:raise PolicyError('AUTH_NOT_CONFIGURED')
    if type(cfg['session_seconds']) is not int or not 900<=cfg['session_seconds']<=28800:raise PolicyError('AUTH_NOT_CONFIGURED')
    proxies=cfg['trusted_proxy_ips']
    if type(proxies) is not list or not proxies or len(proxies)>2 or any(v not in ('127.0.0.1','::1') for v in proxies):raise PolicyError('AUTH_NOT_CONFIGURED')
    if type(cfg['app_secret_file']) is not str:raise PolicyError('AUTH_NOT_CONFIGURED')
    value=secret(cfg) if verify_secret else None
    return cfg,hashlib.sha256(raw+(b'\0'+hashlib.sha256(value.encode()).digest() if value is not None else b'')).hexdigest()

def scope_hash(cfg):
    """Hash the organization, owner and app identifiers into a stable identity scope."""
    return hashlib.sha256(json.dumps([cfg['organization_id'],cfg['owner_user_id'],cfg['client_id']],ensure_ascii=False,separators=(',',':')).encode()).hexdigest()

def fence(state,generation):
    """Create the generation's durable revocation marker idempotently."""
    if type(generation) is not str or not re.fullmatch('[a-f0-9]{32}',generation):raise PolicyError('AUTH_NOT_CONFIGURED')
    p=Path(state)/'config'/('personal-revoked-'+generation+'.json')
    try:
        fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL|pfs.NOFOLLOW,0o600)
        with os.fdopen(fd,'w', encoding='utf-8') as out:out.write('{"revoked":true}');out.flush();os.fsync(out.fileno())
    except FileExistsError:pass

def active(state,path):
    """Return matching active policy and configuration, permanently fencing changed credentials."""
    policy=decode(private_bytes(Path(state)/'config/personal-policy.json'))
    keys={'version','generation','configuration_sha256','owner_scope_sha256','instance_id'}
    if type(policy) is not dict or set(policy)!=keys or policy['version']!=1 or type(policy['generation']) is not str or not re.fullmatch('[a-f0-9]{32}',policy['generation']):raise PolicyError('AUTH_NOT_CONFIGURED')
    if (Path(state)/'config'/('personal-revoked-'+policy['generation']+'.json')).exists():raise PolicyError('PILOT_STOPPED')
    try:cfg,digest=configuration(path)
    except (PolicyError,OSError,ValueError,TypeError):
        fence(state,policy['generation']);raise PolicyError('PILOT_STOPPED') from None
    # Once configuration drifts, restoring old bytes must not revive the fenced generation.
    if policy['configuration_sha256']!=digest or policy['owner_scope_sha256']!=scope_hash(cfg):
        fence(state,policy['generation']);raise PolicyError('PILOT_STOPPED')
    return cfg,policy

# A short filesystem gate linearizes permanent revoke/activation against a
# business commit; provider I/O is never performed while this gate is held.
from contextlib import contextmanager
from functools import wraps
import time

@contextmanager
def authorization_commit(state):
    """Hold a bounded filesystem gate around authorization-sensitive commits or policy changes."""
    root=Path(state)
    if not root.is_absolute() or any(p.is_symlink() for p in (root,*root.parents)):raise PolicyError('AUTHORIZATION_COMMIT_BUSY')
    config=root/'config'
    if config.is_symlink() or not config.is_dir():raise PolicyError('AUTHORIZATION_COMMIT_BUSY')
    gate=config/'authorization-commit'
    until=time.monotonic()+2
    while True:
        try:gate.mkdir(mode=0o700);break
        except FileExistsError:
            if time.monotonic()>=until:raise PolicyError('AUTHORIZATION_COMMIT_BUSY') from None
            time.sleep(.005)
    try:yield
    finally:gate.rmdir()

def serialized_authorization(function):
    """Decorate a state operation so it runs under the authorization commit gate."""
    @wraps(function)
    def wrapped(state,*args,**kwargs):
        """Invoke the decorated state operation while holding its authorization gate."""
        with authorization_commit(state):return function(state,*args,**kwargs)
    return wrapped
