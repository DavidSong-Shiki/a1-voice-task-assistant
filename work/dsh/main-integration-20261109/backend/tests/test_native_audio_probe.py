"""Synthetic owner-only probe tests; no external service or persisted audio.
Test native_audio_probe admin signing and in-memory download endpoints.
The admin fixture and upstream MockTransport provide synthetic tokens, tickets, and audio; probes must not persist audio records.
"""
import hashlib
import json

import httpx
import pytest
from sqlalchemy import func, select

from test_admin_center import admin, pilot  # noqa: F401
from test_personal_pilot import ORIGIN

ROOT = '/api/v1/admin/native-audio'
URL = ORIGIN + '/app/?task_id=synthetic'


@pytest.fixture
def upstream(monkeypatch):
    """Install synthetic token, ticket, and media responses and isolate the shared ticket cache."""
    from app import native_audio_probe as probe
    calls = []
    def handle(request):
        """Validate mock token, ticket, or media requests and return the corresponding synthetic payload."""
        calls.append(request)
        if request.url.path.endswith('/accessToken'):
            assert json.loads(request.content)['appKey'] == 'TEST-CLIENT-ID'
            return httpx.Response(200, json={'accessToken': 'synthetic-token'})
        if request.url.path.endswith('/jsapiTickets'):
            assert request.headers['x-acs-dingtalk-access-token'] == 'synthetic-token'
            return httpx.Response(200, json={'jsapiTicket': 'synthetic-ticket', 'expireIn': 7200})
        assert request.url.params['media_id'] == 'synthetic-media'
        return httpx.Response(200, content=b'#!AMR\nsynthetic-audio', headers={'content-type': 'audio/amr'})
    monkeypatch.setattr(probe, 'TRANSPORT', httpx.MockTransport(handle))
    probe._TICKETS.clear()
    yield calls
    probe._TICKETS.clear()


def policy_file(pilot):
    """Write a private synthetic agent binding into the fixture's policy file."""
    path = pilot.state / 'config/owner-push-policy.json'
    path.write_text(json.dumps({'agent_id': 123456789}))
    path.chmod(0o600)
    return path


def test_ungranted_owner_forbidden(pilot):
    """Refuse native-audio signing for an owner without admin permission."""
    client, _ = pilot.login()
    assert client.get(ROOT + '/jsapi-config', params={'url': URL}).status_code == 403


def test_signature_and_ticket_cache(admin, upstream):
    """Sign the exact page URL and reuse one ticket across two uncached config responses."""
    pilot, client = admin
    policy_file(pilot)
    for _ in range(2):
        response = client.get(ROOT + '/jsapi-config', params={'url': URL})
        assert response.status_code == 200
        assert response.headers['cache-control'] == 'no-store'
        value = response.json()
        # The signature covers the exact page URL, including its task query.
        expected = hashlib.sha1(('jsapi_ticket=synthetic-ticket&noncestr=' + value['nonceStr'] +
                                 '&timestamp=' + value['timeStamp'] + '&url=' + URL).encode()).hexdigest()
        assert value['signature'] == expected
        assert value['agentId'] == 123456789
        assert value['corpId'] == pilot.cfg['organization_id']
        assert value['timeStamp'].isdigit() and len(value['nonceStr']) >= 16
    # Ticket caching should avoid repeated upstream reads without caching the signed config response.
    assert sum(r.url.path.endswith('/jsapiTickets') for r in upstream) == 1


@pytest.mark.parametrize('url', ['https://evil.invalid/app/', ORIGIN + '/app/#bad'])
def test_invalid_url(admin, url):
    """Reject foreign origins and page fragments before signing."""
    _, client = admin
    response = client.get(ROOT + '/jsapi-config', params={'url': url})
    assert response.status_code == 400
    assert response.json()['error']['code'] == 'NATIVE_AUDIO_URL_INVALID'


def test_missing_policy(admin):
    """Return an unavailable-configuration error when the agent binding policy is absent."""
    pilot, client = admin
    (pilot.state / 'config/owner-push-policy.json').unlink(missing_ok=True)
    response = client.get(ROOT + '/jsapi-config', params={'url': URL})
    assert response.status_code == 503
    assert response.json()['error']['code'] == 'NATIVE_AUDIO_NOT_CONFIGURED'


def test_download_in_memory_no_records(admin, upstream):
    """Return audio metadata and digest without adding any persisted records."""
    from app.models import Record, Session
    pilot, client = admin
    policy_file(pilot)
    with Session() as db:
        before = db.scalar(select(func.count()).select_from(Record))
    response = client.post(ROOT + '/probe-download', json={'media_id': 'synthetic-media'})
    assert response.status_code == 200
    raw = b'#!AMR\nsynthetic-audio'
    assert response.json() == {'http_status': 200, 'content_type': 'audio/amr', 'size': len(raw),
                               'sha256': hashlib.sha256(raw).hexdigest(), 'head_hex': raw[:16].hex(), 'json_error': None}
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(Record)) == before
