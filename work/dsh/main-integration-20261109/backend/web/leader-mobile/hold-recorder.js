import {mountRecorder} from './recorder.js?v=capture-diagnostics-20261105';
// Phone UI hint only, never an authorization or trusted device identity.
export const mobileCaptureEnvironment=(userAgent=globalThis.navigator?.userAgent||'')=>/Android|iPhone|iPod/i.test(userAgent)&&!/Windows|Macintosh/i.test(userAgent);
let pendingMicrophoneRequest=null;
// Opt-in, in-memory metadata only. The display keeps just the latest attempt.
function captureDiagnosticView(container,root,isBusy){
 const doc=container.ownerDocument||document;
 let enabled=new URLSearchParams(globalThis.location?.search||'').get('capture_diagnostics')==='1';
 const header=doc.createElement('div'), entry=doc.createElement('button');
 header.className='hold-diagnostic-header';
 entry.type='button';entry.className='secondary hold-diagnostic-entry';
 entry.textContent='本地录音诊断';entry.setAttribute('aria-haspopup','dialog');
 const message=root.querySelector('p');
 header.append(message,entry);root.prepend(header);
 const dialog=doc.createElement('dialog'), title=doc.createElement('h2'), controls=doc.createElement('div');
 const output=doc.createElement('textarea'), copy=doc.createElement('button'), status=doc.createElement('p');
 const toggle=doc.createElement('button'),close=doc.createElement('button');
 dialog.className='hold-diagnostic-dialog';dialog.setAttribute('aria-label','本地录音诊断');
 title.textContent='本地录音诊断';
 output.readOnly=true;output.rows=8;output.setAttribute('aria-label','本地录音诊断摘要');
 output.placeholder='当前还没有可查看的摘要';
 copy.type=toggle.type=close.type='button';
 copy.textContent='复制摘要';copy.disabled=true;
 close.className='secondary';close.textContent='关闭';
 status.setAttribute('role','status');
 controls.className='hold-diagnostic-actions';controls.append(toggle,copy,close);
 dialog.append(title,status,output,controls);container.append(dialog);
 const showState=()=>{
  toggle.textContent=enabled?'关闭诊断':'开启诊断';
  entry.setAttribute('aria-label','本地录音诊断，'+(enabled?'已开启':'未开启'));
  status.textContent=enabled?'已开启。仅在本页保留最近一次摘要。':'未开启。开启后仅记录本机诊断摘要。';
 };
 entry.onclick=()=>{if(!isBusy()&&!dialog.open){showState();dialog.showModal();}};
 close.onclick=()=>dialog.close();
 toggle.onclick=()=>{
  enabled=!enabled;
  if(!enabled){latest=null;preflight=null;preflightStarted=null;output.value='';copy.disabled=true;}
  showState();
 };
 showState();
 let latest=null,started=0,lastSample=-Infinity,preflight=null,preflightStarted=null;
 copy.onclick=async()=>{
  try{await navigator.clipboard.writeText(output.value);status.textContent='已复制本地摘要。';}
  catch{output.focus();output.select();status.textContent='已选中摘要，可手动复制。';}
 };
 function report(event,data={}){
  if(!latest)return;
  if(event==='chunk'){
   latest.chunks={count:data.count,bytes:data.bytes};
   return;
  }
  if(latest.events.length<64)latest.events.push({event,ms:Math.round(performance.now()-started),...data});
 }
 return {
  isEnabled:()=>enabled,
  setBusy(value){entry.disabled=value;},
  preflight(state){
   if(!enabled)return;
   const now=performance.now();
   if(state==='requested')preflightStarted=now;
   preflight={state,settle_ms:state==='requested'||preflightStarted===null?null:Math.round(now-preflightStarted)};
  },
  begin(trigger){
   if(!enabled)return;
   started=performance.now();lastSample=-Infinity;copy.disabled=true;output.value='';
   status.textContent='';
   latest={preflight,preflight_to_capture_ms:preflightStarted===null?null:Math.round(started-preflightStarted),events:[],chunks:{count:0,bytes:0},meter:{status:'unknown',context_state:'unknown',windows:0}};
   report('capture_requested',{trigger});
  },
  report,
  sample(contextState,samples){
   if(!latest)return;
   latest.meter.context_state=contextState||'unknown';
   if(contextState!=='running'||!samples?.length)return;
   const now=performance.now();
   if(now-lastSample<100)return;
   lastSample=now;
   let sum=0,peak=0;
   for(const value of samples){const normalized=(value-128)/128;sum+=normalized*normalized;peak=Math.max(peak,Math.abs(normalized));}
   const meter=latest.meter;
   meter.status='observed';meter.windows++;
   meter.peak=Math.max(meter.peak||0,peak);
   meter.max_window_rms=Math.max(meter.max_window_rms||0,Math.sqrt(sum/samples.length));
  },
  finish(){
   if(!latest)return;
   output.value=JSON.stringify(latest,null,2);copy.disabled=false;
  },
  destroy(){dialog.remove();latest=null;preflight=null;}
 };
}
export function mountHoldRecorder(container,options={}){
 const root=document.createElement('section');root.className='hold-bar';root.innerHTML='<p role="status" aria-live="polite">按住录音，松开结束。</p><button type="button" class="secondary hold-preflight" hidden>启用麦克风</button><div class="hold-meter" aria-label="实时麦克风音量"><span></span><span></span><span></span><span></span><span></span><span></span><span></span><span></span></div><span class="hold-time">00:00</span><button type="button" class="hold-main">按住录音</button><button type="button" class="secondary hold-cancel" hidden>取消本次保存</button><small class="hold-key-hint">键盘：按住空格键，Esc 取消</small><div class="hold-cancel-zone" role="status" aria-live="polite" hidden><span class="hold-cancel-label">移入后松开取消</span><span class="hold-cancel-hint" hidden>松开取消本次录音</span></div><div class="hold-engine" hidden></div>';container.append(root);
 const cancelZone=root.querySelector('.hold-cancel-zone');
 const cancelLabel=cancelZone.querySelector('.hold-cancel-label');
 const cancelHint=cancelZone.querySelector('.hold-cancel-hint');let cancelFeedbackTimer=null;
 const main=root.querySelector('.hold-main'),preflightButton=root.querySelector('.hold-preflight'),cancel=root.querySelector('.hold-cancel'),status=root.querySelector('p'),time=root.querySelector('.hold-time'),bars=[...root.querySelectorAll('.hold-meter span')];
 let alive=true,held=false,busy=false,releaseOK=false,aborted=false,started=0,pointer=null,key=null,context=null,frame=null,preflightPending=false,preflightReady=false,preflightToken=0,preflightWaitTimer=null;
 let blockedReason='';
 const preflightMode=options.preflightMode||'off';
 const diagnostics=captureDiagnosticView(container,root,()=>busy||held);
 function stopMeter(){root.classList.remove('is-recording');if(frame)cancelAnimationFrame(frame);frame=null;if(context){context.close().catch(()=>{});context=null;}bars.forEach(b=>b.style.height='2px');}
 function meter(stream){
  started=performance.now();cancelZone.hidden=false;root.classList.add('is-recording');let analyser=null,samples=null;const Audio=globalThis.AudioContext||globalThis.webkitAudioContext;
  try{if(Audio){context=new Audio();analyser=context.createAnalyser();analyser.fftSize=256;context.createMediaStreamSource(stream).connect(analyser);samples=new Uint8Array(analyser.fftSize);context.resume().catch(()=>{});}else status.textContent='正在录音；本设备无法显示音量。';}catch{stopMeter();root.classList.add('is-recording');status.textContent='正在录音；音量显示不可用。';}
  const tick=()=>{if(!alive||!held)return;if(analyser){analyser.getByteTimeDomainData(samples);diagnostics?.sample(context?.state,samples);const rms=Math.sqrt(samples.reduce((sum,v)=>sum+((v-128)/128)**2,0)/samples.length);bars.forEach((bar,i)=>{const sample=Math.abs((samples[i*24]-128)/128);bar.style.height=Math.max(2,Math.min(28,(rms+sample)*90))+'px';});}const sec=Math.floor((performance.now()-started)/1000);time.textContent=String(Math.floor(sec/60)).padStart(2,'0')+':'+String(sec%60).padStart(2,'0');frame=requestAnimationFrame(tick);};tick();
 }

 const recorder=mountRecorder(root.querySelector('.hold-engine'),{...options,deferCaptureDraft:true,onStatus:text=>{if(alive)status.textContent=text;},onError:error=>{aborted=true;releaseOK=false;if(alive)status.textContent=error.message;options.onError?.(error);}});
 function preflightView(message,showButton=false,buttonLabel='启用麦克风'){if(!alive)return;status.textContent=blockedReason||message;preflightButton.hidden=!showButton;preflightButton.textContent=buttonLabel;main.disabled=!!blockedReason||!preflightReady||preflightMode!=='real';}
 function releasePreflightStream(stream){let ok=true;try{const tracks=stream?.getTracks?.()||[];if(!tracks.length)ok=false;for(const track of tracks){try{track.stop();}catch{ok=false;}}}catch{ok=false;}return ok;}
 function startPreflight(){
  if(!alive||preflightPending||preflightReady||preflightMode==='off'||preflightMode==='unavailable')return;
  if(document.hidden){preflightView('页面在后台；返回后点击启用麦克风。',true);return;}
  if(preflightMode==='real'&&!globalThis.isSecureContext){preflightView('当前页面不是安全页面；请使用 HTTPS 或 localhost 后重新检查，也可上传已有音频。',true,'重新检查麦克风');return;}
  if(preflightMode==='real'&&!navigator.mediaDevices?.getUserMedia){preflightView('当前环境未提供麦克风接口；请检查浏览器或微应用环境，也可上传已有音频。',true,'重新检查麦克风');return;}
  if(preflightMode==='real'&&!globalThis.MediaRecorder){preflightView('当前浏览器不支持录音；可重新检查环境，或上传已有音频。',true,'重新检查麦克风');return;}
  if(pendingMicrophoneRequest){
   preflightView('上一麦克风权限请求仍在等待；请处理系统提示。');
   const prior=pendingMicrophoneRequest;
   prior.then(()=>{if(alive&&!preflightReady&&!document.hidden)preflightView('上一请求已结束；点击启用麦克风重试。',true);},()=>{if(alive&&!preflightReady&&!document.hidden)preflightView('上一请求已结束；点击启用麦克风重试。',true);});
   return;
  }
  diagnostics?.preflight('requested');
  preflightPending=true;const token=++preflightToken;preflightView('正在准备麦克风，请在系统提示中选择…');
  preflightWaitTimer=setTimeout(()=>{if(alive&&preflightPending&&token===preflightToken)preflightView('仍在等待麦克风权限回应；请处理系统提示。');},8000);
  let request;
  try{request=options.preflightRequest?options.preflightRequest():navigator.mediaDevices.getUserMedia({audio:true});}
  catch(error){request=Promise.reject(error);}
  const pending=Promise.resolve(request);pendingMicrophoneRequest=pending;
  pending.then(stream=>{
   const stopped=releasePreflightStream(stream);
   diagnostics?.preflight(stopped?'released':'release_failed');
   if(!alive||token!==preflightToken||document.hidden)return;
   if(!stopped){preflightView('麦克风音轨未能安全释放；请检查设备后重试。',true);return;}
   preflightReady=true;
   preflightView(preflightMode==='synthetic'?'合成预准备已完成；真实录音未启用。':'麦克风已就绪；按住录音，松开结束。');
  },error=>{
   diagnostics?.preflight('request_failed');
   if(!alive||token!==preflightToken||document.hidden)return;
   const denied=error?.name==='NotAllowedError'||error?.name==='SecurityError';
   preflightView(denied?'麦克风暂未获允许；请检查系统或站点权限，再点击启用麦克风。':'麦克风暂不可用；请检查设备后点击重试，或上传已有音频。',true);
  }).finally(()=>{
   clearTimeout(preflightWaitTimer);preflightWaitTimer=null;preflightPending=false;if(pendingMicrophoneRequest===pending)pendingMicrophoneRequest=null;
   if(alive&&!preflightReady&&token!==preflightToken&&!document.hidden&&preflightMode!=='unavailable')preflightView('麦克风准备已中断；点击启用麦克风重试。',true);
  });
 }
 if(preflightMode==='real'||preflightMode==='synthetic'){main.disabled=true;preflightView('正在准备麦克风…');startPreflight();}
 else if(preflightMode==='unavailable'){main.disabled=true;preflightView('合成演练未启用真实麦克风；不会请求权限。');}
 else status.textContent='按住录音，松开结束。';
 preflightButton.onclick=()=>startPreflight();
 async function begin(trigger){if(!alive||busy||blockedReason||main.disabled||!preflightReady&&preflightMode!=='off')return;diagnostics?.begin(trigger);held=true;busy=true;diagnostics?.setBusy(true);releaseOK=false;aborted=false;started=0;clearTimeout(cancelFeedbackTimer);cancelZone.hidden=true;cancelZone.classList.remove('is-cancelled');cancelLabel.textContent='移入后松开取消';setPendingCancel(false);time.textContent='00:00';cancel.hidden=false;main.setAttribute('aria-pressed','true');main.textContent='松开结束录音';
 await recorder.startCapture({shouldStart:()=>alive&&held,onStream:meter,onDiagnostic:diagnostics?.isEnabled()?diagnostics.report:undefined,onComplete:async(draft,{saved,cancelled})=>{stopMeter();if(!alive)return;held=false;cancel.hidden=true;main.setAttribute('aria-pressed','false');try{if(cancelled){status.textContent='已取消本次录音，未保存、未上传。';}else if(releaseOK&&draft?.durationMs>=250){if(options.localOnly){if(saved)options.onLocalSaved?.(draft);status.textContent=saved?'录音已保存到本机，待核对；尚未保存到服务器。':'本机保存失败，请勿关闭页面。';}else{status.textContent='正在保存到本人服务…';const ok=await recorder.deliver();if(ok&&alive)status.textContent='录音已保存；请查看处理状态。';}}else status.textContent=saved?'录音已中断或取消，片段仅留本机草稿，未发送。':'录音已中断，本机保存失败，请勿关闭页面。';}finally{diagnostics?.report('capture_result',{saved:!!saved,cancelled:!!cancelled});diagnostics?.finish();busy=false;diagnostics?.setBusy(false);cancel.hidden=true;main.textContent='按住录音';if(!cancelled)cancelZone.hidden=true;}}});
 if(!started){diagnostics?.report('capture_did_not_start');diagnostics?.finish();held=false;busy=false;diagnostics?.setBusy(false);cancel.hidden=true;main.setAttribute('aria-pressed','false');main.textContent='按住录音';}
 }
 function finish(normal,reason=normal?'release':'cancel'){if(!held)return;diagnostics?.report('stop_requested',{reason});held=false;setPendingCancel(false);if(!normal)aborted=true;releaseOK=normal&&!aborted&&started>0&&performance.now()-started>=250;main.setAttribute('aria-pressed','false');stopMeter();if(normal){cancelZone.hidden=true;recorder.stopCapture();}else{cancelZone.hidden=false;cancelZone.classList.add('is-cancelled');cancelLabel.textContent='已取消';status.textContent='已取消本次录音，未保存、未上传。';recorder.abortCapture();cancelFeedbackTimer=setTimeout(()=>{if(alive&&!held)cancelZone.hidden=true;},1200);}if(!started&&normal)status.textContent='已松开，等待权限请求结束；不会开始录音。';}
 main.addEventListener('pointerdown',e=>{if(e.button!==0||busy)return;e.preventDefault();pointer=e.pointerId;main.setPointerCapture?.(pointer);begin('pointer');});
 function isInCancelCircle(event){
  if(!started||cancelZone.hidden)return false;
  const box=cancelZone.getBoundingClientRect();
  const radius=Math.min(box.width,box.height)/2;
  return radius>0&&Math.hypot(event.clientX-(box.left+box.width/2),event.clientY-(box.top+box.height/2))<=radius;
 }
 function setPendingCancel(pending){
  if(pending)cancelZone.classList.add('is-pending-cancel');
  else cancelZone.classList.remove('is-pending-cancel');
  cancelHint.hidden=!pending;
 }
 main.addEventListener('pointermove',e=>{
  if(!held||e.pointerId!==pointer)return;
  e.preventDefault();
  setPendingCancel(isInCancelCircle(e));
 });
 main.addEventListener('pointerup',e=>{
  if(e.pointerId!==pointer)return;
  const cancelled=isInCancelCircle(e);
  pointer=null;
  finish(!cancelled,cancelled?'circle_release':'pointer_release');
 });
 main.addEventListener('pointercancel',()=>{pointer=null;finish(false,'pointercancel');});main.addEventListener('lostpointercapture',()=>{if(pointer!==null){pointer=null;finish(false,'lostpointercapture');}});
 main.addEventListener('keydown',e=>{if(e.key==='Escape'){e.preventDefault();finish(false);return;}if([' ','Enter'].includes(e.key)){e.preventDefault();if(!e.repeat&&!busy){key=e.key;begin('keyboard');}}});main.addEventListener('keyup',e=>{if(e.key===key){e.preventDefault();key=null;finish(true);}});
 // Cancel native selection/callout only inside the hold gesture surfaces.
 const suppressNativeSelection=e=>e.preventDefault();
 for(const surface of [main,cancel,cancelZone])for(const event of ['contextmenu','selectstart'])surface.addEventListener(event,suppressNativeSelection);
 cancel.onclick=()=>finish(false,'explicit_cancel');
 const interrupt=event=>finish(false,event?.type||'visibility'),visibility=()=>{if(document.hidden){interrupt();if(preflightPending){preflightToken++;preflightView('页面已切到后台；等待中的麦克风请求不会用于录音。');}}else if(preflightMode==='real'&&!preflightReady&&!preflightPending)preflightView('点击启用麦克风后再录音。',true);};window.addEventListener('blur',interrupt);window.addEventListener('scroll',interrupt,{passive:true});window.addEventListener('resize',interrupt);document.addEventListener('visibilitychange',visibility);main.addEventListener('blur',interrupt);
 return {setBlockedReason(message=''){if(blockedReason===message)return;blockedReason=message;main.disabled=!!blockedReason||!preflightReady||preflightMode!=='real';if(blockedReason){finish(false);status.textContent=blockedReason;}else if(preflightReady)preflightView(preflightMode==='synthetic'?'合成预准备已完成；真实录音未启用。':'麦克风已就绪；按住录音，松开结束。');else if(preflightMode==='unavailable')preflightView('合成演练未启用真实麦克风；不会请求权限。');else if(!preflightPending)preflightView('点击启用麦克风后再录音。',true);},cancel(){finish(false);},destroy(){alive=false;preflightToken++;clearTimeout(preflightWaitTimer);clearTimeout(cancelFeedbackTimer);finish(false,'destroy');stopMeter();window.removeEventListener('blur',interrupt);window.removeEventListener('scroll',interrupt);window.removeEventListener('resize',interrupt);document.removeEventListener('visibilitychange',visibility);recorder.destroy();diagnostics?.destroy();root.remove();}};
}
