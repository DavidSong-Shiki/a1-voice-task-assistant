"""Supervisor-only one-command activation for the already approved test object.

No login, permission expansion or business read here. A business read happens
only after the bound leader submits that exact link in the workbench.
"""
import argparse
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
sys.path.insert(0,str(ROOT/'bridge'))
from admin import configure
from app.bridge_protocol import load_control, private_dir, read_private, safe_path, verified, publish

RESOURCE='76327569643530313031373238385f3933383930393336355f32'


def main():
    p=argparse.ArgumentParser(description='Activate this isolated test-only DWS bridge; no content call')
    p.add_argument('--state-dir',required=True);p.add_argument('--profile',required=True)
    p.add_argument('--leader',default='leader');p.add_argument('--dws-config-dir',required=True)
    args=p.parse_args()
    process=None
    try:
        state=safe_path(args.state_dir)
        # Prevent accidental writes to any of the preserved old demo states.
        work=ROOT.parent
        if not state.is_relative_to(work) or state==work:
            raise ValueError()
        private=private_dir(work/'host-private',create=True)
        config=private/'live-host.json'
        result=configure(state,host_config=config,leader=args.leader,profile=args.profile,
                         allowed_ids=[RESOURCE],config_dir=args.dws_config_dir,
                         expected={RESOURCE:{'title':'TEST-import-102601','duration_ms':18416}},lifetime=3600)
        # An older fixture worker observes generation revocation and exits.
        time.sleep(0.4)
        log=private/'live-host.log'
        import os
        fd=os.open(log,os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,'ab') as output:
            process=subprocess.Popen([sys.executable,str(ROOT/'bridge/host.py'),'--host-config',str(config)],
                                     cwd=ROOT,stdin=subprocess.DEVNULL,stdout=output,stderr=output,start_new_session=True)
        control=load_control(state)
        for _ in range(50):
            if process.poll() is not None:
                raise ValueError()
            try:
                ready=verified(read_private(state/'import-bridge/heartbeat.json',8192),control['key'])
                if ready.get('generation')==control['generation'] and ready.get('expires_at',0)>time.time():
                    publish(private/'live-host-pid.json',{'pid':process.pid,'instance_id':control['instance_id']},replace=True)
                    from app.bridge_protocol import canonical
                    print(canonical({**result,'bridge_ready':True,'business_calls':0,'target':'TEST-import-102601'}).decode())
                    return 0
            except Exception:
                pass
            time.sleep(0.1)
        raise ValueError()
    except Exception:
        if process and process.poll() is None:
            process.terminate()
            try:process.wait(timeout=2)
            except subprocess.TimeoutExpired:process.kill();process.wait()
        print('{"state":"blocked","code":"SUPERVISED_BRIDGE_ACTIVATION_FAILED","business_calls":0}')
        return 2


if __name__=='__main__':
    raise SystemExit(main())
