"""Exercise C060 deadline conflicts through recording and text server workflows.
Synthetic directory/ASR/model fixtures deliberately omit the model conflict flag.
Real server compilation and persistence must reject conflicting source deadlines;
a single-deadline control must create one task with a Beijing-time deadline."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select

from test_leader_console import ok
from test_live_model_author import L, setup_live, speak
from test_personal_pilot import pilot
from test_recording_dispatch_coverage import action, plan
from test_text_dispatch import final_text, post_text


@pytest.mark.parametrize('route', ['recording', 'text'])
@pytest.mark.parametrize('source,due_text,title,conflict', [
    pytest.param(
        '岑予禾今天内整理库存清单，但也要明天下班前，哪个都行。',
        due, '整理库存清单', True, id='c060-' + key,
    ) for key, due in [('today', '今天内'), ('tomorrow', '明天下班前')]
] + [
    pytest.param(
        '让岑予禾今天内交库存清单，明天下班前也行。',
        due, '交库存清单', True, id='alternative-' + key,
    ) for key, due in [('today', '今天内'), ('tomorrow', '明天下班前')]
] + [
    pytest.param(
        '让岑予禾今天下班前交清单，最晚明天上午。',
        due, '交清单', True, id='latest-' + key,
    ) for key, due in [('today', '今天下班前'), ('tomorrow', '明天上午')]
] + [
    pytest.param(
        '让岑予禾今天内整理库存清单。', '今天内', '整理库存清单',
        False, id='single-deadline-control',
    ),
])
def test_due_conflict_does_not_dispatch(pilot, tmp_path, route, source,
                                      due_text, title, conflict):
    """Reject conflicting deadlines on both routes while accepting a single-deadline control."""
    from app.models import Record, Session

    # Deliberately reproduce the model's missing conflict flag. Only external
    # providers are fake; compilation, deadline checks and persistence are real.
    lab = setup_live(
        pilot, tmp_path,
        extra_install_members=({'userid': 'c060-synthetic', 'name': '岑予禾'},),
        plan_factory=lambda text: plan(
            action(title, text, person='岑予禾', due=due_text), attention=False),
    )
    c = lab['c']
    with Session() as db:
        before = db.scalar(select(func.count()).select_from(Record).where(Record.kind == 'task'))

    if route == 'recording':
        item = speak(lab, source)
        resource_ids = item['dispatch']['resource_ids']
    else:
        item = final_text(c, post_text(c, source))
        resource_ids = [resource['resource_id'] for resource in item['resources']]

    with Session() as db:
        after = db.scalar(select(func.count()).select_from(Record).where(Record.kind == 'task'))
    assert len(lab['calls']) == 1, item
    assert len(lab['asr_calls']) == (1 if route == 'recording' else 0)
    if conflict:
        assert after == before, item
        assert resource_ids == [], item
        assert item['workflow']['state'] in ('needs_attention', 'blocked'), item
        assert item['workflow']['code'] == 'DUE_CONFLICT', item
        if route == 'text':
            assert item['task_saved'] is False, item
    else:
        assert item['workflow']['state'] == 'succeeded', item
        assert after == before + 1, item
        assert len(resource_ids) == 1, item
        task = ok(c.get(L + '/tasks/' + resource_ids[0]))
        assert task['assignee']['name'] == '岑予禾'
        assert task['title'] == title and task['no_due'] is False
        anchor = item['created_at'] if route == 'recording' else item['entered_at']
        # The single-deadline control follows the source date in Beijing, independent of host timezone.
        expected = datetime.fromisoformat(anchor).astimezone(ZoneInfo('Asia/Shanghai')).replace(
            hour=23, minute=59, second=0, microsecond=0)
        assert datetime.fromisoformat(task['due_at']) == expected
