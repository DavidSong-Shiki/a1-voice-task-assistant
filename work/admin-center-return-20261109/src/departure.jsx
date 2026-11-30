/**
 * Render member departure, return, and custodian controls inside the member editor.
 * Uses admin member APIs and returns refreshed member snapshots to the owning editor.
 * After uncertain writes or version conflicts, require a state read before another mutation.
 */
import React, { useEffect, useRef, useState } from 'react';
import { api } from './api';
import { clockLabel, employmentError, labels } from './format';

// The editor owns the member snapshot so list filtering cannot dismiss a write result.
/** Manage versioned employment transitions and require rereading uncertain mutation results. */
export function Employment({ person, onMember, onClose, Dialog, Badge, SearchBox }) {
  const employment = person.employment || {};
  // Either snapshot can carry a blocked employment state while directory status catches up.
  const blocked = ['departed', 'return_pending'].includes(person.status) || ['departed', 'return_pending'].includes(employment.status);
  const [action, setAction] = useState('');
  const [preview, setPreview] = useState(null);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [needsRead, setNeedsRead] = useState(false);
  const [result, setResult] = useState('');
  const [query, setQuery] = useState('');
  const [candidates, setCandidates] = useState([]);
  const [candidateError, setCandidateError] = useState('');
  const [searchBusy, setSearchBusy] = useState(false);
  const [target, setTarget] = useState('');
  const [createdOpen, setCreatedOpen] = useState(0);
  useEffect(/** Read outgoing open-task counts only when a departed member needs a custodian. */ () => {
    let current = true;
    setCreatedOpen(0);
    if (blocked && employment.pending_cases > 0 && !employment.custodian) {
      api.departurePreview(person.id).then(/** Apply the successful response only while this effect remains current. */ value => { if (current) setCreatedOpen(value.counts.created_open); }).catch(/** Report the request failure only while this effect remains current. */ problem => { if (current) setError(employmentError(problem)); });
    }
    return /** Invalidate pending responses when this effect is cleaned up. */ () => { current = false; };
  }, [person.id, blocked, employment.version, employment.pending_cases, employment.custodian]);
  const lock = useRef(false);

  useEffect(/** Debounce custodian search and invalidate responses when the search changes. */ () => {
    if (action !== 'custodian') return;
    let current = true;
    setSearchBusy(true); setCandidateError(''); setCandidates([]); setTarget('');
    const timer = setTimeout(/** Read every member page and retain eligible, employed custodian candidates. */ async () => {
      try {
        const rows = [];
        let page = 1;
        let value;
        do {
          value = await api.members({ query, status: 'all', page, page_size: 100 });
          rows.push(...value.items); page++;
        } while (value.items.length && rows.length < value.total);
        if (current) setCandidates(rows.filter(/** Check that the member is an eligible handover target. */ item => item.id !== person.id && item.assignable && !['departed', 'return_pending'].includes(item.status) && !['departed', 'return_pending'].includes(item.employment?.status)));
      } catch (problem) { if (current) setCandidateError(employmentError(problem)); }
      finally { if (current) setSearchBusy(false); }
    }, 250);
    return /** Invalidate pending responses when this effect is cleaned up. */ () => { current = false; clearTimeout(timer); };
  }, [action, query, person.id]);

  /** Find a fresh member snapshot across pages before allowing further mutations. */
  const read = async () => {
    if (lock.current) return;
    lock.current = true; setBusy(true);
    try {
      let value, found, loaded = 0, page = 1;
      do {
        value = await api.members({ status: 'all', page, page_size: 100 });
        found = value.items.find(/** Find the current member in this page of fresh server data. */ item => item.id === person.id);
        loaded += value.items.length; page++;
      } while (!found && value.items.length && loaded < value.total);
      if (!found) throw Object.assign(new Error('成员已不存在，请刷新成员列表。'), { code: 'MEMBER_NOT_FOUND', status: 404 });
      onMember(found); setNeedsRead(false); setError(''); setAction(''); setPreview(null);
    } catch (problem) { setError(employmentError(problem)); }
    finally { lock.current = false; setBusy(false); }
  };
  /** Open an employment action, fetching a versioned preview before departure confirmation. */
  const start = async (next) => {
    if (lock.current || needsRead) return;
    setError(''); setResult(''); setReason(''); setTarget('');
    if (next !== 'departure') { setAction(next); return; }
    lock.current = true; setBusy(true);
    try { setPreview(await api.departurePreview(person.id)); setAction(next); }
    catch (problem) { setError(employmentError(problem)); }
    finally { lock.current = false; setBusy(false); }
  };
  /** Submit the selected employment transition with a version and unique request key. */
  const write = async () => {
    if (lock.current || needsRead) return;
    lock.current = true; setBusy(true); setError('');
    // Departure must confirm the preview version; other transitions use the displayed employment version.
    const body = { version: action === 'departure' ? preview.employment.version : employment.version, idempotency_key: 'admin-employment-' + crypto.randomUUID() };
    try {
      const value = action === 'departure' ? await api.departMember(person.id, { ...body, ...(reason.trim() ? { reason: reason.trim() } : {}) })
        : action === 'revoke' ? await api.revokeDeparture(person.id, body)
          : action === 'return' ? await api.confirmReturn(person.id, body)
            : await api.setCustodian(person.id, { ...body, custodian_id: target });
      onMember(value.member);
      setResult(action === 'departure' ? `已确认离职：归档 ${value.result.archived} 件，待处理 ${value.result.cases} 件，需要接管 ${value.result.custody_required} 件。`
        : action === 'revoke' ? `已撤销离职：撤销 ${value.result.cases_revoked} 件待处理事项，已有归档保留。`
          : action === 'return' ? '已确认返岗。' : '接管人已指定。');
      setAction(''); setPreview(null);
    } catch (problem) {
      setError(employmentError(problem));
      // A lost response, server error, or conflict cannot prove whether the mutation took effect.
      if (!problem.status || problem.status >= 500 || problem.status === 409) setNeedsRead(true);
    } finally { lock.current = false; setBusy(false); }
  };
  /** Dismiss the employment action only when no request holds the lock. */
  const close = () => { if (!lock.current) { setAction(''); setPreview(null); } };
  const status = person.status === 'absent' ? '不在通讯录' : blocked ? labels.status(person.status === 'return_pending' || employment.status === 'return_pending' ? 'return_pending' : 'departed') : '在职';
  return <section className="employment" aria-label="任职状态">
    <h3>任职状态</h3>
    <div className="review-box">
      <p><span>当前状态</span><Badge>{status}</Badge></p>
      <p><span>通讯录缺席</span><b>{employment.absent_days == null ? '—' : employment.absent_days + ' 天'}</b></p>
      <p><span>离职确认人 / 时间</span><b>{employment.confirmed_by_name || '—'} / {clockLabel(employment.confirmed_at)}</b></p>
      <p><span>待处理任务</span><b>{employment.pending_cases ?? 0} 件</b></p>
      <p><span>接管人</span><b>{employment.custodian?.name || '尚未指定'}</b></p>
    </div>
    {employment.departure_suggested && <p className="notice amber">通讯录缺席已满 7 天，建议确认是否离职；系统不会自动判定。</p>}
    {blocked && <p className="notice">已离职，需先撤销离职或确认返岗</p>}
    <div className="employment-actions">
      {!person.is_owner && person.role !== 'admin' && ['absent', 'active'].includes(person.status) && !blocked && <button className="danger-button" disabled={busy || needsRead} onClick={/** Open the selected employment transition for confirmation. */ () => start('departure')}>{busy ? '正在读取…' : '确认离职'}</button>}
      {blocked && <button className="button" disabled={busy || needsRead} onClick={/** Open the selected employment transition for confirmation. */ () => start('revoke')}>撤销离职</button>}
      {blocked && employment.pending_cases > 0 && createdOpen > 0 && !employment.custodian && <button className="button" disabled={busy || needsRead} onClick={/** Open the selected employment transition for confirmation. */ () => start('custodian')}>指定接管人</button>}
      {(person.status === 'return_pending' || employment.status === 'return_pending') && <><button className="primary" disabled={busy || needsRead} onClick={/** Open the selected employment transition for confirmation. */ () => start('return')}>确认返岗</button><button className="button" disabled={busy} onClick={onClose}>保持离职</button></>}
      {needsRead && <button className="button" disabled={busy} onClick={read}>重新读取状态</button>}
    </div>
    {result && <p className="notice model-success" role="status">{result}</p>}
    {!action && error && <p className="notice error" role="alert">{error}</p>}
    {action && <Dialog title={{ departure: '确认离职预览', revoke: '撤销离职', return: '确认返岗', custodian: '指定接管人' }[action]} subtitle={person.name} onClose={close} footer={<>
      <button className="button" disabled={busy} onClick={close}>取消</button>
      {needsRead ? <button className="button" disabled={busy} onClick={read}>重新读取状态</button> : <button className={action === 'departure' ? 'danger-button' : 'primary'} disabled={busy || (action === 'custodian' && (!target || searchBusy))} onClick={write}>{busy ? '正在提交…' : { departure: '确认离职并处理', revoke: '确认撤销离职', return: '确认恢复在职', custodian: '确认指定接管人' }[action]}</button>}
    </>}>
      {action === 'departure' && <>
        <div className="departure-counts">
          <p>接收的已完成 <b>{preview.counts.assigned_closed}</b> 件将自动归档</p>
          <p>接收的未完成 <b>{preview.counts.assigned_open}</b> 件将通知下派人</p>
          <p>他发出的已完成 <b>{preview.counts.created_closed}</b> 件归档</p>
          <p>他发出的未完成 <b>{preview.counts.created_open}</b> 件需要指定接管人</p>
        </div>
        <p className="notice amber">确认后，该成员将不能登录或接收新任务。闭环统计包含已完成与已取消；接收的闭环任务将为本人与下派人双方归档。</p>
        <label className="field">离职理由（可选，最多 200 字）<input name="departure-reason" autoComplete="off" maxLength={200} value={reason} disabled={busy || needsRead} onChange={/** Update the optional departure explanation. */ event => setReason(event.target.value)} /></label>
      </>}
      {action === 'revoke' && <p className="body-copy">确认撤销 {person.name} 的离职状态？待处理事项将撤销，已做的归档不会自动恢复。</p>}
      {action === 'return' && <p className="body-copy">确认 {person.name} 已返岗？确认后恢复在职状态，任务权限仍按成员设置执行。</p>}
      {action === 'custodian' && <>
        <p className="body-copy">接管人负责其发出任务的验收与决策，任务继续执行，创建人保持不变。</p>
        <SearchBox value={query} onChange={setQuery} placeholder="搜索接管人姓名或部门" />
        <label className="field">接管人<select aria-label="接管人" value={target} disabled={busy || searchBusy || needsRead} onChange={/** Select the member who will receive handover or custodial responsibility. */ event => setTarget(event.target.value)}><option value="">选择可下派成员</option>{candidates.map(/** Render one labeled selector option. */ item => <option key={item.id} value={item.id}>{item.name} · {item.department || '未分配部门'}</option>)}</select></label>
        <p className="muted" role="status">{searchBusy ? '正在搜索…' : candidateError || (!candidates.length ? '没有符合条件的可下派成员。' : `找到 ${candidates.length} 位可下派成员`)}</p>
      </>}
      {error && <p className="notice error" role="alert">{error}</p>}
    </Dialog>}
  </section>;
}

/** Count suggested departures across all absent-member pages and show read failures. */
export function EmploymentSummary({ absent = 0 }) {
  const [suggested, setSuggested] = useState(null);
  const [failed, setFailed] = useState(false);
  useEffect(/** Recount suggested departures and invalidate pending updates when the summary changes. */ () => {
    let current = true;
    setFailed(false);
    (/** Read all absent-member pages and total server-suggested departures. */ async () => {
      try {
        let count = 0, loaded = 0, page = 1, value;
        do {
          value = await api.members({ status: 'absent', page, page_size: 100 });
          count += value.items.filter(/** Keep members whose directory absence warrants departure review. */ item => item.employment?.departure_suggested).length;
          loaded += value.items.length; page++;
        } while (value.items.length && loaded < value.total);
        if (current) setSuggested(count);
      } catch { if (current) { setSuggested(null); setFailed(true); } }
    })();
    return /** Invalidate pending responses when this effect is cleaned up. */ () => { current = false; };
  }, [absent]);
  return <p className="employment-summary">不在通讯录 {absent} 人 · 建议确认离职 {suggested ?? '—'} 人{failed && '（统计暂不可读，请刷新）'}</p>;
}
