F-A/F-B 已于 step8c 修复
# Lead：Windows 合成环境验收

本机没有 PowerShell，以下均未执行。仅在隔离合成 state、禁止真实 provider 的账号/配置下，以管理员运行。不要 SSH、不要访问真实 token 内容或打印 release.json。准备本套工具到 C:\A1\deploy；使用已知提交包、清单和可信哈希。所有命令以独立 `powershell.exe -NoProfile -File` 执行，立即记录 `$LASTEXITCODE`。下面简写 `R <id> [故障参数]` = `powershell.exe -NoProfile -File C:\A1\deploy\release.ps1 -Package C:\A1\deploy\app.tar.gz -PackageSha256 $hash -Manifest C:\A1\deploy\app-files.sha256.json -ReleaseId <id> [故障参数]`；`B <id>` = `powershell.exe -NoProfile -File C:\A1\deploy\rollback.ps1 -ReleaseId <id>`。每次使用新 ID。

每条操作前导出五任务 Enabled/State（只打印 TaskName/Settings.Enabled/State）；成功、失败后均逐项比对。基线建议 Web/ASR/Sender Enabled+Running，DirRefresh Enabled+Ready、Backup Enabled+Ready，另以 DirRefresh/Backup Disabled+Ready 重跑 T2–T6。DirRefresh/Backup 属单次任务：仅比对 Enabled；快照 Running 后自然完成可以成功，恢复中不得调用 Start/Stop。常驻三任务比对 Enabled/Running。Caddy 始终不变。用 Get-CimInstance 核对停机覆盖 venv 启动器和 python311 子进程，切勿在证据中导出完整命令行。

| 场景 | 准备 | 命令 | 退出码 | 期望任务状态 | 检查文件/证据 |
|---|---|---|---|---|---|
| T1 同一提交正常发布 | sending=0；健康基线；可信包和清单 | `R t1-normal` | 0 | 常驻三任务恢复原 Enabled/Running，一次性任务仅恢复 Enabled；Caddy 不变 | result.json=RELEASED；tasks-before.json；package-manifest 与 app 完全一致（仅忽略未被清单显式列出的 __pycache__/*.pyc）；prev-manifest 与 app.prev-t1-normal 一致；两份备份文件 SHA 逐项相等，数据库 integrity=ok、records 数符合；release.log 各阶段 |
| T2 错误包哈希 | 复制正常基线状态与 app 清单；将 hash 换成 64 个 0 | `R t2-hash` | 2 | 全部不受影响 | 无 tasks-before/备份/prev；app 哈希不变；release.log 拒绝；release.lock 不残留 |
| T3 候选多余文件 | 用合成包增加 extra.txt，但仍用原清单；重算该包可信测试 SHA（只供此例） | `R t3-extra`（使用额外文件包及其哈希） | 2 | 全部不受影响 | candidate 保留 extra.txt；手动 verify-tree 输出 extra=1；无 tasks-before/prev/备份；app 不变 |
| T4 已有锁 | 确认没有发布在运行，合成写 release.lock 内容 `T4-owned-by-test`，记录哈希 | `R t4-lock`，另跑 `B t1-normal` | 4 | 全部不变 | 既有锁内容不变；没有新发布目录；最后仅测试创建者移除该锁 |
| T5 after-swap | allow_test_faults=true；sending=0；正常基线 | `R t5-swap -TestFault after-swap` | 3 | 常驻恢复原状态，一次性仅恢复 Enabled | result=ROLLED_BACK；app 对 prev-manifest 完全一致；app.failed-t5-swap 保留新代码；两份备份保留；lock 删除；健康通过 |
| T6 ready | 同 T5 | `R t6-ready -TestFault ready` | 3 | 常驻恢复原状态，一次性仅恢复 Enabled | 同 T5，failed 名含 t6-ready；日志确实走到启动后回滚；result=ROLLED_BACK |
| T7 手动回滚再发布 | 先 T1 成功；确认 t1 的 prev/清单存在、sending=0 | `B t1-normal`；随后 `R t7-forward` 用同一可信包 | 0 / 0 | 各次恢复常驻操作前状态与一次性 Enabled | rollback-*.json=ROLLED_BACK；rollback-tasks-before-*；app 对 t1 prev-manifest 完全一致；app.rolledback-* 保留；t7 result=RELEASED，备份均存在 |
| T8 sending 等待超时 | 无安全构造方法则明确记录“无法构造，跳过”；不可改真实库，不可 dispatch/replay。若已有隔离合成 outbox fixture，可在暂停 Sender 后仅将该 fixture 状态构造为 sending，使 preview 两个 counts 之一 >0，保存 fixture 原值；sending_wait_seconds=10 | `R t8-sending` | 2 | 相比操作前完全不变，未触发停机 | 日志在候选校验后拒绝；无 tasks-before、prev、备份；等待约 10 秒；最后仅恢复测试 fixture 原值及测试前 Sender 状态 |

额外失败路径（仍只用合成目录/ACL；每条分别记录原 Enabled/State，与上述 T2–T6 的状态比较方法一致）：

| 场景 | 准备与命令 | 退出码 | 任务与文件验收 |
|---|---|---|---|
| T9 两份备份失败 | 预建 second_copy_root\t9-copy 后 `R t9-copy`；另在合成副本撤掉备份目标写权限重跑新 ID | 2；恢复/原运行 Web/ASR 就绪失败为 5 | 按任务类别恢复；2 时原运行 Web/ASR 健康，5 时尽力停机并记录实际任务；app 未切换；已有目标字节不变；第一份完整备份保留；锁删除 |
| T10 非空锁目录 | 停 Web 后在合成 database-owner 放 sentinel，再恢复基线（若 Web 因 sentinel 不能运行则用已停任务基线）；`R t10-gate` | 2；恢复/原运行 Web/ASR 就绪失败为 5 | 恢复常驻 Enabled/State、一次性 Enabled；sentinel 保留；app 未变；两份备份存在；移除 sentinel 仅由测试者执行 |
| T11 停机失败/部分 Disable 失败 | 临时用合成任务权限阻止一个 Stop/Disable，记录原权限；`R t11-stop`，随后恢复权限 | 2；恢复也失败为 5 | app 未变；其余任务全部被尝试恢复；5 时控制台明确人工恢复，不能标通过；检查 snapshot 与进程、锁 |
| T12 切换第二次改名失败 | 用 Windows 调试器在旧 app 改名后设置候选目录拒绝改名（不修改脚本/源码），`R t12-rename`；若不能可靠注入，记录未覆盖 | 3；恢复失败为 5 | app 恢复旧完整目录，无混合源码；result 明确状态；保留备份，检查是否有 app 缺失；5 按人工步骤恢复 |
| T13 真健康超时 | 可控合成 ASR 返回非 ready 或健康 URL 指向本机空端口；将 ready_timeout_seconds=10，`R t13-health` | 5（旧版也无法通过同一健康配置）；恢复健康后另用仅候选无法 ready 的包重跑应为 3 | 前者尽力停五任务，人工恢复步骤和 ROLLBACK_FAILED；后者旧代码恢复并健康、原任务恢复。两者均不能 RELEASED |
| T14 测试/ID 拒绝 | allow_test_faults=false 时 `R t14-deny -TestFault ready`；id 用 `../x`；Python copy-verify 目标已存在 | 2 / PowerShell 参数绑定非 0（通常 1）/ 1 | 全部任务不变；未创建锁/候选/备份；已有目标未改 |
| T15 手动回滚失败补偿 | 手动回滚旧清单不匹配时 `B <id>`；另对候选旧版制造无法 ready（保留可信旧清单，使用合成健康故障而非改源码） | 3；切换前停机失败恢复成功为 2，恢复/补偿失败为 5 | 前者任务不受影响；后者补偿回到操作前代码，记录 original_restored；若双方健康均失败则停任务并给人工步骤；rolledback/prev 不被删除或覆盖 |
| T16 令牌与进程安全 | T1/T5/T6 健康轮询期间，本机只检查 curl 命令行是否含 `--config -`、是否出现 X-A1-ASR-Token/令牌片段（检查脚本在内存比较，仅输出布尔值）；搜索 release.log/result/控制台记录的同类泄漏布尔值 | 各场景原退出码 | curl argv 无 token/header 值；日志无配置/密钥/响应体；无 taskkill；所有关联 Python 进程（启动器与子进程）在改名之前为 0；Caddy 始终 Running |
| T17 严格任务状态 | Backup/DirRefresh 分别以 Disabled+Ready、Enabled+Ready、Enabled+Running 自然完成三种快照，逐一执行正常 R/B 与 T5/T6/T15 | 正常 0；故障补偿成功 3 | 两种一次性任务仅恢复原 Enabled，不 Start、不 Stop；自然完成不是门禁失败；常驻原 Running 保持 Running，Caddy 不变 |

T11/T12 无法安全注入时必须记录“未覆盖”，不可把静态阅读记为运行通过。测试后还原合成配置、ACL、任务状态并设 allow_test_faults=false；保留所有 prev/failed/备份/结果。发生恢复失败时按控制台步骤人工操作：先禁用并停五任务、循环清空匹配进程，当前目录完整移到新名称，完整旧目录改回 app，按相应清单校验，仅删除空 gate，依快照恢复任务并验健康。任何阶段都不回写 state/私密配置、不重传 sending。


step8e 新增场景（全部需 Lead 在 Windows PowerShell 5.1 合成环境执行，未运行）：

| 场景 | 准备与命令 | 退出码 | 任务、停止文件、锁、目录与记录验收 |
|---|---|---|---|
| T18 DirRefresh 快照时 Running 后自然结束 → 发布仍 0 | 用一次性合成任务保证快照时 Running，在门禁前自然结束；`R t18-once`；再以 Backup 重跑，并执行 B | 0 | 快照保留 Running，结束 Ready 可接受；只恢复 Enabled，无 Start/Stop 调用；常驻健康；停止文件和本次锁无残留；app/prev/rolledback 与结果存在性一致 |
| T19 协作排空及竞态 | 使用已完成 step8f 的合成 worker，preview 后、停止文件前使隔离发送进入处理中；R/B；另用不退出的假 worker、sending_wait_seconds=4 验超时；再预建停止文件 | 正常 0；超时/已有文件恢复成功 2，恢复失败 5 | 先保存快照，再创建文件；等待启动器与 base Python run-worker 均为 0 才 Disable/Stop；存在停止文件时不领新单。超时不走正常 Stop-Managed、不切目录；本次文件删除且任务恢复、原运行 Web/ASR 健康；既有停止文件字节不变。退出 5 尽力停机，实际状态入结果；不重发 sending；锁按 owner 释放 |
| T20 preview 子进程超时/输出 | 用隔离替身 preview 卡住超过 60 秒（含 venv 子进程）；再让其 stderr 非空但退出 0 且 stdout 合法；另测非 0、非法 JSON、字段缺失 | R 为 2；B 预检为 3 | 卡住时杀启动器及子进程、无孤儿；stderr 不作为致命异常，也不进入日志；只有成功且合法的 preview 继续；失败不动任务、无停止文件/目录切换；结果 failure_stage=preview；本次锁清理。另用带空格/中文/尾反斜杠路径核对 Start-Process 参数引号 |
| T21 切换前恢复与健康 | 在 T9/T10/T11 的 R/B 分别注入 Restore API 失败、原 Web Running 但服务无法 ready、原 ASR Running 但无法 ready；再测试原 Web/ASR 都停、仅一个运行 | 恢复和适用健康成功 2；失败 5 | 停止文件先删除再恢复；不擅自启动原停服务；只测原 Running 服务的健康。失败尽力 Disable/Stop，实际任务逐项记入结果，不能把混合状态声称全部停下；app 不变，prev/failed/rolledback 不新增；原锁清理 |
| T22 app_root 带尾 \ 配置被规范化 | app_root 分别设 C:\A1\app\ 与 C:\A1\app/，R/T5/B；另外将每个路径字段依次设卷根 C:\、C:\/，将 roots 设大小写不同但相同/嵌套 | 有效配置正常 0，T5 为 3；非法配置 R=2/B=3 | 实际 prev/failed/rolledback 为 app 同级完整路径，result 一致，补偿用同一路径；非法配置在任务/锁/目录切换前拒绝，attempt 结果保留；不产生 app 内 .prev-* |
| T23 锁 owner 与清理故障 | T4 之外，在隔离调试暂停 finally 前用其他随机内容替换锁；再分别阻止本次停止文件删除、锁删除；恢复 ACL 后由测试者处理 | owner 不同保留锁；清理 IO 失败 5 | 自己的锁 token 一致才删除；别人的不删、不记已清理；本次停止文件所有恢复及 finally 都尝试清理，失败结果如实为 true。token 不打印，不按年龄删除；目录与实际任务入结果 |
| T24 审计及实际恢复提示 | 连续两次失败 B 与一次成功 B；R 在配置失败、已有锁、已有 ID、包错误、快照写失败分别拒绝；T12/T13/T15 各移动阶段暂停观察恢复提示；注入成功结果写入失败 | 按各场景；记录 IO 失败 5（若初次写失败触发补偿则按补偿结果） | 历次 rollback-*.json 均保留；正常 R result.json 包含 state/failure_stage、四目录实际存在性、任务、锁及停止文件状态。早期拒绝写独立 attempt/result.json，不覆盖旧记录；提示只列存在的目录，app 已恢复时不盲目建议再移动“旧 app”。无效参数绑定由引擎拒绝，无结果，单独保留控制台 |
| T25 失败分支矩阵 | 对 R 的 candidate/preview/snapshot/drain/stop/backup/gate/swap/acl-and-verify/restore-tasks/readiness/result，及 B 的 precheck/preview/snapshot/drain/stop/current-manifest/gate/swap/restore-tasks/readiness/result，分别安全注入一次失败；再对补偿改名、校验、恢复、就绪分别失败，并测试 finally 的停止文件/锁/结果写入 IO 失败 | R 切换前 2、自动补偿成功 3、锁 4、恢复/清理失败 5；B 预检 3、停机后切换前恢复成功 2、移动后补偿成功 3、锁 4、恢复失败 5 | 每次逐项保存任务与进程数量、停止文件是否本次创建/是否删除、锁 owner 是否一致/是否保留、app/prev/failed/rolledback 存在性与哈希。切换前 app 不变；移动失败完整目录保留，不混合覆盖；恢复成功验适用健康；失败尽力停机且只报实际状态。IO 无法写结果时保留控制台，不将其标为已生成结果 |

F5 本地 pytest：test_ignore_pycache_keeps_root_pyc_extra、test_manifest_and_verify_tree_exact_match、test_manifest_only_excludes_pycache_bytecode；分别证明根目录 extra.pyc 仍 extra=1、缓存忽略、manifest 保留普通 .pyc/非字节码及显式缓存哈希校验。T16 继续验证 ASR token 只经 stdin，不进 argv/日志；不要把这些静态代码结论标记为 Windows 实测。


step8j 新增（本机无 PowerShell，全部待 Windows PowerShell 5.1 合成验收）：

| 场景 | 准备与命令 | 退出码 | 验收 |
|---|---|---|---|
| T26 正常发布排空超时 | sending_wait_seconds=10；preview counts=0；先启动 `python -c "import time;time.sleep(600)" owner_push_admin.py run-worker`，只记录 PID；`R t26-drain`。用隔离合成任务保持原健康可恢复 | 2 | 假进程一直存在且未被杀；无 Stop-Managed/目录切换；任务恢复快照；state=REJECTED_RESTORED、failure_stage=drain；本次停止文件清理、锁释放；日志含 DRAINING sender，超时不得出现 SENDER_DRAINED。测试者最后自行结束自己创建的假进程 |
| T27 回滚路径排空超时 | sending_wait_seconds=10、allow_test_faults=true；`R t27-drain -TestFault after-swap`；在隔离调试器对 after-swap throw 设置断点（初次 drain 已成功、两次改名完成），此时启动同样的 `python -c "import time;time.sleep(600)" owner_push_admin.py run-worker` 再继续；若提前启动会落到 T26，不能算 T27 | 5 | state=WORKER_NOT_DRAINED、failure_stage/recovery_failure_stage=drain；假进程未被杀；五任务均 Disabled（正常权限）；对断点时 app/prev/candidate/failed 存在性与哈希拍快照，回滚排空失败后目录完全不变；无回滚 Stop/Move；人工提示要求 sender 自行退出后按 README 恢复；锁释放，本次停止文件 token 相同才清理。另在 B 移动后补偿入口、R/B 切换前恢复失败收尾入口启动假进程，分别验证 drain/failure-drain 相同安全结果；CIM 查询抛错同样仅 Disable，不能当已排空 |
| T28 停止文件 owner 与强停前置 | 在正常 R/B 的 Restore-Tasks 前调试暂停，分别替换本次停止文件为其他 token、删除该文件；另在独立合成 harness dot-source lib，启动上述假进程后直接调用 Stop-Managed | owner 清理失败 5；harness 捕获拒绝异常 | 替换字节不变、缺失不重建/不删除，cleanup_failures 含 stop-file；token 不打印；直接 Stop-Managed 抛 Worker still running; refusing to force stop，未 Disable/Stop/杀进程。对成功排空记录 DRAINING sender → SENDER_DRAINED 后才 Stop；继续覆盖 T23 删除权限错误 |

T19/T21/T25 的失败收尾验收以本次安全决定为准：任何 Stop-Managed 前必须先成功 Wait-WorkerStopped；恢复/补偿/失败收尾无法排空时只能 Disable，不再 Stop/杀进程/改目录，WORKER_NOT_DRAINED 退出 5。上述假进程完全不调用 provider，不证明真实发送验收。T27 调试注入无法构造时记未覆盖，不提前启动假进程冒充回滚测试。


step8l 新增（保留 step8j 原 T28；本项为 step8l T28，待 Windows PowerShell 5.1 隔离合成验收）：

| 场景 | 准备与命令 | 退出码 | 验收 |
|---|---|---|---|
| T28 WORKER_NOT_DRAINED 后全 Disabled 手动回滚 | 准备可回滚的 `<id>`、完整旧目录和可信 prev-manifest.json；五任务均 Disabled 且无 Running，确认所有 `owner_push_admin.py run-worker` 启动器/子进程自行退出，sending=0；Web/ASR 不运行；执行 `B <id>`，立即记录 `$LASTEXITCODE` | 0 | 日志含 `READY_SKIPPED: web/asr were not running before` 与 MANUAL_ROLLBACK_READY；无 Web/ASR 健康轮询及 180 秒健康等待；五任务仍 Disabled、常驻任务不启动；rollback-*.json=ROLLED_BACK、exit_code=0；旧清单与 app 一致，rolledback 目录保留，本次停止文件和锁按 owner 清理。随后按 README 使用原发布 tasks-before.json 恢复并检查健康，单独留证 |

step9c 新增（以下 Windows 场景均需 Lead 在隔离 PowerShell 5.1 环境运行）：

| 场景 | 准备与命令 | 退出码 | 验收 |
|---|---|---|---|
| T29 两次不同前端发布保留旧分片 | 构造两份各有可信清单的包，第二份 index 引用新资源且少一个第一份 app 分片和一个 admin 分片；按 README 用两个新 ID 连续执行 R；原 Web/ASR 健康 Running | 两次均 0 | 第二次 retained.json 含缺失文件的相对路径与原 SHA256；同名候选资源不覆盖；日志 ASSETS_RETAINED 在 STOPPING 前，POSTVERIFIED 在 RELEASED 前；候选与最终树等于主清单并额外清单；postverify.json ok=true。旧 app/admin URL 仍 200 且哈希相等；打开第一版页面后第二次发布仍可加载旧分片。保存所有审计与哈希，不以 200 代替 SHA |
| T30 postverify 故障触发回滚/补偿 | 合成 R 到日志 STARTING 后、Wait-Ready 结束至 postverify 调用前调试暂停；仅在当前进程 `$c.web_host` 设错误值，继续。须记录命中 postverify 阶段；若 Wait-Ready 已因错误 Host 失败则未覆盖。另分别让引用资源返回错误字节、旧入口 Location 少查询串、匿名 tasks 返回 200；B 也注入一次 | R 自动回滚成功 3；B 补偿成功 3；恢复失败 5 | failure_stage=postverify，审计 ok=false 且对应项失败；R 日志 ROLLING_BACK、最终旧树等于 prev-manifest，失败新树完整保留；B 恢复操作前目录及清单。恢复原 Host 后核对任务、健康、锁和本次 stop 清理；排空失败只能 Disabled，不强杀、不移动；不能用发生在 readiness 的故障冒充本场景 |
| T31 按 README 人工恢复并独立检查 | 使用 WORKER_NOT_DRAINED 后五任务 Disabled 的隔离场景；sender 自行退出后，逐步执行 README 人工恢复 1–4：持锁、排空、停服务、验证旧清单、整目录改名、复验；按原 tasks-before 恢复任务并检查健康；运行独立 postverify，不带 retained，输出新名称 | 独立 Python 0 | 最终树与可信 prev-manifest 一致；原任务 Enabled/State 按快照恢复，一次性任务不主动 Start；postverify 文件 ok=true，HTML/引用资源/307 查询串/匿名 401 均通过；只清理自己创建的 stop/lock，保留所有完整目录；任一步失败记录实际状态，人工恢复未完成。第二次改名失败用刚保留的当前树还原；有 sender 时拒绝改名。无 Web 时单独 postverify 必须 1，不把 READY_SKIPPED 算成功 |

step8l T28 的全 Disabled B 退出 0 预期由本轮无条件 postverify 取代：Web 未运行时 B 将在 postverify 失败并走原补偿，预期 3（补偿失败为 5）；不主动启动原停用服务。全 Disabled 的目录人工恢复改按 T31。T25 追加 R 的 retain-assets/postverify、B 的 postverify 阶段故障：retain-assets 失败在任何停服务动作之前拒绝；postverify 失败必须进入既有回滚或补偿。finally 不删除 retained.json/postverify.json/candidate 或其他人的文件。

本地定向回归：test_retain_assets_and_extra_manifests；test_postverify_local_http 的 None / asset-sha / redirect-query / anonymous-200 四种参数。HTTP 测试使用 127.0.0.1 随机端口，若沙箱拒绝 bind，须由 Lead 在可绑定端口的环境重跑整个指定测试文件，不算公开检查通过。
