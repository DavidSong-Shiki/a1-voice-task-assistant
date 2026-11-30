"""Test indexed candidate selection for leader, employee and admin lists (items 5-6).
The employee/admin fixtures seed mixed synthetic data in temporary personal state.
The index only narrows candidates: leader_console.own_rows, employee_api.owned
and admin_center._task_records retain final permission checks, including grants.
Both paths must match byte for byte, with missing/empty-index fallbacks and fixed
query counts; admin audit totals must remain exact above 5000 rows.
"""
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import event, insert, text

from test_admin_center import admin, grant, make_task  # noqa: F401 - fixture re-exports
from test_employee_owner import employee  # noqa: F401 - fixture re-export
from test_leader_console import ok
from test_personal_pilot import pilot  # noqa: F401 - fixture re-export
from test_task_completion_trend import _force, _stored

P = '/api/v1/demo-mvp'
E = '/api/v1/employee'
L = '/api/v1/leader'
A = '/api/v1/admin'


def _canon(value):
    """Serialize responses deterministically for exact comparison."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _switch(monkeypatch, enabled):
    """Force the task_index candidate path on or off for the next requests."""
    from app import task_index
    monkeypatch.setattr(task_index, 'available', lambda db, organization_id: enabled)


def _traffic(engine, call):
    """Run call() and return (result, executed SQL statements)."""
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        """Capture normalized SQL statements emitted during the measured call."""
        statements.append(' '.join(statement.split()))

    event.listen(engine, 'before_cursor_execute', record)
    try:
        return call(), statements
    finally:
        event.remove(engine, 'before_cursor_execute', record)


def _parity(client, path, monkeypatch):
    """Assert both paths return the same JSON, and prove that each one ran."""
    from app.models import engine

    # Response equality alone cannot prove the optimized path ran; inspect SQL for each branch.
    _switch(monkeypatch, True)
    indexed, statements = _traffic(engine, lambda: ok(client.get(path)))
    _switch(monkeypatch, False)
    legacy, plain = _traffic(engine, lambda: ok(client.get(path)))
    assert _canon(indexed) == _canon(legacy), path
    assert any('FROM task_index' in item for item in statements), path
    assert not any('FROM task_index' in item for item in plain), path
    return indexed


def _seed_mixed(lab):
    """One task per index dimension, a request, and a foreign-organization row."""
    from app import demo_mvp as m
    from app.models import Record, Session

    own = lab['own']
    tasks = {name: lab['seed'](lab['other'] if name == 'other_assignee' else own)
             for name in ('open', 'other_assignee', 'done', 'in_progress', 'returned',
                          'awaiting', 'other_source', 'not_synthetic', 'acceptance',
                          'other_creator', 'no_identity')}
    _force(tasks['done']['id'], {'status': 'completed', 'completed_at': m.now(),
                                 'reviews': [{'decision': 'accept', 'reason': '合成验收',
                                              'updated_at': m.now()}]})
    _force(tasks['in_progress']['id'], {'status': 'in_progress'})
    _force(tasks['returned']['id'], {'status': 'returned', 'returned_at': m.now()})
    _force(tasks['awaiting']['id'], {'status': 'awaiting_acceptance',
                                     'reviews': [{'decision': 'accept', 'reason': '合成验收',
                                                  'updated_at': m.now()}]})
    _force(tasks['other_source']['id'], {'source_kind': 'text_dispatch'})
    _force(tasks['not_synthetic']['id'], {'synthetic': False})
    _force(tasks['acceptance']['id'], {'acceptance_run_id': 'synthetic-run'})
    _force(tasks['other_creator']['id'], {'created_by': {'id': 'someone-else',
                                                         'name': '合成他人'}})
    _force(tasks['no_identity']['id'], {'assignee': {'id': own, 'name': '合成员工'}})

    # A task_request through the documented confirm flow (mixed kinds).
    report = ok(lab['pilot'].draft(lab['c'], text='请合成本人汇报合成进度。')[0])
    request = ok(lab['c'].post(P + '/inputs/' + report['id'] + '/confirm', json={
        'version': report['version'], 'manual_text_usable': True,
        'idempotency_key': uuid4().hex,
        'actions': [{'action_id': report['actions'][0]['action_id'], 'category': 'report',
                     'title': '合成汇报请求', 'assignee_id': own,
                     'no_due': True, 'notify': False}],
    }))['results'][0]['resource_id']

    assignee = _stored(tasks['open']['id'])[0]['assignee']
    with Session() as db:
        other_org = Record(organization_id='other-org', kind='task', version=1,
                           data=m.dump({'source_kind': m.SOURCE, 'synthetic': True,
                                        'status': 'open',
                                        'created_by': {'id': 'pilot-owner', 'name': '合成领导'},
                                        'assignee': assignee}),
                           created_at=m.now())
        db.add(other_org)
        db.commit()
        other_org_id = other_org.id
    return {'tasks': tasks, 'request': request, 'other_org': other_org_id}


def test_leader_and_employee_lists_are_identical_on_both_paths(employee, monkeypatch):
    """Mixed task/request lists must preserve role visibility on indexed and legacy paths."""
    from app import demo_mvp as m, task_index
    from app.models import Session

    lab = employee
    seeded = _seed_mixed(lab)
    tasks, request = seeded['tasks'], seeded['request']
    with Session() as db:
        assert task_index.available(db, m.ORG) is True  # real probe, populated index

    leader = lab['pilot'].login()[0]
    listing = _parity(leader, L + '/tasks?page_size=100', monkeypatch)
    visible = {item['id'] for item in listing['items']}
    assert visible == {tasks[name]['id'] for name in tasks} - {
        tasks['other_source']['id'], tasks['other_creator']['id']} | {request}
    assert seeded['other_org'] not in visible
    assert listing['total'] == len(visible)
    _parity(leader, L + '/tasks?status=completed&page_size=100', monkeypatch)
    _parity(leader, L + '/tasks?kind=report&page_size=100', monkeypatch)

    owned = _parity(lab['c'], E + '/tasks', monkeypatch)
    mine = {item['id'] for item in owned['items']}
    assert mine == {tasks[name]['id'] for name in
                    ('open', 'done', 'in_progress', 'returned', 'awaiting',
                     'not_synthetic', 'other_creator')}
    assert owned['total'] == len(mine)
    _parity(lab['c'], E + '/tasks?status=completed', monkeypatch)

    requests = _parity(lab['c'], E + '/requests', monkeypatch)
    assert [item['id'] for item in requests['items']] == [request]
    assert requests['complete'] is True and requests['total'] == 1


def test_delegate_grant_employee_keeps_the_python_permission_check(employee, monkeypatch):
    """Revoked delegate context must lose visibility even when the index still returns a candidate."""
    from app import demo_mvp as m, employee_api, task_index
    from app.delegate_grant import actor_id
    from app.models import Session

    lab = employee
    task = lab['seed']()
    organization = lab['pilot'].cfg['organization_id']
    delegate = actor_id(organization, 'OTHER-SYNTHETIC-USER')
    _force(task['id'], {'created_by': {'id': delegate, 'name': '合成委托领导'},
                        'two_person_actor': delegate})
    user = {'id': lab['own'], 'name': '合成员工', 'role': 'employee',
            'identity_organization_id': organization,
            'access_scope': 'delegated_owner_recipient', 'leader_actor': delegate}
    # Keep the assignee unchanged while changing the live grant context to isolate authorization.
    revoked = {**user, 'leader_actor': actor_id(organization, 'ANOTHER-SYNTHETIC-USER')}

    def listing(db, who):
        """Return canonical task views permitted for the supplied employee context."""
        return [_canon(employee_api.view(row)) for row in employee_api.tasks(db, who)]

    with Session() as db:
        assert task_index.available(db, m.ORG) is True
        indexed, indexed_denied = listing(db, user), listing(db, revoked)
        _switch(monkeypatch, False)
        legacy, legacy_denied = listing(db, user), listing(db, revoked)

    assert len(indexed) == 1, 'the grant holder sees the task it created'
    assert indexed == legacy, 'both paths agree for a delegate-grant employee'
    # The index pre-filter still returns the row for the revoked grant; owned() rejects it.
    assert indexed_denied == legacy_denied == []


def test_admin_task_list_is_identical_on_both_paths(admin, monkeypatch):
    """Admin task filters and summaries must match between indexed and legacy reads."""
    from app import demo_mvp as m, task_index
    from app.models import Session

    lab, client = admin
    with Session() as db:
        assert task_index.available(db, m.ORG) is True
    first = make_task(lab, client, assignee='employee-a', title='合成甲任务')
    second = make_task(lab, client, assignee='employee-a', title='合成乙任务')
    _force(second, {'status': 'completed', 'completed_at': m.now(),
                    'reviews': [{'decision': 'accept', 'reason': '合成验收',
                                 'updated_at': m.now()}],
                    'assignee': {'id': 'employee-b', 'name': '合成员工乙',
                                 'department': '合成部门', 'identity_evidence': 'dingtalk_readonly',
                                 'identity_organization_id': m.ORG}})
    report = ok(lab.draft(client, text='请合成本人汇报合成进度。')[0])
    request = ok(client.post(P + '/inputs/' + report['id'] + '/confirm', json={
        'version': report['version'], 'manual_text_usable': True,
        'idempotency_key': uuid4().hex,
        'actions': [{'action_id': report['actions'][0]['action_id'], 'category': 'report',
                     'title': '合成汇报请求', 'assignee_id': 'employee-c',
                     'no_due': True, 'notify': False}],
    }))['results'][0]['resource_id']

    listing = _parity(client, A + '/tasks?page_size=100', monkeypatch)
    assert {item['id'] for item in listing['items']} == {first, second, request}
    assert listing['total'] == 3 and listing['summary']['created'] == 3
    _parity(client, A + '/tasks?status=completed&page_size=100', monkeypatch)
    _parity(client, A + '/tasks?department=&query=合成&page_size=100', monkeypatch)


def test_audit_totals_stay_exact_above_five_thousand_rows(admin):
    """Audit totals/pages must include row 5001; exports must report the limit explicitly.
    Item 6: /audit used to cut at 5000 rows without reporting it.
    """
    from app import demo_mvp as m
    from app.admin_center import AUDIT, ORG
    from app.models import Record, Session, engine, uid

    lab, client = admin
    start = datetime.now(timezone.utc) - timedelta(days=3)
    seeded = [(uid(), (start + timedelta(minutes=index)).isoformat()) for index in range(5001)]
    rows = [{'id': identifier, 'organization_id': ORG, 'kind': AUDIT, 'dedup': None,
             'version': 1, 'created_at': at,
             'data': m.canonical({'action': 'synthetic-audit', 'summary': '合成记录 ' + str(index),
                                  'actor': {'id': 'pilot-owner', 'name': '合成领导'},
                                  'target_id': None, 'details': {'index': index}})}
            for index, (identifier, at) in enumerate(seeded)]
    with Session() as db:
        db.execute(insert(Record), rows)
        db.commit()
    with engine.connect() as conn:
        expected = conn.execute(
            text('SELECT COUNT(*) FROM records WHERE organization_id = :org AND kind = :kind'),
            {'org': ORG, 'kind': AUDIT}).scalar_one()
    assert expected == len(seeded) == 5001

    listing = ok(client.get(A + '/audit?category=admin&page_size=100'))
    assert listing['total'] == expected
    assert len(listing['items']) == 100
    assert listing['items'][0]['id'] == seeded[-1][0]  # newest first
    oldest = ok(client.get(A + '/audit?category=admin&page_size=100&page=51'))
    assert oldest['total'] == expected
    assert [item['id'] for item in oldest['items']] == [seeded[0][0]]

    export = client.get(A + '/audit.csv?category=admin')
    assert export.status_code == 413
    assert export.json()['error']['code'] == 'ADMIN_EXPORT_TOO_LARGE'
    assert export.json()['error']['details']['total'] == expected


def test_missing_task_index_table_falls_back_to_the_python_path(employee):
    """Dropping the index table must preserve list results through the Python fallback."""
    from app import demo_mvp as m, task_index
    from app.models import Session, engine

    lab = employee
    task = lab['seed']()
    indexed = ok(lab['c'].get(E + '/tasks'))
    with engine.begin() as conn:
        conn.exec_driver_sql('DROP TABLE task_index')
    try:
        with Session() as db:
            assert task_index.available(db, m.ORG) is False
        fallback = ok(lab['c'].get(E + '/tasks'))
        assert _canon(fallback) == _canon(indexed)
        assert [item['id'] for item in fallback['items']] == [task['id']]
    finally:
        task_index.ensure_task_index(engine)
    # The re-created table stays empty until the rebuild tool runs; reads keep working.
    assert [item['id'] for item in ok(lab['c'].get(E + '/tasks'))['items']] == [task['id']]


def test_installed_but_empty_index_keeps_the_python_path(employee):
    """An empty index must use the legacy path rather than hiding existing records."""
    from app import demo_mvp as m, task_index
    from app.models import Session, engine

    lab = employee
    task = lab['seed']()
    indexed = ok(lab['c'].get(E + '/tasks'))
    with engine.begin() as conn:
        conn.exec_driver_sql('DELETE FROM task_index')
    with Session() as db:
        assert task_index.available(db, m.ORG) is False
    fallback = ok(lab['c'].get(E + '/tasks'))
    assert _canon(fallback) == _canon(indexed)
    assert [item['id'] for item in fallback['items']] == [task['id']]


def test_query_count_does_not_grow_with_the_task_count(employee):
    """Increasing task count must not add per-task SQL queries to employee lists."""
    from app import demo_mvp as m, task_index
    from app.models import Session, engine

    lab = employee
    [lab['seed']() for _ in range(2)]
    with Session() as db:
        assert task_index.available(db, m.ORG) is True
    small, small_statements = _traffic(engine, lambda: ok(lab['c'].get(E + '/tasks')))
    [lab['seed']() for _ in range(38)]
    large, large_statements = _traffic(engine, lambda: ok(lab['c'].get(E + '/tasks')))
    assert len(small['items']) == 2 and len(large['items']) == 40
    assert len(large_statements) == len(small_statements), (small_statements, large_statements)
    # One availability probe, one candidate query and one IN-load, whatever the
    # row count is: nothing here runs per task.
    assert sum(item.startswith('SELECT 1 FROM task_index') for item in large_statements) == 1
    assert sum(item.startswith('SELECT record_id FROM task_index') for item in large_statements) == 1
    assert sum(' FROM records WHERE records.id IN ' in item for item in large_statements) == 1


def test_shadow_check_still_detects_index_drift(employee):
    """Removing one index row must produce a shadow mismatch identifying the missing task."""
    from app import task_index
    from app.models import Session
    from sqlalchemy import text

    lab = employee
    kept, dropped = lab['seed'](), lab['seed']()
    leader = {'id': 'pilot-owner', 'name': '合成领导', 'role': 'leader'}
    with Session() as db:
        # shadow_check must compare the Python path with the index, not the
        # index with itself, or a drifted index would go unnoticed.
        assert task_index.shadow_check(db, leader)['identical'] is True
        db.execute(text('DELETE FROM task_index WHERE record_id = :record_id'),
                   {'record_id': dropped['id']})
        db.commit()
        drifted = task_index.shadow_check(db, leader)
    assert drifted['identical'] is False
    assert drifted['missing_from_index'] == [dropped['id']]
    assert sorted(drifted['python_ids']) == sorted([kept['id'], dropped['id']])
    assert kept['id'] in drifted['index_ids']
