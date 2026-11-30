"""Start the personal FastAPI application as the loopback-only Web entrypoint.
Validate private configuration and state while holding exclusive database ownership.
Clear inherited runtime settings and admit only explicitly validated integrations.
This personal-pilot entrypoint provides no demo mode, ASR worker or shell gate."""
import argparse,json,os,re,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT/'src')]
from tools.state_cli import validate_state,validate_db,safe_path
from tools.database_gate import database_owner
from app import platform_fs as pfs
from app.personal_policy import active

def main():
    """Validate isolated runtime settings and state ownership before serving the personal application."""
    p=argparse.ArgumentParser();p.add_argument('--state-dir',required=True);p.add_argument('--private-config',required=True);p.add_argument('--port',type=int,default=8331);p.add_argument('--automation-config');a=p.parse_args()
    owner=None
    try:
        if not 1024<=a.port<=65535 or pfs.is_root():raise ValueError()
        state,manifest=validate_state(a.state_dir);config=safe_path(a.private_config)
        cfg,policy=active(state,config)
        if config.is_relative_to(state) or safe_path(cfg['app_secret_file']).is_relative_to(state):raise ValueError()
        if policy['instance_id']!=manifest['instance_id'] or not (state/'config/personal-state.json').is_file():raise ValueError()
        for name in ('initial-credentials.json','demo-quick-login.json','dws-bridge.json','asr-settings.json','batch-settings.json'):
            if (state/'config'/name).exists():raise ValueError()
        if (state/'config/authorization-commit').exists():raise ValueError()
        # Hold ownership through server shutdown, preventing concurrent offline state operations.
        candidate=database_owner(state);candidate.__enter__();owner=candidate
        from app.personal_backup import validate_personal_state
        validate_personal_state(state,private_config=config)
        settings=os.environ.get('A1_MODEL_SETTINGS_DIR')
        asr_url=os.environ.get('A1_ASR_URL')
        asr_token=os.environ.get('A1_ASR_TOKEN_FILE')
        # Rebuild the runtime environment after saving only the explicitly supported integration settings.
        for key in list(os.environ):
            if key.startswith(('A1_','TRIAL_','DWS_','DEEPSEEK_','PILOT_')) or key.upper() in ('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','NO_PROXY','PYTHONPATH','PYTHONHOME'):os.environ.pop(key,None)
        if settings is not None:
            if not settings or not Path(settings).is_absolute() or Path(settings).is_relative_to(state):raise ValueError()
            os.environ['A1_MODEL_SETTINGS_DIR']=settings
        if asr_url is not None or asr_token is not None:
            if asr_url is None or asr_token is None:raise ValueError()
            # Keep audio transcription on authenticated IPv4 loopback rather than an arbitrary remote endpoint.
            match=re.fullmatch(r'http://127\.0\.0\.1:(\d{4,5})',asr_url)
            if match is None or not 1024<=int(match.group(1))<=65535:raise ValueError()
            if not asr_token or not Path(asr_token).is_absolute() or Path(asr_token).is_relative_to(state):raise ValueError()
            os.environ['A1_ASR_URL']=asr_url
            os.environ['A1_ASR_TOKEN_FILE']=asr_token
        os.environ.update(A1_RUNTIME_MODE='personal_pilot',PILOT_PRIVATE_CONFIG=str(config),TRIAL_STATE_DIR=str(state),TRIAL_DATABASE_PATH=str(state/'data/trial.sqlite3'),TRIAL_INSTANCE_ID=manifest['instance_id'],TRIAL_ALLOWED_ORIGINS=cfg['public_origin'],TRIAL_SECURE_COOKIES='true')
        from app.demo_mvp import build_app
        import app,uvicorn
        # Reject module shadowing before building an application from the validated source tree.
        if Path(app.__file__).resolve()!=ROOT/'src/app/__init__.py':raise ValueError()
        transcriber=analyzer=None
        if a.automation_config:
            from app.automation_profile import load
            transcriber,analyzer=load(a.automation_config,state)
        application=build_app(instance_id=manifest['instance_id'],recording_transcriber=transcriber,recording_analyzer=analyzer)
        print(json.dumps({'state':'personal_pilot_ready','listener':'127.0.0.1','simulation':True,'asr_configured':transcriber is not None,'model_mode':('live_deepseek_transcript' if getattr(analyzer,'evidence_kind',None)=='live_model_transcript' else 'approved_synthetic_replay') if analyzer is not None else 'disabled','live_model_requests_enabled':analyzer.status()['live_model_requests_enabled'] if getattr(analyzer,'evidence_kind',None)=='live_model_transcript' else False}),flush=True)
        uvicorn.run(application,host='127.0.0.1',port=a.port,log_level='warning',access_log=False,proxy_headers=False)
    except Exception:print('{"state":"blocked","code":"PERSONAL_START_REJECTED","secrets_printed":false}',flush=True);return 2
    finally:
        if owner is not None:owner.__exit__(None,None,None)
    return 0
if __name__=='__main__':raise SystemExit(main())
