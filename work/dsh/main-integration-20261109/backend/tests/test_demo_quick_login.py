"""Check the explicitly enabled local-only demo entry in fresh processes and state.
Temporary trial state, generated accounts and embedded ASGI scenarios cover
whitelists, session rotation, revocation, rate limits and private configuration.
Options must expose no credentials, and disabling access must not revive old sessions."""
import os
import pytest
import textwrap
from test_auth_independent_platform import prepare_state,invoke,SETUP

# Embedded functions run only in isolated children; keep their fixture strings unchanged.
HELPER='''
OPTIONS='/api/v1/trial/auth/demo-options';QUICK='/api/v1/trial/auth/demo-login'
def demo_config(enabled=True,subjects=('leader','employee-a')):
 args=[sys.executable,'src/app/account_cli.py','demo-login-enable' if enabled else 'demo-login-disable','--state-dir',str(root)]
 if enabled:args+=['--subjects',*subjects]
 result=subprocess.run(args,capture_output=True,text=True)
 assert result.returncode==0,'offline demo configuration rejected'
 return result
async def options(c):
 r=await c.get(OPTIONS);assert r.status_code==200;return r.json()['options']
'''
def run(tmp_path,body):
 """Run an embedded demo scenario in fresh state and require its completion marker."""
 root=prepare_state(tmp_path)
 result=invoke(['-c',SETUP.replace('__STATE__',repr(str(root)))+'\n'+HELPER+'\nasync def test():\n'+textwrap.indent(textwrap.dedent(body),' ')+'\nasyncio.run(test())\nprint("SCENARIO_EXECUTED")\n'])
 assert 'SCENARIO_EXECUTED' in result

@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_default_off_password_preserved(tmp_path):
 """Keep demo routes disabled by default while preserving password login."""
 run(tmp_path,'''
 c=await client();assert (await c.get(OPTIONS)).status_code==404
 assert (await c.post(QUICK,json={'option_id':'not-a-person-00000'})).status_code==404
 config=(await c.get(P+'/config')).json();assert config['capabilities'].get('demo_quick_login',False) is False
 c=await client('leader');assert (await c.get(P+'/session')).json()['user']['role']=='leader'
 ''')

@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_explicit_whitelist_public_projection_and_real_session(tmp_path):
 """Expose only public whitelisted options and issue a real restricted session."""
 run(tmp_path,'''
 demo_config();c=await client();items=await options(c);assert len(items)==2
 for item in items:assert set(item)=={'option_id','name','department','role'}
 encoded=json.dumps(items)
 assert 'password' not in encoded and 'username' not in encoded
 assert all(v['password'] not in encoded and v['username'] not in encoded for v in accounts.values())
 employee=next(x for x in items if x['role']=='employee');assert employee['department']=='安装部'
 r=await c.post(QUICK,json={'option_id':employee['option_id']});assert r.status_code==200
 c.headers['X-CSRF-Token']=r.json()['csrf_token'];assert (await c.get(P+'/session')).json()['user']['id']=='employee-a'
 assert 'HttpOnly' in r.headers.get_list('set-cookie')[0] and 'SameSite=strict' in r.headers.get_list('set-cookie')[0]
 assert (await c.post(P+'/inputs',json={'text':'x','entered_at':'2026-10-26T12:00:00+08:00','source_id':'x','idempotency_key':'invalid-worker-0001'})).status_code==403
 ''')

@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_no_arbitrary_subject_role_or_account_uuid(tmp_path):
 """Reject arbitrary identities, roles, account row IDs and untrusted origins."""
 run(tmp_path,'''
 demo_config();c=await client();items=await options(c)
 assert (await c.post(QUICK,json={'option_id':'employee-a','role':'leader'})).status_code==422
 assert (await c.post(QUICK,json={'userId':'leader'})).status_code==422
 assert (await c.post(QUICK,json={'option_id':'not-in-list-123456'})).status_code==401
 assert (await c.post(QUICK,json={'option_id':'人物'*12})).status_code==422
 from app.models import Session,Record
 from sqlalchemy import select
 with Session() as db:row=db.scalar(select(Record).where(Record.kind=='trial_account'))
 assert (await c.post(QUICK,json={'option_id':row.id})).status_code==401
 assert (await c.post(QUICK,json={'option_id':items[0]['option_id']},headers={'Origin':'https://evil.invalid'})).status_code==403
 ''')

@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_rotation_logout_and_session_csrf(tmp_path):
 """Rotate sessions on demo login and enforce CSRF and logout revocation."""
 run(tmp_path,'''
 demo_config();c=await client('employee-a');old=c.cookies.get('a1_trial_session');items=await options(c);leader=next(x for x in items if x['role']=='leader')
 r=await c.post(QUICK,json={'option_id':leader['option_id']});assert r.status_code==200;c.headers['X-CSRF-Token']=r.json()['csrf_token']
 assert (await c.get(P+'/session')).json()['user']['role']=='leader'
 stale=await client();stale.cookies.set('a1_trial_session',old);assert (await stale.get(P+'/session')).status_code==401
 assert (await c.post('/api/v1/trial/auth/logout',json={},headers={'X-CSRF-Token':'wrong'})).status_code==403
 token=c.cookies.get('a1_trial_session');assert (await c.post('/api/v1/trial/auth/logout',json={})).status_code==200
 stale.cookies.set('a1_trial_session',token);assert (await stale.get(P+'/session')).status_code==401
 ''')

@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_disable_reenable_no_revival_password_unaffected(tmp_path):
 """Revoke demo sessions permanently on disable without affecting password sessions."""
 run(tmp_path,'''
 demo_config();c=await client();item=(await options(c))[0];r=await c.post(QUICK,json={'option_id':item['option_id']});assert r.status_code==200
 password=await client('employee-a');demo_config(False)
 assert (await c.get(P+'/session')).status_code==401 and (await c.get(OPTIONS)).status_code==404
 assert (await password.get(P+'/session')).status_code==200
 demo_config();assert (await c.get(P+'/session')).status_code==401
 ''')

@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_whitelist_removal_and_account_disable(tmp_path):
 """Revoke sessions when subjects leave the whitelist or accounts are disabled."""
 run(tmp_path,'''
 demo_config();c=await client();leader=next(x for x in await options(c) if x['role']=='leader');assert (await c.post(QUICK,json={'option_id':leader['option_id']})).status_code==200
 demo_config(subjects=('employee-a',));assert (await c.get(P+'/session')).status_code==401
 d=await client();employee=(await options(d))[0];assert (await d.post(QUICK,json={'option_id':employee['option_id']})).status_code==200
 result=subprocess.run([sys.executable,'src/app/account_cli.py','disable','--state-dir',str(root),'--username',accounts['employee-a']['username']],capture_output=True,text=True);assert result.returncode==0
 assert (await d.get(P+'/session')).status_code==401 and (await options(d))==[]
 ''')

@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_bad_or_copied_configuration_fails_closed(tmp_path):
 """Fail closed for malformed, copied, insecure or non-local demo configuration."""
 run(tmp_path,'''
 demo_config();c=await client();path=root/'config/demo-quick-login.json';original=path.read_text()
 for mutation in ['{broken',original.replace(manifest['instance_id'],'different-instance')]:
  path.write_text(mutation);assert (await c.get(OPTIONS)).status_code==404
 path.write_text(original);path.chmod(0o644);assert (await c.get(OPTIONS)).status_code==404
 path.chmod(0o600)
 from app.config import settings
 object.__setattr__(settings,'allowed_origins',('https://enterprise.invalid',));assert (await c.get(OPTIONS)).status_code==404
 ''')

@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_invalid_option_rate_limit_and_audit(tmp_path):
 """Throttle invalid demo options and audit failures within the accepted budget."""
 run(tmp_path,'''
 demo_config();c=await client()
 statuses=[(await c.post(QUICK,json={'option_id':'not-an-option-000000'})).status_code for _ in range(31)]
 assert statuses==[401]*30+[429]
 from app.models import Session,Record
 from sqlalchemy import select
 with Session() as db:
  rows=list(db.scalars(select(Record).where(Record.kind=='trial_auth_audit')))
  assert len(rows)==30 and all('demo_login_failed' in r.data for r in rows)
 ''')

@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_demo_rejects_non_demo_identity_even_after_session_created(tmp_path):
 """Reject demo sessions and reconfiguration after an account loses demo identity status."""
 run(tmp_path,'''
 demo_config();c=await client();leader=next(x for x in await options(c) if x['role']=='leader');assert (await c.post(QUICK,json={'option_id':leader['option_id']})).status_code==200
 from app.models import Session,Record
 from sqlalchemy import select
 with Session() as db:
  row=next(r for r in db.scalars(select(Record).where(Record.kind=='trial_account')) if json.loads(r.data)['subject_id']=='leader')
  value=json.loads(row.data);value['identity_kind']='external_identity';row.data=json.dumps(value);db.commit()
 assert (await c.get(P+'/session')).status_code==401
 result=subprocess.run([sys.executable,'src/app/account_cli.py','demo-login-enable','--state-dir',str(root),'--subjects','leader'],capture_output=True,text=True);assert result.returncode==2
 ''')
