"""Test the filesystem portability boundary used by private files, locks, and state tools.
Temporary paths, fake descriptors, patched platform flags, and fake msvcrt isolate OS branches.
Permission failures, bounded lock retries, and publication races must preserve protected data.
"""
import errno
import os
from pathlib import Path
import stat
from types import SimpleNamespace

import pytest

from app import platform_fs as pfs


@pytest.mark.skipif(os.name == 'nt', reason='POSIX permissions')
def test_private_mode_posix_rules(state, tmp_path, monkeypatch):
    """Enforce POSIX private modes for secrets, demo configuration, and model settings."""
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
    """Skip POSIX mode and UID checks in the Windows branch."""
    monkeypatch.setattr(pfs, 'WINDOWS', True)
    assert pfs.private_mode(0o777)
    assert pfs.private_mode(0o400, exact=True)
    assert pfs.owned(-1)


@pytest.mark.skipif(os.name == 'nt', reason='POSIX UID')
def test_owned_posix(monkeypatch):
    """Accept the current POSIX UID and reject another owner."""
    monkeypatch.setattr(pfs, 'WINDOWS', False)
    assert pfs.owned(os.getuid())
    assert not pfs.owned(os.getuid() + 1)


def test_fsync_dir_windows_noop(tmp_path, monkeypatch):
    """Avoid directory descriptors entirely for Windows directory sync."""
    monkeypatch.setattr(pfs, 'WINDOWS', True)
    monkeypatch.setattr(os, 'open', lambda *_a, **_k: pytest.fail('directory opened'))
    pfs.fsync_dir(tmp_path)
    pfs.fsync_dir(tmp_path, nofollow=True)


@pytest.mark.skipif(os.name == 'nt', reason='POSIX directory descriptors')
def test_fsync_dir_posix_runs(tmp_path, monkeypatch):
    """Open, sync, and close POSIX directory descriptors with requested no-follow flags."""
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
    """Reject competing nonblocking locks and permit acquisition after release."""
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
    """Reject a symlink opened with the no-follow flag."""
    target = tmp_path / 'target'
    target.write_bytes(b'private')
    link = tmp_path / 'link'
    link.symlink_to(target)
    with pytest.raises(OSError):
        fd = os.open(link, os.O_RDONLY | pfs.NOFOLLOW)
        os.close(fd)


def test_no_fcntl_at_module_import():
    """Keep platform-only primitives inside the small portability module."""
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
    """Run the account CLI directly without a caller-supplied application path."""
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
    """Reject a world-readable private account file on POSIX."""
    from app import account_cli
    path = tmp_path / 'private.json'
    path.write_text('{}')
    path.chmod(0o644)
    with pytest.raises(ValueError, match='^UNSAFE_PRIVATE_FILE$'):
        account_cli.private_json(path)


@pytest.mark.skipif(os.name == 'nt', reason='POSIX UID')
def test_owned_effective_uid(tmp_path, monkeypatch):
    """Use effective UID ownership when constructing the ASR socket transport."""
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
        """Return synthetic ASR socket ownership and delegate other stat calls."""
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
    """Open files read-write for Windows fsync and read-only for POSIX fsync."""
    import builtins
    path = tmp_path / 'file'
    path.write_bytes(b'durable')
    original_open = builtins.open
    modes = []
    synced = []
    monkeypatch.setattr(os, 'fsync', lambda fd: synced.append(fd))
    def record_open(path, mode):
        """Record the requested mode and delegate to the real open function."""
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
    """Allow POSIX directory sync without the directory-only flag."""
    monkeypatch.setattr(pfs, 'WINDOWS', False)
    flags = []
    monkeypatch.setattr(os, 'open', lambda path, value: flags.append(value) or 123)
    monkeypatch.setattr(os, 'fsync', lambda fd: None)
    monkeypatch.setattr(os, 'close', lambda fd: None)
    pfs.fsync_dir(tmp_path, directory=False)
    assert flags == [os.O_RDONLY]


def test_windows_blocking_lock_retries(tmp_path, monkeypatch):
    """Retry transient Windows lock conflicts while resetting the byte offset."""
    import errno
    import sys
    calls = []
    def locking(fd, mode, size):
        """Fail twice with contention after moving the descriptor offset, then allow acquisition."""
        calls.append((mode, size, os.lseek(fd, 0, 1)))
        os.lseek(fd, 5, 0)
        if len(calls) < 3:
            raise OSError(errno.EACCES, 'locked')
    monkeypatch.setitem(sys.modules, 'msvcrt', SimpleNamespace(LK_LOCK=2, LK_NBLCK=1, locking=locking))
    monkeypatch.setattr(pfs, 'WINDOWS', True)
    monkeypatch.setattr(pfs.time, 'monotonic', lambda: 0)
    monkeypatch.setattr(pfs.time, 'sleep', lambda _delay: None)
    with (tmp_path / 'lock').open('w+b') as stream:
        pfs.lock(stream.fileno(), blocking=True)
    # Each retry must reset the descriptor to byte zero despite the failed lock moving it.
    assert calls == [(1, 1, 0)] * 3


def test_windows_blocking_lock_gives_up_after_deadline(tmp_path, monkeypatch):
    """Propagate the original contention error when the lock deadline expires."""
    import errno
    import itertools
    import sys
    calls = []
    error = OSError(getattr(errno, 'EDEADLOCK', errno.EDEADLK), 'persistent failure')
    def locking(*args):
        """Raise the same persistent lock error and guard against unbounded attempts."""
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
    """Propagate non-contention Windows lock errors immediately."""
    import errno
    import sys
    error = OSError(errno.EIO, 'io failure')
    def locking(*args):
        """Raise a non-contention I/O error to verify immediate propagation."""
        raise error
    monkeypatch.setitem(sys.modules, 'msvcrt', SimpleNamespace(LK_LOCK=1, LK_NBLCK=2, locking=locking))
    monkeypatch.setattr(pfs, 'WINDOWS', True)
    with (tmp_path / 'lock').open('w+b') as stream:
        with pytest.raises(OSError) as caught:
            pfs.lock(stream.fileno(), blocking=True)
    assert caught.value is error


@pytest.fixture
def windows_lock_lab(monkeypatch):
    """Return a fake Windows lock implementation and advancing clock for retry tests."""
    import sys
    lab = SimpleNamespace(now=0.0, calls=[], sleeps=[], error=OSError(errno.EACCES, 'locked'))
    def locking(*args):
        """Record each lock attempt and raise the current contention error."""
        lab.calls.append(args)
        raise lab.error
    def sleep(delay):
        """Record the backoff and advance the fake clock without waiting."""
        lab.sleeps.append(delay)
        lab.now += delay
    lab.msvcrt = SimpleNamespace(LK_LOCK=1, LK_NBLCK=2, locking=locking)
    monkeypatch.setitem(sys.modules, 'msvcrt', lab.msvcrt)
    monkeypatch.setattr(pfs, 'WINDOWS', True)
    monkeypatch.setattr(pfs.time, 'monotonic', lambda: lab.now)
    monkeypatch.setattr(pfs.time, 'sleep', sleep)
    return lab


def test_windows_blocking_lock_uses_nonblocking_mode(tmp_path, windows_lock_lab):
    """Use nonblocking msvcrt calls even for a blocking lock request."""
    lab = windows_lock_lab
    lab.msvcrt.locking = lambda *args: lab.calls.append(args)
    with (tmp_path / 'lock').open('w+b') as stream:
        pfs.lock(stream.fileno(), blocking=True)
        assert lab.calls == [(stream.fileno(), lab.msvcrt.LK_NBLCK, 1)]
    assert lab.sleeps == []


@pytest.mark.parametrize('retry_errno', [errno.EACCES, getattr(errno, 'EDEADLOCK', errno.EDEADLK)])
def test_windows_blocking_lock_succeeds_before_deadline(tmp_path, windows_lock_lab, retry_errno):
    """Retry supported contention errors with bounded backoff until success."""
    lab = windows_lock_lab
    def locking(*args):
        """Inject three contention errors before allowing the fourth attempt."""
        lab.calls.append(args)
        if len(lab.calls) <= 3:
            raise OSError(retry_errno, 'locked')
    lab.msvcrt.locking = locking
    with (tmp_path / 'lock').open('w+b') as stream:
        assert pfs.lock(stream.fileno(), blocking=True) is None
    assert len(lab.calls) == 4
    assert len(lab.sleeps) == 3
    assert all(0 < delay <= pfs.WINDOWS_LOCK_SLEEP_MAX for delay in lab.sleeps)
    assert lab.sleeps == pytest.approx([0.01, 0.02, 0.04])


@pytest.mark.parametrize('retry_errno', [errno.EACCES, getattr(errno, 'EDEADLOCK', errno.EDEADLK)])
def test_windows_blocking_lock_deadline_strict(tmp_path, monkeypatch, windows_lock_lab, retry_errno):
    """Cap each lock sleep at the remaining deadline and propagate the original error."""
    lab = windows_lock_lab
    lab.error = OSError(retry_errno, 'locked')
    monkeypatch.setattr(pfs, 'WINDOWS_LOCK_TIMEOUT', 1)
    with (tmp_path / 'lock').open('w+b') as stream:
        with pytest.raises(OSError) as caught:
            pfs.lock(stream.fileno(), blocking=True)
    assert caught.value is lab.error
    assert 1 <= lab.now <= 1 + pfs.WINDOWS_LOCK_SLEEP_MAX
    assert all(0 < delay <= pfs.WINDOWS_LOCK_SLEEP_MAX for delay in lab.sleeps)
    assert max(lab.sleeps) == pfs.WINDOWS_LOCK_SLEEP_MAX
    assert lab.now == pytest.approx(1)
    assert lab.sleeps[-1] < pfs.WINDOWS_LOCK_SLEEP_MAX


def test_windows_blocking_lock_no_attempt_after_deadline(tmp_path, monkeypatch, windows_lock_lab):
    """Stop lock attempts after an attempt crosses the deadline."""
    lab = windows_lock_lab
    monkeypatch.setattr(pfs, 'WINDOWS_LOCK_TIMEOUT', 1)
    def locking(*args):
        """Advance past the deadline on the second failure to forbid another attempt."""
        lab.calls.append(args)
        if len(lab.calls) == 2:
            lab.now = 2
        raise lab.error
    lab.msvcrt.locking = locking
    with (tmp_path / 'lock').open('w+b') as stream:
        with pytest.raises(OSError) as caught:
            pfs.lock(stream.fileno(), blocking=True)
    assert caught.value is lab.error
    assert len(lab.calls) == 2
    assert lab.sleeps == [0.01]


def test_windows_blocking_lock_frozen_clock_terminates(tmp_path, monkeypatch, windows_lock_lab):
    """Bound lock attempts even when the monotonic clock is frozen."""
    lab = windows_lock_lab
    monkeypatch.setattr(pfs.time, 'monotonic', lambda: 0)
    # A frozen clock cannot be the sole termination condition for contention retries.
    monkeypatch.setattr(pfs, 'WINDOWS_LOCK_MAX_ATTEMPTS', 5)
    with (tmp_path / 'lock').open('w+b') as stream:
        with pytest.raises(OSError) as caught:
            pfs.lock(stream.fileno(), blocking=True)
    assert caught.value is lab.error
    assert len(lab.calls) == 5


def test_windows_blocking_lock_ebadf_does_not_retry(tmp_path, windows_lock_lab):
    """Reject bad descriptors without retry or sleep."""
    lab = windows_lock_lab
    lab.error = OSError(errno.EBADF, 'bad descriptor')
    with (tmp_path / 'lock').open('w+b') as stream:
        with pytest.raises(OSError) as caught:
            pfs.lock(stream.fileno(), blocking=True)
    assert caught.value is lab.error
    assert len(lab.calls) == 1
    assert lab.sleeps == []


@pytest.mark.parametrize('existing', [False, True])
def test_model_settings_lock_failure_does_not_write(tmp_path, monkeypatch, existing):
    """Preserve existing or absent settings when lock acquisition fails."""
    from app import model_settings
    from test_model_switch import configure
    folder = tmp_path / 'model-settings'
    if existing:
        configure(tmp_path, monkeypatch)
        value = model_settings.load()
        value['version'] += 1
    else:
        folder.mkdir(mode=0o700)
        monkeypatch.setenv('A1_MODEL_SETTINGS_DIR', str(folder))
        value = {'schema_version': 1, 'version': 1,
                 'active': {'provider': 'qwen', 'model': 'qwen3.8-flash'},
                 'keys': {'qwen': {'key': 'SYNTHETIC-LOCK-KEY', 'updated_at': '2026-11-25T00:00:00+00:00'}},
                 'checked_at': None, 'status': 'unverified', 'audit': []}
    settings = folder / 'settings.json'
    before = settings.read_bytes() if existing else None
    calls = []
    def fail_lock(fd, *, blocking):
        """Record the request and fail before settings can be read or written."""
        calls.append((fd, blocking))
        raise OSError(errno.EACCES, 'lock timeout')
    monkeypatch.setattr(pfs, 'lock', fail_lock)
    # Acquiring the lock is a precondition for reading as well as replacing private settings.
    monkeypatch.setattr(model_settings, 'load', lambda: pytest.fail('settings read after lock failure'))
    with pytest.raises(model_settings.ModelError, match='^MODEL_SETTINGS_INVALID$'):
        model_settings.save(value, expected_version=1 if existing else 0)
    assert len(calls) == 1 and calls[0][1] is True
    assert settings.exists() is existing
    if existing:
        assert settings.read_bytes() == before
    assert not list(folder.glob('.settings-*'))


def _load_state_cli():
    """Load state_cli directly for publication-helper tests."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        'platform_fs_state_cli', Path(__file__).resolve().parents[1] / 'tools/state_cli.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_state_cli_publish_windows_branch(tmp_path, monkeypatch):
    """Publish a staged directory on Windows without replacing an existing target."""
    state_cli = _load_state_cli()
    monkeypatch.setattr(state_cli, 'WINDOWS', True)
    staging = tmp_path / 'staging'
    staging.mkdir()
    (staging / 'data').write_bytes(b'backup')
    target = tmp_path / 'target'
    original_rename = os.rename
    def windows_rename(source, destination):
        """Require an absent destination before the simulated Windows rename."""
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
    """Preserve competing destination and staging data when Windows rename loses a race."""
    state_cli = _load_state_cli()
    monkeypatch.setattr(state_cli, 'WINDOWS', True)
    staging = tmp_path / 'staging'
    staging.mkdir()
    (staging / 'data').write_bytes(b'backup')
    target = tmp_path / 'target'
    def competing_rename(source, destination):
        """Create a competing destination and raise a collision without replacing it."""
        destination.mkdir()
        (destination / 'competitor').write_bytes(b'preserve')
        raise FileExistsError('destination occupied')
    monkeypatch.setattr(os, 'rename', competing_rename)
    with pytest.raises(state_cli.StateError, match='^DESTINATION_EXISTS$'):
        state_cli._publish(staging, target)
    assert (target / 'competitor').read_bytes() == b'preserve'
    assert (staging / 'data').read_bytes() == b'backup'
