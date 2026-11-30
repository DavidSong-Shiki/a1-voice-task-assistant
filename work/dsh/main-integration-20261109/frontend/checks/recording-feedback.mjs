/**
 * Check recording guidance, editable drafts, permission failure copy, and mobile layouts.
 * Playwright intercepts recording routes with synthetic records and denied mutations.
 * A rejected save must preserve text and refreshing must never resubmit it.
 */
import {chromium} from '/Users/shiki/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.mjs';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
const [base]=process.argv.slice(2);
const browser=await chromium.launch({channel:'chrome',headless:true});
const page=await browser.newPage({viewport:{width:390,height:844}});
const errors=[];page.on('pageerror',/** Collect page errors so the check fails on unexpected browser exceptions. */e=>errors.push(e.message));
const id='88888888-8888-4888-8888-888888888888',path='/api/v1/leader/recordings/'+id;
const record={id,version:1,created_at:new Date().toISOString(),title:'录音交互检查',filename:'检查.wav',mime_type:'audio/wav',sha256:'a'.repeat(64),audio_url:path+'/audio',deleted:false,dispatch:{state:'not_dispatched'},instruction:null,transcript:{text:'让测试账号2明天下午完成项目报告。',completeness:'full',evidence_kind:'local_asr'},workflow:{state:'needs_attention',code:'DEADLINE_UNRESOLVED'}};
let writes=0;
await page.route('**/api/v1/leader/recordings**',/** Serve mutable recording fixtures for reads and reject mutations while counting attempted writes. */async route=>{
 const req=route.request(),url=new URL(req.url());
 if(req.method()!=='GET'){writes++;return route.fulfill({status:403,json:{detail:'DELEGATE_RECIPIENT_NOT_ALLOWED'}});}
 if(url.pathname===path)return route.fulfill({json:record});
 if(url.pathname.endsWith('/audio'))return route.fulfill({status:204});
 if(url.pathname==='/api/v1/leader/recordings')return route.fulfill({json:{items:[record],visibility:'active'}});
 return route.continue();
});
try{
 await page.goto(base+'/leader/#page=records');
 await page.getByText('录音交互检查',{exact:true}).first().click();
 await page.getByText('请补充截止时间',{exact:true}).waitFor();
 assert.equal(await page.getByRole('button',{name:'逐项继续处理',exact:true}).count(),0);
 const edit=page.getByRole('textbox',{name:'指令正文',exact:true});
 await page.locator('details.record-edit > summary').click();
 assert.equal(await edit.evaluate(/** Return the active element state used to verify keyboard focus. */e=>e===document.activeElement),true);
 await edit.fill('让测试账号2明天下班前完成项目报告。');
 await page.getByRole('button',{name:'保存并处理指令',exact:true}).click();
 await page.getByRole('alert').filter({hasText:'当前不能下派给该人员'}).waitFor();
 assert.equal(writes,1);
 assert.equal(await edit.inputValue(),'让测试账号2明天下班前完成项目报告。');
 await page.getByRole('button',{name:'放弃本机草稿',exact:true}).click();
 for(const [state,phase,label] of [['processing','queued','等待处理'],['processing','transcribing','正在转写录音'],['processing','extracting','正在识别人员、事项和时间'],['processing','applying','正在校验并处理指令'],['succeeded','complete','处理完成'],['unknown',null,'处理结果待核对'],['cancelled',null,'已取消下派']]){
  record.workflow={state,phase,code:state==='unknown'?'PROCESSING_INTERRUPTED_OR_DEADLINE':state==='cancelled'?'OWNER_CANCELLED_DISPATCH':null};
  await page.reload();await page.getByText('录音交互检查',{exact:true}).first().click();
  await page.locator('.record-detail-head .record-status').filter({hasText:label}).waitFor();
  if(state==='processing'||state==='unknown')assert.equal(await edit.isEditable(),false);
 }
 record.workflow={state:'needs_attention',code:'DEADLINE_UNRESOLVED'};
 await page.reload();await page.getByText('录音交互检查',{exact:true}).first().click();
 await page.locator('details.record-edit > summary').click();
 const out=new URL('../evidence-feedback/',import.meta.url);await fs.mkdir(out,{recursive:true});
 for(const theme of ['light','dark']){
  await page.emulateMedia({colorScheme:theme});await page.waitForTimeout(250);
  assert.ok(await page.locator('.recording-guidance > strong').evaluate(/** Return whether guidance text has enough rendered width. */e=>e.getBoundingClientRect().width>200));
  await page.screenshot({path:fileURLToPath(new URL(theme+'.png',out))});
 }
 for(const width of [320,390,640]){await page.setViewportSize({width,height:844});assert.equal(await page.evaluate(/** Return whether document width exceeds the viewport tolerance. */()=>document.documentElement.scrollWidth>innerWidth+1),false);}
 assert.equal(writes,1,'refresh never resubmits');assert.deepEqual(errors,[]);
 console.log('Deadline guidance, focus, 403 recovery, preserved draft, phases, read-only refresh and mobile widths passed');
}finally{await browser.close();}
