"""One local sender/recovery owner. Kernel lock is released on process exit."""
import fcntl,os,stat
from contextlib import contextmanager
from app import demo_mvp as m

@contextmanager
def sender_lock():
 from app.owner_push import Rejected
 path=m.settings.state_dir/'config/owner-push-worker.lock'
 fd=os.open(path,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
 try:
  info=os.fstat(fd)
  if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or stat.S_IMODE(info.st_mode)!=0o600:raise Rejected('SENDER_LOCK_INVALID')
  try:fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
  except BlockingIOError:raise Rejected('SENDER_ALREADY_RUNNING') from None
  yield fd
 finally:os.close(fd)
