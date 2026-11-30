/**
 * Implements natural-language and precise assignment composition in the workbench.
 * Uses TextDispatchClient and actor-bound DraftStore records for polling and recovery.
 * Persist complete requests before sending and reconcile unknown outcomes with original keys.
 */
import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import {
  ArrowRight, Check, CheckCheck, ChevronRight, Clock, FileText, Keyboard,
  LoaderCircle, RefreshCw, Search, Send, TriangleAlert, Users, X,
} from 'lucide-react';
import { Button } from 'antd-mobile';
import {
  TextDispatchClient, enteredAtNow, beijingNowLabel, isDefinitelyRejected, errorCode,
  type DirectoryRevisions,
} from './client';
import { DraftStore, type Mode, type PendingWrite } from './store';
import {
  PHASE_LABELS, reasonLabel, departmentLabel, type Assignment,
  type DirectoryEmployee, type TextCommand, type TextDispatchCapability,
} from './types';
import './text-dispatch.css';

export interface TextDispatchComposeProps {
  client: TextDispatchClient;
  capability: TextDispatchCapability | null;
  binding: string;
  onOpen?: (kind: 'task', id: string) => void;
  onClose?: () => void;
  /** Demo-only scenario control (mock). Omitted in production. */
  scenario?: { current: string; set: (s: string) => void };
}

type FlowState =
  | 'idle' | 'submitting' | 'processing' | 'done'
  | 'needs_review' | 'blocked' | 'unknown' | 'failed' | 'cancelled';

const POLL_MS = 450;
// A write older than this cannot still be in flight (client timeout is 20s), so an empty
// receipt lookup is final and the original key may be dropped.
const DISCARD_AFTER_MS = 2 * 60 * 1000;
/** Return whether a structural error has HTTP status 404. */
const isNotFound = (error: unknown) => !!error && typeof error === 'object' && (error as { status?: unknown }).status === 404;
const SEARCH_DEBOUNCE_MS = 250;

/** Return whether a structural error represents an aborted operation. */
function isAbortError(error: unknown): boolean {
  return !!error && typeof error === 'object' && (error as { name?: string }).name === 'AbortError';
}

/** Translate command state into composer state and treat unrecognized states as unknown. */
function mapState(command: TextCommand): FlowState {
  const state = command.workflow?.state ?? command.state;
  switch (state) {
    case 'succeeded': return 'done';
    case 'needs_attention': return 'needs_review';
    case 'blocked': return 'blocked';
    case 'unknown': return 'unknown';
    case 'failed': return 'failed';
    case 'cancelled': return 'cancelled';
    case 'processing': return 'processing';
    default: return 'unknown';
  }
}

/** Render queued, extracting, and applying steps for the command phase. */
function PhaseSteps({ phase }: { phase: string | null | undefined }) {
  const steps = ['queued', 'extracting', 'applying'] as const;
  const activeIndex = steps.indexOf(phase as (typeof steps)[number]);
  return (
    <ol className="td-phases" aria-label="处理进度">
      {steps.map(/** Render the corresponding list item with its own identity and controls. */ (step, index) => {
        const done = activeIndex > index;
        const active = activeIndex === index;
        return (
          <li key={step} className={done ? 'done' : active ? 'active' : ''} aria-current={active ? 'step' : undefined}>
            <span className="td-phase-dot" aria-hidden="true">
              {done ? <Check size={12} /> : active ? <LoaderCircle size={12} className="td-spin" /> : index + 1}
            </span>
            <span>{PHASE_LABELS[step]}</span>
          </li>
        );
      })}
    </ol>
  );
}

/** Render command task links without claiming external notification delivery. */
function ResourceLinks({ command, onOpen }: { command: TextCommand; onOpen?: (kind: 'task', id: string) => void }) {
  const links = (command.resources ?? []).filter(/** Keep items satisfying this view or operation predicate. */ r => r.resource_kind === 'task');
  if (!links.length) return null;
  return (
    <div className="td-resources">
      <p className="td-split-note" role="status">
        <CheckCheck size={15} aria-hidden="true" />
        工作台事项已保存。外部通知尚未投递（本次仅工作台范围）。
      </p>
      {links.map(/** Render the corresponding list item with its own identity and controls. */ resource => (
        <button
          key={resource.resource_id}
          type="button"
          className="td-resource-link"
          onClick={/** Open the linked task for this click interaction. */ () => onOpen?.('task', resource.resource_id)}
        >
          <FileText size={16} aria-hidden="true" />
          <span className="td-resource-title">{resource.title || resource.resource_id}</span>
          <span className="td-resource-meta">{resource.assignee?.name ?? ''}{resource.no_due ? ' · 无截止时间' : ''}</span>
          <ChevronRight size={15} aria-hidden="true" />
        </button>
      ))}
    </div>
  );
}

/** Attach the Beijing offset to a minute-precision datetime-local value. */
function makeDueIso(value: string): string {
  // datetime-local is `YYYY-MM-DDTHH:mm` (16 chars); interpret as Beijing and add an explicit offset.
  return value.length === 16 ? value + ':00+08:00' : value;
}

/** Return the current Shanghai wall-clock minute for datetime-local fields. */
function beijingMinuteNow(): string {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hour12: false,
  }).formatToParts(new Date());
  /** Read one formatted Shanghai date/time part with an empty-string fallback. */
  const get = (t: string) => parts.find(/** Match the requested item using its identity or selection fields. */ p => p.type === t)?.value ?? '';
  return `${get('year')}-${get('month')}-${get('day')}T${get('hour')}:${get('minute')}`;
}

/** Require an explicit assignable flag before offering an employee. */
function isAssignable(person: DirectoryEmployee): boolean {
  return person.assignable === true;
}

/** Remount the composer when its actor binding changes to isolate account state. */
export function TextDispatchCompose(props: TextDispatchComposeProps) {
  return <ActorCompose key={props.binding} {...props} />;
}

/** Manage actor-bound drafts, directory revisions, submissions, polling, and receipt recovery. */
function ActorCompose({ client, capability, binding, onOpen, onClose, scenario }: TextDispatchComposeProps) {
  const store = useMemo(/** Create the memoized value for the current dependency set. */ () => new DraftStore(binding), [binding]);
  const [mode, setMode] = useState<Mode>('natural');
  const [drafts, setDrafts] = useState(/** Compute the initial component value without issuing a submission. */ () => store.loadDrafts());
  const [pending, setPending] = useState<PendingWrite | null>(/** Compute the initial component value without issuing a submission. */ () => store.loadPending());

  const [flow, setFlow] = useState<FlowState>(/** Compute the initial component value without issuing a submission. */ () => pending ? 'unknown' : 'idle');
  const [command, setCommand] = useState<TextCommand | null>(null);
  const [feedback, setFeedback] = useState('');
  const [reconciling,setReconciling]=useState(false);
  // Set only after a completed receipt lookup confirms the server has no record of the pending write.
  const [receiptMissing,setReceiptMissing]=useState(false);
  const reconcileRef=useRef(false);
  const reconcileController=useRef<AbortController|null>(null);

  const [title, setTitle] = useState(drafts.precise);
  const [assigneeId, setAssigneeId] = useState(drafts.preciseFields?.assigneeId ?? '');
  const [dueAt, setDueAt] = useState(drafts.preciseFields?.dueAt ?? '');
  const [noDue, setNoDue] = useState(drafts.preciseFields?.noDue ?? false);
  const [people, setPeople] = useState<DirectoryEmployee[]>([]);
  const [peopleQuery, setPeopleQuery] = useState('');
  const [revisions, setRevisions] = useState<DirectoryRevisions | null>(null);
  const [directoryError, setDirectoryError] = useState('');
  const [directoryTotal, setDirectoryTotal] = useState(0);
  const [directoryHasMore, setDirectoryHasMore] = useState(false);
  const [directoryPage, setDirectoryPage] = useState(0);
  const [directoryLoading, setDirectoryLoading] = useState(false);
  const [directorySearching, setDirectorySearching] = useState(false);
  const [directoryLoadingMore, setDirectoryLoadingMore] = useState(false);
  const [assignment, setAssignment] = useState<Assignment | null>(null);
  const [formErrors, setFormErrors] = useState<Record<string, string>>({});

  const busy = flow === 'submitting';
  const submittingRef = useRef(false);
  const pollInFlightRef = useRef(false);
  const disposedRef = useRef(false);
  const pollControllerRef = useRef<AbortController | null>(null);
  const searchAbortRef = useRef<AbortController | null>(null);
  const lastAppliedQueryRef = useRef('');
  const directoryEpoch = useRef(0);
  const commandEpoch = useRef(0);
  const [searchRetry, setSearchRetry] = useState(0);

  useEffect(/** Manage this component effect and its lifecycle cleanup. */ () => { store.saveDrafts({ ...drafts, preciseFields: { assigneeId, dueAt, noDue } }); }, [store, drafts, assigneeId, dueAt, noDue]);

  const naturalEnabled = capability?.text_command_dispatch_enabled === true;

  /** Update component drafts and their browser-stored copy together. */
  const persistDrafts = (next: { natural: string; precise: string }) => {
    setDrafts(next);
    store.saveDrafts(next);
  };

  /** Save natural-language text without replacing the precise draft. */
  const setNaturalText = (value: string) => persistDrafts({ ...drafts, natural: value });
  /** Save the precise title in its mode draft and visible field. */
  const setPreciseTitle = (value: string) => {
    persistDrafts({ ...drafts, precise: value });
    setTitle(value);
  };

  /** Clear pending state and the account-bound pending storage slot. */
  const clearPending = () => {
    setPending(null);
    store.savePending(null);
  };

  // Unknown results keep the persisted pending record so the user can query the original
  // receipt instead of blindly retrying. All other terminal states are definitive and clear it.
  /** Clear a pending request only when its result is definitive. */
  const settlePending = (state: FlowState) => { if (state !== 'unknown') clearPending(); };

  // Explicit safe GET refresh. A single in-flight guard prevents overlap with the poll
  // interval, and an AbortController lets unmount/cleanup cancel an outstanding read.
  /** Read command state under a single-flight guard and ignore obsolete responses. */
  const refreshCommand = async () => {
    if (!command?.id) return;
    if (pollInFlightRef.current || submittingRef.current) return;
    pollInFlightRef.current = true;
    const epoch = commandEpoch.current;
    const controller = new AbortController();
    pollControllerRef.current = controller;
    try {
      const current = await client.getTextCommand(command.id, controller.signal);
      if (disposedRef.current || controller.signal.aborted || epoch !== commandEpoch.current) return;
      setFeedback('');
      setCommand(current);
      const state = mapState(current);
      setFlow(state);
      if (state !== 'processing') settlePending(state);
    } catch {
      if (disposedRef.current || controller.signal.aborted || epoch !== commandEpoch.current) return;
      setFlow('unknown');
      setFeedback('读取处理状态失败，已暂停自动查询。原请求已保留，请刷新状态或查询原回执。');
    } finally {
      if (pollControllerRef.current === controller) pollControllerRef.current = null;
      pollInFlightRef.current = false;
    }
  };

  // ---- Poll loop (single interval, single in-flight read, cleaned up on unmount / terminal) ----
  useEffect(/** Manage this component effect and its lifecycle cleanup. */ () => {
    disposedRef.current = false;
    return /** Abort the outstanding request during lifecycle cleanup. */ () => {
      disposedRef.current = true;
      pollControllerRef.current?.abort();
      reconcileController.current?.abort();
      searchAbortRef.current?.abort();
      directoryEpoch.current++;
      commandEpoch.current++;
    };
  }, []);

  useEffect(/** Manage this component effect and its lifecycle cleanup. */ () => {
    if (flow !== 'processing' || !command?.id) return;
    /** Refresh command state only while the document is visible. */
    const tick = () => { if (document.visibilityState !== 'hidden') void refreshCommand(); };
    void tick();
    const interval = window.setInterval(tick, POLL_MS);
    /** Refresh command state when the document becomes visible. */
    const onVisible = () => { if (!document.hidden) void refreshCommand(); };
    document.addEventListener('visibilitychange', onVisible);
    return /** Stop the repeating timer during lifecycle cleanup. */ () => {
      window.clearInterval(interval);
      document.removeEventListener('visibilitychange', onVisible);
      pollControllerRef.current?.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [flow, command?.id]);

  // ---- Resume an interrupted write on mount ----
  useEffect(/** Keep component state and browser resources synchronized; update mode state. */ () => {
    if (!pending) return;
    setMode(pending.mode);
    void reconcileOriginal();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** Load the first employee page and capture its revision pair. */
  function loadDirectory() {
    if (revisions || directoryLoading) return;
    setDirectoryError('');
    setDirectoryLoading(true);
    void (/** Read directory revisions for the enclosing operation. */ async () => {
      try {
        const first = await client.loadDirectoryFirstPage();
        if (disposedRef.current) return;
        lastAppliedQueryRef.current = '';
        setRevisions({ rosterRevision: first.rosterRevision, authorizationRevision: first.authorizationRevision });
        setPeople(first.items.filter(isAssignable));
        setDirectoryTotal(first.total);
        setDirectoryHasMore(first.hasMore);
        setDirectoryPage(first.page);
      } catch (error) {
        setDirectoryError(error instanceof Error ? error.message : '通讯录未就绪');
      } finally {
        setDirectoryLoading(false);
      }
    })();
  }

  useEffect(/** Manage this component effect and its lifecycle cleanup. */ () => { if (mode === 'precise') loadDirectory(); /* eslint-disable-line react-hooks/exhaustive-deps */ }, [mode, revisions]);

  // Server-side search with debounce + abort. Never searches the local first page only.
  useEffect(/** Keep component state and browser resources synchronized; update directory loading more state. */ () => {
    if (mode !== 'precise' || !revisions) return;
    const q = peopleQuery.trim();
    // Older searches must not overwrite recipients belonging to a newer query.
    const epoch = ++directoryEpoch.current;
    searchAbortRef.current?.abort();
    setDirectoryLoadingMore(false);
    const timer = window.setTimeout(/** Update directory searching state when the scheduled callback runs. */ () => {
      if (lastAppliedQueryRef.current === q) { setDirectorySearching(false); return; }
      searchAbortRef.current?.abort();
      const controller = new AbortController();
      searchAbortRef.current = controller;
      setDirectorySearching(true);
      setDirectoryError('');
      void (/** Update assignee id state for the enclosing operation. */ async () => {
        try {
          const page = await client.loadAssignablePeople(revisions, q, 1, controller.signal);
          if (controller.signal.aborted || epoch !== directoryEpoch.current || disposedRef.current) return;
          lastAppliedQueryRef.current = q;
          setAssigneeId(/** Compute the next assignee id state from the previous value. */ id => page.items.some(/** Detect an item that meets the blocking or selection condition. */ person => person.id === id && isAssignable(person)) ? id : '');
          setPeople(page.items.filter(isAssignable));
          setDirectoryTotal(page.total);
          setDirectoryHasMore(page.hasMore);
          setDirectoryPage(page.page);
        } catch (error) {
          if (isAbortError(error) || epoch !== directoryEpoch.current || disposedRef.current) return;
          setDirectoryError('成员搜索失败，请重试。');
        } finally {
          if (epoch === directoryEpoch.current && !disposedRef.current) setDirectorySearching(false);
        }
      })();
    }, SEARCH_DEBOUNCE_MS);
    return /** Clear the outstanding timer during lifecycle cleanup. */ () => { window.clearTimeout(timer); searchAbortRef.current?.abort(); directoryEpoch.current++; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, revisions, peopleQuery, searchRetry]);

  /** Append a directory page only for the current query epoch and revisions. */
  async function loadMorePeople() {
    if (!revisions || !directoryHasMore || directoryLoadingMore || directorySearching || peopleQuery.trim() !== lastAppliedQueryRef.current) return;
    const epoch = directoryEpoch.current;
    setDirectoryLoadingMore(true);
    const next = directoryPage + 1;
    try {
      const page = await client.loadAssignablePeople(revisions, peopleQuery.trim(), next);
      if (disposedRef.current || epoch !== directoryEpoch.current) return;
      setPeople(/** Compute the next people state from the previous value. */ prev => [...prev, ...page.items.filter(isAssignable)]);
      setDirectoryPage(page.page);
      setDirectoryHasMore(page.hasMore);
      setDirectoryTotal(page.total);
    } catch {
      if (disposedRef.current || epoch !== directoryEpoch.current) return;
      setDirectoryError('加载更多成员失败，请重试。');
    } finally {
      if (!disposedRef.current && epoch === directoryEpoch.current) setDirectoryLoadingMore(false);
    }
  }

  /** Validate and persist the complete natural-language request before sending. */
  async function submitNatural() {
    const text = drafts.natural.trim();
    if (!text) { setFeedback('请先填写原始指令'); return; }
    if (text.length > 10000) { setFeedback('指令最多 10000 字'); return; }
    if (!naturalEnabled) { setFeedback('大模型不可用，无法自动理解并下派。请改用「精确下派」。'); return; }
    if (submittingRef.current || pending) return;
    if (!store.pendingReadable()) { setFeedback('无法读取上次提交记录，已停止发送。请恢复浏览器存储后重新打开，不要清除原记录。'); return; }
    if (!binding || !store.hasBinding()) {
      setFeedback('当前会话未绑定账号，无法安全保存提交记录，已停止发送。请重新登录后再试。');
      return;
    }
    setFeedback('');
    const idempotencyKey = crypto.randomUUID();
    const enteredAt = enteredAtNow();
    const write: PendingWrite = { mode: 'natural', idempotencyKey, enteredAt, text, savedAt: new Date().toISOString() };
    // A saved original key is required to recover an interrupted write without creating duplicates.
    if (!store.savePending(write)) {
      setFeedback('本地保存提交记录失败，已停止发送，未产生网络请求。请释放浏览器存储空间后重试。');
      return;
    }
    await sendNatural(write);
  }

  // Sends (or re-sends) a persisted natural write. Re-sending reuses the original idempotency key,
  // so the server returns the original receipt if the first attempt was actually stored.
  /** Send the original saved text and key, retaining unknown outcomes for lookup. */
  async function sendNatural(write: PendingWrite) {
    setCommand(null);
    setAssignment(null);
    setReceiptMissing(false);
    setPending(write);
    submittingRef.current = true;
    setFlow('submitting');
    try {
      const result = await client.createTextCommand({ idempotency_key: write.idempotencyKey, text: write.text, entered_at: write.enteredAt });
      if (disposedRef.current) return;
      if (result.request_key !== write.idempotencyKey || !result.id || !Number.isSafeInteger(result.version)) throw new Error('下派回执无法核对');
      setCommand(result);
      const withId: PendingWrite = { ...write, commandId: result.id };
      setPending(withId);
      store.savePending(withId);
      if (result.workflow?.state === 'processing') setFlow('processing');
      else { const state = mapState(result); setFlow(state); settlePending(state); }
    } catch (error) {
      if (disposedRef.current) return;
      if (isDefinitelyRejected(error)) {
        clearPending();
        persistDrafts({ ...drafts, natural: write.text });
        setMode('natural');
        setFlow('idle');
        setFeedback(error instanceof Error ? error.message : '未能下派，请核对后重试');
      } else {
        setFlow('unknown');
        setFeedback('下派结果待核对，原请求已保留，不会重复提交。');
      }
      return;
    } finally {
      submittingRef.current = false;
    }
  }

  /** Query original command or assignment receipts without creating another request. */
  async function reconcileOriginal() {
    if (!pending || reconcileRef.current || submittingRef.current) return;
    const original=pending;
    const controller=new AbortController();
    reconcileController.current=controller;
    reconcileRef.current=true;setReconciling(true);setReceiptMissing(false);setFeedback('正在查询上次提交的处理结果…');
    const timer=window.setTimeout(/** Abort the outstanding request when the scheduled callback runs. */ ()=>controller.abort(),15000);
    try {
      if(original.mode==='natural') {
        const found=original.commandId
          ? await client.getTextCommand(original.commandId,controller.signal).catch(/** Return the fallback or propagate an error that is not explicitly handled. */ error=>{if(isNotFound(error))return undefined;throw error;})
          : (await client.listTextCommands(controller.signal)).items.find(/** Match the requested item using its identity or selection fields. */ item=>item.request_key===original.idempotencyKey);
        if(disposedRef.current)return;
        if(controller.signal.aborted)throw Error('查询超时');
        if(!found) {setReceiptMissing(true);setFeedback(canDiscard(original)?'服务器没有这次提交的记录。可以按原请求重新提交（不会重复下派），或放弃这次提交并改回草稿。':'暂未查到这次提交，原请求可能仍在处理。可以按原请求重新提交（不会重复下派），或稍后再查询。');return;}
        if(found.request_key!==original.idempotencyKey || !found.id || !Number.isSafeInteger(found.version))throw Error('回执不匹配');
        const withId={...original,commandId:found.id};
        store.savePending(withId);setPending(withId);setCommand(found);
        const state=mapState(found);setFlow(state);setFeedback('');
        if(state!=='processing')settlePending(state);
      } else {
        const found=(await client.listAssignments(controller.signal)).items.find(/** Match the requested item using its identity or selection fields. */ item=>item.request_key===original.idempotencyKey);
        if(disposedRef.current)return;
        if(controller.signal.aborted)throw Error('查询超时');
        if(!found) {setReceiptMissing(true);setFeedback(canDiscard(original)?'服务器没有这次提交的记录。可以按原请求重新提交（不会重复下派），或放弃这次提交并改回草稿。':'暂未查到这次提交，原请求可能仍在处理。可以按原请求重新提交（不会重复下派），或稍后再查询。');return;}
        if(!found.id || !Number.isSafeInteger(found.version) || !found.task_saved || !found.resource_id)throw Error('回执尚未确认');
        setAssignment(found);setFlow('done');setFeedback('');clearPending();
      }
    } catch {
      if(!disposedRef.current)setFeedback('原回执暂时无法读取，请重新查询。原始内容和提交记录仍保留。');
    } finally {
      clearTimeout(timer);reconcileRef.current=false;
      if(!disposedRef.current)setReconciling(false);
      if(reconcileController.current===controller)reconcileController.current=null;
    }
  }

  /** Cancel processing, invalidate stale polls, and reconcile uncertain cancellation. */
  async function cancelNatural() {
    if (!command || command.workflow?.state !== 'processing' || submittingRef.current) return;
    submittingRef.current = true;
    commandEpoch.current++;
    pollControllerRef.current?.abort();
    try {
      const result = await client.cancelTextCommand(command.id, {
        idempotency_key: crypto.randomUUID(), version: command.version,
      });
      if (disposedRef.current) return;
      setCommand(result as TextCommand);
      const state = mapState(result);
      setFlow(state);
      if (state !== 'processing') settlePending(state);
    } catch {
      if (disposedRef.current) return;
      setFlow('unknown');
      setFeedback('取消结果待核对，请读取当前状态，不会重复提交。');
      const current = await client.getTextCommand(command.id).catch(/** Return the fallback or propagate an error that is not explicitly handled. */ () => null);
      if (!disposedRef.current && current) { setCommand(current); const state = mapState(current); setFlow(state); if (state !== 'processing') settlePending(state); }
    } finally {
      submittingRef.current = false;
    }
  }

  /** Require a visible assignable recipient and consistent future Beijing-time deadline choice. */
  function validatePrecise(): boolean {
    const errors: Record<string, string> = {};
    if (!title.trim()) errors.title = '请填写任务内容';
    if (!assigneeId) errors.assignee = '请选择接收人';
    if (!noDue && !dueAt) errors.due = '请选择截止时间，或明确勾选不设截止时间';
    if (noDue && dueAt) errors.due = '不能同时填写截止时间并勾选不设期限';
    if (assigneeId && !people.some(/** Detect an item that meets the blocking or selection condition. */ person => person.id === assigneeId && isAssignable(person))) errors.assignee = '请重新核对当前可见的接收人';
    if (directorySearching || directoryError || peopleQuery.trim() !== lastAppliedQueryRef.current) errors.assignee = '请等待成员查询成功后再下派';
    if (dueAt && !noDue) {
      const parsed = Date.parse(makeDueIso(dueAt));
      const now = Date.parse(beijingMinuteNow() + ':00+08:00');
      if (!Number.isFinite(parsed)) errors.due = '截止时间格式无效';
      else if (parsed <= now) errors.due = '截止时间不能早于当前北京时间';
    }
    setFormErrors(errors);
    return Object.keys(errors).length === 0;
  }

  /** Validate and persist an exact assignment request before sending. */
  async function submitPrecise() {
    if (!validatePrecise()) return;
    if (!revisions) { setDirectoryError('通讯录版本尚未核实，请先读取目录'); return; }
    if (submittingRef.current || pending) return;
    if (!store.pendingReadable()) { setFeedback('无法读取上次提交记录，已停止发送。请恢复浏览器存储后重新打开，不要清除原记录。'); return; }
    if (!binding || !store.hasBinding()) {
      setFeedback('当前会话未绑定账号，无法安全保存提交记录，已停止发送。请重新登录后再试。');
      return;
    }
    setFeedback('');
    const idempotencyKey = crypto.randomUUID();
    const write: PendingWrite = {
      mode: 'precise', idempotencyKey, enteredAt: enteredAtNow(), text: title.trim(),
      assigneeId, dueAt: noDue ? null : makeDueIso(dueAt), noDue,
      revisions, savedAt: new Date().toISOString(),
    };
    // A saved original key is required to recover an interrupted write without creating duplicates.
    if (!store.savePending(write)) {
      setFeedback('本地保存提交记录失败，已停止发送，未产生网络请求。请释放浏览器存储空间后重试。');
      return;
    }
    await sendPrecise(write);
  }

  // Sends (or re-sends) a persisted precise write with exactly the original payload and key.
  /** Send the saved assignment payload and revisions using its original key. */
  async function sendPrecise(write: PendingWrite) {
    if (!write.assigneeId || !write.revisions) { setFeedback('原提交记录缺少接收人或通讯录版本，无法按原请求重新提交。请放弃这次提交后重新填写。'); return; }
    setCommand(null);
    setAssignment(null);
    setReceiptMissing(false);
    setPending(write);
    submittingRef.current = true;
    setFlow('submitting');
    try {
      const result = await client.createAssignment({
        idempotency_key: write.idempotencyKey, title: write.text, assignee_id: write.assigneeId,
        due_at: write.dueAt ?? null, no_due: write.noDue === true,
        roster_revision: write.revisions.rosterRevision, authorization_revision: write.revisions.authorizationRevision,
      });
      if (disposedRef.current) return;
      if (result.request_key !== write.idempotencyKey || !result.id || !result.resource_id) throw new Error('下派回执无法核对');
      setAssignment(result);
      setFlow('done');
      clearPending();
    } catch (error) {
      if (disposedRef.current) return;
      if (isDefinitelyRejected(error)) {
        clearPending();
        persistDrafts({ ...drafts, precise: write.text });
        setTitle(write.text);
        setMode('precise');
        setFlow('idle');
        if (errorCode(error) === 'DIRECTORY_VERSION_CHANGED') {
          setRevisions(null); setPeople([]); setDirectoryTotal(0); setDirectoryHasMore(false); setDirectoryPage(0); setAssigneeId('');
          setFeedback('组织目录已更新，请重新读取后核对接收人。');
        } else {
          setFeedback(error instanceof Error ? error.message : '未能下派，请核对后重试');
        }
      } else {
        setFlow('unknown');
        setFeedback('下派结果待核对，原请求已保留，不会重复提交。');
      }
      return;
    } finally {
      submittingRef.current = false;
    }
  }

  /** Resend an explicitly missing receipt with the unchanged original payload and key. */
  async function resubmitOriginal() {
    if (!pending || !receiptMissing || reconciling || submittingRef.current) return;
    if (pending.mode === 'natural') await sendNatural(pending);
    else await sendPrecise(pending);
  }

  // Only offered after a lookup confirmed the server has no record. Restores the original
  // content as an editable draft and drops the pending record so a fresh submit is possible.
  /** Return whether a pending request exceeds the discard age threshold. */
  const canDiscard = (write: PendingWrite | null) => !!write && Date.now() - Date.parse(write.savedAt) >= DISCARD_AFTER_MS;

  /** Restore an old missing request to editable drafts after receipt lookup. */
  function discardOriginal() {
    if (!pending || !receiptMissing || reconciling || submittingRef.current || !canDiscard(pending)) return;
    const original = pending;
    if (original.mode === 'natural') {
      persistDrafts({ ...drafts, natural: original.text });
    } else {
      persistDrafts({ ...drafts, precise: original.text });
      setTitle(original.text);
      setAssigneeId(original.assigneeId ?? '');
      setNoDue(original.noDue === true);
      setDueAt(original.dueAt ? original.dueAt.slice(0, 16) : '');
    }
    clearPending();
    setReceiptMissing(false);
    setCommand(null);
    setAssignment(null);
    setFormErrors({});
    setMode(original.mode);
    setFlow('idle');
    setFeedback('已放弃上次提交，原内容已放回编辑框。核对后可重新下派。');
    if (original.mode === 'precise') loadDirectory();
  }

  /** Clear visible results and validation feedback before another edit. */
  function resetToIdle() {
    setFlow('idle');
    setFeedback('');
    setFormErrors({});
    setCommand(null);
    setAssignment(null);
  }

  /** Switch draft modes only when no unresolved or processing write blocks navigation. */
  function switchMode(next: Mode, preciseText?: string) {
    // Never hide an in-flight or unresolved write behind a mode switch.
    if (pending || flow === 'processing' || flow === 'submitting') return;
    if (flow === 'unknown' && pending) return;
    resetToIdle();
    setMode(next);
    if (next === 'precise') {
      setTitle(preciseText ?? drafts.precise);
      loadDirectory();
    }
  }

  const showPendingBanner = !!pending && flow === 'unknown';
  const processingCommand = command;
  const hasQuery = peopleQuery.trim() !== '';
  const resultsReady = hasQuery && !directorySearching && lastAppliedQueryRef.current === peopleQuery.trim();

  return (
    <div className="text-dispatch">
      <div className="td-tabs" role="tablist" aria-label="下派模式">
        <button role="tab" disabled={!!pending || flow==='processing' || busy} aria-selected={mode === 'natural'} className={mode === 'natural' ? 'active' : ''} onClick={/** Switch composition modes for this click interaction. */ () => switchMode('natural')}>
          <Keyboard size={15} aria-hidden="true" /><span className="td-tab-title">自然语言</span>
        </button>
        <button role="tab" disabled={!!pending || flow==='processing' || busy} aria-selected={mode === 'precise'} className={mode === 'precise' ? 'active' : ''} onClick={/** Switch composition modes for this click interaction. */ () => switchMode('precise')}>
          <Users size={15} aria-hidden="true" /><span className="td-tab-title">精确下派</span>
        </button>
      </div>

      {scenario && (
        <div className="td-demo-bar">
          <label>模拟场景
            <select value={scenario.current} onChange={/** Apply the change interaction to the current view. */ e => scenario.set(e.target.value)}>
              {['success', 'needs_review_person', 'needs_review_deadline', 'unknown', 'failed', 'blocked', 'slow'].map(/** Render the corresponding list item with its own identity and controls. */ s => <option key={s} value={s}>{s}</option>)}
            </select>
          </label>
        </div>
      )}

      {showPendingBanner && (
        <div className="td-banner" role="alert">
          <TriangleAlert size={16} aria-hidden="true" />
          <span>{feedback || '上次提交结果待核对。'}</span>
          
        </div>
      )}

      {flow === 'idle' && mode === 'natural' && (
        <form className="td-form td-natural-form" noValidate onSubmit={/** Submit the natural-language instruction for this submit interaction. */ e => { e.preventDefault(); void submitNatural(); }}>
          <div className="td-field">
            <div className="td-input-heading"><label htmlFor="td-natural">接下来，要做什么？</label><span>把工作交代清楚，人员和时间一起写进来。</span></div>
            <textarea id="td-natural" rows={6} maxLength={10000}
              placeholder="例如：请林知远明天下午完成设备巡检。"
              value={drafts.natural}
              onChange={/** Update natural text state for this change interaction. */ e => setNaturalText(e.target.value)}
              aria-invalid={!!feedback && !drafts.natural.trim()}
            />
            <div className="td-field-meta">
              <span>有不明确的信息，会请你补充</span><span>{drafts.natural.length} / 10000</span>
              {!naturalEnabled && <span className="td-muted">大模型不可用，自动下派已阻断</span>}
            </div>
          </div>
          {!naturalEnabled && (
            <div className="td-blocked" role="note">
              <TriangleAlert size={15} aria-hidden="true" />
              暂时无法理解文字指令，请改用「精确下派」逐项填写。
            </div>
          )}
          {feedback && <p className="td-feedback" role="alert">{feedback}</p>}
          <div className="td-footer">
            <Button type="submit" color="primary" block loading={busy} disabled={!drafts.natural.trim() || !naturalEnabled}>
              <span className="td-button-label">理解并下派<ArrowRight size={18} aria-hidden="true" /></span>
            </Button>
          </div>
        </form>
      )}

      {flow === 'idle' && mode === 'precise' && (
        <form className="td-form" noValidate onSubmit={/** Submit the precise assignment for this submit interaction. */ e => { e.preventDefault(); void submitPrecise(); }}>
          <div className="td-field">
            <label htmlFor="td-title">任务内容</label>
            <textarea id="td-title" rows={3} maxLength={1000}
              placeholder="明确要完成的任务"
              value={title} onChange={/** Update precise title state for this change interaction. */ e => setPreciseTitle(e.target.value)}
              aria-invalid={!!formErrors.title} aria-describedby={formErrors.title ? 'td-title-err' : undefined} />
            {formErrors.title && <p id="td-title-err" className="td-field-error" role="alert">{formErrors.title}</p>}
          </div>

          <div className="td-field">
            <label>接收人（当前可下派范围）</label>
            {!revisions && (
              <>
                <p className="td-muted">{directoryError || '正在读取通讯录与授权版本…'}</p>
                {directoryError && <button type="button" className="td-secondary" onClick={loadDirectory}>重新读取</button>}
              </>
            )}
            {revisions && (
              <>
                <div className="td-search">
                  <Search size={15} aria-hidden="true" />
                  <input value={peopleQuery} onChange={/** Update people query state for this change interaction. */ e => setPeopleQuery(e.target.value)} placeholder="输入姓名搜索" autoComplete="off" aria-label="搜索接收人" />
                  {directorySearching && <LoaderCircle size={14} className="td-spin td-search-spin" aria-hidden="true" />}
                </div>
                {hasQuery && !resultsReady && !directoryError && <p className="td-muted" role="status">正在查找…</p>}
                {resultsReady && <p className="td-muted">同名成员请核对部门与账号标识，无法确认时先向管理员核实。</p>}
                {(resultsReady || (!!assigneeId && people.some(/** Detect an item that meets the blocking or selection condition. */ person => person.id === assigneeId))) && <div className="td-people" role="radiogroup" aria-label="可选接收人">
                  {people.filter(/** Keep items satisfying this view or operation predicate. */ person => resultsReady || person.id === assigneeId).map(/** Render the corresponding list item with its own identity and controls. */ person => (
                    <label key={person.id} className={'td-person' + (assigneeId === person.id ? ' selected' : '')}>
                      <input type="radio" name="td-assignee" value={person.id} checked={assigneeId === person.id} onChange={/** Update assignee id state for this change interaction. */ () => { setAssigneeId(person.id); setFormErrors(/** Compute the next form errors state from the previous value. */ err => ({ ...err, assignee: '' })); }} />
                      <span className="td-person-name">{person.name}</span>
                      <span className="td-person-dept">{departmentLabel(person)}</span>
                      <span className="td-person-identity">账号标识：{person.id}</span>
                    </label>
                  ))}
                  {resultsReady && !people.length && !directorySearching && <p className="td-muted">没有匹配的成员</p>}
                </div>}
                {!hasQuery && <p className="td-muted">输入姓名或部门查找成员</p>}
                {resultsReady && directoryHasMore && (
                  <button type="button" className="td-secondary" onClick={/** Load the next directory page for this click interaction. */ () => void loadMorePeople()} disabled={directoryLoadingMore}>
                    加载更多（已显示 {people.length} / {directoryTotal}）
                  </button>
                )}
                {directoryError && <div><p className="td-field-error" role="alert">{directoryError}</p>
                  <button type="button" className="td-secondary" onClick={/** Update search retry state for this click interaction. */ () => { lastAppliedQueryRef.current = '\u0000'; setSearchRetry(/** Compute the next search retry state from the previous value. */ v => v + 1); }}>重试搜索</button>
                  <button type="button" className="td-secondary" onClick={/** Update assignee id state for this click interaction. */ () => { directoryEpoch.current++; searchAbortRef.current?.abort(); setAssigneeId(''); setPeopleQuery(''); setPeople([]); setRevisions(null); }}>重新读取通讯录</button>
                </div>}
              </>
            )}
            {formErrors.assignee && <p className="td-field-error" role="alert">{formErrors.assignee}</p>}
          </div>

          <div className="td-field">
            <label htmlFor="td-due">截止时间（北京时间）</label>
            <input id="td-due" type="datetime-local" value={dueAt} min={beijingMinuteNow()} disabled={noDue}
              onChange={/** Update due at state for this change interaction. */ e => { setDueAt(e.target.value); setFormErrors(/** Compute the next form errors state from the previous value. */ err => ({ ...err, due: '' })); }}
              aria-invalid={!!formErrors.due} aria-describedby={formErrors.due ? 'td-due-err' : undefined} />
            <div className="td-field-meta"><Clock size={13} aria-hidden="true" />当前北京时间 {beijingNowLabel()}</div>
            <label className="td-check">
              <input type="checkbox" checked={noDue} onChange={/** Update no due state for this change interaction. */ e => { setNoDue(e.target.checked); if (e.target.checked) setDueAt(''); setFormErrors(/** Compute the next form errors state from the previous value. */ err => ({ ...err, due: '' })); }} />
              不设截止时间
            </label>
            {formErrors.due && <p id="td-due-err" className="td-field-error" role="alert">{formErrors.due}</p>}
          </div>

          {feedback && <p className="td-feedback" role="alert">{feedback}</p>}
          <div className="td-footer">
            <Button type="submit" color="primary" block loading={busy} disabled={!title.trim() || !assigneeId || !revisions}>
              <span className="td-button-label">下派任务<ArrowRight size={18} aria-hidden="true" /></span>
            </Button>
          </div>
        </form>
      )}

      {flow === 'submitting' && (
        <div className="td-result" role="status" aria-live="polite">
          <div className="td-result-head">
            <span className="td-result-spinner"><LoaderCircle size={22} className="td-spin" aria-hidden="true" /></span>
            <div><h3>正在提交</h3><p>请求标识已保存，正在发送到服务端。</p></div>
          </div>
        </div>
      )}

      {flow === 'processing' && (
        <div className="td-result" role="status" aria-live="polite">
          <div className="td-result-head">
            <span className="td-result-spinner"><LoaderCircle size={22} className="td-spin" aria-hidden="true" /></span>
            <div><h3>正在理解并下派</h3><p>正在核对接收人、工作内容与完成时间。</p></div>
          </div>
          <PhaseSteps phase={processingCommand?.workflow?.phase} />
          <p className="td-original">{processingCommand?.text}</p>
          <div className="td-actions">
            <button type="button" className="td-secondary" disabled={busy} onClick={/** Cancel the processing command for this click interaction. */ () => void cancelNatural()}>取消下派</button>
            <button type="button" className="td-secondary" onClick={/** Read the latest command state for this click interaction. */ () => void refreshCommand()}><RefreshCw size={14} aria-hidden="true" />刷新状态</button>
          </div>
        </div>
      )}

      {flow === 'done' && (
        <div className="td-result td-result-ok" role="status" aria-live="polite">
          <div className="td-result-head"><CheckCheck size={22} aria-hidden="true" /><div><h3>{assignment ? '工作台事项已创建' : '已自动下派到工作台'}</h3><p>任务已保存 · 外部通知未投递（本次仅工作台范围）。</p></div></div>
          {assignment && (
            <button type="button" className="td-resource-link" onClick={/** Open the linked task for this click interaction. */ () => onOpen?.('task', assignment.resource_id!)}>
              <FileText size={16} aria-hidden="true" /><span className="td-resource-title">{assignment.title}</span>
              <span className="td-resource-meta">{assignment.no_due ? '无截止时间' : assignment.due_at ?? ''}</span><ChevronRight size={15} aria-hidden="true" />
            </button>
          )}
          {command && <ResourceLinks command={command} onOpen={onOpen} />}
        </div>
      )}

      {flow === 'needs_review' && (
        <div className="td-result td-result-review" role="status" aria-live="polite">
          <div className="td-result-head"><TriangleAlert size={22} aria-hidden="true" /><div><h3>补充信息后即可下派</h3><p>{reasonLabel(command?.code ?? command?.workflow?.code)}</p></div></div>
          <p className="td-original">{command?.text}</p>
          <p className="td-hint">本次尚未生成任务。可以修改原指令，或逐项选择接收人和截止时间。</p>
          <div className="td-actions">
            <button type="button" className="td-primary" onClick={/** Update natural text state for this click interaction. */ () => {setNaturalText(command?.text??drafts.natural);setMode('natural');resetToIdle();}}>修改原指令<ArrowRight size={15} aria-hidden="true" /></button>
            <button type="button" className="td-secondary" onClick={/** Switch composition modes for this click interaction. */ () => switchMode('precise', command?.text)}>改用精确下派</button>
          </div>
        </div>
      )}

      {flow === 'unknown' && (
        <div className="td-result td-result-error" role="alert">
          <div className="td-result-head"><TriangleAlert size={22} aria-hidden="true" /><div><h3>结果待核对</h3><p>{command?.code||command?.workflow?.code?reasonLabel(command.code??command.workflow.code):'尚未确认服务器处理结果'}</p></div></div>
          <p className="td-hint">{receiptMissing?'重新提交沿用原请求标识：服务器若已收到会直接返回原结果，不会生成第二个任务。':'先读取原提交的结果。确认未下派后，会显示修改入口；已下派则打开原任务。'}</p>
          <div className="td-recovery-original"><span>原始提交内容</span><p>{pending?.text??command?.text??'原始内容暂不可读取'}</p></div>
          <div className="td-actions">
            {pending && receiptMissing && !reconciling ? <>
              <button type="button" className="td-primary" disabled={busy} onClick={/** Resubmit the saved original request for this click interaction. */ ()=>void resubmitOriginal()}><Send size={16} aria-hidden="true"/>按原请求重新提交</button>
              {canDiscard(pending) ? <button type="button" className="td-secondary" disabled={busy} onClick={discardOriginal}>放弃，改回草稿</button> : <button type="button" className="td-secondary" disabled={busy} onClick={/** Apply the click interaction to the current view. */ ()=>void reconcileOriginal()}><RefreshCw size={14} aria-hidden="true"/>再次查询</button>}
            </> : pending ? <button type="button" className="td-primary" disabled={reconciling} onClick={/** Apply the click interaction to the current view. */ ()=>void reconcileOriginal()}><RefreshCw size={16} aria-hidden="true" className={reconciling?'td-spin':''}/>{reconciling?'正在查询…':'查询原回执'}</button> : command && <button type="button" className="td-secondary" onClick={/** Read the latest command state for this click interaction. */ () => void refreshCommand()}><RefreshCw size={14} aria-hidden="true" />刷新状态</button>}
          </div>
        </div>
      )}

      {(flow === 'blocked' || flow === 'failed') && (
        <div className="td-result td-result-error" role="alert">
          <div className="td-result-head"><TriangleAlert size={22} aria-hidden="true" /><div><h3>{flow === 'blocked' ? '已阻断' : '未下派'}</h3><p>{reasonLabel(command?.code ?? command?.workflow?.code) || '处理未完成，原始内容已保留。'}</p></div></div>
          {flow === 'blocked' && <p className="td-hint">大模型不可用或预算/授权未就绪，已明确阻断，未回退到本地规则。</p>}
          <div className="td-actions">
            {command && <button type="button" className="td-secondary" onClick={/** Read the latest command state for this click interaction. */ () => void refreshCommand()}><RefreshCw size={14} aria-hidden="true" />刷新状态</button>}
            <button type="button" className="td-primary" onClick={resetToIdle}>返回重新输入</button>
          </div>
        </div>
      )}

      {flow === 'cancelled' && (
        <div className="td-result" role="status">
          <div className="td-result-head"><Check size={22} aria-hidden="true" /><div><h3>已取消下派</h3><p>未生成任务，原始指令已保留可继续编辑。</p></div></div>
          <div className="td-actions"><button type="button" className="td-primary" onClick={resetToIdle}>返回重新输入</button></div>
        </div>
      )}

      <footer className="td-compose-foot">
        <span>{pending?'原提交已保留，核对完成后可继续编辑。':'草稿自动保留，可随时切换填写方式。'}</span>
        {onClose && <button type="button" className="td-ghost" onClick={onClose}><X size={14} aria-hidden="true" />关闭</button>}
      </footer>
    </div>
  );
}
