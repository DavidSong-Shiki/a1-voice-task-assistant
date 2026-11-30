"""Server-derived isolation checks for approved synthetic-audio validation.
Recording capability and upload callers must use a separate prepared state and instance.
No request flag can turn a formal directory into a test roster or authorize real employee notices."""
import json
from pathlib import Path
from sqlalchemy import select
from app.models import Record
from app.service import unpack
from app import enterprise_directory as directory
from app.directory_provider import DirectoryError
from app import demo_mvp as m

def isolated(db):
    """Return whether the prepared directory state contains only synthetic identity evidence."""
    if m.settings.mode!='personal_pilot' or directory.row_control(db) is None:return False
    try:
        _,_,_,value=directory.current(db)
        if not value['synthetic']:return False
    except DirectoryError:return False
    # Historical formal evidence also disqualifies the state, even with a synthetic current roster.
    for row in db.scalars(select(Record).where(Record.kind.in_(('leader_directory_snapshot','task','task_request')))):
        v=unpack(row)
        if row.kind=='leader_directory_snapshot' and v.get('synthetic') is not True:return False
        if row.kind in ('task','task_request') and v.get('assignee',{}).get('identity_evidence')=='dingtalk_readonly':return False
    return True

def require_isolated(db):
    """Reject synthetic-audio operations outside a verified isolated state."""
    if not isolated(db):m.fail('SYNTHETIC_AUDIO_REQUIRES_ISOLATED_STATE',409)

def approved_audio(sha):
    # Fixed, repository-owned approval manifest; no client path or model input.
    """Check the audio digest against the fixed repository-owned synthetic approval manifest."""
    path=Path(__file__).with_name('approved-synthetic-model-results.json')
    try: value=json.loads(path.read_text(encoding='utf-8')); approved={v['audio_sha256'] for v in value['cases']}
    except (OSError,UnicodeError,ValueError,KeyError,TypeError): m.fail('SYNTHETIC_MANIFEST_UNAVAILABLE',503)
    return sha in approved

def capability(db):
    """Expose synthetic upload capability only when the current state passes isolation checks."""
    enabled=isolated(db)
    return {'scope':'isolated_synthetic_directory' if enabled else 'unavailable','synthetic_audio_upload_enabled':enabled,'instance_id':m.settings.instance_id if enabled else None,'notifications_to_employees':False,'live_model_requests_enabled':False,'model_mode':'approved_synthetic_replay_only','isolation':'separate_state_and_instance_required'}
