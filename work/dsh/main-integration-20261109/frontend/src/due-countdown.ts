/**
 * Pure deadline display helper used by formal task rows.
 * Converts an explicit current timestamp and due date into text and urgency.
 * Closed tasks and invalid deadlines have no countdown; the soon window is 48 hours.
 */
/** Return deadline text and urgency for an unfinished task, or null for absent or invalid dates. */
export function dueCountdown(dueAt: string|undefined|null, status: string, now: number): {text:string; tone:'normal'|'soon'|'overdue'; label:string} | null {
  if (!dueAt || ['completed','replied','cancelled','terminated'].includes(status)) return null;
  const due = Date.parse(dueAt);
  if (!Number.isFinite(due)) return null;
  const remaining = due - now;
  if (remaining <= 0) return {text:'已逾期',tone:'overdue',label:'已逾期'};
  // Round down whole units; sub-minute deadlines get a separate label rather than showing zero minutes.
  const minutes = Math.floor(remaining / 60000);
  const hours = Math.floor(minutes / 60);
  const days = Math.floor(hours / 24);
  let text: string;
  if (days >= 1) text = days+'天'+(hours%24 ? hours%24+'小时' : '');
  else if (hours >= 1) text = hours+'小时'+(minutes%60 ? minutes%60+'分' : '');
  else if (minutes >= 1) text = minutes+'分钟';
  else text = '不到1分钟';
  return {text,tone:remaining <= 48*3600000 ? 'soon' : 'normal',label:'剩余'+text};
}
