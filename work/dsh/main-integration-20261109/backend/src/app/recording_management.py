"""Recoverable recording removal and dispatch controls for authenticated workbench users.
Routes enforce ownership, request idempotency and optimistic recording versions.
Deletion preserves media, tasks and budget data; restore never resumes automation."""
import copy
from fastapi import Depends
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy import text
from app import demo_mvp as m
from app.service import unpack
from app.models import now

def active(value):
    """Reject operations on a soft-deleted recording."""
    if value.get('deleted') is True:m.fail('RECORDING_DELETED',409)

class Target(m.Strict):
    """Identify a recording and its expected version for batch deletion."""
    recording_id:str=Field(pattern=r'^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$')
    version:int=Field(ge=1)
class Delete(m.Keyed):"""Validate an idempotent deletion request containing one to fifty recording targets.""";items:list[Target]=Field(min_length=1,max_length=50)
class Restore(m.Keyed):"""Validate an idempotent recording control request with its expected version.""";version:int=Field(ge=1)
class AttentionResolved(m.Keyed):
    """Validate the recording version and task IDs that resolve manual attention."""
    version:int=Field(ge=1)
    task_ids:list[str]=Field(min_length=1,max_length=20)
class BatchConflict(Exception):
    """Carry per-recording errors for an all-or-nothing recording operation."""
    def __init__(self,items,status=409):
        """Store conflicting item details and the HTTP status for the exception handler."""
        self.items=items;self.status=status

def register(app,*,auth):
    """Install authenticated recording deletion, cancellation, attention and restore routes."""
    @app.exception_handler(BatchConflict)
    async def conflict(_,error):
        """Return a structured batch error confirming that no recordings were deleted."""
        return JSONResponse({'error':{'code':'RECORDING_BATCH_CONFLICT','message':'本次未删除任何录音，请核对状态','details':{'items':error.items}}},status_code=error.status)

    @app.post('/api/v1/leader/recordings/delete')
    def delete(body:Delete,user=Depends(auth),db=Depends(m.dbdep)):
        """Validate the whole batch before soft deletion and cancellation of unfinished processing."""
        from app.leader_console import recording_view
        m._workspace(user)
        if len({t.recording_id for t in body.items})!=len(body.items):m.fail('DUPLICATE_RECORDING_ID',422)
        db.execute(text('BEGIN IMMEDIATE'));key,signature,replay=m._request(db,user,'recordings-soft-delete',body)
        if replay is not None:return replay
        rows=[];errors=[]
        for target in body.items:
            try:row=m._get(db,target.recording_id,'leader_recording',user,creator_only=True)
            except m.HTTPException:
                errors.append({'recording_id':target.recording_id,'code':'NOT_FOUND','current_version':None});continue
            value=unpack(row)
            if row.version!=target.version:errors.append({'recording_id':row.id,'code':'VERSION_CONFLICT','current_version':row.version})
            elif value.get('deleted') is True:errors.append({'recording_id':row.id,'code':'ALREADY_DELETED','current_version':row.version})
            rows.append((row,value))
        # Abort the whole batch before any mutation when one target is stale or inaccessible.
        if errors:
            db.rollback();raise BatchConflict(errors,404 if any(e['code']=='NOT_FOUND' for e in errors) else 409)
        for row,value in rows:
            flow=value.get('workflow') or {};processing=flow.get('state')=='processing'
            value.setdefault('deletion_history',[]).append({'operation':'deleted','at':now(),'actor':m.actor(user),'was_processing':processing})
            value.update(deleted=True,deleted_at=now(),deleted_by=m.actor(user),updated_at=now())
            # A soft-deleted recording must not remain eligible for background dispatch.
            if processing:
                flow.update(state='cancelled',phase='complete',code='RECORDING_SOFT_DELETED',deadline_at=None)
            if flow.get('person_selection',{}).get('state')=='pending':flow['person_selection'].update(state='cancelled',resolved_at=now())
            m._cas(db,row,row.version,value);m._audit(db,'recording_soft_deleted',user,row.id,details={'was_processing':processing,'tasks_preserved':True,'media_preserved':True})
        return m._finish(db,key,signature,{'items':[recording_view(r,db,user) for r,_ in rows],'operation':'deleted','tasks_preserved':True,'external_notifications_sent':False})

    @app.post('/api/v1/leader/recordings/{identifier}/cancel-dispatch')
    def cancel_dispatch(identifier:str,body:Restore,user=Depends(auth),db=Depends(m.dbdep)):
        """Cancel only an owned, processing recording that has not created dispatch resources."""
        from app.leader_console import recording_view
        m._workspace(user);db.execute(text('BEGIN IMMEDIATE'))
        row=m._get(db,identifier,'leader_recording',user,creator_only=True)
        key,signature,replay=m._request(db,user,'recording-cancel-dispatch:'+identifier,body)
        if replay is not None:return replay
        if row.version!=body.version:m.fail('VERSION_CONFLICT',409)
        value=unpack(row);active(value);flow=value.get('workflow') or {}
        if flow.get('state')!='processing':m.fail('RECORDING_NOT_PROCESSING',409)
        if value.get('input_id') or value.get('dispatch',{}).get('resource_ids'):m.fail('RECORDING_ALREADY_DISPATCHED',409)
        flow.update(state='cancelled',phase='complete',code='OWNER_CANCELLED_DISPATCH',deadline_at=None,cancelled_at=now())
        value['workflow']=flow;value['updated_at']=now()
        m._cas(db,row,row.version,value)
        m._audit(db,'recording_dispatch_cancelled',user,row.id,details={'tasks_preserved':True,'media_preserved':True})
        return m._finish(db,key,signature,{'recording':recording_view(row,db,user),'operation':'dispatch_cancelled','tasks_preserved':True,'external_notifications_sent':False})

    @app.post('/api/v1/leader/recordings/{identifier}/attention-resolved')
    def attention_resolved(identifier:str,body:AttentionResolved,user=Depends(auth),db=Depends(m.dbdep)):
        """Link existing caller-owned tasks to an attention result without creating tasks."""
        from app.leader_console import recording_view
        m._workspace(user);db.execute(text('BEGIN IMMEDIATE'))
        row=m._get(db,identifier,'leader_recording',user,creator_only=True)
        key,signature,replay=m._request(db,user,'recording-attention-resolved:'+identifier,body)
        if replay is not None:return replay
        if row.version!=body.version:m.fail('VERSION_CONFLICT',409)
        value=unpack(row);active(value);flow=value.get('workflow') or {}
        if flow.get('state')!='needs_attention' or flow.get('code') not in {'MODEL_ATTENTION_REQUIRED','MULTI_ACTION_REVIEW_REQUIRED'}:m.fail('RECORDING_NOT_AWAITING_ATTENTION',409)
        if len(set(body.task_ids))!=len(body.task_ids) or len(body.task_ids)>len((flow.get('attention') or {}).get('actions') or []):m.fail('ATTENTION_TASKS_INVALID',422)
        for tid in body.task_ids:m._get(db,tid,'task',user,creator_only=True)
        flow.update(state='succeeded',phase='complete',code='ATTENTION_RESOLVED_BY_ITEMS',resolved_task_ids=body.task_ids,resolved_at=now())
        value['workflow']=flow;value['updated_at']=now()
        m._cas(db,row,row.version,value)
        m._audit(db,'recording_attention_resolved',user,row.id,details={'task_ids':body.task_ids,'tasks_created':False})
        return m._finish(db,key,signature,{'recording':recording_view(row,db,user),'operation':'attention_resolved','external_notifications_sent':False})

    @app.post('/api/v1/leader/recordings/{identifier}/restore')
    def restore(identifier:str,body:Restore,user=Depends(auth),db=Depends(m.dbdep)):
        """Restore an owned recording while leaving cancelled automation blocked for manual review."""
        from app.leader_console import recording_view
        m._workspace(user);db.execute(text('BEGIN IMMEDIATE'));row=m._get(db,identifier,'leader_recording',user,creator_only=True)
        key,signature,replay=m._request(db,user,'recording-restore:'+identifier,body)
        if replay is not None:return replay
        if row.version!=body.version:m.fail('VERSION_CONFLICT',409)
        value=unpack(row)
        if value.get('deleted') is not True:m.fail('RECORDING_NOT_DELETED',409)
        value.setdefault('deletion_history',[]).append({'operation':'restored','at':now(),'actor':m.actor(user)})
        value.update(deleted=False,deleted_at=None,deleted_by=None,updated_at=now())
        flow=value.get('workflow') or {}
        # Restoring visibility does not restore a cancelled provider or selection authorization.
        if flow.get('state')=='cancelled' or flow.get('person_selection',{}).get('state')=='cancelled':flow.update(state='blocked',phase='complete',code='RESTORED_RECORDING_MANUAL_REVIEW_REQUIRED',deadline_at=None)
        m._cas(db,row,row.version,value);m._audit(db,'recording_restored',user,row.id,details={'automatic_processing_resumed':False,'tasks_preserved':True})
        return m._finish(db,key,signature,{'recording':recording_view(row,db,user),'operation':'restored','tasks_preserved':True,'automatic_processing_resumed':False})
