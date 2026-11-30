"""Independently check password authentication and persisted revocation.
Fresh local subprocesses prepare temporary trial state and run ASGI scenarios
with generated accounts; embedded scenario strings are executable fixtures.
Login limits and offline account changes must survive application restarts."""
import pytest
import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap

TRIAL=Path(__file__).resolve().parents[1]

def invoke(arguments):
 """Run an isolated local child and return stdout after a successful exit."""
 r=subprocess.run([sys.executable,*arguments],cwd=TRIAL,env={'PATH':os.defpath, **({'SYSTEMROOT':os.environ['SYSTEMROOT']} if os.name == 'nt' else {})},capture_output=True,text=True,timeout=30)
 assert r.returncode==0,'isolated child failed (private credentials omitted)\n'+r.stderr
 return r.stdout

def prepare_state(tmp_path):
 """Prepare fresh trial state and generated accounts through real local CLI commands."""
 root=tmp_path/'state'
 invoke(['tools/state_cli.py','prepare','--state-dir',str(root)])
 invoke(['src/app/account_cli.py','init','--state-dir',str(root)])
 return root

# Keep child-process fixtures literal: each scenario reconstructs the app from persisted state.
SETUP='''
import runner,json,asyncio,httpx,subprocess,sys,os
from pathlib import Path
root=Path(__STATE__)
state,manifest,origins=runner.configure(root,['http://127.0.0.1:8103'])
app=runner.build(manifest,origins)
accounts=json.loads((root/'config/initial-credentials.json').read_text())['accounts']
accounts={x['subject_id']:x for x in accounts}
P='/api/v1/demo-mvp';LOGIN='/api/v1/trial/auth/login'
async def client(subject=None):
 c=httpx.AsyncClient(transport=httpx.ASGITransport(app=app,client=('127.0.0.1',10101)),base_url='http://127.0.0.1:8103')
 if subject:
  a=accounts[subject];r=await c.post(LOGIN,json={'username':a['username'],'password':a['password']});assert r.status_code==200
  c.headers['X-CSRF-Token']=r.json()['csrf_token']
 return c
'''
def code(root,body):
 """Execute an embedded asynchronous ASGI scenario against temporary state."""
 return invoke(['-c',SETUP.replace('__STATE__',repr(str(root)))+'\nasync def test():\n'+textwrap.indent(textwrap.dedent(body),' ')+'\nasyncio.run(test())\n'])


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_no_default_role_auth_and_session_bound_csrf_logout(tmp_path):
 """Reject default credentials and enforce session-bound CSRF and logout revocation."""
 root=prepare_state(tmp_path)
 code(root,'''
 c=await client();assert (await c.get(P+'/session')).status_code==401
 assert (await c.post(LOGIN,json={'username':'leader','password':'leader'})).status_code==401
 a=accounts['leader']
 assert (await c.post(LOGIN,json={'username':a['username'],'password':a['password'],'role':'leader'})).status_code==422
 c=await client('leader');d=await client('employee-a')
 assert 'roles' not in (await c.get(P+'/config')).json()
 original=c.headers['X-CSRF-Token'];c.headers['X-CSRF-Token']=d.headers['X-CSRF-Token']
 assert (await c.post('/api/v1/trial/auth/logout',json={})).status_code==403
 c.headers['X-CSRF-Token']=original
 assert (await c.post('/api/v1/trial/auth/logout',json={},headers={'Origin':'http://evil.invalid'})).status_code==403
 assert (await c.post('/api/v1/trial/auth/logout',json={})).status_code==200
 assert (await c.get(P+'/session')).status_code==401
 assert (await d.get(P+'/session')).status_code==200
 ''')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_offline_disable_and_reset_invalidate_existing_cookie_immediately(tmp_path):
 """Invalidate existing cookies immediately after offline disable or password reset."""
 root=prepare_state(tmp_path)
 code(root,'''
 c=await client('employee-a');a=accounts['employee-a']
 command=[sys.executable,'src/app/account_cli.py','disable','--state-dir',str(root),'--username',a['username']]
 result=subprocess.run(command,capture_output=True,text=True,env={'PATH':os.defpath, **({'SYSTEMROOT':os.environ['SYSTEMROOT']} if os.name == 'nt' else {})});assert result.returncode==0
 assert (await c.get(P+'/session')).status_code==401
 leader=await client('leader');a=accounts['leader']
 result=subprocess.run([sys.executable,'src/app/account_cli.py','reset-password','--state-dir',str(root),'--username',a['username']],capture_output=True,text=True,env={'PATH':os.defpath, **({'SYSTEMROOT':os.environ['SYSTEMROOT']} if os.name == 'nt' else {})});assert result.returncode==0
 assert (await leader.get(P+'/session')).status_code==401
 fresh=await client()
 assert (await fresh.post(LOGIN,json={'username':a['username'],'password':a['password']})).status_code==401
 ''')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_login_limit_survives_real_process_restart_and_forwarded_ip_change(tmp_path):
 """Persist login throttling across process restarts and forwarded-address changes."""
 root=prepare_state(tmp_path)
 code(root,'''
 c=await client();a=accounts['employee-b']
 unknown=await c.post(LOGIN,json={'username':'not-a-configured-account','password':'synthetic-wrong'})
 wrong=await c.post(LOGIN,json={'username':a['username'],'password':'synthetic-wrong'})
 assert unknown.status_code==wrong.status_code==401 and unknown.json()==wrong.json()
 for n in range(4):assert (await c.post(LOGIN,json={'username':a['username'],'password':'synthetic-wrong'})).status_code==401
 ''')
 code(root,'''
 c=await client();a=accounts['employee-b']
 response=await c.post(LOGIN,json={'username':a['username'],'password':a['password']},headers={'X-Forwarded-For':'192.0.2.2'})
 assert response.status_code==429 and response.json()['error']['code']=='LOGIN_THROTTLED'
 ''')
