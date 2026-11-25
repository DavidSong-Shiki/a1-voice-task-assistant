import os
import asyncio,hashlib,json
from pathlib import Path
import httpx,pytest
from app.automation_profile import ApprovedModelReplay,ProfileError,load
from app.voice_model import ModelError
MANIFEST=Path(__file__).resolve().parents[1]/'src/app/approved-synthetic-model-results.json'
def test_approved_synthetic_replay_is_bound_to_exact_audio_and_text(monkeypatch):
 monkeypatch.setattr(httpx.AsyncClient,'post',lambda *_a,**_k:pytest.fail('replay must not call model'))
 model=ApprovedModelReplay(str(MANIFEST),hashlib.sha256(MANIFEST.read_bytes()).hexdigest());case=json.loads(MANIFEST.read_text())['cases'][0]
 request={'audio_sha256':case['audio_sha256'],'input_sha256':case['input_sha256'],'text':case['text']}
 result=asyncio.run(model(request));assert result['plan']==case['plan'] and result['live_model_request'] is False and result['evidence_kind']=='approved_result_replay'
 for field in ('audio_sha256','input_sha256'):
  with pytest.raises(ModelError,match='NOT_APPROVED'):asyncio.run(model({**request,field:'0'*64}))
 with pytest.raises(ModelError,match='NOT_APPROVED'):asyncio.run(model({**request,'text':'未经授权的真实业务文字'}))
@pytest.mark.skipif(os.name == 'nt', reason='Unix socket 模式，Windows 用 TCP 模式（test_local_asr_tcp 覆盖）')
def test_manifest_tamper_or_live_profile_is_rejected(tmp_path):
 with pytest.raises(ProfileError):ApprovedModelReplay(str(MANIFEST),'0'*64)
 cfg={'version':1,'enabled':True,'mode':'approved_synthetic_replay','asr_socket':'/run/asr/service.sock','model_replay_manifest':str(MANIFEST),'model_replay_manifest_sha256':hashlib.sha256(MANIFEST.read_bytes()).hexdigest()};p=tmp_path/'private.json';p.write_text(json.dumps(cfg));p.chmod(0o600)
 asr,model=load(str(p),tmp_path/'state');assert asr.evidence_kind=='local_asr' and model.evidence_kind=='approved_result_replay'
 cfg['mode']='live_deepseek';p.write_text(json.dumps(cfg))
 with pytest.raises(ProfileError):load(str(p),tmp_path/'state')
