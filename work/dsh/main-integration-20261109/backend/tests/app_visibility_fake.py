"""Synthetic DingTalk scope for delegate grant/revoke tests.

No test here may touch the network.  The fake writes the same private policy
shape as production and patches only the app_visibility client factory.
"""
import json

import httpx
import pytest


class FakeVisibility:
    """Hold synthetic provider scope, captured writes, and configurable failure switches."""
    def __init__(self, owner):
        """Initialize an owner-only user scope and reset all provider failure controls."""
        self.owner = owner
        self.scope = {'users': [owner], 'departments': [101], 'is_hidden': False}
        self.set_calls = []
        self.token_calls = 0
        self.fail_token = False
        self.fail_read = False
        self.fail_write = False
        # Number of post-write verification reads that report an empty user
        # scope.  A positive value may be a bool (one failure) or a count.
        self.fail_verify = 0
        self.verified = False


@pytest.fixture
def visibility_fake(pilot, tmp_path, monkeypatch):
    """Install a private synthetic scope policy and replace provider HTTP with a mock client."""
    from app import app_visibility
    from app.personal_policy import scope_hash

    fake = FakeVisibility(pilot.cfg['owner_user_id'])
    policy = tmp_path / 'owner-push-policy.json'
    policy.write_text(json.dumps({
        'version': 2,
        'agent_id': 123456789,
        'owner_scope_sha256': scope_hash(pilot.cfg),
    }), encoding='utf-8')
    policy.chmod(0o600)
    monkeypatch.setattr(app_visibility, 'POLICY_FILE', str(policy))

    def handler(request):
        """Emulate token, scope-read, and scope-write responses with injectable failures."""
        if request.url.host == 'api.dingtalk.com':
            fake.token_calls += 1
            if fake.fail_token:
                return httpx.Response(500)
            return httpx.Response(200, json={'accessToken': 'synthetic-token', 'expireIn': 7200})
        if request.url.path == '/microapp/visible_scopes':
            if fake.fail_read:
                return httpx.Response(500)
            # Fail only the read-back after a successful write to exercise compensation.
            if fake.fail_verify and fake.verified:
                fake.fail_verify = max(0, int(fake.fail_verify) - 1)
                return httpx.Response(200, json={
                    'errcode': 0, 'errmsg': 'ok', 'isHidden': fake.scope['is_hidden'],
                    'userVisibleScopes': [], 'deptVisibleScopes': fake.scope['departments'],
                })
            return httpx.Response(200, json={
                'errcode': 0, 'errmsg': 'ok', 'isHidden': fake.scope['is_hidden'],
                'userVisibleScopes': list(fake.scope['users']),
                'deptVisibleScopes': list(fake.scope['departments']),
            })
        if request.url.path == '/microapp/set_visible_scopes':
            if fake.fail_write:
                return httpx.Response(500)
            body = json.loads(request.content)
            # Match the provider's payload types so malformed scope writes cannot pass the fake.
            if not isinstance(body.get('agentId'), int) \
                    or not isinstance(body.get('userVisibleScopes'), list) \
                    or not isinstance(body.get('deptVisibleScopes'), list) \
                    or type(body.get('isHidden')) is not bool:
                return httpx.Response(200, json={'errcode': 1, 'errmsg': 'invalid'})
            fake.set_calls.append(json.loads(request.content))
            fake.scope = {
                'users': list(body['userVisibleScopes']),
                'departments': list(body['deptVisibleScopes']),
                'is_hidden': body['isHidden'],
            }
            fake.verified = True
            return httpx.Response(200, json={'errcode': 0, 'errmsg': 'ok'})
        return httpx.Response(404)

    def client():
        """Return a mock-only HTTP client without redirects or environment proxy settings."""
        return httpx.Client(transport=httpx.MockTransport(handler), timeout=10,
                            follow_redirects=False, trust_env=False)

    monkeypatch.setattr(app_visibility, '_client', client)
    yield fake
    policy.unlink(missing_ok=True)
