import {Fragment,useEffect,useRef,useState} from 'react';
import {CheckCircle2,FileText,Image,MessageSquareWarning,Trash2,Video,X} from 'lucide-react';
import {Popup} from './AccessiblePopup';
import {ApiError,csrf,type FormalApi} from './formal-api';
import './feedback.css';

type Kind='photo'|'video'|'document';
export type FeedbackCapabilities={max_files:number;max_videos:number;max_total_bytes:number;photo_bytes:number;document_bytes:number;video_bytes:number;extensions:Record<Kind,string[]>;text_max:number};
type Entry={id:string;file:File;kind:Kind;url?:string;phase:'uploading'|'ready'|'failed'|'deleting'|'delete-failed';staged?:boolean;progress:number;error?:string};
type RecordItem={id:string;text:string;status:'open'|'resolved';submitted_at:string;admin_note:string|null;files:{id:string;filename:string;kind:Kind;byte_size:number}[]};
const base='/api/v1/feedback';
const messages:Record<string,string>={
 FEEDBACK_FILE_TYPE_UNSUPPORTED:'不支持此文件类型，请选择图片、指定格式的视频或文档。',
 FEEDBACK_FILE_TOO_LARGE:'文件超过大小上限，请压缩或更换文件。',
 FEEDBACK_FILE_INVALID:'文件内容或格式无效，请更换文件。',
 FEEDBACK_UPLOAD_TIMEOUT:'上传超时，请检查网络后重试。',
 FEEDBACK_STORAGE_FULL:'反馈存储空间已满，请联系管理员。',
 FEEDBACK_FILE_CONFLICT:'此文件与原上传不一致，请删除后重新选择。',
 IDEMPOTENCY_CONFLICT:'本次提交内容与原提交不一致，请先查看我的反馈核对。',
 FEEDBACK_EMPTY:'请填写问题描述或上传至少一个附件。',
};
export type FeedbackPayload={idempotency_key:string;text:string;file_ids:string[];context:{page:string;user_agent:string;app_version:string}};
export type FeedbackPending={key:string;payload:FeedbackPayload};
const pendingStorageKey='a1:feedback-pending';
export function classifyFeedbackError(error:unknown):'unknown'|'rejected'|'retryable'{
 const {status,code}=(error??{}) as {status?:number;code?:string};
 if(status===409&&code==='IDEMPOTENCY_CONFLICT')return 'retryable';
 if(status&&status>=400&&status<500&&status!==408&&status!==429)return 'rejected';
 return 'unknown';
}
export function readFeedbackPending(storage:Pick<Storage,'getItem'>):FeedbackPending|null{
 try{
  const value=JSON.parse(storage.getItem(pendingStorageKey)??'null'),p=value?.payload;
  if(typeof value?.key!=='string'||value.key.length<8||value.key.length>80||p?.idempotency_key!==value.key||typeof p.text!=='string'||!Array.isArray(p.file_ids)||!p.file_ids.every((id:unknown)=>typeof id==='string')||!p.context||!['page','user_agent','app_version'].every(k=>typeof p.context[k]==='string'))return null;
  return value;
 }catch{return null;}
}
export function writeFeedbackPending(storage:Pick<Storage,'setItem'|'removeItem'>,value:FeedbackPending|null){
 if(value)storage.setItem(pendingStorageKey,JSON.stringify(value));else storage.removeItem(pendingStorageKey);
}
export function feedbackError(error:unknown):string {
 const value=error as {code?:string;message?:string};
 return messages[value?.code??'']||value?.message||'请求未完成，请检查网络后重试。';
}
export function parseFeedbackSearch(search:string){
 const params=new URLSearchParams(search),open=params.get('feedback')==='1';
 if(open)params.delete('feedback');
 const remaining=params.toString();
 return {open,search:remaining?'?'+remaining:''};
}
export function checkFeedbackFile(file:{name:string;size:number},entries:{kind:Kind;size:number}[],limits:FeedbackCapabilities):{kind?:Kind;error?:string}{
 const ext=file.name.split('.').pop()?.toLowerCase()??'';
 const kind=(['photo','video','document'] as Kind[]).find(k=>limits.extensions[k].some(e=>e.replace(/^\./,'').toLowerCase()===ext));
 if(!kind)return {error:messages.FEEDBACK_FILE_TYPE_UNSUPPORTED};
 if(entries.length>=limits.max_files)return {error:`一次最多添加 ${limits.max_files} 个附件，请先删除部分附件。`};
 if(kind==='video'&&entries.filter(e=>e.kind==='video').length>=limits.max_videos)return {error:`一次最多添加 ${limits.max_videos} 个视频，请先删除部分视频。`};
 if(file.size<=0)return {error:messages.FEEDBACK_FILE_INVALID};
 if(file.size>limits[`${kind}_bytes`])return {error:messages.FEEDBACK_FILE_TOO_LARGE};
 if(file.size+entries.reduce((sum,e)=>sum+e.size,0)>limits.max_total_bytes)return {error:'附件合计超过大小上限，请先删除部分附件。'};
 return {kind};
}
const sizeLabel=(bytes:number)=>bytes>=1024*1024?`${(bytes/1024/1024).toFixed(1)} MB`:`${Math.max(1,Math.ceil(bytes/1024))} KB`;
export default function Feedback({api,onClose}:{api:FormalApi;onClose:()=>void}){
 const [tab,setTab]=useState<'compose'|'mine'>('compose');
 const [limits,setLimits]=useState<FeedbackCapabilities>();
 const [text,setText]=useState('');const [entries,setEntries]=useState<Entry[]>([]);
 const [error,setError]=useState('');const [busy,setBusy]=useState(false);const [success,setSuccess]=useState(false);
 const [items,setItems]=useState<RecordItem[]>([]);const [cursor,setCursor]=useState<string|null>(null);
 const [listBusy,setListBusy]=useState(false);const [listError,setListError]=useState('');
 const [recovered,setRecovered]=useState(()=>readFeedbackPending(sessionStorage));
 const [notice,setNotice]=useState('');
 const active=useRef(true),files=useRef<Entry[]>([]),requests=useRef(new Map<string,XMLHttpRequest>());
 const submitting=useRef(false),loadingList=useRef(false);
 const payload=useRef<FeedbackPayload|undefined>(recovered?.payload);
 const submitController=useRef<AbortController>();
 const guardedHistory=useRef(false);
 const [locked,setLocked]=useState(Boolean(recovered));
 const update=(next:Entry[])=>{files.current=next;setEntries(next);};
 const patch=(id:string,change:Partial<Entry>)=>{if(active.current&&api.current)update(files.current.map(e=>e.id===id?{...e,...change}:e));};
 async function capabilities(){
  setError('');try{const value=await api.api<FeedbackCapabilities>(base+'/capabilities');if(active.current)setLimits(value);}catch(e){if(active.current)setError(feedbackError(e));}
 }
 useEffect(()=>{
  active.current=true;const query=parseFeedbackSearch(location.search);
  if(query.open)history.replaceState(history.state,'',location.pathname+query.search+location.hash);
  void capabilities();
  const url=location.href,state=history.state;
  const guardBack=(event:PopStateEvent)=>{
   if(submitting.current){event.stopImmediatePropagation();history.pushState(state,'',url);setNotice('正在提交，请稍候');}
   else if(guardedHistory.current){event.stopImmediatePropagation();guardedHistory.current=false;onClose();}
  };
  const guardEdge=(event:TouchEvent)=>{if(submitting.current&&event.touches[0]?.clientX<=24){event.stopImmediatePropagation();setNotice('正在提交，请稍候');}};
  const guardUnload=(event:BeforeUnloadEvent)=>{if(submitting.current){event.preventDefault();event.returnValue='';}};
  window.addEventListener('popstate',guardBack,true);window.addEventListener('touchstart',guardEdge,{capture:true,passive:true});window.addEventListener('beforeunload',guardUnload);
  return()=>{
   active.current=false;submitController.current?.abort();
   window.removeEventListener('popstate',guardBack,true);window.removeEventListener('touchstart',guardEdge,true);window.removeEventListener('beforeunload',guardUnload);
   for(const xhr of requests.current.values())xhr.abort();
   for(const entry of files.current){if(entry.staged&&!payload.current?.file_ids.includes(entry.id))discardFile(entry.id);if(entry.url)URL.revokeObjectURL(entry.url);}
  };
 },[api]);
 async function loadMine(append=false){
  if(loadingList.current)return;loadingList.current=true;setListBusy(true);setListError('');
  try{const data=await api.api<{items:RecordItem[];next_cursor:string|null}>(base+'/mine'+(append&&cursor?'?cursor='+encodeURIComponent(cursor):''));if(active.current){setItems(old=>append?[...old,...data.items]:data.items);setCursor(data.next_cursor);}}
  catch(e){if(active.current)setListError(feedbackError(e));}finally{loadingList.current=false;if(active.current)setListBusy(false);}
 }
 const close=()=>{if(submitting.current){setNotice('正在提交，请稍候');return;}if(guardedHistory.current){guardedHistory.current=false;history.back();}onClose();};
 function discardFile(id:string){void fetch(base+'/files/'+encodeURIComponent(id),{method:'DELETE',credentials:'same-origin',keepalive:true,headers:{'X-CSRF-Token':csrf()}}).catch(()=>{});}
 const showMine=()=>{if(submitting.current){setNotice('正在提交，请稍候');return;}setTab('mine');void loadMine();};
 function abandon(){
  try{writeFeedbackPending(sessionStorage,null);}catch{setError('无法清除待确认记录，请检查浏览器存储设置。');return;}
  for(const id of payload.current?.file_ids??[])discardFile(id);
  payload.current=undefined;setRecovered(null);setLocked(false);setError('');
 }

 function upload(entry:Entry){
  if(!api.current||requests.current.has(entry.id))return;
  patch(entry.id,{phase:'uploading',progress:0,error:undefined});
  const xhr=new XMLHttpRequest();requests.current.set(entry.id,xhr);
  xhr.open('PUT',base+'/files/'+encodeURIComponent(entry.id));xhr.timeout=600000;xhr.withCredentials=true;
  xhr.setRequestHeader('X-CSRF-Token',csrf());xhr.setRequestHeader('X-A1-Filename',encodeURIComponent(entry.file.name));xhr.setRequestHeader('Content-Type',entry.file.type||'application/octet-stream');
  xhr.upload.onprogress=event=>{if(event.lengthComputable)patch(entry.id,{progress:Math.round(event.loaded/event.total*100)});};
  xhr.onload=()=>{
   requests.current.delete(entry.id);
   let data;try{data=JSON.parse(xhr.responseText);}catch{data=null;}
   if(xhr.status>=200&&xhr.status<300&&data?.id===entry.id&&data?.state==='staged')patch(entry.id,{phase:'ready',staged:true,progress:100});
   else{const code=data?.error?.code??data?.detail?.code??data?.detail;patch(entry.id,{phase:'failed',error:feedbackError({code,message:xhr.status===401?'会话已失效，请重新登录。':'上传未完成，请重试。'})});}
  };
  xhr.onerror=()=>{requests.current.delete(entry.id);patch(entry.id,{phase:'failed',error:'网络连接失败，请检查网络后重试。'});};
  xhr.ontimeout=()=>{requests.current.delete(entry.id);patch(entry.id,{phase:'failed',error:messages.FEEDBACK_UPLOAD_TIMEOUT});};
  xhr.onabort=()=>{requests.current.delete(entry.id);};xhr.send(entry.file);
 }
 function select(selected:FileList|null){
  if(!selected||!limits||locked)return;const errors:string[]=[];
  for(const file of Array.from(selected)){
   const result=checkFeedbackFile(file,files.current.map(e=>({kind:e.kind,size:e.file.size})),limits);
   if(!result.kind){errors.push(file.name+'：'+result.error);continue;}
   const entry:Entry={id:crypto.randomUUID(),file,kind:result.kind,phase:'uploading',progress:0,url:result.kind==='photo'?URL.createObjectURL(file):undefined};
   update([...files.current,entry]);upload(entry);
  }setError(errors.join('\n'));
 }
 async function remove(entry:Entry){
  if(locked)return;
  requests.current.get(entry.id)?.abort();
  const localRemove=()=>{if(active.current){if(entry.url)URL.revokeObjectURL(entry.url);update(files.current.filter(e=>e.id!==entry.id));}};
  if(!entry.staged&&entry.phase!=='delete-failed'){localRemove();return;}
  patch(entry.id,{phase:'deleting',error:undefined});
  try{await api.json(base+'/files/'+encodeURIComponent(entry.id),{method:'DELETE',headers:{'X-CSRF-Token':csrf()}});localRemove();}
  catch(e){if((e as {status?:number})?.status===404)localRemove();else patch(entry.id,{phase:'delete-failed',error:'删除失败，点重试'});}
 }
 const uploading=entries.some(e=>e.phase==='uploading'||e.phase==='deleting');
 const canSubmit=!busy&&!uploading&&(Boolean(payload.current)||text.trim().length>0||entries.some(e=>e.phase==='ready'));
 async function submit(){
  if(!canSubmit||submitting.current||!api.current)return;
  const next=payload.current??{idempotency_key:crypto.randomUUID(),text:text.trim(),file_ids:entries.filter(e=>e.phase==='ready').map(e=>e.id),context:{page:(location.pathname+location.hash).slice(0,200),user_agent:navigator.userAgent.slice(0,300),app_version:'app'}};
  try{writeFeedbackPending(sessionStorage,{key:next.idempotency_key,payload:next});}
  catch{setError('无法保存提交凭据，请检查浏览器存储设置后再提交。');return;}
  // A same-document entry lets browser Back be guarded before it could unload the app.
  if(!guardedHistory.current){history.pushState(history.state,'',location.href);guardedHistory.current=true;}
  payload.current=next;submitting.current=true;setBusy(true);setError('');setNotice('');setLocked(true);
  const controller=new AbortController();submitController.current=controller;
  let timer:ReturnType<typeof setTimeout>|undefined;
  try{
   // FormalApi.request has a fixed 20 s timeout; feedback needs a 30 s deadline including the response body.
   await Promise.race([
    (async()=>{
     const response=await fetch(base,{method:'POST',credentials:'same-origin',cache:'no-store',redirect:'error',signal:controller.signal,headers:{'Content-Type':'application/json','X-CSRF-Token':csrf()},body:JSON.stringify(next)});
     const data=await response.json().catch(()=>null);
     if(!response.ok){const code=data?.error?.code??data?.detail?.code??data?.detail;throw new ApiError(response.status,typeof code==='string'?code:'REQUEST_FAILED','提交未完成，请检查内容后重试。');}
     if(!data?.id)throw Error('服务端返回无法核对');
    })(),
    new Promise<never>((_,reject)=>{timer=setTimeout(()=>{controller.abort();reject(Error('提交超时'));},30000);}),
   ]);
   writeFeedbackPending(sessionStorage,null);payload.current=undefined;
   // These files are linked now and must never be deleted by unmount cleanup.
   files.current=files.current.map(entry=>next.file_ids.includes(entry.id)?{...entry,staged:false}:entry);
   if(active.current){setRecovered(null);setSuccess(true);}
  }catch(e){
   if(classifyFeedbackError(e)==='rejected'){
    try{writeFeedbackPending(sessionStorage,null);payload.current=undefined;if(active.current){setRecovered(null);setLocked(false);setText(next.text);setError(feedbackError(e));}}
    catch{if(active.current)setError('提交结果未确认：无法清除提交凭据，请稍后再次提交。');}
   }else if(active.current)setError('提交结果未确认，可能是网络中断或服务繁忙。请点“再次提交”，不会重复提交。');
  }finally{clearTimeout(timer);submitting.current=false;submitController.current=undefined;if(active.current){setBusy(false);setNotice('');}}
 }
 return <Popup visible position="bottom" bodyClassName="sheet-popup feedback-popup" onMaskClick={close} destroyOnClose>
  <div className="modal-shell feedback-shell">
   <header className="modal-head"><div><h2>反馈问题</h2><p className="feedback-subtitle">管理员会在管理中心看到，并在这里回复处理结果</p></div><button className="icon-button" aria-label="关闭反馈问题" onClick={close}><X size={21} aria-hidden="true"/></button></header>
   {!recovered&&<div className="feedback-tabs" role="tablist" aria-label="反馈视图" onKeyDown={event=>{
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();
    if(submitting.current){setNotice('正在提交，请稍候');return;}
    const next=event.key==='Home'?'compose':event.key==='End'?'mine':tab==='compose'?'mine':'compose';
    if(next==='mine')showMine();else setTab('compose');document.getElementById('feedback-tab-'+next)?.focus();
   }}><button id="feedback-tab-compose" role="tab" aria-controls="feedback-panel" aria-selected={tab==='compose'} tabIndex={tab==='compose'?0:-1} onClick={()=>{if(submitting.current)setNotice('正在提交，请稍候');else setTab('compose');}}>提交反馈</button><button id="feedback-tab-mine" role="tab" aria-controls="feedback-panel" aria-selected={tab==='mine'} tabIndex={tab==='mine'?0:-1} onClick={showMine}>我的反馈</button></div>}
   {notice&&<p className="feedback-notice" role="status">{notice}</p>}
   <div id="feedback-panel" role={recovered?undefined:"tabpanel"} aria-labelledby={recovered?undefined:"feedback-tab-"+tab} className="modal-content feedback-content">
    {recovered?<div className="feedback-recovery"><h3>上次提交结果未确认</h3><p>将使用上次的同一内容再次提交，避免重复反馈。</p><p className="feedback-preview">{recovered.payload.text||'仅附件反馈'} · {recovered.payload.file_ids.length} 个附件</p>{error&&<p className="feedback-error" role="alert">{error}</p>}<button className="feedback-button feedback-primary" disabled={busy} onClick={()=>void submit()}>{busy?'正在提交…':'再次提交（同一内容）'}</button><button className="feedback-button" disabled={busy} onClick={abandon}>放弃</button></div>:tab==='mine'?<div className="feedback-list" aria-busy={listBusy}>
     {listError&&<p className="feedback-error" role="alert">{listError} <button onClick={()=>void loadMine()}>重新加载</button></p>}
     {!listError&&!listBusy&&!items.length&&<div className="feedback-empty"><MessageSquareWarning size={32} aria-hidden="true"/><p>还没有反馈记录</p></div>}
     {items.map(item=><article className="feedback-card" key={item.id}><div className="feedback-card-head"><time dateTime={item.submitted_at}>{new Date(item.submitted_at).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'})}</time><span className={'feedback-status '+item.status}>{item.status==='resolved'?'已处理':'待处理'}</span></div><p className="feedback-preview">{item.text||'仅附件反馈'}</p><small>{item.files.length} 个附件</small>{item.admin_note&&<blockquote>管理员：{item.admin_note}</blockquote>}</article>)}
     {listBusy&&<p role="status">正在读取反馈…</p>}{cursor&&<button className="feedback-button" disabled={listBusy} onClick={()=>void loadMine(true)}>加载更多</button>}
    </div>:success?<div className="feedback-success" role="status"><CheckCircle2 size={48} aria-hidden="true"/><h3>已提交，管理员会尽快处理</h3><p>处理状态和回复可在“我的反馈”查看</p><button className="feedback-button feedback-primary" onClick={showMine}>查看我的反馈</button><button className="feedback-button" onClick={close}>完成</button></div>:<>
     <div className="feedback-label"><label htmlFor="feedback-text">问题描述</label><span id="feedback-count">{text.length}/{limits?.text_max??2000}</span></div>
     <textarea id="feedback-text" name="feedback-text" autoComplete="off" aria-describedby="feedback-count" rows={5} maxLength={limits?.text_max??2000} placeholder="说说遇到了什么问题，在哪个页面，操作了什么" value={text} disabled={locked} onChange={event=>setText(event.target.value)}/>
     <section className="feedback-attachments" aria-label="反馈附件"><div className="feedback-label"><strong>添加附件</strong><span>{entries.length}/{limits?.max_files??9}</span></div>
      <div className="feedback-pickers">{([['photo','图片','image/*',Image],['video','视频','video/mp4,video/quicktime,video/webm,.mp4,.mov,.m4v,.webm',Video],['document','文件','.pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.csv',FileText]] as const).map(([kind,label,accept,Icon])=><Fragment key={kind}><button className="feedback-button" disabled={!limits||locked} onClick={()=>document.getElementById('feedback-'+kind)?.click()}><Icon size={18} aria-hidden="true"/>{label}</button><input hidden id={'feedback-'+kind} type="file" accept={accept} multiple aria-label={'选择'+label} onChange={event=>{select(event.target.files);event.target.value='';}}/></Fragment>)}</div>
      <p className="feedback-hint">最多 {limits?.max_files??9} 个附件，视频最多 {limits?.max_videos??3} 个<br/>图片、文件各不超过 {sizeLabel(limits?.photo_bytes??20*1024*1024)}，视频不超过 {sizeLabel(limits?.video_bytes??100*1024*1024)}</p>
      <div className="feedback-files">{entries.map(entry=>{const Icon=entry.kind==='photo'?Image:entry.kind==='video'?Video:FileText;return <div className="feedback-file" key={entry.id}>
       {entry.url?<img src={entry.url} alt="" width={40} height={40}/>:<span className="feedback-file-icon"><Icon size={22} aria-hidden="true"/></span>}
       <div className="feedback-file-copy"><strong title={entry.file.name}>{entry.file.name}</strong><small>{sizeLabel(entry.file.size)} · {entry.phase==='ready'?'已上传':entry.phase==='failed'?'上传失败':entry.phase==='delete-failed'?'删除失败':entry.phase==='deleting'?'正在删除…':`上传中 ${entry.progress}%`}</small>{entry.phase==='uploading'&&<progress aria-label={entry.file.name+'上传进度'} max={100} value={entry.progress}/>}<span className="feedback-file-error" role={entry.error?'alert':undefined}>{entry.error}</span>{(entry.phase==='failed'||entry.phase==='delete-failed')&&<button className="feedback-retry" disabled={locked} onClick={()=>entry.phase==='delete-failed'?void remove(entry):upload(entry)}>重试</button>}</div>
       <button className="feedback-remove" aria-label={'删除 '+entry.file.name} disabled={locked||entry.phase==='deleting'} onClick={()=>void remove(entry)}><Trash2 size={18} aria-hidden="true"/></button>
      </div>;})}</div>
     </section>
     {error&&<p className="feedback-error" role="alert">{error}</p>}{!limits&&<p role="status">正在读取上传限制… <button className="feedback-retry" onClick={()=>void capabilities()}>重新加载</button></p>}
    </>}
   </div>
   {tab==='compose'&&!success&&!recovered&&<footer className="modal-footer feedback-footer"><p aria-live="polite">{uploading?'请等待附件上传完成':entries.some(e=>e.phase==='failed')?'提交仅包含已上传的附件':locked?'保留本次内容，重试不会重复提交':'文字和附件可任选其一'}</p><button className="feedback-button feedback-primary" disabled={!canSubmit} onClick={()=>void submit()}>{busy?'正在提交…':locked?'再次提交':'提交反馈'}</button></footer>}
  </div>
 </Popup>;
}
