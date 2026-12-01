"""Register the generic product policy, without enabling broad real capture."""
import argparse
import sqlite3
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'src'))
from tools.database_gate import database_owner


def main():
    p=argparse.ArgumentParser();p.add_argument('--state-dir',required=True)
    p.add_argument('--dispatch-mode',choices=['source_auto','human'],default='source_auto')
    args=p.parse_args()
    try:
        # Configure only this explicit local state. No DWS credential directory.
        import runner
        with database_owner(args.state_dir):
            return register(args,runner)
    except Exception:
        print('{"state":"blocked","code":"SOURCE_POLICY_REGISTRATION_REJECTED"}');return 2

def register(args,runner):
        root,state,origins=runner.configure(args.state_dir,['http://127.0.0.1:8211'])
        from app.models import Session,Record
        from app.bridge_protocol import load_control,canonical
        from app.service import unpack
        from app import auth
        from app.source_policy import register_policy
        control=load_control(root)
        with Session() as db:
            user=auth.public_account(unpack(db.get(Record,control['account_id'])))
            row=register_policy(db,control,user,dispatch_mode=args.dispatch_mode)
            print(canonical({'state':'policy_registered','policy_id':row.id,'dispatch_mode':args.dispatch_mode,
                             'real_all_source_capture_enabled':False,'business_calls':0}).decode())
        return 0


if __name__=='__main__':raise SystemExit(main())
