/**
 * Adapts task snapshots, history pages, and employee archive operations for the workbench.
 * Uses FormalApi and validates response identities before exposing records to the UI.
 * Preserve employee scope, contract checks, and duplicate detection in complete snapshots.
 */
import {ApiError,FormalApi,leader,idPath} from './formal-api';
import type {Task,Page,List,TaskHint} from './formal-data';

const employee='/api/v1/employee';
type RawTask=Task&{request_kind?:string;created_at?:string;updated_at?:string};
/** Validate employee ownership and normalize received-task status and deadline attention. */
function received(value:RawTask,api:FormalApi):Task {
  if(!value.id||!Number.isSafeInteger(value.version)||value.assignee?.id!==api.employeeId)throw Error('收到事项的记录无法核对');
  // Derive attention only when the server omitted it; the soon window is exactly 48 hours.
  const due=value.due_at?Date.parse(value.due_at)-Date.now():NaN;
  const attention=value.attention??(['completed','replied','cancelled','terminated'].includes(value.status)?[]:due<0?['overdue']:due<=172800000?['due_soon']:[]);
  return {...value,attention,kind:value.request_kind??'execution',status:value.request_kind&&value.status==='open'?'pending_reply':value.status,relationship:'received',sent_by_me:value.created_by?.id===api.leaderId};
}
/** Normalize sent tasks and map open non-execution requests to pending replies. */
function sentTask(value:Task):Task {return {...value,status:value.kind!=='execution'&&value.status==='open'?'pending_reply':value.status,relationship:'sent'};}
/** Reject incomplete, malformed, or duplicate snapshots before returning task items. */
function unifiedSnapshot(value:{contract_version:string;complete:boolean;revision:string;items:Task[];total:number}):Task[] {
  if(value?.contract_version!=='tasks.v1'||value.complete!==true||typeof value.revision!=='string'||!Array.isArray(value.items)||value.total!==value.items.length||value.items.some(/** Detect an item that meets the blocking or selection condition. */ t=>!t||!t.id||!Number.isSafeInteger(t.version)||!['sent','received'].includes(t.relationship??''))||new Set(value.items.map(/** Transform this item into the corresponding view or data value. */ t=>t.id)).size!==value.items.length)throw Error('任务快照无法核对');
  return value.items;
}
/** Read and validate the complete current task snapshot. */
export async function allUnifiedTasks(api:FormalApi,signal?:AbortSignal):Promise<Task[]> {
  return unifiedSnapshot(await api.api('/api/v1/tasks',undefined,{signal}));
}
/** Read the snapshot and apply client-side filtering and pagination. */
export async function listUnifiedTasks(api:FormalApi,params:URLSearchParams,signal?:AbortSignal):Promise<Page<Task>> {
  return filterUnifiedTasks(await allUnifiedTasks(api,signal),params);
}
/** Read and validate an active or history task snapshot. */
export async function listUnifiedScope(api:FormalApi,scope:'active'|'history',signal?:AbortSignal):Promise<Task[]> {
  return unifiedSnapshot(await api.api('/api/v1/tasks?scope='+scope,undefined,{signal}));
}
export type ArchivePrompt={id:string;title:string;version:number;issuer?:string;issuer_id?:string;accepted_at?:string;completed_at?:string};
export type ArchivePromptPage={items:ArchivePrompt[];total:number;has_more:boolean;next_created?:string|null;next_id?:string|null};
const ARCHIVE_PROMPTS=employee+'/archive-prompts';
/** Validate and normalize one employee archive-prompt record. */
function archivePrompt(value:unknown):ArchivePrompt {
  if(!value||typeof value!=='object')throw Error('待归档任务无法核对');
  const item=value as Record<string,unknown>;
  if(typeof item.id!=='string'||item.id.length<8||item.id.length>100||typeof item.title!=='string'||!item.title.trim()||!Number.isSafeInteger(item.version)||(item.version as number)<1)throw Error('待归档任务无法核对');
  return {id:item.id,title:item.title,version:item.version as number,issuer:typeof item.issuer==='string'?item.issuer:undefined,issuer_id:typeof item.issuer_id==='string'?item.issuer_id:undefined,accepted_at:typeof item.accepted_at==='string'?item.accepted_at:undefined,completed_at:typeof item.completed_at==='string'?item.completed_at:undefined};
}
/** Accepted tasks this employee has not archived or dismissed. The sheet shows at most 50. */
export async function listArchivePrompts(api:FormalApi,signal?:AbortSignal,limit=50):Promise<ArchivePromptPage> {
  const bounded=Math.min(50,Math.max(1,Math.trunc(limit)));
  const value=await api.api<{contract_version:string;items:unknown[];total:number;has_more?:boolean;next_created?:string|null;next_id?:string|null}>(ARCHIVE_PROMPTS+'?limit='+bounded,undefined,{signal});
  if(value.contract_version!=='employee.v1'||!Array.isArray(value.items)||!Number.isSafeInteger(value.total)||value.total<0)throw Error('待归档任务无法核对');
  const items=value.items.map(archivePrompt);
  if(new Set(items.map(/** Transform this item into the corresponding view or data value. */ item=>item.id)).size!==items.length||value.total<items.length)throw Error('待归档任务无法核对');
  return {items,total:value.total,has_more:value.has_more===true,next_created:value.next_created??null,next_id:value.next_id??null};
}
/** Archive a completed, accepted task for the current employee only. */
export async function archiveEmployeeTask(api:FormalApi,id:string,version:number,idempotency_key:string):Promise<Task> {
  const value=await api.api<{contract_version:string;item:Task;archived:boolean}>(employee+'/tasks/'+idPath(id)+'/archive',{version,idempotency_key});
  if(value.contract_version!=='employee.v1'||value.archived!==true||!value.item||value.item.id!==id||!Number.isSafeInteger(value.item.version)||value.item.archived!==true)throw Error('归档结果无法核对');
  return value.item;
}
/** Remember that this employee chose 暂不 for one accepted task. */
export async function dismissArchivePrompt(api:FormalApi,id:string,version:number,idempotency_key:string):Promise<void> {
  const value=await api.api<{contract_version:string;dismissed:boolean;item:Task}>(employee+'/tasks/'+idPath(id)+'/archive-prompt/dismiss',{version,idempotency_key});
  if(value.contract_version!=='employee.v1'||value.dismissed!==true||value.item?.id!==id)throw Error('暂不提醒的结果无法核对');
}
export type HistoryCursor={leaderPage?:number|null;tasks?:{created:string;id:string}|null;requests?:{created:string;id:string}|null};
export type HistoryPage={items:Task[];cursor:HistoryCursor;hasMore:boolean};
export type HistoryFilters={q?:string;status?:string};
type EmployeePage=List<RawTask>&{has_more?:boolean;next_created?:string|null;next_id?:string|null};
const HISTORY_STATUS=new Set(['open','in_progress','returned','awaiting_acceptance','completed']);
/** Encode a compound creation-time and ID history cursor. */
function cursorQuery(prefix:string,cursor?:{created:string;id:string}|null) {
  if(!cursor)return '';
  return '&after_created='+encodeURIComponent(cursor.created)+'&after_id='+encodeURIComponent(cursor.id);
}
/** Encode nonempty search and supported history status filters. */
function filtersQuery(filters?:HistoryFilters) {
  const q=(filters?.q??'').trim(),status=filters?.status??'';
  return (q?'&q='+encodeURIComponent(q):'')+(HISTORY_STATUS.has(status)?'&status='+encodeURIComponent(status):'');
}
/** Return the latest valid lifecycle timestamp for task ordering. */
function recent(task:Task) {
  const times=[task.completed_at,task.cancelled_at,task.archived_at,task.updated_at,task.created_at].map(/** Transform this item into the corresponding view or data value. */ value=>value?Date.parse(value):NaN).filter(Number.isFinite);
  return times.length?Math.max(...times):0;
}
/** Sort a copied task list by latest lifecycle time with an ID tie-breaker. */
export function sortUnifiedTasks(items:Task[]):Task[] {
  return [...items].sort(/** Compare records by the requested priority and ordering fields. */ (a,b)=>recent(b)-recent(a)||a.id.localeCompare(b.id));
}
/** Replace matching IDs with incoming records and return sorted unique tasks. */
export function mergeUnifiedTasks(existing:Task[],incoming:Task[]):Task[] {
  const unique=new Map(existing.map(/** Transform this item into the corresponding view or data value. */ task=>[task.id,task]));
  for(const task of incoming)unique.set(task.id,task);
  return sortUnifiedTasks([...unique.values()]);
}
/** One incremental history page from every source; never loops all pages. */
export async function listUnifiedHistoryPage(api:FormalApi,cursor:HistoryCursor={leaderPage:1},signal?:AbortSignal,pageSize=20,filters?:HistoryFilters):Promise<HistoryPage> {
  const leaderPage=cursor.leaderPage??1,extra=filtersQuery(filters);
  const [outgoing,tasks,requests]=await Promise.all([
    api.api<Page<Task>>(leader+'/tasks?scope=history&page_size='+pageSize+'&page='+leaderPage+extra,undefined,{signal}),
    api.api<EmployeePage>(employee+'/tasks?scope=history&limit='+pageSize+cursorQuery('tasks',cursor.tasks)+extra,undefined,{signal}),
    api.api<EmployeePage>(employee+'/requests?scope=history&limit='+pageSize+cursorQuery('requests',cursor.requests),undefined,{signal}),
  ]);
  // Received copies win shared IDs so employee action state remains available.
  const unique=new Map(outgoing.items.map(/** Transform this item into the corresponding view or data value. */ item=>[item.id,sentTask(item)]));
  for(const item of [...tasks.items,...requests.items]){const value=received(item,api);unique.set(value.id,value);}
  const next:HistoryCursor={
    leaderPage:outgoing.page*outgoing.page_size<outgoing.total?outgoing.page+1:null,
    tasks:tasks.has_more&&tasks.next_created&&tasks.next_id?{created:tasks.next_created,id:tasks.next_id}:null,
    requests:requests.has_more&&requests.next_created&&requests.next_id?{created:requests.next_created,id:requests.next_id}:null,
  };
  return {items:sortUnifiedTasks([...unique.values()]),cursor:next,hasMore:Boolean(next.leaderPage||next.tasks||next.requests)};
}
/** Read the unified history-scope snapshot. */
export function listUnifiedHistory(api:FormalApi,signal?:AbortSignal):Promise<Task[]> {
  return listUnifiedScope(api,'history',signal);
}
const taskDay=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'});
/** Filter task relationships, status, search, and Shanghai due dates before pagination. */
export function filterUnifiedTasks(all:Task[],params:URLSearchParams):Page<Task> {
  /** Read a query parameter with an empty-string fallback. */
  const get=(name:string)=>params.get(name)||'';
  const q=get('q').toLocaleLowerCase(),relationship=get('relationship'),status=get('status'),kind=get('kind'),attention=get('attention');
  const items=all.filter(/** Keep items satisfying this view or operation predicate. */ t=>{
    // Due-date filters use Shanghai calendar dates regardless of the browser timezone.
    const date=t.due_at?taskDay.format(new Date(t.due_at)):'';
    return (!relationship||relationship==='all'||t.relationship===relationship||relationship==='sent'&&t.sent_by_me)&&(!status||status==='all'||t.status===status)&&(!kind||kind==='all'||t.kind===kind)&&(!attention||attention==='all'||t.attention?.includes(attention))&&(!q||[t.id,t.title,t.assignee?.name,t.created_by?.name].join(' ').toLocaleLowerCase().includes(q))&&(!get('department')||t.assignee?.department===get('department'))&&(!get('due_from')||!!date&&date>=get('due_from'))&&(!get('due_to')||!!date&&date<=get('due_to'))&&(!get('no_due')||t.no_due===true);
  });
  const page=Math.max(1,Number(get('page'))||1),size=Math.max(1,Number(get('page_size'))||20);
  return {items:items.slice((page-1)*size,page*size),total:items.length,page,page_size:size};
}
/** Read a validated unified task and normalize unavailable-task errors. */
export async function readUnifiedTask(api:FormalApi,id:string,signal?:AbortSignal,hint?:TaskHint):Promise<Task> {
  try{
    const value=await api.api<{contract_version:string;item:Task}>('/api/v1/tasks/'+idPath(id),undefined,{signal});
    if(value?.contract_version!=='tasks.v1'||value.item?.id!==id||!Number.isSafeInteger(value.item.version))throw Error('任务记录无法读取');
    return value.item;
  }catch(error){
    if(error instanceof ApiError&&error.status===404)throw Error('任务记录无法读取');
    throw error;
  }
}
