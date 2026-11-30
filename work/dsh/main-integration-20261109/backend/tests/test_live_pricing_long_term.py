"""Test pricing mode transitions against original synthetic checkpoints and ledgers.
setup_live supplies fake directory, speech and model transport; reload_profile
reuses that transport while changing only the temporary pricing profile.
Long-term pricing must preserve activation and accounting history, reject
unreviewed terms and retain duplicate-attempt protection.
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from test_leader_console import ok
from test_live_model_author import L, setup_live
from test_personal_pilot import pilot


def long_term(lab):
    """Return the profile with explicit reviewed long-term model and currency prices."""
    return {**lab['cfg'], 'pricing_valid_until': None, 'pricing_long_term': {
        'model': 'deepseek-flash', 'currency': 'CNY',
        'input_per_million': 2, 'output_per_million': 8,
    }}


def reload_profile(lab, pilot, cfg):
    """Write a temporary profile and install an analyzer using the existing mock transport."""
    from app.live_model import LiveAnalyzer

    lab['profile'].write_text(json.dumps(cfg))
    analyzer = LiveAnalyzer(lab['profile'], pilot.state, transport=lab['analyzer'].transport)
    pilot.app.state.recording_analyzer = analyzer
    return analyzer


def test_finite_expiry_and_explicit_long_term_preserve_checkpoint_and_budget(pilot, tmp_path):
    """Replace expired finite pricing with long-term terms without changing checkpoints or budget files."""
    from app.live_enable_checkpoint import path
    from app.live_model_budget import anchor_path

    lab = setup_live(pilot, tmp_path)
    original = lab['analyzer']
    floor = original.activation_after()
    files = [path(lab['cfg']), lab['budget_file'], anchor_path(lab['budget_file'])]
    # Compare checkpoint, ledger and anchor bytes to detect any pricing-triggered state reset.
    before = [file.read_bytes() for file in files]
    now = datetime.now(timezone.utc)
    lab['cfg'].update(pricing_verified_at=(now-timedelta(days=30, hours=1)).isoformat(),
                      pricing_valid_until=(now-timedelta(days=30)).isoformat())
    finite = reload_profile(lab, pilot, lab['cfg'])
    assert finite.status()['code'] == 'MODEL_PRICING_CONFIRMATION_EXPIRED'
    durable = reload_profile(lab, pilot, long_term(lab))
    assert durable.sha == original.sha and durable.activation_after() == floor
    flow = ok(lab['c'].get(L + '/config'))['workflow']
    assert flow['automatic_recording_dispatch_enabled'] and flow['model_budget']['pricing_mode'] == 'long_term'
    assert flow['model_budget']['cap_micro_cny'] == 9_000_000
    assert [file.read_bytes() for file in files] == before
    assert not lab['calls'] and not lab['asr_calls']


def test_missing_invalid_or_changed_terms_stop_before_calls(pilot, tmp_path):
    """Reject incomplete, changed or future-dated pricing terms before any supplier calls."""
    from app.voice_model import ModelError

    lab = setup_live(pilot, tmp_path)
    valid = long_term(lab)
    for key in ('pricing_long_term', 'pricing_ref', 'pricing_verified_at', 'pricing_valid_until'):
        cfg = dict(valid)
        del cfg[key]
        with pytest.raises(ModelError, match='LIVE_PROFILE_INVALID'):
            reload_profile(lab, pilot, cfg)
    for key, value in [('model', 'other'), ('currency', 'USD'),
                       ('input_per_million', 3), ('output_per_million', 8.0)]:
        cfg = {**valid, 'pricing_long_term': {**valid['pricing_long_term'], key: value}}
        with pytest.raises(ModelError, match='MODEL_PRICING_TERMS_REQUIRE_REVIEW'):
            reload_profile(lab, pilot, cfg)
    with pytest.raises(ModelError, match='LIVE_PROFILE_TIME_IN_FUTURE'):
        reload_profile(lab, pilot, {**valid, 'pricing_verified_at': (
            datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()})
    assert not lab['calls'] and not lab['asr_calls']


@pytest.mark.parametrize('unknown', [False, True])
def test_long_term_respects_original_budget_stop(pilot, tmp_path, unknown):
    """Preserve original attempt accounting and duplicate protection under long-term pricing."""
    from app import live_model_budget as budget
    from app.voice_model import ModelError

    lab = setup_live(pilot, tmp_path)
    cfg = long_term(lab)
    analyzer = reload_profile(lab, pilot, cfg)
    file = lab['budget_file']
    for i in range(1 if unknown else 2):
        req = {'recording_id': str(i), 'audio_sha256': 'a' * 64, 'input_sha256': 'b' * 64}
        claim = budget.reserve(file, cfg, req, b'synthetic')
        with pytest.raises(ModelError, match='MODEL_ATTEMPT_ALREADY_CLAIMED_NO_RETRY'):
            budget.reserve(file, cfg, req, b'synthetic')
        # Unknown usage retains its reserve; known usage settles token cost on the same ledger.
        if unknown:
            budget.settle(file, cfg, claim, code='MODEL_PROVIDER_RESULT_UNKNOWN')
        else:
            budget.settle(file, cfg, claim, usage={'prompt_tokens': budget.INPUT_BOUND,
                                                  'completion_tokens': budget.OUTPUT_CAP,
                                                  'total_tokens': budget.INPUT_BOUND + budget.OUTPUT_CAP})
    status = analyzer.status()
    assert status['live_model_requests_enabled']
    assert status['code'] is None and status['next_request_allowed']
    assert status['attempt_count'] == (1 if unknown else 2)
    assert not lab['calls'] and not lab['asr_calls']
