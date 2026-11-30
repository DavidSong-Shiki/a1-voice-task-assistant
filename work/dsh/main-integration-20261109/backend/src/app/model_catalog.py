"""Define allowed text models, provider endpoints and per-million-token prices.
Admin settings and live analysis use this catalog to constrain model selection.
Prices are integer CNY cents; response model aliases must be explicitly listed.
"""
PROVIDERS = {
    'deepseek': {'label': 'DeepSeek', 'url': 'https://api.deepseek.com/chat/completions',
                 'models': [{'id': 'deepseek-flash', 'in_cents': 200, 'out_cents': 800}]},
    'qwen': {'label': '通义千问（阿里云百炼）',
             'url': 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions',
             'models': [{'id': 'qwen3.8-flash', 'in_cents': 80, 'out_cents': 270, 'recommended': True},
                        {'id': 'qwen3.7-plus', 'in_cents': 200, 'out_cents': 800}]},
    'doubao': {'label': '豆包（火山方舟）',
               'url': 'https://ark.cn-beijing.volces.com/api/v3/chat/completions',
               'models': [{'id': 'doubao-seed-2-1-lite-260915', 'in_cents': 80, 'out_cents': 270, 'recommended': True},
                          {'id': 'doubao-seed-2-0-mini-260428', 'in_cents': 20, 'out_cents': 200}]},
    'hunyuan': {'label': '腾讯混元（TokenHub）',
                'url': 'https://tokenhub.tencentmaas.com/v1/chat/completions',
                'models': [{'id': 'hy4-flash', 'in_cents': 100, 'out_cents': 400, 'recommended': True},
                           {'id': 'hy3', 'in_cents': 100, 'out_cents': 400}]},
    'ernie': {'label': '百度文心（千帆）',
              'url': 'https://qianfan.baidubce.com/v2/chat/completions',
              'models': [{'id': 'ernie-5.5-flash-preview', 'in_cents': 200, 'out_cents': 800, 'recommended': True}]},
    'minimax': {'label': 'MiniMax', 'url': 'https://api.minimax.cn/v1/chat/completions',
                'models': [{'id': 'MiniMax-M3', 'in_cents': 210, 'out_cents': 840, 'recommended': True}]},
    'kimi': {'label': 'Kimi（月之暗面）', 'url': None, 'models': [],
             'note': '暂不支持：新账号只能用一直深度思考的 K3 模型，无法关闭思考'},
}


def lookup(provider, model):
    """Return an explicitly allowed provider/model entry, or None."""
    if not isinstance(provider, str) or not isinstance(model, str):
        return None
    return next((entry for entry in PROVIDERS.get(provider, {}).get('models', [])
                 if entry['id'] == model), None)


def response_model_ok(provider, requested, returned):
    """Accept an exact response model or an explicitly configured requested-model alias."""
    if not isinstance(returned, str):
        return False
    entry = lookup(provider, requested)
    return returned == requested or (entry is not None and returned in entry.get('aliases', []))


def payload_fields(provider):
    """Return the provider-specific fields that disable model thinking output."""
    # Providers use different wire fields for the same no-thinking request policy.
    if provider in ('deepseek', 'doubao', 'hunyuan', 'ernie', 'minimax'):
        return {'thinking': {'type': 'disabled'}}
    if provider == 'qwen':
        return {'enable_thinking': False}
    return {}
