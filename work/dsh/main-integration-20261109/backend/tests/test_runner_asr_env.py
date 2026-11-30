"""Test the personal runner environment boundary for local ASR settings.
Temporary state, patched validation, and fake app/server modules avoid real serving or external writes.
Reject unsafe or incomplete settings before startup and keep private values out of output.
"""
from contextlib import nullcontext
import importlib.util
import json
import os
from pathlib import Path
import sys
from types import ModuleType

import pytest


@pytest.mark.parametrize('asr_case,expected', [
    ('both-valid', 0), ('neither', 0), ('only-url', 2), ('only-token', 2),
    ('http://localhost:18765', 2), ('http://0.0.0.0:18765', 2),
    ('https://127.0.0.1:18765', 2), ('http://127.0.0.1:80', 2),
    ('http://127.0.0.1:18765/x', 2),
    ('relative-token', 2), ('empty-token', 2), ('state-token', 2),
])
def test_runner_asr_env(tmp_path, monkeypatch, capsys, asr_case, expected):
    """Accept complete local ASR settings, block unsafe combinations, and prune unrelated environment values."""
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setattr(sys, 'path', sys.path.copy())
    spec = importlib.util.spec_from_file_location('runner_asr_env_test', root / 'personal_runner.py')
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)

    # Isolate all environment pruning by main(), including variables it removes.
    monkeypatch.setattr(os, 'environ', dict(os.environ))
    monkeypatch.delenv('A1_MODEL_SETTINGS_DIR', raising=False)
    state = tmp_path / 'state'
    (state / 'config').mkdir(parents=True)
    (state / 'config/personal-state.json').touch()
    config = tmp_path / 'private.json'
    url = 'http://127.0.0.1:18765'
    token = str(tmp_path / 'asr-token')
    if asr_case == 'neither':
        url = token = None
    elif asr_case == 'only-url':
        token = None
    elif asr_case == 'only-token':
        url = None
    elif asr_case.startswith('http'):
        url = asr_case
    elif asr_case == 'relative-token':
        token = 'asr-token'
    elif asr_case == 'empty-token':
        token = ''
    elif asr_case == 'state-token':
        token = str(state / 'asr-token')
    for key, value in [('A1_ASR_URL', url), ('A1_ASR_TOKEN_FILE', token)]:
        monkeypatch.delenv(key, raising=False)
        if value is not None:
            monkeypatch.setenv(key, value)
    monkeypatch.setenv('A1_UNRELATED_TEST', 'must-be-removed')
    monkeypatch.setattr(sys, 'argv', ['personal_runner.py', '--state-dir', str(state),
                                    '--private-config', str(config)])
    monkeypatch.setattr(os, 'geteuid', lambda: 1000, raising=False)
    monkeypatch.setattr(runner, 'validate_state', lambda _: (state, {'instance_id': 'synthetic'}))
    monkeypatch.setattr(runner, 'safe_path', Path)
    monkeypatch.setattr(runner, 'active', lambda *_: (
        {'app_secret_file': str(tmp_path / 'secret'), 'public_origin': 'https://synthetic.invalid'},
        {'instance_id': 'synthetic'}))
    monkeypatch.setattr(runner, 'database_owner', lambda _: nullcontext())
    from app import personal_backup
    monkeypatch.setattr(personal_backup, 'validate_personal_state', lambda *args, **kwargs: None)

    built, served = [], []
    application = object()
    def build_app(**kwargs):
        """Capture the pruned environment and return the inert fixture application."""
        built.append(dict(os.environ))
        return application

    demo = ModuleType('app.demo_mvp')
    demo.build_app = build_app
    server = ModuleType('uvicorn')
    server.run = lambda app, **kwargs: served.append(app)
    monkeypatch.setitem(sys.modules, 'app.demo_mvp', demo)
    # Replace the server entrypoint so accepted startup configurations never open a listener.
    monkeypatch.setitem(sys.modules, 'uvicorn', server)

    assert runner.main() == expected
    output = capsys.readouterr().out
    if expected == 2:
        assert output == '{"state":"blocked","code":"PERSONAL_START_REJECTED","secrets_printed":false}\n'
    else:
        assert json.loads(output)['state'] == 'personal_pilot_ready'
    for value in (url, token):
        if value:
            assert value not in output
    if expected == 0:
        assert len(built) == 1
        if asr_case == 'neither':
            assert 'A1_ASR_URL' not in built[0]
            assert 'A1_ASR_TOKEN_FILE' not in built[0]
        else:
            assert built[0]['A1_ASR_URL'] == url
            assert built[0]['A1_ASR_TOKEN_FILE'] == token
        assert 'A1_UNRELATED_TEST' not in built[0]
        assert served == [application]
    else:
        assert not built and not served
