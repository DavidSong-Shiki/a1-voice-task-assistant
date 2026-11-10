// Standalone capture-only UI: service adapter must never call workbench APIs.
export function mountExternalCapture(root,{service,mountRecorder}){
 let alive=true,busy=false,timer=null,reads=0,state=null,recorder=null,recorderRoot=null,message='',externalButtons=[];const node=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;};
 function clearRecorder(){recorder?.abortCapture();recorder?.destroy();recorder=null;recorderRoot=null;}
 function button(text,fn){const n=node('button',text);n.type='button';n.disabled=busy;n.onclick=()=>{if(alive&&!busy)fn();};externalButtons.push(n);return n;}
 function render(nextMessage){if(nextMessage!==undefined)message=nextMessage;if(!alive)return;if(state?.state==='ready'&&recorder&&recorderRoot){externalButtons.forEach(n=>n.disabled=busy);return;}externalButtons=[];if(state?.state!=='ready')clearRecorder();root.replaceChildren(node('h1','一次性浏览器录音'),node('p','此页面仅用于配对录音，不能查看员工或任务。只有点击开始录音后才请求麦克风；上传后请回钉钉核对并确认。'));if(message)root.append(node('p',message));
 if(!state||state.state==='unpaired'){const form=node('form'),label=node('label','输入钉钉端显示的120秒配对码'),input=node('input');input.required=true;input.autocomplete='off';input.setAttribute('aria-label','一次性配对码');label.append(input);const submit=node('button','提交配对码');submit.disabled=busy;form.append(label,submit);form.onsubmit=e=>{e.preventDefault();if(!alive||busy)return;const code=input.value.trim();if(!code)return;input.value='';claim(code);};root.append(form,button('核对配对状态',()=>refresh()));return;}
 if(state.state==='waiting_approval'){root.append(node('strong','对照短码：'+state.verificationCode),node('p','请回钉钉核对相同短码并明确批准；此时不会请求麦克风。'));}
 else if(state.state==='ready'){root.append(node('p','本人已批准。本次仅允许上传一条录音，有效期10分钟。'));if(!recorder){recorderRoot=node('div');recorder=mountRecorder(recorderRoot,{draftScope:'capture-only:'+state.captureId,deferCaptureDraft:true,manualOnly:true,onAudio:async audio=>{const result=await service.uploadAudio(audio);if(!alive)return;state=result;render('录音已上传，请回钉钉试听并确认；尚未开始处理。');},onError:error=>{if(alive){const status=node('p',error.message);status.setAttribute('role','alert');root.append(status);}}});const upload=recorderRoot.querySelector('.recorder__upload');if(upload)upload.hidden=true;}root.append(recorderRoot);}
 else if(state.state==='uploaded'){root.append(node('p','本次录音已上传，不能再上传第二条。请回钉钉核对并确认后开始处理。'));}
 else{root.append(node('p','配对已过期、撤销或不可用，请回钉钉重新创建。'),button('输入新的配对码',()=>{state={state:'unpaired'};render('');}));}
 root.append(button('刷新配对状态',()=>refresh()));
 }
 async function claim(code){busy=true;render('正在提交配对码…');try{const result=await service.claim(code);if(alive){state=result;reads=0;render('');}}catch(error){if(alive)render('配对未确认，请刷新核对状态；不会自动重复兑换。');}finally{busy=false;if(alive){render();schedule();}}}
 async function refresh(){if(!alive||busy)return;busy=true;try{const result=await service.status();if(alive){state=result;render('');}}catch(error){if(alive)render('状态读取失败，请刷新重试；不会自动开麦或上传。');}finally{busy=false;if(alive){render();schedule();}}}
 function schedule(){clearTimeout(timer);if(!alive||reads>=330||!['waiting_approval','ready'].includes(state?.state))return;timer=setTimeout(()=>{reads++;refresh();},2000);}
 render();refresh();return{destroy(){alive=false;clearTimeout(timer);clearRecorder();root.replaceChildren();}};
}
