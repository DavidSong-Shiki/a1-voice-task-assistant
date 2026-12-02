/**
 * Run workbench browser contract checks against an in-process synthetic API server.
 * Flags select recording, editor, recovery, theme, directory, and layout scenarios.
 * Fixtures model lost responses and receipts so recovery is checked without repeating writes.
 */
import {createServer} from 'node:http';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {resolve,extname,dirname,join} from 'node:path';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
import assert from 'node:assert/strict';
import {independentFixture} from './independent-fixture.mjs';

const manual=process.argv.includes('--manual');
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
const owner={id:'contract-leader',name:'本地契约账号',role:'leader',department:'测试目录'};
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
await new Promise(/** Resolve when the synthetic HTTP server has started listening. */resolve=>server.listen(port,'127.0.0.1',resolve));
const url='http://127.0.0.1:'+server.address().port+'/app/';
if(manual){
  console.log('本机独立验收 · 模拟 HTTP · '+url+'?task_id='+taskId);
  console.log('录音入口 · '+url+' · 工作台内打开录音指令');
  await new Promise(/** Keep the manual preview alive until it receives an interrupt. */resolve=>process.once('SIGINT',resolve));
  server.close();
  process.exit(0);
}
const playwright=await import(process.env.A1_PLAYWRIGHT_ENTRY ? pathToFileURL(process.env.A1_PLAYWRIGHT_ENTRY) : 'playwright');
const browser=await playwright.chromium.launch({channel:'chrome',headless:true,args:['--use-fake-ui-for-media-stream','--use-fake-device-for-media-stream']});
try {
  const context=await browser.newContext({viewport:{width:390,height:720},hasTouch:true,isMobile:true,permissions:['microphone']});
  const page=await context.newPage();page.setDefaultTimeout(7500);
  const failures=[];page.on('pageerror',/** Collect page errors so the check fails on unexpected browser exceptions. */error=>failures.push(error.message));
  if(process.argv.includes('--recording-cancel')){
    const evidence=join(dirname(fileURLToPath(import.meta.url)),'../evidence-recording-cancel');await mkdir(evidence,{recursive:true});
    let state='processing',version=3,posts=0,mode='conflict';
    await page.route('**/api/v1/leader/recordings/'+recId,/** Return the selected workflow state and version for cancellation checks. */async route=>{const response=await route.fetch();const r=await response.json();r.version=version;r.workflow={state,phase:'extracting',code:state==='cancelled'?'OWNER_CANCELLED_DISPATCH':null};r.instruction=null;await route.fulfill({response,json:r});});
    await page.route('**/api/v1/leader/recordings/'+recId+'/cancel-dispatch',/** Simulate cancellation conflicts, uncertain responses, or successful cancellation. */async route=>{
      posts++;assert.equal(route.request().postDataJSON().version,3);
      if(mode==='conflict')return route.fulfill({status:409,json:{error:{code:'VERSION_CONFLICT'}}});
      if(mode==='unknown')return route.fulfill({status:503,json:{error:{code:'UNKNOWN'}}});
      state='cancelled';version++;return route.fulfill({json:{operation:'dispatch_cancelled',recording:{id:recId,version,workflow:{state,code:'OWNER_CANCELLED_DISPATCH'}}}});
    });
    /** Open the recording fixture from a blank page for an independent scenario. */
    async function open(){await page.goto('about:blank');await page.goto(url+'#page=records');await page.getByRole('button',{name:/^同名人员核对录音，/}).click();}
    await open();const cancel=page.getByRole('button',{name:'取消下派',exact:true});await cancel.scrollIntoViewIfNeeded();await page.screenshot({path:join(evidence,'390-actions.png')});
    await cancel.click();await page.getByRole('button',{name:'返回',exact:true}).click();assert.equal(posts,0);
    await cancel.click();await page.getByRole('button',{name:'确认取消下派',exact:true}).click();await page.getByText(/未能取消，处理状态可能已变化/).waitFor();assert.equal(posts,1);
    mode='unknown';await cancel.click();await page.getByRole('button',{name:'确认取消下派',exact:true}).click();await page.getByRole('button',{name:'读取取消下派状态'}).click();await page.getByText(/当前尚未确认取消/).waitFor();assert.equal(posts,2);
    await open();await page.getByRole('button',{name:'读取取消下派状态'}).waitFor();assert.equal(posts,2);assert.equal(await page.getByRole('button',{name:'删除此条录音',exact:true}).isDisabled(),true);
    await page.evaluate(/** Clear only synthetic pending-attempt storage between independent scenarios. */()=>Object.keys(localStorage).filter(/** Select only the synthetic pending-operation keys for this scenario. */k=>k.startsWith('a1-v2-record-cancel:')).forEach(/** Remove the selected synthetic pending-attempt storage key. */k=>localStorage.removeItem(k)));
    mode='success';await open();await cancel.click();await page.getByRole('button',{name:'确认取消下派',exact:true}).click();await page.getByText('已取消下派，录音已保留。').waitFor();assert.equal(posts,3);
    assert.equal(await cancel.count(),0);assert.equal(await page.getByRole('button',{name:'删除此条录音',exact:true}).isEnabled(),true);
    state='succeeded';await open();await page.getByRole('button',{name:'删除此条录音',exact:true}).waitFor();assert.equal(await cancel.count(),0);assert.deepEqual(failures,[]);
    const result={confirmationNoWrite:true,conflictNoRetry:true,unknownPersists:true,deleteBlockedWhileUnknown:true,successKeepsRecording:true,completedHidden:true,realWrites:0};await writeFile(join(evidence,'results.json'),JSON.stringify(result,null,2));console.log(result);await browser.close();server.close();process.exit(0);
  }
  if(process.argv.includes('--recording-delete')){
    const evidence=join(dirname(fileURLToPath(import.meta.url)),'../evidence-recording-delete');await mkdir(evidence,{recursive:true});
    const path='/api/v1/leader/recordings/delete';let posts=0;let mode='conflict';let bodies=[];
    await page.route('**'+path,/** Record delete payloads and simulate conflicts or lost responses before success. */async route=>{
      posts++;bodies.push(route.request().postDataJSON());
      if(mode==='conflict')return route.fulfill({status:409,json:{error:{code:'RECORDING_BATCH_CONFLICT'}}});
      if(mode==='unknown')return route.fulfill({status:503,json:{error:{code:'UNKNOWN'}}});
      const response=await route.fetch();return route.fulfill({response});
    });
    /** Open the synthetic recording and wait for its delete action. */
    async function openRecording(){await page.goto('about:blank');await page.goto(url+'#page=records');await page.getByRole('button',{name:/^同名人员核对录音，/}).click();await page.getByRole('button',{name:'删除此条录音',exact:true}).waitFor();}
    await openRecording();
    const remove=page.getByRole('button',{name:'删除此条录音',exact:true});await remove.scrollIntoViewIfNeeded();
    await page.screenshot({path:join(evidence,'390-bottom-delete.png'),animations:'disabled'});
    await remove.click();await page.getByRole('heading',{name:'确认删除此条录音？'}).waitFor();
    await page.getByRole('button',{name:'取消',exact:true}).click();assert.equal(posts,0);
    await remove.click();await page.getByRole('button',{name:'确认删除此条录音',exact:true}).click();
    await page.getByText('未能删除，录音状态可能已变化。请刷新详情后重新确认。',{exact:true}).waitFor();
    assert.equal(posts,1);assert.deepEqual(bodies[0].items,[{recording_id:recId,version:3}]);
    mode='unknown';await remove.click();await page.getByRole('button',{name:'确认删除此条录音',exact:true}).click();
    await page.getByRole('button',{name:'读取此条录音的删除状态',exact:true}).click();
    await page.getByText('当前尚未确认删除，原请求仍保留；未重复提交。',{exact:true}).waitFor();
    assert.equal(posts,2);
    await page.reload();await page.getByRole('button',{name:/^同名人员核对录音，/}).click();
    await page.getByRole('button',{name:'读取此条录音的删除状态',exact:true}).waitFor();
    assert.equal(await page.getByRole('button',{name:'删除此条录音',exact:true}).count(),0);assert.equal(posts,2);
    // Clear only the synthetic page's unresolved fixture attempt, without a product API write.
    await page.evaluate(/** Clear only synthetic pending-attempt storage between independent scenarios. */()=>Object.keys(localStorage).filter(/** Select only the synthetic pending-operation keys for this scenario. */k=>k.startsWith('a1-v2-record-delete:')).forEach(/** Remove the selected synthetic pending-attempt storage key. */k=>localStorage.removeItem(k)));
    await page.goto('about:blank');
    await page.route('**/api/v1/leader/config',/** Disable recording management in the fixture config to verify feature gating. */async route=>{const response=await route.fetch();const config=await response.json();config.features.recording_management=false;await route.fulfill({response,json:config});});
    await page.goto(url+'#page=records');await page.getByRole('button',{name:/同名人员核对录音/}).click();
    await page.getByText('工作台状态 尚未下派',{exact:true}).waitFor();assert.equal(await page.getByRole('button',{name:'删除此条录音',exact:true}).count(),0);
    await page.unroute('**/api/v1/leader/config');mode='success';await openRecording();
    await remove.click();await page.getByRole('button',{name:'确认删除此条录音',exact:true}).click();
    await page.getByText('尚未保存录音',{exact:true}).waitFor();
    assert.equal(await page.getByRole('heading',{name:'录音详情',exact:true}).isVisible(),false);
    assert.equal(posts,3);assert.ok(bodies.every(/** Require every delete request to target only the expected recording. */b=>b.items.length===1&&b.items[0].recording_id===recId));
    assert.equal(new Set(bodies.map(/** Extract deletion idempotency keys to verify independent attempts. */b=>b.idempotency_key)).size,3);
    await page.getByRole('button',{name:'查看已删除录音',exact:true}).click();await page.getByRole('button',{name:'恢复录音：同名人员核对录音',exact:true}).waitFor();
    assert.deepEqual(failures,[]);
    const result={cancelWrites:0,versionConflictNoRetry:true,unknownPersistedAcrossReload:true,unknownReadsNoRetry:true,featureGated:true,singleRecordingDeleted:true,modalClosed:true,recoverable:true,realWrites:0};
    await writeFile(join(evidence,'results.json'),JSON.stringify(result,null,2));console.log(JSON.stringify(result));
    await browser.close();server.close();process.exit(0);
  }
  if(process.argv.includes('--startup-loading')){
    const evidence=join(dirname(fileURLToPath(import.meta.url)),'../evidence-startup-loading');
    await mkdir(evidence,{recursive:true});
    const samples=[];
    for(const [width,height,colorScheme,reducedMotion] of [[390,720,'light','no-preference'],[375,667,'dark','no-preference'],[667,375,'light','reduce'],[1440,900,'light','no-preference']]){
      await page.goto('about:blank');await page.unrouteAll({behavior:'wait'});
      await page.setViewportSize({width,height});await page.emulateMedia({colorScheme,reducedMotion});
      let releaseSession,releaseConfig;
      const sessionGate=new Promise(/** Retain the resolver so the loading phase can be released explicitly. */resolve=>releaseSession=resolve),configGate=new Promise(/** Retain the resolver so the loading phase can be released explicitly. */resolve=>releaseConfig=resolve);
      await page.route('**/api/v1/auth/session',/** Hold the session response until its loading-state assertions finish. */async route=>{await sessionGate;await route.continue();});
      await page.route('**/api/v1/leader/config',/** Hold the configuration response until its loading-state assertions finish. */async route=>{await configGate;await route.continue();});
      await page.goto(url);
      await page.getByText('正在核对登录状态',{exact:true}).waitFor();
      const geometry=await page.locator('.startup-content').boundingBox();
      assert.ok(Math.abs(geometry.x+geometry.width/2-width/2)<2);
      assert.ok(Math.abs(geometry.y+geometry.height/2-height/2)<2);
      assert.equal(await page.locator('.formal-login').getAttribute('aria-busy'),'true');
      const animation=await page.locator('.startup-spinner').evaluate(/** Read the startup animation name to verify reduced-motion behavior. */el=>getComputedStyle(el).animationName);
      assert.equal(animation,reducedMotion==='reduce'?'none':'startup-spin');
      assert.equal(await page.evaluate(/** Return whether document width exceeds the viewport tolerance. */()=>document.documentElement.scrollWidth>innerWidth),false);
      await page.screenshot({path:join(evidence,`${width}-${colorScheme}-session.png`),animations:'disabled'});
      releaseSession();await page.getByText('正在加载工作台配置',{exact:true}).waitFor();
      await page.screenshot({path:join(evidence,`${width}-${colorScheme}-workspace.png`),animations:'disabled'});
      releaseConfig();await page.locator('.formal').waitFor();
      assert.equal(await page.locator('.formal-login').count(),0);
      samples.push({width,height,colorScheme,reducedMotion,centered:true,actualSessionAndConfigStages:true,animation});
    }
    await page.goto('about:blank');await page.unrouteAll({behavior:'wait'});
    await page.route('**/api/v1/auth/session',/** Simulate a failed startup request so the loading gate must expose a retry action. */route=>route.fulfill({status:503,json:{error:{code:'UNAVAILABLE'}}}));
    await page.goto(url);await page.getByRole('button',{name:'在钉钉登录',exact:true}).waitFor();
    assert.equal(await page.locator('.startup-spinner').count(),0);
    assert.equal(await page.locator('.formal-login').getAttribute('aria-busy'),'false');
    assert.deepEqual(failures,[]);assert.equal(requests.filter(/** Select mutation requests to prove the scenario remained read-only. */r=>r.method!=='GET').length,0);
    await writeFile(join(evidence,'results.json'),JSON.stringify({samples,errorStopsAnimation:true,retryAvailable:true,errors:failures,writes:0},null,2));
    console.log(JSON.stringify({samples,errorStopsAnimation:true,retryAvailable:true,writes:0}));
    await browser.close();server.close();process.exit(0);
  }
  if(providerDetail){
    const results=[];const renderErrors=[];page.on('console',/** Collect console errors for the rendering assertions. */message=>{if(message.type()==='error')renderErrors.push(message.text());});
    for(const provider of [{name:'FunASR',model_id:'example-model',revision:'example-revision',device:'cpu'},'legacy-provider',null,{}, {name:{unexpected:true}}]){
      await page.unroute('**/api/v1/leader/recordings/'+recId);
      await page.route('**/api/v1/leader/recordings/'+recId,/** Supply provider-detail workflow metadata for rendering and error-copy assertions. */async route=>{
        const response=await route.fetch();const row=await response.json();
        row.workflow={state:'needs_attention',phase:'applying',code:'PERSON_RESOLUTION_REQUIRED'};
        row.transcript={text:'请测试账号2明天下午五点前完成检查。',completeness:'full',evidence_kind:'local_asr',provider};
        await route.fulfill({response,json:row});
      });
      await page.goto('about:blank');
      await page.goto(url+'#page=records');
      await page.getByRole('button',{name:/^同名人员核对录音，/}).click();
      if(process.argv.includes('--provider-baseline')){
        await page.getByRole('heading',{name:'页面暂时无法显示'}).waitFor();
        assert.ok(renderErrors.some(/** Detect React object-child rendering errors in captured console messages. */message=>/Objects are not valid|#31/.test(message)));
        console.log(JSON.stringify({baselineCrashReproduced:true,errors:renderErrors}));await browser.close();server.close();process.exit(0);
      }
      await page.getByText('工作台状态 尚未下派',{exact:true}).waitFor();
      await page.getByText('未能确认指令中的接收人，尚未下派。请在下方指令正文中核对姓名，修改后保存处理。',{exact:true}).waitFor();
      await page.getByText('原话、版本与更多',{exact:false}).click();
      await page.getByText('技术详情',{exact:true}).click();
      if(typeof provider==='string')await page.getByText('转写提供方 '+provider,{exact:true}).waitFor();
      if(provider?.name==='FunASR')await page.getByText('转写提供方 FunASR',{exact:true}).waitFor();
      if(!await page.locator('.record-edit').evaluate(/** Read disclosure state before toggling its details panel. */node=>node.open))await page.locator('.record-edit > summary').click();
      await page.getByRole('textbox',{name:'指令正文',exact:true}).fill('请测试账号2明天下午五点前完成设备检查。');
      assert.equal(await page.getByRole('button',{name:'保存并处理指令',exact:true}).isEnabled(),true);
      await page.getByRole('button',{name:'放弃本机草稿',exact:true}).click();
      results.push({providerShape:provider===null?'null':typeof provider,detail:true,editable:true});
    }
    let savedBody;
    await page.route('**/api/v1/leader/recordings/'+recId+'/instruction',/** Validate the edited instruction payload and simulate a lost save response. */async route=>{
      savedBody=route.request().postDataJSON();
      assert.equal(savedBody.version,3);assert.equal(savedBody.input_version,null);assert.deepEqual(savedBody.resource_versions,{});
      assert.ok(savedBody.idempotency_key);assert.equal(savedBody.text,'请测试账号2明天下午五点前完成设备检查。');
      await route.fulfill({json:{recording:{id:recId,version:4},instruction:{text:savedBody.text},external_notifications_sent:false}});
    });
    if(!await page.locator('.record-edit').evaluate(/** Read disclosure state before toggling its details panel. */node=>node.open))await page.locator('.record-edit > summary').click();
    await page.getByRole('textbox',{name:'指令正文',exact:true}).fill('请测试账号2明天下午五点前完成设备检查。');
    await page.getByRole('button',{name:'保存并处理指令',exact:true}).click();
    await page.waitForFunction(/** Return whether all pending instruction-save records have been cleared after recovery. */()=>!Object.keys(localStorage).some(/** Select only the synthetic pending-operation keys for this scenario. */key=>key.startsWith('a1-v2-record-pending:')));
    assert.ok(savedBody);
    assert.deepEqual(failures,[]);
    assert.equal(requests.filter(/** Select mutation requests to prove the scenario remained read-only. */r=>r.method!=='GET').length,0);
    const evidence=join(dirname(fileURLToPath(import.meta.url)),'../evidence-recording-detail');
    await mkdir(evidence,{recursive:true});
    await page.screenshot({path:join(evidence,'mobile-detail.png'),fullPage:true});
    await writeFile(join(evidence,'results.json'),JSON.stringify({results,errors:failures,syntheticInstructionSaves:1,realWrites:0},null,2));
    console.log(JSON.stringify({results,errors:failures,syntheticInstructionSaves:1,realWrites:0}));await browser.close();server.close();process.exit(0);
  }
  if(themePreference){
    const evidence=join(dirname(fileURLToPath(import.meta.url)),'../evidence-theme');
    await mkdir(evidence,{recursive:true});
    const key='a1-leader-theme-preference';
    /** Wait until theme attributes, browser color scheme, and theme-color metadata agree. */
    async function expectTheme(screen,theme,preference){
      await screen.waitForFunction(/** Check all visible and persisted theme indicators before continuing. */([theme,preference])=>{
        const meta=document.querySelector('meta[name="theme-color"]');
        const root=document.documentElement;
        return root.dataset.theme===theme&&root.dataset.themePreference===preference&&
          getComputedStyle(root).colorScheme===theme&&meta?.content===(theme==='dark'?'#0c0c0c':'#f7f7f8');
      },[theme,preference]);
    }
    for(const colorScheme of ['light','dark']){
      const fresh=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,colorScheme});
      const screen=await fresh.newPage();
      await screen.route('**/assets/*.js',/** Abort the intercepted request to simulate an unavailable dependency. */route=>route.abort());
      await screen.goto(url);
      await expectTheme(screen,colorScheme,'system');
      assert.equal(await screen.evaluate(/** Read the stored theme preference for persistence assertions. */key=>localStorage.getItem(key),key),null);
      await fresh.close();
    }
    await page.emulateMedia({colorScheme:'light',reducedMotion:'reduce'});
    await page.addInitScript(/** Set the requested theme before the workbench initializes. */()=>localStorage.setItem('a1-ui-theme','dark'));
    await page.goto(url+'#page=more');
    await expectTheme(page,'light','system');
    assert.equal(await page.evaluate(/** Read the stored theme preference for persistence assertions. */key=>localStorage.getItem(key),key),null);
    const open=/** Open appearance settings to change and inspect the theme preference. */()=>page.getByRole('button',{name:/^外观/}).click();
    const appearance=page.getByRole('dialog',{name:'外观',exact:true});
    await open();
    assert.ok(await appearance.getByRole('radio',{name:'跟随系统'}).isChecked());
    await page.emulateMedia({colorScheme:'dark'});
    await expectTheme(page,'dark','system');
    await appearance.getByRole('radio',{name:'浅色'}).check();
    await expectTheme(page,'light','light');
    await page.emulateMedia({colorScheme:'light'});
    await page.emulateMedia({colorScheme:'dark'});
    await expectTheme(page,'light','light');
    await page.reload();
    await expectTheme(page,'light','light');
    assert.equal(await page.evaluate(/** Read the stored theme preference for persistence assertions. */key=>localStorage.getItem(key),key),'light');
    await open();
    assert.ok(await appearance.getByRole('radio',{name:'浅色'}).isChecked());
    await appearance.getByRole('radio',{name:'深色'}).check();
    await page.emulateMedia({colorScheme:'light'});
    await expectTheme(page,'dark','dark');
    await page.reload();
    await expectTheme(page,'dark','dark');
    await open();
    await appearance.getByRole('radio',{name:'跟随系统'}).check();
    await expectTheme(page,'light','system');
    assert.equal(await page.evaluate(/** Read the stored theme preference for persistence assertions. */key=>localStorage.getItem(key),key),null);
    await page.screenshot({path:join(evidence,'外观设置.png'),animations:'disabled'});
    await page.reload();
    await expectTheme(page,'light','system');
    await page.emulateMedia({colorScheme:'dark'});
    await expectTheme(page,'dark','system');
    await page.getByRole('button',{name:'切换到亮色模式',exact:true}).click();
    await expectTheme(page,'light','light');
    await page.reload();
    await expectTheme(page,'light','light');
    assert.equal(await page.evaluate(/** Read the stored theme preference for persistence assertions. */()=>localStorage.getItem('a1-ui-theme')),'dark');
    assert.deepEqual(failures,[]);
    assert.equal(requests.filter(/** Select mutation requests to prove the scenario remained read-only. */call=>call.method!=='GET').length,0);
    const result={passed:['first paint follows light and dark with app JavaScript blocked','legacy automatically written value ignored','system changes live without saving an explicit override','light and dark preferences win and survive reload','follow-system reset and top-bar shortcut'],requests:requests.length,writes:0};
    await writeFile(join(evidence,'results.json'),JSON.stringify(result,null,2)+'\n');
    console.log(JSON.stringify(result,null,2));
  } else if(editExit){
    const evidence=join(dirname(fileURLToPath(import.meta.url)),'../evidence-edit-exit');
    await mkdir(evidence,{recursive:true});
    await page.addInitScript(/** Install a rejecting native confirmation stub to test the custom leave dialog. */()=>{
      window.nativeConfirmCalls=0;
      window.confirm=/** Count native confirmation calls and reject leaving the editor. */()=>{window.nativeConfirmCalls++;return false;};
    });
    await page.emulateMedia({reducedMotion:'reduce'});
    await page.goto(url+'?task_id='+taskId);
    const launcher=page.getByRole('button',{name:'提交指令',exact:true});
    await launcher.click();
    const editor=page.getByRole('dialog',{name:'提交补充指令',exact:true});
    const input=editor.getByRole('textbox',{name:'补充指令',exact:true});
    const confirmation=page.getByRole('dialog',{name:'离开当前编辑？',exact:true});
    const draft='本机验收草稿，不发送';
    await input.fill(draft);
    await editor.getByRole('button',{name:'取消',exact:true}).click();
    if(oldEditExit){
      assert.equal(await page.evaluate(/** Read the native confirmation count to verify custom-dialog behavior. */()=>window.nativeConfirmCalls),1);
      assert.equal(await input.inputValue(),draft);
      assert.equal(await confirmation.count(),0);
      const topLayer=await editor.evaluate(/** Probe whether a native dialog blocks a body-level overlay from receiving hit tests. */node=>{
        const rect=node.getBoundingClientRect();
        const probe=document.createElement('button');
        Object.assign(probe.style,{position:'fixed',left:rect.left+'px',top:rect.top+'px',width:rect.width+'px',height:rect.height+'px',zIndex:'2147483647'});
        document.body.append(probe);
        const hit=document.elementFromPoint(rect.x+rect.width/2,rect.y+rect.height/2);
        probe.remove();
        return node instanceof HTMLDialogElement&&node.open&&node.contains(hit);
      });
      assert.equal(topLayer,true);
      await input.fill('');
      await editor.getByRole('button',{name:'取消',exact:true}).click();
      await editor.waitFor({state:'hidden'});
      const result={artifact:'index-3ccZVg-Z.js',reproduced:'dirty cancel leaves native editor open when window.confirm returns false; empty cancel closes',nativeConfirmCalls:1,bodyPortalHitTestBlockedByNativeDialog:true,writes:0};
      assert.equal(requests.filter(/** Select mutation requests to prove the scenario remained read-only. */call=>call.method!=='GET').length,0);
      await writeFile(join(evidence,'baseline.json'),JSON.stringify(result,null,2)+'\n');
      console.log(JSON.stringify(result,null,2));
    }else{
    await confirmation.waitFor();
    await page.waitForFunction(/** Return the active element state used to verify keyboard focus. */()=>document.activeElement?.textContent?.trim()==='继续编辑');
    assert.equal(await confirmation.getAttribute('aria-modal'),'true');
    await page.screenshot({path:join(evidence,'补充指令离开确认.png'),animations:'disabled'});
    await page.keyboard.press('Shift+Tab');
    assert.equal(await confirmation.getByRole('button',{name:'保留草稿并离开'}).evaluate(/** Return the active element state used to verify keyboard focus. */node=>node===document.activeElement),true);
    await page.keyboard.press('Tab');
    assert.equal(await confirmation.getByRole('button',{name:'继续编辑'}).evaluate(/** Return the active element state used to verify keyboard focus. */node=>node===document.activeElement),true);
    await page.keyboard.press('Enter');
    await confirmation.waitFor({state:'hidden'});
    assert.equal(await input.inputValue(),draft);
    await input.focus();
    await page.keyboard.press('Escape');
    await confirmation.waitFor();
    await confirmation.getByRole('button',{name:'保留草稿并离开'}).click();
    await editor.waitFor({state:'hidden'});
    await launcher.click();
    assert.equal(await input.inputValue(),draft);
    await input.fill('');
    await editor.getByRole('button',{name:'取消',exact:true}).click();
    await editor.waitFor({state:'hidden'});
    assert.equal(await confirmation.count(),0);
    assert.equal(await page.evaluate(/** Read the native confirmation count to verify custom-dialog behavior. */()=>window.nativeConfirmCalls),0);
    const composeButton=page.getByRole('button',{name:'文字指令',exact:true}).filter({visible:true});
    await composeButton.click();
    const compose=page.getByRole('dialog',{name:'新建指令',exact:true});
    const composeInput=compose.getByLabel('原始指令');
    await composeInput.fill('共同离开保护检查');
    await page.keyboard.press('Escape');
    await confirmation.waitFor();
    await page.keyboard.press('Escape');
    await confirmation.waitFor({state:'hidden'});
    assert.equal(await composeInput.inputValue(),'共同离开保护检查');
    assert.deepEqual(failures,[]);
    assert.equal(requests.filter(/** Select mutation requests to prove the scenario remained read-only. */call=>call.method!=='GET').length,0);
    const result={passed:['supplement dirty cancel with native confirm disabled','named modal, keyboard focus and tab containment','Escape and retained draft after reopen','empty cancel closes immediately','shared compose guard still works'],requests:requests.length,writes:0,nativeConfirmCalls:0};
    await writeFile(join(evidence,'results.json'),JSON.stringify(result,null,2)+'\n');
    console.log(JSON.stringify(result,null,2));
    }
  } else if(editors){
    const evidence=join(dirname(fileURLToPath(import.meta.url)),'../evidence-editors');
    await mkdir(evidence,{recursive:true});
    await page.setViewportSize({width:390,height:844});
    await page.emulateMedia({reducedMotion:'reduce'});
    const fixedFooter=/** Assert the editor footer stays at the visual viewport bottom outside its scrolling body. */async(dialog)=>{
      const geometry=await dialog.evaluate(/** Measure editor footer and content geometry against the current visual viewport. */root=>{
        const footer=root.querySelector('.modal-footer'),content=root.querySelector('.modal-content');
        const bottom=window.visualViewport.offsetTop+window.visualViewport.height;
        return {bottom,footerBottom:footer.getBoundingClientRect().bottom,bodyBottom:content.getBoundingClientRect().bottom,footerTop:footer.getBoundingClientRect().top,
          overflow:getComputedStyle(content).overflowY,nested:content.contains(footer)};
      });
      assert.ok(Math.abs(geometry.footerBottom-geometry.bottom)<=2,JSON.stringify(geometry));
      assert.ok(geometry.bodyBottom<=geometry.footerTop+2);
      assert.equal(geometry.nested,false);
      assert.match(geometry.overflow,/^(auto|scroll)$/);
      return geometry;
    };
    const footerResults={};
    await page.addInitScript(/** Set the requested theme before the workbench initializes. */()=>localStorage.setItem('a1-ui-theme','light'));
    /** Reload the requested workbench fragment and wait for the header. */
    async function fresh(fragment=''){
      await page.goto(url+fragment);
      await page.reload();
      await page.locator('.topline').waitFor();
    }
    /** Leave the editor through its confirmation while retaining its draft. */
    async function closeDraft(dialog){
      await page.keyboard.press('Escape');
      await page.getByText('离开当前编辑？',{exact:true}).waitFor();
      await page.getByText('保留草稿并离开',{exact:true}).click();
      await dialog.waitFor({state:'hidden'});
    }
    const swipe=/** Replay the edge touch sequence and collect cancellation and navigation markers. */async locator=>locator.evaluate(/** Replay the edge touch sequence and collect cancellation and navigation markers. */element=>{
      const trace=[];
      const touch=/** Create a synthetic touch point at the requested horizontal position for the edge swipe. */x=>new Touch({identifier:7,target:element,clientX:x,clientY:450});
      for(const [name,x] of [['touchstart',8],['touchmove',120],['touchend',128]]){
        const point=touch(x);
        trace.push([name,element.dispatchEvent(new TouchEvent(name,{bubbles:true,cancelable:true,touches:name==='touchend'?[]:[point],changedTouches:[point]})),document.documentElement.dataset.edgeBack]);
      }
      return trace;
    });
    await fresh();
    const composeButton=page.getByRole('button',{name:'文字指令',exact:true}).filter({visible:true});
    await composeButton.click();
    const compose=page.getByRole('dialog',{name:'新建指令',exact:true});
    const text=compose.getByLabel('原始指令');
    await text.fill('新建本机草稿检查');
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('html').getAttribute('data-input'),'keyboard');
    await page.getByText('离开当前编辑？',{exact:true}).waitFor();
    await page.getByText('继续编辑',{exact:true}).click();
    assert.equal(await text.inputValue(),'新建本机草稿检查');
    await closeDraft(compose);
    actorBinding='b'.repeat(64);await page.reload();
    await composeButton.click();assert.equal(await text.inputValue(),'');
    await page.keyboard.press('Escape');await compose.waitFor({state:'hidden'});
    actorBinding=binding;await page.reload();
    await composeButton.click();assert.equal(await text.inputValue(),'新建本机草稿检查');
    const primary=compose.getByRole('button',{name:/整理并核对/});
    assert.ok((await primary.evaluate(/** Read the rendered background image for gradient assertions. */node=>getComputedStyle(node).backgroundImage)).includes('gradient'));
    footerResults.compose=await fixedFooter(compose);
    await page.screenshot({path:join(evidence,'compose.png'),animations:'disabled'});
    await page.setViewportSize({width:390,height:580});
    await page.waitForFunction(/** Wait for the CSS viewport height to match the simulated keyboard resize. */()=>parseInt(document.documentElement.style.getPropertyValue('--a1-viewport-height'),10)===580);
    footerResults.resized=await fixedFooter(compose);
    await page.setViewportSize({width:390,height:844});
    await primary.click();
    await compose.getByRole('button',{name:'核对原草稿保存'}).click();
    await page.getByRole('heading',{name:'逐项核对',exact:true}).waitFor();
    assert.equal(requests.filter(/** Select recorded requests matching the endpoint, method, and query under assertion. */call=>call.method==='POST'&&call.path.endsWith('/inputs')).length,1);
    footerResults.confirm=await fixedFooter(page.getByRole('dialog',{name:'核对指令',exact:true}));
    const action=page.locator('.action-form').first().getByLabel('标题');
    await action.fill('逐项核对保留标题');
    await page.goBack();
    await page.locator('.draft').filter({hasText:'新建本机草稿检查'}).getByRole('button',{name:'继续核对'}).click();
    assert.equal(await action.inputValue(),'逐项核对保留标题');
    await fresh('#page=records');
    await page.locator('.record-line-title').first().click();
    const recording=page.getByRole('dialog',{name:'录音详情',exact:true});
    await recording.getByLabel('指令正文').fill('录音本机编辑保留');
    await closeDraft(recording);
    await page.locator('.record-line-title').first().click();
    assert.equal(await recording.getByLabel('指令正文').inputValue(),'录音本机编辑保留');
    await recording.getByRole('button',{name:'放弃本机草稿'}).click();
    await recording.getByRole('button',{name:'关闭详情'}).click();
    await page.goto(url+'?task_id='+taskId);
    const reviewButton=page.getByRole('button',{name:'验收处理',exact:true});
    await reviewButton.click();
    const review=page.getByRole('dialog',{name:'验收处理',exact:true});
    await review.getByLabel('验收意见').fill('验收意见本机保留');
    await closeDraft(review);
    await reviewButton.click();
    assert.equal(await review.getByLabel('验收意见').inputValue(),'验收意见本机保留');
    footerResults.review=await fixedFooter(review);
    await page.screenshot({path:join(evidence,'review.png'),animations:'disabled'});
    await page.goBack();
    await page.getByRole('button',{name:'提交指令',exact:true}).click();
    const supplement=page.getByRole('dialog',{name:'提交补充指令',exact:true});
    await supplement.getByRole('textbox',{name:'补充指令',exact:true}).fill('补充指令本机保留');
    footerResults.supplement=await fixedFooter(supplement);
    await page.goBack();
    await page.getByRole('button',{name:'提交指令',exact:true}).click();
    assert.equal(await supplement.getByRole('textbox',{name:'补充指令',exact:true}).inputValue(),'补充指令本机保留');
    await swipe(supplement);
    await page.getByRole('dialog',{name:'离开当前编辑？',exact:true}).getByRole('button',{name:'保留草稿并离开'}).click();
    await supplement.waitFor({state:'hidden'});
    await fresh('#page=messages');
    const push=page.getByRole('button',{name:'本人外部通知状态',exact:true});
    await push.click();
    await page.getByText('投递渠道尚未配置。',{exact:true}).waitFor();
    await page.goBack();
    await push.click();
    await page.getByText('投递渠道尚未配置。',{exact:true}).waitFor();
    await swipe(page.locator('#main-content'));
    await push.waitFor();
    await fresh('#page=attention');
    const reviewCard=page.locator('.attention-cards').getByRole('button',{name:/待验收/});
    await reviewCard.getByText('1',{exact:true}).waitFor();
    await reviewCard.click();
    await page.getByRole('heading',{name:'对照事项 101',exact:true}).waitFor();
    assert.deepEqual(await page.locator('.attention-cards button strong').allTextContents(),['1','1','1','1']);
    await page.getByRole('button',{name:'筛选任务',exact:true}).click();
    const filters=page.getByRole('dialog',{name:'筛选任务',exact:true});
    await filters.getByLabel('期限',{exact:true}).selectOption('none');
    await filters.getByRole('button',{name:'应用筛选'}).click();
    await page.getByRole('heading',{name:'对照事项 101',exact:true}).waitFor();
    assert.equal(await page.locator('.formal-task-row').count(),1);
    await page.reload();
    await page.getByRole('heading',{name:'对照事项 101',exact:true}).waitFor();
    assert.equal(await page.locator('.formal-task-row').count(),1);
    await page.getByRole('link',{name:'更多',exact:true}).click();
    await page.reload();
    await page.getByRole('heading',{name:'更多',exact:true}).waitFor();
    await page.getByRole('button',{name:'录音指令',exact:true}).click();
    assert.equal(new URL(page.url()).hash,'#page=records');
    await page.reload();
    await page.getByRole('heading',{name:/^录音指令/}).waitFor();
    assert.equal(await page.evaluate(/** Read the browser reduced-motion preference for the current scenario. */()=>matchMedia('(prefers-reduced-motion: reduce)').matches),true);
    assert.deepEqual(failures,[]);
    const writes=requests.filter(/** Select mutation requests to prove the scenario remained read-only. */call=>call.method!=='GET');
    assert.equal(writes.length,1);
    const result={passed:['keyboard close confirm, account isolation, local recovery','single ambiguous compose write and GET reconciliation','action, recording, review, supplement local recovery','supplement and push browser/edge return','four attention cards and full-page no-deadline, filter reload','page hash reload and reduced motion','four fixed footers and resized visual viewport'],requests:requests.length,writes:writes.length,footerResults};
    await writeFile(join(evidence,'results.json'),JSON.stringify(result,null,2)+'\n');
    console.log(JSON.stringify(result,null,2));
  } else if(progressContrast){
    const evidence=join(dirname(fileURLToPath(import.meta.url)),'../evidence-progress-contrast');
    await mkdir(evidence,{recursive:true});
    const rows=[];
    for(const theme of ['light','dark']){
      const desktop=await browser.newContext({viewport:{width:1280,height:900},reducedMotion:'reduce'});
      await desktop.addInitScript(/** Set the requested theme before the workbench initializes. */value=>localStorage.setItem('a1-ui-theme',value),theme);
      const screen=await desktop.newPage();
      screen.setDefaultTimeout(7500);
      const collect=/** Measure progress text contrast for every fixture card with and without hover. */async(surface,container)=>{
        const cards=container.locator('.formal-task-row');
        await cards.nth(8).waitFor();
        assert.equal(await cards.count(),contrastTasks.length);
        for(let index=0;index<contrastTasks.length;index++){
          const card=cards.nth(index);
          await card.scrollIntoViewIfNeeded();
          for(const hovered of [false,true]){
            if(hovered)await card.hover();
            else await screen.mouse.move(0,0);
            const sample=await card.evaluate(/** Measure rendered text, card, and progress-bar colors and compute contrast. */row=>{
              const canvas=document.createElement('canvas');
              canvas.width=1;canvas.height=1;
              const ctx=canvas.getContext('2d');
              const hex=/** Convert the first three RGB channels to a six-digit hexadecimal color. */rgb=>'#'+rgb.slice(0,3).map(/** Encode one color channel as two hexadecimal digits. */value=>value.toString(16).padStart(2,'0')).join('');
              const pixels=/** Resolve a CSS color to RGBA bytes using a one-pixel canvas. */color=>{
                ctx.clearRect(0,0,1,1);
                ctx.fillStyle=color;ctx.fillRect(0,0,1,1);
                return Array.from(ctx.getImageData(0,0,1,1).data);
              };
              const luma=/** Return relative luminance after linearizing and weighting the sRGB channels. */rgb=>rgb.slice(0,3).map(/** Linearize sRGB channels before applying relative-luminance weights. */value=>{
                const channel=value/255;
                return channel<=0.04045?channel/12.92:((channel+0.055)/1.055)**2.4;
              }).reduce(/** Apply the standard red, green, and blue luminance weights. */(total,value,index)=>total+value*[0.2126,0.7152,0.0722][index],0);
              const text=row.querySelector('.task-row-foot > b');
              const foreground=pixels(getComputedStyle(text).color);
              const background=pixels(getComputedStyle(row).backgroundColor);
              const progressFill=row.querySelector('.adm-progress-bar-fill');
              const bar=pixels(getComputedStyle(progressFill).backgroundColor);
              // Compare opaque colors with the standard luminance offset; normal text needs a ratio of at least 4.5.
              const high=Math.max(luma(foreground),luma(background)),low=Math.min(luma(foreground),luma(background));
              return {progress:parseInt(text.textContent,10),foreground:hex(foreground),background:hex(background),bar:hex(bar),
                ratio:(high+0.05)/(low+0.05),hovered:row.matches(':hover'),opaque:foreground[3]===255&&background[3]===255};
            });
            assert.equal(sample.hovered,hovered);
            assert.ok(sample.opaque);
            assert.ok(sample.ratio>=4.5,JSON.stringify({theme,surface,...sample}));
            assert.equal(sample.progress,contrastTasks[index].progress_percent);
            rows.push({theme,surface,...sample});
          }
        }
      };
      await screen.goto(url+'#page=tasks');
      await screen.getByRole('heading',{name:'所有任务',exact:true}).waitFor();
      await collect('任务列表',screen);
      await screen.getByRole('link',{name:'需要关注',exact:true}).click();
      await screen.getByRole('heading',{name:'需要关注',exact:true}).waitFor();
      await collect('需要关注',screen);
      await screen.getByRole('link',{name:'团队成员',exact:true}).click();
      await screen.locator('.people-list button').first().click();
      await collect('员工资料关联任务',screen.getByRole('dialog',{name:'员工资料',exact:true}));
      await desktop.close();
    }
    assert.equal(requests.filter(/** Select mutation requests to prove the scenario remained read-only. */call=>call.method!=='GET').length,0);
    const summary=['light','dark'].map(/** Summarize the lowest contrast and a representative progress sample for each theme. */theme=>({theme,minimum:rows.filter(/** Select contrast samples belonging to the current theme. */row=>row.theme===theme).sort(/** Sort contrast samples from lowest to highest ratio. */(a,b)=>a.ratio-b.ratio)[0],example72:rows.find(/** Find the unhovered 72-percent progress sample for the current theme. */row=>row.theme===theme&&row.progress===72&&!row.hovered)}));
    await writeFile(join(evidence,'ratios.json'),JSON.stringify({summary,rows},null,2)+'\n');
    console.log(JSON.stringify({samples:rows.length,summary,writes:0},null,2));
  } else if(alignment){
    const evidence=join(dirname(fileURLToPath(import.meta.url)),'../evidence-alignment');
    await mkdir(evidence,{recursive:true});
    await page.addInitScript(/** Set the requested theme before the workbench initializes. */()=>localStorage.setItem('a1-ui-theme','light'));
    await page.goto(url);
    await page.getByRole('link',{name:'更多',exact:true}).click();
    await page.getByRole('button',{name:/账号与访问状态/}).click();
    const account=page.getByRole('dialog',{name:'账号与访问状态',exact:true});
    await account.getByText('已认证的领导账号',{exact:true}).waitFor();
    await account.getByText('当前领导创建的记录',{exact:true}).waitFor();
    await account.getByRole('button',{name:'关闭账号与访问状态'}).click();
    await page.getByRole('button',{name:/录音使用说明/}).click();
    const help=page.getByRole('dialog',{name:'录音使用说明',exact:true});
    await help.getByText(/松开后保存原始音频/).waitFor();
    await help.getByRole('button',{name:'关闭录音说明'}).click();
    await page.getByRole('button',{name:'录音指令',exact:true}).click();
    const recordSearch=page.getByRole('textbox',{name:'搜索录音、提醒'});
    await recordSearch.fill('不存在的录音');
    await page.getByText('没有符合搜索条件的录音',{exact:true}).waitFor();
    assert.equal(await page.getByRole('heading',{name:/^录音指令/}).count(),1);
    await recordSearch.fill('同名');
    await page.getByText('同名人员核对录音',{exact:true}).waitFor();
    await page.getByRole('button',{name:'清除搜索'}).click();
    await page.getByRole('button',{name:/录音与任务提醒/}).click();
    await recordSearch.fill('跨页');
    await page.getByText('跨页巡检提醒',{exact:true}).waitFor();
    assert.equal(await page.getByText('其他工作提醒',{exact:true}).count(),0);
    assert.ok(requests.some(/** Select recorded requests matching the endpoint and query under assertion. */call=>call.path.endsWith('/notifications')&&call.query.cursor==='notice-page-2'&&call.query.limit==='50'));
    await page.getByRole('link',{name:'消息',exact:true}).click();
    const messageSearch=page.getByRole('textbox',{name:'搜索任务消息'});
    await messageSearch.fill('无匹配消息');
    await page.getByText(/没有匹配的任务消息/).waitFor();
    await messageSearch.fill('确认');
    await page.getByText('收到确认结果',{exact:true}).waitFor();
    assert.equal(await page.getByRole('heading',{name:'任务消息',exact:true}).count(),1);
    await page.getByRole('link',{name:'团队',exact:true}).click();
    const error=page.getByText('通讯录尚未配置，暂不能浏览可下派员工。',{exact:true});
    await error.waitFor();assert.equal(await error.count(),1);
    assert.equal(await page.getByRole('button',{name:'重新读取',exact:true}).count(),1);
    directoryReady=true;
    await page.getByRole('button',{name:'重新读取',exact:true}).click();
    const list=page.locator('.main-scroll');
    const searchBar=page.locator('.directory-search-sticky');
    await page.getByText('当前范围 25 人',{exact:true}).waitFor();
    await list.evaluate(/** Set a known scroll position before checking navigation or gesture restoration. */node=>node.scrollTop=180);
    await page.locator('.workspace.search-collapsed').waitFor();
    const shape=await list.evaluate(/** Read scroll position and viewport/content heights for restoration assertions. */node=>[node.scrollTop,node.clientHeight,node.scrollHeight]);
    const barHeight=await searchBar.evaluate(/** Read the rendered panel height for layout assertions. */node=>node.getBoundingClientRect().height);
    assert.equal(await searchBar.evaluate(/** Read whether the covered workspace is inert while the overlay is open. */node=>node.inert),true);
    await page.waitForTimeout(220);
    assert.deepEqual(await list.evaluate(/** Read scroll position and viewport/content heights for restoration assertions. */node=>[node.scrollTop,node.clientHeight,node.scrollHeight]),shape);
    await list.evaluate(/** Set a known scroll position before checking navigation or gesture restoration. */node=>node.scrollTop=140);
    await page.waitForFunction(/** Wait until the workspace search region is expanded. */()=>!document.querySelector('.workspace').classList.contains('search-collapsed'));
    assert.equal(await searchBar.evaluate(/** Read whether the covered workspace is inert while the overlay is open. */node=>node.inert),false);
    assert.equal(await searchBar.evaluate(/** Read the rendered panel height for layout assertions. */node=>node.getBoundingClientRect().height),barHeight);
    assert.deepEqual(await list.evaluate(/** Read viewport and content heights to verify the intended scrolling region. */node=>[node.clientHeight,node.scrollHeight]),shape.slice(1));
    const oldList=await list.evaluate(/** Read the current scroll offset for restoration assertions. */node=>node.scrollTop);
    await page.locator('.people-list button').first().evaluate(/** Activate the target element inside the page for navigation assertions. */button=>button.click());
    const profile=page.getByRole('dialog',{name:'员工资料',exact:true});
    await profile.getByText('本地设施部 > 本地运维组',{exact:true}).waitFor();
    await profile.getByText('已激活',{exact:true}).waitFor();
    await profile.locator('.modal-content').evaluate(/** Set a known scroll position before checking navigation or gesture restoration. */node=>node.scrollTop=190);
    const oldProfile=await profile.locator('.modal-content').evaluate(/** Read the current scroll offset for restoration assertions. */node=>node.scrollTop);
    assert.ok(oldProfile>0);
    await profile.locator('.task-row').first().evaluate(/** Activate the target element inside the page for navigation assertions. */link=>link.click());
    await page.getByRole('heading',{name:task.title,exact:true}).waitFor();
    await page.goBack();
    await profile.getByText('已激活',{exact:true}).waitFor();
    await page.waitForFunction(/** Wait until the restored scroll position matches the saved value within rounding tolerance. */expected=>Math.abs(document.querySelector('.sheet-popup .modal-content').scrollTop-expected)<2,oldProfile);
    await page.screenshot({path:join(evidence,'employee-return.png'),animations:'disabled'});
    await profile.getByRole('button',{name:'关闭员工资料'}).click();
    await page.waitForFunction(/** Wait until the restored scroll position matches the saved value within rounding tolerance. */expected=>Math.abs(document.querySelector('.main-scroll').scrollTop-expected)<2,oldList);
    await page.screenshot({path:join(evidence,'directory-return.png'),animations:'disabled'});
    const desktop=await browser.newContext({viewport:{width:1200,height:800}});
    const desk=await desktop.newPage();
    await desk.goto(url);
    const link=desk.getByRole('link',{name:'团队成员',exact:true});
    assert.equal(await link.evaluate(/** Dispatch a modified click and return whether navigation was prevented. */node=>{const event=new MouseEvent('click',{bubbles:true,cancelable:true,ctrlKey:true});node.dispatchEvent(event);return event.defaultPrevented;}),false);
    const [newPage]=await Promise.all([desktop.waitForEvent('page',{timeout:5000}),link.click({modifiers:['ControlOrMeta']})]);
    await newPage.getByRole('heading',{name:'团队成员',exact:true}).waitFor();
    await desk.getByRole('heading',{name:'工作概览',exact:true}).waitFor();
    await desktop.close();
    assert.deepEqual(failures,[]);
    assert.equal(requests.filter(/** Select mutation requests to prove the scenario remained read-only. */call=>call.method!=='GET').length,0);
    const results={passed:['A recording, cross-page reminder and inbox search stay on source','B one directory error and retry','C authorized profile sheet, nested task return and both scroll positions','D team search collapse/reveal without layout shift','E account scope and recording help in More','F modified desktop link opens requested page in a new tab'],requests:requests.length,writes:0};
    await writeFile(join(evidence,'results.json'),JSON.stringify(results,null,2)+'\n');
    console.log(JSON.stringify(results,null,2));
  } else if(design){
    const evidence=join(dirname(fileURLToPath(import.meta.url)),'../evidence-design');
    await mkdir(evidence,{recursive:true});
    const results=[];
    for(const viewport of [{width:1440,height:900},{width:390,height:720}]){
      const mobile=viewport.width<500;
      const pair=await browser.newContext({viewport,isMobile:mobile,hasTouch:mobile,reducedMotion:'reduce'});
      await pair.addInitScript(/** Set the requested theme before the workbench initializes. */()=>localStorage.setItem('a1-ui-theme','light'));
      const screens=[];
      for(const [label,address] of [['prototype','http://127.0.0.1:5189/#page=overview'],['formal',url]]){
        const shot=await pair.newPage();
        await shot.goto(address);
        await shot.getByRole('heading',{name:'工作全貌',exact:true}).waitFor();
        await shot.locator('.status-orbit svg').waitFor();
        await shot.locator('.plot-columns button').nth(6).waitFor();
        if(label==='formal')await shot.getByRole('button',{name:/所有任务 8 项/}).waitFor();
        await shot.locator('.plot-columns button').nth(2).press('Enter');
        assert.equal(await shot.locator('.plot-columns button').nth(2).getAttribute('aria-pressed'),'true');
        await shot.locator('.plot-columns button').nth(6).click();
        await shot.locator('.main-scroll').evaluate(/** Set a known scroll position before checking navigation or gesture restoration. */node=>node.scrollTop=0);
        const info=await shot.evaluate(/** Collect reference layout bounds for the named workbench surfaces. */()=>Object.fromEntries(['.sidebar','.topline','.global-search','.page-title','.work-overview','.status-orbit','.plot-columns','.hold-dock','.mobile-tabs'].map(/** Return a selector and its rounded bounds, or null when its surface is absent. */selector=>{
          const rect=document.querySelector(selector)?.getBoundingClientRect();
          return [selector,rect?[rect.x,rect.y,rect.width,rect.height].map(Math.round):null];
        })));
        assert.ok(await shot.evaluate(/** Return whether the page fits the viewport without horizontal overflow. */()=>document.documentElement.scrollWidth<=innerWidth));
        assert.ok(info['.hold-dock'][1]+info['.hold-dock'][3]<=viewport.height);
        if(mobile)assert.equal(info['.mobile-tabs'][1]+info['.mobile-tabs'][3],viewport.height);
        await shot.screenshot({path:join(evidence,viewport.width+'-'+label+'.png'),animations:'disabled'});
        if(mobile){
          await shot.locator('.trend-scene').scrollIntoViewIfNeeded();
          await shot.screenshot({path:join(evidence,viewport.width+'-'+label+'-trend.png'),animations:'disabled'});
        }
        screens.push({label,info});await shot.close();
      }
      const [baseline,candidate]=screens.map(/** Extract the recorded layout geometry for comparison with reference bounds. */item=>item.info);
      for(const selector of ['.sidebar','.topline','.global-search','.page-title','.work-overview','.status-orbit','.plot-columns','.hold-dock','.mobile-tabs']){
        const expected=baseline[selector],actual=candidate[selector];
        assert.ok(actual.every(/** Allow two pixels of layout rounding when comparing each coordinate. */(value,index)=>Math.abs(value-expected[index])<=2),selector+' '+JSON.stringify({expected,actual}));
      }
      results.push({viewport,screens});await pair.close();
    }
    await page.addInitScript(/** Set the requested theme before the workbench initializes. */()=>localStorage.setItem('a1-ui-theme','light'));
    await page.goto('http://127.0.0.1:5189/#page=records');
    await page.locator('.record-list .record-row').first().waitFor();
    await page.screenshot({path:join(evidence,'390-prototype-recordings.png'),animations:'disabled'});
    await page.goto(url);
    await page.getByRole('link',{name:'更多',exact:true}).click();
    await page.getByRole('button',{name:'录音指令',exact:true}).click();
    await page.locator('.record-list .record-row').first().waitFor();
    await page.screenshot({path:join(evidence,'390-formal-recordings.png'),animations:'disabled'});
    await page.locator('.record-line-title').first().click();
    const recordSheet=page.getByRole('dialog',{name:'录音详情',exact:true});
    await recordSheet.locator('.person-choice').first().waitFor();
    await recordSheet.locator('.person-choice').first().scrollIntoViewIfNeeded();
    assert.equal(await recordSheet.getByRole('button',{name:'确认并下派',exact:true}).isDisabled(),true);
    await page.screenshot({path:join(evidence,'390-formal-person.png'),animations:'disabled'});
    await page.goto(url+'?task_id='+taskId);
    await page.locator('.file-link').getByText('fixture.pdf',{exact:true}).scrollIntoViewIfNeeded();
    await page.locator('.attachments-picker').getByRole('button',{name:'选择文件'}).waitFor();
    await page.screenshot({path:join(evidence,'390-formal-attachment.png'),animations:'disabled'});
    await page.goto(url);
    await page.getByRole('button',{name:'筛选任务',exact:true}).click();
    const filters=page.getByRole('dialog',{name:'筛选任务',exact:true});
    await filters.getByLabel('事项类型').selectOption('execution');
    await filters.getByLabel('关注').selectOption('blocked');
    await filters.getByRole('button',{name:'应用筛选'}).click();
    await page.getByRole('heading',{name:'所有任务',exact:true}).waitFor();
    await page.locator('.status-cards button').nth(1).click();
    await page.locator('.status-cards button').nth(1).getAttribute('aria-pressed').then(/** Require each tested control to expose the expected accessibility state. */value=>assert.equal(value,'true'));
    await page.locator('.task-row').first().waitFor();
    assert.ok(requests.some(/** Select recorded requests matching the endpoint and query under assertion. */call=>call.path.endsWith('/tasks')&&call.query.kind==='execution'&&call.query.attention==='blocked'));
    assert.ok(requests.some(/** Select recorded requests matching the endpoint and query under assertion. */call=>call.path.endsWith('/tasks')&&call.query.status==='in_progress'));
    await page.getByRole('textbox',{name:'搜索姓名任务或编号'}).fill('巡检');
    await page.getByText('搜索结果「巡检」',{exact:true}).waitFor();
    await page.locator('.task-row').first().waitFor();
    await page.screenshot({path:join(evidence,'390-formal-tasks.png'),animations:'disabled'});
    await page.getByRole('link',{name:'消息',exact:true}).click();
    await page.locator('.messages-list .message-title').first().waitFor();
    await page.screenshot({path:join(evidence,'390-formal-messages.png'),animations:'disabled'});
    await page.getByRole('button',{name:'工作台提醒',exact:true}).click();
    await page.locator('.messages-list .message-title').first().waitFor();
    await page.screenshot({path:join(evidence,'390-formal-notices.png'),animations:'disabled'});


    assert.equal(requests.filter(/** Select mutation requests to prove the scenario remained read-only. */call=>call.method!=='GET').length,0);
    await writeFile(join(evidence,'geometry.json'),JSON.stringify(results,null,2)+'\n');
    console.log(JSON.stringify({passed:['1440×900 / 390×720 paired screens','7-day chart keyboard-accessible date buttons','mobile more and recording/people sheets, including scroll return','attachment controls displayed without writes','filter sheet, status cards and live search with server parameters','both inbox presentations'],requests:requests.length,writes:0},null,2));
  } else if(recordingPolish){
    await page.goto(url);
    await page.locator('.mobile-tabs').getByRole('link',{name:'更多',exact:true}).click();
    await page.getByRole('button',{name:'录音指令',exact:true}).click();
    const entry=page.getByRole('button',{name:/^同名人员核对录音，/});
    await entry.waitFor();
    assert.equal(await entry.count(),1);
    assert.equal(await page.getByText('同名人员核对录音',{exact:true}).count(),1);
    await entry.click();
    await page.getByText('工作台状态 尚未下派',{exact:true}).waitFor();
    await page.getByText('通讯录里有同名或读音相近的人，系统不会猜测接收人。',{exact:true}).waitFor();
    await page.locator('.record-more > summary').click();
    await page.getByText('完整转写 · 合成转写样本',{exact:true}).waitFor();
    assert.equal(await page.getByText('PERSON_SELECTION_REQUIRED',{exact:true}).isVisible(),false);
    await page.getByText('技术详情',{exact:true}).click();
    await page.getByText('PERSON_SELECTION_REQUIRED',{exact:true}).waitFor();
    await page.locator('.record-person-inline .person-choice input').first().check();
    await page.getByRole('button',{name:'确认并下派',exact:true}).click();
    await page.locator('.record-action-done .record-kicker').getByText('已下派 1 件',{exact:true}).waitFor();
    await page.getByRole('heading',{name:'录音详情',exact:true}).waitFor();
    await page.getByRole('button',{name:'关闭详情',exact:true}).click();
    await page.getByRole('checkbox',{name:'选择录音：同名人员核对录音'}).check();
    await page.getByRole('button',{name:'删除所选录音',exact:true}).click();
    await page.getByRole('button',{name:'确认删除 1 条',exact:true}).click();
    await page.getByText('尚未保存录音',{exact:true}).waitFor();
    await page.getByRole('button',{name:'查看已删除录音',exact:true}).click();
    const restore=page.getByRole('button',{name:'恢复录音：同名人员核对录音',exact:true});
    await restore.click();
    const before=requests.length;
    await page.getByRole('button',{name:'确认恢复',exact:true}).click();
    await page.getByText('暂无已删除录音',{exact:true}).waitFor();
    assert.equal(await restore.count(),0);
    const restoreRequests=requests.slice(before);
    assert.ok(restoreRequests.some(/** Select recorded requests matching the endpoint, method, and query under assertion. */call=>call.method==='GET'&&call.query.visibility==='deleted'));
    assert.ok(!restoreRequests.some(/** Select recording-list reads outside the deleted view to detect an incorrect restore refresh. */call=>call.method==='GET'&&call.path.endsWith('/recordings')&&call.query.visibility!=='deleted'));
    await page.getByRole('button',{name:'返回录音列表',exact:true}).click();
    await entry.waitFor();
    assert.equal(await entry.count(),1);
    assert.deepEqual(requests.filter(/** Select recorded requests matching the endpoint, method, and query under assertion. */call=>call.method==='POST').map(/** Extract recorded request paths for endpoint-order assertions. */call=>call.path),[
      '/api/v1/leader/person-selections/'+recId+'/select','/api/v1/leader/recordings/delete','/api/v1/leader/recordings/'+recId+'/restore']);
    assert.deepEqual(failures,[]);
    console.log(JSON.stringify({passed:['one management row','localized recording states and collapsed diagnostics','person selection heading, read only','restore refetches deleted view, no stale restore action, returns to active list'],mockHttp:true,requests:requests.length},null,2));
  } else if(recovery){
    await page.goto(url);
    await page.getByRole('button',{name:/所有任务 102 项/}).waitFor();
    const plot=page.locator('.plot-columns');
    await plot.getByRole('button',{name:/新增 102 项，完成 1 项/}).waitFor();
    assert.equal(requests.filter(/** Select recorded requests matching the endpoint and query under assertion. */call=>call.path.endsWith('/tasks')&&call.query.page_size==='100').length,2);
    trendState='partial';
    await page.getByText('部分记录缺少可核对的时间，相关趋势待核实。').waitFor({timeout:12000});
    assert.equal(await plot.getByRole('button',{name:/完成 待核实 项/}).count(),7);
    trendState='duplicate';
    await page.getByText('任务分页存在重复，趋势暂不可用').waitFor({timeout:12000});
    await page.locator('.mobile-tabs').getByRole('link',{name:'任务',exact:true}).click();
    const card=page.locator('.status-cards button').nth(1);
    await card.click();
    const list=page.locator('.main-scroll');
    await list.locator('.task-row').nth(11).scrollIntoViewIfNeeded();
    const before=await list.evaluate(/** Read the current scroll offset for restoration assertions. */el=>el.scrollTop);
    assert.ok(before>0);
    await list.locator('.task-row').first().evaluate(/** Activate the target element inside the page for navigation assertions. */button=>button.click());
    await page.getByRole('heading',{name:task.title}).waitFor();
    await page.goBack();
    await page.getByRole('heading',{name:'所有任务',exact:true}).waitFor();
    await page.waitForFunction(/** Wait until the restored scroll position matches the saved value within rounding tolerance. */expected=>Math.abs(document.querySelector('.main-scroll').scrollTop-expected)<2,before);
    assert.equal(await card.getAttribute('aria-pressed'),'true');
    await page.goForward();
    await page.getByRole('heading',{name:task.title}).waitFor();
    await page.locator('.mobile-tabs').getByRole('link',{name:'更多',exact:true}).click();
    await page.getByRole('button',{name:'录音指令',exact:true}).click();
    await page.getByRole('button',{name:/原转写录音/}).click();
    const resume=page.getByRole('button',{name:'继续查询同一远端对象（不重传）'});
    await resume.click();
    await page.getByText('原查询结果待核对。').waitFor();
    await page.getByRole('button',{name:'查询本地转写状态'}).click();
    await page.getByText('服务端转写状态 queued').waitFor();
    assert.ok(await resume.isDisabled());
    assert.equal(resumeWrites,1);
    assert.equal(requests.filter(/** Select recorded requests matching the endpoint, method, and query under assertion. */call=>call.method==='PUT'||call.method==='POST'&&!call.path.endsWith('/resume-read')).length,0);
    assert.ok(await page.getByRole('button',{name:'逐项继续处理'}).isDisabled());
    assert.deepEqual(failures,[]);
    console.log(JSON.stringify({passed:['complete two-page trend','missing completion timestamp','duplicate page fail-closed','browser back and forward, filters and scroll','existing ASR read-only resume, uncertain response and no re-upload','disabled per-action continuation'],mockHttp:true,requests:requests.length},null,2));
  } else if(restricted){
    await page.goto(url);
    await page.getByRole('button',{name:'账号与设置'}).click();
    await page.getByRole('button',{name:'指令草稿',exact:true}).filter({visible:true}).click();
    await page.locator('.draft').filter({hasText:'手动核对查询与任务'}).getByRole('button',{name:'继续核对'}).click();
    await page.getByRole('option',{name:/本地成员甲/}).waitFor({state:'attached'});
    assert.equal(requests.filter(/** Select recorded requests matching the endpoint and query under assertion. */call=>call.path.endsWith('/departments')).length,0);
    assert.ok(requests.some(/** Select recorded requests matching the endpoint and query under assertion. */call=>call.path.endsWith('/employees')));
    assert.deepEqual(failures,[]);
    console.log(JSON.stringify({passed:['counterpart-only draft candidates use flat authorized directory'],mockHttp:true,requests:requests.length},null,2));
  } else if(writes){
    await page.goto(url+'?task_id='+taskId);
    await page.getByRole('button',{name:'提交指令',exact:true}).click();
    const dialog=page.getByRole('dialog',{name:'提交补充指令'});
    await dialog.getByRole('textbox',{name:'补充指令',exact:true}).fill('请核对本地回执');
    await dialog.getByRole('button',{name:'发送指令'}).click();
    await page.getByText('外部推送已由平台受理，送达待核验。').waitFor();
    assert.equal(messageSent,true);
    await page.getByRole('button',{name:'账号与设置'}).click();
    await page.getByRole('button',{name:'指令草稿',exact:true}).filter({visible:true}).click();
    await page.locator('.draft').filter({hasText:'手动核对查询与任务'}).getByRole('button',{name:'继续核对'}).click();
    await page.getByRole('option',{name:/本地成员甲/}).waitFor({state:'attached'});
    await page.getByLabel(/已核对原文/).check();
    await page.getByRole('button',{name:'确认处理',exact:true}).click();
    await page.getByText('查询回执 receipt-one').waitFor();
    await page.getByText('当时进度').waitFor();
    await page.getByText('52',{exact:true}).waitFor();
    assert.deepEqual(failures,[]);
    console.log(JSON.stringify({passed:['supplemental message commit and delivery wording','manual confirmation fields and fixed query snapshot'],mockHttp:true,requests:requests.length},null,2));
  } else if(secondary){
    await page.goto(url);
    await page.getByRole('button',{name:'账号与设置'}).click();
    await page.locator('.mobile-tabs').getByRole('link',{name:'消息',exact:true}).click();
    await page.getByText('收到确认结果',{exact:true}).waitFor();
    await page.getByRole('button',{name:/收到确认结果/}).press('p');
    await page.getByText('置顶 · 收到确认结果',{exact:true}).click();
    await page.getByRole('heading',{name:'确认巡检情况'}).waitFor();
    await page.getByText('核实有异常',{exact:true}).waitFor();
    assert.equal(await page.getByRole('heading',{name:'领导验收',exact:true}).count(),0);
    await page.getByRole('button',{name:'工作台提醒',exact:true}).filter({visible:true}).click();
    await page.getByText('巡检提醒',{exact:true}).waitFor();
    await page.getByRole('button',{name:'标为已读',exact:true}).click();
    await page.getByText('未读 0 条',{exact:true}).waitFor();
    assert.ok(messagePinned&&noticeRead);
    await page.locator('.mobile-tabs').getByRole('link',{name:'团队',exact:true}).click();
    await page.getByRole('button',{name:'本地设施部',exact:true}).click();
    await page.getByRole('button',{name:'本地运维组',exact:true}).click();
    await page.getByRole('button',{name:'下一页'}).click();
    await page.getByRole('button',{name:/本地成员乙/}).click();
    await page.getByText('此处显示当前领导创建的事项，共 1 条。').waitFor();
    assert.ok(requests.some(/** Select recorded requests matching the endpoint and query under assertion. */call=>call.path.endsWith('/employees')&&call.query.department_id==='ops'&&call.query.page==='2'));
    assert.deepEqual(failures,[]);
    console.log(JSON.stringify({passed:['task inbox pin and detail link','confirmation result without execution controls','separate attention inbox read','department hierarchy and version-bound pagination, scoped employee detail'],mockHttp:true,requests:requests.length},null,2));
  } else {
  if(!entryContract){
  await page.goto(url);
  await page.getByRole('heading',{name:'工作全貌',exact:true}).waitFor();
  await page.locator('.mobile-tabs').getByRole('link',{name:'任务',exact:true}).click();
  await page.getByRole('button',{name:'筛选任务',exact:true}).click();
  const filters=page.getByRole('dialog',{name:'筛选任务',exact:true});
  await filters.getByLabel('事项类型').selectOption('execution');
  await filters.getByLabel('关注').selectOption('blocked');
  await filters.getByRole('button',{name:'应用筛选'}).click();
  await page.getByRole('button',{name:'下一页'}).click();
  await page.getByText('第 2 / 3 页 · 共 41 条').waitFor();
  assert.ok(requests.some(/** Select recorded requests matching the endpoint and query under assertion. */call=>call.path.endsWith('/tasks')&&call.query.page==='2'&&call.query.kind==='execution'&&call.query.attention==='blocked'));
  }
  await page.goto(url+'?task_id='+taskId);
  await page.getByRole('heading',{name:task.title}).waitFor();
  await page.getByRole('button',{name:'验收处理',exact:true}).click();
  await page.getByLabel('验收意见').fill('已核对原记录');
  await page.getByLabel('处理结果').selectOption('accept');
  await page.getByRole('button',{name:'提交验收'}).click();
  await page.getByRole('button',{name:'核对原验收'}).waitFor();
  await page.getByRole('button',{name:'核对原验收'}).click();
  await page.locator('.progress-title').getByText('72%').waitFor();
  await page.locator('.detail-summary .status').getByText('已完成').waitFor();
  assert.equal(requests.filter(/** Select recorded requests matching the endpoint and query under assertion. */call=>call.path.endsWith('/review')).length,1);
  assert.equal(requests.filter(/** Select recorded requests matching the endpoint and query under assertion. */call=>call.path.includes('/review-receipts/')).length,1);
  await page.goto(url+'?task_id='+hiddenId);
  await page.getByText('该记录不存在或当前账号无权访问').waitFor();
  assert.equal(await page.getByRole('heading',{name:task.title}).count(),0);
  await page.goto(url);
  const hold=page.getByRole('button',{name:'按住说话'});
  await hold.waitFor();
  await hold.focus();
  await page.keyboard.down('Space');
  await page.getByText('松开发送 · 移入上方取消').waitFor();
  await page.waitForTimeout(450);
  await page.keyboard.up('Space');
  await page.getByRole('dialog',{name:'刚才的录音',exact:true}).waitFor();
  assert.notEqual(new URL(page.url()).hash,'#page=records');
  assert.equal(uploads,1);
  assert.equal(record.id,recId);
  assert.ok(requests.some(/** Select recorded requests matching the endpoint, method, and query under assertion. */call=>call.method==='GET'&&call.path==='/api/v1/leader/recordings/'+recId));
  await page.getByRole('dialog',{name:'刚才的录音',exact:true}).getByRole('button',{name:'关闭',exact:true}).click();
  await page.getByRole('button',{name:'文字指令',exact:true}).filter({visible:true}).click();
  await page.getByLabel('原始指令').fill('本地草稿接线核对');
  await page.getByRole('button',{name:'存草稿',exact:true}).click();
  await page.getByText('本地草稿接线核对',{exact:true}).waitFor();
  assert.equal(createdEditorDraft.source_type,'manual_text');
  assert.equal(createdEditorDraft.recording_id,undefined);
  assert.ok(await page.evaluate(/** Return whether document width fits the viewport within the asserted tolerance. */()=>document.documentElement.scrollWidth<=innerWidth));
  await page.getByRole('button',{name:'账号与设置'}).click();
  await page.getByRole('heading',{name:'更多',exact:true}).waitFor();
  await page.getByRole('button',{name:'退出登录'}).filter({visible:true}).click();
  await page.getByText('已退出登录，点击按钮可重新登录。').waitFor();
  assert.equal(await page.getByRole('heading',{name:'工作概览'}).count(),0);
  assert.deepEqual(failures,[]);
  assert.equal(requests.filter(/** Select recorded requests matching the endpoint and query under assertion. */call=>call.path.includes('/demo-login')).length,0);
  await context.close();

  const second=await browser.newPage();expired=false;force401=true;
  await second.goto(url);
  await second.getByText('会话已失效，请在钉钉重新登录。').waitFor();
  force401=false;wrongRole=true;
  await second.goto(url);
  await second.getByText('请使用已获授权的钉钉领导账号').waitFor();
  await second.close();
  console.log(JSON.stringify({passed:[...(!entryContract?['server overview','combined filters and pagination']:[]),'authorized and forbidden deep links','uncertain review receipt, no duplicate write','original WebM upload + unknown-response recovery','manual draft','mobile layout smoke','logout','401 isolation','role mismatch'],mockHttp:true,requests:requests.length},null,2));
  }
} finally {
  await browser.close();
  await new Promise(/** Resolve after the fixture server has closed. */resolve=>server.close(resolve));
}
