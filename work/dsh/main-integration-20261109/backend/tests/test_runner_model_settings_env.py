"""Test the personal runner environment boundary for model-settings storage.
Temporary state and fake app/server modules avoid real state, serving, and external writes.
Only an absolute settings directory outside business state may survive environment pruning.
"""
from contextlib import nullcontext
import importlib.util
import os
from pathlib import Path
import sys
from types import ModuleType

import pytest


@pytest.mark.parametrize('settings_case,expected', [
    ('absolute', 0), ('unset', 0), ('empty', 2), ('relative', 2),
    ('state', 2), ('state-child', 2),
])
def test_runner_model_settings_env(tmp_path, monkeypatch, settings_case, expected):
    """Keep valid external absolute settings paths and block invalid paths before serving."""
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setattr(sys, 'path', sys.path.copy())
    spec = importlib.util.spec_from_file_location('runner_model_settings_test', root / 'personal_runner.py')
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)

    # Isolate all environment pruning by main(), including variables it removes.
    monkeypatch.setattr(os, 'environ', dict(os.environ))
    monkeypatch.delenv('A1_MODEL_SETTINGS_DIR', raising=False)
    state = tmp_path / 'state'
    (state / 'config').mkdir(parents=True)
    (state / 'config/personal-state.json').touch()
    config = tmp_path / 'private.json'
    values = {'absolute': '/run/model-settings', 'empty': '', 'relative': 'model-settings',
              'state': str(state), 'state-child': str(state / 'model-settings')}
    if os.name == 'nt':
        values['absolute'] = str(tmp_path / 'model-settings')
    settings = values.get(settings_case)
    if settings_case != 'unset':
        monkeypatch.setenv('A1_MODEL_SETTINGS_DIR', settings)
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
    # Use an inert server to inspect startup environment pruning without opening a listener.
    monkeypatch.setitem(sys.modules, 'uvicorn', server)

    assert runner.main() == expected
    if expected == 0:
        assert len(built) == 1
        assert built[0].get('A1_MODEL_SETTINGS_DIR') == settings
        assert 'A1_UNRELATED_TEST' not in built[0]
        assert served == [application]
    else:
        assert not built and not served
