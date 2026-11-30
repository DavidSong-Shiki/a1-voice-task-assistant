"""Private bounded file protocol shared by app schedulers and external workers.
Validate private paths, strict JSON, signatures and generation-bound authorization.
Exclusive atomic publication preserves attempt identity; revocation fences dominate
replaceable control files. No networking, shell or credential discovery occurs here."""
from app import platform_fs as pfs
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time


class BridgeError(Exception):
    """Carry a stable bridge-protocol rejection code."""
    def __init__(self, code):
        """Store the rejection code as both structured state and exception text."""
        self.code = code
        super().__init__(code)


def canonical(value):
    """Encode deterministic UTF-8 JSON for signatures and file-content comparisons."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def decode(raw):
    """Decode strict JSON, rejecting duplicate keys, nonfinite constants and malformed input."""
    def pairs(items):
        """Build a JSON object while rejecting repeated keys."""
        result = {}
        for key, value in items:
            if key in result:
                raise BridgeError('INVALID_JSON')
            result[key] = value
        return result
    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except BridgeError:
        raise
    except (ValueError, TypeError, RecursionError, UnicodeError):
        raise BridgeError('INVALID_JSON') from None


def safe_path(path):
    """Return an absolute path only when it and every parent are not symbolic links."""
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise BridgeError('UNSAFE_PATH')
    return path


def private_dir(path, create=False):
    """Optionally create a directory and verify its ownership and private permissions."""
    path = safe_path(path)
    if create:
        path.mkdir(mode=0o700, parents=False, exist_ok=True)
    info = path.stat()
    if not stat.S_ISDIR(info.st_mode) or not pfs.owned(info.st_uid) or not pfs.private_mode(info.st_mode):
        raise BridgeError('UNSAFE_DIRECTORY')
    return path


def read_private(path, maximum=1100000):
    """Read bounded strict JSON from an owned private regular file without following links."""
    path = safe_path(path)
    private_dir(path.parent)
    fd = os.open(path, os.O_RDONLY | pfs.NOFOLLOW)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        # Publishing uses link+unlink for exclusive atomic visibility. A reader
        # can briefly see both names; wait only for that bounded local commit.
        for _ in range(10):
            if info.st_nlink != 2:
                break
            time.sleep(0.005); info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not pfs.owned(info.st_uid) or not pfs.private_mode(info.st_mode) or info.st_nlink != 1 or info.st_size > maximum:
            raise BridgeError('UNSAFE_FILE')
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise BridgeError('RESPONSE_TOO_LARGE')
    return decode(raw)


def publish(path, value, replace=False):
    """Atomically publish private canonical JSON, rejecting conflicting existing content."""
    path = safe_path(path)
    parent = private_dir(path.parent)
    raw = canonical(value)
    if len(raw) > 1100000:
        raise BridgeError('RESPONSE_TOO_LARGE')
    tmp = parent / ('.tmp-' + secrets.token_hex(16))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | pfs.NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
        # Exclusive publication accepts identical replays but never replaces an attempt.
        if replace:
            if path.is_symlink():
                raise BridgeError('UNSAFE_FILE')
            os.replace(tmp, path)
        else:
            try:
                os.link(tmp, path)
                tmp.unlink()
            except FileExistsError:
                if canonical(read_private(path)) != raw:
                    raise BridgeError('FILE_CONFLICT') from None
        pfs.fsync_dir(parent, directory=False)
    finally:
        tmp.unlink(missing_ok=True)


def signed(payload, key):
    """Wrap a payload in its canonical-JSON HMAC using the hexadecimal shared key."""
    return {'payload': payload, 'mac': hmac.new(bytes.fromhex(key), canonical(payload), hashlib.sha256).hexdigest()}


def verified(value, key):
    """Verify a strict signed envelope in constant time and return its payload."""
    if type(value) is not dict or set(value) != {'payload', 'mac'} or type(value['mac']) is not str or not re.fullmatch('[a-f0-9]{64}', value['mac']):
        raise BridgeError('SIGNATURE_INVALID')
    wanted = signed(value['payload'], key)['mac']
    if not hmac.compare_digest(value['mac'], wanted):
        raise BridgeError('SIGNATURE_INVALID')
    return value['payload']


CONTROL_KEYS = set('version enabled instance_id generation binding_id leader_id account_id account_auth_version profile_ref allowed_resource_ids mode key expires_at'.split())


def load_control(state, instance_id=None):
    """Validate active bridge control, revocation fence, expiry, scope and optional instance."""
    value = read_private(Path(state) / 'config/dws-bridge.json', 65536)
    if type(value) is not dict or set(value) != CONTROL_KEYS or type(value['version']) is not int or value['version'] != 1 or value['enabled'] is not True:
        raise BridgeError('BRIDGE_DISABLED')
    for field in ('generation', 'binding_id', 'profile_ref'):
        if type(value[field]) is not str or not re.fullmatch('[a-f0-9]{32}', value[field]):
            raise BridgeError('INVALID_BINDING')
    if safe_path(Path(state)/'config'/('bridge-revoked-'+value['generation']+'.json')).exists():
        raise BridgeError('BRIDGE_REVOKED')
    if type(value['key']) is not str or not re.fullmatch('[a-f0-9]{64}', value['key']):
        raise BridgeError('INVALID_BINDING')
    if type(value['expires_at']) is not int or value['expires_at'] <= time.time():
        raise BridgeError('AUTHORIZATION_EXPIRED')
    if type(value['account_auth_version']) is not int or value['account_auth_version'] < 1:
        raise BridgeError('INVALID_BINDING')
    if value['mode'] not in ('live_dws', 'synthetic_fixture'):
        raise BridgeError('INVALID_BINDING')
    if not all(type(value[k]) is str and 0 < len(value[k]) <= 256 for k in ('instance_id', 'leader_id', 'account_id')):
        raise BridgeError('INVALID_BINDING')
    ids = value['allowed_resource_ids']
    if type(ids) is not list or not 1 <= len(ids) <= 5 or not all(type(v) is str and re.fullmatch('[A-Za-z0-9_-]{1,256}', v) for v in ids) or len(set(ids)) != len(ids):
        raise BridgeError('INVALID_BINDING')
    if instance_id is not None and value['instance_id'] != instance_id:
        raise BridgeError('INSTANCE_MISMATCH')
    return value


def approve_resources(state, resource_ids, generation=None):
    """Serialize grant updates; revocation markers always dominate stale JSON."""
    lock=safe_path(Path(state)/'config/control-write-lock')
    try:lock.mkdir(mode=0o700)
    except FileExistsError:raise BridgeError('CONTROL_UPDATE_BUSY') from None
    try:
        current=load_control(state)
        if generation is not None and current['generation']!=generation:raise BridgeError('BRIDGE_REVOKED')
        ids=list(dict.fromkeys([*current['allowed_resource_ids'],*resource_ids]))
        if len(ids)>5 or not all(type(v) is str and re.fullmatch('[A-Za-z0-9_-]{1,256}',v) for v in ids):raise BridgeError('BATCH_SOURCE_LIMIT')
        current['allowed_resource_ids']=ids
        publish(Path(state)/'config/dws-bridge.json',current,replace=True)
        return load_control(state)
    finally:lock.rmdir()


def revoke_control(state):
    """Permanent generation fence, published before any replaceable control."""
    path=Path(state)/'config/dws-bridge.json'
    try:current=read_private(path,65536)
    except FileNotFoundError:current={}
    generation=current.get('generation') if type(current) is dict else None
    if type(generation) is str and re.fullmatch('[a-f0-9]{32}',generation):
        publish(Path(state)/'config'/('bridge-revoked-'+generation+'.json'),{'generation':generation,'revoked':True})
    lock=safe_path(Path(state)/'config/control-write-lock')
    try:lock.mkdir(mode=0o700)
    except FileExistsError:
        if generation:return  # the permanent fence already disables the binding
        raise BridgeError('CONTROL_UPDATE_BUSY') from None
    try:publish(path,{'enabled':False},replace=True)
    finally:lock.rmdir()


def spool(state):
    """Create and validate the private import and batch worker spool directories."""
    root = private_dir(Path(state) / 'import-bridge', create=True)
    for name in ('requests', 'results', 'claimed', 'cancel', 'progress','batch-requests','batch-results','batch-claimed'):
        private_dir(root / name, create=True)
    return root


REQUEST_KEYS = set('version instance_id generation binding_id leader_id resource_id attempt_id expires_at'.split())


def validate_request(value, control):
    """Require an approved resource and current binding within the bounded read deadline."""
    if type(value) is not dict or set(value) != REQUEST_KEYS or type(value['version']) is not int or value['version'] != 1:
        raise BridgeError('INVALID_BRIDGE_REQUEST')
    for k in ('instance_id', 'generation', 'binding_id', 'leader_id'):
        if value[k] != control[k]:
            raise BridgeError('BINDING_MISMATCH')
    if value['resource_id'] not in control['allowed_resource_ids']:
        raise BridgeError('SOURCE_NOT_APPROVED')
    if type(value['attempt_id']) is not str or not re.fullmatch('[a-f0-9]{32}', value['attempt_id']):
        raise BridgeError('INVALID_BRIDGE_REQUEST')
    if type(value['expires_at']) is not int or not time.time() < value['expires_at'] <= min(time.time() + 65, control['expires_at']):
        raise BridgeError('READ_DEADLINE_EXCEEDED')
    return value
