"""Serve SenseVoiceSmall transcription for the backend on authenticated IPv4 loopback.
Decode audio locally with ffmpeg and load only the pinned model file.
Requests run serially; uncertain inference failures shut down the service."""
import hashlib
import hmac
import io
import json
import os
import re
import signal
import socket
import socketserver
import subprocess
import tempfile
import threading
import time
import wave
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler
from pathlib import Path

MODEL_FILE_SHA256 = "833ca2dcfdf8ec91bd4f31cfac36d6124e0c459074d5e909aec9cabe6204a3ea"
MODEL_REVISION = "3847d57b6bdf2dd8875cb1508d2af43d80a16bf7"
MAX_BYTES = 20 * 1024 * 1024
MAX_SECONDS = 300
MAX_REQUEST_SECONDS = 60
CONTENT_TYPES = {
    "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/wave": ".wav",
    "audio/webm": ".webm", "audio/mp4": ".mp4", "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
}


def digest(path):
    """Return the SHA-256 of a file read in bounded blocks."""
    hasher = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def decode_audio(payload, suffix, folder, ffmpeg):
    """Decode supported audio into validated mono 16 kHz PCM and return path, duration and elapsed time."""
    source = folder / ("input" + suffix)
    target = folder / "decoded.wav"
    source.write_bytes(payload)
    started = time.perf_counter()
    command = [
        str(ffmpeg), "-nostdin", "-hide_banner", "-loglevel", "error", "-xerror",
        "-err_detect", "explode", "-i", str(source), "-map", "0:a:0",
        "-vn", "-sn", "-dn",
    ]
    if suffix == ".webm":
        # The ASR WAV contains consecutive PCM samples. Rebuild their timestamps
        # after resampling so a backward WebM timestamp cannot abort WAV muxing.
        command += ["-af", "aresample=16000,asetpts=N/SR/TB"]
    command += ["-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", "-f", "wav", str(target)]
    try:
        result = subprocess.run(command, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=40)
    except subprocess.TimeoutExpired as error:
        raise ValueError("AUDIO_DECODE_TIMEOUT") from error
    if result.returncode != 0 or not target.is_file():
        raise ValueError("AUDIO_DECODE_FAILED")
    with wave.open(str(target), "rb") as audio:
        if audio.getnchannels() != 1 or audio.getframerate() != 16000 or audio.getsampwidth() != 2 or audio.getcomptype() != "NONE":
            raise ValueError("AUDIO_DECODE_INVALID")
        duration = audio.getnframes() / 16000
        if not 0.1 <= duration <= MAX_SECONDS:
            raise ValueError("AUDIO_DURATION_REJECTED")
    return target, duration, time.perf_counter() - started


class TCPServer(socketserver.TCPServer):
    """Accept one queued request at a time without allowing address reuse."""
    request_queue_size = 1
    allow_reuse_address = False

    def server_bind(self):
        """Use exclusive socket binding on Windows before binding the listening socket."""
        # Windows needs exclusive binding so another listener cannot share this service port.
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    """Handle authenticated health and transcription requests without request logging."""
    protocol_version = "HTTP/1.0"
    timeout = 10

    def log_message(self, format, *args):
        """Suppress default HTTP logging to keep request details out of logs."""
        pass

    def reply(self, code, data):
        """Send an uncached JSON response with an explicit byte length."""
        body = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        """Verify the ASR token with constant-time comparison and reject unauthorized requests."""
        supplied = self.headers.get("X-A1-ASR-Token", "")
        if not hmac.compare_digest(supplied.encode("utf-8"), self.server.token.encode("ascii")):
            self.reply(401, {"state": "blocked", "code": "ASR_TOKEN_REJECTED"})
            return False
        return True

    def do_GET(self):
        """Return model readiness only for an authenticated health request."""
        # Authenticate before reading audio or returning service details.
        if not self.authorized():
            return
        if self.path != "/healthz":
            return self.reply(404, {"state": "blocked", "code": "NOT_FOUND"})
        return self.reply(200, {"status": "ready", "provider": {"name": "FunASR", "model_id": "FunAudioLLM/SenseVoiceSmall", "revision": MODEL_REVISION, "device": "cpu"}})

    def do_POST(self):
        """Authenticate, validate and transcribe bounded audio; terminate after uncertain inference failures."""
        if not self.authorized():
            return
        if self.path != "/v1/transcribe":
            return self.reply(404, {"state": "blocked", "code": "NOT_FOUND"})
        start = time.perf_counter()
        # Require a bounded declared body size instead of accepting streaming transfer encodings.
        if self.headers.get("Transfer-Encoding"):
            return self.reply(411, {"state": "blocked", "code": "CONTENT_LENGTH_REQUIRED"})
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            length = 0
        if not 0 < length <= MAX_BYTES:
            return self.reply(413, {"state": "blocked", "code": "AUDIO_SIZE_REJECTED"})
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        suffix = CONTENT_TYPES.get(content_type)
        if suffix is None:
            return self.reply(415, {"state": "blocked", "code": "AUDIO_TYPE_REJECTED"})
        expected = self.headers.get("X-A1-Audio-SHA256", "").lower()
        if not re.fullmatch(r"[a-f0-9]{64}", expected):
            return self.reply(422, {"state": "blocked", "code": "AUDIO_SHA256_REQUIRED"})
        self.connection.settimeout(30)
        try:
            payload = self.rfile.read(length)
        except (TimeoutError, OSError):
            return self.reply(408, {"state": "unknown", "code": "AUDIO_READ_INCOMPLETE"})
        if len(payload) != length:
            return self.reply(408, {"state": "unknown", "code": "AUDIO_READ_INCOMPLETE"})
        actual = hashlib.sha256(payload).hexdigest()
        # Bind inference to the exact uploaded bytes rather than trusting client metadata.
        if not hmac.compare_digest(expected, actual):
            return self.reply(422, {"state": "blocked", "code": "AUDIO_SHA256_MISMATCH"})
        try:
            with tempfile.TemporaryDirectory(prefix="a1-asr-", dir=self.server.temp_dir) as temporary:
                wav, seconds, decode_seconds = decode_audio(payload, suffix, Path(temporary), self.server.ffmpeg)
                inference_start = time.perf_counter()
                # FunASR prints progress to stdout/stderr; never log transcript or audio paths.
                with open(os.devnull, "w", encoding='utf-8') as sink, redirect_stdout(sink), redirect_stderr(sink):
                    result = self.server.model.generate(input=str(wav), language="zh", use_itn=True, batch_size_s=60)
                inference_seconds = time.perf_counter() - inference_start
            raw = result[0].get("text") if result and isinstance(result[0], dict) else None
            if not isinstance(raw, str):
                raise ValueError("ASR_OUTPUT_INVALID")
            transcript = re.sub(r"^(?:<\|[^|>]+\|>)+", "", raw).strip()
            if not transcript or "<|" in transcript or len(transcript) > 10000:
                raise ValueError("ASR_OUTPUT_INVALID")
            if time.perf_counter() - start > MAX_REQUEST_SECONDS:
                raise TimeoutError("ASR_DEADLINE_EXCEEDED")
            self.reply(200, {
                "state": "succeeded", "text": transcript, "completeness": "full",
                "audio_sha256": actual, "evidence_kind": "local_asr",
                "provider": {"name": "FunASR", "model_id": "FunAudioLLM/SenseVoiceSmall", "revision": MODEL_REVISION, "device": "cpu"},
                "metrics": {"audio_seconds": round(seconds, 3), "decode_seconds": round(decode_seconds, 3), "inference_seconds": round(inference_seconds, 3), "total_seconds": round(time.perf_counter() - start, 3)},
            })
        except ValueError as error:
            self.reply(422, {"state": "blocked", "code": str(error)})
        except TimeoutError:
            self.reply(504, {"state": "unknown", "code": "ASR_DEADLINE_EXCEEDED"})
            # Shutdown must run on another thread to avoid deadlocking the serving thread.
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        except Exception:
            self.reply(503, {"state": "unknown", "code": "ASR_INFERENCE_UNKNOWN"})
            threading.Thread(target=self.server.shutdown, daemon=True).start()


def make_server(port, token, model, ffmpeg, temp_dir):
    """Create a loopback server and attach its token, model, decoder and temporary directory."""
    server = TCPServer(("127.0.0.1", port), Handler)
    server.token = token
    server.model = model
    server.ffmpeg = ffmpeg
    server.temp_dir = temp_dir
    return server


def load_model(model_dir):
    """Load the local CPU model with bounded thread counts and update checks disabled."""
    import torch
    from funasr import AutoModel
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    return AutoModel(model=str(model_dir), device="cpu", disable_update=True)


def main():
    """Validate runtime inputs and model hash, then serve until a stop signal or shutdown."""
    try:
        model_dir = Path(os.environ["A1_ASR_MODEL_DIR"])
        ffmpeg = Path(os.environ["A1_ASR_FFMPEG"])
        token_file = Path(os.environ["A1_ASR_TOKEN_FILE"])
        port = int(os.environ["A1_ASR_PORT"])
        if not os.environ["A1_ASR_MODEL_DIR"] or not ffmpeg.is_absolute() or not ffmpeg.is_file() or not 1024 <= port <= 65535:
            raise ValueError
        token = token_file.read_text(encoding="utf-8").strip()
        if not re.fullmatch(r"[a-f0-9]{64}", token):
            raise ValueError
        temp_dir = os.environ.get("A1_ASR_TEMP_DIR", tempfile.gettempdir())
        if not Path(temp_dir).is_dir():
            raise ValueError
    except (KeyError, ValueError, OSError):
        raise SystemExit("ASR_START_REJECTED") from None
    # Verify the pinned local weights before invoking the model loader.
    if digest(model_dir / "model.pt") != MODEL_FILE_SHA256:
        raise SystemExit("ASR_MODEL_HASH_MISMATCH")
    model = load_model(model_dir)
    server = make_server(port, token, model, ffmpeg, temp_dir)
    def stopping(*_):
        """Convert a process stop signal into orderly server cleanup."""
        raise KeyboardInterrupt
    signal.signal(signal.SIGINT, stopping)
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stopping)
    print(f"ASR_READY 127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
