"""Scheduled entrypoint for the explicitly mounted A1 owner/corp configuration."""
import json
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT/'src')]
from app.personal_policy import scope_hash
import directory_admin

if __name__ == '__main__':
    cfg=json.loads(Path('/run/pilot/private.json').read_text(encoding='utf-8'))
    sys.argv=[str(ROOT/'directory_admin.py'),'refresh','--state-dir','/state',
              '--private-config','/run/pilot/private.json','--organization-id',cfg['organization_id'],
              '--owner-scope-sha256',scope_hash(cfg),'--approve-readonly']
    raise SystemExit(directory_admin.main())
