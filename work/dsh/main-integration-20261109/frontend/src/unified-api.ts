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
async function revision(api:FormalApi,signal?:AbortSignal) {
  const values=await Promise.all([leader,employee].map(p=>api.api<{revision:string}>(p+'/revision',undefined,{signal})));
  if(values.some(v=>typeof v.revision!=='string'))throw Error('任务版本无法核对');
  return values.map(v=>v.revision).join(':');
}
export async function allUnifiedTasks(api:FormalApi,signal?:AbortSignal):Promise<Task[]> {
  const before=await revision(api,signal);
  const sent=async()=>{
    const rows:Task[]=[],seen=new Set<string>();let total:number|undefined;
    for(let page=1;;page++){
      const value=await api.api<Page<Task>>(leader+'/tasks?page_size=100&page='+page,undefined,{signal});
      if(!Array.isArray(value.items)||!Number.isSafeInteger(value.total)||value.total<0||value.page!==page||value.page_size!==100||total!==undefined&&total!==value.total)throw Error('发出事项分页已变化，请重新读取');
      total=value.total;
      for(const item of value.items){if(seen.has(item.id))throw Error('事项分页重复');seen.add(item.id);rows.push(sentTask(item));}
      if(rows.length===total)return rows;
      if(!value.items.length||rows.length>total)throw Error('事项列表不完整');
    }
  };
  const own=async(path:string)=>{
    const value=await api.api<{items:RawTask[];complete:boolean;total:number}>(employee+path,undefined,{signal});
    if(value.complete!==true||!Array.isArray(value.items)||value.total!==value.items.length)throw Error('收到事项列表不完整');
    return value.items.map(v=>received(v,api));
  };
  const [outgoing,tasks,requests]=await Promise.all([sent(),own('/tasks'),own('/requests')]);
  if(before!==await revision(api,signal))throw Error('读取期间事项已变化，请重新读取');
  // A self-assigned item is shown once, with the processing action taking priority.
  const unique=new Map(outgoing.map(t=>[t.id,t]));
  for(const item of [...tasks,...requests])unique.set(item.id,item);
  return [...unique.values()];
}
export async function listUnifiedTasks(api:FormalApi,params:URLSearchParams,signal?:AbortSignal):Promise<Page<Task>> {
  const all=await allUnifiedTasks(api,signal),get=(name:string)=>params.get(name)||'';
  const q=get('q').toLocaleLowerCase(),relationship=get('relationship'),status=get('status'),kind=get('kind'),attention=get('attention');
  const items=all.filter(t=>{
    const date=t.due_at?new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(t.due_at)):'';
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
