import {attachmentTransport,createAttachmentDrafts,renderAttachments,renderAttachmentSummary,attachmentsForEvent,closeAttachmentPreviews} from './attachments.js?v=attachment-heic-20261105';
import {mountRecordingProgress,recordingText} from './recording-progress.js?v=recording-dispatch-combinations-20261105';
import {createLiveRefresh} from './live-refresh.js?v=leader-session-classification-20261105';
import {startupMark,startupMeasure} from './startup-timing.js?v=mobile-startup-v1';
import {parseTaskLink} from './task-link.js';
import {validPush,mountPush,mountInbox,validInbox,requestSha} from './lifecycle.js?v=notice-interaction-hotfix-20261105';
import {mountRecordInfo} from './record-info.js?v=record-info-v1';
import {installViewportLayout} from './viewport-layout.js?v=inline-attention-20261105';
import {recordingListTime,recordingManagementAllowed,createRecordingManagementState,renderRecordingManagement} from './recording-management.js?v=task-actions-20261104';
import {createPageData,pageKeys,taskPage} from './page-data.js?v=live-refresh-20261105';
import {recipientAllowed as recipientCapabilityAllowed,recipientRequest,freezeRecipient,recipientSummary,validationNotice} from './recipient-context.js?v=live-boundary-v1';
import {readBootstrap,loginAvailability,loadSDK,preloadLoginSDK,createPersonalLoginFlow,renderLoginLoading} from './personal-auth.js?v=login-preload-20261104';
import {request,fixtureMode} from './transport.js?v=directory-v4';
import {mountMessageTypeFilter,matchesMessageType,messageTypeLabel} from './message-types.js?v=notice-interaction-hotfix-20261105';
import {createNoticeSelection,noticeCard,noticeSelectionBar} from './notice-cards.js?v=notice-interaction-hotfix-20261105';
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

const $=id=>document.getElementById(id), BASE='/api/v1/demo-mvp';
const S={session:null,tab:'tasks',tasks:[],allTasks:[],allTasksVerified:false,allTasksLoading:false,linkTasks:[],inputs:[],requests:[],receipts:[],members:[],audio:null,recording:null,recordings:[],history:[],config:null,taskStatusFilter:'',appliedFilters:{status:'',department:'',deadline:''},searchLoading:false,searchError:false,selection:0,previewEpoch:0,epoch:0,directoryRecipient:null};
if(fixtureMode){document.querySelector('.boundary').textContent='本地页面演练 · 全部为合成数据 · 刷新重置 · 不连接钉钉、不发送通知';$('login-form').hidden=true;$('login').querySelector('p').textContent='进入合成领导账号，体验任务管理与录音草稿。';}
const mobileCaptureEnvironment=()=>/Android|iPhone|iPod/i.test(navigator.userAgent)&&!/Windows|Macintosh/i.test(navigator.userAgent);
function desktopSyntheticUploadAllowed(){
 const v=S.config?.validation;
 return !mobileCaptureEnvironment()&&personalMode&&S.session?.features?.recording===true&&
  S.session.features.audio_upload===true&&v?.scope==='isolated_synthetic_directory'&&
  v.synthetic_audio_upload_enabled===true&&typeof v.instance_id==='string'&&!!v.instance_id&&
  v.notifications_to_employees===false&&v.live_model_requests_enabled===false;
}
function recordingIntakeAllowed(){
 return mobileCaptureEnvironment()?(!personalMode||S.session?.features?.browser_recording===true):desktopSyntheticUploadAllowed();
}

const statusText={open:'待处理',in_progress:'进行中',awaiting_acceptance:'待验收',completed:'已完成',returned:'已退回',draft:'待补充 / 确认',confirmed:'已处理',deferred:'已延期',cancelled:'已取消',terminated:'已终止',needs_review:'待核对'};
const taskStatusLabel=status=>Object.hasOwn(statusText,status)?statusText[status]:'其他状态';
let searchReturnView = null;
const personalMode=!fixtureMode;
const personSelectionAttempts=new Map();

let leaderPushStatus=null,leaderActorFlight=null,linkHandledEpoch=null,enterAttempt=0;
let recordingManagementState=createRecordingManagementState();
let employeesView=null;const recipientNotReady='预选接收人尚未开放录音绑定；请先清除预选后再保存录音或指令。';
let recorder=null,transcription=null,holdRecorder=null,recordingPollTimer=null,recordingViewToken=0,detailGeneration=0,detailIntent=0;const keys=new WeakMap();
installViewportLayout({document,window,onModalOpen:()=>holdRecorder?.cancel()});
const recordInfo=mountRecordInfo({heading:document.querySelector('.view-heading'),toggle:$('record-info-toggle'),panel:$('record-info-panel'),content:$('record-info-content'),closeButton:$('record-info-close'),description:$('view-description'),captureDescription:$('record-capture-description'),document,window});
const el=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=String(text);if(cls)n.className=cls;return n;};
const fmt=v=>v?new Date(v).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'未提供';
const person=p=>p?[p.name,p.department,p.id].filter(Boolean).join(' · '):'未指定';
const localTime=v=>v?new Date(new Date(v).getTime()+28800000).toISOString().slice(0,16):'';
const delegatedLeader=()=>S.session?.user?.access_scope==='delegated_owner_recipient';
const counterpartOnly=()=>S.config?.scope?.assignment==='counterpart_only';
function syncLeaderSessionNavigation(){
 document.querySelector('.switch-employee').hidden=S.session?.user?.can_switch_to_employee!==true;
 $('department').closest('label').hidden=counterpartOnly();
}
function leaderActionScope(){return S.session?.actor_binding_sha256||(!delegatedLeader()?leaderPushStatus?.actor_binding_sha256:undefined);}
function updateGreeting(){const hour=Number(new Intl.DateTimeFormat('en-US',{timeZone:'Asia/Shanghai',hour:'2-digit',hourCycle:'h23'}).format(new Date()));$('greeting').textContent=hour>=5&&hour<11?'早安':hour>=11&&hour<14?'午安':hour>=14&&hour<18?'下午好':'晚上好';const user=S.session?.user;const name=[user?.display_name,user?.name].find(x=>typeof x==='string'&&x.trim()&&x.trim()!=='本人内测');$('identity').textContent=name?name.trim():'';}
setInterval(updateGreeting,60000);document.addEventListener('visibilitychange',()=>{if(!document.hidden)updateGreeting();});updateGreeting();
let successTimer;
function successToast(message){
 notice(message);
 for(const id of ['notice','detail-notice']) $(id).classList.add('success-toast');
 successTimer=setTimeout(()=>notice(),2400);
}
function notice(message=''){clearTimeout(successTimer);for(const id of ['notice','detail-notice'])$(id).classList.remove('success-toast');$('notice').textContent=message;$('notice').hidden=!message;$('detail-notice').textContent=message;$('detail-notice').hidden=!message;}
const guardedButtons=new WeakSet();
async function guard(fn,b,shouldNotify=()=>true){if(b&&guardedButtons.has(b))return;if(b)guardedButtons.add(b);if(shouldNotify())notice();if(b)b.disabled=true;const before=leaderMutation;guardedCount++;try{return await fn();}catch(e){if(shouldNotify())notice(e.message||'操作未完成，请重试');}finally{guardedCount--;if(before!==leaderMutation&&personalMode)live.wake(true);if(b){guardedButtons.delete(b);b.disabled=false;}}}
function button(text,fn,cls='secondary'){const b=el('button',text,cls);b.type='button';b.onclick=()=>guard(()=>fn(b),b);return b;}
async function api(path,body,options={}){const epoch=S.epoch,headers={};if(body!==undefined){headers['Content-Type']='application/json';headers['X-CSRF-Token']=decodeURIComponent(document.cookie.split('; ').find(x=>x.startsWith((personalMode?'__Host-a1_personal_csrf':'a1_trial_csrf')+'='))?.split('=').slice(1).join('=')||'');}const r=await request(path.startsWith('/api/')?path:BASE+path,{method:body===undefined?'GET':'POST',credentials:'same-origin',headers,signal:options.signal||(personalMode&&document.body.classList.contains('auth-gated')?AbortSignal.timeout(20000):undefined),body:body===undefined?undefined:JSON.stringify(body)});let data={};try{data=await r.json();}catch{}if(epoch!==S.epoch)throw Error('账号已变化，请重新操作');if(!r.ok){if(r.status===401&&S.session)reset();const code=data.error?.code||data.detail?.code||data.detail||'REQUEST_FAILED';const labels={DIRECTORY_VERSION_CHANGED:'员工目录已更新，请刷新后从原草稿按新目录重审。',DIRECTORY_REVIEW_RECORDING_NOT_SAFE:'录音尚在处理或结果待核对，暂不能重审草稿。',DELEGATE_RECIPIENT_NOT_ALLOWED:'负责人超出试点授权范围。请选择试点授权中的其他人员。',AUTH_NOT_CONFIGURED:'本人内测尚未配置完成',PILOT_STOPPED:'本次内测已停用',DINGTALK_AUTH_FAILED:'钉钉免登失败，请重新登录',IDENTITY_NOT_ALLOWED:'当前身份不在本人内测允许范围',LOGIN_CHALLENGE_INVALID:'登录已过期，请重新发起登录',LOGIN_REPLAY:'此登录凭据已使用，请重新登录',AUTH_REQUIRED:'请先通过钉钉本人免登',CSRF_REQUIRED:'会话校验失败，请重新登录',ORIGIN_REJECTED:'当前入口未获授权',FEATURE_DISABLED:'首期尚未开放此功能',FIXTURE_ROUTE_NOT_SUPPORTED:'本地页面演练尚未模拟此操作；没有发送真实请求',LEADER_REQUIRED:'请使用领导账号',VERSION_CONFLICT:'记录已更新，请关闭详情并刷新后重新核对',PERSON_SELECTION_CONFLICT:'人员选择与原文证据冲突，请核对姓名和部门',PERSON_EVIDENCE_CONFLICT:'人员证据存在冲突，请澄清原文',DUE_CONFIRMATION_REQUIRED:'请填写截止时间或勾选不设期限',TASK_SELECTION_REQUIRED:'请选择关联任务',NOT_FOUND:'该记录不存在或不在当前账号权限范围',ASR_NOT_CONFIGURED:'真实转写服务未配置，请人工填写转写'};const error=Error(labels[code]||`操作未完成（${r.status} / ${typeof code==='string'?code:'字段校验失败'}）`);error.status=r.status;error.code=typeof code==='string'?code:'INVALID_REQUEST';error.details=data.error?.details;const retry=r.headers.get('Retry-After');if(retry)error.retryAfter=retry;throw error;}if(body!==undefined&&S.session&&personalMode){leaderMutation++;live.wake(true);}return data;}
const unresolvedSaves=new Map();
async function save(path,body,holder){
 if(S.directoryRecipient&&path==='/inputs')throw Error('纯文字指令不会沿用录音预选。请清除预选，并在正文填写负责人。');
 if(S.directoryRecipient&&path.includes('/recordings')&&!recipientAllowed(S.session,S.config))throw Error(recipientNotReady);
 const owner=S.session;
 const pending=unresolvedSaves.get(path);
 if(pending===owner){
  const currentPath=path.replace(/\/(confirm|transcript|instruction)$/,'');
  await api(currentPath,undefined,{signal:AbortSignal.timeout(15000)});
  throw Error('已读取当前状态，原保存结果仍待确认。');
 }
 const signature=JSON.stringify(body);
 let key=keys.get(holder);
 if(!key||key.sig!==signature){key={sig:signature,id:crypto.randomUUID()};keys.set(holder,key);}
 try{return await api(path,{...body,idempotency_key:key.id},{signal:AbortSignal.timeout(20000)});}
 catch(error){
  if(S.session===owner&&(!Number.isInteger(error.status)||error.status===408||error.status>=500)){
   unresolvedSaves.set(path,owner);
   throw Error('保存结果待确认。再次操作仅查询当前状态，已填内容保留。');
  }
  throw error;
 }
}
/* Server-authoritative, session-bound attention notifications. */
const N={enabled:false,items:[],unread:null,revision:null,cursor:null,loaded:false,loading:false,reading:false,readToken:0,bulkBusy:false,bulkToken:0,bulkPending:null,itemPending:null,itemStorageBlocked:false,bulkConflict:false,bulkRefreshConfirmed:false,failures:0,paused:false,timer:null,controller:null,generation:0,openToken:0,readKeys:new Map(),retryDelay:null,message:''};
const notificationReasons={overdue:'逾期',due_soon:'临期',blocked:'受阻',person_selection:'待选择员工',recording_review:'指令需要核对'};
function notificationAllowed(){return !!S.session&&N.enabled&&document.visibilityState==='visible';}
function stopNotificationPolling(clear=false){clearTimeout(N.timer);N.timer=null;N.retryDelay=null;N.generation++;N.controller?.abort();N.controller=null;N.loading=false;if(clear){N.enabled=false;N.items=[];N.unread=null;N.revision=null;N.cursor=null;N.loaded=false;N.failures=0;N.paused=false;N.message='';N.readKeys.clear();N.reading=false;N.readToken++;N.bulkBusy=false;N.bulkToken++;N.bulkPending=null;N.itemPending=null;N.itemStorageBlocked=false;N.bulkConflict=false;N.bulkRefreshConfirmed=false;N.openToken++;$('notification-toggle').hidden=true;renderNotifications();}}
function notificationMessage(content,message,kind=''){const p=el('p',message,kind);content.append(p);}
const leaderMessageFilter={type:'',query:''};
const attentionNoticeFilter={type:'',query:''};
const attentionSelection=createNoticeSelection();
const inboxSelection=createNoticeSelection();
const attentionFiltered=()=>!!attentionNoticeFilter.type||!!attentionNoticeFilter.query.trim();
const attentionType=mountMessageTypeFilter({role:'attention',onChange:type=>{attentionNoticeFilter.type=type;renderNotifications();}});
const attentionSearch=el('input');
attentionSearch.type='search';
attentionSearch.placeholder='搜索录音与任务提醒';
attentionSearch.setAttribute('aria-label',attentionSearch.placeholder);
attentionSearch.oninput=()=>{attentionNoticeFilter.query=attentionSearch.value;renderNotifications();};
$('notification-filters').append(attentionSearch,attentionType.root);
const attentionItemSlot=()=>`a1-leader-attention-items.v1:${S.session.organization.id}:${S.session.user.id}`;
function restoreAttentionWrite(){
 try{
  const raw=localStorage.getItem(attentionItemSlot());
  if(!raw)return;
  const body=JSON.parse(raw);
  if(!['clear','pin','unpin'].includes(body?.action)||!Number.isInteger(body.expected_revision)||
     typeof body.idempotency_key!=='string'||!Array.isArray(body.ids)||!body.ids.length||
     body.ids.length>200||!body.ids.every(id=>typeof id==='string'))throw Error('提醒操作记录无法核实');
  N.itemPending=body;
 }catch{N.itemStorageBlocked=true;}
}
function forgetAttentionWrite(){
 try{localStorage.removeItem(attentionItemSlot());N.itemPending=null;}
 catch{N.itemStorageBlocked=true;}
}
async function writeAttentionItems(action,ids,recover=false){
 if(!notificationAllowed()||N.bulkBusy||N.bulkPending||N.reading||N.bulkConflict||N.itemStorageBlocked)return;
 let body=N.itemPending;
 if(!recover){
  if(body||!N.loaded||!Number.isInteger(N.revision))return;
  const query=attentionNoticeFilter.query.trim().toLowerCase();
  const visible=new Set(N.items.filter(item=>matchesMessageType(item.type,attentionNoticeFilter.type)&&matchesAttentionText(item,query)).map(item=>item.id));
  const selected=[...new Set(ids)].filter(id=>visible.has(id));
  if(!selected.length||selected.length>200)return;
  if(action==='clear'&&!window.confirm('删除选中的提醒？关联任务与录音会保留。'))return;
  body={action,ids:selected,expected_revision:N.revision,idempotency_key:crypto.randomUUID()};
  try{localStorage.setItem(attentionItemSlot(),JSON.stringify(body));N.itemPending=body;}
  catch{N.itemStorageBlocked=true;renderNotifications();return;}
 }
 if(!body)return;
 stopNotificationPolling();
 const epoch=S.epoch;
 N.bulkBusy=true;N.message='';renderNotifications();
 let refresh=false;
 try{
  const base='/api/v1/leader/notifications/bulk';
  const reply=await api(recover?base+'-receipts/'+encodeURIComponent(body.idempotency_key):base,recover?undefined:body,{signal:AbortSignal.timeout(8000)});
  if(recover&&(reply.contract_version!=='message-bulk-receipt.v1'||reply.role!=='leader'||
     reply.idempotency_key!==body.idempotency_key||reply.state!=='committed'||
     reply.request_sha256!==await requestSha(body)))throw Error('提醒操作回执与原请求不一致');
  if(epoch!==S.epoch)return;
  const result=recover?reply.response:reply;
  if(result.scope!=='workbench_only'||result.action!==body.action||!Number.isInteger(result.revision)||
     !Number.isInteger(result.affected_count)||result.affected_count<0||result.affected_count>body.ids.length||
     !Number.isInteger(result.unread_count)||result.unread_count<0)throw Error('提醒操作回执无法核实');
  forgetAttentionWrite();
  if(body.action==='clear')attentionSelection.exit();
  successToast({clear:'提醒已删除。',pin:'提醒已置顶。',unpin:'提醒已取消置顶。'}[body.action]);
  refresh=true;
 }catch(error){
  if(epoch!==S.epoch)return;
  if(error.status===401){reset();return;}
  if(!recover&&Number.isInteger(error.status)&&error.status<500){
   forgetAttentionWrite();refresh=error.status===409;
   notice(refresh?'提醒已变化，请重新核对后操作。':error.message);
  }else notice('提醒操作结果待核对，可查询原操作。');
 }finally{
  if(epoch===S.epoch){
   N.bulkBusy=false;renderNotifications();
   if(refresh){N.paused=false;await refreshNotifications(true);}
  }
 }
}
function matchesAttentionText(item,query){
 return [item.task_title,messageTypeLabel(item.type),...(item.reasons||[]).map(reason=>notificationReasons[reason]||reason)].join(' ').toLowerCase().includes(query);
}
function renderNotifications(){
  const badge=$('notification-badge'),toggle=$('notification-toggle'),content=$('notification-content');
  badge.hidden=N.unread===null||N.unread<=0;
  badge.textContent=N.unread>99?'99+':String(N.unread??'');
  toggle.setAttribute('aria-label',N.unread===null?'录音与任务提醒':`录音与任务提醒，${N.unread} 条未读`);
  const bulkLocked=!!N.itemPending||N.itemStorageBlocked||attentionSelection.active||attentionFiltered()||!N.enabled||!N.loaded||N.reading||N.bulkBusy||N.bulkPending||N.bulkConflict;
  $('notification-read-all').disabled=!!bulkLocked||N.unread===null||N.unread<=0;
  $('notification-clear-all').disabled=!!bulkLocked||N.items.length===0;
  content.replaceChildren();content.setAttribute('aria-busy',N.loading||N.bulkBusy?'true':'false');
  if(!N.enabled){$('notification-panel').hidden=true;notificationMessage(content,'站内提醒暂不可用。');return;}
  if(N.bulkBusy)notificationMessage(content,'正在处理提醒，请稍候。');
  if(N.itemStorageBlocked)notificationMessage(content,'本机提醒操作记录不可用，暂只能查看。','notification-error');
  if(N.itemPending&&!N.bulkBusy)content.append(button('核对原提醒操作',()=>writeAttentionItems(null,[],true),'secondary'));
  if(N.bulkPending){notificationMessage(content,'上次批量操作结果未确认；内容和未读数保持原样。可用原请求重试核对。','notification-error');content.append(button('查询当前提醒',()=>runBulkNotification(N.bulkPending.action,true),'secondary'));}
  if(N.bulkConflict){notificationMessage(content,'提醒已变化，未执行批量操作。请刷新后重新选择。','notification-error');content.append(button('刷新提醒',async()=>{N.bulkConflict=false;await refreshNotifications(true);},'secondary'));}
  if(N.message){notificationMessage(content,N.message,'notification-error');if(N.paused||!N.loaded)content.append(button('重试读取',async()=>{N.paused=false;N.failures=0;N.message='';await refreshNotifications(true);},'secondary'));if(!N.loaded)return;}
  if(!N.loaded){if(!N.bulkPending&&!N.bulkConflict)notificationMessage(content,N.loading?'正在加载提醒…':'提醒尚未加载。');return;}
  const filter=attentionNoticeFilter;
  const query=filter.query.trim().toLowerCase();
  const items=attentionSelection.visible(N.items.filter(item=>matchesMessageType(item.type,filter.type)&&
   matchesAttentionText(item,query)));
  if(!items.length)notificationMessage(content,attentionFiltered()
   ?(N.cursor?'已加载提醒中没有匹配项。':'没有匹配的站内提醒。')
   :'暂无提醒');
  const locked=N.reading||N.bulkBusy||!!N.bulkPending||N.bulkConflict;
  const writable=!locked&&!N.itemPending&&!N.itemStorageBlocked;
  content.append(noticeSelectionBar({state:attentionSelection,items,onChange:renderNotifications,disabled:locked,
   onDelete:writable?()=>writeAttentionItems('clear',[...attentionSelection.ids]):null}));
  const list=el('div',undefined,'notification-list');
  for(const item of items){
    const reason=(item.reasons||[]).map(x=>notificationReasons[x]||x).join('、');
    const kind=item.type==='person_selection'?(item.selection_state==='pending'?'待选择员工':'人员选择已结束'):item.type==='recording_review'?(item.active?'录音待核对':'录音核对已结束'):item.type==='task_attention'?(item.event_kind==='current_attention'?'当前关注':'新进入关注'):messageTypeLabel(item.type);
    const time=item.occurred_at?`发生时间：${fmt(item.occurred_at)}`:`发现时间：${fmt(item.observed_at)}`;
    const card=noticeCard({id:item.id,title:item.task_title||'未命名任务',meta:[kind,reason,item.read?'已读':'未读'].filter(Boolean).join(' · '),
     time,read:item.read,pinned:!!item.pinned_at,selecting:attentionSelection.active,
     selected:attentionSelection.ids.has(item.id),disabled:locked,onOpen:()=>openNotificationTask(item),
     onSelect:id=>{if(attentionSelection.active)attentionSelection.toggle(id);else attentionSelection.enter(id);renderNotifications();},
     onPin:writable?id=>writeAttentionItems(item.pinned_at?'unpin':'pin',[id]):null,
     onDelete:writable?id=>writeAttentionItems('clear',[id]):null
    });
    card.querySelector('.notification-item').dataset.notificationId=item.id;
    list.append(card);
  }
  content.append(list);
  if(N.cursor){
   if(attentionFiltered())notificationMessage(content,'当前仅筛选已加载的站内提醒，可继续加载更多。','meta');
   content.append(button('加载更多提醒',loadMoreNotifications,'secondary notification-more'));
  }
}
function scheduleNotificationPoll(delay=15000){clearTimeout(N.timer);N.timer=null;if(personalMode&&!N.failures&&!N.bulkConflict&&!N.bulkRefreshConfirmed)return;if(!notificationAllowed()||N.paused||N.bulkConflict||N.bulkPending)return;const wait=Number.isFinite(delay)&&delay>0?Math.max(15000,Math.round(delay)):15000;N.timer=setTimeout(()=>{N.timer=null;refreshNotifications(false);},wait);}
async function refreshNotifications(force=false){if(!notificationAllowed()||N.paused||N.bulkConflict||N.bulkPending||N.bulkBusy||N.controller||N.reading){if(N.reading)scheduleNotificationPoll();return;}const generation=++N.generation,epoch=S.epoch,controller=new AbortController();N.controller=controller;N.loading=true;const priorMessage=N.message;N.message='';if(!N.loaded)renderNotifications();else $('notification-content').setAttribute('aria-busy','true');let changed=false;const timeout=setTimeout(()=>controller.abort(),5000);try{const suffix=!force&&N.loaded&&N.revision!==null?`?after_revision=${encodeURIComponent(N.revision)}&limit=20`:'?limit=20';const data=await api('/api/v1/leader/notifications'+suffix,undefined,{signal:controller.signal});if(generation!==N.generation||epoch!==S.epoch||!N.enabled)return;if(data.unchanged!==true){N.items=Array.isArray(data.items)?data.items:[];N.cursor=data.next_cursor||null;N.loaded=true;changed=true;}if(N.unread!==data.unread_count)changed=true;N.unread=Number.isInteger(data.unread_count)?data.unread_count:null;N.revision=Number.isInteger(data.revision)?data.revision:null;N.failures=0;N.message='';N.bulkRefreshConfirmed=false;}catch(e){if(generation!==N.generation||epoch!==S.epoch||!N.enabled)return;if(e.status===401){stopNotificationPolling(true);reset();return;}if(e.status===409&&e.code==='NOTIFICATION_SNAPSHOT_CHANGED'){N.items=[];N.unread=null;N.cursor=null;N.revision=null;N.loaded=false;N.message='提醒列表已变化，正在重新读取。';N.retryDelay=15000;return;}N.items=[];N.cursor=null;N.loaded=false;if(!N.bulkRefreshConfirmed){N.unread=null;N.revision=null;}N.failures++;N.message=N.bulkRefreshConfirmed?(N.failures>=3?'批量操作已确认，但提醒列表刷新连续失败，已暂停自动更新。请手动重试。':'批量操作已确认，但提醒列表刷新失败，请重试读取。'):N.failures>=3?'提醒读取连续失败，已暂停自动更新。请手动重试。':'提醒读取失败，稍后自动重试。';N.paused=N.failures>=3;const retrySeconds=Number(e.retryAfter);if(e.status===429&&Number.isFinite(retrySeconds)&&retrySeconds>0)N.retryDelay=Math.max(15000,retrySeconds*1000);}finally{clearTimeout(timeout);if(generation===N.generation){N.controller=null;N.loading=false;if(changed||N.message||priorMessage||!N.loaded)renderNotifications();else $('notification-content').setAttribute('aria-busy','false');const nextDelay=N.retryDelay;N.retryDelay=null;scheduleNotificationPoll(nextDelay);}}}
async function loadMoreNotifications(){if(!N.cursor||!notificationAllowed()||N.controller||N.reading||N.bulkBusy||N.bulkConflict)return;clearTimeout(N.timer);N.timer=null;const cursor=N.cursor,generation=++N.generation,epoch=S.epoch,controller=new AbortController();N.controller=controller;const timeout=setTimeout(()=>controller.abort(),5000);try{const data=await api('/api/v1/leader/notifications?cursor='+encodeURIComponent(cursor)+'&limit=20',undefined,{signal:controller.signal});if(generation!==N.generation||epoch!==S.epoch||!N.enabled)return;const seen=new Set(N.items.map(x=>x.id));N.items.push(...(Array.isArray(data.items)?data.items:[]).filter(x=>!seen.has(x.id)));N.cursor=data.next_cursor||null;N.unread=Number.isInteger(data.unread_count)?data.unread_count:N.unread;N.revision=Number.isInteger(data.revision)?data.revision:N.revision;N.message='';renderNotifications();}catch(e){if(generation!==N.generation||epoch!==S.epoch||!N.enabled)return;if(e.status===401){stopNotificationPolling(true);reset();return;}if(e.status===409&&e.code==='NOTIFICATION_SNAPSHOT_CHANGED'){N.items=[];N.unread=null;N.cursor=null;N.revision=null;N.loaded=false;N.message='提醒列表已更新，正在重读首页。';renderNotifications();N.retryDelay=15000;}else{N.items=[];N.unread=null;N.cursor=null;N.revision=null;N.loaded=false;N.message='更多提醒读取失败，请重新读取。';renderNotifications();}}finally{clearTimeout(timeout);if(generation===N.generation){N.controller=null;const nextDelay=N.retryDelay;N.retryDelay=null;scheduleNotificationPoll(nextDelay);}}}
async function runBulkNotification(action,retry=false){
  if(!['read_all','clear_all'].includes(action)||(!retry&&(attentionSelection.active||attentionFiltered()))||!N.enabled||!S.session||N.bulkBusy||N.reading||N.itemPending||N.itemStorageBlocked)return;
  let requestData;
  if(retry){
    if(!N.bulkPending||N.bulkPending.action!==action)return;
    const owner=S.session, pending=N.bulkPending;
    N.bulkBusy=true;renderNotifications();
    try{
      const snapshot=await api('/api/v1/leader/notifications?limit=20');
      if(owner!==S.session||N.bulkPending!==pending)return;
      N.message='已读取当前提醒，原操作仍待确认。';
      if(Array.isArray(snapshot.items))N.items=snapshot.items;
    }catch(error){if(owner===S.session)N.message=error.message;}
    finally{if(owner===S.session){N.bulkBusy=false;renderNotifications();}}
    return;
  }else{
    if(!N.loaded||N.bulkPending||N.bulkConflict||!Number.isInteger(N.revision)||!N.items.length)return;
    if(action==='read_all'&&!(N.unread>0))return;
    requestData={action,expected_revision:N.revision,idempotency_key:crypto.randomUUID()};
  }
  stopNotificationPolling();
  const epoch=S.epoch,token=++N.bulkToken,controller=new AbortController();
  const current=()=>epoch===S.epoch&&N.enabled&&token===N.bulkToken;
  N.bulkBusy=true;renderNotifications();
  const timeout=setTimeout(()=>controller.abort(),5000);
  let confirmed=false;
  try{
    const endpoint=action==='read_all'?'read-all':'clear-all';
    const data=await api('/api/v1/leader/notifications/'+endpoint,{idempotency_key:requestData.idempotency_key,expected_revision:requestData.expected_revision},{signal:controller.signal});
    if(!current())return;
    if(data.action!==action||data.scope!=='workbench_only'||!Number.isInteger(data.revision)||!Number.isInteger(data.unread_count))throw Error('批量操作响应无法核实');
    N.bulkPending=null;N.bulkConflict=false;
    N.items=[];N.unread=data.unread_count;N.cursor=null;N.revision=data.revision;N.loaded=false;N.bulkRefreshConfirmed=true;
    N.message='批量操作已确认，正在读取最新提醒。';confirmed=true;successToast(action==='read_all'?'提醒已标为已读。':'提醒已清除。');
  }catch(e){
    if(!current())return;
    if(e.status===401){stopNotificationPolling(true);reset();return;}
    if(e.status===409&&(e.code==='NOTIFICATION_SNAPSHOT_CHANGED'||e.code==='IDEMPOTENCY_CONFLICT')){
      N.bulkPending=null;N.bulkConflict=true;
    }else N.bulkPending=requestData;
  }finally{
    clearTimeout(timeout);
    if(current()){
      N.bulkBusy=false;renderNotifications();
      if(confirmed)refreshNotifications(true);
      else scheduleNotificationPoll();
    }
  }
}
async function openNotificationTask(item){
  const personNotice=item?.type==='person_selection';
  const recordingNotice=item?.type==='recording_review';
  if(!N.enabled||!S.session||N.reading||N.bulkBusy||N.bulkPending||N.bulkConflict||!item?.id||(personNotice?(!personSelectionAllowed()||!item.recording_id):recordingNotice?!item.recording_id:!item.task_id))return;
  const epoch=S.epoch,id=item.id,taskId=item.task_id,detailStart=detailGeneration,openToken=++N.openToken,intent=++detailIntent,previewAtStart=++S.previewEpoch;
  const sessionCurrent=()=>epoch===S.epoch&&N.enabled;
  const beforeDetail=()=>sessionCurrent()&&N.openToken===openToken&&detailIntent===intent&&S.previewEpoch===previewAtStart&&detailGeneration===detailStart;
  let phase='detail';
  $('detail-body').replaceChildren();if($('detail').open)$('detail').close();notice();
  try{
    if(personNotice)await openPersonSelection(item.recording_id,beforeDetail,intent);
    else if(recordingNotice)await openRecording({id:item.recording_id},beforeDetail,intent);
    else await openTask(taskId,beforeDetail,intent);
    if(!sessionCurrent()||N.openToken!==openToken||detailIntent!==intent||S.previewEpoch!==previewAtStart||detailGeneration!==detailStart+1||!$('detail').open)return;
    phase='read';
    if(item.read)return;
    stopNotificationPolling();
    let key=N.readKeys.get(id);if(!key){key=crypto.randomUUID();N.readKeys.set(id,key);}
    N.reading=true;const readToken=++N.readToken;
    const controller=new AbortController(),timeout=setTimeout(()=>controller.abort(),5000);
    try{
      const data=await api('/api/v1/leader/notifications/'+encodeURIComponent(id)+'/read',{idempotency_key:key},{signal:controller.signal});
      if(!sessionCurrent())return;
      N.readKeys.delete(id);
      N.items=N.items.map(x=>x.id===id?data.item:x);
      N.unread=Number.isInteger(data.unread_count)?data.unread_count:N.unread;
      N.revision=Number.isInteger(data.revision)?data.revision:N.revision;
    }finally{
      clearTimeout(timeout);
      if(N.readToken===readToken){
        N.reading=false;
        if(sessionCurrent()){renderNotifications();scheduleNotificationPoll();}
      }
    }
  }catch(e){
    if(!sessionCurrent())return;
    if(e.status===401){stopNotificationPolling(true);reset();return;}
    if(N.openToken!==openToken)return;
    const ownsDetail=N.openToken===openToken&&detailIntent===intent&&S.previewEpoch===previewAtStart&&(phase==='detail'?detailGeneration===detailStart:detailGeneration===detailStart+1);
    if(phase==='detail'&&!ownsDetail)return;
    if(e.status===404){
      if(ownsDetail){$('detail-body').replaceChildren();if($('detail').open)$('detail').close();}
      N.items=N.items.filter(entry=>entry.id!==id);
      N.message='提醒列表正在重新读取。';renderNotifications();
      await refreshNotifications(true);
      if(ownsDetail)notice(recordingNotice?'该录音已不可访问。':'该任务已不可访问，未标为已读。');
      return;
    }
    if(!ownsDetail)return;
    if(phase==='read'&&$('detail').open)notice('任务已打开，但提醒标读未完成。再次点击该提醒可重试。');
    else notice(e.message||'任务暂不可访问，未标为已读。');
  }
}
$('notification-toggle').onclick=()=>guard(async()=>{
 await setTab('record');
 if(N.enabled&&S.tab==='record')$('notification-panel').scrollIntoView({block:'start'});
});
$('notification-read-all').onclick=()=>runBulkNotification('read_all');
$('notification-clear-all').onclick=()=>runBulkNotification('clear_all');
function resumeNotifications(){if(notificationAllowed()&&!N.controller&&!N.paused&&!N.bulkConflict&&!N.bulkPending&&!N.bulkBusy)refreshNotifications(false);}
window.addEventListener('blur',()=>stopNotificationPolling());window.addEventListener('focus',resumeNotifications);
document.addEventListener('visibilitychange',()=>{if(document.hidden)stopNotificationPolling();else resumeNotifications();});
function configureNotifications(){stopNotificationPolling(true);const supported=S.session?.features?.internal_attention_notifications===true&&S.config?.features?.internal_attention_notifications===true&&S.config?.notifications?.enabled===true&&S.config?.notifications?.scope==='workbench_only';$('notification-toggle').hidden=!supported;if(!supported)return;N.enabled=true;restoreAttentionWrite();$('notification-panel').hidden=false;$('notification-panel').setAttribute('aria-hidden','false');renderNotifications();if(notificationAllowed())refreshNotifications(true);}
renderNotifications();
function reset(){closeAttachmentPreviews();leaderAttachments.clear();leaderAttachmentLimits=null;inboxSelection.reset();attentionSelection.reset();attentionNoticeFilter.type='';attentionNoticeFilter.query='';attentionType.apply('');attentionSearch.value='';leaderMessageFilter.type='';leaderMessageFilter.query='';live.pause();recordingDock.clear();recordingDrafts.clear();fallbackDrafts.clear();leaderInbox=null;liveDetail=null;inboxRevision=null;lastLiveView=null;$('task-messages-toggle').textContent='任务消息';animatedHomeVisit=-1;holdLoad=null;unresolvedSaves.clear();leaderPushStatus=null;leaderActorFlight=null;if(personalMode){loginRetryMode='login';renderLoginLoading(document,{message:'会话已结束，请重试登录。',canRetry:true});}recordingManagementState=createRecordingManagementState();employeesView?.destroy();employeesView=null;S.directoryRecipient=null;$('recipient-context').replaceChildren();$('recipient-context').hidden=true;$('employees-toggle').hidden=true;personSelectionAttempts.clear();stopNotificationPolling(true);cancelEdgeGesture();stopRecordingWatch();if($('sidebar').open)$('sidebar').close();document.body.classList.remove('nav-open');$('menu-toggle').setAttribute('aria-expanded','false');$('menu-toggle').hidden=true;document.body.classList.remove('signed-in');holdRecorder?.destroy();holdRecorder=null;searchReturnView=null;S.epoch++;S.previewEpoch++;S.session=null;S.config=null;syncLeaderSessionNavigation();pageData.invalidate();++querySequence;++pageLoadSequence;pageLoadState=null;for(const k of ['tasks','allTasks','inputs','requests','receipts','members'])S[k]=[];S.linkTasks=[];S.allTasksVerified=false;S.allTasksLoading=false;S.taskStatusFilter='';S.appliedFilters={status:'',department:'',deadline:''};S.searchLoading=false;S.searchError=false;S.audio=null;S.textSource=null;S.recording=null;S.recordings=[];S.history=[];recorder?.destroy();recorder=null;transcription?.destroy();transcription=null;$('workspace').hidden=true;$('login').hidden=false;$('detail').close();$('list').replaceChildren();$('transcript-form').reset();$('audio-status').textContent='尚未关联音频，可先保存文字指令';for(const id of ['search','status','department','deadline'])$(id).value='';$('saved-recordings').replaceChildren();resetTaskFilters();updateGreeting();setTab('tasks');}
const pageData=createPageData({api,identity:()=>S.session?`${S.epoch}:${S.session.organization.id}:${S.session.user.id}`:null,commit:(key,items)=>{if(key==='links')S.linkTasks=items.filter(t=>!t.kind||t.kind==='execution');else S[key]=items;if(key==='members'){const selected=$('department').value;$('department').replaceChildren(new Option('全部部门',''));[...new Set(items.map(x=>x.department).filter(Boolean))].sort().forEach(d=>$('department').add(new Option(d,d)));$('department').value=selected;}}});
let pageLoadSequence=0,pageLoadState=null;
async function loadConfig(){const epoch=S.epoch,session=S.session;const config=await api('/api/v1/leader/config');if(epoch!==S.epoch||session!==S.session)throw Error('账号已变化，请重新操作');S.config=config;syncLeaderSessionNavigation();if(config?.validation?.scope==='isolated_synthetic_directory')document.querySelector('.boundary').textContent=validationNotice(config);showDirectoryRecipient();const newWorkflow=config?.workflow?.instruction_update_enabled===true;$('transcription-root').hidden=newWorkflow;if(newWorkflow&&transcription){transcription.destroy();transcription=null;}}
async function ensurePageData(tab,current){const keys=pageKeys(tab).filter(key=>key!=='recordings'||!personalMode||S.session?.features?.recording===true);await pageData.ensure(keys,current);}
async function loadCurrentPage(tab=S.tab){if(!S.session||tab==='employees')return;const sequence=++pageLoadSequence,epoch=S.epoch,session=S.session;const active=()=>sequence===pageLoadSequence&&epoch===S.epoch&&session===S.session&&tab===S.tab;pageLoadState={tab,loading:true,error:false};render();try{await Promise.all([ensurePageData(tab),...(taskPage(tab)?[queryTasks()]:[])]);if(active()){pageLoadState=null;render();}}catch(error){if(active()){pageLoadState={tab,loading:false,error:true};render();throw error;}}}
async function load(){const epoch=S.epoch,session=S.session;pageData.invalidate();await ensurePageData(S.tab);if(epoch===S.epoch&&session===S.session)render();}
async function enter(flowCurrent=()=>true,onWorkspace=()=>{}){const attempt=++enterAttempt,isCurrent=()=>flowCurrent()&&attempt===enterAttempt;if(!isCurrent())return;const epoch=S.epoch;const session=await startupMeasure('session',()=>api(personalMode?'/api/v1/auth/session':'/session'));if(epoch!==S.epoch||!isCurrent())throw Error('账号已变化，请重新操作');if(session.user.role!=='leader')throw Error('此入口仅供领导使用，请切换领导账号');if(personalMode&&(session.mode!=='personal_pilot'||session.features?.manual_text!==true||session.features?.simulated_tasks!==true))throw Error('首期业务能力尚未启用');onWorkspace();S.session=session;syncLeaderSessionNavigation();if(personalMode){$('recorder-root').hidden=!recordingIntakeAllowed();$('saved-recordings').closest('section').hidden=session.features?.recording!==true;document.querySelector('.boundary').textContent=delegatedLeader()?'领导内测 · 仅显示自己创建的记录 · 下派对象以服务端授权为准':'仅本人钉钉内测 · 员工候选以授权目录核验为准 · 仅本人通知试点，其他员工不接收外部通知 · 录音与自动处理结果以服务端状态为准';}updateGreeting();if(!personalMode)$('login').hidden=true;$('workspace').hidden=false;$('menu-toggle').hidden=false;document.body.classList.add('signed-in');syncSidebar();leaderPushStatus=null;leaderActorFlight=null;if(personalMode&&!delegatedLeader()){leaderActorFlight=startupMeasure('actor_context',()=>api('/api/v1/leader/push/status')).then(value=>{const context=validPush(value,'leader');if(epoch===S.epoch&&session===S.session&&isCurrent()){leaderPushStatus=context;startupMark('actor_ready');}}).catch(()=>{if(epoch===S.epoch&&session===S.session&&isCurrent())leaderPushStatus=null;});}
 if(personalMode&&S.tab==='tasks'){await Promise.all([startupMeasure('business_config',loadConfig),startupMeasure('first_data',()=>loadCurrentPage())]);if(epoch!==S.epoch||session!==S.session||!isCurrent())throw Error('账号已变化，请重新操作');setTab(S.tab,false);}else{await startupMeasure('business_config',loadConfig);if(epoch!==S.epoch||session!==S.session||!isCurrent())throw Error('账号已变化，请重新操作');setTab(S.tab,false);await startupMeasure('first_data',()=>loadCurrentPage());}
 $('employees-toggle').hidden=!assignableEmployeesAllowed();if(epoch===S.epoch&&session===S.session&&isCurrent()){configureNotifications();if(!personalMode){document.body.classList.remove('auth-gated');playHomeChartEntrance();enableHoldRecorder();}}}
function needs(t){const a=[];if(t.attention?.length)return t.attention.map(x=>({overdue:'逾期',due_soon:'临期',blocked:'受阻'}[x]||x));if(t.status==='completed')return a;if(t.current_blockers?.state&&['active','set','blocked','legacy_unresolved'].includes(t.current_blockers.state))a.push('受阻');if(t.due_at){const remaining=new Date(t.due_at)-Date.now();if(remaining<0)a.push('逾期');else if(remaining<=172800000)a.push('临期');}if(t.status==='awaiting_acceptance')a.push('待验收');return a;}
function match(t){if(S.tab!=='search')return true;const q=$('search').value.trim().toLowerCase(),st=S.appliedFilters.status,dep=S.appliedFilters.department,dl=S.appliedFilters.deadline;const hay=[t.id,t.title,t.assignee?.name,t.assignee?.department].join(' ').toLowerCase();if(q&&!hay.includes(q)||st&&t.status!==st||dep&&t.assignee?.department!==dep)return false;const d=t.due_at?new Date(t.due_at)-Date.now():null;return !dl||(dl==='none'&&d===null)||(dl==='overdue'&&d!==null&&d<0&&t.status!=='completed')||(dl==='soon'&&d!==null&&d>=0&&d<=172800000&&t.status!=='completed');}
function filterCount(){return ['status','department','deadline'].filter(id=>S.appliedFilters[id]).length;}
function searchActive(){return !!$('search').value.trim()||filterCount()>0;}
function updateFilterToggle(){const count=filterCount();$('filter-toggle').setAttribute('data-count',count?String(count):'');$('filter-toggle').setAttribute('aria-label',count?`筛选，已应用 ${count} 项`:'筛选，未应用条件');$('clear-filters').hidden=!$('search').value.trim()&&!count;}
function copyAppliedToDraft(){for(const id of ['status','department','deadline'])$(id).value=S.appliedFilters[id];}
function cancelFilterPanel(){if($('filter-panel').open)$('filter-panel').close();$('filter-toggle').setAttribute('aria-expanded','false');copyAppliedToDraft();}
function resetTaskFilters(){for(const id of ['search','status','department','deadline'])$(id).value='';S.appliedFilters={status:'',department:'',deadline:''};cancelFilterPanel();updateFilterToggle();}
function invalidateSearch(){++querySequence;clearTimeout(queryTimer);S.tasks=[];S.searchLoading=false;S.searchError=false;render();}
function scheduleSearch(){
 if (searchActive() && S.tab !== 'search') {
  searchReturnView = {tab:S.tab, attentionFilter, statusFilter:S.taskStatusFilter};
  setTab('search', false);
 } else if (!searchActive() && S.tab === 'search' && searchReturnView) {
  const previous = searchReturnView;
  searchReturnView = null;
  S.taskStatusFilter = previous.statusFilter;
  setTab(previous.tab);
  attentionFilter = previous.attentionFilter;
  render();
  return;
 }
 ++querySequence;clearTimeout(queryTimer);S.tasks=[];S.searchError=false;if(!searchActive()){S.searchLoading=false;render();return;}S.searchLoading=true;render();queryTimer=setTimeout(()=>guard(queryTasks),250);}
function openSummary(name){resetTaskFilters();S.taskStatusFilter=name==='待验收'?'awaiting_acceptance':name==='已完成'?'completed':'';const target=({所有任务:'all',需要关注:'attention',待验收:'all',已完成:'all'})[name];setTab(target);if(name==='所有任务')document.querySelector('#list')?.scrollIntoView({block:'start',behavior:'auto'});}
let holdLoad = null;
function enableHoldRecorder(){
 if(!S.session||!mobileCaptureEnvironment()||holdRecorder||holdLoad||
    (personalMode&&S.session.features?.browser_recording!==true))return;
 const epoch=S.epoch,owner=S.session;
 const current=()=>epoch===S.epoch&&owner===S.session&&!document.body.classList.contains('auth-gated');
 const flight=import('./hold-recorder.js?v=recording-progress-20261105').then(({mountHoldRecorder})=>{
  if(!current())return;
  holdRecorder=mountHoldRecorder($('hold-root'),{draftScope:`${S.session.organization.id}:${S.session.user.id}`,localOnly:personalMode&&S.session.features?.audio_upload!==true,manualOnly:S.config?.workflow?.automatic_recording_dispatch_enabled!==true,preflightMode:personalMode?'real':new URLSearchParams(location.search).get('fixture_mic_preflight')==='1'?'synthetic':'unavailable',preflightRequest:!personalMode&&new URLSearchParams(location.search).get('fixture_mic_preflight')==='1'?()=>Promise.resolve({getTracks:()=>[{stop(){}}]}):undefined,getCaptureContext:()=>freezeRecipient(S.directoryRecipient,S.session,S.config),validationNotice:validationNotice(S.config),onAudio:uploadAudio,onLocalSaved:draft=>{if(current())recordingDock.begin(draft.draftId,draft.name,true);},onError:e=>notice(e.message)});
  holdRecorder.setBlockedReason(S.directoryRecipient&&!recipientAllowed(S.session,S.config)?recipientNotReady:'');
  document.body.classList.add('has-hold');
 }).catch(error=>{if(current())notice(error.message||'录音控件未能加载。');})
 .finally(()=>{if(holdLoad===flight)holdLoad=null;});
 holdLoad=flight;
}
// The normal home path stays synchronous. Only secondary destinations wait for their modules.
let tabIntent = 0;
const tabModules = {};
function setTab(tab,loadData=true){
 const intent=++tabIntent;
 if(tab==='employees'&&!assignableEmployeesAllowed())return;
 const loads=[];
 if(tab==='employees'&&!tabModules.mountAssignableEmployees){
  loads.push(Promise.all([
   import('./assignable-employees.js?v=delegated-leader-20261105'),
   import('./directory-service.js?v=delegated-leader-20261105')
  ]).then(modules=>Object.assign(tabModules,...modules)));
 }
 if(tab==='record'&&recordingIntakeAllowed()&&!tabModules.mountRecorder)
  loads.push(import('./recorder.js?v=desktop-synthetic-upload-20261105').then(module=>Object.assign(tabModules,module)));
 if(tab==='record'&&!personalMode&&S.config?.workflow?.instruction_update_enabled!==true&&!tabModules.mountTranscription)
  loads.push(import('./transcription.js').then(module=>Object.assign(tabModules,module)));
 if(!loads.length)return applyTab(tab,loadData);
 const epoch=S.epoch,owner=S.session;
 const current=()=>intent===tabIntent&&epoch===S.epoch&&owner===S.session;
 return guard(async()=>{
  await Promise.all(loads);
  if(current())return applyTab(tab,loadData);
 },undefined,current);
}
function applyTab(tab,loadData=true){if(tab==='employees'&&!assignableEmployeesAllowed())return;cancelEdgeGesture();const focusPageAfterNav=$('sidebar').open&&!window.matchMedia('(min-width:900px)').matches;closeSidebar(false);const changed=tab!==S.tab;if(changed){if(tab==='tasks')homeVisit++;attentionFilter='';++querySequence;++pageLoadSequence;pageLoadState=null;S.allTasksLoading=false;S.previewEpoch++;stopRecordingWatch();if(S.tab==='search'){resetTaskFilters();searchReturnView=null;}}if(S.tab==='record'&&tab!=='record'){recorder?.destroy();recorder=null;transcription?.destroy();transcription=null;}S.tab=tab;$('notification-panel').hidden=!N.enabled;recordInfo.sync(tab==='record');if(tab!=='employees')employeesView?.deactivate();$('employees-panel').hidden=tab!=='employees';document.querySelectorAll('[data-tab]').forEach(n=>{const active=n.dataset.tab===tab;n.classList.toggle('active',active);n.setAttribute('aria-current',active&&(tab!=='all'||!S.taskStatusFilter)?'page':'false');});$('record-panel').hidden=tab!=='record';$('overview').hidden=tab!=='tasks';$('all-status-summary').hidden=tab!=='all';$('filters').hidden=!S.session||tab==='messages';$('leader-messages').hidden=tab!=='messages';if(tab!=='messages')$('search-tools').hidden=tab!=='search';document.body.classList.toggle('search-active',tab==='search');document.querySelector('.view-heading').hidden=['tasks','search','all','employees','messages'].includes(tab);$('list').hidden=tab==='record'||tab==='employees'||tab==='messages';if(tab==='record'&&recordingIntakeAllowed()&&!recorder)recorder=tabModules.mountRecorder($('recorder-root'),{disableCapture:true,fileOnly:desktopSyntheticUploadAllowed(),manualOnly:personalMode&&S.config?.workflow?.automatic_recording_dispatch_enabled!==true,localOnly:personalMode&&S.session?.features?.audio_upload!==true,draftScope:`${S.session.organization.id}:${S.session.user.id}`,getCaptureContext:()=>freezeRecipient(S.directoryRecipient,S.session,S.config),validationNotice:validationNotice(S.config),onAudio:uploadAudio,onError:e=>notice(e.message||String(e))});if(tab==='record'&&!personalMode&&S.config?.workflow?.instruction_update_enabled!==true&&!transcription){transcription=tabModules.mountTranscription($('transcription-root'),{api,onInput:async input=>{const epoch=S.epoch,selection=S.selection,previewEpoch=S.previewEpoch;const valid=()=>epoch===S.epoch&&selection===S.selection&&previewEpoch===S.previewEpoch&&S.tab==='record';await load();await queryTasks();if(valid())await openInput(input.id,valid);},onError:e=>notice(e.message||String(e))});transcription.setRecording(S.recording);}$('recorder-root').hidden=!recordingIntakeAllowed();$('record-capture-description').textContent=mobileCaptureEnvironment()?'底部按住录音，松开结束；移入取消圈后松手取消，取消的录音不保存、不上传。':desktopSyntheticUploadAllowed()?'独立测试环境支持选择已有音频文件。':'电脑端可查看及管理已保存的录音。';if(changed)holdRecorder?.cancel();if(!document.body.classList.contains('auth-gated'))enableHoldRecorder();holdRecorder?.setBlockedReason(S.directoryRecipient&&!recipientAllowed(S.session,S.config)?recipientNotReady:'');document.body.classList.toggle('has-hold',!!holdRecorder);if(tab==='employees'){employeesView??=tabModules.mountAssignableEmployees($('employees-panel'),{service:tabModules.createDirectoryService(api,{flat:counterpartOnly()}),flat:counterpartOnly(),onSelect:preselectDirectoryRecipient,canSelectRecipient:canPreselectRecordingRecipient,onAuthError:()=>{if(S.session)reset();},onRecipientInvalid:invalidateDirectoryRecipient});employeesView.activate();}render();if(changed&&S.session)animateVisibleTab();if(focusPageAfterNav){const heading=tab==='search'?$('search'):tab==='employees'?$('employees-panel').querySelector('h2'):$('view-title');if(tab==='search')heading.removeAttribute('tabindex');else heading.tabIndex=-1;heading.focus({preventScroll:true});}if(changed&&tab==='search')window.scrollTo({top:0,behavior:'instant'});if(changed&&S.session&&tab!=='employees'&&loadData)return guard(()=>loadCurrentPage(tab));}
function renderStatusNavigation(){const extra=$('extra-statuses');extra.replaceChildren();const standard=new Set(['open','in_progress','awaiting_acceptance','completed']);const unknown=[...new Set(S.allTasks.map(t=>t.status).filter(x=>x&&!standard.has(x)))].sort();for(const status of unknown){const n=el('button',taskStatusLabel(status));n.type='button';n.dataset.statusNav=status;n.onclick=()=>selectTaskStatus(status);extra.append(n);}for(const n of document.querySelectorAll('[data-status-nav]')){const active=S.tab==='all'&&S.taskStatusFilter===n.dataset.statusNav;n.classList.toggle('active',active);n.setAttribute('aria-current',active?'page':'false');}}
function selectTaskStatus(status){S.taskStatusFilter=status;setTab('all');}
let attentionFilter = '';
const attentionCards = [
 ['受阻','blocked','!','orange'], ['逾期','overdue','◷','orange'],
 ['临期','due_soon','◷','blue'], ['待验收','awaiting_acceptance','▧','purple']
];
function hasAttention(task, key) {
 return key === 'awaiting_acceptance' ? task.status === key : task.attention?.includes(key);
}
function renderAttention(verified) {
 const panel = $('attention-summary');
 panel.hidden = S.tab !== 'attention';
 $('view-title').hidden = $('view-description').hidden = S.tab === 'attention';
 if (panel.hidden) return;
 panel.replaceChildren(...attentionCards.map(([label,key,symbol,color]) => {
  const card = button(label, () => {
   attentionFilter = attentionFilter === key ? '' : key;
   render();
  }, 'metric');
  const icon = el('span',symbol,'metric-icon metric-icon--'+color);
  icon.setAttribute('aria-hidden','true');
  const count = verified ? S.allTasks.filter(task => hasAttention(task,key)).length : '—';
  card.replaceChildren(icon,el('span',label),el('strong',count));
  card.setAttribute('aria-pressed', String(attentionFilter === key));
  card.setAttribute('aria-label', label + (verified ? '，'+count+'项' : '，数量未核实'));
  return card;
 }));
}
const overviewStatuses = [
 ['open','待处理','open'], ['in_progress','进行中','doing'],
 ['awaiting_acceptance','待验收','review'], ['completed','已完成','done']
];

function overviewPriority(task){
 if(task.status==='completed'||task.status==='cancelled'||task.status==='terminated')return 0;
 const reasons=needs(task);
 if(reasons.includes('受阻'))return 3;
 if(reasons.includes('逾期'))return 2;
 return task.status==='awaiting_acceptance'?1:0;
}

const shanghaiDay = new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'});
function dateKey(timestamp){
 const parts=Object.fromEntries(shanghaiDay.formatToParts(timestamp).map(part=>[part.type,part.value]));
 return parts.year+'-'+parts.month+'-'+parts.day;
}
function eventTime(value){
 return typeof value==='string'&&/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value)?Date.parse(value):NaN;
}
function taskTrend(tasks,now=Date.now()){
 const dates=Array.from({length:7},(_,index)=>dateKey(now-(6-index)*86400000));
 const days=new Map(dates.map(date=>[date,{date,created:0,completed:0}]));
 let createdKnown=true,completedKnown=true;
 for(const task of tasks){
  const created=eventTime(task.created_at);
  if(!Number.isFinite(created)||created>now)createdKnown=false;
  else {const bucket=days.get(dateKey(created));if(bucket)bucket.created++;}
  let completions=[];
  if(task.kind==='execution'&&Array.isArray(task.reviews))
   completions=task.reviews.filter(review=>review.decision==='accept').map(review=>eventTime(review.updated_at));
  else if(['report','confirmation'].includes(task.kind)&&task.reply)
   completions=[eventTime(task.reply.submitted_at)];
  if(!completions.length){
   if(task.status==='completed')completedKnown=false;
   continue;
  }
  if(!Number.isFinite(created)||completions.some(at=>!Number.isFinite(at)||at<created||at>now)){
   completedKnown=false;
   continue;
  }
  const bucket=days.get(dateKey(Math.min(...completions)));
  if(bucket)bucket.completed++;
 }
 return {days:[...days.values()],createdKnown,completedKnown};
}

function renderTaskTrend(tasks){
 const panel=el('section',undefined,'card home-trend');
 panel.append(el('h3','近 7 天新增与完成'));
 const {days,createdKnown,completedKnown}=taskTrend(tasks);
 const series=[['created','新增','trend-created',createdKnown],['completed','完成','trend-completed',completedKnown]];
 const legend=el('div',undefined,'trend-legend');
 for(const [,label,color,known] of series)legend.append(el('span',label+(known?'':' · 历史不足'),color));
 panel.append(legend);
 const knownSeries=series.filter(([, , ,known])=>known);
 if(!knownSeries.length){panel.append(el('p','暂无可核实的历史事件','meta'));return panel;}
 const svg=(tag,attrs,text)=>{
  const node=document.createElementNS('http://www.w3.org/2000/svg',tag);
  for(const [key,value] of Object.entries(attrs))node.setAttribute(key,String(value));
  if(text!==undefined)node.textContent=text;
  return node;
 };
 const max=Math.max(1,...knownSeries.flatMap(([key])=>days.map(day=>day[key])));
 const graph=svg('svg',{viewBox:'0 0 320 112','aria-hidden':'true',class:'home-trend-graph'});
 for(const [value,y] of [[max,12],[0,96]]){
  graph.append(svg('line',{x1:28,y1:y,x2:309,y2:y,class:'trend-grid'}));
  graph.append(svg('text',{x:24,y:y+4,'text-anchor':'end'},value));
 }
 for(const [index,day] of days.entries())graph.append(svg('text',{x:30+index*46,y:110,'text-anchor':'middle'},day.date.slice(5).replace('-','/')));
 for(const [key,,color] of knownSeries){
  const points=days.map((day,index)=>[30+index*46,96-day[key]*84/max]);
  graph.append(svg('polyline',{points:points.map(point=>point.join(',')).join(' '),class:color}));
  for(const [cx,cy] of points)graph.append(svg('circle',{cx,cy,r:2.6,class:color}));
 }
 panel.append(graph);
 const table=el('table',undefined,'trend-values');
 table.setAttribute('aria-label','近七天每日任务数量，北京时间');
 const header=el('tr');
 header.append(el('th','日期'));
 for(const day of days){const cell=el('th',day.date.slice(5).replace('-','/'));cell.scope='col';header.append(cell);}
 const thead=el('thead');thead.append(header);table.append(thead);
 const body=el('tbody');
 for(const [key,label,color,known] of series){
  const row=el('tr'),heading=el('th',label,color);
  heading.scope='row';row.append(heading);
  for(const day of days)row.append(el('td',known?day[key]:'—'));
  body.append(row);
 }
 table.append(body);panel.append(table);
 return panel;
}

let homeVisit=0,animatedHomeVisit=-1;
function playHomeChartEntrance(){
 if(S.tab!=='tasks'||animatedHomeVisit===homeVisit||document.body.classList.contains('auth-gated'))return;
 const panels=[...document.querySelectorAll('#list :is(.home-distribution,.home-trend)')];
 if(!panels.length)return;
 animatedHomeVisit=homeVisit;
 if(window.matchMedia('(prefers-reduced-motion:reduce)').matches)return;
 for(const panel of panels)panel.animate([{opacity:.55,transform:'translateY(4px)'},{opacity:1,transform:'translateY(0)'}],
  {duration:180,easing:'ease-out'});
}

function renderHomeOverview(root,tasks){
 const distribution=el('section',undefined,'card home-distribution');
 distribution.append(el('h3','任务状态分布'));
 const groups=new Map(overviewStatuses.map(([key,label,color])=>[key,{label,color,count:0}]));
 for(const task of tasks){
  const key=typeof task.status==='string'&&task.status?task.status:null;
  if(!groups.has(key))groups.set(key,{
   label:taskStatusLabel(key),color:'other',count:0
  });
  groups.get(key).count++;
 }
 const bar=el('div',undefined,'home-distribution-bar');
 const legend=el('div',undefined,'home-distribution-legend');
 const openStatus=key=>key?selectTaskStatus(key):openSummary('所有任务');
 for(const [key,{label,color,count}] of groups){
  const control=button(label+' '+count,()=>openStatus(key),'home-legend-button segment-'+color);
  control.setAttribute('aria-label',label+'，'+count+'项，查看任务');
  legend.append(control);
  if(count){
   const segment=button('',()=>openStatus(key),'home-segment segment-'+color);
   segment.style.flexGrow=String(count);
   segment.title=label+' '+count;
   segment.setAttribute('aria-label',label+'，'+count+'项，查看任务');
   segment.tabIndex=-1;
   bar.append(segment);
  }
 }
 if(tasks.length)distribution.append(bar);
 else distribution.append(el('p','暂无任务','meta'));
 distribution.append(legend);
 const priority=el('section',undefined,'home-priority');
 const head=el('div',undefined,'home-priority-heading');
 head.append(el('h3','优先处理'),button('查看全部任务',()=>openSummary('所有任务')));
 priority.append(head,el('p','先处理受阻，再处理逾期和待验收。','meta'));
 const dueTime=task=>Number.isFinite(Date.parse(task.due_at))?Date.parse(task.due_at):Infinity;
 const selected=tasks.map(task=>({task,rank:overviewPriority(task)}))
  .filter(item=>item.rank>0)
  .sort((a,b)=>b.rank-a.rank||dueTime(a.task)-dueTime(b.task)||a.task.id.localeCompare(b.task.id))
  .slice(0,3);
 if(selected.length)priority.append(...selected.map(({task})=>taskRow(task)));
 else priority.append(el('p','暂无优先处理任务','empty'));
 root.append(distribution,renderTaskTrend(tasks),priority);
 playHomeChartEntrance();
}

function render(){if(['employees','messages'].includes(S.tab)){ $('attention-summary').hidden=true;animateResult(S.tab,null);return; }renderStatusNavigation();renderRecordings();$('result-count').hidden=['record','attention','tasks'].includes(S.tab);$('view-title').textContent=S.tab==='all'&&S.taskStatusFilter?`${taskStatusLabel(S.taskStatusFilter)}任务`:({tasks:'任务总览',all:'所有任务',search:'搜索任务',attention:'需要关注',drafts:'指令草稿',history:'下派历史',record:personalMode?'录音与指令':'录音与转写'})[S.tab];$('view-description').textContent=S.tab==='record'?'录音保存后查看服务端处理状态；可在指令详情中核对或编辑。':S.tab==='history'?'保留每次确认与验收记录，可追溯原始指令。':S.tab==='drafts'?'这里只显示待核对的指令草稿。':S.tab==='attention'?'查看逾期、受阻、待验收任务及待核对草稿。':S.tab==='tasks'?'':S.tab==='all'?'仅显示当前账号有权查看的本地模拟任务与事项；按实际状态分类，点击任务查看完整详情。':'按姓名、任务名称或 ID 查找，点击详情查看进度和来源。';recordInfo.sync(S.tab==='record');const attentionCount=S.allTasks.filter(t=>attentionCards.some(([,key])=>hasAttention(t,key))).length;const verified=S.allTasksVerified&&!(pageLoadState?.tab===S.tab&&pageLoadState.loading);renderAttention(verified);const metrics=[['所有任务',verified?S.allTasks.length:'—'],['需要关注',verified?attentionCount:'—'],['待验收',verified?S.allTasks.filter(t=>t.status==='awaiting_acceptance').length:'—'],['已完成',verified?S.allTasks.filter(t=>t.status==='completed').length:'—']];$('overview').replaceChildren(...metrics.map(([name,num])=>{const n=el('button',undefined,'metric');n.type='button';n.setAttribute('aria-label',typeof num==='number'?`${name}，${num}项，查看`:`${name}，数量未核实，查看`);n.onclick=()=>openSummary(name);const symbol=({所有任务:['▤','blue'],需要关注:['!','orange'],待验收:['▧','purple'],已完成:['✓','green']})[name];const icon=el('span',symbol[0],'metric-icon metric-icon--'+symbol[1]);icon.setAttribute('aria-hidden','true');n.append(icon,el('span',name),el('strong',num));return n;}));const statusCards=[['open','待处理'],['in_progress','进行中'],['awaiting_acceptance','待验收'],['completed','已完成']];const statusRoot=$('all-status-summary'),statusTitle=$('all-status-title');statusRoot.replaceChildren(statusTitle,...statusCards.map(([status,label])=>{const count=verified?S.allTasks.filter(t=>t.status===status).length:'—';const card=el('button',undefined,'all-status-card');card.type='button';card.setAttribute('aria-pressed',String(S.tab==='all'&&S.taskStatusFilter===status));card.setAttribute('aria-label',typeof count==='number'?`${label}，${count}项，${S.taskStatusFilter===status?'显示全部任务':'只看该状态'}`:`${label}，数量未核实，${S.taskStatusFilter===status?'显示全部任务':'只看该状态'}`);card.append(el('span',label),el('strong',count));card.onclick=()=>{S.taskStatusFilter=S.taskStatusFilter===status?'':status;setTab('all');};return card;}));const root=$('list');root.replaceChildren();if(S.tab==='record')return;if(pageLoadState?.tab===S.tab){root.append(el('p',pageLoadState.loading?'正在读取当前页面…':'页面读取失败，请重试。'));if(pageLoadState.error)root.append(button('重新读取',()=>loadCurrentPage()));return;}if(S.tab==='history'){for(const r of S.history.filter(historyMatch)){const c=el('article',undefined,'card');c.append(el('h3',eventLabel(r.event)||r.content),el('p',`${fmt(r.created_at)}${approvalLabel(r)}`,'meta'),el('p',`资源 ID：${r.resource_id||r.task_id||r.request_id} · ${person(r.actor)}`,'meta'));const target=[...S.linkTasks,...S.requests].find(t=>t.id===(r.resource_id||r.task_id));if(target)c.append(el('p',target.title+' · '+person(target.assignee)),button('查看任务',()=>openTask(target.id)));const input=S.inputs.find(d=>d.id===r.resource_id);if(input){c.append(el('p',input.text?.slice(0,180),'prewrap'));for(const action of input.confirmed_actions||[])c.append(el('p',action.title+' → '+person(S.members.find(m=>m.id===action.assignee_id)),'meta'));c.append(button('查看下派指令',()=>openInput(input.id)));}root.append(c);}}else if(S.tab==='all'&&!S.allTasksVerified){const empty=el('div',undefined,'empty');empty.append(el('h3',S.allTasksLoading?'正在读取所有任务':'任务清单未完整'),el('p',S.allTasksLoading?'正在逐页核对当前账号可见的记录。':'请重新读取并核对完整清单。'));if(!S.allTasksLoading)empty.append(button('重新读取任务',()=>queryTasks()));root.append(empty);}else if(S.tab==='all'){const groups=S.taskStatusFilter?[[S.taskStatusFilter,taskStatusLabel(S.taskStatusFilter)]]:[['open','待处理'],['in_progress','进行中'],['awaiting_acceptance','待验收'],['completed','已完成']];const known=new Set(groups.map(([key])=>key));if(!S.taskStatusFilter)for(const key of [...new Set(S.allTasks.map(t=>t.status))].filter(key=>!known.has(key)).sort())groups.push([key,taskStatusLabel(key)]);for(const [key,label] of groups){const tasks=S.allTasks.filter(t=>t.status===key);if(!tasks.length&&key!=='awaiting_acceptance'&&!S.taskStatusFilter)continue;const group=el('section',undefined,'task-group');group.dataset.taskStatus=key;const heading=el('h3',undefined,'task-group-heading');heading.append(el('span',label),el('span',tasks.length,'badge'));const rows=el('div',undefined,'task-group-rows');if(tasks.length)rows.append(...tasks.map(taskRow));else rows.append(el('p',key==='awaiting_acceptance'?'暂无待验收任务':`暂无${label}任务`,'task-group-empty'));group.append(heading,rows);root.append(group);}}else if(S.tab==='drafts'){for(const d of S.inputs.filter(d=>d.state==='draft'&&inputMatch(d))){const c=el('article',undefined,'card');c.append(el('span',taskStatusLabel(d.state),'badge'),el('p',d.text?.slice(0,160),'prewrap'),el('p',`${fmt(d.created_at)} · ${d.actions?.length||0} 项指令`,'meta'),button('核对指令',()=>openInput(d.id)));root.append(c);}}else if(['tasks','attention'].includes(S.tab)&&!S.allTasksVerified){const empty=el('div',undefined,'empty');empty.append(el('h3',S.allTasksLoading?'正在读取任务':'任务清单未完整'),el('p',S.allTasksLoading?'正在逐页核对当前账号可见的记录。':'请重新读取并核对完整清单。'));if(!S.allTasksLoading)empty.append(button('重新读取任务',()=>queryTasks()));root.append(empty);}else if(S.tab==='tasks'){renderHomeOverview(root,S.allTasks);}else{for(const t of (S.tab==='search'?S.tasks:S.allTasks).filter(match).filter(t=>S.tab!=='attention'||(attentionFilter?hasAttention(t,attentionFilter):attentionCards.some(([,key])=>hasAttention(t,key))))){root.append(taskRow(t));}}if(S.tab==='tasks')animateResult('tasks',null);else if(!S.searchLoading)animateResult(JSON.stringify([S.tab,S.taskStatusFilter,attentionFilter,S.appliedFilters,$('search').value]),root);const resultCount=S.tab==='all'?(S.allTasksVerified?S.allTasks.filter(t=>!S.taskStatusFilter||t.status===S.taskStatusFilter).length:0):root.children.length;$('result-count').textContent=['tasks','all','attention'].includes(S.tab)&&!S.allTasksVerified?(S.allTasksLoading?'读取中':'未完整'):`${resultCount} 条结果`;updateFilterToggle();$('search-tools').hidden=S.tab!=='search'||!searchActive();$('search-result-count').hidden=!(S.tab==='search'&&searchActive()&&!S.searchLoading&&!S.searchError);$('search-result-count').textContent=$('search-result-count').hidden?'':`${resultCount} 条结果`;if(!resultCount&&root.children.length===0){const empty=el('div',undefined,'empty');const messages={tasks:['暂无任务','新任务会显示在任务总览中。'],all:['暂无任务','当前账号可见的任务会按状态显示在这里。'],attention:['暂无需要关注的事项','逾期、受阻、待验收任务和待核对草稿会显示在这里。'],drafts:['暂无待核对草稿','待核对的文字指令会显示在这里。'],history:['暂无历史记录','确认与验收记录会显示在这里。'],search:['没有符合条件的任务','试试其他关键词，或清除筛选查看全部任务。']};const [title,description]=S.tab==='search'&&!searchActive()?['请输入关键词或设置筛选','']:S.tab==='search'&&S.searchLoading?['正在搜索','请稍候。']:S.tab==='search'&&S.searchError?['搜索未完成','请重试。']:messages[S.tab]||messages.search;if(S.tab==='search'&&!searchActive()){empty.className='search-prompt';empty.append(el('p',title));}else empty.append(el('h3',title),el('p',description));root.append(empty);}}
function section(root,title){const n=el('section',undefined,'detail-section');n.append(el('h3',title));root.append(n);return n;}
function collapsedDetail(root,title){
 const details = el('details',undefined,'detail-section task-trace');
 details.append(el('summary',title));
 root.append(details);
 return details;
}
function showDetail(title,recordingToken=null){liveDetail=null;detailDirty=false;delete $('detail-body').dataset.liveConflict;detailGeneration++;if(recordingToken===null)stopRecordingWatch();holdRecorder?.cancel();notice();$('detail-title').textContent=title;$('detail-body').replaceChildren();if(!$('detail').open)$('detail').showModal();return $('detail-body');}
const leaderAttachments=createAttachmentDrafts();
let leaderAttachmentLimits=null;
function attachmentApi(owner=S.session){
 return attachmentTransport({role:'leader',fetcher:request,current:()=>!!owner&&owner===S.session,onUnauthorized:reset,
  csrf:()=>decodeURIComponent(document.cookie.split('; ').find(value=>value.startsWith('__Host-a1_personal_csrf='))?.slice('__Host-a1_personal_csrf='.length)||'')});
}
function getLeaderAttachmentLimits(){
 if(!personalMode||!S.session)return null;
 return leaderAttachmentLimits??=attachmentApi().capabilities().catch(()=>null);
}
async function openTask(id,isCurrent=inputContext(),reservedIntent=null,snapshot=null){
 const intent=reservedIntent??++detailIntent;
 const [t,{mountTaskMessageActions},{mountReview},attachmentLimits]=await Promise.all([
  snapshot||api('/api/v1/leader/tasks/'+encodeURIComponent(id)),
  import('./task-messages.js?v=attachment-heic-20261105'),
  import('./review-attempts.js?v=attachment-heic-20261105'),getLeaderAttachmentLimits()
 ]);if(t.id!==id||!Number.isSafeInteger(t.version))throw Error('任务响应与链接目标不一致。');if(intent!==detailIntent||!isCurrent())return;const root=showDetail(t.title);liveDetail={kind:'task',id,snapshot:t};const stateLabel = taskStatusLabel(t.status);
root.append(el('span', stateLabel, 'detail-task-status status-'+(Object.hasOwn(statusText,t.status)?t.status:'other')),
 el('p',person(t.assignee)+' · 更新 '+fmt(t.updated_at),'meta'),taskProgress(t.progress_percent,t.title,'detail-progress'));
const attachmentSummary=el('div');attachmentSummary.id='task-attachment-summary';renderAttachmentSummary(attachmentSummary,t.attachments);root.append(attachmentSummary);
const attachmentOptions=purpose=>{
 if(!attachmentLimits)return null;
 const key=purpose+':'+t.id,transport=attachmentApi();
 return {limits:attachmentLimits,draft:leaderAttachments.get(key),upload:(file,id)=>transport.upload(t.id,file,id),
  remove:id=>transport.remove(t.id,id),clear:()=>leaderAttachments.clear(key)};
};
const actionScope = leaderActionScope();
const actionOwner = S.session;
const actionGeneration = detailGeneration;
const actionsCurrent = () => isCurrent() && S.session === actionOwner &&
 detailGeneration === actionGeneration && $('detail').open;
const actionHost = el('div');
root.append(actionHost);
const mountActions = () => {
 if(actionsCurrent())mountTaskMessageActions({root:actionHost,task:t,api,
  scope:leaderActionScope(), isCurrent:actionsCurrent,toast:successToast,attachments:attachmentOptions('instruction')});
};
if(!actionScope && leaderActorFlight)leaderActorFlight.then(mountActions);
else mountActions();
const progress=section(root,'进度与成果');
function historyPercent(value) {
 const color = Number.isInteger(value) ? progressColor(value) : null;
 const label = el('strong', color ? value+'%' : '未记录');
 if (color) label.style.color = color;
 return label;
}
const history = t.progress || [];
for (let index = history.length - 1; index >= 0; index--) {
 const p = history[index];
 const n = el('div',undefined,'timeline');
 const heading = el('small');
 heading.append(el('strong',fmt(p.updated_at)), ' · ',
  historyPercent(history[index-1]?.progress_percent), ' → ', historyPercent(p.progress_percent));
 n.append(heading,el('p',p.content));if(p.artifact)n.append(el('p','成果：'+p.artifact));if(p.blockers)n.append(el('p','阻塞：'+p.blockers));renderAttachments(n,attachmentsForEvent(t.attachments,p));progress.append(n);}if(!(t.progress||[]).length)progress.append(el('p','暂无进度汇报'));if(t.reply){const reply=section(root,'员工回复');reply.append(el('p',t.reply.content,'prewrap'),el('p',t.reply.result||t.reply.confirmation_outcome||''));}const reviews=section(root,'领导验收记录');for(const r of t.reviews||[]){const entry=el('div');entry.append(el('p',`${fmt(r.updated_at||r.reviewed_at||r.at)} · ${r.decision==='accept'?'通过':'退回'} · ${r.reason}`));renderAttachments(entry,attachmentsForEvent(t.attachments,r));reviews.append(entry);}const reviewEpoch=S.epoch,reviewOwner=S.session,reviewGeneration=detailGeneration;const reviewCurrent=()=>reviewEpoch===S.epoch&&reviewOwner===S.session&&reviewGeneration===detailGeneration&&$('detail').open&&isCurrent();const reviewRoot=el('div');reviews.append(reviewRoot);const showReview=()=>{if(reviewCurrent())mountReview({root:reviewRoot,task:t,api,isCurrent:reviewCurrent,scope:leaderActionScope(),storage:localStorage,attachments:attachmentOptions('review'),onConfirmed:()=>{if(reviewEpoch===S.epoch&&reviewOwner===S.session)successToast('验收已提交。');},onReload:async()=>{if(!reviewCurrent())return;await load();if(!reviewCurrent())return;await queryTasks();if(reviewCurrent())await openTask(t.id,()=>reviewEpoch===S.epoch&&reviewOwner===S.session);}});};if(!leaderPushStatus&&leaderActorFlight){reviewRoot.append(el('p','验收操作范围加载中，请稍候。'));leaderActorFlight.then(()=>{if(reviewCurrent()){reviewRoot.replaceChildren();showReview();}});}else showReview();const source=collapsedDetail(root,'来源追溯');if(t.source?.audio_url){const player=el('audio');player.controls=true;player.preload='metadata';player.src=t.source.audio_url;source.append(player,el('p','整段音频可拖动定位；尚无可靠逐句时间对齐，不生成虚构片段。','meta'));}const audit=collapsedDetail(root,'操作轨迹');if(t.timeline?.length){for(const x of t.timeline)audit.append(el('p',`${fmt(x.created_at)} · ${eventLabel(x.event)} · ${person(x.actor)}`,'meta'));}else audit.append(el('p','暂无操作轨迹'));source.append(el('p',transcriptLabel(t.source||{}),'meta'));source.append(el('p',`原始指令 ${t.input_id||'未提供'} · ${t.confirmation_method==='human'?'人工批准':t.confirmation_method||'方式未知'}`,'meta'));if(t.input_id)source.append(button('查看原始转写与任务拆分',()=>openInput(t.input_id)));}
function field(root,label,type='text',value=''){const l=el('label',label),n=el(['textarea','select'].includes(type)?type:'input');if(!['textarea','select'].includes(type))n.type=type;n.value=value||'';l.append(n);root.append(l);return n;}
function inputContext(){const epoch=S.epoch,selection=S.selection,previewEpoch=S.previewEpoch;return ()=>epoch===S.epoch&&selection===S.selection&&previewEpoch===S.previewEpoch;}
function inputCategoryField(root,value,index){
 const select=field(root,'事项类型','select');
 const categories={execution:'执行任务',report:'请求汇报',confirmation:'请求确认',query:'查询进度'};
 select.add(new Option('请选择事项类型',''));
 for(const [key,label] of Object.entries(categories))select.add(new Option(label,key));
 select.value=Object.hasOwn(categories,value)?value:'';
 select.required=true;
 const hint=el('p','请选择事项类型。','notification-error');
 hint.id='input-category-error-'+index;
 hint.hidden=true;
 hint.setAttribute('role','alert');
 select.setAttribute('aria-describedby',hint.id);
 select.addEventListener('invalid',()=>{
  select.setAttribute('aria-invalid','true');
  hint.hidden=false;
 });
 select.addEventListener('change',()=>{
  if(!select.value)return;
  select.removeAttribute('aria-invalid');
  hint.hidden=true;
 });
 root.append(hint);
 return select;
}
async function openInput(id,isCurrent=inputContext(),snapshot=null){const intent=++detailIntent;const [d]=await Promise.all([snapshot||api('/inputs/'+encodeURIComponent(id)),ensurePageData('input')]);if(intent!==detailIntent||!isCurrent())return;const root=showDetail('核对原始指令');liveDetail={kind:'input',id,snapshot:d};root.append(el('p',d.text,'prewrap'),el('p',`来源 ${d.source_id} · ${transcriptLabel(d)} · 任务拆分为本地规则解析，仍需人工核对`,'meta'));const f=el('form'),editors=[];
const directory=S.config?.directory;
const staleDirectory=d.state==='draft'&&directory?.state==='fresh'&&
 (d.directory_binding?.roster_revision!==directory.roster_revision||
  d.directory_binding?.authorization_revision!==directory.authorization_revision);
if(staleDirectory){
 root.append(el('p','员工目录已更新。请先按最新目录重新核对人员，再确认下派。','meta'));
 root.append(button('按新目录重审',async b=>{
  const reviewed=await save('/inputs/'+d.id+'/review-directory',{version:d.version},b);
  if(isCurrent())await openInput(d.id,isCurrent,reviewed);
 }));
}
for(const original of d.actions||[]){const confirmed=d.confirmed_actions?.find(x=>x.action_id===original.action_id);const a={...original,...(confirmed||{})};const c=el('div',undefined,'action-edit');c.append(el('p',(a.person_resolution?.basis||[]).join('；'),'meta'));const title=field(c,'任务标题','text',a.title);title.required=true;const category=inputCategoryField(c,a.category,editors.length);const assignee=field(c,'负责人（核对姓名与部门）','select');assignee.add(new Option('请选择人员',''));for(const m of S.members)assignee.add(new Option(person(m),m.id));assignee.value=a.assignee_id||a.person_resolution?.selected_id||'';const due=field(c,'截止时间（北京时间）','datetime-local',localTime(a.due_at));const noDueLabel=el('label',undefined,'check'),noDue=el('input');noDue.type='checkbox';noDue.checked=!!a.no_due;due.disabled=noDue.checked;noDueLabel.append(noDue,document.createTextNode('明确不设截止时间'));c.append(noDueLabel);noDue.onchange=()=>{due.disabled=noDue.checked;if(noDue.checked)due.value='';};const linked=field(c,'关联已有任务（汇报 / 确认 / 查询）','select');linked.add(new Option('不关联',''));for(const t of S.linkTasks)linked.add(new Option(`${t.title} · ${person(t.assignee)} · ${t.id}`,t.id));linked.value=a.linked_task_id||'';c.append(el('p',(a.issues||[]).join('；'),'meta'));if(d.state!=='draft')for(const n of c.querySelectorAll('input,select'))n.disabled=true;editors.push({a,title,category,assignee,due,noDue,linked});f.append(c);}if(d.state==='draft'){const consent=el('label',undefined,'check'),checkbox=el('input');checkbox.type='checkbox';checkbox.required=true;consent.append(checkbox,document.createTextNode('已逐项核对原文、人员、部门与期限，仅确认本地模拟下派'));const b=el('button','确认本地下派');b.disabled=staleDirectory;f.append(consent,b);f.onsubmit=e=>{e.preventDefault();guard(async()=>{const actions=editors.map(x=>({action_id:x.a.action_id,category:x.category.value,title:x.title.value,assignee_id:x.assignee.value||null,due_at:x.due.value?x.due.value+':00+08:00':null,no_due:x.noDue.checked,linked_task_id:x.linked.value||null,notify:false}));const confirmation=await save('/inputs/'+d.id+'/confirm',{version:d.version,manual_text_usable:true,actions},f);await load();await queryTasks();await openInput(d.id,isCurrent);if(isCurrent()&&confirmation?.state==='confirmed')successToast('工作台事项已确认。');},b);};}else f.append(el('p','此指令已处理，历史记录保留。'));root.append(f);const recording=S.recordings.find(r=>r.input_id===d.id);if(recording?.audio_url){const src=section(root,'关联录音');const player=el('audio');player.controls=true;player.src=recording.audio_url;src.append(player,el('p',transcriptLabel(d)+'；没有可靠时间对齐，展示完整音频。','meta'));}}
$('transcript-form').onsubmit=e=>{e.preventDefault();const f=e.currentTarget;const valid=inputContext(),selection=S.selection,recordingId=S.recording?.id,text=$('transcript').value;guard(async()=>{let d;if(recordingId){const current=await api('/api/v1/leader/recordings/'+recordingId);if(selection!==S.selection)throw Error('录音选择已变化，请重新核对转写');const result=await save('/api/v1/leader/recordings/'+current.id+'/transcript',{version:current.version,text},f);fallbackDrafts.delete(recordingId);if(selection!==S.selection)throw Error('原录音的草稿已保存，请到指令草稿查看');S.recording=result.recording;d=result.input;}else{if(S.audio)throw Error('音频上传尚未成功，请先重试保存录音，或明确切换为纯文字指令');S.textSource??=crypto.randomUUID();d=await save('/inputs',{text,entered_at:new Date().toISOString(),source_type:'manual_text',source_id:S.textSource,transcript_status:'provided',transcript_completeness:'unknown'},f);}if(selection!==S.selection)throw Error('原指令已保存，请到指令草稿查看');if(!recordingId){fallbackDrafts.delete(null);S.textSource=null;$('transcript-form').reset();}await load();await queryTasks();if(valid())await openInput(d.id,valid);else notice('原指令已保存，请到指令草稿查看');},f.querySelector('button'));};
let statusMenuToken=0;
function setStatusMenu(expand){const menu=$('all-submenu'),toggle=$('all-menu-toggle'),token=++statusMenuToken;const current=menu.getBoundingClientRect().height;menu.style.height=current+'px';menu.style.opacity=getComputedStyle(menu).opacity;toggle.setAttribute('aria-expanded',String(expand));toggle.setAttribute('aria-label',expand?'收起任务状态':'展开任务状态');menu.setAttribute('aria-hidden',String(!expand));menu.inert=!expand;if(!expand&&menu.contains(document.activeElement))toggle.focus();if(reduceMotion.matches){menu.style.height=expand?'auto':'0px';menu.style.opacity=expand?'1':'0';return;}void menu.offsetHeight;requestAnimationFrame(()=>{if(token!==statusMenuToken)return;menu.style.height=expand?menu.scrollHeight+'px':'0px';menu.style.opacity=expand?'1':'0';});}
$('all-submenu').addEventListener('transitionend',e=>{if(e.propertyName==='height'&&$('all-menu-toggle').getAttribute('aria-expanded')==='true')$('all-submenu').style.height='auto';});
$('clear-filters').onclick=()=>{resetTaskFilters();scheduleSearch();};
$('filter-toggle').onclick=()=>{copyAppliedToDraft();$('filter-panel').showModal();$('filter-toggle').setAttribute('aria-expanded','true');};
$('filter-reset').onclick=()=>{for(const id of ['status','department','deadline'])$(id).value='';};
$('filter-cancel').onclick=cancelFilterPanel;
$('filter-apply').onclick=()=>{S.appliedFilters=Object.fromEntries(['status','department','deadline'].map(id=>[id,$(id).value]));$('filter-panel').close();$('filter-toggle').setAttribute('aria-expanded','false');scheduleSearch();};
$('filter-panel').addEventListener('cancel',()=>{copyAppliedToDraft();$('filter-toggle').setAttribute('aria-expanded','false');});
$('filter-panel').addEventListener('click',e=>{if(e.target===$('filter-panel'))cancelFilterPanel();});
let pullStartY=null,pullDistance=0,pullStartSession=null,pullStartKey='',pullTouchId=null,pullRefreshLocked=false,pullMessageTimer=null,pullConsumedAt=0;
function pullFeedback(message=''){const n=$('pull-feedback');n.hidden=!message;n.textContent=message;}
function pullContextKey(){return JSON.stringify([S.tab,S.epoch,$('search').value.trim(),S.appliedFilters]);}
function pullContextValid(){return S.tab==='search'&&!!S.session&&!$('filter-panel').open&&!$('detail').open&&!$('sidebar').open&&!pullRefreshLocked&&$('list').scrollTop<=0;}
async function refreshCurrentSearch(){if(pullRefreshLocked||S.tab!=='search'||!S.session){pullFeedback();return;}clearTimeout(pullMessageTimer);if(!searchActive()){invalidateSearch();pullFeedback('请输入关键词或设置筛选');pullMessageTimer=setTimeout(()=>pullFeedback(),1800);return;}clearTimeout(queryTimer);const criteria=()=>JSON.stringify([S.tab,$('search').value.trim(),S.appliedFilters]),started=criteria(),session=S.session,epoch=S.epoch;const current=()=>S.session===session&&S.epoch===epoch&&criteria()===started;pullRefreshLocked=true;$('refresh').disabled=true;pullFeedback('正在刷新当前搜索…');try{await queryTasks();pullFeedback(current()?'已刷新当前搜索':'');}catch(e){if(current()){pullFeedback('刷新失败，请重试');notice(e.message||'刷新失败，请重试');}}finally{pullRefreshLocked=false;$('refresh').disabled=false;if(current())pullMessageTimer=setTimeout(()=>pullFeedback(),2200);else pullFeedback();}}
function canPullSearch(e){return pullContextValid()&&e.touches?.length===1;}
$('list').addEventListener('touchstart',e=>{const valid=canPullSearch(e),touch=valid?e.touches[0]:null;pullStartY=touch?touch.clientY:null;pullDistance=0;pullStartSession=valid?S.session:null;pullStartKey=valid?pullContextKey():'';pullTouchId=touch?.identifier??null;pullFeedback();},{passive:true});
$('list').addEventListener('touchmove',e=>{if(pullStartY===null)return;if(!canPullSearch(e)||S.session!==pullStartSession||pullContextKey()!==pullStartKey||pullTouchId!==null&&e.touches[0].identifier!==pullTouchId){pullStartY=null;pullFeedback();return;}const delta=e.touches[0].clientY-pullStartY;if(delta<=0){pullDistance=0;pullFeedback();return;}pullDistance=Math.min(delta,120);if(pullDistance>=10){e.preventDefault();pullFeedback(pullDistance>=72?'松开刷新当前搜索':'继续下拉刷新');}},{passive:false});
$('list').addEventListener('touchend',e=>{const sameTouch=pullTouchId===null||!e.changedTouches?.length||[...e.changedTouches].some(t=>t.identifier===pullTouchId);const trigger=pullStartY!==null&&pullDistance>=72&&sameTouch&&pullContextValid()&&S.session===pullStartSession&&pullContextKey()===pullStartKey;const touched=pullDistance>=10;pullStartY=null;pullDistance=0;pullStartSession=null;pullStartKey='';pullTouchId=null;if(touched)pullConsumedAt=Date.now();if(trigger)refreshCurrentSearch();else pullFeedback();},{passive:true});
$('list').addEventListener('touchcancel',()=>{pullStartY=null;pullDistance=0;pullStartSession=null;pullStartKey='';pullTouchId=null;pullFeedback();},{passive:true});
$('list').addEventListener('click',e=>{if(Date.now()-pullConsumedAt<500){e.preventDefault();e.stopPropagation();}},{capture:true});
$('close-detail').onclick=()=>{S.previewEpoch++;stopRecordingWatch();$('detail').close();};$('detail').addEventListener('cancel',()=>{S.previewEpoch++;stopRecordingWatch();});document.querySelectorAll('[data-tab]').forEach(n=>n.onclick=()=>{if(n.dataset.tab==='all')S.taskStatusFilter='';setTab(n.dataset.tab);});for(const n of document.querySelectorAll('[data-status-nav]'))n.onclick=()=>selectTaskStatus(n.dataset.statusNav);$('all-menu-toggle').onclick=()=>setStatusMenu($('all-menu-toggle').getAttribute('aria-expanded')!=='true');$('search').addEventListener('input',scheduleSearch);$('refresh').onclick=refreshCurrentSearch;$('logout').onclick=()=>personalMode?logoutPersonal():guard(async()=>{await api('/api/v1/trial/auth/logout',{});reset();await loadDemoOptions();},$('logout'));
async function loadDemoOptions(){if(personalMode)return;renderLoginLoading(document,{message:'本地合成页面演练，请选择演示账号。',canRetry:true});$('demo-logins').replaceChildren();try{const data=await api('/api/v1/trial/auth/demo-options');for(const o of (data.options||[]).filter(o=>o.role==='leader'))$('demo-logins').append(button([o.name,o.department,'领导 · 本地演示'].filter(Boolean).join(' · '),async()=>{await api('/api/v1/trial/auth/demo-login',{option_id:o.option_id});await enter();}));}catch{}}


let queryTimer,querySequence=0;
async function queryTasks({background=false,unfiltered=S.tab!=='search',current=()=>true}={}){
 if(!S.session)return;
 const epoch=S.epoch,session=S.session;const sequence=++querySequence;
 const active=()=>current()&&sequence===querySequence&&epoch===S.epoch&&session===S.session;
 if(!unfiltered&&!searchActive()){S.tasks=[];S.searchLoading=false;S.searchError=false;if(!background)render();return;}
 if(!background&&unfiltered){S.allTasksVerified=false;S.allTasksLoading=true;render();}
 else if(!background){S.searchLoading=true;S.searchError=false;S.tasks=[];render();}
 const q=new URLSearchParams({q:unfiltered?'':$('search').value.trim(),status:unfiltered?'all':S.appliedFilters.status||'all',department:unfiltered?'':S.appliedFilters.department,page_size:'100',kind:'all'});
 const due=unfiltered?'':S.appliedFilters.deadline;
 if(due==='overdue')q.set('attention','overdue');
 if(due==='soon')q.set('attention','due_soon');
 let page=1,all=[],total=null;
 const seen=new Set();
 try{
  while(true){
   q.set('page',String(page));
   const result=await api('/api/v1/leader/tasks?'+q);
   if(!active())return false;
   if(!Number.isSafeInteger(result.total)||result.total<0||!Array.isArray(result.items)||result.page!==page||result.page_size!==100||total!==null&&result.total!==total)throw Error('任务分页结果不一致，请刷新重试');
   total=result.total;
   for(const item of result.items){if(!item?.id||seen.has(item.id))throw Error('任务分页结果重复，请刷新重试');seen.add(item.id);all.push(item);}
   if(all.length>total||all.length<total&&result.items.length===0)throw Error('任务分页结果未完整，请刷新重试');
   if(all.length===total)break;
   page++;
  }
  if(!active())return false;
  if(!unfiltered||S.tab!=='search')S.tasks=all;
  if(unfiltered){S.allTasks=all;S.allTasksVerified=true;S.allTasksLoading=false;}else{S.searchLoading=false;S.searchError=false;}
  if(!background)render();
 }catch(e){
  if(background)throw e;
  if(sequence===querySequence&&epoch===S.epoch&&session===S.session){if(unfiltered){S.allTasksVerified=false;S.allTasksLoading=false;}else{S.searchLoading=false;S.searchError=true;S.tasks=[];}render();throw e;}
 }
}

async function uploadAudio(audio){
 if(!personalMode)return saveAudio(audio);
 if(!S.session)throw Error('会话已结束，录音仍保留在本机草稿');
 const owner=S.session,epoch=S.epoch;
 recordingDock.begin(audio.draftId,audio.name||'录音');
 try{return await saveAudio(audio);}
 catch(error){if(owner===S.session&&epoch===S.epoch)recordingDock.waiting(audio.draftId);throw error;}
}
async function saveAudio(audio){const desktopUpload=!mobileCaptureEnvironment();if(desktopUpload&&!desktopSyntheticUploadAllowed())throw Error('当前电脑入口未开放合成音频上传');if((audio.recipient_selection||S.directoryRecipient)&&!recipientAllowed(S.session,S.config))throw Error(recipientNotReady);if(personalMode&&S.session?.features?.audio_upload!==true)throw Error('当前未开放服务器音频保存，本机草稿仍保留');const epoch=S.epoch;const check=()=>{if(epoch!==S.epoch||!S.session)throw Error('账号已变化，录音仍留在原账号本机草稿');};selectRecording(null);S.audio=audio;const max=S.config?.recording?.max_bytes||20971520;if(audio.blob.size>max)throw Error('录音超过20MiB，请缩短录音后重试；本地草稿仍保留');const mime=(audio.mimeType||audio.blob.type||'').split(';')[0];const name=audio.name||'recording.webm';const holder=audio;const storageKey='a1-leader-recording:'+S.session.user.id+':'+audio.draftId+(fixtureMode?':'+performance.timeOrigin:'');let memo;try{memo=JSON.parse(localStorage.getItem(storageKey)||'null');}catch{}if(!memo){const createKey=crypto.randomUUID();memo={createKey,uploadKey:crypto.randomUUID(),createBody:{idempotency_key:createKey,title:name.slice(0,200),filename:name.slice(0,200),mime_type:mime,duration_ms:audio.durationMs?Math.round(audio.durationMs):null,...(audio.recipient_selection?{recipient_selection:structuredClone(audio.recipient_selection)}:{})}};localStorage.setItem(storageKey,JSON.stringify(memo));}if(!memo.id&&!memo.createBody){if(audio.recipient_selection)throw Error('旧草稿保存请求尚未确认，不能追加接收人；请先核对原录音');memo.createBody={idempotency_key:memo.createKey,title:name.slice(0,200),filename:name.slice(0,200),mime_type:mime,duration_ms:audio.durationMs?Math.round(audio.durationMs):null};localStorage.setItem(storageKey,JSON.stringify(memo));}let recording;if(memo.id)recording=await api('/api/v1/leader/recordings/'+memo.id);else{recording=await api('/api/v1/leader/recordings',memo.createBody);memo.id=recording.id;localStorage.setItem(storageKey,JSON.stringify(memo));}check();if(personalMode)recordingDock.bind(audio.draftId,recording.id);if(!recording.sha256){const csrf=decodeURIComponent(document.cookie.split('; ').find(x=>x.startsWith((personalMode?'__Host-a1_personal_csrf':'a1_trial_csrf')+'='))?.split('=').slice(1).join('=')||'');let response;try{response=await request('/api/v1/leader/recordings/'+recording.id+'/audio',{method:'PUT',credentials:'same-origin',headers:{'Content-Type':mime,'X-CSRF-Token':csrf,'X-A1-Idempotency-Key':memo.uploadKey,'X-A1-Version':String(recording.version),...(desktopUpload?{'X-A1-Synthetic-Audio':'1'}:{})},body:audio.blob});}catch(e){const latest=await api('/api/v1/leader/recordings/'+recording.id);if(!latest.sha256)throw Error('上传结果未确认，草稿已保留，请点击重试');recording=latest;}if(response){const data=await response.json();if(response.status===401&&epoch===S.epoch&&S.session)reset();if(!response.ok)throw Error('音频保存失败：'+(data.error?.code||response.status)+'；本地草稿已保留');recording=data;}}check();if(personalMode){recordingDock.update(recording);leaderMutation++;live.wake(true);}selectRecording(recording);S.recordings=personalMode&&S.session?.features?.recording!==true?[]:(await api('/api/v1/leader/recordings')).items||[];$('audio-status').textContent=`录音已保存：${recording.filename} · 请在已保存的录音中查看处理状态。`;renderRecordings();}

function eventLabel(event){return ({employee_task_acknowledged:'员工接收任务',draft_created:'生成指令草稿',input_confirmed:'人工确认下派',task_progress:'员工更新进度',task_reviewed:'领导验收',task_review:'领导验收',request_replied:'员工回复',recording_draft_created:'创建录音草稿',recording_created:'创建录音草稿',recording_audio_saved:'保存录音',recording_transcript_saved:'保存人工转写',recording_manual_transcript_provided:'保存人工转写',test_auto_confirm:'测试策略自动批准',source_policy_auto_confirm:'来源策略自动批准'})[event]||event;}

function stopRecordingWatch(){recordingViewToken++;if(recordingPollTimer)clearTimeout(recordingPollTimer);recordingPollTimer=null;}
function workflowText(workflow){
 const state=workflow?.state;
 if(state==='awaiting_audio')return '等待音频保存';
 if(state==='processing')return ({queued:'等待自动处理',transcribing:'正在转写录音',extracting:'正在解析指令',applying:'正在写入工作台'})[workflow.phase]||'正在自动处理录音';
 if(state==='blocked')return workflow.code==='ASR_NOT_CONFIGURED'?'自动处理未开启；请在详情中人工核对指令，按可用操作下派或更新原任务':'自动处理受阻：'+(workflow.code||'原因待核实');
 if(state==='succeeded'&&workflow.evidence_kind==='local_asr_with_live_text_model'&&workflow.model_execution==='live_deepseek_transcript'&&workflow.model_evidence_kind==='live_model_transcript')return '本条录音的本地语音识别与文本模型处理已完成';
 if(state==='succeeded')return workflow.evidence_kind==='owner_selection'?'本人已选择员工，工作台结果已保存':workflow.evidence_kind==='owner_text'?'本人文字指令已保存并更新': ['manual','manual_text'].includes(workflow.evidence_kind)?'人工指令已保存并处理':workflow.evidence_kind==='synthetic_fixture'?'合成自动处理已完成':workflow.evidence_kind==='local_asr_with_approved_model_replay'?'本地语音识别与已批准结果回放已处理':workflow.evidence_kind==='legacy_workbench_assignment'?'已有工作台任务':'自动处理已完成';
 if(state==='needs_attention'){
  const part=/^MULTI_ACTION_(\d+)_(.+)$/.exec(workflow.code||'');
  if(part){
   const reason={DEADLINE_UNRESOLVED:'期限需要核对',DEADLINE_IN_PAST:'截止时间已过',DUE_CONFLICT:'期限相互冲突',PERSON_SELECTION_REQUIRED:'负责人有歧义',PERSON_RESOLUTION_REQUIRED:'负责人待核对',PERSON_RECIPIENT_CONFLICT:'负责人与已选员工冲突',DELEGATE_RECIPIENT_NOT_ALLOWED:'的负责人超出试点授权范围',DUPLICATE:'与同批另一项重复'}[part[2]]||'指令内容待核对';
   return `第 ${part[1]} 项${reason}，本批任务尚未下派`;
  }
  if(workflow.code==='DELEGATE_RECIPIENT_NOT_ALLOWED')return '负责人超出试点授权范围，未下派。';
  if(workflow.code==='DELEGATE_MANUAL_CONFIRMATION_REQUIRED')return '本地转写已完成，请核对指令和接收人后确认下派。';
  if(workflow.code==='MULTI_ACTION_REVIEW_REQUIRED')return '多项指令需要核对，本批任务尚未下派';
  const reason={DEADLINE_UNRESOLVED:'期限需要核对',DEADLINE_IN_PAST:'截止时间已过，请核对期限',DUE_CONFLICT:'原话中的期限相互冲突，请核对',RECORDING_SCHEDULE_UNSUPPORTED:'本录音包含开始时间、定时或周期要求，请核对指令',MODEL_ATTENTION_REQUIRED:'指令内容需要核对',PERSON_RESOLUTION_REQUIRED:'负责人需要核对',NON_DIRECT_OR_UNCERTAIN_ACTION:'请核对原话是否要求下派'}[workflow.code];
  return reason||'自动处理需要核对：'+(workflow.code||'请查看详情');
 }
 if(state==='failed')return '自动处理失败：'+(workflow.code||'原因待核实');
 if(state==='unknown')return '自动处理结果未知；请稍后手动刷新';
 return '自动处理状态待服务端核实';
}
function dispatchText(recording){
 const dispatch=recording.dispatch,instruction=recording.instruction;
 if(!dispatch||dispatch.scope!=='workbench_only'||!['dispatched','updated'].includes(dispatch.state)||!Array.isArray(dispatch.resource_ids)||!dispatch.resource_ids.length||!dispatch.resource_ids.every(id=>typeof id==='string'&&id))return null;
 if(instruction){const resources=(instruction.resources||[]).filter(x=>['task','task_request'].includes(x.resource_kind)&&typeof x.resource_id==='string');if(!dispatch.resource_ids.every(id=>resources.some(x=>x.resource_id===id)))return null;}
 return dispatch.state==='updated'?'原工作台任务已更新':'已下派到当前工作台';
}
function updateRecordingSummary(detail){
 const index=S.recordings.findIndex(r=>r.id===detail.id);
 if(index>=0)S.recordings[index]={...S.recordings[index],...detail};
 else S.recordings.unshift(detail);
 renderRecordings();
}
function renderRecordingDetail(detail,token){
 if(token!==recordingViewToken)return;
 const detailEpoch=S.epoch,detailSession=S.session;
 const root=showDetail('核对指令',token);liveDetail={kind:'recording',id:detail.id,snapshot:detail};
 root.append(el('h3',detail.title||detail.filename||'录音'));
 root.append(el('p',recipientSummary(detail.recipient_selection),'meta'));if(detail.capture_owner_confirmation_required===true)root.append(el('p','此历史浏览器录音尚未确认处理；当前微应用已撤下电脑配对入口，原录音及审计仍保留。','badge'));if(detail.deleted===true)root.append(el('p','此录音已删除，可在录音管理中恢复；已下派任务和审计保留。','badge'));
 if(detail.validation_scope==='isolated_synthetic_directory')root.append(el('p','测试录音与任务 · 独立合成环境 · 不通知员工','badge'));
 root.append(el('p',`创建时间：${fmt(detail.created_at)} · ID：${detail.id}`,'meta'));
 if(detail.audio_url){const player=el('audio');player.controls=true;player.preload='metadata';player.src=detail.audio_url;root.append(player);}
 const workflow=section(root,'自动处理状态');
 if(personSelectionAllowed()&&detail.workflow?.person_selection?.state==='pending')workflow.append(button('选择员工（尚未下派）',()=>openPersonSelection(detail.id)));
 const state=el('p',workflowText(detail.workflow));state.id='recording-workflow-status';workflow.append(state);
 const pendingInput=detail.instruction;
 if(detail.deleted!==true&&pendingInput?.state==='draft'&&typeof pendingInput.input_id==='string'&&pendingInput.input_id){
  workflow.append(button('核对并确认下派',()=>openInput(pendingInput.input_id)));
 }
 if(detail.workflow?.evidence_kind==='synthetic_fixture')workflow.append(el('p','合成转写演练，非真实识别。','meta'));if(detail.workflow?.model_execution==='approved_synthetic_replay'||detail.workflow?.model_evidence_kind==='approved_result_replay'||detail.workflow?.evidence_kind==='local_asr_with_approved_model_replay')workflow.append(el('p','模型结果来自已批准回放；本次没有发起新的模型请求。','meta'));
 if(detail.workflow?.state==='processing')workflow.append(el('p','页面只读取服务端状态；不会重传或重复下派。','meta'));
 if(detail.transcript&&typeof detail.transcript.text==='string'){
  const original=section(root,'原始转写');
  const evidence=detail.transcript.evidence_kind==='synthetic_fixture'?'合成转写演练，非真实识别':detail.transcript.evidence_kind==='local_asr'?'本地语音识别':detail.transcript.evidence_kind==='provider'?'服务端自动转写':'转写来源待核实';
  original.append(el('p',evidence+' · '+(detail.transcript.completeness==='full'?'完整性由服务端标记为完整':'完整性未核实'),'meta'));
  original.append(el('p',detail.transcript.text,'prewrap'));
 }
 const dispatch=dispatchText(detail);
 const dispatchSection=section(root,'工作台任务');
 dispatchSection.append(el('p',dispatch||'尚无可核实的工作台下派记录。',dispatch?'badge':'meta'));
 for(const item of detail.instruction?.query_receipts||[]){
  const snapshot=item.result?.result;
  if(snapshot)dispatchSection.append(el('p',`查询回执 · ${item.result.content} · ${taskStatusLabel(snapshot.status)} · ${snapshot.progress_percent}%`,'meta'));
 }
 for(const resource of detail.instruction?.resources||[]){
  const kind={task:'任务',task_request:'事项',query_receipt:'查询回执'}[resource.resource_kind]||'其他记录';
  dispatchSection.append(el('p',`${kind} · ${resource.title||resource.resource_id} · ID：${resource.resource_id} · ${taskStatusLabel(resource.status)} · ${person(resource.assignee)}`,'meta'));
 }
 const instruction=section(root,'当前指令');
 if(detail.instruction?.history?.length)instruction.append(el('p',`保留 ${detail.instruction.history.length} 条历史更改；原录音与首次转写不会被覆盖。`,'meta'));
 const form=el('form'),label=el('label','指令正文'),input=el('textarea');input.value=recordingDrafts.get(detail.id)??recordingText(detail);
 input.addEventListener('input',()=>recordingDrafts.set(detail.id,input.value));input.maxLength=10000;input.required=true;input.rows=6;label.append(input);form.append(label);
 const enabled=S.config?.workflow?.instruction_update_enabled===true;
 const resources=(detail.instruction?.resources||[]).filter(x=>['task','task_request'].includes(x.resource_kind));
 const versionsValid=Number.isSafeInteger(detail.version)&&(!detail.instruction||Number.isSafeInteger(detail.instruction.version))&&resources.every(x=>typeof x.resource_id==='string'&&Number.isSafeInteger(x.version))&&new Set(resources.map(x=>x.resource_id)).size===resources.length;
 const audioSaved=typeof detail.sha256==='string'&&/^[a-f0-9]{64}$/i.test(detail.sha256);
 const canEdit=detail.deleted!==true&&detail.capture_owner_confirmation_required!==true&&enabled&&versionsValid&&audioSaved&&detail.workflow?.state!=='processing'&&(!S.directoryRecipient||recipientAllowed(S.session,S.config));let formStale=false;input.disabled=!canEdit;
 const submit=el('button',detail.instruction?'保存并更新原工作台任务':'保存并生成工作台任务');submit.disabled=!canEdit;form.append(submit);
 let explicitRecipient=null;
 if(S.directoryRecipient&&!recipientAllowed(S.session,S.config))form.append(el('p',recipientNotReady,'meta'));
 if(S.directoryRecipient&&recipientAllowed(S.session,S.config)&&!resources.length){const selected=S.directoryRecipient;const choice=el('input');choice.type='checkbox';const caption=el('label','明确将当前预选用于此录音：'+directoryRecipientLabel(selected.employee));caption.prepend(choice);form.append(caption);choice.onchange=()=>{explicitRecipient=choice.checked?recipientRequest(selected):null;};}
 else if(resources.length){
  const binding=detail.recipient_selection,selected=S.directoryRecipient;
  const needsRefresh=['stale','unavailable'].includes(binding?.state);
  const sameRecipient=typeof binding?.employee_id==='string'&&!!binding.employee_id&&selected?.employee?.id===binding.employee_id&&resources.every(resource=>resource.assignee?.id===binding.employee_id);
  if(needsRefresh&&sameRecipient&&recipientAllowed(S.session,S.config)){const choice=el('input');choice.type='checkbox';const caption=el('label','刷新此接收人的名单版本：'+directoryRecipientLabel(selected.employee));caption.prepend(choice);form.append(caption);choice.onchange=()=>{explicitRecipient=choice.checked?recipientRequest(selected):null;};}
  else form.append(el('p',needsRefresh?'接收人名单版本已失效，请从员工页选择原人员重新核验；已有任务不支持更改负责人。':'保存将沿用此录音原有接收人；已有任务不支持更改负责人。','meta'));
 }
 if(!enabled)form.append(el('p','当前服务端未开放指令更新。','meta'));
 else if(!versionsValid)form.append(el('p','记录版本不完整，无法安全保存；请刷新详情。','meta'));
 else if(!audioSaved)form.append(el('p','音频尚未保存到服务端；请先检查本机草稿或完成音频保存。','meta'));
 else if(detail.workflow?.state==='processing')form.append(el('p','自动处理进行中，请等待终态再编辑。','meta'));
 form.onsubmit=e=>{e.preventDefault();if(!canEdit||formStale||detailEpoch!==S.epoch||detailSession!==S.session||token!==recordingViewToken)return;const accountEpoch=S.epoch;const active=()=>accountEpoch===S.epoch&&token===recordingViewToken;guard(async()=>{
  const text=input.value.trim();if(!text)throw Error('请填写指令正文');
  const resource_versions=Object.fromEntries(resources.map(x=>[x.resource_id,x.version]));
  let result;
  try{result=await save('/api/v1/leader/recordings/'+encodeURIComponent(detail.id)+'/instruction',{version:detail.version,input_version:detail.instruction?.version??null,resource_versions,text,...(explicitRecipient?{recipient_selection:explicitRecipient}:{})},form);}
  catch(error){const labels={PERSON_RECIPIENT_CONFLICT:'正文中的员工与预选接收人冲突，请核对指令后明确选择；原任务未修改。',DIRECTORY_VERSION_CHANGED:'员工名单或授权版本已变化，请重新选择员工后核对保存。',DIRECTORY_EMPLOYEE_UNAVAILABLE:'接收人已不可用，请重新选择员工。',PERSON_SELECTION_REQUIRED:'员工无法唯一确认，请从提醒或录音详情核对。',VERSION_CONFLICT:'记录版本冲突，正文已保留。请刷新详情、核对原任务后再保存。',IDEMPOTENCY_CONFLICT:'保存请求与先前请求冲突，正文已保留。请刷新详情后核对。',RESOURCE_NOT_EDITABLE:'原任务当前状态不允许编辑，正文已保留。',ACTION_SET_CHANGE_UNSUPPORTED:'动作数量、类别或负责人变化超出本轮支持范围，原任务未修改。',ASSIGNEE_CHANGE_UNSUPPORTED:'负责人变化超出本轮支持范围，原任务未修改。',UPDATE_MAPPING_AMBIGUOUS:'无法唯一对应原任务，原任务未修改。',PERSON_RESOLUTION_REQUIRED:'人员或部门无法唯一确认，原任务未修改。',DEADLINE_UNRESOLVED:'截止时间无法确认，原任务未修改。',AUDIO_NOT_SAVED:'音频尚未保存到服务端，正文已保留。',RESOURCE_VERSION_REQUIRED:'资源版本不完整，正文已保留，请刷新详情。',BINDING_INTEGRITY_ERROR:'录音与原任务关联无法核实，原任务未修改。',INSTRUCTION_PARSE_UNRESOLVED:'指令无法可靠解析，原任务未修改。'};if(labels[error.code]){const handled=Error(labels[error.code]);handled.code=error.code;throw handled;}throw error;}
  if(accountEpoch!==S.epoch)return;
  const updated={...result.recording,instruction:result.instruction};
  recordingDrafts.delete(detail.id);recordingDock.update(updated);
  updateRecordingSummary(updated);if(active())renderRecordingDetail(updated,token);
  if(active()){if(dispatchText(updated)&&result.simulation===true&&result.external_notifications_sent===false)successToast(result.operation==='updated'?'工作台任务已更新。':'工作台任务已创建。');
  else notice('指令已保存；工作台任务状态仍需核实。');}
  try{await load();await queryTasks();}catch{if(active())notice('指令保存已确认，但列表刷新未完成；请稍后手动刷新。');}
 },submit,active);};
 instruction.append(form);
 const refresh=el('button','刷新详情状态','secondary');refresh.type='button';
 refresh.onclick=()=>{
  formStale=true;submit.disabled=true;
  const accountEpoch=S.epoch;stopRecordingWatch();const refreshToken=recordingViewToken;
  const active=()=>accountEpoch===S.epoch&&refreshToken===recordingViewToken&&$('detail').open;
  guard(async()=>{
   let latest;try{latest=await api('/api/v1/leader/recordings/'+encodeURIComponent(detail.id));}
   catch(error){if(active())throw Error('刷新失败，正文已保留，请重新刷新后再保存。');return;}
   if(!active())return;
   updateRecordingSummary(latest);renderRecordingDetail(latest,refreshToken);
   notice('已刷新详情；原编辑正文仍保留，请核对后保存。');
   if(latest.workflow?.state==='processing'&&latest.workflow?.terminal!==true)scheduleRecordingPoll(latest.id,refreshToken,1,Date.now());
  },refresh,active);
 };instruction.append(refresh);
}
function scheduleRecordingPoll(id,token,count,started){
 if(token!==recordingViewToken)return;
 const budget=S.config?.workflow?.polling_budget||{};
 const interval=Math.max(1500,Number(budget.interval_ms)||1500);
 const maxReads=Math.min(120,Math.max(1,Number(budget.max_reads)||120));
 const maxSeconds=Math.min(180,Math.max(1,Number(budget.max_seconds)||180));
 if(count>=maxReads||Date.now()-started>=maxSeconds*1000){const state=$('recording-workflow-status');if(state)state.textContent='处理中，自动刷新已暂停。';return;}
 recordingPollTimer=setTimeout(async()=>{
  if(token!==recordingViewToken||!S.session||!$('detail').open)return;
  if(count>=maxReads||Date.now()-started>=maxSeconds*1000){const state=$('recording-workflow-status');if(state)state.textContent='处理中，自动刷新已暂停。';recordingPollTimer=null;return;}
  recordingPollTimer=null;
  try{
   const detail=await api('/api/v1/leader/recordings/'+encodeURIComponent(id));
   if(token!==recordingViewToken)return;
   updateRecordingSummary(detail);
   if(detail.workflow?.terminal===true||detail.workflow?.state!=='processing'){renderRecordingDetail(detail,token);return;}
   const state=$('recording-workflow-status');if(state)state.textContent=workflowText(detail.workflow);
   scheduleRecordingPoll(id,token,count+1,started);
  }catch(error){if(token===recordingViewToken){const state=$('recording-workflow-status');if(state)state.textContent='状态读取失败；请稍后手动刷新。';}}
 },interval);
}
async function openRecording(r,isCurrent=()=>true,reservedIntent=null){
 const intent=reservedIntent??++detailIntent;stopRecordingWatch();const token=recordingViewToken;
 const detail=await api('/api/v1/leader/recordings/'+encodeURIComponent(r.id));
 if(intent!==detailIntent||token!==recordingViewToken||!S.session||!isCurrent())return;
 if(detail.id!==r.id)throw Error('录音响应与链接目标不一致。');
 recordingDock.update(detail);updateRecordingSummary(detail);renderRecordingDetail(detail,token);
 if(!personalMode&&detail.workflow?.state==='processing'&&detail.workflow?.terminal!==true)scheduleRecordingPoll(detail.id,token,1,Date.now());
}
function renderRecordings(){
 if(personalMode&&S.session?.features?.recording!==true)return;
 const root=$('saved-recordings');root.replaceChildren();if(pageLoadState?.tab==='record'&&S.tab==='record'){root.append(el('p',pageLoadState.loading?'正在读取已保存的录音…':'录音列表读取失败，请重试。'));if(pageLoadState.error)root.append(button('重新读取',()=>loadCurrentPage()));return;}
 if(recordingManagementAllowed(S.session,S.config)){const epoch=S.epoch,session=S.session,state=recordingManagementState;const current=()=>epoch===S.epoch&&session===S.session&&state===recordingManagementState;renderRecordingManagement({root,items:S.recordings,state,api,isCurrent:current,onConfirmed:successToast,onOpen:r=>guard(()=>openRecording(r)),readRecordings:async visibility=>{const result=await api('/api/v1/leader/recordings?visibility='+encodeURIComponent(visibility));return result.items;},onRefreshed:(fresh,visibility)=>{if(!current())return;if(Array.isArray(fresh)&&state.visibility===visibility){if(visibility==='deleted')state.deletedItems=fresh;else S.recordings=fresh;pageData.invalidate();}if(S.tab==='record')renderRecordings();},onChanged:async()=>{const [active,deleted]=await Promise.all([api('/api/v1/leader/recordings'),...(state.visibility==='deleted'?[api('/api/v1/leader/recordings?visibility=deleted')]:[])]);if(!current())return;S.recordings=active.items||[];if(deleted)state.deletedItems=deleted.items||[];pageData.invalidate();if(S.recording&&!S.recordings.some(r=>r.id===S.recording.id)){selectRecording(null);S.audio=null;}if(S.tab==='record')renderRecordings();}});return;}
 for(const r of S.recordings){
  const row=el('button',undefined,'recording-row');row.type='button';
  const dispatched=dispatchText(r),stateText=dispatched||workflowText(r.workflow);
  const rowAction='核对指令';row.setAttribute('aria-label',`${r.title||r.filename}，${stateText}，${rowAction}`);
  const title=el('span',(r.validation_scope==='isolated_synthetic_directory'?'测试 · ':'')+(r.title||r.filename),'recording-row-title');
  const timeInfo=recordingListTime(r),time=el('time',timeInfo.text,'recording-row-time');time.title=timeInfo.full;if(timeInfo.dateTime)time.dateTime=timeInfo.dateTime;
  const compactState=r.workflow?.state==='processing'?'处理中':dispatched?'已派':['blocked','needs_attention'].includes(r.workflow?.state)?'待核对':'已保存';const state=el('span',compactState,'recording-row-state');
  const action=el('span','查看','recording-row-action');
  row.append(title,time,state,action);row.onclick=()=>guard(()=>openRecording(r),row);root.append(row);
 }
 if(!S.recordings.length)root.append(el('p','尚未保存录音'));
 root.append(button('切换为纯文字指令',()=>{selectRecording(null);S.audio=null;S.textSource=crypto.randomUUID();$('audio-status').textContent='纯文字指令 · 不关联音频';$('manual-fallback').open=true;}));
}

const fallbackDrafts=new Map();
$('transcript').addEventListener('input',()=>fallbackDrafts.set(S.recording?.id??null,$('transcript').value));
function prefillFallback(recording){
 if(recording.id!==S.recording?.id||fallbackDrafts.has(recording.id)||$('transcript').value)return;
 $('transcript').value=recordingText(recording);
}
function selectRecording(recording){stopRecordingWatch();S.selection++;S.recording=recording;transcription?.setRecording(recording);$('transcript-form').reset();$('transcript').value=fallbackDrafts.get(recording?.id??null)??'';if(recording)prefillFallback(recording);$('audio-status').textContent=recording?'当前关联：'+recording.filename:'尚未关联音频，可先保存文字指令';}

function approvalLabel(record){const fallback={input_confirmed:'human',test_auto_confirm:'test_auto_confirm',source_policy_auto_confirm:'source_policy_auto_confirm'};if(!Object.hasOwn(fallback,record.event))return '';const method=record.details?.confirmation_method??record.confirmation_method??fallback[record.event];const label={human:'人工批准',test_auto_confirm:'测试策略自动批准',source_policy_auto_confirm:'来源策略自动批准'}[method];return label?' · '+label:' · 批准方式待核实';}

function transcriptLabel(source){const origin=source.transcript_origin;const label=origin==='synthetic_fixture'?'合成转写演练，非真实识别':origin==='local_asr_model'?'本地语音识别':origin==='provider'?'服务端自动转写结果':origin==='manual'||(!origin&&source.source_type==='manual_text')?'人工转写':'转写来源待核实';const provider={dws_minutes:'钉钉听记',synthetic_fixture:'本地合成演练',not_configured:'服务未配置'}[source.transcription_provider];return label+(provider?' · '+provider:'')+(source.provider_pagination_complete===true?' · 分页文本已完整读取':'')+' · '+(source.provider_completeness_verified===true?'服务端已核实识别完整性':'识别完整性未核实');}

function inputMatch(d){const q=$('search').value.trim().toLowerCase();return !q||[d.id,d.source_id,d.text,...(d.confirmed_actions||[]).map(a=>a.title)].join(' ').toLowerCase().includes(q);}
function historyMatch(r){const q=$('search').value.trim().toLowerCase();const id=r.resource_id||r.task_id||r.request_id;const task=[...S.linkTasks,...S.requests].find(t=>t.id===id);const input=S.inputs.find(d=>d.id===id);return !q||[id,eventLabel(r.event),person(r.actor),task?.title,person(task?.assignee),input?.text].join(' ').toLowerCase().includes(q);}

function setupPersonalPage(){
 document.title='领导工作台 · 本人内测';updateGreeting();
 document.body.classList.add('personal-mode');$('login-form').hidden=true;$('demo-logins').replaceChildren();
 document.querySelector('.boundary').textContent='仅本人钉钉内测 · 员工候选以授权目录核验为准 · 仅本人通知试点，其他员工不接收外部通知 · 录音保存和自动处理状态以服务端核验为准';
 
 const b=button('重试',loginPersonal);b.id='personal-login';b.disabled=true;$('demo-logins').append(b);
 document.querySelector('[data-tab="record"]').textContent='录音与指令';
 $('manual-fallback').open=true;$('manual-fallback').querySelector('summary').textContent='人工文字指令';
 $('manual-fallback').querySelector('h2').textContent='填写并核对指令';
 $('manual-fallback').querySelector('p').textContent='文字以人工录入保存，员工候选以授权目录核验为准；核对后生成工作台任务；仅本人通知试点，其他员工不接收外部通知。';
 $('audio-status').textContent='可直接填写文字，或选择已保存录音后人工核对文字。';$('transcript-consent').nextSibling.textContent='我已核对文字，允许生成工作台草稿';
}
let loginStorage;try{loginStorage=window.sessionStorage;}catch{}
let loginRetryMode='login',logoutFlight=null;
let leaderMutation=0,guardedCount=0,leaderInbox=null,liveDetail=null,detailDirty=false,inboxRevision=null,lastLiveView=null;
$('detail-body').addEventListener('submit',event=>{
 if($('detail-body').dataset.liveConflict){event.preventDefault();event.stopImmediatePropagation();}
},true);
for(const event of ['input','change','submit'])$('detail-body').addEventListener(event,()=>{detailDirty=true;},true);
const recordingDrafts=new Map();
const recordingDock=mountRecordingProgress($('recording-progress'),{onOpen:entry=>guard(async()=>{
 if(entry.state.kind==='local'){setTab('record');return;}
 if(entry.state.kind==='review'){
  if(personSelectionAllowed()&&entry.recording?.workflow?.person_selection?.state==='pending')await openPersonSelection(entry.id);
  else await openRecording({id:entry.id});
  return;
 }
 const tasks=entry.state.tasks;
 if(tasks.length===1){await openTask(tasks[0].resource_id);return;}
 const root=showDetail('本次录音下派的任务');
 for(const task of tasks)root.append(button(task.title||task.resource_id,()=>guard(()=>openTask(task.resource_id))));
})});
window.addEventListener('offline',()=>recordingDock.waiting());
const live=createLiveRefresh({
 identity:()=>personalMode&&S.session&&!document.body.classList.contains('auth-gated')?S.session:null,
 read:async signal=>{
  try{return (await api('/api/v1/leader/revision',undefined,{signal})).revision;}
  catch(error){if(!document.hidden&&!signal.aborted)recordingDock.waiting();throw error;}
 },
 refresh:refreshLeader,
 onAuthError:reset,
 onForbidden:error=>notice(error.message||'当前内容无权刷新，请稍后重试。')
});
async function refreshLeader(current){
 if(pageLoadState?.loading||S.allTasksLoading||S.searchLoading||guardedCount||$('hold-root').querySelector('.is-recording'))return false;
 const tab=S.tab, mutation=leaderMutation, seq=pageLoadSequence, detail=liveDetail;
 const valid=()=>current()&&tab===S.tab&&mutation===leaderMutation&&seq===pageLoadSequence;
 const viewState=()=>JSON.stringify([S.tasks,S.allTasks,S.recordings,S.inputs,S.history,S.linkTasks,S.requests,recordingManagementState.deletedItems]);
 const query=taskPage(tab)?queryTasks({background:true,unfiltered:true,current:valid}):null;
 const detailReads=new Map();
 function recordingDetail(id){
  if(!detailReads.has(id))detailReads.set(id,api('/api/v1/leader/recordings/'+encodeURIComponent(id)));
  return detailReads.get(id);
 }
 const detailRequest=$('detail').open&&detail?refreshLeaderDetail(detail,valid,recordingDetail):null;
 const progressReads=recordingDock.ids().map(async id=>{
  try{
   const snapshot=await recordingDetail(id);
   if(!valid())return;
   if(snapshot.id!==id)throw Error('录音响应与目标不一致');
   recordingDock.update(snapshot);
   prefillFallback(snapshot);
  }catch(error){
   if(valid())recordingDock.waitingFor(id);
   if(error.status!==404)throw error;
  }
 });
 const deletedState=tab==='record'&&recordingManagementState.visibility==='deleted'?recordingManagementState:null;
 pageData.invalidate();
 const results=await Promise.allSettled([
  query,
  api('/api/v1/leader/messages').then(validInbox),
  deletedState?api('/api/v1/leader/recordings?visibility=deleted'):null,
  ensurePageData(tab,valid),
  refreshNotifications(false),
  detailRequest,
  ...progressReads
 ]);
 if(!valid())return false;
 const [tasksResult,inbox,deleted,,,detailResult]=results.map(result=>result.value);
 if(tasksResult===false||detailResult===false)return false;
 if(tab==='search'&&await queryTasks({background:true,current:valid})===false)return false;
 if(!valid())return false;
 if(deleted&&deletedState===recordingManagementState&&deletedState?.visibility==='deleted')deletedState.deletedItems=deleted.items||[];
 if(inbox&&inbox.revision!==inboxRevision){
  $('task-messages-toggle').textContent=inbox.unread?'任务消息 ('+inbox.unread+')':'任务消息';
  if(tab==='messages'&&!leaderInbox?.sync(inbox))return false;
  inboxRevision=inbox.revision;
 }
 const hadPageError=pageLoadState?.tab===tab&&results[3].status==='fulfilled'&&results[0].status==='fulfilled';
 if(hadPageError)pageLoadState=null;
 const nextView=JSON.stringify([tab,viewState()]);
 if(hadPageError||lastLiveView!==nextView){
  lastLiveView=nextView;
  const scroll=$('list').scrollTop,y=window.scrollY;
  render();
  $('list').scrollTop=scroll;
  if(window.scrollY!==y)window.scrollTo({top:y,behavior:'instant'});
 }
 if(results.some(result=>result.status==='rejected'))throw Error('部分页面数据尚未更新');
}
async function refreshLeaderDetail(view,current,recordingDetail){
 const path={task:'/api/v1/leader/tasks/',input:'/inputs/',recording:'/api/v1/leader/recordings/'}[view.kind];
 const generation=detailGeneration,intent=detailIntent,token=recordingViewToken;
 const valid=()=>current()&&liveDetail===view&&generation===detailGeneration&&intent===detailIntent&&$('detail').open;
 const next=await (view.kind==='recording'?recordingDetail(view.id):api(path+encodeURIComponent(view.id))).catch(error=>{if(error.status===404)return null;throw error;});
 if(!valid())return false;
 if(next?.id===view.id&&JSON.stringify(next)===JSON.stringify(view.snapshot))return;
 if(view.kind==='task'&&next?.id===view.id&&
    JSON.stringify(next.attachments)!==JSON.stringify(view.snapshot.attachments)&&
    JSON.stringify({...next,attachments:null,attachment_events:null,timeline:null})===
    JSON.stringify({...view.snapshot,attachments:null,attachment_events:null,timeline:null})){
  const summary=$('task-attachment-summary');
  summary?.replaceChildren();
  if(summary)renderAttachmentSummary(summary,next.attachments);
  view.snapshot=next;
  return;
 }
 if(detailDirty){
  if(view.kind==='recording'&&next&&!recordingDrafts.has(view.id)){
   const input=$('detail-body').querySelector('textarea');
   if(input&&!input.value)input.value=recordingText(next);
  }
  let hint=$('live-detail-conflict');
  if(!hint){hint=el('p',undefined,'warn');hint.id='live-detail-conflict';hint.setAttribute('role','status');$('detail-body').prepend(hint);}
  hint.textContent='服务端记录已变化。当前输入保留，请复制草稿并重新打开详情核对后再提交。';
  $('detail-body').dataset.liveConflict='true';
  return;
 }
 if(!next){$('detail').close();liveDetail=null;notice('当前记录已不在可见范围。');return;}
 if(next.id!==view.id)throw Error('更新记录与当前详情不一致。');
 const scroll=$('detail-scroll').scrollTop;
 if(view.kind==='task')await openTask(view.id,()=>valid()&&!detailDirty,intent,next);
 else if(view.kind==='input')await openInput(view.id,()=>current()&&!detailDirty&&generation===detailGeneration&&$('detail').open,next);
 else renderRecordingDetail(next,token);
 $('detail-scroll').scrollTop=scroll;
 if(liveDetail===view)return false;
}
const personalLoginFlow=createPersonalLoginFlow({readConfig:()=>readBootstrap(request),enter,preload:()=>preloadLoginSDK(document),load:()=>loadSDK(document),exchange:body=>api('/api/v1/auth/dingtalk',body),availability:config=>loginAvailability(config,{protocol:location.protocol,userAgent:navigator.userAgent}),storage:loginStorage,onTiming:startupMark,onState:state=>{if(loginRetryMode==='logout')return;renderLoginLoading(document,{...state,ready:!state.busy&&!state.message&&!state.canRetry&&!!S.session});if(!state.busy&&!state.message&&!state.canRetry&&S.session){startupMark('home_ready');live.wake();playHomeChartEntrance();enableHoldRecorder();openLeaderLink();}}});
function preparePersonalLogin(){return personalLoginFlow.prepare();}
function loginPersonal(){return loginRetryMode==='logout'?logoutPersonal():personalLoginFlow.login();}
function logoutPersonal(){
 if(logoutFlight)return logoutFlight;
 loginRetryMode='logout';personalLoginFlow.suppress();renderLoginLoading(document,{busy:true,phase:'logout'});
 const job=Promise.resolve().then(async()=>{await api('/api/v1/auth/logout',{});reset();await preparePersonalLogin();}).catch(()=>{loginRetryMode='logout';renderLoginLoading(document,{message:'退出未完成，请重试。',canRetry:true});}).finally(()=>{if(logoutFlight===job)logoutFlight=null;});
 logoutFlight=job;return job;
}

function taskTitleBadges(t){const reasons=Array.isArray(t.attention)?t.attention:[],badges=[];if(t.status!=='completed'&&reasons.includes('overdue'))badges.push(['逾期','overdue']);if(reasons.includes('blocked'))badges.push(['受阻','blocked']);if(t.status==='awaiting_acceptance')badges.push(['待验收','acceptance']);return badges;}
function taskRow(t){
 const card=el('article',undefined,'card task-row'),toggle=el('button',undefined,'task-row-toggle');toggle.type='button';
 const state=({open:['◷','待处理','open'],in_progress:['▶','进行中','in-progress'],awaiting_acceptance:['☑','待验收','awaiting'],completed:['✓','已完成','completed'],returned:['↩','已退回','returned'],deferred:['◷','已延期','deferred']})[Object.hasOwn(statusText,t.status)?t.status:'other']||['○',taskStatusLabel(t.status),'other'];
 const heading=el('span',undefined,'task-row-heading');heading.append(el('span',t.title,'task-row-title'));const titleBadges=taskTitleBadges(t);if(titleBadges.length){const tags=el('span',undefined,'task-title-badges');for(const [label,kind] of titleBadges)tags.append(el('span',label,'task-title-badge task-title-badge--'+kind));heading.append(tags);}
 const summary=el('span',undefined,'task-row-summary');summary.append(el('span',t.assignee?.name||'未指定员工'),el('span',t.no_due?'截止：不设期限':t.due_at?'截止：'+new Date(t.due_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}):'截止：未提供'));
 const visibleKind={execution:'执行任务',report:'汇报请求',confirmation:'确认请求'}[t.kind];if(visibleKind)summary.append(el('span',visibleKind,'task-kind'));const progressLine=taskProgress(t.progress_percent,t.title);
 toggle.setAttribute('aria-label', `${state[1]}：${t.title}，${t.assignee?.name||'未指定员工'}，查看完整详情`);
 toggle.append(heading,summary,progressLine);
 toggle.onclick = () => guard(() => openTask(t.id), toggle);
 card.append(toggle);
 return card;
}

function progressColor(value){
 if(typeof value!=='number'||!Number.isFinite(value)||value<0||value>100)return null;
 const colors=[[198,40,40],[155,116,0],[22,132,71]],i=value<=50?0:1,f=(value-i*50)/50;
 return 'rgb('+colors[i].map((v,k)=>Math.round(v+(colors[i+1][k]-v)*f)).join(',')+')';
}
function taskProgress(value,title='任务',variant=''){
 const row=el('span',undefined,'task-row-progress '+variant),color=progressColor(value);
 if(!color){row.append(el('span','进度未知','progress-unknown'));return row;}
 row.style.setProperty('--progress-color',color);const bar=el('progress');bar.max=100;bar.value=value;bar.setAttribute('aria-label',title+'任务进度');row.append(bar,el('span',value+'%'));return row;
}

const reduceMotion=window.matchMedia('(prefers-reduced-motion: reduce)');
let tabAnimations=[];
function animateVisibleTab(){
 tabAnimations.forEach(animation=>animation.cancel());
 tabAnimations=[];
 if(reduceMotion.matches)return;
 const panelId={messages:'leader-messages',employees:'employees-panel',record:'record-panel'}[S.tab];
 if(panelId){
  const panel=$(panelId);
  if(panel&&!panel.hidden)tabAnimations.push(panel.animate([{opacity:.72},{opacity:1}],{duration:160,easing:'ease-out'}));
  return;
 }
 for(const element of [$('overview'),document.querySelector('.view-heading')]){
  if(!element||element.hidden||getComputedStyle(element).display==='none')continue;
  tabAnimations.push(element.animate([{opacity:0,transform:'translateY(6px)'},{opacity:1,transform:'translateY(0)'}],
   {duration:180,easing:'ease-out'}));
 }
}
const sidebarMedia=window.matchMedia('(min-width:900px)');
function closeSidebar(restore=true){const panel=$('sidebar');clearTimeout(drawerCloseTimer);panel.classList.remove('gesture-dragging','gesture-settling-close');panel.style.removeProperty('--drawer-drag');if(panel.open&&!window.matchMedia('(min-width:900px)').matches){panel.close();document.body.classList.remove('nav-open');$('menu-toggle').setAttribute('aria-expanded','false');if(restore)$('menu-toggle').focus();}}
function syncSidebar(){cancelEdgeGesture();const panel=$('sidebar');if(panel.open)panel.close();document.body.classList.remove('nav-open');$('menu-toggle').setAttribute('aria-expanded','false');if(sidebarMedia.matches&&S.session)panel.show();}
function openSidebar(focusClose=true){if(sidebarMedia.matches||!S.session||$('sidebar').open)return;holdRecorder?.cancel();$('sidebar').showModal();document.body.classList.add('nav-open');$('menu-toggle').setAttribute('aria-expanded','true');if(focusClose)$('menu-close').focus();}
$('menu-toggle').onclick=()=>openSidebar();
$('menu-close').onclick=()=>closeSidebar();
$('sidebar').addEventListener('cancel',event=>{event.preventDefault();closeSidebar();});
$('sidebar').addEventListener('click',event=>{if(event.target===$('sidebar')){const r=$('sidebar').getBoundingClientRect();if(event.clientX<r.left||event.clientX>r.right||event.clientY<r.top||event.clientY>r.bottom)closeSidebar();}});
sidebarMedia.addEventListener('change',syncSidebar);
let edgeGesture=null,drawerCloseTimer=null;
function cancelEdgeGesture(){const panel=$('sidebar'),wasDragging=!!edgeGesture?.dragging||panel.classList.contains('gesture-dragging')||panel.classList.contains('gesture-settling-close');edgeGesture=null;clearTimeout(drawerCloseTimer);panel.classList.remove('gesture-dragging','gesture-settling-close');panel.style.removeProperty('--drawer-drag');if(wasDragging&&panel.open&&!sidebarMedia.matches)closeSidebar(false);}
function edgeExcluded(target){return target instanceof Element&&!!target.closest('input,textarea,select,button,a,[contenteditable],dialog,#filters,#list,.notice-card,#hold-root,.hold-bar');}
function edgeGestureValid(g){return !!g&&S.session===g.session&&S.epoch===g.epoch&&S.tab===g.tab&&S.previewEpoch===g.previewEpoch&&!sidebarMedia.matches&&!$('detail').open&&!$('filter-panel').open;}
document.addEventListener('touchstart',e=>{if(sidebarMedia.matches||!S.session||$('sidebar').open||$('detail').open||$('filter-panel').open||e.touches.length!==1||e.touches[0].clientX>24||edgeExcluded(e.target)){if(edgeGesture?.dragging)cancelEdgeGesture();else edgeGesture=null;return;}const t=e.touches[0];edgeGesture={x:t.clientX,y:t.clientY,lastX:t.clientX,started:performance.now(),dragging:false,session:S.session,epoch:S.epoch,tab:S.tab,previewEpoch:S.previewEpoch};},{passive:true,capture:true});
document.addEventListener('touchmove',e=>{const g=edgeGesture;if(!g)return;if(!edgeGestureValid(g)||e.touches.length!==1){cancelEdgeGesture();return;}const t=e.touches[0],dx=t.clientX-g.x,dy=t.clientY-g.y;g.lastX=t.clientX;if(!g.dragging){if(Math.abs(dy)>12&&Math.abs(dy)>Math.max(dx,0)){edgeGesture=null;return;}if(dx<18||dx<=Math.abs(dy)*1.5)return;g.dragging=true;openSidebar(false);$('sidebar').classList.add('gesture-dragging');}if(g.dragging){e.preventDefault();const width=$('sidebar').getBoundingClientRect().width;$('sidebar').style.setProperty('--drawer-drag',Math.max(0,Math.min(dx,width))+'px');}},{passive:false,capture:true});
document.addEventListener('touchend',e=>{const g=edgeGesture;if(!g)return;if(!edgeGestureValid(g)){cancelEdgeGesture();return;}edgeGesture=null;if(!g?.dragging)return;e.preventDefault();const panel=$('sidebar'),dx=g.lastX-g.x,elapsed=Math.max(1,performance.now()-g.started),velocity=dx/elapsed;panel.classList.remove('gesture-dragging');panel.style.removeProperty('--drawer-drag');const drawerWidth=panel.getBoundingClientRect().width;if(dx>=Math.min(96,drawerWidth*0.5)||dx>=Math.min(36,drawerWidth*0.2)&&velocity>=0.55){$('menu-close').focus();return;}if(reduceMotion.matches){closeSidebar(false);return;}panel.classList.add('gesture-settling-close');drawerCloseTimer=setTimeout(()=>closeSidebar(false),180);},{passive:false,capture:true});
document.addEventListener('touchcancel',()=>{if(edgeGesture)cancelEdgeGesture();},{passive:true,capture:true});


function personSelectionAllowed(){return !!S.session&&S.session.features?.person_selection===true&&S.config?.features?.person_selection===true;}

async function openPersonSelection(id,before=()=>true,reservedIntent=null){
 if(!personSelectionAllowed()||!id)return;
 const epoch=S.epoch,intent=reservedIntent??++detailIntent,preview=reservedIntent===null?++S.previewEpoch:S.previewEpoch;
 const valid=()=>epoch===S.epoch&&intent===detailIntent&&preview===S.previewEpoch&&before();
 if(reservedIntent===null){$('detail-body').replaceChildren();if($('detail').open)$('detail').close();}
 let detail,renderPersonSelection;
 try{
  [detail,{renderPersonSelection}]=await Promise.all([
   api('/api/v1/leader/person-selections/'+encodeURIComponent(id)),
   import('./person-selection.js?v=colloquial-v4-20261105')
  ]);
 }catch(error){if(!valid())return;if(error.status===401){reset();return;}throw Error(personSelectionError(error));}if(!valid())return;
 const root=showDetail('选择员工');const generation=detailGeneration;
 const current=()=>epoch===S.epoch&&intent===detailIntent&&preview===S.previewEpoch&&generation===detailGeneration&&$('detail').open;
 renderPersonSelection({root,detail,api,isCurrent:current,attempts:personSelectionAttempts,onAuthError:()=>reset(),onRefresh:()=>guard(()=>openPersonSelection(id)),onApplied:result=>{if(!current())return;updateRecordingSummary({...result.recording,instruction:result.instruction});successToast('工作台结果已确认。');}});
}

function personSelectionError(error){return ({ROSTER_NOT_CONFIGURED:'员工名单尚未配置，暂不能选择或下派。',ROSTER_EXPIRED:'员工名单已过期，请重新核对名单后继续。',ROSTER_STALE:'员工名单已变化，请刷新后核对。'})[error.code]||'未能读取当前员工选择，请刷新并核对录音状态。';}

function showDirectoryRecipient(){
 const root=$('recipient-context');root.replaceChildren();const selected=S.directoryRecipient;root.hidden=!selected;
 if(selected){root.append(el('strong',selected.invalidated?'预选接收人待重新核验':'预选接收人：'+selected.employee.name));if(!selected.invalidated)root.append(el('p',(selected.employee.departments||[]).map(directoryDepartmentLabel).join('；'),'meta'));root.append(el('p',recipientAllowed(S.session,S.config)?'此预选用于新录音或新上传音频。纯文字指令需在正文填写负责人。':'尚未绑定到录音；当前暂停新录音和指令保存。','meta'),button('清除预选',()=>{if(S.directoryRecipient!==selected)return;S.directoryRecipient=null;showDirectoryRecipient();}));}
 holdRecorder?.setBlockedReason(selected&&!recipientAllowed(S.session,S.config)?recipientNotReady:'');
}
function recipientAllowed(session,config){
 return S.directoryRecipient?.invalidated!==true&&recipientCapabilityAllowed(session,config);
}
function invalidateDirectoryRecipient(id){
 const current=S.directoryRecipient;
 if(!current||(id&&id!==current.employee.id))return;
 S.directoryRecipient={...current,invalidated:true};
 showDirectoryRecipient();
}
function canPreselectRecordingRecipient(){
 return mobileCaptureEnvironment()&&recipientCapabilityAllowed(S.session,S.config)&&
  S.session?.features?.browser_recording===true&&S.session?.features?.audio_upload===true;
}
function preselectDirectoryRecipient(next){
 if(!canPreselectRecordingRecipient())return;
 const accountEpoch=S.epoch,accountSession=S.session;const sameAccount=()=>accountEpoch===S.epoch&&accountSession===S.session;
 const apply=()=>{if(!sameAccount()||!canPreselectRecordingRecipient())return;holdRecorder?.cancel();S.directoryRecipient=next;setTab('record');showDirectoryRecipient();};
 if(S.directoryRecipient&&!S.directoryRecipient.invalidated&&S.directoryRecipient.employee.id!==next.employee.id){
  const root=showDetail('确认预选接收人');root.append(el('p','当前预选：'+directoryRecipientLabel(S.directoryRecipient.employee)+'；新选择：'+directoryRecipientLabel(next.employee)+'。','directory-recipient-conflict'),button('保留当前预选',()=>{if(sameAccount())$('detail').close();}),button('明确改为新选择',()=>{if(!sameAccount())return;$('detail').close();apply();}));return;
 }
 apply();
}

function assignableEmployeesAllowed(){return !!S.session&&S.session.features?.assignable_employees===true&&S.config?.features?.assignable_employees===true;}

function directoryRecipientLabel(employee){return employee.name+' · '+(employee.departments||[]).map(directoryDepartmentLabel).join('；')+' · 标识：'+employee.id;}

function directoryDepartmentLabel(department){return Array.isArray(department.path)&&department.path.length?department.path.map(d=>d.name).join(' / '):department.name;}

(async()=>{if(personalMode){setupPersonalPage();await preparePersonalLogin();return;}try{await enter();}catch(e){if(S.session)notice(e.message);await loadDemoOptions();}})();

function openLeaderLink(){if(!S.session||linkHandledEpoch===S.epoch)return;linkHandledEpoch=S.epoch;try{const id=parseTaskLink(location.search);if(id){const e=S.epoch,owner=S.session;openTask(id,()=>e===S.epoch&&owner===S.session).catch(error=>{if(e===S.epoch&&owner===S.session)notice(error.status===404?'链接任务不存在或不在当前权限范围。':error.message);});}}catch(error){notice(error.message);}}
async function openLeaderMessages(){if(!S.session)return;setTab('messages',false);
 const root=$('leader-inbox');leaderInbox=null;root.textContent='正在读取任务消息…';const e=S.epoch,owner=S.session;const context=delegatedLeader()?null:validPush(await api('/api/v1/leader/push/status'),'leader');if(e!==S.epoch||owner!==S.session||S.tab!=='messages')return;if(context)leaderPushStatus=context;const current=()=>e===S.epoch&&owner===S.session&&S.tab==='messages';leaderInbox=mountInbox({root,api,isCurrent:current,filter:leaderMessageFilter,selection:inboxSelection,binding:leaderActionScope(),storage:localStorage,onConfirmed:successToast,onOpen:id=>{try{parseTaskLink('?task_id='+encodeURIComponent(id));openTask(id,()=>e===S.epoch&&owner===S.session).catch(error=>notice(error.status===404?'关联任务不存在或无权查看。':error.message));}catch(error){notice(error.message);}},onPush:delegatedLeader()?null:()=>{if(!current())return;const p=showDetail('本人外部通知状态'),generation=detailGeneration;mountPush({root:p,role:'leader',api,isCurrent:()=>e===S.epoch&&owner===S.session&&generation===detailGeneration&&$('detail').open,onStatus:s=>leaderPushStatus=s,onOpen:id=>openTask(id,()=>e===S.epoch&&owner===S.session).catch(error=>notice(error.message))});}});}
$('task-messages-toggle').onclick=()=>guard(openLeaderMessages);
