/**
 * Render the admin feedback list, detail drawer, attachment previews, and status updates.
 * App supplies shared dialogs, badges, count updates, and authentication error handling.
 * Ignore obsolete list responses and refresh conflicting details before another status update.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Download, FileText, Image, Loader2, Search, Video } from 'lucide-react';
import { api, download } from './api';
import { bytes, clockLabel } from './format';
import './feedback.css';

/** Return the feedback handling label for the supplied status. */
const statusLabel = status => status === 'resolved' ? '已处理' : '待处理';
/** Return the feedback submitter role label, grouping task leaders together. */
const roleLabel = role => ['owner', 'leader', 'delegate'].includes(role) ? '负责人' : role === 'admin' ? '管理员' : '成员';
/** Build an attachment URL with encoded feedback and file identifiers. */
const fileUrl = (id, file) => `/api/v1/admin/feedback/${encodeURIComponent(id)}/files/${encodeURIComponent(file.id)}`;

/** Show feedback and attachments, with versioned status changes and conflict recovery. */
function FeedbackDetail({ id, Dialog, Badge, onClose, onChanged, onAuthError }) {
  const [detail, setDetail] = useState(null);
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [preview, setPreview] = useState(null);
  const [failedFiles, setFailedFiles] = useState({});
  const mounted = useRef(true);
  const saving = useRef(false);
  /** Load feedback detail and note only while mounted and not aborted. */
  const load = useCallback(async (signal) => {
    setLoading(true);
    setError('');
    try {
      const value = await api.feedbackDetail(id, signal);
      if (mounted.current && !signal?.aborted) { setDetail(value); setNote(value.admin_note || ''); return true; }
    } catch (problem) {
      if (mounted.current && !signal?.aborted) { onAuthError(problem); setError(problem.message || '读取反馈失败，请重试。'); }
    } finally {
      if (mounted.current && !signal?.aborted) setLoading(false);
    }
  }, [id, onAuthError]);
  useEffect(/** Load detail with an abort signal and cancel all drawer updates on unmount. */ () => {
    mounted.current = true;
    const controller = new AbortController();
    load(controller.signal);
    return /** Invalidate pending responses when this effect is cleaned up. */ () => { mounted.current = false; controller.abort(); };
  }, [load]);
  /** Toggle feedback status once and reload authoritative detail on a version conflict. */
  const save = async () => {
    // A ref closes the duplicate-click window before React renders the busy state.
    if (saving.current || !detail || loading) return;
    saving.current = true; setBusy(true); setError(''); setNotice('');
    try {
      const value = await api.feedbackStatus(id, { version: detail.version, status: detail.status === 'open' ? 'resolved' : 'open', note });
      if (!mounted.current) return;
      setDetail(value); setNote(value.admin_note || '');
      setNotice(value.status === 'resolved' ? '已标记为已处理' : '已重新打开');
      onChanged();
    } catch (problem) {
      if (!mounted.current) return;
      // Reread the other administrator's changes rather than overwriting them with a stale note.
      if (problem.code === 'VERSION_CONFLICT') {
        const refreshed = await load();
        if (mounted.current && refreshed) { setNotice('内容已被他人更新，已刷新'); onChanged(); }
      } else { onAuthError(problem); setError(problem.message || '保存失败，请重试。'); }
    } finally {
      saving.current = false;
      if (mounted.current) setBusy(false);
    }
  };
  /** Download one feedback attachment and show errors only while the drawer is mounted. */
  const downloadFile = async file => {
    try { await download(fileUrl(id, file), file.filename); }
    catch (problem) { if (mounted.current) setError(problem.message || '下载失败，请重试。'); }
  };
  const photos = detail?.files.filter(/** Keep photo attachments for the image gallery. */ file => file.kind === 'photo') || [];
  return <>
    <Dialog title="反馈详情" drawer onClose={busy ? /** Keep the dialog open while a save is in progress. */ () => {} : onClose}
      subtitle={detail ? `${detail.submitted_by.name} · ${roleLabel(detail.submitted_by.role)} · ${clockLabel(detail.submitted_at)}` : '读取提交信息'}
      footer={detail && <button className="primary" disabled={busy || loading || note.length > 500} onClick={save}>{busy && <Loader2 size={16} className="spin" />}{busy ? '保存中…' : detail.status === 'open' ? '标记已处理' : '重新打开'}</button>}>
      <div className="feedback-detail" aria-busy={loading}>
        {loading && <p role="status"><Loader2 size={18} className="spin" /> 正在读取反馈…</p>}
        {error && <div className="notice error" role="alert">{error}{!detail && <button className="button" onClick={/** Retry loading the feedback detail. */ () => load()}>重试</button>}</div>}
        {notice && <div className="notice" role="status">{notice}</div>}
        {detail && <>
          <div className={'feedback-detail-status feedback-status-' + detail.status}><Badge>{statusLabel(detail.status)}</Badge><time dateTime={detail.submitted_at}>{clockLabel(detail.submitted_at)}</time></div>
          <h3>反馈内容</h3><p className="feedback-text">{detail.text || '仅提交了附件'}</p>
          <details className="feedback-context"><summary>页面与设备</summary><dl><dt>页面</dt><dd>{detail.context?.page || '未提供'}</dd><dt>设备</dt><dd>{detail.context?.user_agent || '未提供'}</dd><dt>应用版本</dt><dd>{detail.context?.app_version || '未提供'}</dd></dl></details>
          {!!detail.files.length && <section className="feedback-attachments" aria-label="反馈附件"><h3>附件 <small>{detail.files.length}</small></h3>
            {!!photos.length && <div className="feedback-photos">{photos.map(/** Render one photo attachment from the current data. */ file => <button key={file.id} onClick={/** Open or close the attachment image preview. */ () => setPreview(file)} aria-label={`查看大图：${file.filename}`}>
              {failedFiles[file.id] ? <span>图片加载失败，点击查看或下载</span> : <img src={fileUrl(id, file)} width="280" height="140" alt={file.filename} onError={/** Mark this attachment as unavailable so the download fallback is shown. */ () => setFailedFiles(/** Record this attachment failure while preserving other file failures. */ prev => ({ ...prev, [file.id]: true }))} />}
              <span>{file.filename}</span>
            </button>)}</div>}
            {detail.files.filter(/** Keep video attachments for embedded playback. */ file => file.kind === 'video').map(/** Render one attachment from the current data. */ file => <div className="feedback-video" key={file.id}>
              <video controls preload="metadata" playsInline src={fileUrl(id, file)} aria-label={file.filename} onError={/** Mark this attachment as unavailable so the download fallback is shown. */ () => setFailedFiles(/** Record this attachment failure while preserving other file failures. */ prev => ({ ...prev, [file.id]: true }))} />
              <div className="feedback-file"><Video size={18} aria-hidden="true" /><span>{file.filename}<small>{bytes(file.byte_size)}</small></span><button className="text-button" onClick={/** Download the selected feedback attachment. */ () => downloadFile(file)}>{failedFiles[file.id] ? '无法播放，点击下载' : '下载视频'}</button></div>
            </div>)}
            {detail.files.filter(/** Keep document attachments for the download list. */ file => file.kind === 'document').map(/** Render one attachment from the current data. */ file => <div className="feedback-file" key={file.id}><FileText size={20} aria-hidden="true" /><span>{file.filename}<small>{bytes(file.byte_size)}</small></span><button className="button small" onClick={/** Download the selected feedback attachment. */ () => downloadFile(file)} aria-label={`下载 ${file.filename}`}><Download size={16} aria-hidden="true" />下载</button></div>)}
          </section>}
          <section className="feedback-handling"><label className="field">处理备注<textarea name="feedback-note" rows="3" maxLength={500} value={note} onChange={/** Update note. */ event => setNote(event.target.value)} disabled={busy || loading} placeholder="记录处理结果或补充说明…" /><small>{note.length} / 500</small></label>
            {detail.handled_by && <p>{detail.handled_by.name} · {clockLabel(detail.handled_at)}</p>}
          </section>
        </>}
      </div>
    </Dialog>
    {preview && <Dialog title={preview.filename} onClose={/** Open or close the attachment image preview. */ () => setPreview(null)} footer={<button className="button" onClick={/** Download the selected feedback attachment. */ () => downloadFile(preview)}><Download size={16} aria-hidden="true" />下载图片</button>}><div className="feedback-image-preview"><img src={fileUrl(id, preview)} width="960" height="600" alt={preview.filename} /></div></Dialog>}
  </>;
}

/** Load searchable feedback with cursor pagination and ignore obsolete request generations. */
export default function Feedback({ Badge, Empty, Dialog, openCount, onCount, onAuthError }) {
  const [status, setStatus] = useState('open');
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [items, setItems] = useState([]);
  const [cursor, setCursor] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const [selected, setSelected] = useState(null);
  const [moreBusy, setMoreBusy] = useState(false);
  const generation = useRef(0);
  const moreLock = useRef(false);
  useEffect(/** Debounce trimmed search text and cancel the previous timer. */ () => { const timer = setTimeout(/** Apply trimmed feedback search text after the debounce interval. */ () => setQuery(search.trim()), 300); return /** Cancel the pending feedback search timer. */ () => clearTimeout(timer); }, [search]);
  useEffect(/** Reset the feedback page and invalidate pending pagination when filters change. */ () => {
    const controller = new AbortController();
    // Changing filters invalidates pagination responses even if their fetch cannot be aborted.
    generation.current++;
    moreLock.current = false; setMoreBusy(false);
    setLoading(true); setError(''); setItems([]); setCursor(null);
    api.feedbackList({ status, q: query }, controller.signal).then(/** Apply the successful response only while the request is not aborted. */ value => {
      if (controller.signal.aborted) return;
      setItems(value.items); setCursor(value.next_cursor); onCount(value.open_count);
    }).catch(/** Report the request failure unless the request was aborted. */ problem => {
      if (!controller.signal.aborted) { onAuthError(problem); setError(problem.message || '读取反馈失败，请重试。'); }
    }).finally(/** Release the request loading state only for the current view. */ () => { if (!controller.signal.aborted) setLoading(false); });
    return /** Abort outstanding requests and release this effect's resources. */ () => { controller.abort(); generation.current++; };
  }, [status, query, retry, onAuthError, onCount]);
  /** Append the next feedback page once, suppressing duplicates and stale responses. */
  const more = async () => {
    if (moreLock.current || !cursor) return;
    moreLock.current = true; setMoreBusy(true); setError('');
    const current = generation.current;
    try {
      const value = await api.feedbackList({ status, q: query, cursor });
      // A response for the old cursor must not append rows to a newly filtered list.
      if (current !== generation.current) return;
      setItems(/** Append incoming feedback while retaining only identifiers not already loaded. */ prev => [...prev, ...value.items.filter(/** Keep incoming feedback rows not already present in the loaded list. */ item => !prev.some(/** Check whether this feedback identifier is already loaded. */ old => old.id === item.id))]);
      setCursor(value.next_cursor); onCount(value.open_count);
    } catch (problem) {
      if (current === generation.current) { onAuthError(problem); setError(problem.message || '加载更多失败，请重试。'); }
    } finally { if (current === generation.current) { moreLock.current = false; setMoreBusy(false); } }
  };
  return <section className="panel feedback-panel" aria-label="问题反馈列表">
    <div className="tabs" aria-label="反馈状态">{[['open', `待处理${openCount === null ? '' : ` (${openCount})`}`], ['resolved', '已处理'], ['all', '全部']].map(/** Render one feedback status filter tab. */ ([value, label]) => <button key={value} aria-pressed={status === value} className={status === value ? 'active' : ''} onClick={/** Select the feedback handling status filter. */ () => setStatus(value)}>{label}</button>)}</div>
    <div className="toolbar"><label className="search"><Search size={17} aria-hidden="true" /><input name="feedback-search" aria-label="搜索反馈文字与提交人" placeholder="搜索文字与提交人…" value={search} onChange={/** Update feedback search text before debouncing. */ event => setSearch(event.target.value)} autoComplete="off" /></label></div>
    {error && <div className="notice error" role="alert">{error}<button className="button" onClick={/** Retry pagination when rows exist, otherwise reload the first page. */ () => items.length ? more() : setRetry(/** Increment the retry trigger to request a new load. */ prev => prev + 1)}>重试</button></div>}
    {loading ? <p className="feedback-loading" role="status"><Loader2 size={18} className="spin" /> 正在读取反馈…</p> : !items.length && !error ? <Empty title={status === 'open' && !query ? '没有待处理的反馈' : '没有符合条件的反馈'} text={query ? '试试其他关键词，或清除搜索。' : '员工提交的问题和建议会显示在这里。'} /> : !!items.length && <table className="feedback-table"><thead><tr><th>提交时间</th><th>提交人</th><th>反馈内容</th><th>附件</th><th>状态</th></tr></thead><tbody>{items.map(/** Render one feedback row with submitter, preview, attachment counts, and status. */ item => <tr key={item.id}>
      <td><time dateTime={item.submitted_at}>{clockLabel(item.submitted_at)}</time></td>
      <td><strong>{item.submitted_by.name}</strong><small>{roleLabel(item.submitted_by.role)}</small></td>
      <td><button className="feedback-open" onClick={/** Open the selected feedback detail. */ () => setSelected(item.id)} aria-label={`查看反馈：${item.submitted_by.name}，${item.text_preview || '仅附件'}`}>{item.text_preview || '仅提交了附件'}</button></td>
      <td><div className="feedback-counts">{[[Image, 'photo', '图片'], [Video, 'video', '视频'], [FileText, 'document', '文件']].map(/** Render an attachment kind count only when it is nonzero. */ ([Icon, kind, label]) => item.file_counts[kind] > 0 && <span key={kind} aria-label={`${item.file_counts[kind]} 个${label}`} title={label}><Icon size={15} aria-hidden="true" />{item.file_counts[kind]}</span>)}{!Object.values(item.file_counts).some(Boolean) && <span>—</span>}</div></td>
      <td className={'feedback-status-' + item.status}><Badge>{statusLabel(item.status)}</Badge></td>
    </tr>)}</tbody></table>}
    {!loading && !!items.length && <div className="table-footer"><span>已显示 {items.length} 条反馈</span>{cursor ? <button className="button small" disabled={moreBusy} onClick={more}>{moreBusy ? '加载中…' : '加载更多'}</button> : <span>已显示全部</span>}</div>}
    {selected && <FeedbackDetail key={selected} id={selected} Dialog={Dialog} Badge={Badge} onClose={/** Close the selected feedback detail. */ () => setSelected(null)} onChanged={/** Reload the feedback list after a detail update. */ () => setRetry(/** Increment the retry trigger to request a new load. */ prev => prev + 1)} onAuthError={onAuthError} />}
  </section>;
}
