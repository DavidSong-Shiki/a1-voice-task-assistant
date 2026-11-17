import {build} from 'esbuild';
import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const require=createRequire(import.meta.url);
const code=await build({stdin:{contents:"export * from './src/recording-feedback'; export * from './src/recording-attention'; export * from './src/RecordingTimeline';",resolveDir:process.cwd(),loader:'tsx'},bundle:true,write:false,platform:'node',format:'cjs',jsx:'automatic',loader:{'.css':'empty'},packages:'external'});
const mod={exports:{}};new Function('require','module','exports',code.outputFiles[0].text)(require,mod,mod.exports);
const {recordingStatus,recordingGuidance,recordingSteps,RecordingAttention}=mod.exports;
const {renderToStaticMarkup}=require('react-dom/server');
const {createElement}=require('react');
assert.equal(recordingStatus({state:'processing',phase:'queued',queue_position:2}),'排队中，前面还有 2 条');
assert.equal(recordingStatus({state:'processing',phase:'queued',queue_position:0}),'即将开始处理');
assert.equal(recordingStatus({state:'processing',phase:'queued'}),'等待处理');
assert.equal(recordingStatus({state:'succeeded',phase:'queued',queue_position:2}),'处理完成');
assert.equal(recordingSteps({state:'processing',phase:'queued',queue_position:2},true,false).steps[1].text,'排队中，前面还有 2 条');
assert.equal(recordingGuidance.TRANSCRIPT_TOO_SHORT.title,'录音太短');
assert.match(recordingGuidance.QUEUE_TIMEOUT.text,/排队超过 5 分钟/);
for(const reason of ['assignee','task','due_vague','target_task','conflict','incomplete','unspecified']){
 const html=renderToStaticMarkup(createElement(RecordingAttention,{attention:{reasons:[reason],actions:[{task_text:null,assignee_mention:null,due_text:null,reasons:[reason]}]},disabled:false,onDeadline:()=>{}}));
 assert.match(html,/需要你确认/);assert.equal((html.match(/未识别/g)||[]).length,3);
 assert.equal((html.match(/<button/g)||[]).length,reason==='due_vague'?4:0);
}
const html=renderToStaticMarkup(createElement(RecordingAttention,{attention:{reasons:[],actions:[{task_text:'核对<报告>',assignee_mention:'张三',due_text:'明天',reasons:['due_vague']}]},disabled:true,onDeadline:()=>{}}));
assert.match(html,/核对&lt;报告&gt;/);assert.equal((html.match(/disabled/g)||[]).length,4);
console.log('recording attention/status: all assertions passed');
