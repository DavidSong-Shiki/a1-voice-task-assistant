"""Test startup compatibility for durable text commands and exact assignments.
The pilot fixture and setup_text helper use synthetic state and mocked model transport.
Personal startup validation must accept app-written records while continuing to
reject unknown record kinds and invalid provenance.
"""
import pytest
from uuid import uuid4
from test_personal_pilot import pilot
from test_text_dispatch import setup_text,post_text,final_text,L
from test_leader_console import ok


def test_dispatch_records_survive_personal_start_validation(pilot,tmp_path):
    """App-written text/assignment records must pass personal validation but fail unscoped validation."""
    from app.personal_backup import validate_personal_state
    from tools.state_cli import validate_db,StateError
    lab=setup_text(pilot,tmp_path)
    command=final_text(lab['c'],post_text(lab['c'],'请宋政良完成合成检查。'))
    assert command['state']=='succeeded'
    people=ok(lab['c'].get(L+'/employees'))
    person=next(p for p in people['items'] if p['name']=='宋政良')
    ok(lab['c'].post(L+'/assignments',json=dict(idempotency_key=uuid4().hex,title='重启合成检查',assignee_id=person['id'],no_due=True,category='execution',**{k:people[k] for k in ('roster_revision','authorization_revision')})))
    counts,_=validate_personal_state(pilot.state,private_config=pilot.private_config)
    assert counts['text_command']==1 and counts['assignment']==1
    # Dispatch provenance is valid only within the bound personal scope, not the generic validator.
    with pytest.raises(StateError):validate_db(pilot.state/'data/trial.sqlite3')


@pytest.mark.parametrize('kind,synthetic',[('unregistered_dispatch',True),('text_command',False),('assignment',False)])
def test_validator_still_rejects_unknown_kind_or_invalid_provenance(pilot,kind,synthetic):
    """Unknown kinds or non-synthetic dispatch provenance must still fail personal validation."""
    from app.models import Session
    from app import demo_mvp as m
    from app.personal_backup import validate_personal_state
    from tools.state_cli import StateError
    with Session() as db:
        row=m._new(db,kind,{})
        value=m.unpack(row);value['synthetic']=synthetic;m._cas(db,row,row.version,value);db.commit()
    with pytest.raises(StateError):validate_personal_state(pilot.state,private_config=pilot.private_config)
