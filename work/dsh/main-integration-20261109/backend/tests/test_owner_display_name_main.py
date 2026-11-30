"""Offline display-name regression; fake directory, no external writes.
Test creator display names on new demo input drafts.
The pilot and setup_live fixtures provide isolated state and a fake directory; draft creation must not call ASR, models, or external writes.
"""
from test_personal_pilot import pilot
from test_live_model_author import setup_live
from test_leader_console import ok


def test_new_input_uses_bound_owner_directory_name(pilot, tmp_path):
    """Use the bound owner's directory display name while retaining the stable creator ID."""
    lab = setup_live(pilot, tmp_path, owner_recipient=True)
    draft = ok(pilot.draft(lab['c'], text='请李晓峰完成检查，不设截止时间。')[0])
    assert draft['created_by']['id'] == 'pilot-owner'
    assert draft['created_by']['name'] == '李晓峰'
    assert not lab['calls'] and not lab['asr_calls']


def test_owner_display_falls_back_without_directory(pilot):
    """Use the configured display name when no directory name is available."""
    client = pilot.login()[0]
    draft = ok(pilot.draft(client, text='请小王完成检查，不设截止时间。')[0])
    assert draft['created_by']['id'] == 'pilot-owner'
    assert draft['created_by']['name'] == pilot.cfg['display_name']
