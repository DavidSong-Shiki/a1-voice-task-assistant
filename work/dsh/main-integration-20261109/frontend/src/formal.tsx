/**
 * Mounts the authenticated workbench and coordinates navigation, editors, and recording flows.
 * Uses FormalApi for scoped requests and lazy-loads detail and dispatch views.
 * Preserve editor leave guards, persisted recording intents, and explicit capability checks.
 */
import './compat';
import {EmployeeOverview} from './EmployeeOverview';
import {filterUnifiedTasks,allUnifiedTasks,listArchivePrompts,listUnifiedScope,listUnifiedHistoryPage,mergeUnifiedTasks,type ArchivePrompt,type HistoryCursor} from './unified-api';
import {ArchivePromptSheet} from './archive-prompt';
import {Suspense,lazy,useCallback,useEffect,useLayoutEffect,useMemo,useRef,useState,type FormEvent,type MouseEvent,type ReactNode} from 'react';
import {Button,Toast} from 'antd-mobile';
import {createRoot} from 'react-dom/client';
import {Activity,Archive,ArrowLeft,ArrowRight,ArrowUpRight,AudioLines,Bell,ChevronDown,ChevronLeft,ChevronRight,Download,FileText,History,Info,ListTodo,LogOut,Menu,MessageSquare,MessageSquareWarning,Moon,Plus,RefreshCw,Search,Settings2,ShieldCheck,SlidersHorizontal,Sun,TriangleAlert,Users,X} from 'lucide-react';
import {createPersonalLoginFlow,loginAvailability,loadSDK,preloadLoginSDK,readBootstrap} from './baseline/personal-auth.js';
import {parseTaskLink} from './baseline/task-link.js';
import {ApiError,scope,personAttemptScope,clearPersonAttempts,isMember,scopedDirectory,FormalApi,leader,idPath,type Config,type Session} from './formal-api';
import {Empty,Pager,Read,TaskRows,attentionLabels,errorMessage,fmt,kinds,useLoad,useMutation,useRevision,type Event,type List,type Page,type Target,type Task} from './formal-data';
import type {AudioDraft} from './formal-features';
import {TextDispatchClient} from './text-dispatch/client';
import {HoldRecorder} from './Recorder';
import {nativeRecordingAvailable,prepareNative} from './native-recorder';
import {RecentRecordingSheet} from './recent-recording-sheet';
import {AudioDraftDelete} from './AudioDraftDelete';
import {audioDraft,listAudioArchives,moveAudioDraft,deleteAudioDraft} from './audio-drafts';
import {Popup} from './AccessiblePopup';
import {loadTrend,currentWeekDates} from './formal-trend';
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
import './controls.css';
import {UnifiedProfile} from './unified-profile';

const Feedback=lazy(/** Load the deferred workbench component when React requests it. */ ()=>import('./feedback'));
const NativeAudioProbe=lazy(/** Load the deferred workbench component when React requests it. */ ()=>import('./native-audio-probe'));
const TaskDetail=lazy(/** Load the deferred workbench component when React requests it. */ ()=>import('./formal-features').then(/** Apply the asynchronous result to its current owner. */ m=>({default:m.TaskDetail})));
const PersonSelection=lazy(/** Load the deferred workbench component when React requests it. */ ()=>import('./formal-features').then(/** Apply the asynchronous result to its current owner. */ m=>({default:m.PersonSelection})));
const Messages=lazy(/** Load the deferred workbench component when React requests it. */ ()=>import('./formal-features').then(/** Apply the asynchronous result to its current owner. */ m=>({default:m.Messages})));
const Directory=lazy(/** Load the deferred workbench component when React requests it. */ ()=>import('./formal-features').then(/** Apply the asynchronous result to its current owner. */ m=>({default:m.Directory})));
const Notifications=lazy(/** Load the deferred workbench component when React requests it. */ ()=>import('./formal-features').then(/** Apply the asynchronous result to its current owner. */ m=>({default:m.Notifications})));
const RecordingList=lazy(/** Load the deferred workbench component when React requests it. */ ()=>import('./formal-features').then(/** Apply the asynchronous result to its current owner. */ m=>({default:m.RecordingList})));
const RecordingDetail=lazy(/** Load the deferred workbench component when React requests it. */ ()=>import('./formal-features').then(/** Apply the asynchronous result to its current owner. */ m=>({default:m.RecordingDetail})));
const InputDetail=lazy(/** Load the deferred workbench component when React requests it. */ ()=>import('./formal-features').then(/** Apply the asynchronous result to its current owner. */ m=>({default:m.InputDetail})));
const DraftList=lazy(/** Load the deferred workbench component when React requests it. */ ()=>import('./formal-features').then(/** Apply the asynchronous result to its current owner. */ m=>({default:m.DraftList})));
const TextDispatchCompose=lazy(/** Load the deferred workbench component when React requests it. */ ()=>import('./text-dispatch/TextDispatchCompose').then(/** Apply the asynchronous result to its current owner. */ m=>({default:m.TextDispatchCompose})));

// A task deep link needs the detail chunk immediately; start it alongside the first auth RTT.
if(typeof location!=='undefined'&&new URLSearchParams(location.search).get('task_id'))void import('./formal-features');

const boardStatuses:Record<string,string>={open:'待处理',in_progress:'进行中',awaiting_acceptance:'待验收',completed:'已完成',returned:'已退回',deferred:'已延期'};
const tabs = {
  overview:['工作概览',Activity],tasks:['所有任务',ListTodo],attention:['需要关注',TriangleAlert],
  messages:['任务消息',MessageSquare],records:['录音指令',AudioLines],people:['团队成员',Users],
  drafts:['指令草稿',FileText],history:['下派历史',History],notifications:['工作台提醒',Bell],more:['更多',Menu],
} as const;
type Tab = keyof typeof tabs;
/** Read an allowed tab from the URL hash, defaulting to the overview. */
function pageFromHash():Tab {
  const page=new URLSearchParams(location.hash.slice(1)).get('page');
  return page&&Object.hasOwn(tabs,page)?page as Tab:'overview';
}
/** Handle primary clicks with client navigation while preserving modified link clicks. */
function navigateLink(event:MouseEvent<HTMLAnchorElement>,navigate:()=>void) {
  if(event.defaultPrevented||event.button!==0||event.metaKey||event.ctrlKey||event.shiftKey||event.altKey)return;
  event.preventDefault();navigate();
}
/** Return whether the tab owns local search results. */
const usesLocalSearch=(tab:Tab)=>tab==='records'||tab==='notifications'||tab==='messages';
/** Return whether the tab belongs to recording-related navigation. */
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
/** Own login, session invalidation, logout, and mounting of the authenticated workbench. */
function App() {
  const [owner,setOwner] = useState<WorkspaceIdentity|null>(null);
  const [login,setLogin] = useState<LoginState>({busy:true});
  const [logoutError,setLogoutError] = useState('');
  const flow = useRef<{prepare:()=>Promise<void>; login:()=>Promise<void>; suppress:()=>void}>();
  const ownerRef = useRef<FormalApi>();
  const logoutLock = useRef(false);
  const appearance=useFormalTheme();
  useEffect(/** Manage this component effect and its lifecycle cleanup. */ () => {
    const bootstrap = new FormalApi();
    const loginFlow = createPersonalLoginFlow({
      readConfig:/** Read login configuration for the read config handler. */ ()=>readBootstrap(bootstrap.request),
      preload:/** Preload the DingTalk SDK for the preload handler. */ ()=>preloadLoginSDK(document),
      load:/** Load the DingTalk SDK for the load handler. */ ()=>loadSDK(document),
      exchange:/** Perform the scoped API request for the exchange handler. */ (body:unknown)=>bootstrap.api('/api/v1/auth/dingtalk',body),
      availability:/** Check login availability for the availability handler. */ (config:unknown)=>loginAvailability(config,{protocol:location.protocol,userAgent:navigator.userAgent}),
      storage:sessionStorage, onState:setLogin,
      enter:/** Enter the workspace only while this login attempt still owns the session. */ async (current:()=>boolean, onWorkspace:()=>void) => {
        const identity = await bootstrap.enter(onWorkspace);
        if (!current() || !bootstrap.current) return;
        const api = new FormalApi(/** Invalidate the owned session when its API reports expiration. */ () => {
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
    return /** Close the active resource during lifecycle cleanup. */ () => {bootstrap.close();ownerRef.current?.close();};
  },[]);
  /** Verify server logout before clearing account state and suppressing automatic login. */
  async function logout() {
    if (!owner || logoutLock.current) return;
    logoutLock.current=true;
    setLogoutError('');
    try {
      const result = await owner.api.api<{state:string}>('/api/v1/auth/logout',{});
      if (result.state !== 'logged_out') throw Error('退出结果待核对');
      clearPersonAttempts();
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
      {login.canRetry&&!login.busy&&<button className="formal-primary" onClick={/** Apply the click interaction to the current view. */ ()=>void flow.current?.login()}>在钉钉登录</button>}
    </section>
  </main>;
  return <Workspace {...owner} {...appearance} logout={/** Apply the logout interaction to the current view. */ ()=>void logout()} logoutError={logoutError}/>;
}
const themeLabels:Record<ThemePreference,string>={system:'跟随系统',light:'浅色',dark:'深色'};
/** Coordinate authenticated navigation, capabilities, editors, and recording drafts. */
function Workspace({api,session,config,theme,preference,chooseTheme,logout,logoutError}:WorkspaceIdentity & ReturnType<typeof useFormalTheme> & {logout:()=>void;logoutError:string}) {
  const member=isMember(session);
  useInputMode();
  useEffect(/** Keep component state and browser resources synchronized; synchronize browser state. */ ()=>{
    const viewport=window.visualViewport;
    if(!viewport)return;
    const root=document.documentElement;
    /** Update viewport CSS measurements only when the visual viewport is not zoomed. */
    const sync=()=>{
      if(viewport.scale!==1)return;
      root.style.setProperty('--a1-viewport-height',viewport.height+'px');
      root.style.setProperty('--a1-viewport-top',viewport.offsetTop+'px');
      root.style.setProperty('--a1-viewport-bottom',Math.max(0,innerHeight-viewport.height-viewport.offsetTop)+'px');
    };
    sync();viewport.addEventListener('resize',sync);viewport.addEventListener('scroll',sync);
    return /** Remove registered browser listeners during lifecycle cleanup. */ ()=>{viewport.removeEventListener('resize',sync);viewport.removeEventListener('scroll',sync);
      for(const key of ['height','top','bottom'])root.style.removeProperty('--a1-viewport-'+key);};
  },[]);
  const main = useRef<HTMLDivElement>(null);
  const editors=useRef(new Set<()=>{dirty:boolean;busy:boolean;error:boolean}>());
  const registerEditor=useCallback(/** Register the editor state reader and return its removal callback. */ (state:()=>{dirty:boolean;busy:boolean;error:boolean})=>{
    editors.current.add(state);return /** Remove effect resources and restore temporary browser state. */ ()=>{editors.current.delete(state);};
  },[]);
  const confirming=useRef(false);
  const [leaveNotice,setLeaveNotice]=useState('');
  /** Allow navigation only after writes and unsaved editor state permit leaving. */
  function guardLeave(action:()=>void) {
    const states=[...editors.current].map(/** Transform this item into the corresponding view or data value. */ read=>read());
    if(confirming.current)return;
    // Busy editors must finish before leaving; failed persistence can leave the sole draft in memory.
    if(states.some(/** Detect an item that meets the blocking or selection condition. */ state=>state.busy)){setLeaveNotice('正在保存，请等待处理结束后再离开。');return;}
    // Busy editors must finish before leaving; failed persistence can leave the sole draft in memory.
    if(states.some(/** Detect an item that meets the blocking or selection condition. */ state=>state.dirty&&state.error)){setLeaveNotice('草稿尚未安全保存，请保持页面打开，先复制填写内容或恢复浏览器存储。');return;}
    setLeaveNotice('');
    if(!states.some(/** Detect an item that meets the blocking or selection condition. */ state=>state.dirty)){action();return;}
    confirming.current=true;
    void askToLeave().then(/** Apply the asynchronous result to its current owner. */ leave=>{if(leave)action();}).finally(/** Release the operation guard after completion. */ ()=>{confirming.current=false;});
  }
  useEffect(/** Manage this component effect and its lifecycle cleanup. */ ()=>{
    /** Request a browser leave warning when an editor is dirty or busy. */
    const beforeUnload=(event:BeforeUnloadEvent)=>{
      if([...editors.current].some(/** Detect an item that meets the blocking or selection condition. */ read=>{const state=read();return state.dirty||state.busy;})){
        event.preventDefault();event.returnValue='';
      }
    };
    window.addEventListener('beforeunload',beforeUnload);
    return /** Remove registered browser listeners during lifecycle cleanup. */ ()=>window.removeEventListener('beforeunload',beforeUnload);
  },[]);

  const [initialTarget] = useState<Target|null>(/** Validate the task deep link for the initial component value. */ () => {
    try {const id=parseTaskLink(location.search);return id?{kind:'task',id}:null;}catch{return null;}
  });
  const [linkError,setLinkError] = useState(/** Validate the task deep link for the initial component value. */ () => {try {parseTaskLink(location.search);return '';}catch{return '任务链接格式无效';}});
  const [compose,setCompose] = useState(false);
  const [query,setQuery] = useState('');
  const [taskStatus,setTaskStatus]=useState('all');
  const [taskView,setTaskView]=useState({page:1,relationship:'all',scope:'active' as 'active'|'history'});
  const taskReturn=useRef<{search:string;scroll:number}>();
  const [expanded,setExpanded]=useState(false);
  const [filtersOpen,setFiltersOpen]=useState(false);
  const [filters,setFilters]=useState(initialFilters);
  const [filterDraft,setFilterDraft]=useState(initialFilters);
  const searchTimer=useRef<number>();
  useEffect(/** Manage this component effect and its lifecycle cleanup. */ ()=>/** Clear the outstanding timer during lifecycle cleanup. */ ()=>clearTimeout(searchTimer.current),[]);
  const [recordHelp,setRecordHelp]=useState(false);
  const [accessHelp,setAccessHelp]=useState(false);
  const [feedbackOpen,setFeedbackOpen]=useState(/** Compute the initial component value without issuing a submission. */ ()=>new URLSearchParams(location.search).get('feedback')==='1');
  const [appearanceOpen,setAppearanceOpen]=useState(false);
  const navigation=useFormalHistory<Tab>({tab:pageFromHash(),target:initialTarget,fromMore:false,search:''},main,session.actor_binding_sha256??'');
  const {tab,target,fromMore,search,filterState}=navigation.route;
  useEffect(/** Keep component state and browser resources synchronized; update task status state. */ ()=>{
    if(!filterState||typeof filterState!=='object')return;
    const saved=filterState as Partial<TaskFilters>&{status?:string};
    setTaskStatus(typeof saved.status==='string'&&(Object.hasOwn(boardStatuses,saved.status)||saved.status==='pending_reply')?saved.status:'all');
    setFilters(Object.fromEntries(Object.entries(initialFilters).map(/** Transform this item into the corresponding view or data value. */ ([key,value])=>[key,typeof saved[key as keyof TaskFilters]==='string'?saved[key as keyof TaskFilters]:value])) as TaskFilters);
  },[filterState]);

  useEffect(/** Keep component state and browser resources synchronized; update compose state. */ ()=>{setCompose(false);setFiltersOpen(false);setRecordHelp(false);setAccessHelp(false);setAppearanceOpen(false);setQuery(navigation.route.search);},[navigation.route]);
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
  const board=useLoad('board'+tick,/** Read overview metrics for the current load revision. */ signal=>loadTrend(api,signal));
  const unread=useLoad('unread'+tick,/** Resolve the pending promise for the current load revision. */ signal=>{
    if(session.features?.internal_attention_notifications!==true||config.features?.internal_attention_notifications!==true)return Promise.resolve({unread_count:0});
    return api.api<{unread_count:number}>(leader+'/notifications?limit=1',undefined,{signal});
  });
  const [detailRefresh,setDetailRefresh]=useState(0);
  const [employeesExpanded,setEmployeesExpanded]=useState(false);
  const upload = useMutation();
  const [recentRecordingId,setRecentRecordingId]=useState<string|null>(null);
  const [nativeReady,setNativeReady]=useState(false);
  const [nativeUploading,setNativeUploading]=useState(false);
  useEffect(/** Keep component state and browser resources synchronized; update native ready state. */ ()=>{
    let alive=true;setNativeReady(false);
    if(nativeRecordingAvailable())void prepareNative(api).then(/** Update native ready state after the asynchronous result arrives. */ ()=>{if(alive&&api.current)setNativeReady(true);}).catch(/** Leave the optional preparation failure contained for later recovery. */ ()=>{});
    return/** Remove effect resources and restore temporary browser state. */ ()=>{alive=false;};
  },[api]);
  // Both the authenticated session and workspace configuration must enable a write feature.
  const canText = session.features?.manual_text===true && config.features?.manual_text===true;
  const textDispatchClient = useMemo(/** Create the memoized value for the current dependency set. */ () => new TextDispatchClient(api.api), [api]);
  const canRecord = session.features?.recording===true && config.features?.recording===true &&
    session.features?.audio_upload===true && config.features?.audio_upload===true && session.features?.browser_recording===true && config.features?.browser_recording===true;
  useEffect(/** Keep component state and browser resources synchronized; update audio ready state. */ ()=>{
    if(!canRecord)return;
    let alive=true;
    setAudioReady(false);setAudioStoreError('');
    const timer=window.setTimeout(/** Update audio store error state when the scheduled callback runs. */ ()=>{if(alive&&api.current){alive=false;setAudioStoreError('读取录音草稿超时，原草稿不会被清除。请重新读取后再录音。');}},15000);
    Promise.all([audioDraft(binding,'read'),listAudioArchives(binding)]).then(/** Clear the outstanding timer after the asynchronous result arrives. */ ([draft,retained])=>{if(alive&&api.current){clearTimeout(timer);setAudio(draft);setRetainedAudio(retained);setAudioReady(true);}})
      .catch(/** Clear the outstanding timer when the operation rejects. */ ()=>{if(alive&&api.current){clearTimeout(timer);setAudioStoreError('暂时无法读取本机录音草稿，原草稿不会被清除。请重新读取后再录音。');}});
    return /** Clear the outstanding timer during lifecycle cleanup. */ ()=>{alive=false;clearTimeout(timer);};
  },[api,binding,canRecord,audioReadAttempt]);
  const active = tab === 'more' || fromMore ? 'more' : tab;
  const [nativeAudioOpen,setNativeAudioOpen]=useState(false);
  const [adminAccess,setAdminAccess]=useState<'checking'|'allowed'|'denied'>(/** Compute the initial component value without issuing a submission. */ ()=>session.capabilities?.can_open_admin===true?'allowed':'denied');
  useLayoutEffect(/** Keep component state and browser resources synchronized; update admin access state. */ ()=>{
    if(tab!=='more')return;
    let disposed=false;
    const controller=new AbortController();
    setAdminAccess('checking');
    const timer=window.setTimeout(/** Abort the outstanding request when the scheduled callback runs. */ ()=>controller.abort(),15000);
    api.api<{capabilities?:{can_open_admin?:boolean}}>('/api/v1/auth/session',undefined,{signal:controller.signal})
      .then(/** Update admin access state after the asynchronous result arrives. */ value=>{if(!disposed)setAdminAccess(value?.capabilities?.can_open_admin===true?'allowed':'denied');})
      .catch(/** Update admin access state when the operation rejects. */ ()=>{if(!disposed)setAdminAccess('denied');})
      .finally(/** Clear the outstanding timer after either success or failure. */ ()=>clearTimeout(timer));
    return/** Clear the outstanding timer during lifecycle cleanup. */ ()=>{disposed=true;clearTimeout(timer);controller.abort();};
  },[api,tab]);
  useScrollSearch(main,tab+':'+(target?.id??''));
  /** Navigate to a page and reset transient controls while retaining return context. */
  function go(next:Tab,from=false,nextSearch=next===tab||recordingArea(next)&&recordingArea(tab)?search:'') {
    clearTimeout(searchTimer.current);setLinkError('');setCompose(false);
    if(tab==='tasks'&&!target)taskReturn.current={search,scroll:main.current?.scrollTop??0};
    const saved=next==='tasks'&&tab!=='tasks'?taskReturn.current:undefined;
    navigation.navigate({tab:next,target:null,fromMore:from,search:saved?.search??nextSearch,filterState:{...filters,status:taskStatus}},false,saved?.scroll??0);
  }
  /** Navigate to the target resource while retaining search and filters. */
  function open(next:Target, page=tab) {
    if(next.kind==='push')page='messages';
    if(next.kind==='employee')page='people';
    clearTimeout(searchTimer.current);setCompose(false);
    navigation.navigate({tab:page,target:next,fromMore:page===tab&&fromMore,search,filterState:{...filters,status:taskStatus}});
  }
  /** Return through navigation history while honoring the entrypoint leave constraints. */
  function back() {guardLeave(doBack);}
  /** Close the topmost sheet before falling back to route history or the overview. */
  function doBack() {
    if (appearanceOpen) {setAppearanceOpen(false);return;}
    if (filtersOpen) {setFiltersOpen(false);return;}
    if (feedbackOpen) {setFeedbackOpen(false);return;}
    if (accessHelp) {setAccessHelp(false);return;}
    if (recordHelp) {setRecordHelp(false);return;}
    if (audioHelp) {setAudioHelp(false);return;}
    if (compose) {setCompose(false);return;}
    if (navigation.back()) return;
    if (target) go(tab,fromMore);
    else if (fromMore) go('more');
    else go('overview');
  }
  useEdgeBack(back,Boolean(audioHelp || compose || appearanceOpen || recordHelp || accessHelp || feedbackOpen || filtersOpen || target || tab!=='overview'));
  /** Apply local search or navigate to task results with status reset. */
  function applySearch(value:string) {
    clearTimeout(searchTimer.current);
    if(usesLocalSearch(tab)){
      navigation.navigate({tab,target:null,fromMore,search:value.trim()},!target);
      return;
    }
    setTaskStatus('all');
    navigation.navigate({tab:'tasks',target:null,fromMore:false,search:value.trim(),filterState:{...filters,status:'all'}},tab==='tasks'&&!target);
  }
  /** Submit search through the editor leave guard. */
  function submitSearch(event:FormEvent) {
    event.preventDefault();guardLeave(/** Run the scoped asynchronous operation for this caller. */ ()=>applySearch(query));
  }
  /** Open the filter sheet with a separate copy of applied filters. */
  function editFilters(){
    clearTimeout(searchTimer.current);
    setFilterDraft(filters);setFiltersOpen(true);
  }
  /** Persist and upload a recording draft under the audio move lock. */
  async function uploadDraft(draft:AudioDraft) {
    if(audioMoveLock.current)return;
    audioMoveLock.current=true;
    try{await upload.run(/** Persist the recovery record for the enclosing operation. */ async()=>{
      // Materialize a recovered IndexedDB Blob before replacing its stored record.
      // WebKit may otherwise invalidate the file backing the original Blob.
      const bytes=await draft.blob.arrayBuffer();
      if(bytes.byteLength!==draft.blob.size)throw Error('原音频暂时无法完整读取，草稿仍保留，请稍后再核对。');
      draft.blob=new Blob([bytes],{type:draft.blob.type});
      /** Save the account-bound audio draft before continuing its upload. */
      const persist=async()=>{await audioDraft(binding,'write',draft);};
      await persist();
      const {saveAudio}=await import('./formal-features');
      const id=await saveAudio(api,config,draft,persist);
      if (!api.current) return;
      await audioDraft(binding,'delete');
      if (!api.current) return;
      setAudio(null);setAudioHelp(false);setRecentRecordingId(id);refresh();
    });}finally{audioMoveLock.current=false;}
  }
  /** Move a recording between the active draft and retained archives under one lock. */
  async function retainOrRestore(draft:AudioDraft,key?:string) {
    if(audioMoveLock.current||upload.busy)return;
    audioMoveLock.current=true;setMovingAudio(true);setAudioStoreError('');
    try{
      await moveAudioDraft(binding,draft,key);
      if(!api.current)return;
      setAudio(key?draft:null);setAudioHelp(!!key);setRetainedOpen(false);
      setAudioReadAttempt(/** Compute the next audio read attempt state from the previous value. */ n=>n+1);
    }catch(error){if(api.current)setAudioStoreError(errorMessage(error));}
    finally{audioMoveLock.current=false;setMovingAudio(false);}
  }
  /** Delete local audio while preventing concurrent recording operations. */
  async function removeLocalAudio(draft:AudioDraft,key?:string) {
    if(audioMoveLock.current||upload.busy)throw Error('正在处理录音，请稍后再试。');
    audioMoveLock.current=true;setMovingAudio(true);
    try{
      await deleteAudioDraft(binding,draft,key);
      if(!api.current)return;
      if(key)setRetainedAudio(/** Compute the next retained audio state from the previous value. */ rows=>rows.filter(/** Keep items satisfying this view or operation predicate. */ row=>row.key!==key));
      else{setAudio(null);setAudioHelp(false);}
      setAudioStoreError('');
    }finally{audioMoveLock.current=false;setMovingAudio(false);}
  }
  /** Create stable request keys for captured browser audio and start its saved upload. */
  function handleAudio(blob:Blob,seconds:number) {
    if (!audioReady || audio || movingAudio || upload.busy || !api.current) return;
    const draft={blob,seconds,createdAt:new Date().toISOString(),createKey:crypto.randomUUID(),uploadKey:crypto.randomUUID()};
    setAudio(draft);
    void uploadDraft(draft);
  }
  /** Save DingTalk media while preventing overlapping recording operations. */
  function handleNative(mediaId:string,seconds:number) {
    if(!audioReady||audio||movingAudio||upload.busy||audioMoveLock.current||!api.current)return;
    audioMoveLock.current=true;setNativeUploading(true);
    void upload.run(/** Navigate to the selected page for the enclosing operation. */ async()=>{
      try{
        const {saveNativeAudio}=await import('./formal-features');
        const id=await saveNativeAudio(api,{mediaId,seconds,createKey:crypto.randomUUID(),uploadKey:crypto.randomUUID()});
        if(!api.current)return;
        setRecentRecordingId(id);refresh();
      }catch(error){
        if(api.current)Toast.show({content:error instanceof ApiError&&error.code==='NATIVE_AUDIO_DOWNLOAD_FAILED'?'录音上传失败，请重新录一次':errorMessage(error),duration:3500});
        throw error;
      }
    }).finally(/** Update native uploading state after either success or failure. */ ()=>{audioMoveLock.current=false;setNativeUploading(false);});
  }
  useSurfaceMotion('#main-content',tab+':'+(target?.id??''));
  const badge='我';
  const name=session.user.name||(member?'成员':'领导');
  const hour=new Date().getHours();
  const greeting=hour<6?'夜深了':hour<12?'上午好':hour<18?'下午好':'晚上好';
  const sheetTarget=target?.kind==='recording'||target?.kind==='person'?target:null;
  const employeeId=tab==='people'&&target?.kind==='employee'?target.id:undefined;
  const inlineTarget=target&&!sheetTarget&&!employeeId&&target.kind!=='push'?(['review','supplement'].includes(target.kind)?{kind:'task' as const,id:target.id}:target):null;
  const title=employeeId?(member?'成员任务':'员工任务'):inlineTarget?.kind==='task'?'任务详情':inlineTarget?.kind==='input'?'精确下派':member?(tab==='tasks'?'我的任务':tab==='overview'?'我的工作':tabs[tab][0]):tabs[tab][0];
  const prompts=useLoad('archive-prompts:'+tick,/** Read the scoped resource for this load revision. */ signal=>listArchivePrompts(api,signal,50));
  const [promptOpen,setPromptOpen]=useState(false);
  const [promptDismissedKey,setPromptDismissedKey]=useState('');
  const [promptList,setPromptList]=useState<ArchivePrompt[]>([]);
  const [promptSingle,setPromptSingle]=useState(false);
  const promptItems=prompts.value?.items??[];
  const promptKey=promptItems.map(/** Transform this item into the corresponding view or data value. */ item=>item.id).join('|');
  const promptBlocked=Boolean(target||compose||recordHelp||accessHelp||feedbackOpen||appearanceOpen||audioHelp||retainedOpen||filtersOpen||sheetTarget||employeeId||audio||movingAudio||upload.busy);
  useEffect(/** Keep component state and browser resources synchronized; update prompt list state. */ ()=>{
    if(!promptKey||promptBlocked||promptOpen||promptDismissedKey===promptKey)return;
    if(document.documentElement.classList.contains('formal-recording-lock'))return;
    setPromptList(promptItems);
    setPromptSingle(promptItems.length===1);
    setPromptOpen(true);
  },[promptKey,promptBlocked,promptOpen,promptDismissedKey,prompts.value]);
  const date=new Date();
  /** Apply task filters and preserve them in the route state. */
  function applyTaskFilters(next:TaskFilters,status:string){
    setFilters(next);setTaskStatus(status);
    navigation.navigate({tab:'tasks',target:null,fromMore:false,search,filterState:{...next,status}},tab==='tasks'&&!target);
  }
  /** Apply a status while retaining the current task filters. */
  const chooseStatus=(status:string)=>applyTaskFilters(filters,status);
  const desktopTabs:Tab[]=['overview','tasks','attention','messages','people','drafts','history','records'];
  return <EditorGuard.Provider value={registerEditor}><div className="app formal"><a className="skip-link" href="#main-content">跳到主要内容</a>
    <aside className="sidebar"><div className="brand"><span>A1</span><div>语音任务助手<small>DASHBOARD</small></div></div>
      <nav aria-label="工作区导航">{desktopTabs.map(/** Render the corresponding list item with its own identity and controls. */ key=>{const [label,Icon]=tabs[key];return <div key={key}>
        <div className={'nav-item '+(tab===key&&!target?'active':'')}><a href={location.pathname+'#page='+key} onClick={/** Preserve normal link behavior during navigation for this click interaction. */ e=>navigateLink(e,/** Check editor state before leaving for the enclosing operation. */ ()=>guardLeave(/** Navigate to the selected page for the enclosing operation. */ ()=>go(key)))}><Icon size={18} aria-hidden="true"/><span>{label}</span></a>
          {key==='tasks'&&<button className="nav-expand" aria-label={expanded?'收起任务状态':'展开任务状态'} aria-expanded={expanded} onClick={/** Update expanded state for this click interaction. */ ()=>setExpanded(/** Compute the next expanded state from the previous value. */ value=>!value)}>{expanded?<ChevronDown size={13}/>:<ChevronLeft size={13}/>}</button>}
        </div>{key==='tasks'&&<div className={'soft-collapse '+(expanded?'is-open':'')} aria-hidden={!expanded}><div><div className="nav-sub">{Object.entries(boardStatuses).map(/** Render the corresponding list item with its own identity and controls. */ ([status,label])=><button key={status} tabIndex={expanded?0:-1} onClick={/** Apply the selected task status for this click interaction. */ ()=>chooseStatus(status)}>{label}</button>)}</div></div></div>}
      </div>;})}</nav>
      <div className="sidebar-footer"><button onClick={/** Navigate to the selected page for this click interaction. */ ()=>go('more')}><Settings2 size={18}/>账号与设置</button><button onClick={logout}><LogOut size={18}/>退出登录</button><small>V2 · 工作台</small></div>
    </aside>
    <div className="workspace"><header className="topbar">
      <div className="topline">
        {target||fromMore?<button className="icon-button" aria-label="返回原列表" onClick={back}><ArrowLeft size={21}/></button>:<button className="mobile-menu icon-button" aria-label="打开更多" onClick={/** Navigate to the selected page for this click interaction. */ ()=>go('more')}><Menu size={21}/></button>}
        <div className="greeting"><strong>{greeting}，{name}</strong><span>今天的安排，都在这里。</span></div>
        <div className="top-actions"><button className="icon-button theme-toggle" aria-label={theme==='dark'?'切换到亮色模式':'切换到深色模式'} onClick={/** Apply the selected appearance preference for this click interaction. */ ()=>chooseTheme(theme==='dark'?'light':'dark')}>{theme==='dark'?<Sun size={20}/>:<Moon size={20}/>}</button>
          <span className="prototype-badge">工作台</span><button className="icon-button bell" aria-label="工作台提醒" onClick={/** Navigate to the selected page for this click interaction. */ ()=>go('notifications',true)}><Bell size={21}/>{(unread.value?.unread_count??0)>0&&<b>{unread.value?.unread_count}</b>}</button>
          <button className="avatar self" aria-label="我的资料与设置" onClick={/** Navigate to the selected page for this click interaction. */ ()=>go('more')}>{badge}</button></div>
      </div>

      {tab!=='overview'&&tab!=='people'&&tab!=='drafts'&&!inlineTarget&&(<div className="persistent-search"><div><div className="searchline">
        <form className="global-search" onSubmit={submitSearch}><Search aria-hidden="true" size={17}/><input name="task-search" autoComplete="off" aria-label={recordingArea(tab)?'搜索录音、提醒':tab==='messages'?'搜索任务消息':'搜索任务（按搜索键查看）'} placeholder={recordingArea(tab)?'搜索录音、提醒':tab==='messages'?'搜索任务消息':'搜索任务 · 输入后点击搜索'} maxLength={200} value={query} onChange={/** Update query state for this change interaction. */ e=>setQuery(e.target.value)}/>
        {query&&<button type="button" className="icon-button" aria-label="清除搜索" onClick={/** Update query state for this click interaction. */ ()=>{setQuery('');if(tab==='tasks'||usesLocalSearch(tab))applySearch('');}}><X size={16}/></button>}
        <button type="submit" className="search-submit">搜索</button></form>
        {canText&&<button className="desktop-create" onClick={/** Update compose state for this click interaction. */ ()=>setCompose(true)}><Plus size={17}/>文字指令</button>}
      </div></div></div>)}
    </header>
    <div className="main-scroll" ref={main}><main id="main-content" tabIndex={-1}>
      <div className="page-title"><div><div className="breadcrumb">工作台 <ChevronRight aria-hidden="true" size={12}/>{title}</div><h1>{title}{tab==='records'&&!target&&<button className="icon-button" aria-label="录音使用说明" onClick={/** Update record help state for this click interaction. */ ()=>setRecordHelp(true)}><Info size={19}/></button>}{target?.kind==='task'&&<button className="icon-button" aria-label="刷新当前数据" onClick={/** Refresh the current data for this click interaction. */ ()=>{refresh();setDetailRefresh(/** Compute the next detail refresh state from the previous value. */ n=>n+1);}}><RefreshCw size={17}/></button>}</h1></div>
        <span className="page-date">{new Intl.DateTimeFormat('zh-CN',{month:'long',day:'2-digit'}).format(date)}<span>{new Intl.DateTimeFormat('zh-CN',{weekday:'long'}).format(date)}</span></span>
</div>
      {logoutError&&<p className="error-banner" role="alert">{logoutError}</p>}
      {linkError&&<p className="error-banner" role="alert">{linkError}</p>}
      {leaveNotice&&<p className="error-banner" role="alert">{leaveNotice}</p>}
      {audioStoreError&&<div className="error-banner audio-store-error" role="alert"><p>{audioStoreError}</p><button className="formal-primary" onClick={/** Update audio read attempt state for this click interaction. */ ()=>setAudioReadAttempt(/** Compute the next audio read attempt state from the previous value. */ n=>n+1)}>重新读取录音草稿</button></div>}
      {!!retainedAudio.length&&<div className="formal-banner"><span>本机保留的录音草稿 · {retainedAudio.length} 条</span><button className="audio-action audio-banner-action" onClick={/** Update retained open state for this click interaction. */ ()=>setRetainedOpen(true)}><Archive size={16} aria-hidden="true"/>查看保留草稿<ChevronRight size={16} aria-hidden="true"/></button></div>}
      {audio&&<div className="formal-banner" role="status"><span>{upload.busy?'正在上传原始音频…':upload.feedback||'上次录音尚待核对，原音频已保留'}</span>
        {!upload.busy&&<button className="audio-action audio-banner-action" onClick={/** Update audio help state for this click interaction. */ ()=>setAudioHelp(true)}>查看待处理录音<ChevronRight size={16} aria-hidden="true"/></button>}</div>}
      {inlineTarget && <Details key={inlineTarget.kind+inlineTarget.id+detailRefresh} target={inlineTarget} {...{api,config,session,tick,refresh,open}} reviewOpen={target?.kind==='review'} supplementOpen={target?.kind==='supplement'} onClose={back} onSettled={doBack}/>}
      <div hidden={!!inlineTarget}>
        <Suspense fallback={<p className="state-box" role="status">正在加载页面…</p>}>
        {tab==='overview' && <Overview {...{board,refresh,go,chooseStatus,employeesExpanded,setEmployeesExpanded,member}} onEmployee={/** Open the selected resource for this employee interaction. */ (id,status)=>open({kind:'employee',id,employeeStatus:status??'all'})}/>}
        {tab==='tasks' && <Tasks {...{api,tick,refresh,search,open,filters,taskView,setTaskView}} snapshot={board} status={taskStatus} setStatus={chooseStatus} onFilter={editFilters}/>}
        {tab==='attention' && <Attention {...{api,tick,refresh,open,board}}/>}
        {tab==='messages' && <Messages {...{api,session,tick,open}} query={search} push={target?.kind==='push'} onBack={back}/>}
        {tab==='notifications' && <><div className="record-tabs"><button onClick={/** Navigate to the selected page for this click interaction. */ ()=>go('records')}>录音与转写</button><button className="active">录音与任务提醒</button></div><Notifications {...{api,session,tick,open}} query={search}/></>}
        {tab==='people' && <Directory {...{api,session,tick,refresh,open}} restricted={scopedDirectory(config,session)} {...{employeeId,canText}} snapshot={board} employeeStatus={target?.employeeStatus??'all'} onEmployeeStatus={/** Apply the employee status interaction to the current view. */ status=>navigation.navigate({...navigation.route,target:target?{...target,employeeStatus:status}:null},true)} onClose={back} onCompose={/** Update compose state for this compose interaction. */ ()=>setCompose(true)}/>}
        {tab==='records' && <><div className="record-tabs"><button className="active">录音与转写</button><button onClick={/** Navigate to the selected page for this click interaction. */ ()=>go('notifications')}>录音与任务提醒{(unread.value?.unread_count??0)>0&&<b>{unread.value?.unread_count}</b>}</button></div><RecordingList {...{api,config,session,tick,refresh,open}} query={search}/></>}
        {tab==='drafts' && <DraftList {...{api,tick,refresh,open,session}}/>}
        {tab==='history' && <HistoryList {...{api,tick,refresh,open}}/>}
        {tab==='more' && <div className="more-page"><UnifiedProfile api={api} session={session} open={open}/>
          {adminAccess==='allowed'&&<><h2 className="more-group-title">管理</h2><div className="more-group"><a className="more-admin-link" href="/admin/"><span className="more-icon"><Settings2 size={20}/></span><span className="more-copy"><strong>管理面板</strong><small>成员权限、任务数据与运行状态</small></span><ChevronRight size={17}/></a><button onClick={/** Update native audio open state for this click interaction. */ ()=>setNativeAudioOpen(/** Compute the next native audio open state from the previous value. */ value=>!value)} aria-expanded={nativeAudioOpen}><span className="more-icon"><AudioLines size={20}/></span><span className="more-copy"><strong>原生录音试验</strong><small>仅负责人 · 钉钉真机可行性验证</small></span><ChevronRight size={17}/></button></div>{nativeAudioOpen&&<NativeAudioProbe api={api}/>}</>}
          <h2 className="more-group-title">工作记录</h2><div className="more-group">{(['records','drafts','history','attention','notifications'] as Tab[]).map(/** Render the corresponding list item with its own identity and controls. */ key=>{const [label,Icon]=tabs[key];return <button key={key} onClick={/** Navigate to the selected page for this click interaction. */ ()=>go(key,true)}><span className="more-icon"><Icon size={20}/></span><span className="more-copy"><strong>{label}</strong></span><ChevronRight size={17}/></button>;})}</div>
          <h2 className="more-group-title">偏好与帮助</h2><div className="more-group"><button onClick={/** Update feedback open state for this click interaction. */ ()=>setFeedbackOpen(true)}><span className="more-icon"><MessageSquareWarning size={20}/></span><span className="more-copy"><strong>反馈问题</strong><small>遇到问题或有建议，发文字、截图、视频给管理员</small></span><ChevronRight size={17}/></button><button onClick={/** Update access help state for this click interaction. */ ()=>setAccessHelp(true)}><span className="more-icon"><ShieldCheck size={20}/></span><span className="more-copy"><strong>账号与访问状态</strong><small>登录、目录和功能权限说明</small></span><ChevronRight size={17}/></button>
          <button onClick={/** Update record help state for this click interaction. */ ()=>setRecordHelp(true)}><span className="more-icon"><Info size={20}/></span><span className="more-copy"><strong>录音使用说明</strong><small>录音、取消与保存的操作方式</small></span><ChevronRight size={17}/></button><button onClick={/** Update appearance open state for this click interaction. */ ()=>setAppearanceOpen(true)}><span className="more-icon">{theme==='dark'?<Moon size={20}/>:<Sun size={20}/>}</span><span className="more-copy"><strong>外观</strong><small>{themeLabels[preference]}</small></span><ChevronRight size={17}/></button>
          </div>
          <button className="more-logout" onClick={logout}>退出登录</button></div>}
        </Suspense>
      </div>
    </main></div>
    {canRecord&&inlineTarget?.kind!=='input'&&<HoldRecorder native={{available:nativeReady,onNative:handleNative}} onAudio={handleAudio} onText={/** Update compose state for this text interaction. */ ()=>{if (canText) setCompose(true);}} textAvailable={canText} recovery={nativeUploading?{label:'录音上传中…',onOpen:/** Handle the on open operation for its owning view. */ ()=>{}}:audio?{label:upload.busy?'录音上传中 · 查看进度':'有录音待核对 · 点击处理',onOpen:/** Update audio help state for the on open handler. */ ()=>setAudioHelp(true)}:audioStoreError?{label:'草稿读取失败 · 点击重试',onOpen:/** Update audio read attempt state for the on open handler. */ ()=>setAudioReadAttempt(/** Compute the next audio read attempt state from the previous value. */ n=>n+1)}:!audioReady?{label:'正在读取录音草稿…',onOpen:/** Handle the on open operation for its owning view. */ ()=>{}}:undefined} paused={Boolean(upload.busy || !audioReady || movingAudio || retainedOpen || compose || sheetTarget || employeeId || recordHelp || accessHelp || feedbackOpen || appearanceOpen || filtersOpen || audio)} formal/>}
    {!canRecord&&canText&&inlineTarget?.kind!=='input'&&<button className="formal-mobile-text formal-primary" onClick={/** Update compose state for this click interaction. */ ()=>setCompose(true)}>文字指令</button>}
    <nav className="mobile-tabs" aria-label="主要导航">{([['overview','概览'],['tasks','任务'],['messages','消息'],['people','团队'],['more','更多']] as [Tab,string][]).map(/** Render the corresponding list item with its own identity and controls. */ ([key,label])=>{const Icon=tabs[key][1];return <a key={key} href={location.pathname+'#page='+key} className={active===key?'active':''} aria-current={active===key?'page':undefined} onClick={/** Preserve normal link behavior during navigation for this click interaction. */ event=>navigateLink(event,/** Check editor state before leaving for the enclosing operation. */ ()=>guardLeave(/** Navigate to the selected page for the enclosing operation. */ ()=>go(key)))}><Icon aria-hidden="true" size={21}/><span>{label}</span></a>;})}</nav>
    </div>
    {feedbackOpen&&<Suspense fallback={null}><Feedback api={api} onClose={/** Update feedback open state for this close interaction. */ ()=>setFeedbackOpen(false)}/></Suspense>}
    <Popup visible={retainedOpen} position="bottom" bodyClassName="sheet-popup" onMaskClick={/** Update retained open state for this mask click interaction. */ ()=>{if(!movingAudio)setRetainedOpen(false);}} destroyOnClose>
      <div className="modal-shell"><div className="modal-head"><div><small>本机保存</small><h2>保留的录音草稿</h2></div><button className="icon-button" aria-label="关闭保留草稿" disabled={movingAudio} onClick={/** Update retained open state for this click interaction. */ ()=>setRetainedOpen(false)}><X size={21}/></button></div>
      <div className="modal-content formal-form"><p>恢复只打开原草稿，不会自动上传或下派。当前有待处理录音时，请先保留或核对它。</p>{audioStoreError&&<p role="alert">{audioStoreError}</p>}{retainedAudio.map(/** Render the corresponding list item with its own identity and controls. */ ({key,draft})=><section className="panel formal-panel" key={key}><p>{draft.createdAt?new Date(draft.createdAt).toLocaleString('zh-CN'):'之前的录音'} · {draft.seconds} 秒</p><p>{draft.blob.size.toLocaleString()} 字节{draft.blob.size===0?' · 无有效音频':''}</p><button className="audio-action" disabled={movingAudio||!!audio||upload.busy} onClick={/** Apply the click interaction to the current view. */ ()=>void retainOrRestore(draft,key)}><RefreshCw size={18} aria-hidden="true"/>恢复并核对</button><AudioDraftDelete disabled={movingAudio||upload.busy} onDelete={/** Apply the delete interaction to the current view. */ ()=>removeLocalAudio(draft,key)}/></section>)}</div></div>
    </Popup>
    <Popup visible={audioHelp&&!!audio} position="bottom" bodyClassName="sheet-popup" onMaskClick={/** Update audio help state for this mask click interaction. */ ()=>setAudioHelp(false)} destroyOnClose>
      <div className="modal-shell"><div className="modal-head"><div><small>录音草稿</small><h2>上一条录音尚待核对</h2></div><button className="icon-button" aria-label="关闭录音恢复" onClick={/** Update audio help state for this click interaction. */ ()=>setAudioHelp(false)}><X size={21}/></button></div>
        <div className="modal-content formal-form recording-recovery-content"><p>这条录音保存在本机。你可以核对保存结果，或保留草稿后录制新的一条。</p>
          {audio&&<p className="muted">录音时长：{audio.seconds} 秒 · 文件大小：{audio.blob.size.toLocaleString()} 字节</p>}
          <p role="status" aria-live="polite">{upload.busy?'正在核对并保存原录音，请稍候…':upload.feedback||'核对时使用原录音和原提交凭据，不会重新录制。'}</p>
          {audioStoreError&&<p role="alert">{audioStoreError}</p>}
          <button className="audio-action" disabled={upload.busy||movingAudio} onClick={/** Apply the click interaction to the current view. */ ()=>{if(audio)void retainOrRestore(audio);}}><Archive size={19} aria-hidden="true"/>{movingAudio?'正在保留草稿…':'保留此草稿，录制新一条'}</button>
          <p className="muted">原草稿及提交凭据仍保留在本机，可从“查看保留草稿”重新核对；不会自动重复下派。</p>
          <button className="formal-primary audio-action audio-action-primary" disabled={upload.busy||movingAudio} onClick={/** Apply the click interaction to the current view. */ ()=>{if(audio)void uploadDraft(audio);}}><RefreshCw size={19} aria-hidden="true"/>{upload.busy?'正在处理…':'核对并继续保存原录音'}</button>
          <p className="muted">关闭窗口会保留草稿。</p>
          {audio&&<AudioDraftDelete key={audio.createKey} disabled={upload.busy||movingAudio} onDelete={/** Apply the delete interaction to the current view. */ ()=>removeLocalAudio(audio)}/>}
        </div>
      </div>
    </Popup>
    <Popup visible={!!sheetTarget} position="bottom" bodyClassName="sheet-popup" onMaskClick={back} destroyOnClose>
      {sheetTarget&&<div className="modal-shell"><div className="modal-head"><div><small>工作台</small><h2>{sheetTarget.kind==='recording'?'录音详情':'核对指令人员'}</h2></div><button className="icon-button" aria-label="关闭详情" onClick={back}><X size={21}/></button></div>
      {      <div className="modal-content"><Details key={sheetTarget.kind+sheetTarget.id} target={sheetTarget} {...{api,config,session,tick,refresh,open}} onClose={back} onSettled={doBack}/></div>}</div>}
    </Popup>
    <Popup visible={appearanceOpen} position="bottom" bodyClassName="sheet-popup" onMaskClick={/** Update appearance open state for this mask click interaction. */ ()=>setAppearanceOpen(false)} destroyOnClose>
      <div className="modal-shell"><div className="modal-head"><div><small>偏好与帮助</small><h2>外观</h2></div><button className="icon-button" aria-label="关闭外观" onClick={/** Update appearance open state for this click interaction. */ ()=>setAppearanceOpen(false)}><X size={21}/></button></div>
        <div className="modal-content"><fieldset className="formal-theme-choices"><legend className="sr-only">主题偏好</legend>
          {(Object.keys(themeLabels) as ThemePreference[]).map(/** Render the corresponding list item with its own identity and controls. */ value=><label key={value}>
            <input type="radio" name="leader-theme" value={value} checked={preference===value} onChange={/** Apply the selected appearance preference for this change interaction. */ ()=>chooseTheme(value)}/><span>{themeLabels[value]}</span>
          </label>)}
        </fieldset></div>
      </div>
    </Popup>
    <Popup visible={accessHelp} position="bottom" bodyClassName="sheet-popup" onMaskClick={/** Update access help state for this mask click interaction. */ ()=>setAccessHelp(false)} destroyOnClose>
      <div className="modal-shell"><div className="modal-head"><div><small>工作台</small><h2>账号与访问状态</h2></div><button className="icon-button" aria-label="关闭账号与访问状态" onClick={/** Update access help state for this click interaction. */ ()=>setAccessHelp(false)}><X size={21}/></button></div>
        <div className="modal-content"><div className="person-profile"><span className="avatar self">{badge}</span><h2>{name}</h2><p>{session.user.department}</p></div>
          <div className="permission-list"><span>登录身份<b>{member?'企业通讯录成员':'已认证的领导账号'}</b></span><span>事项可见范围<b>{member?'我创建的任务与分配给我的任务':'当前领导创建的记录'}</b></span><span>文字指令<b>{canText?'已开放':'未开放'}</b></span><span>浏览器录音<b>{canRecord?'已开放':'未开放'}</b></span>
            <span>组织目录<b>{scopedDirectory(config,session)?'限授权成员':'打开团队页查看当前状态'}</b></span><span>员工入口<b>{'已合并至当前工作台'}</b></span></div>
        </div></div>
    </Popup>
    <Popup visible={recordHelp} position="bottom" bodyClassName="sheet-popup" onMaskClick={/** Update record help state for this mask click interaction. */ ()=>setRecordHelp(false)} destroyOnClose>
      <div className="modal-shell"><div className="modal-head"><div><small>工作台</small><h2>录音使用说明</h2></div><button className="icon-button" aria-label="关闭录音说明" onClick={/** Update record help state for this click interaction. */ ()=>setRecordHelp(false)}><X size={21}/></button></div>
        <div className="modal-content help-copy"><p>按住说话，松开后保存原始音频。录音时向上移入取消区域，松开即可取消。</p><p>录音保存、转写和工作台处理是不同阶段。需要核对人员时，从录音详情继续。</p></div></div>
    </Popup>
    <Popup visible={filtersOpen} position="bottom" bodyClassName="sheet-popup" onMaskClick={/** Update filters open state for this mask click interaction. */ ()=>setFiltersOpen(false)} destroyOnClose>
      <div className="modal-shell"><div className="modal-head"><div><small>工作台</small><h2>筛选任务</h2></div><button className="icon-button" aria-label="关闭筛选" onClick={/** Update filters open state for this click interaction. */ ()=>setFiltersOpen(false)}><X size={21}/></button></div>
      <form className="modal-content formal-form" onSubmit={/** Update filters open state for this submit interaction. */ event=>{event.preventDefault();setFiltersOpen(false);applyTaskFilters(filterDraft,taskStatus);}}>
        <div className="field"><label>事项类型<select value={filterDraft.kind} onChange={/** Update filter draft state for this change interaction. */ e=>setFilterDraft({...filterDraft,kind:e.target.value})}><option value="all">全部</option>{['execution','report','confirmation'].map(/** Render the corresponding list item with its own identity and controls. */ value=><option key={value} value={value}>{kinds[value]}</option>)}</select></label></div>
        <div className="field"><label>关注<select value={filterDraft.attention} onChange={/** Update filter draft state for this change interaction. */ e=>setFilterDraft({...filterDraft,attention:e.target.value})}><option value="all">全部</option>{Object.entries(attentionLabels).slice(0,3).map(/** Render the corresponding list item with its own identity and controls. */ ([value,label])=><option key={value} value={value}>{label}</option>)}</select></label></div>
        <div className="field"><label>部门<input value={filterDraft.department} onChange={/** Update filter draft state for this change interaction. */ e=>setFilterDraft({...filterDraft,department:e.target.value})}/></label></div>
        <div className="field"><label>期限<select aria-label="期限" value={filterDraft.deadline} onChange={/** Update filter draft state for this change interaction. */ e=>setFilterDraft({...filterDraft,deadline:e.target.value})}><option value="all">全部期限</option><option value="none">无期限</option></select></label></div>
        <div className="field"><label>截止日期从<input type="date" value={filterDraft.from} onChange={/** Update filter draft state for this change interaction. */ e=>setFilterDraft({...filterDraft,from:e.target.value})}/></label></div>
        <div className="field"><label>截止日期到<input type="date" value={filterDraft.to} onChange={/** Update filter draft state for this change interaction. */ e=>setFilterDraft({...filterDraft,to:e.target.value})}/></label></div>
        <div className="button-row"><button type="button" className="text-button" onClick={/** Update filter draft state for this click interaction. */ ()=>setFilterDraft(initialFilters)}>重置</button><button className="formal-primary">应用筛选</button></div>
      </form></div>
    </Popup>
    <Popup visible={compose} position="right" bodyClassName="compose-popup" onMaskClick={/** Check editor state before leaving for this mask click interaction. */ ()=>guardLeave(/** Update compose state for the enclosing operation. */ ()=>setCompose(false))} destroyOnClose>
      <div className="modal-shell"><header className="modal-head"><div><small>指令工作流</small><h2>新建指令</h2></div><button className="icon-button" aria-label="关闭文字指令" onClick={/** Check editor state before leaving for this click interaction. */ ()=>guardLeave(/** Update compose state for the enclosing operation. */ ()=>setCompose(false))}><X size={21}/></button></header>
        <div className="modal-content">
        {compose&&<Suspense fallback={<p className="state-box" role="status">正在加载页面…</p>}><TextDispatchCompose client={textDispatchClient} capability={config.text_dispatch??null} binding={session.actor_binding_sha256??''} onOpen={/** Update compose state for this open interaction. */ (kind,id)=>{setCompose(false);open({kind,id});refresh();}} onClose={/** Check editor state before leaving for this close interaction. */ ()=>guardLeave(/** Update compose state for the enclosing operation. */ ()=>setCompose(false))}/></Suspense>}
        </div></div>
    </Popup>
    {promptOpen&&promptList.length>0&&<ArchivePromptSheet api={api} items={promptList} single={promptSingle} onArchived={/** Apply the archived interaction to the current view. */ ()=>undefined} onClose={/** Update prompt open state for this close interaction. */ ()=>{setPromptOpen(false);setPromptDismissedKey(promptKey);setPromptList([]);refresh();}}/>}
    {recentRecordingId&&<RecentRecordingSheet key={recentRecordingId} api={api} id={recentRecordingId} onClose={()=>setRecentRecordingId(null)} open={open} openRecording={()=>{const id=recentRecordingId;setRecentRecordingId(null);go('records');open({kind:'recording',id},'records');}}/>}
  </div></EditorGuard.Provider>;
}
type DataProps = {api:FormalApi;tick:number;refresh:()=>void};
type OpenProps = DataProps & {open:(target:Target)=>void};
/** Render overview metrics, weekly activity, and employee navigation from the task snapshot. */
function Overview({board,refresh,go,chooseStatus,onEmployee,employeesExpanded,setEmployeesExpanded,member}:Pick<OpenProps,'refresh'> & {board:{value?:Awaited<ReturnType<typeof loadTrend>>;error?:string};go:(tab:Tab)=>void;chooseStatus:(status:string)=>void;onEmployee:(id:string,status?:string)=>void;employeesExpanded:boolean;setEmployeesExpanded:(update:(value:boolean)=>boolean)=>void;member:boolean}) {
  const value=board.value;
  const day=new Intl.DateTimeFormat('zh-CN',{month:'numeric',day:'numeric',timeZone:'Asia/Shanghai'});
  const weekDates=value?.days.map(/** Transform this item into the corresponding view or data value. */ item=>item.date)??currentWeekDates();
  const weekdays=['周一','周二','周三','周四','周五','周六','周日'];
  const today=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(Date.now());
  const days=weekDates.map(/** Transform this item into the corresponding view or data value. */ (date,index)=>({
    label:weekdays[index],
    detailLabel:weekdays[index]+' · '+day.format(Date.parse(date+'T00:00:00+08:00')),
    added:date>today?null:value?.createdKnown?value.days[index].created:null,
    done:date>today?null:value?.completedKnown?value.days[index].completed:null,
  }));
  /** Return a snapshot status count or zero when unavailable. */
  const count=(status:string)=>value?.counts[status]??0;
  const labels={...boardStatuses};
  if(value&&Object.keys(value.counts).some(/** Detect an item that meets the blocking or selection condition. */ status=>!Object.hasOwn(labels,status)))labels.other='其他状态';
  const stats=[
    {name:'所有任务',value:value?.total??0,action:/** Apply the selected task status for the action handler. */ ()=>chooseStatus('all')},
    {name:'需要关注',value:value?.attention??0,action:/** Navigate to the selected page for the action handler. */ ()=>go('attention')},
    {name:'待验收',value:count('awaiting_acceptance'),action:/** Apply the selected task status for the action handler. */ ()=>chooseStatus('awaiting_acceptance')},
    {name:'已完成',value:count('completed'),action:/** Apply the selected task status for the action handler. */ ()=>chooseStatus('completed')},
  ];
  return <>
    <div className="home-dashboard-grid"><div className="home-overview" key={value?'ready':'loading'}>    <OverviewScene {...{days,labels,stats}} hideTrend trendTitle="周任务趋势" initialDay={Math.max(0,weekDates.indexOf(today))} partial={!value} caption={'授权工作台 · '+day.format(Date.now())} total={value?.total??0}
      count={/** Apply the count interaction to the current view. */ status=>status==='other'?Object.entries(value?.counts??{}).filter(/** Keep items satisfying this view or operation predicate. */ ([key])=>!Object.hasOwn(boardStatuses,key)).reduce(/** Accumulate the per-item count or grouped result. */ (total,[,n])=>total+n,0):count(status)}
      onStatus={/** Apply the selected task status for this status interaction. */ status=>chooseStatus(status==='other'?'all':status)}/></div>
    <div className="home-employee-panel"><EmployeeOverview tasks={value?.tasks} onEmployee={onEmployee} expanded={employeesExpanded} setExpanded={setEmployeesExpanded}/></div></div>
    {board.error&&<div className="error-banner" role="status">{board.error||'部分记录缺少可核对的时间，相关趋势待核实。'}<button onClick={refresh}>重新读取</button></div>}
        <div className="panel quick-links"><button onClick={/** Navigate to the selected page for this click interaction. */ ()=>go('drafts')}><FileText size={18}/><span>待核对草稿</span><ChevronRight size={15}/></button><button onClick={/** Navigate to the selected page for this click interaction. */ ()=>go('people')}><Users size={18}/><span>从成员发起安排</span><ChevronRight size={15}/></button><button onClick={/** Navigate to the selected page for this click interaction. */ ()=>go('records')}><History size={18}/><span>录音与原始指令</span><ChevronRight size={15}/></button></div>
  </>;
}
const taskExportErrors:Record<string,string>={
  EXPORT_RANGE_REQUIRED:'请选择导出起止日期。',
  INVALID_DATE_FILTER:'日期范围无效，请检查起止日期。',
  EXPORT_RANGE_TOO_LARGE:'导出范围最长 365 天，请缩短日期范围。',
  INVALID_TASK_FILTER:'任务范围无效，请刷新后重试。',
};
/** Return the Shanghai calendar date at the requested day offset. */
const shanghaiDay=(offset=0)=>new Date(Date.now()+offset*86400000).toLocaleDateString('en-CA',{timeZone:'Asia/Shanghai'});
/** Return the inclusive date span or null for missing or invalid endpoints. */
function taskDaySpan(from:string,to:string) {
  if(!from||!to)return null;
  const start=Date.parse(from+'T00:00:00Z'),end=Date.parse(to+'T00:00:00Z');
  if(!Number.isFinite(start)||!Number.isFinite(end))return null;
  return Math.round((end-start)/86400000)+1;
}
/** Read a download filename or fall back to a dated task CSV name. */
function exportFilename(header:string,role:'leader'|'employee',from:string,to:string) {
  const encoded=/filename\*=UTF-8''([^;]+)/i.exec(header)?.[1];
  if(encoded){try{return decodeURIComponent(encoded.replace(/^"|"$/g,''));}catch{}}
  const plain=/filename="?([^";]+)"?/i.exec(header)?.[1];
  return plain||`A1-${role==='leader'?'领导':'员工'}任务-${from}-${to}.csv`;
}
/** Render a bounded date-range CSV export form for sent or received tasks. */
function TaskExportSheet({api,defaultRole,onClose}:{api:FormalApi;defaultRole:'leader'|'employee';onClose:()=>void}) {
  const [role,setRole]=useState<'leader'|'employee'>(defaultRole);
  const [from,setFrom]=useState(/** Compute the initial component value without issuing a submission. */ ()=>shanghaiDay(-29));
  const [to,setTo]=useState(/** Compute the initial component value without issuing a submission. */ ()=>shanghaiDay());
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [status,setStatus]=useState('');
  const span=taskDaySpan(from,to);
  const rangeError=!from||!to?'请选择起止日期。':span===null?'日期范围无效，请检查起止日期。':span<1?'起始日期不能晚于结束日期。':span>365?'导出范围最长 365 天，请缩短日期范围。':'';
  /** Download a role-scoped CSV after checking the inclusive date range. */
  async function submit(event:FormEvent) {
    event.preventDefault();
    if(busy||rangeError)return;
    setBusy(true);setError('');setStatus('');
    try {
      const response=await api.request(`/api/v1/${role}/tasks.csv?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`,{headers:{Accept:'text/csv'}});
      if(!response.ok){
        const body=await response.json().catch(/** Return the fallback or propagate an error that is not explicitly handled. */ ()=>null) as {error?:{code?:string};detail?:{code?:string}|string}|null;
        const detail=body?.detail;
        const code=body?.error?.code??(detail&&typeof detail==='object'?detail.code:detail);
        setError(typeof code==='string'&&taskExportErrors[code]||'导出失败，请稍后重试。');
        return;
      }
      const blob=await response.blob();
      if(!blob.size){setError('导出文件为空，请调整日期范围后重试。');return;}
      const filename=exportFilename(response.headers.get('Content-Disposition')||'',role,from,to);
      const url=URL.createObjectURL(blob);
      const anchor=document.createElement('a');
      anchor.href=url;anchor.download=filename;
      document.body.appendChild(anchor);anchor.click();anchor.remove();
      window.setTimeout(/** Release the local media preview URL when the scheduled callback runs. */ ()=>URL.revokeObjectURL(url),1000);
      setStatus(`已开始下载：${filename}`);
    } catch {
      setError('导出失败，请稍后重试。');
    } finally {setBusy(false);}
  }
  return <Popup visible position="bottom" bodyClassName="sheet-popup" destroyOnClose onMaskClick={busy?undefined:onClose}>
    <form className="modal-shell" onSubmit={submit}>
      <div className="modal-head"><div><small>任务历史</small><h2>导出任务 CSV</h2></div><button type="button" className="icon-button" aria-label="关闭导出" onClick={onClose} disabled={busy}><X size={21}/></button></div>
      <div className="modal-content">
        <label className="field">导出内容
          <select aria-label="导出内容" value={role} onChange={/** Update role state for this change interaction. */ event=>{setRole(event.target.value as 'leader'|'employee');setError('');setStatus('');}} disabled={busy}>
            <option value="leader">我发出的任务</option>
            <option value="employee">我收到的任务</option>
          </select>
        </label>
        <label className="field">起始日期
          <input type="date" aria-label="导出起始日期" value={from} max={to} onChange={/** Update from state for this change interaction. */ event=>{setFrom(event.target.value);setError('');setStatus('');}} disabled={busy} required />
        </label>
        <label className="field">结束日期
          <input type="date" aria-label="导出结束日期" value={to} min={from} onChange={/** Update to state for this change interaction. */ event=>{setTo(event.target.value);setError('');setStatus('');}} disabled={busy} required />
        </label>
        <p className="subnote">默认导出近 30 天，最长 365 天（含起止日）。仅导出当前账号可见范围，导出操作会记录。</p>
        {rangeError&&<p className="field-error" role="alert">{rangeError}</p>}
        {error&&<p className="field-error" role="alert">{error}</p>}
        <p role="status" aria-live="polite">{status}</p>
      </div>
      <div className="modal-footer">
        <Button onClick={onClose} disabled={busy}>取消</Button>
        <Button color="primary" type="submit" loading={busy} disabled={busy||!!rangeError}>导出 CSV</Button>
      </div>
    </form>
  </Popup>;
}
type HistoryLoad={key:string;items:Task[];cursor:HistoryCursor;hasMore:boolean;loading:boolean;error?:string};
/** Render filtered active or incrementally loaded history tasks with export controls. */
function Tasks({api,tick,refresh,search,open,filters,status,setStatus,snapshot,onFilter,taskView,setTaskView}:OpenProps & {taskView:{page:number;relationship:string;scope:'active'|'history'};setTaskView:(update:(v:{page:number;relationship:string;scope:'active'|'history'})=>{page:number;relationship:string;scope:'active'|'history'})=>void;search:string;filters:TaskFilters;status:string;setStatus:(value:string)=>void;snapshot:{key:string;value?:Awaited<ReturnType<typeof loadTrend>>;error?:string};onFilter:()=>void}) {
  const {page,relationship,scope}=taskView;
  const [historyStarted,setHistoryStarted]=useState(scope==='history');
  const [exportOpen,setExportOpen]=useState(false);
  const [historyAttempt,setHistoryAttempt]=useState(0);
  const [history,setHistory]=useState<HistoryLoad>({key:'',items:[],cursor:{leaderPage:1},hasMore:false,loading:false});
  const moreAbort=useRef<AbortController|null>(null);
  /** Update the retained task-list page. */
  const setPage=(page:number)=>setTaskView(/** Compute the next task view state from the previous value. */ v=>({...v,page}));
  /** Update the sent or received relationship filter. */
  const setRelationship=(relationship:string)=>setTaskView(/** Compute the next task view state from the previous value. */ v=>({...v,relationship}));
  /** Switch active/history scope and restart pagination. */
  const chooseScope=(next:'active'|'history')=>{if(next==='history')setHistoryStarted(true);setExportOpen(false);setTaskView(/** Compute the next task view state from the previous value. */ v=>({...v,scope:next,page:1}));};
  const filterKey=JSON.stringify([search,status,filters,scope]);
  const previousFilter=useRef(filterKey);
  useEffect(/** Keep component state and browser resources synchronized; update page state. */ ()=>{if(previousFilter.current!==filterKey){setPage(1);previousFilter.current=filterKey;}},[filterKey]);
  const scopeState=useLoad(scope==='active'?'task-active:'+tick:'task-active:idle',/** Read the selected task scope for the current load revision. */ signal=>scope==='active'?listUnifiedScope(api,'active',signal):Promise.resolve<Task[]>([]));
  const historyKey='task-history:'+tick+':'+JSON.stringify([search,status,filters]);
  const historyEnabled=scope==='history'&&historyStarted;
  useEffect(/** Manage this component effect and its lifecycle cleanup. */ ()=>/** Abort the outstanding request during lifecycle cleanup. */ ()=>{moreAbort.current?.abort();},[]);
  useEffect(/** Keep component state and browser resources synchronized; update history state. */ ()=>{
    if(!historyEnabled)return;
    moreAbort.current?.abort();moreAbort.current=null;
    const controller=new AbortController();
    setHistory({key:historyKey,items:[],cursor:{leaderPage:1},hasMore:false,loading:true});
    listUnifiedHistoryPage(api,{leaderPage:1},controller.signal,20,{q:search,status}).then(/** Update history state after the asynchronous result arrives. */ page=>{
      if(!controller.signal.aborted)setHistory({key:historyKey,items:page.items,cursor:page.cursor,hasMore:page.hasMore,loading:false});
    }).catch(/** Update history state when the operation rejects. */ error=>{
      if(!controller.signal.aborted)setHistory({key:historyKey,items:[],cursor:{leaderPage:1},hasMore:false,loading:false,error:errorMessage(error)});
    });
    return /** Abort the outstanding request during lifecycle cleanup. */ ()=>controller.abort();
  },[historyEnabled,historyKey,historyAttempt]);
  /** Fetch one history page under an abort guard and merge loaded tasks. */
  const loadMoreHistory=()=>{
    if(!history.cursor||history.loading||moreAbort.current)return;
    const controller=new AbortController();
    moreAbort.current=controller;
    setHistory(/** Compute the next history state from the previous value. */ value=>({...value,loading:true,error:undefined}));
    listUnifiedHistoryPage(api,history.cursor,controller.signal,20,{q:search,status}).then(/** Update history state after the asynchronous result arrives. */ page=>{
      moreAbort.current=null;
      if(controller.signal.aborted)return;
      setHistory(/** Compute the next history state from the previous value. */ value=>({...value,items:mergeUnifiedTasks(value.items,page.items),cursor:page.cursor,hasMore:page.hasMore,loading:false}));
    }).catch(/** Update history state when the operation rejects. */ error=>{
      moreAbort.current=null;
      if(!controller.signal.aborted)setHistory(/** Compute the next history state from the previous value. */ value=>({...value,loading:false,error:errorMessage(error)}));
    });
  };
  const activeFallback=snapshot.value?.tasks.filter(/** Keep items satisfying this view or operation predicate. */ task=>!(task.archived||task.archived_at));
  const historyReady=history.key===historyKey&&!history.loading;
  const historySource={key:historyKey,value:historyReady?history.items:undefined,error:historyReady?history.error:undefined};
  const source=scope==='history'?historySource:scopeState.value!==undefined?scopeState:snapshot.value?{key:snapshot.key+':active-fallback',value:activeFallback,error:undefined}:scopeState;
  const countSource=source.value;
  const scopeCounts=countSource?.filter(/** Keep items satisfying this view or operation predicate. */ t=>relationship==='all'||t.relationship===relationship||relationship==='sent'&&t.sent_by_me).reduce<Record<string,number>>(/** Accumulate the per-item count or grouped result. */ (out,t)=>{out[t.status]=(out[t.status]??0)+1;return out;},{});
  const params=new URLSearchParams({q:search,page:String(scope==='history'?1:page),page_size:String(scope==='history'&&source.value?Math.max(1,source.value.length):20),kind:filters.kind,status,attention:filters.attention});
  params.set('relationship',relationship);
  if(filters.department)params.set('department',filters.department);
  if(filters.from)params.set('due_from',filters.from);
  if(filters.to)params.set('due_to',filters.to);
  if(filters.deadline==='none')params.set('no_due','true');
  const state={key:source.key,error:source.error,value:source.value?filterUnifiedTasks(source.value,params):undefined};
  return <>
    <div className="record-tabs task-scope-tabs" aria-label="任务时间范围">{[['active','进行中'],['history','历史']].map(/** Render the corresponding list item with its own identity and controls. */ ([id,label])=><button key={id} className={scope===id?'active':''} aria-pressed={scope===id} onClick={/** Apply the click interaction to the current view. */ ()=>chooseScope(id as 'active'|'history')}>{label}</button>)}{scope==='history'&&<button type="button" className="task-export-button" onClick={/** Update export open state for this click interaction. */ ()=>setExportOpen(true)}><Download size={16}/>导出 CSV</button>}</div>
    <div className="record-tabs unified-scope" aria-label="任务范围">{[['all','与我有关'],['received','我收到的'],['sent','我发出的']].map(/** Render the corresponding list item with its own identity and controls. */ ([id,label])=><button key={id} className={relationship===id?'active':''} aria-pressed={relationship===id} onClick={/** Update relationship state for this click interaction. */ ()=>{setRelationship(id);setPage(1);}}>{label}</button>)}</div>
    <div className="status-cards">{Object.entries(boardStatuses).slice(0,4).map(/** Render the corresponding list item with its own identity and controls. */ ([key,label])=><button key={key} aria-pressed={status===key} className={status===key?'active':''} onClick={/** Update status state for this click interaction. */ ()=>setStatus(status===key?'all':key)}><span>{label}</span><strong>{scopeCounts?scopeCounts[key]??0:'—'}</strong></button>)}</div>
    <div className="list-tools unified-task-tools"><span>{state.value?(scope==='history'?(history.hasMore?'已加载 '+state.value.total+' 项':'共 '+state.value.total+' 项历史记录'):state.value.total+' 项符合条件'):scope==='history'?'正在读取历史任务':'正在读取授权事项'}</span>
      <select aria-label="其他任务状态" value={status} onChange={/** Update status state for this change interaction. */ event=>setStatus(event.target.value)}><option value="all">所有状态</option><option value="pending_reply">待回复</option>{Object.entries(boardStatuses).map(/** Render the corresponding list item with its own identity and controls. */ ([key,label])=><option key={key} value={key}>{label}</option>)}</select>
      <button className="icon-button" aria-label="刷新任务列表" onClick={refresh}><RefreshCw size={16}/></button>
      <button className="icon-button" aria-label="打开任务筛选" onClick={onFilter}><SlidersHorizontal size={16}/></button>
    </div>{search&&<p className="subnote">搜索结果「{search}」</p>}
    <Read state={state} retry={scope==='history'?/** Update history attempt state for the enclosing operation. */ ()=>setHistoryAttempt(/** Compute the next history attempt state from the previous value. */ value=>value+1):refresh}>{/** Render the loaded data using the current view state and controls. */ data=><><TaskRows items={data.items} open={open}/>
      {scope==='history'?<>
        {history.error&&<div className="state-box" role="alert"><p>{history.error}</p><button onClick={loadMoreHistory}>重新加载</button></div>}
        {history.hasMore?<Button block fill="none" loading={history.loading} disabled={history.loading} onClick={loadMoreHistory}>加载更多历史任务</Button>:history.items.length>0?<p className="end-note">已加载全部 {history.items.length} 条历史记录</p>:null}
      </>:<Pager data={data} onPage={setPage}/>}
    </>}</Read>
    {exportOpen&&<TaskExportSheet api={api} defaultRole={relationship==='received'?'employee':'leader'} onClose={/** Update export open state for this close interaction. */ ()=>setExportOpen(false)}/>}
  </>;
}
const attentionCards=[['blocked','受阻'],['overdue','逾期'],['due_soon','临期'],['review','待验收']] as const;
/** Combine authorized task attention items and drafts with attention filters. */
function Attention({api,tick,refresh,open,board}:OpenProps & {board:{value?:Awaited<ReturnType<typeof loadTrend>>;error?:string}}) {
  const [selected,setSelected]=useState('all');
  const ready=Boolean(board.value||board.error);
  const state=useLoad('attention'+(board.value?'-board':board.error?'-fallback':'-wait')+tick,/** Perform the scoped API request for the current load revision. */ async signal=>{
    if(!board.value&&!board.error)return {items:[]};
    if(board.value){const drafts=await api.api<List<Task>>(leader+'/attention?drafts_only=true',undefined,{signal});return {items:[...board.value.tasks.filter(/** Keep items satisfying this view or operation predicate. */ t=>t.attention?.length||t.status==='awaiting_acceptance'&&(t.relationship!=='received'||t.sent_by_me)),...drafts.items.filter(/** Keep items satisfying this view or operation predicate. */ t=>t.kind==='draft')]};}
    const [all,attention]=await Promise.all([allUnifiedTasks(api,signal),api.api<List<Task>>(leader+'/attention',undefined,{signal})]);return {items:[...all.filter(/** Keep items satisfying this view or operation predicate. */ t=>t.attention?.length||t.status==='awaiting_acceptance'&&(t.relationship!=='received'||t.sent_by_me)),...attention.items.filter(/** Keep items satisfying this view or operation predicate. */ t=>t.kind==='draft')]};
  });
  /** Return whether a task belongs to the selected attention category. */
  const matches=(task:Task,filter:string)=>filter==='review'?task.status==='awaiting_acceptance':task.attention?.includes(filter);
  if(!ready)return <><div className="attention-cards">{attentionCards.map(/** Render the corresponding list item with its own identity and controls. */ ([key,label])=><button key={key} className={selected===key?'active':''} aria-pressed={selected===key} onClick={/** Update selected state for this click interaction. */ ()=>setSelected(selected===key?'all':key)}><span>{label}</span><strong>—</strong></button>)}</div><p className="state-box" role="status">正在读取授权事项…</p></>;
  return <>
    <div className="attention-cards">{attentionCards.map(/** Render the corresponding list item with its own identity and controls. */ ([key,label])=><button key={key} className={selected===key?'active':''} aria-pressed={selected===key} onClick={/** Update selected state for this click interaction. */ ()=>setSelected(selected===key?'all':key)}><span>{label}</span><strong>{board.value?board.value.priority.filter(/** Keep items satisfying this view or operation predicate. */ task=>matches(task,key)).length:'—'}</strong></button>)}</div>
    {board.error&&<p role="status" className="subnote">完整任务统计待核对。</p>}
    <Read state={state} retry={refresh}>{/** Render the loaded data using the current view state and controls. */ data=>{
      const authorized=data.items.filter(/** Keep items satisfying this view or operation predicate. */ task=>task.kind!=='draft');
      const items=selected==='all'?[...authorized,...data.items.filter(/** Keep items satisfying this view or operation predicate. */ task=>task.kind==='draft')]:authorized.filter(/** Keep items satisfying this view or operation predicate. */ task=>matches(task,selected));
      return <><p className="subnote">{board.value?`共 ${items.length} 项 · 各标签可交叉`:'显示当前可读记录，统计待核对'}</p><TaskRows {...{items,open}}/></>;
    }}</Read>
  </>;
}
type HistoryEvent=Event & {resource_id:string;resource_kind:string;action_id?:string;metadata?:Record<string,unknown>};
/** Render paginated history events with links to supported resource details. */
function HistoryList({api,tick,refresh,open}:OpenProps) {
  const [page,setPage]=useState(1);
  const state=useLoad('history'+tick+':'+page,/** Perform the scoped API request for the current load revision. */ signal=>api.api<Page<HistoryEvent>>(leader+'/history?page_size=20&page='+page,undefined,{signal}));
  return <Read state={state} retry={refresh}>{/** Render the loaded data using the current view state and controls. */ data=><>{data.items.length===0?<Empty/>:<div className="panel history-list">{data.items.map(/** Render the corresponding list item with its own identity and controls. */ (item,i)=>{
    const kind=item.resource_kind==='input'?'input':['task','task_request'].includes(item.resource_kind)?'task':null;
    return <button key={item.id||i} disabled={!kind} onClick={/** Open the selected resource for this click interaction. */ ()=>kind&&open({kind,id:item.resource_id})}><span className="timeline-dot"/><div><strong>{item.event}</strong><small>{fmt(item.created_at)} · {item.resource_id}</small></div>{kind&&<ChevronRight aria-hidden="true" size={16}/>}</button>;
  })}</div>}<Pager data={data} onPage={setPage}/></>}</Read>;
}
/** Lazy-render the detail component for the requested resource kind. */
function Details({target,api,config,session,tick,refresh,open,reviewOpen=false,supplementOpen=false,onClose,onSettled}:OpenProps & {target:Target;config:Config;session:Session;reviewOpen?:boolean;supplementOpen?:boolean;onClose?:()=>void;onSettled?:()=>void}) {
  const content=target.kind==='task'?<TaskDetail id={target.id} hint={target.taskHint} {...{api,session,refresh,open,reviewOpen,supplementOpen,onClose,onSettled}}/>:target.kind==='recording'?<RecordingDetail id={target.id} {...{api,config,session,tick,refresh,open,onClose,onSettled}}/>:target.kind==='input'?<InputDetail id={target.id} {...{api,session,config,refresh,open}}/>:<PersonSelection binding={personAttemptScope(session)} id={target.id} {...{api,refresh,open}}/>;
  return <Suspense fallback={<p className="state-box" role="status">正在加载页面…</p>}>{content}</Suspense>;
}
createRoot(document.getElementById('root')!).render(<UIErrorBoundary><App/></UIErrorBoundary>);
