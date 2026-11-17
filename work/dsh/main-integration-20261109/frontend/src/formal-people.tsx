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
const number=(value:number)=>value.toLocaleString('zh-CN');
function paths(person:Employee){return person.departments?.map(d=>Array.isArray(d.path)?d.path.map(p=>p.name).join(' / '):d.path||d.name)??(person.department?[person.department]:[]);}
function Avatar({name}:{name:string}){return <span className="people-avatar" aria-hidden="true">{Array.from(name).slice(-2).join('')||<Users size={18}/>}</span>;}
function Skeleton(){return <div className="people-skeleton" role="status" aria-label="正在读取成员"><span className="people-sr">正在读取成员…</span>{Array.from({length:5},(_,i)=><div className="people-placeholder" aria-hidden="true" key={i}><i/><span><b/><b/></span></div>)}</div>;}
function DepartmentBranch({item,items,selected,onSelect}:{item:Department;items:Department[];selected:string;onSelect:(id:string)=>void}){
 const [expanded,setExpanded]=useState(false);
 const children=items.filter(d=>d.parent_id===item.id);
 return <li><div className={`people-tree-row ${selected===item.id?'is-selected':''}`}>{children.length>0&&<button className="people-disclosure" aria-label={`${expanded?'收起':'展开'}${item.name}`} aria-expanded={children.length?expanded:undefined} onClick={()=>setExpanded(v=>!v)}><ChevronRight size={14} style={{transform:expanded?'rotate(90deg)':undefined}} aria-hidden="true"/></button>}<button className="people-department" aria-current={selected===item.id?'true':undefined} onClick={()=>onSelect(item.id)} title={item.name}><Folder size={16} aria-hidden="true"/><span>{item.name}</span><small>{number(item.subtree_employee_count??0)}</small></button></div>{expanded&&<ul>{children.map(d=><DepartmentBranch key={d.id} item={d} items={items} selected={selected} onSelect={onSelect}/>)}</ul>}</li>;
}
export function PeopleDirectory({api,session,tick,refresh,open,restricted,employeeId,onClose,snapshot,employeeStatus,onEmployeeStatus}:PeopleProps){
 const [department,setDepartment]=useState('');
 const [descendants,setDescendants]=useState(true);
 const [query,setQuery]=useState('');
 const [cursor,setCursor]=useState<Cursor|null>(null);
 const flat=session.user.access_scope==='delegated_owner_recipient'||restricted;
 const service=useMemo(()=>createDirectoryService(api.api,{flat}),[api,flat]);
 const treeRequest=useRef<{tick:number;service:typeof service;promise:Promise<{items:Department[]}>}>();
 function loadTree(){if(treeRequest.current?.tick!==tick||treeRequest.current.service!==service)treeRequest.current={tick,service,promise:service.departments()};return treeRequest.current.promise;}
 const tree=useLoad('tree'+tick+flat,loadTree);
 const scope=JSON.stringify([tick,department,descendants,query,flat]);
 const accumulated=useRef<{scope:string;items:Employee[]}>({scope:'',items:[]});
 const list=useLoad(JSON.stringify([scope,cursor]),async signal=>{
  await loadTree();
  const page=await service.list({departmentId:department,includeDescendants:descendants,query,cursor,signal}) as People;
  if(signal.aborted)return page;
  const previous=cursor&&accumulated.current.scope===scope?accumulated.current.items:[];
  const items=[...new Map([...previous,...page.items].map(p=>[p.id,p])).values()];
  accumulated.current={scope,items};return {...page,items};
 });
 const detail=useLoad((employeeId??'')+':'+tick+flat,async signal=>{
  if(!employeeId)return null;
  await loadTree();if(flat)await service.list({query,includeDescendants:true,signal});
  const result=await service.detail(employeeId) as {employee:Employee;tasks:Task[]};
  if(result.employee?.id!==employeeId)throw Error('员工资料与当前成员不一致');return result;
 });
 const workload=useMemo(()=>employeeTaskRows((snapshot.value?.tasks??[]).filter(t=>t.assignee?.id)),[snapshot.value]);
 const workById=useMemo(()=>new Map(workload.map(row=>[row.id,row])),[workload]);
 const items=tree.value?.items??[];
 const selected=items.find(d=>d.id===department);
 const crumbs:Department[]=[];let current=selected;
 while(current&&!crumbs.some(d=>d.id===current!.id)){crumbs.unshift(current);current=items.find(d=>d.id===current?.parent_id);}
 const select=(id:string)=>{setDepartment(id);setCursor(null);};
 const retry=()=>{setCursor(null);refresh();};
 const changeQuery=(value:string)=>{setQuery(value);setCursor(null);};
 if(employeeId){const tasks=snapshot.value?.tasks.filter(t=>t.assignee?.id===employeeId);const person=detail.value?.employee;return <div className="people-detail"><EmployeePage name={person?.name||tasks?.[0]?.assignee?.name||'员工'} department={person?paths(person).join(' · '):undefined} tasks={tasks} status={employeeStatus} onStatus={onEmployeeStatus} back={onClose} open={open} loading={(!snapshot.value&&!snapshot.error)||(!detail.value&&!detail.error)} error={detail.error||snapshot.error} retry={refresh}/></div>;}
 return <div className="people-page">
  <div className="people-search"><Search size={19} aria-hidden="true"/><input name="employee-search" autoComplete="off" aria-label="搜索员工姓名" placeholder="搜索员工姓名…" value={query} maxLength={100} onChange={e=>changeQuery(e.target.value)}/>{query&&<button aria-label="清除成员搜索" onClick={()=>changeQuery('')}><X size={18} aria-hidden="true"/></button>}<button aria-label="刷新组织目录" onClick={retry}><RefreshCw size={18} aria-hidden="true"/></button></div>
  <div className="people-directory-state">{!tree.error&&!tree.value?<Skeleton/>:<Read state={tree} retry={retry}>{data=><div className={`people-directory ${flat?'is-flat':''}`}>
   {!flat&&<aside className="people-sidebar" aria-label="部门导航"><h3>组织部门</h3><button className="people-company" aria-current={!department?'true':undefined} onClick={()=>select('')}><Users size={17} aria-hidden="true"/>全公司</button><ul>{data.items.filter(d=>!d.parent_id).map(d=><DepartmentBranch key={d.id} item={d} items={data.items} selected={department} onSelect={select}/>)}</ul></aside>}
   <section className="people-roster" aria-label="成员目录">
    {!flat&&<div className="people-mobile-departments"><nav aria-label="部门面包屑"><button onClick={()=>select('')} aria-current={!department?'page':undefined}>全公司</button>{crumbs.map(d=><span key={d.id}><ChevronRight size={14} aria-hidden="true"/><button onClick={()=>select(d.id)} aria-current={department===d.id?'page':undefined}>{d.name}</button></span>)}</nav><div className="people-chips" aria-label="子部门">{data.items.filter(d=>department?d.parent_id===department:!d.parent_id).map(d=><button key={d.id} onClick={()=>select(d.id)} title={d.name}><Folder size={15} aria-hidden="true"/><span>{d.name}</span><small>{number(d.subtree_employee_count??0)}</small></button>)}</div></div>}
    <div className="people-roster-heading"><div><h3 title={selected?.name}>{selected?.name||'全部成员'}</h3><p aria-live="polite">{list.value?`当前范围 ${number(list.value.total)} 人 · 按人员身份去重`:'正在读取成员…'}</p></div>{!flat&&<label onKeyDown={e=>{if(e.key===' '||e.key==='Enter'){e.preventDefault();setDescendants(v=>!v);setCursor(null);}}} className="people-switch" onClick={e=>{if(!(e.target as HTMLElement).closest('[role="switch"]')){setDescendants(v=>!v);setCursor(null);}}}>包含子部门<Switch checked={descendants} onChange={v=>{setDescendants(v);setCursor(null);}} aria-label="包含子部门" tabIndex={0}/></label>}</div>
    {!list.error&&!list.value?<Skeleton/>:<Read state={list} retry={retry}>{people=><>{!people.items.length?<div className="people-empty"><Users size={28} aria-hidden="true"/><h4>{query?'搜索无结果':'当前范围没有成员'}</h4><p>{query?'换个姓名试试，或清除搜索查看成员。':'可以切换部门，或包含子部门后再查看。'}</p>{query&&<button onClick={()=>changeQuery('')}>清除搜索</button>}</div>:<ul className="people-rows">{people.items.map(person=>{const row=workById.get(person.id),dept=paths(person);return <li key={person.id}><button className="people-person" onClick={()=>open({kind:'employee',id:person.id})}><Avatar name={person.name||'未命名'}/><span className="people-person-info"><strong title={person.name}>{person.name}</strong><span className="people-path" title={dept.join(' · ')}>{dept[0]||'暂无部门'}{dept.length>1&&<b> +{dept.length-1}</b>}</span><span className="people-tags">{person.assignable===false&&<small>仅目录可见</small>}{person.account_activated===false&&<small>未激活</small>}</span></span><span className="people-row-work">{snapshot.error?<small>工作量不可用</small>:!snapshot.value?<small>工作量读取中…</small>:row?<><span>进行中 <b>{number(row.active)}</b></span>{!!row.counts.overdue&&<span className="people-overdue">逾期 <b>{number(row.counts.overdue)}</b></span>}</>:<small>暂无任务</small>}</span><ChevronRight className="people-row-arrow" size={16} aria-hidden="true"/></button></li>;})}</ul>}
     <footer className="people-pagination" aria-live="polite">{people.nextCursor?<button onClick={()=>setCursor(people.nextCursor)}>加载更多 <span>已显示 {number(people.items.length)} / {number(people.total)}</span><ChevronDown size={16} aria-hidden="true"/></button>:people.items.length>0?<span>已显示全部 {number(people.total)} 位成员</span>:null}</footer>
    </>}</Read>}
   </section>
  </div>}</Read>}</div>
 </div>;
}
