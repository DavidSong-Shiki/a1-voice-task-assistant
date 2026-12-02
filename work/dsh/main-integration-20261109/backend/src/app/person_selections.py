"""Server-anchored single-action person selection for recording workflows.
Workbench routes revalidate roster, authorization and source checkpoints before applying a choice.
Selection remains stored in the original recording; providers are never retried here.
This module adds no login or external operation."""
import copy,hashlib,json,tempfile,time,re
from pathlib import Path
from datetime import datetime,timezone
from fastapi import Depends,Request
from pydantic import Field
from sqlalchemy import text
from app import demo_mvp as m
from app.models import now
from app.service import unpack
from app.local_roster import load,RosterError
from app.person_evidence_gate import TrustAnchor,PlanAnchor,ActionEvidence,resolve_verified

def digest(value):
    """Return the SHA-256 digest of the application's canonical JSON representation."""
    return hashlib.sha256(m.canonical(value).encode()).hexdigest()
def roster():
    """Load the local roster only in personal mode, translating roster errors into API failures."""
    if m.settings.mode!='personal_pilot':m.fail('FEATURE_DISABLED',403)
    try:return load()
    except RosterError as error:m.fail(str(error),409)

def binding(db,user,row):
    """Return the recording's current input and resource version anchors."""
    from app.recording_workflow import instruction
    current=instruction(db,user,unpack(row))
    return {'input_id':current['input_id'] if current else None,'input_version':current['version'] if current else None,'resource_versions':{v['resource_id']:v['version'] for v in current['resources']} if current else {}}

def prepare(db,user,row):
    """Rebuild verified selection evidence from stored checkpoints and the active directory."""
    from app.recording_workflow import compile_model,assert_authorization
    from app.enterprise_directory import row_control
    if row_control(db) is not None:
        from app.directory_recipients import prepare as formal_prepare
        return formal_prepare(db,user,row)
    value=unpack(row)
    from app.recording_management import active
    active(value)
    flow=value['workflow'];assert_authorization(flow);directory=roster()
    saved=flow.get('asr_result');model=flow.get('model_result')
    if not saved or not model or saved.get('audio_sha256')!=value.get('sha256'):m.fail('PEOPLE_CHECKPOINT_MISSING',409)
    if saved.get('evidence_kind')!='synthetic_fixture':m.fail('SYNTHETIC_ROSTER_REAL_AUDIO_FORBIDDEN',409)
    content=saved['text'];entries=compile_model(db,user,content,model['plan'],entered_at=row.created_at,allow_unresolved=True)
    if len(entries)!=1:m.fail('COMPLETE_SINGLE_ACTION_REQUIRED',409)
    mention=model['plan']['actions'][0].get('assignee_mention')
    if not mention or content.count(mention)!=1:m.fail('PERSON_MENTION_SPAN_REQUIRED',409)
    span=(content.index(mention),content.index(mention)+len(mention))
    old=flow.get('person_selection');action_id=old['action_id'] if old else entries[0]['action_id'];entries[0]['action_id']=action_id
    checkpoint={'format':'a1-person-single-action-checkpoint.1',**binding(db,user,row),'recording_version':row.version,'source_sha256':hashlib.sha256(content.encode()).hexdigest(),'actions':[{'action_id':action_id,'action_span':[0,len(content)],'person_span':list(span),'department_span':None,'speech_act':model['plan']['actions'][0]['speech_act']}]}
    current=checkpoint.copy();current.pop('input_id',None)
    # Files are created solely from current DB checkpoints + validated server
    # roster; no request/model path or caller-supplied anchor is accepted.
    people=[{'id':p['id'],'name':p['name'],'department':p['department'],'organization_id':directory['organization_id'],'active':p['active']} for p in directory['people']]
    roster_doc={'format':'a1-local-roster.1','organization_id':directory['organization_id'],'owner_id':user['id'],'people':people,'aliases':[]}
    with tempfile.TemporaryDirectory(prefix='people-evidence-',dir=m.settings.state_dir/'config') as temp:
        rp=Path(temp)/'roster.json';pp=Path(temp)/'plan.json';rp.write_text(m.canonical(roster_doc), encoding='utf-8');pp.write_text(m.canonical(current), encoding='utf-8');rp.chmod(0o600);pp.chmod(0o600)
        allowed=frozenset(p['id'] for p in directory['people'] if p['active'] and p['authorized'])
        anchor=TrustAnchor(rp,hashlib.sha256(rp.read_bytes()).hexdigest(),directory['organization_id'],user['id'],directory['revision'],allowed,datetime.fromisoformat(directory['expires_at']))
        plan=PlanAnchor(pp,hashlib.sha256(pp.read_bytes()).hexdigest(),current['input_version'],row.version,tuple(sorted(current['resource_versions'].items())))
        try:resolution=resolve_verified(anchor,source_text=content,evidence=ActionEvidence(action_id,current['source_sha256'],(0,len(content)),span,current['actions'][0]['speech_act']),plan_anchor=plan)
        except ValueError as error:m.fail(str(error),409)
    # An ACL filter must not manufacture identity uniqueness when the complete
    # imported snapshot already contains another person with the same name.
    # Keep unauthorized identities out of the public candidates altogether.
    known=[p for p in directory['people'] if p['name']==mention]
    if resolution['automatic_binding'] and len(known)>1:
        chosen=next(p for p in directory['people'] if p['id']==resolution['selected_id'])
        if 'original_department' in resolution.get('basis',[]):known=[p for p in known if p['department']==chosen['department']]
        if len(known)>1:resolution.update(status='needs_selection',automatic_binding=False,selected_id=None,code='PERSON_EVIDENCE_NOT_UNIQUE',basis=['explicit_identity_selection_required'])
    return directory,entries,resolution,checkpoint

def apply_resolution(entries,resolution,selected):
    """Copy prepared entries and attach the chosen identity and its evidence to the action."""
    prepared=copy.deepcopy(entries);entry=prepared[0]
    entry['person_resolution']={'status':'unique','selected_id':selected,'matched_name':resolution['mention'] if any(p['id']==selected and p['name']==resolution['mention'] for p in resolution['candidates']) else None,'candidates':[p for p in resolution['candidates'] if p['id']==selected],'basis':resolution.get('basis',[]),'provider':resolution.get('provider','explicit_local_roster_v3')}
    entry['assignee_id']=selected;entry['person_binding_evidence']={**resolution,'selected_id':selected}
    return prepared

def prepare_automatic(db,user,row):
    """Apply unique evidence or persist a pending selection checkpoint for manual resolution."""
    from app.recording_workflow import checkpoint
    directory,entries,resolution,anchor=prepare(db,user,row)
    value=unpack(row);flow=value['workflow']
    if not directory.get('formal_directory'):flow['person_roster_revision']=directory['revision']
    if resolution['automatic_binding']:
        if len(entries)>1 or entries[0]['category']=='query':return entries
        fields={'person_binding_evidence':resolution}
        if not directory.get('formal_directory'):fields['person_roster_revision']=directory['revision']
        else:flow.pop('person_roster_revision',None)
        checkpoint(db,row,value,row.version,**fields)
        return apply_resolution(entries,resolution,resolution['selected_id'])
    if resolution['status']!='needs_selection' or not resolution['candidates']:m.fail(resolution.get('code','PERSON_RESOLUTION_REQUIRED'),409)
    if anchor['resource_versions']:m.fail('EXISTING_TASK_PERSON_SELECTION_UNSUPPORTED',409)
    group={'id':row.id,'state':'pending','version':1,'action_id':entries[0]['action_id'],'original_text':flow['asr_result']['text'],'mention':resolution['mention'],'resolution':resolution,'roster_revision':directory['revision'],'anchor':anchor,'blocked_code':entries[0].get('selection_blocked_code'),'plan_sha256':digest(flow['model_result']),'asr_checkpoint_sha256':digest(flow['asr_result']),'created_at':now(),'synthetic':directory.get('synthetic',True),'formal_directory':directory.get('formal_directory',False),'authorization_revision':directory.get('authorization_revision')}
    group['draft']={'title':entries[0]['title'],'due_at':entries[0].get('due_at'),'no_due':bool(entries[0].get('no_due'))}
    checkpoint(db,row,value,row.version,person_selection=group,state='needs_attention',phase='complete',code='PERSON_SELECTION_REQUIRED',**({'person_roster_revision':directory['revision']} if not directory.get('formal_directory') else {}))
    try:
        from app.admin_center import observe_outcome
        observe_outcome(db,row,value,state='needs_attention',code='PERSON_SELECTION_REQUIRED',manual=False,source='automatic',phase='complete')
    except Exception:pass
    return None

def public(row):
    """Return safe selection fields for a nondeleted recording, or None if absent."""
    value=unpack(row);group=value.get('workflow',{}).get('person_selection')
    if not group or value.get('deleted'):return None
    state=group['state']
    return {'id':row.id,'recording_id':row.id,'recording_version':row.version,'selection_version':group['version'],'state':state,'original_text':group['original_text'],'mention':group['mention'],'roster_revision':group['roster_revision'],'action_id':group['action_id'],'candidates':group['resolution']['candidates'],'scope':'workbench_only','blocked_code':group.get('blocked_code'),'synthetic':group.get('synthetic',True),'authorization_revision':group.get('authorization_revision'),'formal_directory':group.get('formal_directory',False),'dispatched':state=='applied','draft':group.get('draft')}

def visible(item,directory):
    """Mark changed roster or authorization revisions stale and hide unavailable candidates."""
    item['stale']=item['roster_revision']!=directory['revision'] or item.get('formal_directory',False) and item.get('authorization_revision')!=directory.get('authorization_revision')
    allowed={p['id'] for p in directory['people'] if p['active'] and p['authorized']}
    item['candidates']=[] if item['stale'] else [p for p in item['candidates'] if p['id'] in allowed]
    return item

def active_roster(db):
    """Return the formal directory roster when configured, otherwise the local roster."""
    from app.enterprise_directory import row_control
    if row_control(db) is not None:
        from app.directory_recipients import current_roster
        return current_roster(db)
    return roster()

class Select(m.Keyed):
    """Validate a version-bound, idempotent person-selection request."""
    def model_dump(self,*args,**kwargs):
        """Serialize the request while omitting an absent authorization revision."""
        value=super().model_dump(*args,**kwargs)
        if value.get('authorization_revision') is None:value.pop('authorization_revision',None)
        return value
    authorization_revision:int|None=Field(default=None,ge=1)
    recording_version:int=Field(ge=1)
    selection_version:int=Field(ge=1)
    roster_revision:str=Field(min_length=64,max_length=64)
    action_id:str=Field(min_length=36,max_length=36)
    candidate_id:str=Field(min_length=1,max_length=128)

def register(app,*,auth):
    """Install authenticated workbench routes for pending person selections and explicit choices."""
    @app.get('/api/v1/leader/person-selections')
    def unresolved(user=Depends(auth),db=Depends(m.dbdep)):
        """List the caller's pending selections filtered against the current roster."""
        m._workspace(user)
        from app.leader_console import own_rows
        directory=active_roster(db);items=[]
        for row in own_rows(db,user,('leader_recording',)):
            item=public(row)
            if item and item['state']=='pending':
                items.append(visible(item,directory))
        return {'items':items,'scope':'workbench_only','synthetic':directory.get('synthetic',True),'single_action_only':True}

    @app.get('/api/v1/leader/person-selections/{identifier}')
    def detail(identifier:str,user=Depends(auth),db=Depends(m.dbdep)):
        """Return one caller-owned selection with stale and unauthorized candidates filtered."""
        m._workspace(user)
        directory=active_roster(db);row=m._get(db,identifier,'leader_recording',user,creator_only=True);item=public(row)
        if not item:m.fail('NOT_FOUND',404)
        return visible(item,directory)

    @app.post('/api/v1/leader/person-selections/{identifier}/select')
    def select_person(identifier:str,body:Select,req:Request,user=Depends(auth),db=Depends(m.dbdep)):
        """Revalidate versions and source anchors, then apply an authorized choice atomically."""
        m._workspace(user)
        from app.recording_workflow import assert_authorization,apply_instruction,Instruction
        db.execute(text('BEGIN IMMEDIATE'));directory=active_roster(db);row=m._get(db,identifier,'leader_recording',user,creator_only=True);value=unpack(row);flow=value.get('workflow',{});group=flow.get('person_selection')
        if not group or value.get('deleted'):m.fail('NOT_FOUND',404)
        assert_authorization(flow)
        allowed={p['id'] for p in directory['people'] if p['active'] and p['authorized']}
        if body.candidate_id not in allowed:m.fail('NOT_FOUND',404)
        if body.roster_revision!=directory['revision'] or group['roster_revision']!=directory['revision']:m.fail('DIRECTORY_VERSION_CHANGED' if directory.get('formal_directory') else 'ROSTER_REVISION_CHANGED',409)
        if directory.get('formal_directory') and (body.authorization_revision!=directory['authorization_revision'] or group.get('authorization_revision')!=directory['authorization_revision']):m.fail('DIRECTORY_VERSION_CHANGED',409)
        # Recheck current permission before returning an idempotent result for an old request.
        key,signature,replay=m._request(db,user,'person-selection:'+identifier,body)
        if replay:return replay
        if row.version!=body.recording_version or group['version']!=body.selection_version or group['state']!='pending':m.fail('VERSION_CONFLICT',409)
        if body.action_id!=group['action_id'] or body.candidate_id not in {p['id'] for p in group['resolution']['candidates']}:m.fail('PERSON_SELECTION_CONFLICT',409)
        # A choice is valid only for the exact saved transcript, plan and resource versions.
        if digest(flow.get('model_result'))!=group['plan_sha256'] or digest(flow.get('asr_result'))!=group['asr_checkpoint_sha256'] or binding(db,user,row)!={k:group['anchor'][k] for k in ('input_id','input_version','resource_versions')}:m.fail('PEOPLE_CHECKPOINT_CHANGED',409)
        _,entries,resolution,_=prepare(db,user,row)
        if body.candidate_id not in {p['id'] for p in resolution['candidates']}:m.fail('PERSON_SELECTION_CONFLICT',409)
        if directory.get('formal_directory') and digest(value.get('recipient_selection'))!=group['anchor'].get('recipient_sha256'):m.fail('PEOPLE_CHECKPOINT_CHANGED',409)
        if entries[0].get('selection_blocked_code'):m.fail(entries[0]['selection_blocked_code'],409)
        # Selection and task application settle atomically; no provider stage is repeated.
        group.update(state='applying',version=group['version']+1,selected_id=body.candidate_id,selected_at=now());flow['deadline_epoch']=time.time()+30
        if not directory.get('formal_directory'):flow['person_roster_revision']=directory['revision']
        m._cas(db,row,row.version,value)
        prepared=apply_resolution(entries,resolution,body.candidate_id)
        result=apply_instruction(db,user,row,Instruction(idempotency_key='people-apply-'+identifier,version=row.version,text=group['original_text']),origin='owner_selection',commit=False,prepared_actions=prepared)
        m._audit(db,'person_candidate_selected',user,row.id,details={'candidate_id':body.candidate_id,'roster_revision':directory['revision'],'checkpoint_sha256':group['plan_sha256']})
        expected={'generation':flow['authorization_generation'],'configuration_sha256':flow['authorization_configuration_sha256'],**({'roster_revision':directory['revision']} if not directory.get('formal_directory') else {})}
        return m._finish(db,key,signature,{**result,'selection':public(row)},expected_authorization=expected)
