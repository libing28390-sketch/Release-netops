# 认证、授权与公共约定

本文档说明 Nexora 内部平台 API（主应用 `/api/*`、`/api/v1/ai/*` 与根路径内部指标端点）的会话认证、RBAC 与资源级权限控制、License 运行时门禁、WebSocket 鉴权、分页与响应规范以及安全脱敏原则。

> 外部机器集成（`/api/v1/*`，`Authorization: Bearer nxk_live_*`）采用独立的 API Key 与 Scope 机制，请参见 [../open-api/authentication.md](../open-api/authentication.md)。

---

## 1. 会话认证（Session Bearer Token）

内部平台 API 使用服务端持久化会话令牌（HMAC-SHA256 生成的 64 位十六进制随机令牌，存储在 `sessions` 表并支持内存热缓存）。

### 1.1 获取与传递方式
1. 调用 `POST /api/login`（启用 MFA 时再调用 `POST /api/mfa/verify`）获取 `token`。
2. 后续所有受保护接口通过 HTTP 请求头传递：
   ```http
   Authorization: Bearer <session_token>
   ```
3. 登录与 `POST /api/grafana/session` 同时会下发 HttpOnly Cookie `nexora_grafana_session`（`Path=/grafana`、`SameSite=Lax`，HTTPS 下自动设置 `Secure`），专用于 `/grafana` 反向代理鉴权。
4. 若前端请求 `GET /api/session` 时附带请求头 `X-Nexora-Activity: 1`，服务端会按 30 秒节流窗口刷新会话 `last_active_at` 以延长空闲超时计时。

### 1.2 生命周期与安全策略
来自 `backend/core/config.py` 与 `backend/api/users.py` 的默认配置：
- **会话绝对 TTL（`SESSION_TTL_SECONDS`）**：默认 `86400` 秒（24 小时，最小 300 秒）。
- **空闲超时（`SESSION_IDLE_TIMEOUT_SECONDS`）**：默认 `1800` 秒（30 分钟，最小 60 秒）。
- **并发会话上限（`MAX_CONCURRENT_SESSIONS_PER_USER`）**：默认 `0`（不限制；大于 0 时按 `created_at` 淘汰最旧会话）。
- **会话缓存 TTL（`SESSION_CACHE_TTL_SECONDS`）**：默认 `15` 秒；用户修改密码、停用、删除或登出时立即失效对应缓存。
- **登录防暴力破解**：
  - `POST /api/login` 限流 `20/minute`（基于客户端 IP）。
  - 连续失败 **3 次**后触发图形验证码校验（响应头返回 `X-Captcha-Required: true`）。
  - 连续失败 **10 次**后锁定账号（基础锁定时长 `900` 秒，按失败次数倍增，最高 4 倍即 3600 秒），返回 `429 Too Many Requests`。

---

## 2. 公开端点与自助端点

全局依赖 `enforce_api_access`（`backend/core/api_security.py`）对主应用采用**默认拒绝（Default-Deny）**策略。只有以下精确模板路径在认证前放行：

### 2.1 免认证公开路由（`PUBLIC_ROUTES`）
| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` / `HEAD` | `/api/health` | 综合健康检查（含公开设备计数与组件状态） |
| `GET` | `/api/health/live` | 存活探针（Docker / 反向代理） |
| `GET` | `/api/system/info` | 系统基础版本与匿名许可摘要（带有效 Token 时返回完整信息） |
| `GET` | `/api/system/download-terminal-agent` | 下载工作站终端代理安装包 |
| `GET` | `/api/system/exchange-token` | 凭一次性终端令牌换取连接信息（内部校验令牌有效性） |
| `GET` | `/api/captcha/generate` | 生成登录图形验证码（限流 `60/minute`） |
| `POST` | `/api/login` | 用户名密码登录（限流 `20/minute`） |
| `POST` | `/api/mfa/verify` | 登录 MFA 二次校验 |
| `POST` | `/api/forgot-password/send-code` | 发送密码找回验证码（限流 `3/minute`） |
| `POST` | `/api/forgot-password/verify-code` | 校验通知验证码并换取重置票据（限流 `10/minute`） |
| `POST` | `/api/forgot-password/verify-mfa` | 校验 MFA 动态码并换取重置票据（限流 `10/minute`） |
| `POST` | `/api/forgot-password/reset` | 使用通知验证码/票据重置密码（限流 `5/minute`） |
| `POST` | `/api/forgot-password/mfa-reset` | 使用 MFA 动态码/票据重置密码（限流 `5/minute`） |
| `POST` | `/api/pam/web-sessions/exchange` | PAM Web 会话一次性交换（内部校验票据） |
| `POST` | `/api/pam/web-sessions/{session_id}/status` | PAM Web 会话代理状态回调 |
| `POST` | `/api/pam/web-sessions/{session_id}/recording` | PAM Web 会话代理录像回传 |
| `POST` | `/api/alerts/webhook/grafana` | Grafana 告警 Webhook 接收端 |

> **说明**：`/api/setup/*` **不在**公开路由白名单中，需持有有效会话（部分需 `Administrator` 角色）。非 `/api/` 前缀的内部 Prometheus 采集端点（`/metrics`、`/internal/collector-metrics`、`/hardware-metrics`）由网络隔离与 License 中间件控制。

### 2.2 自助路由（`SELF_SERVICE_ROUTES`，最低要求 `Viewer`）
- `PUT /api/users/{user_id}`（仅限本人或 `Administrator`）
- `POST /api/users/{user_id}/notify-test`（仅限本人或 `Administrator`）
- `POST /api/mfa/setup`、`POST /api/mfa/enable`、`POST /api/mfa/disable`
- `POST /api/notifications/read`（仅限本人通知状态）

---

## 3. RBAC 角色与资源级授权模型

### 3.1 粗粒度 HTTP 角色层级
`backend/core/rbac.py` 定义了三级继承角色（未显式声明依赖的路由由 `enforce_api_access` 按 HTTP 方法兜底）：

| 角色 | 等级 | 默认兜底映射 | 典型权限 |
|---|---|---|---|
| `Administrator` | 3 | `DELETE` 及系统管理路径 | 全局或租户级管理权限（持有 `role_profile="System Administrator"` 时为超级管理员） |
| `Operator` | 2 | `POST`、`PUT`、`PATCH` | 设备/配置/自动化操作与执行（不可直接审批高风险变更，遵循职责分离） |
| `Viewer` | 1 | `GET`、`HEAD`、`OPTIONS` 及自助路径 | 只读查看及受 `role_profile` / 资源范围约束的有限申请动作 |

### 3.2 命名角色画像（`role_profile`）
在粗粒度角色之上，系统通过 `RECOMMENDED_ROLE_PROFILES` 对资源与动作做细粒度收窄：
- **Administrator 侧**：`System Administrator`（拥有 `*:*` 全局超级权限）。
- **Viewer 侧合法画像（`VIEWER_PROFILES`）**：`Change Requester`、`Platform Viewer`、`Sales`、`Business Staff`（若 `Viewer` 持有白名单外的画像则默认拒绝）。
- **其他专业画像**：`Service Desk Manager`、`Template Developer`、`Platform Maintainer`、`Playbook Author`、`Release Manager`、`Scheduler Administrator`、`Automation Operator`。

### 3.3 资源级作用域（`user_resource_scopes`）
`authorize_resource()` 按以下维度评估权限：
- **作用域类型（`scope_type`）**：`global`、`tenant`、`site`、`device_group`。
- **模式（`scope_mode`）**：
  - `legacy`：无显式范围行时沿用角色/画像默认权限。
  - `restricted`：新建普通账号默认为受限模式，必须存在显式匹配的 `user_resource_scopes` 行，空列表等同于无权访问。
- 授权失败时返回 `403 Forbidden`，错误详情包含 `code: "RESOURCE_SCOPE_DENIED"`、`resource_type` 与 `action`。

### 3.4 业务受限账号（`BUSINESS_PROFILES`）
`Sales` 与 `Business Staff` 账号在进入任何业务路由前都会被 `BUSINESS_PROFILE_ROUTES` 白名单拦截；除以下自助接口与 `business_services_router` 注册的业务接口外，其余请求一律返回 `403 BUSINESS_PROFILE_ROUTE_DENIED`：
- `GET /api/session`、`POST /api/logout`
- `PUT /api/users/me/profile`、`PUT /api/users/{user_id}`
- `POST /api/mfa/setup`、`POST /api/mfa/enable`、`POST /api/mfa/disable`
- `GET /api/notifications`、`POST /api/notifications/read`

---

## 4. License 运行时门禁

- 除“无需 License 的基础路由”（`health`、`grafana_metrics`、`users`、`setup`、`system`、`storage`、`storage_usages`、`storage_providers`、`notifications`、`tags`）外，业务路由在会话鉴权通过后都会执行 `enforce_license_for_request()`。
- 当许可缺失、过期、被吊销或目标模块未授权时，请求被拒绝并返回对应 HTTP 错误。
- **敏感许可写操作**：`POST /api/system/license/modules` 与 `POST /api/system/license/activate` 要求 `Administrator` 角色并校验管理员密码二次认证（`current_password`）。

---

## 5. WebSocket 鉴权

主应用挂载 4 条 WebSocket 端点，均在握手阶段通过 `enforce_license_for_websocket()` 校验许可 entitlement，并在连接期间每 `12` 秒复核许可（被降级/吊销时服务端以 Close Code `4403` / `LICENSE_REVOKED` 主动断开）：

| 路径 | 认证机制 |
|---|---|
| `WS /api/pam/ws/local-terminal` | 请求头 `Authorization: Bearer local-relay-<32位hex>` 一次性中继票据（由 `POST /api/system/launch-terminal` 签发，TTL 20 分钟） |
| `WS /api/pam/ws/{session_token}` | 路径中的一次性 PAM 会话令牌 |
| `WS /api/pam/remote-desktop-ws/{ticket}` | 路径中的一次性远程桌面票据（访问日志自动脱敏） |
| `WS /api/ws/playbook/{execution_id}` | 遵循 Playbook 执行会话鉴权逻辑（详见 `domains/automation-config/`） |

---

## 6. 公共请求/响应与分页约定

- **请求体大小上限**：全局中间件 `enforce_request_body_limit` 默认限制 `REQUEST_BODY_MAX_BYTES = 150 MiB`（`157286400` 字节），超出返回 `413 REQUEST_BODY_TOO_LARGE`。
- **链路追踪头**：所有响应均携带 `X-Request-ID`（请求头传入合法值时原样透传，否则自动生成 `req_...`）。
- **压缩策略**：`SelectiveGZipMiddleware` 对 `>= 1024` 字节的响应启用 gzip 压缩，但自动绕过 SSE 流接口（`/api/ai/assistant/chat-stream`、`/api/v1/ai/chat-stream` 及 `Accept: text/event-stream`）。
- **分页风格**：内部 API 因模块历史演进存在两种主流分页形式，具体以单接口文档为准：
  1. **页码分页**：`page`（默认 `1`、`>= 1`）+ `page_size`（默认 `20`、`1..100` 或 `1..200`），返回 `{ "items": [...], "total": ..., "page": ..., "page_size": ... }` 或附带 `meta.pagination`。
  2. **限制条数列表**：`limit`（如 `30`、`100`），直接返回数组或 `{ "success": true, "data": [...] }`。
- **成功响应包裹**：部分新模块返回 `{ "success": true, "data": ..., "message": "..." }`，部分模块直接返回业务对象或数组，请以各接口“输出参数”小节为准。

---

## 7. 安全与脱敏规则

1. **禁止明文回显敏感凭据**：密码、固定 PIN、Webhook Secret、S3 Access/Secret Key 等写入后永不以明文返回（例如存储供应商仅返回 `access_key_id_masked` 与 `has_access_key` / `has_secret_key`，通知渠道 Webhook URL 按规则部分掩码且 Secret 仅返回 `***`）。
2. **审计日志自动脱敏**：`backend/services/audit_service.py` 在写入前递归替换所有含 `password`、`passwd`、`token`、`secret`、`private_key`、`community`、`authorization`、`credential`、`api_key` 子串或精确匹配 `code`、`approval_code`、`verification_code`、`mfa_code`、`totp`、`otp` 的字段为 `[REDACTED]`。
3. **WebSocket 票据日志脱敏**：Uvicorn 访问日志过滤器 `UvicornAccessTicketRedactionFilter` 自动擦除远程桌面 WebSocket 路径中的一次性票据。
4. **文档示例红线**：所有文档示例均使用 `<session_token>` / `<jwt_token>` 占位符与 RFC 5737 示例网段（`198.51.100.x`、`192.0.2.x`、`203.0.113.x`）。
