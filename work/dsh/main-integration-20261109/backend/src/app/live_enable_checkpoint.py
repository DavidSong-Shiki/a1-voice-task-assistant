"""Maintain the explicit immutable enable boundary used by LiveAnalyzer.
It lives outside business state and the budget schema and is never created at startup.
Preserve it with the ledger, initialization anchor and once marker.
Loss requires restoring the exact file rather than silently enabling a new stage.
"""
import hashlib,json,re
from datetime import datetime,timezone
from pathlib import Path
from app import live_model_budget as budget
from app.personal_policy import private_bytes,decode
from app.voice_model import ModelError

# Return the checkpoint path within the separate persistent budget directory.
def path(cfg):return Path(cfg['budget_state_dir'])/'data/live-model-enable-checkpoint.json'

def fingerprint(cfg):
 """Hash authorization-relevant configuration while excluding renewable pricing attestations."""
 return hashlib.sha256(json.dumps({k:v for k,v in cfg.items() if k not in ('pricing_verified_at','pricing_valid_until','pricing_ref','pricing_long_term')},sort_keys=True).encode()).hexdigest()

def validate(value,cfg):
 """Require checkpoint schema, ledger anchor, owner binding and an authorized enable time."""
 from app.live_model import aware
 try:
  anchor=budget.read_anchor(budget.path(cfg['budget_state_dir']))
  expected={'version':1,'binding':budget.binding(cfg),'authorization_profile_sha256':fingerprint(cfg),'stage_anchor_id':anchor['initialization_id']}
  if type(value) is not dict or type(value.get('version')) is not int or set(value)!=set(expected)|{'enabled_after','enable_ref'} or any(value.get(k)!=v for k,v in expected.items()):raise ValueError()
  if type(value['enable_ref']) is not str or not re.fullmatch('[A-Za-z0-9_.:-]{1,160}',value['enable_ref']):raise ValueError()
  # The checkpoint cannot authorize older work or a future enable boundary.
  floor=aware(value['enabled_after'])
  if not aware(cfg['authorized_after'])<=floor<=datetime.now(timezone.utc):raise ValueError()
  return floor
 except Exception:raise ModelError('LIVE_ENABLE_CHECKPOINT_INVALID') from None

def read(cfg):
 """Read a private valid checkpoint and return its enable time and exact content digest."""
 target=path(cfg)
 if not target.exists() and not target.is_symlink():raise ModelError('LIVE_ENABLE_CHECKPOINT_REQUIRED')
 try:
  budget.safe(target);raw=private_bytes(target,8192);value=decode(raw)
 except Exception:raise ModelError('LIVE_ENABLE_CHECKPOINT_INVALID') from None
 return validate(value,cfg),hashlib.sha256(raw).hexdigest()

def create(cfg,*,enabled_after,enable_ref):
 # Existing anchored ledger is mandatory. This operation cannot initialize it.
 """Create the checkpoint once, requiring an existing anchored ledger and explicit reference."""
 budget.summary(budget.path(cfg['budget_state_dir']),cfg)
 anchor=budget.read_anchor(budget.path(cfg['budget_state_dir']))
 value={'version':1,'binding':budget.binding(cfg),'authorization_profile_sha256':fingerprint(cfg),'stage_anchor_id':anchor['initialization_id'],'enabled_after':enabled_after,'enable_ref':enable_ref}
 validate(value,cfg)
 target=path(cfg)
 if any(p.is_symlink() for p in (target,*target.parents)):raise ModelError('LIVE_ENABLE_CHECKPOINT_INVALID')
 try:budget.write_marker(target,value)
 except FileExistsError:raise ModelError('LIVE_ENABLE_CHECKPOINT_ALREADY_EXISTS') from None
 read(cfg)
 return value
