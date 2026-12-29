# DCIM、机柜、空间位置与 2D/3D 平面布局接口

本文件覆盖 Nexora 资产与 DCIM 域下的机柜管理（RackVision）、空间位置树、2D/3D 空间平面布局以及 DCIM 概览与地图合规发布门禁共 **63** 个接口（均挂载在主应用 `/api` 前缀下）：

- **机柜、机柜/设备型号、3D 视觉资产、数据质量与上架布局**（`backend/api/racks.py`，39 个接口）
- **空间位置树、快速建机房与历史位置迁移回填**（`backend/api/locations.py`，11 个接口）
- **2D/3D 空间平面图、布局元素与底图标定**（`backend/api/spatial.py`，8 个接口）
- **DCIM 概览聚合与地图合规注册表（MapComplianceRegistry）**（`backend/api/dcim.py`，5 个接口）

> **公共约定与鉴权说明**：
> - 所有接口均需携带用户 JWT 会话令牌 `Authorization: Bearer <jwt_token>`；RBAC 角色层级（`Viewer` < `Operator` < `Administrator`）与租户/站点级资源范围隔离（`user_resource_scopes`）详见 [authentication.md](../../authentication.md)。
> - 公共错误响应结构与通用 HTTP 错误码（`401`、`403`、`422`、`500` 等）详见 [error-codes.md](../../error-codes.md)。
> - 除个别特殊接口（`GET /api/racks/validate-u`、`GET /api/spatial/plans/{plan_id}/background`）外，成功响应统一采用内部后台信封 `{"success": true, "data": ..., "message": "..."}`；业务错误由 FastAPI `HTTPException` 返回 `{"detail": {"code": "...", "message": "...", "details": ...}}` 或 `{"detail": "..."}`。
> - 共享只读缓存命名空间为 `rack_page`，写操作成功后自动触发缓存失效。

---

> **模块一：机柜与 RackVision 管理（`backend/api/racks.py`，39 个接口）**

## 查询机柜列表（`GET /api/racks`）

### 1. 接口描述
- **功能说明**：按租户/站点范围及可选站点、数据中心或位置子树过滤条件，查询当前用户可见的全部机柜基础列表。
- **鉴权与权限**：需 `Viewer` 及以上角色；服务端按 `rack` 资源的 `view` 范围（租户与授权站点 `allowed_site_ids`）自动过滤。
- **限额与约束**：无分页参数，返回全量匹配机柜数组并启用 `rack_page` 短时读缓存；当 `location_id` 不存在时返回空数组 `[]`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/racks`
- **请求头**：无特有请求头（认证见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤，默认 `""` |
| `datacenter` | Query | 否 | `string` | 兼容历史字段（OpenAPI Schema 隐藏），未传 `site_id` 时按机柜 `datacenter` / 站点编码 / 站点名称过滤，默认 `""` |
| `location_id` | Query | 否 | `string` | 按空间位置节点及其全部后代子树过滤，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定为 `true` |
| `data` | `object[]` | 机柜对象数组，每项含 `id`、`site_id`、`site_code`、`site_name`、`site_tenant_id`、`rack_code`、`rack_name`、`name`、`datacenter`、`floor`、`room`、`row`、`room_name`、`row_name`、`total_u`、`used_u`、`available_u`、`power_capacity_w`、`power_capacity_watts`、`current_power_w`、`power_utilization`、`max_weight_kg`、`current_weight_kg`、`cooling_zone`、`status`、`placement_strategy`、`mount_policy`、`layout_revision`、`remarks`、`description`、`rack_type_id`、`width_mm`、`depth_mm`、`allow_front_rear_mount`、`location_id`、`mount_form`、`ip_rating`、`created_at`、`updated_at` |
| `message` | `string` | 提示信息，默认 `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/racks?site_id=site_dc1&location_id=loc_room_01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/racks", params={"site_id": "site_dc1", "location_id": "loc_room_01"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "rack_01j9a01",
      "site_id": "site_dc1",
      "site_code": "DC-SH-01",
      "site_name": "上海一区机房",
      "rack_code": "RACK_A01",
      "rack_name": "A-01",
      "name": "A-01",
      "datacenter": "DC-SH-01",
      "floor": "3F",
      "room": "核心机房A",
      "row": "A",
      "total_u": 42,
      "used_u": 12,
      "available_u": 30,
      "power_capacity_watts": 8000,
      "status": "active",
      "placement_strategy": "bottom_first",
      "mount_policy": "front_rear",
      "layout_revision": 3,
      "location_id": "loc_room_01",
      "mount_form": "floor_standing",
      "created_at": "2026-10-01T08:00:00+00:00",
      "updated_at": "2026-12-20T09:15:00+00:00"
    }
  ],
  "message": ""
}
```
- **失败响应示例（401）**：
```json
{
  "detail": "Not authenticated"
}
```

### 6. 业务错误码
无特有业务错误码；公共鉴权与参数错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分页查询机柜摘要列表（`GET /api/racks/summary`）

### 1. 接口描述
- **功能说明**：分页查询机柜列表及实时聚合的 U 位占用、功耗利用率、设备健康状态与数据质量摘要，支持多维过滤与跨机柜/设备/堆叠成员关键词检索。
- **鉴权与权限**：需 `Viewer` 及以上角色；按当前用户 `rack` 资源的 `view` 范围过滤。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..500`（默认 `50`）；监控模块未授权时，`health_status` 固定为 `unmonitored`，且 `health` 过滤仅匹配 `empty` 或 `unmonitored`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/racks/summary`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，最小 `1`，默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..500`，默认 `50` |
| `keyword` | Query | 否 | `string` | 关键词模糊搜索（匹配机柜、站点、设备、资产、IP、SN 及堆叠成员），最大 200 字符，默认 `""` |
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤，默认 `""` |
| `location_id` | Query | 否 | `string` | 按位置 ID 过滤（默认含子树），最大 128 字符，默认 `""` |
| `direct_only` | Query | 否 | `boolean` | 为 `true` 时仅匹配直接挂载于 `location_id` 的机柜（不含子位置），默认 `false` |
| `unassigned_only` | Query | 否 | `boolean` | 为 `true` 时仅返回未绑定 `location_id` 的机柜（优先于 `location_id`），默认 `false` |
| `floor` | Query | 否 | `string` | 按楼层精确过滤，最大 100 字符，默认 `""` |
| `room` | Query | 否 | `string` | 按房间精确过滤，最大 100 字符，默认 `""` |
| `row` | Query | 否 | `string` | 按列（排）精确过滤，最大 50 字符，默认 `""` |
| `status` | Query | 否 | `string` | 按机柜状态过滤（`active` / `planned` / `decommissioned`），最大 20 字符，默认 `""` |
| `health` | Query | 否 | `string` | 按健康状态过滤，枚举：`""`、`healthy`、`offline`、`partial`、`unknown`、`empty`、`unmonitored` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.items` | `object[]` | 机柜摘要项数组，包含基础机柜字段及 `site_label`、`device_count`、`front_used`、`rear_used`、`used_u`、`available_u`、`u_utilization_pct`（`number \| null`）、`power_used_watts`、`power_utilization_pct`（`number \| null`）、`monitoring_enabled`（`boolean`）、`monitored_device_count`、`healthy_device_count`、`offline_device_count`、`unknown_monitoring_device_count`、`unlinked_asset_count`、`unmonitored_device_count`、`non_u_device_count`、`unknown_placement_device_count`、`invalid_device_count`、`health_status`、`data_quality_status` |
| `data.total` | `integer` | 匹配总条数 |
| `data.page` | `integer` | 当前页码 |
| `data.page_size` | `integer` | 每页条数 |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/racks/summary?site_id=site_dc1&page=1&page_size=20&health=healthy" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/racks/summary",
    params={
        "site_id": "site_dc1",
        "page": "1",
        "page_size": "20",
        "health": "healthy",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": "rack_01j9a01",
        "name": "A-01",
        "site_id": "site_dc1",
        "site_label": "上海一区机房",
        "total_u": 42,
        "device_count": 6,
        "front_used": 10,
        "rear_used": 2,
        "used_u": 10,
        "available_u": 32,
        "u_utilization_pct": 23.8,
        "power_used_watts": 1800,
        "power_utilization_pct": 22.5,
        "monitoring_enabled": true,
        "monitored_device_count": 6,
        "healthy_device_count": 6,
        "offline_device_count": 0,
        "health_status": "healthy",
        "data_quality_status": "complete"
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 20
  },
  "message": ""
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["query", "health"],
      "msg": "String should match pattern '^(|healthy|offline|partial|unknown|empty|unmonitored)$'",
      "type": "string_pattern_mismatch"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共参数校验与鉴权错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取机柜全局统计信息（`GET /api/racks/stats`）

### 1. 接口描述
- **功能说明**：聚合统计当前用户授权范围内全部机柜的总数、已上架物理/逻辑设备数、总 U 位与已用 U 位、总功耗容量与已用功耗及异常上架计数。
- **鉴权与权限**：需 `Viewer` 及以上角色；按 `rack` 资源的 `view` 范围统计。
- **限额与约束**：结果启用 `rack_page` 读缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/racks/stats`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.total_racks` | `integer` | 机柜总数 |
| `data.total_devices` | `integer` | 机柜上架记录总数（含各堆叠成员） |
| `data.physical_asset_count` | `integer` | 物理上架设备数（同 `total_devices`） |
| `data.logical_device_count` | `integer` | 按 `asset_id` 去重后的逻辑设备数 |
| `data.total_u` | `integer` | 总 U 位容量 |
| `data.used_u` | `integer` | 已占用 U 位数（前/后并集去重） |
| `data.utilization` | `number` | U 位利用率百分比（保留 1 位小数，`total_u=0` 时为 `0`） |
| `data.total_power_capacity_watts` | `integer` | 总额定供电容量（W） |
| `data.total_power_used_watts` | `integer` | 已统计额定设备功耗总和（W） |
| `data.known_power_device_count` | `integer` | 具备有效正功耗记录的上架设备数 |
| `data.power_utilization_pct` | `number \| null` | 功耗利用率百分比（总容量为 0 时为 `null`） |
| `data.total_non_u_devices` | `integer` | 非标准 U 位安装设备数 |
| `data.total_unknown_placements` | `integer` | 未知安装方式（`mount_kind=unknown`）设备数 |
| `data.total_invalid_placements` | `integer` | 几何或位置非法的上架记录数 |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/racks/stats" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/racks/stats")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "total_racks": 24,
    "total_devices": 148,
    "physical_asset_count": 148,
    "logical_device_count": 140,
    "total_u": 1008,
    "used_u": 412,
    "utilization": 40.9,
    "total_power_capacity_watts": 192000,
    "total_power_used_watts": 54600,
    "known_power_device_count": 132,
    "power_utilization_pct": 28.4,
    "total_non_u_devices": 4,
    "total_unknown_placements": 0,
    "total_invalid_placements": 1
  },
  "message": ""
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

## 查询机柜型号列表（`GET /api/rack-types`）

### 1. 接口描述
- **功能说明**：获取全局共享的机柜型号（RackType）标准规格目录，按名称升序返回。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：目录跨租户/站点共享，启用 `rack_page` 读缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/rack-types`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object[]` | 机柜型号列表，每项含 `id`、`name`、`vendor`、`model`、`total_u`、`width_mm`、`depth_mm`、`max_weight_kg`、`power_capacity_watts`、`allow_front_rear_mount`、`mount_policy`、`description`、`created_at`、`updated_at` |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/rack-types" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/rack-types")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "rt_42u_600x1000",
      "name": "标准42U网络机柜",
      "vendor": "APC",
      "model": "AR3100",
      "total_u": 42,
      "width_mm": 600,
      "depth_mm": 1000,
      "max_weight_kg": 1360,
      "power_capacity_watts": 8000,
      "allow_front_rear_mount": 1,
      "mount_policy": "front_rear",
      "description": "标准深度网络机柜",
      "created_at": "2026-09-01T00:00:00+00:00",
      "updated_at": "2026-09-01T00:00:00+00:00"
    }
  ],
  "message": ""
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

## 查询单个机柜型号详情（`GET /api/rack-types/{rack_type_id}`）

### 1. 接口描述
- **功能说明**：按机柜型号 ID 获取单个机柜型号规格详情。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/rack-types/{rack_type_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_type_id` | Path | 是 | `string` | 机柜型号 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 机柜型号详情对象（字段同 `GET /api/rack-types` 列表项） |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/rack-types/rt_42u_600x1000" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/rack-types/rt_42u_600x1000")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rt_42u_600x1000",
    "name": "标准42U网络机柜",
    "vendor": "APC",
    "model": "AR3100",
    "total_u": 42,
    "width_mm": 600,
    "depth_mm": 1000,
    "max_weight_kg": 1360,
    "power_capacity_watts": 8000,
    "allow_front_rear_mount": 1,
    "mount_policy": "front_rear",
    "description": "标准深度网络机柜"
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Rack type not found: rt_missing"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_TYPE_NOT_FOUND`（`detail` 字符串） | 指定机柜型号不存在 |

---

## 创建机柜型号（`POST /api/rack-types`）

### 1. 接口描述
- **功能说明**：在全局共享目录中新增一个机柜型号模板。
- **鉴权与权限**：需 `Operator` 及以上角色，且必须通过 `enforce_catalog_write` 校验（仅全局管理员或无租户/站点范围限制的全局 `rack` 操作员允许修改共享目录）。
- **限额与约束**：当 `mount_policy` 为 `front_only` 时，服务端自动强制 `allow_front_rear_mount = false`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/rack-types`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 型号名称，1–64 字符 |
| `vendor` | Body | 否 | `string` | 厂商名称，默认 `""` |
| `model` | Body | 否 | `string` | 具体型号，默认 `""` |
| `total_u` | Body | 否 | `integer` | 总 U 高，范围 `1..60`，默认 `42` |
| `width_mm` | Body | 否 | `integer` | 宽度（mm），默认 `600` |
| `depth_mm` | Body | 否 | `integer` | 深度（mm），默认 `1000` |
| `max_weight_kg` | Body | 否 | `integer` | 最大承重（kg），默认 `0` |
| `power_capacity_watts` | Body | 否 | `integer` | 额定供电容量（W），默认 `0` |
| `allow_front_rear_mount` | Body | 否 | `boolean` | 是否允许前后独立安装，默认 `true` |
| `mount_policy` | Body | 否 | `string` | 安装策略：`front_only` / `front_rear` / `full_depth`，默认 `front_rear` |
| `description` | Body | 否 | `string` | 描述说明，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 新创建的机柜型号对象 |
| `message` | `string` | 固定为 `"Rack type created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/rack-types" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "47U高密服务器机柜",
    "vendor": "Vertiv",
    "model": "VR3357",
    "total_u": 47,
    "width_mm": 800,
    "depth_mm": 1200,
    "power_capacity_watts": 12000,
    "mount_policy": "front_rear"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/rack-types",
    json_body={
        "name": "47U高密服务器机柜",
        "vendor": "Vertiv",
        "model": "VR3357",
        "total_u": 47,
        "width_mm": 800,
        "depth_mm": 1200,
        "power_capacity_watts": 12000,
        "mount_policy": "front_rear",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rt_01j901",
    "name": "47U高密服务器机柜",
    "vendor": "Vertiv",
    "model": "VR3357",
    "total_u": 47,
    "width_mm": 800,
    "depth_mm": 1200,
    "max_weight_kg": 0,
    "power_capacity_watts": 12000,
    "allow_front_rear_mount": 1,
    "mount_policy": "front_rear",
    "description": ""
  },
  "message": "Rack type created"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "CATALOG_WRITE_FORBIDDEN",
    "message": "Only global administrators or unscoped global rack operators may modify shared rack/device type catalogs"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `CATALOG_WRITE_FORBIDDEN` | 当前用户受租户或站点范围限制，禁止修改全局共享目录 |
| `500` | `RACK_INTERNAL_ERROR` | 服务端持久化失败 |

---

## 更新机柜型号（`PUT /api/rack-types/{rack_type_id}`）

### 1. 接口描述
- **功能说明**：更新指定机柜型号的规格字段（仅更新请求体中显式传入且非 `null` 的字段）。
- **鉴权与权限**：需 `Operator` 及以上角色，且必须通过 `enforce_catalog_write` 全局目录写权限校验。
- **限额与约束**：将 `mount_policy` 更新为 `front_only` 时自动将 `allow_front_rear_mount` 置为 `0`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/rack-types/{rack_type_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_type_id` | Path | 是 | `string` | 机柜型号 ID |
| `name` | Body | 否 | `string \| null` | 型号名称 |
| `vendor` | Body | 否 | `string \| null` | 厂商名称 |
| `model` | Body | 否 | `string \| null` | 型号 |
| `total_u` | Body | 否 | `integer \| null` | 总 U 高 |
| `width_mm` | Body | 否 | `integer \| null` | 宽度（mm） |
| `depth_mm` | Body | 否 | `integer \| null` | 深度（mm） |
| `max_weight_kg` | Body | 否 | `integer \| null` | 最大承重（kg） |
| `power_capacity_watts` | Body | 否 | `integer \| null` | 额定供电容量（W） |
| `allow_front_rear_mount` | Body | 否 | `boolean \| null` | 是否允许前后独立安装 |
| `mount_policy` | Body | 否 | `string \| null` | 安装策略：`front_only` / `front_rear` / `full_depth` |
| `description` | Body | 否 | `string \| null` | 描述说明 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 更新后的机柜型号对象 |
| `message` | `string` | 固定为 `"Rack type updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/rack-types/rt_01j901" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "power_capacity_watts": 15000,
    "description": "升级双路 PDU 配电规格"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/rack-types/rt_01j901",
    json_body={"power_capacity_watts": 15000, "description": "升级双路 PDU 配电规格"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rt_01j901",
    "name": "47U高密服务器机柜",
    "power_capacity_watts": 15000,
    "description": "升级双路 PDU 配电规格"
  },
  "message": "Rack type updated"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "RACK_TYPE_NOT_FOUND",
    "message": "Rack type not found: rt_missing"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `CATALOG_WRITE_FORBIDDEN` | 无全局共享目录修改权限 |
| `404` | `RACK_TYPE_NOT_FOUND` | 机柜型号不存在 |

---

## 删除机柜型号（`DELETE /api/rack-types/{rack_type_id}`）

### 1. 接口描述
- **功能说明**：删除指定的机柜型号；若仍有任何机柜引用该型号则拒绝删除。
- **鉴权与权限**：需 `Administrator` 角色。
- **限额与约束**：删除前校验是否存在引用该型号的机柜，存在则返回 `409 RESOURCE_IN_USE`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/rack-types/{rack_type_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_type_id` | Path | 是 | `string` | 机柜型号 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object \| null` | 固定为 `null` |
| `message` | `string` | 固定为 `"Rack type deleted"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/rack-types/rt_01j901" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/rack-types/rt_01j901")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": null,
  "message": "Rack type deleted"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "RESOURCE_IN_USE",
    "message": "Cannot delete rack type: one or more racks are using it."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_TYPE_NOT_FOUND` | 机柜型号不存在 |
| `409` | `RESOURCE_IN_USE` | 仍有至少一个机柜正在使用该型号 |

---

## 校验机柜 U 位可用性（`GET /api/racks/validate-u`）

### 1. 接口描述
- **功能说明**：无副作用快速校验指定机柜的目标 U 位区间（`start_u` + `u_height`）及前后安装面是否存在越界、策略禁止或 U 位冲突；常用于资产表单即时校验。
- **鉴权与权限**：需 `Viewer` 及以上角色，且必须对目标机柜具备 `view` 权限。
- **限额与约束**：若通过 `rack` 名称引用命中多个同名机柜则返回 `409 RACK_NOT_UNIQUE`（应补充 `site_id` 或改传 `rack_id`）；未查到机柜或校验不通过时 HTTP 返回 `200` 且 `success=false`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/racks/validate-u`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `start_u` | Query | 是 | `integer` | 起始 U 位 |
| `u_height` | Query | 是 | `integer` | 设备占用 U 高 |
| `rack` | Query | 否 | `string` | 机柜名称或 `rack_code`（与 `rack_id` 至少提供其一），默认 `""` |
| `rack_id` | Query | 否 | `string` | 机柜 ID（优先于 `rack`），默认 `""` |
| `site_id` | Query | 否 | `string` | 可选站点 ID，用于消歧同名机柜，默认 `""` |
| `exclude_asset_id` | Query | 否 | `string` | 排除自身资产 ID（编辑已有单机上架位置时传入），默认 `""` |
| `position` | Query | 否 | `string` | 安装朝向：`front` / `rear` / `full_depth` / `left_side` / `right_side` / `unknown`，默认 `front` |
| `mount_kind` | Query | 否 | `string` | 安装类型：`u_mount` / `zero_u` / `side_mount` / `floor` / `unknown`，默认 `u_mount` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | U 位是否可用 |
| `reason` | `string` | 不可用原因（分号拼接）；可用时为 `""` |
| `warnings` | `string[]` | 非阻断性告警提示（机柜不存在时可能省略该字段） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/racks/validate-u?rack_id=rack_01j9a01&start_u=10&u_height=2&position=front" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/racks/validate-u",
    params={
        "rack_id": "rack_01j9a01",
        "start_u": "10",
        "u_height": "2",
        "position": "front",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "reason": "",
  "warnings": []
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "RACK_NOT_UNIQUE",
    "message": "Rack name matches more than one rack; use rack_id or rack_code",
    "details": {
      "reference": "A-01",
      "rack_ids": ["rack_01j9a01", "rack_01j9b01"]
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `409` | `RACK_NOT_UNIQUE` | `rack` 名称匹配到多个机柜，需传入 `site_id`、`rack_code` 或 `rack_id` |

---

## 批量获取机柜设备轻量索引（`GET /api/racks/device-index`）

### 1. 接口描述
- **功能说明**：按逗号分隔的机柜 ID 列表批量返回各机柜内设备的轻量索引（名称、资产 ID、序列号、主机名与堆叠成员信息），用于机房视图快速搜索与高亮。
- **鉴权与权限**：需 `Viewer` 及以上角色；自动过滤掉超出当前用户授权站点/租户范围的 `rack_id`。
- **限额与约束**：`rack_ids` 字符串最大 4000 字符；服务端去重排序后最多处理前 **100** 个 `rack_id`；启用 `rack_page` 读缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/racks/device-index`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_ids` | Query | 否 | `string` | 逗号分隔的机柜 ID 列表（最多取 100 个），最大 4000 字符，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 以 `rack_id` 为键的映射对象，值为该机柜设备索引数组，每项含 `id`、`name`、`asset_id`、`serial_number`、`physical_hostname`、`network_device_id`、`network_hostname`、`stack_member_id`、`stack_member_number`、`stack_member_role`、`stack_member_sn`、`stack_member_tag`、`stack_member_presence`、`stack_peer_count` |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/racks/device-index?rack_ids=rack_01j9a01,rack_01j9a02" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/racks/device-index",
    params={"rack_ids": "rack_01j9a01,rack_01j9a02"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "rack_01j9a01": [
      {
        "id": "rd_01",
        "name": "sh-dc1-core-sw01",
        "asset_id": "ast_01",
        "serial_number": "2102351GTR000001",
        "physical_hostname": "sh-dc1-core-sw01",
        "network_device_id": "dev_01",
        "network_hostname": "sh-dc1-core-sw01",
        "stack_member_id": null,
        "stack_member_number": null,
        "stack_member_role": null,
        "stack_member_sn": null,
        "stack_member_tag": null,
        "stack_member_presence": null,
        "stack_peer_count": 0
      }
    ],
    "rack_01j9a02": []
  },
  "message": ""
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["query", "rack_ids"],
      "msg": "String should have at most 4000 characters",
      "type": "string_too_long"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 批量获取机柜布局（`POST /api/racks/layouts/batch`）

### 1. 接口描述
- **功能说明**：单次请求批量获取多台机柜的 U 位布局、设备列表、占用率与数据质量摘要（O(1) SQL 往返），用于多机柜机房总览与 3D 场景渲染。
- **鉴权与权限**：需 `Viewer` 及以上角色；自动剔除无权查看的机柜 ID。
- **限额与约束**：`rack_ids` 最多 100 个；`include_ports=true` 仅在具备 `monitoring` 许可证模块时补充物理端口画像；启用 `rack_page` 读缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/racks/layouts/batch`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_ids` | Body | 否 | `string[]` | 机柜 ID 列表，最多 100 项，默认 `[]` |
| `include_ports` | Body | 否 | `boolean` | 是否附加 CMDB+SNMP 物理端口画像，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 以 `rack_id` 为键的机柜布局映射，每项包含机柜字段、`devices`（`object[]`）、`occupancy`（`object`：`front`、`rear`、`used_u`、`available_u`）、`data_quality`（`object`）、`meta`（`object`）、`front_used`、`rear_used`、`total_used`、`available_u`、`power_used_watts`、`power_capacity_watts`、`power_utilization_pct`、`monitoring_enabled` |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/racks/layouts/batch" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "rack_ids": ["rack_01j9a01"],
    "include_ports": false
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/racks/layouts/batch",
    json_body={
        "rack_ids": ["rack_01j9a01"],
        "include_ports": False,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "rack_01j9a01": {
      "id": "rack_01j9a01",
      "name": "A-01",
      "total_u": 42,
      "devices": [],
      "occupancy": { "front": [], "rear": [], "used_u": 0, "available_u": 42 },
      "data_quality": { "non_u_device_count": 0, "unknown_placement_device_count": 0, "invalid_device_count": 0, "status": "complete" },
      "meta": { "schema_version": "rack-layout-v1", "layout_revision": 1, "generated_at": "2026-12-29T06:00:00+00:00" },
      "monitoring_enabled": true
    }
  },
  "message": ""
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["body", "rack_ids"],
      "msg": "List should have at most 100 items after validation",
      "type": "too_long"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 搜索机柜上架设备（`GET /api/racks/placements/search`）

### 1. 接口描述
- **功能说明**：跨机柜检索已上架设备及堆叠成员（支持设备名、资产标签、管理 IP、主机名、序列号、机柜名及堆叠成员编号如 `m1`/`#1`）。
- **鉴权与权限**：需 `Viewer` 及以上角色；受 `rack` 资源的 `view` 范围隔离。
- **限额与约束**：`limit` 范围 `1..500`，默认 `100`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/racks/placements/search`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 搜索关键词，最大 200 字符，默认 `""` |
| `keyword` | Query | 否 | `string` | 兼容别名（OpenAPI Schema 隐藏，当 `q` 为空时生效），最大 200 字符，默认 `""` |
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤，最大 128 字符，默认 `""` |
| `asset_id` | Query | 否 | `string` | 按资产 ID 精确过滤，最大 128 字符，默认 `""` |
| `limit` | Query | 否 | `integer` | 最大返回条数，范围 `1..500`，默认 `100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object[]` | 上架记录搜索结果数组，每项含 `id`、`placement_id`、`name`、`rack_id`、`rack_name`、`site_id`、`site_name`、`start_u`（`integer \| null`）、`height_u`（`integer \| null`）、`position`、`mount_kind`、`asset_id`、`network_ip`、`network_hostname`、`serial_number`、`stack_member_id`（`string \| null`）、`stack_member_number`（`integer \| null`）、`stack_member_role`（`string \| null`）、`stack_member_sn`（`string \| null`）、`stack_member_tag`（`string \| null`）、`stack_member_presence`（`string \| null`）、`stack_peer_count`（`integer`） |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/racks/placements/search?q=198.51.100.11&limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/racks/placements/search",
    params={"q": "198.51.100.11", "limit": "20"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "rd_01",
      "placement_id": "rd_01",
      "name": "sh-dc1-core-sw01",
      "rack_id": "rack_01j9a01",
      "rack_name": "A-01",
      "site_id": "site_dc1",
      "site_name": "上海一区机房",
      "start_u": 40,
      "height_u": 1,
      "position": "front",
      "mount_kind": "u_mount",
      "asset_id": "ast_01",
      "network_ip": "198.51.100.11",
      "network_hostname": "sh-dc1-core-sw01",
      "serial_number": "2102351GTR000001",
      "stack_member_id": null,
      "stack_peer_count": 0
    }
  ],
  "message": ""
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["query", "limit"],
      "msg": "Input should be less than or equal to 500",
      "type": "less_than_equal"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询单个机柜详情（`GET /api/racks/{rack_id}`）

### 1. 接口描述
- **功能说明**：按机柜 ID 获取单个机柜的完整基础属性（不含已上架设备清单，设备清单请调用 `/layout` 或 `/devices`）。
- **鉴权与权限**：需 `Viewer` 及以上角色，且对目标机柜具有 `view` 范围权限。
- **限额与约束**：机柜不存在返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/racks/{rack_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_id` | Path | 是 | `string` | 机柜 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 机柜完整对象（字段同 `GET /api/racks` 列表项） |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/racks/rack_01j9a01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/racks/rack_01j9a01")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rack_01j9a01",
    "site_id": "site_dc1",
    "site_code": "DC-SH-01",
    "site_name": "上海一区机房",
    "rack_code": "RACK_A01",
    "name": "A-01",
    "total_u": 42,
    "power_capacity_watts": 8000,
    "status": "active",
    "mount_policy": "front_rear",
    "layout_revision": 3
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Rack not found: rack_missing"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_NOT_FOUND`（`detail` 字符串） | 指定机柜不存在 |

---

## 查询单个机柜的数据质量问题（`GET /api/racks/{rack_id}/quality-issues`）

### 1. 接口描述
- **功能说明**：分页查询指定机柜（含机柜本身、其下 `rack_device` 及关联 `physical_asset`）的数据质量问题及汇总统计。
- **鉴权与权限**：需 `Viewer` 及以上角色，且对目标机柜具备 `view` 权限。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..500`（默认 `100`）；`status` 仅支持 `open`、`resolved`、`all`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/racks/{rack_id}/quality-issues`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_id` | Path | 是 | `string` | 机柜 ID |
| `status` | Query | 否 | `string` | 问题状态过滤：`open` / `resolved` / `all`，默认 `open` |
| `issue_code` | Query | 否 | `string` | 问题代码过滤（如 `U_CONFLICT`、`U_OVERFLOW`、`POWER_FIELD_CONFLICT`），最大 64 字符，默认 `""` |
| `page` | Query | 否 | `integer` | 页码，最小 `1`，默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..500`，默认 `100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.items` | `object[]` | 问题记录列表，每项含 `id`、`entity_type`、`entity_id`、`issue_code`、`severity`、`details`（`object`）、`status`、`detected_at`、`resolved_at`（`string \| null`）、`resolved_by`（`string \| null`）、`resolution_note`（`string \| null`） |
| `data.total` | `integer` | 匹配总条数 |
| `data.page` | `integer` | 当前页码 |
| `data.page_size` | `integer` | 每页条数 |
| `data.summary` | `object` | 该机柜汇总统计：`total`（`integer`）、`open`（`integer`）、`by_code`（`object`）、`by_severity`（`object`） |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/racks/rack_01j9a01/quality-issues?status=open&page=1&page_size=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/racks/rack_01j9a01/quality-issues",
    params={"status": "open", "page": "1", "page_size": "50"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": "qi_01",
        "entity_type": "rack",
        "entity_id": "rack_01j9a01",
        "issue_code": "POWER_FIELD_CONFLICT",
        "severity": "error",
        "details": { "power_capacity_watts": 8000, "power_capacity_w": 5000, "effective_source": "power_capacity_watts" },
        "status": "open",
        "detected_at": "2026-12-28T10:00:00+00:00",
        "resolved_at": null,
        "resolved_by": null,
        "resolution_note": null
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 50,
    "summary": {
      "total": 1,
      "open": 1,
      "by_code": { "POWER_FIELD_CONFLICT": 1 },
      "by_severity": { "error": 1 }
    }
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Rack not found: rack_missing"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_NOT_FOUND`（`detail` 字符串） | 指定机柜不存在 |

---

## 审计单个机柜数据质量（`POST /api/racks/{rack_id}/quality-issues/audit`）

### 1. 接口描述
- **功能说明**：立即对单个机柜及其内部所有上架设备与资产投影执行完整性审计，幂等写入/更新 `rack_data_quality_issues` 表并返回本次检出结果。
- **鉴权与权限**：需 `Operator` 及以上角色，且对目标机柜具备 `update` 权限。
- **限额与约束**：审计完成后自动失效 `rack_page` 读缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/racks/{rack_id}/quality-issues/audit`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_id` | Path | 是 | `string` | 机柜 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.rack_id` | `string` | 机柜 ID |
| `data.checked_devices` | `integer` | 已巡检的上架设备数 |
| `data.issues_detected` | `integer` | 本次检出并写入/更新的问题数 |
| `data.issues` | `object[]` | 本次检出的问题详情列表 |
| `data.summary` | `object` | 该机柜问题汇总（`total`、`open`、`by_code`、`by_severity`） |
| `message` | `string` | 固定为 `"Rack data quality audit completed"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/racks/rack_01j9a01/quality-issues/audit" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/racks/rack_01j9a01/quality-issues/audit")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "rack_id": "rack_01j9a01",
    "checked_devices": 6,
    "issues_detected": 0,
    "issues": [],
    "summary": { "total": 0, "open": 0, "by_code": {}, "by_severity": {} }
  },
  "message": "Rack data quality audit completed"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Rack not found: rack_missing"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_NOT_FOUND`（`detail` 字符串） | 指定机柜不存在 |

---

## 全局或按机柜触发数据质量审计（`POST /api/rack-data-quality/audit`）

### 1. 接口描述
- **功能说明**：对指定机柜（传入 `rack_id`）或当前用户可写范围内的全部机柜执行批量数据质量审计并持久化问题记录。
- **鉴权与权限**：需 `Operator` 及以上角色；传 `rack_id` 时校验该机柜 `update` 权限，未传时按用户 `rack` 资源的 `update` 范围枚举机柜集合。
- **限额与约束**：审计完成后失效 `rack_page` 缓存；无权或可见范围为空时安全返回 0 检出结果。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/rack-data-quality/audit`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_id` | Query | 否 | `string` | 可选单个机柜 ID；为空时审计当前用户授权范围内的全部机柜，最大 128 字符，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.mode` | `string` | 审计模式，固定为 `"audit"` |
| `data.racks_checked` | `integer` | 已审计机柜数 |
| `data.rack_devices_checked` | `integer` | 已审计上架设备数 |
| `data.physical_assets_checked` | `integer` | 已审计物理资产数 |
| `data.issues_detected` | `integer` | 本次检出问题总数 |
| `data.by_code` | `object` | 按问题代码分组计数 |
| `data.by_entity_type` | `object` | 按实体类型（`rack` / `rack_device` / `physical_asset`）分组计数 |
| `data.issues` | `object[]` | 问题详情列表 |
| `data.summary` | `object` | 范围内问题汇总 |
| `message` | `string` | 固定为 `"Rack data quality audit completed"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/rack-data-quality/audit?rack_id=rack_01j9a01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/rack-data-quality/audit", params={"rack_id": "rack_01j9a01"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "mode": "audit",
    "racks_checked": 1,
    "rack_devices_checked": 6,
    "physical_assets_checked": 6,
    "issues_detected": 0,
    "by_code": {},
    "by_entity_type": {},
    "issues": [],
    "summary": { "total": 0, "open": 0, "by_code": {}, "by_severity": {} }
  },
  "message": "Rack data quality audit completed"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "RACK_NOT_FOUND",
    "message": "Rack not found: rack_missing"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_NOT_FOUND` | 传入的 `rack_id` 不存在 |

---

## 全局查询机柜数据质量问题列表（`GET /api/rack-data-quality/issues`）

### 1. 接口描述
- **功能说明**：分页查询当前用户授权范围内（或指定 `rack_id` 下）的所有机柜数据质量问题及聚合汇总，支持按状态、问题码、实体类型与严重级别筛选。
- **鉴权与权限**：需 `Viewer` 及以上角色；传 `rack_id` 时校验单机柜 `view` 权限，否则按用户租户/站点 `rack` 可见范围过滤。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..500`（默认 `100`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/rack-data-quality/issues`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_id` | Query | 否 | `string` | 按机柜 ID 过滤，最大 128 字符，默认 `""` |
| `status` | Query | 否 | `string` | 状态过滤：`open` / `resolved` / `all`，默认 `open` |
| `issue_code` | Query | 否 | `string` | 问题码过滤（如 `U_CONFLICT`、`SITE_SCOPE_MISSING`），最大 64 字符，默认 `""` |
| `entity_type` | Query | 否 | `string` | 实体类型过滤（`rack` / `rack_device` / `physical_asset`），最大 64 字符，默认 `""` |
| `severity` | Query | 否 | `string` | 严重级别过滤：`""` / `info` / `warning` / `error` / `critical`，默认 `""` |
| `page` | Query | 否 | `integer` | 页码，最小 `1`，默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..500`，默认 `100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.items` | `object[]` | 问题列表（字段同 `GET /api/racks/{rack_id}/quality-issues`） |
| `data.total` | `integer` | 匹配总数 |
| `data.page` | `integer` | 当前页码 |
| `data.page_size` | `integer` | 每页条数 |
| `data.summary` | `object` | 范围内问题汇总（`total`、`open`、`by_code`、`by_severity`） |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/rack-data-quality/issues?status=open&severity=error&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/rack-data-quality/issues",
    params={
        "status": "open",
        "severity": "error",
        "page": "1",
        "page_size": "20",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "items": [],
    "total": 0,
    "page": 1,
    "page_size": 20,
    "summary": { "total": 0, "open": 0, "by_code": {}, "by_severity": {} }
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "RACK_NOT_FOUND",
    "message": "Rack not found: rack_missing"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_NOT_FOUND` | 传入的 `rack_id` 不存在 |

---

## 标记机柜数据质量问题已解决（`PUT /api/rack-data-quality/issues/{issue_id}/resolve`）

### 1. 接口描述
- **功能说明**：将指定的机柜数据质量问题状态更新为 `resolved`，并记录处理人与处理备注。
- **鉴权与权限**：需 `Operator` 及以上角色；服务端根据问题的 `entity_type`（`rack` / `rack_device` / `physical_asset`）反查归属机柜并校验该机柜的 `update` 权限。
- **限额与约束**：若问题无法解析关联机柜返回 `422 RACK_SCOPE_UNRESOLVED`；解决后自动失效 `rack_page` 缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/rack-data-quality/issues/{issue_id}/resolve`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `issue_id` | Path | 是 | `string` | 数据质量问题 ID |
| `resolution_note` | Body | 否 | `string` | 解决说明备注，最大 2000 字符，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 更新后的问题对象（`status` 为 `"resolved"`，含 `resolved_at`、`resolved_by`、`resolution_note`） |
| `message` | `string` | 固定为 `"Rack data quality issue resolved"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/rack-data-quality/issues/qi_01/resolve" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "resolution_note": "已统一机柜额定供电容量字段为 8000W"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/rack-data-quality/issues/qi_01/resolve",
    json_body={"resolution_note": "已统一机柜额定供电容量字段为 8000W"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "qi_01",
    "entity_type": "rack",
    "entity_id": "rack_01j9a01",
    "issue_code": "POWER_FIELD_CONFLICT",
    "severity": "error",
    "status": "resolved",
    "resolved_at": "2026-12-29T06:10:00+00:00",
    "resolved_by": "ops_admin",
    "resolution_note": "已统一机柜额定供电容量字段为 8000W"
  },
  "message": "Rack data quality issue resolved"
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "RACK_SCOPE_UNRESOLVED",
    "message": "Quality issue is not linked to a rack"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_NOT_FOUND`（`detail` 字符串） | 问题不存在或关联机柜不存在 |
| `422` | `RACK_SCOPE_UNRESOLVED` | 该质量问题的实体类型未绑定到任何机柜 |

---

## 获取单个机柜详细 U 位布局（`GET /api/racks/{rack_id}/layout`）

### 1. 接口描述
- **功能说明**：获取单个机柜的完整前/后 U 位布局、上架设备清单（含 3D 视觉资产解析与可选物理端口画像）、U 位占用数组、功耗统计与数据质量状态。
- **鉴权与权限**：需 `Viewer` 及以上角色，且对目标机柜具有 `view` 权限。
- **限额与约束**：按 `layout_revision` 与参数组合缓存；`compact=true` 时省略冗余的 `data.placements` 别名字段以减小响应体积；`include_ports=true` 仅在具备 `monitoring` 许可证时返回端口画像。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/racks/{rack_id}/layout`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_id` | Path | 是 | `string` | 机柜 ID |
| `include_ports` | Query | 否 | `boolean` | 是否包含 CMDB+SNMP 物理端口画像，默认 `true` |
| `compact` | Query | 否 | `boolean` | 为 `true` 时省略与 `devices` 重复的 `placements` 别名，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 机柜完整布局对象，含基础机柜字段、`devices`（`object[]`）、`placements`（`object[]`，仅 `compact=false` 时存在）、`occupancy`（`object`）、`data_quality`（`object`）、`meta`（`object`）、`front_used`、`rear_used`、`total_used`、`available_u`、`power_used_watts`、`power_capacity_watts`、`power_utilization_pct`（`number \| null`）、`non_u_device_count`、`unknown_placement_device_count`、`invalid_device_count`、`monitoring_enabled`（`boolean`） |
| `message` | `string` | 提示信息 |
| `meta` | `object` | 顶层元信息：`schema_version`（`"rack-layout-v1"`）、`layout_revision`（`integer`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/racks/rack_01j9a01/layout?include_ports=true&compact=true" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/racks/rack_01j9a01/layout",
    params={"include_ports": "true", "compact": "true"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rack_01j9a01",
    "name": "A-01",
    "total_u": 42,
    "devices": [
      {
        "id": "rd_01",
        "name": "sh-dc1-core-sw01",
        "start_u": 40,
        "height_u": 1,
        "position": "front",
        "mount_kind": "u_mount",
        "resolved_asset_key": "h3c_s6850_1u",
        "asset_fidelity": "exact"
      }
    ],
    "occupancy": { "front": [40], "rear": [], "used_u": 1, "available_u": 41 },
    "data_quality": { "non_u_device_count": 0, "unknown_placement_device_count": 0, "invalid_device_count": 0, "status": "complete" },
    "front_used": 1,
    "rear_used": 0,
    "total_used": 1,
    "available_u": 41,
    "power_used_watts": 320,
    "power_capacity_watts": 8000,
    "power_utilization_pct": 4.0,
    "monitoring_enabled": true
  },
  "message": "",
  "meta": {
    "schema_version": "rack-layout-v1",
    "layout_revision": 3
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Rack not found: rack_missing"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_NOT_FOUND`（`detail` 字符串） | 指定机柜不存在 |

---

## 创建单个机柜（`POST /api/racks`）

### 1. 接口描述
- **功能说明**：在指定站点（及可选空间位置节点、机柜型号）下创建一个新机柜，并自动同步供电容量镜像字段与位置投影字段（`floor`、`room`）。
- **鉴权与权限**：需 `Operator` 及以上角色，且对目标站点具备 `rack` 资源的 `create` 权限；受许可证 `max_racks` 配额限制。
- **限额与约束**：同一站点下机柜 `name` 唯一，全局 `rack_code` 唯一；同时传 `power_capacity_watts` 与 `power_capacity_w` 时优先取显式传入字段并在底层强制一致；当未传 `site_id`/`datacenter` 且系统仅存在唯一一个 `active` 站点时自动回退至该站点。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/racks`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 机柜名称，1–64 字符 |
| `site_id` | Body | 否 | `string \| null` | 所属站点 ID（未传时尝试按 `datacenter` 或唯一活跃站点解析） |
| `datacenter` | Body | 否 | `string` | 兼容历史站点标签（名称或编码），默认 `""` |
| `location_id` | Body | 否 | `string \| null` | 绑定的空间位置节点 ID（须属于同一站点；绑定后自动覆盖投影 `floor`/`room`） |
| `floor` | Body | 否 | `string` | 楼层名称，默认 `""` |
| `room` | Body | 否 | `string` | 房间名称，默认 `""` |
| `row` | Body | 否 | `string` | 列（排）标识，默认 `""` |
| `total_u` | Body | 否 | `integer` | 总 U 高，范围 `1..60`，默认 `42` |
| `status` | Body | 否 | `string` | 状态：`active` / `planned` / `decommissioned`，默认 `active` |
| `power_capacity_watts` | Body | 否 | `integer` | 额定供电容量（W），范围 `0..1000000`，默认 `0` |
| `power_capacity_w` | Body | 否 | `integer \| null` | 兼容历史供电容量字段（W），范围 `0..1000000`，默认 `5000` |
| `placement_strategy` | Body | 否 | `string` | U 位排布策略：`bottom_first` / `top_first`，默认 `bottom_first` |
| `rack_type_id` | Body | 否 | `string \| null` | 关联机柜型号 ID，默认 `""` |
| `width_mm` | Body | 否 | `integer \| null` | 宽度（mm），范围 `1..5000`，默认 `600` |
| `depth_mm` | Body | 否 | `integer \| null` | 深度（mm），范围 `1..5000`，默认 `1000` |
| `allow_front_rear_mount` | Body | 否 | `boolean \| null` | 是否允许前后独立安装，默认 `true` |
| `mount_policy` | Body | 否 | `string \| null` | 安装策略：`front_only` / `front_rear` / `full_depth` |
| `mount_form` | Body | 否 | `string \| null` | 安装形态：`floor_standing` / `wall_mount` / `pillar_mount` / `outdoor_cabinet` |
| `ip_rating` | Body | 否 | `string \| null` | 防护等级（如 `IP55`），默认 `""` |
| `rack_code` | Body | 否 | `string \| null` | 机柜编码（留空自动生成 `RACK_<12位十六进制>`） |
| `rack_name` | Body | 否 | `string \| null` | 机柜显示别名，默认同 `name` |
| `room_name` | Body | 否 | `string \| null` | 房间别名，默认同 `room` |
| `row_name` | Body | 否 | `string \| null` | 列别名，默认同 `row` |
| `used_u` | Body | 否 | `integer \| null` | 初始已用 U 位，默认 `0` |
| `available_u` | Body | 否 | `integer \| null` | 初始可用 U 位，默认 `42` |
| `current_power_w` | Body | 否 | `integer \| null` | 当前功耗（W），默认 `0` |
| `power_utilization` | Body | 否 | `number \| null` | 功耗利用率，默认 `0.0` |
| `max_weight_kg` | Body | 否 | `integer \| null` | 最大承重（kg），范围 `0..100000` |
| `current_weight_kg` | Body | 否 | `integer \| null` | 当前承重（kg），默认 `0` |
| `cooling_zone` | Body | 否 | `string \| null` | 制冷分区，默认 `""` |
| `description` | Body | 否 | `string` | 机柜描述，默认 `""` |
| `remarks` | Body | 否 | `string \| null` | 备注别名，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 新建机柜对象 |
| `message` | `string` | 固定为 `"Rack created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/racks" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "A-02",
    "site_id": "site_dc1",
    "location_id": "loc_room_01",
    "row": "A",
    "total_u": 42,
    "power_capacity_watts": 8000,
    "mount_policy": "front_rear"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/racks",
    json_body={
        "name": "A-02",
        "site_id": "site_dc1",
        "location_id": "loc_room_01",
        "row": "A",
        "total_u": 42,
        "power_capacity_watts": 8000,
        "mount_policy": "front_rear",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rack_01j9a02",
    "site_id": "site_dc1",
    "rack_code": "RACK_8F3A12BC90DE",
    "name": "A-02",
    "floor": "3F",
    "room": "核心机房A",
    "row": "A",
    "total_u": 42,
    "power_capacity_watts": 8000,
    "status": "active",
    "location_id": "loc_room_01",
    "layout_revision": 1
  },
  "message": "Rack created"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "RACK_NAME_CONFLICT",
    "message": "当前站点已存在同名机柜「A-02」，请更换机柜名称或直接编辑原机柜",
    "details": { "name": "A-02", "site_id": "site_dc1", "existing_rack_id": "rack_01j9a02" }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `SITE_NOT_FOUND` / `RACK_TYPE_NOT_FOUND` / `LOCATION_NOT_FOUND` | 关联站点、机柜型号或位置节点不存在 |
| `409` | `RACK_NAME_CONFLICT` | 同站点下已存在同名机柜 |
| `409` | `RACK_CODE_CONFLICT` | 机柜编码全局冲突 |
| `409` | `SITE_AMBIGUOUS` | `datacenter` 站点标签匹配到多个站点 |
| `422` | `LOCATION_SITE_MISMATCH` | `location_id` 不属于目标站点 |
| `422` | `POWER_FIELD_CONFLICT` | 供电容量字段值冲突 |
| `500` | `RACK_INTERNAL_ERROR` | 服务端持久化失败 |

---

## 批量创建机柜（`POST /api/racks/batch`）

### 1. 接口描述
- **功能说明**：在单个数据库事务内原子批量创建多个机柜；任意一行校验或入库失败将整体回滚，并在错误详情中返回失败行号（1-based `details.row`）。
- **鉴权与权限**：需 `Operator` 及以上角色，并对每行解析后的目标站点具备 `rack` 资源的 `create` 权限（同站点校验结果在本次批处理内复用缓存）；受许可证 `max_racks` 配额约束。
- **限额与约束**：请求体为 `RackCreate` 对象数组；创建成功后失效 `rack_page` 缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/racks/batch`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| Request Body | Body | 是 | `object[]` | 机柜创建对象数组，每项结构与 `POST /api/racks` 请求体（`RackCreate`）完全一致 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object[]` | 全部新建机柜对象数组 |
| `message` | `string` | 成功提示，格式为 `"成功导入 <N> 个机柜"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/racks/batch" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '[
    { "name": "B-01", "site_id": "site_dc1", "total_u": 42, "power_capacity_watts": 8000 },
    { "name": "B-02", "site_id": "site_dc1", "total_u": 42, "power_capacity_watts": 8000 }
  ]'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/racks/batch",
    json_body=[
        {
            "name": "B-01",
            "site_id": "site_dc1",
            "total_u": 42,
            "power_capacity_watts": 8000,
        },
        {
            "name": "B-02",
            "site_id": "site_dc1",
            "total_u": 42,
            "power_capacity_watts": 8000,
        },
    ],
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    { "id": "rack_01j9b01", "name": "B-01", "site_id": "site_dc1", "total_u": 42 },
    { "id": "rack_01j9b02", "name": "B-02", "site_id": "site_dc1", "total_u": 42 }
  ],
  "message": "成功导入 2 个机柜"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "RACK_NAME_CONFLICT",
    "message": "当前站点已存在同名机柜「B-02」，请更换机柜名称或直接编辑原机柜",
    "details": { "name": "B-02", "site_id": "site_dc1", "row": 2 }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `SITE_SCOPE_DENIED` | 某行目标站点超出用户可写站点范围（`details.row` 标明行号） |
| `409` | `RACK_NAME_CONFLICT` / `RACK_CODE_CONFLICT` / `SITE_AMBIGUOUS` | 名称/编码冲突或站点标签歧义 |
| `422` | `LOCATION_SITE_MISMATCH` / `POWER_FIELD_CONFLICT` | 位置跨站点或供电容量冲突 |
| `500` | `RACK_INTERNAL_ERROR` | 批处理事务失败并已回滚 |

---

## 按空间路径导入机柜（支持预检）（`POST /api/racks/import`）

### 1. 接口描述
- **功能说明**：面向表格/批量导入场景，按站点与 `building`/`floor`/`room`（或 `Building/Floor/Room` 斜杠路径、`location_id`）原子解析或自动创建空间位置树并导入机柜；支持 `dry_run=true` 事务预检（不落库）。
- **鉴权与权限**：需 `Operator` 及以上角色，且对所有涉及站点具备 `rack` 资源的 `create` 权限。
- **限额与约束**：导入前按站点 ID 升序加排他行锁（PostgreSQL `FOR UPDATE`）防止并发竞争；仅提供部分路径（未同时提供 `building`、`floor`、`room`）时仅匹配已有位置，不自动新建；所有错误均在 `details.row` 中返回源行号（优先取 `excel_row`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/racks/import`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `dry_run` | Body | 否 | `boolean` | 是否仅预检（执行全流程校验后回滚事务），默认 `true` |
| `racks` | Body | 是 | `object[]` | 导入行数组，每项继承 `RackCreate` 全部字段，并扩展 `building`（`string`，默认 `""`）与 `excel_row`（`integer \| null`，严格正整数 `>= 1`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object[]` | 导入行结果数组，每项含 `row`（`integer`）、`name`（`string`）、`site_name`（`string`）、`location_path`（`string`）、`created_spaces`（`string[]`，本次新建的空间路径） |
| `message` | `string` | 预检返回 `"Dry run validated <N> rack rows"`，正式导入返回 `"Imported <N> racks"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/racks/import" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "dry_run": true,
    "racks": [
      {
        "excel_row": 2,
        "name": "C-01",
        "site_id": "site_dc1",
        "building": "A栋",
        "floor": "3F",
        "room": "核心机房A",
        "total_u": 42
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/racks/import",
    json_body={
        "dry_run": True,
        "racks": [
            {
                "excel_row": 2,
                "name": "C-01",
                "site_id": "site_dc1",
                "building": "A栋",
                "floor": "3F",
                "room": "核心机房A",
                "total_u": 42,
            },
        ],
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "row": 2,
      "name": "C-01",
      "site_name": "上海一区机房",
      "location_path": "A栋 / 3F / 核心机房A",
      "created_spaces": []
    }
  ],
  "message": "Dry run validated 1 rack rows"
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "LOCATION_PATH_NOT_FOUND",
    "message": "A partial location path must resolve to an existing room or ancestor; provide building, floor, and room to create a new path",
    "details": { "site_id": "site_dc1", "building": "", "floor": "3F", "room": "未知机房", "row": 2 }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `SITE_NOT_FOUND` / `LOCATION_NOT_FOUND` | 站点或指定位置不存在 |
| `409` | `SITE_CHANGED_DURING_IMPORT` / `LOCATION_AMBIGUOUS` / `LOCATION_CYCLE_DETECTED` / `RACK_NAME_CONFLICT` / `RACK_CODE_CONFLICT` | 并发锁期间站点变更、位置歧义、层级成环或机柜名/编码冲突 |
| `422` | `VALIDATION_ERROR` / `SITE_LABEL_MISMATCH` / `INVALID_LOCATION_PATH` / `LOCATION_SITE_MISMATCH` / `RACK_LOCATION_NOT_ROOM` / `LOCATION_PATH_MISMATCH` / `LOCATION_PATH_NOT_FOUND` | 行结构非法、路径格式错误、非房间叶节点或部分路径未命中已有房间 |
| `500` | `RACK_INTERNAL_ERROR` | 导入事务异常回滚 |

---

## 更新单个机柜（`PUT /api/racks/{rack_id}`）

### 1. 接口描述
- **功能说明**：局部更新指定机柜的属性（仅修改请求体中显式传入的字段）；支持变更所属站点/位置节点、调整总 U 高并同步镜像字段、资产投影及平面图过期关联清理。
- **鉴权与权限**：需 `Operator` 及以上角色，且对原机柜具有 `update` 权限；若修改 `site_id` 或 `datacenter`，需同时对目标站点具备 `update` 权限。
- **限额与约束**：缩减 `total_u` 时若导致已上架设备越界则返回 `409 RACK_RESIZE_CONFLICT`；传 `location_id=""` 可解绑当前位置；修改 `total_u`/`width_mm`/`depth_mm`/`allow_front_rear_mount`/`mount_policy`/`rack_type_id` 会递增 `layout_revision`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/racks/{rack_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_id` | Path | 是 | `string` | 机柜 ID |
| `name` | Body | 否 | `string \| null` | 机柜名称（同步更新 `rack_name` 及关联资产/堆叠成员投影） |
| `site_id` | Body | 否 | `string \| null` | 目标站点 ID（若已绑定位置且跨站点须先解绑或同时传目标站点 `location_id`） |
| `datacenter` | Body | 否 | `string \| null` | 兼容历史站点标签 |
| `location_id` | Body | 否 | `string \| null` | 绑定新位置 ID，传 `""` 解绑位置 |
| `floor` | Body | 否 | `string \| null` | 楼层（绑定 `location_id` 时会被位置树投影覆盖） |
| `room` | Body | 否 | `string \| null` | 房间（绑定 `location_id` 时会被位置树投影覆盖） |
| `row` | Body | 否 | `string \| null` | 列标识 |
| `total_u` | Body | 否 | `integer \| null` | 总 U 高（`>= 1`，缩小不可使已有设备越界） |
| `status` | Body | 否 | `string \| null` | 机柜状态（`active` / `planned` / `decommissioned`） |
| `power_capacity_watts` | Body | 否 | `integer \| null` | 额定供电容量（W，`>= 0`） |
| `power_capacity_w` | Body | 否 | `integer \| null` | 兼容供电容量字段（W，同时传时须与 `power_capacity_watts` 一致） |
| `placement_strategy` | Body | 否 | `string \| null` | 排布策略：`bottom_first` / `top_first` |
| `rack_type_id` | Body | 否 | `string \| null` | 机柜型号 ID |
| `width_mm` | Body | 否 | `integer \| null` | 宽度（mm） |
| `depth_mm` | Body | 否 | `integer \| null` | 深度（mm） |
| `allow_front_rear_mount` | Body | 否 | `boolean \| null` | 是否允许前后独立安装 |
| `mount_policy` | Body | 否 | `string \| null` | 安装策略：`front_only` / `front_rear` / `full_depth` |
| `mount_form` | Body | 否 | `string \| null` | 安装形态：`floor_standing` / `wall_mount` / `pillar_mount` / `outdoor_cabinet` |
| `ip_rating` | Body | 否 | `string \| null` | 防护等级 |
| `rack_code` | Body | 否 | `string \| null` | 机柜编码 |
| `rack_name` | Body | 否 | `string \| null` | 机柜别名 |
| `room_name` | Body | 否 | `string \| null` | 房间别名 |
| `row_name` | Body | 否 | `string \| null` | 列别名 |
| `max_weight_kg` | Body | 否 | `integer \| null` | 最大承重（kg） |
| `cooling_zone` | Body | 否 | `string \| null` | 制冷分区 |
| `description` | Body | 否 | `string \| null` | 描述 |
| `remarks` | Body | 否 | `string \| null` | 备注别名 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 更新后的机柜对象 |
| `message` | `string` | 固定为 `"Rack updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/racks/rack_01j9a01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "power_capacity_watts": 10000,
    "cooling_zone": "冷通道A"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/racks/rack_01j9a01",
    json_body={"power_capacity_watts": 10000, "cooling_zone": "冷通道A"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rack_01j9a01",
    "name": "A-01",
    "power_capacity_watts": 10000,
    "power_capacity_w": 10000,
    "cooling_zone": "冷通道A",
    "layout_revision": 3
  },
  "message": "Rack updated"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "RACK_RESIZE_CONFLICT",
    "message": "Cannot reduce rack height while installed U placements would be out of bounds",
    "details": { "rack_id": "rack_01j9a01", "requested_total_u": 24, "placements": [{ "id": "rd_01", "name": "sh-dc1-core-sw01", "start_u": 40, "end_u": 40 }] }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_NOT_FOUND` / `SITE_NOT_FOUND` / `LOCATION_NOT_FOUND` | 机柜、目标站点或目标位置不存在 |
| `409` | `RACK_NAME_CONFLICT` / `RACK_CODE_CONFLICT` / `RACK_RESIZE_CONFLICT` / `SITE_AMBIGUOUS` | 名称/编码冲突、缩容与已上架设备冲突或站点标签歧义 |
| `422` | `LOCATION_SITE_MISMATCH` / `POWER_FIELD_CONFLICT` | 位置跨站点或供电容量字段冲突 |
| `500` | `RACK_INTERNAL_ERROR` | 更新事务异常 |

---

## 删除单个机柜（`DELETE /api/racks/{rack_id}`）

### 1. 接口描述
- **功能说明**：删除指定空机柜，同时清理其在 2D/3D 空间平面图上的布局元素（递增受影响平面图 `revision`）并解绑关联 ODF 配线架的 `rack_id`。
- **鉴权与权限**：需 `Administrator` 角色，且对目标机柜具有 `delete` 权限。
- **限额与约束**：机柜内仍有任意已上架设备时拒绝删除并返回 `409 RESOURCE_IN_USE`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/racks/{rack_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_id` | Path | 是 | `string` | 机柜 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object \| null` | 固定为 `null` |
| `message` | `string` | 固定为 `"Rack deleted"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/racks/rack_01j9a02" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/racks/rack_01j9a02")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": null,
  "message": "Rack deleted"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "RESOURCE_IN_USE",
    "message": "Cannot delete rack: remove all installed devices from this rack first, then try again."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_NOT_FOUND` | 机柜不存在 |
| `409` | `RESOURCE_IN_USE` | 机柜内仍存在已上架设备 |

---

## 查询设备型号列表（`GET /api/device-types`）

### 1. 接口描述
- **功能说明**：获取全局共享的机柜设备型号（DeviceType）目录，按 `vendor`、`model` 升序返回。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：启用 `rack_page` 读缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/device-types`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object[]` | 设备型号数组，每项含 `id`、`vendor`、`model`、`part_number`、`u_height`、`device_role`、`is_full_depth`、`depth_class`、`width_mm`、`depth_mm`、`height_mm`、`weight_kg`、`dimension_status`、`default_mount_kind`、`model_family`、`catalog_key`、`description`、`power_watts`、`created_at`、`updated_at` |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/device-types" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/device-types")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "dt_h3c_s6850",
      "vendor": "H3C",
      "model": "S6850-56HF",
      "u_height": 1,
      "device_role": "switch",
      "is_full_depth": 1,
      "depth_class": "half",
      "dimension_status": "confirmed",
      "default_mount_kind": "u_mount",
      "power_watts": 320
    }
  ],
  "message": ""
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

## 查询单个设备型号详情（`GET /api/device-types/{dt_id}`）

### 1. 接口描述
- **功能说明**：按设备型号 ID 查询单个设备型号规格。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/device-types/{dt_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `dt_id` | Path | 是 | `string` | 设备型号 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 设备型号详情对象 |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/device-types/dt_h3c_s6850" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/device-types/dt_h3c_s6850")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "dt_h3c_s6850",
    "vendor": "H3C",
    "model": "S6850-56HF",
    "u_height": 1,
    "device_role": "switch",
    "power_watts": 320
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "DeviceType not found: dt_missing"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `DEVICE_TYPE_NOT_FOUND`（`detail` 字符串） | 指定设备型号不存在 |

---

## 创建设备型号（`POST /api/device-types`）

### 1. 接口描述
- **功能说明**：在全局共享设备型号库中创建新的设备型号记录。
- **鉴权与权限**：需 `Operator` 及以上角色，且必须通过 `enforce_catalog_write` 全局共享目录写权限校验。
- **限额与约束**：`u_height` 范围 `0..20`（`0` 表示 0U 配件/PDU 等）；`width_mm`/`depth_mm`/`height_mm` 若提供须为正整数；`weight_kg` 若提供须非负。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/device-types`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `model` | Body | 是 | `string` | 设备型号名称，1–128 字符 |
| `vendor` | Body | 否 | `string` | 厂商名称，默认 `""` |
| `u_height` | Body | 否 | `integer` | 占用 U 高，范围 `0..20`，默认 `1` |
| `device_role` | Body | 否 | `string` | 设备角色：`switch` / `router` / `firewall` / `server` / `storage` / `pdu` / `ups` / `patch_panel` / `other`，默认 `switch` |
| `is_full_depth` | Body | 否 | `boolean` | 是否全深设备，默认 `true` |
| `description` | Body | 否 | `string` | 描述信息，默认 `""` |
| `power_watts` | Body | 否 | `integer` | 额定功耗（W），默认 `0` |
| `depth_class` | Body | 否 | `string` | 深度分类：`half` / `full` / `unknown`，默认 `unknown` |
| `width_mm` | Body | 否 | `integer \| null` | 物理宽度（mm，`>= 1`） |
| `depth_mm` | Body | 否 | `integer \| null` | 物理深度（mm，`>= 1`） |
| `height_mm` | Body | 否 | `integer \| null` | 物理高度（mm，`>= 1`） |
| `weight_kg` | Body | 否 | `number \| null` | 物理重量（kg，`>= 0`） |
| `dimension_status` | Body | 否 | `string` | 尺寸确认状态：`confirmed` / `estimated` / `unknown` / `pending_verification`，默认 `unknown` |
| `default_mount_kind` | Body | 否 | `string` | 默认安装方式：`u_mount` / `zero_u` / `side_mount` / `floor` / `unknown`，默认 `u_mount` |
| `model_family` | Body | 否 | `string` | 产品系列，默认 `""` |
| `catalog_key` | Body | 否 | `string` | 关联 3D 视觉资产目录键，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 新建设备型号对象 |
| `message` | `string` | 固定为 `"Device type created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/device-types" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "vendor": "Huawei",
    "model": "CE6865-48S8CQ-EI",
    "u_height": 1,
    "device_role": "switch",
    "power_watts": 350,
    "depth_class": "half",
    "dimension_status": "confirmed"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/device-types",
    json_body={
        "vendor": "Huawei",
        "model": "CE6865-48S8CQ-EI",
        "u_height": 1,
        "device_role": "switch",
        "power_watts": 350,
        "depth_class": "half",
        "dimension_status": "confirmed",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "dt_01j901",
    "vendor": "Huawei",
    "model": "CE6865-48S8CQ-EI",
    "u_height": 1,
    "device_role": "switch",
    "is_full_depth": 1,
    "power_watts": 350,
    "depth_class": "half",
    "dimension_status": "confirmed",
    "default_mount_kind": "u_mount"
  },
  "message": "Device type created"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "CATALOG_WRITE_FORBIDDEN",
    "message": "Only global administrators or unscoped global rack operators may modify shared rack/device type catalogs"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `CATALOG_WRITE_FORBIDDEN` | 无全局共享目录写权限 |
| `500` | `RACK_INTERNAL_ERROR` | 服务端持久化失败 |

---

## 更新设备型号（`PUT /api/device-types/{dt_id}`）

### 1. 接口描述
- **功能说明**：局部更新指定设备型号的属性；修改 `u_height` 时自动校验所有继承该型号高度的机柜上架记录，防止引起越界或 U 位碰撞，并自动递增受影响机柜的 `layout_revision`。
- **鉴权与权限**：需 `Operator` 及以上角色，且通过 `enforce_catalog_write` 全局目录写权限校验。
- **限额与约束**：若修改 `u_height` 导致已有上架记录失效，返回 `409 DEVICE_TYPE_UPDATE_CONFLICT`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/device-types/{dt_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `dt_id` | Path | 是 | `string` | 设备型号 ID |
| `model` | Body | 否 | `string \| null` | 设备型号名称 |
| `vendor` | Body | 否 | `string \| null` | 厂商 |
| `u_height` | Body | 否 | `integer \| null` | U 高（`>= 0`） |
| `device_role` | Body | 否 | `string \| null` | 设备角色 |
| `is_full_depth` | Body | 否 | `boolean \| null` | 是否全深 |
| `description` | Body | 否 | `string \| null` | 描述 |
| `power_watts` | Body | 否 | `integer \| null` | 额定功耗（W） |
| `depth_class` | Body | 否 | `string \| null` | 深度分类：`half` / `full` / `unknown` |
| `width_mm` | Body | 否 | `integer \| null` | 宽度（mm） |
| `depth_mm` | Body | 否 | `integer \| null` | 深度（mm） |
| `height_mm` | Body | 否 | `integer \| null` | 高度（mm） |
| `weight_kg` | Body | 否 | `number \| null` | 重量（kg） |
| `dimension_status` | Body | 否 | `string \| null` | 尺寸确认状态：`confirmed` / `estimated` / `unknown` / `pending_verification` |
| `default_mount_kind` | Body | 否 | `string \| null` | 默认安装方式：`u_mount` / `zero_u` / `side_mount` / `floor` / `unknown` |
| `model_family` | Body | 否 | `string \| null` | 产品系列 |
| `catalog_key` | Body | 否 | `string \| null` | 3D 视觉资产目录键 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 更新后的设备型号对象 |
| `message` | `string` | 固定为 `"Device type updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/device-types/dt_01j901" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "power_watts": 380 }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put("/api/device-types/dt_01j901", json_body={"power_watts": 380})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "dt_01j901",
    "vendor": "Huawei",
    "model": "CE6865-48S8CQ-EI",
    "power_watts": 380
  },
  "message": "Device type updated"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "DEVICE_TYPE_UPDATE_CONFLICT",
    "message": "Cannot change device type height while inherited rack placements would become invalid",
    "details": { "device_type_id": "dt_01j901", "requested_u_height": 4, "placements": [] }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `CATALOG_WRITE_FORBIDDEN` | 无全局共享目录修改权限 |
| `404` | `DEVICE_TYPE_NOT_FOUND` | 设备型号不存在 |
| `409` | `DEVICE_TYPE_UPDATE_CONFLICT` | 修改 U 高导致已继承该型号的上架设备越界或碰撞 |

---

## 删除设备型号（`DELETE /api/device-types/{dt_id}`）

### 1. 接口描述
- **功能说明**：删除指定的设备型号；若仍有 `rack_devices` 引用该型号则拒绝删除。
- **鉴权与权限**：需 `Administrator` 角色。
- **限额与约束**：被占用时返回 `409 DEVICE_TYPE_IN_USE`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/device-types/{dt_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `dt_id` | Path | 是 | `string` | 设备型号 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object \| null` | 固定为 `null` |
| `message` | `string` | 固定为 `"Device type deleted"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/device-types/dt_01j901" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/device-types/dt_01j901")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": null,
  "message": "Device type deleted"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "DEVICE_TYPE_IN_USE",
    "message": "Cannot delete device type in use by rack devices.",
    "details": { "device_type_id": "dt_01j901" }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `DEVICE_TYPE_NOT_FOUND` | 设备型号不存在 |
| `409` | `DEVICE_TYPE_IN_USE` | 存在机柜上架设备正在引用该型号 |

---

## 查询 3D 机柜视觉资产目录（`GET /api/rack-assets/catalog`）

### 1. 接口描述
- **功能说明**：只读查询 RackVision 3D 视觉模型注册表（来源 `assets/catalog/asset_registry.json`），支持按厂商、设备类型与审核状态筛选，并标注各模型文件是否实际可用（`available`）。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：仅返回非敏感公开目录元数据，按 `asset_key` 升序排列。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/rack-assets/catalog`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vendor` | Query | 否 | `string` | 按厂商筛选，最大 64 字符，默认 `""` |
| `device_type` | Query | 否 | `string` | 按设备类型筛选（如 `switch`、`server`、`ups`），最大 64 字符，默认 `""` |
| `status` | Query | 否 | `string` | 按目录状态筛选：`""` / `draft` / `review` / `approved` / `deprecated`，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.items` | `object[]` | 视觉资产目录项数组，每项包含 `asset_key`、`vendor`、`family`、`device_type`、`height_u`、`glb_path`、`public_path`、`status`、`available`（`boolean`）等注册表字段 |
| `data.source` | `string` | 固定为 `"assets/catalog/asset_registry.json"` |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/rack-assets/catalog?vendor=h3c&status=approved" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/rack-assets/catalog", params={"vendor": "h3c", "status": "approved"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "asset_key": "h3c_s6850_1u",
        "vendor": "h3c",
        "family": "s6850",
        "device_type": "switch",
        "height_u": 1,
        "status": "approved",
        "available": true
      }
    ],
    "source": "assets/catalog/asset_registry.json"
  },
  "message": ""
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["query", "status"],
      "msg": "String should match pattern '^(|draft|review|approved|deprecated)$'",
      "type": "string_pattern_mismatch"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 解析设备最佳 3D 视觉模型（`GET /api/rack-assets/resolve`）

### 1. 接口描述
- **功能说明**：按确定性优先级（`exact` → `family` → `vendor_generic` → `global_generic`）解析指定厂商、型号、类型与 U 高对应的最佳 3D GLB 模型或程序化回退渲染方案。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：只读无副作用，永不返回 `null`；当无已审批 GLB 模型时返回 `render_strategy: "procedural"` 及回退原因 `fallback_reason`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/rack-assets/resolve`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vendor` | Query | 否 | `string` | 厂商名称（支持中英文别名归一化），最大 128 字符，默认 `""` |
| `model` | Query | 否 | `string` | 设备型号，最大 128 字符，默认 `""` |
| `device_type` | Query | 否 | `string` | 设备类型（支持中英文别名），最大 64 字符，默认 `other` |
| `height_u` | Query | 否 | `integer \| null` | 设备 U 高，范围 `1..60` |
| `model_key` | Query | 否 | `string` | 显式视觉资产 `asset_key`（命中时直接按 `exact` 返回），最大 128 字符，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.asset_key` | `string` | 解析命中的资产键 |
| `data.vendor` | `string` | 归一化厂商名 |
| `data.family` | `string` | 模型系列 |
| `data.device_type` | `string` | 归一化设备类型 |
| `data.height_u` | `integer \| null` | 模型 U 高 |
| `data.glb_path` | `string \| null` | 仓库内 GLB 路径 |
| `data.asset_url` | `string \| null` | 带版本参数（`?v=...`）的前端静态资源 URL |
| `data.thumbnail_path` | `string \| null` | 缩略图路径 |
| `data.status` | `string` | 模型审核状态 |
| `data.available` | `boolean` | GLB 文件是否审核通过且可访问 |
| `data.render_strategy` | `string` | 渲染策略：`glb` 或 `procedural` |
| `data.resolution_level` | `string` | 匹配级别：`exact` / `family` / `vendor_generic` / `global_generic` |
| `data.fidelity` | `string` | 保真度级别：`exact` / `family` / `vendor` / `generic` |
| `data.fallback_reason` | `string` | 回退原因（精确命中时为 `""`） |
| `data.requested_vendor` | `string` | 归一化后的请求厂商 |
| `data.requested_model` | `string` | 归一化后的请求型号 |
| `data.asset_version` | `string \| null` | 模型版本号 |
| `data.mount_reference` | `string \| null` | 安装基准面 |
| `data.floor_offset_y` | `number \| null` | Y 轴地面偏移量 |
| `data.width_class` | `string \| null` | 宽度规格分类 |
| `data.airflow_direction` | `string \| null` | 风道方向 |
| `data.slot_schema_version` | `string \| null` | 插槽 Schema 版本 |
| `data.accepted_fru_keys` | `string[]` | 支持的 FRU 模块键列表 |
| `data.lod_paths` | `object` | 多细节层次（LOD）路径映射 |
| `data.front_image_path` | `string \| null` | 正面贴图路径 |
| `data.rear_image_path` | `string \| null` | 背面贴图路径 |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/rack-assets/resolve?vendor=H3C&model=S6850-56HF&device_type=switch&height_u=1" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/rack-assets/resolve",
    params={
        "vendor": "H3C",
        "model": "S6850-56HF",
        "device_type": "switch",
        "height_u": "1",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "asset_key": "h3c_s6850_1u",
    "vendor": "h3c",
    "family": "s6850",
    "device_type": "switch",
    "height_u": 1,
    "glb_path": "assets/models/h3c_s6850_1u.glb",
    "asset_url": "/assets/models/h3c_s6850_1u.glb?v=1.0",
    "status": "approved",
    "available": true,
    "render_strategy": "glb",
    "resolution_level": "exact",
    "fidelity": "exact",
    "fallback_reason": "",
    "requested_vendor": "h3c",
    "requested_model": "s6850-56hf",
    "accepted_fru_keys": [],
    "lod_paths": {}
  },
  "message": ""
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["query", "height_u"],
      "msg": "Input should be less than or equal to 60",
      "type": "less_than_equal"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建规范机柜上架记录（`POST /api/racks/{rack_id}/placements`）

### 1. 接口描述
- **功能说明**：推荐的规范上架接口，在指定机柜中创建设备上架记录，强制校验所关联 `asset_id` 必须在 `physical_assets` 表真实存在，并自动同步物理资产与堆叠成员投影。
- **鉴权与权限**：需 `Operator` 及以上角色，且对目标机柜及所关联的 `asset_id`/`stack_member_id` 均具备 `update` 权限。
- **限额与约束**：若请求体传入了非空 `rack_id` 且与路径参数不一致，返回 `409 RACK_SCOPE_MISMATCH`；多成员堆叠资产必须传入 `stack_member_id`；成功返回 `201 Created`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/racks/{rack_id}/placements`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_id` | Path | 是 | `string` | 目标机柜 ID |
| `name` | Body | 是 | `string` | 设备上架显示名称，1–128 字符 |
| `device_type_id` | Body | 是 | `string` | 设备型号 ID |
| `rack_id` | Body | 否 | `string` | 可选冗余机柜 ID，若传入必须与 Path `rack_id` 一致，默认 `""` |
| `start_u` | Body | 否 | `integer \| null` | 起始 U 位（`>= 1`，`mount_kind=u_mount` 时必填） |
| `position` | Body | 否 | `string` | 安装朝向：`front` / `rear` / `full_depth` / `left_side` / `right_side` / `unknown`，默认 `front` |
| `mount_kind` | Body | 否 | `string \| null` | 安装方式：`u_mount` / `zero_u` / `side_mount` / `floor` / `unknown` |
| `height_u` | Body | 否 | `integer \| null` | 占用 U 高（`>= 1`，未传时继承设备型号或堆叠成员 `u_height`） |
| `placement_status` | Body | 否 | `string \| null` | 上架确认状态：`confirmed` / `estimated` / `unknown` / `invalid` |
| `placement_source` | Body | 否 | `string` | 数据来源：`manual` / `asset_import` / `legacy_rack_device` / `legacy_asset` / `discovery` / `migration`，默认 `manual` |
| `dimension_status` | Body | 否 | `string \| null` | 尺寸状态：`confirmed` / `estimated` / `unknown` / `pending_verification` |
| `location_note` | Body | 否 | `string` | 位置备注（`floor` 或未知朝向 `zero_u` 时必填），默认 `""` |
| `model_key` | Body | 否 | `string` | 显式 3D 视觉资产键，默认 `""` |
| `status` | Body | 否 | `string` | 设备状态，默认 `active` |
| `serial_number` | Body | 否 | `string` | 序列号，默认 `""` |
| `asset_id` | Body | 否 | `string` | 关联 CMDB 物理资产 ID（非空时必须在 `physical_assets` 中存在），默认 `""` |
| `stack_member_id` | Body | 否 | `string \| null` | 关联堆叠成员 ID（多成员堆叠资产必填） |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 新建上架记录对象（含设备型号、资产、堆叠成员与 3D 视觉解析字段） |
| `message` | `string` | 固定为 `"Placement created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/racks/rack_01j9a01/placements" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "sh-dc1-core-sw01",
    "device_type_id": "dt_h3c_s6850",
    "start_u": 40,
    "position": "front",
    "mount_kind": "u_mount",
    "height_u": 1,
    "asset_id": "ast_01"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/racks/rack_01j9a01/placements",
    json_body={
        "name": "sh-dc1-core-sw01",
        "device_type_id": "dt_h3c_s6850",
        "start_u": 40,
        "position": "front",
        "mount_kind": "u_mount",
        "height_u": 1,
        "asset_id": "ast_01",
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "rd_01",
    "name": "sh-dc1-core-sw01",
    "rack_id": "rack_01j9a01",
    "device_type_id": "dt_h3c_s6850",
    "start_u": 40,
    "height_u": 1,
    "position": "front",
    "mount_kind": "u_mount",
    "placement_status": "confirmed",
    "asset_id": "ast_01"
  },
  "message": "Placement created"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "RACK_U_CONFLICT",
    "message": "U conflict with 'sh-dc1-core-sw01' (front U40-U40)",
    "details": { "errors": ["U conflict with 'sh-dc1-core-sw01' (front U40-U40)"], "warnings": [] }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_NOT_FOUND` / `DEVICE_TYPE_NOT_FOUND` / `ASSET_NOT_FOUND` / `STACK_MEMBER_NOT_FOUND` | 机柜、设备型号、物理资产或堆叠成员不存在 |
| `409` | `RACK_SCOPE_MISMATCH` / `RACK_U_CONFLICT` / `FULL_DEPTH_CONFLICT` / `RACK_U_OVERFLOW` / `ASSET_ALREADY_INSTALLED` / `STACK_MEMBER_ALREADY_INSTALLED` | 路径与 Body 机柜不一致、U 位冲突/越界或资产/堆叠成员已上架 |
| `422` | `STACK_MEMBER_REQUIRED` / `STACK_MEMBER_ASSET_MISMATCH` / `STACK_MEMBER_NOT_ACTIVE` / `POSITION_NOT_ALLOWED` / `ZERO_U_POSITION_REQUIRED` | 堆叠成员约束不满足或机柜安装策略/朝向不允许 |

---

## 预校验机柜上架合法性（`POST /api/racks/{rack_id}/validate-placement`）

### 1. 接口描述
- **功能说明**：无副作用完整校验一次拟上架请求（含 U 位几何、机柜安装策略、全深冲突、物理资产存在性、单资产防重复上架与堆叠成员一致性），返回归一化后的参数及错误/告警详情。
- **鉴权与权限**：需 `Viewer` 及以上角色，且对目标机柜及请求中引用的 `asset_id`/`stack_member_id` 具备 `view` 权限。
- **限额与约束**：即使校验不通过，HTTP 状态码仍返回 `200 OK`，通过 `success: false` 与 `error` 字段结构化返回对应错误码。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/racks/{rack_id}/validate-placement`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_id` | Path | 是 | `string` | 目标机柜 ID |
| `device_type_id` | Body | 是 | `string` | 设备型号 ID（不可为空白） |
| `start_u` | Body | 否 | `integer \| null` | 起始 U 位（`>= 1`） |
| `position` | Body | 否 | `string` | 安装朝向，默认 `front` |
| `mount_kind` | Body | 否 | `string \| null` | 安装方式 |
| `height_u` | Body | 否 | `integer \| null` | 占用 U 高（`>= 1`） |
| `placement_status` | Body | 否 | `string \| null` | 上架状态 |
| `placement_source` | Body | 否 | `string` | 上架来源，默认 `manual` |
| `dimension_status` | Body | 否 | `string \| null` | 尺寸状态 |
| `location_note` | Body | 否 | `string` | 位置备注，默认 `""` |
| `model_key` | Body | 否 | `string` | 3D 视觉模型键，默认 `""` |
| `asset_id` | Body | 否 | `string` | 物理资产 ID，默认 `""` |
| `stack_member_id` | Body | 否 | `string \| null` | 堆叠成员 ID |
| `exclude_placement_id` | Body | 否 | `string` | 编辑场景排除自身上架记录 ID，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 校验是否通过（通过为 `true`，不通过为 `false`） |
| `data` | `object` | 校验详情：`valid`（`boolean`）、`errors`（`string[]`）、`warnings`（`string[]`）、`normalized`（`object`：归一化后的 `mount_kind`、`position`、`start_u`、`height_u`、`end_u`、`placement_status`、`placement_source`、`dimension_status`、`location_note`、`model_key`、`asset_id`、`stack_member_id`、`serial_number`） |
| `error` | `object \| null` | 仅校验不通过时返回：`code`（`string`）、`message`（`string`）、`details`（`object`） |
| `message` | `string` | `"Placement is valid"` 或 `"Placement is invalid"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/racks/rack_01j9a01/validate-placement" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "device_type_id": "dt_h3c_s6850",
    "start_u": 38,
    "position": "front",
    "mount_kind": "u_mount",
    "height_u": 1,
    "asset_id": "ast_02"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/racks/rack_01j9a01/validate-placement",
    json_body={
        "device_type_id": "dt_h3c_s6850",
        "start_u": 38,
        "position": "front",
        "mount_kind": "u_mount",
        "height_u": 1,
        "asset_id": "ast_02",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "valid": true,
    "errors": [],
    "warnings": [],
    "normalized": {
      "mount_kind": "u_mount",
      "position": "front",
      "start_u": 38,
      "height_u": 1,
      "end_u": 38,
      "placement_status": "confirmed",
      "placement_source": "manual",
      "dimension_status": "confirmed",
      "location_note": "",
      "model_key": "H3C:S6850-56HF",
      "asset_id": "ast_02",
      "stack_member_id": "",
      "serial_number": ""
    }
  },
  "message": "Placement is valid"
}
```
- **失败响应示例（校验不通过，HTTP 200）**：
```json
{
  "success": false,
  "data": {
    "valid": false,
    "errors": ["placement exceeds rack capacity: U42-U43, rack has 42U"],
    "warnings": [],
    "normalized": { "start_u": 42, "height_u": 2, "end_u": 43 }
  },
  "error": {
    "code": "RACK_U_OVERFLOW",
    "message": "placement exceeds rack capacity: U42-U43, rack has 42U",
    "details": { "errors": ["placement exceeds rack capacity: U42-U43, rack has 42U"], "warnings": [] }
  },
  "message": "Placement is invalid"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_NOT_FOUND` | 路径中的机柜不存在 |
| `200`（`success=false`） | `RACK_U_CONFLICT` / `FULL_DEPTH_CONFLICT` / `RACK_U_OVERFLOW` / `ASSET_ALREADY_INSTALLED` / `STACK_MEMBER_REQUIRED` / `POSITION_NOT_ALLOWED` | 校验失败时在 `error.code` 中返回具体域错误码 |

---

## 更新规范机柜上架记录（`PATCH /api/rack-placements/{placement_id}`）

### 1. 接口描述
- **功能说明**：局部更新指定机柜上架记录（可跨机柜迁移、调整 U 位/朝向或重绑物理资产与堆叠成员），并强制要求非空 `asset_id` 对应真实的 `physical_assets` 记录。
- **鉴权与权限**：需 `Operator` 及以上角色；服务端自动校验原机柜、目标新机柜（若跨机柜）以及变更涉及的新旧 `asset_id`/`stack_member_id` 的 `update` 权限。
- **限额与约束**：遵循确定性三层锁顺序（`racks` → `assets` → `stack_members`）避免并发死锁，完成后失效 `rack_page` 缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/rack-placements/{placement_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `placement_id` | Path | 是 | `string` | 上架记录 ID |
| `name` | Body | 否 | `string \| null` | 设备名称 |
| `rack_id` | Body | 否 | `string \| null` | 目标机柜 ID（跨机柜迁移） |
| `device_type_id` | Body | 否 | `string \| null` | 设备型号 ID |
| `start_u` | Body | 否 | `integer \| null` | 起始 U 位（`>= 1`） |
| `position` | Body | 否 | `string \| null` | 安装朝向 |
| `mount_kind` | Body | 否 | `string \| null` | 安装方式 |
| `height_u` | Body | 否 | `integer \| null` | 占用 U 高（`>= 1`） |
| `placement_status` | Body | 否 | `string \| null` | 上架确认状态 |
| `placement_source` | Body | 否 | `string \| null` | 上架来源 |
| `dimension_status` | Body | 否 | `string \| null` | 尺寸确认状态 |
| `location_note` | Body | 否 | `string \| null` | 位置备注 |
| `model_key` | Body | 否 | `string \| null` | 3D 视觉资产键 |
| `status` | Body | 否 | `string \| null` | 设备状态 |
| `serial_number` | Body | 否 | `string \| null` | 序列号 |
| `asset_id` | Body | 否 | `string \| null` | 物理资产 ID |
| `stack_member_id` | Body | 否 | `string \| null` | 堆叠成员 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 更新后的上架记录对象 |
| `message` | `string` | 固定为 `"Placement updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/rack-placements/rd_01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "start_u": 39, "position": "front" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.patch(
    "/api/rack-placements/rd_01",
    json_body={"start_u": 39, "position": "front"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rd_01",
    "rack_id": "rack_01j9a01",
    "start_u": 39,
    "position": "front",
    "mount_kind": "u_mount"
  },
  "message": "Placement updated"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "RACK_DEVICE_NOT_FOUND",
    "message": "Rack device not found: rd_missing"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_DEVICE_NOT_FOUND` / `RACK_NOT_FOUND` / `ASSET_NOT_FOUND` / `STACK_MEMBER_NOT_FOUND` | 上架记录、机柜、资产或堆叠成员不存在 |
| `409` | `RACK_U_CONFLICT` / `FULL_DEPTH_CONFLICT` / `RACK_U_OVERFLOW` / `ASSET_ALREADY_INSTALLED` / `STACK_MEMBER_ALREADY_INSTALLED` | 目标 U 位冲突/越界或资产/堆叠成员已被其他上架占用 |
| `422` | `STACK_MEMBER_REQUIRED` / `STACK_MEMBER_ASSET_MISMATCH` / `POSITION_NOT_ALLOWED` | 堆叠成员约束或机柜安装策略校验失败 |

---

## 删除规范机柜上架记录（下架）（`DELETE /api/rack-placements/{placement_id}`）

### 1. 接口描述
- **功能说明**：从机柜中移除指定的上架记录（下架），并在同一事务内清空或重算关联 `physical_assets` 与 `asset_stack_members` 的机柜位置投影，递增机柜 `layout_revision`。
- **鉴权与权限**：需 `Operator` 及以上角色，且对该上架记录所属机柜具备 `delete` 权限。
- **限额与约束**：仅下架机柜位置，不删除底层 CMDB 物理资产；完成后失效 `rack_page` 缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/rack-placements/{placement_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `placement_id` | Path | 是 | `string` | 上架记录 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object \| null` | 固定为 `null` |
| `message` | `string` | 固定为 `"Placement deleted"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/rack-placements/rd_01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/rack-placements/rd_01")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": null,
  "message": "Placement deleted"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "RACK_DEVICE_NOT_FOUND",
    "message": "Rack device not found: rd_missing"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_DEVICE_NOT_FOUND` | 上架记录不存在 |

---

## 查询机柜内已上架设备列表（`GET /api/racks/{rack_id}/devices`）

### 1. 接口描述
- **功能说明**：获取指定机柜内全部已上架设备列表（含设备型号规格、关联物理资产/网管设备信息、堆叠成员信息及 3D 视觉资产解析结果），按 `start_u` 升序排列。
- **鉴权与权限**：需 `Viewer` 及以上角色，且对目标机柜具备 `view` 权限。
- **限额与约束**：不包含机柜级汇总指标与物理端口画像（需要完整布局请调用 `GET /api/racks/{rack_id}/layout`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/racks/{rack_id}/devices`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_id` | Path | 是 | `string` | 机柜 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object[]` | 上架设备数组，每项包含 `rack_devices` 字段、`device_types` 规格字段、物理资产/网络设备联动字段（`physical_asset_tag`、`physical_hostname`、`network_device_id`、`network_hostname`、`network_ip`）、堆叠成员字段（`stack_member_number`、`stack_member_role`、`stack_member_sn`、`stack_peer_count`）及 3D 视觉解析字段（`resolved_asset_key`、`asset_resolution_level`、`asset_fidelity`、`asset_path`、`asset_url`、`asset_available`、`asset_render_strategy`） |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/racks/rack_01j9a01/devices" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/racks/rack_01j9a01/devices")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "rd_01",
      "name": "sh-dc1-core-sw01",
      "rack_id": "rack_01j9a01",
      "device_type_id": "dt_h3c_s6850",
      "start_u": 40,
      "height_u": 1,
      "position": "front",
      "mount_kind": "u_mount",
      "vendor": "H3C",
      "model": "S6850-56HF",
      "network_ip": "198.51.100.11",
      "resolved_asset_key": "h3c_s6850_1u",
      "asset_available": true,
      "asset_render_strategy": "glb"
    }
  ],
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "RACK_NOT_FOUND",
    "message": "Rack not found: rack_missing"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_NOT_FOUND` | 指定机柜不存在 |

---

## 创建机柜上架设备（兼容接口）（`POST /api/rack-devices`）

### 1. 接口描述
- **功能说明**：历史兼容的机柜设备上架接口，在请求体 `rack_id` 指定的机柜中安装设备；与 `POST /api/racks/{rack_id}/placements` 相比，`require_asset_record=false`（不强制校验外部 `asset_id` 必须在 `physical_assets` 中存在）且返回 `200 OK`。
- **鉴权与权限**：需 `Operator` 及以上角色，且对目标 `rack_id` 及关联 `asset_id`/`stack_member_id` 具备 `update` 权限。
- **限额与约束**：新集成推荐优先使用 `POST /api/racks/{rack_id}/placements`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/rack-devices`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 设备名称，1–128 字符 |
| `rack_id` | Body | 是 | `string` | 目标机柜 ID |
| `device_type_id` | Body | 是 | `string` | 设备型号 ID |
| `start_u` | Body | 否 | `integer \| null` | 起始 U 位（`>= 1`） |
| `position` | Body | 否 | `string` | 安装朝向，默认 `front` |
| `mount_kind` | Body | 否 | `string \| null` | 安装方式 |
| `height_u` | Body | 否 | `integer \| null` | 占用 U 高（`>= 1`） |
| `placement_status` | Body | 否 | `string \| null` | 上架状态 |
| `placement_source` | Body | 否 | `string` | 上架来源，默认 `manual` |
| `dimension_status` | Body | 否 | `string \| null` | 尺寸状态 |
| `location_note` | Body | 否 | `string` | 位置备注，默认 `""` |
| `model_key` | Body | 否 | `string` | 3D 视觉资产键，默认 `""` |
| `status` | Body | 否 | `string` | 设备状态，默认 `active` |
| `serial_number` | Body | 否 | `string` | 序列号，默认 `""` |
| `asset_id` | Body | 否 | `string` | 关联物理资产 ID，默认 `""` |
| `stack_member_id` | Body | 否 | `string \| null` | 关联堆叠成员 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 新建上架设备对象 |
| `message` | `string` | 固定为 `"Device installed"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/rack-devices" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "sh-dc1-acc-sw03",
    "rack_id": "rack_01j9a01",
    "device_type_id": "dt_h3c_s6850",
    "start_u": 20,
    "position": "front"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/rack-devices",
    json_body={
        "name": "sh-dc1-acc-sw03",
        "rack_id": "rack_01j9a01",
        "device_type_id": "dt_h3c_s6850",
        "start_u": 20,
        "position": "front",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rd_03",
    "name": "sh-dc1-acc-sw03",
    "rack_id": "rack_01j9a01",
    "start_u": 20,
    "height_u": 1,
    "position": "front",
    "mount_kind": "u_mount"
  },
  "message": "Device installed"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "RACK_U_CONFLICT",
    "message": "U conflict with 'sh-dc1-acc-sw03' (front U20-U20)"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_NOT_FOUND` / `DEVICE_TYPE_NOT_FOUND` / `STACK_MEMBER_NOT_FOUND` | 机柜、设备型号或堆叠成员不存在 |
| `409` | `RACK_U_CONFLICT` / `FULL_DEPTH_CONFLICT` / `RACK_U_OVERFLOW` / `ASSET_ALREADY_INSTALLED` / `STACK_MEMBER_ALREADY_INSTALLED` | U 位冲突/越界或资产/堆叠成员已上架 |
| `422` | `STACK_MEMBER_REQUIRED` / `STACK_MEMBER_ASSET_MISMATCH` / `POSITION_NOT_ALLOWED` | 堆叠成员约束或机柜策略不允许 |

---

## 更新机柜上架设备（兼容接口）（`PUT /api/rack-devices/{device_id}`）

### 1. 接口描述
- **功能说明**：历史兼容的上架设备更新接口（功能对应 `PATCH /api/rack-placements/{placement_id}`，但 `require_asset_record=false`）。
- **鉴权与权限**：需 `Operator` 及以上角色，且对原机柜、目标机柜及变更涉及的资产/堆叠成员具备 `update` 权限。
- **限额与约束**：仅更新请求体显式传入的字段，完成后失效 `rack_page` 缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/rack-devices/{device_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 机柜上架设备记录 ID |
| Request Body | Body | 是 | `object` | 字段同 `PATCH /api/rack-placements/{placement_id}` 请求体（`RackDeviceUpdate`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 更新后的上架设备对象 |
| `message` | `string` | 固定为 `"Device updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/rack-devices/rd_03" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "start_u": 22, "status": "maintenance" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/rack-devices/rd_03",
    json_body={"start_u": 22, "status": "maintenance"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rd_03",
    "rack_id": "rack_01j9a01",
    "start_u": 22,
    "status": "maintenance"
  },
  "message": "Device updated"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "RACK_DEVICE_NOT_FOUND",
    "message": "Rack device not found: rd_missing"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_DEVICE_NOT_FOUND` / `RACK_NOT_FOUND` | 上架设备记录或目标机柜不存在 |
| `409` | `RACK_U_CONFLICT` / `RACK_U_OVERFLOW` / `ASSET_ALREADY_INSTALLED` / `STACK_MEMBER_ALREADY_INSTALLED` | U 位冲突/越界或资产/成员已被占用 |

---

## 移除机柜上架设备（兼容接口）（`DELETE /api/rack-devices/{device_id}`）

### 1. 接口描述
- **功能说明**：历史兼容的机柜设备下架接口（与 `DELETE /api/rack-placements/{placement_id}` 执行相同下架与资产投影同步逻辑）。
- **鉴权与权限**：需 `Operator` 及以上角色，且对该设备所属机柜具备 `delete` 权限。
- **限额与约束**：完成后失效 `rack_page` 缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/rack-devices/{device_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 机柜上架设备记录 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object \| null` | 固定为 `null` |
| `message` | `string` | 固定为 `"Device removed"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/rack-devices/rd_03" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/rack-devices/rd_03")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": null,
  "message": "Device removed"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "RACK_DEVICE_NOT_FOUND",
    "message": "Rack device not found: rd_missing"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RACK_DEVICE_NOT_FOUND` | 上架设备记录不存在 |

---

> **模块二：空间位置树与迁移回填（`backend/api/locations.py`，11 个接口）**

## 查询空间位置列表或树（`GET /api/locations`）

### 1. 接口描述
- **功能说明**：查询当前用户授权范围内的空间位置节点（楼栋、楼层、机房、弱电间、区域等），支持扁平列表或嵌套树形结构（`include_tree=true`），并返回各节点的直属机柜数（`rack_count`）和子节点数（`child_count`）。
- **鉴权与权限**：需 `Viewer` 及以上角色；按 `rack` 资源的 `view` 范围（租户与授权站点）过滤。
- **限额与约束**：启用 `rack_page` 读缓存；`parent_id` 传空字符串 `""` 时筛选顶层根节点（`parent_id IS NULL`），不传则不限制父节点。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/locations`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤，最大 128 字符，默认 `""` |
| `parent_id` | Query | 否 | `string \| null` | 按父位置 ID 过滤（传 `""` 仅查根节点；省略查全部层级），最大 128 字符 |
| `location_type` | Query | 否 | `string` | 按位置类型过滤（`building` / `floor` / `server_room` / `telecom_closet` / `workshop` / `zone` / `column` / `outdoor` / `shaft` / `manhole`），最大 64 字符，默认 `""` |
| `q` | Query | 否 | `string` | 按名称或编码不区分大小写模糊搜索，最大 128 字符，默认 `""` |
| `include_tree` | Query | 否 | `boolean` | 为 `true` 时将结果组装为带 `children` 的树形根节点数组，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object[]` | 空间位置数组（或树形根节点数组），每项含 `id`、`tenant_id`、`site_id`、`site_code`、`site_name`、`parent_id`（`string \| null`）、`location_type`、`code`、`name`、`status`、`revision`（`integer`）、`metadata`（`object`）、`rack_count`（`integer`）、`child_count`（`integer`）、`created_at`、`updated_at`；当 `include_tree=true` 时附加 `children`（`object[]`） |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/locations?site_id=site_dc1&include_tree=true" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/locations", params={"site_id": "site_dc1", "include_tree": "true"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "loc_bld_01",
      "site_id": "site_dc1",
      "site_code": "DC-SH-01",
      "site_name": "上海一区机房",
      "parent_id": null,
      "location_type": "building",
      "code": "BLD-A",
      "name": "A栋",
      "status": "active",
      "revision": 1,
      "metadata": {},
      "rack_count": 0,
      "child_count": 1,
      "children": [
        {
          "id": "loc_flr_03",
          "site_id": "site_dc1",
          "parent_id": "loc_bld_01",
          "location_type": "floor",
          "code": "FLR-3F",
          "name": "3F",
          "status": "active",
          "revision": 1,
          "rack_count": 0,
          "child_count": 1,
          "children": []
        }
      ]
    }
  ],
  "message": ""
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

## 创建空间位置节点（`POST /api/locations`）

### 1. 接口描述
- **功能说明**：在指定站点下创建单个空间位置节点，可选在同一事务内同步创建其初始 2D/3D 空间平面图（`initial_plan`）。
- **鉴权与权限**：需 `Operator` 及以上角色，且对目标 `site_id` 具备 `rack` 资源的 `create` 权限。
- **限额与约束**：同站点内 `code` 唯一（留空时自动生成前缀编码）；`parent_id` 必须与目标节点属于同一租户和同一站点；操作写入 `spatial_change_log` 并失效 `rack_page` 缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/locations`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Body | 是 | `string` | 所属站点 ID，1–128 字符 |
| `location_type` | Body | 是 | `string` | 位置类型，枚举：`building`、`floor`、`server_room`、`telecom_closet`、`workshop`、`zone`、`column`、`outdoor`、`shaft`、`manhole`，1–64 字符 |
| `name` | Body | 是 | `string` | 位置名称，1–128 字符 |
| `code` | Body | 否 | `string` | 站点内唯一编码（留空自动生成），最大 64 字符，默认 `""` |
| `parent_id` | Body | 否 | `string \| null` | 父位置 ID（留空为顶层节点），最大 128 字符 |
| `status` | Body | 否 | `string` | 节点状态：`active` / `planned` / `decommissioned`，最大 32 字符，默认 `active` |
| `metadata` | Body | 否 | `object` | 自定义扩展元数据对象，默认 `{}` |
| `initial_plan` | Body | 否 | `object \| null` | 可选同时创建的初始平面图：`plan_kind`（`string`，`room`/`floor`/`campus`，默认 `room`）、`name`（`string \| null`，默认同位置名）、`width_m`（`number`，默认 `16.0`）、`depth_m`（`number`，默认 `12.0`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 新建位置对象；当请求包含 `initial_plan` 时额外包含 `plan`（`object`，新建平面图对象） |
| `message` | `string` | 固定为 `"Location created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/locations" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "site_id": "site_dc1",
    "parent_id": "loc_flr_03",
    "location_type": "server_room",
    "name": "核心机房B",
    "code": "RM-3F-B",
    "initial_plan": { "plan_kind": "room", "width_m": 20.0, "depth_m": 15.0 }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/locations",
    json_body={
        "site_id": "site_dc1",
        "parent_id": "loc_flr_03",
        "location_type": "server_room",
        "name": "核心机房B",
        "code": "RM-3F-B",
        "initial_plan": {"plan_kind": "room", "width_m": 20.0, "depth_m": 15.0},
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "loc_room_02",
    "site_id": "site_dc1",
    "parent_id": "loc_flr_03",
    "location_type": "server_room",
    "code": "RM-3F-B",
    "name": "核心机房B",
    "status": "active",
    "revision": 1,
    "metadata": {},
    "plan": {
      "id": "plan_02",
      "location_id": "loc_room_02",
      "plan_kind": "room",
      "name": "核心机房B",
      "width_m": 20.0,
      "depth_m": 15.0,
      "revision": 1
    }
  },
  "message": "Location created"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "LOCATION_CODE_CONFLICT",
    "message": "Location code already exists in this site",
    "details": { "site_id": "site_dc1", "code": "RM-3F-B" }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `SITE_NOT_FOUND` / `LOCATION_NOT_FOUND` | 所属站点或父位置不存在 |
| `409` | `LOCATION_CODE_CONFLICT` / `PLAN_ALREADY_EXISTS` | 编码在同站点内冲突或平面图已存在 |
| `422` | `INVALID_LOCATION_TYPE` / `INVALID_LOCATION_STATUS` / `INVALID_LOCATION_NAME` / `CROSS_SITE_PARENT` / `INVALID_PLAN_KIND` / `INVALID_GEOMETRY` | 位置类型/状态/名称非法、父节点跨站点或平面图尺寸非法 |

---

## 一键快速创建机房与机柜布局（`POST /api/locations/quick-room`）

### 1. 接口描述
- **功能说明**：面向快速初始化向导，在单事务内原子完成“新建/复用站点 → 复用/创建楼栋与单/多楼层 → 创建机房（或直接挂靠楼层）→ 自动创建 2D/3D 空间平面图 → 批量生成机柜并自动按排布放至平面图”。
- **鉴权与权限**：需 `Operator` 及以上角色；复用已有站点时需具备目标站点的 `rack` `create` 权限；传入 `new_site_name` 时在当前用户写租户下自动创建新站点。
- **限额与约束**：`location_type` 仅允许 `server_room` / `telecom_closet` / `workshop` / `zone`；单机房自动生成机柜总数上限为 **64** 台（`custom_racks` 累加超 64 时截断，或 `rack_count` 范围 `0..64`）；完成后失效 `rack_page` 与 `references` 缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/locations/quick-room`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Body | 否 | `string \| null` | 已有站点 ID（未传 `new_site_name` 时生效），最大 128 字符 |
| `new_site_name` | Body | 否 | `string \| null` | 若非空则新建站点并以此作为目标站点，最大 100 字符 |
| `new_site_city` | Body | 否 | `string` | 新建站点所在城市，最大 100 字符，默认 `""` |
| `building_id` | Body | 否 | `string \| null` | 复用已有楼栋 ID（须属于目标站点），最大 128 字符 |
| `building_name` | Body | 否 | `string \| null` | 未传 `building_id` 时复用/创建的楼栋名（默认 `"默认楼栋"`），最大 128 字符 |
| `floor_id` | Body | 否 | `string \| null` | 复用已有主楼层 ID（须属于目标站点），最大 128 字符 |
| `floor_name` | Body | 否 | `string \| null` | 未传 `floor_id` 时复用/创建的主楼层名（默认 `"1F"`），最大 128 字符 |
| `extra_floor_names` | Body | 否 | `string[]` | 额外同时创建的同楼栋楼层名列表，最多 32 项，默认 `[]` |
| `floor_rooms` | Body | 否 | `object[]` | 按楼层批量指定机房清单（最多 32 项），每项含 `floor_name`（`string`，1–128 字符）与 `room_names`（`string[]`，最多 24 项） |
| `apply_to_all_new_floors` | Body | 否 | `boolean` | 未传 `floor_rooms` 时，是否将机房创建到所有新建楼层，默认 `false` |
| `attach_to_floor` | Body | 否 | `boolean` | 为 `true` 时直接将平面图与机柜挂靠在楼层节点（不创建独立房间节点），默认 `false` |
| `room_name` | Body | 否 | `string \| null` | 机房名称（`attach_to_floor=false` 且未传 `floor_rooms` 时必填），最大 128 字符，默认 `""` |
| `location_type` | Body | 否 | `string` | 房间类型：`server_room` / `telecom_closet` / `workshop` / `zone`，默认 `server_room` |
| `width_m` | Body | 否 | `number` | 平面图宽度（米），范围 `(0, 5000]`，默认 `16.0` |
| `depth_m` | Body | 否 | `number` | 平面图进深（米），范围 `(0, 5000]`，默认 `12.0` |
| `rack_count` | Body | 否 | `integer` | 统一规格自动生成机柜数量（仅 `custom_racks` 为空时生效），范围 `0..64`，默认 `0` |
| `rack_rows` | Body | 否 | `integer` | 统一规格排数，范围 `1..8`，默认 `2` |
| `rack_prefix` | Body | 否 | `string` | 机柜命名前缀，最大 32 字符，默认 `"R"` |
| `rack_total_u` | Body | 否 | `integer` | 统一规格机柜 U 高，范围 `6..60`，默认 `42` |
| `custom_racks` | Body | 否 | `object[]` | 自定义分组机柜规格数组（最多 16 组，优先于 `rack_count`），每组含 `prefix`（`string`，1–32 字符，默认 `"R"`）、`count`（`integer`，`1..64`）、`total_u`（`integer`，`6..60`）、`width_mm`（`integer`，`300..1600`）、`depth_mm`（`integer`，`400..1600`）、`power_capacity_watts`（`integer \| null`，`0..100000`）、`row_label`（`string \| null`，最大 16 字符）、`description`（`string`，最大 200 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.site` | `object` | 最终所属站点对象 |
| `data.building` | `object` | 楼栋位置对象 |
| `data.floor` | `object` | 主楼层位置对象 |
| `data.extra_floors` | `object[]` | 额外创建的楼层对象数组 |
| `data.room` | `object` | 主机房对象（含内嵌 `plan` 对象） |
| `data.rooms` | `object[]` | 本次创建的全部机房对象数组（每项含 `plan`） |
| `data.plan` | `object` | 主平面图对象 |
| `data.plans` | `object[]` | 本次创建的全部平面图对象数组 |
| `data.racks` | `object[]` | 本次自动创建并布放的全部机柜对象数组 |
| `data.created_site` | `boolean` | 本次是否新建了站点 |
| `message` | `string` | 固定为 `"Server room created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/locations/quick-room" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "site_id": "site_dc1",
    "building_name": "A栋",
    "floor_name": "4F",
    "room_name": "灾备机房",
    "location_type": "server_room",
    "width_m": 18.0,
    "depth_m": 12.0,
    "rack_count": 4,
    "rack_rows": 2,
    "rack_prefix": "DR",
    "rack_total_u": 42
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/locations/quick-room",
    json_body={
        "site_id": "site_dc1",
        "building_name": "A栋",
        "floor_name": "4F",
        "room_name": "灾备机房",
        "location_type": "server_room",
        "width_m": 18.0,
        "depth_m": 12.0,
        "rack_count": 4,
        "rack_rows": 2,
        "rack_prefix": "DR",
        "rack_total_u": 42,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "site": { "id": "site_dc1", "site_name": "上海一区机房" },
    "building": { "id": "loc_bld_01", "name": "A栋", "location_type": "building" },
    "floor": { "id": "loc_flr_04", "name": "4F", "location_type": "floor" },
    "extra_floors": [],
    "room": { "id": "loc_room_04", "name": "灾备机房", "location_type": "server_room", "plan": { "id": "plan_04", "width_m": 18.0, "depth_m": 12.0 } },
    "rooms": [{ "id": "loc_room_04", "name": "灾备机房" }],
    "plan": { "id": "plan_04", "name": "灾备机房", "width_m": 18.0, "depth_m": 12.0 },
    "plans": [{ "id": "plan_04", "name": "灾备机房" }],
    "racks": [
      { "id": "rack_dr_a01", "name": "DR-A01", "total_u": 42 },
      { "id": "rack_dr_a02", "name": "DR-A02", "total_u": 42 },
      { "id": "rack_dr_b01", "name": "DR-B01", "total_u": 42 },
      { "id": "rack_dr_b02", "name": "DR-B02", "total_u": 42 }
    ],
    "created_site": false
  },
  "message": "Server room created"
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "ROOM_NAME_REQUIRED",
    "message": "room_name is required when attach_to_floor is false",
    "details": {}
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `SITE_NOT_FOUND` / `LOCATION_NOT_FOUND` | 指定的站点、楼栋或楼层不存在 |
| `409` | `RACK_NAME_CONFLICT` / `LOCATION_CODE_CONFLICT` | 自动生成的机柜名或位置编码与现有数据冲突 |
| `422` | `SITE_MISMATCH` / `ROOM_NAME_REQUIRED` / `INVALID_LOCATION_TYPE` | 楼栋/楼层不属于目标站点、缺少机房名或房间类型非法 |

---

## 审计机柜位置迁移就绪度（`GET /api/locations/migration/audit`）

### 1. 接口描述
- **功能说明**：只读巡检历史机柜的 `location_id` 绑定状态、空站点机柜、`room` 与 `room_name` 冲突机柜及重复资产绑定，输出是否满足安全回填条件（`ready_for_backfill`）。
- **鉴权与权限**：需 `Operator` 及以上角色；传 `site_id` 时校验目标站点 `rack` `update` 权限，未传时按用户可写站点范围审计。
- **限额与约束**：无副作用，不修改数据库。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/locations/migration/audit`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 可选按单个站点 ID 审计，最大 128 字符，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.total_racks` | `integer` | 范围内机柜总数 |
| `data.mapped_racks` | `integer` | 已绑定 `location_id` 的机柜数 |
| `data.unmapped_racks` | `integer` | 未绑定 `location_id` 的机柜数 |
| `data.empty_site_racks` | `integer` | 缺少 `site_id` 的异常机柜数 |
| `data.ambiguous_room_racks` | `integer` | `room` 与 `room_name` 不一致的歧义机柜数 |
| `data.ambiguous_racks` | `object[]` | 歧义机柜明细数组，每项含 `rack_id`、`rack_code`、`room`、`room_name` |
| `data.total_assets` | `integer` | 范围内物理资产总数 |
| `data.total_rack_devices` | `integer` | 范围内机柜上架设备总数 |
| `data.total_odf_frames` | `integer` | 范围内 ODF 配线架总数 |
| `data.duplicate_asset_bindings` | `integer` | 被多次绑定的资产数 |
| `data.ready_for_backfill` | `boolean` | 是否就绪（`empty_site_racks == 0` 且 `duplicate_asset_bindings == 0`） |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/locations/migration/audit?site_id=site_dc1" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/locations/migration/audit", params={"site_id": "site_dc1"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "total_racks": 20,
    "mapped_racks": 18,
    "unmapped_racks": 2,
    "empty_site_racks": 0,
    "ambiguous_room_racks": 0,
    "ambiguous_racks": [],
    "total_assets": 120,
    "total_rack_devices": 95,
    "total_odf_frames": 4,
    "duplicate_asset_bindings": 0,
    "ready_for_backfill": true
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Forbidden"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `LOCATION_VALIDATION_ERROR` | 指定的 `site_id` 无效或不存在 |

---

## 执行历史机柜位置回填迁移（`POST /api/locations/migration/backfill`）

### 1. 接口描述
- **功能说明**：根据历史机柜的 `floor`、`room` 文本字段确定性地查找或创建对应空间位置节点并回填 `racks.location_id`，同时在 `rack_location_backfill_records` 表留痕；支持 `dry_run=true` 基于数据库 `SAVEPOINT` 预检回滚（零副作用）。
- **鉴权与权限**：需 `Administrator` 角色，且受目标站点写范围校验。
- **限额与约束**：仅正式执行（`dry_run=false`）时提交事务并失效 `rack_page` 缓存；遇到 `room`/`room_name` 冲突、空 `site_id` 或多同名机房无楼层消歧时标记为 `ambiguous` 而不强行修改。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/locations/migration/backfill`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Body | 否 | `string \| null` | 可选限定单个站点 ID 执行回填，最大 128 字符 |
| `dry_run` | Body | 否 | `boolean` | 为 `true` 时使用事务 `SAVEPOINT` 预演并回滚，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.dry_run` | `boolean` | 是否为预检模式 |
| `data.processed_racks` | `integer` | 本次处理的未映射机柜总数 |
| `data.mapped_count` | `integer` | 成功映射到位置的机柜数 |
| `data.unassigned_count` | `integer` | 因 `floor` 与 `room` 均为空而保持未分配的机柜数 |
| `data.ambiguous_count` | `integer` | 因歧义或缺少站点而跳过的机柜数 |
| `data.already_mapped_count` | `integer` | 执行前已绑定位置而跳过的机柜数 |
| `data.records` | `object[]` | 逐台处理记录：`rack_id`、`status`（`mapped`/`unassigned`/`ambiguous`）、`location_id`（`string \| null`）、`reason` |
| `message` | `string` | 固定为 `"Rack location backfill completed"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/locations/migration/backfill" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "site_id": "site_dc1", "dry_run": true }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/locations/migration/backfill",
    json_body={"site_id": "site_dc1", "dry_run": True},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "dry_run": true,
    "processed_racks": 2,
    "mapped_count": 2,
    "unassigned_count": 0,
    "ambiguous_count": 0,
    "already_mapped_count": 18,
    "records": [
      { "rack_id": "rack_legacy_01", "status": "mapped", "location_id": "loc_room_01", "reason": "Deterministic backfill from legacy floor/room" }
    ]
  },
  "message": "Rack location backfill completed"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient role permissions"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `LOCATION_VALIDATION_ERROR` | 指定的 `site_id` 无效或不存在 |

---

## 查询单个空间位置详情（`GET /api/locations/{location_id}`）

### 1. 接口描述
- **功能说明**：按位置 ID 获取单个空间位置节点的详细属性与版本号（`revision`）。
- **鉴权与权限**：需 `Viewer` 及以上角色，且对该位置所属站点具备 `rack` 资源的 `view` 权限。
- **限额与约束**：不存在返回 `404 LOCATION_NOT_FOUND`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/locations/{location_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `location_id` | Path | 是 | `string` | 空间位置 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 位置对象（含 `id`、`tenant_id`、`site_id`、`site_code`、`site_name`、`parent_id`、`location_type`、`code`、`name`、`status`、`revision`、`metadata`、`created_at`、`updated_at`） |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/locations/loc_room_01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/locations/loc_room_01")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "loc_room_01",
    "tenant_id": "tenant-default",
    "site_id": "site_dc1",
    "site_code": "DC-SH-01",
    "site_name": "上海一区机房",
    "parent_id": "loc_flr_03",
    "location_type": "server_room",
    "code": "RM-3F-A",
    "name": "核心机房A",
    "status": "active",
    "revision": 2,
    "metadata": {}
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "LOCATION_NOT_FOUND",
    "message": "Location not found: loc_missing",
    "details": { "location_id": "loc_missing" }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `LOCATION_NOT_FOUND` | 指定空间位置不存在 |

---

## 局部更新空间位置属性（`PATCH /api/locations/{location_id}`）

### 1. 接口描述
- **功能说明**：更新指定位置节点的名称、编码、类型、状态或元数据；若修改了 `name` 或 `location_type`，自动向下游整棵子树关联机柜投影更新 `floor`/`room`/`room_name`。支持基于 `expected_revision` 的乐观锁并发控制。
- **鉴权与权限**：需 `Operator` 及以上角色，且对目标位置具备 `rack` 资源的 `update` 权限。
- **限额与约束**：**显式禁止**通过 `PATCH` 修改 `parent_id` 或 `site_id`（即使值为 `null`，只要在请求体中出现即返回 `422 LOCATION_MOVE_REQUIRED`；调整父子关系请改用 `PUT /api/locations/{location_id}` 或 `POST /api/locations/{location_id}/move`）。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/locations/{location_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `location_id` | Path | 是 | `string` | 空间位置 ID |
| `expected_revision` | Body | 否 | `integer \| null` | 乐观锁期望版本号（`>= 1`），不匹配返回 `409 REVISION_CONFLICT` |
| `name` | Body | 否 | `string \| null` | 新名称，1–128 字符 |
| `code` | Body | 否 | `string \| null` | 新编码（同站点唯一），1–64 字符 |
| `location_type` | Body | 否 | `string \| null` | 新位置类型（枚举同创建接口），1–64 字符 |
| `status` | Body | 否 | `string \| null` | 新状态：`active` / `planned` / `decommissioned`，1–32 字符 |
| `metadata` | Body | 否 | `object \| null` | 替换扩展元数据对象 |
| `parent_id` | Body | 否 | `string \| null` | 禁止在 `PATCH` 中传入，传入触发 `422 LOCATION_MOVE_REQUIRED` |
| `site_id` | Body | 否 | `string \| null` | 禁止在 `PATCH` 中传入，传入触发 `422 LOCATION_MOVE_REQUIRED` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 更新后的位置对象（`revision` 递增 1） |
| `message` | `string` | 固定为 `"Location updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/locations/loc_room_01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "expected_revision": 2,
    "name": "核心网络机房A"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.patch(
    "/api/locations/loc_room_01",
    json_body={"expected_revision": 2, "name": "核心网络机房A"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "loc_room_01",
    "name": "核心网络机房A",
    "revision": 3
  },
  "message": "Location updated"
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "LOCATION_MOVE_REQUIRED",
    "message": "parent_id and site_id cannot be edited via PATCH; use /move within a site"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `LOCATION_NOT_FOUND` | 位置不存在 |
| `409` | `REVISION_CONFLICT` / `LOCATION_CODE_CONFLICT` | 乐观锁版本冲突或编码冲突 |
| `422` | `LOCATION_MOVE_REQUIRED` / `INVALID_LOCATION_NAME` / `INVALID_LOCATION_CODE` / `INVALID_LOCATION_TYPE` / `INVALID_LOCATION_STATUS` | 试图在 `PATCH` 中改父节点/站点，或字段值非法 |

---

## 原子编辑并可选移动空间位置（`PUT /api/locations/{location_id}`）

### 1. 接口描述
- **功能说明**：在单个数据库事务中原子执行位置属性更新和/或同站点（或同租户跨站点）父节点调整（`move_parent=true` 或显式传入 `parent_id`），并同步更新整棵子树的机柜投影与乐观锁版本号。
- **鉴权与权限**：需 `Operator` 及以上角色，且对原位置与目标新父位置（如变更父节点）均具备 `rack` 资源的 `update` 权限。
- **限额与约束**：若仅做乐观锁校验而无实际变更但版本不匹配，仍返回 `409 REVISION_CONFLICT`；移动不可形成环路。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/locations/{location_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `location_id` | Path | 是 | `string` | 空间位置 ID |
| `expected_revision` | Body | 否 | `integer \| null` | 乐观锁期望版本号（`>= 1`） |
| `name` | Body | 否 | `string \| null` | 名称，1–128 字符 |
| `code` | Body | 否 | `string \| null` | 编码，1–64 字符 |
| `location_type` | Body | 否 | `string \| null` | 位置类型，1–64 字符 |
| `status` | Body | 否 | `string \| null` | 状态，1–32 字符 |
| `metadata` | Body | 否 | `object \| null` | 元数据对象 |
| `parent_id` | Body | 否 | `string \| null` | 目标父位置 ID（传 `null` 或 `""` 且配合 `move_parent=true` 或显式传键可移至站点根层级），最大 128 字符 |
| `move_parent` | Body | 否 | `boolean` | 显式声明执行父节点移动操作，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 更新/移动后的位置对象 |
| `message` | `string` | 固定为 `"Location updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/locations/loc_room_01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "expected_revision": 3,
    "name": "核心网络机房A",
    "parent_id": "loc_flr_04",
    "move_parent": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/locations/loc_room_01",
    json_body={
        "expected_revision": 3,
        "name": "核心网络机房A",
        "parent_id": "loc_flr_04",
        "move_parent": True,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "loc_room_01",
    "parent_id": "loc_flr_04",
    "name": "核心网络机房A",
    "revision": 4
  },
  "message": "Location updated"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "LOCATION_CYCLE_DETECTED",
    "message": "Cannot move a location under itself or one of its descendants",
    "details": { "location_id": "loc_bld_01", "new_parent_id": "loc_flr_03" }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `LOCATION_NOT_FOUND` | 原位置或目标父位置不存在 |
| `409` | `REVISION_CONFLICT` / `LOCATION_CODE_CONFLICT` / `LOCATION_CYCLE_DETECTED` / `CROSS_TENANT_MOVE_DENIED` / `RACK_NAME_CONFLICT` | 版本冲突、编码冲突、父子成环、跨租户移动或跨站点后机柜重名 |
| `422` | `INVALID_LOCATION_NAME` / `INVALID_LOCATION_CODE` / `INVALID_LOCATION_TYPE` / `INVALID_LOCATION_STATUS` | 属性字段校验失败 |

---

## 移动或跨站点迁移空间位置子树（`POST /api/locations/{location_id}/move`）

### 1. 接口描述
- **功能说明**：将指定空间位置及其全部后代子树移动到新父节点下或同租户下的另一站点（支持移至站点根节点）；跨站点迁移时自动校验目标站点机柜重名、消解位置编码冲突、同步迁移子树内机柜与 2D 平面图所属站点并清理旧站点的过期外部锚点。
- **鉴权与权限**：需 `Operator` 及以上角色，且对原位置以及目标父位置或目标站点（`new_site_id`）均具备 `rack` 资源的 `update` 权限。
- **限额与约束**：禁止跨租户移动（`409 CROSS_TENANT_MOVE_DENIED`）；禁止移动到自身或自身后代节点下（`409 LOCATION_CYCLE_DETECTED`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/locations/{location_id}/move`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `location_id` | Path | 是 | `string` | 待移动的空间位置 ID |
| `new_parent_id` | Body | 否 | `string \| null` | 新父位置 ID（传 `null` 表示移至目标站点根节点），最大 128 字符 |
| `new_site_id` | Body | 否 | `string \| null` | 目标站点 ID（若同时传 `new_parent_id` 须与父位置站点一致），最大 128 字符 |
| `expected_revision` | Body | 否 | `integer \| null` | 乐观锁期望版本号（`>= 1`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 移动后的位置对象 |
| `message` | `string` | 固定为 `"Location moved"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/locations/loc_room_01/move" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "new_parent_id": "loc_flr_04",
    "expected_revision": 4
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/locations/loc_room_01/move",
    json_body={"new_parent_id": "loc_flr_04", "expected_revision": 4},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "loc_room_01",
    "site_id": "site_dc1",
    "parent_id": "loc_flr_04",
    "revision": 5
  },
  "message": "Location moved"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "RACK_NAME_CONFLICT",
    "message": "Target site already has rack(s) with the same name: A-01",
    "details": { "conflicting_racks": ["A-01"], "new_site_id": "site_dc2" }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `LOCATION_NOT_FOUND` / `TARGET_SITE_NOT_FOUND` | 源位置、目标父位置或目标站点不存在 |
| `409` | `REVISION_CONFLICT` / `CROSS_TENANT_MOVE_DENIED` / `SITE_PARENT_MISMATCH` / `LOCATION_CYCLE_DETECTED` / `RACK_NAME_CONFLICT` | 版本冲突、跨租户移动、父节点与站点不匹配、成环或目标站点机柜名冲突 |

---

## 删除空间位置节点（`DELETE /api/locations/{location_id}`）

### 1. 接口描述
- **功能说明**：删除指定空间位置节点。默认安全模式（`cascade_empty=false`）仅允许删除无子节点、无绑定机柜、无平面图布局元素且未被外部平面图锚定的空叶节点；当 `cascade_empty=true` 时，若整棵子树下的所有机柜均无已上架设备，则原子级联删除整棵子树及其空机柜与平面图。
- **鉴权与权限**：需 `Operator` 及以上角色，且对目标位置具备 `rack` 资源的 `delete` 权限。
- **限额与约束**：即使开启 `cascade_empty=true`，只要子树内任一机柜仍有已上架设备即拒绝删除并返回 `409 LOCATION_HAS_DEVICES`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/locations/{location_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `location_id` | Path | 是 | `string` | 空间位置 ID |
| `cascade_empty` | Query | 否 | `boolean` | 为 `true` 时允许原子级联删除零上架设备的整棵空子树（含空机柜与平面图），默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object \| null` | 固定为 `null` |
| `message` | `string` | 固定为 `"Location deleted"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/locations/loc_room_04?cascade_empty=true" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/locations/loc_room_04", params={"cascade_empty": "true"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": null,
  "message": "Location deleted"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "LOCATION_HAS_DEVICES",
    "message": "Cannot delete location while 6 installed device(s) remain inside its racks",
    "details": { "location_id": "loc_room_01", "device_count": 6 }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `LOCATION_NOT_FOUND` | 指定空间位置不存在 |
| `409` | `LOCATION_IN_USE` | `cascade_empty=false` 时节点仍包含子节点、机柜、平面图元素或被外部锚定 |
| `409` | `LOCATION_HAS_DEVICES` | `cascade_empty=true` 时子树机柜内仍存在已上架设备 |

---

## 获取空间位置子树统计概览（`GET /api/locations/{location_id}/overview`）

### 1. 接口描述
- **功能说明**：聚合汇总指定空间位置及其全部后代子树的下级位置数、机柜数、已上架设备数、U 位容量/利用率及额定/当前功耗统计。
- **鉴权与权限**：需 `Viewer` 及以上角色，且对目标位置具备 `rack` 资源的 `view` 权限。
- **限额与约束**：若位置树存在循环引用返回 `409 LOCATION_CYCLE_DETECTED`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/locations/{location_id}/overview`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `location_id` | Path | 是 | `string` | 空间位置 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.location` | `object` | 当前空间位置对象 |
| `data.descendant_location_count` | `integer` | 后代子位置总数（不含自身） |
| `data.rack_count` | `integer` | 子树内机柜总数 |
| `data.device_count` | `integer` | 子树内已上架设备总数 |
| `data.total_u` | `integer` | 子树总 U 位 |
| `data.used_u` | `integer` | 子树已用 U 位 |
| `data.available_u` | `integer` | 子树剩余可用 U 位 |
| `data.u_utilization_pct` | `number` | U 位利用率百分比（保留 2 位小数，`total_u=0` 时为 `0.0`） |
| `data.power_capacity_watts` | `integer` | 子树总供电容量（W） |
| `data.current_power_w` | `integer` | 子树当前功耗汇总（W） |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/locations/loc_bld_01/overview" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/locations/loc_bld_01/overview")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "location": { "id": "loc_bld_01", "name": "A栋", "location_type": "building" },
    "descendant_location_count": 3,
    "rack_count": 12,
    "device_count": 68,
    "total_u": 504,
    "used_u": 190,
    "available_u": 314,
    "u_utilization_pct": 37.7,
    "power_capacity_watts": 96000,
    "current_power_w": 24500
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "LOCATION_NOT_FOUND",
    "message": "Location not found: loc_missing",
    "details": { "location_id": "loc_missing" }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `LOCATION_NOT_FOUND` | 指定空间位置不存在 |
| `409` | `LOCATION_CYCLE_DETECTED` | 位置层级存在环路或超过最大递归深度（32 层） |

---

> **模块三：2D/3D 空间平面布局与底图标定（`backend/api/spatial.py`，8 个接口）**

## 查询空间平面图列表（`GET /api/spatial/plans`）

### 1. 接口描述
- **功能说明**：查询当前用户授权范围内的 2D/3D 空间平面图列表，支持按站点、关联位置节点及平面图类型筛选。
- **鉴权与权限**：需 `Viewer` 及以上角色；按 `rack` 资源的 `view` 范围（租户与授权站点 `allowed_site_ids`）过滤。
- **限额与约束**：无分页参数，返回全部匹配项并按 `site_code`、`plan_kind`、`name`、`id` 升序排列；启用 `rack_page` 读缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/spatial/plans`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤，最大 128 字符，默认 `""` |
| `location_id` | Query | 否 | `string` | 按关联空间位置 ID 过滤，最大 128 字符，默认 `""` |
| `plan_kind` | Query | 否 | `string` | 按平面图类型过滤（`room` / `floor` / `campus`，忽略大小写），最大 32 字符，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object[]` | 空间平面图数组，每项含 `id`、`tenant_id`、`site_id`、`site_code`、`site_name`、`site_tenant_id`、`location_id`（`string \| null`）、`location_name`（`string \| null`）、`location_type`（`string \| null`）、`plan_kind`、`name`、`width_m`（`number`）、`depth_m`（`number`）、`origin_x_m`（`number`）、`origin_y_m`（`number`）、`axis_convention`、`meters_per_px`（`number \| null`）、`calibrated`（`boolean`）、`rotation_deg`（`number`）、`background_storage_key`、`has_background`（`boolean`）、`background_width_px`（`integer \| null`）、`background_height_px`（`integer \| null`）、`calibration_revision`（`integer`）、`revision`（`integer`）、`created_at`、`updated_at` |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/spatial/plans?site_id=site_dc1&plan_kind=room" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/spatial/plans", params={"site_id": "site_dc1", "plan_kind": "room"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "plan_01",
      "tenant_id": "tenant-default",
      "site_id": "site_dc1",
      "site_code": "DC-SH-01",
      "site_name": "上海一区机房",
      "location_id": "loc_room_01",
      "location_name": "核心机房A",
      "location_type": "server_room",
      "plan_kind": "room",
      "name": "核心机房A",
      "width_m": 16.0,
      "depth_m": 12.0,
      "origin_x_m": 0.0,
      "origin_y_m": 0.0,
      "axis_convention": "right_forward_up",
      "meters_per_px": null,
      "calibrated": false,
      "rotation_deg": 0.0,
      "background_storage_key": "",
      "has_background": false,
      "background_width_px": null,
      "background_height_px": null,
      "calibration_revision": 1,
      "revision": 2,
      "created_at": "2026-10-01T08:00:00+00:00",
      "updated_at": "2026-12-20T09:15:00+00:00"
    }
  ],
  "message": ""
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

## 创建空间平面图（`POST /api/spatial/plans`）

### 1. 接口描述
- **功能说明**：在指定站点（及可选空间位置节点）下创建一张新的 2D/3D 共享空间平面图，并写入 `spatial_change_log` 变更日志。
- **鉴权与权限**：需 `Operator` 及以上角色，且对目标 `site_id` 具备 `rack` 资源的 `create` 权限。
- **限额与约束**：同一 `location_id` 仅允许关联一张平面图（重复创建返回 `409 PLAN_ALREADY_EXISTS`）；`width_m`、`depth_m` 与可选 `meters_per_px` 必须为严格大于 `0` 的有限浮点数（拒绝 `NaN`/`Inf`）；完成后失效 `rack_page` 缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/spatial/plans`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Body | 是 | `string` | 所属站点 ID，1–128 字符 |
| `location_id` | Body | 否 | `string \| null` | 绑定的空间位置节点 ID（须与平面图同租户、同站点），最大 128 字符 |
| `plan_kind` | Body | 否 | `string` | 平面图类型：`room` / `floor` / `campus`，最大 32 字符，默认 `"room"` |
| `name` | Body | 是 | `string` | 平面图名称，1–128 字符 |
| `width_m` | Body | 是 | `number` | 平面图宽度（米），有限正数 `> 0` |
| `depth_m` | Body | 是 | `number` | 平面图进深（米），有限正数 `> 0` |
| `origin_x_m` | Body | 否 | `number` | 原点 X 坐标偏移（米），有限数，默认 `0.0` |
| `origin_y_m` | Body | 否 | `number` | 原点 Y 坐标偏移（米），有限数，默认 `0.0` |
| `axis_convention` | Body | 否 | `string` | 坐标系约定（当前仅允许 `right_forward_up`），最大 64 字符，默认 `"right_forward_up"` |
| `meters_per_px` | Body | 否 | `number \| null` | 底图比例尺（米/像素），若提供须为有限正数 `> 0` |
| `rotation_deg` | Body | 否 | `number` | 平面图旋转角度（度），有限数，默认 `0.0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 新建空间平面图对象（字段同 `GET /api/spatial/plans` 列表项） |
| `message` | `string` | 固定为 `"Spatial plan created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/spatial/plans" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "site_id": "site_dc1",
    "location_id": "loc_room_02",
    "plan_kind": "room",
    "name": "核心机房B",
    "width_m": 20.0,
    "depth_m": 15.0
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/spatial/plans",
    json_body={
        "site_id": "site_dc1",
        "location_id": "loc_room_02",
        "plan_kind": "room",
        "name": "核心机房B",
        "width_m": 20.0,
        "depth_m": 15.0,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "plan_02",
    "site_id": "site_dc1",
    "location_id": "loc_room_02",
    "plan_kind": "room",
    "name": "核心机房B",
    "width_m": 20.0,
    "depth_m": 15.0,
    "axis_convention": "right_forward_up",
    "calibrated": false,
    "has_background": false,
    "calibration_revision": 1,
    "revision": 1
  },
  "message": "Spatial plan created"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "PLAN_ALREADY_EXISTS",
    "message": "A spatial plan already exists for this location",
    "details": { "location_id": "loc_room_02", "plan_id": "plan_02" }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `SITE_NOT_FOUND` / `LOCATION_NOT_FOUND` | 所属站点或关联位置节点不存在 |
| `409` | `PLAN_ALREADY_EXISTS` | 该位置节点已存在空间平面图 |
| `422` | `INVALID_PLAN_KIND` / `INVALID_PLAN_NAME` / `INVALID_AXIS_CONVENTION` / `INVALID_GEOMETRY` / `CROSS_SITE_LOCATION` | 类型/名称/坐标系非法、几何数值非有限正数或位置跨站点/跨租户 |

---

## 按位置节点查询空间平面图（`GET /api/spatial/locations/{location_id}/plan`）

### 1. 接口描述
- **功能说明**：根据空间位置节点 ID 查询其绑定的唯一 2D/3D 空间平面图元数据。
- **鉴权与权限**：需 `Viewer` 及以上角色，且对目标位置节点与平面图均具备 `rack` 资源的 `view` 权限。
- **限额与约束**：位置节点或对应平面图不存在均返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/spatial/locations/{location_id}/plan`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `location_id` | Path | 是 | `string` | 空间位置节点 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 空间平面图元数据对象（字段同 `GET /api/spatial/plans` 列表项） |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/spatial/locations/loc_room_01/plan" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/spatial/locations/loc_room_01/plan")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "plan_01",
    "site_id": "site_dc1",
    "location_id": "loc_room_01",
    "plan_kind": "room",
    "name": "核心机房A",
    "width_m": 16.0,
    "depth_m": 12.0,
    "calibrated": false,
    "has_background": false,
    "revision": 2
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "PLAN_NOT_FOUND",
    "message": "No spatial plan found for location: loc_empty",
    "details": { "location_id": "loc_empty" }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `LOCATION_NOT_FOUND` / `PLAN_NOT_FOUND` | 空间位置不存在或该位置尚未创建平面图 |

---

## 更新空间平面图基础尺寸与名称（`PATCH /api/spatial/plans/{plan_id}`）

### 1. 接口描述
- **功能说明**：局部更新指定空间平面图的名称、`width_m` 或 `depth_m`，并自动将 `revision` 递增 1。
- **鉴权与权限**：需 `Operator` 及以上角色，且对目标平面图具备 `rack` 资源的 `update` 权限。
- **限额与约束**：`width_m` 与 `depth_m` 须在 `(0, 5000]` 米范围内；完成后失效 `rack_page` 缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/spatial/plans/{plan_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `plan_id` | Path | 是 | `string` | 空间平面图 ID |
| `name` | Body | 否 | `string \| null` | 平面图名称，1–128 字符 |
| `width_m` | Body | 否 | `number \| null` | 平面图宽度（米），范围 `(0, 5000]` |
| `depth_m` | Body | 否 | `number \| null` | 平面图进深（米），范围 `(0, 5000]` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 更新后的平面图对象 |
| `message` | `string` | 固定为 `"Spatial plan updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/spatial/plans/plan_01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "name": "核心网络机房A", "width_m": 18.0, "depth_m": 14.0 }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.patch(
    "/api/spatial/plans/plan_01",
    json_body={"name": "核心网络机房A", "width_m": 18.0, "depth_m": 14.0},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "plan_01",
    "name": "核心网络机房A",
    "width_m": 18.0,
    "depth_m": 14.0,
    "revision": 3
  },
  "message": "Spatial plan updated"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "PLAN_NOT_FOUND",
    "message": "Spatial plan not found: plan_missing",
    "details": { "plan_id": "plan_missing" }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `PLAN_NOT_FOUND` | 平面图不存在 |
| `422` | `INVALID_PLAN_NAME` / `INVALID_PLAN_DIMENSIONS` | 名称为空/超长，或宽高不在 `(0, 5000]` 范围内 |

---

## 获取空间平面图完整 2D/3D 布局（`GET /api/spatial/plans/{plan_id}/layout`）

### 1. 接口描述
- **功能说明**：获取指定平面图元数据、全部布局元素（含自动投影的 Y-up 3D 世界坐标 `world_3d`）以及服务端实时计算的 3D AABB 碰撞对列表（`collisions`）。
- **鉴权与权限**：需 `Viewer` 及以上角色，且对目标平面图具备 `rack` 资源的 `view` 权限。
- **限额与约束**：仅返回已持久化的布局元素，只读无副作用。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/spatial/plans/{plan_id}/layout`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `plan_id` | Path | 是 | `string` | 空间平面图 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.plan` | `object` | 平面图元数据对象 |
| `data.plan_id` | `string` | 平面图 ID |
| `data.revision` | `integer` | 布局当前版本号 |
| `data.calibration_revision` | `integer` | 底图标定版本号 |
| `data.calibrated` | `boolean` | 是否已标定 `meters_per_px` |
| `data.items` | `object[]` | 布局元素数组，每项含 `id`、`plan_id`、`item_type`、`label`、`rack_id`、`asset_id`、`odf_frame_id`、`anchor_location_id`、`x_m`、`y_m`、`z_m`、`width_m`、`depth_m`、`height_m`、`rotation_deg`、`mount_surface`、`is_authoritative`（`boolean`）、`metadata`（`object`）、`revision`（`integer`）、`world_3d`（`object`：`x`、`y`、`z`、`width`、`height`、`depth`、`rotation_y_rad`）、`created_at`、`updated_at` |
| `data.collisions` | `object[]` | 检测到的碰撞对列表，每项含 `item_a_id`、`item_b_id`、`item_a_label`、`item_b_label`、`item_a_type`、`item_b_type` |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/spatial/plans/plan_01/layout" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/spatial/plans/plan_01/layout")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "plan": { "id": "plan_01", "name": "核心机房A", "width_m": 16.0, "depth_m": 12.0, "revision": 3 },
    "plan_id": "plan_01",
    "revision": 3,
    "calibration_revision": 1,
    "calibrated": false,
    "items": [
      {
        "id": "item_rack_a01",
        "plan_id": "plan_01",
        "item_type": "rack",
        "label": "A-01",
        "rack_id": "rack_01j9a01",
        "asset_id": null,
        "odf_frame_id": null,
        "anchor_location_id": null,
        "x_m": 4.0,
        "y_m": 3.0,
        "z_m": 0.0,
        "width_m": 0.6,
        "depth_m": 1.0,
        "height_m": 2.0,
        "rotation_deg": 0.0,
        "mount_surface": "floor",
        "is_authoritative": true,
        "metadata": {},
        "revision": 3,
        "world_3d": { "x": 4.0, "y": 1.0, "z": 3.0, "width": 0.6, "height": 2.0, "depth": 1.0, "rotation_y_rad": -0.0 }
      }
    ],
    "collisions": []
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "PLAN_NOT_FOUND",
    "message": "Spatial plan not found: plan_missing",
    "details": { "plan_id": "plan_missing" }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `PLAN_NOT_FOUND` | 平面图不存在 |

---

## 保存空间平面图 2D/3D 布局（`PUT /api/spatial/plans/{plan_id}/layout`）

### 1. 接口描述
- **功能说明**：以全量替换语义原子保存指定平面图的布局元素列表（仅更新 `spatial_layout_items`，**不会**删除底层 CMDB 机柜或资产），支持 `expected_revision` 乐观锁与 `allow_collisions` 3D 碰撞阻断开关，并记录 `spatial_change_log`。
- **鉴权与权限**：需 `Operator` 及以上角色，且对目标平面图具备 `rack` 资源的 `update` 权限。
- **限额与约束**：同一机柜在同一或不同平面图中最多只能拥有 **1** 个 `is_authoritative=true` 的权威摆位；权威机柜必须直属该平面图对应的 `location_id`；所有关联实体（机柜、资产、ODF、锚点位置）必须与平面图同站点；完成后失效 `rack_page` 缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/spatial/plans/{plan_id}/layout`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `plan_id` | Path | 是 | `string` | 空间平面图 ID |
| `expected_revision` | Body | 否 | `integer \| null` | 乐观锁期望版本号（`>= 1`），不匹配返回 `409 REVISION_CONFLICT` |
| `allow_collisions` | Body | 否 | `boolean` | 是否允许存在可碰撞元素 3D 重叠（为 `false` 且检测到碰撞返回 `409 LAYOUT_COLLISION`），默认 `true` |
| `items` | Body | 否 | `object[]` | 布局元素全量数组，默认 `[]`；每项字段：`id`（`string \| null`，最大 128 字符，留空自动生成 UUID）、`item_type`（`string`，必填，枚举：`rack`/`odf`/`crac`/`pdu`/`ups`/`battery`/`column`/`door`/`wall`/`fire`/`console`/`hotspot`/`asset`/`fiber_tray`）、`label`（`string`，最大 160 字符）、`rack_id`（`string \| null`）、`asset_id`（`string \| null`）、`odf_frame_id`（`string \| null`）、`anchor_location_id`（`string \| null`）、`x_m`/`y_m`/`z_m`（`number`，默认 `0.0`）、`width_m`/`depth_m`/`height_m`（`number`，必填且 `> 0`）、`rotation_deg`（`number`，默认 `0.0`）、`mount_surface`（`string`，枚举：`floor`/`wall`/`pillar`/`ceiling`/`rack_mounted`，默认 `"floor"`）、`is_authoritative`（`boolean \| integer`，默认 `1`）、`metadata`（`object`，默认 `{}`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 保存后的完整布局对象（结构同 `GET /api/spatial/plans/{plan_id}/layout`） |
| `message` | `string` | 固定为 `"Spatial layout saved"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/spatial/plans/plan_01/layout" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "expected_revision": 3,
    "allow_collisions": false,
    "items": [
      {
        "item_type": "rack",
        "label": "A-01",
        "rack_id": "rack_01j9a01",
        "x_m": 4.0,
        "y_m": 3.0,
        "z_m": 0.0,
        "width_m": 0.6,
        "depth_m": 1.0,
        "height_m": 2.0,
        "rotation_deg": 0.0,
        "mount_surface": "floor",
        "is_authoritative": true
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/spatial/plans/plan_01/layout",
    json_body={
        "expected_revision": 3,
        "allow_collisions": False,
        "items": [
            {
                "item_type": "rack",
                "label": "A-01",
                "rack_id": "rack_01j9a01",
                "x_m": 4.0,
                "y_m": 3.0,
                "z_m": 0.0,
                "width_m": 0.6,
                "depth_m": 1.0,
                "height_m": 2.0,
                "rotation_deg": 0.0,
                "mount_surface": "floor",
                "is_authoritative": True,
            },
        ],
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "plan_id": "plan_01",
    "revision": 4,
    "calibration_revision": 1,
    "calibrated": false,
    "items": [
      {
        "id": "item_01",
        "item_type": "rack",
        "label": "A-01",
        "rack_id": "rack_01j9a01",
        "x_m": 4.0,
        "y_m": 3.0,
        "z_m": 0.0,
        "width_m": 0.6,
        "depth_m": 1.0,
        "height_m": 2.0,
        "rotation_deg": 0.0,
        "mount_surface": "floor",
        "is_authoritative": true,
        "revision": 4
      }
    ],
    "collisions": []
  },
  "message": "Spatial layout saved"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "LAYOUT_COLLISION",
    "message": "Spatial layout items overlap in 3D space",
    "details": { "collisions": [{ "item_a_id": "a", "item_b_id": "b", "item_a_label": "A-01", "item_b_label": "A-02", "item_a_type": "rack", "item_b_type": "rack" }] }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `PLAN_NOT_FOUND` | 平面图不存在 |
| `409` | `REVISION_CONFLICT` / `LAYOUT_COLLISION` / `RACK_ALREADY_PLACED` | 乐观锁冲突、元素 3D 碰撞（`allow_collisions=false`）或机柜已在当前/其他平面图中存在权威摆位 |
| `422` | `INVALID_LAYOUT_ITEM` / `INVALID_ITEM_TYPE` / `INVALID_MOUNT_SURFACE` / `INVALID_GEOMETRY` / `DUPLICATE_ITEM_ID` / `RACK_NOT_FOUND` / `CROSS_SITE_RACK` / `RACK_LOCATION_MISMATCH` / `LOCATION_NOT_FOUND` / `CROSS_SITE_LOCATION` / `CROSS_SITE_ASSET` / `ODF_NOT_FOUND` / `CROSS_SITE_ODF` / `INVALID_METADATA` | 元素字段非法、关联实体不存在或跨站点、权威机柜不属于当前平面图位置 |

---

## 上传空间平面图底图并标定（`POST /api/spatial/plans/{plan_id}/background`）

### 1. 接口描述
- **功能说明**：上传 PNG 或 WebP 格式的机房平面底图（通过文件魔数校验与重编码防恶意载荷），并可选同步更新比例尺（`meters_per_px`）、原点偏移与旋转角标定参数；成功上传后 `calibration_revision` 与 `revision` 均递增 1，旧底图文件会被安全清理。
- **鉴权与权限**：需 `Operator` 及以上角色，且对目标平面图具备 `rack` 资源的 `update` 权限。
- **限额与约束**：仅支持合法 **PNG** 或 **WebP**；文件大小上限 **10 MiB**（`10485760` 字节）；单边像素上限 **16,384 px**；总像素上限 **64,000,000 px**；扩展名及 `Content-Type` 必须与实际魔数一致；完成后失效 `rack_page` 缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/spatial/plans/{plan_id}/background`
- **请求头**：`Content-Type: multipart/form-data`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `plan_id` | Path | 是 | `string` | 空间平面图 ID |
| `file` | Form | 是 | `string` | 上传的 PNG 或 WebP 二进制文件（`<= 10 MiB`） |
| `meters_per_px` | Form | 否 | `number \| null` | 比例尺（米/像素），若提供须为有限正数 `> 0` |
| `origin_x_m` | Form | 否 | `number \| null` | 原点 X 偏移（米），有限数 |
| `origin_y_m` | Form | 否 | `number \| null` | 原点 Y 偏移（米），有限数 |
| `rotation_deg` | Form | 否 | `number \| null` | 底图旋转角度（度），有限数 |
| `expected_revision` | Form | 否 | `integer \| null` | 乐观锁期望版本号 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 更新后的平面图对象（含 `has_background: true`、`background_width_px`、`background_height_px`、`background_storage_key`、`calibration_revision`、`revision`） |
| `message` | `string` | 固定为 `"Spatial plan background uploaded"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/spatial/plans/plan_01/background" \
  -H "Authorization: Bearer <jwt_token>" \
  -F "file=@floorplan.png;type=image/png" \
  -F "meters_per_px=0.02" \
  -F "origin_x_m=0" \
  -F "origin_y_m=0" \
  -F "expected_revision=4"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
with open("floorplan.png", "rb") as fp:
    result = client.post(
        "/api/spatial/plans/plan_01/background",
        form_fields={
            "meters_per_px": "0.02",
            "origin_x_m": "0",
            "origin_y_m": "0",
            "expected_revision": "4",
        },
        files={"file": ("floorplan.png", fp.read(), "image/png")},
    )
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "plan_01",
    "meters_per_px": 0.02,
    "calibrated": true,
    "has_background": true,
    "background_storage_key": "a1b2c3d4e5f6.png",
    "background_width_px": 1600,
    "background_height_px": 1200,
    "calibration_revision": 2,
    "revision": 5
  },
  "message": "Spatial plan background uploaded"
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "BACKGROUND_TOO_LARGE",
    "message": "Background image exceeds 10485760 byte limit",
    "details": {}
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `PLAN_NOT_FOUND` | 平面图不存在 |
| `409` | `REVISION_CONFLICT` | 乐观锁版本号不匹配 |
| `422` | `EMPTY_BACKGROUND` / `BACKGROUND_TOO_LARGE` / `UNSUPPORTED_BACKGROUND_FORMAT` / `INVALID_BACKGROUND_DIMENSIONS` / `INVALID_GEOMETRY` | 文件为空、超 10 MiB、非合法 PNG/WebP 或魔数/MIME/扩展名不一致、像素超安全上限或标定参数非法 |

---

## 下载空间平面图底图文件（`GET /api/spatial/plans/{plan_id}/background`）

### 1. 接口描述
- **功能说明**：受鉴权保护地返回指定空间平面图当前已上传的底图二进制流（`image/png` 或 `image/webp`），并附带防嗅探与沙箱安全响应头。
- **鉴权与权限**：需 `Viewer` 及以上角色，且对目标平面图具备 `rack` 资源的 `view` 权限。
- **限额与约束**：**直接返回图片二进制流而非 JSON 信封**；强制校验存储键安全正则防路径穿越。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/spatial/plans/{plan_id}/background`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `plan_id` | Path | 是 | `string` | 空间平面图 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：
  - `Content-Type`: `image/png` 或 `image/webp`
  - `Cache-Control`: `private, max-age=300`
  - `X-Content-Type-Options`: `nosniff`
  - `Content-Security-Policy`: `default-src 'none'; sandbox`
  - `Content-Disposition`: `inline`
- **响应体**：底图原始二进制字节流。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/spatial/plans/plan_01/background" \
  -H "Authorization: Bearer <jwt_token>" \
  -o floorplan.png
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.request("GET", "/api/spatial/plans/plan_01/background")
with open("floorplan.png", "wb") as fp:
    fp.write(resp.raw_body)
```
- **成功响应示例**：
```text
HTTP/1.1 200 OK
Content-Type: image/png
Cache-Control: private, max-age=300
X-Content-Type-Options: nosniff
Content-Security-Policy: default-src 'none'; sandbox
Content-Disposition: inline

<binary PNG/WebP content>
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "BACKGROUND_NOT_FOUND",
    "message": "Spatial plan has no uploaded background image",
    "details": { "plan_id": "plan_01" }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `PLAN_NOT_FOUND` / `BACKGROUND_NOT_FOUND` / `INVALID_STORAGE_KEY` | 平面图不存在、尚未上传底图、存储文件缺失或存储键非法 |

---

> **模块四：DCIM 概览聚合与地图合规发布门禁（`backend/api/dcim.py`，5 个接口）**

## 查询地图合规注册表列表（`GET /api/dcim/maps/registry`）

### 1. 接口描述
- **功能说明**：列出全部 `MapComplianceRegistry` 地图合规注册条目及其当前发布门禁评估结果（`gate`）；默认包含 `world-globe` 条目。
- **鉴权与权限**：需 `Viewer` 及以上角色；仅 `Administrator`（或全局管理员）响应中包含内部审计举证字段（`source_url`、`review_basis_ref`、`license_evidence_ref`、`sha256`、`updated_by`），普通角色自动脱敏剔除。
- **限额与约束**：仅读取 `system_settings` 中 `dcim_map_compliance_registry` 键；若底层 JSON 损坏，自动 fail-closed 回退至安全默认禁用状态。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/dcim/maps/registry`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object[]` | 合规注册条目数组，每项含 `map_id`、`version`、`source_approval_number`（`string \| null`）、`product_approval_number`（`string \| null`）、`approval_display`（`string \| null`）、`review_status`（`pending`/`approved`/`exempt_recorded`/`rejected`）、`allowed_use_scopes`（`string[]`）、`coordinate_system`（`string \| null`）、`projection`（`string \| null`）、`valid_until`（`string \| null`）、`release_status`（`disabled`/`enabled`）、`gate`（`object`：`allowed`、`blocked_reasons`、`reason_code`）、`updated_at`（`string \| null`）；仅管理员额外返回 `source_url`、`review_basis_ref`、`license_evidence_ref`、`sha256`、`updated_by` |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/dcim/maps/registry" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/dcim/maps/registry")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "map_id": "world-globe",
      "version": "1.0.0",
      "source_approval_number": null,
      "product_approval_number": null,
      "approval_display": null,
      "review_status": "pending",
      "allowed_use_scopes": [],
      "coordinate_system": null,
      "projection": null,
      "valid_until": null,
      "release_status": "disabled",
      "gate": {
        "allowed": false,
        "blocked_reasons": [
          "RELEASE_DISABLED",
          "REVIEW_NOT_APPROVED",
          "MISSING_REVIEW_BASIS",
          "MISSING_LICENSE_EVIDENCE",
          "INVALID_OR_MISSING_SHA256",
          "MISSING_ALLOWED_USE_SCOPES",
          "MISSING_COORDINATE_SYSTEM",
          "MISSING_PROJECTION"
        ],
        "reason_code": "RELEASE_DISABLED"
      },
      "updated_at": null
    }
  ],
  "message": ""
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

## 获取 3D 地球底图合规门禁状态（`GET /api/dcim/maps/globe/status`）

### 1. 接口描述
- **功能说明**：查询 `world-globe` 3D 地球底图当前是否通过 MapComplianceRegistry 发布门禁及阻断原因列表，供前端决定是否启用 3D 地球渲染入口。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：不返回 `source_url`、`sha256` 或内部举证引用。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/dcim/maps/globe/status`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.enabled` | `boolean` | 是否允许启用 3D 地球 |
| `data.reason_code` | `string` | 放行时为 `"OK"`，阻断时为首个阻断原因码 |
| `data.blocked_reasons` | `string[]` | 全部阻断原因代码列表 |
| `data.map_id` | `string` | 固定为 `"world-globe"` |
| `data.version` | `string` | 底图版本号 |
| `data.approval_display` | `string \| null` | 审图号展示文案 |
| `data.coordinate_system` | `string \| null` | 坐标系名称 |
| `data.projection` | `string \| null` | 投影方式 |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/dcim/maps/globe/status" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/dcim/maps/globe/status")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "enabled": false,
    "reason_code": "RELEASE_DISABLED",
    "blocked_reasons": ["RELEASE_DISABLED", "REVIEW_NOT_APPROVED"],
    "map_id": "world-globe",
    "version": "1.0.0",
    "approval_display": null,
    "coordinate_system": null,
    "projection": null
  },
  "message": ""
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

## 获取已通过合规门禁的 3D 地球资产元数据（`GET /api/dcim/maps/globe/asset`）

### 1. 接口描述
- **功能说明**：返回经过合规发布门禁放行的 `world-globe` 3D 地球资产校验元数据；若未满足全部合规条件（审核状态、审图依据、授权证据、合法 SHA-256、允许范围、坐标系、投影、有效期、启用发布状态），直接 fail-closed 返回 `403 GLOBE_COMPLIANCE_BLOCKED`。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：任一合规门禁项缺失或过期即阻断。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/dcim/maps/globe/asset`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.map_id` | `string` | 固定为 `"world-globe"` |
| `data.version` | `string` | 底图版本号 |
| `data.approval_display` | `string \| null` | 审图号展示文案 |
| `data.coordinate_system` | `string` | 坐标系 |
| `data.projection` | `string` | 投影方式 |
| `data.sha256` | `string` | 64 位小写十六进制 SHA-256 校验值 |
| `data.allowed_use_scopes` | `string[]` | 允许使用范围列表 |
| `data.valid_until` | `string \| null` | 有效期（ISO-8601 日期或时间戳） |
| `data.verified` | `boolean` | 门禁校验通过标志，固定为 `true` |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/dcim/maps/globe/asset" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/dcim/maps/globe/asset")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "map_id": "world-globe",
    "version": "1.2.0",
    "approval_display": "GS(2026)0001号",
    "coordinate_system": "CGCS2000",
    "projection": "EPSG:4326",
    "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    "allowed_use_scopes": ["internal_dcim_overview"],
    "valid_until": "2028-12-31",
    "verified": true
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "GLOBE_COMPLIANCE_BLOCKED",
    "message": "3D Globe asset is blocked by MapComplianceRegistry release gate",
    "details": {
      "map_id": "world-globe",
      "reason_code": "RELEASE_DISABLED",
      "blocked_reasons": ["RELEASE_DISABLED", "REVIEW_NOT_APPROVED"]
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `GLOBE_COMPLIANCE_BLOCKED` | 合规发布门禁未通过或 SHA-256 完整性校验失败 |
| `404` | `MAP_NOT_FOUND` | 注册条目不存在 |

---

## 更新地图合规注册条目（`PUT /api/dcim/maps/registry/{map_id}`）

### 1. 接口描述
- **功能说明**：新增或更新指定 `map_id` 的 MapComplianceRegistry 条目并记录合规审计日志（含操作人及来源 IP）。若原条目处于已审或已启用状态且修改了**实质性字段**（`version`、`source_url`、`source_approval_number`、`coordinate_system`、`projection`、`sha256`），服务端自动将 `review_status` 重置为 `pending`、`release_status` 重置为 `disabled`，并在响应中标明 `review_reset: true`。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：`map_id` 须匹配 `^[a-z0-9][a-z0-9_-]{0,63}$`；试图将 `release_status` 设为 `"enabled"` 时，若任一合规证据缺失、SHA-256 非法或已过期，直接拒绝并返回 `422 MAP_COMPLIANCE_GATE_BLOCKED`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/dcim/maps/registry/{map_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `map_id` | Path | 是 | `string` | 地图标识（小写字母/数字/`_`/`-`，1–64 字符） |
| `version` | Body | 否 | `string \| null` | 版本号（实质性字段），最大 64 字符 |
| `source_url` | Body | 否 | `string \| null` | 源底图地址（实质性字段），最大 1024 字符 |
| `source_approval_number` | Body | 否 | `string \| null` | 源底图审图号（实质性字段），最大 128 字符 |
| `product_approval_number` | Body | 否 | `string \| null` | 产品审图号，最大 128 字符 |
| `review_status` | Body | 否 | `string \| null` | 审核状态：`pending` / `approved` / `exempt_recorded` / `rejected`，最大 32 字符 |
| `review_basis_ref` | Body | 否 | `string \| null` | 审核依据文件引用，最大 512 字符 |
| `license_evidence_ref` | Body | 否 | `string \| null` | 许可授权证据引用，最大 512 字符 |
| `allowed_use_scopes` | Body | 否 | `string[] \| null` | 允许使用范围列表 |
| `coordinate_system` | Body | 否 | `string \| null` | 坐标系（实质性字段），最大 64 字符 |
| `projection` | Body | 否 | `string \| null` | 投影方式（实质性字段），最大 128 字符 |
| `sha256` | Body | 否 | `string \| null` | 64 位十六进制 SHA-256（实质性字段），最大 128 字符 |
| `valid_until` | Body | 否 | `string \| null` | 有效期（ISO-8601 日期 `YYYY-MM-DD` 或时间戳），最大 64 字符 |
| `release_status` | Body | 否 | `string \| null` | 发布状态：`disabled` / `enabled`，最大 32 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object` | 更新后的完整条目（含内部举证字段与 `gate`），并额外包含 `review_reset`（`boolean`，是否触发了实质性变更重审重置）和 `changed_material_fields`（`string[]`） |
| `message` | `string` | 固定为 `"Map compliance registry updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/dcim/maps/registry/world-globe" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "version": "1.2.0",
    "product_approval_number": "GS(2026)0001号",
    "review_status": "approved",
    "license_evidence_ref": "legal://licenses/map-2026-001",
    "allowed_use_scopes": ["internal_dcim_overview"],
    "coordinate_system": "CGCS2000",
    "projection": "EPSG:4326",
    "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    "valid_until": "2028-12-31",
    "release_status": "enabled"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/dcim/maps/registry/world-globe",
    json_body={
        "version": "1.2.0",
        "product_approval_number": "GS(2026)0001号",
        "review_status": "approved",
        "license_evidence_ref": "legal://licenses/map-2026-001",
        "allowed_use_scopes": ["internal_dcim_overview"],
        "coordinate_system": "CGCS2000",
        "projection": "EPSG:4326",
        "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
        "valid_until": "2028-12-31",
        "release_status": "enabled",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "map_id": "world-globe",
    "version": "1.2.0",
    "product_approval_number": "GS(2026)0001号",
    "approval_display": "GS(2026)0001号",
    "review_status": "approved",
    "release_status": "enabled",
    "gate": { "allowed": true, "blocked_reasons": [], "reason_code": "OK" },
    "review_reset": false,
    "changed_material_fields": ["version", "coordinate_system", "projection", "sha256"]
  },
  "message": "Map compliance registry updated"
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "MAP_COMPLIANCE_GATE_BLOCKED",
    "message": "Cannot enable map release until all compliance evidence is complete and valid",
    "details": {
      "map_id": "world-globe",
      "reason_code": "MISSING_LICENSE_EVIDENCE",
      "blocked_reasons": ["MISSING_LICENSE_EVIDENCE"]
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `422` | `INVALID_MAP_ID` / `INVALID_REVIEW_STATUS` / `INVALID_RELEASE_STATUS` / `INVALID_VALID_UNTIL` / `INVALID_SHA256` / `MAP_COMPLIANCE_GATE_BLOCKED` | 字段格式/枚举非法或合规证据不完整/已过期无法启用发布 |

---

## 获取 DCIM 全局或站点级概览汇总（`GET /api/dcim/overview/summary`）

### 1. 接口描述
- **功能说明**：权威聚合当前授权范围内（或指定 `site_id`）的站点、楼栋、楼层、机房、机柜（含已落位/未落位）、已上架物理/逻辑设备、U 位容量、ODF 配线架及纤芯占用/故障、功耗额定容量与待办事项（最多各返回 20 条未落位机柜与故障 ODF 端口），并输出分站点明细（`site_breakdown`）。
- **鉴权与权限**：需 `Viewer` 及以上角色，且必须通过 `resource_action_allowed(user, "rack", "view")` 检查（否则返回 `403 DCIM_ACCESS_FORBIDDEN`）；显式传入 `site_id` 时严格校验租户与授权站点范围（越权返回 `403 SITE_SCOPE_FORBIDDEN`）。
- **限额与约束**：启用 `rack_page` 读缓存；`power.measured_watts` 当前固定返回 `null` 且 `measured_source: "no_data"`（不伪造实测功耗数据）；待办列表中 `unlocated_racks` 与 `faulty_odf_ports` 各最多返回 20 条。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/dcim/overview/summary`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 可选按单个站点 ID 过滤概览范围，最大 128 字符，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data.scope` | `object` | 查询范围：`site_id`（`string \| null`） |
| `data.counts` | `object` | 规模计数：`sites`、`buildings`、`floors`、`rooms`、`racks`、`located_racks`、`unlocated_racks`、`mounted_devices`（均为 `integer`） |
| `data.logical_mounted_devices` | `integer` | 按 `asset_id` 去重后的逻辑上架设备数 |
| `data.u_capacity` | `object` | U 位容量：`used_u`、`total_u`、`free_u`（`integer`）、`utilization_pct`（`number \| null`） |
| `data.odf` | `object` | ODF 光配汇总：`frames`、`trays`、`total_ports`、`occupied_ports`、`faulty_ports`（`integer`）、`occupancy_pct`（`number \| null`） |
| `data.power` | `object` | 功耗汇总：`rated_watts`（`integer`）、`measured_watts`（`number \| null`）、`capacity_watts`（`integer`）、`rated_source`（`"cmdb_calc"`）、`measured_source`（`"no_data"`）、`observed_at`（`string`） |
| `data.action_items` | `object` | 待处理事项：`unlocated_racks`（`object[]`，最多 20 项）、`faulty_odf_ports`（`object[]`，最多 20 项） |
| `data.site_breakdown` | `object[]` | 分站点明细数组，每项含 `site_id`、`site_code`、`site_name`、`country`、`state_province`、`city`、`address`、`buildings`、`floors`、`rooms`、`racks`、`located_racks`、`unlocated_racks`、`mounted_devices`、`logical_mounted_devices`、`used_u`、`total_u`、`free_u`、`u_utilization_pct`、`odf_frames`、`odf_total_ports`、`odf_occupied_ports`、`odf_faulty_ports`、`rated_watts`、`capacity_watts` |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/dcim/overview/summary?site_id=site_dc1" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/dcim/overview/summary", params={"site_id": "site_dc1"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "scope": { "site_id": "site_dc1" },
    "counts": {
      "sites": 1,
      "buildings": 1,
      "floors": 2,
      "rooms": 3,
      "racks": 24,
      "located_racks": 22,
      "unlocated_racks": 2,
      "mounted_devices": 148
    },
    "logical_mounted_devices": 140,
    "u_capacity": { "used_u": 412, "total_u": 1008, "free_u": 596, "utilization_pct": 40.9 },
    "odf": { "frames": 4, "trays": 16, "total_ports": 384, "occupied_ports": 192, "faulty_ports": 1, "occupancy_pct": 50.0 },
    "power": {
      "rated_watts": 54600,
      "measured_watts": null,
      "capacity_watts": 192000,
      "rated_source": "cmdb_calc",
      "measured_source": "no_data",
      "observed_at": "2026-12-29T06:00:00+00:00"
    },
    "action_items": {
      "unlocated_racks": [],
      "faulty_odf_ports": []
    },
    "site_breakdown": [
      {
        "site_id": "site_dc1",
        "site_code": "DC-SH-01",
        "site_name": "上海一区机房",
        "racks": 24,
        "located_racks": 22,
        "unlocated_racks": 2,
        "used_u": 412,
        "total_u": 1008,
        "free_u": 596,
        "u_utilization_pct": 40.9
      }
    ]
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "SITE_SCOPE_FORBIDDEN",
    "message": "Access denied for requested site"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `DCIM_ACCESS_FORBIDDEN` | 当前用户缺少 `rack` 的 `view` 权限 |
| `403` | `SITE_SCOPE_FORBIDDEN` | 请求的 `site_id` 超出当前用户授权站点或租户范围 |
