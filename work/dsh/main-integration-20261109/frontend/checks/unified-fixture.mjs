/**
 * Provide in-memory unified tasks, messages, and mutation receipts for preview-server.mjs.
 * Synthetic sent and received tasks cover execution, report, confirmation, returned, and blocked states.
 * Mutations advance versions and revisions; receipts retain committed submission outcomes.
 */
const now=new Date().toISOString(),due=new Date(Date.now()+86400000).toISOString();
const id=/** Build a deterministic UUID-shaped fixture identifier from a numeric suffix. */n=>`${String(n).padStart(8,'0')}-1111-4111-8111-111111111111`;
const self={id:'contract-leader',name:'林晨',department:'项目协调'},zhou={id:'zhou',name:'周宁',department:'工程管理'},chen={id:'chen',name:'陈明',department:'设备运维'};
const make=/** Build a synthetic task with relationship-specific actors and status-specific progress. */(n,title,relationship,status,kind='execution')=>({id:id(n),version:1,title,relationship,status,kind,created_at:now,due_at:due,created_by:relationship==='received'?zhou:self,assignee:relationship==='received'?self:chen,progress_percent:status==='awaiting_acceptance'?80:status==='in_progress'?40:0,receipt:{state:status==='open'?'unacknowledged':'acknowledged'},attention:status==='awaiting_acceptance'?['review']:[],progress:status==='awaiting_acceptance'?[{content:'检查已完成，请核对成果。',artifact:'已整理验收记录。',updated_at:now}]:[],reviews:[],attachments:[],timeline:[],source:{text:title}});
const rows=[make(1,'核对东区设备巡检清单','received','open'),make(2,'更新消防通道标识台账','received','in_progress'),make(3,'汇报本周安全检查情况','received','pending_reply','report'),make(4,'确认周二培训的参会人数','received','pending_reply','confirmation'),make(5,'提交会议室改造验收材料','sent','awaiting_acceptance'),make(6,'完成西区空调滤网更换','sent','in_progress'),make(7,'整理新员工入职资料','sent','open')];
rows[5].attention=['blocked'];
const returned=make(8,'补充设备验收照片','received','returned');returned.reviews=[{decision:'return',reason:'请补充设备编号近照，并说明第二项检查结果。',updated_at:now}];returned.progress=[{content:'已完成现场检查',artifact:'初版检查记录',updated_at:now}];rows.push(returned);
const blocked=make(9,'核实库房备件数量','received','in_progress');blocked.attention=['blocked'];blocked.progress=[{content:'等待库房开放',blockers:'库房尚未开放，需要协调管理员提供钥匙。',updated_at:now}];rows.push(blocked);
const receipts=new Map();
let rev=1;let messages=rows.slice(0,5).map(/** Build a synthetic inbox message for each selected task. */(t,i)=>({id:id(100+i),title:t.relationship==='received'?'收到新的工作安排':'同事提交了成果',text:t.title,read:false,task_id:t.id,message_type:t.relationship==='received'?'task_assigned':'task_submitted',created_at:now}));
messages.push({id:id(110),title:'请补充设备编号照片',text:'请拍摄清晰的设备编号近照，补充后重新提交。',instruction:'请拍摄清晰的设备编号近照，补充后重新提交。',task_title:returned.title,actor:zhou,read:false,task_id:returned.id,message_type:'supplemental_instruction',created_at:now},{id:id(111),title:'请更新当前处理进度',text:'请反馈库房开放的协调情况。',task_title:blocked.title,actor:zhou,read:false,task_id:blocked.id,message_type:'reminder',created_at:now});
const inbox=/** Return the current message snapshot, including unread count and revision. */()=>({complete:true,total:messages.length,revision:'m'+rev,unread:messages.filter(/** Select unread messages for the synthetic inbox count. */m=>!m.read).length,items:messages});
/** Handle supported unified preview routes in memory; return false for unhandled routes. */
export function unifiedFixture({req,res,url,body,json}){
 const p=url.pathname,send=/** Send a successful fixture response and mark the route as handled. */v=>{json(res,200,v);return true;};
 if(p.startsWith('/api/preview/receipts/')){const receipt=receipts.get(p.split('/').pop());if(receipt)return send(receipt);json(res,404,{error:{code:'NOT_FOUND'}});return true;}
 if(p==='/api/v1/leader/revision')return send({revision:'preview-'+rev});
 if(p==='/api/preview/received')return send({items:rows.filter(/** Select received tasks for the preview response. */t=>t.relationship==='received')});
 if(p==='/api/v1/leader/tasks'){
  let items=rows.filter(/** Match task fields against optional query filters, treating all as unrestricted. */t=>['status','kind','relationship'].every(/** Match task fields against optional query filters, treating all as unrestricted. */k=>!url.searchParams.get(k)||url.searchParams.get(k)==='all'||t[k]===url.searchParams.get(k)));
  const q=url.searchParams.get('q');if(q)items=items.filter(/** Match search text against the task title and both actor names. */t=>(t.title+t.assignee.name+t.created_by.name).includes(q));
  const att=url.searchParams.get('attention');if(att&&att!=='all')items=items.filter(/** Select tasks carrying the requested attention marker. */t=>t.attention.includes(att));
  const page=Number(url.searchParams.get('page')||1),size=Number(url.searchParams.get('page_size')||20);return send({items:items.slice((page-1)*size,page*size),total:items.length,page,page_size:size});
 }
 if(p==='/api/v1/leader/attention')return send({items:rows.filter(/** Select tasks with at least one attention marker. */t=>t.attention.length)});
 if(p==='/api/v1/leader/overview')return send({counts:{execution:5,report:1,confirmation:1,blocked:1,overdue:0,due_soon:0,needs_review:0}});
 if(p==='/api/v1/leader/messages')return send(inbox());
 if(p==='/api/v1/leader/messages/bulk'){const chosen=new Set(body.ids);if(body.action==='clear')messages=messages.filter(/** Exclude selected messages from the cleared inbox. */m=>!chosen.has(m.id));else messages=messages.map(/** Apply the chosen read or pin operation only to selected messages. */m=>!chosen.has(m.id)?m:{...m,...(body.action==='read'?{read:true}:body.action==='pin'?{pinned_at:now}:{pinned_at:null})});rev++;return send(inbox());}
 const match=p.match(/^\/api\/(?:preview\/tasks|v1\/leader\/tasks|v1\/demo-mvp\/tasks)\/([^/]+)(?:\/(.*))?$/);
 if(!match)return false;
 const task=rows.find(/** Find the in-memory task addressed by the fixture route. */t=>t.id===match[1]);if(!task)return false;
 const act=match[2];if(!act)return send(task);
 if(act?.startsWith('attachments'))return false;
 // Reject stale writes before changing any task fields in the in-memory fixture.
 if(body?.version!==undefined&&body.version!==task.version){json(res,409,{error:{code:'VERSION_CONFLICT'}});return true;}
 if(act==='ack')task.receipt={state:'acknowledged'};
 else if(act==='progress'||act==='submit'){task.progress_percent=body.progress_percent;task.status=act==='submit'?'awaiting_acceptance':'in_progress';task.progress.push({content:body.content,...(act==='submit'?{artifact:(body.artifact||body.content)+(body.files?.length?' · 演示附件：'+body.files.join('、'):'')}:{}),updated_at:new Date().toISOString()});}
 else if(act==='reply'){task.status='completed';task.reply={content:body.content,result:body.result||body.content,confirmation_outcome:body.confirmation_outcome,submitted_at:new Date().toISOString()};}
 else if(act==='block'){task.attention=body.blocker_action==='clear'?[]:['blocked'];task.progress.push({content:body.content,...(body.blocker_action==='set'?{blockers:body.content}:{}),updated_at:new Date().toISOString()});}
 else if(act==='demo-accept'||act==='review'){task.status=body?.decision==='return'?'returned':'completed';task.reviews.push({decision:body?.decision||'accept',reason:body?.reason||'本地演示：对方验收通过',updated_at:new Date().toISOString()});}
 else if(act==='messages'){task.timeline.push({event:body.content||'演示催办',created_at:new Date().toISOString(),actor:self});task.version++;rev++;return send({contract_version:'leader-task-message.v1',state:'committed',task_id:task.id,kind:body.kind,idempotency_key:body.idempotency_key,event_id:'preview-event-'+rev,message_id:'preview-msg-'+rev,in_app_state:'persisted',push:{state:'blocked'}});}
 else return false;
 if(body.files?.length){task.preview_files=[...(task.preview_files??[]),...body.files.map(/** Build a timestamped preview attachment entry for the submitted filename. */name=>({name,submitted_at:new Date().toISOString()}))];}
 // Advance the revision only after applying the mutation and retain its recovery receipt.
 task.version++;rev++;if(body.idempotency_key)receipts.set(body.idempotency_key,{state:'committed',task_id:task.id});return send(task);
}
