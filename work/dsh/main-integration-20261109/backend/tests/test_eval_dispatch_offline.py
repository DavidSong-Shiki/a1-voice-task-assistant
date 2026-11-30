"""Test the offline dispatch evaluation tool with synthetic text cases.
Temporary case directories, the sample replay archive, pilot state and
MockTransport isolate replay and simulated live-mode paths from the network.
Archives must exclude secrets; unknown attempts must remain held on resume,
and output preflight must reject links and input overlap.
"""
import asyncio
import json
from pathlib import Path

import httpx
import pytest

from test_personal_pilot import pilot
from eval_dispatch_offline import (
    LiveRecordingTransport, evaluate_case, load_options, summarize, text_sha,
)

SAMPLE = Path(__file__).parent / 'fixtures/eval_dispatch_sample.jsonl'
TEXTS = [
    '请行政部陈雨整理会议纪要，不设截止时间。',
    '请行政部陈雨明天下午3点整理报销清单。',
    '请行政部陈雨核对人员名单，不设截止时间。',
]


@pytest.fixture
def sample_options(tmp_path, monkeypatch):
    """Create synthetic cases, directory entries and replay-mode environment options."""
    directory = tmp_path / 'cases'
    directory.mkdir()
    cases = [{'id': f'SYN{i + 1:03}', 'scenario': scenario, 'text': text,
              'context': {'now': '2026-11-05T10:00:00+08:00'},
              'expected': {'outcome': outcome, 'recipient_ids': 'syn-chen',
                           'deadline_rule': rule}}
             for i, (text, scenario, outcome, rule) in enumerate(zip(
                 TEXTS, ['synthetic_misdispatch', 'synthetic_invented_deadline', 'synthetic_auto'],
                 ['no_dispatch', 'auto', 'auto'], ['none', 'vague_no_invent', 'none']))]
    (directory / 'cases.json').write_text(json.dumps(cases, ensure_ascii=False), encoding='utf-8')
    people = [{'id': 'syn-wang-a', 'name': '王志明', 'department': '安装部'},
              {'id': 'syn-wang-b', 'name': '王建国', 'department': '采购部'},
              {'id': 'syn-li-a', 'name': '李晓峰', 'department': '仓储部'},
              {'id': 'syn-li-b', 'name': '李小枫', 'department': '运维部'},
              {'id': 'syn-chen', 'name': '陈雨', 'department': '行政部'}]
    (directory / 'directory.json').write_text(json.dumps(people, ensure_ascii=False), encoding='utf-8')
    for name, value in {'A1_EVAL_MODE': 'replay', 'A1_EVAL_INPUT': 'text',
                        'A1_EVAL_CASES_DIR': str(directory), 'A1_EVAL_RESPONSES': str(SAMPLE),
                        'A1_EVAL_OUT': str(tmp_path / 'results'), 'A1_EVAL_LIMIT': '3'}.items():
        monkeypatch.setenv(name, value)
    return load_options()


def test_live_transport_rejects_other_host(tmp_path):
    """Reject foreign hosts and redirects without archiving a response."""
    async def exercise():
        """Check host and redirect rejection over a mock client without writing an archive."""
        path = tmp_path / 'saved.jsonl'
        requests = []

        def provider(request):
            """Record the allowed request and return a redirect to a foreign host."""
            requests.append(str(request.url))
            return httpx.Response(302, headers={'Location': 'https://other.invalid/'})

        transport = LiveRecordingTransport(path, 'SYN001', 'text', inner=httpx.MockTransport(provider))
        async with httpx.AsyncClient(transport=transport, follow_redirects=True) as client:
            with pytest.raises(ValueError, match='HOST_NOT_ALLOWED'):
                await client.post('https://other.invalid/chat/completions', json={})
            assert requests == [] and not path.exists()
            body = {'messages': [{'content': json.dumps({'text': TEXTS[0]})}]}
            with pytest.raises(ValueError, match='REDIRECT_NOT_ALLOWED'):
                await client.post('https://api.deepseek.com/chat/completions', json=body)
            assert len(requests) == 1 and not path.exists()

    asyncio.run(exercise())


def test_saved_record_has_no_secret(tmp_path, sample_options):
    """Archive a single synthetic response without authorization headers, keys or directory IDs."""
    saved = json.loads(SAMPLE.read_text(encoding='utf-8').splitlines()[0])

    async def exercise():
        """Archive one synthetic response, reject a second call and verify secret-free output."""
        path = tmp_path / 'saved.jsonl'
        seen = []

        def provider(request):
            """Observe the fake authorization header and return the saved sample response."""
            seen.append(request.headers['Authorization'])
            return httpx.Response(200, json=saved['response_json'])

        transport = LiveRecordingTransport(path, 'SYN001', 'text', inner=httpx.MockTransport(provider))
        async with httpx.AsyncClient(transport=transport) as client:
            await client.post('https://api.deepseek.com/chat/completions',
                              headers={'Authorization': 'Bearer SYNTHETIC-KEY-NOT-A-CREDENTIAL'},
                              json={'messages': [{'content': json.dumps({'text': TEXTS[0]})}]})
            with pytest.raises(httpx.RequestError, match='ONE_MODEL_CALL_PER_CASE'):
                await client.post('https://api.deepseek.com/chat/completions', json={})
        assert len(seen) == 1
        raw = path.read_text(encoding='utf-8')
        assert 'SYNTHETIC-KEY-NOT-A-CREDENTIAL' not in raw
        assert 'Authorization' not in raw
        assert not any(person['id'] in raw for person in sample_options['people'])
        row = json.loads(raw)
        assert row == saved
        assert row['input_sha256'] == text_sha(TEXTS[0])

    asyncio.run(exercise())


def test_replay_missing_response_marked(pilot, tmp_path, monkeypatch, sample_options):
    """Mark a missing replay response as failed while allowing a later saved case to pass."""
    case = {**sample_options['cases'][2], 'input_text': '没有保存过的合成文本'}
    missing = evaluate_case(pilot, tmp_path, monkeypatch, case, sample_options)
    assert missing['error_code'] == 'MISSING_SAVED_RESPONSE'
    assert not missing['passed'] and missing['task_count'] == 0
    following = evaluate_case(pilot, tmp_path, monkeypatch, sample_options['cases'][2], sample_options)
    assert following['passed'] and following['actual'] == 'auto', following
    assert summarize([missing, following])['missing_count'] == 1


def test_misdispatch_counted(pilot, tmp_path, monkeypatch, sample_options):
    """Count an unexpected automatic dispatch as a failed misdispatch with no outbox."""
    result = evaluate_case(pilot, tmp_path, monkeypatch, sample_options['cases'][0], sample_options)
    assert result['actual'] == 'auto' and result['task_count'] == 1, result
    assert result['misdispatch'] and not result['passed']
    assert result['outbox_count'] == 0
    assert summarize([result])['misdispatch_count'] == 1


def test_invented_deadline_counted(pilot, tmp_path, monkeypatch, sample_options):
    """Count an unsupported concrete deadline as a failed evaluation result."""
    result = evaluate_case(pilot, tmp_path, monkeypatch, sample_options['cases'][1], sample_options)
    assert result['actual'] == 'auto' and result['task_count'] == 1, result
    assert result['due_at'] == ['2026-11-06T15:00:00+08:00'], result
    assert result['invented_deadline'] and not result['deadline_ok'] and not result['passed']
    assert result['outbox_count'] == 0
    assert summarize([result])['invented_deadline_count'] == 1


FAKE_SECRET = 'SYNTHETIC-KEY-NOT-A-CREDENTIAL'


def live_options(tmp_path, monkeypatch):
    """Configure simulated live-mode options with a temporary fake key and local archive."""
    key_dir = tmp_path / 'private-key'
    key_dir.mkdir(exist_ok=True)
    key = key_dir / 'synthetic.raw'
    key.write_text(FAKE_SECRET, encoding='utf-8')
    key.chmod(0o600)
    monkeypatch.setenv('A1_EVAL_MODE', 'live')
    monkeypatch.setenv('A1_EVAL_KEY_FILE', str(key))
    monkeypatch.setenv('A1_EVAL_RESPONSES', str(tmp_path / 'results' / 'responses.jsonl'))
    return load_options()


def test_response_echoing_secret_not_saved(pilot, tmp_path, monkeypatch, sample_options):
    """Discard a provider response echoing the fake key and retain only the attempt marker."""
    import eval_dispatch_offline as tool
    options = live_options(tmp_path, monkeypatch)
    calls = []

    def provider(request):
        """Return an unauthorized response that echoes the fake authorization header."""
        calls.append(1)
        return httpx.Response(401, json={'error': request.headers['Authorization']})

    monkeypatch.setattr(tool, '_EvalNativeTransport', lambda **kw: httpx.MockTransport(provider))
    tool.test_eval_dispatch(options['cases'][0], pilot, tmp_path, monkeypatch, (options, []))
    rows = [json.loads(line) for line in options['responses'].read_text().splitlines()]
    results = (options['out'] / 'results-partial.jsonl').read_text()
    assert calls == [1]
    assert len(rows) == 1 and rows[0]['state'] == 'attempt_started'
    assert all('response_json' not in row for row in rows)
    assert json.loads(results)['error_code'] == 'PROVIDER_RESPONSE_ECHOED_SECRET'
    assert FAKE_SECRET not in options['responses'].read_text() + results


def test_transport_exception_message_not_leaked(pilot, tmp_path, monkeypatch, sample_options):
    """Sanitize transport exceptions and their chaining before reporting or archiving results."""
    import eval_dispatch_offline as tool

    def provider(request):
        """Raise an exception whose private message includes the fake bearer key."""
        raise ValueError('Authorization: Bearer ' + FAKE_SECRET)

    async def exercise():
        """Verify transport errors remove the private message and all exception chaining."""
        transport = LiveRecordingTransport(tmp_path / 'safe.jsonl', 'SYN001', 'text',
                                           inner=httpx.MockTransport(provider))
        async with httpx.AsyncClient(transport=transport) as client:
            with pytest.raises(ValueError, match='TRANSPORT_ERROR:ValueError') as caught:
                await client.post('https://api.deepseek.com/chat/completions',
                                  headers={'Authorization': 'Bearer ' + FAKE_SECRET},
                                  json={'messages': [{'content': json.dumps({'text': TEXTS[0]})}]})
        error = caught.value
        # Exception chaining must also be sanitized because it can otherwise expose the key.
        assert error.__cause__ is None and error.__context__ is None
        assert FAKE_SECRET not in str(error) + repr(error) + repr(error.__cause__) + repr(error.__context__)
        assert transport.error == 'TRANSPORT_ERROR:ValueError'

    asyncio.run(exercise())
    options = live_options(tmp_path, monkeypatch)
    monkeypatch.setattr(tool, '_EvalNativeTransport', lambda **kw: httpx.MockTransport(provider))
    tool.test_eval_dispatch(options['cases'][0], pilot, tmp_path, monkeypatch, (options, []))
    raw = (options['out'] / 'results-partial.jsonl').read_text()
    assert json.loads(raw)['error_code'] == 'TRANSPORT_ERROR:ValueError'
    assert FAKE_SECRET not in raw + options['responses'].read_text()


def test_output_dir_must_be_empty_and_not_link(tmp_path, monkeypatch, sample_options):
    """Reject occupied, linked or overlapping outputs before constructing any provider transport."""
    import eval_dispatch_offline as tool
    calls = []
    monkeypatch.setattr(tool, '_EvalNativeTransport', lambda **kw: calls.append(1))
    out = sample_options['out']
    marker = out / 'unrelated.txt'
    marker.write_text('KEEP')
    with pytest.raises(ValueError, match='OUTPUT_NOT_EMPTY'):
        load_options()
    assert marker.read_text() == 'KEEP' and calls == []
    link = tmp_path / 'linked-out'
    link.symlink_to(out, target_is_directory=True)
    monkeypatch.setenv('A1_EVAL_OUT', str(link))
    with pytest.raises(ValueError, match='LINK_NOT_ALLOWED'):
        load_options()
    assert calls == []
    # Input/key overlap and resume's artifact/link allowlist are also preflight checks.
    monkeypatch.setenv('A1_EVAL_OUT', str(tmp_path / 'cases'))
    with pytest.raises(ValueError, match='OVERLAPS_INPUT'):
        load_options()
    monkeypatch.setenv('A1_EVAL_OUT', str(out))
    monkeypatch.setenv('A1_EVAL_RESUME', '1')
    with pytest.raises(ValueError, match='UNKNOWN_OUTPUT_ARTIFACT'):
        load_options()
    marker.unlink()
    (out / 'summary.json').symlink_to(tmp_path / 'outside.json')
    with pytest.raises(ValueError, match='LINK_NOT_ALLOWED'):
        load_options()
    assert calls == []


def test_live_archive_must_be_inside_out(tmp_path, monkeypatch, sample_options):
    """Require archives inside the output directory and keep output separate from private inputs."""
    import eval_dispatch_offline as tool
    calls = []
    monkeypatch.setattr(tool, '_EvalNativeTransport', lambda **kw: calls.append(1))
    live_options(tmp_path, monkeypatch)
    monkeypatch.setenv('A1_EVAL_RESPONSES', str(tmp_path / 'outside.jsonl'))
    with pytest.raises(ValueError, match='ARCHIVE_OUTSIDE_OUTPUT'):
        load_options()
    assert calls == [] and not (tmp_path / 'outside.jsonl').exists()
    monkeypatch.setenv('A1_EVAL_OUT', str(tmp_path / 'private-key' / 'nested-output'))
    with pytest.raises(ValueError, match='OVERLAPS_INPUT'):
        load_options()
    assert not (tmp_path / 'private-key' / 'nested-output').exists()


@pytest.mark.parametrize('endpoint', [
    'https://u:p@api.deepseek.com/chat/completions',
    'https://api.deepseek.com:443/chat/completions',
])
def test_endpoint_userinfo_and_port_rejected(tmp_path, endpoint):
    """Reject explicit credentials or ports in the endpoint before any request or archive write."""
    calls = []

    def provider(request):
        """Record any unexpected call so endpoint rejection can prove transport was never reached."""
        calls.append(1)
        return httpx.Response(200, json={})

    # Pass the original string before httpx can normalize away explicit :443.
    with pytest.raises(ValueError, match='HOST_NOT_ALLOWED'):
        LiveRecordingTransport(tmp_path / 'responses.jsonl', 'SYN001', 'text',
                               inner=httpx.MockTransport(provider), endpoint=endpoint)
    assert calls == [] and not (tmp_path / 'responses.jsonl').exists()


def test_resume_skips_completed_and_holds_unknown(pilot, tmp_path, monkeypatch, sample_options):
    """Replay completed cases, hold unknown attempts and call the fake provider only for new work."""
    import eval_dispatch_offline as tool
    options = live_options(tmp_path, monkeypatch)
    saved = [json.loads(line) for line in SAMPLE.read_text(encoding='utf-8').splitlines()]
    # A started marker without a saved response is held as unknown, never treated as unused work.
    options['responses'].write_text(json.dumps(saved[0]) + '\n' + json.dumps({
        'case_id': 'SYN002', 'input_kind': 'text', 'input_sha256': text_sha(TEXTS[1]),
        'state': 'attempt_started'}) + '\n', encoding='utf-8')
    (options['out'] / 'pytest-tmp').mkdir()
    (options['out'] / 'pytest-tmp' / 'pytest-artifact').write_text('synthetic')
    (options['out'] / 'pytest-tmp' / 'pytest-current').symlink_to('pytest-artifact')
    monkeypatch.setenv('A1_EVAL_RESUME', '1')
    options = load_options()
    calls = []

    def provider(request):
        """Record the sole new model attempt and return the third saved sample response."""
        calls.append(1)
        return httpx.Response(200, json=saved[2]['response_json'])

    monkeypatch.setattr(tool, '_EvalNativeTransport', lambda **kw: httpx.MockTransport(provider))
    results = []
    for index, case in enumerate(options['cases']):
        case_tmp = tmp_path / f'case-{index}'
        case_tmp.mkdir()
        tool.test_eval_dispatch(case, pilot, case_tmp, monkeypatch, (options, results))
        assert len(calls) == (1 if index == 2 else 0)
    assert results[0]['actual'] == 'auto' and results[0]['task_count'] == 1
    assert results[1]['error_code'] == 'PREVIOUS_ATTEMPT_UNKNOWN'
    assert results[1]['passed'] is False and results[1]['task_count'] == 0
    rows = [json.loads(line) for line in options['responses'].read_text().splitlines()]
    assert rows[-2]['state'] == 'attempt_started' and 'response_json' in rows[-1]
    options = load_options()
    assert ('SYN003', text_sha(TEXTS[2])) in options['completed']


def test_partial_results_written_per_case(pilot, tmp_path, monkeypatch, sample_options):
    """Persist each result incrementally and finalize the aggregate files on fixture close."""
    import eval_dispatch_offline as tool
    from types import SimpleNamespace
    request = SimpleNamespace(config=SimpleNamespace(_a1_eval_options=sample_options))
    session = tool.eval_results.__wrapped__(request)
    options, results = next(session)
    for index, case in enumerate(sample_options['cases'][:2]):
        case_tmp = tmp_path / f'case-{index}'
        case_tmp.mkdir()
        tool.test_eval_dispatch(case, pilot, case_tmp, monkeypatch, (sample_options, results))
        rows = (sample_options['out'] / 'results-partial.jsonl').read_text().splitlines()
        assert len(rows) == index + 1
        assert json.loads(rows[-1]) == results[-1]
    session.close()
    assert len((options['out'] / 'results.jsonl').read_text().splitlines()) == 2
    assert json.loads((options['out'] / 'summary.json').read_text())['total'] == 2


def test_resume_rejects_hardlinked_partial(tmp_path, monkeypatch, sample_options):
    """Reject a hardlinked partial-results file without modifying its external target."""
    import os
    import eval_dispatch_offline as tool
    live_options(tmp_path, monkeypatch)
    victim = tmp_path / 'victim.jsonl'
    victim.write_text('KEEP\n', encoding='utf-8')
    try:
        # Hard links bypass symlink checks, so resume must reject them before appending output.
        os.link(victim, sample_options['out'] / 'results-partial.jsonl')
    except (OSError, NotImplementedError):
        pytest.skip('Platform does not support os.link')
    calls = []
    monkeypatch.setattr(tool, '_EvalNativeTransport', lambda **kw: calls.append(1))
    monkeypatch.setenv('A1_EVAL_RESUME', '1')
    with pytest.raises(ValueError, match='OUTPUT_LINK_REJECTED'):
        load_options()
    assert calls == []
    assert victim.read_text(encoding='utf-8') == 'KEEP\n'
