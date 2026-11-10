// Pure synthetic UI projection only; these filters never enforce server permissions.
const normalize=value=>String(value||'').trim().toLocaleLowerCase('zh-CN');
const match=(values,query)=>{const q=normalize(query);return !q||normalize(values.filter(v=>typeof v==='string').join(' ')).includes(q);};
export function attentionReasons(task,now=Date.now()){
 if(Array.isArray(task.attention)&&task.attention.length)return [...new Set(task.attention)];
 if(task.status==='completed')return[];
 const reasons=[];if(['reported','active','set','blocked','legacy_unresolved'].includes(task.current_blockers?.state))reasons.push('blocked');
 if(task.due_at&&!task.no_due){const remaining=new Date(task.due_at).getTime()-now;if(Number.isFinite(remaining)){if(remaining<0)reasons.push('overdue');else if(remaining<=172800000)reasons.push('due_soon');}}
 if(task.status==='awaiting_acceptance')reasons.push('awaiting_acceptance');return [...new Set(reasons)];
}
export function searchTasks(tasks,query){return tasks.filter(t=>match([t.title,t.content,t.description,t.current_blockers?.text,...(t.progress||[]).flatMap(p=>[p.content,p.artifact]),...(t.command_history||[]).flatMap(h=>[h.content,h.text,h.after?.title]),...(t.reviews||[]).map(r=>r.reason)],query));}
export function filterTasks(tasks,filter,now=Date.now()){return filter==='attention'?tasks.filter(t=>attentionReasons(t,now).length):filter?tasks.filter(t=>t.status===filter):tasks;}
export function searchMessages(messages,query){return messages.filter(m=>match([m.title,m.text,m.content],query));}
export function convergeSelection(selected,visible){const ids=new Set(visible.map(m=>m.id));for(const id of selected)if(!ids.has(id))selected.delete(id);return selected;}

export const progressColor=value=>{const colors=[[198,40,40],[155,116,0],[22,132,71]],i=value<=50?0:1,f=(value-i*50)/50;return 'rgb('+colors[i].map((v,k)=>Math.round(v+(colors[i+1][k]-v)*f)).join(',')+')';};
