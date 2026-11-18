import {useEffect,useRef,useState} from 'react';
import {Mic,Keyboard,X} from 'lucide-react';
import {Toast} from 'antd-mobile';
import * as nativeRecorder from './native-recorder';
function lockRecordingScroll(dock:HTMLElement) {
 const workspace=dock.closest<HTMLElement>('.workspace');
 const scroller=workspace?.querySelector<HTMLElement>('.main-scroll');
 if(!workspace||!scroller)return;
 const root=document.documentElement, page=document.scrollingElement;
 const pageTop=page?.scrollTop??0, pageLeft=page?.scrollLeft??0;
 const top=scroller.scrollTop, left=scroller.scrollLeft;
 const preventMove=(event:TouchEvent)=>{if(event.cancelable)event.preventDefault();};
 root.style.setProperty('--a1-recording-height',workspace.getBoundingClientRect().height+'px');
 root.classList.add('formal-recording-lock');
 document.addEventListener('touchmove',preventMove,{capture:true,passive:false});
 return ()=>{
  document.removeEventListener('touchmove',preventMove,true);
  scroller.scrollTop=top;scroller.scrollLeft=left;
  if(page){page.scrollTop=pageTop;page.scrollLeft=pageLeft;}
  root.classList.remove('formal-recording-lock');
  root.style.removeProperty('--a1-recording-height');
 };
}
export function HoldRecorder({onAudio,onText,paused,formal=false,textAvailable=true,recovery,native}:{onAudio:(blob:Blob,seconds:number)=>void,onText:()=>void,paused:boolean,formal?:boolean,textAvailable?:boolean,recovery?:{label:string;onOpen:()=>void},native?:{onNative:(mediaId:string,seconds:number)=>void;available:boolean}}){
 const [active,setActive]=useState(false),[pending,setPending]=useState(false),[cancel,setCancel]=useState(false),[seconds,setSeconds]=useState(0),[level,setLevel]=useState(0);
 const dock=useRef<HTMLDivElement>(null), unlock=useRef<(()=>void)|undefined>();
 const generation=useRef(0),held=useRef(false),inside=useRef(false),cancelArea=useRef<HTMLButtonElement>(null),media=useRef<MediaRecorder|null>(null),stream=useRef<MediaStream|null>(null),context=useRef<AudioContext|null>(null),animation=useRef(0),began=useRef(0),ended=useRef(0),count=useRef(0),callback=useRef(onAudio);callback.current=onAudio;
 const nativeSession=useRef(false),nativeStarting=useRef<Promise<void>>(),nativeCallback=useRef(native?.onNative);nativeCallback.current=native?.onNative;
 function cleanup(){unlock.current?.();unlock.current=undefined;document.documentElement.classList.remove('recording-gesture');stream.current?.getTracks().forEach(t=>t.stop());stream.current=null;context.current?.close().catch(()=>{});context.current=null;media.current=null;cancelAnimationFrame(animation.current);clearInterval(count.current);setActive(false);setPending(false);setCancel(false);setLevel(0)}
 function abort(){if(nativeSession.current){nativeRecorder.cancel();nativeSession.current=false;}held.current=false;generation.current++;if(media.current?.state==='recording'){media.current.onstop=null;media.current.stop()}cleanup()}
 useEffect(()=>{if(paused)abort()},[paused]);
 useEffect(()=>{const blur=()=>{if(nativeSession.current)return;abort()};const hide=()=>{if(document.hidden)abort()};window.addEventListener('blur',blur);document.addEventListener('visibilitychange',hide);return()=>{abort();window.removeEventListener('blur',blur);document.removeEventListener('visibilitychange',hide)}},[]);
 async function begin(){if(recovery){recovery.onOpen();return}if(held.current||media.current||paused)return;Toast.clear();if(!window.isSecureContext){Toast.show({content:formal?'当前内网地址不支持麦克风。录音需要 HTTPS。':'当前内网地址不支持麦克风。录音需要 HTTPS；可先体验文字指令和语音样例。',duration:3500});return}if(!navigator.mediaDevices?.getUserMedia){Toast.show({content:'当前浏览器不支持录音，请使用支持麦克风的浏览器。'});return}held.current=true;if(formal&&dock.current)unlock.current=lockRecordingScroll(dock.current);document.documentElement.classList.add('recording-gesture');window.getSelection()?.removeAllRanges();inside.current=false;const token=++generation.current;setPending(true);try{const s=await navigator.mediaDevices.getUserMedia({audio:true});if(!held.current||token!==generation.current){s.getTracks().forEach(t=>t.stop());return}stream.current=s;const r=new MediaRecorder(s),chunks:BlobPart[]=[];media.current=r;r.ondataavailable=e=>{if(e.data.size)chunks.push(e.data)};r.onstop=()=>{if(token!==generation.current)return;const blob=new Blob(chunks,{type:r.mimeType}),elapsed=(ended.current||Date.now())-began.current,duration=Math.max(1,Math.round(elapsed/1000));cleanup();if(elapsed<1000){Toast.show({content:'说话时间太短，请按住完整说出指令'});return;}if(!blob.size){Toast.show({content:'没有录到有效音频，请重新长按并说话后松开。',duration:3500});return;}callback.current(blob,duration);};r.onerror=()=>{if(token!==generation.current)return;abort();Toast.show({content:'录音中断，请检查麦克风后重试。'});};r.start();began.current=Date.now();ended.current=0;setSeconds(0);setActive(true);setPending(false);count.current=window.setInterval(()=>setSeconds(Math.floor((Date.now()-began.current)/1000)),250);try{const ac=new AudioContext();context.current=ac;const analyser=ac.createAnalyser();analyser.fftSize=256;ac.createMediaStreamSource(s).connect(analyser);const values=new Uint8Array(analyser.frequencyBinCount);const tick=()=>{analyser.getByteFrequencyData(values);setLevel(values.reduce((a,b)=>a+b,0)/values.length/128);animation.current=requestAnimationFrame(tick)};tick()}catch{/* Meter unavailable; recording is still real. */}}catch{if(token!==generation.current)return;held.current=false;cleanup();Toast.show({content:formal?'麦克风未获授权。可重新长按，或使用文字指令。':'麦克风未获授权。可重新长按，或使用文字与演示样例。'})}}
 function deliverNative(value:nativeRecorder.NativeAudio,token:number){
  if(token!==generation.current||!nativeSession.current)return;
  held.current=false;nativeSession.current=false;generation.current++;cleanup();
  if(value.duration<1){Toast.show({content:'说话时间太短，请按住完整说出指令'});return;}
  nativeCallback.current?.(value.mediaId,Math.max(1,Math.round(value.duration)));
 }
 async function beginNative(){
  if(recovery){recovery.onOpen();return;}
  if(held.current||nativeSession.current||nativeStarting.current||media.current||paused)return;
  Toast.clear();held.current=true;nativeSession.current=true;inside.current=false;
  if(formal&&dock.current)unlock.current=lockRecordingScroll(dock.current);
  document.documentElement.classList.add('recording-gesture');window.getSelection()?.removeAllRanges();
  const token=++generation.current;setPending(true);
  const starting=nativeRecorder.start(value=>{if(inside.current){abort();return;}deliverNative(value,token);});
  nativeStarting.current=starting;
  try{
   await starting;
   if(token!==generation.current){nativeRecorder.cancel();return;}
   began.current=Date.now();setSeconds(0);setActive(true);setPending(false);
   const reduced=window.matchMedia('(prefers-reduced-motion: reduce)').matches;
   count.current=window.setInterval(()=>{const elapsed=Date.now()-began.current;setSeconds(Math.floor(elapsed/1000));setLevel(reduced?0:.15+.15*Math.sin(elapsed/1500*Math.PI*2));},100);
  }catch{
   if(token!==generation.current)return;
   abort();Toast.show({content:'钉钉录音启动失败，请重试'});
  }finally{if(nativeStarting.current===starting)nativeStarting.current=undefined;}
 }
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
 function hitsCancel(x:number,y:number){
  const rect=cancelArea.current?.getBoundingClientRect();
  return !!rect&&Math.hypot(x-(rect.left+rect.width/2),y-(rect.top+rect.height/2))<=rect.width/2;
 }
 function finish(cancelled=inside.current){
  if(nativeSession.current){void finishNative(cancelled);return;}
  if(!held.current)return;
  held.current=false;
  if(cancelled){abort();Toast.show({content:'已取消，本次录音没有保存。'});return;}
  if(media.current?.state==='recording'){ended.current=Date.now();setActive(false);setPending(true);media.current.stop();}
  else {generation.current++;cleanup();}
 }

 return <><div className="hold-dock" ref={dock}><button aria-label="文字指令" disabled={!textAvailable} onClick={onText}><Keyboard aria-hidden="true" size={22}/></button><button className={'hold-button '+(active?'is-recording':'')} aria-label={recovery?.label??"按住说话"} disabled={paused&&!recovery} onClick={()=>recovery?.onOpen()} onContextMenu={e=>e.preventDefault()} onPointerDown={e=>{if(e.button!==0)return;e.preventDefault();e.currentTarget.setPointerCapture(e.pointerId);native?.available?void beginNative():void begin()}} onPointerMove={e=>{if(!held.current)return;inside.current=hitsCancel(e.clientX,e.clientY);setCancel(inside.current)}} onPointerUp={e=>finish(hitsCancel(e.clientX,e.clientY))} onPointerCancel={()=>{if(held.current)abort()}} onLostPointerCapture={()=>{if(held.current)abort()}} onKeyDown={e=>{if(e.code==='Escape'){e.preventDefault();abort();return}if((e.code==='Space'||e.code==='Enter')&&!e.repeat){e.preventDefault();native?.available?void beginNative():void begin()}}} onKeyUp={e=>{if(e.code==='Space'||e.code==='Enter'){e.preventDefault();finish()}}}><Mic aria-hidden="true" size={19}/>{recovery?recovery.label:pending?(nativeSession.current?'正在准备钉钉录音…':'正在等待麦克风权限…'):active?'松开发送 · 移入上方取消':'按住说话，安排工作'}</button><span className="dock-led"/></div>{<div aria-hidden={!(active||pending)} className={'hold-overlay '+(active||pending?'visible ':'')+(cancel?'cancel':'')}><button ref={cancelArea} type="button" aria-label="取消本次录音" onClick={abort} className="cancel-circle"><X aria-hidden="true" size={30}/><span>取消</span></button><p role="status" aria-live="polite">{cancel?'松开取消本次录音':pending?(nativeSession.current?'正在处理钉钉录音…':'正在申请麦克风权限'):'移入圆圈后松手取消，移出后松手保存'}</p><div className="live-meter" style={{transform:`scale(${1+Math.min(level,.8)})`}}><Mic aria-hidden="true" size={36}/></div><strong>{active?`${String(Math.floor(seconds/60)).padStart(2,'0')}:${String(seconds%60).padStart(2,'0')}`:nativeSession.current?'请稍候':'等待授权'}</strong><small>{nativeSession.current?'钉钉录音 · 松开后上传':formal?'真实麦克风音量 · 松开后上传':'真实麦克风音量 · 本机保存'}</small></div>}</>;
}
