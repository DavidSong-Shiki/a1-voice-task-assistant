"""Test ASR diagnosis through the recording upload workflow and recovery path.
Synthetic HTTP responses, local adapters, and a missing-file wrapper cover failures.
Diagnostics must remain safe and must not trigger dispatch or recovery replay.
"""
import httpx
import pytest

from test_leader_console import ok, recording, upload
from test_live_model_author import L, setup_live
from test_personal_pilot import pilot
from test_local_asr_author import MODES, asr_client


@pytest.mark.parametrize('scenario,code,category,expected_state', [
    ('reject', 'AUDIO_DECODE_FAILED', 'service_rejection', 'blocked'),
    ('unknown_code', 'ASR_HTTP_RESULT_UNKNOWN', 'service_unknown', 'unknown'),
    ('deadline', 'ASR_DEADLINE_EXCEEDED', 'service_unknown', 'unknown'),
    ('timeout', 'ASR_REQUEST_TIMEOUT', 'transport_unknown', 'unknown'),
    ('bad_response', 'ASR_RESPONSE_INVALID', 'response_validation', 'unknown'),
    ('file', 'AUDIO_FILE_UNAVAILABLE', 'local_validation', 'blocked'),
])
@pytest.mark.parametrize('mode',MODES)
def test_asr_failure_persists_safe_code_without_replay(pilot, tmp_path, scenario, code, category, expected_state, mode):
    """Verify ASR failures persist safe diagnostics without dispatch, model calls, or recovery replay."""
    from app.local_asr import MODEL, REVISION
    from app.models import Record, Session
    from app.service import unpack
    import asyncio
    from app.recording_workflow import recover

    lab = setup_live(pilot, tmp_path)
    provider = {'model_id': MODEL, 'revision': REVISION, 'device': 'cpu'}
    calls = []

    def handler(request):
        """Return scenario-specific synthetic ASR responses or inject a transport timeout."""
        if request.method == 'GET':
            return httpx.Response(200, json={'status': 'ready', 'provider': provider})
        calls.append(request)
        if scenario == 'reject':
            return httpx.Response(422, json={'state': 'blocked', 'code': 'AUDIO_DECODE_FAILED',
                                            'private': 'DO-NOT-EXPOSE'})
        if scenario == 'unknown_code':
            return httpx.Response(422, json={'state': 'blocked', 'code': 'DO-NOT-EXPOSE'})
        if scenario == 'deadline':
            return httpx.Response(504, json={'state': 'unknown', 'code': 'ASR_DEADLINE_EXCEEDED'})
        if scenario == 'timeout':
            raise httpx.ReadTimeout('DO-NOT-EXPOSE')
        if scenario == 'bad_response':
            return httpx.Response(200, json={'provider': provider, 'text': 'DO-NOT-EXPOSE'})
        pytest.fail('local file rejection reached the provider')

    adapter = asr_client(mode,tmp_path,httpx.MockTransport(handler))
    if scenario == 'file':
        class MissingFile:
            """Wrap the ASR adapter to exercise missing-audio validation before provider access."""
            evidence_kind = 'local_asr'
            ready = adapter.ready

            async def __call__(self, request):
                """Replace the audio path with a missing fixture path and invoke the real adapter."""
                request['audio_path'] = str(tmp_path / 'missing.audio')
                return await adapter(request)

        pilot.app.state.recording_transcriber = MissingFile()
    else:
        pilot.app.state.recording_transcriber = adapter
    r = recording(lab['c'])
    ok(upload(lab['c'], r))
    item = ok(lab['c'].get(L + '/recordings/' + r['id']))
    flow = item['workflow']
    assert (flow['state'], flow['code'], flow['asr_failure_category']) == (expected_state, code, category)
    assert flow['phase'] == 'transcribing' and flow['asr_elapsed_ms'] >= 0 and flow['asr_finished_at']
    assert flow['retry_allowed'] is False and item['dispatch']['resource_ids'] == []
    assert 'DO-NOT-EXPOSE' not in str(item)
    with Session() as db:
        saved = unpack(db.get(Record, r['id']))['workflow']
        # Unknown results use the bounded ASR attempt policy; definitive rejection stops immediately.
        assert saved['asr_claim']['attempts'] == (2 if expected_state == 'unknown' else 1) and saved['asr_finished_at'] >= saved['asr_claim']['at']
        assert 'model_claim' not in saved and 'asr_result' not in saved
    # Recovery must not repeat a finished uncertain attempt or advance to the model.
    asyncio.run(recover(pilot.app))
    assert len(calls) == (0 if scenario == 'file' else 2 if expected_state == 'unknown' else 1) and not lab['calls']
