"""Explicit owner- and organization-bound backup operations for personal state.
Wraps state_cli validation, backup and restore with private owner-scope context.
Default trial export stays closed; scope context is reset after every operation."""
import argparse,json,sys
from contextlib import contextmanager
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'src')]
from tools import state_cli as storage
from tools.database_gate import offline_database
from app.personal_policy import configuration,scope_hash

@contextmanager
def personal_scope(private_config):
    """Temporarily bind storage validation to the configured organization and owner hash."""
    cfg,_=configuration(private_config,verify_secret=False)
    scope={'organization_id':cfg['organization_id'],'owner_scope_sha256':scope_hash(cfg)}
    # Context-local scope must be restored even when archive validation or restore fails.
    token=storage._PERSONAL_SCOPE.set(scope)
    try:yield scope
    finally:storage._PERSONAL_SCOPE.reset(token)

@offline_database
def validate_personal_state(state,*,private_config):
    """Validate offline state and owner markers before running the real database validator."""
    root,manifest=storage.validate_state(state)
    with personal_scope(private_config) as scope:
        marker=storage.read_json(root/'config/personal-state.json')
        if marker!={'version':1,'instance_id':manifest['instance_id'],'owner_scope_sha256':scope['owner_scope_sha256']}:raise storage.StateError('PERSONAL_OWNER_SCOPE_MISMATCH')
        return storage.validate_db(root/'data/trial.sqlite3',instance_id=manifest['instance_id'])

@offline_database
def backup_personal(state,output,*,private_config):
    """Validate offline personal state, then create its scoped backup through state_cli."""
    validate_personal_state(state,private_config=private_config)
    with personal_scope(private_config):return storage.backup(state,output)

def validate_backup_personal(backup,*,private_config):
    """Validate an archive under the configured personal owner scope."""
    with personal_scope(private_config):return storage.validate_backup(backup)

def restore_personal(backup,state,*,private_config):
    """Restore an archive through state_cli with the configured personal scope enforced."""
    with personal_scope(private_config):return storage.restore(backup,state)

def main():
    """Run explicit backup, verification or restore and emit secret-free operation status."""
    p=argparse.ArgumentParser();p.add_argument('operation',choices=['backup','verify','restore']);p.add_argument('--state-dir');p.add_argument('--output');p.add_argument('--backup');p.add_argument('--private-config',required=True);a=p.parse_args()
    try:
        if a.operation=='backup':backup_personal(a.state_dir,a.output,private_config=a.private_config)
        elif a.operation=='verify':validate_backup_personal(a.backup,private_config=a.private_config)
        else:restore_personal(a.backup,a.state_dir,private_config=a.private_config)
        print(json.dumps({'state':'completed','operation':a.operation,'source_kind':'personal_pilot_business_backup','secrets_included':False,'sessions_included':False}))
    except Exception:print(json.dumps({'state':'blocked','code':'PERSONAL_BACKUP_REJECTED','operation':a.operation}));raise SystemExit(2) from None
if __name__=='__main__':main()
