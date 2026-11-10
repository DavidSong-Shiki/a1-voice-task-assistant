from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import String, Text, Integer, Boolean, UniqueConstraint, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from app.config import settings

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
    @event.listens_for(engine,'connect')
    def pragmas(conn,_):
        conn.execute('PRAGMA foreign_keys=ON'); conn.execute('PRAGMA journal_mode=WAL')
Session=sessionmaker(engine,expire_on_commit=False)
