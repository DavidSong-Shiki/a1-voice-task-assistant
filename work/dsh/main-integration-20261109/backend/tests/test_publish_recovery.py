import os
import pytest
from test_dws_import import bridge
from test_batch_auto import batch

@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_first_publication_oserror_recovers_same_durable_attempt(batch,monkeypatch):
    from app import batch_scheduler as scheduler
    b=batch;original=scheduler.publish;calls=[]
    def fail_once(path,value,*args,**kwargs):
        calls.append(str(path))
        if len(calls)==1:raise OSError('synthetic first publication interruption')
        return original(path,value,*args,**kwargs)
    monkeypatch.setattr(scheduler,'publish',fail_once)
    scheduler.tick();pending=b['value']()
    assert pending['state']=='waiting_publication' and pending['rounds_requested']==1
    attempt=pending['pending_round']['attempt_id']
    scheduler.tick();b['host_step']();scheduler.tick();saved=b['value']()
    assert saved['snapshot_all_found'] is True and saved['rounds_requested']==1
    assert calls[0]==calls[1] and attempt in calls[0]

@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_policy_person_confirmation_never_claims_human(batch):
    from test_dws_import import records
    from app.service import unpack
    b=batch;b['drive'](3);b['clock'][0]+=31;b['drive']()
    assert b['value']()['state']=='complete'
    for row in records('input'):
        value=unpack(row)
        assert value['confirmation_method']=='test_auto_confirm'
        assert all(v['method']=='test_policy_rule_selection' and '仍须领导确认' not in str(v['basis']) for v in value['person_confirmations'])
