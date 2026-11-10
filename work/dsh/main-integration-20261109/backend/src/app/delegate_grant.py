"""Explicit revocable grants for at most two delegates in one installation."""
from sqlalchemy import event, select
from app import demo_mvp as m
from app.enterprise_directory import stable_id
from app.models import Record, Session
from app.personal_policy import scope_hash

KIND = 'personal_leader_grant'


def actor_id(corp, native_id):
    return actor_for_employee(stable_id('user',corp,native_id))


def actor_for_employee(employee_id):
    return 'pilot-delegate-' + employee_id.removeprefix('dt-user-')


def employee_for_actor(identifier):
    return 'dt-user-' + identifier.removeprefix('pilot-delegate-')


def key(cfg, slot=1):
    scope = scope_hash(cfg)
    return scope if slot == 1 else scope + ':peer2'


def lookup(db, cfg, slot=1):
    return db.scalar(select(Record).where(Record.organization_id == m.ORG,
        Record.kind == KIND, Record.dedup == key(cfg,slot)).execution_options(populate_existing=True))


def grants(db,cfg):
    return [row for slot in (1,2) if (row:=lookup(db,cfg,slot)) is not None]


def revision_snapshot(db,cfg):
    return [[row.dedup,row.version] for row in grants(db,cfg)]


def active(db,cfg,identifier,revision=None):
    for row in grants(db,cfg):
        value=m.unpack(row)
        if value.get('enabled') is True and value.get('actor_id')==identifier and (revision is None or row.version==revision):
            return value,row.version
    return None


def assignee(db):
    return db.info.get('delegate_assignee')


def check_assignee(db,identifier):
    allowed=assignee(db)
    if allowed is not None and identifier not in allowed:
        m.fail('DELEGATE_RECIPIENT_NOT_ALLOWED',403)


def restrict(db,cfg,identifier,revision):
    db.info['delegate_grant_guard']=(identifier,revision)
    restrict_members(db,cfg,identifier)


def restrict_members(db,cfg,creator):
    rows=grants(db,cfg)
    db.info['pair_owner_revision']=[[row.dedup,row.version] for row in rows]
    if not rows and creator=='pilot-owner':
        return
    ids={employee_for_actor(value['actor_id']) for row in rows if (value:=m.unpack(row))['enabled']}
    if rows:
        ids.add(stable_id('user',cfg['organization_id'],cfg['owner_user_id']))
    db.info['delegate_assignee']=frozenset(ids)


def restrict_owner(db,cfg):
    restrict_members(db,cfg,'pilot-owner')
    first=lookup(db,cfg)
    if first and (grant:=m.unpack(first))['enabled']:
        db.info['delegate_grant_guard']=(grant['actor_id'],first.version)


@event.listens_for(Session,'before_commit')
def verify_grant(db):
    guard=db.info.get('delegate_grant_guard')
    expected=db.info.get('pair_owner_revision')
    if not guard and expected is None:return
    db.flush()
    from app.personal_auth import policy
    cfg,_=policy()
    if guard and not active(db,cfg,*guard):m.fail('DELEGATE_GRANT_REVOKED',403)
    if expected is not None and revision_snapshot(db,cfg)!=expected:m.fail('PAIR_AUTHORIZATION_CHANGED',409)


def task_delegates(task,owner):
    creator=task.get('created_by',{}).get('id','')
    assignee=task.get('assignee',{}).get('id')
    expected=[]
    if creator.startswith('pilot-delegate-'):expected.append(creator)
    elif creator!='pilot-owner':return ()
    if assignee!=owner:
        if not isinstance(assignee,str) or not assignee.startswith('dt-user-'):return ()
        expected.append(actor_for_employee(assignee))
    expected=list(dict.fromkeys(expected))
    if not expected:return ()
    if task.get('trial_pair')==expected or len(expected)==1 and task.get('two_person_actor')==expected[0]:
        return tuple(expected)
    return ()


def task_marker(creator,recipient,owner):
    return list(dict.fromkeys(actor for actor in (creator if creator!='pilot-owner' else None,
                               actor_for_employee(recipient) if recipient!=owner else None) if actor))
