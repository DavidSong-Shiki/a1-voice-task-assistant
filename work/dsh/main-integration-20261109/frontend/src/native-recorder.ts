/**
 * Wraps the DingTalk recording SDK for the workbench hold recorder.
 * Loads signed configuration through FormalApi and returns validated media identifiers and durations.
 * Share pending preparation, reset it on failure, and discard cancellation results.
 */
import {loadSDK} from './baseline/personal-auth.js';
import type {FormalApi} from './formal-api';

type Raw = Record<string,unknown>;
export type NativeAudio = {mediaId:string;duration:number};
type SDK = {config:(value:unknown)=>void;ready:(fn:()=>void)=>void;error:(fn:(value:unknown)=>void)=>void} & Record<string,(options:Raw)=>void>;
let sdk:SDK;
let preparation:Promise<void>|undefined;
/** Return whether the user agent identifies mobile DingTalk native recording support. */
export function nativeRecordingAvailable() {
  return /DingTalk/i.test(navigator.userAgent)&&/iPhone|iPad|Android|HarmonyOS/i.test(navigator.userAgent);
}
/** Share SDK preparation and reset failed preparation so later attempts can retry. */
export function prepareNative(api:FormalApi):Promise<void> {
  // Concurrent callers share configuration; rejection permits a later preparation attempt.
  return preparation??=(/** Load the DingTalk SDK for the enclosing operation. */ async()=>{
    sdk=await loadSDK(document) as SDK;
    const config=await api.api('/api/v1/leader/native-audio/config?url='+encodeURIComponent(location.href.split('#')[0]));
    await new Promise<void>(/** Start the asynchronous operation and settle through its completion callbacks. */ (resolve,reject)=>{
      let settled=false;
      /** Settle SDK preparation only once and clear its timeout. */
      const finish=(error?:unknown)=>{if(settled)return;settled=true;clearTimeout(timer);error===undefined?resolve():reject(error);};
      const timer=setTimeout(/** Settle the current operation when the scheduled callback runs. */ ()=>finish(Error('钉钉录音准备超时')),10000);
      try{sdk.error(/** Reject readiness with the SDK error while preserving a meaningful fallback. */ error=>finish(error??Error('钉钉录音准备失败')));sdk.config(config);sdk.ready(/** Resolve readiness when the DingTalk SDK reports that configuration is ready. */ ()=>finish());}catch(error){finish(error);}
    });
  })().catch(/** Return the fallback or propagate an error that is not explicitly handled. */ error=>{preparation=undefined;throw error;});
}
/** Validate a DingTalk media identifier and a finite nonnegative duration. */
function audio(value:Raw):NativeAudio {
  const mediaId=value.mediaId??value.media_id;
  if(typeof mediaId!=='string'||!mediaId)throw Error('钉钉没有返回录音');
  const duration=Number(value.duration);
  if(!Number.isFinite(duration)||duration<0)throw Error('钉钉没有返回有效录音时长');
  return {mediaId,duration};
}
/** Start prepared native recording and forward validated automatic-end media. */
export function start(onAutoEnd:(value:NativeAudio)=>void):Promise<void> {
  return new Promise(/** Start the asynchronous operation and settle through its completion callbacks. */ (resolve,reject)=>{
    try{
      sdk.onRecordEnd({success:/** Forward validated media from automatic recording completion after a successful SDK callback. */ (value:Raw)=>{try{onAutoEnd(audio(value));}catch(error){reject(error);}},fail:reject});
      sdk.startRecord({maxDuration:60,success:/** Resolve the pending promise after a successful SDK callback. */ ()=>resolve(),fail:reject});
    }catch(error){reject(error);}
  });
}
/** Stop prepared native recording and return validated media. */
export function stop():Promise<NativeAudio> {
  return new Promise(/** Start the asynchronous operation and settle through its completion callbacks. */ (resolve,reject)=>{
    try{sdk.stopRecord({success:/** Resolve the pending promise after a successful SDK callback. */ (value:Raw)=>{try{resolve(audio(value));}catch(error){reject(error);}},fail:reject});}catch(error){reject(error);}
  });
}
/** Stop native recording best-effort and discard both success and failure results. */
export function cancel() {
  try{sdk?.stopRecord({success:/** Discard the recording result during cancellation. */ ()=>{},fail:/** Discard the failed recording result during cancellation. */ ()=>{}});}catch{/* Cancellation discards the recording. */}
}
