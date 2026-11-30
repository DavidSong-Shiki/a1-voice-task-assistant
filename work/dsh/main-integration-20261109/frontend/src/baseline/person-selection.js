/**
 * Legacy recipient ambiguity form hosted by formal recording detail.
 * Saves the selected candidate with recording, selection, and action versions.
 * An uncertain submission stays locked until current state can be checked.
 */
// Server-authoritative employee choice. Read/clear notification never resolves it.
/** Render candidate selection with version-bound submission and uncertain-result recovery. */
export function renderPersonSelection({root,detail,api,isCurrent,onApplied,onRefresh,onAuthError,attempts}) {
 /** Create a DOM element with optional text and styling. */
 const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
 root.replaceChildren();
 const status=node('p',detail.state==='applied'&&detail.dispatched?'已完成员工选择':'待选择员工 · 尚未下派','record-status review');root.append(status);
 const quote=node('blockquote',undefined,'record-quote'),text=detail.original_text||'未提供原始指令',at=detail.mention?text.indexOf(detail.mention):-1;
 quote.append(node('small','你说的'));
 if(at<0)quote.append(document.createTextNode(text));
 else quote.append(document.createTextNode(text.slice(0,at)),node('mark',detail.mention),document.createTextNode(text.slice(at+detail.mention.length)));
 root.append(quote);
 const feedback=node('p','请选择确认的员工后提交。','meta');feedback.setAttribute('role','status');root.append(feedback);
 const refresh=node('button','刷新选择状态','record-link');refresh.type='button';refresh.onclick=onRefresh;
 if(detail.stale||detail.state!=='pending'){
  feedback.textContent=detail.stale?'员工名单或指令已变化，原候选已失效；请核对录音指令。':detail.state==='applied'?'工作台结果以服务端记录为准。':'本次选择已结束，请查看录音的当前指令。';root.append(refresh);return;
 }
 const candidates=Array.isArray(detail.candidates)?detail.candidates:[];
 if(!candidates.length){feedback.textContent='暂无可确认的员工候选，尚未下派。请核对录音或刷新。';root.append(refresh);return;}
 if(detail.blocked_code){
  feedback.textContent=detail.blocked_code==='DEADLINE_UNRESOLVED'?'请先在录音指令中明确截止时间。以下为员工候选，尚未下派。':'指令仍需核对，尚未下派。';
  const list=node('ul');
  for(const candidate of candidates){
   const departments=candidate.departments?.map(/** Return the name field of this entry. */ department=>department.name).join('；')||candidate.department;
   list.append(node('li',(candidate.name||'姓名未提供')+(departments?' · '+departments:'')));
  }
  root.append(list,refresh);return;
 }
 const form=node('form'),fieldset=node('fieldset'),legend=node('legend','选择接收人','record-visually-hidden');fieldset.append(legend);
 let selected=null;const radios=[];
 for(const c of candidates){
  if(typeof c.id!=='string'||!c.id)continue;
  const label=node('label',undefined,'person-choice person-row'),radio=node('input');radio.type='radio';radio.name='person-choice person-row';radio.value=c.id;
  const caption=node('span');caption.append(node('strong',(c.departments?.length?c.departments.map(/** Build one derived entry for renderPersonSelection. */ d=>(d.path?.length?d.path.map(/** Return the name field of this entry. */ p=>p.name):[d.name]).join(' / ')).join('；'):c.department||'部门未提供'),'person-dept'),node('span',c.name||'姓名未提供','person-name'));
  radio.onchange=/** Run the confirmed removal action. */ ()=>{selected=c.id;submit.disabled=false;
   for(const other of radios)other.parentElement.classList.remove('is-selected');
   label.classList.add('is-selected');
  };radios.push(radio);label.append(radio,caption);fieldset.append(label);
 }
 const submit=node('button','确认并下派','formal-primary');submit.type='submit';submit.disabled=true;
 const retry=node('button','核对原提交','secondary');retry.type='button';retry.hidden=true;
 form.append(fieldset,submit,retry);root.append(form,refresh);
 const id=detail.recording_id;let locked=false;
 const valid=Number.isSafeInteger(detail.recording_version)&&Number.isSafeInteger(detail.selection_version)&&typeof detail.roster_revision==='string'&&!!detail.roster_revision&&typeof detail.action_id==='string'&&!!detail.action_id&&(detail.formal_directory!==true||Number.isSafeInteger(detail.authorization_revision));
 if(!valid){fieldset.disabled=true;feedback.textContent='选择版本不完整，请刷新后核对。';submit.disabled=true;return;}
 /** Lock candidate edits while the original submission outcome remains unknown. */
 function uncertain(){fieldset.disabled=true;submit.disabled=true;retry.hidden=false;feedback.textContent='提交结果尚未确认，尚不能显示已下派。可读取当前状态，原请求保持待核对。';}
 if(attempts.has(id))uncertain();
 /** Submit a permitted candidate with its bound versions and preserve uncertain attempts. */
 async function send(replay){
  if(locked||!isCurrent())return;
  let attempt=attempts.get(id);
  if(!replay){
   if(attempt||!selected||!candidates.some(/** Test the entry against the send selection condition. */ c=>c.id===selected))return;
   attempt={body:{idempotency_key:crypto.randomUUID(),recording_version:detail.recording_version,selection_version:detail.selection_version,roster_revision:detail.roster_revision,action_id:detail.action_id,candidate_id:selected,...(detail.formal_directory===true?{authorization_revision:detail.authorization_revision}:{})}};
   attempts.set(id,attempt);
  }else if(!attempt)return;
  if(attempt.busy)return;
  attempt.busy=true;
  const controller=new AbortController(),timeout=setTimeout(/** Abort the operation when cancellation or timeout occurs. */ ()=>controller.abort(),5000);
  locked=true;fieldset.disabled=true;submit.disabled=true;retry.disabled=true;refresh.disabled=true;feedback.textContent='正在确认员工与工作台结果…';
  try{
   const result=await api('/api/v1/leader/person-selections/'+encodeURIComponent(id)+'/select',attempt.body,{signal:controller.signal});
   if(!isCurrent())return;
   if(result.selection?.state!=='applied'||result.selection?.dispatched!==true||!Array.isArray(result.resources)||!result.resources.length||result.resources.some(/** Test the entry against the send selection condition. */ r=>typeof r.resource_id!=='string'||!r.resource_id))throw Error('工作台下派结果无法核实');
   attempts.delete(id);root.replaceChildren(node('p','已下派到工作台'+(result.simulation===true?'（合成演练）':''),'badge'));
   for(const resource of result.resources)root.append(node('p',(resource.title||'工作台任务')+' · ID：'+resource.resource_id,'meta'));
   onApplied(result);
  }catch(error){
   if(!isCurrent())return;
   if(error.status===401){onAuthError();return;}
   if(error.status===403){attempts.delete(id);form.remove();feedback.textContent='当前无权提交此人员选择，尚未下派。';return;}
   if(error.status===409||error.status===404){attempts.delete(id);form.replaceChildren();retry.hidden=true;feedback.textContent='员工、名单或指令状态已变化，尚未下派。请刷新后重新核对。';}
   else uncertain();
  }finally{clearTimeout(timeout);attempt.busy=false;locked=false;if(isCurrent()){retry.disabled=false;refresh.disabled=false;}}
 }
 form.onsubmit=/** Run the selected operation using its existing request guards. */ e=>{e.preventDefault();send(false);};retry.textContent='读取当前选择状态';retry.onclick=/** Request a fresh read of the current record. */ ()=>{if(!locked&&isCurrent())onRefresh();};
}
