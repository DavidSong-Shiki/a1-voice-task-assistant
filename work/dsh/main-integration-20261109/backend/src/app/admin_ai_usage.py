"""Read-only admin aggregates over the existing model attempt ledger.
The admin center registers this route with its administrator dependency.
Read the budget SQLite file without migration; report usage in Shanghai days."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import Depends
from fastapi.responses import JSONResponse

from app import admin_center as admin, live_model_budget as budget
from app.demo_mvp import ORG
from app.models import Record, Session
from app.service import unpack

BEIJING = ZoneInfo('Asia/Shanghai')


def _totals():
    """Return a fresh counter set with integer micro-CNY cost units."""
    return {'calls': 0, 'tokens': 0, 'cost_micro_cny': 0, 'unknown_calls': 0}


def _attempt(row):
    """Validate one ledger attempt and return its timestamp and accountable usage counters."""
    at = datetime.fromisoformat(row['started_at'])
    if at.tzinfo is None or row['state'] not in ('settled', 'unknown', 'reserved'):
        raise ValueError('invalid attempt')
    if not isinstance(row['recording_id'], str) or not row['recording_id']:
        raise ValueError('invalid source')
    if type(row['held_micro_cny']) is not int or row['held_micro_cny'] < 0:
        raise ValueError('invalid cost')
    usage = json.loads(row['usage_json']) if row['usage_json'] is not None else None
    if usage is not None:
        if not isinstance(usage, dict) or any(type(usage.get(k)) is not int or usage[k] < 0
                for k in ('prompt_tokens', 'completion_tokens', 'total_tokens')):
            raise ValueError('invalid usage')
    # Reserved and unknown attempts count as calls, but their holds are not settled spend.
    settled = row['state'] == 'settled'
    if settled and usage is None:
        raise ValueError('missing usage')
    # Legacy ledgers have no pricing_json column; never migrate them on read.
    if 'pricing_json' in row.keys() and row['pricing_json'] is not None:
        pricing = json.loads(row['pricing_json'])
        if not isinstance(pricing, dict) or any(type(pricing.get(k)) is not int or pricing[k] < 0
                for k in ('in_cents', 'out_cents')):
            raise ValueError('invalid pricing')
    return at, {'calls': 1, 'tokens': usage['total_tokens'] if settled else 0,
                'cost_micro_cny': row['held_micro_cny'] if settled else 0,
                'unknown_calls': int(not settled)}


def _member(db, recording_id):
    """Resolve a ledger source to its creator, with a placeholder for missing records."""
    text = recording_id.startswith('text-command:')
    identifier = recording_id[len('text-command:'):] if text else recording_id.split(':retry', 1)[0]
    row = db.get(Record, identifier)
    if row is None or row.organization_id != ORG or row.kind != ('text_command' if text else 'leader_recording'):
        return {'id': None, 'name': '已删除的记录'}
    creator = unpack(row).get('created_by') or {}
    identifier = creator.get('id')
    return {'id': identifier, 'name': creator.get('name') or identifier or '已删除的记录'}


def _add(target, counts):
    """Accumulate counter fields shared by the target and source."""
    for key in target.keys() & counts.keys():
        target[key] += counts[key]


def register(app, admin_user):
    """Register the read-only AI usage endpoint with the supplied admin dependency."""
    @app.get('/api/v1/admin/ai-usage')
    def ai_usage(days: str = '30', user=Depends(admin_user)):
        """Aggregate valid attempts into Shanghai-day, source, and member usage summaries."""
        if days not in ('7', '30', '90'):
            admin._problem('INVALID_RANGE', 400)
        days = int(days)

        def response(value):
            """Return usage JSON with caching disabled."""
            return JSONResponse(value, headers={'Cache-Control': 'no-store'})

        def unavailable(reason):
            """Return an explicit unavailable reason for the requested reporting range."""
            return response({'available': False, 'reason': reason, 'days': days})

        state = getattr(getattr(app.state, 'recording_analyzer', None), 'budget_state', None)
        if state is None:
            return unavailable('NO_LIVE_MODEL')
        file = budget.path(state)
        try:
            if not file.exists():
                return unavailable('LEDGER_MISSING')
            # Read-only URI mode also prevents creating a missing ledger as an empty database.
            connection = sqlite3.connect('file:' + quote(str(file.resolve())) + '?mode=ro', uri=True, timeout=2)
            try:
                connection.row_factory = sqlite3.Row
                columns = {row['name'] for row in connection.execute('PRAGMA table_info(attempts)')}
                required = ['recording_id', 'state', 'held_micro_cny', 'usage_json', 'started_at']
                if not set(required) <= columns:
                    return unavailable('LEDGER_UNREADABLE')
                selected = required + (['pricing_json'] if 'pricing_json' in columns else [])
                rows = connection.execute('SELECT ' + ','.join(selected) + ' FROM attempts').fetchall()
            finally:
                connection.close()
        except (sqlite3.Error, OSError, ValueError):
            return unavailable('LEDGER_UNREADABLE')

        now = datetime.now(timezone.utc)
        # Bucket by the business timezone rather than the host timezone or UTC date.
        today = now.astimezone(BEIJING).date()
        first = today - timedelta(days=days - 1)
        month = today.replace(day=1)
        daily = {str(first + timedelta(days=i)): {'date': str(first + timedelta(days=i)), **_totals()}
                 for i in range(days)}
        totals = {key: _totals() for key in ('today', 'month', 'range')}
        sources = {key: {'source': key, 'calls': 0, 'tokens': 0, 'cost_micro_cny': 0}
                   for key in ('recording', 'text')}
        members, owners, skipped = {}, {}, 0
        with Session() as db:
            for row in rows:
                try:
                    at, counts = _attempt(row)
                    day = at.astimezone(BEIJING).date()
                except (ValueError, TypeError, OverflowError):
                    skipped += 1
                    continue
                if at > now:
                    continue
                if day == today:
                    _add(totals['today'], counts)
                if month <= day <= today:
                    _add(totals['month'], counts)
                if not first <= day <= today:
                    continue
                _add(totals['range'], counts)
                _add(daily[str(day)], counts)
                source = 'text' if row['recording_id'].startswith('text-command:') else 'recording'
                _add(sources[source], counts)
                owner_key = row['recording_id'] if source == 'text' else row['recording_id'].split(':retry', 1)[0]
                if owner_key not in owners:
                    owners[owner_key] = _member(db, row['recording_id'])
                owner = owners[owner_key]
                member = members.setdefault(owner['id'], {**owner, 'calls': 0, 'tokens': 0, 'cost_micro_cny': 0})
                _add(member, counts)
        return response({'available': True, 'currency': 'CNY', 'days': days, 'timezone': 'Asia/Shanghai',
                         'totals': totals, 'daily': list(daily.values()),
                         'by_member': sorted(members.values(), key=lambda item: (-item['cost_micro_cny'], -item['calls']))[:50],
                         'by_source': list(sources.values()), 'generated_at': now.isoformat(), 'skipped_rows': skipped})
