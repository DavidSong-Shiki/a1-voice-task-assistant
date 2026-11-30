"""Manage the versioned owner-bound directory, staging and atomic activation.
Business identity is CorpID+UserID, with no name-based migration or employee login here.
Only operator functions grant or synchronize; directory HTTP routes are read-only.
Activation must retain authorization revisions, content integrity and original expiry.
"""
import asyncio,copy,hashlib,json,time
from datetime import datetime,timedelta,timezone
from sqlalchemy import select,text
from app import demo_mvp as m
from app.models import Record,Session,now
from app.service import unpack
from app.personal_policy import scope_hash,authorization_commit
from app.directory_provider import DirectoryError,collect,word

KINDS=('leader_directory_control','leader_directory_sync','leader_directory_snapshot')
SOURCE='dingtalk_directory'
STATUSES=('open','in_progress','returned','awaiting_acceptance')
# Serialize directory evidence deterministically for hashing.
def canonical(value):return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'))
# Return the SHA-256 digest of canonical directory evidence.
def digest(value):return hashlib.sha256(canonical(value).encode()).hexdigest()
# Derive a stable typed identity from corporation and provider ID, never a display name.
def stable_id(kind,corp,source_id):return 'dt-'+kind+'-'+hashlib.sha256((corp+'\0'+source_id).encode()).hexdigest()
def context():
    """Load the personal-pilot owner policy or reject unsupported runtime modes."""
    if m.settings.mode!='personal_pilot':m.fail('FEATURE_DISABLED',403)
    from app.personal_auth import policy,user
    cfg,policy=policy();return cfg,policy,user(cfg)
def common(cfg,user,synthetic):
    """Build directory provenance fields bound to the configured corporation and owner."""
    return {'source_kind':SOURCE,'synthetic':synthetic,'provider':'dingtalk','directory_corp_id':cfg['organization_id'],'owner_scope_sha256':scope_hash(cfg),'owner_id':user['id'],'created_by':m.actor(user)}
def row_control(db):
    """Load the organization's singleton current-directory control record."""
    return db.scalar(select(Record).where(Record.organization_id==m.ORG,Record.kind==KINDS[0],Record.dedup=='directory-current'))
def control(db,*,required=True):
    """Validate directory control scope and return it alongside current owner policy."""
    cfg,policy,user=context();row=row_control(db)
    if not row:
        if required:raise DirectoryError('DIRECTORY_NOT_CONFIGURED')
        return cfg,policy,user,None,None
    value=unpack(row)
    if value.get('directory_corp_id')!=cfg['organization_id'] or value.get('owner_scope_sha256')!=scope_hash(cfg) or value.get('owner_id')!=user['id']:raise DirectoryError('DIRECTORY_SCOPE_MISMATCH')
    if value.get('created_by',{}).get('id')!=user['id'] or value.get('source_kind')!=SOURCE or value.get('provider')!='dingtalk' or type(value.get('synthetic')) is not bool or type(value.get('enabled')) is not bool or value.get('scope')!='all_enterprise_with_descendants' or type(value.get('authorization_revision')) is not int or value['authorization_revision']<1 or type(value.get('max_age_seconds')) is not int or not 60<=value['max_age_seconds']<=86400:raise DirectoryError('DIRECTORY_CONTROL_INVALID')
    return cfg,policy,user,row,value

def authorize_all(*,authorization_ref,synthetic=False,enabled=True,max_age_seconds=86400):
    """Explicit operator grant, not inferred from directory read permissions."""
    word(authorization_ref,256)
    if type(synthetic) is not bool or type(enabled) is not bool or type(max_age_seconds) is not int or not 60<=max_age_seconds<=86400:raise DirectoryError('DIRECTORY_GRANT_INVALID')
    with Session() as db:
        db.execute(text('BEGIN IMMEDIATE'));cfg,policy,user,row,old=control(db,required=False)
        value={**common(cfg,user,synthetic),'enabled':enabled,'authorization_revision':old['authorization_revision']+1 if old else 1,'authorization_ref':authorization_ref,'scope':'all_enterprise_with_descendants','max_age_seconds':max_age_seconds,'current_snapshot_id':old.get('current_snapshot_id') if old else None,'last_sync_id':None,'running_sync_id':None,'updated_at':now(),'authorization_history':[*old.get('authorization_history',[]),{'revision':old['authorization_revision'],'enabled':old['enabled'],'ref':old['authorization_ref'],'replaced_at':now()}] if old else []}
        if old and old['synthetic']!=synthetic:value['current_snapshot_id']=None
        if row:m._cas(db,row,row.version,value)
        else:row=m._new(db,KINDS[0],value,'directory-current')
        m._audit(db,'directory_dispatch_authorization_changed',user,row.id,details={'authorization_revision':value['authorization_revision'],'scope':value['scope'],'enabled':enabled,'reference':authorization_ref})
        with authorization_commit(m.settings.state_dir):
            current_cfg,current_policy,_=context()
            if current_policy['generation']!=policy['generation'] or scope_hash(current_cfg)!=scope_hash(cfg):raise DirectoryError('DIRECTORY_AUTHORIZATION_CHANGED')
            db.commit()
        return {'authorization_revision':value['authorization_revision'],'scope':value['scope'],'enabled':enabled}

def _check_source(reader,cfg,value):
    """Require reader corporation and evidence kind to match the directory grant."""
    if reader.organization_id!=cfg['organization_id']:raise DirectoryError('DIRECTORY_SCOPE_MISMATCH')
    if reader.evidence_kind!=('synthetic_fixture' if value['synthetic'] else 'dingtalk_readonly'):raise DirectoryError('DIRECTORY_SOURCE_MISMATCH')

def _snapshot_data(cfg,user,synthetic,raw,attempt_id,started_at,ttl,previous):
    """Build a staged snapshot, retaining missing people and flagging large removals."""
    corp=cfg['organization_id'];departments={};employees={}
    for source,value in raw['departments'].items():
        ident=stable_id('dept',corp,source);parent=value['parent_source_id']
        departments[ident]={'id':ident,'source_dept_id':source,'parent_id':stable_id('dept',corp,parent) if parent else None,'name':value['name'],'name_origin':value['name_origin']}
    for uid,value in raw['employees'].items():
        ident=stable_id('user',corp,uid)
        employees[ident]={'id':ident,'source_user_id':uid,'name':value['name'],'department_ids':sorted(stable_id('dept',corp,d) for d in value['department_ids']),'availability':'present','account_activated':value['account_activated'],'identity_source':'dingtalk'}
        if synthetic and value.get('aliases'):employees[ident]['aliases']=value['aliases']
    old_people=previous.get('employees',{}) if previous else {};old_departments=previous.get('departments',{}) if previous else {}
    removed=sorted(k for k,v in old_people.items() if v['availability']=='present' and k not in employees)
    # Missing from one scan means pending verification, not confirmed departure.
    pending={k:{**copy.deepcopy(v),'availability':'pending_verification','missing_since':now()} for k,v in old_people.items() if k not in employees}
    prior_pending={k:v for k,v in old_people.items() if v['availability']=='pending_verification'}
    for k in prior_pending:
        if k in pending:pending[k]['missing_since']=prior_pending[k].get('missing_since',pending[k]['missing_since'])
    old_present=sum(v['availability']=='present' for v in old_people.values())
    change={'added':sorted(set(employees)-set(old_people)),'missing':removed,'changed':sorted(k for k in employees if k in old_people and {f:employees[k].get(f) for f in ('name','department_ids','account_activated','availability','aliases')}!={f:old_people[k].get(f) for f in ('name','department_ids','account_activated','availability','aliases')}),'departments_added':sorted(set(departments)-set(old_departments)),'departments_missing':sorted(set(old_departments)-set(departments))}
    old_relations={(uid,dept) for uid,p in old_people.items() if p['availability']=='present' for dept in p['department_ids']};new_relations={(uid,dept) for uid,p in employees.items() for dept in p['department_ids']}
    change.update(memberships_added=sorted(new_relations-old_relations),memberships_missing=sorted(old_relations-new_relations))
    # Large removals require review: 20% of people/memberships or 25% of departments.
    suspicious=(old_present>0 and len(removed)/old_present>0.20) or (len(old_departments)>1 and len(change['departments_missing'])/len(old_departments)>0.25) or (bool(old_relations) and len(old_relations-new_relations)/len(old_relations)>0.20)
    at=now();payload={'departments':departments,'employees':{**employees,**pending},'root_department_id':stable_id('dept',corp,raw['root_source_id']),'counts':{'employees':len(employees),'departments':len(departments)-1,'memberships':sum(len(v['department_ids']) for v in employees.values())},'proof':raw['proof']}
    return {**common(cfg,user,synthetic),'state':'staged','sync_id':attempt_id,'sync_started_at':started_at,'synced_at':at,'expires_at':(datetime.now(timezone.utc)+timedelta(seconds=ttl)).isoformat(),'roster_revision':digest({'corp':corp,'attempt':attempt_id,'payload':payload}),'content_sha256':digest(payload),'payload':payload,'change':change,'requires_review':suspicious,'review_ref':None}

async def sync(reader):
    """One complete scan. No loop, live timer or automatic retries."""
    with Session() as db:
        db.execute(text('BEGIN IMMEDIATE'));cfg,policy,user,ctl,cv=control(db)
        if not cv['enabled']:raise DirectoryError('DIRECTORY_DISPATCH_DISABLED')
        _check_source(reader,cfg,cv)
        if cv.get('running_sync_id'):raise DirectoryError('DIRECTORY_SYNC_RUNNING')
        started=now();attempt=m._new(db,KINDS[1],{**common(cfg,user,cv['synthetic']),'state':'running','started_at':started,'deadline_at':(datetime.now(timezone.utc)+timedelta(seconds=600)).isoformat(),'finished_at':None,'code':None,'authorization_revision':cv['authorization_revision'],'authorization_generation':policy['generation'],'snapshot_id':None})
        attempt_id=attempt.id;cv.update(last_sync_id=attempt_id,running_sync_id=attempt_id);m._cas(db,ctl,ctl.version,cv);db.commit()
    try:
        raw=await asyncio.wait_for(collect(reader),timeout=600)
        with Session() as db:
            db.execute(text('BEGIN IMMEDIATE'));cfg,current_policy,user,ctl,current=control(db)
            # The remote scan ran outside the transaction; recheck the grant before activation.
            if current['running_sync_id']!=attempt_id or current['authorization_revision']!=cv['authorization_revision'] or current_policy['generation']!=policy['generation'] or not current['enabled']:raise DirectoryError('DIRECTORY_AUTHORIZATION_CHANGED')
            _check_source(reader,cfg,current)
            old=db.get(Record,current['current_snapshot_id']) if current.get('current_snapshot_id') else None
            previous=unpack(old)['payload'] if old else None
            data=_snapshot_data(cfg,user,current['synthetic'],raw,attempt_id,started,current['max_age_seconds'],previous)
            snapshot=m._new(db,KINDS[2],data,data['roster_revision']);attempt=db.get(Record,attempt_id);av=unpack(attempt)
            av.update(state='review_required' if data['requires_review'] else 'validated',finished_at=now(),snapshot_id=snapshot.id,code='DIRECTORY_CHANGE_REVIEW_REQUIRED' if data['requires_review'] else None);m._cas(db,attempt,attempt.version,av)
            if data['requires_review']:
                current['running_sync_id']=None;m._cas(db,ctl,ctl.version,current);db.commit()
                return {'state':'review_required','sync_id':attempt_id,'change_counts':{k:len(v) for k,v in data['change'].items()},'active_roster_unchanged':True}
            return _activate(db,cfg,current_policy,user,ctl,current,attempt,snapshot,review_ref=None)
    except Exception as error:
        code=str(error) if isinstance(error,DirectoryError) else ('DIRECTORY_SYNC_TIMEOUT' if isinstance(error,TimeoutError) else 'DIRECTORY_SYNC_FAILED')
        with Session() as db:
            db.execute(text('BEGIN IMMEDIATE'));attempt=db.get(Record,attempt_id)
            if attempt:
                av=unpack(attempt);av.update(state='failed',finished_at=now(),code=code);m._cas(db,attempt,attempt.version,av)
            ctl=row_control(db)
            if ctl:
                current=unpack(ctl)
                if current.get('running_sync_id')==attempt_id:current['running_sync_id']=None;m._cas(db,ctl,ctl.version,current)
            db.commit()
        raise DirectoryError(code) from None

def _activate(db,cfg,policy,user,ctl,cv,attempt,snapshot,review_ref):
    """Validate and atomically activate a staged snapshot under unchanged authorization."""
    value=unpack(snapshot)
    if value['state']!='staged' or value['content_sha256']!=digest(value['payload']) or effective_expiry(cv,value)<=datetime.now(timezone.utc):raise DirectoryError('DIRECTORY_STAGE_INVALID')
    if value['owner_scope_sha256']!=scope_hash(cfg) or value['directory_corp_id']!=cfg['organization_id']:raise DirectoryError('DIRECTORY_SCOPE_MISMATCH')
    av=unpack(attempt)
    if av.get('operation')!='rollback' and datetime.fromisoformat(av['deadline_at'])<(datetime.fromisoformat(av['finished_at']) if av.get('finished_at') else datetime.now(timezone.utc)):raise DirectoryError('DIRECTORY_SYNC_TIMEOUT')
    if av['authorization_revision']!=cv['authorization_revision'] or av['authorization_generation']!=policy['generation'] or not cv['enabled']:raise DirectoryError('DIRECTORY_AUTHORIZATION_CHANGED')
    value.update(state='active',review_ref=review_ref,activated_at=now(),expires_at=effective_expiry(cv,value).isoformat());m._cas(db,snapshot,snapshot.version,value)
    av.update(state='succeeded',code=None,finished_at=now());m._cas(db,attempt,attempt.version,av)
    cv.update(current_snapshot_id=snapshot.id,running_sync_id=None,last_sync_id=attempt.id);m._cas(db,ctl,ctl.version,cv)
    m._audit(db,'directory_snapshot_activated',user,snapshot.id,details={'roster_revision':value['roster_revision'],'authorization_revision':cv['authorization_revision'],'counts':value['payload']['counts'],'change_counts':{k:len(v) for k,v in value['change'].items()},'review_ref':review_ref})
    # Hold the policy commit lock so activation cannot race authorization replacement.
    with authorization_commit(m.settings.state_dir):
        current_cfg,current_policy,_=context()
        if current_policy['generation']!=policy['generation'] or scope_hash(current_cfg)!=scope_hash(cfg):raise DirectoryError('DIRECTORY_AUTHORIZATION_CHANGED')
        db.commit()
    return {'state':'fresh','sync_id':attempt.id,'roster_revision':value['roster_revision'],'authorization_revision':cv['authorization_revision'],'counts':value['payload']['counts']}

def approve_staged(attempt_id,*,review_ref):
    """Activate the latest review-required scan with an explicit review reference."""
    word(review_ref,256)
    with Session() as db:
        db.execute(text('BEGIN IMMEDIATE'));cfg,policy,user,ctl,cv=control(db);attempt=db.get(Record,attempt_id)
        if not attempt or attempt.kind!=KINDS[1] or unpack(attempt).get('owner_scope_sha256')!=scope_hash(cfg):raise DirectoryError('DIRECTORY_STAGE_INVALID')
        av=unpack(attempt)
        if cv.get('running_sync_id') or cv.get('last_sync_id')!=attempt_id or av['state']!='review_required':raise DirectoryError('DIRECTORY_STAGE_SUPERSEDED')
        snapshot=db.get(Record,av['snapshot_id']);return _activate(db,cfg,policy,user,ctl,cv,attempt,snapshot,review_ref)

def abandon_sync(attempt_id,*,review_ref):
    """Mark the currently running scan as failed without activating its snapshot."""
    word(review_ref,256)
    with Session() as db:
        db.execute(text('BEGIN IMMEDIATE'));cfg,policy,user,ctl,cv=control(db);attempt=db.get(Record,attempt_id)
        if not attempt or attempt.kind!=KINDS[1] or unpack(attempt).get('owner_scope_sha256')!=scope_hash(cfg) or cv.get('running_sync_id')!=attempt_id:raise DirectoryError('DIRECTORY_STAGE_INVALID')
        av=unpack(attempt);av.update(state='failed',finished_at=now(),code='DIRECTORY_SYNC_INTERRUPTED',review_ref=review_ref);m._cas(db,attempt,attempt.version,av);cv['running_sync_id']=None;m._cas(db,ctl,ctl.version,cv)
        m._audit(db,'directory_sync_abandoned',user,attempt.id,details={'review_ref':review_ref})
        with authorization_commit(m.settings.state_dir):
            _,current_policy,_=context()
            if current_policy['generation']!=policy['generation']:raise DirectoryError('DIRECTORY_AUTHORIZATION_CHANGED')
            db.commit()
        return {'state':'failed','sync_id':attempt_id,'code':'DIRECTORY_SYNC_INTERRUPTED'}

def rollback_snapshot(snapshot_id,*,review_ref):
    """Reviewed rollback never renews old TTL or revives known-missing people."""
    word(review_ref,256)
    with Session() as db:
        db.execute(text('BEGIN IMMEDIATE'));cfg,policy,user,ctl,cv=control(db)
        _,_,_,latest=current(db)
        if cv.get('running_sync_id'):raise DirectoryError('DIRECTORY_SYNC_RUNNING')
        old=db.get(Record,snapshot_id)
        if not old or old.kind!=KINDS[2]:raise DirectoryError('DIRECTORY_STAGE_INVALID')
        old_value=unpack(old)
        if old_value.get('owner_scope_sha256')!=scope_hash(cfg) or old_value.get('directory_corp_id')!=cfg['organization_id'] or old_value.get('synthetic')!=cv['synthetic']:raise DirectoryError('DIRECTORY_SCOPE_MISMATCH')
        if old_value['content_sha256']!=digest(old_value['payload']) or effective_expiry(cv,old_value)<=datetime.now(timezone.utc):raise DirectoryError('DIRECTORY_STAGE_INVALID')
        payload=copy.deepcopy(old_value['payload'])
        for uid,person in latest['payload']['employees'].items():
            if uid not in payload['employees']:
                payload['employees'][uid]={**copy.deepcopy(person),'availability':'pending_verification','missing_since':person.get('missing_since',now())}
            elif person['availability']=='pending_verification':
                payload['employees'][uid].update(availability='pending_verification',missing_since=person.get('missing_since',now()))
        present=[p for p in payload['employees'].values() if p['availability']=='present']
        payload['counts']={'employees':len(present),'departments':len(payload['departments'])-1,'memberships':sum(len(p['department_ids']) for p in present)}
        # Proof belongs to the original verified read. Known-missing overrides
        # are explicit, separately audited and cannot create eligible people.
        at=now();attempt=m._new(db,KINDS[1],{**common(cfg,user,cv['synthetic']),'state':'validated','operation':'rollback','source_snapshot_id':old.id,'started_at':at,'finished_at':at,'code':None,'authorization_revision':cv['authorization_revision'],'authorization_generation':policy['generation'],'snapshot_id':None})
        before=latest['payload'];old_present={k:v for k,v in before['employees'].items() if v['availability']=='present'};new_present={k:v for k,v in payload['employees'].items() if v['availability']=='present'}
        change={'added':sorted(set(new_present)-set(old_present)),'missing':sorted(set(old_present)-set(new_present)),'changed':sorted(k for k in new_present if k in old_present and any(new_present[k].get(f)!=old_present[k].get(f) for f in ('name','department_ids','account_activated'))),'departments_added':sorted(set(payload['departments'])-set(before['departments'])),'departments_missing':sorted(set(before['departments'])-set(payload['departments']))}
        data={**copy.deepcopy(old_value),**common(cfg,user,cv['synthetic']),'state':'staged','sync_id':attempt.id,'source_snapshot_id':old.id,'rollback_missing_overrides':True,'payload':payload,'content_sha256':digest(payload),'roster_revision':digest({'corp':cfg['organization_id'],'attempt':attempt.id,'payload':payload}),'requires_review':False,'change':change}
        staged=m._new(db,KINDS[2],data,data['roster_revision']);av=unpack(attempt);av['snapshot_id']=staged.id;m._cas(db,attempt,attempt.version,av)
        return _activate(db,cfg,policy,user,ctl,cv,attempt,staged,review_ref)

def effective_expiry(cv,value):
    """Return the earlier of snapshot expiry and the current maximum-age deadline."""
    return min(datetime.fromisoformat(value['expires_at']),datetime.fromisoformat(value['synced_at'])+timedelta(seconds=cv['max_age_seconds']))

def current(db,*,require_fresh=True):
    """Return an integrity-checked active snapshot, optionally enforcing freshness and scan state."""
    cfg,policy,user,ctl,cv=control(db)
    if not cv['enabled']:raise DirectoryError('DIRECTORY_DISPATCH_DISABLED')
    snapshot=db.get(Record,cv.get('current_snapshot_id')) if cv.get('current_snapshot_id') else None
    if not snapshot or snapshot.kind!=KINDS[2]:raise DirectoryError('DIRECTORY_NOT_READY')
    value=unpack(snapshot)
    if value.get('owner_scope_sha256')!=scope_hash(cfg) or value.get('directory_corp_id')!=cfg['organization_id'] or value.get('synthetic')!=cv['synthetic']:raise DirectoryError('DIRECTORY_SCOPE_MISMATCH')
    if value['state']!='active' or value['content_sha256']!=digest(value['payload']):raise DirectoryError('DIRECTORY_SNAPSHOT_INVALID')
    if require_fresh:
        attempt=db.get(Record,cv.get('last_sync_id')) if cv.get('last_sync_id') else None
        if attempt:
            av=unpack(attempt)
            if av['state']=='running' and datetime.fromisoformat(av['deadline_at'])<=datetime.now(timezone.utc):raise DirectoryError('DIRECTORY_SYNC_FAILED')
            if av['state']=='review_required':raise DirectoryError('DIRECTORY_CHANGE_REVIEW_REQUIRED')
            if av['state']=='failed':
                raise DirectoryError('DIRECTORY_PERMISSION_UNAVAILABLE' if av.get('code') in ('DIRECTORY_PERMISSION_UNAVAILABLE','DIRECTORY_PERMISSION_OR_API_ERROR') else 'DIRECTORY_SYNC_FAILED')
        if effective_expiry(cv,value)<=datetime.now(timezone.utc):raise DirectoryError('DIRECTORY_STALE')
    return cfg,user,cv,value

def status(db):
    """Project safe directory readiness and latest scan state for the workbench."""
    try:
        cfg,policy,user,ctl,cv=control(db,required=False)
        if cv is None:return {'state':'not_configured','roster_revision':None,'authorization_revision':None,'source':'dingtalk','synced_at':None,'expires_at':None,'counts':{'employees':0,'departments':0,'memberships':0},'last_sync':None,'dispatch_scope':'all_enterprise_with_descendants','login_scope':'owner_only','simulation':False}
        snapshot=db.get(Record,cv.get('current_snapshot_id')) if cv.get('current_snapshot_id') else None;value=unpack(snapshot) if snapshot else None
        attempt=db.get(Record,cv.get('last_sync_id')) if cv.get('last_sync_id') else None;av=unpack(attempt) if attempt else None
        try:current(db);state='fresh'
        except DirectoryError as error:
            state='permission_unavailable' if str(error) in ('DIRECTORY_PERMISSION_UNAVAILABLE','DIRECTORY_DISPATCH_DISABLED','DIRECTORY_PERMISSION_OR_API_ERROR') else ('stale' if str(error)=='DIRECTORY_STALE' else ('sync_failed' if str(error)=='DIRECTORY_SYNC_FAILED' else ('review_required' if str(error)=='DIRECTORY_CHANGE_REVIEW_REQUIRED' else 'not_configured')))
        return {'state':state,'roster_revision':value['roster_revision'] if value else None,'authorization_revision':cv['authorization_revision'],'source':'dingtalk','synced_at':value['synced_at'] if value else None,'expires_at':effective_expiry(cv,value).isoformat() if value else None,'counts':value['payload']['counts'] if value else {'employees':0,'departments':0,'memberships':0},'last_sync':{'id':attempt.id,**{k:av.get(k) for k in ('state','code','started_at','finished_at')}} if attempt else None,'dispatch_scope':cv['scope'],'login_scope':'owner_only','simulation':cv['synthetic']}
    except DirectoryError:return {'state':'permission_unavailable','source':'dingtalk','roster_revision':None,'authorization_revision':None,'synced_at':None,'expires_at':None,'counts':{'employees':0,'departments':0,'memberships':0},'last_sync':None,'dispatch_scope':'all_enterprise_with_descendants','login_scope':'owner_only','simulation':False}

def department_path(payload,department_id):
    """Return the root-to-department path, rejecting missing nodes or cycles."""
    result=[];seen=set();key=department_id
    while key is not None:
        if key in seen or key not in payload['departments']:raise DirectoryError('DIRECTORY_TREE_CONFLICT')
        seen.add(key);value=payload['departments'][key];result.append({'id':key,'name':value['name']});key=value['parent_id']
    return list(reversed(result))

def public_employee(data,payload,*,synthetic=None):
    """Project employee identity, department paths and availability without private provider IDs."""
    result={'id':data['id'],'name':data['name'],'departments':[{'id':d,'name':payload['departments'][d]['name'],'path':department_path(payload,d)} for d in data['department_ids']],'availability':data['availability'],'assignable':data['availability']=='present','identity_source':'dingtalk','account_activated':data['account_activated']}
    if synthetic is not None:result['identity_evidence']='synthetic_fixture' if synthetic else 'dingtalk_readonly'
    return result
def version_guard(cv,value,roster_revision=None,authorization_revision=None):
    """Reject supplied roster or authorization revisions that no longer match."""
    if roster_revision is not None and roster_revision!=value['roster_revision'] or authorization_revision is not None and authorization_revision!=cv['authorization_revision']:raise DirectoryError('DIRECTORY_VERSION_CHANGED')
def descendants(payload,department_id,include=True):
    """Return the requested department and optionally its descendant IDs."""
    if department_id not in payload['departments']:raise DirectoryError('DIRECTORY_DEPARTMENT_UNKNOWN')
    result={department_id}
    if include:
        todo=[department_id]
        while todo:
            parent=todo.pop()
            for key,d in payload['departments'].items():
                if d['parent_id']==parent and key not in result:result.add(key);todo.append(key)
    return result

def assignment_member(db,employee_id,*,roster_revision=None,authorization_revision=None):
    """Resolve an assignable current employee and bind directory revisions to the transaction."""
    from app.delegate_grant import assignee
    allowed=assignee(db)
    if allowed is not None and employee_id not in allowed:raise DirectoryError('DIRECTORY_EMPLOYEE_UNAVAILABLE')
    cfg,user,cv,value=current(db);version_guard(cv,value,roster_revision,authorization_revision);person=value['payload']['employees'].get(employee_id)
    if not person or person['availability']!='present':raise DirectoryError('DIRECTORY_EMPLOYEE_UNAVAILABLE')
    from app.admin_center import assignable
    if not assignable(db,employee_id):raise DirectoryError('ADMIN_MEMBER_NOT_ASSIGNABLE')
    guard={'roster_revision':value['roster_revision'],'authorization_revision':cv['authorization_revision']}
    previous=db.info.get('directory_guard')
    if previous and previous!=guard:raise DirectoryError('DIRECTORY_VERSION_CHANGED')
    # The write path must recheck these exact revisions before committing assignments.
    db.info['directory_guard']=guard
    result=public_employee(person,value['payload'],synthetic=value['synthetic']);result.update(department=result['departments'][0]['name'] if len(result['departments'])==1 else None,identity_organization_id=cfg['organization_id'])
    return result

def validate_write_guard(db):
    """Revalidate any directory revisions captured earlier in this transaction."""
    guard=db.info.get('directory_guard')
    if guard:
        _,_,cv,value=current(db);version_guard(cv,value,**guard)
