"""Native H5 identity adapter used by personal authentication to exchange login codes.
Calls only the fixed app-token and user-identity endpoints with bounded responses.
No directory access or business writes; cached tokens remain bound to configuration."""
import asyncio,time
import httpx
from app.personal_policy import secret

class IdentityError(Exception):"""Report failed native authentication or a mismatched enterprise identity.""";pass

class NativeIdentity:
    """Resolve native authorization codes with a configuration-bound, lock-protected token cache."""
    def __init__(self):
        """Initialize the empty app-token cache and its asynchronous refresh lock."""
        self._token=None;self._expires=0.;self._scope=None;self._lock=asyncio.Lock()

    async def resolve(self,code,cfg,policy):
        """Exchange a native code for a validated enterprise user, refreshing the app token as needed."""
        scope=policy['configuration_sha256']
        async with httpx.AsyncClient(timeout=10,follow_redirects=False,trust_env=False) as client:
            try:
                # Serialize token refreshes; a configuration change invalidates the cached token.
                async with self._lock:
                    if self._scope!=scope or not self._token or time.monotonic()>=self._expires:
                        r=await client.post('https://api.dingtalk.com/v1.0/oauth2/accessToken',json={'appKey':cfg['client_id'],'appSecret':secret(cfg)})
                        if r.status_code!=200 or len(r.content)>65536:raise IdentityError('DINGTALK_AUTH_FAILED')
                        data=r.json()
                        if type(data) is not dict:raise IdentityError('DINGTALK_AUTH_FAILED')
                        token=data.get('accessToken');ttl=data.get('expireIn')
                        if type(token) is not str or not token or len(token)>8192 or type(ttl) is not int or not 60<=ttl<=86400:raise IdentityError('DINGTALK_AUTH_FAILED')
                        # Expire one minute early using a monotonic clock, independent of wall-clock jumps.
                        self._token=token;self._scope=scope;self._expires=time.monotonic()+max(1,ttl-60)
                r=await client.post('https://oapi.dingtalk.com/topapi/v2/user/getuserinfo',params={'access_token':self._token},json={'code':code})
                if r.status_code!=200 or len(r.content)>65536:raise IdentityError('DINGTALK_AUTH_FAILED')
                data=r.json()
                if type(data) is not dict or type(data.get('errcode')) is not int or data['errcode']!=0 or type(data.get('result')) is not dict:raise IdentityError('DINGTALK_AUTH_FAILED')
                result=data['result'];user=result.get('userid')
                if type(user) is not str or not user or len(user)>256 or user.strip()!=user or any(ord(c)<32 for c in user):raise IdentityError('DINGTALK_AUTH_FAILED')
                # The native token/code exchange is scoped to the configured app.
                # Explicit org fields, if supplied, must agree; the operator also
                # verifies the app/corp binding before activating this policy.
                corp=result.get('corpid',result.get('corpId',cfg['organization_id']))
                if corp!=cfg['organization_id']:raise IdentityError('IDENTITY_NOT_ALLOWED')
                return {'organization_id':corp,'user_id':user}
            except (httpx.HTTPError,ValueError,TypeError,KeyError):
                self._token=None;self._expires=0.;raise IdentityError('DINGTALK_AUTH_FAILED') from None
