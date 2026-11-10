import {useState} from 'react';
import {FormalApi,idPath,leader} from './formal-api';
import {Read,definitelyRejected,useLoad,useMutation} from './formal-data';

type Job={id:string;version:number;recording_id:string;state:string;phase:string;read_attempts:number;
  source?:{audio_sha256?:string};remote?:{task_uuid?:string};retry?:{allowed:boolean;kind?:string;not_before?:string};
  allowed_actions?:{resume_read?:boolean};error?:{code:string}};
type Intent={version:number;idempotency_key:string;readAttempts:number};

export function TranscriptionControls({api,recordingId,jobId,sha,binding}:{api:FormalApi;recordingId:string;jobId?:string;sha?:string;binding?:string}) {
  return <section className="panel formal-panel"><h2>转写恢复</h2>
    {jobId&&sha&&binding&&/^[a-f0-9]{64}$/.test(binding)?<ReadOnlyResume key={jobId} {...{api,recordingId,jobId,sha,binding}}/>:
      <><p>当前录音没有可继续查询的转写任务。</p><button disabled>重新转写</button></>}
  </section>;
}
function ReadOnlyResume({api,recordingId,jobId,sha,binding}:{api:FormalApi;recordingId:string;jobId:string;sha:string;binding:string}) {
  const [tick,setTick]=useState(0);
  const reload=()=>setTick(value=>value+1);
  const slot='a1-v2-transcription-resume:'+binding+':'+jobId;
  const [intent,setIntent]=useState<Intent|null|false>(()=>{
    try{
      const raw=localStorage.getItem(slot);
      if(!raw)return null;
      const value=JSON.parse(raw);
      return Number.isSafeInteger(value.version)&&Number.isSafeInteger(value.readAttempts)&&typeof value.idempotency_key==='string'?value:false;
    }catch{return false;}
  });
  const mutation=useMutation();
  const path=leader+'/transcription-jobs/'+idPath(jobId);
  function validate(value:Job){
    if(value?.id!==jobId||value.recording_id!==recordingId||value.source?.audio_sha256!==sha||!Number.isSafeInteger(value.version))
      throw Error('转写记录与当前录音绑定不一致');
    return value;
  }
  const state=useLoad('job'+tick,signal=>api.api<Job>(path,undefined,{signal}).then(validate));
  function save(value:Intent|null){
    if(value)localStorage.setItem(slot,JSON.stringify(value));else localStorage.removeItem(slot);
    setIntent(value);
  }
  function resume(job:Job){
    if(intent!==null)return;
    void mutation.run(async()=>{
      const next={version:job.version,idempotency_key:crypto.randomUUID(),readAttempts:job.read_attempts};
      save(next);
      try{
        const {version,idempotency_key}=next;
        const result=validate(await api.api<Job>(path+'/resume-read',{version,idempotency_key}));
        if(result.version<=version||result.phase!=='read'||result.state!=='queued'||result.remote?.task_uuid!==job.remote?.task_uuid)
          throw Error('原查询提交结果待核对，请读取本地记录');
        save(null);reload();
      }catch(error){
        if(definitelyRejected(error)&&![408,429].includes(error.status)){save(null);reload();}
        throw error;
      }
    });
  }
  function verify(job:Job){
    if(intent&&job.version>intent.version&&Number.isSafeInteger(job.read_attempts)&&job.read_attempts>intent.readAttempts){
      void mutation.run(async()=>{save(null);reload();});
    }else reload();
  }
  return <Read state={state} retry={reload}>{job=>{
    const time=job.retry?.not_before;
    const permitted=job.state==='pending'&&!!job.remote?.task_uuid&&job.allowed_actions?.resume_read===true&&job.retry?.allowed===true&&
      job.retry.kind==='read_only'&&(!time||Date.parse(time)<=Date.now())&&Number.isSafeInteger(job.read_attempts);
    return <><p>服务端转写状态 {job.state}{job.error?.code?' · '+job.error.code:''}</p>
      <p>{intent===false?'本机原查询记录无法核对。':intent?'原查询结果待核对。':'继续查询仅访问已绑定的远端对象。'}</p>
      {mutation.feedback&&<p role="alert">{mutation.feedback}</p>}
      <div className="formal-controls"><button disabled={!permitted||intent!==null||mutation.busy} onClick={()=>resume(job)}>继续查询同一远端对象（不重传）</button>
        <button disabled={mutation.busy} onClick={()=>verify(job)}>查询本地转写状态</button></div></>;
  }}</Read>;
}
