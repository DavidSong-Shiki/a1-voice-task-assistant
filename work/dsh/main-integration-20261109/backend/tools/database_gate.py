"""Cross-OS atomic directory ownership; never rely on shared POSIX DB locks."""
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
import os
import threading

_held=threading.local()

@contextmanager
def database_owner(state):
    root=Path(state).absolute()
    if any(p.is_symlink() for p in [root,*root.parents]):raise ValueError('UNSAFE_STATE')
    gate=root/'data/database-owner'
    held=getattr(_held,'paths',set())
    if gate in held:
        yield
        return
    try:gate.mkdir(mode=0o700)
    except FileExistsError:raise ValueError('DATABASE_IN_USE_OR_UNCLEAN_SHUTDOWN') from None
    _held.paths=held|{gate}
    try:yield
    finally:
        _held.paths=held
        gate.rmdir()

def offline_database(function):
    @wraps(function)
    def wrapped(state,*args,**kwargs):
        with database_owner(state):return function(state,*args,**kwargs)
    return wrapped
