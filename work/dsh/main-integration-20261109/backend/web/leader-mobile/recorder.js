// Local-only audio intake. No microphone permission is requested before a user click.
const DB_NAME = 'a1-leader-local-audio-v1';
const STORE = 'drafts';
const MAX_BYTES = 20 * 1024 * 1024;

function openDrafts(dbName) {
  return new Promise((resolve, reject) => {
    if (!globalThis.indexedDB) return reject(new Error('此浏览器不支持本地草稿存储'));
    const req = indexedDB.open(dbName, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE, { keyPath: 'draftId' });
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
    req.onblocked = () => reject(new Error('草稿库被其他页面占用，请关闭其他录音页面后重试'));
  });
}
async function draftOperation(method, value, dbName) {
  const db = await openDrafts(dbName);
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE, method === 'getAll' ? 'readonly' : 'readwrite');
      const request = tx.objectStore(STORE)[method](...(value === undefined ? [] : [value]));
      let result;
      request.onsuccess = () => { result = request.result; };
      tx.oncomplete = () => resolve(result);
      tx.onerror = tx.onabort = () => reject(tx.error || request.error || new Error('草稿保存失败'));
    });
  } finally { db.close(); }
}
function id() { return globalThis.crypto?.randomUUID?.() || `audio-${Date.now()}-${Math.random().toString(36).slice(2)}`; }
function durationLabel(ms) {
  const s = Math.floor(ms / 1000);
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
}

/** onAudio is awaited. A rejection keeps the draft available for explicit retry.
 * IndexedDB is origin-local, not an identity boundary: mount only after login,
 * pass server-resolved ownerId (or draftScope=organization:user), destroy on logout,
 * and use a dedicated origin for each local trial. This partitions the UI only;
 * same-origin scripts and local browser users can still access IndexedDB.
 */
export function mountRecorder(container, { onAudio, onError, ownerId, localOnly=false, manualOnly=false, disableCapture=false, fileOnly=false, onStatus, deferCaptureDraft=false, getCaptureContext, validationNotice, draftScope = 'local-trial' } = {}) {
  if (!container?.appendChild) throw new TypeError('需要提供录音组件容器');
  // Integration must pass server-resolved organization + user ID, never a token.
  const scope = ownerId ? `owner:${ownerId}` : `scope:${draftScope}`;
  const dbName = `${DB_NAME}:${encodeURIComponent(scope)}`;
  const draftsOp = (method, value) => draftOperation(method, value, dbName);
  const root = document.createElement('section');
  root.className = 'recorder';
  root.setAttribute('aria-label', '独立录音与本地草稿');
  root.innerHTML = `
    <h2>独立录音</h2>
    <p class="recorder__notice">录音先保存为本机草稿，点击使用后交给本地服务。转写能力与处理结果请查看下方状态。录音只在点击后开始。</p>
    <p class="recorder__status" role="status" aria-live="polite"></p>
    <p class="recorder__clock" aria-label="有效录音时长">00:00</p>
    <div class="recorder__controls">
      <button type="button" data-action="start">开始录音</button>
      <button type="button" data-action="pause" disabled>暂停</button>
      <button type="button" data-action="stop" disabled>结束录音</button>
      <button type="button" data-action="rerecord" disabled>保留草稿并重录</button>
    </div>
    <label class="recorder__upload">上传已有音频（最多20 MiB）<input type="file" accept="audio/*,.webm,.m4a,.mp3,.wav,.ogg,.mp4" /></label>
    <p class="recorder__name"></p>
    <audio class="recorder__player" controls preload="metadata" hidden></audio>
    <button type="button" data-action="deliver" disabled>使用此音频</button>
    <p class="recorder__error" role="alert" hidden></p>
    <h3>本机草稿</h3>
    <p class="recorder__privacy">音频保存在本浏览器中；共享设备请在使用后逐项删除。刷新可恢复已保存片段，浏览器清理数据会丢失草稿。锁屏或后台录音尚未真机验证。</p>
    <button type="button" data-action="refresh">重新读取草稿</button>
    <ul class="recorder__drafts"></ul>`;
  let disclosureToggle=null,disclosureAnimation=null,disclosureExpanded=false;
  if(disableCapture){
    root.id='audio-intake-'+id();root.hidden=true;root.setAttribute('aria-hidden','true');
    disclosureToggle=document.createElement('button');disclosureToggle.type='button';disclosureToggle.className='recorder-intake-toggle secondary';disclosureToggle.textContent='本机草稿与音频上传';disclosureToggle.setAttribute('aria-controls',root.id);disclosureToggle.setAttribute('aria-expanded','false');
    disclosureToggle.onclick=()=>{disclosureExpanded=!disclosureExpanded;disclosureAnimation?.cancel();disclosureToggle.setAttribute('aria-expanded',String(disclosureExpanded));root.setAttribute('aria-hidden',String(!disclosureExpanded));root.inert=!disclosureExpanded;const reduce=globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches;if(disclosureExpanded){root.hidden=false;if(root.animate&&!reduce){root.style.overflow='hidden';disclosureAnimation=root.animate([{height:'0px',opacity:0},{height:root.scrollHeight+'px',opacity:1}],{duration:180,easing:'ease-out'});disclosureAnimation.onfinish=()=>{root.style.overflow='';};}}else if(root.animate&&!reduce){root.style.overflow='hidden';disclosureAnimation=root.animate([{height:root.scrollHeight+'px',opacity:1},{height:'0px',opacity:0}],{duration:160,easing:'ease-in'});disclosureAnimation.onfinish=()=>{if(!disclosureExpanded)root.hidden=true;root.style.overflow='';};}else root.hidden=true;};
    container.appendChild(disclosureToggle);
  }
  container.appendChild(root);
  const $ = selector => root.querySelector(selector);
  const button = action => $(`[data-action="${action}"]`);
  if(disableCapture){$('.recorder__controls').hidden=true;$('h2').hidden=true;$('h2').textContent='本机草稿与音频上传';$('.recorder__notice').textContent='底部按住录音是唯一麦克风入口；这里可恢复本机草稿、试听或上传已有音频。';}
  if(localOnly){$('.recorder__notice').textContent='仅保存在当前浏览器的本机草稿，可试听和恢复；不会上传到服务器或转写提供方。录音只在点击后开始。';button('deliver').hidden=true;$('.recorder__upload').firstChild.textContent='选择本机音频（仅保存到浏览器，最多20 MiB）';}
  if(manualOnly&&!localOnly){$('.recorder__notice').textContent='录音先存本机草稿，点击保存后上传到本人服务，可试听并关联人工文字；不会发送到转写提供方。';button('deliver').textContent='保存到本人服务';}
  if(disableCapture)$('.recorder__notice').textContent=fileOnly?'可选择已有音频文件或恢复本机草稿。':'底部按住录音是唯一麦克风入口；这里可恢复本机草稿、试听或上传已有音频。';
  if(validationNotice){const boundary=document.createElement('p');boundary.className='recorder__privacy';boundary.textContent=validationNotice;$('.recorder__upload').before(boundary);}
  const status = $('.recorder__status'), error = $('.recorder__error');
  const player = $('audio'), input = $('input'), list = $('ul');
  let alive = true, phase = 'idle', recorder = null, stream = null, current = null;
  let chunks = [], elapsed = 0, since = 0, timer = null, objectURL = null, saveChain = Promise.resolve();
  let loadingDrafts = false,captureCompletion=null,captureSession=null,captureGeneration=0;
  const message = value => { if (alive){status.textContent = value;onStatus?.(value);} };
  function fail(value) {
    if (!alive) return;
    const err = value instanceof Error ? value : new Error(String(value));
    error.textContent = err.message; error.hidden = false;
    try { onError?.(err); } catch { /* An integration error must not lose audio. */ }
  }
  function clearError() { error.hidden = true; error.textContent = ''; }
  const activeMs = () => elapsed + (phase === 'recording' ? performance.now() - since : 0);
  function controls() {
    if (!alive) return;
    const busy = ['requesting', 'recording', 'paused', 'stopping', 'delivering', 'loading'].includes(phase);
    button('start').disabled = disableCapture || busy;
    button('rerecord').disabled = disableCapture || busy || !current;
    button('pause').disabled = disableCapture || !['recording', 'paused'].includes(phase);
    button('pause').textContent = phase === 'paused' ? '继续' : '暂停';
    button('stop').disabled = disableCapture || !['recording', 'paused'].includes(phase);
    button('deliver').disabled = localOnly || busy || !current?.blob?.size;
    input.disabled = busy;
    button('refresh').disabled = busy || loadingDrafts;
    for (const item of list.querySelectorAll('button')) item.disabled = busy;
    $('.recorder__clock').textContent = durationLabel(activeMs());
  }
  let captureProbe=null;
  function watchCapture(source,device,report){
    if(!report)return null;
    const tracks=source.getAudioTracks?.()||source.getTracks();
    const listeners=[];
    const emit=(event,extra={})=>{
      try{
        report(event,{recorder_state:device.state,tracks:tracks.map(track=>({
          enabled:typeof track.enabled==='boolean'?track.enabled:null,
          muted:typeof track.muted==='boolean'?track.muted:null,ready_state:track.readyState||'unknown'
        })),...extra});
      }catch{}
    };
    for(const [index,track] of tracks.entries())for(const type of ['mute','unmute','ended']){
      const listener=()=>emit('track_'+type,{track:index});
      track.addEventListener?.(type,listener);
      listeners.push([track,type,listener]);
    }
    return {emit,close(){for(const [track,type,listener] of listeners){try{track.removeEventListener?.(type,listener);}catch{}}}};
  }
  function release() {
    if (timer) clearInterval(timer);
    timer = null;
    const probe=captureProbe;
    captureProbe=null;
    probe?.emit('capture_stream_releasing');
    stream?.getTracks().forEach(track => track.stop());
    probe?.emit('capture_stream_released');
    probe?.close();
    stream = null;
  }
  function preview(draft) {
    if (!alive) return;
    if (objectURL) URL.revokeObjectURL(objectURL);
    objectURL = URL.createObjectURL(draft.blob);
    player.src = objectURL; player.hidden = false;
    $('.recorder__name').textContent = `${draft.name} · ${draft.durationMs ? durationLabel(draft.durationMs) : '时长以试听为准'}${draft.recipient_display?.name ? ' · 采集时预选：'+draft.recipient_display.name : ' · 未预选接收人'}`;
    $('.recorder__clock').textContent = durationLabel(draft.durationMs || 0);
  }
  function persist(snapshot) {
    // Serialize chunk snapshots so an earlier asynchronous save cannot overwrite the final one.
    const job = saveChain.catch(() => {}).then(() => draftsOp('put', snapshot));
    saveChain = job;
    return job;
  }
  async function refresh() {
    if (!alive || loadingDrafts) return;
    loadingDrafts = true; controls();
    try {
      const drafts = await draftsOp('getAll');
      if (!alive) return;
      list.replaceChildren();
      for (const draft of drafts.sort((a, b) => b.updatedAt - a.updatedAt)) {
        const li = document.createElement('li');
        const label = document.createElement('span');
        label.textContent = `${draft.name} · ${durationLabel(draft.durationMs || 0)} · ${draft.complete ? '可使用' : '中断片段，需试听确认'}${draft.delivered ? ' · 已交付（保留备份）' : ''}${draft.recipient_display?.name ? ' · 采集时预选：'+draft.recipient_display.name : ' · 未预选接收人'}`;
        const restore = document.createElement('button');
        restore.type = 'button'; restore.textContent = '恢复试听';
        restore.onclick = () => {
          if (!alive || !['idle', 'ready'].includes(phase)) return;
          current = draft; elapsed = draft.durationMs || 0; phase = 'ready';
          preview(draft); clearError(); message('草稿已恢复，请试听后再使用。中断片段可能不完整。'); controls();
        };
        const remove = document.createElement('button');
        remove.type = 'button'; remove.textContent = '删除草稿';
        remove.onclick = async () => {
          if (!alive || !['idle', 'ready'].includes(phase)) return;
          if (!globalThis.confirm('永久删除此本机音频草稿？')) return;
          phase = 'loading'; controls();
          try {
            await saveChain.catch(() => {});
            await draftsOp('delete', draft.draftId);
            if (current?.draftId === draft.draftId) {
              current = null; player.pause(); player.removeAttribute('src'); player.hidden = true;
              if (objectURL) URL.revokeObjectURL(objectURL); objectURL = null;
              elapsed = 0; $('.recorder__name').textContent = '';
            }
            message('已删除本机草稿。');
          } catch (err) { fail(err); }
          finally { phase = current ? 'ready' : 'idle'; controls(); await refresh(); }
        };
        li.append(label, restore, remove); list.appendChild(li);
      }
      if (!drafts.length) { const li = document.createElement('li'); li.textContent = '暂无本机草稿'; list.appendChild(li); }
    } catch (err) { fail(new Error(`无法读取草稿：${err.message}。请使用“重新读取草稿”重试。`)); }
    finally { loadingDrafts = false; controls(); }
  }
  async function start(captureOptions={}) {
    if(disableCapture){fail(new Error('请使用底部按住录音；此处不提供第二个麦克风入口。'));return;}
    if (!alive || !['idle', 'ready'].includes(phase)) return;
    const captureToken=++captureGeneration;let completed=false;const complete=(...args)=>{if(completed)return;completed=true;return captureOptions.onComplete?.(...args);};captureCompletion=complete;
    clearError(); phase = 'requesting'; player.pause(); controls();
    message('正在请求麦克风权限…');
    let candidate;
    try {
      const context = structuredClone(getCaptureContext?.() || {});
      if (!globalThis.isSecureContext || !navigator.mediaDevices?.getUserMedia) throw new Error('录音需要 HTTPS 或 localhost 安全页面；可先上传已有音频。');
      if (!globalThis.MediaRecorder) throw new Error('此浏览器不支持录音，可上传已有音频。');
      candidate = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!alive || captureToken!==captureGeneration || captureOptions.shouldStart?.()===false) { candidate.getTracks().forEach(track => track.stop());if(alive){phase=current?'ready':'idle';message('已松开，未开始录音。');}return; }
      stream = candidate;
      const mimeType = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/ogg;codecs=opus'].find(t => MediaRecorder.isTypeSupported?.(t));
      recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
      chunks = []; elapsed = 0;
      const session = { ...context, draftId: id(), name: `录音-${new Date().toISOString().replace(/[:.]/g, '-')}.${recorder.mimeType.includes('mp4') ? 'm4a' : recorder.mimeType.includes('ogg') ? 'ogg' : 'webm'}`, mimeType: recorder.mimeType || mimeType || 'audio/webm', durationMs: 0, complete: false };
      captureSession=session;current = null;
      const deviceRecorder = recorder;
      let probe;
      try{probe=watchCapture(stream,deviceRecorder,captureOptions.onDiagnostic);}catch{}
      captureProbe=probe;
      probe?.emit('capture_stream_open',{mime_type:session.mimeType});
      let receivedBytes=0;
      deviceRecorder.ondataavailable = event => {
        if (session.cancelled || !event.data?.size) return;
        chunks.push(event.data);
        if(probe){receivedBytes+=event.data.size;probe.emit('chunk',{count:chunks.length,bytes:receivedBytes});}
        const blob = new Blob(chunks, { type: session.mimeType });
        session.blob = blob; session.durationMs = Math.round(activeMs()); session.updatedAt = Date.now();
        if (blob.size > MAX_BYTES) {
          fail(new Error('录音已达到20 MiB上限，正在结束并保留草稿。'));
          if (['recording', 'paused'].includes(phase)) stop();
        }
        if(!deferCaptureDraft)persist({ ...session }).catch(err => fail(new Error(`音频仍在当前页，草稿未保存：${err.message}。请勿刷新，${localOnly?'当前音频仅在本页，尚未持久保存':'可结束后重试交付'}。`)));
      };
      deviceRecorder.onstop = async () => {
        probe?.emit('recorder_stop');
        // Devices can end recording without the stop button (unplug/background interruption).
        if (['recording', 'paused'].includes(phase)) { elapsed = activeMs(); phase = 'stopping'; controls(); }
        release();
        if(session.cancelled){chunks=[];current=null;captureSession=null;elapsed=0;if(alive){phase='idle';controls();message('已取消本次录音，未保存、未上传。');await complete(null,{saved:false,cancelled:true});}return;}
        if (!chunks.length) { phase = 'idle'; fail(new Error('未捕获到音频，请重新录音或上传文件。')); controls();await complete(null,{saved:false});return; }
        session.blob = new Blob(chunks, { type: session.mimeType });
        probe?.emit('final_blob',{bytes:session.blob.size,mime_type:session.blob.type});
        session.durationMs = Math.round(elapsed); session.complete = true; session.updatedAt = Date.now();
        current = { ...session };
        let finalSaved=true;try { await persist(current); }
        catch (err) { finalSaved=false;fail(new Error(`本机草稿保存失败：${err.message}。请勿关闭此页，${localOnly?'音频仍可试听但未持久保存':'仍可试听和重试交付'}。`)); }
        if(session.cancelled){await saveChain.catch(()=>{});try{await draftsOp('delete',session.draftId);}catch(err){fail(new Error('取消片段清理未完成，请重新读取草稿后删除此片段。'));}chunks=[];current=null;captureSession=null;elapsed=0;if(alive){phase='idle';controls();message('已取消本次录音，未上传。');await complete(null,{saved:false,cancelled:true});}return;}
        captureSession=null;
        if (!alive) return;
        phase = 'ready'; preview(current); controls(); message(localOnly?'录音已结束，仅保存在本机草稿；可试听，不会上传或自动转写。':manualOnly?'录音已结束，请试听后保存到本人服务；自动转写未开放。':'录音已结束。请试听后使用，再查看转写状态。'); await refresh();if(alive)await complete(current,{saved:finalSaved});
      };
      deviceRecorder.onerror = event => {
        probe?.emit('recorder_error');
        fail(new Error(`录音异常：${event.error?.message || '设备被中断'}。已保存片段可从草稿恢复。`));
        if (['recording', 'paused'].includes(phase)) stop();
      };
      deviceRecorder.start(1000);probe?.emit('recorder_start');captureOptions.onStream?.(stream); since = performance.now(); phase = 'recording';
      timer = setInterval(() => { controls(); if (activeMs() >= 3600000) { message('已达到1小时录音上限，正在保存。'); stop(); } }, 250); message('正在录音 · 保持页面前台，结束后请试听。');
    } catch (err) {
      candidate?.getTracks().forEach(track => track.stop()); release(); phase = current ? 'ready' : 'idle';
      fail(new Error(err.name === 'NotAllowedError' ? '麦克风权限未获允许。请在浏览器设置中允许后重试，或上传已有音频。' : `无法开始录音：${err.message}`));
    } finally { controls(); }
  }
  function stop() {
    if (!alive || !['recording', 'paused'].includes(phase)) return;
    elapsed = activeMs(); phase = 'stopping'; controls(); message('正在结束并保存录音…');
    try { recorder.stop(); } catch (err) { release(); phase = 'idle'; fail(err); controls();Promise.resolve(captureCompletion?.(null,{saved:false})).catch(fail); }
  }
  function abortCapture(){
    captureGeneration++;
    if(captureSession)captureSession.cancelled=true;
    release();
    if(recorder&&recorder.state!=='inactive'){phase='stopping';try{recorder.stop();}catch{chunks=[];current=null;captureSession=null;phase=alive?'idle':'destroyed';controls();Promise.resolve(captureCompletion?.(null,{saved:false,cancelled:true})).catch(fail);}}
  }
  button('start').onclick = start;
  button('rerecord').onclick = start;
  button('pause').onclick = () => {
    if (phase === 'recording') {
      try { recorder.pause(); elapsed = activeMs(); phase = 'paused'; message('已暂停 · 结束可保存，继续可接着录音。'); }
      catch (err) { fail(new Error(`此设备暂停失败：${err.message}，请结束录音。`)); }
    } else if (phase === 'paused') {
      try { recorder.resume(); since = performance.now(); phase = 'recording'; message('正在录音 · 保持页面前台。'); }
      catch (err) { fail(err); }
    }
    controls();
  };
  button('stop').onclick = stop;
  button('refresh').onclick = refresh;
  input.onchange = async () => {
    const file = input.files?.[0]; input.value = '';
    if (!file || !alive || !['idle', 'ready'].includes(phase)) return;
    clearError();
    if (!file.size || file.size > MAX_BYTES) { fail(new Error('请选择非空且不超过20 MiB的音频文件。')); return; }
    if (!(file.type.startsWith('audio/') || /\.(webm|m4a|mp3|wav|ogg|mp4)$/i.test(file.name))) { fail(new Error('请选择支持的音频文件。')); return; }
    let context;try{context=structuredClone(getCaptureContext?.()||{});}catch(err){fail(err);return;}
    phase = 'loading'; controls();
    current = { ...context, draftId: id(), name: file.name, blob: file, mimeType: ({mp3:'audio/mpeg',wav:'audio/wav',m4a:'audio/mp4',mp4:'audio/mp4',webm:'audio/webm',ogg:'audio/ogg'})[file.name.split('.').pop().toLowerCase()] || file.type, durationMs: 0, complete: true, updatedAt: Date.now() };
    try { await persist(current); message(localOnly?'音频已保存为本机草稿，可试听；未保存到服务器。':manualOnly?'音频已保存为本机草稿，可试听后保存到本人服务。':'音频已保存为本机草稿。请试听后使用，再查看转写状态。'); }
    catch (err) { fail(new Error(`草稿保存失败：${err.message}。音频仍在本页，${localOnly?'请勿关闭或刷新':'请重试交付'}。`)); }
    finally { if (alive) { phase = 'ready'; elapsed = 0; preview(current); controls(); await refresh(); } }
  };
  button('deliver').onclick = async () => {
    if(localOnly)return;
    if (!alive || phase !== 'ready' || !current?.blob?.size) return;
    clearError(); phase = 'delivering'; controls(); const draft = { ...current };
    try {
      if (typeof onAudio !== 'function') throw new Error('音频接收流程尚未连接，草稿已保留。');
      // Retry local persistence before delivery; delivery may still succeed if storage is unavailable.
      let saved = true;
      try { await persist(draft); } catch (err) { saved = false; fail(new Error(`本机存储不可用：${err.message}。请保持页面打开。`)); }
      // Logout/remount can happen while local storage is pending.
      if (!alive) return false;
      await onAudio({ blob: draft.blob, name: draft.name, durationMs: draft.durationMs, mimeType: draft.mimeType, draftId: draft.draftId, recipient_selection: draft.recipient_selection, recipient_display: draft.recipient_display });
      draft.delivered = true; draft.updatedAt = Date.now(); current = draft;
      try { await persist(draft); } catch { saved = false; }
      message(saved ? (manualOnly?'音频已保存到本人服务；本机草稿保留，可关联人工文字，未自动转写。':'音频已交付本地接收流程；本机草稿仍保留。请查看转写状态，不代表转写已成功。') : '音频已交付，但本机草稿保存失败。请保持页面打开。');
      button('deliver').textContent = '再次使用此音频';return true;
    } catch (err) { fail(new Error(`音频交付失败：${err.message}。草稿仍保留，可点击重试。`)); button('deliver').textContent = '重试交付音频';return false; }
    finally { if (alive) { phase = 'ready'; controls(); await refresh(); } }
  };
  message(disableCapture?(fileOnly?'选择已有音频文件，或恢复本机草稿。':'使用底部按住录音，或在此上传已有音频与恢复草稿。'):'点击开始录音，或上传已有音频。'); controls(); refresh();
  return {startCapture:start,stopCapture:stop,abortCapture,deliver:()=>button('deliver').onclick(),destroy() {
    if (!alive) return;
    // Freeze the active time before stopping; final data events still persist after removal.
    elapsed = activeMs(); alive = false; phase = 'destroyed';
    if (recorder && recorder.state !== 'inactive') { try { recorder.stop(); } catch { /* release below */ } }
    release(); player.pause();
    if (objectURL) URL.revokeObjectURL(objectURL);
    disclosureAnimation?.cancel();disclosureToggle?.remove();root.remove();
    // A pending getUserMedia promise is handled in start() and releases its late stream.
  } };
}
