"""Filesystem platform boundary and existing private-file/lock safety gates."""
import os
from pathlib import Path
import stat
from types import SimpleNamespace

import pytest

from app import platform_fs as pfs


@pytest.mark.skipif(os.name == 'nt', reason='POSIX permissions')
def test_private_mode_posix_rules(state, tmp_path, monkeypatch):
    monkeypatch.setattr(pfs, 'WINDOWS', False)
    assert pfs.private_mode(0o600)
    assert not pfs.private_mode(0o640)
    assert not pfs.private_mode(0o644)
    assert pfs.private_mode(stat.S_IFDIR | 0o700)
    assert pfs.private_mode(0o600, exact=True)
    assert not pfs.private_mode(0o400, exact=True)
    from app import personal_policy, auth, model_settings
    private = tmp_path / 'private'
    private.mkdir(mode=0o700)
    file = private / 'secret'
    file.write_bytes(b'private')
    file.chmod(0o600)
    assert personal_policy.private_bytes(file) == b'private'
    file.chmod(0o644)
    with pytest.raises(personal_policy.PolicyError, match='^AUTH_NOT_CONFIGURED$'):
        personal_policy.private_bytes(file)
    config = tmp_path / 'config'
    config.mkdir(mode=0o700)
    demo = config / 'demo-quick-login.json'
    demo.write_text('{}')
    demo.chmod(0o644)
    monkeypatch.setattr(auth, 'settings', SimpleNamespace(
        mode='local_trial', allowed_origins=['http://127.0.0.1:8331'], state_dir=tmp_path))
    with monkeypatch.context() as patch:
        patch.setattr(auth.json, 'load', lambda *_a, **_k: pytest.fail('public config was read'))
        assert auth.demo_configuration() is None
    settings = private / 'settings.json'
    settings.write_text('{}')
    monkeypatch.setenv('A1_MODEL_SETTINGS_DIR', str(private))
    monkeypatch.setattr(model_settings, '_validate', lambda value: value)
    settings.chmod(0o600)
    assert model_settings.load() == {}
    for mode in (0o644, 0o400):
        settings.chmod(mode)
        with pytest.raises(model_settings.ModelError, match='^MODEL_SETTINGS_INVALID$'):
            model_settings.load()


def test_windows_mode_skips_checks(monkeypatch):
    monkeypatch.setattr(pfs, 'WINDOWS', True)
    assert pfs.private_mode(0o777)
    assert pfs.private_mode(0o400, exact=True)
    assert pfs.owned(-1)


@pytest.mark.skipif(os.name == 'nt', reason='POSIX UID')
def test_owned_posix(monkeypatch):
    monkeypatch.setattr(pfs, 'WINDOWS', False)
    assert pfs.owned(os.getuid())
    assert not pfs.owned(os.getuid() + 1)


def test_fsync_dir_windows_noop(tmp_path, monkeypatch):
    monkeypatch.setattr(pfs, 'WINDOWS', True)
    monkeypatch.setattr(os, 'open', lambda *_a, **_k: pytest.fail('directory opened'))
    pfs.fsync_dir(tmp_path)
    pfs.fsync_dir(tmp_path, nofollow=True)


@pytest.mark.skipif(os.name == 'nt', reason='POSIX directory descriptors')
def test_fsync_dir_posix_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(pfs, 'WINDOWS', False)
    calls = []
    monkeypatch.setattr(os, 'open', lambda path, flags: calls.append(('open', path, flags)) or 123)
    monkeypatch.setattr(os, 'fsync', lambda fd: calls.append(('fsync', fd)))
    monkeypatch.setattr(os, 'close', lambda fd: calls.append(('close', fd)))
    for nofollow in (False, True):
        calls.clear()
        pfs.fsync_dir(tmp_path, nofollow=nofollow)
        assert calls == [('open', tmp_path, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0)
                          | (pfs.NOFOLLOW if nofollow else 0)), ('fsync', 123), ('close', 123)]


def test_lock_nonblocking_conflict_and_release(state, tmp_path, monkeypatch):
    path = tmp_path / 'lock'
    first = os.open(path, os.O_CREAT | os.O_RDWR | pfs.NOFOLLOW, 0o600)
    second = os.open(path, os.O_RDWR | pfs.NOFOLLOW)
    try:
        pfs.lock(first, blocking=False)
        with pytest.raises(BlockingIOError):
            pfs.lock(second, blocking=False)
        os.close(first)
        first = None
        pfs.lock(second, blocking=False)
    finally:
        if first is not None:
            os.close(first)
        os.close(second)
    from app import demo_mvp as m, owner_push_lock
    from app.owner_push import Rejected
    (tmp_path / 'config').mkdir(mode=0o700)
    monkeypatch.setattr(m, 'settings', SimpleNamespace(state_dir=tmp_path))
    with owner_push_lock.sender_lock():
        with pytest.raises(Rejected, match='^SENDER_ALREADY_RUNNING$'):
            with owner_push_lock.sender_lock():
                pytest.fail('second sender acquired the lock')
    with owner_push_lock.sender_lock():
        pass


@pytest.mark.skipif(not hasattr(os, 'O_NOFOLLOW'), reason='POSIX O_NOFOLLOW')
def test_nofollow_rejects_symlink(tmp_path):
    target = tmp_path / 'target'
    target.write_bytes(b'private')
    link = tmp_path / 'link'
    link.symlink_to(target)
    with pytest.raises(OSError):
        fd = os.open(link, os.O_RDONLY | pfs.NOFOLLOW)
        os.close(fd)


def test_no_fcntl_at_module_import():
    folder = Path(__file__).resolve().parents[1] / 'src/app'
    forbidden = ('import fcntl', 'os.O_NOFOLLOW', 'os.O_NONBLOCK',
                 'os.fchmod', 'os.geteuid', 'os.getuid')
    for path in folder.rglob('*.py'):
        if path.name != 'platform_fs.py':
            source = path.read_text()
            assert not any(token in source for token in forbidden), path
    source = (folder / 'platform_fs.py').read_text()
    assert '\nimport fcntl' not in source
    assert '\nimport msvcrt' not in source
    assert len(source.splitlines()) <= 80


def test_account_cli_script_runs_without_app_path():
    import subprocess
    import sys
    backend = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env.pop('PYTHONPATH', None)
    result = subprocess.run([sys.executable, 'src/app/account_cli.py', '--help'],
                            cwd=backend, env=env, capture_output=True, text=True)
    assert 'ModuleNotFoundError' not in result.stderr
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(os.name == 'nt', reason='POSIX permissions')
def test_account_cli_rejects_0644_private_file(tmp_path):
    from app import account_cli
    path = tmp_path / 'private.json'
    path.write_text('{}')
    path.chmod(0o644)
    with pytest.raises(ValueError, match='^UNSAFE_PRIVATE_FILE$'):
        account_cli.private_json(path)


@pytest.mark.skipif(os.name == 'nt', reason='POSIX UID')
def test_owned_effective_uid(tmp_path, monkeypatch):
    from app.local_asr import LocalAsr, AsrError
    monkeypatch.setattr(pfs, 'WINDOWS', False)
    monkeypatch.setattr(os, 'getuid', lambda: 1001)
    monkeypatch.setattr(os, 'geteuid', lambda: 1002)
    assert pfs.owned(1001)
    assert not pfs.owned(1002)
    assert pfs.owned(1002, effective=True)
    assert not pfs.owned(1001, effective=True)
    socket = tmp_path / 'service.sock'
    client = LocalAsr(socket)
    owner = [1002]
    original_stat = Path.stat
    def fake_stat(path, *args, **kwargs):
        if path == socket and kwargs.get('follow_symlinks', True):
            return SimpleNamespace(st_mode=stat.S_IFSOCK | 0o600, st_uid=owner[0])
        return original_stat(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'stat', fake_stat)
    # Construct the HTTP transport without binding a real socket.
    http = client.client(3)
    import asyncio
    asyncio.run(http.aclose())
    owner[0] = 1001
    with pytest.raises(AsrError, match='^ASR_SOCKET_REJECTED$'):
        client.client(3)


def test_fsync_file_windows_opens_rw(tmp_path, monkeypatch):
    import builtins
    path = tmp_path / 'file'
    path.write_bytes(b'durable')
    original_open = builtins.open
    modes = []
    synced = []
    monkeypatch.setattr(os, 'fsync', lambda fd: synced.append(fd))
    def record_open(path, mode):
        modes.append(mode)
        return original_open(path, mode)
    monkeypatch.setattr(builtins, 'open', record_open)
    monkeypatch.setattr(pfs, 'WINDOWS', True)
    pfs.fsync_file(path)
    assert modes == ['r+b']
    monkeypatch.setattr(pfs, 'WINDOWS', False)
    pfs.fsync_file(path)
    assert modes == ['r+b', 'rb']
    assert len(synced) == 2


def test_fsync_dir_without_directory_flag(tmp_path, monkeypatch):
    monkeypatch.setattr(pfs, 'WINDOWS', False)
    flags = []
    monkeypatch.setattr(os, 'open', lambda path, value: flags.append(value) or 123)
    monkeypatch.setattr(os, 'fsync', lambda fd: None)
    monkeypatch.setattr(os, 'close', lambda fd: None)
    pfs.fsync_dir(tmp_path, directory=False)
    assert flags == [os.O_RDONLY]


def test_windows_blocking_lock_retries(tmp_path, monkeypatch):
    import errno
    import sys
    calls = []
    def locking(fd, mode, size):
        calls.append((mode, size, os.lseek(fd, 0, 1)))
        os.lseek(fd, 5, 0)
        if len(calls) < 3:
            raise OSError(errno.EACCES, 'locked')
    monkeypatch.setitem(sys.modules, 'msvcrt', SimpleNamespace(LK_LOCK=1, LK_NBLCK=2, locking=locking))
    monkeypatch.setattr(pfs, 'WINDOWS', True)
    with (tmp_path / 'lock').open('w+b') as stream:
        pfs.lock(stream.fileno(), blocking=True)
    assert calls == [(1, 1, 0)] * 3


def test_windows_blocking_lock_gives_up_after_deadline(tmp_path, monkeypatch):
    import errno
    import itertools
    import sys
    calls = []
    error = OSError(getattr(errno, 'EDEADLOCK', errno.EDEADLK), 'persistent failure')
    def locking(*args):
        calls.append(args)
        assert len(calls) <= 3
        raise error
    monkeypatch.setitem(sys.modules, 'msvcrt', SimpleNamespace(LK_LOCK=1, LK_NBLCK=2, locking=locking))
    monkeypatch.setattr(pfs, 'WINDOWS', True)
    monkeypatch.setattr(pfs, 'WINDOWS_LOCK_TIMEOUT', 0)
    monkeypatch.setattr(pfs.time, 'monotonic', itertools.count().__next__)
    with (tmp_path / 'lock').open('w+b') as stream:
        with pytest.raises(OSError) as caught:
            pfs.lock(stream.fileno(), blocking=True)
    assert caught.value is error
    assert 1 <= len(calls) <= 3


def test_windows_blocking_lock_other_errno_raises(tmp_path, monkeypatch):
    import errno
    import sys
    error = OSError(errno.EIO, 'io failure')
    def locking(*args):
        raise error
    monkeypatch.setitem(sys.modules, 'msvcrt', SimpleNamespace(LK_LOCK=1, LK_NBLCK=2, locking=locking))
    monkeypatch.setattr(pfs, 'WINDOWS', True)
    with (tmp_path / 'lock').open('w+b') as stream:
        with pytest.raises(OSError) as caught:
            pfs.lock(stream.fileno(), blocking=True)
    assert caught.value is error


def _load_state_cli():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        'platform_fs_state_cli', Path(__file__).resolve().parents[1] / 'tools/state_cli.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_state_cli_publish_windows_branch(tmp_path, monkeypatch):
    state_cli = _load_state_cli()
    monkeypatch.setattr(state_cli, 'WINDOWS', True)
    staging = tmp_path / 'staging'
    staging.mkdir()
    (staging / 'data').write_bytes(b'backup')
    target = tmp_path / 'target'
    original_rename = os.rename
    def windows_rename(source, destination):
        assert not destination.exists()
        original_rename(source, destination)
    monkeypatch.setattr(os, 'rename', windows_rename)
    state_cli._publish(staging, target)
    assert (target / 'data').read_bytes() == b'backup'
    assert not staging.exists()
    staging.mkdir()
    with pytest.raises(state_cli.StateError, match='^DESTINATION_EXISTS$'):
        state_cli._publish(staging, target)
    assert (target / 'data').read_bytes() == b'backup'


def test_state_cli_publish_windows_rename_race(tmp_path, monkeypatch):
    state_cli = _load_state_cli()
    monkeypatch.setattr(state_cli, 'WINDOWS', True)
    staging = tmp_path / 'staging'
    staging.mkdir()
    (staging / 'data').write_bytes(b'backup')
    target = tmp_path / 'target'
    def competing_rename(source, destination):
        destination.mkdir()
        (destination / 'competitor').write_bytes(b'preserve')
        raise FileExistsError('destination occupied')
    monkeypatch.setattr(os, 'rename', competing_rename)
    with pytest.raises(state_cli.StateError, match='^DESTINATION_EXISTS$'):
        state_cli._publish(staging, target)
    assert (target / 'competitor').read_bytes() == b'preserve'
    assert (staging / 'data').read_bytes() == b'backup'
