"""Test read-only admin dispatch-quality code buckets and daily success rates.
Synthetic outcome rows and the shared state fixture exercise aggregation helpers.
Processing and cancellation must not distort terminal-outcome metrics.
"""
import pytest

pytestmark = pytest.mark.usefixtures('state')


def row(outcome, code=None, **extra):
    """Build a synthetic quality outcome with default notification and task-count fields."""
    return dict(outcome=outcome, code=code, notification='none', multi_task=False, **extra)


def test_quality_by_code_counts_non_direct_terminal_only():
    """Verify code buckets and success rates exclude processing, cancelled, and unsupported outcomes."""
    from app.admin_center import _quality_metrics
    metrics = _quality_metrics([
        row('direct', 'ASR_ERROR'), row('supplemented', 'DEADLINE_UNRESOLVED'),
        row('pending', 'DEADLINE_UNRESOLVED'), row('failed', 'ASR_ERROR'),
        row('blocked', 'CUSTOM_CODE'), row('unknown'),
        row('processing', 'ASR_ERROR'), row('cancelled', 'ASR_ERROR'), row('other', 'ASR_ERROR'),
    ])
    assert metrics['by_code'] == [
        {'code': 'DEADLINE_UNRESOLVED', 'label': '时间无法确定', 'count': 2},
        {'code': 'ASR_ERROR', 'label': '转写失败', 'count': 1},
        {'code': 'CUSTOM_CODE', 'label': 'CUSTOM_CODE', 'count': 1},
        {'code': 'UNKNOWN', 'label': 'UNKNOWN', 'count': 1},
    ]
    # Pending and supplemented cases count toward the denominator; processing and cancelled do not.
    assert (metrics['denominator'], metrics['direct'], metrics['supplemented'], metrics['rate']) == (6, 1, 1, 16.7)
    assert metrics['processing'] == metrics['cancelled'] == 1


@pytest.mark.parametrize('code,label', [
    ('MODEL_ATTENTION_REQUIRED', '指令需核对'), ('DEADLINE_UNRESOLVED', '时间无法确定'),
    ('PERSON_RESOLUTION_REQUIRED', '接收人需确认'), ('PERSON_SELECTION_REQUIRED', '接收人需确认'),
    ('TRANSCRIPT_TOO_SHORT', '录音太短'), ('QUEUE_TIMEOUT', '排队超时'),
    ('PROVIDER_RESULT_UNKNOWN', '服务无结果'), ('MODEL_PROVIDER_RESULT_UNKNOWN', '服务无结果'),
    ('ASR_TIMEOUT', '转写失败'), ('UNRECOGNIZED', 'UNRECOGNIZED'),
])
def test_quality_by_code_labels(code, label):
    """Verify known codes have display labels and unknown codes keep their original text."""
    from app.admin_center import _quality_metrics
    assert _quality_metrics([row('failed', code)])['by_code'] == [dict(code=code, label=label, count=1)]


def test_quality_empty_and_direct_only():
    """Verify empty results have no rate and direct-only results have no error buckets."""
    from app.admin_center import _quality_metrics
    assert _quality_metrics([])['by_code'] == []
    assert _quality_metrics([])['rate'] is None
    assert _quality_metrics([row('direct')])['by_code'] == []
    assert _quality_metrics([row('direct')])['rate'] == 100.0


def test_quality_trend_preserves_daily_rate_and_exclusions():
    """Verify daily rates exclude processing and cancellation while empty days retain an unset rate."""
    from app.admin_center import _quality_trend, _now_day
    today = _now_day().isoformat()
    trend = _quality_trend([row('direct', date=today), row('failed', date=today),
                            row('processing', date=today), row('cancelled', date=today)], 7)
    assert len(trend) == 7
    assert trend[-1]['total'] == 2 and trend[-1]['rate'] == 50.0
    assert all(day['rate'] is None for day in trend[:-1])
