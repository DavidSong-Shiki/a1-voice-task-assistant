# Windows 代码发布与回滚

仅切换代码目录，不迁移数据库、不写私密配置、不自动还原 state。需要管理员 PowerShell 5.1+、Python 3.11、curl.exe。运行账号应能管理任务、进程、ACL 和部署目录；a1svc 继续只读代码。A1-Caddy 不停。

1. 将本目录的 `release_tool.py`、`release-lib.ps1`、`release.ps1`、`rollback.ps1` 放到 `C:\A1\deploy`，必须在 app 外。把 example 另存为 `C:\A1\deploy\release.json`，核对 state 与 run-web.cmd 的 state 一致，任务调用的代码目录与 app_root 一致。配置及工具只允许管理员/SYSTEM 写；不把配置内容写进日志。releases_root 与 app_root 必须同卷且都不是重解析点。备份两个位置不得相同或互相嵌套；目前同盘两份只防副本损坏，不防磁盘损坏。
2. 在开发机按指定提交生成 `git archive <commit>:work/dsh/main-integration-20261109/backend` 的 tar.gz，并从该提交的独立导出目录用 `python release_tool.py manifest --root <export> --out <manifest.json>` 生成清单。清单放 export 外且必须尚不存在。保留可信 SHA256；不要从待发布目录反向生成“正确”清单。
3. 在 Windows 管理员 PowerShell 中执行（合成示例）：

```powershell
powershell.exe -NoProfile -File C:\A1\deploy\release.ps1 -Package C:\A1\deploy\app.tar.gz -PackageSha256 <64位可信SHA256> -Manifest C:\A1\deploy\app-files.sha256.json -ReleaseId rel-20261125-01
$LASTEXITCODE
powershell.exe -NoProfile -File C:\A1\deploy\rollback.ps1 -ReleaseId rel-20261125-01
$LASTEXITCODE
```

发布 ID 每次用新值，包括失败后重试、回滚后再发布。工具不删除 prev、failed、rolledback、备份或发布记录。已有 `app.prev-d2cadc0` 保留；它没有本工具生成的 prev-manifest，不能直接用本工具手动回滚。成功手动回滚会消耗对应 prev 名称；当前版保留在 `app.rolledback-<时间>-<随机后缀>`，再发布需用包和新 ID。

发布退出码：0 成功；2 停切换前拒绝且已恢复任务；3 自动回滚成功；4 锁已存在；5 恢复失败须人工处理。手动回滚：0 就绪；2 切换前停机/排空失败但恢复完成；3 预检失败或移动后失败且补偿完成（rollback-<时间>-<随机后缀>.json 的 original_restored 表示是否恢复了操作前版本）；4 锁占用；5 恢复或清理失败。PowerShell 参数绑定错误通常为 1；测试故障未授权为 2。Python 子命令成功 0、执行失败 1、参数错误 2；均输出单行 JSON。

原五任务 Enabled/State 全部保存到 tasks-before.json。常驻 A1-ASR/A1-Web/A1-Sender 恢复原 Enabled/Running；一次性 A1-DirRefresh/A1-Backup 仅恢复 Enabled，恢复时不 Start、不 Stop，快照 Running 后自然结束不影响就绪。正常发布、手动回滚及所有恢复/补偿路径仅检查快照中原 Running 的 Web 200、ASR ready；两者原本均未运行时记录 `READY_SKIPPED: web/asr were not running before`，健康检查通过，仍保留任务 Enabled/State 一致性检查，不为门禁开启原本未运行的服务；恢复或就绪失败先重新排空，再尝试 Stop-Managed，退出 5，结果记录实际状态。

顺序为 preview 检查两项 sending=0（每次 preview 最长 60 秒）→ 快照落盘 → CreateNew 创建 `<state_dir>\config\owner-push-worker.stop` → 每 2 秒轮询，等待所有 owner_push_admin.py run-worker 的 Python 启动器/子进程退出（最长 sending_wait_seconds）→ Disable/Stop。依赖 worker 的停止文件协作实现；未排空不进入正常 Stop-Managed。排空超时按切换前失败恢复、退出 2。恢复任务前及 finally 兜底仅在随机 owner token 读回一致时删除本次停止文件；缺失/不匹配记录 cleanup_failures，不删除替换文件；已有停止文件拒绝且保留。补偿前再次协作排空；补偿/恢复/失败收尾排空超时或查询出错时，只尝试 Disable 全部受管任务，不 Stop、不杀进程、不再改目录；结果 WORKER_NOT_DRAINED、退出 5，failure_stage 记录失败阶段。先等待 sender 自行退出，人工确认所有 run-worker Python 启动器/子进程为 0，再按下述恢复步骤核对完整目录与清单、空 gate、任务快照及健康；不得强杀在途 sender 或重发未知推送。

锁文件以 CreateNew 创建并写入随机 owner token；退出读回一致才删除，不匹配的锁保留。管理目录必须仅允许 Administrators/SYSTEM 写，不能在操作中手动替换锁或停止文件。进程被强制终止/断电时 finally 无法执行：先人工核对没有发布进程及目录状态，再处理遗留锁，不能直接删锁重跑。两次整目录改名间存在短暂 app 路径空窗，任务全部禁用且进程清空；异常会尝试改回，不进行文件覆盖。突然断电不在自动补偿保证内，按控制台人工恢复步骤处理。

所有配置路径 GetFullPath 后去尾分隔符，拒绝卷根；prev/failed/rolledback 均以 app 父目录和叶名构造同级绝对路径。manifest 仅排除含 `__pycache__/` 目录段的 `.pyc`；verify-tree 的固定开关 `--ignore-pycache` 仅忽略未被可信清单列出的此类缓存，普通目录 `.pyc` 始终核验，不再接受 --ignore-glob。

日志与 result.json 位于 `releases_root\<id>`；手动回滚逐次保留 `rollback-<时间>-<随机后缀>.json`，不覆盖发布 result.json。配置/锁/已有 ID 等早期拒绝在 deploy 下独立 `attempt-<时间>-<随机后缀>\result.json`（回滚为 rollback-attempt-*）留证；不覆盖既有发布记录。结果含 state、失败阶段、退出码、实际任务、app/prev/failed/rolledback 路径及存在性、停止文件与锁清理后的存在性。参数绑定错误发生在脚本执行前，无法写结果；文件系统/ACL 阻止写结果时保留控制台并退出 5，不能承诺断电或 IO 故障下结果必达。备份 manifest.json 的 files 不含自身，记录数据库 records 数、时间与来源。正常流程日志写失败会触发失败补偿；恢复流程日志写失败仅在控制台报 STATUS_LOG_WRITE_FAILED，继续恢复并保留控制台证据。自动/手动回滚失败会先排空再尝试停全部受管任务；无法证明排空则仅禁用任务并等待人工处理，禁止恢复数据或重发未知推送。测试故障仅在合成 release.json 的 allow_test_faults=true 时使用，完成后改回 false。


## WORKER_NOT_DRAINED 后的人工恢复

1. 等 sender（`owner_push_admin.py run-worker`）自行退出，用 `Get-CimInstance Win32_Process` 确认匹配的 Python 启动器及子进程均为 0；不要强杀、重发或在退出前移动目录。
2. 确认对应旧目录及 `prev-manifest.json` 存在后，运行 `powershell.exe -NoProfile -File C:\A1\deploy\rollback.ps1 -ReleaseId <id>`，立即检查 `$LASTEXITCODE` 为 0。此时五任务保持 Disabled；回滚按本次 Disabled 快照恢复任务，记录 `READY_SKIPPED: web/asr were not running before`，不会自动启用服务。
3. 按原发布的 `releases_root\<id>\tasks-before.json` 恢复各任务 Enabled（不要用本次全 Disabled 的 `rollback-tasks-before-*.json`）；仅对原 State=Running 的 A1-ASR/A1-Web/A1-Sender 调用 `Start-ScheduledTask`，必要时先临时 Enable，Start 后再恢复原 Enabled。A1-DirRefresh/A1-Backup 只恢复 Enabled，不主动 Start。逐项核对 Enabled/State。
4. 检查 Web `/healthz` 返回 200，ASR 健康返回 `status=ready`；ASR token 只在进程内读取并经 `curl --config -` 的 stdin 传入，不写命令行或日志。
