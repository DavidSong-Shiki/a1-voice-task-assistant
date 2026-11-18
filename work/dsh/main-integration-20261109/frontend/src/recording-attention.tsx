import {useEffect,useId,useRef,useState} from 'react';
import {Clock} from 'lucide-react';
import {TextDispatchClient,isDefinitelyRejected,beijingNowLabel,loadAssignablePeople,loadDirectoryFirstPage,type DirectoryRevisions,type TransportRequest} from './text-dispatch/client';
import type {Assignment,DirectoryEmployee} from './text-dispatch/types';
import './recording-attention.css';
export type Attention={reasons:string[];actions:{task_text:string|null;assignee_mention:string|null;due_text:string|null;reasons:string[]}[]};
type Action=Attention['actions'][number];
export type AttentionEdit={assignee?:string;task?:string;due?:string};
const explanations:Record<string,string>={target_task:'还不确定你说的是哪件事',conflict:'前后说法冲突',incomplete:'这句话还没说完整',unspecified:'这句话还需要你说清楚'};
function beijingMinuteNow():string {
  const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).formatToParts(new Date());
  const get=(type:string)=>parts.find(part=>part.type===type)?.value??'';
  return `${get('year')}-${get('month')}-${get('day')}T${get('hour')}:${get('minute')}`;
}
function actionReasons(attention:Attention,index:number){
  const own=attention.actions[index].reasons;
  return [...new Set([...own,...attention.reasons.filter(reason=>!attention.actions.some(action=>action.reasons.includes(reason)))])];
}
export function attentionProgress(attention:Attention,edits:AttentionEdit[]=[]){
  let remaining=0;
  const sentences=attention.actions.map((action,index)=>{
    const edit=edits[index]??{};const reasons=actionReasons(attention,index);
    const assignee=edit.assignee??(reasons.includes('assignee')?'':action.assignee_mention?.trim()??'');
    const task=edit.task??(reasons.includes('task')?'':action.task_text?.trim()??'');
    const selectedDue=edit.due??(reasons.includes('due_vague')?'':action.due_text?.trim()??'');
    const due=selectedDue.replace(/^(\d{4})-(\d{2})-(\d{2})T(\d{2}:\d{2})$/u,'$1年$2月$3日$4前');
    remaining+=Number(!assignee.trim())+Number(!task.trim())+Number(!due.trim())+reasons.filter(reason=>explanations[reason]).length;
    const cleanTask=task.trim().replace(/[。；;]+$/u,'');
    const taskBody=due&&due!=='不设截止'&&cleanTask.startsWith(due)?cleanTask.slice(due.length):cleanTask;
    return `让${assignee||'【待选人】'}${due==='不设截止'?'':due||'【待定时间】'}${taskBody||'【待补事项】'}${due==='不设截止'?'，不设截止时间':''}`;
  });
  if(!attention.actions.length)remaining=1;
  return {remaining,preview:sentences.length?sentences.join('；')+'。':'请先补充原话。'};
}
function EmployeeSearch({request,disabled,onSelect,label}:{request:TransportRequest;disabled:boolean;onSelect:(name:string,person:DirectoryEmployee,revisions:DirectoryRevisions)=>void;label:string}){
  const [revisions,setRevisions]=useState<DirectoryRevisions|null>(null);
  const [query,setQuery]=useState('');const [items,setItems]=useState<DirectoryEmployee[]>([]);
  const [status,setStatus]=useState('输入姓名找人');const [retry,setRetry]=useState(0);
  useEffect(()=>{
    if(!query.trim()){setItems([]);setStatus('输入姓名找人');return;}
    const controller=new AbortController();let active=true;
    setItems([]);setStatus('正在找人…');
    const timer=setTimeout(async()=>{
      try{
        const first=await loadDirectoryFirstPage(request,controller.signal);
        const page=await loadAssignablePeople(request,first,query,1,controller.signal);
        if(!active)return;
        const found=page.items.filter(person=>person.assignable!==false).slice(0,6);
        setRevisions(first);setItems(found);setStatus(found.length?'选择一位接收人':'没找到可选的人，换个姓名试试');
      }catch{if(active){setItems([]);setStatus('暂时没能找到人，请重试');}}
    },180);
    return ()=>{active=false;controller.abort();clearTimeout(timer);};
  },[query,request,retry]);
  return <div className="record-attention-people">
    <input type="search" aria-label={label} name={label} autoComplete="off" placeholder="输入姓名搜索…" value={query} disabled={disabled} onChange={event=>setQuery(event.target.value)}/>
    <small role="status">{status}</small>
    {status==='暂时没能找到人，请重试'&&<button type="button" disabled={disabled} onClick={()=>setRetry(value=>value+1)}>重试搜索</button>}
    {items.length>0&&<ul aria-label="搜索结果">{items.map(person=><li key={person.id}><button className="record-attention-person" type="button" disabled={disabled} onClick={()=>{if(revisions)onSelect(person.name,person,revisions);}}><strong>{person.name}</strong><small>{person.departments.map(dept=>dept.name).join(' / ')||person.department||'暂无部门'}</small></button></li>)}</ul>}
  </div>;
}
export function RecordingAttention({attention,transcript,disabled,request,onConfirm,onEdit,recordingId,recordingVersion,onResolved,open}:{recordingId?:string;recordingVersion?:number;onResolved?:()=>void;open?:(target:{kind:'task';id:string})=>void;attention:Attention;transcript:string;disabled:boolean;request:TransportRequest;onConfirm:(text:string)=>void;onEdit:()=>void}){
  const [edits,setEdits]=useState<AttentionEdit[]>([]);const [expanded,setExpanded]=useState(false);
  const id=useId();
  const {remaining,preview}=attentionProgress(attention,edits);
  function update(index:number,patch:AttentionEdit){setEdits(current=>{const next=[...current];next[index]={...next[index],...patch};return next;});}
  function missing(action:Action,reasons:string[],field:'assignee'|'task'|'due'){
    return !({assignee:action.assignee_mention,task:action.task_text,due:action.due_text}[field])?.trim()||reasons.includes({assignee:'assignee',task:'task',due:'due_vague'}[field]);
  }
  if(attention.actions.length>1)return <MultiRecordingAttention {...{attention,transcript,disabled,request,onEdit,recordingId,recordingVersion,onResolved,open}}/>;
  return <section className="record-attention" aria-label="需要你确认">
    <header><h3 aria-live="polite">{remaining?`还差 ${remaining} 处需要你定`:'都补好了，可以下派了'}</h3></header>
    <blockquote className={expanded?'is-expanded':''}>“{transcript}”</blockquote>
    <button className="record-attention-link" type="button" aria-expanded={expanded} onClick={()=>setExpanded(value=>!value)}>{expanded?'收起原话':'展开原话'}</button>
    {!attention.actions.length&&<p>还没听清要做什么，<button className="record-attention-link" type="button" onClick={onEdit}>改原话</button></p>}
    {attention.actions.map((action,index)=>{
      const reasons=actionReasons(attention,index);const edit=edits[index]??{};
      const needsPerson=missing(action,reasons,'assignee'),needsTask=missing(action,reasons,'task'),needsDue=missing(action,reasons,'due');
      return <div className="record-attention-action" key={index} aria-label={`第 ${index+1} 件`}>
        {attention.actions.length>1&&<h4>第 {index+1} 件</h4>}
        <dl>
          <div><dt>给谁</dt><dd>{needsPerson?edit.assignee?<div className="record-attention-chip"><span className="record-attention-check" aria-label="已补好">✓</span><strong>{edit.assignee}</strong><button className="record-attention-link" type="button" disabled={disabled} onClick={()=>update(index,{assignee:''})}>更换</button></div>:<><p className="record-attention-pending"><span>待补</span>没说给谁</p><EmployeeSearch request={request} disabled={disabled} label={`第 ${index+1} 件给谁`} onSelect={name=>update(index,{assignee:name})}/></>:<><span className="record-attention-check" aria-label="已识别">✓</span>{action.assignee_mention}</>}</dd></div>
          <div><dt>做什么</dt><dd>{needsTask?<><p className="record-attention-pending">{edit.task?.trim()?<span className="record-attention-check" aria-label="已补好">✓</span>:<span>待补</span>}把要做的事说清楚</p><input aria-label={`第 ${index+1} 件做什么`} name={`task-${index}`} autoComplete="off" disabled={disabled} value={edit.task??action.task_text??''} maxLength={10000} onChange={event=>update(index,{task:event.target.value})}/></>:<><span className="record-attention-check" aria-label="已识别">✓</span>{action.task_text}</>}</dd></div>
          <div><dt>截止</dt><dd>{needsDue?<><p className="record-attention-pending">{edit.due?<span className="record-attention-check" aria-label="已补好">✓</span>:<span>待补</span>}{edit.due==='不设截止'?'不设截止时间':edit.due?'已选择截止时间':'时间说得不具体'}</p><div className="record-attention-due">
            <label htmlFor={`${id}-${index}`}>截止时间（北京时间）</label>
            <input id={`${id}-${index}`} name={`due-${index}`} autoComplete="off" type="datetime-local" min={beijingMinuteNow()} value={edit.due==='不设截止'?'':edit.due??''} disabled={disabled||edit.due==='不设截止'} onChange={event=>update(index,{due:event.target.value&&!event.target.validity.badInput?event.target.value:''})}/>
            <div className="record-attention-time-meta"><Clock size={13} aria-hidden="true"/>当前北京时间 {beijingNowLabel()}</div>
            <label className="record-attention-no-due"><input name={`no-due-${index}`} type="checkbox" checked={edit.due==='不设截止'} disabled={disabled} onChange={event=>update(index,{due:event.target.checked?'不设截止':''})}/>不设截止时间</label>
          </div></>:<><span className="record-attention-check" aria-label="已识别">✓</span>{action.due_text}</>}</dd></div>
        </dl>
        {reasons.filter(reason=>explanations[reason]).map(reason=><p className="record-attention-pending" key={reason}><span>待补</span>{explanations[reason]}<button className="record-attention-link" type="button" onClick={onEdit}>改原话</button></p>)}
      </div>;
    })}
    <footer className="record-attention-footer">
      <p className="record-attention-preview"><small>将按这句话重新处理：</small><span>{preview}</span></p>
      <div className="record-attention-submit"><button type="button" className="formal-primary" disabled={disabled||remaining>0} onClick={()=>onConfirm(preview)}>确认并下派</button><button type="button" className="record-attention-link" onClick={onEdit}>改原话</button>{remaining>0&&<small role="status">还差 {remaining} 处</small>}</div>
    </footer>
  </section>;
}

// Convert Beijing wall-clock phrases; unsupported or conflicting input stays manual.
export function attentionDueLocal(text:string|null,now:Date=new Date()):string {
  const raw=text?.trim()??'';if(!raw)return '';
  if(/^不设截止(?:时间)?$/u.test(raw))return '不设截止';
  const anchor=new Date(now.getTime()+8*3600000);
  const day=new Date(Date.UTC(anchor.getUTCFullYear(),anchor.getUTCMonth(),anchor.getUTCDate()));
  const date=raw.match(/(?:(\d{4})[-年])?(\d{1,2})[-月](\d{1,2})(?:日|号)?/u);
  if(date){
    const year=Number(date[1]??day.getUTCFullYear()),month=Number(date[2]),dateNum=Number(date[3]);
    day.setUTCFullYear(year,month-1,dateNum);
    if(day.getUTCFullYear()!==year||day.getUTCMonth()!==month-1||day.getUTCDate()!==dateNum)return '';
  }else if(/大后天/u.test(raw))day.setUTCDate(day.getUTCDate()+3);
  else if(/后天/u.test(raw))day.setUTCDate(day.getUTCDate()+2);
  else if(/明天/u.test(raw))day.setUTCDate(day.getUTCDate()+1);
  else {
    const week=raw.match(/(下周|本周|这周|周|星期)([一二三四五六日天])/u);
    if(week){const target='日一二三四五六'.indexOf(week[2]==='天'?'日':week[2]);let delta=(target+6)%7-(day.getUTCDay()+6)%7;if(week[1]==='下周')delta+=7;else if(!/本周|这周/u.test(week[1])&&delta<0)delta+=7;day.setUTCDate(day.getUTCDate()+delta);}
    else if(!/今天|当天|今晚|上午|中午|下午|晚上|下班|上班/u.test(raw))return '';
  }
  if(/[／/]|或者|或是|待定|晚点|稍后|小时|分钟|工作日/u.test(raw))return '';
  let hour=17,minute=0;
  const numeric=raw.replace(/[零〇一二两三四五六七八九十]+(?=点|时|分)/gu,word=>{
    const digit=(value:string)=>'零一二三四五六七八九'.indexOf(value.replace('两','二').replace('〇','零'));
    const parts=word.split('十');return String(parts.length===2?(parts[0]?digit(parts[0]):1)*10+(parts[1]?digit(parts[1]):0):digit(word));
  });
  const clock=numeric.match(/(\d{1,2})(?::|：|点|时)(\d{1,2})?/u);
  if(clock){hour=Number(clock[1]);minute=clock[2]?Number(clock[2]):/半/u.test(raw)?30:0;if(/下午|晚上/u.test(raw)&&hour<12)hour+=12;if(hour>23||minute>59)return '';}
  else if(/下班|下午/u.test(raw))hour=17;
  else if(/上午|中午/u.test(raw))hour=12;
  else if(/晚上|今晚/u.test(raw))hour=20;
  else if(/内/u.test(raw)){hour=23;minute=59;}
  else if(/上班/u.test(raw))hour=9;
  return `${day.toISOString().slice(0,10)}T${String(hour).padStart(2,'0')}:${String(minute).padStart(2,'0')}`;
}
type ItemWrite={key:string;title:string;person:DirectoryEmployee;due:string;revisions:DirectoryRevisions;state:'unknown'|'done'|'rejected';result?:Assignment};
type MultiEdit={title:string;due:string;person?:DirectoryEmployee;revisions?:DirectoryRevisions;write?:ItemWrite;error?:string};
function MultiRecordingAttention({attention,transcript,disabled,request,onEdit,recordingId,recordingVersion,onResolved,open}:{attention:Attention;transcript:string;disabled:boolean;request:TransportRequest;onEdit:()=>void;recordingId?:string;recordingVersion?:number;onResolved?:()=>void;open?:(target:{kind:'task';id:string})=>void}){
  const storageKey=(index:number)=>`a1:recording-assignment:v1:${recordingId}:${index}`;
  const [storageError,setStorageError]=useState('');
  const [items,setItems]=useState<MultiEdit[]>(()=>attention.actions.map(action=>({title:action.task_text??'',due:attentionDueLocal(action.due_text)})));
  const current=useRef(items);const locked=useRef(false);const [busy,setBusy]=useState(false);const [expanded,setExpanded]=useState(false);const id=useId();
  function update(index:number,patch:Partial<MultiEdit>){const next=current.current.map((item,i)=>i===index?{...item,...patch}:item);current.current=next;setItems(next);}
  useEffect(()=>{
    let active=true;const controller=new AbortController();
    try{
      attention.actions.forEach((_,index)=>{
        const raw=localStorage.getItem(storageKey(index));if(!raw)return;
        const write:ItemWrite=JSON.parse(raw);
        if(!write.key||!write.person?.id||!write.revisions||!['unknown','done','rejected'].includes(write.state)||typeof write.title!=='string'||typeof write.due!=='string'||(write.state==='done'&&(!write.result?.resource_id||write.result.request_key!==write.key)))throw Error('invalid record');
        update(index,{title:write.title,due:write.due,person:write.person,revisions:write.revisions,write});
      });
    }catch{setStorageError('本机提交记录无法读取，已停止下派。请保留记录并核对。');}
    void (async()=>{
      try{
        const first=await loadDirectoryFirstPage(request,controller.signal);
        await Promise.all(attention.actions.map(async(action,index)=>{
          if(!action.assignee_mention||current.current[index].person)return;
          const found=await loadAssignablePeople(request,first,action.assignee_mention,1,controller.signal);
          const exact=found.items.filter(person=>person.assignable!==false&&person.name===action.assignee_mention?.trim());
          if(active&&!current.current[index].person&&exact.length===1&&!found.hasMore)update(index,{person:exact[0],revisions:first});
        }));
      }catch{if(active)update(0,{error:'未能核实识别人名，请搜索并选择接收人。'});}
    })();
    return ()=>{active=false;controller.abort();};
  },[attention,recordingId,request]);
  function persist(index:number,write:ItemWrite){
    try{localStorage.setItem(storageKey(index),JSON.stringify(write));update(index,{write,error:''});return true;}
    catch{setStorageError('本机提交记录无法保存，已停止下派。请恢复浏览器存储后重新打开。');return false;}
  }
  function ready(item:MultiEdit){return !!item.person?.id&&!!item.revisions&&!!item.title.trim()&&!!item.due&&(item.due==='不设截止'||item.due>=beijingMinuteNow());}
  async function send(index:number){
    const item=current.current[index];if(item.write?.state==='done')return true;
    if(item.write?.state==='unknown'||!ready(item)||!recordingId)return false;
    const write:ItemWrite={key:crypto.randomUUID(),title:item.title.trim(),person:item.person!,due:item.due,revisions:item.revisions!,state:'unknown'};
    if(!persist(index,write))return false;
    try{
      const result=await new TextDispatchClient(request).createAssignment({idempotency_key:write.key,title:write.title,assignee_id:write.person.id,due_at:write.due==='不设截止'?null:write.due+':00+08:00',no_due:write.due==='不设截止',roster_revision:write.revisions.rosterRevision,authorization_revision:write.revisions.authorizationRevision});
      if(result.request_key!==write.key||!result.id||!result.resource_id||!result.task_saved)throw Error('下派回执无法核对');
      return persist(index,{...write,state:'done',result});
    }catch(error){
      if(isDefinitelyRejected(error)){persist(index,{...write,state:'rejected'});update(index,{error:error instanceof Error?error.message:'未能下派，请核对后重试'});}
      else update(index,{error:'结果待核对，请查询；不会自动重发。'});
      return false;
    }
  }
  async function submit(indices:number[]){
    if(locked.current||disabled||storageError)return;locked.current=true;setBusy(true);
    try{for(const index of indices){if(!await send(index))break;}}finally{locked.current=false;setBusy(false);}
  }
  async function query(index:number){
    if(locked.current)return;const write=current.current[index].write;if(!write)return;
    locked.current=true;setBusy(true);
    try{
      const list=await new TextDispatchClient(request).listAssignments();
      // This contract exposes request_key: a matching title alone is not a receipt.
      const found=list.items.find(item=>item.request_key===write.key);
      if(found?.resource_id&&found.task_saved&&found.title===write.title&&found.assignee_id===write.person.id)persist(index,{...write,state:'done',result:found});
      else update(index,{error:'暂未查到已建任务，结果待核对。请稍后查询，不要重复下派。'});
    }catch{update(index,{error:'查询失败，结果待核对。请稍后再查询。'});}
    finally{locked.current=false;setBusy(false);}
  }
  const done=items.every(item=>item.write?.state==='done');
  const resolveStarted=useRef(false);const resolving=useRef(false);
  const [resolveState,setResolveState]=useState<'idle'|'saving'|'error'|'done'>('idle');
  const resolvedKey=`a1:recording-attention-resolved:v1:${recordingId}`;
  async function resolveAttention(manual=false){
    if(resolving.current||disabled||storageError||!recordingId||!recordingVersion)return;
    resolving.current=true;setResolveState('saving');
    try{
      const task_ids=current.current.map(item=>item.write?.result?.resource_id);
      if(task_ids.some(id=>!id)||new Set(task_ids).size!==task_ids.length)throw Error('任务回执不完整');
      let attempt:{key:string;version:number;conflictRetried?:boolean};
      const saved=localStorage.getItem(resolvedKey);
      if(saved){
        attempt=JSON.parse(saved);
        if(!attempt.key||!Number.isSafeInteger(attempt.version))throw Error('invalid record');
        if(!manual){setResolveState('error');return;}
      }else{
        attempt={key:crypto.randomUUID(),version:recordingVersion};
        localStorage.setItem(resolvedKey,JSON.stringify(attempt));
      }
      const path=`/api/v1/leader/recordings/${recordingId}`;
      for(;;){
        try{
          const result=await request<{recording:{id:string;workflow?:{code?:string}}}>(path+'/attention-resolved',{version:attempt.version,idempotency_key:attempt.key,task_ids});
          if(result.recording?.id!==recordingId||result.recording.workflow?.code!=='ATTENTION_RESOLVED_BY_ITEMS')throw Error('记录状态待核对');
          setResolveState('done');onResolved?.();break;
        }catch(error){
          if((error as {code?:string})?.code!=='VERSION_CONFLICT'||attempt.conflictRetried)throw error;
          const fresh=await request<{version:number;workflow?:{code?:string}}>(path);
          if(fresh.workflow?.code==='ATTENTION_RESOLVED_BY_ITEMS'){setResolveState('done');onResolved?.();break;}
          if(!Number.isSafeInteger(fresh.version))throw Error('录音版本待核对');
          attempt={key:crypto.randomUUID(),version:fresh.version,conflictRetried:true};
          localStorage.setItem(resolvedKey,JSON.stringify(attempt));
        }
      }
    }catch{setResolveState('error');}
    finally{resolving.current=false;}
  }
  useEffect(()=>{
    if(done&&!disabled&&!storageError&&!resolveStarted.current){resolveStarted.current=true;void resolveAttention();}
  },[done,disabled,storageError]);
  const remaining=items.reduce((sum,item)=>sum+(item.write?.state==='done'?0:Number(!item.person)+Number(!item.title.trim())+Number(!item.due||(item.due!=='不设截止'&&item.due<beijingMinuteNow()))),0);
  const blocked=disabled||busy||!!storageError;
  return <section className="record-attention" aria-label="需要你确认">
    <header><h3 aria-live="polite">{done?'已全部下派':remaining?`还差 ${remaining} 处需要你定`:'都补好了，可以逐件下派了'}</h3></header>
    <blockquote className={expanded?'is-expanded':''}>“{transcript}”</blockquote>
    <button className="record-attention-link" type="button" aria-expanded={expanded} onClick={()=>setExpanded(value=>!value)}>{expanded?'收起原话':'展开原话'}</button>
    {items.map((item,index)=>{
      const sent=item.write?.state==='done',unknown=item.write?.state==='unknown',frozen=blocked||sent||unknown;
      return <div className="record-attention-action" key={index} aria-label={`第 ${index+1} 件`}><h4>第 {index+1} 件</h4>
        <dl><div><dt>给谁</dt><dd>{item.person?<div className="record-attention-chip"><span className="record-attention-check">✓</span><strong>{item.person.name} · {item.person.departments?.map(dept=>dept.name).join(' / ')||item.person.department||'暂无部门'}</strong>{!sent&&<button type="button" className="record-attention-link" disabled={frozen} onClick={()=>update(index,{person:undefined,revisions:undefined})}>更换</button>}</div>:<><p className="record-attention-pending"><span>待补</span>请选择接收人</p><EmployeeSearch {...{request}} disabled={frozen} label={`第 ${index+1} 件给谁`} onSelect={(_,person,revisions)=>update(index,{person,revisions})}/></>}</dd></div>
        <div><dt><label htmlFor={`${id}-task-${index}`}>做什么</label></dt><dd><input id={`${id}-task-${index}`} name={`task-${index}`} autoComplete="off" aria-label={`第 ${index+1} 件做什么`} value={item.title} disabled={frozen} maxLength={10000} onChange={event=>update(index,{title:event.target.value})}/></dd></div>
        <div><dt>截止</dt><dd><div className="record-attention-due"><label htmlFor={`${id}-due-${index}`}>截止时间（北京时间）</label><input id={`${id}-due-${index}`} name={`due-${index}`} autoComplete="off" type="datetime-local" min={beijingMinuteNow()} value={item.due==='不设截止'?'':item.due} disabled={frozen||item.due==='不设截止'} onChange={event=>update(index,{due:event.target.value})}/>
        {!item.due&&<small>待补：请选择具体时间</small>}{item.due&&item.due!=='不设截止'&&item.due<beijingMinuteNow()&&<small role="alert">截止时间已过，请修改</small>}
        {!sent&&item.due===attentionDueLocal(attention.actions[index].due_text)&&item.due&&item.due!=='不设截止'&&<small>已按 {item.due.slice(11)} 预填，可修改</small>}
        <label className="record-attention-no-due"><input name={`no-due-${index}`} type="checkbox" checked={item.due==='不设截止'} disabled={frozen} onChange={event=>update(index,{due:event.target.checked?'不设截止':''})}/>不设截止时间</label></div></dd></div></dl>
        {sent?<p className="record-attention-result" role="status">已下派给 {item.write!.person.name} · 截止 {item.write!.due==='不设截止'?'不设截止时间':item.write!.due.replace('T',' ')}{open&&<button type="button" className="record-attention-link" onClick={()=>open({kind:'task',id:item.write!.result!.resource_id!})}>查看任务</button>}</p>:unknown?<div role="status"><p>结果待核对</p><button type="button" disabled={busy} onClick={()=>void query(index)}>查询</button></div>:<button type="button" className="formal-primary record-attention-item-submit" disabled={frozen||!ready(item)||!recordingId} onClick={()=>void submit([index])}>下派这件</button>}
        {item.error&&<p role="alert">{item.error}</p>}
      </div>;
    })}
    <footer className="record-attention-footer">{!done&&<div className="record-attention-submit"><button type="button" className="formal-primary" disabled={blocked||remaining>0||items.some(item=>item.write?.state==='unknown')||!recordingId} onClick={()=>void submit(items.map((_,index)=>index))}>全部下派（{items.length} 件）</button><button type="button" className="record-attention-link" disabled={busy} onClick={onEdit}>改原话</button></div>}
    {storageError&&<p role="alert">{storageError}</p>}
    {done&&<div role="status" aria-live="polite">{resolveState==='saving'?'正在更新录音状态…':resolveState==='error'?<button type="button" className="record-attention-link" disabled={disabled} onClick={()=>void resolveAttention(true)}>记录状态未更新，点此重试</button>:null}</div>}</footer>
  </section>;
}
