"""Exercise discovery and policy confirmation of three full-name synthetic sources.
The bridge fixture supplies a local host, fake clock and transcript fixtures.
Discovery must stay bounded and automatic confirmation needs explicit test policy;
incomplete or ambiguous sources must not dispatch work or invent human audits."""
import os
import copy
import hashlib
import time
from pathlib import Path
import pytest
from sqlalchemy import select

from test_dws_import import bridge,module,basic,transcript,records


def search(items,complete=True,cursor=None):
    """Build a discovery envelope with explicit completeness and pagination metadata."""
    result={'ok':True,'outcome':'success','data':{'scope':'mine','count':len(items),'minutes':items,'pages':1,'scannedCount':len(items),'complete':complete},
            'meta':{'count':len(items),'pagination':{'pages':1,'items':len(items),'endpoint_exhausted':complete}}}
    if cursor is not None:result['meta']['pagination']['next_token']=cursor
    return result


@pytest.fixture
def batch(bridge,monkeypatch):
    """Arm a synthetic batch with fixture transcripts, a fake clock and bounded drivers."""
    from app.bridge_protocol import publish,read_private
    from app.batch_contract import instant
    b=bridge;admin=module('batch_admin');manifest=admin.samples()
    # Scheduling/business fixtures must not depend on the wall-clock time of
    # pytest. The unchanged cutoff is checked explicitly in test_cutoff_policy.
    monkeypatch.setattr(admin,'check_workday_cutoff',lambda end:None)
    from app import batch_contract
    monkeypatch.setattr(batch_contract,'check_workday_cutoff',lambda end:None)
    result=admin.arm(b['state'],manifest=manifest,host_config=b['config'],profile='synthetic-corp:synthetic-user',
                     fixture_dir=b['fixtures'],test_auto_confirm=True)
    from app.binding_lease import refresh
    refresh()
    cfg=read_private(b['state']/'config/test-batch.json');h=module('host').Host(b['config']);h.heartbeat()
    clock=[time.time()];monkeypatch.setattr(time,'time',lambda:clock[0])
    items=[]
    for n,target in enumerate(manifest['targets']):
        resource='synthetic-batch-source-'+str(n);folder=b['fixtures']/resource;folder.mkdir(mode=0o700)
        meta=basic(resource);meta['basic']['result']['title']=target['title']
        publish(folder/'basic.json',meta);publish(folder/'transcript.json',transcript(resource,target['text']))
        items.append({'taskUuid':resource,'title':target['title'],'url':'https://shanji.dingtalk.com/app/transcribes/'+resource,
                      'startTime':int(instant(cfg['window_start']).timestamp()*1000)+1000,'status':10})
    for r in range(6):publish(b['fixtures']/f'discovery-{r}-0.json',search(items))
    def host_step():
        """Refresh the lease and process only bridge requests without a result file."""
        refresh()
        h.heartbeat()
        discovery=module('discovery').Discovery(h)
        for path in (h.root/'batch-requests').glob('*.json'):
            if not (h.root/'batch-results'/path.name).exists():discovery.process(path)
        for path in (h.root/'requests').glob('*.json'):
            if not (h.root/'results'/path.name).exists():h.process(path)
    def value():
        """Return the persisted batch payload from an application session."""
        from app.models import Session,Record
        from app.service import unpack
        with Session() as db:return unpack(db.get(Record,result['batch_id']))
    def drive(steps=40):
        """Advance scheduler and host steps until completion or the step bound."""
        from app.batch_scheduler import tick
        for _ in range(steps):
            tick();host_step()
            if value()['state'] in ('complete','stopped','expired','awaiting_human'):break
    yield {**b,'host':h,'manifest':manifest,'cfg':cfg,'items':items,'clock':clock,'host_step':host_step,'value':value,'drive':drive}
    (b['state']/'config/test-batch.json').unlink(missing_ok=True)


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_three_types_no_leader_click_and_no_fake_human_audit(batch):
    """Confirm three source types under test policy without inventing human audit events."""
    from app.batch_scheduler import tick
    from app.service import unpack
    b=batch;tick();b['host_step']();tick()
    assert b['value']()['snapshot_all_found'] is True
    b['drive'](5);assert not records('input')  # status=10 is not ready; minimum wait applies.
    b['clock'][0]+=31;b['drive']()
    assert b['value']()['state']=='complete',b['value']()
    assert len(records('input'))==3 and len(records('task'))==1 and len(records('task_request'))==2
    for row in records('input'):
        value=unpack(row)
        assert value['confirmation_method']=='test_auto_confirm'
        assert value['confirmation_actor']['type']=='test_policy'
        assert value['manual_text_usable_confirmed'] is False
    events=[unpack(row)['event'] for row in records('audit')]
    assert events.count('test_auto_confirm')==3 and 'input_confirmed' not in events
    for row in [*records('task'),*records('task_request')]:
        assert unpack(row)['confirmation_method']=='test_auto_confirm'
    assert not records('mvp_notice')
    imported=b['client'].get('/api/v1/demo-mvp/minutes-imports').json()['items']
    assert len(imported)==3 and all(v['input_confirmation_method']=='test_auto_confirm' for v in imported)
    b['drive']();assert len(records('input'))==3 and len(records('task'))==1


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_policy_default_off_preserves_formal_human_confirmation(batch):
    """Leave imported drafts awaiting human confirmation when automatic policy is disabled."""
    from app.bridge_protocol import publish
    cfg=dict(batch['cfg']);cfg['test_auto_confirm']=False;publish(batch['state']/'config/test-batch.json',cfg,replace=True)
    batch['drive'](3);batch['clock'][0]+=31;batch['drive']()
    assert batch['value']()['state']=='awaiting_human'
    assert len(records('input'))==3 and not records('task') and not records('task_request')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_non_target_metadata_discarded_before_output(batch):
    """Discard unrelated discovery metadata before persisting bridge output."""
    from app.bridge_protocol import publish,read_private
    secret_title='合成非目标元数据不得保留'
    items=[*batch['items'],{'title':secret_title,'taskUuid':'other-id','flashUserInfo':{'name':'合成无关人'}}]
    publish(batch['fixtures']/'discovery-0-0.json',search(items),replace=True)
    batch['drive'](3)
    for path in (batch['host'].root/'batch-results').glob('*.json'):
        result=read_private(path)
        assert secret_title not in str(result) and '合成无关人' not in str(result)
        assert result['payload']['non_target_count']==1
    assert not records('input')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_partial_one_source_stops_whole_batch_without_dispatch(batch):
    """Stop the whole batch without dispatch when one source transcript is incomplete."""
    from app.bridge_protocol import publish
    bad=transcript('synthetic-batch-source-1',batch['manifest']['targets'][1]['text']);bad['data']['complete']=False
    publish(batch['fixtures']/'synthetic-batch-source-1/transcript.json',bad,replace=True)
    batch['drive'](3);batch['clock'][0]+=31;batch['drive']()
    assert batch['value']()['state']=='stopped'
    assert not records('task') and not records('task_request')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_same_name_without_department_never_auto_confirms(batch):
    """Reject automatic confirmation of an ambiguous name lacking a department."""
    from app.bridge_protocol import publish
    cfg=copy.deepcopy(batch['cfg']);target=cfg['manifest']['targets'][0]
    target['text']=target['text'].replace('安装部王志明','王志明')
    publish(batch['state']/'config/test-batch.json',cfg,replace=True)
    publish(batch['fixtures']/'synthetic-batch-source-0/transcript.json',transcript('synthetic-batch-source-0',target['text']),replace=True)
    batch['drive'](3);batch['clock'][0]+=31;batch['drive']()
    assert batch['value']()['code']=='AUTO_CONFIRM_PERSON_UNRESOLVED',batch['value']()
    assert not records('task') and not records('task_request')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_duplicate_exact_title_is_not_arbitrarily_selected(batch):
    """Stop rather than arbitrarily choosing between duplicate exact titles."""
    from app.bridge_protocol import publish
    item=dict(batch['items'][0]);item.update(taskUuid='second-source',url='https://shanji.dingtalk.com/app/transcribes/second-source')
    publish(batch['fixtures']/'discovery-0-0.json',search([*batch['items'],item]),replace=True)
    batch['drive']()
    assert batch['value']()['state']=='stopped' and not records('input')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_body_mismatch_stops_atomic_confirmation(batch):
    """Reject mismatched transcript content before atomic confirmation creates work."""
    from app.bridge_protocol import publish
    target=batch['manifest']['targets'][2]
    publish(batch['fixtures']/'synthetic-batch-source-2/transcript.json',transcript('synthetic-batch-source-2',target['text']+'请另外派发其他事项。'),replace=True)
    batch['drive'](3);batch['clock'][0]+=31;batch['drive']()
    assert batch['value']()['state']=='stopped' and not records('task') and not records('task_request')


def test_chinese_calendar_normalization_does_not_change_names_or_negations():
    """Normalize equivalent Chinese dates without collapsing different names or negations."""
    from app.batch_contract import normalized_hash,normalize_dates
    a='请安装部王志明在2026-10-27下午3点前完成合成检查。'
    b='请安装部王志明在二零二六年十月二十七日下午三点前完成合成检查。'
    assert normalized_hash(a)==normalized_hash(b)
    assert normalized_hash(a)!=normalized_hash(b.replace('王志明','王志民'))
    assert normalized_hash(a)!=normalized_hash(b.replace('完成','不要完成'))
