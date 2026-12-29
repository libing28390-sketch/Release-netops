# 鉴权、权限与公共约定

本文档定义 Nexora Open Platform API v1 所有接口共享的安全认证、权限模型、限流、分页、幂等与乐观锁规则。单接口文档不再重复展开以下公共约定。

---

## 1. 客户端标识（API ID）、API Key 与生命周期

Nexora 开放平台与公有云 `SecretId + SecretKey` 签名模式不同：**调用数据面 `/api/v1/*` 只需传递 Bearer API Key，无需额外传 SecretId 或手写请求签名**。相关核心标识分工如下：

| 概念 | 字段名 | 格式与示例 | 用途与可见性 |
|---|---|---|---|
| **客户端 ID（API ID）** | `id` / `public_id` | 字符串 UUID/ID（如 `cli_01j8a`） | 后台管理、密钥轮换（`rotate`）、吊销（`revoke`）、审计日志与导入作业关联检索；**不作为数据面请求头传递** |
| **来源编码** | `source_code` | 正则 `^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$`（如 `zabbix_prod`） | 隔离不同上游系统的 `external_id` 映射命名空间以及标签归属权 |
| **密钥展示前缀** | `key_prefix` | 前 17 位（如 `nxk_live_Ab12Cd34`） | 在控制台与管理接口中安全识别当前生效的密钥版本，不含敏感后缀 |
| **调用密钥（API Key）** | `api_key` | `nxk_live_<43位URL安全随机串>` | 数据面唯一调用凭据；**仅在创建或轮换时一次性明文返回**，后端只持久化不可逆摘要（`key_hash`），事后无法找回 |

> **客户端管理操作**：管理员通过后台控制台（Open Platform 页面）或管理面接口（[client-management.md](./endpoints/client-management.md)）完成客户端创建、密钥轮换（立即使旧 Key 失效）与吊销（立即生效）。当前版本不支持在线编辑已有客户端的权限/配额字段；如需变更权限，请新建客户端并吊销旧客户端。

### 1.1 数据面认证方式（Machine API Key）

所有 `/api/v1/*` 业务接口均需在 HTTP 请求头携带机器 API Key：

```http
Authorization: Bearer nxk_live_<token>
```

**严格入口校验顺序**（保证非法参数不污染幂等键、幂等重放不误扣活跃作业配额）：
1. 校验 `Authorization` 头是否以 `Bearer ` 开头（缺失返回 `401 UNAUTHORIZED`）。
2. 校验前缀是否为 `nxk_live_`（显式拒绝用户登录 JWT/Session Token，返回 `401 INVALID_API_KEY`）。
3. 后端计算不可逆摘要（配置环境变量 `OPEN_API_KEY_PEPPER` 时使用 HMAC-SHA256，否则使用 SHA-256；生产环境强烈建议设置独立 `OPEN_API_KEY_PEPPER`）并做恒定时间比对（不匹配返回 `401 INVALID_API_KEY`）。
4. 校验启用状态与吊销状态（禁用或已吊销返回 `401 API_KEY_REVOKED`，吊销后立即生效）。
5. 校验过期时间 `expires_at`（已过期返回 `401 API_KEY_EXPIRED`）。
6. 校验客户端来源 IP（优先取 `X-Forwarded-For` 首段，否则取直连 IP）是否命中 `allowed_cidrs`（未命中返回 `403 IP_NOT_ALLOWED`；`allowed_cidrs` 为空表示不限制）。
7. 扣减客户端分钟级滑动窗口限流配额（超限返回 `429 RATE_LIMIT_EXCEEDED`）。
8. 校验 Scope → 校验请求 Schema → 校验 `Idempotency-Key`（写 POST）→ 校验并发作业配额/执行写入。

> **安全说明**：客户端凭据、错误消息、异步导入作业明细及审计日志均自动对 `nxk_live_*` / `nxk_test_*`、密码、私钥、SNMP 团体字等敏感信息执行脱敏（`***REDACTED***`）。

---

## 2. 权限模型（四维最小权限）

每个 API 客户端可同时受以下 4 个维度约束，可通过 `GET /api/v1/me` 实时查询自身有效配置：

### 2.1 Scope 权限列表（共 13 项）

| Scope | 说明 | 典型适用接口 |
|---|---|---|
| `assets:read` | 读取授权站点范围内的物理资产列表与详情 | `GET /assets`、`GET /assets/{asset_id}` |
| `assets:write` | 创建、Upsert、Patch 或批量同步物理资产 | `POST /assets`、`POST /assets/upsert`、`PATCH /assets/{asset_id}`、`POST /assets/batch-upsert` |
| `assets:delete` | 删除授权站点范围内的物理资产（默认软下线，支持 `hard=true` 物理删除） | `DELETE /assets/{asset_id}` |
| `master_data:read` | 读取站点、机柜、标签、厂商、平台、资产类型等基础主数据 | `GET /sites`、`/racks`、`/tags`、`/vendors`、`/platforms`、`/asset-types` |
| `master_data:write` | 批量写入站点、机柜、标签定义 | `POST /sites/batch-upsert`、`/racks/batch-upsert`、`/tags/batch-upsert` |
| `master_data:delete` | 删除空站点、空机柜或标签定义 | `DELETE /sites/{site_id}`、`DELETE /racks/{rack_id}`、`DELETE /tags/{tag_id}` |
| `tags:create` | 允许自动创建不存在的标签，或单独调用标签批量写入 | `auto_create_tags=true`、`POST /tags/batch-upsert` |
| `credentials:read` | 读取脱敏后的可绑定凭据摘要（永不含明文密码） | `GET /credentials` |
| `credentials:bind` | 在资产创建/更新/批处理时绑定 `credential_id`、`admin_credential_id`、`snmp_credential_id` / `snmp_credential_name` | 资产写接口及 `POST /assets/batch-upsert` |
| `identify:trigger` | 允许在资产批量写入时启用 `enrollment_mode="identify"` 或 `"monitor"` 触发设备识别 | `POST /assets/batch-upsert` |
| `monitor:enroll` | 允许在资产批量写入时启用 `enrollment_mode="monitor"` 自动纳管监控 | `POST /assets/batch-upsert` |
| `import_jobs:read` | 查询异步导入作业状态、汇总与逐行明细 | `GET /import-jobs/{batch_id}`、`/items` |
| `import_jobs:write` | 重试导入作业中的可重试失败项或失败阶段 | `POST /import-jobs/{batch_id}/retry` |

### 2.2 站点隔离（`allowed_site_ids`）
- 当 `allowed_site_ids` 非空时：
  - 查询接口自动将结果过滤在授权站点集合内；若显式传入未授权的 `site_id` 参数，返回 `403 SITE_ACCESS_DENIED`。
  - 写入接口必须指定归属站点且在授权集合内，否则返回 `403 SITE_ACCESS_DENIED`。
- 当 `allowed_site_ids` 为空时，不限制站点范围（仍受 `tenant_id` 租户隔离约束）。

### 2.3 字段级写权限（`writable_fields`）与受保护字段
- 客户端可写字段受 `writable_fields` 白名单控制；尝试修改未授权字段返回 `422 FIELD_NOT_WRITABLE`。
- 更新已存在资产时，默认受保护字段（`asset_type`、`asset_tag`、`vendor`、`model`、`hostname`、`management_ip`、`u_height`）仅在客户端 `writable_fields` 显式放行时才允许修改。
- 系统只读字段（如 `id`、`public_id`、`version`、`created_at`、`updated_at`、`is_managed`、所有密码/团体字明文字段）永远禁止通过 Open API 写入。

### 2.4 许可证模块校验
- 所有请求均受运行时完整性与许可证模块校验约束；如未启用 `dcim` 模块写入机柜相关字段会返回 `403 LICENSE_MODULE_DISABLED`，未启用设备访问模块写入 `snmp_port` 或凭据绑定字段会返回 `422 FIELD_NOT_ALLOWED_IN_LICENSE_MODE`。

---

## 3. 限流与并发作业配额

| 限制项 | 默认值 | 说明 |
|---|---|---|
| **每分钟请求上限（`rate_limit_rpm`）** | `120` RPM | 基于 60 秒滑动窗口按客户端独立计数；鉴权后每次响应返回 `X-RateLimit-Limit`、`X-RateLimit-Remaining`、`X-RateLimit-Reset`；超限时返回 `429 RATE_LIMIT_EXCEEDED` 与 `Retry-After` |
| **并发活跃导入作业上限（`max_active_jobs`）** | `2` | 同一客户端处于 `queued` 或 `running` 状态的导入作业上限；超限时返回 `429 ACTIVE_JOB_QUOTA_EXCEEDED` |
| **请求体大小上限** | `2 MiB` | 原始请求体及 `Content-Encoding: gzip` 解压后均不得超过 `2,097,152` 字节，超限返回 `413 REQUEST_BODY_TOO_LARGE` |

---

## 4. 链路追踪（`X-Request-Id`）

- 调用方可传入自定义 `X-Request-Id` 请求头用于跨系统链路追踪；未传时服务端自动生成 `req_...`。
- 服务端在所有响应头返回 `X-Request-Id`，在所有错误响应体的 `request_id` 字段返回相同值，并写入 Open API 审计日志。

---

## 5. 游标分页与增量同步

所有分页查询接口遵循统一 `CursorPage<T>` 契约：
- Query 参数：`limit`（默认 `50`，范围 `1..200`）、`cursor`（不透明字符串，首次请求省略）。
- 响应字段：`items`（当前页数组）、`has_more`（布尔值）、`next_cursor`（`has_more=true` 时非空，原样传给下一页 `cursor`）。
- 传入非法或篡改的 `cursor` 返回 `400 INVALID_CURSOR`。
- 支持 `updated_after`（ISO-8601 UTC 字符串）的列表接口（`/assets`、`/sites`、`/racks`）可用于增量轮询。

---

## 6. 幂等性（`Idempotency-Key`）

所有单条写 `POST`（`/assets`、`/assets/upsert`）与批量写 `POST`（`/*/batch-upsert`）均强制要求 `Idempotency-Key` 请求头：
- **格式要求**：`1..128` 位可见 ASCII 字符且不含空白（正则 `^[\x21-\x7e]{1,128}$`），缺失返回 `400 MISSING_IDEMPOTENCY_KEY`，格式非法返回 `400 INVALID_IDEMPOTENCY_KEY`。
- **作用域**：`(client_id, operation, idempotency_key)`，记录保留 **7 天**。
- **行为规则**：
  - 同 Key + 相同请求体：直接重放原始响应（状态码、响应体），并在响应头附加 `X-Idempotency-Replayed: true`（批处理接口在校验活跃作业配额**之前**先执行幂等校验，确保重试不会误触发 `429`）。
  - 同 Key + 不同请求体：返回 `409`（单资产 POST 为 `IDEMPOTENCY_KEY_REUSED`，批量 POST 为 `IDEMPOTENCY_KEY_CONFLICT`）。
  - 同 Key 正在并发处理中：返回 `409`（单资产 POST 为 `IDEMPOTENCY_CONFLICT`，批量 POST 为 `IDEMPOTENCY_IN_FLIGHT`）。

---

## 7. 乐观锁（强 `ETag` / `If-Match`）与 JSON Merge Patch

- `GET /api/v1/assets/{asset_id}` 及单资产写接口返回强 `ETag`（例如 `"v3-9f86d081884c7d659a2feaa0"`）。
- `PATCH /api/v1/assets/{asset_id}` 必须传入精确匹配的强 `If-Match` 头（拒绝弱 ETag `W/...` 或通配符 `*`），缺失或不匹配返回 `412 VERSION_CONFLICT`。
- `PATCH` 请求体遵循 **RFC 7396 JSON Merge Patch**：
  - 未出现在 JSON 中的字段保持不变；
  - 字段值为 `null` 仅对 [data-types.md](./data-types.md) 中标注为 **Nullable** 的字段合法（表示清空该字段）；
  - 对非可空字段传 `null` 返回 `422 VALIDATION_ERROR`。

---

## 8. 客户端重试与退避指引

- **`429 RATE_LIMIT_EXCEEDED`**：按响应头 `Retry-After` 退避后重试。
- **`500` / `503` / 网络超时**：采用指数退避 + 抖动（1s / 2s / 4s，最多 3–5 次）；写 `POST` 必须复用原 `Idempotency-Key`。
- **`409 IDEMPOTENCY_CONFLICT` / `IDEMPOTENCY_IN_FLIGHT`**：等待 `1–3s` 后以相同 Key 和请求体重试以获取重放结果。
- **`412 VERSION_CONFLICT`**：禁止直接重试，须先重新 `GET` 获取最新强 `ETag`。
- **其余 `4xx`（`400`/`401`/`403`/`404`/`422`）**：禁止自动重试，请按 `code` 与 `details` 修正请求并保留 `request_id` 排查。
