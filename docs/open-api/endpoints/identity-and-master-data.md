# 身份与基础主数据接口

本文件覆盖 API 客户端身份自检与基础主数据只读接口（共 8 个接口）。所有公共鉴权、限流、游标分页与公共错误码规则详见 [authentication.md](../authentication.md) 与 [error-codes.md](../error-codes.md)。

---

## 查询当前 API 客户端身份（`GET /api/v1/me`）

### 1. 接口描述
- **功能说明**：返回当前 API Key 对应的客户端身份、租户、来源编码、已授予 Scope、站点白名单、可写字段白名单及配额配置，常用于联调自检。
- **鉴权与权限**：只需携带有效的机器 API Key（`nxk_live_*`），无需额外业务 Scope。
- **限额与约束**：计入客户端分钟级限流配额（`rate_limit_rpm`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/me`
- **请求头**：无特有请求头，参见 [authentication.md](../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头（`X-Request-Id`、`X-RateLimit-*`）。
- **响应体**：[`MeResponse`](../data-types.md#meresponse)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/v1/me" \
  -H "Authorization: Bearer nxk_live_example_token"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
me = client.me()
print(me["client_id"], me["scopes"])
```
- **成功响应示例**：
```json
{
  "client_id": "cli_01j8a",
  "public_id": "cli_pub_01j8a",
  "name": "zabbix-sync-readonly",
  "tenant_id": "tenant-default",
  "source_code": "zabbix_prod",
  "scopes": ["assets:read", "credentials:read", "master_data:read"],
  "allowed_site_ids": ["site_dc1"],
  "writable_fields": [],
  "rate_limit_rpm": 120,
  "max_active_jobs": 2,
  "expires_at": "2027-12-31T23:59:59Z"
}
```
- **失败响应示例（401）**：
```json
{
  "code": "INVALID_API_KEY",
  "message": "Invalid API key format; machine API key required.",
  "request_id": "req_01j8me01",
  "details": []
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../error-codes.md)。


---

## 查询授权站点列表（`GET /api/v1/sites`）

### 1. 接口描述
- **功能说明**：游标分页查询当前客户端授权范围内的站点列表，支持按 `external_id` 精准查与按 `updated_after` 增量拉取。
- **鉴权与权限**：需持有 `master_data:read` Scope；自动过滤在 `allowed_site_ids` 范围内。
- **限额与约束**：`limit` 范围 `1..200`，默认 `50`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/sites`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 每页条数，默认 `50`，范围 `1..200` |
| `cursor` | Query | 否 | `string` | 上一页返回的 `next_cursor` |
| `external_id` | Query | 否 | `string` | 按外部系统主键筛选（最大 256 字符） |
| `updated_after` | Query | 否 | `string` | 增量同步时间下界，ISO-8601 UTC（最大 64 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：[`CursorPage<SiteSummary>`](../data-types.md#sitesummary)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/v1/sites?limit=50&updated_after=2026-12-01T00:00:00Z" \
  -H "Authorization: Bearer nxk_live_example_token"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
page = client.list_sites(limit=50, updated_after="2026-12-01T00:00:00Z")
print(page["items"], page["next_cursor"])
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "site_dc1",
      "public_id": "site_dc1",
      "version": 1,
      "site_code": "DC-SH-01",
      "site_name": "上海一区机房",
      "country": "CN",
      "state_province": "Shanghai",
      "city": "Shanghai",
      "district": "Pudong",
      "timezone": "Asia/Shanghai",
      "address": "示例园区 A 栋",
      "status": "active",
      "external_id": "cmdb-site-1001",
      "created_at": "2026-10-01T08:00:00Z",
      "updated_at": "2026-12-10T09:15:00Z"
    }
  ],
  "has_more": false,
  "next_cursor": null
}
```
- **失败响应示例（400）**：
```json
{
  "code": "INVALID_CURSOR",
  "message": "Malformed pagination cursor.",
  "request_id": "req_01j8site01",
  "details": [
    {
      "field": "cursor",
      "code": "INVALID_CURSOR",
      "message": "Invalid cursor"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../error-codes.md)。


---

## 查询授权机柜列表（`GET /api/v1/racks`）

### 1. 接口描述
- **功能说明**：游标分页查询当前客户端授权范围内的机柜列表，支持按站点、`external_id` 与 `updated_after` 过滤。
- **鉴权与权限**：需持有 `master_data:read` Scope；若显式传入不在 `allowed_site_ids` 内的 `site_id`，返回 `403 SITE_ACCESS_DENIED`。
- **限额与约束**：`limit` 范围 `1..200`，默认 `50`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/racks`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 每页条数，默认 `50`，范围 `1..200` |
| `cursor` | Query | 否 | `string` | 上一页返回的 `next_cursor` |
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤（最大 128 字符，须在授权站点内） |
| `external_id` | Query | 否 | `string` | 按外部系统主键筛选（最大 256 字符） |
| `updated_after` | Query | 否 | `string` | 增量同步时间下界，ISO-8601 UTC（最大 64 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：[`CursorPage<RackSummary>`](../data-types.md#racksummary)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/v1/racks?site_id=site_dc1&limit=50" \
  -H "Authorization: Bearer nxk_live_example_token"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
page = client.list_racks(site_id="site_dc1", limit=50)
print(page["items"])
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "rack_a01",
      "public_id": "rack_a01",
      "version": 2,
      "site_id": "site_dc1",
      "rack_code": "A-01",
      "rack_name": "核心网络柜 A01",
      "floor": "2F",
      "room": "R201",
      "row": "A",
      "total_u": 42,
      "used_u": 18,
      "available_u": 24,
      "status": "active",
      "description": "",
      "external_id": "cmdb-rack-a01",
      "created_at": "2026-10-01T08:30:00Z",
      "updated_at": "2026-12-12T10:00:00Z"
    }
  ],
  "has_more": false,
  "next_cursor": null
}
```
- **失败响应示例（403）**：
```json
{
  "code": "SITE_ACCESS_DENIED",
  "message": "Requested site is outside the API client's authorized site scope.",
  "request_id": "req_01j8rack01",
  "details": []
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../error-codes.md)。


---

## 查询标签定义列表（`GET /api/v1/tags`）

### 1. 接口描述
- **功能说明**：游标分页查询系统内标签定义，支持按分类 `category` 过滤。
- **鉴权与权限**：需持有 `master_data:read` Scope。
- **限额与约束**：`limit` 范围 `1..200`，默认 `50`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/tags`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 每页条数，默认 `50`，范围 `1..200` |
| `cursor` | Query | 否 | `string` | 上一页返回的 `next_cursor` |
| `category` | Query | 否 | `string` | 按标签分类筛选（最大 64 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：[`CursorPage<TagSummary>`](../data-types.md#tagsummary)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/v1/tags?category=env&limit=50" \
  -H "Authorization: Bearer nxk_live_example_token"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
page = client.list_tags(category="env", limit=50)
print(page["items"])
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "tag_01",
      "category": "env",
      "code": "prod",
      "label": "Production",
      "label_zh": "生产环境",
      "color": "#ef4444",
      "description": "生产网段核心资产",
      "source_type": "manual",
      "is_active": true,
      "created_at": "2026-10-01T08:00:00Z",
      "updated_at": "2026-10-01T08:00:00Z"
    }
  ],
  "has_more": false,
  "next_cursor": null
}
```
- **失败响应示例（403）**：
```json
{
  "code": "INSUFFICIENT_SCOPE",
  "message": "API client lacks required scope.",
  "request_id": "req_01j8tag01",
  "details": [
    {
      "field": "scopes",
      "code": "MISSING_SCOPE",
      "message": "Missing scope: master_data:read"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../error-codes.md)。


---

## 查询标准厂商字典（`GET /api/v1/vendors`）

### 1. 接口描述
- **功能说明**：获取 Nexora 标准厂商字典列表，用于在写入资产或同步映射时对齐厂商编码。
- **鉴权与权限**：需持有 `master_data:read` Scope。
- **限额与约束**：一次性返回全量字典（非游标分页）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/vendors`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | [`VendorSummary`](../data-types.md#vendorsummary)[] | 标准厂商字典列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/v1/vendors" \
  -H "Authorization: Bearer nxk_live_example_token"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
vendors = client.list_vendors()
print(vendors["items"])
```
- **成功响应示例**：
```json
{
  "items": [
    { "code": "huawei", "name": "Huawei" },
    { "code": "h3c", "name": "H3C" },
    { "code": "cisco", "name": "Cisco" }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "code": "INSUFFICIENT_SCOPE",
  "message": "API client lacks required scope.",
  "request_id": "req_01j8vnd01",
  "details": [
    {
      "field": "scopes",
      "code": "MISSING_SCOPE",
      "message": "Missing scope: master_data:read"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../error-codes.md)。


---

## 查询标准平台字典（`GET /api/v1/platforms`）

### 1. 接口描述
- **功能说明**：获取当前租户可见的标准设备平台与连接驱动字典，用于在资产同步或第三方监控模板映射时校验 `platform` 字段。
- **鉴权与权限**：需持有 `master_data:read` Scope。
- **限额与约束**：一次性返回全量字典（非游标分页）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/platforms`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | [`PlatformSummary`](../data-types.md#platformsummary)[] | 标准平台字典列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/v1/platforms" \
  -H "Authorization: Bearer nxk_live_example_token"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
platforms = client.list_platforms()
print(platforms["items"])
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "platform_code": "h3c_comware",
      "name_en": "H3C Comware",
      "name_zh": "华三 Comware",
      "vendor": "h3c",
      "connection_driver": "hp_comware",
      "status": "ACTIVE"
    }
  ]
}
```
- **失败响应示例（401）**：
```json
{
  "code": "UNAUTHORIZED",
  "message": "Missing or invalid Authorization Bearer API key.",
  "request_id": "req_01j8plt01",
  "details": []
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../error-codes.md)。


---

## 查询标准资产类型字典（`GET /api/v1/asset-types`）

### 1. 接口描述
- **功能说明**：获取系统支持的资产类型标准字典。
- **鉴权与权限**：需持有 `master_data:read` Scope。
- **限额与约束**：一次性返回全量字典（非游标分页）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/asset-types`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | [`AssetTypeSummary`](../data-types.md#assettypesummary)[] | 标准资产类型字典列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/v1/asset-types" \
  -H "Authorization: Bearer nxk_live_example_token"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
asset_types = client.list_asset_types()
print(asset_types["items"])
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "code": "network_device",
      "name": "Network Device",
      "description": "Switches, routers, wireless controllers"
    },
    {
      "code": "server",
      "name": "Server",
      "description": "Physical compute servers"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "code": "INSUFFICIENT_SCOPE",
  "message": "API client lacks required scope.",
  "request_id": "req_01j8at01",
  "details": [
    {
      "field": "scopes",
      "code": "MISSING_SCOPE",
      "message": "Missing scope: master_data:read"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../error-codes.md)。


---

## 查询可绑定凭据摘要（`GET /api/v1/credentials`）

### 1. 接口描述
- **功能说明**：游标分页查询可供资产绑定或第三方系统映射引用的凭据摘要。**严格脱敏，永不返回任何明文密码、私钥或 SNMP 团体字。**
- **鉴权与权限**：需持有 `credentials:read` Scope。
- **限额与约束**：`limit` 范围 `1..200`，默认 `50`；可按 `protocol` 筛选（如 `snmp`、`ssh`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/credentials`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 每页条数，默认 `50`，范围 `1..200` |
| `cursor` | Query | 否 | `string` | 上一页返回的 `next_cursor` |
| `protocol` | Query | 否 | `string` | 按凭据协议过滤，如 `snmp`、`ssh`（最大 64 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：[`CursorPage<CredentialSummary>`](../data-types.md#credentialsummary)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/v1/credentials?protocol=snmp&limit=50" \
  -H "Authorization: Bearer nxk_live_example_token"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
creds = client.list_credentials(protocol="snmp", limit=50)
print(creds["items"])
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "cred_snmp_dc1",
      "name": "DC1-Core-SNMPv3",
      "protocol": "snmp",
      "account_role": "unbound",
      "created_at": "2026-10-01T08:00:00Z"
    }
  ],
  "has_more": false,
  "next_cursor": null
}
```
- **失败响应示例（403）**：
```json
{
  "code": "INSUFFICIENT_SCOPE",
  "message": "API client lacks required scope.",
  "request_id": "req_01j8crd01",
  "details": [
    {
      "field": "scopes",
      "code": "MISSING_SCOPE",
      "message": "Missing scope: credentials:read"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../error-codes.md)。

---

## 删除站点（`DELETE /api/v1/sites/{site_id}`）

### 1. 接口描述
- **功能说明**：删除授权范围内的空站点；若站点下仍存在机柜或资产，返回 `409 SITE_IN_USE`。
- **鉴权与权限**：需持有 `master_data:delete` Scope。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/v1/sites/{site_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Path | 是 | `string` | 站点 ID 或 `public_id` |

### 4. 输出参数
- **成功状态码**：`200 OK`，返回 `deleted`、`id`、`public_id`。

### 5. 调用示例

```bash
curl -X DELETE "https://198.51.100.10/api/v1/sites/site_dc1" \
  -H "Authorization: Bearer nxk_live_example_token"
```

```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
print(client.delete_site("site_dc1"))
```

### 6. 业务错误码

| HTTP | 错误码 | 说明 |
|---|---|---|
| `404` | `SITE_NOT_FOUND` | 站点不存在或不在授权站点范围内 |
| `409` | `SITE_IN_USE` | 站点下仍有机柜或资产 |

---

## 删除机柜（`DELETE /api/v1/racks/{rack_id}`）

### 1. 接口描述
- **功能说明**：删除授权范围内的空机柜；若机柜下仍有资产，返回 `409 RACK_IN_USE`。
- **鉴权与权限**：需持有 `master_data:delete` Scope。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/v1/racks/{rack_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_id` | Path | 是 | `string` | 机柜 ID 或 `public_id` |

### 4. 输出参数
- **成功状态码**：`200 OK`，返回 `deleted`、`id`、`public_id`。

### 5. 调用示例

```bash
curl -X DELETE "https://198.51.100.10/api/v1/racks/rack_a01" \
  -H "Authorization: Bearer nxk_live_example_token"
```

```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
print(client.delete_rack("rack_a01"))
```

### 6. 业务错误码

| HTTP | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_NOT_FOUND` | 机柜不存在或不在授权站点范围内 |
| `409` | `RACK_IN_USE` | 机柜下仍有资产 |

---

## 删除标签（`DELETE /api/v1/tags/{tag_id}`）

### 1. 接口描述
- **功能说明**：按标签 ID 或标签编码删除标签定义及其关联记录。
- **鉴权与权限**：需持有 `master_data:delete` Scope。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/v1/tags/{tag_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tag_id` | Path | 是 | `string` | 标签 ID 或标签编码 `code` |

### 4. 输出参数
- **成功状态码**：`200 OK`，返回 `deleted`、`id`、`code`。

### 5. 调用示例

```bash
curl -X DELETE "https://198.51.100.10/api/v1/tags/zabbix-synced" \
  -H "Authorization: Bearer nxk_live_example_token"
```

```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
print(client.delete_tag("zabbix-synced"))
```

### 6. 业务错误码

| HTTP | 错误码 | 说明 |
|---|---|---|
| `404` | `TAG_NOT_FOUND` | 标签不存在 |
