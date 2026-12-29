# 管理面：客户端、密钥与运维治理接口

本文件覆盖 Nexora 开放平台**管理面**的全部 9 个接口（挂载前缀 `/api/open-api`，源码见 `backend/api/open_api_admin.py`），用于管理员创建客户端、签发/轮换/吊销 API Key，以及查询审计日志、外部主键映射与导入作业明细。

> **管理面与数据面差异说明**：
> - **认证方式**：全部管理面接口要求 Nexora **管理员会话**且具备 `Administrator` 角色（使用后台登录 JWT，**不接受** `nxk_live_*` 机器密钥）。
> - **响应包装**：管理面沿用 Nexora 后台统一格式 `{"success": true, "data": ...}`；异常返回 FastAPI 标准 `{"detail": "..."}`。
> - **分页方式**：管理面列表接口采用 `limit` / `offset` 偏移分页（与数据面 `/api/v1/*` 的游标分页区分）。
> - **当前限制**：暂未提供 `PATCH /api/open-api/clients/{client_id}` 在线编辑接口；如需调整既有客户端的 `scopes` / `allowed_site_ids` / `writable_fields` / 配额，请新建客户端并吊销旧客户端。

---

## 创建 API 客户端并签发密钥（`POST /api/open-api/clients`）

### 1. 接口描述
- **功能说明**：创建一个新的开放平台机器客户端（生成唯一 `id` / `public_id` 与 `nxk_live_*` 密钥），在响应中**仅此一次**返回明文 `api_key`，后端仅持久化 `key_prefix` 与不可逆 `key_hash`。
- **鉴权与权限**：需管理员登录态且具备 `Administrator` 角色。
- **限额与约束**：`source_code` 须匹配 `^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$`；`scopes` 自动校验合法性并去重排序；`allowed_cidrs` 校验为合法 IPv4/IPv6 网段；`rate_limit_rpm` 范围 `1..10000`；`max_active_jobs` 范围 `1..50`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/open-api/clients`
- **请求头**：管理员认证头（`Authorization: Bearer <admin_jwt>`），`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| Request Body | Body | 是 | [`OpenAPIClientCreateRequest`](../data-types.md#openapiclientcreaterequest) | 客户端创建配置（`extra="forbid"`） |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "data": OpenAPIClientKeyResult}`，详见 [`OpenAPIClientKeyResult`](../data-types.md#openapiclientkeyresult)。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/open-api/clients" \
  -H "Authorization: Bearer <admin_jwt>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "zabbix-sync-readonly",
    "tenant_id": "tenant-default",
    "source_code": "zabbix_prod",
    "scopes": ["assets:read", "master_data:read", "credentials:read"],
    "allowed_site_ids": ["site_dc1"],
    "writable_fields": [],
    "rate_limit_rpm": 120,
    "max_active_jobs": 2,
    "allowed_cidrs": ["198.51.100.10/32"],
    "expires_at": "2027-12-31T23:59:59Z"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://198.51.100.10", token="<admin_jwt>")
res = client.open_api_admin.create_client(
    {
        "name": "zabbix-sync-readonly",
        "tenant_id": "tenant-default",
        "source_code": "zabbix_prod",
        "scopes": ["assets:read", "master_data:read", "credentials:read"],
        "allowed_site_ids": ["site_dc1"],
        "writable_fields": [],
        "rate_limit_rpm": 120,
        "max_active_jobs": 2,
        "allowed_cidrs": ["198.51.100.10/32"],
        "expires_at": "2027-12-31T23:59:59Z",
    }
)
print(res["data"]["client"]["id"], res["data"]["client"]["key_prefix"])
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "client": {
      "id": "cli_01j8a",
      "public_id": "cli_pub_01j8a",
      "name": "zabbix-sync-readonly",
      "tenant_id": "tenant-default",
      "source_code": "zabbix_prod",
      "key_prefix": "nxk_live_Ab12Cd34",
      "scopes": ["assets:read", "credentials:read", "master_data:read"],
      "allowed_site_ids": ["site_dc1"],
      "writable_fields": [],
      "rate_limit_rpm": 120,
      "max_active_jobs": 2,
      "allowed_cidrs": ["198.51.100.10/32"],
      "is_active": true,
      "expires_at": "2027-12-31T23:59:59Z",
      "revoked_at": null,
      "last_used_at": null,
      "created_by": "admin",
      "created_at": "2026-12-29T05:30:00Z",
      "updated_at": "2026-12-29T05:30:00Z"
    },
    "api_key": "nxk_live_example_one_time_plaintext_key"
  }
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["body", "scopes"],
      "msg": "Value error, Unsupported scope(s): unknown:scope",
      "type": "value_error"
    }
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 触发条件 |
|---|---|---|
| `401` / `403` | 未登录或非 `Administrator` 角色 | 管理员身份校验失败 |
| `422` | 参数校验失败 | 非法 `scopes`、非法 `allowed_cidrs`、非法 `source_code` 或数值越界 |

---

## 查询 API 客户端列表（`GET /api/open-api/clients`）

### 1. 接口描述
- **功能说明**：分页列出已注册的开放平台 API 客户端脱敏视图（仅显示 `key_prefix`，永不返回 `api_key` 或 `key_hash`）。
- **鉴权与权限**：需 `Administrator` 角色。
- **限额与约束**：`limit` 范围 `1..500`（默认 `100`），`offset >= 0`（默认 `0`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/open-api/clients`
- **请求头**：管理员认证头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tenant_id` | Query | 否 | `string` | 按租户 ID 过滤（最大 128 字符） |
| `limit` | Query | 否 | `integer` | 返回条数，默认 `100`，范围 `1..500` |
| `offset` | Query | 否 | `integer` | 偏移量，默认 `0`，`>= 0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "data": OpenAPIClient[]}`，元素结构见 [`OpenAPIClient`](../data-types.md#openapiclient)。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/open-api/clients?limit=50&offset=0" \
  -H "Authorization: Bearer <admin_jwt>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://198.51.100.10", token="<admin_jwt>")
res = client.open_api_admin.list_clients(limit=50, offset=0)
print(res["data"])
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": [
    {
      "id": "cli_01j8a",
      "public_id": "cli_pub_01j8a",
      "name": "zabbix-sync-readonly",
      "tenant_id": "tenant-default",
      "source_code": "zabbix_prod",
      "key_prefix": "nxk_live_Ab12Cd34",
      "scopes": ["assets:read", "credentials:read", "master_data:read"],
      "allowed_site_ids": ["site_dc1"],
      "writable_fields": [],
      "rate_limit_rpm": 120,
      "max_active_jobs": 2,
      "allowed_cidrs": ["198.51.100.10/32"],
      "is_active": true,
      "expires_at": "2027-12-31T23:59:59Z",
      "revoked_at": null,
      "last_used_at": "2026-12-29T05:40:00Z",
      "created_by": "admin",
      "created_at": "2026-12-29T05:30:00Z",
      "updated_at": "2026-12-29T05:30:00Z"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Administrator role required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 触发条件 |
|---|---|---|
| `401` / `403` | 未登录或非 `Administrator` 角色 | 管理员身份校验失败 |

---

## 查询单个 API 客户端详情（`GET /api/open-api/clients/{client_id}`）

### 1. 接口描述
- **功能说明**：按 `client_id` 获取单个开放平台客户端的脱敏配置详情。
- **鉴权与权限**：需 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/open-api/clients/{client_id}`
- **请求头**：管理员认证头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `client_id` | Path | 是 | `string` | 客户端 `id` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "data": OpenAPIClient}`，详见 [`OpenAPIClient`](../data-types.md#openapiclient)。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/open-api/clients/cli_01j8a" \
  -H "Authorization: Bearer <admin_jwt>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://198.51.100.10", token="<admin_jwt>")
res = client.open_api_admin.get_client("cli_01j8a")
print(res["data"])
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "id": "cli_01j8a",
    "public_id": "cli_pub_01j8a",
    "name": "zabbix-sync-readonly",
    "tenant_id": "tenant-default",
    "source_code": "zabbix_prod",
    "key_prefix": "nxk_live_Ab12Cd34",
    "scopes": ["assets:read", "credentials:read", "master_data:read"],
    "is_active": true
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Open API client not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 触发条件 |
|---|---|---|
| `404` | `Open API client not found` | 指定 `client_id` 不存在 |

---

## 轮换 API 客户端密钥（`POST /api/open-api/clients/{client_id}/rotate`）

### 1. 接口描述
- **功能说明**：为指定客户端生成全新 `nxk_live_*` 密钥并覆盖存储的 `key_prefix` / `key_hash`；**旧密钥立即失效**，新密钥明文仅本次返回一次。客户端的 `id`、`source_code`、权限和配额保持不变。
- **鉴权与权限**：需 `Administrator` 角色。
- **限额与约束**：无宽限期，轮换后请立即同步更新下游集成方密钥配置。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/open-api/clients/{client_id}/rotate`
- **请求头**：管理员认证头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `client_id` | Path | 是 | `string` | 客户端 `id` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "data": OpenAPIClientKeyResult}`，详见 [`OpenAPIClientKeyResult`](../data-types.md#openapiclientkeyresult)。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/open-api/clients/cli_01j8a/rotate" \
  -H "Authorization: Bearer <admin_jwt>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://198.51.100.10", token="<admin_jwt>")
res = client.open_api_admin.rotate_client_key("cli_01j8a")
print(res["data"]["client"]["key_prefix"])
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "client": {
      "id": "cli_01j8a",
      "public_id": "cli_pub_01j8a",
      "name": "zabbix-sync-readonly",
      "key_prefix": "nxk_live_Zy98Xw76",
      "is_active": true
    },
    "api_key": "nxk_live_example_rotated_plaintext_key"
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Open API client not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 触发条件 |
|---|---|---|
| `404` | `Open API client not found` | 指定 `client_id` 不存在 |

---

## 吊销 API 客户端（`POST /api/open-api/clients/{client_id}/revoke`）

### 1. 接口描述
- **功能说明**：立即停用指定客户端（`is_active=false` 并记录 `revoked_at`），此后该客户端所有数据面 `/api/v1/*` 请求立即返回 `401 API_KEY_REVOKED`。
- **鉴权与权限**：需 `Administrator` 角色。
- **限额与约束**：即时生效，不可逆恢复（如需重新授权请新建客户端）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/open-api/clients/{client_id}/revoke`
- **请求头**：管理员认证头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `client_id` | Path | 是 | `string` | 客户端 `id` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "data": OpenAPIClient}`，详见 [`OpenAPIClient`](../data-types.md#openapiclient)。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/open-api/clients/cli_01j8a/revoke" \
  -H "Authorization: Bearer <admin_jwt>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://198.51.100.10", token="<admin_jwt>")
res = client.open_api_admin.revoke_client("cli_01j8a")
print(res["data"]["revoked_at"])
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "id": "cli_01j8a",
    "public_id": "cli_pub_01j8a",
    "name": "zabbix-sync-readonly",
    "is_active": false,
    "revoked_at": "2026-12-29T06:00:00Z"
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Open API client not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 触发条件 |
|---|---|---|
| `404` | `Open API client not found` | 指定 `client_id` 不存在 |

---

## 查询开放平台审计日志（`GET /api/open-api/audit-logs`）

### 1. 接口描述
- **功能说明**：按客户端、来源编码或 `request_id` 检索数据面调用审计日志；所有返回记录均自动执行递归脱敏（隐藏任何密钥、密码、SNMP 团体字）。
- **鉴权与权限**：需 `Administrator` 角色。
- **限额与约束**：`limit` 范围 `1..500`（默认 `100`），`offset >= 0`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/open-api/audit-logs`
- **请求头**：管理员认证头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `client_id` | Query | 否 | `string` | 按客户端 ID 过滤（最大 128 字符） |
| `source_code` | Query | 否 | `string` | 按来源编码过滤（最大 64 字符） |
| `request_id` | Query | 否 | `string` | 按全链路 `X-Request-Id` 精准排查（最大 128 字符） |
| `limit` | Query | 否 | `integer` | 返回条数，默认 `100`，范围 `1..500` |
| `offset` | Query | 否 | `integer` | 偏移量，默认 `0`，`>= 0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "data": OpenAPIAuditLog[]}`，元素结构见 [`OpenAPIAuditLog`](../data-types.md#openapiauditlog)。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/open-api/audit-logs?request_id=req_01j8pat01&limit=20" \
  -H "Authorization: Bearer <admin_jwt>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://198.51.100.10", token="<admin_jwt>")
res = client.open_api_admin.list_audit_logs(request_id="req_01j8pat01", limit=20)
print(res["data"])
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": [
    {
      "id": "aud_01j8001",
      "request_id": "req_01j8pat01",
      "client_id": "cli_01j8a",
      "tenant_id": "tenant-default",
      "source_code": "zabbix_prod",
      "method": "PATCH",
      "path": "/assets/ast_pub_01j8sw01",
      "action": "patch:/assets/ast_pub_01j8sw01",
      "status_code": 412,
      "result": "error",
      "ip_address": "198.51.100.10",
      "diff_json": {},
      "created_at": "2026-12-29T05:45:00Z"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Administrator role required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 触发条件 |
|---|---|---|
| `401` / `403` | 未登录或非 `Administrator` 角色 | 管理员身份校验失败 |

---

## 查询外部资源映射表（`GET /api/open-api/mappings`）

### 1. 接口描述
- **功能说明**：检索 `(tenant_id, resource_type, source_code, external_id)` 与 Nexora 内部 `resource_public_id` 之间的映射关系，用于多源对账与冲突排查。
- **鉴权与权限**：需 `Administrator` 角色。
- **限额与约束**：`resource_type` 仅允许 `asset`、`site`、`rack`；`limit` 范围 `1..500`（默认 `100`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/open-api/mappings`
- **请求头**：管理员认证头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tenant_id` | Query | 否 | `string` | 按租户 ID 过滤（最大 128 字符） |
| `resource_type` | Query | 否 | `string` | 资源类型：`asset` / `site` / `rack` |
| `source_code` | Query | 否 | `string` | 来源编码（最大 64 字符） |
| `external_id` | Query | 否 | `string` | 外部主键（最大 256 字符） |
| `limit` | Query | 否 | `integer` | 返回条数，默认 `100`，范围 `1..500` |
| `offset` | Query | 否 | `integer` | 偏移量，默认 `0`，`>= 0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "data": ExternalResourceMapping[]}`，元素结构见 [`ExternalResourceMapping`](../data-types.md#externalresourcemapping)。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/open-api/mappings?resource_type=asset&source_code=zabbix_prod" \
  -H "Authorization: Bearer <admin_jwt>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://198.51.100.10", token="<admin_jwt>")
res = client.open_api_admin.list_mappings(resource_type="asset", source_code="zabbix_prod")
print(res["data"])
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": [
    {
      "id": "map_01j8001",
      "tenant_id": "tenant-default",
      "resource_type": "asset",
      "resource_public_id": "ast_pub_01j8sw01",
      "source_code": "zabbix_prod",
      "external_id": "cmdb-net-1001",
      "created_at": "2026-10-05T04:00:00Z",
      "last_synced_at": "2026-12-20T06:30:00Z",
      "source_updated_at": "2026-12-20T06:29:00Z"
    }
  ]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["query", "resource_type"],
      "msg": "String should match pattern '^(asset|site|rack)$'",
      "type": "string_pattern_mismatch"
    }
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 触发条件 |
|---|---|---|
| `422` | 参数校验失败 | `resource_type` 不在 `asset`/`site`/`rack` 范围内 |

---

## 管理面查询导入作业列表（`GET /api/open-api/import-jobs`）

### 1. 接口描述
- **功能说明**：跨客户端全局检索所有异步导入作业状态、配置与统计汇总，按创建时间倒序返回。
- **鉴权与权限**：需 `Administrator` 角色。
- **限额与约束**：`limit` 范围 `1..200`（默认 `50`），`offset >= 0`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/open-api/import-jobs`
- **请求头**：管理员认证头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tenant_id` | Query | 否 | `string` | 按租户 ID 过滤（最大 128 字符） |
| `source_code` | Query | 否 | `string` | 按来源编码过滤（最大 64 字符） |
| `resource_type` | Query | 否 | `string` | 资源类型：`asset` / `site` / `rack` / `tag` |
| `status` | Query | 否 | `string` | 作业状态：`queued` / `running` / `completed` / `partial_failed` / `failed` |
| `dry_run` | Query | 否 | `boolean` | 按是否干跑过滤 |
| `limit` | Query | 否 | `integer` | 返回条数，默认 `50`，范围 `1..200` |
| `offset` | Query | 否 | `integer` | 偏移量，默认 `0`，`>= 0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "data": OpenAPIImportJobAdmin[]}`，元素结构见 [`OpenAPIImportJobAdmin`](../data-types.md#openapiimportjobadmin)。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/open-api/import-jobs?resource_type=asset&status=partial_failed&limit=20" \
  -H "Authorization: Bearer <admin_jwt>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://198.51.100.10", token="<admin_jwt>")
res = client.open_api_admin.list_import_jobs(
    resource_type="asset",
    status="partial_failed",
    limit=20,
)
print(res["data"])
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": [
    {
      "batch_id": "job_01j8ast001",
      "client_id": "cli_01j8a",
      "tenant_id": "tenant-default",
      "source_code": "cmdb_prod",
      "resource_type": "asset",
      "operation": "POST:/api/v1/assets/batch-upsert",
      "dry_run": false,
      "status": "partial_failed",
      "attempt": 1,
      "on_conflict": "update",
      "enrollment_mode": "inventory_only",
      "summary": {
        "total": 10,
        "created": 8,
        "updated": 1,
        "unchanged": 0,
        "skipped": 0,
        "conflicts": 1,
        "invalid": 0,
        "failed": 0
      },
      "created_at": "2026-12-29T05:35:00Z",
      "started_at": "2026-12-29T05:35:01Z",
      "finished_at": "2026-12-29T05:35:04Z"
    }
  ]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["query", "resource_type"],
      "msg": "String should match pattern '^(asset|site|rack|tag)$'",
      "type": "string_pattern_mismatch"
    }
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 触发条件 |
|---|---|---|
| `422` | 参数校验失败 | `resource_type` 非法或分页参数越界 |

---

## 管理面查询导入作业明细（`GET /api/open-api/import-jobs/{batch_id}/items`）

### 1. 接口描述
- **功能说明**：管理员查看任意指定导入作业的作业概要与脱敏后的逐行明细（按 `row_index` 升序），用于协助集成方定位冲突与失败原因。
- **鉴权与权限**：需 `Administrator` 角色。
- **限额与约束**：`limit` 范围 `1..500`（默认 `100`），`offset >= 0`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/open-api/import-jobs/{batch_id}/items`
- **请求头**：管理员认证头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `batch_id` | Path | 是 | `string` | 作业 ID |
| `action` | Query | 否 | `string` | 按行动作过滤（`create`/`update`/`unchanged`/`skip`/`conflict`/`invalid`/`failed`） |
| `limit` | Query | 否 | `integer` | 返回条数，默认 `100`，范围 `1..500` |
| `offset` | Query | 否 | `integer` | 偏移量，默认 `0`，`>= 0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "data": {"job": OpenAPIImportJobAdmin, "items": OpenAPIImportJobItemAdmin[]}}`，字段定义见 [`OpenAPIImportJobAdmin`](../data-types.md#openapiimportjobadmin) 与 [`OpenAPIImportJobItemAdmin`](../data-types.md#openapiimportjobitemadmin)。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/open-api/import-jobs/job_01j8ast001/items?action=conflict&limit=50" \
  -H "Authorization: Bearer <admin_jwt>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://198.51.100.10", token="<admin_jwt>")
res = client.open_api_admin.get_import_job_items("job_01j8ast001", action="conflict", limit=50)
print(res["data"]["items"])
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "job": {
      "batch_id": "job_01j8ast001",
      "client_id": "cli_01j8a",
      "resource_type": "asset",
      "status": "partial_failed",
      "attempt": 1
    },
    "items": [
      {
        "id": "item_01j8002",
        "batch_id": "job_01j8ast001",
        "row": 2,
        "row_index": 1,
        "external_id": "cmdb-net-2002",
        "action": "conflict",
        "resource_public_id": null,
        "field": "management_ip",
        "code": "EXTERNAL_MAPPING_REQUIRED",
        "message": "Existing asset matched by identity field; confirm external mapping before syncing.",
        "changes": {},
        "stage_inventory": "failed",
        "stage_identify": "skipped",
        "stage_monitor": "skipped",
        "retryable": false
      }
    ]
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Open API import job not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 触发条件 |
|---|---|---|
| `404` | `Open API import job not found` | 指定 `batch_id` 不存在 |
