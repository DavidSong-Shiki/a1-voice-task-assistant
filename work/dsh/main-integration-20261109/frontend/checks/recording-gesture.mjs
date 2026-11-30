/**
 * Check hold-to-record gestures and scroll restoration with the isolated TSX harness.
 * Vite and Playwright use trusted CDP touches with fake permission and recorder services.
 * Cancelled or late permission results must not capture audio or issue business requests.
 */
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
  await page.addInitScript(/** Install deferred microphone permission and asynchronous recorder fakes before page load. */()=>{
    window.mockRecording={stopped:0,pending:[]};
    Object.defineProperty(navigator.mediaDevices,'getUserMedia',{value:/** Defer microphone permission until the test explicitly grants or rejects it. */()=>new Promise(/** Queue the microphone permission promise callbacks for explicit grant or denial. */(resolve,reject)=>window.mockRecording.pending.push({resolve,reject}))});
    window.AudioContext=/** Reject audio-analysis setup so the gesture check requires no audio hardware. */class {/** Reject audio hardware access in this isolated gesture check. */constructor(){throw Error('No audio hardware in this check');}};
    window.MediaRecorder=/** Model asynchronous recorder events with synthetic WebM bytes instead of microphone audio. */class {
      state='inactive';
      mimeType='audio/webm';
      /** Mark the synthetic recorder as recording without touching microphone hardware. */
      start(){this.state='recording';}
      /** Stop the fake recorder and asynchronously emit synthetic audio and completion events. */
      stop(){
        this.state='inactive';
        queueMicrotask(/** Emit synthetic audio bytes and the asynchronous recorder stop event. */()=>{
          this.ondataavailable?.({data:new Blob(['synthetic'],{type:this.mimeType})});
          this.onstop?.();
        });
      }
    };
  });
  const businessRequests=[];
  page.on('request',/** Record business requests so read-only navigation cannot silently mutate state. */request=>{if(request.url().includes('/api/')||request.method()!=='GET')businessRequests.push(request.url());});
  await page.goto(url);
  const scroller=page.locator('.main-scroll'),button=page.getByRole('button',{name:'按住说话'});
  await button.waitFor();
  await scroller.evaluate(/** Set a known scroll position before checking navigation or gesture restoration. */node=>node.scrollTop=280);
  const snapshot=/** Capture recorder dock, navigation, scroll, and viewport geometry for comparison. */()=>page.evaluate(/** Return recorder, navigation, scroll, and viewport geometry from the browser context. */()=>{
    const rect=/** Return the selected element bounds as x, y, width, and height. */selector=>{
      const box=document.querySelector(selector).getBoundingClientRect();
      return [box.x,box.y,box.width,box.height];
    };
    return {dock:rect('.hold-dock'),nav:rect('.mobile-tabs'),scroll:document.querySelector('.main-scroll').scrollTop,
      documentScroll:window.scrollY,viewport:window.innerHeight};
  });
  const baseline=await snapshot();
  assert.equal(baseline.scroll,280);
  const touchAction=await button.evaluate(/** Read the effective touch-action policy of the recorder button. */node=>getComputedStyle(node).touchAction);
  assert.equal(touchAction,before?'manipulation':'none');
  const center=/** Return the rounded center of a visible locator for trusted touch input. */async locator=>{
    const box=await locator.boundingBox();
    assert.ok(box);
    return {x:Math.round(box.x+box.width/2),y:Math.round(box.y+box.height/2)};
  };
  const origin=await center(button);
  const cdp=await context.newCDPSession(page);
  const touch=/** Dispatch a CDP touch event with the requested point, or no points on release. */(type,point)=>cdp.send('Input.dispatchTouchEvent',{type,touchPoints:point?[{...point,id:1}]:[]});
  const pending=/** Begin a hold gesture and wait for the pending permission lock and overlay. */async()=>{
    await touch('touchStart',origin);
    await page.waitForFunction(/** Wait until a pending microphone request has locked the recording surface. */()=>document.documentElement.classList.contains('formal-recording-lock')&&window.mockRecording.pending.length===1);
    await page.locator('.hold-overlay.visible').waitFor();
  };
  const permission=/** Resolve or reject the oldest synthetic microphone permission request. */async grant=>page.evaluate(/** Grant a synthetic stream or reject the queued permission request. */grant=>{
    const deferred=window.mockRecording.pending.shift();
    if(grant)deferred.resolve({getTracks:/** Return a fake track whose stop operation records resource cleanup. */()=>[{stop:/** Count release of a synthetic microphone track. */()=>window.mockRecording.stopped++}]});
    else deferred.reject(new DOMException('Synthetic denial','NotAllowedError'));
  },grant);
  const released=/** Wait for the recording lock to clear and assert original geometry and scroll behavior. */async()=>{
    await page.waitForFunction(/** Wait until the recorder has released its gesture scroll lock. */()=>!document.documentElement.classList.contains('formal-recording-lock'));
    assert.deepEqual(await snapshot(),baseline);
    assert.equal(await scroller.evaluate(/** Read the effective scroll policy after the gesture lock is released. */node=>getComputedStyle(node).overflowY),'auto');
  };
  const target=page.getByRole('button',{name:'取消本次录音'});
  /** Move the held touch into the cancel target and wait for cancellation feedback. */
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
    const layers=await page.evaluate(/** Read navigation and recorder overlay stacking levels for the historical baseline. */()=>{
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
  assert.ok(await page.evaluate(/** Compare navigation and recorder overlay stacking during the hold gesture. */()=>{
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
  await scroller.evaluate(/** Set a known scroll position before checking navigation or gesture restoration. */node=>node.scrollTop=380);
  await touch('touchEnd');
  await released();
  // Permission arrives after release here; its stream must be stopped without emitting a capture.
  await permission(true);
  await page.waitForFunction(/** Wait until late permission cleanup has stopped the expected synthetic tracks. */()=>window.mockRecording.stopped===1);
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
  await page.waitForFunction(/** Wait until moving back out of the cancel target restores normal release behavior. */()=>!document.querySelector('.hold-overlay').classList.contains('cancel'));
  assert.deepEqual(await snapshot(),baseline);
  await touch('touchEnd');
  await released();
  await page.waitForFunction(/** Wait for exactly one successful synthetic capture callback. */()=>document.querySelector('.app').dataset.captures==='1');
  assert.equal(await page.locator('.app').getAttribute('data-last-type'),'audio/webm');

  await pending();
  await permission(false);
  await released();
  await touch('touchEnd');

  await pending();
  await touch('touchCancel');
  await released();
  await permission(true);
  await page.waitForFunction(/** Wait until late permission cleanup has stopped the expected synthetic tracks. */()=>window.mockRecording.stopped===4);
  assert.equal(await page.locator('.app').getAttribute('data-captures'),'1');

  const ordinaryScroll=await scroller.boundingBox();
  const scrollPoint={x:Math.round(ordinaryScroll.x+24),y:Math.round(ordinaryScroll.y+ordinaryScroll.height/2)};
  assert.equal(await page.evaluate(/** Verify that the intended touch point hits the scrollable workspace. */({x,y})=>!!document.elementFromPoint(x,y)?.closest('.main-scroll'),scrollPoint),true);
  await cdp.send('Input.synthesizeScrollGesture',{...scrollPoint,yDistance:-140,speed:450,gestureSourceType:'touch'});
  await page.waitForFunction(/** Wait for ordinary touch scrolling to move the workspace beyond its restored baseline. */()=>document.querySelector('.main-scroll').scrollTop>280);
  assert.deepEqual(businessRequests,[]);
  const evidence={baseline,resized,pendingAndActiveCancel:true,normalReleaseSyntheticCallbacks:1,
    permissionDeniedAndPointerCancelRestoreScroll:true,scrollingRestored:true,businessRequests:0,
    device:'Chrome mobile emulation, trusted CDP touch and synthetic permission/recorder'};
  await writeFile('evidence-recording-swipe/results.json',JSON.stringify(evidence,null,2)+'\n');
  console.log(JSON.stringify(evidence,null,2));
  }
}finally{await browser.close();await server.close();}
