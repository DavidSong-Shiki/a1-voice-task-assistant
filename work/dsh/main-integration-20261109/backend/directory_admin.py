"""Run explicit owner/corporation-bound directory maintenance commands.
This CLI provides no daemon, login expansion or raw employee dump.
Run only against an authorized isolated candidate until publication is approved."""
import argparse,asyncio,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT/'src')]

def configure(args):
    """Validate installation and owner scope before installing the explicit maintenance environment."""
    from tools.state_cli import validate_state,safe_path,validate_db
    from app.personal_policy import active,scope_hash
    from app.personal_backup import personal_scope
    state,manifest=validate_state(args.state_dir);private=safe_path(args.private_config)
    cfg,policy=active(state,private)
    # Reject mismatched installations and private files located inside the exportable state tree.
    if policy['instance_id']!=manifest['instance_id'] or private.is_relative_to(state) or safe_path(cfg['app_secret_file']).is_relative_to(state):raise ValueError()
    if cfg['organization_id']!=args.organization_id or scope_hash(cfg)!=args.owner_scope_sha256:raise ValueError()
    with personal_scope(private):validate_db(state/'data/trial.sqlite3',instance_id=manifest['instance_id'])
    # Explicit maintenance writer uses the same SQLite BEGIN IMMEDIATE/CAS and
    # authorization-commit gate as the runner. It does not clear database-owner,
    # replace files, change sessions, or spawn another app server.
    for key in list(os.environ):
        if key.startswith(('A1_','TRIAL_','DWS_','DEEPSEEK_','PILOT_')) or key.upper() in ('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','NO_PROXY','PYTHONPATH','PYTHONHOME'):os.environ.pop(key,None)
    os.environ.update(A1_RUNTIME_MODE='personal_pilot',PILOT_PRIVATE_CONFIG=str(private),TRIAL_STATE_DIR=str(state),TRIAL_DATABASE_PATH=str(state/'data/trial.sqlite3'),TRIAL_INSTANCE_ID=manifest['instance_id'],TRIAL_ALLOWED_ORIGINS=cfg['public_origin'],TRIAL_SECURE_COOKIES='true')
    return cfg

def main():
    """Dispatch a reviewed directory operation and print a safe result without employee dumps."""
    parser=argparse.ArgumentParser(description='One explicit owner/corp-bound directory operation; never schedules work')
    parser.add_argument('operation',choices=['refresh','status','authorize-all','disable','sync','approve-staged','abandon-sync','rollback-snapshot'])
    parser.add_argument('--state-dir',required=True);parser.add_argument('--private-config',required=True)
    parser.add_argument('--organization-id',required=True);parser.add_argument('--owner-scope-sha256',required=True)
    parser.add_argument('--authorization-ref');parser.add_argument('--attempt-id');parser.add_argument('--snapshot-id');parser.add_argument('--review-ref')
    parser.add_argument('--max-age-seconds',type=int,default=86400)
    parser.add_argument('--approve-readonly',action='store_true')
    args=parser.parse_args()
    try:
        cfg=configure(args)
        from app import enterprise_directory as d
        from app.directory_provider import DingTalkDirectoryReader,ApplicationToken
        from app.models import Session
        if args.operation=='status':
            with Session() as db:result=d.status(db)
        elif args.operation in ('authorize-all','disable'):
            if not args.authorization_ref:raise ValueError()
            result=d.authorize_all(authorization_ref=args.authorization_ref,enabled=args.operation=='authorize-all',synthetic=False,max_age_seconds=args.max_age_seconds)
        elif args.operation in ('sync','refresh'):
            # Directory reads still require explicit operator approval before contacting the provider.
            if not args.approve_readonly:raise ValueError()
            async def once():
                """Run one directory read or refresh and always close its provider client."""
                reader=DingTalkDirectoryReader(organization_id=cfg['organization_id'],token_provider=ApplicationToken(cfg))
                try:
                    if args.operation=='refresh':
                        from app.directory_refresh import refresh
                        return await refresh(reader)
                    return await d.sync(reader)
                finally:await reader.aclose()
            result=asyncio.run(once())
        else:
            target=args.snapshot_id if args.operation=='rollback-snapshot' else args.attempt_id
            if not target or not args.review_ref:raise ValueError()
            fn=d.approve_staged if args.operation=='approve-staged' else (d.rollback_snapshot if args.operation=='rollback-snapshot' else d.abandon_sync)
            result=fn(target,review_ref=args.review_ref)
        print(json.dumps({'operation':args.operation,'result':result,'secrets_included':False,'employee_data_dumped':False},ensure_ascii=False));return 0
    except BaseException as error:
        if isinstance(error,(KeyboardInterrupt,asyncio.CancelledError)):code='DIRECTORY_OPERATION_INTERRUPTED'
        else:
            from app.directory_provider import DirectoryError
            code=str(error) if isinstance(error,DirectoryError) else 'DIRECTORY_OPERATION_REJECTED'
        print(json.dumps({'state':'blocked','code':code,'secrets_included':False,'employee_data_dumped':False}));return 2
if __name__=='__main__':raise SystemExit(main())
