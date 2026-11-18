"""Owner-only, memory-only DingTalk native audio feasibility probe."""
import hashlib
import json
import secrets
import threading
import time

import httpx
from fastapi import Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import admin_center as admin
from app.personal_policy import decode, private_bytes, secret

TRANSPORT = None
_TICKETS = {}
_TICKET_LOCK = threading.Lock()
JS_APIS = ['startRecord', 'stopRecord', 'onRecordEnd', 'translateVoice',
           'device.audio.startRecord', 'device.audio.stopRecord',
           'device.audio.onRecordEnd', 'device.audio.translateVoice']
LIMIT = 2 * 1024 * 1024


def _agent_id():
    try:
        value = decode(private_bytes(admin.m.settings.state_dir / 'config/owner-push-policy.json'))['agent_id']
        if type(value) is not int or not 0 < value < 2**63:
            raise ValueError()
        return value
    except (OSError, ValueError, TypeError, KeyError):
        admin._problem('NATIVE_AUDIO_NOT_CONFIGURED', 503)


def _token(client, cfg):
    response = client.post('https://api.dingtalk.com/v1.0/oauth2/accessToken',
                           json={'appKey': cfg['client_id'], 'appSecret': secret(cfg)})
    response.raise_for_status()
    if len(response.content) > 65536:
        raise ValueError()
    value = response.json()['accessToken']
    if type(value) is not str or not value or len(value) > 8192:
        raise ValueError()
    return value


class DownloadBody(BaseModel):
    media_id: str = Field(min_length=1, max_length=512, strict=True)


def register(app, admin_user):
    @app.get('/api/v1/admin/native-audio/jsapi-config')
    def config(url: str = Query(''), user=Depends(admin_user)):
        cfg, _, _ = admin._cfg_scope()
        if len(url) > 2048 or '#' in url or not url.startswith(cfg['public_origin'] + '/app/'):
            admin._problem('NATIVE_AUDIO_URL_INVALID', 400)
        agent_id = _agent_id()
        try:
            with _TICKET_LOCK:
                ticket, expires = _TICKETS.get(cfg['client_id'], ('', 0))
                if time.monotonic() >= expires:
                    with httpx.Client(transport=TRANSPORT, timeout=10, trust_env=False) as client:
                        token = _token(client, cfg)
                        response = client.post('https://api.dingtalk.com/v1.0/oauth2/jsapiTickets',
                                               headers={'x-acs-dingtalk-access-token': token})
                        response.raise_for_status()
                        if len(response.content) > 65536:
                            raise ValueError()
                        data = response.json()
                        ticket, ttl = data['jsapiTicket'], data['expireIn']
                        if type(ticket) is not str or not ticket or type(ttl) is not int or ttl <= 300:
                            raise ValueError()
                        _TICKETS[cfg['client_id']] = (ticket, time.monotonic() + min(ttl, 7200) - 300)
        except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError):
            admin._problem('NATIVE_AUDIO_TICKET_UNAVAILABLE', 502)
        nonce, timestamp = secrets.token_hex(16), str(int(time.time() * 1000))
        signature = hashlib.sha1(('jsapi_ticket=' + ticket + '&noncestr=' + nonce +
                                 '&timestamp=' + timestamp + '&url=' + url).encode()).hexdigest()
        return JSONResponse({'agentId': agent_id, 'corpId': cfg['organization_id'],
                             'timeStamp': timestamp, 'nonceStr': nonce, 'signature': signature,
                             'type': 0, 'jsApiList': JS_APIS}, headers={'Cache-Control': 'no-store'})

    @app.post('/api/v1/admin/native-audio/probe-download')
    def download(body: DownloadBody, user=Depends(admin_user)):
        cfg, _, _ = admin._cfg_scope()
        _agent_id()
        try:
            with httpx.Client(transport=TRANSPORT, timeout=10, trust_env=False) as client:
                token = _token(client, cfg)
                with client.stream('GET', 'https://oapi.dingtalk.com/media/downloadFile',
                                   params={'access_token': token, 'media_id': body.media_id}) as response:
                    raw = bytearray()
                    for chunk in response.iter_bytes(chunk_size=16384):
                        raw.extend(chunk[:LIMIT - len(raw)])
                        if len(raw) >= LIMIT:
                            break
                    result = {'http_status': response.status_code,
                              'content_type': response.headers.get('content-type', ''),
                              'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest(),
                              'head_hex': raw[:16].hex(), 'json_error': None}
                    try:
                        data = json.loads(raw)
                        if isinstance(data, dict):
                            result['json_error'] = {key: data[key] for key in ('errcode', 'errmsg') if key in data}
                    except (ValueError, UnicodeError):
                        pass
            return JSONResponse(result, headers={'Cache-Control': 'no-store'})
        except httpx.HTTPError:
            return JSONResponse({'error': 'NETWORK'}, headers={'Cache-Control': 'no-store'})
        except (OSError, ValueError, TypeError, KeyError):
            admin._problem('NATIVE_AUDIO_TICKET_UNAVAILABLE', 502)
