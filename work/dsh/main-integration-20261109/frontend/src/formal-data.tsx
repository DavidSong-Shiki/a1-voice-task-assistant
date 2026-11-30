/**
 * Shared task contracts, loading controls, and mutation hooks for formal pages.
 * Adapts unified task reads and polls leader and employee revision endpoints.
 * Ignore aborted reads and prevent overlapping mutations; format task times in Shanghai.
 */
import {dueCountdown} from './due-countdown';
import {readUnifiedTask} from './unified-api';
import {ChevronRight,Clock} from 'lucide-react';
import {ProgressBar} from 'antd-mobile';
import {useEffect,useRef,useState,type ReactNode} from 'react';
import {ApiError,FormalApi,idPath,leader} from './formal-api';

export type Person = {id: string; name?: string; department?: string};
export type Event = {id?: string; event?: string; created_at?: string; updated_at?: string; actor?: Person};
export type Task = {
  id:string; version:number; title:string; kind:string;result_schema?:string; status:string; due_at?:string; no_due?:boolean;
  relationship?:'received'|'sent';sent_by_me?:boolean; created_by?:Person; receipt?:{state:string}; assignee?:Person; attention?:string[]; progress_percent?:number;
  progress?:{content:string; artifact?:string; blockers?:string; updated_at?:string}[];
  report_history?:{content:string;submitted_at?:string;request_id?:string}[];
  reviews?:{decision:string; reason:string; reviewed_at?:string;updated_at?:string}[];
  reply?:{content?:string; result?:string; confirmation_outcome?:string; submitted_at?:string; outcome_recorded?:boolean};
  source?:{audio_url?:string; text?:string; transcript_origin?:string; recording_id?:string};
  preview_files?:{name:string;submitted_at:string}[]; input_id?:string; timeline?:Event[]; attachments?:unknown[];
  created_at?:string; updated_at?:string; completed_at?:string; cancelled_at?:string;
  archived_at?:string; archived_by?:Person; restored_at?:string; restored_by?:Person; archived?:boolean;
  departure_case?:{id:string;status:"pending"|"resolved"|"revoked";role:"assignee"|"creator";departed_member_name:string}|null;
  archive_prompt?:{eligible:boolean;dismissed:boolean};
};
export type Page<T> = {items:T[]; total:number; page:number; page_size:number};
export type List<T> = {items:T[]};
export const kinds: Record<string,string> = {execution:'执行任务',report:'请求汇报',confirmation:'请求确认',query:'进度查询',draft:'指令草稿'};
export const statuses: Record<string,string> = {
  open:'待开始',in_progress:'进行中',awaiting_acceptance:'待验收',returned:'已退回',
  completed:'已完成',cancelled:'已取消',deferred:'已延期',terminated:'已终止',pending_reply:'待回复',replied:'已回复',needs_review:'待核对',
};
export const attentionLabels: Record<string,string> = {overdue:'已逾期',due_soon:'即将到期',blocked:'存在阻塞',needs_review:'草稿待核对'};
/** Format a valid timestamp in the Asia/Shanghai timezone. */
export const fmt = (value?: string|null) => value && Number.isFinite(Date.parse(value)) ? new Intl.DateTimeFormat('zh-CN',{dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Shanghai'}).format(Date.parse(value)) : '';
/** Return an Error message or the default operation failure text. */
export const errorMessage = (value:unknown) => value instanceof Error ? value.message : '操作未完成，请重试';
/** Accept only a leader recording audio endpoint as an audio source. */
export const sameAudio = (url?:string|null) => url && /^\/api\/v1\/leader\/recordings\/[A-Za-z0-9_%.-]+\/audio$/.test(url) ? url : undefined;

type Load<T> = {key:string; value?:T; error?:string};
/** Load by key and ignore responses after its effect is aborted. */
export function useLoad<T>(key:string, load:(signal:AbortSignal)=>Promise<T>) {
  const [state,setState] = useState<Load<T>>({key});
  const latest = useRef(load);
  latest.current = load;
  useEffect(/** Synchronize browser state for useLoad with the current dependencies. */ () => {
    const controller = new AbortController();
    latest.current(controller.signal).then(/** Process the settled asynchronous result for useLoad. */ value => {
      if (!controller.signal.aborted) setState({key,value});
    }).catch(/** Handle a rejected operation in useLoad. */ error => {
      if (!controller.signal.aborted) setState({key,error:errorMessage(error)});
    });
    return /** Abort the operation when cancellation or timeout occurs. */ () => controller.abort();
  }, [key]);
  return state.key === key ? state : {key};
}
/** Render a loading, failure, or resolved-data view for a keyed read. */
export function Read<T>({state,retry,children}:{state:Load<T>;retry:()=>void;children:(value:T)=>ReactNode}) {
  if (state.error) return <div className="state-box" role="alert"><p>{state.error}</p><button onClick={retry}>重新读取</button></div>;
  if (state.value === undefined) return <p className="state-box" role="status">正在读取…</p>;
  return children(state.value);
}
/** Render a shared empty-state message. */
export function Empty({children = '暂无记录'}:{children?:ReactNode}) {
  return <p className="state-box">{children}</p>;
}
/** Render previous and next controls when more than one page exists. */
export function Pager({data,onPage}:{data:Page<unknown>;onPage:(page:number)=>void}) {
  if (data.total <= data.page_size) return null;
  return <div className="formal-controls" aria-label="分页"><button disabled={data.page <= 1} onClick={/** Select the previous task page. */ ()=>onPage(data.page-1)}>上一页</button>
    <span>第 {data.page} / {Math.ceil(data.total/data.page_size)} 页 · 共 {data.total} 条</span>
    <button disabled={data.page*data.page_size >= data.total} onClick={/** Select the next task page. */ ()=>onPage(data.page+1)}>下一页</button></div>;
}
export type TaskHint = {kind?:string;relationship?:'received'|'sent';sent_by_me?:boolean};
export type Target = {kind:'task'|'review'|'supplement'|'push'|'recording'|'input'|'person'|'employee';id:string;employeeStatus?:string;taskHint?:TaskHint};
/** Render task summaries with deadlines, progress, and detail navigation. */
export function TaskRows({items,open}:{items:Task[];open:(target:Target)=>void}) {
  const [now,setNow] = useState(Date.now());
  useEffect(/** Synchronize browser state for TaskRows with the current dependencies. */ () => {
    const timer = setInterval(/** Update now from the current value or event. */ () => setNow(Date.now()),60000);
    return /** Clear the scheduled timer during cleanup. */ () => clearInterval(timer);
  }, []);
  if (!items.length) return <Empty/>;
  return <>{items.map(/** Build one derived entry for TaskRows. */ task=>{
    const cd=dueCountdown(task.due_at,task.status,now);
    const progress=task.kind==='execution'?task.progress_percent:undefined;
    const color=progress===undefined?undefined:progress<50?`hsl(${Math.round(progress*.85)},65%,46%)`:`hsl(${Math.round(42+(progress-50)*1.6)},45%,40%)`;
    const flags=[...new Set([...(task.attention??[]),...(task.status==='awaiting_acceptance'?['review']:[])])];
    const flagStyles:Record<string,[string,string]>={blocked:['amber','受阻'],overdue:['red','逾期'],due_soon:['gold','临期'],review:['violet','待验收']};
    return <a className="task-row formal-task-row" key={task.id} href={task.kind==='draft'?'#page=drafts':'?task_id='+idPath(task.id)}
      onClick={/** Navigate to the selected task, input, recording, or employee target. */ event=>{if(event.button===0&&!event.metaKey&&!event.ctrlKey&&!event.shiftKey&&!event.altKey){event.preventDefault();open({kind:task.kind==='draft'?'input':'task',id:task.id,taskHint:task.kind==='draft'?undefined:{kind:task.kind,relationship:task.relationship,sent_by_me:task.sent_by_me}});}}}>
      <div className="task-row-head"><span className={'status '+task.status}>{(task.kind==='execution'&&task.status==='open'&&task.receipt?.state==='unacknowledged'?'待接受':task.relationship==='received'&&task.status==='awaiting_acceptance'?'待对方验收':statuses[task.status])||'状态待核对'}</span><span className="kind-label" title={(task.relationship==='received'?`${task.created_by?.name?.trim()||'同事'}发出的 · `:'我发出的 · ')+(kinds[task.kind]||'工作台事项')}>{task.relationship==='received'?`${task.created_by?.name?.trim()||'同事'}发出的 · `:'我发出的 · '}{kinds[task.kind]||'工作台事项'}</span><ChevronRight aria-hidden="true" size={16}/></div>
      <div className="task-row-title"><h3>{task.title}{task.departure_case?.status==='pending'&&<span className="departure-badge">接收人已离职</span>}</h3>{cd&&<span className={'due-countdown '+cd.tone} aria-label={cd.label}>{cd.tone!=='overdue'&&<small>剩余</small>}{cd.text}</span>}</div>
      <div className="task-tags">{flags.map(/** Build one derived entry for TaskRows. */ flag=>flagStyles[flag]&&<span key={flag} className={'tag '+flagStyles[flag][0]}>{flag==='review'&&task.relationship==='received'?'待对方验收':flagStyles[flag][1]}</span>)}{(task.archived||task.archived_at)&&<span className="tag gold">已归档</span>}</div>
      <div className="task-row-foot">{task.assignee?.name&&<><span className="avatar small">{task.assignee.name.slice(-2)}</span><span>{task.assignee.name}</span></>}
        {task.due_at&&<span className="due"><Clock aria-hidden="true" size={12}/>{fmt(task.due_at)}</span>}
        {progress!==undefined&&<b style={{color:`color-mix(in srgb, ${color}, var(--progress-ink) 48%)`}}>{progress}%</b>}</div>
      {progress!==undefined&&<ProgressBar percent={progress} style={{'--track-width':'4px','--fill-color':color}}/>}
    </a>;
  })}</>;
}
/** Poll both task roles without overlapping reads and refresh on revision changes. */
export function useRevision(api:FormalApi) {
  const [tick,setTick] = useState(0);
  /** Increment the revision tick so dependent views reload their snapshots. */
  const refresh = () => setTick(/** Advance the refresh counter to invalidate the previous read. */ value=>value+1);
  useEffect(/** Synchronize browser state for useRevision with the current dependencies. */ () => {
    let revision:string|undefined;
    let busy = false;
    const controller = new AbortController();
    // Poll only while visible and idle; failures remain owned by the page reads and session handler.
    /** Poll leader and employee revisions once while visible, current, and idle. */
    async function check() {
      if (document.hidden || busy || !api.current) return;
      busy = true;
      try {
        const revisions=await Promise.all([leader,'/api/v1/employee'].map(/** Build one derived entry for check. */ prefix=>api.api<{revision:string}>(prefix+'/revision',undefined,{signal:controller.signal})));
        const data={revision:revisions.map(/** Return the revision field of this entry. */ v=>v.revision).join(':')};
        if (!controller.signal.aborted && typeof data.revision === 'string') {
          if (revision !== undefined && revision !== data.revision) refresh();
          revision = data.revision;
        }
      } catch {/* Page reads own visible errors. The session handles 401 centrally. */}
      finally {busy=false;}
    }
    void check();
    const interval = window.setInterval(check,5000);
    document.addEventListener('visibilitychange',check);
    return /** Remove event listeners and release state owned by this mounted view. */ () => {controller.abort();clearInterval(interval);document.removeEventListener('visibilitychange',check);};
  },[api]);
  return {tick,refresh};
}
/** Run one mutation at a time with busy and readable error state. */
export function useMutation() {
  const locked = useRef(false);
  const [busy,setBusy] = useState(false);
  const [feedback,setFeedback] = useState('');
  /** Run one supplied mutation, exposing failure text and releasing the lock in all outcomes. */
  async function run(work:()=>Promise<void>) {
    if (locked.current) return;
    locked.current = true;
    setBusy(true);
    setFeedback('');
    try {await work();} catch (error) {setFeedback(errorMessage(error));}
    finally {locked.current=false;setBusy(false);}
  }
  return {busy,feedback,setFeedback,run};
}
/** Require the expected record identifier and an integer version before using a response. */
export function assertId<T extends {id:string;version:number}>(value:T,id:string):T {
  if (value.id !== id || !Number.isSafeInteger(value.version)) throw Error('服务端记录与当前详情不一致');
  return value;
}
/** Read the unified task view and verify the requested identifier. */
export function readTask(api:FormalApi,id:string,signal:AbortSignal,hint?:TaskHint) {
  return readUnifiedTask(api,id,signal,hint).then(/** Process the settled asynchronous result for readTask. */ value=>assertId(value,id));
}
/** Return whether an API failure has a client-error HTTP status. */
export const definitelyRejected = (error:unknown): error is ApiError => error instanceof ApiError && error.status >= 400 && error.status < 500;
