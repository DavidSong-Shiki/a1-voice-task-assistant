/**
 * Supplies synthetic people, tasks, drafts, and notices for local workbench demonstrations.
 * The demo model extends these records; identifiers and sample dates are fixture data.
 */
export type Status='open'|'in_progress'|'awaiting_acceptance'|'completed'|'returned'|'deferred';
export type Kind='执行任务'|'请求汇报'|'请求确认'|'查询';
export type Person={id:string,name:string,dept:string,job:string};
export type Task={id:string,title:string,person:string,kind:Kind,status:Status,due:string,progress:number,description:string,blocked?:boolean,events:string[],result?:string,files:string[],source:string,linked?:string};
export type Draft={id:string,text:string,actions:Action[],source:string};
export type Action={title:string,person:string,kind:Kind,due:string,linked:string};
export type Notice={id:string,title:string,text:string,task?:string,read:boolean,category:string};
/** Synthetic directory entries shared by the demo task fixtures. */
export const people:Person[]=[{id:'p1',name:'林知远',dept:'运维部',job:'设备运维'},{id:'p2',name:'陈悦',dept:'工程部',job:'项目工程师'},{id:'p3',name:'周明',dept:'运维部',job:'现场负责人'},{id:'p4',name:'许安',dept:'综合部',job:'行政协调'}];
/** Fixed scenarios covering active, completed, returned, and deferred demo tasks. */
export const initialTasks:Task[]=[
{id:'A1-1024',title:'完成 B 区配电设备巡检',person:'p1',kind:'执行任务',status:'awaiting_acceptance',due:'2026-11-08T18:00',progress:100,description:'完成 B 区配电设备例行巡检，重点核对接线、温升与告警记录，提交检查清单及现场照片。',events:['09:20 · 你通过语音发起任务','09:28 · 林知远已接收','14:30 · 已提交成果，等待你验收'],result:'已完成 12 台设备检查。运行正常，2 处标签已补齐。巡检清单已提交，请验收。',files:['B区巡检清单.pdf','配电柜现场照片.jpg'],source:'今天 09:20 的语音指令'},
{id:'A1-1023',title:'协调冷却系统检修窗口',person:'p2',kind:'执行任务',status:'in_progress',due:'2026-11-07T17:00',progress:60,description:'与现场确认检修时间和影响范围，在检修前完成人员协调及通知。',blocked:true,events:['昨天 10:10 · 你发起任务','昨天 11:00 · 陈悦已接收','今天 10:40 · 等待供应商确认备件到货时间'],files:[],source:'文字指令'},
{id:'A1-1022',title:'汇报本周整改事项进展',person:'p3',kind:'请求汇报',status:'open',due:'2026-11-09T12:00',progress:0,description:'请汇报本周整改进展，说明剩余问题和预计完成时间。',events:['今天 11:20 · 你请求周明汇报'],files:[],source:'文字指令',linked:'A1-1019'},
{id:'A1-1021',title:'确认周一现场会议安排',person:'p4',kind:'请求确认',status:'awaiting_acceptance',due:'2026-11-08T17:00',progress:100,description:'请确认参会名单、会议室和时间是否已经落实。',events:['今天 08:40 · 你发起确认请求','今天 10:15 · 许安已回复'],result:'已确认，周一 09:30，二层会议室。参会人员均已通知。',files:[],source:'文字指令'},
{id:'A1-1020',title:'整理设备维护台账',person:'p1',kind:'执行任务',status:'in_progress',due:'2026-11-10T18:00',progress:35,description:'核对设备编号、维护周期、责任人并更新台账。',events:['昨天 14:00 · 你下派任务','今天 09:30 · 林知远更新进度至 35%'],files:[],source:'文字指令'},
{id:'A1-1019',title:'完成消防通道标识整改',person:'p3',kind:'执行任务',status:'completed',due:'2026-11-07T18:00',progress:100,description:'检查并补齐全部消防通道标识。',events:['11月06日 · 创建任务','11月07日 · 提交成果','11月07日 · 你已验收通过'],result:'已完成所有标识更新。',files:['整改记录.pdf'],source:'语音指令'},
{id:'A1-1018',title:'补充应急演练总结',person:'p4',kind:'执行任务',status:'returned',due:'2026-11-09T18:00',progress:80,description:'补充演练中发现的问题及改进负责人。',events:['11月06日 · 创建任务','昨天 · 你退回：请补充责任人和完成时间'],files:[],source:'文字指令'},
{id:'A1-1017',title:'更新备品备件清单',person:'p2',kind:'执行任务',status:'deferred',due:'2026-11-12T18:00',progress:20,description:'补充库存数量和采购需求。',events:['11月05日 · 创建任务','昨天 · 延期至 11 月 12 日'],files:[],source:'文字指令'}];
export const initialDrafts:Draft[]=[{id:'D-01',text:'请陈悦明天下午六点前整理检修计划，发给我核对。',actions:[{title:'整理检修计划并提交核对',person:'p2',kind:'执行任务',due:'2026-11-09T18:00',linked:''}],source:'语音演示 · 今天 14:12'}];
export const initialNotices:Notice[]=[{id:'n1',title:'林知远提交了巡检成果',text:'B 区配电设备巡检等待你验收',task:'A1-1024',read:false,category:'任务'},{id:'n2',title:'冷却系统检修需要协调',text:'陈悦：备件到货时间仍待确认',task:'A1-1023',read:false,category:'任务'},{id:'n3',title:'许安回复了确认请求',text:'周一现场会议安排已落实',task:'A1-1021',read:false,category:'回复'},{id:'n4',title:'有一条指令等待核对',text:'检修计划已整理为草稿',read:false,category:'录音'}];
export const labels:Record<Status,string>={open:'待接收',in_progress:'进行中',awaiting_acceptance:'待验收',completed:'已完成',returned:'已退回',deferred:'已延期'};
