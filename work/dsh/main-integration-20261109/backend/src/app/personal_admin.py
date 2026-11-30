"""Explicit command-line preparation, activation and revocation of personal state.
Uses offline database checks and private configuration to bind one owner and instance.
Never calls DingTalk or prints secrets; identity scope changes require separate state."""
import argparse,json,os,secrets,sqlite3,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'src')]
from tools.database_gate import offline_database
from tools.state_cli import prepare,validate_state
from app.personal_policy import configuration,scope_hash,decode,private_bytes,fence,PolicyError,serialized_authorization
from app.bridge_protocol import publish,read_private,safe_path

def initialize_personal(state,*,private_config):
    """Validate private configuration and prepare state before offline owner initialization."""
    state=safe_path(state);configuration(private_config)
    if not state.exists():prepare(state)
    return _initialize_personal(state,private_config=private_config)

@offline_database
def _initialize_personal(state,*,private_config):
    """Bind clean offline state to its owner, seed nonlogin simulation actors and activate it."""
    state=safe_path(state);private_config=safe_path(private_config)
    cfg,digest=configuration(private_config)
    # Business-state copies must never carry app credentials or their private configuration.
    if private_config.is_relative_to(state) or safe_path(cfg['app_secret_file']).is_relative_to(state):raise PolicyError('PRIVATE_CONFIG_MUST_BE_OUTSIDE_STATE')
    if not state.exists():prepare(state)
    _,manifest=validate_state(state)
    if (state/'config/initial-credentials.json').exists() or (state/'config/demo-quick-login.json').exists():raise PolicyError('PERSONAL_REQUIRES_SEPARATE_STATE')
    for name in ('dws-bridge.json','asr-settings.json','batch-settings.json'):
        if (state/'config'/name).exists():raise PolicyError('PERSONAL_EXTERNAL_SERVICES_MUST_BE_ABSENT')
    os.environ.update(A1_RUNTIME_MODE='personal_pilot',PILOT_PRIVATE_CONFIG=str(private_config),TRIAL_STATE_DIR=str(state),TRIAL_DATABASE_PATH=str(state/'data/trial.sqlite3'),TRIAL_INSTANCE_ID=manifest['instance_id'],TRIAL_ALLOWED_ORIGINS=cfg['public_origin'],TRIAL_SECURE_COOKIES='true')
    if 'app.config' in sys.modules:
        bound=sys.modules['app.config'].settings
        if bound.state_dir!=state.resolve() or bound.instance_id!=manifest['instance_id'] or bound.mode!='personal_pilot':raise PolicyError('FRESH_PERSONAL_PROCESS_REQUIRED')
    from app.models import Base,engine,Session,Record,uid,now
    from sqlalchemy import select,text
    from app import auth
    from app.task_index import ensure_task_index
    Base.metadata.create_all(engine)
    ensure_task_index(engine)
    with engine.connect() as conn:conn.exec_driver_sql('PRAGMA user_version=1');conn.commit()
    scope=scope_hash(cfg)
    with Session() as db:
        db.execute(text('BEGIN IMMEDIATE'))
        binding=db.scalar(select(Record).where(Record.kind=='personal_owner_scope'))
        if binding:
            if json.loads(binding.data).get('scope_sha256')!=scope:raise PolicyError('IDENTITY_SCOPE_CHANGE_REQUIRES_NEW_STATE')
        # Existing business rows cannot acquire a new owner merely by adding a marker.
        elif db.scalar(select(Record.id).where(Record.kind.in_(['input','task','leader_recording','mvp_source']))):raise PolicyError('PERSONAL_FOREIGN_BUSINESS_STATE')
        else:auth.new(db,'personal_owner_scope',{'scope_sha256':scope,'identity_kind':'personal_pilot_owner','source_kind':'demo_mvp','synthetic':True})
        marker=db.scalar(select(Record).where(Record.kind=='trial_instance',Record.dedup=='instance'))
        if marker:
            if json.loads(marker.data).get('instance_id')!=manifest['instance_id']:raise PolicyError('PERSONAL_INSTANCE_MISMATCH')
        else:auth.new(db,'trial_instance',{'instance_id':manifest['instance_id']},'instance')
        # Controlled simulation actors are not DingTalk directory entries and
        # have no passwords or login routes. Only the real owner can sign in.
        actors=[('employee-a','王志明','安装部'),('employee-b','王志明','采购部'),('employee-c','李晓峰','仓储部')]
        existing={json.loads(r.data).get('subject_id') for r in db.scalars(select(Record).where(Record.kind=='trial_account'))}
        for subject,name,department in actors:
            if subject not in existing:auth.new(db,'trial_account',{'subject_id':subject,'role':'employee','name':name,'department':department,'organization_id':auth.ORG,'enabled':True,'auth_version':1,'identity_kind':'simulation_member_no_login'},'simulation:'+subject)
        db.commit()
    (state/'data/trial.sqlite3').chmod(0o600)
    publish(state/'config/personal-state.json',{'version':1,'instance_id':manifest['instance_id'],'owner_scope_sha256':scope},replace=True)
    return activate_personal(state,private_config=private_config)

@offline_database
@serialized_authorization
def activate_personal(state,*,private_config):
    """Validate state identity, permanently revoke the prior generation and publish a new policy."""
    state,manifest=validate_state(state);cfg,digest=configuration(private_config)
    if safe_path(private_config).is_relative_to(state) or safe_path(cfg['app_secret_file']).is_relative_to(state):raise PolicyError('PRIVATE_CONFIG_MUST_BE_OUTSIDE_STATE')
    marker=read_private(state/'config/personal-state.json')
    scope=scope_hash(cfg)
    if marker.get('instance_id')!=manifest['instance_id'] or marker.get('owner_scope_sha256')!=scope:raise PolicyError('IDENTITY_SCOPE_CHANGE_REQUIRES_NEW_STATE')
    path=state/'config/personal-policy.json'
    # Reactivation cannot make any session from the old generation valid again.
    if path.exists():fence(state,read_private(path)['generation'])
    generation=secrets.token_hex(16)
    publish(path,{'version':1,'generation':generation,'configuration_sha256':digest,'owner_scope_sha256':scope,'instance_id':manifest['instance_id']},replace=True)
    return {'state':'activated','mode':'personal_pilot','identity_online_verified':False,'simulation':True,'external_business_writes':False,'generation':generation}

@serialized_authorization
def stop_personal(state):
    """Permanently revoke the current generation while preserving business data."""
    policy=read_private(safe_path(state)/'config/personal-policy.json');fence(state,policy['generation'])
    return {'state':'stopped','data_preserved':True,'previous_generation_permanently_revoked':True}

def main():
    """Run preparation, activation or stop with secret-free JSON output."""
    p=argparse.ArgumentParser();p.add_argument('operation',choices=['prepare','activate','stop']);p.add_argument('--state-dir',required=True);p.add_argument('--private-config');a=p.parse_args()
    try:
        if a.operation=='stop':value=stop_personal(a.state_dir)
        elif a.operation=='prepare':value=initialize_personal(a.state_dir,private_config=a.private_config)
        else:value=activate_personal(a.state_dir,private_config=a.private_config)
        print(json.dumps(value))
    except Exception:print('{"state":"blocked","code":"PERSONAL_ADMIN_REJECTED","secrets_printed":false}');raise SystemExit(2) from None
if __name__=='__main__':main()
