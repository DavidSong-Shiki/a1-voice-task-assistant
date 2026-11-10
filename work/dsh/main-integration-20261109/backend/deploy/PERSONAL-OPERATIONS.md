# 仅本人内测运维交接（候选，尚未发布）

仅 Agent0 管真实应用/身份/Secret，Agent4 管真实主机。开发不 SSH 或更改 Caddy。最终前端采用v9固定包；v6布局阻断已由v7解除，v8去除桌面侧栏阴影，v9新增总览卡路由、分类与完整分页/失败状态。本文件与配置示例不是部署完成证据。

## 独立目录与首次准备

使用固定 linux/amd64 镜像，以 uid/gid 10001 运行。宿主 `PILOT_STATE` 必须为全新独立目录；`PILOT_PRIVATE_DIR` 在 state 外，0700、两私有文件0600且容器用户可读。private.json参照private.example.json，必须由0填精确已核组织、原应用ClientID、真实免登userId、两个私有证据编号及已核HTTPS域名。app-secret不进镜像、源码、聊天、命令参数或备份。不用员工编号/姓名或首个登录者作为白名单。

在后端未启动时，以固定镜像运行 `python src/app/personal_admin.py prepare --state-dir /state --private-config /run/pilot/private.json`，仅挂上述独立state及只读private目录；该命令只创建本地状态，不访问钉钉。成功仍会明确identity_online_verified=false。不得将旧Demo或ASR库原位升级为本人库。

Agent4用compose.personal.yaml启动personal服务；Linux host网络用于固定127.0.0.1:8331，由既有宿主Caddy反代，禁止新增公开8331或第二个Caddy。代理须覆盖X-Forwarded-Proto=https、固定Host、清理客户端身份头并限制请求体。Caddy示例必须由4按实际安装版本validate后合并，不能直接覆盖现有配置。

## 健康与停止

/healthz只证明配置、模式和数据库就绪，明确configured_not_health_probed；不触发真实身份调用。/leader/页面及同源SDK公开可取，业务API必须本人cookie与CSRF/Origin校验。旧trial/demo登录404；不得把它恢复作免登失败回退。

需撤权时，运行 `python src/app/personal_admin.py stop --state-dir /state`，可在服务运行时执行；该代永久失效，恢复旧配置不会复活cookie。然后正常停止服务并保留state。重新启用必须离线activate生成新代，旧cookie仍不可用。Secret/配置变更会封禁旧代；改实际corp/owner/app必须新state，不能直接接旧业务。

## 专用业务备份与恢复

先正常停止personal容器，确认数据库占用门已释放；不得删除database-owner目录强行越锁。若异常退出遗留门，先由4核实该state所有进程均已停止并保留证据，再评估恢复，不能自动清锁。旧trial导出器默认拒绝personal状态，不能放宽旧模式。

固定镜像内显式运行 `python src/app/personal_backup.py backup --state-dir /state --output /backup/new-backup --private-config /run/pilot/private.json`；backup输出必须不存在。verify使用 `verify --backup /backup/new-backup --private-config /run/pilot/private.json`。restore使用 `restore --backup /backup/new-backup --state-dir /restore/new-state --private-config /run/pilot/private.json`，目标必须新目录；随后对恢复state重新prepare/activate、核同本人组织/app绑定，再试启。

私有配置在此仅用于实际组织和owner/app绑定校验，备份不读Secret内容。产物类型personal_pilot_business_backup，保留business.sqlite3、backup.json、media、media.json、deployment.json；剔除session、登录挑战/授权码claim、频控和认证审计身份材料，不含Secret/私有配置。审计原库保留，业务备份不是身份审计备份。实际组织号和owner_scope_sha256写入专用manifest；错误组织/owner/app一律拒绝。Agent4传输脚本可校验此显式类型及哈希。

当前任务和候选员工仍为本地模拟，不是企业目录或企业派单。旧业务source_kind=demo_mvp/synthetic为继承的本地模拟工作流标签，不能据此推断本人实录音频为合成，也不能宣称真实企业执行。实际录音验收须单独记录采集设备、时间、保存与试听结果。

## 回滚与验收

回滚先stop撤权、停容器、保留原库和媒体。恢复已验业务备份到新目录，使用已验证兼容镜像，不让旧Demo镜像直接写新库。当前容器证据仅合成配置无网络，不证明实际手机麦克风、钉钉SSO、网页能力或真正A1设备工作流。最终须由0核本人真实登录和拒绝非本人、录音保存/试听、人工确认模拟任务及停用回退；真实A1全链路另验。
