"""Local fixture pipeline, durable execution and safe real-input projections.
API and pipeline modules share record helpers, task materialization and execution views here.
Fixture parsing never counts as real model evidence; keep source and organization boundaries.
Persist send boundaries and leave uncertain executions unknown until reconciliation."""
import json,re
from datetime import datetime,timedelta,timezone
from zoneinfo import ZoneInfo
from sqlalchemy import select,update
from app.config import settings
from app.models import Record,Execution,Session,uid,now
ORG='demo-org'
MEMBERS={'leader':'林总','employee':'小明','employee2':'小王','outsider':'访客'}
def dump(v):
    """Serialize a value as JSON while retaining Unicode characters."""
    return json.dumps(v,ensure_ascii=False)
def unpack(r):
    """Decode a record's JSON data into its stored value."""
    return json.loads(r.data)
def record(db,kind,data,dedup=None,org=ORG):
    """Add and flush an organization-scoped record without committing the caller's transaction."""
    r=Record(organization_id=org,kind=kind,data=dump(data),dedup=dedup); db.add(r); db.flush(); return r

def due(text,at):
    """Resolve the supported fixture deadline phrases from a trusted timezone-aware input time."""
    if not at: raise ValueError('缺少可信录入时间，请补充明确日期时间')
    d=datetime.fromisoformat(at)
    if d.tzinfo is None: raise ValueError('录入时间必须包含时区')
    d=d.astimezone(ZoneInfo('Asia/Shanghai'))
    if '后天' in text or '下周' in text or '月底' in text: raise ValueError('暂不支持该时间表达，请提供明确日期时间')
    if '今天' not in text and '明天' not in text: raise ValueError('请补充明确日期')
    if '明天' in text: d+=timedelta(days=1)
    if '下班前' in text: hour,minute=settings.closing_hour,0
    elif '上午十点' in text or '上午10点' in text: hour,minute=10,0
    else: raise ValueError('请补充明确截止时刻，支持下班前或上午十点')
    result=d.replace(hour=hour,minute=minute,second=0,microsecond=0)
    if result<datetime.fromisoformat(at): raise ValueError('截止时间早于录入时间，请确认')
    return result.isoformat()

def task_view(r):
    """Project record data with its identifier, version and creation timestamp."""
    v=unpack(r); return {'id':r.id,**v,'version':r.version,'created_at':r.created_at}

def fixture_actions(text):
    """Classify fixed local test phrases into fixture actions without real model evidence."""
    if any(x in text for x in ['不对','更正','改为','不是']): return [{'intent':'unknown','speech_act':'correction','task_text':text}]
    if any(x in text for x in ['不要','不用','别给']): return [{'intent':'no_action','speech_act':'negated','task_text':text}]
    if any(x in text for x in ['如果','审批通过','等批准']): return [{'intent':'conditional','speech_act':'conditional','task_text':text}]
    if any(x in text for x in ['他说','转述','会议里说','说让','小明说','小王说']): return [{'intent':'no_action','speech_act':'reported','task_text':text}]
    if '已经完成' in text or '已完成' in text: return [{'intent':'completion_statement','speech_act':'statement','task_text':text}]
    if not any(x in text for x in ['完成','负责','安排','派单','进度','进展','汇报','改成']): return [{'intent':'unknown','speech_act':'unknown','task_text':text}]
    names=[n for n in ['小明','小王','张伟'] if n in text]
    intent='query_progress' if ('进度如何' in text or '进展如何' in text) else 'request_report' if '汇报' in text else 'update_due' if '改成' in text else 'create_task'
    return [{'intent':intent,'speech_act':'direct','task_text':text,'mention':n} for n in (names or [None])]

def create_input(db,text,at,scenario=None):
    """Persist fixture actions, clarify unresolved fields and execute only ready local actions."""
    actions=[]; inp=record(db,'input',{})
    tasks=[r for r in db.scalars(select(Record).where(Record.organization_id==ORG,Record.kind=='task')) if unpack(r).get('source_kind')=='fixture']
    for index,a in enumerate(fixture_actions(text)):
        a.update(id=uid(),state='ready',message='',task_id=None)
        if a['speech_act']!='direct': a.update(state='succeeded',message='未执行派单：否定、条件、转述或完成陈述仅记录')
        else:
            mention=a.get('mention'); assignee={'小明':'employee','小王':'employee2'}.get(mention)
            if mention=='张伟': a.update(state='needs_clarification',message='存在同名成员，请选择',choices=[{'id':'zhang-a','label':'张伟 · 采购部'},{'id':'zhang-b','label':'张伟 · 工程部'}])
            elif not assignee and a['intent']=='create_task': a.update(state='needs_clarification',message='缺少负责人')
            else:
                candidates=[r for r in tasks if not unpack(r).get('parent_task_id') and (not assignee or unpack(r)['assignee']['id']==assignee) and (('报价' in text and '报价' in unpack(r)['title']) or ('合同' in text and '合同' in unpack(r)['title']))]
                if a['intent']!='create_task':
                    if len(candidates)!=1: a.update(state='needs_clarification',message='无法唯一关联原任务',choices=[{'id':r.id,'label':unpack(r)['title'],'assignee':unpack(r)['assignee'],'due_at':unpack(r).get('due_at'),'status':unpack(r).get('status')} for r in candidates])
                    else: a['target_id']=candidates[0].id
                if a['state']=='ready' and a['intent']!='query_progress':
                    try: a['due_at']=due(text,at)
                    except ValueError as e: a.update(state='needs_clarification',message=str(e))
                a['assignee_id']=assignee
        if a['state']=='ready':
            ex=Execution(id=a['id'],organization_id=ORG,input_id=inp.id,payload=dump(a));db.add(ex)
            record(db,'outbox',{'action_id':a['id'],'mode':'fixture'},dedup=a['id'])
        actions.append(a)
    inp.data=dump({'text':text,'recording_at':at,'state':'needs_clarification' if any(a['state']=='needs_clarification' for a in actions) else 'ready','source_kind':'fixture','analysis_provider':'local_fixture_not_deepseek','actions':actions,'clarification':None})
    record(db,'audit',{'event':'fixture_input_received','input_id':inp.id}); db.commit()
    execute_pending(inp.id,scenario)
    db.expire_all(); return task_view(db.get(Record,inp.id))

def execute_pending(input_id,scenario=None):
    """Claim ready fixture executions and persist results while fencing uncertain send outcomes."""
    with Session() as db:
        for ex in db.scalars(select(Execution).where(Execution.input_id==input_id,Execution.state=='ready')):
            if json.loads(ex.payload).get('source_kind') in ['real_readonly','real_feedback']:continue
            # Conditional claiming prevents two workers from executing the same ready action.
            changed=db.execute(update(Execution).where(Execution.id==ex.id,Execution.state=='ready').values(state='executing',lease_owner=uid(),lease_expires=(datetime.now(timezone.utc)+timedelta(seconds=30)).isoformat(),attempts=Execution.attempts+1)).rowcount
            db.commit()
            if not changed: continue
            ex=db.get(Execution,ex.id); a=json.loads(ex.payload)
            # Record send boundary before calling any gateway; unknown is terminal until reconcile.
            ex.send_started=True;db.commit()
            if scenario=='external_timeout': ex.state='unknown';ex.result=dump({'message':'外部结果未知，禁止盲目重试；本地模拟故障'});db.commit();continue
            target=db.get(Record,a.get('target_id')) if a.get('target_id') else None
            if target and (target.organization_id!=ex.organization_id or target.kind!='task' or unpack(target).get('source_kind')!='fixture'): ex.state='failed';ex.result=dump({'message':'组织边界拒绝'});db.commit();continue
            if a['intent']=='query_progress':
                p=unpack(target).get('progress',[]); result={'message':('最新反馈：'+p[-1]['content']+'；时间：'+p[-1]['updated_at']+'；阻塞：'+(p[-1].get('blockers') or '无')+'；预计完成：'+(p[-1].get('expected_at') or '未提供')+'；结果：'+(p[-1].get('result') or '未提供')) if p else '暂无员工反馈','task_id':target.id,'latest_progress':p[-1] if p else None}
            elif a['intent']=='update_due':
                v=unpack(target);v['due_at']=a['due_at'];target.data=dump(v);target.version+=1;result={'message':'截止时间已更新（本地模拟）','task_id':target.id}
            else:
                dedup=('report:'+target.id) if a['intent']=='request_report' else ex.id
                existing=db.scalar(select(Record).where(Record.organization_id==ex.organization_id,Record.kind=='task',Record.dedup==dedup))
                if existing and a['intent']=='request_report' and unpack(existing).get('status')=='completed':
                    existing.dedup=None;db.flush();existing=None
                if not existing:
                    aid=a.get('assignee_id') or unpack(target)['assignee']['id']
                    title=('汇报：'+unpack(target)['title']) if target else ('采购报价单' if a.get('mention')=='小明' and '报价' in a['task_text'] else '合同' if a.get('mention')=='小王' and '合同' in a['task_text'] else a['task_text'])
                    existing=record(db,'task',{'title':title,'assignee':{'id':aid,'name':MEMBERS.get(aid,aid)},'due_at':a['due_at'],'status':'open','source_kind':'fixture','progress':[],'parent_task_id':target.id if target else None},dedup)
                result={'message':'已创建本地模拟待办','task_id':existing.id}
            ex.state='succeeded';ex.result=dump(result); record(db,'audit',{'event':'action_succeeded','action_id':ex.id});db.commit()
        inp=db.get(Record,input_id)
        if not inp or inp.kind!='input':return
        v=unpack(inp)
        states=[]
        for a in v['actions']:
            ex=db.get(Execution,a['id'])
            if ex: a.update(state=ex.state,**json.loads(ex.result))
            states.append(a['state'])
        v['state']='unknown' if 'unknown' in states else 'needs_clarification' if 'needs_clarification' in states else 'succeeded' if all(s=='succeeded' for s in states) else 'failed'
        inp.data=dump(v);db.commit()

def recover():
    """Requeue expired pre-send leases while retaining post-boundary executions as unknown."""
    with Session() as db:
        rows=list(db.scalars(select(Execution).where(Execution.state=='executing',Execution.lease_expires<now())))
        for ex in rows:
            # Lease expiry cannot establish delivery once the send boundary was crossed.
            ex.state='unknown' if ex.send_started else 'ready'; ex.lease_owner=None
        pending={ex.input_id for ex in rows};db.commit()
    with Session() as db:
        pending.update(db.scalars(select(Execution.input_id).where(Execution.state=='ready')))
    for item in pending: execute_pending(item)


def operation_view(ex):
    """Return execution state, result and public task references from the durable payload."""
    payload=json.loads(ex.payload);result=json.loads(ex.result)
    return {**result,'id':ex.id,'input_id':ex.input_id,'state':ex.state,
            'attempts':ex.attempts,'intent':payload.get('intent'),
            'source_kind':payload.get('source_kind','fixture'),
            'send_started':ex.send_started,'result':result,
            'task_id':result.get('task_id') or payload.get('task_id'),
            'version':result.get('review_version',0)}


def release_report_reservation(db,org,task_id):
    """Release a completed report task's reservation only after required external sync succeeds."""
    task=db.get(Record,task_id)
    if not task or task.organization_id!=org or task.kind!='task':return
    value=unpack(task)
    if value.get('status')!='completed' or not value.get('parent_task_id'):return
    if value.get('source_kind')=='real_readonly' and value.get('external_sync',{}).get('state')!='succeeded':return
    reservation=db.scalar(select(Record).where(Record.organization_id==org,Record.kind=='report_reservation',Record.dedup==value['parent_task_id']))
    if reservation:
        reservation.dedup=None
        reservation.data=dump({**unpack(reservation),'released_at':now(),'completed_task_id':task_id})


def materialize_real_task(db,org,action_id,payload,external_id):
    """Same transaction as result persistence; manual evidence never grants write scope."""
    task=db.scalar(select(Record).where(Record.organization_id==org,Record.kind=='task',Record.dedup==action_id))
    if task:return task
    mapping=db.scalar(select(Record).where(Record.organization_id==org,Record.kind=='external_task_mapping',Record.dedup==external_id))
    if mapping and unpack(mapping).get('action_id')!=action_id:raise ValueError('外部任务标识已绑定其他动作')
    if not mapping:record(db,'external_task_mapping',{'action_id':action_id},external_id,org)
    task=record(db,'task',{'title':payload['task_text'],
        'assignee':{'id':payload['assignee_id'],'name':payload.get('member',{}).get('name') or payload['assignee_id']},
        'due_at':payload['due_at'],'status':'open','source_kind':'real_readonly',
        'progress':[],'parent_task_id':payload.get('target_id'),
        'external_id':external_id,'directory_source_kind':payload.get('directory_source_kind'),'created_by_user_id':payload.get('created_by_user_id')},action_id,org)
    return task


def leader_task_allowed(user_id,task_id,data):
    """Check creator identity or explicit verified task scope for a real-readonly task."""
    import os
    if data.get('source_kind')!='real_readonly':return False
    if data.get('created_by_user_id')==user_id:return True
    try:scope=json.loads(os.getenv('A1_VERIFIED_LEADER_TASK_SCOPE','{}')).get(user_id,[])
    except (ValueError,AttributeError):return False
    return isinstance(scope,list) and (task_id in scope or bool(data.get('external_id') and data['external_id'] in scope))


# Real input projection deliberately excludes frozen plans, private candidate identities,
# union IDs, and model run details from the H5 response.
def leader_input_allowed(db,row,user_id):
    """Check sole source ownership or explicit verified input scope for a real input."""
    if row.kind!='real_input':return False
    value=unpack(row)
    creators={unpack(r).get('creator_user_id') for r in db.scalars(select(Record).where(Record.organization_id==row.organization_id,Record.kind=='source')) if unpack(r).get('file_id')==value.get('file_id')}
    if creators=={user_id}:return True
    import os
    try:scope=json.loads(os.getenv('A1_VERIFIED_LEADER_INPUT_SCOPE','{}')).get(user_id,[])
    except (ValueError,AttributeError):return False
    return isinstance(scope,list) and (row.id in scope or value.get('file_id') in scope)


def aggregate_action_states(states,fallback='received'):
    """Reduce action states using uncertainty and clarification before success or failure."""
    if 'unknown' in states:return 'unknown'
    if 'needs_clarification' in states:return 'needs_clarification'
    if 'executing' in states:return 'executing'
    if 'ready' in states:return 'ready'
    if states and all(state=='succeeded' for state in states):return 'succeeded'
    if 'failed' in states:return 'failed'
    return fallback


def real_input_view(db,row,viewer_id=None):
    """Project safe action results and block clarification when frozen authority has changed."""
    value=unpack(row);actions=[]
    choice_keys={'id','kind','label','department','basis','version','block_reason','assignee','due_at','status','source_kind','task_reference','created_at','latest_feedback','latest_feedback_at'}
    for saved in value.get('actions',[]):
        action={key:saved.get(key) for key in ['id','index','intent','state','message','task_id','block_kind','block_reason','can_clarify','clarification_kind','selection'] if key in saved}
        action['choices']=[{key:item[key] for key in choice_keys if key in item} for item in saved.get('choices',[])]
        ex=db.get(Execution,saved['id'])
        if ex and ex.organization_id==row.organization_id and ex.input_id==row.id:
            result=json.loads(ex.result);action.update(state=ex.state,result=result,message=result.get('message') or result.get('detail_code') or action.get('message',''),task_id=result.get('task_id'),can_clarify=False)
            if result.get('latest_progress') is not None:action['latest_progress']=result['latest_progress']
        notice=db.scalar(select(Execution).where(Execution.organization_id==row.organization_id,Execution.input_id==row.id,Execution.id==saved['id']+':query-receipt'))
        if notice:
            result=json.loads(notice.result);action['notification']={'state':'pending' if notice.state=='ready' else notice.state,'message':result.get('detail_code') or result.get('message') or '通知待发送','detail_code':result.get('detail_code'),'action_id':notice.id}
        actions.append(action)
    creator=value.get('created_by_user_id') or (value.get('frozen',{}).get('source',{}).get('creator_user_id'))
    delegated=viewer_id is not None and viewer_id!=creator
    # Input visibility alone cannot disclose a linked task's independently scoped feedback.
    if delegated:
        for action in actions:
            action.update(can_clarify=False,choices=[])
            action.pop('selection',None)
            task_id=action.get('task_id') or action.get('result',{}).get('task_id')
            task=db.get(Record,task_id) if task_id else None
            if task is None or task.organization_id!=row.organization_id or not leader_task_allowed(viewer_id,task.id,unpack(task)):
                action.pop('latest_progress',None)
                action.pop('task_id',None)
                if 'result' in action:action['result']={'message':'动作结果已记录；任务内容及反馈需要独立任务授权','query_state':action['result'].get('query_state')}
                action['message']='动作结果已记录；任务内容及反馈需要独立任务授权'
    reasons=value.get('blocking_reasons',[])
    gate_valid=False
    global_gate_failed=False
    if value.get('frozen'):
        from app.pipeline import validate_frozen,PipelineBlocked
        try:validate_frozen(value,row.organization_id,db);gate_valid=True
        except (PipelineBlocked,ValueError,KeyError):
            global_gate_failed=True
            reasons=[{'code':'FROZEN_GATE_CHANGED','message':'来源、分析或授权门禁已变化，不能通过人工选择恢复','selectable':False}]
            for action in actions:
                action.update(can_clarify=False,choices=[])
                if action['state'] in ['ready','needs_clarification','received','waiting_transcript']:
                    action.update(state='needs_clarification',block_kind='global_gate',block_reason='FROZEN_GATE_CHANGED',message='可信来源、分析或授权门禁已变化，待执行动作已阻断，不能人工确认解除')
    if not value.get('frozen') and not reasons:
        reasons=[{'code':'LEGACY_INPUT_REVIEW_REQUIRED','message':value.get('reason') or '历史输入尚无冻结计划，仅可查看，不能通过确认重新派单','selectable':False}]
    return {'id':row.id,'kind':'real_input','source_kind':'real_readonly','created_at':row.created_at,'version':row.version,'text':value.get('text',''),'state':'needs_clarification' if global_gate_failed else aggregate_action_states([a['state'] for a in actions],value.get('state','received')),'reason':reasons[0]['message'] if global_gate_failed else value.get('reason'),'block_reason':reasons[0]['message'] if global_gate_failed else value.get('reason'),'blocking_reasons':reasons,'can_clarify':gate_valid and not delegated and any(a.get('can_clarify') for a in actions),'can_refresh_candidates':gate_valid and not delegated and any(a['state']=='needs_clarification' for a in actions),'actions':actions}
