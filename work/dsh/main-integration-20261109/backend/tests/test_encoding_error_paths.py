"""Test controlled errors for unreadable roster and synthetic approval files.
The pilot fixture, temporary malformed files and ManifestPath fake isolate the
roster API, import CLI and synthetic-validation manifest lookup.
Invalid bytes or schema must fail closed without invoking roster import.
"""
import json
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from test_personal_pilot import pilot


@pytest.mark.parametrize('content', [b'\xb4\xed\xce\xf3{', b'{not json', b'[]'])
def test_roster_unreadable_file_is_format_invalid(pilot, content):
    """Map malformed roster bytes or structure to a controlled unavailable capability and HTTP error."""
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
    """Exit with a sanitized blocked result before importing an unreadable roster file."""
    from app import local_roster
    path = tmp_path / 'roster.json'
    if content is not None:
        path.write_bytes(content)
    # Unreadable input must stop before an importer can mutate fixture state.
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
    """Reject missing or malformed approval manifests with the controlled unavailable error."""
    from app import synthetic_validation
    path = tmp_path / 'manifest.json'
    if content is not None:
        path.write_bytes(content)

    class ManifestPath:
        """Redirect the manifest filename lookup to a temporary damaged fixture."""
        def with_name(self, name):
            """Return the fixture manifest path regardless of the requested sibling name."""
            return path

    monkeypatch.setattr(synthetic_validation, 'Path', lambda value: ManifestPath())
    with pytest.raises(HTTPException) as error:
        synthetic_validation.approved_audio('0' * 64)
    assert error.value.status_code == 503
    assert error.value.detail == 'SYNTHETIC_MANIFEST_UNAVAILABLE'


def test_synthetic_manifest_valid_still_matches():
    """Accept an approved audio hash and reject an unknown hash in the bundled manifest."""
    from app import synthetic_validation
    path = Path(synthetic_validation.__file__).with_name('approved-synthetic-model-results.json')
    value = json.loads(path.read_text(encoding='utf-8'))
    assert synthetic_validation.approved_audio(value['cases'][0]['audio_sha256']) is True
    assert synthetic_validation.approved_audio('0' * 64) is False
