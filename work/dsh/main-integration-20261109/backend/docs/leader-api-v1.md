# Leader API v1 · Agent1 契约所有者

本地隔离版，固定组织+服务端leader授权；所有业务仍模拟。Agent1后端目录 `work/local-trial/leader-console-20261026/backend-source`；Agent3独立物理目录 `frontend-source`，唯一写 `web/leader-mobile/**`。Agent3.1由3限定录音组件。Agent1.1唯一写后端 `tests/test_leader_console.py`。Agent1复制已验前端产物到后端集成，双方不得相互改源。新state/端口由1管理，拟8231。旧实例不动。

静态入口 `/leader/` → `web/leader-mobile/index.html`，其余模块使用相对路径，同一目录挂载 `/leader/`，无需构建工具。原`/`工作台保留可作高级人工补充/员工反馈，不是第二业务引擎。

## 既有接口复用

- POST `/api/v1/trial/auth/login` `{username,password}` → `{user,csrf_token,...}`，cookie session；后续写操作 `X-CSRF-Token`。
- GET `/api/v1/trial/auth/demo-options` 和POST `/api/v1/trial/auth/demo-login` 既有本地完整姓名下拉（实际字段以既有demo-mvp.js为准）。
- GET `/api/v1/demo-mvp/session`、`/members`、`/inputs`、`/inputs/{id}`、`/receipts`，GET `/tasks/{id}`、`/requests/{id}`。
- POST `/api/v1/demo-mvp/inputs` 原NewInput契约，POST `/inputs/{id}/confirm` 原Confirm；POST `/tasks/{id}/review` 原Review。Agent3复用旧工作台对应提交字段，不重写业务决策。
- 所有idempotency_key至少8字符；CAS version必填；错误统一`{"error":{"code":"..."}}`，409刷新版本，不盲重试未知业务结果。

## 新领导查询

- GET `/api/v1/leader/config` → `{contract_version:"leader.v1", user,scope:{organization_id,visibility:"created_by_current_leader"},recording:{max_bytes:20971520,allowed_mime_types:[...],transcription_provider:"not_configured",external_upload_enabled:false},simulation:true}`。
- GET `/api/v1/leader/tasks?q=&status=&person_id=&department=&due_from=&due_to=&attention=&kind=&page=1&page_size=50` → `{items,total,page,page_size,summary}`。q按授权内人名/任务名/ID子串；status单值或all，kind=execution|report|confirmation|all；attention=overdue|due_soon|blocked|all；日期支持YYYY-MM-DD北京时间整日或含时区ISO。items复用原Task/Request视图并增加`kind,attention:[...],updated_at,source:{input_id,recording_id,source_type,source_id,recorded_at,recording_time_verified,audio_url}`。所有过滤后分页；上限100。
- GET `/api/v1/leader/tasks/{id}` → 同一增强Task/Request视图（含原progress/reply等）+ `timeline`（授权资源审计）。404不可泄露他人资源。
- GET `/api/v1/leader/overview` → `{counts:{execution,report,confirmation,overdue,due_soon,blocked,needs_review},scope,transcription_provider:"not_configured"}`。
- GET `/api/v1/leader/attention` → `{items:[{id,kind,title,status,reason,...}],counts}`；needs_review来自原input草稿，其他来自授权任务。
- GET `/api/v1/leader/history?q=&page=1&page_size=50` → `{items,total,page,page_size}`；每条审计`id,event,actor,resource_id,created_at`，只含授权资源，含原input→派发/反馈/验收轨迹。

## 独立录音来源（不调用真实ASR）

- POST `/api/v1/leader/recordings` JSON `{idempotency_key,title,filename,mime_type,duration_ms:null|int}` → Recording。title≤200，filename≤200只用于显示；duration_ms≤3600000。mime支持audio/webm、ogg、wav、x-wav、mp4、mpeg。创建仅保存草稿。
- PUT `/api/v1/leader/recordings/{id}/audio` 原始音频bytes，Content-Type为录音mime；头`X-CSRF-Token`、`X-A1-Idempotency-Key`、`X-A1-Version`。≤20MiB，magic与类型核验，服务端固定路径存私有文件。→ Recording，`state:"audio_saved"`，`transcription_state:"not_configured"`。未知/网络失败先GET记录查sha/状态，不换key盲传；文件重传保留同key，同内容幂等、异内容409。
- GET `/api/v1/leader/recordings` → `{items:[Recording...]}`；GET `/{id}` → Recording；GET `/{id}/audio` → 授权音频文件（支持浏览器试听）。
- POST `/api/v1/leader/recordings/{id}/transcript` `{idempotency_key,version,text}` → `{recording:Recording,input:原Input视图}`；必须已保存音频；本阶段仅人工提供文字，明确`transcript_origin:"manual"`、`provider_completeness_verified:false`，保存规则草稿，**不自动派发**。录音来源ID服务端关联，复用原任务确认引擎。
- Recording基础字段`id,version,title,filename,mime_type,duration_ms,state,created_at,updated_at,audio_url,byte_size,sha256,transcription_state,transcript_origin,input_id,created_by`。未上传音频audio_url=null；failed/draft可继续保存。同来源文字冲突409，不覆盖已有转写/事项。

录音片段首期以本地播放器时间定位呈现，未经真实ASR的段落时间不得伪造；没有可靠时间对齐就显示整段音频+人工文字。真实麦克风仅用户点击触发；HTTP/权限/后台限制明确错误，失败草稿本地保存并可恢复。上传录音只到本机独立服务，不外发。真机/H5/OAuth/真实转写均未接通，不得文案暗示已上线。

新provider如需要，先由1提出精确数据范围/提供方/权限/成本方案交0；当前`not_configured`明确可用手工转写入口，不用TTS或fixture冒充真实ASR。
