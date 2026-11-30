/**
 * Employee workload summary used by the workbench overview.
 * Groups only the supplied visible tasks and opens employee status filters through callbacks.
 * Overdue takes display priority for unfinished tasks without changing active task counts.
 */
import {useState} from 'react';
import {ChevronDown,Users} from 'lucide-react';
import type {Task} from './formal-data';

export const employeeCategories=[
  {key:'in_progress',label:'进行中',color:'#0a84ff'},
  {key:'overdue',label:'逾期',color:'#ff453a'},
  {key:'open',label:'待处理',color:'#98989b'},
  {key:'awaiting_acceptance',label:'待验收',color:'#bf5af2'},
  {key:'completed',label:'已完成',color:'#30d158'},
  {key:'deferred',label:'已延期',color:'#ff9f0a'},
  {key:'returned',label:'已退回',color:'#ff6482'},
  {key:'other',label:'其他',color:'#64748b'},
];
/** Return the display category, prioritizing overdue attention on unfinished tasks. */
export function employeeTaskCategory(task:Task){
 // Closed tasks cannot become overdue merely because their old deadline has passed.
 const closed=['completed','replied','cancelled','terminated'].includes(task.status);
 return !closed&&task.attention?.includes('overdue')?'overdue':task.status==='pending_reply'?'open':employeeCategories.some(/** Test the entry against the employeeTaskCategory selection condition. */ c=>c.key===task.status)?task.status:'other';
}
/** Group visible tasks by assignee and sort by active count, total, then name. */
export function employeeTaskRows(tasks:Task[]) {
  const rows=new Map<string,{id:string;name:string;total:number;active:number;counts:Record<string,number>}>();
  for(const task of tasks){
    const id=task.assignee?.id||'unassigned';
    let row=rows.get(id);
    if(!row){row={id,name:task.assignee?.name||'未指定成员',total:0,active:0,counts:{}};rows.set(id,row);}
    row.total++;
    if(task.status==='in_progress')row.active++;
    const key=employeeTaskCategory(task);
    row.counts[key]=(row.counts[key]??0)+1;
  }
  return [...rows.values()].sort(/** Compare entries for the display order used by employeeTaskRows. */ (a,b)=>b.active-a.active||b.total-a.total||a.name.localeCompare(b.name,'zh-CN'));
}
/** Render employee workload cards with status-specific navigation. */
export function EmployeeOverview({tasks,onEmployee,expanded,setExpanded}:{tasks?:Task[];onEmployee:(id:string,status?:string)=>void;expanded:boolean;setExpanded:(update:(value:boolean)=>boolean)=>void}){
  const rows=employeeTaskRows(tasks??[]);
  const visible=expanded?rows:rows.slice(0,5);
  const used=employeeCategories.filter(/** Test the entry against the EmployeeOverview selection condition. */ c=>rows.some(/** Test the entry against the EmployeeOverview selection condition. */ r=>r.counts[c.key]));
  return <section className="employee-overview employee-overview-cards" aria-label="员工概览">
    <div className="employee-overview-heading"><span className="employee-overview-title"><Users size={17} aria-hidden="true"/><strong>员工概览</strong></span><span className="employee-overview-summary">{tasks?`${rows.length} 位成员`:'读取中'}</span></div>
    <div className="employee-overview-content">
      <p className="employee-overview-caption">当前可见任务 · 按员工查看状态分布</p>
      {tasks===undefined?<p className="quiet-empty">正在读取任务…</p>:!rows.length?<p className="quiet-empty">暂无可展示的员工任务。</p>:<>
        <div className="employee-overview-legend">{used.map(/** Render one list entry in EmployeeOverview. */ c=><span key={c.key}><i style={{background:c.color}}/>{c.label}</span>)}</div>
        <div className="employee-overview-rows">{visible.map(/** Build one derived entry for EmployeeOverview. */ row=>{
          const description=employeeCategories.filter(/** Test the entry against the EmployeeOverview selection condition. */ c=>row.counts[c.key]).map(/** Build one derived entry for EmployeeOverview. */ c=>`${c.label} ${row.counts[c.key]} 项`).join('，');
          return <div className="employee-card" key={row.id}><div className="employee-overview-row">
            <button className="employee-person" aria-label={`查看${row.name}的全部任务`} onClick={/** Open this employee with the selected status filter. */ ()=>onEmployee(row.id)}><span className="employee-avatar" aria-hidden="true">{row.name.slice(-1)}</span><div className="employee-overview-name"><strong title={row.name}>{row.name}</strong><small>{row.total} 项任务</small></div></button>
            <div className="employee-status-bar" role="group" aria-label={`${row.name}：${description}`} title={description}>{employeeCategories.filter(/** Test the entry against the EmployeeOverview selection condition. */ c=>row.counts[c.key]).map(/** Render one list entry in EmployeeOverview. */ c=><button key={c.key} aria-label={`${row.name}，${c.label} ${row.counts[c.key]} 项`} onClick={/** Open this employee with the selected status filter. */ ()=>onEmployee(row.id,c.key)} style={{width:`${row.counts[c.key]/row.total*100}%`,background:c.color}}/>)}</div>
            <div className="employee-active-count"><strong>{row.active}</strong><small>项进行中</small></div>
          </div><div className="employee-card-foot"><span className={row.counts.overdue?'has-overdue':''}>{row.counts.overdue?`${row.counts.overdue} 项逾期待跟进`:'当前无逾期'}</span><span>{row.counts.awaiting_acceptance??0} 项待验收</span></div></div>;
        })}</div>
        {rows.length>5&&<button className="employee-show-more" aria-expanded={expanded} onClick={/** Update expanded from the current value or event. */ ()=>setExpanded(/** Derive the next expanded state from its previous value. */ v=>!v)}>{expanded?'收起，显示前 5 人':`展开更多员工（还有 ${rows.length-5} 人）`}<ChevronDown size={15} style={{transform:expanded?'rotate(180deg)':undefined}} aria-hidden="true"/></button>}
        <p className="employee-overview-note">色条按任务数量占比显示；逾期优先标红，右侧进行中数量包含其中的逾期任务。</p>
      </>}
    </div>
  </section>;
}
