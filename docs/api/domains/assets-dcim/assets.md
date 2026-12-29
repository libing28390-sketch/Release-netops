# 物理资产管理接口（Assets）

本文件覆盖 `backend/api/assets.py` 挂载的全部 **30 个**物理资产与访问入口管理接口（挂载前缀 `/api`）。公共认证、会话、RBAC 角色继承、站点/租户范围隔离与通用错误响应格式参见 [authentication.md](../../authentication.md) 与 [error-codes.md](../../error-codes.md)。

> **通用业务约定**：
> - **单事实源联动**：当 `asset_type` 为 `network_device` 或 `server` 时，创建、更新、删除资产会自动创建、同步或级联清理关联的 `devices` 记录；启用 `dcim` 模块时同步维护机柜上架关系；启用 `monitoring` 模块时触发采集目标刷新。
> - **敏感凭据脱敏**：所有查询接口均经过 `_sanitize_asset_item` / `_sanitize_web_profile` 投影，**绝不返回**明文密码或 SNMP Community，仅返回 `password_set`、`normal_password_set`、`admin_password_set`、`enable_password_set`、`snmp_community_set` 等布尔标志。
> - **许可证模块门控**：部分能力受许可证模块约束——`monitoring`（连通性探测、SNMP 同步、堆叠 SNMP 核对、在线状态/告警严重度统计）、`pam`（SSH/Web/远程桌面访问入口、批量口令上收、投产自动改密）、`dcim`（机柜位置字段同步）；当未启用任何设备接入模块时进入纯资产台账模式（Ledger-Only），提交凭据/监控/接管类字段将返回 `403 LICENSE_MODULE_DISABLED`。
> - **外部开放平台**：面向外部系统的机器密钥资产接口（`/api/v1/assets*`）参见 [docs/open-api/endpoints/assets.md](../../../open-api/endpoints/assets.md)。

---

## 获取资产统计摘要（`GET /api/assets/summary`）

### 1. 接口描述
- **功能说明**：按当前用户授权范围汇总物理资产总数、资产类型分布、在线状态、健康严重度、平台分布、90 天内临期维保数量，以及按状态、厂商、站点、部门的分组计数。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；数据自动按租户/站点/设备组范围过滤。
- **限额与约束**：未启用 `monitoring` 许可证模块时，`by_online_status` 统一归类为 `unmonitored`，`by_severity` 仅统计 `unknown`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/assets/summary`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `total` | `integer` | 授权范围内资产总数 |
| `by_type` | `object` | 按资产类型计数（`server`、`network_device`，存在哑终端时包含 `dumb_device`） |
| `by_online_status` | `object` | 网络设备与服务器按在线状态计数（`online` / `offline` / `pending` / `unmonitored`） |
| `by_severity` | `object` | 按严重度计数（`critical`、`major`、`warning`、`healthy`、`unknown`） |
| `by_platform` | `object` | 按设备平台计数（空平台归一化为 `unknown`） |
| `warranty_expiring_soon` | `integer` | 未来 90 天内维保到期的资产数 |
| `by_status` | `object` | 按资产状态（`status`）分组计数 |
| `by_vendor` | `object` | 按厂商（非空）降序计数 |
| `by_site` | `object` | 按站点名称降序计数（未分配站点归为 `unassigned`） |
| `by_department` | `object` | 按部门（非空）降序计数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/assets/summary" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/assets/summary")
print(result)
```
- **成功响应示例（200）**：
```json
{
  "total": 42,
  "by_type": { "server": 18, "network_device": 24 },
  "by_online_status": { "online": 39, "offline": 2, "pending": 1 },
  "by_severity": { "critical": 2, "major": 1, "warning": 3, "healthy": 36 },
  "by_platform": { "h3c_comware": 14, "huawei_vrp": 10, "linux": 18 },
  "warranty_expiring_soon": 3,
  "by_status": { "active": 40, "maintenance": 2 },
  "by_vendor": { "H3C": 14, "Dell": 18, "Huawei": 10 },
  "by_site": { "上海一区机房": 42 },
  "by_department": { "基础架构部": 42 }
}
```
- **失败响应示例（401）**：
```json
{
  "detail": "Not authenticated"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询物理资产列表（`GET /api/assets`）

### 1. 接口描述
- **功能说明**：分页检索物理资产列表，支持按类型、厂商、站点、部门、分类、生命周期、在线/业务状态、严重度、角色、标签以及多字段关键字（含机箱与活跃堆叠成员序列号）搜索，可选返回分面统计（`include_facets=true`）。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；结果严格受用户站点/租户/设备组访问范围过滤。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..1000`（默认 `50`）；`tag_ids` 逗号分隔最多截取前 100 个。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/assets`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_type` | Query | 否 | `string` | 资产类型过滤（`all` / `network_device` / `server` / `dumb_device`），默认 `all` |
| `vendor` | Query | 否 | `string` | 按厂商精确筛选 |
| `site_id` | Query | 否 | `string` | 按站点 ID 筛选 |
| `department` | Query | 否 | `string` | 按部门筛选 |
| `device_category` | Query | 否 | `string` | 按设备分类筛选 |
| `lifecycle_status` | Query | 否 | `string` | 按生命周期状态筛选（`staging` / `production` / `maintenance` / `decommissioned` / `planned` / `all`） |
| `status` | Query | 否 | `string` | 按状态筛选；传入 `online` / `offline` / `pending` / `unmonitored` 时按在线状态过滤，否则按资产 `status` 过滤，默认 `all` |
| `severity` | Query | 否 | `string` | 按严重度筛选，可选值：`all`、`critical`、`major`、`warning`、`healthy`、`unknown`，默认 `all` |
| `device_role` | Query | 否 | `string` | 按设备角色筛选 |
| `tag_ids` | Query | 否 | `string` | 逗号分隔的标签 ID 列表（最多 100 个） |
| `tag_match_all` | Query | 否 | `boolean` | 多标签是否全部命中（`true` 为 AND，`false` 为 OR），默认 `true` |
| `q` | Query | 否 | `string` | 关键字模糊匹配（资产编号、序列号、主机名、厂商、型号、管理/业务 IP、MAC、位置、机柜、站点名/码、机箱与堆叠成员 SN） |
| `page` | Query | 否 | `integer` | 页码（`>= 1`），默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数（`1..1000`），默认 `50` |
| `include_facets` | Query | 否 | `boolean` | 是否在响应中附带 `status_counts` 与 `vendors` 分面统计，默认 `false` |
| `sort_key` | Query | 否 | `string` | 排序字段，可选：`hostname`、`vendor`、`site_name`、`status`（默认按 `created_at DESC`） |
| `sort_direction` | Query | 否 | `string` | 排序方向：`asc` 或 `desc`，默认 `asc` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 脱敏后的资产条目列表，每条包含基础档案、`device_id`、`online_status`、`placement`（仅启用 `dcim` 时）、`chassis_members`、堆叠计数、`tags`、`web_profiles` |
| `total` | `integer` | 命中总记录数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数（最小为 `1`） |
| `status_counts` | `object` | 仅 `include_facets=true` 时返回，各状态计数 |
| `vendors` | `string[]` | 仅 `include_facets=true` 时返回，命中范围内的厂商列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/assets?asset_type=network_device&page=1&page_size=20&include_facets=true" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/assets",
    params={
        "asset_type": "network_device",
        "page": "1",
        "page_size": "20",
        "include_facets": "true",
    },
)
print(result)
```
- **成功响应示例（200）**：
```json
{
  "status_counts": { "active": 22, "maintenance": 2 },
  "vendors": ["H3C", "Huawei"],
  "items": [
    {
      "id": "asset-1a2b3c4d5e6f",
      "asset_type": "network_device",
      "asset_tag": "NET-DC01-001",
      "hostname": "sh-dc1-core-sw01",
      "management_ip": "198.51.100.11",
      "vendor": "H3C",
      "model": "S6850-56HF",
      "platform": "h3c_comware",
      "site_id": "site-sh-dc1",
      "site_name": "上海一区机房",
      "status": "active",
      "lifecycle_status": "production",
      "online_status": "online",
      "device_id": "dev-01",
      "placement": null,
      "chassis_members": [],
      "tags": [],
      "web_profiles": []
    }
  ],
  "total": 24,
  "page": 1,
  "page_size": 20,
  "total_pages": 2
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "Invalid severity"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `422` | `Invalid severity` | `severity` 不在允许集合（`all`、`critical`、`major`、`warning`、`healthy`、`unknown`）内 |

---

## 获取资产分组树（`GET /api/assets/tree`）

### 1. 接口描述
- **功能说明**：按站点、资产类型、设备分类、设备角色及在线状态聚合资产数量，用于资产左侧导航树渲染。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；结果按用户访问范围过滤。
- **限额与约束**：未启用 `monitoring` 模块时，`online_status` 固定返回 `unmonitored`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/assets/tree`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 分组统计列表，每项含 `asset_type`、`device_category`、`site_id`、`site_name`、`online_status`、`asset_count`（`integer`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/assets/tree" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/assets/tree")
print(result)
```
- **成功响应示例（200）**：
```json
{
  "items": [
    {
      "asset_type": "network_device",
      "device_category": "switch",
      "site_id": "site-sh-dc1",
      "site_name": "上海一区机房",
      "online_status": "online",
      "asset_count": 14
    }
  ]
}
```
- **失败响应示例（401）**：
```json
{
  "detail": "Not authenticated"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 下载资产批量导入模板（`GET /api/assets/import-template`）

### 1. 接口描述
- **功能说明**：动态生成并返回 6 工作表 Excel 资产导入模板（`网络设备`、`服务器`、`管理入口`、`远程桌面`、`Telemetry采集`、`填写说明`），内嵌当前系统的站点、机柜、访问凭据及完整 SNMPv2/v3 Profile 下拉选项。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色。
- **限额与约束**：响应为二进制 `.xlsx` 流，附带 `Cache-Control: no-store`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/assets/import-template`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：
  - `Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`
  - `Content-Disposition: attachment; filename="asset_import_template.xlsx"`
  - `Cache-Control: no-store`
- **响应体**：Excel（`.xlsx`）二进制文件内容。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -o asset_import_template.xlsx \
  "https://<nexora-host>/api/assets/import-template" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.request("GET", "/api/assets/import-template")
with open("asset_import_template.xlsx", "wb") as fp:
    fp.write(resp.raw_body)
```
- **成功响应示例（200）**：返回 `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` 二进制文件流。
- **失败响应示例（500）**：
```json
{
  "detail": "资产导入模板暂时不可用。"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `500` | `INTERNAL_ERROR` | 模板生成失败（例如依赖组件或序列化异常） |

---

## 查询资产导入后台任务进度（`GET /api/assets/import-jobs/{batch_id}`）

### 1. 接口描述
- **功能说明**：查询 `POST /api/assets` 或 `POST /api/assets/import` 触发的异步后置丰富化任务（LibreNMS 纳管、主机名同步、SNMP 身份与 SN 识别）执行进度与结果摘要。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；若用户受租户/站点/设备组范围限制，仅可查看同租户且由本人发起的导入作业，否则按 `404` 拒绝防探测。
- **限额与约束**：`batch_id` 来自创建或批量导入响应中的 `batch_id` 字段。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/assets/import-jobs/{batch_id}`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `batch_id` | Path | 是 | `string` | 导入任务批次 ID（如 `asset-import-a1b2c3d4e5f6`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `batch_id` | `string` | 任务批次 ID |
| `status` | `string` | 任务状态（如 `pending`、`running`、`completed`、`failed`） |
| `total` | `integer` | 需处理的设备总数 |
| `processed` | `integer` | 已完成阶段处理的设备数 |
| `succeeded` | `integer` | 全部阶段均成功的设备数 |
| `failed` | `integer` | 存在阶段失败的设备数 |
| `summary` | `object` | 后置丰富化各阶段汇总结果 |
| `error` | `string \| null` | 任务级异常信息（无错误时为 `null`） |
| `created_at` | `string \| null` | 创建时间（ISO-8601 UTC） |
| `updated_at` | `string \| null` | 最后更新时间（ISO-8601 UTC） |
| `finished_at` | `string \| null` | 完成时间（ISO-8601 UTC，未完成为 `null`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/assets/import-jobs/asset-import-a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/assets/import-jobs/asset-import-a1b2c3d4e5f6")
print(result)
```
- **成功响应示例（200）**：
```json
{
  "batch_id": "asset-import-a1b2c3d4e5f6",
  "status": "completed",
  "total": 5,
  "processed": 5,
  "succeeded": 5,
  "failed": 0,
  "summary": { "created": 5 },
  "error": null,
  "created_at": "2026-12-29T06:00:00Z",
  "updated_at": "2026-12-29T06:00:18Z",
  "finished_at": "2026-12-29T06:00:18Z"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Import job not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `Import job not found` | 任务不存在或不在当前用户可见范围内 |

---

## 获取单个资产详情（`GET /api/assets/{asset_id}`）

### 1. 接口描述
- **功能说明**：按资产 ID 获取脱敏后的完整物理资产档案，包含关联设备状态、机柜上架位置（启用 `dcim` 时）、机箱成员序列号、活跃堆叠成员列表及 Web 访问入口列表。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；校验资产所属站点/租户范围的 `view` 权限。
- **限额与约束**：仅返回脱敏投影，不包含任何明文密码或 SNMP Community。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/assets/{asset_id}`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：脱敏资产详情对象（包含 `id`、`asset_type`、`asset_tag`、`serial_number`、`vendor`、`model`、`hostname`、`management_ip`、`business_ip`、`mac_address`、`site_id`、`site_name`、`device_id`、`online_status`、`lifecycle_status`、`onboarding_status`、`snmp_collection_enabled`、`snmp_optical_power_mode`、`placement`（`object | null`）、`chassis_members`（`object[]`）、`stack_members`（`object[]`）、`web_profiles`（`object[]`）及各凭据 `*_set` 布尔标识）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/assets/asset-1a2b3c4d5e6f" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/assets/asset-1a2b3c4d5e6f")
print(result)
```
- **成功响应示例（200）**：
```json
{
  "id": "asset-1a2b3c4d5e6f",
  "asset_type": "network_device",
  "asset_tag": "NET-DC01-001",
  "serial_number": "2102351GTR000001",
  "vendor": "H3C",
  "model": "S6850-56HF",
  "hostname": "sh-dc1-core-sw01",
  "management_ip": "198.51.100.11",
  "site_id": "site-sh-dc1",
  "site_name": "上海一区机房",
  "device_id": "dev-01",
  "status": "active",
  "lifecycle_status": "production",
  "online_status": "online",
  "snmp_collection_enabled": true,
  "snmp_optical_power_mode": "on",
  "password_set": true,
  "snmp_community_set": true,
  "placement": null,
  "chassis_members": [],
  "stack_members": [],
  "web_profiles": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Asset not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `Asset not found` | 指定 `asset_id` 不存在 |

---

## 查询资产 Web 访问入口列表（`GET /api/assets/{asset_id}/web-profiles`）

### 1. 接口描述
- **功能说明**：获取指定物理资产配置的 HTTP/HTTPS Web 管理入口列表（密码字段已脱敏为 `normal_password_set` / `admin_password_set`）。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；校验资产 `view` 范围权限。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/assets/{asset_id}/web-profiles`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 脱敏 Web 访问入口列表（含 `id`、`profile_name`、`scheme`、`target_host`、`port`、`path`、`enabled`、`credential_mode`、`normal_username`、`normal_password_set`、`admin_username`、`admin_password_set`、`credential_id`、`admin_credential_id`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/assets/asset-1a2b3c4d5e6f/web-profiles" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/assets/asset-1a2b3c4d5e6f/web-profiles")
print(result)
```
- **成功响应示例（200）**：
```json
{
  "items": [
    {
      "id": "web-prof-01",
      "profile_name": "HTTPS Console",
      "scheme": "https",
      "target_host": "198.51.100.11",
      "port": 443,
      "path": "/login",
      "enabled": true,
      "credential_mode": "inherit_asset",
      "normal_password_set": false,
      "admin_password_set": false
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Asset not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `Asset not found` | 资产不存在 |

---

## 新增资产 Web 访问入口（`POST /api/assets/{asset_id}/web-profiles`）

### 1. 接口描述
- **功能说明**：为指定物理资产新增一条 HTTP/HTTPS Web 管理访问入口配置。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色，且许可证已启用 `pam`（允许 `web` 协议）；校验资产 `update` 范围权限。
- **限额与约束**：`port` 范围 `1..65535`；`path` 必须为相对路径（最长 512 字符，禁止绝对 URL 或控制字符）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/assets/{asset_id}/web-profiles`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID |
| `profile_name` | Body | 否 | `string` | 入口名称（最长 100 字符），默认 `"Web management"` |
| `scheme` | Body | 否 | `string` | 协议：`http` 或 `https`，默认 `"https"` |
| `target_host` | Body | 否 | `string` | 目标主机/IP（留空默认继承资产管理 IP） |
| `port` | Body | 否 | `integer` | 端口（`1..65535`），默认 `443` |
| `path` | Body | 否 | `string` | 登录相对路径（最长 512 字符），默认 `"/"` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |
| `credential_mode` | Body | 否 | `string` | 凭据模式：`inherit_asset` 或 `independent`，默认 `"inherit_asset"` |
| `normal_username` | Body | 否 | `string` | 独立模式普通用户名（最长 255 字符） |
| `normal_password` | Body | 否 | `string \| null` | 独立模式普通密码（仅写入，响应脱敏） |
| `admin_username` | Body | 否 | `string` | 独立模式特权用户名（最长 255 字符） |
| `admin_password` | Body | 否 | `string \| null` | 独立模式特权密码（仅写入，响应脱敏） |
| `credential_id` | Body | 否 | `string` | 绑定的普通凭据 ID |
| `admin_credential_id` | Body | 否 | `string` | 绑定的特权凭据 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：新建且脱敏后的 Web 访问入口对象（密码置空并附 `normal_password_set` / `admin_password_set`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/assets/asset-1a2b3c4d5e6f/web-profiles" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "profile_name": "Web UI",
    "scheme": "https",
    "port": 443,
    "path": "/login",
    "credential_mode": "inherit_asset"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/assets/asset-1a2b3c4d5e6f/web-profiles",
    json_body={
        "profile_name": "Web UI",
        "scheme": "https",
        "port": 443,
        "path": "/login",
        "credential_mode": "inherit_asset",
    },
)
print(result)
```
- **成功响应示例（200）**：
```json
{
  "id": "web-prof-02",
  "profile_name": "Web UI",
  "scheme": "https",
  "target_host": "",
  "port": 443,
  "path": "/login",
  "enabled": true,
  "credential_mode": "inherit_asset",
  "normal_password": "",
  "normal_password_set": false,
  "admin_password": "",
  "admin_password_set": false
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "LICENSE_MODULE_DISABLED",
    "module": "pam",
    "error_type": "module_disabled",
    "message": "当前许可证未启用 pam 模块，不支持配置 Web 访问凭据。"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | 许可证未启用 `pam` 模块 |
| `404` | `Asset not found` | 资产不存在 |
| `422` | `VALIDATION_ERROR` | 入口参数、目标主机或相对路径校验失败 |

---

## 更新资产 Web 访问入口（`PUT /api/assets/{asset_id}/web-profiles/{profile_id}`）

### 1. 接口描述
- **功能说明**：全量更新指定资产下的单个 Web 访问入口配置。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色，且许可证已启用 `pam` 模块；校验资产 `update` 范围权限。
- **限额与约束**：请求体字段同 `POST /api/assets/{asset_id}/web-profiles`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/assets/{asset_id}/web-profiles/{profile_id}`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID |
| `profile_id` | Path | 是 | `string` | Web 访问入口 ID |
| `profile_name` | Body | 否 | `string` | 入口名称（默认 `"Web management"`） |
| `scheme` | Body | 否 | `string` | `http` 或 `https` |
| `target_host` | Body | 否 | `string` | 目标主机/IP |
| `port` | Body | 否 | `integer` | 端口（`1..65535`） |
| `path` | Body | 否 | `string` | 相对登录路径 |
| `enabled` | Body | 否 | `boolean` | 是否启用 |
| `credential_mode` | Body | 否 | `string` | `inherit_asset` 或 `independent` |
| `normal_username` | Body | 否 | `string` | 独立模式普通用户名 |
| `normal_password` | Body | 否 | `string \| null` | 独立模式普通密码（仅写入） |
| `admin_username` | Body | 否 | `string` | 独立模式特权用户名 |
| `admin_password` | Body | 否 | `string \| null` | 独立模式特权密码（仅写入） |
| `credential_id` | Body | 否 | `string` | 普通凭据 ID |
| `admin_credential_id` | Body | 否 | `string` | 特权凭据 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新且脱敏后的 Web 访问入口对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/assets/asset-1a2b3c4d5e6f/web-profiles/web-prof-02" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "profile_name": "Web UI 8443",
    "scheme": "https",
    "port": 8443,
    "path": "/admin",
    "enabled": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/assets/asset-1a2b3c4d5e6f/web-profiles/web-prof-02",
    json_body={
        "profile_name": "Web UI 8443",
        "scheme": "https",
        "port": 8443,
        "path": "/admin",
        "enabled": True,
    },
)
print(result)
```
- **成功响应示例（200）**：
```json
{
  "id": "web-prof-02",
  "profile_name": "Web UI 8443",
  "scheme": "https",
  "port": 8443,
  "path": "/admin",
  "enabled": true,
  "credential_mode": "inherit_asset",
  "normal_password": "",
  "normal_password_set": false,
  "admin_password": "",
  "admin_password_set": false
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Web profile not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | 许可证未启用 `pam` 模块 |
| `404` | `Asset not found` / `Web profile not found` | 资产或指定 Web 入口不存在 |
| `422` | `VALIDATION_ERROR` | 入口参数校验失败 |

---

## 删除资产 Web 访问入口（`DELETE /api/assets/{asset_id}/web-profiles/{profile_id}`）

### 1. 接口描述
- **功能说明**：删除指定物理资产下的单个 Web 访问入口记录。
- **鉴权与权限**：需登录且具备 `Administrator` 角色，且许可证已启用 `pam` 模块；校验资产 `update` 范围权限。
- **限额与约束**：删除后立即生效。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/assets/{asset_id}/web-profiles/{profile_id}`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID |
| `profile_id` | Path | 是 | `string` | Web 访问入口 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定返回 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/assets/asset-1a2b3c4d5e6f/web-profiles/web-prof-02" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/assets/asset-1a2b3c4d5e6f/web-profiles/web-prof-02")
print(result)
```
- **成功响应示例（200）**：
```json
{
  "ok": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Web profile not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | 许可证未启用 `pam` 模块 |
| `404` | `Asset not found` / `Web profile not found` | 资产或指定 Web 入口不存在 |

---

## 查询资产 SSH 访问入口列表（`GET /api/assets/{asset_id}/ssh-profiles`）

### 1. 接口描述
- **功能说明**：按端口与名称升序获取指定物理资产的 SSH 访问入口配置列表。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；校验资产 `view` 范围权限。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/assets/{asset_id}/ssh-profiles`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | SSH 入口列表，每项含 `id`、`asset_id`、`profile_name`、`target_host`、`enabled`（`boolean`）、`port`（`integer`）、`created_at`、`updated_at` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/assets/asset-1a2b3c4d5e6f/ssh-profiles" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/assets/asset-1a2b3c4d5e6f/ssh-profiles")
print(result)
```
- **成功响应示例（200）**：
```json
{
  "items": [
    {
      "id": "ssh-profile-01",
      "asset_id": "asset-1a2b3c4d5e6f",
      "profile_name": "OOB SSH",
      "target_host": "198.51.100.11",
      "enabled": true,
      "port": 2222,
      "created_at": "2026-12-20T06:00:00Z",
      "updated_at": "2026-12-20T06:00:00Z"
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Asset not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `Asset not found` | 资产不存在 |

---

## 新增资产 SSH 访问入口（`POST /api/assets/{asset_id}/ssh-profiles`）

### 1. 接口描述
- **功能说明**：为指定物理资产创建一条 SSH 访问入口配置。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色，且许可证已启用支持 `ssh` 的设备接入模块（`pam`）；校验资产 `update` 范围权限。
- **限额与约束**：请求体严格校验（`extra="forbid"`）；`port` 范围 `1..65535`，`profile_name` 禁止控制字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/assets/{asset_id}/ssh-profiles`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID |
| `profile_name` | Body | 否 | `string` | 入口名称（最长 100 字符，无控制字符），默认 `"SSH"` |
| `target_host` | Body | 否 | `string` | 目标主机或 IP（最长 253 字符，可空表示继承资产管理 IP） |
| `port` | Body | 否 | `integer` | SSH 端口（`1..65535`），默认 `22` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新建的 SSH 访问入口对象（含 `id`、`asset_id`、`profile_name`、`target_host`、`enabled`、`port`、`created_at`、`updated_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/assets/asset-1a2b3c4d5e6f/ssh-profiles" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "profile_name": "Mgmt SSH",
    "target_host": "198.51.100.11",
    "port": 2222,
    "enabled": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/assets/asset-1a2b3c4d5e6f/ssh-profiles",
    json_body={
        "profile_name": "Mgmt SSH",
        "target_host": "198.51.100.11",
        "port": 2222,
        "enabled": True,
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "id": "ssh-profile-9f8e7d6c5b4a",
  "asset_id": "asset-1a2b3c4d5e6f",
  "profile_name": "Mgmt SSH",
  "target_host": "198.51.100.11",
  "enabled": true,
  "port": 2222,
  "created_at": "2026-12-29T06:10:00Z",
  "updated_at": "2026-12-29T06:10:00Z"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "LICENSE_MODULE_DISABLED",
    "module": "pam",
    "error_type": "module_disabled",
    "message": "当前许可证未启用支持 SSH 的设备接入模块，不支持配置 SSH 访问入口。"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | 许可证未启用支持 SSH 的设备接入模块 |
| `404` | `Asset not found` | 资产不存在 |
| `422` | `VALIDATION_ERROR` | 存在未知字段或端口/主机名校验失败 |

---

## 更新资产 SSH 访问入口（`PUT /api/assets/{asset_id}/ssh-profiles/{profile_id}`）

### 1. 接口描述
- **功能说明**：全量更新指定资产下的单个 SSH 访问入口配置。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色，且许可证已启用支持 `ssh` 的设备接入模块；校验资产 `update` 范围权限。
- **限额与约束**：请求体严格校验（`extra="forbid"`）。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/assets/{asset_id}/ssh-profiles/{profile_id}`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID |
| `profile_id` | Path | 是 | `string` | SSH 访问入口 ID |
| `profile_name` | Body | 否 | `string` | 入口名称（默认 `"SSH"`，最长 100 字符） |
| `target_host` | Body | 否 | `string` | 目标主机或 IP（最长 253 字符） |
| `port` | Body | 否 | `integer` | SSH 端口（`1..65535`），默认 `22` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的 SSH 访问入口对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/assets/asset-1a2b3c4d5e6f/ssh-profiles/ssh-profile-9f8e7d6c5b4a" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "profile_name": "Mgmt SSH Primary",
    "target_host": "198.51.100.11",
    "port": 22,
    "enabled": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/assets/asset-1a2b3c4d5e6f/ssh-profiles/ssh-profile-9f8e7d6c5b4a",
    json_body={
        "profile_name": "Mgmt SSH Primary",
        "target_host": "198.51.100.11",
        "port": 22,
        "enabled": True,
    },
)
print(result)
```
- **成功响应示例（200）**：
```json
{
  "id": "ssh-profile-9f8e7d6c5b4a",
  "asset_id": "asset-1a2b3c4d5e6f",
  "profile_name": "Mgmt SSH Primary",
  "target_host": "198.51.100.11",
  "enabled": true,
  "port": 22,
  "created_at": "2026-12-29T06:10:00Z",
  "updated_at": "2026-12-29T06:12:00Z"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "SSH profile not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | 许可证未启用支持 SSH 的设备接入模块 |
| `404` | `Asset not found` / `SSH profile not found` | 资产或 SSH 入口不存在 |

---

## 删除资产 SSH 访问入口（`DELETE /api/assets/{asset_id}/ssh-profiles/{profile_id}`）

### 1. 接口描述
- **功能说明**：删除指定物理资产下的单个 SSH 访问入口配置。
- **鉴权与权限**：需登录且具备 `Administrator` 角色，且许可证已启用支持 `ssh` 的设备接入模块；校验资产 `update` 范围权限。
- **限额与约束**：删除后立即生效。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/assets/{asset_id}/ssh-profiles/{profile_id}`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID |
| `profile_id` | Path | 是 | `string` | SSH 访问入口 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定返回 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/assets/asset-1a2b3c4d5e6f/ssh-profiles/ssh-profile-9f8e7d6c5b4a" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/assets/asset-1a2b3c4d5e6f/ssh-profiles/ssh-profile-9f8e7d6c5b4a")
print(result)
```
- **成功响应示例（200）**：
```json
{
  "ok": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "SSH profile not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | 许可证未启用支持 SSH 的设备接入模块 |
| `404` | `Asset not found` / `SSH profile not found` | 资产或 SSH 入口不存在 |

---

## 创建物理资产（`POST /api/assets`）

### 1. 接口描述
- **功能说明**：创建一条物理资产记录；当 `asset_type` 为 `network_device` 或 `server` 时自动创建关联 `devices` 记录并同步标签；启用 `dcim` 时同步机柜上架位置；启用 `monitoring` 且创建网络设备时异步触发 LibreNMS 纳管与 SNMP 身份识别任务。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色，校验目标站点 `create` 范围权限；涉及 `dcim`、`pam` 或纯台账模式禁写字段时受许可证门控。
- **限额与约束**：
  - 主机名（`hostname`）、资产编号（`asset_tag`）、管理 IP（`management_ip`）在库内存在冲突时返回 `409`。
  - 存量设备直接投产（`asset_origin="legacy"` 且 `lifecycle_status="production"`，非哑终端、非纯台账模式）需提供免上收原因（`takeover_exempt_reason`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/assets`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_type` | Body | 是 | `string` | 资产类型（如 `network_device`、`server`、`dumb_device`） |
| `asset_tag` | Body | 否 | `string` | 资产编号 |
| `serial_number` | Body | 否 | `string` | 设备序列号 |
| `vendor` | Body | 否 | `string` | 厂商名称 |
| `model` | Body | 否 | `string` | 设备型号 |
| `hostname` | Body | 否 | `string` | 主机名 |
| `site_id` | Body | 否 | `string` | 站点 ID、编码或名称（后端解析为规范站点 ID） |
| `rack` / `rack_id` / `rack_unit` / `rack_position` | Body | 否 | `string \| null` | 机柜与 U 位信息（需启用 `dcim` 模块） |
| `u_height` | Body | 否 | `integer` | 设备 U 高（`1..60`），默认 `1` |
| `planned_start_u` | Body | 否 | `integer \| null` | 规划起始 U 位（`1..60`，需启用 `dcim`） |
| `management_ip` | Body | 否 | `string` | 管理 IP（合法 IPv4/IPv6） |
| `business_ip` | Body | 否 | `string` | 业务 IP（合法 IPv4/IPv6） |
| `mac_address` | Body | 否 | `string` | MAC 地址 |
| `physical_location` | Body | 否 | `string` | 物理位置描述 |
| `device_role` | Body | 否 | `string` | 设备角色 |
| `device_category` | Body | 否 | `string` | 设备分类 |
| `vlan` / `uplink_switch` / `uplink_port` | Body | 否 | `string` | 接入 VLAN 与上联交换机/端口 |
| `status` | Body | 否 | `string` | 资产状态，默认 `"active"` |
| `lifecycle_status` | Body | 否 | `string` | 生命周期状态（`staging` / `production` / `maintenance` / `decommissioned` / `planned`），默认 `"staging"` |
| `asset_origin` | Body | 否 | `string` | 录入来源：`new` 或 `legacy`，默认 `"new"` |
| `takeover_exempt_reason` | Body | 否 | `string` | 存量设备免上收直接投产原因 |
| `purchase_date` / `warranty_expiry` | Body | 否 | `string` | 采购日期与维保到期日（`YYYY-MM-DD`） |
| `department` / `notes` / `function` / `zone` | Body | 否 | `string` | 部门、备注、功能、区域（`zone` 默认 `"Unknown"`） |
| `power_watts` | Body | 否 | `integer` | 额定功耗（瓦），默认 `0` |
| `platform` | Body | 否 | `string` | 驱动平台（如 `h3c_comware`、`huawei_vrp`、`linux`） |
| `connection_method` | Body | 否 | `string` | 接入方式：`ssh`、`netconf`、`winrm`、`web`、`icmp_only`、`tcp_probe`、`snmp_only`、`none`，默认 `"ssh"` |
| `ssh_algorithm_profile` | Body | 否 | `string` | SSH 算法兼容档，默认 `"auto"` |
| `management_port` | Body | 否 | `integer` | 管理端口（`0..65535`），默认 `22` |
| `auth_model` | Body | 否 | `string` | 认证模型：`single` 或 `dual`，默认 `"single"` |
| `credential_id` / `admin_credential_id` | Body | 否 | `string \| null` | 绑定的普通/特权凭据 ID（推荐使用凭据库引用而非明文密码） |
| `username` / `password` / `normal_username` / `normal_password` / `admin_username` / `admin_password` / `enable_password` | Body | 否 | `string` | 直连账号凭据（入库加密，纯台账模式禁止提交） |
| `snmp_credential_id` / `snmp_credential_name` / `snmp_community` | Body | 否 | `string \| null` | SNMP Profile ID/名称或加密存储的 Community |
| `snmp_port` | Body | 否 | `integer` | SNMP 端口，默认 `161` |
| `snmp_collection_enabled` | Body | 否 | `boolean` | 是否启用 SNMP 采集，默认 `true` |
| `snmp_optical_power_mode` | Body | 否 | `string` | 光功率采集策略：`auto`、`on`、`off`，默认 `"on"` |
| `winrm_enabled` / `winrm_port` / `winrm_auth_mode` / `winrm_tls_mode` / `winrm_cert_fingerprint` | Body | 否 | `boolean` / `integer` / `string` | WinRM 配置（`winrm_port` 默认 `5986`、`1..65535`；`winrm_auth_mode`: `ntlm`/`basic`；`winrm_tls_mode`: `verify_ca`/`pin_fingerprint`/`insecure_lab`） |
| `tag_ids` / `tag_codes` | Body | 否 | `string[]` / `string` | 绑定标签 ID 列表或逗号分隔编码 |
| `web_profiles` | Body | 否 | `object[]` | 初始 Web 访问入口配置列表（需 `pam` 模块） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新建资产 ID（`asset-<12位十六进制>`） |
| `device_id` | `string \| null` | 自动创建的关联设备 ID（哑终端为 `null`） |
| `legacy_exempt` | `boolean` | 是否以存量免上收方式直接投产 |
| `enrichment_pending` | `boolean` | 是否已提交后台 LibreNMS/SNMP 丰富化任务 |
| `batch_id` | `string \| null` | 后台丰富化任务批次 ID（无异步任务时为 `null`） |
| `import_job` | `object \| null` | 异步任务简要信息（`{"batch_id": ..., "status": "pending"}` 或 `null`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/assets" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "asset_type": "network_device",
    "asset_tag": "NET-DC01-010",
    "hostname": "sh-dc1-acc-sw10",
    "management_ip": "198.51.100.20",
    "vendor": "H3C",
    "model": "S5560X-54C-EI",
    "site_id": "site-sh-dc1",
    "credential_id": "cred-ssh-01",
    "snmp_credential_id": "cred-snmp-01"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/assets",
    json_body={
        "asset_type": "network_device",
        "asset_tag": "NET-DC01-010",
        "hostname": "sh-dc1-acc-sw10",
        "management_ip": "198.51.100.20",
        "vendor": "H3C",
        "model": "S5560X-54C-EI",
        "site_id": "site-sh-dc1",
        "credential_id": "cred-ssh-01",
        "snmp_credential_id": "cred-snmp-01",
    },
)
print(result)
```
- **成功响应示例（200）**：
```json
{
  "id": "asset-2c3d4e5f6a7b",
  "device_id": "dev-10",
  "legacy_exempt": false,
  "enrichment_pending": true,
  "batch_id": "asset-create-8a9b0c1d2e3f",
  "import_job": {
    "batch_id": "asset-create-8a9b0c1d2e3f",
    "status": "pending"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "管理IP 198.51.100.20 已被其他资产使用"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | 机柜同步校验失败（如 U 位冲突或无效机柜位置） |
| `403` | `LICENSE_MODULE_DISABLED` | 许可证未启用 `dcim` / `pam` 或纯台账模式禁止提交凭据/接入字段 |
| `409` | `IDENTITY_CONFLICT` | 主机名、资产编号或管理 IP 与已有资产重复 |
| `422` | `VALIDATION_ERROR` | 站点无效、IP/MAC/端口格式错误或免上收原因不合法 |

---

## 更新物理资产（`PUT /api/assets/{asset_id}`）

### 1. 接口描述
- **功能说明**：局部更新物理资产信息，并按变更字段集同步关联设备、机柜位置、标签、Web 入口与监控采集策略；当生命周期从非投产切换为 `production` 且启用 `pam` 模块时，自动校验口令上手前置条件并触发后台改密上收（或存量免上收直投）。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；校验资产及新目标站点的 `update` 范围权限；受 `dcim` / `pam` / `monitoring` 许可证模块门控。
- **限额与约束**：
  - 资产创建后核心身份档案字段（`asset_type`、`asset_tag`、`vendor`、`model`、`hostname`、`management_ip`、`u_height`）不可随意编辑；仅在已投产状态下允许修正 `model` 与 `management_ip`（需不与其他资产冲突且非空）。
  - 迁移 `site_id` 时若资产存在受保护的机柜/光缆/ODF 等关联引用将被阻止。
  - 若 `production_mode="legacy_exempt"`，仅适用于存量设备（`asset_origin="legacy"`）且 `takeover_exempt_reason` 至少 5 个字符。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/assets/{asset_id}`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID |
| `run_bg_rotate` | Query | 否 | `boolean` | 投产切换时是否由后台线程自动执行改密轮换，默认 `true` |
| `production_mode` | Body | 否 | `string \| null` | 投产模式；传入 `"legacy_exempt"` 表示存量设备免上收投产 |
| 其余可选资产字段 | Body | 否 | `object` | 同 `POST /api/assets` 全部字段（均为可选，仅传入需要修改的字段） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 更新是否成功 |
| `password_rotated` | `boolean` | 本次同步返回时密码是否已完成改密（异步改密时固定为 `false`） |
| `rotation_pending` | `boolean` | 是否已进入异步改密投产流程（可轮询 `/rotation-status`） |
| `rotation_detail` | `string \| null` | 改密详情（默认 `null`） |
| `lifecycle_reverted` | `boolean` | 生命周期是否被回滚（默认 `false`） |
| `legacy_exempt` | `boolean` | 仅存量免上收投产时返回 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/assets/asset-2c3d4e5f6a7b" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "department": "核心网络组",
    "notes": "已完成割接演练",
    "snmp_optical_power_mode": "auto"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/assets/asset-2c3d4e5f6a7b",
    json_body={"department": "核心网络组", "notes": "已完成割接演练", "snmp_optical_power_mode": "auto"},
)
print(result)
```
- **成功响应示例（200）**：
```json
{
  "ok": true,
  "password_rotated": false,
  "rotation_pending": false,
  "rotation_detail": null,
  "lifecycle_reverted": false
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "资产创建后以下档案字段不可编辑：资产编号、主机名。如需更正，请联系管理员执行档案更正。"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | 机柜同步校验失败 |
| `403` | `LICENSE_MODULE_DISABLED` | 许可证未启用对应模块 |
| `404` | `Asset not found` | 资产不存在 |
| `409` | `CONFLICT` | 修改后的管理 IP 与其他资产冲突、存在受保护引用阻止迁站、或设置光功率策略时未关联采集设备 |
| `422` | `LEGACY_EXEMPT_NOT_APPLICABLE` / `VALIDATION_ERROR` | 修改不可变档案字段、投产前置凭据/连通性验证未通过、或免上收条件不满足 |

---

## 删除单个物理资产（`DELETE /api/assets/{asset_id}`）

### 1. 接口描述
- **功能说明**：删除指定物理资产，级联删除关联设备、归档 PAM 会话、清理会话令牌与 Telemetry 外键引用，并触发监控同步与 SNMP 缓存失效。
- **鉴权与权限**：需登录且具备 `Administrator` 角色；校验资产 `delete` 范围权限。
- **限额与约束**：若资产存在受保护的机柜上架、光缆、ODF 等强引用关系，服务端拒绝删除。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/assets/{asset_id}`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定返回 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/assets/asset-2c3d4e5f6a7b" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/assets/asset-2c3d4e5f6a7b")
print(result)
```
- **成功响应示例（200）**：
```json
{
  "ok": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Asset not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `Asset not found` | 资产不存在 |
| `409` | `ASSET_PROTECTED_REFERENCE` | 资产被受保护资源引用，需先解除关联再删除 |

---

## 批量删除物理资产（`POST /api/assets/batch-delete`）

### 1. 接口描述
- **功能说明**：批量删除多个物理资产，采用逐条数据库 Savepoint 隔离执行，单条因权限、不存在或受保护引用失败不影响其余条目提交。
- **鉴权与权限**：需登录且具备 `Administrator` 角色；逐条校验 `delete` 范围权限。
- **限额与约束**：`asset_ids` 去重去空后至少 1 条、最多 `1000` 条。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/assets/batch-delete`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_ids` | Body | 是 | `string[]` | 待删除资产 ID 列表（`1..1000` 条） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 批处理调用是否完成 |
| `deleted` | `integer` | 成功删除数量 |
| `deleted_ids` | `string[]` | 成功删除的资产 ID 列表 |
| `failed` | `integer` | 删除失败数量 |
| `failed_items` | `object[]` | 失败明细列表（每项含 `asset_id`、`message`，可选 `code`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/assets/batch-delete" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "asset_ids": ["asset-2c3d4e5f6a7b", "asset-missing"]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/assets/batch-delete",
    json_body={
        "asset_ids": ["asset-2c3d4e5f6a7b", "asset-missing"],
    },
)
print(result)
```
- **成功响应示例（200）**：
```json
{
  "ok": true,
  "deleted": 1,
  "deleted_ids": ["asset-2c3d4e5f6a7b"],
  "failed": 1,
  "failed_items": [
    {
      "asset_id": "asset-missing",
      "message": "Asset not found"
    }
  ]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["body", "asset_ids"],
      "msg": "asset_ids must contain at least one asset ID",
      "type": "value_error"
    }
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `422` | `VALIDATION_ERROR` | `asset_ids` 为空或超过 1000 条上限 |

---

## 批量 SNMP 身份同步（`POST /api/assets/batch-snmp-sync`）

### 1. 接口描述
- **功能说明**：对指定的一批网络设备资产并发发起 SNMP 身份识别，同步主机名、设备型号、平台绑定、机柜型号与整机/机箱序列号，并写入审计日志。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色，且许可证已启用 `monitoring` 模块；逐条校验资产 `update` 范围权限。
- **限额与约束**：仅处理 `asset_type="network_device"` 且已关联设备记录的资产，非网络设备或未关联记录返回 `skipped`；单次并发探测信号量上限为 12。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/assets/batch-snmp-sync`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_ids` | Body | 是 | `string[]` | 待同步的资产 ID 列表（至少 1 条，自动去重） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `requested` | `integer` | 请求去重后的资产总数 |
| `synced` | `integer` | 主机名与型号全部同步成功的数量 |
| `partial` | `integer` | 部分字段同步成功的数量 |
| `failed` | `integer` | 同步失败数量 |
| `skipped` | `integer` | 跳过数量（如非网络设备或已禁用 SNMP 采集） |
| `results` | `object[]` | 逐台同步结果（含 `asset_id`、`device_id`、`hostname`、`management_ip`、`status`、`message`、`hostname_sync`、`detected_model`、`synced_model`、`model_source`、`rack_sync`、`serial_sync`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/assets/batch-snmp-sync" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "asset_ids": ["asset-1a2b3c4d5e6f"]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/assets/batch-snmp-sync",
    json_body={
        "asset_ids": ["asset-1a2b3c4d5e6f"],
    },
)
print(result)
```
- **成功响应示例（200）**：
```json
{
  "requested": 1,
  "synced": 1,
  "partial": 0,
  "failed": 0,
  "skipped": 0,
  "results": [
    {
      "asset_id": "asset-1a2b3c4d5e6f",
      "device_id": "dev-01",
      "hostname": "sh-dc1-core-sw01",
      "management_ip": "198.51.100.11",
      "status": "synced",
      "message": "主机名和型号已同步",
      "hostname_sync": { "status": "synced", "hostname": "sh-dc1-core-sw01" },
      "detected_model": "S6850-56HF",
      "synced_model": "S6850-56HF",
      "model_source": "entity_mib",
      "rack_sync": { "status": "synced" },
      "serial_sync": { "status": "synced", "members_count": 1 }
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "LICENSE_MODULE_DISABLED",
    "module": "monitoring",
    "error_type": "module_disabled",
    "message": "当前许可证未启用 monitoring 模块，不支持 SNMP 同步。"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | 许可证未启用 `monitoring` 模块 |
| `422` | `VALIDATION_ERROR` | 未提供有效的资产 ID |

---

## 查询资产投产改密状态（`GET /api/assets/{asset_id}/rotation-status`）

### 1. 接口描述
- **功能说明**：查询资产在投产上收或密码轮换期间的改密状态、当前生命周期状态、最近一次改密时间与失败原因。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；校验资产 `view` 范围权限。
- **限额与约束**：若资产尚未关联 `devices` 记录，仅返回 `{"rotation_status": "none"}`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/assets/{asset_id}/rotation-status`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `rotation_status` | `string` | 改密状态（如 `none`、`rotating`、`completed`、`failed` 或空串） |
| `lifecycle_status` | `string` | 关联设备生命周期状态（未关联设备时省略） |
| `password_last_rotated` | `string` | 最近一次改密时间（未关联设备时省略） |
| `takeover_error` | `string` | 改密/上收失败原因（未关联设备时省略） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/assets/asset-1a2b3c4d5e6f/rotation-status" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/assets/asset-1a2b3c4d5e6f/rotation-status")
print(result)
```
- **成功响应示例（200）**：
```json
{
  "rotation_status": "completed",
  "lifecycle_status": "production",
  "password_last_rotated": "2026-12-28T10:15:00Z",
  "takeover_error": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Asset not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `Asset not found` | 资产不存在 |

---

## 批量导入物理资产（`POST /api/assets/import`）

### 1. 接口描述
- **功能说明**：批量导入物理资产（可附带 `web_profiles`、`remote_desktop_profiles` 与网络设备 `telemetry_config`）。支持默认逐行导入、详细逐行错误收集（`detailed=true`）与全量原子回滚（`atomic=true`）；遇到身份重复行时自动跳过（对匹配的网络设备可按需触发后台 SN 重采与 Telemetry 绑定）；启用 `monitoring` 时在后台异步执行 LibreNMS 纳管、主机名同步与 SNMP 身份识别。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；逐行校验站点、机柜及 `dcim` / `pam` 许可证模块权限。
- **限额与约束**：
  - `atomic=true` 与 `telemetry_config` 不可同时使用（返回 `422 ASSET_TELEMETRY_ATOMIC_UNSUPPORTED`）。
  - `telemetry_config` 仅允许用于 `asset_type="network_device"`。
  - 若 `hostname` 留空，服务端自动回退使用合法的 `management_ip`；两者均无效则返回 `422 ASSET_HOSTNAME_REQUIRED`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/assets/import`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `atomic` | Query | 否 | `boolean` | 是否以原子事务执行（任意行失败则全部回滚），默认 `false` |
| `detailed` | Query | 否 | `boolean` | 是否逐行 Savepoint 隔离并返回 `results` 与 `failed_items` 明细，默认 `false` |
| Request Body | Body | 是 | `object[]` | `AssetImportCreate` 资产对象数组，继承 `POST /api/assets` 字段并扩展 `remote_desktop_profiles`（`object[]`，含 `protocol`: `rdp`/`vnc`、`port`、`rdp_security_mode` 等）与 `telemetry_config`（`object \| null`，含 `profile_id`、`collector_id`、`allowed_sources`、`subscriptions` 等） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `created` | `integer` | 成功新建资产数 |
| `skipped` | `integer` | 因身份重复跳过的行数 |
| `skipped_items` | `object[]` | 跳过明细（含 `row`、`reason`、`duplicate_fields`、`existing_hostname` 等） |
| `enrichment_pending` | `boolean` | 是否存在异步后置丰富化任务 |
| `batch_id` | `string \| null` | 批次 ID（可用于轮询 `GET /api/assets/import-jobs/{batch_id}`） |
| `import_job` | `object \| null` | 异步任务状态摘要 |
| `hostname_sync` | `object` | 主机名同步统计（`total`、`succeeded`、`failed`、`pending`、`failed_items`） |
| `librenms_enrollment` | `object` | LibreNMS 纳管统计与逐项结果 |
| `snmp_identification` | `object` | SNMP 身份/SN 识别统计与逐项结果 |
| `telemetry_setup` | `object` | Telemetry 配置应用汇总 |
| `atomic` | `boolean` | 仅 `detailed=true` 或 `atomic=true` 时返回 |
| `failed` | `integer` | 仅 `detailed=true` 或 `atomic=true` 时返回，失败行数 |
| `failed_items` | `object[]` | 仅 `detailed=true` 或 `atomic=true` 时返回，失败明细 |
| `results` | `object[]` | 仅 `detailed=true` 或 `atomic=true` 时返回，逐行状态结果 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/assets/import?detailed=true" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '[
    {
      "asset_type": "network_device",
      "asset_tag": "NET-DC01-011",
      "hostname": "sh-dc1-acc-sw11",
      "management_ip": "198.51.100.21",
      "vendor": "Huawei",
      "model": "CE6865",
      "site_id": "site-sh-dc1",
      "asset_origin": "new",
      "lifecycle_status": "staging"
    }
  ]'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/assets/import",
    params={"detailed": "true"},
    json_body=[
        {
            "asset_type": "network_device",
            "asset_tag": "NET-DC01-011",
            "hostname": "sh-dc1-acc-sw11",
            "management_ip": "198.51.100.21",
            "vendor": "Huawei",
            "model": "CE6865",
            "site_id": "site-sh-dc1",
            "asset_origin": "new",
            "lifecycle_status": "staging",
        },
    ],
)
print(result)
```
- **成功响应示例（200）**：
```json
{
  "created": 1,
  "skipped": 0,
  "skipped_items": [],
  "enrichment_pending": true,
  "batch_id": "asset-import-112233445566",
  "import_job": { "batch_id": "asset-import-112233445566", "status": "pending" },
  "hostname_sync": { "total": 1, "succeeded": 0, "failed": 0, "pending": 1, "failed_items": [] },
  "librenms_enrollment": { "total": 1, "succeeded": 0, "local_snmp": 0, "failed": 0, "pending": 1, "failed_items": [], "items": [] },
  "snmp_identification": { "total": 1, "identified": 0, "unresolved": 0, "pending": 1, "items": [] },
  "telemetry_setup": { "total": 0, "succeeded": 0, "failed": 0, "items": [] },
  "atomic": false,
  "failed": 0,
  "failed_items": [],
  "results": [
    {
      "status": "created",
      "row": 1,
      "asset_id": "asset-9a8b7c6d5e4f",
      "device_id": "dev-11",
      "hostname": "sh-dc1-acc-sw11",
      "asset_tag": "NET-DC01-011"
    }
  ]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "ASSET_TELEMETRY_ATOMIC_UNSUPPORTED",
    "message": "Telemetry 配置在资产提交后由独立PG服务登记，当前批量模式不支持与资产行组成一个原子事务；请使用默认的逐行导入模式。"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | 许可证未启用 `dcim` / `pam` 或纯台账模式禁止对应字段 |
| `422` | `ASSET_TELEMETRY_ATOMIC_UNSUPPORTED` | `atomic=true` 与 `telemetry_config` 不可混用 |
| `422` | `ASSET_TELEMETRY_NETWORK_ONLY` | 非网络设备携带 `telemetry_config` |
| `422` | `ASSET_HOSTNAME_REQUIRED` | 缺少主机名且无有效管理 IP |
| `422` | `ASSET_SITE_AMBIGUOUS` / `ASSET_RACK_NOT_FOUND` | 站点存在歧义或机柜不存在 |
| `422` | `ASSET_WEB_PROFILE_INVALID` / `ASSET_REMOTE_DESKTOP_PROFILE_INVALID` | Web 或远程桌面配置校验失败 |
| `422` | `ASSET_IMPORT_ATOMIC_FAILED` | `atomic=true` 时某行失败触发全量回滚 |

---

## 验证资产连通性（`GET /api/assets/{asset_id}/verify`）

### 1. 接口描述
- **功能说明**：对指定物理资产依次执行 ICMP Ping 探测、SSH 端口 TCP 连通检测及 SSH 登录认证测试（服务器走 Paramiko、网络设备走 Scrapli），并记录审计事件。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色，且许可证已启用 `monitoring` 模块；校验资产 `verify` 范围权限。
- **限额与约束**：
  - 受全局并发信号量与单资产窗口限流保护（默认 60 秒内最多 10 次，可通过 `ASSET_VERIFY_RATE_LIMIT` 调整）；
  - 禁止探测云元数据网段（`169.254.169.254/32`、`100.100.100.200/32`）及非法目标地址；
  - 默认 Ping/TCP 超时 1 秒、SSH 认证超时 5 秒。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/assets/{asset_id}/verify`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 资产 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ping` | `boolean` | ICMP Ping 是否通达 |
| `latency` | `number` | Ping 往返时延（毫秒，未通达为 `0`） |
| `ping_error` | `string \| null` | Ping 失败原因 |
| `ssh_port_open` | `boolean` | SSH TCP 端口是否开放（未配置管理 IP 时省略） |
| `ssh` | `boolean` | SSH 认证登录是否成功 |
| `ssh_summary` | `string` | SSH 登录成功提示（仅成功时返回） |
| `ssh_error` | `string \| null` | SSH 失败或未配置凭据原因 |
| `success` | `boolean` | 仅未配置管理 IP 时返回 `false` |
| `error` | `string` | 仅未配置管理 IP 时返回错误说明 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/assets/asset-1a2b3c4d5e6f/verify" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/assets/asset-1a2b3c4d5e6f/verify")
print(result)
```
- **成功响应示例（200）**：
```json
{
  "ping": true,
  "ssh": true,
  "latency": 1.84,
  "ssh_port_open": true,
  "ssh_summary": "SSH 登录验证成功 (h3c_comware 提示符已捕获)",
  "ssh_error": null,
  "ping_error": null
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "LICENSE_MODULE_DISABLED",
    "module": "monitoring",
    "error_type": "module_disabled",
    "message": "当前许可证未启用 monitoring 模块，不支持连通性探测。"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` / `422` | `CONNECTIVITY_PORT_INVALID` / `CONNECTIVITY_TARGET_INVALID` | 管理 IP 或 SSH 端口不合法（含被禁止的目标地址） |
| `403` | `LICENSE_MODULE_DISABLED` | 许可证未启用 `monitoring` 模块 |
| `404` | `Asset not found` | 资产不存在 |
| `429` | `RATE_LIMIT_EXCEEDED` | 单资产连通性探测频率超限或并发槽位已满 |

---

## 批量口令上收与投产（`POST /api/assets/takeover/batch`）

### 1. 接口描述
- **功能说明**：对指定的一批物理资产执行投产前置校验并在后台并发发起口令自动改密上收（默认最大并发 `10`，由 `TAKEOVER_CONCURRENCY` 控制）；若设备绑定了共享凭据（非专属凭据），则标记为 `blocked_credential` 引导管理员从凭据中心统一同步密码。
- **鉴权与权限**：需登录且具备 `Administrator` 角色，且许可证已启用 `pam` 模块；逐条校验资产 `update` 范围权限。
- **限额与约束**：单次 `asset_ids` 上限为 `100` 台，超出返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/assets/takeover/batch`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_ids` | Body | 是 | `string[]` | 待执行批量口令上收的资产 ID 列表（最多 `100` 台） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `results` | `object[]` | 逐台处理结果，每项含 `id`、`status`（`triggered` / `blocked_credential` / `error`）、`hostname`、`management_ip`、`message`（拦截时附带 `credential_id`、`admin_credential_id`、`credential_name`） |
| `triggered_count` | `integer` | 已启动后台上收任务的设备数 |
| `blocked_count` | `integer` | 因绑定共享凭据被拦截的设备数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/assets/takeover/batch" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "asset_ids": ["asset-1a2b3c4d5e6f", "asset-2c3d4e5f6a7b"]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/assets/takeover/batch",
    json_body={
        "asset_ids": ["asset-1a2b3c4d5e6f", "asset-2c3d4e5f6a7b"],
    },
)
print(result)
```
- **成功响应示例（200）**：
```json
{
  "results": [
    {
      "id": "asset-1a2b3c4d5e6f",
      "status": "triggered",
      "hostname": "sh-dc1-core-sw01",
      "management_ip": "198.51.100.11",
      "message": "Takeover process started in background"
    },
    {
      "id": "asset-2c3d4e5f6a7b",
      "status": "blocked_credential",
      "hostname": "sh-dc1-acc-sw10",
      "management_ip": "198.51.100.20",
      "credential_id": "cred-ssh-01",
      "admin_credential_id": "",
      "credential_name": "核心网络共享SSH",
      "message": "该设备已绑定凭据，不能执行批量口令上收；请从凭据中心发起密码同步"
    }
  ],
  "triggered_count": 1,
  "blocked_count": 1
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "批量上收的设备数量超过上限（最多支持 100 台设备）"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `TAKEOVER_LIMIT_EXCEEDED` | 单次请求设备数量超过 100 台上限 |
| `403` | `LICENSE_MODULE_DISABLED` | 许可证未启用 `pam` 模块 |

---

## 查询堆叠成员列表（`GET /api/assets/{asset_id}/stack-members`）

### 1. 接口描述
- **功能说明**：获取指定逻辑堆叠资产下的物理成员列表，可选包含已替换的历史成员记录。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；校验资产 `view` 范围权限。
- **限额与约束**：默认仅返回当前活跃成员（`include_history=false`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/assets/{asset_id}/stack-members`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 堆叠主资产 ID |
| `include_history` | Query | 否 | `boolean` | 是否包含已退役/已替换的历史成员，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 堆叠成员记录列表（含 `id`、`asset_id`、`member_number`、`serial_number`、`physical_asset_tag`、`model`、`u_height`、`role`、`status`、`identity_status`、`notes` 等） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/assets/asset-1a2b3c4d5e6f/stack-members?include_history=false" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/assets/asset-1a2b3c4d5e6f/stack-members",
    params={"include_history": "false"},
)
print(result)
```
- **成功响应示例（200）**：
```json
{
  "items": [
    {
      "id": "sm-01",
      "asset_id": "asset-1a2b3c4d5e6f",
      "member_number": 1,
      "serial_number": "2102351GTR000001",
      "physical_asset_tag": "NET-DC01-001-M1",
      "model": "S6850-56HF",
      "u_height": 1,
      "role": "master",
      "status": "active",
      "identity_status": "confirmed"
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Asset not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `Asset not found` | 资产不存在 |

---

## 新增堆叠成员（`POST /api/assets/{asset_id}/stack-members`）

### 1. 接口描述
- **功能说明**：为指定堆叠资产新增一条物理成员记录，并在提交后刷新机柜页读缓存。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；校验资产 `update` 范围权限。
- **限额与约束**：`member_number` 范围 `1..64`；`u_height` 范围 `1..48`；`role` 枚举：`master`、`standby`、`member`、`unknown`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/assets/{asset_id}/stack-members`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 堆叠主资产 ID |
| `member_number` | Body | 否 | `integer \| null` | 堆叠成员槽位号（`1..64`） |
| `serial_number` | Body | 否 | `string` | 成员物理序列号（最长 128 字符） |
| `physical_asset_tag` | Body | 否 | `string` | 成员物理资产编号（最长 128 字符） |
| `model` | Body | 否 | `string` | 成员设备型号（最长 128 字符） |
| `u_height` | Body | 否 | `integer` | 成员 U 高（`1..48`），默认 `1` |
| `role` | Body | 否 | `string` | 堆叠角色：`master`、`standby`、`member`、`unknown`，默认 `"unknown"` |
| `notes` | Body | 否 | `string` | 备注（最长 500 字符） |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新建的堆叠成员详情对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/assets/asset-1a2b3c4d5e6f/stack-members" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "member_number": 2,
    "serial_number": "2102351GTR000002",
    "physical_asset_tag": "NET-DC01-001-M2",
    "model": "S6850-56HF",
    "u_height": 1,
    "role": "standby"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/assets/asset-1a2b3c4d5e6f/stack-members",
    json_body={
        "member_number": 2,
        "serial_number": "2102351GTR000002",
        "physical_asset_tag": "NET-DC01-001-M2",
        "model": "S6850-56HF",
        "u_height": 1,
        "role": "standby",
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "id": "sm-02",
  "asset_id": "asset-1a2b3c4d5e6f",
  "member_number": 2,
  "serial_number": "2102351GTR000002",
  "physical_asset_tag": "NET-DC01-001-M2",
  "model": "S6850-56HF",
  "u_height": 1,
  "role": "standby",
  "status": "active",
  "identity_status": "confirmed"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Stack member number 2 already exists"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `Asset not found` | 堆叠主资产不存在 |
| `409` | `CONFLICT` | 成员编号、序列号或物理资产标签冲突 |
| `422` | `VALIDATION_ERROR` | 字段范围或枚举值校验失败 |

---

## 更新堆叠成员（`PATCH /api/assets/stack-members/{member_id}`）

### 1. 接口描述
- **功能说明**：局部更新单条堆叠成员的编号、序列号、资产编号、型号、U 高、角色、备注或身份确认状态。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；校验成员所属资产的 `update` 范围权限。
- **限额与约束**：仅提交需修改字段；`identity_status` 可选值：`confirmed`、`pending_verification`、`sn_conflict`。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/assets/stack-members/{member_id}`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `member_id` | Path | 是 | `string` | 堆叠成员 ID |
| `member_number` | Body | 否 | `integer \| null` | 成员槽位号（`1..64`） |
| `serial_number` | Body | 否 | `string \| null` | 序列号（最长 128 字符） |
| `physical_asset_tag` | Body | 否 | `string \| null` | 物理资产编号（最长 128 字符） |
| `model` | Body | 否 | `string \| null` | 设备型号（最长 128 字符） |
| `u_height` | Body | 否 | `integer \| null` | U 高（`1..48`） |
| `role` | Body | 否 | `string \| null` | 角色：`master`、`standby`、`member`、`unknown` |
| `notes` | Body | 否 | `string \| null` | 备注（最长 500 字符） |
| `identity_status` | Body | 否 | `string \| null` | 身份核验状态：`confirmed`、`pending_verification`、`sn_conflict` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的堆叠成员详情对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/assets/stack-members/sm-02" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "role": "member",
    "identity_status": "confirmed"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.patch(
    "/api/assets/stack-members/sm-02",
    json_body={"role": "member", "identity_status": "confirmed"},
)
print(result)
```
- **成功响应示例（200）**：
```json
{
  "id": "sm-02",
  "asset_id": "asset-1a2b3c4d5e6f",
  "member_number": 2,
  "role": "member",
  "identity_status": "confirmed"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Stack member not found: sm-99"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `Stack member not found` | 堆叠成员或所属资产不存在 |
| `409` | `CONFLICT` | 更新后的成员编号或序列号冲突 |
| `422` | `VALIDATION_ERROR` | 参数类型、范围或枚举值非法 |

---

## 预览堆叠成员批量导入（`POST /api/assets/stack-members/import-preview`）

### 1. 接口描述
- **功能说明**：对批量导入的堆叠成员行执行校验、资产归属匹配与冲突预检，不写入数据库。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；按当前用户所属租户上下文预检。
- **限额与约束**：`rows` 长度 `1..1000`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/assets/stack-members/import-preview`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rows` | Body | 是 | `object[]` | 成员导入行列表（`1..1000` 条），每行包含：`row_number`（`integer \| null`）、`stack_asset_tag`（`string`，必选，1..128 字符）、`member_number`（`integer`，必选，`1..64`）、`physical_asset_tag`（`string`）、`serial_number`（`string`）、`model`（`string`）、`rack_id`（`string \| null`）、`rack_name`（`string`）、`u_start`（`integer \| null`，`1..60`）、`u_height`（`integer`，`1..48`，默认 `1`）、`notes`（`string`，最长 500 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：预检汇总与逐行校验结果对象（含有效行、冲突/错误明细与可执行动作预览）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/assets/stack-members/import-preview" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "rows": [
      {
        "row_number": 1,
        "stack_asset_tag": "NET-DC01-001",
        "member_number": 3,
        "serial_number": "2102351GTR000003",
        "model": "S6850-56HF",
        "u_height": 1
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/assets/stack-members/import-preview",
    json_body={
        "rows": [
            {
                "row_number": 1,
                "stack_asset_tag": "NET-DC01-001",
                "member_number": 3,
                "serial_number": "2102351GTR000003",
                "model": "S6850-56HF",
                "u_height": 1,
            },
        ],
    },
)
print(result)
```
- **成功响应示例（200）**：
```json
{
  "total": 1,
  "valid": 1,
  "errors": 0,
  "rows": [
    {
      "row_number": 1,
      "stack_asset_tag": "NET-DC01-001",
      "member_number": 3,
      "status": "valid"
    }
  ]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["body", "rows", 0, "member_number"],
      "msg": "Input should be less than or equal to 64",
      "type": "less_than_equal"
    }
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `422` | `VALIDATION_ERROR` | `rows` 超限或行内字段校验失败 |

---

## 提交堆叠成员批量导入（`POST /api/assets/stack-members/import-commit`）

### 1. 接口描述
- **功能说明**：正式落库批量导入的堆叠成员记录（可选同时处理机柜 U 位关联），并失效机柜页读缓存。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色。
- **限额与约束**：`rows` 长度 `1..1000`；建议先调用 `import-preview` 预检。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/assets/stack-members/import-commit`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rows` | Body | 是 | `object[]` | 同 `POST /api/assets/stack-members/import-preview` 的 `StackMemberImportRow[]`（`1..1000` 条） |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：导入提交结果摘要（含新建/更新计数与明细）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/assets/stack-members/import-commit" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "rows": [
      {
        "row_number": 1,
        "stack_asset_tag": "NET-DC01-001",
        "member_number": 3,
        "serial_number": "2102351GTR000003",
        "model": "S6850-56HF",
        "u_height": 1
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/assets/stack-members/import-commit",
    json_body={
        "rows": [
            {
                "row_number": 1,
                "stack_asset_tag": "NET-DC01-001",
                "member_number": 3,
                "serial_number": "2102351GTR000003",
                "model": "S6850-56HF",
                "u_height": 1,
            },
        ],
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "created": 1,
  "updated": 0,
  "items": [
    {
      "id": "sm-03",
      "member_number": 3,
      "serial_number": "2102351GTR000003"
    }
  ]
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Duplicate serial_number in stack member import"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `NOT_FOUND` | 引用的堆叠主资产或机柜不存在 |
| `409` | `CONFLICT` | 导入行存在重复成员编号、序列号或机柜 U 位冲突 |

---

## 基于 SNMP 核对堆叠成员（`POST /api/assets/{asset_id}/stack-members/reconcile-snmp`）

### 1. 接口描述
- **功能说明**：将资产已采集到的 SNMP 实体/机箱序列号数据与台账堆叠成员进行对账，自动更新确认状态、标记 SN 冲突或补充缺失成员，并失效机柜页读缓存。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色，且许可证已启用 `monitoring` 模块；校验资产 `update` 范围权限。
- **限额与约束**：无请求体参数。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/assets/{asset_id}/stack-members/reconcile-snmp`
- **请求头**：标准认证头（`Authorization: Bearer <jwt_token>`），无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 堆叠主资产 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：SNMP 堆叠成员对账结果对象（包含匹配、新增、冲突计数及成员列表）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/assets/asset-1a2b3c4d5e6f/stack-members/reconcile-snmp" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/assets/asset-1a2b3c4d5e6f/stack-members/reconcile-snmp")
print(result)
```
- **成功响应示例（200）**：
```json
{
  "asset_id": "asset-1a2b3c4d5e6f",
  "matched": 2,
  "created": 0,
  "conflicts": 0
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "LICENSE_MODULE_DISABLED",
    "module": "monitoring",
    "error_type": "module_disabled",
    "message": "当前许可证未启用 monitoring 模块，不支持堆叠成员 SNMP 核对。"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | 许可证未启用 `monitoring` 模块 |
| `404` | `Asset not found` | 资产不存在 |

---

## 备件替换堆叠成员（`POST /api/assets/stack-members/{member_id}/replace`）

### 1. 接口描述
- **功能说明**：对故障或待更换的堆叠成员执行 RMA 备件替换，将旧成员归档为历史记录并创建新序列号成员，可选将原机柜 U 位上架位置一并迁移至新成员。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；校验成员所属资产的 `update` 范围权限。
- **限额与约束**：`new_serial_number` 必选（1..128 字符），提交后自动失效机柜页读缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/assets/stack-members/{member_id}/replace`
- **请求头**：`Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `member_id` | Path | 是 | `string` | 待替换的堆叠成员 ID |
| `new_serial_number` | Body | 是 | `string` | 替换备件的新序列号（1..128 字符） |
| `new_physical_asset_tag` | Body | 否 | `string` | 新备件物理资产编号（最长 128 字符） |
| `new_model` | Body | 否 | `string` | 新备件设备型号（最长 128 字符） |
| `notes` | Body | 否 | `string` | 替换说明备注（最长 500 字符） |
| `transfer_placement` | Body | 否 | `boolean` | 是否将原成员的机柜上架位置迁移到新成员，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：替换结果对象（含归档旧成员与新建成员详情）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/assets/stack-members/sm-02/replace" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "new_serial_number": "2102351GTR000099",
    "new_physical_asset_tag": "NET-DC01-001-M2R",
    "notes": "电源板故障备件更换",
    "transfer_placement": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/assets/stack-members/sm-02/replace",
    json_body={
        "new_serial_number": "2102351GTR000099",
        "new_physical_asset_tag": "NET-DC01-001-M2R",
        "notes": "电源板故障备件更换",
        "transfer_placement": True,
    },
)
print(result)
```
- **成功响应示例（200）**：
```json
{
  "replaced_member_id": "sm-02",
  "new_member": {
    "id": "sm-04",
    "asset_id": "asset-1a2b3c4d5e6f",
    "member_number": 2,
    "serial_number": "2102351GTR000099",
    "physical_asset_tag": "NET-DC01-001-M2R",
    "status": "active"
  },
  "placement_transferred": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Stack member not found: sm-99"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `Stack member not found` | 目标堆叠成员不存在 |
| `409` | `CONFLICT` | 新序列号冲突或成员当前状态不允许替换 |
