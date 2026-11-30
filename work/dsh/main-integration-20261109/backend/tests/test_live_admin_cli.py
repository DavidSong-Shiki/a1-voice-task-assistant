"""Test operator model-budget and enable-checkpoint CLI commands.
setup_live supplies fake owner/app/key data and isolated synthetic financial
state; subprocesses use a cleaned environment and temporary output paths.
Status and snapshot commands must not call providers, and checkpoint creation
must not overwrite authorization or reset the ledger.
"""
import json,os,subprocess,sys
from pathlib import Path
from test_personal_pilot import pilot
from test_live_model_author import setup_live

def test_operator_budget_status_snapshot_scope_and_no_reset(pilot,tmp_path):
 """Read and snapshot scoped budget state without key access, provider calls or ledger reset."""
 from app.personal_policy import scope_hash
 from app import live_model_budget as budget
 lab=setup_live(pilot,tmp_path);root=Path(__file__).resolve().parents[1]
 args=[sys.executable,str(root/'live_model_admin.py'),'status','--state-dir',str(pilot.state),'--private-config',str(pilot.private_config),'--organization-id',pilot.cfg['organization_id'],'--owner-scope-sha256',scope_hash(pilot.cfg),'--live-config',str(lab['profile'])]
 # Strip inherited runtime settings so the subprocess uses only explicit fixture scope and profile.
 clean={k:v for k,v in os.environ.items() if not k.startswith(('TRIAL_','A1_','PILOT_','DWS_','DEEPSEEK_'))}
 r=subprocess.run(args,cwd=root,env=clean,capture_output=True,text=True);assert r.returncode==0,r.stdout+r.stderr;v=json.loads(r.stdout);assert v['deepseek_key_read'] is False and v['provider_called'] is False and v['budget']['cap_micro_cny']==9_000_000
 init=args.copy();init[2]='initialize';r=subprocess.run(init,cwd=root,env=clean,capture_output=True,text=True);assert r.returncode==2 and budget.summary(lab['budget_file'],lab['cfg'])['attempt_count']==0
 snap=args.copy();snap[2]='snapshot';dest=tmp_path/'ledger-snapshot.sqlite3';r=subprocess.run([*snap,'--output',str(dest)],cwd=root,env=clean,capture_output=True,text=True);assert r.returncode==0,r.stdout+r.stderr;assert budget.summary(dest,lab['cfg'])['cap_micro_cny']==9_000_000
 wrong=args.copy();wrong[wrong.index('--owner-scope-sha256')+1]='a'*64;r=subprocess.run(wrong,cwd=root,env=clean,capture_output=True,text=True);assert r.returncode==2
 assert 'SYNTHETIC-KEY-NOT-A-CREDENTIAL' not in r.stdout+r.stderr

def test_explicit_enable_cli_preserves_existing_ledger_and_rejects_overwrite(pilot,tmp_path):
 """Reject checkpoint overwrite and create a missing explicit checkpoint without changing budget files."""
 from app import live_enable_checkpoint as e,live_model_budget as b
 from app.personal_policy import scope_hash
 lab=setup_live(pilot,tmp_path);root=Path(__file__).resolve().parents[1];file=e.path(lab['cfg']);original=file.read_bytes();value=json.loads(original)
 before=lab['budget_file'].read_bytes();anchor=b.anchor_path(lab['budget_file']).read_bytes()
 args=[sys.executable,str(root/'live_model_admin.py'),'enable-checkpoint','--state-dir',str(pilot.state),'--private-config',str(pilot.private_config),'--organization-id',pilot.cfg['organization_id'],'--owner-scope-sha256',scope_hash(pilot.cfg),'--live-config',str(lab['profile']),'--enabled-after',value['enabled_after'],'--enable-ref',value['enable_ref']]
 clean={k:v for k,v in os.environ.items() if not k.startswith(('TRIAL_','A1_','PILOT_','DWS_','DEEPSEEK_'))}
 r=subprocess.run(args,cwd=root,env=clean,capture_output=True,text=True);assert r.returncode==2 and 'ALREADY_EXISTS' in r.stdout and file.read_bytes()==original
 # Synthetic fixture only: create the first explicit checkpoint via the CLI.
 file.unlink();r=subprocess.run(args,cwd=root,env=clean,capture_output=True,text=True)
 assert r.returncode==0,r.stdout+r.stderr
 result=json.loads(r.stdout);assert result['provider_called'] is False and result['deepseek_key_read'] is False
 assert file.read_bytes()==original and lab['budget_file'].read_bytes()==before and b.anchor_path(lab['budget_file']).read_bytes()==anchor
