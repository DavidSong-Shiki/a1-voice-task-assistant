"""Test canonical IP-origin migration with fake private policy and SSO over ASGI.
origin_pilot reuses isolated pilot state under the chosen IP or historical DNS
origin; temporary personal backups exercise same-owner restore without sessions.
HTTPS, host, origin, CSRF and fixed identity checks must survive migration;
no provider calls or in-place production migration occur here.
"""
import copy
from uuid import uuid4
import pytest
import test_personal_pilot as personal_tests
from test_personal_pilot import pilot
from test_leader_console import ok
IP='https://47.242.109.219';OLD='https://vmi3196410.contaboserver.net'

@pytest.fixture
def origin_pilot(request,monkeypatch):
 """Build the pilot fixture under the parameterized canonical origin."""
 origin=getattr(request,'param',IP);monkeypatch.setattr(personal_tests,'ORIGIN',origin)
 value=request.getfixturevalue('pilot');value.test_origin=origin;return value

def client(lab,origin=None,peer='127.0.0.1'):
 """Create an ASGI client with the fixture origin and explicit peer address."""
 return lab.client(base_url=origin or lab.test_origin,peer=peer)

# Return an authenticated owner client for the fixture's chosen origin.
def login(lab):return lab.login(client(lab))[0]

def test_configuration_only_canonical_authorized_ip_or_existing_dns(origin_pilot,tmp_path):
 """Accept canonical public origins and reject noncanonical, private or unsafe origin forms."""
 from app.personal_policy import configuration,PolicyError
 from app.bridge_protocol import publish
 lab=origin_pilot
 accepted=[IP,OLD,'https://47.242.109.218','https://47.242.109.220','https://101.132.195.93']
 rejected=['https://10.0.0.1','https://169.254.1.1','https://0.0.0.0','https://224.0.0.1','https://100.64.0.1','https://127.0.0.1','https://192.168.1.2','http://47.242.109.219','https://47.242.109.219:443','https://47.242.109.219:80','https://47.242.109.219:8443','https://47.242.109.219/','https://47.242.109.219/path','https://47.242.109.219?x=1','https://47.242.109.219#x','https://user@47.242.109.219','https://47.242.109.219.','https://047.242.109.219','https://0x2f.242.109.219','https://47.242.109.0333','https://[::1]']
 for index,origin in enumerate(accepted+rejected):
  cfg={**lab.cfg,'public_origin':origin};p=tmp_path/f'cfg-{index}.json';publish(p,cfg)
  if origin in accepted:assert configuration(p)[0]['public_origin']==origin
  else:
   with pytest.raises(PolicyError,match='AUTH_NOT_CONFIGURED'):configuration(p)

@pytest.mark.parametrize('origin_pilot',[IP,OLD],indirect=True)
def test_full_mock_owner_login_secure_cookies_and_standard_host_port(origin_pilot):
 """Authenticate the fixed owner over IP or DNS with secure cookies and normal HTTPS host handling."""
 lab=origin_pilot;c=login(lab);result=ok(c.get('/api/v1/auth/session'));assert result['user']['id']=='pilot-owner' and result['user']['role']=='leader';assert result['external_writes_enabled'] is False
 # An HTTPS Host header can use port 443 while configured origins must remain canonical.
 assert c.get('/api/v1/auth/session',headers={'Host':lab.test_origin.split('://')[1]+':443'}).status_code==200
 cookie=c.cookies.get('__Host-a1_personal_session');assert cookie and c.cookies.get('__Host-a1_personal_csrf')
 assert ok(c.get('/api/v1/leader/config'))['runtime_mode']=='personal_pilot'
 assert c.post('/api/v1/auth/logout',json={}).status_code==200 and c.get('/api/v1/auth/session').status_code==401

@pytest.mark.parametrize('host',['47.242.109.220','47.242.109.219:8443','47.242.109.219:80','vmi3196410.contaboserver.net','47.242.109.219.attacker.invalid'])
def test_wrong_host_rejected_even_with_owner_cookie_and_correct_origin(origin_pilot,host):
 """Reject foreign host headers despite valid owner authentication."""
 c=login(origin_pilot);r=c.get('/api/v1/auth/session',headers={'Host':host});assert r.status_code==403 and r.json()['error']['code']=='HOST_REJECTED'

@pytest.mark.parametrize('origin',[OLD,'http://47.242.109.219','https://47.242.109.220','https://47.242.109.219:443','https://47.242.109.219:8443','null'])
def test_foreign_origin_rejected_before_business_write(origin_pilot,origin):
 """Reject mismatched origins before creating recording metadata."""
 c=login(origin_pilot);r=c.post('/api/v1/leader/recordings',json={'idempotency_key':uuid4().hex,'title':'synthetic','filename':'x.wav','mime_type':'audio/wav'},headers={'Origin':origin});assert r.status_code==403 and r.json()['error']['code']=='ORIGIN_REJECTED';assert ok(c.get('/api/v1/leader/recordings'))['items']==[]

@pytest.mark.parametrize('peer',['127.0.0.1','203.0.113.22'])
def test_http_not_https_and_untrusted_forwarded_proto_rejected(origin_pilot,peer):
 """Require HTTPS and reject spoofed forwarding headers from untrusted peers."""
 c=client(origin_pilot,origin='http://47.242.109.219',peer=peer);headers={'X-Forwarded-Proto':'https'} if peer!='127.0.0.1' else {}
 r=c.get('/api/v1/auth/config',headers=headers);assert r.status_code==403 and r.json()['error']['code']=='HTTPS_REQUIRED'

@pytest.mark.parametrize('identity',[{'organization_id':'TEST-FIXED-CORP','user_id':'OTHER-USER'},{'organization_id':'OTHER-CORP','user_id':'TEST-ONLY-OWNER-UID'}])
def test_ip_does_not_relax_fixed_owner_or_org(origin_pilot,identity):
 """Reject SSO identities outside the configured owner and organization on the IP origin."""
 lab=origin_pilot;lab.identity=identity;c,cfg=lab.bootstrap(client(lab));r=c.post('/api/v1/auth/dingtalk',json={'code':'synthetic-'+uuid4().hex,'login_nonce':cfg['login_nonce']});assert r.status_code==403 and r.json()['error']['code']=='IDENTITY_NOT_ALLOWED';assert c.get('/api/v1/auth/session').status_code==401

def test_csrf_and_no_demo_or_identity_header_fallback(origin_pilot):
 """Reject wrong CSRF and prevent trial cookies or identity headers from authenticating."""
 lab=origin_pilot;c=login(lab);r=c.post('/api/v1/auth/logout',json={},headers={'X-CSRF-Token':'wrong'});assert r.status_code==403 and r.json()['error']['code']=='CSRF_REQUIRED'
 naked=client(lab);naked.cookies.update(lab.trial_cookies);naked.headers.update({'X-User-Id':'pilot-owner','X-Role':'leader','X-Org-Id':lab.cfg['organization_id']});assert naked.get('/api/v1/auth/session').status_code==401
 assert naked.post('/api/v1/demo-mvp/session',json={'role':'leader'}).status_code==404
 assert naked.get('/api/v1/trial/accounts').status_code==404

@pytest.mark.parametrize('origin_pilot',[OLD],indirect=True)
def test_same_owner_backup_restores_to_ip_in_fresh_state_without_sessions(origin_pilot,tmp_path):
 """Restore business data under a same-owner IP profile without sessions or changing source state."""
 import json,sqlite3,subprocess,sys
 from pathlib import Path
 from app.personal_backup import backup_personal,restore_personal,validate_personal_state
 from app.bridge_protocol import publish
 from app.personal_policy import scope_hash,configuration
 lab=origin_pilot;assert lab.cfg['public_origin']==OLD;c=login(lab);body={'idempotency_key':uuid4().hex,'title':'synthetic migration only','filename':'migration.wav','mime_type':'audio/wav'};record=ok(c.post('/api/v1/leader/recordings',json=body))
 # Same fixed identity, separate canonical IP config; no secret printed or exported.
 # Owner scope follows identity rather than origin, enabling same-owner restore to a new address.
 new_cfg={**lab.cfg,'public_origin':IP};new_path=tmp_path/'private-ip.json';publish(new_path,new_cfg);assert scope_hash(configuration(new_path)[0])==scope_hash(lab.cfg)
 backup=tmp_path/'business-backup';backup_personal(lab.state,backup,private_config=lab.private_config);restored=tmp_path/'restored-ip-state';restore_personal(backup,restored,private_config=new_path)
 root=Path(__file__).resolve().parents[1]
 result=subprocess.run([sys.executable,str(root/'src/app/personal_admin.py'),'prepare','--state-dir',str(restored),'--private-config',str(new_path)],capture_output=True,text=True,timeout=15);assert result.returncode==0,result.stdout+result.stderr;prepared=json.loads(result.stdout);assert prepared['identity_online_verified'] is False and prepared['external_business_writes'] is False
 validate_personal_state(restored,private_config=new_path)
 with sqlite3.connect(restored/'data/trial.sqlite3') as db:
  assert db.execute("select id from records where kind='leader_recording'").fetchall()==[(record['id'],)]
  assert db.execute("select count(*) from records where kind in ('personal_session','personal_login_challenge','personal_auth_code')").fetchone()[0]==0
 # Source instance and private profile remain intact; no in-place migration/reset.
 assert ok(c.get('/api/v1/leader/recordings'))['items'][0]['id']==record['id']
