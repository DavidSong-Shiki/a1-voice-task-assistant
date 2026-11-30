"""Offline validation of synthetic members' app-written attention state.
Test offline validation of attention records created by member notification reads.
The members fixture supplies synthetic directory identities; the real state validator must reject malformed owner IDs.
"""
import pytest
from sqlalchemy import select

from test_personal_pilot import pilot  # noqa: F401
from app_visibility_fake import visibility_fake  # noqa: F401
from test_member_full_open import members, login  # noqa: F401
from test_state_validator_app_writes import _validate_state


def test_member_notifications_state_validates(members):
    """Accept app-written member attention state through the offline state validator."""
    from app.models import Record, Session
    from app.service import unpack

    lab = members
    client = login(lab, 'MEMBER-A')
    response = client.get('/api/v1/leader/notifications')
    assert response.status_code == 200, response.text
    with Session() as db:
        rows = db.scalars(select(Record).where(Record.kind == 'leader_attention_state')).all()
        assert any(unpack(row)['owner_id'] == lab['ids']['MEMBER-A'] for row in rows)
    _validate_state(lab['pilot'])


def test_member_attention_with_bad_owner_still_rejected(members):
    """Reject a malformed attention owner even when the creator ID is changed to match."""
    from app import demo_mvp as m
    from app.models import Record, Session
    from app.personal_backup import personal_scope
    from app.service import unpack
    from tools.state_cli import StateError, validate_db

    lab = members
    client = login(lab, 'MEMBER-A')
    response = client.get('/api/v1/leader/notifications')
    assert response.status_code == 200, response.text
    with Session() as db:
        rows = db.scalars(select(Record).where(Record.kind == 'leader_attention_state')).all()
        row = next(row for row in rows if unpack(row)['owner_id'] == lab['ids']['MEMBER-A'])
        value = unpack(row)
        # Corrupt both identity fields so validation must check owner format, not just equality.
        value['owner_id'] = 'dt-user-notahex'
        value['created_by']['id'] = 'dt-user-notahex'
        m._cas(db, row, row.version, value)
        db.commit()
    with personal_scope(lab['pilot'].private_config):
        with pytest.raises(StateError, match='ATTENTION_OWNER_SCOPE_INVALID'):
            validate_db(lab['pilot'].state / 'data/trial.sqlite3',
                        instance_id=m.settings.instance_id)
