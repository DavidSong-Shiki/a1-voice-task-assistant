"""Provide the recording workflow's private local ASR transport and error categories.
Use a fixed Unix socket or token-authenticated loopback HTTP, never shell commands
or caller-selected remote URLs. Verify audio binding and the pinned provider response.
"""
from app import platform_fs as pfs
import hashlib,json,math,os,re,stat
from pathlib import Path
import httpx
MODEL='FunAudioLLM/SenseVoiceSmall'
REVISION='3847d57b6bdf2dd8875cb1508d2af43d80a16bf7'
LOCAL_CODES = frozenset({
    'ASR_NOT_READY', 'ASR_SOCKET_REJECTED', 'AUDIO_PATH_REJECTED',
    'AUDIO_FILE_UNAVAILABLE', 'AUDIO_BINDING_INVALID', 'AUDIO_MIME_UNSUPPORTED',
})
REJECTED_CODES = {
    411: {'CONTENT_LENGTH_REQUIRED'},
    413: {'AUDIO_SIZE_REJECTED'},
    415: {'AUDIO_TYPE_REJECTED'},
    422: {'AUDIO_SHA256_REQUIRED', 'AUDIO_SHA256_MISMATCH', 'AUDIO_DECODE_TIMEOUT',
          'AUDIO_DECODE_FAILED', 'AUDIO_DECODE_INVALID', 'AUDIO_DURATION_REJECTED',
          'ASR_OUTPUT_INVALID'},
}
UNKNOWN_CODES = {
    408: 'AUDIO_READ_INCOMPLETE', 503: 'ASR_INFERENCE_UNKNOWN', 504: 'ASR_DEADLINE_EXCEEDED',
}


class AsrError(ValueError):
    """Carry a fixed local ASR failure code and its evidence category."""
    def __init__(self, code, category='local_validation'):
        """Store the failure category alongside the ValueError code."""
        super().__init__(code)
        self.category = category


def response_error(status, raw):
    """Map only recognized service error envelopes to trusted local ASR categories."""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        data = None
    if type(data) is dict:
        code = data.get('code')
        if isinstance(code, str):
            if status == 401 and code == 'ASR_TOKEN_REJECTED':
                return AsrError('ASR_SOCKET_REJECTED', 'local_validation')
            if data.get('state') == 'blocked' and code in REJECTED_CODES.get(status, ()):
                return AsrError(code, 'service_rejection')
            if data.get('state') == 'unknown' and code == UNKNOWN_CODES.get(status):
                return AsrError(code, 'service_unknown')
    return AsrError('ASR_HTTP_RESULT_UNKNOWN', 'service_unknown')


def failure_details(error):
    """Return allowlisted failure details without exposing arbitrary provider error text."""
    if isinstance(error, TimeoutError):
        return 'ASR_REQUEST_TIMEOUT', 'transport_unknown'
    if isinstance(error, AsrError):
        code = str(error)
        if error.category == 'local_validation' and code in LOCAL_CODES:
            return code, error.category
        if error.category == 'service_rejection' and any(code in codes for codes in REJECTED_CODES.values()):
            return code, error.category
        if error.category == 'service_unknown' and code in {*UNKNOWN_CODES.values(), 'ASR_HTTP_RESULT_UNKNOWN'}:
            return code, error.category
        if error.category == 'transport_unknown' and code in ('ASR_REQUEST_TIMEOUT', 'ASR_TRANSPORT_UNKNOWN'):
            return code, error.category
        if error.category == 'response_validation' and code in ('ASR_MODEL_UNVERIFIED', 'ASR_RESPONSE_INVALID'):
            return code, error.category
    return 'PROVIDER_RESULT_UNKNOWN', 'unknown'

def from_environment(default_socket='/run/asr/service.sock'):
    """Construct local ASR using either the default socket or a complete loopback/token pair."""
    url=os.environ.get('A1_ASR_URL')
    token_file=os.environ.get('A1_ASR_TOKEN_FILE')
    if url is None and token_file is None:return LocalAsr(default_socket)
    if url is None or token_file is None:raise AsrError('ASR_SOCKET_REJECTED')
    return LocalAsr(default_socket,url=url,token_file=token_file)


class LocalAsr:
    """Transcribe bound private audio through the pinned local ASR service without retries."""
    evidence_kind='local_asr'
    def __init__(self,socket_path='/run/asr/service.sock',*,transport=None,url=None,token_file=None):
        """Validate the local socket or loopback/token configuration and retain the optional transport."""
        self.url=url;self.token_file=token_file;self.transport=transport
        if url is not None:
            match=re.fullmatch(r'http://127\.0\.0\.1:(\d{4,5})',url)
            if match is None or not 1024<=int(match[1])<=65535 or token_file is None:raise AsrError('ASR_SOCKET_REJECTED')
            self.token_file=Path(token_file)
            self.read_token()
            return
        path=Path(socket_path)
        if not path.is_absolute() or any(p.is_symlink() for p in (path,*path.parents)):raise AsrError('ASR_SOCKET_REJECTED')
        self.path=path;self.transport=transport
    def read_token(self):
        """Read a bounded-format token from an absolute path without symlink components."""
        path=self.token_file
        if not path.is_absolute() or any(p.is_symlink() for p in (path,*path.parents)):raise AsrError('ASR_SOCKET_REJECTED')
        try:token=path.read_text(encoding='utf-8').strip()
        except OSError:raise AsrError('ASR_NOT_READY') from None
        except UnicodeError:raise AsrError('ASR_SOCKET_REJECTED') from None
        if not re.fullmatch(r'[a-f0-9]{64}',token):raise AsrError('ASR_SOCKET_REJECTED')
        return token
    def client(self,timeout):
        """Create a no-proxy, no-redirect client after validating local transport credentials."""
        # Loopback HTTP is the Windows transport; proxy and redirect handling must stay disabled.
        if self.url is not None:
            return httpx.AsyncClient(base_url=self.url,headers={'X-A1-ASR-Token':self.read_token()},timeout=timeout,follow_redirects=False,trust_env=False,transport=self.transport or httpx.AsyncHTTPTransport(retries=0))
        if self.transport is None:
            try:s=self.path.stat();parent=self.path.parent.stat()
            except OSError:raise AsrError('ASR_NOT_READY') from None
            if not stat.S_ISSOCK(s.st_mode) or not pfs.private_mode(s.st_mode) or not pfs.private_mode(parent.st_mode) or not pfs.owned(s.st_uid, effective=True):raise AsrError('ASR_SOCKET_REJECTED')
        return httpx.AsyncClient(transport=self.transport or httpx.AsyncHTTPTransport(uds=str(self.path),retries=0),base_url='http://asr.internal',timeout=timeout,follow_redirects=False,trust_env=False)
    @staticmethod
    def provider(value):
        """Require the pinned CPU model and revision in a service response."""
        p=value.get('provider') if type(value) is dict else None
        if type(p) is not dict or p.get('model_id')!=MODEL or p.get('revision')!=REVISION or p.get('device')!='cpu':raise AsrError('ASR_MODEL_UNVERIFIED','response_validation')
    async def ready(self):
        """Return whether a bounded health response confirms the pinned provider is ready."""
        try:
            async with self.client(3) as c:
                r=await c.get('/healthz')
                if r.status_code!=200 or len(r.content)>16384:return False
                v=r.json();self.provider(v);return v.get('status')=='ready'
        except (AsrError,httpx.HTTPError,ValueError,TypeError):return False
    async def __call__(self,request):
        """Verify private audio bytes, transcribe once and validate full bound output and metrics."""
        path=Path(request['audio_path'])
        if not path.is_absolute() or any(p.is_symlink() for p in (path,*path.parents)):raise AsrError('AUDIO_PATH_REJECTED')
        try:
            fd=os.open(path,os.O_RDONLY|pfs.NOFOLLOW)
            with os.fdopen(fd,'rb') as f:
                s=os.fstat(f.fileno())
                if not stat.S_ISREG(s.st_mode) or not pfs.private_mode(s.st_mode) or not 0<s.st_size<=20*1024*1024:raise AsrError('AUDIO_PATH_REJECTED')
                audio=f.read(20*1024*1024+1)
        except OSError:
            raise AsrError('AUDIO_FILE_UNAVAILABLE') from None
        # Read bytes must match the persisted recording, not merely an allowed filename.
        if hashlib.sha256(audio).hexdigest()!=request['audio_sha256'] or len(audio)!=request['byte_size']:raise AsrError('AUDIO_BINDING_INVALID')
        mime=request['mime_type']
        if mime not in ('audio/webm','audio/ogg','audio/wav','audio/x-wav','audio/mp4','audio/mpeg'):raise AsrError('AUDIO_MIME_UNSUPPORTED')
        try:
            async with self.client(60) as c:
                async with c.stream('POST','/v1/transcribe',headers={'Content-Type':mime,'X-A1-Audio-SHA256':request['audio_sha256']},content=audio) as r:
                    status=r.status_code
                    raw=b''
                    async for chunk in r.aiter_bytes():
                        raw+=chunk
                        if len(raw)>131072:raise AsrError('ASR_RESPONSE_INVALID','response_validation')
            if status!=200:raise response_error(status,raw)
            value=json.loads(raw);self.provider(value)
            if value.get('state')!='succeeded' or value.get('completeness')!='full' or value.get('evidence_kind')!='local_asr' or value.get('audio_sha256')!=request['audio_sha256'] or type(value.get('text')) is not str or not 0<len(value['text'].strip())<=10000:raise AsrError('ASR_RESPONSE_INVALID','response_validation')
            metrics=value.get('metrics')
            if type(metrics) is not dict or any(type(metrics.get(k)) not in (float,int) or not math.isfinite(metrics[k]) or metrics[k]<0 for k in ('audio_seconds','decode_seconds','inference_seconds','total_seconds')) or not 0<metrics['audio_seconds']<=300:raise AsrError('ASR_RESPONSE_INVALID','response_validation')
            return value
        except AsrError:raise
        # A timeout does not prove the service rejected or never processed the audio.
        except httpx.TimeoutException:
            raise AsrError('ASR_REQUEST_TIMEOUT','transport_unknown') from None
        except httpx.HTTPError:
            raise AsrError('ASR_TRANSPORT_UNKNOWN','transport_unknown') from None
        except (ValueError,TypeError,KeyError,OverflowError):
            raise AsrError('ASR_RESPONSE_INVALID','response_validation') from None
