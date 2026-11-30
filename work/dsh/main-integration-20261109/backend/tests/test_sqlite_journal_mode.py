"""Test SQLite journal-mode selection and the configured backend engine.
The isolated state fixture and synthetic OS releases cover macOS, WSL1, WSL2, and overrides.
Invalid overrides must fail instead of silently choosing another durability mode.
"""
import pytest

pytestmark = pytest.mark.usefixtures('state')


def test_default_mac_release_uses_wal():
    """Choose WAL for normal macOS releases without an override."""
    from app.models import sqlite_journal_mode
    assert sqlite_journal_mode({}, '25.5.0') == 'WAL'


def test_wsl1_release_uses_delete():
    """Choose DELETE for the WSL1 release signature."""
    from app.models import sqlite_journal_mode
    # Keep the legacy WSL1 signature distinct from WSL2 when changing release detection.
    assert sqlite_journal_mode({}, '4.4.0-20348-Microsoft') == 'DELETE'


def test_wsl2_release_uses_wal():
    """Choose WAL for the WSL2 release signature."""
    from app.models import sqlite_journal_mode
    assert sqlite_journal_mode({}, '5.15.153.1-microsoft-standard-WSL2') == 'WAL'


def test_env_override():
    """Normalize valid environment overrides and prioritize them over OS detection."""
    from app.models import sqlite_journal_mode
    assert sqlite_journal_mode({'A1_SQLITE_JOURNAL_MODE': ' Delete '}, '25.5.0') == 'DELETE'
    assert sqlite_journal_mode({'A1_SQLITE_JOURNAL_MODE': 'wal'}, '4.4.0-20348-Microsoft') == 'WAL'


def test_env_invalid_rejected():
    """Reject unsupported, empty, or disabled journal-mode overrides."""
    from app.models import sqlite_journal_mode
    for value in ('memory', '', 'off'):
        with pytest.raises(ValueError, match='SQLITE_JOURNAL_MODE_INVALID'):
            sqlite_journal_mode({'A1_SQLITE_JOURNAL_MODE': value}, '25.5.0')


def test_engine_uses_selected_mode(state):
    """Verify the isolated engine actually uses its selected journal mode."""
    from app.models import engine, JOURNAL_MODE
    with engine.connect() as c:
        assert c.exec_driver_sql('PRAGMA journal_mode').scalar().upper() == JOURNAL_MODE
