// UI view models are supplied by an adapter; this module owns no API routes.
const element=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
const action=(text,fn,cls='secondary')=>{const n=element('button',text,cls);n.type='button';n.onclick=fn;return n;};
export function mergeEmployees(previous,incoming){
 const map=new Map();
 for(const employee of [...previous,...incoming]){
  if(typeof employee.id!=='string'||!employee.id||employee.assignable!==true)continue;
  const old=map.get(employee.id);
  if(old&&old.name!==employee.name)throw Error('员工名单数据不一致，请重新读取。');
  const departments=new Map([...(old?.departments||[]),...(employee.departments||[])].map(d=>[d.id,d]));
  map.set(employee.id,{...old,...employee,departments:[...departments.values()]});
 }
 return [...map.values()];
}
export function mountAssignableEmployees(container,{service,flat=false,onSelect,canSelectRecipient,onAuthError=()=>{},onRecipientInvalid=()=>{}}){
 const root=element('section',undefined,'employees-view');root.setAttribute('aria-label','可下派员工');container.append(root);
 const heading=element('div',undefined,'employees-heading');heading.append(element('h2','可下派员工'),element('p',flat?'搜索当前会话授权的可下派人员。':'按部门浏览或搜索姓名，查看当前可下派的员工。','meta'));
 const source=element('p','','employees-source');source.setAttribute('role','status');
 const tools=element('div',undefined,'employees-tools'),searchLabel=element('label','搜索姓名'),search=element('input');search.type='search';search.placeholder='输入员工姓名';search.autocomplete='off';searchLabel.append(search);
 const refresh=action('重新读取',()=>activate());tools.append(searchLabel,refresh);
 const scopeLabel=element('label',undefined,'employees-scope'),scopeToggle=element('input'),scopeText=element('span','包含当前部门及全部子部门');scopeToggle.type='checkbox';scopeToggle.checked=true;scopeLabel.hidden=true;scopeLabel.append(scopeToggle,scopeText);tools.append(scopeLabel);
 const layout=element('div',undefined,'employees-layout'),departments=element('nav',undefined,'employees-departments');departments.setAttribute('aria-label','按部门浏览');
 const mobileNavigation=element('section',undefined,'employees-mobile-navigation'),breadcrumbs=element('nav',undefined,'department-breadcrumbs'),childDepartments=element('div',undefined,'department-children'),mobileHeading=element('div',undefined,'department-children-heading'),back=action('返回上级部门',()=>{const parent=departmentItems.find(d=>d.id===selectedDepartment)?.parent_id;selectDepartment(parent||'');},'department-back');back.hidden=true;breadcrumbs.setAttribute('aria-label','当前部门路径');mobileHeading.append(element('h3','直属子部门'),back);mobileNavigation.append(breadcrumbs,mobileHeading,childDepartments);
 const results=element('section',undefined,'employees-results'),resultTitle=element('h3','全部员工'),count=element('p','','meta'),message=element('p','','employees-message'),list=element('div',undefined,'employee-list'),more=action('加载更多员工',()=>loadEmployees(true));
 message.setAttribute('role','status');results.append(resultTitle,count,message,list,more);if(flat){layout.style.gridTemplateColumns='minmax(0,1fr)';mobileNavigation.hidden=true;}else layout.append(departments);layout.append(results);
 const detailPane=element('section',undefined,'employee-detail');detailPane.hidden=true;detailPane.setAttribute('aria-label','员工详情');
  root.append(heading,source,tools,mobileNavigation,layout,detailPane);
 let alive=true,active=false,request=0,detailRequest=0,searchTimer=null,selectedDepartment='',departmentItems=[],items=[],cursor=null,snapshot=null,loading=false,controller=null,includeDescendants=true,total=null;
 const expandedDepartments=new Set();
 const current=n=>alive&&active&&n===request;
 function invalidateDetail(){detailRequest++;detailPane.replaceChildren();detailPane.hidden=true;}
 function errorText(error){return ({DIRECTORY_NOT_CONFIGURED:'通讯录尚未配置，暂不能浏览可下派员工。',DIRECTORY_NOT_READY:'通讯录尚未就绪，请完成同步后重新读取。',DIRECTORY_STALE:'通讯录已过期或尚未完成同步，请重新核对名单。',DIRECTORY_PERMISSION_UNAVAILABLE:'通讯录读取权限不可用，请核对授权。',NOT_FOUND:'该员工当前不可见或不可下派，请重新读取名单。',DIRECTORY_EXPIRED:'通讯录已过期，请等待重新同步后继续。',ASSIGNMENT_SCOPE_NOT_CONFIGURED:'本人下派范围尚未配置。',DIRECTORY_VERSION_CHANGED:'通讯录版本已变化，请重新读取。',ROSTER_VERSION_CONFLICT:'通讯录版本已变化，请重新读取。'})[error.code]||error.message||'员工名单读取失败，请重新读取。';}
 function fail(error,id=null){
  if(error.status===401){deactivate();onAuthError(error);return;}
  const scopeChanged=error.status===403||['DIRECTORY_VERSION_CHANGED','ROSTER_VERSION_CONFLICT','DIRECTORY_PERMISSION_UNAVAILABLE','DIRECTORY_STALE','DIRECTORY_EXPIRED','ASSIGNMENT_SCOPE_NOT_CONFIGURED'].includes(error.code);
  if(scopeChanged){
   invalidateDetail();items=[];cursor=null;snapshot=null;total=null;departmentItems=[];
   departments.replaceChildren();breadcrumbs.replaceChildren();childDepartments.replaceChildren();back.hidden=true;scopeLabel.hidden=true;
   source.textContent='名单或下派权限待重新核验。';search.disabled=true;refresh.disabled=false;
   onRecipientInvalid(null);message.textContent=errorText(error);renderEmployees();return;
  }
  if(id&&error.status===404){items=items.filter(employee=>employee.id!==id);total=null;onRecipientInvalid(id);renderEmployees();}
  message.textContent=errorText(error);
 }
 function pathFor(id){const byId=new Map(departmentItems.map(d=>[d.id,d]));const current=byId.get(id);if(Array.isArray(current?.path)&&current.path.length)return current.path;const result=[],seen=new Set();let d=current;while(d&&!seen.has(d.id)){seen.add(d.id);result.unshift({id:d.id,name:d.name});d=byId.get(d.parent_id);}return result;}
 function tags(employee){const group=element('span',undefined,'employee-department-tags');for(const d of employee.departments||[]){const path=Array.isArray(d.path)&&d.path.length?d.path:pathFor(d.id);group.append(element('span',path.length?path.map(p=>p.name).join(' / '):d.name||'未命名部门','employee-department-tag'));}if(!group.children.length)group.append(element('span','未提供部门','meta'));return group;}
 function countText(d){const direct=Number.isSafeInteger(d.direct_employee_count)?`直属 ${d.direct_employee_count}`:'',subtree=Number.isSafeInteger(d.subtree_employee_count)?`含子级 ${d.subtree_employee_count}`:'';return[direct,subtree].filter(Boolean).join(' · ');}
 function renderEmployees(){
  list.replaceChildren();
  for(const employee of items){const row=action('',()=>openEmployee(employee.id),'employee-row');row.append(element('strong',employee.name||'未提供姓名'),tags(employee),element('span','查看详情 →','employee-row-action'));list.append(row);}
  count.textContent=`已显示 ${items.length}${Number.isSafeInteger(total)?' / 共 '+total:''} 位员工（去重）${cursor?'，还有更多':''}`;
  more.hidden=!cursor;more.disabled=loading;
  if(!loading&&!items.length&&!message.textContent)message.textContent=search.value.trim()?'没有符合姓名和部门条件的可下派员工。':'当前部门暂无可下派员工。';
 }
 function renderDepartments(){
  if(flat)return;
  const scroll=departments.scrollTop||0;departments.replaceChildren();const all=action('全部员工',()=>selectDepartment(''));all.setAttribute('aria-pressed',String(!selectedDepartment));departments.append(all);
  const children=new Map();for(const d of departmentItems){const parent=d.parent_id||'';if(!children.has(parent))children.set(parent,[]);children.get(parent).push(d);}
  const visited=new Set();
  const append=(d,depth)=>{if(visited.has(d.id))return;visited.add(d.id);const row=element('div',undefined,'department-tree-row');row.style.setProperty('--department-depth',String(Math.min(depth,6)));const descendants=children.get(d.id)||[];
   if(descendants.length){const arrow=action(expandedDepartments.has(d.id)?'⌄':'›',()=>{expandedDepartments.has(d.id)?expandedDepartments.delete(d.id):expandedDepartments.add(d.id);renderDepartments();},'department-expand');arrow.setAttribute('aria-label',(expandedDepartments.has(d.id)?'收起':'展开')+d.name+'的子部门');arrow.setAttribute('aria-expanded',String(expandedDepartments.has(d.id)));row.append(arrow);}else row.append(element('span','','department-arrow-space'));
   const b=action(d.name||'未命名部门',()=>selectDepartment(d.id),'department-option');b.setAttribute('aria-pressed',String(selectedDepartment===d.id));const counts=countText(d);if(counts)b.append(element('small',counts,'department-count'));row.append(b);departments.append(row);if(expandedDepartments.has(d.id))for(const child of descendants)append(child,depth+1);
  };
  const ids=new Set(departmentItems.map(d=>d.id));const roots=departmentItems.filter(d=>!d.parent_id||!ids.has(d.parent_id));for(const d of roots)append(d,0);departments.scrollTop=scroll;
  breadcrumbs.replaceChildren(action('全部员工',()=>selectDepartment('')));const path=pathFor(selectedDepartment);for(const part of path){const separator=element('span','>');separator.setAttribute('aria-hidden','true');const crumb=action(part.name,()=>selectDepartment(part.id));if(part.id===selectedDepartment)crumb.setAttribute('aria-current','page');breadcrumbs.append(separator,crumb);}
  childDepartments.replaceChildren();const immediate=selectedDepartment?children.get(selectedDepartment)||[]:roots;for(const child of immediate){const b=action(child.name,()=>selectDepartment(child.id),'department-child');const counts=countText(child);if(counts)b.append(element('small',counts,'department-count'));b.append(element('span','›','department-forward'));childDepartments.append(b);}if(!immediate.length)childDepartments.append(element('p','当前部门没有直属子部门。','meta'));
  back.hidden=!selectedDepartment;
  scopeLabel.hidden=!selectedDepartment;scopeToggle.disabled=!selectedDepartment;scopeText.textContent=!selectedDepartment?'全部员工（按员工标识去重）':includeDescendants?'包含当前部门及全部子部门':'仅当前部门直属员工';
 }
 function selectDepartment(id){selectedDepartment=id;for(const ancestor of pathFor(id).slice(0,-1))expandedDepartments.add(ancestor.id);resultTitle.textContent=id?(departmentItems.find(d=>d.id===id)?.name||'所选部门'):'全部员工';renderDepartments();loadEmployees(false);}
 async function loadEmployees(append=false){
  if(!alive||!active||append&&(!cursor||loading))return;
  const n=++request;controller?.abort();controller=new AbortController();const signal=controller.signal;
  loading=true;more.disabled=true;source.textContent='正在核验当前通讯录与下派范围…';message.textContent='正在读取可下派员工…';invalidateDetail();
  if(!append){items=[];cursor=null;snapshot=null;total=null;renderEmployees();}
  try{
   const result=await service.list({departmentId:selectedDepartment,includeDescendants,query:search.value.trim(),cursor:append?cursor:null,signal});if(!current(n))return;
   if(!result.rosterRevision||!(typeof result.authorizationRevision==='string'&&result.authorizationRevision||Number.isSafeInteger(result.authorizationRevision)&&result.authorizationRevision>=0))throw Error('员工名单版本尚未核实，请重新读取。');
   const revision=result.rosterRevision+'|'+result.authorizationRevision;
   if(append&&snapshot!==revision){items=[];cursor=null;snapshot=null;throw Object.assign(Error('通讯录版本已变化，请重新读取。'),{code:'ROSTER_VERSION_CONFLICT'});}
   const nextItems=mergeEmployees(append?items:[],result.items||[]);snapshot=revision;items=nextItems;cursor=result.nextCursor||null;total=Number.isSafeInteger(result.total)?result.total:null;message.textContent='';
   source.textContent=result.synthetic?'合成通讯录演练 · 不代表真实通讯录已接通':'通讯录与下派范围已由服务端核验';
  }catch(error){if(!current(n))return;items=[];cursor=null;source.textContent='本次读取未完成，名单状态待核实。';fail(error);}finally{if(current(n)){loading=false;renderEmployees();}}
 }
 async function openEmployee(id){
  if(!active||!alive)return;const n=++detailRequest,view=request;detailPane.hidden=false;detailPane.replaceChildren(element('p','正在读取员工详情…','meta'));
  const valid=()=>alive&&active&&n===detailRequest&&view===request;
  try{
   const detail=await service.detail(id);if(!valid())return;
   if(detail.employee?.id!==id||detail.employee.assignable!==true)throw Error('该员工当前不可下派，请重新读取名单。');
   const employee=detail.employee;detailPane.replaceChildren();
   detailPane.append(action('返回员工列表',()=>invalidateDetail()),element('h3',employee.name||'员工详情'),tags(employee),element('p','这里只显示本人有权查看的未完成和待验收任务。','meta'));
   const statuses={open:'待处理',in_progress:'进行中',returned:'已退回',awaiting_acceptance:'待验收'};
   const tasks=(detail.tasks||[]).filter(t=>Object.hasOwn(statuses,t.status));
   if(!tasks.length)detailPane.append(element('p','暂无本人有权查看的未完成或待验收任务。','meta'));
   for(const task of tasks){const row=element('article',undefined,'employee-task');row.append(element('strong',task.title||'未提供标题'),element('p',statuses[task.status],'meta'));detailPane.append(row);}
   if(canSelectRecipient()){
    const choose=action('预选此人为录音接收人',async()=>{if(choose.disabled||!valid())return;choose.disabled=true;try{const fresh=await service.detail(id);if(!valid()||!canSelectRecipient())return;if(fresh.employee?.id!==id||fresh.employee.assignable!==true||!fresh.rosterRevision||fresh.authorizationRevision===null||fresh.authorizationRevision===undefined)throw Error('该员工当前不可下派，请刷新后核对。');onSelect({employee:fresh.employee,rosterRevision:fresh.rosterRevision,authorizationRevision:fresh.authorizationRevision});}catch(error){if(valid()){fail(error,id);if(valid()&&error.status!==404)detailPane.append(element('p',errorText(error),'employees-message'));else if(valid())invalidateDetail();}}finally{if(valid())choose.disabled=false;}},'employee-assign');detailPane.append(choose);
   }else{
    detailPane.append(element('p','可在「录音与指令」的人工补充指令中填写该员工姓名，再核对负责人。','meta'));
   }
   detailPane.scrollIntoView?.({block:'start',behavior:'auto'});
  }catch(error){if(!valid())return;fail(error,id);if(!valid())return;detailPane.replaceChildren(element('p',errorText(error),'employees-message'),action('重新读取详情',()=>openEmployee(id)));}
 }
 async function activate(){
  active=true;const n=++request;controller?.abort();invalidateDetail();items=[];cursor=null;list.replaceChildren();count.textContent='';departments.replaceChildren();breadcrumbs.replaceChildren();childDepartments.replaceChildren();back.hidden=true;departments.inert=true;search.disabled=true;scopeToggle.disabled=true;refresh.disabled=true;source.textContent='正在核验当前通讯录与下派范围…';message.textContent='正在读取部门…';
  try{const result=await service.departments();if(!current(n))return;departmentItems=result.items||[];if(selectedDepartment&&!departmentItems.some(d=>d.id===selectedDepartment)){selectedDepartment='';resultTitle.textContent='全部员工';}renderDepartments();departments.inert=false;search.disabled=false;refresh.disabled=false;await loadEmployees(false);}catch(error){if(current(n)){refresh.disabled=false;source.textContent='本次读取未完成，名单状态待核实。';fail(error);}}
 }
 function deactivate(){active=false;request++;controller?.abort();clearTimeout(searchTimer);invalidateDetail();}
 search.oninput=()=>{clearTimeout(searchTimer);request++;controller?.abort();invalidateDetail();items=[];cursor=null;list.replaceChildren();count.textContent='';message.textContent='正在搜索…';searchTimer=setTimeout(()=>loadEmployees(false),250);};
 scopeToggle.onchange=()=>{includeDescendants=scopeToggle.checked;renderDepartments();loadEmployees(false);};
 return {activate,deactivate,destroy(){alive=false;deactivate();root.remove();}};
}
