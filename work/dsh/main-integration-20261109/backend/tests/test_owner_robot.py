"""Synthetic owner cutover, same-ledger claims and exact-query wire contract."""
import asyncio
import json
from urllib.parse import urlsplit, parse_qs

import httpx
import pytest

from test_employee_lifecycle_events import assignment, outboxes
from test_employee_owner import employee
from test_owner_daily import data, save, standing
from test_owner_dual_push import adapter, clock
from test_personal_pilot import pilot

QUERY_KEY = 'SYNTHETIC+opaque/='


def configure(employee):
    from app.owner_robot import context

    _, ctl, scope, _ = context()
    path = employee['pilot'].state / 'config/owner-robot.json'
    save(path, {'version': 1, 'robot_code': 'SYNTHETIC-ROBOT', 'owner_scope_sha256': scope,
                'configuration_sha256': ctl['configuration_sha256'], 'approval_ref': 'synthetic:test'})
    return path


def emit(employee):
    task = assignment(employee)
    row = next(item for item in outboxes() if item[2]['task_id'] == task['id'])
    return task, row


def transport(employee, *, ambiguous=False, probe=None):
    from app.owner_robot import RobotNotice

    owner = employee['pilot'].cfg['owner_user_id']
    calls = []

    def handle(req):
        calls.append(req)
        if req.url.path.endswith('/accessToken'):
            if probe:
                probe()
            return httpx.Response(200, json={'accessToken': 'SYNTHETIC-TOKEN'})
        assert req.headers['x-acs-dingtalk-access-token'] == 'SYNTHETIC-TOKEN'
        if req.url.path.endswith('/readStatus'):
            assert req.method == 'GET' and req.url.params['processQueryKey'] == QUERY_KEY
            return httpx.Response(200, json={'messageReadInfoList': [{'userId': owner, 'readStatus': 'read'}]})
        assert req.url.path.endswith('/batchSend')
        body = json.loads(req.content)
        assert body['userIds'] == [owner] and body['robotCode'] == 'SYNTHETIC-ROBOT'
        if ambiguous:
            raise httpx.ReadTimeout('synthetic lost response')
        return httpx.Response(200, json={'processQueryKey': QUERY_KEY, 'invalidStaffIdList': [],
                                         'flowControlledStaffIdList': []})

    return RobotNotice('SYNTHETIC-ROBOT', transport=httpx.MockTransport(handle)), calls


def test_shared_quota_cross_channel_claim_no_replay_and_exact_query(employee, monkeypatch):
    from app import owner_push as push, owner_robot as robot
    from app.models import Session

    standing(employee)
    clk = clock(monkeypatch)
    configure(employee)
    initial = data()
    _, old = emit(employee)
    legacy_sender, _ = adapter(employee)
    assert asyncio.run(push.dispatch_one(*old[:2], sender=legacy_sender))['state'] == 'accepted'
    _, stale = emit(employee)
    robot.switch(robot.ROBOT)
    assert data()['activation_id'] == initial['activation_id'] and data()['used_total'] == 1

    task, new = emit(employee)
    with pytest.raises(push.Rejected, match='SEND_INTERVAL_NOT_REACHED'):
        asyncio.run(push.dispatch_one(*new[:2]))
    clk.offset = 31
    for prior in (old, stale):
        latest = next(row for row in outboxes() if row[0] == prior[0])
        with pytest.raises(push.Rejected, match='EVENT_BEFORE_NOTICE_CHANNEL_CUTOVER'):
            asyncio.run(push.dispatch_one(*latest[:2]))

    def probe():
        from app.owner_push_lock import sender_lock
        with pytest.raises(push.Rejected, match='SENDER_ALREADY_RUNNING'):
            with sender_lock():
                pytest.fail('parallel sender obtained the lease')
        with pytest.raises(push.Rejected, match='SENDER_ALREADY_RUNNING'):
            robot.switch(robot.WORK)

    sender, calls = transport(employee, probe=probe)
    reader, _ = transport(employee)
    monkeypatch.setattr(robot, 'RobotNotice', lambda code: sender if code == 'SYNTHETIC-ROBOT' else None)
    result = asyncio.run(push.dispatch_one(*new[:2]))
    assert result['channel'] == robot.ROBOT and result['state'] == 'accepted'
    assert result['provider_task_id'] is None
    card = json.loads(json.loads(calls[-1].content)['msgParam'])
    assert parse_qs(urlsplit(card['singleURL']).query)['redirect_url'][0].endswith('/employee/?task_id=' + task['id'])
    assert card['text'].split('\n\n[遇到问题？点此反馈](', 1)[0] == '## 新任务待接收\n\n任务：' + task['title']
    assert '/app/?feedback=1' in card['text']
    monkeypatch.setattr(robot, 'RobotNotice', lambda code: reader if code == 'SYNTHETIC-ROBOT' else None)
    latest = next(row for row in outboxes() if row[0] == new[0])
    assert latest[2]['provider_task_id'] == QUERY_KEY
    assert asyncio.run(push.query_one(*latest[:2]))['delivery_state'] == 'platform_reported_read'
    with Session() as db:
        assert QUERY_KEY not in json.dumps(push.receipts(db, 'employee'))

    _, stale_robot = emit(employee)
    robot.switch(robot.WORK)
    assert data()['activation_id'] == initial['activation_id'] and data()['used_total'] == 2
    for prior in (stale, stale_robot):
        with pytest.raises(push.Rejected, match='EVENT_BEFORE_NOTICE_CHANNEL_CUTOVER'):
            asyncio.run(push.dispatch_one(*prior[:2]))
    clk.offset = 62
    _, after = emit(employee)
    assert asyncio.run(push.dispatch_one(*after[:2], sender=legacy_sender))['channel'] == robot.WORK


def test_robot_owner_binding_and_unknown_blocks_all_routes(employee):
    from app import owner_push as push, owner_robot as robot
    from app.models import Session

    standing(employee)
    with pytest.raises(push.Rejected, match='OWNER_ROBOT_CONFIG_UNAVAILABLE'):
        robot.switch(robot.ROBOT)
    configure(employee)
    robot.switch(robot.ROBOT)
    employee['seed'](employee['other'])
    assert not outboxes()
    _, row = emit(employee)
    with Session() as db:
        cfg, _, grant, event = push.eligible(db, db.get(push.Record, row[0]))
    bad = {**cfg, 'owner_user_id': cfg['owner_user_id'] + ',OTHER'}
    with pytest.raises(push.Rejected, match='OWNER_USER_ID_NOT_SINGLE'):
        robot.robot_payload(bad, {**grant, 'recipient_user_id': bad['owner_user_id']}, event, 'SYNTHETIC-ROBOT')
    leader_event = {**event, 'type': 'submitted', 'recipient_role': 'leader'}
    leader = json.loads(robot.robot_payload(cfg, grant, leader_event, 'SYNTHETIC-ROBOT')['msgParam'])
    assert parse_qs(urlsplit(leader['singleURL']).query)['redirect_url'][0].endswith('/leader/?task_id=' + event['task_id'])
    sender, calls = transport(employee, ambiguous=True)
    assert asyncio.run(push.dispatch_one(*row[:2], sender=sender))['state'] == 'unknown'
    assert data()['global_halted'] is True and data()['used_total'] == 1
    with pytest.raises(push.Rejected, match='OWNER_GLOBAL_HALTED_UNKNOWN'):
        robot.switch(robot.WORK)
    _, another = emit(employee)
    with pytest.raises(push.Rejected, match='OWNER_GLOBAL_HALTED_UNKNOWN'):
        asyncio.run(push.dispatch_one(*another[:2], sender=sender))
    assert sum(req.url.path.endswith('/batchSend') for req in calls) == 1


@pytest.mark.parametrize('role,event_type', [('employee','assignment'), ('leader','submitted')])
def test_robot_card_opens_bound_microapp_with_exact_task_query(role, event_type):
    from app.owner_robot import robot_payload
    identifier = '12345678-1234-4234-8234-123456789abc'
    cfg = {'organization_id': 'SYNTHETIC-corp', 'owner_user_id': 'SYNTHETIC-user',
           'public_origin': 'https://a1.example.test'}
    card = json.loads(robot_payload(cfg, {'agent_id': 123456},
        {'type': event_type, 'task_id': identifier, 'recipient_role': role,
         'task_title': '测试任务'}, 'SYNTHETIC-ROBOT')['msgParam'])
    link = urlsplit(card['singleURL'])
    assert (link.scheme, link.netloc, link.path) == ('dingtalk', 'dingtalkclient', '/action/openapp')
    assert parse_qs(link.query) == {
        'corpid': ['SYNTHETIC-corp'], 'container_type': ['work_platform'],
        'app_id': ['0_123456'], 'redirect_type': ['jump'],
        'redirect_url': [f'https://a1.example.test/{role}/?task_id={identifier}']}
    assert 'https%3A%2F%2F' in card['singleURL']
    assert '%253A' not in card['singleURL']
    assert 'SYNTHETIC-user' not in card['singleURL']


@pytest.mark.parametrize('agent', [None, True, 0, -1, '123'])
def test_robot_link_requires_valid_bound_agent(agent):
    from app.owner_robot import microapp_url, Rejected
    with pytest.raises(Rejected, match='EVENT_APP_LINK_INVALID'):
        microapp_url({'organization_id': 'SYNTHETIC-corp'}, {'agent_id': agent},
                     'https://a1.example.test/employee/')
