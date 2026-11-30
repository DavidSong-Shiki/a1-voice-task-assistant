/**
 * Share display labels and formatting helpers across the administration center.
 * Pages use these helpers for times, storage sizes, status badges, and employment errors.
 * Date-only input is anchored to UTC+08:00; uncertain writes must direct users to read state first.
 */
/** Format recent activity relatively, falling back to a localized calendar date. */
export function timeLabel(value) {
  if (!value) return '尚未使用';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  const minutes = (Date.now() - date.getTime()) / 60000;
  if (minutes < 1) return '刚刚';
  if (minutes < 60) return Math.floor(minutes) + ' 分钟前';
  if (minutes < 1440) return Math.floor(minutes / 60) + ' 小时前';
  return date.toLocaleDateString('zh-CN', { month: 'long', day: 'numeric' });
}

/** Format a valid timestamp as a localized date and time, or return a placeholder. */
export function clockLabel(value) {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

/** Format a calendar day, anchoring date-only inputs at UTC+08:00 midnight. */
export function dayLabel(value, long = false) {
  if (!value) return '—';
  // Anchor bare calendar dates in the business offset rather than parsing them as UTC midnight.
  const date = new Date(String(value).length === 10 ? value + 'T00:00:00+08:00' : value);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleDateString('zh-CN', long ? { month: 'long', day: 'numeric' } : { month: '2-digit', day: '2-digit' });
}

/** Format a byte count using binary size thresholds and display precision by unit. */
export function bytes(value) {
  const number = Number(value) || 0;
  // The display uses binary thresholds even though the visible unit labels are GB, MB, and KB.
  if (number >= 1024 * 1024 * 1024) return (number / 1024 / 1024 / 1024).toFixed(2) + ' GB';
  if (number >= 1024 * 1024) return (number / 1024 / 1024).toFixed(1) + ' MB';
  if (number >= 1024) return (number / 1024).toFixed(0) + ' KB';
  return number + ' B';
}

const STATE_LABELS = { open: '待处理', in_progress: '进行中', returned: '待补全', awaiting_acceptance: '待验收', completed: '已完成', cancelled: '已取消' };
const STATUS_LABELS = { active: '已启用', disabled: '已停用', pending: '待启用', absent: '不在通讯录', departed: '已离职', return_pending: '返岗待确认' };
const MEMBER_ROLES = { admin: '管理员', delegate: '负责人', employee: '员工', viewer: '只读' };
const CATEGORY_LABELS = { photo: '照片', document: '文件', audio: '录音音频', temp: '临时文件' };

/** Share task, member, role, and storage labels while preserving unfamiliar backend values. */
export const labels = {
  /** Return the state label, preserving unknown values and using a placeholder for missing input. */
  state: (value) => STATE_LABELS[value] || value || '—',
  /** Return the status label, preserving unknown values and using a placeholder for missing input. */
  status: (value) => STATUS_LABELS[value] || value || '—',
  /** Return the role label, preserving unknown values and using a placeholder for missing input. */
  role: (value) => MEMBER_ROLES[value] || value || '—',
  /** Return the category label, preserving unknown values and using a placeholder for missing input. */
  category: (value) => CATEGORY_LABELS[value] || value || '—',
};

/** Return the badge color for a display label, defaulting to neutral. */
export const tone = (value) => ({
  已启用: 'green', 可登录: 'green', 直接下派成功: 'green', 已完成: 'green', 通知正常: 'green',
  待开通: 'amber', 待补全: 'amber', 通知异常: 'amber', 通知失败: 'amber',
  不在通讯录: 'amber', 已离职: 'neutral', 返岗待确认: 'blue',
  已停用: 'neutral', 待处理: 'neutral', 已取消: 'neutral', 临时文件: 'neutral',
  进行中: 'blue', 录音音频: 'blue',
  待验收: 'violet',
  已逾期: 'red', 处理失败: 'red', 处理受阻: 'red', 结果待核对: 'amber',
  人工补全后已下派: 'violet', 只读: 'neutral',
})[value] || 'neutral';

/** Map employment failures to user guidance and require a reread for uncertain outcomes. */
export function employmentError(problem) {
  return ({
    MEMBER_NOT_FOUND: '成员已不存在，请刷新成员列表。',
    VERSION_CONFLICT: '成员状态已被其他管理员更新，请重新读取后再确认。',
    ADMIN_VERSION_CONFLICT: '任务已被更新，请重新读取后再确认。',
    OWNER_DEPARTURE_FORBIDDEN: '所有者不能被确认离职。',
    MEMBER_NOT_DEPARTED: '成员当前未离职，请重新读取状态。',
    MEMBER_DEPARTED: '已离职，需先撤销离职或确认返岗。',
    DEPARTURE_REASON_INVALID: '离职理由不得超过 200 字。',
    CUSTODIAN_INVALID: '请选择可接收任务、未离职且非本人的接管人。',
  })[problem.code] || (problem.status && problem.status < 500 ? problem.message : '操作结果尚未确认，请先重新读取状态；不会自动重发。');
}
