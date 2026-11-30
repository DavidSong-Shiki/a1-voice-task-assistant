"""Run scheduled directory refresh for the mounted owner/corporation configuration.
Derive scope from the private configuration and delegate validation to directory_admin.
Invalid configuration must produce a blocked result without exposing secrets."""
import argparse
import json
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT/'src')]
from app.personal_policy import scope_hash
import directory_admin

def main(argv=None):
    """Derive organization and scope from mounted configuration and invoke a validated refresh."""
    parser=argparse.ArgumentParser(description='Scheduled owner/corp-bound directory refresh')
    parser.add_argument('--state-dir',default='/state')
    parser.add_argument('--private-config',default='/run/pilot/private.json')
    a=parser.parse_args(argv)
    try:
        cfg=json.loads(Path(a.private_config).read_text(encoding='utf-8'))
        organization_id=cfg['organization_id']
        owner_scope_sha256=scope_hash(cfg)
    except (OSError,UnicodeError,ValueError,KeyError,TypeError):
        print('{"operation":"refresh","state":"blocked","code":"DIRECTORY_REFRESH_CONFIG_INVALID","secrets_included":false}')
        return 2
    sys.argv=[str(ROOT/'directory_admin.py'),'refresh','--state-dir',a.state_dir,
              '--private-config',a.private_config,'--organization-id',organization_id,
              '--owner-scope-sha256',owner_scope_sha256,'--approve-readonly']
    return directory_admin.main()

if __name__=='__main__':raise SystemExit(main())
