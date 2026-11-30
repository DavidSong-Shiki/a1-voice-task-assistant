"""Check directory_refresh_runner argument translation and configuration rejection.
Temporary configs and monkeypatched file/admin calls cover Linux defaults and
explicit Windows paths without running synchronization. Invalid configuration
must stop before the admin entrypoint is called."""
import json
import sys
from pathlib import Path

import pytest

import directory_refresh_runner as runner


CFG = {'organization_id': 'org-x', 'owner_user_id': 'u', 'client_id': 'c'}


def test_no_args_keeps_linux_container_paths(monkeypatch):
    """Translate default Linux paths into one correctly scoped admin refresh command."""
    original_read_text = Path.read_text

    def read_text(path, *args, **kwargs):
        """Return fake config only for the expected default private path."""
        if path == Path('/run/pilot/private.json'):
            return json.dumps(CFG)
        return original_read_text(path, *args, **kwargs)

    recorded = []

    def admin_main():
        """Record forwarded admin arguments without running synchronization."""
        recorded.append(sys.argv.copy())
        return 0

    monkeypatch.setattr(Path, 'read_text', read_text)
    monkeypatch.setattr(runner.directory_admin, 'main', admin_main)
    monkeypatch.setattr(sys, 'argv', sys.argv.copy())
    assert runner.main([]) == 0
    assert len(recorded) == 1
    assert recorded[0][0].endswith('directory_admin.py')
    assert recorded[0][1:] == [
        'refresh', '--state-dir', '/state', '--private-config',
        '/run/pilot/private.json', '--organization-id', 'org-x',
        '--owner-scope-sha256', runner.scope_hash(CFG), '--approve-readonly',
    ]


def test_explicit_paths_for_windows(tmp_path, monkeypatch):
    """Forward explicit state and private-config paths used by Windows deployments."""
    private_config = tmp_path / 'p.json'
    private_config.write_text(json.dumps(CFG), encoding='utf-8')
    state_dir = tmp_path / 'state'
    recorded = []

    def admin_main():
        """Record explicit-path admin arguments without running synchronization."""
        recorded.append(sys.argv.copy())
        return 0

    monkeypatch.setattr(runner.directory_admin, 'main', admin_main)
    monkeypatch.setattr(sys, 'argv', sys.argv.copy())
    assert runner.main([
        '--state-dir', str(state_dir), '--private-config', str(private_config),
    ]) == 0
    assert len(recorded) == 1
    assert recorded[0][0].endswith('directory_admin.py')
    assert recorded[0][1:] == [
        'refresh', '--state-dir', str(state_dir), '--private-config',
        str(private_config), '--organization-id', 'org-x',
        '--owner-scope-sha256', runner.scope_hash(CFG), '--approve-readonly',
    ]


@pytest.mark.parametrize('content', [b'\xb4\xed', b'{', b'{}', None])
def test_unreadable_config_blocks_without_calling_admin(tmp_path, capsys, content, monkeypatch):
    """Reject unreadable or incomplete config before invoking directory administration."""
    private_config = tmp_path / 'p.json'
    if content is not None:
        private_config.write_bytes(content)
    # Make any admin invocation observable so malformed configuration cannot trigger work.
    monkeypatch.setattr(runner.directory_admin, 'main', lambda: pytest.fail('admin must not be called'))
    assert runner.main(['--private-config', str(private_config)]) == 2
    assert capsys.readouterr().out.strip() == (
        '{"operation":"refresh","state":"blocked","code":"DIRECTORY_REFRESH_CONFIG_INVALID","secrets_included":false}'
    )
