"""Exception drafts retain understood fields in isolated synthetic ASGI state."""
from datetime import datetime, timedelta, timezone
import pytest
from test_personal_pilot import pilot
from test_person_selection_author import clean_roster, imported, setup_flow, L
from test_leader_console import ok, recording, upload


def test_model_attention_exact_beijing_deadline():
    from app.recording_workflow import model_attention
    result = model_attention({'actions': [{'due_text': '明天上午十点前', 'missing_fields': ['assignee']}]},
                             entered_at='2026-12-02T09:00:00+08:00', source='让小李明天上午十点前检查告警')
    assert datetime.fromisoformat(result['actions'][0]['due_at']) == datetime.fromisoformat('2026-12-03T10:00:00+08:00')


@pytest.mark.parametrize('phrase,codes,source', [
    ('明天上午十点前', ['due_vague'], None), ('无法解析的时间', [], None),
    ('今天上午八点前', [], None), ('明天上午十点前', [], '明天上午十点前，后天上午九点前')])
def test_model_attention_unresolved_past_conflict_never_escapes(phrase, codes, source):
    from app.recording_workflow import model_attention
    result = model_attention({'actions': [{'due_text': phrase, 'missing_fields': codes}]},
                             entered_at='2026-12-02T09:00:00+08:00', source=source)
    assert result['actions'][0]['due_at'] is None


def test_model_attention_without_entered_at_retains_legacy_shape():
    from app.recording_workflow import model_attention
    result = model_attention({'actions': [{'task_text': '检查告警', 'assignee_mention': None,
                                          'due_text': '明天上午十点前', 'missing_fields': ['assignee']}]})
    assert result == {'reasons': ['assignee'], 'actions': [{'task_text': '检查告警',
                       'assignee_mention': None, 'due_text': '明天上午十点前', 'reasons': ['assignee']}]}


@pytest.mark.parametrize('no_due', [True, False])
def test_pending_person_selection_get_exposes_compiled_draft(pilot, no_due):
    from app import demo_mvp as m
    imported(pilot)
    phrase = '明天上午十点前'
    text = '请王志明' + ('完成合成检查，不设截止时间。' if no_due else phrase + '完成合成检查。')
    async def asr(value):
        return {'text': text, 'completeness': 'full', 'audio_sha256': value['audio_sha256'], 'evidence_kind': 'synthetic_fixture'}
    async def model(value):
        return {'evidence_kind': 'synthetic_fixture', 'plan': {'schema_version': 'workbench.1',
                'needs_attention': False, 'actions': [{'category': 'execution', 'speech_act': 'direct',
                'task_text': '合成检查', 'assignee_mention': '王志明', 'department_mention': None,
                'due_text': None if no_due else phrase, 'no_due': no_due, 'target_task_hint': None,
                'missing_fields': [], 'evidence': [text]}]}}
    pilot.app = m.build_app(instance_id=m.settings.instance_id, personal_code_resolver=pilot.resolver,
                           recording_transcriber=asr, recording_analyzer=model)
    c = pilot.login()[0]
    row = ok(upload(c, recording(c)))
    result = ok(c.get(L + '/recordings/' + row['id']))
    assert result['workflow']['code'] == 'PERSON_SELECTION_REQUIRED'
    group = ok(c.get(L + '/person-selections/' + row['id']))
    tomorrow = (datetime.fromisoformat(row['created_at']).astimezone(timezone(timedelta(hours=8)))
                + timedelta(days=1)).replace(hour=10, minute=0, second=0, microsecond=0)
    assert group['draft']['title'] == '合成检查'
    assert group['draft']['no_due'] is no_due
    if no_due:
        assert group['draft']['due_at'] is None
    else:
        assert datetime.fromisoformat(group['draft']['due_at']) == tomorrow


def test_legacy_person_selection_get_exposes_null_draft(pilot):
    from app.models import Session, Record
    from app.service import unpack
    from app import demo_mvp as m
    imported(pilot)
    c, row, _ = setup_flow(pilot, '请王志明完成合成检查，不设截止时间。', '王志明')
    with Session() as db:
        stored = db.get(Record, row['id'])
        value = unpack(stored)
        value['workflow']['person_selection'].pop('draft')
        m._cas(db, stored, stored.version, value)
        db.commit()
    assert ok(c.get(L + '/person-selections/' + row['id']))['draft'] is None
