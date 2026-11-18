# 2026-10-27 ASR live v3 最小增量 · Agent1唯一所有者

继承v2全部HTTP路由/严格JSON/鉴权/幂等/CAS/人工确认。旧未知上传保留，原会话恢复已由监督得到expired-or-not-found且精确范围搜索无匹配，不能升级全局不存在。新样本须新内容/标题/SHA，不能重放旧样本。

## 产品内单样本试验

监督离线启用 `configure_asr(... live_trial=True, verified=False, upload_contract_enabled=True, verification_ref=<本轮授权证据>, allowed_audio_sha256=[唯一新SHA])`，profile/config仅监督持有。默认live仍拒绝；fixture仍未验证。新标志只表示明确获准的单样本试验，不表示真实ASR已通过。

GET leader/config 的 recording.transcription 在live试验时：provider=dws_minutes，mode=live_dws，verified=false，enabled=true，external_upload_enabled=true，per_recording_consent_required=true；新增 `trial_only:true, max_uploads:1`。notice明确“单样本真实试验，连接尚未完成验收，录音将上传至已绑定账号”。未知字段旧前端可忽略；不能将enabled显示为已验证。

POST原recording/{id}/transcription-jobs，保持同意字段与当前recording.version；仅允许新SHA、绑定领导、该授权代次最多1个上传Job，创建前所有已有同recording Job仍幂等返回。返回原Job增加 source_chain：`{provider, audio_sha256, remote_id_origin:"unknown"|"upload_response", upload_attempt_id:null|string, upload_outcome:"not_started"|"complete"|"unknown", account_binding_verified:boolean}`；不暴露实际profile/session/签名URL。Job provider.verified仍false，转写成功只表示该样本正文已解析入待核对草稿。

宿主固定一次+upload调用（不得重新启动上传调用），本次complete等待预算90秒/间隔2秒，CLI内同session complete可以多次，但须真实成功返回1..有界次数；明确messageCard=false。PUT内部最多3次同URL重试与PUT失败自动cancel仍是固定CLI内部行为，须监督审阅接受；不称严格一次网络写。外层单upload request总截止120秒，出队前持久claim，返回taskUuid立即先持久checkpoint，后续basic/transcript只用同ID。读取最多3轮、每轮最多basic+transcript2命令、分页最多5页；只有经核实pending允许下一轮，空/未知/超时停止不重试。总Job期限600秒，具体授权到期由control更短值限制。

UI保持原保存录音→明确同意→创建job→本地GET轮询→草稿核对；不可收自由UUID/profile/企业正文注入。新增source_chain展示“上传响应ID来源已核对/未知”，合成来源须明确。任务派发仍只本地模拟，需要人工确认。取消保持本地取消语义。

真实操作仅Agent0驱动新隔离实例及宿主。开发只fixture或mock进程，不读取私有授权与真实正文。新实例拟8271，先本地合成跑通，交监督在独立state/账号完成真实单样本，不孤立CLI上传再粘贴正文。
