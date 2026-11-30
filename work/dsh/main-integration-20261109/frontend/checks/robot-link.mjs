/**
 * Check task deep links through app, leader, and employee entrypoints at a supplied base URL.
 * Playwright opens caller-provided task/report/confirmation IDs and records unexpected writes.
 * Redirects must preserve task_id and opening a link must not mutate business state.
 */
import {chromium} from '/Users/shiki/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.mjs';
import assert from 'node:assert/strict';
const [base,task,report,confirmation,legacy]=process.argv.slice(2);
const browser=process.env.A1_BROWSER_CDP?await chromium.connectOverCDP(process.env.A1_BROWSER_CDP):await chromium.launch({channel:'chrome',headless:true});
const context=await browser.newContext({viewport:{width:390,height:844}});
try {
 const page=await context.newPage(), errors=[], writes=[], missingAssets=[];
 page.on('pageerror',/** Collect page errors so the check fails on unexpected browser exceptions. */e=>errors.push(e.message));
 page.on('response',/** Record failed asset responses encountered while opening deep links. */r=>{if(r.url().includes('/assets/')&&r.status()!==200)missingAssets.push(r.url());});
 page.on('request',/** Record business requests so read-only navigation cannot silently mutate state. */r=>{if(r.url().includes('/api/')&&r.method()!=='GET')writes.push(r.method());});
 for(const entry of ['app','leader','employee']){
  for(const [id,label] of [[task,'接受任务'],[report,'填写汇报'],[confirmation,'填写确认'],[legacy,'填写确认']]){
   await page.goto(`${base}/${entry}/?task_id=${id}`);
   await page.getByRole('button',{name:label,exact:true}).waitFor();
   assert.equal(new URL(page.url()).pathname,'/app/');
   assert.equal(new URL(page.url()).searchParams.get('task_id'),id);
  }
 }
 assert.deepEqual(errors,[]);assert.deepEqual(writes,[]);assert.deepEqual(missingAssets,[]);
 console.log('All three entrypoints: task/report/confirmation/legacy deep links render without writes or page errors.');
} finally {await context.close();await browser.close();}
