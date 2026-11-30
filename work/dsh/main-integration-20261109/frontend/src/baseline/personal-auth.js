/**
 * Personal workbench login lifecycle and DingTalk SDK bootstrap helpers.
 * Called by the login shell to validate configuration, exchange codes, and enter a session.
 * Use the same-origin SDK and server identity; never fall back to demonstration login.
 */
// Personal pilot never accepts browser-provided identity or falls back to demo auth.
/** Read and validate the personal login bootstrap without accepting demo authentication. */
export async function readBootstrap(request) {
  const response=await request('/api/v1/auth/config',{signal:AbortSignal.timeout(20000)});
  if(!response.ok)throw Error('登录服务暂不可用，请联系管理员。');
  const config=await response.json();
  if(config.mode!=='personal_pilot')throw Error('当前入口未启用企业工作台登录，已停止登录。');
  return config;
}
/** Return a blocking login explanation or an empty string for valid configuration. */
export function loginAvailability(config,{protocol,userAgent}) {
  if(config?.status==='stopped')return '本次登录已停用，请联系管理员。';
  if(config?.enabled!==true||config.status!=='ready')return '企业工作台登录尚未配置完成，暂不能登录。';
  if(!config.client_id||!config.corp_id||!config.login_nonce||config.sdk?.url!=='/assets/dingtalk-sdk.js'||config.sdk?.api!=='dd.requestAuthCode'||config.sdk?.version!=='3.1.0'||config.session?.csrf_cookie!=='__Host-a1_personal_csrf')return '登录配置不完整，已停止登录。';
  if(protocol!=='https:')return '请从已配置的 HTTPS 入口打开。';
  if(!/DingTalk/i.test(userAgent))return '请在钉钉内打开此应用。';
  return '';
}
/** Request a DingTalk code, settling once across callback and promise SDK variants. */
export function requestLoginCode(dd,config) {
  return new Promise(/** Start the asynchronous operation and settle its promise from completion callbacks. */ (resolve,reject)=>{
    let settled=false;
    /** Settle the SDK wait once and clear its timeout across success and error paths. */
    const finish=(error,value)=>{if(settled)return;settled=true;clearTimeout(timer);error?reject(Error('钉钉免登未完成，请重试或联系管理员。')):resolve(value);};
    const timer=setTimeout(/** Run the scheduled update for requestLoginCode. */ ()=>finish(true),15000);
    if(typeof dd?.requestAuthCode!=='function'){finish(true);return;}
    try {
      const result=dd.requestAuthCode({clientId:config.client_id,corpId:config.corp_id,/** Finish or cancel the current recording gesture. */ onSuccess:value=>typeof value?.code==='string'&&value.code?finish(false,value.code):finish(true),/** Handle fail for requestLoginCode. */ onFail:()=>finish(true)});
      if(result&&typeof result.then==='function')result.then(/** Process the settled asynchronous result for requestLoginCode. */ value=>typeof value?.code==='string'&&value.code?finish(false,value.code):finish(true),/** Process the settled asynchronous result for requestLoginCode. */ ()=>finish(true));
    } catch {finish(true);}
  });
}
// Download the same-origin asset while the server prepares the login challenge.
// The script is only executed after the login configuration is accepted.
/** Preload the local SDK only in the supported secure DingTalk environment. */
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
 asset.onerror = /** Run the confirmed removal action. */ () => asset.remove();
 doc.head.append(asset);
}
/** Load the same-origin DingTalk SDK and verify its auth-code API. */
export async function loadSDK(doc) {
  if(typeof window.dd?.requestAuthCode==='function')return window.dd;
  await new Promise(/** Start the asynchronous operation and settle its promise from completion callbacks. */ (resolve,reject)=>{
    const script=doc.createElement('script');script.src='/assets/dingtalk-sdk.js';script.async=true;
    const timer=setTimeout(/** Run the scheduled update for loadSDK. */ ()=>{script.remove();reject(Error('钉钉登录组件加载超时。'));},15000);
    script.onload=/** Resolve the pending operation after successful completion. */ ()=>{clearTimeout(timer);resolve();};script.onerror=/** Run the confirmed removal action. */ ()=>{clearTimeout(timer);script.remove();reject(Error('钉钉登录组件不可用。'));};
    doc.head.append(script);
  });
  if(typeof window.dd?.requestAuthCode!=='function')throw Error('钉钉登录组件不可用。');
  return window.dd;
}

/** Wait for SDK readiness once with a timeout and error callback. */
export function waitForSDKReady(sdk,{timeoutMs=15000}={}) {
 return new Promise(/** Start the asynchronous operation and settle its promise from completion callbacks. */ (resolve,reject)=>{let settled=false;/** Settle the SDK wait once and clear its timeout across success and error paths. */ const finish=error=>{if(settled)return;settled=true;clearTimeout(timer);error?reject(Error('钉钉组件尚未就绪，请点击重试登录。')):resolve(sdk);};const timer=setTimeout(/** Run the scheduled update for waitForSDKReady. */ ()=>finish(true),timeoutMs);try{if(typeof sdk?.ready!=='function'){finish(true);return;}sdk.error?.(/** Finish or cancel the current recording gesture. */ ()=>finish(true));sdk.ready(/** Finish or cancel the current recording gesture. */ ()=>finish(false));}catch{finish(true);}});
}
// Single page/tab login lifecycle. Stored value is only an explicit logout preference.
/** Create a single-flight login flow with explicit logout suppression. */
export function createPersonalLoginFlow({readConfig,enter,load,preload=/** Provide a no-op callback when the caller supplies no handler. */ ()=>{},ready=waitForSDKReady,requestCode=requestLoginCode,exchange,availability,storage,onState=/** Provide a no-op callback when the caller supplies no handler. */ ()=>{},onTiming=/** Provide a no-op callback when the caller supplies no handler. */ ()=>{}}){
 const key='a1-explicit-logout';let suppressed=false;try{suppressed=storage?.getItem(key)==='1';}catch{}
 let flight=null,automaticAttempted=false,generation=0;
 /** Emit a timing marker without allowing observer failures to stop login. */
 const time=name=>{try{onTiming(name);}catch{}};/** Wrap a login stage with start and end timing markers. */ const timed=async(name,fn)=>{time(name+'_start');try{return await fn();}finally{time(name+'_end');}};
 /** Persist the explicit logout preference when browser storage is available. */
 const remember=value=>{suppressed=value;try{value?storage?.setItem(key,'1'):storage?.removeItem(key);}catch{}};
 /** Run the shared login attempt while honoring suppression and generation changes. */
 function run(manual=false){
  // Share an existing login attempt so concurrent entry requests cannot exchange duplicate codes.
  if(flight)return flight;
  if(!manual&&suppressed){onState({busy:false,message:'已退出登录，点击按钮可重新登录。',canRetry:true});return Promise.resolve();}
  if(manual)remember(false);
  const token=generation,current=/** Return whether this login attempt still belongs to the current generation. */ ()=>token===generation;time('flow_start');onState({busy:true,message:'',canRetry:false,phase:manual?'configuration':'session'});
  const job=Promise.resolve().then(/** Process the settled asynchronous result for run. */ async()=>{
   /** Report workspace loading only while this login attempt remains current. */
   const workspace=()=>{if(current())onState({busy:true,phase:'workspace'});};
   if(!manual){try{await enter(current,workspace);if(current())onState({busy:false,message:'',canRetry:false});return;}catch(error){if(!current())return;if(error.status!==401)throw error;}
    if(automaticAttempted){onState({busy:false,message:'自动免登未完成，请点击重试登录。',canRetry:true});return;}automaticAttempted=true;
   }
   onState({busy:true,phase:'configuration'});try{preload();}catch{}const config=await timed('config',readConfig);if(!current())return;
   if(config?.enabled!==true||config?.status!=='ready')throw Error(availability(config));
   const reason=availability(config);if(reason)throw Error(reason);
   onState({busy:true,phase:'sdk'});const sdk=await timed('sdk_load',load);if(!current())return;onState({busy:true,phase:'sdk_ready'});await timed('sdk_ready',/** Wait for the DingTalk SDK to report readiness. */ ()=>ready(sdk));if(!current())return;
   onState({busy:true,phase:'auth_code'});const code=await timed('auth_code',/** Request an authentication code from the ready SDK. */ ()=>requestCode(sdk,config));if(!current())return;
   onState({busy:true,phase:'exchange'});await timed('exchange',/** Exchange the login code and nonce for a server session. */ ()=>exchange({code,login_nonce:config.login_nonce}));if(!current())return;
   onState({busy:true,phase:'session'});await enter(current,workspace);if(current())onState({busy:false,message:'',canRetry:false});
  }).catch(/** Handle a rejected operation in run. */ error=>{if(current()){time('startup_error');onState({busy:false,message:error.message||'免登未完成，请点击重试登录。',canRetry:true});}}).finally(/** Release in-flight state after the run operation settles. */ ()=>{if(flight===job)flight=null;if(!current()&&suppressed)onState({busy:false,message:'已退出登录，点击按钮可重新登录。',canRetry:true});});
  flight=job;return job;
 }
 return{/** Start or join the single-flight login attempt. */ prepare:()=>run(false),/** Start or join the single-flight login attempt. */ login:()=>run(true),/** Invalidate login callbacks and remember the explicit logout choice. */ suppress(){generation++;automaticAttempted=true;remember(true);onState({busy:!!flight,message:flight?'正在结束上次登录请求…':'已退出登录，点击按钮可重新登录。',canRetry:!flight});}};
}

// One indeterminate progress bar: phase describes actual work, never a guessed percent.
/** Render actual login phases with indeterminate progress and retry controls. */
export function renderLoginLoading(doc,{busy=false,message='',canRetry=false,ready=false,phase='configuration'}={}){
 const shell=doc.getElementById('login');if(ready){shell.hidden=true;doc.body.classList.remove('auth-gated');return;}
 doc.body.classList.add('auth-gated');shell.hidden=false;const title=doc.getElementById('login-loading-title');title.hidden=!busy;title.textContent=phase==='workspace'?'正在读取工作台':phase==='logout'?'正在退出登录':'登陆中...';
 const progress=doc.getElementById('login-progress');progress.hidden=!busy;progress.removeAttribute('value');progress.setAttribute('aria-label',({configuration:'正在读取登录配置',session:'正在核对会话',sdk:'正在加载钉钉组件',sdk_ready:'正在等待钉钉组件就绪',auth_code:'正在获取本人免登凭据',exchange:'正在核验本人身份',workspace:'正在读取工作台',logout:'正在退出登录'})[phase]||'正在加载');
 const error=doc.getElementById('login-error');error.textContent=busy?'':message;error.hidden=busy||!message;const actions=doc.getElementById('demo-logins');actions.hidden=busy||!canRetry;
 const retry=doc.getElementById('personal-login');if(retry){retry.textContent='重试';retry.disabled=busy||!canRetry;}
}
