"""Operator refresh policy used by the directory refresh runner.
Avoid unnecessary scans while a complete snapshot is fresh, retain manual review gates
and retire interrupted sync attempts under authorization protection. Never replay
commands or change delegate grants as part of directory refresh."""
from datetime import datetime, timezone, timedelta
from sqlalchemy import text
from app import enterprise_directory as d
from app.models import Session, Record, now
from app.service import unpack
from app.directory_provider import DirectoryError
from app.personal_policy import authorization_commit

async def refresh(reader):
    """Recover expired scans and refresh only when enabled, authorized and sufficiently stale."""
    with Session() as db:
        db.execute(text('BEGIN IMMEDIATE'))
        cfg, policy, user, ctl, cv = d.control(db)
        if not cv['enabled']:
            raise DirectoryError('DIRECTORY_DISPATCH_DISABLED')
        d._check_source(reader, cfg, cv)
        attempt = db.get(Record, cv['last_sync_id']) if cv.get('last_sync_id') else None
        av = unpack(attempt) if attempt else {}
        if cv.get('running_sync_id'):
            running = db.get(Record, cv['running_sync_id'])
            rv = unpack(running) if running else {}
            if not running or not rv.get('deadline_at'):
                raise DirectoryError('DIRECTORY_SYNC_FAILED')
            if datetime.fromisoformat(rv['deadline_at']) + timedelta(seconds=60) > datetime.now(timezone.utc):
                return {'state': 'running', 'code': 'DIRECTORY_SYNC_RUNNING'}
            # Expired scan cannot activate: sync checks this exact running ID
            # again under BEGIN IMMEDIATE before committing its complete result.
            rv.update(state='failed', finished_at=now(), code='DIRECTORY_SYNC_INTERRUPTED')
            d.m._cas(db, running, running.version, rv)
            cv['running_sync_id'] = None
            d.m._cas(db, ctl, ctl.version, cv)
            with authorization_commit(d.m.settings.state_dir):
                _, latest_policy, _ = d.context()
                if latest_policy['generation'] != policy['generation']:
                    raise DirectoryError('DIRECTORY_AUTHORIZATION_CHANGED')
                db.commit()
            av = rv
        if av.get('state') == 'review_required':
            return {'state': 'review_required', 'code': 'DIRECTORY_CHANGE_REVIEW_REQUIRED'}
        snapshot = db.get(Record, cv['current_snapshot_id']) if cv.get('current_snapshot_id') else None
        if snapshot and av.get('state') != 'failed':
            _, _, _, value = d.current(db, require_fresh=False)
            remaining = (d.effective_expiry(cv, value) - datetime.now(timezone.utc)).total_seconds()
            # Refresh in the second half of freshness to retain time for a bounded scan.
            if remaining > cv['max_age_seconds'] / 2:
                return {'state': 'fresh', 'refreshed': False}
    # sync rechecks authorization and serializes concurrent scans itself.
    try:
        return await d.sync(reader)
    except DirectoryError as error:
        if str(error) == 'DIRECTORY_SYNC_RUNNING':
            return {'state': 'running', 'code': str(error)}
        raise
