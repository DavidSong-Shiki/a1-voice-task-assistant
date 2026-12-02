/** Exact, version-bound correction of recording exceptions. No model rerun. */
import {useEffect,useId,useRef,useState} from 'react';
import type {Recording} from './formal-features';
import type {FormalApi} from './formal-api';
import type {Target} from './formal-data';
import {departmentLabel,type DirectoryEmployee} from './text-dispatch/types';
import {errorCode,isDefinitelyRejected,loadAssignablePeople,loadDirectoryFirstPage,type DirectoryRevisions} from './text-dispatch/client';
import './recording-resolve.css';

type Item={title:string;query:string;person?:DirectoryEmployee;due:string;hint:string;noDue:boolean;include:boolean};
type ResolveBody={recording_version:number;roster_revision:string;authorization_revision:number;idempotency_key:string;items:{title:string;assignee_id:string;due_at:string|null;no_due:boolean}[]};
const personCodes=['PERSON_SELECTION_REQUIRED','PERSON_RESOLUTION_REQUIRED','PERSON_RECIPIENT_CONFLICT','DELEGATE_RECIPIENT_NOT_ALLOWED'];
const deadlineCodes=['DEADLINE_UNRESOLVED','DEADLINE_IN_PAST','DUE_CONFLICT'];
const unknownCodes=['QUEUE_TIMEOUT','PROCESSING_INTERRUPTED_OR_DEADLINE','PROVIDER_RESULT_UNKNOWN'];
const beijingMinute=()=>new Date(Date.now()+8*3600000).toISOString().slice(0,16);
const emptyItem=(title='',query='',hint=''):Item=>({title,query,hint,due:'',noDue:false,include:true});

/** One recipient search owns its response identity, so old results never flash. */
function Recipient({api,revisions,query,person,candidates,disabled,label,focus,onQuery,onSelect,onDirectoryChanged}:{api:FormalApi;revisions:DirectoryRevisions|null;query:string;person?:DirectoryEmployee;candidates:DirectoryEmployee[];disabled:boolean;label:string;focus:boolean;onQuery:(query:string)=>void;onSelect:(person?:DirectoryEmployee)=>void;onDirectoryChanged:()=>void}){
  const [result,setResult]=useState<{query:string;people:DirectoryEmployee[];more:boolean;page:number}|null>(null);
  const [error,setError]=useState('');const [loading,setLoading]=useState(false);
  const [typed,setTyped]=useState(false);
  const input=useRef<HTMLInputElement>(null);const generation=useRef(0);const userTyped=useRef(false);
  const q=query.trim();const ready=result?.query===q&&!loading;
  useEffect(()=>{if(focus&&!person)input.current?.focus();},[focus,person]);
  useEffect(()=>{
    const gen=++generation.current;setResult(null);setError('');setLoading(false);
    if(!q||person||!revisions||disabled)return;
    const controller=new AbortController();setLoading(true);
    const timer=setTimeout(()=>{
      void loadAssignablePeople(api.api,revisions,q,1,controller.signal).then(page=>{
        if(gen!==generation.current||controller.signal.aborted)return;
        const people=page.items.filter(p=>p.assignable!==false);
        if(!typed&&!userTyped.current&&!page.hasMore&&people.length===1&&people[0].name===q){onSelect(people[0]);setLoading(false);return;}
        setResult({query:q,people,more:page.hasMore,page:1});setLoading(false);
      }).catch(e=>{if(gen!==generation.current||controller.signal.aborted)return;setLoading(false);setError('暂时无法查找，请修改搜索词重试');if(['DIRECTORY_VERSION_CHANGED','ROSTER_REVISION_CHANGED'].includes(errorCode(e)??''))onDirectoryChanged();});
    },180);
    return()=>{generation.current++;clearTimeout(timer);controller.abort();};
  },[query,person,revisions?.rosterRevision,revisions?.authorizationRevision,api,disabled,typed]);
  async function more(){
    if(!result||!revisions||loading)return;const gen=generation.current;setLoading(true);
    try{const page=await loadAssignablePeople(api.api,revisions,q,result.page+1);if(gen!==generation.current)return;setResult({query:q,people:[...result.people,...page.items.filter(p=>p.assignable!==false)],more:page.hasMore,page:page.page});}
    catch(e){if(gen!==generation.current)return;setError('加载失败，请重试');if(['DIRECTORY_VERSION_CHANGED','ROSTER_REVISION_CHANGED'].includes(errorCode(e)??''))onDirectoryChanged();}
    finally{if(gen===generation.current)setLoading(false);}
  }
  return <div className="rr-recipient">{person?<div className="rr-selected"><span>✓ {person.name}<small>{departmentLabel(person)||'暂无部门'}</small></span><button type="button" disabled={disabled} onClick={()=>{generation.current++;userTyped.current=false;setTyped(false);onQuery('');onSelect(undefined);}}>更换</button></div>:<>
    <input ref={input} type="search" aria-label={label} placeholder="输入姓名或部门搜索接收人" autoComplete="off" disabled={disabled} value={query} onChange={e=>{generation.current++;userTyped.current=true;setTyped(true);onQuery(e.target.value);}}/>
    {candidates.length>0&&<div className="rr-candidates"><small>系统找到的可能人选</small><div className="rr-chips">{candidates.map(p=><button type="button" key={p.id} disabled={disabled||!revisions} onClick={()=>onSelect(p)}>{p.name} · {departmentLabel(p)||'暂无部门'}</button>)}</div></div>}
    {q&&(!ready&&!error)&&<p role="status">正在查找…</p>}
    {!typed&&q&&ready&&<small className="rr-prefill-hint">{result.people.length?`按原话「${query}」找到这些人，请选择`:`通讯录里没有找到「${query}」，请换个名字搜索`}</small>}
    {q&&ready&&<div className="rr-results" aria-label="可选接收人">{result.people.map(p=><button type="button" key={p.id} disabled={disabled} onClick={()=>onSelect(p)}><strong>{p.name}</strong><small>{departmentLabel(p)||'暂无部门'} · {p.id}</small></button>)}{!result.people.length&&<p role="status">没有匹配的成员</p>}{result.more&&<button type="button" disabled={disabled||loading} onClick={()=>void more()}>加载更多</button>}</div>}
    {error&&<p role="alert">{error}</p>}
  </>}</div>;
}

export function RecordingResolve({row,api,refresh,open,onClose,disabled=false,onLockedChange}:{row:Recording;api:FormalApi;refresh:()=>void;open:(target:Target)=>void;onClose?:()=>void;disabled?:boolean;onLockedChange?:(locked:boolean)=>void}){
  const code=row.workflow?.code??'';
  const unknown=row.workflow?.state==='unknown'||unknownCodes.includes(code);
  const failed=!unknown&&(['failed','blocked'].includes(row.workflow?.state??'')||/^(AUDIO_|ASR_)/.test(code));
  const family=unknown?'unknown':failed?'failed':personCodes.includes(code)?'person':deadlineCodes.includes(code)?'deadline':'review';
  const multi=code==='MULTI_ACTION_REVIEW_REQUIRED'||(row.workflow?.attention?.actions.length??0)>1;
  const [items,setItems]=useState<Item[]>(()=>row.workflow?.attention?.actions.length?row.workflow.attention.actions.map(a=>({...emptyItem(a.task_text??'',a.assignee_mention??'',a.due_text??''),due:family!=='deadline'&&'due_at' in a&&typeof a.due_at==='string'&&Number.isFinite(Date.parse(a.due_at))?new Date(Date.parse(a.due_at)+8*3600000).toISOString().slice(0,16):''})):[emptyItem(row.transcript?.text??row.instruction?.text??'')]);
  const edited=useRef({title:false,due:false});
  const [revisions,setRevisions]=useState<DirectoryRevisions|null>(null);
  const [directoryRetry,setDirectoryRetry]=useState(0);const [directoryError,setDirectoryError]=useState('');
  const [candidates,setCandidates]=useState<DirectoryEmployee[]>([]);const [candidateError,setCandidateError]=useState('');
  const [message,setMessage]=useState('');const [busy,setBusy]=useState(false);const writing=useRef(false);
  const [conflict,setConflict]=useState(false);const [success,setSuccess]=useState('');
  const storageKey='a1-recording-resolve:'+api.actorBinding+':'+row.id+':'+row.version;
  const [storageError,setStorageError]=useState('');
  const [recovery]=useState<{state:'absent'|'ready'|'read_error'|'parse_error'|'invalid_shape';raw:string|null;body:ResolveBody|null}>(()=>{
    let raw:string|null;
    try{raw=sessionStorage.getItem(storageKey);}catch{return {state:'read_error',raw:null,body:null};}
    if(raw===null)return {state:'absent',raw,body:null};
    let body:ResolveBody;
    try{body=JSON.parse(raw);}catch{return {state:'parse_error',raw,body:null};}
    if(!body||typeof body!=='object'||Array.isArray(body)||
      !Number.isSafeInteger(body.recording_version)||body.recording_version!==row.version||
      typeof body.idempotency_key!=='string'||body.idempotency_key.length<8||body.idempotency_key.length>100||
      typeof body.roster_revision!=='string'||body.roster_revision.length!==64||
      !Number.isSafeInteger(body.authorization_revision)||body.authorization_revision<1||
      !Array.isArray(body.items)||body.items.length<1||body.items.length>10||
      body.items.some(item=>!item||typeof item!=='object'||Array.isArray(item)||
        typeof item.title!=='string'||!item.title.trim()||item.title.length>1000||
        typeof item.assignee_id!=='string'||!item.assignee_id.trim()||item.assignee_id.length>128||
        typeof item.no_due!=='boolean'||!(item.no_due?item.due_at===null:
          typeof item.due_at==='string'&&/(Z|[+-]\d{2}:\d{2})$/.test(item.due_at)&&Number.isFinite(Date.parse(item.due_at)))))
      return {state:'invalid_shape',raw,body:null};
    return {state:'ready',raw,body};
  });
  const recoveryBlocked=!['absent','ready'].includes(recovery.state);
  const [attempt,setAttempt]=useState<ResolveBody|null>(recovery.body);
  useEffect(()=>{onLockedChange?.(busy||!!attempt||!!success||recoveryBlocked);return()=>onLockedChange?.(false);},[busy,attempt,success,recoveryBlocked,onLockedChange]);
  function saveAttempt(value:ResolveBody|null){
    if(recoveryBlocked)return false;
    try{if(value)sessionStorage.setItem(storageKey,JSON.stringify(value));else sessionStorage.removeItem(storageKey);setAttempt(value);setStorageError('');return true;}
    catch{setStorageError('无法保存提交凭据，请保留本页并重试');return false;}
  }
  const successRef=useRef<HTMLParagraphElement>(null);
  const interactive=!unknown&&!failed&&!recoveryBlocked;
  useEffect(()=>{
    if(!interactive)return;const controller=new AbortController();let active=true;
    setDirectoryError('');
    void loadDirectoryFirstPage(api.api,controller.signal).then(page=>{if(active)setRevisions({rosterRevision:page.rosterRevision,authorizationRevision:page.authorizationRevision});}).catch(()=>{if(active)setDirectoryError('通讯录暂时无法读取，请重试');});
    return()=>{active=false;controller.abort();};
  },[api,interactive,directoryRetry]);
  useEffect(()=>{
    if(!row.workflow?.person_selection||!interactive)return;const controller=new AbortController();let active=true;
    void api.api<{candidates:DirectoryEmployee[];stale?:boolean;draft?:{title:string;due_at?:string|null;no_due:boolean}|null}>('/api/v1/leader/person-selections/'+encodeURIComponent(row.id),undefined,{signal:controller.signal}).then(value=>{
      if(!active)return;
      setCandidates(value.stale?[]:value.candidates.filter(p=>p.assignable!==false));
      const draft=value.draft;
      if(draft&&!(row.workflow?.attention?.actions.length))setItems(old=>old.length!==1?old:old.map(item=>({...item,
        ...(!edited.current.title&&draft.title?.trim()?{title:draft.title}:{}),
        ...(!edited.current.due&&family!=='deadline'?{due:!draft.no_due&&draft.due_at&&Number.isFinite(Date.parse(draft.due_at))?new Date(Date.parse(draft.due_at)+8*3600000).toISOString().slice(0,16):'',noDue:!!draft.no_due}:{}),
      })));
    }).catch(()=>{if(active)setCandidateError('可能人选暂时无法读取，可直接搜索接收人');});
    return()=>{active=false;controller.abort();};
  },[api,row.id,interactive,family,row.workflow?.attention?.actions.length]);
  function directoryChanged(){setRevisions(null);setCandidates([]);setItems(old=>old.map(item=>({...item,person:undefined,query:''})));setMessage('通讯录有更新，请重新选择接收人');setDirectoryRetry(n=>n+1);}
  function update(index:number,patch:Partial<Item>){if('title' in patch)edited.current.title=true;if('due' in patch||'noDue' in patch)edited.current.due=true;setItems(old=>old.map((item,i)=>i===index?{...item,...patch}:item));}
  const included=items.filter(item=>item.include);
  const valid=included.length>0&&included.length<=10&&included.every(item=>item.title.trim()&&item.title.trim().length<=1000&&item.person&&(item.noDue||!!item.due&&new Date(item.due+':00+08:00').getTime()>Date.now()));
  const frozen=disabled||busy||!!attempt||conflict||!!success||recoveryBlocked;
  const reasonId=useId();
  const missing=items.flatMap((item,index)=>{
    if(!item.include)return [];
    const parts=[];
    if(!item.person)parts.push('选择接收人');
    if(!item.title.trim()||item.title.trim().length>1000)parts.push('填写做什么');
    if(!item.noDue){
      const due=item.due?new Date(item.due+':00+08:00').getTime():NaN;
      if(!Number.isFinite(due))parts.push('选择截止时间');
      else if(due<=Date.now())parts.push('截止时间已过');
    }
    return parts.length?[`${included.length>1?`第 ${index+1} 项 `:''}${parts.join('、')}`]:[];
  });
  function quickTime(index:number,kind:number){
    const date=new Date(Date.now()+8*3600000);
    if(kind===1)date.setUTCDate(date.getUTCDate()+1);
    if(kind===2)date.setUTCDate(date.getUTCDate()+(5-date.getUTCDay()+7)%7);
    date.setUTCHours(kind===1?10:18,0,0,0);update(index,{due:date.toISOString().slice(0,16),noDue:false});
  }
  async function submit(){
    if(writing.current||disabled||conflict||success||recoveryBlocked||!attempt&&(!valid||!revisions))return;
    const body=attempt??{recording_version:row.version,roster_revision:revisions!.rosterRevision,authorization_revision:revisions!.authorizationRevision,idempotency_key:crypto.randomUUID(),items:included.map(item=>({title:item.title.trim(),assignee_id:item.person!.id,due_at:item.noDue?null:item.due+':00+08:00',no_due:item.noDue}))};
    if(!saveAttempt(body))return;
    writing.current=true;setBusy(true);setMessage('');
    try{
      const result=await api.api<Recording>('/api/v1/leader/recordings/'+encodeURIComponent(row.id)+'/resolve',body);
      if(result.id!==row.id||result.workflow?.state!=='succeeded'||!['dispatched','dispatched_by_items'].includes(result.dispatch?.state??''))throw Error('下派结果待核对');
      setSuccess(body.items.length===1?'✓ 已下派给 '+(result.instruction?.resources[0]?.assignee?.name??included[0]?.person?.name??'接收人'):'✓ 已下派 '+body.items.length+' 项');saveAttempt(null);
      requestAnimationFrame(()=>{successRef.current?.focus();refresh();});
    }catch(e){
      const code=errorCode(e);
      if(['VERSION_CONFLICT','RECORDING_NOT_RESOLVABLE'].includes(code??'')){saveAttempt(null);setConflict(true);setMessage('这条录音已有新的处理结果');}
      else if(['DIRECTORY_VERSION_CHANGED','ROSTER_REVISION_CHANGED'].includes(code??'')){saveAttempt(null);directoryChanged();}
      else if(isDefinitelyRejected(e)){saveAttempt(null);setMessage(e instanceof Error?e.message:'无法下派，请核对输入');}
      else setMessage('暂时无法确认下派结果。请重试核对原提交，输入已保留，不会另建一份。');
    }finally{writing.current=false;setBusy(false);}
  }
  function leave(text:boolean){
    if(!onClose)return;
    onClose();
    const started=performance.now();
    // History navigation and popup focus restoration can outlast two frames.
    const resume=()=>{
      if(document.getElementById('root')?.inert){
        if(performance.now()-started<1800)requestAnimationFrame(resume);
        return;
      }
      requestAnimationFrame(()=>{
        if(document.getElementById('root')?.inert)return;
        if(text)document.querySelector<HTMLButtonElement>('.hold-dock button[aria-label="文字指令"], .formal-mobile-text, .desktop-create')?.click();
        else document.querySelector<HTMLButtonElement>('button[aria-label="按住说话"]')?.focus({preventScroll:true});
      });
    };
    requestAnimationFrame(resume);
  }
  return <section className={'record-action recording-resolve rr-'+family} aria-label="录音异常处理">
    <p className="record-kicker">{interactive?'还差 1 步就能下派':'先别重复提交'}</p>
    <h3>{unknown?'可能已经下派过':failed?'换个方式交代这件事':family==='person'?'请选择正确的接收人':family==='deadline'?'请确定截止时间':multi?'逐项确认后下派':'请确认这件事'}</h3>
    <blockquote className="record-quote"><small>你说的</small>{row.transcript?.text??row.instruction?.text??'暂无转写内容'}</blockquote>
    {recoveryBlocked?<div role="alert"><p>本机保存的提交记录无法读取，请先刷新核对，避免重复下派</p><button type="button" className="record-secondary" disabled={disabled} onClick={refresh}>刷新处理状态</button></div>:success?<p ref={successRef} tabIndex={-1} className="rr-success" role="status">{success}</p>:unknown?<>
      <div className="rr-links">{row.instruction?.resources.map(resource=><button type="button" key={resource.resource_id} onClick={()=>open({kind:'task',id:resource.resource_id})}>{resource.title||'查看关联任务'}</button>)}{row.instruction?.query_receipts.filter(receipt=>receipt.task_id||receipt.resource_kind==='task').map(receipt=><button type="button" key={receipt.action_id} onClick={()=>open({kind:'task',id:receipt.task_id??receipt.resource_id})}>查看任务回执</button>)}</div>
      <p>为避免重复下派，请先确认上面没有这件事</p><button type="button" className="record-secondary" disabled={disabled} onClick={refresh}>刷新处理状态</button>
    </>:failed?<div className="rr-chips"><button type="button" disabled={disabled} onClick={()=>leave(false)}>重新录一次</button><button type="button" disabled={disabled} onClick={()=>leave(true)}>改用文字下派</button></div>:<>
      {items.map((item,index)=><fieldset className="rr-item" key={index} disabled={frozen}>
        <legend>{multi?`第 ${index+1} 项`:'确认下派内容'}</legend>
        {multi&&<label className="rr-include"><input type="checkbox" checked={item.include} onChange={e=>update(index,{include:e.target.checked})}/>下派这一项</label>}
        {item.include&&<>
          <label className={family==='review'?'rr-problem':''}>做什么<textarea aria-label={`第 ${index+1} 项做什么`} autoFocus={index===0&&family==='review'} maxLength={1000} rows={2} value={item.title} onChange={e=>update(index,{title:e.target.value})}/></label>
          <div className={family==='person'?'rr-problem':''}><span className="rr-label">给谁</span><Recipient api={api} revisions={revisions} query={item.query} person={item.person} candidates={candidates} disabled={frozen} label={`第 ${index+1} 项接收人`} focus={index===0&&family==='person'} onQuery={query=>update(index,{query})} onSelect={person=>update(index,{person})} onDirectoryChanged={directoryChanged}/></div>
          <div className={family==='deadline'?'rr-problem':''}><label>截止时间（北京时间）<input aria-label={`第 ${index+1} 项截止时间`} autoFocus={index===0&&family==='deadline'} type="datetime-local" min={beijingMinute()} value={item.due} disabled={frozen||item.noDue} onChange={e=>update(index,{due:e.target.value,noDue:false})}/></label>
            {item.hint&&<small>原话中的时间：{code==='DEADLINE_IN_PAST'?<del>{item.hint}</del>:item.hint}</small>}
            <div className="rr-chips">{['今天 18:00','明天 10:00','本周五 18:00'].map((label,i)=><button type="button" key={label} onClick={()=>quickTime(index,i)}>{label}</button>)}<button type="button" aria-pressed={item.noDue} onClick={()=>update(index,{noDue:!item.noDue,due:''})}>不设截止</button></div>
            {item.due&&!item.noDue&&new Date(item.due+':00+08:00').getTime()<=Date.now()&&<small role="alert">截止时间已过，请选择未来时间</small>}
          </div>
        </>}
      </fieldset>)}
      {multi&&<button type="button" className="record-secondary" disabled={frozen||items.length>=10} onClick={()=>setItems(old=>[...old,emptyItem()])}>添加一项</button>}
      {!included.length&&<p role="alert">至少选择一项下派</p>}
      {candidateError&&<p role="status">{candidateError}</p>}
      {directoryError&&<p role="alert">{directoryError} <button type="button" disabled={frozen} onClick={()=>setDirectoryRetry(n=>n+1)}>重新读取通讯录</button></p>}
      <button type="button" className="rr-submit" aria-describedby={!valid&&!frozen?reasonId:undefined} disabled={disabled||busy||conflict||(!attempt&&(!valid||!revisions))} onClick={()=>void submit()}>{busy?'正在确认…':'确认并下派'}</button>
      {!valid&&!frozen&&<small id={reasonId} className="rr-submit-reason">还需要：{missing.join('、')}</small>}
    </>}
    {storageError&&<p role="alert">{storageError}</p>}
    {message&&<p role="alert">{message}</p>}{conflict&&<button type="button" className="record-secondary" onClick={refresh}>重新加载处理结果</button>}
  </section>;
}
