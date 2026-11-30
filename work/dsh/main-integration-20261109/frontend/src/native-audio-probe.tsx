/**
 * Provides the workbench diagnostic panel for DingTalk native recording callbacks.
 * Uses administrative native-audio endpoints for authorization and download probing.
 * Keep diagnostic logs in panel state; this flow does not dispatch tasks.
 */
import {useEffect,useRef,useState} from 'react';
import type {FormalApi} from './formal-api';
import {loadSDK} from './baseline/personal-auth.js';
import './native-audio-probe.css';

type Raw = Record<string,unknown>;
type SDK = {config:(value:unknown)=>void;ready:(fn:()=>void)=>void;error:(fn:(value:unknown)=>void)=>void} & Record<string,(value:Raw)=>void>;
const root='/api/v1/admin/native-audio';
/** Render DingTalk recording diagnostics and download checks with callback logs. */
export default function NativeAudioProbe({api}:{api:FormalApi}) {
  const inDingTalk=/DingTalk/i.test(navigator.userAgent);
  const sdk=useRef<SDK>();
  const recordingRef=useRef(false),recordingTimer=useRef<ReturnType<typeof setTimeout>>();
  const [ready,setReady]=useState(false),[busy,setBusy]=useState(false),[recording,setRecording]=useState(false);
  const [media,setMedia]=useState<{mediaId:string;duration:unknown}>(),[logs,setLogs]=useState<string[]>([]);
  const logArea=useRef<HTMLTextAreaElement>(null);
  /** Align recording state and its ref, clearing the timer when stopped. */
  function updateRecording(value:boolean) {
    recordingRef.current=value;
    setRecording(value);
    if(!value){clearTimeout(recordingTimer.current);recordingTimer.current=undefined;}
  }
  useEffect(/** Manage this component effect and its lifecycle cleanup. */ ()=>/** Clear the outstanding timer during lifecycle cleanup. */ ()=>{
    clearTimeout(recordingTimer.current);
    if(recordingRef.current){recordingRef.current=false;try{sdk.current?.stopRecord({});}catch{}}
  },[]);
  /** Append a timestamped and length-bounded callback value to panel logs. */
  function log(step:string,ok:boolean,value:unknown) {
    let raw:string;try{raw=JSON.stringify(value)??'undefined';}catch{raw=String(value);}
    setLogs(/** Compute the next logs state from the previous value. */ lines=>[...lines,`${new Date().toLocaleTimeString()} ${step} ${ok?'成功':'失败'} ${raw.slice(0,2000)}`]);
  }
  /** Log an SDK result and retain a returned media identifier and duration. */
  function callback(step:string,value:unknown) {
    log(step,true,value);
    if(value&&typeof value==='object') {
      const raw=value as Raw,id=raw.mediaId??raw.media_id;
      if(typeof id==='string'&&id)setMedia({mediaId:id,duration:raw.duration??raw.recordDuration??raw.record_duration});
    }
  }
  /** Configure the diagnostic SDK with a ten-second readiness timeout. */
  async function authorize() {
    setBusy(true);setReady(false);
    try {
      sdk.current=await loadSDK(document) as SDK;
      const config=await api.api<Raw>(root+'/jsapi-config?url='+encodeURIComponent(location.href.split('#')[0]));
      await new Promise<void>(/** Start the asynchronous operation and settle through its completion callbacks. */ (resolve,reject)=>{
        let settled=false;
        /** Settle SDK readiness only once and clear its timeout. */
        const finish=(error?:unknown)=>{if(settled)return;settled=true;clearTimeout(timer);error===undefined?resolve():reject(error);};
        const timer=setTimeout(/** Settle the current operation when the scheduled callback runs. */ ()=>finish({error:'dd.ready timeout (10s)'}),10000);
        try{sdk.current!.error(/** Reject readiness with the SDK error while preserving a meaningful fallback. */ value=>finish(value??{error:'dd.error'}));sdk.current!.config(config);sdk.current!.ready(/** Resolve readiness when the DingTalk SDK reports that configuration is ready. */ ()=>finish());}catch(error){finish(error);}
      });
      setReady(true);log('鉴权',true,{ready:true});
    }catch(error){log('鉴权',false,error instanceof Error?{message:error.message,...('code' in error?{code:error.code}:{})}:error);}
    finally{setBusy(false);}
  }
  /** Call a named diagnostic SDK operation and log its success or failure. */
  function invoke(name:string,options:Raw={}) {
    try{sdk.current![name]({...options,success:/** Record the SDK callback after a successful SDK callback. */ (value:unknown)=>{callback(name,value);if(name==='stopRecord')updateRecording(false);},fail:/** Record the diagnostic result after an SDK failure. */ (value:unknown)=>{if(name==='stopRecord')updateRecording(false);log(name,false,value);}});}
    catch(error){if(name==='stopRecord')updateRecording(false);log(name,false,error instanceof Error?{message:error.message}:error);}
  }
  /** Start a sixty-second diagnostic recording with end callbacks and a timeout reset. */
  function start() {
    setMedia(undefined);
    try {
      sdk.current!.onRecordEnd({success:/** Record the SDK callback after a successful SDK callback. */ (value:unknown)=>{updateRecording(false);callback('onRecordEnd',value);},fail:/** Record the diagnostic result after an SDK failure. */ (value:unknown)=>log('onRecordEnd',false,value)});
      updateRecording(true);
      sdk.current!.startRecord({maxDuration:60,success:/** Record the SDK callback after a successful SDK callback. */ (value:unknown)=>{updateRecording(true);callback('startRecord',value);},fail:/** Record the diagnostic result after an SDK failure. */ (value:unknown)=>{updateRecording(false);log('startRecord',false,value);}});
      clearTimeout(recordingTimer.current);
      // Allow five seconds beyond the SDK limit to recover UI state if its end callback is lost.
      recordingTimer.current=setTimeout(/** Record the diagnostic result when the scheduled callback runs. */ ()=>{if(recordingRef.current){updateRecording(false);log('录音状态超时复位',false,{});}},65000);
      log('startRecord 调用',true,{maxDuration:60});
    }catch(error){updateRecording(false);log('startRecord',false,error instanceof Error?{message:error.message}:error);}
  }
  /** Probe backend download of retained DingTalk media and log the response. */
  async function download() {
    setBusy(true);
    try{const value=await api.api<Raw>(root+'/probe-download',{media_id:media!.mediaId});log('后端下载',!value.error&&Number(value.http_status)>=200&&Number(value.http_status)<300&&!value.json_error,value);}
    catch(error){log('后端下载',false,error instanceof Error?{message:error.message}:error);}finally{setBusy(false);}
  }
  /** Copy panel logs or select the log field for manual copying. */
  async function copy() {
    try{await navigator.clipboard.writeText(logs.join('\n'));log('复制日志',true,{});}
    catch{logArea.current?.focus();logArea.current?.select();}
  }
  return <section className="native-audio-probe panel formal-panel" aria-labelledby="native-audio-title">
    <h2 id="native-audio-title">原生录音试验</h2>
    <p>只用于测试钉钉原生录音，不会建任务。</p>
    <p>不会发消息、保存音频或写入数据库。录音会由钉钉上传到其服务端。日志仅留在当前面板。</p>
    {!inDingTalk&&<p role="status">请在手机钉钉里打开</p>}
    <div className="native-audio-actions">
      <button className="formal-primary" disabled={!inDingTalk||busy||recording} onClick={/** Authorize the recording SDK for this click interaction. */ ()=>void authorize()}>1 鉴权{busy?'…':''}</button>
      <button className="audio-action" disabled={!inDingTalk||!ready||busy||recording} onClick={start}>2 开始录音</button>
      <button className="audio-action" disabled={!inDingTalk||!ready||busy||!recording} onClick={/** Apply the click interaction to the current view. */ ()=>invoke('stopRecord')}>3 停止录音</button>
      <button className="audio-action" disabled={!inDingTalk||!ready||busy||!media} onClick={/** Apply the click interaction to the current view. */ ()=>invoke('translateVoice',{mediaId:media!.mediaId,duration:media!.duration})}>4 钉钉转文字</button>
      <button className="audio-action" disabled={!inDingTalk||busy||!media} onClick={/** Probe the retained media download for this click interaction. */ ()=>void download()}>5 后端下载</button>
    </div>
    <p aria-live="polite">{recording?'录音中（最多 60 秒）':ready?'鉴权已就绪':'尚未鉴权'}{media?` · mediaId: ${media.mediaId} · duration: ${String(media.duration??'未知')}`:''}</p>
    <label htmlFor="native-audio-log">试验日志</label>
    <textarea id="native-audio-log" ref={logArea} readOnly value={logs.join('\n')} placeholder="每一步的原始回调将显示在这里…" spellCheck={false}/>
    <button className="audio-action" onClick={/** Copy diagnostic logs for this click interaction. */ ()=>void copy()} disabled={!logs.length}>复制日志</button>
  </section>;
}
