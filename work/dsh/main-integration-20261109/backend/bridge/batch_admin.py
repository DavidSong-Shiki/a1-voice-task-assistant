"""Offline preparation/arming for one explicitly synthetic local batch."""
import argparse
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import secrets
import sqlite3
import sys
import time
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'));sys.path.insert(0,str(ROOT/'bridge'))
from app.bridge_protocol import canonical,decode,private_dir,publish,read_private,safe_path
from app.batch_contract import validate_manifest,instant
from admin import configure
from tools.database_gate import offline_database
from app.bridge_protocol import revoke_control


def samples():
    nonce=secrets.token_hex(5);day=(datetime.now(ZoneInfo('Asia/Shanghai'))+timedelta(days=1)).date().isoformat()
    due=day+'T15:00:00+08:00'
    cases=[('execution','安装部','王志明','employee-a','完成合成设备电源检查，并提交检查记录'),
           ('report','仓储部','李晓峰','employee-c','汇报合成仓储盘点结果'),
           ('confirmation','采购部','王志明','employee-b','确认合成备件型号和数量是否符合清单')]
    targets=[{'title':'TEST-auto-'+nonce+'-'+category,
              'text':f'请{department}{name}在{day}下午3点前{action}。',
              'duration_ms':18000,'category':category,'assignee_id':who,'due_at':due,'notify':False}
             for category,department,name,who,action in cases]
    return {'version':1,'synthetic_batch':True,'nonce':nonce,'targets':targets,'min_read_delay':30}


@offline_database
def arm(state,*,manifest,host_config,profile,leader='leader',config_dir=None,fixture_dir=None,test_auto_confirm=False):
    state=private_dir(state);manifest=validate_manifest(manifest)
    start=datetime.now(timezone.utc).replace(microsecond=0);end=start+timedelta(seconds=180)
    check_workday_cutoff(end)
    batch=secrets.token_hex(16)
    configure(state,host_config=host_config,leader=leader,profile=profile,allowed_ids=['batch-'+batch],
              config_dir=config_dir,fixture_dir=fixture_dir,lifetime=600)
    control=read_private(state/'config/dws-bridge.json')
    cfg={k:control[k] for k in ('instance_id','generation','binding_id','profile_ref','leader_id')}
    cfg.update(version=1,enabled=True,synthetic_batch=True,batch_id=batch,manifest=manifest,
               test_auto_confirm=test_auto_confirm,window_start=start.isoformat(),window_end=end.isoformat(),deadline=int(end.timestamp()))
    with sqlite3.connect(state/'data/trial.sqlite3') as db:
        name=db.execute("SELECT json_extract(data,'$.name') FROM records WHERE id=?",(control['account_id'],)).fetchone()[0]
        value={'source_kind':'demo_mvp','synthetic':True,'created_by':{'id':leader,'name':name},
               'state':'armed','code':'BATCH_ARMED','batch_id':batch,'nonce':manifest['nonce'],
               'source_read_mode':control['mode'],'profile_ref':control['profile_ref'],'generation':control['generation'],
               'window_start':cfg['window_start'],'window_end':cfg['window_end'],'deadline':cfg['deadline'],
               'test_auto_confirm':test_auto_confirm,'confirmation_method':'test_auto_confirm' if test_auto_confirm else 'human_required',
               'rounds_requested':0,'next_due':int(start.timestamp()),'pending_round':None,'snapshot_all_found':False,
               'targets':[{'title':t['title'],'state':'waiting_discovery','resource_id':None,'found_at':None,'import_id':None,'input_id':None} for t in manifest['targets']]}
        db.execute('INSERT INTO records(id,organization_id,kind,dedup,data,version,created_at) VALUES(?,?,?,?,?,?,?)',
                   (batch,'demo-mvp-org','mvp_batch',batch,canonical(value).decode(),1,start.isoformat()));db.commit()
    publish(state/'config/test-batch.json',cfg,replace=True)
    return {'state':'armed','batch_id':batch,'nonce':manifest['nonce'],'window_start':cfg['window_start'],'window_end':cfg['window_end'],
            'targets':[t['title'] for t in manifest['targets']],'test_auto_confirm':test_auto_confirm,'business_calls':0}


def check_workday_cutoff(end):
    local=end.astimezone(ZoneInfo('Asia/Shanghai'))
    if local.weekday()<5 and local>local.replace(hour=17,minute=20,second=0,microsecond=0):raise ValueError('BATCH_CUTOFF')


def main():
    p=argparse.ArgumentParser();sub=p.add_subparsers(dest='operation',required=True)
    sample=sub.add_parser('samples');sample.add_argument('--output',required=True)
    enable=sub.add_parser('arm');enable.add_argument('--state-dir',required=True);enable.add_argument('--manifest',required=True)
    enable.add_argument('--host-config',required=True);enable.add_argument('--profile',required=True);enable.add_argument('--leader',default='leader')
    enable.add_argument('--dws-config-dir');enable.add_argument('--synthetic-fixtures');enable.add_argument('--test-auto-confirm',action='store_true')
    stop=sub.add_parser('stop');stop.add_argument('--state-dir',required=True)
    a=p.parse_args()
    try:
        if a.operation=='samples':
            publish(a.output,samples());print('{"state":"samples_prepared","duration_note":"replace with actual synthetic audio duration before arm"}');return 0
        if a.operation=='stop':
            state=private_dir(a.state_dir);publish(state/'config/test-batch.json',{'enabled':False},replace=True)
            revoke_control(state);print('{"state":"stopped"}');return 0
        result=arm(a.state_dir,manifest=read_private(a.manifest,131072),host_config=a.host_config,profile=a.profile,leader=a.leader,
                   config_dir=a.dws_config_dir,fixture_dir=a.synthetic_fixtures,test_auto_confirm=a.test_auto_confirm)
        print(canonical(result).decode());return 0
    except Exception:
        print('{"state":"blocked","code":"BATCH_ARM_REJECTED","business_calls":0}');return 2


if __name__=='__main__':raise SystemExit(main())
