import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

TOOL = Path(__file__).resolve().parents[1] / 'deploy/windows/config_backup.py'
spec = importlib.util.spec_from_file_location('config_backup', TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def run(*args):
    result = subprocess.run([sys.executable, str(TOOL), *map(str, args)],
                            capture_output=True, text=True, encoding='utf-8')
    assert not result.stderr
    assert len(result.stdout.splitlines()) == 1
    return result.returncode, json.loads(result.stdout)


def make_snapshot(tmp_path):
    src = tmp_path / 'source'
    (src / '子目录').mkdir(parents=True)
    (src / '子目录/配置.txt').write_text('私密内容：你好', encoding='utf-8')
    (src / 'empty').mkdir()
    (src / 'step1').mkdir()
    (src / 'step1/x').write_text('excluded', encoding='utf-8')
    (src / 'a.tar.gz').write_bytes(b'excluded')
    out = tmp_path / 'snapshot'
    entries = [{'src': str(src), 'dest': 'private', 'exclude': ['step*/', '*.tar.gz']}]
    return src, out, entries


def test_snapshot_manifest_exclusions_and_existing_destination(tmp_path):
    src, out, entries = make_snapshot(tmp_path)
    specfile = tmp_path / 'spec.json'
    specfile.write_text(json.dumps(entries), encoding='utf-8')
    code, report = run('snapshot', '--spec', specfile, '--out', out)
    assert code == 0 and report['files'] == 1
    assert (out / 'private/empty').is_dir()
    assert not (out / 'private/step1').exists()
    assert '私密内容' not in json.dumps(report, ensure_ascii=False)
    manifest_bytes = (out / 'manifest.json').read_bytes()
    manifest = json.loads(manifest_bytes)
    assert len(manifest['files']) == 1
    item = manifest['files'][0]
    assert item['path'] == 'private/子目录/配置.txt'
    data = (src / '子目录/配置.txt').read_bytes()
    assert item['sha256'] == hashlib.sha256(data).hexdigest()
    assert item['size'] == len(data) == report['bytes']
    assert item['source'] == str(src / '子目录/配置.txt')
    assert item['created_at'] == manifest['created_at']
    assert run('verify', '--root', out)[0] == 0
    assert run('snapshot', '--spec', specfile, '--out', out)[0] == 1
    assert (out / 'manifest.json').read_bytes() == manifest_bytes
    assert not list(tmp_path.glob('.snapshot-*'))


@pytest.mark.parametrize('directory', [False, True])
def test_snapshot_refuses_symlink(tmp_path, directory):
    src, out, entries = make_snapshot(tmp_path)
    target = src / '子目录' if directory else src / '子目录/配置.txt'
    try:
        (src / 'link').symlink_to(target, target_is_directory=directory)
    except (OSError, NotImplementedError):
        pytest.skip('Windows symlink creation may require administrator/developer privileges')
    with pytest.raises(OSError):
        tool.snapshot(entries, out)
    assert not out.exists() and not list(tmp_path.glob('.snapshot-*'))


def test_copy_verify_success_and_corruption_cleanup(tmp_path, monkeypatch):
    _, out, entries = make_snapshot(tmp_path)
    tool.snapshot(entries, out)
    dst = tmp_path / 'second'
    assert tool.copy_verify(out, dst)['ok']
    assert tool.verify(dst)['ok']
    assert (dst / 'private/empty').is_dir()
    with pytest.raises(FileExistsError):
        tool.copy_verify(out, dst)
    assert tool.verify(dst)['ok']
    original_copy = tool.shutil.copyfile

    def corrupt(source, target, **kwargs):
        result = original_copy(source, target, **kwargs)
        if Path(target).name != 'manifest.json':
            Path(target).write_bytes(b'damaged')
        return result

    monkeypatch.setattr(tool.shutil, 'copyfile', corrupt)
    bad = tmp_path / 'bad-copy'
    with pytest.raises(OSError):
        tool.copy_verify(out, bad)
    assert not bad.exists() and not list(tmp_path.glob('.bad-copy-*'))
    assert tool.verify(out)['ok']


@pytest.mark.parametrize('change,counts', [('extra', (0, 1, 0)), ('missing', (1, 0, 0)),
                                          ('mismatch', (0, 0, 1))])
def test_verify_counts(tmp_path, change, counts):
    _, out, entries = make_snapshot(tmp_path)
    tool.snapshot(entries, out)
    file = out / 'private/子目录/配置.txt'
    if change == 'extra':
        (out / 'extra').write_bytes(b'x')
    elif change == 'missing':
        file.unlink()
    else:
        file.write_bytes(b'changed')
    code, report = run('verify', '--root', out)
    assert code == 1 and not report['ok']
    assert tuple(report[k] for k in ('missing', 'extra', 'mismatch')) == counts


@pytest.mark.parametrize('args', [[], ['unknown'], ['snapshot'], ['verify'],
                                  ['copy-verify', '--src', 'x']])
def test_invalid_cli_arguments(args):
    code, report = run(*args)
    assert code == 2 and report == {'ok': False, 'error': 'invalid_arguments'}


@pytest.mark.parametrize('dest', ['../escape', '/absolute', 'C:/absolute', 'a/../escape', 'manifest.json'])
def test_invalid_spec_destinations(tmp_path, dest):
    src, out, entries = make_snapshot(tmp_path)
    entries[0]['dest'] = dest
    if dest == 'manifest.json':
        entries[0]['src'] = str(src / '子目录/配置.txt')
    specfile = tmp_path / 'spec.json'
    specfile.write_text(json.dumps(entries), encoding='utf-8')
    code, report = run('snapshot', '--spec', specfile, '--out', out)
    assert code == 2 and report['error'] == 'invalid_arguments'
    assert not out.exists() and not (tmp_path / 'escape').exists()


def test_deploy_directory_only_exclusion_preserves_step_script(tmp_path):
    deploy = tmp_path / 'deploy'
    (deploy / 'step1').mkdir(parents=True)
    (deploy / 'step1/run.cmd').write_bytes(b'excluded')
    (deploy / 'step-live.ps1').write_bytes(b'required-script')
    out = tmp_path / 'backup'
    tool.snapshot([{'src': str(deploy), 'dest': 'deploy', 'exclude': ['step*/']}], out)
    assert not (out / 'deploy/step1').exists()
    assert (out / 'deploy/step-live.ps1').read_bytes() == b'required-script'
    assert tool.verify(out)['ok']
