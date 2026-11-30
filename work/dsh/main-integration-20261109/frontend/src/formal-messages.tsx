/**
 * Responsive formal inbox combining leader and employee notification channels.
 * Validates complete snapshots and persists role-specific bulk operations for receipt recovery.
 * Do not replace unresolved requests or infer external delivery from message read state.
 */
import './messages.css';
import {useDeferredValue,useEffect,useMemo,useRef,useState,type PointerEvent as ReactPointerEvent} from 'react';
import {Dialog,Toast} from 'antd-mobile';
import {
  AlarmClock,AlertTriangle,ArrowRight,Bell,CheckCheck,CheckCircle2,ClipboardCheck,ClipboardList,
  Clock,Inbox,ListChecks,Lock,Pin,RefreshCw,ScrollText,Trash2,TrendingUp,
} from 'lucide-react';
import {validInbox,verifyMessageReceipt} from './baseline/lifecycle.js';
// @ts-ignore baseline 模块只交付 .js，baseline.d.ts 未声明 message-types；运行时由 Vite 解析，?v= 与 lifecycle.js 共享同一模块实例。
import {messageCategory,messageTypeLabel} from './baseline/message-types.js?v=notice-interaction-hotfix-20261105';
import {ApiError,type FormalApi,idPath,type Session} from './formal-api';
import type {Target} from './formal-data';

type Role='leader'|'employee';
type Action='read'|'clear'|'pin'|'unpin';
type MessageItem={
  id:string;title:string;text:string;created_at:string;task_id:string|null;read:boolean;
  message_type?:string;actor?:{name?:string};task_title?:string;instruction?:string;pinned_at?:string;
};
type InboxData={items:MessageItem[];revision:string;complete:true;total:number;unread:number};
type PendingWrite={binding:string;body:{idempotency_key:string;revision:string;action:Action;ids:string[]}};
type Channel={
  data:InboxData|null;loading:boolean;busy:boolean;error:string;actionError:string;
  notice:string;pending:PendingWrite|null;blocked:boolean;
};
type Channels=Record<Role,Channel>;
type Row={key:string;role:Role;item:MessageItem};

const ROLES:Role[]=['employee','leader'];
const ROLE_LABEL:Record<Role,string>={employee:'待我处理',leader:'我发出的'};
const ROLE_SHORT:Record<Role,string>={employee:'收到',leader:'发出'};
const SUCCESS:Record<Action,string>={read:'消息已标为已读。',clear:'消息已删除。',pin:'消息已置顶。',unpin:'消息已取消置顶。'};
const CATEGORY_ORDER=['assignment','reminder','instruction','acknowledged','progress','review','attention','check','other'];
const CATEGORY_LABEL:Record<string,string>={
  assignment:'新任务',reminder:'催办',instruction:'领导指令',acknowledged:'任务接收',
  progress:'进度更新',review:'验收',attention:'需要关注',check:'待核对',other:'其他通知',
};
type IconType=typeof ClipboardList;
const CATEGORY_ICON:Record<string,{icon:IconType;tone:string}>={
  assignment:{icon:ClipboardList,tone:'blue'},
  reminder:{icon:AlarmClock,tone:'amber'},
  instruction:{icon:ScrollText,tone:'violet'},
  acknowledged:{icon:CheckCircle2,tone:'green'},
  progress:{icon:TrendingUp,tone:'blue'},
  review:{icon:ClipboardCheck,tone:'violet'},
  attention:{icon:AlertTriangle,tone:'red'},
  check:{icon:ListChecks,tone:'amber'},
  other:{icon:Bell,tone:'neutral'},
};
const dayFmt=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'});
const fullFmt=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',year:'numeric',month:'long',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
const shortFmt=new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'numeric',day:'numeric'});

/** Categorize an event, including departure notifications as attention items. */
const categoryOf=(kind?:string)=>kind==='member_departed'?'attention':String(messageCategory(kind)||'other');
/** Return a display type label including the departure-specific label. */
const typeLabelOf=(kind?:string)=>kind==='member_departed'?'成员离职':String(messageTypeLabel(kind)||CATEGORY_LABEL.other);
/** Return category icon metadata with an other-category fallback. */
const iconOf=(kind?:string)=>CATEGORY_ICON[categoryOf(kind)]??CATEGORY_ICON.other;
/** Build the role-specific pending inbox storage key for an account. */
const slotFor=(role:Role,binding:string)=>'a1-'+role+'-inbox.v1:'+binding;
/** Return the message creation timestamp or zero for an invalid date. */
const at=(item:MessageItem)=>{const t=Date.parse(item.created_at);return Number.isFinite(t)?t:0;};
/** Return the pin timestamp or zero when absent or invalid. */
const pinAt=(item:MessageItem)=>{const t=item.pinned_at?Date.parse(item.pinned_at):0;return Number.isFinite(t)?t:0;};
/** Return readable API or runtime failure text for inbox actions. */
const errorText=(error:unknown)=>error instanceof ApiError?error.message:error instanceof Error?error.message:'操作未完成，请重试。';
/** Build normalized searchable text from message and task fields. */
const haystack=(item:MessageItem)=>[item.title,item.text,item.task_title,item.instruction].join(' ').toLocaleLowerCase();

/** Describe message age with Shanghai calendar-day labels. */
function relativeTime(iso:string,now:number){
  const t=Date.parse(iso);
  if(!Number.isFinite(t))return '时间未知';
  const diff=now-t;
  if(diff<0)return '刚刚';
  if(diff<60000)return '刚刚';
  if(diff<3600000)return Math.floor(diff/60000)+' 分钟前';
  const day=dayFmt.format(t);
  if(day===dayFmt.format(now))return Math.floor(diff/3600000)+' 小时前';
  if(day===dayFmt.format(now-86400000))return '昨天';
  return shortFmt.format(t);
}
/** Format the complete event timestamp or an explicit missing-time label. */
const fullTime=(iso:string)=>{
  const t=Date.parse(iso);
  return Number.isFinite(t)?fullFmt.format(t):'发生时间未提供';
};

/** Return a structurally valid session account binding for message storage. */
function actorBinding(session:Session){
  const value=session.actor_binding_sha256;
  return typeof value==='string'&&/^[a-f0-9]{64}$/.test(value)?value:undefined;
}
/** Render responsive message lists, selection actions, and task detail navigation. */
export function MessagesInbox({api,binding,tick,open,query}:{api:FormalApi;binding:string;tick:number;open:(target:Target)=>void;query:string}) {
  const inbox=useInbox(api,binding);
  const {channels}=inbox;
  const [segment,setSegment]=useState<'all'|Role>('all');
  const [type,setType]=useState('');
  const [selectedKey,setSelectedKey]=useState<string|null>(null);
  const [selecting,setSelecting]=useState(false);
  const [selection,setSelection]=useState<ReadonlySet<string>>(/** Initialize recovered or derived state for MessagesInbox. */ ()=>new Set());
  const [bulkBusy,setBulkBusy]=useState(false);
  const [announcement,setAnnouncement]=useState('');
  const wide=useMediaQuery('(min-width:1024px)');
  const deferredQuery=useDeferredValue(query.trim().toLocaleLowerCase());
  const now=Date.now();

  const refreshRef=useRef(inbox.refreshAll);
  refreshRef.current=inbox.refreshAll;
  useEffect(/** Synchronize browser state for MessagesInbox with the current dependencies. */ ()=>{void refreshRef.current();},[tick]);
  useEffect(/** Synchronize browser state for MessagesInbox with the current dependencies. */ ()=>{if(wide&&selecting){setSelecting(false);setSelection(new Set());}},[wide,selecting]);

  const scoped=useMemo(/** Create the memoized value for MessagesInbox. */ ()=>mergeRows(channels,segment),[channels,segment]);
  const available=useMemo(/** Create the memoized value for MessagesInbox. */ ()=>{
    const present=new Set<string>();
    for(const row of scoped)present.add(categoryOf(row.item.message_type));
    return CATEGORY_ORDER.filter(/** Test the entry against the MessagesInbox selection condition. */ name=>present.has(name));
  },[scoped]);
  const effectiveType=available.includes(type)?type:'';
  const visible=useMemo(/** Create the memoized value for MessagesInbox. */ ()=>scoped.filter(/** Test the entry against the MessagesInbox selection condition. */ row=>
    (!effectiveType||categoryOf(row.item.message_type)===effectiveType)&&(!deferredQuery||haystack(row.item).includes(deferredQuery))
  ),[scoped,effectiveType,deferredQuery]);
  const groups=useMemo(/** Create the memoized value for MessagesInbox. */ ()=>buildGroups(visible,now),[visible,now]);
  const rows=useMemo(/** Create the memoized value for MessagesInbox. */ ()=>mergeRows(channels,'all'),[channels]);
  const byKey=useMemo(/** Create the memoized value for MessagesInbox. */ ()=>new Map(rows.map(/** Build one derived entry for MessagesInbox. */ row=>[row.key,row])),[rows]);
  const selected=selectedKey?byKey.get(selectedKey)??null:null;
  const chosen=rows.filter(/** Test the entry against the MessagesInbox selection condition. */ row=>selection.has(row.key));
  const unread=(channels.employee.data?.unread??0)+(channels.leader.data?.unread??0);
  const loading=!channels.employee.data&&!channels.leader.data&&(channels.employee.loading||channels.leader.loading);
  const loadError=!visible.length&&!loading&&ROLES.some(/** Return the error field of this entry. */ role=>channels[role].error);
  const failed=!channels.employee.data&&!channels.leader.data&&ROLES.every(/** Test the entry against the MessagesInbox selection condition. */ role=>Boolean(channels[role].error));
  useEffect(/** Synchronize browser state for MessagesInbox with the current dependencies. */ ()=>{
    if(!wide)return;
    const list=groups.flatMap(/** Return the rows field of this entry. */ group=>group.rows);
    if(!list.length){if(selectedKey)setSelectedKey(null);return;}
    if(!selectedKey||!list.some(/** Test the entry against the MessagesInbox selection condition. */ row=>row.key===selectedKey))setSelectedKey(list[0].key);
  },[wide,groups,selectedKey]);

  /** Toggle a message key using an independent selection set. */
  const toggleSelect=(key:string)=>{
    setSelection(/** Derive the next selection state from its previous value. */ previous=>{
      const next=new Set(previous);
      if(next.has(key))next.delete(key);else next.add(key);
      return next;
    });
  };
  /** Exit bulk selection and clear selected message keys. */
  const exitSelect=()=>{setSelecting(false);setSelection(new Set());};
  /** Open the linked task or explain that this message has no task locator. */
  const openRow=(row:Row)=>{
    if(!row.item.task_id){Toast.show({content:'这条消息没有关联任务。',duration:1600});return;}
    open({kind:'task',id:row.item.task_id});
  };
  /** Mark an unread row as read only outside selection mode. */
  const markViewed=(row:Row)=>{
    if(!row.item.read&&!selecting)void inbox.write(row.role,'read',[row.item.id],{silent:true});
  };
  /** Select, preview, or open a message according to viewport and selection mode. */
  const onRowClick=(row:Row)=>{
    if(selecting){toggleSelect(row.key);return;}
    if(wide){setSelectedKey(row.key);markViewed(row);return;}
    markViewed(row);
    openRow(row);
  };
  /** Confirm message deletion and clear selection only after successful bulk writes. */
  const removeRows=async(targets:Row[])=>{
    if(!targets.length)return;
    const confirmed=await Dialog.confirm({content:'删除选中的消息？关联任务与录音会保留。',confirmText:'删除',cancelText:'取消'});
    if(!confirmed)return;
    const failed=await writeMany(targets,'clear');
    if(!failed){
      setSelection(new Set());
      setSelectedKey(null);
      if(!wide)exitSelect();
      setAnnouncement('消息已删除。');
    }
  };
  /** Apply role-separated message operations in batches of at most 200 identifiers. */
  const writeMany=async(targets:Row[],action:Action)=>{
    for(const role of ROLES){
      const ids=targets.filter(/** Test the entry against the MessagesInbox selection condition. */ row=>row.role===role).map(/** Return the id field of this entry. */ row=>row.item.id);
      // Match the server bulk limit and keep leader and employee operations in separate requests.
      for(let index=0;index<ids.length;index+=200){
        const ok=await inbox.write(role,action,ids.slice(index,index+200));
        if(!ok)return true;
      }
    }
    if(action!=='clear')setSelection(new Set());
    return false;
  };
  /** Mark unread messages across role snapshots while guarding bulk concurrency. */
  const markAllRead=async()=>{
    if(bulkBusy)return;
    setBulkBusy(true);
    let skipped=false;
    try{
      for(const role of ROLES){
        const first=inbox.channelOf(role);
        if(first.blocked||first.pending||!first.data){skipped=skipped||Boolean(first.data?.unread);continue;}
        for(let guard=0;guard<20;guard++){
          const current=inbox.channelOf(role);
          const ids=(current.data?.items??[]).filter(/** Test the entry against the MessagesInbox selection condition. */ item=>!item.read).map(/** Return the id field of this entry. */ item=>item.id).slice(0,200);
          if(!ids.length)break;
          if(!await inbox.write(role,'read',ids))break;
        }
      }
      setAnnouncement('已全部标为已读。');
    }finally{
      setBulkBusy(false);
      if(skipped)Toast.show({content:'部分消息处于只读或待核对状态，未提交。',duration:2200});
    }
  };
  const longPress=useRef<{timer:number;x:number;y:number}|null>(null);
  const suppressClick=useRef(false);
  /** Start touch long-press selection only outside desktop and selection modes. */
  const startPress=(event:ReactPointerEvent<HTMLElement>,row:Row)=>{
    if(event.pointerType==='mouse')return;
    suppressClick.current=false;
    if(wide||selecting)return;
    longPress.current={
      timer:window.setTimeout(/** Run the scheduled update for MessagesInbox. */ ()=>{
        longPress.current=null;
        suppressClick.current=true;
        setSelecting(true);
        setSelection(new Set([row.key]));
        setAnnouncement('已进入多选模式，点击消息可多选。');
      },450),
      x:event.clientX,y:event.clientY,
    };
  };
  /** Cancel the long press after movement exceeds the gesture tolerance. */
  const movePress=(event:ReactPointerEvent<HTMLElement>)=>{
    const press=longPress.current;
    if(!press)return;
    if(Math.abs(event.clientX-press.x)>8||Math.abs(event.clientY-press.y)>8){
      window.clearTimeout(press.timer);
      longPress.current=null;
    }
  };
  /** Clear the long-press timer and release click suppression after the pointer event. */
  const endPress=()=>{
    if(longPress.current)window.clearTimeout(longPress.current.timer);
    longPress.current=null;
    window.setTimeout(/** Run the scheduled update for MessagesInbox. */ ()=>{suppressClick.current=false;},0);
  };
  /** Move keyboard focus to a neighboring message row without leaving the list. */
  const focusSibling=(node:HTMLElement,delta:number)=>{
    const root=node.closest('.msg-panel') as HTMLElement|null;
    if(!root)return;
    const list=Array.from(root.querySelectorAll<HTMLElement>('[data-msg-row]'));
    const index=list.indexOf(node);
    if(index<0)return;
    list[index+delta]?.focus();
  };
  const locked=ROLES.some(/** Return the busy field of this entry. */ role=>channels[role].busy)||channels.employee.blocked||channels.leader.blocked;

  return <div className="msg-page" onKeyDown={/** Leave bulk selection and clear selected message keys. */ event=>{
    if(event.key!=='Escape')return;
    if(selecting)exitSelect();
    else if(selectedKey)setSelectedKey(null);
  }}>
    <h2 className="msg-sr">任务消息收件箱</h2>
    <p className="msg-sr" role="status" aria-live="polite">{announcement}</p>

    <div className="msg-toolbar">
      <div className="msg-toolbar-main">
        <div className="msg-unread">
          {loading?<span className="msg-unread-state">正在读取消息…</span>
            :failed?<span className="msg-unread-state">暂时无法读取</span>
            :unread>0?<><strong>{unread}</strong><span>条未读</span></>
            :<><CheckCheck size={17} aria-hidden="true"/><span>全部已读</span></>}
        </div>
        <div className="msg-segments" role="tablist" aria-label="消息范围" onKeyDown={/** Update segment from the current control state. */ event=>{
          if(event.key!=='ArrowLeft'&&event.key!=='ArrowRight')return;
          event.preventDefault();
          const order:('all'|Role)[]=['all','employee','leader'];
          const next=order[(order.indexOf(segment)+(event.key==='ArrowRight'?1:order.length-1))%order.length];
          setSegment(next);
          const buttons=event.currentTarget.querySelectorAll<HTMLElement>('[role="tab"]');
          buttons[order.indexOf(next)]?.focus();
        }}>
          {(['all','employee','leader'] as const).map(/** Build one derived entry for MessagesInbox. */ value=>(
            <button key={value} type="button" role="tab" aria-selected={segment===value} tabIndex={segment===value?0:-1}
              aria-controls="msg-list-panel"
              onClick={/** Update segment from the current control state. */ ()=>{setSegment(value);setType('');}}>
              {value==='all'?'全部':ROLE_LABEL[value]}
              {!loading&&!failed&&<b>{value==='all'?rows.length:(channels[value].data?.items.length??0)}</b>}
            </button>
          ))}
        </div>
        <div className="msg-tools">
          <button type="button" className="msg-btn msg-select-toggle" aria-pressed={selecting}
            onClick={/** Leave bulk selection and clear selected message keys. */ ()=>{if(selecting)exitSelect();else setSelecting(true);}}>
            <CheckCircle2 size={16} aria-hidden="true"/><span>{selecting?'退出多选':'选择'}</span>
          </button>
          <button type="button" className="msg-btn" aria-label="全部标为已读" disabled={unread===0||bulkBusy||loading||failed} onClick={/** Mark all readable role snapshots as read. */ ()=>void markAllRead()}>
            <CheckCheck size={16} aria-hidden="true"/><span>{bulkBusy?'正在标记…':'全部标为已读'}</span>
          </button>
          <button type="button" className="msg-btn msg-icon-btn" aria-label="读取最新消息"
            disabled={ROLES.some(/** Test the entry against the MessagesInbox selection condition. */ role=>channels[role].busy||channels[role].loading)} onClick={/** Read fresh snapshots for both inbox roles. */ ()=>void inbox.refreshAll()}>
            <RefreshCw size={16} aria-hidden="true"/>
          </button>
        </div>
      </div>
      {available.length>0&&<div className="msg-chips" role="group" aria-label="消息类型">
        <button type="button" aria-pressed={!effectiveType} onClick={/** Update type from the current value or event. */ ()=>setType('')}>全部类型</button>
        {available.map(/** Build one derived entry for MessagesInbox. */ name=>(
          <button key={name} type="button" aria-pressed={effectiveType===name} onClick={/** Update type from the current value or event. */ ()=>setType(name)}>{CATEGORY_LABEL[name]??name}</button>
        ))}
      </div>}
      <p className="msg-toolbar-note">消息记录发生时的事件，任务现状请查看关联任务。</p>
    </div>

    <div className="msg-body">
      <div className="msg-panel" id="msg-list-panel" role="region" aria-label="消息列表" aria-busy={loading}>
        {ROLES.map(/** Build one derived entry for MessagesInbox. */ role=>{
          const channel=channels[role];
          const alerts:React.ReactNode[]=[];
          if(channel.blocked)alerts.push(<p className="msg-alert is-warn" key="blocked"><Lock size={14} aria-hidden="true"/><span><b>{ROLE_LABEL[role]} · </b>本机原消息证据不可读，仅可查询，不能写入。</span></p>);
          if(channel.pending)alerts.push(<p className="msg-alert is-warn" key="pending"><Clock size={14} aria-hidden="true"/><span><b>{ROLE_LABEL[role]} · </b>原消息操作结果待核对；不自动重试或换请求，请读取最新消息。</span></p>);
          if(channel.notice)alerts.push(<p className="msg-alert is-info" key="notice"><Clock size={14} aria-hidden="true"/><span>{channel.notice}</span></p>);
          if(channel.error)alerts.push(<p className="msg-alert is-error" key="error" role="alert"><AlertTriangle size={14} aria-hidden="true"/><span><b>{ROLE_LABEL[role]} · </b>{channel.error}<button type="button" className="msg-link" onClick={/** Refresh the requested role and recover any pending receipt. */ ()=>void inbox.refreshRole(role)}>重新读取</button></span></p>);
          if(channel.actionError)alerts.push(<p className="msg-alert is-error" key="action" role="alert"><AlertTriangle size={14} aria-hidden="true"/><span>{channel.actionError}</span></p>);
          return alerts.length?<div className="msg-alerts" key={role}>{alerts}</div>:null;
        })}
        {loading?<Skeleton/>:groups.length?groups.map(/** Build one derived entry for MessagesInbox. */ group=>(
          <section className="msg-group" key={group.key}>
            <h3 className="msg-group-head">{group.label}<span>{group.rows.length}</span></h3>
            <ul className="msg-rows">
              {group.rows.map(/** Build one derived entry for MessagesInbox. */ row=>{
                const meta=iconOf(row.item.message_type);
                const Icon=meta.icon;
                const isSelected=selectedKey===row.key;
                const checked=selection.has(row.key);
                return <li key={row.key}>
                  <div
                    data-msg-row=""
                    className={'msg-row'+(row.item.read?'':' is-unread')+(isSelected?' is-selected':'')+(checked?' is-checked':'')}
                    role={selecting?'checkbox':wide?'button':'link'}
                    aria-checked={selecting?checked:undefined}
                    aria-current={!selecting&&isSelected?'true':undefined}
                    tabIndex={0}
                    aria-label={[row.item.read?'已读':'未读',typeLabelOf(row.item.message_type),row.item.title,row.item.task_title,row.item.actor?.name,relativeTime(row.item.created_at,now)].filter(Boolean).join('，')}
                    onClick={/** Apply the row action appropriate to the current layout. */ ()=>{if(suppressClick.current){suppressClick.current=false;return;}onRowClick(row);}}
                    onFocus={/** Update selected key from the current control state. */ ()=>{if(wide&&!selecting)setSelectedKey(row.key);}}
                    onPointerDown={/** Start the touch long-press gesture for this message. */ event=>startPress(event,row)}
                    onPointerMove={movePress}
                    onPointerUp={endPress}
                    onPointerCancel={endPress}
                    onPointerLeave={endPress}
                    onKeyDown={/** Apply the row action appropriate to the current layout. */ event=>{
                      if(event.key==='Enter'||event.key===' '){event.preventDefault();onRowClick(row);return;}
                      if(event.key==='ArrowDown'){event.preventDefault();focusSibling(event.currentTarget,1);return;}
                      if(event.key==='ArrowUp'){event.preventDefault();focusSibling(event.currentTarget,-1);}
                    }}>
                    <span className={'msg-icon tone-'+meta.tone} aria-hidden="true"><Icon size={15}/></span>
                    <span className="msg-main">
                      <span className="msg-title-line">
                        <strong className="msg-title">{row.item.title}</strong>
                        {!row.item.read&&<span className="msg-dot" aria-hidden="true"/>}
                      </span>
                      <span className="msg-meta">
                        {row.item.task_title?<span className="msg-task">{row.item.task_title}</span>:<span className="msg-task">{typeLabelOf(row.item.message_type)}</span>}
                        {row.item.actor?.name&&<><i aria-hidden="true"/><span>{row.item.actor.name}</span></>}
                      </span>
                      <span className="msg-excerpt">{row.item.text}</span>
                    </span>
                    <span className="msg-side">
                      <time className="msg-time" dateTime={row.item.created_at}>{relativeTime(row.item.created_at,now)}</time>
                      {selecting&&<span className="msg-check" aria-hidden="true"><CheckCircle2 size={13}/></span>}
                    </span>
                  </div>
                </li>;
              })}
            </ul>
          </section>
        )):<EmptyState
            error={loadError}
            query={query.trim()}
            filtered={Boolean(effectiveType||deferredQuery)}
            onRetry={/** Read fresh snapshots for both inbox roles. */ ()=>void inbox.refreshAll()}
            onReset={/** Update type from the current value or event. */ ()=>setType('')}
          />}
      </div>

      <aside className="msg-panel msg-detail" aria-label="消息详情">
        {!selected&&loading?<div className="msg-detail-empty" role="status">
          <Inbox size={26} aria-hidden="true"/>
          <strong>正在读取消息…</strong>
          <p>读取完成后，点按左侧任意一条即可在这里查看全文与操作。</p>
        </div>
        :selected?<MessageDetail row={selected} locked={locked} onOpen={/** Mark the selected unread message as viewed. */ ()=>{markViewed(selected);openRow(selected);}}
          onRead={/** Persist the requested edit or message operation. */ ()=>void inbox.write(selected.role,'read',[selected.item.id])}
          onPin={/** Persist the requested edit or message operation. */ ()=>void inbox.write(selected.role,selected.item.pinned_at?'unpin':'pin',[selected.item.id])}
          onDelete={/** Confirm and delete the selected message records. */ ()=>void removeRows([selected])}/>:
          <div className="msg-detail-empty">
            <Inbox size={26} aria-hidden="true"/>
            <strong>选择一条消息查看详情</strong>
            <p>左侧列表按置顶与时间排列；点按一行即可在这里阅读全文、置顶或删除。</p>
          </div>}
      </aside>
    </div>

    {selecting&&<div className="msg-selectbar" role="region" aria-label="多选操作">
      <span className="msg-selectcount">已选 {chosen.length}</span>
      <button type="button" className="msg-btn" disabled={!chosen.some(/** Test the entry against the MessagesInbox selection condition. */ row=>!row.item.read)} onClick={/** Apply the selected role-separated message operation. */ ()=>void writeMany(chosen,'read')}>
        <CheckCheck size={16} aria-hidden="true"/><span>标为已读</span>
      </button>
      <button type="button" className="msg-btn is-danger" disabled={!chosen.length} onClick={/** Confirm and delete the selected message records. */ ()=>void removeRows(chosen)}>
        <Trash2 size={16} aria-hidden="true"/><span>删除</span>
      </button>
      <button type="button" className="msg-btn" onClick={exitSelect}><span>取消</span></button>
    </div>}
  </div>;
}

/** Render inbox read failure or the appropriate empty-search explanation. */
function EmptyState({error,query,filtered,onRetry,onReset}:{error:boolean;query:string;filtered:boolean;onRetry:()=>void;onReset:()=>void}) {
  if(error)return <div className="msg-empty" role="alert">
    <span className="msg-empty-icon"><AlertTriangle size={20} aria-hidden="true"/></span>
    <strong>消息暂时读取失败</strong>
    <p>已读取到的消息不会丢失，稍后重新读取即可；如果持续失败，请联系管理员。</p>
    <button type="button" className="msg-btn" onClick={onRetry}><RefreshCw size={15} aria-hidden="true"/>重新读取</button>
  </div>;
  if(query)return <div className="msg-empty">
    <span className="msg-empty-icon"><Inbox size={20} aria-hidden="true"/></span>
    <strong>没有匹配「{query}」的消息</strong>
    <p>搜索会匹配标题、正文、任务名与指令原文。清空顶部搜索框即可恢复完整列表。</p>
  </div>;
  if(filtered)return <div className="msg-empty">
    <span className="msg-empty-icon"><Inbox size={20} aria-hidden="true"/></span>
    <strong>这个类型下没有消息</strong>
    <p>切换到其他类型，或查看全部类型。</p>
    <button type="button" className="msg-btn" onClick={onReset}>查看全部类型</button>
  </div>;
  return <div className="msg-empty">
    <span className="msg-empty-icon"><Inbox size={20} aria-hidden="true"/></span>
    <strong>收件箱是空的</strong>
    <p>收到安排、下派任务或对方更新进度时，消息会记录在这里。</p>
  </div>;
}

/** Render an accessible loading placeholder for the current list. */
function Skeleton() {
  return <div className="msg-skeleton" role="status" aria-label="正在读取任务消息">
    {[0,1,2,3,4,5].map(/** Render one list entry in Skeleton. */ index=><div className="msg-skeleton-row" key={index}>
      <span className="msg-skeleton-icon"/>
      <span className="msg-skeleton-lines"><span/><span/></span>
      <span className="msg-skeleton-time"/>
    </div>)}
  </div>;
}

/** Render selected message evidence and its available actions. */
function MessageDetail({row,locked,onOpen,onRead,onPin,onDelete}:{
  row:Row;locked:boolean;onOpen:()=>void;onRead:()=>void;onPin:()=>void;onDelete:()=>void;
}) {
  const item=row.item;
  const meta=iconOf(item.message_type);
  return <>
    <div className="msg-detail-head">
      <span className={'msg-type-chip tone-'+meta.tone}>{typeLabelOf(item.message_type)}</span>
      <span className="msg-role-chip">{ROLE_LABEL[row.role]}</span>
      {!item.read&&<span className="msg-unread-chip">未读</span>}
      {item.pinned_at&&<span className="msg-role-chip msg-pin"><Pin size={11} aria-hidden="true"/>已置顶</span>}
    </div>
    <h2 className="msg-detail-title">{item.title}</h2>
    <dl className="msg-facts">
      {item.task_title&&<><dt>任务</dt><dd>{item.task_title}</dd></>}
      {item.actor?.name&&<><dt>发起人</dt><dd>{item.actor.name}</dd></>}
      <dt>时间</dt><dd><time dateTime={item.created_at}>{fullTime(item.created_at)}</time></dd>
      <dt>来源</dt><dd>{ROLE_SHORT[row.role]==='收到'?'收到的安排与反馈':'发出事项的处理反馈'}</dd>
    </dl>
    <p className="msg-detail-text">{item.text}</p>
    {item.instruction&&<section className="msg-quote"><h3>指令原文</h3><p>{item.instruction}</p></section>}
    <div className="msg-detail-actions">
      <button type="button" className="msg-btn msg-btn-primary" onClick={onOpen} disabled={!item.task_id}
        title={item.task_id?'打开关联任务':'这条消息没有关联任务'}>
        <ArrowRight size={16} aria-hidden="true"/>查看任务
      </button>
      {!item.read&&<button type="button" className="msg-btn" onClick={onRead} disabled={locked}>
        <CheckCheck size={16} aria-hidden="true"/>标为已读
      </button>}
      {row.role==='leader'&&<button type="button" className="msg-btn" onClick={onPin} disabled={locked}>
        <Pin size={16} aria-hidden="true"/>{item.pinned_at?'取消置顶':'置顶'}
      </button>}
      <button type="button" className="msg-btn is-danger msg-detail-delete" onClick={onDelete} disabled={locked}>
        <Trash2 size={16} aria-hidden="true"/>删除
      </button>
    </div>
  </>;
}

/** Combine role snapshots and sort pinned and recent messages for display. */
function mergeRows(channels:Channels,segment:'all'|Role):Row[]{
  const rows:Row[]=[];
  for(const role of ROLES){
    if(segment!=='all'&&segment!==role)continue;
    for(const item of channels[role].data?.items??[])rows.push({key:role+':'+item.id,role,item});
  }
  rows.sort(/** Compare entries for the display order used by mergeRows. */ (left,right)=>{
    const pinDiff=pinAt(right.item)-pinAt(left.item);
    if(pinDiff)return pinDiff;
    return at(right.item)-at(left.item);
  });
  return rows;
}

/** Group messages into pinned and Shanghai calendar-day sections. */
function buildGroups(rows:Row[],now:number){
  const buckets:{key:string;label:string;rows:Row[]}[]=[
    {key:'pinned',label:'置顶',rows:[]},
    {key:'today',label:'今天',rows:[]},
    {key:'yesterday',label:'昨天',rows:[]},
    {key:'earlier',label:'更早',rows:[]},
  ];
  const todayKey=dayFmt.format(now);
  const yesterdayKey=dayFmt.format(now-86400000);
  for(const row of rows){
    if(row.item.pinned_at){buckets[0].rows.push(row);continue;}
    const time=at(row.item);
    if(!time){buckets[3].rows.push(row);continue;}
    const key=dayFmt.format(time);
    if(key===todayKey)buckets[1].rows.push(row);
    else if(key===yesterdayKey)buckets[2].rows.push(row);
    else buckets[3].rows.push(row);
  }
  return buckets.filter(/** Test the entry against the buildGroups selection condition. */ bucket=>bucket.rows.length>0);
}

/** Track a browser media query and remove its listener on cleanup. */
function useMediaQuery(text:string){
  const [match,setMatch]=useState(/** Initialize recovered or derived state for useMediaQuery. */ ()=>typeof window!=='undefined'&&window.matchMedia(text).matches);
  useEffect(/** Synchronize browser state for useMediaQuery with the current dependencies. */ ()=>{
    const media=window.matchMedia(text);
    /** Synchronize the responsive layout state with its media query. */
    const update=()=>setMatch(media.matches);
    update();
    media.addEventListener('change',update);
    return /** Remove the installed event listener during cleanup. */ ()=>media.removeEventListener('change',update);
  },[text]);
  return match;
}

/** Read and validate an account-bound role operation from persistent storage. */
function readPending(storage:Storage,slot:string,binding:string){
  const raw=storage.getItem(slot);
  if(raw===null)return null;
  const value=JSON.parse(raw);
  if(!value||value.binding!==binding||!value.body
    ||!['read','clear','pin','unpin'].includes(value.body.action)
    ||!Array.isArray(value.body.ids)||!value.body.ids.length
    ||typeof value.body.idempotency_key!=='string')
    throw Error('原消息证据无法核实，已停止写入。');
  return value as PendingWrite;
}

/** Initialize each role channel, blocking writes when its stored evidence is invalid. */
function initialChannels(binding:string):Channels{
  const channels={} as Channels;
  for(const role of ROLES){
    const channel:Channel={data:null,loading:true,busy:false,error:'',actionError:'',notice:'',pending:null,blocked:false};
    try{
      channel.pending=readPending(window.localStorage,slotFor(role,binding),binding);
    }catch{
      channel.blocked=true;
    }
    channels[role]=channel;
  }
  return channels;
}

/** Manage independent role snapshots and durable bulk-operation receipt recovery. */
function useInbox(api:FormalApi,binding:string){
  const stateRef=useRef<Channels|null>(null);
  if(!stateRef.current)stateRef.current=initialChannels(binding);
  const alive=useRef(true);
  const [,bump]=useState(0);
  useEffect(/** Synchronize browser state for useInbox with the current dependencies. */ ()=>{
    alive.current=true;
    return /** Release the resources and transient state owned by this operation. */ ()=>{alive.current=false;};
  },[]);
  /** Merge one role channel update and rerender only while the inbox is mounted. */
  const patch=(role:Role,next:Partial<Channel>)=>{
    const current=stateRef.current!;
    stateRef.current={...current,[role]:{...current[role],...next}};
    if(alive.current)bump(/** Advance the refresh counter to invalidate the previous read. */ value=>value+1);
  };
  /** Return the current state for one inbox role. */
  const channelOf=(role:Role)=>stateRef.current![role];
  /** Recover a role receipt before reading a fresh validated inbox snapshot. */
  const refreshRole=async(role:Role)=>{
    const current=channelOf(role);
    if(current.busy||!api.current)return;
    patch(role,{loading:true,error:''});
    let {pending,blocked,notice}=current;
    const hadPending=Boolean(pending);
    if(pending&&!blocked){
      try{
        const receipt=await api.api('/api/v1/'+role+'/messages/bulk-receipts/'+idPath(pending.body.idempotency_key));
        await verifyMessageReceipt(receipt,role,pending.body);
        if(!api.current)return;
        try{window.localStorage.removeItem(slotFor(role,binding));}catch{blocked=true;}
        pending=null;
        notice='原消息操作回执已核验，正在读取最新消息。';
      }catch(error){
        if(!api.current)return;
        notice=(error as {status?:number}).status===404
          ?'未查到已提交消息回执，原操作仍待核对；不会重新POST。'
          :errorText(error);
      }
    }
    try{
      const value=validInbox(await api.api('/api/v1/'+role+'/messages')) as InboxData;
      if(!api.current)return;
      patch(role,{data:value,loading:false,error:'',pending,blocked,notice:pending?notice:''});
      if(hadPending&&!pending){Toast.show({content:'消息操作已确认。',duration:2000});}
    }catch(error){
      if(!api.current)return;
      patch(role,{loading:false,error:errorText(error),pending,blocked,notice});
    }
  };
  /** Refresh both role channels and resolve when both reads settle. */
  const refreshAll=()=>Promise.all(ROLES.map(/** Build one derived entry for useInbox. */ role=>refreshRole(role))).then(/** Return the current undefined value. */ ()=>undefined);
  /** Persist a revision-bound role operation and preserve its original body on unknown results. */
  const write=async(role:Role,action:Action,ids:string[],options?:{silent?:boolean})=>{
    const current=channelOf(role);
    if(current.busy||current.blocked||current.pending||!api.current||!current.data)return false;
    if(!ids.length||ids.length>200)return false;
    // Keep the operation tied to this inbox revision and request key until its outcome is verified.
    const body={idempotency_key:crypto.randomUUID(),revision:current.data.revision,action,ids};
    const record:PendingWrite={binding,body};
    try{
      window.localStorage.setItem(slotFor(role,binding),JSON.stringify(record));
    }catch{
      patch(role,{blocked:true,actionError:options?.silent?'':'本机原消息证据不可读，仅可查询，不能写入。'});
      return false;
    }
    patch(role,{busy:true,actionError:'',notice:''});
    try{
      const value=validInbox(await api.api('/api/v1/'+role+'/messages/bulk',body)) as InboxData;
      if(!api.current)return false;
      try{window.localStorage.removeItem(slotFor(role,binding));}catch{/* 已确认提交成功，保留记录只会反复待核对 */}
      patch(role,{data:value,busy:false,pending:null,notice:''});
      if(!options?.silent)Toast.show({content:SUCCESS[action],duration:1800});
      return true;
    }catch(error){
      if(!api.current)return false;
      const status=(error as {status?:number}).status;
      if(typeof status==='number'&&Number.isInteger(status)&&status<500){
        try{window.localStorage.removeItem(slotFor(role,binding));}catch{patch(role,{blocked:true});}
        patch(role,{busy:false,pending:null,actionError:options?.silent?'':errorText(error)});
      }else{
        patch(role,{busy:false,actionError:options?.silent?'':errorText(error)});
      }
      if(status===409)void refreshRole(role);
      return false;
    }
  };
  return {channels:stateRef.current,channelOf,refreshAll,refreshRole,write};
}
