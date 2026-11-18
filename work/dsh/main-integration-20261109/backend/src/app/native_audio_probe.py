"""Owner-only, memory-only DingTalk native audio feasibility probe."""
import hashlib
import json

import httpx
from fastapi import Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import admin_center as admin
from app.native_audio import _agent_id, _TICKETS, config_response, download_chunks

TRANSPORT = None
JS_APIS = ['startRecord', 'stopRecord', 'onRecordEnd', 'translateVoice',
           'device.audio.startRecord', 'device.audio.stopRecord',
           'device.audio.onRecordEnd', 'device.audio.translateVoice']
LIMIT = 2 * 1024 * 1024


class DownloadBody(BaseModel):
    media_id: str = Field(min_length=1, max_length=512, strict=True)


def register(app, admin_user):
    @app.get('/api/v1/admin/native-audio/jsapi-config')
    def config(url: str = Query(''), user=Depends(admin_user)):
        return config_response(url, JS_APIS)

    @app.post('/api/v1/admin/native-audio/probe-download')
    def download(body: DownloadBody, user=Depends(admin_user)):
        _agent_id()
        try:
            chunks = download_chunks(body.media_id)
            try:
                response = next(chunks)
                raw = bytearray()
                for chunk in chunks:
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
            finally:
                chunks.close()
            return JSONResponse(result, headers={'Cache-Control': 'no-store'})
        except httpx.HTTPError:
            return JSONResponse({'error': 'NETWORK'}, headers={'Cache-Control': 'no-store'})
        except (OSError, ValueError, TypeError, KeyError):
            admin._problem('NATIVE_AUDIO_TICKET_UNAVAILABLE', 502)
