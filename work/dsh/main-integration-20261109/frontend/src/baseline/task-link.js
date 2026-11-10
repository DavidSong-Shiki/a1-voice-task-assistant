// A locator only. Identity and task authorization are always rechecked by the API.
export function parseTaskLink(search){const params=new URLSearchParams(search),values=params.getAll('task_id');if(!values.length)return null;if(values.length!==1||! /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/.test(values[0]))throw Error('任务链接无效，请从站内消息重新打开。');return values[0];}
export function taskLink(view,id){if(!['leader','employee'].includes(view)||parseTaskLink('?task_id='+encodeURIComponent(id))!==id)throw Error('任务链接无效。');return '/'+view+'/?task_id='+encodeURIComponent(id);}
