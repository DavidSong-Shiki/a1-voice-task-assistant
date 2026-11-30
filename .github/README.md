# A1 语音任务助手

在钉钉里用一句语音下派工作任务：录音 → 语音识别 → 理解要做什么、交给谁、何时完成 → 确认后通过钉钉机器人发给负责人，并跟进完成情况。

本仓库只放开发源码。生产配置、账号凭据、业务数据和备份都不在这里。

> **接手维护请先读 [维护手册 MAINTENANCE.md](MAINTENANCE.md)**：架构、服务器、钉钉应用、大模型、发布与回滚、备份、排查和交接清单。

## 目录

| 模块 | 目录 | 说明 |
| --- | --- | --- |
| 后端 | [backend](../work/dsh/main-integration-20261109/backend) | FastAPI 服务、任务与下派逻辑、钉钉对接、测试 |
| 工作台前端 | [frontend](../work/dsh/main-integration-20261109/frontend) | React 18 + antd-mobile，手机优先，领导与员工共用 |
| 管理中心 | [admin-center](../work/admin-center-return-20261109) | 管理端前端 |
| Windows 部署工具 | [backend/deploy/windows](../work/dsh/main-integration-20261109/backend/deploy/windows) | 发布、回滚、配置备份脚本 |
| Windows 语音识别 | [backend/asr_windows](../work/dsh/main-integration-20261109/backend/asr_windows) | 本机 SenseVoice 语音识别服务 |

## 工作原理

1. **录音**：在工作台按住录音，上传到后端。
2. **识别**：本机语音识别服务把录音转成文字，不经过第三方语音接口。
3. **理解**：模型从文字中提取任务内容、负责人、截止时间和交付物。
4. **找人**：按通讯录匹配负责人，规则见 `backend/src/app/directory_recipients.py` 与 `person_phonetics.py`：
   - 字面一致或已登记的别名可以直接认定；
   - 读音相同或相近的名字按规则判断，全公司唯一时才自动认定；
   - 有多个可能的人选、部门对不上，或模型对人选不确定时，一律让下派人自己选。
5. **确认与下派**：信息不全时停在录音详情页，补全后提交。之后由钉钉机器人发送任务卡片，并跟进完成和反馈。

## 访问入口

- 工作台只有一个入口 `/app/`。
- 旧地址 `/`、`/leader`、`/employee` 及其 `index.html` 由后端 307 跳转到 `/app/`，并保留查询参数。机器人卡片里的 `/employee/?task_id=...` 链接靠这条跳转打开。

## 本地开发

### 后端

需要 Python 3.11 以上，依赖锁定在 `backend/requirements.lock.txt`（带哈希）。

```bash
cd work/dsh/main-integration-20261109/backend
python -m pip install --require-hashes -r requirements.lock.txt
python -m pip install pytest
PYTHONPATH=src python -m pytest -q -p no:cacheprovider tests
```

测试只用仓库内的夹具和合成数据，不连接钉钉，也不调用真实模型。

### 工作台前端

```bash
cd work/dsh/main-integration-20261109/frontend
npm ci
npm run dev          # 本地预览 http://127.0.0.1:5189
npm run build:app    # 类型检查后构建到 backend/web/app/
```

`checks/` 目录里是独立检查脚本，例如：

```bash
node checks/compat.test.mjs       # 旧内核 JS 兼容补丁
node checks/css-compat.test.mjs   # dvh 等新 CSS 都有回退写法
```

### 管理中心

```bash
cd work/admin-center-return-20261109
npm install
npm run build
```

## 浏览器兼容

最低支持 **Chromium 88 / Safari 14.1**，覆盖较旧的安卓手机和钉钉内置浏览器。

- **JS**：较新的方法在 `frontend/src/compat.ts` 中补齐，浏览器自带时不覆盖。目前补的是 `AbortSignal.timeout`、`crypto.randomUUID`、`Array/String.prototype.at` 和 `Object.hasOwn`。这个文件必须是 `formal.tsx` 的第一条 import。
- **CSS**：
  - 每条 `dvh` 声明前面紧挨着写一条 `vh` 回退；
  - `color-mix()` 先写一个固定颜色作为回退；
  - `:has()` 同时配一个 class 写法。

  新增样式时请保持这些写法。`css-compat.test.mjs` 会检查 dvh 回退。

## 部署

生产环境运行在 Windows Server 上，各服务注册为计划任务：Web、ASR、Sender、DirRefresh、Backup、Caddy。

- **发布**：用 `deploy/windows/release.ps1`。发布包由指定提交的 `git archive` 生成，先校验包的 SHA256 和逐文件清单，再整目录切换；失败时自动回滚。
- **回滚**：用 `deploy/windows/rollback.ps1`。
- **前端发布**：只替换 `web/app/`，同时保留上一版资源文件，避免已经打开的页面加载失败。发布后要核对 `/app/` 的 HTML 哈希、全部引用资源和旧入口跳转，不能只看返回 200。
- **备份**：每日备份只保存在服务器上。

详细步骤与退出码见 [deploy/windows/README.md](../work/dsh/main-integration-20261109/backend/deploy/windows/README.md)。

## 安全约定

- 不提交密钥、令牌、私密配置、通讯录或业务数据。需要配置时参照 `*.example.*` 文件。
- 测试和本地预览只用合成数据，不建真实任务、不发真实消息。
- 本仓库记录源码，线上实际运行的版本以每次发布的记录为准。
