/**
 * Recording detail timeline derived from the server workflow and saved audio evidence.
 * Uses recording feedback guidance to explain blocked, failed, and uncertain stages.
 * Show completed phases only when the available evidence supports them.
 */
import {recordingGuidance,recordingStatus} from './recording-feedback';
import './recording-timeline.css';

export const stoppedText:Record<string,string>={
  OWNER_CANCELLED_DISPATCH:'已取消',
  PERSON_SELECTION_REQUIRED:'等你选人',
  PERSON_RESOLUTION_REQUIRED:'等你核对人员',PERSON_RECIPIENT_CONFLICT:'等你核对人员',DELEGATE_RECIPIENT_NOT_ALLOWED:'等你核对人员',
  DEADLINE_UNRESOLVED:'等你定时间',DEADLINE_IN_PAST:'等你定时间',DUE_CONFLICT:'等你定时间',
  ACTION_REVIEW_REQUIRED:'等你确认',MODEL_ATTENTION_REQUIRED:'等你确认',MULTI_ACTION_REVIEW_REQUIRED:'等你确认',DELEGATE_MANUAL_CONFIRMATION_REQUIRED:'等你确认',
  QUEUE_TIMEOUT:'结果待核对',PROCESSING_INTERRUPTED_OR_DEADLINE:'结果待核对',PROVIDER_RESULT_UNKNOWN:'结果待核对',
};

type Flow={state:string;phase?:string|null;code?:string;queue_position?:number};
/** Derive completed and current timeline stages from verified workflow evidence. */
export function recordingSteps(flow:Flow|undefined,audioSaved:boolean,transcribed:boolean) {
  const success=flow?.state==='succeeded';
  const phases:Record<string,number>={queued:1,transcribing:1,extracting:2,applying:3};
  // Unknown server phases must not invent progress; saved audio and transcript provide the fallback evidence.
  const verifiedPhase=phases[flow?.phase??''];
  const current=success?3:flow?.state==='awaiting_audio'?0:verifiedPhase??(transcribed?2:audioSaved?1:0);
  const busy=flow?.state==='processing'&&verifiedPhase!==undefined;
  const stopped=['needs_attention','blocked','failed','unknown','cancelled'].includes(flow?.state??'');
  const doneText=['音频已保存',transcribed?'已转成文字':'使用核对后的正文','人、事、时间已确认','已处理'];
  const activeText=['正在上传…',flow?.phase==='queued'?recordingStatus(flow):'正在转成文字…','正在识别人、事、时间…','正在校验并下派…'];
  const guidance=recordingGuidance[flow?.code??''];
  return {current,success,busy,stopped,guidance,steps:['上传','转写','理解指令','校验下派'].map(/** Build one derived entry for recordingSteps. */ (title,i)=>{
    const done=success||(i<current&&(i!==0||audioSaved)&&(i!==1||transcribed));
    const active=!success&&i===current;
    return {title,done,active,text:done?doneText[i]:active?(stopped?(stoppedText[flow?.code??'']||'需要你核对'):busy?activeText[i]:i===0?'等待原始音频上传':'当前阶段待核对'):flow?.state==='cancelled'?'未继续处理':i<current?'未记录此阶段结果':'等上一步'};
  })};
}

/** Render processing stages and guidance without inferring unverified completion. */
export function RecordingTimeline({flow,audioSaved,transcribed,readError=false}:{flow?:Flow;audioSaved:boolean;transcribed:boolean;readError?:boolean}) {
  const model=recordingSteps(flow,audioSaved,transcribed);
  const title=readError?'状态暂时无法刷新':model.guidance?.title||recordingStatus(flow as {state:string;phase?:string});
  const busy=model.busy&&!readError;
  return <section className={'record-timeline '+(model.stopped||readError?'is-paused ':'')+(model.success&&!readError?'is-success ':'')+(readError?'is-stale':'')} aria-label="录音处理进度">
    <div className="record-timeline-meta"><span>录音处理进度</span><span>{readError?'上次读取状态':model.success?'4 步已完成':flow?.state==='cancelled'?'已停止':`第 ${model.current+1} / 4 步`}</span></div>
    <div className="record-timeline-title" role="status" aria-live="polite"><h3>{title}</h3></div>
    <ol className="record-timeline-list">{model.steps.map(/** Render one list entry in RecordingTimeline. */ step=><li key={step.title} className={step.done?'is-done':step.active?(busy?'is-current is-running':'is-current'):'is-future'} aria-current={step.active?'step':undefined}>
      <span className="record-timeline-bar" aria-hidden="true"/>
      <strong>{step.title}</strong><small>{readError&&step.active?'上次读取状态':step.text}</small>
    </li>)}</ol>
    {readError&&<p className="record-timeline-read-error">状态暂时无法刷新，下方为上次读取的步骤，请勿重复提交。</p>}
  </section>;
}
