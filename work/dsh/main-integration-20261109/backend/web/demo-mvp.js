'use strict';
(() => {
  const $=id=>document.getElementById(id), API='/api/v1/demo-mvp';
  const state={config:null,session:null,csrf:'',members:[],inputs:[],tasks:[],requests:[],receipts:[],notifications:[],'minutes-imports':[],'test-batches':[],'source-policies':[],view:'inputs',detail:null,importFocus:null};
  const categories={execution:'执行任务',report:'请求汇报',confirmation:'请求确认',query:'查询进度'};
  const statuses={draft:'待人工确认',confirmed:'已确认处理',open:'待处理',in_progress:'进行中',awaiting_acceptance:'待领导验收',returned:'已退回补充',completed:'已完成'};
  const confirmationLabels={confirmed:'已确认',unconfirmed:'未确认（无法核实）',exception:'有异常'};
  const departments={'employee-a':'安装部','employee-b':'采购部','employee-c':'仓储部'};
  let submissionKeys=new WeakMap(),sessionEpoch=0,loginPending=false,importPoll=null;
  function node(tag,text,cls){const n=document.createElement(tag);if(text!==undefined)n.textContent=String(text);if(cls)n.className=cls;return n;}
  function clear(n){n.replaceChildren();}
  function alert(text){$('mvp-alert').textContent=text||'';$('mvp-alert').hidden=!text;}
  function fmt(value){if(!value)return '未提供';const d=new Date(value);return Number.isNaN(d.getTime())?'时间未知':d.toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false});}
  function local(value){if(!value)return '';const d=new Date(value);return Number.isNaN(d.getTime())?'':new Date(d.getTime()+8*3600000).toISOString().slice(0,16);}
  function iso(value){return value?value+':00+08:00':null;}
  function leader(){return state.session?.user?.role==='leader';}
  function member(value){return value?value.name+(value.department?' · '+value.department:''):'未指定';}
  function badge(value){return node('span',statuses[value]||value,'badge mvp-status mvp-status-'+value);}
  function button(text,fn,cls='secondary'){const b=node('button',text,cls);b.type='button';b.onclick=()=>guard(()=>fn(b),b);return b;}
  function field(root,label,type,id,value=''){const wrap=node('div');const lab=node('label',label);lab.htmlFor=id;const input=node(type==='textarea'?'textarea':type==='select'?'select':'input');input.id=id;if(!['textarea','select'].includes(type))input.type=type;if(type==='textarea'){input.rows=3;input.maxLength=3000;}input.value=value??'';wrap.append(lab,input);root.append(wrap);return input;}
  function option(select,value,label){const o=node('option',label);o.value=value;select.append(o);}
  function check(root,label,id,checked=false){const lab=node('label',undefined,'check');const input=node('input');input.type='checkbox';input.id=id;input.checked=checked;lab.append(input,document.createTextNode(label));root.append(lab);return input;}
  function resetCompose(){
    $('mvp-compose').reset();$('mvp-file').value='';$('mvp-source-id').value=crypto.randomUUID();$('mvp-entered-at').value=local(new Date().toISOString());$('mvp-source-options').open=false;$('mvp-next-instruction').hidden=true;
  }
  function resetSession(){
    $('trial-demo-person').value='';$('minutes-link-form').reset();clear($('minutes-link-requests'));
    if(importPoll)clearTimeout(importPoll);importPoll=null;state.importFocus=null;sessionEpoch++;state.session=null;state.csrf='';state.detail=null;state.view='inputs';submissionKeys=new WeakMap();
    for(const name of ['members','inputs','tasks','requests','receipts','notifications','minutes-imports','test-batches','source-policies']){state[name]=[];const root=$('mvp-'+name);if(root)clear(root);}
    clear($('mvp-detail-content'));$('mvp-detail').hidden=true;resetCompose();$('trial-password').value='';$('trial-username').value='';
    const url=new URL(location.href);url.searchParams.delete('view');url.searchParams.delete('id');window.history.replaceState(null,'',url);showSession();
  }
  async function api(path,body){
    const epoch=sessionEpoch,headers={};
    if(body!==undefined){headers['Content-Type']='application/json';const prefix='a1_trial_csrf=';const token=state.csrf||document.cookie.split('; ').find(v=>v.startsWith(prefix))?.slice(prefix.length);if(token)headers['X-CSRF-Token']=decodeURIComponent(token);}
    const response=await fetch(path.startsWith('/api/')?path:API+path,{method:body===undefined?'GET':'POST',headers,credentials:'same-origin',body:body===undefined?undefined:JSON.stringify(body)});
    let value={};try{value=await response.json();}catch{}
    if(epoch!==sessionEpoch)throw new Error('会话已变化，请重新操作。');
    if(!response.ok){const code=value.error?.code||value.detail?.code;const messages={TASK_SELECTION_REQUIRED:'请明确选择原文关联的任务，不能遗漏任务关联。',TASK_SELECTION_CONFLICT:'所选任务与原文明示的任务编号冲突，未处理。',PERSON_EVIDENCE_CONFLICT:'姓名、部门或关联任务证据冲突，未派发。请澄清原指令。',PERSON_SELECTION_CONFLICT:'所选人员与原文明示的姓名或部门不一致，未派发。请核对候选。',PERSON_DIRECTORY_CHANGED_REVIEW:'目录人员已变化，请重新核对指令与候选。',BRIDGE_DISABLED:'本机读取桥接尚未启用，请联系本次测试管理员。',BRIDGE_DISABLED_OR_OFFLINE:'本机读取桥接未启用或未运行；请求已保留，尚未读取。',BRIDGE_OFFLINE:'本机读取桥接未运行；请求已保留，尚未读取。',LEADER_BINDING_REQUIRED:'此账号未绑定本次只读授权，请使用指定领导账号。',SOURCE_NOT_APPROVED:'该链接不在本次测试授权范围，未读取。',IMPORT_STOPPED_NO_AUTOMATIC_RETRY:'此请求已经停止，不会自动重试；请管理员核查。',INVALID_MINUTES_LINK:'请填写完整的 AI听记 transcribes 记录链接，不含查询参数、片段或账号凭据。',DUE_CONFIRMATION_REQUIRED:'请补充具体截止时刻，或明确选择不设期限。',MANUAL_TRANSCRIPT_CONFIRMATION_REQUIRED:'请先确认当前可见文字可用于本次模拟指令。',SOURCE_CONTENT_CONFLICT:'此来源已保存另一份正文，原记录已保留。请核对来源编号。',LEADER_REQUIRED:'只有领导账号可以执行此操作。',INVALID_REQUEST:'请检查表单中的必填项和格式。',CSRF_REQUIRED:'会话校验已失效，请退出后重新登录。',ORIGIN_REJECTED:'当前来源不允许操作，请从本地入口打开。',NOT_FOUND:'当前账号无法查看此记录。'};
      let message=messages[code]||'操作未完成，请核对字段或刷新后重试。';
      if(response.status===429)message='尝试过于频繁，请稍后再登录。';
      if(path==='/api/v1/trial/auth/demo-login'&&[401,404].includes(response.status))message='演示人物当前不可用，请刷新页面或使用账号密码登录。';
      else if(response.status===401){if(path==='/api/v1/trial/auth/login')message='账号或密码不正确。';else {resetSession();message='登录已失效，请重新登录。';}}
      const error=new Error(message);error.status=response.status;error.code=code;if(response.status===409&&['CONCURRENT_CONFLICT','VERSION_CONFLICT','SOURCE_CONTENT_CONFLICT','IDEMPOTENCY_CONFLICT'].includes(code))error.message+=' 记录版本已变化或该来源已存在，请保留编辑内容，刷新后重新核对。';throw error;
    }return value;
  }
  async function save(path,body,holder){const signature=JSON.stringify(body);let entry=submissionKeys.get(holder);if(!entry||entry.signature!==signature){entry={signature,key:crypto.randomUUID()};submissionKeys.set(holder,entry);}return api(path,{...body,idempotency_key:entry.key});}
  async function guard(fn,control){alert('');if(control)control.disabled=true;try{return await fn();}catch(error){alert(error.message||'操作未完成。');}finally{if(control)control.disabled=false;}}
  function items(value){return Array.isArray(value)?value:value.items||[];}
  async function load(){
    if(!state.session)return;
    const paths=['/members','/tasks','/requests','/notifications',...(leader()?['/inputs','/receipts','/minutes-imports','/test-batches','/source-policies']:[])];
    const values=await Promise.all(paths.map(path=>api(path)));
    paths.forEach((path,i)=>state[path.slice(1)]=items(values[i]));
    if(!leader()){state.inputs=[];state.receipts=[];state['minutes-imports']=[];state['test-batches']=[];state['source-policies']=[];}render();
    if(state.importFocus){const job=state['minutes-imports'].find(x=>x.id===state.importFocus);if(job?.input_id){state.importFocus=null;state.inputs=items(await api('/inputs'));render();await openDetail('input',job.input_id);}}
    if(state.detail)await openDetail(state.detail.kind,state.detail.id,false);
    if(importPoll)clearTimeout(importPoll);importPoll=null;
    if(leader()&&(state['minutes-imports'].some(x=>['queued','reading'].includes(x.state))||state['test-batches'].some(x=>!['complete','stopped','expired','awaiting_human'].includes(x.state)))){const epoch=sessionEpoch;importPoll=setTimeout(()=>{if(epoch===sessionEpoch)guard(()=>load());},800);}
  }
  function showSession(){
    const bridge=state.config?.capabilities?.dws_import;const banner=$('mvp-boundary-text');if(banner)banner.textContent=bridge?.mode==='live_dws'?'仅受控读取明确指定听记；规则解析与人工确认，人员、派发和通知仍为模拟。没有外部模型或A1设备控制。':bridge?.mode==='synthetic_fixture'?'隔离合成响应演练；没有真实钉钉读取。规则解析、人员、派发和通知为本地模拟。':'只读桥接默认关闭；规则解析与人工确认，人员、派发和通知为本地模拟。';
    const user=state.session?.user;$('mvp-login').hidden=!!user;$('mvp-workspace').hidden=!user;
    $('mvp-identity').textContent=user?member(user)+' · '+(leader()?'领导账号':'员工账号'):'请登录独立本地账号';
    if(!user)return;
    $('mvp-role-caption').textContent=leader()?'领导工作台 · 只看自己交办的记录':'员工工作台 · 只看本人事项';
    $('mvp-heading').textContent=leader()?'从指令到验收':'把进展与结果说清楚';
    $('mvp-tasks-title').textContent=leader()?'我交办的任务与验收':'我的执行任务';
    $('mvp-requests-title').textContent=leader()?'我发起的模拟汇报 / 确认待办':'待我回复 · 模拟钉钉待办';
    for(const b of document.querySelectorAll('[data-view]')){b.hidden=!leader()&&['inputs','receipts'].includes(b.dataset.view);if(b.dataset.view==='tasks')b.textContent=leader()?'任务与验收':'我的任务';if(b.dataset.view==='requests')b.textContent=leader()?'模拟汇报 / 确认待办':'待我回复';}
    showView(state.view);
  }
  function showView(view){state.view=view;for(const name of ['inputs','tasks','requests','receipts','notifications'])$('mvp-'+name+'-view').hidden=name!==view;for(const b of document.querySelectorAll('[data-view]'))b.setAttribute('aria-current',String(b.dataset.view===view));}
  function empty(root,text){if(!root.childElementCount)root.append(node('p',text,'empty'));}
  function card(title,status){const c=node('article',undefined,'mvp-card');const head=node('div',undefined,'section-title');head.append(node('h3',title),badge(status));c.append(head);return c;}
  function render(){
    showSession();
    const imports=$('minutes-link-requests');clear(imports);
    const importLabels={authorization_required:'尚未读取；请测试管理员开启只读连接',queued:'读取请求已受理，等待本机读取服务',reading:'正在读取指定听记的基础信息与完整转写',draft_ready:'完整转写已保存为待确认规则草稿，尚未派发',cancelled:'读取已取消，不会生成草稿或自动重试',failed:'读取未完成，未生成草稿；不会自动重试或扩大查询',access_range_denied:'当前集成拒绝此候选记录；原因尚未核实，不自动重试',target_not_located:'有限窗口未定位，不代表记录不存在；不自动扩大查询',remote_tool_error:'远端工具错误，已停止',response_unverified:'响应尚未核验，已停止'};
    for(const request of state['minutes-imports']){const item=node('article',undefined,'mvp-card');item.append(node('p',(request.state==='draft_ready'&&request.input_state==='confirmed'?(request.input_confirmation_method==='test_auto_confirm'?'转写已保存，测试策略自动确认（非人工；本地模拟）':request.input_confirmation_method==='source_policy_auto_confirm'?'转写已保存，绑定来源策略自动批准（非人工；本地模拟）':'转写已保存，领导已确认处理（本地模拟）'):importLabels[request.state])||'状态未知，请核查，不自动读取','mvp-issues'),node('p',request.source_url,'mvp-meta'));
      if(request.source_read_mode)item.append(node('p',request.source_read_mode==='live_dws'?'来源：DWS真实只读链路；业务派发仍为模拟':'来源：隔离合成响应演练，不是真实接口成功','mvp-meta'));
      if(request.state==='failed'){const reasons={READ_OUTCOME_UNKNOWN:'上次读取结果未知，已停止，未自动重试。',READ_DEADLINE_EXCEEDED:'读取超时，已停止。',BRIDGE_DISABLED:'只读连接已关闭。',BRIDGE_REVOKED:'只读授权绑定已变更。',AUTHORIZATION_EXPIRED:'本次只读授权时段已结束。',LEADER_BINDING_REVOKED:'绑定的领导账号已停用或更新。',BRIDGE_DISABLED_OR_UNSAFE:'本机只读连接已关闭或校验未通过。',DWS_COMMAND_FAILED:'钉钉读取未成功，请管理员核查登录状态或权限。',SOURCE_ID_MISMATCH:'返回记录与指定链接不一致，已停止。',SOURCE_CONTENT_CONFLICT:'同一来源正文发生冲突，已有记录保留，未覆盖。',DWS_TRANSCRIPT_INCOMPLETE:'转写未完整取回，未导入。',TEXT_LIMIT_EXCEEDED:'文字超过本次测试上限，未导入。',SIGNATURE_INVALID:'读取结果校验未通过，未导入。'};item.append(node('p',(reasons[request.code]||'本次读取未完成，请管理员核查。')+' 原请求保留。','mvp-meta'));const diagnostic=node('details');diagnostic.append(node('summary','查看核查编号'),node('p',request.id+' · '+(request.code||'UNKNOWN'),'mvp-meta'));item.append(diagnostic);} 
      if(request.input_id)item.append(button('打开草稿 / 已确认记录',()=>openDetail('input',request.input_id)));
      if(['queued','reading'].includes(request.state))item.append(button('取消本次读取',async b=>{await save('/minutes-imports/'+request.id+'/cancel',{},b);await load();}));
      if(request.state==='authorization_required')item.append(button('开始受控读取',async b=>{state.importFocus=request.id;await save('/minutes-imports/'+request.id+'/fetch',{},b);await load();}));
      imports.append(item);
    }

    const policies=$('mvp-source-policies');clear(policies);$('mvp-source-policy-panel').hidden=!state['source-policies'].length;
    for(const policy of state['source-policies']){const c=card(policy.source_label,policy.enabled?'已配置':'已停用');c.append(node('p','可信来源：经授权显式绑定；真实全来源采集：未启用','mvp-meta'));const choice=node('select');option(choice,'source_auto','自动模拟下派（绑定来源策略批准）');option(choice,'human','领导人工确认');choice.value=policy.dispatch_mode;choice.disabled=!policy.enabled;choice.onchange=()=>guard(async()=>{await save('/source-policies/'+policy.id+'/mode',{version:policy.version,dispatch_mode:choice.value},choice);await load();},choice);c.append(choice);policies.append(c);}
    const batches=$('mvp-test-batches');clear(batches);$('mvp-test-batch-panel').hidden=!state['test-batches'].length;
    const batchLabels={waiting_publication:'本机请求待保存，尚未扩大读取',armed:'已准备',waiting_host:'等待本机读取服务',discovering:'正在查找本批合成记录',waiting_discovery:'等待下一轮受限查找',waiting_read:'等待完整转写',complete:'自动模拟派发完成',stopped:'已停止，需核查',expired:'本次窗口已结束',awaiting_human:'等待领导人工确认',reading:'读取中',draft_ready:'草稿已保存',auto_confirmed:'策略已确认并模拟派发'};
    for(const batch of state['test-batches']){const c=card('合成批次 '+batch.nonce,batchLabels[batch.state]||'状态待核查');c.append(node('p',batch.test_auto_confirm?'批准方式：测试策略自动确认（非人工）':'批准方式：保留领导人工确认','mvp-meta'),node('p','查询轮次 '+batch.rounds_requested+'/6 · 截止 '+fmt(batch.window_end),'mvp-meta'));for(const target of batch.targets)c.append(node('p',target.title+' · '+(batchLabels[target.state]||'状态待核查')));if(batch.code){const diagnostic=node('details');diagnostic.append(node('summary','查看核查编号'),node('p',batch.code,'mvp-meta'));c.append(diagnostic);}batches.append(c);}
    const inputs=$('mvp-inputs');clear(inputs);for(const input of state.inputs){const c=card(input.text.slice(0,90),input.state);c.append(node('p','录入：'+fmt(input.entered_at)+' · '+(input.confirmation_method==='test_auto_confirm'?'测试策略自动确认（非人工）':input.confirmation_method==='source_policy_auto_confirm'?'绑定来源策略自动批准（非人工）':'规则草稿 / 人工确认'),'mvp-meta'),node('p','来源编号：'+(input.source_id||'未提供'),'mvp-meta'));c.append(button(input.state==='draft'?'补全 / 编辑并确认':'查看原文与处理结果',()=>openDetail('input',input.id)));inputs.append(c);}empty(inputs,'尚无转写记录。可输入或本地导入文字，先保存草稿。');
    const tasks=$('mvp-tasks');clear(tasks);$('mvp-task-count').textContent=state.tasks.length+' 项';for(const task of state.tasks){const c=card(task.title,task.status);c.dataset.taskId=task.id;if(task.confirmation_method&&task.confirmation_method!=='human')c.append(node('p',task.confirmation_method==='test_auto_confirm'?'测试策略自动确认（非人工）':'绑定来源策略自动批准（非人工）','mvp-meta'));c.append(node('p','负责人：'+member(task.assignee)+' · '+(task.no_due?'已人工确认无期限':'截止：'+fmt(task.due_at))),node('p','进度 '+(task.progress_percent??0)+'%','mvp-progress-number'));const last=task.progress?.at(-1);if(last)c.append(node('p','最新进度：'+last.content));c.append(button(task.status==='awaiting_acceptance'&&leader()?'查看成果 / 验收':'打开任务详情',()=>openDetail('task',task.id)));tasks.append(c);}empty(tasks,'当前身份没有可见的执行任务。');
    const requests=$('mvp-requests');clear(requests);for(const request of state.requests){const c=card(request.title,request.status==='completed'?'已回复':request.status);c.dataset.requestId=request.id;if(request.confirmation_method&&request.confirmation_method!=='human')c.append(node('p',request.confirmation_method==='test_auto_confirm'?'测试策略自动确认（非人工）':'绑定来源策略自动批准（非人工）','mvp-meta'));c.append(node('p',(request.request_kind==='confirmation'?'请求确认':'请求汇报')+' · 负责人：'+member(request.assignee)),node('p',request.linked_task_id?'关联原任务：'+request.linked_task_id:'独立待回复事项，不创建执行任务','mvp-meta'));c.append(button(request.status==='open'&&!leader()?'打开对应回复表单':'查看待办与结果',()=>openDetail('request',request.id)));requests.append(c);}empty(requests,'当前身份没有待回复或已回复事项。');
    const receipts=$('mvp-receipts');clear(receipts);for(const value of state.receipts)receipts.append(receipt(value));empty(receipts,'暂无结果回执。已保存的员工进度不会因通知关闭而隐藏。');
    const notices=$('mvp-notifications');clear(notices);for(const value of state.notifications){const c=card('本地模拟通知','模拟已记录');c.append(node('p',value.message||'模拟通知记录'),node('p',fmt(value.created_at),'mvp-meta'));notices.append(c);}empty(notices,'暂无额外模拟通知。业务结果可在任务详情或领导回执查看。');
  }
  function resultText(root,value,legacy=false){
    const outcome=value.confirmation_outcome;
    if(value.result_schema==='confirmation.v1'&&value.outcome_recorded===true&&confirmationLabels[outcome])root.append(node('p','确认结果：'+confirmationLabels[outcome],'mvp-outcome mvp-outcome-'+outcome));
    else if(value.result_schema==='legacy.free_text'||legacy)root.append(node('p','历史自由文本结果，未分类；不从旧文字推断确认状态。','mvp-meta'));
    if(typeof value.result==='string')root.append(node('p','结果：'+value.result));
  }
  function currentState(root,value){
    const b=value.current_blockers;
    if(b){const labels={unknown:'尚无明确阻塞记录',reported:'当前阻塞',cleared:'已明确解除阻塞',legacy_unresolved:'历史阻塞，未明确解除'};root.append(node('p',(labels[b.state]||'阻塞状态未知')+(b.text?'：'+b.text:''),'mvp-current-blocker'));if(b.resolution_note)root.append(node('p','解除说明：'+b.resolution_note));if(b.changed_at)root.append(node('p','最后变更：'+fmt(b.changed_at)+' · '+(b.changed_by?.name||'本人'),'mvp-meta'));}
    root.append(node('p','当前预计完成：'+fmt(value.current_expected_at)+(value.expected_at_basis==='legacy'?'（沿用历史有效时间）':'')));
  }
  function receipt(value){const c=node('article',undefined,'mvp-history');c.append(node('strong',({assigned:'人工确认事项',progress:'员工进度',submission:'成果待验收',request_result:'待办结果',review:'任务验收',query:'进度查询'})[value.type]||'业务结果回执'),node('p',value.content||'结果已保存'));if(typeof value.result==='string')resultText(c,value);else if(value.result){const r=value.result;if(r.current_blockers)currentState(c,r);if(r.status)c.append(node('p','任务状态：'+(statuses[r.status]||r.status)));if(r.progress_percent!==undefined)c.append(node('p','进度：'+r.progress_percent+'%'));if(r.decision)c.append(node('p',r.decision==='accept'?'验收通过':'退回补充'));if(r.blockers)c.append(node('p','阻塞：'+r.blockers));if(r.artifact)c.append(node('p','成果：'+r.artifact));if(r.latest_progress){const p=r.latest_progress;c.append(node('p','最新反馈：'+p.content),node('p','反馈时间：'+fmt(p.updated_at)),...(!r.current_blockers?[node('p','历史预计时间：'+fmt(p.expected_at)),node('p','历史阻塞记录：'+(p.blockers||'本条未记录变更，不表示解除'))]:[]),node('p','成果：'+(p.artifact||'未填写')));}else if(value.type==='query'&&!r.latest_report)c.append(node('p','尚无员工反馈，不推断进展。'));if(r.latest_report){const report=r.latest_report;c.append(node('p','最近关联待办回复：'+report.content),node('p','回复结果：'+report.result),node('p','回复时间：'+fmt(report.submitted_at)));resultText(c,report);}}c.append(node('p',(value.actor?.name||value.author?.name||'本地账号')+' · '+fmt(value.created_at),'mvp-meta'));if(value.task_id)c.append(button('查看关联任务',()=>openDetail('task',value.task_id)));if(value.request_id)c.append(button('查看对应待办',()=>openDetail('request',value.request_id)));return c;}
  async function openDetail(kind,id,scroll=true){
    const path=kind==='input'?'/inputs/':kind==='task'?'/tasks/':'/requests/';const value=await api(path+encodeURIComponent(id));state.detail={kind,id};const root=$('mvp-detail-content');clear(root);
    if(kind==='input')renderInput(root,value);else if(kind==='task')renderTask(root,value);else renderRequest(root,value);
    $('mvp-detail').hidden=false;const url=new URL(location.href);url.searchParams.set('view',kind);url.searchParams.set('id',id);window.history.replaceState(null,'',url);
    if(scroll){$('mvp-detail').scrollIntoView({behavior:'smooth'});$('mvp-detail').focus({preventScroll:true});}
    return value;
  }
  function renderInput(root,input){
    root.append(node('h2','转写记录与人工确认'),badge(input.state),node('p',(input.source_type==='dws_minutes'?'转写获取时间（不作原录音日期锚点）：':'录入锚点：')+fmt(input.entered_at)+' · Asia/Shanghai','mvp-meta'));
    root.append(node('p','来源：'+(input.source_type==='dws_minutes'?(input.source_read_mode==='live_dws'?'DWS真实只读导入':'DWS合成响应演练'):input.source_type==='dingtalk_ui_manual'?'AI听记UI文字 · 人工导入':'手工文字 / 粘贴')+' · 来源编号：'+(input.source_id||'未提供')+' · '+(input.source_ref||'未填写引用'),'mvp-meta'),node('p','原始录音时间：'+(input.transcript_recorded_at?fmt(input.transcript_recorded_at):'未知（不使用导入时间代替）'),'mvp-meta'),node('p','提供状态：'+({provided:'已提供文字',partial:'部分文字',unknown:'未知'})[input.transcript_status]+' · 完整性：'+(input.source_type==='dws_minutes'&&input.transcript_completeness==='full'?'DWS分页全文':({full:'人工标记完整',partial:'部分',unknown:'未知'})[input.transcript_completeness])+(input.source_type==='dws_minutes'?' · DWS分页正文已完整取回；原音转写语义完整性未知':' · 平台完整性未核验'),'mvp-issues'));
    root.append(node('p','文字获取时间：'+fmt(input.acquired_at)+' · 本地入库时间：'+fmt(input.received_at)+(input.source_type==='dws_minutes'?' · 相对期限须人工确认':' · 人工解释锚点：'+fmt(input.entered_at)),'mvp-meta'),node('p','原音全文与录音时间均未经过平台核验','mvp-meta'));
    const raw=node('details');raw.open=input.state==='draft';raw.append(node('summary','查看保存的原文与来源'),node('p',input.text,'mvp-raw'));root.append(raw);
    root.append(node('p','规则只提供建议，当前没有外部模型参与。人工确认不会证明录音全文或真实平台事实。','muted'));
    if(input.confirmation_method==='test_auto_confirm')root.append(node('p','本条由合成测试策略自动确认，非领导人工点击。','mvp-issues'));
    if(input.confirmation_method==='source_policy_auto_confirm')root.append(node('p','本条按已绑定领导来源策略自动批准，非人工确认；仅本地模拟下派。','mvp-issues'));
    if(input.state!=='draft'){
      if(input.manual_text_usable_confirmed)root.append(node('p','领导已人工确认当前文字可用于本次模拟指令；原来源完整性未被提升。','muted'));for(const result of input.results||[]){const c=card(categories[result.category]||'处理结果','已保存');c.append(node('p',result.message||'动作已处理'));if(result.resource_kind==='task')c.append(button('打开执行任务',()=>openDetail('task',result.resource_id)));else if(result.resource_kind==='task_request')c.append(button('打开模拟待办',()=>openDetail('request',result.resource_id)));else if(result.result)c.append(receipt(result.result));else c.append(button('查看领导回执',()=>{state.detail=null;$('mvp-detail').hidden=true;showView('receipts');}));root.append(c);}return;
    }
    const form=node('form');const readers=[];
    for(const [index,action] of input.actions.entries())readers.push(actionForm(form,action,index));
    const finish=node('div',undefined,'mvp-form-footer');finish.append(node('p','请核对所有动作。整张草稿一次确认；未补全的分类、人员或任务不能下派。','muted'));const usable=check(finish,'我确认当前可见文字可用于本次模拟指令，不代表原始录音全文或API核验','mvp-manual-text-usable');usable.required=input.transcript_status!=='provided'||input.transcript_completeness!=='full';const confirm=node('button','确认以上全部动作并保存事项');confirm.type='submit';finish.append(confirm);form.append(finish);
    form.onsubmit=event=>{event.preventDefault();guard(async()=>{const actions=readers.map(read=>read());await save('/inputs/'+encodeURIComponent(input.id)+'/confirm',{version:input.version,manual_text_usable:usable.checked,actions},form);await load();alert('人工确认已保存。执行任务 / 模拟待办 / 查询回执分别处理，没有真实外部派单。');},confirm);};root.append(form);
  }
  function actionForm(form,action,index){
    const prefix='action-'+index,box=node('section',undefined,'mvp-action-form');box.dataset.actionId=action.action_id;box.append(node('h3','动作 '+(index+1)+' · 规则建议，待人工复核'));
    const visibleMissing=(action.missing_fields||[]).filter(v=>!(action.person_resolution?.status==='unique'&&['assignee','assignee_id'].includes(v)));
    if(action.issues?.length||visibleMissing.length)box.append(node('p',[...(action.issues||[]),...visibleMissing.map(v=>'待补全：'+(({category:'动作分类',assignee:'具体负责人',assignee_id:'具体负责人',due_at:'截止时刻或明确无期限',due:'截止时刻或明确无期限',linked_task_id:'关联原任务',linked_task:'关联原任务',title:'具体要求'})[v]||'请补全动作信息'))].join('；'),'mvp-issues'));
    const resolution=action.person_resolution;box.append(node('p','原文提及：'+(action.assignee_mention||'未明确')+' · 规则目录匹配（未调用AI模型）','mvp-candidate-note'));if(resolution)box.append(node('p',(resolution.basis||[]).join('；'),'mvp-candidate-note'));
    const category=field(box,'动作分类（必须明确）','select',prefix+'-category');option(category,'','请选择分类');for(const [key,label] of Object.entries(categories))option(category,key,label);category.value=categories[action.category]?action.category:'';category.required=true;
    const title=field(box,'具体要求 / 查询内容','textarea',prefix+'-title',action.title);title.required=true;title.maxLength=1000;
    const assignee=field(box,'负责人（明确选择，不按姓名猜测）','select',prefix+'-assignee');option(assignee,'','请选择具体人员');for(const m of state.members)option(assignee,m.id,member(m)+' · 合成人员');if(resolution?.status==='unique'&&state.members.some(m=>m.id===resolution.selected_id))assignee.value=resolution.selected_id;
    const linked=field(box,'关联原任务（查询必选，汇报 / 确认可选）','select',prefix+'-linked');
    const linkedNote=node('p','候选包含标题、负责人、期限、状态与编号；不默认选中。','mvp-candidate-note');box.append(linkedNote);
    const due=field(box,'截止时间（北京时间，须明确到时刻）','datetime-local',prefix+'-due',local(action.due_at));
    if(action.due_text)box.append(node('p','原期限表述：'+action.due_text+'。只有日期时请补具体时刻。','mvp-candidate-note'));
    const noDue=check(box,'我明确确认此执行任务不设期限',prefix+'-no-due');
    const notify=check(box,'额外生成一条模拟通知',prefix+'-notify',false);
    box.append(node('p','不勾选额外通知，业务记录与领导回执仍会保存。','mvp-candidate-note'));
    const evidence=node('details');evidence.append(node('summary','规则依据（不是模型推断）'),node('p',(action.evidence||[]).join('\n'),'mvp-evidence'));box.append(evidence);
    function update(){
      const previous=linked.value;clear(linked);option(linked,'',category.value==='query'?'请选择唯一目标任务':'不关联原任务');
      for(const task of state.tasks.filter(t=>!assignee.value||t.assignee.id===assignee.value))option(linked,task.id,task.title+' · '+member(task.assignee)+' · '+(task.no_due?'无期限':fmt(task.due_at))+' · '+(statuses[task.status]||task.status)+' · '+task.id.slice(0,8));
      if([...linked.options].some(o=>o.value===previous))linked.value=previous;
      assignee.parentElement.hidden=category.value==='query';assignee.required=category.value!=='query';
      linked.parentElement.hidden=category.value==='execution';linked.required=category.value==='query';linkedNote.hidden=category.value==='execution';
      due.parentElement.hidden=category.value==='query';noDue.parentElement.hidden=category.value!=='execution';
      due.disabled=noDue.checked&&category.value==='execution';due.required=category.value==='execution'&&!noDue.checked;
    }
    category.onchange=update;assignee.onchange=update;noDue.onchange=()=>{if(noDue.checked)due.value='';update();};update();if(category.value!=='execution'&&resolution?.context_task_ids?.length===1&&[...linked.options].some(o=>o.value===resolution.context_task_ids[0]))linked.value=resolution.context_task_ids[0];form.append(box);
    return()=>{if(!category.value)throw new Error('请给每个动作明确选择分类。');if(category.value!=='query'&&!assignee.value)throw new Error('请明确负责人，不能默认选择同名人员。');if(category.value==='query'&&!linked.value)throw new Error('查询必须明确选择一个原任务。');if(category.value==='execution'&&!due.value&&!noDue.checked)throw new Error('请补截止时刻，或明确勾选不设期限。');return {action_id:action.action_id,category:category.value,title:title.value,assignee_id:category.value==='query'?null:assignee.value||null,due_at:category.value==='query'?null:iso(due.value),no_due:category.value==='execution'&&noDue.checked,linked_task_id:category.value==='execution'?null:linked.value||null,notify:notify.checked};};
  }
  function history(root,title,rows,render){root.append(node('h3',title));if(!rows?.length)root.append(node('p','暂无记录。','muted'));for(const row of rows||[]){const box=node('article',undefined,'mvp-history');render(box,row);root.append(box);}}
  function historicalBlockerText(action,state,text){
    if(action==='clear')return '已明确解除阻塞';
    if(action==='keep'){
      if(state==='cleared')return '沿用已解除状态（无阻塞）';
      if(text)return '沿用当时阻塞：'+text;
      return '沿用当时状态；本条未记录明确阻塞或解除';
    }
    if(action==='set')return text?'记录阻塞：'+text:'本条记录阻塞操作，但正文缺失，不能推断解除';
    return text?'历史阻塞记录（本条未记录明确解除）：'+text:'本条未记录阻塞变更，不能推断解除';
  }
  function renderTask(root,task){
    root.append(node('h2',task.title),badge(task.status),node('p','负责人：'+member(task.assignee)+' · 交办人：'+member(task.created_by)),node('p',task.no_due?'期限：已人工确认不设期限':'截止：'+fmt(task.due_at)),node('p','进度 '+(task.progress_percent??0)+'%','mvp-progress-number'),node('p','任务编号：'+task.id,'mvp-meta'));
    currentState(root,task);
    history(root,'进度与成果',task.progress,(box,p)=>{box.append(node('strong',(p.author?.name||task.assignee.name)+' · '+fmt(p.created_at||p.updated_at)),node('p',p.content),node('p','进度：'+(p.progress_percent??'未填写')+'% · 预计完成：'+fmt(p.expected_at)),node('p','当时阻塞记录：'+historicalBlockerText(p.blocker_action,p.current_blockers?.state,p.blockers)),node('p','成果：'+(p.artifact||'未提交')));if(p.blocker_action)box.append(node('p','阻塞操作：'+({keep:'沿用当时状态',set:'更新阻塞',clear:'明确解除'})[p.blocker_action]));if(p.blocker_resolution_note)box.append(node('p','解除说明：'+p.blocker_resolution_note));if(p.notify===false)box.append(node('small','未额外通知；进度仍对交办领导可见。'));});
    history(root,'验收与退回历史',task.reviews,(box,r)=>box.append(node('strong',r.decision==='accept'?'验收通过':'退回补充'),node('p',r.reason),node('p',(r.author?.name||r.actor?.name||'交办领导')+' · '+fmt(r.updated_at||r.created_at),'mvp-meta')));
    history(root,'阻塞变更记录',task.blocker_history,(box,b)=>box.append(node('p',historicalBlockerText(b.action,b.effective_state,b.effective_text)),...(b.resolution_note?[node('p','解除说明：'+b.resolution_note)]:[]),node('p',fmt(b.at)+' · '+(b.actor?.name||'本人'),'mvp-meta')));
    const reports=task.report_history||[];if(reports.length)history(root,'关联待办回复（不改变执行任务状态）',reports,(box,r)=>{box.append(node('p',r.content||'回复已保存'));resultText(box,r);box.append(node('p',fmt(r.submitted_at)+' · '+(r.author?.name||'本人'),'mvp-meta'));});
    if(!leader()&&state.session.user.id===task.assignee.id&&!['awaiting_acceptance','completed'].includes(task.status))root.append(progressForm(task));
    else if(task.status==='awaiting_acceptance')root.append(node('p','成果已提交，等待交办领导验收。','mvp-issues'));
    if(leader()&&task.status==='awaiting_acceptance')root.append(reviewForm(task));
  }
  function progressForm(task){
    const form=node('form');form.append(node('h3',task.status==='returned'?'补充后重新提交':'更新进度 / 提交成果'));
    const content=field(form,'本次进度（必填）','textarea','mvp-progress-content');content.required=true;
    const percent=field(form,'进度百分比（0–100，不自动完成）','number','mvp-progress-percent',task.progress_percent??0);percent.min=0;percent.max=100;percent.step=1;
    const expected=field(form,'更新预计完成时间（北京时间；留空沿用当前）','datetime-local','mvp-progress-expected');expected.placeholder='留空沿用当前';
    const blockerAction=field(form,'本次阻塞操作','select','mvp-blocker-action');option(blockerAction,'keep','保持当前阻塞状态');option(blockerAction,'set','更新阻塞问题');option(blockerAction,'clear','明确解除阻塞');
    const blockers=field(form,'新的阻塞问题（更新时必填）','textarea','mvp-progress-blockers');const resolution=field(form,'解除说明（必填）','textarea','mvp-blocker-resolution');
    function blockerFields(){blockers.parentElement.hidden=blockerAction.value!=='set';blockers.disabled=blockerAction.value!=='set';blockers.required=blockerAction.value==='set';resolution.parentElement.hidden=blockerAction.value!=='clear';resolution.disabled=blockerAction.value!=='clear';resolution.required=blockerAction.value==='clear';}blockerAction.onchange=blockerFields;blockerFields();
    form.append(node('p','保持不会清空旧阻塞；解除必须明确说明。预计时间留空同样沿用，不自动清除。','mvp-meta'));const artifact=field(form,'完成成果 / 结果说明（提交验收时必填）','textarea','mvp-progress-artifact');
    const submit=check(form,'提交成果，等待领导验收','mvp-progress-submit');submit.onchange=()=>artifact.required=submit.checked;
    const notify=check(form,'额外模拟通知领导（关闭也会保存领导可见回执）','mvp-progress-notify');const b=node('button','保存本次更新');b.type='submit';form.append(b);
    form.onsubmit=e=>{e.preventDefault();guard(async()=>{await save('/tasks/'+encodeURIComponent(task.id)+'/progress',{content:content.value,progress_percent:percent.value===''?null:Number(percent.value),expected_at:iso(expected.value),blocker_action:blockerAction.value,blockers:blockerAction.value==='set'?blockers.value:null,blocker_resolution_note:blockerAction.value==='clear'?resolution.value:null,artifact:artifact.value||null,submit_for_acceptance:submit.checked,notify:notify.checked,version:task.version},form);await load();alert(submit.checked?'成果已保存，待交办领导验收；未自动完成任务。':'进度已保存，交办领导可见；额外模拟通知开关不会隐藏结果。');},b);};return form;
  }
  function reviewForm(task){const form=node('form',undefined,'mvp-review');form.append(node('h3','交办领导验收'));const decision=field(form,'验收决定','select','mvp-review-decision');option(decision,'','请选择验收决定');option(decision,'return','退回补充');option(decision,'accept','验收通过');decision.required=true;const reason=field(form,'验收说明 / 退回理由（必填）','textarea','mvp-review-reason');reason.required=true;const b=node('button','保存验收决定');b.type='submit';form.append(b);form.onsubmit=e=>{e.preventDefault();guard(async()=>{await save('/tasks/'+encodeURIComponent(task.id)+'/review',{decision:decision.value,reason:reason.value,version:task.version},form);await load();alert('验收决定已保存，历史保留。');},b);};return form;}
  function renderRequest(root,request){
    const isConfirmation=request.request_kind==='confirmation',structured=isConfirmation&&request.result_schema==='confirmation.v1',legacy=isConfirmation&&(!request.result_schema||request.result_schema==='legacy.free_text');
    root.append(node('h2',request.title),badge(request.status==='completed'?'已回复':request.status),node('p',(isConfirmation?'确认表单':'汇报表单')+' · 本地模拟钉钉待办'),node('p','负责人：'+member(request.assignee)+' · 请求人：'+member(request.created_by)),node('p','期限：'+fmt(request.due_at)),node('p','待办编号：'+request.id,'mvp-meta'));
    if(request.linked_task_id)root.append(node('p','回复只追加原任务历史，不复制、完成任务或解除阻塞。','muted'),button('查看关联执行任务',()=>openDetail('task',request.linked_task_id)));
    if(legacy)root.append(node('p','历史确认待办沿用自由文本，不从旧文字推断确认结果。','mvp-meta'));
    if(request.reply){const box=node('article',undefined,'mvp-history');box.append(node('strong','本次待办已回复 · 不代表执行任务成功'),node('p',request.reply.content));resultText(box,request.reply,legacy);box.append(node('p',(request.reply.author?.name||'负责人')+' · '+fmt(request.reply.submitted_at),'mvp-meta'));root.append(box);}
    if(!leader()&&state.session.user.id===request.assignee.id&&request.status==='open'){
      if(isConfirmation&&!structured&&!legacy){root.append(node('p','暂不支持此确认表单版本，请联系管理员。','mvp-issues'));return;}
      const form=node('form');let outcome,result;
      if(structured){outcome=field(form,'确认结果（必须明确选择）','select','mvp-confirmation-outcome');option(outcome,'','请选择确认结果');for(const [key,label] of Object.entries(confirmationLabels))option(outcome,key,label);outcome.required=true;form.append(node('p','已确认：核实符合条件；未确认：证据不足，尚无法核实；有异常：核实发现不符。均不是平台认证。','mvp-meta'));}
      const content=field(form,structured?'事实依据 / 异常或未确认原因（必填）':'回复说明（必填）','textarea','mvp-reply-content');content.required=true;
      if(!structured){result=field(form,'明确结果（必填）','textarea','mvp-reply-result');result.required=true;}
      form.append(node('p','提交只完成本次回复；未确认或异常也会完整送回领导，不自动完成执行任务。','muted'));const b=node('button','提交回复并完成模拟待办');b.type='submit';form.append(b);
      form.onsubmit=e=>{e.preventDefault();guard(async()=>{const body={content:content.value,version:request.version};if(structured)body.confirmation_outcome=outcome.value;else body.result=result.value;await save('/requests/'+encodeURIComponent(request.id)+'/reply',body,form);await load();alert('回复已保存，领导可查看明确结果；执行任务状态不变。');},b);};root.append(form);
    }
  }
  for(const b of document.querySelectorAll('[data-view]'))b.onclick=()=>{showView(b.dataset.view);state.detail=null;$('mvp-detail').hidden=true;};
  $('mvp-close-detail').onclick=()=>{state.detail=null;$('mvp-detail').hidden=true;const url=new URL(location.href);url.searchParams.delete('view');url.searchParams.delete('id');window.history.replaceState(null,'',url);};
  $('mvp-refresh').onclick=e=>guard(load,e.target);
  $('mvp-switch').onclick=e=>guard(async()=>{await api('/api/v1/trial/auth/logout',{});resetSession();alert('已安全退出。请使用另一独立账号登录。');},e.target);
  async function signin(path,body){
    if(loginPending)return;
    loginPending=true;$('trial-password').value='';for(const id of ['mvp-login-button','trial-demo-button'])$(id).disabled=true;
    try{await guard(async()=>{
      if(!state.config)throw new Error('本地试用服务尚未通过核实。');
      const value=await api(path,body);state.csrf=value.csrf_token;state.session=await api('/session');state.view=leader()?'inputs':'tasks';state.detail=null;showSession();await load();
    });}finally{$('trial-password').value='';loginPending=false;$('mvp-login-button').disabled=!state.config;$('trial-demo-button').disabled=!state.config?.capabilities?.demo_quick_login||$('trial-demo-person').options.length<=1;}
  }
  $('trial-login-form').onsubmit=e=>{e.preventDefault();signin('/api/v1/trial/auth/login',{username:$('trial-username').value,password:$('trial-password').value});};
  $('trial-demo-form').onsubmit=e=>{e.preventDefault();if(!$('trial-demo-person').value)return;signin('/api/v1/trial/auth/demo-login',{option_id:$('trial-demo-person').value});};
  $('mvp-next-instruction').onclick=()=>{resetCompose();state.detail=null;clear($('mvp-detail-content'));$('mvp-detail').hidden=true;const url=new URL(location.href);url.searchParams.delete('view');url.searchParams.delete('id');window.history.replaceState(null,'',url);showView('inputs');$('mvp-text').focus();$('mvp-compose').scrollIntoView({behavior:'smooth'});alert('已开始新指令，已保存的原记录保持不变。');};
  $('mvp-new-source').onclick=()=>{$('mvp-source-id').value=crypto.randomUUID();$('mvp-source-ref').value='';alert('已新建来源编号。只有同一份来源重复导入才保留原编号；相同文字也可以属于不同指令。');};
  $('mvp-file').onchange=e=>guard(async()=>{const file=e.target.files[0];if(!file)return;if(!/\.txt$/i.test(file.name)||file.size>100000)throw new Error('只接受不超过100KB的UTF-8 .txt文件。');const text=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());if(!text.trim()||text.length>10000)throw new Error('文字不能为空，且最多10000字。');$('mvp-text').value=text;if(!$('mvp-source-ref').value)$('mvp-source-ref').value=file.name;alert('文字已从本地文件读入，尚未保存；未向服务器发送本地路径或音频。');});
  $('mvp-compose').addEventListener('invalid',e=>{const details=e.target.closest('details');if(details)details.open=true;},true);
  $('minutes-link-form').onsubmit=e=>{e.preventDefault();guard(async()=>{const request=await save('/minutes-imports',{source_url:$('minutes-link-url').value},$('minutes-link-form'));state.importFocus=request.id;await save('/minutes-imports/'+request.id+'/fetch',{},$('minutes-link-form'));await load();alert('已受理指定听记读取。只在取得完整转写后生成待确认草稿；不会自动派单。');},e.submitter);};
  $('mvp-compose').onsubmit=e=>{e.preventDefault();guard(async()=>{const body={text:$('mvp-text').value,entered_at:iso($('mvp-entered-at').value),source_type:$('mvp-source-kind').value,source_id:$('mvp-source-id').value,source_ref:$('mvp-source-ref').value||null,acquired_at:null,transcript_recorded_at:iso($('mvp-recorded-at').value),transcript_status:$('mvp-transcript-status').value,transcript_completeness:$('mvp-transcript-completeness').value,permission_declaration:'user_declared_local_demo',timezone:'Asia/Shanghai'};const input=await save('/inputs',body,$('mvp-compose'));await load();const current=await openDetail('input',input.id);$('mvp-next-instruction').hidden=false;alert(current.state==='confirmed'?'已复用该来源的已确认记录，未新增任务或模拟待办。可查看原处理结果。':'转写记录与规则草稿已保存，尚未下派。请补全并人工确认。');},e.submitter);};
  $('mvp-entered-at').value=local(new Date().toISOString());$('mvp-source-id').value=crypto.randomUUID();
  guard(async()=>{const config=await api('/config');if(config.mode!=='local_trial'||(config.all_external_services_mocked!==true&&!(config.capabilities?.dws_import?.enabled===true&&config.capabilities.dws_import.mode==='live_dws'&&config.capabilities.dws_import.external_writes===false))||config.capabilities?.password_login!==true)throw new Error('当前服务不是独立账号本地试用版，登录入口保持关闭。');state.config=config;try{state.session=await api('/session');}catch(error){if(error.status!==401)throw error;}
    if(config.capabilities.demo_quick_login){try{const value=await api('/api/v1/trial/auth/demo-options');const select=$('trial-demo-person');for(const person of value.options||[])option(select,person.option_id,[person.name,person.department,person.role==='leader'?'领导':'员工'].filter(Boolean).join(' · '));$('trial-demo-login').hidden=false;select.disabled=false;$('trial-demo-button').disabled=select.options.length<=1;}catch{config.capabilities.demo_quick_login=false;$('trial-demo-login').hidden=true;}}
    for(const id of ['trial-username','trial-password','mvp-login-button'])$(id).disabled=false;$('mvp-config-status').textContent='独立本地账号服务已就绪；任务、待办与通知仍为本地模拟。';if(state.session){state.view=leader()?'inputs':'tasks';showSession();await load();const params=new URLSearchParams(location.search);if(['task','request','input'].includes(params.get('view'))&&params.get('id'))await openDetail(params.get('view'),params.get('id'));}else showSession();});
})();
