"""Test archive settings, active/history scopes and streaming CSV export (items 7-9).
The admin, employee and pilot fixtures provide shared temporary personal state;
raw synthetic tasks and requests exercise indexed and Python fallback paths.
Every task, request, attachment and audit row is synthetic; nothing is deployed,
no real task or message is created, and no frontend is touched.
Archive permissions, idempotency and CSV formula escaping must remain enforced.
"""
import csv
import io
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import text

from test_admin_center import admin
from test_employee_owner import employee
from test_leader_console import ok
from test_personal_pilot import pilot  # noqa: F401 - fixture re-export
from test_task_completion_trend import _force, _stored
from test_task_index_lists import _parity

A = '/api/v1/admin'
L = '/api/v1/leader'
E = '/api/v1/employee'
P = '/api/v1/demo-mvp'
TZ = ZoneInfo('Asia/Shanghai')


def _today():
    """Return today's Asia/Shanghai date for inclusive CSV date filters."""
    return datetime.now(TZ).date().isoformat()


def _archive_body(item):
    """Build a fresh idempotent archive payload from a task view or version."""
    version = item['version'] if isinstance(item, dict) else item
    return {'version': version, 'idempotency_key': uuid4().hex}


def _audit_values(kind='audit'):
    """Return unpacked audit records of the selected kind in the app organization."""
    from app import demo_mvp as m
    from app.models import Record, Session
    from app.service import unpack
    with Session() as db:
        rows = db.scalars(select_records(db, kind, m.ORG)).all()
        return [unpack(row) for row in rows]


def select_records(db, kind, organization_id):
    # Kept local so this module imports no app module at collection time.
    """Build an organization-scoped query without importing app models at collection time."""
    from sqlalchemy import select
    from app.models import Record
    return select(Record).where(Record.organization_id == organization_id,
                                Record.kind == kind)


def _raw_task(*, status='completed', title='合成归档任务', creator='pilot-owner',
              assignee=None, completed_at=None, cancelled_at=None,
              created_at=None, archived=False):
    """Insert one synthetic task through the real demo-mvp writer."""
    from app import demo_mvp as m
    from app.models import Session
    from app.service import unpack
    if assignee is None:
        assignee = {'id': 'employee-a', 'name': '合成员工',
                    'department': '合成部门'}
    if completed_at is None and status == 'completed':
        completed_at = m.now()
    with Session() as db:
        data = {
            'title': title,
            'assignee': assignee,
            'created_by': {'id': creator, 'name': '合成领导'},
            'due_at': None, 'no_due': True, 'status': status,
            'input_id': None, 'action_id': m.uid(),
            'confirmation_method': 'automatic_workbench',
            'progress_percent': 0, 'progress': [], 'reviews': [],
            'report_history': [], 'command_history': [],
        }
        if completed_at is not None:
            data['completed_at'] = completed_at
        if cancelled_at is not None:
            data['cancelled_at'] = cancelled_at
        if archived:
            data['archived_at'] = m.now()
            data['archived_by'] = {'id': 'synthetic-archiver', 'name': '合成归档人'}
        data.update(m._progress_projection(data))
        row = m._new(db, 'task', data)
        if created_at is not None:
            row.created_at = created_at
        value = m._view(row)
        db.commit()
        return value


def _seed_request(lab, *, archived=False, title='合成需求'):
    """Create a task_request assigned exactly like the fixture's own task."""
    from app import demo_mvp as m
    from app.models import Session
    base = lab['seed']()
    assignee = _stored(base['id'])[0]['assignee']
    with Session() as db:
        data = {
            'request_kind': 'request', 'title': title, 'assignee': assignee,
            'created_by': {'id': 'pilot-owner', 'name': '合成领导'},
            'due_at': None, 'no_due': True, 'status': 'open',
            'input_id': base.get('input_id') or m.uid(),
            'progress_percent': 0, 'progress': [], 'reviews': [],
            'report_history': [], 'command_history': [],
        }
        if archived:
            data['archived_at'] = m.now()
            data['archived_by'] = {'id': 'synthetic-archiver', 'name': '合成归档人'}
        data.update(m._progress_projection(data))
        row = m._new(db, 'task_request', data)
        value = m._view(row)
        db.commit()
        return value


def _csv(response):
    """Require a successful UTF-8 BOM export and return its bytes and parsed rows."""
    assert response.status_code == 200, response.text
    raw = response.content
    assert raw.startswith(b'\xef\xbb\xbf')
    text_body = raw.decode('utf-8-sig')
    return raw, list(csv.reader(io.StringIO(text_body)))


def _ids(rows):
    """Return exported record identifiers, excluding the CSV header."""
    return [row[0] for row in rows[1:]]


def _canon(value):
    """Serialize values deterministically for response parity comparisons."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def test_archive_setting_validation_audit_and_settings_preservation(admin):
    """Archive settings must validate versions/ranges, survive normal saves and emit audits."""
    _, client = admin
    current = ok(client.get(A + '/archive-settings'))
    assert current['version'] == 0
    assert current['auto_archive_days'] == 90 and current['enabled'] is True
    saved = ok(client.put(A + '/archive-settings',
                          json={'version': 0, 'auto_archive_days': 30}))
    assert saved['version'] == 1 and saved['auto_archive_days'] == 30
    # Saving the normal settings form must preserve the dedicated setting.
    changed = ok(client.put(A + '/settings', json={'version': 1, 'require_approval': True}))
    assert changed == {'saved': True, 'version': 2}
    current = ok(client.get(A + '/archive-settings'))
    assert current['version'] == 2 and current['auto_archive_days'] == 30
    settings = ok(client.get(A + '/settings'))
    assert settings['auto_archive_days'] == 30
    assert settings['editable']['auto_archive_days'] is False
    assert ok(client.put(A + '/archive-settings',
                         json={'version': 2, 'auto_archive_days': 365}))['auto_archive_days'] == 365
    off = ok(client.put(A + '/archive-settings',
                        json={'version': 3, 'auto_archive_days': None}))
    assert off['auto_archive_days'] is None and off['enabled'] is False
    for bad in (29, 366, 0):
        response = client.put(A + '/archive-settings',
                              json={'version': 4, 'auto_archive_days': bad})
        assert response.status_code == 422
        assert response.json()['error']['code'] == 'ADMIN_INVALID_FILTER'
    assert client.put(A + '/archive-settings',
                      json={'version': 4, 'auto_archive_days': '60'}).status_code == 422
    stale = client.put(A + '/archive-settings',
                       json={'version': 0, 'auto_archive_days': 30})
    assert stale.status_code == 409
    assert stale.json()['error']['code'] == 'ADMIN_VERSION_CONFLICT'
    actions = [item['action'] for item in _audit_values('admin_audit')]
    assert actions.count('archive_setting_saved') == 3


def test_archive_setting_requires_admin(pilot):
    """A personal login without admin access must be denied archive settings."""
    client, _ = pilot.login()
    response = client.get(A + '/archive-settings')
    assert response.status_code == 403
    assert response.json()['error']['code'] == 'ADMIN_NOT_ENABLED'


def test_admin_archive_restore_audit_and_not_archivable(admin):
    """Admin archive/restore must reject open tasks, deduplicate writes and audit changes."""
    pilot, client = admin
    identifier = _raw_task(status='open')['id']
    _, version = _stored(identifier)
    refused = client.post(A + '/tasks/' + identifier + '/archive',
                          json={'version': version, 'idempotency_key': uuid4().hex})
    assert refused.status_code == 409
    assert refused.json()['error']['code'] == 'TASK_NOT_ARCHIVABLE'
    _force(identifier, {'status': 'completed',
                        'completed_at': datetime.now(timezone.utc).isoformat()})
    _, version = _stored(identifier)
    key = uuid4().hex
    body = {'version': version, 'idempotency_key': key}
    first = ok(client.post(A + '/tasks/' + identifier + '/archive', json=body))
    assert first['archived'] is True
    assert first['item']['archived'] is True and first['item']['archived_at']
    value, _ = _stored(identifier)
    assert value['archived_by']['id'] == 'pilot-owner'
    assert ok(client.post(A + '/tasks/' + identifier + '/archive', json=body)) == first
    repeat_version = first['item']['version']
    repeated = ok(client.post(A + '/tasks/' + identifier + '/archive',
                              json={'version': repeat_version, 'idempotency_key': uuid4().hex}))
    assert repeated['item']['version'] == repeat_version
    assert repeated['archived'] is True
    restored = ok(client.post(A + '/tasks/' + identifier + '/restore',
                              json={'version': repeat_version, 'idempotency_key': uuid4().hex}))
    assert restored['archived'] is False and restored['item']['archived'] is False
    value, _ = _stored(identifier)
    assert 'archived_at' not in value and 'archived_by' not in value
    assert value['restored_by']['id'] == 'pilot-owner' and value.get('restored_at')
    actions = [item['action'] for item in _audit_values('admin_audit')]
    assert actions.count('task_archived') == 1
    assert actions.count('task_restored') == 1
    assert client.post(A + '/tasks/' + uuid4().hex + '/archive',
                       json={'version': 1, 'idempotency_key': uuid4().hex}).status_code == 404


def test_leader_archive_restore_permissions_and_idempotency(pilot):
    """Leaders may archive their own tasks idempotently and must reject foreign/stale writes."""
    client, _ = pilot.login()
    own = _raw_task()
    other = _raw_task(creator='other-leader')
    key = uuid4().hex
    body = _archive_body(own)
    first = ok(client.post(L + '/tasks/' + own['id'] + '/archive',
                           json={**body, 'idempotency_key': key}))
    assert first['archived'] is True and first['item']['id'] == own['id']
    assert ok(client.post(L + '/tasks/' + own['id'] + '/archive',
                          json={**body, 'idempotency_key': key})) == first
    value, _ = _stored(own['id'])
    assert value['archived_by']['id'] == 'pilot-owner'
    repeat_version = first['item']['version']
    repeated = ok(client.post(L + '/tasks/' + own['id'] + '/archive',
                              json={'version': repeat_version, 'idempotency_key': uuid4().hex}))
    assert repeated['item']['version'] == repeat_version
    refused = client.post(L + '/tasks/' + other['id'] + '/archive',
                          json={'version': other['version'], 'idempotency_key': uuid4().hex})
    assert refused.status_code == 404
    stale = client.post(L + '/tasks/' + own['id'] + '/restore',
                        json={'version': own['version'], 'idempotency_key': uuid4().hex})
    assert stale.status_code == 409 and stale.json()['error']['code'] == 'VERSION_CONFLICT'
    restored = ok(client.post(L + '/tasks/' + own['id'] + '/restore',
                              json={'version': repeat_version, 'idempotency_key': uuid4().hex}))
    assert restored['archived'] is False
    value, _ = _stored(own['id'])
    assert 'archived_at' not in value and value['restored_by']['id'] == 'pilot-owner'
    events = [item['event'] for item in _audit_values('audit')]
    assert events.count('task_archived') == 1
    assert events.count('task_restored') == 1


def test_employee_archive_restore_and_out_of_scope(employee):
    """Employees may archive/restore assigned tasks without gaining access to other tasks."""
    lab = employee
    client = lab['c']
    task = lab['seed']()
    _force(task['id'], {'status': 'completed', 'completed_at': (
        datetime.now(timezone.utc).isoformat())})
    other = lab['seed'](lab['other'])
    refused = client.post(E + '/tasks/' + other['id'] + '/archive',
                          json={'version': other['version'], 'idempotency_key': uuid4().hex})
    assert refused.status_code == 404

    _, version = _stored(task['id'])
    first = ok(client.post(E + '/tasks/' + task['id'] + '/archive',
                           json={'version': version, 'idempotency_key': uuid4().hex}))
    assert first['contract_version'] == 'employee.v1'
    assert first['archived'] is True and first['item'].get('archived_at')
    value, _ = _stored(task['id'])
    assert value['archived_by']['id'] == lab['own']
    repeat_version = first['item']['version']
    repeated = ok(client.post(E + '/tasks/' + task['id'] + '/archive',
                              json={'version': repeat_version, 'idempotency_key': uuid4().hex}))
    assert repeated['item']['version'] == repeat_version
    restored = ok(client.post(E + '/tasks/' + task['id'] + '/restore',
                              json={'version': repeat_version, 'idempotency_key': uuid4().hex}))
    assert restored['archived'] is False and not restored['item'].get('archived_at')
    value, _ = _stored(task['id'])
    assert 'archived_at' not in value and value['restored_by']['id'] == lab['own']
    events = [item['event'] for item in _audit_values('audit')]
    assert events.count('task_archived') == 1
    assert events.count('task_restored') == 1


def test_employee_lists_scope_and_fallback(employee, monkeypatch):
    """Employee task/request scopes must match on indexed and fallback paths."""
    from app import demo_mvp as m
    lab = employee
    active = lab['seed']()
    archived = lab['seed']()
    _force(archived['id'], {'archived_at': m.now()})
    default = _parity(lab['c'], E + '/tasks', monkeypatch)
    assert default['total'] == 2
    active_only = _parity(lab['c'], E + '/tasks?scope=active', monkeypatch)
    assert [item['id'] for item in active_only['items']] == [active['id']]
    history = _parity(lab['c'], E + '/tasks?scope=history', monkeypatch)
    assert [item['id'] for item in history['items']] == [archived['id']]
    open_request = _seed_request(lab)
    archived_request = _seed_request(lab, archived=True)
    request_default = _parity(lab['c'], E + '/requests', monkeypatch)
    assert request_default['total'] == 2
    request_active = _parity(lab['c'], E + '/requests?scope=active', monkeypatch)
    assert [item['id'] for item in request_active['items']] == [open_request['id']]
    request_history = _parity(lab['c'], E + '/requests?scope=history', monkeypatch)
    assert [item['id'] for item in request_history['items']] == [archived_request['id']]
    bad = lab['c'].get(E + '/tasks?scope=bogus')
    assert bad.status_code == 422 and bad.json()['error']['code'] == 'INVALID_TASK_FILTER'


def test_leader_list_scope_and_fallback(pilot, monkeypatch):
    """Leader active/history filters must match both paths and reject invalid scopes."""
    from app import demo_mvp as m
    client, _ = pilot.login()
    _raw_task(status='open', title='合成进行中')
    _raw_task(status='completed', title='合成历史', archived=True)
    default = _parity(client, L + '/tasks', monkeypatch)
    assert default['total'] == 2
    active = _parity(client, L + '/tasks?scope=active', monkeypatch)
    assert active['total'] == 1 and active['items'][0]['status'] == 'open'
    history = _parity(client, L + '/tasks?scope=history', monkeypatch)
    assert history['total'] == 1 and history['items'][0]['title'] == '合成历史'
    bad = client.get(L + '/tasks?scope=bogus')
    assert bad.status_code == 422 and bad.json()['error']['code'] == 'INVALID_TASK_FILTER'


def test_admin_list_scope_and_fallback(admin, monkeypatch):
    """Admin list rows and summaries must respect archive scope on both query paths."""
    from app import demo_mvp as m
    pilot, client = admin
    first = _raw_task(status='open', title='合成当前任务')['id']
    second = _raw_task(title='合成历史任务')['id']
    _force(second, {'status': 'completed', 'completed_at': m.now()})
    _, version = _stored(second)
    ok(client.post(A + '/tasks/' + second + '/archive',
                   json={'version': version, 'idempotency_key': uuid4().hex}))
    default = _parity(client, A + '/tasks?days=14', monkeypatch)
    assert default['total'] == 2 and default['summary']['created'] == 2
    active = _parity(client, A + '/tasks?days=14&scope=active', monkeypatch)
    assert [item['id'] for item in active['items']] == [first]
    assert active['summary']['created'] == 1
    history = _parity(client, A + '/tasks?days=14&scope=history', monkeypatch)
    assert [item['id'] for item in history['items']] == [second]
    bad = client.get(A + '/tasks?scope=bogus')
    assert bad.status_code == 422 and bad.json()['error']['code'] == 'INVALID_TASK_FILTER'


def test_archived_task_rejects_employee_writes(employee):
    """Archived tasks and requests must refuse progress, acknowledgement and replies."""
    from app import demo_mvp as m
    lab = employee
    client = lab['c']
    task = lab['seed']()
    _force(task['id'], {'archived_at': m.now()})
    _, version = _stored(task['id'])
    progress = client.post(E + '/tasks/' + task['id'] + '/progress', json={
        'version': version, 'idempotency_key': uuid4().hex,
        'content': '合成进度', 'notify': False})
    assert progress.status_code == 409
    assert progress.json()['error']['code'] == 'TASK_ARCHIVED'
    ack = client.post(E + '/tasks/' + task['id'] + '/ack', json={
        'version': version, 'idempotency_key': uuid4().hex})
    assert ack.status_code == 409
    assert ack.json()['error']['code'] == 'TASK_ARCHIVED'
    request = _seed_request(lab, archived=True)
    reply = client.post(E + '/requests/' + request['id'] + '/reply', json={
        'version': request['version'], 'idempotency_key': uuid4().hex,
        'content': '合成回复'})
    assert reply.status_code == 409
    assert reply.json()['error']['code'] == 'TASK_ARCHIVED'


def test_archived_task_rejects_leader_review_and_attachment(pilot):
    """Archived tasks must refuse leader acceptance and attachment deletion."""
    from app import demo_mvp as m
    client, _ = pilot.login()
    task = _raw_task(status='awaiting_acceptance', archived=True)
    review = client.post(P + '/tasks/' + task['id'] + '/review', json={
        'version': task['version'], 'idempotency_key': uuid4().hex,
        'decision': 'accept', 'reason': '合成验收'})
    assert review.status_code == 409
    assert review.json()['error']['code'] == 'TASK_ARCHIVED'
    removed = client.delete(L + '/tasks/' + task['id'] + '/attachments/' + str(uuid4()))
    assert removed.status_code == 409
    assert removed.json()['error']['code'] == 'TASK_ARCHIVED'


def test_history_scope_ignores_recency_window_and_pages(admin):
    """Archived history stays browsable after the admin 1-14 day window."""
    from app import demo_mvp as m
    pilot, client = admin
    now = datetime.now(timezone.utc)
    old = _raw_task(title='合成远古历史', status='completed',
                    created_at=(now - timedelta(days=40)).isoformat(),
                    archived=True)['id']
    second = _raw_task(title='合成较早历史', status='completed',
                       created_at=(now - timedelta(days=30)).isoformat(),
                       archived=True)['id']
    third = _raw_task(title='合成新历史', status='completed',
                      created_at=(now - timedelta(days=20)).isoformat(),
                      archived=True)['id']
    fresh = _raw_task(status='open', title='合成当前任务')['id']
    history = ok(client.get(A + '/tasks?days=7&scope=history&page_size=2'))
    assert history['summary']['created'] == 3
    assert history['total'] == 3
    first_page = [item['id'] for item in history['items']]
    assert len(first_page) == 2 and old not in first_page
    assert first_page == [third, second]
    rest = ok(client.get(A + '/tasks?days=7&scope=history&page_size=2&page=2'))
    assert [item['id'] for item in rest['items']] == [old]
    assert rest['summary']['created'] == 3
    current = ok(client.get(A + '/tasks?days=7&scope=all&page_size=100'))
    assert fresh in {item['id'] for item in current['items']}
    assert old not in {item['id'] for item in current['items']}
    assert current['summary']['created'] == 1


def test_overview_completion_rate_is_created_in_window(admin):
    """Completion rate must use tasks created in the window, separate from completion counts."""
    from app import demo_mvp as m
    pilot, client = admin
    now = datetime.now(timezone.utc)
    done = _raw_task(status='completed', created_at=now.isoformat())['id']
    _force(done, {'status': 'completed', 'completed_at': now.isoformat()})
    _raw_task(status='open', created_at=now.isoformat())
    _raw_task(status='completed', created_at=(now - timedelta(days=90)).isoformat())
    payload = ok(client.get(A + '/overview?days=7'))
    stats = payload['stats']
    assert stats['tasks_created'] == 2
    assert stats['tasks_completed_created_in_window'] == 1
    assert stats['completion_rate'] == 50.0
    assert stats['completion_rate_basis'] == 'created_in_window_status_completed'
    assert stats['completion_basis'] == 'completed_at'
    assert stats['tasks_completed'] >= 1


def test_overview_completion_rate_empty_window_is_none(admin):
    """An empty creation window must return no completion rate rather than zero percent."""
    pilot, client = admin
    payload = ok(client.get(A + '/overview?days=1'))
    assert payload['stats']['tasks_created'] == 0
    assert payload['stats']['completion_rate'] is None
    assert payload['stats']['tasks_completed_created_in_window'] == 0


def test_cancelled_at_is_the_archive_clock_and_index_column(admin):
    """Cancellation time must reach the index and drive archive age despite recent updates."""
    from app import archive_job, task_index
    from app.models import Session
    from sqlalchemy import text
    pilot, client = admin
    now = datetime.now(timezone.utc)
    identifier = _raw_task(status='cancelled', title='合成取消任务')['id']
    _force(identifier, {'status': 'cancelled',
                        'cancelled_at': (now - timedelta(days=120)).isoformat(),
                        'updated_at': now.isoformat()})
    with Session() as db:
        indexed = db.execute(text(
            'SELECT cancelled_at FROM task_index WHERE record_id=:id'),
            {'id': identifier}).scalar()
        result = archive_job.run(db, days=90, now_at=now, apply=True)
    assert indexed == (now - timedelta(days=120)).isoformat()
    assert result['archived'] == 1
    value, _ = _stored(identifier)
    assert value['archived_by']['id'] == 'system:auto_archive'


def test_scheduled_archive_never_goes_back_before_effective_at(admin):
    """Scheduled archival must leave completions before its activation time untouched."""
    from app import archive_job
    from app.models import Session
    pilot, client = admin
    now = datetime.now(timezone.utc)
    saved = ok(client.put(A + '/archive-settings',
                          json={'version': 0, 'auto_archive_days': 90}))
    assert saved['auto_archive_effective_at']
    older = _raw_task(title='合成启用前完成')['id']
    _force(older, {'status': 'completed',
                   'completed_at': (now - timedelta(days=200)).isoformat()})
    with Session() as db:
        result = archive_job.run(db, now_at=now, apply=True)
    assert result['enabled'] is True and result['effective_missing'] is False
    assert result['archived'] == 0
    assert not _stored(older)[0].get('archived_at')


def test_employee_and_request_lists_support_keyset_pages(employee):
    """Task and request keyset pages must cover records without duplicate identifiers."""
    lab = employee
    seeded = [lab['seed']() for _ in range(3)]
    first = ok(lab['c'].get(E + '/tasks?limit=2'))
    assert len(first['items']) == 2 and first['has_more'] is True
    assert first['complete'] is False
    assert first['next_created'] and first['next_id']
    cursor = {'after_created': first['next_created'], 'after_id': first['next_id']}
    second = ok(lab['c'].get(E + '/tasks', params={'limit': 2, **cursor}))
    ids = [item['id'] for item in first['items'] + second['items']]
    assert len(ids) == len(set(ids)) == 3
    assert {item['id'] for item in first['items']} <= {item['id'] for item in seeded}
    assert second['has_more'] is False and second['next_id'] is None
    request = _seed_request(lab)
    other = _seed_request(lab, title='合成第二条需求')
    paged = ok(lab['c'].get(E + '/requests?limit=1'))
    assert paged['has_more'] is True and paged['page_size'] == 1
    rest = ok(lab['c'].get(E + '/requests', params={
        'limit': 1, 'after_created': paged['next_created'],
        'after_id': paged['next_id']}))
    assert {request['id'], other['id']} <= {paged['items'][0]['id'], rest['items'][0]['id']}


def test_auto_archive_boundaries_and_off(admin):
    """Only tasks older than the archive threshold qualify, and disabling prevents writes."""
    from app import archive_job
    from app.models import Session
    pilot, client = admin
    now = datetime.now(timezone.utc)
    identifiers = [_raw_task(title='合成归档' + str(index))['id']
                   for index in range(3)]
    # Eligibility is strictly older than the threshold; exactly 90 days must stay active.
    for identifier, days in zip(identifiers, (89, 90, 91)):
        _force(identifier, {'status': 'completed',
                            'completed_at': (now - timedelta(days=days)).isoformat()})
    with Session() as db:
        dry = archive_job.run(db, days=90, now_at=now, apply=False)
    assert dry['enabled'] is True and dry['apply'] is False
    assert dry['archived'] == 1
    with Session() as db:
        applied = archive_job.run(db, days=90, now_at=now, apply=True)
    assert applied['archived'] == 1 and applied['apply'] is True
    values = [_stored(identifier)[0] for identifier in identifiers]
    assert [bool(value.get('archived_at')) for value in values] == [False, False, True]
    assert values[2]['archived_by']['id'] == 'system:auto_archive'
    events = [item for item in _audit_values('audit')
              if item.get('event') == 'tasks_auto_archived']
    assert events and events[-1]['details']['archived'] == 1
    ok(client.put(A + '/archive-settings', json={'version': 0, 'auto_archive_days': None}))
    older = _raw_task(title='合成更早归档')['id']
    _force(older, {'status': 'completed',
                   'completed_at': (now - timedelta(days=100)).isoformat()})
    with Session() as db:
        disabled = archive_job.run(db, now_at=now, apply=True)
    assert disabled['enabled'] is False and disabled['archived'] == 0
    value, _ = _stored(older)
    assert 'archived_at' not in value


def test_auto_archive_skips_conflict(admin, monkeypatch):
    """A concurrent version change must skip one candidate while archiving the other."""
    from app import archive_job, task_index, demo_mvp as m
    from app.models import Session
    pilot, client = admin
    identifiers = [_raw_task(title='合成冲突' + str(index))['id'] for index in range(2)]
    now = datetime.now(timezone.utc)
    for identifier in identifiers:
        _force(identifier, {'status': 'completed',
                            'completed_at': (now - timedelta(days=100)).isoformat()})
    # Inject the conflict after candidate selection to exercise the optimistic-lock write guard.
    original = task_index.load_records
    fired = {'done': False}

    def flaky(db, ids, *args, **kwargs):
        """Load candidate rows and inject one version conflict before the archive write."""
        rows = original(db, ids, *args, **kwargs)
        if rows and not fired['done']:
            fired['done'] = True
            db.execute(text('UPDATE records SET version=version+1 WHERE id=:id'),
                       {'id': rows[0].id})
        return rows

    monkeypatch.setattr(task_index, 'load_records', flaky)
    with Session() as db:
        result = archive_job.run(db, days=90, now_at=now, apply=True, batch_size=2)
    assert result['archived'] == 1 and result['skipped'] == 1
    archived = [identifier for identifier in identifiers
                if _stored(identifier)[0].get('archived_at')]
    assert len(archived) == 1
    skipped = [identifier for identifier in identifiers if identifier not in archived]
    assert len(skipped) == 1
    events = [item for item in _audit_values('audit')
              if item.get('event') == 'tasks_auto_archived']
    assert events and events[-1]['details']['skipped'] == 1


def test_csv_admin_bom_header_escaping_and_scoping(admin):
    """Admin CSV must include scoped tasks, neutralize formulas and record bounded audit data."""
    from app import task_export
    pilot, client = admin
    first = _raw_task(title='=SUM(A1:B1)')['id']
    second = _raw_task(title='合成普通任务')['id']
    other = _raw_task(creator='other-leader', assignee={
        'id': 'employee-b', 'name': '合成他人', 'department': '其他部门'})
    response = client.get(A + '/export/tasks.csv?from=' + _today() + '&to=' + _today())
    raw, rows = _csv(response)
    assert rows[0] == task_export.HEADER
    assert len(rows) == 4
    assert {first, second, other['id']} <= set(_ids(rows))
    # Spreadsheet programs must treat formula-like titles as text rather than executable cells.
    formula = next(row for row in rows[1:] if row[0] == first)
    assert formula[2] == "'=SUM(A1:B1)"
    disposition = response.headers['content-disposition']
    assert "filename*=UTF-8''" in disposition
    audits = [item for item in _audit_values('admin_audit')
              if item['action'] == 'export_tasks_csv']
    assert audits and audits[-1]['details']['count'] == 3
    assert set(audits[-1]['details']) == {'role', 'scope', 'from', 'to', 'count'}
    assert client.get(A + '/export/tasks.csv').status_code == 200


def test_csv_leader_scope_and_range(pilot):
    """Leader CSV must contain only owned tasks and enforce valid date ranges."""
    client, _ = pilot.login()
    own = _raw_task(title='合成本人任务')
    _raw_task(creator='other-leader', title='合成他人任务')
    response = client.get(L + '/tasks.csv?from=' + _today() + '&to=' + _today())
    _, rows = _csv(response)
    assert own['id'] in _ids(rows) and len(_ids(rows)) == 1
    missing = client.get(L + '/tasks.csv?to=' + _today())
    assert missing.status_code == 422 and missing.json()['error']['code'] == 'EXPORT_RANGE_REQUIRED'
    reversed_range = client.get(L + '/tasks.csv?from=' + _today() + '&to=2025-01-01')
    assert reversed_range.status_code == 422
    assert reversed_range.json()['error']['code'] == 'INVALID_DATE_FILTER'
    too_large = client.get(L + '/tasks.csv?from=2025-01-01&to=2026-01-01')
    assert too_large.status_code == 422
    assert too_large.json()['error']['code'] == 'EXPORT_RANGE_TOO_LARGE'
    allowed = client.get(L + '/tasks.csv?from=2025-01-01&to=2025-12-31')
    assert allowed.status_code == 200
    audits = [item for item in _audit_values('audit')
              if item.get('event') == 'tasks_exported']
    assert any(item['details']['count'] == 1 for item in audits)


def test_csv_employee_scope_and_streaming(employee):
    """Employee streaming CSV must export only assigned tasks and audit the actual count."""
    from app import demo_mvp as m
    lab = employee
    own = lab['seed']()
    other = lab['seed'](lab['other'])
    response = lab['c'].get(E + '/tasks.csv?from=' + _today() + '&to=' + _today())
    raw, rows = _csv(response)
    assert raw.startswith(b'\xef\xbb\xbf')
    assert rows[0][0] == '编号'
    identifiers = _ids(rows)
    assert identifiers == [own['id']]
    assert other['id'] not in identifiers
    audits = [item for item in _audit_values('audit')
              if item.get('event') == 'tasks_exported']
    assert audits and audits[-1]['details']['count'] == 1
    assert audits[-1]['details']['role'] == 'employee'


def test_csv_keyset_pages_and_fallback(admin, monkeypatch):
    """CSV pagination must preserve tied-time rows on both indexed and fallback paths."""
    from app import task_export, task_index
    pilot, client = admin
    identifiers = [_raw_task(title='合成分页' + str(index))['id']
                   for index in range(5)]
    stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    for identifier in identifiers:
        _force(identifier, {}, created_at=stamp)
    # Small pages and equal timestamps force identifier tie-breaking across CSV batches.
    monkeypatch.setattr(task_export, 'PAGE', 2)
    _, rows = _csv(client.get(A + '/export/tasks.csv?from=' + _today() + '&to=' + _today()))
    assert len(rows) == 6
    assert sorted(_ids(rows)) == sorted(identifiers)
    monkeypatch.setattr(task_index, 'available', lambda *args, **kwargs: False)
    _, fallback = _csv(client.get(A + '/export/tasks.csv?from=' + _today() + '&to=' + _today()))
    assert sorted(_ids(fallback)) == sorted(identifiers)
