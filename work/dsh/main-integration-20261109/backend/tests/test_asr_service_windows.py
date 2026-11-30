"""Exercise the Windows loopback ASR service and its LocalAsr client.
Temporary tokens, generated sine audio, fake models and local HTTP servers cover
request validation, failure shutdown and stress-tool redaction without a real speech model.
Authentication must precede body reads, and redirects must never forward tokens."""
import asyncio
import hashlib
import importlib.util
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from app.local_asr import LocalAsr, MODEL, REVISION

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('a1_asr_windows', ROOT / 'asr_windows/asr_service.py')
service = importlib.util.module_from_spec(spec)
spec.loader.exec_module(service)
TOKEN = 'a' * 64


class FakeModel:
    """Provide deterministic inference output without loading a speech model."""
    def generate(self, **kwargs):
        """Return one tagged Chinese transcript in the model's expected result shape."""
        return [{'text': '<|zh|>你好'}]


@pytest.fixture
def server(tmp_path):
    """Run a temporary loopback ASR server with a fake model and clean it up reliably."""
    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg is None:
        pytest.skip('ffmpeg unavailable')
    instance = service.make_server(0, TOKEN, FakeModel(), ffmpeg, str(tmp_path))
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    try:
        yield instance
    finally:
        instance.shutdown()
        thread.join(timeout=5)
        instance.server_close()


@pytest.fixture
def audio(tmp_path):
    """Generate a private one-second mono WAV using the installed ffmpeg binary."""
    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg is None:
        pytest.skip('ffmpeg unavailable')
    path = tmp_path / 'sine.wav'
    subprocess.run([ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error',
                    '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=16000:duration=1',
                    '-ac', '1', '-c:a', 'pcm_s16le', str(path)], check=True)
    path.chmod(0o600)
    return path


def send(server, method, payload=b'ignored', token=TOKEN, content_type='audio/wav', sha=None):
    """Send a loopback ASR request and return its HTTP status and decoded JSON body."""
    headers = {'Content-Type': content_type,
               'X-A1-Audio-SHA256': sha or hashlib.sha256(payload).hexdigest()}
    if token is not None:
        headers['X-A1-ASR-Token'] = token
    path = '/healthz' if method == 'GET' else '/v1/transcribe'
    request = urllib.request.Request(f'http://127.0.0.1:{server.server_address[1]}{path}',
                                     data=payload if method == 'POST' else None,
                                     headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        response = opener.open(request, timeout=5)
    except urllib.error.HTTPError as error:
        response = error
    with response:
        return response.code, json.loads(response.read())


@pytest.mark.parametrize('method', ['GET', 'POST'])
@pytest.mark.parametrize('token', [None, 'b' * 64])
def test_token_required(server, method, token):
    """Reject health and transcription requests with absent or incorrect tokens."""
    status, data = send(server, method, token=token)
    assert status == 401
    assert data == {'state': 'blocked', 'code': 'ASR_TOKEN_REJECTED'}


def test_loopback_health(server):
    """Expose authenticated health only on loopback with restrictive socket settings."""
    assert server.server_address[0] == '127.0.0.1'
    assert server.request_queue_size == 1 and server.allow_reuse_address is False
    status, data = send(server, 'GET')
    assert status == 200 and data == {'status': 'ready', 'provider': {
        'name': 'FunASR', 'model_id': MODEL, 'revision': REVISION, 'device': 'cpu'}}


def test_transcribe_and_real_local_asr(server, audio, tmp_path):
    """Transcribe generated audio through both HTTP and the real LocalAsr client."""
    payload = audio.read_bytes()
    status, data = send(server, 'POST', payload)
    assert status == 200 and data['state'] == 'succeeded' and data['text'] == '你好'
    assert set(data['metrics']) == {'audio_seconds', 'decode_seconds', 'inference_seconds', 'total_seconds'}
    token = tmp_path / 'token'
    token.write_text(TOKEN)
    client = LocalAsr(url=f'http://127.0.0.1:{server.server_address[1]}', token_file=token)
    assert asyncio.run(client.ready())
    result = asyncio.run(client({'audio_path': str(audio), 'audio_sha256': hashlib.sha256(payload).hexdigest(),
                                 'byte_size': len(payload), 'mime_type': 'audio/wav'}))
    assert result['text'] == '你好'


def test_invalid_sha_and_type(server, audio):
    """Reject digest mismatches and unsupported audio content types."""
    status, data = send(server, 'POST', audio.read_bytes(), sha='0' * 64)
    assert status == 422 and data['code'] == 'AUDIO_SHA256_MISMATCH'
    status, data = send(server, 'POST', audio.read_bytes(), content_type='application/octet-stream')
    assert status == 415 and data['code'] == 'AUDIO_TYPE_REJECTED'


@pytest.mark.parametrize('missing', ['A1_ASR_MODEL_DIR', 'A1_ASR_FFMPEG', 'A1_ASR_TOKEN_FILE', 'A1_ASR_PORT', None])
def test_start_rejected(tmp_path, monkeypatch, missing):
    """Reject service startup when required configuration or token content is invalid."""
    token = tmp_path / 'token'
    token.write_text('invalid' if missing is None else TOKEN)
    for key, value in {'A1_ASR_MODEL_DIR': str(tmp_path), 'A1_ASR_FFMPEG': sys.executable,
                       'A1_ASR_TOKEN_FILE': str(token), 'A1_ASR_PORT': '18765'}.items():
        monkeypatch.setenv(key, value)
    if missing:
        monkeypatch.delenv(missing)
    with pytest.raises(SystemExit, match='^ASR_START_REJECTED$'):
        service.main()


def test_stress_20(server, audio, tmp_path):
    """Complete twenty local stress requests without exposing token or transcript contents."""
    token = tmp_path / 'stress-token'
    token.write_text(TOKEN)
    output = tmp_path / 'stress.jsonl'
    result = subprocess.run([sys.executable, str(ROOT / 'asr_windows/stress.py'),
                             '--port', str(server.server_address[1]), '--token-file', str(token),
                             '--audio', str(audio), '--content-type', 'audio/wav',
                             '--count', '20', '--interval', '0', '--out', str(output)],
                            check=True, capture_output=True, text=True)
    summary = json.loads(result.stdout)
    rows = [json.loads(line) for line in output.read_text().splitlines()]
    assert summary['success'] == 20 and summary['failures_by_code'] == {}
    assert len(rows) == 20 and all(row['status'] == 200 and row['text_length'] == 2 for row in rows)
    assert all('text' not in row and 'token' not in row for row in rows)


def test_incomplete_headers_timeout(server, monkeypatch):
    """Close connections with incomplete headers within the configured timeout."""
    monkeypatch.setattr(service.Handler, 'timeout', 0.5)
    with socket.create_connection(server.server_address, timeout=2) as connection:
        started = time.monotonic()
        connection.sendall(b'GET /healthz HTTP/1.0\r\n')
        assert connection.recv(1) == b''
        assert 0.3 <= time.monotonic() - started < 2
    assert send(server, 'GET')[0] == 200


def test_wrong_token_rejected_before_body(server):
    """Reject an incorrect token before waiting for the advertised request body."""
    with socket.create_connection(server.server_address, timeout=2) as connection:
        # Withhold the body deliberately: authentication must reject before any body read.
        connection.sendall(b'POST /v1/transcribe HTTP/1.0\r\n'
                           b'X-A1-ASR-Token: wrong\r\nContent-Length: 1000\r\n\r\n')
        started = time.monotonic()
        response = connection.makefile('rb').read()
        assert time.monotonic() - started < 2
    headers, body = response.split(b'\r\n\r\n', 1)
    assert headers.startswith(b'HTTP/1.0 401 ')
    assert json.loads(body) == {'state': 'blocked', 'code': 'ASR_TOKEN_REJECTED'}


def test_inference_failure_stops_server(audio, tmp_path):
    """Return an unknown inference response and stop the server after model failure."""
    class FailingModel:
        """Simulate a speech model whose inference always fails."""
        def generate(self, **kwargs):
            """Raise the inference error used to exercise fail-stop behavior."""
            raise RuntimeError('inference failed')

    instance = service.make_server(0, TOKEN, FailingModel(), shutil.which('ffmpeg'), str(tmp_path))
    thread = threading.Thread(target=instance.serve_forever, daemon=True)
    thread.start()
    try:
        status, data = send(instance, 'POST', audio.read_bytes())
        assert status == 503
        assert data == {'state': 'unknown', 'code': 'ASR_INFERENCE_UNKNOWN'}
        thread.join(timeout=3)
        assert not thread.is_alive()
    finally:
        instance.shutdown()
        thread.join(timeout=5)
        instance.server_close()


def test_success_output_redacted(server, audio, monkeypatch, capfd):
    """Suppress model stdout and stderr while returning a successful transcript."""
    def noisy_generate(**kwargs):
        """Emit private canaries on both streams before returning fake model output."""
        print(TOKEN)
        print('你好', file=sys.stderr)
        return [{'text': '<|zh|>你好'}]

    monkeypatch.setattr(server.model, 'generate', noisy_generate)
    status, data = send(server, 'POST', audio.read_bytes())
    assert status == 200 and data['text'] == '你好'
    captured = capfd.readouterr()
    assert TOKEN not in captured.out + captured.err
    assert '你好' not in captured.out + captured.err


@pytest.mark.parametrize('failure', ['redirect', 'incomplete_read'])
def test_stress_response_failures(tmp_path, failure):
    """Record redirects or truncated responses as stress failures without forwarding requests."""
    received = []

    class TargetHandler(BaseHTTPRequestHandler):
        """Record requests reaching the redirect target so unexpected forwarding is observable."""
        def do_POST(self):
            """Record the target path and return an empty successful HTTP response."""
            received.append(self.path)
            self.send_response(200)
            self.end_headers()

        do_GET = do_POST

        def log_message(self, format, *args):
            """Suppress HTTP request logging in the local target fixture."""
            pass

    target = HTTPServer(('127.0.0.1', 0), TargetHandler)

    class ProbeHandler(BaseHTTPRequestHandler):
        """Return a redirect or a deliberately truncated HTTP body for the stress client."""
        def do_POST(self):
            """Serve the selected redirect or incomplete-response failure mode."""
            if failure == 'redirect':
                self.send_response(302)
                self.send_header('Location', f'http://127.0.0.1:{target.server_port}/target')
                self.send_header('Content-Length', '0')
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header('Content-Length', '100')
                self.end_headers()
                self.wfile.write(b'0123456789')
                self.close_connection = True

        def log_message(self, format, *args):
            """Suppress HTTP request logging in the local probe fixture."""
            pass

    probe = HTTPServer(('127.0.0.1', 0), ProbeHandler)
    threads = [threading.Thread(target=instance.serve_forever, daemon=True)
               for instance in (target, probe)]
    for thread in threads:
        thread.start()
    token = tmp_path / 'token'
    token.write_text(TOKEN)
    audio_path = tmp_path / 'probe.wav'
    audio_path.write_bytes(b'fake audio')
    output = tmp_path / 'failures.jsonl'
    count = 1 if failure == 'redirect' else 2
    try:
        result = subprocess.run([sys.executable, str(ROOT / 'asr_windows/stress.py'),
                                 '--port', str(probe.server_port), '--token-file', str(token),
                                 '--audio', str(audio_path), '--content-type', 'audio/wav',
                                 '--count', str(count), '--interval', '0', '--out', str(output)],
                                capture_output=True, text=True, timeout=10)
        assert result.returncode == 0, result.stderr
        rows = [json.loads(line) for line in output.read_text().splitlines()]
        code = 'REDIRECT_REFUSED' if failure == 'redirect' else 'ASR_CONNECTION_OR_RESPONSE_FAILED'
        status = 302 if failure == 'redirect' else 200
        assert len(rows) == count
        assert all(row['status'] == status and row['code'] == code for row in rows)
        assert all(row['text_length'] == 0 for row in rows)
        summary = json.loads(result.stdout)
        assert summary['success'] == 0 and summary['failures_by_code'] == {code: count}
        # The redirect target must receive nothing, preventing token forwarding.
        assert received == []
    finally:
        for instance, thread in zip((target, probe), threads):
            instance.shutdown()
            thread.join(timeout=5)
            instance.server_close()


@pytest.mark.skipif(not hasattr(socket, 'SO_EXCLUSIVEADDRUSE'), reason='Windows socket option unavailable')
def test_exclusive_address_binding(server):
    """Require exclusive address binding when the Windows socket option is available."""
    assert server.socket.getsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE) == 1
