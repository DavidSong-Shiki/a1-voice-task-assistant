/**
 * Provides transcription recovery controls for recording details in the formal workbench.
 * Only resume reads of an existing remote job whose recording, audio hash, and actor binding match.
 * Persist the original read intent until its result is verified; recovery must not upload audio again.
 */
import {useState} from 'react';
import {FormalApi,idPath,leader} from './formal-api';
import {Read,definitelyRejected,useLoad,useMutation} from './formal-data';

type Job={id:string;version:number;recording_id:string;state:string;phase:string;read_attempts:number;
  source?:{audio_sha256?:string};remote?:{task_uuid?:string};retry?:{allowed:boolean;kind?:string;not_before?:string};
  allowed_actions?:{resume_read?:boolean};error?:{code:string}};
type Intent={version:number;idempotency_key:string;readAttempts:number};

/** Show recovery only when a transcription job has its audio and account binding. */
export function TranscriptionControls({api,recordingId,jobId,sha,binding}:{api:FormalApi;recordingId:string;jobId?:string;sha?:string;binding?:string}) {
  return <section className="panel formal-panel"><h2>转写恢复</h2>
    {jobId&&sha&&binding&&/^[a-f0-9]{64}$/.test(binding)?<ReadOnlyResume key={jobId} {...{api,recordingId,jobId,sha,binding}}/>:
      <><p>当前录音没有可继续查询的转写任务。</p><button disabled>重新转写</button></>}
  </section>;
}
/** Manage a persisted read-resume intent for one existing transcription job. */
function ReadOnlyResume({api,recordingId,jobId,sha,binding}:{api:FormalApi;recordingId:string;jobId:string;sha:string;binding:string}) {
  const [tick,setTick]=useState(0);
  /** Advance the load revision to read the latest server state. */
  const reload=()=>setTick(/** Compute the next tick state from the previous value. */ value=>value+1);
  // Bind recovery to both the actor and job so another account cannot reuse this intent.
  const slot='a1-v2-transcription-resume:'+binding+':'+jobId;
  const [intent,setIntent]=useState<Intent|null|false>(/** Read the browser-stored value for the initial component value. */ ()=>{
    try{
      const raw=localStorage.getItem(slot);
      if(!raw)return null;
      const value=JSON.parse(raw);
      return Number.isSafeInteger(value.version)&&Number.isSafeInteger(value.readAttempts)&&typeof value.idempotency_key==='string'?value:false;
    }catch{return false;}
  });
  const mutation=useMutation();
  const path=leader+'/transcription-jobs/'+idPath(jobId);
  /** Reject a transcription response that does not match the bound job, recording, and audio. */
  function validate(value:Job){
    if(value?.id!==jobId||value.recording_id!==recordingId||value.source?.audio_sha256!==sha||!Number.isSafeInteger(value.version))
      throw Error('转写记录与当前录音绑定不一致');
    return value;
  }
  const state=useLoad('job'+tick,/** Perform the scoped API request for the current load revision. */ signal=>api.api<Job>(path,undefined,{signal}).then(validate));
  /** Persist or clear the transcription resume intent before updating component state. */
  function save(value:Intent|null){
    if(value)localStorage.setItem(slot,JSON.stringify(value));else localStorage.removeItem(slot);
    setIntent(value);
  }
  /** Queue a read-only continuation using a saved version and idempotency key. */
  function resume(job:Job){
    if(intent!==null)return;
    void mutation.run(/** Save the current recovery state for the enclosing operation. */ async()=>{
      const next={version:job.version,idempotency_key:crypto.randomUUID(),readAttempts:job.read_attempts};
      // Save before the request: a lost response must leave a verifiable original intent.
      save(next);
      try{
        const {version,idempotency_key}=next;
        const result=validate(await api.api<Job>(path+'/resume-read',{version,idempotency_key}));
        if(result.version<=version||result.phase!=='read'||result.state!=='queued'||result.remote?.task_uuid!==job.remote?.task_uuid)
          throw Error('原查询提交结果待核对，请读取本地记录');
        save(null);reload();
      }catch(error){
        // Timeouts and throttling do not prove that the queued continuation was rejected.
        if(definitelyRejected(error)&&![408,429].includes(error.status)){save(null);reload();}
        throw error;
      }
    });
  }
  /** Clear a saved intent only after the job proves a later read attempt was recorded. */
  function verify(job:Job){
    if(intent&&job.version>intent.version&&Number.isSafeInteger(job.read_attempts)&&job.read_attempts>intent.readAttempts){
      void mutation.run(/** Save the current recovery state for the enclosing operation. */ async()=>{save(null);reload();});
    }else reload();
  }
  return <Read state={state} retry={reload}>{/** Render the loaded data using the current view state and controls. */ job=>{
    const time=job.retry?.not_before;
    // A continuation needs server permission, a remote identity, and an elapsed retry delay.
    const permitted=job.state==='pending'&&!!job.remote?.task_uuid&&job.allowed_actions?.resume_read===true&&job.retry?.allowed===true&&
      job.retry.kind==='read_only'&&(!time||Date.parse(time)<=Date.now())&&Number.isSafeInteger(job.read_attempts);
    return <><p>服务端转写状态 {job.state}{job.error?.code?' · '+job.error.code:''}</p>
      <p>{intent===false?'本机原查询记录无法核对。':intent?'原查询结果待核对。':'继续查询仅访问已绑定的远端对象。'}</p>
      {mutation.feedback&&<p role="alert">{mutation.feedback}</p>}
      <div className="formal-controls"><button disabled={!permitted||intent!==null||mutation.busy} onClick={/** Resume reads of the existing transcription job for this click interaction. */ ()=>resume(job)}>继续查询同一远端对象（不重传）</button>
        <button disabled={mutation.busy} onClick={/** Verify the saved transcription read intent for this click interaction. */ ()=>verify(job)}>查询本地转写状态</button></div></>;
  }}</Read>;
}
