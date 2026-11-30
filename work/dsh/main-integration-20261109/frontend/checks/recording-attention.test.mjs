/**
 * Test recording status, attention completion, deadline parsing, and rendered action gating.
 * Bundled helpers run with synthetic actions, no-op callbacks, and React static markup.
 * Incomplete attention must block dispatch; relative dates use Shanghai calendar semantics.
 */
import {build} from 'esbuild';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const require=createRequire(import.meta.url);
const code=await build({stdin:{contents:"export * from './src/recording-feedback'; export * from './src/recording-attention'; export * from './src/RecordingTimeline';",resolveDir:process.cwd(),loader:'tsx'},bundle:true,write:false,platform:'node',format:'cjs',jsx:'automatic',loader:{'.css':'empty'},packages:'external'});
const mod={exports:{}};new Function('require','module','exports',code.outputFiles[0].text)(require,mod,mod.exports);
const {recordingStatus,recordingGuidance,recordingSteps,RecordingAttention,attentionProgress}=mod.exports;
const {renderToStaticMarkup}=require('react-dom/server');
const {createElement}=require('react');
assert.equal(recordingStatus({state:'processing',phase:'queued',queue_position:2}),'排队中，前面还有 2 条');
assert.equal(recordingStatus({state:'processing',phase:'queued',queue_position:0}),'即将开始处理');
assert.equal(recordingStatus({state:'processing',phase:'queued'}),'等待处理');
assert.equal(recordingStatus({state:'succeeded',phase:'queued',queue_position:2}),'处理完成');
assert.equal(recordingSteps({state:'processing',phase:'queued',queue_position:2},true,false).steps[1].text,'排队中，前面还有 2 条');
assert.equal(recordingGuidance.TRANSCRIPT_TOO_SHORT.title,'录音太短');
assert.match(recordingGuidance.QUEUE_TIMEOUT.text,/排队超过 5 分钟/);
const action={task_text:'提交项目进展',assignee_mention:'周宁',due_text:null,reasons:['due_vague']};
const attention={reasons:['due_vague'],actions:[action]};
assert.deepEqual(attentionProgress(attention),{remaining:1,preview:'让周宁【待定时间】提交项目进展。'});
assert.deepEqual(attentionProgress(attention,[{due:'明天下班前'}]),{remaining:0,preview:'让周宁明天下班前提交项目进展。'});
assert.equal(attentionProgress(attention,[{due:'不设截止'}]).preview,'让周宁提交项目进展，不设截止时间。');
assert.equal(attentionProgress(attention,[{due:'2026-11-20 17:00'}]).preview,'让周宁2026-11-20 17:00提交项目进展。');
const multi={reasons:['assignee','due_vague'],actions:[{task_text:'明天看一下项目的进度',assignee_mention:null,due_text:'明天',reasons:['assignee']},{task_text:'写一份工作报告给我',assignee_mention:null,due_text:null,reasons:['assignee','due_vague']}]};
assert.equal(attentionProgress(multi).remaining,3);
assert.deepEqual(attentionProgress(multi,[{assignee:'周宁'},{assignee:'钟熙丹',due:'明天下班前'}]),{remaining:0,preview:'让周宁明天看一下项目的进度；让钟熙丹明天下班前写一份工作报告给我。'});
for(const reason of ['assignee','task','due_vague','target_task','conflict','incomplete','unspecified']){
 const sample={reasons:[reason],actions:[{task_text:null,assignee_mention:null,due_text:null,reasons:[reason]}]};
 const html=renderToStaticMarkup(createElement(RecordingAttention,{attention:sample,transcript:'弄一下那个',disabled:false,request:/** Resolve an empty response for static rendering without making an API request. */()=>Promise.resolve({}),onConfirm:/** Ignore confirmation callbacks during static markup assertions. */()=>{},onEdit:/** Ignore edit callbacks during static markup assertions. */()=>{}}));
 assert.match(html,/还差/);assert.doesNotMatch(html,/未识别|动作|unspecified/);
 assert.match(html,/<button[^>]*disabled=""[^>]*>确认并下派/);
 assert.equal(attentionProgress(sample).remaining,['assignee','task','due_vague'].includes(reason)?3:4);
}
const ready={reasons:[],actions:[{...action,due_text:'明天',reasons:[]}]};
for(const disabled of [true,false]){
 const html=renderToStaticMarkup(createElement(RecordingAttention,{attention:ready,transcript:'核对<报告>',disabled,request:/** Resolve an empty response for static rendering without making an API request. */()=>Promise.resolve({}),onConfirm:/** Ignore confirmation callbacks during static markup assertions. */()=>{},onEdit:/** Ignore edit callbacks during static markup assertions. */()=>{}}));
 assert.match(html,/核对&lt;报告&gt;/);
 assert.equal(/<button[^>]*disabled=""[^>]*>确认并下派/.test(html),disabled);
}
assert.equal(attentionProgress({reasons:[],actions:[]}).remaining,1);
assert.equal(attentionProgress({reasons:['conflict'],actions:[{...action,due_text:'今天',reasons:[]}]}).remaining,1);
assert.equal(attentionProgress(attention,[{due:'   '}]).remaining,1);
console.log('recording attention/status: all assertions passed');

assert.deepEqual(attentionProgress(attention,[{due:'2026-11-19T15:30'}]),{remaining:0,preview:'让周宁2026年11月19日15:30前提交项目进展。'});
assert.deepEqual(attentionProgress(attention,[{due:'不设截止'}]),{remaining:0,preview:'让周宁提交项目进展，不设截止时间。'});

const {attentionDueLocal}=mod.exports;
const anchor=new Date('2026-11-17T10:00:00+08:00');
for(const [phrase,expected] of [
 ['明天','2026-11-18T17:00'],['后天','2026-11-19T17:00'],['周五','2026-11-20T17:00'],['下周一','2026-11-23T17:00'],
 ['明天下班前','2026-11-18T17:00'],['明天下午','2026-11-18T17:00'],['明天上午','2026-11-18T12:00'],['明天中午','2026-11-18T12:00'],['明天晚上','2026-11-18T20:00'],['明天内','2026-11-18T23:59'],['明天上班前','2026-11-18T09:00'],
 ['明天15:30','2026-11-18T15:30'],['明天下午3点半','2026-11-18T15:30'],['明天九点','2026-11-18T09:00'],['明天十点三十分','2026-11-18T10:30'],['2026年11月20日17:30','2026-11-20T17:30'],['不设截止时间','不设截止'],['时间晚点再说',''],['2026-02-30',''],['今天内 / 明天下班前',''],
])assert.equal(attentionDueLocal(phrase,anchor),expected,phrase);
// This UTC timestamp falls on the next Shanghai calendar day, so tomorrow advances again.
assert.equal(attentionDueLocal('明天',new Date('2026-11-17T23:30:00Z')),'2026-11-19T17:00');
assert.equal(attentionDueLocal('明天',new Date('2026-12-31T10:00:00+08:00')),'2027-01-01T17:00');

assert.equal(recordingStatus({state:'succeeded',code:'ATTENTION_RESOLVED_BY_ITEMS'}),'已按条下派');
const multiHtml=renderToStaticMarkup(createElement(RecordingAttention,{attention:multi,transcript:'多件事项',disabled:false,request:/** Resolve an empty response for static rendering without making an API request. */()=>Promise.resolve({}),recordingId:'synthetic',recordingVersion:1,onResolved:/** Ignore resolution callbacks during static markup assertions. */()=>{},onConfirm:/** Ignore confirmation callbacks during static markup assertions. */()=>{},onEdit:/** Ignore edit callbacks during static markup assertions. */()=>{}}));
assert.doesNotMatch(multiHtml,/录音记录仍显示待核对/);
assert.match(multiHtml,/全部下派（2 件）/);
