"""Reproduce sequential approved texts without actual ASR/model/enterprise I/O.
Test person_resolution across sequential recording instructions.
ApprovedDirectory and in-process flow providers supply synthetic homonyms without ASR, model, or enterprise I/O; only stable references may narrow identity context.
"""
import asyncio,json,os
from pathlib import Path
from test_personal_pilot import pilot
from test_directory_recipient_author import flow
from test_enterprise_directory_author import grant,Reader
from test_leader_console import ok
L='/api/v1/leader'
class ApprovedDirectory(Reader):
 """Provide two synthetic departments containing distinct employees with the same display name."""
 async def children(self,parent):
  """Return the installation and procurement departments beneath the synthetic directory root."""
  return [{'dept_id':2,'parent_id':1,'name':'安装部'},{'dept_id':3,'parent_id':1,'name':'采购部'}] if parent=='1' else []
 async def members(self,department,cursor):
  """Return one homonymous employee for each synthetic department without pagination."""
  return {'list':[{'userid':'synthetic-a' if department=='2' else 'synthetic-b','name':'王志明'}] if department in ('2','3') else [],'has_more':False}
def deadline(days=3,hour=3):
 """Build a future Chinese afternoon deadline using the Shanghai UTC offset."""
 from datetime import datetime,timedelta,timezone
 d=datetime.now(timezone(timedelta(hours=8)))+timedelta(days=days)
 return f'{d.year}年{d.month}月{d.day}日下午{hour}点前'

def initial(pilot):
 """Create the initial department-qualified task and return its client and recording response."""
 from app.enterprise_directory import sync
 grant(pilot);asyncio.run(sync(ApprovedDirectory(pilot.cfg['organization_id'])))
 due=deadline()
 text=f'请安装部王志明在{due}完成合成设备检查。'
 c,r,calls,_=flow(pilot,text,'王志明',department_mention='安装部',task_text='完成合成设备检查',due_text=due,no_due=False)
 assert r['workflow']['state']=='succeeded';return c,r

def test_same_title_without_stable_reference_must_not_disambiguate(pilot):
 """Keep repeated titles ambiguous and permit explicit selection of the other homonymous employee once."""
 from app.models import Session,Record
 from app.service import unpack
 c,first=initial(pilot)
 due=deadline()
 text=f'请王志明在{due}完成合成设备检查。'
 c,second,calls,_=flow(pilot,text,'王志明',task_text='完成合成设备检查',due_text=due,no_due=False)
 with Session() as db:
  v=unpack(db.get(Record,second['id']));e=v['workflow'].get('person_binding_evidence',{})
 proof={'evidence_kind':'synthetic_provider_replay_only','first_task_id':first['instruction']['resources'][0]['resource_id'],'second_workflow':second['workflow'],'second_binding_status':e.get('status'),'second_context_task_ids':e.get('context_task_ids',[]),'second_candidate_count':len(e.get('candidates',[])),'task_count':len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])}
 if os.getenv('A1_CONTEXT_PROOF'):Path(os.environ['A1_CONTEXT_PROOF']).write_text(json.dumps(proof,ensure_ascii=False,indent=2)+'\n')
 assert second['workflow']['code']=='PERSON_SELECTION_REQUIRED',proof
 assert proof['task_count']==1
 group=ok(c.get(L+'/person-selections/'+second['id']));assert len(group['candidates'])==2
 # Select the OTHER employee, not the one on the first task. Revalidation must
 # not reintroduce a title-derived context restriction at confirmation time.
 first_employee=first['instruction']['resources'][0]['assignee']['id'];other=next(p['id'] for p in group['candidates'] if p['id']!=first_employee)
 body={'idempotency_key':'explicit-other-once','recording_version':group['recording_version'],'selection_version':group['selection_version'],'roster_revision':group['roster_revision'],'authorization_revision':group['authorization_revision'],'action_id':group['action_id'],'candidate_id':other}
 result=ok(c.post(L+'/person-selections/'+second['id']+'/select',json=body));assert result['resources'][0]['assignee']['id']==other
 assert ok(c.post(L+'/person-selections/'+second['id']+'/select',json=body))==result and calls==['asr','model']
 assert len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==2

def test_explicit_stable_task_reference_and_same_recording_update_remain_valid(pilot):
 """Resolve a stable task reference and update that recording's task without creating a duplicate."""
 from app.models import Session
 from app.person_resolution import resolve
 from test_recording_workflow_author import body as edit_body
 c,r=initial(pilot);task=r['instruction']['resources'][0]['resource_id'];employee=r['instruction']['resources'][0]['assignee']['id'];owner={'id':'pilot-owner','role':'leader'}
 with Session() as db:
  ambiguous=resolve(db,owner,'请王志明完成合成设备检查。');assert ambiguous['status']=='ambiguous' and ambiguous['context_task_ids']==[]
  # Only an explicit stable task ID supplies identity evidence; a repeated title does not.
  explicit=resolve(db,owner,'请王志明继续处理任务'+task+'。');assert explicit['status']=='unique' and explicit['selected_id']==employee and explicit['context_task_ids']==[task]
 result=ok(c.post(L+'/recordings/'+r['id']+'/instruction',json=edit_body(r,f'请安装部王志明在{deadline(4,4)}完成合成设备复查。')))
 assert result['operation']=='updated' and result['resources'][0]['resource_id']==task and len(ok(c.get('/api/v1/demo-mvp/tasks'))['items'])==1
