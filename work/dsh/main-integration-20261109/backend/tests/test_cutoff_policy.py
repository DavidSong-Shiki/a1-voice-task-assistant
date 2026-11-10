from datetime import datetime
import pytest
from test_dws_import import module

@pytest.mark.parametrize('timestamp,blocked',[
    ('2026-10-26T17:20:00+08:00',False),
    ('2026-10-26T17:20:01+08:00',True),
    ('2026-10-26T09:20:01+00:00',True),
    ('2026-10-31T18:00:00+08:00',False),
])
def test_workday_cutoff_uses_beijing_time(timestamp,blocked):
    from app.batch_contract import check_workday_cutoff
    from app.bridge_protocol import BridgeError
    for check in (module('batch_admin').check_workday_cutoff,check_workday_cutoff):
        if blocked:
            with pytest.raises((ValueError,BridgeError),match='BATCH_CUTOFF'):check(datetime.fromisoformat(timestamp))
        else:check(datetime.fromisoformat(timestamp))
