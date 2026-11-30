/**
 * Defines the demonstration data model, synthetic database, and local storage adapter.
 * Used by main.tsx; attachment bytes live in IndexedDB and records live in localStorage.
 * Receipt keys deduplicate local writes, including simulated failures after persistence.
 */
import {initialTasks,people as oldPeople,type Kind,type Status} from './seed';
export type {Kind,Status};
export const people=oldPeople.map(/** Transform this item into the corresponding view or data value. */ (p,i)=>({...p,paths:i===0?['设施中心 / 运维部','设施中心 / 工程部']:['设施中心 / '+p.dept],allowed:i<3}));
export const labels:Record<Status,string>={open:'待处理',in_progress:'进行中',awaiting_acceptance:'待验收',completed:'已完成',returned:'已退回',deferred:'已延期'};
export type Attachment={id:string,name:string,size:number,type:string};
export type Progress={at:string,before:number|null,after:number,note:string,attachments:Attachment[]};
export type Review={at:string,decision:string,reason:string,attachments:Attachment[]};
export type Task=Omit<typeof initialTasks[number],'files'> & {version:number,attachments:Attachment[],history:Progress[],reviews:Review[],push:'pending'|'sent'|'failed',created:string};
export type Message={id:string,title:string,content:string,at:string,category:string,task?:string,record?:string,read:boolean,pinned:boolean,deleted:boolean};
export type Action={id:string,title:string,person:string,kind:Kind,due:string,noDue:boolean,linked:string};
export type Recording={id:string,title:string,text:string,at:string,state:'assigned'|'review'|'ambiguous'|'processing'|'failed'|'partial',deleted:boolean,links:string[],version:number,audioId?:string,source:string};
export type Draft={id:string,text:string,actions:Action[],record?:string};
export type DB={version:2,tasks:Task[],messages:Message[],notifications:Message[],recordings:Recording[],drafts:Draft[],receipts:Record<string,string>,audit:string[]};
/** Format the current local time for synthetic demo events. */
export const clock=()=>new Date().toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false});
/** Return a UUID using cryptographic bytes when randomUUID is unavailable. */
export const uid=()=>{
 if(crypto.randomUUID)return crypto.randomUUID();
 const bytes=crypto.getRandomValues(new Uint8Array(16));bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;
 const hex=Array.from(bytes,/** Transform this item into the corresponding view or data value. */ b=>b.toString(16).padStart(2,'0')).join('');
 return `${hex.slice(0,8)}-${hex.slice(8,12)}-${hex.slice(12,16)}-${hex.slice(16,20)}-${hex.slice(20)}`;
};
/** Format a Date as a calendar key in the browser local timezone. */
export const calendarKey=(value:Date)=>`${value.getFullYear()}-${String(value.getMonth()+1).padStart(2,'0')}-${String(value.getDate()).padStart(2,'0')}`;
/** Find a synthetic demo person by ID. */
export const person=(id:string)=>people.find(/** Match the requested item using its identity or selection fields. */ p=>p.id===id);
/** Format a local demo deadline or return the no-deadline label. */
export const date=(s:string)=>s?new Date(s).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}):'不设期限';
/** Compute demo attention flags while excluding completed tasks from overdue and blocked work. */
export function flags(t:Task){const referenceTime=Date.now();return {blocked:!!t.blocked&&t.status!=='completed',overdue:!!t.due&&new Date(t.due).getTime()<referenceTime&&t.status!=='completed',soon:!!t.due&&new Date(t.due).getTime()>=referenceTime&&new Date(t.due).getTime()<=referenceTime+48*3600000&&t.status!=='completed',review:t.status==='awaiting_acceptance'}}
/** Map a percentage to the demo progress hue. */
export const progressColor=(n:number)=>n<50?`hsl(${Math.round(n*.85)},65%,46%)`:`hsl(${Math.round(42+(n-50)*1.6)},45%,40%)`;
/** Mix the progress color with theme ink for readable text. */
export const progressTextColor=(n:number)=>`color-mix(in srgb, ${progressColor(n)}, var(--progress-ink) 35%)`;
/** Create an unread synthetic message with a fresh ID and local timestamp. */
export function message(title:string,content:string,category='任务',task?:string,record?:string):Message{return{id:uid(),title,content,category,task,record,at:clock(),read:false,pinned:false,deleted:false}}
/** Build a fresh synthetic database for the local demonstration workbench. */
export function seed():DB{return {version:2,tasks:initialTasks.map(/** Transform this item into the corresponding view or data value. */ (t,i)=>({...t,person:t.person==='p4'?'p2':t.person,progress:i===5?50:t.progress,version:1,attachments:[],created:`2026-11-0${Math.max(2,8-i)}`,push:i===1?'failed':i===2?'pending':'sent',history:[{at:'11/07 09:30',before:null,after:20,note:'开始整理现场资料，之前的百分比未记录。',attachments:[]},{at:'11/08 14:30',before:20,after:i===5?50:t.progress,note:t.result||'按计划推进，已更新当前进展。',attachments:[]}],reviews:i===5?[{at:'11/07 17:30',decision:'验收通过',reason:'成果符合要求。保留员工提交的实际进度 50%。',attachments:[]}]:[]})),messages:[message('林知远提交成果','完成 B 区配电设备巡检','成果','A1-1024'),message('陈悦更新进度','协调冷却系统检修窗口 · 等待备件到货','进度','A1-1023'),message('陈悦回复确认请求','现场会议安排已落实','回复','A1-1021'),message('林知远已接收任务','设备维护台账整理','接收','A1-1020')],notifications:[message('录音待选择负责人','“小陈”匹配到多个候选，请核对接收人。','人员歧义',undefined,'r2'),message('指令尚未下派','检修计划缺少明确期限，请核对。','待核对',undefined,'r3'),message('录音处理完成','设备巡检已下派到工作台；外部通知仍在等待投递。','处理状态','A1-1024','r1')],recordings:[{id:'r1',title:'B 区设备巡检安排',text:'请林知远完成 B 区设备巡检，提交检查清单。',at:'11/08 09:20',state:'assigned',deleted:false,links:['A1-1024'],version:1,source:'合成语音样例'},{id:'r2',title:'检修窗口协调',text:'请小陈协调一下检修窗口，不设截止时间。',at:'11/08 14:32',state:'ambiguous',deleted:false,links:[],version:1,source:'合成语音样例'},{id:'r3',title:'明日检修计划',text:'请陈悦整理明日检修计划。',at:'11/08 14:50',state:'review',deleted:false,links:[],version:1,source:'合成语音样例'},{id:'r4',title:'已删除的演示录音',text:'请周明更新维护记录。',at:'11/07 10:00',state:'review',deleted:true,links:[],version:1,source:'合成语音样例'}],drafts:[{id:'d1',record:'r3',text:'请陈悦整理明日检修计划。',actions:[{id:uid(),title:'整理明日检修计划',person:'p2',kind:'执行任务',due:'',noDue:false,linked:''}]}],receipts:{},audit:[]}}
export type Failure='normal'|'offline'|'forbidden'|'conflict'|'unknown';
/** Persist a demo database with keyed receipts and controllable failure scenarios. */
export class LocalAdapter {
 key:string;db:DB;failure:Failure='normal';
 /** Load the account-specific demo database or fall back to fresh synthetic records. */
 constructor(account:string){this.key='a1-leader-v2:'+account;try{const raw=JSON.parse(localStorage.getItem(this.key)||'null');this.db=raw?.version===2?raw:seed()}catch{this.db=seed()}}
 /** Apply a demo mutation once per key, including unknown outcomes after persistence. */
 async commit(key:string,label:string,apply:(d:DB)=>void){await new Promise(/** Start the asynchronous operation and settle through its completion callbacks. */ r=>setTimeout(r,250));if(this.db.receipts[key])return this.db;
 if(this.failure==='offline')throw Error('网络不可用，输入已保留，请恢复连接后重试。');if(this.failure==='forbidden')throw Error('403：当前操作权限不足。你仍保持登录，可以返回查看其他内容。');if(this.failure==='conflict')throw Error('409：任务版本已变化，未覆盖原记录。请读取最新内容后重新核对。');
 // Store the mutation and receipt together before simulating an unknown response.
 const next=structuredClone(this.db);apply(next);next.receipts[key]=label;next.audit.unshift(clock()+' · '+label);localStorage.setItem(this.key,JSON.stringify(next));this.db=next;if(this.failure==='unknown')throw Error('结果尚未核实。请查询原请求回执，不要重复提交。');return next;}
 /** Return the current demo database only when the requested receipt exists. */
 receipt(key:string){return this.db.receipts[key]?this.db:null}
 /** Remove the saved demo database and replace memory state with fresh seed records. */
 reset(){localStorage.removeItem(this.key);this.db=seed()}
}
/** Return a demo task only if its version matches the expected version. */
export const assertVersion=(db:DB,id:string,version:number)=>{const t=db.tasks.find(/** Match the requested item using its identity or selection fields. */ t=>t.id===id);if(!t||t.version!==version)throw Error('409：版本已变化，请重新读取。');return t};
/** Open the demo media database and create its file store on first use. */
function blobDB():Promise<IDBDatabase>{return new Promise(/** Start the asynchronous operation and settle through its completion callbacks. */ (resolve,reject)=>{const r=indexedDB.open('a1-leader-v2-local-media',1);r.onupgradeneeded=/** Return the current derived value for the enclosing operation. */ ()=>r.result.createObjectStore('files');r.onsuccess=/** Resolve the pending promise for the enclosing operation. */ ()=>resolve(r.result);r.onerror=/** Reject the pending promise for the enclosing operation. */ ()=>reject(r.error)})}
/** Store local attachment bytes and return generated metadata. */
export async function saveBlob(blob:Blob,name:string):Promise<Attachment>{const db=await blobDB();const id=uid();await new Promise<void>(/** Start the asynchronous operation and settle through its completion callbacks. */ (resolve,reject)=>{const t=db.transaction('files','readwrite');t.objectStore('files').put(blob,id);t.oncomplete=/** Resolve the pending promise for the enclosing operation. */ ()=>{db.close();resolve()};t.onerror=/** Reject the pending promise for the enclosing operation. */ ()=>{db.close();reject(t.error)}});return{id,name,size:blob.size,type:blob.type}}
/** Read local attachment bytes or return undefined for a missing ID. */
export async function readBlob(id:string):Promise<Blob|undefined>{const db=await blobDB();return new Promise(/** Start the asynchronous operation and settle through its completion callbacks. */ (resolve,reject)=>{const t=db.transaction('files','readonly').objectStore('files').get(id);t.onsuccess=/** Resolve the pending promise for the enclosing operation. */ ()=>{db.close();resolve(t.result)};t.onerror=/** Reject the pending promise for the enclosing operation. */ ()=>{db.close();reject(t.error)}})}
