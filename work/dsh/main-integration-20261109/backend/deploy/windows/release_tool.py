"""Offline release verification and state snapshots; standard library only."""
import argparse
from contextlib import closing
import ast
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path, PurePosixPath
import shutil
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from urllib import error, parse, request


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def files(root):
    root = Path(root)
    if not root.is_dir() or root.is_symlink() or getattr(root.lstat(), 'st_file_attributes', 0) & 0x400:
        raise ValueError('root must be a real directory')
    result = {}
    for path in sorted(root.rglob('*')):
        if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & 0x400:
            raise ValueError('links are not allowed')
        if path.is_file():
            result[path.relative_to(root).as_posix()] = path
    return result


def is_pycache(name):
    return '__pycache__' in PurePosixPath(name).parts[:-1] and name.endswith('.pyc')


def hashes(root):
    return {name: digest(path) for name, path in files(root).items()}


def write_json(path, value):
    with Path(path).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write('\n')


def destination(src, dst):
    src, dst = Path(src).resolve(), Path(dst).absolute()
    if dst.exists() or dst.is_symlink():
        raise ValueError('destination already exists')
    if dst.resolve() == src or src in dst.resolve().parents:
        raise ValueError('destination cannot be inside source')
    if not dst.parent.is_dir():
        raise ValueError('destination parent must exist')
    return src, dst


def backup_state(state_dir, out):
    src, dst = destination(state_dir, out)
    source_files = files(src)
    if 'manifest.json' in source_files:
        raise ValueError('state manifest.json is reserved')
    db = src / 'data/trial.sqlite3'
    if not db.is_file():
        raise ValueError('database missing')
    temp = Path(tempfile.mkdtemp(prefix=dst.name + '.tmp-', dir=dst.parent))
    try:
        for name, path in source_files.items():
            parts = PurePosixPath(name).parts
            if parts[0] in ('logs', 'backups') or name == 'data/trial.sqlite3':
                continue
            if parts[:2] == ('data', 'database-owner') or name == 'config/owner-push-worker.stop':
                continue
            if len(parts) == 2 and parts[0] == 'data' and (parts[1].endswith('.sqlite3-wal') or parts[1].endswith('.sqlite3-shm')):
                continue
            target = temp / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        (temp / 'data').mkdir(exist_ok=True)
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as source:
            with closing(sqlite3.connect(temp / 'data/trial.sqlite3')) as target:
                source.backup(target)
                if target.execute('pragma integrity_check').fetchall() != [('ok',)]:
                    raise ValueError('database integrity failed')
                records = target.execute('select count(*) from records').fetchone()[0]
        manifest = {'files': hashes(temp), 'records': records,
                    'created_at': datetime.now(timezone.utc).isoformat(), 'source': str(src)}
        write_json(temp / 'manifest.json', manifest)
        if dst.exists():
            raise ValueError('destination appeared')
        temp.rename(dst)
        return {'state': 'BACKED_UP', 'records': records, 'files': len(manifest['files'])}
    finally:
        if temp.exists():
            shutil.rmtree(temp)


def copy_verify(src, dst):
    src, dst = destination(src, dst)
    expected = hashes(src)
    # Own the destination before copying; never remove someone else's existing tree.
    dst.mkdir()
    try:
        for name, path in files(src).items():
            target = dst / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        if hashes(dst) != expected or hashes(src) != expected:
            raise ValueError('copy verification failed')
        return {'state': 'COPIED', 'files': len(expected)}
    except Exception:
        shutil.rmtree(dst)
        raise


def read_manifest(path):
    expected = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(expected, dict):
        raise ValueError('manifest must be an object')
    for name, value in expected.items():
        parts = PurePosixPath(name)
        if not name or parts.is_absolute() or '..' in parts.parts or '\\' in name or ':' in name or parts.as_posix() != name:
            raise ValueError('unsafe manifest path')
        if not isinstance(value, str) or len(value) != 64 or any(c not in '0123456789abcdef' for c in value):
            raise ValueError('invalid sha256')
    return expected


def retain_assets(prev, candidate, out):
    previous = files(prev)
    current = files(candidate)
    prev, candidate = Path(prev).resolve(), Path(candidate).resolve()
    if prev == candidate or prev in candidate.parents or candidate in prev.parents:
        raise ValueError('asset roots must not overlap')
    output = Path(out).absolute()
    if output.exists() or output.is_symlink():
        raise ValueError('output already exists')
    if any(root == output.resolve() or root in output.resolve().parents for root in (prev, candidate)):
        raise ValueError('manifest must be outside app trees')
    retained = {}
    for name, source in previous.items():
        if not name.startswith(('web/app/assets/', 'web/admin/assets/')) or name in current:
            continue
        target = candidate / name
        target.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation also refuses directory/file conflicts without overwriting.
        with source.open('rb') as src, target.open('xb') as dst:
            shutil.copyfileobj(src, dst)
        retained[name] = digest(target)
    write_json(output, retained)
    return {'files': len(retained)}


class AssetReferences(HTMLParser):
    def __init__(self):
        super().__init__()
        self.paths = set()

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key in ('src', 'href') and value and value.startswith('/app/assets/'):
                self.paths.add(value)


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def postverify(app, base_url, host, retained, task_id, out):
    output = Path(out)
    if output.exists() or output.is_symlink():
        raise ValueError('output already exists')
    # Never use environment proxies or follow an unexpected redirect off this host.
    url = parse.urlsplit(base_url)
    if url.scheme != 'http' or url.hostname != '127.0.0.1' or url.username or url.password or url.path not in ('', '/') or url.query or url.fragment:
        raise ValueError('base URL must be local HTTP on 127.0.0.1')
    opener = request.build_opener(request.ProxyHandler({}), NoRedirect())
    results = []

    def check(path, status=200, sha=None, location=None):
        row = {'path': path, 'expected_status': status}
        if sha is not None:
            row['expected_sha256'] = sha
        if location is not None:
            row['expected_location'] = location
        try:
            req = request.Request(base_url.rstrip('/') + path, headers={
                'Host': host, 'X-Forwarded-Proto': 'https'})
            try:
                response = opener.open(req, timeout=10)
            except error.HTTPError as exc:
                response = exc
            with response:
                row['status'] = response.code
                if sha is not None:
                    row['sha256'] = hashlib.sha256(response.read()).hexdigest()
                if location is not None:
                    row['location'] = response.headers.get('Location')
            row['ok'] = (row['status'] == status and
                         (sha is None or row['sha256'] == sha) and
                         (location is None or row['location'] == location))
        except Exception as exc:
            row.update(ok=False, error=type(exc).__name__)
        results.append(row)

    try:
        local = files(app)
        app_sha = digest(local['web/app/index.html'])
        admin_sha = digest(local['web/admin/index.html'])
        references = AssetReferences()
        references.feed(local['web/app/index.html'].read_text(encoding='utf-8'))
        retained_files = read_manifest(retained) if retained else {}
        for name in retained_files:
            if not name.startswith(('web/app/assets/', 'web/admin/assets/')):
                raise ValueError('retained path must be an app/admin asset')
        check('/healthz')
        task_query = 'task_id=' + parse.quote(task_id, safe='')
        check('/app/', sha=app_sha)
        check('/app/?' + task_query, sha=app_sha)
        for path in sorted(references.paths):
            relative = 'web' + parse.unquote(parse.urlsplit(path).path)
            if relative not in local:
                results.append({'path': path, 'ok': False, 'error': 'MissingLocalAsset'})
            else:
                check(path, sha=digest(local[relative]))
        for name, sha in retained_files.items():
            check('/' + parse.quote(name.removeprefix('web/'), safe='/'), sha=sha)
        check('/admin/', sha=admin_sha)
        for path, target in (('/leader/', '/app/'), ('/employee/', '/app/'),
                             ('/leader/?' + task_query, '/app/?' + task_query),
                             ('/employee/?' + task_query + '&from=release',
                              '/app/?' + task_query + '&from=release')):
            check(path, status=307, location=target)
        check('/api/v1/tasks', status=401)
    except Exception as exc:
        results.append({'ok': False, 'error': type(exc).__name__})
    report = {'checks': results, 'ok': all(row['ok'] for row in results)}
    write_json(output, report)
    return report


class Parser(argparse.ArgumentParser):
    def error(self, message):
        print(json.dumps({'error': message}, ensure_ascii=False))
        raise SystemExit(2)


def main(argv=None):
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')
    parser = Parser()
    commands = parser.add_subparsers(dest='command', required=True, parser_class=Parser)
    for name in ('syntax', 'manifest', 'verify-tree'):
        p = commands.add_parser(name)
        p.add_argument('--root', required=True)
        if name == 'manifest':
            p.add_argument('--out', required=True)
        if name == 'verify-tree':
            p.add_argument('--manifest', required=True)
            p.add_argument('--extra-manifest', action='append', default=[])
            p.add_argument('--ignore-pycache', action='store_true')
    p = commands.add_parser('backup-state')
    p.add_argument('--state-dir', required=True)
    p.add_argument('--out', required=True)
    p = commands.add_parser('copy-verify')
    p.add_argument('--src', required=True)
    p.add_argument('--dst', required=True)
    p = commands.add_parser('retain-assets')
    p.add_argument('--prev', required=True)
    p.add_argument('--candidate', required=True)
    p.add_argument('--out', required=True)
    p = commands.add_parser('postverify')
    p.add_argument('--app', required=True)
    p.add_argument('--base-url', required=True)
    p.add_argument('--host', required=True)
    p.add_argument('--retained')
    p.add_argument('--task-id', default='postverify-check')
    p.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    code = 0
    try:
        if args.command == 'retain-assets':
            result = retain_assets(args.prev, args.candidate, args.out)
        elif args.command == 'postverify':
            result = postverify(args.app, args.base_url, args.host, args.retained, args.task_id, args.out)
            code = int(not result['ok'])
        elif args.command == 'backup-state':
            result = backup_state(args.state_dir, args.out)
        elif args.command == 'copy-verify':
            result = copy_verify(args.src, args.dst)
        elif args.command == 'syntax':
            bad = []
            for name, path in files(args.root).items():
                if path.suffix != '.py' or any(p in ('tests', 'vendor') for p in PurePosixPath(name).parts[:-1]):
                    continue
                try:
                    ast.parse(path.read_text(encoding='utf-8').lstrip('\ufeff'), filename=name)
                except (SyntaxError, UnicodeError) as exc:
                    bad.append({'file': name, 'line': getattr(exc, 'lineno', None)})
            result = {'failed': bad, 'count': len(bad)}
            code = int(bool(bad))
        elif args.command == 'manifest':
            output = Path(args.out)
            if output.exists():
                raise ValueError('output already exists')
            result = {n: digest(p) for n, p in files(args.root).items()
                      if not is_pycache(n)}
            write_json(output, result)
            result = {'files': len(result)}
        else:
            expected = read_manifest(args.manifest)
            for path in args.extra_manifest:
                extra_manifest = read_manifest(path)
                if expected.keys() & extra_manifest.keys():
                    raise ValueError('duplicate manifest path')
                expected.update(extra_manifest)
            # Explicit manifest entries always remain subject to hash verification.
            actual = {n: h for n, h in hashes(args.root).items()
                      if n in expected or not (args.ignore_pycache and is_pycache(n))}
            missing = sorted(expected.keys() - actual.keys())
            extra = sorted(actual.keys() - expected.keys())
            mismatch = sorted(n for n in expected.keys() & actual.keys() if expected[n] != actual[n])
            result = {k: len(v) for k, v in [('missing', missing), ('extra', extra), ('mismatch', mismatch)]}
            result.update({k + '_first': v[:10] for k, v in [('missing', missing), ('extra', extra), ('mismatch', mismatch)]})
            code = int(bool(missing or extra or mismatch))
    except Exception as exc:
        result = {'error': type(exc).__name__, 'message': str(exc)}
        code = 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == '__main__':
    sys.exit(main())
