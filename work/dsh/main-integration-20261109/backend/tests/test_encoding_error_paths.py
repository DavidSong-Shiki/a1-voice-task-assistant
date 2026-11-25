"""Unreadable roster and approval files fail with controlled business errors."""
import json
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from test_personal_pilot import pilot


@pytest.mark.parametrize('content', [b'\xb4\xed\xce\xf3{', b'{not json', b'[]'])
def test_roster_unreadable_file_is_format_invalid(pilot, content):
    from app import local_roster
    path = pilot.state / 'config/local-employee-roster.json'
    path.write_bytes(content)
    path.chmod(0o600)
    result = local_roster.capability()
    assert result['ready'] is False
    assert result['code'] == 'ROSTER_FORMAT_INVALID'
    with pytest.raises(HTTPException) as error:
        local_roster.public_people()
    assert error.value.status_code == 409
    assert error.value.detail == 'ROSTER_FORMAT_INVALID'


@pytest.mark.parametrize('content', [b'\xb4\xed\xce\xf3', b'{', None])
def test_roster_cli_rejects_unreadable_import_file(tmp_path, monkeypatch, capsys, content):
    from app import local_roster
    path = tmp_path / 'roster.json'
    if content is not None:
        path.write_bytes(content)
    monkeypatch.setattr(local_roster, 'import_roster', lambda *args, **kwargs: pytest.fail('import_roster must not be called'))
    monkeypatch.setattr(sys, 'argv', ['local_roster', 'import', '--state-dir', str(tmp_path),
                                    '--private-config', str(tmp_path / 'private.json'), '--file', str(path),
                                    '--authority-ref', 'synthetic:encoding-test',
                                    '--expires-at', '2026-11-26T00:00:00+00:00'])
    with pytest.raises(SystemExit) as error:
        local_roster.main()
    assert error.value.code == 2
    output = capsys.readouterr()
    assert output.out == '{"state":"blocked","code":"ROSTER_IMPORT_FILE_INVALID"}\n'
    assert output.err == ''


@pytest.mark.parametrize('content', [b'\xb4\xed', b'{', b'{}', b'{"cases":[1]}', None])
def test_synthetic_manifest_damage_fails_closed(monkeypatch, tmp_path, content):
    from app import synthetic_validation
    path = tmp_path / 'manifest.json'
    if content is not None:
        path.write_bytes(content)

    class ManifestPath:
        def with_name(self, name):
            return path

    monkeypatch.setattr(synthetic_validation, 'Path', lambda value: ManifestPath())
    with pytest.raises(HTTPException) as error:
        synthetic_validation.approved_audio('0' * 64)
    assert error.value.status_code == 503
    assert error.value.detail == 'SYNTHETIC_MANIFEST_UNAVAILABLE'


def test_synthetic_manifest_valid_still_matches():
    from app import synthetic_validation
    path = Path(synthetic_validation.__file__).with_name('approved-synthetic-model-results.json')
    value = json.loads(path.read_text(encoding='utf-8'))
    assert synthetic_validation.approved_audio(value['cases'][0]['audio_sha256']) is True
    assert synthetic_validation.approved_audio('0' * 64) is False
