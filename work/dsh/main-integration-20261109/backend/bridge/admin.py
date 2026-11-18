"""Offline administrative binding. Does not read DWS credentials or call DWS."""
import argparse
import hashlib
from pathlib import Path
import os
import re
import secrets
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0,str(ROOT))
from tools.database_gate import offline_database
from app.bridge_protocol import revoke_control
from app.bridge_protocol import (BridgeError, decode, private_dir, publish, read_private,
                                 safe_path, spool)


@offline_database
def configure(state, *, host_config, leader, profile, allowed_ids, config_dir=None,
              fixture_dir=None, expected=None, lifetime=3600):
    state = private_dir(state)
    manifest = read_private(state / 'state.json', 65536)
    if manifest.get('source_kind') != 'local_trial':
        raise BridgeError('INVALID_INSTANCE')
    if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.:@-]{0,255}', profile) or ',' in profile:
        raise BridgeError('EXACT_PROFILE_REQUIRED')
    if type(lifetime) is not int or not 60 <= lifetime <= 14400:
        raise BridgeError('INVALID_LIFETIME')
    if not 1 <= len(allowed_ids) <= 5 or not all(re.fullmatch(r'[A-Za-z0-9_-]{1,256}', v) for v in allowed_ids):
        raise BridgeError('INVALID_SOURCE_ALLOWLIST')
    with sqlite3.connect('file:' + str(state / 'data/trial.sqlite3') + '?mode=ro', uri=True) as db:
        accounts = db.execute("SELECT id,json_extract(data,'$.auth_version') FROM records WHERE kind='trial_account' AND json_extract(data,'$.subject_id')=? AND json_extract(data,'$.enabled')=1 AND json_extract(data,'$.role')='leader'", (leader,)).fetchall()
    if len(accounts) != 1:
        raise BridgeError('LEADER_BINDING_REQUIRED')
    mode = 'synthetic_fixture' if fixture_dir is not None else 'live_dws'
    pin = decode((ROOT / 'bridge/pinned-dws.json').read_bytes())
    if mode == 'live_dws':
        binary = safe_path(pin['path'])
        if not binary.is_file() or pin['version'] != 'v1.0.65' or hashlib.sha256(binary.read_bytes()).hexdigest() != pin['sha256']:
            raise BridgeError('DWS_BINARY_CHANGED')
        for asset in pin['assets']:
            if hashlib.sha256(safe_path(asset['path']).read_bytes()).hexdigest()!=asset['sha256']:
                raise BridgeError('DWS_BINARY_CHANGED')
        # Path validation only; never inspect config or token contents.
        config_dir = safe_path(config_dir)
        if not config_dir.is_dir():
            raise BridgeError('DWS_CONFIG_DIRECTORY_REQUIRED')
    else:
        fixture_dir = private_dir(fixture_dir)
    generation = secrets.token_hex(16); binding = secrets.token_hex(16)
    control = {'version': 1, 'enabled': True, 'instance_id': manifest['instance_id'],
               'generation': generation, 'binding_id': binding, 'leader_id': leader,
               'account_id': accounts[0][0], 'account_auth_version': accounts[0][1],
               'profile_ref': secrets.token_hex(16), 'allowed_resource_ids': list(allowed_ids),
               'mode': mode, 'key': secrets.token_hex(32), 'expires_at': int(time.time()) + lifetime}
    host = {k: control[k] for k in ('instance_id', 'generation', 'binding_id', 'mode')}
    host.update(version=1, state_dir=str(state), binary=pin['path'], binary_sha256=pin['sha256'], binary_assets=pin['assets'],
                profile=profile, dws_config_dir=str(config_dir) if config_dir else None,
                fixture_dir=str(fixture_dir) if fixture_dir else None, expected=expected or {})
    private_dir(Path(host_config).parent)
    spool(state)
    publish(host_config, host, replace=True)
    publish(state / 'config/dws-bridge.json', control, replace=True)
    return {'state': 'configured', 'mode': mode, 'leader': leader,
            'profile_ref': control['profile_ref'], 'source_count': len(allowed_ids),
            'credentials_read': False, 'business_calls': 0}


def main():
    parser = argparse.ArgumentParser(description='Bind one profile to one local leader, no network')
    sub = parser.add_subparsers(dest='operation', required=True)
    add = sub.add_parser('enable'); add.add_argument('--state-dir', required=True)
    add.add_argument('--host-config', required=True); add.add_argument('--leader', required=True)
    add.add_argument('--profile', required=True); add.add_argument('--source-id', action='append', required=True)
    add.add_argument('--dws-config-dir'); add.add_argument('--synthetic-fixtures')
    add.add_argument('--expected-title'); add.add_argument('--expected-duration-ms', type=int)
    add.add_argument('--lifetime', type=int, default=3600)
    disable = sub.add_parser('disable'); disable.add_argument('--state-dir', required=True)
    args = parser.parse_args()
    try:
        if args.operation == 'disable':
            revoke_control(args.state_dir)
            print('{"state":"disabled","business_calls":0}'); return 0
        expected = {}
        if args.expected_title is not None or args.expected_duration_ms is not None:
            if len(args.source_id) != 1 or not args.expected_title or not args.expected_duration_ms:
                raise BridgeError('EXPECTED_METADATA_REQUIRED')
            expected[args.source_id[0]] = {'title': args.expected_title, 'duration_ms': args.expected_duration_ms}
        result = configure(args.state_dir, host_config=args.host_config, leader=args.leader,
                           profile=args.profile, allowed_ids=args.source_id, config_dir=args.dws_config_dir,
                           fixture_dir=args.synthetic_fixtures, expected=expected, lifetime=args.lifetime)
        from app.bridge_protocol import canonical
        print(canonical(result).decode()); return 0
    except Exception:
        print('{"state":"blocked","code":"BRIDGE_CONFIGURATION_REJECTED"}'); return 2


if __name__ == '__main__':
    raise SystemExit(main())
