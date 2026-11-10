export function recordingProgress(recording) {
 const workflow=recording?.workflow;
 const dispatch=recording?.dispatch;
 const resources=recording?.instruction?.resources;
 const ids=dispatch?.resource_ids;
 if(dispatch?.scope==='workbench_only'&&['dispatched','updated'].includes(dispatch.state)&&
    Array.isArray(ids)&&ids.length&&new Set(ids).size===ids.length&&Array.isArray(resources)&&
    ids.every(id=>typeof id==='string'&&id&&resources.filter(resource=>resource.resource_id===id).length===1)){
  const tasks=resources.filter(resource=>resource.resource_kind==='task'&&ids.includes(resource.resource_id));
  if(tasks.length)return {kind:'success',label:'已下派，点击查看',tasks};
 }
 if(workflow?.state==='awaiting_audio')return {kind:'saving',label:'正在保存录音'};
 if(workflow?.state==='processing')return {kind:'processing',label:({
  queued:'录音已保存，等待处理',transcribing:'正在转写录音',extracting:'正在解析指令',
  matching:'正在匹配员工',applying:'正在核对匹配并写入工作台'
 })[workflow.phase]||'正在处理录音'};
 if(workflow?.terminal===true&&workflow.state!=='unknown'&&dispatch?.scope==='workbench_only'&&
    (dispatch?.state==='not_dispatched'||
     Array.isArray(resources)&&Array.isArray(ids)&&ids.every(id=>resources.some(r=>r.resource_id===id&&r.resource_kind==='task_request')))){
  if(workflow.state==='failed')return {kind:'review',label:'处理失败，点击查看'};
  return {kind:'review',label:'未下派，点击核对'};
 }
 return {kind:'waiting',label:'等待确认处理结果'};
}

export function recordingText(recording) {
 return [recording?.instruction?.text,recording?.transcript?.text]
  .find(text=>typeof text==='string'&&text.trim())||'';
}

export function mountRecordingProgress(root,{onOpen}){
 const entries=new Map();
 const status=root.querySelector('[role=status]');
 const action=root.querySelector('[data-recording-open]');
 const more=root.querySelector('[data-recording-more]');
 const close=root.querySelector('[data-recording-close]');
 let selected=null;
 function draw(){
  const entry=entries.get(selected);
  root.hidden=!entry;
  if(!entry)return;
  const state=entry.state;
  const interactive=['success','review','local'].includes(state.kind);
  const label=state.label+' · '+entry.name;
  if(status.textContent!==label)status.textContent=label;
  action.hidden=!interactive;
  if(interactive&&action.textContent!==state.label)action.textContent=state.label;
  more.hidden=entries.size<2;
  more.textContent='其他 '+(entries.size-1)+' 条';
 }
 action.onclick=()=>{const entry=entries.get(selected);if(entry)onOpen(entry);};
 more.onclick=()=>{
  const keys=[...entries.keys()];
  selected=keys[(keys.indexOf(selected)+1)%keys.length];
  draw();
 };
 close.onclick=()=>{
  entries.delete(selected);
  selected=[...entries.keys()].at(-1);
  draw();
 };
 function begin(key,name,local=false){
  if(!key)return;
  const existing=entries.get(key);
  entries.set(key,{...existing,name,state:local
   ?{kind:'local',label:'已保存到本机，点击查看'}
   :{kind:'saving',label:'正在保存录音'}});
  selected=key;
  draw();
 }
 return {
  begin,
  bind(key,id){
   const entry=entries.get(key);
   if(entry&&typeof id==='string'&&id&&(!entry.id||entry.id===id))entry.id=id;
  },
  update(recording){
   for(const entry of entries.values())if(entry.id===recording.id){
    const previous=entry.recording;
    if(Number.isInteger(recording.version)&&Number.isInteger(previous?.version)){
     if(recording.version<previous.version)continue;
     if(recording.version===previous.version&&previous.workflow?.terminal===true&&recording.workflow?.terminal===false)continue;
    }
    entry.recording=recording;
    if(entry.uploadUncertain&&recording.workflow?.state==='awaiting_audio')continue;
    entry.uploadUncertain=false;
    entry.state=recordingProgress(recording);
   }
   draw();
  },
  waiting(key){
   for(const [entryKey,entry] of entries)if((key===undefined||entryKey===key)&&['saving','processing','waiting'].includes(entry.state.kind)){
    if(key!==undefined)entry.uploadUncertain=true;
    entry.state={kind:'waiting',label:'等待确认处理结果'};
   }
   draw();
  },
  waitingFor(id){
   for(const entry of entries.values())if(entry.id===id&&['saving','processing','waiting'].includes(entry.state.kind)){
    entry.state={kind:'waiting',label:'等待确认处理结果'};
   }
   draw();
  },
  ids(){return [...new Set([...entries.values()].map(entry=>entry.id).filter(Boolean))];},
  clear(){entries.clear();selected=null;draw();}
 };
}
