"""Export a short-lived app-owned account check for the external bridge host.
The scheduler publishes a signed lease instead of sharing the SQLite database or WAL.
The lease binds the account version and current bridge generation for two seconds."""
import time
from app.bridge_protocol import load_control,spool,publish,signed,BridgeError
from app.config import settings
from app.models import Session,Record
from app.service import unpack

def refresh():
    """Publish whether the active bridge's leader account still matches its authorization."""
    try:control=load_control(settings.state_dir,settings.instance_id)
    except (BridgeError,OSError):return
    with Session() as db:
        row=db.get(Record,control['account_id'])
        account=unpack(row) if row else {}
        allowed=(account.get('enabled') is True and account.get('role')=='leader'
                 and account.get('subject_id')==control['leader_id']
                 and account.get('auth_version')==control['account_auth_version'])
    payload={k:control[k] for k in ('instance_id','generation','binding_id','account_id','account_auth_version')}
    # The short lease bounds how long a host can rely on an app-side account check.
    payload.update(allowed=allowed,expires_at=time.time()+2)
    publish(spool(settings.state_dir)/'binding-lease.json',signed(payload,control['key']),replace=True)
