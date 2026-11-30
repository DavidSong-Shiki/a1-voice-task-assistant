"""Streaming task CSV export shared by the leader, employee and admin APIs.
The body opens its own Session: FastAPI >= 0.106 closes yield-dependency sessions
before StreamingResponse iteration, so the request session must never be reused.
Keyset pages use (created_at, record_id) through task_index or the records fallback.
The unchanged Python permission post-filter decides which rows a role may see."""
import csv
import io
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi.responses import StreamingResponse
from sqlalchemy import and_, or_, select

from app import demo_mvp as m
from app import task_index
from app.models import Record, Session
from app.service import unpack

TZ = ZoneInfo('Asia/Shanghai')
PAGE = 200
MAX_DAYS = 365
HEADER = ['编号', '类型', '任务', '状态', '创建人', '执行人', '部门',
          '创建时间', '截止时间', '完成时间', '归档时间', '验收次数', '附件数']
STATUS_LABELS = {'open': '待处理', 'in_progress': '进行中', 'returned': '待补全',
                 'awaiting_acceptance': '待验收', 'completed': '已完成',
                 'cancelled': '已取消'}
ROLE_LABELS = {'leader': '领导', 'employee': '员工', 'admin': '管理'}


def boundary(value, end=False):
    """Parse an Asia/Shanghai calendar date (or aware ISO instant)."""
    if value is None:
        return None
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        try:
            return datetime.fromisoformat(value).replace(tzinfo=TZ) + (
                timedelta(days=1, microseconds=-1) if end else timedelta())
        except ValueError:
            m.fail('INVALID_DATE_FILTER')
    return m.aware(value)


def prepare(user, role, *, scope='all', date_from=None, date_to=None):
    """Validate export parameters before the response starts streaming."""
    if role not in ROLE_LABELS:
        raise ValueError('task_export: unsupported role %r' % role)
    if role == 'leader':
        m._workspace(user)
    archived = m.scope_archived(scope)
    lower = boundary(date_from)
    upper = boundary(date_to, True)
    if lower and upper and lower > upper:
        m.fail('INVALID_DATE_FILTER')
    if role != 'admin':
        if lower is None or upper is None:
            m.fail('EXPORT_RANGE_REQUIRED', 422)
        if upper - lower > timedelta(days=MAX_DAYS):
            m.fail('EXPORT_RANGE_TOO_LARGE', 422)
    params = {
        'role': role,
        'scope': scope,
        'archived': archived,
        'created_from': lower.astimezone(timezone.utc).isoformat() if lower else None,
        'created_to': upper.astimezone(timezone.utc).isoformat() if upper else None,
        'from_label': lower.astimezone(TZ).date().isoformat() if lower else '全部',
        'to_label': upper.astimezone(TZ).date().isoformat() if upper else '全部',
        'archive_user_id': user['id'] if role in ('leader', 'employee') else None,
        'archive_org': role == 'admin',
        'creator_id': None,
        'assignee_id': None,
        'identity_evidence': None,
        'identity_organization_id': None,
    }
    if role == 'leader':
        params['creator_id'] = user['id']
    elif role == 'employee':
        params['assignee_id'] = user['id']
        params['identity_evidence'] = 'dingtalk_readonly'
        params['identity_organization_id'] = user.get('identity_organization_id')
    return params


def _allowed(role, user):
    """Build the role-specific permission post-filter for loaded export candidates."""
    if role == 'leader':
        return lambda value: (value.get('source_kind') == m.SOURCE
                              and value.get('created_by', {}).get('id') == user['id'])
    if role == 'employee':
        from app.employee_api import owned
        return lambda value: owned(value, user)
    return lambda value: (value.get('source_kind') == m.SOURCE
                          and not value.get('acceptance_run_id'))


def _attachment_counts(db):
    """Count linked attachment records per task in the current organization."""
    counts = {}
    rows = db.scalars(select(Record).where(Record.organization_id == m.ORG,
                                          Record.kind == 'task_attachment'))
    for row in rows:
        value = unpack(row)
        if value.get('state') == 'linked':
            counts[value['task_id']] = counts.get(value['task_id'], 0) + 1
    return counts


def _page(db, params, after):
    """One raw candidate page: [(created_at, record_id)] plus loaded rows."""
    kinds = ('task', 'task_request')
    creator = params.get('creator_id')
    assignee = params.get('assignee_id')
    if task_index.available(db, m.ORG):
        pairs = task_index.select_page(
            db, organization_id=m.ORG, kinds=kinds, source_kind=m.SOURCE,
            creator_id=creator, assignee_id=assignee,
            exclude_acceptance=params['role'] != 'leader',
            assignee_identity_evidence=params.get('identity_evidence'),
            assignee_identity_organization_id=params.get('identity_organization_id'),
            archived=params['archived'], archive_user_id=params.get('archive_user_id'),
            archive_org=params.get('archive_org', False),
            created_from=params['created_from'],
            created_to=params['created_to'], after=after, limit=PAGE)
        if not pairs:
            return [], []
        ids = [record_id for _, record_id in pairs]
        return pairs, list(task_index.load_records(db, ids))
    stmt = select(Record).where(Record.organization_id == m.ORG,
                                Record.kind.in_(kinds))
    if params['created_from'] is not None:
        stmt = stmt.where(Record.created_at >= params['created_from'])
    if params['created_to'] is not None:
        stmt = stmt.where(Record.created_at <= params['created_to'])
    if after is not None:
        stmt = stmt.where(or_(Record.created_at < after[0],
                              and_(Record.created_at == after[0], Record.id > after[1])))
    rows = list(db.scalars(stmt.order_by(Record.created_at.desc(), Record.id).limit(PAGE)))
    return [(row.created_at, row.id) for row in rows], rows


def _cell(value):
    """Prefix spreadsheet formula initiators so exported text is not executed as a formula."""
    text = '' if value is None else str(value)
    return "'" + text if text[:1] in ('=', '+', '-', '@', '\t', '\r') else text


def _rows(db, params, user):
    """Yield authorized CSV rows while advancing through raw keyset candidate pages."""
    allowed = _allowed(params['role'], user)
    want_archived = params['archived']
    attachments = _attachment_counts(db)
    after = None
    while True:
        pairs, rows = _page(db, params, after)
        if not pairs:
            return
        # Advance on raw candidates even when every row fails the permission filter.
        after = pairs[-1]
        for row in rows:
            value = unpack(row)
            if value.get('source_kind') != m.SOURCE:
                continue
            mark = (m.archive_org_mark(value) if params['role'] == 'admin'
                    else m.archive_mark(value, user))
            if want_archived is not None and (mark is not None) != want_archived:
                continue
            if not allowed(value):
                continue
            assignee = value.get('assignee') or {}
            kind = 'execution' if row.kind == 'task' else value.get('request_kind') or 'request'
            yield [
                row.id,
                kind,
                value.get('title'),
                STATUS_LABELS.get(value.get('status'), value.get('status')),
                (value.get('created_by') or {}).get('name'),
                assignee.get('name'),
                assignee.get('department') or value.get('department'),
                row.created_at,
                value.get('due_at'),
                value.get('completed_at'),
                (mark or {}).get('at'),
                len(value.get('reviews') or []),
                attachments.get(row.id, 0),
            ]


def _audit(db, user, params, count):
    """Record the number of exported rows through the appropriate role audit helper."""
    details = {'role': params['role'], 'scope': params['scope'],
               'from': params['from_label'], 'to': params['to_label'], 'count': count}
    if params['role'] == 'admin':
        from app import admin_center
        admin_center._audit(db, user, 'export_tasks_csv',
                            f"导出任务 {count} 项", None, details)
    else:
        m._audit(db, 'tasks_exported', user, None, details)


def chunks(params, user):
    """Yield the CSV body; the Session is opened here, not by the request."""
    count = 0
    out = io.StringIO()
    out.write('\ufeff')
    writer = csv.writer(out, lineterminator='\r\n')
    writer.writerow(HEADER)
    with Session() as db:
        try:
            yield out.getvalue().encode('utf-8')
            out.seek(0)
            out.truncate(0)
            for row in _rows(db, params, user):
                writer.writerow([_cell(item) for item in row])
                count += 1
                if out.tell() > 32 * 1024:
                    yield out.getvalue().encode('utf-8')
                    out.seek(0)
                    out.truncate(0)
            if out.tell():
                yield out.getvalue().encode('utf-8')
        # Audit rows produced even if streaming stops before the export completes.
        finally:
            _audit(db, user, params, count)
            db.commit()


def response(params, user):
    """Build the downloadable CSV streaming response with a date-labelled filename."""
    filename = (f"A1-{ROLE_LABELS[params['role']]}任务-"
                f"{params['from_label']}-{params['to_label']}.csv")
    return StreamingResponse(
        chunks(params, user), media_type='text/csv; charset=utf-8',
        headers={'Content-Disposition': "attachment; filename*=UTF-8''" + quote(filename),
                 'Cache-Control': 'no-store'})
