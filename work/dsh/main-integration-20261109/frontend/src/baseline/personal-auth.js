// Personal pilot never accepts browser-provided identity or falls back to demo auth.
export async function readBootstrap(request) {
  const response=await request('/api/v1/auth/config',{signal:AbortSignal.timeout(20000)});
  if(!response.ok)throw Error('登录服务暂不可用，请联系管理员。');
  const config=await response.json();
  if(config.mode!=='personal_pilot')throw Error('当前入口未启用企业工作台登录，已停止登录。');
  return config;
}
export function loginAvailability(config,{protocol,userAgent}) {
  if(config?.status==='stopped')return '本次登录已停用，请联系管理员。';
  if(config?.enabled!==true||config.status!=='ready')return '企业工作台登录尚未配置完成，暂不能登录。';
  if(!config.client_id||!config.corp_id||!config.login_nonce||config.sdk?.url!=='/assets/dingtalk-sdk.js'||config.sdk?.api!=='dd.requestAuthCode'||config.sdk?.version!=='3.1.0'||config.session?.csrf_cookie!=='__Host-a1_personal_csrf')return '登录配置不完整，已停止登录。';
  if(protocol!=='https:')return '请从已配置的 HTTPS 入口打开。';
  if(!/DingTalk/i.test(userAgent))return '请在钉钉内打开此应用。';
  return '';
}
export function requestLoginCode(dd,config) {
  return new Promise((resolve,reject)=>{
    let settled=false;
    const finish=(error,value)=>{if(settled)return;settled=true;clearTimeout(timer);error?reject(Error('钉钉免登未完成，请重试或联系管理员。')):resolve(value);};
    const timer=setTimeout(()=>finish(true),15000);
    if(typeof dd?.requestAuthCode!=='function'){finish(true);return;}
    try {
      const result=dd.requestAuthCode({clientId:config.client_id,corpId:config.corp_id,onSuccess:value=>typeof value?.code==='string'&&value.code?finish(false,value.code):finish(true),onFail:()=>finish(true)});
      if(result&&typeof result.then==='function')result.then(value=>typeof value?.code==='string'&&value.code?finish(false,value.code):finish(true),()=>finish(true));
    } catch {finish(true);}
  });
}
// Download the same-origin asset while the server prepares the login challenge.
// The script is only executed after the login configuration is accepted.
export function preloadLoginSDK(doc) {
 const view = doc.defaultView;
 if (view?.location.protocol !== 'https:' || !/DingTalk/i.test(view.navigator.userAgent)
     || typeof view.dd?.requestAuthCode === 'function'
     || doc.querySelector('link[data-a1-login-sdk]')) return;
 const asset = doc.createElement('link');
 asset.rel = 'preload';
 asset.as = 'script';
 asset.href = '/assets/dingtalk-sdk.js';
 asset.dataset.a1LoginSdk = '';
 asset.onerror = () => asset.remove();
 doc.head.append(asset);
}
export async function loadSDK(doc) {
  if(typeof window.dd?.requestAuthCode==='function')return window.dd;
  await new Promise((resolve,reject)=>{
    const script=doc.createElement('script');script.src='/assets/dingtalk-sdk.js';script.async=true;
    const timer=setTimeout(()=>{script.remove();reject(Error('钉钉登录组件加载超时。'));},15000);
    script.onload=()=>{clearTimeout(timer);resolve();};script.onerror=()=>{clearTimeout(timer);script.remove();reject(Error('钉钉登录组件不可用。'));};
    doc.head.append(script);
  });
  if(typeof window.dd?.requestAuthCode!=='function')throw Error('钉钉登录组件不可用。');
  return window.dd;
}

export function waitForSDKReady(sdk,{timeoutMs=15000}={}) {
 return new Promise((resolve,reject)=>{let settled=false;const finish=error=>{if(settled)return;settled=true;clearTimeout(timer);error?reject(Error('钉钉组件尚未就绪，请点击重试登录。')):resolve(sdk);};const timer=setTimeout(()=>finish(true),timeoutMs);try{if(typeof sdk?.ready!=='function'){finish(true);return;}sdk.error?.(()=>finish(true));sdk.ready(()=>finish(false));}catch{finish(true);}});
}
// Single page/tab login lifecycle. Stored value is only an explicit logout preference.
export function createPersonalLoginFlow({readConfig,enter,load,preload=()=>{},ready=waitForSDKReady,requestCode=requestLoginCode,exchange,availability,storage,onState=()=>{},onTiming=()=>{}}){
 const key='a1-explicit-logout';let suppressed=false;try{suppressed=storage?.getItem(key)==='1';}catch{}
 let flight=null,automaticAttempted=false,generation=0;
 const time=name=>{try{onTiming(name);}catch{}};const timed=async(name,fn)=>{time(name+'_start');try{return await fn();}finally{time(name+'_end');}};
 const remember=value=>{suppressed=value;try{value?storage?.setItem(key,'1'):storage?.removeItem(key);}catch{}};
 function run(manual=false){
  if(flight)return flight;
  if(!manual&&suppressed){onState({busy:false,message:'已退出登录，点击按钮可重新登录。',canRetry:true});return Promise.resolve();}
  if(manual)remember(false);
  const token=generation,current=()=>token===generation;time('flow_start');onState({busy:true,message:'',canRetry:false,phase:manual?'configuration':'session'});
  const job=Promise.resolve().then(async()=>{
   const workspace=()=>{if(current())onState({busy:true,phase:'workspace'});};
   if(!manual){try{await enter(current,workspace);if(current())onState({busy:false,message:'',canRetry:false});return;}catch(error){if(!current())return;if(error.status!==401)throw error;}
    if(automaticAttempted){onState({busy:false,message:'自动免登未完成，请点击重试登录。',canRetry:true});return;}automaticAttempted=true;
   }
   onState({busy:true,phase:'configuration'});try{preload();}catch{}const config=await timed('config',readConfig);if(!current())return;
   if(config?.enabled!==true||config?.status!=='ready')throw Error(availability(config));
   const reason=availability(config);if(reason)throw Error(reason);
   onState({busy:true,phase:'sdk'});const sdk=await timed('sdk_load',load);if(!current())return;onState({busy:true,phase:'sdk_ready'});await timed('sdk_ready',()=>ready(sdk));if(!current())return;
   onState({busy:true,phase:'auth_code'});const code=await timed('auth_code',()=>requestCode(sdk,config));if(!current())return;
   onState({busy:true,phase:'exchange'});await timed('exchange',()=>exchange({code,login_nonce:config.login_nonce}));if(!current())return;
   onState({busy:true,phase:'session'});await enter(current,workspace);if(current())onState({busy:false,message:'',canRetry:false});
  }).catch(error=>{if(current()){time('startup_error');onState({busy:false,message:error.message||'免登未完成，请点击重试登录。',canRetry:true});}}).finally(()=>{if(flight===job)flight=null;if(!current()&&suppressed)onState({busy:false,message:'已退出登录，点击按钮可重新登录。',canRetry:true});});
  flight=job;return job;
 }
 return{prepare:()=>run(false),login:()=>run(true),suppress(){generation++;automaticAttempted=true;remember(true);onState({busy:!!flight,message:flight?'正在结束上次登录请求…':'已退出登录，点击按钮可重新登录。',canRetry:!flight});}};
}

// One indeterminate progress bar: phase describes actual work, never a guessed percent.
export function renderLoginLoading(doc,{busy=false,message='',canRetry=false,ready=false,phase='configuration'}={}){
 const shell=doc.getElementById('login');if(ready){shell.hidden=true;doc.body.classList.remove('auth-gated');return;}
 doc.body.classList.add('auth-gated');shell.hidden=false;const title=doc.getElementById('login-loading-title');title.hidden=!busy;title.textContent=phase==='workspace'?'正在读取工作台':phase==='logout'?'正在退出登录':'登陆中...';
 const progress=doc.getElementById('login-progress');progress.hidden=!busy;progress.removeAttribute('value');progress.setAttribute('aria-label',({configuration:'正在读取登录配置',session:'正在核对会话',sdk:'正在加载钉钉组件',sdk_ready:'正在等待钉钉组件就绪',auth_code:'正在获取本人免登凭据',exchange:'正在核验本人身份',workspace:'正在读取工作台',logout:'正在退出登录'})[phase]||'正在加载');
 const error=doc.getElementById('login-error');error.textContent=busy?'':message;error.hidden=busy||!message;const actions=doc.getElementById('demo-logins');actions.hidden=busy||!canRetry;
 const retry=doc.getElementById('personal-login');if(retry){retry.textContent='重试';retry.disabled=busy||!canRetry;}
}
