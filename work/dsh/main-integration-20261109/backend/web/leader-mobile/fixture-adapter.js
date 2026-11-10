// Non-sensitive, invented records for local page acceptance. Reload resets all data.
export function createFixtureAdapter() {
  const tomorrowAt15=()=>{const d=new Date(Date.now()+28800000);d.setUTCDate(d.getUTCDate()+1);d.setUTCHours(7,0,0,0);return d.toISOString();};
  const now=()=>new Date().toISOString(), day=n=>new Date(Date.now()+n*86400000).toISOString();
  const leader={id:'fixture-leader',name:'林志远（合成）',role:'leader'};
  const members=[{id:'fixture-install',name:'王志明',department:'安装部'},{id:'fixture-buy',name:'王志明',department:'采购部'},{id:'fixture-store',name:'李晓峰',department:'仓储部'}];
  const input={id:'fixture-input-01',source_id:'fixture-source-01',state:'confirmed',text:'请安装部王志明完成模拟设备检查，并提交检查记录。',created_at:now(),transcript_origin:'synthetic_fixture',transcription_provider:'synthetic_fixture',actions:[],confirmed_actions:[]};
  const tasks=[
    ['FIXTURE-001','检查东区设备电源并提交记录','in_progress',65,members[0],-1],
    ['FIXTURE-002','核对备件采购清单','open',0,members[1],1],
    ['FIXTURE-003','验收仓储盘点结果','awaiting_acceptance',100,members[2],2],
    ['FIXTURE-004','整理安装现场交接资料','completed',100,members[0],-2]
  ].map(([id,title,status,progress_percent,assignee,days])=>({id,title,status,progress_percent,assignee,kind:'execution',version:1,due_at:day(days),updated_at:now(),input_id:input.id,confirmation_method:'human',source:{transcript_origin:'synthetic_fixture'},progress:[{updated_at:now(),progress_percent,content:'合成进展：已完成阶段检查。',artifact:'合成检查记录（无真实附件）'}],reviews:[],timeline:[{event:'input_confirmed',created_at:now(),actor:leader}]}));
  tasks[0].current_blockers={state:'active'};
  if(new URLSearchParams(location.search).get('fixture_badges')==='1'){tasks[0].title='合成：检查东区设备电源、补充现场照片并提交完整交接记录（用于验证长标题换行）';tasks[0].attention=['overdue','blocked'];tasks[1].attention=['due_soon'];tasks[2].due_at=day(-1);tasks[2].attention=['overdue','blocked'];}
  const fixturePersons=new URLSearchParams(location.search).get('fixture_person_selection')==='1';
  const fixtureNotifications=fixturePersons||new URLSearchParams(location.search).get('fixture_notifications')==='1';
  const fixtureUnread=new URLSearchParams(location.search).get('fixture_notification_unread')==='1';
  const notificationPolling={interval_ms:15000,request_timeout_ms:5000,max_inflight:1,max_consecutive_failures:3,pause_when_hidden:true,stop_on_auth_error:true};
  let notificationRevision=1,bulkApplied=false;const notificationItems=fixtureNotifications?[{id:'fixture-notification-current',event_kind:'current_attention',task_id:'FIXTURE-001',resource_kind:'task',task_kind:'execution',task_title:tasks[0].title,task_status:tasks[0].status,reasons:['overdue','blocked'],epoch:1,active:true,occurred_at:null,observed_at:now(),updated_at:now(),read:true,read_at:now(),scope:'workbench_only'}]:[];
  if(fixtureNotifications&&fixtureUnread)notificationItems.unshift({id:'fixture-notification-entered',event_kind:'entered_attention',task_id:'FIXTURE-002',resource_kind:'task',task_kind:'execution',task_title:tasks[1].title,task_status:tasks[1].status,reasons:['due_soon'],epoch:1,active:true,occurred_at:now(),observed_at:now(),updated_at:now(),read:false,read_at:null,scope:'workbench_only'});
  if(fixtureNotifications&&new URLSearchParams(location.search).get('fixture_notifications_many')==='1')for(let n=1;n<=18;n++)notificationItems.push({id:'fixture-notification-list-'+n,event_kind:'current_attention',task_id:'FIXTURE-001',resource_kind:'task',task_kind:'execution',task_title:'合成提醒 '+n+'：设备检查与交接记录',task_status:'in_progress',reasons:['blocked'],epoch:1,active:true,occurred_at:null,observed_at:now(),updated_at:now(),read:true,read_at:now(),scope:'workbench_only'});
  const fixtureRecordingManagement=new URLSearchParams(location.search).get('fixture_recording_management')==='1';
  const fixtureDirectory=new URLSearchParams(location.search).get('fixture_directory')==='1';
  const fixtureDirectoryCap=fixtureDirectory||new URLSearchParams(location.search).get('fixture_directory_unconfigured')==='1';
  const directoryDepartments=[{id:'fixture-dept-root',parent_id:null,name:'合成企业'},{id:'fixture-dept-install',parent_id:'fixture-dept-root',name:'安装部'},{id:'fixture-dept-east',parent_id:'fixture-dept-install',name:'东区安装组'},{id:'fixture-dept-buy',parent_id:'fixture-dept-root',name:'采购部'},{id:'fixture-dept-empty',parent_id:'fixture-dept-root',name:'合成空部门'}];
  const directoryEmployees=[{id:'fixture-directory-user-1',name:'王志明',departments:[directoryDepartments[1],directoryDepartments[2]],assignable:true,availability:'present',identity_source:'dingtalk',account_activated:true},{id:'fixture-directory-user-2',name:'王志明',departments:[directoryDepartments[3]],assignable:true,availability:'present',identity_source:'dingtalk',account_activated:null},{id:'fixture-directory-user-3',name:'李晓峰',departments:[directoryDepartments[1],directoryDepartments[3]],assignable:true,availability:'present',identity_source:'dingtalk',account_activated:true}];
  const fixturePath=id=>{const path=[],seenIds=new Set();let d=directoryDepartments.find(x=>x.id===id);while(d&&!seenIds.has(d.id)){seenIds.add(d.id);path.unshift({id:d.id,name:d.name});d=directoryDepartments.find(x=>x.id===d.parent_id);}return path;};
  for(const d of directoryDepartments){d.path=fixturePath(d.id);d.source_dept_id=d.id;d.source_parent_dept_id=d.parent_id;const subtree=new Set([d.id]);let changed=true;while(changed){changed=false;for(const x of directoryDepartments)if(subtree.has(x.parent_id)&&!subtree.has(x.id)){subtree.add(x.id);changed=true;}}d.direct_employee_count=directoryEmployees.filter(e=>e.departments.some(x=>x.id===d.id)).length;d.subtree_employee_count=directoryEmployees.filter(e=>e.departments.some(x=>subtree.has(x.id))).length;}
  for(const e of directoryEmployees)e.departments=e.departments.map(d=>({id:d.id,name:d.name,path:fixturePath(d.id)}));
  const directoryVersions={roster_revision:'fixture-directory-r1',authorization_revision:1};
  let signedIn=false; const recordings=[],jobs=[],inputs=[input],history=[{event:'input_confirmed',created_at:now(),resource_id:input.id,actor:leader,details:{confirmation_method:'human'}}];
  if(new URLSearchParams(location.search).get('fixture_recordings')==='1'){
    recordings.push({id:'fixture-recording-linked',title:'合成设备检查录音',filename:'linked.webm',created_at:now(),version:1,sha256:'0'.repeat(64),workflow:{state:'succeeded',code:null,terminal:true,retry_allowed:false,evidence_kind:'synthetic_fixture',deadline_at:null},dispatch:{state:'dispatched',scope:'workbench_only',resource_ids:['FIXTURE-001'],revision:1,notifications_sent:false},instruction:{input_id:input.id,version:1,state:'confirmed',text:input.text,revision:1,resources:[{action_id:'fixture-action-01',resource_kind:'task',resource_id:'FIXTURE-001',version:tasks[0].version,category:'execution',status:tasks[0].status,title:tasks[0].title,assignee:tasks[0].assignee,due_at:tasks[0].due_at,no_due:false}],history:[]}});
    recordings.push({id:'fixture-recording-blocked',title:'合成待编辑录音',filename:'blocked.webm',created_at:now(),version:1,sha256:'1'.repeat(64),workflow:{state:'blocked',code:'ASR_NOT_CONFIGURED',terminal:true,retry_allowed:false,evidence_kind:null,deadline_at:null},dispatch:{state:'not_dispatched',scope:'workbench_only',resource_ids:[],revision:0,notifications_sent:false},instruction:null});
  }
  if(new URLSearchParams(location.search).get('fixture_recording_long_names')==='1')for(const r of recordings)r.title='合成超长录音名称：设备检查、安装协调、仓储盘点与跨部门工作确认记录-'+r.title;
  const selection={id:'fixture-person-recording',recording_id:'fixture-person-recording',recording_version:9,selection_version:1,state:'pending',original_text:'请王志明完成合成检查，不设截止时间。',mention:'王志明',roster_revision:'fixture-roster-v1',action_id:'fixture-person-action',candidates:members.slice(0,2).map(x=>({...x,ranking_basis:'exact_name'})),scope:'workbench_only',synthetic:true,dispatched:false,stale:false};
  if(fixturePersons)notificationItems.unshift({id:'fixture-person-notice',type:'person_selection',selection_id:selection.id,recording_id:selection.recording_id,task_id:null,task_title:'待选择员工 · 尚未下派',selection_state:'pending',reasons:['person_selection'],epoch:1,active:true,read:false,read_at:null,occurred_at:now(),observed_at:now(),updated_at:now(),scope:'workbench_only'});
  const canonical=value=>Array.isArray(value)?value.map(canonical):value&&typeof value==='object'?Object.fromEntries(Object.keys(value).sort().map(k=>[k,canonical(value[k])])):value;
  const signature=value=>JSON.stringify(canonical(value));
  const seen=new Map();
  const response=(value,status=200)=>new Response(JSON.stringify(value),{status,headers:{'Content-Type':'application/json'}});
  const fail=(code,status=409)=>response({error:{code}},status);
  return async function request(path,options={}) {
    const u=new URL(path,'http://localhost'),p=u.pathname.replace('/api/v1/demo-mvp',''),method=options.method||'GET';
    const body=typeof options.body==='string'?JSON.parse(options.body):{};
    if(p==='/api/v1/trial/auth/demo-options')return response({options:[{option_id:'fixture-only',...leader}]});
    if(p==='/api/v1/trial/auth/demo-login'){signedIn=true;return response({ok:true});}
    if(p==='/api/v1/trial/auth/logout'){signedIn=false;return response({ok:true});}
    if(!signedIn)return fail('UNAUTHENTICATED',401);
    if((p==='/api/v1/leader/notifications/read-all'||p==='/api/v1/leader/notifications/clear-all')&&method==='POST'){
      if(!fixtureNotifications)return fail('FEATURE_DISABLED',403);
      if(Object.keys(body).sort().join(',')!=='expected_revision,idempotency_key'||typeof body.idempotency_key!=='string'||!Number.isInteger(body.expected_revision))return fail('INVALID_REQUEST',422);
      const bulkKey=p+':'+body.idempotency_key,prior=seen.get(bulkKey),sig=signature(body);
      if(prior)return prior.signature===sig?response({...prior.value,revision:notificationRevision,unread_count:notificationItems.filter(x=>!x.hidden&&!x.read).length,replayed:true}):fail('IDEMPOTENCY_CONFLICT',409);
      if(new URLSearchParams(location.search).get('fixture_notification_bulk_conflict')==='1')return fail('NOTIFICATION_SNAPSHOT_CHANGED',409);
      if(body.expected_revision!==notificationRevision)return fail('NOTIFICATION_SNAPSHOT_CHANGED',409);
      if(new URLSearchParams(location.search).get('fixture_notification_bulk_error')==='1')return fail('FIXTURE_NOTIFICATION_BULK_ERROR',503);
      const action=p.endsWith('read-all')?'read_all':'clear_all';let affected=0;
      for(const x of notificationItems){if(x.hidden)continue;if(action==='read_all'&&!x.read){x.read=true;x.read_at=now();affected++;}if(action==='clear_all'){x.hidden=true;x.hidden_at=now();affected++;}}
      if(affected)notificationRevision++;bulkApplied=true;
      const value={action,affected_count:affected,revision:notificationRevision,unread_count:notificationItems.filter(x=>!x.hidden&&!x.read).length,snapshot_revision:body.expected_revision,replayed:false,scope:'workbench_only'};
      seen.set(bulkKey,{signature:sig,value:structuredClone(value)});
      if(new URLSearchParams(location.search).get('fixture_notification_bulk_unknown')==='1')return fail('FIXTURE_UNKNOWN_OUTCOME',503);
      return response(value);
    }
    const cacheKey=body.idempotency_key?`${p}:${body.idempotency_key}`:null;
    if(cacheKey&&seen.has(cacheKey)){const prior=seen.get(cacheKey);return prior.signature===signature(body)?response(prior.value):fail('IDEMPOTENCY_CONFLICT');}
    const done=value=>{if(cacheKey)seen.set(cacheKey,{signature:signature(body),value:structuredClone(value)});return response(value);};
    if(p==='/session')return response({organization:{id:'fixture-org'},user:leader,features:{internal_attention_notifications:fixtureNotifications,person_selection:fixturePersons,assignable_employees:fixtureDirectoryCap,recipient_selection:false,recording_management:fixtureRecordingManagement}});
    if(p==='/api/v1/leader/config')return response({features:{internal_attention_notifications:fixtureNotifications,person_selection:fixturePersons,assignable_employees:fixtureDirectoryCap,recipient_selection:false,recording_management:fixtureRecordingManagement},notifications:{enabled:fixtureNotifications,scope:'workbench_only',external_push:false,polling:notificationPolling},workflow:{instruction_update_enabled:true,scope:'workbench_only',notifications_enabled:false,asr_configured:false,model_configured:false,automatic_recording_dispatch_enabled:false,provider_evidence:'not_configured',polling_budget:{interval_ms:1500,max_reads:120,max_seconds:180}},recording:{max_bytes:20971520,transcription:{provider:'synthetic_fixture',mode:'synthetic_fixture',configured:true,enabled:true,verified:false,external_upload_enabled:false,notice:'浏览器内合成数据，刷新重置；没有连接真实转写服务'}}});
    if(p==='/api/v1/leader/directory/status')return response({state:fixtureDirectory?'fresh':'not_configured',...directoryVersions,source:'dingtalk',synced_at:now(),expires_at:day(1),counts:{employees:directoryEmployees.length,departments:directoryDepartments.length-1,memberships:directoryEmployees.reduce((n,e)=>n+e.departments.length,0)},last_sync:null,dispatch_scope:'all_enterprise_with_descendants',login_scope:'owner_only',simulation:true});
    if(p==='/api/v1/leader/departments')return fixtureDirectory?response({items:directoryDepartments,...directoryVersions}):fail('DIRECTORY_NOT_READY',503);
    if(p==='/api/v1/leader/employees'||p.startsWith('/api/v1/leader/employees/')){
      if(!fixtureDirectory)return fail('DIRECTORY_NOT_READY',503);
      if(u.searchParams.get('roster_revision')!==directoryVersions.roster_revision||u.searchParams.get('authorization_revision')!==String(directoryVersions.authorization_revision))return fail('DIRECTORY_VERSION_CHANGED',409);
      if(p==='/api/v1/leader/employees'){
        const dept=u.searchParams.get('department_id'),q=(u.searchParams.get('q')||'').trim(),ids=new Set(dept?[dept]:[]);if(dept&&!directoryDepartments.some(d=>d.id===dept))return fail('INVALID_DEPARTMENT',422);
        if(dept&&u.searchParams.get('include_descendants')!=='false'){let changed=true;while(changed){changed=false;for(const d of directoryDepartments)if(ids.has(d.parent_id)&&!ids.has(d.id)){ids.add(d.id);changed=true;}}}
        const matches=directoryEmployees.filter(e=>e.name.includes(q)&&(!dept||e.departments.some(d=>ids.has(d.id))));const page=Number(u.searchParams.get('page')||1),size=Number(u.searchParams.get('page_size')||50);
        return response({items:matches.slice((page-1)*size,page*size),total:matches.length,page,page_size:size,has_more:page*size<matches.length,...directoryVersions});
      }
      const employee=directoryEmployees.find(e=>p==='/api/v1/leader/employees/'+e.id);if(!employee)return fail('NOT_FOUND',404);
      return response({employee,tasks:{items:employee.id==='fixture-directory-user-1'?[{id:'fixture-directory-task-1',title:'合成员工的本人检查任务',status:'in_progress'},{id:'fixture-directory-task-2',title:'合成员工的本人验收任务',status:'awaiting_acceptance'}]:[],total:employee.id==='fixture-directory-user-1'?2:0,scope:'created_by_current_owner',statuses:['open','in_progress','returned','awaiting_acceptance']},...directoryVersions});
    }
    if(p==='/api/v1/leader/person-selections'&&method==='GET')return fixturePersons?response({items:selection.state==='pending'?[selection]:[],scope:'workbench_only',synthetic:true,single_action_only:true}):fail('FEATURE_DISABLED',403);
    if(p==='/api/v1/leader/person-selections/'+selection.recording_id&&method==='GET')return fixturePersons?response(selection):fail('FEATURE_DISABLED',403);
    if(p==='/api/v1/leader/person-selections/'+selection.recording_id+'/select'&&method==='POST'){
      if(!fixturePersons)return fail('FEATURE_DISABLED',403);
      if(Object.keys(body).sort().join(',')!=='action_id,candidate_id,idempotency_key,recording_version,roster_revision,selection_version')return fail('INVALID_REQUEST',422);
      if(body.recording_version!==selection.recording_version||body.selection_version!==selection.selection_version||body.roster_revision!==selection.roster_revision||body.action_id!==selection.action_id)return fail('VERSION_CONFLICT',409);
      const chosen=selection.candidates.find(c=>c.id===body.candidate_id);if(!chosen)return fail('CANDIDATE_UNAVAILABLE',404);
      selection.state='applied';selection.dispatched=true;selection.selection_version++;selection.recording_version++;
      const resource={resource_id:'fixture-person-task',resource_kind:'task',title:'合成检查',assignee:chosen,version:1,status:'open'};
      const result={recording:{id:selection.recording_id,version:selection.recording_version,workflow:{state:'succeeded',evidence_kind:'owner_selection'}},instruction:{resources:[resource],text:selection.original_text},resources:[resource],selection:structuredClone(selection),simulation:true,external_notifications_sent:false,operation:'created'};
      return done(result);
    }
    if(p==='/api/v1/leader/notifications'&&method==='GET'){
      if(!fixtureNotifications)return fail('FEATURE_DISABLED',403);
      if(new URLSearchParams(location.search).get('fixture_notification_error')==='1'||bulkApplied&&new URLSearchParams(location.search).get('fixture_notification_after_bulk_get_error')==='1')return fail('FIXTURE_NOTIFICATION_ERROR',503);
      const after=u.searchParams.get('after_revision');const unchanged=after!==null&&Number(after)===notificationRevision;
      return response({items:unchanged?[]:notificationItems.filter(x=>!x.hidden).map(x=>({...x})),unread_count:notificationItems.filter(x=>!x.hidden&&!x.read).length,next_cursor:null,revision:notificationRevision,unchanged,polling:notificationPolling});
    }
    const noticeToRead=notificationItems.find(x=>!x.hidden&&p==='/api/v1/leader/notifications/'+x.id+'/read');
    if(noticeToRead&&method==='POST'){
      if(!fixtureNotifications)return fail('FEATURE_DISABLED',403);
      if(new URLSearchParams(location.search).get('fixture_notification_read_error')==='1')return fail('FIXTURE_NOTIFICATION_READ_ERROR',503);
      if(Object.keys(body).length!==1||typeof body.idempotency_key!=='string')return fail('INVALID_REQUEST',422);
      if(!noticeToRead.read){noticeToRead.read=true;noticeToRead.read_at=now();notificationRevision++;}
      return done({item:{...noticeToRead},unread_count:notificationItems.filter(x=>!x.hidden&&!x.read).length,revision:notificationRevision});
    }
    if(p==='/members')return response({items:members});
    if(p==='/requests'||p==='/receipts')return response({items:[]});
    if(p==='/tasks')return response({items:tasks});
    if(p==='/inputs'&&method==='GET')return response({items:inputs});
    if(p==='/api/v1/leader/history')return response({items:history,total:history.length});
    if(p==='/api/v1/leader/tasks') {
      const q=(u.searchParams.get('q')||'').toLowerCase(),status=u.searchParams.get('status'),department=u.searchParams.get('department');
      const items=tasks.filter(t=>[t.id,t.title,t.assignee.name,t.assignee.department].join(' ').toLowerCase().includes(q)&&(!status||status==='all'||t.status===status)&&(!department||t.assignee.department===department));
      const page=Number(u.searchParams.get('page')||1),page_size=Number(u.searchParams.get('page_size')||50);
      return response({items:items.slice((page-1)*page_size,page*page_size),total:items.length,page,page_size});
    }
    const task=tasks.find(t=>p==='/api/v1/leader/tasks/'+t.id);if(task)return response(task);
    const review=tasks.find(t=>p==='/tasks/'+t.id+'/review');
    if(review){if(body.version!==review.version||review.status!=='awaiting_acceptance')return fail('VERSION_CONFLICT');review.status=body.decision==='accept'?'completed':'returned';review.version++;review.reviews.push({decision:body.decision,reason:body.reason,updated_at:now()});history.unshift({event:'task_reviewed',created_at:now(),resource_id:review.id,actor:leader});return done(review);}
    const foundInput=inputs.find(i=>p==='/inputs/'+i.id);if(foundInput)return response(foundInput);
    const confirm=inputs.find(i=>p==='/inputs/'+i.id+'/confirm');
    if(confirm){if(confirm.state!=='draft'||confirm.version!==body.version)return fail('VERSION_CONFLICT');confirm.state='confirmed';confirm.version++;confirm.confirmed_actions=body.actions;for(const a of body.actions)tasks.push({id:'FIXTURE-'+crypto.randomUUID(),title:a.title,status:'open',version:1,kind:a.category,assignee:members.find(m=>m.id===a.assignee_id),due_at:a.due_at,no_due:a.no_due,progress_percent:0,updated_at:now(),input_id:confirm.id,source:{transcript_origin:confirm.transcript_origin},confirmation_method:'human'});history.unshift({event:'input_confirmed',created_at:now(),resource_id:confirm.id,actor:leader,details:{confirmation_method:'human'}});return done(confirm);}
    if(p==='/api/v1/leader/recordings'&&method==='GET')return response({items:recordings.filter(r=>u.searchParams.get('visibility')==='all'||(u.searchParams.get('visibility')==='deleted'?r.deleted===true:r.deleted!==true))});
    if(fixtureRecordingManagement&&p==='/api/v1/leader/recordings/delete'&&method==='POST'){const conflicts=(body.items||[]).filter(x=>!recordings.some(r=>r.id===x.recording_id&&r.version===x.version&&!r.deleted));if(conflicts.length)return response({error:{code:'RECORDING_BATCH_CONFLICT',details:{items:conflicts.map(x=>({recording_id:x.recording_id,code:'VERSION_CONFLICT'}))}}},409);const items=body.items.map(x=>{const r=recordings.find(r=>r.id===x.recording_id);r.deleted=true;r.deleted_at=now();r.deleted_by=leader.id;r.version++;if(r.workflow?.state==='processing')r.workflow={...r.workflow,state:'cancelled',terminal:true,code:'RECORDING_SOFT_DELETED'};return r;});return done({items,operation:'deleted',tasks_preserved:true,external_notifications_sent:false});}
    const restoreRec=recordings.find(r=>p==='/api/v1/leader/recordings/'+r.id+'/restore');if(fixtureRecordingManagement&&restoreRec&&method==='POST'){if(!restoreRec.deleted||restoreRec.version!==body.version)return fail('VERSION_CONFLICT');restoreRec.deleted=false;restoreRec.deleted_at=null;restoreRec.deleted_by=null;restoreRec.version++;return done({recording:restoreRec,operation:'restored',tasks_preserved:true,automatic_processing_resumed:false});}
    if(p==='/api/v1/leader/recordings'&&method==='POST'){const r={...body,id:'fixture-recording-'+crypto.randomUUID(),version:1,created_at:now(),workflow:{state:'awaiting_audio',code:null,terminal:false,retry_allowed:false,evidence_kind:null,deadline_at:null},dispatch:{state:'not_dispatched',scope:'workbench_only',resource_ids:[],revision:0,notifications_sent:false},instruction:null};recordings.push(r);return done(r);}
    const instructionRec=recordings.find(r=>p==='/api/v1/leader/recordings/'+r.id+'/instruction');
    if(instructionRec&&method==='POST'){
      const allowed=['idempotency_key','version','input_version','resource_versions','text'];
      if(Object.keys(body).sort().join(',')!==allowed.sort().join(',')||typeof body.text!=='string'||!body.text.trim()||body.text.length>10000)return fail('INVALID_INSTRUCTION',400);
      if(body.version!==instructionRec.version||body.input_version!==(instructionRec.instruction?.version??null))return fail('VERSION_CONFLICT');
      const prior=instructionRec.instruction,resources=prior?.resources?.filter(x=>['task','task_request'].includes(x.resource_kind))||[];
      if(Object.keys(body.resource_versions||{}).length!==resources.length||resources.some(x=>body.resource_versions?.[x.resource_id]!==x.version))return fail('VERSION_CONFLICT');
      if(!body.text.includes('安装部王志明')||!body.text.includes('不设期限'))return fail('PERSON_OR_DUE_UNRESOLVED',409);
      let operation;
      if(prior){
        const resource=resources[0],task=tasks.find(t=>t.id===resource?.resource_id);
        if(!task||task.status==='completed'||task.status==='awaiting_acceptance')return fail('ACTION_SET_CHANGE_UNSUPPORTED');
        task.title=body.text.trim();task.version++;task.updated_at=now();resource.title=task.title;resource.version=task.version;
        prior.history.push({at:now(),text:prior.text});prior.text=body.text.trim();prior.version++;prior.revision++;instructionRec.dispatch.state='updated';operation='updated';
      }else{
        const task={id:'FIXTURE-'+crypto.randomUUID(),title:body.text.trim(),status:'open',version:1,kind:'execution',assignee:members[0],no_due:true,progress_percent:0,updated_at:now(),input_id:'fixture-input-'+crypto.randomUUID(),source:{transcript_origin:'manual'},confirmation_method:'automatic_workbench'};
        tasks.push(task);
        instructionRec.instruction={input_id:task.input_id,version:1,state:'confirmed',text:body.text.trim(),revision:1,resources:[{action_id:'fixture-action',resource_kind:'task',resource_id:task.id,version:task.version,category:'execution',status:task.status,title:task.title,assignee:task.assignee,due_at:null,no_due:true}],history:[]};
        instructionRec.dispatch={state:'dispatched',scope:'workbench_only',resource_ids:[task.id],revision:1,notifications_sent:false};operation='created';
      }
      instructionRec.version++;
      return done({recording:instructionRec,instruction:instructionRec.instruction,operation,resources:instructionRec.instruction.resources,simulation:true,external_notifications_sent:false});
    }
    const rec=recordings.find(r=>p==='/api/v1/leader/recordings/'+r.id);if(rec)return response(rec);
    const audio=recordings.find(r=>p==='/api/v1/leader/recordings/'+r.id+'/audio');
    if(audio){const bytes=await options.body.arrayBuffer();audio.sha256=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),n=>n.toString(16).padStart(2,'0')).join('');audio.byte_size=bytes.byteLength;audio.audio_url=URL.createObjectURL(options.body);audio.version++;audio.workflow={state:'blocked',code:'ASR_NOT_CONFIGURED',terminal:true,retry_allowed:false,evidence_kind:null,deadline_at:null};return response(audio);}
    if(p==='/api/v1/leader/transcription-jobs')return response({items:jobs.filter(j=>j.recording_id===u.searchParams.get('recording_id')).reverse()});
    const forJob=recordings.find(r=>p==='/api/v1/leader/recordings/'+r.id+'/transcription-jobs');
    if(forJob){const old=jobs.find(j=>j.recording_id===forJob.id);if(old)return done(old);const draft={id:'fixture-input-'+crypto.randomUUID(),version:1,recording_id:forJob.id,source_id:'fixture-local',state:'draft',text:'请安装部王志明明天下午三点前完成模拟设备检查。',created_at:now(),transcript_origin:'synthetic_fixture',transcription_provider:'synthetic_fixture',actions:[{action_id:'fixture-action',title:'完成模拟设备检查',category:'execution',assignee_id:members[0].id,due_at:tomorrowAt15(),person_resolution:{basis:['本地合成场景，需人工核对']}}]};inputs.push(draft);forJob.input_id=draft.id;const job={id:'fixture-job-'+crypto.randomUUID(),recording_id:forJob.id,version:1,state:'needs_review',phase:'import',provider:{name:'synthetic_fixture',mode:'synthetic_fixture',verified:false},transcript:{origin:'synthetic_fixture',completeness:'full'},input_id:draft.id,input:draft,allowed_actions:{refresh:true,cancel:false,resume_read:false}};jobs.push(job);return done(job);}
    return fail('FIXTURE_ROUTE_NOT_SUPPORTED',400);
  };
}
