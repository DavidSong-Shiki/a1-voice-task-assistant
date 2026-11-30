"""Stop-file entrypoint checks with a fake worker; no provider calls.
Test owner_push_admin CLI stop-file handling and its watcher.
A fake async worker, temporary paths, and bounded threads exercise operator shutdown without provider calls; fixture teardown restores signal handlers.
"""
import asyncio
import json
import signal
import sys
import threading
import time

import pytest

import owner_push_admin
from test_personal_pilot import pilot


@pytest.fixture
def worker_cli(monkeypatch, tmp_path, pilot):
    """Configure synthetic CLI arguments and a bounded fake worker while restoring signal handlers afterward."""
    import directory_admin
    from app import owner_push_worker

    (tmp_path / 'config').mkdir()
    monkeypatch.setattr(directory_admin, 'configure', lambda args: None)
    monkeypatch.setattr(sys, 'argv', [
        'owner_push_admin.py', 'run-worker', '--state-dir', str(tmp_path),
        '--private-config', str(tmp_path / 'private.json'),
        '--organization-id', 'SYNTHETIC-ORG', '--owner-scope-sha256', 'a' * 64,
    ])
    settings = {'timeout': 5.0}
    stops = []

    async def run(stop):
        """Wait for the supplied stop event or the fixture timeout and report the observed state."""
        stops.append(stop)
        deadline = time.monotonic() + settings['timeout']
        while not stop.is_set() and time.monotonic() < deadline:
            await asyncio.sleep(0.1)
        return {'state': 'stopped', 'code': 'TEST'} if stop.is_set() else {'state': 'timeout'}

    monkeypatch.setattr(owner_push_worker, 'run', run)
    # The real CLI installs process signal handlers; restore them so later tests remain isolated.
    handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    yield tmp_path / 'config' / 'owner-push-worker.stop', settings
    for stop in stops:
        stop.set()
    for sig, handler in handlers.items():
        signal.signal(sig, handler)


def test_stop_file_created_later_stops_worker(worker_cli, capsys):
    """Stop a running worker when the marker appears and leave the marker intact."""
    path, _ = worker_cli

    def create_later():
        """Create the stop marker after the worker has had time to start."""
        time.sleep(0.5)
        path.touch()

    creator = threading.Thread(target=create_later)
    creator.start()
    start = time.monotonic()
    try:
        assert owner_push_admin.main() == 0
        elapsed = time.monotonic() - start
    finally:
        # Always join the creator thread so its delayed write cannot escape the test.
        creator.join(timeout=2)
    assert not creator.is_alive()
    assert json.loads(capsys.readouterr().out) == {'state': 'stopped', 'code': 'TEST'}
    assert elapsed < 3
    assert path.exists()


def test_stop_file_present_at_start_stops_immediately(worker_cli, capsys):
    """Honor an existing stop marker immediately without deleting it."""
    path, _ = worker_cli
    path.touch()
    start = time.monotonic()
    assert owner_push_admin.main() == 0
    assert time.monotonic() - start < 2
    assert json.loads(capsys.readouterr().out) == {'state': 'stopped', 'code': 'TEST'}
    assert path.exists()


def test_no_stop_file_does_not_stop(worker_cli, capsys):
    """Let the fake worker reach its own timeout when no marker exists."""
    path, settings = worker_cli
    settings['timeout'] = 1.5
    assert owner_push_admin.main() == 0
    assert json.loads(capsys.readouterr().out) == {'state': 'timeout'}
    assert not path.exists()


def test_watch_stop_file_unit(tmp_path):
    """Set the shared stop event and exit the watcher after detecting the marker."""
    path = tmp_path / 'owner-push-worker.stop'
    stop = threading.Event()
    watcher = threading.Thread(target=owner_push_admin.watch_stop_file,
                               args=(path, stop), kwargs={'interval': 0.05}, daemon=True)
    watcher.start()
    try:
        assert watcher.is_alive()
        assert not stop.is_set()
        path.touch()
        assert stop.wait(timeout=1)
        watcher.join(timeout=1)
        assert not watcher.is_alive()
        assert path.exists()
    finally:
        stop.set()
        watcher.join(timeout=1)
