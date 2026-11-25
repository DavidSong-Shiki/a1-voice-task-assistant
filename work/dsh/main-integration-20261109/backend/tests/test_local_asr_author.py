import os
import asyncio,hashlib,json
import httpx,pytest
from app.local_asr import LocalAsr,AsrError,MODEL,REVISION

def request(tmp_path):
 p=tmp_path/'synthetic.audio';p.write_bytes(b'synthetic-audio-not-real-media');p.chmod(0o600)
 return {'audio_path':str(p),'audio_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'byte_size':p.stat().st_size,'mime_type':'audio/wav'}
def response(req):return {'state':'succeeded','text':'请仓储部理晓峰完成合成检查。','completeness':'full','audio_sha256':req['audio_sha256'],'evidence_kind':'local_asr','provider':{'name':'FunASR','model_id':MODEL,'revision':REVISION,'device':'cpu'},'metrics':{'audio_seconds':9.0,'decode_seconds':.1,'inference_seconds':1.6,'total_seconds':1.7}}
@pytest.mark.skipif(os.name == 'nt', reason='Unix socket 模式，Windows 用 TCP 模式（test_local_asr_tcp 覆盖）')
def test_fixed_uds_protocol_preserves_name_error_and_sha(tmp_path):
 req=request(tmp_path);calls=[]
 def handler(r):
  calls.append(r)
  if r.method=='GET':return httpx.Response(200,json={'status':'ready','provider':response(req)['provider']})
  assert r.url.path=='/v1/transcribe' and r.headers['X-A1-Audio-SHA256']==req['audio_sha256'];assert r.content==b'synthetic-audio-not-real-media'
  return httpx.Response(200,json=response(req))
 client=LocalAsr(transport=httpx.MockTransport(handler));assert asyncio.run(client.ready());r=asyncio.run(client(req));assert '理晓峰' in r['text'] and len(calls)==2
@pytest.mark.parametrize('bad',['sha','model','empty','duration'])
@pytest.mark.skipif(os.name == 'nt', reason='Unix socket 模式，Windows 用 TCP 模式（test_local_asr_tcp 覆盖）')
def test_bad_service_binding_or_incomplete_output_is_never_success(tmp_path,bad):
 req=request(tmp_path);v=response(req)
 if bad=='sha':v['audio_sha256']='0'*64
 if bad=='model':v['provider']['revision']='unapproved'
 if bad=='empty':v['text']=''
 if bad=='duration':v['metrics']['audio_seconds']=301
 client=LocalAsr(transport=httpx.MockTransport(lambda r:httpx.Response(200,json=v)))
 with pytest.raises(AsrError):asyncio.run(client(req))
@pytest.mark.skipif(os.name == 'nt', reason='Unix socket 模式，Windows 用 TCP 模式（test_local_asr_tcp 覆盖）')
def test_timeout_is_one_attempt_not_retry(tmp_path):
 req=request(tmp_path);calls=[]
 def handler(r):calls.append(r);raise httpx.ReadTimeout('synthetic-only')
 with pytest.raises(AsrError):asyncio.run(LocalAsr(transport=httpx.MockTransport(handler))(req))
 assert len(calls)==1
