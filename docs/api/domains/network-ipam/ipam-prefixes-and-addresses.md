# IPAM 地址空间、网段前缀、IP 地址、地址池与租约接口

本文件覆盖 Nexora IPAM 模块中与 **概览统计、利用率分析、地址空间、网段前缀（Subnets/Prefixes）、IP 地址分配与生命周期、IP 地址池（Pools）、虚拟 IP（VIPs）及 DHCP 租约（Leases）** 相关的 **47** 个内部业务接口（源码：`backend/api/ipam.py`，挂载前缀 `/api`）。VLAN 分组、路由目标、RIR/Aggregate/ASN、设备路由上下文、FHRP 组、发现对账、批量导入与事件摄入见 [ipam-vlans-and-governance.md](./ipam-vlans-and-governance.md)。

公共 JWT 鉴权、租户/站点资源范围（RBAC Scope）、乐观锁（`expected_revision`）、幂等键（`Idempotency-Key`）与公共错误码约定见 [authentication.md](../../authentication.md) 与 [error-codes.md](../../error-codes.md)。

> **通用约定**：
> - 所有写接口（`POST` / `PUT` / `DELETE`）完成后自动失效 IPAM 读缓存（预览类 `POST` 如 `/ipam/subnets/address-space-batch-preview`、`/ipam/subnets/batch-delete-preview` 除外）。
> - 本文件所有接口均采用用户会话认证：`Authorization: Bearer <jwt_token>`；失败响应采用 FastAPI 标准格式 `{"detail": "..."}`。
> - 涉及乐观锁的资源更新/删除须提供正整数 `expected_revision`（`>= 1`），版本过期返回 `409 Conflict`。

---

## 查询 IPAM 汇总概览（`GET /api/ipam/summary`）

### 1. 接口描述
- **功能说明**：获取当前授权网段范围内的 IPAM 全局统计摘要，包括网段数、地址总数、总容量、已用/预留/可分配空闲数及高利用率网段列表。
- **鉴权与权限**：需具备 `prefix:view` 权限；按用户可见的租户与站点前缀范围过滤。
- **限额与约束**：只读查询，带读缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/summary`
- **请求头**：无特有请求头（公共认证见 [authentication.md](../../authentication.md)）。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `total_subnets` | `integer` | 授权范围内的网段总数 |
| `total_addresses` | `integer` | 已登记 IP 地址记录总数 |
| `total_capacity` | `integer` | 纳入容量统计的网段总可用主机容量 |
| `total_used` | `integer` | 已使用 IP 数量 |
| `total_reserved` | `integer` | 预留 IP 数量 |
| `total_allocatable_free` | `integer` | 可分配空闲 IP 数量 |
| `total_effective_used` | `integer` | 有效占用 IP 数量（含活跃发现与已登记占用） |
| `capacity_prefixes_count` | `integer` | 纳入容量计算的网段数 |
| `excluded_prefixes_count` | `integer` | 排除容量计算的网段数（如容器/非可路由网段） |
| `high_utilization_subnets` | `object[]` | 高利用率网段摘要列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/summary" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/summary")
print(result)
```
- **成功响应示例**：
```json
{
  "total_subnets": 24,
  "total_addresses": 612,
  "total_capacity": 6096,
  "total_used": 580,
  "total_reserved": 32,
  "total_allocatable_free": 5484,
  "total_effective_used": 612,
  "capacity_prefixes_count": 22,
  "excluded_prefixes_count": 2,
  "high_utilization_subnets": [
    { "id": "prefix-01", "prefix": "198.51.100.0/24", "utilization": 86.2 }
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

## 查询 IPAM 利用率分析（`GET /api/ipam/analytics`）

### 1. 接口描述
- **功能说明**：按业务网段或全部网段维度返回 IPAM 容量概览、高利用率 Top 前缀、站点拆分与预测趋势。
- **鉴权与权限**：需具备 `prefix:view` 权限；受用户授权前缀范围约束。
- **限额与约束**：`network_scope` 仅支持 `all` 与 `business`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/analytics`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `network_scope` | Query | 否 | `string` | 统计口径，枚举：`all`（默认，全部网段）、`business`（仅已分类业务网段） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `network_scope` | `string` | 实际生效的统计范围（`all` 或 `business`） |
| `overview` | `object` | 总体容量与利用率汇总指标 |
| `top_utilized_prefixes` | `object[]` | 利用率排名靠前的网段列表 |
| `site_breakdown` | `object[]` | 按站点聚合的容量与利用率明细 |
| `forecast_trend` | `object[]` | 历史/预测利用率趋势点序列 |
| `items` | `object[]` | 各网段利用率明细列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/analytics?network_scope=business" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/analytics", params={'network_scope': "business"})
print(result)
```
- **成功响应示例**：
```json
{
  "network_scope": "business",
  "overview": { "total_capacity": 4096, "total_used": 1024, "utilization_pct": 25.0 },
  "top_utilized_prefixes": [{ "id": "prefix-01", "prefix": "198.51.100.0/24", "utilization_pct": 82.0 }],
  "site_breakdown": [{ "site_id": "site-dc1", "prefix_count": 8, "utilization_pct": 31.5 }],
  "forecast_trend": [],
  "items": []
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [{ "loc": ["query", "network_scope"], "msg": "Input should be 'business' or 'all'" }]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询网段前缀层级树（`GET /api/ipam/subnets/tree`）

### 1. 接口描述
- **功能说明**：以父子包含关系返回当前授权范围内的前缀层级树（根前缀及其嵌套 `children`）。
- **鉴权与权限**：需具备 `prefix:view` 权限；按用户可见前缀范围过滤。
- **限额与约束**：无分页参数，返回全部授权范围内的根节点数组。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/subnets/tree`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object[]`，每个节点包含网段基础属性（`id`、`prefix`、`name`、`status`、`parent_id`、`depth`、`network_type` 等）及子节点数组 `children`（`object[]`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/subnets/tree" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/subnets/tree")
print(result)
```
- **成功响应示例**：
```json
[
  {
    "id": "prefix-root",
    "prefix": "198.51.100.0/24",
    "name": "办公汇聚段",
    "status": "container",
    "children": [
      { "id": "prefix-leaf", "prefix": "198.51.100.0/26", "name": "办公子网A", "status": "active", "children": [] }
    ]
  }
]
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

## 查询地址空间列表（`GET /api/ipam/address-spaces`）

### 1. 接口描述
- **功能说明**：查询当前安全租户及授权站点可见的 IPAM 地址空间列表（Global 全局空间与 VRF 地址空间）。
- **鉴权与权限**：需具备 `prefix:view` 权限；仅返回用户具有租户级查看权限，或该空间下存在用户有查看权限的站点前缀的地址空间。
- **限额与约束**：只读查询，返回全部可见项。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/address-spaces`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 地址空间对象数组（含 `id`、`name`、`kind`、`vrf_id`、`security_tenant_id`、`status`、`revision`、`created_at`、`updated_at` 等） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/address-spaces" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/address-spaces")
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "space-global-default",
      "name": "Global",
      "kind": "global",
      "vrf_id": null,
      "security_tenant_id": "tenant-default",
      "status": "active",
      "revision": 1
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

## 创建地址空间（`POST /api/ipam/address-spaces`）

### 1. 接口描述
- **功能说明**：创建一个显式的全局（`global`）地址空间，或为已有 VRF 建立对应的 `vrf` 地址空间映射，并记录审计日志。
- **鉴权与权限**：需具备 `prefix:create` 权限及目标租户的 `prefix:create` 资源范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；`kind="global"` 时禁止传 `vrf_id`，`kind="vrf"` 时必须传 `vrf_id`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/address-spaces`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 地址空间名称，非空，长度 `1..200` |
| `kind` | Body | 是 | `string` | 地址空间类型，枚举：`global`、`vrf` |
| `vrf_id` | Body | 否 | `string \| null` | 关联 VRF ID；`kind="vrf"` 时必选，`kind="global"` 时必须省略或为 `null` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的地址空间对象（`object`，含 `id`、`name`、`kind`、`vrf_id`、`security_tenant_id`、`status`、`revision`、`created_at`、`updated_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/address-spaces" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name":"Prod-VRF-A","kind":"vrf","vrf_id":"vrf-prod-a"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/address-spaces",
    json_body={'name': "Prod-VRF-A", 'kind': "vrf", 'vrf_id': "vrf-prod-a"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "space-vrf-01",
  "name": "Prod-VRF-A",
  "kind": "vrf",
  "vrf_id": "vrf-prod-a",
  "security_tenant_id": "tenant-default",
  "status": "active",
  "revision": 1
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "VRF not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `409` | VRF 不存在、不属于当前安全租户、同名地址空间冲突或映射创建失败 |
| `422` | `kind` 与 `vrf_id` 组合非法，或包含未定义请求字段 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询网段前缀列表（`GET /api/ipam/subnets`）

### 1. 接口描述
- **功能说明**：按站点、状态、关键字、地址族与分类状态筛选网段前缀列表，支持分页与跳过容量/活跃终端指标计算（下拉选择器模式）。
- **鉴权与权限**：需具备 `prefix:view` 权限；自动限制在用户授权的前缀范围内。
- **限额与约束**：未传 `page` 时返回全部匹配列表或默认分页结构（取决于实现）；`include_metrics=false` 可显著降低查询开销。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/subnets`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site` | Query | 否 | `string` | 站点 ID 过滤，默认 `all` |
| `status` | Query | 否 | `string` | 状态过滤，默认 `all` |
| `q` | Query | 否 | `string` | 关键字检索（CIDR、名称、描述等），默认 `""` |
| `family` | Query | 否 | `string` | 地址族过滤（如 `all`、`ipv4`、`ipv6`），默认 `all` |
| `classification` | Query | 否 | `string` | 分类状态过滤，枚举：`all`（默认）、`auto`、`manual`、`unclassified`、`mixed`、`conflict`、`reuse`、`stale` |
| `page` | Query | 否 | `integer \| null` | 页码，省略时默认 `null` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20` |
| `include_metrics` | Query | 否 | `boolean` | 是否计算每前缀容量、活跃终端与用途建议，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 网段前缀列表项（含 `id`、`prefix`、`name`、`address_space_id`、`vrf_id`、`vlan_id`、`site_id`、`status`、`network_type`、`gateway`、`revision` 及可选容量统计） |
| `total` | `integer` | 符合条件的总记录数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/subnets?family=ipv4&classification=all&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/subnets",
    params={'family': "ipv4", 'classification': "all", 'page': 1, 'page_size': 20},
)
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "prefix-01",
      "prefix": "198.51.100.0/24",
      "name": "生产服务器段",
      "status": "active",
      "network_type": "server",
      "gateway": "198.51.100.1",
      "revision": 2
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
  "detail": [{ "loc": ["query", "classification"], "msg": "String should match pattern '^(all|auto|manual|unclassified|mixed|conflict|reuse|stale)$'" }]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建网段前缀（`POST /api/ipam/subnets`）

### 1. 接口描述
- **功能说明**：在当前安全租户下新建一个 IPv4/IPv6 网段前缀（Prefix），支持可选 `Idempotency-Key` 幂等写入与地址空间归属校验。
- **鉴权与权限**：需具备 `prefix:create` 权限；校验目标站点 `site_id` 及目标 `address_space_id`（若提供）的 `prefix:create` 范围权限。
- **限额与约束**：`prefix` 须为合法 CIDR；`gateway` 若非空须为合法单播主机 IP。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/subnets`
- **请求头**：`Content-Type: application/json`；可选 `Idempotency-Key`（幂等键）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键，同键重放返回原结果 |
| `prefix` | Body | 是 | `string` | 网段 CIDR（如 `198.51.100.0/24`） |
| `address_space_id` | Body | 否 | `string \| null` | 显式地址空间 ID |
| `vrf_id` | Body | 否 | `string \| null` | 关联 VRF ID |
| `vlan_id` | Body | 否 | `string \| null` | 关联 VLAN 主键 ID |
| `site_id` | Body | 否 | `string \| null` | 所属站点 ID |
| `tenant_id` | Body | 否 | `string \| null` | 租户 ID（服务端按当前用户写租户覆盖），默认 `tenant-default` |
| `status` | Body | 否 | `string` | 网段状态，默认 `active` |
| `name` | Body | 否 | `string` | 网段名称，默认 `""` |
| `gateway` | Body | 否 | `string` | 网关 IP（不含掩码），默认 `""` |
| `description` | Body | 否 | `string` | 备注描述，默认 `""` |
| `network_type` | Body | 否 | `string` | 网段类型分类，默认 `unclassified` |
| `gateway_device_id` | Body | 否 | `string \| null` | 网关设备 ID |
| `gateway_interface_id` | Body | 否 | `string \| null` | 网关接口 ID |
| `traceable` | Body | 否 | `integer` | 是否可追踪标识，默认 `1` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的网段前缀对象（`object`，含 `id`、`prefix`、`address_space_id`、`site_id`、`status`、`revision` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/subnets" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Idempotency-Key: prefix-create-001" \
  -H "Content-Type: application/json" \
  -d '{"prefix":"198.51.100.0/24","address_space_id":"space-global-default","site_id":"site-dc1","name":"业务网段","gateway":"198.51.100.1","network_type":"server"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/subnets",
    json_body={
        'prefix': "198.51.100.0/24",
        'address_space_id': "space-global-default",
        'site_id': "site-dc1",
        'name': "业务网段",
        'gateway': "198.51.100.1",
        'network_type': "server",
    },
    headers={'Idempotency-Key': "prefix-create-001"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "prefix-01",
  "prefix": "198.51.100.0/24",
  "address_space_id": "space-global-default",
  "site_id": "site-dc1",
  "status": "active",
  "name": "业务网段",
  "gateway": "198.51.100.1",
  "network_type": "server",
  "revision": 1
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Address space not found in this security tenant"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `409` | 地址空间不存在或已停用、地址空间与 VRF 不匹配、同站点存在未映射遗留前缀或同空间 CIDR 重复/重叠冲突 |
| `422` | `prefix` 非合法 CIDR 或 `gateway` 非合法 IP 地址 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新网段前缀（`PUT /api/ipam/subnets/{subnet_id}`）

### 1. 接口描述
- **功能说明**：按乐观锁版本更新指定网段前缀的元数据、网关、VLAN、站点、分类或状态（仅更新请求体中显式传入的字段，忽略 `tenant_id` 变更）。
- **鉴权与权限**：需具备 `prefix:update` 权限；校验原前缀站点范围，若修改 `site_id` 还需校验目标站点 `prefix:update` 权限。
- **限额与约束**：`expected_revision` 必选（`>= 1`）；变更路由域/地址空间必须走专用的解析/迁移接口，不能通过本接口直接修改。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/ipam/subnets/{subnet_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subnet_id` | Path | 是 | `string` | 网段前缀 ID |
| `expected_revision` | Body | 是 | `integer` | 期望乐观锁版本号（`>= 1`） |
| `prefix` | Body | 否 | `string \| null` | 新的 CIDR |
| `vrf_id` | Body | 否 | `string \| null` | 关联 VRF ID（路由域变更受限） |
| `vlan_id` | Body | 否 | `string \| null` | 关联 VLAN ID |
| `site_id` | Body | 否 | `string \| null` | 所属站点 ID |
| `tenant_id` | Body | 否 | `string \| null` | 服务端将忽略该字段 |
| `status` | Body | 否 | `string \| null` | 状态 |
| `name` | Body | 否 | `string \| null` | 名称 |
| `gateway` | Body | 否 | `string \| null` | 网关 IP |
| `description` | Body | 否 | `string \| null` | 描述 |
| `network_type` | Body | 否 | `string \| null` | 网段类型分类 |
| `gateway_device_id` | Body | 否 | `string \| null` | 网关设备 ID |
| `gateway_interface_id` | Body | 否 | `string \| null` | 网关接口 ID |
| `traceable` | Body | 否 | `integer \| null` | 是否可追踪标识 |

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
curl -sS -X PUT "https://<nexora-host>/api/ipam/subnets/prefix-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"expected_revision":1,"name":"核心业务网段","network_type":"server"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/ipam/subnets/prefix-01",
    json_body={'expected_revision': 1, 'name': "核心业务网段", 'network_type': "server"},
)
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
  "detail": "Changing a mapped Prefix routing domain requires the explicit scope workflow"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 网段前缀不存在（`Prefix not found`） |
| `409` | `expected_revision` 版本过期、尝试直接切换已映射/未映射前缀路由域，或修改 CIDR 导致冲突 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 预览单个网段删除影响（`GET /api/ipam/subnets/{subnet_id}/delete-preview`）

### 1. 接口描述
- **功能说明**：删除网段前预检其关联活跃 IP、已释放 IP、地址池、VIP、DHCP 租约与子网段数量，并返回硬阻塞项与是否允许强制删除活跃 IP。
- **鉴权与权限**：需具备 `prefix:view` 权限及目标前缀的 `prefix:view` 资源范围权限。
- **限额与约束**：只读预检，不修改数据。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/subnets/{subnet_id}/delete-preview`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subnet_id` | Path | 是 | `string` | 网段前缀 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `prefix_id` | `string` | 网段前缀 ID |
| `prefix` | `string` | 网段 CIDR |
| `name` | `string` | 网段名称 |
| `status` | `string` | 网段状态 |
| `revision` | `integer` | 当前乐观锁版本号 |
| `active_ip_count` | `integer` | 活跃 IP 数量 |
| `released_ip_count` | `integer` | 已释放 IP 数量 |
| `pool_count` | `integer` | 关联地址池数量 |
| `vip_count` | `integer` | 关联 VIP 数量 |
| `lease_count` | `integer` | 关联 DHCP 租约数量 |
| `child_prefix_count` | `integer` | 子前缀数量 |
| `can_delete` | `boolean` | 是否可直接删除 |
| `can_force_delete_active_ips` | `boolean` | 是否允许通过 `force_delete_active_ips=true` 删除 |
| `hard_blockers` | `object[]` | 不可绕过的硬阻塞项列表 |
| `blockers` | `object[]` | 全部阻塞项列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/subnets/prefix-01/delete-preview" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/subnets/prefix-01/delete-preview")
print(result)
```
- **成功响应示例**：
```json
{
  "prefix_id": "prefix-01",
  "prefix": "198.51.100.0/24",
  "name": "业务网段",
  "status": "active",
  "revision": 2,
  "active_ip_count": 3,
  "released_ip_count": 0,
  "pool_count": 0,
  "vip_count": 0,
  "lease_count": 0,
  "child_prefix_count": 0,
  "can_delete": false,
  "can_force_delete_active_ips": true,
  "hard_blockers": [],
  "blockers": [{ "code": "active_ips", "message": "Prefix contains active IP addresses" }]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Prefix not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 网段前缀不存在（`Prefix not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除单个网段前缀（`DELETE /api/ipam/subnets/{subnet_id}`）

### 1. 接口描述
- **功能说明**：按乐观锁版本删除指定网段前缀；可选通过 `force_delete_active_ips=true` 强制清理网段内活跃 IP（仍受硬阻塞项如地址池/VIP/子前缀约束）。
- **鉴权与权限**：需具备 `prefix:delete` 权限及目标前缀的 `prefix:delete` 资源范围权限。
- **限额与约束**：`expected_revision` 为必选正整数查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ipam/subnets/{subnet_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subnet_id` | Path | 是 | `string` | 网段前缀 ID |
| `expected_revision` | Query | 是 | `integer` | 期望乐观锁版本号（`>= 1`） |
| `force_delete_active_ips` | Query | 否 | `boolean` | 是否强制删除关联活跃 IP，默认 `false` |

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
curl -sS -X DELETE "https://<nexora-host>/api/ipam/subnets/prefix-01?expected_revision=2&force_delete_active_ips=false" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete(
    "/api/ipam/subnets/prefix-01",
    params={'expected_revision': 2, 'force_delete_active_ips': False},
)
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
  "detail": "Prefix has active IP addresses or hard blockers"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 网段前缀不存在（`Prefix not found`） |
| `409` | 存在阻塞资源（活跃 IP 且未强制删除、地址池、VIP、租约、子网段）或 `expected_revision` 过期 |
| `422` | `expected_revision` 非正整数 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 批量预览网段删除影响（`POST /api/ipam/subnets/batch-delete-preview`）

### 1. 接口描述
- **功能说明**：批量预检多个网段前缀的删除阻塞项与汇总统计；本接口为只读预览，不触发 IPAM 读缓存失效。
- **鉴权与权限**：需具备 `prefix:view` 权限；逐项校验 `ids` 中每个前缀的 `prefix:view` 资源范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；`ids` 长度 `1..100`，不可包含空值或重复 ID。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/subnets/batch-delete-preview`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `ids` | Body | 是 | `string[]` | 待预览删除的网段前缀 ID 列表，去重非空，长度 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `selected_count` | `integer` | 选中网段数量 |
| `can_delete` | `boolean` | 是否全部可直接删除 |
| `can_force_delete_active_ips` | `boolean` | 是否允许强制删除活跃 IP 后执行 |
| `has_hard_blockers` | `boolean` | 是否存在不可绕过的硬阻塞项 |
| `totals` | `object` | 各项关联资源汇总计数 |
| `items` | `object[]` | 每个网段的删除预检明细 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/subnets/batch-delete-preview" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"ids":["prefix-01","prefix-02"]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/subnets/batch-delete-preview",
    json_body={
        'ids': ["prefix-01", "prefix-02"],
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "selected_count": 2,
  "can_delete": true,
  "can_force_delete_active_ips": true,
  "has_hard_blockers": false,
  "totals": { "active_ip_count": 0, "pool_count": 0, "vip_count": 0, "lease_count": 0 },
  "items": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Prefix not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 任一网段前缀不存在（`Prefix not found` / `One or more Prefixes were not found`） |
| `409` | 参数业务校验失败 |
| `422` | `ids` 为空、超 100 条、含空串或含重复 ID |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 批量删除网段前缀（`POST /api/ipam/subnets/batch-delete`）

### 1. 接口描述
- **功能说明**：事务性批量删除多个网段前缀，要求为每个选中的前缀提供精确的 `expected_revisions` 乐观锁映射。
- **鉴权与权限**：需具备 `prefix:delete` 权限；逐项校验 `ids` 中所有前缀的 `prefix:delete` 资源范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；`ids` 长度 `1..500`，`expected_revisions` 的键集合必须与 `ids` 完全一致且均为正整数。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/subnets/batch-delete`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `ids` | Body | 是 | `string[]` | 待删除的网段前缀 ID 列表，去重非空，长度 `1..500` |
| `expected_revisions` | Body | 是 | `object` | 键值对 `{ "<prefix_id>": <integer >= 1> }`，键集合必须与 `ids` 完全一致 |
| `force_delete_active_ips` | Body | 否 | `boolean` | 是否强制删除活跃 IP，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定返回 `true` |
| `deleted` | `integer` | 成功删除的网段数量 |
| `failed` | `integer` | 失败数量（全成功时固定为 `0`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/subnets/batch-delete" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"ids":["prefix-01","prefix-02"],"expected_revisions":{"prefix-01":2,"prefix-02":1},"force_delete_active_ips":false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/subnets/batch-delete",
    json_body={
        'ids': ["prefix-01", "prefix-02"],
        'expected_revisions': {'prefix-01': 2, 'prefix-02': 1},
        'force_delete_active_ips': False,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "deleted": 2,
  "failed": 0
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Prefix revision is stale; refresh and retry"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 任一网段前缀不存在 |
| `409` | 存在删除阻塞项或任一前缀 `expected_revisions` 过期 |
| `422` | `ids` 为空/重复/超 500 条，或 `expected_revisions` 缺失/多余键/非正整数 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 批量更新网段网络类型（`POST /api/ipam/subnets/batch-update-network-type`）

### 1. 接口描述
- **功能说明**：批量将多个网段前缀的 `network_type` 更新为同一分类，支持逐项乐观锁版本校验。
- **鉴权与权限**：需具备 `prefix:update` 权限；逐项校验目标前缀的 `prefix:update` 资源范围权限。
- **限额与约束**：`ids` 长度 `1..500`；`expected_revisions` 键集合必须与 `ids` 完全一致。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/subnets/batch-update-network-type`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `ids` | Body | 是 | `string[]` | 待更新的网段前缀 ID 列表，去重非空，长度 `1..500` |
| `expected_revisions` | Body | 是 | `object` | 键值对 `{ "<prefix_id>": <integer >= 1> }`，键集合必须与 `ids` 完全一致 |
| `network_type` | Body | 是 | `string` | 目标网络类型，枚举：`management`、`server`、`user`、`user_access`、`network_service`、`unclassified`、`wireless`、`voice`、`dmz`、`transit`、`loopback`、`wan`、`vpn`、`storage`、`vip`、`p2p`、`container` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定返回 `true` |
| `updated` | `integer` | 更新成功的网段数量 |
| `ids` | `string[]` | 已更新的前缀 ID 列表 |
| `network_type` | `string` | 更新后的网络类型 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/subnets/batch-update-network-type" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"ids":["prefix-01"],"expected_revisions":{"prefix-01":2},"network_type":"management"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/subnets/batch-update-network-type",
    json_body={
        'ids': ["prefix-01"],
        'expected_revisions': {'prefix-01': 2},
        'network_type': "management",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "updated": 1,
  "ids": ["prefix-01"],
  "network_type": "management"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Prefix revision is stale; refresh and retry"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 任一网段前缀不存在 |
| `409` | 任一网段前缀 `expected_revisions` 版本过期（`revision is stale`） |
| `422` | `network_type` 不在枚举集合内或 `expected_revisions` 与 `ids` 不匹配 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 预览单个网段地址空间归属解析（`GET /api/ipam/subnets/{subnet_id}/address-space-preview`）

### 1. 接口描述
- **功能说明**：针对尚未绑定显式地址空间的遗留网段前缀，预检将其归属解析到目标 `address_space_id` 时的冲突、阻塞项与影响统计。
- **鉴权与权限**：需具备 `prefix:view` 权限，且同时校验该网段前缀与目标地址空间的 `prefix:view` 范围权限。
- **限额与约束**：只读预检。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/subnets/{subnet_id}/address-space-preview`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subnet_id` | Path | 是 | `string` | 网段前缀 ID |
| `address_space_id` | Query | 是 | `string` | 目标地址空间 ID，非空（最小长度 `1`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：地址空间归属解析预检信封对象（`object`，含 `can_confirm`、`target_space`、`blockers`、`impact` 及前缀快照时间戳/版本号字段）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/subnets/prefix-legacy-01/address-space-preview?address_space_id=space-global-default" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/subnets/prefix-legacy-01/address-space-preview",
    params={'address_space_id': "space-global-default"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "prefix_id": "prefix-legacy-01",
  "can_confirm": true,
  "target_space": { "id": "space-global-default", "name": "Global", "kind": "global" },
  "blockers": [],
  "impact": { "ip_addresses": 12, "pools": 1, "vips": 0, "leases": 0 }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Prefix not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 网段前缀不存在（`Prefix not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 确认单个网段地址空间归属解析（`POST /api/ipam/subnets/{subnet_id}/resolve-address-space`）

### 1. 接口描述
- **功能说明**：将未映射的遗留网段前缀正式归属到目标地址空间，并同步重建受影响范围的前缀层级树。
- **鉴权与权限**：需具备 `prefix:update` 权限；校验原网段与目标地址空间的 `prefix:update` 范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；必须显式传 `confirmed=true` 并携带预检获取的 `expected_updated_at` 与 `expected_revision`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/subnets/{subnet_id}/resolve-address-space`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subnet_id` | Path | 是 | `string` | 网段前缀 ID |
| `address_space_id` | Body | 是 | `string` | 目标地址空间 ID，长度 `1..200` |
| `expected_updated_at` | Body | 是 | `string` | 预检时获取的前缀 `updated_at` 时间戳，长度 `1..100` |
| `expected_revision` | Body | 是 | `integer` | 期望乐观锁版本号（`>= 1`） |
| `confirmed` | Body | 否 | `boolean` | 显式确认标志，默认 `false`（服务端要求 `true` 方可落库） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：归属解析结果对象（`object`，含 `ok`、更新后的网段及目标地址空间信息）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/subnets/prefix-legacy-01/resolve-address-space" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"address_space_id":"space-global-default","expected_updated_at":"2026-12-20T06:00:00Z","expected_revision":1,"confirmed":true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/subnets/prefix-legacy-01/resolve-address-space",
    json_body={
        'address_space_id': "space-global-default",
        'expected_updated_at': "2026-12-20T06:00:00Z",
        'expected_revision': 1,
        'confirmed': True,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "prefix_id": "prefix-legacy-01",
  "address_space_id": "space-global-default",
  "revision": 2
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Explicit address-space confirmation is required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 网段前缀不存在（`Prefix not found`） |
| `409` | 未确认（`confirmed` 非 `true`）、版本/时间戳过期、存在冲突阻塞项或租户不匹配 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 预览单个网段地址空间迁移（`GET /api/ipam/subnets/{subnet_id}/address-space-move-preview`）

### 1. 接口描述
- **功能说明**：预检将已映射网段前缀及其已登记 IP 从当前地址空间迁移至另一地址空间的可行性、冲突 IP、以及关联地址池/VIP/DHCP 租约阻塞项。
- **鉴权与权限**：需具备 `prefix:view` 权限，同时校验原前缀与目标地址空间的 `prefix:view` 范围权限。
- **限额与约束**：只读预检；若前缀下存在地址池、VIP、DHCP 租约或目标空间存在重复 IP，将在 `blockers` 中阻断。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/subnets/{subnet_id}/address-space-move-preview`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subnet_id` | Path | 是 | `string` | 网段前缀 ID |
| `address_space_id` | Query | 是 | `string` | 目标地址空间 ID，非空（最小长度 `1`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `can_confirm` | `boolean` | 是否允许确认迁移 |
| `source_space` | `object \| null` | 原地址空间摘要 |
| `target_space` | `object \| null` | 目标地址空间摘要 |
| `blockers` | `object[]` | 阻塞项列表（含 `code`、`message`，如 `duplicate_target_ip`、`prefix_has_pools`、`prefix_has_vips`、`prefix_has_leases`） |
| `impact` | `object` | 影响统计（`ip_addresses`、`pools`、`vips`、`leases`、`conflicting_addresses`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/subnets/prefix-01/address-space-move-preview?address_space_id=space-vrf-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/subnets/prefix-01/address-space-move-preview",
    params={'address_space_id': "space-vrf-01"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "can_confirm": true,
  "source_space": { "id": "space-global-default", "name": "Global" },
  "target_space": { "id": "space-vrf-01", "name": "Prod-VRF-A" },
  "blockers": [],
  "impact": { "ip_addresses": 5, "pools": 0, "vips": 0, "leases": 0, "conflicting_addresses": 0 }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Prefix not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 网段前缀不存在（`Prefix not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 确认单个网段地址空间迁移（`POST /api/ipam/subnets/{subnet_id}/move-address-space`）

### 1. 接口描述
- **功能说明**：将已映射的网段前缀及其登记 IP 正式迁移至目标地址空间，并重建新旧两个地址空间的前缀层级树。
- **鉴权与权限**：需具备 `prefix:update` 权限；校验原前缀与目标地址空间的 `prefix:update` 范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；须携带预检返回的 `expected_updated_at`、`expected_revision` 与 `confirmed=true`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/subnets/{subnet_id}/move-address-space`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subnet_id` | Path | 是 | `string` | 网段前缀 ID |
| `address_space_id` | Body | 是 | `string` | 目标地址空间 ID，长度 `1..200` |
| `expected_updated_at` | Body | 是 | `string` | 预检时前缀 `updated_at` 时间戳，长度 `1..100` |
| `expected_revision` | Body | 是 | `integer` | 期望乐观锁版本号（`>= 1`） |
| `confirmed` | Body | 否 | `boolean` | 显式确认标志，默认 `false`（执行时必须为 `true`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：迁移结果对象（`object`，含新地址空间信息、迁移影响统计与更新后的版本号）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/subnets/prefix-01/move-address-space" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"address_space_id":"space-vrf-01","expected_updated_at":"2026-12-20T06:00:00Z","expected_revision":2,"confirmed":true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/subnets/prefix-01/move-address-space",
    json_body={
        'address_space_id': "space-vrf-01",
        'expected_updated_at': "2026-12-20T06:00:00Z",
        'expected_revision': 2,
        'confirmed': True,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "prefix_id": "prefix-01",
  "address_space_id": "space-vrf-01",
  "revision": 3
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Explicit address-space move confirmation is required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 网段前缀不存在（`Prefix not found`） |
| `409` | 未确认、存在迁移阻塞项（如关联 Pool/VIP/Lease 或目标空间 IP 冲突）或版本过期 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 批量预览网段地址空间归属解析（`POST /api/ipam/subnets/address-space-batch-preview`）

### 1. 接口描述
- **功能说明**：批量预检多个未映射网段前缀归属到同一目标地址空间的可行性（包含批内地址池范围重叠检测）；本接口不触发 IPAM 读缓存失效。
- **鉴权与权限**：需具备 `prefix:view` 权限；校验批次内所有前缀及目标地址空间的 `prefix:view` 范围权限，且全部前缀必须属于同一安全租户。
- **限额与约束**：严格字段校验（`extra="forbid"`）；`ids` 长度 `1..100`，不可重复。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/subnets/address-space-batch-preview`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `ids` | Body | 是 | `string[]` | 待预览的网段前缀 ID 列表，去重非空，长度 `1..100` |
| `address_space_id` | Body | 是 | `string` | 目标地址空间 ID，长度 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `address_space_id` | `string` | 目标地址空间 ID |
| `target_space` | `object \| null` | 目标地址空间详情 |
| `expected_target_revision` | `integer \| null` | 目标地址空间当前版本号（用于后续批量确认） |
| `selected_count` | `integer` | 选中网段数量 |
| `can_confirm` | `boolean` | 整批是否满足确认条件 |
| `items` | `object[]` | 逐项预检结果 |
| `totals` | `object` | 汇总影响统计（`ip_addresses`、`pools`、`pools_to_map`、`vips`、`leases`、`conflicting_active_addresses`） |
| `blockers` | `object[]` | 汇总阻塞项列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/subnets/address-space-batch-preview" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"ids":["prefix-legacy-01","prefix-legacy-02"],"address_space_id":"space-global-default"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/subnets/address-space-batch-preview",
    json_body={
        'ids': ["prefix-legacy-01", "prefix-legacy-02"],
        'address_space_id': "space-global-default",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "address_space_id": "space-global-default",
  "target_space": { "id": "space-global-default", "name": "Global", "revision": 1 },
  "expected_target_revision": 1,
  "selected_count": 2,
  "can_confirm": true,
  "items": [],
  "totals": { "ip_addresses": 10, "pools": 0, "pools_to_map": 0, "vips": 0, "leases": 0, "conflicting_active_addresses": 0 },
  "blockers": []
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "All Prefixes in a batch must belong to the same security tenant"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 批次内任一前缀不存在（`Prefix not found`） |
| `409` | 批次前缀跨多个安全租户，或目标地址空间校验冲突 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 批量确认网段地址空间归属解析（`POST /api/ipam/subnets/address-space-batch-resolve`）

### 1. 接口描述
- **功能说明**：事务性将批次内多个未映射网段前缀归属至同一目标地址空间，并在提交后重建受影响范围的前缀层级树。
- **鉴权与权限**：需具备 `prefix:update` 权限；校验全部前缀与目标地址空间的 `prefix:update` 范围权限，要求全部前缀属于同一安全租户。
- **限额与约束**：严格字段校验（`extra="forbid"`）；`items` 长度 `1..100` 且 `prefix_id` 不可重复；须传 `confirmed=true` 与目标空间乐观锁 `expected_target_revision`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/subnets/address-space-batch-resolve`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `address_space_id` | Body | 是 | `string` | 目标地址空间 ID，长度 `1..200` |
| `expected_target_revision` | Body | 是 | `integer` | 目标地址空间期望版本号（严格整数 `>= 1`） |
| `items` | Body | 是 | `object[]` | 待确认前缀项列表（`1..100` 条，每项含 `prefix_id: string`、`expected_updated_at: string`、`expected_revision: integer`） |
| `confirmed` | Body | 否 | `boolean` | 显式确认标志，默认 `false`（落库要求为 `true`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定返回 `true` |
| `updated` | `integer` | 成功归属解析的前缀数量 |
| `address_space_id` | `string` | 目标地址空间 ID |
| `address_space_name` | `string` | 目标地址空间名称 |
| `vrf_id` | `string \| null` | 关联 VRF ID（Global 空间为 `null`） |
| `totals` | `object` | 影响资源汇总计数 |
| `items` | `object[]` | 逐项执行结果 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/subnets/address-space-batch-resolve" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"address_space_id":"space-global-default","expected_target_revision":1,"confirmed":true,"items":[{"prefix_id":"prefix-legacy-01","expected_updated_at":"2026-12-20T06:00:00Z","expected_revision":1}]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/subnets/address-space-batch-resolve",
    json_body={
        'address_space_id': "space-global-default",
        'expected_target_revision': 1,
        'confirmed': True,
        'items': [
            {
                'prefix_id': "prefix-legacy-01",
                'expected_updated_at': "2026-12-20T06:00:00Z",
                'expected_revision': 1,
            },
        ],
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "updated": 1,
  "address_space_id": "space-global-default",
  "address_space_name": "Global",
  "vrf_id": null,
  "totals": { "ip_addresses": 5, "pools": 0, "pools_to_map": 0, "vips": 0, "leases": 0, "conflicting_active_addresses": 0 },
  "items": [{ "prefix_id": "prefix-legacy-01", "revision": 2 }]
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Explicit address-space confirmation is required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 任一前缀不存在（`Prefix not found`） |
| `409` | 未确认、跨租户批次、目标空间/前缀版本过期或存在冲突阻塞项 |
| `422` | `items` 为空/超 100 条/含重复 `prefix_id` |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询网段 IP 矩阵可用性（`GET /api/ipam/subnets/{subnet_id}/matrix-availability`）

### 1. 接口描述
- **功能说明**：返回指定 IPv4 网段（`/24` 至 `/30`）中各主机位的矩阵可用状态，供前端可视化网段矩阵使用。
- **鉴权与权限**：需具备 `prefix:view` 权限；若无该前缀查看权限按 `404 Prefix not found` 返回，同时校验前缀所属地址空间的查看范围权限。
- **限额与约束**：仅支持已就绪可分配的 IPv4 `/24` 到 `/30` 网段。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/subnets/{subnet_id}/matrix-availability`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subnet_id` | Path | 是 | `string` | 网段前缀 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `subnet_id` | `string` | 网段前缀 ID |
| `available` | `object[]` | 矩阵可用 IP 槽位列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/subnets/prefix-01/matrix-availability" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/subnets/prefix-01/matrix-availability")
print(result)
```
- **成功响应示例**：
```json
{
  "subnet_id": "prefix-01",
  "available": [
    { "address": "198.51.100.10", "status": "available" }
  ]
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Matrix requires an IPv4 /24 through /30"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 网段前缀不存在或无权访问（`Prefix not found`） |
| `409` | 前缀未就绪分配（`Prefix is not ready for allocation`）或网段非 IPv4 `/24`～`/30` |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取网段下一个可用 IP（`GET /api/ipam/subnets/{subnet_id}/next-available-ip`）

### 1. 接口描述
- **功能说明**：计算指定网段（或限定静态地址池 `pool_id`）内的下一个可分配 IP 地址，并附带待确认发现地址计数提示。
- **鉴权与权限**：需具备 `prefix:view` 权限；校验目标网段、所属地址空间及可选 `pool_id` 的 `prefix:view` 范围权限。
- **限额与约束**：只读计算，不执行预留或占用。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/subnets/{subnet_id}/next-available-ip`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subnet_id` | Path | 是 | `string` | 网段前缀 ID |
| `pool_id` | Query | 否 | `string` | 可选静态地址池 ID，用于限定候选地址范围，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `subnet_id` | `string` | 网段前缀 ID |
| `next_available_ip` | `string` | 下一个可用主机 IP 地址 |
| `pending_discovery_count` | `integer` | 当前网段中处于待确认发现状态的地址数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/subnets/prefix-01/next-available-ip?pool_id=pool-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/subnets/prefix-01/next-available-ip",
    params={'pool_id': "pool-01"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "subnet_id": "prefix-01",
  "next_available_ip": "198.51.100.21",
  "pending_discovery_count": 0
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "No available IP addresses in this subnet"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 网段不存在、地址池不存在或网段内无可用 IP（`No available IP addresses in this subnet`） |
| `409` | 地址池不属于该网段、禁止本地分配或前缀尚未就绪分配 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取网段下一个可用子前缀（`GET /api/ipam/subnets/{subnet_id}/next-available-prefix`）

### 1. 接口描述
- **功能说明**：在父网段（通常为容器网段）内按指定掩码长度 `prefix_len` 计算下一个未冲突的可用子网段 CIDR。
- **鉴权与权限**：需具备 `prefix:view` 权限；校验目标网段及其地址空间的 `prefix:view` 范围权限。
- **限额与约束**：`prefix_len` 范围 `1..128`（且须大于父前缀掩码长度并符合 IPv4/IPv6 上限）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/subnets/{subnet_id}/next-available-prefix`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subnet_id` | Path | 是 | `string` | 父网段前缀 ID |
| `prefix_len` | Query | 是 | `integer` | 目标子网掩码长度，范围 `1..128` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `parent_subnet_id` | `string` | 父网段前缀 ID |
| `next_available_prefix` | `string` | 计算出的下一个可用子前缀 CIDR |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/subnets/prefix-root/next-available-prefix?prefix_len=26" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/subnets/prefix-root/next-available-prefix",
    params={'prefix_len': 26},
)
print(result)
```
- **成功响应示例**：
```json
{
  "parent_subnet_id": "prefix-root",
  "next_available_prefix": "198.51.100.64/26"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "No available child prefixes found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 父网段不存在或无可用子前缀（`No available child prefixes found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询前缀分类统计摘要（`GET /api/ipam/prefixes/classification-summary`）

### 1. 接口描述
- **功能说明**：统计授权网段前缀在不同分类状态（自动分类、手工覆盖、未分类、混合网络、冲突、跨站复用等）下的数量分布。
- **鉴权与权限**：需具备 `prefix:view` 权限；按用户授权前缀范围过滤。
- **限额与约束**：`family` 仅支持 `all`、`ipv4`、`ipv6`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/prefixes/classification-summary`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site` | Query | 否 | `string` | 站点 ID 过滤，默认 `all` |
| `status` | Query | 否 | `string` | 网段状态过滤，默认 `all` |
| `q` | Query | 否 | `string` | 关键字过滤，默认 `""` |
| `family` | Query | 否 | `string` | 地址族过滤，枚举：`all`（默认）、`ipv4`、`ipv6` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：各分类计数对象（`object`，含 `total`、`auto_count`、`manual_count`、`unclassified_count`、`mixed_count`、`conflict_count`、`reuse_count`、`stale_count` 等整数字段）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/prefixes/classification-summary?family=ipv4" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/prefixes/classification-summary", params={'family': "ipv4"})
print(result)
```
- **成功响应示例**：
```json
{
  "total": 24,
  "auto_count": 14,
  "manual_count": 6,
  "unclassified_count": 4,
  "mixed_count": 1,
  "conflict_count": 0
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [{ "loc": ["query", "family"], "msg": "String should match pattern '^(all|ipv4|ipv6)$'" }]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询网段网关候选设备接口（`GET /api/ipam/prefixes/gateway-candidates`）

### 1. 接口描述
- **功能说明**：根据输入的 CIDR 前缀（及可选站点、网关 IP、地址空间）匹配设备三层接口观测数据，返回推荐网关及候选设备接口列表。
- **鉴权与权限**：需具备 `Viewer` 及以上角色；若传 `site_id` 或 `address_space_id`，额外校验对应的 `prefix:view` 资源范围权限。
- **限额与约束**：`prefix` 长度 `3..80`，须为合法 CIDR。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/prefixes/gateway-candidates`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `prefix` | Query | 是 | `string` | 网段 CIDR，长度 `3..80` |
| `site_id` | Query | 否 | `string \| null` | 站点 ID，长度 `1..128` |
| `gateway_ip` | Query | 否 | `string \| null` | 指定待匹配的网关 IP，最大长度 `128` |
| `address_space_id` | Query | 否 | `string \| null` | 地址空间 ID，长度 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 候选匹配状态 |
| `prefix` | `string` | 规范化后的网段 CIDR |
| `site_id` | `string \| null` | 过滤站点 ID |
| `gateway_ip` | `string \| null` | 匹配网关 IP |
| `address_space_id` | `string \| null` | 关联地址空间 ID（传入或解析出时返回） |
| `selected` | `object \| null` | 推荐选中的网关设备接口对象 |
| `endpoints` | `object[]` | 候选网关接口列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/prefixes/gateway-candidates?prefix=198.51.100.0/24&site_id=site-dc1" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/prefixes/gateway-candidates",
    params={'prefix': "198.51.100.0/24", 'site_id': "site-dc1"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "status": "matched",
  "prefix": "198.51.100.0/24",
  "site_id": "site-dc1",
  "gateway_ip": "198.51.100.1",
  "selected": { "device_id": "dev-core-01", "interface_name": "Vlanif100", "ip_address": "198.51.100.1" },
  "endpoints": [{ "device_id": "dev-core-01", "interface_name": "Vlanif100", "ip_address": "198.51.100.1" }]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "Invalid prefix CIDR"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `422` | `prefix` 非合法 CIDR、`gateway_ip` 非合法 IP、地址空间不可用或不拥有该前缀 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询全局 IP 地址清单（`GET /api/ipam/addresses`）

### 1. 接口描述
- **功能说明**：跨网段分页检索全局 IP 地址台账（可同时包含已登记记录与发现待处理记录），并自动附加匹配的 CMDB 资产关联信息。
- **鉴权与权限**：需具备 `ip_address:view` 权限；按用户可见的租户/站点范围过滤。
- **限额与约束**：默认 `page=1`、`page_size=20`；传 `registered_only=true` 时仅返回已落库的 IPAM 地址记录。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/addresses`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 站点 ID，默认 `all` |
| `prefix_id` | Query | 否 | `string` | 网段前缀 ID，默认 `""` |
| `vrf` | Query | 否 | `string` | VRF 过滤，默认 `all` |
| `q` | Query | 否 | `string` | 关键字检索（IP、MAC、主机名、部门、负责人等），默认 `""` |
| `status` | Query | 否 | `string` | 状态过滤，默认 `all` |
| `device_type` | Query | 否 | `string` | 设备类型过滤，默认 `all` |
| `purpose` | Query | 否 | `string` | 用途过滤，默认 `all` |
| `page` | Query | 否 | `integer` | 页码，默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20` |
| `registered_only` | Query | 否 | `boolean` | 是否仅返回已持久化 IPAM 地址记录，默认 `false` |
| `include_pending` | Query | 否 | `boolean` | 是否包含待确认发现条目，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | IP 地址条目列表（含 CMDB 资产匹配信息） |
| `total` | `integer` | 总条数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `has_more` | `boolean` | 是否有下一页 |
| `sites` | `object[]` | 可筛选站点选项列表 |
| `vrfs` | `object[]` | 可筛选 VRF 选项列表 |
| `summary` | `object` | 当前筛选口径汇总统计 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/addresses?prefix_id=prefix-01&registered_only=true&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/addresses",
    params={
        'prefix_id': "prefix-01",
        'registered_only': True,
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
    {
      "id": "ip-01",
      "subnet_id": "prefix-01",
      "address": "198.51.100.11",
      "hostname": "app-node-01",
      "mac_address": "00:11:22:33:44:55",
      "status": "active",
      "revision": 1
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "has_more": false,
  "sites": [],
  "vrfs": [],
  "summary": { "total": 1, "active": 1 }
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

## 查询单个 IP 地址详情（`GET /api/ipam/addresses/{address_id}/detail`）

### 1. 接口描述
- **功能说明**：获取指定 IP 地址记录的完整详情，包括主记录（含 CMDB 资产匹配）、绑定接口信息、当前网络发现证据、跨空间同 IP 分布与变更历史。
- **鉴权与权限**：需具备 `ip_address:view` 权限；无该地址查看权限时返回 `404 Address not found`（防越权探测）。
- **限额与约束**：只读详情查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/addresses/{address_id}/detail`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `address_id` | Path | 是 | `string` | IP 地址记录 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `address` | `object` | IP 地址主记录（附带 CMDB 资产匹配字段） |
| `interface` | `object \| null` | 绑定的设备接口信息 |
| `discovery` | `object \| null` | 关联的当前 ARP/ND/接口发现证据 |
| `same_ip_elsewhere` | `object[]` | 其他网段或地址空间中相同 IP 的记录 |
| `history` | `object[]` | 该 IP 的审计与分配变更历史 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/addresses/ip-01/detail" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/addresses/ip-01/detail")
print(result)
```
- **成功响应示例**：
```json
{
  "address": { "id": "ip-01", "address": "198.51.100.11", "status": "active", "revision": 1 },
  "interface": null,
  "discovery": null,
  "same_ip_elsewhere": [],
  "history": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Address not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | IP 地址记录不存在或位于授权范围之外（`Address not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询指定网段下的 IP 地址列表（`GET /api/ipam/subnets/{subnet_id}/addresses`）

### 1. 接口描述
- **功能说明**：查询单个网段前缀内的 IP 地址记录列表，支持关键字、状态、设备类型、用途过滤及可选分页。
- **鉴权与权限**：需具备 `ip_address:view` 权限；对目标网段无查看权限时返回 `404 Prefix not found`。
- **限额与约束**：`page` 可选（`>= 1`），`page_size` 范围 `1..100`、默认 `20`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/subnets/{subnet_id}/addresses`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subnet_id` | Path | 是 | `string` | 网段前缀 ID |
| `q` | Query | 否 | `string` | 关键字过滤，默认 `""` |
| `status` | Query | 否 | `string` | 状态过滤，默认 `all` |
| `device_type` | Query | 否 | `string` | 设备类型过滤，默认 `all` |
| `purpose` | Query | 否 | `string` | 用途过滤，默认 `all` |
| `page` | Query | 否 | `integer \| null` | 页码（`>= 1`），省略时返回非分页或全量结构 |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：分页时返回包含 `items`（`object[]`）、`total`（`integer`）、`page`（`integer`）、`page_size`（`integer`）的分页对象；未传 `page` 时返回 IP 地址对象数组 `object[]`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/subnets/prefix-01/addresses?page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/subnets/prefix-01/addresses",
    params={'page': 1, 'page_size': 20},
)
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    { "id": "ip-01", "subnet_id": "prefix-01", "address": "198.51.100.11", "status": "active", "revision": 1 }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Prefix not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 网段前缀不存在或无权访问（`Prefix not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 在指定网段下登记 IP 地址（`POST /api/ipam/subnets/{subnet_id}/addresses`）

### 1. 接口描述
- **功能说明**：手工在指定网段前缀内登记一条 IP 地址记录，支持可选绑定地址池 `pool_id` 与 `Idempotency-Key` 幂等控制。
- **鉴权与权限**：需具备 `ip_address:create` 权限；校验目标网段及可选 `pool_id` 所属前缀的 `ip_address:create` 范围权限。
- **限额与约束**：`address` 须为合法 IP 且落在该网段内；`status` 仅支持 `active`、`reserved`、`deprecated`；`mac_address` 自动标准化为小写冒号格式 `xx:xx:xx:xx:xx:xx`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/subnets/{subnet_id}/addresses`
- **请求头**：`Content-Type: application/json`；可选 `Idempotency-Key`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subnet_id` | Path | 是 | `string` | 网段前缀 ID |
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键 |
| `address` | Body | 是 | `string` | 主机 IP 地址 |
| `pool_id` | Body | 否 | `string \| null` | 归属地址池 ID |
| `hostname` | Body | 否 | `string` | 主机名，默认 `""` |
| `device_id` | Body | 否 | `string` | 关联设备 ID，默认 `""` |
| `interface_id` | Body | 否 | `string` | 关联接口 ID，默认 `""` |
| `interface_name` | Body | 否 | `string` | 关联接口名称，默认 `""` |
| `mac_address` | Body | 否 | `string` | MAC 地址（12 位十六进制），默认 `""` |
| `device_type` | Body | 否 | `string` | 设备类型，默认 `""` |
| `purpose` | Body | 否 | `string` | 用途说明，默认 `""` |
| `description` | Body | 否 | `string` | 备注，默认 `""` |
| `info_point` | Body | 否 | `string` | 信息点编号，最大长度 `128`，默认 `""` |
| `department` | Body | 否 | `string` | 使用部门，最大长度 `128`，默认 `""` |
| `owner` | Body | 否 | `string` | 负责人，最大长度 `128`，默认 `""` |
| `status` | Body | 否 | `string` | 状态，枚举：`active`（默认）、`reserved`、`deprecated` |
| `expires_at` | Body | 否 | `string` | 过期时间（ISO-8601），默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的 IP 地址对象（`object`，含 `id`、`subnet_id`、`address`、`status`、`revision` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/subnets/prefix-01/addresses" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Idempotency-Key: ip-create-001" \
  -H "Content-Type: application/json" \
  -d '{"address":"198.51.100.15","hostname":"db-node-01","mac_address":"00:11:22:33:44:66","department":"基础架构部","status":"active"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/subnets/prefix-01/addresses",
    json_body={
        'address': "198.51.100.15",
        'hostname': "db-node-01",
        'mac_address': "00:11:22:33:44:66",
        'department': "基础架构部",
        'status': "active",
    },
    headers={'Idempotency-Key': "ip-create-001"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "ip-02",
  "subnet_id": "prefix-01",
  "address": "198.51.100.15",
  "hostname": "db-node-01",
  "mac_address": "00:11:22:33:44:66",
  "status": "active",
  "revision": 1
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "IP address 198.51.100.15 is already allocated in this address space"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 网段前缀或地址池不存在 |
| `409` | IP 已被占用、超出网段/地址池范围或幂等键冲突 |
| `422` | IP 格式非法、MAC 格式非法或 `status` 不在允许枚举内 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 自动分配网段下一个可用 IP（`POST /api/ipam/subnets/{subnet_id}/allocate-next`）

### 1. 接口描述
- **功能说明**：从指定网段（或限定静态地址池 `pool_id`）自动分配下一个可用 IP 地址并落库，支持 `Idempotency-Key` 幂等控制。
- **鉴权与权限**：需具备 `ip_address:allocate` 权限；校验网段及可选 `pool_id` 的 `ip_address:allocate` 资源范围权限。
- **限额与约束**：容器前缀不可直接分配主机 IP；未解析地址空间的前缀不可自动分配；`requested_by` 缺省时自动取当前登录用户名。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/subnets/{subnet_id}/allocate-next`
- **请求头**：`Content-Type: application/json`；可选 `Idempotency-Key`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subnet_id` | Path | 是 | `string` | 网段前缀 ID |
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键 |
| `hostname` | Body | 否 | `string` | 主机名，默认 `""` |
| `device_id` | Body | 否 | `string` | 关联设备 ID，默认 `""` |
| `interface_id` | Body | 否 | `string` | 关联接口 ID，默认 `""` |
| `interface_name` | Body | 否 | `string` | 关联接口名称，默认 `""` |
| `mac_address` | Body | 否 | `string` | MAC 地址，默认 `""` |
| `device_type` | Body | 否 | `string` | 设备类型，默认 `""` |
| `purpose` | Body | 否 | `string` | 用途，默认 `""` |
| `info_point` | Body | 否 | `string` | 信息点，最大长度 `128`，默认 `""` |
| `department` | Body | 否 | `string` | 使用部门，最大长度 `128`，默认 `""` |
| `owner` | Body | 否 | `string` | 负责人，最大长度 `128`，默认 `""` |
| `pool_id` | Body | 否 | `string` | 限定分配地址池 ID，默认 `""` |
| `requested_by` | Body | 否 | `string` | 申请人，缺省回退为当前用户名 |
| `expires_at` | Body | 否 | `string` | 过期时间，默认 `""` |
| `status` | Body | 否 | `string` | 分配后状态，默认 `allocated` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新分配的 IP 地址对象（`object`，含 `id`、`subnet_id`、`address`、`status`、`revision` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/subnets/prefix-01/allocate-next" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Idempotency-Key: alloc-001" \
  -H "Content-Type: application/json" \
  -d '{"hostname":"web-01","department":"平台研发部","purpose":"service"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/subnets/prefix-01/allocate-next",
    json_body={'hostname': "web-01", 'department': "平台研发部", 'purpose': "service"},
    headers={'Idempotency-Key': "alloc-001"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "ip-03",
  "subnet_id": "prefix-01",
  "address": "198.51.100.21",
  "hostname": "web-01",
  "status": "allocated",
  "revision": 1
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "No available IP addresses in this subnet"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 网段前缀或地址池不存在 |
| `409` | 容器前缀禁止分配、前缀地址空间未解析、地址池禁止本地分配或无可用 IP |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 预留指定 IP 地址（`POST /api/ipam/subnets/{subnet_id}/reserve`）

### 1. 接口描述
- **功能说明**：在指定网段内预留一个具体的主机 IP 地址（固定写入为 `reserved` 状态），支持可选 `pool_id` 与 `Idempotency-Key` 幂等控制。
- **鉴权与权限**：需具备 `ip_address:reserve` 权限；校验网段及可选 `pool_id` 的 `ip_address:reserve` 资源范围权限。
- **限额与约束**：`address` 必选且必须为不含掩码的合法主机 IP；服务端会忽略请求体中的 `status` 字段并强制标记为预留。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/subnets/{subnet_id}/reserve`
- **请求头**：`Content-Type: application/json`；可选 `Idempotency-Key`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subnet_id` | Path | 是 | `string` | 网段前缀 ID |
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键 |
| `address` | Body | 是 | `string` | 待预留的主机 IP（不含 CIDR 掩码） |
| `hostname` | Body | 否 | `string` | 主机名，默认 `""` |
| `device_id` | Body | 否 | `string` | 关联设备 ID，默认 `""` |
| `interface_id` | Body | 否 | `string` | 关联接口 ID，默认 `""` |
| `interface_name` | Body | 否 | `string` | 关联接口名称，默认 `""` |
| `mac_address` | Body | 否 | `string` | MAC 地址，默认 `""` |
| `device_type` | Body | 否 | `string` | 设备类型，默认 `""` |
| `purpose` | Body | 否 | `string` | 用途，默认 `""` |
| `info_point` | Body | 否 | `string` | 信息点，最大长度 `128`，默认 `""` |
| `department` | Body | 否 | `string` | 部门，最大长度 `128`，默认 `""` |
| `owner` | Body | 否 | `string` | 负责人，最大长度 `128`，默认 `""` |
| `pool_id` | Body | 否 | `string` | 归属地址池 ID，默认 `""`（空串转为 `null`） |
| `requested_by` | Body | 否 | `string` | 申请人，缺省取当前用户名 |
| `expires_at` | Body | 否 | `string` | 预留过期时间，默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新预留的 IP 地址对象（`object`，`status="reserved"`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/subnets/prefix-01/reserve" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Idempotency-Key: rsv-001" \
  -H "Content-Type: application/json" \
  -d '{"address":"198.51.100.50","purpose":"vip-expansion","owner":"netops"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/subnets/prefix-01/reserve",
    json_body={
        'address': "198.51.100.50",
        'purpose': "vip-expansion",
        'owner': "netops",
    },
    headers={'Idempotency-Key': "rsv-001"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "ip-04",
  "subnet_id": "prefix-01",
  "address": "198.51.100.50",
  "status": "reserved",
  "revision": 1
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [{ "loc": ["body", "address"], "msg": "Value error, address must be a host IP without a CIDR prefix length" }]
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 网段前缀或地址池不存在 |
| `409` | 地址已被占用或超出网段/地址池范围 |
| `422` | `address` 含掩码或非合法主机 IP |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新 IP 地址记录（`PUT /api/ipam/addresses/{address_id}`）

### 1. 接口描述
- **功能说明**：按乐观锁版本更新指定 IP 地址的主机名、设备/接口绑定、MAC、部门、负责人、所属地址池与生命周期状态（仅更新请求体中显式传入的字段）。
- **鉴权与权限**：需具备 `ip_address:update` 权限；校验原地址所属前缀及目标 `pool_id`（若提供）的 `ip_address:update` 范围权限。
- **限额与约束**：`expected_revision` 必选（`>= 1`）；状态流转须符合 IP 生命周期规则。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/ipam/addresses/{address_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `address_id` | Path | 是 | `string` | IP 地址记录 ID |
| `expected_revision` | Body | 是 | `integer` | 期望乐观锁版本号（`>= 1`） |
| `pool_id` | Body | 否 | `string \| null` | 归属地址池 ID |
| `hostname` | Body | 否 | `string \| null` | 主机名 |
| `device_id` | Body | 否 | `string \| null` | 关联设备 ID |
| `interface_id` | Body | 否 | `string \| null` | 关联接口 ID |
| `interface_name` | Body | 否 | `string \| null` | 关联接口名称 |
| `mac_address` | Body | 否 | `string \| null` | MAC 地址 |
| `device_type` | Body | 否 | `string \| null` | 设备类型 |
| `purpose` | Body | 否 | `string \| null` | 用途 |
| `description` | Body | 否 | `string \| null` | 备注 |
| `info_point` | Body | 否 | `string \| null` | 信息点，最大长度 `128` |
| `department` | Body | 否 | `string \| null` | 部门，最大长度 `128` |
| `owner` | Body | 否 | `string \| null` | 负责人，最大长度 `128` |
| `status` | Body | 否 | `string \| null` | 状态，枚举：`active`、`reserved`、`deprecated`（允许空串） |
| `expires_at` | Body | 否 | `string \| null` | 过期时间 |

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
curl -sS -X PUT "https://<nexora-host>/api/ipam/addresses/ip-02" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"expected_revision":1,"hostname":"db-node-01-prod","owner":"dba-team"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/ipam/addresses/ip-02",
    json_body={
        'expected_revision': 1,
        'hostname': "db-node-01-prod",
        'owner': "dba-team",
    },
)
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
  "detail": "Invalid address lifecycle transition: released -> active"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | IP 地址或目标地址池不存在（`Address not found`） |
| `409` | 乐观锁版本过期、非法状态流转、地址池冲突或父前缀并发变更 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除 IP 地址记录（`DELETE /api/ipam/addresses/{address_id}`）

### 1. 接口描述
- **功能说明**：按乐观锁版本物理删除指定的 IP 地址记录。
- **鉴权与权限**：需具备 `ip_address:delete` 权限及该地址所属前缀的 `ip_address:delete` 资源范围权限。
- **限额与约束**：`expected_revision` 为必选正整数查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ipam/addresses/{address_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `address_id` | Path | 是 | `string` | IP 地址记录 ID |
| `expected_revision` | Query | 是 | `integer` | 期望乐观锁版本号（`>= 1`） |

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
curl -sS -X DELETE "https://<nexora-host>/api/ipam/addresses/ip-02?expected_revision=2" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/ipam/addresses/ip-02", params={'expected_revision': 2})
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
  "detail": "Address not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | IP 地址不存在（`Address not found`） |
| `409` | 乐观锁版本过期或父前缀并发变更 |
| `422` | `expected_revision` 非正整数 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 释放 IP 地址（`POST /api/ipam/addresses/{address_id}/release`）

### 1. 接口描述
- **功能说明**：按乐观锁版本将已分配或预留的 IP 地址状态释放为 `released`，并记录释放人与审计日志。
- **鉴权与权限**：需具备 `ip_address:release` 权限及目标地址所属前缀的 `ip_address:release` 资源范围权限。
- **限额与约束**：`released_by` 缺省时自动取当前登录用户名。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/addresses/{address_id}/release`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `address_id` | Path | 是 | `string` | IP 地址记录 ID |
| `expected_revision` | Body | 是 | `integer` | 期望乐观锁版本号（`>= 1`） |
| `released_by` | Body | 否 | `string` | 释放人，默认 `""`（回退为当前用户名） |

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
curl -sS -X POST "https://<nexora-host>/api/ipam/addresses/ip-03/release" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"expected_revision":1,"released_by":"netops"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/addresses/ip-03/release",
    json_body={'expected_revision': 1, 'released_by': "netops"},
)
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
  "detail": "Address not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | IP 地址不存在（`Address not found`） |
| `409` | 乐观锁版本过期或当前状态不允许释放 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询设备可绑定接口列表（`GET /api/ipam/devices/{device_id}/interfaces`）

### 1. 接口描述
- **功能说明**：查询指定设备用于 IPAM 地址绑定的接口列表，附带每个接口当前已绑定的有效 IP 数组，默认仅返回物理接口（可通过 `include_virtual=true` 包含子接口、Loopback、SVI、Tunnel、LAG 等虚拟接口）。
- **鉴权与权限**：需具备 `ip_address:view` 权限及目标设备所属租户/站点的 `ip_address:view` 资源范围权限。
- **限额与约束**：结果按“物理优先 + 接口自然名称排序”返回。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/devices/{device_id}/interfaces`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID（非空） |
| `include_virtual` | Query | 否 | `boolean` | 是否包含虚拟/逻辑接口，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `device_id` | `string` | 设备 ID |
| `include_virtual` | `boolean` | 是否包含虚拟接口 |
| `total_interfaces` | `integer` | 设备在表中的全部接口总数 |
| `items` | `object[]` | 接口条目数组（每项含 `id`、`interface_name`、`admin_status`、`oper_status`、`speed`、`description`、`interface_type`、`is_virtual`、`bound_ips: string[]`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/devices/dev-core-01/interfaces?include_virtual=true" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/devices/dev-core-01/interfaces",
    params={'include_virtual': True},
)
print(result)
```
- **成功响应示例**：
```json
{
  "device_id": "dev-core-01",
  "include_virtual": true,
  "total_interfaces": 54,
  "items": [
    {
      "id": "if-01",
      "interface_name": "GigabitEthernet1/0/1",
      "admin_status": "up",
      "oper_status": "up",
      "speed": 1000,
      "description": "Uplink",
      "interface_type": "physical",
      "is_virtual": false,
      "bound_ips": ["198.51.100.1"]
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Device not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `400` | `device_id` 为空白字符串（`device_id is required`） |
| `404` | 设备不存在（`Device not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询部门名称自动补全建议（`GET /api/ipam/department-suggestions`）

### 1. 接口描述
- **功能说明**：根据前缀关键字 `q` 从授权可见的 IP 地址记录中去重聚合 `department` 列表，用于表单自动补全。
- **鉴权与权限**：需具备 `ip_address:view` 权限；按用户可见的租户/站点范围过滤。
- **限额与约束**：`q` 最大长度 `64`；`limit` 范围 `1..50`、默认 `30`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/department-suggestions`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 部门名前缀匹配词（忽略大小写），最大长度 `64`，默认 `""` |
| `limit` | Query | 否 | `integer` | 返回条数上限，范围 `1..50`，默认 `30` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `string[]` | 按字母排序的部门名称数组 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/department-suggestions?q=基础&limit=10" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/department-suggestions", params={'q': "基础", 'limit': 10})
print(result)
```
- **成功响应示例**：
```json
{
  "items": ["基础架构部", "基础网络组"]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [{ "loc": ["query", "limit"], "msg": "Input should be less than or equal to 50" }]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 IP 地址池列表（`GET /api/ipam/pools`）

### 1. 接口描述
- **功能说明**：按关键字、状态、所属前缀与管理模式查询 IP 地址池列表，支持可选分页。
- **鉴权与权限**：需具备 `prefix:view` 权限；若指定 `prefix_id` 校验该前缀查看范围，否则按全部授权前缀过滤。
- **限额与约束**：`page` 可选（`>= 1`），`page_size` 范围 `1..100`、默认 `20`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/pools`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 检索地址池名称、前缀或描述，默认 `""` |
| `status` | Query | 否 | `string` | 状态过滤，默认 `""` |
| `prefix_id` | Query | 否 | `string` | 按所属网段前缀 ID 过滤，默认 `""` |
| `management_mode` | Query | 否 | `string` | 管理模式过滤（`local_static`、`reserved`、`external_dhcp`、`external_other`），默认 `""` |
| `page` | Query | 否 | `integer \| null` | 页码（`>= 1`） |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：分页时返回包含 `items`（`object[]`）、`total`（`integer`）、`page`（`integer`）、`page_size`（`integer`）的分页对象；未传 `page` 时返回地址池数组 `object[]`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/pools?prefix_id=prefix-01&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/pools",
    params={'prefix_id': "prefix-01", 'page': 1, 'page_size': 20},
)
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "pool-01",
      "name": "静态服务器池",
      "prefix_id": "prefix-01",
      "start_ip": "198.51.100.20",
      "end_ip": "198.51.100.100",
      "management_mode": "local_static",
      "allocation_allowed": true,
      "status": "active",
      "revision": 1
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Prefix not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 指定的 `prefix_id` 不存在（`Prefix not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 IP 地址池（`POST /api/ipam/pools`）

### 1. 接口描述
- **功能说明**：在指定网段前缀内创建一个 IP 地址池（Range/Pool），支持 `Idempotency-Key` 幂等写入。
- **鉴权与权限**：需具备 `prefix:create` 权限及目标 `prefix_id` 的 `prefix:create` 资源范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；仅 `management_mode="local_static"` 允许 `allocation_allowed=true`，其他模式（`reserved` / `external_dhcp` / `external_other`）必须设 `allocation_allowed=false`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/pools`
- **请求头**：`Content-Type: application/json`；可选 `Idempotency-Key`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键 |
| `name` | Body | 是 | `string` | 地址池名称 |
| `prefix_id` | Body | 是 | `string` | 所属网段前缀 ID |
| `start_ip` | Body | 是 | `string` | 起始 IP（规范化主机 IP） |
| `end_ip` | Body | 是 | `string` | 结束 IP（规范化主机 IP） |
| `management_mode` | Body | 是 | `string` | 管理模式，枚举：`local_static`、`reserved`、`external_dhcp`、`external_other` |
| `allocation_allowed` | Body | 是 | `boolean` | 是否允许本地 IPAM 自动分配（非 `local_static` 模式必须为 `false`） |
| `description` | Body | 否 | `string` | 描述，默认 `""` |
| `status` | Body | 否 | `string` | 状态，默认 `active` |
| `mark_populated` | Body | 否 | `boolean` | 是否标记为已填充，默认 `false` |
| `mark_utilized` | Body | 否 | `boolean` | 是否标记为已占用计入利用率，默认 `false` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的 IP 地址池对象（`object`，含 `id`、`name`、`prefix_id`、`start_ip`、`end_ip`、`management_mode`、`allocation_allowed`、`revision` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/pools" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Idempotency-Key: pool-create-001" \
  -H "Content-Type: application/json" \
  -d '{"name":"静态服务器池","prefix_id":"prefix-01","start_ip":"198.51.100.20","end_ip":"198.51.100.100","management_mode":"local_static","allocation_allowed":true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/pools",
    json_body={
        'name': "静态服务器池",
        'prefix_id': "prefix-01",
        'start_ip': "198.51.100.20",
        'end_ip': "198.51.100.100",
        'management_mode': "local_static",
        'allocation_allowed': True,
    },
    headers={'Idempotency-Key': "pool-create-001"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "pool-01",
  "name": "静态服务器池",
  "prefix_id": "prefix-01",
  "start_ip": "198.51.100.20",
  "end_ip": "198.51.100.100",
  "management_mode": "local_static",
  "allocation_allowed": true,
  "status": "active",
  "revision": 1
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [{ "loc": ["body"], "msg": "Value error, reserved and external pools must not allow local allocation" }]
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 所属网段前缀不存在（`Prefix not found`） |
| `409` | 地址池范围超出前缀、与已有地址池重叠、前缀地址空间未解析或幂等键冲突 |
| `422` | `management_mode` 与 `allocation_allowed` 策略冲突，或起止 IP 格式非法 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新 IP 地址池（`PUT /api/ipam/pools/{pool_id}`）

### 1. 接口描述
- **功能说明**：按乐观锁版本更新指定 IP 地址池的名称、范围、管理策略、状态或所属前缀（仅更新非 `null` 字段）。
- **鉴权与权限**：需具备 `prefix:update` 权限；校验原地址池所属前缀及目标 `prefix_id`（若提供）的 `prefix:update` 范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；`expected_revision` 必选（`>= 1`）；不允许通过本接口直接跨地址空间迁移地址池。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/ipam/pools/{pool_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `pool_id` | Path | 是 | `string` | IP 地址池 ID |
| `expected_revision` | Body | 是 | `integer` | 期望乐观锁版本号（`>= 1`） |
| `name` | Body | 否 | `string \| null` | 名称 |
| `prefix_id` | Body | 否 | `string \| null` | 所属前缀 ID |
| `start_ip` | Body | 否 | `string \| null` | 起始 IP |
| `end_ip` | Body | 否 | `string \| null` | 结束 IP |
| `management_mode` | Body | 否 | `string \| null` | 管理模式，枚举：`local_static`、`reserved`、`external_dhcp`、`external_other` |
| `allocation_allowed` | Body | 否 | `boolean \| null` | 是否允许本地分配（修改模式时需同步传入） |
| `mark_populated` | Body | 否 | `boolean \| null` | 是否标记为已填充 |
| `mark_utilized` | Body | 否 | `boolean \| null` | 是否标记为已占用 |
| `description` | Body | 否 | `string \| null` | 描述 |
| `status` | Body | 否 | `string \| null` | 状态 |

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
curl -sS -X PUT "https://<nexora-host>/api/ipam/pools/pool-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"expected_revision":1,"end_ip":"198.51.100.120","description":"扩容静态池"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/ipam/pools/pool-01",
    json_body={
        'expected_revision': 1,
        'end_ip': "198.51.100.120",
        'description': "扩容静态池",
    },
)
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
  "detail": "Update management_mode and allocation_allowed together"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 地址池或目标前缀不存在（`IP Pool not found`） |
| `409` | 版本过期、跨地址空间移动被拒、范围冲突或 `management_mode` 与 `allocation_allowed` 未同步更新 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除 IP 地址池（`DELETE /api/ipam/pools/{pool_id}`）

### 1. 接口描述
- **功能说明**：按乐观锁版本删除指定 IP 地址池。
- **鉴权与权限**：需具备 `prefix:delete` 权限及该地址池所属前缀的 `prefix:delete` 资源范围权限。
- **限额与约束**：若地址池中仍有显式绑定的 IP 地址，删除将被拒绝（`409`）。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ipam/pools/{pool_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `pool_id` | Path | 是 | `string` | IP 地址池 ID |
| `expected_revision` | Query | 是 | `integer` | 期望乐观锁版本号（`>= 1`） |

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
curl -sS -X DELETE "https://<nexora-host>/api/ipam/pools/pool-01?expected_revision=2" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/ipam/pools/pool-01", params={'expected_revision': 2})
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
  "detail": "Pool has explicitly assigned IP addresses; clear those assignments before deleting"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 地址池不存在（`IP Pool not found`） |
| `409` | 地址池仍关联显式分配的 IP 地址，或 `expected_revision` 过期 |
| `422` | `expected_revision` 非正整数 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询虚拟 IP（VIP）列表（`GET /api/ipam/vips`）

### 1. 接口描述
- **功能说明**：按关键字、VIP 类型、状态及所属网段前缀查询虚拟 IP 列表，支持可选分页；未指定 `prefix_id` 时同步包含当前用户可见租户下待绑定前缀的遗留 VIP。
- **鉴权与权限**：需具备 `prefix:view` 权限；若指定 `prefix_id` 校验该前缀查看权限，否则按授权前缀与可见租户过滤。
- **限额与约束**：`page` 可选（`>= 1`），`page_size` 范围 `1..100`、默认 `20`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/vips`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 检索 VIP 地址或描述，默认 `""` |
| `vip_type` | Query | 否 | `string` | VIP 类型过滤，默认 `""` |
| `status` | Query | 否 | `string` | 状态过滤，默认 `""` |
| `prefix_id` | Query | 否 | `string` | 按所属网段前缀 ID 过滤，默认 `""` |
| `page` | Query | 否 | `integer \| null` | 页码（`>= 1`） |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：分页时返回包含 `items`（`object[]`）、`total`（`integer`）、`page`（`integer`）、`page_size`（`integer`）的分页对象；未传 `page` 时返回 VIP 对象数组 `object[]`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/vips?prefix_id=prefix-01&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ipam/vips",
    params={'prefix_id': "prefix-01", 'page': 1, 'page_size': 20},
)
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "vip-01",
      "address": "198.51.100.254",
      "vip_type": "vrrp",
      "prefix_id": "prefix-01",
      "status": "active",
      "revision": 1
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Prefix not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 指定的 `prefix_id` 不存在（`Prefix not found`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建虚拟 IP（VIP）（`POST /api/ipam/vips`）

### 1. 接口描述
- **功能说明**：在指定网段前缀下创建一条虚拟 IP 记录（支持 VRRP/HSRP/SLB/Anycast 等类型），支持 `Idempotency-Key` 幂等控制。
- **鉴权与权限**：需具备 `prefix:create` 权限及目标 `prefix_id` 的 `prefix:create` 资源范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；`address` 必须为不含 CIDR 掩码的合法主机 IP。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/vips`
- **请求头**：`Content-Type: application/json`；可选 `Idempotency-Key`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键 |
| `address` | Body | 是 | `string` | VIP 主机 IP（不含掩码） |
| `vip_type` | Body | 是 | `string` | VIP 类型（如 `vrrp`、`hsrp`、`slb`、`anycast`） |
| `prefix_id` | Body | 是 | `string` | 所属网段前缀 ID |
| `device_id` | Body | 否 | `string \| null` | 主设备 ID |
| `backup_device_id` | Body | 否 | `string \| null` | 备设备 ID |
| `interface_name` | Body | 否 | `string` | 接口名称，默认 `""` |
| `description` | Body | 否 | `string` | 描述，默认 `""` |
| `real_servers` | Body | 否 | `string` | 后端真实服务器说明，默认 `""` |
| `status` | Body | 否 | `string` | 状态，默认 `active` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的 VIP 对象（`object`，含 `id`、`address`、`vip_type`、`prefix_id`、`status`、`revision` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/vips" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Idempotency-Key: vip-create-001" \
  -H "Content-Type: application/json" \
  -d '{"address":"198.51.100.254","vip_type":"vrrp","prefix_id":"prefix-01","device_id":"dev-core-01","backup_device_id":"dev-core-02","interface_name":"Vlanif100"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/vips",
    json_body={
        'address': "198.51.100.254",
        'vip_type': "vrrp",
        'prefix_id': "prefix-01",
        'device_id': "dev-core-01",
        'backup_device_id': "dev-core-02",
        'interface_name': "Vlanif100",
    },
    headers={'Idempotency-Key': "vip-create-001"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "vip-01",
  "address": "198.51.100.254",
  "vip_type": "vrrp",
  "prefix_id": "prefix-01",
  "status": "active",
  "revision": 1
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "VIP tenant must match the selected Prefix tenant"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 所属前缀不存在（`Prefix not found`） |
| `409` | VIP 地址冲突、不在所属前缀范围内、租户不匹配或幂等键冲突 |
| `422` | `address` 含掩码或非合法主机 IP |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新虚拟 IP（VIP）（`PUT /api/ipam/vips/{vip_id}`）

### 1. 接口描述
- **功能说明**：按乐观锁版本更新指定 VIP 的地址、类型、所属前缀、主备设备或状态（仅更新非 `null` 字段）。
- **鉴权与权限**：需具备 `prefix:update` 权限；校验原 VIP 所属范围及目标 `prefix_id`（若提供）的 `prefix:update` 范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；`expected_revision` 必选（`>= 1`）。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/ipam/vips/{vip_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vip_id` | Path | 是 | `string` | VIP 记录 ID |
| `expected_revision` | Body | 是 | `integer` | 期望乐观锁版本号（`>= 1`） |
| `address` | Body | 否 | `string \| null` | VIP 主机 IP（不含掩码） |
| `vip_type` | Body | 否 | `string \| null` | VIP 类型 |
| `prefix_id` | Body | 否 | `string \| null` | 所属网段前缀 ID |
| `device_id` | Body | 否 | `string \| null` | 主设备 ID |
| `backup_device_id` | Body | 否 | `string \| null` | 备设备 ID |
| `interface_name` | Body | 否 | `string \| null` | 接口名称 |
| `description` | Body | 否 | `string \| null` | 描述 |
| `real_servers` | Body | 否 | `string \| null` | 后端服务器说明 |
| `status` | Body | 否 | `string \| null` | 状态 |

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
curl -sS -X PUT "https://<nexora-host>/api/ipam/vips/vip-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"expected_revision":1,"description":"核心网关 VRRP VIP"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/ipam/vips/vip-01",
    json_body={'expected_revision': 1, 'description': "核心网关 VRRP VIP"},
)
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
  "detail": "Select an explicitly scoped Prefix before changing a legacy pending VIP"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | VIP 或目标前缀不存在（`VIP not found`） |
| `409` | 版本过期、遗留未绑定 VIP 需先指定显式前缀，或地址冲突 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除虚拟 IP（VIP）（`DELETE /api/ipam/vips/{vip_id}`）

### 1. 接口描述
- **功能说明**：按乐观锁版本删除指定 VIP 记录。
- **鉴权与权限**：需具备 `prefix:delete` 权限及该 VIP 所属范围的 `prefix:delete` 资源范围权限。
- **限额与约束**：若 VIP 仍关联在 FHRP 或 Anycast 组上，必须先解除关联再删除。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ipam/vips/{vip_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vip_id` | Path | 是 | `string` | VIP 记录 ID |
| `expected_revision` | Query | 是 | `integer` | 期望乐观锁版本号（`>= 1`） |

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
curl -sS -X DELETE "https://<nexora-host>/api/ipam/vips/vip-01?expected_revision=2" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/ipam/vips/vip-01", params={'expected_revision': 2})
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
  "detail": "Cannot delete a VIP while it is linked to an FHRP or Anycast group; detach it first"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | VIP 不存在（`VIP not found`） |
| `409` | VIP 仍绑定在 FHRP/Anycast 组，或 `expected_revision` 过期 |
| `422` | `expected_revision` 非正整数 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 DHCP 租约列表（`GET /api/ipam/leases`）

### 1. 接口描述
- **功能说明**：查询授权地址池及可见租户下未绑定池的 DHCP 租约记录，支持关键字、租约状态过滤与可选分页。
- **鉴权与权限**：需具备 `Viewer` 及以上角色；按用户可见地址池及可见租户范围过滤。
- **限额与约束**：`page` 可选（`>= 1`），`page_size` 范围 `1..100`、默认 `20`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ipam/leases`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 检索租约 IP、MAC 或主机名，默认 `""` |
| `state` | Query | 否 | `string` | 租约状态过滤，默认 `""` |
| `page` | Query | 否 | `integer \| null` | 页码（`>= 1`） |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：分页时返回包含 `items`（`object[]`）、`total`（`integer`）、`page`（`integer`）、`page_size`（`integer`）的分页对象；未传 `page` 时返回租约对象数组 `object[]`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ipam/leases?state=active&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ipam/leases", params={'state': "active", 'page': 1, 'page_size': 20})
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "lease-01",
      "address": "198.51.100.150",
      "mac_address": "00:11:22:33:44:77",
      "pool_id": "pool-dhcp-01",
      "hostname": "pc-01",
      "dhcp_server": "dhcp-dc1",
      "lease_state": "active",
      "revision": 1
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
  "detail": "Insufficient role"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 DHCP 租约（`POST /api/ipam/leases`）

### 1. 接口描述
- **功能说明**：登记一条 DHCP 租约记录（可关联外部 DHCP 地址池与外部唯一键 `external_id`），支持 `Idempotency-Key` 幂等写入。
- **鉴权与权限**：需具备 `Operator` 及以上角色；若指定 `pool_id` 校验该地址池所属前缀的 `prefix:create` 范围，否则校验当前写租户的 `prefix:create` 范围。
- **限额与约束**：严格字段校验（`extra="forbid"`）；传入 `external_id` 时必须同时提供 `dhcp_server`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ipam/leases`
- **请求头**：`Content-Type: application/json`；可选 `Idempotency-Key`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `Idempotency-Key` | Header | 否 | `string` | 幂等请求键 |
| `address` | Body | 是 | `string` | 租约主机 IP（不含掩码） |
| `mac_address` | Body | 是 | `string` | 客户端 MAC 地址（12 位十六进制） |
| `pool_id` | Body | 否 | `string \| null` | 所属地址池 ID |
| `external_id` | Body | 否 | `string \| null` | 外部 DHCP 系统租约 ID（提供时必须填写 `dhcp_server`） |
| `hostname` | Body | 否 | `string` | 客户端主机名，默认 `""` |
| `dhcp_server` | Body | 否 | `string` | DHCP 服务器标识，默认 `""` |
| `lease_state` | Body | 否 | `string` | 租约状态，默认 `active` |
| `lease_start` | Body | 否 | `string` | 租约开始时间，默认 `""` |
| `lease_end` | Body | 否 | `string` | 租约到期时间，默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的 DHCP 租约对象（`object`，含 `id`、`address`、`mac_address`、`pool_id`、`lease_state`、`revision` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ipam/leases" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Idempotency-Key: lease-create-001" \
  -H "Content-Type: application/json" \
  -d '{"address":"198.51.100.150","mac_address":"00:11:22:33:44:77","pool_id":"pool-dhcp-01","dhcp_server":"dhcp-dc1","external_id":"kea-1001","hostname":"pc-01"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ipam/leases",
    json_body={
        'address': "198.51.100.150",
        'mac_address': "00:11:22:33:44:77",
        'pool_id': "pool-dhcp-01",
        'dhcp_server': "dhcp-dc1",
        'external_id': "kea-1001",
        'hostname': "pc-01",
    },
    headers={'Idempotency-Key': "lease-create-001"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "lease-01",
  "address": "198.51.100.150",
  "mac_address": "00:11:22:33:44:77",
  "pool_id": "pool-dhcp-01",
  "dhcp_server": "dhcp-dc1",
  "external_id": "kea-1001",
  "lease_state": "active",
  "revision": 1
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "A DHCP server/source is required when external_id is supplied"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 指定的 `pool_id` 不存在（`IP Pool not found`） |
| `409` | 提供 `external_id` 但缺少 `dhcp_server`、`external_id` 已绑定至其他地址池/空间或租约冲突 |
| `422` | `address` 含掩码或 `mac_address` 格式非法 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新 DHCP 租约（`PUT /api/ipam/leases/{lease_id}`）

### 1. 接口描述
- **功能说明**：按乐观锁版本更新指定 DHCP 租约的地址、MAC、所属地址池、状态或租期（仅更新请求体中显式传入的字段）。
- **鉴权与权限**：需具备 `Operator` 及以上角色；校验原租约及目标 `pool_id`（若提供）的 `prefix:update` 范围权限。
- **限额与约束**：严格字段校验（`extra="forbid"`）；`expected_revision` 必选（`>= 1`）。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/ipam/leases/{lease_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `lease_id` | Path | 是 | `string` | DHCP 租约 ID |
| `expected_revision` | Body | 是 | `integer` | 期望乐观锁版本号（`>= 1`） |
| `address` | Body | 否 | `string \| null` | 租约主机 IP（不含掩码） |
| `mac_address` | Body | 否 | `string \| null` | MAC 地址 |
| `pool_id` | Body | 否 | `string \| null` | 所属地址池 ID |
| `external_id` | Body | 否 | `string \| null` | 外部系统租约 ID |
| `hostname` | Body | 否 | `string \| null` | 客户端主机名 |
| `dhcp_server` | Body | 否 | `string \| null` | DHCP 服务器标识 |
| `lease_state` | Body | 否 | `string \| null` | 租约状态 |
| `lease_start` | Body | 否 | `string \| null` | 租约开始时间 |
| `lease_end` | Body | 否 | `string \| null` | 租约到期时间 |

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
curl -sS -X PUT "https://<nexora-host>/api/ipam/leases/lease-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"expected_revision":1,"lease_state":"expired"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/ipam/leases/lease-01",
    json_body={'expected_revision': 1, 'lease_state': "expired"},
)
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
  "detail": "DHCP external_id is already used by another lease"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | 租约或目标地址池不存在（`DHCP Lease not found`） |
| `409` | 版本过期、`external_id` 缺少 `dhcp_server` 或与其他租约冲突 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除 DHCP 租约（`DELETE /api/ipam/leases/{lease_id}`）

### 1. 接口描述
- **功能说明**：按乐观锁版本删除指定 DHCP 租约记录。
- **鉴权与权限**：需具备 `Administrator` 角色及该租约所属范围的 `prefix:delete` 资源范围权限。
- **限额与约束**：`expected_revision` 为必选正整数查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ipam/leases/{lease_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `lease_id` | Path | 是 | `string` | DHCP 租约 ID |
| `expected_revision` | Query | 是 | `integer` | 期望乐观锁版本号（`>= 1`） |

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
curl -sS -X DELETE "https://<nexora-host>/api/ipam/leases/lease-01?expected_revision=2" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/ipam/leases/lease-01", params={'expected_revision': 2})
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
  "detail": "DHCP Lease not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 说明 |
|---|---|
| `404` | DHCP 租约不存在（`DHCP Lease not found`） |
| `409` | 乐观锁版本过期 |
| `422` | `expected_revision` 非正整数 |

公共错误码参见 [error-codes.md](../../error-codes.md)。
