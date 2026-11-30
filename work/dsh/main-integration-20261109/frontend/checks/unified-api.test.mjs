/**
 * Test unified task snapshots, detail routing, history paging, and archive operations.
 * Bundled API helpers run against synthetic responses and request-recording API fakes.
 * Reject invalid contracts and preserve authorization errors, versions, and idempotency keys.
 */
import {build} from 'esbuild';
import assert from 'node:assert/strict';
const code=await build({stdin:{contents:"export * from './src/unified-api.ts';\nexport {ApiError} from './src/formal-api.ts';",resolveDir:process.cwd(),sourcefile:'check.ts',loader:'ts'},bundle:true,write:false,platform:'node',format:'esm'});
const {allUnifiedTasks,listUnifiedScope,filterUnifiedTasks,readUnifiedTask,listUnifiedHistoryPage,mergeUnifiedTasks,listArchivePrompts,archiveEmployeeTask,dismissArchivePrompt,ApiError}=await import('data:text/javascript;base64,'+Buffer.from(code.outputFiles[0].text).toString('base64'));

const sent={id:'sent-1',version:1,title:'发出任务',status:'open',kind:'execution',assignee:{id:'other'},sent_by_me:true,no_due:true};
const received={id:'received-1',version:2,title:'收到任务',status:'in_progress',assignee:{id:'self'},progress_percent:12};
const report={id:'report-1',version:1,title:'汇报',due_at:'2020-01-01T00:00:00Z',status:'open',request_kind:'report',assignee:{id:'self'}};
const snapshot={contract_version:'tasks.v1',complete:true,revision:'stable',items:[{...sent,relationship:'sent'},{...received,relationship:'received'},{...report,kind:'report',status:'pending_reply',relationship:'received'}],total:3};

/** Return an API fake that records requested paths before delegating to the handler. */
function mock(paths,handler){
  const api={employeeId:'self',leaderId:'leader-self',api:/** Record the requested API path and return its synthetic contract response. */async (path)=>{paths.push(path);return handler(path);}};
  return api;
}
{
  const paths=[];const api=mock(paths,/** Validate the requested path and return the synthetic unified snapshot. */async path=>{assert.equal(path,'/api/v1/tasks');return snapshot;});
  const all=await allUnifiedTasks(api);
  assert.deepEqual(paths,['/api/v1/tasks']);
  assert.deepEqual(all.map(/** Extract task or member identifiers for ordered result assertions. */t=>t.id).sort(),['received-1','report-1','sent-1']);
  assert.deepEqual(all.map(/** Extract task relationships for contract assertions. */t=>t.relationship),['sent','received','received']);
  assert.deepEqual(all.map(/** Extract task statuses for contract assertions. */t=>t.status),['open','in_progress','pending_reply']);
  assert.equal(filterUnifiedTasks(all,new URLSearchParams({relationship:'received'})).total,2);
  assert.equal(filterUnifiedTasks(all,new URLSearchParams({relationship:'sent'})).total,1);
  for(const bad of [{...snapshot,complete:false},{...snapshot,total:4},{...snapshot,revision:1},{...snapshot,items:[snapshot.items[0],snapshot.items[0],snapshot.items[2]]},{...snapshot,items:[{...snapshot.items[0],relationship:'other'},...snapshot.items.slice(1)]}]){
    await assert.rejects(/** Invoke the API helper with invalid fixture data and require rejection. */()=>allUnifiedTasks(mock([],/** Return the malformed contract used to verify response validation. */async()=>bad)),/任务快照无法核对/);
  }
}
for(const scope of ['active','history']){
  const paths=[];
  const items=await listUnifiedScope(mock(paths,/** Return the complete synthetic unified snapshot. */async()=>snapshot),scope);
  assert.deepEqual(paths,['/api/v1/tasks?scope='+scope]);
  assert.deepEqual(items,snapshot.items);
}
{
  const paths=[];const api=mock(paths,/** Return a synthetic task-detail contract for identity and routing assertions. */async()=>({contract_version:'tasks.v1',item:snapshot.items[0]}));
  const value=await readUnifiedTask(api,'sent-1');
  assert.deepEqual(paths,['/api/v1/tasks/sent-1']);
  assert.deepEqual(value,snapshot.items[0]);
}
for(const hint of [{relationship:'sent',sent_by_me:true},{relationship:'received',kind:'execution'},{relationship:'received',kind:'report'},{relationship:'received',kind:'confirmation'},{relationship:'received',kind:'query'}]){
  const paths=[];const api=mock(paths,/** Return a synthetic task-detail contract for identity and routing assertions. */async()=>({contract_version:'tasks.v1',item:snapshot.items[0]}));
  await readUnifiedTask(api,'sent-1',undefined,hint);
  assert.deepEqual(paths,['/api/v1/tasks/sent-1']);
}
{
  const paths=[];const failure=new ApiError(401,'UNAUTHORIZED','unauthorized');
  const api=mock(paths,/** Throw the original authorization failure for propagation checks. */async()=>{throw failure;});
  await assert.rejects(/** Read a task through the unauthorized API fake and require the original error to propagate. */()=>readUnifiedTask(api,'received-1'),/** Require the original error object to be propagated unchanged. */error=>error===failure);
  assert.deepEqual(paths,['/api/v1/tasks/received-1']);
}
{
  const paths=[];const api=mock(paths,/** Reject with a synthetic not-found error for detail fallback checks. */async()=>{throw new ApiError(404,'NOT_FOUND','not found');});
  await assert.rejects(/** Invoke the API helper with invalid fixture data and require rejection. */()=>readUnifiedTask(api,'missing'),/任务记录无法读取/);
  assert.deepEqual(paths,['/api/v1/tasks/missing']);
}
{
  const paths=[];const api=mock(paths,/** Return a synthetic task-detail contract for identity and routing assertions. */async()=>({contract_version:'tasks.v1',item:sent}));
  await assert.rejects(/** Invoke the API helper with invalid fixture data and require rejection. */()=>readUnifiedTask(api,'other'),/任务记录无法读取/);
  assert.deepEqual(paths,['/api/v1/tasks/other']);
}
{
  const paths=[];
  const oldSent={...sent,id:'sent-old',status:'completed',completed_at:'2026-10-01T08:00:00Z'};
  const oldReceived={...received,id:'received-old',status:'completed',completed_at:'2026-10-03T08:00:00Z'};
  const oldRequest={...report,id:'request-old',status:'completed',completed_at:'2026-10-02T08:00:00Z'};
  const api=mock(paths,/** Return paged synthetic tasks and requests for the requested legacy API path. */async path=>{
    if(path.startsWith('/api/v1/leader/tasks?'))return {items:[oldSent],total:25,page:1,page_size:20};
    if(path.startsWith('/api/v1/employee/tasks?'))return {items:[oldReceived],has_more:true,next_created:'2026-10-03T08:00:00Z',next_id:'received-old'};
    if(path.startsWith('/api/v1/employee/requests?'))return {items:[oldRequest],has_more:false};
    throw Error(path);
  });
  const first=await listUnifiedHistoryPage(api,{leaderPage:1},undefined,20,{q:'合同',status:'completed'});
  assert.deepEqual(first.items.map(/** Extract task or member identifiers for ordered result assertions. */t=>t.id),['received-old','request-old','sent-old']);
  assert.equal(first.hasMore,true);
  assert.deepEqual(first.cursor,{leaderPage:2,tasks:{created:'2026-10-03T08:00:00Z',id:'received-old'},requests:null});
  assert.ok(paths[0].includes('page=1'));
  assert.ok(paths[0].includes('&q='+encodeURIComponent('合同'))&&paths[0].includes('&status=completed'));
  assert.ok(paths[1].includes('limit=20')&&paths[1].includes('&q='+encodeURIComponent('合同'))&&paths[1].includes('&status=completed'));
  assert.ok(!paths[1].includes('after_created'));
  // A later page can refresh an existing task; deduplication must keep the newer payload.
  const merged=mergeUnifiedTasks([{...oldSent,id:'dup',title:'旧标题'}],[{...oldSent,id:'dup',title:'新标题'}]);
  assert.equal(merged.length,1);assert.equal(merged[0].title,'新标题');
  const secondPaths=[];
  const full={...oldSent,id:'sent-mid',completed_at:'2026-10-04T08:00:00Z'};
  const secondApi=mock(secondPaths,/** Return paged synthetic tasks and requests for the requested legacy API path. */async path=>{
    if(path.startsWith('/api/v1/leader/tasks?'))return {items:[full],total:25,page:2,page_size:20};
    if(path.startsWith('/api/v1/employee/tasks?')){assert.ok(path.includes('after_created=2026-10-03T08%3A00%3A00Z')&&path.includes('after_id=received-old'));return {items:[],has_more:false};}
    if(path.startsWith('/api/v1/employee/requests?'))return {items:[],has_more:false};
    throw Error(path);
  });
  const next=await listUnifiedHistoryPage(secondApi,{leaderPage:2,tasks:{created:'2026-10-03T08:00:00Z',id:'received-old'},requests:null},undefined,20,{q:'合同',status:'completed'});
  assert.deepEqual(next.items.map(/** Extract task or member identifiers for ordered result assertions. */t=>t.id),['sent-mid']);assert.equal(next.hasMore,false);assert.equal(next.cursor.leaderPage,null);
  const ignored=[];
  const ignoredApi=mock(ignored,/** Return paged synthetic tasks and requests for the requested legacy API path. */async path=>{
    if(path.startsWith('/api/v1/leader/tasks?'))return {items:[],total:0,page:1,page_size:20};
    if(path.startsWith('/api/v1/employee/'))return {items:[],has_more:false};
    throw Error(path);
  });
  await listUnifiedHistoryPage(ignoredApi,{leaderPage:1},undefined,20,{status:'pending_reply'});
  assert.ok(!ignored[0].includes('status='));
}
{
  // Archive prompt DTOs must omit private fields even when the server fixture includes them.
  const promptId='b3000001-1111-4111-8111-111111111111';const promptItem={id:promptId,title:'核对东区设备清单',version:3,issuer:'林晨',issuer_id:'leader-1',accepted_at:'2026-11-12T15:00:00+08:00',completed_at:'2026-11-12T15:00:00+08:00',private_field:'must not pass'};
  const paths=[];const api={employeeId:'self',leaderId:'leader-self',api:/** Record the requested API path and return its synthetic contract response. */async (path)=>{paths.push(path);return {contract_version:'employee.v1',items:[promptItem],total:1,has_more:false};}};
  const page=await listArchivePrompts(api,undefined,80);
  assert.deepEqual(paths,['/api/v1/employee/archive-prompts?limit=50']);
  assert.deepEqual(Object.keys(page.items[0]).sort(),['accepted_at','completed_at','id','issuer','issuer_id','title','version']);
  assert.equal(page.items[0].id,promptId);assert.equal(page.total,1);assert.equal(page.has_more,false);
  for(const bad of [{...{contract_version:'employee.v1',items:[promptItem],total:1},contract_version:'leader.v2'},{contract_version:'employee.v1',items:[promptItem,promptItem],total:2},{contract_version:'employee.v1',items:[promptItem],total:0},{contract_version:'employee.v1',items:[{...promptItem,version:0}],total:1}]){
    await assert.rejects(/** Invoke the API helper with invalid fixture data and require rejection. */()=>listArchivePrompts({employeeId:'self',leaderId:'leader-self',api:/** Return the synthetic API contract used by this validation scenario. */async()=>bad},undefined,10),/待归档任务无法核对/);
  }
}
{
  const id='b3000001-1111-4111-8111-111111111111';let seen;
  const api={employeeId:'self',leaderId:'leader-self',api:/** Capture the mutation path and body and return the synthetic operation result. */async (path,body)=>{seen={path,body};return {contract_version:'employee.v1',archived:true,item:{id,version:4,archived:true}};}};
  const item=await archiveEmployeeTask(api,id,3,'archive-key');
  assert.equal(seen.path,'/api/v1/employee/tasks/'+id+'/archive');assert.deepEqual(seen.body,{version:3,idempotency_key:'archive-key'});
  assert.equal(item.id,id);assert.equal(item.archived,true);
  await assert.rejects(/** Invoke the API helper with invalid fixture data and require rejection. */()=>archiveEmployeeTask({employeeId:'self',leaderId:'leader-self',api:/** Return the synthetic API contract used by this validation scenario. */async()=>({contract_version:'employee.v1',archived:false,item:{id,version:4,archived:false}})},id,3,'archive-key'),/归档结果无法核对/);
  await assert.rejects(/** Invoke the API helper with invalid fixture data and require rejection. */()=>archiveEmployeeTask({employeeId:'self',leaderId:'leader-self',api:/** Return the synthetic API contract used by this validation scenario. */async()=>({contract_version:'employee.v1',archived:true,item:{id:'other',version:4,archived:true}})},id,3,'archive-key'),/归档结果无法核对/);
}
{
  const id='b3000001-1111-4111-8111-111111111111';let seen;
  const api={employeeId:'self',leaderId:'leader-self',api:/** Capture the mutation path and body and return the synthetic operation result. */async (path,body)=>{seen={path,body};return {contract_version:'employee.v1',dismissed:true,item:{id,version:4,archived:false}};}};
  await dismissArchivePrompt(api,id,3,'dismiss-key');
  assert.equal(seen.path,'/api/v1/employee/tasks/'+id+'/archive-prompt/dismiss');assert.deepEqual(seen.body,{version:3,idempotency_key:'dismiss-key'});
  await assert.rejects(/** Invoke the API helper with invalid fixture data and require rejection. */()=>dismissArchivePrompt({employeeId:'self',leaderId:'leader-self',api:/** Return the synthetic API contract used by this validation scenario. */async()=>({contract_version:'employee.v1',dismissed:false,item:{id}})},id,3,'dismiss-key'),/暂不提醒的结果无法核对/);
}
console.log('unified snapshot contract, relationship filters, detail hint order, history paging/dedupe/sort, 404 fallback and 401 propagation passed');
