/**
 * Test RecordingTimeline step completion against explicit workflow phase evidence.
 * Esbuild loads recordingSteps with synthetic processing, interrupted, and completed states.
 * Unknown or cancelled phases must not appear as successful completion.
 */
import {build} from 'esbuild';
import assert from 'node:assert/strict';
const code=await build({entryPoints:['src/RecordingTimeline.tsx'],bundle:true,write:false,platform:'node',format:'esm'});
const {recordingSteps}=await import('data:text/javascript;base64,'+Buffer.from(code.outputFiles[0].text).toString('base64'));
for(const [phase,index] of [['queued',1],['transcribing',1],['extracting',2],['applying',3]]){
 const v=recordingSteps({state:'processing',phase},true,index>1);assert.equal(v.current,index);assert.equal(v.steps.filter(/** Select completed timeline steps for phase-evidence assertions. */s=>s.done).length,index);assert.ok(v.busy);
}
assert.equal(recordingSteps({state:'processing',phase:'extracting'},true,false).steps[1].done,false);
for(const state of ['needs_attention','blocked','failed','unknown','cancelled']){const v=recordingSteps({state,phase:'applying'},true,true);assert.equal(v.busy,false);assert.equal(v.steps[3].done,false);}
assert.equal(recordingSteps({state:'processing',phase:'unrecognized'},true,true).busy,false);
const manual=recordingSteps({state:'succeeded',phase:'complete'},true,false);assert.equal(manual.steps.filter(/** Select completed timeline steps for phase-evidence assertions. */s=>s.done).length,4);assert.equal(manual.steps[1].text,'已使用核对后的正文');
console.log('Phase evidence, interrupted states, unknown phase and manual completion semantics passed');
