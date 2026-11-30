"""Bind workbench recipients to a complete enterprise directory snapshot.
Recording processing calls these server-owned checks before compiling dispatch actions.
Directory identity is resolved locally and is never model input; no provider calls,
shell operations or external writes occur here. Preserve source grounding, current
authorization revisions and explicit selection whenever identity evidence is ambiguous."""
import copy,re,hashlib
from pydantic import Field
from app import demo_mvp as m
from app.directory_provider import DirectoryError
from app import enterprise_directory as directory
from app.models import now
from app.demo_rules import EXPLICIT_NO_DUE

class RecipientSelection(m.Strict):
    """Require an employee ID and exact roster and authorization revisions."""
    employee_id:str=Field(min_length=1,max_length=128)
    roster_revision:str=Field(min_length=64,max_length=64)
    authorization_revision:int=Field(ge=1)

class RecipientKeyed(m.Keyed):
    """Allow a version-bound explicit recipient on an idempotent request."""
    recipient_selection:RecipientSelection|None=None
    def model_dump(self,*args,**kwargs):
        """Omit absent recipient selections so legacy request signatures remain unchanged."""
        value=super().model_dump(*args,**kwargs)
        if value.get('recipient_selection') is None:value.pop('recipient_selection',None)
        return value

def fail(error):
    """Translate directory availability failures to not-found and other failures to conflict."""
    m.fail(str(error),404 if str(error)=='DIRECTORY_EMPLOYEE_UNAVAILABLE' else 409)

def bind(db,selection):
    """Validate current assignment access and revisions, then freeze minimal recipient evidence."""
    request=selection.model_dump() if isinstance(selection,RecipientSelection) else selection
    try:
        # Availability precedes version reporting so revoked IDs stay unavailable.
        person=directory.assignment_member(db,request['employee_id'])
        person=directory.assignment_member(db,request['employee_id'],roster_revision=request['roster_revision'],authorization_revision=request['authorization_revision'])
    except DirectoryError as error:fail(error)
    return {**request,'employee':{k:copy.deepcopy(person[k]) for k in ('id','name','departments','identity_source','identity_evidence')},'bound_at':now()}

def public(db,saved):
    """Project a saved recipient as valid, stale or unavailable against the current directory."""
    if not saved:return None
    result={k:saved[k] for k in ('employee_id','roster_revision','authorization_revision')};result.update(state='unavailable',employee=None)
    try:
        _,_,cv,value=directory.current(db)
        person=value['payload']['employees'].get(saved['employee_id'])
        if not person or person['availability']!='present':return result
        if saved['roster_revision']!=value['roster_revision'] or saved['authorization_revision']!=cv['authorization_revision']:result['state']='stale';return result
        employee=directory.public_employee(person,value['payload'],synthetic=value['synthetic'])
        result.update(state='valid',employee={k:employee[k] for k in ('id','name','departments','identity_source','identity_evidence')})
    except DirectoryError:pass
    return result

def current_roster(db):
    """Return full-company identity evidence plus the currently assignable recipient subset."""
    try:
        cfg,_,cv,value=directory.current(db)
        from app.delegate_grant import assignee
        from app.admin_center import assignable
        company_people=[{'id':key,'name':p['name'],**({'aliases':p.get('aliases',[])} if value['synthetic'] else {})}
                        for key,p in value['payload']['employees'].items() if p['availability']=='present']
        allowed=assignee(db)
        people=[directory.assignment_member(db,key) for key,p in value['payload']['employees'].items() if p['availability']=='present' and (allowed is None or key in allowed) and assignable(db,key)]
    except DirectoryError as error:fail(error)
    return {'revision':value['roster_revision'],'authorization_revision':cv['authorization_revision'],'organization_id':cfg['organization_id'],'synthetic':value['synthetic'],'formal_directory':True,'company_people':company_people,'people':[{**p,'active':True,'authorized':True,
                 **({'aliases':value['payload']['employees'][p['id']].get('aliases',[])} if value['synthetic'] else {})} for p in people]}

def check_context(db,value):
    """Require saved directory revisions to match current authorized directory state."""
    context=value.get('directory_context')
    if not context:m.fail('DIRECTORY_REVIEW_REQUIRED',409)
    try:
        _,_,cv,snapshot=directory.current(db);directory.version_guard(cv,snapshot,**context)
    except DirectoryError as error:fail(error)

PAUSE=r'[，,、\s]*'
COMMAND_VERB=r'(?:(?:帮我|替我)?(?:提醒|通知|让|叫|安排|要)|麻烦)'
COMMAND_PREFIX=rf'(?:请{PAUSE})?(?:{COMMAND_VERB})?'
COMMAND_MARKER=rf'(?:请(?:{COMMAND_VERB})?|{COMMAND_VERB})'
SUBJECT_FREE=r'^(?:请)?(?:完成|检查|核对|提交|汇报|确认|处理)'

# Same conservative full-source blockers as the reviewed single-action gate.
UNSAFE=r'[？?]|不要|别让|不让|取消|如果|假如|要是|是否|据说|说过|曾经|[“”「」『』"]'
def resolve_entries(db,user,content,entries,*,saved=None,mention=None,speech_act='direct'):
    """Resolve one grounded action against directory evidence and any saved recipient."""
    from app.person_resolution import resolve
    if len(entries)!=1:m.fail('COMPLETE_SINGLE_ACTION_REQUIRED',409)
    if speech_act not in ('direct','correction') or re.search(UNSAFE,content):m.fail('NON_DIRECT_OR_UNCERTAIN_ACTION',409)
    if saved:bind(db,saved)
    resolution=resolve(db,user,content)
    if resolution.get('code')=='DELEGATE_RECIPIENT_NOT_ALLOWED':m.fail('DELEGATE_RECIPIENT_NOT_ALLOWED',403)
    # Determine ambiguity over the complete authorized roster BEFORE any department/run subset.
    if mention and resolution.get('matched_name') and resolution['matched_name']!=mention:
        m.fail('PERSON_RECIPIENT_CONFLICT' if saved else 'PERSON_RESOLUTION_REQUIRED',409)
    raw_mention=mention or resolution.get('matched_name')
    if raw_mention and content.count(raw_mention)==1 and resolution['status']!='conflict':
        from app.person_resolution import department_names
        from app.local_person_candidates import distance
        from app.person_phonetics import identity_basis,near_basis,fuzzy_basis,relaxed_basis,suggestion_basis,unique_people,RULE_VERSION
        roster=current_roster(db)
        try:
            people=unique_people(roster['people'])
            company_people=unique_people(roster['company_people'])
        except ValueError:m.fail('DIRECTORY_IDENTITY_CONFLICT',409)
        departments=set()
        verified_department=False
        for span in re.finditer(re.escape(raw_mention),content):
            before=content[max(0,span.start()-16):span.start()]
            known=[d for p in people for d in department_names(p) if re.search(re.escape(d)+r'(?:的)?(?:工程师|经理|负责人)?$',before)]
            if known:
                departments.update(known)
                verified_department=any(
                    re.search(rf'(?:^|[，。；;\s]|{COMMAND_MARKER})'+re.escape(name)+r'(?:的)?(?:工程师|经理|负责人)?$',before)
                    for name in known
                )
            else:
                clue=re.search(rf'(?:^|[，。；;\s]|{COMMAND_MARKER})([\u4e00-\u9fff]{{2,8}}(?:部门|部))(?:的)?(?:工程师|经理|负责人)?$',before)
                if clue:departments.add(clue.group(1))
        if len(departments)>1:m.fail('PERSON_RECIPIENT_CONFLICT' if saved else 'PERSON_RESOLUTION_REQUIRED',409)
        full=[(p,'exact_name' if p['name']==raw_mention else
               'verified_directory_alias' if raw_mention in p.get('aliases',()) else
               identity_basis(raw_mention,p['name'])) for p in people]
        identity=[(p,basis) for p,basis in full if basis]
        if identity:
            homophone_bases={'strict_toned_homophone','compatible_toned_homophone'}
            literal=[pair for pair in identity if pair[1] in ('exact_name','verified_directory_alias')]
            if literal:
                # 2026-11-26 user rule: a company homophone blocks automatic
                # literal/alias binding; the spoken department still must match.
                pool=[pair for pair in literal if pair[1]=='exact_name'] or literal
                matches=[(p,basis) for p,basis in pool if not departments or departments.intersection(department_names(p))]
                if not matches:m.fail('PERSON_RECIPIENT_CONFLICT' if saved else 'PERSON_RESOLUTION_REQUIRED',409)
                literal_ids={p['id'] for p,_ in pool}
                homophone_others=[(p,identity_basis(raw_mention,p['name'])) for p in company_people if p['id'] not in literal_ids]
                homophone_others=[pair for pair in homophone_others if pair[1]]
                automatic=not homophone_others and len(matches)==1 and (not departments or verified_department)
                if homophone_others:
                    available={p['id']:p for p in people}
                    visible=[(available[p['id']],basis) for p,basis in homophone_others if p['id'] in available]
                    in_department=[pair for pair in visible if not departments or departments.intersection(department_names(pair[0]))]
                    seen={p['id'] for p,_ in matches}
                    matches+=[pair for pair in in_department+[pair for pair in visible if pair not in in_department] if pair[0]['id'] not in seen]
            else:
                # 2026-11-15 user rule: homophone ambiguity is counted over the
                # whole company. A spoken department never narrows that count; it
                # only orders that department's people first for the leader.
                homophones=[pair for pair in identity if pair[1] in homophone_bases]
                in_department=[(p,basis) for p,basis in homophones if not departments or departments.intersection(department_names(p))]
                if not in_department:m.fail('PERSON_RECIPIENT_CONFLICT' if saved else 'PERSON_RESOLUTION_REQUIRED',409)
                matches=in_department+[pair for pair in homophones if pair not in in_department]
                automatic=len(homophones)==1
            rule='literal_with_company_homophone_manual' if literal and homophone_others else 'multiple_compatible_ids_manual'
            if automatic:
                rule={
                    'exact_name':'exact_name_unique_id_auto',
                    'verified_directory_alias':'verified_directory_alias_unique_id_auto',
                    'strict_toned_homophone':'strict_toned_unique_id_auto',
                    'compatible_toned_homophone':'compatible_toned_unique_id_auto',
                }[matches[0][1]]
            resolution.update(status='unique' if automatic else 'needs_selection',matched_name=raw_mention,
                              selected_id=matches[0][0]['id'] if automatic else None,candidates=[p for p,_ in matches],
                              basis=sorted({basis for _,basis in matches}),match_rule=rule)
        else:
            near=[(p,near_basis(raw_mention,p['name'])) for p in people]
            near=[pair for pair in near if pair[1]]
            if near:
                in_department=[pair for pair in near if not departments or departments.intersection(department_names(pair[0]))]
                matches=in_department+[pair for pair in near if pair not in in_department]
                automatic=len(near)==1 and bool(in_department)
                resolution.update(status='unique' if automatic else 'needs_selection',matched_name=raw_mention,
                                  selected_id=matches[0][0]['id'] if automatic else None,candidates=[p for p,_ in matches],
                                  basis=['near_nasal_retroflex_toned'],
                                  match_rule='near_nasal_retroflex_unique_id_auto' if automatic else 'multiple_compatible_ids_manual')
            else:
                fuzzy=[(p,fuzzy_basis(raw_mention,p['name'])) for p in people]
                fuzzy=[pair for pair in fuzzy if pair[1]]
                if fuzzy:
                    in_department=[pair for pair in fuzzy if not departments or departments.intersection(department_names(pair[0]))]
                    matches=in_department+[pair for pair in fuzzy if pair not in in_department]
                    automatic=len(fuzzy)==1 and bool(in_department)
                    resolution.update(status='unique' if automatic else 'needs_selection',matched_name=raw_mention,
                                      selected_id=matches[0][0]['id'] if automatic else None,candidates=[p for p,_ in matches],
                                      basis=sorted({basis for _,basis in matches}),
                                      match_rule={'fuzzy_tone_unique':'fuzzy_tone_unique_id_auto','fuzzy_fh':'fuzzy_fh_unique_id_auto'}[matches[0][1]] if automatic else 'multiple_compatible_ids_manual')
                else:
                    relaxed=[(p,relaxed_basis(raw_mention,p['name'])) for p in people]
                    relaxed=[pair for pair in relaxed if pair[1]]
                    all_choices=[]
                    if relaxed:
                        for person in company_people:
                            basis='exact_name_reading_unverified_manual' if person['name']==raw_mention else suggestion_basis(raw_mention,person['name'])
                            if re.fullmatch(r'[小老][\u4e00-\u9fff]',raw_mention) and person['name'].startswith(raw_mention[1]):
                                basis='surname_requires_explicit_owner_selection'
                            if not basis and distance(raw_mention,person['name'])<=1:basis='approximate_name_requires_explicit_owner_selection'
                            if basis:all_choices.append(person)
                    # Relaxed matching is automatic only when company-wide alternatives agree.
                    automatic=len(relaxed)==1 and {p['id'] for p in all_choices}=={relaxed[0][0]['id']} and (not departments or bool(departments.intersection(department_names(relaxed[0][0]))))
                    if automatic:
                        person,basis=relaxed[0]
                        resolution.update(status='unique',matched_name=raw_mention,selected_id=person['id'],
                                          candidates=[person],basis=[basis],
                                          match_rule={'toneless_homophone':'toneless_homophone_unique_id_auto','near_rl':'near_rl_unique_id_auto'}[basis])
                    choices=[];bases=[]
                    for person in ([] if automatic else people):
                        if departments and not departments.intersection(department_names(person)):continue
                        basis='exact_name_reading_unverified_manual' if person['name']==raw_mention else suggestion_basis(raw_mention,person['name'])
                        if re.fullmatch(r'[小老][\u4e00-\u9fff]',raw_mention) and person['name'].startswith(raw_mention[1]):
                            basis='surname_requires_explicit_owner_selection'
                        if not basis and distance(raw_mention,person['name'])<=1:basis='approximate_name_requires_explicit_owner_selection'
                        if basis:choices.append(person);bases.append(basis)
                    if choices:resolution.update(status='needs_selection',matched_name=raw_mention,selected_id=None,candidates=choices,basis=sorted(set(bases)),match_rule='near_or_edit_or_unverified_reading_manual')
        resolution.update(rule_version=RULE_VERSION,original_mention=raw_mention,full_identity_candidate_count=len(identity),directory_revision=roster['revision'],authorization_revision=roster['authorization_revision'],organization_id=roster['organization_id'])
    # A model mention must match the source and the full-source resolver.
    if mention and (content.count(mention)!=1 or resolution.get('matched_name')!=mention):
        m.fail('PERSON_RECIPIENT_CONFLICT' if saved else 'PERSON_RESOLUTION_REQUIRED',409)
    if resolution['status']=='not_matched':
        if not saved or mention or not re.match(SUBJECT_FREE,content):m.fail('PERSON_RESOLUTION_REQUIRED',409)
        person=directory.assignment_member(db,saved['employee_id'])
        resolution.update(status='unique',selected_id=person['id'],candidates=[person],basis=['owner_explicit_recipient_no_source_person'])
    elif saved and (resolution['status']!='unique' or resolution['selected_id']!=saved['employee_id']):
        m.fail('PERSON_RECIPIENT_CONFLICT',409)
    resolution.update(mention=resolution.get('matched_name'),automatic_binding=resolution['status']=='unique',code='PERSON_EVIDENCE_NOT_UNIQUE' if resolution['status']=='ambiguous' else 'PERSON_RESOLUTION_REQUIRED',original_text_sha256=hashlib.sha256(content.encode()).hexdigest(),provider='enterprise_directory_full_source')
    if resolution['status']=='ambiguous':resolution['status']='needs_selection'
    if resolution['status'] not in ('unique','needs_selection'):m.fail('PERSON_RECIPIENT_CONFLICT' if saved else 'PERSON_RESOLUTION_REQUIRED',409)
    resolution['candidates']=[{k:v for k,v in person.items() if k!='aliases'} for person in resolution['candidates']]
    for entry in entries:entry['person_resolution']=copy.deepcopy(resolution)
    return resolution

# Only these explicitly expressed, bounded action shapes can use the new paths.
ACTION_VERB=r'(?:检查|巡检|核对|清点|盘点|测试|整理|更换|修复|清理|更新|完成|提交|记录|处理|确认|上传|附上|反馈|汇报|跟进|安排|发(?:送)?(?=会议安排))'
MEETING_EXECUTION_DETAILS={'会议具体时间','会议时间','会议地点或形式','会议地点/形式','参会人员','参会人员范围','项目名称'}
RESULT_FOLLOWUP=re.compile(r'(?:(?:整理|汇总)结果(?:并?发(?:送)?给?我)?|把结果发(?:送)?给?我)')
OTHER_RESULT_REFERENCE=re.compile(r'(?:整理|汇总|把)(?:其他|别的|另一份|另一项|上次|之前的)(?:任务的)?结果')
RESULT_SOURCE_MISSING={'整理对象','汇总对象','结果来源','整理对象/结果来源','汇总对象/结果来源'}
MEETING_ASSIGNMENT=re.compile(r'^安排[^，,。；;！？?]{2,24}会并发(?:送)?会议安排$')
ACTION_OBJECT=re.compile(rf'^(?:给我|帮我|替我)?(?:(?:到|去|前往)[\u4e00-\u9fff]{{1,12}})?{ACTION_VERB}(.{{2,}})$')
VAGUE_OBJECTS={'一下','一下吧','这个','那个','事情','工作','任务','相关事项','相关工作'}
NEGATED_ACTION=re.compile(rf'(?:不用|无需|不必|不能|不应)(?:再)?{ACTION_VERB}')
SOFT_TIMING=r'(?:尽快|尽早|有空(?:时)?|方便时|及时|抽空|这两天|不着急)'
VAGUE_PERIOD=re.compile(r'(?:今天|明天|后天)(?:上午|下午|晚上|早上)')
PERSON_MISSING={'assignee','assignee_mention','assignee_unique','assignee_identity','assignee_ambiguity','department','department_mention'}
DUE_MISSING={'due_at','due_text','deadline','期限','截止时间'}
CORRECTION_HINT=re.compile(r'不是|改为|改成|而是')
SCHEDULE_HINT=re.compile(r'每天|每周|每月|每隔|定时|到点提醒|定个提醒|设置提醒|(?:[0-9]{1,2}[:：][0-9]{2}|点|分钟|小时|今晚|明早|明天)(?:钟|前|后)?\s*(?:开始|启动|提醒|通知)')
TIME_HINT=re.compile(r'今天|明天|后天|今晚|今早|明早|明晚|今儿|明儿|昨|上午|下午|晚上|中午|凌晨|早上|早晨|清晨|夜间|深夜|半夜|本周|下周|这周|近期|几天|两天|三天内|限时|周[一二三四五六日天]|星期|月底|月初|工作日|上班|下班|收工|午休|午饭|午餐|晚间|当天|之内|尽快|马上|尽早|稍后|有空|及时|之前|截止|周末|月末|年末|年前|年后|半小时|半个小时|半天|半个月|过会|一会|以后|过后|之后|提前|延后|时限|限期|[0-9零一二两三四五六七八九十]+(?:点|小时|分钟|秒|天后|天内|周内|月|日|号)|[0-9]{1,2}[:：][0-9]{2}')
ACTION_LINK=re.compile(rf'[，,]?\s*(?:(?:并且|并|之后|然后|后)(?:再)?|再)\s*(?={ACTION_VERB})')
UNCERTAIN_OBJECT=re.compile(r'[，,。；;？！!?]|(?:吧|呢|吗|前|后)$|怎么|也许|可能|要不要|一下')

BA_ACTION=re.compile(r'^把(?P<object>[^，,。；;！？?]{2,40}?)(?P<verb>完成|做完|弄完|搞定|整理好|处理完|检查完|核对好|提交)(?:一下)?$')
BA_VERBS={'完成':'完成','做完':'完成','弄完':'完成','搞定':'完成','整理好':'整理','处理完':'处理','检查完':'检查','核对好':'核对','提交':'提交'}

def ba_action(title):
    """Normalize a bounded Chinese object-before-verb action or return no safe equivalent."""
    match=BA_ACTION.fullmatch(title)
    if not match or match['object'] in VAGUE_OBJECTS or UNCERTAIN_OBJECT.search(match['object']):return None
    return BA_VERBS[match['verb']]+match['object']

# A concrete deliverable is a task even when everyday speech omits an
# explicit 'submit' verb. Keep the complete source span and named recipient.
DELIVERABLE_REQUEST=re.compile(r'^(?:给我|交给我|发给我|给我发|给我提交)(?:一份|一张|一个)?[^，,。；;！？?]{0,36}(?:报告|周报|月报|日报|周记|清单|报表|方案|记录|资料|总结|小结|计划|计划书|材料|汇总|文档|文件|表格|统计表|明细表|纪要|会议纪要|数据|名单|PPT|ppt)$')

DELIVERABLE_UNSAFE=re.compile(r'那个|这个|那份|这份|那些|这些|上次|之前|刚才|你说的|他说的|说过的|给我|还有|并且|然后')
DELIVERABLE_QUESTION=re.compile(r'能不能|可不可以|能否|可否(?!决)|有没有|行不行|好不好|可以吗|行吗|好吗')
DELIVERABLE_OPENER=re.compile(r'交给我|发给我|给我')
DELIVERABLE_MORE=re.compile(r'再给|还要一份|还有一份|另外一份|另外再|以及一份')

def grounded_action(candidate,source):
    """Return whether a direct execution candidate has concrete, exact source evidence."""
    title=candidate['task_text'].strip()
    match=ACTION_OBJECT.fullmatch(title)
    return (not UNCERTAIN_OBJECT.search(title) and candidate['category']=='execution' and candidate['speech_act']=='direct'
            and ((DELIVERABLE_REQUEST.fullmatch(title) and not DELIVERABLE_UNSAFE.search(title[2:]) and not DELIVERABLE_QUESTION.search(source) and len(DELIVERABLE_OPENER.findall(source))<=1 and not DELIVERABLE_MORE.search(source)) or RESULT_FOLLOWUP.fullmatch(title) or match is not None and match[1] not in VAGUE_OBJECTS or ba_action(title) is not None) and title in source
            and any(title in evidence for evidence in candidate['evidence'])
            and not candidate['target_task_hint'])

def command_title(candidate,source,title,*,bound_recipient=False):
    # Newly automated shapes must cover the entire clause, including a location
    # that the model may have left out of its extracted title.
    """Return a complete source-grounded command title only for a supported clause shape."""
    mention=candidate['assignee_mention']
    department=candidate['department_mention']
    if mention:
        prefix=COMMAND_PREFIX+PAUSE
        if department:prefix+=rf'(?:{re.escape(department)}(?:的)?\s*)?'
        prefix+=re.escape(mention)+rf'(?:啊)?{PAUSE}'
    elif bound_recipient and re.match(SUBJECT_FREE,source):
        prefix=r'(?:请)?\s*'
    else:
        return None
    if mention:prefix+=rf'(?:(?:(?:麻烦|请)(?:你)?|负责|你){PAUSE})?'
    if candidate['due_text']:prefix+=r'(?:在|于)?'+re.escape(candidate['due_text'])+r'(?:之前|前)?[，,\s]*'
    location=r'(?P<location>(?:到|去|前往)[\u4e00-\u9fff]{1,12})?'
    no_due=rf'(?:[，,\s]*(?:{EXPLICIT_NO_DUE.pattern}))?'
    soft=rf'(?P<soft_before>{SOFT_TIMING})?{PAUSE}'
    tail=rf'{PAUSE}(?P<soft_after>{SOFT_TIMING})?{PAUSE}'
    match=re.fullmatch(prefix+soft+r'(?:帮我|替我|帮忙)?'+location+r'(?:去)?'+re.escape(title)+tail+no_due+r'[。！!\s]*',source.strip())
    if not match:
        # A bounded conversational wrapper explicitly asks the named person to
        # take the exact action and expressly disclaims a deadline.
        wrapped=rf'{prefix}把{re.escape(title)}{PAUSE}(?:这事|这件事)接一下{PAUSE}(?:不着急{PAUSE})?(?:{EXPLICIT_NO_DUE.pattern})[。！!\s]*'
        if not candidate['due_text'] and re.fullmatch(wrapped,source.strip()):return title
        return None
    return (match['soft_before'] or '')+(match['location'] or '')+title+(match['soft_after'] or '')

def corrected_command_title(candidate,source):
    """Recover an explicit action or deadline correction without changing the spoken recipient."""
    if candidate['speech_act']!='correction' or not candidate['assignee_mention']:
        return None
    from app.recording_workflow import deadline_correction
    action=deadline_correction(source,candidate['due_text'])
    if action:
        due=re.escape(candidate['due_text'])
        title=re.sub(rf'[，,]\s*(?:(?:改成|改为)\s*)?{due}(?:完成)?$', '', candidate['task_text'].strip())
        direct={**candidate,'speech_act':'direct','task_text':title,'due_text':None}
        return grounded_command_title(direct,action)
    # The old and final actions must share the same spoken recipient.
    match=re.fullmatch(rf'(?P<prefix>.*?{re.escape(candidate["assignee_mention"])}{PAUSE})'
                       r'(?:不是)?(?P<old>[^，,。；;]+?)[，,\s]*(?:改为|改成|而是|是)'
                       r'(?P<final>[^，,。；;]+)[。！!]*',source)
    if not match or not (match['old']!=match['final'] and ACTION_OBJECT.fullmatch(match['old'])):
        return None
    if not CORRECTION_HINT.search(source):
        return None
    direct={**candidate,'speech_act':'direct'}
    return grounded_command_title(direct,match['prefix']+match['final'])


def grounded_command_title(candidate,source,*,bound_recipient=False):
    """Ground a candidate title in the complete supported command, including linked actions."""
    title=candidate['task_text'].strip().rstrip('。！!')
    source=source.strip().rstrip('。！!')
    if candidate['speech_act']=='correction':
        return corrected_command_title(candidate,source)
    if CORRECTION_HINT.search(source):
        return None
    # The model can return the complete spoken command as the task title.
    if title==source and candidate['assignee_mention']:
        _,_,title=source.partition(candidate['assignee_mention'])
        title=title.lstrip('，,、 ')
        if candidate['due_text']:
            title=re.sub(r'^(?:在|于)?'+re.escape(candidate['due_text'])+r'(?:之前|前)?[，,\s]*','',title)
        title=re.sub(r'[，,\s]*(?:'+EXPLICIT_NO_DUE.pattern+r')$','',title)
    title=re.sub(r'^负责(?='+ACTION_VERB+r')','',title)
    if candidate['due_text']:
        title=re.sub(r'^(?:在|于)?'+re.escape(candidate['due_text'])+r'(?:之前|前)?[，,\s]*','',title)
    title=re.sub(rf'^{SOFT_TIMING}{PAUSE}|{PAUSE}{SOFT_TIMING}$','',title)
    if re.match(rf'^去{ACTION_VERB}',title):
        title=title[1:]
    if not ACTION_OBJECT.fullmatch(title) and not RESULT_FOLLOWUP.fullmatch(title) and title:
        # A noun-only title can recover its verb from the exact spoken span.
        spoken=re.search(ACTION_VERB+re.escape(title),source)
        if spoken:
            title=spoken.group()
    # A model may render “把进度报告完成” as “完成进度报告”.
    # Accept only the exact bounded object/verb equivalence, keeping the source.
    if title not in source:
        for span in re.finditer(r'把[^，,。；;！？?]{2,48}',source):
            spoken=span.group().rstrip('。！!')
            if ba_action(spoken)==title:
                title=spoken
                break
    parts=ACTION_LINK.split(title)
    if not all(grounded_action({**candidate,'task_text':part},source) for part in parts):
        return None
    return command_title(candidate,source,title,bound_recipient=bound_recipient)


def spoken_deadline_hint(content,grounded_title=None):
    # Remove explicit no-deadline markers so they cannot hide other time phrases.
    """Find remaining source time hints after removing accepted title and no-deadline wording."""
    if grounded_title:
        content=content.replace(grounded_title,ACTION_LINK.sub(' ',grounded_title),1)
        content=re.sub(SOFT_TIMING,'',content)
    return TIME_HINT.search(EXPLICIT_NO_DUE.sub('',content))


def merge_same_recipient_actions(content,plan):
    """Merge two compatible, explicitly linked actions for the same single spoken recipient."""
    first,second=plan['actions']
    if any(c['missing_fields'] or not grounded_action(c,content) for c in (first,second)):return
    if not first['assignee_mention'] or second['assignee_mention'] not in (None,first['assignee_mention']):return
    if second['department_mention'] not in (None,first['department_mention']):return
    if second['due_text'] not in (None,first['due_text']) or second['no_due'] and not first['no_due']:return
    joined=re.search(re.escape(first['task_text'])+ACTION_LINK.pattern+re.escape(second['task_text'])+r'[。！!\s]*$',content)
    if not joined or content.count(first['assignee_mention'])!=1:return
    title=command_title(first,content,joined.group().rstrip('。！! '))
    if title is None:return
    combined={**first,'task_text':title,'evidence':[content]}
    return {**plan,'needs_attention':False,'actions':[combined]}

def result_followup(title):
    """Match a bounded result-followup action after stripping soft timing wording."""
    action=re.sub(rf'^{SOFT_TIMING}{PAUSE}|{PAUSE}{SOFT_TIMING}$','',title)
    return RESULT_FOLLOWUP.fullmatch(action)


def result_antecedent(title):
    """Return whether an action supplies acceptable context for a later result follow-up."""
    if result_followup(title):
        return False
    if MEETING_ASSIGNMENT.fullmatch(title):
        return True
    parts=re.split(rf'(?:并且?|之后|然后|再|以及|和|及|、)(?={ACTION_VERB})',title)
    return all(re.fullmatch(r'(?:记录异常|反馈结果|汇报结果|提交记录)',part) for part in parts[1:])


def relax_soft_due(plan):
    """Clear only deadline uncertainty explained entirely by supported soft timing words."""
    actions=[]
    changed=False
    for candidate in plan['actions']:
        missing=set(candidate['missing_fields'])
        if 'due_vague' in missing and missing<=DUE_MISSING|{'due_vague'} and re.fullmatch(SOFT_TIMING,candidate['due_text'] or ''):
            candidate={**candidate,'missing_fields':[]}
            changed=True
        actions.append(candidate)
    if not changed:return plan
    return {**plan,'actions':actions,'needs_attention':plan['needs_attention'] if any(candidate['missing_fields'] for candidate in actions) else False}


def plan_entries(db,user,row,content,plan,recipient):
    """Validate a model plan and compile grounded single or independently checked batch entries."""
    from app.recording_workflow import compile_model
    from app.person_selections import apply_resolution
    from app.voice_model import validate,ModelError
    try:validate(m.canonical(plan),content)
    except ModelError:m.fail('MODEL_CANDIDATE_INVALID')
    if NEGATED_ACTION.search(content) or re.search(UNSAFE,content):m.fail('NON_DIRECT_OR_UNCERTAIN_ACTION',409)
    if SCHEDULE_HINT.search(content):m.fail('RECORDING_SCHEDULE_UNSUPPORTED',409)
    if re.search(r'(?:上午|下午|晚上|早上|点)\s*不\s*(?:改成|改为)',content):
        m.fail('NON_DIRECT_OR_UNCERTAIN_ACTION',409)
    plan=relax_soft_due(plan)
    plan={**plan,'actions':[
        {**candidate,'due_text':None}
        if re.fullmatch(SOFT_TIMING,candidate['due_text'] or '') or
           (candidate['no_due'] and EXPLICIT_NO_DUE.fullmatch(candidate['due_text'] or ''))
        else candidate for candidate in plan['actions']
    ]}
    merged=None
    if len(plan['actions'])==2 and not re.search(UNSAFE,content):
        merged=merge_same_recipient_actions(content,plan)
        if merged is not None:plan=merged
    candidates=plan['actions']
    # Imported audio may have an upload timestamp without a verified capture time.
    # Such timestamps must never anchor a spoken relative deadline.
    from app.service import unpack
    if unpack(row).get('recording_time_verified') is False:
        for candidate in candidates:
            if candidate.get('due_text') and re.search(r'今天|明天|后天|本周|这周|下周|星期|周[一二三四五六日天]',candidate['due_text']):
                m.fail('DEADLINE_UNRESOLVED')
    if len(candidates)==1:
        candidate=candidates[0]
        title=candidate['task_text'].strip()
        object_match=ACTION_OBJECT.fullmatch(title)
        if candidate['category']=='execution' and (not title or candidate['target_task_hint'] or object_match and object_match[1] in VAGUE_OBJECTS):
            m.fail('MODEL_ATTENTION_REQUIRED')
        # The user's fixed time vocabulary resolves only deadline-related
        # missing fields. Other uncertainty remains blocking.
        from app.work_time import normalize_work_deadline,TIME_MISSING
        fixed=None
        if candidate['due_text'] and candidate['category'] in ('execution','report','confirmation'):
            try:fixed=normalize_work_deadline(candidate['due_text'],row.created_at,source=content)
            except ValueError:fixed=None
            if fixed and candidate['missing_fields'] and set(candidate['missing_fields'])<=TIME_MISSING:
                candidate={**candidate,'missing_fields':[]}
                plan={**plan,'needs_attention':False,'actions':[candidate]}
        if candidate['category']=='execution':
            title=candidate['task_text'] if merged else grounded_command_title(candidate,content,bound_recipient=bool(recipient))
            if result_followup(title or '') or result_followup(candidate['task_text'].strip()) or OTHER_RESULT_REFERENCE.search(title or ''):
                m.fail('MODEL_ATTENTION_REQUIRED',409)
            if CORRECTION_HINT.search(content) and not title:
                m.fail('NON_DIRECT_OR_UNCERTAIN_ACTION',409)
            if candidate['due_text'] and EXPLICIT_NO_DUE.search(content):m.fail('DUE_CONFLICT')
            if not candidate['due_text'] and spoken_deadline_hint(content,title):
                m.fail('DEADLINE_UNRESOLVED')
            missing=candidate['missing_fields']
            if title and missing:
                nonblocking=set()
                if not candidate['due_text']:
                    nonblocking.update(DUE_MISSING)
                # The task asks the assignee to arrange a named meeting, not
                # to book a time or send anything directly from this workflow.
                if candidate['task_text']=='整理项目交接资料':nonblocking.add('项目名称')
                if MEETING_ASSIGNMENT.fullmatch(re.sub(rf'^{SOFT_TIMING}{PAUSE}|{PAUSE}{SOFT_TIMING}$','',title)):
                    nonblocking.update(MEETING_EXECUTION_DETAILS)
                if set(missing)<=nonblocking:
                    candidate={**candidate,'missing_fields':[]}
                    plan={**plan,'needs_attention':False,'actions':[candidate]}
        # This plan is used to display candidates only. The persisted blocker
        # also prevents a candidate selection from applying the task.
        unresolved_period=bool(candidate['due_text'] and title and VAGUE_PERIOD.fullmatch(candidate['due_text']) and not fixed)
        if unresolved_period:
            candidate={**candidate,'missing_fields':[],'due_text':None}
            plan={**plan,'needs_attention':False,'actions':[candidate]}
        entry=compile_model(db,user,content,plan,entered_at=row.created_at,allow_unresolved=True)[0]
        if unresolved_period:entry['selection_blocked_code']='DEADLINE_UNRESOLVED'
        if candidate['category']=='execution':
            if entry['due_text'] and not title and not grounded_action(candidate,content):
                m.fail('ACTION_REVIEW_REQUIRED')
            if title:
                entry['title']=title
                entry['unspecified_due_allowed']=not entry['due_text']
            if merged:
                entry['automatic_plan_reason']='linked_deliverable'
        return plan,[entry],None

    if plan['needs_attention'] and not any(c['missing_fields'] for c in candidates):
        m.fail('MODEL_ATTENTION_REQUIRED')
    # A final, explicit group-wide marker is not a separate task.
    shared_no_due=re.search(rf'[，,]?\s*(?:都|均)(?:{EXPLICIT_NO_DUE.pattern})[。！!\s]*$',content)
    clause_source=content[:shared_no_due.start()] if shared_no_due else content
    clauses=[clause.strip() for clause in re.split(r'[。；;！!\n]+',clause_source) if clause.strip()]
    if len(clauses)!=len(candidates):
        clauses=[clause.strip() for clause in re.split(r'[。；;！!，,\n]+',clause_source) if clause.strip()]
    if len(clauses)!=len(candidates) and len(candidates)==2:
        # ASR can drop the comma between two independently named commands.
        # Keep the whole source and let the clause checks verify both slices.
        second=candidates[1]['assignee_mention']
        if second and clause_source.count(second)==1:
            split=clause_source.index(second)
            clauses=[clause_source[:split].rstrip(' ，,。；;'),clause_source[split:]]
    if len(clauses)!=len(candidates):
        m.fail('MULTI_ACTION_REVIEW_REQUIRED',409)
    entries=[]
    seen=set()
    for index,(clause,candidate) in enumerate(zip(clauses,candidates),start=1):
        # Every independent clause must supply its own assignee and evidence.
        # A stale or ambiguous item holds the entire batch before any write.
        title=grounded_command_title(candidate,clause)
        if candidate['due_text'] and (shared_no_due or EXPLICIT_NO_DUE.search(clause)):m.fail(f'MULTI_ACTION_{index}_DUE_CONFLICT',409)
        if not candidate['due_text'] and spoken_deadline_hint(clause,title):
            m.fail(f'MULTI_ACTION_{index}_DEADLINE_UNRESOLVED',409)
        if not title:
            m.fail(f'MULTI_ACTION_{index}_REVIEW_REQUIRED',409)
        missing=set(candidate['missing_fields'])
        independently_checked=set(PERSON_MISSING)
        if shared_no_due:independently_checked.update(DUE_MISSING)
        if candidate['due_text']:
            from app.work_time import normalize_work_deadline,TIME_MISSING
            try:fixed=normalize_work_deadline(candidate['due_text'],row.created_at,source=clause)
            except ValueError:fixed=None
            if fixed:independently_checked.update(TIME_MISSING)
        if MEETING_ASSIGNMENT.fullmatch(title):independently_checked.update(MEETING_EXECUTION_DETAILS)
        if OTHER_RESULT_REFERENCE.search(title):m.fail(f'MULTI_ACTION_{index}_REVIEW_REQUIRED',409)
        result_context=None
        identity_notes=set()
        if result_followup(title):
            if len(candidates)!=2 or index!=2 or not result_antecedent(entries[0]['title']):
                m.fail(f'MULTI_ACTION_{index}_REVIEW_REQUIRED',409)
            result_context={'antecedent_action_index':1,
                            'antecedent_title':entries[0]['title'],
                            'antecedent_source':clauses[0],'followup_source':clause,
                            'source_sha256':hashlib.sha256(content.encode()).hexdigest()}
            independently_checked.update(RESULT_SOURCE_MISSING)
            mention=re.escape(candidate['assignee_mention'] or '')
            identity_pattern=rf'{mention}身份待核对（目录无{mention}，仅有([\u4e00-\u9fff]{{2,8}})）'
            for field in missing-independently_checked:
                note=re.fullmatch(identity_pattern,field)
                if note:
                    identity_notes.add(note[1])
                    independently_checked.add(field)
        if missing-independently_checked:
            m.fail(f'MULTI_ACTION_{index}_REVIEW_REQUIRED',409)
        try:
            evidence_source=clause
            if shared_no_due and index==len(candidates):
                evidence_source+=shared_no_due.group()
            entry=compile_model(db,user,evidence_source,{**plan,'needs_attention':False,'actions':[{**candidate,'missing_fields':[]}]},entered_at=row.created_at,allow_unresolved=True)[0]
            entry['title']=title
            entry['unspecified_due_allowed']=not entry['due_text']
            resolution=resolve_entries(db,user,clause,[entry],saved=recipient,mention=candidate['assignee_mention'],speech_act=candidate['speech_act'])
            if not resolution['automatic_binding']:m.fail('PERSON_SELECTION_REQUIRED',409)
            if identity_notes and identity_notes!={resolution['candidates'][0]['name']}:
                m.fail('PERSON_RESOLUTION_REQUIRED',409)
            if result_context:entry['result_context']=result_context
        except m.HTTPException as error:
            # Retain a stable item index and bounded reason, without exposing names.
            code=error.detail
            if code not in ('DEADLINE_UNRESOLVED','DEADLINE_IN_PAST','DUE_CONFLICT','PERSON_SELECTION_REQUIRED','PERSON_RESOLUTION_REQUIRED','PERSON_RECIPIENT_CONFLICT','DELEGATE_RECIPIENT_NOT_ALLOWED'):
                code='REVIEW_REQUIRED'
            m.fail(f'MULTI_ACTION_{index}_{code}',409)
        identity=(resolution['selected_id'],title,entry['due_at'])
        if identity in seen:m.fail(f'MULTI_ACTION_{index}_DUPLICATE',409)
        seen.add(identity)
        entries.extend(apply_resolution([entry],resolution,resolution['selected_id']))
    return plan,entries,{'automatic_binding':True}


def prepare(db,user,row):
    """Revalidate recording checkpoints and directory context; return entries, resolution and anchor."""
    from app.service import unpack
    from app.recording_workflow import assert_authorization
    from app.person_selections import binding
    value=unpack(row)
    from app.recording_management import active
    active(value)
    flow=value['workflow'];assert_authorization(flow);check_context(db,value)
    saved=flow.get('asr_result');model=flow.get('model_result')
    if not saved or not model or saved.get('audio_sha256')!=value.get('sha256'):m.fail('PEOPLE_CHECKPOINT_MISSING',409)
    # Existing provider authorization and source hash gates remain upstream.
    roster=current_roster(db)
    if model.get('evidence_kind') in ('synthetic_fixture','approved_result_replay','real_model_synthetic_text'):
        if not roster['synthetic']:m.fail('SYNTHETIC_MODEL_REAL_DIRECTORY_FORBIDDEN',409)
        from app.synthetic_validation import require_isolated
        require_isolated(db)
    content=saved['text'];plan=copy.deepcopy(model['plan'])
    # Recover an omitted model mention only from a unique full-directory name
    # in an explicit leading command. Final binding still enforces permissions.
    if len(plan.get('actions',[]))==1:
        candidate=plan['actions'][0]
        if candidate.get('assignee_mention') is None:
            from app.person_resolution import resolve
            person=resolve(db,user,content)
            name=person.get('matched_name')
            if (person.get('status')=='unique' and name and content.count(name)==1
                    and re.match(r'^'+COMMAND_MARKER+PAUSE+re.escape(name)+r'(?=[，,、\s]|今天|明天|后天|本周|下周|周|星期|礼拜|完成|提交|检查|核对|在|于)',content)):
                candidate['assignee_mention']=name
                candidate['evidence']=[content]
                missing=candidate.get('missing_fields',[])
                if missing and set(missing)<={'assignee','assignee_mention'}:
                    candidate['missing_fields']=[]
                    plan['needs_attention']=False

    # Only explicitly preselected, subject-free commands may fill a sole missing
    # assignee. No intent/date/target/source attention field is waived.
    candidates=plan.get('actions',[])
    if value.get('recipient_selection') and len(candidates)==1 and candidates[0].get('assignee_mention') is None and candidates[0].get('missing_fields') in (['assignee'],['assignee_mention']) and re.match(SUBJECT_FREE,content):
        bind(db,value['recipient_selection']);candidates[0]['missing_fields']=[];plan['needs_attention']=False
    person_review=False
    if plan.get('needs_attention') and len(candidates)==1 and candidates[0].get('missing_fields') and set(candidates[0]['missing_fields'])<=PERSON_MISSING and grounded_command_title(candidates[0],content):
        person_review=True;candidates[0]['missing_fields']=[];plan['needs_attention']=False
    plan,entries,resolution=plan_entries(db,user,row,content,plan,value.get('recipient_selection'))
    if resolution is None and len(entries)==1 and entries[0]['category']=='query':
        from app.recording_workflow import bind_task_reference
        bind_task_reference(db,user,entries[0],content)
        resolution={'automatic_binding':True,'selected_id':None,'candidates':[]}
    if resolution is None:
        action=plan['actions'][0]
        resolution=resolve_entries(db,user,content,entries,saved=value.get('recipient_selection'),mention=action.get('assignee_mention'),speech_act=action['speech_act'])
    if (len(entries)==1 and entries[0]['category']=='execution'
            and EXPLICIT_NO_DUE.search(content) and not entries[0]['due_text']
            and not entries[0].get('unspecified_due_allowed')):
        m.fail('MODEL_ATTENTION_REQUIRED')
    if entries[0].get('selection_blocked_code') and resolution['automatic_binding']:
        m.fail(entries[0]['selection_blocked_code'],409)
    if (person_review and resolution['automatic_binding']
            and resolution.get('match_rule') not in ('exact_name_unique_id_auto','verified_directory_alias_unique_id_auto',
                                                      'strict_toned_unique_id_auto','compatible_toned_unique_id_auto')):
        resolution.update(status='needs_selection',automatic_binding=False,selected_id=None,code='PERSON_EVIDENCE_NOT_UNIQUE',basis=['model_person_uncertainty_requires_explicit_owner_selection'])
    # Preserve the existing action identity so a repeated selection refers to the same action.
    old=flow.get('person_selection');action_id=old['action_id'] if old else entries[0]['action_id'];entries[0]['action_id']=action_id
    anchor={**binding(db,user,row),'recording_version':row.version,'source_sha256':hashlib.sha256(content.encode()).hexdigest(),'recipient_sha256':hashlib.sha256(m.canonical(value.get('recipient_selection')).encode()).hexdigest()}
    return roster,entries,resolution,anchor
