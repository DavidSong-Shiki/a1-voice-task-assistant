/**
 * Test departure-resolution helpers and unified API departure-case passthrough.
 * Esbuild loads pure helpers with synthetic cases, members, snapshots, and API responses.
 * Resolved cases, unauthorized actions, and invalid reassignment targets must be rejected.
 */
import {build} from 'esbuild';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
const component=await readFile('src/departure-resolution.tsx','utf8');
const source=component.split('export function DepartureResolution')[0].replace(/^import .*;$/gm,'');
const code=await build({stdin:{contents:source,loader:'tsx'},bundle:true,write:false,platform:'node',format:'esm'});
const {resolutionText,resolutionBody,eligiblePeople}=await import('data:text/javascript;base64,'+Buffer.from(code.outputFiles[0].text).toString('base64'));
const c={id:'case-1',episode_id:'dep_123456789abc',status:'pending',role:'assignee',departed_member:{id:'old',name:'周帆'},departed_at:null,resolution:null};
const snap={case:c,task_version:7,actions:['cancel_archive','reassign']};
assert.equal(resolutionText(c),'周帆 已离职，这件事还没完成');
assert.equal(resolutionText({...c,status:'revoked'}),'离职已撤销，无需处理');
assert.equal(resolutionText({...c,status:'resolved',resolution:{action:'cancel_archive'}}),'已结束并归档');
assert.equal(resolutionText({...c,status:'resolved',resolution:{action:'reassign',target:{name:'小林'}}}),'已换给 小林 继续');
const cancel=resolutionBody(snap,'cancel_archive');
assert.deepEqual(Object.keys(cancel).sort(),['action','case_id','idempotency_key','version']);
assert.equal(cancel.case_id,'case-1');assert.equal(cancel.version,7);
assert.equal(resolutionBody(snap,'reassign','new').target_id,'new');
assert.notEqual(resolutionBody(snap,'cancel_archive').idempotency_key,cancel.idempotency_key);
assert.throws(/** Attempt an invalid resolution and require the surrounding assertion to observe rejection. */()=>resolutionBody(snap,'reassign','old'),/其他可派成员/);
assert.throws(/** Attempt an invalid resolution and require the surrounding assertion to observe rejection. */()=>resolutionBody(snap,'reassign'),/其他可派成员/);
assert.throws(/** Attempt an invalid resolution and require the surrounding assertion to observe rejection. */()=>resolutionBody({...snap,case:{...c,status:'resolved'}},'cancel_archive'),/状态已变化/);
assert.throws(/** Attempt an invalid resolution and require the surrounding assertion to observe rejection. */()=>resolutionBody({...snap,actions:[]},'cancel_archive'),/状态已变化/);
assert.deepEqual(eligiblePeople([{id:'old',assignable:true},{id:'no',assignable:false},{id:'unknown'},{id:'new',assignable:true}],'old').map(/** Extract task or member identifiers for ordered result assertions. */p=>p.id),['new']);
const unified=await build({stdin:{contents:"export * from './src/unified-api.ts';",resolveDir:process.cwd(),loader:'ts'},bundle:true,write:false,platform:'node',format:'esm'});
const {allUnifiedTasks,readUnifiedTask}=await import('data:text/javascript;base64,'+Buffer.from(unified.outputFiles[0].text).toString('base64'));
const departure_case={id:'case-1',status:'pending',role:'assignee',departed_member_name:'周帆'};
const task={id:'task-1',version:2,relationship:'sent',departure_case};
const api={api:/** Return the synthetic API contract used by this validation scenario. */async path=>path==='/api/v1/tasks'?{contract_version:'tasks.v1',complete:true,revision:'r1',items:[task],total:1}:{contract_version:'tasks.v1',item:task}};
assert.deepEqual((await allUnifiedTasks(api))[0].departure_case,departure_case);
assert.deepEqual((await readUnifiedTask(api,'task-1')).departure_case,departure_case);
assert.throws(/** Attempt an invalid resolution and require the surrounding assertion to observe rejection. */()=>resolutionBody({...snap,actions:['cancel_archive']},'reassign','new'),/状态已变化/);
assert.match(component,/snapshot\.actions\.includes\('reassign'\)\&\&<Button/);
assert.match(component,/e\.code==='TASK_ALREADY_CLOSED'\)setError\('任务已结束，无需再处理'\)/);
assert.match(component,/e\.code==='LINKED_REQUEST_REASSIGN_UNSUPPORTED'\)setError\('关联汇报请求只能结束并归档'\)/);
console.log('departure-resolution pure functions + unified departure_case passthrough: PASS');
