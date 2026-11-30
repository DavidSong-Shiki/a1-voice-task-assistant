"""Synthetic native recording intake; no external provider calls.
Test native audio intake through member leader-console recording routes.
The member_ai fixture and a configurable MockTransport provide synthetic downloads; ownership, media validation, and idempotency must precede repeated work.
"""
import hashlib
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from test_member_ai_open import member_ai  # noqa: F401
from test_personal_pilot import pilot, ORIGIN  # noqa: F401
from test_native_audio_probe import policy_file
from test_leader_console import ok, recording

L = '/api/v1/leader'
URL = ORIGIN + '/app/?task_id=synthetic'
RAW = b'OggSsynthetic-native-audio'


@pytest.fixture
def native(member_ai, monkeypatch):
    """Provide isolated member recording state and configurable synthetic native-audio responses."""
    from app import native_audio_probe as probe
    lab = member_ai
    calls = []
    response = [lambda: httpx.Response(200, content=RAW)]
    def handle(request):
        """Return mock tokens, tickets, or media after validating the download host and media ID."""
        calls.append(request)
        if request.url.path.endswith('/accessToken'):
            return httpx.Response(200, json={'accessToken': 'synthetic-token'})
        if request.url.path.endswith('/jsapiTickets'):
            return httpx.Response(200, json={'jsapiTicket': 'synthetic-ticket', 'expireIn': 7200})
        assert request.url.host == 'oapi.dingtalk.com'
        assert request.url.path == '/media/downloadFile'
        assert request.url.params['media_id'] == '@synthetic-media'
        return response[0]()
    monkeypatch.setattr(probe, 'TRANSPORT', httpx.MockTransport(handle))
    probe._TICKETS.clear()
    yield {**lab, 'native_calls': calls, 'response': response}
    probe._TICKETS.clear()


def body(item):
    """Build a versioned native-audio request for a synthetic media ID."""
    return {'idempotency_key': uuid4().hex, 'version': item['version'], 'media_id': '@synthetic-media'}


def post(lab, item, payload=None):
    """Submit native audio for the fixture member using an explicit or fresh payload."""
    return lab['c'].post(L + '/recordings/' + item['id'] + '/native-audio', json=payload or body(item))


def test_member_config_signature(native):
    """Expose the expected member recording APIs with an exact URL-bound signature."""
    policy_file(native['pilot'])
    response = native['c'].get(L + '/native-audio/config', params={'url': URL})
    value = ok(response)
    assert response.headers['cache-control'] == 'no-store'
    expected = hashlib.sha1(('jsapi_ticket=synthetic-ticket&noncestr=' + value['nonceStr'] +
                             '&timestamp=' + value['timeStamp'] + '&url=' + URL).encode()).hexdigest()
    assert value['signature'] == expected
    assert value['agentId'] == 123456789
    assert value['corpId'] == native['pilot'].cfg['organization_id']
    assert value['type'] == 0
    assert value['jsApiList'] == ['startRecord', 'stopRecord', 'onRecordEnd',
                                  'device.audio.startRecord', 'device.audio.stopRecord', 'device.audio.onRecordEnd']


@pytest.mark.parametrize('url', ['https://evil.invalid/app/', ORIGIN + '/app/#bad', ORIGIN + '/app/' + 'x' * 2048])
def test_config_invalid_url(native, url):
    """Reject foreign, fragmented, or oversized page URLs."""
    response = native['c'].get(L + '/native-audio/config', params={'url': url})
    assert response.status_code == 400
    assert response.json()['error']['code'] == 'NATIVE_AUDIO_URL_INVALID'


def test_config_anonymous(native):
    """Require authentication before returning native recording configuration."""
    with TestClient(native['pilot'].app, base_url=ORIGIN) as client:
        response = client.get(L + '/native-audio/config', params={'url': URL})
    assert response.status_code == 401


def test_native_audio_saved_queued_and_idempotent(native, monkeypatch):
    """Save and queue native audio once, replay matching requests, and reject conflicting reuse."""
    from app import recording_workflow
    queued = []
    monkeypatch.setattr(recording_workflow, 'queue_after_audio', lambda *args: queued.append(args[2].id) or False)
    item = recording(native['c'], mime_type='audio/ogg', filename='录音-2026-11-18T10:28:00.ogg')
    payload = body(item)
    result = ok(post(native, item, payload))
    assert result['state'] == 'audio_saved'
    assert result['audio_source'] == 'dingtalk_native'
    assert result['sha256'] == hashlib.sha256(RAW).hexdigest()
    assert result['byte_size'] == len(RAW)
    assert queued == [item['id']]
    # A replay must reuse the saved receipt before downloading or queueing audio again.
    count = len(native['native_calls'])
    assert ok(post(native, item, payload)) == result
    assert len(native['native_calls']) == count and queued == [item['id']]
    conflict = post(native, item, {**payload, 'version': payload['version'] + 1})
    assert conflict.status_code == 409
    assert conflict.json()['error']['code'] == 'IDEMPOTENCY_CONFLICT'
    assert len(native['native_calls']) == count


@pytest.mark.parametrize('kind,status,code', [
    ('json', 502, 'NATIVE_AUDIO_DOWNLOAD_FAILED'),
    ('bad_magic', 422, 'AUDIO_FORMAT_INVALID'),
    ('too_large', 413, 'AUDIO_TOO_LARGE'),
])
def test_native_audio_rejects_without_state_change(native, monkeypatch, kind, status, code):
    """Reject download errors, invalid magic, or excess size without saving or queuing audio."""
    from app import leader_console, recording_workflow
    queued = []
    monkeypatch.setattr(recording_workflow, 'queue_after_audio', lambda *args: queued.append(args) or False)
    if kind == 'json':
        native['response'][0] = lambda: httpx.Response(200, json={'errcode': 400, 'errmsg': 'synthetic-error'})
    elif kind == 'bad_magic':
        native['response'][0] = lambda: httpx.Response(200, content=b'not-an-ogg')
    else:
        monkeypatch.setattr(leader_console, 'MAX_BYTES', len(RAW) - 1)
    folder = native['pilot'].state / 'media'
    # Snapshot files before intake so rejection proves cleanup as well as unchanged recording state.
    before = set(folder.iterdir()) if folder.exists() else set()
    item = recording(native['c'], mime_type='audio/ogg')
    response = post(native, item)
    assert response.status_code == status, response.text
    assert response.json()['error']['code'] == code
    saved = ok(native['c'].get(L + '/recordings/' + item['id']))
    assert saved['state'] == 'draft' and saved['sha256'] is None
    assert queued == []
    assert set(folder.iterdir()) == before


def test_native_audio_mime_unsupported(native):
    """Reject unsupported recording MIME types before attempting any native download."""
    item = recording(native['c'], mime_type='audio/webm')
    response = post(native, item)
    assert response.json()['error']['code'] == 'AUDIO_MIME_UNSUPPORTED'
    assert native['native_calls'] == []


def test_member_native_audio_creator_isolation(native):
    """Hide another member's recording and avoid native provider requests."""
    item = recording(native['c'], mime_type='audio/ogg')
    pilot = native['pilot']
    pilot.identity = {'organization_id': pilot.cfg['organization_id'], 'user_id': 'wang-a'}
    other = pilot.login()[0]
    response = other.post(L + '/recordings/' + item['id'] + '/native-audio', json=body(item))
    assert response.status_code == 404
    assert native['native_calls'] == []
