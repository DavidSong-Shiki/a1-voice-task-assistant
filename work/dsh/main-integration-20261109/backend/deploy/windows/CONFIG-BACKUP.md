# Windows 运行配置双份本机备份

切换发布前，以管理员身份执行。只备份 state 之外的运行配置，不替代数据库/state 备份；不停止、启动或禁用任何服务/任务，不下载到 Mac。两份在同一服务器，不提供机器或磁盘整体损毁保护。

```powershell
powershell.exe -NoProfile -File C:\A1\deploy\backup-config.ps1 -BackupId pre-release-20261125
```

ID 必须匹配 `[a-z0-9-]{3,40}`，且两份目标均不存在。复用 `C:\A1\deploy\release.lock` 的 CreateNew + 随机 token 互斥语义；锁已存在即退出 2，不删除别人的锁。不自动覆盖旧备份。

范围：

- `private/`：`C:\A1\private` 全部（包括 personal、restore-drill、deploy/a1svc.txt）。
- `asr/token.txt`：ASR 令牌。
- `deploy/`：部署目录，排除任意层级 `step*` 目录及其内容、`*.tar.gz`、`release.lock`；包括部署脚本和 `release.json`。
- `caddy/Caddyfile*` 和 `caddy/data/`：配置与证书/私钥。
- `tasks/*.xml`：A1-ASR、A1-Web、A1-Sender、A1-DirRefresh、A1-Backup、A1-Caddy 六个根目录计划任务的 XML 导出。

两份位置：

```text
C:\A1\backups\config\pre-release-20261125
C:\A1\backups\config-second\pre-release-20261125
```

每份有 `manifest.json`，记录创建时间、逐文件相对路径、来源、字节数和 SHA256。XML 临时来源路径在完成后删除。最终目录及每个子项关闭 ACL 继承，只允许 SYSTEM、Administrators 完全控制，不给 a1svc 权限。导出临时目录从创建时即使用上述 ACL。在写入任何文件（包括锁）前，先确保 `C:\A1\backups\config` 与 `C:\A1\backups\config-second` 存在且 ACL 受保护，仅 SYSTEM/Administrators 完全控制并向子项继承；不存在时以该 ACL 创建，既有 ACL 不符时先 Set-Acl 修正，再读回校验，失败退出 2。Python 的 snapshot/copy-verify 临时 stage 分别创建在这两个受保护父目录内，复制期间即继承受限权限；最后仍逐项 Protect。第二份不再使用发布的 second-copy 目录。

成功退出 0，最终 JSON 给出两份路径、文件数和总字节；失败退出 2，只报告固定阶段标记，不打印异常、XML、令牌或文件内容。Python 工具成功 0、操作失败 1、参数错误 2，输出一行 JSON。读取源文件与比对均使用 SHA256；不跟随链接，发现符号链接/重解析点即拒绝。源在运行中可变，复制后会重算源哈希；这不是多文件事务快照，应在配置无人工变更时运行。

失败时，Python 删除自己的未发布临时目录；PowerShell 删除本轮已成功创建但整体未完成的输出、任务导出临时目录，最后仅在 token 匹配时释放锁。预先存在的输出和锁保留。若清理失败，会输出 `*_CLEANUP_FAILED` 并退出 2，管理员须先核实归属再清理；不要自动移除未知 token 的锁。若备份已完整完成而最后临时目录/锁清理失败，两份完整输出保留，退出仍为 2。

## 独立校验

管理员在服务器本机执行，每次确认 `$LASTEXITCODE -eq 0` 且 JSON 中 `ok` 为 true：

```powershell
$python = 'C:\A1\web-venv\Scripts\python.exe'
$tool = 'C:\A1\deploy\config_backup.py'
& $python $tool verify --root C:\A1\backups\config\pre-release-20261125
$LASTEXITCODE
& $python $tool verify --root C:\A1\backups\config-second\pre-release-20261125
$LASTEXITCODE
```

`missing`、`extra`、`mismatch` 分别统计缺失、多余、大小/哈希变化的文件；空目录被保留但不计文件数或纳入逐文件完整性判定。manifest 自身格式会校验，第二份的 manifest 也与第一份逐字节比较；没有外部签名，不能用于证明备份未被管理员连同 manifest 一起修改。

底层 snapshot 的 SPEC 是非空 JSON 数组，每项为 `{"src":"绝对路径","dest":"相对/名称","exclude":["glob"]}`；目录 glob 使用 `/`，不区分大小写，匹配目录会排除后代；以 `/` 结尾的模式只匹配目录，例如 `step*/` 排除 step1/，保留 step-live.ps1 文件。CLI 不展开源路径通配符，Caddyfile* 由 PowerShell 枚举。目标父目录须已存在，输出须不存在；同级临时目录完成后改名发布。

## 人工恢复一个文件

1. 以管理员身份选定 ID，按上节校验两份；失败即停止，先查明完整性问题。不要凭文件名挑选未校验副本。
2. 明确备份相对路径和原绝对路径，例如 `private/personal/example.json` 对应 `C:\A1\private\personal\example.json`；确认 manifest 的 `source`。恢复任务 XML 需另行审查、注册任务，本流程不自动注册；恢复证书需整体审查关联文件。
3. 安排维护窗口。若文件使用方需停止，人工记录其任务 Enabled/State，先 Disable 再停止，确认相应进程已退出。不要运行本脚本来停服务。
4. 在服务器本机将当前文件复制为独立的回退文件，保持原目录受限 ACL。不要把文件输出到终端或带离服务器。
5. 把备份文件复制到原文件同目录的临时名，使用 `Get-FileHash -Algorithm SHA256` 与 manifest 对应 SHA256 比较。保存原文件 `Get-Acl`，对临时文件 `Set-Acl` 应用原 ACL（备份 ACL 不含 a1svc，不能直接沿用为运行文件权限）。确认仅必要身份能读。
6. 哈希和 ACL 都正确后，在同一目录替换目标文件（存在的目标可用 `[IO.File]::Replace($tempPath, $targetPath, $rollbackPath)`，回退路径必须新建；不存在的目标可用 `[IO.File]::Move`）。不原地编辑内容。再次检查目标 SHA256、ACL，按记录恢复任务状态，并检查使用方健康。失败时先停止使用方，再恢复回退文件和原 ACL。
7. 记录恢复 ID、相对路径、哈希比较结果、ACL 与健康检查结果；记录中不得包含内容。确认服务正常后按保留策略处理回退文件。

## Lead 的 Windows 验收场景（待实机执行）

1. **解析与正常备份**：先分别测试父目录不存在、已受限、以及既有宽 ACL 三种布局；在 snapshot/copy-verify 开始复制时暂停，读回两个父目录与 stage ACL，证明 a1svc/普通用户无法读取。修正 ACL 或读回校验失败必须在锁/XML/spec/密钥写入前退出 2；强制中断后的 stage 仍须不可读取。Windows PowerShell 5.1 用 Parser.ParseFile 检查 `backup-config.ps1`；新 ID 正常执行，断言退出 0、两份路径/文件数/字节输出、六份 XML 可解析、范围及排除正确，两次 verify 均为 0。检查两份全部 ACL 只有 SYSTEM/Administrators、无继承、a1svc 无读取权限；所有任务原 Enabled/State 保持不变，锁和临时目录消失。
2. **锁已存在及旧输出**：先创建带已知 token 的 release.lock，执行新 ID，断言退出 2、锁字节未变、没有新输出；移除测试锁。再使用已有 ID，断言两份内容/manifest/ACL 均未变化。脚本不自动破锁。
3. **第二份校验失败**：仅在服务器隔离演练目录/复制脚本上给 copy-verify 注入复制后单文件损坏，在校验阶段确认故障实际命中（记录固定阶段标记，不记内容）；断言退出 2、第一份本次输出与第二份临时目录均删除、旧备份保留、锁只按 token 释放、任务状态不变。对 ACL 设置失败、任务导出失败、锁 token 被替换也分别注入：失败退出 2、无内容日志、未知锁不删。不得在正式备份中随机改动文件；实际注入未命中则不算覆盖。
4. **单文件恢复演练**：在受限演练目录构造一个配置文件及原 ACL，备份后修改该演练文件；按人工步骤 1–7 校验、留回退副本、临时文件复制、哈希比较、恢复原 ACL、同目录替换，再验证内容哈希与原值一致且 a1svc 权限符合原 ACL。演练失败后测试回退；保留操作/哈希/ACL证据，禁止记录配置内容。正式私钥和令牌不作为演练输入。
5. **Windows 特有拒绝路径**：源目录放 junction/reparse point，确认拒绝且无本次输出；无 symlink 权限不等于此项通过。核对无管理员权限时的 ACL 失败处理、清理标记及退出 2。Mac 测试不代替以上验收。
