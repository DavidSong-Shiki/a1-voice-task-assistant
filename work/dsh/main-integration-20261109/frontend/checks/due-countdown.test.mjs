/**
 * Test dueCountdown formatting, urgency boundaries, and absent or invalid deadlines.
 * Esbuild loads the helper with a fixed Shanghai-offset clock and synthetic due dates.
 * Closed tasks must not display an active countdown.
 */
import {build} from 'esbuild';
import assert from 'node:assert/strict';
const code=await build({stdin:{contents:"export {dueCountdown} from './src/due-countdown.ts';",resolveDir:process.cwd(),sourcefile:'check.ts',loader:'ts'},bundle:true,write:false,platform:'node',format:'esm'});
const {dueCountdown}=await import('data:text/javascript;base64,'+Buffer.from(code.outputFiles[0].text).toString('base64'));
// Pin the clock so urgency thresholds do not depend on when this test runs.
const now=Date.parse('2026-11-17T10:00:00+08:00');
const minute=60000, hour=60*minute, day=24*hour;
const due=/** Return an ISO deadline offset from the fixed test clock. */ms=>new Date(now+ms).toISOString();
assert.equal(dueCountdown(undefined,'open',now),null);
assert.equal(dueCountdown(due(day),'completed',now),null);
for(const [ms,text,tone] of [
  [3*day+7*hour+5*minute,'3天7小时','normal'],
  [2*day,'2天','soon'],
  [5*hour+30*minute,'5小时30分','soon'],
  [45*minute,'45分钟','soon'],
  [30000,'不到1分钟','soon'],
  [0,'已逾期','overdue'],
]) assert.deepEqual(dueCountdown(due(ms),'open',now),{text,tone,label:tone==='overdue'?'已逾期':'剩余'+text});
assert.equal(dueCountdown('invalid-date','open',now),null);
console.log('due-countdown: 9 cases passed');
