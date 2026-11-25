# Windows 合成每日推送策略

只用于隔离的合成/测试 state。private config 的 organization_id 必须以 `SYNTHETIC-` 或 `TEST-` 开头；state 路径（含解析后的路径）含 `restore-drill` 时拒绝。组织名前缀只是防误用闸，不证明凭据是假的：操作者必须确认配置使用假 app secret、outbox 为空，不连接真实推送环境。工具的只读绑定检查读取 app secret 以计算配置摘要，不输出配置或子进程日志；现有 owner_push_admin.py 仍会在本地校验配置与授权（包括读取 secret 以验证配置摘要），这三个管理操作不发起网络请求。

工具可随 backend 保存在 `deploy\windows`，也可独立放在 `C:\A1\deploy`。默认 app-root 是该文件上两级的 backend 根；独立放置时必须传 `--app-root C:\A1\app`。工具先解析参数，再从 app-root/src 导入 app 模块，并调用该根下的 owner_push_admin.py，不依赖 PYTHONPATH。导入失败输出 `APP_IMPORT_FAILED`，退出 2。使用 backend 对应的 Python 环境。Windows 的 config 目录和新文件必须继承现有私有 ACL，仅允许服务账号及管理员/SYSTEM 按需访问；POSIX 创建模式为 0600，Windows 的 chmod 不等于 ACL 设置。

install 与 remove 均在任何写入/admin 调用前，使用无副作用的 `personal_policy.configuration(private_config)` 校验配置并计算摘要，读取 state.json 与 config/personal-policy.json，要求 configuration_sha256、owner_scope_sha256、instance_id 分别匹配摘要、scope_hash(cfg)、state.json 的 instance_id。任一缺失、无效或不匹配，输出 `{"state":"blocked","code":"STATE_CONFIG_UNBOUND"}`、退出 2，不写文件、不调用 admin，不调用 active/fence。组织前缀与 restore-drill 拒绝仍保留。操作者必须在运行期间保持配置和 state 绑定不变。

## 安装前停 sender

在管理员 PowerShell 5.1 中填写下列合成路径。保留原任务 Enabled/State，测试结束后恢复。不得启动原本未运行的一次性任务。

```powershell
$Python = 'C:\A1\web-venv\Scripts\python.exe'
$AppRoot = 'C:\A1\app'
$State = 'C:\A1\synthetic-state'
$Private = 'C:\A1\private\synthetic-personal-config.json'
$Tool = Join-Path $AppRoot 'deploy\windows\synthetic_push_policy.py'
$SenderBefore = Get-ScheduledTask -TaskName 'A1-Sender'
$SenderWasEnabled = [bool]$SenderBefore.Settings.Enabled
$SenderWasRunning = ($SenderBefore.State -eq 'Running')
Disable-ScheduledTask -TaskName 'A1-Sender' | Out-Null
```

先 Disable，防止每分钟触发/失败重启。按现有停止文件排空流程创建 `<state>\config\owner-push-worker.stop` 并等待 sender 自行退出；已有停止文件时先核对来源，不覆盖。用 `Get-CimInstance Win32_Process` 检查所有匹配此 state 的 `owner_push_admin.py run-worker` Python 启动器及其实际 Python 子进程均为 0，随后 `Stop-ScheduledTask -TaskName 'A1-Sender'`。不要仅检查 venv 启动器；不要强杀未知在途推送。确认停止后，仅移除自己为本次排空创建的停止文件。install 的 approve-daily 也会获取 sender 锁，sender 仍在运行会安装失败并补偿。

## install，再 Enable + Start

```powershell
$SavedErrorAction = $ErrorActionPreference
try {
    $ErrorActionPreference = 'Continue'
    & $Python $Tool install --state-dir $State --private-config $Private --app-root $AppRoot
    $InstallRc = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $SavedErrorAction
}
if ($InstallRc -ne 0) { throw 'Synthetic policy install rejected; inspect JSON before continuing.' }
Enable-ScheduledTask -TaskName 'A1-Sender' | Out-Null
Start-ScheduledTask -TaskName 'A1-Sender'
```

install 写 v3 `owner_daily` 策略，绑定当前 personal-policy 的 generation/configuration_sha256 与 private config 的 scope_hash；agent_id=123，每日总额 10、employee/leader 各 5、最小间隔 30 秒、事件最长年龄 120 秒、无到期时间。它依次执行 approve-daily 和 daily-enable。重复 install 返回 `POLICY_EXISTS`，保留原文件；不会覆盖或自动续授权。

安装成功后再检查 A1-Sender 常驻，并执行停止文件排空、单实例、杀测试子进程后的恢复场景。只能在上述合成隔离前提下执行故障注入；本工具不执行 sender、不清空 outbox，也不自动管理任务。这些 Windows 行为必须另行实测，不能从本地 Python 测试推断。

## 测试后 remove 与恢复任务

再次先 Disable A1-Sender，按上述停止文件流程排空并确认两个 Python 层级均已退出，再 Stop；只清除本次创建的停止文件。

```powershell
$SavedErrorAction = $ErrorActionPreference
try {
    $ErrorActionPreference = 'Continue'
    & $Python $Tool remove --state-dir $State --private-config $Private --app-root $AppRoot
    $RemoveRc = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $SavedErrorAction
}
if ($RemoveRc -ne 0) { throw 'Synthetic policy removal needs review; inspect JSON before restoring tasks.' }
if ($SenderWasRunning) {
    Enable-ScheduledTask -TaskName 'A1-Sender' | Out-Null
    Start-ScheduledTask -TaskName 'A1-Sender'
}
if ($SenderWasEnabled) {
    Enable-ScheduledTask -TaskName 'A1-Sender' | Out-Null
} else {
    Disable-ScheduledTask -TaskName 'A1-Sender' | Out-Null
}
Get-ScheduledTask -TaskName 'A1-Sender' | Select-Object TaskName, State
```

remove 先验证策略 `authorization_ref == synthetic:owner-daily`，不符返回 `NOT_OURS`，保留文件和控制记录；验证后先 daily-disable，再删除策略。策略已不存在时仍调用 daily-disable，可重复用于补偿。禁用失败也继续删除本工具策略，但返回 2，JSON 的 daily_disabled=false 表示控制记录尚未确认禁用；保持任务禁用，修正配置/数据库问题后重跑 remove，不能把删除文件当作禁用成功。保留每日控制/额度/审计记录，不重置计数或未知状态。

所有正常调用输出一行 JSON，成功 0、拒绝/失败 2。install 的写入、approve 或 enable 失败时尝试 daily-disable 并删除本次创建的策略，返回失败阶段及补偿状态；不输出子进程 stdout/stderr。若补偿失败或进程被强杀/断电，保持 sender 禁用，检查策略归属和 JSON 状态，重跑 remove 完成禁用及删除，再恢复原任务状态。`POLICY_EXISTS` 时不要直接删文件重试；应先核对归属并用 remove。工具不更改任务状态，人工操作中断时也必须按记录恢复 Enabled/State；异常退出无法依赖 finally 自动恢复 Windows 服务。
