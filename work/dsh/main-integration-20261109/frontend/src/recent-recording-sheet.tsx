import {useCallback,useEffect,useRef,useState} from 'react';
import {X} from 'lucide-react';
import {Popup} from './AccessiblePopup';
import {FormalApi,idPath,leader} from './formal-api';
import type {Target} from './formal-data';
import {recordingSteps,stoppedText} from './RecordingTimeline';
import {recordingGuidance} from './recording-feedback';
import './recent-recording-sheet.css';

type Recording={id:string;workflow?:Parameters<typeof recordingSteps>[0]&{attention?:{actions:{task_text?:string;assignee_mention?:string;due_text?:string;due_at?:string|null;reasons?:string[]}[]};person_selection?:{id:string;state?:string}};transcript?:{text:string};instruction?:{resources:{resource_id?:string;title:string;assignee?:{name:string};due_at?:string|null}[]}};

/** A read-only view of the automatic pipeline; all recovery actions stay in recording detail. */
export function RecentRecordingSheet({api,id,onClose,openRecording,open}:{api:FormalApi;id:string;onClose:()=>void;openRecording:()=>void;open:(target:Target)=>void}) {
  const [row,setRow]=useState<Recording>();
  const [readError,setReadError]=useState(false);
  const [selection,setSelection]=useState<{recordingId:string;mention?:string;draft?:{title:string;due_at?:string|null;no_due:boolean}|null}>();
  const drag=useRef<number>();
  const focusTitle=useCallback((title:HTMLHeadingElement|null)=>{title?.focus({preventScroll:true});},[]);
  useEffect(()=>{
    let disposed=false,busy=false,terminal=false,timer:ReturnType<typeof setTimeout>|undefined;
    const controller=new AbortController();
    const read=async()=>{
      if(disposed||busy||terminal||document.visibilityState!=='visible')return;
      clearTimeout(timer);busy=true;
      let delay=1500;
      try{
        const value=await api.api<Recording>(leader+'/recordings/'+idPath(id),undefined,{signal:controller.signal});
        if(value.id!==id)throw Error('录音回执无法对应');
        if(disposed)return;
        setRow(value);setReadError(false);
        terminal=['succeeded','needs_attention','blocked','failed','unknown','cancelled'].includes(value.workflow?.state??'');
      }catch{if(!disposed){setReadError(true);delay=5000;}}
      finally{busy=false;if(!disposed&&!terminal)timer=setTimeout(()=>void read(),delay);}
    };
    const visible=()=>{if(document.visibilityState==='visible')void read();else clearTimeout(timer);};
    document.addEventListener('visibilitychange',visible);void read();
    return()=>{disposed=true;clearTimeout(timer);controller.abort();document.removeEventListener('visibilitychange',visible);};
  },[api,id]);
  const flow=row?.workflow??{state:'processing',phase:'queued'};
  const model=recordingSteps(flow,true,!!row?.transcript?.text);
  const state=flow.state,code=flow.code??'';
  const running=state==='processing'||state==='awaiting_audio';
  const tone=model.success?'success':state==='cancelled'?'muted':state==='blocked'||state==='failed'?'danger':running?'running':'warning';
  const status=model.success?'已下派':state==='cancelled'?'已取消':state==='unknown'?'结果待核对':state==='needs_attention'?(stoppedText[code]||'等你确认'):state==='blocked'||state==='failed'?(recordingGuidance[code]?.title||(state==='failed'?'本次处理失败':'暂时无法处理')):running?model.steps[model.current].text:'结果待核对';
  const resources=row?.instruction?.resources??[],first=resources[0];
  const loadSelection=state==='needs_attention'&&!resources.length&&!flow.attention?.actions.length&&!!flow.person_selection;
  useEffect(()=>{
    setSelection(undefined);
    if(!loadSelection)return;
    let active=true;const controller=new AbortController();
    void api.api<{mention?:string;draft?:{title:string;due_at?:string|null;no_due:boolean}|null}>(leader+'/person-selections/'+idPath(id),undefined,{signal:controller.signal}).then(value=>{
      if(active)setSelection({...value,recordingId:id});
    }).catch(()=>{/* Unknown fields use the stopped-state fallback. */});
    return()=>{active=false;controller.abort();};
  },[api,id,loadSelection]);
  // Calendar arithmetic uses Shanghai dates, including midnight and month/year rollover.
  const due=(value?:string|null)=>{
    if(!value)return '未设截止';
    const date=new Date(value);if(!Number.isFinite(date.getTime()))return '截止待核对';
    const parts=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(date);
    const get=(key:string)=>parts.find(part=>part.type===key)?.value??'';
    const day=new Date(Date.UTC(+get('year'),+get('month')-1,+get('day'))).getTime();
    const todayParts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());
    const now=(key:string)=>Number(todayParts.find(part=>part.type===key)?.value);
    const today=Date.UTC(now('year'),now('month')-1,now('day'));
    return (day===today?'今天':day===today+86400000?'明天':`${get('month')}月${get('day')}日`)+` ${get('hour')}:${get('minute')}`;
  };
  const needs=state==='needs_attention';
  const selected=selection?.recordingId===id?selection:undefined;
  const personNeeded=/PERSON_|RECIPIENT/.test(code),deadlineNeeded=/DEADLINE|DUE_CONFLICT/.test(code);
  const understood=resources.length?resources.map(resource=>({title:resource.title,mention:resource.assignee?.name,due:resource.due_at?due(resource.due_at):undefined,personNeeded,deadlineNeeded})):
    flow.attention?.actions.length?flow.attention.actions.map(item=>({title:item.task_text,mention:item.assignee_mention,due:item.due_at?due(item.due_at):item.due_text,personNeeded:personNeeded||/PERSON_|RECIPIENT/.test((item.reasons??[]).join(' ')),deadlineNeeded:deadlineNeeded||/DEADLINE|DUE_CONFLICT/.test((item.reasons??[]).join(' '))})):
    [{title:selected?.draft?.title,mention:selected?.mention,due:selected?.draft?.no_due?'不设截止':selected?.draft?.due_at?due(selected.draft.due_at):undefined,personNeeded,deadlineNeeded}];
  const stoppedFields=understood.map(item=>[
    {label:'给谁',value:item.personNeeded?'待你选择'+(item.mention?`（原话：${item.mention}）`:''):item.mention,needed:item.personNeeded},
    {label:'做什么',value:item.title,needed:false},
    {label:'截止',value:item.deadlineNeeded?'待你确定':item.due,needed:item.deadlineNeeded},
  ]);
  const hideFields=['failed','blocked','unknown','cancelled'].includes(state)&&!understood.some(item=>item.title||item.mention||item.due);

  const action=running?'识别完成后自动下派':model.success?(resources.length>1?`✓ 已下派 ${resources.length} 项`:`✓ 已下派${first?.assignee?.name?'给 '+first.assignee.name:''}`):needs?(/PERSON_|RECIPIENT/.test(code)?'去选人':/DEADLINE|DUE_CONFLICT/.test(code)?'去定时间':'去确认'):'查看详情';
  const actionIsDetail=!running&&!model.success&&!needs;
  return <Popup visible position="bottom" style={{'--z-index':'1100'}} bodyClassName="recent-recording-popup" onMaskClick={onClose} onClose={onClose} destroyOnClose>
    <section className={'recent-recording-sheet is-'+tone}>
      <div className="recent-recording-handle" onPointerDown={event=>{drag.current=event.clientY;event.currentTarget.setPointerCapture(event.pointerId);}} onPointerUp={event=>{if(drag.current!==undefined&&event.clientY-drag.current>45)onClose();drag.current=undefined;}} onPointerCancel={()=>{drag.current=undefined;}}><span/></div>
      <header><h2 ref={focusTitle} tabIndex={-1}>刚才的录音</h2><button className="icon-button" aria-label="关闭" onClick={onClose}><X size={20}/></button></header>
      <div className="recent-recording-meta"><span>录音处理进度</span><span>{model.success?'4 步已完成':`第 ${model.current+1} / 4 步`}</span></div>
      <p className="recent-recording-status" aria-live="polite">{status}</p>
      <ol className="recent-recording-steps">{model.steps.map(step=><li key={step.title} className={step.done?'is-done':step.active?'is-active':'is-future'} aria-current={step.active?'step':undefined}><span className="recent-recording-bar"/><strong>{step.title}</strong><small>{step.text}</small></li>)}</ol>
      {readError&&<p className="recent-recording-error" role="status">暂时读不到最新进度，正在重试</p>}
      {row?.transcript?.text&&<section className="recent-recording-result"><h3>识别结果{resources.length>1?` · 共 ${resources.length} 项`:''}</h3><blockquote>“{row.transcript.text}”</blockquote>
        {!running&&!model.success?(!hideFields&&(stoppedFields.length>1?<ul>{stoppedFields.map((fields,index)=><li key={index}>{[fields[1],fields[0],fields[2]].map((field,i)=><span key={field.label}>{i>0?' · ':''}<span className={field.needed?'is-needed':field.value?'':'is-pending'}>{field.value||'未识别'}</span></span>)}</li>)}</ul>:<dl>{stoppedFields[0].map(field=><div key={field.label}><dt>{field.label}</dt><dd className={field.needed?'is-needed':field.value?'':'is-pending'}>{field.value||'未识别'}</dd></div>)}</dl>)):
        resources.length>1?<ul>{resources.map((resource,index)=><li key={resource.resource_id??index}>{model.success&&<span className="recent-recording-check">✓ </span>}{resource.title} · {resource.assignee?.name??'识别中…'} · {due(resource.due_at)}</li>)}</ul>:<dl>{[['给谁',first?.assignee?.name],['做什么',first?.title],['截止',first?due(first.due_at):undefined]].map(([label,value])=><div key={label}><dt>{label}</dt><dd className={value?'':'is-pending'}>{model.success&&value&&<span className="recent-recording-check">✓ </span>}{value??'识别中…'}</dd></div>)}</dl>}
      </section>}
      <button className={'recent-recording-action '+(running?'is-disabled':model.success?'is-success':needs?'is-primary':'is-outline')} disabled={running} onClick={()=>{if(model.success&&first?.resource_id){onClose();open({kind:'task',id:first.resource_id});}else openRecording();}}>{action}</button>
      {!actionIsDetail&&<button className="recent-recording-detail" onClick={openRecording}>查看录音详情</button>}
    </section>
  </Popup>;
}
