# 系统与核心域 API 文档（System & Core）

本目录覆盖 Nexora 平台 **13 个系统与核心路由器、共 80 个已挂载接口**。公共会话认证、RBAC 模型、公开路由清单与错误格式详见 [../../authentication.md](../../authentication.md) 和 [../../error-codes.md](../../error-codes.md)。

| 文件 | 覆盖路由模块 | 接口数 | 说明 |
|---|---|---|---|
| [health-and-metrics.md](./health-and-metrics.md) | `health_router` (6)、`grafana_metrics_router` (3) | 9 | 系统健康检查、存活探针、运行指标、主机资源快照/历史与 Prometheus 抓取端点 |
| [users-and-auth.md](./users-and-auth.md) | `users_router` (24)、`access_scopes_router` (2) | 26 | 验证码、登录/登出/会话、MFA、密码找回、用户 CRUD、切换用户、Grafana 代理鉴权与用户资源权限范围 |
| [setup-and-system.md](./setup-and-system.md) | `setup_router` (5)、`system_router` (9) | 14 | 初始化向导、系统信息、许可证预览/模块开关/激活、更新检查、终端代理下载、令牌兑换与本地 SSH 中继 |
| [storage.md](./storage.md) | `storage_router` (3)、`storage_usages_router` (3)、`storage_providers_router` (6) | 12 | 存储健康状态、S3 对象浏览/读取、用途路由绑定与数据库 S3 供应商配置 |
| [notifications-tags-audit.md](./notifications-tags-audit.md) | `notifications_router` (2)、`tags_router` (15)、`audit_router` (2) | 19 | 个人通知流与已读标记、标签分类/定义/设备绑定/检索/播种、审计事件查询 |

> **说明**：`access_router`（`backend/api/access.py`）虽已在 `app_bootstrap.py` 挂载，但旧版未受控终端路由已移除（改由 `/api/pam/sessions` 承担），当前注册路由数为 **0**。
