import {loadSDK} from './baseline/personal-auth.js';
import type {FormalApi} from './formal-api';

type Raw = Record<string,unknown>;
export type NativeAudio = {mediaId:string;duration:number};
type SDK = {config:(value:unknown)=>void;ready:(fn:()=>void)=>void;error:(fn:(value:unknown)=>void)=>void} & Record<string,(options:Raw)=>void>;
let sdk:SDK;
let preparation:Promise<void>|undefined;
export function nativeRecordingAvailable() {
  return /DingTalk/i.test(navigator.userAgent)&&/iPhone|iPad|Android|HarmonyOS/i.test(navigator.userAgent);
}
export function prepareNative(api:FormalApi):Promise<void> {
  return preparation??=(async()=>{
    sdk=await loadSDK(document) as SDK;
    const config=await api.api('/api/v1/leader/native-audio/config?url='+encodeURIComponent(location.href.split('#')[0]));
    await new Promise<void>((resolve,reject)=>{
      let settled=false;
      const finish=(error?:unknown)=>{if(settled)return;settled=true;clearTimeout(timer);error===undefined?resolve():reject(error);};
      const timer=setTimeout(()=>finish(Error('钉钉录音准备超时')),10000);
      try{sdk.error(error=>finish(error??Error('钉钉录音准备失败')));sdk.config(config);sdk.ready(()=>finish());}catch(error){finish(error);}
    });
  })().catch(error=>{preparation=undefined;throw error;});
}
function audio(value:Raw):NativeAudio {
  const mediaId=value.mediaId??value.media_id;
  if(typeof mediaId!=='string'||!mediaId)throw Error('钉钉没有返回录音');
  const duration=Number(value.duration);
  if(!Number.isFinite(duration)||duration<0)throw Error('钉钉没有返回有效录音时长');
  return {mediaId,duration};
}
export function start(onAutoEnd:(value:NativeAudio)=>void):Promise<void> {
  return new Promise((resolve,reject)=>{
    try{
      sdk.onRecordEnd({success:(value:Raw)=>{try{onAutoEnd(audio(value));}catch(error){reject(error);}},fail:reject});
      sdk.startRecord({maxDuration:60,success:()=>resolve(),fail:reject});
    }catch(error){reject(error);}
  });
}
export function stop():Promise<NativeAudio> {
  return new Promise((resolve,reject)=>{
    try{sdk.stopRecord({success:(value:Raw)=>{try{resolve(audio(value));}catch(error){reject(error);}},fail:reject});}catch(error){reject(error);}
  });
}
export function cancel() {
  try{sdk?.stopRecord({success:()=>{},fail:()=>{}});}catch{/* Cancellation discards the recording. */}
}
