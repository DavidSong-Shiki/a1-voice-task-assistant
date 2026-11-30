"""Exercise production state validation after real local delegate commands.
Fresh temporary personal state, fake directory/SSO/ASR and local subprocesses
cover grant, backup, restore, web startup, disabled sender and revocation.
Production validation rules apply to these synthetic records; no external delivery occurs."""
import json
import os
from pathlib import Path
import socket
import sqlite3
from contextlib import closing
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen

from test_personal_pilot import pilot, prepare_in_fresh_local_process


def test_grant_survives_real_cli_status_runner_sender_and_revoke(pilot, tmp_path):
    """Validate granted state across CLI, restore, web startup, disabled sender and revoke."""
    from app.enterprise_directory import stable_id
    from app.personal_policy import scope_hash

    root = Path(__file__).resolve().parents[1]
    target = tmp_path / 'grant-state'
    prepare_in_fresh_local_process(pilot, target)
    cfg = pilot.cfg
    env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(root / 'src'),str(root / 'tests'))), PYTHONDONTWRITEBYTECODE='1')
    state_args = ['--state-dir', str(target), '--private-config', str(pilot.private_config)]
    scope_args = [*state_args, '--organization-id', cfg['organization_id'],
                  '--owner-scope-sha256', scope_hash(cfg)]

    def run(*args):
        """Run a bounded local command in the isolated state environment and require success."""
        result = subprocess.run([sys.executable, '-B', *args], cwd=root, env=env,
                                capture_output=True, text=True, timeout=20)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    # Seed a fresh directory through the real persistence path with a fake reader.
    run('-c', '''
import argparse
import asyncio
import sys
from directory_admin import configure
cfg = configure(argparse.Namespace(**dict(zip(
    ('state_dir', 'private_config', 'organization_id', 'owner_scope_sha256'), sys.argv[1:]))))
from app import enterprise_directory as directory

class Directory:
    evidence_kind = 'dingtalk_readonly'
    organization_id = cfg['organization_id']

    async def children(self, parent):
        return [{'dept_id':2,'parent_id':1,'name':'合成部门'}] if parent=='1' else []

    async def members(self, department, cursor):
        return {'list':[{'userid':cfg['owner_user_id'],'name':'合成本人'},
                        {'userid':'SYNTHETIC-PEER','name':'合成同事'},
                        {'userid':'SYNTHETIC-PEER-2','name':'合成测试二'}], 'has_more':False}

directory.authorize_all(authorization_ref='synthetic:grant-restart', synthetic=False)
assert asyncio.run(directory.sync(Directory()))['state']=='fresh'
''', str(target), str(pilot.private_config), cfg['organization_id'], scope_hash(cfg))
    peer = stable_id('user', cfg['organization_id'], 'SYNTHETIC-PEER')
    assert json.loads(run('delegate_admin.py', 'grant', *scope_args, '--expected-version', '0',
                          '--employee-id', peer, '--review-ref', 'synthetic:grant')) == {'enabled': True, 'version': 1}
    assert json.loads(run('delegate_admin.py', 'status', *scope_args)) == {'enabled': True, 'version': 1}

    run('-c', '''
import argparse
import sys
from uuid import uuid4
from directory_admin import configure
cfg = configure(argparse.Namespace(**dict(zip(
    ('state_dir', 'private_config', 'organization_id', 'owner_scope_sha256'), sys.argv[1:]))))
from app import demo_mvp as m
from app.enterprise_directory import stable_id
from fastapi.testclient import TestClient
from test_leader_console import ok, recording, upload

async def resolver(code, configuration, policy):
    return {'organization_id':cfg['organization_id'],'user_id':'SYNTHETIC-PEER'}

async def asr(data):
    return {'text':'请合成本人完成核对，无截止时间。','audio_sha256':data['audio_sha256'],
            'evidence_kind':'local_asr','completeness':'full'}

app=m.build_app(instance_id=m.settings.instance_id,personal_code_resolver=resolver,recording_transcriber=asr)
with TestClient(app,base_url=cfg['public_origin']) as client:
    client.headers['Origin']=cfg['public_origin']
    auth=ok(client.get('/api/v1/auth/config'))
    login=ok(client.post('/api/v1/auth/dingtalk',json={'code':'synthetic-peer-code','login_nonce':auth['login_nonce']}))
    client.headers['X-CSRF-Token']=login['csrf_token']
    clip=recording(client)
    ok(upload(client,clip))
    review=ok(client.get('/api/v1/leader/recordings/'+clip['id']))
    assert review['workflow']['state']=='needs_attention'
    assert any(item.get('recording_id')==clip['id'] for item in ok(client.get('/api/v1/leader/notifications'))['items'])
    draft=ok(client.post('/api/v1/demo-mvp/inputs',json={
        'idempotency_key':uuid4().hex,'source_id':'synthetic-'+uuid4().hex,
        'entered_at':m.now(),'text':'请合成本人完成核对。'}))
    assignment=ok(client.post('/api/v1/demo-mvp/inputs/'+draft['id']+'/confirm',json={
        'idempotency_key':uuid4().hex,'version':draft['version'],'manual_text_usable':True,
        'actions':[{'action_id':draft['actions'][0]['action_id'],'category':'execution','title':'合成核对',
                    'assignee_id':stable_id('user',cfg['organization_id'],cfg['owner_user_id']),
                    'no_due':True,'notify':False}]}))
    task_id=assignment['results'][0]['task_id']
    task=ok(client.get('/api/v1/leader/tasks/'+task_id))
    message=ok(client.post('/api/v1/leader/tasks/'+task_id+'/messages',json={
        'idempotency_key':str(uuid4()),'version':task['version'],'kind':'supplemental_instruction','content':'合成补充'}))
    assert message['in_app_state']=='persisted'
''', str(target), str(pilot.private_config), cfg['organization_id'], scope_hash(cfg))

    # A valid reminder must still fail if pointed at a different actor's resource.
    with closing(sqlite3.connect(target/'data/trial.sqlite3')) as db:
        raw, = db.execute(
            "SELECT data FROM records WHERE kind='leader_attention_event'").fetchone()
        resource = json.loads(raw)['resource_id']
        saved = db.execute("SELECT data FROM records WHERE id=?",(resource,)).fetchone()[0]
        altered = json.loads(saved)
        altered['created_by']['id'] = 'pilot-owner'
        db.execute("UPDATE records SET data=? WHERE id=?",(json.dumps(altered),resource))
        db.commit()
    try:
        invalid = subprocess.run([sys.executable,'-B','delegate_admin.py','status',*scope_args],
                                 cwd=root,env=env,capture_output=True,text=True,timeout=20)
        assert invalid.returncode != 0 and 'ATTENTION_RESOURCE_INVALID' in invalid.stderr
    finally:
        with closing(sqlite3.connect(target/'data/trial.sqlite3')) as db:
            db.execute("UPDATE records SET data=? WHERE id=?",(saved,resource))
            db.commit()

    peer_two=stable_id('user',cfg['organization_id'],'SYNTHETIC-PEER-2')
    assert json.loads(run('delegate_admin.py','grant',*scope_args,'--slot','2','--expected-version','0',
                          '--employee-id',peer_two,'--review-ref','synthetic:peer-two'))=={'enabled':True,'version':1}
    assert json.loads(run('delegate_admin.py','status',*scope_args,'--slot','2'))=={'enabled':True,'version':1}

    backup = tmp_path / 'grant-business-backup'
    restored = tmp_path / 'restored-grant-state'
    run('-m', 'app.personal_backup', 'backup', *state_args, '--output', str(backup))
    run('-m', 'app.personal_backup', 'restore', '--backup', str(backup),
        '--state-dir', str(restored), '--private-config', str(pilot.private_config))
    with closing(sqlite3.connect(restored/'data/trial.sqlite3')) as db:
        grants = db.execute(
            "SELECT dedup, version, data FROM records WHERE kind='personal_leader_grant' ORDER BY dedup").fetchall()
    assert [dedup for dedup,_,_ in grants]==[scope_hash(cfg),scope_hash(cfg)+':peer2']
    # Restore deliberately disables grants and advances versions instead of restoring live authority.
    assert all(version==2 and json.loads(raw)['enabled'] is False for _,version,raw in grants)
    assert json.loads(run('delegate_admin.py', 'status', *scope_args)) == {'enabled': True, 'version': 1}

    other_config = pilot.private_config.parent / 'other-owner.json'
    other_config.write_text(json.dumps({**cfg, 'owner_user_id':'SYNTHETIC-DIFFERENT-OWNER'}))
    other_config.chmod(0o600)
    rejected_target = tmp_path / 'wrong-owner-restore'
    rejected = subprocess.run([sys.executable, '-B', '-m', 'app.personal_backup', 'restore',
                               '--backup', str(backup), '--state-dir', str(rejected_target),
                               '--private-config', str(other_config)], cwd=root, env=env,
                              capture_output=True, text=True, timeout=20)
    assert rejected.returncode == 2 and not rejected_target.exists()

    # The runner binds loopback only; startup validation is exercised on temporary synthetic state.
    with socket.socket() as reserve:
        reserve.bind(('127.0.0.1', 0))
        port = reserve.getsockname()[1]
    with subprocess.Popen([sys.executable, '-B', 'personal_runner.py', *state_args, '--port', str(port)],
                          cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as app:
        try:
            deadline = time.monotonic() + 10
            health = None
            while time.monotonic() < deadline and app.poll() is None:
                try:
                    with urlopen(f'http://127.0.0.1:{port}/healthz', timeout=.3) as response:
                        health = json.load(response)
                        break
                except (URLError, TimeoutError):
                    time.sleep(.05)
            if app.poll() is not None:
                stdout, stderr = app.communicate()
                raise AssertionError(stdout + stderr)
            assert health and health['status'] == 'ready'
        finally:
            if app.poll() is None:
                app.terminate()
                app.wait(timeout=10)

    assert json.loads(run('owner_push_admin.py', 'run-worker', *scope_args)) == {
        'state': 'disabled', 'code': 'NOT_CONFIGURED'}
    assert json.loads(run('delegate_admin.py', 'revoke', *scope_args, '--expected-version', '1',
                          '--review-ref', 'synthetic:revoke')) == {'enabled': False, 'version': 2}
    assert json.loads(run('delegate_admin.py', 'status', *scope_args)) == {'enabled': False, 'version': 2}
    assert json.loads(run('delegate_admin.py','status',*scope_args,'--slot','2'))=={'enabled':True,'version':1}
