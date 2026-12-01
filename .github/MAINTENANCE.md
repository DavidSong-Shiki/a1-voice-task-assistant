# A1 语音任务助手 · 维护手册

> 面向接手维护的同事。读完这份文档，应该能看懂系统怎么搭起来的、去哪里看问题、怎么安全地改代码和发布。
> 最后更新：2026-11-30（线上版本 `rel-20261130-aiusage`，代码提交 `080362d`）。

本仓库是**私有**仓库，只放源码。生产配置、钉钉凭据、模型 Key、业务数据和备份都在服务器上，不在仓库里，也**不要**提交进来。

---

## 目录

1. [一图看懂](#1-一图看懂)
2. [代码结构](#2-代码结构)
3. [生产服务器](#3-生产服务器)
4. [钉钉应用](#4-钉钉应用)
5. [大模型与语音识别](#5-大模型与语音识别)
6. [本地开发与测试](#6-本地开发与测试)
7. [发布流程（最重要）](#7-发布流程最重要)
8. [回滚](#8-回滚)
9. [备份与恢复](#9-备份与恢复)
10. [日常运维与排查](#10-日常运维与排查)
11. [安全与数据规则](#11-安全与数据规则)
12. [已知坑](#12-已知坑)
13. [待办与历史](#13-待办与历史)
14. [交接清单](#14-交接清单)

---

## 1. 一图看懂

```
钉钉（手机/电脑）
  ├─ 工作台微应用  https://101.132.195.93/app/
  ├─ 机器人卡片    链接到 /app/?task_id=...
  └─ 管理中心      https://101.132.195.93/admin/
          │  HTTPS
          ▼
Windows Server 2022（阿里云上海 ECS，101.132.195.93）
  A1-Caddy   公网 80/443，Let's Encrypt IP 证书自动续期，反向代理到 127.0.0.1:8334
  A1-Web     FastAPI 后端 + 静态前端（personal_runner.py，端口 8334）
  A1-ASR     本机语音识别 SenseVoice（127.0.0.1:18765，带 token）
  A1-Sender  钉钉机器人消息发送 worker（owner_push_admin.py run-worker）
  A1-DirRefresh 每 15 分钟刷新钉钉通讯录
  A1-Backup  每天 03:30 备份
          │
          ├─ SQLite 业务库  C:\A1\state\personal\live\data\trial.sqlite3
          ├─ 录音与附件    C:\A1\state\personal\live\media、feedback
          └─ 模型调用账本  C:\A1\state\budget-live\data\live-model-budget.sqlite3
          │
          ▼ 出网
  钉钉开放平台（登录、通讯录、机器人）
  大模型服务商（DeepSeek / 通义 / 豆包 / 混元 / 文心 / MiniMax，管理中心里切换）
```

**一次语音下派的流程**

1. 在工作台按住录音，录音上传到后端（`leader_console.py`、`native_audio.py`）。
2. 本机 ASR 把录音转成文字（`asr_windows/asr_service.py`），**录音不出服务器**。
3. 文字连同通讯录姓名发给大模型，提取任务、负责人、截止时间、交付物（`live_model.py`、`voice_model.py`）。
4. 后端按通讯录确认负责人（`directory_recipients.py`、`person_phonetics.py`）：有歧义一律让下派人自己选，绝不靠猜。
5. 确认后建任务，机器人发卡片给负责人（`task_events.py` → `owner_push.py` → A1-Sender）。
6. 负责人在工作台接收、反馈进度、提交，领导验收。

键盘输入的“文字指令”走同一套模型和确认逻辑（`text_dispatch.py`）。

---

## 2. 代码结构

| 目录 | 内容 |
| --- | --- |
| `work/dsh/main-integration-20261109/backend` | 后端（Python 3.11 + FastAPI + SQLAlchemy + SQLite），也是**发布包的根目录** |
| `backend/src/app/` | 业务代码，约 86 个模块 |
| `backend/tests/` | pytest 测试，约 1700 项，全部用合成数据 |
| `backend/tools/` | 离线运维工具（状态校验/备份/恢复、按人删除任务等） |
| `backend/deploy/windows/` | Windows 发布、回滚、配置备份脚本 |
| `backend/asr_windows/` | 本机语音识别服务 |
| `backend/web/app/` | 工作台前端构建产物（发布时会重新构建，见第 7 节） |
| `backend/web/admin/` | 管理中心构建产物（**需要手工构建并提交**，见第 7 节） |
| `work/dsh/main-integration-20261109/frontend` | 工作台前端（React 18 + TypeScript + antd-mobile，手机优先） |
| `work/admin-center-return-20261109` | 管理中心前端（React 18 + Vite，纯 JSX） |

**后端入口与关键模块**

| 文件 | 作用 |
| --- | --- |
| `personal_runner.py` | 生产启动入口（A1-Web 运行它） |
| `owner_push_admin.py` | 机器人消息 worker 和发送相关运维命令 |
| `directory_refresh_runner.py` | 通讯录刷新（A1-DirRefresh） |
| `src/app/demo_mvp.py` | 任务/指令的核心存储与 API（名字是历史遗留，实际就是正式业务） |
| `src/app/personal_auth.py` | 钉钉免登会话、旧地址 307 跳转到 `/app/` |
| `src/app/admin_center.py` | 管理中心全部后端接口 |
| `src/app/admin_model.py`、`model_catalog.py`、`model_settings.py` | 管理中心“模型与密钥”：服务商目录、Key 存储、启用检测 |
| `src/app/admin_ai_usage.py` | 管理中心“AI 用量”看板接口（只读账本） |
| `src/app/live_model.py`、`live_model_budget.py` | 实际调用大模型、逐次记账 |
| `src/app/voice_model.py` | 发给模型的提示词、返回 JSON 的校验 |
| `src/app/text_dispatch.py` | 文字指令 |
| `src/app/directory_recipients.py`、`person_phonetics.py` | 负责人姓名匹配规则（同音、近音、别名） |
| `src/app/owner_push.py`、`owner_push_worker.py` | 机器人消息队列与发送 |
| `src/app/task_index.py` | 任务索引表（列表、筛选、统计） |
| `src/app/member_departure.py` | 离职人员处理与自动归档 |
| `src/app/user_feedback.py` | 问题反馈（上传附件，管理中心查看） |
| `tools/state_cli.py` | 状态目录校验函数 `validate_db`（服务启动时会调用）、备份、恢复 |

**数据模型**：所有业务记录都在 `records` 表（`id, organization_id, kind, dedup, data(JSON), version, created_at`），用 `kind` 区分类型（task、task_request、input、leader_recording、text_command、mvp_notice……）。另有 `task_index`、`task_archive_marks`、`executions` 表。

> ⚠️ **启动校验很严格。** `tools/state_cli.py` 的 `validate_db` 会检查每条记录的类型和来源字段。任何直接写库的代码或工具，写出的记录必须和应用自己写的一样，例如 `data` 里要有 `source_kind='demo_mvp'`、`synthetic=true`。否则 Web、Sender、DirRefresh 都会启动失败（退出码 2）。2026-11-30 就因为这个停机过 6 分钟。

---

## 3. 生产服务器

| 项 | 值 |
| --- | --- |
| 云 | 阿里云 ECS，华东 2（上海），Windows Server 2022 |
| 公网 IP | 101.132.195.93（没有域名，证书是 Let's Encrypt 的 IP 短期证书，由 Caddy 自动续期） |
| 登录 | OpenSSH，账号 `Administrator`，**只允许密钥登录**；或阿里云控制台远程连接 |
| 服务账号 | `a1svc`：非管理员，所有计划任务以它运行 |
| 磁盘 | C 盘约 1 TB，已用约 52 GB |

**怎么给新同事开 SSH**：把对方的公钥追加到服务器 `C:\ProgramData\ssh\administrators_authorized_keys`（这个文件的权限只能是 Administrators 和 SYSTEM），然后用 `ssh Administrator@101.132.195.93` 登录。

**目录布局**

```
C:\A1\
  app\                 当前运行的代码（发布时整目录替换）
  app.prev-<发布ID>\    每次发布前的旧版本（回滚用，可定期清理只留最近 3 个）
  deploy\              发布工具 release.ps1 / rollback.ps1 / release_tool.py / release.json，各服务启动脚本 run-*.cmd，daily-backup.py
  releases\<发布ID>\    每次发布的日志、result.json、postverify.json
  state\personal\live\ 生产状态目录：data\trial.sqlite3（业务库）、media（录音）、feedback、config、logs
  state\budget-live\   模型调用账本 data\live-model-budget.sqlite3
  private\live\        私密配置（只有管理员/服务账号能读）
     personal\private.json        钉钉应用凭据、组织、负责人范围等
     personal\admin-password.json 管理中心 admin 密码的 scrypt 哈希
     live-model\automation-live.json、deepseek-key.raw  模型配置与旧 DeepSeek Key
     model-settings\settings.json 管理中心里保存的模型选择和各家 Key
  asr\                 语音识别模型、token.txt、run-asr.cmd
  caddy\               caddy.exe、Caddyfile、证书数据
  backups\             每日备份 a1-native-*.zip（保留 14 份）、发布前备份 releases\、second-copy\
  logs\                web.log、sender.log、asr.log、dir-refresh.log、backup-last.json
  web-venv\、asr-venv\、python311\、bin\ffmpeg.exe
```

> `state\personal\synthetic`、`live-rehearsal`、`restore-drill` 和 `state\budget-drill`、`budget-live-rehearsal` 是迁移演练留下的合成或演练数据，线上不用。
> `C:\A1\asr-eval`（约 12 GB）是语音识别评测数据，可以删掉。

**计划任务**（任务计划程序里能看到，名字都以 `A1-` 开头）

| 任务 | 运行什么 | 触发 |
| --- | --- | --- |
| A1-Caddy | `caddy\run-caddy.cmd` | 开机 + 每分钟保活 |
| A1-Web | `deploy\run-web.cmd` → `personal_runner.py --port 8334` | 开机 + 每分钟保活 |
| A1-ASR | `asr\run-asr.cmd` → `app\asr_windows\asr_service.py` | 开机 + 每分钟保活 |
| A1-Sender | `deploy\run-sender.cmd` → `owner_push_admin.py run-worker` | 开机 + 每分钟保活 |
| A1-DirRefresh | `deploy\run-dir-refresh.cmd` | 开机 + 每 15 分钟 |
| A1-Backup | `deploy\daily-backup.py` | 每天 03:30 |
| A1-WSL1-Supervisor | **已禁用，不要启用**（WSL1 会导致蓝屏） | — |

各 `run-*.cmd` 都是“运行 → 退出后等 60 秒 → 再运行”的循环。服务挂掉会自己拉起来；要真正停下，得在任务计划程序里禁用并结束任务。

**香港旧服务器 47.242.109.219**：2026-11-25 已切换到 Windows。2026-12-01 已从香港机上彻底移除 A1（服务、容器、镜像、数据和配置全部删除，未留快照），该机器转作他用，与 A1 无关。早期机器人消息里的 `47.242.109.219/...` 链接已失效，无法修复。

---

## 4. 钉钉应用

| 项 | 值 |
| --- | --- |
| 组织 corpId | `ding6b91cd20d2cb00bb` |
| 应用 | 企业内部应用“A1语音任务助手”，unifiedAppId `4dedcf9c-f402-4a0e-b6c5-2d742d37c7cc` |
| 首页 / 重定向地址 | `https://101.132.195.93/app/` |
| 端内免登地址 | 只保留 `https://101.132.195.93` |
| 登录方式 | `dd.requestAuthCode` 免登 |
| 机器人 | Stream 模式，卡片链接 `/app/?task_id=` |
| 当前版本 | 1.0.18 |

- 应用的 AppKey、AppSecret 在服务器 `private\live\personal\private.json` 里，**不在仓库**。
- 改首页、免登地址、可见范围这类设置，在钉钉开发者后台修改，然后“发布新版本”才生效。
- IP 白名单保持为空。
- 管理中心里的“人员与权限”决定谁能用、能下派给谁，数据来自钉钉通讯录，每 15 分钟同步一次。

---

## 5. 大模型与语音识别

**语音识别（ASR）**：本机 SenseVoice，模型在 `C:\A1\asr\model`，离线运行（`HF_HUB_OFFLINE=1`）。只在 127.0.0.1 监听，用 `asr\token.txt` 鉴权。

**大模型**：在管理中心“模型与密钥”切换，修改对新请求立即生效。

| 服务商 | 状态 | 说明 |
| --- | --- | --- |
| DeepSeek | 在用 | `deepseek-flash` |
| 通义千问（阿里云百炼） | 可用 | `qwen3.8-flash` / `qwen3.7-plus` |
| 豆包（火山方舟） | 可用，未用真实 Key 验证 | `doubao-seed-2-1-lite-260915` 等 |
| 腾讯混元（TokenHub） | 可用，未用真实 Key 验证 | `hy4-flash` / `hy3`，模型要先在控制台开通 |
| 百度文心（千帆） | 可用，未用真实 Key 验证 | `ernie-5.5-flash-preview` |
| MiniMax | 可用，未用真实 Key 验证 | `MiniMax-M3` |
| Kimi | 暂不支持 | 新账号只有一直深度思考的 K3 模型，无法关闭思考 |

- **服务商目录在 `src/app/model_catalog.py`**：URL、模型 id、价格（`in_cents`/`out_cents` = 人民币“分”每百万 tokens）、关闭思考的参数。
- 加服务商或换模型就改这个文件。价格要按官网填（宁高勿低），再补 `tests/test_model_providers_cn.py`。
- **安全规则**（`live_model.py`）：
  - 服务商返回的模型名必须和所选完全一致。服务商若固定返回带版本号的名字，给该模型加 `aliases`，不要放宽比较。
  - 返回里不能有思考内容或工具调用。
  - 输出不超过 4096 tokens。
  - 用量不合法时，这次调用记为“结果未知”，不派任务。
- 保存 Key 时会先发一次小请求测连接，通过才启用，失败不会切换。
- **AI 用量**：管理中心“AI 用量”页读账本 `live-model-budget.sqlite3`，只读。花费只算已结算的调用；“结果未知”的单独计次，不计入花费。
- **成本控制**：目前没有金额上限（只受各服务商账户余额限制）。

---

## 6. 本地开发与测试

**后端**（Python 3.11+）

```bash
cd work/dsh/main-integration-20261109/backend
python -m venv .venv && source .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock.txt
python -m pip install pytest
PYTHONPATH=src python -m pytest -q -p no:cacheprovider tests          # 全量，约 10 分钟
PYTHONPATH=src python -m pytest -q -p no:cacheprovider tests/test_model_switch.py   # 单个文件
```

测试只用合成数据，不连钉钉、不调真实模型（HTTP 全部用 `httpx.MockTransport`）。**全量 0 失败是发布前提。**

**工作台前端**

```bash
cd work/dsh/main-integration-20261109/frontend
npm ci
npm run dev                      # http://127.0.0.1:5189
npx tsc --noEmit                 # 类型检查
node checks/compat.test.mjs      # 旧内核 JS 补丁
node checks/css-compat.test.mjs  # dvh 回退写法
```

**管理中心**

```bash
cd work/admin-center-return-20261109
npm install
npm run dev                      # http://127.0.0.1:5200/admin/
```

**浏览器兼容**：最低 Chromium 88 / Safari 14.1（旧安卓和钉钉内置浏览器）。

- 新 JS API 在 `frontend/src/compat.ts` 里补。
- 每条 `dvh` 前紧挨一条 `vh` 回退。
- `color-mix()` 先写固定颜色。
- `:has()` 要配一个 class 写法。

**写代码的约定**

- 能复用就复用，不要顺手重构或加新抽象。
- 改行为时同步改测试：改了文案、字段、错误码，要 grep `backend/tests` 和 `frontend/checks` 里的引用。
- 涉及权限、状态、上传、备份、打包、对外接口的改动，建议找人复审后再发布。
- 直接写数据库的工具，测试里要调用真实的 `state_cli.validate_db`（参考 `tests/test_purge_startup_valid.py`）。

---

## 7. 发布流程（最重要）

发布 = 把某个 git 提交打成包，在服务器上**整目录替换** `C:\A1\app`。脚本会自动做这些事：

- 排空正在发送的消息
- 停服务
- 双份备份
- 切换目录
- 启动服务
- 公开检查（postverify）
- 失败时自动回滚

**不迁移数据库、不动私密配置。**

### 7.1 发布前

1. 后端全量测试 0 失败。
2. 改了工作台前端：`npx tsc --noEmit`，并在手机或旧内核浏览器上看一眼。
3. 改了管理中心：先构建并提交产物。
   - 构建产物放在 `backend/web/admin`。
   - 已经打开的页面还在用旧资源文件，所以**旧 assets 要保留**：构建后把被删的旧文件恢复回来，只新增 `index.html` 和新 assets。

   ```bash
   cd work/admin-center-return-20261109
   npx vite build --outDir ../dsh/main-integration-20261109/backend/web/admin --emptyOutDir
   cd ../..   # 回仓库根
   # 把被删掉的旧 assets 从上一提交恢复（保留旧资源）
   for f in $(git status --short work/dsh/main-integration-20261109/backend/web/admin | awk '$1=="D"{print $2}'); do git show "HEAD:$f" > "$f"; done
   git add work/dsh/main-integration-20261109/backend/web/admin && git commit -m "Build admin center" && git push
   ```

4. 记下要发布的提交号 `<commit>`。

### 7.2 打包（在开发机上，macOS/Linux）

```bash
REPO=<仓库根目录>; C=<commit>; R=<一个新的空目录>; E=$R/export
mkdir -p "$E"
git -C "$REPO" archive $C:work/dsh/main-integration-20261109/backend | tar -x -C "$E"
# 工作台前端每次现场构建进包
(cd "$REPO/work/dsh/main-integration-20261109/frontend" && npx vite build --outDir "$E/web/app" --emptyOutDir)
# 对比上一次发布的 export，确认只有预期的文件变化
diff -rq <上一次的export目录> "$E"
# 打包、生成逐文件清单和包的 SHA256
(cd "$E" && COPYFILE_DISABLE=1 tar -czf "$R/app-$C.tar.gz" $(ls -A))
python3 "$E/deploy/windows/release_tool.py" manifest --root "$E" --out "$R/app-$C.sha256.json"
shasum -a 256 "$R/app-$C.tar.gz" | cut -d' ' -f1 > "$R/app-$C.sha"
```

上一次的 export 要自己保留，用来对比。最近一次是 `rel-20261130-aiusage`，对应提交 `080362d`；拿不到的话，可以用上一个发布提交重新导出一份。

### 7.3 上传并执行

```bash
ssh Administrator@101.132.195.93 "cmd /c mkdir C:\A1\deploy\<名字>"
scp "$R/app-$C.tar.gz" "$R/app-$C.sha256.json" "$R/app-$C.sha" Administrator@101.132.195.93:C:/A1/deploy/<名字>/
```

在服务器上用**管理员 PowerShell** 执行（建议写成 `.ps1` 文件上传后用 `-File` 运行，见第 12 节）：

```powershell
$h = (Get-Content C:\A1\deploy\<名字>\app-<commit>.sha -Raw).Trim()
powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\A1\deploy\release.ps1 `
  -Package C:\A1\deploy\<名字>\app-<commit>.tar.gz -PackageSha256 $h `
  -Manifest C:\A1\deploy\<名字>\app-<commit>.sha256.json -ReleaseId rel-<日期>-<名字>
$LASTEXITCODE
Get-Content C:\A1\releases\rel-<日期>-<名字>\result.json
```

- `ReleaseId` 每次都要用新的，失败重试也要换。
- 退出码：
  - `0` 成功
  - `2` 切换前拒绝，已恢复原状
  - `3` 切换后失败，已自动回滚
  - `4` 有别的发布正在进行（锁存在）
  - `5` 恢复失败，**需要人工处理**
- 成功时会输出 `RELEASED`，`postverify.json` 里 `ok=true`（目前 56 项检查）。

### 7.4 发布后核对

```bash
H=https://101.132.195.93
curl -sk -o /dev/null -w "%{http_code}\n" $H/healthz        # 200
curl -sk $H/app/ | shasum -a 256                             # 等于 export/web/app/index.html 的哈希
curl -sk $H/admin/ | shasum -a 256                           # 等于 export/web/admin/index.html 的哈希
curl -sk -o /dev/null -w "%{http_code} %{redirect_url}\n" "$H/employee/?task_id=x"   # 307 到 /app/?task_id=x
curl -sk -o /dev/null -w "%{http_code}\n" $H/api/v1/admin/model   # 401（未登录）
```

再在钉钉里实际点开工作台看一眼。**不能只看返回 200**：要核对 HTML 哈希，以及页面引用的资源都能取到。

更多细节（锁、排空、各退出码的人工处理）见 [deploy/windows/README.md](../work/dsh/main-integration-20261109/backend/deploy/windows/README.md)。

---

## 8. 回滚

```powershell
powershell.exe -NoProfile -File C:\A1\deploy\rollback.ps1 -ReleaseId <要撤销的发布ID>
$LASTEXITCODE
```

会把 `app.prev-<发布ID>` 换回 `app`，并做同样的健康检查和 postverify。

> ⚠️ 回滚前先看有没有“新代码写过、旧代码不认识”的数据。例如在管理中心启用了豆包等新服务商，旧代码不认识这个服务商，模型配置会失效。**回滚前先在管理中心把模型切回 DeepSeek 或通义。**

---

## 9. 备份与恢复

| 备份 | 位置 | 说明 |
| --- | --- | --- |
| 每日备份 | `C:\A1\backups\a1-native-*.zip` | 每天 03:30，保留 14 份；含业务库、媒体、模型账本；结果在 `C:\A1\logs\backup-last.json`（`ok`、完整性检查、记录数） |
| 发布前备份 | `C:\A1\backups\releases\<发布ID>-prerelease` + `second-copy\` | 发布脚本自动做两份，并核对 sha256 |
| 私密配置备份 | `C:\A1\backups\config`、`config-second` | 见 [deploy/windows/CONFIG-BACKUP.md](../work/dsh/main-integration-20261109/backend/deploy/windows/CONFIG-BACKUP.md) |

> ⚠️ **目前没有异地备份。** 所有备份都在同一台服务器的同一块盘上，磁盘或实例出问题会一起丢。建议接手后尽快加一份到 OSS 或另一台机器（这是已知待办）。

**恢复**：
1. 先停 Web/Sender/DirRefresh。
2. 运行 `tools/state_cli.py restore --backup <备份目录> --state-dir <状态目录>`。
3. 恢复后跑第 10 节的“启动校验”，通过了再开服务。

**先在演练目录试，再动生产。**

---

## 10. 日常运维与排查

**看状态**

```powershell
Get-ScheduledTask A1-* | Select TaskName,State
Get-Content C:\A1\logs\web.log -Tail 50
Get-Content C:\A1\logs\sender.log -Tail 50
Get-Content C:\A1\logs\dir-refresh.log -Tail 20
Get-Content C:\A1\logs\backup-last.json
```

**常见问题**

| 现象 | 先看 |
| --- | --- |
| 网页打不开 | A1-Caddy、A1-Web 是否 Running；`web.log` 里有没有 `PERSONAL_START_REJECTED` / 退出码 2（启动校验失败，见第 2 节的警告） |
| 录音一直“识别中” | A1-ASR 是否 Running；`asr.log` |
| 下派后对方没收到机器人消息 | A1-Sender 是否 Running；`sender.log`；管理中心“运行状态”里的通知失败 |
| 录音识别出来了但没生成任务 | 管理中心“AI 用量”有没有调用记录；“模型与密钥”状态是否可用；Key 余额 |
| 找不到某个员工 / 新员工无法使用 | 通讯录刷新 `dir-refresh.log`；管理中心“人员与权限”里是否已启用 |
| 证书过期 | Caddy 自动续期（短期证书，约每 6 天一次）；看 `caddy` 目录日志和 A1-Caddy 状态 |

**管理中心**：`https://101.132.195.93/admin/`，用户名 `admin` + 密码登录。

- **重置 admin 密码**：在任意装了 Python 3 的机器上运行下面的脚本，输入新密码（8–128 位，不回显），会生成 `admin-password.json`。文件里只有 scrypt 哈希，格式与 `src/app/admin_password.py` 的 `make_config` 相同。用它替换服务器上的 `C:\A1\private\live\personal\admin-password.json`，不用重启。
  ```bash
  python3 - <<'EOF'
  import getpass, hashlib, json, secrets
  pw = getpass.getpass('新密码: ')
  assert 8 <= len(pw) <= 128
  salt = secrets.token_bytes(16)
  h = hashlib.scrypt(pw.encode(), salt=salt, n=32768, r=8, p=1, maxmem=67108864, dklen=32)
  json.dump({'version': 1, 'username': 'admin', 'algorithm': 'scrypt', 'n': 32768, 'r': 8, 'p': 1,
             'salt': salt.hex(), 'hash': h.hex()}, open('admin-password.json', 'w'))
  print('ok')
  EOF
  ```

**启动校验（改库后、恢复后必跑）**

服务启动时会跑这个校验，不通过就起不来。所以手动改过库、恢复过备份之后，要先自己跑一遍。把下面的内容保存为 `C:\A1\deploy\validate-live.py`：

```python
import sys, json
sys.path[:0] = [r'C:\A1\app', r'C:\A1\app\src']
from pathlib import Path
c = json.load(open(r'C:\A1\deploy\release.json', encoding='utf-8-sig'))
state = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(c['state_dir'])   # 可传入副本目录
from app.personal_backup import validate_personal_state
validate_personal_state(state, private_config=Path(c['private_config']))
print('validate_personal_state OK', state)
```

然后在 PowerShell 里运行：

```powershell
$env:PYTHONPATH=$null; Set-Location C:\A1\app
& C:\A1\web-venv\Scripts\python.exe C:\A1\deploy\validate-live.py            # 校验生产状态目录
& C:\A1\web-venv\Scripts\python.exe C:\A1\deploy\validate-live.py D:\copy\live # 校验某个副本
```

**其他运维命令**（都在 `C:\A1\app` 下，用 `C:\A1\web-venv\Scripts\python.exe` 运行，参数看 `--help`）

- `owner_push_admin.py`：消息发送的预览、重试失败、恢复卡在发送中的消息。
- `directory_admin.py`：通讯录刷新、状态、回滚快照。
- `delegate_admin.py`：负责人授权代理人。
- `tools/state_cli.py`：`prepare` / `backup` / `restore`。启动校验不是它的子命令，用上面的 `validate-live.py`。
- `tools/purge_people_tasks.py`：按人彻底删除任务。默认只预演，`--apply` 才会真删；**先在库副本上演练**。

---

## 11. 安全与数据规则

- 仓库里不放密钥、令牌、通讯录、业务数据；配置参照 `*.example.*`。
- 测试和本地预览只用合成数据，**不要在线上建测试任务、发测试消息**。
- 不重放历史录音，不重发未知结果的消息。
- **任何直接改生产数据库的操作**（删数据、迁移、修数据）：
  1. 先按“发布前备份”的方式做两份备份；
  2. 在服务器上复制一份状态目录，在副本上执行，并对副本跑第 10 节的启动校验，确认通过；
  3. 再动真库；
  4. 执行后确认服务能正常启动。
- 线上备份只放在服务器（或将来的异地存储），不要下载到个人电脑。
- 私密目录 `C:\A1\private` 只有 Administrators、SYSTEM 和服务账号能读，不要放宽权限。

---

## 12. 已知坑

- **PowerShell 远程命令**：`ssh` 里直接写 PowerShell，`$变量` 会被吃掉。复杂命令写成 `.ps1`，**以 UTF-8 带 BOM 保存**（含中文时必须），上传后用 `powershell -NoProfile -File xxx.ps1` 运行。
  - 服务器输出是 GBK 编码，在 Mac 上用 `| iconv -f GBK -t UTF-8 -c` 转。
  - 从 ssh 启动的进程会随会话结束；长任务用计划任务或 `Invoke-CimMethod Win32_Process Create` 启动。
- **前端资源保留**：发布时 `web/app/assets`、`web/admin/assets` 的旧文件会自动保留（`retained.json`），用户已经打开的页面不会因为资源 404 白屏。不要手动清空这两个目录。
- **旧地址**：`/`、`/leader`、`/employee`（以及它们的 `index.html`）都会 307 跳转到 `/app/` 并保留查询参数。旧机器人消息靠这个跳转，**不要删**。
- **Caddyfile 里的 `@static_immutable` 列表**是早期的资源名，已经过时，但不影响功能（其他资源走 `must-revalidate`）。改 Caddyfile 后要重启 A1-Caddy。
- **pytest 在 Windows 上**有少量用例因平台差异跳过或失败（Unix socket、POSIX 权限），以 macOS/Linux 上的全量结果为准。
- **`app.prev-*` 目录会越积越多**：可以只保留最近 3 个，其余手动删除（不要删 `app` 本身）。

---

## 13. 待办与历史

**已知待办（按建议优先级）**

1. 异地备份（目前只在本机）。
2. 新服务商（豆包/混元/文心/MiniMax）用真实 Key 启用验证。若服务商返回的模型名带版本号，要在 `model_catalog.py` 加 `aliases`。
3. vivo 等旧安卓真机验证。
4. “指令草稿”里的选人框改成输入后再显示（和“精确下派”统一）。
5. `/app/assets` 长缓存（Caddy 配置要基于当前 Caddyfile 重做）。
6. 电脑端麦克风权限提示、新成员上手测试。
7. 清理：`C:\A1\asr-eval`、多余的 `app.prev-*`、已停用的电脑配对录音接口代码（`capture_pairing.py`，功能已关闭）。

**最近的发布**（详见 `C:\A1\releases\`）

| 发布 ID | 时间 | 内容 |
| --- | --- | --- |
| rel-20261130-aiusage | 2026-11-30 14:24 | 管理中心 AI 用量看板；新增豆包/混元/文心/MiniMax |
| rel-20261130-rsearch | 2026-11-30 13:12 | 精确下派：输入姓名后才显示接收人 |
| rel-20261130-cleanup | 2026-11-30 11:14 | 删除旧版领导/员工静态页，卡片统一链接 /app/ |
| rel-20261130-v6 | 2026-11-30 10:48 | 姓名规则 v6（同音/近音自动认定规则） |
| rel-20261127-css | 2026-11-27 | 旧内核 CSS 兼容 |

---

## 14. 交接清单

接手时请和原负责人逐项确认，以下都**不在仓库里**：

- [ ] 阿里云账号（ECS 实例、安全组、续费）的访问权限
- [ ] 服务器 SSH：把自己的公钥加到 `administrators_authorized_keys`；确认 `Administrator` 密码由谁保管
- [ ] 钉钉开发者后台：应用管理员权限（改首页、发布版本、机器人）
- [ ] 各大模型服务商账号、Key 和余额（DeepSeek 等），以及 Key 轮换方式（管理中心“模型与密钥”）
- [ ] 管理中心 `admin` 密码（或按第 10 节自己重置）
- [ ] GitHub 仓库 `DavidSong-Shiki/a1-voice-task-assistant` 的写权限
- [ ] 第一次自己做一次完整发布（可以拿一个只改文案的小改动练手），并确认会回滚
