import asyncio
from datetime import datetime, timedelta, timezone
import pytest
from test_enterprise_directory_author import pilot, Reader, grant, sync
from sqlalchemy import select

@pytest.fixture(autouse=True)
def modules(pilot):
    global d, refresh, DirectoryError, Session, Record, unpack
    from app import enterprise_directory as d
    from app.directory_refresh import refresh
    from app.directory_provider import DirectoryError
    from app.models import Session, Record
    from app.service import unpack

def age(hours):
    with Session() as db:
        ctl=d.row_control(db);cv=unpack(ctl);row=db.get(Record,cv['current_snapshot_id']);v=unpack(row)
        v['synced_at']=(datetime.now(timezone.utc)-timedelta(hours=hours)).isoformat()
        v['expires_at']=(datetime.fromisoformat(v['synced_at'])+timedelta(days=1)).isoformat()
        d.m._cas(db,row,row.version,v);db.commit()

def run(pilot, **kw):
    return asyncio.run(refresh(Reader(pilot.cfg['organization_id'],**kw)))

def test_fresh_skips_network_and_expiring_refreshes(pilot):
    grant(pilot);sync(pilot)
    def forbidden():raise AssertionError('fresh directory must not scan')
    assert run(pilot,hook=forbidden)=={'state':'fresh','refreshed':False}
    age(13);assert run(pilot)['state']=='fresh'
    with Session() as db:assert d.status(db)['state']=='fresh'

def test_expired_recovers_without_tasks_or_notifications(pilot):
    grant(pilot);sync(pilot);age(25)
    c=pilot.login()[0];assert c.get('/api/v1/leader/employees').status_code==503
    with Session() as db:before=[(r.id,r.data) for r in db.scalars(select(Record)) if not r.kind.startswith('leader_directory') and r.kind!='audit']
    assert run(pilot)['state']=='fresh'
    assert c.get('/api/v1/leader/employees').status_code==200
    with Session() as db:assert before==[(r.id,r.data) for r in db.scalars(select(Record)) if not r.kind.startswith('leader_directory') and r.kind!='audit']

def test_failed_scan_retries_and_disabled_never_scans(pilot):
    grant(pilot);sync(pilot);age(13)
    with pytest.raises(DirectoryError):run(pilot,fail=True)
    assert run(pilot)['state']=='fresh'
    grant(pilot,enabled=False)
    with pytest.raises(DirectoryError,match='DISPATCH_DISABLED'):run(pilot)

def test_review_is_not_overridden_by_scheduler(pilot):
    grant(pilot);sync(pilot);age(13)
    assert run(pilot,remove={'synthetic-u2'})['state']=='review_required'
    assert run(pilot)=={'state':'review_required','code':'DIRECTORY_CHANGE_REVIEW_REQUIRED'}
    with Session() as db:
        with pytest.raises(DirectoryError,match='CHANGE_REVIEW_REQUIRED'):d.current(db)

def test_running_then_abandoned_scan_recovers(pilot):
    grant(pilot);sync(pilot)
    with Session() as db:
        ctl=d.row_control(db);cv=unpack(ctl)
        row=d.m._new(db,d.KINDS[1],{'state':'running','deadline_at':(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat()})
        cv.update(running_sync_id=row.id,last_sync_id=row.id);d.m._cas(db,ctl,ctl.version,cv);db.commit();ident=row.id
    assert run(pilot)['state']=='running'
    with Session() as db:
        row=db.get(Record,ident);v=unpack(row);v['deadline_at']=(datetime.now(timezone.utc)-timedelta(minutes=2)).isoformat();d.m._cas(db,row,row.version,v);db.commit()
    assert run(pilot)['state']=='fresh'
    with Session() as db:assert unpack(db.get(Record,ident))['code']=='DIRECTORY_SYNC_INTERRUPTED'
