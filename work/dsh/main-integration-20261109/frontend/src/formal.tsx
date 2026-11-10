import {listUnifiedTasks,allUnifiedTasks} from './unified-api';
import {ReceivedQueue} from './unified-received';
import {useCallback,useEffect,useLayoutEffect,useMemo,useRef,useState,type FormEvent,type MouseEvent,type ReactNode} from 'react';
import {createRoot} from 'react-dom/client';
import {Activity,Archive,ArrowLeft,ArrowRight,ArrowUpRight,AudioLines,Bell,ChevronDown,ChevronLeft,ChevronRight,FileText,History,Info,ListTodo,LogOut,Menu,MessageSquare,Moon,Plus,RefreshCw,Search,Settings2,ShieldCheck,SlidersHorizontal,Sun,TriangleAlert,Users,X} from 'lucide-react';
import {createPersonalLoginFlow,loginAvailability,loadSDK,preloadLoginSDK,readBootstrap} from './baseline/personal-auth.js';
import {parseTaskLink} from './baseline/task-link.js';
import {FormalApi,leader,idPath,type Config,type Session} from './formal-api';
import {Empty,Pager,Read,TaskRows,attentionLabels,errorMessage,fmt,kinds,useLoad,useMutation,useRevision,type Event,type List,type Page,type Target,type Task} from './formal-data';
import {TaskDetail,PersonSelection,Messages,Directory,Notifications,RecordingList,RecordingDetail,InputDetail,DraftList,saveAudio,type AudioDraft} from './formal-features';
import {TextDispatchCompose} from './text-dispatch/TextDispatchCompose';
import {TextDispatchClient} from './text-dispatch/client';
import {HoldRecorder} from './Recorder';
import {AudioDraftDelete} from './AudioDraftDelete';
import {audioDraft,listAudioArchives,moveAudioDraft,deleteAudioDraft} from './audio-drafts';
import {Popup} from './AccessiblePopup';
import {loadTrend} from './formal-trend';
import {OverviewScene} from './OverviewScene';
import {EditorGuard,askToLeave} from './formal-editor';
import {useInputMode,useSurfaceMotion} from './motion';
import {useFormalTheme,type ThemePreference} from './formal-theme';
import {useFormalHistory} from './formal-history';
import {useEdgeBack} from './useEdgeBack';
import {useScrollSearch} from './useScrollSearch';
import {UIErrorBoundary} from './UIErrorBoundary';

import './style.css';
import './theme.css';
import './motion.css';
import './formal.css';
import './unified-completion.css';
import {UnifiedProfile} from './unified-profile';

const boardStatuses:Record<string,string>={open:'待处理',in_progress:'进行中',awaiting_acceptance:'待验收',completed:'已完成',returned:'已退回',deferred:'已延期'};
const tabs = {
  overview:['今日工作',Activity],tasks:['所有任务',ListTodo],attention:['需要关注',TriangleAlert],
  messages:['任务消息',MessageSquare],records:['录音与指令',AudioLines],people:['团队成员',Users],
  drafts:['指令草稿',FileText],history:['下派历史',History],notifications:['工作台提醒',Bell],more:['更多',Menu],
} as const;
type Tab = keyof typeof tabs;
function pageFromHash():Tab {
  const page=new URLSearchParams(location.hash.slice(1)).get('page');
  return page&&Object.hasOwn(tabs,page)?page as Tab:'overview';
}
function navigateLink(event:MouseEvent<HTMLAnchorElement>,navigate:()=>void) {
  if(event.defaultPrevented||event.button!==0||event.metaKey||event.ctrlKey||event.shiftKey||event.altKey)return;
  event.preventDefault();navigate();
}
const usesLocalSearch=(tab:Tab)=>tab==='records'||tab==='notifications'||tab==='messages';
const recordingArea=(tab:Tab)=>tab==='records'||tab==='notifications';
type TaskFilters={kind:string;attention:string;department:string;from:string;to:string;deadline:string};
const initialFilters:TaskFilters={kind:'all',attention:'all',department:'',from:'',to:'',deadline:'all'};

type LoginState = {busy?:boolean;message?:string;canRetry?:boolean;phase?:string};
const loginPhases:Record<string,string>={
  session:'正在核对登录状态',configuration:'正在读取登录配置',
  sdk:'正在加载钉钉组件',sdk_ready:'正在连接钉钉',
  auth_code:'正在获取钉钉登录授权',exchange:'正在验证账号身份',
  workspace:'正在加载工作台配置',logout:'正在结束登录',
};
type WorkspaceIdentity = {api:FormalApi; session:Session; config:Config};
function App() {
  const [owner,setOwner] = useState<WorkspaceIdentity|null>(null);
  const [login,setLogin] = useState<LoginState>({busy:true});
  const [logoutError,setLogoutError] = useState('');
  const flow = useRef<{prepare:()=>Promise<void>; login:()=>Promise<void>; suppress:()=>void}>();
  const ownerRef = useRef<FormalApi>();
  const logoutLock = useRef(false);
  const appearance=useFormalTheme();
  useEffect(() => {
    const bootstrap = new FormalApi();
    const loginFlow = createPersonalLoginFlow({
      readConfig:()=>readBootstrap(bootstrap.request),
      preload:()=>preloadLoginSDK(document),
      load:()=>loadSDK(document),
      exchange:(body:unknown)=>bootstrap.api('/api/v1/auth/dingtalk',body),
      availability:(config:unknown)=>loginAvailability(config,{protocol:location.protocol,userAgent:navigator.userAgent}),
      storage:sessionStorage, onState:setLogin,
      enter:async (current:()=>boolean, onWorkspace:()=>void) => {
        const identity = await bootstrap.enter(onWorkspace);
        if (!current() || !bootstrap.current) return;
        const api = new FormalApi(() => {
          if (ownerRef.current !== api) return;
          api.close();ownerRef.current=undefined;setOwner(null);
          setLogin({message:'会话已失效，请在钉钉重新登录。',canRetry:true});
        });
        api.employeeId=bootstrap.employeeId;api.leaderId=bootstrap.leaderId;api.actorBinding=bootstrap.actorBinding;
        ownerRef.current?.close();ownerRef.current=api;
        setLogoutError('');setOwner({api,...identity});
      },
    });
    flow.current=loginFlow;
    void loginFlow.prepare();
    return () => {bootstrap.close();ownerRef.current?.close();};
  },[]);
  async function logout() {
    if (!owner || logoutLock.current) return;
    logoutLock.current=true;
    setLogoutError('');
    try {
      const result = await owner.api.api<{state:string}>('/api/v1/auth/logout',{});
      if (result.state !== 'logged_out') throw Error('退出结果待核对');
      owner.api.close();ownerRef.current=undefined;setOwner(null);flow.current?.suppress();
    } catch(error) {setLogoutError(errorMessage(error));}
    finally {logoutLock.current=false;}
  }
  if (!owner) return <main className="formal-login" aria-busy={!!login.busy}>
    <section className="startup-content" aria-labelledby="startup-title">
      <div className="startup-mark" aria-hidden="true">A1</div>
      <p className="startup-brand">语音任务助手</p>
      <h1 id="startup-title">{login.busy?'正在打开工作台':'A1任务工作台'}</h1>
      <div className="startup-status" role="status" aria-live="polite" aria-atomic="true">
        {login.busy&&<span className="startup-spinner" aria-hidden="true"/>}
        <p>{login.busy?(login.message||loginPhases[login.phase??'session']||'正在准备工作台'):login.message}</p>
      </div>
      {login.busy&&<p className="startup-hint">准备好后将自动进入</p>}
      {login.canRetry&&!login.busy&&<button className="formal-primary" onClick={()=>void flow.current?.login()}>在钉钉登录</button>}
    </section>
  </main>;
  return <Workspace {...owner} {...appearance} logout={()=>void logout()} logoutError={logoutError}/>;
}
const themeLabels:Record<ThemePreference,string>={system:'跟随系统',light:'浅色',dark:'深色'};
function Workspace({api,session,config,theme,preference,chooseTheme,logout,logoutError}:WorkspaceIdentity & ReturnType<typeof useFormalTheme> & {logout:()=>void;logoutError:string}) {
  useInputMode();
  useEffect(()=>{
    const viewport=window.visualViewport;
    if(!viewport)return;
    const root=document.documentElement;
    const sync=()=>{
      if(viewport.scale!==1)return;
      root.style.setProperty('--a1-viewport-height',viewport.height+'px');
      root.style.setProperty('--a1-viewport-top',viewport.offsetTop+'px');
      root.style.setProperty('--a1-viewport-bottom',Math.max(0,innerHeight-viewport.height-viewport.offsetTop)+'px');
    };
    sync();viewport.addEventListener('resize',sync);viewport.addEventListener('scroll',sync);
    return ()=>{viewport.removeEventListener('resize',sync);viewport.removeEventListener('scroll',sync);
      for(const key of ['height','top','bottom'])root.style.removeProperty('--a1-viewport-'+key);};
  },[]);
  const main = useRef<HTMLDivElement>(null);
  const editors=useRef(new Set<()=>{dirty:boolean;busy:boolean;error:boolean}>());
  const registerEditor=useCallback((state:()=>{dirty:boolean;busy:boolean;error:boolean})=>{
    editors.current.add(state);return ()=>{editors.current.delete(state);};
  },[]);
  const confirming=useRef(false);
  const [leaveNotice,setLeaveNotice]=useState('');
  function guardLeave(action:()=>void) {
    const states=[...editors.current].map(read=>read());
    if(confirming.current)return;
    if(states.some(state=>state.busy)){setLeaveNotice('正在保存，请等待处理结束后再离开。');return;}
    if(states.some(state=>state.dirty&&state.error)){setLeaveNotice('草稿尚未安全保存，请保持页面打开，先复制填写内容或恢复浏览器存储。');return;}
    setLeaveNotice('');
    if(!states.some(state=>state.dirty)){action();return;}
    confirming.current=true;
    void askToLeave().then(leave=>{if(leave)action();}).finally(()=>{confirming.current=false;});
  }
  useEffect(()=>{
    const beforeUnload=(event:BeforeUnloadEvent)=>{
      if([...editors.current].some(read=>{const state=read();return state.dirty||state.busy;})){
        event.preventDefault();event.returnValue='';
      }
    };
    window.addEventListener('beforeunload',beforeUnload);
    return ()=>window.removeEventListener('beforeunload',beforeUnload);
  },[]);

  const [initialTarget] = useState<Target|null>(() => {
    try {const id=parseTaskLink(location.search);return id?{kind:'task',id}:null;}catch{return null;}
  });
  const [linkError,setLinkError] = useState(() => {try {parseTaskLink(location.search);return '';}catch{return '任务链接格式无效';}});
  const [compose,setCompose] = useState(false);
  const [query,setQuery] = useState('');
  const [taskStatus,setTaskStatus]=useState('all');
  const [taskView,setTaskView]=useState({page:1,relationship:'all'});
  const taskReturn=useRef<{search:string;scroll:number}>();
  const [expanded,setExpanded]=useState(false);
  const [filtersOpen,setFiltersOpen]=useState(false);
  const [filters,setFilters]=useState(initialFilters);
  const [filterDraft,setFilterDraft]=useState(initialFilters);
  const searchTimer=useRef<number>();
  useEffect(()=>()=>clearTimeout(searchTimer.current),[]);
  const [recordHelp,setRecordHelp]=useState(false);
  const [accessHelp,setAccessHelp]=useState(false);
  const [appearanceOpen,setAppearanceOpen]=useState(false);
  const navigation=useFormalHistory<Tab>({tab:pageFromHash(),target:initialTarget,fromMore:false,search:''},main,session.actor_binding_sha256??'');
  const {tab,target,fromMore,search,filterState}=navigation.route;
  useEffect(()=>{
    if(!filterState||typeof filterState!=='object')return;
    const saved=filterState as Partial<TaskFilters>&{status?:string};
    setTaskStatus(typeof saved.status==='string'&&(Object.hasOwn(boardStatuses,saved.status)||saved.status==='pending_reply')?saved.status:'all');
    setFilters(Object.fromEntries(Object.entries(initialFilters).map(([key,value])=>[key,typeof saved[key as keyof TaskFilters]==='string'?saved[key as keyof TaskFilters]:value])) as TaskFilters);
  },[filterState]);

  useEffect(()=>{setCompose(false);setFiltersOpen(false);setRecordHelp(false);setAccessHelp(false);setAppearanceOpen(false);setQuery(navigation.route.search);},[navigation.route]);
  const [audio,setAudio] = useState<AudioDraft|null>(null);
  const [audioReady,setAudioReady]=useState(false);
  const [audioHelp,setAudioHelp]=useState(false);
  const [audioStoreError,setAudioStoreError]=useState('');
  const [audioReadAttempt,setAudioReadAttempt]=useState(0);
  const [retainedAudio,setRetainedAudio]=useState<{key:string;draft:AudioDraft}[]>([]);
  const [retainedOpen,setRetainedOpen]=useState(false);
  const [movingAudio,setMovingAudio]=useState(false);
  const audioMoveLock=useRef(false);
  const binding=session.actor_binding_sha256??'';
  const {tick,refresh} = useRevision(api);
  const board=useLoad('board'+tick,signal=>loadTrend(api,signal));
  const unread=useLoad('unread'+tick,signal=>{
    if(session.features?.internal_attention_notifications!==true||config.features?.internal_attention_notifications!==true)return Promise.resolve({unread_count:0});
    return api.api<{unread_count:number}>(leader+'/notifications?limit=1',undefined,{signal});
  });
  const [detailRefresh,setDetailRefresh]=useState(0);
  const upload = useMutation();
  const canText = session.features?.manual_text===true && config.features?.manual_text===true;
  const textDispatchClient = useMemo(() => new TextDispatchClient(api.api), [api]);
  const canRecord = session.features?.recording===true && config.features?.recording===true &&
    session.features?.audio_upload===true && config.features?.audio_upload===true && session.features?.browser_recording===true && config.features?.browser_recording===true;
  useEffect(()=>{
    if(!canRecord)return;
    let alive=true;
    setAudioReady(false);setAudioStoreError('');
    const timer=window.setTimeout(()=>{if(alive&&api.current){alive=false;setAudioStoreError('读取录音草稿超时，原草稿不会被清除。请重新读取后再录音。');}},15000);
    Promise.all([audioDraft(binding,'read'),listAudioArchives(binding)]).then(([draft,retained])=>{if(alive&&api.current){clearTimeout(timer);setAudio(draft);setRetainedAudio(retained);setAudioReady(true);}})
      .catch(()=>{if(alive&&api.current){clearTimeout(timer);setAudioStoreError('暂时无法读取本机录音草稿，原草稿不会被清除。请重新读取后再录音。');}});
    return ()=>{alive=false;clearTimeout(timer);};
  },[api,binding,canRecord,audioReadAttempt]);
  const active = tab === 'more' || fromMore ? 'more' : tab;
  const [adminAccess,setAdminAccess]=useState<'checking'|'allowed'|'denied'>(()=>session.capabilities?.can_open_admin===true?'allowed':'denied');
  useLayoutEffect(()=>{
    if(tab!=='more')return;
    let disposed=false;
    const controller=new AbortController();
    setAdminAccess('checking');
    const timer=window.setTimeout(()=>controller.abort(),15000);
    api.api<{capabilities?:{can_open_admin?:boolean}}>('/api/v1/auth/session',undefined,{signal:controller.signal})
      .then(value=>{if(!disposed)setAdminAccess(value?.capabilities?.can_open_admin===true?'allowed':'denied');})
      .catch(()=>{if(!disposed)setAdminAccess('denied');})
      .finally(()=>clearTimeout(timer));
    return()=>{disposed=true;clearTimeout(timer);controller.abort();};
  },[api,tab]);
  useScrollSearch(main,tab+':'+(target?.id??''));
  function go(next:Tab,from=false,nextSearch=next===tab||recordingArea(next)&&recordingArea(tab)?search:'') {
    clearTimeout(searchTimer.current);setLinkError('');setCompose(false);
    if(tab==='tasks'&&!target)taskReturn.current={search,scroll:main.current?.scrollTop??0};
    const saved=next==='tasks'&&tab!=='tasks'?taskReturn.current:undefined;
    navigation.navigate({tab:next,target:null,fromMore:from,search:saved?.search??nextSearch,filterState:{...filters,status:taskStatus}},false,saved?.scroll??0);
  }
  function open(next:Target, page=tab) {
    if(next.kind==='push')page='messages';
    clearTimeout(searchTimer.current);setCompose(false);
    navigation.navigate({tab:page,target:next,fromMore:page===tab&&fromMore,search,filterState:{...filters,status:taskStatus}});
  }
  function back() {guardLeave(doBack);}
  function doBack() {
    if (appearanceOpen) {setAppearanceOpen(false);return;}
    if (filtersOpen) {setFiltersOpen(false);return;}
    if (accessHelp) {setAccessHelp(false);return;}
    if (recordHelp) {setRecordHelp(false);return;}
    if (audioHelp) {setAudioHelp(false);return;}
    if (compose) {setCompose(false);return;}
    if (navigation.back()) return;
    if (target) go(tab,fromMore);
    else if (fromMore) go('more');
    else go('overview');
  }
  useEdgeBack(back,Boolean(audioHelp || compose || appearanceOpen || recordHelp || accessHelp || filtersOpen || target || tab!=='overview'));
  function applySearch(value:string) {
    clearTimeout(searchTimer.current);
    if(usesLocalSearch(tab)){
      navigation.navigate({tab,target:null,fromMore,search:value.trim()},!target);
      return;
    }
    setTaskStatus('all');
    navigation.navigate({tab:'tasks',target:null,fromMore:false,search:value.trim(),filterState:{...filters,status:'all'}},tab==='tasks'&&!target);
  }
  function submitSearch(event:FormEvent) {
    event.preventDefault();guardLeave(()=>applySearch(query));
  }
  function editFilters(){
    clearTimeout(searchTimer.current);
    setFilterDraft(filters);setFiltersOpen(true);
  }
  async function uploadDraft(draft:AudioDraft) {
    if(audioMoveLock.current)return;
    audioMoveLock.current=true;
    try{await upload.run(async()=>{
      // Materialize a recovered IndexedDB Blob before replacing its stored record.
      // WebKit may otherwise invalidate the file backing the original Blob.
      const bytes=await draft.blob.arrayBuffer();
      if(bytes.byteLength!==draft.blob.size)throw Error('原音频暂时无法完整读取，草稿仍保留，请稍后再核对。');
      draft.blob=new Blob([bytes],{type:draft.blob.type});
      const persist=async()=>{await audioDraft(binding,'write',draft);};
      await persist();
      const id=await saveAudio(api,config,draft,persist);
      if (!api.current) return;
      await audioDraft(binding,'delete');
      if (!api.current) return;
      setAudio(null);setAudioHelp(false);go('records');open({kind:'recording',id},'records');refresh();
    });}finally{audioMoveLock.current=false;}
  }
  async function retainOrRestore(draft:AudioDraft,key?:string) {
    if(audioMoveLock.current||upload.busy)return;
    audioMoveLock.current=true;setMovingAudio(true);setAudioStoreError('');
    try{
      await moveAudioDraft(binding,draft,key);
      if(!api.current)return;
      setAudio(key?draft:null);setAudioHelp(!!key);setRetainedOpen(false);
      setAudioReadAttempt(n=>n+1);
    }catch(error){if(api.current)setAudioStoreError(errorMessage(error));}
    finally{audioMoveLock.current=false;setMovingAudio(false);}
  }
  async function removeLocalAudio(draft:AudioDraft,key?:string) {
    if(audioMoveLock.current||upload.busy)throw Error('正在处理录音，请稍后再试。');
    audioMoveLock.current=true;setMovingAudio(true);
    try{
      await deleteAudioDraft(binding,draft,key);
      if(!api.current)return;
      if(key)setRetainedAudio(rows=>rows.filter(row=>row.key!==key));
      else{setAudio(null);setAudioHelp(false);}
      setAudioStoreError('');
    }finally{audioMoveLock.current=false;setMovingAudio(false);}
  }
  function handleAudio(blob:Blob,seconds:number) {
    if (!audioReady || audio || movingAudio || upload.busy || !api.current) return;
    const draft={blob,seconds,createdAt:new Date().toISOString(),createKey:crypto.randomUUID(),uploadKey:crypto.randomUUID()};
    setAudio(draft);
    void uploadDraft(draft);
  }
  useSurfaceMotion('#main-content',tab+':'+(target?.id??''));
  const badge='我';
  const name=session.user.name||'领导';
  const hour=new Date().getHours();
  const greeting=hour<6?'夜深了':hour<12?'上午好':hour<18?'下午好':'晚上好';
  const sheetTarget=target?.kind==='recording'||target?.kind==='person'||target?.kind==='input'?target:null;
  const employeeId=tab==='people'&&target?.kind==='employee'?target.id:undefined;
  const inlineTarget=target&&!sheetTarget&&!employeeId&&target.kind!=='push'?(['review','supplement'].includes(target.kind)?{kind:'task' as const,id:target.id}:target):null;
  const title=inlineTarget?.kind==='task'?'任务详情':inlineTarget?.kind==='input'?'核对指令':tabs[tab][0];
  const date=new Date();
  function applyTaskFilters(next:TaskFilters,status:string){
    setFilters(next);setTaskStatus(status);
    navigation.navigate({tab:'tasks',target:null,fromMore:false,search,filterState:{...next,status}},tab==='tasks'&&!target);
  }
  const chooseStatus=(status:string)=>applyTaskFilters(filters,status);
  const desktopTabs:Tab[]=['overview','tasks','attention','messages','people','drafts','history','records'];
  return <EditorGuard.Provider value={registerEditor}><div className="app formal"><a className="skip-link" href="#main-content">跳到主要内容</a>
    <aside className="sidebar"><div className="brand"><span>A1</span><div>语音任务助手<small>LEADER WORKSPACE</small></div></div>
      <div className="workspace-label"><i/>{session.user.department||'领导工作空间'} · 领导工作空间</div>
      <nav aria-label="工作区导航">{desktopTabs.map(key=>{const [label,Icon]=tabs[key];return <div key={key}>
        <div className={'nav-item '+(tab===key&&!target?'active':'')}><a href={location.pathname+'#page='+key} onClick={e=>navigateLink(e,()=>guardLeave(()=>go(key)))}><Icon size={18} aria-hidden="true"/><span>{label}</span></a>
          {key==='tasks'&&<button className="nav-expand" aria-label={expanded?'收起任务状态':'展开任务状态'} aria-expanded={expanded} onClick={()=>setExpanded(value=>!value)}>{expanded?<ChevronDown size={13}/>:<ChevronLeft size={13}/>}</button>}
        </div>{key==='tasks'&&<div className={'soft-collapse '+(expanded?'is-open':'')} aria-hidden={!expanded}><div><div className="nav-sub">{Object.entries(boardStatuses).map(([status,label])=><button key={status} tabIndex={expanded?0:-1} onClick={()=>chooseStatus(status)}>{label}</button>)}</div></div></div>}
      </div>;})}</nav>
      <div className="sidebar-footer"><button onClick={()=>go('more')}><Settings2 size={18}/>账号与设置</button><button onClick={logout}><LogOut size={18}/>退出登录</button><small>V2 · 领导工作台</small></div>
    </aside>
    <div className="workspace"><header className="topbar">
      <div className="topline">
        {target||fromMore?<button className="icon-button" aria-label="返回原列表" onClick={back}><ArrowLeft size={21}/></button>:<button className="mobile-menu icon-button" aria-label="打开更多" onClick={()=>go('more')}><Menu size={21}/></button>}
        <div className="greeting"><strong>{greeting}，{name}</strong><span>今天的安排，都在这里。</span></div>
        <div className="top-actions"><button className="icon-button theme-toggle" aria-label={theme==='dark'?'切换到亮色模式':'切换到深色模式'} onClick={()=>chooseTheme(theme==='dark'?'light':'dark')}>{theme==='dark'?<Sun size={20}/>:<Moon size={20}/>}</button>
          <span className="prototype-badge">工作台</span><button className="icon-button bell" aria-label="工作台提醒" onClick={()=>go('notifications',true)}><Bell size={21}/>{(unread.value?.unread_count??0)>0&&<b>{unread.value?.unread_count}</b>}</button>
          <button className="avatar self" aria-label="我的资料与设置" onClick={()=>go('more')}>{badge}</button></div>
      </div>

      {tab!=='overview'&&tab!=='people'&&(<div className="persistent-search"><div><div className="searchline">
        <form className="global-search" onSubmit={submitSearch}><Search aria-hidden="true" size={17}/><input name="task-search" autoComplete="off" aria-label={recordingArea(tab)?'搜索录音、提醒':tab==='messages'?'搜索任务消息':'搜索任务（按搜索键查看）'} placeholder={recordingArea(tab)?'搜索录音、提醒':tab==='messages'?'搜索任务消息':'搜索任务 · 输入后点击搜索'} maxLength={200} value={query} onChange={e=>setQuery(e.target.value)}/>
        {query&&<button type="button" className="icon-button" aria-label="清除搜索" onClick={()=>{setQuery('');if(tab==='tasks'||usesLocalSearch(tab))applySearch('');}}><X size={16}/></button>}
        <button type="submit" className="search-submit">搜索</button></form>
        {canText&&<button className="desktop-create" onClick={()=>setCompose(true)}><Plus size={17}/>文字指令</button>}
      </div></div></div>)}
    </header>
    <div className="main-scroll" ref={main}><main id="main-content" tabIndex={-1}>
      <div className="page-title"><div><div className="breadcrumb">工作台 <ChevronRight aria-hidden="true" size={12}/>{title}</div><h1>{title}{tab==='records'&&!target&&<button className="icon-button" aria-label="录音使用说明" onClick={()=>setRecordHelp(true)}><Info size={19}/></button>}{target?.kind==='task'&&<button className="icon-button" aria-label="刷新当前数据" onClick={()=>{refresh();setDetailRefresh(n=>n+1);}}><RefreshCw size={17}/></button>}</h1></div>
        <span className="page-date">{new Intl.DateTimeFormat('zh-CN',{month:'long',day:'2-digit'}).format(date)}<span>{new Intl.DateTimeFormat('zh-CN',{weekday:'long'}).format(date)}</span></span>
</div>
      {logoutError&&<p className="error-banner" role="alert">{logoutError}</p>}
      {linkError&&<p className="error-banner" role="alert">{linkError}</p>}
      {leaveNotice&&<p className="error-banner" role="alert">{leaveNotice}</p>}
      {audioStoreError&&<div className="error-banner audio-store-error" role="alert"><p>{audioStoreError}</p><button className="formal-primary" onClick={()=>setAudioReadAttempt(n=>n+1)}>重新读取录音草稿</button></div>}
      {!!retainedAudio.length&&<div className="formal-banner"><span>本机保留的录音草稿 · {retainedAudio.length} 条</span><button className="audio-action audio-banner-action" onClick={()=>setRetainedOpen(true)}><Archive size={16} aria-hidden="true"/>查看保留草稿<ChevronRight size={16} aria-hidden="true"/></button></div>}
      {audio&&<div className="formal-banner" role="status"><span>{upload.busy?'正在上传原始音频…':upload.feedback||'上次录音尚待核对，原音频已保留'}</span>
        {!upload.busy&&<button className="audio-action audio-banner-action" onClick={()=>setAudioHelp(true)}>查看待处理录音<ChevronRight size={16} aria-hidden="true"/></button>}</div>}
      {inlineTarget && <Details key={inlineTarget.kind+inlineTarget.id+detailRefresh} target={inlineTarget} {...{api,config,session,tick,refresh,open}} reviewOpen={target?.kind==='review'} supplementOpen={target?.kind==='supplement'} onClose={back} onSettled={doBack}/>}
      <div hidden={!!inlineTarget}>
        {tab==='overview'&&<ReceivedQueue {...{api,tick,refresh,open}}/>}
        {tab==='overview' && <Overview {...{board,refresh,go,open,chooseStatus}} onCompose={canText?()=>setCompose(true):undefined}/>}
        {tab==='tasks' && <Tasks {...{api,tick,refresh,search,open,filters,taskView,setTaskView}} counts={board.value?.counts} status={taskStatus} setStatus={chooseStatus} onFilter={editFilters}/>}
        {tab==='attention' && <Attention {...{api,tick,refresh,open,board}}/>}
        {tab==='messages' && <Messages {...{api,session,tick,open}} query={search} push={target?.kind==='push'} onBack={back}/>}
        {tab==='notifications' && <><div className="record-tabs"><button onClick={()=>go('records')}>录音与转写</button><button className="active">录音与任务提醒</button></div><Notifications {...{api,session,tick,open}} query={search}/></>}
        {tab==='people' && <Directory {...{api,session,tick,refresh,open}} restricted={config.scope?.assignment==='counterpart_only'} {...{employeeId,canText}} onClose={back} onCompose={()=>setCompose(true)}/>}
        {tab==='records' && <><div className="record-tabs"><button className="active">录音与转写</button><button onClick={()=>go('notifications')}>录音与任务提醒{(unread.value?.unread_count??0)>0&&<b>{unread.value?.unread_count}</b>}</button></div><RecordingList {...{api,config,session,tick,refresh,open}} query={search}/></>}
        {tab==='drafts' && <DraftList {...{api,tick,refresh,open}}/>}
        {tab==='history' && <HistoryList {...{api,tick,refresh,open}}/>}
        {tab==='more' && <div className="more-page"><UnifiedProfile api={api} session={session} open={open}/>
          {adminAccess==='allowed'&&<><h2 className="more-group-title">管理</h2><div className="more-group"><a className="more-admin-link" href="/admin/"><span className="more-icon"><Settings2 size={20}/></span><span className="more-copy"><strong>管理面板</strong><small>成员权限、任务数据与运行状态</small></span><ChevronRight size={17}/></a></div></>}
          <h2 className="more-group-title">工作记录</h2><div className="more-group">{(['records','drafts','history','attention','notifications'] as Tab[]).map(key=>{const [label,Icon]=tabs[key];return <button key={key} onClick={()=>go(key,true)}><span className="more-icon"><Icon size={20}/></span><span className="more-copy"><strong>{label}</strong></span><ChevronRight size={17}/></button>;})}</div>
          <h2 className="more-group-title">偏好与帮助</h2><div className="more-group"><button onClick={()=>setAccessHelp(true)}><span className="more-icon"><ShieldCheck size={20}/></span><span className="more-copy"><strong>账号与访问状态</strong><small>登录、目录和功能权限说明</small></span><ChevronRight size={17}/></button>
          <button onClick={()=>setRecordHelp(true)}><span className="more-icon"><Info size={20}/></span><span className="more-copy"><strong>录音使用说明</strong><small>录音、取消与保存的操作方式</small></span><ChevronRight size={17}/></button><button onClick={()=>setAppearanceOpen(true)}><span className="more-icon">{theme==='dark'?<Moon size={20}/>:<Sun size={20}/>}</span><span className="more-copy"><strong>外观</strong><small>{themeLabels[preference]}</small></span><ChevronRight size={17}/></button>
          </div>
          <button className="more-logout" onClick={logout}>退出登录</button></div>}
      </div>
    </main></div>
    {canRecord&&<HoldRecorder onAudio={handleAudio} onText={()=>{if (canText) setCompose(true);}} textAvailable={canText} recovery={audio?{label:upload.busy?'录音上传中 · 查看进度':'有录音待核对 · 点击处理',onOpen:()=>setAudioHelp(true)}:audioStoreError?{label:'草稿读取失败 · 点击重试',onOpen:()=>setAudioReadAttempt(n=>n+1)}:!audioReady?{label:'正在读取录音草稿…',onOpen:()=>{}}:undefined} paused={Boolean(!audioReady || movingAudio || retainedOpen || compose || sheetTarget || employeeId || recordHelp || accessHelp || appearanceOpen || filtersOpen || audio)} formal/>}
    {!canRecord&&canText&&<button className="formal-mobile-text formal-primary" onClick={()=>setCompose(true)}>文字指令</button>}
    <nav className="mobile-tabs" aria-label="主要导航">{([['overview','今日'],['tasks','任务'],['messages','消息'],['people','团队'],['more','更多']] as [Tab,string][]).map(([key,label])=>{const Icon=tabs[key][1];return <a key={key} href={location.pathname+'#page='+key} className={active===key?'active':''} aria-current={active===key?'page':undefined} onClick={event=>navigateLink(event,()=>guardLeave(()=>go(key)))}><Icon aria-hidden="true" size={21}/><span>{label}</span></a>;})}</nav>
    </div>
    <Popup visible={retainedOpen} position="bottom" bodyClassName="sheet-popup" onMaskClick={()=>{if(!movingAudio)setRetainedOpen(false);}} destroyOnClose>
      <div className="modal-shell"><div className="modal-head"><div><small>本机保存</small><h2>保留的录音草稿</h2></div><button className="icon-button" aria-label="关闭保留草稿" disabled={movingAudio} onClick={()=>setRetainedOpen(false)}><X size={21}/></button></div>
      <div className="modal-content formal-form"><p>恢复只打开原草稿，不会自动上传或下派。当前有待处理录音时，请先保留或核对它。</p>{audioStoreError&&<p role="alert">{audioStoreError}</p>}{retainedAudio.map(({key,draft})=><section className="panel formal-panel" key={key}><p>{draft.createdAt?new Date(draft.createdAt).toLocaleString('zh-CN'):'之前的录音'} · {draft.seconds} 秒</p><p>{draft.blob.size.toLocaleString()} 字节{draft.blob.size===0?' · 无有效音频':''}</p><button className="audio-action" disabled={movingAudio||!!audio||upload.busy} onClick={()=>void retainOrRestore(draft,key)}><RefreshCw size={18} aria-hidden="true"/>恢复并核对</button><AudioDraftDelete disabled={movingAudio||upload.busy} onDelete={()=>removeLocalAudio(draft,key)}/></section>)}</div></div>
    </Popup>
    <Popup visible={audioHelp&&!!audio} position="bottom" bodyClassName="sheet-popup" onMaskClick={()=>setAudioHelp(false)} destroyOnClose>
      <div className="modal-shell"><div className="modal-head"><div><small>录音草稿</small><h2>上一条录音尚待核对</h2></div><button className="icon-button" aria-label="关闭录音恢复" onClick={()=>setAudioHelp(false)}><X size={21}/></button></div>
        <div className="modal-content formal-form recording-recovery-content"><p>这条录音保存在本机。你可以核对保存结果，或保留草稿后录制新的一条。</p>
          {audio&&<p className="muted">录音时长：{audio.seconds} 秒 · 文件大小：{audio.blob.size.toLocaleString()} 字节</p>}
          <p role="status" aria-live="polite">{upload.busy?'正在核对并保存原录音，请稍候…':upload.feedback||'核对时使用原录音和原提交凭据，不会重新录制。'}</p>
          {audioStoreError&&<p role="alert">{audioStoreError}</p>}
          <button className="audio-action" disabled={upload.busy||movingAudio} onClick={()=>{if(audio)void retainOrRestore(audio);}}><Archive size={19} aria-hidden="true"/>{movingAudio?'正在保留草稿…':'保留此草稿，录制新一条'}</button>
          <p className="muted">原草稿及提交凭据仍保留在本机，可从“查看保留草稿”重新核对；不会自动重复下派。</p>
          <button className="formal-primary audio-action audio-action-primary" disabled={upload.busy||movingAudio} onClick={()=>{if(audio)void uploadDraft(audio);}}><RefreshCw size={19} aria-hidden="true"/>{upload.busy?'正在处理…':'核对并继续保存原录音'}</button>
          <p className="muted">关闭窗口会保留草稿。</p>
          {audio&&<AudioDraftDelete key={audio.createKey} disabled={upload.busy||movingAudio} onDelete={()=>removeLocalAudio(audio)}/>}
        </div>
      </div>
    </Popup>
    <Popup visible={!!sheetTarget} position={sheetTarget?.kind==='input'?'right':'bottom'} bodyClassName={sheetTarget?.kind==='input'?'compose-popup':'sheet-popup'} onMaskClick={back} destroyOnClose>
      {sheetTarget&&<div className="modal-shell"><div className="modal-head"><div><small>领导工作台</small><h2>{sheetTarget.kind==='recording'?'录音详情':sheetTarget.kind==='input'?'核对指令':'核对指令人员'}</h2></div><button className="icon-button" aria-label="关闭详情" onClick={back}><X size={21}/></button></div>
      {sheetTarget.kind==='input'?<Details key={sheetTarget.id} target={sheetTarget} {...{api,config,session,tick,refresh,open}}/>:
      <div className="modal-content"><Details key={sheetTarget.kind+sheetTarget.id} target={sheetTarget} {...{api,config,session,tick,refresh,open}} onClose={doBack}/></div>}</div>}
    </Popup>
    <Popup visible={appearanceOpen} position="bottom" bodyClassName="sheet-popup" onMaskClick={()=>setAppearanceOpen(false)} destroyOnClose>
      <div className="modal-shell"><div className="modal-head"><div><small>偏好与帮助</small><h2>外观</h2></div><button className="icon-button" aria-label="关闭外观" onClick={()=>setAppearanceOpen(false)}><X size={21}/></button></div>
        <div className="modal-content"><fieldset className="formal-theme-choices"><legend className="sr-only">主题偏好</legend>
          {(Object.keys(themeLabels) as ThemePreference[]).map(value=><label key={value}>
            <input type="radio" name="leader-theme" value={value} checked={preference===value} onChange={()=>chooseTheme(value)}/><span>{themeLabels[value]}</span>
          </label>)}
        </fieldset></div>
      </div>
    </Popup>
    <Popup visible={accessHelp} position="bottom" bodyClassName="sheet-popup" onMaskClick={()=>setAccessHelp(false)} destroyOnClose>
      <div className="modal-shell"><div className="modal-head"><div><small>领导工作台</small><h2>账号与访问状态</h2></div><button className="icon-button" aria-label="关闭账号与访问状态" onClick={()=>setAccessHelp(false)}><X size={21}/></button></div>
        <div className="modal-content"><div className="person-profile"><span className="avatar self">{badge}</span><h2>{name}</h2><p>{session.user.department}</p></div>
          <div className="permission-list"><span>登录身份<b>已认证的领导账号</b></span><span>事项可见范围<b>当前领导创建的记录</b></span><span>文字指令<b>{canText?'已开放':'未开放'}</b></span><span>浏览器录音<b>{canRecord?'已开放':'未开放'}</b></span>
            <span>组织目录<b>{config.scope?.assignment==='counterpart_only'?'限授权成员':'打开团队页查看当前状态'}</b></span><span>员工入口<b>{'已合并至当前工作台'}</b></span></div>
        </div></div>
    </Popup>
    <Popup visible={recordHelp} position="bottom" bodyClassName="sheet-popup" onMaskClick={()=>setRecordHelp(false)} destroyOnClose>
      <div className="modal-shell"><div className="modal-head"><div><small>领导工作台</small><h2>录音使用说明</h2></div><button className="icon-button" aria-label="关闭录音说明" onClick={()=>setRecordHelp(false)}><X size={21}/></button></div>
        <div className="modal-content help-copy"><p>按住说话，松开后保存原始音频。录音时向上移入取消区域，松开即可取消。</p><p>录音保存、转写和工作台处理是不同阶段。需要核对人员时，从录音详情继续。</p></div></div>
    </Popup>
    <Popup visible={filtersOpen} position="bottom" bodyClassName="sheet-popup" onMaskClick={()=>setFiltersOpen(false)} destroyOnClose>
      <div className="modal-shell"><div className="modal-head"><div><small>领导工作台</small><h2>筛选任务</h2></div><button className="icon-button" aria-label="关闭筛选" onClick={()=>setFiltersOpen(false)}><X size={21}/></button></div>
      <form className="modal-content formal-form" onSubmit={event=>{event.preventDefault();setFiltersOpen(false);applyTaskFilters(filterDraft,taskStatus);}}>
        <div className="field"><label>事项类型<select value={filterDraft.kind} onChange={e=>setFilterDraft({...filterDraft,kind:e.target.value})}><option value="all">全部</option>{['execution','report','confirmation'].map(value=><option key={value} value={value}>{kinds[value]}</option>)}</select></label></div>
        <div className="field"><label>关注<select value={filterDraft.attention} onChange={e=>setFilterDraft({...filterDraft,attention:e.target.value})}><option value="all">全部</option>{Object.entries(attentionLabels).slice(0,3).map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></label></div>
        <div className="field"><label>部门<input value={filterDraft.department} onChange={e=>setFilterDraft({...filterDraft,department:e.target.value})}/></label></div>
        <div className="field"><label>期限<select aria-label="期限" value={filterDraft.deadline} onChange={e=>setFilterDraft({...filterDraft,deadline:e.target.value})}><option value="all">全部期限</option><option value="none">无期限</option></select></label></div>
        <div className="field"><label>截止日期从<input type="date" value={filterDraft.from} onChange={e=>setFilterDraft({...filterDraft,from:e.target.value})}/></label></div>
        <div className="field"><label>截止日期到<input type="date" value={filterDraft.to} onChange={e=>setFilterDraft({...filterDraft,to:e.target.value})}/></label></div>
        <div className="button-row"><button type="button" className="text-button" onClick={()=>setFilterDraft(initialFilters)}>重置</button><button className="formal-primary">应用筛选</button></div>
      </form></div>
    </Popup>
    <Popup visible={compose} position="right" bodyClassName="compose-popup" onMaskClick={()=>guardLeave(()=>setCompose(false))} destroyOnClose>
      <div className="modal-shell"><header className="modal-head"><div><small>指令工作流</small><h2>新建指令</h2></div><button className="icon-button" aria-label="关闭文字指令" onClick={()=>guardLeave(()=>setCompose(false))}><X size={21}/></button></header>
        <div className="modal-content">
        {compose&&<TextDispatchCompose client={textDispatchClient} capability={config.text_dispatch??null} binding={session.actor_binding_sha256??''} onOpen={(kind,id)=>{setCompose(false);open({kind,id});refresh();}} onClose={()=>guardLeave(()=>setCompose(false))}/>}
        </div></div>
    </Popup>
  </div></EditorGuard.Provider>;
}
type DataProps = {api:FormalApi;tick:number;refresh:()=>void};
type OpenProps = DataProps & {open:(target:Target)=>void};
function Overview({board,refresh,go,open,chooseStatus,onCompose}:Pick<OpenProps,'open'|'refresh'> & {board:{value?:Awaited<ReturnType<typeof loadTrend>>;error?:string};go:(tab:Tab)=>void;chooseStatus:(status:string)=>void;onCompose?:()=>void}) {
  const [statsOpen,setStatsOpen]=useState(false);
  const value=board.value;
  const day=new Intl.DateTimeFormat('zh-CN',{month:'numeric',day:'numeric',timeZone:'Asia/Shanghai'});
  const days=Array.from({length:7},(_,index)=>({
    label:day.format(Date.now()-(6-index)*86400000),
    added:value?.createdKnown?value.days[index].created:null,
    done:value?.completedKnown?value.days[index].completed:null,
  }));
  const count=(status:string)=>value?.counts[status]??0;
  const labels={...boardStatuses};
  if(value&&Object.keys(value.counts).some(status=>!Object.hasOwn(labels,status)))labels.other='其他状态';
  const stats=[
    {name:'所有任务',value:value?.total??0,action:()=>chooseStatus('all')},
    {name:'需要关注',value:value?.attention??0,action:()=>go('attention')},
    {name:'待验收',value:count('awaiting_acceptance'),action:()=>chooseStatus('awaiting_acceptance')},
    {name:'已完成',value:count('completed'),action:()=>chooseStatus('completed')},
  ];
  return <>
    <details className="overview-disclosure" onToggle={e=>setStatsOpen(e.currentTarget.open)}><summary><span><strong>工作全貌</strong><small>{value?.total??'—'} 项任务 · {value?.attention??'—'} 项需要关注</small></span><span className="overview-toggle-label">{statsOpen?'收起统计':'查看统计'}</span></summary>    <OverviewScene {...{days,labels,stats}} partial={!value} caption={'授权工作台 · '+day.format(Date.now())} total={value?.total??0}
      count={status=>status==='other'?Object.entries(value?.counts??{}).filter(([key])=>!Object.hasOwn(boardStatuses,key)).reduce((total,[,n])=>total+n,0):count(status)}
      onStatus={status=>chooseStatus(status==='other'?'all':status)}/></details>
    {(board.error||value&&(!value.createdKnown||!value.completedKnown))&&<div className="error-banner" role="status">{board.error||'部分记录缺少可核对的时间，相关趋势待核实。'}<button onClick={refresh}>重新读取</button></div>}
    <div className="section-title"><h2>优先处理</h2><span>异常与待验收事项</span><button onClick={()=>go('attention')}>查看全部<ArrowRight size={14}/></button></div>
    <div className="priority-layout"><div><TaskRows items={[...(value?.priority??[])].sort((a,b)=>Number(b.attention?.includes('blocked'))-Number(a.attention?.includes('blocked'))).slice(0,3)} open={open}/></div>
      <aside><button className="voice-feature" disabled={!onCompose} onClick={onCompose}><span className="voice-feature-icon"><AudioLines size={26}/></span><h2>交代一件事。</h2><p>说出安排，查看识别和分派结果。<br/>有歧义的事项，留给你确认。</p><span className="voice-feature-link">新建文字指令<ArrowUpRight size={16}/></span></button>
        <div className="panel quick-links"><button onClick={()=>go('drafts')}><FileText size={18}/><span>待核对草稿</span><ChevronRight size={15}/></button><button onClick={()=>go('people')}><Users size={18}/><span>从成员发起安排</span><ChevronRight size={15}/></button><button onClick={()=>go('records')}><History size={18}/><span>录音与原始指令</span><ChevronRight size={15}/></button></div></aside></div>
  </>;
}
async function readNoDeadline(api:FormalApi,params:URLSearchParams,signal:AbortSignal) {
 const query=new URLSearchParams(params);query.set('no_due','true');query.set('page','1');query.set('page_size','100000');
 return (await listUnifiedTasks(api,query,signal)).items;
}
function Tasks({api,tick,refresh,search,open,filters,status,setStatus,counts,onFilter,taskView,setTaskView}:OpenProps & {taskView:{page:number;relationship:string};setTaskView:(update:(v:{page:number;relationship:string})=>{page:number;relationship:string})=>void;search:string;filters:TaskFilters;status:string;setStatus:(value:string)=>void;counts?:Record<string,number>;onFilter:()=>void}) {
  const {page,relationship}=taskView;
  const setPage=(page:number)=>setTaskView(v=>({...v,page}));
  const setRelationship=(relationship:string)=>setTaskView(v=>({...v,relationship}));
  const filterKey=JSON.stringify([search,status,filters]);
  const previousFilter=useRef(filterKey);
  useEffect(()=>{if(previousFilter.current!==filterKey){setPage(1);previousFilter.current=filterKey;}},[filterKey]);
  const countState=useLoad('scope-counts:'+relationship+':'+tick,signal=>listUnifiedTasks(api,new URLSearchParams({relationship,page_size:'100000'}),signal));
  const scopeCounts=countState.value?.items.reduce<Record<string,number>>((out,t)=>{out[t.status]=(out[t.status]??0)+1;return out;},{});
  const params=new URLSearchParams({q:search,page:String(page),page_size:'20',kind:filters.kind,status,attention:filters.attention});
  params.set('relationship',relationship);
  if(filters.department)params.set('department',filters.department);
  if(filters.from)params.set('due_from',filters.from);
  if(filters.to)params.set('due_to',filters.to);
  const state=useLoad(params.toString()+':'+filters.deadline+':'+tick,async signal=>{
    if(filters.deadline!=='none')return listUnifiedTasks(api,params,signal);
    const items=await readNoDeadline(api,params,signal);
    return {items:items.slice((page-1)*20,page*20),total:items.length,page,page_size:20};
  });
  return <>
    <div className="record-tabs unified-scope" aria-label="任务范围">{[['all','与我有关'],['received','我收到的'],['sent','我发出的']].map(([id,label])=><button key={id} className={relationship===id?'active':''} aria-pressed={relationship===id} onClick={()=>{setRelationship(id);setPage(1);}}>{label}</button>)}</div>
    <div className="status-cards">{Object.entries(boardStatuses).slice(0,4).map(([key,label])=><button key={key} aria-pressed={status===key} className={status===key?'active':''} onClick={()=>setStatus(status===key?'all':key)}><span>{label}</span><strong>{scopeCounts?scopeCounts[key]??0:'—'}</strong></button>)}</div>
    <div className="list-tools unified-task-tools"><span>{state.value?state.value.total+' 项符合条件':'正在读取授权事项'}</span>
      <select aria-label="其他任务状态" value={status} onChange={event=>setStatus(event.target.value)}><option value="all">所有状态</option><option value="pending_reply">待回复</option>{Object.entries(boardStatuses).map(([key,label])=><option key={key} value={key}>{label}</option>)}</select>
      <button className="icon-button" aria-label="刷新任务列表" onClick={refresh}><RefreshCw size={16}/></button>
      <button className="icon-button" aria-label="打开任务筛选" onClick={onFilter}><SlidersHorizontal size={16}/></button>
    </div>{search&&<p className="subnote">搜索结果「{search}」</p>}
    <Read state={state} retry={refresh}>{data=><><TaskRows items={data.items} open={open}/><Pager data={data} onPage={setPage}/></>}</Read>
  </>;
}
const attentionCards=[['blocked','受阻'],['overdue','逾期'],['due_soon','临期'],['review','待验收']] as const;
function Attention({api,tick,refresh,open,board}:OpenProps & {board:{value?:Awaited<ReturnType<typeof loadTrend>>;error?:string}}) {
  const [selected,setSelected]=useState('all');
  const state=useLoad('attention'+tick,async signal=>{const [all,attention]=await Promise.all([allUnifiedTasks(api,signal),api.api<List<Task>>(leader+'/attention',undefined,{signal})]);return {items:[...all.filter(t=>t.attention?.length||t.status==='awaiting_acceptance'&&(t.relationship!=='received'||t.sent_by_me)),...attention.items.filter(t=>t.kind==='draft')]};});
  const matches=(task:Task,filter:string)=>filter==='review'?task.status==='awaiting_acceptance':task.attention?.includes(filter);
  return <>
    <div className="attention-cards">{attentionCards.map(([key,label])=><button key={key} className={selected===key?'active':''} aria-pressed={selected===key} onClick={()=>setSelected(selected===key?'all':key)}><span>{label}</span><strong>{board.value?board.value.priority.filter(task=>matches(task,key)).length:'—'}</strong></button>)}</div>
    {board.error&&<p role="status" className="subnote">完整任务统计待核对。</p>}
    <Read state={state} retry={refresh}>{data=>{
      const authorized=data.items.filter(task=>task.kind!=='draft');
      const items=selected==='all'?[...authorized,...data.items.filter(task=>task.kind==='draft')]:authorized.filter(task=>matches(task,selected));
      return <><p className="subnote">{board.value?`共 ${items.length} 项 · 各标签可交叉`:'显示当前可读记录，统计待核对'}</p><TaskRows {...{items,open}}/></>;
    }}</Read>
  </>;
}
type HistoryEvent=Event & {resource_id:string;resource_kind:string;action_id?:string;metadata?:Record<string,unknown>};
function HistoryList({api,tick,refresh,open}:OpenProps) {
  const [page,setPage]=useState(1);
  const state=useLoad('history'+tick+':'+page,signal=>api.api<Page<HistoryEvent>>(leader+'/history?page_size=20&page='+page,undefined,{signal}));
  return <Read state={state} retry={refresh}>{data=><>{data.items.length===0?<Empty/>:<div className="panel history-list">{data.items.map((item,i)=>{
    const kind=item.resource_kind==='input'?'input':['task','task_request'].includes(item.resource_kind)?'task':null;
    return <button key={item.id||i} disabled={!kind} onClick={()=>kind&&open({kind,id:item.resource_id})}><span className="timeline-dot"/><div><strong>{item.event}</strong><small>{fmt(item.created_at)} · {item.resource_id}</small></div>{kind&&<ChevronRight aria-hidden="true" size={16}/>}</button>;
  })}</div>}<Pager data={data} onPage={setPage}/></>}</Read>;
}
function Details({target,api,config,session,tick,refresh,open,reviewOpen=false,supplementOpen=false,onClose,onSettled}:OpenProps & {target:Target;config:Config;session:Session;reviewOpen?:boolean;supplementOpen?:boolean;onClose?:()=>void;onSettled?:()=>void}) {
  if (target.kind==='task') return <TaskDetail id={target.id} {...{api,session,refresh,open,reviewOpen,supplementOpen,onClose,onSettled}}/>;
  if (target.kind==='recording') return <RecordingDetail id={target.id} {...{api,config,session,tick,refresh,open,onClose}}/>;
  if (target.kind==='input') return <InputDetail id={target.id} {...{api,session,config,refresh,open}}/>;
  return <PersonSelection id={target.id} {...{api,refresh,open}}/>;
}
createRoot(document.getElementById('root')!).render(<UIErrorBoundary><App/></UIErrorBoundary>);
