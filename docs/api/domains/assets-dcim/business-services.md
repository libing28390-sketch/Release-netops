# 业务服务与工单流转接口

本文件覆盖 Nexora 业务运营（客户管理、专线销售归属、路径质量证据源、工作流模板、资源核查 RC、业务开通 ACT、工作台与销售安全视图“我的专线”）的全部接口（共 34 个接口，对应源码 `backend/api/business_services.py`，统一挂载于 `/api` 前缀下）。

公共 JWT 鉴权、RBAC 角色与权限矩阵见 [authentication.md](../../authentication.md)；公共 HTTP 错误码见 [error-codes.md](../../error-codes.md)。

> **通用契约说明**：
> - **业务账号路由放行**：应用启动时通过 `register_business_routes(business_services_router)` 注册本模块路由，允许业务画像账号（如 `role_profile="Sales"`）在各自权限范围内访问，其余运维路由对业务画像账号默认拒绝。
> - **功能总开关约束**：标记需启用 `business_ops` 开关的接口，在开关未开启时（或非管理员调用时）返回 `403 BUSINESS_OPS_DISABLED`。
> - **直出 JSON 风格与严格校验**：本组接口直接返回业务 JSON 对象（不包裹 `{"success": true, "data": ...}`）；所有 Pydantic 请求体均配置 `extra="forbid"`，严禁传入未声明字段。
> - **销售视图防越权与脱敏**：`/api/business/my-services*` 接口仅返回当前活跃销售账号名下已分配的专线业务字段，刻意隐藏管理 IP、设备/接口 ID、VRF 与拓扑结构；对不存在或非本人名下的 `service_id` 统一返回 `404 Service not found`，防止枚举探测。

---

## 查询业务运营功能开关状态（`GET /api/business/settings`）

### 1. 接口描述
- **功能说明**：查询 `business_ops` 业务运营总开关当前是否启用。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/settings`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `enabled` | `boolean` | 业务运营功能开关状态（未配置时默认 `false`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/settings" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/settings")
print(result)
```
- **成功响应示例**：
```json
{
  "enabled": true
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新业务运营功能开关状态（`PUT /api/business/settings`）

### 1. 接口描述
- **功能说明**：开启或关闭 `business_ops` 业务运营总开关，并记录 `BUSINESS_OPS_TOGGLE` 审计日志。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：请求体严格校验（`extra="forbid"`）。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/business/settings`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `enabled` | Body | 是 | `boolean` | 是否启用业务运营功能 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `enabled` | `boolean` | 更新后的开关状态 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/business/settings" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "enabled": true }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put("/api/business/settings", json_body={"enabled": True})
print(result)
```
- **成功响应示例**：
```json
{
  "enabled": true
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "type": "missing",
      "loc": ["body", "enabled"],
      "msg": "Field required"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建业务客户（`POST /api/business/customers`）

### 1. 接口描述
- **功能说明**：在当前租户下新建业务客户档案，默认状态为 `active`，并写入 `CUSTOMER_CREATE` 审计事件。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：同租户内 `customer_code` 必须唯一，重复返回 `409 CUSTOMER_CODE_EXISTS`；请求体 `extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/business/customers`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `customer_code` | Body | 是 | `string` | 客户编码，长度 `1..64`，租户内唯一 |
| `name` | Body | 是 | `string` | 客户名称，长度 `1..200` |
| `contact_name` | Body | 否 | `string` | 联系人姓名，最大长度 `100`，默认 `""` |
| `contact_phone` | Body | 否 | `string` | 联系电话，最大长度 `32`，默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 客户 ID（格式 `cust-<16位十六进制>`） |
| `customer_code` | `string` | 客户编码 |
| `name` | `string` | 客户名称 |
| `status` | `string` | 客户状态，新建固定为 `"active"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/business/customers" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "customer_code": "CUST-FIN-001",
    "name": "示例金融科技有限公司",
    "contact_name": "李经理",
    "contact_phone": "13800138001"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/business/customers",
    json_body={
        "customer_code": "CUST-FIN-001",
        "name": "示例金融科技有限公司",
        "contact_name": "李经理",
        "contact_phone": "13800138001",
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "id": "cust-8f1a2b3c4d5e6f70",
  "customer_code": "CUST-FIN-001",
  "name": "示例金融科技有限公司",
  "status": "active"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "CUSTOMER_CODE_EXISTS",
    "message": "Customer code already exists"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `409` | `CUSTOMER_CODE_EXISTS` | 同租户下客户编码已存在 |
| `422` | `CUSTOMER_FIELDS_REQUIRED` | `customer_code` 或 `name` 去除空白后为空 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新业务客户（`PUT /api/business/customers/{customer_id}`）

### 1. 接口描述
- **功能说明**：更新指定业务客户的名称、联系人信息与启停状态，并记录 `CUSTOMER_UPDATE` 审计日志。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：不支持修改 `customer_code`；请求体 `extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/business/customers/{customer_id}`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `customer_id` | Path | 是 | `string` | 客户 ID |
| `name` | Body | 是 | `string` | 客户名称，长度 `1..200` |
| `contact_name` | Body | 否 | `string` | 联系人姓名，最大长度 `100`，默认 `""` |
| `contact_phone` | Body | 否 | `string` | 联系电话，最大长度 `32`，默认 `""` |
| `status` | Body | 否 | `string` | 客户状态：`active` 或 `inactive`，默认 `"active"` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 客户 ID |
| `customer_code` | `string` | 客户编码 |
| `name` | `string` | 客户名称 |
| `status` | `string` | 客户状态（`active` / `inactive`） |
| `contact_name` | `string` | 联系人姓名 |
| `contact_phone` | `string` | 联系电话 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/business/customers/cust-8f1a2b3c4d5e6f70" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "示例金融科技有限公司",
    "contact_name": "王总监",
    "contact_phone": "13900139001",
    "status": "active"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/business/customers/cust-8f1a2b3c4d5e6f70",
    json_body={
        "name": "示例金融科技有限公司",
        "contact_name": "王总监",
        "contact_phone": "13900139001",
        "status": "active",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "cust-8f1a2b3c4d5e6f70",
  "customer_code": "CUST-FIN-001",
  "name": "示例金融科技有限公司",
  "status": "active",
  "contact_name": "王总监",
  "contact_phone": "13900139001"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Customer not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `CUSTOMER_NOT_FOUND`（`detail`: `"Customer not found"`） | 客户不存在或不属于当前租户 |
| `422` | `VALIDATION_ERROR` | `status` 非 `active`/`inactive` 或字段越界 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询可分配销售账号选项（`GET /api/business/sales-options`）

### 1. 接口描述
- **功能说明**：列出当前租户下所有状态为 `active`、角色为 `Viewer` 且业务画像为 `Sales` 的用户列表，供管理员分配专线销售归属时下拉选择。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：按显示名称升序排列，无分页参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/sales-options`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 活跃销售账号选项列表 |
| `items[].id` | `string` | 用户 ID |
| `items[].display_name` | `string` | 显示名称（缺省回退为 `username`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/sales-options" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/sales-options")
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "usr-sales-01",
      "display_name": "陈销售"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询专线服务及销售归属列表（`GET /api/business/services`）

### 1. 接口描述
- **功能说明**：管理员分页查看当前租户下全部 WAN 业务专线及其当前有效销售归属人、客户信息与销售账号状态。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：`page >= 1`（默认 `1`），`page_size` 范围 `1..100`（默认 `20`），`search` 最长 `100` 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/services`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `search` | Query | 否 | `string` | 模糊匹配专线名称、编码、客户名、销售用户名或显示名，最大长度 `100`，默认 `""` |
| `owner` | Query | 否 | `string` | 归属筛选：空串（全部）、`assigned`（已分配）或 `unassigned`（未分配），默认 `""` |
| `page` | Query | 否 | `integer` | 页码，范围 `>= 1`，默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 专线与销售归属列表 |
| `items[].id` | `string` | 业务服务 ID |
| `items[].service_code` | `string` | 专线编码 |
| `items[].name` | `string` | 专线名称 |
| `items[].service_type` | `string` | 服务类型（如 `l3vpn`、`l2vpn`、`sdwan_overlay`、`cloud_private`、`other`） |
| `items[].status` | `string` | 专线状态（如 `active`、`inactive`、`retired`） |
| `items[].customer_id` | `string \| null` | 客户 ID |
| `items[].customer_name` | `string \| null` | 客户名称 |
| `items[].assignment_id` | `string \| null` | 当前有效销售归属记录 ID（用于修改归属时的乐观锁 `expected_assignment_id`） |
| `items[].sales_user_id` | `string \| null` | 当前销售负责人用户 ID |
| `items[].sales_name` | `string \| null` | 当前销售负责人名称 |
| `items[].sales_status` | `string \| null` | 销售账号状态 |
| `items[].assigned_at` | `string \| null` | 分配时间 |
| `total` | `integer` | 匹配总条数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/services?owner=assigned&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/business/services",
    params={"owner": "assigned", "page": "1", "page_size": "20"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "svc-01a2b3c4d5e6f708",
      "service_code": "ACT-20261229-000001",
      "name": "示例金融科技 上海-北京 开通实施",
      "service_type": "l3vpn",
      "status": "active",
      "customer_id": "cust-8f1a2b3c4d5e6f70",
      "customer_name": "示例金融科技有限公司",
      "assignment_id": "wsa-1122334455667788",
      "sales_user_id": "usr-sales-01",
      "sales_name": "陈销售",
      "sales_status": "active",
      "assigned_at": "2026-12-29T06:00:00+00:00"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "type": "string_pattern_mismatch",
      "loc": ["query", "owner"],
      "msg": "String should match pattern '^(|assigned|unassigned)$'"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分配、转移或清空专线销售归属（`PUT /api/business/services/{service_id}/sales-assignment`）

### 1. 接口描述
- **功能说明**：在单事务内完成专线的销售负责人分配、改派或清空（传 `sales_user_id: null`）；强制通过 `expected_assignment_id` 做并发乐观锁校验，并记录 `SALES_ASSIGNMENT_CHANGE` 审计日志。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：已退役（`retired`）专线不允许分配新销售；新负责人必须为同租户活跃的 `Viewer` + `Sales` 账号；`reason` 必填且非空白。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/business/services/{service_id}/sales-assignment`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `service_id` | Path | 是 | `string` | 业务服务 ID |
| `sales_user_id` | Body | 否 | `string \| null` | 新销售负责人用户 ID，最大长度 `64`；传 `null` 表示清空当前归属 |
| `expected_assignment_id` | Body | 否 | `string \| null` | 预期当前有效归属记录 ID（首次分配传 `null`），最大长度 `64` |
| `reason` | Body | 是 | `string` | 变更原因，长度 `1..500` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `service_id` | `string` | 业务服务 ID |
| `assignment_id` | `string \| null` | 新生成的归属记录 ID（清空时为 `null`） |
| `sales_user_id` | `string \| null` | 当前销售负责人用户 ID（清空时为 `null`） |
| `assigned_at` | `string \| null` | 分配时间 ISO-8601 UTC（清空时为 `null`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/business/services/svc-01a2b3c4d5e6f708/sales-assignment" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "sales_user_id": "usr-sales-02",
    "expected_assignment_id": "wsa-1122334455667788",
    "reason": "区域客户经理交接"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/business/services/svc-01a2b3c4d5e6f708/sales-assignment",
    json_body={
        "sales_user_id": "usr-sales-02",
        "expected_assignment_id": "wsa-1122334455667788",
        "reason": "区域客户经理交接",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "service_id": "svc-01a2b3c4d5e6f708",
  "assignment_id": "wsa-9988776655443322",
  "sales_user_id": "usr-sales-02",
  "assigned_at": "2026-12-29T06:15:00+00:00"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "ASSIGNMENT_VERSION_CONFLICT",
    "message": "The service owner changed; reload and try again",
    "current_assignment_id": "wsa-1122334455667788"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `SERVICE_NOT_FOUND`（`detail`: `"Service not found"`） | 专线服务不存在 |
| `409` | `ASSIGNMENT_VERSION_CONFLICT` | `expected_assignment_id` 与当前有效归属不匹配（`detail` 返回 `current_assignment_id`） |
| `409` | `SERVICE_RETIRED` | 已退役专线不可再分配销售负责人 |
| `409` | `ALREADY_OWNER` | 目标用户已是该专线当前负责人 |
| `422` | `REASON_REQUIRED` | 变更原因空白 |
| `422` | `INVALID_SALES_USER` | 目标用户非同租户活跃销售账号 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询专线销售归属历史（`GET /api/business/services/{service_id}/sales-assignment-history`）

### 1. 接口描述
- **功能说明**：按时间倒序查询指定专线的全部历史销售归属与撤销记录。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：无分页参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/services/{service_id}/sales-assignment-history`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `service_id` | Path | 是 | `string` | 业务服务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 销售归属历史列表 |
| `items[].id` | `string` | 归属记录 ID |
| `items[].sales_user_id` | `string` | 销售用户 ID |
| `items[].sales_name` | `string \| null` | 销售名称 |
| `items[].assigned_by` | `string \| null` | 分配操作人 |
| `items[].assigned_at` | `string \| null` | 分配时间 |
| `items[].revoked_at` | `string \| null` | 撤销时间（当前有效记录为 `null`） |
| `items[].revoked_by` | `string \| null` | 撤销操作人 |
| `items[].reason` | `string \| null` | 分配原因 |
| `items[].revoke_reason` | `string \| null` | 撤销原因 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/services/svc-01a2b3c4d5e6f708/sales-assignment-history" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/services/svc-01a2b3c4d5e6f708/sales-assignment-history")
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "wsa-9988776655443322",
      "sales_user_id": "usr-sales-02",
      "sales_name": "赵销售",
      "assigned_by": "admin",
      "assigned_at": "2026-12-29T06:15:00+00:00",
      "revoked_at": null,
      "revoked_by": null,
      "reason": "区域客户经理交接",
      "revoke_reason": null
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Service not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `SERVICE_NOT_FOUND`（`detail`: `"Service not found"`） | 专线服务不存在或不属于当前租户 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询专线路径质量证据源列表（`GET /api/business/services/{service_id}/evidence-sources`）

### 1. 接口描述
- **功能说明**：列出已为指定专线登记的路径质量投影证据源（`line_probe` 或 `nqa`）及其水印、审批信息与是否匹配当前配置版本。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：仅返回与当前租户及服务关联的证据源记录，按审批时间倒序排列。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/services/{service_id}/evidence-sources`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `service_id` | Path | 是 | `string` | 业务服务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 证据源列表 |
| `items[].id` | `string` | 证据源 ID |
| `items[].source_kind` | `string` | 来源类型：`line_probe` 或 `nqa` |
| `items[].source_ref` | `string` | 源引用 ID（`line_probe` 的 `context_id` 或 `nqa` 的 `binding_id`） |
| `items[].path_scope` | `string` | 探测路径范围：`ce_pe`、`ce_ce`、`end_to_end` |
| `items[].direction` | `string` | 方向：`round_trip`、`a_to_z`、`z_to_a` |
| `items[].freshness_window_sec` | `integer` | 样本新鲜度窗口（秒） |
| `items[].enabled` | `boolean` | 是否启用 |
| `items[].approved_by` | `string \| null` | 审批/登记人用户名 |
| `items[].approved_at` | `string \| null` | 审批时间 |
| `items[].watermark` | `string \| null` | 已投影最新样本时间水印 |
| `items[].current` | `boolean` | 证据源绑定版本是否与专线当前 `configuration_version` 一致 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/services/svc-01a2b3c4d5e6f708/evidence-sources" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/services/svc-01a2b3c4d5e6f708/evidence-sources")
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "wes-1234567890abcdef",
      "source_kind": "line_probe",
      "source_ref": "ctx-probe-01",
      "path_scope": "end_to_end",
      "direction": "round_trip",
      "freshness_window_sec": 300,
      "enabled": true,
      "approved_by": "admin",
      "approved_at": "2026-12-29T06:00:00+00:00",
      "watermark": "2026-12-29T06:10:00+00:00",
      "current": true
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 注册或更新专线路径质量证据源（`POST /api/business/services/{service_id}/evidence-sources`）

### 1. 接口描述
- **功能说明**：将既有 `line_probe` 或 `nqa` 探测源绑定到指定专线（同 `(tenant_id, service_id, source_kind, source_ref)` 存在时执行 Upsert 并重置水印、重新对齐当前 `configuration_version`），用于向销售视图投影业务路径质量。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：探测源必须已有样本/绑定记录，且其所属链路必须已归属该专线的成员链路表（`wan_service_circuit_members`），防止无关或共享链路样本误归因；`freshness_window_sec` 范围 `30..86400`（默认 `300`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/business/services/{service_id}/evidence-sources`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `service_id` | Path | 是 | `string` | 业务服务 ID |
| `source_kind` | Body | 是 | `string` | 来源类型：`line_probe` 或 `nqa` |
| `source_ref` | Body | 是 | `string` | 源引用 ID，长度 `1..64` |
| `path_scope` | Body | 是 | `string` | 路径范围：`ce_pe`、`ce_ce` 或 `end_to_end` |
| `direction` | Body | 否 | `string` | 方向：`round_trip`、`a_to_z` 或 `z_to_a`，默认 `"round_trip"` |
| `freshness_window_sec` | Body | 否 | `integer` | 新鲜度窗口（秒），范围 `30..86400`，默认 `300` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：返回落库后的完整 `wan_service_evidence_sources` 记录对象：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 证据源 ID |
| `tenant_id` | `string` | 租户 ID |
| `service_id` | `string` | 业务服务 ID |
| `source_kind` | `string` | 来源类型 |
| `source_ref` | `string` | 源引用 ID |
| `link_id` | `string` | 关联的底层链路 ID |
| `path_scope` | `string` | 路径范围 |
| `direction` | `string` | 方向 |
| `configuration_version` | `integer` | 绑定的专线配置版本号 |
| `freshness_window_sec` | `integer` | 新鲜度窗口（秒） |
| `enabled` | `boolean` | 是否启用 |
| `approved_by` | `string` | 审批/登记人用户名 |
| `approved_at` | `string \| null` | 审批时间 |
| `watermark` | `string \| null` | 水印（重新登记时重置为 `null`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/business/services/svc-01a2b3c4d5e6f708/evidence-sources" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "source_kind": "line_probe",
    "source_ref": "ctx-probe-01",
    "path_scope": "end_to_end",
    "direction": "round_trip",
    "freshness_window_sec": 300
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/business/services/svc-01a2b3c4d5e6f708/evidence-sources",
    json_body={
        "source_kind": "line_probe",
        "source_ref": "ctx-probe-01",
        "path_scope": "end_to_end",
        "direction": "round_trip",
        "freshness_window_sec": 300,
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "id": "wes-1234567890abcdef",
  "tenant_id": "tenant-default",
  "service_id": "svc-01a2b3c4d5e6f708",
  "source_kind": "line_probe",
  "source_ref": "ctx-probe-01",
  "link_id": "lnk-001",
  "path_scope": "end_to_end",
  "direction": "round_trip",
  "configuration_version": 1,
  "freshness_window_sec": 300,
  "enabled": true,
  "approved_by": "admin",
  "approved_at": "2026-12-29T06:20:00+00:00",
  "watermark": null
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "LINK_NOT_SERVICE_MEMBER",
    "message": "The source's link is not a member of this service"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `SERVICE_NOT_FOUND`（`detail`: `"Service not found"`） | 专线服务不存在 |
| `422` | `INVALID_SOURCE_KIND` | `source_kind` 不合法 |
| `422` | `INVALID_PATH_SCOPE` | `path_scope` 不合法 |
| `422` | `SOURCE_NOT_FOUND` | 指定的探测源无样本或绑定记录 |
| `422` | `LINK_NOT_SERVICE_MEMBER` | 探测源关联的链路不是该专线的成员链路 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询业务工作流模板列表（`GET /api/business/workflow-templates`）

### 1. 接口描述
- **功能说明**：获取当前租户所有启用中的业务工作流模板及其最新版本步骤定义、处理组与组成员数。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：无分页参数，按 `business_kind` 倒序、`template_key` 升序返回。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/workflow-templates`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 工作流模板列表 |
| `items[].id` | `string` | 模板 ID |
| `items[].template_key` | `string` | 模板编码 |
| `items[].name` | `string` | 模板名称 |
| `items[].business_kind` | `string` | 业务类型：`resource_check` 或 `activation` |
| `items[].current_version` | `integer` | 当前生效版本号 |
| `items[].version_id` | `string \| null` | 当前版本 ID |
| `items[].published_by` | `string \| null` | 发布人用户名 |
| `items[].published_at` | `string \| null` | 发布时间 |
| `items[].steps` | `object[]` | 步骤列表，每项含 `step_key`、`ordinal`、`action_kind`、`group_id`、`group_name`、`required_fields`（`string[]`）、`allowed_return_step`（`string \| null`）、`due_minutes`（`integer \| null`）、`member_count`（`integer`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/workflow-templates" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/workflow-templates")
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "wft-0123456789ab",
      "template_key": "resource_check",
      "name": "标准资源核查流程",
      "business_kind": "resource_check",
      "current_version": 1,
      "version_id": "wfv-0123456789ab",
      "published_by": "admin",
      "published_at": "2026-12-20T04:00:00+00:00",
      "steps": [
        {
          "step_key": "network_check",
          "ordinal": 1,
          "action_kind": "check",
          "group_id": "grp-net",
          "group_name": "网络规划组",
          "required_fields": ["feasible"],
          "allowed_return_step": null,
          "due_minutes": 1440,
          "member_count": 3
        }
      ]
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询业务分派组列表（`GET /api/business/assignment-groups`）

### 1. 接口描述
- **功能说明**：获取当前租户下的工单分派组列表及各组活跃成员人数，用于编排工作流模板时选择处理组。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：无分页参数，按组名称升序排列。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/assignment-groups`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 分派组列表 |
| `items[].id` | `string` | 分派组 ID |
| `items[].name` | `string` | 分派组名称 |
| `items[].description` | `string \| null` | 描述 |
| `items[].member_count` | `integer` | 组内活跃用户数量 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/assignment-groups" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/assignment-groups")
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "grp-net",
      "name": "网络规划组",
      "description": "负责资源核查与网络配置实施",
      "member_count": 3
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 发布业务工作流模板新版本（`POST /api/business/workflow-templates`）

### 1. 接口描述
- **功能说明**：创建工作流模板或为已有 `template_key` 发布不可变的新版本（版本号自增）；存量在途工单继续沿用创建时绑定的版本不受影响。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：
  - `steps` 数量 `1..20`，`step_key` 须唯一，且 `ordinal` 须连续覆盖 `1..N`；
  - `allowed_return_step` 只能指向序号更靠前的步骤；
  - 每个步骤绑定的 `group_id` 必须属于当前租户且包含至少 1 名活跃成员；
  - 请求体严格校验（`extra="forbid"`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/business/workflow-templates`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_key` | Body | 是 | `string` | 模板编码，长度 `1..64`，正则 `^[a-z][a-z0-9_]*$` |
| `name` | Body | 是 | `string` | 模板名称，长度 `1..100` |
| `business_kind` | Body | 是 | `string` | 业务类型：`resource_check` 或 `activation` |
| `steps` | Body | 是 | `object[]` | 流程步骤数组，长度 `1..20` |
| `steps[].step_key` | Body | 是 | `string` | 步骤标识，长度 `1..64`，正则 `^[a-z][a-z0-9_]*$` |
| `steps[].ordinal` | Body | 是 | `integer` | 步骤顺序号，范围 `1..50`，须连续覆盖 `1..N` |
| `steps[].action_kind` | Body | 是 | `string` | 动作类型：`check`、`approve`、`execute`、`accept`、`archive`、`publish` |
| `steps[].group_id` | Body | 是 | `string` | 处理组 ID，长度 `1..64` |
| `steps[].required_fields` | Body | 否 | `string[]` | 通过该步骤时 `result` 必填字段名列表，最多 `30` 项，默认 `[]` |
| `steps[].allowed_return_step` | Body | 否 | `string \| null` | 退回目标步骤 `step_key`（须为更早步骤，传 `null` 表示退回发起人），最大长度 `64` |
| `steps[].due_minutes` | Body | 否 | `integer \| null` | 时限（分钟），范围 `1..525600` |
| `form_schema` | Body | 否 | `object \| null` | 可选表单 Schema 定义，默认 `null` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `template_id` | `string` | 模板 ID |
| `version_id` | `string` | 本次发布生成的版本 ID |
| `version` | `integer` | 发布后的版本号 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/business/workflow-templates" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "template_key": "resource_check",
    "name": "标准资源核查流程",
    "business_kind": "resource_check",
    "steps": [
      {
        "step_key": "network_check",
        "ordinal": 1,
        "action_kind": "check",
        "group_id": "grp-net",
        "required_fields": ["feasible"],
        "due_minutes": 1440
      },
      {
        "step_key": "leader_approve",
        "ordinal": 2,
        "action_kind": "approve",
        "group_id": "grp-lead",
        "allowed_return_step": "network_check"
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/business/workflow-templates",
    json_body={
        "template_key": "resource_check",
        "name": "标准资源核查流程",
        "business_kind": "resource_check",
        "steps": [
            {
                "step_key": "network_check",
                "ordinal": 1,
                "action_kind": "check",
                "group_id": "grp-net",
                "required_fields": ["feasible"],
                "due_minutes": 1440,
            },
            {
                "step_key": "leader_approve",
                "ordinal": 2,
                "action_kind": "approve",
                "group_id": "grp-lead",
                "allowed_return_step": "network_check",
            },
        ],
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "template_id": "wft-0123456789ab",
  "version_id": "wfv-fedcba987654",
  "version": 2
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "TEMPLATE_GROUP",
    "message": "step network_check needs a same-tenant group with active members"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `422` | `TEMPLATE_EMPTY` | 步骤列表为空 |
| `422` | `TEMPLATE_STEP_KEYS` | 步骤 `step_key` 存在重复或空值 |
| `422` | `TEMPLATE_ORDER` | `ordinal` 未连续覆盖 `1..N` |
| `422` | `TEMPLATE_ACTION_KIND` | 不支持的 `action_kind` |
| `422` | `TEMPLATE_RETURN_PATH` | `allowed_return_step` 未指向更早步骤 |
| `422` | `TEMPLATE_GROUP` | 步骤绑定的分派组不存在、跨租户或无活跃成员 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分页查询业务工单列表（`GET /api/business/requests`）

### 1. 接口描述
- **功能说明**：按可见性规则分页查询资源核查（`resource_check`）与业务开通（`activation`）工单列表，支持按视图范围（全部/我发起的/待我处理）、状态与关键词检索。
- **鉴权与权限**：需登录并具备 `business_request:view` 权限；管理员可见租户全部业务工单，非管理员仅可见本人发起或本人所属分派组参与步骤的工单。
- **限额与约束**：`page >= 1`（默认 `1`），`page_size` 范围 `1..100`（默认 `20`），按 `updated_at` 倒序排列。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/requests`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `kind` | Query | 否 | `string` | 工单类型过滤：空串（全部）、`resource_check`、`activation`，默认 `""` |
| `scope` | Query | 否 | `string` | 视角过滤：`all`（全部可见）、`mine`（我发起的）、`todo`（待我所属组处理且非我发起），默认 `"all"` |
| `state` | Query | 否 | `string` | 状态过滤：`open`（未关闭）、`closed`（已关闭）、具体 `workflow_state` 或空串，最大长度 `64`，正则 `^[a-z_]*$`，默认 `""` |
| `search` | Query | 否 | `string` | 模糊匹配工单号、标题或客户名称，最大长度 `100`，默认 `""` |
| `page` | Query | 否 | `integer` | 页码，范围 `>= 1`，默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 工单摘要列表 |
| `items[].id` | `string` | 工单 ID |
| `items[].request_number` | `string` | 业务编号（如 `RC-20261229-000001`、`ACT-20261229-000001`） |
| `items[].title` | `string` | 标题 |
| `items[].business_kind` | `string` | `resource_check` 或 `activation` |
| `items[].workflow_state` | `string` | 当前工作流状态 |
| `items[].status` | `string` | 兼容投影状态 |
| `items[].row_version` | `integer` | 乐观锁版本号 |
| `items[].requester_username` | `string` | 发起人用户名 |
| `items[].customer_name` | `string` | 客户名称 |
| `items[].business_type` | `string \| null` | 业务类型 |
| `items[].bandwidth_down_bps` | `integer \| null` | 下行带宽（bps） |
| `items[].expected_activation_date` | `string \| null` | 期望开通日期 |
| `items[].current_step` | `string \| null` | 当前活跃步骤 `step_key` |
| `items[].current_step_state` | `string \| null` | 当前步骤状态（`ready` / `in_progress`） |
| `items[].current_step_since` | `string \| null` | 当前步骤激活时间 |
| `items[].current_group_name` | `string \| null` | 当前处理组名 |
| `items[].assignee_name` | `string \| null` | 当前认领人名称 |
| `items[].decision` | `string \| null` | 核查结论（`approved` / `conditional`） |
| `items[].validity` | `string \| null` | 核查结果有效性 |
| `items[].valid_until` | `string \| null` | 核查有效期截止时间 |
| `items[].check_state` | `string \| null` | 核查可用状态（`usable`/`conditions_pending`/`expired`/`consumed`/`not_approved`/`superseded`，仅核查单非空） |
| `items[].source_check_id` | `string \| null` | 来源核查单 ID（仅开通单） |
| `items[].source_check_number` | `string \| null` | 来源核查单编号（仅开通单） |
| `items[].created_at` | `string \| null` | 创建时间 |
| `items[].updated_at` | `string \| null` | 更新时间 |
| `total` | `integer` | 匹配总条数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/requests?kind=resource_check&scope=todo&state=open&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/business/requests",
    params={
        "kind": "resource_check",
        "scope": "todo",
        "state": "open",
        "page": "1",
        "page_size": "20",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "550e8400-e29b-41d4-a716-446655440000",
      "request_number": "RC-20261229-000001",
      "title": "示例金融科技有限公司 上海总部-北京分部 资源核查",
      "business_kind": "resource_check",
      "workflow_state": "network_check",
      "status": "in_progress",
      "row_version": 1,
      "requester_username": "sales01",
      "customer_name": "示例金融科技有限公司",
      "business_type": "mpls_l3vpn",
      "bandwidth_down_bps": 100000000,
      "current_step": "network_check",
      "current_step_state": "ready",
      "current_group_name": "网络规划组",
      "check_state": "not_approved"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "unsupported scope"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `422` | `VALIDATION_ERROR` | `kind` 或 `scope` 不在支持枚举内 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询业务工单详情（`GET /api/business/requests/{request_id}`）

### 1. 接口描述
- **功能说明**：获取指定业务工单的完整详情，包含表单明细、步骤执行历史与意见、事件时间线、当前调用方可执行动作列表（`allowed_actions`）以及按工单类型附加的核查结果/资源预占/关联变更单/交付专线信息。
- **鉴权与权限**：需登录并具备 `business_request:view` 权限；若工单不存在、属于历史 legacy 工单或调用方无可见性权限，均统一返回 `404 Business request not found`。
- **限额与约束**：无分页参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/requests/{request_id}`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `request_id` | Path | 是 | `string` | 业务工单 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 工单 ID |
| `request_number` | `string` | 业务编号 |
| `business_kind` | `string` | `resource_check` 或 `activation` |
| `title` | `string` | 工单标题 |
| `status` | `string` | 兼容投影状态 |
| `workflow_state` | `string` | 工作流状态 |
| `row_version` | `integer` | 当前乐观锁版本号 |
| `requester_username` | `string` | 发起人用户名 |
| `details` | `object` | 业务表单详情对象 |
| `steps` | `object[]` | 步骤记录列表（含 `group_name`、`actor_name`、`assignee_name`、`result`） |
| `current_step` | `string \| null` | 当前活跃步骤 `step_key` |
| `current_group_name` | `string` | 当前步骤处理组名 |
| `current_assignee_name` | `string` | 当前步骤认领人名称 |
| `allowed_actions` | `string[]` | 当前用户可执行的动作列表（如 `claim`、`pass`、`return`、`reject`、`withdraw`、`resubmit`） |
| `required_fields` | `string[]` | 当前步骤 `pass` 必填字段名列表 |
| `timeline` | `object[]` | 事件时间线（`id`、`event_type`、`actor_username`、`summary`、`details`、`created_at`） |
| `created_at` | `string \| null` | 创建时间 |
| `updated_at` | `string \| null` | 更新时间 |
| `check_result` | `object \| null` | 核查审批结果快照元数据（仅 `resource_check`） |
| `activation` | `object \| null` | 已关联的下游开通单摘要（仅 `resource_check`） |
| `can_start_activation` | `boolean` | 当前用户是否可发起开通（仅 `resource_check`） |
| `approved_revision` | `integer \| null` | 当前已审批核查修订号（仅 `resource_check`） |
| `can_confirm_conditions` | `boolean` | 当前用户是否可确认附条件满足（仅 `resource_check`） |
| `can_reserve` | `boolean` | 当前用户是否可发起资源预占（仅 `resource_check`） |
| `reservations` | `object[]` | 资源预占记录列表（仅 `resource_check`） |
| `can_link_change_order` | `boolean` | 当前用户是否可关联变更单（仅 `activation`） |
| `source_check` | `object \| null` | 来源资源核查单摘要（仅 `activation`） |
| `change_orders` | `object[]` | 已关联的变更单列表（仅 `activation`） |
| `delivery` | `object \| null` | 已发布交付专线信息（仅 `activation`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/requests/550e8400-e29b-41d4-a716-446655440000" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/requests/550e8400-e29b-41d4-a716-446655440000")
print(result)
```
- **成功响应示例**：
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "request_number": "RC-20261229-000001",
  "business_kind": "resource_check",
  "title": "示例金融科技有限公司 上海总部-北京分部 资源核查",
  "status": "in_progress",
  "workflow_state": "network_check",
  "row_version": 1,
  "requester_username": "sales01",
  "details": {
    "business_type": "mpls_l3vpn",
    "bandwidth_down_bps": 100000000,
    "bandwidth_up_bps": 100000000
  },
  "steps": [],
  "current_step": "network_check",
  "current_group_name": "网络规划组",
  "current_assignee_name": "",
  "allowed_actions": ["claim", "pass", "return", "reject"],
  "required_fields": ["feasible"],
  "timeline": [],
  "check_result": null,
  "activation": null,
  "can_start_activation": false,
  "approved_revision": null,
  "can_confirm_conditions": false,
  "can_reserve": true,
  "reservations": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Business request not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `REQUEST_NOT_FOUND`（`detail`: `"Business request not found"`） | 工单不存在、为 legacy 工单或调用方无查看权限 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行业务工单步骤动作（`POST /api/business/requests/{request_id}/actions`）

### 1. 接口描述
- **功能说明**：对业务工单执行流转动作（认领 `claim`、通过 `pass`、驳回 `reject`、退回 `return`、撤回 `withdraw` 或退回重提 `resubmit`）。严格按顺序校验对象可见性 → `expected_version` 乐观锁 → 处理组/职责分离 → 必填证据 → 业务守卫（如开通配置变更单完成校验、验收报告校验、归档发布专线）。
- **鉴权与权限**：需登录并具备 `business_request:view` 权限；`withdraw`/`resubmit` 仅限发起人，其余动作仅限当前步骤处理组成员且禁止自我审批（`SELF_APPROVAL`）及实施/验收同一人（`SEPARATION_OF_DUTIES`）。
- **限额与约束**：
  - 支持可选 `Idempotency-Key` 请求头（最长 128 字符），同键同载荷幂等重放，异载荷返回 `409 IDEMPOTENCY_KEY_REUSED`；
  - `reject` 与 `return` 必须填写非空 `reason`；`evidence_ids` 最多 50 条；
  - 开通单在 `execute` 步骤通过后禁止撤回（`WORK_STARTED`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/business/requests/{request_id}/actions`
- **请求头**：
  - `Content-Type: application/json`
  - `Idempotency-Key`（可选）：幂等键，最大长度 `128`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `request_id` | Path | 是 | `string` | 业务工单 ID |
| `Idempotency-Key` | Header | 否 | `string \| null` | 幂等键，最大长度 `128` |
| `action` | Body | 是 | `string` | 动作：`claim`、`pass`、`reject`、`return`、`withdraw`、`resubmit` |
| `expected_version` | Body | 是 | `integer` | 预期工单 `row_version` 乐观锁版本号，范围 `>= 1` |
| `reason` | Body | 否 | `string` | 处理说明/退回或驳回原因，最大长度 `1000`，默认 `""`（`reject`/`return` 必填） |
| `result` | Body | 否 | `object` | 步骤处理结果载荷（如核查结论、条件 `conditions`、`valid_days`、验收 `test_report_ref`、`no_device_change` + `manual_evidence` 或 `resubmit` 时的修正 `details`），默认 `{}` |
| `evidence_ids` | Body | 否 | `string[]` | 关联证据 ID 列表，最多 `50` 项，默认 `[]` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 工单 ID |
| `request_number` | `string` | 业务编号 |
| `workflow_state` | `string` | 动作执行后的最新工作流状态 |
| `status` | `string` | 最新兼容投影状态 |
| `row_version` | `integer` | 递增后的最新乐观锁版本号 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/business/requests/550e8400-e29b-41d4-a716-446655440000/actions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: act-rc-001-step1-pass" \
  -d '{
    "action": "pass",
    "expected_version": 1,
    "reason": "核心端口与地址资源核查通过",
    "result": {
      "feasible": true
    },
    "evidence_ids": []
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/business/requests/550e8400-e29b-41d4-a716-446655440000/actions",
    json_body={
        "action": "pass",
        "expected_version": 1,
        "reason": "核心端口与地址资源核查通过",
        "result": {"feasible": True},
        "evidence_ids": [],
    },
    headers={"Idempotency-Key": "act-rc-001-step1-pass"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "request_number": "RC-20261229-000001",
  "workflow_state": "leader_approve",
  "status": "pending_approval",
  "row_version": 2
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "VERSION_CONFLICT",
    "message": "The request changed; reload and try again",
    "row_version": 2
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `SELF_APPROVAL` | 发起人不可审批/处理自己的工单 |
| `403` | `NOT_STEP_GROUP` | 调用方不是当前步骤分派组成员 |
| `403` | `ASSIGNED_TO_OTHER` | 当前步骤已被其他成员认领 |
| `403` | `SEPARATION_OF_DUTIES` | 实施人与验收人不可为同一人 |
| `404` | `REQUEST_NOT_FOUND`（`detail`: `"Business request not found"`） | 工单不存在或不可见 |
| `409` | `IDEMPOTENCY_KEY_REUSED` | 相同 `Idempotency-Key` 提交了不同载荷 |
| `409` | `VERSION_CONFLICT` | `expected_version` 与当前版本不匹配 |
| `409` | `NO_ACTIVE_STEP` | 当前没有处于等待处理的步骤 |
| `409` | `STATE_NOT_ALLOWED` | 工单已关闭（不可撤回）或非退回状态（不可重提） |
| `409` | `WORK_STARTED` | 开通单已执行施工步骤，不可直接撤回 |
| `409` | `CHANGE_NOT_COMPLETED` | 关联变更单尚未全部完成（开通 `network_config` 守卫） |
| `409` | `CHECK_LINK_MISSING` / `SALES_OWNER_INACTIVE` | 发布交付时来源核查关联缺失或原销售负责人已停用 |
| `422` | `REASON_REQUIRED` / `EVIDENCE_REQUIRED` | 缺少必填原因或步骤必填证据字段 |
| `422` | `CONDITIONS_REQUIRED` | 附条件通过核查时未列出具体条件 |
| `422` | `CHANGE_EVIDENCE_REQUIRED` / `ACCEPTANCE_REPORT_REQUIRED` | 未关联完成变更单且未声明无设备变更证据，或验收缺少测试报告引用 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 发起资源核查申请（`POST /api/business/resource-checks`）

### 1. 接口描述
- **功能说明**：按已发布的资源核查工作流模板（默认 `resource_check`）创建新的资源核查工单（编号格式 `RC-YYYYMMDD-NNNNNN`）并激活第一个步骤。
- **鉴权与权限**：需登录并具备 `business_request:create` 权限；非 `Administrator` 调用时要求 `business_ops` 开关已启用（否则返回 `403 BUSINESS_OPS_DISABLED`）。
- **限额与约束**：
  - 支持可选 `Idempotency-Key`（最长 128 字符）；
  - 未传 `customer_id` 时 `customer_name` 必填；除 `internet`/`other` 外的业务类型必须提供 `endpoint_z`；
  - 上下行带宽范围 `1..400000000000`（bps），`expected_activation_date` 须为合法 `YYYY-MM-DD` 日期。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/business/resource-checks`
- **请求头**：
  - `Content-Type: application/json`
  - `Idempotency-Key`（可选）：幂等键，最大长度 `128`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `Idempotency-Key` | Header | 否 | `string \| null` | 幂等键，最大长度 `128` |
| `template_key` | Body | 否 | `string` | 模板编码，最大长度 `64`，正则 `^[a-z][a-z0-9_]*$`，默认 `"resource_check"` |
| `business_type` | Body | 是 | `string` | 业务类型：`internet`、`mpls_l3vpn`、`l2vpn`、`cloud_private`、`sdwan`、`other` |
| `customer_id` | Body | 否 | `string \| null` | 客户 ID，最大长度 `64` |
| `customer_name` | Body | 否 | `string` | 客户名称，最大长度 `200`，未传 `customer_id` 时必填 |
| `endpoint_a` | Body | 是 | `object` | A 端站点信息：`name`（必选，`string`，`1..200`）、`site_id`（可选，`string \| null`，最大 `64`）、`address`（可选，`string`，最大 `300`） |
| `endpoint_z` | Body | 否 | `object \| null` | Z 端站点信息（结构同 `endpoint_a`）；`business_type` 非 `internet`/`other` 时必填 |
| `bandwidth_down_bps` | Body | 是 | `integer` | 下行带宽（bps），范围 `1..400000000000` |
| `bandwidth_up_bps` | Body | 是 | `integer` | 上行带宽（bps），范围 `1..400000000000` |
| `expected_activation_date` | Body | 是 | `string` | 期望开通日期，格式 `YYYY-MM-DD` |
| `access_type` | Body | 否 | `string` | 接入方式，最大长度 `64`，默认 `""` |
| `sla_requirement` | Body | 否 | `string` | SLA 要求，最大长度 `500`，默认 `""` |
| `requirements` | Body | 否 | `string` | 其他需求说明，最大长度 `2000`，默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新建资源核查工单 ID |
| `request_number` | `string` | 核查编号（`RC-YYYYMMDD-NNNNNN`） |
| `current_step` | `string` | 激活的首个步骤 `step_key` |
| `row_version` | `integer` | 初始乐观锁版本号（`1`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/business/resource-checks" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: rc-create-20261229-01" \
  -d '{
    "business_type": "mpls_l3vpn",
    "customer_id": "cust-8f1a2b3c4d5e6f70",
    "customer_name": "示例金融科技有限公司",
    "endpoint_a": { "name": "上海总部", "site_id": "site-sh01", "address": "上海市浦东新区" },
    "endpoint_z": { "name": "北京分部", "site_id": "site-bj01", "address": "北京市朝阳区" },
    "bandwidth_down_bps": 100000000,
    "bandwidth_up_bps": 100000000,
    "expected_activation_date": "2027-01-15"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/business/resource-checks",
    json_body={
        "business_type": "mpls_l3vpn",
        "customer_id": "cust-8f1a2b3c4d5e6f70",
        "customer_name": "示例金融科技有限公司",
        "endpoint_a": {"name": "上海总部", "site_id": "site-sh01", "address": "上海市浦东新区"},
        "endpoint_z": {"name": "北京分部", "site_id": "site-bj01", "address": "北京市朝阳区"},
        "bandwidth_down_bps": 100000000,
        "bandwidth_up_bps": 100000000,
        "expected_activation_date": "2027-01-15",
    },
    headers={"Idempotency-Key": "rc-create-20261229-01"},
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "id": "550e8400-e29b-41d4-a716-446655440000",
  "request_number": "RC-20261229-000001",
  "current_step": "network_check",
  "row_version": 1
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "BUSINESS_OPS_DISABLED",
    "message": "Business operations are not enabled yet"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `BUSINESS_OPS_DISABLED` | 业务运营功能开关尚未开启 |
| `404` | `TEMPLATE_NOT_FOUND`（`detail`: `"Business template not found"`） | 指定的 `template_key` 无已发布模板 |
| `409` | `IDEMPOTENCY_KEY_REUSED` | 相同 `Idempotency-Key` 提交了不同载荷 |
| `422` | `INVALID_FIELDS` | 业务字段规则校验失败（返回 `field_errors`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分页查询资源核查列表（`GET /api/business/resource-checks`）

### 1. 接口描述
- **功能说明**：分页查询当前用户可见的资源核查工单（含核查结论、有效期与 `usable` 可用标志）。
- **鉴权与权限**：需登录并具备 `business_request:view` 权限；管理员可见全部核查单，非管理员仅可见本人发起或本人所属分派组参与步骤的核查单。
- **限额与约束**：`page >= 1`（默认 `1`），`page_size` 范围 `1..100`（默认 `20`），按 `created_at` 倒序排列。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/resource-checks`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，范围 `>= 1`，默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 资源核查记录列表 |
| `items[].id` | `string` | 核查工单 ID |
| `items[].request_number` | `string` | 核查编号（`RC-YYYYMMDD-NNNNNN`） |
| `items[].title` | `string` | 标题 |
| `items[].workflow_state` | `string` | 工作流状态 |
| `items[].status` | `string` | 兼容投影状态 |
| `items[].row_version` | `integer` | 乐观锁版本号 |
| `items[].created_at` | `string \| null` | 创建时间 |
| `items[].validity` | `string \| null` | 审批有效性（如 `approved`、`conditional`、`conditions_met`、`consumed`） |
| `items[].valid_until` | `string \| null` | 有效期截止时间 |
| `items[].decision` | `string \| null` | 审批结论（`approved` / `conditional`） |
| `items[].usable` | `boolean` | 按服务端当前时钟判定是否可直接用于发起开通 |
| `total` | `integer` | 匹配总条数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/resource-checks?page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/resource-checks", params={"page": "1", "page_size": "20"})
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "550e8400-e29b-41d4-a716-446655440000",
      "request_number": "RC-20261229-000001",
      "title": "示例金融科技有限公司 上海总部-北京分部 资源核查",
      "workflow_state": "completed",
      "status": "completed",
      "row_version": 3,
      "created_at": "2026-12-29T05:00:00+00:00",
      "validity": "approved",
      "valid_until": "2027-01-28T05:30:00+00:00",
      "decision": "approved",
      "usable": true
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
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

## 为资源核查发起资源预占（`POST /api/business/resource-checks/{request_id}/reservations`）

### 1. 接口描述
- **功能说明**：为指定资源核查单登记资源预占记录；`resource_type="ip_address"` 为自动模式（台账落库提交后调用 IPAM 预留，失败时标记 `failed` 并记录 `failure_reason`），其余类型记录为人工模式 `pending_confirmation`（不伪装为已锁定）。
- **鉴权与权限**：需登录并具备 `business_request:view` 权限；且调用方必须是该核查单中 `action_kind="check"` 步骤分派组的成员（否则返回 `403 NOT_CHECK_GROUP`）。
- **限额与约束**：
  - `items` 数量范围 `1..50`；请求体 `extra="forbid"`；
  - 核查单若已处于 `rejected`、`cancelled`、`terminated` 状态则返回 `409 STATE_NOT_ALLOWED`；
  - 同一活跃资源重复预占触发 `409 RESOURCE_ALREADY_HELD`；默认有效期 `30` 天。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/business/resource-checks/{request_id}/reservations`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `request_id` | Path | 是 | `string` | 资源核查工单 ID |
| `items` | Body | 是 | `object[]` | 待预占资源列表，长度 `1..50` |
| `items[].resource_type` | Body | 是 | `string` | 资源类型（如 `ip_address`、`port`、`vlan`），长度 `1..32`，正则 `^[a-z][a-z0-9_]*$` |
| `items[].resource_id` | Body | 是 | `string` | 资源标识，长度 `1..200`（`ip_address` 格式为 `<subnet_id>/<address>`） |
| `items[].quantity` | Body | 否 | `integer` | 预占数量，范围 `>= 1`，默认 `1` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 新建预占记录列表 |
| `items[].id` | `string` | 预占记录 ID（`brr-<16位十六进制>`） |
| `items[].resource_type` | `string` | 资源类型 |
| `items[].resource_id` | `string` | 资源标识 |
| `items[].mode` | `string` | 预占模式：`automatic` 或 `manual` |
| `items[].state` | `string` | 状态：`held`、`failed`、`pending_confirmation` 或 `pending` |
| `items[].operation_key` | `string` | 幂等操作键 |
| `items[].reservation_ref` | `string \| null` | 下游 IPAM 预留 ID（仅自动模式返回） |
| `items[].failure_reason` | `string` | 失败原因（仅自动模式失败时非空） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/business/resource-checks/550e8400-e29b-41d4-a716-446655440000/reservations" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "items": [
      {
        "resource_type": "ip_address",
        "resource_id": "sub-wan-01/198.51.100.20",
        "quantity": 1
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/business/resource-checks/550e8400-e29b-41d4-a716-446655440000/reservations",
    json_body={
        "items": [
            {
                "resource_type": "ip_address",
                "resource_id": "sub-wan-01/198.51.100.20",
                "quantity": 1,
            },
        ],
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "items": [
    {
      "id": "brr-0123456789abcdef",
      "resource_type": "ip_address",
      "resource_id": "sub-wan-01/198.51.100.20",
      "mode": "automatic",
      "state": "held",
      "operation_key": "rc:550e8400-e29b-41d4-a716-446655440000:ip_address:sub-wan-01/198.51.100.20:ab12cd",
      "reservation_ref": "ipr-889900",
      "failure_reason": ""
    }
  ]
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "RESOURCE_ALREADY_HELD",
    "message": "ip_address sub-wan-01/198.51.100.20 is already held"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `NOT_CHECK_GROUP` | 仅核查步骤分派组成员可发起资源预占 |
| `404` | `RESOURCE_CHECK_NOT_FOUND`（`detail`: `"Resource check not found"`） | 资源核查单不存在 |
| `409` | `STATE_NOT_ALLOWED` | 资源核查单已关闭 |
| `409` | `RESOURCE_ALREADY_HELD` | 目标资源已被活跃预占持有 |
| `422` | `INVALID_RESOURCE` | `resource_type` 或 `resource_id` 缺失 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询资源核查预占列表（`GET /api/business/resource-checks/{request_id}/reservations`）

### 1. 接口描述
- **功能说明**：列出指定资源核查单关联的全部资源预占记录与状态。
- **鉴权与权限**：需登录并具备 `business_request:view` 权限；可见性规则与 `GET /api/business/requests/{request_id}` 相同（无权访问或不存在统一返回 `404`）。
- **限额与约束**：按创建时间升序排列。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/resource-checks/{request_id}/reservations`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `request_id` | Path | 是 | `string` | 资源核查工单 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 预占记录列表 |
| `items[].id` | `string` | 预占记录 ID |
| `items[].resource_type` | `string` | 资源类型 |
| `items[].resource_id` | `string` | 资源标识 |
| `items[].quantity` | `integer` | 数量 |
| `items[].mode` | `string` | 预占模式：`automatic` 或 `manual` |
| `items[].state` | `string` | 状态：`pending`、`held`、`pending_confirmation`、`allocated`、`released`、`expired`、`failed` |
| `items[].expires_at` | `string \| null` | 过期时间 |
| `items[].failure_reason` | `string \| null` | 失败或释放说明 |
| `items[].activation_request_id` | `string \| null` | 已绑定的下游开通工单 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/resource-checks/550e8400-e29b-41d4-a716-446655440000/reservations" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/business/resource-checks/550e8400-e29b-41d4-a716-446655440000/reservations",
)
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "brr-0123456789abcdef",
      "resource_type": "ip_address",
      "resource_id": "sub-wan-01/198.51.100.20",
      "quantity": 1,
      "mode": "automatic",
      "state": "held",
      "expires_at": "2027-01-28T05:30:00+00:00",
      "failure_reason": "",
      "activation_request_id": null
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Business request not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `REQUEST_NOT_FOUND`（`detail`: `"Business request not found"`） | 工单不存在或调用方无权查看 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 确认附条件审批条件已满足（`POST /api/business/resource-checks/{request_id}/conditions-met`）

### 1. 接口描述
- **功能说明**：对审批结论为 `conditional`（附条件通过）且仍在有效期内的资源核查单确认所有条件已满足，将其有效性由 `conditional` 更新为 `conditions_met`（随后可用于发起开通）。
- **鉴权与权限**：需登录并具备 `business_request:view` 权限；调用方必须非原发起人，且属于该核查单最新 `action_kind="approve"` 步骤的处理组（否则返回 `403 NOT_APPROVER`）。
- **限额与约束**：`note` 必填且非空白（`1..500` 字符）；请求体 `extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/business/resource-checks/{request_id}/conditions-met`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `request_id` | Path | 是 | `string` | 资源核查工单 ID |
| `note` | Body | 是 | `string` | 说明各项审批条件如何满足，长度 `1..500` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `request_id` | `string` | 资源核查工单 ID |
| `validity` | `string` | 固定返回 `"conditions_met"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/business/resource-checks/550e8400-e29b-41d4-a716-446655440000/conditions-met" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "note": "机房跳线与备口已扩容到位，满足附条件通过要求"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/business/resource-checks/550e8400-e29b-41d4-a716-446655440000/conditions-met",
    json_body={"note": "机房跳线与备口已扩容到位，满足附条件通过要求"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "request_id": "550e8400-e29b-41d4-a716-446655440000",
  "validity": "conditions_met"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "NOT_CONDITIONAL",
    "message": "No pending conditions"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `NOT_APPROVER` | 仅审批组成员（且非原发起人）可确认条件满足 |
| `404` | `RESOURCE_CHECK_NOT_FOUND`（`detail`: `"Resource check not found"`） | 资源核查单不存在 |
| `409` | `NOT_CONDITIONAL` | 当前无待确认的附条件审批记录 |
| `409` | `RC_EXPIRED` | 核查结果已超过有效期 |
| `422` | `NOTE_REQUIRED` | 说明文本去除空白后为空 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 基于已通过核查单发起开通实施（`POST /api/business/resource-checks/{request_id}/activations`）

### 1. 接口描述
- **功能说明**：由原核查发起人基于当前可用且版本匹配的已通过资源核查单创建开通实施工单（编号 `ACT-YYYYMMDD-NNNNNN`），自动复制并锁定核心业务字段，关联上游核查单及活跃资源预占。
- **鉴权与权限**：需登录并具备 `business_request:create` 权限；非 `Administrator` 需启用 `business_ops` 开关；第一阶段仅允许原核查发起人本人发起（否则统一返回 `404 Resource check not found`）。
- **限额与约束**：
  - 每张核查单同一时刻仅允许存在 1 张有效开通单（`ACTIVATION_EXISTS`）；
  - 核查单不可有 `failed` 或 `expired` 状态的预占（`RESERVATION_INVALID`）；
  - 支持可选 `Idempotency-Key`（最长 128 字符）；请求体 `extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/business/resource-checks/{request_id}/activations`
- **请求头**：
  - `Content-Type: application/json`
  - `Idempotency-Key`（可选）：幂等键，最大长度 `128`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `request_id` | Path | 是 | `string` | 来源资源核查工单 ID |
| `Idempotency-Key` | Header | 否 | `string \| null` | 幂等键，最大长度 `128` |
| `approved_revision` | Body | 是 | `integer` | 已审批核查结果的修订号（须与服务端当前有效修订号一致），范围 `>= 1` |
| `contract_ref` | Body | 否 | `string` | 商务合同编号，最大长度 `100`，默认 `""` |
| `order_ref` | Body | 否 | `string` | 商务订单号，最大长度 `100`，默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新建开通实施工单 ID |
| `request_number` | `string` | 开通编号（`ACT-YYYYMMDD-NNNNNN`） |
| `current_step` | `string` | 激活的首个步骤 `step_key` |
| `row_version` | `integer` | 初始乐观锁版本号（`1`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/business/resource-checks/550e8400-e29b-41d4-a716-446655440000/activations" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: act-start-20261229-01" \
  -d '{
    "approved_revision": 1,
    "contract_ref": "HT-2026-0088",
    "order_ref": "DD-2026-0199"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/business/resource-checks/550e8400-e29b-41d4-a716-446655440000/activations",
    json_body={
        "approved_revision": 1,
        "contract_ref": "HT-2026-0088",
        "order_ref": "DD-2026-0199",
    },
    headers={"Idempotency-Key": "act-start-20261229-01"},
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "id": "770e8400-e29b-41d4-a716-446655440099",
  "request_number": "ACT-20261229-000001",
  "current_step": "network_config",
  "row_version": 1
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "ACTIVATION_EXISTS",
    "message": "An activation already exists"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `BUSINESS_OPS_DISABLED` | 业务运营功能开关尚未开启 |
| `404` | `RESOURCE_CHECK_NOT_FOUND`（`detail`: `"Resource check not found"`） | 核查单不存在或调用方不是原发起人 |
| `409` | `IDEMPOTENCY_KEY_REUSED` | 相同 `Idempotency-Key` 提交了不同载荷 |
| `409` | `RC_NOT_APPROVED` / `RC_CONSUMED` / `RC_SUPERSEDED` / `RC_EXPIRED` / `RC_CONDITIONS_PENDING` | 核查单当前状态不可用于发起开通 |
| `409` | `RC_REVISION_CHANGED` | `approved_revision` 与最新有效核查修订号不一致 |
| `409` | `ACTIVATION_EXISTS` | 该核查单已关联有效开通单 |
| `409` | `RESERVATION_INVALID` | 存在失败或已过期的资源预占 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 关联开通单与变更单（`POST /api/business/activations/{request_id}/change-orders`）

### 1. 接口描述
- **功能说明**：将同租户的既有变更单（按 `order_number`）幂等关联至开通工单（`ON CONFLICT DO NOTHING`），作为 `network_config` 步骤通过的前置变更证据。
- **鉴权与权限**：需登录并具备 `business_request:view` 权限；且当前活跃步骤必须为 `network_config`、调用方必须为该步骤处理组成员（否则返回 `403 NOT_NETWORK_CONFIG`）。
- **限额与约束**：目标变更单必须存在于当前租户；请求体 `extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/business/activations/{request_id}/change-orders`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `request_id` | Path | 是 | `string` | 开通实施工单 ID |
| `order_number` | Body | 是 | `string` | 变更单编号，长度 `1..64` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `activation_id` | `string` | 开通工单 ID |
| `change_order_id` | `string` | 已关联的变更单 ID |
| `status` | `string` | 该变更单当前状态（须为 `completed` 才可通过 `network_config` 守卫） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/business/activations/770e8400-e29b-41d4-a716-446655440099/change-orders" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "order_number": "CO-20261229-001"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/business/activations/770e8400-e29b-41d4-a716-446655440099/change-orders",
    json_body={"order_number": "CO-20261229-001"},
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "activation_id": "770e8400-e29b-41d4-a716-446655440099",
  "change_order_id": "co-0123456789ab",
  "status": "completed"
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "CHANGE_ORDER_NOT_FOUND",
    "message": "Change order not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `NOT_NETWORK_CONFIG` | 当前并非 `network_config` 步骤或调用方不属于该步骤处理组 |
| `404` | `ACTIVATION_NOT_FOUND`（`detail`: `"Activation not found"`） | 开通工单不存在或类型不匹配 |
| `422` | `CHANGE_ORDER_NOT_FOUND` | 同租户下未找到指定 `order_number` 的变更单 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询开通单已交付专线信息（`GET /api/business/activations/{request_id}/delivery`）

### 1. 接口描述
- **功能说明**：查询指定开通实施单归档发布后生成的专线交付关联记录；尚未完成交付时 `delivery` 为 `null`。
- **鉴权与权限**：需登录并具备 `business_request:view` 权限；可见性规则同 `GET /api/business/requests/{request_id}`。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/activations/{request_id}/delivery`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `request_id` | Path | 是 | `string` | 开通实施工单 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `delivery` | `object \| null` | 交付记录，含 `service_id`（`string`）与 `created_at`（`string`）；未交付时为 `null` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/activations/770e8400-e29b-41d4-a716-446655440099/delivery" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/activations/770e8400-e29b-41d4-a716-446655440099/delivery")
print(result)
```
- **成功响应示例**：
```json
{
  "delivery": {
    "service_id": "svc-01a2b3c4d5e6f708",
    "created_at": "2026-12-29T06:30:00+00:00"
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Business request not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `REQUEST_NOT_FOUND`（`detail`: `"Business request not found"`） | 工单不存在或调用方无权查看 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询业务工作台列表（`GET /api/business/workbench`）

### 1. 接口描述
- **功能说明**：获取当前用户的业务工作台待办步骤列表（`pending`，按所属组过滤且排除本人发起）以及本人发起的业务工单列表（`mine`）。
- **鉴权与权限**：需登录并具备 `business_request:view` 权限。
- **限额与约束**：`pending` 与 `mine` 各最多返回 `50` 条记录。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/workbench`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `pending` | `object[]` | 待我所属组处理的步骤列表（最多 50 条），含 `id`、`request_number`、`title`、`business_kind`、`workflow_state`、`row_version`、`step_key`、`step_state`、`assignee_id`、`activated_at` |
| `mine` | `object[]` | 我发起的业务工单列表（最多 50 条），含 `id`、`request_number`、`title`、`business_kind`、`workflow_state`、`status`、`row_version`、`updated_at` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/workbench" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/workbench")
print(result)
```
- **成功响应示例**：
```json
{
  "pending": [
    {
      "id": "550e8400-e29b-41d4-a716-446655440000",
      "request_number": "RC-20261229-000001",
      "title": "示例金融科技有限公司 上海总部-北京分部 资源核查",
      "business_kind": "resource_check",
      "workflow_state": "network_check",
      "row_version": 1,
      "step_key": "network_check",
      "step_state": "ready",
      "assignee_id": null,
      "activated_at": "2026-12-29T05:00:00+00:00"
    }
  ],
  "mine": []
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

## 查询业务工作台统计卡片（`GET /api/business/workbench/summary`）

### 1. 接口描述
- **功能说明**：聚合返回当前用户可见的待办数、在途核查单数、在途开通单数；对 `role_profile="Sales"` 且已开启 `business_ops` 的销售账号，额外统计名下专线总数与异常专线数（`down`/`degraded`/`stale`）。
- **鉴权与权限**：需登录并具备 `business_request:view` 权限。
- **限额与约束**：销售名下专线统计最多拉取前 `1000` 条记录。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/workbench/summary`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `pending_for_me` | `integer` | 待当前用户所属组处理且非本人发起的活跃步骤数 |
| `open_checks` | `integer` | 可见范围内未关闭的资源核查单数 |
| `open_activations` | `integer` | 可见范围内未关闭的开通实施单数 |
| `my_services` | `integer \| null` | 名下专线总数（仅 `Sales` 画像且 `business_ops` 启用时返回整数，其余为 `null`） |
| `abnormal_services` | `integer \| null` | 名下异常专线数（同上） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/workbench/summary" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/workbench/summary")
print(result)
```
- **成功响应示例**：
```json
{
  "pending_for_me": 3,
  "open_checks": 5,
  "open_activations": 2,
  "my_services": 12,
  "abnormal_services": 1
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

## 查询待交接销售归属的专线列表（`GET /api/business/sales-handover`）

### 1. 接口描述
- **功能说明**：列出当前租户下所有当前有效负责人已删除、已停用或不再是 `Sales` 画像的专线，供管理员及时重新指派。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：无分页参数，按 `service_code` 升序排列。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/sales-handover`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 待交接专线列表 |
| `items[].id` | `string` | 专线服务 ID |
| `items[].service_code` | `string` | 专线编码 |
| `items[].name` | `string` | 专线名称 |
| `items[].assignment_id` | `string` | 当前归属记录 ID |
| `items[].sales_user_id` | `string` | 原销售用户 ID |
| `items[].username` | `string \| null` | 原销售用户名（账号被删时为 `null`） |
| `items[].status` | `string \| null` | 原销售账号状态 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/sales-handover" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/sales-handover")
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "svc-01a2b3c4d5e6f708",
      "service_code": "ACT-20261229-000001",
      "name": "示例金融科技 上海-北京 开通实施",
      "assignment_id": "wsa-1122334455667788",
      "sales_user_id": "usr-sales-old",
      "username": "sales_old",
      "status": "disabled"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分页查询业务客户列表（`GET /api/business/customers`）

### 1. 接口描述
- **功能说明**：分页查询业务客户；`Administrator` 可见租户内全部客户及联系人字段（`contact_name`/`contact_phone`），销售账号仅可见本人负责专线所关联的客户且自动隐藏联系人敏感字段。
- **鉴权与权限**：需登录并具备 `customer:view` 权限；非 `Administrator` 调用时要求 `business_ops` 开关已启用。
- **限额与约束**：`page >= 1`（默认 `1`），`page_size` 范围 `1..100`（默认 `20`），`search` 最长 `100` 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/customers`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `search` | Query | 否 | `string` | 按客户名称或编码模糊匹配，最大长度 `100`，默认 `""` |
| `page` | Query | 否 | `integer` | 页码，范围 `>= 1`，默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 客户列表 |
| `items[].id` | `string` | 客户 ID |
| `items[].customer_code` | `string` | 客户编码 |
| `items[].name` | `string` | 客户名称 |
| `items[].status` | `string` | 状态（`active` / `inactive`） |
| `items[].contact_name` | `string` | 联系人姓名（仅 `Administrator` 视图返回） |
| `items[].contact_phone` | `string` | 联系电话（仅 `Administrator` 视图返回） |
| `total` | `integer` | 匹配总条数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/customers?search=金融&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/business/customers",
    params={"search": "金融", "page": "1", "page_size": "20"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "cust-8f1a2b3c4d5e6f70",
      "customer_code": "CUST-FIN-001",
      "name": "示例金融科技有限公司",
      "status": "active"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "BUSINESS_OPS_DISABLED",
    "message": "Business operations are not enabled yet"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `BUSINESS_OPS_DISABLED` | 业务运营功能开关尚未开启（非管理员调用时） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分页查询我的专线列表（`GET /api/business/my-services`）

### 1. 接口描述
- **功能说明**：销售安全投影接口；仅返回当前活跃销售账号有效持有的专线列表（附带端点摘要与实时 `monitoring_status`），刻意不包含管理 IP、设备/接口 ID、VRF 及拓扑信息。
- **鉴权与权限**：需登录并具备 `business_service:view` 权限；要求 `business_ops` 开关已启用且用户状态为 `active`。
- **限额与约束**：`page >= 1`（默认 `1`），`page_size` 范围 `1..100`（默认 `20`），`search` 最长 `100` 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/my-services`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `search` | Query | 否 | `string` | 模糊匹配专线名称、编码或客户名，最大长度 `100`，默认 `""` |
| `status` | Query | 否 | `string` | 状态过滤（仅 `active`、`inactive`、`retired` 生效），最大长度 `16`，默认 `""` |
| `page` | Query | 否 | `integer` | 页码，范围 `>= 1`，默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 我的专线列表 |
| `items[].id` | `string` | 专线服务 ID |
| `items[].service_code` | `string` | 专线编码 |
| `items[].name` | `string` | 专线名称 |
| `items[].service_type` | `string` | 专线类型 |
| `items[].status` | `string` | 业务状态 |
| `items[].delivery_status` | `string \| null` | 交付状态 |
| `items[].contracted_down_bps` | `integer \| null` | 签约下行带宽（bps） |
| `items[].contracted_up_bps` | `integer \| null` | 签约上行带宽（bps） |
| `items[].customer_name` | `string \| null` | 客户名称 |
| `items[].updated_at` | `string \| null` | 更新时间 |
| `items[].endpoints` | `object[]` | 端点列表（`endpoint_key`、`name`、`site_name`） |
| `items[].monitoring_status` | `string` | 路径监控状态：`not_configured`、`unknown`、`stale`、`normal`、`degraded`、`down` |
| `items[].last_sample_at` | `string \| null` | 最新样本时间（已配置探测源时返回） |
| `items[].latest_rtt_ms` | `number \| null` | 最新 RTT 往返时延（ms） |
| `items[].latest_loss_percent` | `number \| null` | 最新丢包率（%） |
| `items[].path_scope` | `string \| null` | 最新样本路径范围 |
| `total` | `integer` | 匹配总条数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/my-services?status=active&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/business/my-services",
    params={"status": "active", "page": "1", "page_size": "20"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "svc-01a2b3c4d5e6f708",
      "service_code": "ACT-20261229-000001",
      "name": "示例金融科技 上海-北京 开通实施",
      "service_type": "l3vpn",
      "status": "active",
      "delivery_status": "delivered",
      "contracted_down_bps": 100000000,
      "contracted_up_bps": 100000000,
      "customer_name": "示例金融科技有限公司",
      "updated_at": "2026-12-29T06:30:00+00:00",
      "endpoints": [
        { "endpoint_key": "a", "name": "上海总部", "site_name": "上海一区机房" }
      ],
      "monitoring_status": "normal",
      "last_sample_at": "2026-12-29T06:28:00+00:00",
      "latest_rtt_ms": 18.4,
      "latest_loss_percent": 0.0,
      "path_scope": "end_to_end"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "BUSINESS_OPS_DISABLED",
    "message": "Business operations are not enabled yet"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `BUSINESS_OPS_DISABLED` | 业务运营功能开关尚未开启 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询我的单条专线详情（`GET /api/business/my-services/{service_id}`）

### 1. 接口描述
- **功能说明**：获取当前活跃销售账号名下指定专线的脱敏业务详情、端点与当前路径监控状态。
- **鉴权与权限**：需登录并具备 `business_service:view` 权限；要求 `business_ops` 开关已启用；不存在或不属于当前销售的专线统一返回 `404 Service not found`。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/my-services/{service_id}`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `service_id` | Path | 是 | `string` | 业务服务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：返回单条专线对象（字段同 `GET /api/business/my-services` 单项）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/my-services/svc-01a2b3c4d5e6f708" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/my-services/svc-01a2b3c4d5e6f708")
print(result)
```
- **成功响应示例**：
```json
{
  "id": "svc-01a2b3c4d5e6f708",
  "service_code": "ACT-20261229-000001",
  "name": "示例金融科技 上海-北京 开通实施",
  "service_type": "l3vpn",
  "status": "active",
  "delivery_status": "delivered",
  "contracted_down_bps": 100000000,
  "contracted_up_bps": 100000000,
  "customer_name": "示例金融科技有限公司",
  "updated_at": "2026-12-29T06:30:00+00:00",
  "endpoints": [],
  "monitoring_status": "not_configured"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Service not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `BUSINESS_OPS_DISABLED` | 业务运营功能开关尚未开启 |
| `404` | `SERVICE_NOT_FOUND`（`detail`: `"Service not found"`） | 专线不存在或非当前销售负责人所有 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询我的专线路径质量历史（`GET /api/business/my-services/{service_id}/quality`）

### 1. 接口描述
- **功能说明**：查询当前活跃销售账号名下指定专线在固定时间窗口内的路径探测质量点位序列（仅匹配当前 `configuration_version`）；不接受调用方传入任意查询表达式。
- **鉴权与权限**：需登录并具备 `business_service:view` 权限；要求 `business_ops` 开关已启用；防越权语义同单条专线详情（`404`）。
- **限额与约束**：`range` 仅支持 `1h`、`24h`、`7d`、`30d`（默认 `24h`）；最多返回 `2000` 个时间点。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/my-services/{service_id}/quality`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `service_id` | Path | 是 | `string` | 业务服务 ID |
| `range` | Query | 否 | `string` | 固定时间窗口枚举：`1h`、`24h`、`7d`、`30d`，默认 `"24h"` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `service_id` | `string` | 业务服务 ID |
| `monitoring_status` | `string` | 当前路径监控状态 |
| `hours` | `integer` | 对应小时数（`1`/`24`/`168`/`720`） |
| `points` | `object[]` | 质量点位列表（最多 2000 点） |
| `points[].observed_at` | `string` | 采样时间 |
| `points[].path_scope` | `string` | 路径范围：`ce_pe`、`ce_ce`、`end_to_end` |
| `points[].status` | `string` | 样本状态：`healthy`、`degraded`、`unhealthy`、`unknown` |
| `points[].valid` | `boolean` | 样本是否有效（无效样本绝不伪造为 100% 丢包） |
| `points[].rtt_ms` | `number \| null` | 往返时延 RTT（ms） |
| `points[].loss_percent` | `number \| null` | 丢包率（%） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/my-services/svc-01a2b3c4d5e6f708/quality?range=24h" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/business/my-services/svc-01a2b3c4d5e6f708/quality",
    params={"range": "24h"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "service_id": "svc-01a2b3c4d5e6f708",
  "monitoring_status": "normal",
  "hours": 24,
  "points": [
    {
      "observed_at": "2026-12-29T06:28:00+00:00",
      "path_scope": "end_to_end",
      "status": "healthy",
      "valid": true,
      "rtt_ms": 18.4,
      "loss_percent": 0.0
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Service not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `BUSINESS_OPS_DISABLED` | 业务运营功能开关尚未开启 |
| `404` | `SERVICE_NOT_FOUND`（`detail`: `"Service not found"`） | 专线不存在或非当前销售负责人所有 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询专线带宽与生命周期变更台账（管理员）（`GET /api/business/services/{service_id}/changes`）

### 1. 接口描述
- **功能说明**：管理员按时间倒序查看指定专线的带宽扩缩容及生命周期变更台账记录。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：无分页参数，按 `created_at DESC, id DESC` 排序。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/services/{service_id}/changes`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `service_id` | Path | 是 | `string` | 业务服务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 变更台账记录列表 |
| `items[].id` | `string` | 变更记录 ID（`chg-<16位十六进制>`） |
| `items[].tenant_id` | `string` | 租户 ID |
| `items[].service_id` | `string` | 业务服务 ID |
| `items[].change_type` | `string` | 变更类型：`activation`、`upgrade`、`downgrade`、`relocate`、`suspend`、`resume`、`retire`、`other` |
| `items[].before_down_bps` | `integer \| null` | 变更前下行带宽（bps） |
| `items[].before_up_bps` | `integer \| null` | 变更前上行带宽（bps） |
| `items[].after_down_bps` | `integer \| null` | 变更后下行带宽（bps） |
| `items[].after_up_bps` | `integer \| null` | 变更后上行带宽（bps） |
| `items[].effective_date` | `string` | 生效日期文本 |
| `items[].reason` | `string` | 变更原因 |
| `items[].ticket_ref` | `string` | 关联工单号 |
| `items[].actor_user_id` | `string` | 登记人用户 ID |
| `items[].actor_username` | `string` | 登记人用户名 |
| `items[].created_at` | `string \| null` | 创建时间 ISO-8601 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/services/svc-01a2b3c4d5e6f708/changes" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/services/svc-01a2b3c4d5e6f708/changes")
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "chg-0123456789abcdef",
      "tenant_id": "tenant-default",
      "service_id": "svc-01a2b3c4d5e6f708",
      "change_type": "upgrade",
      "before_down_bps": 100000000,
      "before_up_bps": 100000000,
      "after_down_bps": 200000000,
      "after_up_bps": 200000000,
      "effective_date": "2027-01-01",
      "reason": "业务峰值扩容",
      "ticket_ref": "TK-2026-1002",
      "actor_user_id": "usr-admin-01",
      "actor_username": "admin",
      "created_at": "2026-12-29T06:40:00+00:00"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 登记专线带宽与生命周期变更记录（`POST /api/business/services/{service_id}/changes`）

### 1. 接口描述
- **功能说明**：为指定专线追加一条带宽或生命周期变更台账记录，自动继承上一条记录的 `after_*_bps` 作为本次 `before_*_bps`，并同步刷新专线 `updated_at`/`updated_by`。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：上下行带宽范围 `1..400000000000`（bps）；`reason` 必填（`1..1000` 字符）；请求体 `extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/business/services/{service_id}/changes`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `service_id` | Path | 是 | `string` | 业务服务 ID |
| `change_type` | Body | 否 | `string` | 变更类型：`activation`、`upgrade`、`downgrade`、`relocate`、`suspend`、`resume`、`retire`、`other`，默认 `"upgrade"` |
| `after_down_bps` | Body | 否 | `integer \| null` | 变更后下行带宽（bps），范围 `1..400000000000` |
| `after_up_bps` | Body | 否 | `integer \| null` | 变更后上行带宽（bps），范围 `1..400000000000` |
| `effective_date` | Body | 否 | `string` | 生效日期文本，最大长度 `32`，默认 `""` |
| `reason` | Body | 是 | `string` | 变更原因，长度 `1..1000` |
| `ticket_ref` | Body | 否 | `string` | 关联工单号，最大长度 `120`，默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：返回新建的变更台账记录对象（字段同 `GET /api/business/services/{service_id}/changes` 单项）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/business/services/svc-01a2b3c4d5e6f708/changes" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "change_type": "upgrade",
    "after_down_bps": 200000000,
    "after_up_bps": 200000000,
    "effective_date": "2027-01-01",
    "reason": "业务峰值扩容",
    "ticket_ref": "TK-2026-1002"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/business/services/svc-01a2b3c4d5e6f708/changes",
    json_body={
        "change_type": "upgrade",
        "after_down_bps": 200000000,
        "after_up_bps": 200000000,
        "effective_date": "2027-01-01",
        "reason": "业务峰值扩容",
        "ticket_ref": "TK-2026-1002",
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "id": "chg-0123456789abcdef",
  "tenant_id": "tenant-default",
  "service_id": "svc-01a2b3c4d5e6f708",
  "change_type": "upgrade",
  "before_down_bps": 100000000,
  "before_up_bps": 100000000,
  "after_down_bps": 200000000,
  "after_up_bps": 200000000,
  "effective_date": "2027-01-01",
  "reason": "业务峰值扩容",
  "ticket_ref": "TK-2026-1002",
  "actor_user_id": "usr-admin-01",
  "actor_username": "admin",
  "created_at": "2026-12-29T06:40:00+00:00"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Service not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `SERVICE_NOT_FOUND`（`detail`: `"Service not found"`） | 专线服务不存在或不属于当前租户 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询我的专线变更台账（`GET /api/business/my-services/{service_id}/changes`）

### 1. 接口描述
- **功能说明**：销售安全视图接口；查询当前活跃销售账号名下指定专线的带宽扩缩容及生命周期变更台账记录。
- **鉴权与权限**：需登录并具备 `business_service:view` 权限；要求 `business_ops` 开关已启用；先通过 `get_my_service` 校验归属权，不存在或非本人名下统一返回 `404 Service not found`。
- **限额与约束**：无分页参数，按 `created_at DESC, id DESC` 排序。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/business/my-services/{service_id}/changes`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `service_id` | Path | 是 | `string` | 业务服务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"items": [...]}`，单项字段同 `GET /api/business/services/{service_id}/changes`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/business/my-services/svc-01a2b3c4d5e6f708/changes" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/business/my-services/svc-01a2b3c4d5e6f708/changes")
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "chg-0123456789abcdef",
      "tenant_id": "tenant-default",
      "service_id": "svc-01a2b3c4d5e6f708",
      "change_type": "upgrade",
      "before_down_bps": 100000000,
      "before_up_bps": 100000000,
      "after_down_bps": 200000000,
      "after_up_bps": 200000000,
      "effective_date": "2027-01-01",
      "reason": "业务峰值扩容",
      "ticket_ref": "TK-2026-1002",
      "actor_user_id": "usr-admin-01",
      "actor_username": "admin",
      "created_at": "2026-12-29T06:40:00+00:00"
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Service not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `BUSINESS_OPS_DISABLED` | 业务运营功能开关尚未开启 |
| `404` | `SERVICE_NOT_FOUND`（`detail`: `"Service not found"`） | 专线不存在或非当前销售负责人所有 |

公共错误码参见 [error-codes.md](../../error-codes.md)。
