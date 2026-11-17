# 双角色本人通知试点 v2

仅已验证owner可收到employee/leader两角色通知，其他员工投递恒false；他人任务不重定向owner。网页启动不发送；worker是独立显式操作，默认off。旧v1策略故意失效，必须与本轮7FE一起切换。

## 最小策略与批准

沿用原私有组织、owner userId、client_id/secret。由0/4核对agentId属于同一个“A1语音任务助手测试”应用并留agent_binding_ref；程序绑定配置SHA/授权代次/scope、当前目录身份、事件角色及本人任务。开发端不读真实private、不发送。0已核实qyapi_base含发送/查询，勿重复申请或扩大权限。

state/config/owner-push-policy.json必须0600、非符号链接、精确字段。下例故意无效，不能原样启用：

```json
{
 "version":2,"enabled":false,"worker_enabled":false,
 "grant_id":"NEW_CANONICAL_UUID_FOR_EXPLICIT_APPROVAL",
 "owner_scope_sha256":"CURRENT_VERIFIED_SCOPE",
 "authorization_generation":"CURRENT_GENERATION",
 "authorization_configuration_sha256":"CURRENT_CONFIGURATION_SHA",
 "agent_id":0,"agent_binding_ref":"VERIFIED_SAME_APP_AGENT_BINDING",
 "authorization_ref":"OWNER_TWO_MESSAGE_TEST_APPROVAL",
 "authorized_after":"AWARE_TIME_NOW","expires_at":"AWARE_TIME_WITHIN_15_MINUTES",
 "allowed_events":["assignment","submitted"],"max_attempts":2,
 "per_role_limit":{"employee":1,"leader":1},
 "min_interval_seconds":30,"max_event_age_seconds":120
}
```

程序上限：窗口≤4小时、总尝试≤10、每角色≤5、间隔≥30秒、新鲜窗口30–300秒。首验更小：15分钟/总2次/各1次。事件白名单仅assignment/instruction/returned/accepted→employee，acknowledged/progress/submitted→leader；没有默认全开。

写经核对的v2策略后，显式approve-grant创建持久额度台账，再创建测试事件。批准不调用平台，不由网页/dispatch/worker自动初始化。重复批准不清零；同grant_id改额度、事件、agent、时间或范围拒绝。缺台账拒发；已有批准审计或claim时不能重建。开关/重启不清零，不删台账或换key补发。

额度和sending claim在同一SQLite事务预留，token失败、unknown和确定拒绝均耗一次，不自动退款。备份保留台账和历史，不带通知策略/session；恢复不启worker，旧授权代次不能直接继续。

## 固定运维入口

owner_push_admin.py白名单：preview、approve-grant、run-worker、dispatch-one、query-one、retry-failed、recover-sending。公共参数state-dir/private-config/organization-id/owner-scope-sha256；逐条操作要求精确outbox-id+expected-version。禁止模型拼shell/任意企业操作。preview只读本地两角色，不是实际接口证据。

run-worker要求enabled、worker_enabled均true。worker、人工发送及人工recover共用内核独占锁，第二发送进程拒绝；另有BEGIN IMMEDIATE/CAS。取得锁后冻结遗留sending为unknown，不重发。每5秒检查、每次最多1条，持久间隔和额度防积压爆发；只发批准后新鲜事件，跳过旧版本/历史/过期/他人任务。每条accepted按已知task_id自动查询一次，查失败仍accepted/unverified，不重发；可人工精确query。

status包含worker.state/at/code；running/waiting超过90秒无心跳显示stale。配置不代表运行或送达。网页退出只结束浏览器会话，不等于撤销独立短期worker授权；关闭策略或停止worker才停止后台试点。默认不自动重启；关闭/到期退出，重启由运维明确操作。compose.owner-push.example.yaml只是待批准模板。

## 停止与回退

原子写enabled/worker_enabled=false并保持0600，再停worker。SIGTERM/SIGINT置停止标志；token后、POST前再核授权和停止状态。已发出的请求等待settle，不能声称撤回。建议45秒stop grace。强杀后遗留sending在下次取得独占锁时冻结unknown；人工recover也不能抢占运行sender。

unknown无task_id永不dispatch/retry，不列举猜归属、不换key补造。accepted保留task_id/agentId，可在当前同agent/本人批准范围精确query。明确平台拒绝且无task_id只允许人工retry-failed变pending，不发送、不返额度，仍受新鲜度/额度限制。

回退先关闭并停worker，再按原备份/镜像流程切回mobile-startup-v1；保留新出箱、台账、审计，不删记录。旧版不接受v2策略且无常驻sender，默认不发。

## 官方接口与预览

采用当前官方POST asyncsend_v2?access_token=TOKEN、JSON业务body，整数agent_id、唯一当前owner的userid_list、to_all_user=false、enable_id_trans=false、嵌套msg ActionCard。无部门/全员/模型给定接收人。旧Alibaba文档仍有form示例，本候选明确采用当前orgapp JSON示例。

卡片仅固定简短事件提示（如“A1：有新任务待接收”/“A1：有成果待验收”）、“请登录工作台查看本人任务。”及“查看任务”按钮；无任务正文/标题、姓名、录音或转写。链接为当前HTTPS origin+/employee/?task_id=精确UUID或/leader/?task_id=精确UUID，认证后GET，不自动ACK/read/提交。

来源：[发送工作通知](https://open.dingtalk.com/document/orgapp-server/asynchronous-sending-of-enterprise-session-messages.md)、[发送结果](https://open.dingtalk.com/document/orgapp-server/gets-the-result-of-sending-messages-asynchronously-to-the-enterprise.md)、[ActionCard格式](https://open.dingtalk.com/document/orgapp-server/message-types-and-data-format.md)。异步成功仅受理，平台read/unread/failure与真实锁屏显示分开。频控也可能导致受理但未收到。无可靠task_id的超时保持unknown，不盲重试。

## 已授权有界真验（0/4执行）

0独验后4核同应用agentId/私有绑定/仅本人可见范围，预览卡片与精确链接。全新grant，15分钟、2次/各1次、仅assignment/submitted。approve-grant后0创建1条合成工作台任务且实际负责人owner，发employee通知；接收并提交合成成果发leader通知。两条接收人都仅owner，不创建真实钉钉待办。至少间隔30秒，每事件120秒内。

分别保存本地请求预览、真实errcode/task_id/精确查询、原生点链本人GET鉴权、真实设备锁屏简短提示。超时/未知立即停止，不新grant补发。验后关闭策略并停worker，保留耗额和审计。扩事件或窗口另需明确批准；锁屏证据不能由模拟/受理替代。

## v2修复：未知结果熔断

当前grant任一发送变unknown，或重启恢复sending为unknown，均在同一事务保留已耗额度并持久标记halted_unknown。worker返回halted/GRANT_HALTED_UNKNOWN并退出；再启动、切换开关、重复批准同grant不能绕过，同grant人工dispatch/retry也拒绝。历史unknown没有新标记时，按原claim的grant_id仍会阻断。没有清零/解除入口，不得用新grant补发，必须保留未知记录并交0核实；已知task_id的查询不改为重新发送。

## owner_daily：已批准的本人日常模式

日常策略version=3、mode=owner_daily，仍复用同一出箱/独占sender/固定请求/本人范围；短窗version=2保持原有效期与总额度规则。没有按日换grant或定时续授权。本人全局熔断绑定组织+稳定owner，不绑定日期、授权UUID、配置代次或应用grant；历史短窗unknown/已熔断台账也会阻止日常批准。没有解除/清零入口。

日常策略精确字段如下；下例故意无效，需0/4核对实际绑定后填写，默认保持关闭：

```json
{
 "version":3,"mode":"owner_daily","enabled":false,"worker_enabled":false,
 "authorization_id":"ONE_EXPLICIT_STANDING_AUTHORIZATION_UUID",
 "owner_scope_sha256":"CURRENT_VERIFIED_SCOPE",
 "authorization_generation":"CURRENT_GENERATION",
 "authorization_configuration_sha256":"CURRENT_CONFIGURATION_SHA",
 "agent_id":0,"agent_binding_ref":"VERIFIED_EXISTING_APP_BINDING",
 "authorization_ref":"OWNER_DAILY_APPROVAL",
 "authorized_after":"AWARE_APPROVAL_TIME","expires_at":null,
 "allowed_events":["assignment","instruction","returned","submitted"],
 "daily_total_limit":10,"daily_role_limits":{"employee":5,"leader":5},
 "min_interval_seconds":30,"max_event_age_seconds":120
}
```

事件白名单须沿用0核实的用户授权，不自动扩大；其他员工恒false，两个角色都必须是owner实际负责的任务。日额度固定总10尝试/各5，上海时区自然日，预留时冻结日期；token失败、确定拒绝、unknown都计数、不退款。新一天只在首次尝试时创建新日账，不删除旧账，不改全局熔断或启用截点。已有日账/控制记录缺失或损坏拒发，不当作0；时间倒退拒发。授权更新、开关、重复批准及重启不重置已耗日额度。

2026-11-16 v3 校验更新（以上固定 10/各 5 为原始示例）：`daily_total_limit` 允许 10、50、1000，对应 `daily_role_limits` 的 employee/leader 必须分别为 5/5、50/50、1000/1000；两个角色仍共用总额度。可选 `member_receiver_delivery` 仅 JSON 布尔值 `true` 开启普通成员接收人推送，缺省、`false`、字符串 `"true"` 均关闭。该键与 accepted_receiver_delivery 一样不参与 settings 哈希，切换它不要求重新审批；额度或时间参数变更仍须显式 approve-daily/daily-enable，并保留当天已耗额度。v3 的 `min_interval_seconds` 范围改为 1–3600，`max_event_age_seconds` 改为 30–900（下文 300 秒上限为旧值）；例如 30 秒间隔、120 秒窗口在短时积压时会导致事件过期，应按已批准容量选择参数。v2 校验不变。本次只更新解码器与说明，不修改线上策略、启用状态或发送真实消息。

首次迁移：先停旧worker（保留线上网页服务），写经核对的日常策略，然后显式approve-daily。批准只初始化或重绑本人控制，默认disabled；它检查历史unknown并恢复遗留sending，任何未知都阻断批准。重复相同批准不清零也不改截点。把两个文件开关设true后，显式daily-enable，才持久保存activation_id/activated_at。再用日常Compose模板启动同一run-worker。

启停业务开关只使用daily-disable/daily-enable。disable可以在worker持锁时执行，POST前会再查控制开关；正在外部执行的请求保留结果，不假称取消。重新enable只有从disabled到enabled才创建新截点；已enabled时调用是幂等，不丢待发送事件。普通worker/容器重启不修改截点。出箱在事件生成事务中绑定当时的activation_id，关闭期间无此绑定；关闭前旧pending、关闭期间事件，均不能在新enable周期补发。同一事件也不会因新周期重新生成出箱。

仍沿用明确的新鲜度窗口（例120秒，上限300秒）：启用后、重启前尚未发送的新事件在窗口内可继续，过期不发；不是无限补历史。重新开启不回放旧周期。已accepted或unknown的事件从不重新发送。已知task_id的只读查询保持原规则。

日常worker在关闭、超额、熔断时保持待机并更新真实状态，无网络发送；守护只恢复进程，不创建授权、不解除熔断。文件开关/模式关闭被观察到后也会持久disable，修文件并不自动重新enable。切换模式须停worker后明确重启。私有文件标志是紧急总闸，不以快速翻转文件替代持久业务开关。个人应用配置/授权代次变更时重新批准并显式enable，保持原全局熔断和当天额度。

status保留owner-push.v2契约，新增mode/daily只读信息：day、used_total、used_by_role、启用编号/时间、global_halted、blocked_code；开关布尔值反映实际持久启用状态，缺账时不显示0。原前端无发送按钮、无需改动；额度/控制细节可用受控preview查看。审计/备份复用已有内部mvp_notice，备份保留控制/日账/截点，不带策略，恢复不自动启用。

关闭：先daily-disable，再compose stop；网页退出不是关闭通知。若需停掉守护，使用compose stop，不能只kill后任其重启。回退：先disable并停日常worker，保留全部台账/unknown；切回上一短窗版本时保持通知文件关闭，不能拿旧版本绕过新全局熔断。不覆盖/删除新台账，不复制旧策略重新发。再次恢复日常需核对最新状态，不能从陈旧备份推断剩余额度。

首次日常批准还会核对本人历史claim与原短窗已耗台账，将可确认的同日试点尝试保守计入日额；历史计数/时间缺失或冲突则拒绝初始化，不能猜作0。若今日既有试点已耗额度，启用日常后的剩余额度相应减少，超额只停发至下一日。已采用日常控制的owner不再允许切回短窗发送以绕过日额/关闭；短窗格式仍兼容未迁移的独立试点，回退时通知保持关闭。

日常授权持续不表示绕过既有依赖：发送仍核当前目录/人员授权有效性。若目录快照过期或既有授权不可用，会待机并报告OWNER_DIRECTORY_NOT_CURRENT等原因；本轮不新增自动企业通讯录读取/同步、不放宽校验，应由已有获准的目录维护流程保持有效。可选历史receipt列表仍有原集合大小保护，不做删除历史或全量归档扩展。
