/**
 * Check search visibility and task scope selection across local preview pages and widths.
 * Playwright samples ten pages at four viewport sizes and captures mobile task evidence.
 * Search placement must match the page contract without horizontal overflow or page errors.
 */
import{chromium}from'/Users/shiki/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.mjs';
import assert from'node:assert/strict';
const b=await chromium.launch({channel:'chrome',headless:true}),p=await b.newPage();let errors=[];p.on('pageerror',/** Collect page errors so the check fails on unexpected browser exceptions. */e=>errors.push(e.message));
for(const width of [390,640,320,1440]){await p.setViewportSize({width,height:844});for(const tab of ['overview','tasks','people','messages','more','records','drafts','history','attention','notifications']){await p.goto('http://127.0.0.1:5196/leader/?check='+width+tab+'#page='+tab);await p.locator('.page-title').waitFor();if(tab==='people')await p.getByLabel('搜索员工姓名').waitFor();assert.equal(await p.locator('input[name="task-search"]:visible,input[name="employee-search"]:visible').count(),tab==='overview'?0:1,tab);assert.ok(await p.evaluate(/** Return whether document width fits the viewport within the asserted tolerance. */()=>document.documentElement.scrollWidth<=innerWidth+1));if(tab==='tasks'){await p.getByRole('button',{name:'我收到的',exact:true}).click();assert.equal(await p.getByRole('button',{name:'我收到的',exact:true}).getAttribute('aria-pressed'),'true');if(width===390)await p.screenshot({path:'evidence/search-restored-tasks.png'});}}}assert.deepEqual(errors,[]);await b.close();console.log('40 page/viewport checks passed; no page errors');
