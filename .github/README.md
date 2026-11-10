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
