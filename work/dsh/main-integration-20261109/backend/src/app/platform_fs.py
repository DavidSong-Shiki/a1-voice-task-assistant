"""Small filesystem compatibility boundary for native Windows and POSIX."""
import errno
import os
import stat
import time

WINDOWS = os.name == 'nt'
WINDOWS_LOCK_TIMEOUT = 60
NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0)
NONBLOCK = getattr(os, 'O_NONBLOCK', 0)


def private_mode(st_mode, *, exact=False) -> bool:
    if WINDOWS:
        return True
    return stat.S_IMODE(st_mode) == 0o600 if exact else not (st_mode & 0o077)


def owned(st_uid, *, effective=False) -> bool:
    return True if WINDOWS else st_uid == (os.geteuid() if effective else os.getuid())


def is_root() -> bool:
    return hasattr(os, 'geteuid') and os.geteuid() == 0


def fsync_file(path):
    with open(path, 'r+b' if WINDOWS else 'rb') as stream:
        os.fsync(stream.fileno())


def fsync_dir(path, *, nofollow=False, directory=True):
    if WINDOWS:
        return
    fd = os.open(path, os.O_RDONLY | (getattr(os, 'O_DIRECTORY', 0) if directory else 0) | (NOFOLLOW if nofollow else 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def chmod_private(fd):
    if hasattr(os, 'fchmod'):
        os.fchmod(fd, 0o600)


def lock(fd, *, blocking):
    if not WINDOWS:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        return
    import msvcrt
    if blocking:
        deadline = time.monotonic() + WINDOWS_LOCK_TIMEOUT
    while True:
        os.lseek(fd, 0, 0)
        try:
            msvcrt.locking(fd, msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
            return
        except OSError as exc:
            if exc.errno in (errno.EACCES, getattr(errno, 'EDEADLOCK', errno.EDEADLK)):
                if blocking:
                    if time.monotonic() >= deadline:
                        raise
                    continue
                raise BlockingIOError(exc.errno, exc.strerror) from exc
            raise
