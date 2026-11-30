"""Load automation adapters used by recording processing.
Replay mode accepts only explicitly approved synthetic result manifests and never
uses live model credentials. Explicit live-transcript mode selects LiveAnalyzer;
both modes obtain ASR through the configured local service socket."""
import copy,hashlib,re,json
from pathlib import Path
from app.personal_policy import private_bytes,decode
from app.voice_model import validate,ModelError
from app.local_asr import from_environment
class ProfileError(ValueError):"""Report a rejected automation profile or replay manifest.""";pass
class ApprovedModelReplay:
    """Serve only hash-bound approved synthetic plans without live requests."""
    evidence_kind='approved_result_replay'
    def __init__(self,path,expected_sha):
        """Validate the replay manifest and index its approved audio/text hash pairs."""
        p=Path(path)
        if not p.is_absolute() or any(x.is_symlink() for x in (p,*p.parents)):raise ProfileError('REPLAY_MANIFEST_REJECTED')
        raw=p.read_bytes()
        if len(raw)>200000 or hashlib.sha256(raw).hexdigest()!=expected_sha:raise ProfileError('REPLAY_MANIFEST_REJECTED')
        d=decode(raw)
        if d.get('version')!=1 or d.get('evidence_kind')!='approved_synthetic_model_replay' or d.get('live_model_requests_allowed') is not False or d.get('scope')!='workbench_only_no_notifications':raise ProfileError('REPLAY_MANIFEST_REJECTED')
        # Both audio and text hashes must match; text alone cannot authorize a replay.
        self.cases={}
        for case in d['cases']:
            if case.get('source_result_kind')!='real_model_synthetic_text' or case.get('response_model')!='deepseek-flash' or hashlib.sha256(case['text'].encode()).hexdigest()!=case['input_sha256'] or not re.fullmatch('[a-f0-9]{64}',case['audio_sha256']):raise ProfileError('REPLAY_MANIFEST_REJECTED')
            validate(json.dumps(case['plan'],ensure_ascii=False),case['text'])
            key=(case['audio_sha256'],case['input_sha256'])
            if key in self.cases:raise ProfileError('REPLAY_MANIFEST_REJECTED')
            self.cases[key]=case
        if not 1<=len(self.cases)<=12:raise ProfileError('REPLAY_MANIFEST_REJECTED')
    async def __call__(self,request):
        """Return a copied approved plan only for an exact audio and text hash match."""
        key=(request['audio_sha256'],request['input_sha256']);case=self.cases.get(key)
        if not case or hashlib.sha256(request['text'].encode()).hexdigest()!=request['input_sha256']:raise ModelError('MODEL_INPUT_NOT_APPROVED_NO_REQUEST')
        return {'plan':copy.deepcopy(case['plan']),'evidence_kind':'approved_result_replay','model_execution':'approved_synthetic_replay','response_model':case['response_model'],'case_id':case['case_id'],'live_model_request':False}

def load(path,state):
    """Load an explicit private automation profile and return ASR and model adapters."""
    p=Path(path)
    if not p.is_absolute() or p.is_relative_to(Path(state)):raise ProfileError('AUTOMATION_CONFIG_REJECTED')
    cfg=decode(private_bytes(p))
    if isinstance(cfg,dict) and cfg.get('mode')=='live_deepseek_transcript':
        from app.live_model import LiveAnalyzer
        return from_environment('/run/asr/service.sock'),LiveAnalyzer(p,state)
    keys={'version','enabled','mode','asr_socket','model_replay_manifest','model_replay_manifest_sha256'}
    if type(cfg) is not dict or set(cfg)!=keys or type(cfg['version']) is not int or cfg['version']!=1 or cfg['enabled'] is not True or cfg['mode']!='approved_synthetic_replay' or cfg['asr_socket']!='/run/asr/service.sock':raise ProfileError('AUTOMATION_CONFIG_REJECTED')
    return from_environment(cfg['asr_socket']),ApprovedModelReplay(cfg['model_replay_manifest'],cfg['model_replay_manifest_sha256'])
