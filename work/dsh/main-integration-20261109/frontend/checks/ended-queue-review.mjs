/**
 * Check that the local overview reply queue excludes ended and awaiting-acceptance items.
 * Playwright rewrites synthetic report and confirmation statuses in intercepted responses.
 * Only pending replies should remain in this queue.
 */
import{chromium}from'/Users/shiki/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.mjs';import assert from'node:assert/strict';
const b=await chromium.launch({channel:'chrome',headless:true}),p=await b.newPage({viewport:{width:390,height:844}});
for(const status of ['replied','completed','cancelled','terminated','awaiting_acceptance','pending_reply']){await p.route('**/api/v1/leader/tasks?*',/** Rewrite the intercepted fixture response for the selected scenario. */async r=>{const response=await r.fetch(),data=await response.json();data.items=data.items.map(/** Replace only received report and confirmation statuses for the queue scenario. */t=>t.relationship==='received'&&['report','confirmation'].includes(t.kind)?{...t,status}:t);await r.fulfill({response,json:data});});await p.goto('http://127.0.0.1:5196/leader/?ended-check='+status+'#page=overview');await p.getByRole('button',{name:/待回复/}).click();await p.waitForTimeout(100);const count=await p.locator('.queue-results .task-row').count();assert.equal(count,status==='pending_reply'?2:0,status);await p.unroute('**/api/v1/leader/tasks?*');}await b.close();console.log('ended and awaiting statuses excluded; pending replies retained');
