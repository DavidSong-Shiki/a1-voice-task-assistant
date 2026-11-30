"""Test fresh-process trial runner contracts and network guards without existing instances.
Child interpreters use isolated environments and temporary state; static checks inspect Docker inputs.
Reject foreign app imports and root container startup before preparing state.
"""
import pytest
import os
from pathlib import Path
import subprocess
import sys

TRIAL=Path(__file__).resolve().parents[1]

def child(code):
 """Run an isolated interpreter in the trial backend and return stdout after asserting success."""
 result=subprocess.run([sys.executable,'-c',code],cwd=TRIAL,env={'PATH':os.defpath, **({'SYSTEMROOT':os.environ['SYSTEMROOT']} if os.name == 'nt' else {})},capture_output=True,text=True,timeout=20)
 assert result.returncode==0,result.stdout+result.stderr
 return result.stdout


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_import_is_side_effect_free_and_guard_blocks_external_without_send():
 """Import without app side effects and block external DNS, socket, UDP, and HTTP access."""
 child('''import sys,socket,httpx,asyncio
import runner
assert 'app' not in sys.modules
runner.install_guard()
for action in [lambda:socket.getaddrinfo('synthetic.invalid',443),lambda:socket.socket().connect(('192.0.2.1',443)),lambda:socket.socket(socket.AF_INET,socket.SOCK_DGRAM).sendto(b'x',('192.0.2.1',9)),lambda:httpx.get('http://127.0.0.1:9')]:
 try:action();raise AssertionError('guard missed')
 except PermissionError:pass
assert 'app' not in sys.modules
''')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_config_prevents_root_app_and_foreign_db_before_import(tmp_path):
 """Reject foreign state and preloaded application modules before configuration."""
 child('''import runner,sys
from pathlib import Path
root=Path('''+repr(str(tmp_path))+''')/'state'
runner.prepare(root)
try:runner.configure(root,['http://127.0.0.1:8103']);raise AssertionError()
except runner.StateError:pass
assert 'app' not in sys.modules
sys.modules['app']=object()
try:runner.configure(root,['http://127.0.0.1:8103']);raise AssertionError()
except runner.StateError as e:assert str(e)=='TRIAL_REQUIRES_FRESH_PROCESS'
''')


def test_compose_context_has_no_source_database_or_credentials():
 """Verify Docker context exclusions and hardened loopback compose settings."""
 ignore=(TRIAL/'.dockerignore').read_text()
 docker=(TRIAL/'Dockerfile').read_text()
 rules=[line.strip() for line in ignore.splitlines() if line.strip() and not line.lstrip().startswith('#')]
 assert rules and rules[0]=='**'
 assert {'!src/app/*.py','!web/*.js','**/__pycache__/**','**/*.py[cod]'}.issubset(rules)
 assert 'COPY . ' not in docker and 'COPY ../' not in docker
 assert 'USER 10001:10001' in docker and '--require-hashes' in docker
 assert 'COPY tests' not in docker and 'COPY config' not in docker
 compose=(TRIAL/'compose.yaml').read_text()
 assert '127.0.0.1:${TRIAL_PORT:-8101}:8080' in compose
 assert 'read_only: true' in compose and 'no-new-privileges:true' in compose
 assert 'restart: "no"' in compose


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_container_root_uid_is_rejected_before_preparing_state(tmp_path):
 """Reject root container startup before creating a state directory."""
 result=subprocess.run([sys.executable,'-c',"import runner,sys;runner.os.geteuid=lambda:0;sys.argv=['runner.py','--container','--prepare-only','--state-dir',"+repr(str(tmp_path/'not-created'))+"];runner.main()"],cwd=TRIAL,env={'PATH':os.defpath, **({'SYSTEMROOT':os.environ['SYSTEMROOT']} if os.name == 'nt' else {})},capture_output=True,text=True,timeout=10)
 assert result.returncode==2 and 'TRIAL_STARTUP_REJECTED' in result.stdout
 # Root rejection must happen before preparation can leave any state directory behind.
 assert not (tmp_path/'not-created').exists()
