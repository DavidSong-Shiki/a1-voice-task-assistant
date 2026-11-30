"""Create and verify local configuration snapshots for backup-config.ps1.
Use staged directories, file hashes and exclusive publication without following links.
Never log file contents or raw exception messages."""
import argparse
from datetime import datetime, timezone
import fnmatch
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import sys
import tempfile


class InvalidArguments(ValueError):
    """Distinguish invalid operator input from snapshot execution failures."""
    pass


def safe_path(value):
    """Return a normalized relative manifest path or reject traversal and Windows path syntax."""
    if not isinstance(value, str) or not value or '\\' in value or ':' in value:
        raise InvalidArguments('invalid relative path')
    p = PurePosixPath(value)
    if p.is_absolute() or any(x in ('', '.', '..') for x in value.split('/')):
        raise InvalidArguments('invalid relative path')
    return p


def no_links(path):
    """Reject symlinks and Windows reparse points anywhere in the path ancestry."""
    path = Path(path)
    for part in (path, *path.parents):
        if os.path.lexists(part):
            s = part.lstat()
            # The reparse-point bit also rejects Windows junctions, which is_symlink alone does not cover.
            if stat.S_ISLNK(s.st_mode) or getattr(s, 'st_file_attributes', 0) & 0x400:
                raise OSError('links refused')


def digest(path):
    """Hash a file only after checking its path for links."""
    no_links(path)
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def walk_error(error):
    """Propagate directory walk errors instead of accepting an incomplete inventory."""
    raise error


def files(root):
    """Return relative file paths for a real directory tree containing only regular files."""
    no_links(root)
    if not root.is_dir():
        raise OSError('not directory')
    result = {}
    for base, dirs, names in os.walk(root, followlinks=False, onerror=walk_error):
        for name in dirs + names:
            p = Path(base) / name
            no_links(p)
            if not p.is_dir():
                if not stat.S_ISREG(p.lstat().st_mode):
                    raise OSError('not regular file')
                result[p.relative_to(root).as_posix()] = p
    return result


def excluded(relative, patterns, *, is_dir=False):
    # Directory matches prune descendants; patterns use POSIX separators.
    """Match exclusions against a path and its ancestors using case-insensitive POSIX patterns."""
    parts = relative.split('/')
    candidates = ['/'.join(parts[:i]) for i in range(1, len(parts) + 1)]
    return any(fnmatch.fnmatchcase(candidate.lower(), pattern.replace('\\', '/').rstrip('/').lower())
               for candidate in candidates for pattern in patterns
               if not pattern.replace('\\', '/').endswith('/')
               or is_dir or candidate != relative)


def output_path(path):
    """Validate a new absolute destination with an existing parent and no links."""
    path = Path(path).absolute()
    no_links(path)
    if os.path.lexists(path):
        raise FileExistsError('destination exists')
    if not path.parent.is_dir():
        raise OSError('parent missing')
    return path


def snapshot(spec, out):
    """Stage specified configuration files, verify hashes and publish a new snapshot directory."""
    if not isinstance(spec, list) or not spec:
        raise InvalidArguments('invalid spec')
    entries = []
    for item in spec:
        if not isinstance(item, dict) or set(item) - {'src', 'dest', 'exclude'}:
            raise InvalidArguments('invalid spec')
        source = item.get('src')
        if not isinstance(source, str) or not Path(source).is_absolute():
            raise InvalidArguments('absolute source required')
        dest = safe_path(item.get('dest'))
        patterns = item.get('exclude', [])
        if not isinstance(patterns, list) or any(not isinstance(p, str) for p in patterns):
            raise InvalidArguments('invalid exclusions')
        entries.append((Path(source), dest, patterns))
    out = output_path(out)
    for source, _, _ in entries:
        if source == out or source in out.parents:
            raise InvalidArguments('output inside source')
    stage = Path(tempfile.mkdtemp(prefix='.' + out.name + '-', dir=out.parent))
    try:
        manifest = []
        used = set()
        created = datetime.now(timezone.utc).isoformat()
        for source, dest, patterns in entries:
            no_links(source)
            if source.is_dir():
                candidates = files(source)
                (stage / dest).mkdir(parents=True, exist_ok=True)
                for base, directories, _ in os.walk(source, followlinks=False, onerror=walk_error):
                    for directory in directories:
                        relative_dir = (Path(base) / directory).relative_to(source).as_posix()
                        if not excluded(relative_dir, patterns, is_dir=True):
                            (stage / dest / relative_dir).mkdir(parents=True, exist_ok=True)
            elif source.is_file() and stat.S_ISREG(source.lstat().st_mode):
                candidates = {'': source}
            else:
                raise OSError('source missing or unsupported')
            for relative, original in sorted(candidates.items()):
                if relative and excluded(relative, patterns):
                    continue
                target_name = (dest / relative).as_posix() if relative else dest.as_posix()
                # Reject collisions under Windows case-insensitive naming before any file can overwrite another.
                key = target_name.casefold()
                if key == 'manifest.json' or key in used:
                    raise InvalidArguments('duplicate destination')
                used.add(key)
                target = stage / target_name
                target.parent.mkdir(parents=True, exist_ok=True)
                no_links(original)
                shutil.copyfile(original, target, follow_symlinks=False)
                # Detect modification during the copy rather than blessing a partial copy.
                copied_hash = digest(target)
                if copied_hash != digest(original):
                    raise OSError('source changed')
                manifest.append({'path': target_name, 'size': target.stat().st_size,
                                 'sha256': copied_hash, 'source': str(original), 'created_at': created})
        (stage / 'manifest.json').write_text(json.dumps({'created_at': created, 'files': manifest},
                                                     ensure_ascii=False, indent=2), encoding='utf-8')
        if os.path.lexists(out):
            raise FileExistsError('destination exists')
        # Publish only the fully hashed staged snapshot under the requested final name.
        stage.rename(out)
        return {'ok': True, 'root': str(out), 'files': len(manifest),
                'bytes': sum(f['size'] for f in manifest)}
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def verify(root):
    """Compare a snapshot inventory and hashes with its manifest and return mismatch counts."""
    root = Path(root).absolute()
    actual = files(root)
    manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    expected = {}
    for entry in manifest['files']:
        name = safe_path(entry['path']).as_posix()
        if name == 'manifest.json' or name.casefold() in {n.casefold() for n in expected}:
            raise ValueError('invalid manifest')
        if not isinstance(entry['size'], int) or entry['size'] < 0:
            raise ValueError('invalid size')
        expected[name] = entry
    actual.pop('manifest.json', None)
    missing = len(expected.keys() - actual.keys())
    extra = len(actual.keys() - expected.keys())
    mismatch = sum(actual[n].stat().st_size != expected[n]['size'] or
                   digest(actual[n]) != expected[n]['sha256'] for n in expected.keys() & actual.keys())
    return {'ok': not (missing or extra or mismatch), 'root': str(root),
            'files': len(expected), 'bytes': sum(e['size'] for e in expected.values()),
            'missing': missing, 'extra': extra, 'mismatch': mismatch}


def copy_verify(src, dst):
    """Copy a verified snapshot into a new nonoverlapping destination and verify it again."""
    src = Path(src).absolute()
    dst = output_path(dst)
    if src == dst or src in dst.parents or dst in src.parents:
        raise InvalidArguments('overlapping directories')
    if not verify(src)['ok']:
        raise OSError('source verification failed')
    stage = Path(tempfile.mkdtemp(prefix='.' + dst.name + '-', dir=dst.parent))
    try:
        originals = files(src)
        for base, directories, _ in os.walk(src, followlinks=False, onerror=walk_error):
            for directory in directories:
                (stage / (Path(base) / directory).relative_to(src)).mkdir(parents=True, exist_ok=True)
        for name, original in originals.items():
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            no_links(original)
            shutil.copyfile(original, target, follow_symlinks=False)
        copied = files(stage)
        if originals.keys() != copied.keys() or any(digest(p) != digest(copied[n]) for n, p in originals.items()):
            raise OSError('copy mismatch')
        result = verify(stage)
        if not result['ok']:
            raise OSError('copy verification failed')
        if os.path.lexists(dst):
            raise FileExistsError('destination exists')
        stage.rename(dst)
        result['root'] = str(dst)
        return result
    finally:
        if stage.exists():
            shutil.rmtree(stage)


class JsonParser(argparse.ArgumentParser):
    """Turn parser failures into the CLI invalid-arguments result."""
    def error(self, message):
        """Raise a sanitized argument error without echoing the supplied value."""
        raise InvalidArguments('invalid command line')


def main(argv=None):
    """Dispatch snapshot, copy or verification and print a sanitized JSON result."""
    parser = JsonParser()
    commands = parser.add_subparsers(dest='command', required=True, parser_class=JsonParser)
    p = commands.add_parser('snapshot')
    p.add_argument('--spec', required=True)
    p.add_argument('--out', required=True)
    p = commands.add_parser('copy-verify')
    p.add_argument('--src', required=True)
    p.add_argument('--dst', required=True)
    p = commands.add_parser('verify')
    p.add_argument('--root', required=True)
    try:
        args = parser.parse_args(argv)
        if args.command == 'snapshot':
            try:
                spec = json.loads(Path(args.spec).read_text(encoding='utf-8'))
            except (ValueError, UnicodeError):
                raise InvalidArguments('invalid spec') from None
            result = snapshot(spec, args.out)
        elif args.command == 'copy-verify':
            result = copy_verify(args.src, args.dst)
        else:
            result = verify(args.root)
        code = 0 if result['ok'] else 1
    except InvalidArguments:
        result, code = {'ok': False, 'error': 'invalid_arguments'}, 2
    except Exception:
        result, code = {'ok': False, 'error': 'operation_failed'}, 1
    print(json.dumps(result, ensure_ascii=True))
    return code


if __name__ == '__main__':
    sys.exit(main())
