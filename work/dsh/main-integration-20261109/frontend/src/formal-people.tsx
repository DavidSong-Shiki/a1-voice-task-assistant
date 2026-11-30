/**
 * Formal employee directory with department navigation and employee task detail.
 * Uses the versioned directory service and EmployeePage for scoped task browsing.
 * Reset paging after filter changes and preserve restricted assignment scope.
 */
import './people.css';
import {useMemo,useRef,useState} from 'react';
import {ChevronDown,ChevronRight,Folder,RefreshCw,Search,Users,X} from 'lucide-react';
import {Switch} from 'antd-mobile';
import {createDirectoryService} from './baseline/directory-service.js';
import {EmployeePage} from './EmployeePage';
import {employeeTaskRows} from './EmployeeOverview';
import {Read,useLoad,type Person,type Target,type Task} from './formal-data';
import type {FormalApi,Session} from './formal-api';

type Department={id:string;name:string;parent_id:string|null;subtree_employee_count?:number;direct_employee_count?:number};
type Employee=Person & {assignable?:boolean;account_activated?:boolean;departments?:{id:string;name:string;path:{id:string;name:string}[]|string}[]};
type Cursor={page:number;rosterRevision:string;authorizationRevision:number};
type People={items:Employee[];total:number;nextCursor:Cursor|null};
export type PeopleProps={api:FormalApi;session:Session;tick:number;refresh:()=>void;onCompose:()=>void;open:(target:Target)=>void;restricted:boolean;employeeId?:string;onClose:()=>void;canText:boolean;snapshot:{value?:{tasks:Task[]};error?:string};employeeStatus:string;onEmployeeStatus:(status:string)=>void};
/** Format a directory count using Chinese number grouping. */
const number=(value:number)=>value.toLocaleString('zh-CN');
/** Return readable department paths with a legacy department-name fallback. */
function paths(person:Employee){return person.departments?.map(/** Build one derived entry for paths. */ d=>Array.isArray(d.path)?d.path.map(/** Return the name field of this entry. */ p=>p.name).join(' / '):d.path||d.name)??(person.department?[person.department]:[]);}
/** Render the final two name characters or a generic employee icon. */
function Avatar({name}:{name:string}){return <span className="people-avatar" aria-hidden="true">{Array.from(name).slice(-2).join('')||<Users size={18}/>}</span>;}
/** Render an accessible loading placeholder for the current list. */
function Skeleton(){return <div className="people-skeleton" role="status" aria-label="正在读取成员"><span className="people-sr">正在读取成员…</span>{Array.from({length:5},/** Render one list entry in Skeleton. */ (_,i)=><div className="people-placeholder" aria-hidden="true" key={i}><i/><span><b/><b/></span></div>)}</div>;}
/** Render one expandable department node and its descendant branches. */
function DepartmentBranch({item,items,selected,onSelect}:{item:Department;items:Department[];selected:string;onSelect:(id:string)=>void}){
 const [expanded,setExpanded]=useState(false);
 const children=items.filter(/** Test the entry against the DepartmentBranch selection condition. */ d=>d.parent_id===item.id);
 return <li><div className={`people-tree-row ${selected===item.id?'is-selected':''}`}>{children.length>0&&<button className="people-disclosure" aria-label={`${expanded?'收起':'展开'}${item.name}`} aria-expanded={children.length?expanded:undefined} onClick={/** Update expanded from the current value or event. */ ()=>setExpanded(/** Derive the next expanded state from its previous value. */ v=>!v)}><ChevronRight size={14} style={{transform:expanded?'rotate(90deg)':undefined}} aria-hidden="true"/></button>}<button className="people-department" aria-current={selected===item.id?'true':undefined} onClick={/** Select this department or notification entry. */ ()=>onSelect(item.id)} title={item.name}><Folder size={16} aria-hidden="true"/><span>{item.name}</span><small>{number(item.subtree_employee_count??0)}</small></button></div>{expanded&&<ul>{children.map(/** Render one list entry in DepartmentBranch. */ d=><DepartmentBranch key={d.id} item={d} items={items} selected={selected} onSelect={onSelect}/>)}</ul>}</li>;
}
/** Browse versioned employees and open their scoped task snapshots. */
export function PeopleDirectory({api,session,tick,refresh,open,restricted,employeeId,onClose,snapshot,employeeStatus,onEmployeeStatus}:PeopleProps){
 const [department,setDepartment]=useState('');
 const [descendants,setDescendants]=useState(true);
 const [query,setQuery]=useState('');
 const [cursor,setCursor]=useState<Cursor|null>(null);
 const flat=session.user.access_scope==='delegated_owner_recipient'||restricted;
 const service=useMemo(/** Create the memoized value for PeopleDirectory. */ ()=>createDirectoryService(api.api,{flat}),[api,flat]);
 const treeRequest=useRef<{tick:number;service:typeof service;promise:Promise<{items:Department[]}>}>();
 /** Reuse the department read for the current service and refresh tick. */
 function loadTree(){if(treeRequest.current?.tick!==tick||treeRequest.current.service!==service)treeRequest.current={tick,service,promise:service.departments()};return treeRequest.current.promise;}
 const tree=useLoad('tree'+tick+flat,loadTree);
 const scope=JSON.stringify([tick,department,descendants,query,flat]);
 const accumulated=useRef<{scope:string;items:Employee[]}>({scope:'',items:[]});
 const list=useLoad(JSON.stringify([scope,cursor]),/** Read the department tree before requesting its employee snapshot. */ async signal=>{
  await loadTree();
  const page=await service.list({departmentId:department,includeDescendants:descendants,query,cursor,signal}) as People;
  if(signal.aborted)return page;
  const previous=cursor&&accumulated.current.scope===scope?accumulated.current.items:[];
  const items=[...new Map([...previous,...page.items].map(/** Build one derived entry for PeopleDirectory. */ p=>[p.id,p])).values()];
  accumulated.current={scope,items};return {...page,items};
 });
 const detail=useLoad((employeeId??'')+':'+tick+flat,/** Read the department tree before requesting its employee snapshot. */ async signal=>{
  if(!employeeId)return null;
  await loadTree();if(flat)await service.list({query,includeDescendants:true,signal});
  const result=await service.detail(employeeId) as {employee:Employee;tasks:Task[]};
  if(result.employee?.id!==employeeId)throw Error('员工资料与当前成员不一致');return result;
 });
 const workload=useMemo(/** Create the memoized value for PeopleDirectory. */ ()=>employeeTaskRows((snapshot.value?.tasks??[]).filter(/** Return the id field of this entry. */ t=>t.assignee?.id)),[snapshot.value]);
 const workById=useMemo(/** Create the memoized value for PeopleDirectory. */ ()=>new Map(workload.map(/** Build one derived entry for PeopleDirectory. */ row=>[row.id,row])),[workload]);
 const items=tree.value?.items??[];
 const selected=items.find(/** Test the entry against the PeopleDirectory selection condition. */ d=>d.id===department);
 const crumbs:Department[]=[];let current=selected;
 while(current&&!crumbs.some(/** Test the entry against the PeopleDirectory selection condition. */ d=>d.id===current!.id)){crumbs.unshift(current);current=items.find(/** Test the entry against the PeopleDirectory selection condition. */ d=>d.id===current?.parent_id);}
 /** Select a department and reset the employee cursor. */
 const select=(id:string)=>{setDepartment(id);setCursor(null);};
 /** Reset employee paging and request a fresh directory snapshot. */
 const retry=()=>{setCursor(null);refresh();};
 /** Update directory search text and reset the employee cursor. */
 const changeQuery=(value:string)=>{setQuery(value);setCursor(null);};
 if(employeeId){const tasks=snapshot.value?.tasks.filter(/** Test the entry against the PeopleDirectory selection condition. */ t=>t.assignee?.id===employeeId);const person=detail.value?.employee;return <div className="people-detail"><EmployeePage name={person?.name||tasks?.[0]?.assignee?.name||'员工'} department={person?paths(person).join(' · '):undefined} tasks={tasks} status={employeeStatus} onStatus={onEmployeeStatus} back={onClose} open={open} loading={(!snapshot.value&&!snapshot.error)||(!detail.value&&!detail.error)} error={detail.error||snapshot.error} retry={refresh}/></div>;}
 return <div className="people-page">
  <div className="people-search"><Search size={19} aria-hidden="true"/><input name="employee-search" autoComplete="off" aria-label="搜索员工姓名" placeholder="搜索员工姓名…" value={query} maxLength={100} onChange={/** Change the search text and reset paging. */ e=>changeQuery(e.target.value)}/>{query&&<button aria-label="清除成员搜索" onClick={/** Change the search text and reset paging. */ ()=>changeQuery('')}><X size={18} aria-hidden="true"/></button>}<button aria-label="刷新组织目录" onClick={retry}><RefreshCw size={18} aria-hidden="true"/></button></div>
  <div className="people-directory-state">{!tree.error&&!tree.value?<Skeleton/>:<Read state={tree} retry={retry}>{/** Render the loaded department snapshot and employee browsing controls. */ data=><div className={`people-directory ${flat?'is-flat':''}`}>
   {!flat&&<aside className="people-sidebar" aria-label="部门导航"><h3>组织部门</h3><button className="people-company" aria-current={!department?'true':undefined} onClick={/** Apply the selected file or department choice. */ ()=>select('')}><Users size={17} aria-hidden="true"/>全公司</button><ul>{data.items.filter(/** Test the entry against the PeopleDirectory selection condition. */ d=>!d.parent_id).map(/** Render one list entry in PeopleDirectory. */ d=><DepartmentBranch key={d.id} item={d} items={data.items} selected={department} onSelect={select}/>)}</ul></aside>}
   <section className="people-roster" aria-label="成员目录">
    {!flat&&<div className="people-mobile-departments"><nav aria-label="部门面包屑"><button onClick={/** Apply the selected file or department choice. */ ()=>select('')} aria-current={!department?'page':undefined}>全公司</button>{crumbs.map(/** Render one list entry in PeopleDirectory. */ d=><span key={d.id}><ChevronRight size={14} aria-hidden="true"/><button onClick={/** Apply the selected file or department choice. */ ()=>select(d.id)} aria-current={department===d.id?'page':undefined}>{d.name}</button></span>)}</nav><div className="people-chips" aria-label="子部门">{data.items.filter(/** Test the entry against the PeopleDirectory selection condition. */ d=>department?d.parent_id===department:!d.parent_id).map(/** Render one list entry in PeopleDirectory. */ d=><button key={d.id} onClick={/** Apply the selected file or department choice. */ ()=>select(d.id)} title={d.name}><Folder size={15} aria-hidden="true"/><span>{d.name}</span><small>{number(d.subtree_employee_count??0)}</small></button>)}</div></div>}
    <div className="people-roster-heading"><div><h3 title={selected?.name}>{selected?.name||'全部成员'}</h3><p aria-live="polite">{list.value?`当前范围 ${number(list.value.total)} 人 · 按人员身份去重`:'正在读取成员…'}</p></div>{!flat&&<label onKeyDown={/** Update descendants from the current control state. */ e=>{if(e.key===' '||e.key==='Enter'){e.preventDefault();setDescendants(/** Derive the next descendants state from its previous value. */ v=>!v);setCursor(null);}}} className="people-switch" onClick={/** Update descendants from the current control state. */ e=>{if(!(e.target as HTMLElement).closest('[role="switch"]')){setDescendants(/** Derive the next descendants state from its previous value. */ v=>!v);setCursor(null);}}}>包含子部门<Switch checked={descendants} onChange={/** Update descendants from the current control state. */ v=>{setDescendants(v);setCursor(null);}} aria-label="包含子部门" tabIndex={0}/></label>}</div>
    {!list.error&&!list.value?<Skeleton/>:<Read state={list} retry={retry}>{/** Render the scoped employee results or an explicit empty-search state. */ people=><>{!people.items.length?<div className="people-empty"><Users size={28} aria-hidden="true"/><h4>{query?'搜索无结果':'当前范围没有成员'}</h4><p>{query?'换个姓名试试，或清除搜索查看成员。':'可以切换部门，或包含子部门后再查看。'}</p>{query&&<button onClick={/** Change the search text and reset paging. */ ()=>changeQuery('')}>清除搜索</button>}</div>:<ul className="people-rows">{people.items.map(/** Build one derived entry for PeopleDirectory. */ person=>{const row=workById.get(person.id),dept=paths(person);return <li key={person.id}><button className="people-person" onClick={/** Navigate to the selected task, input, recording, or employee target. */ ()=>open({kind:'employee',id:person.id})}><Avatar name={person.name||'未命名'}/><span className="people-person-info"><strong title={person.name}>{person.name}</strong><span className="people-path" title={dept.join(' · ')}>{dept[0]||'暂无部门'}{dept.length>1&&<b> +{dept.length-1}</b>}</span><span className="people-tags">{person.assignable===false&&<small>仅目录可见</small>}{person.account_activated===false&&<small>未激活</small>}</span></span><span className="people-row-work">{snapshot.error?<small>工作量不可用</small>:!snapshot.value?<small>工作量读取中…</small>:row?<><span>进行中 <b>{number(row.active)}</b></span>{!!row.counts.overdue&&<span className="people-overdue">逾期 <b>{number(row.counts.overdue)}</b></span>}</>:<small>暂无任务</small>}</span><ChevronRight className="people-row-arrow" size={16} aria-hidden="true"/></button></li>;})}</ul>}
     <footer className="people-pagination" aria-live="polite">{people.nextCursor?<button onClick={/** Update cursor from the current value or event. */ ()=>setCursor(people.nextCursor)}>加载更多 <span>已显示 {number(people.items.length)} / {number(people.total)}</span><ChevronDown size={16} aria-hidden="true"/></button>:people.items.length>0?<span>已显示全部 {number(people.total)} 位成员</span>:null}</footer>
    </>}</Read>}
   </section>
  </div>}</Read>}</div>
 </div>;
}
