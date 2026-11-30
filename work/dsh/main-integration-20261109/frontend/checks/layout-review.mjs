/**
 * Check task filter alignment and collapsible task/member search in the local preview.
 * Playwright samples narrow, mobile, tablet, and desktop layouts with synthetic data.
 * Filter widths must agree and the page must not overflow horizontally.
 */
import{chromium}from'/Users/shiki/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.mjs';
import assert from'node:assert/strict';
import{writeFile}from'node:fs/promises';
const b=await chromium.launch({channel:'chrome',headless:true}),p=await b.newPage();const errors=[],results=[];p.on('pageerror',/** Collect page errors so the check fails on unexpected browser exceptions. */e=>errors.push(e.message));
for(const width of [320,390,640,1440]){
 await p.setViewportSize({width,height:width===640?645:844});await p.goto('http://127.0.0.1:5196/leader/#page=tasks');await p.locator('.unified-scope').waitFor();
 assert.equal(await p.locator('header .global-search,.local-preview-label').count(),0);
 const a=await p.locator('.unified-scope').boundingBox(),c=await p.locator('.status-cards').boundingBox();assert.ok(Math.abs(a.width-c.width)<2);
 assert.ok(await p.evaluate(/** Return whether document width fits the viewport within the asserted tolerance. */()=>document.documentElement.scrollWidth<=innerWidth+1));
 await p.getByRole('button',{name:'我收到的',exact:true}).click();await p.getByRole('button',{name:'搜索',exact:true}).click();await p.getByRole('textbox',{name:'搜索姓名任务或编号'}).fill('核对');await p.getByRole('button',{name:/收起搜索/}).click();
 await p.waitForTimeout(400);
 results.push({width,scopeWidth:a.width,cardsWidth:c.width});
 if(width===390)await p.screenshot({path:'evidence/review-tasks.png'});
 await p.goto('http://127.0.0.1:5196/leader/?review=people'+width+'#page=people');await p.getByRole('button',{name:'查找成员',exact:true}).waitFor();assert.equal(await p.getByRole('textbox',{name:'搜索员工姓名'}).count(),0);await p.getByRole('button',{name:'查找成员',exact:true}).click();await p.getByRole('textbox',{name:'搜索员工姓名'}).fill('本地');await p.getByRole('button',{name:/收起查找/}).click();if(width===390)await p.screenshot({path:'evidence/review-people.png'});
}
assert.deepEqual(errors,[]);await writeFile('evidence/layout-review.json',JSON.stringify({results,errors},null,2));await b.close();console.log(JSON.stringify(results));
