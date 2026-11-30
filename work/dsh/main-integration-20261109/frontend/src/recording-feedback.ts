/**
 * Maps recording workflow codes and phases to workbench recovery guidance.
 * Labels explain server state without selecting recipients or moving deadlines.
 */
// Guidance describes recovery only; it never chooses a recipient or deadline.
/** Recovery guidance keyed by server codes; editing remains an explicit user action. */
export const recordingGuidance:Record<string,{title:string;text:string;edit?:boolean}>={
  NATIVE_AUDIO_DOWNLOAD_FAILED:{title:'录音上传失败，请重新录一次',text:'钉钉音频暂时无法下载。'},
  NATIVE_AUDIO_TICKET_UNAVAILABLE:{title:'钉钉录音暂不可用',text:'鉴权服务暂时不可用，请稍后重试。'},
  DEADLINE_UNRESOLVED:{title:'请补充截止时间',text:'这条时间表达还不能确定截止时刻。请核对日期、前后关系或多个时间；可使用“明天下午”（17:00）或“明天下午3点前”。',edit:true},
  DEADLINE_IN_PAST:{title:'截止时间已过',text:'请核对日期和时间，改为你实际希望的截止时间后再保存。系统不会自动顺延。',edit:true},
  DUE_CONFLICT:{title:'截止时间有冲突',text:'正文中出现了不一致的时间，请保留一个明确的截止时间，再保存处理。',edit:true},
  PERSON_RESOLUTION_REQUIRED:{title:'请核对接收人',text:'尚未确认接收人。请检查姓名是否转写正确；有人员核对入口时，先从授权名单选择对应人员。',edit:true},
  PERSON_SELECTION_REQUIRED:{title:'请选择正确的接收人',text:'人员姓名有歧义，请使用“核对指令中的人员”选择对应人员，系统不会猜测接收人。'},
  PERSON_RECIPIENT_CONFLICT:{title:'正文与所选人员不一致',text:'请核对正文姓名和已选接收人，使二者一致后再保存。',edit:true},
  DELEGATE_RECIPIENT_NOT_ALLOWED:{title:'当前不能下派给该人员',text:'接收人不在当前可下派范围内。现有试用规则仅允许三名授权成员互相下派，不支持给自己下派。请核对姓名和接收人。',edit:true},
  MODEL_ATTENTION_REQUIRED:{title:'请核对指令内容',text:'系统尚不能确认这条指令可以直接下派。请核对原文中的接收人和事项；已有时间无需重复补填。',edit:true},
  ACTION_REVIEW_REQUIRED:{title:'请核对要完成的事项',text:'已识别时间，但尚不能确认任务动作。请核对或修改事项描述，原录音会保留。',edit:true},
  DELEGATE_MANUAL_CONFIRMATION_REQUIRED:{title:'请人工核对指令',text:'请检查正文中的人员、事项和时间；需要修改时，在正文中补全后保存。',edit:true},
  RESTORED_RECORDING_MANUAL_REVIEW_REQUIRED:{title:'录音已恢复',text:'系统不会自动重新下派。请核对原有任务和指令，需要修正时再编辑。',edit:true},
  OWNER_CANCELLED_DISPATCH:{title:'已取消下派',text:'录音仍保留，本次自动处理已停止。已存在的任务不会被撤回。'},
  ASR_NOT_CONFIGURED:{title:'转写暂不可用',text:'录音已保留，请稍后查看，或在允许编辑时手动填写完整指令。',edit:true},
  TRANSCRIPT_TOO_SHORT:{title:'录音太短',text:'没有听清完整的指令。请按住按钮完整说出“谁、做什么、什么时候”。',edit:true},
  QUEUE_TIMEOUT:{title:'排队超时',text:'排队超过 5 分钟，本次没有处理。请先刷新状态并检查关联结果，不要反复提交或重新录音。'},
  PROCESSING_INTERRUPTED_OR_DEADLINE:{title:'处理结果待核对',text:'处理超过预期时间，暂时不能确定结果。请刷新状态、查看关联任务，避免重复下派。'},
  PROVIDER_RESULT_UNKNOWN:{title:'处理结果待核对',text:'服务未返回可核对的结果。请先刷新状态并查看关联任务，不要重复提交。'},
  LEGACY_RECORDING_NOT_QUEUED:{title:'历史录音未自动处理',text:'这条录音没有进入自动处理流程。请先检查关联结果，再决定是否编辑指令。',edit:true},
};
/** Human-readable workflow phases used by the recording status renderer. */
export const recordingPhases:Record<string,string>={queued:'等待处理',transcribing:'正在转写录音',extracting:'正在识别人员、事项和时间',applying:'正在校验并处理指令',complete:'处理完成'};
/** Return a recording status label with validated queue positions and resolved-item state. */
export function recordingStatus(flow?:{state:string;phase?:string|null;queue_position?:number;code?:string|null}) {
  if(flow?.code==='ATTENTION_RESOLVED_BY_ITEMS')return '已按条下派';
  if(flow?.state==='processing'&&flow.phase==='queued'&&typeof flow.queue_position==='number'&&Number.isInteger(flow.queue_position)&&flow.queue_position>=0)return flow.queue_position===0?'即将开始处理':`排队中，前面还有 ${flow.queue_position} 条`;
  if(flow?.state==='processing')return recordingPhases[flow.phase??'']||'正在处理';
  return ({awaiting_audio:'等待音频上传',succeeded:'处理完成',needs_attention:'需要你核对',blocked:'暂时无法处理',failed:'本次处理失败',unknown:'处理结果待核对',cancelled:'已取消下派'} as Record<string,string>)[flow?.state??'']||'状态待核对';
}
