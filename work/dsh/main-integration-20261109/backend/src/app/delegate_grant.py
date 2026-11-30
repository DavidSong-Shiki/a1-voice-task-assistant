"""Manage explicit revocable grants for at most two delegates in an installation.
Authentication and task creation use these identity mappings and grant snapshots.
The session before-commit listener rejects writes when a captured grant or paired
owner authorization changed before the transaction committed."""
from sqlalchemy import event, select
from app import demo_mvp as m
from app.enterprise_directory import stable_id
from app.models import Record, Session
from app.personal_policy import scope_hash

KIND = 'personal_leader_grant'


def actor_id(corp, native_id):
    """Derive a delegate actor ID from a corporation-scoped native employee identity."""
    return actor_for_employee(stable_id('user',corp,native_id))


def actor_for_employee(employee_id):
    """Map a stable directory employee ID to its delegate actor ID."""
    return 'pilot-delegate-' + employee_id.removeprefix('dt-user-')


def employee_for_actor(identifier):
    """Map a delegate actor ID back to its stable directory employee ID."""
    return 'dt-user-' + identifier.removeprefix('pilot-delegate-')


def key(cfg, slot=1):
    """Return the owner-scope deduplication key for the selected grant slot."""
    scope = scope_hash(cfg)
    return scope if slot == 1 else scope + ':peer2'


def lookup(db, cfg, slot=1):
    """Reload a scope-bound grant slot with current database values."""
    return db.scalar(select(Record).where(Record.organization_id == m.ORG,
        Record.kind == KIND, Record.dedup == key(cfg,slot)).execution_options(populate_existing=True))


def grants(db,cfg):
    """Return existing grant records from the two supported slots."""
    return [row for slot in (1,2) if (row:=lookup(db,cfg,slot)) is not None]


def revision_snapshot(db,cfg):
    """Capture grant deduplication keys and versions for a later commit fence."""
    return [[row.dedup,row.version] for row in grants(db,cfg)]


def active(db,cfg,identifier,revision=None):
    """Return an enabled matching actor grant and version, optionally requiring a revision."""
    for row in grants(db,cfg):
        value=m.unpack(row)
        if value.get('enabled') is True and value.get('actor_id')==identifier and (revision is None or row.version==revision):
            return value,row.version
    return None


def assignee(db):
    """Return the recipient restriction attached to the current database session."""
    return db.info.get('delegate_assignee')


def check_assignee(db,identifier):
    """Reject a recipient outside an explicitly restricted delegate scope."""
    allowed=assignee(db)
    if allowed is not None and identifier not in allowed:
        m.fail('DELEGATE_RECIPIENT_NOT_ALLOWED',403)


def restrict(db,cfg,identifier,revision):
    """Capture the actor grant revision and paired grant snapshot for commit checks."""
    db.info['delegate_grant_guard']=(identifier,revision)
    restrict_members(db,cfg,identifier)


def restrict_members(db,cfg,creator):
    """Capture both grant revisions for paired-owner authorization checks."""
    rows=grants(db,cfg)
    db.info['pair_owner_revision']=[[row.dedup,row.version] for row in rows]


def restrict_owner(db,cfg):
    """Capture paired grants and the enabled first delegate's version for owner writes."""
    restrict_members(db,cfg,'pilot-owner')
    first=lookup(db,cfg)
    if first and (grant:=m.unpack(first))['enabled']:
        db.info['delegate_grant_guard']=(grant['actor_id'],first.version)


@event.listens_for(Session,'before_commit')
def verify_grant(db):
    """Reject a commit if the captured actor grant or paired authorization changed."""
    guard=db.info.get('delegate_grant_guard')
    expected=db.info.get('pair_owner_revision')
    if not guard and expected is None:return
    # Flush pending records before comparing the authorization captured by the session.
    db.flush()
    from app.personal_auth import policy
    cfg,_=policy()
    if guard and not active(db,cfg,*guard):m.fail('DELEGATE_GRANT_REVOKED',403)
    if expected is not None and revision_snapshot(db,cfg)!=expected:m.fail('PAIR_AUTHORIZATION_CHANGED',409)


def task_delegates(task,owner):
    """Return expected delegate actors only when the saved task markers agree."""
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
    """Build stable deduplicated delegate markers for a task creator and recipient."""
    return list(dict.fromkeys(actor for actor in (creator if creator!='pilot-owner' else None,
                               actor_for_employee(recipient) if recipient!=owner else None) if actor))


def pair_markers(db,cfg,creator,recipient,owner):
    """Return task markers only when all required delegate grants are active."""
    if not grants(db,cfg):return None
    if creator!='pilot-owner' and not active(db,cfg,creator):return None
    if recipient!=owner and not active(db,cfg,actor_for_employee(recipient)):return None
    return task_marker(creator,recipient,owner) or None
