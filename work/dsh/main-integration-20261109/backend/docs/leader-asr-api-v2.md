# Leader ASR API v2 · Agent1 唯一所有者

基线已验收leader1，原接口兼容。新物理副本：`work/local-trial/leader-asr-20261026/backend-source`（1），`frontend-source`（3）；新state/8251由1管理，8231/8241及旧Demo不改。3唯一写`web/leader-mobile/**`，3.1在3指定临时组件目录；1.1唯一写`tests/test_transcription_jobs.py`。1统一整合不可变前端包。前端先按此接口开发，不等真实provider取证。

## 兼容能力

GET `/api/v1/leader/config` 保留原结构；新增`recording.transcription`：

`{provider:"not_configured"|"dws_minutes"|"synthetic_fixture",mode:"disabled"|"live_dws"|"synthetic_fixture",configured:boolean,verified:boolean,enabled:boolean,notice:string,per_recording_consent_required:boolean,external_upload_enabled:boolean}`。

原`transcription_provider`与`external_upload_enabled`保留且与实际mode一致。fixture明确合成演练，不能显示真实接通；live未经监督实证verified=false。未配置仍可原人工文字回退，不能伪造ASR。

## 新窄接口

- POST `/api/v1/leader/recordings/{id}/transcription-jobs` JSON `{idempotency_key,version,remote_upload_consent:false|true}` → Job。version为当前recording.version；须已有已校验音频、尚无已导入input。live必须明确同意该录音上传，fixture无需远端同意。禁客户端指定provider/profile/URL/远端ID。未配置409 `ASR_PROVIDER_NOT_CONFIGURED`，未批准上传422 `REMOTE_UPLOAD_CONFIRMATION_REQUIRED`，已有转写409 `RECORDING_ALREADY_IMPORTED`。
- GET `/api/v1/leader/transcription-jobs?recording_id=<可选>` → `{items:[Job...]}`，仅当前领导，按创建时间倒序；GET `/transcription-jobs/{id}` → Job。
- POST `/api/v1/leader/transcription-jobs/{id}/cancel` `{idempotency_key,version}` → Job。只停止本地后续工作，不声称删除远端对象；上传已开始则保留remote_outcome_unknown标志。终态不可改写业务历史。
- POST `/api/v1/leader/transcription-jobs/{id}/resume-read` `{idempotency_key,version}` → Job。仅`allowed_actions.resume_read=true`时允许，只查询同一已知task_uuid，永不重传音频。过早/无证据/撤权409，保持原attempt历史。

原cookie/CSRF、Strict body、CAS与幂等语义保持。POST响应如网络未知先GET/查询同一recording的jobs，不换key或新建录音盲重传。上传未知的同SHA源不可借新recording绕过再次上传。

## Job 公共结构

```
{
 id,version,recording_id,created_at,updated_at,deadline_at,
 state:"queued"|"processing"|"pending"|"succeeded"|"needs_review"|"failed"|"unknown"|"cancelled"|"blocked",
 phase:"upload"|"read"|"import",
 provider:{name,mode,verified},
 source:{audio_sha256,byte_size},
 remote:{task_uuid:null|string}, input_id:null|string,
 input:null|原Input视图,
 review_required:true,
 transcript:{completeness:"unknown"|"full",origin:"unknown"|"provider"|"synthetic_fixture",pages:null|int},
 error:null|{code,message}, remote_outcome_unknown:boolean,
 read_attempts:int,
 retry:{allowed:boolean,kind:null|"read_only",not_before:null|string},
 allowed_actions:{refresh:true,cancel:boolean,resume_read:boolean}
}
```

不输出session token、签名URL、实际profile或凭据。succeeded仅表示完整转写已保存为待人工核对草稿，不代表任务派发。needs_review表示人员/类型/期限等需补充；两者有input时调用原onInput/核对入口。明确显示录音来源与provider/fixture/manual区别，不伪造时间片段。

pending必须有经核实的provider未就绪语义，才允许有界只读恢复；等待时间/空内容不能自动判pending。空未知→failed/unknown且明确停止；写入结果未知→unknown不自动上传。固定次数/间隔/截止由后端控制，前端刷新仅GET本地Job，不能当远端轮询。取消后远端情况未知时仍显示，不清除此事实。

UI最小变动：录音保存成功后依据capability展示“自动转写”按钮及远端上传告知/明确同意；展示上述状态、失败代码/行动说明、只读刷新、取消及明确可用的同对象查询；人工入口保留但自动结果不得写成manual。只有成功/待补充且input可用才进入原人工核对与模拟下派。

无真实provider前用隔离合成job证明UI/后端接线；不得把stub或fixture截图当实证。实际真实调用只由监督按明确单样本范围执行。本轮不做SSO、员工新微应用、持续监听或正式写入。
