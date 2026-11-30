"""Test the bridge subprocess runner with real local fake executables.
The bridge fixture supplies isolated signed control and temporary state.
Never run the installed DingTalk executable; cancellation and deadlines must
stop owned child processes without shell interpretation.
"""
import hashlib
import os
import signal
import subprocess
import threading
import time

import pytest
from test_dws_import import bridge, RESOURCE


def fake_host(bridge, tmp_path, source):
    """Replace the bridge binary with a temporary fake program and return a bound request."""
    host = bridge['host']
    executable = tmp_path/'synthetic-fake-cli'
    executable.write_text('#!/usr/bin/env python3\n'+source); executable.chmod(0o700)
    host.config.update(binary=str(executable), binary_sha256=hashlib.sha256(executable.read_bytes()).hexdigest(), binary_assets=[], dws_config_dir=str(tmp_path))
    control = dict(host.control); control['mode'] = 'live_dws'
    # Only the process-runner branch is tested. It has no DingTalk credential
    # path, official binary, real profile or network code in this fake program.
    host.control = control; host.active = lambda:control; host.heartbeat = lambda:None
    request = {'version':1,'instance_id':control['instance_id'],'generation':control['generation'],
               'binding_id':control['binding_id'],'leader_id':control['leader_id'],
               'resource_id':RESOURCE,'attempt_id':'a'*32,'expires_at':int(time.time())+5}
    return host, request


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_fixed_array_process_and_no_shell(bridge, tmp_path):
    """Pass the fixed command array unchanged to the fake process without a shell."""
    host, request = fake_host(bridge, tmp_path, "import json,sys\nprint(json.dumps({'argv':sys.argv[1:]}))\n")
    value = host.run(request, 'basic')
    assert value['argv'] == host.command(request, 'basic')[1:]
    assert host.calls == 1


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_output_overflow_kills_process(bridge, tmp_path):
    """Stop an oversized-output process promptly with the output-limit error."""
    host, request = fake_host(bridge, tmp_path, "import sys,time\nsys.stdout.write('x'*1100000);sys.stdout.flush();time.sleep(30)\n")
    from app.bridge_protocol import BridgeError
    started=time.monotonic()
    with pytest.raises(BridgeError, match='DWS_OUTPUT_LIMIT_EXCEEDED'):
        host.run(request, 'basic')
    assert time.monotonic()-started < 4


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_deadline_kills_process_and_descendant(bridge, tmp_path):
    """Expire a fake request and verify its signal-resistant descendant also stops."""
    pidfile=tmp_path/'child-pid'
    # The descendant ignores SIGTERM so cleanup must reach beyond the immediate child.
    source="import subprocess,sys,time\nchild=subprocess.Popen([sys.executable,'-c','import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(30)'])\nopen("+repr(str(pidfile))+",'w').write(str(child.pid))\ntime.sleep(30)\n"
    host, request = fake_host(bridge, tmp_path, source)
    request['expires_at'] = int(time.time())+2
    from app.bridge_protocol import BridgeError
    with pytest.raises(BridgeError, match='READ_DEADLINE_EXCEEDED'):
        host.run(request, 'basic')
    pid=int(pidfile.read_text())
    for _ in range(20):
        result=subprocess.run(['ps','-o','stat=','-p',str(pid)],capture_output=True,text=True)
        # A zombie has exited even if it remains visible until the system reaps it.
        if result.returncode or result.stdout.strip().startswith('Z'):
            break
        time.sleep(0.05)
    else:
        os.kill(pid, signal.SIGKILL)
        pytest.fail('owned fake descendant was not stopped')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_signed_cancel_stops_running_process(bridge, tmp_path):
    """Cancel a running fake process with a signed marker and report cancellation."""
    host, request = fake_host(bridge, tmp_path, 'import time\ntime.sleep(30)\n')
    from app.bridge_protocol import BridgeError, publish, signed
    def cancel():
        """Publish a signed cancellation for the currently running fake request."""
        publish(host.root/'cancel'/(request['attempt_id']+'.json'), signed(request, host.control['key']))
    timer=threading.Timer(0.3,cancel);timer.start()
    try:
        with pytest.raises(BridgeError, match='READ_CANCELLED'):
            host.run(request,'basic')
    finally:
        timer.join()


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_binary_change_blocks_before_process_start(bridge, tmp_path):
    """Reject a binary hash mismatch before starting any process."""
    host, request = fake_host(bridge, tmp_path, 'print("never run")\n')
    host.config['binary_sha256']='0'*64
    from app.bridge_protocol import BridgeError
    with pytest.raises(BridgeError, match='DWS_BINARY_CHANGED'):
        host.run(request,'basic')
    assert host.calls == 0
