/**
 * Builds weekly workbench overview metrics from the unified task snapshot.
 * Calendar buckets use Asia/Shanghai, and uncertain timestamps mark counts as incomplete.
 */
import {allUnifiedTasks} from './unified-api';
import {FormalApi,leader} from './formal-api';
import {type Page,type Task} from './formal-data';

type TrendTask=Task & {created_at?:string;reviews?:{decision:string;updated_at?:string}[]};
const shanghaiDay=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'});
/** Parse only timestamps with explicit UTC or numeric timezone offsets. */
const timestamp=(value?:string)=>value&&/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value)?Date.parse(value):NaN;

/** Return Monday through Sunday as Shanghai calendar dates for the reference instant. */
export function currentWeekDates(now=Date.now()) {
  const today=shanghaiDay.format(now);
  const midnight=Date.parse(today+'T00:00:00+08:00');
  const weekday=new Date(today+'T00:00:00Z').getUTCDay();
  // Shanghai has a fixed UTC+08:00 offset; the Monday calculation must not use browser local time.
  const monday=midnight-((weekday+6)%7)*86400000;
  return Array.from({length:7},/** Transform this item into the corresponding view or data value. */ (_,index)=>shanghaiDay.format(monday+index*86400000));
}

/** Aggregate unique unified tasks into weekly counts while tracking timestamp uncertainty. */
export async function loadTrend(api:FormalApi,signal:AbortSignal,now=Date.now()) {
  const dates=currentWeekDates(now);
  const days=new Map(dates.map(/** Transform this item into the corresponding view or data value. */ date=>[date,{date,created:0,completed:0}]));
  let createdKnown=true,completedKnown=true,total:number|undefined;
  const seen=new Set<string>();
  const counts:Record<string,number>={};
  const priority:TrendTask[]=[];
  let attention=0;
  const tasks=await allUnifiedTasks(api,signal) as TrendTask[];
  {
    for(const task of tasks){
      // Duplicate identities would inflate totals, so reject the whole snapshot instead.
      if(!task.id||seen.has(task.id))throw Error('任务分页存在重复，趋势暂不可用');
      seen.add(task.id);
      counts[task.status]=(counts[task.status]??0)+1;
      if(task.attention?.length||task.status==='awaiting_acceptance'&&(task.relationship!=='received'||task.sent_by_me)){attention++;priority.push(task);}
      const created=timestamp(task.created_at);
      if(!Number.isFinite(created)||created>now)createdKnown=false;
      else {const bucket=days.get(shanghaiDay.format(created));if(bucket)bucket.created++;}
      const completions=task.kind==='execution'?(task.reviews??[]).filter(/** Keep items satisfying this view or operation predicate. */ review=>review.decision==='accept').map(/** Parse the explicit-offset timestamp for this item. */ review=>timestamp(review.updated_at)):
        ['report','confirmation'].includes(task.kind)&&task.reply?[timestamp(task.reply.submitted_at)]:[];
      if(!completions.length){if(task.status==='completed')completedKnown=false;continue;}
      // Impossible or future completion times make the metric unknown rather than zero.
      if(!Number.isFinite(created)||completions.some(/** Detect an item that meets the blocking or selection condition. */ time=>!Number.isFinite(time)||time<created||time>now)){completedKnown=false;continue;}
      const bucket=days.get(shanghaiDay.format(Math.min(...completions)));
      if(bucket)bucket.completed++;
    }
  }
  return {tasks,days:[...days.values()],createdKnown,completedKnown,total:seen.size,counts,attention,priority};
}
