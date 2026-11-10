import {createServer} from 'vite';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {mkdir,writeFile} from 'node:fs/promises';
import assert from 'node:assert/strict';

const playwright=await import(process.env.A1_PLAYWRIGHT_ENTRY?pathToFileURL(process.env.A1_PLAYWRIGHT_ENTRY):'playwright');
const before=process.argv.includes('--baseline');
const server=await createServer({server:{host:'127.0.0.1',port:0,fs:{allow:[resolve('..')]}}});
await server.listen();
const url=`http://127.0.0.1:${server.httpServer.address().port}/checks/recording-gesture.html${before?'?baseline=1':''}`;
const browser=await playwright.chromium.launch({channel:'chrome',headless:true});
try{
  const context=await browser.newContext({viewport:{width:390,height:844},hasTouch:true,isMobile:true,reducedMotion:'reduce'});
  const page=await context.newPage();
  page.setDefaultTimeout(5000);
  await page.addInitScript(()=>{
    window.mockRecording={stopped:0,pending:[]};
    Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:()=>new Promise((resolve,reject)=>window.mockRecording.pending.push({resolve,reject}))});
    window.AudioContext=class {constructor(){throw Error('No audio hardware in this check');}};
    window.MediaRecorder=class {
      state='inactive';
      mimeType='audio/webm';
      start(){this.state='recording';}
      stop(){
        this.state='inactive';
        queueMicrotask(()=>{
          this.ondataavailable?.({data:new Blob(['synthetic'],{type:this.mimeType})});
          this.onstop?.();
        });
      }
    };
  });
  const businessRequests=[];
  page.on('request',request=>{if(request.url().includes('/api/')||request.method()!=='GET')businessRequests.push(request.url());});
  await page.goto(url);
  const scroller=page.locator('.main-scroll'),button=page.getByRole('button',{name:'按住说话'});
  await button.waitFor();
  await scroller.evaluate(node=>node.scrollTop=280);
  const snapshot=()=>page.evaluate(()=>{
    const rect=selector=>{
      const box=document.querySelector(selector).getBoundingClientRect();
      return [box.x,box.y,box.width,box.height];
    };
    return {dock:rect('.hold-dock'),nav:rect('.mobile-tabs'),scroll:document.querySelector('.main-scroll').scrollTop,
      documentScroll:window.scrollY,viewport:window.innerHeight};
  });
  const baseline=await snapshot();
  assert.equal(baseline.scroll,280);
  const touchAction=await button.evaluate(node=>getComputedStyle(node).touchAction);
  assert.equal(touchAction,before?'manipulation':'none');
  const center=async locator=>{
    const box=await locator.boundingBox();
    assert.ok(box);
    return {x:Math.round(box.x+box.width/2),y:Math.round(box.y+box.height/2)};
  };
  const origin=await center(button);
  const cdp=await context.newCDPSession(page);
  const touch=(type,point)=>cdp.send('Input.dispatchTouchEvent',{type,touchPoints:point?[{...point,id:1}]:[]});
  const pending=async()=>{
    await touch('touchStart',origin);
    await page.waitForFunction(()=>document.documentElement.classList.contains('formal-recording-lock')&&window.mockRecording.pending.length===1);
    await page.locator('.hold-overlay.visible').waitFor();
  };
  const permission=async grant=>page.evaluate(grant=>{
    const deferred=window.mockRecording.pending.shift();
    if(grant)deferred.resolve({getTracks:()=>[{stop:()=>window.mockRecording.stopped++}]});
    else deferred.reject(new DOMException('Synthetic denial','NotAllowedError'));
  },grant);
  const released=async()=>{
    await page.waitForFunction(()=>!document.documentElement.classList.contains('formal-recording-lock'));
    assert.deepEqual(await snapshot(),baseline);
    assert.equal(await scroller.evaluate(node=>getComputedStyle(node).overflowY),'auto');
  };
  const target=page.getByRole('button',{name:'取消本次录音'});
  async function moveIntoCircle(){
    const position=await center(target);
    await touch('touchMove',{x:origin.x,y:Math.round((origin.y+position.y)/2)});
    await touch('touchMove',position);
    await page.getByText('松开取消本次录音',{exact:true}).waitFor();
  }
  await mkdir('evidence-recording-swipe',{recursive:true});

  if(before){
    await touch('touchStart',origin);
    await page.locator('.hold-overlay.visible').waitFor();
    const layers=await page.evaluate(()=>{
      const nav=document.querySelector('.mobile-tabs'),overlay=document.querySelector('.hold-overlay');
      return {nav:getComputedStyle(nav).zIndex,overlay:getComputedStyle(overlay).zIndex};
    });
    assert.equal(layers.nav,'auto');assert.equal(layers.overlay,'40');
    await page.screenshot({path:'evidence-recording-swipe/baseline-pending.png',animations:'disabled'});
    await page.setViewportSize({width:390,height:806});
    const resized=await snapshot();
    assert.equal(resized.dock[1]-baseline.dock[1],-38);
    assert.equal(resized.nav[1]-baseline.nav[1],-38);
    await touch('touchEnd');
    assert.deepEqual(businessRequests,[]);
    const evidence={baseline,resized,touchAction,layers,businessRequests:0,simulatedHostViewportChange:true};
    await writeFile('evidence-recording-swipe/baseline.json',JSON.stringify(evidence,null,2)+'\n');
    console.log(JSON.stringify(evidence,null,2));
  }else{
  // A real browser touch enters the cancel target while permission is pending.
  await pending();
  await moveIntoCircle();
  assert.deepEqual(await snapshot(),baseline);
  assert.ok(await page.evaluate(()=>{
    const nav=document.querySelector('.mobile-tabs'),overlay=document.querySelector('.hold-overlay');
    return Number(getComputedStyle(nav).zIndex)>Number(getComputedStyle(overlay).zIndex);
  }));
  await page.screenshot({path:'evidence-recording-swipe/pending-cancel.png',animations:'disabled'});
  // Simulate a host viewport change during the gesture. The shell does not reflow.
  await page.setViewportSize({width:390,height:806});
  const resized=await snapshot();
  assert.equal(resized.viewport,806);
  assert.deepEqual(resized.dock,baseline.dock);
  assert.deepEqual(resized.nav,baseline.nav);
  await page.setViewportSize({width:390,height:844});
  await scroller.evaluate(node=>node.scrollTop=380);
  await touch('touchEnd');
  await released();
  await permission(true);
  await page.waitForFunction(()=>window.mockRecording.stopped===1);
  assert.equal(await page.locator('.app').getAttribute('data-captures'),'0');

  await pending();
  await permission(true);
  await page.locator('.hold-button.is-recording').waitFor();
  await moveIntoCircle();
  assert.deepEqual(await snapshot(),baseline);
  await touch('touchEnd');
  await released();
  assert.equal(await page.locator('.app').getAttribute('data-captures'),'0');

  await pending();
  await permission(true);
  await page.locator('.hold-button.is-recording').waitFor();
  await moveIntoCircle();
  await touch('touchMove',origin);
  await page.waitForFunction(()=>!document.querySelector('.hold-overlay').classList.contains('cancel'));
  assert.deepEqual(await snapshot(),baseline);
  await touch('touchEnd');
  await released();
  await page.waitForFunction(()=>document.querySelector('.app').dataset.captures==='1');
  assert.equal(await page.locator('.app').getAttribute('data-last-type'),'audio/webm');

  await pending();
  await permission(false);
  await released();
  await touch('touchEnd');

  await pending();
  await touch('touchCancel');
  await released();
  await permission(true);
  await page.waitForFunction(()=>window.mockRecording.stopped===4);
  assert.equal(await page.locator('.app').getAttribute('data-captures'),'1');

  const ordinaryScroll=await scroller.boundingBox();
  const scrollPoint={x:Math.round(ordinaryScroll.x+24),y:Math.round(ordinaryScroll.y+ordinaryScroll.height/2)};
  assert.equal(await page.evaluate(({x,y})=>!!document.elementFromPoint(x,y)?.closest('.main-scroll'),scrollPoint),true);
  await cdp.send('Input.synthesizeScrollGesture',{...scrollPoint,yDistance:-140,speed:450,gestureSourceType:'touch'});
  await page.waitForFunction(()=>document.querySelector('.main-scroll').scrollTop>280);
  assert.deepEqual(businessRequests,[]);
  const evidence={baseline,resized,pendingAndActiveCancel:true,normalReleaseSyntheticCallbacks:1,
    permissionDeniedAndPointerCancelRestoreScroll:true,scrollingRestored:true,businessRequests:0,
    device:'Chrome mobile emulation, trusted CDP touch and synthetic permission/recorder'};
  await writeFile('evidence-recording-swipe/results.json',JSON.stringify(evidence,null,2)+'\n');
  console.log(JSON.stringify(evidence,null,2));
  }
}finally{await browser.close();await server.close();}
