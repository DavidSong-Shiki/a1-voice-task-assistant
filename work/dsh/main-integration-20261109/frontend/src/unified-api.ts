import {ApiError,FormalApi,leader,idPath} from './formal-api';
import type {Task,Page,List,TaskHint} from './formal-data';

const employee='/api/v1/employee';
type RawTask=Task&{request_kind?:string;created_at?:string;updated_at?:string};
function received(value:RawTask,api:FormalApi):Task {
  if(!value.id||!Number.isSafeInteger(value.version)||value.assignee?.id!==api.employeeId)throw Error('收到事项的记录无法核对');
  const due=value.due_at?Date.parse(value.due_at)-Date.now():NaN;
  const attention=value.attention??(['completed','replied','cancelled','terminated'].includes(value.status)?[]:due<0?['overdue']:due<=172800000?['due_soon']:[]);
  return {...value,attention,kind:value.request_kind??'execution',status:value.request_kind&&value.status==='open'?'pending_reply':value.status,relationship:'received',sent_by_me:value.created_by?.id===api.leaderId};
}
function sentTask(value:Task):Task {return {...value,status:value.kind!=='execution'&&value.status==='open'?'pending_reply':value.status,relationship:'sent'};}
export async function allUnifiedTasks(api:FormalApi,signal?:AbortSignal):Promise<Task[]> {
  const value=await api.api<{contract_version:string;revision:string;complete:boolean;outgoing:Task[];tasks:RawTask[];requests:RawTask[];totals:Record<string,number>}>(leader+'/workbench-snapshot',undefined,{signal});
  if(value.contract_version!=='workbench.snapshot.v1'||value.complete!==true||typeof value.revision!=='string')throw Error('任务快照无法核对');
  for(const key of ['outgoing','tasks','requests'] as const){
    const rows=value[key];
    if(!Array.isArray(rows)||value.totals?.[key]!==rows.length||new Set(rows.map(t=>t.id)).size!==rows.length||rows.some(t=>!t.id||!Number.isSafeInteger(t.version)))throw Error('任务快照不完整');
  }
  const outgoing=value.outgoing.map(sentTask),incoming=[...value.tasks,...value.requests].map(t=>received(t,api));
  const unique=new Map(outgoing.map(t=>[t.id,t]));
  for(const item of incoming)unique.set(item.id,item);
  return [...unique.values()];
}
export async function listUnifiedTasks(api:FormalApi,params:URLSearchParams,signal?:AbortSignal):Promise<Page<Task>> {
  return filterUnifiedTasks(await allUnifiedTasks(api,signal),params);
}
async function leaderScope(api:FormalApi,scope:'active'|'history',signal?:AbortSignal):Promise<Task[]> {
  const items:Task[]=[];
  for(let page=1;;page++){
    const value=await api.api<Page<Task>>(leader+'/tasks?scope='+scope+'&page_size=100&page='+page,undefined,{signal});
    items.push(...value.items.map(sentTask));
    if(!value.items.length||items.length>=value.total)break;
  }
  return items;
}
export async function listUnifiedScope(api:FormalApi,scope:'active'|'history',signal?:AbortSignal):Promise<Task[]> {
  const [tasks,requests,outgoing]=await Promise.all([
    api.api<List<RawTask>>(employee+'/tasks?scope='+scope,undefined,{signal}),
    api.api<List<RawTask>>(employee+'/requests?scope='+scope,undefined,{signal}),
    leaderScope(api,scope,signal),
  ]);
  const unique=new Map(outgoing.map(t=>[t.id,t]));
  for(const item of [...tasks.items,...requests.items]){const value=received(item,api);unique.set(value.id,value);}
  return [...unique.values()];
}
export type ArchivePrompt={id:string;title:string;version:number;issuer?:string;issuer_id?:string;accepted_at?:string;completed_at?:string};
export type ArchivePromptPage={items:ArchivePrompt[];total:number;has_more:boolean;next_created?:string|null;next_id?:string|null};
const ARCHIVE_PROMPTS=employee+'/archive-prompts';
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
  if(new Set(items.map(item=>item.id)).size!==items.length||value.total<items.length)throw Error('待归档任务无法核对');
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
function cursorQuery(prefix:string,cursor?:{created:string;id:string}|null) {
  if(!cursor)return '';
  return '&after_created='+encodeURIComponent(cursor.created)+'&after_id='+encodeURIComponent(cursor.id);
}
function filtersQuery(filters?:HistoryFilters) {
  const q=(filters?.q??'').trim(),status=filters?.status??'';
  return (q?'&q='+encodeURIComponent(q):'')+(HISTORY_STATUS.has(status)?'&status='+encodeURIComponent(status):'');
}
function recent(task:Task) {
  const times=[task.completed_at,task.cancelled_at,task.archived_at,task.updated_at,task.created_at].map(value=>value?Date.parse(value):NaN).filter(Number.isFinite);
  return times.length?Math.max(...times):0;
}
export function sortUnifiedTasks(items:Task[]):Task[] {
  return [...items].sort((a,b)=>recent(b)-recent(a)||a.id.localeCompare(b.id));
}
export function mergeUnifiedTasks(existing:Task[],incoming:Task[]):Task[] {
  const unique=new Map(existing.map(task=>[task.id,task]));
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
  const unique=new Map(outgoing.items.map(item=>[item.id,sentTask(item)]));
  for(const item of [...tasks.items,...requests.items]){const value=received(item,api);unique.set(value.id,value);}
  const next:HistoryCursor={
    leaderPage:outgoing.page*outgoing.page_size<outgoing.total?outgoing.page+1:null,
    tasks:tasks.has_more&&tasks.next_created&&tasks.next_id?{created:tasks.next_created,id:tasks.next_id}:null,
    requests:requests.has_more&&requests.next_created&&requests.next_id?{created:requests.next_created,id:requests.next_id}:null,
  };
  return {items:sortUnifiedTasks([...unique.values()]),cursor:next,hasMore:Boolean(next.leaderPage||next.tasks||next.requests)};
}
export function listUnifiedHistory(api:FormalApi,signal?:AbortSignal):Promise<Task[]> {
  return listUnifiedScope(api,'history',signal);
}
const taskDay=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'});
export function filterUnifiedTasks(all:Task[],params:URLSearchParams):Page<Task> {
  const get=(name:string)=>params.get(name)||'';
  const q=get('q').toLocaleLowerCase(),relationship=get('relationship'),status=get('status'),kind=get('kind'),attention=get('attention');
  const items=all.filter(t=>{
    const date=t.due_at?taskDay.format(new Date(t.due_at)):'';
    return (!relationship||relationship==='all'||t.relationship===relationship||relationship==='sent'&&t.sent_by_me)&&(!status||status==='all'||t.status===status)&&(!kind||kind==='all'||t.kind===kind)&&(!attention||attention==='all'||t.attention?.includes(attention))&&(!q||[t.id,t.title,t.assignee?.name,t.created_by?.name].join(' ').toLocaleLowerCase().includes(q))&&(!get('department')||t.assignee?.department===get('department'))&&(!get('due_from')||!!date&&date>=get('due_from'))&&(!get('due_to')||!!date&&date<=get('due_to'))&&(!get('no_due')||t.no_due===true);
  });
  const page=Math.max(1,Number(get('page'))||1),size=Math.max(1,Number(get('page_size'))||20);
  return {items:items.slice((page-1)*size,page*size),total:items.length,page,page_size:size};
}
export async function readUnifiedTask(api:FormalApi,id:string,signal?:AbortSignal,hint?:TaskHint):Promise<Task> {
  const order:('tasks'|'requests'|'leader')[]=[];
  const add=(resource:'tasks'|'requests'|'leader')=>{if(!order.includes(resource))order.push(resource);};
  if(hint?.sent_by_me||hint?.relationship==='sent')add('leader');
  else if(hint?.relationship==='received'){
    if(hint.kind==='execution')add('tasks');
    else if(hint.kind&&['report','confirmation','query'].includes(hint.kind))add('requests');
  }
  add('tasks');add('requests');add('leader');
  for(const resource of order){
    try{
      if(resource==='leader')return sentTask(await api.api<Task>(leader+'/tasks/'+idPath(id),undefined,{signal}));
      return received(await api.api<RawTask>(employee+'/'+resource+'/'+idPath(id),undefined,{signal}),api);
    }catch(error){if(!(error instanceof ApiError&&error.status===404))throw error;}
  }
  throw Error('任务记录无法读取');
}
