"""Expose the owner-only admin feasibility probe for DingTalk native audio.
Use shared configuration/download helpers and retain downloaded bytes only in memory.
The capped diagnostic response proves neither a complete recording nor a saved upload.
"""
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
    """Require one bounded native media identifier for the admin diagnostic download."""
    media_id: str = Field(min_length=1, max_length=512, strict=True)


def register(app, admin_user):
    """Register authenticated admin JSAPI and memory-only download probe routes."""
    @app.get('/api/v1/admin/native-audio/jsapi-config')
    def config(url: str = Query(''), user=Depends(admin_user)):
        """Return signing configuration with the probe's additional voice-translation APIs."""
        return config_response(url, JS_APIS)

    @app.post('/api/v1/admin/native-audio/probe-download')
    def download(body: DownloadBody, user=Depends(admin_user)):
        """Inspect at most the diagnostic byte limit and return metadata without persisting audio."""
        _agent_id()
        try:
            chunks = download_chunks(body.media_id)
            try:
                response = next(chunks)
                raw = bytearray()
                for chunk in chunks:
                    # The capped prefix size/hash does not attest to the full recording.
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
