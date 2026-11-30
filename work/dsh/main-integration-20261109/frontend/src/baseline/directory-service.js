/**
 * Version-bound directory adapter used by formal employee browsing.
 * Reads directory readiness, departments, paged employees, and scoped task details.
 * Reject superseded requests and roster or authorization changes across a snapshot.
 */
// Fixed contract: outputs/coordination/directory-sync-20261028/contract-v1.md.
/** Build a directory error carrying its machine-readable code. */
const unavailable=(code,message)=>Object.assign(Error(message),{code});
/** Validate and return roster and authorization revision identifiers. */
function versions(value){if(typeof value.roster_revision!=='string'||!value.roster_revision||!Number.isSafeInteger(value.authorization_revision)||value.authorization_revision<0)throw unavailable('DIRECTORY_NOT_READY','通讯录或下派授权版本尚未核实。');return{rosterRevision:value.roster_revision,authorizationRevision:value.authorization_revision};}
/** Create a directory reader pinned to a consistent authorization and roster snapshot. */
export function createDirectoryService(api,{flat=false}={}){
 let snapshot=null,status=null,generation=0;
 /** Encode defined directory query fields as URL parameters. */
 const params=(extra={})=>new URLSearchParams(Object.fromEntries(Object.entries(extra).filter(/** Test the entry against the createDirectoryService selection condition. */ ([,v])=>v!==undefined&&v!==null).map(/** Build one derived entry for createDirectoryService. */ ([k,v])=>[k,String(v)])));
 return {
  /** Refresh directory readiness and bind the current department snapshot. */
  async departments(){
   // A newer tree read invalidates every older page response, even if it finishes later.
   const ticket=++generation;snapshot=null;if(flat)return {items:[]};const latestStatus=await api('/api/v1/leader/directory/status');if(ticket!==generation)throw unavailable('DIRECTORY_REQUEST_SUPERSEDED','已使用更新的通讯录请求。');status=latestStatus;
   if(status.state!=='fresh')throw unavailable(status.state==='permission_unavailable'?'DIRECTORY_PERMISSION_UNAVAILABLE':status.state==='not_configured'?'DIRECTORY_NOT_READY':'DIRECTORY_STALE',status.state==='not_configured'?'通讯录尚未配置，暂不能浏览可下派员工。':status.state==='permission_unavailable'?'通讯录读取权限不可用，请核对授权。':'通讯录当前未就绪，请完成同步后重新读取。');
   const tree=await api('/api/v1/leader/departments');if(ticket!==generation)throw unavailable('DIRECTORY_REQUEST_SUPERSEDED','已使用更新的通讯录请求。');snapshot=versions(tree);
   return{items:tree.items||[],...snapshot};
  },
  /** Read an employee page while checking request generation and snapshot revisions. */
  async list({departmentId,includeDescendants=true,query,cursor,signal}){
   if(!snapshot&&!flat)throw unavailable('DIRECTORY_NOT_READY','请先重新读取部门和名单。');
   const ticket=generation,bound=cursor||{page:1,...snapshot};
   const q=params({q:query,department_id:flat?undefined:departmentId||undefined,include_descendants:flat?undefined:includeDescendants,page:bound.page,page_size:50,roster_revision:bound.rosterRevision,authorization_revision:bound.authorizationRevision});
   const result=await api('/api/v1/leader/employees?'+q,undefined,{signal});const current=versions(result);
   if(ticket!==generation||signal?.aborted)throw unavailable('DIRECTORY_REQUEST_SUPERSEDED','已使用更新的通讯录请求。');
   if(bound.rosterRevision&&(current.rosterRevision!==bound.rosterRevision||current.authorizationRevision!==bound.authorizationRevision))throw unavailable('DIRECTORY_VERSION_CHANGED','通讯录版本已变化，请重新读取。');
   if(flat)snapshot=current;
   return{items:result.items||[],total:result.total,...current,nextCursor:result.has_more?{page:result.page+1,...current}:null,synthetic:flat?result.simulation===true:status?.simulation===true};
  },
  /** Read employee tasks only when revisions and owner visibility scope match. */
  async detail(id){
   if(!snapshot)throw unavailable('DIRECTORY_NOT_READY','请先重新读取员工名单。');
   const q=params({roster_revision:snapshot.rosterRevision,authorization_revision:snapshot.authorizationRevision});
   const result=await api('/api/v1/leader/employees/'+encodeURIComponent(id)+'?'+q);const current=versions(result);
   if(current.rosterRevision!==snapshot.rosterRevision||current.authorizationRevision!==snapshot.authorizationRevision)throw unavailable('DIRECTORY_VERSION_CHANGED','通讯录版本已变化，请重新读取。');
   if(result.tasks?.scope!=='created_by_current_owner')throw unavailable('DIRECTORY_TASK_SCOPE_INVALID','无法核实任务可见范围，未显示员工任务。');
   return{employee:result.employee,tasks:result.tasks.items||[],...current};
  }
 };
}
