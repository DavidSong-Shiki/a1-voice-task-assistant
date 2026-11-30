"""Provide atomic directory ownership for state tools and the personal runner.
Thread-local nesting lets the same thread reuse its gate without reacquiring it.
Never rely on shared POSIX database locks for cross-OS exclusion."""
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
import os
import threading

_held=threading.local()

@contextmanager
def database_owner(state):
    """Hold an exclusive directory gate, allowing nested ownership only within the same thread."""
    root=Path(state).absolute()
    if any(p.is_symlink() for p in [root,*root.parents]):raise ValueError('UNSAFE_STATE')
    gate=root/'data/database-owner'
    held=getattr(_held,'paths',set())
    if gate in held:
        yield
        return
    # Atomic directory creation is the cross-process ownership decision; a stale gate requires explicit recovery.
    try:gate.mkdir(mode=0o700)
    except FileExistsError:raise ValueError('DATABASE_IN_USE_OR_UNCLEAN_SHUTDOWN') from None
    _held.paths=held|{gate}
    try:yield
    finally:
        _held.paths=held
        gate.rmdir()

def offline_database(function):
    """Wrap a state operation in the cross-platform ownership gate."""
    @wraps(function)
    def wrapped(state,*args,**kwargs):
        """Run the wrapped operation while holding state ownership."""
        with database_owner(state):return function(state,*args,**kwargs)
    return wrapped
