# A1 语音任务助手

A1 的当前开发源码。保留原工作区目录结构。

| 模块 | 目录 |
| --- | --- |
| 后端与测试 | [backend](../work/dsh/main-integration-20261109/backend) |
| 领导工作台 | [frontend](../work/dsh/main-integration-20261109/frontend) |
| 管理中心 | [admin-center](../work/admin-center-return-20261109) |

领导工作台可在其目录运行 `npm ci` 和 `npm run build`。管理中心可在其目录运行 `npm install` 和 `npm run build`。后端依赖见 `backend/requirements.lock.txt`，容器构建入口为 `backend/Dockerfile.personal`。

后端的 `web/` 包含其直接提供的静态资源。工作台和管理中心的新构建产物各自在对应前端的 `dist/` 目录生成。本仓库记录开发源码，线上版本由各次发布记录确认。

生产配置、账号凭据、业务数据和历史发布备份保存在各自的受控位置。测试使用仓库内的测试夹具和本地测试环境。


## 2026-11-10 当前源码快照

包含工作全貌与员工概览、员工完整任务页、首页性能与交互修复，以及已获用户认可的指令草稿新版预览：左滑显示删除按钮、确认删除、点击进入完整精确下派页、人员搜索和本机编辑恢复。

**这是源码同步，不代表这一版已发布到钉钉。** 草稿删除接口及 `can_delete` 当前仅在 `backend/tests/browser_employee_preview.py` 隔离夹具中提供；正式后端尚未实现。下派详情沿用原 input confirm 流程，正式成功/拒绝/未知结果恢复仍需完整验收。下一位发布 Agent 必须先补正式鉴权、版本与幂等、并发/录音恢复保护，再受控上线，不能只发布前端。

本地预览包含合成员工/任务/草稿，禁止外部传输，不可部署到生产。手机预览沿用现有局域网服务的 5335 端口和 `/leader/` 路径，前端构建后刷新。生产发布必须同时生成 `/leader/` 与 `/employee/` 两份一致 HTML、核对全部资源与 task_id 跳转，进行新鲜双份备份，镜像回退不覆盖数据库。

本轮预览验证：TypeScript 与 Vite 构建，Chromium/WebKit 的删除与编辑交互、320/390/1440 布局、深浅主题，以及 Chromium 触摸模拟。手机钉钉真机和正式删除/下派闭环不在这些通过证据内。交接包保留于原工作区 `outputs/handoff/draft-swipe-release-20261110/`，未将运行数据、生产配置或备份上传至本仓库。
