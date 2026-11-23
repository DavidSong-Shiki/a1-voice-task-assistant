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
export const fmt = (value?: string|null) => value && Number.isFinite(Date.parse(value)) ? new Intl.DateTimeFormat('zh-CN',{dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Shanghai'}).format(Date.parse(value)) : '';
export const errorMessage = (value:unknown) => value instanceof Error ? value.message : '操作未完成，请重试';
export const sameAudio = (url?:string|null) => url && /^\/api\/v1\/leader\/recordings\/[A-Za-z0-9_%.-]+\/audio$/.test(url) ? url : undefined;

type Load<T> = {key:string; value?:T; error?:string};
export function useLoad<T>(key:string, load:(signal:AbortSignal)=>Promise<T>) {
  const [state,setState] = useState<Load<T>>({key});
  const latest = useRef(load);
  latest.current = load;
  useEffect(() => {
    const controller = new AbortController();
    latest.current(controller.signal).then(value => {
      if (!controller.signal.aborted) setState({key,value});
    }).catch(error => {
      if (!controller.signal.aborted) setState({key,error:errorMessage(error)});
    });
    return () => controller.abort();
  }, [key]);
  return state.key === key ? state : {key};
}
export function Read<T>({state,retry,children}:{state:Load<T>;retry:()=>void;children:(value:T)=>ReactNode}) {
  if (state.error) return <div className="state-box" role="alert"><p>{state.error}</p><button onClick={retry}>重新读取</button></div>;
  if (state.value === undefined) return <p className="state-box" role="status">正在读取…</p>;
  return children(state.value);
}
export function Empty({children = '暂无记录'}:{children?:ReactNode}) {
  return <p className="state-box">{children}</p>;
}
export function Pager({data,onPage}:{data:Page<unknown>;onPage:(page:number)=>void}) {
  if (data.total <= data.page_size) return null;
  return <div className="formal-controls" aria-label="分页"><button disabled={data.page <= 1} onClick={()=>onPage(data.page-1)}>上一页</button>
    <span>第 {data.page} / {Math.ceil(data.total/data.page_size)} 页 · 共 {data.total} 条</span>
    <button disabled={data.page*data.page_size >= data.total} onClick={()=>onPage(data.page+1)}>下一页</button></div>;
}
export type TaskHint = {kind?:string;relationship?:'received'|'sent';sent_by_me?:boolean};
export type Target = {kind:'task'|'review'|'supplement'|'push'|'recording'|'input'|'person'|'employee';id:string;employeeStatus?:string;taskHint?:TaskHint};
export function TaskRows({items,open}:{items:Task[];open:(target:Target)=>void}) {
  const [now,setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()),60000);
    return () => clearInterval(timer);
  }, []);
  if (!items.length) return <Empty/>;
  return <>{items.map(task=>{
    const cd=dueCountdown(task.due_at,task.status,now);
    const progress=task.kind==='execution'?task.progress_percent:undefined;
    const color=progress===undefined?undefined:progress<50?`hsl(${Math.round(progress*.85)},65%,46%)`:`hsl(${Math.round(42+(progress-50)*1.6)},45%,40%)`;
    const flags=[...new Set([...(task.attention??[]),...(task.status==='awaiting_acceptance'?['review']:[])])];
    const flagStyles:Record<string,[string,string]>={blocked:['amber','受阻'],overdue:['red','逾期'],due_soon:['gold','临期'],review:['violet','待验收']};
    return <a className="task-row formal-task-row" key={task.id} href={task.kind==='draft'?'#page=drafts':'?task_id='+idPath(task.id)}
      onClick={event=>{if(event.button===0&&!event.metaKey&&!event.ctrlKey&&!event.shiftKey&&!event.altKey){event.preventDefault();open({kind:task.kind==='draft'?'input':'task',id:task.id,taskHint:task.kind==='draft'?undefined:{kind:task.kind,relationship:task.relationship,sent_by_me:task.sent_by_me}});}}}>
      <div className="task-row-head"><span className={'status '+task.status}>{(task.kind==='execution'&&task.status==='open'&&task.receipt?.state==='unacknowledged'?'待接受':task.relationship==='received'&&task.status==='awaiting_acceptance'?'待对方验收':statuses[task.status])||'状态待核对'}</span><span className="kind-label" title={(task.relationship==='received'?`${task.created_by?.name?.trim()||'同事'}发出的 · `:'我发出的 · ')+(kinds[task.kind]||'工作台事项')}>{task.relationship==='received'?`${task.created_by?.name?.trim()||'同事'}发出的 · `:'我发出的 · '}{kinds[task.kind]||'工作台事项'}</span><ChevronRight aria-hidden="true" size={16}/></div>
      <div className="task-row-title"><h3>{task.title}{task.departure_case?.status==='pending'&&<span className="departure-badge">接收人已离职</span>}</h3>{cd&&<span className={'due-countdown '+cd.tone} aria-label={cd.label}>{cd.tone!=='overdue'&&<small>剩余</small>}{cd.text}</span>}</div>
      <div className="task-tags">{flags.map(flag=>flagStyles[flag]&&<span key={flag} className={'tag '+flagStyles[flag][0]}>{flag==='review'&&task.relationship==='received'?'待对方验收':flagStyles[flag][1]}</span>)}{(task.archived||task.archived_at)&&<span className="tag gold">已归档</span>}</div>
      <div className="task-row-foot">{task.assignee?.name&&<><span className="avatar small">{task.assignee.name.slice(-2)}</span><span>{task.assignee.name}</span></>}
        {task.due_at&&<span className="due"><Clock aria-hidden="true" size={12}/>{fmt(task.due_at)}</span>}
        {progress!==undefined&&<b style={{color:`color-mix(in srgb, ${color}, var(--progress-ink) 48%)`}}>{progress}%</b>}</div>
      {progress!==undefined&&<ProgressBar percent={progress} style={{'--track-width':'4px','--fill-color':color}}/>}
    </a>;
  })}</>;
}
export function useRevision(api:FormalApi) {
  const [tick,setTick] = useState(0);
  const refresh = () => setTick(value=>value+1);
  useEffect(() => {
    let revision:string|undefined;
    let busy = false;
    const controller = new AbortController();
    async function check() {
      if (document.hidden || busy || !api.current) return;
      busy = true;
      try {
        const revisions=await Promise.all([leader,'/api/v1/employee'].map(prefix=>api.api<{revision:string}>(prefix+'/revision',undefined,{signal:controller.signal})));
        const data={revision:revisions.map(v=>v.revision).join(':')};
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
    return () => {controller.abort();clearInterval(interval);document.removeEventListener('visibilitychange',check);};
  },[api]);
  return {tick,refresh};
}
export function useMutation() {
  const locked = useRef(false);
  const [busy,setBusy] = useState(false);
  const [feedback,setFeedback] = useState('');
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
export function assertId<T extends {id:string;version:number}>(value:T,id:string):T {
  if (value.id !== id || !Number.isSafeInteger(value.version)) throw Error('服务端记录与当前详情不一致');
  return value;
}
export function readTask(api:FormalApi,id:string,signal:AbortSignal,hint?:TaskHint) {
  return readUnifiedTask(api,id,signal,hint).then(value=>assertId(value,id));
}
export const definitelyRejected = (error:unknown): error is ApiError => error instanceof ApiError && error.status >= 400 && error.status < 500;
