# 物理光纤与 ODF 配线架接口（Fiber & ODF）

本文件覆盖 Nexora 资产与 DCIM 域中的物理光纤资源拓扑（`backend/api/fiber.py`，21 个接口）与 ODF 光纤配线架及静态端口登记（`backend/api/odf.py`，16 个接口），共 **37** 个接口，均挂载于 `/api` 前缀下。

- **公共鉴权与站点/租户数据范围**：参见 [authentication.md](../../authentication.md)。本组接口统一采用用户 JWT 鉴权（`Authorization: Bearer <jwt_token>`），角色基线遵循 `Viewer`（只读）/ `Operator`（写操作），并结合 `rack_scope_service` 执行租户与站点资源范围隔离（资源资源类型 `rack`）。
- **公共响应外壳**：除特别说明外，成功响应遵循 `{"success": true, "data": ..., "message": "..."}`（部分分页列表额外包含顶层 `total` 字段）；错误响应参见 [error-codes.md](../../error-codes.md)。
- **关键安全与约束说明**：
  - 物理光路追踪（`/api/fiber/trace`、`/api/odf/path-trace`）在遇到跨站点/跨租户边界时遵循 Fail-Closed 截断策略，不泄露未授权站点的端点或配线架信息。
  - `/api/fiber/mismatches` 为只读核对接口，绝不自动修改 CMDB/拓扑数据，且要求当前许可证包含 `dcim` 与 `topology` 模块。
  - `/api/odf/static-ports` 与 `/api/odf/static-ports/import` 均为零设备 I/O 的静态端口登记接口，新建端口显式写入 `admin_status: "unknown"`、`oper_status: "unknown"`，绝不伪造 `"up"` 状态。

---

## 查询光纤配线箱列表（`GET /api/fiber/enclosures`）

### 1. 接口描述
- **功能说明**：按当前用户授权的租户与站点范围查询光纤配线箱/接头盒列表，支持按 `site_id` 筛选。
- **鉴权与权限**：需 `Viewer` 及以上角色，并受 `rack` 资源 `view` 范围过滤。
- **限额与约束**：无分页参数，返回授权范围内按 `enclosure_code, id` 排序的全部配线箱。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/fiber/enclosures`
- **请求头**：无特有请求头（认证头参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤，默认空字符串，最大长度 `128` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 光纤配线箱对象列表，含 `id`、`tenant_id`、`site_id`、`site_code`、`site_name`、`enclosure_code`、`name`、`enclosure_type`、`location_id`、`rack_id`、`capacity_cores`、`status`、`metadata`、`created_at`、`updated_at` |
| `message` | `string` | 提示信息，成功查询时为 `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/fiber/enclosures?site_id=site_dc1" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/fiber/enclosures", params={"site_id": "site_dc1"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "fenc-a1b2c3d4e5f6",
      "tenant_id": "tenant-default",
      "site_id": "site_dc1",
      "site_code": "DC-SH-01",
      "site_name": "上海一区机房",
      "enclosure_code": "ENC-A01",
      "name": "A列光缆接头盒01",
      "enclosure_type": "splice_box",
      "location_id": "loc-room-a",
      "rack_id": "rack-a01",
      "capacity_cores": 48,
      "status": "active",
      "metadata": {},
      "created_at": "2026-12-20T08:00:00+00:00",
      "updated_at": "2026-12-20T08:00:00+00:00"
    }
  ],
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permission"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建光纤配线箱（`POST /api/fiber/enclosures`）

### 1. 接口描述
- **功能说明**：在指定站点下创建一个光纤配线箱/接头盒资源，并推进光纤图谱版本号。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对目标 `site_id` 具备 `rack` 资源的 `create` 权限；若指定 `location_id`，还需具备该位置的 `view` 权限。
- **限额与约束**：`enclosure_code` 在同一站点内唯一，留空时服务端自动生成 `ENC-XXXXXXXX`；`capacity_cores` 范围 `0..4096`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/fiber/enclosures`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Body | 是 | `string` | 所属站点 ID，长度 `1..128` |
| `name` | Body | 是 | `string` | 配线箱名称，长度 `1..160` |
| `enclosure_code` | Body | 否 | `string` | 配线箱编码，默认 `""`（自动生成），最大长度 `64` |
| `enclosure_type` | Body | 否 | `string` | 类型，默认 `"splice_box"`，可选 `splice_box`、`terminal_box`、`fdt`、`fat`、`joint_closure`、`patch_panel`、`other` |
| `location_id` | Body | 否 | `string \| null` | 关联空间位置 ID，最大长度 `128` |
| `rack_id` | Body | 否 | `string \| null` | 关联机柜 ID，最大长度 `128` |
| `capacity_cores` | Body | 否 | `integer` | 芯数容量，默认 `24`，范围 `0..4096` |
| `status` | Body | 否 | `string` | 状态，默认 `"active"`，可选 `active`、`planned`、`maintenance`、`retired` |
| `metadata` | Body | 否 | `object` | 自定义扩展元数据，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 新建配线箱详情对象 |
| `message` | `string` | `"Fiber enclosure created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/fiber/enclosures" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "site_id": "site_dc1",
    "name": "A列光缆接头盒01",
    "enclosure_code": "ENC-A01",
    "enclosure_type": "splice_box",
    "capacity_cores": 48,
    "status": "active"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/fiber/enclosures",
    json_body={
        "site_id": "site_dc1",
        "name": "A列光缆接头盒01",
        "enclosure_code": "ENC-A01",
        "enclosure_type": "splice_box",
        "capacity_cores": 48,
        "status": "active",
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "fenc-a1b2c3d4e5f6",
    "tenant_id": "tenant-default",
    "site_id": "site_dc1",
    "enclosure_code": "ENC-A01",
    "name": "A列光缆接头盒01",
    "enclosure_type": "splice_box",
    "location_id": null,
    "rack_id": null,
    "capacity_cores": 48,
    "status": "active",
    "metadata": {},
    "created_at": "2026-12-29T06:00:00+00:00",
    "updated_at": "2026-12-29T06:00:00+00:00"
  },
  "message": "Fiber enclosure created"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "ENCLOSURE_CODE_CONFLICT",
    "message": "Enclosure code 'ENC-A01' already exists in site site_dc1",
    "details": {
      "site_id": "site_dc1",
      "enclosure_code": "ENC-A01"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `SITE_NOT_FOUND` | 所属站点不存在 |
| `409` | `ENCLOSURE_CODE_CONFLICT` | 同站点下 `enclosure_code` 已存在 |
| `422` | `INVALID_ENCLOSURE` / `INVALID_ENCLOSURE_TYPE` / `INVALID_ENCLOSURE_STATUS` / `INVALID_CAPACITY` / `INVALID_REFERENCE` | 参数缺失、枚举非法或关联位置/机柜不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除光纤配线箱（`DELETE /api/fiber/enclosures/{enclosure_id}`）

### 1. 接口描述
- **功能说明**：删除指定光纤配线箱；若其下属端点仍存在活动连接或被光路电路引用，则拒绝删除。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对目标配线箱具备 `rack` 资源的 `delete` 权限。
- **限额与约束**：删除前会对该配线箱加行锁校验依赖关系。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/fiber/enclosures/{enclosure_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `enclosure_id` | Path | 是 | `string` | 光纤配线箱 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | `{"deleted": true, "enclosure_id": "<id>"}` |
| `message` | `string` | `"Fiber enclosure deleted"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/fiber/enclosures/fenc-a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/fiber/enclosures/fenc-a1b2c3d4e5f6")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "deleted": true,
    "enclosure_id": "fenc-a1b2c3d4e5f6"
  },
  "message": "Fiber enclosure deleted"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "FIBER_RESOURCE_IN_USE",
    "message": "Cannot delete enclosure while its endpoints have active connections",
    "details": {
      "enclosure_id": "fenc-a1b2c3d4e5f6"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `FIBER_ENCLOSURE_NOT_FOUND` | 配线箱不存在 |
| `409` | `FIBER_RESOURCE_IN_USE` | 配线箱下属端点存在活动光纤连接或被电路引用 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询光缆列表（`GET /api/fiber/cables`）

### 1. 接口描述
- **功能说明**：查询授权范围内的物理光缆列表，支持按站点、关键字、光纤模式与状态过滤，以及可选 `limit`/`offset` 分页。
- **鉴权与权限**：需 `Viewer` 及以上角色，受 `rack` 资源 `view` 范围过滤。
- **限额与约束**：`limit` 可选，指定时范围 `1..500`；未传 `limit` 时返回全部匹配记录。`fiber_mode` 支持别名归一化（最终为 `OS2`/`OM3`/`OM4`/`OM5`/`OTHER`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/fiber/cables`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤，最大长度 `128` |
| `keyword` | Query | 否 | `string` | 按光缆名称或编码模糊匹配，最大长度 `160` |
| `fiber_mode` | Query | 否 | `string` | 光纤模式过滤（如 `OS2`、`OM3`、`OM4`、`OM5`、`OTHER`），最大长度 `32` |
| `status` | Query | 否 | `string` | 状态过滤（`active`、`planned`、`maintenance`、`fault`、`retired`），最大长度 `32` |
| `limit` | Query | 否 | `integer \| null` | 分页条数，范围 `1..500`，默认不分页 |
| `offset` | Query | 否 | `integer` | 分页偏移量，默认 `0`，须 `>= 0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 光缆对象数组，含 `id`、`tenant_id`、`site_id`、`site_code`、`site_name`、`cable_code`、`name`、`fiber_mode`、`core_count`、`length_m`、`status`、`a_location_id`、`z_location_id`、`metadata`、`created_at`、`updated_at` |
| `total` | `integer` | 符合筛选条件的总条数 |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/fiber/cables?site_id=site_dc1&fiber_mode=OS2&limit=20&offset=0" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/fiber/cables",
    params={
        "site_id": "site_dc1",
        "fiber_mode": "OS2",
        "limit": "20",
        "offset": "0",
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
      "id": "fcab-112233445566",
      "tenant_id": "tenant-default",
      "site_id": "site_dc1",
      "site_code": "DC-SH-01",
      "site_name": "上海一区机房",
      "cable_code": "CAB-TRUNK-01",
      "name": "主干光缆A-B",
      "fiber_mode": "OS2",
      "core_count": 24,
      "length_m": 185.5,
      "status": "active",
      "a_location_id": "loc-a",
      "z_location_id": "loc-b",
      "metadata": {},
      "created_at": "2026-12-20T08:10:00+00:00",
      "updated_at": "2026-12-20T08:10:00+00:00"
    }
  ],
  "total": 1,
  "message": ""
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "INVALID_FIBER_MODE",
    "message": "Unsupported fiber_mode: INVALID",
    "details": {
      "fiber_mode": "INVALID",
      "allowed": ["OS2", "OM3", "OM4", "OM5", "OTHER"]
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `422` | `INVALID_FIBER_MODE` | 传入了不支持的光纤模式 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建光缆（`POST /api/fiber/cables`）

### 1. 接口描述
- **功能说明**：创建一条物理光缆，并按 `core_count` 自动生成遵循 TIA-598 色谱的纤芯记录（初始状态 `free`），可选同时写入路由分段 `route_segments`。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对目标 `site_id` 具备 `rack` 资源的 `create` 权限；若传入 `a_location_id` 或 `z_location_id`，还需具备对应位置的 `view` 权限。
- **限额与约束**：`core_count` 范围 `1..3456`；`cable_code` 在同站点内唯一，留空时自动生成 `CAB-XXXXXXXX`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/fiber/cables`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Body | 是 | `string` | 所属站点 ID，长度 `1..128` |
| `name` | Body | 是 | `string` | 光缆名称，长度 `1..160` |
| `cable_code` | Body | 否 | `string` | 光缆编码，默认 `""`（自动生成），最大长度 `64` |
| `fiber_mode` | Body | 否 | `string` | 光纤模式，默认 `"OS2"`，归一化为 `OS2`、`OM3`、`OM4`、`OM5`、`OTHER` |
| `core_count` | Body | 是 | `integer` | 纤芯总数，范围 `1..3456` |
| `length_m` | Body | 否 | `number \| null` | 光缆长度（米），须 `>= 0` |
| `status` | Body | 否 | `string` | 状态，默认 `"active"`，可选 `active`、`planned`、`maintenance`、`fault`、`retired` |
| `a_location_id` | Body | 否 | `string \| null` | A 端位置 ID，最大长度 `128` |
| `z_location_id` | Body | 否 | `string \| null` | Z 端位置 ID，最大长度 `128` |
| `metadata` | Body | 否 | `object` | 自定义扩展元数据，默认 `{}` |
| `route_segments` | Body | 否 | `object[]` | 路由分段列表，每项含 `seq_no`（`integer >= 1`，必选）、`segment_kind`（默认 `"conduit"`，可选 `conduit`/`tray`/`duct`/`shaft`/`manhole`/`aerial`/`riser`/`direct_buried`/`other`）、`location_id`（`string \| null`）、`plan_id`（`string \| null`）、`shared_duct_code`（`string`）、`notes`（`string`） |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 新建光缆详情对象 |
| `message` | `string` | `"Fiber cable created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/fiber/cables" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "site_id": "site_dc1",
    "name": "主干光缆A-B",
    "cable_code": "CAB-TRUNK-01",
    "fiber_mode": "OS2",
    "core_count": 24,
    "length_m": 185.5,
    "route_segments": [
      {
        "seq_no": 1,
        "segment_kind": "duct",
        "shared_duct_code": "DUCT-EAST-01",
        "notes": "东侧主桥架"
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/fiber/cables",
    json_body={
        "site_id": "site_dc1",
        "name": "主干光缆A-B",
        "cable_code": "CAB-TRUNK-01",
        "fiber_mode": "OS2",
        "core_count": 24,
        "length_m": 185.5,
        "route_segments": [
            {
                "seq_no": 1,
                "segment_kind": "duct",
                "shared_duct_code": "DUCT-EAST-01",
                "notes": "东侧主桥架",
            },
        ],
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "fcab-112233445566",
    "tenant_id": "tenant-default",
    "site_id": "site_dc1",
    "cable_code": "CAB-TRUNK-01",
    "name": "主干光缆A-B",
    "fiber_mode": "OS2",
    "core_count": 24,
    "length_m": 185.5,
    "status": "active",
    "a_location_id": null,
    "z_location_id": null,
    "metadata": {},
    "created_at": "2026-12-29T06:05:00+00:00",
    "updated_at": "2026-12-29T06:05:00+00:00"
  },
  "message": "Fiber cable created"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "CABLE_CODE_CONFLICT",
    "message": "Cable code 'CAB-TRUNK-01' already exists in site site_dc1",
    "details": {
      "site_id": "site_dc1",
      "cable_code": "CAB-TRUNK-01"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `SITE_NOT_FOUND` | 所属站点不存在 |
| `409` | `CABLE_CODE_CONFLICT` | 同站点下 `cable_code` 已存在 |
| `422` | `INVALID_CABLE` / `INVALID_CORE_COUNT` / `INVALID_CABLE_LENGTH` / `INVALID_FIBER_MODE` / `INVALID_CABLE_STATUS` / `INVALID_SEGMENT_KIND` / `INVALID_SEQ_NO` / `INVALID_REFERENCE` | 光缆或路由分段字段校验失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询单条光缆详情（`GET /api/fiber/cables/{cable_id}`）

### 1. 接口描述
- **功能说明**：按光缆 ID 获取单条物理光缆的基础属性与站点信息。
- **鉴权与权限**：需 `Viewer` 及以上角色，要求对目标光缆具备 `rack` 资源的 `view` 权限。
- **限额与约束**：不含纤芯明细列表（请调用 `GET /api/fiber/cables/{cable_id}/cores`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/fiber/cables/{cable_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `cable_id` | Path | 是 | `string` | 光缆 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 光缆详情对象 |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/fiber/cables/fcab-112233445566" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/fiber/cables/fcab-112233445566")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "fcab-112233445566",
    "tenant_id": "tenant-default",
    "site_id": "site_dc1",
    "site_code": "DC-SH-01",
    "site_name": "上海一区机房",
    "cable_code": "CAB-TRUNK-01",
    "name": "主干光缆A-B",
    "fiber_mode": "OS2",
    "core_count": 24,
    "length_m": 185.5,
    "status": "active",
    "a_location_id": null,
    "z_location_id": null,
    "metadata": {},
    "created_at": "2026-12-29T06:05:00+00:00",
    "updated_at": "2026-12-29T06:05:00+00:00"
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "FIBER_CABLE_NOT_FOUND",
    "message": "Fiber cable not found: fcab-missing",
    "details": {
      "cable_id": "fcab-missing"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `FIBER_CABLE_NOT_FOUND` | 光缆不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除光缆（`DELETE /api/fiber/cables/{cable_id}`）

### 1. 接口描述
- **功能说明**：删除指定物理光缆及其纤芯；若任一纤芯端点处于连接状态或光缆/纤芯被电路引用，则阻断删除。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对目标光缆具备 `rack` 资源的 `delete` 权限。
- **限额与约束**：删除前会对光缆加行锁并校验纤芯连接和电路依赖。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/fiber/cables/{cable_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `cable_id` | Path | 是 | `string` | 光缆 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | `{"deleted": true, "cable_id": "<id>"}` |
| `message` | `string` | `"Fiber cable deleted"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/fiber/cables/fcab-112233445566" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/fiber/cables/fcab-112233445566")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "deleted": true,
    "cable_id": "fcab-112233445566"
  },
  "message": "Fiber cable deleted"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "FIBER_RESOURCE_IN_USE",
    "message": "Cannot delete cable/core while a core endpoint is connected",
    "details": {
      "cable_id": "fcab-112233445566",
      "connection_id": "fcon-998877665544"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `FIBER_CABLE_NOT_FOUND` | 光缆不存在 |
| `409` | `FIBER_RESOURCE_IN_USE` | 光缆或其纤芯存在活动连接或电路引用 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询光缆纤芯列表（`GET /api/fiber/cables/{cable_id}/cores`）

### 1. 接口描述
- **功能说明**：按纤芯序号 `core_no` 升序返回指定光缆下的全部纤芯及其 TIA-598 套管/纤芯色谱与占用状态。
- **鉴权与权限**：需 `Viewer` 及以上角色，要求对目标光缆具备 `rack` 资源的 `view` 权限。
- **限额与约束**：无分页参数，返回该光缆的全部纤芯（最多 `3456` 条）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/fiber/cables/{cable_id}/cores`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `cable_id` | Path | 是 | `string` | 光缆 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 纤芯对象数组，每项含 `id`（`<cable_id>:c0001`）、`cable_id`、`core_no`（`integer`）、`tube_color`、`core_color`、`status`（`free`/`in_use`/`reserved`/`fault`）、`metadata`、`created_at`、`updated_at` |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/fiber/cables/fcab-112233445566/cores" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/fiber/cables/fcab-112233445566/cores")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "fcab-112233445566:c0001",
      "cable_id": "fcab-112233445566",
      "core_no": 1,
      "tube_color": "Blue",
      "core_color": "Blue",
      "status": "in_use",
      "metadata": {},
      "created_at": "2026-12-29T06:05:00+00:00",
      "updated_at": "2026-12-29T06:10:00+00:00"
    }
  ],
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "FIBER_CABLE_NOT_FOUND",
    "message": "Fiber cable not found: fcab-missing",
    "details": {
      "cable_id": "fcab-missing"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `FIBER_CABLE_NOT_FOUND` | 光缆不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 新增光缆路由分段（`POST /api/fiber/cables/{cable_id}/route-segments`）

### 1. 接口描述
- **功能说明**：为指定光缆追加一条物理路由分段（如桥架、管井、同路由管道编码），用于同路由与单点故障（SPOF）分析。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对目标光缆具备 `rack` 资源的 `update` 权限；若传入 `location_id`，还需具备该位置的 `view` 权限。
- **限额与约束**：同一光缆内 `seq_no` 不可重复。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/fiber/cables/{cable_id}/route-segments`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `cable_id` | Path | 是 | `string` | 光缆 ID |
| `seq_no` | Body | 是 | `integer` | 分段序号，须 `>= 1` |
| `segment_kind` | Body | 否 | `string` | 分段类型，默认 `"conduit"`，可选 `conduit`、`tray`、`duct`、`shaft`、`manhole`、`aerial`、`riser`、`direct_buried`、`other` |
| `location_id` | Body | 否 | `string \| null` | 途经空间位置 ID，最大长度 `128` |
| `plan_id` | Body | 否 | `string \| null` | 关联布线平面图 ID，最大长度 `128` |
| `shared_duct_code` | Body | 否 | `string` | 共享管孔/路由编码（用于同路由 SPOF 识别），默认 `""`，最大长度 `128` |
| `notes` | Body | 否 | `string` | 备注，默认 `""`，最大长度 `500` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 新建路由分段对象，含 `id`、`cable_id`、`seq_no`、`segment_kind`、`location_id`、`plan_id`、`shared_duct_code`、`notes`、`created_at` |
| `message` | `string` | `"Route segment added"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/fiber/cables/fcab-112233445566/route-segments" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "seq_no": 2,
    "segment_kind": "manhole",
    "shared_duct_code": "DUCT-EAST-01",
    "notes": "园区2号人井"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/fiber/cables/fcab-112233445566/route-segments",
    json_body={
        "seq_no": 2,
        "segment_kind": "manhole",
        "shared_duct_code": "DUCT-EAST-01",
        "notes": "园区2号人井",
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "fseg-aa11bb22cc33",
    "cable_id": "fcab-112233445566",
    "seq_no": 2,
    "segment_kind": "manhole",
    "location_id": null,
    "plan_id": null,
    "shared_duct_code": "DUCT-EAST-01",
    "notes": "园区2号人井",
    "created_at": "2026-12-29T06:08:00+00:00"
  },
  "message": "Route segment added"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "ROUTE_SEGMENT_CONFLICT",
    "message": "seq_no 2 already exists on cable fcab-112233445566",
    "details": {}
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `FIBER_CABLE_NOT_FOUND` | 光缆不存在 |
| `409` | `ROUTE_SEGMENT_CONFLICT` | 该光缆下 `seq_no` 已存在 |
| `422` | `INVALID_SEGMENT_KIND` / `INVALID_SEQ_NO` | 分段类型或序号不合法 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询光纤端点列表（`GET /api/fiber/endpoints`）

### 1. 接口描述
- **功能说明**：查询授权范围内的物理光纤端点列表（设备光口通道、ODF 端子、配线箱端子、光缆纤芯端头），支持按站点、端点类型、关键字过滤及可选分页。
- **鉴权与权限**：需 `Viewer` 及以上角色，受 `rack` 资源 `view` 范围过滤。
- **限额与约束**：`limit` 可选，范围 `1..500`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/fiber/endpoints`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤，最大长度 `128` |
| `endpoint_kind` | Query | 否 | `string` | 端点类型过滤（`interface_channel`、`odf_port`、`enclosure_port`、`core_end`），最大长度 `32` |
| `keyword` | Query | 否 | `string` | 按 `label`、`endpoint_kind` 或 `id` 模糊搜索，最大长度 `160` |
| `limit` | Query | 否 | `integer \| null` | 分页条数，范围 `1..500` |
| `offset` | Query | 否 | `integer` | 分页偏移量，默认 `0`，须 `>= 0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 端点对象列表，含 `id`、`tenant_id`、`site_id`、`site_code`、`site_name`、`endpoint_kind`、`label`、`device_id`、`interface_id`、`odf_frame_id`、`odf_port_no`、`enclosure_id`、`enclosure_port_no`、`port_face`、`channel`、`core_id`、`end_side`、`status`、`cable_id`、`core_no`、`core_status`、`cable_code`、`cable_name`、`fiber_mode`、`metadata`、`created_at`、`updated_at` |
| `total` | `integer` | 匹配总条数 |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/fiber/endpoints?site_id=site_dc1&endpoint_kind=interface_channel&limit=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/fiber/endpoints",
    params={"site_id": "site_dc1", "endpoint_kind": "interface_channel", "limit": "50"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "fep-010203040506",
      "tenant_id": "tenant-default",
      "site_id": "site_dc1",
      "endpoint_kind": "interface_channel",
      "label": "sh-core-sw01:XGigabitEthernet0/0/1:single",
      "device_id": "dev-sw01",
      "interface_id": "if-sw01-xge1",
      "odf_frame_id": null,
      "odf_port_no": null,
      "enclosure_id": null,
      "enclosure_port_no": null,
      "port_face": "none",
      "channel": "single",
      "core_id": null,
      "end_side": "none",
      "status": "active",
      "metadata": {},
      "created_at": "2026-12-29T06:10:00+00:00",
      "updated_at": "2026-12-29T06:10:00+00:00"
    }
  ],
  "total": 1,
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

## 创建光纤端点（`POST /api/fiber/endpoints`）

### 1. 接口描述
- **功能说明**：注册一个物理光纤拓扑端点，支持设备接口通道（`interface_channel`）、ODF 端子（`odf_port`）、配线箱端子（`enclosure_port`）和纤芯端头（`core_end`）。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对 `site_id` 具备 `rack` 资源的 `create` 权限；若关联 `core_id` 或 `enclosure_id` 需具备其 `update` 权限；若关联 `device_id` 需具备其 `view` 权限。
- **限额与约束**：当 `endpoint_kind="core_end"` 时必须提供 `core_id` 且 `end_side` 必须为 `"A"` 或 `"Z"`；相同物理标识不可重复创建。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/fiber/endpoints`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Body | 是 | `string` | 所属站点 ID，长度 `1..128` |
| `endpoint_kind` | Body | 是 | `string` | 端点类型：`interface_channel`、`odf_port`、`enclosure_port`、`core_end` |
| `label` | Body | 否 | `string` | 展示标签，默认 `""`（自动生成），最大长度 `200` |
| `device_id` | Body | 否 | `string \| null` | 关联设备 ID，最大长度 `128` |
| `interface_id` | Body | 否 | `string \| null` | 关联接口 ID，最大长度 `128` |
| `odf_frame_id` | Body | 否 | `string \| null` | 关联 ODF 配线架 ID，最大长度 `128` |
| `odf_port_no` | Body | 否 | `integer \| null` | 关联 ODF 端口序号，须 `>= 1` |
| `enclosure_id` | Body | 否 | `string \| null` | 关联光纤配线箱 ID，最大长度 `128` |
| `enclosure_port_no` | Body | 否 | `integer \| null` | 关联配线箱端口序号，须 `>= 1` |
| `port_face` | Body | 否 | `string` | 端口面，默认 `"none"`，可选 `front`、`rear`、`none` |
| `channel` | Body | 否 | `string` | 通道/分支标识（如 `single`、`lane1`），默认 `"single"`，最大长度 `64` |
| `core_id` | Body | 否 | `string \| null` | 关联纤芯 ID（`core_end` 时必填），最大长度 `128` |
| `end_side` | Body | 否 | `string` | 纤芯端别，默认 `"none"`，可选 `A`、`Z`、`none`（`core_end` 时必为 `A` 或 `Z`） |
| `status` | Body | 否 | `string` | 状态，默认 `"active"`，可选 `active`、`reserved`、`fault`、`retired` |
| `metadata` | Body | 否 | `object` | 扩展元数据，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 新建端点详情对象 |
| `message` | `string` | `"Fiber endpoint created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/fiber/endpoints" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "site_id": "site_dc1",
    "endpoint_kind": "core_end",
    "core_id": "fcab-112233445566:c0001",
    "end_side": "A",
    "label": "CAB-TRUNK-01-C1-A"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/fiber/endpoints",
    json_body={
        "site_id": "site_dc1",
        "endpoint_kind": "core_end",
        "core_id": "fcab-112233445566:c0001",
        "end_side": "A",
        "label": "CAB-TRUNK-01-C1-A",
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "fep-c0001a000001",
    "tenant_id": "tenant-default",
    "site_id": "site_dc1",
    "endpoint_kind": "core_end",
    "label": "CAB-TRUNK-01-C1-A",
    "core_id": "fcab-112233445566:c0001",
    "end_side": "A",
    "port_face": "none",
    "channel": "single",
    "status": "active",
    "cable_id": "fcab-112233445566",
    "core_no": 1,
    "core_status": "free",
    "cable_code": "CAB-TRUNK-01",
    "fiber_mode": "OS2",
    "metadata": {},
    "created_at": "2026-12-29T06:12:00+00:00",
    "updated_at": "2026-12-29T06:12:00+00:00"
  },
  "message": "Fiber endpoint created"
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "CORE_END_MISMATCH",
    "message": "core_end endpoints require core_id and end_side in ('A', 'Z')",
    "details": {}
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `SITE_NOT_FOUND` / `FIBER_CORE_NOT_FOUND` / `FIBER_ENCLOSURE_NOT_FOUND` | 站点、纤芯或配线箱不存在 |
| `409` | `ENDPOINT_ALREADY_EXISTS` | 同物理标识端点已存在 |
| `422` | `INVALID_ENDPOINT` / `INVALID_ENDPOINT_KIND` / `INVALID_PORT_FACE` / `INVALID_END_SIDE` / `INVALID_ENDPOINT_STATUS` / `CORE_END_MISMATCH` | 参数或类型约束不合法 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除光纤端点（`DELETE /api/fiber/endpoints/{endpoint_id}`）

### 1. 接口描述
- **功能说明**：删除指定光纤端点；若该端点仍有活动连接或被光路电路引用，则阻断删除。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对目标端点具备 `rack` 资源的 `delete` 权限。
- **限额与约束**：删除前会对端点加行锁并校验连接与电路引用。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/fiber/endpoints/{endpoint_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `endpoint_id` | Path | 是 | `string` | 光纤端点 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | `{"deleted": true, "endpoint_id": "<id>"}` |
| `message` | `string` | `"Fiber endpoint deleted"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/fiber/endpoints/fep-c0001a000001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/fiber/endpoints/fep-c0001a000001")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "deleted": true,
    "endpoint_id": "fep-c0001a000001"
  },
  "message": "Fiber endpoint deleted"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "FIBER_RESOURCE_IN_USE",
    "message": "Cannot delete endpoint while it has active fiber connections",
    "details": {
      "endpoint_id": "fep-c0001a000001",
      "connection_id": "fcon-998877665544"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `FIBER_ENDPOINT_NOT_FOUND` | 端点不存在 |
| `409` | `FIBER_RESOURCE_IN_USE` | 端点仍存在活动光纤连接或被电路引用 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询光纤连接列表（`GET /api/fiber/connections`）

### 1. 接口描述
- **功能说明**：查询授权范围内的物理光纤连接（跳纤、熔接、直通、分支）列表，支持按站点与关键字筛选以及可选分页。
- **鉴权与权限**：需 `Viewer` 及以上角色，受 `rack` 资源 `view` 范围过滤。
- **限额与约束**：`limit` 可选，范围 `1..500`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/fiber/connections`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤，最大长度 `128` |
| `keyword` | Query | 否 | `string` | 按源/目标端点标签或连接类型模糊搜索，最大长度 `160` |
| `limit` | Query | 否 | `integer \| null` | 分页条数，范围 `1..500` |
| `offset` | Query | 否 | `integer` | 分页偏移量，默认 `0`，须 `>= 0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 连接对象列表，含 `id`、`tenant_id`、`site_id`、`site_code`、`site_name`、`connection_type`、`src_endpoint_id`、`dst_endpoint_id`、`src_label`、`dst_label`、`is_exclusive`、`attenuation_db`、`metadata`、`created_at` |
| `total` | `integer` | 匹配总条数 |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/fiber/connections?site_id=site_dc1&limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/fiber/connections", params={"site_id": "site_dc1", "limit": "20"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "fcon-998877665544",
      "tenant_id": "tenant-default",
      "site_id": "site_dc1",
      "connection_type": "patch",
      "src_endpoint_id": "fep-010203040506",
      "dst_endpoint_id": "fep-c0001a000001",
      "src_label": "sh-core-sw01:XGigabitEthernet0/0/1:single",
      "dst_label": "CAB-TRUNK-01-C1-A",
      "is_exclusive": 1,
      "attenuation_db": 0.35,
      "metadata": {},
      "created_at": "2026-12-29T06:15:00+00:00"
    }
  ],
  "total": 1,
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

## 创建光纤连接（`POST /api/fiber/connections`）

### 1. 接口描述
- **功能说明**：在两个光纤端点之间建立跳纤/熔接/直通/分支连接；对非 `pass_through` 类型且关联纤芯的端点，自动将 `free` 纤芯同步置为 `in_use`。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对 `src_endpoint_id` 与 `dst_endpoint_id` 均具备 `rack` 资源的 `update` 权限；若显式传入 `site_id` 还需具备该站点的 `create` 权限。
- **限额与约束**：禁止自环（`src_endpoint_id == dst_endpoint_id`）；`is_exclusive=true` 时若任一端点在同槽位组（`pass_through` 独立一组，`patch`/`splice`/`breakout` 共用一组）已有独占连接，返回 `409 ENDPOINT_OCCUPIED`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/fiber/connections`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `src_endpoint_id` | Body | 是 | `string` | 源端点 ID，长度 `1..128` |
| `dst_endpoint_id` | Body | 是 | `string` | 目标端点 ID，长度 `1..128` |
| `site_id` | Body | 否 | `string \| null` | 归属站点 ID；省略时沿用源端点所在站点，最大长度 `128` |
| `connection_type` | Body | 否 | `string` | 连接类型，默认 `"patch"`，可选 `patch`、`splice`、`pass_through`、`breakout` |
| `is_exclusive` | Body | 否 | `boolean` | 是否独占端点槽位，默认 `true` |
| `attenuation_db` | Body | 否 | `number \| null` | 实测/设计衰耗（dB），须 `>= 0` |
| `metadata` | Body | 否 | `object` | 扩展元数据，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 新建连接详情对象 |
| `message` | `string` | `"Fiber connection created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/fiber/connections" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "connection_type": "patch",
    "src_endpoint_id": "fep-010203040506",
    "dst_endpoint_id": "fep-c0001a000001",
    "is_exclusive": true,
    "attenuation_db": 0.35
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/fiber/connections",
    json_body={
        "connection_type": "patch",
        "src_endpoint_id": "fep-010203040506",
        "dst_endpoint_id": "fep-c0001a000001",
        "is_exclusive": True,
        "attenuation_db": 0.35,
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "fcon-998877665544",
    "tenant_id": "tenant-default",
    "site_id": "site_dc1",
    "connection_type": "patch",
    "src_endpoint_id": "fep-010203040506",
    "dst_endpoint_id": "fep-c0001a000001",
    "is_exclusive": 1,
    "attenuation_db": 0.35,
    "metadata": {},
    "created_at": "2026-12-29T06:15:00+00:00"
  },
  "message": "Fiber connection created"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "ENDPOINT_OCCUPIED",
    "message": "Endpoint fep-010203040506 is already occupied by an exclusive connection",
    "details": {
      "endpoint_id": "fep-010203040506",
      "existing_connection_id": "fcon-998877665544",
      "connection_type": "patch"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `FIBER_ENDPOINT_NOT_FOUND` / `SITE_NOT_FOUND` | 源/目标端点或站点不存在 |
| `409` | `CONNECTION_ALREADY_EXISTS` / `ENDPOINT_OCCUPIED` | 相同连接已存在或端点已被独占占用 |
| `422` | `INVALID_CONNECTION` / `INVALID_CONNECTION_TYPE` / `SELF_CONNECTION_FORBIDDEN` | 参数非法或试图自环连接 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除光纤连接（`DELETE /api/fiber/connections/{connection_id}`）

### 1. 接口描述
- **功能说明**：删除指定光纤连接；若关联纤芯已无其他非直通活动连接（且当前状态非 `fault`/`reserved`），自动将其状态恢复为 `free`。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对连接本身及其源/目标端点均具备 `rack` 资源的 `delete` 权限。
- **限额与约束**：操作在事务锁内完成并推进图谱版本号。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/fiber/connections/{connection_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `connection_id` | Path | 是 | `string` | 光纤连接 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | `{"deleted": true, "connection_id": "<id>"}` |
| `message` | `string` | `"Fiber connection deleted"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/fiber/connections/fcon-998877665544" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/fiber/connections/fcon-998877665544")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "deleted": true,
    "connection_id": "fcon-998877665544"
  },
  "message": "Fiber connection deleted"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "FIBER_CONNECTION_NOT_FOUND",
    "message": "Fiber connection not found: fcon-missing",
    "details": {
      "connection_id": "fcon-missing"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `FIBER_CONNECTION_NOT_FOUND` | 光纤连接不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 追踪物理光路（`GET /api/fiber/trace`）

### 1. 接口描述
- **功能说明**：从指定起点端点或设备接口通道出发，执行有界深度与路径数限制的物理光路 DFS 追踪，返回主路径节点、边、断点、多分支列表及衰耗/OTDR 实测证据。
- **鉴权与权限**：需 `Viewer` 及以上角色，要求对起点端点具备 `rack` 资源 `view` 权限；遇到跨授权范围的连接或端点时自动按 `missing_termination` 截断（`include_scope_diagnostics=False`，不暴露未授权站点 ID）。
- **限额与约束**：`start_endpoint_id` 与 `interface_id` 至少传入其一；`max_depth` 范围 `1..128`（默认 `32`），`max_paths` 范围 `1..64`（默认 `8`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/fiber/trace`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `start_endpoint_id` | Query | 否 | `string \| null` | 起点光纤端点 ID（与 `interface_id` 二选一必填），最大长度 `128` |
| `interface_id` | Query | 否 | `string \| null` | 起点设备接口 ID（未传 `start_endpoint_id` 时必填），最大长度 `128` |
| `channel` | Query | 否 | `string` | 配合 `interface_id` 使用的通道名，默认 `"single"`，最大长度 `64` |
| `direction` | Query | 否 | `string` | 追踪方向标签，默认 `"forward"`，可选 `forward`、`reverse` |
| `max_depth` | Query | 否 | `integer` | 最大跳数深度，默认 `32`，范围 `1..128` |
| `max_paths` | Query | 否 | `integer` | 最大返回路径条数，默认 `8`，范围 `1..64` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.status` | `string` | 综合状态：`complete`、`incomplete`、`ambiguous`、`loop_detected` |
| `data.start_endpoint_id` | `string` | 起点端点 ID |
| `data.direction` | `string` | 追踪方向（`forward` 或 `reverse`） |
| `data.nodes` | `object[]` | 主路径有序端点列表 |
| `data.edges` | `object[]` | 主路径有序连接/纤芯边列表 |
| `data.break_point` | `object \| null` | 断点信息（`endpoint_id`、`endpoint_kind`、`label`、`site_id`、`reason`），完整路径时为 `null` |
| `data.paths` | `object[]` | 全部追踪路径候选列表 |
| `data.evidence` | `object` | 证据汇总，含 `hop_count`（`integer`）、`total_attenuation_db`（`number \| null`）、`measured_loss_db`（`number \| null`）、`measurements`（`object[]`）、`faulted_cores`（`object[]`） |
| `data.graph_revision` | `integer` | 当前授权范围对应的图谱版本号 |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/fiber/trace?interface_id=if-sw01-xge1&direction=forward&max_depth=32" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/fiber/trace",
    params={"interface_id": "if-sw01-xge1", "direction": "forward", "max_depth": "32"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "status": "complete",
    "start_endpoint_id": "fep-010203040506",
    "direction": "forward",
    "nodes": [
      {
        "id": "fep-010203040506",
        "endpoint_kind": "interface_channel",
        "label": "sh-core-sw01:XGigabitEthernet0/0/1:single",
        "site_id": "site_dc1",
        "device_id": "dev-sw01",
        "interface_id": "if-sw01-xge1",
        "status": "active"
      },
      {
        "id": "fep-090807060504",
        "endpoint_kind": "interface_channel",
        "label": "sh-agg-sw02:XGigabitEthernet0/0/24:single",
        "site_id": "site_dc1",
        "device_id": "dev-sw02",
        "interface_id": "if-sw02-xge24",
        "status": "active"
      }
    ],
    "edges": [
      {
        "edge_id": "fcon-998877665544",
        "edge_type": "patch",
        "from_endpoint_id": "fep-010203040506",
        "to_endpoint_id": "fep-090807060504",
        "attenuation_db": 0.35
      }
    ],
    "break_point": null,
    "paths": [],
    "evidence": {
      "hop_count": 1,
      "total_attenuation_db": 0.35,
      "measured_loss_db": null,
      "measurements": [],
      "faulted_cores": []
    },
    "graph_revision": 5
  },
  "message": ""
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "INVALID_TRACE_START",
    "message": "start_endpoint_id or interface_id is required",
    "details": {}
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 起点端点超出当前用户站点/租户授权范围 |
| `404` | `FIBER_ENDPOINT_NOT_FOUND` | 起点端点或接口对应端点不存在 |
| `422` | `INVALID_TRACE_START` / `INVALID_DIRECTION` | 未提供起点参数或追踪方向非法 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询光纤电路列表（`GET /api/fiber/circuits`）

### 1. 接口描述
- **功能说明**：查询授权范围内的逻辑光纤电路列表，支持按 `site_id` 筛选。
- **鉴权与权限**：需 `Viewer` 及以上角色，受 `rack` 资源 `view` 范围过滤。
- **限额与约束**：按 `circuit_code, id` 排序返回授权范围内全部电路。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/fiber/circuits`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤，最大长度 `128` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 光纤电路对象列表，含 `id`、`tenant_id`、`site_id`、`site_code`、`site_name`、`circuit_code`、`name`、`role`、`status`、`endpoint_a_id`、`endpoint_z_id`、`core_ids`（`string[]`）、`cable_ids`（`string[]`）、`metadata`、`created_at`、`updated_at` |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/fiber/circuits?site_id=site_dc1" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/fiber/circuits", params={"site_id": "site_dc1"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "fcir-1234567890ab",
      "tenant_id": "tenant-default",
      "site_id": "site_dc1",
      "circuit_code": "CIR-CORE-PRI-01",
      "name": "核心互联主光路",
      "role": "primary",
      "status": "active",
      "endpoint_a_id": "fep-010203040506",
      "endpoint_z_id": "fep-090807060504",
      "core_ids": ["fcab-112233445566:c0001"],
      "cable_ids": ["fcab-112233445566"],
      "metadata": {},
      "created_at": "2026-12-29T06:20:00+00:00",
      "updated_at": "2026-12-29T06:20:00+00:00"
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

## 创建光纤电路（`POST /api/fiber/circuits`）

### 1. 接口描述
- **功能说明**：登记一条逻辑光纤电路（支持标注 `primary`/`backup`/`standalone` 角色以及关联 A/Z 端点、纤芯与光缆集合），用于同路由与主备同宿 SPOF 风险分析。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对 `site_id` 具备 `rack` 资源的 `create` 权限，且对传入的 `endpoint_a_id`、`endpoint_z_id` 及 `cable_ids` 均具备 `view` 权限。
- **限额与约束**：`circuit_code` 在同站点内唯一，留空时自动生成 `CIR-XXXXXXXX`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/fiber/circuits`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Body | 是 | `string` | 所属站点 ID，长度 `1..128` |
| `name` | Body | 是 | `string` | 电路名称，长度 `1..160` |
| `circuit_code` | Body | 否 | `string` | 电路编码，默认 `""`（自动生成），最大长度 `64` |
| `role` | Body | 否 | `string` | 电路角色，默认 `"standalone"`，可选 `primary`、`backup`、`standalone` |
| `status` | Body | 否 | `string` | 状态，默认 `"active"`，可选 `active`、`planned`、`degraded`、`down`、`retired` |
| `endpoint_a_id` | Body | 否 | `string \| null` | A 端端点 ID，最大长度 `128` |
| `endpoint_z_id` | Body | 否 | `string \| null` | Z 端端点 ID，最大长度 `128` |
| `core_ids` | Body | 否 | `string[]` | 关联纤芯 ID 列表，默认 `[]` |
| `cable_ids` | Body | 否 | `string[]` | 关联光缆 ID 列表，默认 `[]` |
| `metadata` | Body | 否 | `object` | 扩展元数据，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 新建光纤电路详情对象 |
| `message` | `string` | `"Fiber circuit created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/fiber/circuits" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "site_id": "site_dc1",
    "name": "核心互联主光路",
    "circuit_code": "CIR-CORE-PRI-01",
    "role": "primary",
    "endpoint_a_id": "fep-010203040506",
    "endpoint_z_id": "fep-090807060504",
    "cable_ids": ["fcab-112233445566"]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/fiber/circuits",
    json_body={
        "site_id": "site_dc1",
        "name": "核心互联主光路",
        "circuit_code": "CIR-CORE-PRI-01",
        "role": "primary",
        "endpoint_a_id": "fep-010203040506",
        "endpoint_z_id": "fep-090807060504",
        "cable_ids": ["fcab-112233445566"],
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "fcir-1234567890ab",
    "tenant_id": "tenant-default",
    "site_id": "site_dc1",
    "circuit_code": "CIR-CORE-PRI-01",
    "name": "核心互联主光路",
    "role": "primary",
    "status": "active",
    "endpoint_a_id": "fep-010203040506",
    "endpoint_z_id": "fep-090807060504",
    "core_ids": [],
    "cable_ids": ["fcab-112233445566"],
    "metadata": {},
    "created_at": "2026-12-29T06:20:00+00:00",
    "updated_at": "2026-12-29T06:20:00+00:00"
  },
  "message": "Fiber circuit created"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "CIRCUIT_CODE_CONFLICT",
    "message": "Circuit code 'CIR-CORE-PRI-01' already exists in site site_dc1",
    "details": {
      "site_id": "site_dc1",
      "circuit_code": "CIR-CORE-PRI-01"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `SITE_NOT_FOUND` / `FIBER_ENDPOINT_NOT_FOUND` / `FIBER_CABLE_NOT_FOUND` | 站点、端点或光缆不存在 |
| `409` | `CIRCUIT_CODE_CONFLICT` | 同站点下 `circuit_code` 已存在 |
| `422` | `INVALID_CIRCUIT` / `INVALID_CIRCUIT_ROLE` / `INVALID_CIRCUIT_STATUS` | 电路字段或枚举值非法 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分析光纤电路影响面与单点风险（`GET /api/fiber/circuits/{circuit_id}/impact`）

### 1. 接口描述
- **功能说明**：综合电路静态配置与从 A 端实时追踪的光路结果，计算受影响光缆/纤芯、共享管道编码、同路由光缆/电路以及主备同宿（`primary_backup_shared_fate`）SPOF 风险。
- **鉴权与权限**：需 `Viewer` 及以上角色，要求对目标电路具备 `rack` 资源 `view` 权限；所有关联光缆/电路均按当前用户授权范围隔离。
- **限额与约束**：只读分析接口。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/fiber/circuits/{circuit_id}/impact`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `circuit_id` | Path | 是 | `string` | 光纤电路 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.circuit` | `object` | 电路详情对象 |
| `data.trace` | `object \| null` | 从 `endpoint_a_id` 发起的光路追踪结果（无 A 端时为 `null`） |
| `data.affected_cable_ids` | `string[]` | 涉及的全部光缆 ID 列表 |
| `data.affected_core_ids` | `string[]` | 涉及的全部纤芯 ID 列表 |
| `data.shared_duct_codes` | `string[]` | 途经的共享管孔/路由编码列表 |
| `data.co_routed_cables` | `object[]` | 共享同一管道编码的其他光缆列表 |
| `data.co_routed_circuits` | `object[]` | 存在光缆/纤芯重叠的其他电路列表 |
| `data.spof_risks` | `object[]` | 主备同宿风险列表（`risk_type: "primary_backup_shared_fate"`） |
| `data.graph_revision` | `integer` | 图谱版本号 |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/fiber/circuits/fcir-1234567890ab/impact" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/fiber/circuits/fcir-1234567890ab/impact")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "circuit": {
      "id": "fcir-1234567890ab",
      "circuit_code": "CIR-CORE-PRI-01",
      "name": "核心互联主光路",
      "role": "primary",
      "status": "active"
    },
    "trace": null,
    "affected_cable_ids": ["fcab-112233445566"],
    "affected_core_ids": ["fcab-112233445566:c0001"],
    "shared_duct_codes": ["DUCT-EAST-01"],
    "co_routed_cables": [
      {
        "id": "fcab-223344556677",
        "cable_code": "CAB-BAK-01",
        "name": "备用光缆A-B",
        "site_id": "site_dc1",
        "shared_duct_code": "DUCT-EAST-01"
      }
    ],
    "co_routed_circuits": [
      {
        "circuit_id": "fcir-9876543210fe",
        "circuit_code": "CIR-CORE-BAK-01",
        "name": "核心互联备光路",
        "role": "backup",
        "overlap_cable_ids": ["fcab-223344556677"],
        "overlap_core_ids": []
      }
    ],
    "spof_risks": [
      {
        "risk_type": "primary_backup_shared_fate",
        "peer_circuit_id": "fcir-9876543210fe",
        "shared_cable_ids": ["fcab-223344556677"],
        "shared_duct_codes": ["DUCT-EAST-01"]
      }
    ],
    "graph_revision": 6
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "FIBER_CIRCUIT_NOT_FOUND",
    "message": "Fiber circuit not found: fcir-missing",
    "details": {
      "circuit_id": "fcir-missing"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 电路不在当前用户授权范围内 |
| `404` | `FIBER_CIRCUIT_NOT_FOUND` | 光纤电路不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 录入光路衰耗测量记录（`POST /api/fiber/measurements`）

### 1. 接口描述
- **功能说明**：为指定光纤对象（纤芯、光缆、连接、电路或端点）记录一条 OTDR/光功率计衰耗测试结果，供光路追踪证据汇总展示。
- **鉴权与权限**：需 `Operator` 及以上角色；若指定 `site_id` 需具备该站点的 `rack` 资源 `update` 权限，未指定时需在租户内拥有至少一个可更新站点（空范围返回 `403`）。
- **限额与约束**：`wavelength_nm` 须 `>= 1`（默认 `1310`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/fiber/measurements`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `target_type` | Body | 是 | `string` | 测量对象类型：`core`、`cable`、`connection`、`circuit`、`endpoint` |
| `target_id` | Body | 是 | `string` | 目标对象 ID，长度 `1..128` |
| `loss_db` | Body | 是 | `number` | 实测光衰耗值 |
| `direction` | Body | 否 | `string` | 测量方向，默认 `"A_to_Z"`，可选 `A_to_Z`、`Z_to_A`、`bidirectional`、`forward`、`reverse` |
| `wavelength_nm` | Body | 否 | `integer \| null` | 测试波长（nm），默认 `1310`，须 `>= 1` |
| `unit` | Body | 否 | `string` | 单位，默认 `"dB"`，最大长度 `16` |
| `source` | Body | 否 | `string` | 测量来源，默认 `"otdr"`，最大长度 `64` |
| `site_id` | Body | 否 | `string \| null` | 归属站点 ID，最大长度 `128` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 测量记录对象，含 `id`、`tenant_id`、`site_id`、`target_type`、`target_id`、`direction`、`wavelength_nm`、`loss_db`、`unit`、`source`、`measured_at` |
| `message` | `string` | `"Fiber measurement recorded"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/fiber/measurements" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "target_type": "core",
    "target_id": "fcab-112233445566:c0001",
    "direction": "A_to_Z",
    "wavelength_nm": 1310,
    "loss_db": 1.42,
    "source": "otdr",
    "site_id": "site_dc1"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/fiber/measurements",
    json_body={
        "target_type": "core",
        "target_id": "fcab-112233445566:c0001",
        "direction": "A_to_Z",
        "wavelength_nm": 1310,
        "loss_db": 1.42,
        "source": "otdr",
        "site_id": "site_dc1",
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "fmea-556677889900",
    "tenant_id": "tenant-default",
    "site_id": "site_dc1",
    "target_type": "core",
    "target_id": "fcab-112233445566:c0001",
    "direction": "A_to_Z",
    "wavelength_nm": 1310,
    "loss_db": 1.42,
    "unit": "dB",
    "source": "otdr",
    "measured_at": "2026-12-29T06:25:00+00:00"
  },
  "message": "Fiber measurement recorded"
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "INVALID_MEASUREMENT_TARGET",
    "message": "Invalid target_type: rack",
    "details": {}
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `HTTP_403` | 未指定站点且用户无可用更新站点权限 |
| `422` | `INVALID_MEASUREMENT` / `INVALID_MEASUREMENT_TARGET` / `INVALID_MEASUREMENT_DIRECTION` | 目标 ID 缺失或枚举值非法 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 核对物理光路与 LLDP 拓扑差异（`GET /api/fiber/mismatches`）

### 1. 接口描述
- **功能说明**：批量比对物理光路追踪结果与已采集的接口状态（`interfaces.oper_status`）及 LLDP 拓扑邻接（`topology_links`），输出 `lldp_peer_mismatch`、`physical_complete_with_link_down`、`physical_incomplete_with_lldp_up` 三类异常；只读核对，`auto_mutated` 恒为 `false`。
- **鉴权与权限**：需 `Viewer` 及以上角色，要求许可证同时启用 `dcim` 与 `topology` 模块；支持按授权站点范围过滤，指定 `start_endpoint_id` 或 `interface_id` 时校验单端点 `view` 权限。
- **限额与约束**：仅检查 `endpoint_kind="interface_channel"` 的端点。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/fiber/mismatches`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤，最大长度 `128` |
| `interface_id` | Query | 否 | `string \| null` | 仅核对指定设备接口 ID，最大长度 `128` |
| `start_endpoint_id` | Query | 否 | `string \| null` | 仅核对指定光纤端点 ID（优先于 `interface_id`），最大长度 `128` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.status` | `string` | `"ok"` 或 `"mismatch_detected"` |
| `data.checked_count` | `integer` | 已核对接口通道端点数量 |
| `data.mismatch_count` | `integer` | 检出差异条数 |
| `data.mismatches` | `object[]` | 差异明细数组，每项含 `endpoint_id`、`interface_id`、`classification`、`physical_status`、`physical_peer_interface_id`（`string \| null`）、`observed_lldp_peer_interface_ids`（`string[]`）、`interface_oper_status`（`string \| null`） |
| `data.auto_mutated` | `boolean` | 恒为 `false`（仅汇报，不自动改写数据） |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/fiber/mismatches?site_id=site_dc1" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/fiber/mismatches", params={"site_id": "site_dc1"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "status": "mismatch_detected",
    "checked_count": 12,
    "mismatch_count": 1,
    "mismatches": [
      {
        "endpoint_id": "fep-010203040506",
        "interface_id": "if-sw01-xge1",
        "classification": "lldp_peer_mismatch",
        "physical_status": "complete",
        "physical_peer_interface_id": "if-sw02-xge24",
        "observed_lldp_peer_interface_ids": ["if-sw03-xge1"],
        "interface_oper_status": "up"
      }
    ],
    "auto_mutated": false
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "LICENSE_MODULE_DISABLED",
    "message": "Current license does not include module 'topology'",
    "details": {
      "module": "topology",
      "required_modules": ["dcim", "topology"]
    },
    "module": "topology"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | 许可证未包含 `dcim` 或 `topology` 模块 |
| `404` | `FIBER_ENDPOINT_NOT_FOUND` | 指定的 `start_endpoint_id` 或 `interface_id` 无对应端点 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 ODF 配线架列表（`GET /api/odf/frames`）

### 1. 接口描述
- **功能说明**：查询授权范围内的 ODF 光纤配线架列表及其各熔配盘（Tray）芯数统计摘要，带短周期服务端读缓存。
- **鉴权与权限**：需 `Viewer` 及以上角色，受 `rack` 资源 `view` 范围过滤。
- **限额与约束**：无分页参数；支持按 `site_id` 与多字段关键字筛选。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/odf/frames`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤，默认 `""`，最大长度 `64` |
| `keyword` | Query | 否 | `string` | 按名称、编码、厂商、型号、机房或站点关键字模糊搜索，默认 `""`，最大长度 `200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | ODF 配线架列表，含基础属性、`site_label`、`design_cores`、`installed_cores`、`total_cores`、`occupied_cores`、`reserved_cores`、`fault_cores`、`occupied_and_fault_cores`、`allocatable_cores`、`idle_cores`、`patch_cord_count`、`utilization_pct`（`number`）、`metrics_scope`（`object`）及 `trays`（`object[]`） |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/odf/frames?site_id=site_dc1&keyword=ODF-A" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/odf/frames", params={"site_id": "site_dc1", "keyword": "ODF-A"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "odf-frame-01",
      "site_id": "site_dc1",
      "site_label": "上海一区机房",
      "frame_code": "ODF-A01",
      "name": "A列主配线架01",
      "vendor": "Huawei",
      "model": "GPX147-576F",
      "tray_count": 12,
      "ports_per_tray": 48,
      "design_cores": 576,
      "installed_cores": 576,
      "total_cores": 576,
      "occupied_cores": 96,
      "reserved_cores": 12,
      "fault_cores": 2,
      "occupied_and_fault_cores": 1,
      "allocatable_cores": 467,
      "idle_cores": 467,
      "patch_cord_count": 48,
      "utilization_pct": 16.7,
      "connector_type": "LC/UPC",
      "fiber_mode": "OS2",
      "status": "active",
      "trays": []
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

## 查询 ODF 全局汇总统计（`GET /api/odf/stats`）

### 1. 接口描述
- **功能说明**：汇总当前用户授权范围内全部 ODF 配线架的架数、盘数、设计芯数、已安装芯数、在用/预留/故障/可分配芯数、跳纤条数及综合利用率。
- **鉴权与权限**：需 `Viewer` 及以上角色，受 `rack` 资源 `view` 范围过滤。
- **限额与约束**：使用服务端读缓存，ODF 写操作会自动失效缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/odf/stats`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.total_frames` | `integer` | ODF 配线架总数 |
| `data.total_trays` | `integer` | 熔配盘总数 |
| `data.design_cores` | `integer` | 设计总芯数 |
| `data.installed_cores` | `integer` | 已安装总芯数 |
| `data.total_cores` | `integer` | 总芯数（同 `installed_cores`） |
| `data.occupied_cores` | `integer` | 在用芯数 |
| `data.reserved_cores` | `integer` | 预留芯数 |
| `data.fault_cores` | `integer` | 故障芯数 |
| `data.occupied_and_fault_cores` | `integer` | 故障且在用芯数 |
| `data.allocatable_cores` | `integer` | 可分配空闲芯数 |
| `data.idle_cores` | `integer` | 空闲芯数（同 `allocatable_cores`） |
| `data.patch_cord_count` | `integer` | 逻辑跳纤/电路条数 |
| `data.utilization_pct` | `number` | 综合利用率百分比（保留 1 位小数） |
| `data.metrics_scope` | `object` | 统计口径说明对象 |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/odf/stats" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/odf/stats")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "total_frames": 4,
    "total_trays": 48,
    "design_cores": 2304,
    "installed_cores": 2304,
    "total_cores": 2304,
    "occupied_cores": 384,
    "reserved_cores": 24,
    "fault_cores": 3,
    "occupied_and_fault_cores": 1,
    "allocatable_cores": 1894,
    "idle_cores": 1894,
    "patch_cord_count": 192,
    "utilization_pct": 16.7,
    "metrics_scope": {
      "unit": "fiber_core",
      "capacity_basis": "installed_tray_ports",
      "utilization_formula": "occupied_cores / installed_cores * 100",
      "occupied_cores": 384,
      "patch_cord_count": 192
    }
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

## 检索 ODF 跳纤连接记录（`GET /api/odf/trace`）

### 1. 接口描述
- **功能说明**：按端口编码、A/Z 端设备名、接口名、对端标签、线缆标签、电路号或配线架名快速模糊检索授权范围内的 ODF 端口跳纤记录。
- **鉴权与权限**：需 `Viewer` 及以上角色，受 `rack` 资源 `view` 范围过滤。
- **限额与约束**：`q` 为空时直接返回空数组 `[]`；`limit` 默认 `100`，范围 `1..200`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/odf/trace`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 检索关键字，默认 `""`，最大长度 `200` |
| `limit` | Query | 否 | `integer` | 返回上限，默认 `100`，范围 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 匹配的 ODF 端口连接记录列表，含端口字段与 `frame_name`、`frame_code`、`room`、`row`、`site_code`、`site_name`、`site_label` |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/odf/trace?q=CAB-001&limit=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/odf/trace", params={"q": "CAB-001", "limit": "50"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "odf-port-001",
      "frame_id": "odf-frame-01",
      "frame_name": "A列主配线架01",
      "frame_code": "ODF-A01",
      "tray_no": 1,
      "port_no": 1,
      "port_code": "A01-01",
      "status": "occupied",
      "allocation_state": "occupied",
      "fault_flag": false,
      "a_device_name": "sh-core-sw01",
      "a_interface_name": "XGigabitEthernet0/0/1",
      "z_endpoint_type": "odf",
      "z_odf_frame_id": "odf-frame-02",
      "z_odf_port_code": "A01-01",
      "cable_tag": "CAB-001",
      "circuit_id": "CIR-001",
      "attenuation_db": 0.4,
      "site_label": "上海一区机房"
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
      "type": "less_than_equal",
      "loc": ["query", "limit"],
      "msg": "Input should be less than or equal to 200"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## ODF 双向光路逐跳追踪（`GET /api/odf/path-trace`）

### 1. 接口描述
- **功能说明**：从指定 ODF 配线架的起始端口出发，沿 `a_to_z`、`z_to_a` 或 `both` 方向逐跳追踪 ODF 级联跳纤路径，自动检测环路、跳数上限、故障端口、缺失映射与断路，并累计光衰耗。
- **鉴权与权限**：需 `Viewer` 及以上角色，要求对起始 `frame_id` 具备 `rack` 资源 `view` 权限；跨授权站点/租户的对端 ODF 仅报告 `PEER_FRAME_NOT_FOUND` 而不泄露跨站点元数据。
- **限额与约束**：必须提供 `port_code`（如 `A01-01`）或同时提供 `tray_no` 与 `port_no`；`max_hops` 默认 `16`，范围 `1..64`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/odf/path-trace`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `frame_id` | Query | 是 | `string` | 起始 ODF 配线架 ID，长度 `1..50` |
| `port_code` | Query | 否 | `string` | 起始端口编码（如 `A01-01`），未传时须传 `tray_no` 与 `port_no`，最大长度 `48` |
| `tray_no` | Query | 否 | `integer \| null` | 起始盘号，范围 `1..24` |
| `port_no` | Query | 否 | `integer \| null` | 起始端口号，范围 `1..96` |
| `direction` | Query | 否 | `string` | 追踪方向，默认 `"both"`，可选 `a_to_z`、`z_to_a`、`both` |
| `max_hops` | Query | 否 | `integer` | 最大跳数限制，默认 `16`，范围 `1..64` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.start` | `object` | 起始端口元数据（`frame_id`、`frame_name`、`frame_code`、`port_code`） |
| `data.direction` | `string` | 实际追踪方向 |
| `data.path_status` | `string` | 路径结论：`complete`、`incomplete`、`disconnected`、`loop`、`limit` |
| `data.hop_count` | `integer` | 有序总跳数 |
| `data.total_attenuation_db` | `number \| null` | 各跳已记录衰耗之和（dB），无记录时为 `null` |
| `data.hops` | `object[]` | 合并去重后的完整跳点列表 |
| `data.a_to_z_hops` | `object[]` | 正向（A→Z）跳点列表 |
| `data.z_to_a_hops` | `object[]` | 反向（Z→A）跳点列表 |
| `data.warnings` | `object[]` | 告警列表（含 `code`、`message`、`frame_id`、`port_code`） |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/odf/path-trace?frame_id=odf-frame-01&port_code=A01-01&direction=both&max_hops=16" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/odf/path-trace",
    params={
        "frame_id": "odf-frame-01",
        "port_code": "A01-01",
        "direction": "both",
        "max_hops": "16",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "start": {
      "frame_id": "odf-frame-01",
      "frame_name": "A列主配线架01",
      "frame_code": "ODF-A01",
      "port_code": "A01-01"
    },
    "direction": "both",
    "path_status": "complete",
    "hop_count": 2,
    "total_attenuation_db": 0.75,
    "hops": [
      {
        "frame_id": "odf-frame-01",
        "frame_name": "A列主配线架01",
        "frame_code": "ODF-A01",
        "tray_no": 1,
        "port_no": 1,
        "port_code": "A01-01",
        "status": "occupied",
        "allocation_state": "occupied",
        "fault_flag": false,
        "attenuation_db": 0.4
      }
    ],
    "a_to_z_hops": [],
    "z_to_a_hops": [],
    "warnings": []
  },
  "message": ""
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "port_code or (tray_no and port_no) is required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | `direction` 非法、未提供 `port_code` 且缺 `tray_no`/`port_no`，或 `port_no` 越界 |
| `404` | `NOT_FOUND` | 起始 ODF 配线架或熔配盘不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 检索可绑定 ODF 的设备列表（`GET /api/odf/lookup/devices`）

### 1. 接口描述
- **功能说明**：为 ODF 端口 A/Z 端绑定选择器提供轻量级设备检索，返回授权范围内去重后的设备摘要信息。
- **鉴权与权限**：需 `Viewer` 及以上角色，受 `rack` 资源 `view` 范围过滤。
- **限额与约束**：`limit` 默认 `80`，范围 `1..200`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/odf/lookup/devices`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 按主机名、IP、厂商、型号、机柜名或资产标签模糊筛选，默认 `""`，最大长度 `120` |
| `limit` | Query | 否 | `integer` | 最大返回条数，默认 `80`，范围 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 设备摘要列表，每项含 `id`、`hostname`、`ip_address`、`vendor`、`model`、`role`、`rack_name` |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/odf/lookup/devices?q=core-sw&limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/odf/lookup/devices", params={"q": "core-sw", "limit": "20"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "dev-sw01",
      "hostname": "sh-core-sw01",
      "ip_address": "198.51.100.11",
      "vendor": "Huawei",
      "model": "CE6881-48S6CQ",
      "role": "core_switch",
      "rack_name": "A-01"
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

## 检索设备可绑定物理接口列表（`GET /api/odf/lookup/devices/{device_id}/interfaces`）

### 1. 接口描述
- **功能说明**：查询指定设备下可用于 ODF 跳纤绑定的物理接口列表（自动过滤子接口 `.` 及 `vlan`/`loopback`/`eth-trunk`/`mgmt` 等虚拟或管理口前缀，并按接口自然序排序）。
- **鉴权与权限**：需 `Viewer` 及以上角色，要求对目标设备具备 `rack` 资源 `view` 权限。
- **限额与约束**：仅返回非虚拟物理接口。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/odf/lookup/devices/{device_id}/interfaces`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 接口列表，每项含 `interface_name`、`oper_status`、`speed`、`description` |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/odf/lookup/devices/dev-sw01/interfaces" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/odf/lookup/devices/dev-sw01/interfaces")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "interface_name": "XGigabitEthernet0/0/1",
      "oper_status": "up",
      "speed": 10000000000,
      "description": "To-Agg-SW02"
    }
  ],
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Device not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `NOT_FOUND` | 设备不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 ODF 配线架（`POST /api/odf/frames`）

### 1. 接口描述
- **功能说明**：新建一座 ODF 光纤配线架，并按 `tray_count` 与 `ports_per_tray` 自动初始化对应数量的熔配盘（`A01..A<N>`）；创建成功后自动失效 ODF 与机柜读缓存。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对目标站点具备 `rack` 资源的 `create` 权限（`site_id` 留空时允许单活跃站点回退）；若传入 `rack_id`，还需对机柜具备 `update` 权限且机柜必须与 ODF 归属同一站点；受许可证 `max_odf_frames` 配额限制。
- **限额与约束**：`tray_count` 范围 `1..24`（默认 `12`），`ports_per_tray` 范围 `12..96`（默认 `48`）；`frame_code` 全局唯一，留空自动生成 `ODF_XXXXXXXX`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/odf/frames`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | ODF 配线架名称，长度 `1..120` |
| `site_id` | Body | 否 | `string` | 所属站点 ID，默认 `""`（单活跃站点自动回退），最大长度 `50` |
| `frame_code` | Body | 否 | `string` | 配线架唯一编码，默认 `""`（自动生成），最大长度 `64` |
| `vendor` | Body | 否 | `string` | 厂商，默认 `"Huawei"`，最大长度 `80` |
| `model` | Body | 否 | `string` | 型号，默认 `"GPX147-576F"`，最大长度 `120` |
| `floor` | Body | 否 | `string` | 楼层，默认 `""`，最大长度 `100` |
| `room` | Body | 否 | `string` | 机房房间，默认 `""`，最大长度 `100` |
| `row` | Body | 否 | `string` | 列号，默认 `""`，最大长度 `50` |
| `rack_id` | Body | 否 | `string` | 绑定机柜 ID（须与 ODF 属于同一站点），默认 `""`，最大长度 `50` |
| `tray_count` | Body | 否 | `integer` | 熔配盘数量，默认 `12`，范围 `1..24` |
| `ports_per_tray` | Body | 否 | `integer` | 每盘芯数，默认 `48`，范围 `12..96` |
| `connector_type` | Body | 否 | `string` | 适配器端面类型，默认 `"LC/UPC"`，可选 `LC/UPC`、`LC/APC`、`SC/UPC`、`SC/APC`、`MPO-12`、`MPO-24`、`FC/UPC` |
| `fiber_mode` | Body | 否 | `string` | 光纤模式，默认 `"OS2"`，可选 `OS2`、`OM4`、`OM3`、`mixed` |
| `status` | Body | 否 | `string` | 状态，默认 `"active"`，可选 `active`、`planned`、`maintenance`、`retired` |
| `remarks` | Body | 否 | `string` | 备注，默认 `""`，最大长度 `1000` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 完整 ODF 配线架详情（含 `trays` 与各盘展开的 `ports`、`active_links` 及容量指标） |
| `message` | `string` | `"ODF frame created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/odf/frames" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "A列主配线架01",
    "site_id": "site_dc1",
    "frame_code": "ODF-A01",
    "vendor": "Huawei",
    "model": "GPX147-576F",
    "tray_count": 12,
    "ports_per_tray": 48,
    "connector_type": "LC/UPC",
    "fiber_mode": "OS2"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/odf/frames",
    json_body={
        "name": "A列主配线架01",
        "site_id": "site_dc1",
        "frame_code": "ODF-A01",
        "vendor": "Huawei",
        "model": "GPX147-576F",
        "tray_count": 12,
        "ports_per_tray": 48,
        "connector_type": "LC/UPC",
        "fiber_mode": "OS2",
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "odf-frame-01",
    "site_id": "site_dc1",
    "frame_code": "ODF-A01",
    "name": "A列主配线架01",
    "tray_count": 12,
    "ports_per_tray": 48,
    "total_cores": 576,
    "installed_cores": 576,
    "occupied_cores": 0,
    "allocatable_cores": 576,
    "trays": [],
    "active_links": []
  },
  "message": "ODF frame created"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "ODF_FRAME_CODE_EXISTS",
    "message": "ODF frame_code already exists: ODF-A01",
    "details": {}
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | `connector_type`、`fiber_mode`、`status` 非法或名称为空 |
| `403` | `LICENSE_QUOTA_EXCEEDED` | 超出许可证 `max_odf_frames` 配额限制 |
| `409` | `ODF_FRAME_CODE_EXISTS` | `frame_code` 已存在 |
| `422` | `ODF_RACK_SITE_MISMATCH` | 绑定的 `rack_id` 不属于 ODF 所在站点 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 ODF 配线架详情（`GET /api/odf/frames/{frame_id}/detail`）

### 1. 接口描述
- **功能说明**：获取单个 ODF 配线架的完整详情，包含容量指标、全部熔配盘及每个熔配盘内从 `1..port_count` 展开的完整端口矩阵与 `active_links` 活动跳纤列表。
- **鉴权与权限**：需 `Viewer` 及以上角色，要求对目标配线架具备 `rack` 资源 `view` 权限。
- **限额与约束**：带短周期服务端读缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/odf/frames/{frame_id}/detail`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `frame_id` | Path | 是 | `string` | ODF 配线架 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 配线架详情对象，包含基础信息、容量统计指标、`trays`（每盘内含 `ports` 数组）和 `active_links`（`object[]`） |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/odf/frames/odf-frame-01/detail" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/odf/frames/odf-frame-01/detail")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "odf-frame-01",
    "site_id": "site_dc1",
    "site_label": "上海一区机房",
    "frame_code": "ODF-A01",
    "name": "A列主配线架01",
    "design_cores": 576,
    "installed_cores": 576,
    "occupied_cores": 1,
    "allocatable_cores": 575,
    "utilization_pct": 0.2,
    "trays": [
      {
        "id": "tray-01",
        "tray_no": 1,
        "tray_code": "A01",
        "port_count": 48,
        "occupied_count": 1,
        "ports": []
      }
    ],
    "active_links": []
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "ODF frame not found: odf-missing"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `NOT_FOUND` | ODF 配线架不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新 ODF 配线架信息（`PUT /api/odf/frames/{frame_id}`）

### 1. 接口描述
- **功能说明**：部分更新 ODF 配线架的元数据（仅修改请求体中显式传入的字段）；若变更站点或绑定机柜，校验新站点权限及机柜与站点一致性，成功后自动失效读缓存。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对目标配线架具备 `rack` 资源 `update` 权限；若修改 `site_id` 需具备目标站点 `update` 权限；若绑定/迁移 `rack_id` 需具备目标机柜 `update` 权限。
- **限额与约束**：不可通过本接口直接修改盘数或每盘芯数（熔配盘容量调整请调用 `PUT /api/odf/trays/{tray_id}`）。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/odf/frames/{frame_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `frame_id` | Path | 是 | `string` | ODF 配线架 ID |
| `name` | Body | 否 | `string \| null` | 配线架名称，长度 `1..120` |
| `site_id` | Body | 否 | `string \| null` | 站点 ID，最大长度 `50` |
| `frame_code` | Body | 否 | `string \| null` | 唯一编码，最大长度 `64` |
| `vendor` | Body | 否 | `string \| null` | 厂商，最大长度 `80` |
| `model` | Body | 否 | `string \| null` | 型号，最大长度 `120` |
| `floor` | Body | 否 | `string \| null` | 楼层，最大长度 `100` |
| `room` | Body | 否 | `string \| null` | 机房房间，最大长度 `100` |
| `row` | Body | 否 | `string \| null` | 列号，最大长度 `50` |
| `rack_id` | Body | 否 | `string \| null` | 绑定机柜 ID，最大长度 `50` |
| `connector_type` | Body | 否 | `string \| null` | 端面类型（`LC/UPC`、`LC/APC`、`SC/UPC`、`SC/APC`、`MPO-12`、`MPO-24`、`FC/UPC`） |
| `fiber_mode` | Body | 否 | `string \| null` | 光纤模式（`OS2`、`OM4`、`OM3`、`mixed`） |
| `status` | Body | 否 | `string \| null` | 状态（`active`、`planned`、`maintenance`、`retired`） |
| `remarks` | Body | 否 | `string \| null` | 备注，最大长度 `1000` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 更新后的完整 ODF 配线架详情 |
| `message` | `string` | `"ODF frame updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/odf/frames/odf-frame-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "room": "二楼核心机房",
    "status": "maintenance",
    "remarks": "A03盘割接维护中"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/odf/frames/odf-frame-01",
    json_body={"room": "二楼核心机房", "status": "maintenance", "remarks": "A03盘割接维护中"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "odf-frame-01",
    "frame_code": "ODF-A01",
    "name": "A列主配线架01",
    "room": "二楼核心机房",
    "status": "maintenance",
    "remarks": "A03盘割接维护中"
  },
  "message": "ODF frame updated"
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "ODF_RACK_SITE_MISMATCH",
    "message": "Bound rack does not belong to the ODF frame site"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | 字段为空或枚举值不合法 |
| `404` | `NOT_FOUND` | ODF 配线架或绑定机柜不存在 |
| `409` | `ODF_FRAME_CODE_EXISTS` | 修改后的 `frame_code` 与其他配线架冲突 |
| `422` | `ODF_RACK_SITE_MISMATCH` | 绑定的机柜与 ODF 不在同一站点 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除 ODF 配线架（`DELETE /api/odf/frames/{frame_id}`）

### 1. 接口描述
- **功能说明**：删除指定 ODF 配线架及其下属熔配盘与端口；默认（`force=false`）若存在在用/预留跳纤或外部 ODF 互联引用，返回 `409 ODF_DELETE_BLOCKED` 与依赖明细；`force=true` 时清除外部引用并强制级联删除。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对目标配线架具备 `rack` 资源 `delete` 权限；依赖详情按当前用户授权范围脱敏外部站点名称。
- **限额与约束**：删除前加行锁，并同步置空 `spatial_layout_items` 与 `fiber_endpoints` 中的 `odf_frame_id` 外键引用。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/odf/frames/{frame_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `frame_id` | Path | 是 | `string` | ODF 配线架 ID |
| `force` | Query | 否 | `boolean` | 是否忽略活动跳纤与外部引用强制删除，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object \| null` | 固定为 `null` |
| `message` | `string` | `"ODF frame deleted"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/odf/frames/odf-frame-01?force=false" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/odf/frames/odf-frame-01", params={"force": "false"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": null,
  "message": "ODF frame deleted"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "ODF_DELETE_BLOCKED",
    "message": "无法删除：该 ODF 配线架仍有 2 芯在用/预留跳纤，请先释放端子后再删除。",
    "details": {
      "frame_id": "odf-frame-01",
      "occupied_count": 2,
      "reserved_count": 0,
      "inbound_reference_count": 0
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `NOT_FOUND` | ODF 配线架不存在 |
| `409` | `ODF_DELETE_BLOCKED` | `force=false` 时仍存在在用/预留端口或外部 ODF 互联引用 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新 ODF 熔配盘配置（`PUT /api/odf/trays/{tray_id}`）

### 1. 接口描述
- **功能说明**：更新指定 ODF 熔配盘的标签、端口容量（扩/缩容）、光纤模式、适配器端面类型、状态与备注；容量变更时自动重算所属配线架的 `total_cores`。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对熔配盘所属配线架具备 `rack` 资源 `update` 权限。
- **限额与约束**：
  - `port_count` 范围 `1..96`；缩容时若被裁撤端口区间（`new_port_count+1..cur_port_count`）存在在用/预留跳纤或互联引用，返回 `409 ODF_TRAY_SHRINK_BLOCKED`。
  - 修改 `connector_type` 时禁止与盘内已有端口的抛光类型（UPC/APC）冲突，否则返回 `422 ENDFACE_POLISH_MISMATCH`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/odf/trays/{tray_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tray_id` | Path | 是 | `string` | 熔配盘 ID |
| `label` | Body | 否 | `string \| null` | 熔配盘显示名称，最大长度 `160` |
| `port_count` | Body | 否 | `integer \| null` | 盘内芯数容量，范围 `1..96` |
| `fiber_mode` | Body | 否 | `string \| null` | 光纤模式，可选 `OS2`、`OM4`、`OM3` |
| `connector_type` | Body | 否 | `string \| null` | 适配器类型（`LC/UPC`、`LC/APC`、`SC/UPC`、`SC/APC`、`MPO-12`、`MPO-24`、`FC/UPC`） |
| `status` | Body | 否 | `string \| null` | 状态（`active`、`planned`、`maintenance`、`retired`） |
| `remarks` | Body | 否 | `string \| null` | 备注，最大长度 `500` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 更新后的熔配盘对象（含 `id`、`frame_id`、`tray_no`、`tray_code`、`label`、`port_count`、`fiber_mode`、`connector_type`、`status`、`remarks`、`created_at`、`updated_at`） |
| `message` | `string` | `"ODF tray updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/odf/trays/tray-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "label": "核心交换机互联盘",
    "port_count": 48,
    "fiber_mode": "OS2"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/odf/trays/tray-01",
    json_body={"label": "核心交换机互联盘", "port_count": 48, "fiber_mode": "OS2"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "tray-01",
    "frame_id": "odf-frame-01",
    "tray_no": 1,
    "tray_code": "A01",
    "label": "核心交换机互联盘",
    "port_count": 48,
    "fiber_mode": "OS2",
    "connector_type": "LC/UPC",
    "status": "active",
    "remarks": ""
  },
  "message": "ODF tray updated"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "ODF_TRAY_SHRINK_BLOCKED",
    "message": "无法缩容：熔配盘 A01 在第 25~48 芯存在 4 芯在用/预留跳纤，请先释放端子。",
    "details": {
      "tray_id": "tray-01",
      "current_port_count": 48,
      "requested_port_count": 24
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | `fiber_mode`、`connector_type` 或 `status` 非法 |
| `404` | `NOT_FOUND` | 熔配盘不存在 |
| `409` | `ODF_TRAY_SHRINK_BLOCKED` | 缩容区间存在在用/预留跳纤或互联引用 |
| `422` | `INVALID_TRAY_CAPACITY` / `ENDFACE_POLISH_MISMATCH` | 容量超范围或 UPC/APC 端面抛光类型冲突 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 绑定/更新/释放 ODF 端口（`PUT /api/odf/frames/{frame_id}/ports/{tray_no}/{port_no}`）

### 1. 接口描述
- **功能说明**：原子化创建、更新或释放单个 ODF 端口跳纤记录；支持 `pair_next=true` 自动将相邻两芯（`port_no` 与 `port_no+1`）作为 TX/RX 双芯成对写入，并校验设备/对端 ODF 存在性、跨站点权限、防自环、UPC/APC 端面匹配、接口重复绑定及端口占用冲突。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对目标配线架具备 `rack` 资源 `update` 权限；所引用的 A/Z 端设备及对端 ODF 均须处于当前用户授权范围内。
- **限额与约束**：
  - `tray_no` 范围 `1..24`，`port_no` 范围 `1..96` 且不得超过该盘实际 `port_count`。
  - 当端口恢复为 `idle`、无故障且清空所有连接信息时，服务端删除稀疏行并返回空闲状态视图。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/odf/frames/{frame_id}/ports/{tray_no}/{port_no}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `frame_id` | Path | 是 | `string` | ODF 配线架 ID |
| `tray_no` | Path | 是 | `integer` | 盘号，范围 `1..24` |
| `port_no` | Path | 是 | `integer` | 端口号，范围 `1..96` |
| `status` | Body | 否 | `string` | 兼容状态字段，默认 `"occupied"`，可选 `idle`、`occupied`、`reserved`、`fault` |
| `allocation_state` | Body | 否 | `string \| null` | 显式分配态（优先于 `status`）：`idle`、`occupied`、`reserved` |
| `fault_flag` | Body | 否 | `boolean \| null` | 独立故障标志（与分配态解耦） |
| `fault_reason` | Body | 否 | `string \| null` | 故障原因，最大长度 `500` |
| `signal_status` | Body | 否 | `string \| null` | 光信号状态：`unmonitored`、`healthy`、`degraded`、`los` |
| `fiber_type` | Body | 否 | `string` | 光纤类型（留空继承熔配盘），最大长度 `24` |
| `connector_type` | Body | 否 | `string` | 适配器类型（留空继承熔配盘，须与盘内 UPC/APC 一致），最大长度 `24` |
| `a_device_id` | Body | 否 | `string` | A 端设备 ID，最大长度 `64` |
| `a_device_name` | Body | 否 | `string` | A 端设备名称，最大长度 `160` |
| `a_interface_name` | Body | 否 | `string` | A 端接口名称，最大长度 `120` |
| `a_rack_name` | Body | 否 | `string` | A 端机柜名，最大长度 `120` |
| `z_endpoint_type` | Body | 否 | `string` | Z 端类型，默认 `"device"`，可选 `device`、`odf`、`carrier`、`other` |
| `z_device_id` | Body | 否 | `string` | Z 端设备 ID（`z_endpoint_type="device"` 时生效），最大长度 `64` |
| `z_device_name` | Body | 否 | `string` | Z 端设备名称，最大长度 `160` |
| `z_interface_name` | Body | 否 | `string` | Z 端接口名称，最大长度 `120` |
| `z_odf_frame_id` | Body | 否 | `string` | Z 端对端 ODF 配线架 ID（`z_endpoint_type="odf"` 时生效），最大长度 `50` |
| `z_odf_port_code` | Body | 否 | `string` | Z 端对端 ODF 端口编码（如 `A01-01`），最大长度 `48` |
| `z_peer_label` | Body | 否 | `string` | Z 端运营商/其他对端描述，最大长度 `200` |
| `cable_tag` | Body | 否 | `string` | 线缆标签，最大长度 `120` |
| `circuit_id` | Body | 否 | `string` | 关联电路编号，最大长度 `120` |
| `attenuation_db` | Body | 否 | `number \| null` | 光衰耗（dB），须为非负有限数 |
| `remarks` | Body | 否 | `string` | 备注，最大长度 `1000` |
| `pair_next` | Body | 否 | `boolean` | 是否将 `port_no+1` 同步配对为双芯（TX/RX），默认 `false` |
| `allow_overwrite` | Body | 否 | `boolean` | 目标端口已占用/预留时是否允许覆盖，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 已保存的端口记录数组（单芯返回 1 项，`pair_next=true` 返回 2 项） |
| `message` | `string` | `"ODF port updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/odf/frames/odf-frame-01/ports/1/1" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "status": "occupied",
    "a_device_id": "dev-sw01",
    "a_device_name": "sh-core-sw01",
    "a_interface_name": "XGigabitEthernet0/0/1",
    "z_endpoint_type": "odf",
    "z_odf_frame_id": "odf-frame-02",
    "z_odf_port_code": "A01-01",
    "cable_tag": "CAB-001",
    "attenuation_db": 0.4,
    "pair_next": true,
    "allow_overwrite": false
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/odf/frames/odf-frame-01/ports/1/1",
    json_body={
        "status": "occupied",
        "a_device_id": "dev-sw01",
        "a_device_name": "sh-core-sw01",
        "a_interface_name": "XGigabitEthernet0/0/1",
        "z_endpoint_type": "odf",
        "z_odf_frame_id": "odf-frame-02",
        "z_odf_port_code": "A01-01",
        "cable_tag": "CAB-001",
        "attenuation_db": 0.4,
        "pair_next": True,
        "allow_overwrite": False,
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
      "id": "odf-port-001",
      "frame_id": "odf-frame-01",
      "tray_no": 1,
      "port_no": 1,
      "port_code": "A01-01",
      "status": "occupied",
      "allocation_state": "occupied",
      "fault_flag": false,
      "cable_tag": "CAB-001",
      "attenuation_db": 0.4
    },
    {
      "id": "odf-port-002",
      "frame_id": "odf-frame-01",
      "tray_no": 1,
      "port_no": 2,
      "port_code": "A01-02",
      "status": "occupied",
      "allocation_state": "occupied",
      "fault_flag": false,
      "cable_tag": "CAB-001",
      "attenuation_db": 0.4
    }
  ],
  "message": "ODF port updated"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "INTERFACE_ALREADY_BOUND",
    "message": "接口冲突：设备接口 dev-sw01:XGigabitEthernet0/0/1 已绑定至端口 A01-01。",
    "details": {
      "a_device_id": "dev-sw01",
      "a_interface_name": "XGigabitEthernet0/0/1",
      "conflicting_frame_id": "odf-frame-01",
      "conflicting_port_code": "A01-01"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | 状态枚举非法或 `port_no` 超出该盘实际容量 |
| `404` | `NOT_FOUND` | 配线架或熔配盘不存在 |
| `409` | `PORT_CONFLICT` / `PEER_PORT_CONFLICT` / `INTERFACE_ALREADY_BOUND` | 本端端口冲突、双芯配对冲突、对端 ODF 端口已被占用或设备接口已重复绑定 |
| `422` | `INVALID_ATTENUATION` / `PAIR_PORT_OUT_OF_RANGE` / `INVALID_CONNECTOR_TYPE` / `ENDFACE_POLISH_MISMATCH` / `A_DEVICE_NOT_FOUND` / `Z_DEVICE_NOT_FOUND` / `SELF_LOOP_NOT_ALLOWED` / `Z_ODF_FRAME_NOT_FOUND` / `Z_ODF_PORT_NOT_FOUND` | 衰耗值、配对越界、端面 UPC/APC 混接、自环或引用对端不存在/无权访问 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 标记或清除 ODF 端口故障（`PATCH /api/odf/frames/{frame_id}/ports/{tray_no}/{port_no}/fault`）

### 1. 接口描述
- **功能说明**：独立切换 ODF 端口的故障标志（`fault_flag`）与故障原因，不破坏端口原有的 `allocation_state` 和跳纤绑定信息；若空闲无数据端口清除故障，服务端自动清理稀疏行。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对目标配线架具备 `rack` 资源 `update` 权限。
- **限额与约束**：`tray_no` 范围 `1..24`，`port_no` 范围 `1..96`。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/odf/frames/{frame_id}/ports/{tray_no}/{port_no}/fault`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `frame_id` | Path | 是 | `string` | ODF 配线架 ID |
| `tray_no` | Path | 是 | `integer` | 盘号，范围 `1..24` |
| `port_no` | Path | 是 | `integer` | 端口号，范围 `1..96` |
| `fault_flag` | Body | 是 | `boolean` | `true` 标记故障，`false` 解除故障 |
| `fault_reason` | Body | 否 | `string` | 故障原因描述（清除故障时自动置空），默认 `""`，最大长度 `500` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 更新后的端口对象（`status` 在 `fault_flag=true` 时为 `"fault"`，清除后恢复为 `allocation_state`） |
| `message` | `string` | `"ODF port fault updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/odf/frames/odf-frame-01/ports/1/1/fault" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "fault_flag": true,
    "fault_reason": "法兰盘衰减过大"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.patch(
    "/api/odf/frames/odf-frame-01/ports/1/1/fault",
    json_body={"fault_flag": True, "fault_reason": "法兰盘衰减过大"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "odf-port-001",
    "frame_id": "odf-frame-01",
    "tray_no": 1,
    "port_no": 1,
    "port_code": "A01-01",
    "status": "fault",
    "allocation_state": "occupied",
    "fault_flag": true,
    "fault_reason": "法兰盘衰减过大"
  },
  "message": "ODF port fault updated"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "ODF frame not found: odf-missing"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | `port_no` 超出该盘实际容量 |
| `404` | `NOT_FOUND` | 配线架或熔配盘不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询设备静态端口列表（`GET /api/odf/static-ports`）

### 1. 接口描述
- **功能说明**：分页查询授权范围内已登记的设备端口（含 SNMP 发现与静态手工登记端口），支持按 `device_id`、`site_id` 和关键字筛选。
- **鉴权与权限**：需 `Viewer` 及以上角色，受 `rack` 资源 `view` 范围过滤；若指定 `device_id`，额外校验设备存在性及单设备 `view` 权限。
- **限额与约束**：`limit` 默认 `200`，范围 `1..500`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/odf/static-ports`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Query | 否 | `string` | 按设备 ID 过滤，默认 `""`，最大长度 `128` |
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤，默认 `""`，最大长度 `64` |
| `keyword` | Query | 否 | `string` | 按接口名、展示名、描述或设备主机名模糊搜索，默认 `""`，最大长度 `200` |
| `limit` | Query | 否 | `integer` | 分页条数，默认 `200`，范围 `1..500` |
| `offset` | Query | 否 | `integer` | 分页偏移量，默认 `0`，须 `>= 0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 端口对象数组，含 `id`、`device_id`、`interface_name`、`canonical_name`、`name_raw`、`name_display`、`description`、`interface_type`、`port_type`、`speed`、`speed_mbps`（`number \| null`）、`mac_address`、`mtu`（`integer \| null`）、`duplex`、`interface_role`、`admin_status`、`oper_status`、`source_type`、`source_ref`、`last_confirmed_at`、`confirmed_by`、`site_id` |
| `total` | `integer` | 匹配总条数 |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/odf/static-ports?device_id=dev-sw01&limit=50&offset=0" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/odf/static-ports",
    params={"device_id": "dev-sw01", "limit": "50", "offset": "0"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "sif-1a2b3c4d5e6f7a8b",
      "device_id": "dev-sw01",
      "interface_name": "xgigabitethernet0/0/1",
      "canonical_name": "xgigabitethernet0/0/1",
      "name_raw": "XGigabitEthernet0/0/1",
      "name_display": "XGigabitEthernet0/0/1",
      "description": "Uplink to Core",
      "interface_type": "optical",
      "port_type": "optical",
      "speed": 10000000000.0,
      "speed_mbps": 10000.0,
      "mac_address": "",
      "mtu": 1500,
      "duplex": "full",
      "interface_role": "uplink",
      "admin_status": "unknown",
      "oper_status": "unknown",
      "source_type": "static",
      "source_ref": "cmdb-sheet-2026",
      "last_confirmed_at": "2026-12-29T06:30:00+00:00",
      "confirmed_by": "ops_admin",
      "site_id": "site_dc1"
    }
  ],
  "total": 1,
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Device not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `NOT_FOUND` | 指定的 `device_id` 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 登记单个静态端口（`POST /api/odf/static-ports`）

### 1. 接口描述
- **功能说明**：以零设备 I/O 方式为指定设备幂等登记或更新一个静态端口（按归一化接口名匹配）；若已存在同名接口（含 SNMP 发现接口），保留原接口 ID、实时状态与 `source_type` 仅更新显式提供的静态元数据；若为新建端口，显式写入 `admin_status="unknown"`、`oper_status="unknown"` 与 `source_type="static"`。
- **鉴权与权限**：需 `Operator` 及以上角色，要求对目标设备具备 `rack` 资源 `update` 权限。
- **限额与约束**：接口名不允许包含控制字符，最大长度 `128`；`mtu` 范围 `1..65535`；`speed_mbps` 须为非负有限数。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/odf/static-ports`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 目标设备 ID，长度 `1..128` |
| `interface_name` | Body | 是 | `string` | 接口名称（自动归一化），长度 `1..128` |
| `description` | Body | 否 | `string` | 端口描述，默认 `""`，最大长度 `500` |
| `interface_type` | Body | 否 | `string` | 接口类型（优先级高于 `port_type`/`media_type`），默认 `""`，最大长度 `64` |
| `port_type` | Body | 否 | `string` | 端口类型别名，默认 `""`，最大长度 `64` |
| `media_type` | Body | 否 | `string` | 介质类型别名，默认 `""`，最大长度 `64` |
| `speed_mbps` | Body | 否 | `number \| null` | 速率（Mbps），非负有限数 |
| `mac_address` | Body | 否 | `string` | MAC 地址，默认 `""`，最大长度 `64` |
| `mtu` | Body | 否 | `integer \| null` | MTU 值，范围 `1..65535` |
| `duplex` | Body | 否 | `string` | 双工模式，默认 `""`，最大长度 `32` |
| `interface_role` | Body | 否 | `string` | 接口角色，默认 `""`，可选 `uplink`、`wan`、`transit`、`server`、`storage`、`management`、`access`、`loopback`、`other`、`unclassified` |
| `source_ref` | Body | 否 | `string` | 外部来源引用（如工单/台账号），默认 `""`，最大长度 `200` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 已保存的静态端口对象，额外包含 `action`（`"created"` 或 `"updated"`）与 `preserved_existing_id`（`boolean`） |
| `message` | `string` | `"Static port registered"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/odf/static-ports" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "device_id": "dev-sw01",
    "interface_name": "XGigabitEthernet0/0/1",
    "description": "Uplink to Core",
    "interface_type": "optical",
    "speed_mbps": 10000,
    "mtu": 1500,
    "interface_role": "uplink",
    "source_ref": "cmdb-sheet-2026"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/odf/static-ports",
    json_body={
        "device_id": "dev-sw01",
        "interface_name": "XGigabitEthernet0/0/1",
        "description": "Uplink to Core",
        "interface_type": "optical",
        "speed_mbps": 10000,
        "mtu": 1500,
        "interface_role": "uplink",
        "source_ref": "cmdb-sheet-2026",
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "sif-1a2b3c4d5e6f7a8b",
    "device_id": "dev-sw01",
    "interface_name": "xgigabitethernet0/0/1",
    "canonical_name": "xgigabitethernet0/0/1",
    "admin_status": "unknown",
    "oper_status": "unknown",
    "source_type": "static",
    "action": "created",
    "preserved_existing_id": false
  },
  "message": "Static port registered"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "DEVICE_NOT_FOUND",
    "message": "第 1 行: 设备不存在 (dev-missing)。",
    "details": {
      "row": 1,
      "device_id": "dev-missing",
      "error_code": "DEVICE_NOT_FOUND"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `SITE_SCOPE_DENIED` | 无权操作目标设备所属站点 |
| `404` | `DEVICE_NOT_FOUND` | 目标设备不存在 |
| `422` | `INVALID_INTERFACE_NAME` / `INVALID_STATIC_PORT` / `INVALID_INTERFACE_ROLE` | 接口名、速率、MTU 或角色校验失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 批量导入静态端口（`POST /api/odf/static-ports/import`）

### 1. 接口描述
- **功能说明**：事务性原子批量导入静态端口（零设备 I/O，任一行校验失败整批回滚），支持 4 种请求格式：JSON 数组、JSON 对象（`{ports: [...]}` / `{items: [...]}` / `{csv_content: "..."}`）、纯 CSV 文本（`text/csv` / `application/csv` / `text/plain`）及 `multipart/form-data`（`file` 字段上传 UTF-8 CSV）。
- **鉴权与权限**：需 `Operator` 及以上角色，对批次涉及的全部设备逐一校验 `rack` 资源 `update` 权限。
- **限额与约束**：单次最多导入 `5000` 条记录；批次内若出现重复 `(device_id, canonical_interface_name)` 返回 `409 DUPLICATE_STATIC_PORT`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/odf/static-ports/import`
- **请求头**：`Content-Type` 支持 `application/json`、`text/csv`、`application/csv`、`text/plain` 或 `multipart/form-data`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `items` / `ports` | Body | 否 | `object[]` | JSON 对象模式下的端口数组，每项字段同 `POST /api/odf/static-ports`（接口名亦兼容 `name` / `port_name` 别名）；亦可直接以顶层 JSON 数组提交 |
| `csv_content` | Body | 否 | `string` | JSON 对象模式下的内联 UTF-8 CSV 文本（表头为各字段名） |
| `file` | Body | 否 | `string` | `multipart/form-data` 模式下上传的 UTF-8 CSV 文件字段 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.items` | `object[]` | 逐条落库结果列表（每项含 `action` 与 `preserved_existing_id`） |
| `data.total` | `integer` | 成功处理总条数 |
| `data.created_count` | `integer` | 新建端口条数 |
| `data.updated_count` | `integer` | 匹配并更新已有端口条数 |
| `message` | `string` | `"Static ports imported"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/odf/static-ports/import" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "ports": [
      {
        "device_id": "dev-sw01",
        "interface_name": "XGigabitEthernet0/0/1",
        "interface_type": "optical",
        "speed_mbps": 10000,
        "interface_role": "uplink"
      },
      {
        "device_id": "dev-sw01",
        "interface_name": "XGigabitEthernet0/0/2",
        "interface_type": "optical",
        "speed_mbps": 10000,
        "interface_role": "uplink"
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/odf/static-ports/import",
    json_body={
        "ports": [
            {
                "device_id": "dev-sw01",
                "interface_name": "XGigabitEthernet0/0/1",
                "interface_type": "optical",
                "speed_mbps": 10000,
                "interface_role": "uplink",
            },
            {
                "device_id": "dev-sw01",
                "interface_name": "XGigabitEthernet0/0/2",
                "interface_type": "optical",
                "speed_mbps": 10000,
                "interface_role": "uplink",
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
    "items": [
      {
        "id": "sif-1a2b3c4d5e6f7a8b",
        "device_id": "dev-sw01",
        "interface_name": "xgigabitethernet0/0/1",
        "action": "updated",
        "preserved_existing_id": true
      },
      {
        "id": "sif-9f8e7d6c5b4a3210",
        "device_id": "dev-sw01",
        "interface_name": "xgigabitethernet0/0/2",
        "action": "created",
        "preserved_existing_id": false
      }
    ],
    "total": 2,
    "created_count": 1,
    "updated_count": 1
  },
  "message": "Static ports imported"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "DUPLICATE_STATIC_PORT",
    "message": "第 2 行与第 1 行存在重复端口：dev-sw01 / xgigabitethernet0/0/1。",
    "details": {
      "row": 2,
      "duplicate_of_row": 1,
      "device_id": "dev-sw01",
      "interface_name": "xgigabitethernet0/0/1",
      "error_code": "DUPLICATE_STATIC_PORT"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `SITE_SCOPE_DENIED` | 批次中存在无权操作的设备站点 |
| `404` | `DEVICE_NOT_FOUND` | 批次中存在不存在的 `device_id` |
| `409` | `DUPLICATE_STATIC_PORT` | 批次内存在重复的 `(device_id, canonical_name)` |
| `422` | `EMPTY_IMPORT_BATCH` / `IMPORT_BATCH_TOO_LARGE` / `INVALID_CSV` / `INVALID_ENCODING` / `MISSING_CSV_FILE` / `INVALID_JSON` / `INVALID_IMPORT_PAYLOAD` / `INVALID_INTERFACE_NAME` / `INVALID_STATIC_PORT` / `INVALID_INTERFACE_ROLE` | 载荷格式、编码、数量超 5000 或字段校验失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。
