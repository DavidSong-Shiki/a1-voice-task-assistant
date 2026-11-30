"""Load explicit state and instance configuration for local-trial and personal runtimes.
Backend modules share the frozen settings created at import time.
Require the declared database to belong to the validated state manifest;
there is no implicit production or provider fallback."""
import json
import os
from dataclasses import dataclass
from pathlib import Path


def _configuration():
    """Validate environment paths, state manifest, origins and cookie policy; return settings inputs."""
    try:
        state=Path(os.environ['TRIAL_STATE_DIR'])
        database=Path(os.environ['TRIAL_DATABASE_PATH'])
        if not state.is_absolute() or not database.is_absolute():raise ValueError()
        if any(p.is_symlink() for p in [state,*state.parents,database,database.parent]):raise ValueError()
        state=state.resolve();database=database.resolve()
        # Pin storage to this state tree rather than accepting an arbitrary SQLite file.
        if database!=state/'data/trial.sqlite3':raise ValueError()
        def pairs(items):
            """Reject duplicate manifest keys while decoding explicit state configuration."""
            result={}
            for key,value in items:
                if key in result:raise ValueError()
                result[key]=value
            return result
        manifest=json.loads((state/'state.json').read_text(encoding='utf-8'),object_pairs_hook=pairs)
        if set(manifest)!={'format_version','schema_version','app_snapshot_version','instance_id','source_kind'} or any(type(manifest[k]) is not int or manifest[k]!=1 for k in ('format_version','schema_version','app_snapshot_version')):raise ValueError()
        if manifest['source_kind']!='local_trial' or manifest['instance_id']!=os.environ['TRIAL_INSTANCE_ID']:raise ValueError()
        origins=tuple(filter(None,os.getenv('TRIAL_ALLOWED_ORIGINS','').split(',')))
        from urllib.parse import urlsplit
        for origin in origins:
            parsed=urlsplit(origin)
            if parsed.scheme not in ('http','https') or not parsed.netloc or parsed.path or parsed.query or parsed.fragment or parsed.username:raise ValueError()
        secure=os.getenv('TRIAL_SECURE_COOKIES','false')
        if secure not in ('true','false'):raise ValueError()
        return state,database,manifest['instance_id'],origins,secure=='true'
    except (OSError,KeyError,ValueError,TypeError):raise ValueError('TRIAL_EXPLICIT_CONFIGURATION_REQUIRED') from None

@dataclass(frozen=True)
class Settings:
    """Hold immutable runtime paths, identity and default local safety settings."""
    state_dir:Path
    database_path:Path
    instance_id:str
    allowed_origins:tuple
    secure_cookies:bool
    mode:str='local_trial'
    external_writes_enabled:bool=False
    session_hours:int=8
    closing_hour:int=18
    @property
    def database_url(self):
        """Return the SQLite connection URL for the validated database path."""
        return 'sqlite:///'+str(self.database_path)

_mode=os.getenv('A1_RUNTIME_MODE','local_trial')
if _mode not in ('local_trial','personal_pilot'):raise ValueError('RUNTIME_MODE_INVALID')
settings=Settings(*_configuration(),mode=_mode)
