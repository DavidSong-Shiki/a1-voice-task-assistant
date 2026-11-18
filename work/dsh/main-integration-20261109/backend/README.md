# A1 领导工作台 · leader1 本地验证版

本版优先领导端，入口 `/leader/`，复用原模拟任务引擎。可保存/试听本机录音或已有音频，人工提供转写并预览/补充/明确确认，同名按部门核验；查询授权内任务、待回复事项、进度、来源音频、下派历史及验收。人员身份来自本地服务端账号，不是钉钉免登或企业目录。

**真实自动转写未配置。** 本地音频上传/手工文字闭环不能宣称录音替代A1完成。所有任务/通知均本地模拟；没有真实DWS、模型或企业数据调用。上传只到该本机实例私有state/media，未经验证的录音时间不用于解释相对日期。没有ASR时间对齐，只展示整段音频，不造句级片段。

接口在 `docs/leader-api-v1.md`。账号/组织/创建者权限由服务端检查，筛选分页只针对当前领导可见集；另一个领导或员工不能读取音频。音频上限20MiB，支持webm/ogg/wav/mp4/mpeg等，核查magic、大小、哈希和幂等；格式检查不是完整解码鉴定。音频草稿存浏览器IndexedDB仅按账号分区，不等于加密存储；同origin脚本及本机用户仍须信任。

状态目录必须独立prepare/init；服务持有database-owner，离线管理/备份前先停止本实例。会话无关业务备份现在包含引用音频的media目录与media.json完整性清单，恢复到新目录，必须重新映射账号。缺文件/尺寸/哈希错误停止备份或试听，不能用丢失媒体的库声称恢复完整。保留所有旧Demo，不能复制旧凭据或symlink状态目录。

本轮沿用并验证source-listener安全修补：代次撤销标记阻止旧JSON复活，资源批准更新独占；策略写事务重读mode/绑定；首次请求发布OSError只修同attempt文件，未知结果不重新发业务；尾部进程等待继续检查撤权。原17:20批次截止政策未放宽，业务调度测试与明确截止边界测试分开，不依赖运行pytest的真实钟点。通用真实持续采集仍未接通，不是本领导端已启用能力。

真实手机麦克风、钉钉H5容器、锁屏/后台、SSO、自动ASR及公网部署均须独立实测/授权。本地390px与合成音频验证不能代替真机。后续实际转写接入需明确提供方、账号/地域、数据外发、计费与重试语义；当前默认not_configured，禁止偷换成fixture成功。

以下历史基线保留供追溯，以本节和leader1交付为当前边界。

# 本地工作台 · 受限合成批次自动模拟派发（auto-batch1）

本快照增加受限合成批次发现、完整转写校验和默认关闭的测试策略自动模拟派发，保留人工确认。通用绑定来源策略默认自动批准，可选人工模式；真实“所有新听记”采集仍未开启。界面及审计区分策略批准和人工点击。

本机容器与宿主机对共享文件的 POSIX 锁不互通，不能让双方同时打开同一运行数据库。服务持有 `data/database-owner` 原子目录；账号管理、来源绑定、批次准备、策略注册及备份必须先停止该独立服务。宿主机工作进程仅读签名文件，不再打开 SQLite/WAL；应用每半秒更新最长 2 秒的账号授权租约。撤权后的新读取最多受该租约期限约束，业务提交仍重新检查当前账号和绑定。服务停止、租约过期、签名异常均停止读取。

有残留 owner 目录时拒绝启动，不自动删除。仅在核实对应独立容器和所有离线写进程均已停止后，由操作者检查并移除空残留目录；不得移除正在使用的标记。后面的历史版本在线账号管理示例不适用于本快照，应停止本实例后离线执行，再启动。

受限批次操作顺序：停止本实例和旧宿主工作进程 → 离线准备明确的合成 manifest（实际音频时长须替换占位值）→ `bridge/batch_admin.py arm` → 可选离线 `bridge/source_policy_admin.py` → 启动同一实例并确认健康及授权租约 → 启动固定 `bridge/host.py`。批次窗口仅 180 秒，须预先完成镜像构建。结束时 `batch_admin.py stop` 关闭共享控制并停止宿主进程；体验服务可保留。

严禁将本地 fixture、公开接口结构、指定听记实测、真实 A1 设备验收混作同一通过证据。真实企业待办/消息写入未开启。

## 历史版本说明（保留追溯，当前边界以上文为准）

### 指定听记受控导入（dws-import1）

本副本基于minutes-link-import2；领导粘贴明确听记链接后，由宿主只读DWS桥接取得基础信息与完整转写，自动保存待确认规则草稿，再由领导明确确认、本地模拟下派和反馈。人员/任务/待办/通知均为合成业务；可选真实来源读取不能当作真实钉钉派单。没有模型、ASR上传、A1设备控制、全量扫描、最新记录兜底或后台发现。

## 本版隔离部署

工作目录为work/local-trial/dws-workbench-20261026/source；最终project=a1-dws-import-20261026，镜像a1-local-trial-dws:20261026-dwsimport1，loopback8191，独立release/state。8171/8161及全部旧实例/数据不替换。账号密码和人物下拉保留；下拉在此新实例显式开启，产品默认关闭。所有新样本使用合成全名：安装部王志明、采购部王志明、仓储部李晓峰。真实DWS身份与本地领导账号的绑定由监督管理员显式配置，不代表企业管理员权限。

容器只使用私有签名文件队列，保留原runner外发保护；宿主bridge/host.py才可运行固定绝对DWS v1.0.65及其固定二进制/动态库hash。仅两条shell=false数组：minutes +detail --id ... --artifacts basic；minutes +transcript --id ... --direction 0 --page-limit 5，均显式--profile/--format json/--timeout20。没有命令/profile/凭据/verified客户端参数。宿主DWS凭据目录不进入容器或镜像。

control包含短期generation/binding/profile_ref、唯一leader账号UUID和auth_version、明确sourceID白名单以及HMAC key；700目录/600文件、无符号链接、原子写。容器与宿主用同一非root UID，Mac bind volume仅共享此新state。DWS登录目录仅传给宿主CLI，桥接器不解析凭据。

## 监督启用：无安装、登录或新增权限动作

默认没有dws-bridge.json时读取关闭。监督已核验唯一profile后，一次启动已批准TEST-import-102601连接（此动作只绑定/启动，业务读取仍须在页面提交链接）：

```text
.venv/bin/python work/local-trial/dws-workbench-20261026/source/bridge/supervised_start.py --state-dir "/Users/shiki/Projects/OtherProjects/A1 语音任务助手/work/local-trial/dws-workbench-20261026/release/state" --profile "<已核验corpId:userId>" --dws-config-dir "/Users/shiki/Projects/OtherProjects/A1 语音任务助手/work/local-trial/dws-20261026/config"
```

上例仅profile为待监督填入的既有已核验公开账号引用；不填写密码或token。含空格路径已整体引号包裹。绑定的是本地leader，固定源ID/title TEST-import-102601/18416ms，默认1小时到期。脚本不读token、不调用企业API、不--recommend；profile不唯一/权限失败立即停止，不重新登录或切账号。root开发不执行此真实启用。

关闭（仅本轮state）：`bridge/admin.py disable --state-dir <本轮state>`；宿主worker观察换代/过期/关闭/leader停用或改密就停止，并清理当前子进程组。已经取得的草稿/历史不会被覆盖或删除。CLI本身的凭据撤销由原DWS账号管理完成；关闭本桥接不宣称撤销了服务端token。

## 行为与验收边界

每次明确请求最多basic一次+完整转写一次（最多5页），总60秒、stdout1MiB/stderr64KiB/正文10000字。错误/部分/错对象/超限/取消均无草稿、无自动重试或列表兜底。已claimed但宿主崩溃标结果未知，不再次执行。相同org+leader+source和相同attempt幂等，SQLite事务落草稿/来源/状态；结果/正文hash冲突不覆盖。取消和授权换代优先于晚到结果。

startTime只留provider元数据；原录音时间保持未知，相对日期不得借导入时刻换算。DWS分页完整不等于原音ASR语义无漏转。draft的source_authenticity区分dws_live_read和synthetic_dws_response，模拟响应不能作为真实接通证据；底层HTTP请求数未观测，不用CLI命令数冒充。

规则人员分析仅服务端授权本地目录：全名匹配后结合明确部门/本领导已确认任务做交叉证据；唯一才预选并给依据，证据不足由候选选择，冲突阻止确认。关联稳定任务ID不能改指另一个任务。未调用真实模型，模型将来最多提供不可信候选建议，不能自证身份或跳过服务端校验。

备份只带业务SQLite及清单，账号、会话、桥接HMAC/CLI配置/队列不进入备份；恢复需要新账号映射和新的明确绑定，不能自动恢复企业读取。新数据请用本副本tools/state_cli.py，新kind在import2后工具中已支持，不写回旧库。

单一交付与原始证据：outputs/acceptance/dws-workbench-20261026/delivery.md。开发只做记录响应/合成验证；真实指定对象读取→草稿→确认→模拟业务仍由监督独立验收。新自动发现/无领导操作测试是另一个已授权阶段，待监督审查计划后实施，本版没有偷偷启用。

---

## 历史使用说明（保留；以下旧端口/旧轮次不是本版部署入口）

# 本地可迁移试用版

这是原业务的独立代码快照，使用本地密码账号、SQLite及模拟任务/通知。没有钉钉、A1、ASR、模型或企业写入；账号也不证明企业身份。与根目录旧app/web及8051/8087/8093实例隔离。

Docker默认只发布127.0.0.1:8101；主体验实例由协调者管理。独立验收必须另用**project、image tag、端口、绝对state目录**。不要停止别人的项目，不运行`down -v`，不要永久删除state/备份。

## 2026-10-26 体验改进源码

### 演示快捷登录（默认关闭）

本轮新增可选人物下拉，并保留原账号密码登录。仅实例私有 `config/demo-quick-login.json` 经离线命令显式开启、匹配本实例且运行于loopback本地模式时可用；下拉只显示白名单人物姓名/部门/角色和随机代号，不提供用户名、密码或密码哈希。此入口用于同机演示角色切换，不是真实身份认证，不能作为真实企业登录方案。

本轮独立实例为8171，旧8161/8101/8121未替换；单一交付入口为 `outputs/acceptance/demo-quick-login-20261026/delivery.md`。管理员只对本轮新容器执行：

```sh
docker exec a1-demo-quick-login-20261026-trial-1 python src/app/account_cli.py demo-login-enable --state-dir /state --subjects leader leader2 employee-a employee-b employee-c
docker exec a1-demo-quick-login-20261026-trial-1 python src/app/account_cli.py demo-login-disable --state-dir /state
```

可将subjects缩小为明确的本地演示账号。配置变化后刷新登录页；每次启停/重配都会换代号和generation，关闭或移除人物会使旧快捷会话失效，重新开启不会复活它们。账号密码会话不因快捷开关失效；停用账号/改密仍撤正常会话。请使用上述命令而非手工重放旧配置文件，不复制配置到其他实例。普通业务接口不接受角色自选；成功登录撤销本浏览器携带的旧会话，退出仍走服务端撤销。

当前源码还包含限定的阻塞解除历史文案修正。该修正版的固定源码/镜像、定向渲染测试与新8141隔离测试实例说明统一见 `outputs/acceptance/clear-history-fix-20261026/delivery.md`；既有8101和8121均未升级或替换为此修正版。

本轮源码用于新的隔离预览，**现有8101仍保留原镜像、账号和数据，不用本轮源码重建或替换它**。新预览使用8121，作者测试另用8122/8123，均为独立project/image/state；具体启动参数和证据见 `outputs/acceptance/workflow-improvement-20261026/`。已有实例不要重新prepare或init。

领导默认只输入指令并点“下一步：核对确认”，来源、时间和完整性在折叠项内；来源编号仍稳定保留以支持重放。保存后可明确点击“继续录入新指令”，才生成新来源与当前录入时间；不会按正文自动换来源。原录音时间未知和人工确认边界保持。

新确认待办必须选择已确认（核实符合要求）、未确认（无法核实）或有异常，并说明依据。提交完成的是本次回复，不自动完成关联执行任务或解除阻塞。旧确认的自由文本结果继续显示为未分类，不从文字推断新枚举；汇报仍保留完整自由文本。

进度的阻塞操作明确为沿用、更新或解除，解除必须填写说明；空白不表示解除，预计完成时间留空也保留原值。旧记录曾报告阻塞但未记录明确解除时，保守显示历史阻塞；当前状态与变更历史分别展示。100%进度和领导验收均不推断阻塞解除。

这些是Record JSON的兼容增量，没有SQL表迁移，也未自动读取或复制旧实例数据。新旧结构的兼容和备份恢复用新建合成fixtures验证；备份仍剔除账号及会话，恢复需要明确主体映射和新账号。旧镜像不能保证完整编辑新结构化字段，回滚应保留本轮快照并在新恢复目录验证，不能直接将旧镜像接入新库写入。

## 首次准备与账号

从仓库根目录操作，使用已有可信Python运行时（示例`.venv/bin/python`）。只选择全新专属路径：

```sh
.venv/bin/python trial/runner.py --state-dir "$PWD/work/local-trial/my-new-trial" --prepare-only
.venv/bin/python trial/src/app/account_cli.py init --state-dir "$PWD/work/local-trial/my-new-trial"
```

第一步创建state.json以及config/data/logs/backups，不碰旧数据库。第二步显式建库与五个本地合成主体的随机账号，无默认用户名密码；stdout仅给私有凭据文件路径。凭据在该state的`config/initial-credentials.json`，目录0700、文件0600，**不要粘贴到聊天、日志、镜像或普通业务备份**。用本机受控编辑器查看并在网页登录。账号与员工主体的关系由服务器保存，网页不可选择role冒充登录。

原生运行：

```sh
.venv/bin/python trial/runner.py --state-dir "$PWD/work/local-trial/my-new-trial" --port 8101
```

再次运行相同命令即使用同state；不会重seed/重置账号。无state/DB/schema/实例marker、已有进程持锁或误导入根app均拒绝。SIGTERM正常停止并保留数据；不要用旧demo/rehearsal runner启动trial库。

## Docker独立项目

下面示例仅创建自己的验收project/8103；主8101或前端8102应使用各自不同值：

```sh
export TRIAL_STATE_DIR="$PWD/work/local-trial/my-new-trial"
export TRIAL_PORT=8103
export TRIAL_PUBLIC_ORIGIN=http://127.0.0.1:8103
export TRIAL_IMAGE=a1-local-trial-my-review:20261023
export TRIAL_UID=10001
export TRIAL_GID=10001

docker compose -f trial/compose.yaml -p a1-trial-my-review build
docker compose -f trial/compose.yaml -p a1-trial-my-review up -d
docker compose -f trial/compose.yaml -p a1-trial-my-review ps
```

浏览器打开指定的TRIAL_PUBLIC_ORIGIN（示例http://127.0.0.1:8103）。health为`/api/v1/demo-mvp/health`，只探本地DBmarker，不写业务、不登录或请求企业。`healthy`不证明真实平台连接。

默认容器UID/GID10001、只读rootfs、capabilities全drop、no-new-privileges。Linux bind目录如不归10001可使用**非root**宿主UID/GID：`TRIAL_UID=$(id -u)`/`TRIAL_GID=$(id -g)`，前提宿主UID非0且该用户拥有本实例目录。不要以root容器绕过权限；runner显式拒绝container UID0，不自动chown旧目录。macOS/OrbStack映射与Linux不同，需实际验证可写权限。

镜像基础版本和digest见Dockerfile；当前公开registry元数据解析为Python3.13.17的固定多平台digest。requirements.lock.txt固定18项runtime及所有发行物SHA256，构建强制`--require-hashes --only-binary=:all:`。不包含SDK/模型/pytest/数据库客户端。构建上下文仅trial白名单；config、data、logs、tests、旧work及任何凭据不入镜像。公共hash证明传输对应包，不替代供应链安全审计。

配置/data/logs分目录，运行态是专属state bind mount；应用必要标准输出由Docker json-file轮转（5MiB×3），日志不入普通业务备份。账号明文初始化文件只是离线交付材料，不是app读取的配置，也不在image层。

网络是专属**普通bridge**，仅127端口发布。曾用internal:true时当前Docker/OrbStack内部health通过但host发布不可达，已改普通bridge。进程guard阻断真实HTTPtransport与外部DNS/TCP/UDP；这不是OS级绝对出网沙箱，不能承诺被任意代码绕过时仍无外网能力。不要为此改全局daemon或防火墙配置。

正常重启与停止：

```sh
docker compose -f trial/compose.yaml -p a1-trial-my-review restart
docker compose -f trial/compose.yaml -p a1-trial-my-review down
```

始终使用同一组env/project，`down`不带`-v`。state是bind目录不会被down删除；不要执行global prune、系统daemon安装或其他project stop。SIGTERM直达Python/uvicorn，15秒stop窗口；不启restart:always掩盖错误。重新up会恢复业务与账号，session只在原有效期/未撤权时可用。

## 普通业务备份

仅显式本实例路径，在线源以只读SQLite backup API取得含WAL的已提交一致副本，不复制主DB文件：

```sh
.venv/bin/python trial/tools/state_cli.py backup \
  --state-dir "$TRIAL_STATE_DIR" \
  --output "$TRIAL_STATE_DIR/backups/business-20261023-unique"
```

也可在本项目容器内运行：

```sh
docker compose -f trial/compose.yaml -p a1-trial-my-review exec -T trial \
  python tools/state_cli.py backup --state-dir /state --output /state/backups/business-20261023-unique
```

目的目录必须不存在。最终包严格为`business.sqlite3`和`backup.json`，副本脱全部trial_*身份记录及mvp_session，切DELETE journal并VACUUM，不带账号hash、会话、config或明文凭据；业务input/task/request/source/idempotency/history/receipt/notice保留。未知kind、非空executions、未知版本或坏库拒绝。manifest校hash/大小/版本/业务计数及时间区间，是完整性校验而非签名或数据来源真实性证明。备份不承诺零RPO或精确捕获时间点。

备份失败不改源或旧备份；工具只清理自己新建的临时文件。发布前独占mkdir目的预留，不替换已存在空目录；完整树rename发布。崩溃可能留下新建空目的目录，此时不要覆盖，另选新目录。SQLite自身不可写时不承诺还能成功写另一失败状态。

## 恢复到新目录并重新建立账号

```sh
.venv/bin/python trial/tools/state_cli.py restore \
  --backup "$TRIAL_STATE_DIR/backups/business-20261023-unique" \
  --state-dir "$PWD/work/local-trial/my-restored-trial"
```

先验证hash/integrity/schema等，再发布全新目录；绝不覆旧目录/合并运行库，不自动启动。只支持format/schema/appsnapshot三者v1，未知未来版本拒绝，不隐式迁移。新instance保留业务ID/关联/反馈/验收/回执/幂等，但无账号和session，**不是恢复原密码**。

恢复state的`config/restore-actors-required.json`列出所有需要明确映射的业务稳定subject ID。由操作员创建私有0600文件（不复制旧账号hash）后：

```sh
.venv/bin/python trial/src/app/account_cli.py init \
  --state-dir "$PWD/work/local-trial/my-restored-trial" \
  --actor-map /absolute/private/actor-map.json
```

actor-map格式为`{"format_version":1,"actors":[{"subject_id":"leader","role":"leader","name":"本地领导","department":null}, ...]}`，必须覆盖required_subject_ids，role只可leader/employee。必须由被授权操作员确认旧业务subject对应哪个本地账号；不能自动将旧事项授予某个新用户名。工具生成全新随机账号凭据，旧用户名/密码/session均不可用于新instance。再用恢复state更新TRIAL_STATE_DIR与对应project启动，实际重新登录核对原TaskID/输入/关联/回执后才算恢复验收；integrity=ok不等于业务验收完成。

## 旧合成样本显式转换

本轮工具测试只用新建合成库；未读取8093等当前用户库。以后复制某个旧实例，须先取得明确源路径与读取范围授权。不要自动选“最近库”：

```sh
.venv/bin/python trial/tools/state_cli.py import-demo-snapshot \
  --source-state /absolute/approved-old-demo-state \
  --output /absolute/new-sessionless-business-backup \
  --actor-map /absolute/private/legacy-identity-map.json
```

仅支持已知demo_mvp manifest/合成业务，源只读online backup。legacy映射v1为`{"format_version":1,"actor_map":{"leader":"leader","employee-a":"employee-a",...}}`，必须精确覆盖**实际快照**主体，且目前只允许显式同ID映射，避免对嵌套历史/幂等响应不完整重命名。输出是sessionless备份，仍需上述restore及新的账号映射初始化，不会接管旧账号或启动服务。

## 标准隔离测试

从项目根目录使用已有虚拟环境的 pytest 可执行文件，显式优先导入试用版包：

```sh
PYTHONPATH="$PWD/trial/src" .venv/bin/pytest trial/tests -q
```

不要直接从项目根目录运行 `python -m pytest trial/tests`：Python 会优先将当前目录放入模块搜索路径，可能导入旧的根目录 `app`，导致测试环境混用。上述命令使用 pytest 脚本入口并显式指定 trial/src；无需启动或重启任何现有服务，测试只使用自身临时合成 state。

`.dockerignore` 的空行和以 `#` 开头的注释不是有效规则。静态测试检查第一条有效规则为 `**`，同时保留源码/静态文件白名单、缓存排除、非 root、只读与 loopback 配置检查；不能据静态通过替代实际构建上下文和完整镜像文件树验证。已有真实构建边界证据保留在 `outputs/platform/local-trial-20261023/context-canary-result.json` 和 `image-contextfix-final-result.json`，监督独立结果见 `outputs/acceptance/supervisor-local-trial-20261023/report.txt`。

2026-10-23 增量修正记录位于 `outputs/acceptance/local-trial-test-fix-20261023/`。旧交付曾记录 36 项通过，监督对相同交付源码独立复测为 34 passed / 2 failed / 1 warning，原因是两项断言误检查第一物理行。本次修正后的完整运行结果以该增量目录的原始输出和退出码为准，不覆盖旧报告或历史失败。

## 回滚与验收边界

回滚是停止自己的新project、保留state/备份，选择已验证的兼容image和新恢复目录再启动；不把旧image直接打开未来schema，不回写旧用户库。本轮Docker daemon已由用户启动并授权本项目验证；历史daemon不可用日志仅历史。部署实际证据、失败及修后记录见outputs/platform/local-trial-20261023，最终整合报告由root保存。不要把静态config解析称为build/up/health/persist/backuprestore通过。


## 指定听记链接请求（minutes-link-import2，隔离候选）

本副本新增 `/api/v1/demo-mvp/minutes-imports` POST/GET，只保存当前已登录领导的指定链接请求，初始状态 AUTHORIZATION_REQUIRED，内部可记录保守停止状态。不读取链接或听记，不产生草稿、任务、消息，不存在live开关；不是已打通的自动导入。仅支持精确 HTTPS shanji.dingtalk.com/app/transcribes/<ID>，无query/fragment/credential/port，不解码或访问URL。浏览器不得指定账号、正文或权限；服务器沿用密码/演示会话、CSRF、来源校验。相同领导+对象唯一，重复返回既有请求，幂等key冲突拒绝。列表仅当前领导最近50条。

新增业务Record类型mvp_minutes_import，已同步本副本tools/state_cli.py的验证/备份恢复白名单。结构版本仍为1，旧版本工具不认识新kind，会拒绝新副本数据；请使用本副本工具，新状态目录不能拿去覆盖8171或任何旧实例。现有trial/源码、账号及旧库均未迁移。

真实个人MCP OAuth由监督端独立核查；实际schema/本人授权/真实身份映射/撤权和单条读取许可未齐备前，不实现或启用内容adapter。开发不读取监督端私有授权URL、callback、client或token。真实转写自动落草稿仍未完成。

监督已取得个人read授权下真实inputSchema；本版固定get_minutes_basic_info及get_minutes_transcription的只读请求预览，正序direction=0/maxResults=200、不首传cursor。没有输出schema、成功正文或对象映射证据，故没有成功响应解析器/transport。实际工具isError拒绝可分类ACCESS_RANGE_DENIED；有限定位无结果对应TARGET_NOT_LOCATED，不推断记录不存在。内部persist_stop_status只保存保守停止状态，未开放HTTP写状态接口；预览遇停止状态不再给请求，重复同幂等键也返回当前停止状态而不是旧快照。这里的状态函数是本地准备，不冒充已把监督读调用接入工作台。

最小授权提案及唯一交付：仓库outputs/acceptance/minutes-link-import-20261026/。合成测试不等于真实接口或A1设备验收。


## leader-asr1 隔离转写作业候选（2026-10-26）

本副本在已有录音、草稿、消歧与确认流程上增加持久化 ASR job，契约见 `docs/leader-asr-api-v2.md`。当前仅合成 fixture 完成本地联调；真实上传单样本由监督执行后返回 unknown 且无 taskUuid，真实上传保持关闭，不能声称真实 ASR 或 A1 自动上传接通。

后端保存录音 SHA、领导绑定/代次、作业期限、上传 claim、读取次数与结果。上传未知不重传，同 SHA 新录音也不能绕过；空结果/超时不推断 pending。仅明确 provider pending、已知同一 taskUuid、授权有效且剩余预算时开放有界只读恢复。取消只停止本地后续工作，不声称撤销远端对象。完整转写只进入待核对草稿，仍须人工补充/确认，不自动派发。

宿主 `bridge/asr_host.py` 使用固定参数模板与签名文件，不执行模型拼接命令，不在容器放入真实凭据。`bridge/asr_admin.py fixture` 只绑定合成配置；live 需要独立实证与明确验证引用，当前不得开启。宿主启动前应确认应用短期账号租约已发布；租约缺失/撤销时停止，不能自动复活授权。

本轮服务由仓库 `outputs/acceptance/leader-asr-20261026/manage_instance.py` 管理，仅本轮 project/8251。已有 state 只能 start/restart，不得再次 prepare/init；备份恢复必须停止本实例、使用数据库所有权门并恢复到新目录。备份含业务 job 和音频，不含账号会话、宿主配置、授权控制或队列；恢复不自动恢复上传权限或重放请求。

后端全套本轮 266 passed / 1 既有依赖 warning，含 ASR 专项 22 项；日志位于本轮验收目录。首次专项 19 passed / 2 failed 的 unknown 读恢复缺陷及修复记录均保留。浏览器、重启、恢复及监督独验以交付报告后续证据为准，测试数字不替代真实平台验收。


## leader-asr-live1 单样本候选（2026-10-27）

本轮继承已独验leader-asr2，新增只可离线配置的live_trial：唯一新音频SHA、当前绑定领导、该授权代次最多1个上传job，以及宿主持久scope claim。verified=false明确表示尚未完成真实接通验收；enabled=true只表示本轮单样本已获批准。浏览器仅能对当前已保存音频明确同意，不能传trial/verified/profile/UUID或来源链升级字段。

固定上传命令一次调用，complete等待90秒/2秒，同session完成返回计数接受1..46；CLI内部PUT最多3次和失败自动cancel已由监督就本轮接受，不是普遍重传许可。上传请求120秒、总job600秒；真实ID返回后立即私有checkpoint，随后只读同ID，空未知不重试。当前账号绑定标记仅本地授权一致，不能当远端ownership；provider/fixture/manual保持分开，正文只从签名provider解析结果落人工核对草稿。

旧样本原session恢复已返回expired-or-not-found，精确范围搜索0，仍保留unknown；不得重新上传旧SHA。新合成样本实际产品内真实路径由监督在独立state驱动，开发不取凭据或执行真实操作。操作/配置细节见docs/leader-asr-live-api-v3.md及仓库outputs/acceptance/leader-asr-live-20261027/supervised-single-sample.md。

本轮新增专项30项通过；整套296 passed /1既有依赖warning，聚合日志保留。首次专项27pass/1fail来源outcome错误已修，原败不覆盖。新8271实际本地CUA完成全名/部门fixture→人工核对→模拟任务；真实认证/ownership/ASR以监督实际记录为准，不因mock或fixture通过升级。已有8251/8261/8231/8241与源码保留。


### live2 上传wire修复候选

监督产品内一次新真实试验返回exit0后仍因ASR_UPLOAD_UNVERIFIED停止，未留stdout/无checkpoint；真实闭环未接通。窄查固定tag证明+upload输出是legacy顶层业务map，原mock-live统一信封是假设，旧30项不能当实际upload形状证据。修复精确裸payload parser；保留未知、不重传两份真实样本，不由静态结论补填ID。

新增ASR宿主私有原始stdout/stderr/meta捕获，在业务解码/形状检查前以0700/0600落盘，失败/非零/非法JSON/中断同样保留有界字节，准备失败不启动进程，结束落盘失败不继续成功。目录在host-config父级，禁止进入app状态/public/源包。精确契约与隐私边界见docs/asr-upload-wire-v1.0.65.md；专项和聚合实际数字以本轮wirefix日志为准，不重复沿用live1通过数。
