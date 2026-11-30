"""Filesystem helpers for POSIX and Windows; Windows privacy requires external ACLs."""
import errno
import os
import stat
import time

WINDOWS = os.name == 'nt'
WINDOWS_LOCK_TIMEOUT = 60
WINDOWS_LOCK_SLEEP_MAX = 0.2
WINDOWS_LOCK_MAX_ATTEMPTS = 1000
NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)
NONBLOCK = getattr(os, 'O_NONBLOCK', 0)

def private_mode(st_mode, *, exact=False) -> bool:
    """Check private POSIX mode bits; Windows callers receive no mode-bit validation."""
    if WINDOWS:
        return True
    return stat.S_IMODE(st_mode) == 0o600 if exact else not (st_mode & 0o077)

def owned(st_uid, *, effective=False) -> bool:
    """Check POSIX ownership against the real or effective user, accepting Windows ownership here."""
    return True if WINDOWS else st_uid == (os.geteuid() if effective else os.getuid())

def is_root() -> bool:
    """Return whether the platform exposes an effective UID equal to zero."""
    return hasattr(os, 'geteuid') and os.geteuid() == 0

def fsync_file(path):
    """Flush file contents using a writable handle where Windows requires it."""
    with open(path, 'r+b' if WINDOWS else 'rb') as stream:
        os.fsync(stream.fileno())

def fsync_dir(path, *, nofollow=False, directory=True):
    """Flush a POSIX directory handle; skip directory fsync on Windows."""
    if WINDOWS:
        return
    fd = os.open(path, os.O_RDONLY | (getattr(os, 'O_DIRECTORY', 0) if directory else 0) | (NOFOLLOW if nofollow else 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def chmod_private(fd):
    """Apply owner-only permissions when descriptor-based chmod is available."""
    if hasattr(os, 'fchmod'):
        os.fchmod(fd, 0o600)

def lock(fd, *, blocking):
    """Acquire an exclusive platform lock, with bounded backoff for blocking Windows requests."""
    if not WINDOWS:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        return
    import msvcrt
    if blocking:
        deadline = time.monotonic() + WINDOWS_LOCK_TIMEOUT
        attempts, last_error, backoff = 0, None, 0.01
    while True:
        if blocking and last_error is not None:
            if time.monotonic() >= deadline or attempts >= WINDOWS_LOCK_MAX_ATTEMPTS:
                raise last_error
        os.lseek(fd, 0, 0)
        try:
            if blocking:
                attempts += 1
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return
        except OSError as exc:
            if exc.errno in (errno.EACCES, getattr(errno, 'EDEADLOCK', errno.EDEADLK)):
                if blocking:
                    last_error = exc
                    remaining = deadline - time.monotonic()
                    if remaining > 0:
                        time.sleep(min(backoff, remaining, WINDOWS_LOCK_SLEEP_MAX))
                        backoff = min(backoff * 2, WINDOWS_LOCK_SLEEP_MAX)
                    continue
                raise BlockingIOError(exc.errno, exc.strerror) from exc
            raise
