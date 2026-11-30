"""Initialize, inspect or snapshot the stage model budget through an explicit CLI.
Reuse directory_admin binding and live-model budget validation without provider calls.
No provider keys are read; snapshots use new paths and retain their budget anchor."""
import argparse,json,os,sqlite3,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent;sys.path[:0]=[str(ROOT),str(ROOT/'src')]

def main():
 """Perform one scope-bound budget operation without reading keys or invoking a provider."""
 p=argparse.ArgumentParser();p.add_argument('operation',choices=['initialize','status','snapshot','enable-checkpoint']);p.add_argument('--state-dir',required=True);p.add_argument('--private-config',required=True);p.add_argument('--organization-id',required=True);p.add_argument('--owner-scope-sha256',required=True);p.add_argument('--live-config',required=True);p.add_argument('--output');p.add_argument('--enabled-after');p.add_argument('--enable-ref');a=p.parse_args()
 try:
  from directory_admin import configure
  configure(a)
  from app.live_model import read_config
  from app import live_model_budget as budget
  from app.platform_fs import NOFOLLOW
  cfg,_=read_config(a.live_config,a.state_dir)
  if cfg['owner_scope_sha256']!=a.owner_scope_sha256:raise ValueError()
  target=budget.path(cfg['budget_state_dir'])
  if a.operation=='initialize':
   if not target.parent.is_dir():raise ValueError()
   result=budget.initialize(target,cfg)
  else:
   result=budget.summary(target,cfg)
   if a.operation=='enable-checkpoint':
    from app.live_enable_checkpoint import create
    checkpoint=create(cfg,enabled_after=a.enabled_after,enable_ref=a.enable_ref)
    result={**result,'enable_checkpoint':checkpoint}
   if a.operation=='snapshot':
    out=Path(a.output)
    # Reject redirected paths before exclusively reserving a private snapshot file.
    if not out.is_absolute() or any(x.is_symlink() for x in (out,*out.parents)):raise ValueError()
    fd=os.open(out,os.O_WRONLY|os.O_CREAT|os.O_EXCL|NOFOLLOW,0o600);os.close(fd)
    with sqlite3.connect('file:'+str(budget.safe(target))+'?mode=ro',uri=True) as source,sqlite3.connect(out) as dest:source.backup(dest)
    # Keep the copied ledger bound to the same budget identity as its source.
    source_anchor=budget.read_anchor(target)
    budget.write_marker(budget.anchor_path(out),source_anchor)
    budget.summary(out,cfg)
  print(json.dumps({'operation':a.operation,'budget':result,'deepseek_key_read':False,'provider_called':False}));return 0
 except BaseException as error:
  from app.voice_model import ModelError
  print(json.dumps({'state':'blocked','code':str(error) if isinstance(error,ModelError) else 'LIVE_BUDGET_ADMIN_REJECTED','secret_printed':False}));return 2
if __name__=='__main__':raise SystemExit(main())
