# IPAM 路由上下文、接口发现、对账治理、FHRP 组与原生模型接口

本文件覆盖 Nexora IPAM 模块中与 **设备路由上下文、接口前缀发现与生成、范围完整性审计、地址批量导入、冲突检测、发现对账与 MAC 校准、FHRP/Anycast 组、VLAN 分组、路由目标（Route Targets）、RIR、Aggregate、ASN 及网络事件摄入** 相关的 **44** 个内部业务接口（源码：`backend/api/ipam.py`，挂载前缀 `/api`）。概览统计、地址空间、网段前缀 CRUD、IP 地址分配、地址池、VIP 与 DHCP 租约见 [ipam-prefixes-and-addresses.md](./ipam-prefixes-and-addresses.md)。

公共 JWT 鉴权、租户/站点资源范围（RBAC Scope）、乐观锁（`expected_revision`）、幂等键（`Idempotency-Key`）与公共错误码约定见 [authentication.md](../../authentication.md) 与 [error-codes.md](../../error-codes.md)。

> **通用约定**：
> - 所有写接口（`POST` / `PUT` / `DELETE`）完成后自动失效 IPAM 读缓存（预览接口 `POST /api/ipam/prefixes/interface-import-preview` 及 `dry_run=true` 的批量导入除外）。
> - 本文件所有接口均采用用户会话认证：`Authorization: Bearer <jwt_token>`；失败响应采用 FastAPI 标准格式 `{"detail": "..."}`。
> - 涉及乐观锁的更新/删除均需传入正整数 `expected_revision`（`>= 1`），版本过期返回 `409 Conflict`。

---

## 查询设备路由上下文候选（`GET /api/ipam/routing-contexts/candidates`）

### 1. 接口描述
- **功能说明**：从设备当前 CLI/SNMP 邻接与接口地址快照中聚合发现的路由上下文（Global / VRF）候选列表及其当前地址空间映射状态。
- **鉴权与权限**：需具备 `prefix:view` 权限及目标设备的 `prefix:view` 租户/站点范围权限。
- **限额与约束**：`device_id` 必选且非空；设备跨安全租户时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/routing-contexts/candidates`
- **请求头**：无特有请求头（公共认证见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Query | 是 | `string` | 目标设备 ID（最小长度 `1`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 路由上下文候选数组（含 `device_id`、`security_tenant_id`、`device_name`、`context_source`、`context_type`、`local_context_key`、`local_context_name`、`sources: string[]`、`observation_count`、`last_observed_at`、`coverage_status`、`can_confirm`、`mapping_status`、`mapping_id`、`mapping_revision`、`address_space_id`、`address_space_name`、`address_space_kind`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/routing-contexts/candidates?device_id=dev-core-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/routing-contexts/candidates",
    params={'device_id': "dev-core-01"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "device_id": "dev-core-01",
      "security_tenant_id": "tenant-default",
      "device_name": "core-sw-01",
      "context_source": "cli",
      "context_type": "vrf",
      "local_context_key": "MGMT",
      "local_context_name": "MGMT",
      "sources": ["interface_inventory"],
      "observation_count": 4,
      "last_observed_at": "2026-12-20T06:00:00Z",
      "coverage_status": "observed",
      "can_confirm": true,
      "mapping_status": "pending",
      "mapping_id": null,
      "mapping_revision": null,
      "address_space_id": null,
      "address_space_name": null,
      "address_space_kind": null
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Device not found in this security tenant"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 设备不存在或不属于当前安全租户（`Device not found in this security tenant`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询设备路由上下文映射列表（`GET /api/ipam/routing-contexts`）

### 1. 接口描述
- **功能说明**：查询当前用户可见的“设备本地路由上下文 ↔ IPAM 地址空间”显式映射列表，支持按 `device_id` 筛选。
- **鉴权与权限**：需具备 `prefix:view` 权限；按设备所属租户/站点及关联地址空间可见性双重过滤。
- **限额与约束**：只读查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/routing-contexts`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Query | 否 | `string \| null` | 按设备 ID 过滤 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 映射记录数组，每项固定包含字段：`id`、`device_id`、`device_name`、`context_source`、`context_type`、`local_context_key`、`local_context_name`、`address_space_id`、`address_space_name`、`address_space_kind`、`vrf_id`、`status`、`revision`、`last_verified_at`、`created_at`、`updated_at` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/routing-contexts?device_id=dev-core-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/routing-contexts", params={'device_id': "dev-core-01"})
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "rctx-01",
      "device_id": "dev-core-01",
      "device_name": "core-sw-01",
      "context_source": "cli",
      "context_type": "vrf",
      "local_context_key": "MGMT",
      "local_context_name": "MGMT",
      "address_space_id": "space-vrf-01",
      "address_space_name": "Prod-VRF-A",
      "address_space_kind": "vrf",
      "vrf_id": "vrf-prod-a",
      "status": "active",
      "revision": 1,
      "last_verified_at": "2026-12-20T06:00:00Z",
      "created_at": "2026-12-20T06:00:00Z",
      "updated_at": "2026-12-20T06:00:00Z"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Permission denied: prefix:view"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建设备路由上下文映射（`POST /api/ipam/routing-contexts`）

### 1. 接口描述
- **功能说明**：确认设备上的某个 CLI/SNMP 路由上下文（Global/VRF）与指定 IPAM 地址空间的显式映射关系。
- **鉴权与权限**：需具备 `prefix:create` 权限；校验目标设备及目标地址空间的 `prefix:create` 范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；`context_source` 仅支持 `cli`/`snmp`，`context_type` 仅支持 `vrf`/`global`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/routing-contexts`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 设备 ID（非空） |
| `context_source` | Body | 是 | `string` | 上下文来源，枚举：`cli`、`snmp` |
| `context_type` | Body | 是 | `string` | 上下文类型，枚举：`vrf`、`global` |
| `local_context_key` | Body | 是 | `string` | 设备本地路由上下文键（非空） |
| `local_context_name` | Body | 否 | `string` | 展示名称，默认 `""` |
| `address_space_id` | Body | 是 | `string` | 目标地址空间 ID（非空） |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的路由上下文映射对象（字段同 `GET /api/ipam/routing-contexts` 列表项）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/routing-contexts" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_id":"dev-core-01","context_source":"cli","context_type":"vrf","local_context_key":"MGMT","local_context_name":"MGMT","address_space_id":"space-vrf-01"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/routing-contexts",
    json_body={
        'device_id': "dev-core-01",
        'context_source': "cli",
        'context_type': "vrf",
        'local_context_key': "MGMT",
        'local_context_name': "MGMT",
        'address_space_id': "space-vrf-01",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "rctx-01",
  "device_id": "dev-core-01",
  "device_name": "core-sw-01",
  "context_source": "cli",
  "context_type": "vrf",
  "local_context_key": "MGMT",
  "local_context_name": "MGMT",
  "address_space_id": "space-vrf-01",
  "address_space_name": "Prod-VRF-A",
  "address_space_kind": "vrf",
  "vrf_id": "vrf-prod-a",
  "status": "active",
  "revision": 1,
  "last_verified_at": "2026-12-20T06:00:00Z",
  "created_at": "2026-12-20T06:00:00Z",
  "updated_at": "2026-12-20T06:00:00Z"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Device not found in this security tenant"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 设备不存在或不属于当前安全租户（`Device not found in this security tenant`） |
| `409` | 上下文类型与地址空间类型不匹配、地址空间不存在或映射已存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新设备路由上下文映射（`PUT /api/ipam/routing-contexts/{context_id}`）

### 1. 接口描述
- **功能说明**：按乐观锁版本更新已有的设备路由上下文映射（可调整目标 `address_space_id`、`local_context_name` 或启用/停用状态）。
- **鉴权与权限**：需具备 `prefix:update` 权限；校验原设备、原地址空间及新地址空间（若修改）的 `prefix:update` 范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；除 `expected_revision` 外至少需传入一个待更新字段；`address_space_id` 不可显式传 `null`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/ipam/routing-contexts/{context_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `context_id` | Path | 是 | `string` | 路由上下文映射 ID |
| `expected_revision` | Body | 是 | `integer` | 期望乐观锁版本号（严格整数 `>= 1`） |
| `address_space_id` | Body | 否 | `string \| null` | 新的地址空间 ID（传值时不得为 `null` 或空串） |
| `local_context_name` | Body | 否 | `string \| null` | 新的展示名称 |
| `status` | Body | 否 | `string \| null` | 状态，枚举：`active`、`disabled` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的路由上下文映射对象（字段同 `GET /api/ipam/routing-contexts` 列表项）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/ipam/routing-contexts/rctx-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"expected_revision":1,"status":"disabled"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/ipam/routing-contexts/rctx-01",
    json_body={'expected_revision': 1, 'status': "disabled"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "rctx-01",
  "device_id": "dev-core-01",
  "device_name": "core-sw-01",
  "context_source": "cli",
  "context_type": "vrf",
  "local_context_key": "MGMT",
  "local_context_name": "MGMT",
  "address_space_id": "space-vrf-01",
  "address_space_name": "Prod-VRF-A",
  "address_space_kind": "vrf",
  "vrf_id": "vrf-prod-a",
  "status": "disabled",
  "revision": 2,
  "last_verified_at": "2026-12-20T06:00:00Z",
  "created_at": "2026-12-20T06:00:00Z",
  "updated_at": "2026-12-20T06:10:00Z"
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "address_space_id must not be null"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 映射不存在（`Routing-context mapping not found`） |
| `409` | 乐观锁版本过期或地址空间类型不兼容 |
| `422` | 未传入待更新字段、`address_space_id` 为 `null` 或 `status` 非法 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询接口采集前缀候选列表（`GET /api/ipam/prefixes/interface-candidates`）

### 1. 接口描述
- **功能说明**：预览从当前设备接口采集快照中推导出的待导入网段前缀候选及分类汇总（新建、已存在、归属待确认）。
- **鉴权与权限**：需具备 `prefix:view` 权限；按用户可见的租户/站点范围过滤。
- **限额与约束**：`page >= 1`；`page_size` 范围 `1..100`、默认 `25`；`q` 最大长度 `120`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/prefixes/interface-candidates`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码（`>= 1`），默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `25` |
| `status` | Query | 否 | `string` | 候选状态过滤，枚举：`all`（默认）、`to_create`、`existing`、`scope_pending`、`global_default` |
| `q` | Query | 否 | `string` | 关键字过滤，最大长度 `120`，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `filtered_count` | `integer` | 筛选后候选总数 |
| `total_pages` | `integer` | 总页数 |
| `candidate_count` | `integer` | 可见候选总数 |
| `existing_count` | `integer` | 已存在前缀数 |
| `to_create_count` | `integer` | 待新建前缀数 |
| `scope_pending_count` | `integer` | 归属待确认前缀数 |
| `interface_count` | `integer` | 涉及接口总数 |
| `candidates` | `object[]` | 当前页候选对象列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/prefixes/interface-candidates?status=to_create&page=1&page_size=25" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/prefixes/interface-candidates",
    params={'status': "to_create", 'page': 1, 'page_size': 25},
)
print(result)
```
- **成功响应示例**：
```json
{
  "page": 1,
  "page_size": 25,
  "filtered_count": 1,
  "total_pages": 1,
  "candidate_count": 1,
  "existing_count": 0,
  "to_create_count": 1,
  "scope_pending_count": 0,
  "interface_count": 2,
  "candidates": [
    { "candidate_id": "cand-01", "prefix": "198.51.100.0/24", "status": "to_create", "interface_count": 2 }
  ]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [{ "loc": ["query", "status"], "msg": "String should match pattern '^(all|to_create|existing|scope_pending|global_default)$'" }]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 预览接口前缀批量导入（`POST /api/ipam/prefixes/interface-import-preview`）

### 1. 接口描述
- **功能说明**：对选中的接口候选网段（支持对归属待确认项传入 `address_space_overrides` 覆盖）执行写入前影响预览与阻塞校验；本接口不触发 IPAM 读缓存失效。
- **鉴权与权限**：需具备 `prefix:create` 权限；校验选中范围及所有涉及目标地址空间的 `prefix:create` 范围权限。
- **限额与约束**：`candidate_ids` 至少包含 1 个元素；`address_space_overrides` 的键和值均不得为空。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/prefixes/interface-import-preview`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `candidate_ids` | Body | 是 | `string[]` | 选中的接口前缀候选 ID 列表（非空） |
| `address_space_overrides` | Body | 否 | `object` | 归属覆盖映射 `{ "<candidate_id>": "<address_space_id>" }`，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `selected_candidate_count` | `integer` | 选中候选数 |
| `prefix_count` | `integer` | 涉及前缀总数 |
| `new_prefix_count` | `integer` | 将新建的前缀数 |
| `existing_prefix_count` | `integer` | 已存在前缀数 |
| `pending_candidate_count` | `integer` | 仍待确认归属的候选数 |
| `interface_count` | `integer` | 涉及接口数 |
| `ip_count` | `integer` | 涉及 IP 数 |
| `new_address_count` | `integer` | 将新建的 IP 地址数 |
| `existing_address_count` | `integer` | 已存在 IP 地址数 |
| `can_generate` | `boolean` | 是否允许执行正式生成 |
| `blockers` | `object[]` | 阻塞项列表 |
| `groups` | `object[]` | 按目标地址空间分组的明细 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/prefixes/interface-import-preview" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"candidate_ids":["cand-01"],"address_space_overrides":{}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/prefixes/interface-import-preview",
    json_body={
        'candidate_ids': ["cand-01"],
        'address_space_overrides': {},
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "selected_candidate_count": 1,
  "prefix_count": 1,
  "new_prefix_count": 1,
  "existing_prefix_count": 0,
  "pending_candidate_count": 0,
  "interface_count": 2,
  "ip_count": 2,
  "new_address_count": 2,
  "existing_address_count": 0,
  "can_generate": true,
  "blockers": [],
  "groups": []
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "地址空间覆盖必须填写候选 ID 和地址空间 ID"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 选中候选不存在或无权访问 |
| `422` | `candidate_ids` 为空、地址空间覆盖键值非法或仅可用于待确认候选 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 从接口采集生成网段前缀（`POST /api/ipam/prefixes/generate-from-interfaces`）

### 1. 接口描述
- **功能说明**：根据当前接口采集候选批量创建网段前缀及其接口 IP 地址记录（自动推断网关与 VLAN），并重建受影响范围层级树，支持 `Idempotency-Key` 幂等控制。
- **鉴权与权限**：需具备 `prefix:create` 权限；校验选中候选及目标地址空间的 `prefix:create` 范围权限。
- **限额与约束**：`candidate_ids` 与 `all_pending=true` 互斥且必选其一；`vrf_overrides`/`address_space_overrides` 仅能用于本次选择的候选。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/prefixes/generate-from-interfaces`
- **请求头**：`Content-Type: application/json`；可选 `Idempotency-Key`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键 |
| `candidate_ids` | Body | 否 | `string[] \| null` | 指定生成的候选 ID 列表（与 `all_pending=true` 互斥） |
| `all_pending` | Body | 否 | `boolean` | 是否生成全部 `to_create` 候选，默认 `false` |
| `vrf_overrides` | Body | 否 | `object` | VRF 归属覆盖映射 `{ "<candidate_id>": "<vrf_id>" }`，默认 `{}` |
| `address_space_overrides` | Body | 否 | `object` | 地址空间覆盖映射 `{ "<candidate_id>": "<address_space_id>" }`，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定返回 `true` |
| `source` | `string` | 固定为 `interfaces` |
| `selected_count` | `integer` | 选中候选数 |
| `created_prefixes` | `integer` | 新建前缀数 |
| `updated_prefixes` | `integer` | 更新前缀数 |
| `existing_prefixes` | `integer` | 已存在前缀数 |
| `created_addresses` | `integer` | 新建接口 IP 数 |
| `existing_addresses` | `integer` | 已存在接口 IP 数 |
| `skipped_addresses` | `object[]` | 跳过的 IP 及原因列表 |
| `confirmed_vrf_scopes` | `integer` | 确认的 VRF 归属数 |
| `confirmed_address_spaces` | `integer` | 确认的地址空间归属数 |
| `defaulted_vrf_scopes` | `integer` | 默认回退的 VRF 归属数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/prefixes/generate-from-interfaces" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Idempotency-Key: gen-if-001" \
  -H "Content-Type: application/json" \
  -d '{"candidate_ids":["cand-01"],"all_pending":false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/prefixes/generate-from-interfaces",
    json_body={
        'candidate_ids': ["cand-01"],
        'all_pending': False,
    },
    headers={'Idempotency-Key': "gen-if-001"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "source": "interfaces",
  "selected_count": 1,
  "created_prefixes": 1,
  "updated_prefixes": 0,
  "existing_prefixes": 0,
  "created_addresses": 2,
  "existing_addresses": 0,
  "skipped_addresses": [],
  "confirmed_vrf_scopes": 0,
  "confirmed_address_spaces": 0,
  "defaulted_vrf_scopes": 0
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "candidate_ids 与 all_pending 不能同时提供"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 指定候选不存在或无权访问（`候选不存在或无权访问，请刷新预览`） |
| `409` | 存在未映射遗留前缀、前缀重叠、未确认地址空间或幂等键冲突 |
| `422` | `candidate_ids` 与 `all_pending` 冲突/全空，或覆盖映射指向未选中候选 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 审计 IPAM 范围完整性（`GET /api/ipam/audit/scope-integrity`）

### 1. 接口描述
- **功能说明**：检查授权前缀范围内是否存在前缀-IP、前缀-地址池、前缀-VIP 的地址空间错配，以及未映射遗留前缀与重复遗留 CIDR。
- **鉴权与权限**：需具备 `prefix:view` 权限；自动限制在用户授权的前缀范围内。
- **限额与约束**：只读治理审计接口。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/audit/scope-integrity`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `summary` | `object` | 各类异常数量汇总 |
| `prefix_ip_space_mismatches` | `object[]` | 前缀与 IP 地址空间不一致列表 |
| `prefix_pool_space_mismatches` | `object[]` | 前缀与地址池地址空间不一致列表 |
| `prefix_vip_space_mismatches` | `object[]` | 前缀与 VIP 地址空间不一致列表 |
| `unmapped_legacy_prefixes` | `object[]` | 尚未绑定显式地址空间的遗留前缀列表 |
| `duplicate_legacy_cidrs` | `object[]` | 遗留重复 CIDR 列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/audit/scope-integrity" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/audit/scope-integrity")
print(result)
```
- **成功响应示例**：
```json
{
  "summary": { "mismatch_count": 0, "unmapped_legacy_count": 0, "duplicate_legacy_count": 0 },
  "prefix_ip_space_mismatches": [],
  "prefix_pool_space_mismatches": [],
  "prefix_vip_space_mismatches": [],
  "unmapped_legacy_prefixes": [],
  "duplicate_legacy_cidrs": []
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Permission denied: prefix:view"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 批量导入/更新 IP 地址台账（`POST /api/ipam/addresses/batch-import`）

### 1. 接口描述
- **功能说明**：支持预演（`dry_run=true`）与正式落库两种模式，批量更新已有 IP 地址属性（信息点、部门、负责人、主机名、接口、MAC、备注）并可选自动新建缺失记录（`create_missing=true`）。
- **鉴权与权限**：需具备 `ip_address:update` 权限；若指定 `prefix_id` 校验目标前缀权限，否则逐行校验可见性与写权限。
- **限额与约束**：`rows` 长度 `1..2000`；`dry_run` 默认为 `true`（预演时不失效读缓存）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/addresses/batch-import`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `prefix_id` | Body | 否 | `string` | 限定目标网段前缀 ID，默认 `""`（跨网段自动匹配） |
| `create_missing` | Body | 否 | `boolean` | 是否允许自动新建不存在的 IP 记录，默认 `false` |
| `dry_run` | Body | 否 | `boolean` | 是否仅执行预检不落库，默认 `true` |
| `rows` | Body | 是 | `object[]` | 导入行数组（`1..2000` 条，每行含 `row_number`、`address`、`info_point`、`department`、`owner`、`hostname`、`interface_name`、`mac_address`、`description`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `dry_run` | `boolean` | 本次是否为预演模式 |
| `prefix_id` | `string` | 限定的目标前缀 ID |
| `create_missing` | `boolean` | 是否开启缺失新建 |
| `summary` | `object` | 逐行结果状态汇总计数 |
| `results` | `object[]` | 逐行执行结果（含 `row_number`、`address`、`status`、`prefix`、`message` 等） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/addresses/batch-import" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"prefix_id":"prefix-01","create_missing":false,"dry_run":true,"rows":[{"row_number":1,"address":"198.51.100.11","department":"基础架构部","owner":"alice"}]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/addresses/batch-import",
    json_body={
        'prefix_id': "prefix-01",
        'create_missing': False,
        'dry_run': True,
        'rows': [
            {
                'row_number': 1,
                'address': "198.51.100.11",
                'department': "基础架构部",
                'owner': "alice",
            },
        ],
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "dry_run": true,
  "prefix_id": "prefix-01",
  "create_missing": false,
  "summary": { "total": 1, "would_update": 1, "updated": 0, "created": 0, "failed": 0 },
  "results": [
    { "row_number": 1, "address": "198.51.100.11", "status": "would_update", "prefix": "198.51.100.0/24", "message": "" }
  ]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "目标网段未处于启用状态，无法执行批量导入"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 指定的 `prefix_id` 不存在（`Prefix not found`） |
| `422` | 行数超限（> 2000）、目标网段未启用或目标 CIDR 非法 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 检测 IP 与 MAC 地址冲突（`GET /api/ipam/conflicts`）

### 1. 接口描述
- **功能说明**：扫描授权网段前缀范围内的重复 IP 与重复 MAC 冲突，返回明细列表及冲突总数。
- **鉴权与权限**：需具备 `prefix:view` 权限；按用户授权前缀范围过滤。
- **限额与约束**：只读查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/conflicts`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ip_conflicts` | `object[]` | IP 冲突明细列表 |
| `mac_conflicts` | `object[]` | MAC 冲突明细列表 |
| `total_conflicts` | `integer` | 冲突总数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/conflicts" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/conflicts")
print(result)
```
- **成功响应示例**：
```json
{
  "ip_conflicts": [],
  "mac_conflicts": [],
  "total_conflicts": 0
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Permission denied: prefix:view"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 IPAM 发现对账报告（`GET /api/ipam/reconciliation`）

### 1. 接口描述
- **功能说明**：将当前 IPAM 已登记记录与最新 ARP/ND 观察、活动终端及接口地址快照进行实时对账，输出未登记终端、陈旧地址、信息不一致、未映射范围与采集不可用明细。
- **鉴权与权限**：需具备 `ip_address:view` 权限；按用户可见的租户/站点范围过滤。
- **限额与约束**：传 `page` 时仅对 `active_tab` 对应分类执行分页（`page_size` 范围 `1..100`、默认 `20`），其他分类数组置空。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/reconciliation`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `active_tab` | Query | 否 | `string` | 当前分页标签页，支持：`undocumented`、`stale`、`mismatched`、`never_observed`、`unscoped`、`unavailable`，默认 `""` |
| `q` | Query | 否 | `string` | 关键字过滤，默认 `""` |
| `page` | Query | 否 | `integer \| null` | 页码（`>= 1`） |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `undocumented_endpoints` | `object[]` | 已发现但未在 IPAM 登记的终端列表 |
| `stale_ip_addresses` | `object[]` | 当前完整 sweep 未再观察到的已登记地址列表 |
| `mismatched_endpoints` | `object[]` | MAC 等字段不一致的地址列表 |
| `never_observed` | `object[]` | 兼容保留字段（当前固定为空数组 `[]`） |
| `unscoped` | `object[]` | 归属范围待确认观察列表 |
| `unavailable` | `object[]` | 采集未覆盖或不可用条目列表 |
| `summary` | `object` | 对账摘要与覆盖完整性状态（含 `coverage_status`、`coverage_reason`、`total_undocumented`、`total_stale`、`total_mismatched` 等） |
| `result_total` | `integer \| null` | 分页模式下当前标签总条数 |
| `page` | `integer \| null` | 分页模式下当前页码 |
| `page_size` | `integer \| null` | 分页模式下每页条数 |
| `has_more` | `boolean \| null` | 分页模式下是否有下一页 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/reconciliation?active_tab=undocumented&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/reconciliation",
    params={'active_tab': "undocumented", 'page': 1, 'page_size': 20},
)
print(result)
```
- **成功响应示例**：
```json
{
  "undocumented_endpoints": [],
  "stale_ip_addresses": [],
  "mismatched_endpoints": [],
  "never_observed": [],
  "unscoped": [],
  "unavailable": [],
  "summary": {
    "ipam_address_record_count": 100,
    "total_undocumented": 0,
    "total_stale": 0,
    "total_mismatched": 0,
    "coverage_status": "complete"
  },
  "result_total": 0,
  "page": 1,
  "page_size": 20,
  "has_more": false
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Permission denied: ip_address:view"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询当前发现终端列表（`GET /api/ipam/endpoints`）

### 1. 接口描述
- **功能说明**：分页检索当前采集代次中发现的 IP/MAC 终端观察记录，支持按站点、VRF、来源设备、观察类型、证据状态、登记状态与终端类别过滤。
- **鉴权与权限**：需具备 `ip_address:view` 权限；若指定不可见的 `site_id`，返回 `404 Discovery evidence not found`。
- **限额与约束**：`page >= 1`、`page_size` 范围 `1..100`、默认 `20`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/endpoints`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按授权站点过滤，默认 `""` |
| `vrf_id` | Query | 否 | `string` | 按 VRF ID 过滤；传 `__unknown__` 查询未解析范围，默认 `""` |
| `device_id` | Query | 否 | `string` | 按来源设备 ID 过滤，默认 `""` |
| `q` | Query | 否 | `string` | 检索 IP、MAC、站点、VLAN、设备或端口，默认 `""` |
| `kind` | Query | 否 | `string` | 观察类型，枚举：`all`（默认）、`ip`、`mac` |
| `evidence_status` | Query | 否 | `string` | 证据状态，枚举：`""`（默认）、`recent`、`stale`、`scope_pending`、`conflict`、`unknown` |
| `registration_status` | Query | 否 | `string` | 登记状态，枚举：`""`（默认）、`registered`、`unregistered`、`scope_pending` |
| `network_scope` | Query | 否 | `string` | 网络口径，枚举：`all`（默认）、`business_vlan` |
| `endpoint_class` | Query | 否 | `string` | 终端分类，枚举：`all`（默认）、`terminal`、`infrastructure`、`access_host`、`candidate` |
| `page` | Query | 否 | `integer` | 页码（`>= 1`），默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 发现终端观察条目列表 |
| `total` | `integer` | 匹配总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `has_more` | `boolean` | 是否有下一页 |
| `summary` | `object` | 统计汇总 |
| `sites` | `object[]` | 可筛选站点选项 |
| `vrfs` | `object[]` | 可筛选 VRF 选项 |
| `devices` | `object[]` | 可筛选来源设备选项 |
| `network_scope` | `string` | 生效的网络口径 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/endpoints?kind=ip&registration_status=unregistered&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/endpoints",
    params={
        'kind': "ip",
        'registration_status': "unregistered",
        'page': 1,
        'page_size': 20,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    { "observation_id": "obs-01", "ip_address": "198.51.100.88", "mac_address": "00:11:22:33:44:88", "registration_status": "unregistered" }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "has_more": false,
  "summary": { "total": 1 },
  "sites": [],
  "vrfs": [],
  "devices": [],
  "network_scope": "all"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Discovery evidence not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 指定的 `site_id` 无权访问或不存在（`Discovery evidence not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询单条发现终端观察详情（`GET /api/ipam/endpoints/{observation_id}`）

### 1. 接口描述
- **功能说明**：获取指定发现观察 ID 的详情及全部来源证据观察记录。
- **鉴权与权限**：需具备 `ip_address:view` 权限；观察位于授权范围之外时返回 `404 Discovery evidence not found`。
- **限额与约束**：只读详情查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/endpoints/{observation_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `observation_id` | Path | 是 | `string` | 发现观察记录 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：发现终端详情对象（`object`，含观察主体字段、`source_evidence_count: integer` 与 `observations: object[]`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/endpoints/obs-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/endpoints/obs-01")
print(result)
```
- **成功响应示例**：
```json
{
  "observation_id": "obs-01",
  "ip_address": "198.51.100.88",
  "mac_address": "00:11:22:33:44:88",
  "source_evidence_count": 1,
  "observations": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Discovery evidence not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 发现观察不存在或超出授权范围（`Discovery evidence not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 将发现观察登记为 IPAM 地址（`POST /api/ipam/reconciliation/register`）

### 1. 接口描述
- **功能说明**：基于发现证据观察（`observation_id`）及乐观时间戳（`expected_observed_at`）将未登记的 IP 正式写入目标网段前缀，并保留来源断言关联。
- **鉴权与权限**：需具备 `ip_address:create` 权限；校验目标网段租户与当前写租户一致（跨租户返回 `403`）及 `ip_address:create` 站点范围权限。
- **限额与约束**：需显式设置 `confirmed_scope=true`，否则返回 `422 scope_confirmation_required`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/reconciliation/register`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `observation_id` | Body | 是 | `string` | 当前发现观察记录 ID |
| `subnet_id` | Body | 是 | `string` | 目标网段前缀 ID |
| `expected_observed_at` | Body | 是 | `string` | 观察记录时间戳（防并发覆盖校验） |
| `confirmed_scope` | Body | 否 | `boolean` | 显式确认归属范围，默认 `false`（必须传 `true`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定返回 `true` |
| `ipam_address_id` | `string` | 对应的 IPAM 地址记录 ID |
| `observation_id` | `string` | 发现观察记录 ID |
| `created` | `boolean` | 是否本次新创建 |
| `assertion_id` | `string` | 来源断言记录 ID |
| `scope` | `object` | 目标 IPAM 归属范围 |
| `source_scope` | `object` | 发现观察来源范围 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/reconciliation/register" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"observation_id":"obs-01","subnet_id":"prefix-01","expected_observed_at":"2026-12-20T06:00:00Z","confirmed_scope":true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/reconciliation/register",
    json_body={
        'observation_id': "obs-01",
        'subnet_id': "prefix-01",
        'expected_observed_at': "2026-12-20T06:00:00Z",
        'confirmed_scope': True,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "ipam_address_id": "ip-09",
  "observation_id": "obs-01",
  "created": true,
  "assertion_id": "asrt-01",
  "scope": { "tenant_id": "tenant-default", "site_id": "site-dc1" },
  "source_scope": { "device_id": "dev-core-01" }
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "scope_confirmation_required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `403` | 目标网段租户与当前授权租户不匹配（`Subnet tenant does not match the authorized tenant`） |
| `404` | 观察记录或目标网段不存在（`subnet_not_found`） |
| `409` | 非 IP 观察、基础设施地址不可按终端登记或观察范围冲突 |
| `422` | 未确认范围（`scope_confirmation_required`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 按发现观察校准 IPAM MAC 地址（`POST /api/ipam/reconciliation/calibrate`）

### 1. 接口描述
- **功能说明**：根据当前可安全校准的 ARP/ND 发现观察，覆盖更新既有 IPAM 地址记录的 MAC 地址。
- **鉴权与权限**：需具备 `ip_address:update` 权限；校验目标 IP 租户一致（否则 `403`）及 `ip_address:update` 站点范围权限。
- **限额与约束**：需显式设置 `confirmed=true`，否则返回 `422 mac_calibration_confirmation_required`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/reconciliation/calibrate`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `observation_id` | Body | 是 | `string` | 发现观察记录 ID |
| `ipam_address_id` | Body | 是 | `string` | 目标 IPAM 地址记录 ID |
| `expected_observed_at` | Body | 是 | `string` | 观察记录时间戳 |
| `expected_mac_address` | Body | 否 | `string` | 期望当前 IPAM MAC（防并发校验），默认 `""` |
| `confirmed` | Body | 否 | `boolean` | 显式确认校准标志，默认 `false`（必须传 `true`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定返回 `true` |
| `ipam_address_id` | `string` | IPAM 地址记录 ID |
| `observation_id` | `string` | 发现观察记录 ID |
| `previous_mac` | `string` | 校准前的 MAC 地址 |
| `mac` | `string` | 校准后的新 MAC 地址 |
| `observed_at` | `string` | 证据观察时间 |
| `scope` | `object` | 归属范围信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/reconciliation/calibrate" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"observation_id":"obs-02","ipam_address_id":"ip-01","expected_observed_at":"2026-12-20T06:00:00Z","expected_mac_address":"00:11:22:33:44:55","confirmed":true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/reconciliation/calibrate",
    json_body={
        'observation_id': "obs-02",
        'ipam_address_id': "ip-01",
        'expected_observed_at': "2026-12-20T06:00:00Z",
        'expected_mac_address': "00:11:22:33:44:55",
        'confirmed': True,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "ipam_address_id": "ip-01",
  "observation_id": "obs-02",
  "previous_mac": "00:11:22:33:44:55",
  "mac": "00:11:22:33:44:99",
  "observed_at": "2026-12-20T06:00:00Z",
  "scope": { "tenant_id": "tenant-default", "site_id": "site-dc1" }
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "mac_calibration_confirmation_required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `403` | 目标 IP 地址租户与当前授权租户不匹配（`IPAM address tenant does not match the authorized tenant`） |
| `404` | IPAM 地址或观察记录不存在（`ipam_address_not_found`） |
| `409` | 观察不具备安全校准条件（`observation_not_calibration_safe`）或范围不匹配 |
| `422` | 未确认校准（`mac_calibration_confirmation_required`）或 MAC 格式非法 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 FHRP/Anycast 组列表（`GET /api/ipam/fhrp/groups`）

### 1. 接口描述
- **功能说明**：分页查询当前用户可见地址空间内的 HSRP/VRRP/Anycast 高可用组列表。
- **鉴权与权限**：需具备 `prefix:view` 权限；按用户可见地址空间集合过滤。
- **限额与约束**：`q` 最大长度 `200`；`page >= 1`、`page_size` 范围 `1..100`、默认 `20`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/fhrp/groups`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 关键字过滤，最大长度 `200`，默认 `""` |
| `address_space_id` | Query | 否 | `string \| null` | 按地址空间 ID 过滤 |
| `page` | Query | 否 | `integer` | 页码（`>= 1`），默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**（`IPAMFHRPGroupListResponse`）：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | FHRP 组摘要数组（含 `id`、`security_tenant_id`、`address_space_id`、`address_space_name`、`group_type`、`protocol`、`group_id`、`address_family`、`display_name`、`status`、`revision`、`created_at`、`updated_at`） |
| `total` | `integer` | 总条数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/fhrp/groups?page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/fhrp/groups", params={'page': 1, 'page_size': 20})
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "fhrp-01",
      "security_tenant_id": "tenant-default",
      "address_space_id": "space-global-default",
      "address_space_name": "Global",
      "group_type": "fhrp",
      "protocol": "vrrp",
      "group_id": "100",
      "address_family": 4,
      "display_name": "核心网关VRRP100",
      "status": "active",
      "revision": 1,
      "created_at": "2026-12-20T06:00:00Z",
      "updated_at": "2026-12-20T06:00:00Z"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "total_pages": 1
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Permission denied: prefix:view"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询单个 FHRP/Anycast 组详情（`GET /api/ipam/fhrp/groups/{group_id}`）

### 1. 接口描述
- **功能说明**：获取指定 FHRP/Anycast 组的基础信息及其授权可见的成员设备接口列表（`members`）与关联 VIP 列表（`vips`）。
- **鉴权与权限**：需具备 `prefix:view` 权限及该组所属地址空间的 `prefix:view` 范围权限；成员与 VIP 按站点查看权限逐项裁剪。
- **限额与约束**：只读详情查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/fhrp/groups/{group_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | FHRP/Anycast 组记录 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**（`IPAMFHRPGroupResponse`）：在 `IPAMFHRPGroupListResponse` 单项字段基础上额外返回：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `members` | `object[]` | 成员数组（含 `id`、`group_id`、`device_id`、`device_name`、`interface_id`、`interface_name`、`normalized_interface_name`、`role`、`priority`、`status`、`revision`、`created_at`、`updated_at`） |
| `vips` | `object[]` | 关联 VIP 数组（含 `vip_id`、`address`、`vip_type`、`status`、`address_space_id`、`tenant_id`、`prefix_id`、`revision`、`linked_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/fhrp/groups/fhrp-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/fhrp/groups/fhrp-01")
print(result)
```
- **成功响应示例**：
```json
{
  "id": "fhrp-01",
  "security_tenant_id": "tenant-default",
  "address_space_id": "space-global-default",
  "address_space_name": "Global",
  "group_type": "fhrp",
  "protocol": "vrrp",
  "group_id": "100",
  "address_family": 4,
  "display_name": "核心网关VRRP100",
  "status": "active",
  "revision": 1,
  "created_at": "2026-12-20T06:00:00Z",
  "updated_at": "2026-12-20T06:00:00Z",
  "members": [],
  "vips": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "FHRP group not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | FHRP 组不存在或跨租户（`FHRP group not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 FHRP/Anycast 组（`POST /api/ipam/fhrp/groups`）

### 1. 接口描述
- **功能说明**：在指定地址空间内创建 HSRP、VRRP 或 Anycast 逻辑组，支持 `Idempotency-Key` 幂等控制。
- **鉴权与权限**：需具备 `prefix:create` 权限及目标 `address_space_id` 的 `prefix:create` 范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；`group_type="fhrp"` 必须配 `hsrp` 或 `vrrp`，`group_type="anycast"` 必须配 `anycast`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/fhrp/groups`
- **请求头**：`Content-Type: application/json`；可选 `Idempotency-Key`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键 |
| `address_space_id` | Body | 是 | `string` | 所属地址空间 ID（非空） |
| `group_type` | Body | 是 | `string` | 组类型，枚举：`fhrp`、`anycast` |
| `protocol` | Body | 是 | `string` | 协议，枚举：`hsrp`、`vrrp`、`anycast` |
| `group_id` | Body | 是 | `string` | 设备侧组号/标识，长度 `1..100` |
| `address_family` | Body | 是 | `integer` | 地址族，枚举：`4`、`6` |
| `display_name` | Body | 否 | `string` | 展示名称，最大长度 `200`，默认 `""` |
| `status` | Body | 否 | `string` | 状态，枚举：`active`（默认）、`disabled` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的 `IPAMFHRPGroupResponse` 对象（同 `GET /api/ipam/fhrp/groups/{group_id}`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/fhrp/groups" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Idempotency-Key: fhrp-create-001" \
  -H "Content-Type: application/json" \
  -d '{"address_space_id":"space-global-default","group_type":"fhrp","protocol":"vrrp","group_id":"100","address_family":4,"display_name":"核心网关VRRP100"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/fhrp/groups",
    json_body={
        'address_space_id': "space-global-default",
        'group_type': "fhrp",
        'protocol': "vrrp",
        'group_id': "100",
        'address_family': 4,
        'display_name': "核心网关VRRP100",
    },
    headers={'Idempotency-Key': "fhrp-create-001"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "fhrp-01",
  "security_tenant_id": "tenant-default",
  "address_space_id": "space-global-default",
  "address_space_name": "Global",
  "group_type": "fhrp",
  "protocol": "vrrp",
  "group_id": "100",
  "address_family": 4,
  "display_name": "核心网关VRRP100",
  "status": "active",
  "revision": 1,
  "created_at": "2026-12-20T06:00:00Z",
  "updated_at": "2026-12-20T06:00:00Z",
  "members": [],
  "vips": []
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [{ "loc": ["body"], "msg": "Value error, FHRP groups require the HSRP or VRRP protocol" }]
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `409` | 同地址空间下组标识已存在（`FHRP group identity already exists`）或幂等键冲突 |
| `422` | `group_type` 与 `protocol` 组合非法或 `address_family` 非 `4`/`6` |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新 FHRP/Anycast 组（`PUT /api/ipam/fhrp/groups/{group_id}`）

### 1. 接口描述
- **功能说明**：按乐观锁版本更新 FHRP/Anycast 组的类型、协议、组号、地址族、名称或状态，支持 `Idempotency-Key` 幂等控制与删除后重放。
- **鉴权与权限**：需具备 `prefix:update` 权限及目标组所属地址空间的 `prefix:update` 范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；除 `expected_revision` 外至少传一个非 `null` 更新字段，且不得显式传 `null`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/ipam/fhrp/groups/{group_id}`
- **请求头**：`Content-Type: application/json`；可选 `Idempotency-Key`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | FHRP/Anycast 组记录 ID |
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键 |
| `expected_revision` | Body | 是 | `integer` | 期望乐观锁版本号（严格整数 `>= 1`） |
| `group_type` | Body | 否 | `string \| null` | 组类型，枚举：`fhrp`、`anycast` |
| `protocol` | Body | 否 | `string \| null` | 协议，枚举：`hsrp`、`vrrp`、`anycast` |
| `group_id` | Body | 否 | `string \| null` | 设备侧组号/标识，长度 `1..100` |
| `address_family` | Body | 否 | `integer \| null` | 地址族，枚举：`4`、`6` |
| `display_name` | Body | 否 | `string \| null` | 展示名称，最大长度 `200` |
| `status` | Body | 否 | `string \| null` | 状态，枚举：`active`、`disabled` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的 `IPAMFHRPGroupResponse` 对象（同 `GET /api/ipam/fhrp/groups/{group_id}`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/ipam/fhrp/groups/fhrp-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"expected_revision":1,"display_name":"核心接入VRRP100"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/ipam/fhrp/groups/fhrp-01",
    json_body={'expected_revision': 1, 'display_name': "核心接入VRRP100"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "fhrp-01",
  "security_tenant_id": "tenant-default",
  "address_space_id": "space-global-default",
  "address_space_name": "Global",
  "group_type": "fhrp",
  "protocol": "vrrp",
  "group_id": "100",
  "address_family": 4,
  "display_name": "核心接入VRRP100",
  "status": "active",
  "revision": 2,
  "created_at": "2026-12-20T06:00:00Z",
  "updated_at": "2026-12-20T06:10:00Z",
  "members": [],
  "vips": []
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "FHRP group revision is stale; refresh and retry"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | FHRP 组不存在（`FHRP group not found`） |
| `409` | 版本过期或组标识冲突 |
| `422` | 无有效更新字段、字段显式为 `null` 或 `group_type`/`protocol` 不兼容 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除 FHRP/Anycast 组（`DELETE /api/ipam/fhrp/groups/{group_id}`）

### 1. 接口描述
- **功能说明**：按乐观锁版本删除指定 FHRP/Anycast 组，支持 `Idempotency-Key` 幂等重放。
- **鉴权与权限**：需具备 `prefix:delete` 权限及所属地址空间的 `prefix:delete` 范围权限。
- **限额与约束**：组内仍有成员或关联 VIP 时拒绝删除（`409`）。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ipam/fhrp/groups/{group_id}`
- **请求头**：可选 `Idempotency-Key`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | FHRP/Anycast 组记录 ID |
| `expected_revision` | Query | 是 | `integer` | 期望乐观锁版本号（`>= 1`） |
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定返回 `true` |
| `id` | `string` | 已删除的组 ID |
| `revision` | `integer` | 删除前的版本号 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/ipam/fhrp/groups/fhrp-01?expected_revision=2" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/ipam/fhrp/groups/fhrp-01", params={'expected_revision': 2})
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "id": "fhrp-01",
  "revision": 2
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Cannot delete an FHRP group while members or VIP links remain"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | FHRP 组不存在（`FHRP group not found`） |
| `409` | 组内仍存在成员或 VIP 绑定，或 `expected_revision` 过期 |
| `422` | `expected_revision` 非正整数 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 添加 FHRP/Anycast 组成员（`POST /api/ipam/fhrp/groups/{group_id}/members`）

### 1. 接口描述
- **功能说明**：将指定设备的接口作为成员加入 FHRP/Anycast 组（支持角色与优先级配置），支持 `Idempotency-Key` 幂等控制。
- **鉴权与权限**：需具备 `prefix:create` 权限；校验目标组地址空间与成员设备租户/站点的 `prefix:create` 范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；`priority` 范围 `0..255`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/fhrp/groups/{group_id}/members`
- **请求头**：`Content-Type: application/json`；可选 `Idempotency-Key`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | FHRP/Anycast 组记录 ID |
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键 |
| `expected_revision` | Body | 是 | `integer` | 期望组乐观锁版本号（严格整数 `>= 1`） |
| `device_id` | Body | 是 | `string` | 成员设备 ID（非空） |
| `interface_name` | Body | 是 | `string` | 成员接口名称，长度 `1..200` |
| `interface_id` | Body | 否 | `string \| null` | 成员接口 ID（传值时非空） |
| `role` | Body | 否 | `string \| null` | 成员角色，最大长度 `80` |
| `priority` | Body | 否 | `integer \| null` | 优先级，范围 `0..255` |
| `status` | Body | 否 | `string` | 状态，枚举：`active`（默认）、`disabled` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的组成员对象（`object`，含 `id`、`group_id`、`device_id`、`interface_name`、`role`、`priority`、`status`、`revision` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/fhrp/groups/fhrp-01/members" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"expected_revision":1,"device_id":"dev-core-01","interface_name":"Vlanif100","role":"master","priority":120}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/fhrp/groups/fhrp-01/members",
    json_body={
        'expected_revision': 1,
        'device_id': "dev-core-01",
        'interface_name': "Vlanif100",
        'role': "master",
        'priority': 120,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "fhrpm-01",
  "group_id": "fhrp-01",
  "device_id": "dev-core-01",
  "interface_name": "Vlanif100",
  "role": "master",
  "priority": 120,
  "status": "active",
  "revision": 1
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Device not found in this security tenant"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | FHRP 组不存在，或设备不属于当前安全租户 |
| `409` | 组版本过期、成员重复或参数校验冲突 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 移除 FHRP/Anycast 组成员（`DELETE /api/ipam/fhrp/groups/{group_id}/members/{member_id}`）

### 1. 接口描述
- **功能说明**：按组乐观锁版本从 FHRP/Anycast 组中移除指定成员接口，支持 `Idempotency-Key` 幂等控制。
- **鉴权与权限**：需具备 `prefix:delete` 权限；校验目标组地址空间及成员设备站点的 `prefix:delete` 范围权限。
- **限额与约束**：`expected_revision` 为必选正整数查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ipam/fhrp/groups/{group_id}/members/{member_id}`
- **请求头**：可选 `Idempotency-Key`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | FHRP/Anycast 组记录 ID |
| `member_id` | Path | 是 | `string` | 成员记录 ID |
| `expected_revision` | Query | 是 | `integer` | 期望组乐观锁版本号（`>= 1`） |
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定返回 `true` |
| `id` | `string` | 已移除的成员 ID |
| `group_revision` | `integer` | 更新后的组版本号 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/ipam/fhrp/groups/fhrp-01/members/fhrpm-01?expected_revision=2" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete(
    "/api/ipam/fhrp/groups/fhrp-01/members/fhrpm-01",
    params={'expected_revision': 2},
)
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "id": "fhrpm-01",
  "group_revision": 3
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "FHRP member not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | FHRP 组或成员不存在（`FHRP member not found`） |
| `409` | 组版本过期 |
| `422` | `expected_revision` 非正整数 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 为 FHRP/Anycast 组绑定 VIP（`POST /api/ipam/fhrp/groups/{group_id}/vips`）

### 1. 接口描述
- **功能说明**：将一个正式 IPAM VIP 绑定至指定 FHRP/Anycast 组，支持 `Idempotency-Key` 幂等控制。
- **鉴权与权限**：需具备 `prefix:create` 权限；校验组地址空间、VIP 租户/地址空间/站点权限，且要求 VIP 与组位于同一地址空间。
- **限额与约束**：严格字段校验（`extra="forbid"`）；Anycast 组最多绑定一个正式 VIP；同一 VIP 只能绑定至一个组。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/fhrp/groups/{group_id}/vips`
- **请求头**：`Content-Type: application/json`；可选 `Idempotency-Key`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | FHRP/Anycast 组记录 ID |
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键 |
| `expected_revision` | Body | 是 | `integer` | 期望组乐观锁版本号（严格整数 `>= 1`） |
| `vip_id` | Body | 是 | `string` | 待绑定的 VIP 记录 ID（非空） |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：VIP 绑定关系结果对象（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/fhrp/groups/fhrp-01/vips" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"expected_revision":2,"vip_id":"vip-01"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/fhrp/groups/fhrp-01/vips",
    json_body={'expected_revision': 2, 'vip_id': "vip-01"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "group_id": "fhrp-01",
  "vip_id": "vip-01",
  "group_revision": 3
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "VIP and FHRP group must use the same address space"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | FHRP 组或 VIP 不存在（`VIP not found in this security tenant`） |
| `409` | VIP 与组不在同一地址空间、VIP 已绑定其他组、Anycast 超限或组版本过期 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 解除 FHRP/Anycast 组与 VIP 绑定（`DELETE /api/ipam/fhrp/groups/{group_id}/vips/{vip_id}`）

### 1. 接口描述
- **功能说明**：按组乐观锁版本解除指定 VIP 与 FHRP/Anycast 组的关联关系，支持 `Idempotency-Key` 幂等控制。
- **鉴权与权限**：需具备 `prefix:delete` 权限；校验组地址空间与 VIP 所属范围的 `prefix:delete` 权限。
- **限额与约束**：`expected_revision` 为必选正整数查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ipam/fhrp/groups/{group_id}/vips/{vip_id}`
- **请求头**：可选 `Idempotency-Key`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | FHRP/Anycast 组记录 ID |
| `vip_id` | Path | 是 | `string` | VIP 记录 ID |
| `expected_revision` | Query | 是 | `integer` | 期望组乐观锁版本号（`>= 1`） |
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定返回 `true` |
| `group_id` | `string` | FHRP/Anycast 组 ID |
| `vip_id` | `string` | 已解绑的 VIP ID |
| `group_revision` | `integer` | 更新后的组版本号 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/ipam/fhrp/groups/fhrp-01/vips/vip-01?expected_revision=3" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete(
    "/api/ipam/fhrp/groups/fhrp-01/vips/vip-01",
    params={'expected_revision': 3},
)
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "group_id": "fhrp-01",
  "vip_id": "vip-01",
  "group_revision": 4
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "FHRP VIP relationship not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | FHRP 组、VIP 或二者绑定关系不存在（`FHRP VIP relationship not found`） |
| `409` | 组版本过期 |
| `422` | `expected_revision` 非正整数 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 FHRP 组当前采集观测状态（`GET /api/ipam/fhrp/groups/{group_id}/current`）

### 1. 接口描述
- **功能说明**：查询指定 HSRP/VRRP 组各可见成员设备接口上最新采集到的协议运行态观测与采集状态（若成员为空或协议为 `anycast` 则返回空数组）。
- **鉴权与权限**：需具备 `prefix:view` 权限；按组所属地址空间及成员站点权限过滤，若观测落在无权查看的其他地址空间则脱敏清空空间字段。
- **限额与约束**：只读实时观测投影查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/fhrp/groups/{group_id}/current`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | FHRP 组记录 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 当前 FHRP 观测行列表（含 `group_scope_status`：`resolved`、`scope_pending`、`scope_mismatch`） |
| `collection_states` | `object[]` | 各成员设备的协议采集状态列表（含 `device_id`、`device_name`、`protocol`、`latest_attempt_generation`、`last_success_generation`、`current_row_count`、`latest_status`、`last_attempt_at`、`last_completed_at`、`last_success_at`、`last_error_code`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/fhrp/groups/fhrp-01/current" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/fhrp/groups/fhrp-01/current")
print(result)
```
- **成功响应示例**：
```json
{
  "items": [],
  "collection_states": [
    {
      "device_id": "dev-core-01",
      "device_name": "core-sw-01",
      "protocol": "vrrp",
      "latest_attempt_generation": 3,
      "last_success_generation": 3,
      "current_row_count": 1,
      "latest_status": "success",
      "last_attempt_at": "2026-12-20T06:00:00Z",
      "last_completed_at": "2026-12-20T06:00:05Z",
      "last_success_at": "2026-12-20T06:00:05Z",
      "last_error_code": ""
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "FHRP group not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | FHRP 组不存在（`FHRP group not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 VLAN 分组列表（`GET /api/ipam/vlan-groups`）

### 1. 接口描述
- **功能说明**：查询当前安全租户下的 VLAN 分组（VLAN Group）列表，支持按 `scope_id`（如站点 ID）过滤。
- **鉴权与权限**：需具备 `prefix:view` 权限；按租户隔离。
- **限额与约束**：只读查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/vlan-groups`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `scope_id` | Query | 否 | `string` | 作用域 ID（如站点 ID）过滤，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | VLAN 分组数组（含 `id`、`name`、`slug`、`scope_type`、`scope_id`、`min_vid`、`max_vid`、`description`、`tenant_id`、`created_at`、`updated_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/vlan-groups?scope_id=site-dc1" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/vlan-groups", params={'scope_id': "site-dc1"})
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "vlg-01",
      "name": "DC1-Prod-VLANs",
      "slug": "dc1-prod-vlans",
      "scope_type": "site",
      "scope_id": "site-dc1",
      "min_vid": 100,
      "max_vid": 500,
      "description": "生产区 VLAN 号段",
      "tenant_id": "tenant-default",
      "created_at": "2026-12-20T06:00:00Z",
      "updated_at": "2026-12-20T06:00:00Z"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Permission denied: prefix:view"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 VLAN 分组（`POST /api/ipam/vlan-groups`）

### 1. 接口描述
- **功能说明**：创建一个 VLAN 分组及允许的 VID 范围（`min_vid..max_vid`），可选绑定到指定站点。
- **鉴权与权限**：需具备 `prefix:create` 权限；当 `scope_type="site"` 且提供 `scope_id` 时校验该站点的 `prefix:create` 资源范围权限。
- **限额与约束**：`min_vid` 与 `max_vid` 均须在 `1..4094` 范围内且满足 `min_vid <= max_vid`；`scope_type` 仅支持 `""` 或 `"site"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/vlan-groups`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | VLAN 分组名称，长度 `1..128` |
| `scope_type` | Body | 否 | `string` | 作用域类型（`""` 或 `"site"`），最大长度 `32`，默认 `""` |
| `scope_id` | Body | 否 | `string` | 作用域 ID（`scope_type="site"` 时必填），最大长度 `128`，默认 `""` |
| `min_vid` | Body | 否 | `integer` | 最小 VLAN ID，范围 `1..4094`，默认 `1` |
| `max_vid` | Body | 否 | `integer` | 最大 VLAN ID，范围 `1..4094`，默认 `4094` |
| `description` | Body | 否 | `string` | 描述，最大长度 `500`，默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的 VLAN 分组对象（字段同 `GET /api/ipam/vlan-groups` 列表项）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/vlan-groups" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name":"DC1-Prod-VLANs","scope_type":"site","scope_id":"site-dc1","min_vid":100,"max_vid":500}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/vlan-groups",
    json_body={
        'name': "DC1-Prod-VLANs",
        'scope_type': "site",
        'scope_id': "site-dc1",
        'min_vid': 100,
        'max_vid': 500,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "vlg-01",
  "name": "DC1-Prod-VLANs",
  "slug": "dc1-prod-vlans",
  "scope_type": "site",
  "scope_id": "site-dc1",
  "min_vid": 100,
  "max_vid": 500,
  "description": "",
  "tenant_id": "tenant-default",
  "created_at": "2026-12-20T06:00:00Z",
  "updated_at": "2026-12-20T06:00:00Z"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "VID range must satisfy 1 <= min_vid <= max_vid <= 4094"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `409` | 名称重复、VID 范围非法、`scope_type` 非法或指定站点不存在于当前租户 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 将 VLAN 分配至 VLAN 分组（`POST /api/ipam/vlan-groups/{group_id}/vlans/{vlan_pk}`）

### 1. 接口描述
- **功能说明**：将指定的 VLAN 记录归入目标 VLAN 分组，服务端校验 VLAN ID 是否处于分组 VID 区间及站点作用域一致性。
- **鉴权与权限**：需具备 `prefix:update` 权限；按当前写租户隔离。
- **限额与约束**：无请求体。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/vlan-groups/{group_id}/vlans/{vlan_pk}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | VLAN 分组 ID |
| `vlan_pk` | Path | 是 | `string` | VLAN 记录主键 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的 VLAN 记录对象（`object`，含 `id`、`vlan_id`、`name`、`site_id`、`status`、`tenant_id`、`vlan_group_id`、`discovery_source`、`first_discovered_at`、`last_discovered_at`、`discovery_run_id`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/vlan-groups/vlg-01/vlans/vlan-pk-100" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/ipam/vlan-groups/vlg-01/vlans/vlan-pk-100")
print(result)
```
- **成功响应示例**：
```json
{
  "id": "vlan-pk-100",
  "vlan_id": 100,
  "name": "PROD-APP",
  "site_id": "site-dc1",
  "status": "active",
  "tenant_id": "tenant-default",
  "vlan_group_id": "vlg-01"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "VLAN not found: vlan-pk-100"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | VLAN 记录不存在 |
| `409` | VLAN 分组不存在、VLAN ID 超出分组区间或站点作用域不匹配 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除 VLAN 分组（`DELETE /api/ipam/vlan-groups/{group_id}`）

### 1. 接口描述
- **功能说明**：删除当前安全租户下的指定 VLAN 分组。
- **鉴权与权限**：需具备 `prefix:delete` 权限；按租户隔离。
- **限额与约束**：无查询参数与请求体。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ipam/vlan-groups/{group_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | VLAN 分组 ID |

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
curl -sS -X DELETE "https://<nexora-host>/api/ipam/vlan-groups/vlg-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/ipam/vlan-groups/vlg-01")
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "VLAN Group not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | VLAN 分组不存在（`VLAN Group not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询路由目标（Route Targets）列表（`GET /api/ipam/route-targets`）

### 1. 接口描述
- **功能说明**：查询当前安全租户下已定义的 BGP/EVPN Route Target 列表。
- **鉴权与权限**：需具备 `prefix:view` 权限；按租户隔离。
- **限额与约束**：只读查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/route-targets`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | Route Target 对象数组（含 `id`、`name`、`description`、`tenant_id`、`created_at`、`updated_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/route-targets" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/route-targets")
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "rt-01",
      "name": "65001:100",
      "description": "Prod VRF RT",
      "tenant_id": "tenant-default",
      "created_at": "2026-12-20T06:00:00Z",
      "updated_at": "2026-12-20T06:00:00Z"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Permission denied: prefix:view"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建路由目标（Route Target）（`POST /api/ipam/route-targets`）

### 1. 接口描述
- **功能说明**：在当前安全租户下创建一条 Route Target 记录（须符合 `ASN:nn` 或 `IP:nn` 格式）。
- **鉴权与权限**：需具备 `prefix:create` 权限；按租户隔离。
- **限额与约束**：`name` 长度 `3..64`，须匹配正则 `^[A-Za-z0-9._-]+:[0-9]+$`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/route-targets`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | Route Target 标识（如 `65001:100`），长度 `3..64` |
| `description` | Body | 否 | `string` | 描述，最大长度 `500`，默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的 Route Target 对象（字段同 `GET /api/ipam/route-targets` 列表项）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/route-targets" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name":"65001:100","description":"Prod VRF RT"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/route-targets",
    json_body={'name': "65001:100", 'description': "Prod VRF RT"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "rt-01",
  "name": "65001:100",
  "description": "Prod VRF RT",
  "tenant_id": "tenant-default",
  "created_at": "2026-12-20T06:00:00Z",
  "updated_at": "2026-12-20T06:00:00Z"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Route Target 65001:100 already exists"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `409` | 格式非法或同租户下 Route Target 已存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除路由目标（Route Target）（`DELETE /api/ipam/route-targets/{rt_id}`）

### 1. 接口描述
- **功能说明**：删除当前安全租户下的指定 Route Target 记录。
- **鉴权与权限**：需具备 `prefix:delete` 权限；按租户隔离。
- **限额与约束**：无请求体。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ipam/route-targets/{rt_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rt_id` | Path | 是 | `string` | Route Target 记录 ID |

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
curl -sS -X DELETE "https://<nexora-host>/api/ipam/route-targets/rt-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/ipam/route-targets/rt-01")
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Route Target not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | Route Target 不存在（`Route Target not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 VRF 的 Route Targets（`GET /api/ipam/vrfs/{vrf_id}/route-targets`）

### 1. 接口描述
- **功能说明**：查询指定 VRF 当前绑定的 import 与 export Route Target 集合。
- **鉴权与权限**：需具备 `prefix:view` 权限；按租户隔离。
- **限额与约束**：只读查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/vrfs/{vrf_id}/route-targets`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vrf_id` | Path | 是 | `string` | VRF 记录 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `vrf_id` | `string` | VRF ID |
| `vrf_name` | `string` | VRF 名称 |
| `import_targets` | `object[]` | Import Route Target 对象列表 |
| `export_targets` | `object[]` | Export Route Target 对象列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/vrfs/vrf-prod-a/route-targets" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/vrfs/vrf-prod-a/route-targets")
print(result)
```
- **成功响应示例**：
```json
{
  "vrf_id": "vrf-prod-a",
  "vrf_name": "PROD-A",
  "import_targets": [{ "id": "rt-01", "name": "65001:100" }],
  "export_targets": [{ "id": "rt-01", "name": "65001:100" }]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "VRF not found: vrf-prod-a"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | VRF 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 全量设置 VRF 的 Route Targets（`PUT /api/ipam/vrfs/{vrf_id}/route-targets`）

### 1. 接口描述
- **功能说明**：全量替换指定 VRF 的 import 与 export Route Target 绑定集合。
- **鉴权与权限**：需具备 `prefix:update` 权限；校验所有 RT ID 必须属于当前写租户。
- **限额与约束**：传空数组表示清空对应方向的 Route Target 绑定。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/ipam/vrfs/{vrf_id}/route-targets`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vrf_id` | Path | 是 | `string` | VRF 记录 ID |
| `import_target_ids` | Body | 否 | `string[]` | Import Route Target ID 列表，默认 `[]` |
| `export_target_ids` | Body | 否 | `string[]` | Export Route Target ID 列表，默认 `[]` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的 VRF Route Targets 对象（`vrf_id`、`vrf_name`、`import_targets`、`export_targets`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/ipam/vrfs/vrf-prod-a/route-targets" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"import_target_ids":["rt-01"],"export_target_ids":["rt-01"]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/ipam/vrfs/vrf-prod-a/route-targets",
    json_body={
        'import_target_ids': ["rt-01"],
        'export_target_ids': ["rt-01"],
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "vrf_id": "vrf-prod-a",
  "vrf_name": "PROD-A",
  "import_targets": [{ "id": "rt-01", "name": "65001:100" }],
  "export_targets": [{ "id": "rt-01", "name": "65001:100" }]
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "One or more Route Targets do not exist in this security tenant"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | VRF 不存在 |
| `409` | 任一 Route Target ID 不存在于当前安全租户 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 RIR 列表（`GET /api/ipam/rirs`）

### 1. 接口描述
- **功能说明**：查询当前安全租户下的区域互联网注册管理机构（RIR，如 APNIC、RIPE、RFC1918 等）列表。
- **鉴权与权限**：需具备 `prefix:view` 权限；按租户隔离。
- **限额与约束**：只读查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/rirs`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | RIR 对象数组（含 `id`、`name`、`slug`、`is_private`、`description`、`tenant_id`、`created_at`、`updated_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/rirs" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/rirs")
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "rir-01",
      "name": "RFC-1918",
      "slug": "rfc-1918",
      "is_private": true,
      "description": "私有地址空间",
      "tenant_id": "tenant-default",
      "created_at": "2026-12-20T06:00:00Z",
      "updated_at": "2026-12-20T06:00:00Z"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Permission denied: prefix:view"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 RIR（`POST /api/ipam/rirs`）

### 1. 接口描述
- **功能说明**：在当前安全租户下创建一个新的 RIR 记录。
- **鉴权与权限**：需具备 `prefix:create` 权限；按租户隔离。
- **限额与约束**：同租户下 `name` 唯一。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/rirs`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | RIR 名称，长度 `1..128` |
| `is_private` | Body | 否 | `boolean` | 是否为私有地址注册域，默认 `false` |
| `description` | Body | 否 | `string` | 描述，最大长度 `500`，默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的 RIR 对象（字段同 `GET /api/ipam/rirs` 列表项）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/rirs" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name":"RFC-5737","is_private":true,"description":"文档示例网段"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/rirs",
    json_body={'name': "RFC-5737", 'is_private': True, 'description': "文档示例网段"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "rir-02",
  "name": "RFC-5737",
  "slug": "rfc-5737",
  "is_private": true,
  "description": "文档示例网段",
  "tenant_id": "tenant-default",
  "created_at": "2026-12-20T06:00:00Z",
  "updated_at": "2026-12-20T06:00:00Z"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "RIR RFC-5737 already exists"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `409` | 同租户下 RIR 名称已存在或为空 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除 RIR（`DELETE /api/ipam/rirs/{rir_id}`）

### 1. 接口描述
- **功能说明**：删除当前安全租户下的指定 RIR 记录。
- **鉴权与权限**：需具备 `prefix:delete` 权限；按租户隔离。
- **限额与约束**：若仍有 Aggregate 或 ASN 引用该 RIR，拒绝删除（`409`）。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ipam/rirs/{rir_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rir_id` | Path | 是 | `string` | RIR 记录 ID |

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
curl -sS -X DELETE "https://<nexora-host>/api/ipam/rirs/rir-02" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/ipam/rirs/rir-02")
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Cannot delete RIR while Aggregates reference it"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | RIR 不存在（`RIR not found`） |
| `409` | 仍有 Aggregate 或 ASN 引用该 RIR |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 Aggregate 汇总前缀列表（`GET /api/ipam/aggregates`）

### 1. 接口描述
- **功能说明**：查询当前安全租户下的顶级汇总前缀（Aggregate）列表及其子前缀计数，支持按 `rir_id` 过滤。
- **鉴权与权限**：需具备 `prefix:view` 权限；按租户隔离。
- **限额与约束**：只读查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/aggregates`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rir_id` | Query | 否 | `string` | 按 RIR ID 过滤，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | Aggregate 对象数组（含 `id`、`prefix`、`ip_version`、`rir_id`、`rir_name`、`date_added`、`description`、`tenant_id`、`child_prefix_count`、`created_at`、`updated_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/aggregates?rir_id=rir-02" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/aggregates", params={'rir_id': "rir-02"})
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "agg-01",
      "prefix": "198.51.100.0/24",
      "ip_version": 4,
      "rir_id": "rir-02",
      "rir_name": "RFC-5737",
      "date_added": "2026-12-20",
      "description": "测试汇总段",
      "tenant_id": "tenant-default",
      "child_prefix_count": 2,
      "created_at": "2026-12-20T06:00:00Z",
      "updated_at": "2026-12-20T06:00:00Z"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Permission denied: prefix:view"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 Aggregate 汇总前缀（`POST /api/ipam/aggregates`）

### 1. 接口描述
- **功能说明**：在指定 RIR 下创建一个不重叠的顶级汇总前缀（Aggregate）。
- **鉴权与权限**：需具备 `prefix:create` 权限；按租户隔离并校验 `rir_id` 归属当前租户。
- **限额与约束**：禁止与同租户已有 Aggregate 网段重叠。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/aggregates`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `prefix` | Body | 是 | `string` | Aggregate CIDR（如 `198.51.100.0/24`），长度 `3..64` |
| `rir_id` | Body | 是 | `string` | 所属 RIR ID，长度 `1..128` |
| `date_added` | Body | 否 | `string` | 分配/录入日期，最大长度 `32`，默认 `""` |
| `description` | Body | 否 | `string` | 描述，最大长度 `500`，默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的 Aggregate 对象（`id`、`prefix`、`ip_version`、`rir_id`、`rir_name`、`date_added`、`description`、`tenant_id`、`created_at`、`updated_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/aggregates" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"prefix":"198.51.100.0/24","rir_id":"rir-02","date_added":"2026-12-20","description":"测试汇总段"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/aggregates",
    json_body={
        'prefix': "198.51.100.0/24",
        'rir_id': "rir-02",
        'date_added': "2026-12-20",
        'description': "测试汇总段",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "agg-01",
  "prefix": "198.51.100.0/24",
  "ip_version": 4,
  "rir_id": "rir-02",
  "rir_name": "RFC-5737",
  "date_added": "2026-12-20",
  "description": "测试汇总段",
  "tenant_id": "tenant-default",
  "created_at": "2026-12-20T06:00:00Z",
  "updated_at": "2026-12-20T06:00:00Z"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Aggregate 198.51.100.0/24 overlaps existing Aggregate 198.51.100.0/25"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `409` | CIDR 非法、RIR 不存在于当前租户，或与已有 Aggregate 重叠 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除 Aggregate 汇总前缀（`DELETE /api/ipam/aggregates/{aggregate_id}`）

### 1. 接口描述
- **功能说明**：删除当前安全租户下的指定 Aggregate 记录。
- **鉴权与权限**：需具备 `prefix:delete` 权限；按租户隔离。
- **限额与约束**：无请求体。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ipam/aggregates/{aggregate_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `aggregate_id` | Path | 是 | `string` | Aggregate 记录 ID |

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
curl -sS -X DELETE "https://<nexora-host>/api/ipam/aggregates/agg-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/ipam/aggregates/agg-01")
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Aggregate not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | Aggregate 不存在（`Aggregate not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 ASN 自治系统号列表（`GET /api/ipam/asns`）

### 1. 接口描述
- **功能说明**：查询当前安全租户下的 ASN（自治系统号）列表，支持按 `rir_id` 过滤。
- **鉴权与权限**：需具备 `prefix:view` 权限；按租户隔离。
- **限额与约束**：只读查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/asns`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rir_id` | Query | 否 | `string` | 按 RIR ID 过滤，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | ASN 对象数组（含 `id`、`asn`、`rir_id`、`rir_name`、`site_id`、`site_name`、`description`、`tenant_id`、`created_at`、`updated_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/asns?rir_id=rir-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/asns", params={'rir_id': "rir-01"})
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "asn-01",
      "asn": 65001,
      "rir_id": "rir-01",
      "rir_name": "RFC-1918",
      "site_id": "site-dc1",
      "site_name": "上海一区机房",
      "description": "核心数据中心 AS",
      "tenant_id": "tenant-default",
      "created_at": "2026-12-20T06:00:00Z",
      "updated_at": "2026-12-20T06:00:00Z"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Permission denied: prefix:view"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 ASN 自治系统号（`POST /api/ipam/asns`）

### 1. 接口描述
- **功能说明**：在当前安全租户及指定 RIR 下登记一个新的自治系统号（ASN），可选关联站点 `site_id`。
- **鉴权与权限**：需具备 `prefix:create` 权限；若传入 `site_id` 额外校验该站点的 `prefix:create` 资源范围权限。
- **限额与约束**：`asn` 为 32 位无符号正整数，合法范围 `1..4294967295`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/asns`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asn` | Body | 是 | `integer` | 自治系统号，范围 `1..4294967295` |
| `rir_id` | Body | 是 | `string` | 所属 RIR ID，长度 `1..128` |
| `site_id` | Body | 否 | `string \| null` | 关联站点 ID |
| `description` | Body | 否 | `string` | 描述，最大长度 `500`，默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的 ASN 对象（字段同 `GET /api/ipam/asns` 列表项）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/asns" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"asn":65001,"rir_id":"rir-01","site_id":"site-dc1","description":"核心数据中心 AS"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/asns",
    json_body={
        'asn': 65001,
        'rir_id': "rir-01",
        'site_id': "site-dc1",
        'description': "核心数据中心 AS",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "asn-01",
  "asn": 65001,
  "rir_id": "rir-01",
  "rir_name": "RFC-1918",
  "site_id": "site-dc1",
  "site_name": "上海一区机房",
  "description": "核心数据中心 AS",
  "tenant_id": "tenant-default",
  "created_at": "2026-12-20T06:00:00Z",
  "updated_at": "2026-12-20T06:00:00Z"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "ASN 65001 already exists"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `409` | RIR 不存在于当前租户、站点不属于当前租户或 ASN 已存在 |
| `422` | `asn` 超出 `1..4294967295` 范围 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除 ASN 自治系统号（`DELETE /api/ipam/asns/{asn_id}`）

### 1. 接口描述
- **功能说明**：删除当前安全租户下的指定 ASN 记录。
- **鉴权与权限**：需具备 `prefix:delete` 权限；按租户隔离。
- **限额与约束**：无请求体。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ipam/asns/{asn_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asn_id` | Path | 是 | `string` | ASN 记录 ID |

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
curl -sS -X DELETE "https://<nexora-host>/api/ipam/asns/asn-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/ipam/asns/asn-01")
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "ASN not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | ASN 不存在（`ASN not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 摄入网络变更事件并触发 IPAM 缓存失效（`POST /api/ipam/events/ingest`）

### 1. 接口描述
- **功能说明**：接收来自 Syslog/SNMP Trap 等渠道的网络变更事件（如配置变更、链路状态变化、设备重启），经分类与设备级防抖后定向失效 IPAM Radix 索引与读缓存。
- **鉴权与权限**：需具备 `Operator` 及以上角色；若通过 `device_id`、`device_ip` 或 `hostname` 匹配到设备，校验该设备属于当前安全租户（否则 `403`）及 `prefix:update` 资源范围权限。
- **限额与约束**：相同 `(device_id, classified_event_type)` 在防抖窗口内会返回 `debounced=true` 且不重复触发失效动作。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/events/ingest`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `event_type` | Body | 否 | `string` | 原始事件类型标识，默认 `""` |
| `raw_message` | Body | 否 | `string` | 原始日志或告警消息文本，默认 `""` |
| `device_id` | Body | 否 | `string` | 来源设备 ID，默认 `""` |
| `device_ip` | Body | 否 | `string` | 来源设备管理 IP，默认 `""` |
| `hostname` | Body | 否 | `string` | 来源设备主机名，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `accepted` | `boolean` | 事件是否被受理 |
| `debounced` | `boolean \| null` | 受理时是否命中防抖跳过 |
| `event_type` | `string` | 分类后的事件类型（如 `config_change`、`link_state_change`、`device_reboot`、`ignored`） |
| `device_id` | `string \| null` | 解析命中的设备 ID |
| `actions` | `string[] \| null` | 实际执行的失效动作列表（如 `invalidated_radix_index`、`invalidated_read_cache`） |
| `reason` | `string \| null` | 未受理时的原因（如 `unrecognized_event`、`device_not_found`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/events/ingest" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"event_type":"link_state_change","raw_message":"IF-MIB::linkDown GigabitEthernet1/0/1","device_ip":"198.51.100.11"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/events/ingest",
    json_body={
        'event_type': "link_state_change",
        'raw_message': "IF-MIB::linkDown GigabitEthernet1/0/1",
        'device_ip': "198.51.100.11",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "accepted": true,
  "debounced": false,
  "event_type": "link_state_change",
  "device_id": "dev-core-01",
  "actions": ["invalidated_radix_index", "invalidated_read_cache"]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Device belongs to a different security tenant"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `403` | 事件来源设备属于其他安全租户（`Device belongs to a different security tenant`）或缺乏该设备站点的 `prefix:update` 权限 |

公共错误码参见 [error-codes.md](../../error-codes.md)。
