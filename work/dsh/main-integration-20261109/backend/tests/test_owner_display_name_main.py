"""Offline display-name regression; fake directory, no external writes."""
from test_personal_pilot import pilot
from test_live_model_author import setup_live
from test_leader_console import ok


def test_new_input_uses_bound_owner_directory_name(pilot, tmp_path):
    lab = setup_live(pilot, tmp_path, owner_recipient=True)
    draft = ok(pilot.draft(lab['c'], text='请李晓峰完成检查，不设截止时间。')[0])
    assert draft['created_by']['id'] == 'pilot-owner'
    assert draft['created_by']['name'] == '李晓峰'
    assert not lab['calls'] and not lab['asr_calls']


def test_owner_display_falls_back_without_directory(pilot):
    client = pilot.login()[0]
    draft = ok(pilot.draft(client, text='请小王完成检查，不设截止时间。')[0])
    assert draft['created_by']['id'] == 'pilot-owner'
    assert draft['created_by']['name'] == pilot.cfg['display_name']
