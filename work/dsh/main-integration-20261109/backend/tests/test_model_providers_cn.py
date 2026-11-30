"""Synthetic CN provider activation and dispatch; all HTTP uses MockTransport.
Test domestic model catalog activation and text/recording dispatch.
Synthetic model-switch fixtures and MockTransport responses exercise provider wire formats, exact model identities, and recorded pricing.
"""
import json

import httpx
import pytest

from test_personal_pilot import pilot  # noqa: F401
from test_admin_center import grant
from test_model_switch import A, KEY, body, isolated_settings, rows, setup_switch  # noqa: F401
from test_live_model_author import speak
from test_text_dispatch import post_text, final_text

CN_MODELS = [
    ('doubao', 'doubao-seed-2-1-lite-260915', 'https://ark.cn-beijing.volces.com/api/v3/chat/completions', 80, 270, True),
    ('doubao', 'doubao-seed-2-0-mini-260428', 'https://ark.cn-beijing.volces.com/api/v3/chat/completions', 20, 200, False),
    ('hunyuan', 'hy4-flash', 'https://tokenhub.tencentmaas.com/v1/chat/completions', 100, 400, True),
    ('hunyuan', 'hy3', 'https://tokenhub.tencentmaas.com/v1/chat/completions', 100, 400, False),
    ('ernie', 'ernie-5.5-flash-preview', 'https://qianfan.baidubce.com/v2/chat/completions', 200, 800, True),
    ('minimax', 'MiniMax-M3', 'https://api.minimax.cn/v1/chat/completions', 210, 840, True),
]
TEXT = '请李晓峰完成合成检查，不设截止时间。'
PLAN = {'schema_version': 'workbench.1', 'needs_attention': False, 'actions': [
    {'category': 'execution', 'speech_act': 'direct', 'task_text': '完成合成检查',
     'assignee_mention': '李晓峰', 'department_mention': None, 'due_text': None,
     'no_due': True, 'target_task_hint': None, 'missing_fields': [], 'evidence': [TEXT]}]}


@pytest.mark.parametrize('provider,model,url,in_cents,out_cents,recommended', CN_MODELS)
def test_activate_each_cn_provider(pilot, tmp_path, monkeypatch, provider, model, url, in_cents, out_cents, recommended):
    """Activate each supported provider using its expected wire contract and pricing snapshot."""
    from app import admin_model, model_catalog, model_settings
    lab = setup_switch(pilot, tmp_path, monkeypatch, activate=True)
    grant(pilot)
    calls = []

    def probe(req):
        """Check the provider-specific activation request and return a synthetic successful response."""
        payload = json.loads(req.content)
        calls.append(payload)
        assert req.method == 'POST' and str(req.url) == url
        assert req.headers['Authorization'] == 'Bearer ' + KEY
        assert payload['model'] == model and payload['thinking'] == {'type': 'disabled'}
        assert 'enable_thinking' not in payload
        assert payload['temperature'] == 0 and payload['max_tokens'] == 32
        assert payload['response_format'] == {'type': 'json_object'} and payload['stream'] is False
        return httpx.Response(200, json={'model': model, 'choices': [{'finish_reason': 'stop', 'message': {'content': '{"ok":true}'}}]})

    monkeypatch.setattr(admin_model, 'TRANSPORT', httpx.MockTransport(probe))
    response = lab['c'].post(A + '/activate', json=body(provider=provider, model=model))
    assert response.status_code == 200, response.text
    assert len(calls) == 1
    assert response.json()['active']['provider'] == provider
    assert response.json()['active']['model'] == model
    assert KEY not in response.text
    snapshot = model_settings.snapshot(lab['cfg']['api_key_file'])
    assert (snapshot['provider'], snapshot['model'], snapshot['url'], snapshot['price_in'], snapshot['price_out']) == (provider, model, url, in_cents, out_cents)
    assert bool(model_catalog.lookup(provider, model).get('recommended')) is recommended
    assert next(p for p in response.json()['providers'] if p['id'] == provider)['note'] is None
    assert not rows(lab)


@pytest.mark.parametrize('provider,model,returned', [
    ('hunyuan', 'hy4-flash', 'hy3'), ('qwen', 'qwen3.8-flash', 'qwen-unexpected'),
])
@pytest.mark.parametrize('route', ['recording', 'text'])
def test_response_model_mismatch_rejected(pilot, tmp_path, monkeypatch, provider, model, returned, route):
    """Reject mismatched response models during both activation and dispatch without creating tasks."""
    from app import admin_model, model_settings
    lab = setup_switch(pilot, tmp_path, monkeypatch, activate=True)
    grant(pilot)
    calls = []

    def mismatch(req):
        """Record a mock request and return a model identity different from the requested one."""
        calls.append(req)
        return httpx.Response(200, json={'model': returned, 'choices': [{'finish_reason': 'stop'}]})

    monkeypatch.setattr(admin_model, 'TRANSPORT', httpx.MockTransport(mismatch))
    response = lab['c'].post(A + '/activate', json=body(provider=provider, model=model))
    assert response.status_code == 502 and response.json()['error']['code'] == 'MODEL_UNREACHABLE'
    assert model_settings.load() is None
    assert len(calls) == 1
    monkeypatch.setattr(admin_model, 'TRANSPORT', httpx.MockTransport(lambda req: httpx.Response(
        200, json={'model': model, 'choices': [{'finish_reason': 'stop', 'message': {'content': '{"ok":true}'}}]})))
    assert lab['c'].post(A + '/activate', json=body(provider=provider, model=model)).status_code == 200
    lab['analyzer'].transport = httpx.MockTransport(mismatch)
    result = speak(lab, TEXT) if route == 'recording' else final_text(lab['c'], post_text(lab['c'], TEXT))
    assert result['workflow']['code'] == 'MODEL_PROVIDER_REVISION_UNKNOWN', result
    assert lab['c'].get('/api/v1/demo-mvp/tasks').json()['items'] == []
    assert rows(lab) and all(row['state'] == 'unknown' for row in rows(lab))


@pytest.mark.parametrize('route', ['recording', 'text'])
def test_live_call_uses_doubao_pricing(pilot, tmp_path, monkeypatch, route):
    """Dispatch a synthetic Doubao plan and settle one ledger entry using its stored pricing."""
    from app import admin_model
    from app.models import Session, Record
    from app.service import unpack
    lab = setup_switch(pilot, tmp_path, monkeypatch, activate=True)
    grant(pilot)
    calls = []
    provider, model, url, in_cents, out_cents, _ = CN_MODELS[0]

    def transport(req):
        """Serve synthetic activation or plan responses with the expected Doubao wire fields."""
        payload = json.loads(req.content)
        calls.append(payload)
        assert str(req.url) == url and req.headers['Authorization'] == 'Bearer ' + KEY
        assert payload['model'] == model and payload['thinking'] == {'type': 'disabled'}
        assert payload['response_format'] == {'type': 'json_object'} and payload['temperature'] == 0
        if payload['max_tokens'] == 32:
            content = '{"ok":true}'
        else:
            assert payload['max_tokens'] == 4096 and payload['stream'] is False
            assert json.loads(payload['messages'][-1]['content'])['text'] == TEXT
            content = '```json\n' + json.dumps(PLAN, ensure_ascii=False) + '\n```'
        return httpx.Response(200, json={'model': model,
            'usage': {'prompt_tokens': 101, 'completion_tokens': 203, 'total_tokens': 304},
            'choices': [{'finish_reason': 'stop', 'message': {'content': content}}]})

    monkeypatch.setattr(admin_model, 'TRANSPORT', httpx.MockTransport(transport))
    lab['analyzer'].transport = httpx.MockTransport(transport)
    assert lab['c'].post(A + '/activate', json=body(provider=provider, model=model)).status_code == 200
    result = speak(lab, TEXT) if route == 'recording' else final_text(lab['c'], post_text(lab['c'], TEXT))
    assert result['workflow']['state'] == 'succeeded', result
    assert len(calls) == 2 and len(rows(lab)) == 1
    row = rows(lab)[0]
    assert json.loads(row['pricing_json']) == {'provider': 'doubao', 'model': model, 'in_cents': 80, 'out_cents': 270}
    # Ceiling division keeps fractional micro-CNY token costs from being rounded down.
    assert row['held_micro_cny'] == (101 * 80 + 203 * 270 + 99) // 100
    with Session() as db:
        saved = unpack(db.get(Record, result['id']))['workflow']['model_result']
    assert (saved['provider'], saved['requested_model'], saved['response_model']) == ('doubao', model, model)
    assert len(lab['c'].get('/api/v1/demo-mvp/tasks').json()['items']) == 1


@pytest.mark.parametrize('wrapper,accepted', [
    ('{}', True), ('```json\n{}\n```', True), (' \n```\n{}\n```\n ', True),
    ('正文\n```json\n{}\n```', False), ('```json\n{}', False),
    ('```json\n{}\n```\n正文', False), ('```python\n{}\n```', False),
])
def test_fenced_json_accepted_only_when_whole(wrapper, accepted):
    """Accept plain or wholly fenced JSON and reject surrounding prose or unsupported fences."""
    from app.voice_model import ModelError, validate
    content = wrapper.format(json.dumps(PLAN, ensure_ascii=False))
    if accepted:
        assert validate(content, TEXT).model_dump() == PLAN
    else:
        with pytest.raises(ModelError, match='MODEL_RESPONSE_INVALID'):
            validate(content, TEXT)


def test_kimi_listed_but_not_activatable(pilot, tmp_path, monkeypatch):
    """List the unsupported provider with its explanation and reject activation before HTTP."""
    from app import admin_model, model_catalog
    lab = setup_switch(pilot, tmp_path, monkeypatch, activate=True)
    grant(pilot)
    calls = []
    monkeypatch.setattr(admin_model, 'TRANSPORT', httpx.MockTransport(lambda req: calls.append(req)))
    response = lab['c'].get(A)
    assert response.status_code == 200
    providers = response.json()['providers']
    assert [p['id'] for p in providers] == ['deepseek', 'qwen', 'doubao', 'hunyuan', 'ernie', 'minimax', 'kimi']
    kimi = providers[-1]
    assert kimi['models'] == [] and kimi['label'] == 'Kimi（月之暗面）'
    assert kimi['note'] == '暂不支持：新账号只能用一直深度思考的 K3 模型，无法关闭思考'
    assert model_catalog.lookup('kimi', 'K3') is None
    response = lab['c'].post(A + '/activate', json=body(provider='kimi', model='K3'))
    assert response.status_code == 400 and response.json()['error']['code'] == 'MODEL_PROVIDER_INVALID'
    assert not calls


@pytest.mark.parametrize('provider,model,returned', [
    ('hunyuan', 'hy3', 'hy3-pro'),
    ('qwen', 'qwen3.8-flash', 'qwen3.8-flash-unexpected'),
    ('deepseek', 'deepseek-flash', 'deepſeek-flaſh'),
])
@pytest.mark.parametrize('route', ['recording', 'text'])
def test_unknown_suffix_rejected_everywhere(pilot, tmp_path, monkeypatch, provider, model, returned, route):
    """Reject unlisted model suffixes and lookalike names on both dispatch routes."""
    test_response_model_mismatch_rejected(pilot, tmp_path, monkeypatch, provider, model, returned, route)


@pytest.mark.parametrize('route', ['recording', 'text'])
def test_alias_accepted_when_listed(pilot, tmp_path, monkeypatch, route):
    """Accept an explicitly listed case-sensitive provider alias and settle the dispatch attempt."""
    from app import admin_model, model_catalog
    provider, model = 'doubao', CN_MODELS[0][1]
    alias = 'doubao-seed-2-1-lite-260915-x'
    # Aliases are explicit provider-scoped entries, not suffix or case-insensitive matches.
    monkeypatch.setitem(model_catalog.lookup(provider, model), 'aliases', [alias])
    assert model_catalog.response_model_ok(provider, model, alias)
    assert not model_catalog.response_model_ok('qwen', model, alias)
    assert not model_catalog.response_model_ok(provider, model, alias.upper())
    lab = setup_switch(pilot, tmp_path, monkeypatch, activate=True)
    grant(pilot)
    def response(req):
        """Return the explicitly allowed model alias with a synthetic plan and token usage."""
        return httpx.Response(200, json={'model': alias,
            'usage': {'prompt_tokens': 101, 'completion_tokens': 203, 'total_tokens': 304},
            'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps(PLAN, ensure_ascii=False)}}]})
    monkeypatch.setattr(admin_model, 'TRANSPORT', httpx.MockTransport(response))
    lab['analyzer'].transport = httpx.MockTransport(response)
    assert lab['c'].post(A + '/activate', json=body(provider=provider, model=model)).status_code == 200
    result = speak(lab, TEXT) if route == 'recording' else final_text(lab['c'], post_text(lab['c'], TEXT))
    assert result['workflow']['state'] == 'succeeded', result
    assert len(lab['c'].get('/api/v1/demo-mvp/tasks').json()['items']) == 1
    assert len(rows(lab)) == 1 and rows(lab)[0]['state'] == 'settled'


@pytest.mark.parametrize('message', [
    {'content': '{"ok":true}', 'reasoning_content': 'reasoning'},
    {'content': ''},
    {'content': '{"ok":true}', 'tool_calls': [{'id': 'synthetic'}]},
])
def test_activation_rejects_reasoning_or_empty_content(pilot, tmp_path, monkeypatch, message):
    """Refuse reasoning, tool calls, or empty activation content without persisting settings."""
    from app import admin_model, model_settings
    lab = setup_switch(pilot, tmp_path, monkeypatch, activate=True)
    grant(pilot)
    monkeypatch.setattr(admin_model, 'TRANSPORT', httpx.MockTransport(lambda req: httpx.Response(
        200, json={'model': 'qwen3.8-flash', 'choices': [{'finish_reason': 'stop', 'message': message}]})))
    response = lab['c'].post(A + '/activate', json=body())
    assert response.status_code == 502 and response.json()['error']['code'] == 'MODEL_UNREACHABLE'
    assert model_settings.load() is None and not list(lab['settings_folder'].iterdir())
