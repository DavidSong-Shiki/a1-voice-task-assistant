"""Test the local speech client protocol using synthetic audio and MockTransport.
Temporary files provide audio hashes and TCP tokens; parameterized clients cover
Unix sockets where supported and token-authenticated loopback TCP.
Returned text must preserve recognition errors, validate audio/model binding,
and fail on incomplete responses or timeouts without client retries.
"""
import os
import asyncio,hashlib,json
import httpx,pytest
from app.local_asr import LocalAsr,AsrError,MODEL,REVISION

def request(tmp_path):
 """Create private synthetic audio bytes and return the client's hash-bound request metadata."""
 p=tmp_path/'synthetic.audio';p.write_bytes(b'synthetic-audio-not-real-media');p.chmod(0o600)
 return {'audio_path':str(p),'audio_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'byte_size':p.stat().st_size,'mime_type':'audio/wav'}
# Build a successful synthetic speech response bound to the request's audio hash.
def response(req):return {'state':'succeeded','text':'请仓储部理晓峰完成合成检查。','completeness':'full','audio_sha256':req['audio_sha256'],'evidence_kind':'local_asr','provider':{'name':'FunASR','model_id':MODEL,'revision':REVISION,'device':'cpu'},'metrics':{'audio_seconds':9.0,'decode_seconds':.1,'inference_seconds':1.6,'total_seconds':1.7}}
MODES=[pytest.param('uds',marks=pytest.mark.skipif(os.name=='nt',reason='Unix socket 模式仅 POSIX')),'tcp']
def asr_client(mode,tmp_path,transport):
 """Build the chosen Unix-socket or token-authenticated TCP client with mock transport."""
 if mode=='uds':return LocalAsr(transport=transport)
 token=tmp_path/'asr-token';token.write_text('a'*64,encoding='utf-8')
 return LocalAsr(url='http://127.0.0.1:18765',token_file=str(token),transport=transport)
@pytest.mark.parametrize('mode',MODES)
def test_fixed_uds_protocol_preserves_name_error_and_sha(tmp_path,mode):
 """Preserve the recognized name and audio hash over the correct socket or token protocol."""
 req=request(tmp_path);calls=[]
 def handler(r):
  """Validate token mode, audio bytes and hash before returning synthetic health or transcript data."""
  calls.append(r)
  # TCP uses a token while Unix sockets rely on their separate local transport boundary.
  if mode=='tcp':assert r.headers['X-A1-ASR-Token']=='a'*64
  else:assert 'X-A1-ASR-Token' not in r.headers
  if r.method=='GET':return httpx.Response(200,json={'status':'ready','provider':response(req)['provider']})
  assert r.url.path=='/v1/transcribe' and r.headers['X-A1-Audio-SHA256']==req['audio_sha256'];assert r.content==b'synthetic-audio-not-real-media'
  return httpx.Response(200,json=response(req))
 client=asr_client(mode,tmp_path,httpx.MockTransport(handler));assert asyncio.run(client.ready());r=asyncio.run(client(req));assert '理晓峰' in r['text'] and len(calls)==2
@pytest.mark.parametrize('mode',MODES)
@pytest.mark.parametrize('bad',['sha','model','empty','duration'])
def test_bad_service_binding_or_incomplete_output_is_never_success(tmp_path,bad,mode):
 """Reject mismatched hashes, unapproved models, empty text and excessive duration."""
 req=request(tmp_path);v=response(req)
 if bad=='sha':v['audio_sha256']='0'*64
 if bad=='model':v['provider']['revision']='unapproved'
 if bad=='empty':v['text']=''
 if bad=='duration':v['metrics']['audio_seconds']=301
 client=asr_client(mode,tmp_path,httpx.MockTransport(lambda r:httpx.Response(200,json=v)))
 with pytest.raises(AsrError):asyncio.run(client(req))
@pytest.mark.parametrize('mode',MODES)
def test_timeout_is_one_attempt_not_retry(tmp_path,mode):
 """Report a speech timeout after exactly one transport attempt."""
 req=request(tmp_path);calls=[]
 # Record the speech request and raise a synthetic read timeout.
 def handler(r):calls.append(r);raise httpx.ReadTimeout('synthetic-only')
 with pytest.raises(AsrError):asyncio.run(asr_client(mode,tmp_path,httpx.MockTransport(handler))(req))
 assert len(calls)==1
