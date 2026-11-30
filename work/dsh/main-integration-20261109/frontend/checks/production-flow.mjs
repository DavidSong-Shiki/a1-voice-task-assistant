/**
 * Exercise workbench task acceptance, progress, submissions, and replies at a supplied base URL.
 * Playwright uses caller-provided synthetic task IDs and a synthetic attachment.
 * This check performs API writes; acknowledgement recovery must not send a second POST.
 */
import {chromium} from '/Users/shiki/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.mjs';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
const [base,task,report,confirmation,legacy]=process.argv.slice(2);
const browser=process.env.A1_BROWSER_CDP?await chromium.connectOverCDP(process.env.A1_BROWSER_CDP):await chromium.launch({channel:'chrome',headless:true});
const context=await browser.newContext({viewport:{width:390,height:844}});
const page=await context.newPage();const errors=[];
page.on('pageerror',/** Collect page errors so the check fails on unexpected browser exceptions. */e=>errors.push(e.message));
try{
 await page.goto(base+'/app/');
 await page.getByRole('heading',{name:'工作概览',exact:true}).waitFor();
 await page.goto(base+'/app/?task_id='+task);
 let ackPosts=0;await page.route('**/api/v1/employee/tasks/'+task+'/ack',/** Commit the intercepted request and drop its response to exercise read-only recovery. */async route=>{ackPosts++;await route.fetch();await route.abort('failed');});
 await page.getByRole('button',{name:'接受任务',exact:true}).click();
 await page.getByRole('button',{name:'核对原提交',exact:true}).click();
 assert.equal(ackPosts,1);
 await page.getByRole('button',{name:'更新进度',exact:true}).click();
 await page.getByRole('textbox',{name:'本次进度说明',exact:true}).fill('浏览器真实接口合成进度');
 await page.getByRole('slider',{name:'完成进度',exact:true}).fill('45');
 await page.getByRole('button',{name:'保存进度',exact:true}).click();
 await page.getByText('浏览器真实接口合成进度',{exact:true}).waitFor();
 await page.getByRole('button',{name:'提交成果',exact:true}).click();
 await page.getByRole('textbox',{name:'本次进度说明',exact:true}).fill('已核对合成结果');
 await page.getByRole('textbox',{name:'成果说明',exact:true}).fill('合成结果文件见附件');
 await page.getByLabel('添加附件',{exact:true}).setInputFiles({name:'result.txt',mimeType:'text/plain',buffer:Buffer.from('isolated acceptance result')});
 await page.getByText(/KB · 已上传/).waitFor();
 await page.getByRole('button',{name:'提交成果',exact:true}).last().click();
 await page.getByText('已提交，等待验收',{exact:true}).waitFor();
 await page.goto(base+'/app/?task_id='+report);
 await page.getByRole('button',{name:'填写汇报',exact:true}).click();
 await page.getByRole('textbox',{name:'回复内容',exact:true}).fill('已完成合成核对');
 await page.getByRole('textbox',{name:'汇报结果',exact:true}).fill('合成汇报结果');
 await page.getByRole('button',{name:'提交汇报',exact:true}).click();
 await page.getByText('此事项已处理，可在下方查看记录。',{exact:true}).waitFor();
 await page.goto(base+'/app/?task_id='+confirmation);
 await page.getByRole('button',{name:'填写确认',exact:true}).click();
 await page.getByRole('textbox',{name:'回复内容',exact:true}).fill('合成核实完成');
 await page.getByRole('combobox',{name:'确认结果',exact:true}).selectOption('confirmed');
 await page.getByRole('button',{name:'提交确认',exact:true}).click();
 await page.getByText('此事项已处理，可在下方查看记录。',{exact:true}).waitFor();
 await page.goto(base+'/app/?task_id='+legacy);
 await page.getByRole('button',{name:'填写确认',exact:true}).click();
 await page.getByRole('textbox',{name:'回复内容',exact:true}).fill('兼容历史事项');
 await page.getByRole('combobox',{name:'确认结果',exact:true}).selectOption('unconfirmed');
 await page.getByRole('button',{name:'提交确认',exact:true}).click();
 await page.getByText('历史格式回复：无法核实',{exact:true}).waitFor();
 await page.goto(base+'/app/#page=messages');
 await page.getByRole('heading',{name:'任务消息收件箱',exact:true}).waitFor();
 await page.getByRole('tab',{name:/^待我处理/}).waitFor();
 await page.getByRole('tab',{name:/^我发出的/}).waitFor();
 await page.getByRole('navigation',{name:'主要导航',exact:true}).getByRole('link',{name:'更多',exact:true}).click();
 await page.locator('.unified-profile > .profile-disclosure').click();
 await page.getByText('当前授权资料',{exact:true}).waitFor();
 await page.getByRole('button',{name:/本人外部通知状态/}).click();
 await page.getByText('平台接受不等于送达、锁屏显示或已读。',{exact:true}).first().waitFor();
 await page.getByRole('button',{name:'返回任务消息',exact:true}).click();
 await page.locator('.unified-profile').waitFor();
 await page.getByRole('navigation',{name:'主要导航',exact:true}).getByRole('link',{name:'任务',exact:true}).click();
 await page.getByRole('heading',{name:'所有任务',exact:true}).waitFor();
 for(const width of [320,390,640,1440]){await page.setViewportSize({width,height:844});const overflow=await page.evaluate(/** Return whether document width exceeds the viewport tolerance. */()=>document.documentElement.scrollWidth>innerWidth+1);assert.equal(overflow,false,'overflow '+width);}

 assert.deepEqual(errors,[]);
 await fs.mkdir(frontendEvidence(),{recursive:true});
 await page.locator('.formal-task-row').first().waitFor();
 await page.screenshot({path:frontendEvidence()+'/tasks-desktop.png',animations:'disabled'});
 await page.setViewportSize({width:390,height:844});
 await page.reload();await page.locator('.formal-task-row').first().waitFor();
 assert.equal(await page.locator('header.topbar').count(),1);
 await page.screenshot({path:frontendEvidence()+'/tasks-mobile.png',animations:'disabled'});
 console.log('Real backend isolated browser workflow passed');
}catch(e){console.error('PAGE',await page.locator('body').innerText());console.error('ERRORS',errors);throw e;}finally{await context.close();await browser.close();}
/** Return the configured evidence directory or the frontend default. */
function frontendEvidence(){return process.env.A1_BROWSER_EVIDENCE||fileURLToPath(new URL('../evidence-production',import.meta.url));}
