"""Check batch scheduler recovery, bounded polling and restored authority.
Shared synthetic batch/bridge fixtures supply discovery files and a fake clock.
Repair a publish gap from its durable reservation without retrying claimed work;
restore business records without rearming batch or bridge dispatch authority."""
import os
import importlib.util
from pathlib import Path
import pytest
from test_batch_auto import batch,search
from test_dws_import import bridge,records,module


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_six_empty_rounds_stop_without_unbounded_polling(batch):
    """Stop after six empty discovery rounds without unbounded polling or body reads."""
    from app.bridge_protocol import publish
    for number in range(6):publish(batch['fixtures']/f'discovery-{number}-0.json',search([]),replace=True)
    for _ in range(7):batch['drive'](4);batch['clock'][0]+=21
    value=batch['value']()
    assert value['rounds_requested']==6 and value['state']=='stopped'
    assert len(list((batch['host'].root/'batch-requests').glob('*.json')))==6
    assert not list((batch['host'].root/'requests').glob('*.json')) and not records('input')


@pytest.mark.parametrize('second_cursor,expected',[('same','DISCOVERY_CURSOR_LOOP'),('other','DISCOVERY_INCOMPLETE')])
@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_two_page_limit_or_cursor_loop_stops_before_body(batch,second_cursor,expected):
    """Stop before body import when pagination loops or exceeds the two-page bound."""
    from app.bridge_protocol import publish,read_private
    publish(batch['fixtures']/'discovery-0-0.json',search(batch['items'],False,'same'),replace=True)
    publish(batch['fixtures']/'discovery-0-1.json',search([],False,second_cursor),replace=True)
    batch['drive']()
    result=read_private(next((batch['host'].root/'batch-results').glob('*.json')))['payload']
    assert result['code']==expected and result['commands_started']==2
    assert batch['value']()['state']=='stopped' and not records('input')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_durable_round_repairs_publish_gap_without_reserving_another_round(batch):
    """Repair an unpublished durable request without reserving another round."""
    from app.batch_scheduler import tick
    tick();value=batch['value']();attempt=value['pending_round']['attempt_id']
    # Simulate a crash after reservation but before durable publication; reuse that reservation.
    (batch['host'].root/'batch-requests'/(attempt+'.json')).unlink()
    tick()
    assert batch['value']()['rounds_requested']==1
    assert (batch['host'].root/'batch-requests'/(attempt+'.json')).exists()
    batch['host_step']();tick();batch['clock'][0]+=31;batch['drive']()
    assert batch['value']()['state']=='complete'
    assert len(records('task'))==1 and len(records('task_request'))==2


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_claimed_discovery_after_host_crash_is_not_retried(batch):
    """Stop after an abandoned discovery claim rather than retrying uncertain work."""
    from app.batch_scheduler import tick
    from app.bridge_protocol import read_private,publish
    tick();request=next((batch['host'].root/'batch-requests').glob('*.json'))
    # A claimed command has an uncertain external outcome and cannot safely be replayed.
    publish(batch['host'].root/'batch-claimed'/request.name,read_private(request))
    batch['drive']()
    assert batch['value']()['state']=='stopped' and not records('input')
    assert not list((batch['host'].root/'requests').glob('*.json'))


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_expiry_and_disable_are_visible_and_do_not_dispatch(batch):
    """Expose deadline expiry without dispatching a task."""
    from app.batch_scheduler import tick
    batch['clock'][0]=batch['cfg']['deadline']+1;tick()
    assert batch['value']()['state']=='expired' and not records('task')


@pytest.mark.skipif(os.name == 'nt', reason='依赖未纳入 git 的旧 bridge/runner 脚本（import fcntl），用户 2026-11-24 决定 Windows 跳过')
def test_backup_preserves_batch_but_never_armed_authority(batch,tmp_path):
    """Restore batch business records without restoring armed batch or bridge authority."""
    root=Path(__file__).resolve().parents[1]
    spec=importlib.util.spec_from_file_location('batch_backup',root/'tools/state_cli.py')
    tools=importlib.util.module_from_spec(spec);spec.loader.exec_module(tools)
    from app.batch_scheduler import tick
    tick();tools.backup(batch['state'],tmp_path/'backup');tools.restore(tmp_path/'backup',tmp_path/'restored')
    assert not (tmp_path/'restored/config/test-batch.json').exists()
    assert not (tmp_path/'restored/config/dws-bridge.json').exists()
    counts,_=tools.validate_db(tmp_path/'restored/data/trial.sqlite3')
    assert counts['mvp_batch']==1
