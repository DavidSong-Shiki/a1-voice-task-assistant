"""Offline ASR binding. No login, credential read, business call or upload."""
import argparse,json,re,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'src'),str(ROOT/'bridge')]
from admin import configure
from tools.database_gate import offline_database
from app.bridge_protocol import read_private,publish,private_dir,revoke_control

@offline_database
def configure_asr(state,*,host_config,profile='synthetic-corp:synthetic-user',leader='leader',fixture_dir=None,config_dir=None,verified=False,upload_contract_enabled=False,verification_ref='',allowed_audio_sha256=None,read_limit=3,read_interval=20,initial_read_delay=0,job_ttl=600,live_trial=False):
    state=private_dir(state)
    if type(live_trial) is not bool:raise ValueError('ASR_LIVE_UNVERIFIED')
    if live_trial and (fixture_dir is not None or verified or not upload_contract_enabled or type(verification_ref) is not str or not verification_ref.strip() or type(allowed_audio_sha256) is not list or len(allowed_audio_sha256)!=1):raise ValueError('ASR_LIVE_UNVERIFIED')
    if fixture_dir is None and (not (verified or live_trial) or not upload_contract_enabled or not verification_ref):raise ValueError('ASR_LIVE_UNVERIFIED')
    if type(allowed_audio_sha256 or []) is not list or any(type(v) is not str or not re.fullmatch('[a-f0-9]{64}',v) for v in (allowed_audio_sha256 or [])):raise ValueError('ASR_AUDIO_SCOPE_INVALID')
    for value,lo,hi in [(read_limit,1,5),(read_interval,20,120),(initial_read_delay,0,120),(job_ttl,60,1800)]:
        if type(value) is not int or not lo<=value<=hi:raise ValueError('ASR_CONFIGURATION_INVALID')
    configure(state,host_config=host_config,leader=leader,profile=profile,allowed_ids=['asr-provider'],fixture_dir=fixture_dir,config_dir=config_dir,lifetime=3600)
    control=read_private(state/'config/dws-bridge.json');cfg={k:control[k] for k in ('instance_id','generation','binding_id','profile_ref','leader_id','mode')}
    cfg.update(version=1,enabled=True,verified=bool(verified and fixture_dir is None),upload_contract_enabled=bool(upload_contract_enabled and fixture_dir is None),verification_ref=verification_ref,allowed_audio_sha256=allowed_audio_sha256 or [],read_limit=read_limit,read_interval=read_interval,initial_read_delay=initial_read_delay,job_ttl=job_ttl,live_trial=live_trial)
    from app.asr_protocol import configuration
    publish(state/'config/asr-settings.json',cfg,replace=True)
    configuration(state,control['instance_id'])
    return {'state':'configured','mode':control['mode'],'verified':cfg['verified'],'real_business_calls':0}

def main():
    p=argparse.ArgumentParser();p.add_argument('operation',choices=['fixture','trial','stop']);p.add_argument('--state-dir',required=True);p.add_argument('--host-config');p.add_argument('--fixtures');p.add_argument('--leader',default='leader');p.add_argument('--profile');p.add_argument('--dws-config-dir');p.add_argument('--audio-sha256');p.add_argument('--authorization-ref');a=p.parse_args()
    try:
        if a.operation=='stop':
            state=private_dir(a.state_dir);publish(state/'config/asr-settings.json',{'enabled':False},replace=True);revoke_control(state);print('{"state":"stopped"}');return
        if a.operation=='trial':
            if a.fixtures or not all((a.profile,a.dws_config_dir,a.audio_sha256,a.authorization_ref)):raise ValueError('ASR_LIVE_UNVERIFIED')
            result=configure_asr(a.state_dir,host_config=a.host_config,leader=a.leader,profile=a.profile,config_dir=a.dws_config_dir,live_trial=True,verified=False,upload_contract_enabled=True,verification_ref=a.authorization_ref,allowed_audio_sha256=[a.audio_sha256])
        else:result=configure_asr(a.state_dir,host_config=a.host_config,leader=a.leader,fixture_dir=a.fixtures)
        print(json.dumps(result))
    except Exception:print('{"state":"blocked","code":"ASR_CONFIGURATION_REJECTED"}');raise SystemExit(2) from None

if __name__=='__main__':main()
