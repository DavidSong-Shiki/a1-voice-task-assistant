"""App-owned account check exported without sharing the SQLite/WAL with a host."""
import time
from app.bridge_protocol import load_control,spool,publish,signed,BridgeError
from app.config import settings
from app.models import Session,Record
from app.service import unpack

def refresh():
    try:control=load_control(settings.state_dir,settings.instance_id)
    except (BridgeError,OSError):return
    with Session() as db:
        row=db.get(Record,control['account_id'])
        account=unpack(row) if row else {}
        allowed=(account.get('enabled') is True and account.get('role')=='leader'
                 and account.get('subject_id')==control['leader_id']
                 and account.get('auth_version')==control['account_auth_version'])
    payload={k:control[k] for k in ('instance_id','generation','binding_id','account_id','account_auth_version')}
    payload.update(allowed=allowed,expires_at=time.time()+2)
    publish(spool(settings.state_dir)/'binding-lease.json',signed(payload,control['key']),replace=True)
