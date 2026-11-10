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

export function clockLabel(value) {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

export function dayLabel(value, long = false) {
  if (!value) return '—';
  const date = new Date(String(value).length === 10 ? value + 'T00:00:00+08:00' : value);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleDateString('zh-CN', long ? { month: 'long', day: 'numeric' } : { month: '2-digit', day: '2-digit' });
}

export function bytes(value) {
  const number = Number(value) || 0;
  if (number >= 1024 * 1024 * 1024) return (number / 1024 / 1024 / 1024).toFixed(2) + ' GB';
  if (number >= 1024 * 1024) return (number / 1024 / 1024).toFixed(1) + ' MB';
  if (number >= 1024) return (number / 1024).toFixed(0) + ' KB';
  return number + ' B';
}

const STATE_LABELS = { open: '待处理', in_progress: '进行中', returned: '待补全', awaiting_acceptance: '待验收', completed: '已完成', cancelled: '已取消' };
const STATUS_LABELS = { active: '已启用', disabled: '已停用', pending: '待启用' };
const MEMBER_ROLES = { admin: '管理员', delegate: '负责人', employee: '员工', viewer: '只读' };
const CATEGORY_LABELS = { photo: '照片', document: '文件', audio: '录音音频', temp: '临时文件' };

export const labels = {
  state: (value) => STATE_LABELS[value] || value || '—',
  status: (value) => STATUS_LABELS[value] || value || '—',
  role: (value) => MEMBER_ROLES[value] || value || '—',
  category: (value) => CATEGORY_LABELS[value] || value || '—',
};

export const tone = (value) => ({
  已启用: 'green', 可登录: 'green', 直接下派成功: 'green', 已完成: 'green', 通知正常: 'green',
  待开通: 'amber', 待补全: 'amber', 通知异常: 'amber', 通知失败: 'amber',
  已停用: 'neutral', 待处理: 'neutral', 已取消: 'neutral', 临时文件: 'neutral',
  进行中: 'blue', 录音音频: 'blue',
  待验收: 'violet',
  已逾期: 'red', 处理失败: 'red', 处理受阻: 'red', 结果待核对: 'amber',
  人工补全后已下派: 'violet', 只读: 'neutral',
})[value] || 'neutral';
