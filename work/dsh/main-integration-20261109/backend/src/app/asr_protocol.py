"""ASR file contract shared by job scheduling and worker-side consumers.
Load private settings without app configuration, database access or credentials.
Every setting must match the active bridge binding and bounded read/upload policy."""
from pathlib import Path
import re
from app.bridge_protocol import BridgeError,load_control,read_private,private_dir

def root(state):
    """Create and validate the private ASR request, result and checkpoint directories."""
    directory=private_dir(Path(state)/'asr-bridge',create=True)
    for part in ('requests','results','claimed','cancel','checkpoints'):private_dir(directory/part,create=True)
    return directory

def configuration(state,instance=None):
    """Return active bridge control and strictly validated, binding-matched ASR settings."""
    state=Path(state);control=load_control(state,instance)
    cfg=read_private(state/'config/asr-settings.json',65536)
    if type(cfg) is not dict or cfg.get('version')!=1 or cfg.get('enabled') is not True:raise BridgeError('ASR_PROVIDER_NOT_CONFIGURED')
    for field in ('instance_id','generation','binding_id','profile_ref','leader_id'):
        if cfg.get(field)!=control[field]:raise BridgeError('ASR_BINDING_REVOKED')
    if cfg.get('mode')!=control['mode']:raise BridgeError('ASR_BINDING_REVOKED')
    # These bounds cap provider reads and how long an authorization can remain usable.
    for key,lo,hi in [('read_limit',1,5),('read_interval',20,120),('job_ttl',60,1800),('initial_read_delay',0,120)]:
        if type(cfg.get(key)) is not int or not lo<=cfg[key]<=hi:raise BridgeError('ASR_CONFIGURATION_INVALID')
    if type(cfg.get('verified')) is not bool or type(cfg.get('upload_contract_enabled')) is not bool:raise BridgeError('ASR_CONFIGURATION_INVALID')
    if 'live_trial' in cfg and type(cfg['live_trial']) is not bool:raise BridgeError('ASR_CONFIGURATION_INVALID')
    allowed=cfg.get('allowed_audio_sha256')
    if type(allowed) is not list or len(allowed)>20 or any(type(v) is not str or not re.fullmatch('[a-f0-9]{64}',v) for v in allowed):raise BridgeError('ASR_CONFIGURATION_INVALID')
    if cfg.get('live_trial') and (cfg['mode']!='live_dws' or cfg['verified'] or not cfg['upload_contract_enabled'] or len(allowed)!=1 or type(cfg.get('verification_ref')) is not str or not cfg['verification_ref'].strip()):raise BridgeError('ASR_CONFIGURATION_INVALID')
    return control,cfg

