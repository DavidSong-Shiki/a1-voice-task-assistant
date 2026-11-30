/**
 * Legacy inbox and read-only push status widgets hosted by the workbench.
 * Validates message collections and binds bulk receipts to stored request hashes.
 * Persist uncertain operations and query their original receipts before allowing new writes.
 */
import {createNoticeSelection,noticeCard,noticeSelectionBar} from './notice-cards.js?v=notice-interaction-hotfix-20261105';
import {mountMessageTypeFilter,matchesMessageType,messageTypeLabel} from './message-types.js?v=notice-interaction-hotfix-20261105';
import {parseTaskLink} from './task-link.js';
/** Validate the self-only push contract and nonnegative delivery-state counts. */
export function validPush(s,role){if(s?.contract_version!=='owner-push.v2'||s.owner_only!==true||s.scope!=='self'||s.role!==role||! /^[a-f0-9]{64}$/.test(s.actor_binding_sha256)||s.other_employee_delivery_enabled!==false||typeof s.owner_employee_push_enabled!=='boolean'||typeof s.leader_push_enabled!=='boolean'||!['not_configured','configured_not_verified'].includes(s.transport_status)||s.delivery_semantics!=='platform_accepted_not_delivery'||['pending','blocked','sending','accepted','unknown','failed'].some(/** Test the entry against the validPush selection condition. */ k=>!Number.isSafeInteger(s.counts?.[k])||s.counts[k]<0))throw Error('本人推送范围无法核实，写入已停止。');return s;}
/** Validate a complete inbox snapshot with distinct identifiers and consistent unread totals. */
export function validInbox(r){if(!Array.isArray(r?.items)||r.complete!==true||r.total!==r.items.length||r.items.length>2000||typeof r.revision!=='string'||!r.revision||r.unread!==r.items.filter(/** Test the entry against the validInbox selection condition. */ m=>m.read===false).length)throw Error('任务消息集合不完整。');const ids=new Set();for(const m of r.items){if(typeof m.id!=='string'||!m.id||ids.has(m.id)||typeof m.title!=='string'||typeof m.text!=='string'||typeof m.read!=='boolean'||m.task_id!==null&&typeof m.task_id!=='string')throw Error('任务消息字段无法核实。');ids.add(m.id);}return r;}
/** Hash the request with sorted top-level keys for receipt comparison. */
export async function requestSha(body){const canonical=JSON.stringify(Object.fromEntries(Object.keys(body).sort().map(/** Build one derived entry for requestSha. */ k=>[k,body[k]])));const digest=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(canonical));return Array.from(new Uint8Array(digest),/** Format this byte as part of the hexadecimal digest. */ v=>v.toString(16).padStart(2,'0')).join('');}
/** Validate role, request key, committed state, and hash before accepting a receipt. */
export async function verifyMessageReceipt(r,role,body){if(r?.contract_version!=='message-bulk-receipt.v1'||r.role!==role||r.idempotency_key!==body.idempotency_key||r.state!=='committed'||r.request_sha256!==await requestSha(body))throw Error('原消息回执与已存请求无法对应，保持待核对。');return validInbox(r.response);}
/** Explain a push blocking reason without suggesting historical notification replay. */
export function receiptReason(code){const labels={EVENT_EXPIRED_NO_BACKFILL:'通知已超过有效期，不补发历史通知；请查看事项当前状态',OLD_OUTBOX_NO_BACKFILL:'历史通知不补发；请查看事项当前状态',OWNER_DAILY_LIMIT_REACHED:'今日通知额度已用尽；这不代表事项保存失败',GRANT_LIMIT_REACHED:'本轮通知额度已用尽；这不代表事项保存失败',OWNER_GLOBAL_HALTED_UNKNOWN:'存在投递结果未知的通知，已暂停发送；请核对原回执，不要重复提交',GRANT_HALTED_UNKNOWN:'存在投递结果未知的通知，已暂停发送；请核对原回执，不要重复提交',POLICY_INVALID_OR_EXPIRED:'通知授权配置无效或已过期，请联系管理员核对',SWITCH_DISABLED:'外部通知已关闭',DAILY_DISABLED:'日常外部通知已关闭'};return code?(labels[code]?labels[code]+'（'+code+'）':'通知原因待核对（'+code+'）'):'';}
/** Describe transport state while keeping platform acceptance distinct from delivery. */
export function receiptLabel(r){return({pending:'等待处理',blocked:'尚未投递',sending:'投递处理中，送达未核验',accepted:'平台已受理，送达未核验',unknown:'投递结果未知，不自动重发',failed:'投递失败'})[r.state]||'投递状态待核验';}
/** Render current-account push configuration and receipts without send controls. */
export async function mountPush({root,role,api,isCurrent,onStatus,onOpen}){const d=root.ownerDocument,node=/** Create a DOM element with optional text and styling. */ (tag,t)=>{const n=d.createElement(tag);if(t!==undefined)n.textContent=t;return n;};root.replaceChildren(node('p','正在读取本人外部通知状态…'));try{const s=validPush(await api('/api/v1/'+role+'/push/status'),role);if(!isCurrent())return;onStatus?.(s);root.replaceChildren(node('h3','本人外部通知状态'),node('p',s.transport_status==='not_configured'?'投递渠道尚未配置。':'渠道已配置，真实送达尚未验证。'),node('p','本人领导角色试点：'+(s.leader_push_enabled?'开启（仅配置状态，本页不发送）':'关闭')),node('p','本人员工角色试点：'+(s.owner_employee_push_enabled?'开启（仅配置状态，本页不发送）':'关闭')),node('p','这里只显示本账号通知记录，不提供发送或开关操作。'),node('p','平台接受不等于送达、锁屏显示或已读。'));const r=await api('/api/v1/'+role+'/push/receipts');if(!isCurrent())return;if(r?.complete!==true||!Array.isArray(r.items)||r.total!==r.items.length)throw Error('投递回执集合不完整。');if(!r.items.length)root.append(node('p','暂无本人渠道回执。'));for(const item of r.items){const p=node('p',receiptLabel(item)+(item.blocked_code?' · '+receiptReason(item.blocked_code):'')+(item.provider_task_id?' · 平台任务 ID：'+item.provider_task_id:''));root.append(p);if(item.task_id&&onOpen){try{parseTaskLink('?task_id='+encodeURIComponent(item.task_id));const b=node('button','查看关联任务');b.type='button';b.onclick=/** Open the selected record through the caller. */ ()=>{if(isCurrent())onOpen(item.task_id);};root.append(b);}catch{root.append(node('p','回执任务定位不可用。'));}}}}catch(error){if(isCurrent())root.replaceChildren(node('p',error.message));}}
/** Mount a legacy inbox with persisted bulk requests and receipt-based recovery. */
export function mountInbox({role='leader',root,api,isCurrent,binding,storage,onOpen,onPush,onConfirmed=/** Provide a no-op callback when the caller supplies no handler. */ ()=>{},filter={type:'',query:''},onFilter=/** Provide a no-op callback when the caller supplies no handler. */ ()=>{},externalSearch=false,selection=createNoticeSelection()}){const d=root.ownerDocument,node=/** Create a DOM element with optional text and styling. */ (tag,t)=>{const n=d.createElement(tag);if(t!==undefined)n.textContent=t;return n;};const wrapper=d.createElement('div');wrapper.className='lifecycle-inbox';root.replaceChildren(wrapper);root=wrapper;let snapshot=null,busy=false,pending=null,blocked=false;const slot='a1-'+role+'-inbox.v1:'+binding;let searchControl=null,bodyRoot=null,reloadControl=null;
 /** Filter the current message snapshot by category and search text. */
 function visibleMessages(){
  return (snapshot?.items||[]).filter(/** Test the entry against the visibleMessages selection condition. */ m=>matchesMessageType(m.message_type,filter.type)&&
   [m.title,m.text,m.task_title,m.instruction].join(' ').toLowerCase().includes(filter.query.trim().toLowerCase()));
 }
 /** Read the account-bound pending message operation or reject corrupt evidence. */
 function readMemo(){if(!/^[a-f0-9]{64}$/.test(binding))throw Error('本人消息操作范围尚未核验。');const raw=storage.getItem(slot);if(raw===null)return null;const m=JSON.parse(raw);if(m.binding!==binding||!m.body||!['read','clear','pin','unpin'].includes(m.body.action)||!Array.isArray(m.body.ids)||!m.body.ids.length||typeof m.body.idempotency_key!=='string')throw Error('原消息证据无法核实，已停止写入。');return m;}
 try{pending=readMemo();}catch{blocked=true;}
 /** Refresh visible data while retaining unresolved request evidence. */
 async function refresh(){if(busy||!isCurrent())return;const hadPending=!!pending;busy=true;draw();try{if(pending&&!blocked){try{const receipt=await call('/api/v1/'+role+'/messages/bulk-receipts/'+encodeURIComponent(pending.body.idempotency_key));if(!isCurrent())return;await verifyMessageReceipt(receipt,role,pending.body);if(!isCurrent())return;storage.removeItem(slot);pending=null;message='原消息操作回执已核验，正在读取最新消息。';}catch(error){if(!isCurrent())return;message=error.status===404?'未查到已提交消息回执，原操作仍待核对；不会重新POST。':error.message;}}const r=validInbox(await call('/api/v1/'+role+'/messages'));if(!isCurrent())return;snapshot=r;if(hadPending&&!pending){message='';onConfirmed('消息操作已确认。');}}catch(error){if(isCurrent())message=error.message;}finally{busy=false;if(isCurrent())draw();}}
 /** Call the inbox API with a bounded request timeout. */
 const call=(path,body)=>api(path,body,{signal:AbortSignal.timeout(15000)});let message='';/** Redraw controls from current state without applying stale account updates. */ function draw(){if(!isCurrent())return;if(!searchControl){searchControl=node('input');searchControl.type='search';searchControl.placeholder='搜索任务消息';searchControl.setAttribute('aria-label','搜索任务消息');searchControl.value=filter.query;searchControl.oninput=/** Redraw the active widget from current state. */ ()=>{filter.query=searchControl.value;draw();onFilter();};
 const typeControl=mountMessageTypeFilter({role,initial:filter.type,/** Redraw the active widget from current state. */ onChange:type=>{filter.type=type;draw();onFilter();}});const actions=node('div');actions.className='inbox-actions list-tools';reloadControl=node('button','读取最新消息');reloadControl.type='button';reloadControl.onclick=refresh;actions.append(reloadControl);if(onPush){const p=node('button','本人外部通知状态');p.type='button';p.onclick=/** Open the current-account push status view. */ ()=>{if(!busy)onPush();};actions.append(p);}bodyRoot=node('div');root.replaceChildren(...(externalSearch?[]:[searchControl]),typeControl.root,actions,bodyRoot);}reloadControl.disabled=busy;bodyRoot.replaceChildren();bodyRoot.append(node('p','消息记录发生时的事件，任务现状请查看关联任务。'));if(message)bodyRoot.append(node('p',message));if(blocked)bodyRoot.append(node('p','本机原消息证据不可读，仅可查询，不能写入。'));if(pending)bodyRoot.append(node('p','原消息操作结果待核对；不自动重试或换请求，请读取最新消息。'));if(!snapshot){bodyRoot.append(node('p',busy?'正在读取任务消息…':'任务消息尚未读取。'));return;}const visible=selection.visible(visibleMessages());const locked=busy||blocked||!!pending;
 /** Confirm removal of message records while preserving linked tasks and recordings. */
 const remove=id=>{
  if(!locked&&window.confirm('删除选中的消息？关联任务与录音会保留。'))void write('clear',id);
 };
 bodyRoot.append(noticeSelectionBar({state:selection,items:visible,onChange:draw,disabled:busy,
  onRead:locked?null:/** Persist the requested edit or message operation. */ ()=>write('read'),onDelete:locked?null:/** Run the confirmed removal action. */ ()=>remove(null)}));
 const list=node('div');list.className='notification-list messages-list';
 for(const m of visible){
  const time=Number.isFinite(Date.parse(m.created_at))?new Date(m.created_at).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):'发生时间未提供';
  list.append(noticeCard({id:m.id,title:m.title,meta:[messageTypeLabel(m.message_type),...new Set([m.task_title,m.text].filter(Boolean)),m.read?'已读':'未读'].join(' · '),
   time,read:m.read,pinned:!!m.pinned_at,selecting:selection.active,selected:selection.ids.has(m.id),disabled:busy,
   /** Open the selected record through the caller. */
   onOpen:()=>{if(m.task_id&&isCurrent())onOpen(m.task_id);},
   /** Handle select for draw. */
   onSelect:id=>{if(selection.active)selection.toggle(id);else selection.enter(id);draw();},
   onPin:locked||role!=='leader'?null:/** Persist the requested edit or message operation. */ id=>void write(m.pinned_at?'unpin':'pin',id),onDelete:locked?null:remove
  }));
 }
 bodyRoot.append(list);if(!visible.length)bodyRoot.append(node('p','没有匹配的任务消息，可重置通知类型或清空搜索。'));}
 // Save the original body before sending so an unknown result can be checked without a new write.
 /** Persist and submit the selected operation while retaining unknown outcomes. */
 async function write(action,onlyId=null){if(busy||blocked||pending||!isCurrent())return;const visible=visibleMessages(),ids=visible.filter(/** Test the entry against the write selection condition. */ m=>onlyId?m.id===onlyId:selection.ids.has(m.id)).map(/** Return the id field of this entry. */ m=>m.id);if(!ids.length||ids.length>200)return;pending={binding,body:{idempotency_key:crypto.randomUUID(),revision:snapshot.revision,action,ids}};try{storage.setItem(slot,JSON.stringify(pending));}catch{blocked=true;draw();return;}busy=true;draw();try{const r=validInbox(await call('/api/v1/'+role+'/messages/bulk',pending.body));if(!isCurrent())return;storage.removeItem(slot);pending=null;snapshot=r;if(action==='clear')selection.exit();else selection.ids.clear();message='';
 onConfirmed({read:'消息已标为已读。',clear:'消息已删除。',pin:'消息已置顶。',unpin:'消息已取消置顶。'}[action]);}catch(error){if(!isCurrent())return;if(Number.isInteger(error.status)&&error.status<500){try{storage.removeItem(slot);pending=null;}catch{blocked=true;}}message=error.message;if(error.status===409&&!pending){busy=false;await refresh();}}finally{busy=false;if(isCurrent())draw();}}
 refresh();return{refresh,/** Update the inbox search and redraw only for the current account. */ setQuery(value){if(!isCurrent()||filter.query===value)return;filter.query=value;searchControl.value=value;draw();},/** Apply a newer inbox revision only when no mutation or pointer gesture is active. */ sync(next){
  if(busy||!isCurrent()||root.querySelector('[data-notice-pointer]'))return false;
  if(next.revision!==snapshot?.revision){snapshot=next;draw();}
  return true;
 }};
}
