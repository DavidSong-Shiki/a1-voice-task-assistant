"""Analyze owner-bound transcripts and keyboard text for the recording workflow.
Audio and directory records stay on the host; requests include text and directory names.
Use approved endpoints/models with no redirects, proxies, tools or transport retries.
The stage ledger reserves before I/O independently of business transaction rollback.
"""
from app import platform_fs as pfs
import asyncio,hashlib,json,re,stat
from datetime import datetime,timedelta,timezone
from pathlib import Path
import httpx
from app.voice_model import LIVE_MODEL,ModelError,request_payload,validate
from app.live_enable_checkpoint import fingerprint
from app.personal_policy import private_bytes,decode,scope_hash
from app import live_model_budget as budget
from app import model_settings, model_catalog
STAGE='a1-live-real-transcript-20261028'
KEYS={'version','enabled','mode','stage_id','authorization_ref','account_ref','owner_scope_sha256','authorized_after','pricing_verified_at','pricing_valid_until','pricing_ref','asr_socket','api_key_file','budget_state_dir'}

def directory_context(db,user,anchor):
 """Build fresh-directory name hints and a Shanghai-local time anchor for the text prompt."""
 from app.enterprise_directory import current
 try:
  _,_,_,snapshot=current(db)
  employees=snapshot['payload']['employees']
  names=sorted({p['name'].strip() for p in employees.values() if p.get('availability')=='present' and p.get('name','').strip()})
 except Exception:raise ModelError('DIRECTORY_REVIEW_REQUIRED') from None
 at=anchor if isinstance(anchor,datetime) else datetime.fromisoformat(anchor)
 if at.tzinfo is None:at=at.replace(tzinfo=timezone.utc)
 # Calendar-language parsing uses the Shanghai date rather than the host's local timezone.
 at=at.astimezone(timezone(timedelta(hours=8)))
 return {'recorded_at':at.strftime('%Y-%m-%d')+' 周'+'一二三四五六日'[at.weekday()]+at.strftime(' %H:%M'),'speaker_role':'负责人' if user.get('role')!='member' else '成员','directory_names':names}

def aware(value):
 """Parse an explicitly timezone-aware profile timestamp or raise a profile error."""
 try:
  d=datetime.fromisoformat(value)
  if d.tzinfo is None:raise ValueError()
  return d
 except (ValueError,TypeError):raise ModelError('LIVE_PROFILE_INVALID') from None

def read_config(file,state):
 """Validate the private live profile, separated paths and pricing authorization window."""
 p=Path(file);state=Path(state)
 if not p.is_absolute() or p.is_relative_to(state):raise ModelError('LIVE_PROFILE_INVALID')
 try:raw=private_bytes(p);cfg=decode(raw)
 except Exception:raise ModelError('LIVE_PROFILE_INVALID') from None
 if type(cfg) is not dict or set(cfg) not in (KEYS,KEYS|{'pricing_long_term'}) or type(cfg['version']) is not int or cfg['version']!=2 or cfg['enabled'] is not True or cfg['mode']!='live_deepseek_transcript' or cfg['stage_id']!=STAGE or cfg['asr_socket']!='/run/asr/service.sock':raise ModelError('LIVE_PROFILE_INVALID')
 for k in ('authorization_ref','account_ref','pricing_ref'):
  if type(cfg[k]) is not str or not re.fullmatch('[A-Za-z0-9_.:-]{1,160}',cfg[k]):raise ModelError('LIVE_PROFILE_INVALID')
 if type(cfg['owner_scope_sha256']) is not str or not re.fullmatch('[a-f0-9]{64}',cfg['owner_scope_sha256']):raise ModelError('LIVE_PROFILE_INVALID')
 ledger_state=Path(cfg['budget_state_dir'])
 if not ledger_state.is_absolute() or ledger_state.is_relative_to(state) or any(p.is_symlink() for p in (ledger_state,*ledger_state.parents)):raise ModelError('LIVE_PROFILE_INVALID')
 key=Path(cfg['api_key_file'])
 if not key.is_absolute() or key.is_relative_to(state) or any(p.is_symlink() for p in (key,*key.parents)):raise ModelError('LIVE_PROFILE_INVALID')
 start=aware(cfg['authorized_after']);quoted=aware(cfg['pricing_verified_at'])
 if 'pricing_long_term' in cfg:
  terms=cfg['pricing_long_term']
  expected={'model':LIVE_MODEL,'currency':'CNY','input_per_million':budget.INPUT_RATE,'output_per_million':budget.OUTPUT_RATE}
  if cfg['pricing_valid_until'] is not None or type(terms) is not dict or set(terms)!=set(expected):
   raise ModelError('LIVE_PROFILE_INVALID')
  if any(type(terms[field]) is not type(value) or terms[field]!=value for field,value in expected.items()):
   raise ModelError('MODEL_PRICING_TERMS_REQUIRE_REVIEW')
 else:
  until=aware(cfg['pricing_valid_until'])
  if not quoted<until<=quoted+timedelta(hours=6):raise ModelError('LIVE_PROFILE_INVALID')
 at=datetime.now(timezone.utc)
 if start>at or quoted>at:raise ModelError('LIVE_PROFILE_TIME_IN_FUTURE')
 return cfg,hashlib.sha256(raw).hexdigest()

class LiveAnalyzer:
 """Run policy-bound text analysis with durable budget claims and validated provider output."""
 evidence_kind='live_model_transcript'
 def __init__(self,file,state,*,transport=None):
  """Load the private profile and retain its identity, ledger location and optional transport."""
  self.file=Path(file);self.state=Path(state);self.cfg,self.raw_sha=read_config(file,state);self.sha=fingerprint(self.cfg);self.budget_state=Path(self.cfg['budget_state_dir']);self.transport=transport;self.enable_checkpoint_sha=None
 def activation_after(self):
  """Return the effective enable boundary and reject checkpoint changes until restart."""
  from app.live_enable_checkpoint import read
  floor,sha=read(self.cfg)
  if self.enable_checkpoint_sha is not None and sha!=self.enable_checkpoint_sha:raise ModelError('LIVE_ENABLE_CHECKPOINT_CHANGED_RESTART_REQUIRED')
  self.enable_checkpoint_sha=sha
  return max(aware(self.cfg['authorized_after']),floor)
 def policy_check(self):
  """Reload the profile and require unchanged bytes, active pricing and enable checkpoint."""
  cfg,sha=read_config(self.file,self.state)
  if sha!=self.raw_sha:raise ModelError('LIVE_PROFILE_CHANGED_RESTART_REQUIRED')
  at=datetime.now(timezone.utc)
  if at<aware(cfg['authorized_after']):raise ModelError('LIVE_PROFILE_NOT_YET_ACTIVE')
  if at<aware(cfg['pricing_verified_at']) or (cfg['pricing_valid_until'] is not None and at>=aware(cfg['pricing_valid_until'])):raise ModelError('MODEL_PRICING_CONFIRMATION_EXPIRED')
  self.activation_after()
  return cfg
 def status(self):
  """Project live readiness from current settings/key validation and ledger status."""
  try:
   self.policy_check()
   settings=model_settings.load()
   if settings is not None:
    if not model_settings.valid_key(next(entry['key'] for entry in settings['keys'] if entry['id']==settings['active']['key_id'])):raise ModelError('MODEL_KEY_NOT_CONFIGURED')
   else:
    try:
     info=Path(self.cfg['api_key_file']).stat()
     if not stat.S_ISREG(info.st_mode) or not pfs.private_mode(info.st_mode):raise ValueError()
    except Exception:raise ModelError('MODEL_KEY_NOT_CONFIGURED') from None
   s=budget.summary(budget.path(self.budget_state),self.cfg)
   code=s['stop_code'] if s['stop_code']!='MODEL_BUDGET_UNKNOWN_REQUIRES_REVIEW' else None
   return {**s,'live_model_requests_enabled':code is None,'code':code,'currency':'CNY','scope':'this_application_current_stage','pricing_valid_until':self.cfg['pricing_valid_until'],'pricing_mode':'long_term' if 'pricing_long_term' in self.cfg else 'finite'}
  except ModelError as error:return {'live_model_requests_enabled':False,'code':str(error),'currency':'CNY','cap_micro_cny':budget.CAP,'scope':'this_application_current_stage'}
 def preflight(self,row,user,db):
  """Require current actor grants, a new owned recording and a matching real directory."""
  from app import demo_mvp as m
  from app.service import unpack
  from app.enterprise_directory import current,version_guard
  from app.personal_auth import policy
  from app.directory_provider import DirectoryError
  cfg=self.policy_check();personal,ctl=policy()
  if scope_hash(personal)!=cfg['owner_scope_sha256']:raise ModelError('LIVE_OWNER_SCOPE_MISMATCH')
  if user.get('role')=='member' and user.get('access_scope')=='member' and user.get('member_id')==user['id']:
   from app.personal_auth import directory_member,member_login_allowed
   if not directory_member(db,personal,user['id']) or not member_login_allowed(db,user['id']):raise ModelError('LIVE_MEMBER_SCOPE_MISMATCH')
  elif user['id']!='pilot-owner':
   from app.delegate_grant import active
   guard=db.info.get('delegate_grant_guard')
   if not user.get('access_scope') or not guard or guard[0]!=user['id'] or not active(db,personal,*guard):
    raise ModelError('LIVE_DELEGATE_SCOPE_MISMATCH')
  if aware(row.created_at)<self.activation_after():raise ModelError('LIVE_NEW_RECORDING_REQUIRED')
  value=unpack(row)
  if value.get('deleted'):raise ModelError('RECORDING_DELETED')
  if value.get('created_by',{}).get('id')!=user['id']:raise ModelError('LIVE_OWNER_SCOPE_MISMATCH')
  try:
   _,_,cv,snapshot=current(db)
   if snapshot['synthetic']:raise ModelError('LIVE_REAL_DIRECTORY_REQUIRED')
   context=value.get('directory_context')
   if not context:raise ModelError('DIRECTORY_REVIEW_REQUIRED')
   version_guard(cv,snapshot,**context)
  except DirectoryError as error:raise ModelError(str(error)) from None
  s=self.status()
  if not s['live_model_requests_enabled']:raise ModelError(s['code'])
  return {'live_stage_id':cfg['stage_id'],'live_profile_sha256':self.sha}
 def preflight_text(self,row,user,db,entered_at):
  """Text-command preflight: same live policy/directory/budget gates as voice,
  anchored on the keyboard command's bounded entered_at instead of audio time."""
  from app import demo_mvp as m
  from app.service import unpack
  from app.enterprise_directory import current,version_guard
  from app.personal_auth import policy
  from app.directory_provider import DirectoryError
  cfg=self.policy_check();personal,ctl=policy()
  if scope_hash(personal)!=cfg['owner_scope_sha256']:raise ModelError('LIVE_OWNER_SCOPE_MISMATCH')
  if user.get('role')=='member' and user.get('access_scope')=='member' and user.get('member_id')==user['id']:
   from app.personal_auth import directory_member,member_login_allowed
   if not directory_member(db,personal,user['id']) or not member_login_allowed(db,user['id']):raise ModelError('LIVE_MEMBER_SCOPE_MISMATCH')
  elif user['id']!='pilot-owner':
   from app.delegate_grant import active
   guard=db.info.get('delegate_grant_guard')
   if not user.get('access_scope') or not guard or guard[0]!=user['id'] or not active(db,personal,*guard):
    raise ModelError('LIVE_DELEGATE_SCOPE_MISMATCH')
  if aware(entered_at)<self.activation_after():raise ModelError('LIVE_NEW_RECORDING_REQUIRED')
  value=unpack(row)
  if value.get('deleted'):raise ModelError('RECORDING_DELETED')
  if value.get('created_by',{}).get('id')!=user['id']:raise ModelError('LIVE_OWNER_SCOPE_MISMATCH')
  try:
   _,_,cv,snapshot=current(db)
   if snapshot['synthetic']:raise ModelError('LIVE_REAL_DIRECTORY_REQUIRED')
   context=value.get('directory_context')
   if not context:raise ModelError('DIRECTORY_REVIEW_REQUIRED')
   version_guard(cv,snapshot,**context)
  except DirectoryError as error:raise ModelError(str(error)) from None
  s=self.status()
  if not s['live_model_requests_enabled']:raise ModelError(s['code'])
  return {'live_stage_id':cfg['stage_id'],'live_profile_sha256':self.sha}
 async def analyze_text(self,request):
  """Guarded keyboard-text analyzer. Reuses the same live transport, model,
  policy and budget ledger as voice, but never requires audio or ASR."""
  from app.models import Record,Session
  from app import demo_mvp as m
  from app.personal_auth import policy,user as owner,delegate_user
  from app.delegate_grant import active
  from app.recording_workflow import assert_authorization,bind_delegated_workflow
  from app.service import unpack
  if type(request) is not dict or set(request)!={'text','input_sha256','text_command_id'} or hashlib.sha256(request['text'].encode()).hexdigest()!=request['input_sha256']:raise ModelError('LIVE_CHECKPOINT_MISMATCH')
  request_payload(request['text'],max_tokens=budget.OUTPUT_CAP)
  snap=model_settings.snapshot(self.cfg['api_key_file']);key=snap['key']
  if not re.fullmatch('[!-~]{8,512}',key):raise ModelError('MODEL_KEY_NOT_CONFIGURED')
  with Session() as db:
   personal,_=policy()
   row=db.get(Record,request['text_command_id'])
   if row is None or row.organization_id!=m.ORG or row.kind!='text_command':raise ModelError('LIVE_CHECKPOINT_MISMATCH')
   value=unpack(row);flow=value.get('workflow',{});creator=value.get('created_by',{}).get('id')
   user=owner(personal)
   if flow.get('member_live_authorized') is True and flow.get('member_actor_id')==creator:
    from app.personal_auth import directory_member,member_login_allowed,member_user
    employee=directory_member(db,personal,creator)
    if not employee or not member_login_allowed(db,creator):raise ModelError('LIVE_MEMBER_SCOPE_MISMATCH')
    user=member_user(personal,employee)
   elif creator!=user['id']:
    revision=flow.get('delegate_grant_version')
    if (flow.get('delegate_live_text_authorized') is not True or flow.get('delegate_actor_id')!=creator
        or type(revision) is not int or not flow.get('authorization_configuration_sha256')):
     raise ModelError('LIVE_DELEGATE_CHECKPOINT_REQUIRED')
    grant=active(db,personal,creator,revision)
    if not grant:raise ModelError('LIVE_DELEGATE_SCOPE_MISMATCH')
    user=delegate_user(personal,creator,*grant)
   m._get(db,row.id,'text_command',user,creator_only=True)
   bind_delegated_workflow(db,flow,user)
   self.preflight_text(row,user,db,value['entered_at']);assert_authorization(flow)
   if flow.get('live_stage_id')!=self.cfg['stage_id'] or flow.get('live_profile_sha256')!=self.sha or flow.get('model_result') or flow.get('model_claim',{}).get('attempts')!=1 or value.get('text')!=request['text'] or value.get('text_sha256')!=request['input_sha256']:raise ModelError('LIVE_CHECKPOINT_MISMATCH')
   _,wire,_=request_payload(request['text'],model=snap['model'],provider=snap['provider'],max_tokens=budget.OUTPUT_CAP,context=directory_context(db,user,value['entered_at']))
   payload=json.loads(wire);payload['user_id']='a1-'+self.cfg['owner_scope_sha256'];wire=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()
  budget_request=budget.text_command_identity(request['text_command_id'],request['input_sha256'])
  # Commit the reservation before network I/O; business rollback cannot erase a provider attempt.
  claim=budget.reserve(budget.path(self.budget_state),self.cfg,budget_request,wire,pricing=None if snap['provider']=='deepseek' else {'provider':snap['provider'],'model':snap['model'],'in_cents':snap['price_in'],'out_cents':snap['price_out']});settled=False;usage=None
  try:
   async with httpx.AsyncClient(timeout=45,follow_redirects=False,trust_env=False,transport=self.transport or httpx.AsyncHTTPTransport(retries=0)) as client:
    async with client.stream('POST',snap['url'],headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'},content=wire) as r:
     if r.status_code!=200:raise ModelError('MODEL_PROVIDER_RESULT_UNKNOWN')
     raw=b''
     async for chunk in r.aiter_bytes():
      raw+=chunk
      if len(raw)>262144:raise ModelError('MODEL_RESPONSE_TOO_LARGE')
   data=decode(raw)
   if not isinstance(data,dict) or not model_catalog.response_model_ok(snap['provider'],snap['model'],data.get('model')):raise ModelError('MODEL_PROVIDER_REVISION_UNKNOWN')
   usage=data.get('usage');valid=budget.settle(budget.path(self.budget_state),self.cfg,claim,usage=usage);settled=True
   if not valid:raise ModelError('MODEL_USAGE_OUT_OF_BOUNDS')
   choice=data['choices'][0]
   if choice.get('finish_reason')!='stop':raise ModelError('MODEL_OUTPUT_INCOMPLETE')
   if choice['message'].get('tool_calls') or choice['message'].get('reasoning_content'):raise ModelError('MODEL_UNEXPECTED_REASONING_OR_TOOL')
   plan=validate(choice['message']['content'],request['text'])
   return {'plan':plan.model_dump(),'evidence_kind':'live_model_transcript','model_execution':'live_deepseek_transcript','response_model':data['model'],'provider':snap['provider'],'requested_model':snap['model'],'settings_version':snap['settings_version'],'live_model_request':True,'budget_claim_id':claim,'usage':{k:usage[k] for k in ('prompt_tokens','completion_tokens','total_tokens')}}
  except BaseException as error:
   # Missing usage, including cancellation, keeps the conservative full reservation.
   if not settled:
    budget.settle(budget.path(self.budget_state),self.cfg,claim,usage=None,code='MODEL_PROVIDER_RESULT_UNKNOWN')
   if isinstance(error,asyncio.CancelledError):raise
   if isinstance(error,ModelError):raise
   raise ModelError('MODEL_PROVIDER_RESULT_UNKNOWN') from None
 async def __call__(self,request):
  """Validate the saved ASR checkpoint, claim ledger budget and analyze its transcript once."""
  from app.models import Record,Session
  from app import demo_mvp as m
  from app.personal_auth import policy,user as owner,delegate_user
  from app.delegate_grant import active
  from app.recording_workflow import assert_authorization,bind_delegated_workflow
  from app.service import unpack
  if type(request) is not dict or set(request)!={'text','input_sha256','recording_id','audio_sha256'} or hashlib.sha256(request['text'].encode()).hexdigest()!=request['input_sha256']:raise ModelError('LIVE_CHECKPOINT_MISMATCH')
  request_payload(request['text'],max_tokens=budget.OUTPUT_CAP)
  snap=model_settings.snapshot(self.cfg['api_key_file']);key=snap['key']
  if not re.fullmatch('[!-~]{8,512}',key):raise ModelError('MODEL_KEY_NOT_CONFIGURED')
  with Session() as db:
   personal,_=policy()
   row=db.get(Record,request['recording_id'])
   if row is None or row.organization_id!=m.ORG or row.kind!='leader_recording':raise ModelError('LIVE_CHECKPOINT_MISMATCH')
   value=unpack(row);flow=value.get('workflow',{});creator=value.get('created_by',{}).get('id')
   user=owner(personal)
   if flow.get('member_live_authorized') is True and flow.get('member_actor_id')==creator:
    from app.personal_auth import directory_member,member_login_allowed,member_user
    employee=directory_member(db,personal,creator)
    if not employee or not member_login_allowed(db,creator):raise ModelError('LIVE_MEMBER_SCOPE_MISMATCH')
    user=member_user(personal,employee)
   elif creator!=user['id']:
    revision=flow.get('delegate_grant_version')
    if (flow.get('delegate_live_text_authorized') is not True or flow.get('delegate_actor_id')!=creator
        or type(revision) is not int or not flow.get('authorization_configuration_sha256')):
     raise ModelError('LIVE_DELEGATE_CHECKPOINT_REQUIRED')
    grant=active(db,personal,creator,revision)
    if not grant:raise ModelError('LIVE_DELEGATE_SCOPE_MISMATCH')
    user=delegate_user(personal,creator,*grant)
   m._get(db,row.id,'leader_recording',user,creator_only=True)
   bind_delegated_workflow(db,flow,user)
   self.preflight(row,user,db);assert_authorization(flow)
   saved=flow.get('asr_result',{})
   if flow.get('live_stage_id')!=self.cfg['stage_id'] or flow.get('live_profile_sha256')!=self.sha or flow.get('model_result') or (flow.get('model_claim',{}).get('attempts') not in (1,2) or flow.get('model_claim',{}).get('attempts')==2 and flow.get('retry',{}).get('count')!=1) or value.get('sha256')!=request['audio_sha256'] or saved.get('audio_sha256')!=request['audio_sha256'] or saved.get('text')!=request['text'] or saved.get('evidence_kind')!='local_asr' or saved.get('completeness')!='full':raise ModelError('LIVE_CHECKPOINT_MISMATCH')
   _,wire,_=request_payload(request['text'],model=snap['model'],provider=snap['provider'],max_tokens=budget.OUTPUT_CAP,context=directory_context(db,user,row.created_at))
   payload=json.loads(wire);payload['user_id']='a1-'+self.cfg['owner_scope_sha256'];wire=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()
  budget_request=dict(request)
  # The authorized retry has its own ledger identity; transport retries stay disabled.
  if flow['model_claim']['attempts']==2:budget_request['recording_id']+=':retry1'
  # Commit the reservation before network I/O; business rollback cannot erase a provider attempt.
  claim=budget.reserve(budget.path(self.budget_state),self.cfg,budget_request,wire,pricing=None if snap['provider']=='deepseek' else {'provider':snap['provider'],'model':snap['model'],'in_cents':snap['price_in'],'out_cents':snap['price_out']});settled=False;usage=None
  try:
   async with httpx.AsyncClient(timeout=45,follow_redirects=False,trust_env=False,transport=self.transport or httpx.AsyncHTTPTransport(retries=0)) as client:
    async with client.stream('POST',snap['url'],headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'},content=wire) as r:
     if r.status_code!=200:raise ModelError('MODEL_PROVIDER_RESULT_UNKNOWN')
     raw=b''
     async for chunk in r.aiter_bytes():
      raw+=chunk
      if len(raw)>262144:raise ModelError('MODEL_RESPONSE_TOO_LARGE')
   data=decode(raw)
   if not isinstance(data,dict) or not model_catalog.response_model_ok(snap['provider'],snap['model'],data.get('model')):raise ModelError('MODEL_PROVIDER_REVISION_UNKNOWN')
   usage=data.get('usage');valid=budget.settle(budget.path(self.budget_state),self.cfg,claim,usage=usage);settled=True
   if not valid:raise ModelError('MODEL_USAGE_OUT_OF_BOUNDS')
   choice=data['choices'][0]
   if choice.get('finish_reason')!='stop':raise ModelError('MODEL_OUTPUT_INCOMPLETE')
   if choice['message'].get('tool_calls') or choice['message'].get('reasoning_content'):raise ModelError('MODEL_UNEXPECTED_REASONING_OR_TOOL')
   plan=validate(choice['message']['content'],request['text'])
   return {'plan':plan.model_dump(),'evidence_kind':'live_model_transcript','model_execution':'live_deepseek_transcript','response_model':data['model'],'provider':snap['provider'],'requested_model':snap['model'],'settings_version':snap['settings_version'],'live_model_request':True,'budget_claim_id':claim,'usage':{k:usage[k] for k in ('prompt_tokens','completion_tokens','total_tokens')}}
  except BaseException as error:
   # Missing usage, including cancellation, keeps the conservative full reservation.
   if not settled:
    budget.settle(budget.path(self.budget_state),self.cfg,claim,usage=None,code='MODEL_PROVIDER_RESULT_UNKNOWN')
   if isinstance(error,asyncio.CancelledError):raise
   if isinstance(error,ModelError):raise
   raise ModelError('MODEL_PROVIDER_RESULT_UNKNOWN') from None
