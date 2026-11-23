"""Allowed text models and integer cents per million tokens."""
PROVIDERS = {
    'deepseek': {'label': 'DeepSeek', 'url': 'https://api.deepseek.com/chat/completions',
                 'models': [{'id': 'deepseek-flash', 'in_cents': 200, 'out_cents': 800}]},
    'qwen': {'label': '通义千问（阿里云百炼）',
             'url': 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions',
             'models': [{'id': 'qwen3.8-flash', 'in_cents': 80, 'out_cents': 270, 'recommended': True},
                        {'id': 'qwen3.7-plus', 'in_cents': 200, 'out_cents': 800}]},
    'doubao': {'label': '豆包（火山方舟）', 'url': None, 'models': []},
}


def lookup(provider, model):
    if not isinstance(provider, str) or not isinstance(model, str):
        return None
    return next((entry for entry in PROVIDERS.get(provider, {}).get('models', [])
                 if entry['id'] == model), None)


def payload_fields(provider):
    if provider == 'deepseek':
        return {'thinking': {'type': 'disabled'}}
    if provider == 'qwen':
        return {'enable_thinking': False}
    return {}
