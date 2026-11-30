"""DingTalk micro-app tile visibility for the owner and active delegates only.
Admin grant flows and reconciliation call this module; login authorization remains
separate, enforced by personal sessions and grant rows. Read before each write,
preserve deptVisibleScopes and isHidden, keep the owner and a nonempty user list,
and read back every update. Serialize with the state-directory lock; never call
the provider while the personal-authorization commit gate is held."""
from app import platform_fs as pfs
import os
import stat
from contextlib import contextmanager
from pathlib import Path

import httpx
from sqlalchemy import text

from app import demo_mvp as m
from app.service import unpack

TOKEN_URL = 'https://api.dingtalk.com/v1.0/oauth2/accessToken'
VISIBLE_URL = 'https://oapi.dingtalk.com/microapp/visible_scopes'
SET_URL = 'https://oapi.dingtalk.com/microapp/set_visible_scopes'
POLICY_FILE = 'config/owner-push-policy.json'
LOCK_FILE = 'config/app-visibility.lock'
MAX_BODY = 65536

MESSAGES = {
    'DINGTALK_VISIBILITY_NOT_CONFIGURED': '钉钉微应用可见范围尚未配置，无法同步。',
    'DINGTALK_VISIBILITY_SYNC_FAILED': '钉钉工作台可见范围同步失败，请稍后重试。',
    'DINGTALK_VISIBILITY_BUSY': '可见范围同步正在进行，请稍后重试。',
    'DINGTALK_VISIBILITY_UNSAFE': '可见范围数据不安全，已停止同步。',
    'DINGTALK_VISIBILITY_SYNC_PENDING': '负责人权限已撤销，钉钉工作台可见范围待同步。',
}


class VisibilityError(Exception):
    """Carry a sanitized visibility failure code, status, and optional stage details."""
    def __init__(self, code, status=502, details=None, message=None):
        """Initialize the visibility failure with its public message and structured metadata."""
        self.code = code
        self.status = status
        self.details = details
        self.message = message or MESSAGES.get(code, code)
        super().__init__(self.message)


def _fail(code, status=502, details=None, message=None):
    """Raise a structured visibility error without exposing provider credentials."""
    raise VisibilityError(code, status, details, message)


def _text(value, *, limit=256):
    """Return a bounded identifier without whitespace, control characters, or commas."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > limit:
        return None
    if any(ord(char) < 32 or char.isspace() or char == ',' for char in value):
        return None
    return value


def _native(value):
    """Validate one native DingTalk user identifier."""
    return _text(value)


def _users(value):
    """Validate and deduplicate a provider user list while preserving order."""
    if not isinstance(value, list):
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': 'scope'})
    result = []
    for item in value:
        native = _native(item)
        if native is None:
            _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': 'scope'})
        if native not in result:
            result.append(native)
    return result


def _departments(value):
    """Validate and deduplicate positive provider department identifiers."""
    if not isinstance(value, list):
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': 'scope'})
    result = []
    for item in value:
        if type(item) is not int or not 0 < item < 2 ** 63:
            _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': 'scope'})
        if item not in result:
            result.append(item)
    return result


def _client():
    """Patchable in tests; production uses a bounded, proxy-free client."""
    return httpx.Client(timeout=10, follow_redirects=False, trust_env=False)


def _body(response, stage):
    """Decode a bounded successful JSON response or raise a stage-specific error."""
    if response.status_code != 200:
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': stage})
    if len(response.content) > MAX_BODY:
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': stage})
    try:
        value = response.json()
    except (ValueError, TypeError):
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': stage})
    if not isinstance(value, dict):
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': stage})
    return value


def _token(cfg, client):
    """Fetch and validate an access token using the private application credentials."""
    from app.personal_policy import PolicyError, secret
    try:
        app_secret = secret(cfg)
    except (PolicyError, OSError, ValueError, TypeError):
        _fail('DINGTALK_VISIBILITY_NOT_CONFIGURED', 503)
    app_key = cfg.get('client_id')
    if not isinstance(app_key, str) or not app_key:
        _fail('DINGTALK_VISIBILITY_NOT_CONFIGURED', 503)
    try:
        response = client.post(TOKEN_URL, json={
            'appKey': app_key,
            'appSecret': app_secret,
        })
    except httpx.HTTPError:
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': 'token'})
    value = _body(response, 'token')
    token = value.get('accessToken')
    expires = value.get('expireIn')
    if not isinstance(token, str) or not 1 <= len(token) <= 8192 \
            or any(ord(char) < 33 for char in token):
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': 'token'})
    if type(expires) is not int or not 60 <= expires <= 86400:
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': 'token'})
    return token


def configuration(cfg):
    """Return the validated agentId, without requiring the push switch or expiry."""
    from app.personal_policy import PolicyError, decode, private_bytes, scope_hash
    path = Path(m.settings.state_dir) / POLICY_FILE
    try:
        if not path.is_absolute():
            raise ValueError()
        value = decode(private_bytes(path, 16384))
        if type(value) is not dict or value.get('version') not in (2, 3):
            raise ValueError()
        agent = value.get('agent_id')
        if type(value.get('version')) is not int or type(agent) is not int \
                or not 0 < agent < 2 ** 63:
            raise ValueError()
        if value.get('owner_scope_sha256') != scope_hash(cfg):
            raise ValueError()
        return agent
    except (PolicyError, OSError, ValueError, TypeError, KeyError):
        _fail('DINGTALK_VISIBILITY_NOT_CONFIGURED', 503)


def _scope(client, agent, token):
    """Read and validate the current provider user, department, and hidden scopes."""
    try:
        response = client.post(VISIBLE_URL, params={'access_token': token},
                               json={'agentId': agent})
    except httpx.HTTPError:
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': 'read'})
    value = _body(response, 'read')
    if type(value.get('errcode')) is not int or value.get('errcode') != 0:
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': 'read'})
    hidden = value.get('isHidden')
    if type(hidden) is not bool:
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': 'read'})
    return {'users': _users(value.get('userVisibleScopes')),
            'departments': _departments(value.get('deptVisibleScopes')),
            'is_hidden': hidden}


def _write(client, agent, token, scope, owner, expected_departments, expected_hidden):
    """Write an owner-preserving scope and verify the provider read-back matches it."""
    users = list(scope['users'])
    if not users or owner not in users:
        _fail('DINGTALK_VISIBILITY_UNSAFE', 409, {'stage': 'guard'})
    # User reconciliation must not silently widen department access or change tile hiding.
    if scope['departments'] != expected_departments or scope['is_hidden'] is not expected_hidden:
        _fail('DINGTALK_VISIBILITY_UNSAFE', 409, {'stage': 'preserve'})
    body = {
        'agentId': agent,
        'userVisibleScopes': users,
        'deptVisibleScopes': scope['departments'],
        'isHidden': scope['is_hidden'],
    }
    try:
        response = client.post(SET_URL, params={'access_token': token}, json=body)
    except httpx.HTTPError:
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': 'write'})
    value = _body(response, 'write')
    if type(value.get('errcode')) is not int or value.get('errcode') != 0:
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': 'write'})
    # A provider acknowledgement alone does not prove the desired visibility was applied.
    verified = _scope(client, agent, token)
    if set(verified['users']) != set(users) \
            or set(verified['departments']) != set(scope['departments']) \
            or verified['is_hidden'] is not scope['is_hidden']:
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': 'verify'})
    return verified


@contextmanager
def lock(state):
    """Non-blocking cross-process visibility lock, owned by the state directory."""
    path = Path(state) / LOCK_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | pfs.NOFOLLOW, 0o600)
    except OSError:
        _fail('DINGTALK_VISIBILITY_UNSAFE', 409, {'stage': 'lock'})
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            _fail('DINGTALK_VISIBILITY_UNSAFE', 409, {'stage': 'lock'})
        pfs.chmod_private(fd)
        try:
            pfs.lock(fd, blocking=False)
        except BlockingIOError:
            _fail('DINGTALK_VISIBILITY_BUSY', 503)
        yield
    finally:
        # Closing the descriptor releases the process lock on every exit path.
        os.close(fd)


def _read_scope(cfg):
    """Return the configured agent and current provider visibility scope."""
    agent = configuration(cfg)
    with _client() as client:
        token = _token(cfg, client)
        return agent, _scope(client, agent, token)


def align(cfg, state, *, add_native=(), remove_actors=(), _locked=False):
    """Apply one bounded owner-preserving update and verify the provider state."""
    from app.delegate_grant import actor_id
    adds = tuple(add_native)
    with (lock(state) if not _locked else _nullcontext()):
        agent = configuration(cfg)
        owner = cfg['owner_user_id']
        with _client() as client:
            token = _token(cfg, client)
            current = _scope(client, agent, token)
            users = list(current['users'])
            departments = list(current['departments'])
            hidden = current['is_hidden']
            owner_added = False
            if owner not in users:
                users.insert(0, owner)
                owner_added = True
            removed = 0
            remove = set(remove_actors)
            if remove:
                kept = []
                for user in users:
                    if user == owner:
                        kept.append(user)
                    elif actor_id(cfg['organization_id'], user) in remove:
                        removed += 1
                    else:
                        kept.append(user)
                users = kept
            target_added = False
            for index, native in enumerate(adds):
                valid = _native(native)
                if valid is None:
                    _fail('DINGTALK_VISIBILITY_UNSAFE', 409, {'stage': 'target'})
                if valid == owner:
                    continue
                if valid not in users:
                    users.append(valid)
                    if index == 0:
                        target_added = True
            # Preserve order while removing any duplicate introduced by inputs.
            deduped = []
            for user in users:
                if user not in deduped:
                    deduped.append(user)
            users = deduped
            if not users or owner not in users:
                _fail('DINGTALK_VISIBILITY_UNSAFE', 409, {'stage': 'guard'})
            changed = users != current['users'] or departments != current['departments']
            if not changed:
                return {'changed': False, 'added': 0, 'removed': 0,
                        'target_added': False, 'owner_added': owner_added,
                        'owner_present': owner in users,
                        'users': len(users), 'departments': len(departments),
                        'is_hidden': hidden}
            try:
                _write(client, agent, token,
                       {'users': users, 'departments': departments, 'is_hidden': hidden},
                       owner, current['departments'], current['is_hidden'])
            except VisibilityError as error:
                # The provider write may have landed even when the read-back
                # failed.  Callers need this flag to compensate the newly added
                # user instead of leaving an ordinary employee visible.
                if target_added:
                    details = dict(error.details or {})
                    details.update({'target_added': True, 'provider_write_attempted': True})
                    error.details = details
                raise
            return {'changed': True, 'added': len(users) - len(current['users']) + removed,
                    'removed': removed, 'target_added': target_added,
                    'owner_added': owner_added, 'owner_present': owner in users,
                    'users': len(users), 'departments': len(departments),
                    'is_hidden': hidden}


class _nullcontext:
    """Provide a no-op context when the caller already holds the visibility lock."""
    def __enter__(self):
        """Enter without acquiring another lock and return this context."""
        return self

    def __exit__(self, *exc):
        """Leave the context without suppressing exceptions."""
        return False


def native_identifier(db, identifier, cfg=None):
    """Resolve one stable directory id to its native DingTalk userid, never log it."""
    from app.enterprise_directory import current, stable_id
    from app.directory_provider import DirectoryError
    try:
        directory_cfg, _, _, value = current(db)
        if cfg is not None and directory_cfg['organization_id'] != cfg['organization_id']:
            raise ValueError()
        person = (value.get('payload') or {}).get('employees', {}).get(identifier)
        native = person.get('source_user_id') if isinstance(person, dict) else None
        if value.get('synthetic') is True or not isinstance(person, dict) \
                or person.get('availability') != 'present' or _native(native) is None:
            raise ValueError()
        # Bind the native user to the requested stable ID before any provider write.
        if stable_id('user', directory_cfg['organization_id'], native) != identifier:
            raise ValueError()
        return native
    except VisibilityError:
        raise
    except (DirectoryError, ValueError, TypeError, KeyError):
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502, {'stage': 'directory'})


def _plan(db, cfg):
    """Internal reconcile plan; callers must not print native ids from it."""
    from app.delegate_grant import employee_for_actor, grants
    owner = cfg['owner_user_id']
    _, current = _read_scope(cfg)
    wanted = {owner}
    unresolved = 0
    pending = 0
    pending_rows = []
    for row in grants(db, cfg):
        value = unpack(row)
        if value.get('visibility_pending') is True:
            pending += 1
            pending_rows.append((row.id, row.version))
        if value.get('enabled') is not True:
            continue
        actor = value.get('actor_id')
        if not isinstance(actor, str) or not actor.startswith('pilot-delegate-'):
            unresolved += 1
            continue
        try:
            wanted.add(native_identifier(db, employee_for_actor(actor), cfg))
        except VisibilityError:
            unresolved += 1
    missing = [native for native in wanted if native not in current['users']]
    extra = [native for native in current['users'] if native not in wanted]
    return {'agent': True, 'current': current, 'wanted': wanted,
            'missing': missing, 'extra': extra, 'pending': pending,
            'pending_rows': pending_rows, 'unresolved': unresolved,
            'owner_present': owner in current['users']}


def status(db, cfg):
    """Return reconciliation counts and alignment status without exposing native user IDs."""
    plan = _plan(db, cfg)
    current = plan['current']
    return {
        'aligned': not plan['missing'] and not plan['extra']
        and plan['unresolved'] == 0 and plan['owner_present'],
        'visible_users': len(current['users']),
        'visible_departments': len(current['departments']),
        'desired_users': len(plan['wanted']),
        'missing': len(plan['missing']),
        'extra': len(plan['extra']),
        'pending': plan['pending'],
        'unresolved': plan['unresolved'],
        'owner_present': plan['owner_present'],
        'is_hidden': current['is_hidden'],
    }


def _clear_pending(db, cfg, planned=None):
    """Clear committed visibility retry markers that match the planned grant snapshots."""
    from app.delegate_grant import grants
    rows = [row for row in grants(db, cfg) if unpack(row).get('visibility_pending') is True]
    if planned is not None:
        # Only clear markers that were planned before the provider write.  A
        # concurrent revoke that commits its marker during this call must keep
        # its own durable retry state.
        snapshots = set(planned)
        rows = [row for row in rows if (row.id, row.version) in snapshots]
    if not rows:
        return 0
    db.execute(text('BEGIN IMMEDIATE'))
    cleared = 0
    for row in rows:
        value = unpack(row)
        if value.get('visibility_pending') is not True:
            continue
        for key in ('visibility_pending', 'visibility_pending_at', 'visibility_pending_code'):
            value.pop(key, None)
        value['visibility_synced_at'] = m.now()
        m._cas(db, row, row.version, value)
        cleared += 1
    m._new(db, 'audit', {
        'event': 'delegate_visibility_reconciled',
        'actor': {'id': 'app-visibility', 'name': '可见范围同步'},
        'resource_id': None,
        'details': {'pending_cleared': cleared, 'via': 'app_visibility'},
    })
    db.commit()
    return cleared


def apply(db, cfg):
    """Reconcile visibility under its lock and clear only successfully handled pending markers."""
    plan = _plan(db, cfg)
    if plan['unresolved']:
        _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502,
              {'stage': 'directory', 'unresolved': plan['unresolved']})
    if not plan['missing'] and not plan['extra']:
        cleared = _clear_pending(db, cfg, plan['pending_rows'])
        return {'changed': False, 'added': 0, 'removed': 0,
                'pending_cleared': cleared, **status(db, cfg)}
    from app.delegate_grant import actor_id
    with lock(m.settings.state_dir):
        # Re-read inside the lock so the write is based on current provider state.
        plan = _plan(db, cfg)
        if plan['unresolved']:
            _fail('DINGTALK_VISIBILITY_SYNC_FAILED', 502,
                  {'stage': 'directory', 'unresolved': plan['unresolved']})
        remove = [actor_id(cfg['organization_id'], native) for native in plan['extra']]
        result = align(cfg, m.settings.state_dir,
                       add_native=tuple(plan['missing']), remove_actors=tuple(remove),
                       _locked=True)
        cleared = _clear_pending(db, cfg, plan['pending_rows'])
        report = status(db, cfg)
        return {'changed': result['changed'], 'added': max(0, result['added']),
                'removed': result['removed'], 'pending_cleared': cleared, **report}
