/**
 * Serve the built workbench with in-memory task, recording, and directory fixtures.
 * Uses unifiedFixture and independentFixture for local interaction and manual previews.
 * Mock mutations and lost-response recovery must remain separate from real backend data.
 */
import {unifiedFixture} from './unified-fixture.mjs';
import {createServer} from 'node:http';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {resolve,extname,dirname,join} from 'node:path';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
import assert from 'node:assert/strict';
import {independentFixture} from './independent-fixture.mjs';

const manual=true;
const themePreference=process.argv.includes('--theme-preference');
const recovery=process.argv.includes('--recovery');
const recordingPolish=process.argv.includes('--recording-polish');
const design=process.argv.includes('--design');
const alignment=process.argv.includes('--alignment');
const progressContrast=process.argv.includes('--progress-contrast');
const editors=process.argv.includes('--editor-alignment');
const oldEditExit=process.argv.includes('--edit-exit-baseline');
const editExit=oldEditExit||process.argv.includes('--edit-exit');
const entryContract=process.argv.includes('--entry-contract');
const providerDetail=process.argv.includes("--provider-detail");
const useRecordingFixture=process.argv.includes('--recording-cancel')||process.argv.includes('--recording-delete')||providerDetail||manual||recordingPolish||design||alignment||editors||editExit;
const dist=resolve(dirname(fileURLToPath(import.meta.url)),process.argv.includes('--provider-baseline')?'../../leader-v2-recording-swipe-20261108/dist':oldEditExit
  ?'../../../outputs/handoff/leader-v2-release-20261108/production-overlay/context/dist'
  :'../dist');
const taskId='11111111-1111-4111-8111-111111111111';
const hiddenId='22222222-2222-4222-8222-222222222222';
const recId='33333333-3333-4333-8333-333333333333';
const owner={id:'contract-leader',name:'林晨',role:'leader',department:'测试目录'};
const binding='a'.repeat(64);
let actorBinding=binding;
const features={manual_text:true,simulated_tasks:true,recording:true,audio_upload:true,browser_recording:true,internal_attention_notifications:true,recording_management:useRecordingFixture,person_selection:useRecordingFixture};
const stamp='2026-11-08T10:00:00+08:00';
let task={id:taskId,version:4,title:'校对电力巡检',kind:'execution',status:'awaiting_acceptance',progress_percent:72,assignee:{id:'worker',name:'本地员工'},attention:['blocked'],progress:[{content:'发现机房巡检待核对'}],attachments:[]};
let record,reviewBody,expired=false,wrongRole=false,force401=false,uploads=0;
const requests=[];
const fixture=useRecordingFixture?independentFixture({task,recId,stamp,expanded:manual}):null;
const contrastTasks=[0,10,25,49,50,60,72,85,100].map(/** Build a task at the selected progress percentage for contrast sampling. */(progress_percent,index)=>({
  ...task,id:'contrast-'+index,title:'进度检查 '+progress_percent,progress_percent,created_at:stamp,
}));
const designTasks=['open','in_progress','in_progress','awaiting_acceptance','awaiting_acceptance','completed','returned','deferred'].map(/** Build a task at the selected status for visual coverage. */(status,index)=>({
  ...task,status,id:index===0?taskId:'design-row-'+index,created_at:`2026-11-0${Math.max(2,8-index)}T08:00:00+08:00`,
  attention:index<6?['blocked']:[],
  ...(status==='completed'&&{reviews:[{decision:'accept',updated_at:'2026-11-07T17:30:00+08:00'}]}),
}));
const editorTasks=Array.from({length:102},/** Build enough editor fixture tasks to exercise paging and exceptional rows. */(_,index)=>({...task,id:index===0?taskId:'editor-task-'+index,title:index===0?task.title:'对照事项 '+index,
  created_at:stamp,status:index===101?'awaiting_acceptance':'open',
  no_due:index===101,due_at:index===101?null:'2026-11-10T00:00:00+08:00',attention:index===0?['blocked']:index===1?['overdue']:index===2?['due_soon']:[],
}));
const currentDate=new Date();
const trendTime=new Date(currentDate.getTime()-3600000).toISOString();
const trendTasks=Array.from({length:102},/** Build a paged task fixture with one completed item for trend recovery checks. */(_,index)=>({...task,id:index===0?taskId:'trend-row-'+index,
  title:index===0?task.title:'巡检事项 '+index,created_at:trendTime,...(index===101&&{status:'completed',reviews:[{decision:'accept',updated_at:trendTime}]})}));
let trendState='complete',resumeWrites=0;
let directoryReady=editors||progressContrast||manual&&process.argv.includes('--directory-ready');
const readOnly=manual&&process.argv.includes('--read-only');
const recHash='f'.repeat(64);
const jobId='88888888-8888-4888-8888-888888888888';
let job={id:jobId,version:7,recording_id:recId,state:'pending',phase:'read',read_attempts:1,source:{audio_sha256:recHash},
  remote:{task_uuid:'original-job'},allowed_actions:{resume_read:true},retry:{allowed:true,kind:'read_only'}};
if(recovery)record={id:recId,version:3,title:'原转写录音',filename:'原录音.webm',created_at:stamp,sha256:recHash,asr_job_id:jobId,workflow:{state:'needs_attention'}};

const secondary=process.argv.includes('--secondary');
const writes=process.argv.includes('--writes');
const restricted=process.argv.includes('--restricted');
let checkedDraft={id:'draft-one',version:1,text:'手动核对查询与任务',state:'draft',actions:[
  {action_id:'action-execution',category:'execution',title:'跟进电力巡检',assignee_id:'worker',no_due:true},
  {action_id:'action-query',category:'query',title:'查询巡检进度',linked_task_id:taskId},
]};
let messageSent=false;
const editorDraft={...checkedDraft,id:'local-editor-draft',version:1,source_id:'editor-draft-fixture',source_type:'manual_text',created_at:stamp,text:'本地验收 · 待核对指令'};
const editorCompleted={...editorDraft,id:'local-editor-completed',version:2,state:'confirmed',text:'已核对巡检工作，保留当前工作台事项。',
  results:[{action_id:'action-execution',category:'execution',resource_kind:'task',resource_id:taskId,message:'模拟结果 · 已确认工作台事项'}]};
let createdEditorDraft;

const requestId='44444444-4444-4444-8444-444444444444';
const messageId='55555555-5555-4555-8555-555555555555';
const noticeId='66666666-6666-4666-8666-666666666666';
const confirmation={id:requestId,version:2,title:'确认巡检情况',kind:'confirmation',status:'completed',reply:{content:'发现异常细节',confirmation_outcome:'exception',outcome_recorded:true},attachments:[]};
let noticeRead=false,messagePinned=false;
const messages=/** Return the synthetic message snapshot with its current pin state and revision. */()=>({complete:true,total:1,revision:messagePinned?'r2':'r1',unread:1,items:[{id:messageId,title:'收到确认结果',text:'工作台事件',read:false,task_id:requestId,message_type:'task_request_replied',created_at:stamp,...(messagePinned&&{pinned_at:stamp})}]});
const sha=/** Return the SHA-256 hex digest used to bind fixture content or receipts. */value=>createHash('sha256').update(value).digest('hex');
/** Send the fixture response as JSON with the supplied status. */
function json(res,status,value){res.writeHead(status,{'Content-Type':'application/json'});res.end(JSON.stringify(value));}
const server=createServer(/** Serve built pages and synthetic API routes, returning fixture errors for unexpected failures. */async(req,res)=>{
  try{
    const url=new URL(req.url,'http://localhost');
    const path=url.pathname;
    if(path==='/'){res.writeHead(302,{Location:'/app/'});return res.end();}
    if(!path.startsWith('/api/')){
      const file=path==='/app/'?'index.html':path.replace(/^\/app\//,'');
      if(!/^(index\.html|assets\/[\w.-]+\.(js|css))$/.test(file)){res.writeHead(404);return res.end();}
      const type={'.html':'text/html','.js':'text/javascript','.css':'text/css'}[extname(file)];
      res.writeHead(200,{'Content-Type':type,...(file==='index.html'&&{'Set-Cookie':'__Host-a1_personal_csrf=local-contract; Secure; SameSite=Strict; Path=/'})});return res.end(await readFile(join(dist,file)));
    }
    const chunks=[];for await(const chunk of req)chunks.push(chunk);
    const raw=Buffer.concat(chunks);
    const body=req.headers['content-type']==='application/json'&&raw.length?JSON.parse(raw):undefined;
    requests.push({path,method:req.method,query:Object.fromEntries(url.searchParams),body});
    if(readOnly&&req.method!=='GET')return json(res,403,{error:{code:'MOCK_READ_ONLY'}});
    if(unifiedFixture({req,res,url,body,json}))return;
    if(fixture?.({req,res,url,raw,body,json}))return;
    if(path==='/api/v1/auth/session')return expired?json(res,401,{error:{code:'AUTH_REQUIRED'}}):json(res,200,{mode:'personal_pilot',user:wrongRole?{...owner,role:'employee'}:owner,features,actor_binding_sha256:actorBinding});
    if(path==='/api/v1/auth/config')return json(res,200,{mode:'personal_pilot',status:'stopped'});
    if(path==='/api/v1/auth/logout'){assert.equal(req.headers['x-csrf-token'],'local-contract');expired=true;return json(res,200,{state:'logged_out'});}
    if(path==='/api/v1/leader/config')return json(res,200,{contract_version:'leader.v2',runtime_mode:'personal_pilot',user:owner,scope:{visibility:'created_by_current_leader',...(restricted&&{assignment:'authorized_people_including_self'})},features,workflow:{instruction_update_enabled:true},recording:{allowed_mime_types:['audio/webm'],max_bytes:2000000}});
    if(path==='/api/v1/leader/overview')return force401?json(res,401,{error:{code:'AUTH_REQUIRED'}}):json(res,200,{counts:{execution:41,report:9,confirmation:5,blocked:2,overdue:3,due_soon:0,needs_review:2}});
    if(path==='/api/v1/leader/revision')return force401?json(res,401,{error:{code:'AUTH_REQUIRED'}}):json(res,200,{revision:'mock-revision'+(recovery?':'+trendState:'')});
    if(path==='/api/v1/leader/attention')return json(res,200,{items:editors?editorTasks.slice(0,3):progressContrast?contrastTasks:[task]});
    if((recovery||design||alignment||progressContrast||editors)&&path==='/api/v1/leader/tasks'){
      const size=Number(url.searchParams.get('page_size')),page=Number(url.searchParams.get('page'));
      const source=editors?editorTasks:progressContrast?contrastTasks:design||alignment?designTasks:trendTasks;
      let items=source.slice((page-1)*size,page*size);
      if(size===100&&page===2){
        if(trendState==='partial')items=[...items.slice(0,1),{...items[1],reviews:[]}];
        if(trendState==='duplicate')items=[trendTasks[0],items[1]];
      }
      return json(res,200,{items,total:source.length,page,page_size:size});
    }
    if(recovery&&path==='/api/v1/leader/transcription-jobs/'+jobId)return json(res,200,job);
    if(recovery&&path==='/api/v1/leader/transcription-jobs/'+jobId+'/resume-read'){
      assert.equal(req.headers['x-csrf-token'],'local-contract');assert.equal(body.version,7);assert.ok(body.idempotency_key);
      // Model a committed resume with a lost response; recovery must read state rather than repeat it.
      resumeWrites++;job={...job,version:8,state:'queued',allowed_actions:{resume_read:false}};return json(res,503,{error:{code:'MOCK_RESPONSE_LOST'}});
    }
    if(path==='/api/v1/leader/tasks')return json(res,200,{items:[task],total:41,page:Number(url.searchParams.get('page')),page_size:20});
    if(path==='/api/v1/leader/tasks/'+hiddenId)return json(res,404,{error:{code:'NOT_FOUND'}});
    if(path==='/api/v1/leader/tasks/'+requestId)return json(res,200,confirmation);
    if(path==='/api/v1/leader/tasks/'+taskId+'/messages'){
      assert.equal(req.headers['x-csrf-token'],'local-contract');
      assert.equal(body.version,4);assert.equal(body.kind,'supplemental_instruction');assert.equal(body.content,'请核对本地回执');assert.ok(body.idempotency_key);messageSent=true;
      return json(res,200,{contract_version:'leader-task-message.v1',state:'committed',task_id:taskId,kind:body.kind,idempotency_key:body.idempotency_key,event_id:'mock-event',message_id:'mock-message',in_app_state:'persisted',push:{state:'accepted'}});
    }
    if(path==='/api/v1/leader/tasks/'+taskId)return json(res,200,task);
    if(path==='/api/v1/leader/attachments/capabilities')return json(res,200,{enabled:false});
    if(path==='/api/v1/demo-mvp/tasks/'+taskId+'/review'){
      assert.equal(req.headers['x-csrf-token'],'local-contract');
      assert.equal(body.version,4);assert.equal(body.decision,'accept');assert.ok(body.idempotency_key);
      // Commit the review before returning an error so the client must query its receipt.
      reviewBody=body;task={...task,version:5,status:'completed'};
      return json(res,503,{error:{code:'MOCK_RESPONSE_LOST'}});
    }
    if(path==='/api/v1/leader/tasks/'+taskId+'/review-receipts/'+reviewBody?.idempotency_key){
      // The receipt digest binds the recovered result to the original sorted request payload.
      const hash=sha(JSON.stringify(Object.fromEntries(Object.entries(reviewBody).sort())));
      return json(res,200,{contract_version:'review-receipt.v1',task_id:taskId,idempotency_key:reviewBody.idempotency_key,state:'committed',request_sha256:hash,response:task});
    }
    if(path==='/api/v1/leader/messages')return json(res,200,messages());
    if(path==='/api/v1/leader/messages/bulk'){
      assert.equal(req.headers['x-csrf-token'],'local-contract');
      assert.deepEqual(body.ids,[messageId]);assert.equal(body.revision,'r1');assert.equal(body.action,'pin');messagePinned=true;return json(res,200,messages());
    }
    if(alignment&&path==='/api/v1/leader/notifications'){
      const cursor=url.searchParams.get('cursor');
      const row=cursor?{id:noticeId,task_id:taskId,task_title:'跨页巡检提醒'}:{id:'notice-one',task_id:taskId,task_title:'其他工作提醒'};
      return json(res,200,{items:[{...row,read:false,occurred_at:stamp}],unread_count:2,revision:10,next_cursor:cursor?null:'notice-page-2'});
    }
    if(path==='/api/v1/leader/push/status')return json(res,200,{contract_version:'owner-push.v2',owner_only:true,scope:'self',role:'leader',actor_binding_sha256:actorBinding,other_employee_delivery_enabled:false,owner_employee_push_enabled:false,leader_push_enabled:false,transport_status:'not_configured',delivery_semantics:'platform_accepted_not_delivery',counts:{pending:0,blocked:0,sending:0,accepted:0,unknown:0,failed:0}});
    if(path==='/api/v1/leader/push/receipts')return json(res,200,{complete:true,total:0,items:[]});
    if(path==='/api/v1/leader/notifications')return json(res,200,{items:secondary||design?[{id:noticeId,task_id:taskId,task_title:'巡检提醒',occurred_at:stamp,read:noticeRead}]:[],revision:noticeRead?2:1,unread_count:design?3:secondary&&!noticeRead?1:0,next_cursor:null});
    if(path==='/api/v1/leader/notifications/'+noticeId+'/read'){
      assert.equal(req.headers['x-csrf-token'],'local-contract');assert.ok(body.idempotency_key);noticeRead=true;return json(res,200,{item:{id:noticeId,read:true},unread_count:0,revision:2});
    }
    if(path==='/api/v1/leader/departments')return json(res,200,{items:[{id:'root',name:'本地设施部',parent_id:null},{id:'ops',name:'本地运维组',parent_id:'root'}],roster_revision:'roster-1',authorization_revision:1});
    if((alignment||progressContrast)&&path==='/api/v1/leader/employees'){
      assert.equal(url.searchParams.get('roster_revision'),'roster-1');assert.equal(url.searchParams.get('authorization_revision'),'1');
      const all=Array.from({length:25},/** Build an assignable synthetic directory member for paging and layout checks. */(_,index)=>({id:'visual-person-'+index,name:'目录测试员工 '+index,assignable:true,account_activated:true,
        departments:[{id:'ops',name:'本地运维组',path:[{id:'root',name:'本地设施部'},{id:'ops',name:'本地运维组'}]}]}));
      const q=url.searchParams.get('q')||'';
      const items=all.filter(/** Filter synthetic directory members by the requested search text. */item=>item.name.includes(q));
      return json(res,200,{items,total:items.length,has_more:false,page:1,roster_revision:'roster-1',authorization_revision:1});
    }
    if((alignment||progressContrast)&&path==='/api/v1/leader/employees/visual-person-0'){
      assert.equal(url.searchParams.get('roster_revision'),'roster-1');assert.equal(url.searchParams.get('authorization_revision'),'1');
      return json(res,200,{employee:{id:'visual-person-0',name:'目录测试员工 0',assignable:true,account_activated:true,
        departments:[{id:'ops',name:'本地运维组',path:[{id:'root',name:'本地设施部'},{id:'ops',name:'本地运维组'}]}]},
        tasks:{scope:'created_by_current_owner',items:progressContrast?contrastTasks:Array.from({length:12},/** Build a uniquely identified linked task for the employee detail fixture. */(_,index)=>({...task,id:index?taskId.slice(0,-2)+String(index).padStart(2,'0'):taskId,title:index?'其他关联事项 '+index:task.title}))},
        roster_revision:'roster-1',authorization_revision:1});
    }
    if(path==='/api/v1/leader/employees'){
      const department=url.searchParams.get('department_id');const page=Number(url.searchParams.get('page'));
      if(!restricted||page>1){assert.equal(url.searchParams.get('roster_revision'),'roster-1');assert.equal(url.searchParams.get('authorization_revision'),'1');}
      return json(res,200,{items:[{id:page===1?'worker':'worker-two',name:page===1?'本地成员甲':'本地成员乙',departments:[{id:'ops',name:'本地运维组',path:[{id:'root',name:'本地设施部'},{id:'ops',name:'本地运维组'}]}],assignable:true}],total:51,has_more:page===1,page,roster_revision:'roster-1',authorization_revision:1});
    }
    if(path==='/api/v1/leader/employees/worker-two')return json(res,200,{employee:{id:'worker-two',name:'本地成员乙',assignable:true},tasks:{scope:'created_by_current_owner',items:[task]},roster_revision:'roster-1',authorization_revision:1});
    if(path==='/api/v1/leader/recordings'&&req.method==='GET')return json(res,200,{items:record?[record]:[]});
    if(path==='/api/v1/leader/recordings'&&req.method==='POST'){
      assert.equal(req.headers['x-csrf-token'],'local-contract');assert.equal(body.mime_type,'audio/webm');assert.ok(body.idempotency_key);
      record={...body,id:recId,created_at:stamp,version:1,workflow:{state:'awaiting_audio'}};
      return json(res,200,record);
    }
    if(path==='/api/v1/leader/recordings/'+recId+'/audio'&&req.method==='PUT'){
      assert.equal(req.headers['x-csrf-token'],'local-contract');assert.equal(req.headers['x-a1-version'],'1');assert.ok(req.headers['x-a1-idempotency-key']);
      assert.equal(raw.subarray(0,4).toString('hex'),'1a45dfa3');assert.ok(raw.length>100);uploads++;
      // Retain uploaded audio despite the lost response so recovery does not re-upload the bytes.
      record={...record,version:2,sha256:sha(raw),audio_url:path,workflow:{state:'blocked',phase:'asr',code:'ASR_NOT_CONFIGURED'}};
      return json(res,503,{error:{code:'MOCK_RESPONSE_LOST'}});
    }
    if(path==='/api/v1/leader/recordings/'+recId)return json(res,200,record);
    if((manual||editors)&&path==='/api/v1/demo-mvp/inputs'&&req.method==='GET')return json(res,200,{items:[editorDraft,...(createdEditorDraft?[createdEditorDraft]:[])]});
    if((manual||editors)&&path==='/api/v1/demo-mvp/inputs/'+editorDraft.id)return json(res,200,editorDraft);
    if(manual&&path==='/api/v1/demo-mvp/inputs/'+editorCompleted.id)return json(res,200,editorCompleted);
    if(manual&&path==='/api/v1/leader/history')return json(res,200,{items:[{id:'mock-confirm-history',resource_id:editorCompleted.id,resource_kind:'input',event:'工作台事项已确认',created_at:stamp}],page:1,page_size:20,total:1});
    if(editors&&path==='/api/v1/demo-mvp/inputs/editor-created')return json(res,200,createdEditorDraft);
    if(editors&&path==='/api/v1/demo-mvp/inputs'&&req.method==='POST'){
      assert.equal(req.headers['x-csrf-token'],'local-contract');assert.equal(body.text,'新建本机草稿检查');assert.ok(body.idempotency_key);
      createdEditorDraft={...editorDraft,...body,id:'editor-created'};
      return json(res,503,{error:{code:'MOCK_RESPONSE_LOST'}});
    }
    if(path==='/api/v1/demo-mvp/inputs'&&req.method==='GET'&&!writes)return json(res,200,{items:createdEditorDraft?[createdEditorDraft]:[]});
    if(path==='/api/v1/demo-mvp/inputs'&&req.method==='POST'){
      assert.equal(req.headers['x-csrf-token'],'local-contract');assert.equal(body.text,'本地草稿接线核对');assert.ok(body.idempotency_key);
      createdEditorDraft={...body,id:'draft-one',version:1,state:'draft',actions:[]};
      return json(res,200,createdEditorDraft);
    }
    if(writes&&path==='/api/v1/demo-mvp/inputs')return json(res,200,{items:[checkedDraft]});
    if(writes&&path==='/api/v1/demo-mvp/inputs/draft-one/confirm'){
      assert.equal(req.headers['x-csrf-token'],'local-contract');
      assert.equal(body.version,1);assert.equal(body.manual_text_usable,true);assert.ok(body.idempotency_key);
      assert.deepEqual(body.actions.map(/** Project only the action fields required by the draft-confirmation contract. */({action_id,category,notify,assignee_id,linked_task_id,no_due})=>({action_id,category,notify,assignee_id,linked_task_id,no_due})),[
        {action_id:'action-execution',category:'execution',notify:false,assignee_id:'worker',linked_task_id:null,no_due:true},
        {action_id:'action-query',category:'query',notify:false,assignee_id:null,linked_task_id:taskId,no_due:false}
      ]);
      checkedDraft={...checkedDraft,version:2,state:'confirmed',results:[
        {action_id:'action-execution',category:'execution',resource_kind:'task',resource_id:taskId},
        {action_id:'action-query',category:'query',resource_kind:'query_receipt',resource_id:'receipt-one',task_id:taskId,result:{type:'query',result:{status:'in_progress',progress_percent:52}}}
      ]};return json(res,200,checkedDraft);
    }
    if(writes&&path==='/api/v1/demo-mvp/inputs/draft-one')return json(res,200,checkedDraft);
    if(path==='/api/v1/demo-mvp/inputs/draft-one')return json(res,200,{id:'draft-one',version:1,text:'本地草稿接线核对',state:'draft',actions:[]});
    if(path==='/api/v1/leader/directory/status')return json(res,200,{state:secondary||writes||directoryReady?'fresh':'not_configured',simulation:true});
    json(res,501,{error:{code:'UNMODELED_ROUTE'}});
  }catch(error){json(res,500,{error:{code:String(error)}});}
});
const port=manual?Number(process.env.A1_MOCK_PORT??5198):0;
await new Promise(/** Resolve when the synthetic HTTP server has started listening. */resolve=>server.listen(port,'0.0.0.0',resolve));
const url='http://127.0.0.1:'+server.address().port+'/app/';
if(manual){
  console.log('现有领导端增量合并预览 · 演示数据 · '+url);
  console.log('录音入口 · '+url+' · 工作台内打开录音指令');
  await new Promise(/** Keep the manual preview alive until it receives an interrupt. */resolve=>process.once('SIGINT',resolve));
  server.close();
  process.exit(0);
}
