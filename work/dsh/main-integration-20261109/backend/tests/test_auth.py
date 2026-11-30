"""Check isolated local-trial authentication and account administration (run from trial/).
The setup fixture supplies random private accounts and temporary state; CLI cases
use separate state roots and local subprocesses. Credentials must stay private,
revocation must persist, and CSRF tokens must remain bound to their sessions."""
import hashlib
import importlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4
import pytest

class PrivateAccount(dict):
    """Hide generated account fields from incidental representations."""
    def __repr__(self):
        """Return a fixed representation without private account data."""
        return '<private generated account>'
class PrivateAccounts(list):
    """Hide generated account collections from incidental representations."""
    def __repr__(self):
        """Return a fixed representation without private account data."""
        return '<private generated accounts>'

P='/api/v1/demo-mvp'
LOGIN='/api/v1/trial/auth/login'
LOGOUT='/api/v1/trial/auth/logout'

def draft(c,text='让小王完成测试安装'):
    """Create and return a draft with a unique synthetic source."""
    r=c.post(P+'/inputs',json={'text':text,'entered_at':'2026-10-23T10:00:00+08:00','source_id':uuid4().hex,'idempotency_key':uuid4().hex})
    assert r.status_code==200
    return r.json()
def make_task(c):
    """Confirm an execution draft and return the resulting synthetic task."""
    d=draft(c)
    r=c.post(P+'/inputs/'+d['id']+'/confirm',json={'version':d['version'],'manual_text_usable':True,'idempotency_key':uuid4().hex,'actions':[{'action_id':d['actions'][0]['action_id'],'category':'execution','title':'测试安装','assignee_id':'employee-a','no_due':True}]})
    assert r.status_code==200
    return c.get(P+'/tasks/'+r.json()['results'][0]['resource_id']).json()

def test_private_random_credentials_and_password_hash(setup):
    """Keep randomly generated credentials private and store password hashes only."""
    _,_,accounts,state=setup
    from app.models import Session,Record
    from sqlalchemy import select
    path=state/'config/initial-credentials.json'
    if os.name != 'nt':
        assert path.stat().st_mode&0o777==0o600 and state.stat().st_mode&0o777==0o700
    assert len({v['username'] for v in accounts})==5 and all(len(v['password'])>=24 for v in accounts)
    with Session() as db:
        values=[r.data for r in db.scalars(select(Record))]
    assert all(v['password'] not in ''.join(values) for v in accounts)
    assert sum('scrypt$1$32768$8$1$' in v for v in values)==5

def test_no_role_login_or_account_list(setup):
    """Reject role-based login and anonymous task access while issuing trial session cookies."""
    app,login,_,_=setup
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        config=c.get(P+'/config').json();assert config['mode']=='local_trial' and 'roles' not in config
        assert c.post(P+'/session',json={'role':'leader'}).status_code==404
        assert c.post(LOGIN,json={'username':'unknown','password':'wrong','role':'leader'}).status_code==422
        assert c.get(P+'/tasks').status_code==401
    c,_=login('leader');assert c.get(P+'/session').json()['user']['role']=='leader'
    assert 'a1_trial_session' in c.cookies and 'a1_mvp_session' not in c.cookies

def test_wrong_and_unknown_have_same_fixed_error(setup):
    """Return identical fixed errors for wrong passwords and unknown accounts."""
    app,_,accounts,_=setup
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        wrong=c.post(LOGIN,json={'username':accounts[0]['username'],'password':'WrongSecretSentinel'})
        unknown=c.post(LOGIN,json={'username':'unknown-account','password':'WrongSecretSentinel'})
        assert wrong.status_code==unknown.status_code==401 and wrong.json()==unknown.json()
        assert 'WrongSecretSentinel' not in wrong.text

def test_concurrent_failures_persist_and_cannot_reset_by_rebuild(setup):
    """Persist concurrent login failure limits across application reconstruction."""
    app,_,accounts,_=setup
    from fastapi.testclient import TestClient
    # Align failed requests to exercise the persisted shared budget under contention.
    barrier=Barrier(8)
    def attempt(_):
        """Submit one synchronized failed login from an independent client."""
        with TestClient(app) as c:
            barrier.wait();return c.post(LOGIN,json={'username':accounts[0]['username'],'password':'bad-password'}).status_code
    with ThreadPoolExecutor(max_workers=8) as pool:codes=list(pool.map(attempt,range(8)))
    assert codes.count(401)==5 and codes.count(429)==3
    from app.demo_mvp import build_app
    with TestClient(build_app(instance_id='trial-author-instance')) as c:
        assert c.post(LOGIN,json={'username':accounts[0]['username'],'password':accounts[0]['password']}).status_code==429

def test_random_unknown_accounts_share_peer_budget(setup):
    """Throttle random unknown names using their shared peer failure budget."""
    app,_,_,_=setup
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        for i in range(30):assert c.post(LOGIN,json={'username':'unknown-user-'+str(i),'password':'bad-password'}).status_code==401
        assert c.post(LOGIN,json={'username':'unknown-new','password':'bad-password'}).status_code==429

def test_logout_revokes_server_token_and_uses_csrf(setup):
    """Require CSRF for logout and revoke copied server tokens."""
    app,login,_,_=setup;c,_=login('leader')
    token=c.cookies.get('a1_trial_session');csrf=c.headers['X-CSRF-Token']
    assert c.post(LOGOUT,json={},headers={'X-CSRF-Token':'wrong'}).status_code==403
    assert c.post(LOGOUT,json={}).status_code==200
    from fastapi.testclient import TestClient
    with TestClient(app) as copied:
        copied.cookies.set('a1_trial_session',token);copied.cookies.set('a1_trial_csrf',csrf)
        assert copied.get(P+'/session').status_code==401

def test_disable_and_password_reset_revoke_old_session(setup):
    """Invalidate old sessions after account disable or password reset."""
    _,login,_,state=setup;c,account=login('leader')
    from app.account_cli import account_change
    account_change(str(state),account['username'],'disable')
    assert c.get(P+'/session').status_code==401
    account_change(str(state),account['username'],'enable')
    c,account=login('leader')
    result=account_change(str(state),account['username'],'reset-password')
    assert result['passwords_printed'] is False and c.get(P+'/session').status_code==401

def test_csrf_origin_and_owner_boundaries(setup):
    """Enforce resource ownership, role permissions, origin and session-bound CSRF checks."""
    _,login,_,_=setup;l,_=login('leader');other,_=login('leader2');e,_=login('employee-b');t=make_task(l)
    assert other.get(P+'/tasks/'+t['id']).status_code==404 and e.get(P+'/tasks/'+t['id']).status_code==404
    assert e.post(P+'/inputs',json={'text':'x','entered_at':'2026-10-23T10:00:00+08:00','source_id':'x','idempotency_key':'12345678'}).status_code==403
    data={'text':'x','entered_at':'2026-10-23T10:00:00+08:00','source_id':'x','idempotency_key':'12345678'}
    assert l.post(P+'/inputs',json=data,headers={'Origin':'http://evil.invalid'}).status_code==403
    l.cookies.set('a1_trial_csrf',other.headers['X-CSRF-Token'],domain='testserver.local',path='/');l.headers['X-CSRF-Token']=other.headers['X-CSRF-Token']
    assert l.post(P+'/inputs',json=data).status_code==403

def test_business_submission_acceptance_and_report_link(setup):
    """Complete submission, acceptance and a linked report under authenticated roles."""
    _,login,_,_=setup;l,_=login('leader');e,_=login('employee-a');t=make_task(l)
    body={'version':t['version'],'content':'已做检查','progress_percent':100,'artifact':'检查结果','submit_for_acceptance':True,'notify':False,'idempotency_key':uuid4().hex}
    t=e.post(P+'/tasks/'+t['id']+'/progress',json=body).json();assert t['status']=='awaiting_acceptance'
    assert l.get(P+'/notifications').json()['items']==[] and len(l.get(P+'/receipts').json()['items'])==2
    t=l.post(P+'/tasks/'+t['id']+'/review',json={'version':t['version'],'decision':'accept','reason':'已验收','idempotency_key':uuid4().hex}).json()
    assert t['status']=='completed'
    d=draft(l,'让小王汇报已经完成的安装检查')
    assert d['actions'][0]['category']=='report'
    r=l.post(P+'/inputs/'+d['id']+'/confirm',json={'version':d['version'],'manual_text_usable':True,'idempotency_key':uuid4().hex,'actions':[{'action_id':d['actions'][0]['action_id'],'category':'report','title':'汇报安装','assignee_id':'employee-a','linked_task_id':t['id']}]})
    rid=r.json()['results'][0]['resource_id']
    r=e.post(P+'/requests/'+rid+'/reply',json={'version':1,'content':'检查通过','result':'已完成检查','idempotency_key':uuid4().hex})
    assert r.status_code==200 and len(l.get(P+'/tasks').json()['items'])==1


def test_hash_rejects_parameters_without_derivation(monkeypatch):
    """Reject unapproved hash parameters before password derivation runs."""
    from app import security
    encoded=security.password_hash('long-enough-for-real-hashing')
    assert security.verify_password('long-enough-for-real-hashing',encoded)
    assert not security.verify_password('wrong',encoded)
    # Reject hostile work factors before allocating expensive derivation work.
    monkeypatch.setattr(security,'_derive',lambda *_:(_ for _ in ()).throw(AssertionError('must not derive unreviewed parameters')))
    assert not security.verify_password('x',encoded.replace('32768','999999999'))

def _new_state(path,instance='cli-test'):
    """Create a private minimal state tree for local account CLI tests."""
    path.mkdir(mode=0o700)
    for part in ('data','config','logs','backups'):(path/part).mkdir(mode=0o700)
    (path/'state.json').write_text(json.dumps({'format_version':1,'schema_version':1,'app_snapshot_version':1,'instance_id':instance,'source_kind':'local_trial'}));(path/'state.json').chmod(0o600)
    return path

def _cli(state,*args):
    """Run account initialization in a child process and capture its result."""
    script=Path(__file__).resolve().parents[1]/'src/app/account_cli.py'
    return subprocess.run([sys.executable,str(script),'init','--state-dir',str(state),*args],capture_output=True,text=True,timeout=10)

def test_future_database_version_rejected_before_any_write(tmp_path):
    """Reject future database versions before writing credentials or modifying the database."""
    state=_new_state(tmp_path/'future')
    path=state/'data/trial.sqlite3'
    with sqlite3.connect(path) as db:db.execute('PRAGMA user_version=8');db.execute('CREATE TABLE future(value TEXT)');db.execute("INSERT INTO future VALUES('keep')")
    before=path.read_bytes();r=_cli(state)
    assert r.returncode==2 and r.stdout.strip()=='{"state": "blocked", "code": "ACCOUNT_OPERATION_REJECTED", "passwords_printed": false}'
    assert path.read_bytes()==before and not (state/'config/initial-credentials.json').exists()

def test_cli_private_random_output_and_no_overwrite(tmp_path):
    """Keep CLI output private and refuse to overwrite generated credentials."""
    state=_new_state(tmp_path/'fresh');r=_cli(state)
    assert r.returncode==0
    values=json.loads((state/'config/initial-credentials.json').read_text())['accounts']
    assert all(v['password'] not in r.stdout+r.stderr and v['username'] not in r.stdout+r.stderr for v in values)
    before=(state/'config/initial-credentials.json').read_bytes();r=_cli(state)
    assert r.returncode==2 and (state/'config/initial-credentials.json').read_bytes()==before

def test_restore_requires_explicit_actor_map(tmp_path):
    """Require an explicit actor map before initializing restored identities."""
    state=_new_state(tmp_path/'restored')
    path=state/'config/restore-actors-required.json';path.write_text(json.dumps({'format_version':1,'required_subject_ids':['preserved-leader']}));path.chmod(0o600)
    r=_cli(state);assert r.returncode==2 and not (state/'config/initial-credentials.json').exists()
    actor_map=state/'config/map.json';actor_map.write_text(json.dumps({'format_version':1,'actors':[{'subject_id':'preserved-leader','role':'leader','name':'本地交办人','department':None}]}));actor_map.chmod(0o600)
    r=_cli(state,'--actor-map',str(actor_map));assert r.returncode==0
    assert json.loads((state/'config/initial-credentials.json').read_text())['accounts'][0]['subject_id']=='preserved-leader'

def test_reject_symlink_credentials_and_public_private_parent(tmp_path):
    """Reject symlinked credentials and insecure private-directory permissions."""
    state=_new_state(tmp_path/'unsafe');outside=tmp_path/'outside';outside.write_text('keep')
    (state/'config/initial-credentials.json').symlink_to(outside)
    assert _cli(state).returncode==2 and outside.read_text()=='keep' and not (state/'data/trial.sqlite3').exists()
    if os.name != 'nt':
        state2=_new_state(tmp_path/'public');(state2/'config').chmod(0o755)
        assert _cli(state2).returncode==2 and not (state2/'data/trial.sqlite3').exists()

def test_initialization_commit_failure_removes_only_its_private_file(setup,monkeypatch):
    """Remove only newly created credentials if account initialization cannot commit."""
    _,_,_,state=setup
    from app.models import Session,Record
    from app import models
    from app.account_cli import initialize
    from sqlalchemy import delete,select
    from sqlalchemy.orm import Session as SASession,sessionmaker
    with Session() as db:db.execute(delete(Record));db.commit()
    (state/'config/initial-credentials.json').unlink()
    class Broken(SASession):
        """Inject a database commit failure during account initialization."""
        def commit(self):
            """Raise the synthetic commit failure before any transaction is committed."""
            raise RuntimeError('SecretCommitSentinel')
    monkeypatch.setattr(models,'Session',sessionmaker(models.engine,class_=Broken,expire_on_commit=False))
    with pytest.raises(RuntimeError):initialize(str(state))
    assert not (state/'config/initial-credentials.json').exists()
    with Session() as db:assert db.scalar(select(Record.id).where(Record.kind=='trial_account')) is None
