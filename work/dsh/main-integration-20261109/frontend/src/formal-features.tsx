/**
 * Formal workbench task, recording, notification, and instruction workflow screens.
 * Bridges React pages to authenticated APIs and legacy DOM widgets.
 * Persist original write attempts before submission and preserve evidence across uncertain results.
 */
import {DepartureResolution} from './departure-resolution';
import {SwipeDraft} from './SwipeDraft';
import './draft-workflow.css';
import './recording-detail.css';
import {PeopleDirectory,type PeopleProps} from './formal-people';
import {RecordingAttention,type Attention} from './recording-attention';
import {RecordingResolve} from './recording-resolve';
import {RecordingTimeline} from './RecordingTimeline';
import {recordingGuidance,recordingStatus} from './recording-feedback';
import {ReceivedActions} from './unified-received';
import {ArchivePromptSheet} from './archive-prompt';
import {ArrowRight,AudioLines,FileText,Folder,RefreshCw,Search,ChevronRight,X,Trash2,Users,Clock,Check} from 'lucide-react';
import {Button,Checkbox,ProgressBar} from 'antd-mobile';
import {useEditorState,useLocalEdit} from './formal-editor';
import {Popup} from './AccessiblePopup';
import {TranscriptionControls} from './formal-transcription';
import {useEffect,useMemo,useRef,useState,type FormEvent} from 'react';
import {attachmentTransport,closeAttachmentPreviews,createAttachmentDrafts,renderAttachments,attachmentsForEvent} from './baseline/attachments.js';
import {mountTaskMessageActions} from './baseline/task-messages.js';
import {createReviewLedger,mountReview} from './baseline/review-attempts.js';
import {mountInbox,mountPush,requestSha} from './baseline/lifecycle.js';
import {createDirectoryService} from './baseline/directory-service.js';
import {createRecordingManagementState,renderRecordingManagement} from './baseline/recording-management.js';
import {renderPersonSelection} from './baseline/person-selection.js';
import {ApiError,scope,personAttemptScope,personAttempts,scopedDirectory,FormalApi,csrf,idPath,leader,type Config,type Session} from './formal-api';
import {MessagesInbox} from './formal-messages';
import {Empty,Read,TaskRows,assertId,definitelyRejected,fmt,kinds,readTask,sameAudio,statuses,useLoad,useMutation,type List,type Page,type Person,type Target,type Task,type TaskHint} from './formal-data';

const confirmationLabels:Record<string,string>={confirmed:'已确认',unconfirmed:'无法核实',exception:'核实有异常'};
const directoryReviewCodes=new Set(['DIRECTORY_VERSION_CHANGED','DIRECTORY_REVIEW_REQUIRED','DIRECTORY_STALE','DIRECTORY_SYNC_RUNNING','DIRECTORY_SYNC_FAILED','DIRECTORY_NOT_READY']);
/** Return an error mapper that gives network TypeErrors contextual failure text. */
const networkError=(message:string)=>/** Replace network TypeErrors with contextual text while retaining other errors. */ (error:unknown)=>error instanceof TypeError?Error(message):error;

type WithOpen = {api:FormalApi;open:(target:Target)=>void};
type RefreshProps = {tick:number;refresh:()=>void};
/** Match a case-insensitive query against any supplied searchable field. */
const matchesSearch=(query:string,...fields:(string|undefined)[])=>!query||fields.some(/** Test the entry against the module initialization selection condition. */ field=>field?.toLocaleLowerCase().includes(query.toLocaleLowerCase()));

/** Mount an imperative legacy widget and invalidate its callbacks on cleanup. */
export function LegacyHost({mount,revision,className=''}:{mount:(root:HTMLDivElement,current:()=>boolean)=>void;revision?:string|number;className?:string}) {
  const ref=useRef<HTMLDivElement>(null);
  const latest=useRef(mount);latest.current=mount;
  useEffect(/** Synchronize browser state for LegacyHost with the current dependencies. */ ()=>{
    const root=ref.current!;
    let alive=true;
    latest.current(root,/** Return whether the legacy host is still mounted and connected. */ ()=>alive&&root.isConnected);
    return /** Release the resources and transient state owned by this operation. */ ()=>{alive=false;root.replaceChildren();closeAttachmentPreviews();};
  },[revision]);
  return <div className={`formal-legacy ${className}`} ref={ref}/>;
}
/** Archive or restore the current task while retaining an uncertain request key. */
function TaskArchiveButton({api,task,onChanged,onReload,onError}:{api:FormalApi;task:Task;onChanged:(value:Task)=>void;onReload:()=>void;onError:(message:string)=>void}) {
  const mutation=useMutation();
  const key=useRef('');
  const archived=Boolean(task.archived||task.archived_at);
  const eligible=task.status==='completed'||task.status==='cancelled';
  if(!archived&&!eligible)return null;
  /** Archive or restore this task using one retained request key. */
  const toggle=()=>{
    if(mutation.busy)return;
    key.current ||= crypto.randomUUID();
    const idempotency_key=key.current;
    void mutation.run(/** Perform the guarded mutation for TaskArchiveButton. */ async()=>{
      const path=(task.relationship==='received'?'/api/v1/employee/tasks/':'/api/v1/leader/tasks/')+idPath(task.id)+(archived?'/restore':'/archive');
      try {
        const value=await api.api<{item:Task;archived:boolean}>(path,{version:task.version,idempotency_key});
        key.current='';
        onError('');
        onChanged({...task,...value.item,archived:value.archived,archived_at:value.archived?(value.item.archived_at??task.archived_at):undefined,archived_by:value.archived?(value.item.archived_by??task.archived_by):undefined});
      } catch(error) {
        onError(error instanceof ApiError?error.message:'操作失败，请稍后重试。');
        if(error instanceof ApiError&&error.status<500)key.current='';
        if(error instanceof ApiError&&error.code==='VERSION_CONFLICT')onReload();
        throw error;
      }
    });
  };
  return <div className="detail-archive-action">
    <Button size="small" className="detail-archive" loading={mutation.busy} disabled={mutation.busy} onClick={toggle}>{archived?'恢复':'归档'}</Button>
  </div>;
}
/** Render task evidence and permitted actions using the unified task detail. */
export function TaskDetail({api,session,id,refresh,open,reviewOpen=false,supplementOpen=false,onClose,onSettled,hint}:WithOpen & {session:Session;id:string;refresh:()=>void;reviewOpen?:boolean;supplementOpen?:boolean;onClose?:()=>void;onSettled?:()=>void;hint?:TaskHint}) {
  const [reload,setReload]=useState(0);
  const [acceptedTask,setAcceptedTask]=useState<Task|null>(null);
  const [archiveError,setArchiveError]=useState('');
  const state=useLoad(id+':'+reload,/** Read this task through the unified API with the current cancellation signal. */ signal=>readTask(api,id,signal,hint));
  const attachmentRole='leader';
  const transport=useMemo(/** Create the memoized value for TaskDetail. */ ()=>attachmentTransport({role:attachmentRole,fetcher:api.request,csrf,/** Return whether this login attempt still belongs to the current generation. */ current:()=>api.current}),[api,attachmentRole]);
  const attachmentDrafts=useMemo(/** Create the memoized value for TaskDetail. */ ()=>createAttachmentDrafts(),[api,id]);
  const limits=useLoad('attachments:'+attachmentRole,/** Read current upload capabilities. */ async()=>transport.capabilities().catch(/** Return null when the response body cannot be decoded as JSON. */ ()=>null));
  const showAttachments=limits.value!==undefined;
  /** Request another read of the current view. */
  const retry=()=>setReload(/** Advance the refresh counter to invalidate the previous read. */ n=>n+1);
  return <Read state={state} retry={retry}>{/** Read the requested entry from the current store. */ loadedTask=>{
    const task=acceptedTask?.id===loadedTask.id&&acceptedTask.version>loadedTask.version?{...loadedTask,...acceptedTask}:loadedTask;
    const binding=scope(session);
    let canReview=(task.relationship!=='received'||task.sent_by_me)&&task.status==='awaiting_acceptance';
    if((task.relationship!=='received'||task.sent_by_me)&&binding&&!canReview)try{canReview=!!createReviewLedger(localStorage,binding).get(task.id);}catch{canReview=true;}
    /** Build purpose-specific attachment draft and transport options for this task. */
    const options=(purpose:string)=>{
      if(!limits.value)return null;
      const key=purpose+':'+id;
      return {limits:limits.value,draft:attachmentDrafts.get(key),
        /** Upload one staged feedback file with progress and verified completion state. */
        upload:(file:File,attachmentId:string)=>transport.upload(id,file,attachmentId),
        /** Submit the confirmed deletion using the original task or recording version. */
        remove:(attachmentId:string)=>transport.remove(id,attachmentId),
        /** Release matching draft object URLs and remove their registry entries. */
        clear:()=>attachmentDrafts.clear(key)};
    };
    const audio=sameAudio(task.source?.audio_url);
    const archived=Boolean(task.archived||task.archived_at);
    return <div className="detail-grid"><div>
      {task.departure_case&&<DepartureResolution key={task.id+task.departure_case.id} api={api} task={task} onChanged={/** Request another read after the previous failure. */ ()=>{retry();refresh();}}/>}
      <section className="panel detail-summary"><div className="task-row-head"><span className={'status '+task.status}>{(task.kind==='execution'&&task.status==='open'&&task.receipt?.state==='unacknowledged'?'待接受':statuses[task.status])||'状态待核对'}</span><span className="kind-label">{kinds[task.kind]||'工作台事项'}</span></div>{archiveError&&<p className="error-banner" role="alert">{archiveError}</p>}<h2>{task.title}</h2><p className="subnote">{task.relationship==='received'?`${task.created_by?.name??'同事'} → 我 · 我负责处理`:`我 → ${task.assignee?.name??'负责人'} · 我发起的安排`}</p>
        {archived&&<p className="subnote detail-archived-label" role="status"><span className="tag gold">已归档</span> 任务为只读，恢复后可继续处理。</p>}
        <div className="detail-meta">{task.assignee?.name&&<><span className="avatar">{task.assignee.name.slice(-2)}</span><div><strong>{task.assignee.name}</strong><small>{task.assignee.department} · 负责人</small></div></>}<span>截止时间<strong>{task.no_due?'无截止时间':fmt(task.due_at)||'未提供'}</strong></span></div>
        {task.relationship!=='received'&&task.kind==='execution'&&Number.isInteger(task.progress_percent)&&<><div className="progress-title"><span>实际进度</span><strong>{task.progress_percent}<small>%</small></strong></div><ProgressBar percent={task.progress_percent!} style={{'--track-width':'9px'}}/></>}
        {(task.relationship!=='received'||task.sent_by_me)&&!archived&&showAttachments&&binding&&<TaskActions {...{api,task,binding,open,supplementOpen,onClose,onSettled,refresh}} attachments={options('instruction')}/>}
        <TaskArchiveButton api={api} task={task} onReload={retry} onError={setArchiveError} onChanged={/** Update accepted task from the current control state. */ value=>{setAcceptedTask({...task,...value});refresh();}}/>
      </section>
      {task.relationship==='received'&&!archived&&<ReceivedActions task={task} api={api} onAccepted={/** Update accepted task from the current value or event. */ value=>setAcceptedTask({...task,...value})} refresh={/** Request another read after the previous failure. */ ()=>{retry();refresh();}}/>}
      {task.kind==='execution'&&<section className="panel formal-panel"><h2>进度与成果</h2>
        {task.progress?.length?[...task.progress].reverse().map(/** Render one list entry in TaskDetail. */ (entry,i)=><div className="formal-entry" key={i}><small>{fmt(entry.updated_at)}</small><p>{entry.content}</p>
          {entry.artifact&&<p>成果 {entry.artifact}</p>}{entry.blockers&&<p>阻塞 {entry.blockers}</p>}
          <LegacyHost mount={/** Render attachment evidence linked to this progress or review event. */ root=>renderAttachments(root,attachmentsForEvent(task.attachments,entry))}/></div>):<Empty>暂无进度汇报</Empty>}
      </section>}
      {task.kind==='execution'&&!!task.report_history?.length&&<section className="panel formal-panel"><h2>关联汇报</h2>{task.report_history.map(/** Render one list entry in TaskDetail. */ (item,i)=><div className="formal-entry" key={item.request_id??i}><small>{fmt(item.submitted_at)}</small><p>{item.content}</p>{item.request_id&&<button onClick={/** Navigate to the selected task, input, recording, or employee target. */ ()=>open({kind:'task',id:item.request_id!})}>查看汇报请求</button>}</div>)}</section>}
      {(task.kind==='confirmation'||task.kind==='report')&&<section className="panel formal-panel"><h2>{task.relationship==='received'?(task.kind==='confirmation'?'我的确认回复':'我的汇报结果'):(task.kind==='confirmation'?'员工确认结果':'员工汇报')}</h2>
        {task.reply?<><small>{fmt(task.reply.submitted_at)}</small><p>{task.reply.content}</p>{task.kind==='confirmation'?<p>{task.result_schema==='confirmation.v1'?(confirmationLabels[task.reply.confirmation_outcome??'']||'暂无可核对的确认结论'):`历史格式回复：${task.reply.result||task.reply.content||'未提供'}`}</p>:task.reply.result&&<p>{task.reply.result}</p>}</>:<Empty>暂无员工回复</Empty>}</section>}
      {task.kind==='execution'&&<section className="panel formal-panel"><h2>领导验收</h2>{task.reviews?.map(/** Render one list entry in TaskDetail. */ (entry,i)=><div className="formal-entry" key={i}><p>{entry.decision==='accept'?'通过':'退回'} · {entry.reason}</p><LegacyHost mount={/** Render attachment evidence linked to this progress or review event. */ root=>renderAttachments(root,attachmentsForEvent(task.attachments,entry))}/></div>)}
        {showAttachments&&binding&&canReview&&!archived&&<Button className="review-entry-solid" color="primary" onClick={/** Navigate to the selected task, input, recording, or employee target. */ ()=>open({kind:'review',id})}>验收处理</Button>}
        {showAttachments&&binding&&canReview&&reviewOpen&&!archived&&<ReviewSheet {...{api,task,binding,onClose,onSettled}} member={session.user.role==='member'} attachments={options('review')} reload={/** Request another read after the previous failure. */ ()=>{retry();refresh();}}/>}
      </section>}
      </div><aside><section className="panel formal-panel trace"><h2>来源与附件</h2>{task.source?.text&&<p className="original-text">{task.source.text}</p>}{audio&&<audio controls src={audio} preload="none"/>}
        {(task.relationship!=='received'||task.sent_by_me)&&task.input_id&&<button onClick={/** Navigate to the selected task, input, recording, or employee target. */ ()=>open({kind:'input',id:task.input_id!})}>查看原始指令</button>}
        <LegacyHost mount={/** Render the task attachment collection in the legacy host. */ root=>renderAttachments(root,task.attachments??[])}/>
        <details><summary>操作轨迹</summary>{task.timeline?.map(/** Render one list entry in TaskDetail. */ (event,i)=><p key={i}>{fmt(event.created_at)} · {event.event} · {event.actor?.name}</p>)}</details></section></aside>
      <TaskArchivePrompt api={api} task={task} onResolved={/** Request another read after the previous failure. */ ()=>{retry();refresh();}}/>
    </div>;
  }}</Read>;
}
/** Offer archiving only for a completed task with an eligible server prompt. */
function TaskArchivePrompt({api,task,onResolved}:{api:FormalApi;task:Task;onResolved:()=>void}) {
  const [visible,setVisible]=useState(true);
  if(!visible||task.status!=='completed'||task.archive_prompt?.eligible!==true)return null;
  const accepted=task.reviews?.filter(/** Test the entry against the TaskArchivePrompt selection condition. */ entry=>entry.decision==='accept').map(/** Build one derived entry for TaskArchivePrompt. */ entry=>entry.updated_at??entry.reviewed_at).filter(/** Test the entry against the TaskArchivePrompt selection condition. */ (value):value is string=>!!value).sort().slice(-1)[0];
  return <ArchivePromptSheet api={api} single
    items={[{id:task.id,title:task.title,version:task.version,issuer:task.created_by?.name,issuer_id:task.created_by?.id,accepted_at:accepted??task.completed_at}]}
    onArchived={/** Refresh the task after its archive prompt is resolved. */ ()=>onResolved()} onClose={/** Update visible from the current control state. */ ()=>{setVisible(false);onResolved();}}/>;
}
/** Host reminders and supplemental instructions with editor-state reporting. */
function TaskActions({api,task,binding,open,supplementOpen,onClose,onSettled,refresh,attachments}:WithOpen & {task:Task;binding:string;supplementOpen:boolean;onClose?:()=>void;onSettled?:()=>void;refresh:()=>void;attachments:unknown}) {
  const [edit,setEdit]=useState({dirty:false,busy:false,error:false});
  useEditorState(edit);
  const [feedback,setFeedback]=useState('');
  const [instructionRoot,setInstructionRoot]=useState<HTMLDivElement|null>(null);
  return <><LegacyHost revision={supplementOpen&&instructionRoot?'supplement':'task'} mount={/** Return whether the current API session and widget remain active. */ (root,current)=>mountTaskMessageActions({
    root,task,api:api.api,scope:binding,/** Return whether both the API session and this mounted widget are current. */ isCurrent:()=>api.current&&current(),attachments,
    instructionRoot:supplementOpen?instructionRoot:null,/** Handle instruction request for TaskActions. */ onInstructionRequest:()=>open({kind:'supplement',id:task.id}),onInstructionClose:onClose,onInstructionComplete:onSettled,
    onEdit:setEdit,onFeedback:setFeedback,toast:refresh,
  })}/>{feedback&&<p role="status">{feedback}</p>}
    <Popup visible={supplementOpen} position="bottom" bodyClassName="sheet-popup" destroyOnClose onMaskClick={onClose}>
      <div className="modal-shell"><div className="modal-head"><div><small>工作台</small><h2>提交补充指令</h2></div><button className="icon-button" aria-label="关闭补充指令" onClick={onClose}><X size={21}/></button></div>
      <div className="workflow-host formal-legacy" ref={setInstructionRoot}/></div>
    </Popup>
  </>;
}
/** Host the acceptance form in an accessible popup with current account binding. */
function ReviewSheet({api,task,binding,onClose,onSettled,attachments,reload,member}:{api:FormalApi;task:Task;binding:string;onClose?:()=>void;onSettled?:()=>void;attachments:unknown;reload:()=>void;member:boolean}) {
  const [edit,setEdit]=useState({dirty:false,busy:false,error:false});
  useEditorState(edit);
  return <Popup visible position="bottom" bodyClassName="sheet-popup" destroyOnClose onMaskClick={onClose}>
    <div className="modal-shell"><div className="modal-head"><div><small>工作台</small><h2>验收处理</h2></div><button className="icon-button" aria-label="关闭验收" onClick={onClose}><X size={21}/></button></div>
      <LegacyHost className="workflow-host" mount={/** Return whether the current API session and widget remain active. */ (root,current)=>mountReview({root,task,api:api.api,/** Return whether both the API session and this mounted widget are current. */ isCurrent:()=>api.current&&current(),scope:binding,storage:localStorage,attachments,onEdit:setEdit,/** Request another read of the current view. */ onReload:async()=>reload(),onConfirmed:onSettled,reviewPath:member?'/api/v1/leader/tasks/'+encodeURIComponent(task.id)+'/review':undefined})}/>
    </div>
  </Popup>;
}
/** Choose the formal inbox or read-only role-specific push status view. */
export function Messages({api,session,tick,open,query,push,onBack}:WithOpen & {session:Session;tick:number;query:string;push:boolean;onBack:()=>void}) {
 const binding=scope(session);
 return <section className="formal-messages">{push&&session.user.access_scope!=='member'?<><button onClick={onBack}>返回任务消息</button>{((session.user.access_scope==='delegated_owner_recipient'?['employee']:['leader','employee']) as ('leader'|'employee')[]).map(/** Render one list entry in Messages. */ role=><LegacyHost key={role} revision={tick} mount={/** Return whether the current API session and widget remain active. */ (root,current)=>void mountPush({root,role,api:api.api,/** Return whether both the API session and this mounted widget are current. */ isCurrent:()=>api.current&&current(),/** Navigate to the selected task, input, recording, or employee target. */ onOpen:(id:string)=>open({kind:'task',id})})}/>)}</>:binding?<MessagesInbox {...{api,binding,tick,open,query}}/>:<Empty>当前账号范围无法核对。</Empty>}</section>;
}

type Notification = {id:string;task_id?:string;recording_id?:string;selection_id?:string;task_title:string;read:boolean;pinned_at?:string;reasons:string[];occurred_at?:string};
type Notices = {items:Notification[];revision:number;unread_count:number;next_cursor:string|null};
/** Read all notification pages from one revision and reject cycles or duplicates. */
async function readNotificationSearch(api:FormalApi,signal:AbortSignal) {
  const seen=new Set<string>(),cursors=new Set<string>();
  const items:Notification[]=[];
  let page:Notices|undefined;
  let cursor:string|null=null;
  do {
    const result:Notices=await api.api<Notices>(leader+'/notifications?limit=50'+(cursor?'&cursor='+idPath(cursor):''),undefined,{signal});
    if(!Array.isArray(result.items)||!Number.isSafeInteger(result.revision)||page&&result.revision!==page.revision)
      throw Error('提醒列表已变化，请重新读取后搜索');
    for(const item of result.items){
      if(!item?.id||seen.has(item.id))throw Error('提醒分页结果不一致，请重新读取');
      seen.add(item.id);items.push(item);
    }
    cursor=result.next_cursor;
    if(cursor){if(cursors.has(cursor)||!result.items.length)throw Error('提醒分页未完整，请重新读取');cursors.add(cursor);}
    page=result;
  }while(cursor);
  return {...page,items};
}

type NoticeWrite = {path:string;body:{idempotency_key:string;expected_revision?:number;action?:string;ids?:string[]};receipt:boolean};
/** Render attention notifications with persisted version-bound bulk actions. */
export function Notifications({api,session,tick,open,query}:WithOpen & {session:Session;tick:number;query:string}) {
  const enabled=session.features?.internal_attention_notifications===true;
  const [cursor,setCursor]=useState('');
  const [selected,setSelected]=useState<string[]>([]);
  const [reload,setReload]=useState(0);
  const [confirm,setConfirm]=useState<'clear'|'clear_all'|null>(null);
  const mutation=useMutation();
  const binding=scope(session);
  const storageKey=binding&&'a1-v2-attention:'+binding;
  const [pending,setPending]=useState<NoticeWrite|null>(/** Initialize recovered or derived state for Notifications. */ ()=>storageKey?JSON.parse(localStorage.getItem(storageKey)||'null'):null);
  const searching=Boolean(query);
  const state=useLoad('notice:'+(searching?'search':cursor)+':'+tick+':'+reload,/** Resolve the pending operation after successful completion. */ signal=>{
    if(!enabled||!binding)return Promise.resolve({items:[],revision:0,unread_count:0,next_cursor:null});
    return searching?readNotificationSearch(api,signal):api.api<Notices>(leader+'/notifications?limit=20'+(cursor?'&cursor='+idPath(cursor):''),undefined,{signal});
  });
  /** Reset notification paging and selection before requesting fresh data. */
  function reread(){setCursor('');setSelected([]);setReload(/** Advance the refresh counter to invalidate the previous read. */ n=>n+1);}
  /** Persist an attention operation and verify its original receipt when recovering an unknown result. */
  function submit(write:NoticeWrite, receipt=false) {
    if(!storageKey)return;
    void mutation.run(/** Perform the guarded mutation for submit. */ async()=>{
      if(!receipt){localStorage.setItem(storageKey,JSON.stringify(write));setPending(write);}
      try {
        if(receipt&&write.receipt) {
          const result=await api.api<{idempotency_key:string;request_sha256:string;state:string}>(leader+'/notifications/bulk-receipts/'+idPath(write.body.idempotency_key));
          if(result.idempotency_key!==write.body.idempotency_key||result.state!=='committed'||result.request_sha256!==await requestSha(write.body))throw Error('提醒回执与原请求无法对应');
        } else {
          const result=await api.api<{revision:number;scope:string}>(write.path,write.body);
          if(!Number.isSafeInteger(result.revision)||(write.body.expected_revision!==undefined&&result.scope!=='workbench_only'))throw Error('提醒结果待核对');
        }
        localStorage.removeItem(storageKey);setPending(null);setConfirm(null);reread();
      }catch(error){
        if(!receipt&&definitelyRejected(error)){localStorage.removeItem(storageKey);setPending(null);reread();}
        throw error;
      }
    });
  }
  if(!binding)return <Empty>工作台提醒的当前账号范围无法核对。</Empty>;
  if(session.features?.internal_attention_notifications!==true)return <Empty>当前会话未开放工作台提醒。</Empty>;
  return <>
    {pending&&<div className="formal-banner"><span>原操作待核对</span><button disabled={mutation.busy} onClick={/** Submit the current form through its guarded workflow. */ ()=>submit(pending,true)}>{pending.receipt?'查询原回执':'核对原操作'}</button></div>}
    {mutation.feedback&&<p className="error-banner" role="alert">{mutation.feedback}</p>}
    <Read state={state} retry={reread}>{/** Submit the current form through its guarded workflow. */ data=>{
      const disabled=mutation.busy||Boolean(pending);
      const visible=data.items.filter(/** Test the entry against the Notifications selection condition. */ item=>matchesSearch(query,item.task_title,item.task_id,item.recording_id));
      const currentSelection=selected.filter(/** Test the entry against the Notifications selection condition. */ id=>visible.some(/** Test the entry against the Notifications selection condition. */ item=>item.id===id));
      /** Build a revision-bound operation for selected or all notifications. */
      function bulk(action:string) {
        const whole=action==='clear_all'||action==='read_all';
        submit({path:leader+'/notifications/'+(whole?action.replace('_','-'):'bulk'),body:{idempotency_key:crypto.randomUUID(),expected_revision:data.revision,...(!whole&&{action,ids:currentSelection})},receipt:!whole});
      }
      return <><div className="formal-controls"><span>未读 {data.unread_count} 条</span>
        <button disabled={disabled||!data.unread_count} onClick={/** Run the selected revision-bound notification operation. */ ()=>bulk('read_all')}>全部已读</button>
        <button disabled={disabled||!data.items.length} onClick={/** Update confirm from the current value or event. */ ()=>setConfirm('clear_all')}>清空提醒</button>
        <button disabled={disabled||!currentSelection.length} onClick={/** Run the selected revision-bound notification operation. */ ()=>bulk('pin')}>置顶所选</button>
        <button disabled={disabled||!currentSelection.length} onClick={/** Run the selected revision-bound notification operation. */ ()=>bulk('unpin')}>取消置顶</button>
        <button disabled={disabled||!currentSelection.length} onClick={/** Update confirm from the current value or event. */ ()=>setConfirm('clear')}>清除所选</button></div>
        {confirm&&<div className="formal-banner" role="alert"><span>{confirm==='clear_all'?'确认清空全部提醒？':'确认清除所选提醒？'}</span><button disabled={disabled} onClick={/** Run the selected revision-bound notification operation. */ ()=>bulk(confirm)}>确认</button><button onClick={/** Update confirm from the current value or event. */ ()=>setConfirm(null)}>取消</button></div>}
        {visible.length===0?<Empty>{query?'没有符合条件的提醒':'暂无工作台提醒'}</Empty>:<div className="messages-list">{visible.map(/** Build one derived entry for Notifications. */ item=>{
          const target:Target|null=item.selection_id?{kind:'person',id:item.selection_id}:item.recording_id?{kind:'recording',id:item.recording_id}:item.task_id?{kind:'task',id:item.task_id}:null;
          return <div className="message-row formal-notice" key={item.id}><label><input type="checkbox" checked={currentSelection.includes(item.id)} onChange={/** Update selected from the current value or event. */ e=>setSelected(/** Derive the next selected state from its previous value. */ old=>e.target.checked?[...old,item.id]:old.filter(/** Test the entry against the Notifications selection condition. */ id=>id!==item.id))}/><span className="formal-sr">选择 {item.task_title}</span></label>
            <button className="message-main" disabled={!target} onClick={/** Navigate to the selected task, input, recording, or employee target. */ ()=>target&&open(target)}><span className="message-icon orange"><AudioLines size={19}/></span><div><div className="message-title"><strong>{item.task_title}</strong>{!item.read&&<i/>}</div><small>{fmt(item.occurred_at)} · {item.read?'已读':'未读'}{item.pinned_at?' · 置顶':''}</small></div></button>
            {!item.read&&<button className="text-button" disabled={disabled} onClick={/** Submit the current form through its guarded workflow. */ ()=>submit({path:leader+'/notifications/'+idPath(item.id)+'/read',body:{idempotency_key:crypto.randomUUID()},receipt:false})}>标为已读</button>}</div>;
        })}</div>}
        <div className="formal-controls">{!searching&&cursor&&<button onClick={reread}>返回首页</button>}{data.next_cursor&&<button onClick={/** Update selected from the current control state. */ ()=>{setSelected([]);setCursor(data.next_cursor!);}}>下一页</button>}</div></>;
    }}</Read>
  </>;
}

type Employee = Person & {assignable?:boolean;account_activated?:boolean;departments?:{id:string;name:string;path:{id:string;name:string}[]|string}[]};
type Cursor = {page:number;rosterRevision:string;authorizationRevision:number};
/** Render the formal employee directory with the supplied access context. */
export function Directory(props:PeopleProps) {
  return <PeopleDirectory {...props}/>;
}

type Outcome = {action_id:string;category:string;resource_kind:string;resource_id:string;task_id?:string;message?:string;result?:{result?:Record<string,unknown>;[key:string]:unknown}};
type LinkedResource = {resource_id:string;version:number;title:string;category:string;status:string;assignee?:Person;due_at?:string|null};
export type Recording = {
  id:string;version:number;title:string;filename:string;created_at:string;mime_type:string;sha256?:string;
  audio_url?:string;deleted?:boolean;input_id?:string;asr_job_id?:string;
  workflow?:{state:string;phase?:string;code?:string;attention?:Attention;queue_position?:number;retry?:{count:number;reason:string};person_selection?:{id:string;state:string}};
  transcript?:{text:string;completeness?:string;provider?:string|{name?:string;model_id?:string;revision?:string;device?:string};evidence_kind?:string};
  instruction?:{text:string;input_id:string;version:number;state:string;origin:string;resources:LinkedResource[];query_receipts:Outcome[];history:{revision:number;text:string;changed_at:string}[]};
  dispatch?:{state:string;scope:string;notifications_sent:boolean};
};
export type AudioDraft = {blob:Blob;seconds:number;createKey:string;uploadKey:string;createdAt?:string;id?:string;version?:number};
/** Build the encoded leader recording endpoint. */
const recordPath=(id:string)=>leader+'/recordings/'+idPath(id);
/** Create or recover a recording and verify uploaded bytes against the original digest. */
export async function saveAudio(api:FormalApi,config:Config,draft:AudioDraft,persist:()=>Promise<void>) {
  const {blob,seconds,createKey,uploadKey}=draft;
  const mime=blob.type.split(';')[0].trim().toLowerCase();
  if(!config.recording?.allowed_mime_types.includes(mime))throw Error('当前录音格式未开放');
  if(blob.size===0)throw Error('这条草稿没有有效音频，无法上传。可保留草稿后重新录制。');
  if(blob.size>config.recording.max_bytes)throw Error('这条录音超过上传大小上限，可保留草稿后分段录制。');
  // Bind upload recovery to the original bytes rather than trusting a successful-looking record state.
  const digest=await crypto.subtle.digest('SHA-256',await blob.arrayBuffer());
  // Encode the digest as two lowercase hexadecimal digits per byte for the server comparison.
  const sha256=Array.from(new Uint8Array(digest),/** Format this byte as part of the hexadecimal digest. */ byte=>byte.toString(16).padStart(2,'0')).join('');
  // Keep the original browser-recording timestamp stable across retries using the persisted draft.
  const filename='录音-'+(draft.createdAt??=new Date().toISOString()).replaceAll(':','-')+'.'+(mime==='audio/mp4'?'m4a':mime.split('/')[1]);
  let record=draft.id
    ? assertId(await api.api<Recording>(recordPath(draft.id)),draft.id)
    : await api.api<Recording>(leader+'/recordings',{idempotency_key:createKey,title:filename,filename,mime_type:mime,duration_ms:Math.round(seconds*1000)});
  if(!record.id||record.filename!==filename||record.mime_type!==mime||!Number.isSafeInteger(record.version))throw Error('录音创建回执无法对应');
  draft.id=record.id;
  if(!record.sha256){
    draft.version??=record.version;
    await persist();
    try{
      record=assertId(await api.json<Recording>(recordPath(draft.id)+'/audio',{method:'PUT',
        headers:{'Content-Type':mime,'X-CSRF-Token':csrf(),'X-A1-Version':String(draft.version),'X-A1-Idempotency-Key':uploadKey},body:blob}),draft.id);
    }catch(error){
      if(definitelyRejected(error)||!api.current)throw error;
      record=assertId(await api.api<Recording>(recordPath(draft.id)),draft.id);
    }
  }
  if(record.sha256!==sha256)throw Error(record.sha256?'服务端音频与原文件不一致':'尚未核实原录音是否保存，请再次核对');
  return record.id;
}

/** Create a recording and attach native media, checking state after uncertain upload. */
export async function saveNativeAudio(api:FormalApi,draft:{mediaId:string;seconds:number;createKey:string;uploadKey:string}) {
  const filename='录音-'+new Date().toISOString()+'.ogg';
  let record=await api.api<Recording>(leader+'/recordings',{idempotency_key:draft.createKey,title:filename,filename,mime_type:'audio/ogg',duration_ms:Math.round(draft.seconds*1000)});
  if(!record.id||record.filename!==filename||record.mime_type!=='audio/ogg'||!Number.isSafeInteger(record.version))throw Error('录音创建回执无法对应');
  const id=record.id;
  try{
    record=assertId(await api.api<Recording>(recordPath(id)+'/native-audio',{idempotency_key:draft.uploadKey,version:record.version,media_id:draft.mediaId}),id);
  }catch(error){
    if(definitelyRejected(error)||!api.current)throw error;
    record=assertId(await api.api<Recording>(recordPath(id)),id);
    if(!record.sha256)throw error;
  }
  if(!record.sha256)throw Error('尚未核实原录音是否保存，请到录音页核对');
  return id;
}

const dispatchLabels:Record<string,string>={not_dispatched:'尚未下派',dispatched:'已下派到工作台',updated:'工作台事项已更新',dispatched_by_items:'已按条下派'};
const transcriptCompleteness:Record<string,string>={full:'完整转写',partial:'部分转写',unknown:'完整性待核对'};
const transcriptEvidence:Record<string,string>={synthetic_fixture:'合成转写样本',local_asr:'本地语音转写',local_asr_model:'本地语音转写',provider:'转写服务生成',manual:'人工录入',owner_text:'人工录入'};
/** Render recording search and optional version-bound delete or restore controls. */
export function RecordingList({api,config,session,tick,refresh,open,query}:WithOpen & RefreshProps & {config:Config;session:Session;query:string}) {
  const canManage=session.features?.recording_management===true&&config.features?.recording_management===true;
  const management=useMemo(/** Create the memoized value for RecordingList. */ ()=>createRecordingManagementState(),[api]);
  const [version,setVersion]=useState(0);
  const [initialReload,setInitialReload]=useState(0);
  const [active,setActive]=useState<Recording[]>();
  const [appliedQuery,setAppliedQuery]=useState(query);
  const latestQuery=useRef(query);latestQuery.current=query;
  /** Apply the latest search only after recording management becomes idle. */
  function settleSearch(){if(!management.busy&&!management.refreshing)setAppliedQuery(latestQuery.current);}
  useEffect(settleSearch,[query]);
  const lastTick=useRef(tick);
  const state=useLoad(canManage?'managed-recordings'+initialReload:'recordings'+tick,/** Read the recording list with the view cancellation signal. */ signal=>api.api<List<Recording>>(leader+'/recordings',undefined,{signal}));
  /** Read and validate a recording list for the requested visibility. */
  const readRecordings=async(visibility:string,signal?:AbortSignal)=>{
    const result=await api.api<List<Recording>&{visibility:string}>(leader+'/recordings?visibility='+idPath(visibility),undefined,{signal});
    if(result.visibility!==visibility||!Array.isArray(result.items)||result.items.some(/** Test the entry against the RecordingList selection condition. */ row=>typeof row?.id!=='string'||!Number.isSafeInteger(row.version)))
      throw Error('录音列表响应不完整');
    return result.items;
  };
  /** Apply a recording list to its matching active or deleted view. */
  function publish(items:Recording[],visibility:string){
    if(visibility==='deleted')management.deletedItems=items;
    else setActive(items);
    setVersion(/** Advance the refresh counter to invalidate the previous read. */ value=>value+1);
  }
  useEffect(/** Synchronize browser state for RecordingList with the current dependencies. */ ()=>{
    if(!canManage||lastTick.current===tick)return;
    lastTick.current=tick;
    if(management.busy||management.refreshing)return;
    const controller=new AbortController();
    const visibility=management.visibility;
    /** Return whether this recording refresh still belongs to the active idle view. */
    const ready=()=>api.current&&!controller.signal.aborted&&management.visibility===visibility&&!management.busy&&!management.refreshing;
    readRecordings(visibility,controller.signal).then(/** Process the settled asynchronous result for RecordingList. */ items=>{if(ready())publish(items,visibility);}).catch(/** Handle a rejected operation in RecordingList. */ ()=>{
      if(ready()){management.message='录音列表刷新失败，请重新读取。';setVersion(/** Advance the refresh counter to invalidate the previous read. */ value=>value+1);}
    });
    return /** Abort the operation when cancellation or timeout occurs. */ ()=>controller.abort();
  },[api,canManage,management,tick]);
  if(session.features?.recording!==true||config.features?.recording!==true)return <Empty>当前会话未开放录音记录。</Empty>;
  return <Read state={state} retry={canManage?/** Update initial reload from the current value or event. */ ()=>setInitialReload(/** Advance the refresh counter to invalidate the previous read. */ value=>value+1):refresh}>{/** Return whether the current API session and widget remain active. */ data=>{
    const items=active??data.items;
    /** Match a recording against the applied search across title and source text. */
    const matches=(row:Recording)=>matchesSearch(appliedQuery,row.title,row.filename,row.id,row.instruction?.text,row.transcript?.text);
    if(canManage)return <section className="formal-recordings"><LegacyHost revision={version+':'+appliedQuery} mount={/** Return whether the current API session and widget remain active. */ (root,current)=>renderRecordingManagement({
      root,items,matches,onSettled:settleSearch,state:management,api:api.api,/** Return whether both the API session and this mounted widget are current. */ isCurrent:()=>api.current&&current(),
      /** Navigate to the selected task, input, recording, or employee target. */
      onOpen:(row:Recording)=>open({kind:'recording',id:row.id}),
      /** Update active from the current control state. */
      onConfirmed:(message:string,result:{operation:string;recording?:Recording;items?:Recording[]})=>{
        management.message=message;
        if(result.operation==='restored'&&result.recording)management.deletedItems=management.deletedItems.filter(/** Test the entry against the RecordingList selection condition. */ (row:Recording)=>row.id!==result.recording?.id);
        if(result.operation==='deleted')setActive(items.filter(/** Test the entry against the RecordingList selection condition. */ row=>!result.items?.some(/** Test the entry against the RecordingList selection condition. */ deleted=>deleted.id===row.id)));
      },
      /** Update version from the current control state. */
      onChanged:async(snapshot?:{items:Recording[];visibility:string})=>{
        const visibility=management.visibility;
        try{
          const fresh=snapshot&&snapshot.visibility===visibility?snapshot.items:await readRecordings(visibility);
          if(current()&&api.current&&management.visibility===visibility)publish(fresh,visibility);
        }catch(error){
          if(!current()||!api.current||management.visibility!==visibility)return;
          management.message=(management.message?management.message+' ':'')+'列表刷新失败，请重新读取。';
          setVersion(/** Advance the refresh counter to invalidate the previous read. */ value=>value+1);
        }
      },
      readRecordings,
      /** Handle refreshed for RecordingList. */
      onRefreshed:(fresh:Recording[]|null,visibility:string)=>{if(current()&&fresh)publish(fresh,visibility);settleSearch();},
    })}/></section>;
    const visible=items.filter(matches);
    return visible.length?<div className="formal-list">{visible.map(/** Render one list entry in RecordingList. */ row=><button className="formal-row" key={row.id} onClick={/** Navigate to the selected task, input, recording, or employee target. */ ()=>open({kind:'recording',id:row.id})}><span><strong>{row.title||row.filename}</strong><small>{fmt(row.created_at)} · {recordingStatus(row.workflow)}</small></span><span aria-hidden="true">›</span></button>)}</div>:<Empty>暂无录音</Empty>;
  }}</Read>;
}
/** Host recipient selection and retire attempts made obsolete by server versions. */
export function PersonSelection({api,id,refresh,open,binding,inline=false}:WithOpen & {id:string;refresh:()=>void;binding:string;inline?:boolean}) {
  const [version,setVersion]=useState(0);
  const attempts=personAttempts(binding);
  /** Trigger another read of the current recipient selection. */
  const reload=()=>setVersion(/** Advance the refresh counter to invalidate the previous read. */ v=>v+1);
  const state=useLoad(id+':'+version,/** Read the current recipient selection and its bound workflow versions. */ signal=>api.api<{recording_id:string;state:string;stale?:boolean;selection_version:number;action_id:string;recording_version:number}>(leader+'/person-selections/'+idPath(id),undefined,{signal}));
  return <Read state={state} retry={reload}>{/** Read the requested entry from the current store. */ detail=>{
    const attempt=attempts.get(detail.recording_id);
    if(attempt&&!attempt.busy&&(detail.state!=='pending'||detail.stale===true||detail.selection_version!==attempt.body.selection_version||detail.action_id!==attempt.body.action_id||detail.recording_version!==attempt.body.recording_version))attempts.delete(detail.recording_id);
    return <div className={inline?'record-person-inline':'panel formal-panel record-person-panel'}><LegacyHost mount={/** Return whether the current API session and widget remain active. */ (root,current)=>renderPersonSelection({
    root,detail,api:api.api,/** Return whether both the API session and this mounted widget are current. */ isCurrent:()=>current()&&api.current,attempts,
    onRefresh:reload,/** Handle auth error for PersonSelection. */ onAuthError:()=>{},/** Refresh the surrounding workbench state. */ onApplied:()=>{refresh();if(!inline)open({kind:'recording',id});},
  })}/></div>;}}</Read>;
}
/** Read recording detail and poll processing state without overlapping requests. */
export function RecordingDetail({api,id,config,session,tick,refresh,open,onClose,onSettled}:WithOpen & RefreshProps & {id:string;config:Config;session:Session;onClose?:()=>void;onSettled?:()=>void}) {
  const [poll,setPoll]=useState(0);
  const state=useLoad(id+':'+tick+':'+poll,/** Read the requested recording and verify its identifier before rendering. */ signal=>api.api<Recording>(recordPath(id),undefined,{signal}).then(/** Process the settled asynchronous result for RecordingDetail. */ row=>assertId(row,id)));
  const value=state.value;
  const [stable,setStable]=useState<Recording>();
  useEffect(/** Synchronize browser state for RecordingDetail with the current dependencies. */ ()=>{if(value)setStable(value);},[value]);
  useEffect(/** Synchronize browser state for RecordingDetail with the current dependencies. */ ()=>{
    // Schedule only after a read settles. No overlapping requests or writes.
    if((value??stable)?.workflow?.state!=='processing'||(!value&&!state.error))return;
    const timer=window.setTimeout(/** Run the scheduled update for RecordingDetail. */ ()=>{if(document.visibilityState==='visible')setPoll(/** Advance the refresh counter to invalidate the previous read. */ v=>v+1);},state.error?5000:1500);
    /** Refresh processing state when the recording detail becomes visible again. */
    const visible=()=>{if(document.visibilityState==='visible')setPoll(/** Advance the refresh counter to invalidate the previous read. */ v=>v+1);};
    document.addEventListener('visibilitychange',visible);
    return/** Remove event listeners and release state owned by this mounted view. */ ()=>{clearTimeout(timer);document.removeEventListener('visibilitychange',visible);};
  },[value,stable,state.error]);
  return <>
    {stable&&<RecordingBody row={value??stable} stale={!value} readError={!!state.error} {...{api,config,refresh,open,onClose,onSettled}} canManage={session.features?.recording_management===true&&config.features?.recording_management===true} binding={scope(session)} selectionScope={personAttemptScope(session)}/>}
    {(!stable||state.error)&&<Read state={state} retry={refresh}>{/** Render no additional content for this resolved state. */ ()=>null}</Read>}
  </>;
}
/** Render recording evidence and guarded editing, cancellation, and deletion actions. */
function RecordingBody({row,stale,readError,api,config,refresh,open,binding,selectionScope,canManage,onClose,onSettled}:WithOpen & {row:Recording;stale:boolean;readError:boolean;config:Config;refresh:()=>void;binding?:string;selectionScope:string;canManage:boolean;onClose?:()=>void;onSettled?:()=>void}) {
  const [resolveLocked,setResolveLocked]=useState(false);
  const currentText=row.instruction?.text??row.transcript?.text??'';
  const draft=useLocalEdit<{version:number;text:string}|null>(binding?'a1-v2-record-edit:'+binding+':'+row.id:'',null,/** Accept a recovered instruction edit only when its version and text types are valid. */ value=>{
    if(!value||typeof value!=='object')return false;
    const edit=value as {version?:number;text?:string};
    return Number.isSafeInteger(edit.version)&&typeof edit.text==='string';
  });
  const pending=useAttempt(binding?'a1-v2-record-pending:'+binding+':'+row.id:'');
  const cancellation=useAttempt(binding?'a1-v2-record-cancel:'+binding+':'+row.id:'');
  const deletion=useAttempt(binding?'a1-v2-record-delete:'+binding+':'+row.id:'');
  const edited=draft.value?.text;
  const draftStale=!!draft.value&&draft.value.version!==row.version;
  const mutation=useMutation();
  useEditorState({dirty:draft.dirty,busy:mutation.busy,error:draft.error});
  const audio=sameAudio(row.audio_url);
  const selected=row.workflow?.person_selection;
  const code=row.workflow?.code;
  const resolvedTaskIds=(row.dispatch as (Recording['dispatch'] & {resource_ids?:string[]})|undefined)?.resource_ids??[];
  const guidance=code?recordingGuidance[code]:undefined;
  const attention=row.workflow?.state==='needs_attention'&&['MODEL_ATTENTION_REQUIRED','MULTI_ACTION_REVIEW_REQUIRED'].includes(code??'')?row.workflow.attention:undefined;
  const instructionField=useRef<HTMLTextAreaElement>(null);
  const editDetails=useRef<HTMLDetailsElement>(null);
  const revealEdit=!!(draft.dirty||pending.attempt||pending.error||draft.error||draftStale||mutation.feedback);
  const [editOpen,setEditOpen]=useState(revealEdit);
  useEffect(/** Synchronize browser state for RecordingBody with the current dependencies. */ ()=>{if(revealEdit)setEditOpen(true);},[revealEdit,row.version,draftStale,!!pending.attempt,!!pending.error,!!draft.error,draft.dirty,mutation.feedback]);
  /** Reveal the instruction editor and focus it after the layout updates. */
  function focusInstruction(){setEditOpen(true);if(editDetails.current)editDetails.current.open=true;requestAnimationFrame(/** Run the scheduled update for focusInstruction. */ ()=>requestAnimationFrame(/** Run the scheduled update for focusInstruction. */ ()=>{instructionField.current?.focus();instructionField.current?.scrollIntoView({block:'center',behavior:'auto'});}));}
  const sourceProvider=row.transcript?.provider;
  const provider=typeof sourceProvider==='string'?sourceProvider:
    sourceProvider&&typeof sourceProvider.name==='string'?sourceProvider.name:undefined;
  const completeness=row.transcript?.completeness;
  const evidence=row.transcript?.evidence_kind;
  const disabled=resolveLocked||stale||mutation.busy||!!cancellation.attempt||!!cancellation.error||!!deletion.attempt||!!deletion.error||row.deleted||!audio||row.workflow?.state==='processing'||row.workflow?.state==='unknown'||config.workflow?.instruction_update_enabled!==true;
  /** Save the version-bound edited instruction or read current state for an unresolved original attempt. */
  async function save(event?:FormEvent,confirmedText?:string) {
    event?.preventDefault();
    if(confirmedText!==undefined){
      try{if(JSON.parse(localStorage.getItem('a1-v2-record-edit:'+binding+':'+row.id)??'null')?.text!==confirmedText)return;}catch{return;}
    }
    if(disabled||pending.error||draft.error||draftStale&&!pending.attempt)return;
    await mutation.run(/** Perform the guarded mutation for save. */ async()=>{
      const resources=row.instruction?.resources??[];
      if(resources.some(/** Test the entry against the save selection condition. */ resource=>!Number.isSafeInteger(resource.version)))throw Error('任务关联版本不完整');
      if(pending.attempt){
        await api.api(recordPath(row.id));
        throw Error('已读取当前录音。原提交回执仍待核对，未再次提交。');
      }
      const body={version:row.version,input_version:row.instruction?.version??null,
        resource_versions:Object.fromEntries(resources.map(/** Build one derived entry for save. */ resource=>[resource.resource_id,resource.version])),idempotency_key:crypto.randomUUID(),text:(confirmedText??edited??currentText).trim()};
      // Persist this exact request before the write; an uncertain response may only trigger a read.
      pending.save({path:recordPath(row.id)+'/instruction',body});
      try{
        const response=await api.api<{recording:Recording;instruction?:Recording['instruction'];external_notifications_sent:boolean}>(recordPath(row.id)+'/instruction',body);
        if(response.recording?.id!==row.id||response.recording.version<=body.version||response.instruction?.text!==body.text)throw Error('指令保存结果待核对');
        pending.save(null);draft.clear();refresh();
      }catch(error){if(editorRejected(error))pending.save(null);throw error;}
    });
  }
  const editor=!row.deleted&&<details ref={editDetails} className={`record-edit${row.workflow?.state==='needs_attention'?' is-secondary':guidance?.edit?' is-primary':['dispatched','dispatched_by_items','updated'].includes(row.dispatch?.state??'')?' is-secondary':''}`} open={editOpen} onToggle={/** Update edit open from the current value or event. */ event=>setEditOpen(event.currentTarget.open)}><summary onClick={/** Reveal and focus the original instruction editor. */ event=>{if(!editDetails.current?.open){event.preventDefault();focusInstruction();}}}>改原话</summary>
      <form className="formal-form" onSubmit={save}><label>指令正文<textarea ref={instructionField} aria-describedby="record-instruction-help" maxLength={10000} required value={String(pending.attempt?.body.text??edited??currentText)} readOnly={disabled||!!pending.attempt||draftStale} onChange={/** Persist the requested edit or message operation. */ event=>draft.write({version:row.version,text:event.target.value})}/></label>
        <small id="record-instruction-help">{pending.attempt?'上次提交结果尚未确认，只核对原提交，请勿重复下派。':disabled?'当前暂不可编辑，请先核对处理状态。':'修改正文后可保存并处理；原录音会保留，无需重新录音。'}</small>
        <button type="submit" className="formal-primary" disabled={disabled||!!pending.error||draft.error||(!pending.attempt&&(draftStale||!edited?.trim()||edited===currentText))}>{pending.attempt?'读取当前录音状态':'保存并处理指令'}</button>
        {(draft.error||pending.error)&&<p role="alert">本机编辑记录无法保存或核对，请先复制正文。</p>}
        {draftStale&&!pending.attempt&&<p role="status">录音版本已更新，原正文已保留。核对最新版本后再继续。</p>}
        {draftStale&&!pending.attempt&&<button type="button" onClick={/** Persist the requested edit or message operation. */ ()=>draft.write({version:row.version,text:edited??''})}>按当前版本继续编辑</button>}
        {draft.dirty&&!pending.attempt&&<button type="button" onClick={draft.clear}>放弃本机草稿</button>}
        {mutation.feedback&&<p className="error-banner" role="alert">{mutation.feedback}</p>}
      </form>
    </details>;
  const inlineSelection=selected?.state==='pending';
  const needsAction=!!guidance||['needs_attention','blocked','failed','unknown'].includes(row.workflow?.state??'');
  const succeeded=row.workflow?.state==='succeeded';
  const hasCard=!!attention||inlineSelection||needsAction||succeeded;
  const dispatched=['dispatched','dispatched_by_items','updated'].includes(row.dispatch?.state??'');
  // Only cleanly absent legacy recovery records may enter the new resolve flow.
  const legacyRecovery=row.workflow?.state==='needs_attention'&&(()=>{
    try{
      if(localStorage.getItem(`a1:recording-attention-resolved:v1:${row.id}`)!==null)return true;
      const prefix=`a1:recording-assignment:v1:${row.id}:`;
      for(let i=0;i<localStorage.length;i++){
        const key=localStorage.key(i);
        if(key===null||key.startsWith(prefix))return true;
      }
      return false;
    }catch{return true;}
  })();
  return <>
    <section className="panel formal-panel record-detail-head"><span className="record-status review">{recordingStatus(row.workflow)}</span>
      {row.workflow?.retry&&<small className="record-retry">已自动重试 {row.workflow.retry.count} 次</small>}
      <h2>{row.title||row.filename}</h2>
      <p>{fmt(row.created_at)}</p>
      {!row.deleted&&<RecordingTimeline flow={row.workflow} audioSaved={!!row.sha256} transcribed={!!row.transcript} readError={readError}/>}
      {row.deleted&&<p>已删除</p>}{audio&&!row.deleted&&<audio controls preload="none" src={audio}/>}
    </section>
    {!row.deleted&&['needs_attention','unknown','failed','blocked'].includes(row.workflow?.state??'')&& (legacyRecovery?<RecordingAttention key={row.id+':'+row.version} attention={row.workflow?.attention??{reasons:[],actions:[]}} transcript={row.transcript?.text??currentText} disabled={disabled||!!pending.attempt||!!pending.error||draft.dirty} request={api.api} recordingId={row.id} recordingVersion={row.version} onResolved={refresh} open={open} onEdit={focusInstruction} onConfirm={text=>{draft.write({version:row.version,text});void save(undefined,text);}}/>:<RecordingResolve key={row.id+':'+row.version} {...{row,api,refresh,open,onClose}} onLockedChange={setResolveLocked} disabled={stale||mutation.busy||!!pending.attempt||!!pending.error||!!cancellation.attempt||!!cancellation.error||!!deletion.attempt||!!deletion.error||draft.dirty}/>) }
    {!row.deleted&&hasCard&&!['needs_attention','unknown','failed','blocked'].includes(row.workflow?.state??'')&&<section className={`record-action${succeeded&&!attention&&!inlineSelection&&!needsAction?' record-action-done':''}`}>
      {needsAction?<><p className="record-kicker">{guidance?.edit?'还差 1 步就能下派':'先别重复提交'}</p><h3 className="recording-guidance"><strong>{guidance?.title||'请核对处理结果'}</strong></h3><p className="why">{guidance?.text||'当前处理未能确认完成。请刷新状态、查看关联结果；若仍未恢复，请保留录音并反馈。'}</p><blockquote className="record-quote"><small>你说的</small>{row.transcript?.text??currentText}</blockquote>
        {!guidance?.edit&&<button type="button" className="record-secondary" disabled={mutation.busy||stale} onClick={refresh}>刷新处理状态</button>}</>:
      <><p className="record-kicker">{(row.instruction?.resources.length||resolvedTaskIds.length)?`已下派 ${row.instruction?.resources.length||resolvedTaskIds.length} 件`:'已处理'}</p>
        {dispatched&&<p className="rr-success" role="status">{(row.instruction?.resources.length??0)>1?`✓ 已下派 ${row.instruction!.resources.length} 项`:`✓ 已下派给 ${row.instruction?.resources[0]?.assignee?.name??'接收人'}`}</p>}
        <div className="record-result">
          {row.dispatch?.state==='dispatched_by_items'&&resolvedTaskIds.map(/** Render one list entry in RecordingBody. */ (id,index)=><button type="button" key={id} onClick={/** Navigate to the selected task, input, recording, or employee target. */ ()=>open({kind:'task',id})}>查看任务 {index+1}</button>)}
          {row.instruction?.input_id&&<button onClick={/** Navigate to the selected task, input, recording, or employee target. */ ()=>open({kind:'input',id:row.instruction!.input_id})}>查看任务拆分和结果</button>}
      {row.instruction?.resources.map(/** Render one list entry in RecordingBody. */ resource=><button key={resource.resource_id} className="formal-row" onClick={/** Navigate to the selected task, input, recording, or employee target. */ ()=>open({kind:'task',id:resource.resource_id})}><span><strong>{resource.title}</strong><small>{kinds[resource.category]} · {statuses[resource.status]||resource.status}{resource.due_at&&<> · 截止 {fmt(resource.due_at)}</>}</small></span><span aria-hidden="true">›</span></button>)}
      <Results items={row.instruction?.query_receipts??[]} open={open}/>
        </div></>}
      {!attention&&!inlineSelection&&editor}
      <p className="record-safe"><span>工作台状态 {dispatchLabels[row.dispatch?.state??'']||'待核对'}{row.dispatch?.state==='dispatched_by_items'?` ${resolvedTaskIds.length} 件`:''}</span>{!dispatched&&<span>尚未下派，确认后才会发给对方</span>}</p>
    </section>}
    {(!hasCard||!!attention||inlineSelection||['needs_attention','unknown','failed','blocked'].includes(row.workflow?.state??''))&&editor}
    <details className="record-more"><summary>原话、版本与更多<span>{(code||provider||evidence||completeness?3:2)+(!row.deleted&&(row.asr_job_id||!row.transcript)?1:0)} 项</span></summary>
      <div className="record-source"><h3>原始转写</h3>
      {row.transcript?<><p className="original-text">{row.transcript.text}</p><small>{[transcriptCompleteness[completeness??'']||'完整性待核对',transcriptEvidence[evidence??'']||transcriptEvidence[provider??'']].filter(Boolean).join(' · ')}</small></>:<Empty>服务端暂无原始转写</Empty>}
      {!!row.instruction?.history.length&&<details><summary>原指令修订记录</summary>{row.instruction.history.map(/** Render one list entry in RecordingBody. */ entry=><div className="formal-entry" key={entry.revision}><small>{fmt(entry.changed_at)}</small><p className="original-text">{entry.text}</p></div>)}</details>}
      </div>
      {(code||provider||evidence||completeness)&&<details><summary>技术详情</summary>
        {code&&<p>处理代码 <code>{code}</code></p>}
        {provider&&<p>转写提供方 <code>{provider}</code></p>}
        {completeness&&<p>完整性标识 <code>{completeness}</code></p>}
        {evidence&&<p>来源标识 <code>{evidence}</code></p>}
      </details>}
      <details className="record-deadline-rules"><summary>常用时间默认规则</summary><p>上午／早上／早晨 12:00；下午／下班／收工 17:00；晚上／今晚 20:00；今天内／当天完成 23:59。</p><p>上班 09:00；中午 12:00；午饭前 11:30；午饭后完成 13:00；午休前 11:30，午休期间完成／结束前 12:30。</p><p>明确钟点优先。未说日期按录音当天；时间已过不会自动顺延。任务下方会显示实际截止时间。</p></details>
      {!row.deleted&&(row.asr_job_id||!row.transcript)&&<TranscriptionControls api={api} recordingId={row.id} jobId={row.asr_job_id} sha={row.sha256} binding={binding}/>}
    </details>
    {canManage&&<RecordingCancel {...{row,stale,api,mutation,refresh}} pending={cancellation} blocked={resolveLocked||draft.dirty||!!pending.attempt||!!pending.error||draft.error||!binding||!!deletion.attempt||!!deletion.error}/>}
    {canManage&&<RecordingDelete {...{row,stale,api,mutation,deletion,refresh,onClose,onSettled}} blocked={resolveLocked||draft.dirty||!!pending.attempt||!!pending.error||draft.error||!binding||!!cancellation.attempt||!!cancellation.error}/>}

  </>;
}

/** Confirm cancellation against a recording version and recover uncertain results by reading. */
function RecordingCancel({row,stale,api,mutation,pending,refresh,blocked}:{row:Recording;stale:boolean;api:FormalApi;mutation:ReturnType<typeof useMutation>;pending:ReturnType<typeof useAttempt>;refresh:()=>void;blocked:boolean}) {
  const [confirmation,setConfirmation]=useState<number|null>(null);
  const [feedback,setFeedback]=useState('');
  const disabled=stale||mutation.busy||blocked||!!pending.error;
  /** Clear confirmed recording-operation evidence and refresh the displayed state. */
  const finish=()=>{pending.save(null);setConfirmation(null);setFeedback('已取消下派，录音已保留。');refresh();};
  /** Submit cancellation only for the confirmed current processing version. */
  function cancel(){
    if(disabled||confirmation!==row.version||pending.attempt||row.deleted||row.workflow?.state!=='processing')return;
    void mutation.run(/** Perform the guarded mutation for cancel. */ async()=>{
      const body={idempotency_key:crypto.randomUUID(),version:confirmation};
      pending.save({path:recordPath(row.id)+'/cancel-dispatch',body});
      try{
        const result=await api.api<{operation:string;recording:Recording}>(recordPath(row.id)+'/cancel-dispatch',body);
        if(result.operation!=='dispatch_cancelled'||result.recording?.id!==row.id||result.recording.version<=body.version||result.recording.workflow?.code!=='OWNER_CANCELLED_DISPATCH')throw Error('取消结果待核对');
        finish();
      }catch(error){
        if(editorRejected(error)){pending.save(null);setConfirmation(null);setFeedback('未能取消，处理状态可能已变化。请刷新详情；已经下派的任务不会撤回。');}
        else setFeedback('取消结果待核对，请读取当前状态，不会重复提交。');
      }
    });
  }
  /** Read current recording state to resolve an uncertain operation without resubmitting. */
  function verify(){void mutation.run(/** Perform the guarded mutation for verify. */ async()=>{
    const current=assertId(await api.api<Recording>(recordPath(row.id)),row.id);
    if(current.workflow?.code==='OWNER_CANCELLED_DISPATCH')finish();
    else {setFeedback('当前尚未确认取消，原请求仍保留；未重复提交。');refresh();}
  });}
  if(!pending.attempt&&!pending.error&&row.workflow?.state!=='processing')return feedback?<p role="status">{feedback}</p>:null;
  return <section className="record-detail-delete" aria-label="取消下派">
    {pending.error?<p role="alert">本机取消记录无法读取，请保留浏览器数据后重试。</p>:pending.attempt?<><p role="status">{feedback||'上次取消结果待核对。'}</p><button disabled={mutation.busy} onClick={verify}>读取取消下派状态</button></>:confirmation===null?<>
      <button type="button" className="record-delete-button" disabled={disabled} onClick={/** Update confirmation from the current value or event. */ ()=>setConfirmation(row.version)}>取消下派</button><small>停止当前处理，保留录音</small>
    </>:<div className="record-delete-confirm"><h3>确认取消下派？</h3><p>停止这条录音的后续处理，录音仍然保留。已发出的识别请求可能仍会完成，但不会继续生成任务。已下派的任务不撤回。</p>
      {confirmation!==row.version&&<p role="alert">录音状态已变化，请返回后重新确认。</p>}
      <div><button disabled={mutation.busy} onClick={/** Update confirmation from the current value or event. */ ()=>setConfirmation(null)}>返回</button><button className="record-delete-button" disabled={disabled||confirmation!==row.version} onClick={cancel}>确认取消下派</button></div></div>}
    {!pending.attempt&&feedback&&<><p role="status">{feedback}</p><button disabled={mutation.busy} onClick={refresh}>刷新录音详情</button></>}
  </section>;
}

/** Confirm recording deletion while preserving linked tasks and pending evidence. */
function RecordingDelete({row,stale,api,mutation,deletion,refresh,onClose,onSettled,blocked}:{row:Recording;stale:boolean;api:FormalApi;mutation:ReturnType<typeof useMutation>;deletion:ReturnType<typeof useAttempt>;refresh:()=>void;onClose?:()=>void;onSettled?:()=>void;blocked:boolean}) {
  const [confirmation,setConfirmation]=useState<number|null>(null);
  const [feedback,setFeedback]=useState('');
  const disabled=stale||mutation.busy||blocked||!!deletion.error;
  const changed=confirmation!==null&&confirmation!==row.version;
  /** Clear confirmed recording-operation evidence and refresh the displayed state. */
  const finish=()=>{deletion.save(null);setConfirmation(null);setFeedback('录音已删除，可在“查看已删除录音”中恢复。已下派任务不受影响。');refresh();(onSettled??onClose)?.();};
  /** Submit the confirmed deletion using the original task or recording version. */
  function remove(){
    if(disabled||changed||confirmation===null||deletion.attempt||row.deleted)return;
    void mutation.run(/** Perform the guarded mutation for remove. */ async()=>{
      setFeedback('');
      const body={idempotency_key:crypto.randomUUID(),items:[{recording_id:row.id,version:confirmation}]};
      deletion.save({path:leader+'/recordings/delete',body});
      try{
        const result=await api.api<{operation:string;tasks_preserved:boolean;items:Recording[]}>(leader+'/recordings/delete',body);
        const item=result.items?.[0];
        if(result.operation!=='deleted'||result.tasks_preserved!==true||result.items.length!==1||item?.id!==row.id||item.deleted!==true||!Number.isSafeInteger(item.version)||item.version<=confirmation)throw Error('删除结果尚未确认');
        finish();
      }catch(error){
        if(editorRejected(error)){deletion.save(null);setConfirmation(null);setFeedback('未能删除，录音状态可能已变化。请刷新详情后重新确认。');}
        else setFeedback('删除结果尚未确认，请读取此条录音的当前状态，不会重复提交删除。');
      }
    });
  }
  /** Read current recording state to resolve an uncertain operation without resubmitting. */
  function verify(){
    if(mutation.busy)return;
    void mutation.run(/** Perform the guarded mutation for verify. */ async()=>{
      const current=assertId(await api.api<Recording>(recordPath(row.id)),row.id);
      if(current.deleted===true)finish();
      else {setFeedback('当前尚未确认删除，原请求仍保留；未重复提交。');refresh();}
    });
  }
  return <section className="record-detail-delete" aria-label="删除录音">
    {deletion.error?<p role="alert">本机删除记录无法读取，请保留浏览器数据后重试。</p>:deletion.attempt?<>
      <p role="status">{feedback||'上次删除结果尚未确认。'}</p><button type="button" disabled={mutation.busy} onClick={verify}>读取此条录音的删除状态</button>
    </>:row.deleted?<p role="status">{feedback||'此录音已删除，可在“查看已删除录音”中恢复。'}</p>:confirmation===null?<>
      <button type="button" className="record-delete-button" disabled={disabled} onClick={/** Update feedback from the current control state. */ ()=>{setFeedback('');setConfirmation(row.version);}}>删除此条录音</button>
      <small>可恢复，不会删除已下派的任务</small>
      {blocked&&<p>请先保存或放弃未提交的编辑，并核对未完成的提交。</p>}
    </>:<div className="record-delete-confirm">
      <h3>确认删除此条录音？</h3><p>录音将移至已删除列表，可恢复。已下派的任务不会删除。{row.workflow?.state==='processing'?'正在进行的录音处理将停止。':''}</p>
      {changed&&<p role="alert">录音状态已变化，请取消后重新确认。</p>}
      <div><button type="button" disabled={mutation.busy} onClick={/** Update confirmation from the current value or event. */ ()=>setConfirmation(null)}>取消</button><button type="button" className="record-delete-button" disabled={disabled||changed} onClick={remove}>确认删除此条录音</button></div>
    </div>}
    {!deletion.attempt&&feedback&&!row.deleted&&<p role="status">{feedback}</p>}
    {!deletion.attempt&&feedback&&!row.deleted&&<button type="button" disabled={mutation.busy} onClick={refresh}>刷新录音详情</button>}
  </section>;
}

type Action = {action_id:string;category:string;title:string;assignee_id?:string|null;due_at?:string|null;no_due?:boolean;linked_task_id?:string|null;issues?:string[];person_resolution?:{selected_id?:string;basis?:string[]}};
type Input = {id:string;version:number;text:string;state:string;actions:Action[];results?:Outcome[];created_at?:string;source_type?:string;source_id?:string;can_delete?:boolean};
/** Recognize definite editor rejections, excluding timeout and throttling responses. */
const editorRejected=(error:unknown)=>definitelyRejected(error)&&![408,429].includes(error.status);
type RequestAttempt = {path:string;body:Record<string,unknown>};
/** Recover raw local request evidence without treating corrupt falsy values as absent. */
function useAttempt(key:string) {
  const [initial]=useState(/** Initialize recovered or derived state for useAttempt. */ ()=>{
    let raw:unknown=null,present=false;
    try{
      if(key){
        const stored=localStorage.getItem(key);
        if(stored!==null){present=true;raw=JSON.parse(stored) as unknown;}
      }
      return {raw,present,error:''};
    }
    catch{return {raw:null,present:true,error:'本机原请求记录无法读取，已停止提交。'};}
  });
  // Callers that already understand a specific request shape keep using `attempt`;
  // consumers that validate shapes use the untouched `rawAttempt` plus `present`
  // (a stored JSON null/false/0/"" is still a corrupted record, not "no record").
  const [rawAttempt,setRawAttempt]=useState<unknown>(initial.raw);
  const [present,setPresent]=useState(initial.present);
  const [error,setError]=useState(initial.error);
  /** Persist or remove the exact original attempt before updating its in-memory state. */
  function save(value:RequestAttempt|null) {
    if(error||!key)throw Error(error||'当前账号范围无法核对');
    if(value)localStorage.setItem(key,JSON.stringify(value));else localStorage.removeItem(key);
    setRawAttempt(value);
    setPresent(!!value);
  }
  // Cleanup must not be able to block a completed request or trigger a resend.
  // Returns whether the persistent record was actually removed.
  /** Remove local request evidence and report whether persistent cleanup succeeded. */
  function discard():boolean {
    let removed=true;
    try {if(key)localStorage.removeItem(key);} catch {removed=false;}
    setRawAttempt(null);
    setPresent(false);
    if(removed)setError('');
    return removed;
  }
  return {attempt:rawAttempt as RequestAttempt|null,rawAttempt,present,save,discard,error};
}
/** Build the account, input, and version-specific local edit slot. */
const editStorageKey=(binding:string,inputId:string,version:number)=>'a1-v2-action-edit:'+binding+':'+inputId+':'+version;
/** Build the account-bound input migration recovery slot. */
const recoveryStorageKey=(binding:string,inputId:string)=>'a1-v2-action-edit-recovery:'+binding+':'+inputId;
type StoredOperation='confirm'|'review-directory';
type MigrationRecord={version:1;binding:string;input_id:string;from_version:number;to_version:number;path:string;idempotency_key:string;actions:Action[];created_at:string};
/** Recognize supported input confirmation and directory-review endpoint suffixes. */
const storedOperation=(path:unknown):StoredOperation|undefined=>typeof path!=='string'?undefined:path.endsWith('/review-directory')?'review-directory':path.endsWith('/confirm')?'confirm':undefined;
/** Return whether the value is a non-null object rather than an array. */
function isPlainRecord(value:unknown):value is Record<string,unknown> {
  return typeof value==='object'&&value!==null&&!Array.isArray(value);
}
// A request attempt is only usable for the draft it was stored for. Validate the whole
// shape before any use; malformed records must reach the recovery UI instead of rendering.
/** Validate stored request scope and shape before recovery can use its fields. */
function requestAttemptProblem(input:Input,attempt:unknown):string {
  if(!isPlainRecord(attempt))return '本机原请求记录无法读取，已停止提交。';
  const path=attempt.path;
  if(typeof path!=='string'||!path)return '本机原请求记录无法读取，已停止提交。';
  const operation=storedOperation(path);
  if(!operation)return '本机原请求记录无法读取，已停止提交。';
  if(path!=='/inputs/'+idPath(input.id)+'/'+operation)return '本机原请求记录与当前草稿不一致，已停止提交。';
  const body=attempt.body;
  if(!isPlainRecord(body))return '本机原请求记录不完整，已停止提交。';
  if(!Number.isSafeInteger(body.version)||typeof body.idempotency_key!=='string'||!body.idempotency_key)return '本机原请求记录不完整，已停止提交。';
  if(body.manual_text_usable!==undefined&&typeof body.manual_text_usable!=='boolean')return '本机原请求记录不完整，已停止提交。';
  // The backend Confirm contract requires 1-20 Card items. A record that would be
  // rejected with 422 must reach the local recovery UI before any replay attempt.
  if(operation==='confirm'){
    const cards=body.actions;
    if(!Array.isArray(cards)||cards.length<1||cards.length>20)return '本机原请求记录不完整，已停止提交。';
    const categories=['report','confirmation','execution','query'];
    /** Accept a string or an omitted nullable field. */
    const optionalString=(value:unknown)=>value===undefined||value===null||typeof value==='string';
    for(const card of cards){
      if(!isPlainRecord(card))return '本机原请求记录不完整，已停止提交。';
      if(typeof card.action_id!=='string'||!card.action_id)return '本机原请求记录不完整，已停止提交。';
      if(typeof card.category!=='string'||!categories.includes(card.category))return '本机原请求记录不完整，已停止提交。';
      if(typeof card.title!=='string'||!card.title.trim()||card.title.length>1000)return '本机原请求记录不完整，已停止提交。';
      if(!optionalString(card.assignee_id)||!optionalString(card.due_at)||!optionalString(card.linked_task_id))return '本机原请求记录不完整，已停止提交。';
      if(card.no_due!==undefined&&typeof card.no_due!=='boolean')return '本机原请求记录不完整，已停止提交。';
      if(card.notify!==undefined&&typeof card.notify!=='boolean')return '本机原请求记录不完整，已停止提交。';
    }
  }
  return '';
}
/** Validate that local action identifiers and titles match the expected action sequence. */
function validEditedActions(value:unknown,expected:Action[]):value is Action[] {
  return Array.isArray(value)&&value.length===expected.length&&value.every(/** Test the entry against the validEditedActions selection condition. */ (action,index)=>{
    if(!action||typeof action!=='object')return false;
    const item=action as Action;
    return typeof item.action_id==='string'&&item.action_id.length>0&&item.action_id===expected[index]?.action_id&&typeof item.title==='string';
  });
}
/** Read JSON while distinguishing missing, unreadable, and corrupt storage. */
function readStoredJson(key:string):{found:boolean;corrupt:boolean;value:unknown} {
  let raw:string|null=null;
  try{raw=localStorage.getItem(key);}catch{return {found:false,corrupt:true,value:null};}
  if(raw===null)return {found:false,corrupt:false,value:null};
  try{return {found:true,corrupt:false,value:JSON.parse(raw)};}catch{return {found:true,corrupt:true,value:null};}
}
/** Attempt local cleanup without interrupting a completed recovery. */
function removeStorageKey(key:string){try{localStorage.removeItem(key);}catch{}}
/** Merge editable local fields into reviewed actions matched by identifier. */
function mergeEditedActions(reviewed:Action[],local:Action[]):Action[] {
  return reviewed.map(/** Build one derived entry for mergeEditedActions. */ action=>{
    const edited=local.find(/** Test the entry against the mergeEditedActions selection condition. */ item=>item.action_id===action.action_id);
    if(!edited)return action;
    return {...action,category:edited.category,title:edited.title,assignee_id:edited.assignee_id,due_at:edited.due_at,no_due:edited.no_due,linked_task_id:edited.linked_task_id};
  });
}
/** Format recovered action fields as text for manual preservation. */
function recoveryActionsText(actions:Action[]):string {
  return actions.map(/** Build one derived entry for recoveryActionsText. */ (action,index)=>[
    '事项 '+(index+1)+'：'+action.title,
    '类型：'+(kinds[action.category]||action.category),
    '接收人：'+(action.assignee_id||action.person_resolution?.selected_id||'未选择'),
    '期限：'+(action.no_due?'不设截止时间':action.due_at||'未选择'),
    '关联任务：'+(action.linked_task_id||'无'),
  ].join('\n')).join('\n\n');
}
/** Validate migration identity and target version, distinguishing obsolete recovery records. */
function parseMigrationRecord(value:unknown,binding:string,input:Input):MigrationRecord|'stale'|null {
  if(!value||typeof value!=='object')return null;
  const record=value as Partial<MigrationRecord>;
  if(record.version!==1||record.binding!==binding||record.input_id!==input.id)return null;
  if(!Number.isSafeInteger(record.from_version)||!Number.isSafeInteger(record.to_version))return null;
  if(record.to_version!==input.version)return record.to_version!<input.version?'stale':null;
  if(!(record.from_version!<record.to_version))return null;
  if(typeof record.path!=='string'||storedOperation(record.path)!=='review-directory'||!record.path.startsWith('/inputs/'+idPath(input.id)+'/'))return null;
  if(typeof record.idempotency_key!=='string'||!record.idempotency_key)return null;
  if(!validEditedActions(record.actions,input.actions??[]))return null;
  return record as MigrationRecord;
}
/** Preserve reviewed edits at the target version and report storage failures. */
function saveReviewedActions(record:MigrationRecord):{ok:true}|{ok:false;message:string} {
  const message='目录重审已完成，但修改未能保存到本机（本机存储空间不足或不可用）。请保持页面打开，重试保存或复制修改内容；重试不会重复重审。';
  try{localStorage.setItem(recoveryStorageKey(record.binding,record.input_id),JSON.stringify(record));}catch{}
  const editKey=editStorageKey(record.binding,record.input_id,record.to_version);
  const existing=readStoredJson(editKey);
  if(existing.found&&!existing.corrupt&&validEditedActions(existing.value,record.actions))return {ok:true};
  try{localStorage.setItem(editKey,JSON.stringify(record.actions));}catch{return {ok:false,message};}
  return {ok:true};
}
/** Recognize an older validated directory-review attempt for this input. */
function attemptReviewState(input:Input,attempt:unknown):{requestVersion:number;idempotencyKey:string;path:string}|null {
  if(requestAttemptProblem(input,attempt))return null;
  if(!isPlainRecord(attempt))return null;
  const path=attempt.path as string;
  if(storedOperation(path)!=='review-directory')return null;
  const body=attempt.body as Record<string,unknown>;
  const requestVersion=Number(body.version),idempotencyKey=body.idempotency_key as string;
  if(!Number.isSafeInteger(requestVersion)||typeof idempotencyKey!=='string'||!idempotencyKey)return null;
  if(requestVersion>=input.version)return null;
  return {requestVersion,idempotencyKey,path};
}
/** Recover migration evidence or reconstruct it from versioned local edits. */
function findRecovery(binding:string,input:Input,attempt:unknown):MigrationRecord|null {
  const key=recoveryStorageKey(binding,input.id);
  const stored=readStoredJson(key);
  if(stored.found){
    if(stored.corrupt)removeStorageKey(key);
    else {
      const parsed=parseMigrationRecord(stored.value,binding,input);
      if(parsed==='stale')removeStorageKey(key);
      else if(parsed)return parsed;
      else removeStorageKey(key);
    }
  }
  const state=attemptReviewState(input,attempt);
  if(!state)return null;
  const current=readStoredJson(editStorageKey(binding,input.id,input.version));
  if(current.found&&!current.corrupt&&validEditedActions(current.value,input.actions??[])){
    // A previous migration already wrote the target version but left the request
    // record behind (cleanup failure/crash). Keep the target edits and clean up.
    return {version:1,binding,input_id:input.id,from_version:state.requestVersion,to_version:input.version,path:state.path,idempotency_key:state.idempotencyKey,actions:current.value,created_at:new Date().toISOString()};
  }
  const saved=readStoredJson(editStorageKey(binding,input.id,state.requestVersion));
  if(!saved.found||saved.corrupt||!validEditedActions(saved.value,input.actions??[]))return null;
  return {version:1,binding,input_id:input.id,from_version:state.requestVersion,to_version:input.version,path:state.path,idempotency_key:state.idempotencyKey,actions:mergeEditedActions(input.actions??[],saved.value),created_at:new Date().toISOString()};
}
/** Render the current instruction workflow stage. */
function WorkflowSteps({step}:{step:number}) {
  return <div className="steps" aria-label="指令工作流">{['记录安排','核对事项','处理结果'].map(/** Render one list entry in WorkflowSteps. */ (label,index)=><span key={label} className={step>=index?'active':''} aria-current={step===index?'step':undefined}><b>{index+1}</b>{label}</span>)}</div>;
}
/** Render manual instruction creation with local draft and uncertain-save recovery. */
export function Compose({api,binding,onDraft}:{api:FormalApi;binding:string;onDraft:(id:string,continueToReview:boolean)=>void}) {
  const draft=useLocalEdit(binding?'a1-v2-compose-edit:'+binding:'','',/** Accept only a string as the recovered text draft. */ value=>typeof value==='string');
  const mutation=useMutation();
  const storage=useAttempt(binding&&'a1-v2-create-draft:'+binding);
  useEditorState({dirty:draft.dirty,busy:mutation.busy,error:draft.error});
  /** Save the manual instruction once or locate the original draft after an uncertain save. */
  function submit(event:FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const continueToReview=(event.nativeEvent as SubmitEvent).submitter?.getAttribute('value')!=='save';
    void mutation.run(/** Perform the guarded mutation for submit. */ async()=>{
      if(storage.attempt){
        const list=await api.api<List<Input>>('/inputs');
        const result=list.items.find(/** Test the entry against the submit selection condition. */ item=>item.source_id===storage.attempt?.body.source_id&&item.text===storage.attempt?.body.text);
        if(!result)throw Error('未查到原草稿，提交仍待核对，未再次提交。');
        storage.save(null);draft.clear();onDraft(result.id,continueToReview);return;
      }
      const source=crypto.randomUUID();
      const write={path:'/inputs',body:{idempotency_key:source,source_id:source,source_type:'manual_text',entered_at:new Date().toISOString(),text:draft.value.trim(),transcript_status:'provided',transcript_completeness:'unknown'}};
      storage.save(write);
      try{
        const data=await api.api<Input>(write.path,write.body);
        if(!api.current)return;
        if(!data.id||data.source_id!==write.body.source_id||data.text!==write.body.text)throw Error('草稿保存回执无法对应');
        storage.save(null);draft.clear();onDraft(data.id,continueToReview);
      }catch(error){if(editorRejected(error))storage.save(null);throw error;}
    });
  }
  const locked=!!storage.error||draft.error||mutation.busy||(!storage.attempt&&!draft.value.trim());
  return <form className="formal-form modal-workflow compose-workflow" onSubmit={submit}>
    <div className="modal-content"><WorkflowSteps step={0}/><h3 className="compose-title">把安排说清楚，剩下的交给流程。</h3>
    <div className="field"><label>原始指令<textarea autoFocus required rows={6} maxLength={10000} placeholder="填写安排，明确负责人和截止时间" value={String(storage.attempt?.body.text??draft.value)} readOnly={mutation.busy||!!storage.attempt} onChange={/** Persist the requested edit or message operation. */ e=>draft.write(e.target.value)}/></label></div>
    <p className="compose-help">草稿保存后，可逐项核对事项类型、人员与截止时间。</p>
    {draft.dirty&&!storage.attempt&&<button className="text-button" type="button" onClick={draft.clear}>放弃本机草稿</button>}
    {(storage.error||draft.error)&&<p role="alert">{storage.error||'本机草稿保存失败，请先复制指令正文。'}</p>}
    {mutation.feedback&&<p className="error-banner" role="alert">{mutation.feedback}</p>}</div>
    <div className="modal-footer">{storage.attempt?<Button color="primary" type="submit" disabled={locked}>核对原草稿保存</Button>:<>
      <button type="submit" value="save" disabled={locked}>存草稿</button><button className="formal-primary" type="submit" value="continue" disabled={locked}>整理并核对<ArrowRight size={16}/></button></>}</div>
  </form>;
}
/** Render pending instruction drafts with swipe deletion and confirmation. */
export function DraftList({api,tick,refresh,open,session}:WithOpen & RefreshProps & {session:Session}) {
  const state=useLoad('drafts'+tick,/** Read the current instruction draft collection with cancellation support. */ signal=>api.api<List<Input>>('/inputs',undefined,{signal}));
  const [revealed,setRevealed]=useState<string|null>(null),[deleting,setDeleting]=useState<Input|null>(null);
  const [feedback,setFeedback]=useState('');
  const mutation=useMutation();
  const binding=scope(session);
  /** Clear draft deletion UI and refresh the list after confirmation. */
  function finishDelete(){setDeleting(null);setRevealed(null);setFeedback('草稿已删除');refresh();}
  return <><Read state={state} retry={refresh}>{/** Render only server inputs still in the draft state. */ data=>{
    const drafts=data.items.filter(/** Test the entry against the DraftList selection condition. */ item=>item.state==='draft');
    return drafts.length?<section className="draft-list" aria-label="指令草稿列表">
      <div className="draft-list-meta"><span>{drafts.length} 条待下派</span><small>点击继续编辑 · 左滑删除</small></div>
      {drafts.map(/** Render one list entry in DraftList. */ item=><SwipeDraft key={item.id} label={item.text} opened={revealed===item.id} onReveal={/** Update revealed from the current value or event. */ value=>setRevealed(value?item.id:null)} onOpen={/** Navigate to the selected task, input, recording, or employee target. */ ()=>open({kind:'input',id:item.id})} onDelete={/** Update feedback from the current control state. */ ()=>{mutation.setFeedback('');setDeleting(item);}} deletable={item.can_delete===true}>
        <span className="draft-label"><FileText aria-hidden="true" size={17}/><span>待下派</span><small>{item.actions?.length??0} 项事项</small></span>
        <strong className="draft-title">{item.text}</strong>
        <span className="draft-bottom"><span>{fmt(item.created_at)}</span><span>精确下派<ChevronRight size={16} aria-hidden="true"/></span></span>
      </SwipeDraft>)}
    </section>:<Empty>暂无待下派草稿</Empty>;
  }}</Read><p className="draft-feedback" role="status">{feedback}</p>
  <Popup visible={!!deleting} position="bottom" bodyClassName="sheet-popup draft-delete-sheet" onMaskClick={/** Update deleting from the current control state. */ ()=>{if(!mutation.busy)setDeleting(null);}} destroyOnClose>
    {deleting&&<DeleteDraftDialog key={deleting.id} {...{api,input:deleting,binding,mutation}} onClose={/** Update deleting from the current value or event. */ ()=>setDeleting(null)} onDeleted={finishDelete}/>}
  </Popup></>;
}
/** Delete the confirmed draft with its original request evidence and version. */
function DeleteDraftDialog({api,input,binding,mutation,onClose,onDeleted}:{api:FormalApi;input:Input;binding?:string;mutation:ReturnType<typeof useMutation>;onClose:()=>void;onDeleted:()=>void}) {
  const storage=useAttempt(binding?'a1-v2-input-delete:'+binding+':'+input.id:'');
  const blocked=!binding||!!storage.error;
  /** Submit the confirmed deletion using the original task or recording version. */
  function remove(){
    if(blocked)return;
    void mutation.run(/** Perform the guarded mutation for remove. */ async()=>{
      const write=storage.attempt??{path:'/inputs/'+idPath(input.id)+'/delete',body:{version:input.version,idempotency_key:crypto.randomUUID()}};
      if(!storage.attempt)storage.save(write);
      try{
        const result=assertId(await api.api<Input>(write.path,write.body),input.id);
        if(result.state!=='deleted'||result.version<=Number(write.body.version))throw Error('删除回执待核对，请读取当前草稿状态。');
        if(!api.current)return;
        storage.save(null);onDeleted();
      }catch(error){
        if(editorRejected(error)){
          storage.save(null);
          if(definitelyRejected(error)&&error.status===409)throw Error('草稿状态已变化，请返回刷新后重新确认。');
        }
        throw networkError('网络中断，删除结果待核对；请重试核对，不会重复删除。')(error);
      }
    });
  }
  return <div className="draft-delete-dialog"><span className="draft-delete-icon"><Trash2 size={24} aria-hidden="true"/></span><h2>删除这条草稿？</h2><p className="draft-delete-excerpt">{input.text}</p><p>删除后无法恢复，已下派的任务不受影响。</p>
    {storage.attempt&&<p role="status">上次删除请求结果待核对，将复用原请求标识核对，不会重复删除。</p>}
    {blocked&&<p role="alert" className="error-banner">{storage.error||'当前账号范围无法核对，不能发起删除。'}</p>}
    {mutation.feedback&&<p role="alert" className="error-banner">{mutation.feedback}</p>}
    <div className="draft-delete-actions"><button autoFocus type="button" disabled={mutation.busy} onClick={onClose}>保留草稿</button><button type="button" className="danger" disabled={mutation.busy||blocked} onClick={/** Run the confirmed removal action. */ ()=>void remove()}>{mutation.busy?'正在删除…':storage.attempt?'核对删除结果':'删除草稿'}</button></div></div>;
}
/** Render server-provided per-action outcomes and links to resulting resources. */
function Results({items,open}:{items:Outcome[];open:(target:Target)=>void}) {
  if(!items.length)return null;
  return <section className="formal-results result-panel"><WorkflowSteps step={2}/><h3>服务端事项结果</h3>{items.map(/** Render one list entry in Results. */ item=><div className="formal-entry" key={item.action_id+':'+item.resource_id}><strong>{kinds[item.category]||item.category}</strong>
    {item.message&&<p>{item.message}</p>}
    {item.resource_kind==='query_receipt'?<><p>查询回执 {item.resource_id}</p>{item.result&&<dl>{Object.entries(item.result.result??item.result).filter(/** Test the entry against the Results selection condition. */ ([,v])=>typeof v==='string'||typeof v==='number').map(/** Render one list entry in Results. */ ([key,v])=><div key={key}><dt>{({status:'当时状态',progress_percent:'当时进度',title:'任务标题',queried_at:'查询时间'} as Record<string,string>)[key]||key}</dt><dd>{String(v)}</dd></div>)}</dl>}
      {item.task_id&&<button onClick={/** Navigate to the selected task, input, recording, or employee target. */ ()=>open({kind:'task',id:item.task_id!})}>打开被查询任务</button>}</>:
      (item.resource_kind==='task'||item.resource_kind==='task_request')&&<button onClick={/** Navigate to the selected task, input, recording, or employee target. */ ()=>open({kind:'task',id:item.resource_id})}>查看工作台事项</button>}
  </div>)}</section>;
}
/** Read instruction detail and render its current review or result view. */
export function InputDetail({api,id,session,config,refresh,open}:WithOpen & {id:string;session:Session;config:Config;refresh:()=>void}) {
  const [version,reload]=useState(0);
  const state=useLoad(id+':'+version,/** Read the selected input and validate the response identifier. */ signal=>api.api<Input>('/inputs/'+idPath(id),undefined,{signal}).then(/** Process the settled asynchronous result for InputDetail. */ input=>assertId(input,id)));
  /** Reload this input detail and refresh the surrounding workbench. */
  const update=()=>{reload(/** Advance the refresh counter to invalidate the previous read. */ v=>v+1);refresh();};
  return <Read state={state} retry={update}>{/** Choose the confirmation editor only for enabled draft workflows; otherwise render server outcomes. */ input=>{
    const canConfirm=input.state==='draft'&&session.features?.manual_text===true&&session.features?.simulated_tasks===true&&config.features?.manual_text===true&&config.features?.simulated_tasks===true;
    return canConfirm?<ConfirmDraft key={input.version} {...{api,input,session}} restricted={scopedDirectory(config,session)} onChange={update}/>:
      <div className="modal-content"><h2>原始指令</h2><p className="original-text">{input.text}</p><small>{fmt(input.created_at)}</small><Results items={input.results??[]} open={open}/></div>;
  }}</Read>;
}
type Candidate = Employee & {authorization?:{allowed?:boolean};can_assign?:boolean};
/** Review extracted actions and preserve edits through directory version migration. */
function ConfirmDraft({api,input,session,restricted,onChange}:{api:FormalApi;input:Input;session:Session;restricted:boolean;onChange:()=>void}) {
  const [consent,setConsent]=useState(false);
  const binding=scope(session);
  const draft=useLocalEdit<Action[]>(binding?'a1-v2-action-edit:'+binding+':'+input.id+':'+input.version:'',input.actions??[],/** Validate recovered actions against current action identifiers and string titles. */ value=>Array.isArray(value)&&value.every(/** Test the entry against the ConfirmDraft selection condition. */ (action,index)=>action?.action_id===input.actions?.[index]?.action_id&&typeof action.title==='string'));
  const actions=draft.value;
  const storage=useAttempt(binding?'a1-v2-confirm:'+binding+':'+input.id:'');
  const mutation=useMutation();
  useEditorState({dirty:draft.error,busy:mutation.busy,error:draft.error});
  const [directoryRetry,setDirectoryRetry]=useState(0);
  const candidates=useLoad('assignable:'+directoryRetry,/** Keep nonempty recorded media chunks for the final audio blob. */ async signal=>{
    const service=createDirectoryService(api.api,{flat:restricted||session.user.access_scope==='delegated_owner_recipient'});
    await service.departments();
    const people:Candidate[]=[];
    let cursor:Cursor|null=null;
    do{
      const page:{items:Candidate[];nextCursor:Cursor|null}=await service.list({cursor,signal});
      people.push(...page.items);cursor=page.nextCursor;
    }while(cursor&&!signal.aborted);
    return people;
  });
  const [taskQuery,setTaskQuery]=useState('');
  const [search,setSearch]=useState('');
  const tasks=useLoad(search,/** Search visible tasks for selection as an action link. */ signal=>api.api<Page<Task>>(leader+'/tasks?page_size=50&q='+idPath(search),undefined,{signal}));
  const [directoryReview,setDirectoryReview]=useState('');
  const [migration,setMigration]=useState<MigrationRecord|null>(null);
  const [migrationError,setMigrationError]=useState('');
  const [recoveryNote,setRecoveryNote]=useState('');
  const [copyStatus,setCopyStatus]=useState('');
  const restoreRef=useRef(false);
  const migrationAlertRef=useRef<HTMLParagraphElement|null>(null);
  const [attemptProblem,setAttemptProblem]=useState('');
  const [attemptCopyStatus,setAttemptCopyStatus]=useState('');
  const [attemptClearFailed,setAttemptClearFailed]=useState(false);
  const [migrationAlertTick,setMigrationAlertTick]=useState(0);
  /** Publish migration failure text and trigger its accessibility alert. */
  function signalMigrationError(message:string){setMigrationError(message);setMigrationAlertTick(/** Advance the refresh counter to invalidate the previous read. */ current=>current+1);}
  const rawAttempt=storage.rawAttempt;
  const attemptPresent=storage.present;
  const pendingProblem=attemptPresent?requestAttemptProblem(input,rawAttempt):'';
  const pendingOperation=attemptPresent&&!pendingProblem?storedOperation((rawAttempt as RequestAttempt).path):undefined;
  const locked=mutation.busy||attemptPresent||!!storage.error||draft.error||!!pendingProblem||attemptClearFailed;
  /** Patch one locally edited action while preserving the rest of the draft. */
  const set=(index:number,patch:Partial<Action>)=>draft.write(actions.map(/** Build one derived entry for ConfirmDraft. */ (action,i)=>i===index?{...action,...patch}:action));
  // A directory review bumps the server version. Persist the merged edits before
  // remounting, and finish the migration across reloads if the local write failed.
  useEffect(/** Synchronize browser state for ConfirmDraft with the current dependencies. */ ()=>{
    if(!binding||restoreRef.current)return;
    restoreRef.current=true;
    try{
      const record=findRecovery(binding,input,rawAttempt);
      if(!record){
        if(attemptPresent){
          const problem=requestAttemptProblem(input,rawAttempt);
          if(problem)setAttemptProblem(problem+' 清除本机记录前请先复制原始记录，清除后重新核对可能重复提交。');
        }
        return;
      }
      const current=readStoredJson(editStorageKey(binding,input.id,input.version));
      if(current.found&&!current.corrupt&&validEditedActions(current.value,input.actions??[])){
        removeStorageKey(editStorageKey(binding,input.id,record.from_version));
        removeStorageKey(recoveryStorageKey(binding,input.id));
        storage.discard();
        setRecoveryNote('目录重审已完成，修改已保存在当前草稿中。');
        return;
      }
      const saved=saveReviewedActions(record);
      if(!saved.ok){setMigration(record);signalMigrationError(saved.message);return;}
      draft.write(record.actions);
      removeStorageKey(editStorageKey(binding,input.id,record.from_version));
      removeStorageKey(recoveryStorageKey(binding,input.id));
      storage.discard();
      setRecoveryNote('目录重审已完成，已恢复上次未保存的修改，请核对后下派。');
    }catch(error){console.warn('恢复目录重审前的修改失败',error);}
  },[]);
  useEffect(/** Synchronize browser state for ConfirmDraft with the current dependencies. */ ()=>{
    if(!migrationError)return;
    migrationAlertRef.current?.scrollIntoView({block:'center'});
    migrationAlertRef.current?.focus({preventScroll:true});
  },[migrationError,migrationAlertTick]);
  /** Remove obsolete source edits and migration evidence after target edits are saved. */
  function finishMigration(record:MigrationRecord) {
    removeStorageKey(editStorageKey(record.binding,record.input_id,record.from_version));
    removeStorageKey(recoveryStorageKey(record.binding,record.input_id));
  }
  /** Retry local migration persistence without repeating directory review. */
  function retryMigration() {
    const record=migration;
    if(!record||!binding||mutation.busy)return;
    void mutation.run(/** Perform the guarded mutation for retryMigration. */ async()=>{
      const saved=saveReviewedActions(record);
      if(!saved.ok){signalMigrationError(saved.message);return;}
      finishMigration(record);
      storage.discard();
      setMigration(null);setMigrationError('');
      if(record.to_version===input.version){draft.write(record.actions);setRecoveryNote('目录重审后的修改已保存，请核对后下派。');}
      else onChange();
    });
  }
  /** Copy recovered action text or provide manual-copy guidance. */
  function copyMigration() {
    if(!migration)return;
    const text=recoveryActionsText(migration.actions);
    if(!navigator.clipboard?.writeText){setCopyStatus('浏览器不支持自动复制，请在下方展开内容后手动复制。');return;}
    void navigator.clipboard.writeText(text).then(/** Update copy status from the current value or event. */ ()=>setCopyStatus('修改内容已复制。')).catch(/** Update copy status from the current value or event. */ ()=>setCopyStatus('复制失败，请在下方展开内容后手动复制。'));
  }
  /** Copy the raw original request record for manual recovery. */
  function copyAttemptRecord() {
    try{
      const raw=binding?localStorage.getItem('a1-v2-confirm:'+binding+':'+input.id):null;
      const text=raw??'（本机没有可读取的原请求记录）';
      if(!navigator.clipboard?.writeText){setAttemptCopyStatus('浏览器不支持自动复制，请保留当前页面与浏览器数据后联系管理员。');return;}
      void navigator.clipboard.writeText(text).then(/** Update attempt copy status from the current value or event. */ ()=>setAttemptCopyStatus('已复制本机原请求记录，请先保存再清除。')).catch(/** Update attempt copy status from the current value or event. */ ()=>setAttemptCopyStatus('复制失败，请保留浏览器数据后重试。'));
    }catch{setAttemptCopyStatus('本机原请求记录无法读取。');}
  }
  /** Clear corrupt attempt evidence only when persistent removal succeeds. */
  function clearBrokenAttempt() {
    const removed=storage.discard();
    if(!removed){
      setAttemptClearFailed(true);
      setAttemptCopyStatus('清除本机记录失败：原记录可能仍在，已保持提交锁定。请先复制记录后重试，或刷新页面重试。');
      return;
    }
    setAttemptClearFailed(false);
    setAttemptProblem('');
    setAttemptCopyStatus('已清除本机无法核对的原请求记录，请重新核对当前草稿。');
  }
  /** Validate a saved attempt or construct the requested new operation plan. */
  function loadWrite(fallback:StoredOperation):{write:RequestAttempt;operation:StoredOperation} {
    if(attemptPresent){
      const problem=requestAttemptProblem(input,rawAttempt);
      if(problem)throw Error(problem);
      const attempt=rawAttempt as RequestAttempt;
      return {write:attempt,operation:storedOperation(attempt.path)!};
    }
    const body:Record<string,unknown>={version:input.version,idempotency_key:crypto.randomUUID()};
    if(fallback==='confirm'){
      body.manual_text_usable=true;
      body.actions=actions.map(/** Build one derived entry for loadWrite. */ action=>({
        action_id:action.action_id,category:action.category,title:action.title.trim(),assignee_id:action.category==='query'?null:action.assignee_id||action.person_resolution?.selected_id||null,
        due_at:action.category!=='query'&&action.due_at?(action.due_at.length===16?action.due_at+':00+08:00':action.due_at):null,no_due:action.category!=='query'&&!!action.no_due,linked_task_id:action.category==='execution'?null:action.linked_task_id||null,notify:false,
      }));
    }
    return {write:{path:'/inputs/'+idPath(input.id)+'/'+fallback,body},operation:fallback};
  }
  /** Submit or recover the validated confirmation or directory-review operation. */
  function send(fallback:StoredOperation) {
    if(!binding||migration||pendingProblem||attemptClearFailed)return;
    setAttemptProblem('');
    let plan:{write:RequestAttempt;operation:StoredOperation};
    try{plan=loadWrite(fallback);}catch(error){setAttemptProblem((error instanceof Error?error.message:'本机原请求记录无法读取，已停止提交。')+' 清除本机记录前请先复制原始记录，清除后重新核对可能重复提交。');return;}
    const {write,operation}=plan;
    void mutation.run(/** Perform the guarded mutation for send. */ async()=>{
      if(!attemptPresent)storage.save(write);
      try{
        const result=assertId(await api.api<Input>(write.path,write.body),input.id);
        const requestVersion=Number(write.body.version);
        if(result.version<=requestVersion)throw Error('指令处理回执待核对');
        if(operation==='confirm'){
          if(result.state!=='confirmed')throw Error('指令处理回执待核对');
          setDirectoryReview('');
          removeStorageKey(recoveryStorageKey(binding,input.id));
          storage.discard();draft.clear();onChange();
          return;
        }
        if(result.state!=='draft')throw Error('目录重审回执与当前草稿状态不一致，请刷新后核对。');
        const reviewed=result.actions??[];
        if(!validEditedActions(reviewed,input.actions??[]))throw Error('目录重审回执与当前事项不一致，请刷新后核对。');
        const record:MigrationRecord={version:1,binding,input_id:input.id,from_version:requestVersion,to_version:result.version,path:write.path,idempotency_key:String(write.body.idempotency_key),actions:mergeEditedActions(reviewed,actions),created_at:new Date().toISOString()};
        setDirectoryReview('');
        const saved=saveReviewedActions(record);
        if(!saved.ok){setMigration(record);signalMigrationError(saved.message);return;}
        finishMigration(record);
        storage.discard();
        // Only clear the editor key when this component still shows the pre-review
        // version. On a replay from an already refreshed target version the current
        // key holds the migrated edits and must be kept.
        if(input.version===record.to_version)onChange();
        else {draft.clear();onChange();}
      }catch(error){
        if(error instanceof ApiError&&directoryReviewCodes.has(error.code))setDirectoryReview(error.code);
        if(editorRejected(error)){try{storage.save(null);}catch{}}
        const message=operation==='review-directory'?'网络中断，目录重审结果待核对；请核对原请求，不会重复重审。':'网络中断，下派结果待核对；请核对原请求，不会重复下派。';
        throw networkError(message)(error);
      }
    });
  }
  const [personQuery,setPersonQuery]=useState('');
  const [choosingPerson,setChoosingPerson]=useState<number|null>(null);
  const available=candidates.value?.filter(isAssignable)??[];
  return <form className="formal-form draft-precise" onSubmit={/** Run the selected operation using its existing request guards. */ event=>{event.preventDefault();if(consent&&!locked&&!migration&&!pendingProblem&&!attemptClearFailed)send('confirm');}}>
    <div className="draft-precise-intro"><span className="draft-mode"><Users size={16} aria-hidden="true"/>精确下派</span><p>确认任务内容、接收人和期限，再下派。</p></div>
    <details className="draft-source"><summary><FileText size={16} aria-hidden="true"/>查看原始指令</summary><p>{input.text}</p></details>
    {draft.error&&<p role="alert" className="error-banner">本机修改无法保存，请先复制内容。</p>}
    {(storage.error||attemptProblem||pendingProblem||attemptClearFailed)&&<div className="error-banner" role="alert">
      <span>{storage.error||pendingProblem||attemptProblem||'清除本机原请求记录失败，原记录可能仍在；已保持提交锁定。'}</span>
      <p><button type="button" onClick={copyAttemptRecord}>复制本机原请求记录</button><button type="button" onClick={clearBrokenAttempt}>清除本机记录并重新核对</button></p>
    </div>}
    {attemptCopyStatus&&<p role="status">{attemptCopyStatus}</p>}
    {migrationError&&<p ref={migrationAlertRef} tabIndex={-1} role="alert" className="error-banner">{migrationError}</p>}
    {candidates.error&&<p role="alert" className="error-banner">{candidates.error}<button type="button" onClick={/** Update directory retry from the current value or event. */ ()=>setDirectoryRetry(/** Advance the refresh counter to invalidate the previous read. */ v=>v+1)}>重新读取人员</button></p>}
    {actions.map(/** Build one derived entry for ConfirmDraft. */ (action,i)=>{
      const selected=available.find(/** Test the entry against the ConfirmDraft selection condition. */ person=>person.id===(action.assignee_id??action.person_resolution?.selected_id));
      return <fieldset className="draft-task-panel panel" key={action.action_id} disabled={locked||!!migration}>
        <legend>任务 {String(i+1).padStart(2,'0')}</legend>
        <div className="draft-field"><label htmlFor={'draft-title-'+i}>任务内容</label><textarea id={'draft-title-'+i} required rows={3} maxLength={1000} value={action.title} placeholder="明确要完成的任务" onChange={/** Patch the selected action field in the local draft. */ e=>set(i,{title:e.target.value})}/></div>
        {action.category!=='execution'&&<div className="draft-field"><label htmlFor={'draft-kind-'+i}>事项类型</label><select id={'draft-kind-'+i} value={action.category} onChange={/** Patch the selected action field in the local draft. */ e=>set(i,{category:e.target.value})}>{Object.entries(kinds).filter(/** Test the entry against the ConfirmDraft selection condition. */ ([kind])=>kind!=='draft').map(/** Render one list entry in ConfirmDraft. */ ([kind,label])=><option key={kind} value={kind}>{label}</option>)}</select></div>}
        {action.category!=='query'&&<>
          <div className="draft-field"><span id={'draft-person-label-'+i}>接收人</span><button type="button" className="draft-person-trigger" aria-labelledby={'draft-person-label-'+i} aria-expanded={choosingPerson===i} onClick={/** Update choosing person from the current control state. */ ()=>{setChoosingPerson(choosingPerson===i?null:i);setPersonQuery('');}}><span className="draft-person-avatar">{selected?.name?.slice(-2)||<Users size={20} aria-hidden="true"/>}</span><span><strong>{selected?.name||(!candidates.value?'正在读取人员…':'选择接收人')}</strong><small>{selected?.department||'当前可下派范围'}</small></span><ChevronRight size={18} aria-hidden="true"/></button>
          {choosingPerson===i&&<div className="draft-person-picker"><label className="draft-search"><Search size={17} aria-hidden="true"/><input autoFocus aria-label="搜索接收人" placeholder="搜索姓名或部门" value={personQuery} onChange={/** Update person query from the current value or event. */ e=>setPersonQuery(e.target.value)}/></label><div className="draft-person-options" role="group" aria-label="可选接收人">{available.filter(/** Test the entry against the ConfirmDraft selection condition. */ p=>matchesSearch(personQuery,p.name,p.department)).map(/** Render one list entry in ConfirmDraft. */ person=><button type="button" key={person.id} className={selected?.id===person.id?'selected':''} onClick={/** Patch the selected action field in the local draft. */ ()=>{set(i,{assignee_id:person.id});setChoosingPerson(null);}}><span><strong>{person.name}</strong><small>{person.department||'团队成员'} · {person.id.slice(-6)}</small></span>{selected?.id===person.id&&<Check size={18} aria-hidden="true"/>}</button>)}{!available.some(/** Test the entry against the ConfirmDraft selection condition. */ p=>matchesSearch(personQuery,p.name,p.department))&&<p>没有匹配的成员</p>}</div></div>}
          </div>
          <div className="draft-field"><label htmlFor={'draft-due-'+i}><Clock size={16} aria-hidden="true"/>截止时间 <small>北京时间</small></label><input id={'draft-due-'+i} type="datetime-local" required={!action.no_due} disabled={action.no_due} value={localDue(action.due_at)} onChange={/** Patch the selected action field in the local draft. */ e=>set(i,{due_at:e.target.value})}/><label className="draft-check"><input type="checkbox" checked={!!action.no_due} onChange={/** Patch the selected action field in the local draft. */ e=>set(i,{no_due:e.target.checked,due_at:e.target.checked?null:action.due_at})}/>不设截止时间</label></div>
        </>}
        {action.category!=='execution'&&<div className="draft-field"><label>关联已有任务<select required={action.category==='query'} value={action.linked_task_id??''} onChange={/** Patch the selected action field in the local draft. */ e=>set(i,{linked_task_id:e.target.value})}><option value="">请选择任务</option>{tasks.value?.items.filter(/** Test the entry against the ConfirmDraft selection condition. */ task=>task.kind==='execution').map(/** Render one list entry in ConfirmDraft. */ task=><option value={task.id} key={task.id}>{task.title} · {task.assignee?.name}</option>)}{action.linked_task_id&&!tasks.value?.items.some(/** Test the entry against the ConfirmDraft selection condition. */ task=>task.id===action.linked_task_id)&&<option value={action.linked_task_id}>已选任务 {action.linked_task_id}</option>}</select></label><label>搜索任务<input value={taskQuery} onChange={/** Update task query from the current value or event. */ e=>setTaskQuery(e.target.value)}/></label><button type="button" onClick={/** Update search from the current value or event. */ ()=>setSearch(taskQuery.trim())}>查找</button>{tasks.error&&<p role="alert">{tasks.error}</p>}</div>}
      </fieldset>;
    })}
    <div className="draft-submit-panel">
      {!attemptPresent&&!migration&&!pendingProblem&&!attemptClearFailed&&<label className="draft-check"><input type="checkbox" checked={consent} onChange={/** Update consent from the current value or event. */ e=>setConsent(e.target.checked)}/>已核对任务内容、接收人和期限</label>}
      {attemptPresent&&!migration&&!pendingProblem&&!attemptClearFailed&&<p role="status">{pendingOperation==='review-directory'?'上次目录重审结果待核对，将复用同一请求标识核对，不会重复重审。':'上次下派结果待核对，将复用同一请求标识核对，不会重复下派。'}</p>}
      {recoveryNote&&<p role="status">{recoveryNote}</p>}
      {mutation.feedback&&<p className="error-banner" role="alert">{mutation.feedback}</p>}
      {directoryReview&&!migration&&!pendingProblem&&!attemptClearFailed&&<div className="draft-directory-review" role="status"><p>通讯录已更新，需要在最新目录下重新核对事项与接收人后才能下派。</p><button type="button" disabled={mutation.busy||attemptPresent} onClick={/** Run the selected operation using its existing request guards. */ ()=>send('review-directory')}>按新目录重审</button></div>}
      {migration?<>
        <div className="draft-migration-actions"><button type="button" className="formal-primary" disabled={mutation.busy} onClick={retryMigration}>{mutation.busy?'正在保存…':'重试保存修改'}</button><p><button type="button" style={{minHeight:44,padding:'0 18px'}} disabled={mutation.busy} onClick={copyMigration}>复制修改内容</button></p></div>
        {copyStatus&&<p role="status">{copyStatus}</p>}
        <details className="draft-migration-content"><summary>查看待保存的修改内容</summary><div className="draft-field"><textarea readOnly aria-label="待保存的修改内容" rows={8} value={recoveryActionsText(migration.actions)}/></div></details>
      </>:(pendingProblem||attemptClearFailed)?<p>本机原请求记录无法核对，请先复制记录并清除后再提交。</p>:attemptPresent?<button type="button" className="formal-primary" disabled={mutation.busy} onClick={/** Run the selected operation using its existing request guards. */ ()=>send(pendingOperation??'confirm')}>{pendingOperation==='review-directory'?'核对原目录重审请求':'核对原下派请求'}</button>:<button type="submit" className="formal-primary" disabled={!binding||locked||!consent||!actions.length||actions.some(/** Test the entry against the ConfirmDraft selection condition. */ a=>a.category!=='query'&&!a.assignee_id&&!a.person_resolution?.selected_id)}>{mutation.busy?'正在下派…':actions.length>1?'下派 '+actions.length+' 项事项':'下派任务'}<ArrowRight size={18} aria-hidden="true"/></button>}
      {migration?<p>修改尚未保存到本机，请先重试保存或复制内容。</p>:<p>修改会保留在本机，返回后可继续编辑。</p>}
    </div>
  </form>;
}
/** Recognize explicit assignment permission across supported candidate contracts. */
function isAssignable(person:Candidate) {return person.assignable===true||person.can_assign===true||person.authorization?.allowed===true;}
// The editor uses a datetime-local wall clock, so convert timestamps explicitly to UTC plus eight hours.
/** Convert a timestamp to a Shanghai wall-clock value for datetime-local input. */
function localDue(value?:string|null) {
  if(!value)return '';
  if(value.length===16)return value;
  const time=Date.parse(value);
  return Number.isFinite(time)?new Date(time+8*3600*1000).toISOString().slice(0,16):'';
}
