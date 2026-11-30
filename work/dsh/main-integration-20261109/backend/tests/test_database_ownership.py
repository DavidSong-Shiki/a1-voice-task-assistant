"""Check cross-platform database ownership and application-signed host leases.
Temporary owner directories, a local child process and synthetic bridge fixtures
exercise exclusive ownership, stale markers and expired leases.
The host must use its signed lease without opening shared application SQLite."""
import os
import subprocess,sys,time
from pathlib import Path
import pytest
from test_dws_import import bridge

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools.database_gate import database_owner

def test_other_process_cannot_open_database_until_owner_releases(tmp_path):
    """Prevent a second process from acquiring ownership until the current owner releases it."""
    (tmp_path/'data').mkdir()
    script='from tools.database_gate import database_owner; import sys; c=database_owner(sys.argv[1]); c.__enter__()'
    with database_owner(tmp_path):
        result=subprocess.run([sys.executable,'-c',script,str(tmp_path)],cwd=ROOT,capture_output=True,text=True)
        assert result.returncode!=0 and 'DATABASE_IN_USE_OR_UNCLEAN_SHUTDOWN' in result.stderr
    with database_owner(tmp_path):pass
    assert not (tmp_path/'data/database-owner').exists()

def test_stale_owner_is_not_automatically_removed(tmp_path):
    """Refuse to remove a stale ownership marker automatically."""
    (tmp_path/'data/database-owner').mkdir(parents=True)
    with pytest.raises(ValueError,match='DATABASE_IN_USE_OR_UNCLEAN_SHUTDOWN'):
        with database_owner(tmp_path):pass
    # Retaining the marker forces explicit recovery rather than assuming a stale owner is safe.
    assert (tmp_path/'data/database-owner').is_dir()

@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_running_host_uses_signed_lease_without_opening_sqlite(bridge,monkeypatch):
    """Use the signed app lease without opening SQLite from the host."""
    import sqlite3
    monkeypatch.setattr(sqlite3,'connect',lambda *a,**k:pytest.fail('Host must never open shared live SQLite/WAL'))
    assert bridge['host'].active()['mode']=='synthetic_fixture'

@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_expired_app_lease_blocks_host_before_any_provider_call(bridge,monkeypatch):
    """Reject an expired app lease before any provider call."""
    from app.bridge_protocol import BridgeError
    moment=time.time();monkeypatch.setattr(time,'time',lambda:moment+4)
    with pytest.raises(BridgeError,match='LEADER_BINDING_REVOKED'):bridge['host'].active()
    assert bridge['host'].calls==0
