/**
 * Render recording dispatch diagnostics and server storage management in the admin center.
 * App supplies paginated data and the export, case-detail, and cleanup callbacks.
 * Only server-marked eligible files may be selected for cleanup; notification failures are separate from task creation.
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  AudioLines, CheckCircle2, ChevronRight, FileText, HardDrive, Image, Info, Loader2,
  Trash2, TriangleAlert,
} from 'lucide-react';
import { bytes as formatBytes, dayLabel, tone } from './format';

const REASON_FALLBACK = [
  { key: 'time', label: '截止时间未明确' },
  { key: 'person', label: '接收人存在歧义' },
  { key: 'scope', label: '下派权限不足' },
  { key: 'audio', label: '音频无法转写' },
  { key: 'timeout', label: '任务创建超时/结果待核对' },
  { key: 'model', label: '模型或预算不可用' },
  { key: 'unknown', label: '其他原因' },
];
const OUTCOMES = [
  ['all', '全部结果'], ['supplemented', '人工补全后已下派'], ['pending', '待补全'],
  ['failed', '处理失败'], ['blocked', '处理受阻'], ['unknown', '结果待核对'], ['cancelled', '已取消'],
];
const CATEGORIES = [['all', '全部类型'], ['photo', '照片'], ['document', '文件'], ['audio', '录音音频'], ['temp', '临时文件']];
const CATEGORY_LABEL = { photo: '照片', document: '文件', audio: '录音音频', temp: '临时文件' };

/** Render a responsive SVG trend with accessible daily values and finite data points. */
function Trend({ data, value, max, format, unit = '' }) {
  const ref = useRef(null);
  const [width, setWidth] = useState(660);
  useEffect(/** Observe chart width and disconnect the observer on unmount. */ () => {
    const observer = new ResizeObserver(/** Update the chart width with a 240-pixel minimum for readable axes. */ ([entry]) => setWidth(Math.max(240, entry.contentRect.width)));
    observer.observe(ref.current);
    return /** Disconnect the chart resize observer on unmount. */ () => observer.disconnect();
  }, []);
  const values = data.map(value).filter(/** Keep finite chart samples so invalid values cannot corrupt the plot. */ (item) => item !== null && item !== undefined && Number.isFinite(item));
  // Leave headroom above auto-scaled data; rate charts supply an explicit 100 percent ceiling.
  const top = max || Math.max(...values, 1) * 1.15;
  // Reserve the axis gutters within the SVG width; the vertical plot spans 140 units.
  const plot = width - 64;
  /** Place a sample on the horizontal scale, centering a single sample. */
  const x = (index) => 40 + (data.length <= 1 ? plot / 2 : index / (data.length - 1) * plot);
  /** Map a value to the SVG plot height beneath the chart top. */
  const y = (number) => 170 - (number / top) * 140;
  const points = data.map(/** Pair each sample index with the chart accessor value. */ (item, index) => ({ index, number: value(item) })).filter(/** Keep finite chart samples so invalid values cannot corrupt the plot. */ (item) => Number.isFinite(item.number));
  return (
    <div ref={ref}>
      <svg className="ops-chart" viewBox={`0 0 ${width} 208`} role="img" aria-label={data.map(/** Describe the daily chart value for its accessibility label. */ (item) => `${item.date} ${value(item) === null ? '无数据' : format(value(item)) + unit}`).join('；')}>
        {[0, 0.5, 1].map(/** Render a horizontal grid line and its numeric axis tick. */ (ratio) => (
          <g key={ratio}>
            <line x1="40" x2={width - 24} y1={y(top * ratio)} y2={y(top * ratio)} stroke="currentColor" opacity=".14" />
            <text x="2" y={y(top * ratio) + 4}>{format(top * ratio)}</text>
          </g>
        ))}
        {points.length > 1 && (
          <polyline points={points.map(/** Encode a finite sample as an SVG polyline coordinate. */ (item) => `${x(item.index)},${y(item.number)}`).join(' ')} fill="none" stroke="var(--blue)" strokeWidth="3" strokeLinejoin="round" />
        )}
        {points.map(/** Render a finite sample marker and its date label. */ (item) => (
          <g key={item.index}>
            <circle cx={x(item.index)} cy={y(item.number)} r="4" fill="var(--blue)" />
            <text x={x(item.index)} y="198" textAnchor="middle">
              {item.index === 0 || item.index === data.length - 1 || item.index % Math.ceil((data.length - 1) / (width < 500 ? 2 : 6)) === 0
                ? data[item.index].date.slice(5) : ''}
            </text>
          </g>
        ))}
      </svg>
      <details className="trend-values">
        <summary>查看每日数据</summary>
        <div className="daily-values">
          {data.map(/** Render the daily value and optional processing count beneath the chart. */ (item) => (
            <div key={item.date}>
              <span>{item.date}</span>
              <b>{value(item) === null ? '无数据' : format(value(item)) + unit}</b>
              {item.total !== undefined && <small>{item.total} 条处理</small>}
            </div>
          ))}
        </div>
      </details>
    </div>
  );
}

/** Render a diagnostics metric with its explanatory note and icon. */
function Metric({ label, value, note, Icon }) {
  return (
    <div className="stat">
      <div className="stat-top">{label}<Icon size={18} /></div>
      <strong>{value}</strong>
      <div className="stat-note">{note}</div>
    </div>
  );
}

/** Switch between dispatch diagnostics and storage selection, export, and cleanup controls. */
export default function Operations({ quality, storage, Dialog, onOpenCase, onCleanup, busy, onExport, days }) {
  const [tab, setTab] = useState('quality');
  const [picked, setPicked] = useState([]);
  const [confirm, setConfirm] = useState(false);

  const metrics = quality.meta?.metrics;
  const trend = quality.meta?.trend || [];
  const reasons = quality.meta?.reasons || REASON_FALLBACK;
  const notifications = quality.meta?.notifications || [];
  const filters = quality.filters;

  const totals = storage.meta?.totals || { all: 0, photo: 0, document: 0, audio: 0, temp: 0 };
  const counts = storage.meta?.counts || { all: 0, photo: 0, document: 0, audio: 0, temp: 0 };
  const storageTrend = storage.meta?.trend || [];
  const cleanup = storage.meta?.cleanup || { count: 0, bytes: 0 };
  const disk = storage.meta?.disk;
  const category = storage.filters.category || 'all';
  const eligibleOnly = !!storage.filters.eligible;
  const visibleItems = storage.items;
  const selectedItems = visibleItems.filter(/** Keep visible files included in the cleanup selection. */ (item) => picked.includes(item.id));

  const rate = metrics?.rate;

  /** Merge a patch into the current diagnostic filters. */
  const changeFilter = (patch) => quality.setFilters(/** Merge the filter patch into the latest filter state. */ (previousFilters) => ({ ...previousFilters, ...patch }));
  /** Update storage filters and clear selections from the previous result set. */
  const changeStorage = (patch) => {
    storage.setFilters(/** Merge the filter patch into the latest filter state. */ (previousFilters) => ({ ...previousFilters, ...patch }));
    setPicked([]);
  };

  /** Toggle a cleanup selection only when the server marks the file eligible. */
  const toggle = (item) => {
    // Eligibility comes from the server; protected business originals cannot enter this selection.
    if (!item.eligible) return;
    setPicked(/** Add or remove this file identifier from the previous cleanup selection. */ (previousPicked) => previousPicked.includes(item.id)
      ? previousPicked.filter(/** Remove the deselected identifier. */ (id) => id !== item.id)
      : [...previousPicked, item.id]);
  };

  /** Submit visible selected files and request orphan handling when an orphan identifier is present. */
  const doCleanup = async () => {
    const ids = selectedItems.map(/** Extract the item.id field for the derived list. */ (item) => item.id);
    // Orphan identifiers require the cleanup request to opt into unlinked-file handling.
    const ok = await onCleanup(ids, ids.some(/** Check whether cleanup includes an orphan-file identifier. */ (id) => id.startsWith('orphan:')));
    if (ok) setPicked([]);
    setConfirm(false);
  };

  return (
    <div className="ops-extension">
      <div className="tabs ops-tabs">
        {[['quality', '录音下派质量', AudioLines], ['storage', '存储与缓存', HardDrive]].map(/** Render the diagnostics or storage tab selector. */ ([value, label, Icon]) => (
          <button key={value} aria-pressed={tab === value} className={tab === value ? 'active' : ''}
            onClick={/** Switch diagnostic tabs and clear storage selections. */ () => { setTab(value); setPicked([]); }}>
            <Icon size={18} /> {label}
          </button>
        ))}
      </div>
      <div className="ops-heading">
        <div>
          <h2>{tab === 'quality' ? '录音下派质量' : '存储与缓存'}</h2>
          <p>{tab === 'quality' ? '从录音提交到首次下派，找到人工介入的原因。' : '照片、附件与原始录音占用；临时文件与业务原件分开管理。'}</p>
        </div>
        <span className="muted">近 {days} 天 · 真实记录</span>
      </div>

      {tab === 'quality' ? (
        <>
          <div className="stat-grid">
            <Metric label="直接下派成功率" value={rate === null || rate === undefined ? '—' : rate.toFixed(1) + '%'}
              note={`有效提交 ${metrics?.denominator || 0} 条 · 按录音提交日期`} Icon={CheckCircle2} />
            <Metric label="直接下派成功" value={(metrics?.direct || 0) + ' 条'} note={`已结束首次处理 ${metrics?.denominator || 0} 条`} Icon={AudioLines} />
            <Metric label="未直接成功" value={(metrics?.not_direct || 0) + ' 条'} note="含待补全、失败、受阻与待核对" Icon={TriangleAlert} />
            <Metric label="补全后已下派" value={(metrics?.supplemented || 0) + ' 条'} note="不回填首次成功率" Icon={CheckCircle2} />
          </div>
          <section className="panel">
            <div className="section-head">
              <div><h2>首次直接下派成功率趋势</h2><p>无需修改正文、选人或补时间，首次自动创建任务即计成功。</p></div>
            </div>
            <Trend data={trend} value={/** Read the daily direct-dispatch success rate. */ (item) => item.rate} max={100} format={/** Format the chart value as a rounded percentage. */ (value) => Math.round(value) + '%'} />
            <div className="panel-note">
              成功率 = 首次直接下派成功 ÷ 已结束首次处理的有效提交。处理中 {metrics?.processing || 0} 条、取消 {metrics?.cancelled || 0} 条不计入分母；
              通知失败 {metrics?.notification_failed || 0} 条单独统计；多任务录音 {metrics?.multi_task || 0} 条。当前任务引擎按事务创建，不产生业务部分成功。
            </div>
          </section>
          <section className="panel">
            <h2>机器人通知异常 · {notifications.length} 条</h2>
            <p className="body-copy">以下录音已结束处理，但外部通知未确认成功；通知失败不会降低直接下派成功率。</p>
            {notifications.map(/** Render a notification anomaly independently of task creation success. */ (item) => (
              <div className="ops-case" key={item.id}>
                <AudioLines size={20} />
                <span><strong>{item.id.slice(0, 8)} · {item.outcome_label}</strong><small>{item.person || '发起人'} · {item.date}</small></span>
                <span className="case-result">{item.state === 'failed' ? '通知失败' : '通知待核对'}</span>
              </div>
            ))}
            {!notifications.length && <p className="empty">没有通知异常。</p>}
            <div className="panel-note">建议核对接收人的应用使用权限与机器人投递记录；任务本身无需重复创建。</div>
          </section>
          <section className="panel ops-cases">
            <div className="section-head">
              <div><h2>未直接成功案例</h2><p>保留首次原因，同时显示后续处理结果。</p></div>
              <button className="button" onClick={/** Export the list using the current page filters. */ () => onExport(`/api/v1/admin/dispatch-quality.csv?days=${days}&reason=${filters.reason}&outcome=${filters.outcome}`, 'A1-录音未直接成功.csv', '案例清单')}>导出案例</button>
            </div>
            <div className="toolbar">
              <select aria-label="未成功原因" value={filters.reason} onChange={/** Update the diagnostic filter from this selection. */ (event) => changeFilter({ reason: event.target.value, outcome: 'all' })}>
                <option value="all">全部原因</option>
                {reasons.map(/** Render one labeled selector option. */ (item) => <option key={item.key} value={item.key}>{item.label}</option>)}
              </select>
              <select aria-label="案例当前结果" value={filters.outcome} onChange={/** Update the diagnostic filter from this selection. */ (event) => changeFilter({ outcome: event.target.value })}>
                {OUTCOMES.map(/** Render one labeled selector option. */ ([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
              <span className="muted">{quality.total} 条案例</span>
              {(filters.reason !== 'all' || filters.outcome !== 'all') && (
                <button className="text-button" onClick={/** Reset the diagnostic reason and outcome filters. */ () => changeFilter({ reason: 'all', outcome: 'all' })}>重置筛选</button>
              )}
            </div>
            {quality.items.map(/** Render a dispatch case with its first failure reason and current outcome. */ (item) => (
              <button className="ops-case" key={item.id} onClick={/** Open the selected diagnostic case through the parent callback. */ () => onOpenCase(item.id)}>
                <span className={'run-symbol ' + (item.outcome === 'supplemented' ? 'violet' : 'amber')}><TriangleAlert size={20} /></span>
                <span><strong>{item.reason_label}</strong><small>{item.id.slice(0, 8)} · {item.person || '发起人'} · {item.date}</small></span>
                <span className="case-result">{item.outcome_label}</span>
                <ChevronRight size={17} />
              </button>
            ))}
            {!quality.items.length && <p className="empty">当前筛选没有案例。</p>}
            <div className="table-footer">
              <span>共 {quality.total} 条 · 已加载 {quality.items.length} 条</span>
              {quality.items.length < quality.total && <button className="text-button" disabled={quality.loading} onClick={quality.more}>{quality.loading ? '加载中…' : '加载更多'}</button>}
            </div>
          </section>
        </>
      ) : (
        <>
          <div className="notice"><HardDrive size={20} />当前统计为服务端文件，不代表手机或钉钉本机缓存。业务附件与原始录音只读。</div>
          <div className="stat-grid">
            <Metric label="当前文件占用" value={formatBytes(totals.all)} note={`${counts.all} 个文件 · 服务器真实占用`} Icon={HardDrive} />
            <Metric label="照片" value={formatBytes(totals.photo)} note={`${counts.photo} 个已关联文件`} Icon={Image} />
            <Metric label="文件" value={formatBytes(totals.document)} note={`${counts.document} 个已关联文件`} Icon={FileText} />
            <Metric label="录音音频" value={formatBytes(totals.audio)} note={`${counts.audio} 个原始录音`} Icon={AudioLines} />
          </div>
          <section className="panel">
            <div className="section-head">
              <div><h2>占用趋势</h2><p>按文件加入与清理时间重建，不伪造历史快照。</p></div>
              <select aria-label="文件类型" value={category} onChange={/** Update the storage filter and clear previous file selections. */ (event) => changeStorage({ category: event.target.value })}>
                {CATEGORIES.map(/** Render one labeled selector option. */ ([value, label]) => <option key={value} value={value}>{label}</option>)}
              </select>
            </div>
            <Trend
              data={storageTrend}
              value={/** Read the total or selected-category storage size for this day. */ (item) => (category === 'all' ? item.total : item[category] || 0)}
              format={/** Format the chart value as a storage size while preserving fractional text. */ (value) => formatBytes(value).replace(/\.\d+/, /** Preserve the matched fractional size text. */ (match) => match)}
              unit=""
            />
            <div
              className="capacity-track"
              role="meter"
              aria-valuemin={0}
              aria-valuemax={disk?.total || totals.all || 1}
              aria-valuenow={disk?.used || totals.all}
              aria-valuetext={disk ? `磁盘已用 ${formatBytes(disk.used)} / ${formatBytes(disk.total)}` : `A1 文件 ${formatBytes(totals.all)}`}
              aria-label="磁盘占用"
            >
              <i style={{ width: (disk ? (disk.used / disk.total) * 100 : 0) + '%' }} />
            </div>
            <div className="panel-note">
              {disk ? `服务器磁盘已用 ${formatBytes(disk.used)} / ${formatBytes(disk.total)}，可用 ${formatBytes(disk.free)}。` : '服务器磁盘信息暂不可用。'}
              {' '}A1 服务端文件共 {formatBytes(totals.all)}。
            </div>
          </section>
          <section className="panel ops-cases">
            <div className="section-head">
              <div>
                <h2>文件管理</h2>
                <p>可清理 {cleanup.count} 个临时或无关联文件，共 {formatBytes(cleanup.bytes)}。业务原件受保护。</p>
              </div>
              <button className="button" disabled={!visibleItems.some(/** Check the server-provided cleanup eligibility flag. */ (item) => item.eligible)} onClick={/** Select every visible file marked eligible by the server. */ () => setPicked(visibleItems.filter(/** Check the server-provided cleanup eligibility flag. */ (item) => item.eligible).map(/** Extract the item.id field for the derived list. */ (item) => item.id))}>
                选择可清理项
              </button>
            </div>
            <div className="toolbar">
              <label className="ops-toggle">
                <input type="checkbox" checked={eligibleOnly} onChange={/** Update the storage filter and clear previous file selections. */ (event) => changeStorage({ eligible: event.target.checked })} />
                只看可清理
              </label>
              <span className="muted">{storage.total} 个文件</span>
              {(eligibleOnly || category !== 'all') && <button className="text-button" onClick={/** Reset storage filters and clear previous file selections. */ () => changeStorage({ eligible: false, category: 'all' })}>重置筛选</button>}
              <button className="danger-button" disabled={!selectedItems.length || busy} onClick={/** Open or cancel the operation confirmation. */ () => setConfirm(true)}>
                <Trash2 size={16} />清理所选 {selectedItems.length || ''}
              </button>
            </div>
            {visibleItems.map(/** Render a stored file with its cleanup eligibility and selection control. */ (item) => (
              <div className="asset-row" key={item.id}>
                <label className="check">
                  <input
                    type="checkbox"
                    aria-label={'选择' + item.name}
                    disabled={!item.eligible}
                    checked={picked.includes(item.id)}
                    onChange={/** Toggle this eligible file in the cleanup selection. */ () => toggle(item)}
                  />
                </label>
                <div>
                  <strong>{item.name}</strong>
                  <small>{item.owner || '系统'} · {dayLabel(item.at)} · {CATEGORY_LABEL[item.category] || item.category}{item.task_id ? ' · 任务 ' + item.task_id.slice(0, 8) : ''}</small>
                </div>
                <span>{formatBytes(item.bytes)}</span>
                <span className="asset-state">{item.eligible ? '可清理' : item.protected_reason || item.state}</span>
              </div>
            ))}
            {!visibleItems.length && <p className="empty">没有符合条件的文件。</p>}
            <div className="table-footer">
              <span>共 {storage.total} 个文件 · 已加载 {storage.items.length} 个</span>
              {storage.items.length < storage.total && <button className="text-button" disabled={storage.loading} onClick={storage.more}>{storage.loading ? '加载中…' : '加载更多'}</button>}
            </div>
            <div className="panel-note">
              只有已过期临时文件、已解除关联的文件和超过 24 小时的临时上传残留可清理。服务端会在删除前再次核对状态、版本与引用；
              业务原件与录音音频不会出现在可清理范围。
            </div>
          </section>
        </>
      )}

      {confirm && (
        <Dialog
          title="确认清理所选文件？"
          subtitle="服务端会再次核对引用，业务原件不会被删除。"
          onClose={/** Dismiss confirmation only while no task mutation holds the lock. */ () => setConfirm(false)}
          footer={
            <>
              <button className="button" onClick={/** Open or cancel the operation confirmation. */ () => setConfirm(false)}>取消</button>
              <button className="danger-button" disabled={busy} onClick={doCleanup}>
                {busy && <Loader2 size={16} className="spin" />}确认清理
              </button>
            </>
          }
        >
          <div className="review-box">
            <p><span>文件数量</span><b>{selectedItems.length} 个</b></p>
            <p><span>预计释放</span><b>{formatBytes(selectedItems.reduce(/** Accumulate selected file sizes in bytes. */ (sum, item) => sum + item.bytes, 0))}</b></p>
          </div>
          <ul>
            {selectedItems.map(/** Render a selected file and its cleanup eligibility in the confirmation list. */ (item) => <li key={item.id}>{item.name} · {item.eligible ? '可清理' : item.protected_reason}</li>)}
          </ul>
          <p className="body-copy">清理只影响服务端文件；已关联任务的照片、附件和原始录音不会被选中，也不会改写任务或历史记录。</p>
        </Dialog>
      )}
    </div>
  );
}
