"""Check approved synthetic replay and automation profile loading.
A pinned replay manifest, temporary private configs and fake HTTP calls exercise
exact input binding and Unix socket or loopback TCP ASR selection.
Replay must reject tampered inputs without contacting a model provider."""
import os
import asyncio,hashlib,json
from pathlib import Path
import httpx,pytest
from app.automation_profile import ApprovedModelReplay,ProfileError,load
from app.voice_model import ModelError
MANIFEST=Path(__file__).resolve().parents[1]/'src/app/approved-synthetic-model-results.json'
def test_approved_synthetic_replay_is_bound_to_exact_audio_and_text(monkeypatch):
 """Replay only the approved audio/text pair without model HTTP calls."""
 # Any HTTP request would violate the approved-result replay boundary.
 monkeypatch.setattr(httpx.AsyncClient,'post',lambda *_a,**_k:pytest.fail('replay must not call model'))
 model=ApprovedModelReplay(str(MANIFEST),hashlib.sha256(MANIFEST.read_bytes()).hexdigest());case=json.loads(MANIFEST.read_text())['cases'][0]
 request={'audio_sha256':case['audio_sha256'],'input_sha256':case['input_sha256'],'text':case['text']}
 result=asyncio.run(model(request));assert result['plan']==case['plan'] and result['live_model_request'] is False and result['evidence_kind']=='approved_result_replay'
 for field in ('audio_sha256','input_sha256'):
  with pytest.raises(ModelError,match='NOT_APPROVED'):asyncio.run(model({**request,field:'0'*64}))
 with pytest.raises(ModelError,match='NOT_APPROVED'):asyncio.run(model({**request,'text':'未经授权的真实业务文字'}))
def test_manifest_hash_tamper_is_rejected():
 """Reject a replay manifest whose digest does not match its configured pin."""
 with pytest.raises(ProfileError):ApprovedModelReplay(str(MANIFEST),'0'*64)
def test_unsupported_profile_mode_is_rejected(tmp_path):
 """Reject an unsupported automation profile mode."""
 cfg={'version':1,'enabled':True,'mode':'live_deepseek','asr_socket':'/run/asr/service.sock','model_replay_manifest':str(MANIFEST),'model_replay_manifest_sha256':hashlib.sha256(MANIFEST.read_bytes()).hexdigest()};p=tmp_path/'private.json';p.write_text(json.dumps(cfg),encoding='utf-8');p.chmod(0o600)
 with pytest.raises(ProfileError):load(str(p),tmp_path/'state')
@pytest.mark.skipif(os.name=='nt',reason='默认 Unix socket 模式仅 POSIX')
def test_synthetic_profile_loads_default_socket_asr(tmp_path):
 """Load default Unix socket ASR for an approved replay profile."""
 cfg={'version':1,'enabled':True,'mode':'approved_synthetic_replay','asr_socket':'/run/asr/service.sock','model_replay_manifest':str(MANIFEST),'model_replay_manifest_sha256':hashlib.sha256(MANIFEST.read_bytes()).hexdigest()};p=tmp_path/'private.json';p.write_text(json.dumps(cfg),encoding='utf-8');p.chmod(0o600)
 asr,model=load(str(p),tmp_path/'state');assert asr.evidence_kind=='local_asr' and model.evidence_kind=='approved_result_replay'
def test_synthetic_profile_loads_tcp_asr_from_environment(tmp_path,monkeypatch):
 """Load loopback TCP ASR from explicit environment configuration."""
 token=tmp_path/'asr-token';token.write_text('a'*64,encoding='utf-8')
 monkeypatch.setenv('A1_ASR_URL','http://127.0.0.1:18765')
 monkeypatch.setenv('A1_ASR_TOKEN_FILE',str(token))
 cfg={'version':1,'enabled':True,'mode':'approved_synthetic_replay','asr_socket':'/run/asr/service.sock','model_replay_manifest':str(MANIFEST),'model_replay_manifest_sha256':hashlib.sha256(MANIFEST.read_bytes()).hexdigest()};p=tmp_path/'private.json';p.write_text(json.dumps(cfg),encoding='utf-8');p.chmod(0o600)
 asr,model=load(str(p),tmp_path/'state');assert asr.url=='http://127.0.0.1:18765' and asr.evidence_kind=='local_asr' and model.evidence_kind=='approved_result_replay'
