"""Test recording media in sessionless business backup and restore.
Synthetic leader clients upload fixture WAV bytes into temporary trial state.
Preserve verified audio, exclude private configuration, and reject corrupted media.
"""
import hashlib
import pytest
from test_leader_console import users,recording,upload,ok,wav_bytes

def test_private_audio_survives_actual_sessionless_backup_restore(users,state,tmp_path):
    """Restore exact private audio from sessionless backup while excluding private configuration."""
    from tools.state_cli import backup,restore
    leader=users['leader'] if isinstance(users,dict) else users[0]
    rec=recording(leader);saved=ok(upload(leader,rec))
    destination=tmp_path/'business-backup';backup(state,destination)
    restored=tmp_path/'restored';restore(destination,restored)
    name=rec['id']+'-'+saved['sha256']+'.audio'
    assert (restored/'media'/name).read_bytes()==wav_bytes()
    assert not (restored/'config/initial-credentials.json').exists()
    assert not (restored/'config/dws-bridge.json').exists()
    assert not (restored/'import-bridge').exists()

def test_audio_corruption_blocks_backup_without_modifying_source(users,state,tmp_path):
    """Reject corrupted audio during backup without changing the source database digest."""
    from tools.state_cli import backup,StateError
    leader=users['leader'] if isinstance(users,dict) else users[0]
    rec=recording(leader);saved=ok(upload(leader,rec))
    # Keep byte size unchanged so integrity validation must detect the digest mismatch.
    file=state/'media'/(rec['id']+'-'+saved['sha256']+'.audio');file.write_bytes(b'x'*saved['byte_size'])
    digest=hashlib.sha256((state/'data/trial.sqlite3').read_bytes()).hexdigest()
    with pytest.raises(StateError,match='MEDIA_INTEGRITY_FAILED'):backup(state,tmp_path/'bad-backup')
    assert hashlib.sha256((state/'data/trial.sqlite3').read_bytes()).hexdigest()==digest
