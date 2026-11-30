"""Persistent owner-only attention episodes for workbench notification routes.
Project current task and recording access before exposing an event or replay.
Owner revisions bind pagination and bulk mutations to one visible snapshot;
this module has no external notification transport."""
import base64,hashlib,json
from typing import Annotated,Literal
from datetime import datetime,timedelta,timezone
from fastapi import Depends,Request,Query
from pydantic import Field
from sqlalchemy import select,text
from app import demo_mvp as m
from app.models import Record,Session,now
from app.service import unpack
from app.personal_policy import authorization_commit,scope_hash
POLLING={'interval_ms':15000,'request_timeout_ms':5000,'max_inflight':1,'max_consecutive_failures':3,'pause_when_hidden':True,'stop_on_auth_error':True}
KINDS=('leader_attention_state','leader_attention_event')
class Read(m.Keyed):"""Carry the idempotency key for marking one notification as read.""";pass
class Bulk(m.Keyed):"""Require the visible snapshot revision for a bulk notification change.""";expected_revision:int=Field(ge=0)

class SelectedBulk(Bulk):
    """Validate selected event IDs and the clear, pin or unpin action."""
    action:Literal['clear','pin','unpin']
    ids:list[Annotated[str,Field(pattern=r'^[a-f0-9-]{36}$')]]=Field(min_length=1,max_length=200)

def scope(user):
    """Require personal workbench access and return the current owner-policy scope hash."""
    m._workspace(user)
    if m.settings.mode!='personal_pilot':m.fail('FEATURE_DISABLED',403)
    from app.personal_auth import policy
    cfg,_=policy();return scope_hash(cfg)

def key(*parts):
    """Hash separated identity parts into a stable notification deduplication key."""
    return hashlib.sha256('\0'.join(parts).encode()).hexdigest()
def rows(db,user,kind):
    """List source-matched notification records owned and created by the caller."""
    return [r for r in db.scalars(select(Record).where(Record.organization_id==m.ORG,Record.kind==kind)) if unpack(r).get('source_kind')==m.SOURCE and unpack(r).get('owner_id')==user['id'] and unpack(r).get('created_by',{}).get('id')==user['id']]

def common(user,owner_scope):
    """Build shared provenance and owner-scope fields for notification records."""
    return {'source_kind':m.SOURCE,'synthetic':True,'created_by':m.actor(user),'owner_id':user['id'],'owner_scope_sha256':owner_scope,'scope':'workbench_only'}
def owner_state(db,user):
    """Load the owner's revision record, rejecting a changed policy scope."""
    result=db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind==KINDS[0],Record.dedup==key('owner',user['id'])))
    if result and unpack(result).get('owner_scope_sha256')!=scope(user):m.fail('NOTIFICATION_SCOPE_MISMATCH',409)
    return result

def resource(db,user,identifier,kind):
    """Load the event's source resource through creator-only access checks."""
    return m._get(db,identifier,kind,user,creator_only=True)

def project(db,user,row,owner_scope=None):
    """Project a visible event after checking owner scope and source access."""
    v=unpack(row)
    if v.get('owner_id')!=user['id'] or v.get('owner_scope_sha256')!=(owner_scope or scope(user)):m.fail('NOT_FOUND',404)
    r=resource(db,user,v['resource_id'],v['resource_kind']);task=m._view(r)
    if r.kind=='leader_recording':
        if task.get('deleted'):m.fail('NOT_FOUND',404)
        if 'recording_review' in v['reasons']:
            return {'id':row.id,'type':'recording_review','event_kind':v['event_kind'],'recording_id':r.id,'task_id':None,'resource_kind':'leader_recording','task_kind':None,'task_title':task.get('title') or task.get('filename') or '录音','task_status':None,
                    **{k:v.get(k) for k in ('reasons','epoch','active','occurred_at','observed_at','updated_at','read','read_at','pinned_at')},'scope':'workbench_only'}
        group=task.get('workflow',{}).get('person_selection')
        if not group:m.fail('NOT_FOUND',404)
        return {'id':row.id,'type':'person_selection','event_kind':v['event_kind'],'selection_id':r.id,'recording_id':r.id,'task_id':None,'resource_kind':'leader_recording','task_kind':None,'task_title':'待选择员工 · 尚未下派' if group['state']=='pending' else '人员选择已结束','task_status':None,'selection_state':group['state'],
                **{k:v.get(k) for k in ('reasons','epoch','active','occurred_at','observed_at','updated_at','read','read_at','pinned_at')},'scope':'workbench_only'}
    return {'id':row.id,'type':'task_attention','event_kind':v['event_kind'],'task_id':r.id,'resource_kind':r.kind,'task_kind':'execution' if r.kind=='task' else task['request_kind'],'task_title':task['title'],'task_status':task['status'],
            **{k:v.get(k) for k in ('reasons','epoch','active','occurred_at','observed_at','updated_at','read','read_at','pinned_at')},'scope':'workbench_only'}

def visible_events(db,user):
    """Return nonhidden accessible events ordered by pin, creation time and ID."""
    result=[];owner_scope=scope(user)
    for row in rows(db,user,KINDS[1]):
        if unpack(row).get('hidden',False):continue
        try:item=project(db,user,row,owner_scope)
        except m.HTTPException as e:
            if e.status_code==404:continue
            raise
        result.append((row,item))
    return sorted(result,key=lambda v:(v[1]['pinned_at'] or '',v[0].created_at,v[0].id),reverse=True)

def occurrence(task,previous,reasons,at,created_at):
    """Derive an attention threshold only when source history supports its timing."""
    if previous is None:return created_at,'resource_created'
    prior=m.aware(previous['observed_at']);candidates=[]
    # A deadline threshold is known only if the resource stayed active and its
    # due date is unchanged; reopening an old task must not backdate an event.
    if previous.get('last_status') not in ('completed','cancelled') and task.get('due_at')==previous.get('last_due_at') and task.get('due_at'):
        due=m.aware(task['due_at'])
        if 'due_soon' in reasons:candidates.append(due-timedelta(hours=48))
        if 'overdue' in reasons:candidates.append(due)
    changed=task.get('current_blockers',{}).get('changed_at')
    if 'blocked' in reasons and changed:candidates.append(m.aware(changed))
    candidates=[v for v in candidates if prior<v<=m.aware(at)]
    return (min(candidates).isoformat(),'derived_threshold') if candidates else (None,'observed_only')

def sync(db,user,*,initializing=False):
    """Reconcile resource attention episodes and advance the owner revision on visible changes."""
    from app.leader_console import own_rows,attention
    owner_scope=scope(user);owner=owner_state(db,user);fresh=owner is None;at=now()
    if fresh:owner=m._new(db,KINDS[0],{**common(user,owner_scope),'record_type':'owner','revision':0,'initialized_at':at},key('owner',user['id']))
    ov=unpack(owner);changed=False
    states={unpack(r).get('resource_id'):r for r in rows(db,user,KINDS[0]) if unpack(r).get('record_type')=='resource'}
    seen=set()
    for target in own_rows(db,user,('task','task_request','leader_recording')):
        task=m._view(target)
        event_created_at=target.created_at
        if target.kind=='leader_recording':
            if task.get('deleted'):continue
            flow=task.get('workflow',{})
            group=flow.get('person_selection')
            if group and group['state']=='pending':
                reasons=['person_selection']
                event_created_at=group['created_at']
            elif flow.get('state')=='needs_attention' and flow.get('code')!='PERSON_SELECTION_REQUIRED':
                reasons=['recording_review']
            elif group or target.id in states:
                reasons=[]
            else:
                continue
            task.update(status='pending' if reasons else 'resolved',due_at=None)
        else:reasons=sorted(attention(task))
        active=bool(reasons);seen.add(target.id);record=states.get(target.id);old=unpack(record) if record else None
        if old and old.get('owner_scope_sha256')!=owner_scope:m.fail('NOTIFICATION_SCOPE_MISMATCH',409)
        projection=key(task.get('title',''),task['status'],task.get('request_kind',''))
        values={**common(user,owner_scope),'record_type':'resource','resource_id':target.id,'resource_kind':target.kind,'active':active,'reasons':reasons,'epoch':old.get('epoch',0) if old else 0,'event_id':old.get('event_id') if old else None,'observed_at':at,'last_status':task['status'],'last_due_at':task.get('due_at'),'last_projection_sha256':projection}
        if old and old.get('event_id') and old.get('last_projection_sha256')!=projection:changed=True
        # Seed existing attention as read; only later entry episodes create unread events.
        if active and (not old or not old['active']):
            epoch=values['epoch']+1;baseline=fresh
            if baseline:occurred,basis=None,'initial_current'
            elif reasons==['recording_review']:occurred,basis=None,'observed_only'
            else:occurred,basis=occurrence(task,old,reasons,at,event_created_at)
            ev=m._new(db,KINDS[1],{**common(user,owner_scope),'resource_id':target.id,'resource_kind':target.kind,'epoch':epoch,'event_kind':'current_attention' if baseline else 'entered_attention','active':True,'reasons':reasons,'entry_reasons':reasons,'read':baseline,'read_at':at if baseline else None,'occurred_at':occurred,'occurrence_basis':basis,'observed_at':at,'updated_at':at,'resolved_at':None,'hidden':False,'hidden_at':None,'born_revision':ov['revision']+1},key('event',user['id'],target.id,str(epoch)))
            values.update(epoch=epoch,event_id=ev.id);changed=True
        elif old and old.get('event_id') and (active!=old['active'] or reasons!=old['reasons']):
            ev=db.get(Record,old['event_id'])
            if not ev or ev.kind!=KINDS[1] or unpack(ev).get('owner_id')!=user['id']:m.fail('NOTIFICATION_STATE_INVALID',409)
            value=unpack(ev);value.update(active=active,reasons=reasons if active else value['entry_reasons'],updated_at=at,resolved_at=None if active else at);m._cas(db,ev,ev.version,value);changed=True
        if record:
            # No idle polling writes/revision churn. Only observable transitions
            # or source status/deadline changes update the resource checkpoint.
            if any(values[k]!=old.get(k) for k in ('active','reasons','epoch','event_id','last_status','last_due_at','last_projection_sha256')):m._cas(db,record,record.version,values)
        else:m._new(db,KINDS[0],values,key('resource',user['id'],target.id))
    for identifier,record in states.items():
        value=unpack(record)
        if identifier not in seen and value['active']:
            value.update(active=False,reasons=[],observed_at=at);m._cas(db,record,record.version,value)
            ev=db.get(Record,value['event_id']) if value.get('event_id') else None
            if ev:
                v=unpack(ev);v.update(active=False,resolved_at=at,updated_at=at);m._cas(db,ev,ev.version,v)
            changed=True
    if changed:
        ov['revision']+=1;m._cas(db,owner,owner.version,ov)
    return owner

def ensure(db,user):
    """Initialize the owner's attention baseline if no revision record exists."""
    if owner_state(db,user) is None:sync(db,user,initializing=True)

def initialize_for_current_owner():
    """Create the current owner's baseline under writer and policy gates."""
    if m.settings.mode!='personal_pilot':return
    from app.personal_auth import policy,user as principal
    cfg,_=policy();actor=principal(cfg)
    with Session() as db:
        db.execute(text('BEGIN IMMEDIATE'))
        with authorization_commit(m.settings.state_dir):
            policy();ensure(db,actor);policy();db.commit()

def unread(items):
    """Count unread event projections in a visible row-item sequence."""
    return sum(not item['read'] for _,item in items)
def revision(owner):
    """Read the revision counter from the owner's state record."""
    return unpack(owner)['revision']

def cursor_encode(row,rev):
    """Encode a row position together with the snapshot revision."""
    return base64.urlsafe_b64encode(json.dumps({'at':row.created_at,'id':row.id,'revision':rev},separators=(',',':')).encode()).decode().rstrip('=')
def cursor_decode(raw):
    """Validate and decode a notification cursor or reject its malformed fields."""
    try:
        value=json.loads(base64.b64decode(raw+'='*(-len(raw)%4),altchars=b'-_',validate=True))
        if type(value) is not dict or set(value)!= {'at','id','revision'} or type(value['revision']) is not int or value['revision']<0 or not m.re.fullmatch('[a-f0-9-]{36}',value['id']):raise ValueError()
        m.aware(value['at']);return value
    except (ValueError,TypeError,KeyError):m.fail('INVALID_NOTIFICATION_CURSOR')

def register(app,*,auth):
    """Install authenticated notification list, mutation and receipt routes."""
    @app.get('/api/v1/leader/notifications')
    def listing(req:Request,limit:int=Query(20,ge=1,le=50),cursor:str|None=Query(None,max_length=512),after_revision:int|None=Query(None,ge=0),user=Depends(auth),db=Depends(m.dbdep)):
        """Synchronize attention and return a revision-bound page or unchanged response."""
        if cursor is not None and after_revision is not None:m.fail('INVALID_NOTIFICATION_CURSOR')
        db.execute(text('BEGIN IMMEDIATE'))
        from app.personal_auth import authenticate
        with authorization_commit(m.settings.state_dir):
            db.expire_all();authenticate(db,req,m.settings.instance_id);owner=sync(db,user);rev=revision(owner);events=visible_events(db,user)
            if cursor:
                point=cursor_decode(cursor)
                # A cursor cannot continue across mutations of the visible event snapshot.
                if point['revision']!=rev:m.fail('NOTIFICATION_SNAPSHOT_CHANGED',409)
                index=next((i for i,(row,_) in enumerate(events)
                            if (row.created_at,row.id)==(point['at'],point['id'])),None)
                if index is None:m.fail('NOTIFICATION_SNAPSHOT_CHANGED',409)
                page=events[index+1:]
            else:page=events
            unchanged=after_revision==rev
            selected=[] if unchanged else page[:limit]
            result={'items':[v for _,v in selected],'unread_count':unread(events),'revision':rev,'unchanged':unchanged,'next_cursor':cursor_encode(selected[-1][0],rev) if selected and len(page)>limit else None,'polling':POLLING}
            authenticate(db,req,m.settings.instance_id);db.commit();return result

    @app.post('/api/v1/leader/notifications/{identifier}/read')
    def mark_read(identifier:str,body:Read,req:Request,user=Depends(auth),db=Depends(m.dbdep)):
        """Mark an accessible event read and return freshly projected counts and content."""
        db.execute(text('BEGIN IMMEDIATE'));scope(user);owner=sync(db,user)
        event=m._get(db,identifier,KINDS[1],user,creator_only=True);project(db,user,event) # ACL before idempotent replay, never return cached private title.
        key_value,signature,replay=m._request(db,user,'notification-read:'+identifier,body)
        value=unpack(event)
        if not value['read']:
            value.update(read=True,read_at=now(),updated_at=now());m._cas(db,event,event.version,value)
            ov=unpack(owner);ov['revision']+=1;m._cas(db,owner,owner.version,ov)
        events=visible_events(db,user);result={'item':project(db,user,event),'unread_count':unread(events),'revision':revision(owner)}
        # Never return an idempotency cache's stale title/unread count. Acquire
        # the SQLite writer before the authorization gate, then reauthenticate.
        if replay is None:m._new(db,'mvp_idempotency',{'signature':signature,'response':result},key_value)
        from app.personal_auth import authenticate
        with authorization_commit(m.settings.state_dir):
            db.expire_all();authenticate(db,req,m.settings.instance_id);db.commit()
        return result

    def bulk_action(action,body,req,user,db):
        """Apply an idempotent snapshot-checked notification mutation and audit its effects."""
        db.execute(text('BEGIN IMMEDIATE'));owner_scope=scope(user);owner=sync(db,user)
        selected=isinstance(body,SelectedBulk)
        route='notification-bulk:'+owner_scope if selected else 'notification-'+action
        key_value,signature,replay=m._request(db,user,route,body)
        events=visible_events(db,user);before=revision(owner);affected=0
        if replay is None:
            if body.expected_revision!=before:m.fail('NOTIFICATION_SNAPSHOT_CHANGED',409)
            if selected:
                wanted=set(body.ids)
                events=[pair for pair in events if pair[0].id in wanted]
                if len(events)!=len(wanted):m.fail('NOT_FOUND',404)
            at=now()
            for row,item in events:
                value=unpack(row)
                if action=='read_all' and value['read']:continue
                if action=='read_all':value.update(read=True,read_at=at,updated_at=at)
                elif action in ('clear','clear_all'):value.update(hidden=True,hidden_at=at,updated_at=at)
                else:
                    if bool(value.get('pinned_at'))==(action=='pin'):continue
                    value.update(pinned_at=at if action=='pin' else None,updated_at=at)
                m._cas(db,row,row.version,value);affected+=1
            if affected:
                ov=unpack(owner);ov['revision']+=1;m._cas(db,owner,owner.version,ov)
            m._audit(db,'notifications_'+action,user,owner.id,details={'affected_count':affected,'snapshot_revision':body.expected_revision,'scope':'workbench_only',**({'message_ids':body.ids} if selected else {})})
        else:affected=replay['affected_count']
        current=visible_events(db,user)
        result={'action':action,'affected_count':affected,'revision':revision(owner),'unread_count':unread(current),'snapshot_revision':body.expected_revision,'replayed':replay is not None,'scope':'workbench_only'}
        if replay is None:m._new(db,'mvp_idempotency',{'signature':signature,'response':result},key_value)
        from app.personal_auth import authenticate
        with authorization_commit(m.settings.state_dir):
            db.expire_all();authenticate(db,req,m.settings.instance_id);db.commit()
        return result

    @app.post('/api/v1/leader/notifications/read-all')
    def read_all(body:Bulk,req:Request,user=Depends(auth),db=Depends(m.dbdep)):
        """Mark all events in the expected visible snapshot as read."""
        return bulk_action('read_all',body,req,user,db)

    @app.post('/api/v1/leader/notifications/clear-all')
    def clear_all(body:Bulk,req:Request,user=Depends(auth),db=Depends(m.dbdep)):
        """Hide all events in the expected visible snapshot within the workbench."""
        return bulk_action('clear_all',body,req,user,db)


    @app.post('/api/v1/leader/notifications/bulk')
    def selected_bulk(body:SelectedBulk,req:Request,user=Depends(auth),db=Depends(m.dbdep)):
        """Reject duplicate IDs and apply the selected-event mutation."""
        if len(set(body.ids))!=len(body.ids):m.fail('INVALID_MESSAGE_IDS')
        return bulk_action(body.action,body,req,user,db)

    @app.get('/api/v1/leader/notifications/bulk-receipts/{idempotency_key}')
    def selected_receipt(idempotency_key:str,req:Request,user=Depends(auth),db=Depends(m.dbdep)):
        """Return the caller's committed bulk receipt after rechecking authorization."""
        if not m.re.fullmatch('[a-f0-9-]{36}',idempotency_key):m.fail('INVALID_RECEIPT_KEY')
        route='notification-bulk:'+scope(user)
        request_key=key(user['id'],route,idempotency_key)
        row=db.scalar(select(Record).where(Record.organization_id==m.ORG,
                      Record.kind=='mvp_idempotency',Record.dedup==request_key))
        if not row:m.fail('MESSAGE_RECEIPT_NOT_FOUND_UNCONFIRMED',404)
        from app.personal_auth import authenticate
        with authorization_commit(m.settings.state_dir):
            authenticate(db,req,m.settings.instance_id)
            value=unpack(row)
            return {'contract_version':'message-bulk-receipt.v1','role':'leader',
                    'idempotency_key':idempotency_key,'state':'committed',
                    'request_sha256':value['signature'],'response':value['response']}
