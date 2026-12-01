/**
 * Provides received-task queues and employee action forms for the unified workbench.
 * Uses employee endpoints and attachment transport for acknowledgements, progress, results, and replies.
 * Keep per-action drafts and receipt keys; unknown outcomes block duplicate submission.
 */
import {ProgressBar} from 'antd-mobile';
import {readUnifiedTask} from './unified-api';
import {useEffect,useRef,useState,type CSSProperties} from 'react';
import {ArrowRight,CheckCheck,Inbox,MessageSquare,ClipboardCheck,Paperclip,X,FileText} from 'lucide-react';
import {ApiError,FormalApi} from './formal-api';
import {csrf} from './formal-api';
import {attachmentTransport} from './baseline/attachments.js';
import {Read,TaskRows,type Task,type Target} from './formal-data';
import {useEditorState} from './formal-editor';
/** Interpolate red, amber, and green across two progress percentage ranges. */
const progressColor=(value:number)=>{const colors=[[198,40,40],[155,116,0],[22,132,71]],i=value<=50?0:1,f=(value-i*50)/50;return 'rgb('+colors[i].map(/** Transform this item into the corresponding view or data value. */ (v,k)=>Math.round(v+(colors[i+1][k]-v)*f)).join(',')+')';};
/** Return whether the task lifecycle no longer accepts employee actions. */
const isEnded=(status:string)=>['completed','replied','cancelled','terminated'].includes(status);
/** Choose the visual tone for blocker, result, or progress controls. */
const actionTone=(action:string)=>action==='block'?'block':action==='submit'?'result':'progress';
/** Group received tasks and outgoing acceptance work into expandable action queues. */
export function ReceivedQueue({snapshot,refresh,open}:{snapshot:{key:string;value?:{tasks:Task[]};error?:string};refresh:()=>void;open:(t:Target)=>void}){
 const state={key:snapshot.key,error:snapshot.error,value:snapshot.value?{items:snapshot.value.tasks}:undefined};
 const [selected,setSelected]=useState('');
 const tasks=state.value?.items??[],pending=tasks.filter(/** Keep items satisfying this view or operation predicate. */ t=>t.relationship==='received'&&!isEnded(t.status)&&t.status!=='awaiting_acceptance');
 const groups=[{id:'receipt',label:'待接收',Icon:Inbox,items:pending.filter(/** Keep items satisfying this view or operation predicate. */ t=>t.kind==='execution'&&t.receipt?.state==='unacknowledged')},{id:'reply',label:'待回复',Icon:MessageSquare,items:pending.filter(/** Keep items satisfying this view or operation predicate. */ t=>['report','confirmation'].includes(t.kind))},{id:'progress',label:'待推进',Icon:CheckCheck,items:pending.filter(/** Keep items satisfying this view or operation predicate. */ t=>t.kind==='execution'&&t.receipt?.state!=='unacknowledged')},{id:'review',label:'待我验收',Icon:ClipboardCheck,items:tasks.filter(/** Keep items satisfying this view or operation predicate. */ t=>(t.relationship==='sent'||t.sent_by_me)&&t.status==='awaiting_acceptance')}];
 const visible=selected==='all'?groups.flatMap(/** Return the group items for the combined list. */ g=>g.items):groups.find(/** Match the requested item using its identity or selection fields. */ g=>g.id===selected)?.items??[];
 return <section className="panel unified-received-queue"><div className="section-title"><h2>待我处理</h2><button onClick={/** Update selected state for this click interaction. */ ()=>setSelected(selected?'':'all')}>{selected?'收起':'展开全部'}<ArrowRight size={14}/></button></div><div className="unified-queue-actions">{groups.map(/** Render the corresponding list item with its own identity and controls. */ ({id,label,Icon,items})=><button key={id} aria-pressed={selected===id} onClick={/** Update selected state for this click interaction. */ ()=>setSelected(selected===id?'':id)}><Icon size={17}/><span>{label}</span><b>{state.value?items.length:'—'}</b></button>)}</div>{selected&&<div className="queue-results"><h3>{selected==='all'?'全部待处理':groups.find(/** Match the requested item using its identity or selection fields. */ g=>g.id===selected)?.label}</h3><Read state={state} retry={refresh}>{/** Render the loaded data using the current view state and controls. */ ()=>visible.length?<TaskRows items={visible} open={open}/>:<p className="quiet-empty">这里暂时没有待处理事项。</p>}</Read></div>}</section>;
}
type LocalFile={id:string;name:string;size:number;url:string;image:boolean;state:'preparing'|'ready'|'failed';file:File;attachmentId?:string};
type Draft={text:string;artifact:string;percent:number;outcome:string;files:LocalFile[]};
/** Manage per-action drafts, attachment uploads, and receipt-guarded employee submissions. */
export function ReceivedActions({task,api,refresh,onAccepted}:{task:Task;api:FormalApi;refresh:()=>void;onAccepted?:(task:Task)=>void}){
 // Actor, assignee, and task scope recovery to prevent cross-account or cross-task drafts.
 const storageKey='a1-workbench-drafts.v1:'+api.actorBinding+':'+task.assignee?.id+':'+task.id;
 const transport=attachmentTransport({role:'employee',fetcher:api.request,csrf,current:/** Return whether this transport still owns the active session. */ ()=>api.current});
 /** Initialize an empty action draft with the task current progress. */
 const emptyDraft=():Draft=>({text:'',artifact:'',percent:task.progress_percent??0,outcome:'',files:[]});
 const [drafts,setDrafts]=useState<Record<string,Draft>>(/** Read the browser-stored value for the initial component value. */ ()=>{try{const saved=JSON.parse(localStorage.getItem(storageKey)||'{}');return Object.fromEntries(Object.entries(saved).map(/** Transform this item into the corresponding view or data value. */ ([k,v])=>[k,{...emptyDraft(),...(v as Draft),files:[]}]));}catch{return {};}});
 const [mode,setMode]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[preview,setPreview]=useState<LocalFile|null>(null),[notice,setNotice]=useState(''),[checking,setChecking]=useState(false),[failure,setFailure]=useState(''),[clearConfirm,setClearConfirm]=useState(false);
 const [draftStoreError,setDraftStoreError]=useState(false);
 const [recovered]=useState(/** Compute the initial component value without issuing a submission. */ ()=>Object.values(drafts).some(/** Detect an item that meets the blocking or selection condition. */ d=>d.text||d.artifact||d.outcome));
 const pending=useRef<{key:string;action:string}|null>((/** Read the browser-stored value for the enclosing operation. */ ()=>{try{const raw=localStorage.getItem(storageKey+':pending');if(!raw)return null;const v=JSON.parse(raw);if(!/^[a-f0-9-]{36}$/.test(v.key)||!['ack','progress','submit','block','reply'].includes(v.action))throw Error();return v;}catch{return {key:'invalid',action:'invalid'};}})());
 const draft=drafts[mode]??emptyDraft(),{text,artifact,percent,outcome,files}=draft;
 /** Patch only the currently selected action draft. */
 function edit(values:Partial<Draft>){setDrafts(/** Compute the next drafts state from the previous value. */ old=>({...old,[mode]:{...(old[mode]??emptyDraft()),...values}}));}
 const /** Update the active action explanation. */ setText=(text:string)=>edit({text}),/** Update the active action result description. */ setArtifact=(artifact:string)=>edit({artifact}),/** Update the active action progress percentage. */ setPercent=(percent:number)=>edit({percent}),/** Update the active confirmation outcome. */ setOutcome=(outcome:string)=>edit({outcome});
 /** Update the active attachment list from a value or updater. */
 const setFiles=(value:LocalFile[]|((old:LocalFile[])=>LocalFile[]))=>setDrafts(/** Compute the next drafts state from the previous value. */ old=>{const d=old[mode]??emptyDraft();return {...old,[mode]:{...d,files:typeof value==='function'?value(d.files):value}};});
 const draftRef=useRef(drafts);draftRef.current=drafts;const formRef=useRef<HTMLFormElement>(null);
 useEffect(/** Keep component state and browser resources synchronized; update item state. */ ()=>{try{localStorage.setItem(storageKey,JSON.stringify(Object.fromEntries(Object.entries(drafts).map(/** Transform this item into the corresponding view or data value. */ ([k,v])=>[k,{...v,files:[]}]))));setDraftStoreError(false);}catch{setDraftStoreError(true);setNotice('浏览器无法保存草稿，请保持当前页面打开。');}},[drafts,storageKey]);
 useEffect(/** Manage this component effect and its lifecycle cleanup. */ ()=>/** Clean up resources retained by the enclosing effect. */ ()=>Object.values(draftRef.current).forEach(/** Apply the required local state or resource update to each item. */ d=>d.files.forEach(/** Release the local media preview URL for each item. */ f=>URL.revokeObjectURL(f.url))),[]);
 useEffect(/** Keep component state and browser resources synchronized; update failure state. */ ()=>{if(localStorage.getItem(storageKey+':conflict')){setFailure('conflict');setError('事项已更新，草稿已保留。请先查看最新要求。');}if(pending.current){setFailure('unknown');setError('上次提交结果待核对，暂不重复提交。');}},[]);
 useEffect(/** Manage this component effect and its lifecycle cleanup. */ ()=>{document.documentElement.classList.toggle('a1-form-editing',!!mode);if(mode)formRef.current?.scrollIntoView({block:'nearest',behavior:'smooth'});return/** Remove effect resources and restore temporary browser state. */ ()=>document.documentElement.classList.remove('a1-form-editing');},[mode]);
 useEditorState({dirty:Object.values(drafts).some(/** Detect an item that meets the blocking or selection condition. */ d=>!!d.text||!!d.artifact||d.files.length>0||d.percent!==(task.progress_percent??0)||!!d.outcome),busy,error:draftStoreError});
 /** Switch action forms without clearing unresolved submission errors. */
 function selectMode(action:string){setMode(action);setPreview(null);setClearConfirm(false);if(!pending.current&&failure!=='conflict'){setFailure('');setError('');}}
 /** Clear the completed action draft and pending key, then refresh task state. */
 function finish(action:string,accepted?:Task){const d=draftRef.current[action];d?.files.forEach(/** Release the local media preview URL for each item. */ f=>URL.revokeObjectURL(f.url));const next={...draftRef.current};delete next[action];setDrafts(next);try{localStorage.setItem(storageKey,JSON.stringify(Object.fromEntries(Object.entries(next).map(/** Transform this item into the corresponding view or data value. */ ([k,v])=>[k,{...v,files:[]}]))));localStorage.removeItem(storageKey+':pending');}catch{}pending.current=null;setFailure('');setError('');setPreview(null);setMode('');setNotice(action==='ack'?'任务已接收':'操作已保存');if(action==='ack'&&accepted&&onAccepted)onAccepted(accepted);else refresh();}
 const blocked=task.attention?.includes('blocked'),needsAck=task.kind==='execution'&&task.receipt?.state==='unacknowledged';
 const labels:Record<string,string>={progress:'保存进度',submit:'提交成果',block:blocked?'解除受阻':'报告受阻',reply:task.kind==='report'?'提交汇报':'提交确认'};
 /** Persist the action key before sending a versioned employee request and verify its receipt. */
 async function send(action:string){
  if(busy||pending.current||failure==='conflict'||localStorage.getItem(storageKey+':conflict'))return;
  if(action!=='ack'&&!text.trim()){setError('请填写本次说明。');return;}
  if((action==='submit'||action==='reply'&&task.kind==='report')&&!artifact.trim()){setError(action==='submit'?'请填写成果说明。':'请填写汇报结果。');return;}
  if(action==='reply'&&task.kind==='confirmation'&&!outcome){setError('请选择确认结果。');return;}
  if(files.some(/** Detect an item that meets the blocking or selection condition. */ f=>f.state!=='ready')){setError('请等待附件准备完成，或移除失败的附件。');return;}
  setBusy(true);setError('');setFailure('');
  // A pending identity survives lost responses and blocks new actions until reconciled.
  const attempt={key:crypto.randomUUID(),action};pending.current=attempt;
  // Fail before sending if the browser cannot retain the original request key.
  try{localStorage.setItem(storageKey+':pending',JSON.stringify(attempt));}catch{pending.current=null;setBusy(false);setFailure('rejected');setError('无法保存提交凭据，本次尚未发送。请恢复浏览器存储后重试。');return;}
  try{
   const base='/api/v1/employee/'+(task.kind==='execution'?'tasks/':'requests/')+task.id;
   const common={idempotency_key:attempt.key,version:task.version};
   const attachment_ids=files.map(/** Transform this item into the corresponding view or data value. */ f=>f.attachmentId!);
   const payload=action==='ack'?common:action==='reply'?{...common,content:text,attachment_ids,...(task.kind==='confirmation'&&task.result_schema==='confirmation.v1'?{confirmation_outcome:outcome}:{result:task.kind==='confirmation'?({confirmed:'已确认',unconfirmed:'无法核实',exception:'核实有异常'} as Record<string,string>)[outcome]:artifact})}:{...common,content:text,artifact:artifact||null,progress_percent:percent,submit_for_acceptance:action==='submit',notify:false,attachment_ids,blocker_action:action==='block'?(blocked?'clear':'set'):'keep',...(action==='block'?(blocked?{blocker_resolution_note:text}:{blockers:text}):{})};
   const result=await api.api<Task>(base+'/'+(action==='ack'?'ack':action==='reply'?'reply':'progress'),payload);
   if(result.id!==task.id||!Number.isSafeInteger(result.version))throw Error('提交回执无法核对');
   finish(action,result);
  }
  catch(e){const definitive=e instanceof ApiError&&e.status>=400&&e.status<500&&e.status!==408;
   if(definitive){pending.current=null;localStorage.removeItem(storageKey+':pending');}
   const kind=e instanceof ApiError&&e.status===409?'conflict':definitive?'rejected':'unknown';if(kind==='conflict')localStorage.setItem(storageKey+':conflict',String(task.version));setFailure(kind);setError(kind==='unknown'?'连接中断，尚不能确认是否保存。请先核对原提交，不要重复发送。':kind==='conflict'?'事项已有更新，当前草稿已保留。请查看最新要求再决定如何提交。':'请检查必填内容和附件，修改后重试。填写内容已保留。');
  }finally{setBusy(false);}
 }
 /** Verify the original receipt or refresh conflicting task state before another write. */
 async function checkLatest(){setChecking(true);try{
  if(pending.current){
   const attempt=pending.current,reply=attempt.action==='reply';
   const path='/api/v1/employee/'+(reply?'requests/':'tasks/')+task.id+'/'+(reply?'reply':attempt.action==='ack'?'ack':'progress')+'-receipts/'+attempt.key;
   const result=await api.api<{id?:string;state?:string;task_id?:string;idempotency_key?:string}>(path);
   if(reply?result.id!==task.id:result.state!=='committed'||result.task_id!==task.id||result.idempotency_key!==attempt.key)throw Error();
   finish(attempt.action);
  }
  else{const latest=await readUnifiedTask(api,task.id);if(latest.id!==task.id)throw Error();localStorage.removeItem(storageKey+':conflict');refresh();}
 }catch{setError(pending.current?'暂未核对到原提交结果，草稿已保留。请稍后再次核对。':'暂时无法读取，草稿已保留。');}finally{setChecking(false);}}
 /** Upload a file and update its owning draft after validating the attachment receipt. */
 async function prepareFile(f:LocalFile,action:string){try{
  const item=await transport.upload(task.id,f.file,f.id);
  if(item.id!==f.id)throw Error('附件回执不一致');
  setDrafts(/** Compute the next drafts state from the previous value. */ old=>({...old,[action]:{...(old[action]??emptyDraft()),files:(old[action]?.files??[]).map(/** Transform this item into the corresponding view or data value. */ x=>x.id===f.id?{...x,state:'ready',attachmentId:item.id}:x)}}));
 }catch{setDrafts(/** Compute the next drafts state from the previous value. */ old=>({...old,[action]:{...(old[action]??emptyDraft()),files:(old[action]?.files??[]).map(/** Transform this item into the corresponding view or data value. */ x=>x.id===f.id?{...x,state:'failed'}:x)}}));}}

 /** Create attachment previews and begin uploads for the selected action. */
 function addFiles(list:FileList|null){if(!list)return;const added:LocalFile[]=Array.from(list).map(/** Generate a fresh request identifier for this item. */ f=>({id:crypto.randomUUID(),name:f.name,size:f.size,url:URL.createObjectURL(f),image:['image/png','image/jpeg','image/webp','image/gif'].includes(f.type),file:f,state:'preparing'}));setFiles(/** Compute the next files state from the previous value. */ old=>[...old,...added]);for(const f of added)void prepareFile(f,mode);}
 const terminal=isEnded(task.status);
 return <section className="panel formal-panel unified-employee-actions">{task.kind==='execution'&&<div className="received-progress"><div className="progress-title"><span>实际进度</span><strong>{task.progress_percent??0}<small>%</small></strong></div><div className={'received-progress-track'+(needsAck&&!terminal?' is-locked':'')}><div className="received-progress-visual" aria-hidden={needsAck&&!terminal}><ProgressBar percent={task.progress_percent??0} style={{'--track-width':'9px'}}/></div>{needsAck&&!terminal&&<button className="formal-primary received-accept" disabled={busy||!!pending.current||failure==='conflict'} onClick={/** Submit the selected action for this click interaction. */ ()=>void send('ack')}>{busy?'接收中…':'接受任务'}<ArrowRight size={18}/></button>}</div>{needsAck&&!terminal&&<p className="subnote">接受后即可更新进度、报告受阻或提交成果。</p>}</div>}<div className="action-section-heading"><h2>{task.kind==='execution'?'我的处理':task.kind==='report'?'提交汇报':'回复确认'}</h2><span>{task.created_by?.name??'发起人'}发起</span></div>
 {recovered&&<p className="draft-restored" role="status">已恢复本机保存的文字草稿；附件需重新选择。</p>}
 {notice&&<p className="action-notice" role="status">{notice}</p>}
 {task.status==='returned'&&<div className="action-context"><strong>需要修改后重新提交</strong><p>{[...(task.reviews??[])].reverse().find(/** Match the requested item using its identity or selection fields. */ r=>r.decision==='return')?.reason||'请核对验收意见，补充成果后重新提交。'}</p></div>}
 {blocked&&<div className="action-context"><strong>当前受阻</strong><p>{[...(task.progress??[])].reverse().find(/** Match the requested item using its identity or selection fields. */ p=>p.blockers)?.blockers||'处理遇到阻碍，请补充情况或解除受阻。'}</p></div>}
 {terminal?<p className="quiet-empty">{task.status==='completed'||task.status==='replied'?'此事项已处理，可在下方查看记录。':'此事项已结束，无需继续处理。'}</p>:task.status==='awaiting_acceptance'?<div className="action-context"><strong>已提交，等待验收</strong><p>{task.created_by?.name??'发起人'}验收后会更新任务状态。</p></div>:needsAck?<p className="quiet-empty">请先接受上方任务，再记录处理情况。</p>:<>
 <div className="formal-controls received-action-tabs">{(task.kind==='execution'?['progress','block','submit']:['reply']).map(/** Render the corresponding list item with its own identity and controls. */ action=><button key={action} data-action={action} data-tone={actionTone(action)} className={'action-tone-'+actionTone(action)+(mode===action?' is-current':'')} aria-pressed={mode===action} disabled={busy||!!pending.current} onClick={/** Apply the click interaction to the current view. */ ()=>selectMode(action)}>{action==='progress'?'更新进度':action==='reply'?(task.kind==='report'?'填写汇报':'填写确认'):labels[action]}</button>)}</div>
 {mode&&<form ref={formRef} className="formal-form received-form" onSubmit={/** Submit the selected action for this submit interaction. */ e=>{e.preventDefault();void send(mode);}}>
 <div className="received-form-heading"><h3>{labels[mode]}</h3><span>带 * 为必填</span></div><div className="draft-tools"><span>各操作的草稿分别保留</span><button type="button" disabled={busy||!!pending.current} onClick={/** Update clear confirm state for this click interaction. */ ()=>setClearConfirm(true)}>清空当前草稿</button></div>{clearConfirm&&<div className="draft-clear-confirm"><p>清空当前操作的填写内容和所选附件？其他操作的草稿会保留。</p><button type="button" onClick={/** Update clear confirm state for this click interaction. */ ()=>setClearConfirm(false)}>继续保留</button><button type="button" onClick={/** Update the active action draft for this click interaction. */ ()=>{files.forEach(/** Release the local media preview URL for each item. */ f=>URL.revokeObjectURL(f.url));edit(emptyDraft());setPreview(null);setClearConfirm(false);}}>确认清空</button></div>}<fieldset className="received-fields" disabled={busy||!!pending.current}>
 {['progress','submit'].includes(mode)&&<label className="unified-progress-field" style={{'--slider-color':progressColor(percent),'--slider-fill':percent+'%'} as CSSProperties}><span className="unified-progress-heading">完成进度<output>{percent}%</output></span><input className="unified-progress-slider" aria-label="完成进度" aria-valuetext={percent+'%，不代表已验收'} type="range" min="0" max="100" step="1" value={percent} onChange={/** Update percent state for this change interaction. */ e=>setPercent(+e.target.value)}/><span className="unified-progress-scale"><span>0%</span><span>100%</span></span><small>100% 不代表已验收，提交成果后仍需对方验收。</small></label>}
 {mode==='reply'&&task.kind==='confirmation'&&<label>确认结果 *<select required aria-label="确认结果" value={outcome} onChange={/** Update outcome state for this change interaction. */ e=>setOutcome(e.target.value)}><option value="">请选择确认结果</option><option value="confirmed">已确认</option><option value="unconfirmed">无法核实</option><option value="exception">核实有异常</option></select></label>}
 <label>{mode==='block'?(blocked?'解除说明':'受阻原因'):mode==='reply'?'回复内容':'本次进度说明'} *<textarea aria-label={mode==='block'?(blocked?'解除说明':'受阻原因'):mode==='reply'?'回复内容':'本次进度说明'} required maxLength={3000} value={text} onChange={/** Update text state for this change interaction. */ e=>setText(e.target.value)} placeholder={mode==='block'?'说明遇到的问题、需要的协助或解决情况':'说明本次处理情况…'}/></label>
 {(mode==='submit'||mode==='reply'&&task.kind==='report')&&<label>{mode==='submit'?'成果说明':'汇报结果'} *<textarea aria-label={mode==='submit'?'成果说明':'汇报结果'} required maxLength={3000} value={artifact} onChange={/** Update artifact state for this change interaction. */ e=>setArtifact(e.target.value)} placeholder="写明完成结果与需要对方核对的内容…"/></label>}
 {['progress','submit','reply','block'].includes(mode)&&<div className="received-files"><div className="received-form-heading"><h3>附件 <small>选填</small></h3><label className="file-picker"><Paperclip size={16}/>添加附件<input type="file" multiple aria-label="添加附件" onChange={/** Apply the change interaction to the current view. */ e=>{addFiles(e.target.files);e.target.value='';}}/></label></div>{files.length===0?<p className="quiet-empty">可添加照片或文件，帮助对方了解情况。</p>:<ul>{files.map(/** Render the corresponding list item with its own identity and controls. */ f=><li key={f.id}><FileText size={18}/><button type="button" className="file-name" onClick={/** Update preview state for this click interaction. */ ()=>setPreview(f)}>{f.name}<small>{Math.max(1,Math.round(f.size/1024))} KB · {f.state==='preparing'?'正在上传…':f.state==='ready'?'已上传':f.size>20*1024*1024?'超过 20 MB，请更换文件':'上传未完成'}</small></button>{f.state==='failed'&&f.size<=20*1024*1024&&<button type="button" onClick={/** Upload the selected attachment for this click interaction. */ ()=>void prepareFile(f,mode)}>重试</button>}<button type="button" className="icon-button" aria-label={'移除附件 '+f.name} onClick={/** Update preview state for this click interaction. */ ()=>{URL.revokeObjectURL(f.url);if(preview?.id===f.id)setPreview(null);setFiles(/** Compute the next files state from the previous value. */ old=>old.filter(/** Keep items satisfying this view or operation predicate. */ x=>x.id!==f.id));}}><X size={17}/></button></li>)}</ul>}<small>附件上传完成后随本次提交保存；未提交的临时文件会自动过期。</small></div>}
 </fieldset><div className="formal-controls received-submit"><button type="button" disabled={busy} onClick={/** Update mode state for this click interaction. */ ()=>setMode('')}>收起，保留填写</button><button className="formal-primary" data-mode={mode==='block'?(blocked?'unblock':'block'):mode} disabled={busy||!!pending.current||failure==='conflict'||files.some(/** Detect an item that meets the blocking or selection condition. */ f=>f.state!=='ready')}>{busy?'正在保存…':labels[mode]}</button></div></form>}
 </>}
 {error&&<div className="action-error" role="alert"><strong>{failure==='unknown'?'提交结果待核对':failure==='conflict'?'事项已更新':failure==='rejected'?'本次未保存':'请核对后继续'}</strong><p>{error}</p><button disabled={checking} onClick={/** Verify the original action receipt or latest task state for this click interaction. */ ()=>void checkLatest()}>{checking?'读取中…':failure==='unknown'?'核对原提交':failure==='conflict'?'查看最新要求':'核对最新状态'}</button>{failure==='rejected'&&<button onClick={/** Apply the click interaction to the current view. */ ()=>formRef.current?.requestSubmit()}>修改后重试</button>}</div>}
 {preview&&<div className="file-local-preview"><div className="received-form-heading"><strong>{preview.name}</strong><button className="icon-button" aria-label="关闭附件预览" onClick={/** Update preview state for this click interaction. */ ()=>setPreview(null)}><X size={18}/></button></div>{preview.image?<img src={preview.url} alt={preview.name}/>:<p>此文件不支持内嵌预览，可下载后查看。</p>}<a href={preview.url} download={preview.name}>下载所选文件</a></div>}
 </section>;
}
