import {build} from 'esbuild';
import assert from 'node:assert/strict';
const code=await build({entryPoints:['src/unified-api.ts'],bundle:true,write:false,platform:'node',format:'esm'});
const {allUnifiedTasks,listUnifiedTasks,readUnifiedTask}=await import('data:text/javascript;base64,'+Buffer.from(code.outputFiles[0].text).toString('base64'));
const sent=Array.from({length:205},(_,i)=>({id:'sent-'+i,version:1,title:'任务 '+i,status:'open',kind:'execution',assignee:{id:'other'},no_due:true}));
const got={id:'received-1',version:2,title:'收到任务',status:'in_progress',assignee:{id:'self'},progress_percent:12};
const report={id:'report-1',version:1,title:'汇报',due_at:'2020-01-01T00:00:00Z',status:'open',request_kind:'report',assignee:{id:'self'}};
let pages=[];
const api={employeeId:'self',leaderId:'leader-self',api:async path=>{
 if(path.endsWith('/revision'))return {revision:'stable'};
 if(path.startsWith('/api/v1/leader/tasks?')){const p=Number(new URL('http://local'+path).searchParams.get('page'));pages.push(p);return {items:sent.slice((p-1)*100,p*100),total:205,page:p,page_size:100};}
 if(path==='/api/v1/employee/tasks')return {items:[got],complete:true,total:1};
 if(path==='/api/v1/employee/requests')return {items:[report],complete:true,total:1};
 throw Error(path);
}};
assert.equal((await allUnifiedTasks(api)).length,207);assert.deepEqual(pages,[1,2,3]);
const received=await listUnifiedTasks(api,new URLSearchParams({relationship:'received',page_size:'20'}));
assert.equal(received.total,2);assert.deepEqual(received.items.find(v=>v.id==='report-1').attention,['overdue']);assert.equal(received.items.find(v=>v.id==='report-1').status,'pending_reply');
assert.equal((await listUnifiedTasks(api,new URLSearchParams({relationship:'sent',page:'11',page_size:'20'}))).items.length,5);
let count=0;const changed={...api,api:async path=>path.endsWith('/revision')?{revision:String(count++)}:api.api(path)};
await assert.rejects(()=>allUnifiedTasks(changed),/变化/);
const wrong={...api,employeeId:'other'};await assert.rejects(()=>allUnifiedTasks(wrong),/无法核对/);
console.log('Complete pagination, relationship filters, request mapping, revision fence and actor binding passed');
