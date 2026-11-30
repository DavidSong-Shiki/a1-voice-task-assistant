"""Share DingTalk native recording configuration and streaming download helpers.
Leader recording routes and the admin probe reuse the same transport hook.
Cache tickets under a lock and sign only URLs within the configured workbench origin;
callers enforce audio byte limits while consuming the download stream.
"""
import hashlib
import secrets
import threading
import time

import httpx
from fastapi.responses import JSONResponse

from app import admin_center as admin
from app.personal_policy import decode, private_bytes, secret

_TICKETS = {}
_TICKET_LOCK = threading.Lock()
JS_APIS = ['startRecord', 'stopRecord', 'onRecordEnd',
           'device.audio.startRecord', 'device.audio.stopRecord', 'device.audio.onRecordEnd']


def _agent_id():
    """Read and validate the native-recording app agent ID from the private push policy."""
    try:
        value = decode(private_bytes(admin.m.settings.state_dir / 'config/owner-push-policy.json'))['agent_id']
        if type(value) is not int or not 0 < value < 2**63:
            raise ValueError()
        return value
    except (OSError, ValueError, TypeError, KeyError):
        admin._problem('NATIVE_AUDIO_NOT_CONFIGURED', 503)


def _token(client, cfg):
    """Obtain and validate a bounded DingTalk token using the configured app credentials."""
    response = client.post('https://api.dingtalk.com/v1.0/oauth2/accessToken',
                           json={'appKey': cfg['client_id'], 'appSecret': secret(cfg)})
    response.raise_for_status()
    if len(response.content) > 65536:
        raise ValueError()
    value = response.json()['accessToken']
    if type(value) is not str or not value or len(value) > 8192:
        raise ValueError()
    return value


def config_response(url, js_apis=JS_APIS):
    """Return no-store JSAPI signing data for an allowed workbench URL using cached tickets."""
    from app import native_audio_probe as probe
    cfg, _, _ = admin._cfg_scope()
    if len(url) > 2048 or '#' in url or not url.startswith(cfg['public_origin'] + '/app/'):
        admin._problem('NATIVE_AUDIO_URL_INVALID', 400)
    agent_id = _agent_id()
    try:
        with _TICKET_LOCK:
            ticket, expires = _TICKETS.get(cfg['client_id'], ('', 0))
            if time.monotonic() >= expires:
                with httpx.Client(transport=probe.TRANSPORT, timeout=10, trust_env=False) as client:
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
                    # Refresh five minutes early and cap reuse at two hours using a monotonic clock.
                    _TICKETS[cfg['client_id']] = (ticket, time.monotonic() + min(ttl, 7200) - 300)
    except (httpx.HTTPError, OSError, ValueError, TypeError, KeyError):
        admin._problem('NATIVE_AUDIO_TICKET_UNAVAILABLE', 502)
    nonce, timestamp = secrets.token_hex(16), str(int(time.time() * 1000))
    signature = hashlib.sha1(('jsapi_ticket=' + ticket + '&noncestr=' + nonce +
                             '&timestamp=' + timestamp + '&url=' + url).encode()).hexdigest()
    return JSONResponse({'agentId': agent_id, 'corpId': cfg['organization_id'],
                         'timeStamp': timestamp, 'nonceStr': nonce, 'signature': signature,
                         'type': 0, 'jsApiList': js_apis}, headers={'Cache-Control': 'no-store'})


def download_chunks(media_id):
    # Keep the existing probe hook as the single transport for both entry points.
    """Yield the media HTTP response then byte chunks while keeping its client open."""
    from app import native_audio_probe as probe
    cfg, _, _ = admin._cfg_scope()
    with httpx.Client(transport=probe.TRANSPORT, timeout=10, trust_env=False) as client:
        token = _token(client, cfg)
        with client.stream('GET', 'https://oapi.dingtalk.com/media/downloadFile',
                           params={'access_token': token, 'media_id': media_id}) as response:
            yield response
            yield from response.iter_bytes(chunk_size=16384)
