"""Host-only DWS reader. Private signed spool, two fixed read commands, no server.

Never imported or executed by the container's application. Credentials stay in
the existing host DWS config directory and are consumed only by the pinned CLI.
"""
import argparse
from datetime import datetime, timezone
import fcntl
import hashlib
import os
from pathlib import Path
import re
import selectors
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from app.bridge_protocol import (BridgeError, canonical, decode, load_control, private_dir,
                                 publish, read_private, safe_path, signed, spool,
                                 validate_request, verified)
from app.dws_result import basic_result, transcript_result


def stamp():
    return datetime.now(timezone.utc).isoformat()


class Host:
    def __init__(self, config):
        self.config_path=safe_path(config)
        self.config = read_private(config, 65536)
        self.state = safe_path(self.config['state_dir'])
        self.root = spool(self.state)
        self.control = self.active()
        self.calls = 0

    def active(self):
        control = load_control(self.state)
        for key in ('instance_id', 'generation', 'binding_id', 'mode'):
            if control[key] != self.config[key]:
                raise BridgeError('BRIDGE_REVOKED')
        # Only the app opens its live SQLite/WAL. The host consumes a short
        # signed authorization lease; it never opens the shared database.
        lease=verified(read_private(self.root/'binding-lease.json',8192),control['key'])
        if (any(lease.get(k)!=control[k] for k in ('instance_id','generation','binding_id','account_id','account_auth_version'))
                or lease.get('allowed') is not True or type(lease.get('expires_at')) not in (int,float)
                or not time.time()<lease['expires_at']<=time.time()+3):
            raise BridgeError('LEADER_BINDING_REVOKED')
        return control

    def heartbeat(self):
        control = self.active()
        publish(self.root / 'heartbeat.json', signed({'generation': control['generation'],
                'binding_id': control['binding_id'], 'expires_at': int(time.time()) + 5,
                'mode': control['mode']}, control['key']), replace=True)

    def audit(self, request, event, **fields):
        path = safe_path(self.root / 'audit.jsonl')
        if path.exists() and path.stat().st_size > 1048576:
            raise BridgeError('AUDIT_LIMIT_EXCEEDED')
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'ab') as stream:
            if os.fstat(stream.fileno()).st_mode & 0o077:
                raise BridgeError('UNSAFE_FILE')
            stream.write(canonical({'at': stamp(), 'attempt_id': request['attempt_id'],
                         'resource_id_sha256': hashlib.sha256(request['resource_id'].encode()).hexdigest(),
                         'binding_id': request['binding_id'], 'event': event,
                         'mode': self.control['mode'], **fields}) + b'\n')
            stream.flush(); os.fsync(stream.fileno())

    def cancelled(self, request):
        self.active()
        if request.get('batch_id'):
            from app.batch_contract import load_batch
            if load_batch(self.state,self.active())['batch_id']!=request['batch_id']:
                raise BridgeError('BATCH_BINDING_MISMATCH')
        if time.time() >= request['expires_at']:
            raise BridgeError('READ_DEADLINE_EXCEEDED')
        path = self.root / 'cancel' / (request['attempt_id'] + '.json')
        if path.exists():
            payload = verified(read_private(path, 8192), self.control['key'])
            if payload == request:
                raise BridgeError('READ_CANCELLED')
            raise BridgeError('CANCEL_BINDING_MISMATCH')

    def command(self, request, kind):
        resource = request['resource_id']
        command = [self.config['binary'], 'minutes']
        if kind == 'basic':
            command += ['+detail', '--id', resource, '--artifacts', 'basic']
        elif kind == 'transcript':
            command += ['+transcript', '--id', resource, '--direction', '0', '--page-limit', '5']
        elif kind == 'discovery':
            cfg=self.discovery_cfg
            command += ['+search','--scope','mine','--query','TEST-auto-'+cfg['manifest']['nonce'],
                        '--start',cfg['window_start'],'--end',cfg['window_end'],'--limit','5','--page-limit','1']
            if self.discovery_cursor is not None:command += ['--cursor',self.discovery_cursor]
        else:
            raise BridgeError('COMMAND_FORBIDDEN')
        return command + ['--profile', self.config['profile'], '--format', 'json', '--timeout', '20']

    def begin_capture(self,request,kind):
        return None

    def finish_capture(self,capture,stdout,stderr,returncode,complete):
        pass

    def run(self, request, kind):
        self.cancelled(request)
        if self.control['mode'] == 'synthetic_fixture':
            # Explicit fixture mode is encoded in config, request result and UI.
            self.audit(request, kind + '_synthetic_started')
            self.calls += 1
            publish(self.root / 'progress' / (request['attempt_id'] + '.json'),
                    signed({'request': request, 'stage': kind, 'commands_started': self.calls}, self.control['key']), replace=True)
            filename=self.discovery_fixture if kind=='discovery' else kind
            # Per-source fixtures keep three synthetic targets separate.
            per_source=Path(self.config['fixture_dir'])/request['resource_id']/(filename+'.json')
            return read_private(per_source if per_source.exists() else Path(self.config['fixture_dir'])/(filename+'.json'))
        binary = safe_path(self.config['binary'])
        if hashlib.sha256(binary.read_bytes()).hexdigest() != self.config['binary_sha256']:
            raise BridgeError('DWS_BINARY_CHANGED')
        for asset in self.config['binary_assets']:
            if hashlib.sha256(safe_path(asset['path']).read_bytes()).hexdigest()!=asset['sha256']:
                raise BridgeError('DWS_BINARY_CHANGED')
        self.cancelled(request)
        env = {'PATH': os.defpath, 'DWS_CONFIG_DIR': self.config['dws_config_dir']}
        # Preserve the user's real home for the CLI's native credential backend;
        # never substitute a home or copy its credentials into the workbench.
        if 'HOME' in os.environ:
            env['HOME'] = os.environ['HOME']
        self.audit(request, kind + '_requested')
        capture=self.begin_capture(request,kind)
        selector = selectors.DefaultSelector()
        try:
            proc = subprocess.Popen(self.command(request, kind), stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=False,
                    start_new_session=True, cwd=self.root, env=env)
        except Exception:
            selector.close()
            self.finish_capture(capture,b'',b'',None,False)
            raise
        self.calls += 1
        out = bytearray(); err = bytearray(); err_size = 0; captured=False
        try:
            publish(self.root / 'progress' / (request['attempt_id'] + '.json'),
                    signed({'request': request, 'stage': kind, 'commands_started': self.calls}, self.control['key']), replace=True)
            for stream, label in ((proc.stdout, 'out'), (proc.stderr, 'err')):
                os.set_blocking(stream.fileno(), False); selector.register(stream, selectors.EVENT_READ, label)
            while selector.get_map():
                self.cancelled(request)
                self.heartbeat()
                for event, _ in selector.select(0.1):
                    raw = os.read(event.fileobj.fileno(), 65536)
                    if not raw:
                        selector.unregister(event.fileobj); continue
                    if event.data == 'out':
                        out.extend(raw)
                        if len(out) > 1048576:
                            raise BridgeError('DWS_OUTPUT_LIMIT_EXCEEDED')
                    else:
                        err_size += len(raw)
                        err.extend(raw[:max(0,65537-len(err))])
                        if err_size > 65536:
                            raise BridgeError('DWS_OUTPUT_LIMIT_EXCEEDED')
            self.cancelled(request)
            while proc.poll() is None:
                self.cancelled(request)
                time.sleep(0.05)
            status = proc.returncode
            self.finish_capture(capture,bytes(out),bytes(err),status,True);captured=True
            if status != 0:
                raise BridgeError('DWS_COMMAND_FAILED')
            return decode(out)
        except subprocess.TimeoutExpired:
            raise BridgeError('READ_DEADLINE_EXCEEDED') from None
        finally:
            # Kill the session even when a parent exited leaving children/pipes.
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=0.3)
            except subprocess.TimeoutExpired:
                pass
            # A child can ignore TERM after its parent has already exited.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=1)
            selector.close(); proc.stdout.close(); proc.stderr.close()
            if not captured:self.finish_capture(capture,bytes(out),bytes(err),proc.returncode,False)

    def process(self, path):
        self.control = self.active()
        request = validate_request(verified(read_private(path, 8192), self.control['key']), self.control)
        attempt = request['attempt_id']; result_path = self.root / 'results' / (attempt + '.json')
        if result_path.exists():
            return
        claim = self.root / 'claimed' / (attempt + '.json')
        self.calls = 0
        result = {'request': request, 'mode': self.control['mode'],
                  'profile_ref': self.control['profile_ref'], 'status': 'failed',
                  'code': 'READ_OUTCOME_UNKNOWN', 'commands_started': None,
                  'acquired_at': stamp()}
        if claim.exists():
            # Previous host died after claim. Do NOT repeat any business command.
            verified(read_private(claim, 8192), self.control['key'])
            publish(result_path, signed(result, self.control['key']))
            return
        publish(claim, signed(request, self.control['key']))
        try:
            metadata = basic_result(self.run(request, 'basic'), request['resource_id'], self.config['expected'].get(request['resource_id']))
            transcript = transcript_result(self.run(request, 'transcript'), request['resource_id'])
            self.cancelled(request)
            result.update(status='complete', code='DWS_READ_COMPLETE', metadata=metadata, transcript=transcript)
        except BridgeError as error:
            result.update(code=error.code)
        except Exception:
            result.update(code='BRIDGE_READ_FAILED')
        finally:
            result.update(commands_started=self.calls, acquired_at=stamp())
            # A cancellation/revocation result uses the already bound signing key,
            # but the workbench will reject results under a revoked generation.
            publish(result_path, signed(result, self.control['key']))
            self.audit(request, 'finished', code=result['code'], commands_started=self.calls)


def main():
    parser = argparse.ArgumentParser(description='Private host read-only DWS spool worker')
    parser.add_argument('--host-config', required=True); parser.add_argument('--once', action='store_true')
    args = parser.parse_args(); lock = None
    try:
        host = Host(args.host_config)
        lock = os.open(safe_path(host.root / 'host.lock'), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        limit=time.monotonic()+3
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB);break
            except BlockingIOError:
                if time.monotonic()>=limit:raise
                time.sleep(0.1)
        while True:
            host.heartbeat()
            from discovery import Discovery
            for path in sorted((host.root/'batch-requests').glob('*.json')):
                if re.fullmatch(r'[a-f0-9]{32}\.json',path.name):
                    try:Discovery(host).process(path)
                    except (BridgeError,OSError):continue
            for path in sorted((host.root / 'requests').glob('*.json')):
                if re.fullmatch(r'[a-f0-9]{32}\.json', path.name):
                    try:
                        host.process(path)
                    except (BridgeError, OSError):
                        # Fixed-code only: no stdout/stderr/credential dumps.
                        continue
            if args.once:
                break
            time.sleep(0.2)
    except KeyboardInterrupt:
        return 0
    except BridgeError as error:
        if lock is not None and error.code in ('BRIDGE_REVOKED','BRIDGE_DISABLED','AUTHORIZATION_EXPIRED','LEADER_BINDING_REVOKED'):
            print('{"state":"stopped","code":"'+error.code+'"}')
            return 0
        print('{"state":"blocked","code":"BRIDGE_STARTUP_REJECTED"}')
        return 2
    except Exception:
        print('{"state":"blocked","code":"BRIDGE_STARTUP_REJECTED"}')
        return 2
    finally:
        if lock is not None:
            os.close(lock)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
