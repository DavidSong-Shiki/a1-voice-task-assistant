const ROOT = '/api/v1/leader';
const STATES = {queued:'等待处理',processing:'处理中',pending:'服务端确认尚未就绪',succeeded:'转写已存为待核对草稿',needs_review:'需要人工补充核对',failed:'转写失败，已停止',unknown:'结果未知，已停止',cancelled:'本地后续处理已停止',blocked:'处理受阻'};
const uid = () => globalThis.crypto?.randomUUID?.() || `asr-${Date.now()}-${Math.random().toString(36).slice(2)}`;
const storageKey = id => `a1-transcription-intent-v2:${id}`;

/** api(fullPath, body?) rejects with status/code/details/retryAfter, if available.
 * All refresh requests query local server records only. No automatic POST retries.
 */
export function mountTranscription(container, {api, onInput, onError} = {}) {
  if (!container?.appendChild || typeof api !== 'function') throw new TypeError('需要组件容器和api适配');
  const doc = container.ownerDocument || document;
  const make = (tag, text, cls) => { const n = doc.createElement(tag); if (text !== undefined) n.textContent = text; if (cls) n.className = cls; return n; };
  const root = make('section', undefined, 'transcription'); root.setAttribute('aria-label','音频转写');
  const title = make('h2','音频转写');
  const boundary = make('p', '真实转写能力尚未核实', 'transcription__boundary');
  const source = make('p', '', 'transcription__source');
  const state = make('p', '请先保存并选择录音', 'transcription__state'); state.setAttribute('role','status'); state.setAttribute('aria-live','polite');
  const detail = make('p', '', 'transcription__detail');
  const error = make('p', '', 'transcription__error'); error.setAttribute('role','alert'); error.hidden = true;
  const consentLabel = make('label', undefined, 'transcription__consent');
  const consent = make('input'); consent.type = 'checkbox';
  consentLabel.append(consent, make('span','我明确同意将当前这段录音上传至所示转写提供方，仅用于本次转写。'));
  const reviewLabel=make('label',undefined,'transcription__consent');
  const reviewConsent=make('input');reviewConsent.type='checkbox';
  reviewLabel.append(reviewConsent,make('span','我同意导入本次已取得的只读复核结果；不重传音频、不新增远端读取，原未知记录保留。'));
  const controls = make('div', undefined, 'transcription__controls');
  function button(text, fn) { const b = make('button', text); b.type='button'; b.onclick=fn; controls.append(b); return b; }
  const create = button('自动转写', () => write('create'));
  const refreshButton = button('查询本地转写状态', () => refresh());
  const cancel = button('停止本地后续处理', () => write('cancel'));
  const resume = button('继续查询同一远端对象（不重传）', () => write('resume-read'));
  const reviewButton=button('导入本次已取得的只读复核结果',()=>write('read-reviews'));
  const preview = button('查看并核对任务草稿', () => openInput());
  const fallback = make('p','可继续使用页面上的人工文字入口；自动转写结果仍须核对人员、部门与期限。转写完成不等于下派，实际状态以任务记录为准。','transcription__fallback');
  root.append(title,boundary,source,state,detail,error,consentLabel,reviewLabel,controls,fallback); container.appendChild(root);
  let alive=true, epoch=0, readSequence=0, recording=null, capability=null, job=null, jobs=[], loaded=false;
  let busy=false, querying=false, opening=false, intent=null, storageOK=true;
  const current = gen => alive && epoch === gen;
  function report(err) {
    if (!alive) return;
    const e = err instanceof Error ? err : new Error(String(err));
    error.textContent = e.message; error.hidden=false;
    try { Promise.resolve(onError?.(e)).catch(() => {}); } catch { /* Do not let the host error handler trigger another action. */ }
  }
  function clearError() { error.textContent=''; error.hidden=true; }
  function storeIntent(value) {
    intent=value;
    // A write intent must survive a page reload before any external-side-effect request.
    try {
      if (!globalThis.localStorage) throw Error('本机存储不可用');
      if (value) localStorage.setItem(storageKey(recording.id), JSON.stringify(value));
      else localStorage.removeItem(storageKey(recording.id));
      storageOK=true;
    } catch { storageOK=false; }
    return storageOK;
  }
  function fixture() { return capability?.mode==='synthetic_fixture' && capability?.provider==='synthetic_fixture'; }
  function live() { return capability?.mode==='live_dws' && capability?.provider==='dws_minutes'; }
  function trial() { return live() && capability?.trial_only===true && capability?.max_uploads===1; }
  function resumable() { return job?.state==='pending' && typeof job.remote?.task_uuid==='string' && job.remote.task_uuid.trim().length>0 && job.allowed_actions?.resume_read===true && job.retry?.allowed===true && job.retry?.kind==='read_only'; }
  function canReview(){const r=job?.read_review;return loaded&&job?.state==='unknown'&&r?.eligible===true&&r.parent_job_id===job.id&&r.consent_required===true&&r.receipt_verified===true&&r.transport==='supervisor_signed_receipt'&&r.max_reviews===1&&r.max_remote_reads===0&&!r.review_job_id&&Number.isFinite(Date.parse(r.expires_at))&&Date.now()<Date.parse(r.expires_at);}
  function canCreate() {
    return loaded && !job && !intent && storageOK && recording?.sha256 && recording?.byte_size>0 && Number.isInteger(recording?.version) && !recording?.input_id && capability?.enabled === true && capability?.configured === true &&
      (fixture() || (live() && (capability.verified === true || trial()) && capability.external_upload_enabled === true));
  }
  function consentRequired() { return live() || capability?.per_recording_consent_required === true; }
  function validJob(value) { return value && value.recording_id===recording?.id && typeof value.id==='string' && Number.isInteger(value.version); }
  function inputConsistent() { return !!job?.input?.id && job.input_id===job.input.id && (job.input.recording_id==null || job.input.recording_id===recording?.id); }
  function show() {
    if (!alive) return;
    const simulated = job ? job.provider?.mode==='synthetic_fixture' || job.transcript?.origin==='synthetic_fixture' : fixture();
    const verifiedLive = job ? job.provider?.mode==='live_dws' && job.provider?.verified===true : live() && capability?.verified===true;
    boundary.textContent = simulated ? '合成演练 · 非真实语音转写，不证明真实提供方接通' : verifiedLive ? '服务端标记提供方已验证；仅对明确同意的本段录音提交' : trial() ? '单样本真实试验 · 连接尚未完成验收；仅在明确同意后上传本段录音至已绑定账号' : '真实自动转写未接通或尚未实证；可使用人工文字回退';
    if (capability?.notice) boundary.textContent += `。当前能力配置提示：${capability.notice}`;
    const providerName = job?.provider?.name || capability?.provider;
    boundary.textContent = `提供方：${({dws_minutes:'钉钉听记',synthetic_fixture:'本地合成演练',not_configured:'未配置'})[providerName] || '未知提供方（尚未验证）'}。${boundary.textContent}`;
    boundary.className = simulated ? 'transcription__boundary transcription__synthetic' : 'transcription__boundary';
    source.textContent = recording ? `当前录音：${recording.filename || recording.title || recording.id} · ${recording.id}${job ? ` · 转写记录 ${job.id}` : ''}` : '';
    if (!recording) state.textContent='请先保存并选择录音';
    else if (intent) state.textContent='上次操作结果未确认：只查询本地记录，不自动重新上传或重发操作';
    else if (job) state.textContent=job.purpose==='read_review'&&job.state==='queued'?'等待本地签名复核凭据核验（不表示远端尚未就绪）':STATES[job.state] || '服务端状态无法识别，暂停写入操作';
    else state.textContent=loaded ? recording.input_id ? '当前录音已有输入草稿，请从原草稿入口查看' : '当前录音尚无转写记录' : '尚未完成本地能力与状态查询';
    const info=[];
    if (job) {
      info.push(`提供方：${job.provider?.name || 'unknown'} · 模式：${job.provider?.mode || 'unknown'}`);
      info.push(`阶段：${({upload:'上传',read:'读取转写',import:'导入待核对草稿'})[job.phase] || '未提供'}`);
      info.push(`来源：${job.transcript?.origin || 'unknown'} · ${job.transcript?.completeness==='full' ? '分页文本已完整读取，识别仍需核对' : '分页文本完整性未知'}`);
      if (job.source_chain) {
        const chain=job.source_chain;
        info.push(`上传来源链：${chain.provider || '未知提供方'} · 音频SHA：${chain.audio_sha256 || '未知'}`);
        info.push(chain.remote_id_origin==='upload_response' ? '远端ID来自上传响应（服务端记录）' : '远端ID来源未知，不能据此恢复');
        info.push(`上传结果：${({not_started:'尚未开始',complete:'上传完成',unknown:'未知，禁止重传'})[chain.upload_outcome] || '未知，禁止重传'} · 账号绑定：${chain.account_binding_verified===true?'本轮授权账号绑定已核验（不表示远端归属核实）':'本轮授权账号绑定尚未核验'}`);
        if (chain.upload_attempt_id) info.push(`上传尝试记录：${chain.upload_attempt_id}`);
      }
      if(job.purpose==='read_review'){const original=jobs.find(x=>x.id===job.parent_job_id);if(original)info.push(`原作业状态：${STATES[original.state]||original.state} · 原错误：${original.error?.code||'未提供'}`);info.push('证据来源：监督签名只读复核凭据；语音来源以提供方/合成标签为准，不代表远端归属已核实。');info.push(`独立复核作业；原记录 ${job.parent_job_id || '未提供'} 的未知结果保留；本次不上传、不新增远端读取。`);if(job.created_at)info.push(`复核作业创建时间：${job.created_at}（不代表原录音时间）`);}
      if(job.read_review?.review_job_id)info.push(`原结果未知；关联复核作业 ${job.read_review.review_job_id}`);
      if (job.state==='unknown') info.push(canReview()?'原结果未知且保留；仅允许另行授权的本地复核凭据导入，禁止重传和新增远端读取。':'结果未知：禁止重新上传或继续远端读取，仅可查询本地记录。');
      if (job.input && !inputConsistent()) info.push('输入与录音关联不一致，已禁止打开任务预览；请核查服务端记录。');
      if (job.remote_outcome_unknown) info.push('远端结果仍未知；停止本地处理不代表删除远端音频或撤销已开始的上传。');
      if (job.error) info.push(`服务端错误 ${job.error.code || ''}：${job.error.message || '请查询或使用人工回退'}`);
      if (job.retry?.not_before) info.push(`服务端允许查询时间：${job.retry.not_before}（时间到达不代表转写已成功）`);
    }
    if (!storageOK) info.push('本机操作记录无法持久保存，已禁用新的写操作；仍可只读查询。');
    detail.textContent=info.join(' · ');
    const locked=busy||querying||opening;
    create.hidden=!canCreate(); create.disabled=locked || (consentRequired()&&!consent.checked);
    create.textContent=fixture()?'开始合成转写演练':trial()?'开始单样本真实试验（上传当前录音）':'自动转写（上传当前录音）';
    consentLabel.hidden=!canCreate()||!consentRequired(); consent.disabled=locked;
    reviewLabel.hidden=!canReview();reviewConsent.disabled=locked||!!intent||!storageOK;
    reviewButton.hidden=!canReview();reviewButton.disabled=locked||!!intent||!storageOK||!reviewConsent.checked;
    refreshButton.disabled=!recording||locked;
    const known = !!job && !!STATES[job.state];
    cancel.hidden=!loaded||!known||job.allowed_actions?.cancel!==true;
    cancel.disabled=locked||!!intent||!storageOK;
    const permitResume=loaded && known && resumable();
    resume.hidden=!permitResume; resume.disabled=locked||!!intent||!storageOK;
    if (permitResume && job.retry.not_before) { const t=Date.parse(job.retry.not_before); if (!Number.isFinite(t)||Date.now()<t) resume.disabled=true; }
    preview.hidden=!(known && ['succeeded','needs_review'].includes(job.state) && inputConsistent());
    preview.disabled=locked||!!intent;
  }
  consent.onchange=show;reviewConsent.onchange=show;
  async function refresh() {
    if (!alive||!recording||busy) return;
    const gen=epoch, sequence=++readSequence, recId=recording.id;
    querying=true; clearError(); show();
    try {
      const [config, rec, result] = await Promise.all([
        api(`${ROOT}/config`), api(`${ROOT}/recordings/${encodeURIComponent(recId)}`),
        api(`${ROOT}/transcription-jobs?recording_id=${encodeURIComponent(recId)}`)
      ]);
      if (!current(gen)||sequence!==readSequence) return;
      if (rec?.id!==recId || !Array.isArray(result?.items) || result.items.some(x=>x.recording_id!==recId)) throw Error('录音与转写记录关联不一致，已停止操作');
      if (result.items.some(x=>!validJob(x))) throw Error('转写记录格式无效，已停止操作');
      recording=rec; capability=config?.recording?.transcription || null; jobs=result.items; job=jobs[0] || null; loaded=true;
      if (intent) {
        const found = intent.action==='read-reviews' ? jobs.find(x=>x.parent_job_id===intent.jobId&&x.purpose==='read_review'&&!intent.priorIds.includes(x.id)) : intent.action==='create' ? jobs.find(x=>!intent.priorIds.includes(x.id)) : jobs.find(x=>x.id===intent.jobId);
        const confirmed = ['create','read-reviews'].includes(intent.action) ? !!found : intent.action==='cancel' ? found?.state==='cancelled' : found && found.version>intent.version && found.read_attempts>intent.readAttempts;
        if (confirmed) storeIntent(null);
      }
    } catch(e) { if (current(gen)&&sequence===readSequence) { loaded=false; report(new Error(`状态查询失败：${e.message}。未启动或重发转写。`)); } }
    finally { if (current(gen)&&sequence===readSequence) { querying=false; show(); } }
  }
  async function write(action) {
    if (!alive||!recording||!loaded||busy||querying||opening||intent||!storageOK) return;
    if (action==='create' && (!canCreate() || consentRequired()&&!consent.checked)) return;
    if(action==='read-reviews'&&(!canReview()||!reviewConsent.checked))return;
    if (action==='cancel' && job?.allowed_actions?.cancel!==true) return;
    if (action==='resume-read' && (!resumable() || job.retry.not_before && (!Number.isFinite(Date.parse(job.retry.not_before))||Date.now()<Date.parse(job.retry.not_before)))) return;
    const gen=epoch, recId=recording.id, before=job;
    const next={action,key:uid(),version:action==='create'?recording.version:job.version,jobId:job?.id || null,readAttempts:job?.read_attempts||0,priorIds:jobs.map(x=>x.id)};
    if (!storeIntent(next)) { report(new Error('操作记录无法保存，尚未发送转写请求；请恢复本机存储后刷新。')); show(); return; }
    busy=true; clearError(); show();
    const body={idempotency_key:next.key,version:next.version};
    if(action==='read-reviews')body.read_review_consent=true;
    if (action==='create') body.remote_upload_consent=consentRequired()&&consent.checked;
    const path=action==='create'?`${ROOT}/recordings/${encodeURIComponent(recId)}/transcription-jobs`:`${ROOT}/transcription-jobs/${encodeURIComponent(before.id)}/${action}`;
    try {
      const result=await api(path,body);
      if (!current(gen)) return;
      if (!validJob(result) || !['create','read-reviews'].includes(action) && result.id!==before.id || action==='read-reviews' && (result.parent_job_id!==before.id||result.purpose!=='read_review')) throw Error('写入响应关联异常，结果待查询确认');
      job=result; jobs=[result,...jobs.filter(x=>x.id!==result.id)]; storeIntent(null); consent.checked=false;reviewConsent.checked=false;
    } catch(e) {
      if (!current(gen)) return;
      // Only explicit validation/auth/conflict rejection confirms no unknown write success.
      const rejected=Number.isInteger(e.status) && e.status>=400 && e.status<500 && ![408,429].includes(e.status);
      if (rejected) { storeIntent(null); loaded=false; }
      const tail=intent?'结果未知；保持原操作键，只能查询本地记录，不自动重传。':'已停止，请刷新状态并核对后再操作。';
      report(new Error(`${e.message || '操作失败'}${e.code?`（${e.code}）`:''}${e.retryAfter?`；服务端Retry-After：${e.retryAfter}`:''}。${tail}`));
    } finally { if (current(gen)) { busy=false; show(); } }
  }
  async function openInput() {
    if (!alive||opening||busy||querying||intent||!job||!['succeeded','needs_review'].includes(job.state)||!inputConsistent()) return;
    if (typeof onInput!=='function') { report(new Error('任务预览入口尚未连接')); return; }
    const gen=epoch, input=job.input; opening=true; clearError(); show();
    try { await onInput(input); }
    catch(e) { if (current(gen)) report(new Error(`打开任务预览失败：${e.message}，可再次点击查看。`)); }
    finally { if (current(gen)) { opening=false; show(); } }
  }
  function setRecording(value) {
    if (!alive) return Promise.resolve();
    epoch++; readSequence++; recording=value || null; capability=null; job=null; jobs=[]; loaded=false;
    busy=false; querying=false; opening=false; intent=null; storageOK=true; consent.checked=false;reviewConsent.checked=false; clearError();
    if (recording) {
      try {
        if (!globalThis.localStorage) throw Error('存储不可用');
        const raw=localStorage.getItem(storageKey(recording.id));
        if (raw) { intent=JSON.parse(raw); if (!intent?.key||!Array.isArray(intent.priorIds)||!['create','cancel','resume-read','read-reviews'].includes(intent.action)) throw Error('操作记录无效'); }
      } catch { storageOK=false; intent={action:'unknown'}; report(new Error('本机操作记录不可用，禁止新写入，请只读核查。')); }
    }
    show(); return recording ? refresh() : Promise.resolve();
  }
  show();
  return {setRecording,refresh,destroy() { if (!alive) return; alive=false; epoch++; readSequence++; root.remove(); }};
}
