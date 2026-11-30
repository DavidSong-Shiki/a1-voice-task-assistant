"""Maintain the explicit persistent stage ledger used by LiveAnalyzer.
Never implicitly create, reset or retry a stage; unknown requests keep full reservations.
Money uses integer micro-CNY. Keep the ledger in separate budget-state/data,
not business state or a read-only private profile, and preserve its latest version
across business restore/rollback; a missing ledger blocks live requests.
"""
from app import platform_fs as pfs
import hashlib,json,os,re,sqlite3,stat,secrets
from pathlib import Path
from contextlib import contextmanager
from datetime import datetime,timezone
from app.voice_model import ModelError
CAP=9_000_000
INPUT_BOUND=2_000_000  # Twice the published 1M model context, not a text estimate.
OUTPUT_CAP=4096
INPUT_RATE=2
OUTPUT_RATE=8
RESERVE=INPUT_BOUND*INPUT_RATE+OUTPUT_CAP*OUTPUT_RATE
MAX_REQUESTS=64

# Return the current UTC ledger timestamp in ISO format.
def stamp():return datetime.now(timezone.utc).isoformat()
# Serialize ledger metadata deterministically for binding and request hashes.
def canonical(v):return json.dumps(v,sort_keys=True,ensure_ascii=False,separators=(',',':'))
# Select the stage, account and owner-scope identity recorded in the ledger.
def binding(cfg):return {k:cfg[k] for k in ('stage_id','account_ref','owner_scope_sha256')}
# Return the ledger path within the separate budget-state directory.
def path(state):return Path(state)/'data/live-model-budget.sqlite3'
def safe(file):
 """Require an absolute regular private file with no symlink path components."""
 file=Path(file)
 if not file.is_absolute() or any(p.is_symlink() for p in (file,*file.parents)):raise ModelError('MODEL_BUDGET_PATH_REJECTED')
 try:s=file.stat()
 except OSError:raise ModelError('MODEL_BUDGET_NOT_INITIALIZED') from None
 if not stat.S_ISREG(s.st_mode) or not pfs.private_mode(s.st_mode):raise ModelError('MODEL_BUDGET_PATH_REJECTED')
 return file
@contextmanager
def connect(file):
 """Yield a serialized ledger transaction and normalize storage failures to budget errors."""
 file=safe(file)
 try:
  db=sqlite3.connect(str(file),timeout=5,isolation_level=None);db.row_factory=sqlite3.Row
  # Serialize claims and settlement durably across independent business transactions.
  db.execute('PRAGMA synchronous=FULL');db.execute('BEGIN IMMEDIATE')
  if 'pricing_json' not in {r[1] for r in db.execute('PRAGMA table_info(attempts)')}:db.execute('ALTER TABLE attempts ADD COLUMN pricing_json TEXT')
  yield db
  db.commit()
 except ModelError:raise
 except (sqlite3.Error,OSError,ValueError,TypeError,KeyError):raise ModelError('MODEL_BUDGET_INVALID') from None
 finally:
  if 'db' in locals():db.close()
def metadata(db,cfg):
 """Validate ledger constants, owner binding and initialization-anchor identity."""
 try:v=json.loads(db.execute('SELECT data FROM metadata WHERE id=1').fetchone()[0])
 except Exception:raise ModelError('MODEL_BUDGET_INVALID') from None
 if not isinstance(v,dict):raise ModelError('MODEL_BUDGET_INVALID')
 expected={'version':1,'binding':binding(cfg),'cap_micro_cny':CAP,'input_bound':INPUT_BOUND,'output_cap':OUTPUT_CAP,'input_rate':INPUT_RATE,'output_rate':OUTPUT_RATE,'max_requests':MAX_REQUESTS}
 if any(v.get(k)!=value for k,value in expected.items()):raise ModelError('MODEL_BUDGET_SCOPE_MISMATCH')
 location=db.execute('PRAGMA database_list').fetchone()[2];anchor=read_anchor(location)
 if anchor.get('binding')!=binding(cfg) or anchor.get('cap_micro_cny')!=CAP or v.get('stage_anchor_id')!=anchor['initialization_id']:raise ModelError('MODEL_BUDGET_STAGE_ANCHOR_MISMATCH')
 return v

# Return the durable one-time stage initialization sidecar path.
def anchor_path(file):return Path(file).parent/'live-model-stage-init-20261028.json'
def read_anchor(file):
 """Read and validate the private initialized-stage sidecar or block requests."""
 marker=anchor_path(file)
 try:
  safe(marker)
  with os.fdopen(os.open(marker,os.O_RDONLY|pfs.NOFOLLOW),'rb') as stream:raw=stream.read(8193)
  if len(raw)>8192:raise ValueError()
  value=json.loads(raw)
  if not isinstance(value,dict) or value.get('version')!=1 or value.get('state')!='initialized' or not isinstance(value.get('initialization_id'),str):raise ValueError()
  return value
 except Exception:raise ModelError('MODEL_BUDGET_STAGE_ANCHOR_INVALID_OR_MISSING') from None

def write_marker(file,value,*,replace=False):
 """Durably publish a private marker, optionally replacing it atomically."""
 destination=Path(file);target=Path(str(destination)+'.ready-'+secrets.token_hex(8)) if replace else destination
 fd=os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY|pfs.NOFOLLOW,0o600)
 with os.fdopen(fd,'w', encoding='utf-8') as stream:stream.write(canonical(value));stream.flush();os.fsync(stream.fileno())
 if replace:os.replace(target,destination)
 pfs.fsync_dir(destination.parent, directory=False)

def initialize(file,cfg):
 """Claim and initialize a new ledger once without resetting any existing stage."""
 file=Path(file)
 if not file.is_absolute() or any(p.is_symlink() for p in (file,*file.parents)):raise ModelError('MODEL_BUDGET_PATH_REJECTED')
 if file.exists():raise FileExistsError('existing ledger cannot be initialized')
 marker=anchor_path(file)
 claim={'version':1,'binding':binding(cfg),'cap_micro_cny':CAP,'initialization_id':secrets.token_hex(32),'state':'initialization_claimed','created_at':stamp()}
 try:write_marker(marker,claim)
 except FileExistsError:raise ModelError('MODEL_BUDGET_STAGE_ALREADY_INITIALIZED_OR_INTERRUPTED') from None
 # The durable sidecar claim is published BEFORE ledger creation. Any failure
 # retains it; no recovery path implicitly starts a new nine-yuan stage.
 fd=os.open(file,os.O_CREAT|os.O_EXCL|os.O_WRONLY|pfs.NOFOLLOW,0o600);os.close(fd)
 with sqlite3.connect(file) as db:
  db.execute('PRAGMA synchronous=FULL');db.execute('CREATE TABLE metadata(id INTEGER PRIMARY KEY CHECK(id=1),data TEXT NOT NULL)')
  db.execute('CREATE TABLE attempts(key TEXT PRIMARY KEY, recording_id TEXT NOT NULL, audio_sha256 TEXT NOT NULL, text_sha256 TEXT NOT NULL, request_sha256 TEXT NOT NULL, pricing_ref TEXT NOT NULL, state TEXT NOT NULL, held_micro_cny INTEGER NOT NULL, usage_json TEXT, started_at TEXT NOT NULL, finished_at TEXT, code TEXT)')
  v={'version':1,'binding':binding(cfg),'stage_anchor_id':claim['initialization_id'],'cap_micro_cny':CAP,'input_bound':INPUT_BOUND,'output_cap':OUTPUT_CAP,'input_rate':INPUT_RATE,'output_rate':OUTPUT_RATE,'max_requests':MAX_REQUESTS,'created_at':stamp(),'stop_code':None};db.execute('INSERT INTO metadata VALUES(1,?)',(canonical(v),))
 claim['state']='initialized';write_marker(marker,claim,replace=True)
 return summary(file,cfg)

def charge(prompt,completion,pricing_json=None):
 """Compute integer micro-CNY charges, rounding catalog-based rates upward."""
 if pricing_json is None:return prompt*INPUT_RATE+completion*OUTPUT_RATE
 try:
  p=json.loads(pricing_json)
  if not isinstance(p,dict) or set(p)!={'provider','model','in_cents','out_cents'} or any(not isinstance(p[k],str) or not p[k] for k in ('provider','model')) or any(type(p[k]) is not int or p[k]<0 for k in ('in_cents','out_cents')):raise ValueError()
  # Cents per million tokens become micro-CNY by dividing by 100 and rounding upward.
  return (prompt*p['in_cents']+completion*p['out_cents']+99)//100
 except (ValueError,TypeError,KeyError):raise ModelError('MODEL_BUDGET_INVALID') from None

def totals(db):
 """Validate all reservations/settlements and return attempt count and held cost."""
 rows=list(db.execute('SELECT state,held_micro_cny,usage_json,pricing_json FROM attempts'))
 for row in rows:
  if row['state'] in ('reserved','unknown'):
   if row['held_micro_cny']!=charge(INPUT_BOUND,OUTPUT_CAP,row['pricing_json']):raise ModelError('MODEL_BUDGET_INVALID')
  elif row['state']=='settled':
   try:u=json.loads(row['usage_json'])
   except Exception:raise ModelError('MODEL_BUDGET_INVALID') from None
   if not isinstance(u,dict) or any(type(u.get(k)) is not int for k in ('prompt_tokens','completion_tokens','total_tokens')) or not 0<u['prompt_tokens']<=INPUT_BOUND or not 0<u['completion_tokens']<=OUTPUT_CAP or u['total_tokens']!=u['prompt_tokens']+u['completion_tokens'] or row['held_micro_cny']!=charge(u['prompt_tokens'],u['completion_tokens'],row['pricing_json']):raise ModelError('MODEL_BUDGET_INVALID')
  else:raise ModelError('MODEL_BUDGET_INVALID')
 held=sum(r['held_micro_cny'] for r in rows)
 if held<0:raise ModelError('MODEL_BUDGET_INVALID')
 return len(rows),held
def summary(file,cfg):
 """Return validated stage usage, unknown-attempt count and current stop/readiness state."""
 with connect(file) as db:
  v=metadata(db,cfg);count,held=totals(db)
  return {'stage_id':cfg['stage_id'],'cap_micro_cny':CAP,'held_or_settled_micro_cny':held,'remaining_micro_cny':None,'attempt_count':count,'request_limit':None,'unlimited':True,'legacy_cap_micro_cny':CAP,'legacy_request_limit':MAX_REQUESTS,'per_request_reserve_micro_cny':RESERVE,'stop_code':v['stop_code'],'next_request_allowed':not (v['stop_code'] and v['stop_code']!='MODEL_BUDGET_UNKNOWN_REQUIRES_REVIEW'),'unknown_attempts':db.execute("SELECT COUNT(*) FROM attempts WHERE state IN ('reserved','unknown')").fetchone()[0]}

def reserve(file,cfg,request,wire,*,pricing=None):
 """Durably claim a unique source/input attempt and reserve its worst-case token cost."""
 key=hashlib.sha256(canonical([binding(cfg),request['recording_id'],request['audio_sha256'],request['input_sha256']]).encode()).hexdigest()
 with connect(file) as db:
  v=metadata(db,cfg)
  # Any prior claim, including an unknown outcome, permanently consumes this attempt key.
  if db.execute('SELECT 1 FROM attempts WHERE key=?',(key,)).fetchone():raise ModelError('MODEL_ATTEMPT_ALREADY_CLAIMED_NO_RETRY')
  totals(db)
  if v['stop_code'] and v['stop_code']!='MODEL_BUDGET_UNKNOWN_REQUIRES_REVIEW':raise ModelError(v['stop_code'])
  pricing_json=canonical(pricing) if pricing is not None else None
  held=charge(INPUT_BOUND,OUTPUT_CAP,pricing_json)
  if pricing is None:
   db.execute('INSERT INTO attempts(key,recording_id,audio_sha256,text_sha256,request_sha256,pricing_ref,state,held_micro_cny,started_at) VALUES(?,?,?,?,?,?,?,?,?)',(key,request['recording_id'],request['audio_sha256'],request['input_sha256'],hashlib.sha256(wire).hexdigest(),cfg['pricing_ref'],'reserved',RESERVE,stamp()))
  else:
   db.execute('INSERT INTO attempts(key,recording_id,audio_sha256,text_sha256,request_sha256,pricing_ref,state,held_micro_cny,started_at,pricing_json) VALUES(?,?,?,?,?,?,?,?,?,?)',(key,request['recording_id'],request['audio_sha256'],request['input_sha256'],hashlib.sha256(wire).hexdigest(),cfg['pricing_ref'],'reserved',held,stamp(),pricing_json))
 return key

# --- Typed source adapter for keyboard text commands ------------------------
# The shared stage ledger reuses its legacy generic columns for text commands
# WITHOUT a schema migration or a separate ledger/stage/cap/reset:
#   attempts.recording_id <- 'text-command:' + text_command_id  (NOT a recording)
#   attempts.audio_sha256 <- per-command domain digest           (NOT audio evidence)
#   attempts.text_sha256  <- sha256(text)                        (same as audio path)
# Existing recording reserve()/settle() logic and keys are byte-identical; only
# this adapter chooses domain-separated values, so old keys can never collide.
TEXT_COMMAND_DOMAIN = 'a1:text-command:keyboard:not-audio-evidence'

def text_command_identity(text_command_id, input_sha256):
    """Map a keyboard text command into the shared ledger's generic columns.

    The audio_sha256 column stores a digest derived from a text-command domain
    prefix, NOT a hash of any audio. It is explicitly not audio evidence.
    """
    if type(text_command_id) is not str or not text_command_id or len(text_command_id) > 256:
        raise ModelError('MODEL_BUDGET_INVALID')
    if type(input_sha256) is not str or not re.fullmatch('[a-f0-9]{64}', input_sha256):
        raise ModelError('MODEL_BUDGET_INVALID')
    return {
        'recording_id': 'text-command:' + text_command_id,
        'audio_sha256': hashlib.sha256((TEXT_COMMAND_DOMAIN + ':' + text_command_id).encode()).hexdigest(),
        'input_sha256': input_sha256,
    }

def settle(file,cfg,key,*,usage=None,code=None):
 """Settle one reserved attempt with valid usage or retain the full unknown-outcome charge."""
 with connect(file) as db:
  v=metadata(db,cfg);row=db.execute('SELECT * FROM attempts WHERE key=?',(key,)).fetchone()
  if not row or row['state']!='reserved':raise ModelError('MODEL_ATTEMPT_SETTLEMENT_CONFLICT')
  valid=isinstance(usage,dict) and all(type(usage.get(k)) is int for k in ('prompt_tokens','completion_tokens','total_tokens'))
  valid=valid and 0<usage['prompt_tokens']<=INPUT_BOUND and 0<usage['completion_tokens']<=OUTPUT_CAP and usage['total_tokens']==usage['prompt_tokens']+usage['completion_tokens']
  if valid:
   held=charge(usage['prompt_tokens'],usage['completion_tokens'],row['pricing_json']);state='settled';saved=canonical({k:usage[k] for k in ('prompt_tokens','completion_tokens','total_tokens')})
  else:
   # Unknown usage must not release money that may already have been spent.
   held=charge(INPUT_BOUND,OUTPUT_CAP,row['pricing_json']);state='unknown';saved=None
  db.execute('UPDATE attempts SET state=?,held_micro_cny=?,usage_json=?,finished_at=?,code=? WHERE key=?',(state,held,saved,stamp(),code,key))
 return valid
