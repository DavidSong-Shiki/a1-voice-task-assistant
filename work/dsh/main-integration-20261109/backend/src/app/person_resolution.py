"""Transparent full-name evidence rules over an already-authorized local roster.
Used by instruction compilation, selection validation and source-policy confirmation.
No enterprise lookup or model call occurs here; suggestions never confer identity or permission."""
import re
from sqlalchemy import select
from app.models import Record
from app.service import unpack
from app import auth

def department_names(person):
    """Return department names from structured memberships or the legacy single department."""
    values=person.get('departments')
    if isinstance(values,list):return [d['name'] for d in values if isinstance(d,dict) and isinstance(d.get('name'),str)]
    return [person['department']] if isinstance(person.get('department'),str) and person['department'] else []


def resolve(db, user, evidence, selected_task=None):
    """Resolve source evidence and enforce delegated-recipient scope before returning candidates."""
    from app.delegate_grant import assignee
    allowed=assignee(db)
    if not allowed:
        return resolve_people(db,user,evidence,auth.members(db),selected_task)
    from app import enterprise_directory as directory
    from app.directory_provider import DirectoryError
    from app.demo_mvp import fail
    try:
        _,_,_,snapshot=directory.current(db)
        payload=snapshot['payload']
        people=[directory.public_employee(person,payload,synthetic=snapshot['synthetic'])
                for person in payload['employees'].values() if person['availability']=='present']
    except DirectoryError as error:fail(str(error),409)
    scoped={person['id']:person for person in auth.members(db)}
    result=resolve_people(db,user,evidence,people,selected_task)
    if result['status']=='not_matched':return result
    if result['status']=='unique' and result['selected_id'] in allowed and result['selected_id'] in scoped:
        result['candidates']=[scoped[result['selected_id']]]
        return result
    # Do not manufacture a unique match by hiding identities outside the delegate scope.
    outside=result['status']=='unique'
    result.update(status='conflict',matched_name=None,selected_id=None,candidates=[],
                  basis=['原文指定人员超出双方授权范围' if outside else '原文人员未能唯一核验为本次授权的接收人'])
    if outside:result['code']='DELEGATE_RECIPIENT_NOT_ALLOWED'
    return result


def resolve_people(db,user,evidence,people,selected_task):
    """Combine exact names, attached departments and stable task references without guessing."""
    names = sorted({p['name'] for p in people if p['name'] not in ('小王','小李')}, key=lambda v:(-len(v),v))
    found = [name for name in names if name in evidence]
    result = {'provider':'local_rules_directory', 'status':'not_matched', 'matched_name':None,
              'selected_id':None, 'candidates':[], 'basis':[], 'context_task_ids':[]}
    if not found:
        result['basis']=['未匹配授权目录中的完整姓名；请领导明确选择授权人员']
        return result
    if len(found) != 1:
        result.update(status='conflict', basis=['原文含多个完整姓名，请拆分或澄清，规则不猜测'])
        result['candidates']=[p for p in people if p['name'] in found]
        return result
    name = found[0]; candidates = [p for p in people if p['name'] == name]
    result.update(matched_name=name, candidates=candidates)
    allowed = {p['id'] for p in candidates}
    basis = ['授权目录完整姓名匹配：'+name]
    departments = set()
    for match in re.finditer(re.escape(name), evidence):
        before=evidence[max(0,match.start()-16):match.start()]
        known=[department for p in candidates for department in department_names(p) if
               re.search(re.escape(department)+r'(?:的)?(?:工程师|经理|负责人)?$',before)]
        if known:
            departments.update(known)
            continue
        clue=re.search(r'(?:^|[，。；;\s]|请|让|安排|麻烦)([\u4e00-\u9fff]{2,8}部)(?:的)?(?:工程师|经理|负责人)?$',before)
        if clue:
            departments.add(re.sub(r'^(?:请|让|安排|麻烦)+','',clue.group(1)))
    if departments:
        basis.append('原文明示部门：'+'、'.join(sorted(departments)))
        if len(departments) != 1:
            result.update(status='conflict', basis=basis+['部门证据冲突，不预选'])
            return result
        allowed &= {p['id'] for p in candidates if departments.intersection(department_names(p))}
    contexts=[]
    for row in db.scalars(select(Record).where(Record.organization_id==auth.ORG,Record.kind=='task')):
        value=unpack(row)
        if value.get('source_kind')!='demo_mvp' or value.get('created_by',{}).get('id')!=user['id']:
            continue
        # Shared task wording is not an identity link. Only a stable task ID
        # in the source or a server-validated selected_task can narrow people.
        explicit = row.id in evidence
        if explicit or selected_task is not None and row.id==selected_task.id:
            contexts.append((row.id,value.get('assignee',{}).get('id')))
    if contexts:
        result['context_task_ids']=[v[0] for v in contexts]
        assignees={v[1] for v in contexts}
        basis.append('本人已确认任务关联：'+'、'.join(v[0][:8] for v in contexts))
        if len(assignees)!=1:
            result.update(status='conflict',basis=basis+['关联任务人员证据冲突，不预选'])
            return result
        allowed &= assignees
    if not allowed:
        result.update(status='conflict',basis=basis+['姓名、部门或关联任务证据冲突，不预选'])
    elif len(allowed)==1:
        chosen=next(iter(allowed))
        result.update(status='unique',selected_id=chosen,candidates=[p for p in candidates if p['id'] in allowed],
                      basis=basis+['候选唯一，规则预选；仍须领导确认'])
    else:
        result.update(status='ambiguous',basis=basis+['同名候选不唯一，请领导选择部门对应人员'])
    return result


def enrich(db, user, actions):
    """Attach person resolution to action copies and remove only a matched leading actor phrase."""
    result=[]
    for original in actions:
        item=dict(original)
        evidence='\n'.join(item.get('evidence') or [item.get('title','')])
        resolution=resolve(db,user,evidence)
        item['person_resolution']=resolution
        if resolution['matched_name']:
            item['assignee_mention']=resolution['matched_name']
            # Remove only a leading actor phrase; retain department words in the
            # task object, e.g. "核对采购部清单".
            name=re.escape(resolution['matched_name'])
            prefixes='|'.join(re.escape(v) for v in sorted({d for p in resolution['candidates'] for d in department_names(p)},key=lambda x:(-len(x),x)))
            phrase=r'^(?:(?:'+prefixes+r')(?:的)?)?'+name if prefixes else r'^'+name
            title=re.sub(phrase,'',item['title'],count=1).strip(' ，,。')
            if item.get('due_text'):
                title=re.sub(r'^在(?=完成|检查|核对|汇报|确认|提交)','',title)
            if title:item['title']=title
        result.append(item)
    return result


def validate_selection(db,user,action,assignee_id,selected_task=None):
    """Revalidate evidence against the chosen assignee and return the confirmation basis."""
    from app.demo_mvp import fail
    evidence='\n'.join(action.get('evidence') or [action.get('title','')])
    result=resolve(db,user,evidence,selected_task)
    # A previously matched name disappearing requires a fresh review, not silent rebinding.
    old=action.get('person_resolution',{})
    if old.get('matched_name') and not result.get('matched_name'):
        fail('PERSON_DIRECTORY_CHANGED_REVIEW')
    if result['status']=='conflict':
        fail(result.get('code','PERSON_EVIDENCE_CONFLICT'),403 if result.get('code') else 422)
    candidates={v['id'] for v in result['candidates']}
    if candidates and assignee_id not in candidates:
        fail('PERSON_SELECTION_CONFLICT')
    if result['status']=='unique' and assignee_id!=result['selected_id']:
        fail('PERSON_SELECTION_CONFLICT')
    return {'assignee_id':assignee_id,'method':'leader_confirmed_rule_suggestion' if result['status']=='unique' else 'leader_explicit_selection',
            'basis':result['basis'],'provider':'local_rules_directory'}


def validate_task_reference(db,user,action,selected_task):
    """An explicit stable original-task ID cannot be silently redirected."""
    from app.demo_mvp import fail
    evidence='\n'.join(action.get('evidence') or [action.get('title','')])
    references=[]
    for row in db.scalars(select(Record).where(Record.organization_id==auth.ORG,Record.kind=='task')):
        value=unpack(row)
        if row.id in evidence:
            if value.get('created_by',{}).get('id')!=user['id']:fail('TASK_REFERENCE_NOT_AUTHORIZED',404)
            references.append(row.id)
    if references:
        if selected_task is None:
            fail('TASK_SELECTION_REQUIRED')
        if selected_task.id not in references:
            fail('TASK_SELECTION_CONFLICT')
