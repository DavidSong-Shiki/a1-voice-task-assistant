import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  Activity, ArrowLeft, ArrowUpRight, Building2, ChartNoAxesCombined, Check, CheckCheck, CheckCircle2, ChevronRight,
  ClipboardList, Clock3, Download, History, Inbox, Info, LayoutDashboard, Loader2, LogOut,
  Cpu, Eye, EyeOff, Moon, RefreshCw, Search, Settings2, ShieldCheck, Sun, TriangleAlert, UserCheck, Users, UserX, X,
} from 'lucide-react';
import { api, ApiError, download } from './api';
import { loginWithPassword } from './auth';
import { bytes, clockLabel, labels, timeLabel, tone } from './format';
import Operations from './Operations';
import './style.css';

const PAGES = [
  ['overview', '管理概览', LayoutDashboard],
  ['people', '人员与权限', Users],
  ['data', '任务与数据', ChartNoAxesCombined],
  ['runs', '运行状态', Activity],
  ['model', '模型与密钥', Cpu],
  ['settings', '设置与记录', Settings2],
];
const STATUS_TABS = [['all', '全部'], ['active', '已启用'], ['pending', '待启用'], ['disabled', '已停用']];
const TASK_STATES = [
  ['all', '全部状态'], ['open', '待处理'], ['in_progress', '进行中'],
  ['returned', '待补全'], ['awaiting_acceptance', '待验收'], ['completed', '已完成'], ['overdue', '已逾期'],
];

function Badge({ children }) {
  return <span className={'badge ' + tone(children)}><i />{children}</span>;
}

function Empty({ title = '没有符合条件的结果', text = '试试其他关键词，或清除筛选条件。', action }) {
  return <div className="empty"><Inbox size={30} /><h3>{title}</h3><p>{text}</p>{action}</div>;
}

function Dialog({ title, subtitle, children, footer, onClose, drawer = false }) {
  const ref = useRef();
  useEffect(() => {
    const focus = document.activeElement;
    ref.current.showModal();
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = '';
      focus?.focus?.();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      className={drawer ? 'drawer' : ''}
      aria-labelledby="dialog-title"
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
    >
      <div className="dialog-head">
        <div><h2 id="dialog-title">{title}</h2>{subtitle && <p>{subtitle}</p>}</div>
        <button className="icon-btn" aria-label="关闭" onClick={onClose}><X size={20} /></button>
      </div>
      <div className="dialog-body">{children}</div>
      {footer && <div className="dialog-foot">{footer}</div>}
    </dialog>
  );
}

function Avatar({ person }) {
  const name = person?.name || '未命名';
  return <span className={'avatar tone-' + (Number((person?.id || '').slice(-2)) % 4 || 0)}>{name.slice(-2)}</span>;
}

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

function Section({ title, subtitle, action, onClick }) {
  return (
    <div className="section-head">
      <div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>
      {action && <button className="text-button" onClick={onClick}>{action}<ArrowUpRight size={15} /></button>}
    </div>
  );
}

function SearchBox({ value, onChange, placeholder }) {
  return (
    <div className="search">
      <Search size={18} />
      <input aria-label={placeholder} placeholder={placeholder} value={value} onChange={(event) => onChange(event.target.value)} />
      {value && <button aria-label="清除搜索" onClick={() => onChange('')}><X size={15} /></button>}
    </div>
  );
}

function OverviewChart({ trend }) {
  const max = Math.max(4, ...trend.map((item) => item.created));
  return (
    <div className="chart" role="img" aria-label={trend.map((item) => `${item.date} 创建 ${item.created} 项、完成 ${item.completed} 项`).join('；')}>
      <div className="chart-y">{[max, Math.round(max * 2 / 3), Math.round(max / 3), 0].map((value) => <span key={value}>{value}</span>)}</div>
      <div className="chart-plot">
        <div className="chart-lines"><i /><i /><i /><i /></div>
        <div className="chart-bars">
          {trend.map((item, index) => (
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

function LogList({ logs }) {
  if (!logs.length) return <Empty title="还没有管理记录" text="开通、停用、交接和清理都会记录在这里。" />;
  return (
    <div className="log-list">
      {logs.map((log) => (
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
          <form className="admin-login" onSubmit={async (event) => { event.preventDefault(); await onLogin(username, password); setPassword(''); }}>
            {message && <div className="notice error" role="alert">{message}</div>}
            <label className="field">用户名<input name="username" spellCheck={false} autoComplete="username" required value={username} onChange={event => setUsername(event.target.value)} /></label>
            <label className="field">密码<span className="secret-input"><input type={visible ? 'text' : 'password'} name="password" autoComplete="current-password" required value={password} onChange={event => setPassword(event.target.value)} /><button type="button" className="icon-btn" aria-label={visible ? '隐藏密码' : '显示密码'} onClick={() => setVisible(!visible)}>{visible ? <EyeOff size={18} /> : <Eye size={18} />}</button></span></label>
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

function ModelSettings({ onToast, onAuthError }) {
  const [data, setData] = useState(null);
  const [form, setForm] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [key, setKey] = useState('');
  const [busy, setBusy] = useState(false);
  const [keyDialog, setKeyDialog] = useState(null);
  const [password, setPassword] = useState('');
  const [fullKey, setFullKey] = useState('');
  const [dialogError, setDialogError] = useState('');
  const [dialogBusy, setDialogBusy] = useState(false);
  const dialogSession = useRef(0);
  const closeKeyDialog = () => { dialogSession.current++; setKeyDialog(null); setPassword(''); setFullKey(''); setDialogError(''); setDialogBusy(false); };
  useEffect(() => {
    if (!fullKey) return;
    const timer = setTimeout(() => { setFullKey(''); setPassword(''); }, 30000);
    return () => clearTimeout(timer);
  }, [fullKey]);
  useEffect(() => () => { dialogSession.current++; }, []);
  const reveal = async event => {
    event.preventDefault();
    const session = dialogSession.current;
    setDialogBusy(true); setDialogError('');
    try { const value = await api.revealApiKey(keyDialog.provider.id, password); if (session === dialogSession.current) { setFullKey(value.api_key); setPassword(''); } }
    catch (problem) { if (session === dialogSession.current) { if (problem.code === 'ADMIN_PASSWORD_INVALID') setDialogError('密码不正确'); else { onAuthError(problem); setDialogError(problem.message); } } }
    finally { if (session === dialogSession.current) setDialogBusy(false); }
  };
  const removeKey = async () => {
    setDialogBusy(true); setDialogError('');
    try { await api.deleteApiKey(keyDialog.provider.id, data.version); closeKeyDialog(); await load(); onToast('已删除'); }
    catch (problem) { onAuthError(problem); if (problem.status === 409) { closeKeyDialog(); await load(); setError('设置已被他人修改，已重新读取。'); } else setDialogError(problem.message); }
    finally { setDialogBusy(false); }
  };
  const load = useCallback(async () => {
    setLoading(true);
    try { const value = await api.model(); setData(value); setForm({ provider: value.active.provider, model: value.active.model }); }
    catch (problem) { onAuthError(problem); setError(problem.message); }
    finally { setLoading(false); }
  }, [onAuthError]);
  useEffect(() => { load(); }, [load]);
  const save = async () => {
    setBusy(true); setError('');
    try {
      const value = await api.activateModel({ version: data.version, provider: form.provider, model: form.model, ...(key.trim() ? { api_key: key.trim() } : {}) });
      setData(value); setForm({ provider: value.active.provider, model: value.active.model }); setKey('');
      onToast(`已切换到 ${value.providers.find(item => item.id === value.active.provider)?.label} · 模型 ${value.active.model}，连接正常`);
    } catch (problem) {
      onAuthError(problem);
      if (problem.status === 409) { await load(); setKey(''); setError('设置已被他人修改，已重新读取。'); }
      else setError(problem.message);
    } finally { setBusy(false); }
  };
  if (loading) return <section className="panel"><p role="status">正在读取…</p></section>;
  if (!data) return <section className="panel"><p role="alert">{error}</p><button className="button" onClick={() => { setError(''); load(); }}>重试</button></section>;
  const provider = data.providers.find(item => item.id === form.provider);
  const status = { ok: ['green', '可用'], unverified: ['amber', '未验证'], error: ['red', '不可用'] }[data.status] || ['amber', '未验证'];
  return <div className="settings-grid model-settings">
    <div>
      <section className="panel"><Section title="当前使用" />
        <div className="review-box"><p>服务商<b>{data.providers.find(item => item.id === data.active.provider)?.label}</b></p><p>模型<b>{data.active.model}</b></p><p>状态<span className={'badge ' + status[0]}><i />{status[1]}</span></p><p>最近检测<b>{data.checked_at ? clockLabel(data.checked_at) : '尚未检测'}</b></p></div>
      </section>
      <section className="panel"><Section title="① 选服务商" /><fieldset className="provider-grid" disabled={busy}><legend>选择服务商</legend>{data.providers.map(item => <label key={item.id} className={'provider-card' + (form.provider === item.id ? ' selected' : '')}><input type="radio" name="provider" value={item.id} checked={form.provider === item.id} onChange={() => { setForm({ provider: item.id, model: item.models[0].id }); setKey(''); setError(''); }} /><span><strong>{item.label}</strong><small className={item.api_key.configured ? 'provider-configured' : ''}>{item.api_key.configured ? `已配置 Key · 尾号 ${item.api_key.last4}` : '未配置'}</small>{data.active.provider === item.id && <em className="badge">使用中</em>}</span></label>)}</fieldset></section>
      <section className="panel provider-form">
        <Section title="② 选模型" />
        <label className="field">模型<select name="model" value={form.model} disabled={busy} onChange={event => { setForm({ ...form, model: event.target.value }); setError(''); }}>{provider.models.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}</select></label>
        <Section title="③ 填 API Key" />
        <label className="field">API Key<input name="api_key" autoComplete="off" spellCheck={false} type="password" value={key} disabled={busy} aria-describedby="key-help" onChange={event => { setKey(event.target.value); setError(''); }} /><small id="key-help">{provider.api_key.configured ? `已配置 · 尾号 ${provider.api_key.last4}，留空沿用` : '请填写 API Key'}</small></label>
        {error && <div className="notice error" role="alert">{error}</div>}
        <div className="savebar"><span>{!provider.api_key.configured && !key.trim() ? '请填写 API Key' : '保存时自动检测连接，成功后启用。'}</span><button className="primary" disabled={busy || (!provider.api_key.configured && !key.trim())} onClick={save}>{busy && <Loader2 className="spin" size={18} aria-hidden="true" />}{busy ? '正在检测连接…' : '保存并启用'}</button></div>
      </section>
      <section className="panel stored-keys"><Section title="已存储的密钥" />
        {data.providers.filter(item => item.api_key.configured).length ? <div className="stored-key-list">{data.providers.filter(item => item.api_key.configured).map(item => <div className="stored-key-row" key={item.id} data-provider={item.id}>
          <div className="stored-key-info"><strong>{item.label}</strong>{data.active.provider === item.id && <span className="badge">使用中</span>}<code>{item.api_key.masked}</code><small>更新时间：{clockLabel(item.api_key.updated_at)}</small></div>
          <div className="stored-key-actions"><button className="button" onClick={() => { setKeyDialog({ type: 'reveal', provider: item }); setDialogError(''); }}>显示</button><button className="button" disabled={data.active.provider === item.id} aria-describedby={data.active.provider === item.id ? 'active-key-help' : undefined} onClick={() => { setKeyDialog({ type: 'delete', provider: item }); setDialogError(''); }}>删除</button></div>
          {data.active.provider === item.id && <small id="active-key-help" className="stored-key-help">使用中的密钥不能删除，请先切换服务商</small>}
        </div>)}</div> : <Empty title="还没有保存任何 API Key" text="保存并启用服务商后，密钥会显示在这里。" />}
      </section>
      {keyDialog && <Dialog title={keyDialog.type === 'reveal' ? '显示 API Key' : '删除 API Key'} subtitle={keyDialog.provider.label} onClose={closeKeyDialog} footer={keyDialog.type === 'delete' && <><button className="button" disabled={dialogBusy} onClick={closeKeyDialog}>取消</button><button className="primary" disabled={dialogBusy} onClick={removeKey}>{dialogBusy ? '正在删除…' : '确认删除'}</button></>}>
        {keyDialog.type === 'reveal' ? fullKey ? <><p>30 秒后自动隐藏，关闭对话框后立即清除。</p><code className="revealed-key">{fullKey}</code><button className="button" onClick={async () => { try { await navigator.clipboard.writeText(fullKey); onToast('已复制'); } catch { setDialogError('复制失败，请手动选择密钥复制'); } }}>复制</button></> : <form onSubmit={reveal}><label className="field">管理员密码<input type="password" name="admin_password" autoComplete="current-password" value={password} onChange={event => setPassword(event.target.value)} disabled={dialogBusy} /></label><button className="primary" disabled={dialogBusy || !password}>{dialogBusy ? '正在验证…' : '确认显示'}</button></form> : <p>确定删除此服务商已保存的 API Key？删除后需要重新填写才能启用。</p>}
        {dialogError && <div className="notice error" role="alert">{dialogError}</div>}
      </Dialog>}
    </div>
    <aside className="panel scope-guide"><Section title="说明" /><ul><li>只有管理员能修改</li><li>每次修改都会记入「设置与记录 › 操作记录」</li><li>Key 无效时录音会转为人工确认，不会丢失</li><li>保存时会自动检测连接，失败不会切换</li></ul></aside>
  </div>;
}

const memberLoader = (params) => api.members({ ...params, page_size: 50 });
const taskLoader = (params) => api.tasks({ ...params, page_size: 50 });
const qualityLoader = async (params) => {
  const value = await api.quality({ ...params, page_size: 50 });
  return { ...value, items: value.cases.items, total: value.cases.total };
};
const storageLoader = (params) => api.storage({ ...params, page_size: 50 });
const auditLoader = (params) => api.audit({ ...params, page_size: 50 });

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

  const fetchPage = async (reset) => {
    const token = ++seq.current;
    setLoading(true);
    setError(null);
    try {
      const nextPage = reset ? 1 : pageRef.current + 1;
      const value = await loader({ ...filtersRef.current, page: nextPage });
      if (token !== seq.current) return;
      setItems((previous) => (reset ? value.items : [...previous, ...value.items]));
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

  useEffect(() => {
    if (!enabled) return;
    const timer = setTimeout(() => fetchPage(true), 250);
    return () => clearTimeout(timer);
    // Filters are the only trigger; fetchPage reads the latest values via refs.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filters, enabled]);

  return { filters, setFilters, items, total, page, meta, loading, error, more: () => fetchPage(false), reload: () => fetchPage(true) };
}

function newRevokeKey() {
  const random = typeof crypto !== 'undefined' && crypto.randomUUID
    ? crypto.randomUUID()
    : Date.now().toString(36) + Math.random().toString(36).slice(2);
  return 'admin-center-revoke-' + random;
}

function newGrantKey() {
  const random = typeof crypto !== 'undefined' && crypto.randomUUID
    ? crypto.randomUUID()
    : Date.now().toString(36) + Math.random().toString(36).slice(2);
  return 'admin-center-grant-' + random;
}

function PersonEditor({ person, members, onClose, onSave, onRevoke, onGrant, busy, grantBusy }) {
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
  const [idempotencyKey] = useState(newRevokeKey);
  const [grantKey] = useState(newGrantKey);
  const backRef = useRef(null);
  const triggerRef = useRef(null);
  const restoreFocus = useRef(false);
  const reducing = !draft.enabled || draft.role === 'viewer';
  const needsHandover = reducing && person.open_tasks > 0;
  const candidates = members.filter((item) => item.id !== person.id && item.assignable);
  const isDelegate = person.role === 'delegate';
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
  const grantDisabled = !person.delegate_grantable || dirty || busy || granting;

  useEffect(() => {
    if (step) {
      restoreFocus.current = true;
      backRef.current?.focus();
    } else if (restoreFocus.current) {
      restoreFocus.current = false;
      triggerRef.current?.focus();
    }
  }, [step]);

  const stepBack = () => {
    setStep('');
    setRevokeError('');
    setGrantError('');
  };

  const close = () => {
    if (step) stepBack();
    else onClose();
  };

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
          <button ref={triggerRef} className="danger-button" onClick={() => { setStep('revoke'); setHandover('keep'); setTarget(''); setRevokeError(''); }}>
            <UserX size={16} />撤销负责人权限
          </button>
        </>
      ) : (
        <>
          <button className="button" onClick={onClose}>取消</button>
          <button
            className="primary"
            disabled={!dirty || busy || (needsHandover && handover === 'reassign' && !target)}
            onClick={() => onSave({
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
                <select aria-label="撤销后的任务处理方式" value={handover} onChange={(event) => setHandover(event.target.value)}>
                  <option value="keep">保留现有任务（仍归属该成员）</option>
                  <option value="reassign">交接给其他成员</option>
                </select>
                <small>{handover === 'keep' ? '对方失去登录资格后，保留的任务仍需由管理员跟进。' : '交接会按现有任务引擎更新任务，并向接手成员发送通知。'}</small>
              </label>
              {handover === 'reassign' && (
                <label className="field">接手成员
                  <select aria-label="接手成员" value={target} onChange={(event) => setTarget(event.target.value)}>
                    <option value="">选择可下派成员</option>
                    {candidates.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.department || '未分配部门'}</option>)}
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
                <select aria-label="任务权限状态" value={draft.enabled ? 'active' : 'disabled'} onChange={(event) => setDraft({ ...draft, enabled: event.target.value === 'active' })}>
                  <option value="active">已启用任务权限</option>
                  <option value="disabled">已停用</option>
                </select>
                <small>此设置同时控制工作台登录与任务权限：停用后该成员不能登录，也不能被指派新任务。历史记录保留，所有者不能停用。</small>
              </label>
              <label className="field">角色
                <select aria-label="角色" value={draft.role} onChange={(event) => setDraft({ ...draft, role: event.target.value })}>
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
                <select aria-label="下派范围" value={draft.dispatch_scope} onChange={(event) => setDraft({ ...draft, dispatch_scope: event.target.value })}>
                  <option value="assigned">仅被下派</option>
                  <option value="none">不可下派</option>
                </select>
                <small>不可下派会阻止新任务和交接目标选择；已有任务保留。</small>
              </label>
              <label className="field">备注
                <input aria-label="备注" maxLength={500} value={draft.note} onChange={(event) => setDraft({ ...draft, note: event.target.value })} placeholder="可选，仅管理员可见" />
              </label>
              {needsHandover && (
                <div className="notice amber">
                  <TriangleAlert size={20} />
                  <div>
                    <strong>还有 {person.open_tasks} 项未完成任务</strong>
                    <p>停用或改为只读前，请选择保留现有任务，或交接给其他可下派成员。</p>
                    <label className="field">处理方式
                      <select aria-label="任务处理方式" value={handover} onChange={(event) => setHandover(event.target.value)}>
                        <option value="keep">保留现有任务（成员停用）</option>
                        <option value="reassign">交接给其他成员</option>
                      </select>
                    </label>
                    {handover === 'reassign' && (
                      <label className="field">接手成员
                        <select aria-label="接手成员" value={target} onChange={(event) => setTarget(event.target.value)}>
                          <option value="">选择可下派成员</option>
                          {candidates.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.department || '未分配部门'}</option>)}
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
                <button ref={triggerRef} className="button" disabled={grantDisabled} onClick={() => { setStep('grant'); setGrantError(''); }}>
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

function TaskDetail({ task, onClose }) {
  return (
    <Dialog drawer title="任务详情" subtitle={task.id} onClose={onClose} footer={<button className="button" onClick={onClose}>关闭详情</button>}>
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
          {task.progress.slice(-8).reverse().map((item, index) => (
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
          {task.timeline.slice(0, 12).map((item, index) => (
            <li key={index}><strong>{item.event}</strong> · {clockLabel(item.at)}<small>{(item.actor && item.actor.name) || '系统'}</small></li>
          ))}
        </ol>
      ) : <p className="body-copy">没有可见的审计记录。</p>}
      <div className="notice"><Info size={18} />管理页只读查看。任务执行、验收和附件在工作台完成。</div>
    </Dialog>
  );
}

export default function App() {
  const [phase, setPhase] = useState('loading');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [session, setSession] = useState(null);
  const [overview, setOverview] = useState(null);
  const [settings, setSettings] = useState(null);
  const [page, setPage] = useState(() => (PAGES.some(([id]) => id === location.hash.slice(1)) ? location.hash.slice(1) : 'overview'));
  const [theme, setTheme] = useState(() => localStorage.getItem('a1-admin-theme') || 'light');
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
  const settingsDirty = !!settingsDraft && !!settings && ['require_approval','new_member_role','new_member_dispatch_scope','note'].some(key => (settingsDraft[key] ?? '') !== (settings[key] ?? ''));
  const archiveDirty = !!archiveDraft && !!archive && ((archiveDraft.enabled !== (archive.auto_archive_days !== null)) || (archiveDraft.enabled && Number(archiveDraft.days) !== archive.auto_archive_days));
  const archiveValid = !archiveDraft?.enabled || (Number.isInteger(Number(archiveDraft.days)) && Number(archiveDraft.days) >= 30 && Number(archiveDraft.days) <= 365);
  useEffect(() => {
    if (!settingsDirty && !archiveDirty) return;
    const protect = event => { event.preventDefault(); event.returnValue = ''; };
    window.addEventListener('beforeunload', protect);
    return () => window.removeEventListener('beforeunload', protect);
  }, [settingsDirty, archiveDirty]);
  const toastTimer = useRef();

  const tell = useCallback((text) => {
    clearTimeout(toastTimer.current);
    setToast(text);
    toastTimer.current = setTimeout(() => setToast(''), 4000);
  }, []);
  useEffect(() => () => clearTimeout(toastTimer.current), []);

  const authError = useCallback((problem) => {
    if (!(problem instanceof ApiError)) return;
    if (problem.status === 401) setPhase('login');
    if (problem.status === 403) {
      setMessage(problem.message);
      setPhase('disabled');
    }
  }, []);

  const members = useList(memberLoader, { query: '', department: '', status: 'all' }, authError, phase === 'ready');
  const tasks = useList(taskLoader, { days, department: '', status: 'all', query: '', scope: 'all' }, authError, phase === 'ready');
  const quality = useList(qualityLoader, { days, reason: 'all', outcome: 'all' }, authError, phase === 'ready');
  const storage = useList(storageLoader, { days, category: 'all', eligible: false }, authError, phase === 'ready');
  const audit = useList(auditLoader, { category: 'admin', query: '' }, authError, phase === 'ready');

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

  useEffect(() => { loadSession(); }, [loadSession]);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('a1-admin-theme', theme);
  }, [theme]);

  const showPage = useCallback((next) => {
    setPage(next);
    setSelected([]);
    window.scrollTo(0, 0);
    if (next === 'overview') setDepartment('全部部门');
  }, []);

  useEffect(() => {
    // 钉钉 PC 容器会把真实的 <a href> 跳转（包括仅改 hash）当成新标签页打开，
    // 因此页内切换统一走 history.pushState；这里只负责浏览器后退/前进与手动改 hash。
    const onLocation = () => {
      showPage(PAGES.some(([id]) => id === location.hash.slice(1)) ? location.hash.slice(1) : 'overview');
    };
    window.addEventListener('popstate', onLocation);
    window.addEventListener('hashchange', onLocation);
    return () => {
      window.removeEventListener('popstate', onLocation);
      window.removeEventListener('hashchange', onLocation);
    };
  }, [showPage]);

  useEffect(() => {
    if (phase !== 'ready') return;
    let cancelled = false;
    setOverview(null);
    setOverviewLoad({ loading: true, error: '' });
    api.overview(days).then(value => {
      if (!cancelled) { setOverview(value); setOverviewLoad({ loading: false, error: '' }); }
    }).catch(problem => {
      if (!cancelled) { authError(problem); setOverviewLoad({ loading: false, error: '暂时无法读取管理数据，请重试。' }); }
    });
    return () => { cancelled = true; };
  }, [phase, days, overviewRetry, authError]);

  useEffect(() => {
    if (phase !== 'ready') return;
    let cancelled = false;
    setSettingsError('');
    api.settings().then(configuration => {
      if (cancelled) return;
      setSettings(configuration);
      setSettingsDraft(previous => previous ?? { ...configuration, note: configuration.note || '' });
    }).catch(problem => {
      if (!cancelled) { authError(problem); setSettingsError('暂时无法读取管理设置，请重试。'); }
    });
    return () => { cancelled = true; };
  }, [phase, settingsRetry, authError]);

  useEffect(() => {
    if (phase !== 'ready' || page !== 'settings') return;
    let cancelled = false;
    setArchiveError('');
    api.archiveSettings().then(value => {
      if (cancelled) return;
      setArchive(value);
      setArchiveDraft(previous => previous ?? { version: value.version, enabled: value.auto_archive_days !== null, days: value.auto_archive_days ?? value.default_days ?? 90 });
    }).catch(problem => {
      if (!cancelled) { authError(problem); setArchiveError('暂时无法读取归档设置，请重试。'); }
    });
    return () => { cancelled = true; };
  }, [phase, page, archiveRetry, authError]);

  useEffect(() => {
    if (phase !== 'ready') return;
    const departmentValue = department === '全部部门' ? '' : department;
    members.setFilters((previous) => (previous.department === departmentValue && previous.query === query && previous.status === peopleStatus
      ? previous : { ...previous, department: departmentValue, query, status: peopleStatus }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [department, query, peopleStatus]);

  useEffect(() => {
    if (phase !== 'ready') return;
    const departmentValue = department === '全部部门' ? '' : department;
    tasks.setFilters((previous) => (previous.days === days && previous.department === departmentValue && previous.query === query && previous.status === taskState && previous.scope === taskScope
      ? previous : { ...previous, days, department: departmentValue, query, status: taskState, scope: taskScope }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [days, department, query, taskState, taskScope]);

  useEffect(() => {
    if (phase !== 'ready') return;
    quality.setFilters((previous) => (previous.days === days ? previous : { ...previous, days }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [days]);

  useEffect(() => {
    if (phase !== 'ready') return;
    storage.setFilters((previous) => (previous.days === days ? previous : { ...previous, days }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [days]);

  useEffect(() => {
    if (phase !== 'ready') return;
    audit.setFilters((previous) => (previous.category === auditCategory && previous.query === auditQuery
      ? previous : { ...previous, category: auditCategory, query: auditQuery }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [auditCategory, auditQuery]);

  const login = async (username, password) => {
    setBusy(true);
    setMessage('');
    try {
      await loginWithPassword(username, password);
      await loadSession();
    } catch (problem) {
      setMessage(problem.status === 401 ? '用户名或密码不正确。' : problem.status === 429 ? `尝试次数过多，请 ${Math.ceil((problem.retry_after_seconds || 900) / 60)} 分钟后再试。` : problem.message || '登录服务暂不可用，请稍后重试。');
    } finally {
      setBusy(false);
    }
  };

  const logout = async () => {
    try { await api.logout(); setSession(null); setMessage(''); setPhase('login'); }
    catch (problem) { tell(problem.message || '退出失败，请重试。'); }
  };

  const refresh = async () => {
    setOverviewRetry(value => value + 1);
    // Refresh data without replacing unsaved settings.
    members.reload(); tasks.reload(); quality.reload(); storage.reload(); audit.reload();
    if (!settingsDraft) setSettingsRetry(value => value + 1);
  };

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

  const openTask = async (identifier) => {
    try {
      setTaskDetail(await api.task(identifier));
    } catch (problem) {
      authError(problem);
      tell(problem.message || '无法读取任务详情');
    }
  };

  const openCase = async (identifier) => {
    try {
      setCaseDetail(await api.qualityCase(identifier));
    } catch (problem) {
      authError(problem);
      tell(problem.message || '无法读取案例详情');
    }
  };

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

  const saveSettings = async () => {
    if (!settingsDraft || settingsSaving.current || !settingsDirty) return;
    settingsSaving.current = true;
    setSaveBusy(true);
    const submitted = Object.fromEntries(['version','require_approval','new_member_role','new_member_dispatch_scope','note'].map(key => [key,settingsDraft[key]]));
    try {
      const value = await api.saveSettings(submitted);
      const saved = { ...settings, ...submitted, ...value, note: value.note ?? submitted.note };
      setSettings(saved);
      setSettingsDraft(previous => previous === settingsDraft ? saved : { ...previous, version: saved.version });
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

  const exportCsv = async (path, filename, label) => {
    try {
      await download(path, filename);
      tell(label + '已导出');
    } catch (problem) {
      if (problem.status) authError(problem);
      tell(problem.message || '导出失败');
    }
  };

  const go = (target) => {
    setSelected([]);
    if (target === page) { window.scrollTo({ top: 0 }); return; }
    history.pushState(history.state, '', '#' + target);
    showPage(target);
  };

  const navLink = (target) => (event) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    go(target);
  };

  const people = useMemo(() => members.items.map((item) => ({
    ...item,
    statusLabel: labels.status(item.status),
    roleLabel: labels.role(item.role),
    scope: '仅本人',
    assign: item.dispatch_scope === 'assigned' ? '仅被下派' : '不可下派',
    last: timeLabel(item.last_active),
    active: item.status === 'active',
  })).filter((item) => {
    if (activeOnly && !item.active) return false;
    if (department !== '全部部门' && item.department !== department && !(item.departments || []).includes(department)) return false;
    if (query && !`${item.name}${item.department || ''}${item.roleLabel}${item.id}`.includes(query.trim())) return false;
    return true;
  }), [members.items, activeOnly, department, query]);

  const filteredTasks = useMemo(() => tasks.items.map((item) => ({
    ...item,
    state: item.overdue && item.status !== 'completed' ? '已逾期' : labels.state(item.status),
  })).filter((item) => {
    if (department !== '全部部门' && item.department !== department) return false;
    if (taskState !== 'all') {
      if (taskState === 'overdue' && !item.overdue) return false;
      if (taskState !== 'overdue' && item.status !== taskState) return false;
    }
    if (query && !`${item.title}${item.id}${item.person_name || ''}`.includes(query.trim())) return false;
    return true;
  }), [tasks.items, department, taskState, query]);

  const departmentOptions = useMemo(() => {
    const values = new Set(['全部部门']);
    (members.meta?.departments || []).forEach((value) => values.add(value));
    (tasks.meta?.departments || []).forEach((value) => values.add(value));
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
    <>{PAGES.map(([id, label, Icon]) => (
      <a key={id} href={'#' + id} onClick={navLink(id)} aria-current={page === id ? 'page' : undefined} className={page === id ? 'active' : ''}>
        <Icon size={20} /><span>{label}</span>
        {id === 'people' && pending > 0 && <b>{pending}</b>}
        {id === 'runs' && attention.dispatch_issues > 0 && <b>{attention.dispatch_issues}</b>}
      </a>
    ))}</>
  );

  return (
    <div className="app">
      <a className="skip" href="#content" onClick={(event) => { event.preventDefault(); document.getElementById('content').focus(); }}>跳到内容</a>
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
          <a className="workspace-link" href="/leader/" target="_blank" rel="noreferrer"><ArrowUpRight size={18} />打开工作台</a>
          <div className="admin-person">
            <span className="avatar dark">{(session?.user?.name || '管').slice(-1)}</span>
            <div>{session?.user?.name || '管理员'}<small>管理权限 · 服务端校验</small></div>
            <button className="icon-btn logout-button" aria-label="退出登录" onClick={logout}><LogOut size={18} /></button>
          </div>
        </div>
      </aside>

      <div className="workspace">
        <header className="topbar">
          <div className="crumb"><span className="mobile-brand">A1</span><span>公司管理</span><ChevronRight size={14} /><strong>{PAGES.find(([id]) => id === page)?.[1] || '管理概览'}</strong></div>
          <div className="top-actions">
            <button className="icon-btn logout-button mobile-logout" aria-label="退出登录" onClick={logout}><LogOut size={18} /></button>
            <a className="workbench-return" href="/leader/#page=more" aria-label="返回工作台更多页"><ArrowLeft size={17} /><span>返回工作台</span></a>
            <span className="preview-chip">内部管理</span>
            <button className="icon-btn" aria-label={theme === 'light' ? '切换深色' : '切换浅色'} onClick={() => setTheme(theme === 'light' ? 'dark' : 'light')}>{theme === 'light' ? <Moon size={19} /> : <Sun size={19} />}</button>
            <button className="icon-btn" aria-label="查看管理身份" onClick={() => setModal({ kind: 'identity' })}><ShieldCheck size={20} /></button>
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
                model: '模型与密钥',
                settings: '设置与操作记录',
              })[page]}</h1>
              <p>{({
                overview: '从人员授权到任务完成，在这里掌握真实进展。',
                people: '决定谁能使用、能做什么，以及能看到哪些数据。',
                data: '查看任务进展，找到需要关注的人和事。',
                runs: '区分任务处理与消息通知，及时发现异常。',
                model: '录音整理和自然语言下派使用的大模型。修改后立即对新请求生效。',
                settings: '统一公司使用规则，让每一次调整都有记录。',
              })[page]}</p>
            </div>
            <div className="head-actions">
              {['overview', 'data', 'runs'].includes(page) && (
                <select aria-label="统计时间范围" value={days} onChange={(event) => setDays(Number(event.target.value))}>
                  <option value={7}>近 7 天</option>
                  <option value={14}>近 14 天</option>
                </select>
              )}
              {page === 'people' && <button className="button" onClick={() => exportCsv('/api/v1/admin/members.csv', 'A1-成员清单.csv', '成员清单')}><Download size={17} />导出</button>}
              {page === 'data' && <button className="button" onClick={() => exportCsv('/api/v1/admin/export/tasks.csv?scope=' + taskScope, 'A1-管理任务.csv', '任务')}><Download size={17} />导出任务 CSV</button>}
              {page === 'settings' && <button className="button" onClick={() => exportCsv('/api/v1/admin/audit.csv?category=' + auditCategory, 'A1-操作记录.csv', '操作记录')}><Download size={17} />导出记录</button>}
            </div>
          </div>

          {page === 'model' && <ModelSettings onToast={tell} onAuthError={authError} />}
          {page === 'overview' && (overviewLoad.loading || overviewLoad.error || !overview) && <section className="panel" aria-live="polite">
            <Section title={overviewLoad.error ? '管理数据暂未加载' : '正在读取管理数据'} />
            {overviewLoad.error ? <><p role="alert">{overviewLoad.error}</p><button className="button" onClick={() => setOverviewRetry(value => value + 1)}><RefreshCw size={17} />重试加载概览</button></> : <p><Loader2 size={18} className="spin" />正在读取所选时段的数据…</p>}
          </section>}
          {page === 'overview' && !overviewLoad.loading && !overviewLoad.error && overview && (
            <>
              <section className="attention-strip" aria-label="需要处理">
                <div className="attention-title"><span className="attention-icon"><Inbox size={21} /></span><div><strong>需要你处理</strong><small>先解决眼前的事</small></div></div>
                <button onClick={() => { setPeopleStatus('pending'); setActiveOnly(false); setDepartment('全部部门'); setQuery(''); go('people'); }}><span>待启用任务权限</span><b>{pending}</b><ChevronRight size={16} /></button>
                <button onClick={() => { setTaskState('overdue'); setDepartment('全部部门'); setQuery(''); go('data'); }}><span>逾期任务</span><b>{attention.overdue_tasks}</b><ChevronRight size={16} /></button>
                <button onClick={() => { go('runs'); }}><span>处理异常</span><b>{attention.dispatch_issues}</b><ChevronRight size={16} /></button>
              </section>
              <div className="stat-grid">
                <Stat label="已启用任务权限" value={opened} unit="人" note={`公司目录共 ${counts.all} 人`} icon={Users} onClick={() => { setPeopleStatus('active'); setActiveOnly(false); setDepartment('全部部门'); setQuery(''); go('people'); }} />
                <Stat label="活跃人员" value={overviewStats.active_members || 0} unit="人" note="近 7 天有真实记录" icon={UserCheck} onClick={() => { setPeopleStatus('active'); setActiveOnly(true); setDepartment('全部部门'); setQuery(''); go('people'); }} />
                <Stat label="新增任务" value={overviewStats.tasks_created || 0} unit="项" note={`近 ${days} 天创建`} icon={ClipboardList} onClick={() => { setTaskState('all'); setDepartment('全部部门'); setQuery(''); go('data'); }} />
                <Stat label="逾期任务" value={overviewStats.tasks_overdue || 0} unit="项" note="当前仍未完成" icon={Clock3} onClick={() => { setTaskState('overdue'); setDepartment('全部部门'); setQuery(''); go('data'); }} />
              </div>
              <div className="overview-grid">
                <section className="panel trend">
                  <Section title="工作进展" subtitle={`近 ${days} 天每日创建与完成`} action="查看明细" onClick={() => { setTaskState('all'); go('data'); }} />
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
                    {(overview?.departments || []).map((item, index) => (
                      <button key={item.name} onClick={() => { setDepartment(item.name); setPeopleStatus('all'); setActiveOnly(false); go('people'); }}>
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
                  <Section title="待启用任务权限" subtitle="来自公司组织目录 · 开通后可登录并被指派任务" action="管理全部" onClick={() => { setPeopleStatus('pending'); go('people'); }} />
                  {members.items.filter((item) => item.status === 'pending').slice(0, 3).map((item) => (
                    <div className="compact-person" key={item.id}>
                      <Avatar person={item} />
                      <div><strong>{item.name}</strong><small>{item.is_owner ? '管理空间' : (item.department || '未分配部门')}</small></div>
                      <Badge>待启用</Badge>
                      <button className="button small" onClick={() => setModal({ kind: 'person', id: item.id })}>开通任务权限</button>
                    </div>
                  ))}
                  {!members.items.some((item) => item.status === 'pending') && <Empty title="人员均已处理" text="新发现且需要启用任务权限的成员会出现在这里。" />}
                </section>
                <section className="panel">
                  <Section title="最近管理操作" action="全部记录" onClick={() => { setSettingsTab('记录'); go('settings'); }} />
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
                  {STATUS_TABS.map(([value, label]) => (
                    <button key={value} className={peopleStatus === value ? 'active' : ''} aria-pressed={peopleStatus === value}
                      onClick={() => { setPeopleStatus(value); setActiveOnly(false); setSelected([]); }}>
                      {label}<span>{value === 'all' ? counts.all : counts[value] || 0}</span>
                    </button>
                  ))}
                </div>
                <div className="toolbar">
                  <SearchBox value={query} onChange={(value) => { setQuery(value); }} placeholder="搜索姓名、部门或角色" />
                  <select aria-label="筛选部门" value={department} onChange={(event) => setDepartment(event.target.value)}>
                    {departmentOptions.map((value) => <option key={value}>{value}</option>)}
                  </select>
                </div>
                {activeOnly && <div className="batchbar"><span>仅显示近 7 天活跃人员</span><button className="text-button" onClick={() => { setActiveOnly(false); setSelected([]); }}>清除此筛选<X size={14} /></button></div>}
                {selected.length > 0 && (
                  <div className="batchbar">
                    <strong>已选 {selected.length} 人</strong>
                    <button className="button small" onClick={() => setModal({ kind: 'bulk', action: 'enable', ids: selected })}>启用任务权限</button>
                    <button className="button small" onClick={() => setModal({ kind: 'bulk', action: 'disable', ids: selected })}>停用任务权限</button>
                    <button className="text-button" onClick={() => setSelected([])}>取消选择</button>
                  </div>
                )}
                <div className="people-table">
                  <div className="table-head">
                    <label className="check"><input type="checkbox" aria-label="选择当前筛选的全部人员"
                      ref={(node) => { if (node) node.indeterminate = people.some((item) => !item.is_owner && !item.is_delegate && selected.includes(item.id)) && !people.every((item) => item.is_owner || item.is_delegate || selected.includes(item.id)); }}
                      checked={!!people.filter((item) => !item.is_owner && !item.is_delegate).length && people.filter((item) => !item.is_owner && !item.is_delegate).every((item) => selected.includes(item.id))}
                      onChange={(event) => setSelected(event.target.checked ? people.filter((item) => !item.is_owner && !item.is_delegate).map((item) => item.id) : [])} /></label>
                    <span>成员</span><span>工作台登录 / 任务权限</span><span>角色</span><span>数据范围</span><span>最近活动</span><span>操作</span>
                  </div>
                  {people.map((item) => (
                    <div className="person-row" key={item.id}>
                      <label className="check"><input type="checkbox" aria-label={'选择' + item.name} disabled={item.is_owner || item.is_delegate} checked={selected.includes(item.id)} onChange={(event) => setSelected(event.target.checked ? [...selected, item.id] : selected.filter((id) => id !== item.id))} /></label>
                      <button className="person-name" onClick={() => setModal({ kind: 'person', id: item.id })}><Avatar person={item} /><span><strong>{item.name}</strong><small>{item.is_owner ? '管理空间' : (item.department || '未分配部门')}</small></span></button>
                      <div className="person-status"><Badge>{item.login_enabled ? '可登录' : '不可登录'}</Badge><small className="muted">{item.assignable ? '可接收任务' : '不可接收任务'}</small></div>
                      <span className="person-role">{item.roleLabel}</span>
                      <span className="person-scope">{item.scope}</span>
                      <span className="person-last muted">{item.last}</span>
                      <button className="row-action" onClick={() => setModal({ kind: 'person', id: item.id })}>管理<ChevronRight size={15} /></button>
                    </div>
                  ))}
                </div>
                {!people.length && <Empty action={<button className="button" onClick={() => { setQuery(''); setActiveOnly(false); setDepartment('全部部门'); setPeopleStatus('all'); members.setFilters({ query: '', department: '', status: 'all' }); }}>清除筛选</button>} />}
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
                <Stat label="当前范围任务" value={tasks.meta?.summary?.created || 0} unit="项" note={taskScope === 'history' ? '全部已归档任务' : `近 ${days} 天创建`} icon={ClipboardList} onClick={() => setTaskState('all')} />
                <Stat label="进行中" value={tasks.meta?.summary?.in_progress || 0} unit="项" note="正在推进的安排" icon={Activity} onClick={() => setTaskState('in_progress')} />
                <Stat label="待验收" value={tasks.meta?.summary?.awaiting_acceptance || 0} unit="项" note="等待发起人核对" icon={CheckCheck} onClick={() => setTaskState('awaiting_acceptance')} />
                <Stat label="已逾期" value={tasks.meta?.summary?.overdue || 0} unit="项" note="需关注截止时间" icon={Clock3} onClick={() => setTaskState('overdue')} />
              </div>
              <section className="panel">
                <Section title="任务明细" subtitle="点击任务查看内容与当前处理情况" />
                <div className="toolbar">
                  <SearchBox value={query} onChange={(value) => { setQuery(value); }} placeholder="搜索任务、人员或编号" />
                  <select aria-label="任务范围" value={taskScope} onChange={(event) => setTaskScope(event.target.value)}>
                    <option value="all">全部任务</option>
                    <option value="active">进行中任务</option>
                    <option value="history">历史归档</option>
                  </select>
                  <select aria-label="任务部门" value={department} onChange={(event) => setDepartment(event.target.value)}>{departmentOptions.map((value) => <option key={value}>{value}</option>)}</select>
                  <select aria-label="任务状态" value={taskState} onChange={(event) => { setTaskState(event.target.value); }}>
                    {TASK_STATES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                  </select>
                </div>
                <div className="task-list">
                  {filteredTasks.map((item) => (
                    <button className="task-row" key={item.id} onClick={() => openTask(item.id)}>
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
            <section className="panel dispatch-summary" aria-label="录音下派统计" aria-live="polite" aria-busy={quality.loading}>
              <Section title="录音下派统计" subtitle={`近 ${days} 天 · 按录音提交日期`} />
              {quality.error ? <div role="alert"><p>统计加载失败，请重试。</p><button className="button" onClick={quality.reload}>重试统计</button></div>
                : quality.loading || !quality.meta || quality.meta.window_days !== days ? <p>正在读取录音统计…</p>
                : !quality.meta.metrics?.denominator && !quality.meta.metrics?.processing && !quality.meta.metrics?.cancelled ? <Empty title="暂无录音" text="所选时段内没有录音记录。" />
                : <div className="dispatch-summary-grid">
                  <div>
                    <div className="chart-summary"><strong>{quality.meta.metrics.rate ?? '—'}{quality.meta.metrics.rate == null ? null : <small>%</small>}</strong><div>直接下派成功率</div></div>
                    <dl className="dispatch-counts">
                      <div><dt>直接</dt><dd>{quality.meta.metrics.direct}</dd></div>
                      <div><dt>补充后</dt><dd>{quality.meta.metrics.supplemented}</dd></div>
                      <div><dt>未完成</dt><dd>{quality.meta.metrics.denominator - quality.meta.metrics.direct - quality.meta.metrics.supplemented}</dd></div>
                    </dl>
                    <p className="panel-note">直接成功 ÷ 已结束首次处理的录音；处理中 {quality.meta.metrics.processing} 条、已取消 {quality.meta.metrics.cancelled} 条不计入。</p>
                  </div>
                  <div className="dispatch-reasons">
                    <h3>失败原因分布 · 前 6 项</h3><p className="panel-note">未直接成功的首次原因，含补充后已下派。</p>
                    {quality.meta.metrics.by_code?.length ? <ul>{quality.meta.metrics.by_code.slice(0, 6).map(item => <li key={item.code}>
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
              onExport={(path, name, label) => exportCsv(path, name, label)}
              days={days}
              onUnauthorized={authError}
            />
            </>
          )}

          {page === 'settings' && (
            <>
              <div className="tabs settings-tabs">
                {['规则', '记录'].map((value) => (
                  <button key={value} className={settingsTab === value ? 'active' : ''} aria-pressed={settingsTab === value} onClick={() => setSettingsTab(value)}>{value === '规则' ? '规则设置' : '操作记录'}</button>
                ))}
              </div>
              {settingsTab === '记录' ? (
                <section className="panel">
                  <Section title="操作记录" subtitle="管理员操作与业务事件分开记录" />
                  <div className="toolbar">
                    <select aria-label="记录类别" value={auditCategory} onChange={(event) => setAuditCategory(event.target.value)}>
                      <option value="admin">管理操作</option>
                      <option value="business">业务事件</option>
                      <option value="all">全部</option>
                    </select>
                    <SearchBox value={auditQuery} onChange={setAuditQuery} placeholder="搜索动作、摘要或人员" />
                  </div>
                  <LogList logs={audit.items.map((item) => ({ ...item, summary: item.summary || item.action, action: item.category === 'admin' ? '管理操作' : '业务事件' }))} />
                  <div className="table-footer">
                    <span>共 {audit.total} 条 · 已加载 {audit.items.length} 条</span>
                    {audit.items.length < audit.total && <button className="text-button" disabled={audit.loading} onClick={audit.more}>{audit.loading ? '加载中…' : '加载更多'}</button>}
                  </div>
                </section>
              ) : (
                <div className="settings-grid">
                  {!settingsDraft && <section className="panel" aria-live="polite"><p>{settingsError || '正在读取管理设置…'}</p>{settingsError && <button className="button" onClick={() => setSettingsRetry(value => value + 1)}>重试读取设置</button>}</section>}
                  <div>
                    <section className="panel">
                      <Section title="任务权限启用规则" subtitle="通讯录成员默认开通，停用可收回登录" />
                      <fieldset disabled={!settingsDraft || saveBusy} style={{border:0,padding:0,margin:0,minWidth:0}}>
                      <label className="switch-row">
                        <span><strong>未授权人员需管理员启用任务权限</strong><small>开启后，未明确开通任务权限的成员不能登录、不能被指派，包括现有目录人员。关闭时按通讯录在职成员自动开通。</small></span>
                        <input role="switch" aria-label="未授权人员需管理员启用任务权限" type="checkbox" checked={settingsDraft?.require_approval || false} onChange={(event) => setSettingsDraft({ ...settingsDraft, require_approval: event.target.checked })} />
                      </label>
                      <label className="field">新成员默认角色
                        <select aria-label="新成员默认角色" value={settingsDraft?.new_member_role || 'employee'} onChange={(event) => setSettingsDraft({ ...settingsDraft, new_member_role: event.target.value })}>
                          <option value="employee">员工</option>
                          <option value="viewer">只读</option>
                        </select>
                      </label>
                      <label className="field">新成员默认下派范围
                        <select aria-label="新成员默认下派范围" value={settingsDraft?.new_member_dispatch_scope || 'assigned'} onChange={(event) => setSettingsDraft({ ...settingsDraft, new_member_dispatch_scope: event.target.value })}>
                          <option value="assigned">仅被下派</option>
                          <option value="none">不可下派</option>
                        </select>
                      </label>
                      <label className="field">备注
                        <input aria-label="设置备注" maxLength={500} value={settingsDraft?.note || ''} onChange={(event) => setSettingsDraft({ ...settingsDraft, note: event.target.value })} placeholder="可选" />
                      </label>
                      <div className="savebar">
                        <span>{!settingsDraft ? '设置尚未加载' : settings && !settingsDirty ? '所有设置已保存' : '有尚未保存的修改'}</span>
                        <button className="button" onClick={() => setSettingsDraft({ version: settings.version, require_approval: settings.require_approval, new_member_role: settings.new_member_role, new_member_dispatch_scope: settings.new_member_dispatch_scope, note: settings.note || '' })}>还原</button>
                        <button className="primary" disabled={saveBusy || !settingsDirty} onClick={saveSettings}>{saveBusy && <Loader2 size={16} className="spin" />}保存设置</button>
                      </div>
                      </fieldset>
                    </section>
                    <section className="panel">
                      <Section title="任务归档" subtitle="自动归档只影响生效后的记录" />
                      {!archiveDraft ? <div aria-live="polite">
                        <p className="muted">{archiveError || '正在读取归档设置…'}</p>
                        {archiveError && <button className="button" onClick={() => setArchiveRetry(value => value + 1)}><RefreshCw size={16} />重试读取归档设置</button>}
                      </div> : (
                        <fieldset disabled={archiveBusy} style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
                          <label className="switch-row">
                            <span><strong>自动归档已完成或已取消的任务</strong><small>关闭后仅可手动归档；开启后到期自动进入历史。不删除数据，也不追溯已有记录。</small></span>
                            <input role="switch" aria-label="自动归档已完成或已取消的任务" type="checkbox" checked={archiveDraft.enabled} onChange={(event) => setArchiveDraft({ ...archiveDraft, enabled: event.target.checked, days: archiveDraft.days || 90 })} />
                          </label>
                          <label className="field">自动归档天数
                            <input aria-label="自动归档天数" type="number" inputMode="numeric" min="30" max="365" step="1" value={archiveDraft.days} disabled={!archiveDraft.enabled} onChange={(event) => setArchiveDraft({ ...archiveDraft, days: event.target.value })} />
                            <small className="muted">范围 30–365 天，默认 90 天。当前为{archive?.auto_archive_days ? archive.auto_archive_days + ' 天' : '关闭'}；仅影响之后完成或取消的任务。</small>
                          </label>
                          {!archiveValid && <p className="notice amber" role="alert">自动归档天数需为 30–365 的整数。</p>}
                          <div className="savebar">
                            <span>{archiveDirty ? '有尚未保存的修改' : '归档设置已保存'}</span>
                            <button className="button" disabled={archiveBusy || !archiveDirty} onClick={() => archive && setArchiveDraft({ version: archive.version, enabled: archive.auto_archive_days !== null, days: archive.auto_archive_days ?? archive.default_days ?? 90 })}>还原</button>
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
                        ].map(([label, value]) => <div key={label}><span>{label}</span><b>{value}</b></div>)}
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

      {toast && <div className="toast" role="status"><CheckCircle2 size={18} />{toast}<button aria-label="关闭提示" onClick={() => setToast('')}><X size={16} /></button></div>}

      {modal?.kind === 'person' && (
        <PersonEditor
          person={people.find((item) => item.id === modal.id) || members.items.find((item) => item.id === modal.id)}
          members={members.items}
          busy={saveBusy}
          grantBusy={grantBusy}
          onClose={() => setModal(null)}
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
          onClose={() => setModal(null)}
          onConfirm={saveBulk}
        />
      )}
      {taskDetail && <TaskDetail task={taskDetail} onClose={() => setTaskDetail(null)} />}
      {caseDetail && (
        <Dialog drawer title="未直接成功案例" subtitle={caseDetail.id.slice(0, 8) + ' · ' + (caseDetail.date || '')} onClose={() => setCaseDetail(null)} footer={<button className="button" onClick={() => setCaseDetail(null)}>关闭详情</button>}>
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
            {(caseDetail.history || []).slice(0, 10).map((item, index) => (
              <li key={index}><strong>{({ instruction_updated: '发起人更新指令', person_selection: '人员选择', queued_at: '进入处理队列', process_started_at: '开始转写与理解', asr_finished_at: '转写完成' })[item.kind] || item.kind}</strong> · {clockLabel(item.at)}<small>{(item.actor && item.actor.name) || ''}</small></li>
            ))}
            {!(caseDetail.history || []).length && <li>没有更多处理记录</li>}
          </ol>
          <div className="notice"><Info size={18} />管理页只读查看；如需补充或重试，请在录音发起人的工作台中处理。</div>
        </Dialog>
      )}
      {modal?.kind === 'identity' && (
        <Dialog title="当前管理身份" onClose={() => setModal(null)}>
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

function BulkDialog({ modal, people, busy, onClose, onConfirm }) {
  const selected = people.filter((item) => modal.ids.includes(item.id));
  const open = selected.reduce((sum, item) => sum + item.open_tasks, 0);
  const [mode, setMode] = useState('keep');
  const [target, setTarget] = useState('');
  const candidates = people.filter((item) => item.assignable && !modal.ids.includes(item.id));
  return (
    <Dialog
      title={modal.action === 'enable' ? `启用 ${selected.length} 位成员的任务权限` : `停用 ${selected.length} 位成员的任务权限`}
      subtitle={modal.action === 'enable' ? '开通后可登录工作台并被指派任务' : '停用后不能登录，也不能被指派新任务；历史记录保留'}
      onClose={onClose}
      footer={<><button className="button" onClick={onClose}>取消</button><button className="primary" disabled={busy || (modal.action === 'disable' && open > 0 && mode === 'reassign' && !target)} onClick={() => onConfirm(mode, target)}>{busy && <Loader2 size={16} className="spin" />}确认{modal.action === 'enable' ? '启用' : '停用'}</button></>}
    >
      <div className="selection-names">{selected.map((item) => <span key={item.id}>{item.name}</span>)}</div>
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
              <select aria-label="批量任务处理方式" value={mode} onChange={(event) => setMode(event.target.value)}>
                <option value="keep">保留现有任务</option>
                <option value="reassign">交接给其他成员</option>
              </select>
            </label>
            {mode === 'reassign' && (
              <label className="field">接手成员
                <select aria-label="批量接手成员" value={target} onChange={(event) => setTarget(event.target.value)}>
                  <option value="">选择可下派成员</option>
                  {candidates.map((item) => <option key={item.id} value={item.id}>{item.name} · {item.department || '未分配部门'}</option>)}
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
