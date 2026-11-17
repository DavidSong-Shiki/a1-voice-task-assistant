import {recordingGuidance,recordingStatus} from './recording-feedback';

type Flow={state:string;phase?:string|null;code?:string;queue_position?:number};
export function recordingSteps(flow:Flow|undefined,audioSaved:boolean,transcribed:boolean) {
  const success=flow?.state==='succeeded';
  const phases:Record<string,number>={queued:1,transcribing:1,extracting:2,applying:3};
  const verifiedPhase=phases[flow?.phase??''];
  const current=success?3:flow?.state==='awaiting_audio'?0:verifiedPhase??(transcribed?2:audioSaved?1:0);
  const busy=flow?.state==='processing'&&verifiedPhase!==undefined;
  const stopped=['needs_attention','blocked','failed','unknown','cancelled'].includes(flow?.state??'');
  const doneText=['原始音频已保存',transcribed?'语音已转成文字':'已使用核对后的正文','指令信息已核对','指令已处理，请查看实际结果'];
  const activeText=['等待原始音频上传',flow?.phase==='queued'?recordingStatus(flow):'将你说的话转换成文字','识别人员、事项和截止时间','核对权限与时间，处理工作安排'];
  const guidance=recordingGuidance[flow?.code??''];
  return {current,success,busy,stopped,guidance,steps:['上传','转写','理解指令','校验下派'].map((title,i)=>{
    const done=success||(i<current&&(i!==0||audioSaved)&&(i!==1||transcribed));
    const active=!success&&i===current;
    return {title,done,active,text:done?doneText[i]:active?(stopped?(guidance?.title||recordingStatus(flow as {state:string;phase?:string})):busy?activeText[i]:i===0?'等待原始音频上传':'当前阶段待核对'):flow?.state==='cancelled'?'未继续处理':i<current?'未记录此阶段结果':'等待前一步完成'};
  })};
}

export function RecordingTimeline({flow,audioSaved,transcribed,readError=false}:{flow?:Flow;audioSaved:boolean;transcribed:boolean;readError?:boolean}) {
  const model=recordingSteps(flow,audioSaved,transcribed);
  const title=readError?'状态暂时无法刷新':model.guidance?.title||recordingStatus(flow as {state:string;phase?:string});
  const busy=model.busy&&!readError;
  const hint=readError?'下方保留上次读取的步骤，请重新读取状态，勿重复提交。':model.success?'处理已完成，请在下方查看实际任务或查询结果。':flow?.state==='cancelled'?'原录音仍保留，不会撤回已经存在的任务。':model.stopped?'请在下方查看原因和下一步操作，无需重新录音。':audioSaved?'录音已保存，关闭窗口不会中断后台处理。':'正在等待音频，请勿重复提交。';
  return <section className={'record-timeline '+(model.stopped||readError?'is-paused':'')} aria-label="录音处理进度">
    <div className="record-timeline-meta"><span>录音处理进度</span><span>{readError?'上次读取状态':model.success?'4 步已完成':flow?.state==='cancelled'?'已停止':`第 ${model.current+1} / 4 步`}</span></div>
    <div className="record-timeline-title" role="status" aria-live="polite"><span className={busy?'record-timeline-spinner':'record-timeline-mark'} aria-hidden="true">{busy?'':model.success?'✓':flow?.state==='cancelled'?'—':model.stopped||readError?'!':'·'}</span><h3>{title}</h3></div>
    <ol className="record-timeline-list">{model.steps.map((step,i)=><li key={step.title} className={step.done?'is-done':step.active?(busy?'is-current is-running':'is-current'):'is-future'} aria-current={step.active?'step':undefined}>
      <span className="record-timeline-node" aria-hidden="true">{step.done?'✓':step.active&&(model.stopped||readError)?'!':i+1}</span>
      <div><strong>{step.title}</strong><small>{step.text}</small></div>
    </li>)}</ol>
    <p className="record-timeline-hint">{hint}</p>
  </section>;
}
