"""Read-only coverage of the calendar deadline path used by instruction save."""
from datetime import datetime


def test_attention_calendar_minute_survives_instruction_parse(state):
    from app.dws_import import actions
    from app.recording_workflow import model_deadline

    entered_at = '2026-11-17T10:00:00+08:00'
    phrase = '2026年11月19日15:30前'
    text = '让周宁' + phrase + '提交项目进展。'
    # Instruction save calls actions, then rechecks due_text with model_deadline.
    entry, = actions(text, entered_at)
    expected = datetime.fromisoformat('2026-11-19T15:30:00+08:00')
    assert datetime.fromisoformat(entry['due_at']) == expected
    result = model_deadline(entry['due_text'], entered_at, source=text)
    assert datetime.fromisoformat(result) == expected
    print(f'{phrase} -> {result}')
