"""Read only the verified owner's authorized DingTalk member profile.
Employee API profile requests use this cached provider; no arbitrary user ID is accepted.
Validate returned identity and avatar hosts before exposing profile fields.
"""
import asyncio,time
from urllib.parse import urlsplit
import httpx
from app.models import now

# Return a trimmed bounded display value without control characters, or None.
def display(value):return value.strip() if type(value) is str and 0<len(value.strip())<=100 and not any(ord(c)<32 for c in value) else None
def avatar(value):
 """Allow only credential-free HTTPS avatar URLs on approved DingTalk/CDN domains."""
 if type(value) is not str or len(value)>2048:return None
 try:
  p=urlsplit(value);host=p.hostname or ''
  return value if p.scheme=='https' and not p.username and not p.password and not p.port and any(host==d or host.endswith('.'+d) for d in ('dingtalk.com','alicdn.com','dingcdn.com')) else None
 except ValueError:return None

class OwnerProfile:
 """Cache the authorized owner's validated profile with bounded failure fallbacks."""
 # Initialize the injected HTTP transport, profile cache and asynchronous refresh lock.
 def __init__(self,*,transport=None):self.transport=transport;self.cache={};self.lock=asyncio.Lock()
 async def get(self,cfg,ctl,*,fallback):
  """Fetch or reuse a policy-bound owner profile and return a safe fallback on failure."""
  key=(cfg['organization_id'],cfg['owner_user_id'],ctl['generation'],ctl['configuration_sha256'])
  # Coalesce concurrent refreshes and bind cached data to the current authorization.
  async with self.lock:
   cached=self.cache.get(key)
   if cached and cached[0]>time.monotonic():return dict(cached[1],display_name=cached[1].get('display_name') or fallback)
   result={'nickname':None,'display_name':fallback,'avatar_url':None,'source':'unavailable','synced_at':None,'fallback_reason':'PROFILE_UNAVAILABLE'}
   try:
    # Tests inject a MockTransport for both token and owner detail reads.
    async with httpx.AsyncClient(timeout=8,trust_env=False,follow_redirects=False,transport=self.transport or httpx.AsyncHTTPTransport(retries=0)) as client:
     from app.personal_policy import secret
     response=await client.post('https://api.dingtalk.com/v1.0/oauth2/accessToken',json={'appKey':cfg['client_id'],'appSecret':secret(cfg)})
     if response.status_code!=200 or len(response.content)>65536:raise ValueError()
     token_data=response.json()
     if type(token_data) is not dict:raise ValueError()
     token=token_data.get('accessToken')
     if type(token) is not str or not 0<len(token)<=8192:raise ValueError()
     response=await client.post('https://oapi.dingtalk.com/topapi/v2/user/get',params={'access_token':token},json={'userid':cfg['owner_user_id'],'language':'zh_CN'})
     if response.status_code!=200 or len(response.content)>131072:raise ValueError()
     data=response.json()
     if type(data) is not dict or type(data.get('errcode')) is not int or data.get('errcode')!=0 or type(data.get('result')) is not dict or data['result'].get('userid')!=cfg['owner_user_id']:raise ValueError()
     value=data['result'];nick=display(value.get('nick'));name=display(value.get('name'));photo=avatar(value.get('avatar'))
     if nick or name or photo:result={'nickname':nick,'display_name':nick or name or fallback,'avatar_url':photo,'source':'dingtalk_member_profile','synced_at':now(),'fallback_reason':None if nick and photo else 'PROFILE_FIELDS_PARTIAL'}
   except (httpx.HTTPError,ValueError,TypeError,KeyError):pass
   # Cache failures briefly so transient provider errors do not persist like successes.
   self.cache={key:(time.monotonic()+(300 if result['synced_at'] else 30),dict(result))}
   return result
