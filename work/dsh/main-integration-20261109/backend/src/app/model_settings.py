"""Store private atomic model settings for admin controls and live request snapshots.
Validate the full document and serialize versioned writes under a filesystem lock.
Invalid existing settings never fall back to a legacy key or default provider.
"""
from app import platform_fs as pfs
import hashlib
import json
import os
import re
import secrets
import stat
from datetime import datetime
from pathlib import Path

from app import model_catalog
from app.personal_policy import private_bytes, decode
from app.voice_model import ModelError


def settings_dir():
    """Return the configured private settings directory, or None when unset."""
    value = os.environ.get('A1_MODEL_SETTINGS_DIR')
    return Path(value) if value else None


def valid_key(value):
    """Return whether a key is bounded printable ASCII without spaces."""
    return isinstance(value, str) and re.fullmatch('[!-~]{8,512}', value) is not None


def _timestamp(value):
    """Return whether the value is an ISO timestamp with an explicit timezone."""
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def _validate_v1(value):
    """Validate the legacy single-key-per-provider settings schema before conversion."""
    if not isinstance(value, dict) or set(value) != {'schema_version', 'version', 'active', 'keys', 'checked_at', 'status', 'audit'}:
        raise ValueError()
    if type(value['schema_version']) is not int or value['schema_version'] != 1 or type(value['version']) is not int or value['version'] < 1:
        raise ValueError()
    active = value['active']
    if not isinstance(active, dict) or set(active) != {'provider', 'model'} or not model_catalog.lookup(active['provider'], active['model']):
        raise ValueError()
    if value['status'] not in ('ok', 'unverified', 'error') or (value['checked_at'] is not None and not _timestamp(value['checked_at'])):
        raise ValueError()
    if not isinstance(value['keys'], dict):
        raise ValueError()
    for provider, entry in value['keys'].items():
        if provider not in model_catalog.PROVIDERS or not isinstance(entry, dict) or set(entry) != {'key', 'updated_at'} or not valid_key(entry['key']) or not _timestamp(entry['updated_at']):
            raise ValueError()
    if active['provider'] not in value['keys']:
        raise ValueError()
    if not isinstance(value['audit'], list) or len(value['audit']) > 50:
        raise ValueError()
    for entry in value['audit']:
        if not isinstance(entry, dict) or set(entry) != {'at', 'actor', 'from', 'to', 'result'} or not _timestamp(entry['at']) or not isinstance(entry['actor'], str) or entry['result'] not in ('ok', 'unverified', 'error'):
            raise ValueError()
        for field in ('from', 'to'):
            target = entry[field]
            if not isinstance(target, dict) or set(target) != {'provider', 'model'} or not model_catalog.lookup(target['provider'], target['model']):
                raise ValueError()
    return value


def _validate(value):
    """Convert valid legacy data and validate the complete multi-key settings schema."""
    if isinstance(value, dict) and type(value.get('schema_version')) is int and value['schema_version'] == 1:
        # Legacy keys gain stable IDs in memory; loading alone never rewrites the private file.
        _validate_v1(value)
        value = {**value, 'schema_version': 2,
                 'keys': [{'id': 'k_' + hashlib.sha256(provider.encode()).hexdigest()[:12],
                           'provider': provider, 'name': '默认', **entry}
                          for provider, entry in value['keys'].items()],
                 'active': {**value['active'], 'key_id': 'k_' + hashlib.sha256(value['active']['provider'].encode()).hexdigest()[:12]},
                 'audit': [{**entry, 'action': 'activate'} for entry in value['audit']]}
    if not isinstance(value, dict) or set(value) != {'schema_version', 'version', 'active', 'keys', 'checked_at', 'status', 'audit'}:
        raise ValueError()
    if type(value['schema_version']) is not int or value['schema_version'] != 2 or type(value['version']) is not int or value['version'] < 1:
        raise ValueError()
    active = value['active']
    if not isinstance(active, dict) or set(active) != {'provider', 'model', 'key_id'} or not model_catalog.lookup(active['provider'], active['model']):
        raise ValueError()
    if value['status'] not in ('ok', 'unverified', 'error') or (value['checked_at'] is not None and not _timestamp(value['checked_at'])):
        raise ValueError()
    if not isinstance(value['keys'], list) or len(value['keys']) > 20:
        raise ValueError()
    ids, names = set(), set()
    for entry in value['keys']:
        if not isinstance(entry, dict) or set(entry) != {'id', 'provider', 'name', 'key', 'updated_at'}:
            raise ValueError()
        identifier, provider, name = entry['id'], entry['provider'], entry['name']
        if not isinstance(identifier, str) or not re.fullmatch(r'k_[0-9a-f]{12}', identifier) or identifier in ids:
            raise ValueError()
        if provider not in model_catalog.PROVIDERS or not isinstance(name, str) or not 1 <= len(name) <= 30 or name != name.strip():
            raise ValueError()
        if (provider, name.casefold()) in names or not valid_key(entry['key']) or not _timestamp(entry['updated_at']):
            raise ValueError()
        ids.add(identifier); names.add((provider, name.casefold()))
    if not any(entry['id'] == active['key_id'] and entry['provider'] == active['provider'] for entry in value['keys']):
        raise ValueError()
    if not isinstance(value['audit'], list) or len(value['audit']) > 50:
        raise ValueError()
    for entry in value['audit']:
        if not isinstance(entry, dict) or not {'at', 'actor', 'action', 'result'} <= set(entry) or set(entry) - {'at', 'actor', 'action', 'result', 'from', 'to', 'key_id', 'name'}:
            raise ValueError()
        if not _timestamp(entry['at']) or not isinstance(entry['actor'], str) or entry['action'] not in ('activate', 'rename', 'delete') or entry['result'] not in ('ok', 'unverified', 'error'):
            raise ValueError()
        for field in ('from', 'to'):
            if field in entry:
                target = entry[field]
                if not isinstance(target, dict) or set(target) not in ({'provider', 'model'}, {'provider', 'model', 'key_id'}) or not model_catalog.lookup(target['provider'], target['model']):
                    raise ValueError()
        if 'key_id' in entry and (not isinstance(entry['key_id'], str) or not re.fullmatch(r'k_[0-9a-f]{12}', entry['key_id'])):
            raise ValueError()
        if 'name' in entry and (not isinstance(entry['name'], str) or not 1 <= len(entry['name']) <= 30 or entry['name'] != entry['name'].strip()):
            raise ValueError()
    return value


def _directory(folder):
    """Require an absolute private directory with no symlink components."""
    if not folder.is_absolute() or any(p.is_symlink() for p in (folder, *folder.parents)):
        raise ValueError()
    info = folder.stat()
    if not stat.S_ISDIR(info.st_mode) or not pfs.private_mode(info.st_mode):
        raise ValueError()


def load():
    """Read bounded private settings, returning None only when unconfigured or missing."""
    folder = settings_dir()
    if folder is None:
        return None
    try:
        _directory(folder)
        try:
            fd = os.open(folder / 'settings.json', os.O_RDONLY | pfs.NOFOLLOW | pfs.NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or not pfs.private_mode(info.st_mode, exact=True) or info.st_size > 65536:
                raise ValueError()
            raw = stream.read(65537)
        if len(raw) > 65536:
            raise ValueError()
        return _validate(decode(raw))
    except (OSError, ValueError, TypeError, KeyError, UnicodeError):
        raise ModelError('MODEL_SETTINGS_INVALID') from None


def save(value, *, expected_version=None):
    """Validate and atomically replace settings under a lock with optional version checking."""
    folder = settings_dir()
    if folder is None:
        raise ModelError('MODEL_SETTINGS_NOT_CONFIGURED')
    temporary = None
    try:
        _directory(folder)
        value = _validate(value)
        raw = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()
        if len(raw) > 65536:
            raise ValueError()
        fd = os.open(folder / '.lock', os.O_CREAT | os.O_RDWR | pfs.NOFOLLOW | pfs.NONBLOCK, 0o600)
        with os.fdopen(fd, 'a', encoding='utf-8') as lock:
            info = os.fstat(lock.fileno())
            if not stat.S_ISREG(info.st_mode) or not pfs.private_mode(info.st_mode, exact=True):
                raise ValueError()
            # Lock before reading the version so concurrent admin updates cannot overwrite each other.
            pfs.lock(lock.fileno(), blocking=True)
            current = load()
            if expected_version is not None and (current['version'] if current else 0) != expected_version:
                raise ModelError('VERSION_CONFLICT')
            temporary = folder / ('.settings-' + secrets.token_hex(16))
            fd = os.open(temporary, os.O_CREAT | os.O_EXCL | pfs.NOFOLLOW | os.O_WRONLY, 0o600)
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            # Readers see complete old or new bytes, never a partial key document.
            os.replace(temporary, folder / 'settings.json')
            pfs.fsync_dir(folder, nofollow=True)
    except ModelError:
        raise
    except (OSError, ValueError, TypeError, KeyError):
        raise ModelError('MODEL_SETTINGS_INVALID') from None
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def legacy_key(file):
    """Read a private legacy key and reject invalid or unavailable content."""
    try:
        key = private_bytes(file, 4096).decode().strip()
        if not valid_key(key):
            raise ValueError()
        return key
    except Exception:
        raise ModelError('MODEL_KEY_NOT_CONFIGURED') from None


def snapshot(legacy_key_file):
    """Capture the active provider, model, key and prices consistently for one request."""
    value = load()
    provider, model = (value['active']['provider'], value['active']['model']) if value else ('deepseek', 'deepseek-flash')
    entry = model_catalog.lookup(provider, model)
    key = next(entry['key'] for entry in value['keys'] if entry['id'] == value['active']['key_id']) if value else legacy_key(legacy_key_file)
    return {'provider': provider, 'model': model, 'url': model_catalog.PROVIDERS[provider]['url'],
            'key': key, 'price_in': entry['in_cents'], 'price_out': entry['out_cents'],
            'payload_fields': model_catalog.payload_fields(provider),
            'settings_version': value['version'] if value else None}
