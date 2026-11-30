"""Robot direct-message transport for the owner-bound push outbox and sender.
Channel changes require an explicit daily-policy cutover with a new channel epoch.
Keep one outbox and preserve unknown-result semantics across both transports."""
import hashlib
import json
import re
from uuid import UUID
from urllib.parse import urlencode, quote

import httpx
from sqlalchemy import text

from app import demo_mvp as m
from app.models import Session, now
from app.owner_push import DingTalkNotice, PushError, Rejected, context, wire_payload
from app.personal_policy import authorization_commit, decode, private_bytes

WORK = 'work_notice'
ROBOT = 'robot_dm'
URL = 'https://api.dingtalk.com/v1.0/robot/oToMessages/'
REJECTED_CODES = {
    'invalidParameter.robotCode.empty', 'invalidParameter.robotCode.invalid',
    'invalidParameter.robotCode.notExsit', 'invalidParameter.msgKey.invalid',
    'invalidParameter.msgParam.invalid', 'template.not.existed', 'template.stopped',
    'robot.oto.notExist', 'chatbotId.notAllow.sendOTO', 'staffId.notExisted',
    'send.forbidden', 'illegal.receivers',
}


def selection(db):
    """Return the validated notice channel, cutover epoch and robot binding from control."""
    from app.owner_push_daily import control

    _, value = control(db)
    if not value or 'notice_channel' not in value:
        return WORK, None, None
    channel = value['notice_channel']
    epoch = value.get('notice_channel_epoch')
    binding = value.get('notice_robot_binding')
    try:
        if str(UUID(epoch)) != epoch or channel not in (WORK, ROBOT):
            raise ValueError()
        if channel == ROBOT and not re.fullmatch(r'[0-9a-f]{64}', binding or ''):
            raise ValueError()
        if channel == WORK and binding is not None:
            raise ValueError()
    except (TypeError, ValueError, AttributeError):
        raise Rejected('NOTICE_CHANNEL_CONTROL_INVALID') from None
    return channel, epoch, binding


def robot_config():
    """Validate private robot configuration against the active owner and app binding."""
    cfg, ctl, scope, _ = context()
    try:
        data = decode(private_bytes(m.settings.state_dir / 'config/owner-robot.json'))
        if set(data) != {'version', 'robot_code', 'owner_scope_sha256', 'configuration_sha256', 'approval_ref'}:
            raise ValueError()
        code = data['robot_code']
        ref = data['approval_ref']
        if type(data['version']) is not int or data['version'] != 1 or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', code):
            raise ValueError()
        if not isinstance(ref, str) or not ref.strip() or len(ref) > 160 or any(ord(c) < 32 for c in ref):
            raise ValueError()
        if data['owner_scope_sha256'] != scope or data['configuration_sha256'] != ctl['configuration_sha256']:
            raise ValueError()
        binding = hashlib.sha256(m.canonical([scope, ctl['configuration_sha256'], cfg['client_id'], code]).encode()).hexdigest()
        return code, binding
    except (OSError, ValueError, TypeError, KeyError):
        raise Rejected('OWNER_ROBOT_CONFIG_UNAVAILABLE') from None


def switch(channel):
    """Explicitly change channel under the sender lock after refusing unresolved sending claims."""
    from app.owner_push import policy
    from app.owner_push_daily import approved, assert_owner_not_halted
    from app.owner_push_lock import sender_lock
    from app.owner_push_worker import pending_ids

    if channel not in (WORK, ROBOT):
        raise Rejected('NOTICE_CHANNEL_INVALID')
    with sender_lock(), Session() as db:
        if pending_ids():
            raise Rejected('SENDING_RECOVERY_REQUIRED')
        db.execute(text('BEGIN IMMEDIATE'))
        _, _, grant = policy()
        if grant.get('mode') != 'owner_daily' or not grant.get('enabled'):
            raise Rejected('DAILY_POLICY_REQUIRED')
        assert_owner_not_halted(db)
        row, value = approved(db, grant)
        if not value['daily_enabled']:
            raise Rejected('DAILY_DISABLED')
        before, epoch, prior_binding = selection(db)
        binding = robot_config()[1] if channel == ROBOT else None
        if channel == before and binding == prior_binding:
            return {'channel': channel, 'channel_epoch': epoch, 'state': 'already_selected'}
        # A new epoch fences queued events from the previous channel or robot binding.
        epoch = m.uid()
        value.update(notice_channel=channel, notice_channel_epoch=epoch,
                     notice_robot_binding=binding, notice_channel_changed_at=now())
        m._cas(db, row, row.version, value)
        m._audit(db, 'owner_notice_channel_changed', {'id': 'pilot-owner', 'name': '本人通知'},
                 row.id, {'before': before, 'channel': channel, 'channel_epoch': epoch})
        with authorization_commit(m.settings.state_dir):
            if policy()[2].get('policy_sha256') != grant['policy_sha256']:
                raise Rejected('DAILY_POLICY_CHANGED')
            if binding and robot_config()[1] != binding:
                raise Rejected('OWNER_ROBOT_BINDING_CHANGED')
            db.commit()
        return {'channel': channel, 'channel_epoch': epoch, 'state': 'selected'}


def microapp_url(cfg, grant, page_url):
    """Open robot cards in the bound H5 app; ordinary HTTPS links lack robot-chat app context.
    Encode the full inner URL once to preserve its task route and query.
    Enterprise and app IDs must come only from trusted, policy-bound configuration."""
    agent_id = grant.get('agent_id')
    corp_id = cfg.get('organization_id')
    if (type(agent_id) is not int or not 0 < agent_id < 2**63
            or not isinstance(corp_id, str) or not corp_id.strip()):
        raise Rejected('EVENT_APP_LINK_INVALID')
    return 'dingtalk://dingtalkclient/action/openapp?' + urlencode({
        'corpid': corp_id,
        'container_type': 'work_platform',
        'app_id': '0_' + str(agent_id),
        'redirect_type': 'jump',
        'redirect_url': page_url,
    }, quote_via=quote)


def robot_payload(cfg, grant, event, code):
    """Convert the validated work card into a single-recipient robot payload and H5 link."""
    work = wire_payload(cfg, grant, event)
    card = work['msg']['action_card']
    return {'robotCode': code, 'userIds': [work['userid_list']], 'msgKey': 'sampleActionCard',
            'msgParam': json.dumps({'title': card['title'], 'text': card['markdown'],
                                    'singleTitle': card['single_title'], 'singleURL': microapp_url(cfg, grant, card['single_url'])},
                                   ensure_ascii=False)}


class RobotNotice(DingTalkNotice):
    """Implement guarded robot sends and exact receipt queries using the shared app token."""
    def __init__(self, code, *, transport=None):
        """Store the bound robot code and optional HTTP transport."""
        super().__init__(transport=transport)
        self.code = code

    def client(self):
        """Create a bounded HTTP client with redirects, environment proxies and retries disabled."""
        return httpx.AsyncClient(transport=self.transport or httpx.AsyncHTTPTransport(retries=0),
                                 timeout=8, follow_redirects=False, trust_env=False)

    async def send(self, cfg, grant, event, guard):
        """Send one robot card and return its query key, preserving ambiguous outcomes as unknown."""
        data = robot_payload(cfg, grant, event, self.code)
        async with self.client() as client:
            token = await self.client_token(client, cfg)
            guard()
            response = await client.post(URL + 'batchSend',
                                         headers={'x-acs-dingtalk-access-token': token}, json=data)
        if len(response.content) > 65536:
            raise PushError('SEND_RESULT_UNKNOWN')
        result = response.json()
        key = result.get('processQueryKey')
        if response.status_code == 400 and not key and result.get('code') in REJECTED_CODES:
            raise Rejected('ROBOT_PLATFORM_REJECTED:' + result['code'])
        owner = grant.get('recipient_user_id',cfg['owner_user_id'])
        failures = (result.get('invalidStaffIdList', []), result.get('flowControlledStaffIdList', []))
        if response.status_code != 200 or any(type(items) is not list for items in failures):
            raise PushError('SEND_RESULT_UNKNOWN')
        if any(items and items != [owner] for items in failures):
            raise PushError('SEND_RESULT_UNKNOWN')
        # A query key plus reported failure is ambiguous, so it cannot prove no send.
        if any(failures):
            if key:
                raise PushError('SEND_RESULT_UNKNOWN')
            raise Rejected('ROBOT_OWNER_NOT_ACCEPTED')
        if not isinstance(key, str) or not key.strip() or len(key) > 1024 or any(ord(c) < 32 for c in key):
            raise PushError('SEND_RESULT_UNKNOWN')
        return key

    async def query(self, cfg, grant, key, guard=lambda: None):
        """Query the exact robot receipt key and recognize only the intended recipient's read state."""
        async with self.client() as client:
            token = await self.client_token(client, cfg)
            guard()
            response = await client.get(URL + 'readStatus',
                                        headers={'x-acs-dingtalk-access-token': token},
                                        params={'robotCode': self.code, 'processQueryKey': key})
        if response.status_code != 200 or len(response.content) > 65536:
            raise PushError('QUERY_UNVERIFIED')
        data = response.json()
        items = data.get('messageReadInfoList')
        if not isinstance(items, list):
            raise PushError('QUERY_UNVERIFIED')
        matches = [item for item in items if isinstance(item, dict) and item.get('userId') == grant.get('recipient_user_id',cfg['owner_user_id'])]
        if len(matches) != 1:
            return 'unverified'
        # Only recognize explicit, named read states. Missing/other values prove nothing.
        status = matches[0].get('readStatus')
        return {'read': 'platform_reported_read', 'unread': 'platform_reported_unread'}.get(
            status.lower() if isinstance(status, str) else None, 'unverified')
