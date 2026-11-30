/**
 * Employee task page opened from the directory and workload overview.
 * Filters the supplied task snapshot using the shared employee status categories.
 * Loading and read failures must remain visible rather than appearing as empty task lists.
 */
import {useLayoutEffect,useRef} from 'react';
import {ArrowLeft} from 'lucide-react';
import {TaskRows,type Task,type Target} from './formal-data';
import {employeeTaskCategory,employeeCategories} from './EmployeeOverview';
/** Render one employee task snapshot with status filters and read recovery. */
export function EmployeePage({name,department,tasks,status,onStatus,back,open,loading,error,retry}:{name:string;department?:string;tasks?:Task[];status:string;onStatus:(status:string)=>void;back:()=>void;open:(target:Target)=>void;loading?:boolean;error?:string;retry:()=>void}){
 const filters=useRef<HTMLElement>(null);
 useLayoutEffect(/** Synchronize browser state for EmployeePage with the current dependencies. */ ()=>{const nav=filters.current;const selected=nav?.querySelector<HTMLElement>('[aria-pressed=true]');if(nav&&selected){nav.scrollLeft=Math.max(0,selected.offsetLeft-nav.offsetLeft-nav.clientWidth/2+selected.clientWidth/2);}},[status]);
 const rows=tasks??[];
 const tabs=[{key:'all',label:'全部',color:'var(--ui-muted)'},...employeeCategories];
 const visible=status==='all'?rows:rows.filter(/** Test the entry against the EmployeePage selection condition. */ t=>employeeTaskCategory(t)===status);
 return <section className="employee-page" aria-label="员工任务页面">
  <header className="employee-page-header"><span className="avatar employee-page-avatar">{name.slice(-2)}</span><div><h2>{name}</h2><p>{department||'当前可见任务'}{tasks?` · ${rows.length} 项任务`:''}</p></div><button className="employee-page-back" onClick={back}><ArrowLeft size={16}/>返回</button></header>
  <nav ref={filters} className="employee-page-filters" aria-label="员工任务状态">{tabs.map(/** Render one list entry in EmployeePage. */ t=><button key={t.key} aria-pressed={status===t.key} onClick={/** Select the requested task status. */ ()=>onStatus(t.key)}><i style={{background:t.color}}/>{t.label}<span>{tasks?(t.key==='all'?rows.length:rows.filter(/** Test the entry against the EmployeePage selection condition. */ row=>employeeTaskCategory(row)===t.key).length):'—'}</span></button>)}</nav>
  {error?<div className="error-banner" role="alert">{error}<button onClick={retry}>重新读取</button></div>:loading?<div className="quiet-empty" role="status">正在读取员工任务…</div>:<><div className="employee-page-list-label">{tabs.find(/** Test the entry against the EmployeePage selection condition. */ t=>t.key===status)?.label??'全部'}任务<span>{visible.length} 项</span></div>{visible.length?<TaskRows items={visible} open={open}/>:<div className="employee-page-empty"><strong>暂无{status==='all'?'':tabs.find(/** Test the entry against the EmployeePage selection condition. */ t=>t.key===status)?.label}任务</strong><p>可以切换状态查看该员工的其他任务。</p>{status!=='all'&&<button onClick={/** Select the requested task status. */ ()=>onStatus('all')}>查看全部任务</button>}</div>}</>}
 </section>;
}
