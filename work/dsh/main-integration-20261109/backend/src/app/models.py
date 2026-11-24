from datetime import datetime, timezone
import os
import platform
from uuid import uuid4
from sqlalchemy import String, Text, Integer, Boolean, UniqueConstraint, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from app.config import settings

def sqlite_journal_mode(environ=None, release=None) -> str:
    if environ is None:
        environ = os.environ
    if release is None:
        release = platform.release()
    if 'A1_SQLITE_JOURNAL_MODE' in environ:
        mode = environ['A1_SQLITE_JOURNAL_MODE'].strip().lower()
        if mode not in ('wal', 'delete'):
            raise ValueError('SQLITE_JOURNAL_MODE_INVALID')
        return mode.upper()
    return 'DELETE' if release.endswith('-Microsoft') else 'WAL'

def uid(): return str(uuid4())
def now(): return datetime.now(timezone.utc).isoformat()
class Base(DeclarativeBase): pass
class Record(Base):
    __tablename__='records'
    __table_args__=(UniqueConstraint('organization_id','kind','dedup'),)
    id:Mapped[str]=mapped_column(String,primary_key=True,default=uid)
    organization_id:Mapped[str]=mapped_column(String,index=True)
    kind:Mapped[str]=mapped_column(String,index=True)
    dedup:Mapped[str|None]=mapped_column(String,nullable=True)
    data:Mapped[str]=mapped_column(Text,default='{}')
    version:Mapped[int]=mapped_column(Integer,default=1)
    created_at:Mapped[str]=mapped_column(String,default=now)
class Execution(Base):
    __tablename__='executions'
    id:Mapped[str]=mapped_column(String,primary_key=True)
    organization_id:Mapped[str]=mapped_column(String,index=True)
    input_id:Mapped[str]=mapped_column(String,index=True)
    state:Mapped[str]=mapped_column(String,default='ready')
    payload:Mapped[str]=mapped_column(Text)
    lease_owner:Mapped[str|None]=mapped_column(String,nullable=True)
    lease_expires:Mapped[str|None]=mapped_column(String,nullable=True)
    send_started:Mapped[bool]=mapped_column(Boolean,default=False)
    attempts:Mapped[int]=mapped_column(Integer,default=0)
    result:Mapped[str]=mapped_column(Text,default='{}')
engine=create_engine(settings.database_url,connect_args={'check_same_thread':False,'timeout':5} if settings.database_url.startswith('sqlite') else {})
if settings.database_url.startswith('sqlite'):
    JOURNAL_MODE=sqlite_journal_mode()
    @event.listens_for(engine,'connect')
    def pragmas(conn,_):
        conn.execute('PRAGMA foreign_keys=ON'); conn.execute(f'PRAGMA journal_mode={JOURNAL_MODE}')
Session=sessionmaker(engine,expire_on_commit=False)
