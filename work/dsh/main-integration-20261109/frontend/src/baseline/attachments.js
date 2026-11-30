/**
 * Legacy attachment transport and DOM controls hosted by formal task pages.
 * Uploads staged files, renders linked evidence, and manages photo previews.
 * Validate same-origin attachment links and release temporary object URLs when finished.
 */
const MiB=1024*1024;
/** Create a DOM element with optional text and styling. */
const node=(tag,text,cls)=>{
 const el=document.createElement(tag);
 if(text!==undefined)el.textContent=text;
 if(cls)el.className=cls;
 return el;
};
/** Return whether the filename or MIME type identifies HEIF or HEIC input. */
const heif=file=>/\.hei[cf]$/i.test(file.name)||/^image\/hei[cf](?:-sequence)?$/i.test(file.type);
/** Return whether the file is recognized as an image input. */
const photo=file=>heif(file)||file.type.startsWith('image/')||/\.(jpe?g|png|webp|gif|bmp|hei[cf])$/i.test(file.name);
/** Format byte size for attachment display. */
const sizeLabel=bytes=>bytes>=MiB?(bytes/MiB).toFixed(1)+' MiB':Math.max(1,Math.ceil(bytes/1024))+' KiB';
/** Create a non-submitting button bound to its action. */
function button(text,action){
 const el=node('button',text,'secondary');
 el.type='button';el.onclick=action;
 return el;
}

const errors={
 ATTACHMENT_TOO_LARGE:'附件超过单个文件上限。',ATTACHMENT_TOTAL_LIMIT:'附件合计大小超过上限。',
 ATTACHMENT_TYPE_UNSUPPORTED:'当前服务不支持此文件类型。',ATTACHMENT_HEIC_UNSUPPORTED:'当前服务未开放 HEIC / HEIF 自动处理。',
 ATTACHMENT_FORMAT_INVALID:'文件格式校验失败。',ATTACHMENT_IMAGE_LIMIT:'照片尺寸超出服务端限制。',
 ATTACHMENT_IMAGE_COMPRESSION_FAILED:'服务端无法压缩该照片，请更换文件。',
 ATTACHMENT_CONFLICT:'附件与原上传不一致，请移除后重新选择。',
 ATTACHMENT_ALREADY_LINKED:'此附件已关联到任务更新。',ATTACHMENT_NOT_FOUND:'附件已失效或不可访问。'
};
/** Create authenticated, role-scoped attachment operations and capability validation. */
export function attachmentTransport({role,fetcher=globalThis.fetch,csrf,onUnauthorized=/** Provide a no-op callback when the caller supplies no handler. */ ()=>{},current}){
 const base='/api/v1/'+role;
 /** Send an attachment request only while the account remains current. */
 async function request(path,method='GET',file){
  if(!current())throw Error('账号已变化。');
  const headers=method==='GET'?{}:{'X-CSRF-Token':csrf()};
  if(file){
   headers['Content-Type']=file.type||'application/octet-stream';
   headers['X-A1-Filename']=encodeURIComponent(file.name);
  }
  const res=await fetcher(base+path,{method,headers,body:file,credentials:'same-origin',signal:AbortSignal.timeout(45000)});
  if(!current())throw Error('账号已变化。');
  if(res.status===401)onUnauthorized();
  if(method==='DELETE'&&(res.ok||res.status===404))return;
  const data=await res.json().catch(/** Return null when the response body cannot be decoded as JSON. */ ()=>null);
  if(!res.ok){
   const code=data?.error?.code||data?.detail?.code||data?.detail;
   throw Object.assign(Error(errors[code]||'附件请求未完成（'+res.status+'）。'),{status:res.status});
  }
  return data;
 }
 /** Build the encoded task attachment endpoint. */
 const path=(task,id)=>'/tasks/'+encodeURIComponent(task)+'/attachments/'+encodeURIComponent(id);
 return {
  /** Read and validate enabled attachment limits before exposing upload controls. */
  async capabilities(){
   const v=await request('/attachments/capabilities');
   if(!v?.enabled)return null;
   const nums=['max_document_bytes','max_photo_input_bytes','max_files','max_total_input_bytes','max_photo_output_bytes','max_photo_edge'];
   if(!nums.every(/** Test the entry against the capabilities selection condition. */ k=>Number.isSafeInteger(v[k])&&v[k]>0)||!Array.isArray(v.allowed_extensions)||!v.allowed_extensions.length)return null;
   const types=v.allowed_extensions.filter(/** Test the entry against the capabilities selection condition. */ x=>typeof x==='string'&&/^\.?[a-z0-9]+$/i.test(x)).map(/** Build one derived entry for capabilities. */ x=>'.'+x.replace(/^\./,'').toLowerCase()).filter(/** Test the entry against the capabilities selection condition. */ type=>v.heic_supported===true||!/^\.hei[cf]$/.test(type));
   return {enabled:true,maxFile:v.max_document_bytes,maxPhoto:v.max_photo_input_bytes,maxCount:v.max_files,maxTotal:v.max_total_input_bytes,maxOutput:v.max_photo_output_bytes,maxEdge:v.max_photo_edge,types,heic:v.heic_supported===true};
  },
  /** Upload one staged feedback file with progress and verified completion state. */
  upload:(task,file,id)=>request(path(task,id),'PUT',file),
  /** Delete the staged attachment through the task-scoped transport. */
  remove:(task,id)=>request(path(task,id),'DELETE')
 };
}

/** Create a keyed attachment draft registry with object URL cleanup. */
export function createAttachmentDrafts(){
 const drafts=new Map();
 return {
  /** Return or initialize the attachment draft for a key. */
  get(key){
   if(!drafts.has(key))drafts.set(key,{entries:[],active:true,draw:null});
   return drafts.get(key);
  },
  /** Release matching draft object URLs and remove their registry entries. */
  clear(key){
   for(const [id,draft] of drafts){
    if(key!==undefined&&id!==key)continue;
    draft.active=false;
    for(const entry of draft.entries)if(entry.url)URL.revokeObjectURL(entry.url);
    drafts.delete(id);
   }
  }
 };
}

/** Return uploaded attachment identifiers, rejecting unfinished entries. */
export function attachmentIds(draft){
 if(!draft)return [];
 if(draft.entries.some(/** Test the entry against the attachmentIds selection condition. */ entry=>entry.phase!=='ready'))throw Error('请等待附件处理，或移除失败附件后再提交。');
 return draft.entries.map(/** Return the id field of this entry. */ entry=>entry.item.id);
}

/** Mount staged attachment controls using validated limits and caller transport. */
export function mountAttachmentPicker({root,draft,limits,upload,remove,isCurrent=/** Accept this value without additional validation. */ ()=>true,onChange=/** Provide a no-op callback when the caller supplies no handler. */ ()=>{}}){
 if(!limits?.enabled)return;
 const label=node('span','📎 添加附件','attachment-label'),tools=node('div',undefined,'attachment-tools');
 const list=node('ul',undefined,'attachment-items'),status=node('p',undefined,'attachment-status');
 status.setAttribute('role','status');
 root.classList.add('attachment-picker','attachments-picker');
 const accept=limits.types.join(',');
 const images=limits.types.filter(/** Test the entry against the mountAttachmentPicker selection condition. */ type=>/^\.(jpe?g|png|webp|gif|bmp|hei[cf])$/i.test(type)).join(',');
 /** Create a native file picker for the specified attachment types. */
 const choose=(text,types)=>{
  const input=node('input');input.type='file';input.accept=types;input.multiple=true;input.setAttribute('aria-label',text);
  const control=node('label',text,'upload-label attachment-native-picker');
  input.onchange=/** Queue the selected files after picker validation. */ ()=>{const files=[...input.files];input.value='';add(files);};
  control.append(input);tools.append(control);
  return input;
 };
 const buttons=[choose('选择照片',images||accept),choose('选择文件',accept)];
 root.append(label,tools,node('small','支持格式：'+limits.types.map(/** Build one derived entry for mountAttachmentPicker. */ type=>type.replace(/^\./,'').toUpperCase()).join('、'),'attachment-formats'),node('small',limits.maxCount+' 个以内 · 文档 '+sizeLabel(limits.maxFile)+' / 照片 '+sizeLabel(limits.maxPhoto)+' · 合计 '+sizeLabel(limits.maxTotal)+' · 照片由服务端压缩至 '+limits.maxEdge+'px / '+sizeLabel(limits.maxOutput)+' 以内'+(limits.heic?' · HEIC / HEIF 自动转 JPEG':' · 当前未开放 HEIC / HEIF 自动处理'), 'attachment-limit'),status,list);
 /** Return whether this draft is current, active, and unlocked. */
 const enabled=()=>draft.active&&isCurrent()&&!draft.locked;
 /** Ask the active attachment draft to redraw its controls. */
 const rerender=()=>draft.draw?.();
 /** Render attachment rows and synchronize upload, removal, and locked controls. */
 function draw(){
  if(!root.isConnected||!draft.active)return;
  for(const control of buttons)control.disabled=!enabled()||draft.entries.length>=limits.maxCount;
  list.replaceChildren();
  for(const entry of draft.entries){
   const row=node('li',undefined,'attachment-row attachment-chip');
   if(entry.url){
    const image=node('img');image.src=entry.url;image.alt='';image.className='attachment-thumb';image.onerror=/** Replace the failed image preview with its fallback label. */ ()=>image.replaceWith(node('span',heif(entry.file)?'HEIC':'照片','attachment-icon'));row.append(image);
   }else row.append(node('span',(entry.file.name.split('.').pop()||'文件').slice(0,5).toUpperCase(),'attachment-icon'));
   const text=node('span',undefined,'attachment-text');
   text.append(node('strong',entry.item?.filename||entry.file.name),
    node('small',[sizeLabel(entry.item?.byte_size??entry.file.size),{pending:heif(entry.file)?'正在上传并自动转 JPEG…':'上传及处理中…',ready:heif(entry.file)&&entry.item?.media_type==='image/jpeg'?'已转为 JPEG':'已上传',failed:entry.error,removing:'正在移除…'}[entry.phase]].join(' · ')));
   row.append(text);
   if(entry.phase==='failed'){const retry=button('重试',/** Run the selected operation using its existing request guards. */ ()=>send(entry));retry.disabled=!enabled();row.append(retry);}
   if(entry.phase!=='pending'&&entry.phase!=='removing'){
    const discard=button('移除',/** Delete the staged attachment and release its local preview. */ ()=>discardEntry(entry));discard.disabled=!enabled();row.append(discard);
   }
   list.append(row);
  }
  onChange(draft.entries.some(/** Test the entry against the draw selection condition. */ entry=>entry.phase!=='ready'));
 }
 /** Upload the staged file with its original key and validate the returned attachment receipt. */
 async function send(entry){
  if(!enabled())return;
  entry.phase='pending';rerender();
  try{
   const item=await upload(entry.file,entry.key);
   if(!draft.active)return;
   if(!item||item.id!==entry.key||!Number.isSafeInteger(item.byte_size)||item.byte_size<1)throw Error('附件回执无法核实。');
   entry.item=item;entry.phase='ready';
  }catch(error){entry.phase='failed';entry.error=error.message||'上传失败';}
  rerender();
 }
 /** Validate selected files against enabled upload limits and queue accepted entries. */
 function add(files){
  if(!enabled())return;
  status.textContent='';
  for(const file of files){
   if(heif(file)&&!limits.heic){status.textContent=errors.ATTACHMENT_HEIC_UNSUPPORTED;continue;}
   const max=photo(file)?limits.maxPhoto:limits.maxFile;
   if(!file.size||file.size>max){status.textContent='附件为空或超过单个文件上限。';continue;}
   if(!limits.types.some(/** Test the entry against the add selection condition. */ type=>type===file.type||type.startsWith('.')&&file.name.toLowerCase().endsWith(type.toLowerCase()))){
    status.textContent='当前服务不支持此附件类型。';continue;
   }
   const used=draft.entries.reduce(/** Accumulate the next contribution to the computed total. */ (sum,entry)=>sum+entry.file.size,0);
   if(draft.entries.length>=limits.maxCount||used+file.size>limits.maxTotal){status.textContent='已达附件数量或总大小上限。';break;}
   const entry={file,key:crypto.randomUUID(),phase:'pending'};
   if(photo(file))entry.url=URL.createObjectURL(file);
   draft.entries.push(entry);void send(entry);
  }
  rerender();
 }
 /** Remove a staged attachment before removing its local entry and preview URL. */
 async function discardEntry(entry){
  if(!enabled())return;
  if(remove){
   const prior=entry.phase;entry.phase='removing';rerender();
   try{await remove(entry.key);}catch(error){entry.phase=prior;status.textContent=error.message||'移除失败，请重试。';rerender();return;}
  }
  if(!draft.active)return;
  if(entry.url)URL.revokeObjectURL(entry.url);
  draft.entries=draft.entries.filter(/** Test the entry against the discardEntry selection condition. */ item=>item!==entry);rerender();
 }
 draft.draw=draw;
 queueMicrotask(draw);
}

/** Accept only a same-origin attachment endpoint matching the expected identifier. */
function localUrl(value,id){
 if(typeof value!=='string'||!/^\/api\/v1\/(leader|employee)\/tasks\/[^/?#]+\/attachments\/[0-9a-f-]+$/i.test(value)||value.split('/').at(-1)!==id)return null;
 return new URL(value,location.origin).href;
}
/** Render validated attachment links with supported photo previews. */
export function renderAttachments(root,items,{title,source=false}={}){
 if(!Array.isArray(items)||!items.length)return;
 const list=node('ul',undefined,'attachment-items attachment-linked');
 for(const item of items){
  const url=localUrl(item.download_url,item.id),preview=typeof item.media_type==='string'&&/^image\/(jpeg|png|webp|gif)$/.test(item.media_type);
  if(!url||typeof item.filename!=='string')continue;
  const row=node('li',undefined,'attachment-row file-link');
  if(preview){
   const image=node('img');image.alt='';image.className='attachment-thumb';image.loading='lazy';
   const view=button('',/** Open the selected attachment photo preview. */ ()=>showPhoto(url,item.filename));
   view.className='attachment-preview';view.setAttribute('aria-label','预览 '+item.filename);
   view.append(image);row.append(view);
   queueMicrotask(/** Read and validate the photo response before previewing it. */ ()=>{void photoBlob(url).then(/** Process the settled asynchronous result for renderAttachments. */ blob=>{
    if(!image.isConnected)return;
    const objectUrl=URL.createObjectURL(blob);
    image.onload=image.onerror=/** Release the temporary preview URL. */ ()=>URL.revokeObjectURL(objectUrl);
    image.src=objectUrl;
   }).catch(/** Handle a rejected operation in renderAttachments. */ ()=>{view.textContent='照片';});});
  }else row.append(node('span',(item.filename.split('.').pop()||'文件').slice(0,5).toUpperCase(),'attachment-icon'));
  const text=node('span',undefined,'attachment-text');
  text.append(node('strong',item.filename));
  const labels=[Number.isFinite(item.byte_size)?sizeLabel(item.byte_size):'',source?sourceLabel(item.event_type):''].filter(Boolean);
  if(labels.length)text.append(node('small',labels.join(' · ')));
  const download=node('a','下载');download.href=url;download.download='';
  row.append(text,download);list.append(row);
 }
 if(!list.children.length)return;
 if(title)root.append(node('h3',title));
 root.append(list);
}

/** Return the display label for the attachment source event. */
function sourceLabel(type){
 return ({progress:'进度',submission:'提交验收',submitted:'提交验收',instruction:'指令',supplemental_instruction:'指令',review:'验收',accepted:'验收通过',returned:'验收退回'})[type]||'任务更新';
}
/** Group attachment evidence by source event for display. */
export function renderAttachmentSummary(root,items){
 if(!Array.isArray(items)||!items.length)return;
 const groups=new Map();
 for(const item of items){
  if(typeof item.event_id!=='string'||!item.event_id)continue;
  const key=item.event_type+':'+item.event_id;
  if(!groups.has(key))groups.set(key,[]);
  groups.get(key).push(item);
 }
 if(!groups.size)return;
 const section=node('section',undefined,'attachment-summary');
 section.append(node('h3','任务附件'));
 for(const group of groups.values()){
  const first=group[0],date=Date.parse(first.attached_at||first.uploaded_at);
  const time=Number.isFinite(date)?new Date(date).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'}):'';
  renderAttachments(section,group,{title:[sourceLabel(first.event_type),time].filter(Boolean).join(' · ')});
 }
 root.append(section);
}
/** Fetch a supported image with a bounded wait and validate its content type. */
async function photoBlob(url){
 const response=await fetch(url,{credentials:'same-origin',signal:AbortSignal.timeout(15000)});
 if(!response.ok||!/^image\/(jpeg|png|webp|gif)$/.test(response.headers.get('Content-Type')?.split(';')[0]||''))throw Error('照片暂不可预览。');
 return response.blob();
}
/** Open a photo dialog and release its object URL when the dialog closes. */
function showPhoto(url,filename){
 const dialog=node('dialog',undefined,'attachment-photo-dialog');
 const close=button('关闭',/** Close the current dialog or resource. */ ()=>dialog.close());
 const status=node('p','正在读取照片…');
 status.setAttribute('role','status');
 let objectUrl;
 dialog.setAttribute('aria-label',filename);
 dialog.append(close,status);document.body.append(dialog);
 dialog.addEventListener('close',/** Handle the registered browser event for showPhoto. */ ()=>{if(objectUrl)URL.revokeObjectURL(objectUrl);dialog.remove();},{once:true});
 dialog.showModal();
 void photoBlob(url).then(/** Process the settled asynchronous result for showPhoto. */ blob=>{
  if(!dialog.open)return;
  objectUrl=URL.createObjectURL(blob);
  const image=node('img');image.src=objectUrl;image.alt=filename;status.replaceWith(image);
 }).catch(/** Handle a rejected operation in showPhoto. */ error=>{status.textContent=error.message;});
}

/** Validate a bounded list of distinct UUID attachment identifiers. */
export function validAttachmentIds(ids){
 return Array.isArray(ids)&&ids.length<=9&&new Set(ids).size===ids.length&&
  ids.every(/** Test the entry against the validAttachmentIds selection condition. */ id=>typeof id==='string'&&/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id));
}
/** Release preview URLs and empty the local attachment draft. */
export function resetAttachmentDraft(draft){
 if(!draft)return;
 for(const entry of draft.entries)if(entry.url)URL.revokeObjectURL(entry.url);
 draft.entries=[];
}
/** Select attachments linked to the supplied event or its explicit identifiers. */
export function attachmentsForEvent(items,entry){
 if(!Array.isArray(items))return [];
 const ids=Array.isArray(entry?.attachment_ids)?new Set(entry.attachment_ids):null;
 return ids?items.filter(/** Test the entry against the attachmentsForEvent selection condition. */ item=>ids.has(item.id)):typeof entry?.event_id==='string'?items.filter(/** Test the entry against the attachmentsForEvent selection condition. */ item=>item.event_id===entry.event_id):[];
}

/** Close any open attachment photo dialogs. */
export function closeAttachmentPreviews(){
 for(const dialog of document.querySelectorAll('.attachment-photo-dialog[open]'))dialog.close();
}
