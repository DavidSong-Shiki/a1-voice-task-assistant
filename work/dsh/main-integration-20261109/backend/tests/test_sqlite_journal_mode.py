import pytest

pytestmark = pytest.mark.usefixtures('state')


def test_default_mac_release_uses_wal():
    from app.models import sqlite_journal_mode
    assert sqlite_journal_mode({}, '25.5.0') == 'WAL'


def test_wsl1_release_uses_delete():
    from app.models import sqlite_journal_mode
    assert sqlite_journal_mode({}, '4.4.0-20348-Microsoft') == 'DELETE'


def test_wsl2_release_uses_wal():
    from app.models import sqlite_journal_mode
    assert sqlite_journal_mode({}, '5.15.153.1-microsoft-standard-WSL2') == 'WAL'


def test_env_override():
    from app.models import sqlite_journal_mode
    assert sqlite_journal_mode({'A1_SQLITE_JOURNAL_MODE': ' Delete '}, '25.5.0') == 'DELETE'
    assert sqlite_journal_mode({'A1_SQLITE_JOURNAL_MODE': 'wal'}, '4.4.0-20348-Microsoft') == 'WAL'


def test_env_invalid_rejected():
    from app.models import sqlite_journal_mode
    for value in ('memory', '', 'off'):
        with pytest.raises(ValueError, match='SQLITE_JOURNAL_MODE_INVALID'):
            sqlite_journal_mode({'A1_SQLITE_JOURNAL_MODE': value}, '25.5.0')


def test_engine_uses_selected_mode(state):
    from app.models import engine, JOURNAL_MODE
    with engine.connect() as c:
        assert c.exec_driver_sql('PRAGMA journal_mode').scalar().upper() == JOURNAL_MODE
