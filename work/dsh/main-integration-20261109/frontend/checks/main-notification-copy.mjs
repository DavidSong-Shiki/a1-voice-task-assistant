/**
 * Test lifecycle notification labels and failure explanations without browser rendering.
 * A minimal document stub permits importing the baseline lifecycle copy helpers.
 * Platform acceptance must not be described as verified delivery or a reason to resend.
 */
import assert from 'node:assert/strict';
// Only pure copy helpers are under test; this is not a browser rendering test.
globalThis.document={/** Ignore document listeners while testing pure notification copy. */addEventListener(){}};
const {receiptLabel,receiptReason}=await import('../src/baseline/lifecycle.js');
assert.match(receiptReason('EVENT_EXPIRED_NO_BACKFILL'),/不补发历史通知/);
assert.match(receiptReason('OWNER_DAILY_LIMIT_REACHED'),/不代表事项保存失败/);
assert.match(receiptReason('OWNER_GLOBAL_HALTED_UNKNOWN'),/不要重复提交/);
assert.match(receiptReason('NEW_SERVER_CODE'),/待核对（NEW_SERVER_CODE）/);
assert.equal(receiptReason(null),'');
assert.equal(receiptLabel({state:'accepted'}),'平台已受理，送达未核验');
assert.match(receiptLabel({state:'unknown'}),/不自动重发/);
console.log('7 notification copy assertions passed; no browser or network');
