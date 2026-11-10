import {calendarKey,labels,type Task} from './model';
import {OverviewScene} from './OverviewScene';
export function WorkOverview({tasks,partial,onStatus,stats}:{tasks:Task[],partial:boolean,onStatus:(s:string)=>void,stats:{name:string,value:number,action:()=>void}[]}){
 const days=Array.from({length:7},(_,i)=>{const d=new Date();d.setDate(d.getDate()-(6-i));const key=calendarKey(d),short=`${String(d.getMonth()+1).padStart(2,'0')}/${String(d.getDate()).padStart(2,'0')}`;return {label:new Intl.DateTimeFormat('zh-CN',{month:'numeric',day:'numeric'}).format(d),added:tasks.filter(t=>t.created===key).length,done:tasks.filter(t=>t.status==='completed'&&t.reviews.some(r=>r.decision==='验收通过'&&r.at.startsWith(short))).length}});
 return <OverviewScene {...{partial,onStatus,stats,days,labels}} total={tasks.length} count={status=>tasks.filter(task=>task.status===status).length} caption={'合成数据 · '+new Intl.DateTimeFormat('zh-CN',{month:'long',day:'numeric'}).format(new Date())}/>;
}
