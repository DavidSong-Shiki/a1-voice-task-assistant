import {attachmentTransport,createAttachmentDrafts,mountAttachmentPicker,attachmentIds,renderAttachments,renderAttachmentSummary,attachmentsForEvent,closeAttachmentPreviews} from './attachments.js?v=attachment-heic-20261105';
import {mountMessageTypeFilter,matchesMessageType,messageTypeLabel} from './message-types.js?v=message-filter-20261105';
import {createLiveRefresh} from './live-refresh.js?v=live-refresh-20261105';
import {startupMark,startupMeasure} from './startup-timing.js?v=mobile-startup-v1';
import {parseTaskLink} from './task-link.js';
import {validPush,mountPush} from './lifecycle.js?v=paired-leader-20261105';
import {greetingFor} from './greeting.js';
import {attentionReasons,searchTasks,filterTasks,searchMessages,convergeSelection,progressColor as color} from './ui-model.js';
import {createEmployeeService,progressBody,blockerText,safeAvatar} from './employee-service.js?v=request-kinds-20261105';
import {readBootstrap,loginAvailability,loadSDK,preloadLoginSDK,createPersonalLoginFlow} from './personal-auth.js?v=login-preload-20261104';
import {createAttemptStore,attemptDraft} from './attempt-store.js';
// Visual feedback only. One delegated listener set per page, with native activation unchanged.
const pressTargets = 'button,a[href],summary,[role="button"],input[type="button"],input[type="submit"],input[type="reset"],input[type="checkbox"],input[type="radio"],input[type="range"]';
const pressedPointers = new Map();
let pressedKey = null;
function pressTarget(event){
 const target=event.target instanceof Element?event.target.closest(pressTargets):null;
 if(!target||target.matches(':disabled')||target.closest('[aria-disabled="true"],[inert]'))return null;
 return target;
}
function releasePress(target){
 if(target&&target!==pressedKey&&![...pressedPointers.values()].includes(target))target.classList.remove('motion-pressed');
}
function releasePointer(event){
 const target=pressedPointers.get(event.pointerId);
 pressedPointers.delete(event.pointerId);
 releasePress(target);
}
function releaseAllPresses(){
 const targets=[pressedKey,...pressedPointers.values()];
 pressedPointers.clear();
 pressedKey=null;
 targets.forEach(releasePress);
}
document.addEventListener('pointerdown',event=>{
 if(event.button!==0)return;
 const target=pressTarget(event);
 if(!target)return;
 releasePointer(event);
 pressedPointers.set(event.pointerId,target);
 target.classList.add('motion-pressed');
},{capture:true,passive:true});
for(const event of ['pointerup','pointercancel','lostpointercapture'])
 window.addEventListener(event,releasePointer,{capture:true,passive:true});
document.addEventListener('keydown',event=>{
 if(event.repeat||![' ','Enter'].includes(event.key))return;
 const target=pressTarget(event);
 if(!target)return;
 const previous=pressedKey;
 pressedKey=target;
 releasePress(previous);
 target.classList.add('motion-pressed');
},{capture:true,passive:true});
document.addEventListener('keyup',event=>{
 if(![' ','Enter'].includes(event.key))return;
 const target=pressedKey;
 pressedKey=null;
 releasePress(target);
},{capture:true,passive:true});
window.addEventListener('blur',releaseAllPresses);
window.addEventListener('pagehide',releaseAllPresses);
document.addEventListener('visibilitychange',()=>{if(document.hidden)releaseAllPresses();});
document.addEventListener('focusout',event=>{
 if(event.target!==pressedKey)return;
 const target=pressedKey;
 pressedKey=null;
 releasePress(target);
});
let motionResultKey, motionResultAnimation;
function animateResult(key,root){
 if(key===motionResultKey)return;
 motionResultKey=key;
 motionResultAnimation?.cancel();
 if(!root||matchMedia('(prefers-reduced-motion:reduce)').matches)return;
 motionResultAnimation=root.animate([{opacity:.72},{opacity:1}],{duration:160,easing:'ease-out'});
}

const $=id=>document.getElementById(id),n=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=String(text);if(cls)e.className=cls;return e;};
let session=null,employee={},profile=null,profileError='',tasks=[],messages=[],messagesRevision=null,epoch=0,busy=false,store=null,logoutMode=false,logoutFlight=null,pushStatus=null,ackStore=null,linkEpoch=null,enterAttempt=0;
const state={tab:'tasks',messageType:'',detail:null,back:'tasks',filter:'',queries:{tasks:'',messages:''},selectedMessages:new Set(),drafts:new Map(),conflicts:new Set(),errors:{},loaded:{tasks:false,messages:false,mine:false}};
const statuses={open:'待处理',in_progress:'进行中',returned:'退回补充',awaiting_acceptance:'待验收',completed:'已完成',deferred:'已延期',cancelled:'已取消',terminated:'已终止'};
const employeeAttachments=createAttachmentDrafts();
let employeeAttachmentLimits=null,employeeLimitsPromise=null;
function attachmentApi(owner=session){
 return attachmentTransport({role:'employee',current:()=>!!owner&&owner===session,onUnauthorized:invalidate,
  csrf:()=>decodeURIComponent(document.cookie.split('; ').find(value=>value.startsWith('__Host-a1_personal_csrf='))?.slice('__Host-a1_personal_csrf='.length)||'')});
}
const service=createEmployeeService({employeeId:()=>session?.user.id,identity:()=>epoch,onAuthError:invalidate});
function invalidate(error){requestDetail=null;closeAttachmentPreviews();employeeAttachments.clear();employeeAttachmentLimits=null;employeeLimitsPromise=null;live.pause();epoch++;busy=false;session=null;employee={};profile=null;pushStatus=null;ackStore=null;profileError='';tasks=[];messages=[];messagesRevision=null;store=null;state.detail=null;state.tab='tasks';state.back='tasks';state.filter='';state.queries={tasks:'',messages:''};state.messageType='';employeeMessageType.apply('');$('greeting').textContent='';$('employee-department').textContent='';$('list-search').value='';state.selectedMessages.clear();state.drafts.clear();state.conflicts.clear();state.loaded={tasks:false,messages:false,mine:false};state.errors={};state.storageError='';$('page').replaceChildren();$('nav-items').replaceChildren();$('app').hidden=true;showBoot(error?.message||'会话已结束，请重新登录。',false,true);}
function showBoot(message='正在加载',loading=true,retry=false){document.body.classList.add('booting');$('boot-shell').hidden=false;$('boot-message').textContent=message;$('boot-progress').hidden=!loading;$('boot-retry').hidden=!retry;$('boot-retry').disabled=loading;}
let successTimer;
function successToast(text){
 notice(text);
 $('notice').classList.add('success-toast');
 successTimer=setTimeout(()=>notice(),2400);
}
function notice(text){clearTimeout(successTimer);$('notice').classList.remove('success-toast');$('notice').hidden=!text;$('notice').textContent=text||'';}
const alive=e=>e===epoch&&!!session;
let employeeAction=0;
async function act(fn){if(busy||!session)return;const e=epoch;employeeAction++;busy=true;controls();try{await fn(e);}catch(error){if(alive(e))notice(error.message+(error.uncertain?' 原请求已保留，仅可核对原提交。':''));}finally{if(e===epoch){busy=false;controls();}}}
function controls(){for(const control of document.querySelectorAll('#app button,#app input,#app select,#app textarea')){if(busy){if(!control.disabled)control.dataset.busyDisabled='1';control.disabled=true;}else if(control.dataset.busyDisabled){delete control.dataset.busyDisabled;control.disabled=false;}}}
function pending(slot){try{return store.get(slot);}catch{state.storageError='本机请求凭据存储不可用，已停止写入。';notice(state.storageError);return{storageBlocked:true,body:{ids:[]}};}}
function defaultDraft(t){return{content:'',percent:String(t.progress_percent??0),blocker:'keep',blockers:'',resolution:'',artifact:'',submit:false};}
const icons={tasks:'<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V2h6v2M9 10h6M9 14h6M9 18h4"/>',messages:'<path d="M20 11a8 8 0 0 1-8 8H5l-3 3V11a9 9 0 0 1 18 0Z"/><path d="M7 10h8M7 14h5"/>',mine:'<circle cx="12" cy="7" r="4"/><path d="M4 22v-3a8 8 0 0 1 16 0v3"/>'};
function button(text,action,cls){const b=n('button',text,cls);b.type='button';b.onclick=()=>{if(!busy)action();};return b;}
function nav(){const root=$('nav-items');root.replaceChildren();for(const [key,text]of[['tasks','我的任务'],['messages','消息'],['mine','我的']]){const b=button('',()=>{state.tab=key;state.detail=null;render();loadTab(key);});const icon=n('span',undefined,'nav-icon');icon.innerHTML='<svg viewBox="0 0 24 24" aria-hidden="true">'+icons[key]+'</svg>';if(key==='messages'){const unread=state.loaded.messages?messages.filter(m=>!m.read).length:0;if(unread)icon.append(n('span',unread,'nav-unread'));}b.append(icon,n('span',text));b.setAttribute('aria-current',state.tab===key?'page':'false');b.setAttribute('aria-label',text);root.append(b);}}
function badge(t){const known=Object.hasOwn(statuses,t.status);return n('span',known?statuses[t.status]:'其他状态','task-state-label state-'+(known?t.status:'other'));}
function bar(t){const row=n('span',undefined,'task-row-progress');row.style.setProperty('--progress-color',color(t.progress_percent));const p=n('progress');p.max=100;p.value=t.progress_percent??0;p.setAttribute('aria-label',t.title+'任务进度');row.append(p,n('span',(t.progress_percent??0)+'%'));return row;}
const due=t=>t.no_due?'截止：不设期限':t.due_at?'截止：'+new Date(t.due_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}):'截止：未提供';
let requestDetail=null;
function open(id,back){return act(async e=>{let item;
try{item=await service.get(id);}catch(error){
 if(error.status!==404)throw error;
 const request=await service.getRequest(id);if(!alive(e))return;
 requestDetail=request;state.detail=id;state.back=back;state.tab='tasks';render();return;
}
const [t,limits]=await Promise.all([item,employeeLimitsPromise??=attachmentApi().capabilities().catch(()=>null)]);if(!alive(e))return;employeeAttachmentLimits=limits;const index=tasks.findIndex(v=>v.id===id);if(index<0)tasks.push(t);else tasks[index]=t;const original=pending('progress:'+id);if(!state.drafts.has(id))state.drafts.set(id,original?attemptDraft(original.body):defaultDraft(t));state.detail=id;state.back=back;state.tab='tasks';render();});}
function heading(title,sub){$('page-heading').hidden=false;$('page-heading').replaceChildren(n('h2',title),n('p',sub,'subheading'));}
function taskList(root){
 const requestsBox=n('details',undefined,'card');
 requestsBox.append(n('summary','汇报与确认请求'));
 requestsBox.addEventListener('toggle',async()=>{
  if(!requestsBox.open||requestsBox.dataset.loaded==='true')return;
  requestsBox.dataset.loaded='true';
  const e=epoch;
  try{
   const items=await service.requests();if(!alive(e)||!requestsBox.isConnected)return;
   if(!items.length)requestsBox.append(n('p','暂无请求。'));
   for(const item of items)requestsBox.append(button(item.title,()=>open(item.id,'tasks'),'secondary'));
  }catch(error){if(alive(e)&&requestsBox.isConnected){requestsBox.dataset.loaded='false';requestsBox.append(n('p',error.message));}}
 });
 root.append(requestsBox);
$('page-heading').hidden=true;$('page-heading').replaceChildren();const visible=filterTasks(searchTasks(tasks,state.queries.tasks),state.filter);root.className='task-list';if(!state.loaded.tasks){root.append(n('p',state.errors.tasks||'正在读取本人任务…'));root.append(button('重新读取',()=>loadTab('tasks'),'secondary'));return;}if(!visible.length){const empty=n('div',undefined,'empty-state');empty.append(n('h3',state.queries.tasks.trim()?'没有匹配的任务':state.filter?'暂无'+(state.filter==='attention'?'需要关注':statuses[state.filter])+'任务':'当前没有任务'),n('p','可清空搜索，或再次点击已选分类查看全部任务。'));root.append(empty);}for(const t of visible){const card=n('article',undefined,'card task-row'),b=button('',()=>open(t.id,'tasks'),'task-row-toggle'),head=n('span',undefined,'task-row-heading'),summary=n('span',undefined,'task-row-summary');const tags=n('span',undefined,'task-labels');tags.append(badge(t));if(attentionReasons(t).includes('blocked'))tags.append(n('span','受阻','task-state-label attribute-blocked'));if(attentionReasons(t).includes('overdue'))tags.append(n('span','逾期','task-state-label attribute-overdue'));head.append(n('span',t.title,'task-row-title'),tags);summary.append(n('span',employee.display_name+' · '+employee.department),n('span',due(t)));b.append(head,summary,bar(t));b.setAttribute('aria-label',t.title+'，'+statuses[t.status]+'，查看详情');card.append(b);root.append(card);}}
function animateEmployeeView(root){
 const query=state.detail?'':state.queries[state.tab]||'';
 if(!state.detail&&['tasks','messages'].includes(state.tab)&&!state.loaded[state.tab])return;
 animateResult(JSON.stringify([state.tab,state.detail,query,state.filter]),root);
}
function refreshMessages(focusId){const root=$('page');root.replaceChildren();messageList(root);nav();measureHeader();animateEmployeeView(root);if(focusId)document.getElementById(focusId)?.focus({preventScroll:true});}
const employeeMessageType=mountMessageTypeFilter({role:'employee',onChange:type=>{
 state.messageType=type;
 refreshMessages();
}});
$('search-dock').append(employeeMessageType.root);
employeeMessageType.root.hidden=true;
function visibleMessages(){
 return searchMessages(messages,state.queries.messages).filter(m=>matchesMessageType(m.message_type,state.messageType));
}
function messageList(root){
 const visible=visibleMessages(),selected=convergeSelection(state.selectedMessages,visible);
 $('page-heading').hidden=true;$('page-heading').replaceChildren();root.className='message-list';
 const tools=n('section',undefined,'message-tools'),allLabel=n('label',undefined,'bulk-select'),all=n('input');all.type='checkbox';all.id='select-all-messages';all.setAttribute('aria-label','全选当前筛选结果消息');all.checked=visible.length>0&&selected.size===visible.length;all.indeterminate=selected.size>0&&!all.checked;all.disabled=!visible.length;all.onchange=()=>{if(all.checked)visible.forEach(m=>selected.add(m.id));else selected.clear();refreshMessages(all.id);};allLabel.append(all,n('span',all.checked?'取消':'全选'));tools.append(allLabel,n('span','已选 '+selected.size+'/'+visible.length,'selected-count'));
 const actions=n('div',undefined,'message-bulk-actions'),mark=button('标已读',()=>{bulkMessages('read');},'secondary'),clear=button('清除',()=>{bulkMessages('clear');},'secondary');const original=pending('messages');mark.disabled=clear.disabled=selected.size===0||selected.size>200||!!original||!state.loaded.messages;if(original&&!original.storageBlocked){const replay=button('核对原操作',()=>bulkMessages(null,true),'secondary');tools.append(replay);}actions.append(mark,clear);tools.append(actions);root.append(tools);if(selected.size>200)root.append(n('p','每次最多操作200条消息，请缩小搜索或减少选择。'));if(original?.storageBlocked)root.append(n('p',state.storageError));else if(original)root.append(n('p','原消息操作涉及'+original.body.ids.length+'条，结果待核对。'));
 if(!state.loaded.messages){root.append(n('p',state.errors.messages||'正在读取本人消息…'),button('重新读取',()=>loadTab('messages'),'secondary'));return;}
 if(!visible.length){const empty=n('div',undefined,'empty-state');empty.append(n('h3',messages.length?'没有匹配的消息':'暂无消息'),n('p',messages.length?'可重置通知类型或清空搜索查看其他消息。':'消息已清空，任务列表保持不变。'));root.append(empty);}
 for(const m of visible){const card=n('article',undefined,'card message-card'),choice=n('label',undefined,'message-select'),check=n('input');check.type='checkbox';check.id='select-'+m.id;check.checked=selected.has(m.id);check.setAttribute('aria-label','选择消息：'+m.title);check.onchange=()=>{check.checked?selected.add(m.id):selected.delete(m.id);refreshMessages(check.id);};choice.append(check);card.append(choice);
 const b=button('',()=>m.task?open(m.task,'messages'):notice('此消息没有关联任务。'),'message-row'),head=n('div',undefined,'message-head');head.append(n('span',undefined,'message-dot'+(m.read?' read':'')),n('strong',m.title),n('span',messageTypeLabel(m.message_type),'message-category'));const foot=n('div',undefined,'message-footer');foot.append(n('span',formatTime(m.time)+' · '+(m.read?'已读':'未读')),n('span','查看相关任务 ›','message-link'));b.append(head);
 if(['reminder','supplemental_instruction'].includes(m.message_type)){
  b.append(n('p',(m.actor?.name||'领导')+' · '+(m.task_title||m.title)));
  if(m.message_type==='supplemental_instruction'&&m.instruction)b.append(n('p',m.instruction,'message-instruction'));
 }else b.append(n('p',m.text));
 b.append(foot);card.append(b);root.append(card);}
}
function mine(root,pushExpanded=false){$('page-heading').hidden=true;$('page-heading').replaceChildren();root.className='';const c=n('section',undefined,'card profile-card'),h=n('div',undefined,'profile-head'),avatar=n('div',undefined,'avatar profile-avatar'),name=n('div',undefined,'profile-name-block');const url=safeAvatar(profile?.avatar_url,location.origin);if(url){const img=n('img');img.src=url;img.alt='本人头像';img.referrerPolicy='no-referrer';img.onerror=()=>avatar.replaceChildren(n('span','头像','avatar-placeholder'));avatar.append(img);}else avatar.append(n('span','头像','avatar-placeholder'));name.append(n('div',profile?.nickname||employee.display_name||employee.name||'本人','profile-name'));h.append(avatar,name);c.append(h);for(const [k,v]of [['个人昵称',profile?.nickname||'未提供'],['员工姓名',employee.display_name||employee.name||'未提供'],['所属部门',employee.department||'未提供'],['岗位',employee.position||'未提供'],['资料来源',({dingtalk_member_profile:'钉钉授权成员资料',unavailable:'暂无授权资料'})[profile?.source]||profile?.source||'未提供'],['最近同步',profile?.synced_at?formatTime(profile.synced_at):'尚无同步时间'],['资料说明',({PROFILE_UNAVAILABLE:'暂未取得头像或昵称，使用本人姓名和默认头像。',PROFILE_FIELDS_PARTIAL:'授权资料字段不完整，缺失项使用默认显示。'})[profile?.fallback_reason]||profile?.fallback_reason||'资料以授权接口返回为准']]){const row=n('div',undefined,'profile-line');row.append(n('span',k),n('span',v));c.append(row);}if(!state.loaded.mine)c.append(n('p',profileError||'正在读取本人资料…'));root.append(c);const disclosure=n('details',undefined,'card profile-push');
 disclosure.id='profile-push-disclosure';disclosure.open=pushExpanded;
 const summary=n('summary','本人外部通知状态','profile-push-summary');
 const arrow=n('span',undefined,'profile-push-arrow');arrow.setAttribute('aria-hidden','true');summary.append(arrow);
 const push=n('div',undefined,'profile-push-content');disclosure.append(summary,push);root.append(disclosure);
 const e=epoch;mountPush({root:push,role:'employee',api:path=>service.lifecycle(path),isCurrent:()=>alive(e)&&state.tab==='mine'&&push.isConnected,onStatus:s=>{pushStatus=s;ackStore=createAttemptStore(localStorage,s.actor_binding_sha256+':'+session.user.id);},onOpen:id=>open(id,'tasks')});const actions=n('div',undefined,'profile-actions');actions.append(button('刷新本人资料',()=>loadTab('mine'),'secondary profile-refresh'));if(session.can_switch_to_leader===true)actions.append(button('切换领导工作台',()=>location.assign('/leader/'),'secondary profile-switch'));actions.append(button('退出登录',logout,'secondary profile-logout'));root.append(actions);}
function formatTime(value){return value&&Number.isFinite(Date.parse(value))?new Date(value).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'时间未提供';}
function section(title){const c=n('section',undefined,'card detail-card');c.append(n('h3',title));return c;}
function showProgressError(error){
 const backend = error.details;
 const fields = Array.isArray(backend)
  ? backend.map(item=>item.loc?.at(-1))
  : Object.keys(backend?.fields||{});
 if(error.field)fields.push(error.field);
 const messages={content:'请核对进度或反馈内容。',artifact:'请填写有效的成果或结果说明。',
  blockers:'请填写有效的受阻原因。',blocker_resolution_note:'请填写有效的解除受阻说明。',
  expected_at:'请核对预期时间。',progress_percent:'请核对进度百分比。'};
 const input = [...document.querySelectorAll('[data-progress-field]')]
  .find(control => fields.includes(control.dataset.progressField));
 if (!input) return false;
 const hint = document.getElementById(input.getAttribute('aria-describedby'));
 if (!hint) return false;
 hint.textContent = error.field ? error.message : messages[input.dataset.progressField] || error.message;
 hint.hidden = false;
 input.setAttribute('aria-invalid','true');
 requestAnimationFrame(()=>{
  if (!input.isConnected) return;
  input.focus({preventScroll:true});
  input.scrollIntoView({block:'center',behavior:'instant'});
 });
 return true;
}
function bindProgressField(input,field,holder){
 input.dataset.progressField=field;
 const hint=n('small',undefined,'progress-field-error');
 hint.id='progress-error-'+field;
 hint.hidden=true;
 hint.setAttribute('role','alert');
 input.setAttribute('aria-describedby',hint.id);
 input.addEventListener('input',()=>{
  hint.hidden=true;
  input.removeAttribute('aria-invalid');
 });
 holder.append(hint);
}
function renderRequest(root,item){
 heading(item.request_kind==='confirmation'?'请求确认':'请求汇报','请核对领导要求后回复。');
 root.append(button('‹ 返回',()=>{state.tab=state.back;state.detail=null;render();},'secondary'));
 const sectionNode=section(item.title);root.append(sectionNode);
 if(item.due_at)sectionNode.append(n('p',due(item),'meta'));
 if(item.status==='completed'){sectionNode.append(n('p',item.reply?.content||'已回复。'),n('p',item.reply?.result||''));return;}
 const form=n('form'),label=n('label','回复内容'),content=n('textarea');
 content.required=true;content.maxLength=3000;label.append(content);form.append(label);
 const result=n('label',item.request_kind==='confirmation'?'确认结果':'汇报结果');
 const choice=n(item.request_kind==='confirmation'?'select':'textarea');choice.required=true;
 if(item.request_kind==='confirmation')for(const [title,value] of [['请选择',''],['已确认','confirmed'],['无法核实','unconfirmed'],['核实有异常','exception']])choice.add(new Option(title,value));
 else choice.maxLength=3000;
 result.append(choice);form.append(result);
 const submit=n('button','提交回复');form.append(submit);sectionNode.append(form);
 const memo='request-reply:'+item.id;
 const prior=pending(memo);
 if(prior){content.value=prior.body.content;choice.value=prior.body.confirmation_outcome||prior.body.result;submit.textContent='核对原回复';}
 form.onsubmit=event=>{
  event.preventDefault();
  act(async e=>{
   const old=pending(memo);
   if(old){
    let current;
    try{current=await service.requestReplyReceipt(item.id,old.body.idempotency_key);}
    catch(error){if(error.status===404)throw Error('原回复结果仍待核对，未重复提交。');throw error;}
    if(!alive(e))return;
    if(current.id!==item.id||current.status!=='completed')throw Error('原回复结果仍待核对，未重复提交。');
    store.remove(memo);requestDetail=current;render();return;
   }
   const body={idempotency_key:crypto.randomUUID(),version:item.version,content:content.value.trim(),
     ...(item.request_kind==='confirmation'?{confirmation_outcome:choice.value}:{result:choice.value.trim()})};
   store.put(memo,{body,state:'pending'});
   try{
    const current=await service.replyRequest(item.id,body);
    if(alive(e)){store.remove(memo);requestDetail=current;render();}
   }catch(error){
    if(alive(e)){
     if(Number.isInteger(error.status)&&error.status<500&&error.status!==408)store.remove(memo);
     else submit.textContent='核对原回复';
    }
    throw error;
   }
  });
 };
}
function detail(root){if(requestDetail?.id===state.detail){renderRequest(root,requestDetail);return;}const t=tasks.find(x=>x.id===state.detail);heading('任务详情','请核对领导当前指令后反馈。');root.className='';const top=n('div',undefined,'detail-top');top.append(button(state.back==='messages'?'‹ 返回消息':'‹ 返回任务列表',()=>{state.tab=state.back;state.detail=null;render();},'secondary'),badge(t));root.append(top);const receipt=t.receipt,needsAck=receipt.state==='unacknowledged'&&t.status==='open'&&!t.progress?.length;const c=section('当前领导指令');c.append(n('h2',t.title,'detail-title'),n('p',employee.display_name+' · '+employee.department+'　'+due(t),'meta'));if(!needsAck)c.append(bar(t));root.append(c);const change=section('领导指令更新');for(const h of t.command_history||[]){const e=n('div',undefined,'history');e.append(n('p','指令版本 '+(h.instruction_revision||2),'meta'),n('p',h.after?.title||'请核对最新任务指令'));change.append(e);}if(!t.command_history?.length)change.append(n('p','暂无指令更新记录。'));root.append(change);const review=section('反馈与验收');for(const p of t.progress||[]){const entry=n('div');entry.append(n('p',p.content));if(p.artifact)entry.append(n('p','成果：'+p.artifact));renderAttachments(entry,attachmentsForEvent(t.attachments,p));review.append(entry);}for(const r of t.reviews||[]){const entry=n('div');entry.append(n('p',(r.decision==='accept'?'验收通过：':'退回补充：')+r.reason));renderAttachments(entry,attachmentsForEvent(t.attachments,r));review.append(entry);}if(t.status==='awaiting_acceptance')review.append(n('p','成果已提交，等待领导验收。'));if(!(t.progress?.length||t.reviews?.length)&&t.status!=='awaiting_acceptance')review.append(n('p','尚无反馈与验收记录。'));root.append(review);renderAttachmentSummary(root,t.attachments);
const ack=section('任务接收');ack.append(n('p',receipt.state==='acknowledged'?'已接收'+(receipt.acknowledged_at?' · '+formatTime(receipt.acknowledged_at):''):receipt.state==='legacy_started'?'历史任务已开始，接收时间未记录。':'尚未接收'));if(needsAck){let ackPending=null;try{ackPending=ackStore?.get(t.id);}catch{}const ab=button(ackPending?'查询原接收状态':'接受任务',()=>acknowledge(t.id),'accept-task');ab.id='ack-task-button';ab.disabled=!ackStore;c.append(ab);if(!ackStore){const hint=n('p','本人操作范围加载中，暂不能接收。');hint.id='ack-scope-message';c.append(hint);}}root.append(ack);const original=pending('progress:'+t.id);if(original?.storageBlocked)root.append(n('p',state.storageError));else if(original)root.append(n('p','原提交结果待核对，当前表单已锁定。'),button('核对原提交',()=>writeProgress(t.id,true),'secondary'));if(state.conflicts.has(t.id))root.append(n('p','任务版本已变化，草稿保留。请重新读取并核对指令。'),button('读取最新指令',()=>refreshDetail(t.id),'secondary'));
if(['open','in_progress','returned'].includes(t.status)){const f=section('更新进度 / 提交成果'),draft=state.drafts.get(t.id)||defaultDraft(t);state.drafts.set(t.id,draft);const field=(label,key)=>{const l=n('label',label),i=n('textarea');i.value=draft[key];i.maxLength=3000;i.oninput=()=>draft[key]=i.value;l.append(i);bindProgressField(i,key==='resolution'?'blocker_resolution_note':key,l);f.append(l);return i;};field('本次进度或文字反馈','content');const sliderLabel=n('label',undefined,'slider-field'),sliderHead=n('span',undefined,'slider-heading'),output=n('output'),percent=n('input');percent.type='range';percent.id='progress-slider';percent.className='progress-slider';percent.min=0;percent.max=100;percent.step=1;percent.value=draft.percent;percent.setAttribute('aria-label','更新百分比（0至100）');output.htmlFor=percent.id;output.id='progress-percentage';output.setAttribute('aria-live','polite');const update=()=>{draft.percent=percent.value;output.value=percent.value+'%';output.textContent=percent.value+'%';percent.setAttribute('aria-valuetext',percent.value+'%，不代表已验收');const shade=color(Number(percent.value));percent.style.setProperty('--slider-color',shade);percent.style.setProperty('--slider-fill',percent.value+'%');output.style.color=shade;};percent.oninput=update;update();sliderHead.append(n('span','更新百分比'),output);sliderLabel.append(sliderHead,percent);bindProgressField(percent,'progress_percent',sliderLabel);const scale=n('div',undefined,'slider-scale');scale.append(n('span','0%'),n('span','100%'));f.append(sliderLabel,scale,n('p','100% 不会直接完成任务或通过验收。','form-hint'));const block=n('label','受阻状态'),select=n('select');select.setAttribute('aria-label','受阻状态');for(const [v,text]of [['keep','保持当前状态'],['set','标记受阻'],['clear','解除受阻']]){const o=n('option',text);o.value=v;select.append(o);}select.value=draft.blocker;select.onchange=()=>draft.blocker=select.value;block.append(select);bindProgressField(select,'blocker_action',block);f.append(n('p','当前受阻：'+blockerText(t.current_blockers)),block);field('受阻原因（标记受阻时填写）','blockers');field('解除受阻说明（解除时填写）','resolution');field('成果 / 结果说明','artifact');const actions=n('div',undefined,'form-actions'),saveProgress=button('保存进度',()=>writeProgress(t.id,false,false),'secondary'),submitProgress=button('提交成果，待领导验收',()=>writeProgress(t.id,false,true));
 const attachmentRoot=n('div');f.append(attachmentRoot);
 const lock=!!original||needsAck||state.conflicts.has(t.id);
 if(employeeAttachmentLimits){
  const files=employeeAttachments.get(t.id),transport=attachmentApi();
  files.locked=lock;
  mountAttachmentPicker({root:attachmentRoot,draft:files,limits:employeeAttachmentLimits,
   upload:(file,id)=>transport.upload(t.id,file,id),remove:id=>transport.remove(t.id,id),
   isCurrent:()=>state.detail===t.id&&!!session&&!busy,onChange:blocked=>{saveProgress.disabled=submitProgress.disabled=lock||blocked;}});
 }
 actions.append(saveProgress,submitProgress);f.append(actions,n('p','提交成果后等待领导验收。','form-hint'));if(original||needsAck||state.conflicts.has(t.id))for(const i of f.querySelectorAll('input,textarea,select,button'))i.disabled=true;root.append(f);}}

function statusDock(){const dock=$('status-dock');dock.replaceChildren();dock.hidden=state.tab!=='tasks'||!!state.detail;document.body.classList.toggle('has-status-dock',!dock.hidden);if(dock.hidden)return;const row=n('div',undefined,'all-status-summary');for(const [key,label]of[['open','待处理'],['in_progress','进行中'],['awaiting_acceptance','待验收'],['attention','需要关注']]){const count=filterTasks(searchTasks(tasks,state.queries.tasks),key).length,b=button('',()=>{state.filter=state.filter===key?'':key;render();},'all-status-card');b.setAttribute('aria-pressed',String(state.filter===key));b.setAttribute('aria-label',label+'，'+count+'项');b.append(n('span',label),n('strong',count));row.append(b);}dock.append(row);}
function measureHeader(){const style=document.documentElement.style;style.setProperty('--employee-header-height',document.querySelector('header').getBoundingClientRect().height+'px');style.setProperty('--employee-search-height',$('search-dock').hidden?'0px':$('search-dock').getBoundingClientRect().height+'px');style.setProperty('--employee-status-height',$('status-dock').hidden?'0px':$('status-dock').getBoundingClientRect().height+'px');style.setProperty('--employee-message-tools-height',(document.querySelector('.message-tools')?.getBoundingClientRect().height||0)+'px');}
function searchDock(){const dock=$('search-dock'),visible=!state.detail&&['tasks','messages'].includes(state.tab);dock.hidden=!visible;employeeMessageType.root.hidden=!visible||state.tab!=='messages';document.body.classList.toggle('has-search-dock',visible);document.body.classList.toggle('has-message-dock',visible&&state.tab==='messages');if(!visible)return;const value=state.queries[state.tab],input=$('list-search');if(input.value!==value)input.value=value;input.placeholder=state.tab==='tasks'?'搜索任务':'搜索消息';input.setAttribute('aria-label',input.placeholder);$('clear-search').hidden=!value;}
const taskDockNodes = [$('search-dock'), $('status-dock')];
let taskDockScrollAnchor = 0;
function setTaskDockCollapsed(collapsed) {
 document.body.classList.toggle('task-dock-collapsed', collapsed);
 for (const dock of taskDockNodes) dock.inert = collapsed;
}
function updateTaskDock() {
 const y = Math.max(0, window.scrollY);
 if (state.tab !== 'tasks' || state.detail || y < 12 || document.activeElement === $('list-search')) {
  taskDockScrollAnchor = y;
  setTaskDockCollapsed(false);
  return;
 }
 const delta = y - taskDockScrollAnchor;
 if (Math.abs(delta) < 28) return;
 taskDockScrollAnchor = y;
 setTaskDockCollapsed(delta > 0);
}
window.addEventListener('scroll', updateTaskDock, {passive:true});
$('list-search').addEventListener('focus', () => setTaskDockCollapsed(false));
function refreshList(){const root=$('page');root.replaceChildren();searchDock();statusDock();state.tab==='messages'?messageList(root):taskList(root);nav();measureHeader();animateEmployeeView(root);setTaskDockCollapsed(false);taskDockScrollAnchor=0;window.scrollTo({top:0});}
$('list-search').oninput=e=>{if(!state.detail&&['tasks','messages'].includes(state.tab)){state.queries[state.tab]=e.target.value;refreshList();}};
$('clear-search').onclick=()=>{state.queries[state.tab]='';refreshList();$('list-search').focus({preventScroll:true});};
function updateGreeting(){$('greeting').textContent=greetingFor(employee);$('employee-department').textContent=employee.department;measureHeader();}
function render(background=false){const pushExpanded=$('profile-push-disclosure')?.open===true;const y=window.scrollY,active=document.activeElement,field=active?.dataset.progressField;const selection=active?.tagName==='TEXTAREA'?[active.selectionStart,active.selectionEnd]:null;const root=$('page');root.replaceChildren();searchDock();statusDock();state.detail?detail(root):state.tab==='messages'?messageList(root):state.tab==='mine'?mine(root,pushExpanded):taskList(root);nav();measureHeader();if(background){
 if(field){const replacement=root.querySelector('[data-progress-field="'+CSS.escape(field)+'"]');replacement?.focus({preventScroll:true});if(selection)replacement?.setSelectionRange(...selection);}
 if(window.scrollY!==y)window.scrollTo({top:y,behavior:'instant'});
 }else{animateEmployeeView(root);setTaskDockCollapsed(false);taskDockScrollAnchor=0;window.scrollTo({top:0});}}window.addEventListener('resize',measureHeader);window.visualViewport?.addEventListener('resize',measureHeader);setInterval(updateGreeting,60000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)updateGreeting();});async function loadTab(tab){return act(async e=>{state.errors[tab]='';try{if(tab==='tasks'){const items=await service.list();if(!alive(e))return;tasks=items;state.loaded.tasks=true;}else if(tab==='messages'){const r=await service.messages();if(!alive(e))return;messages=r.items.map(m=>({...m,task:m.task_id,time:m.created_at}));messagesRevision=r.revision;state.loaded.messages=true;convergeSelection(state.selectedMessages,visibleMessages());}else{const p=await service.profile();if(!alive(e))return;profile=p;state.loaded.mine=true;profileError='';}if(state.tab===tab&&!state.detail)render();notice();}catch(error){if(alive(e)){state.errors[tab]=error.message;if(tab==='mine')profileError=error.message;if(state.tab===tab&&!state.detail)render();}throw error;}});}
async function refreshDetail(id){return act(async e=>{const t=await service.get(id);if(!alive(e))return;tasks[ tasks.findIndex(x=>x.id===id) ]=t;state.conflicts.delete(id);render();notice('已读取最新指令，草稿保留。请核对后再提交。');});}
async function writeProgress(id,replay=false,submit=false){return act(async e=>{const t=tasks.find(x=>x.id===id);if(!t)throw Error('请先重新读取任务。');let original=pending('progress:'+id);if(original?.storageBlocked)throw Error(state.storageError);if(!replay){if(original||state.conflicts.has(id))throw Error('请先核对原提交或最新指令。');const draft=state.drafts.get(id);draft.submit=submit;let body;try{body=progressBody(t,draft);const ids=attachmentIds(employeeAttachments.get(id));if(ids.length)body.attachment_ids=ids;}catch(error){if(showProgressError(error))return;throw error;}original=store.put('progress:'+id,{id,body,state:'pending'});}else if(!original)throw Error('没有可核对的原提交。');if(!alive(e))return;try{let result;
if(replay){
 try{result=await service.progressReceipt(id,original.body.idempotency_key);}
 catch(error){error.uncertain=true;if(error.status===404)error.message='尚未查到原进度回执，结果待确认。';throw error;}
}else result=await service.progress(id,original.body);if(!alive(e))return;try{store.remove('progress:'+id);}catch{throw Object.assign(Error('原回执已返回，但本机凭据清理未确认，请核对原提交。'),{uncertain:true});}tasks[tasks.findIndex(x=>x.id===id)]=result;state.drafts.set(id,defaultDraft(result));employeeAttachments.clear(id);state.conflicts.delete(id);render();live.wake(true);successToast(result.status==='awaiting_acceptance'?'成果已保存，等待领导验收。':'进度已保存。');}catch(error){if(alive(e)){if(!error.uncertain){store.remove('progress:'+id);if(error.status===409)state.conflicts.add(id);}render();if(showProgressError(error))return;notice(error.message+(error.uncertain?' 原请求已保留，请核对原提交，不会换新请求。':''));}throw error;}});}
async function bulkMessages(action,replay=false){return act(async e=>{let original=pending('messages');if(original?.storageBlocked)throw Error(state.storageError);if(!replay){if(original)throw Error('请先核对原消息操作。');const visible=visibleMessages();convergeSelection(state.selectedMessages,visible);const ids=visible.filter(m=>state.selectedMessages.has(m.id)).map(m=>m.id);if(!ids.length||ids.length>200||!state.loaded.messages)throw Error('请先选择当前消息。');original=store.put('messages',{body:{idempotency_key:crypto.randomUUID(),revision:messagesRevision,action,ids},state:'pending'});}else if(!original)throw Error('没有可核对的原消息操作。');if(!alive(e))return;try{let r=await (replay?service.bulkReceipt(original.body):service.bulk(original.body));if(!alive(e))return;if(replay){try{r=await service.messages();}catch(error){error.uncertain=true;throw error;}if(!alive(e))return;}try{store.remove('messages');}catch{throw Object.assign(Error('原回执已返回，但本机凭据清理未确认，请核对原操作。'),{uncertain:true});}messages=r.items.map(m=>({...m,task:m.task_id,time:m.created_at}));messagesRevision=r.revision;state.selectedMessages.clear();refreshMessages();live.wake(true);successToast('消息操作已确认。');}catch(error){if(alive(e)){if(!replay&&!error.uncertain)store.remove('messages');if(error.status===409){state.loaded.messages=false;state.errors.messages='消息已变化，请重新读取并核对。';}refreshMessages();notice(error.message+(error.uncertain?' 原操作已锁定，只可核对原提交。':''));}throw error;}});}
async function authRequest(path,options){const r=await fetch(path,{credentials:'same-origin',...options,signal:options?.signal||AbortSignal.timeout(20000)});return r;}
async function authWrite(path,body){const token=decodeURIComponent(document.cookie.split('; ').find(x=>x.startsWith('__Host-a1_personal_csrf='))?.split('=').slice(1).join('=')||'');const r=await authRequest(path,{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':token},body:JSON.stringify(body)});let d;try{d=await r.json();}catch{throw Error('登录响应无法核实，请重新核对。');}if(!r.ok)throw Object.assign(Error(({IDENTITY_NOT_ALLOWED:'当前身份未获本人内测授权。',PILOT_STOPPED:'本次内测已停用。',DINGTALK_AUTH_FAILED:'本人免登未完成，请重试。',AUTH_REQUIRED:'请重新登录。'})[d.error?.code]||'登录操作未完成（'+r.status+'）'),{status:r.status});return d;}
async function enter(flowCurrent=()=>true,onWorkspace=()=>{}){const attempt=++enterAttempt,isCurrent=()=>flowCurrent()&&attempt===enterAttempt;const e=epoch;const next=await startupMeasure('session',()=>service.session());if(e!==epoch||!isCurrent())throw Error('账号已变化，请重新登录。');onWorkspace();session=next;employee={...next.user,display_name:next.user.display_name||next.user.name,department:next.user.department||'未提供',position:next.user.position||'未提供'};store=createAttemptStore(localStorage,next.organization.id+':'+next.user.id);pushStatus=null;ackStore=null;void startupMeasure('actor_context',()=>service.lifecycle('/api/v1/employee/push/status')).then(value=>{const context=validPush(value,'employee');if(alive(e)&&isCurrent()){pushStatus=context;ackStore=createAttemptStore(localStorage,context.actor_binding_sha256+':'+next.user.id);const ackButton=$('ack-task-button');if(ackButton&&state.detail){try{ackButton.textContent=ackStore.get(state.detail)?'查询原接收状态':'接受任务';ackButton.disabled=busy;if(busy)ackButton.dataset.busyDisabled='1';$('ack-scope-message')?.remove();}catch{ackButton.disabled=true;}}startupMark('actor_ready');}}).catch(()=>{if(alive(e)&&isCurrent()){pushStatus=null;ackStore=null;}});const items=await startupMeasure('first_data',()=>service.list());if(!alive(e)||!isCurrent())throw Error('账号已变化，请重新登录。');tasks=items;state.loaded.tasks=true;state.loaded.messages=false;state.loaded.mine=false;state.tab='tasks';state.detail=null;busy=false;updateGreeting();render();}
let authConfig=null;let loginStorage;try{loginStorage=sessionStorage;}catch{}
const live=createLiveRefresh({
 identity:()=>session&&!$('app').hidden?session:null,
 read:signal=>service.revision(signal),
 refresh:refreshEmployee,
 onAuthError:invalidate
});
async function refreshEmployee(current){
 if(busy||requestDetail?.id===state.detail)return false;
 const stamp=employeeAction, id=state.detail, tab=state.tab;
 const results=await Promise.allSettled([
  tab==='tasks'||id?service.list():null,
  service.messages(),
  id?service.get(id).catch(error=>{if(error.status===404)return null;throw error;}):null,
  tab==='mine'?service.profile():null
 ]);
 if(!current()||busy||stamp!==employeeAction||id!==state.detail||tab!==state.tab)return false;
 const [items,inbox,task,nextProfile]=results.map(result=>result.value);
 const detailRead=results[2].status==='fulfilled';
 const previous=tasks.find(t=>t.id===id);
 const draft=state.drafts.get(id);
 const dirty=previous&&draft&&(JSON.stringify(draft)!==JSON.stringify(defaultDraft(previous))||employeeAttachments.get(id).entries.length>0);
 let changed=false;
 if(items){
  const next=items.filter(t=>!id||t.id!==id||!detailRead||task).map(t=>task?.id===t.id&&task.version>=t.version?task:t);
  if(task&&!next.some(t=>t.id===id))next.push(task);
  changed=!state.loaded.tasks||JSON.stringify(tasks)!==JSON.stringify(next);
  tasks=next;
  state.loaded.tasks=true;
 }
 if(task&&!items&&(!previous||task.version>=previous.version)&&JSON.stringify(task)!==JSON.stringify(previous)){
  tasks=tasks.filter(t=>t.id!==id).concat(task);
  changed=true;
 }
 if(id&&detailRead&&(!task||task.version!==previous?.version)){
  if(!task){changed=true;state.detail=null;state.tab=state.back;notice('当前任务已不在本人可见范围，未提交草稿已保留。');}
  else if(dirty)state.conflicts.add(id);
  else state.drafts.set(id,defaultDraft(task));
 }
 const inboxChanged=inbox&&(inbox.revision!==messagesRevision||!state.loaded.messages);
 if(inboxChanged){
  messages=inbox.items.map(m=>({...m,task:m.task_id,time:m.created_at}));
  messagesRevision=inbox.revision;
  state.loaded.messages=true;
  convergeSelection(state.selectedMessages,visibleMessages());
 }
 if(nextProfile){changed=true;profile=nextProfile;state.loaded.mine=true;}
 if(changed||tab==='messages'&&inboxChanged)render(true);
 else if(inboxChanged)nav();
 if(results.some(result=>result.status==='rejected'))throw Error('部分页面数据尚未更新');
}
const flow=createPersonalLoginFlow({readConfig:async()=>authConfig=await readBootstrap(authRequest),enter,preload:()=>preloadLoginSDK(document),load:()=>loadSDK(document),exchange:body=>authWrite('/api/v1/auth/dingtalk',body),availability:c=>loginAvailability(c,{protocol:location.protocol,userAgent:navigator.userAgent}),storage:loginStorage,onTiming:startupMark,onState:s=>{if(logoutMode)return;const ready=!s.busy&&!s.message&&!s.canRetry&&!!session;if(ready){$('boot-shell').hidden=true;$('app').hidden=false;document.body.classList.remove('booting');startupMark('home_ready');measureHeader();openInitialLink();live.wake();}else{$('app').hidden=true;document.body.classList.add('booting');showBoot(s.busy?(s.phase==='workspace'?'正在读取工作台':'登陆中...'):s.message,s.busy,s.canRetry);}}});
function logout(){if(logoutFlight)return logoutFlight;logoutMode=true;flow.suppress();invalidate();showBoot('正在退出登录',true);const job=authWrite('/api/v1/auth/logout',{}).then(()=>{logoutMode=false;showBoot('已退出登录',false,true);}).catch(()=>{showBoot('退出尚未确认，请重试退出。',false,true);}).finally(()=>{logoutFlight=null,pushStatus=null,ackStore=null,linkEpoch=null;});logoutFlight=job;return job;}
$('boot-retry').onclick=()=>logoutMode?logout():flow.login();
flow.prepare();

function openInitialLink(){if(!session||linkEpoch===epoch)return;linkEpoch=epoch;try{const id=parseTaskLink(location.search);if(id)open(id,'tasks');}catch(error){notice(error.message);}}
async function acknowledge(id){return act(async e=>{if(!ackStore)throw Error('本人操作范围尚未核验。');const task=tasks.find(t=>t.id===id);if(task?.receipt.state!=='unacknowledged')return;let original=ackStore.get(id);if(original){const latest=await service.get(id);if(!alive(e))return;tasks[tasks.findIndex(t=>t.id===id)]=latest;if(original.state==='conflict')ackStore.remove(id);render();notice(original.state==='conflict'?'已读取最新接收状态，请核对后再明确接收。':'已查询任务接收状态；原请求保留，不自动重提。');return;}original=ackStore.put(id,{id,body:{idempotency_key:crypto.randomUUID(),version:task.version},state:'pending'});if(!alive(e))return;try{const result=await service.ack(id,original.body);if(!alive(e))return;if(result.receipt.state!=='acknowledged'||result.status!==task.status)throw Object.assign(Error('接收回执无法核实。'),{uncertain:true});tasks[tasks.findIndex(t=>t.id===id)]=result;ackStore.remove(id);render();live.wake(true);successToast('任务已接收。');}catch(error){if(alive(e)){if(error.status===409)ackStore.put(id,{...original,state:'conflict'});else if(!error.uncertain)ackStore.remove(id);render();notice(error.message+(error.uncertain?' 原接收请求已保留，请查询原接收状态。':''));}throw error;}});}
