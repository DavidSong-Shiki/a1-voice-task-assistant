"""Authenticated workbench projections of the enterprise directory.
The app factory registers these routes for department browsing and employee lookup.
Respect directory revisions and delegate recipient limits; employee detail only lists
tasks already visible to the caller and never extends task access."""
from fastapi import Depends,Query
from app import demo_mvp as m
from app import enterprise_directory as d
from app.directory_provider import DirectoryError
from app.delegate_grant import assignee as delegate_assignee

def reject(error):
    """Translate directory failures into bounded availability, conflict or validation HTTP errors."""
    code=str(error)
    status=404 if code=='DIRECTORY_EMPLOYEE_UNAVAILABLE' else (409 if code=='DIRECTORY_VERSION_CHANGED' else (422 if code in ('DIRECTORY_DEPARTMENT_UNKNOWN','DIRECTORY_VERSION_REQUIRED') else 503))
    m.fail(code,status)

def dataset(db,roster_revision,authorization_revision):
    """Load a current directory and require paired revision parameters when supplied."""
    if (roster_revision is None)!=(authorization_revision is None):raise DirectoryError('DIRECTORY_VERSION_REQUIRED')
    cfg,user,cv,value=d.current(db);d.version_guard(cv,value,roster_revision,authorization_revision)
    return cfg,user,cv,value

def versions(cv,value):
    """Project the roster and authorization revisions used by a directory response."""
    return {'roster_revision':value['roster_revision'],'authorization_revision':cv['authorization_revision']}

def department_items(payload):
    """Project department paths and distinct direct and subtree employee counts."""
    departments=payload['departments'];members={key:set() for key in departments}
    for ident,person in payload['employees'].items():
        if person['availability']=='present':
            for dept in person['department_ids']:members[dept].add(ident)
    direct={key:len(values) for key,values in members.items()};subtree={};children={key:[] for key in departments}
    for ident,department in departments.items():
        if department['parent_id'] is not None:children[department['parent_id']].append(ident)
    order=[];queue=[payload['root_department_id']]
    while queue:
        key=queue.pop();order.append(key);queue.extend(children[key])
    # Merge sets bottom-up so multi-department members count once in each subtree.
    for key in reversed(order):
        subtree[key]=len(members[key]);parent=departments[key]['parent_id']
        if parent is not None:members[parent].update(members.pop(key))
    return [{'id':key,'name':value['name'],'parent_id':value['parent_id'],'source_dept_id':value['source_dept_id'],'source_parent_dept_id':departments[value['parent_id']]['source_dept_id'] if value['parent_id'] else None,'path':d.department_path(payload,key),'direct_employee_count':direct[key],'subtree_employee_count':subtree[key]} for key,value in sorted(departments.items(),key=lambda x:(x[1]['name'],x[0]))]

def visible_status(db,user):
    """Remove broad directory metadata when the session has a delegate recipient restriction."""
    status=d.status(db)
    if delegate_assignee(db) is not None:
        status.pop('counts',None)
        status.pop('last_sync',None)
        status.update(dispatch_scope='owner_recipient_only',login_scope='two_person_pilot')
    return status


def legacy_links(db,user):
    """List caller-owned tasks whose legacy assignees still need explicit directory mapping."""
    from app.leader_console import own_rows
    result=[]
    for row in own_rows(db,user,('task','task_request')):
        value=m._view(row);person=value.get('assignee',{})
        if person.get('identity_source')=='dingtalk':continue
        result.append({'resource_id':row.id,'resource_kind':row.kind,'title':value['title'],'status':value['status'],'original_assignee':person,'mapping_state':'explicit_confirmation_required'})
    return result

def register(app,*,auth):
    """Install authenticated directory status, department and employee projection routes."""
    @app.get('/api/v1/leader/directory/status')
    def directory_status(user=Depends(auth),db=Depends(m.dbdep)):
        """Return scoped directory health and the caller's pending legacy-mapping count."""
        m._workspace(user);result=visible_status(db,user);result['legacy_links']={'pending_mapping_count':len(legacy_links(db,user))};return result

    @app.get('/api/v1/leader/directory/legacy-links')
    def directory_legacy_links(user=Depends(auth),db=Depends(m.dbdep)):
        """List legacy task links without performing automatic identity migration."""
        m._workspace(user);d.context();return {'items':legacy_links(db,user),'scope':'created_by_current_owner','automatic_migration':False}

    @app.get('/api/v1/leader/departments')
    def departments(user=Depends(auth),db=Depends(m.dbdep)):
        """Return current department projections unless delegate restrictions prohibit browsing."""
        m._workspace(user)
        if delegate_assignee(db) is not None:m.fail('FEATURE_DISABLED',403)
        try:
            _,_,cv,value=dataset(db,None,None);return {'items':department_items(value['payload']),**versions(cv,value),'simulation':value['synthetic']}
        except DirectoryError as error:reject(error)

    @app.get('/api/v1/leader/employees')
    def employees(q:str=Query('',max_length=100),department_id:str|None=Query(None,max_length=100),include_descendants:bool=True,page:int=Query(1,ge=1,le=10000),page_size:int=Query(50,ge=1,le=100),roster_revision:str|None=Query(None,max_length=128),authorization_revision:int|None=Query(None,ge=1),user=Depends(auth),db=Depends(m.dbdep)):
        """Filter and paginate present authorized people with current assignment eligibility."""
        m._workspace(user)
        try:
            _,_,cv,value=dataset(db,roster_revision,authorization_revision);payload=value['payload']
            allowed=delegate_assignee(db)
            if allowed is not None and department_id:raise DirectoryError('DIRECTORY_DEPARTMENT_UNKNOWN')
            departments=d.descendants(payload,department_id,include_descendants) if department_id else None
            people=[p for p in payload['employees'].values() if (allowed is None or p['id'] in allowed) and p['availability']=='present' and (not q.strip() or q.strip().casefold() in p['name'].casefold()) and (departments is None or departments.intersection(p['department_ids']))]
            people.sort(key=lambda p:(p['name'].casefold(),p['id']));start=(page-1)*page_size
            from app.admin_center import assignable_map
            page_items=people[start:start+page_size]
            assignable=assignable_map(db,[person['id'] for person in page_items])
            items=[]
            for person in page_items:
                item=d.public_employee(person,payload,synthetic=value['synthetic'])
                item['assignable']=assignable.get(person['id'],False)
                items.append(item)
            return {'items':items,'total':len(people),'page':page,'page_size':page_size,'has_more':start+page_size<len(people),**versions(cv,value),'simulation':value['synthetic']}
        except DirectoryError as error:reject(error)

    @app.get('/api/v1/leader/employees/{identifier}')
    def employee_detail(identifier:str,roster_revision:str|None=Query(None,max_length=128),authorization_revision:int|None=Query(None,ge=1),user=Depends(auth),db=Depends(m.dbdep)):
        """Return a visible employee and caller-owned tasks with matching identity evidence."""
        m._workspace(user)
        from app.leader_console import own_rows,item
        try:
            cfg,_,cv,value=dataset(db,roster_revision,authorization_revision);employee=value['payload']['employees'].get(identifier)
            if delegate_assignee(db) is not None and identifier not in delegate_assignee(db):raise DirectoryError('DIRECTORY_EMPLOYEE_UNAVAILABLE')
            if not employee or employee['availability']!='present':raise DirectoryError('DIRECTORY_EMPLOYEE_UNAVAILABLE')
            tasks=[]
            # Directory visibility never grants access to tasks owned by another actor.
            for row in own_rows(db,user,('task','task_request')):
                task=m._view(row);assignee=task.get('assignee',{})
                if assignee.get('id')==identifier and assignee.get('identity_source')=='dingtalk' and assignee.get('identity_evidence')==('synthetic_fixture' if value['synthetic'] else 'dingtalk_readonly') and assignee.get('identity_organization_id')==cfg['organization_id'] and task['status'] in d.STATUSES:tasks.append(item(db,user,row))
            return {'employee':d.public_employee(employee,value['payload'],synthetic=value['synthetic']),'tasks':{'items':tasks,'total':len(tasks),'scope':'created_by_current_owner','statuses':list(d.STATUSES)},**versions(cv,value),'simulation':value['synthetic']}
        except DirectoryError as error:reject(error)
