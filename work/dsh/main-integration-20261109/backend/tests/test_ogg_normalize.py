"""Synthetic Ogg pages and isolated native intake; no decoder or provider I/O.
Test ogg_normalize and its use by native recording intake.
Synthetic Ogg page builders, an independent CRC oracle, and mocked media downloads verify byte preservation, saved digests, and temporary-file cleanup.
"""
import hashlib

import httpx
import pytest

from app.ogg_normalize import normalize_trailing_empty_eos
from test_native_recording import native, member_ai, pilot, body, post  # noqa: F401
from test_leader_console import L, ok, recording, upload


def page_crc(page):
    # Polynomial division provides an independent checksum oracle.
    """Compute an independent Ogg CRC with the stored checksum field cleared."""
    cleared = page[:22] + b'\x00' * 4 + page[26:]
    remainder = int.from_bytes(cleared, 'big') << 32
    polynomial = 0x104c11db7
    while remainder.bit_length() > 32:
        remainder ^= polynomial << (remainder.bit_length() - 33)
    return remainder


def build_page(header_type, granule, serial, seq, payload):
    """Build a synthetic Ogg page with lacing, stream metadata, and a valid CRC."""
    # A terminating segment below 255 is required even when the payload length is a multiple of 255.
    lacing = bytes([255] * (len(payload) // 255) + [len(payload) % 255])
    header = (b'OggS\x00' + bytes([header_type]) + granule.to_bytes(8, 'little')
              + serial.to_bytes(4, 'little') + seq.to_bytes(4, 'little')
              + b'\x00' * 4 + bytes([len(lacing)]))
    page = header + lacing + payload
    return page[:22] + page_crc(page).to_bytes(4, 'little') + page[26:]


def split_pages(data):
    """Split structurally valid fixture bytes into complete Ogg pages using their lacing tables."""
    pages = []
    offset = 0
    while offset < len(data):
        # The fixed Ogg header is 27 bytes; its segment count locates the variable lacing table.
        end_header = offset + 27 + data[offset + 26]
        end = end_header + sum(data[offset + 27:end_header])
        pages.append(data[offset:end])
        offset = end
    return pages


def empty_eos_stream():
    """Build a stream ending in an empty EOS page with a later granule position."""
    return b''.join([
        build_page(2, 0, 17, 0, b'OpusHead'),
        build_page(0, 960, 17, 1, b'x' * 300),
        build_page(0, 213120, 17, 2, b'audio'),
        build_page(4, 213432, 17, 3, b''),
    ])


def test_trailing_empty_eos_preserves_granule_crc_and_earlier_pages():
    """Fold the empty EOS into the prior page while preserving timing, payloads, and valid CRCs."""
    original = empty_eos_stream()
    before = split_pages(original)
    normalized = normalize_trailing_empty_eos(original)
    after = split_pages(normalized)
    assert len(before) == 4 and len(after) == 3
    assert after[:-1] == before[:-2]
    # Move EOS to the last payload page while retaining the final empty page granule position.
    assert after[-1][5] == before[-2][5] | 4
    assert int.from_bytes(after[-1][6:14], 'little') == 213432
    assert after[-1][14:22] == before[-2][14:22]
    assert after[-1][26:] == before[-2][26:]
    for page in after:
        assert int.from_bytes(page[22:26], 'little') == page_crc(page)
    assert normalize_trailing_empty_eos(normalized) == normalized


@pytest.mark.parametrize('data', [
    b'', b'not ogg', b'OggSsynthetic-native-audio',
    empty_eos_stream()[:-1],  # Missing lacing byte.
    empty_eos_stream()[:30],  # Truncated payload.
    b'OggS\x01' + empty_eos_stream()[5:],  # Unsupported version.
    b'nope' + empty_eos_stream()[4:],
    empty_eos_stream() + b'trailing junk',
    empty_eos_stream()[:len(build_page(2, 0, 17, 0, b'OpusHead'))]
    + b'bad!' + empty_eos_stream()[len(build_page(2, 0, 17, 0, b'OpusHead')) + 4:],
])
def test_invalid_structure_unchanged(data):
    """Leave malformed, truncated, or unsupported Ogg structures unchanged."""
    assert normalize_trailing_empty_eos(data) == data


@pytest.mark.parametrize('data', [
    build_page(4, 1, 17, 0, b''),
    build_page(2, 0, 17, 0, b'head') + build_page(4, 960, 17, 1, b'audio'),
    build_page(0, 0, 17, 0, b'audio') + build_page(0, 960, 17, 1, b''),
    build_page(4, 0, 17, 0, b'audio') + build_page(4, 960, 17, 1, b''),
    build_page(0, 0, 17, 0, b'audio') + build_page(4, 960, 18, 1, b''),
])
def test_unaffected_pages_unchanged(data):
    """Leave streams outside the supported trailing-empty-EOS pattern unchanged."""
    assert normalize_trailing_empty_eos(data) == data


def test_native_archive_matches_normalized_digest_and_cleans_temps(native, monkeypatch):
    """Persist normalized native bytes and matching metadata once without leaking temporary files."""
    from app import leader_console, recording_workflow
    raw = empty_eos_stream()
    expected = normalize_trailing_empty_eos(raw)
    native['response'][0] = lambda: httpx.Response(200, content=raw)
    queued = []
    monkeypatch.setattr(recording_workflow, 'queue_after_audio',
                        lambda *args: queued.append(args[2].id) or False)
    folder = leader_console.audio_dir()
    before = set(folder.glob('.upload-*'))
    item = recording(native['c'], mime_type='audio/ogg', filename='synthetic.ogg')
    payload = body(item)
    saved = ok(post(native, item, payload))
    assert saved['byte_size'] == len(expected)
    assert saved['sha256'] == hashlib.sha256(expected).hexdigest()
    assert saved['audio_source'] == 'dingtalk_native'
    assert (folder / (item['id'] + '-' + saved['sha256'] + '.audio')).read_bytes() == expected
    assert native['c'].get(L + '/recordings/' + item['id'] + '/audio').content == expected
    assert set(folder.glob('.upload-*')) == before
    calls = len(native['native_calls'])
    assert ok(post(native, item, payload)) == saved
    assert len(native['native_calls']) == calls
    assert queued == [item['id']]


def test_native_normalized_temps_cleaned_on_save_failure(native, monkeypatch):
    """Remove both raw and normalized temporary uploads when persistence fails."""
    from app import leader_console
    native['response'][0] = lambda: httpx.Response(200, content=empty_eos_stream())
    folder = leader_console.audio_dir()
    before = set(folder.glob('.upload-*'))
    item = recording(native['c'], mime_type='audio/ogg', filename='synthetic.ogg')

    def fail_save(*args, **kwargs):
        """Verify both temporary files exist before injecting the synthetic save failure."""
        # Failure occurs while both raw and normalized files exist, exercising cleanup of both paths.
        assert len(set(folder.glob('.upload-*')) - before) == 2
        raise RuntimeError('synthetic save failure')

    monkeypatch.setattr(leader_console, 'save_audio', fail_save)
    with pytest.raises(RuntimeError, match='synthetic save failure'):
        post(native, item)
    assert set(folder.glob('.upload-*')) == before


def test_browser_upload_keeps_original_ogg(native, monkeypatch):
    """Preserve browser-uploaded Ogg bytes and their original digest without native normalization."""
    from app import recording_workflow
    monkeypatch.setattr(recording_workflow, 'queue_after_audio', lambda *args: False)
    raw = empty_eos_stream()
    item = recording(native['c'], mime_type='audio/ogg', filename='synthetic.ogg')
    saved = ok(upload(native['c'], item, raw, mime='audio/ogg'))
    assert saved['sha256'] == hashlib.sha256(raw).hexdigest()
    assert saved['byte_size'] == len(raw)
    assert native['c'].get(L + '/recordings/' + item['id'] + '/audio').content == raw
