/**
 * Archive confirmation sheet for completed employee tasks.
 * Calls employee archive and prompt-dismissal endpoints with each task version.
 * Keep partial failures visible and remove only successfully archived rows.
 */
import {Button,Toast} from 'antd-mobile';
import {X} from 'lucide-react';
import {useEffect,useState} from 'react';
import {Popup} from './AccessiblePopup';
import {ApiError,type FormalApi} from './formal-api';
import {errorMessage} from './formal-data';
import {archiveEmployeeTask,dismissArchivePrompt,type ArchivePrompt} from './unified-api';

type Props={api:FormalApi;items:ArchivePrompt[];single?:boolean;onClose:()=>void;onArchived:(ids:string[])=>void};
type Failure={id:string;title:string;message:string};
const dayTime=new Intl.DateTimeFormat('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',timeZone:'Asia/Shanghai'});
/** Format the acceptance timestamp or return an explicit unknown-time label. */
function acceptedLabel(value?:string) {
  const time=value?Date.parse(value):NaN;
  return Number.isFinite(time)?dayTime.format(time)+' 验收':'验收时间待核对';
}
/** Return readable archive failure text while preserving API messages. */
function failureCopy(error:unknown) {
  if(error instanceof ApiError)return error.message;
  return errorMessage(error);
}

/** One non-blocking bottom sheet for accepted tasks the employee has not archived or dismissed. */
/** Render single or bulk archive prompts and retain rows that fail to archive. */
export function ArchivePromptSheet({api,items,single=false,onClose,onArchived}:Props) {
  const [rows,setRows]=useState<ArchivePrompt[]>(/** Return the current items value. */ ()=>items);
  const [singleMode]=useState(/** Initialize recovered or derived state for ArchivePromptSheet. */ ()=>single||items.length===1);
  const [selected,setSelected]=useState<Set<string>>(/** Initialize recovered or derived state for ArchivePromptSheet. */ ()=>new Set(items.map(/** Return the id field of this entry. */ item=>item.id)));
  const [busy,setBusy]=useState<'archive'|'dismiss'|null>(null);
  const [error,setError]=useState('');
  const [failures,setFailures]=useState<Failure[]>([]);
  useEffect(/** Synchronize browser state for ArchivePromptSheet with the current dependencies. */ ()=>{
    setRows(/** Derive the next rows state from its previous value. */ current=>{
      let changed=false;
      const next=current.map(/** Build one derived entry for ArchivePromptSheet. */ row=>{
        const latest=items.find(/** Test the entry against the ArchivePromptSheet selection condition. */ item=>item.id===row.id);
        if(latest&&latest.version!==row.version){changed=true;return {...row,...latest};}
        return row;
      });
      return changed?next:current;
    });
  },[items]);
  if(!rows.length)return null;
  const one=singleMode;
  const chosen=rows.filter(/** Test the entry against the ArchivePromptSheet selection condition. */ row=>selected.has(row.id));
  const heading=one?`「${rows[0].title}」已验收完成，是否归档？`:`${rows.length} 项任务已验收完成`;
  /** Toggle the supplied identifier in the current selection. */
  const toggle=(id:string)=>setSelected(/** Derive the next selected state from its previous value. */ current=>{
    const next=new Set(current);
    if(next.has(id))next.delete(id);else next.add(id);
    return next;
  });
  /** Archive chosen task versions individually and report partial failures. */
  async function archiveSelected() {
    if(busy)return;
    if(!chosen.length){setError('请选择要归档的任务。');return;}
    setBusy('archive');setError('');setFailures([]);
    const done:string[]=[];
    const failed:Failure[]=[];
    for(const row of chosen){
      try{await archiveEmployeeTask(api,row.id,row.version,crypto.randomUUID());done.push(row.id);}
      catch(failure){failed.push({id:row.id,title:row.title,message:failureCopy(failure)});}
    }
    const doneSet=new Set(done);
    const remaining=rows.filter(/** Test the entry against the archiveSelected selection condition. */ row=>!doneSet.has(row.id));
    setRows(remaining);
    setSelected(/** Derive the next selected state from its previous value. */ current=>{const next=new Set(current);doneSet.forEach(/** Remove the selected entry from its set or registry. */ id=>next.delete(id));return next;});
    setBusy(null);
    if(done.length)onArchived(done);
    if(failed.length){setFailures(failed);setError(`已归档 ${done.length} 项，${failed.length} 项未完成。`);Toast.show({content:`已归档 ${done.length} 项，${failed.length} 项未完成`});}
    else if(!remaining.length){Toast.show({content:`已归档 ${done.length} 项任务`});onClose();}
    else Toast.show({content:`已归档 ${done.length} 项任务`});
  }
  /** Dismiss outstanding archive prompts and retain the sheet when any dismissal fails. */
  async function dismiss() {
    if(busy)return;
    setBusy('dismiss');setError('');setFailures([]);
    let failed=0;
    for(const row of rows){
      try{await dismissArchivePrompt(api,row.id,row.version,crypto.randomUUID());}
      catch(failure){
        if(failure instanceof ApiError&&(failure.status===404||failure.code==='TASK_NOT_ARCHIVABLE'))continue;
        failed+=1;
      }
    }
    setBusy(null);
    Toast.show({content:failed?`已关闭提示，${failed} 项未能保存“暂不”，下次可能再次提醒`:'已暂不提醒'});
    onClose();
  }
  return <Popup visible position="bottom" bodyClassName="sheet-popup" onMaskClick={/** Dismiss the outstanding archive prompts. */ ()=>{if(!busy)void dismiss();}} destroyOnClose>
    <form className="modal-shell" onSubmit={/** Archive the currently selected completed tasks. */ event=>{event.preventDefault();void archiveSelected();}}>
      <div className="modal-head"><div><small>验收完成</small><h2>{heading}</h2></div><button type="button" className="icon-button" aria-label="关闭归档提示" disabled={!!busy} onClick={/** Dismiss the outstanding archive prompts. */ ()=>void dismiss()}><X size={21}/></button></div>
      <div className="modal-content archive-prompt-content">
        <p className="archive-prompt-lead">{one?'归档后这项任务会移到你的历史记录；不影响对方查看和任务记录。':'选择要归档的任务。归档只会从你的进行中列表移到历史记录，不影响对方查看和任务记录。'}</p>
        {one?<div className="archive-prompt-single">
          <strong>{rows[0].issuer||'领导'}已确认完成</strong>
          <small>{acceptedLabel(rows[0].accepted_at||rows[0].completed_at)}</small>
        </div>:<ul className="archive-prompt-list" aria-label="待归档任务">{rows.map(/** Render one list entry in ArchivePromptSheet. */ row=><li key={row.id}>
          <label className="archive-prompt-row">
            <input type="checkbox" checked={selected.has(row.id)} disabled={!!busy} onChange={/** Toggle the selected item state. */ ()=>toggle(row.id)}/>
            <span className="archive-prompt-copy"><strong>{row.title}</strong><small>{row.issuer||'领导'} · {acceptedLabel(row.accepted_at||row.completed_at)}</small></span>
          </label>
        </li>)}</ul>}
        {error&&<p className="field-error" role="alert">{error}</p>}
        {!!failures.length&&<div className="archive-prompt-failures" role="alert"><p>以下任务未能归档：</p><ul>{failures.map(/** Render one list entry in ArchivePromptSheet. */ failure=><li key={failure.id}><strong>{failure.title}</strong>：{failure.message}</li>)}</ul><p className="subnote">请核对后重试；已经归档的任务不会重复处理。</p></div>}
      </div>
      <div className="modal-footer"><Button type="button" disabled={!!busy} onClick={/** Dismiss the outstanding archive prompts. */ ()=>void dismiss()}>暂不</Button><Button color="primary" type="submit" loading={busy==='archive'} disabled={!!busy||!chosen.length}>{one?'归档':'归档所选'}</Button></div>
    </form>
  </Popup>;
}
