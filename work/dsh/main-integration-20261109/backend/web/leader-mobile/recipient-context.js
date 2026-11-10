// Canonical target fields only; display snapshots never become server identity.
export function recipientAllowed(session,config){return session?.features?.recipient_selection===true&&config?.features?.recipient_selection===true;}
export function recipientRequest(selected){
 if(!selected)return null;
 const employee_id=selected.employee?.id,roster_revision=selected.rosterRevision,authorization_revision=selected.authorizationRevision;
 if(typeof employee_id!=='string'||!employee_id||typeof roster_revision!=='string'||!roster_revision||!Number.isSafeInteger(authorization_revision))throw Error('接收人版本不完整，请重新选择员工');
 return {employee_id,roster_revision,authorization_revision};
}
export function freezeRecipient(selected,session,config){
 if(!selected)return {};
 if(!recipientAllowed(session,config))throw Error('当前服务端尚未开放接收人绑定，请清除预选后再操作');
 return {recipient_selection:recipientRequest(selected),recipient_display:{name:selected.employee.name,departments:structuredClone(selected.employee.departments||[])}};
}
export function recipientSummary(binding){
 if(!binding)return '未指定接收人';
 if(binding.state!=='valid'||!binding.employee)return binding.state==='stale'?'接收人名单版本已变化，请重新选择员工':'接收人当前不可用，请重新选择员工';
 return '已绑定接收人：'+binding.employee.name+' · '+(binding.employee.departments||[]).map(d=>(d.path?.length?d.path.map(p=>p.name):[d.name]).join(' / ')).join('；');
}
export function validationNotice(config){
 if(config?.directory?.simulation===false)return '员工候选以授权目录核验为准 · 任务只写工作台，不通知员工；转写和模型调用以本条处理证据为准。';
 const v=config?.validation;
 return v?.scope==='isolated_synthetic_directory'&&v.synthetic_audio_upload_enabled===true&&typeof v.instance_id==='string'&&!!v.instance_id&&v.notifications_to_employees===false?'独立测试环境 · 合成名单与任务 · 不通知员工；模型仅使用已批准结果回放。':'测试音频流程未开放：需要服务端配置独立测试实例与合成名单。';
}
