/**
 * Mount the React administration center and compose its pages, dialogs, and session gate.
 * Reads and writes admin APIs through api.js; server authorization remains authoritative.
 * Preserve version checks, mutation locks, and unsaved drafts when refreshing data.
 */
import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  Activity, ArrowLeft, ArrowUpRight, Building2, ChartNoAxesCombined, Check, CheckCheck, CheckCircle2, ChevronRight,
  ClipboardList, Clock3, Download, History, Inbox, Info, LayoutDashboard, Loader2, LogOut,
  Coins, Cpu, Eye, EyeOff, MessageSquareWarning, Moon, RefreshCw, Search, Settings2, ShieldCheck, Sun, TriangleAlert, UserCheck, Users, UserX, X,
} from 'lucide-react';
import { api, ApiError, download } from './api';
import { loginWithPassword } from './auth';
import { bytes, clockLabel, labels, timeLabel, tone, employmentError } from './format';
import Operations from './Operations';
import Feedback from './feedback';
import { Employment, EmploymentSummary } from './departure';
import './style.css';

const PAGES = [
  ['overview', '管理概览', LayoutDashboard],
  ['people', '人员与权限', Users],
  ['data', '任务与数据', ChartNoAxesCombined],
  ['runs', '运行状态', Activity],
  ['feedback', '问题反馈', MessageSquareWarning],
  ['usage', 'AI 用量', Coins],
  ['model', '模型与密钥', Cpu],
  ['settings', '设置与记录', Settings2],
];
const STATUS_TABS = [['all', '全部'], ['active', '已启用'], ['pending', '待启用'], ['disabled', '已停用'], ['absent', '不在通讯录'], ['departed', '已离职'], ['return_pending', '返岗待确认']];
const TASK_STATES = [
  ['all', '全部状态'], ['open', '待处理'], ['in_progress', '进行中'],
  ['returned', '待补全'], ['awaiting_acceptance', '待验收'], ['completed', '已完成'], ['overdue', '已逾期'],
];

/** Render a status badge using the shared label-to-color mapping. */
function Badge({ children }) {
  return <span className={'badge ' + tone(children)}><i />{children}</span>;
}

/** Render an empty-result message and optional recovery action. */
function Empty({ title = '没有符合条件的结果', text = '试试其他关键词，或清除筛选条件。', action }) {
  return <div className="empty"><Inbox size={30} /><h3>{title}</h3><p>{text}</p>{action}</div>;
}

/** Render a native modal or drawer and restore focus and scrolling on unmount. */
function Dialog({ title, subtitle, children, footer, onClose, drawer = false }) {
  const ref = useRef();
  const titleId = useId();
  useEffect(/** Open the native modal, lock body scrolling, and return focus restoration cleanup. */ () => {
    const focus = document.activeElement;
    ref.current.showModal();
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return /** Restore the previous body scroll setting and focused element. */ () => {
      document.body.style.overflow = overflow;
      focus?.focus?.();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      className={drawer ? 'drawer' : ''}
      aria-labelledby={titleId}
      onCancel={/** Prevent native cancellation and delegate dismissal to the dialog owner. */ (event) => { event.preventDefault(); onClose(); }}
      onClick={/** Dismiss only when the click lands on the dialog backdrop. */ (event) => { if (event.target === event.currentTarget) onClose(); }}
    >
      <div className="dialog-head">
        <div><h2 id={titleId}>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>
        <button className="icon-btn" aria-label="关闭" onClick={onClose}><X size={20} /></button>
      </div>
      <div className="dialog-body">{children}</div>
      {footer && <div className="dialog-foot">{footer}</div>}
    </dialog>
  );
}

/** Render name initials with a stable color derived from the member identifier. */
function Avatar({ person }) {
  const name = person?.name || '未命名';
  return <span className={'avatar tone-' + (Number((person?.id || '').slice(-2)) % 4 || 0)}>{name.slice(-2)}</span>;
}

/** Render a metric as a button when an action is supplied, otherwise as a static card. */
function Stat({ label, value, unit, note, icon: Icon, onClick }) {
  const Tag = onClick ? 'button' : 'div';
  return (
    <Tag className="stat" onClick={onClick}>
      <div className="stat-top"><span>{label}</span><Icon size={18} /></div>
      <strong>{value}<small>{unit}</small></strong>
      <div className="stat-note">{note}{onClick && <ArrowUpRight size={15} />}</div>
    </Tag>
  );
}

/** Render a section heading with an optional navigation action. */
function Section({ title, subtitle, action, onClick }) {
  return (
    <div className="section-head">
      <div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>
      {action && <button className="text-button" onClick={onClick}>{action}<ArrowUpRight size={15} /></button>}
    </div>
  );
}

/** Render a controlled search input with an explicit clear action. */
function SearchBox({ value, onChange, placeholder }) {
  return (
    <div className="search">
      <Search size={18} />
      <input aria-label={placeholder} placeholder={placeholder} value={value} onChange={/** Pass the search input value to its owner. */ (event) => onChange(event.target.value)} />
      {value && <button aria-label="清除搜索" onClick={/** Clear the controlled search value. */ () => onChange('')}><X size={15} /></button>}
    </div>
  );
}

/** Render daily created and completed task counts on a shared scale. */
function OverviewChart({ trend }) {
  const max = Math.max(4, ...trend.map(/** Extract the item.created field for the derived list. */ (item) => item.created));
  return (
    <div className="chart" role="img" aria-label={trend.map(/** Describe daily created and completed counts for the chart accessibility label. */ (item) => `${item.date} 创建 ${item.created} 项、完成 ${item.completed} 项`).join('；')}>
      <div className="chart-y">{[max, Math.round(max * 2 / 3), Math.round(max / 3), 0].map(/** Render one numeric tick on the task chart axis. */ (value) => <span key={value}>{value}</span>)}</div>
      <div className="chart-plot">
        <div className="chart-lines"><i /><i /><i /><i /></div>
        <div className="chart-bars">
          {trend.map(/** Render one daily chart entry from the current data. */ (item, index) => (
            <div className="chart-column" key={item.date}>
              <div className="bar-pair" title={`创建 ${item.created} 项，完成 ${item.completed} 项`}>
                <i style={{ height: (item.created / max) * 100 + '%' }} />
                <i style={{ height: (item.completed / max) * 100 + '%' }} />
              </div>
              <span>{index === trend.length - 1 ? '今天' : item.date.slice(5)}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

/** Render timestamped audit entries or the no-records state. */
function LogList({ logs }) {
  if (!logs.length) return <Empty title="还没有管理记录" text="开通、停用、交接和清理都会记录在这里。" />;
  return (
    <div className="log-list">
      {logs.map(/** Render one audit event with its actor and timestamp. */ (log) => (
        <article key={log.id}>
          <span className="log-mark"><History size={15} /></span>
          <div>
            <strong>{log.summary || log.action}</strong>
            <p>{log.action}</p>
            <small>{(log.actor && log.actor.name) || '系统'} · {clockLabel(log.at)}</small>
          </div>
        </article>
      ))}
    </div>
  );
}

/** Render the password login form or the current access and availability failure. */
function Gate({ phase, message, onLogin, onRetry, busy }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [visible, setVisible] = useState(false);
  const title = phase === 'login' ? '管理中心' : phase === 'disabled' ? '管理中心未启用' : '管理中心暂时无法打开';
  const text = phase === 'login'
    ? '使用管理员账号登录。'
    : phase === 'disabled'
      ? message || '当前账号没有管理中心权限。'
      : message || '请稍后重试。';
  return (
    <div className="gate">
      <div className="gate-card">
        <div className="gate-brand"><b>A1<span>·</span></b><h1>{title}</h1></div>
        <p className="body-copy">{text}</p>
        {phase === 'login' ? (
          <form className="admin-login" onSubmit={/** Submit credentials without navigation and clear the password afterward. */ async (event) => { event.preventDefault(); await onLogin(username, password); setPassword(''); }}>
            {message && <div className="notice error" role="alert">{message}</div>}
            <label className="field">用户名<input name="username" spellCheck={false} autoComplete="username" required value={username} onChange={/** Update username. */ event => setUsername(event.target.value)} /></label>
            <label className="field">密码<span className="secret-input"><input type={visible ? 'text' : 'password'} name="password" autoComplete="current-password" required value={password} onChange={/** Update password. */ event => setPassword(event.target.value)} /><button type="button" className="icon-btn" aria-label={visible ? '隐藏密码' : '显示密码'} onClick={/** Toggle password visibility without submitting the form. */ () => setVisible(!visible)}>{visible ? <EyeOff size={18} /> : <Eye size={18} />}</button></span></label>
            <button className="primary" disabled={busy} type="submit">{busy && <Loader2 size={18} className="spin" />}登录</button>
          </form>
        ) : (
          <button className="primary" onClick={onRetry}><RefreshCw size={18} />重新检查</button>
        )}
        <div className="gate-note"><ShieldCheck size={15} />仅限管理员。登录状态保持 12 小时，可随时退出。</div>
      </div>
    </div>
  );
}

/** Format integer micro-yuan costs, retaining a visible label for positive sub-cent amounts. */
function usageMoney(micro) {
  // The ledger stores millionths of a yuan; 10,000 units are one cent.
  if (micro === 0) return '¥0';
  if (micro > 0 && micro < 10000) return '<¥0.01';
  return '¥' + (micro / 1000000).toFixed(2).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
}

/** Format token counts using Chinese ten-thousand units for large totals. */
function usageTokens(tokens) {
  return tokens < 10000 ? tokens.toLocaleString('zh-CN') : (tokens / 10000).toFixed(1) + ' 万';
}

/** Load and render settled model costs, calls, and token totals for the selected range. */
function AiUsage({ onAuthError }) {
  const [days, setDays] = useState(30);
  const [retry, setRetry] = useState(0);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  useEffect(/** Load usage for this range and prevent older effects from updating the view. */ () => {
    let current = true;
    setLoading(true); setError('');
    api.aiUsage(days).then(/** Apply the successful response only while this effect remains current. */ value => {
      if (current) setData(value);
    }).catch(/** Report the request failure only while this effect remains current. */ problem => {
      if (!current) return;
      onAuthError(problem); setError(problem.message || '用量读取失败，请稍后重试');
    }).finally(/** Release the request loading state only for the current view. */ () => { if (current) setLoading(false); });
    return /** Invalidate pending responses when this effect is cleaned up. */ () => { current = false; };
  }, [days, retry, onAuthError]);
  const retryButton = <button className="button" onClick={/** Request a fresh load after a failed attempt. */ () => setRetry(/** Increment the retry trigger to request a new load. */ value => value + 1)}>重试</button>;
  let content;
  if (loading) content = <section className="panel"><p role="status">正在读取用量…</p></section>;
  else if (error) content = <section className="panel usage-error"><p role="alert">{error}</p>{retryButton}</section>;
  else if (!data?.available) content = <section className="panel usage-unavailable"><Empty title={{ NO_LIVE_MODEL: '当前没有启用大模型，暂无用量', LEDGER_MISSING: '还没有任何调用记录', LEDGER_UNREADABLE: '用量记录暂时读取失败，请稍后重试' }[data?.reason] || '用量暂时不可用'} text="" action={data?.reason === 'LEDGER_UNREADABLE' ? retryButton : undefined} /></section>;
  else {
    const { totals, daily, by_member: members, by_source: sources } = data;
    const max = Math.max(0, ...daily.map(/** Extract the item.cost_micro_cny field for the derived list. */ item => item.cost_micro_cny));
    const hasCalls = daily.some(/** Check whether the reporting range contains any model calls. */ item => item.calls > 0);
    const sourceCost = sources.reduce(/** Accumulate settled cost in integer micro-yuan. */ (sum, item) => sum + item.cost_micro_cny, 0);
    const sourceCalls = sources.reduce(/** Accumulate source call counts. */ (sum, item) => sum + item.calls, 0);
    const interval = days === 7 ? 1 : days === 30 ? 5 : 15;
    content = <div className="usage-loaded" data-days={data.days}>
      <div className="stat-grid">
        <Stat label="今日花费" value={usageMoney(totals.today.cost_micro_cny)} note="已结算调用" icon={Coins} />
        <Stat label="本月花费" value={usageMoney(totals.month.cost_micro_cny)} note="已结算调用" icon={Coins} />
        <Stat label="调用次数" value={totals.range.calls.toLocaleString('zh-CN')} note={totals.range.unknown_calls ? `结果未知 ${totals.range.unknown_calls.toLocaleString('zh-CN')} 次` : '全部已结算'} icon={Activity} />
        <Stat label="tokens" value={usageTokens(totals.range.tokens)} note="已结算调用" icon={Cpu} />
      </div>
      <section className="panel usage-daily"><Section title="每日花费" />
        {!hasCalls ? <Empty title="这段时间没有调用" text="" /> : <div className="chart usage-chart" role="group" aria-label="每日花费与调用次数">
          <div className="chart-y">{[max, max * 2 / 3, max / 3, 0].map(/** Render one currency tick on the usage chart axis. */ (value, index) => <span key={index}>{usageMoney(value)}</span>)}</div>
          <div className="chart-plot"><div className="chart-lines"><i /><i /><i /><i /></div><div className="chart-bars">
            {daily.map(/** Render one daily chart entry from the current data. */ (item, index) => {
              const label = `${item.date.slice(5).replace('-', '/')} 花费 ${usageMoney(item.cost_micro_cny)}，调用 ${item.calls.toLocaleString('zh-CN')} 次`;
              return <div className="chart-column" key={item.date}><div className="bar-single" role="img" title={label} aria-label={label}><i style={{ height: (max ? item.cost_micro_cny / max * 100 : 0) + '%' }} /></div><span>{index === daily.length - 1 ? '今天' : index % interval === 0 ? item.date.slice(5).replace('-', '/') : ''}</span></div>;
            })}
          </div></div>
        </div>}
      </section>
      <div className="usage-breakdown">
        <section className="panel usage-sources"><Section title="按来源" /><div className="usage-source-list">
          {[['recording', '录音指令'], ['text', '文字指令']].map(/** Render source totals with cost share, falling back to call share for zero cost. */ ([source, label]) => {
            const item = sources.find(/** Find usage totals for this recording or text source. */ row => row.source === source) || { calls: 0, cost_micro_cny: 0 };
            const ratio = sourceCost ? item.cost_micro_cny / sourceCost : sourceCalls ? item.calls / sourceCalls : 0;
            return <div className="usage-source" key={source}><span>{label}</span><b>{item.calls.toLocaleString('zh-CN')} 次 · {usageMoney(item.cost_micro_cny)}</b><div className="usage-meter" role="img" aria-label={`${label}占比 ${(ratio * 100).toFixed(1)}%`}><i style={{ width: ratio * 100 + '%' }} /></div></div>;
          })}
        </div></section>
        <section className="panel usage-members"><Section title="按成员" />{members.length ? <table className="usage-table"><thead><tr><th scope="col">成员</th><th scope="col">调用次数</th><th scope="col">tokens</th><th scope="col">花费</th></tr></thead><tbody>{members.map(/** Render one member usage row, muting deleted identities. */ item => <tr key={item.id || 'deleted'} className={item.id === null || item.name === '已删除的记录' ? 'muted' : undefined}><th scope="row">{item.name}</th><td>{item.calls.toLocaleString('zh-CN')}</td><td>{usageTokens(item.tokens)}</td><td>{usageMoney(item.cost_micro_cny)}</td></tr>)}</tbody></table> : <Empty title="还没有成员调用记录" text="" />}</section>
      </div>
    </div>;
  }
  return <div className="ai-usage"><div className="usage-range" role="group" aria-label="用量时间范围">{[7, 30, 90].map(/** Render a selectable usage reporting range. */ value => <button key={value} className="button" aria-pressed={days === value} onClick={/** Select the usage reporting range. */ () => setDays(value)}>近 {value} 天</button>)}</div>{content}</div>;
}

/** Manage provider activation and versioned key naming or deletion without retaining submitted secrets. */
function ModelSettings({ onToast, onAuthError }) {
  const [data, setData] = useState(null);
  const [form, setForm] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [keyName, setKeyName] = useState('');
  const [editing, setEditing] = useState(null);
  const [rename, setRename] = useState('');
  const [renameError, setRenameError] = useState('');
  const [deleting, setDeleting] = useState(null);
  const [mutationError, setMutationError] = useState('');
  const renameInput = useRef(null);
  const nameInput = useRef(null);
  useEffect(/** Synchronize rename input focus with the active editor. */ () => { if (editing) renameInput.current?.focus(); }, [editing]);
  /** Translate model and key failures into their management-specific messages. */
  const errorMessage = problem => ({
    VERSION_CONFLICT: '设置已被他人修改，已重新读取。',
    MODEL_KEY_IN_USE: '这把 Key 正在使用，先切换到其他 Key 再删除',
    MODEL_KEY_NAME_INVALID: '名称不能为空、不超过 30 字，且同一服务商内不能重名',
    MODEL_KEY_NOT_FOUND: '这把 Key 已不存在，已重新读取',
    MODEL_KEY_LIMIT: '最多保存 20 把 Key',
    MODEL_KEY_INVALID: 'API Key 无效，请检查后重试',
    MODEL_UNREACHABLE: '连接模型失败，原设置未改变',
    MODEL_PROVIDER_INVALID: '该模型暂未开放',
    MODEL_SETTINGS_NOT_CONFIGURED: '服务器尚未开启模型设置',
  }[problem.code] || problem.message);
  /** Reload model metadata and replace the selection with the active configuration. */
  const load = useCallback(async () => {
    setLoading(true);
    try { const value = await api.model(); setData(value); setForm({ provider: value.active.provider, model: value.active.model, key_id: value.active.key_id }); }
    catch (problem) { onAuthError(problem); setError(errorMessage(problem)); }
    finally { setLoading(false); }
  }, [onAuthError]);
  useEffect(/** Load model configuration when its loader changes. */ () => { load(); }, [load]);
  /** Require a nonempty name of at most 30 code points, unique within its provider. */
  const validName = (name, provider, id) => name.trim() && [...name.trim()].length <= 30 && !data.keys.some(/** Detect a case-insensitive duplicate key name within the same provider. */ item => item.provider === provider && item.id !== id && item.name.trim().toLowerCase() === name.trim().toLowerCase());
  /** Rename or delete a saved key using the current version, reloading after conflicts. */
  const manageKey = async (action, item) => {
    if (busy) return;
    if (action === 'rename' && !validName(rename, item.provider, item.id)) { setRenameError(errorMessage({ code: 'MODEL_KEY_NAME_INVALID' })); renameInput.current?.focus(); return; }
    setBusy(true); setMutationError(''); setRenameError('');
    try {
      const value = action === 'rename' ? await api.renameModelKey(item.id, { version: data.version, name: rename.trim() }) : await api.deleteModelKey(item.id, data.version);
      setData(value); setEditing(null); setDeleting(null);
      if (form.key_id && !value.keys.some(/** Check whether the draft still refers to a saved key. */ key => key.id === form.key_id)) { setForm({ ...form, key_id: value.keys.find(/** Find a remaining key for the selected provider. */ key => key.provider === form.provider)?.id || '' }); setKey(''); setKeyName(''); }
      onToast(action === 'rename' ? 'Key 名称已更新' : 'Key 已删除');
    } catch (problem) {
      onAuthError(problem);
      if (problem.status === 409 || problem.status === 404) { await load(); setEditing(null); setDeleting(null); setKey(''); setKeyName(''); }
      if (action === 'rename' && problem.code === 'MODEL_KEY_NAME_INVALID') setRenameError(errorMessage(problem));
      else setMutationError(errorMessage(problem));
    } finally { setBusy(false); }
  };
  /** Validate a new key name and activate the selection using the current settings version. */
  const save = async () => {
    if (busy) return;
    if (!form.key_id && !validName(keyName, form.provider)) { setError(errorMessage({ code: 'MODEL_KEY_NAME_INVALID' })); nameInput.current?.focus(); return; }
    setBusy(true); setError('');
    try {
      const value = await api.activateModel({ version: data.version, provider: form.provider, model: form.model, ...(form.key_id ? { key_id: form.key_id } : { api_key: key, key_name: keyName.trim() }) });
      setData(value); setForm({ provider: value.active.provider, model: value.active.model, key_id: value.active.key_id }); setKey(''); setKeyName('');
      /** Find the active provider for the activation message label. */
      /** Find the active provider whose model list supplies the activation message. */
      /** Find the active model metadata in the returned configuration. */
      onToast(`已切换到 ${value.providers.find(item => item.id === value.active.provider)?.label} · 模型 ${value.providers.find(item => item.id === value.active.provider)?.models.find(item => item.id === value.active.model)?.label || value.active.model}，连接正常`);
    } catch (problem) {
      onAuthError(problem);
      if (problem.status === 409 || problem.status === 404) { await load(); setKey(''); setKeyName(''); setError(errorMessage(problem)); }
      else setError(errorMessage(problem));
    } finally { setBusy(false); }
  };
  if (loading) return <section className="panel"><p role="status">正在读取…</p></section>;
  if (!data) return <section className="panel"><p role="alert">{error}</p><button className="button" onClick={/** Clear the previous error and retry loading model configuration. */ () => { setError(''); load(); }}>重试</button></section>;
  const provider = data.providers.find(/** Find the provider currently selected in the model draft. */ item => item.id === form.provider);
  const providerKeys = data.keys.filter(/** Keep saved keys belonging to the selected provider. */ item => item.provider === form.provider);
  const status = { ok: ['green', '可用'], unverified: ['amber', '未验证'], error: ['red', '不可用'] }[data.status] || ['amber', '未验证'];
  /** Keep saved keys belonging to this provider. */
  return <div className="settings-grid model-settings">
    <div>
      <section className="panel"><Section title="当前使用" />
        <div className="review-box"><p>服务商<b>{data.providers.find(/** Find the active provider metadata in the returned configuration. */ item => item.id === data.active.provider)?.label}</b></p><p>模型<b>{data.providers.find(/** Find the active provider metadata in the returned configuration. */ item => item.id === data.active.provider)?.models.find(/** Find the active model metadata in the returned configuration. */ item => item.id === data.active.model)?.label || data.active.model}</b></p><p>状态<span className={'badge ' + status[0]}><i />{status[1]}</span></p><p>最近检测<b>{data.checked_at ? clockLabel(data.checked_at) : '尚未检测'}</b></p></div>
      </section>
      <section className="panel"><Section title="① 选服务商" /><fieldset className="provider-grid" disabled={busy}><legend>选择服务商</legend>{data.providers.map(/** Render one provider option from the current data. */ item => <label key={item.id} title={item.note || undefined} className={'provider-card' + (form.provider === item.id ? ' selected' : '') + (!item.models.length ? ' unavailable' : '')}><input type="radio" name="provider" value={item.id} disabled={!item.models.length} checked={form.provider === item.id} onChange={/** Select the provider or saved key and clear unsubmitted secret fields and errors. */ () => { setForm({ provider: item.id, model: item.models[0].id, key_id: data.keys.find(/** Prefer the active saved key when selecting this provider. */ key => key.provider === item.id && key.in_use)?.id || data.keys.find(/** Find a saved key belonging to this provider. */ key => key.provider === item.id)?.id || '' }); setKey(''); setKeyName(''); setError(''); }} /><span><strong>{item.label}</strong><small className={data.keys.some(/** Check whether this provider has any saved keys. */ key => key.provider === item.id) ? 'provider-configured' : ''}>{!item.models.length ? (item.note || '暂未开放') : data.keys.some(/** Check whether this provider has any saved keys. */ key => key.provider === item.id) ? `已保存 ${data.keys.filter(key => key.provider === item.id).length} 把 Key` : '未配置'}</small>{data.active.provider === item.id && <em className="badge">使用中</em>}</span></label>)}</fieldset></section>
      <section className="panel provider-form">
        <Section title="② 选模型" />
        <label className="field">模型<select name="model" value={form.model} disabled={busy || !provider.models.length} onChange={/** Update the model or key selection and clear its validation error. */ event => { setForm({ ...form, model: event.target.value }); setError(''); }}>{provider.models.map(/** Render one labeled selector option. */ item => <option key={item.id} value={item.id}>{item.label}</option>)}</select></label>
        <Section title="③ API Key" />
        {providerKeys.length > 0 && <fieldset className="key-options" disabled={busy}><legend>选择 API Key</legend>
          {providerKeys.map(/** Render a saved-key radio option with masked metadata. */ item => <label className="key-choice" key={item.id}><input type="radio" name="key_id" value={item.id} checked={form.key_id === item.id} onChange={/** Select the provider or saved key and clear unsubmitted secret fields and errors. */ () => { setForm({ ...form, key_id: item.id }); setKey(''); setKeyName(''); setError(''); }} /><span><strong>{item.name}</strong><code>{item.masked || `••••${item.last4}`}</code><small>更新时间：{item.updated_at ? clockLabel(item.updated_at) : '尚无记录'}</small></span></label>)}
          <label className="key-choice"><input type="radio" name="key_id" value="" checked={!form.key_id} onChange={/** Update the model or key selection and clear its validation error. */ () => { setForm({ ...form, key_id: '' }); setError(''); }} /><span>新增 Key</span></label>
        </fieldset>}
        {!form.key_id && <><label className="field">名称<input ref={nameInput} name="key_name" autoComplete="off" required placeholder="例如：正式账号…" value={keyName} disabled={busy} onChange={/** Update the new key name and clear its validation error. */ event => { setKeyName(event.target.value); setError(''); }} /></label>
        <label className="field">API Key<input name="api_key" autoComplete="off" spellCheck={false} type="password" required value={key} disabled={busy} onChange={/** Update the unsubmitted secret and clear its validation error. */ event => { setKey(event.target.value); setError(''); }} /></label></>}
        {error && <div className="notice error" role="alert">{error}</div>}
        <div className="savebar"><span>保存时自动检测连接，成功后启用。</span><button className="primary" disabled={busy || !provider.models.length || (!form.key_id && !key.trim())} onClick={save}>{busy && <Loader2 className="spin" size={18} aria-hidden="true" />}{busy ? '正在检测连接…' : '保存并启用'}</button></div>
      </section>
      <section className="panel stored-keys"><Section title="已存储的密钥" />
        {mutationError && <div className="notice error" role="alert">{mutationError}</div>}
        {data.keys.length ? <div className="stored-key-list">{data.keys.map(/** Render one saved key from the current data. */ item => <div className="stored-key-row" key={item.id} data-key-id={item.id}>
          <div className="stored-key-info"><strong>{data.providers.find(/** Find the provider label for this saved key. */ provider => provider.id === item.provider)?.label} · {item.name}</strong>{item.in_use && <span className="badge">使用中</span>}{item.id === 'legacy' && <span className="badge">服务器文件</span>}<code>{item.masked || `••••${item.last4 || ''}`}</code><small>更新时间：{item.updated_at ? clockLabel(item.updated_at) : '尚无记录'}</small></div>
          {item.id !== 'legacy' && (editing === item.id ? <form className="key-rename" onSubmit={/** Submit the key rename without navigating away. */ event => { event.preventDefault(); manageKey('rename', item); }}>
            <label className="field">新名称<input ref={renameInput} name="rename_key" autoComplete="off" value={rename} disabled={busy} aria-invalid={!!renameError} aria-describedby={renameError ? 'rename-error' : undefined} onChange={/** Update the key rename draft and clear its validation error. */ event => { setRename(event.target.value); setRenameError(''); }} onKeyDown={/** Cancel key renaming on Escape only when no mutation is running. */ event => { if (event.key === 'Escape' && !busy) { event.preventDefault(); setEditing(null); } }} /></label>
            {renameError && <p id="rename-error" className="notice error" role="alert">{renameError}</p>}
            <div className="stored-key-actions"><button className="button" disabled={busy} type="submit">保存</button><button className="button" disabled={busy} type="button" onClick={/** Cancel the active key rename. */ () => setEditing(null)}>取消</button></div>
          </form> : <div className="stored-key-actions"><button className="button" disabled={busy} onClick={/** Open the rename editor with the saved name and clear previous errors. */ () => { setEditing(item.id); setRename(item.name); setRenameError(''); setMutationError(''); }}>重命名</button><button className="button key-delete" disabled={busy || item.in_use} title={item.in_use ? '正在使用，先切换到其他 Key 再删除' : undefined} onClick={/** Select the key for deletion confirmation and clear previous errors. */ () => { setDeleting(item); setMutationError(''); }}>删除</button></div>)}
        </div>)}</div> : <Empty title="还没有保存任何 API Key" text="保存并启用服务商后，密钥会显示在这里。" />}
        {deleting && <Dialog title="删除 Key" onClose={/** Close deletion confirmation only when no mutation is running. */ () => { if (!busy) setDeleting(null); }} footer={<><button className="button" disabled={busy} onClick={/** Cancel key deletion confirmation. */ () => setDeleting(null)}>取消</button><button className="button key-delete" disabled={busy} onClick={/** Submit deletion of the confirmed saved key. */ () => manageKey('delete', deleting)}>{busy ? '正在删除…' : '确认删除'}</button></>}><p className="key-delete-name">{deleting.name}</p><p>删除后无法恢复，用到这把 Key 的设置需要重新填写。</p>{mutationError && <p role="alert" className="notice error">{mutationError}</p>}</Dialog>}
      </section>

    </div>
    <aside className="panel scope-guide"><Section title="说明" /><ul><li>只有管理员能修改</li><li>服务器会保存最近 50 次修改的时间和操作人</li><li>Key 无效时录音会转为人工确认，不会丢失</li><li>保存时会自动检测连接，失败不会切换</li></ul></aside>
  </div>;
}

/** Load one 50-member page using the supplied filters. */
const memberLoader = (params) => api.members({ ...params, page_size: 50 });
/** Load one 50-task page using the supplied filters. */
const taskLoader = (params) => api.tasks({ ...params, page_size: 50 });
/** Load diagnostics and adapt the nested case page to the shared list shape. */
const qualityLoader = async (params) => {
  const value = await api.quality({ ...params, page_size: 50 });
  return { ...value, items: value.cases.items, total: value.cases.total };
};
/** Load one 50-file storage page using the supplied filters. */
const storageLoader = (params) => api.storage({ ...params, page_size: 50 });
/** Load one 50-entry audit page using the supplied filters. */
const auditLoader = (params) => api.audit({ ...params, page_size: 50 });

/** Maintain filtered pagination and discard responses superseded by newer requests. */
function useList(loader, initial, onAuthError, enabled = true) {
  const [filters, setFilters] = useState(initial);
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [meta, setMeta] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  const seq = useRef(0);
  const filtersRef = useRef(filters);
  const pageRef = useRef(0);
  filtersRef.current = filters;
  pageRef.current = page;

  /** Replace or append a page only while its request sequence is still current. */
  const fetchPage = async (reset) => {
    const token = ++seq.current;
    setLoading(true);
    setError(null);
    try {
      const nextPage = reset ? 1 : pageRef.current + 1;
      const value = await loader({ ...filtersRef.current, page: nextPage });
      // Only the newest request may replace or append data after rapid filter or page changes.
      if (token !== seq.current) return;
      setItems(/** Replace the list on reset or append the newly loaded page. */ (previous) => (reset ? value.items : [...previous, ...value.items]));
      setTotal(value.total || 0);
      setPage(nextPage);
      setMeta(value);
    } catch (problem) {
      if (token !== seq.current) return;
      setError(problem);
      onAuthError(problem);
    } finally {
      if (token === seq.current) setLoading(false);
    }
  };

  useEffect(/** Synchronize filtered list loading with the debounce timer. */ () => {
    if (!enabled) return;
    const timer = setTimeout(/** Run the deferred list reload after the debounce interval. */ () => fetchPage(true), 250);
    return /** Cancel the pending timer when this effect is cleaned up. */ () => clearTimeout(timer);
    // Filters are the only trigger; fetchPage reads the latest values via refs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filters, enabled]);

  return { filters, setFilters, items, total, page, meta, loading, error, more: /** Append the next page using the current filters. */ () => fetchPage(false), reload: /** Reload the first page with the current filters. */ () => fetchPage(true) };
}

/** Create a revocation request key with a fallback for browsers without randomUUID. */
function newRevokeKey() {
  const random = typeof crypto !== 'undefined' && crypto.randomUUID
    ? crypto.randomUUID()
    : Date.now().toString(36) + Math.random().toString(36).slice(2);
  return 'admin-center-revoke-' + random;
}

/** Create a grant request key with a fallback for browsers without randomUUID. */
function newGrantKey() {
  const random = typeof crypto !== 'undefined' && crypto.randomUUID
    ? crypto.randomUUID()
    : Date.now().toString(36) + Math.random().toString(36).slice(2);
  return 'admin-center-grant-' + random;
}

/** Edit member policy and confirm delegate changes using versioned, repeatable requests. */
function PersonEditor({ person: initialPerson, members, onClose, onSave, onRevoke, onGrant, busy, grantBusy }) {
  const [person, setPerson] = useState(initialPerson);
  const employmentBlocked = ['departed', 'return_pending'].includes(person.status) || ['departed', 'return_pending'].includes(person.employment?.status);
  const [draft, setDraft] = useState({
    enabled: person.status === 'active',
    role: person.role === 'viewer' ? 'viewer' : 'employee',
    dispatch_scope: person.dispatch_scope,
    note: person.note || '',
  });
  const [handover, setHandover] = useState('keep');
  const [target, setTarget] = useState('');
  const [step, setStep] = useState('');
  const [revoking, setRevoking] = useState(false);
  const [revokeError, setRevokeError] = useState('');
  const [granting, setGranting] = useState(false);
  const [grantError, setGrantError] = useState('');
  // Keep each key stable for this editor instance so an explicit retry identifies the same request.
  const [idempotencyKey] = useState(newRevokeKey);
  const [grantKey] = useState(newGrantKey);
  const backRef = useRef(null);
  const triggerRef = useRef(null);
  const restoreFocus = useRef(false);
  const reducing = !draft.enabled || draft.role === 'viewer';
  const needsHandover = reducing && person.open_tasks > 0;
  const candidates = members.filter(/** Check that the member is an eligible handover target. */ (item) => item.id !== person.id && item.assignable);
  const isDelegate = person.role === 'delegate';
  // Owner and administrator policies are protected here; the backend remains the permission boundary.
  const readOnly = person.is_owner || person.role === 'admin';
  const grantBlocker = person.delegate_grant_blocker === 'slots_full'
    ? '负责人席位已满（2/2）且已绑定原成员；当前版本不支持改授其他成员。'
    : person.delegate_grant_blocker === 'real_directory'
      ? '仅支持企业钉钉通讯录中在职的真实成员；模拟账号或名册外成员不能授予。'
      : person.delegate_grant_blocker === 'task_permission'
        ? '请先启用任务权限（员工角色、仅被下派）并保存后再授予。'
        : '';
  const dirty = draft.enabled !== (person.status === 'active')
    || draft.role !== (person.role === 'viewer' ? 'viewer' : 'employee')
    || draft.dispatch_scope !== person.dispatch_scope
    || (draft.note || '') !== (person.note || '');
  const grantDisabled = employmentBlocked || !person.delegate_grantable || dirty || busy || granting;

  useEffect(/** Move focus into confirmation and restore the trigger when returning to details. */ () => {
    if (step) {
      restoreFocus.current = true;
      backRef.current?.focus();
    } else if (restoreFocus.current) {
      restoreFocus.current = false;
      triggerRef.current?.focus();
    }
  }, [step]);

  /** Return to member details and clear grant or revocation errors. */
  const stepBack = () => {
    setStep('');
    setRevokeError('');
    setGrantError('');
  };

  /** Return from confirmation or close the member editor. */
  const close = () => {
    if (step) stepBack();
    else onClose();
  };

  /** Revoke delegate access using the editor request key and selected task handover policy. */
  const revoke = async () => {
    setRevoking(true);
    setRevokeError('');
    try {
      await onRevoke({
        version: person.delegate_version,
        idempotency_key: idempotencyKey,
        ...(person.open_tasks > 0 ? { handover_mode: handover, ...(handover === 'reassign' ? { handover_to: target } : {}) } : {}),
      });
    } catch (problem) {
      setRevokeError(problem?.message || '撤销失败，请重试。');
    } finally {
      setRevoking(false);
    }
  };

  /** Retry pending visibility removal using the existing revocation request key. */
  const retryVisibility = async () => {
    setRevoking(true);
    setRevokeError('');
    try {
      await onRevoke({
        version: person.delegate_slot_version,
        idempotency_key: idempotencyKey,
      });
    } catch (problem) {
      setRevokeError(problem?.message || '可见范围同步失败，请重试。');
    } finally {
      setRevoking(false);
    }
  };

  /** Grant delegate access using the slot version and the editor request key. */
  const grant = async () => {
    setGranting(true);
    setGrantError('');
    try {
      await onGrant({ version: person.delegate_slot_version ?? 0, idempotency_key: grantKey });
    } catch (problem) {
      setGrantError(problem?.message || '授予失败，请重试。');
    } finally {
      setGranting(false);
    }
  };

  const confirmHandover = person.open_tasks > 0 && handover === 'reassign' && !target;

  return (
    <Dialog
      drawer
      title={step === 'revoke' ? '撤销负责人权限' : step === 'grant' ? '授予负责人权限' : (readOnly ? '成员信息' : '成员管理')}
      subtitle={`${person.name} · ${person.is_owner ? '管理空间' : (person.department || '未分配部门')}`}
      onClose={close}
      footer={step === 'revoke' ? (
        <>
          <button ref={backRef} className="button" onClick={stepBack} disabled={revoking}>返回</button>
          <button className="danger-button" disabled={revoking || confirmHandover} onClick={revoke}>
            {revoking && <Loader2 size={16} className="spin" />}确认撤销负责人权限
          </button>
        </>
      ) : step === 'grant' ? (
        <>
          <button ref={backRef} className="button" onClick={stepBack} disabled={granting || grantBusy}>返回</button>
          <button className="primary" disabled={granting || grantBusy} onClick={grant}>
            {granting && <Loader2 size={16} className="spin" />}<UserCheck size={16} />确认授予负责人权限
          </button>
        </>
      ) : readOnly ? <button className="button" onClick={onClose}>关闭</button> : isDelegate ? (
        <>
          <button className="button" onClick={onClose}>关闭</button>
          <button ref={triggerRef} className="danger-button" onClick={/** Open revocation confirmation with the default handover choice and cleared errors. */ () => { setStep('revoke'); setHandover('keep'); setTarget(''); setRevokeError(''); }}>
            <UserX size={16} />撤销负责人权限
          </button>
        </>
      ) : (
        <>
          <button className="button" onClick={onClose}>取消</button>
          <button
            className="primary"
            disabled={employmentBlocked || !dirty || busy || (needsHandover && handover === 'reassign' && !target)}
            onClick={/** Submit the member policy draft with its version and required handover choice. */ () => onSave({
              version: person.policy_version,
              enabled: draft.enabled,
              role: draft.role,
              dispatch_scope: draft.dispatch_scope,
              note: draft.note || null,
              ...(needsHandover ? { handover_mode: handover, ...(handover === 'reassign' ? { handover_to: target } : {}) } : {}),
            })}
          >
            {busy && <Loader2 size={16} className="spin" />}保存修改
          </button>
        </>
      )}
    >
      <div className="identity">
        <Avatar person={person} />
        <div><h3>{person.name}</h3><p>{person.is_owner ? '管理空间' : (person.department || '未分配部门')} · {labels.status(person.status)}</p></div>
        <Badge>{labels.status(person.status)}</Badge>
      </div>
      {step === 'revoke' ? (
        <>
          <div className="notice amber" role="alert">
            <TriangleAlert size={20} />
            <div>
              <strong>{person.open_tasks > 0 ? `该成员还有 ${person.open_tasks} 项未完成任务` : '该成员当前没有未完成任务'}</strong>
              <p>撤销后，此人将无法在钉钉工作台看到 A1；并立即失去负责人权限，已有登录会话在下次请求时失效，且不能再次登录工作台。需要时可由所有者在本页重新授予。</p>
            </div>
          </div>
          {person.open_tasks > 0 && (
            <>
              <label className="field">任务处理方式
                <select aria-label="撤销后的任务处理方式" value={handover} onChange={/** Select how existing tasks should be handled when access is reduced. */ (event) => setHandover(event.target.value)}>
                  <option value="keep">保留现有任务（仍归属该成员）</option>
                  <option value="reassign">交接给其他成员</option>
                </select>
                <small>{handover === 'keep' ? '对方失去登录资格后，保留的任务仍需由管理员跟进。' : '交接会按现有任务引擎更新任务，并向接手成员发送通知。'}</small>
              </label>
              {handover === 'reassign' && (
                <label className="field">接手成员
                  <select aria-label="接手成员" value={target} onChange={/** Select the member who will receive handover or custodial responsibility. */ (event) => setTarget(event.target.value)}>
                    <option value="">选择可下派成员</option>
                    {candidates.map(/** Render one labeled selector option. */ (item) => <option key={item.id} value={item.id}>{item.name} · {item.department || '未分配部门'}</option>)}
                  </select>
                </label>
              )}
            </>
          )}
          {revokeError && <div className="notice error" role="alert"><TriangleAlert size={18} />{revokeError}</div>}
        </>
      ) : step === 'grant' ? (
        <>
          <div className="notice amber" role="alert">
            <ShieldCheck size={20} />
            <div>
              <strong>授予后，{person.name}将获得负责人工作台登录权限</strong>
              <p>授予后，此人可在钉钉工作台看到 A1。</p>
              <p>负责人可以创建和分配任务，并查看授权范围内的任务数据。授权只适用于企业钉钉通讯录中在职的真实成员，且该成员需保持任务权限启用。</p>
            </div>
          </div>
          <div className="review-box">
            <p><span>工作台登录</span><b>可登录（负责人）</b></p>
            <p><span>任务权限</span><b>需保持启用</b></p>
            <p><span>负责人席位</span><b>{person.delegate_slots_used} / 2 已使用</b></p>
            <p><span>身份要求</span><b>企业钉钉在职成员</b></p>
          </div>
          {person.delegate_slot && <p className="body-copy">该成员已有负责人席位，本次授予会恢复原席位，不会新增占用；撤销前的旧登录会话不会恢复。</p>}
          {grantError && <div className="notice error" role="alert"><TriangleAlert size={18} />{grantError}</div>}
        </>
      ) : (
        <>
          <Employment person={person} onMember={/** Replace the editor snapshot and policy draft after an employment change. */ value => { setPerson(value); setDraft({ enabled: value.status === 'active', role: value.role === 'viewer' ? 'viewer' : 'employee', dispatch_scope: value.dispatch_scope, note: value.note || '' }); }} onClose={onClose} Dialog={Dialog} Badge={Badge} SearchBox={SearchBox} />
          <div className="review-box">
            <p><span>角色</span><b>{labels.role(person.role)}</b></p>
            <p><span>数据范围</span><b>仅本人</b></p>
            <p><span>工作台登录</span><b>{person.is_owner ? '所有者' : (person.login_enabled ? (person.is_delegate ? '可登录（负责人）' : '可登录（企业成员）') : '不可登录')}</b></p>
            <p><span>接收任务</span><b>{person.assignable ? '允许' : '不允许'}</b></p>
            <p><span>负责人席位</span><b>{person.delegate_slots_used} / 2 已使用</b></p>
            <p><span>未完成任务</span><b>{person.open_tasks} 项</b></p>
          </div>
          {person.delegate_visibility_pending && (
            <div className="notice amber" role="alert">
              <TriangleAlert size={20} />
              <div>
                <strong>钉钉工作台可见范围待同步</strong>
                <p>该成员已撤销负责人权限，但钉钉侧移除尚未确认。重试只会移除可见范围，不会恢复其工作台登录资格。</p>
                <button className="button" disabled={revoking} onClick={retryVisibility}>
                  {revoking && <Loader2 size={16} className="spin" />}重试同步
                </button>
                {revokeError && <p className="muted">{revokeError}</p>}
              </div>
            </div>
          )}
          {isDelegate ? (
            <>
              <div className="notice"><Info size={18} />该成员是已授权的负责人。负责人权限由所有者在此撤销；撤销后可在成员详情中重新授予。</div>
              <div className="stop-zone">
                <h3>负责人权限</h3>
                <p>撤销只收回负责人授权，不删除历史任务。撤销后该成员会立即失去工作台登录资格。</p>
              </div>
            </>
          ) : readOnly ? (
            <div className="notice"><ShieldCheck size={18} />{person.is_owner ? '所有者账号不能在这里停用或降级。' : '管理员角色由运维配置，不能在这里停用或降级。'}</div>
          ) : (
            <>
              <label className="field">任务权限状态
                <select aria-label="任务权限状态" disabled={employmentBlocked} value={draft.enabled ? 'active' : 'disabled'} onChange={/** Update the editable member policy field from the selected input. */ (event) => setDraft({ ...draft, enabled: event.target.value === 'active' })}>
                  <option value="active">已启用任务权限</option>
                  <option value="disabled">已停用</option>
                </select>
                {employmentBlocked && <small>已离职，需先撤销离职或确认返岗</small>}
                <small>此设置同时控制工作台登录与任务权限：停用后该成员不能登录，也不能被指派新任务。历史记录保留，所有者不能停用。</small>
              </label>
              <label className="field">角色
                <select aria-label="角色" value={draft.role} onChange={/** Update the editable member policy field from the selected input. */ (event) => setDraft({ ...draft, role: event.target.value })}>
                  <option value="employee">员工</option>
                  <option value="viewer">只读</option>
                </select>
                <small>只读成员可以查看自己的任务，但不能接收新任务或提交进展。管理员与负责人角色不在此扩容。</small>
              </label>
              <label className="field">数据范围
                <select aria-label="数据范围" value="self" disabled>
                  <option value="self">仅本人（当前可强制执行的范围）</option>
                </select>
                <small>员工端只返回本人任务；更宽范围需要新的授权与发布。</small>
              </label>
              <label className="field">下派范围
                <select aria-label="下派范围" value={draft.dispatch_scope} onChange={/** Update the editable member policy field from the selected input. */ (event) => setDraft({ ...draft, dispatch_scope: event.target.value })}>
                  <option value="assigned">仅被下派</option>
                  <option value="none">不可下派</option>
                </select>
                <small>不可下派会阻止新任务和交接目标选择；已有任务保留。</small>
              </label>
              <label className="field">备注
                <input aria-label="备注" maxLength={500} value={draft.note} onChange={/** Update the editable member policy field from the selected input. */ (event) => setDraft({ ...draft, note: event.target.value })} placeholder="可选，仅管理员可见" />
              </label>
              {needsHandover && (
                <div className="notice amber">
                  <TriangleAlert size={20} />
                  <div>
                    <strong>还有 {person.open_tasks} 项未完成任务</strong>
                    <p>停用或改为只读前，请选择保留现有任务，或交接给其他可下派成员。</p>
                    <label className="field">处理方式
                      <select aria-label="任务处理方式" value={handover} onChange={/** Select how existing tasks should be handled when access is reduced. */ (event) => setHandover(event.target.value)}>
                        <option value="keep">保留现有任务（成员停用）</option>
                        <option value="reassign">交接给其他成员</option>
                      </select>
                    </label>
                    {handover === 'reassign' && (
                      <label className="field">接手成员
                        <select aria-label="接手成员" value={target} onChange={/** Select the member who will receive handover or custodial responsibility. */ (event) => setTarget(event.target.value)}>
                          <option value="">选择可下派成员</option>
                          {candidates.map(/** Render one labeled selector option. */ (item) => <option key={item.id} value={item.id}>{item.name} · {item.department || '未分配部门'}</option>)}
                        </select>
                        <small>交接会按现有任务引擎更新任务并产生员工通知。</small>
                      </label>
                    )}
                  </div>
                </div>
              )}
              <div className="stop-zone">
                <h3>负责人权限</h3>
                <p>负责人可以登录负责人工作台、创建和分配任务。此操作不改变任务权限设置，也不等于自动启用任务权限。</p>
                <p className="muted">{person.delegate_slot
                  ? `该成员已有负责人席位（当前 ${person.delegate_slots_used} / 2 占用）；重新授予会恢复原席位，不会新增占用。`
                  : `当前负责人席位 ${person.delegate_slots_used} / 2 已使用。`}</p>
                <button ref={triggerRef} className="button" disabled={grantDisabled} onClick={/** Open delegate grant confirmation and clear its previous error. */ () => { setStep('grant'); setGrantError(''); }}>
                  <UserCheck size={16} />授予负责人权限
                </button>
                {!person.delegate_grantable && grantBlocker && <p className="muted">{grantBlocker}</p>}
                {person.delegate_grantable && dirty && <p className="muted">请先保存当前修改；负责人授权不会自动保存任务权限或备注。</p>}
              </div>
            </>
          )}
        </>
      )}
    </Dialog>
  );
}

/** Show task history and versioned archive or restore actions for closed tasks. */
function TaskDetail({ task: initialTask, onClose, onChanged }) {
  const [task, setTask] = useState(initialTask);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [needsRead, setNeedsRead] = useState(false);
  const lock = useRef(false);
  const closed = ['completed', 'cancelled'].includes(task.status);
  /** Archive or restore the task once, requiring a fresh read after any failure. */
  const mutate = async () => {
    // Block duplicate writes and require a fresh snapshot after an uncertain archive result.
    if (lock.current || needsRead) return;
    lock.current = true; setBusy(true); setError('');
    try {
      const value = await api.archiveTask(task.id, { version: task.version, idempotency_key: 'admin-archive-' + crypto.randomUUID() }, task.archived);
      setTask(/** Merge the returned task and archive status into the existing snapshot. */ previous => ({ ...previous, ...value.item, archived: value.archived }));
      setConfirm(false); onChanged();
    } catch (problem) { setError(employmentError(problem)); setNeedsRead(true); }
    finally { lock.current = false; setBusy(false); }
  };
  /** Read a fresh task snapshot before allowing another archive or restore action. */
  const read = async () => {
    if (lock.current) return;
    lock.current = true; setBusy(true);
    try { setTask(await api.task(task.id)); setNeedsRead(false); setConfirm(false); setError(''); }
    catch (problem) { setError(employmentError(problem)); }
    finally { lock.current = false; setBusy(false); }
  };
  return (
    <Dialog drawer title="任务详情" subtitle={task.id} onClose={onClose} footer={<><button className="button" onClick={onClose}>关闭详情</button>{closed && <button className="button" disabled={busy || needsRead} onClick={/** Open or cancel the operation confirmation. */ () => setConfirm(true)}>{task.archived ? '恢复' : '归档'}</button>}{needsRead && <button className="button" disabled={busy} onClick={read}>重新读取状态</button>}</>}>
      {error && <p className="notice error" role="alert">{error}</p>}
      {confirm && <Dialog title={task.archived ? '恢复任务' : '归档任务'} onClose={/** Dismiss confirmation only while no task mutation holds the lock. */ () => { if (!lock.current) setConfirm(false); }} footer={<><button className="button" disabled={busy} onClick={/** Open or cancel the operation confirmation. */ () => setConfirm(false)}>取消</button>{needsRead ? <button className="button" disabled={busy} onClick={read}>重新读取状态</button> : <button className="primary" disabled={busy} onClick={mutate}>{busy ? '正在提交…' : task.archived ? '确认恢复' : '确认归档'}</button>}</>}><p className="body-copy">{task.archived ? '恢复后，任务将回到双方的当前任务列表，原有状态保留。' : '将同时为创建人与接收人归档，任务数据保留，可在历史归档中查看。'}</p>{error && <p className="notice error" role="alert">{error}</p>}</Dialog>}
      <div className="task-detail-head">
        <Badge>{task.overdue ? '已逾期' : labels.state(task.status)}</Badge>
        <h3 className="detail-title">{task.title}</h3>
      </div>
      <div className="review-box">
        <p><span>执行人</span><b>{task.person_name || '—'}</b></p>
        <p><span>部门</span><b>{task.department || '未分配部门'}</b></p>
        <p><span>创建</span><b>{clockLabel(task.created_at)}</b></p>
        <p><span>截止</span><b>{task.no_due ? '无截止时间' : clockLabel(task.due_at)}</b></p>
        <p><span>进度</span><b>{task.progress_percent || 0}%</b></p>
        <p><span>附件</span><b>{task.attachments?.length || 0} 个</b></p>
      </div>
      {task.blockers && <div className="notice amber"><TriangleAlert size={18} />当前受阻：{task.blockers}</div>}
      {task.description && <><h3>任务说明</h3><p className="body-copy">{task.description}</p></>}
      <h3>处理情况</h3>
      {task.progress?.length ? (
        <ol className="case-timeline">
          {task.progress.slice(-8).reverse().map(/** Render a recent task progress entry with author and optional artifact. */ (item, index) => (
            <li key={item.id || index}>
              <strong>{(item.author && item.author.name) || '成员'}</strong> · {clockLabel(item.updated_at)}
              <p>{item.content}</p>
              {item.artifact && <small>成果：{item.artifact}</small>}
            </li>
          ))}
        </ol>
      ) : <p className="body-copy">还没有进展记录。</p>}
      <h3>操作记录</h3>
      {task.timeline?.length ? (
        <ol className="case-timeline">
          {task.timeline.slice(0, 12).map(/** Render one history event from the current data. */ (item, index) => (
            <li key={index}><strong>{item.event}</strong> · {clockLabel(item.at)}<small>{(item.actor && item.actor.name) || '系统'}</small></li>
          ))}
        </ol>
      ) : <p className="body-copy">没有可见的审计记录。</p>}
      <div className="notice"><Info size={18} />管理页可为双方归档或恢复已闭环任务。任务执行、验收和附件在工作台完成。</div>
    </Dialog>
  );
}

/** Own the admin session, navigation, page data, settings drafts, and mutation workflows. */
export default function App() {
  const [phase, setPhase] = useState('loading');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [session, setSession] = useState(null);
  const [overview, setOverview] = useState(null);
  const [feedbackCount, setFeedbackCount] = useState(null);
  const [settings, setSettings] = useState(null);
  const [page, setPage] = useState(/** Resolve the initial admin page from a supported hash. */ () => (PAGES.some(/** Check that the URL hash names a supported admin page. */ ([id]) => id === location.hash.slice(1)) ? location.hash.slice(1) : 'overview'));
  const [theme, setTheme] = useState(/** Read the saved admin theme for initial rendering. */ () => localStorage.getItem('a1-admin-theme') || 'light');
  const [days, setDays] = useState(7);
  const [query, setQuery] = useState('');
  const [department, setDepartment] = useState('全部部门');
  const [taskState, setTaskState] = useState('all');
  const [taskScope, setTaskScope] = useState('all');
  const [peopleStatus, setPeopleStatus] = useState('all');
  const [activeOnly, setActiveOnly] = useState(false);
  const [selected, setSelected] = useState([]);
  const [modal, setModal] = useState(null);
  const [toast, setToast] = useState('');
  const [settingsTab, setSettingsTab] = useState('规则');
  const [auditCategory, setAuditCategory] = useState('admin');
  const [auditQuery, setAuditQuery] = useState('');
  const [taskDetail, setTaskDetail] = useState(null);
  const [caseDetail, setCaseDetail] = useState(null);
  const [settingsDraft, setSettingsDraft] = useState(null);
  const [saveBusy, setSaveBusy] = useState(false);
  const [grantBusy, setGrantBusy] = useState(false);
  const settingsSaving = useRef(false);
  const [archive, setArchive] = useState(null);
  const [archiveDraft, setArchiveDraft] = useState(null);
  const [archiveBusy, setArchiveBusy] = useState(false);
  const [archiveError, setArchiveError] = useState('');
  const [archiveRetry, setArchiveRetry] = useState(0);
  const archiveSaving = useRef(false);
  const [overviewLoad, setOverviewLoad] = useState({ loading: true, error: '' });
  const [overviewRetry, setOverviewRetry] = useState(0);
  const [settingsError, setSettingsError] = useState('');
  const [settingsRetry, setSettingsRetry] = useState(0);
  const settingsDirty = !!settingsDraft && !!settings && ['require_approval','new_member_role','new_member_dispatch_scope','note'].some(/** Detect a changed policy field while treating absent text as empty. */ key => (settingsDraft[key] ?? '') !== (settings[key] ?? ''));
  const archiveDirty = !!archiveDraft && !!archive && ((archiveDraft.enabled !== (archive.auto_archive_days !== null)) || (archiveDraft.enabled && Number(archiveDraft.days) !== archive.auto_archive_days));
  const archiveValid = !archiveDraft?.enabled || (Number.isInteger(Number(archiveDraft.days)) && Number(archiveDraft.days) >= 30 && Number(archiveDraft.days) <= 365);
  useEffect(/** Register a leave-page guard only while either settings draft is dirty. */ () => {
    if (!settingsDirty && !archiveDirty) return;
    /** Ask the browser to confirm leaving while settings drafts have unsaved changes. */
    const protect = event => { event.preventDefault(); event.returnValue = ''; };
    window.addEventListener('beforeunload', protect);
    return /** Remove the event subscriptions when this effect is cleaned up. */ () => window.removeEventListener('beforeunload', protect);
  }, [settingsDirty, archiveDirty]);
  const toastTimer = useRef();

  /** Display a toast and replace the previous dismissal timer. */
  const tell = useCallback((text) => {
    clearTimeout(toastTimer.current);
    setToast(text);
    toastTimer.current = setTimeout(/** Dismiss the current toast after its display interval. */ () => setToast(''), 4000);
  }, []);
  useEffect(/** Load model configuration when its loader changes. */ () => /** Cancel the pending timer when this effect is cleaned up. */ () => clearTimeout(toastTimer.current), []);

  /** Route structured authentication failures to the login or access-denied gate. */
  const authError = useCallback((problem) => {
    if (!(problem instanceof ApiError)) return;
    if (problem.status === 401) setPhase('login');
    if (problem.status === 403) {
      setMessage(problem.message);
      setPhase('disabled');
    }
  }, []);

  useEffect(/** Refresh feedback counts every minute while authenticated and abort on cleanup. */ () => {
    if (phase !== 'ready') return;
    const controller = new AbortController();
    /** Read the open-feedback count while this request remains active. */
    const refresh = () => api.feedbackSummary(controller.signal).then(/** Apply the successful response only while the request is not aborted. */ value => {
      if (!controller.signal.aborted) setFeedbackCount(value.open_count);
    }).catch(/** Report the request failure unless the request was aborted. */ problem => {
      if (!controller.signal.aborted) {
        setFeedbackCount(null);
        authError(problem);
      }
    });
    refresh();
    const timer = setInterval(refresh, 60000);
    return /** Abort outstanding requests and release this effect's resources. */ () => { controller.abort(); clearInterval(timer); };
  }, [phase, page, authError]);

  const members = useList(memberLoader, { query: '', department: '', status: 'all' }, authError, phase === 'ready');
  const tasks = useList(taskLoader, { days, department: '', status: 'all', query: '', scope: 'all' }, authError, phase === 'ready');
  const quality = useList(qualityLoader, { days, reason: 'all', outcome: 'all' }, authError, phase === 'ready');
  const storage = useList(storageLoader, { days, category: 'all', eligible: false }, authError, phase === 'ready');
  const audit = useList(auditLoader, { category: 'admin', query: '' }, authError, phase === 'ready');

  /** Read the server session and choose the ready, login, denied, or error state. */
  const loadSession = useCallback(async () => {
    setPhase('loading');
    setMessage('');
    try {
      const value = await api.session();
      setSession(value);
      setPhase('ready');
    } catch (problem) {
      if (problem instanceof ApiError && problem.status === 401) setPhase('login');
      else if (problem instanceof ApiError && problem.status === 403) { setMessage(problem.message); setPhase('disabled'); }
      else { setMessage(problem.message || '无法连接到管理中心。'); setPhase('error'); }
    }
  }, []);

  useEffect(/** Synchronize the initial server session. */ () => { loadSession(); }, [loadSession]);

  useEffect(/** Synchronize the document theme and its persisted preference. */ () => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('a1-admin-theme', theme);
  }, [theme]);

  /** Change the active page, clear selection, and reset scroll position. */
  const showPage = useCallback((next) => {
    setPage(next);
    setSelected([]);
    window.scrollTo(0, 0);
    if (next === 'overview') setDepartment('全部部门');
  }, []);

  useEffect(/** Synchronize browser history and manual hash changes with in-window navigation. */ () => {
    // 钉钉 PC 容器会把真实的 <a href> 跳转（包括仅改 hash）当成新标签页打开，
    // 因此页内切换统一走 history.pushState；这里只负责浏览器后退/前进与手动改 hash。
    /** Resolve browser history or hash changes to a supported admin page. */
    const onLocation = () => {
      showPage(PAGES.some(/** Check that the URL hash names a supported admin page. */ ([id]) => id === location.hash.slice(1)) ? location.hash.slice(1) : 'overview');
    };
    window.addEventListener('popstate', onLocation);
    window.addEventListener('hashchange', onLocation);
    return /** Remove the event subscriptions when this effect is cleaned up. */ () => {
      window.removeEventListener('popstate', onLocation);
      window.removeEventListener('hashchange', onLocation);
    };
  }, [showPage]);

  useEffect(/** Load overview metrics and ignore responses after the range or session changes. */ () => {
    if (phase !== 'ready') return;
    let cancelled = false;
    setOverview(null);
    setOverviewLoad({ loading: true, error: '' });
    api.overview(days).then(/** Apply the successful response only while this effect remains current. */ value => {
      if (!cancelled) { setOverview(value); setOverviewLoad({ loading: false, error: '' }); }
    }).catch(/** Report the request failure only while this effect remains current. */ problem => {
      if (!cancelled) { authError(problem); setOverviewLoad({ loading: false, error: '暂时无法读取管理数据，请重试。' }); }
    });
    return /** Invalidate pending responses when this effect is cleaned up. */ () => { cancelled = true; };
  }, [phase, days, overviewRetry, authError]);

  useEffect(/** Load policy settings while retaining an existing unsaved draft. */ () => {
    if (phase !== 'ready') return;
    let cancelled = false;
    setSettingsError('');
    api.settings().then(/** Apply the successful response only while this effect remains current. */ configuration => {
      if (cancelled) return;
      setSettings(configuration);
      setSettingsDraft(/** Initialize policy fields only when no unsaved draft exists. */ previous => previous ?? { ...configuration, note: configuration.note || '' });
    }).catch(/** Report the request failure only while this effect remains current. */ problem => {
      if (!cancelled) { authError(problem); setSettingsError('暂时无法读取管理设置，请重试。'); }
    });
    return /** Invalidate pending responses when this effect is cleaned up. */ () => { cancelled = true; };
  }, [phase, settingsRetry, authError]);

  useEffect(/** Load archive settings on the settings page without replacing an existing draft. */ () => {
    if (phase !== 'ready' || page !== 'settings') return;
    let cancelled = false;
    setArchiveError('');
    api.archiveSettings().then(/** Apply the successful response only while this effect remains current. */ value => {
      if (cancelled) return;
      setArchive(value);
      setArchiveDraft(/** Initialize archive fields only when no unsaved draft exists. */ previous => previous ?? { version: value.version, enabled: value.auto_archive_days !== null, days: value.auto_archive_days ?? value.default_days ?? 90 });
    }).catch(/** Report the request failure only while this effect remains current. */ problem => {
      if (!cancelled) { authError(problem); setArchiveError('暂时无法读取归档设置，请重试。'); }
    });
    return /** Invalidate pending responses when this effect is cleaned up. */ () => { cancelled = true; };
  }, [phase, page, archiveRetry, authError]);

  useEffect(/** Synchronize member filters while reusing unchanged filter objects. */ () => {
    if (phase !== 'ready') return;
    const departmentValue = department === '全部部门' ? '' : department;
    members.setFilters(/** Merge the filter patch into the latest filter state. */ (previous) => (previous.department === departmentValue && previous.query === query && previous.status === peopleStatus
      ? previous : { ...previous, department: departmentValue, query, status: peopleStatus }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [department, query, peopleStatus]);

  useEffect(/** Synchronize task range, scope, and search filters without redundant object changes. */ () => {
    if (phase !== 'ready') return;
    const departmentValue = department === '全部部门' ? '' : department;
    tasks.setFilters(/** Merge the filter patch into the latest filter state. */ (previous) => (previous.days === days && previous.department === departmentValue && previous.query === query && previous.status === taskState && previous.scope === taskScope
      ? previous : { ...previous, days, department: departmentValue, query, status: taskState, scope: taskScope }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [days, department, query, taskState, taskScope]);

  useEffect(/** Synchronize the diagnostics time range with the shared range selector. */ () => {
    if (phase !== 'ready') return;
    quality.setFilters(/** Merge the filter patch into the latest filter state. */ (previous) => (previous.days === days ? previous : { ...previous, days }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [days]);

  useEffect(/** Synchronize the storage time range with the shared range selector. */ () => {
    if (phase !== 'ready') return;
    storage.setFilters(/** Merge the filter patch into the latest filter state. */ (previous) => (previous.days === days ? previous : { ...previous, days }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [days]);

  useEffect(/** Synchronize audit category and text filters without redundant object changes. */ () => {
    if (phase !== 'ready') return;
    audit.setFilters(/** Merge the filter patch into the latest filter state. */ (previous) => (previous.category === auditCategory && previous.query === auditQuery
      ? previous : { ...previous, category: auditCategory, query: auditQuery }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [auditCategory, auditQuery]);

  /** Submit credentials and reload the session, reporting throttling and setup errors. */
  const login = async (username, password) => {
    setBusy(true);
    setMessage('');
    try {
      await loginWithPassword(username, password);
      await loadSession();
    } catch (problem) {
      setMessage(problem.status === 401 ? '用户名或密码不正确。' : problem.status === 429 ? `尝试次数过多，请 ${Math.ceil((problem.retry_after_seconds || 900) / 60)} 分钟后再试。` : problem.status === 503 ? '管理员密码尚未设置。' : problem.message || '登录服务暂不可用，请稍后重试。');
    } finally {
      setBusy(false);
    }
  };

  /** End the server session before clearing the local authenticated state. */
  const logout = async () => {
    try { await api.logout(); setSession(null); setMessage(''); setPhase('login'); }
    catch (problem) { tell(problem.message || '退出失败，请重试。'); }
  };

  /** Refresh page data while preserving unsaved settings drafts. */
  const refresh = async () => {
    setOverviewRetry(/** Increment the overview reload trigger. */ value => value + 1);
    // Refresh data without replacing unsaved settings.
    members.reload(); tasks.reload(); quality.reload(); storage.reload(); audit.reload();
    if (!settingsDraft) setSettingsRetry(/** Increment the policy settings reload trigger. */ value => value + 1);
  };

  /** Save member policy and refresh page data after a successful update. */
  const saveMember = async (body) => {
    setSaveBusy(true);
    try {
      const value = await api.updateMember(modal.id, body);
      tell(value.handover_count ? `已保存，交接 ${value.handover_count} 项任务` : '成员设置已保存');
      setModal(null);
      setSelected([]);
      await refresh();
    } catch (problem) {
      authError(problem);
      tell(problem.message || '保存失败');
    } finally {
      setSaveBusy(false);
    }
  };

  /** Submit revocation and report visibility sync separately from permission removal. */
  const revokeDelegate = async (body) => {
    setSaveBusy(true);
    try {
      const value = await api.revokeDelegate(modal.id, body);
      if (value.visibility?.state === 'pending') {
        tell('负责人权限已撤销，钉钉工作台可见范围待同步，可在成员详情重试');
      } else {
        tell(value.handover_count ? `已撤销负责人权限，交接 ${value.handover_count} 项任务` : '负责人权限已撤销');
      }
      setModal(null);
      setSelected([]);
      await refresh();
    } catch (problem) {
      authError(problem);
      throw problem;
    } finally {
      setSaveBusy(false);
    }
  };

  /** Submit delegate authorization and report any pending workbench visibility sync. */
  const grantDelegate = async (body) => {
    setGrantBusy(true);
    try {
      const value = await api.grantDelegate(modal.id, body);
      tell(value.visibility?.state === 'pending'
        ? '负责人权限已授予，钉钉工作台可见范围待同步'
        : '负责人权限已授予');
      setModal(null);
      setSelected([]);
      await refresh();
    } catch (problem) {
      authError(problem);
      throw problem;
    } finally {
      setGrantBusy(false);
    }
  };

  /** Apply the confirmed member batch action with the chosen handover policy. */
  const saveBulk = async (mode, target) => {
    setSaveBusy(true);
    try {
      const value = await api.bulkMembers({
        ids: modal.ids,
        action: modal.action,
        ...(modal.action === 'disable' ? { handover_mode: mode, ...(mode === 'reassign' ? { handover_to: target } : {}) } : {}),
      });
      tell(`已更新 ${value.updated.length} 人${value.handover_count ? `，交接 ${value.handover_count} 项任务` : ''}`);
      setModal(null);
      setSelected([]);
      await refresh();
    } catch (problem) {
      authError(problem);
      tell(problem.message || '批量操作失败');
    } finally {
      setSaveBusy(false);
    }
  };

  /** Load a task snapshot and open its detail dialog. */
  const openTask = async (identifier) => {
    try {
      setTaskDetail(await api.task(identifier));
    } catch (problem) {
      authError(problem);
      tell(problem.message || '无法读取任务详情');
    }
  };

  /** Load a diagnostic case snapshot and open its read-only detail dialog. */
  const openCase = async (identifier) => {
    try {
      setCaseDetail(await api.qualityCase(identifier));
    } catch (problem) {
      authError(problem);
      tell(problem.message || '无法读取案例详情');
    }
  };

  /** Submit selected files with the storage revision and return whether cleanup succeeded. */
  const cleanup = async (ids, includeOrphans) => {
    setSaveBusy(true);
    try {
      const value = await api.cleanup({ ids, include_orphans: includeOrphans, revision: storage.meta?.cleanup?.revision || '' });
      tell(`已清理 ${value.removed} 个文件，释放 ${bytes(value.bytes)}${value.failed.length ? `，${value.failed.length} 项待重试` : ''}`);
      await refresh();
      return true;
    } catch (problem) {
      authError(problem);
      tell(problem.message || '清理失败');
      return false;
    } finally {
      setSaveBusy(false);
    }
  };

  /** Save a versioned settings snapshot while preserving edits made during the request. */
  const saveSettings = async () => {
    if (!settingsDraft || settingsSaving.current || !settingsDirty) return;
    settingsSaving.current = true;
    setSaveBusy(true);
    // Capture only editable policy fields so response handling can distinguish later local edits.
    const submitted = Object.fromEntries(['version','require_approval','new_member_role','new_member_dispatch_scope','note'].map(/** Pair the allowed settings field with its submitted draft value. */ key => [key,settingsDraft[key]]));
    try {
      const value = await api.saveSettings(submitted);
      const saved = { ...settings, ...submitted, ...value, note: value.note ?? submitted.note };
      setSettings(saved);
      // Preserve a newer draft while advancing its version to the successfully saved server snapshot.
      setSettingsDraft(/** Use the saved snapshot unless newer edits require preserving the draft with an updated version. */ previous => previous === settingsDraft ? saved : { ...previous, version: saved.version });
      tell('管理设置已保存');
      audit.reload();
    } catch (problem) {
      authError(problem);
      tell(problem.message || '保存失败，填写内容已保留');
    } finally {
      settingsSaving.current = false;
      setSaveBusy(false);
    }
  };

  /** Save valid archive settings and reload authoritative values after a version conflict. */
  const saveArchive = async () => {
    if (!archiveDraft || !archiveDirty || !archiveValid || archiveSaving.current) return;
    archiveSaving.current = true;
    setArchiveBusy(true);
    try {
      const value = await api.saveArchiveSettings({ version: archiveDraft.version, auto_archive_days: archiveDraft.enabled ? Number(archiveDraft.days) : null });
      setArchive(value);
      setArchiveDraft({ version: value.version, enabled: value.auto_archive_days !== null, days: value.auto_archive_days ?? value.default_days ?? 90 });
      tell('归档设置已保存');
      audit.reload();
    } catch (problem) {
      authError(problem);
      if (problem.code === 'ADMIN_VERSION_CONFLICT') {
        try {
          const value = await api.archiveSettings();
          setArchive(value);
          setArchiveDraft({ version: value.version, enabled: value.auto_archive_days !== null, days: value.auto_archive_days ?? value.default_days ?? 90 });
          tell('设置已被其他管理员更新，已重新读取');
        } catch {
          setArchiveError('设置已被其他管理员更新，请刷新后重试。');
          tell('设置已被其他管理员更新，请刷新后重试');
        }
      } else if (problem.code === 'ADMIN_INVALID_FILTER') {
        tell('自动归档天数需为 30–365 的整数');
      } else {
        tell(problem.message || '归档设置保存失败');
      }
    } finally {
      archiveSaving.current = false;
      setArchiveBusy(false);
    }
  };

  /** Download a CSV and show completion or the server error. */
  const exportCsv = async (path, filename, label) => {
    try {
      await download(path, filename);
      tell(label + '已导出');
    } catch (problem) {
      if (problem.status) authError(problem);
      tell(problem.message || '导出失败');
    }
  };

  /** Navigate within the current window using history state rather than a container link jump. */
  const go = (target) => {
    setSelected([]);
    if (target === page) { window.scrollTo({ top: 0 }); return; }
    // DingTalk desktop treats anchor navigation as a new tab, so update history in place.
    history.pushState(history.state, '', '#' + target);
    showPage(target);
  };

  /** Create a handler that intercepts only unmodified primary-button navigation. */
  const navLink = (target) => /** Handle an unmodified primary click through in-window page navigation. */ (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    go(target);
  };

  /** Derive display fields and apply the current member filters. */
  const people = useMemo(() => members.items.map(/** Add member status, role, assignment, and activity display fields. */ (item) => ({
    ...item,
    statusLabel: labels.status(item.status),
    roleLabel: labels.role(item.role),
    scope: '仅本人',
    assign: item.dispatch_scope === 'assigned' ? '仅被下派' : '不可下派',
    last: timeLabel(item.last_active),
    active: item.status === 'active',
  })).filter(/** Keep members matching activity, department membership, and text filters. */ (item) => {
    if (activeOnly && !item.active) return false;
    if (department !== '全部部门' && item.department !== department && !(item.departments || []).includes(department)) return false;
    if (query && !`${item.name}${item.department || ''}${item.roleLabel}${item.id}`.includes(query.trim())) return false;
    return true;
  }), [members.items, activeOnly, department, query]);

  /** Derive task display states and apply the current task filters. */
  const filteredTasks = useMemo(() => tasks.items.map(/** Add a task state label that accounts for overdue unfinished work. */ (item) => ({
    ...item,
    state: item.overdue && item.status !== 'completed' ? '已逾期' : labels.state(item.status),
  })).filter(/** Keep tasks matching department, state, and text filters. */ (item) => {
    if (department !== '全部部门' && item.department !== department) return false;
    if (taskState !== 'all') {
      if (taskState === 'overdue' && !item.overdue) return false;
      if (taskState !== 'overdue' && item.status !== taskState) return false;
    }
    if (query && !`${item.title}${item.id}${item.person_name || ''}`.includes(query.trim())) return false;
    return true;
  }), [tasks.items, department, taskState, query]);

  /** Merge department metadata into a unique selector list. */
  const departmentOptions = useMemo(() => {
    const values = new Set(['全部部门']);
    (members.meta?.departments || []).forEach(/** Add the department name to the unique option set. */ (value) => values.add(value));
    (tasks.meta?.departments || []).forEach(/** Add the department name to the unique option set. */ (value) => values.add(value));
    return [...values];
  }, [members.meta, tasks.meta]);

  const counts = members.meta?.counts || { all: 0, active: 0, pending: 0, disabled: 0, assignable: 0 };
  const opened = counts.active;
  const pending = counts.pending;
  const recent = overview?.recent || [];
  const attention = overview?.attention || { pending_members: 0, overdue_tasks: 0, dispatch_issues: 0, notification_failures: 0 };
  const overviewStats = overview?.stats || {};

  if (phase !== 'ready') {
    return <Gate phase={phase} message={message} onLogin={login} onRetry={loadSession} busy={busy} />;
  }

  const nav = (
    <>{PAGES.map(/** Render one admin navigation link and its attention count. */ ([id, label, Icon]) => (
      <a key={id} href={'#' + id} onClick={navLink(id)} aria-current={page === id ? 'page' : undefined} className={page === id ? 'active' : ''}>
        <Icon size={20} /><span>{label}</span>
        {id === 'feedback' && feedbackCount > 0 && <b aria-label={`${feedbackCount} 条待处理反馈`}>{feedbackCount}</b>}
        {id === 'people' && pending > 0 && <b>{pending}</b>}
        {id === 'runs' && attention.dispatch_issues > 0 && <b>{attention.dispatch_issues}</b>}
      </a>
    ))}</>
  );

  return (
    <div className="app">
      <a className="skip" href="#content" onClick={/** Focus the main content region without changing the URL hash. */ (event) => { event.preventDefault(); document.getElementById('content').focus(); }}>跳到内容</a>
      <aside className="sidebar" aria-label="管理中心导航">
        <a href="#overview" onClick={navLink('overview')} className="brand"><b>A1<span>·</span></b><div>管理中心<small>让协作有序发生</small></div></a>
        <div className="organization">
          <div className="org-icon"><Building2 size={20} /></div>
          <div>{session?.organization?.name || '公司管理空间'}<small>公司管理空间</small></div>
          <ShieldCheck size={16} />
        </div>
        <p className="nav-caption">工作空间</p>
        <nav aria-label="管理中心导航">{nav}</nav>
        <div className="sidebar-bottom">
          <div className="preview-note"><span className="demo-dot" />真实业务数据<small>操作会写入当前安装</small></div>
          <a className="workspace-link" href="/app/" target="_blank" rel="noreferrer"><ArrowUpRight size={18} />打开工作台</a>
          <div className="admin-person">
            <span className="avatar dark">{(session?.user?.name || '管').slice(-1)}</span>
            <div>{session?.user?.name || '管理员'}<small>管理权限 · 服务端校验</small></div>
            <button className="icon-btn logout-button" aria-label="退出登录" onClick={logout}><LogOut size={18} /></button>
          </div>
        </div>
      </aside>

      <div className="workspace">
        <header className="topbar">
          <div className="crumb"><span className="mobile-brand">A1</span><span>公司管理</span><ChevronRight size={14} /><strong>{PAGES.find(/** Find the title for the active admin page. */ ([id]) => id === page)?.[1] || '管理概览'}</strong></div>
          <div className="top-actions">
            <button className="icon-btn logout-button mobile-logout" aria-label="退出登录" onClick={logout}><LogOut size={18} /></button>
            <a className="workbench-return" href="/app/#page=more" aria-label="返回工作台更多页"><ArrowLeft size={17} /><span>返回工作台</span></a>
            <span className="preview-chip">内部管理</span>
            <button className="icon-btn" aria-label={theme === 'light' ? '切换深色' : '切换浅色'} onClick={/** Toggle the persisted light or dark theme. */ () => setTheme(theme === 'light' ? 'dark' : 'light')}>{theme === 'light' ? <Moon size={19} /> : <Sun size={19} />}</button>
            <button className="icon-btn" aria-label="查看管理身份" onClick={/** Open or dismiss the requested administration dialog. */ () => setModal({ kind: 'identity' })}><ShieldCheck size={20} /></button>
            <span className="avatar tiny">{(session?.user?.name || '管').slice(-1)}</span>
          </div>
        </header>

        <main id="content" tabIndex={-1}>
          <div className="page-head">
            <div>
              <h1>{({
                overview: '每一份安排，都有迹可循。',
                people: '人员与权限',
                data: '任务与数据',
                runs: '运行状态',
                feedback: '问题反馈',
                usage: 'AI 用量',
                model: '模型与密钥',
                settings: '设置与操作记录',
              })[page]}</h1>
              <p>{({
                overview: '从人员授权到任务完成，在这里掌握真实进展。',
                people: '决定谁能使用、能做什么，以及能看到哪些数据。',
                data: '查看任务进展，找到需要关注的人和事。',
                runs: '区分任务处理与消息通知，及时发现异常。',
                feedback: '员工在工作台提交的问题和建议',
                usage: '大模型调用的花费与次数。花费只统计已结算的调用；结果未知的调用单列次数，不计入花费。',
                model: '录音整理和自然语言下派使用的大模型。修改后立即对新请求生效。',
                settings: '统一公司使用规则，让每一次调整都有记录。',
              })[page]}</p>
            </div>
            <div className="head-actions">
              {['overview', 'data', 'runs'].includes(page) && (
                <select aria-label="统计时间范围" value={days} onChange={/** Select the reporting window in days. */ (event) => setDays(Number(event.target.value))}>
                  <option value={7}>近 7 天</option>
                  <option value={14}>近 14 天</option>
                </select>
              )}
              {page === 'people' && <button className="button" onClick={/** Export the list using the current page filters. */ () => exportCsv('/api/v1/admin/members.csv', 'A1-成员清单.csv', '成员清单')}><Download size={17} />导出</button>}
              {page === 'data' && <button className="button" onClick={/** Export the list using the current page filters. */ () => exportCsv('/api/v1/admin/export/tasks.csv?scope=' + taskScope, 'A1-管理任务.csv', '任务')}><Download size={17} />导出任务 CSV</button>}
              {page === 'settings' && <button className="button" onClick={/** Export the list using the current page filters. */ () => exportCsv('/api/v1/admin/audit.csv?category=' + auditCategory, 'A1-操作记录.csv', '操作记录')}><Download size={17} />导出记录</button>}
            </div>
          </div>

          {page === 'feedback' && <Feedback Badge={Badge} Empty={Empty} Dialog={Dialog} openCount={feedbackCount} onCount={setFeedbackCount} onAuthError={authError} />}
          {page === 'usage' && <AiUsage onAuthError={authError} />}
          {page === 'model' && <ModelSettings onToast={tell} onAuthError={authError} />}
          {page === 'overview' && (overviewLoad.loading || overviewLoad.error || !overview) && <section className="panel" aria-live="polite">
            <Section title={overviewLoad.error ? '管理数据暂未加载' : '正在读取管理数据'} />
            {overviewLoad.error ? <><p role="alert">{overviewLoad.error}</p><button className="button" onClick={/** Retry loading overview metrics. */ () => setOverviewRetry(/** Increment the overview reload trigger. */ value => value + 1)}><RefreshCw size={17} />重试加载概览</button></> : <p><Loader2 size={18} className="spin" />正在读取所选时段的数据…</p>}
          </section>}
          {page === 'overview' && !overviewLoad.loading && !overviewLoad.error && overview && (
            <>
              <section className="attention-strip" aria-label="需要处理">
                <div className="attention-title"><span className="attention-icon"><Inbox size={21} /></span><div><strong>需要你处理</strong><small>先解决眼前的事</small></div></div>
                <button onClick={/** Open the member page with the requested status and activity filters, clearing search and department. */ () => { setPeopleStatus('pending'); setActiveOnly(false); setDepartment('全部部门'); setQuery(''); go('people'); }}><span>待启用任务权限</span><b>{pending}</b><ChevronRight size={16} /></button>
                <button onClick={/** Open the task page with the requested state, clearing search and department. */ () => { setTaskState('overdue'); setDepartment('全部部门'); setQuery(''); go('data'); }}><span>逾期任务</span><b>{attention.overdue_tasks}</b><ChevronRight size={16} /></button>
                <button onClick={/** Open recording diagnostics in the current window. */ () => { go('runs'); }}><span>处理异常</span><b>{attention.dispatch_issues}</b><ChevronRight size={16} /></button>
              </section>
              <EmploymentSummary absent={counts.absent || 0} />
              <div className="stat-grid">
                <Stat label="已启用任务权限" value={opened} unit="人" note={`公司目录共 ${counts.all} 人`} icon={Users} onClick={/** Open the member page with the requested status and activity filters, clearing search and department. */ () => { setPeopleStatus('active'); setActiveOnly(false); setDepartment('全部部门'); setQuery(''); go('people'); }} />
                <Stat label="活跃人员" value={overviewStats.active_members || 0} unit="人" note="近 7 天有真实记录" icon={UserCheck} onClick={/** Open the member page with the requested status and activity filters, clearing search and department. */ () => { setPeopleStatus('active'); setActiveOnly(true); setDepartment('全部部门'); setQuery(''); go('people'); }} />
                <Stat label="新增任务" value={overviewStats.tasks_created || 0} unit="项" note={`近 ${days} 天创建`} icon={ClipboardList} onClick={/** Open the task page with the requested state, clearing search and department. */ () => { setTaskState('all'); setDepartment('全部部门'); setQuery(''); go('data'); }} />
                <Stat label="逾期任务" value={overviewStats.tasks_overdue || 0} unit="项" note="当前仍未完成" icon={Clock3} onClick={/** Open the task page with the requested state, clearing search and department. */ () => { setTaskState('overdue'); setDepartment('全部部门'); setQuery(''); go('data'); }} />
              </div>
              <div className="overview-grid">
                <section className="panel trend">
                  <Section title="工作进展" subtitle={`近 ${days} 天每日创建与完成`} action="查看明细" onClick={/** Open task details with all task states selected. */ () => { setTaskState('all'); go('data'); }} />
                  <div className="chart-summary">
                    <strong>{overviewStats.completion_rate == null ? '—' : overviewStats.completion_rate}{overviewStats.completion_rate == null ? null : <small>%</small>}</strong>
                    <div>任务完成率<small>近 {days} 天创建的任务中已完成的比例</small>
                      {overviewStats.tasks_completed_unknown > 0 && <small className="muted">另有 {overviewStats.tasks_completed_unknown} 项完成时间未知</small>}
                    </div>
                    <div className="legend"><span><i className="blue-dot" />已创建</span><span><i className="gray-dot" />已完成</span></div>
                  </div>
                  <OverviewChart trend={overview?.trend || []} />
                </section>
                <section className="panel department-panel">
                  <Section title="部门使用情况" subtitle="已启用任务权限 / 部门目录人数" />
                  <div className="department-list">
                    {(overview?.departments || []).map(/** Render one department from the current data. */ (item, index) => (
                      <button key={item.name} onClick={/** Open members for this department with status and activity restrictions cleared. */ () => { setDepartment(item.name); setPeopleStatus('all'); setActiveOnly(false); go('people'); }}>
                        <div><span className="dept-symbol"><Building2 size={17} /></span><strong>{item.name}</strong><b>{item.enabled}<small> / {item.total}</small></b></div>
                        <div className="meter"><i style={{ width: (item.total ? (item.enabled / item.total) * 100 : 0) + '%', background: index === 3 ? 'var(--amber)' : 'var(--blue)' }} /></div>
                      </button>
                    ))}
                    {!(overview?.departments || []).length && <p className="muted">目录中还没有部门信息。</p>}
                  </div>
                  <div className="panel-note"><Info size={15} />在职且任务权限开通的企业成员可登录；管理员停用后不可登录。</div>
                </section>
              </div>
              <div className="overview-grid lower">
                <section className="panel">
                  <Section title="待启用任务权限" subtitle="来自公司组织目录 · 开通后可登录并被指派任务" action="管理全部" onClick={/** Open members awaiting task permission enablement. */ () => { setPeopleStatus('pending'); go('people'); }} />
                  {members.items.filter(/** Keep members awaiting task permission enablement. */ (item) => item.status === 'pending').slice(0, 3).map(/** Render a pending member with an action to open policy management. */ (item) => (
                    <div className="compact-person" key={item.id}>
                      <Avatar person={item} />
                      <div><strong>{item.name}</strong><small>{item.is_owner ? '管理空间' : (item.department || '未分配部门')}</small></div>
                      <Badge>待启用</Badge>
                      <button className="button small" onClick={/** Open or dismiss the requested administration dialog. */ () => setModal({ kind: 'person', id: item.id })}>开通任务权限</button>
                    </div>
                  ))}
                  {!members.items.some(/** Check whether any loaded member still awaits permission enablement. */ (item) => item.status === 'pending') && <Empty title="人员均已处理" text="新发现且需要启用任务权限的成员会出现在这里。" />}
                </section>
                <section className="panel">
                  <Section title="最近管理操作" action="全部记录" onClick={/** Open the audit records tab on the settings page. */ () => { setSettingsTab('记录'); go('settings'); }} />
                  <LogList logs={recent} />
                </section>
              </div>
            </>
          )}

          {page === 'people' && (
            <>
              <div className="people-summary"><ShieldCheck size={18} /><span>公司目录 <b>{counts.all}</b> 人</span><span className="muted">可登录 {counts.login_enabled ?? 0} 人 · 可接收任务 {counts.assignable ?? 0} 人 · 历史记录保留</span></div>
              <section className="panel people-panel">
                <div className="tabs" aria-label="人员状态筛选">
                  {STATUS_TABS.map(/** Render one member status tab with its server count. */ ([value, label]) => (
                    <button key={value} className={peopleStatus === value ? 'active' : ''} aria-pressed={peopleStatus === value}
                      onClick={/** Select a member status tab and clear activity filtering and prior selections. */ () => { setPeopleStatus(value); setActiveOnly(false); setSelected([]); }}>
                      {label}<span>{value === 'all' ? counts.all : counts[value] || 0}</span>
                    </button>
                  ))}
                </div>
                <div className="toolbar">
                  <SearchBox value={query} onChange={/** Update the shared member or task search text. */ (value) => { setQuery(value); }} placeholder="搜索姓名、部门或角色" />
                  <select aria-label="筛选部门" value={department} onChange={/** Select the member or task department filter. */ (event) => setDepartment(event.target.value)}>
                    {departmentOptions.map(/** Render one department from the current data. */ (value) => <option key={value}>{value}</option>)}
                  </select>
                </div>
                {activeOnly && <div className="batchbar"><span>仅显示近 7 天活跃人员</span><button className="text-button" onClick={/** Clear the activity-only filter and member selection. */ () => { setActiveOnly(false); setSelected([]); }}>清除此筛选<X size={14} /></button></div>}
                {selected.length > 0 && (
                  <div className="batchbar">
                    <strong>已选 {selected.length} 人</strong>
                    <button className="button small" onClick={/** Open or dismiss the requested administration dialog. */ () => setModal({ kind: 'bulk', action: 'enable', ids: selected })}>启用任务权限</button>
                    <button className="button small" onClick={/** Open or dismiss the requested administration dialog. */ () => setModal({ kind: 'bulk', action: 'disable', ids: selected })}>停用任务权限</button>
                    <button className="text-button" onClick={/** Clear the selected member identifiers. */ () => setSelected([])}>取消选择</button>
                  </div>
                )}
                <div className="people-table">
                  <div className="table-head">
                    <label className="check"><input type="checkbox" aria-label="选择当前筛选的全部人员"
                      ref={/** Set the checkbox mixed state when only some eligible members are selected. */ (node) => { if (node) node.indeterminate = people.some(/** Check whether this eligible member is selected. */ (item) => !item.is_owner && !item.is_delegate && !['departed', 'return_pending'].includes(item.status) && selected.includes(item.id)) && !people.every(/** Treat protected, departed, or selected members as satisfied for select-all. */ (item) => item.is_owner || item.is_delegate || ['departed', 'return_pending'].includes(item.status) || selected.includes(item.id)); }}
                      checked={!!people.filter(/** Check member selection eligibility while excluding protected or departed members. */ (item) => !item.is_owner && !item.is_delegate && !['departed', 'return_pending'].includes(item.status)).length && people.filter(/** Check member selection eligibility while excluding protected or departed members. */ (item) => !item.is_owner && !item.is_delegate && !['departed', 'return_pending'].includes(item.status)).every(/** Check whether this member is currently selected. */ (item) => selected.includes(item.id))}
                      onChange={/** Update selected member identifiers while preserving selection eligibility. */ (event) => setSelected(event.target.checked ? people.filter(/** Check member selection eligibility while excluding protected or departed members. */ (item) => !item.is_owner && !item.is_delegate && !['departed', 'return_pending'].includes(item.status)).map(/** Extract the item.id field for the derived list. */ (item) => item.id) : [])} /></label>
                    <span>成员</span><span>工作台登录 / 任务权限</span><span>角色</span><span>数据范围</span><span>最近活动</span><span>操作</span>
                  </div>
                  {people.map(/** Render one member from the current data. */ (item) => (
                    <div className="person-row" key={item.id}>
                      <label className="check"><input type="checkbox" aria-label={'选择' + item.name} disabled={item.is_owner || item.is_delegate || ['departed', 'return_pending'].includes(item.status)} checked={selected.includes(item.id)} onChange={/** Update selected member identifiers while preserving selection eligibility. */ (event) => setSelected(event.target.checked ? [...selected, item.id] : selected.filter(/** Remove the deselected identifier. */ (id) => id !== item.id))} /></label>
                      <button className="person-name" onClick={/** Open or dismiss the requested administration dialog. */ () => setModal({ kind: 'person', id: item.id })}><Avatar person={item} /><span><strong>{item.name}</strong><small>{item.is_owner ? '管理空间' : (item.department || '未分配部门')}</small></span></button>
                      <div className="person-status"><Badge>{labels.status(item.status)}</Badge><Badge>{item.login_enabled ? '可登录' : '不可登录'}</Badge><small className="muted">{item.assignable ? '可接收任务' : '不可接收任务'}</small></div>
                      <span className="person-role">{item.roleLabel}</span>
                      <span className="person-scope">{item.scope}</span>
                      <span className="person-last muted">{item.last}</span>
                      <button className="row-action" onClick={/** Open or dismiss the requested administration dialog. */ () => setModal({ kind: 'person', id: item.id })}>管理<ChevronRight size={15} /></button>
                    </div>
                  ))}
                </div>
                {!people.length && <Empty action={<button className="button" onClick={/** Clear all member filters and reload the unfiltered member page. */ () => { setQuery(''); setActiveOnly(false); setDepartment('全部部门'); setPeopleStatus('all'); members.setFilters({ query: '', department: '', status: 'all' }); }}>清除筛选</button>} />}
                <div className="table-footer">
                  <span>共 {members.total} 人 · 已加载 {members.items.length} 人</span>
                  {members.items.length < members.total && <button className="text-button" disabled={members.loading} onClick={members.more}>{members.loading ? '加载中…' : '加载更多'}</button>}
                </div>
              </section>
            </>
          )}

          {page === 'data' && (
            <>
              <div className="stat-grid">
                <Stat label="当前范围任务" value={tasks.meta?.summary?.created || 0} unit="项" note={taskScope === 'history' ? '全部已归档任务' : `近 ${days} 天创建`} icon={ClipboardList} onClick={/** Select the task state represented by this metric. */ () => setTaskState('all')} />
                <Stat label="进行中" value={tasks.meta?.summary?.in_progress || 0} unit="项" note="正在推进的安排" icon={Activity} onClick={/** Select the task state represented by this metric. */ () => setTaskState('in_progress')} />
                <Stat label="待验收" value={tasks.meta?.summary?.awaiting_acceptance || 0} unit="项" note="等待发起人核对" icon={CheckCheck} onClick={/** Select the task state represented by this metric. */ () => setTaskState('awaiting_acceptance')} />
                <Stat label="已逾期" value={tasks.meta?.summary?.overdue || 0} unit="项" note="需关注截止时间" icon={Clock3} onClick={/** Select the task state represented by this metric. */ () => setTaskState('overdue')} />
              </div>
              <section className="panel">
                <Section title="任务明细" subtitle="点击任务查看内容与当前处理情况" />
                <div className="toolbar">
                  <SearchBox value={query} onChange={/** Update the shared member or task search text. */ (value) => { setQuery(value); }} placeholder="搜索任务、人员或编号" />
                  <select aria-label="任务范围" value={taskScope} onChange={/** Select current, archived, or combined task scope. */ (event) => setTaskScope(event.target.value)}>
                    <option value="all">全部任务</option>
                    <option value="active">进行中任务</option>
                    <option value="history">历史归档</option>
                  </select>
                  <select aria-label="任务部门" value={department} onChange={/** Select the member or task department filter. */ (event) => setDepartment(event.target.value)}>{departmentOptions.map(/** Render one department from the current data. */ (value) => <option key={value}>{value}</option>)}</select>
                  <select aria-label="任务状态" value={taskState} onChange={/** Select the task state filter. */ (event) => { setTaskState(event.target.value); }}>
                    {TASK_STATES.map(/** Render one labeled selector option. */ ([value, label]) => <option key={value} value={value}>{label}</option>)}
                  </select>
                </div>
                <div className="task-list">
                  {filteredTasks.map(/** Render one task from the current data. */ (item) => (
                    <button className="task-row" key={item.id} onClick={/** Load the selected task and open its detail dialog. */ () => openTask(item.id)}>
                      <span className="task-icon"><ClipboardList size={19} /></span>
                      <span className="task-name"><strong>{item.title}</strong><small>{item.id.slice(0, 8)} · {item.kind === 'execution' ? '执行任务' : '汇报/确认'} · {item.person_name || '未分配'}{item.archived ? ' · 已归档' : ''}</small></span>
                      <span className="muted task-dept">{item.department || '未分配部门'}</span>
                      <Badge>{item.state}</Badge>
                      <ChevronRight size={17} />
                    </button>
                  ))}
                </div>
                {!filteredTasks.length && <Empty />}
                <div className="table-footer">
                  <span>共 {tasks.total} 项 · 已加载 {tasks.items.length} 项</span>
                  <span>当前范围：{taskScope === 'active' ? '进行中' : taskScope === 'history' ? '历史归档' : '全部任务'} · {department} · {taskScope === 'history' ? '不限制创建时间' : `近 ${days} 天创建`}</span>
                  {tasks.items.length < tasks.total && <button className="text-button" disabled={tasks.loading} onClick={tasks.more}>{tasks.loading ? '加载中…' : '加载更多'}</button>}
                </div>
              </section>
            </>
          )}

          {page === 'runs' && (
            <>
            <section className="panel dispatch-summary" aria-label="录音失败原因分布" aria-live="polite" aria-busy={quality.loading}>
              <Section title="录音失败原因分布" subtitle={`近 ${days} 天 · 按录音提交日期`} />
              {quality.error ? <div role="alert"><p>统计加载失败，请重试。</p><button className="button" onClick={quality.reload}>重试统计</button></div>
                : quality.loading || !quality.meta || quality.meta.window_days !== days ? <p>正在读取录音统计…</p>
                : !quality.meta.metrics?.denominator && !quality.meta.metrics?.processing && !quality.meta.metrics?.cancelled ? <Empty title="暂无录音" text="所选时段内没有录音记录。" />
                : <div className="dispatch-summary-grid">
                  <div className="dispatch-reasons">
                    <h3>失败原因分布 · 前 6 项</h3><p className="panel-note">未直接成功的首次原因，含补充后已下派。</p>
                    {quality.meta.metrics.by_code?.length ? <ul>{quality.meta.metrics.by_code.slice(0, 6).map(/** Render one failure reason and its relative count. */ item => <li key={item.code}>
                      <div><span>{item.label}</span><b>{item.count} 条</b></div>
                      <div className="capacity-track" aria-hidden="true"><i style={{ width: `${item.count / quality.meta.metrics.by_code[0].count * 100}%` }} /></div>
                    </li>)}</ul> : <p className="muted">暂无失败原因</p>}
                  </div>
                </div>}
            </section>
            <Operations
              quality={quality}
              storage={storage}
              Dialog={Dialog}
              onOpenCase={openCase}
              onCleanup={cleanup}
              busy={saveBusy}
              onExport={/** Export the list using the current page filters. */ (path, name, label) => exportCsv(path, name, label)}
              days={days}
              onUnauthorized={authError}
            />
            </>
          )}

          {page === 'settings' && (
            <>
              <div className="tabs settings-tabs">
                {['规则', '记录'].map(/** Render the rules or audit-records settings tab. */ (value) => (
                  <button key={value} className={settingsTab === value ? 'active' : ''} aria-pressed={settingsTab === value} onClick={/** Switch between policy rules and audit records. */ () => setSettingsTab(value)}>{value === '规则' ? '规则设置' : '操作记录'}</button>
                ))}
              </div>
              {settingsTab === '记录' ? (
                <section className="panel">
                  <Section title="操作记录" subtitle="管理员操作与业务事件分开记录" />
                  <div className="toolbar">
                    <select aria-label="记录类别" value={auditCategory} onChange={/** Select the audit record category filter. */ (event) => setAuditCategory(event.target.value)}>
                      <option value="admin">管理操作</option>
                      <option value="business">业务事件</option>
                      <option value="all">全部</option>
                    </select>
                    <SearchBox value={auditQuery} onChange={setAuditQuery} placeholder="搜索动作、摘要或人员" />
                  </div>
                  <LogList logs={audit.items.map(/** Adapt audit records to the shared log list display shape. */ (item) => ({ ...item, summary: item.summary || item.action, action: item.category === 'admin' ? '管理操作' : '业务事件' }))} />
                  <div className="table-footer">
                    <span>共 {audit.total} 条 · 已加载 {audit.items.length} 条</span>
                    {audit.items.length < audit.total && <button className="text-button" disabled={audit.loading} onClick={audit.more}>{audit.loading ? '加载中…' : '加载更多'}</button>}
                  </div>
                </section>
              ) : (
                <div className="settings-grid">
                  {!settingsDraft && <section className="panel" aria-live="polite"><p>{settingsError || '正在读取管理设置…'}</p>{settingsError && <button className="button" onClick={/** Retry loading administrator policy settings. */ () => setSettingsRetry(/** Increment the policy settings reload trigger. */ value => value + 1)}>重试读取设置</button>}</section>}
                  <div>
                    <section className="panel">
                      <Section title="任务权限启用规则" subtitle="通讯录成员默认开通，停用可收回登录" />
                      <fieldset disabled={!settingsDraft || saveBusy} style={{border:0,padding:0,margin:0,minWidth:0}}>
                      <label className="switch-row">
                        <span><strong>未授权人员需管理员启用任务权限</strong><small>开启后，未明确开通任务权限的成员不能登录、不能被指派，包括现有目录人员。关闭时按通讯录在职成员自动开通。</small></span>
                        <input role="switch" aria-label="未授权人员需管理员启用任务权限" type="checkbox" checked={settingsDraft?.require_approval || false} onChange={/** Update the policy draft without saving it to the server. */ (event) => setSettingsDraft({ ...settingsDraft, require_approval: event.target.checked })} />
                      </label>
                      <label className="field">新成员默认角色
                        <select aria-label="新成员默认角色" value={settingsDraft?.new_member_role || 'employee'} onChange={/** Update the policy draft without saving it to the server. */ (event) => setSettingsDraft({ ...settingsDraft, new_member_role: event.target.value })}>
                          <option value="employee">员工</option>
                          <option value="viewer">只读</option>
                        </select>
                      </label>
                      <label className="field">新成员默认下派范围
                        <select aria-label="新成员默认下派范围" value={settingsDraft?.new_member_dispatch_scope || 'assigned'} onChange={/** Update the policy draft without saving it to the server. */ (event) => setSettingsDraft({ ...settingsDraft, new_member_dispatch_scope: event.target.value })}>
                          <option value="assigned">仅被下派</option>
                          <option value="none">不可下派</option>
                        </select>
                      </label>
                      <label className="field">备注
                        <input aria-label="设置备注" maxLength={500} value={settingsDraft?.note || ''} onChange={/** Update the policy draft without saving it to the server. */ (event) => setSettingsDraft({ ...settingsDraft, note: event.target.value })} placeholder="可选" />
                      </label>
                      <div className="savebar">
                        <span>{!settingsDraft ? '设置尚未加载' : settings && !settingsDirty ? '所有设置已保存' : '有尚未保存的修改'}</span>
                        <button className="button" onClick={/** Restore the policy draft from the last loaded server settings. */ () => setSettingsDraft({ version: settings.version, require_approval: settings.require_approval, new_member_role: settings.new_member_role, new_member_dispatch_scope: settings.new_member_dispatch_scope, note: settings.note || '' })}>还原</button>
                        <button className="primary" disabled={saveBusy || !settingsDirty} onClick={saveSettings}>{saveBusy && <Loader2 size={16} className="spin" />}保存设置</button>
                      </div>
                      </fieldset>
                    </section>
                    <section className="panel">
                      <Section title="任务归档" subtitle="自动归档只影响生效后的记录" />
                      {!archiveDraft ? <div aria-live="polite">
                        <p className="muted">{archiveError || '正在读取归档设置…'}</p>
                        {archiveError && <button className="button" onClick={/** Retry loading automatic archive settings. */ () => setArchiveRetry(/** Increment the archive settings reload trigger. */ value => value + 1)}><RefreshCw size={16} />重试读取归档设置</button>}
                      </div> : (
                        <fieldset disabled={archiveBusy} style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
                          <label className="switch-row">
                            <span><strong>自动归档已完成或已取消的任务</strong><small>关闭后仅可手动归档；开启后到期自动进入历史。不删除数据，也不追溯已有记录。</small></span>
                            <input role="switch" aria-label="自动归档已完成或已取消的任务" type="checkbox" checked={archiveDraft.enabled} onChange={/** Update the automatic archive draft without saving it to the server. */ (event) => setArchiveDraft({ ...archiveDraft, enabled: event.target.checked, days: archiveDraft.days || 90 })} />
                          </label>
                          <label className="field">自动归档天数
                            <input aria-label="自动归档天数" type="number" inputMode="numeric" min="30" max="365" step="1" value={archiveDraft.days} disabled={!archiveDraft.enabled} onChange={/** Update the automatic archive draft without saving it to the server. */ (event) => setArchiveDraft({ ...archiveDraft, days: event.target.value })} />
                            <small className="muted">范围 30–365 天，默认 90 天。当前为{archive?.auto_archive_days ? archive.auto_archive_days + ' 天' : '关闭'}；仅影响之后完成或取消的任务。</small>
                          </label>
                          {!archiveValid && <p className="notice amber" role="alert">自动归档天数需为 30–365 的整数。</p>}
                          <div className="savebar">
                            <span>{archiveDirty ? '有尚未保存的修改' : '归档设置已保存'}</span>
                            <button className="button" disabled={archiveBusy || !archiveDirty} onClick={/** Restore the archive draft from the last loaded server settings. */ () => archive && setArchiveDraft({ version: archive.version, enabled: archive.auto_archive_days !== null, days: archive.auto_archive_days ?? archive.default_days ?? 90 })}>还原</button>
                            <button className="primary" disabled={archiveBusy || !archiveDirty || !archiveValid} onClick={saveArchive}>{archiveBusy && <Loader2 size={16} className="spin" />}保存归档设置</button>
                          </div>
                        </fieldset>
                      )}
                    </section>
                    <section className="panel">
                      <Section title="常用时间词" subtitle="实际生效的代码规则，只读展示" />
                      <div className="cap-list">
                        {[
                          ['上班', settings?.time_defaults?.work_start],
                          ['中午 / 上午', settings?.time_defaults?.lunch],
                          ['下午 / 下班', settings?.time_defaults?.afternoon],
                          ['晚上 / 今晚', settings?.time_defaults?.evening],
                          ['午饭前', settings?.time_defaults?.lunch_before],
                          ['午休期间完成', settings?.time_defaults?.lunch_during],
                          ['午饭后完成', settings?.time_defaults?.lunch_after],
                          ['今天内完成', settings?.time_defaults?.end_of_day],
                        ].map(/** Render a configured time expression and its current default. */ ([label, value]) => <div key={label}><span>{label}</span><b>{value}</b></div>)}
                      </div>
                      <div className="notice"><Info size={18} />{settings?.time_defaults?.note || '明确钟点优先；过期不自动顺延。'}</div>
                    </section>
                  </div>
                  <aside className="panel scope-guide" aria-label="数据权限说明">
                    <ShieldCheck size={25} />
                    <h2>管理权限与业务权限分开</h2>
                    <p>拥有管理入口，不代表可以修改钉钉目录、扩大委派人数或绕过任务权限。</p>
                    <ul>
                      <li>成员启停：本安装的 A1 使用策略</li>
                      <li>只读角色：禁止接收新任务与提交进展</li>
                      <li>数据范围：当前只支持本人</li>
                      <li>下派范围：可阻止新任务与交接目标</li>
                    </ul>
                    <hr />
                    <h3>通知与目录（只读）</h3>
                    <p>机器人通知：{settings?.notification?.configured ? '已配置' : '未配置'}。目录：{settings?.directory?.state || '未配置'}。</p>
                    <p className="muted">这些策略由私有配置和钉钉授权决定，不在页面内修改。</p>
                  </aside>
                </div>
              )}
            </>
          )}

          <footer className="page-footer"><span>A1 管理中心</span><span>{session?.organization?.name || ''} · 真实业务数据 · 操作均记录</span></footer>
        </main>
      </div>

      <nav className="mobile-nav" aria-label="手机管理导航">{nav}</nav>

      {toast && <div className="toast" role="status"><CheckCircle2 size={18} />{toast}<button aria-label="关闭提示" onClick={/** Dismiss the current notification toast. */ () => setToast('')}><X size={16} /></button></div>}

      {modal?.kind === 'person' && (
        <PersonEditor
          key={modal.id}
          person={people.find(/** Find the member whose detail editor is open. */ (item) => item.id === modal.id) || members.items.find(/** Find the member whose detail editor is open. */ (item) => item.id === modal.id)}
          members={members.items}
          busy={saveBusy}
          grantBusy={grantBusy}
          onClose={/** Open or dismiss the requested administration dialog. */ () => { setModal(null); members.reload(); }}
          onSave={saveMember}
          onRevoke={revokeDelegate}
          onGrant={grantDelegate}
        />
      )}
      {modal?.kind === 'bulk' && (
        <BulkDialog
          modal={modal}
          people={people}
          busy={saveBusy}
          onClose={/** Open or dismiss the requested administration dialog. */ () => setModal(null)}
          onConfirm={saveBulk}
        />
      )}
      {taskDetail && <TaskDetail key={taskDetail.id} task={taskDetail} onChanged={/** Reload the task list after its archive state changes. */ () => tasks.reload()} onClose={/** Close the task detail dialog. */ () => setTaskDetail(null)} />}
      {caseDetail && (
        <Dialog drawer title="未直接成功案例" subtitle={caseDetail.id.slice(0, 8) + ' · ' + (caseDetail.date || '')} onClose={/** Close the diagnostic case detail dialog. */ () => setCaseDetail(null)} footer={<button className="button" onClick={/** Close the diagnostic case detail dialog. */ () => setCaseDetail(null)}>关闭详情</button>}>
          <div className="notice amber">首次未成功：{caseDetail.reason_label}</div>
          <h3>原始转写</h3>
          <blockquote className="transcript">{caseDetail.transcript || '没有可用的原始转写。'}</blockquote>
          <div className="review-box">
            <p><span>停留环节</span><b>{caseDetail.phase || '—'}</b></p>
            <p><span>当前结果</span><b>{caseDetail.outcome_label}</b></p>
            <p><span>失败代码</span><b>{caseDetail.code || '—'}</b></p>
            <p><span>原始录音</span><b>{caseDetail.audio_available ? '已保留' : '不可用'}</b></p>
            <p><span>通知状态</span><b>{{ failed: '通知失败', unknown: '通知待核对', accepted: '通知已接受', pending: '通知待发送', none: '无外部通知' }[caseDetail.notification] || '—'}</b></p>
          </div>
          <h3>识别与核对信息</h3>
          <p className="body-copy">{caseDetail.manual ? '本次下派经过人工补充或选择；首次原因不会因补全而被改写。' : '本次自动处理未直接成功，原始录音和处理记录已保留。'}</p>
          <h3>建议处理方式</h3>
          <p className="body-copy">{caseDetail.suggestion}</p>
          <h3>处理记录</h3>
          <ol className="case-timeline">
            {(caseDetail.history || []).slice(0, 10).map(/** Render one history event from the current data. */ (item, index) => (
              <li key={index}><strong>{({ instruction_updated: '发起人更新指令', person_selection: '人员选择', queued_at: '进入处理队列', process_started_at: '开始转写与理解', asr_finished_at: '转写完成' })[item.kind] || item.kind}</strong> · {clockLabel(item.at)}<small>{(item.actor && item.actor.name) || ''}</small></li>
            ))}
            {!(caseDetail.history || []).length && <li>没有更多处理记录</li>}
          </ol>
          <div className="notice"><Info size={18} />管理页只读查看；如需补充或重试，请在录音发起人的工作台中处理。</div>
        </Dialog>
      )}
      {modal?.kind === 'identity' && (
        <Dialog title="当前管理身份" onClose={/** Open or dismiss the requested administration dialog. */ () => setModal(null)}>
          <div className="identity"><span className="avatar">{(session?.user?.name || '管').slice(-1)}</span><div><h3>{session?.user?.name || '管理员'}</h3><p>{session?.organization?.name || ''} · 管理员</p></div></div>
          <div className="review-box">
            <p><span>人员管理</span><b>当前企业</b></p>
            <p><span>业务数据</span><b>当前企业（所有者范围）</b></p>
            <p><span>管理授权</span><b>服务端记录</b></p>
          </div>
          <p className="body-copy">管理权限由服务端管理员授权记录校验；浏览器不能自行声明角色。委派成员不能进入管理中心。</p>
        </Dialog>
      )}
    </div>
  );
}

/** Confirm member enablement or disablement and collect required task handover details. */
function BulkDialog({ modal, people, busy, onClose, onConfirm }) {
  const selected = people.filter(/** Keep members selected for the pending batch action. */ (item) => modal.ids.includes(item.id));
  const open = selected.reduce(/** Accumulate the selected members' open task count. */ (sum, item) => sum + item.open_tasks, 0);
  const [mode, setMode] = useState('keep');
  const [target, setTarget] = useState('');
  const candidates = people.filter(/** Check that the member is an eligible handover target. */ (item) => item.assignable && !modal.ids.includes(item.id));
  return (
    <Dialog
      title={modal.action === 'enable' ? `启用 ${selected.length} 位成员的任务权限` : `停用 ${selected.length} 位成员的任务权限`}
      subtitle={modal.action === 'enable' ? '开通后可登录工作台并被指派任务' : '停用后不能登录，也不能被指派新任务；历史记录保留'}
      onClose={onClose}
      footer={<><button className="button" onClick={onClose}>取消</button><button className="primary" disabled={busy || (modal.action === 'disable' && open > 0 && mode === 'reassign' && !target)} onClick={/** Submit the confirmed batch action with its handover mode and target. */ () => onConfirm(mode, target)}>{busy && <Loader2 size={16} className="spin" />}确认{modal.action === 'enable' ? '启用' : '停用'}</button></>}
    >
      <div className="selection-names">{selected.map(/** Render the selected member name in the batch confirmation. */ (item) => <span key={item.id}>{item.name}</span>)}</div>
      <div className="review-box">
        <p><span>角色</span><b>保持现有</b></p>
        <p><span>工作台登录</span><b>不受影响</b></p>
        <p><span>数据范围</span><b>仅本人</b></p>
        <p><span>下派范围</span><b>保持现有</b></p>
        <p><span>未完成任务</span><b>{open} 项</b></p>
      </div>
      {modal.action === 'disable' && open > 0 && (
        <div className="notice amber">
          <TriangleAlert size={20} />
          <div>
            <strong>所选成员还有 {open} 项未完成任务</strong>
            <label className="field">处理方式
              <select aria-label="批量任务处理方式" value={mode} onChange={/** Select whether disabled members retain tasks or hand them over. */ (event) => setMode(event.target.value)}>
                <option value="keep">保留现有任务</option>
                <option value="reassign">交接给其他成员</option>
              </select>
            </label>
            {mode === 'reassign' && (
              <label className="field">接手成员
                <select aria-label="批量接手成员" value={target} onChange={/** Select the member who will receive handover or custodial responsibility. */ (event) => setTarget(event.target.value)}>
                  <option value="">选择可下派成员</option>
                  {candidates.map(/** Render one labeled selector option. */ (item) => <option key={item.id} value={item.id}>{item.name} · {item.department || '未分配部门'}</option>)}
                </select>
              </label>
            )}
          </div>
        </div>
      )}
      <p className="body-copy">启用或停用会立即写入当前安装，并记录管理员操作。</p>
    </Dialog>
  );
}

createRoot(document.getElementById('root')).render(<App />);
