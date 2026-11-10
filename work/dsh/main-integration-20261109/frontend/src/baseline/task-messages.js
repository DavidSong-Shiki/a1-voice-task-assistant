import {mountAttachmentPicker,attachmentIds,resetAttachmentDraft} from './attachments.js?v=attachment-heic-20261105';
const activeStatuses = new Set(['open','in_progress','returned','awaiting_acceptance']);
const kinds = [
 ['reminder','一键催办','已催办'],
 ['supplemental_instruction','提交指令','指令已发送']
];
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export function mountTaskMessageActions({root,task,api,scope,isCurrent,toast,attachments,onEdit=()=>{},instructionRoot,onInstructionRequest,onInstructionClose,onInstructionComplete,onFeedback}) {
 const active = activeStatuses.has(task.status);
 const doc=root.ownerDocument;
 const node=(tag,text)=>{const el=doc.createElement(tag);if(text)el.textContent=text;return el;};
 const row=node('div');
 row.className='task-message-actions task-primary-actions';
 const feedback=node('p');
 feedback.setAttribute('role','status');
 feedback.hidden=true;
 const form=node('form');
 const label=node('label','补充指令');
 const input=node('textarea');
 input.maxLength=2000;
 input.required=true;
 label.append(input);
 const modalFeedback=node('p');
 modalFeedback.setAttribute('role','alert');
 const submit=node('button','发送指令');
 submit.type='submit';
 const cancel=node('button','取消');
 cancel.type='button';
 cancel.onclick=onInstructionClose;
 const attachmentRoot=node('div');
 form.className='formal-form modal-workflow';
 label.className='field';submit.className='adm-button adm-button-primary';
 const content=node('div');content.className='modal-content';content.append(label,attachmentRoot,modalFeedback);
 const footer=node('div');footer.className='modal-footer';footer.append(cancel,submit);
 form.append(content,footer);
 let busy=false, storageFailed=false, attachmentBlocked=false;
 const buttons=new Map();
 const attempts=new Map();
 const draftSlot='a1-v2-supplement-edit:'+scope+':'+task.id;
 const slot=kind=>'a1-task-message.v1:'+scope+':'+task.id+':'+kind;
 const say=text=>{if(onFeedback)onFeedback(text);else{feedback.textContent=text;feedback.hidden=!text;}};
 try {
  if (!scope || !/^[a-f0-9]{64}$/.test(scope)) throw Error();
  input.value=localStorage.getItem(draftSlot)||'';
  for(const [kind] of kinds){
   const raw=localStorage.getItem(slot(kind));
   if(raw===null)continue;
   const body=JSON.parse(raw);
   if(body.kind!==kind||!uuid.test(body.idempotency_key)||!Number.isSafeInteger(body.version))throw Error();
   attempts.set(kind,body);
  }
 }catch{storageFailed=true;say('无法核对本机请求记录，暂不能发送。');}

 input.addEventListener('input',()=>{try{localStorage.setItem(draftSlot,input.value);}catch{storageFailed=true;}sync();});
 function sync() {
  onEdit({dirty:!!instructionRoot&&!!(input.value.trim()||attachments?.draft.entries.length),busy:!!instructionRoot&&(busy||attachmentBlocked),error:storageFailed});
  for(const [kind,label] of kinds) {
   const button=buttons.get(kind);
   button.textContent=attempts.has(kind)?(kind==='reminder'?'查询原催办':'查询原指令'):label;
   button.hidden=!active&&!attempts.has(kind);
   button.disabled=busy||storageFailed;
  }
  input.disabled=busy||storageFailed;cancel.disabled=busy;
  submit.disabled=busy||storageFailed||attachmentBlocked;
  if(attachments){attachments.draft.locked=busy||storageFailed||attempts.has('supplemental_instruction');}
 }
 async function send(kind,content) {
  if(busy||storageFailed||!isCurrent())return;
  let body=attempts.get(kind);
  const querying=!!body;
  if(!body){
   if(!active)return;
   body={version:task.version,idempotency_key:crypto.randomUUID(),kind};
   if(kind==='supplemental_instruction'){
    body.content=content;
    try{const ids=attachmentIds(attachments?.draft);if(ids.length)body.attachment_ids=ids;}
    catch(error){modalFeedback.textContent=error.message;return;}
   }
   try{localStorage.setItem(slot(kind),JSON.stringify({kind,version:body.version,idempotency_key:body.idempotency_key,...(body.attachment_ids?{attachment_ids:body.attachment_ids}:{})}));}
   catch{storageFailed=true;say('无法保存请求记录，暂不能发送。');sync();return;}
   attempts.set(kind,body);
  }
  busy=true;sync();attachments?.draft.draw?.();modalFeedback.textContent='';
  say(querying?'正在查询原请求…':'正在提交…');
  const endpoint='/api/v1/leader/tasks/'+encodeURIComponent(task.id)+'/messages';
  try{
   const result=await api(querying?endpoint+'/receipts/'+encodeURIComponent(body.idempotency_key):endpoint,
    querying?undefined:body,{signal:AbortSignal.timeout(20000)});
   if(!isCurrent())return;
   if(result?.contract_version!=='leader-task-message.v1'||result.state!=='committed'||
      result.task_id!==task.id||result.kind!==kind||result.idempotency_key!==body.idempotency_key||
      !result.event_id||!['persisted','recipient_out_of_scope'].includes(result.in_app_state)||
      (result.in_app_state==='persisted'&&!result.message_id))
    throw Error('未能核实原请求回执。');
   localStorage.removeItem(slot(kind));
   attempts.delete(kind);
   if(instructionRoot)onInstructionComplete?.();
   if(kind==='supplemental_instruction'){localStorage.removeItem(draftSlot);input.value='';resetAttachmentDraft(attachments?.draft);attachmentBlocked=false;}
   if(result.in_app_state==='recipient_out_of_scope'){
    say('当前任务接收人不在本人试点范围，未生成员工站内消息。');
    return;
   }
   const push=result.push?.state;
   say(push==='accepted'?'外部推送已由平台受理，送达待核验。':
    push==='unknown'?'外部推送结果待确认。':
    push==='pending'||push==='sending'?'站内消息已记录，外部推送等待处理。':'站内消息已记录。');
   toast(kinds.find(([key])=>key===kind)[2]);
  }catch(error){
   if(!isCurrent())return;
   const definite=!querying&&error.status>=400&&error.status<500&&![408,429].includes(error.status);
   if(definite){
    try{localStorage.removeItem(slot(kind));attempts.delete(kind);}
    catch{storageFailed=true;}
    say(error.message);
    if(instructionRoot)modalFeedback.textContent=error.message;
   }else{
    if(instructionRoot)onInstructionComplete?.();
    say('结果待确认，请查询原请求。');
   }
  }finally{
   busy=false;
   if(isCurrent()){sync();attachments?.draft.draw?.();}
  }
 }
 for(const [kind,label] of kinds) {
  const button=node('button',label);button.className='adm-button '+(kind==='reminder'?'adm-button-primary':'adm-button-default');
  button.type='button';
  button.onclick=()=>{
   if(busy||!isCurrent()||(!active&&!attempts.has(kind)))return;
   if(kind==='reminder'||attempts.has(kind)){void send(kind);return;}
   onInstructionRequest?.();
  };
  buttons.set(kind,button);
  row.append(button);
 }
 function showInstruction(){
  modalFeedback.textContent='';
  if(attachments&&!attachmentRoot.firstChild)mountAttachmentPicker({root:attachmentRoot,...attachments,isCurrent,onChange:blocked=>{attachmentBlocked=blocked;sync();}});
  sync();
 }
 form.onsubmit=e=>{
  e.preventDefault();
  const content=input.value.trim();
  if(!content){modalFeedback.textContent='请输入补充指令。';input.focus();return;}
  void send('supplemental_instruction',content);
 };
 if(!active&&!attempts.size)return;
 root.append(row,feedback);
 if(instructionRoot){
  instructionRoot.replaceChildren(form);
  if(!attempts.has('supplemental_instruction')&&!storageFailed&&active)showInstruction();
  else{
   submit.hidden=true;input.readOnly=true;
   modalFeedback.textContent=storageFailed?'本机草稿无法核对。':attempts.has('supplemental_instruction')?'原指令待核对，请返回任务详情查询原请求。':'当前任务已不可发送补充指令。';
  }
 }
 sync();
}
