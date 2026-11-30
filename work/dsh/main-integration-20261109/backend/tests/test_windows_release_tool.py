"""Test the Windows release helper using temporary trees and SQLite databases.
Subprocess calls exercise manifests, backups, copies, and retained assets; a local
HTTP fake checks postverify hashes, redirects, and anonymous access without deployment."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

TOOL = Path(__file__).resolve().parents[1] / 'deploy/windows/release_tool.py'
spec = importlib.util.spec_from_file_location('windows_release_tool', TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def run(*args):
    """Run the release helper locally and return its exit code and decoded JSON report."""
    result = subprocess.run([sys.executable, str(TOOL), *map(str, args)], capture_output=True,
                            text=True, encoding='utf-8')
    return result.returncode, json.loads(result.stdout)


def test_manifest_and_verify_tree_exact_match(tmp_path):
    """Tree verification detects extra, missing, and altered files with optional cache-bytecode exclusion."""
    root = tmp_path / 'app'
    root.mkdir()
    (root / 'a.py').write_text('x=1\n', encoding='utf-8')
    manifest = tmp_path / 'manifest.json'
    assert run('manifest', '--root', root, '--out', manifest)[0] == 0
    def verify(*extra):
        """Verify the current temporary tree against its manifest with optional extra arguments."""
        return run('verify-tree', '--root', root, '--manifest', manifest, *extra)
    assert verify()[0] == 0
    (root / 'extra').write_bytes(b'e')
    code, report = verify()
    assert code == 1 and report['extra'] == 1 and report['missing'] == report['mismatch'] == 0
    (root / 'extra').unlink()
    original = (root / 'a.py').read_bytes()
    (root / 'a.py').unlink()
    code, report = verify()
    assert code == 1 and report['missing'] == 1 and report['extra'] == report['mismatch'] == 0
    (root / 'a.py').write_bytes(original.replace(b'1', b'2'))
    code, report = verify()
    assert code == 1 and report['mismatch'] == 1 and report['missing'] == report['extra'] == 0
    (root / 'a.py').write_bytes(original)
    (root / '__pycache__').mkdir()
    (root / '__pycache__/x.pyc').write_bytes(b'cache')
    assert verify()[1]['extra'] == 1
    assert verify('--ignore-pycache')[0] == 0


def test_ignore_pycache_keeps_root_pyc_extra(tmp_path):
    """Ignoring cache directories must still flag executable bytecode at the tree root."""
    root = tmp_path / 'app'
    root.mkdir()
    manifest = tmp_path / 'manifest.json'
    assert run('manifest', '--root', root, '--out', manifest)[0] == 0
    (root / 'extra.pyc').write_bytes(b'executable')
    code, report = run('verify-tree', '--root', root, '--manifest', manifest, '--ignore-pycache')
    assert code == 1 and report['extra'] == 1 and report['extra_first'] == ['extra.pyc']


def test_manifest_only_excludes_pycache_bytecode(tmp_path):
    """Manifest generation excludes only cache bytecode and honors explicitly required bytecode hashes."""
    (tmp_path / '__pycache__').mkdir()
    (tmp_path / '__pycache__/x.pyc').write_bytes(b'cache')
    (tmp_path / '__pycache__/keep.txt').write_bytes(b'not bytecode')
    (tmp_path / 'extra.pyc').write_bytes(b'executable')
    manifest = tmp_path.parent / (tmp_path.name + '-manifest.json')
    assert run('manifest', '--root', tmp_path, '--out', manifest)[0] == 0
    assert set(json.loads(manifest.read_text(encoding='utf-8'))) == {'__pycache__/keep.txt', 'extra.pyc'}
    assert run('verify-tree', '--root', tmp_path, '--manifest', manifest, '--ignore-pycache')[0] == 0
    # A trusted manifest can explicitly require bytecode, even inside __pycache__.
    entries = json.loads(manifest.read_text(encoding='utf-8'))
    entries['__pycache__/x.pyc'] = hashlib.sha256(b'original').hexdigest()
    manifest.write_text(json.dumps(entries), encoding='utf-8')
    code, report = run('verify-tree', '--root', tmp_path, '--manifest', manifest, '--ignore-pycache')
    assert code == 1 and report['mismatch'] == 1


def test_manifest_refuses_existing_output(tmp_path):
    """Manifest creation refuses to overwrite an existing output file."""
    root = tmp_path / 'app'
    root.mkdir()
    output = tmp_path / 'manifest.json'
    output.write_text('unchanged', encoding='utf-8')
    assert run('manifest', '--root', root, '--out', output)[0] == 1
    assert output.read_text(encoding='utf-8') == 'unchanged'


def test_syntax_reports_broken_file(tmp_path):
    """Syntax checking reports application errors, skips excluded trees, and writes no bytecode."""
    (tmp_path / 'bad.py').write_text('def broken(:', encoding='utf-8')
    (tmp_path / 'tests').mkdir()
    (tmp_path / 'tests/ignored.py').write_text('bad(', encoding='utf-8')
    (tmp_path / 'vendor').mkdir()
    (tmp_path / 'vendor/ignored.py').write_text('bad(', encoding='utf-8')
    code, report = run('syntax', '--root', tmp_path)
    assert code == 1 and [f['file'] for f in report['failed']] == ['bad.py']
    assert not list(tmp_path.rglob('*.pyc'))


def test_backup_state_snapshot_and_exclusions(tmp_path):
    """State backup snapshots SQLite and required files while excluding transient data and refusing overwrite."""
    state = tmp_path / 'state'
    (state / 'data/database-owner').mkdir(parents=True)
    with sqlite3.connect(state / 'data/trial.sqlite3') as db:
        db.execute('create table records (id integer)')
        db.executemany('insert into records values (?)', [(1,), (2,), (3,)])
    for name, content in {'data/trial.sqlite3-wal': 'wal', 'data/trial.sqlite3-shm': 'shm',
                          'config/a.json': '{"中文":true}', 'media/x.audio': 'sound',
                          'state.json': '{}', 'logs/l.txt': 'log', 'backups/b': 'backup'}.items():
        path = state / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
    out = tmp_path / 'backup'
    code, report = run('backup-state', '--state-dir', state, '--out', out)
    assert code == 0 and report['records'] == 3
    with sqlite3.connect(out / 'data/trial.sqlite3') as db:
        assert db.execute('pragma integrity_check').fetchone() == ('ok',)
        assert db.execute('select count(*) from records').fetchone() == (3,)
    manifest = json.loads((out / 'manifest.json').read_text(encoding='utf-8'))
    assert manifest['records'] == 3 and manifest['source'] == str(state) and manifest['created_at']
    assert set(manifest['files']) == {'data/trial.sqlite3', 'config/a.json', 'media/x.audio', 'state.json'}
    assert not (out / 'data/database-owner').exists()
    assert not (out / 'logs').exists() and not (out / 'backups').exists()
    for name, sha in manifest['files'].items():
        assert hashlib.sha256((out / name).read_bytes()).hexdigest() == sha
    before = tool.hashes(out)
    assert run('backup-state', '--state-dir', state, '--out', out)[0] == 1
    assert tool.hashes(out) == before
    assert not list(tmp_path.glob('backup.tmp-*'))


def test_copy_verify_detects_corruption(tmp_path, monkeypatch):
    """Copy verification removes a corrupted destination and refuses to overwrite an existing valid copy."""
    src = tmp_path / 'src'
    src.mkdir()
    (src / 'a').write_bytes(b'original')
    normal = tmp_path / 'normal'
    assert run('copy-verify', '--src', src, '--dst', normal)[0] == 0
    assert tool.hashes(normal) == tool.hashes(src)
    original_copy = tool.shutil.copy2
    def corrupt(source, destination):
        """Copy a file and alter the destination bytes to simulate transfer corruption."""
        original_copy(source, destination)
        Path(destination).write_bytes(b'corrupted')
    monkeypatch.setattr(tool.shutil, 'copy2', corrupt)
    bad = tmp_path / 'bad'
    with pytest.raises(ValueError, match='verification'):
        tool.copy_verify(src, bad)
    assert not bad.exists()
    with pytest.raises(ValueError, match='exists'):
        tool.copy_verify(src, normal)
    assert (normal / 'a').read_bytes() == b'original'


def test_invalid_arguments_exit_codes(tmp_path):
    """Invalid commands and unsafe paths fail without writes and release IDs retain strict validation."""
    assert run('not-a-command')[0] == 2
    assert run('syntax')[0] == 2
    root = tmp_path / 'root'
    root.mkdir()
    manifest = tmp_path / 'manifest.json'
    manifest.write_text(json.dumps({'../escape': '0' * 64}), encoding='utf-8')
    before = tool.hashes(tmp_path)
    assert run('verify-tree', '--root', root, '--manifest', manifest)[0] == 1
    assert run('copy-verify', '--src', root, '--dst', root / 'nested')[0] == 1
    assert run('backup-state', '--state-dir', root, '--out', tmp_path / 'backup')[0] == 1
    assert tool.hashes(tmp_path) == before
    # Release IDs belong to PowerShell, whose parameter binder rejects '..' before any I/O.
    for name in ('release.ps1', 'rollback.ps1'):
        text = (TOOL.parent / name).read_text(encoding='utf-8')
        assert "ValidatePattern('^[a-z0-9-]{3,40}$')" in text


def test_backup_state_excludes_worker_stop_from_both_copies(tmp_path):
    """Both backup copies exclude the worker stop marker while preserving neighboring configuration files."""
    state = tmp_path / 'state'
    (state / 'data').mkdir(parents=True)
    (state / 'config').mkdir()
    with sqlite3.connect(state / 'data/trial.sqlite3') as db:
        db.execute('create table records (id integer)')
    # A restored stop marker would suppress the sender, so neither backup copy may retain it.
    marker = state / 'config/owner-push-worker.stop'
    marker.write_text('test-owner-token', encoding='utf-8')
    (state / 'config/keep.json').write_text('{}', encoding='utf-8')
    (state / 'config/owner-push-worker.stop.other').write_text('keep', encoding='utf-8')
    backup = tmp_path / 'backup'
    second = tmp_path / 'second'
    assert run('backup-state', '--state-dir', state, '--out', backup)[0] == 0
    assert run('copy-verify', '--src', backup, '--dst', second)[0] == 0
    assert marker.read_text(encoding='utf-8') == 'test-owner-token'
    for copy in (backup, second):
        assert not (copy / 'config/owner-push-worker.stop').exists()
        manifest = json.loads((copy / 'manifest.json').read_text(encoding='utf-8'))
        assert 'config/owner-push-worker.stop' not in manifest['files']
        for name in ('config/keep.json', 'config/owner-push-worker.stop.other'):
            assert (copy / name).read_bytes() == (state / name).read_bytes()
            assert name in manifest['files']


def test_retain_assets_and_extra_manifests(tmp_path):
    """Retention copies only missing assets and verifies combined manifests without overwriting candidate files."""
    prev, candidate = tmp_path / 'prev', tmp_path / 'candidate'
    old = {'web/app/assets/old.js': b'old app',
           'web/admin/assets/old.css': b'old admin',
           'web/app/assets/shared.js': b'old shared',
           'web/app/index.html': b'old html'}
    for name, body in old.items():
        path = prev / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    (candidate / 'web/app/assets').mkdir(parents=True)
    (candidate / 'web/app/assets/shared.js').write_bytes(b'new shared')
    main = tmp_path / 'main.json'
    assert run('manifest', '--root', candidate, '--out', main)[0] == 0
    retained = tmp_path / 'retained.json'
    before = tool.hashes(prev)
    assert run('retain-assets', '--prev', prev, '--candidate', candidate, '--out', retained) == (0, {'files': 2})
    assert tool.hashes(prev) == before
    # Open pages need old chunks, but a candidate's same-named asset must stay authoritative.
    assert (candidate / 'web/app/assets/shared.js').read_bytes() == b'new shared'
    assert not (candidate / 'web/app/index.html').exists()
    assert json.loads(retained.read_text()) == {
        name: hashlib.sha256(old[name]).hexdigest()
        for name in ('web/app/assets/old.js', 'web/admin/assets/old.css')}
    for name in json.loads(retained.read_text()):
        assert (candidate / name).read_bytes() == old[name]
    after = tool.hashes(candidate)
    assert run('retain-assets', '--prev', prev, '--candidate', candidate, '--out', retained)[0] == 1
    assert tool.hashes(candidate) == after
    verify = ('verify-tree', '--root', candidate, '--manifest', main, '--extra-manifest', retained)
    assert run(*verify)[0] == 0
    empty = tmp_path / 'empty.json'
    empty.write_text('{}')
    assert run(*verify, '--extra-manifest', empty)[0] == 0
    code, report = run(*verify, '--extra-manifest', retained)
    assert code == 1 and report['message'] == 'duplicate manifest path'
    duplicate = tmp_path / 'duplicate.json'
    duplicate.write_text(main.read_text())
    assert run(*verify, '--extra-manifest', duplicate)[0] == 1


@pytest.mark.parametrize('fault', [None, 'asset-sha', 'redirect-query', 'anonymous-200'])
def test_postverify_local_http(tmp_path, fault):
    """Postverify detects hash, redirect-query, and anonymous-access faults using a local HTTP fake."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from urllib.parse import urlsplit

    app = tmp_path / 'app'
    bodies = {'/app/': b'<script src="/app/assets/current.js"></script><link href="/app/assets/current.css" rel="stylesheet">',
              '/admin/': b'<html>admin</html>',
              '/app/assets/current.js': b'current js',
              '/app/assets/current.css': b'current css',
              '/app/assets/old.js': b'old js',
              '/admin/assets/old.css': b'old css'}
    for url, body in bodies.items():
        path = app / ('web' + url + ('index.html' if url.endswith('/') else ''))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    retained = tmp_path / 'retained.json'
    retained.write_text(json.dumps({'web' + url: hashlib.sha256(bodies[url]).hexdigest()
                                   for url in ('/app/assets/old.js', '/admin/assets/old.css')}))
    seen = []

    class Handler(BaseHTTPRequestHandler):
        """Serve candidate bytes and controlled HTTP faults for post-release verification tests."""
        def log_message(self, *args):
            """Suppress request logging from the local verification server."""
            pass

        def do_GET(self):
            """Serve fixture assets or legacy redirects while injecting the selected verification fault."""
            seen.append((self.path, self.headers.get('Host'), self.headers.get('X-Forwarded-Proto')))
            path = urlsplit(self.path).path
            body = b''
            if path in ('/leader/', '/employee/'):
                self.send_response(307)
                query = urlsplit(self.path).query
                self.send_header('Location', '/app/' + ('?' + query if query and fault != 'redirect-query' else ''))
            else:
                status = 401 if path == '/api/v1/tasks' and fault != 'anonymous-200' else 200
                self.send_response(status)
                body = bodies.get(path, b'healthy')
                if fault == 'asset-sha' and path == '/app/assets/current.js':
                    body = b'wrong'
            self.end_headers()
            self.wfile.write(body)

    # A sandbox bind denial is an environment error; Lead must rerun this test.
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        out = tmp_path / 'postverify.json'
        code, report = run('postverify', '--app', app, '--base-url', f'http://127.0.0.1:{server.server_port}',
                           '--host', 'release.example', '--retained', retained, '--out', out)
        assert code == (0 if fault is None else 1)
        assert report == json.loads(out.read_text())
        assert report['ok'] == (fault is None)
        assert len(report['checks']) == 13
        assert all(host == 'release.example' and proto == 'https' for _, host, proto in seen)
        assert len(seen) == 13  # redirects were never followed
        failed = [row['path'] for row in report['checks'] if not row['ok']]
        if fault is None:
            assert not failed
        elif fault == 'asset-sha':
            assert failed == ['/app/assets/current.js']
        elif fault == 'redirect-query':
            assert failed == ['/leader/?task_id=postverify-check', '/employee/?task_id=postverify-check&from=release']
        else:
            assert failed == ['/api/v1/tasks']
        assert all('body' not in row for row in report['checks'])
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
