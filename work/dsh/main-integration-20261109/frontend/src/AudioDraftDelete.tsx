/**
 * Confirmation control for deleting device-local audio drafts from recovery screens.
 * Delegates deletion to the caller and prevents overlapping deletion requests.
 * Keep the confirmation and failure message available until the user can recover.
 */
import {useEffect,useRef,useState} from 'react';
import {Trash2} from 'lucide-react';
/** Render explicit local-audio deletion confirmation with failure feedback. */
export function AudioDraftDelete({disabled,onDelete}:{disabled:boolean;onDelete:()=>Promise<void>}) {
  const [confirm,setConfirm]=useState(false),[error,setError]=useState('');
  const trigger=useRef<HTMLButtonElement>(null),cancel=useRef<HTMLButtonElement>(null),locked=useRef(false);
  useEffect(/** Synchronize browser state for AudioDraftDelete with the current dependencies. */ ()=>{if(confirm)cancel.current?.focus();},[confirm]);
  /** Run the caller deletion once and retain readable feedback if it fails. */
  async function remove(){if(locked.current||disabled)return;locked.current=true;setError('');try{await onDelete();}catch(e){setError(e instanceof Error?e.message:'删除未完成，请重试。');}finally{locked.current=false;}}
  return <div className="audio-delete-section">
    {!confirm?<button ref={trigger} type="button" className="audio-action audio-action-danger" disabled={disabled} onClick={/** Update confirm from the current value or event. */ ()=>setConfirm(true)}><Trash2 size={18} aria-hidden="true"/>删除此草稿及录音</button>:<div className="audio-delete-confirm" role="group" aria-label="确认删除本机录音草稿">
      <strong>删除这条本机草稿及音频？</strong>
      <p>删除后无法从本机恢复。已上传的录音和已下派任务不会被删除或撤回；原提交凭据会保留，避免重复下派。</p>
      {error&&<p role="alert">{error}</p>}
      <div className="audio-confirm-actions"><button ref={cancel} type="button" className="audio-action" disabled={disabled} onClick={/** Update confirm from the current control state. */ ()=>{setConfirm(false);setError('');requestAnimationFrame(/** Restore focus to the selected control. */ ()=>trigger.current?.focus());}}>取消，继续保留</button><button type="button" className="audio-action audio-action-danger" disabled={disabled} onClick={/** Run the confirmed removal action. */ ()=>void remove()}><Trash2 size={17} aria-hidden="true"/>{disabled?'正在删除…':'确认删除'}</button></div>
    </div>}
    {!confirm&&<small>仅删除这条本机草稿和音频，不影响其他录音或任务。</small>}
  </div>;
}
