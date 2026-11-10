import {ApiError,FormalApi,leader,idPath} from './formal-api';
import type {Task,Page} from './formal-data';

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
export async function readUnifiedTask(api:FormalApi,id:string,signal?:AbortSignal):Promise<Task> {
  for(const resource of ['tasks','requests']){
    try{return received(await api.api<RawTask>(employee+'/'+resource+'/'+idPath(id),undefined,{signal}),api);}
    catch(error){if(!(error instanceof ApiError&&error.status===404))throw error;}
  }
  return sentTask(await api.api<Task>(leader+'/tasks/'+idPath(id),undefined,{signal}));
}
