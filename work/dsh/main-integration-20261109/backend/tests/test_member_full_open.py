"""Test full-open directory member login and identity-scoped task access.
The members fixture supplies a paginated fake directory and fallback profiles.
All identities, directories, policies, and outbox rows use isolated synthetic state.
No provider, DingTalk API, or worker is contacted; member task and inbox access
must remain scoped to the current identity across auth, leader, employee, and admin APIs.
"""
import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import select

from test_personal_pilot import pilot
from test_leader_console import ok
from test_task_attachments import upload
from app_visibility_fake import visibility_fake  # noqa: F401

A = '/api/v1/admin'
E = '/api/v1/employee'
L = '/api/v1/leader'
D = '/api/v1/demo-mvp'
OWNER_NATIVE = None
PEOPLE = [
    ('MEMBER-A', '合成成员甲'),
    ('MEMBER-B', '合成成员乙'),
    ('MEMBER-C', '合成成员丙'),
]


@pytest.fixture
def members(pilot):
    """Build isolated member identities, a fake directory, and an app with fallback profiles."""
    from app import demo_mvp as m, enterprise_directory as d

    people = [(pilot.cfg['owner_user_id'], '合成本人')] + PEOPLE

    class Directory:
        """Supply synthetic department and member pages without contacting the directory service."""
        evidence_kind = 'dingtalk_readonly'
        organization_id = pilot.cfg['organization_id']

        async def children(self, parent):
            """Expose one synthetic department beneath the root only."""
            return [{'dept_id': 2, 'parent_id': 1, 'name': '合成部门'}] if parent == '1' else []

        async def members(self, department, cursor):
            """Return one synthetic directory member per page with a next cursor."""
            values = ([{'userid': userid, 'name': name, 'dept_id_list': [2], 'active': True}
                       for userid, name in people] if department == '2' else [])
            return {'list': values[cursor:cursor + 1], 'has_more': cursor + 1 < len(values),
                    'next_cursor': cursor + 1 if cursor + 1 < len(values) else None}

    # Only the fake directory uses the production-shaped evidence path; all identities remain synthetic.
    d.authorize_all(authorization_ref='synthetic:member-full-open', synthetic=False)
    asyncio.run(d.sync(Directory()))

    class Profile:
        """Provide unavailable-profile responses so directory names remain the display fallback."""
        async def get(self, cfg, ctl, *, fallback):
            """Return an unavailable profile using the caller-supplied display name."""
            return {'nickname': None, 'display_name': fallback, 'avatar_url': None,
                    'source': 'unavailable', 'synced_at': None, 'fallback_reason': 'PROFILE_UNAVAILABLE'}

    pilot.app = m.build_app(instance_id=m.settings.instance_id,
                            personal_code_resolver=pilot.resolver,
                            employee_profile_provider=Profile())
    ids = {userid: d.stable_id('user', pilot.cfg['organization_id'], userid)
           for userid, _name in people}
    return {'pilot': pilot, 'ids': ids, 'owner': ids[pilot.cfg['owner_user_id']]}


def login(lab, native):
    """Log in as the requested native identity and return the authenticated client."""
    cfg = lab['pilot'].cfg
    lab['pilot'].identity = {'organization_id': cfg['organization_id'], 'user_id': native}
    client, response = lab['pilot'].login()
    assert response.status_code == 200, response.text
    return client


def attempt(lab, native, *, organization=None):
    """Attempt a fresh login for an identity or organization without requiring success."""
    cfg = lab['pilot'].cfg
    lab['pilot'].identity = {'organization_id': organization or cfg['organization_id'],
                             'user_id': native}
    client, boot = lab['pilot'].bootstrap()
    return client, client.post('/api/v1/auth/dingtalk', json={
        'code': 'synthetic-code-' + uuid4().hex, 'login_nonce': boot['login_nonce']})


def set_policy(lab, identifier, enabled=True):
    """Persist an explicit member policy under the synthetic administrator's scope."""
    from app.admin_center import _cfg_scope, _policy_row, _save_policy
    from app import demo_mvp as m
    with m.Session() as db:
        cfg, _ctl, scope = _cfg_scope()
        row = _policy_row(db, identifier)
        _save_policy(db, cfg, scope, {'id': 'pilot-owner', 'name': '合成管理员'}, identifier, {
            'enabled': enabled, 'role': 'employee', 'view_scope': 'self',
            'dispatch_scope': 'assigned', 'note': 'synthetic full-open fixture'}, row)
        db.commit()


def assign(client, assignee, title):
    """Create a no-deadline assignment using current roster and authorization revisions."""
    people = ok(client.get(L + '/employees?page_size=100'))
    revisions = {k: people[k] for k in ('roster_revision', 'authorization_revision')}
    response = ok(client.post(L + '/assignments', json={
        'idempotency_key': uuid4().hex, 'title': title, 'assignee_id': assignee,
        'no_due': True, **revisions}))
    return response['resource_id'], response


def notices(**match):
    """Return persisted synthetic notice payloads matching every requested field."""
    from app import demo_mvp as m
    from app.models import Record, Session
    from app.service import unpack
    with Session() as db:
        rows = db.scalars(select(Record).where(Record.kind == 'mvp_notice')).all()
        values = [unpack(row) for row in rows]
    return [value for value in values if all(value.get(k) == v for k, v in match.items())]


def test_member_login_scope_labels_and_closed_surfaces(members):
    """Expose member scope labels and own resources while refusing admin and push surfaces."""
    lab = members
    a = lab['ids']['MEMBER-A']
    client = login(lab, 'MEMBER-A')
    session = ok(client.get('/api/v1/auth/session'))
    assert session['user']['id'] == a and session['user']['role'] == 'member'
    assert session['user']['access_scope'] == 'member' and session['user']['member_id'] == a
    assert session['user']['name'] == '合成成员甲' and session['user']['department'] == '合成部门'
    assert session['organization']['name'] == '企业通讯录'
    assert 'simulation' not in session and 'simulation' not in ok(client.get('/api/v1/auth/config'))
    assert ok(client.get('/healthz')).get('simulation') is None
    assert session['capabilities']['can_open_admin'] is False

    config = ok(client.get(L + '/config'))
    assert config['user']['role'] == 'member'
    assert config['scope']['visibility'] == 'created_by_current_member'
    assert 'simulation' not in config

    owner = login(lab, lab['pilot'].cfg['owner_user_id'])
    assert ok(owner.get('/api/v1/auth/session'))['user']['role'] == 'leader'

    from test_leader_console import recording
    from test_text_dispatch import post_text
    recording(owner)
    post_text(owner, '请合成成员乙完成合成检查，不设截止时间。')
    for path in (L + '/recordings', L + '/text-commands'):
        assert ok(client.get(path))['items'] == []

    for path in (A + '/overview', D + '/config',
                 L + '/push/status', L + '/push/receipts'):
        response = client.get(path)
        assert response.status_code == 403, (path, response.status_code, response.text)
        assert response.json()['error']['code'] == 'FEATURE_DISABLED'


def test_member_login_refused_absent_synthetic_disabled_and_other_corp(members, monkeypatch):
    """Reject absent identities, synthetic directory snapshots, disabled members, and other organizations."""
    lab = members
    from app import enterprise_directory as d

    _client, response = attempt(lab, 'NOT-IN-DIRECTORY')
    assert response.status_code == 403 and response.json()['error']['code'] == 'IDENTITY_NOT_ALLOWED'

    original = d.current

    def synthetic(db, **kwargs):
        """Flag the current fake directory snapshot as synthetic to exercise login rejection."""
        cfg, user, ctl, value = original(db, **kwargs)
        value = dict(value)
        value['synthetic'] = True
        return cfg, user, ctl, value

    with monkeypatch.context() as patch:
        patch.setattr(d, 'current', synthetic)
        _client, response = attempt(lab, 'MEMBER-A')
    assert response.status_code == 403 and response.json()['error']['code'] == 'IDENTITY_NOT_ALLOWED'

    set_policy(lab, lab['ids']['MEMBER-A'], enabled=False)
    _client, response = attempt(lab, 'MEMBER-A')
    assert response.status_code == 403 and response.json()['error']['code'] == 'IDENTITY_NOT_ALLOWED'

    _client, response = attempt(lab, 'MEMBER-A', organization='OTHER-CORP')
    assert response.status_code == 403 and response.json()['error']['code'] == 'IDENTITY_NOT_ALLOWED'


def test_member_session_revoked_after_disable_and_directory_absence(members, monkeypatch):
    """Recheck active sessions against member policy and current directory presence."""
    lab = members
    from app import enterprise_directory as d

    identifier = lab['ids']['MEMBER-A']
    client = login(lab, 'MEMBER-A')
    assert ok(client.get(E + '/session'))['user']['id'] == identifier

    set_policy(lab, identifier, enabled=False)
    for path in ('/api/v1/auth/session', E + '/session'):
        response = client.get(path)
        assert response.status_code == 401 and response.json()['error']['code'] == 'AUTH_REQUIRED'
    _client, response = attempt(lab, 'MEMBER-A')
    assert response.status_code == 403

    set_policy(lab, identifier, enabled=True)
    client = login(lab, 'MEMBER-A')
    assert ok(client.get('/api/v1/auth/session'))['user']['id'] == identifier

    original = d.current

    def without_member(db, **kwargs):
        """Remove the current member from a copied directory snapshot to simulate lost access."""
        cfg, user, ctl, value = original(db, **kwargs)
        payload = dict(value['payload'])
        payload['employees'] = {k: v for k, v in payload['employees'].items() if k != identifier}
        value = {**value, 'payload': payload}
        return cfg, user, ctl, value

    with monkeypatch.context() as patch:
        patch.setattr(d, 'current', without_member)
        response = client.get('/api/v1/auth/session')
    assert response.status_code == 401 and response.json()['error']['code'] == 'AUTH_REQUIRED'


def test_scope_isolation_between_two_members(members):
    """Restrict task mutations and attachments to the appropriate creator or assignee scope."""
    lab = members
    a = lab['ids']['MEMBER-A']
    b = lab['ids']['MEMBER-B']
    c = lab['ids']['MEMBER-C']
    ca = login(lab, 'MEMBER-A')
    cb = login(lab, 'MEMBER-B')

    a_to_b, _ = assign(ca, b, '甲派给乙')
    b_to_a, _ = assign(cb, a, '乙派给甲')
    b_to_c, _ = assign(cb, c, '乙派给丙')

    cc = login(lab, 'MEMBER-C')
    # The assignee may read an attachment; creator-only deletion must remain protected.
    attachment_url, staged = upload(ca, L, {'id': a_to_b})
    assert staged.status_code == 200, staged.text
    assert ca.get(attachment_url).content
    assert cb.get(attachment_url).content
    assert cb.delete(attachment_url).status_code == 404
    assert cc.get(attachment_url).status_code == 404
    assert cc.delete(attachment_url).status_code == 404
    _, denied_upload = upload(cc, L, {'id': a_to_b})
    assert denied_upload.status_code == 404, denied_upload.text

    mine = ok(ca.get(L + '/tasks'))
    assert mine['total'] == 1 and mine['items'][0]['id'] == a_to_b
    assert ca.get(L + '/tasks/' + b_to_a).status_code == 404
    assert ca.post(L + '/tasks/' + b_to_a + '/archive', json={
        'version': 1, 'idempotency_key': uuid4().hex}).status_code == 404
    assert ca.post(L + '/tasks/' + b_to_a + '/restore', json={
        'version': 1, 'idempotency_key': uuid4().hex}).status_code == 404
    review_response = ca.post(L + '/tasks/' + b_to_a + '/review', json={
        'version': 1, 'decision': 'accept', 'reason': '越权验收', 'idempotency_key': str(uuid4())})
    assert review_response.status_code == 404, review_response.text
    assert ca.get(L + '/tasks/' + b_to_a + '/messages/receipts/' + str(uuid4())).status_code == 404
    assert ca.get(L + '/tasks/' + b_to_a + '/review-receipts/' + str(uuid4())).status_code == 404
    message_response = ca.post(L + '/tasks/' + b_to_a + '/messages', json={
        'version': 1, 'idempotency_key': str(uuid4()), 'kind': 'supplemental_instruction',
        'content': '不应送达'})
    assert message_response.status_code == 404, message_response.text
    assert ca.get(L + '/tasks/' + b_to_c).status_code == 404

    incoming = ok(ca.get(E + '/tasks'))
    assert incoming['total'] == 1 and incoming['items'][0]['id'] == b_to_a
    assert ca.get(E + '/tasks/' + a_to_b).status_code == 404
    assert ca.post(E + '/tasks/' + a_to_b + '/progress', json={
        'version': 1, 'idempotency_key': uuid4().hex, 'content': '越权进度'}).status_code == 404

    assert ok(cb.get(L + '/tasks'))['items'][0]['id'] in (b_to_a, b_to_c)
    assert ok(cb.get(L + '/tasks'))['total'] == 2
    assert cb.get(L + '/tasks/' + a_to_b).status_code == 404
    assert ok(cb.get(E + '/tasks'))['items'][0]['id'] == a_to_b
    assert cb.get(E + '/tasks/' + b_to_a).status_code == 404
    assert ok(ca.get(L + '/tasks/' + a_to_b))['id'] == a_to_b


def test_member_leader_inbox_remains_own_scope(members):
    """Allow leader inbox reads and receipts only for the member's own notice IDs."""
    lab = members
    b = lab['ids']['MEMBER-B']
    ca = login(lab, 'MEMBER-A')
    cb = login(lab, 'MEMBER-B')
    task_id, _ = assign(ca, b, '成员工作台消息范围')
    submit_for_review(cb, ok(cb.get(E + '/tasks/' + task_id)))

    mine = ok(ca.get(L + '/messages'))
    own = next(item for item in mine['items'] if item['task_id'] == task_id)
    employee = ok(cb.get(E + '/messages'))
    foreign = next(item for item in employee['items'] if item['task_id'] == task_id)
    assert own['id'] != foreign['id']
    assert all(item['id'] != foreign['id'] for item in mine['items'])

    key = str(uuid4())
    read = ok(ca.post(L + '/messages/bulk', json={
        'idempotency_key': key, 'revision': mine['revision'], 'action': 'read',
        'ids': [own['id']]}))
    assert next(item for item in read['items'] if item['id'] == own['id'])['read'] is True
    receipt = ok(ca.get(L + '/messages/bulk-receipts/' + key))
    assert receipt['state'] == 'committed' and receipt['role'] == 'leader'
    denied = ca.post(L + '/messages/bulk', json={
        'idempotency_key': uuid4().hex, 'revision': read['revision'], 'action': 'read',
        'ids': [foreign['id']]})
    assert denied.status_code == 404, denied.text


def test_member_mutual_assignment_and_assignee_validation(members):
    """Allow member assignments to valid recipients and reject unknown or disabled assignees."""
    lab = members
    a = lab['ids']['MEMBER-A']
    b = lab['ids']['MEMBER-B']
    c = lab['ids']['MEMBER-C']
    owner = lab['owner']
    ca = login(lab, 'MEMBER-A')

    task_id, response = assign(ca, b, '成员互相派发')
    assert response['resource_id'] == task_id
    task = ok(ca.get(L + '/tasks/' + task_id))
    assert task['created_by']['id'] == a and task['assignee']['id'] == b
    assert not task.get('two_person_actor') and not task.get('trial_pair')

    owner_task, _ = assign(ca, owner, '成员派给所有者')
    assert ok(ca.get(L + '/tasks/' + owner_task))['assignee']['id'] == owner

    response = ca.post(L + '/assignments', json={
        'idempotency_key': uuid4().hex, 'title': '不存在成员', 'assignee_id': 'dt-user-' + '0' * 64,
        'no_due': True, **{k: ok(ca.get(L + '/employees'))[k]
                           for k in ('roster_revision', 'authorization_revision')}})
    assert response.status_code == 404, response.text

    set_policy(lab, c, enabled=False)
    response = ca.post(L + '/assignments', json={
        'idempotency_key': uuid4().hex, 'title': '停用成员', 'assignee_id': c, 'no_due': True,
        **{k: ok(ca.get(L + '/employees'))[k]
           for k in ('roster_revision', 'authorization_revision')}})
    assert response.status_code == 409
    assert response.json()['error']['code'] == 'ADMIN_MEMBER_NOT_ASSIGNABLE'


@pytest.mark.usefixtures('visibility_fake')
def test_owner_and_delegate_behaviour_unchanged(members):
    """Preserve owner and delegate roles while enforcing policy disable and grant revocation."""
    lab = members
    a = lab['ids']['MEMBER-A']
    b = lab['ids']['MEMBER-B']
    c = lab['ids']['MEMBER-C']
    owner = login(lab, lab['pilot'].cfg['owner_user_id'])
    from test_admin_center import grant as enable_admin
    enable_admin(lab['pilot'])
    assert ok(owner.get('/api/v1/auth/session'))['user']['role'] == 'leader'
    assert ok(owner.get(L + '/config'))['scope']['visibility'] == 'created_by_current_leader'
    assert owner.get(L + '/recordings').status_code == 200

    granted = ok(owner.post(A + '/members/' + a + '/delegate/grant', json={
        'version': 0, 'idempotency_key': uuid4().hex}))
    assert granted['item']['is_delegate'] is True and granted['item']['login_enabled'] is True

    delegate = login(lab, 'MEMBER-A')
    session = ok(delegate.get('/api/v1/auth/session'))
    assert session['user']['access_scope'] == 'delegated_owner_recipient'
    assert ok(delegate.get(E + '/session'))['user']['id'] == a
    assert delegate.get(A + '/overview').status_code == 403
    assert delegate.get(L + '/recordings').status_code == 200
    response = delegate.post(L + '/assignments', json={
        'idempotency_key': uuid4().hex, 'title': '负责人越界派发', 'assignee_id': b,
        'no_due': True, **{k: ok(delegate.get(L + '/employees'))[k]
                           for k in ('roster_revision', 'authorization_revision')}})
    dispatched = ok(response)
    assert ok(delegate.get(L + '/tasks/' + dispatched['resource_id']))['assignee']['id'] == b

    # An ordinary member is not subject to the owner/delegate pair restriction
    # even while a delegate grant exists.
    other = login(lab, 'MEMBER-B')
    member_task, _ = assign(other, c, '成员不受负责人范围限制')
    member_value = ok(other.get(L + '/tasks/' + member_task))
    assert member_value['assignee']['id'] == c
    assert not member_value.get('two_person_actor') and not member_value.get('trial_pair')

    # Behaviour change: an admin 停用 also stops an existing delegate session.
    set_policy(lab, a, enabled=False)
    assert delegate.get('/api/v1/auth/session').status_code == 401
    set_policy(lab, a, enabled=True)
    assert ok(delegate.get('/api/v1/auth/session'))['user']['access_scope'] == 'delegated_owner_recipient'

    revoked = ok(owner.post(A + '/members/' + a + '/delegate/revoke', json={
        'version': granted['item']['delegate_version'], 'idempotency_key': uuid4().hex,
        'handover_mode': 'keep'}))
    assert revoked['item']['login_enabled'] is True
    assert delegate.get('/api/v1/auth/session').status_code == 401
    again = login(lab, 'MEMBER-A')
    assert ok(again.get('/api/v1/auth/session'))['user']['role'] == 'member'


@pytest.mark.usefixtures('visibility_fake')
def test_directory_page_is_integer_and_member_not_limited_by_another_delegate(members):
    """Return integer page numbers without narrowing ordinary members to another delegate's scope."""
    lab = members
    a = lab['ids']['MEMBER-A']
    b = lab['ids']['MEMBER-B']
    c = lab['ids']['MEMBER-C']
    owner = login(lab, lab['pilot'].cfg['owner_user_id'])
    from test_admin_center import grant as enable_admin
    enable_admin(lab['pilot'])
    ok(owner.post(A + '/members/' + a + '/delegate/grant', json={
        'version': 0, 'idempotency_key': uuid4().hex}))

    delegate = login(lab, 'MEMBER-A')
    restricted = ok(delegate.get(L + '/employees?page_size=100'))
    assert restricted['page'] == 1 and isinstance(restricted['page'], int)
    assert {item['id'] for item in restricted['items']} == {lab['owner'], a, b, c}

    member = login(lab, 'MEMBER-B')
    config = ok(member.get(L + '/config'))
    assert 'assignment' not in config['scope']
    people = ok(member.get(L + '/employees?page_size=100'))
    assert people['page'] == 1 and isinstance(people['page'], int)
    assert {item['id'] for item in people['items']} == {lab['owner'], a, b, c}
    assert all(item['assignable'] is True for item in people['items'])
    # The member can still assign to a third member while another person holds
    # the delegate grant; the grant must not narrow ordinary-member scope.
    task_id, _ = assign(member, c, '负责人在任时成员照常派发')
    assert ok(member.get(L + '/tasks/' + task_id))['assignee']['id'] == c


def test_member_notification_switch_off_default_and_on(members):
    """Keep inbox delivery enabled while gating external outboxes behind the member receiver switch."""
    lab = members
    a = lab['ids']['MEMBER-A']
    b = lab['ids']['MEMBER-B']
    ca = login(lab, 'MEMBER-A')

    first, _ = assign(ca, b, '开关关闭派发')
    assert notices(employee_inbox=True, recipient_id=b) == [
        value for value in notices(employee_inbox=True, recipient_id=b)
        if value.get('task_id') == first]
    assert len(notices(employee_inbox=True, recipient_id=b, task_id=first)) == 1
    assert notices(owner_push_outbox=True, recipient_stable_id=b) == []

    from test_owner_dual_push import grant
    grant({'pilot': lab['pilot']}, member_receiver_delivery=True)
    second, _ = assign(ca, b, '开关打开派发')
    boxes = notices(owner_push_outbox=True, recipient_stable_id=b, task_id=second)
    assert len(boxes) == 1 and boxes[0]['event_type'] == 'assignment'
    assert boxes[0]['roles'] == ['employee'] and boxes[0]['state'] == 'pending'
    assert len(notices(employee_inbox=True, recipient_id=b, task_id=second)) == 1

    from app import owner_push as push
    with push.Session() as db:
        row = db.scalars(select(push.Record).where(
            push.Record.kind == 'mvp_notice',
            push.Record.dedup == 'owner-push:' + __import__('hashlib').sha256(
                __import__('json').dumps([push.context()[2], boxes[0]['event_id'], b],
                                         sort_keys=True, separators=(',', ':')).encode()).hexdigest())).first()
        assert row is not None
        _cfg, _ctl, policy, event = push.eligible(db, row, for_send=False)
    assert policy['recipient_user_id'] == 'MEMBER-B' and event['type'] == 'assignment'


def test_login_rate_limit_is_per_identity_not_only_peer(members):
    """Throttle the eleventh login attempt for the same synthetic identity."""
    lab = members
    statuses = []
    for _index in range(11):
        _client, response = attempt(lab, 'MEMBER-A')
        statuses.append((response.status_code, response.text))
    assert [status for status, _text in statuses[:10]] == [200] * 10, statuses
    assert statuses[10][0] == 429, statuses[10]
    assert 'AUTH_THROTTLED' in statuses[10][1]

def test_open_member_access_tool_is_dry_run_by_default_and_keeps_explicit_stops(members):
    """Open default member access only on apply and preserve explicit member disable policies."""
    lab = members
    pilot = lab['pilot']
    a = lab['ids']['MEMBER-A']
    c = lab['ids']['MEMBER-C']
    from test_admin_center import grant
    grant(pilot)
    owner = login(lab, pilot.cfg['owner_user_id'])
    current = ok(owner.get(A + '/settings'))
    ok(owner.put(A + '/settings', json={
        'version': current['version'], 'require_approval': True}))
    set_policy(lab, c, enabled=False)

    def run(*extra):
        """Run the access-opening CLI against this fixture's state and parse its successful JSON result."""
        import json as jsonlib
        import os as oslib
        import subprocess
        import sys
        from pathlib import Path
        backend = Path(__file__).resolve().parents[1]
        env = dict(oslib.environ)
        env.update({
            'A1_RUNTIME_MODE': 'personal_pilot',
            'PILOT_PRIVATE_CONFIG': str(pilot.private_config),
            'TRIAL_STATE_DIR': str(pilot.state),
            'TRIAL_DATABASE_PATH': str(pilot.state / 'data/trial.sqlite3'),
        })
        result = subprocess.run(
            [sys.executable, str(backend / 'tools/open_member_access.py'),
             '--state-dir', str(pilot.state),
             '--private-config', str(pilot.private_config), *extra],
            cwd=backend, env=env, text=True, capture_output=True, timeout=60)
        assert result.returncode == 0, (result.stdout, result.stderr)
        return jsonlib.loads(result.stdout.strip().splitlines()[-1])

    # The CLI must preview first and preserve explicit stops when apply opens default access.
    dry = run()
    assert dry['state'] == 'dry_run' and dry['changed'] is False
    assert dry['require_approval'] is True and dry['present_members'] == 4
    assert dry['login_disabled_present'] == 3

    opened = run('--apply')
    assert opened['state'] == 'opened' and opened['changed'] is True
    assert opened['require_approval'] is False and opened['login_disabled_present'] == 1

    from app.models import Session
    with Session() as db:
        from app import admin_center
        assert admin_center.login_allowed(db, c) is False
        assert admin_center.login_allowed(db, lab['owner']) is True
        audit = db.scalars(select(admin_center.Record).where(
            admin_center.Record.kind == 'admin_audit')).all()
        assert any(item.data and 'member_access_opened' in item.data for item in audit)

    again = run()
    assert again['state'] == 'already_open' and again['changed'] is False


def submit_for_review(client, task):
    """Acknowledge if needed and submit a complete synthetic artifact for acceptance."""
    if task.get('receipt', {}).get('state') == 'acknowledged':
        ack = task
    else:
        ack = ok(client.post(E + '/tasks/' + task['id'] + '/ack', json={
            'idempotency_key': uuid4().hex, 'version': task['version']}))
        assert ack['receipt']['state'] == 'acknowledged'
    submitted = ok(client.post(E + '/tasks/' + task['id'] + '/progress', json={
        'version': ack['version'], 'idempotency_key': uuid4().hex,
        'content': '合成成员提交成果', 'progress_percent': 100,
        'artifact': '合成成果文件', 'submit_for_acceptance': True, 'notify': False}))
    assert submitted['status'] == 'awaiting_acceptance'
    return submitted


def test_member_creator_reviews_own_task_and_other_members_are_refused(members):
    """Allow only the task creator to accept once, with stale-version rejection and a durable receipt."""
    lab = members
    a = lab['ids']['MEMBER-A']
    b = lab['ids']['MEMBER-B']
    ca = login(lab, 'MEMBER-A')
    cb = login(lab, 'MEMBER-B')
    cc = login(lab, 'MEMBER-C')

    task_id, _ = assign(ca, b, '成员创建后自行验收')
    submitted = submit_for_review(cb, ok(cb.get(E + '/tasks/' + task_id)))
    original = ok(ca.get(L + '/tasks/' + task_id))
    assert original['created_by']['id'] == a and original['status'] == 'awaiting_acceptance'

    key = str(uuid4())
    body = {'version': original['version'], 'idempotency_key': key,
            'decision': 'accept', 'reason': '合成验收通过'}
    # Only the creator may review: the assignee and an unrelated member are
    # hidden exactly like any other foreign task.
    assert cb.post(L + '/tasks/' + task_id + '/review', json=body).status_code == 404
    assert cc.post(L + '/tasks/' + task_id + '/review', json=body).status_code == 404
    # Only the creator may review, and even that identity must supply the current version.
    stale = ca.post(L + '/tasks/' + task_id + '/review', json={
        **body, 'version': original['version'] - 1})
    assert stale.status_code == 409 and stale.json()['error']['code'] == 'VERSION_CONFLICT'

    completed = ok(ca.post(L + '/tasks/' + task_id + '/review', json=body))
    assert completed['status'] == 'completed' and completed['completed_at']
    assert completed['version'] > original['version']
    assert ok(ca.post(L + '/tasks/' + task_id + '/review', json=body)) == completed
    receipt = ok(ca.get(L + '/tasks/' + task_id + '/review-receipts/' + key))
    assert receipt['state'] == 'committed' and receipt['response'] == completed
    assert ok(ca.get(L + '/tasks/' + task_id))['status'] == 'completed'
    assert ok(cb.get(E + '/tasks/' + task_id))['status'] == 'completed'


def test_member_creator_review_return_archive_and_repeat_guard(members):
    """Allow return and resubmission while refusing repeated or archived-task review."""
    lab = members
    a = lab['ids']['MEMBER-A']
    b = lab['ids']['MEMBER-B']
    ca = login(lab, 'MEMBER-A')
    cb = login(lab, 'MEMBER-B')

    returned_id, _ = assign(ca, b, '成员退回补充')
    submit_for_review(cb, ok(cb.get(E + '/tasks/' + returned_id)))
    task = ok(ca.get(L + '/tasks/' + returned_id))
    returned = ok(ca.post(L + '/tasks/' + returned_id + '/review', json={
        'version': task['version'], 'idempotency_key': str(uuid4()),
        'decision': 'return', 'reason': '请补充合成材料'}))
    assert returned['status'] == 'returned' and returned['returned_at']
    again = ca.post(L + '/tasks/' + returned_id + '/review', json={
        'version': returned['version'], 'idempotency_key': str(uuid4()),
        'decision': 'accept', 'reason': '重复验收'})
    assert again.status_code == 409
    assert again.json()['error']['code'] == 'TASK_NOT_AWAITING_ACCEPTANCE'
    resubmitted = submit_for_review(cb, ok(cb.get(E + '/tasks/' + returned_id)))
    accepted = ok(ca.post(L + '/tasks/' + returned_id + '/review', json={
        'version': resubmitted['version'], 'idempotency_key': str(uuid4()),
        'decision': 'accept', 'reason': '补充后验收通过'}))
    assert accepted['status'] == 'completed'

    archived_id, _ = assign(ca, b, '归档后的验收被拒')
    submit_for_review(cb, ok(cb.get(E + '/tasks/' + archived_id)))
    task = ok(ca.get(L + '/tasks/' + archived_id))
    settled = ok(ca.post(L + '/tasks/' + archived_id + '/review', json={
        'version': task['version'], 'idempotency_key': str(uuid4()),
        'decision': 'accept', 'reason': '先完成再归档'}))
    archived = ok(ca.post(L + '/tasks/' + archived_id + '/archive', json={
        'version': settled['version'], 'idempotency_key': uuid4().hex}))
    assert archived['archived'] is True
    blocked = ca.post(L + '/tasks/' + archived_id + '/review', json={
        'version': archived['item']['version'], 'idempotency_key': str(uuid4()),
        'decision': 'accept', 'reason': '归档后验收'})
    assert blocked.status_code == 409
    assert blocked.json()['error']['code'] == 'TASK_ARCHIVED'
