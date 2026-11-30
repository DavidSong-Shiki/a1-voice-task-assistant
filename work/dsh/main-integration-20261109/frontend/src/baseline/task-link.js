/**
 * Task deep-link parser and legacy role-specific link builder.
 * Used by notification widgets to locate a task before the API authorizes access.
 * Accept one UUID task locator only; a valid link does not grant task access.
 */
// A locator only. Identity and task authorization are always rechecked by the API.
/** Parse one UUID task locator, rejecting repeated or malformed task parameters. */
export function parseTaskLink(search){const params=new URLSearchParams(search),values=params.getAll('task_id');if(!values.length)return null;if(values.length!==1||! /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/.test(values[0]))throw Error('任务链接无效，请从站内消息重新打开。');return values[0];}
/** Build a validated legacy role link for the supplied task UUID. */
export function taskLink(view,id){if(!['leader','employee'].includes(view)||parseTaskLink('?task_id='+encodeURIComponent(id))!==id)throw Error('任务链接无效。');return '/'+view+'/?task_id='+encodeURIComponent(id);}
