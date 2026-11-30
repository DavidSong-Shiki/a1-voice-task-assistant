"""Test environment-selected loopback TCP speech clients and token validation.
clean_env isolates client configuration; temporary tokens and synthetic audio
helpers combine with MockTransport for health and transcription responses.
Require a complete safe URL/token pair, reread rotated tokens and reject invalid
or missing credentials without relying on a real speech service.
"""
import os
import asyncio
from pathlib import Path

import httpx
import pytest

from app.local_asr import AsrError, from_environment
from test_local_asr_author import request, response


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Remove both speech endpoint environment variables before each test."""
    monkeypatch.delenv('A1_ASR_URL', raising=False)
    monkeypatch.delenv('A1_ASR_TOKEN_FILE', raising=False)


def configure(tmp_path, monkeypatch):
    """Write a synthetic token and configure the loopback TCP endpoint environment."""
    token = tmp_path / 'token'
    token.write_text('a' * 64)
    monkeypatch.setenv('A1_ASR_URL', 'http://127.0.0.1:18765')
    monkeypatch.setenv('A1_ASR_TOKEN_FILE', str(token))
    return token


@pytest.mark.skipif(os.name == 'nt', reason='Unix socket 模式，Windows 用 TCP 模式（test_local_asr_tcp 覆盖）')
def test_default_socket():
    """Choose the default Unix-socket path when no TCP environment is configured."""
    client = from_environment()
    assert client.path == Path('/run/asr/service.sock') and client.url is None


def test_tcp_protocol_and_rotation(tmp_path, monkeypatch):
    """Use loopback health and transcription endpoints and reread the rotated token on the next call."""
    token = configure(tmp_path, monkeypatch)
    req = request(tmp_path)
    calls = []
    def handler(r):
        """Validate the current token, audio bytes and hash before returning synthetic speech data."""
        calls.append((str(r.url), r.headers['X-A1-ASR-Token']))
        if r.method == 'GET':
            return httpx.Response(200, json={'status': 'ready', 'provider': response(req)['provider']})
        assert r.content == Path(req['audio_path']).read_bytes()
        assert r.headers['X-A1-Audio-SHA256'] == req['audio_sha256']
        return httpx.Response(200, json=response(req))
    client = from_environment()
    client.transport = httpx.MockTransport(handler)
    assert asyncio.run(client.ready())
    assert asyncio.run(client(req))['text'] == response(req)['text']
    # Rotate only file contents to prove the existing client rereads the token on its next call.
    token.write_text('b' * 64)
    assert asyncio.run(client(req))['text'] == response(req)['text']
    assert calls == [('http://127.0.0.1:18765/healthz', 'a' * 64),
                     ('http://127.0.0.1:18765/v1/transcribe', 'a' * 64),
                     ('http://127.0.0.1:18765/v1/transcribe', 'b' * 64)]


@pytest.mark.parametrize('key', ['A1_ASR_URL', 'A1_ASR_TOKEN_FILE'])
def test_partial_environment(monkeypatch, key):
    """Reject a TCP environment containing only one required configuration variable."""
    monkeypatch.setenv(key, 'value')
    with pytest.raises(AsrError, match='^ASR_SOCKET_REJECTED$'):
        from_environment()


@pytest.mark.parametrize('url', ['http://localhost:1234', 'https://127.0.0.1:1234',
                                  'http://127.0.0.1:80', 'http://10.0.0.1:1234',
                                  'http://127.0.0.1:65536'])
def test_invalid_url(tmp_path, monkeypatch, url):
    """Reject noncanonical or unsafe speech service URLs."""
    configure(tmp_path, monkeypatch)
    monkeypatch.setenv('A1_ASR_URL', url)
    with pytest.raises(AsrError, match='^ASR_SOCKET_REJECTED$'):
        from_environment()


@pytest.mark.parametrize('kind', ['content', 'relative', 'symlink'])
def test_invalid_token(tmp_path, monkeypatch, kind):
    """Reject malformed, relative or symlinked token files."""
    token = configure(tmp_path, monkeypatch)
    if kind == 'content':
        token.write_text('A' * 64)
    elif kind == 'relative':
        monkeypatch.setenv('A1_ASR_TOKEN_FILE', 'relative-token')
    else:
        link = tmp_path / 'link'
        link.symlink_to(token)
        monkeypatch.setenv('A1_ASR_TOKEN_FILE', str(link))
    with pytest.raises(AsrError, match='^ASR_SOCKET_REJECTED$'):
        from_environment()


def test_deleted_token(tmp_path, monkeypatch):
    """Fail transcription readiness when the configured token file disappears."""
    token = configure(tmp_path, monkeypatch)
    client = from_environment()
    token.unlink()
    with pytest.raises(AsrError, match='^ASR_NOT_READY$'):
        asyncio.run(client(request(tmp_path)))


def test_token_rejected(tmp_path, monkeypatch):
    """Report a rejected token as a local validation failure and mark readiness false."""
    configure(tmp_path, monkeypatch)
    client = from_environment()
    client.transport = httpx.MockTransport(lambda r: httpx.Response(
        401, json={'state': 'blocked', 'code': 'ASR_TOKEN_REJECTED'}))
    assert not asyncio.run(client.ready())
    with pytest.raises(AsrError, match='^ASR_SOCKET_REJECTED$') as error:
        asyncio.run(client(request(tmp_path)))
    assert error.value.category == 'local_validation'
