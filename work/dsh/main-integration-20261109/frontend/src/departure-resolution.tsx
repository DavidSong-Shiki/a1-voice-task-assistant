/**
 * Task departure-resolution card and reassignment sheet used in formal task detail.
 * Reads current cases and assignable directory members before sending a chosen action.
 * Keep unknown results locked and require current case and task versions for writes.
 */
import {useEffect,useRef,useState} from 'react';
import {Button} from 'antd-mobile';
import {X} from 'lucide-react';
import {Popup} from './AccessiblePopup';
import {ApiError,type FormalApi,idPath,leader} from './formal-api';
import type {Task} from './formal-data';
import {loadDirectoryFirstPage,loadAssignablePeople,isDefinitelyRejected,type DirectoryPage} from './text-dispatch/client';
import type {DirectoryEmployee} from './text-dispatch/types';
import './departure-resolution.css';

type Action='cancel_archive'|'reassign';
export type DepartureCase={id:string;episode_id:string;status:'pending'|'resolved'|'revoked';role:'assignee'|'creator';departed_member:{id:string;name:string};departed_at:string|null;resolution:{action:Action;at:string;by:{id:string;name:string};target:{id:string;name:string}|null}|null};
type Snapshot={case:DepartureCase;task_version:number;actions:Action[]};
/** Describe the pending, resolved, or revoked departure case. */
export function resolutionText(value:DepartureCase){
  if(value.status==='revoked')return '离职已撤销，无需处理';
  if(value.status==='resolved')return value.resolution?.action==='cancel_archive'?'已结束并归档':`已换给 ${value.resolution?.target?.name||'新接收人'} 继续`;
  return `${value.departed_member.name} 已离职，这件事还没完成`;
}
/** Build a version-bound resolution only for a permitted pending action. */
export function resolutionBody(value:Snapshot,action:Action,target_id?:string){
  if(value.case.status!=='pending'||!value.actions.includes(action))throw Error('处理状态已变化，请查询结果');
  if(action==='reassign'&&(!target_id||target_id===value.case.departed_member.id))throw Error('请选择其他可派成员');
  return {case_id:value.case.id,version:value.task_version,idempotency_key:crypto.randomUUID(),action,...(action==='reassign'?{target_id}:{})};
}
/** Exclude the departed member and retain only explicitly assignable replacements. */
export function eligiblePeople(items:DirectoryEmployee[],departedId:string){return items.filter(/** Test the entry against the eligiblePeople selection condition. */ p=>p.id!==departedId&&p.assignable===true);}

/** Render departure case actions with locked recovery for uncertain writes. */
export function DepartureResolution({api,task,onChanged}:{api:FormalApi;task:Task;onChanged:()=>void}){
  const path=leader+'/tasks/'+idPath(task.id)+'/departure-resolution';
  const slot='a1-departure:'+api.actorBinding+':'+task.id+':'+task.departure_case?.id;
  const [unknown,setUnknown]=useState(/** Initialize recovered or derived state for DepartureResolution. */ ()=>sessionStorage.getItem(slot)==='pending');
  const [snapshot,setSnapshot]=useState<Snapshot|null>(null);
  const [busy,setBusy]=useState(false),[error,setError]=useState('');
  const [sheet,setSheet]=useState<Action|null>(null),[directory,setDirectory]=useState<DirectoryPage|null>(null);
  const [peopleBusy,setPeopleBusy]=useState(false),[peopleError,setPeopleError]=useState(''),[query,setQuery]=useState(''),[target,setTarget]=useState('');
  const lock=useRef(false),peopleLock=useRef(false);
  /** Read and validate current resolution state, clearing pending flags only after resolution. */
  async function queryResult(signal?:AbortSignal){
    const value=await api.api<Snapshot>(path,undefined,{signal});
    if(!value.case?.id||!Number.isSafeInteger(value.task_version)||!Array.isArray(value.actions))throw Error('处理结果无法核对，请重新查询');
    setSnapshot(value);
    if(value.case.status!=='pending'){sessionStorage.removeItem(slot);setUnknown(false);setSheet(null);}
    return value;
  }
  useEffect(/** Synchronize browser state for DepartureResolution with the current dependencies. */ ()=>{const controller=new AbortController();queryResult(controller.signal).catch(/** Handle a rejected operation in DepartureResolution. */ e=>{if(!controller.signal.aborted)setError(e.message);});return/** Abort the operation when cancellation or timeout occurs. */ ()=>controller.abort();},[path,task.version,task.departure_case?.status]);
  /** Read current case state once and notify the task owner of changes. */
  async function check(){if(lock.current)return;lock.current=true;setBusy(true);setError('');try{await queryResult();onChanged();}catch(e){setError(e instanceof Error?e.message:'查询未完成，请重试');}finally{lock.current=false;setBusy(false);}}
  /** Load replacement candidates once, optionally appending the next directory page. */
  async function loadPeople(first=false,more=false){
    if(peopleLock.current)return;peopleLock.current=true;setPeopleBusy(true);setPeopleError('');
    try{const value=first||!directory?await loadDirectoryFirstPage(api.api):await loadAssignablePeople(api.api,directory,query,more?directory.page+1:1);setDirectory(more&&directory?{...value,items:[...directory.items,...value.items]}:value);setTarget('');}
    catch(e){setPeopleError(e instanceof Error?e.message:'成员读取失败，请重试');}finally{peopleLock.current=false;setPeopleBusy(false);}
  }
  /** Submit the selected operation using its current validation and pending-request guards. */
  async function submit(action:Action){
    if(lock.current||unknown||!snapshot)return;
    lock.current=true;setBusy(true);setError('');
    try{
      const body=resolutionBody(snapshot,action,target);
      // Record uncertainty before sending; only a definite rejection or resolved read unlocks the case.
      sessionStorage.setItem(slot,'pending');setUnknown(true);
      const result=await api.api<{task:Task;case:DepartureCase}>(path,body);
      if(result.task?.id!==task.id||result.case?.id!==snapshot.case.id||result.case.status!=='resolved')throw Error('结果待核对');
      setSnapshot({...snapshot,case:result.case,task_version:result.task.version,actions:[]});sessionStorage.removeItem(slot);setUnknown(false);setSheet(null);onChanged();
    }catch(e){
      setSheet(null);
      if(isDefinitelyRejected(e)){
        sessionStorage.removeItem(slot);setUnknown(false);
        if(e instanceof ApiError&&['VERSION_CONFLICT','CASE_RESOLVED','CASE_REVOKED'].includes(e.code)){
          setSnapshot(null);setError(e.code==='VERSION_CONFLICT'?'任务已更新，请刷新后重试；已重新读取最新状态。':'处理状态已变化，已重新查询结果。');
          try{await queryResult();if(e.code!=='VERSION_CONFLICT')onChanged();}catch(readError){setError(readError instanceof Error?readError.message:'查询未完成');}
        }else if(e instanceof ApiError&&e.code==='TASK_ALREADY_CLOSED')setError('任务已结束，无需再处理');
        else if(e instanceof ApiError&&e.code==='LINKED_REQUEST_REASSIGN_UNSUPPORTED')setError('关联汇报请求只能结束并归档');
        else setError(e instanceof Error?e.message:'请求被拒绝，请重新核对');
      }else setError('结果待核对，请查询结果后再继续。');
    }finally{lock.current=false;setBusy(false);}
  }
  const pending=snapshot?.case.status==='pending';
  return <section className="panel formal-panel departure-card" aria-label="离职任务处理">
    <small>人员变动 · 任务处理</small><h2>{snapshot?resolutionText(snapshot.case):`${task.departure_case?.departed_member_name} 已离职，这件事还没完成`}</h2>
    <div role="status" aria-live="polite">{unknown&&!busy&&<p><strong>结果待核对</strong> · 不会自动重新提交。</p>}{error&&<p>{error}</p>}{!snapshot&&!error&&<p>正在读取处理状态…</p>}</div>
    {pending&&!unknown&&<div className="departure-actions">
      {snapshot.actions.includes('cancel_archive')&&<Button color="danger" fill="outline" disabled={busy} onClick={/** Update sheet from the current value or event. */ ()=>setSheet('cancel_archive')}>结束并归档</Button>}
      {snapshot.actions.includes('reassign')&&<Button className="departure-primary" color="primary" disabled={busy} onClick={/** Update query from the current control state. */ ()=>{setQuery('');setSheet('reassign');void loadPeople(true);}}>换人继续</Button>}
    </div>}
    {(unknown||error)&&<Button disabled={busy} onClick={/** Read the current departure resolution without submitting another action. */ ()=>void check()}>查询结果</Button>}
    <Popup visible={sheet!==null} position="bottom" bodyClassName="sheet-popup" destroyOnClose onMaskClick={/** Update sheet from the current control state. */ ()=>{if(!busy)setSheet(null);}}>
      <div className="modal-shell departure-sheet"><div className="modal-head"><h2>{sheet==='cancel_archive'?'结束并归档？':'换人继续'}</h2><button className="icon-button" aria-label="关闭离职任务处理" disabled={busy} onClick={/** Update sheet from the current value or event. */ ()=>setSheet(null)}><X size={21}/></button></div>
        {sheet==='cancel_archive'?<p>任务会记为已取消并归档，双方都看不到在进行中。</p>:<>
          <p>保留任务进度、附件和历史；新接收人需重新提交待验收成果。</p>
          <form onSubmit={/** Read assignable replacement members for departure resolution. */ e=>{e.preventDefault();void loadPeople();}} className="departure-search"><label htmlFor="departure-person">选择新接收人</label><input id="departure-person" name="departure-person" autoComplete="off" placeholder="搜索姓名…" value={query} onChange={/** Update query from the current value or event. */ e=>setQuery(e.target.value)}/><Button type="submit" disabled={peopleBusy}>搜索成员</Button></form>
          {peopleError&&<p role="alert">{peopleError}<Button onClick={/** Read assignable replacement members for departure resolution. */ ()=>void loadPeople(true)}>重新读取成员</Button></p>}
          {peopleBusy&&<p role="status">正在读取成员…</p>}
          <div className="departure-people">{snapshot&&eligiblePeople(directory?.items??[],snapshot.case.departed_member.id).map(/** Render one list entry in DepartureResolution. */ p=><label key={p.id}><input type="radio" name="departure-target" value={p.id} checked={target===p.id} onChange={/** Update target from the current value or event. */ ()=>setTarget(p.id)}/><span>{p.name}</span></label>)}</div>
          {!peopleBusy&&!peopleError&&directory&&!eligiblePeople(directory.items,snapshot?.case.departed_member.id??'').length&&<p>暂无其他可派成员</p>}
          {directory?.hasMore&&<Button disabled={peopleBusy} onClick={/** Read assignable replacement members for departure resolution. */ ()=>void loadPeople(false,true)}>加载更多成员</Button>}
        </>}
        <div className="departure-actions"><Button disabled={busy} onClick={/** Update sheet from the current value or event. */ ()=>setSheet(null)}>暂不处理</Button><Button className={sheet==='cancel_archive'?'departure-danger':'departure-primary'} color={sheet==='cancel_archive'?'danger':'primary'} loading={busy} disabled={busy||sheet==='reassign'&&(!target||peopleBusy||!!peopleError)} onClick={/** Submit the current form through its guarded workflow. */ ()=>{if(sheet)void submit(sheet);}}>{sheet==='cancel_archive'?'确认结束并归档':'确认换人'}</Button></div>
      </div>
    </Popup>
  </section>;
}
