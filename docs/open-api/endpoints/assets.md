# 物理资产读写接口

本文件覆盖单个物理资产的查询、创建、幂等 Upsert 与 RFC 7396 部分更新接口（共 5 个接口）。公共鉴权、站点隔离、可写字段白名单、幂等性与 ETag 规则见 [authentication.md](../authentication.md)。

> **关键写入契约（单资产创建 / Upsert / Patch 通用）**：
> - **标签按来源隔离合并**：写入 `tags` / `tag_names` 时，服务端仅维护归属于当前客户端 `source_code` 的标签绑定，**不会**清除管理员手工打的标签或其他外部来源系统的标签；系统标签禁止通过 Open API 绑定。
> - **联动设备与监控目标同步**：当已纳管资产的 `hostname`、`management_ip`、`status`、`lifecycle_status`、`vendor`、`platform`、`connection_method`、`management_port`、`snmp_port` 或凭据绑定字段发生变更时，服务端自动同步关联设备记录并触发监控目标刷新。
> - **跨站点防探测**：当资产存在但位于客户端授权站点范围之外时，读取或修改统一按 `404 ASSET_NOT_FOUND` 或 `403 SITE_ACCESS_DENIED` 阻断，不泄露跨站点资产信息。

---

## 查询资产列表（`GET /api/v1/assets`）

### 1. 接口描述
- **功能说明**：游标分页查询授权范围内的物理资产列表，支持按 `updated_after` 增量拉取及按 `site_id`、`asset_type`、`external_id` 过滤。
- **鉴权与权限**：需持有 `assets:read` Scope；仅返回客户端授权站点范围内的资产，显式传未授权 `site_id` 返回 `403 SITE_ACCESS_DENIED`。
- **限额与约束**：`limit` 范围 `1..200`，默认 `50`。列表项为 [`AssetSummary`](../data-types.md#assetsummary)（不含 `tags`、`snmp_port`、`snmp_credential_id`，需要这些扩展字段请查单资产详情）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/assets`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 每页条数，默认 `50`，范围 `1..200` |
| `cursor` | Query | 否 | `string` | 上一页返回的 `next_cursor` |
| `external_id` | Query | 否 | `string` | 按外部系统主键筛选（最大 256 字符） |
| `updated_after` | Query | 否 | `string` | 增量拉取时间下界，ISO-8601 UTC（最大 64 字符） |
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤（最大 128 字符，须在授权范围内） |
| `asset_type` | Query | 否 | `string` | 按资产类型过滤（最大 64 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：[`CursorPage<AssetSummary>`](../data-types.md#assetsummary)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/v1/assets?site_id=site_dc1&asset_type=network_device&limit=50" \
  -H "Authorization: Bearer nxk_live_example_token"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
page = client.list_assets(site_id="site_dc1", asset_type="network_device", limit=50)
print(page["items"], page["next_cursor"])
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "ast_01j8sw01",
      "public_id": "ast_pub_01j8sw01",
      "version": 3,
      "asset_type": "network_device",
      "asset_tag": "NET-SH-0001",
      "serial_number": "2102351GTR000001",
      "vendor": "h3c",
      "model": "S6850-56HF",
      "hostname": "sh-dc1-core-sw01",
      "management_ip": "198.51.100.11",
      "business_ip": "",
      "site_id": "site_dc1",
      "site_name": "上海一区机房",
      "rack_id": "rack_a01",
      "rack": "A-01",
      "rack_position": "U40",
      "u_height": 1,
      "device_role": "core_switch",
      "platform": "h3c_comware",
      "status": "active",
      "lifecycle_status": "production",
      "department": "基础架构部",
      "notes": "",
      "external_id": "cmdb-net-1001",
      "created_at": "2026-10-05T04:00:00Z",
      "updated_at": "2026-12-20T06:30:00Z"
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
  "request_id": "req_01j8lst01",
  "details": []
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../error-codes.md)。

---

## 查询单个资产详情（`GET /api/v1/assets/{asset_id}`）

### 1. 接口描述
- **功能说明**：按资产 ID（支持内部 `id` 或 `public_id`）获取完整资产详情，含 `tags`、`snmp_port`、`snmp_credential_id` 等扩展字段，并在响应头返回强 `ETag`。
- **鉴权与权限**：需持有 `assets:read` Scope；资产位于未授权站点范围外时按 `404 ASSET_NOT_FOUND` 返回（防信息探测）。
- **限额与约束**：返回的强 `ETag` 可直接用于后续 `PATCH /api/v1/assets/{asset_id}` 的 `If-Match` 乐观锁。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/assets/{asset_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID 或 `public_id` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`ETag`（强 ETag，如 `"v3-9f86d081884c7d659a2feaa0"`）及公共响应头。
- **响应体**：[`AssetDetail`](../data-types.md#assetdetail)

### 5. 调用示例
- **请求示例**：
```bash
curl -i -sS "https://<nexora-host>/api/v1/assets/ast_pub_01j8sw01" \
  -H "Authorization: Bearer nxk_live_example_token"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
asset, etag = client.get_asset_with_etag("ast_pub_01j8sw01")
print(asset["public_id"], etag)
```
- **成功响应示例**：
```json
{
  "id": "ast_01j8sw01",
  "public_id": "ast_pub_01j8sw01",
  "version": 3,
  "asset_type": "network_device",
  "asset_tag": "NET-SH-0001",
  "serial_number": "2102351GTR000001",
  "vendor": "h3c",
  "model": "S6850-56HF",
  "hostname": "sh-dc1-core-sw01",
  "management_ip": "198.51.100.11",
  "business_ip": "",
  "site_id": "site_dc1",
  "site_name": "上海一区机房",
  "rack_id": "rack_a01",
  "rack": "A-01",
  "rack_position": "U40",
  "u_height": 1,
  "device_role": "core_switch",
  "platform": "h3c_comware",
  "status": "active",
  "lifecycle_status": "production",
  "department": "基础架构部",
  "notes": "",
  "external_id": "cmdb-net-1001",
  "created_at": "2026-10-05T04:00:00Z",
  "updated_at": "2026-12-20T06:30:00Z",
  "vlan": "100",
  "uplink_switch": "",
  "uplink_port": "",
  "purchase_date": "2025-06-01",
  "warranty_expiry": "2028-06-01",
  "connection_method": "ssh",
  "management_port": 22,
  "snmp_port": 161,
  "device_category": "switch",
  "function": "core",
  "zone": "prod-net",
  "power_watts": 320,
  "is_managed": true,
  "credential_id": "cred_ssh_dc1",
  "admin_credential_id": "",
  "snmp_credential_id": "cred_snmp_dc1",
  "tags": ["prod", "core-network"]
}
```
- **失败响应示例（404）**：
```json
{
  "code": "ASSET_NOT_FOUND",
  "message": "Asset not found or outside authorized scope.",
  "request_id": "req_01j8get01",
  "details": []
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `ASSET_NOT_FOUND` | 资产不存在或不在客户端授权站点范围内 |

---

## 创建单个资产（`POST /api/v1/assets`）

### 1. 接口描述
- **功能说明**：创建一条新的物理资产记录，可选同时绑定 `external_id` 映射；若 `external_id` 已存在则返回冲突（请改用 `POST /api/v1/assets/upsert`）。
- **鉴权与权限**：
  - 需持有 `assets:write` Scope；
  - 绑定凭据字段需额外持有 `credentials:bind`；
  - 设置 `auto_create_tags=true` 时需额外持有 `tags:create`；
  - 所有写入字段须在客户端 `writable_fields` 白名单内；受 `allowed_site_ids` 及许可证模块约束。
- **限额与约束**：必须携带 `Idempotency-Key`；创建时至少提供 `hostname`、`management_ip`、`asset_tag` 之一。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/v1/assets`
- **请求头**：
  - `Idempotency-Key`（必选）：1–128 位可见无空白 ASCII 字符。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `Idempotency-Key` | Header | 是 | `string` | 幂等键（有效期 7 天） |
| Request Body | Body | 是 | [`AssetCreateRequest`](../data-types.md#assetcreaterequest) | 资产创建载荷（`extra="forbid"`） |

### 4. 输出参数
- **成功状态码**：`201 Created`（幂等重放时返回原状态码并附带 `X-Idempotency-Replayed: true`）
- **响应头**：`Location: /api/v1/assets/{public_id}`、`ETag`（强 ETag）及公共响应头。
- **响应体**：[`AssetWriteResponse`](../data-types.md#assetwriteresponse)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/v1/assets" \
  -H "Authorization: Bearer nxk_live_example_token" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: create-sw02-20261229-01" \
  -d '{
    "external_id": "cmdb-net-1002",
    "asset_type": "network_device",
    "hostname": "sh-dc1-acc-sw02",
    "management_ip": "198.51.100.12",
    "vendor": "h3c",
    "model": "S5560X-54C-EI",
    "site_id": "site_dc1",
    "status": "active",
    "lifecycle_status": "production"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
res = client.create_asset(
    {
        "external_id": "cmdb-net-1002",
        "asset_type": "network_device",
        "hostname": "sh-dc1-acc-sw02",
        "management_ip": "198.51.100.12",
        "vendor": "h3c",
        "model": "S5560X-54C-EI",
        "site_id": "site_dc1",
        "status": "active",
        "lifecycle_status": "production",
    },
    idempotency_key="create-sw02-20261229-01",
)
print(res["action"], res["asset"]["public_id"])
```
- **成功响应示例（201）**：
```json
{
  "action": "create",
  "asset": {
    "id": "ast_01j8sw02",
    "public_id": "ast_pub_01j8sw02",
    "version": 1,
    "asset_type": "network_device",
    "hostname": "sh-dc1-acc-sw02",
    "management_ip": "198.51.100.12",
    "site_id": "site_dc1",
    "site_name": "上海一区机房",
    "status": "active",
    "lifecycle_status": "production",
    "external_id": "cmdb-net-1002",
    "tags": []
  },
  "changes": {}
}
```
- **失败响应示例（409）**：
```json
{
  "code": "ASSET_IDENTITY_CONFLICT",
  "message": "An asset with this external_id already exists; use POST /assets/upsert to update.",
  "request_id": "req_01j8crt01",
  "details": []
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `CREDENTIAL_NOT_ALLOWED` | 缺少 `credentials:bind` 或凭据不存在/不可绑定 |
| `409` | `ASSET_IDENTITY_CONFLICT` | `external_id` 或标识字段（IP/主机名/资产标签/SN）与存量资产冲突 |
| `409` | `RACK_POSITION_OCCUPIED` | 机柜目标 U 位已被其他资产占用 |
| `422` | `SITE_NOT_FOUND` / `SITE_AMBIGUOUS` | 站点不存在或同名冲突 |
| `422` | `RACK_NOT_FOUND` / `RACK_AMBIGUOUS` / `RACK_SITE_MISMATCH` | 机柜不存在、同名冲突或不属目标站点 |
| `422` | `RACK_POSITION_OUT_OF_RANGE` | 机柜 U 位区间超出 `total_u` |
| `422` | `TAG_NOT_FOUND` | 标签不存在且未启用 `auto_create_tags=true` |


---

## 按外部 ID 写入或更新单个资产（`POST /api/v1/assets/upsert`）

### 1. 接口描述
- **功能说明**：以调用方 `external_id`（在当前客户端 `source_code` 命名空间内）为锚点执行创建或更新；当 `on_conflict="skip"` 且映射已存在时跳过修改。
- **鉴权与权限**：同 `POST /api/v1/assets`；更新存量资产时，默认受保护字段（`asset_type`、`asset_tag`、`vendor`、`model`、`hostname`、`management_ip`、`u_height`）必须显式在 `writable_fields` 中放行。
- **限额与约束**：必须携带 `Idempotency-Key` 与非空 `external_id`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/v1/assets/upsert`
- **请求头**：
  - `Idempotency-Key`（必选）：1–128 位可见无空白 ASCII 字符。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `Idempotency-Key` | Header | 是 | `string` | 幂等键（有效期 7 天） |
| Request Body | Body | 是 | [`AssetUpsertRequest`](../data-types.md#assetupsertrequest) | Upsert 载荷（`external_id` 必选，`extra="forbid"`） |

### 4. 输出参数
- **成功状态码**：新建返回 `201 Created`（带 `Location` 头）；更新/无变更/跳过返回 `200 OK`。
- **响应头**：`ETag`（强 ETag）；创建时附带 `Location: /api/v1/assets/{public_id}`；幂等重放时附带 `X-Idempotency-Replayed: true`。
- **响应体**：[`AssetWriteResponse`](../data-types.md#assetwriteresponse)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/v1/assets/upsert" \
  -H "Authorization: Bearer nxk_live_example_token" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: upsert-sw02-20261229-02" \
  -d '{
    "external_id": "cmdb-net-1002",
    "on_conflict": "update",
    "department": "核心网络组",
    "notes": "已迁入二期核心区"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
res = client.upsert_asset(
    {
        "external_id": "cmdb-net-1002",
        "on_conflict": "update",
        "department": "核心网络组",
        "notes": "已迁入二期核心区",
    },
    idempotency_key="upsert-sw02-20261229-02",
)
print(res["action"], res["asset"]["version"])
```
- **成功响应示例（200）**：
```json
{
  "action": "update",
  "asset": {
    "id": "ast_01j8sw02",
    "public_id": "ast_pub_01j8sw02",
    "version": 2,
    "hostname": "sh-dc1-acc-sw02",
    "management_ip": "198.51.100.12",
    "department": "核心网络组",
    "notes": "已迁入二期核心区",
    "external_id": "cmdb-net-1002",
    "tags": []
  },
  "changes": {
    "department": { "old": "", "new": "核心网络组" },
    "notes": { "old": "", "new": "已迁入二期核心区" }
  }
}
```
- **失败响应示例（409）**：
```json
{
  "code": "EXTERNAL_MAPPING_REQUIRED",
  "message": "Existing asset matched by identity field; confirm external mapping before syncing.",
  "request_id": "req_01j8ups01",
  "details": []
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `CREDENTIAL_NOT_ALLOWED` | 缺少 `credentials:bind` 或凭据不存在/不可绑定 |
| `409` | `ASSET_IDENTITY_CONFLICT` | 标识字段与库内其他存量资产冲突 |
| `409` | `EXTERNAL_MAPPING_REQUIRED` | 命中存量资产但尚未建立 `external_id` 映射，禁止自动静默覆盖 |
| `409` | `RACK_POSITION_OCCUPIED` | 机柜目标 U 位重叠 |
| `422` | `SITE_NOT_FOUND` / `SITE_AMBIGUOUS` | 站点不存在或同名冲突 |
| `422` | `RACK_NOT_FOUND` / `RACK_AMBIGUOUS` / `RACK_SITE_MISMATCH` | 机柜不存在、同名冲突或不属目标站点 |
| `422` | `RACK_POSITION_OUT_OF_RANGE` | 机柜 U 位区间超出 `total_u` |
| `422` | `TAG_NOT_FOUND` | 标签不存在且未启用 `auto_create_tags=true` |


---

## 部分更新单个资产（`PATCH /api/v1/assets/{asset_id}`）

### 1. 接口描述
- **功能说明**：遵循 **RFC 7396 JSON Merge Patch** 局部修改指定资产字段，使用强 `ETag` / `If-Match` 实现并发乐观锁保护。
- **鉴权与权限**：需持有 `assets:write` Scope；修改字段受 `writable_fields`、默认受保护字段、站点隔离及许可证模块校验约束；设置 `auto_create_tags=true` 需 `tags:create`。
- **限额与约束**：
  - 必须携带 `If-Match` 请求头且为精确强 ETag（拒绝弱 ETag `W/` 和 `*`）。
  - 仅 [data-types.md](../data-types.md#52-资产字段修改策略单资产写与-patch) 中标注为 **Nullable** 的字段允许传 `null` 清空，非可空字段传 `null` 返回 `422 VALIDATION_ERROR`。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/v1/assets/{asset_id}`
- **请求头**：
  - `If-Match`（必选）：最近一次读取/写入返回的精确强 `ETag`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID 或 `public_id` |
| `If-Match` | Header | 是 | `string` | 精确强 `ETag`（例如 `"v3-9f86d081884c7d659a2feaa0"`） |
| `auto_create_tags` | Query | 否 | `boolean` | 是否自动创建不存在的标签，默认 `false` |
| Request Body | Body | 是 | `object` | RFC 7396 JSON Merge Patch 对象（允许字段同 [`AssetWritePayloadBase`](../data-types.md#assetwritepayloadbase)） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：新的强 `ETag` 及公共响应头。
- **响应体**：[`AssetWriteResponse`](../data-types.md#assetwriteresponse)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/v1/assets/ast_pub_01j8sw01?auto_create_tags=false" \
  -H "Authorization: Bearer nxk_live_example_token" \
  -H "Content-Type: application/json" \
  -H 'If-Match: "v3-9f86d081884c7d659a2feaa0"' \
  -d '{
    "lifecycle_status": "maintenance",
    "notes": null
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
res = client.patch_asset(
    "ast_pub_01j8sw01",
    {"lifecycle_status": "maintenance", "notes": None},
    if_match='"v3-9f86d081884c7d659a2feaa0"',
    auto_create_tags=False,
)
print(res["action"], res["asset"]["version"])
```
- **成功响应示例（200）**：
```json
{
  "action": "update",
  "asset": {
    "id": "ast_01j8sw01",
    "public_id": "ast_pub_01j8sw01",
    "version": 4,
    "hostname": "sh-dc1-core-sw01",
    "management_ip": "198.51.100.11",
    "lifecycle_status": "maintenance",
    "notes": "",
    "tags": ["prod", "core-network"]
  },
  "changes": {
    "lifecycle_status": { "old": "production", "new": "maintenance" }
  }
}
```
- **失败响应示例（412）**：
```json
{
  "code": "VERSION_CONFLICT",
  "message": "If-Match ETag does not match current asset version.",
  "request_id": "req_01j8pat01",
  "details": []
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `CREDENTIAL_NOT_ALLOWED` | 缺少 `credentials:bind` 或凭据不存在/不可绑定 |
| `404` | `ASSET_NOT_FOUND` | 资产不存在或不在客户端授权站点范围内 |
| `409` | `ASSET_IDENTITY_CONFLICT` | 修改后的标识字段与其他资产冲突 |
| `409` | `RACK_POSITION_OCCUPIED` | 目标机柜 U 位已被占用 |
| `412` | `VERSION_CONFLICT` | 缺少 `If-Match`、传入弱/通配 ETag、或资产已被并发修改 |
| `422` | `SITE_NOT_FOUND` / `SITE_AMBIGUOUS` | 站点不存在或同名冲突 |
| `422` | `RACK_NOT_FOUND` / `RACK_AMBIGUOUS` / `RACK_SITE_MISMATCH` | 机柜不存在、同名冲突或不属目标站点 |
| `422` | `RACK_POSITION_OUT_OF_RANGE` | 机柜 U 位区间超出 `total_u` |
| `422` | `TAG_NOT_FOUND` | 标签不存在且未启用 `auto_create_tags=true` |

---

## 删除资产（`DELETE /api/v1/assets/{asset_id}`）

### 1. 接口描述
- **功能说明**：删除授权站点范围内的物理资产。默认软下线（`status=decommissioned`、`lifecycle_status=retired`），显式传 `hard=true` 时物理删除记录。
- **鉴权与权限**：需持有 `assets:delete` Scope。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/v1/assets/{asset_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产内部 ID 或 `public_id` |
| `hard` | Query | 否 | `boolean` | 是否物理删除，默认 `false`（软下线） |

### 4. 输出参数
- **成功状态码**：`200 OK`，返回 `deleted`、`mode`（`"soft"` / `"hard"`）、`id`、`public_id`。

### 5. 调用示例

```bash
curl -X DELETE "https://198.51.100.10/api/v1/assets/ast_pub_01j8sw01?hard=false" \
  -H "Authorization: Bearer nxk_live_example_token"
```

```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
result = client.delete_asset("ast_pub_01j8sw01", hard=False)
print(result)
```

### 6. 业务错误码

| HTTP | 错误码 | 说明 |
|---|---|---|
| `403` | `INSUFFICIENT_SCOPE` | 缺少 `assets:delete` Scope |
| `404` | `ASSET_NOT_FOUND` | 资产不存在或不在授权站点范围内 |
