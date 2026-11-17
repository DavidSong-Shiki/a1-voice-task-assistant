import './recording-attention.css';
export type Attention={reasons:string[];actions:{task_text:string|null;assignee_mention:string|null;due_text:string|null;reasons:string[]}[]};
const reasons:Record<string,string>={assignee:'接收人不明确',task:'事项不明确',due_vague:'时间不明确',target_task:'不确定是哪条任务',conflict:'前后说法冲突',incomplete:'指令不完整',unspecified:'系统无法确认'};
const deadlines=[['今天下班前','，今天下班前完成'],['明天','，明天完成'],['本周五','，本周五前完成'],['不设截止','，不设截止时间']];
export function RecordingAttention({attention,disabled,onDeadline}:{attention:Attention;disabled:boolean;onDeadline:(suffix:string)=>void}) {
  const vague=attention.reasons.includes('due_vague')||attention.actions.some(action=>action.reasons.includes('due_vague'));
  return <section className="record-attention" aria-label="需要你确认">
    <h3>需要你确认</h3>
    {attention.reasons.length>0&&<p>{[...new Set(attention.reasons.map(reason=>reasons[reason]??reasons.unspecified))].join('、')}</p>}
    {attention.actions.map((action,index)=><div className="record-attention-action" key={index}>
      <strong>动作 {index+1}</strong>
      <dl>{[['事项',action.task_text],['接收人',action.assignee_mention],['时间',action.due_text]].map(([label,value])=><div key={label}><dt>{label}</dt><dd className={value?.trim()?'':'is-missing'}>{value?.trim()||'未识别'}</dd></div>)}</dl>
      {action.reasons.length>0&&<p>{[...new Set(action.reasons.map(reason=>reasons[reason]??reasons.unspecified))].join('、')}</p>}
    </div>)}
    {vague&&<><div className="record-attention-shortcuts">{deadlines.map(([label,suffix])=><button className="record-attention-deadline" type="button" key={label} disabled={disabled} onClick={()=>onDeadline(suffix)}>{label}</button>)}</div><small>选择后会补充到指令正文，核对后点击保存才会提交。</small></>}
  </section>;
}
