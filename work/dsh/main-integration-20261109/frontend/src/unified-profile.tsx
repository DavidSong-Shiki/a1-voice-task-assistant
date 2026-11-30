/**
 * Renders the expandable personal profile and notification link in the workbench.
 * Reads through FormalApi and checks the employee identity before displaying profile details.
 */
import {useState} from 'react';
import {Bell,ChevronDown,RefreshCw,UserRound} from 'lucide-react';
import {Read,useLoad,fmt,type Target} from './formal-data';
import type {FormalApi,Session} from './formal-api';
type Profile={contract_version:string;employee_id:string;nickname?:string;display_name?:string;source?:string;synced_at?:string;fallback_reason?:string};
/** Render profile details after checking the contract and current employee identity. */
export function UnifiedProfile({api,session,open}:{api:FormalApi;session:Session;open:(target:Target)=>void}){
 const [expanded,setExpanded]=useState(false),[tick,setTick]=useState(0);
 const state=useLoad('profile:'+tick,/** Perform the scoped API request for the current load revision. */ async signal=>{
  const value=await api.api<Profile>('/api/v1/employee/profile',undefined,{signal});
  // Reject another employee's profile even if the rest of the response looks valid.
  if(value.contract_version!=='employee.v1'||value.employee_id!==api.employeeId)throw Error('个人资料范围无法核对');
  return value;
 });
 return <section className="panel unified-profile"><button className="profile-disclosure" aria-expanded={expanded} onClick={/** Update expanded state for this click interaction. */ ()=>setExpanded(!expanded)}><span className="avatar self"><UserRound size={22}/></span><span><strong>{session.user.name}</strong><small>{session.user.department||'部门未提供'} · 我的资料</small></span><ChevronDown className={expanded?'rotated':''} size={18}/></button>{expanded&&<div className="profile-content"><Read state={state} retry={/** Update tick state for this retry interaction. */ ()=>setTick(/** Compute the next tick state from the previous value. */ v=>v+1)}>{/** Render the loaded data using the current view state and controls. */ profile=><><dl>{[['个人昵称',profile.nickname||'未提供'],['员工姓名',profile.display_name||session.user.name],['所属部门',session.user.department||'未提供'],['资料来源',profile.source==='unavailable'?'当前授权资料':profile.source||'未提供'],['最近同步',fmt(profile.synced_at)||'暂无同步记录']].map(/** Render the corresponding list item with its own identity and controls. */ ([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>{profile.fallback_reason&&<p className="subnote">部分资料暂不可用，当前显示已授权的身份信息。</p>}</>}</Read><button className="profile-refresh" onClick={/** Update tick state for this click interaction. */ ()=>setTick(/** Compute the next tick state from the previous value. */ v=>v+1)}><RefreshCw size={15}/>刷新本人资料</button></div>}
 <div className="profile-notifications"><button className="profile-disclosure" onClick={/** Open the selected resource for this click interaction. */ ()=>open({kind:'push',id:'delivery'})}><Bell size={19}/><span><strong>本人外部通知状态</strong><small>查看通知渠道与发送记录</small></span><ChevronDown size={18}/></button></div></section>;
}
