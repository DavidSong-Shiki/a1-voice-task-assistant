/**
 * Press-and-hold recording dock used by preview and formal workbench flows.
 * Coordinates browser microphone capture or the native recorder and returns audio to callers.
 * Cancellation and stale async completions must never deliver a recording.
 */
import {useEffect,useRef,useState} from 'react';
import {Mic,Keyboard,X} from 'lucide-react';
import {Toast} from 'antd-mobile';
import * as nativeRecorder from './native-recorder';
/** Lock workspace scrolling during a hold gesture and return a restoration callback. */
function lockRecordingScroll(dock:HTMLElement) {
 // Lock the actual workspace scroller so a hold gesture does not move its cancellation target.
 const workspace=dock.closest<HTMLElement>('.workspace');
 const scroller=workspace?.querySelector<HTMLElement>('.main-scroll');
 if(!workspace||!scroller)return;
 const root=document.documentElement, page=document.scrollingElement;
 const pageTop=page?.scrollTop??0, pageLeft=page?.scrollLeft??0;
 const top=scroller.scrollTop, left=scroller.scrollLeft;
 /** Suppress cancellable touch scrolling while the recording gesture owns input. */
 const preventMove=(event:TouchEvent)=>{if(event.cancelable)event.preventDefault();};
 root.style.setProperty('--a1-recording-height',workspace.getBoundingClientRect().height+'px');
 root.classList.add('formal-recording-lock');
 document.addEventListener('touchmove',preventMove,{capture:true,passive:false});
 return /** Remove event listeners and release state owned by this mounted view. */ ()=>{
  document.removeEventListener('touchmove',preventMove,true);
  scroller.scrollTop=top;scroller.scrollLeft=left;
  if(page){page.scrollTop=pageTop;page.scrollLeft=pageLeft;}
  root.classList.remove('formal-recording-lock');
  root.style.removeProperty('--a1-recording-height');
 };
}
/** Capture a held browser or native recording and deliver only uncancelled audio. */
export function HoldRecorder({onAudio,onText,paused,formal=false,textAvailable=true,recovery,native}:{onAudio:(blob:Blob,seconds:number)=>void,onText:()=>void,paused:boolean,formal?:boolean,textAvailable?:boolean,recovery?:{label:string;onOpen:()=>void},native?:{onNative:(mediaId:string,seconds:number)=>void;available:boolean}}){
 const [active,setActive]=useState(false),[pending,setPending]=useState(false),[cancel,setCancel]=useState(false),[seconds,setSeconds]=useState(0),[level,setLevel]=useState(0);
 const dock=useRef<HTMLDivElement>(null), unlock=useRef<(()=>void)|undefined>();
 const generation=useRef(0),held=useRef(false),inside=useRef(false),cancelArea=useRef<HTMLButtonElement>(null),media=useRef<MediaRecorder|null>(null),stream=useRef<MediaStream|null>(null),context=useRef<AudioContext|null>(null),animation=useRef(0),began=useRef(0),ended=useRef(0),count=useRef(0),callback=useRef(onAudio);callback.current=onAudio;
 const nativeSession=useRef(false),nativeStarting=useRef<Promise<void>>(),nativeCallback=useRef(native?.onNative);nativeCallback.current=native?.onNative;
 /** Release recording resources and restore the gesture UI. */
 function cleanup(){unlock.current?.();unlock.current=undefined;document.documentElement.classList.remove('recording-gesture');stream.current?.getTracks().forEach(/** Stop the active media track. */ t=>t.stop());stream.current=null;context.current?.close().catch(/** Ignore the rejected promise at this explicitly best-effort boundary. */ ()=>{});context.current=null;media.current=null;cancelAnimationFrame(animation.current);clearInterval(count.current);setActive(false);setPending(false);setCancel(false);setLevel(0)}
 /** Invalidate pending capture and discard the current recording session. */
 function abort(){if(nativeSession.current){nativeRecorder.cancel();nativeSession.current=false;}held.current=false;generation.current++;if(media.current?.state==='recording'){media.current.onstop=null;media.current.stop()}cleanup()}
 useEffect(/** Synchronize browser state for HoldRecorder with the current dependencies. */ ()=>{if(paused)abort()},[paused]);
 useEffect(/** Synchronize browser state for HoldRecorder with the current dependencies. */ ()=>{/** Cancel browser recording on blur while allowing native recording to own its lifecycle. */ const blur=()=>{if(nativeSession.current)return;abort()};/** Cancel recording when the document becomes hidden. */ const hide=()=>{if(document.hidden)abort()};window.addEventListener('blur',blur);document.addEventListener('visibilitychange',hide);return/** Remove event listeners and release state owned by this mounted view. */ ()=>{abort();window.removeEventListener('blur',blur);document.removeEventListener('visibilitychange',hide)}},[]);
 /** Start browser capture after checking recovery, permissions, and current capture state. */
 async function begin(){if(recovery){recovery.onOpen();return}if(held.current||media.current||paused)return;Toast.clear();if(!window.isSecureContext){Toast.show({content:formal?'当前内网地址不支持麦克风。录音需要 HTTPS。':'当前内网地址不支持麦克风。录音需要 HTTPS；可先体验文字指令和语音样例。',duration:3500});return}if(!navigator.mediaDevices?.getUserMedia){Toast.show({content:'当前浏览器不支持录音，请使用支持麦克风的浏览器。'});return}held.current=true;if(formal&&dock.current)unlock.current=lockRecordingScroll(dock.current);document.documentElement.classList.add('recording-gesture');window.getSelection()?.removeAllRanges();inside.current=false;const token=++generation.current;setPending(true);try{const s=await navigator.mediaDevices.getUserMedia({audio:true});if(!held.current||token!==generation.current){s.getTracks().forEach(/** Stop the active media track. */ t=>t.stop());return}stream.current=s;const r=new MediaRecorder(s),chunks:BlobPart[]=[];media.current=r;r.ondataavailable=/** Keep nonempty recorded media chunks for the final audio blob. */ e=>{if(e.data.size)chunks.push(e.data)};r.onstop=/** Release resources owned by the current operation. */ ()=>{if(token!==generation.current)return;const blob=new Blob(chunks,{type:r.mimeType}),elapsed=(ended.current||Date.now())-began.current,duration=Math.max(1,Math.round(elapsed/1000));cleanup();if(elapsed<1000){Toast.show({content:'说话时间太短，请按住完整说出指令'});return;}if(!blob.size){Toast.show({content:'没有录到有效音频，请重新长按并说话后松开。',duration:3500});return;}callback.current(blob,duration);};r.onerror=/** Abort the active operation or capture. */ ()=>{if(token!==generation.current)return;abort();Toast.show({content:'录音中断，请检查麦克风后重试。'});};r.start();began.current=Date.now();ended.current=0;setSeconds(0);setActive(true);setPending(false);count.current=window.setInterval(/** Update seconds from the current value or event. */ ()=>setSeconds(Math.floor((Date.now()-began.current)/1000)),250);try{const ac=new AudioContext();context.current=ac;const analyser=ac.createAnalyser();analyser.fftSize=256;ac.createMediaStreamSource(s).connect(analyser);const values=new Uint8Array(analyser.frequencyBinCount);/** Update the microphone level and schedule the next animation frame. */ const tick=()=>{analyser.getByteFrequencyData(values);setLevel(values.reduce(/** Accumulate the next contribution to the computed total. */ (a,b)=>a+b,0)/values.length/128);animation.current=requestAnimationFrame(tick)};tick()}catch{/* Meter unavailable; recording is still real. */}}catch{if(token!==generation.current)return;held.current=false;cleanup();Toast.show({content:formal?'麦克风未获授权。可重新长按，或使用文字指令。':'麦克风未获授权。可重新长按，或使用文字与演示样例。'})}}
 /** Deliver native audio only for the current session and a sufficient duration. */
 function deliverNative(value:nativeRecorder.NativeAudio,token:number){
  // Generation checks discard late native callbacks after cancellation or a newer capture.
  if(token!==generation.current||!nativeSession.current)return;
  held.current=false;nativeSession.current=false;generation.current++;cleanup();
  if(value.duration<1){Toast.show({content:'说话时间太短，请按住完整说出指令'});return;}
  nativeCallback.current?.(value.mediaId,Math.max(1,Math.round(value.duration)));
 }
 /** Start native capture once and bind its completion to the current generation. */
 async function beginNative(){
  if(recovery){recovery.onOpen();return;}
  if(held.current||nativeSession.current||nativeStarting.current||media.current||paused)return;
  Toast.clear();held.current=true;nativeSession.current=true;inside.current=false;
  if(formal&&dock.current)unlock.current=lockRecordingScroll(dock.current);
  document.documentElement.classList.add('recording-gesture');window.getSelection()?.removeAllRanges();
  const token=++generation.current;setPending(true);
  const starting=nativeRecorder.start(/** Abort the active operation or capture. */ value=>{if(inside.current){abort();return;}deliverNative(value,token);});
  nativeStarting.current=starting;
  try{
   await starting;
   if(token!==generation.current){nativeRecorder.cancel();return;}
   began.current=Date.now();setSeconds(0);setActive(true);setPending(false);
   const reduced=window.matchMedia('(prefers-reduced-motion: reduce)').matches;
   count.current=window.setInterval(/** Run the scheduled update for beginNative. */ ()=>{const elapsed=Date.now()-began.current;setSeconds(Math.floor(elapsed/1000));setLevel(reduced?0:.15+.15*Math.sin(elapsed/1500*Math.PI*2));},100);
  }catch{
   if(token!==generation.current)return;
   abort();Toast.show({content:'钉钉录音启动失败，请重试'});
  }finally{if(nativeStarting.current===starting)nativeStarting.current=undefined;}
 }
 /** Stop or cancel native capture after its start request settles. */
 async function finishNative(cancelled:boolean){
  if(!held.current)return;
  held.current=false;
  if(cancelled){abort();Toast.show({content:'已取消，本次录音没有保存。'});return;}
  const token=generation.current;
  try{
   await nativeStarting.current;
   if(token!==generation.current||!nativeSession.current)return;
   setActive(false);setPending(true);
   deliverNative(await nativeRecorder.stop(),token);
  }catch{if(token===generation.current){abort();Toast.show({content:'钉钉录音未能保存，请重新录一次'});}}
 }
 /** Return whether the pointer lies inside the circular cancellation target. */
 function hitsCancel(x:number,y:number){
  const rect=cancelArea.current?.getBoundingClientRect();
  return !!rect&&Math.hypot(x-(rect.left+rect.width/2),y-(rect.top+rect.height/2))<=rect.width/2;
 }
 /** Finish the held capture or discard it when cancellation is selected. */
 function finish(cancelled=inside.current){
  if(nativeSession.current){void finishNative(cancelled);return;}
  if(!held.current)return;
  held.current=false;
  if(cancelled){abort();Toast.show({content:'已取消，本次录音没有保存。'});return;}
  if(media.current?.state==='recording'){ended.current=Date.now();setActive(false);setPending(true);media.current.stop();}
  else {generation.current++;cleanup();}
 }

 return <><div className="hold-dock" ref={dock}><button aria-label="文字指令" disabled={!textAvailable} onClick={onText}><Keyboard aria-hidden="true" size={22}/></button><button className={'hold-button '+(active?'is-recording':'')} aria-label={recovery?.label??"按住说话"} disabled={paused&&!recovery} onClick={/** Open the selected record through the caller. */ ()=>recovery?.onOpen()} onContextMenu={/** Suppress the browser default for this handled event. */ e=>e.preventDefault()} onPointerDown={/** Update pointer capture from the current control state. */ e=>{if(e.button!==0)return;e.preventDefault();e.currentTarget.setPointerCapture(e.pointerId);native?.available?void beginNative():void begin()}} onPointerMove={/** Update cancel from the current control state. */ e=>{if(!held.current)return;inside.current=hitsCancel(e.clientX,e.clientY);setCancel(inside.current)}} onPointerUp={/** Finish or cancel the current recording gesture. */ e=>finish(hitsCancel(e.clientX,e.clientY))} onPointerCancel={/** Abort the active operation or capture. */ ()=>{if(held.current)abort()}} onLostPointerCapture={/** Abort the active operation or capture. */ ()=>{if(held.current)abort()}} onKeyDown={/** Abort the active operation or capture. */ e=>{if(e.code==='Escape'){e.preventDefault();abort();return}if((e.code==='Space'||e.code==='Enter')&&!e.repeat){e.preventDefault();native?.available?void beginNative():void begin()}}} onKeyUp={/** Finish or cancel the current recording gesture. */ e=>{if(e.code==='Space'||e.code==='Enter'){e.preventDefault();finish()}}}><Mic aria-hidden="true" size={19}/>{recovery?recovery.label:pending?(nativeSession.current?'正在准备钉钉录音…':'正在等待麦克风权限…'):active?'松开发送 · 移入上方取消':'按住说话，安排工作'}</button><span className="dock-led"/></div>{<div aria-hidden={!(active||pending)} className={'hold-overlay '+(active||pending?'visible ':'')+(cancel?'cancel':'')}><button ref={cancelArea} type="button" aria-label="取消本次录音" onClick={abort} className="cancel-circle"><X aria-hidden="true" size={30}/><span>取消</span></button><p role="status" aria-live="polite">{cancel?'松开取消本次录音':pending?(nativeSession.current?'正在处理钉钉录音…':'正在申请麦克风权限'):'移入圆圈后松手取消，移出后松手保存'}</p><div className="live-meter" style={{transform:`scale(${1+Math.min(level,.8)})`}}><Mic aria-hidden="true" size={36}/></div><strong>{active?`${String(Math.floor(seconds/60)).padStart(2,'0')}:${String(seconds%60).padStart(2,'0')}`:nativeSession.current?'请稍候':'等待授权'}</strong><small>{nativeSession.current?'钉钉录音 · 松开后上传':formal?'真实麦克风音量 · 松开后上传':'真实麦克风音量 · 本机保存'}</small></div>}</>;
}
