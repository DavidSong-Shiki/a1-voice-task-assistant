"""Admin-only model activation and saved-key management for the admin center.
Routes use the model catalog and private model settings, with a provider probe
before activation. Full keys are never returned or logged."""
import secrets
from datetime import datetime, timezone

import httpx
from fastapi import Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, StrictInt, StrictStr

from app import admin_center as admin, model_catalog as catalog, model_settings as settings
from app.voice_model import ModelError

TRANSPORT = None


class ActivateBody(BaseModel):
    """Validate a versioned model selection with a saved or newly supplied provider key."""
    model_config = ConfigDict(extra='forbid')
    version: StrictInt
    provider: StrictStr
    model: StrictStr
    api_key: StrictStr | None = None
    key_id: StrictStr | None = None
    key_name: StrictStr | None = None


class RenameBody(BaseModel):
    """Validate a versioned saved-key rename request."""
    model_config = ConfigDict(extra='forbid')
    version: StrictInt
    name: StrictStr


def _configured():
    """Reject model operations when the private settings directory is not configured."""
    if settings.settings_dir() is None:
        admin._problem('MODEL_SETTINGS_NOT_CONFIGURED', 503)


def _legacy_file(app):
    """Return the legacy API-key path from the recording analyzer configuration."""
    cfg = getattr(getattr(app.state, 'recording_analyzer', None), 'cfg', {})
    return cfg.get('api_key_file') if isinstance(cfg, dict) else None


def _legacy(app):
    """Read the legacy key, returning None when model configuration is invalid."""
    try:
        return settings.legacy_key(_legacy_file(app))
    except ModelError:
        return None


def _response(app, value):
    """Build uncached catalog and settings JSON exposing only masked key metadata."""
    providers = []
    for identifier, provider in catalog.PROVIDERS.items():
        models = []
        for model in provider['models']:
            label = model['id'] + ('（推荐）' if model.get('recommended') else '')
            label += f" · 输入 {model['in_cents']/100:g} / 输出 {model['out_cents']/100:g} 元每百万 tokens"
            models.append({'id': model['id'], 'label': label, 'name': label})
        providers.append({'id': identifier, 'label': provider['label'], 'name': provider['label'], 'models': models, 'note': provider.get('note')})
    entries = value['keys'] if value else []
    legacy = _legacy(app) if value is None else None
    if legacy:
        entries = [{'id': 'legacy', 'provider': 'deepseek', 'name': '当前 DeepSeek Key', 'key': legacy, 'updated_at': None}]
    keys = [{'id': entry['id'], 'provider': entry['provider'], 'name': entry['name'],
             'last4': entry['key'][-4:], 'masked': '••••••••' + entry['key'][-4:],
             'updated_at': entry['updated_at'],
             'in_use': entry['id'] == (value['active']['key_id'] if value else 'legacy')} for entry in entries]
    return JSONResponse({'version': value['version'] if value else 0,
                         'active': value['active'] if value else {'provider': 'deepseek', 'model': 'deepseek-flash', 'key_id': 'legacy' if legacy else None},
                         'status': value['status'] if value else 'unverified',
                         'checked_at': value['checked_at'] if value else None,
                         'providers': providers, 'keys': keys}, headers={'Cache-Control': 'no-store'})


def _error(error):
    """Translate model settings failures into conflict or unavailable responses."""
    code = str(error)
    admin._problem(code, 409 if code == 'VERSION_CONFLICT' else 503)


def _name(name, keys, provider, key_id=None):
    """Validate a trimmed key name that is unique within its provider."""
    name = name.strip() if isinstance(name, str) else ''
    if not 1 <= len(name) <= 30 or any(entry['provider'] == provider and entry['id'] != key_id and entry['name'].casefold() == name.casefold() for entry in keys):
        admin._problem('MODEL_KEY_NAME_INVALID', 400)
    return name


def register(app, admin_user):
    """Register model catalog, activation, rename, and deletion routes for administrators."""
    @app.get('/api/v1/admin/model')
    def get_model(user=Depends(admin_user)):
        """Return current model settings and masked keys, including legacy fallback."""
        _configured()
        try:
            return _response(app, settings.load())
        except ModelError as error:
            _error(error)

    @app.post('/api/v1/admin/model/activate')
    async def activate(body: ActivateBody, user=Depends(admin_user)):
        """Probe the requested model and persist activation only after successful validation."""
        _configured()
        try:
            current = settings.load()
            version = current['version'] if current else 0
            if body.version != version:
                admin._problem('VERSION_CONFLICT', 409)
            if not catalog.lookup(body.provider, body.model):
                admin._problem('MODEL_PROVIDER_INVALID', 400)
            keys = list(current['keys']) if current else []
            saved = None
            if body.api_key:
                if not settings.valid_key(body.api_key):
                    admin._problem('MODEL_KEY_INVALID', 400)
                name = _name(body.key_name, keys, body.provider)
                if len(keys) >= 20:
                    admin._problem('MODEL_KEY_LIMIT', 400)
                saved = {'id': 'k_' + secrets.token_hex(6), 'provider': body.provider,
                         'name': name, 'key': body.api_key}
            elif body.key_id == 'legacy' and current is None and body.provider == 'deepseek':
                key = _legacy(app)
                if key:
                    saved = {'id': 'k_' + secrets.token_hex(6), 'provider': 'deepseek',
                             'name': '当前 DeepSeek Key', 'key': key}
            elif body.key_id:
                saved = next((entry for entry in keys if entry['id'] == body.key_id and entry['provider'] == body.provider), None)
                if saved is None:
                    admin._problem('MODEL_KEY_NOT_FOUND', 404)
            if saved is None:
                admin._problem('MODEL_KEY_INVALID', 400)
            key = saved['key']
            # Probe before saving so failed credentials do not replace the active configuration.
            payload = {'model': body.model, 'messages': [{'role': 'system', 'content': '只输出JSON'},
                       {'role': 'user', 'content': '返回 {"ok":true}'}],
                       'response_format': {'type': 'json_object'}, 'temperature': 0,
                       'max_tokens': 32, 'stream': False, **catalog.payload_fields(body.provider)}
            try:
                # Keep bearer credentials off redirect targets and environment-configured proxies.
                async with httpx.AsyncClient(timeout=10, trust_env=False, follow_redirects=False,
                                             transport=TRANSPORT or httpx.AsyncHTTPTransport(retries=0)) as client:
                    response = await client.post(catalog.PROVIDERS[body.provider]['url'],
                                                 headers={'Authorization': 'Bearer ' + key}, json=payload)
                if response.status_code in (401, 403):
                    admin._problem('MODEL_KEY_INVALID', 400)
                if response.status_code != 200:
                    admin._problem('MODEL_UNREACHABLE', 502)
                data = response.json()
                if not catalog.response_model_ok(body.provider, body.model, data.get('model')) or data['choices'][0]['finish_reason'] != 'stop':
                    admin._problem('MODEL_UNREACHABLE', 502)
                message = data['choices'][0]['message']
                if (not isinstance(message.get('content'), str) or not message['content']
                        or 'tool_calls' in message or message.get('reasoning_content') not in (None, '')):
                    admin._problem('MODEL_UNREACHABLE', 502)
            except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError):
                admin._problem('MODEL_UNREACHABLE', 502)
            at = datetime.now(timezone.utc).isoformat()
            active = {'provider': body.provider, 'model': body.model, 'key_id': saved['id']}
            if 'updated_at' not in saved:
                saved['updated_at'] = at
                keys.append(saved)
            audit = list(current['audit']) if current else []
            audit.append({'at': at, 'actor': user['id'], 'action': 'activate',
                          'key_id': saved['id'], 'name': saved['name'],
                          'from': current['active'] if current else {'provider': 'deepseek', 'model': 'deepseek-flash'},
                          'to': active, 'result': 'ok'})
            value = {'schema_version': 2, 'version': version + 1, 'active': active, 'keys': keys,
                     'checked_at': at, 'status': 'ok', 'audit': audit[-50:]}
            # Recheck the version at persistence to reject concurrent settings changes.
            settings.save(value, expected_version=version)
            return _response(app, value)
        except ModelError as error:
            _error(error)

    @app.patch('/api/v1/admin/model/keys/{key_id}')
    def rename_key(key_id: str, body: RenameBody, user=Depends(admin_user)):
        """Rename a saved key using the request version to detect stale changes."""
        return manage_key(key_id, body.version, user, name=body.name)

    @app.delete('/api/v1/admin/model/keys/{key_id}')
    def delete_key(key_id: str, version: int, user=Depends(admin_user)):
        """Delete an unused saved key using the supplied settings version."""
        return manage_key(key_id, version, user)

    def manage_key(key_id, version, user, *, name=None):
        """Apply a version-checked key rename or deletion and append a bounded audit entry."""
        _configured()
        try:
            value = settings.load()
            if version != (value['version'] if value else 0):
                admin._problem('VERSION_CONFLICT', 409)
            entry = next((entry for entry in value['keys'] if entry['id'] == key_id), None) if value else None
            if entry is None:
                admin._problem('MODEL_KEY_NOT_FOUND', 404)
            at = datetime.now(timezone.utc).isoformat()
            if name is not None:
                entry['name'] = _name(name, value['keys'], entry['provider'], key_id)
                entry['updated_at'] = at
                action = 'rename'
            else:
                # The active model must retain its key until another selection is activated.
                if value['active']['key_id'] == key_id:
                    admin._problem('MODEL_KEY_IN_USE', 409)
                value['keys'].remove(entry)
                action = 'delete'
            value['version'] += 1
            value['audit'] = (value['audit'] + [{'at': at, 'actor': user['id'], 'action': action,
                'key_id': key_id, 'name': entry['name'], 'result': 'ok'}])[-50:]
            # Recheck the version at persistence to reject concurrent settings changes.
            settings.save(value, expected_version=version)
            return _response(app, value)
        except ModelError as error:
            _error(error)
