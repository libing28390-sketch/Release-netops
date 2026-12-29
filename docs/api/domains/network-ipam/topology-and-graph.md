# 网络拓扑、图标库与知识图谱接口

本文件覆盖拓扑发现、证据图谱、人工覆盖、影响面分析与路径验证（`backend/api/topology.py`，18 个接口）、可复用拓扑设备图标管理（`backend/api/topology_icons.py`，5 个接口）以及网络知识图谱检索与寻路（`backend/api/graph.py`，3 个接口），共 26 个接口。公共认证与会话约定参见 [authentication.md](../../authentication.md)，公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 触发网络拓扑发现（`POST /api/topology/discover`）

### 1. 接口描述
- **功能说明**：按全网（`full`）、单站点（`site`）或指定设备列表（`devices`）范围在后台启动拓扑发现任务；支持 `Idempotency-Key` 幂等重放与分布式发现租约互斥。
- **鉴权与权限**：需 `Operator` 及以上角色，按租户与站点/设备组范围过滤候选设备。
- **限额与约束**：`device_ids` 上限 500；同一时刻仅允许一个活跃拓扑发现租约，并发触发返回 `409 topology_discovery_active`；相同 `Idempotency-Key` 绑定不同范围返回 `409 topology_idempotency_conflict`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/topology/discover`
- **请求头**：
  - `Idempotency-Key`（可选）：幂等重放键。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `Idempotency-Key` | Header | 否 | `string` | 幂等键，同范围重放返回已有任务信息，异范围返回 `409` |
| `scope` | Body | 否 | `string` | 发现范围，默认 `"full"`，枚举：`full`、`site`、`devices` |
| `site_id` | Body | 否 | `string` | 站点 ID，默认 `""`（仅 `scope="site"` 时必传，其他范围禁止传入） |
| `device_ids` | Body | 否 | `string[]` | 设备 ID 列表，默认 `[]`，最大 500 项（仅 `scope="devices"` 时必传，其他范围禁止传入） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 受理状态，如 `"Discovery started in background"` 或 `"Discovery request already completed"` |
| `run_id` | `string` | 拓扑发现运行 ID |
| `device_count` | `integer` | 本次入选发现的设备数量 |
| `excluded_device_count` | `integer` | 因离线或无管理 IP 等被排除的设备数量 |
| `scope` | `string \| null` | 生效发现范围（运行中返回） |
| `site_id` | `string \| null` | 解析后的站点 ID（运行中返回） |
| `run_status` | `string \| null` | 幂等命中已结束任务时返回终态 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/topology/discover" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: topo-site-dc1-20261229" \
  -d '{"scope": "site", "site_id": "site-dc1"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/topology/discover",
    json_body={'scope': "site", 'site_id': "site-dc1"},
    headers={'Idempotency-Key': "topo-site-dc1-20261229"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "status": "Discovery started in background",
  "run_id": "trun-01j8topo01",
  "device_count": 24,
  "excluded_device_count": 2,
  "scope": "site",
  "site_id": "site-dc1"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "topology_discovery_active",
    "message": "Another topology discovery is already running."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `topology_scope_empty` | 范围内没有具备管理 IP 的在线设备 |
| `409` | `topology_discovery_active` | 已有拓扑发现任务正在运行 |
| `409` | `topology_idempotency_conflict` | `Idempotency-Key` 已被其他发现范围占用 |
| `422` | `topology_scope_invalid` / `topology_site_required` / `topology_device_ids_required` / `topology_full_scope_has_selectors` / `topology_site_scope_has_device_ids` / `topology_device_scope_has_site_id` / `topology_site_not_found` | 范围与选择器组合非法或站点不存在 |

---

## 查询网络拓扑链路集合（`GET /api/topology/links`）

### 1. 接口描述
- **功能说明**：获取当前授权范围内的已纳管设备链路、节点元数据、未纳管邻居及实时采集状态；优先读聚合表并在需要时回退到证据图谱物理链路，结果带短期读缓存。
- **鉴权与权限**：需 `Viewer` 及以上角色，按租户、站点、机柜与设备组权限过滤。
- **限额与约束**：`limit` 可选范围 `1..20000`；`rack_id` 最大 128 字符（支持机柜 ID 或 `rack_code`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/topology/links`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer \| null` | 返回链路条数上限，范围 `1..20000` |
| `site_id` | Query | 否 | `string \| null` | 按站点 ID/编码过滤 |
| `rack_id` | Query | 否 | `string \| null` | 按机柜 ID 或 `rack_code` 过滤（最大 128 字符） |
| `include_stale` | Query | 否 | `boolean` | 是否包含过期链路，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `links` | `object[]` | 已纳管设备之间的拓扑链路列表（附证据装饰） |
| `node_metadata` | `object` | 以设备 ID 为键的节点元数据映射 |
| `unmanaged_nodes` | `object[]` | 发现到的未纳管邻居节点列表 |
| `unmanaged_links` | `object[]` | 指向未纳管邻居的链路列表 |
| `truncated` | `boolean` | 是否因 `limit` 发生截断 |
| `limit` | `integer \| null` | 请求生效的链路数量上限 |
| `graph_read_model` | `string` | 读取来源：`legacy_topology_links_aggregation`、`evidence_graph_fallback` 或 `evidence_graph_physical_fallback` |
| `device_collection_status` | `object` | 各设备实时拓扑采集状态映射 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/topology/links?site_id=site-dc1&limit=500&include_stale=false" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/topology/links",
    params={'site_id': "site-dc1", 'limit': 500, 'include_stale': False},
)
print(result)
```
- **成功响应示例**：
```json
{
  "links": [
    {
      "link_key": "dev-core-01:Hu1/0/1--dev-acc-03:Hu1/0/49",
      "source_device_id": "dev-core-01",
      "target_device_id": "dev-acc-03",
      "source_interface": "HundredGigE1/0/1",
      "target_interface": "HundredGigE1/0/49"
    }
  ],
  "node_metadata": {},
  "unmanaged_nodes": [],
  "unmanaged_links": [],
  "truncated": false,
  "limit": 500,
  "graph_read_model": "legacy_topology_links_aggregation",
  "device_collection_status": {}
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Rack not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `403` | 站点/机柜范围越权详情 | 请求了超出授权范围的 `site_id` 或 `rack_id` |
| `404` | `Rack not found` | 指定的 `rack_id` 不存在 |

---

## 查询拓扑站点汇总（`GET /api/topology/sites`）

### 1. 接口描述
- **功能说明**：获取当前用户授权范围内各站点的拓扑设备与链路汇总信息（带读缓存）。
- **鉴权与权限**：需 `Viewer` 及以上角色，自动按租户、站点与设备组权限计算可见站点集合。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/topology/sites`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 各站点拓扑汇总列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/topology/sites" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/topology/sites")
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "site_id": "site-dc1",
      "site_name": "上海一区机房",
      "device_count": 24,
      "link_count": 46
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

## 查询拓扑生成与采集状态（`GET /api/topology/generation-status`）

### 1. 接口描述
- **功能说明**：查询当前授权设备范围内的拓扑生成进度、最近发现任务与采集状态摘要。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/topology/generation-status`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：拓扑生成状态摘要对象（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/topology/generation-status" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/topology/generation-status")
print(result)
```
- **成功响应示例**：
```json
{
  "running": false,
  "last_run_id": "trun-01j8topo01",
  "last_completed_at": "2026-12-29T05:45:00Z"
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

## 读取当前用户拓扑画布布局（`GET /api/topology/layout`）

### 1. 接口描述
- **功能说明**：读取当前登录用户在 `topology_layouts` 中保存的个人拓扑画布坐标布局。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：未保存过布局时返回 `{"layout": {}, "updated_at": null}`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/topology/layout`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `layout` | `object` | 画布布局 JSON 对象 |
| `updated_at` | `string \| null` | 最近保存时间（UTC ISO-8601），未保存时为 `null` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/topology/layout" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/topology/layout")
print(result)
```
- **成功响应示例**：
```json
{
  "layout": {
    "dev-core-01": {"x": 240, "y": 120}
  },
  "updated_at": "2026-12-29T05:10:00+00:00"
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

## 保存当前用户拓扑画布布局（`PUT /api/topology/layout`）

### 1. 接口描述
- **功能说明**：幂等保存或覆盖当前登录用户的个人拓扑画布布局。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：请求体必须包含可 JSON 序列化的 `layout` 字段。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/topology/layout`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `layout` | Body | 是 | `object` | 拓扑节点坐标与分组布局 JSON 对象 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `updated_at` | `string` | 保存时间（UTC ISO-8601） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/topology/layout" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"layout": {"dev-core-01": {"x": 240, "y": 120}}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/topology/layout",
    json_body={
        'layout': {
            'dev-core-01': {'x': 240, 'y': 120},
        },
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "updated_at": "2026-12-29T06:20:00+00:00"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "layout is required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `400` | `layout is required` / `layout is not JSON serializable: ...` | 缺少 `layout` 字段或内容不可序列化 |

---

## 查询拓扑发现运行历史列表（`GET /api/topology/discovery-runs`）

### 1. 接口描述
- **功能说明**：按时间倒序列出当前授权设备范围可见的拓扑发现任务记录。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：`limit` 默认 `20`，服务端自动钳制在 `1..100`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/topology/discovery-runs`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `20`（服务端限制在 `1..100`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：发现任务列表对象或数组（`object` / `object[]`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/topology/discovery-runs?limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/topology/discovery-runs", params={'limit': 20})
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "trun-01j8topo01",
      "scope": "site",
      "site_id": "site-dc1",
      "status": "completed",
      "total_devices": 24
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

## 查询单个拓扑发现运行详情（`GET /api/topology/discovery-runs/{run_id}`）

### 1. 接口描述
- **功能说明**：查询指定拓扑发现任务的整体状态及分页的逐设备采集结果明细。
- **鉴权与权限**：需 `Viewer` 及以上角色，按授权设备过滤。
- **限额与约束**：`device_limit` 范围 `1..500`（默认 `100`），`device_offset >= 0`（默认 `0`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/topology/discovery-runs/{run_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | 拓扑发现运行 ID |
| `device_limit` | Query | 否 | `integer` | 逐设备结果每页条数，默认 `100`，范围 `1..500` |
| `device_offset` | Query | 否 | `integer` | 逐设备结果分页偏移量，默认 `0`，最小 `0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：包含 `run` 任务元数据与分页设备结果的对象（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/topology/discovery-runs/trun-01j8topo01?device_limit=100&device_offset=0" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/topology/discovery-runs/trun-01j8topo01",
    params={'device_limit': 100, 'device_offset': 0},
)
print(result)
```
- **成功响应示例**：
```json
{
  "run": {
    "id": "trun-01j8topo01",
    "status": "completed",
    "total_devices": 24
  },
  "devices": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Topology discovery run not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `Topology discovery run not found` | 发现任务不存在或不在授权范围内 |

---

## 查询拓扑发现运行证据明细（`GET /api/topology/discovery-runs/{run_id}/evidence`）

### 1. 接口描述
- **功能说明**：分页检索某次拓扑发现任务采集到的 LLDP/CDP/ARP/路由邻接原始证据与匹配状态。
- **鉴权与权限**：需 `Viewer` 及以上角色，按授权设备过滤。
- **限额与约束**：`limit` 范围 `1..500`（默认 `100`），`offset >= 0`（默认 `0`），可选包含原始报文（`include_raw`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/topology/discovery-runs/{run_id}/evidence`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | 拓扑发现运行 ID |
| `limit` | Query | 否 | `integer` | 每页条数，默认 `100`，范围 `1..500` |
| `offset` | Query | 否 | `integer` | 分页偏移量，默认 `0`，最小 `0` |
| `match_status` | Query | 否 | `string \| null` | 按邻居匹配状态筛选 |
| `include_raw` | Query | 否 | `boolean` | 是否附带原始证据载荷，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：证据分页结果对象（`object`，含证据条目列表与计数）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/topology/discovery-runs/trun-01j8topo01/evidence?limit=50&include_raw=false" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/topology/discovery-runs/trun-01j8topo01/evidence",
    params={'limit': 50, 'include_raw': False},
)
print(result)
```
- **成功响应示例**：
```json
{
  "run_id": "trun-01j8topo01",
  "total": 1,
  "items": [
    {
      "source_device_id": "dev-core-01",
      "protocol": "lldp",
      "match_status": "matched"
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Topology discovery run not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `Topology discovery run not found` | 发现任务不存在或不可访问 |

---

## 取消拓扑发现运行任务（`POST /api/topology/discovery-runs/{run_id}/cancel`）

### 1. 接口描述
- **功能说明**：向正在执行或排队中的拓扑发现任务发送取消请求。
- **鉴权与权限**：需 `Operator` 及以上角色，按授权设备校验任务可见性。
- **限额与约束**：若任务不存在、越权或已处于不可取消终态则返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/topology/discovery-runs/{run_id}/cancel`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | 拓扑发现运行 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `run_id` | `string` | 拓扑发现运行 ID |
| `status` | `string` | 固定为 `"cancelling"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/topology/discovery-runs/trun-01j8topo01/cancel" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/topology/discovery-runs/trun-01j8topo01/cancel")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "run_id": "trun-01j8topo01",
  "status": "cancelling"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Topology discovery run not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `Topology discovery run not found` | 任务不存在、越权或无法取消 |

---

## 查询证据驱动拓扑图谱（`GET /api/topology/graph`）

### 1. 接口描述
- **功能说明**：按视图维度（物理、L2、L3、逻辑、站点、外部、带外或全量）查询多维证据拓扑图谱（含节点、边、分组与置信度），自动确保证据图谱已同步。
- **鉴权与权限**：需 `Viewer` 及以上角色；租户隔离启用时非 `Administrator` 不可跨租户查询（越租户返回 `403`），并受站点与设备组权限过滤。
- **限额与约束**：`view` 枚举为 `all|physical|l2|l3|logical|site|external|oob`（默认 `all`）；`limit` 范围 `1..20000`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/topology/graph`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `view` | Query | 否 | `string` | 视图类型，默认 `"all"`，枚举：`all`、`physical`、`l2`、`l3`、`logical`、`site`、`external`、`oob` |
| `site_id` | Query | 否 | `string \| null` | 站点 ID 过滤 |
| `limit` | Query | 否 | `integer \| null` | 边/元素数量上限，范围 `1..20000` |
| `include_stale` | Query | 否 | `boolean` | 是否包含过期节点与边，默认 `false` |
| `tenant_id` | Query | 否 | `string \| null` | 租户 ID（非管理员不可指定其他租户） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：证据图谱 JSON 对象（`object`，含 `nodes`、`edges`、`groups` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/topology/graph?view=physical&site_id=site-dc1&limit=1000" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/topology/graph",
    params={'view': "physical", 'site_id': "site-dc1", 'limit': 1000},
)
print(result)
```
- **成功响应示例**：
```json
{
  "view": "physical",
  "nodes": [],
  "edges": [],
  "groups": []
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Topology tenant access denied"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `403` | `Topology tenant access denied` | 非管理员请求了其他租户的拓扑图谱 |

---

## 重建证据拓扑图谱（`POST /api/topology/graph/rebuild`）

### 1. 接口描述
- **功能说明**：基于提交的节点与观测证据列表重新构建并持久化当前写入租户的证据拓扑图谱，同时清空拓扑读缓存。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：`nodes` 与 `observations` 缺省均视为空数组 `[]`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/topology/graph/rebuild`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `nodes` | Body | 否 | `object[]` | 图谱节点定义列表，默认 `[]` |
| `observations` | Body | 否 | `object[]` | 邻接/链路观测证据列表，默认 `[]` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：包含 `success: true` 及持久化计数（如节点数、边数等）的对象（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/topology/graph/rebuild" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"nodes": [], "observations": []}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/topology/graph/rebuild", json_body={'nodes': [], 'observations': []})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "nodes": 0,
  "edges": 0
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

## 查询图谱单条边的证据链（`GET /api/topology/graph/edges/{edge_id}/evidence`）

### 1. 接口描述
- **功能说明**：查询支撑指定证据拓扑边（`edge_id`）的多源观测证据列表（LLDP/CDP/BGP/ARP/人工确认等）。
- **鉴权与权限**：需 `Viewer` 及以上角色，受租户隔离与授权设备范围过滤。
- **限额与约束**：`limit` 范围 `1..1000`（默认 `200`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/topology/graph/edges/{edge_id}/evidence`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `edge_id` | Path | 是 | `string` | 拓扑边 ID |
| `tenant_id` | Query | 否 | `string \| null` | 租户 ID |
| `limit` | Query | 否 | `integer` | 返回证据上限，默认 `200`，范围 `1..1000` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `edge_id` | `string` | 拓扑边 ID |
| `items` | `object[]` | 关联观测证据条目列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/topology/graph/edges/edge-01/evidence?limit=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/topology/graph/edges/edge-01/evidence", params={'limit': 50})
print(result)
```
- **成功响应示例**：
```json
{
  "edge_id": "edge-01",
  "items": [
    {
      "source": "lldp",
      "confidence": 0.95,
      "observed_at": "2026-12-29T05:45:00Z"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Topology tenant access denied"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `403` | `Topology tenant access denied` | 跨租户访问被拒 |

---

## 查询拓扑图谱变更历史（`GET /api/topology/graph/history`）

### 1. 接口描述
- **功能说明**：分页查询拓扑节点、边及人工覆写事件的变更审计历史。
- **鉴权与权限**：需 `Viewer` 及以上角色，受租户与授权设备过滤。
- **限额与约束**：`limit` 范围 `1..1000`（默认 `100`），`offset >= 0`（默认 `0`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/topology/graph/history`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tenant_id` | Query | 否 | `string \| null` | 租户 ID |
| `edge_id` | Query | 否 | `string \| null` | 按边 ID 筛选 |
| `node_id` | Query | 否 | `string \| null` | 按节点 ID 筛选 |
| `event_type` | Query | 否 | `string \| null` | 按事件类型筛选 |
| `limit` | Query | 否 | `integer` | 每页条数，默认 `100`，范围 `1..1000` |
| `offset` | Query | 否 | `integer` | 分页偏移量，默认 `0`，最小 `0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：拓扑变更历史分页对象（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/topology/graph/history?edge_id=edge-01&limit=50&offset=0" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/topology/graph/history",
    params={'edge_id': "edge-01", 'limit': 50, 'offset': 0},
)
print(result)
```
- **成功响应示例**：
```json
{
  "total": 1,
  "items": [
    {
      "event_type": "manual_relation_override",
      "edge_id": "edge-01",
      "actor": "netadmin",
      "created_at": "2026-12-29T06:00:00Z"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Topology tenant access denied"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `403` | `Topology tenant access denied` | 跨租户访问被拒 |

---

## 人工覆写拓扑边关系类型（`PUT /api/topology/graph/edges/{edge_id}/relation`）

### 1. 接口描述
- **功能说明**：人工确认并覆写指定拓扑边的 `relation_type`（标记 `is_manual=1` 与 `manual_confirmed=1`），同步更新 `topology_relations`、记录历史并失效拓扑读缓存。
- **鉴权与权限**：需 `Operator` 及以上角色，并受租户隔离校验。
- **限额与约束**：`relation_type` 自动转为大写后交由图谱服务应用。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/topology/graph/edges/{edge_id}/relation`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `edge_id` | Path | 是 | `string` | 拓扑边 ID |
| `relation_type` | Body | 是 | `string` | 目标关系类型（自动转大写） |
| `tenant_id` | Body | 否 | `string \| null` | 租户 ID（仅管理员可指定非本租户） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `edge_id` | `string` | 拓扑边 ID |
| `relation_type` | `string` | 覆写后生效的关系类型 |
| `is_manual` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/topology/graph/edges/edge-01/relation" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"relation_type": "PHYSICAL_UPLINK"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/topology/graph/edges/edge-01/relation",
    json_body={'relation_type': "PHYSICAL_UPLINK"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "edge_id": "edge-01",
  "relation_type": "PHYSICAL_UPLINK",
  "is_manual": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Topology edge not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `403` | `Topology tenant access denied` | 跨租户操作被拒 |
| `404` | `Topology edge not found` | 指定租户下不存在该拓扑边 |

---

## 人工覆写图谱节点坐标布局（`PUT /api/topology/graph/nodes/{node_id}/layout`）

### 1. 接口描述
- **功能说明**：持久化覆写证据拓扑图谱中指定节点的 `(x, y)` 坐标，记录变更历史并失效拓扑读缓存。
- **鉴权与权限**：需 `Operator` 及以上角色，并受租户隔离校验。
- **限额与约束**：`x` 与 `y` 必须为有限数值（否则返回 `422`）。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/topology/graph/nodes/{node_id}/layout`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `node_id` | Path | 是 | `string` | 拓扑节点 ID |
| `x` | Body | 是 | `number` | 节点横坐标（有限数值） |
| `y` | Body | 是 | `number` | 节点纵坐标（有限数值） |
| `layout` | Body | 否 | `object` | 附加布局属性基础对象，默认 `{}` |
| `tenant_id` | Body | 否 | `string \| null` | 租户 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `node_id` | `string` | 拓扑节点 ID |
| `layout` | `object` | 合并后的节点布局对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/topology/graph/nodes/node-core-01/layout" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"x": 320.5, "y": 180.0}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/topology/graph/nodes/node-core-01/layout",
    json_body={'x': 320.5, 'y': 180.0},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "node_id": "node-core-01",
  "layout": {
    "x": 320.5,
    "y": 180.0
  }
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "x and y must be finite numbers"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `403` | `Topology tenant access denied` | 跨租户操作被拒 |
| `404` | `Topology node not found` | 指定租户下不存在该拓扑节点 |
| `422` | `x and y must be finite numbers` | `x`/`y` 缺失或非有限数值 |

---

## 执行拓扑故障影响面分析（`POST /api/topology/impact-analysis`）

### 1. 接口描述
- **功能说明**：给定目标节点、设备或单/多条拓扑边，模拟其故障或割接对下游设备、链路与业务的影响范围，并在具备监控/告警许可证时附带关联告警。
- **鉴权与权限**：需 `Viewer` 及以上角色，且必须具备 `topology` 许可证模块授权（否则返回 `403 topology_license_denied`）；受租户、站点与设备组范围约束。
- **限额与约束**：`target_node_id`、`target_device_id`、`target_edge_id`、`target_edge_ids` 至少提供一个；`target_edge_ids` 最多 50 项；`page` `1..1000`，`page_size` `1..200`，`timeout_ms` `100..5000`（默认 `900`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/topology/impact-analysis`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `target_node_id` | Body | 否 | `string \| null` | 目标拓扑节点 ID（最大 256 字符） |
| `target_device_id` | Body | 否 | `string \| null` | 目标设备 ID（最大 256 字符） |
| `target_edge_id` | Body | 否 | `string \| null` | 单条目标边 ID（最大 256 字符） |
| `target_edge_ids` | Body | 否 | `string[] \| null` | 多条目标边 ID 列表（最多 50 项） |
| `site_id` | Body | 否 | `string \| null` | 站点 ID 过滤（最大 128 字符） |
| `tenant_id` | Body | 否 | `string \| null` | 租户 ID（最大 128 字符） |
| `include_stale` | Body | 否 | `boolean` | 是否纳入过期拓扑关系，默认 `false` |
| `page` | Body | 否 | `integer` | 分页页码，默认 `1`，范围 `1..1000` |
| `page_size` | Body | 否 | `integer` | 每页条数，默认 `50`，范围 `1..200` |
| `timeout_ms` | Body | 否 | `integer` | 图计算超时毫秒数，默认 `900`，范围 `100..5000` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：影响面分析报告对象（`object`，含受影响节点、链路、风险等级、分页明细及可选关联告警）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/topology/impact-analysis" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "target_device_id": "dev-core-01",
    "site_id": "site-dc1",
    "page": 1,
    "page_size": 50
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/topology/impact-analysis",
    json_body={
        'target_device_id': "dev-core-01",
        'site_id': "site-dc1",
        'page': 1,
        'page_size': 50,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "target": {"device_id": "dev-core-01"},
  "affected_count": 8,
  "items": [],
  "page": 1,
  "page_size": 50
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "topology_license_denied",
    "message": "Topology module is not licensed."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `topology_license_denied` | 当前许可证未授权 `topology` 模块（或跨租户/站点越权） |
| `422` | `impact_target_required` | 未提供任何目标节点、设备或边 |

---

## 执行拓扑路径可达性验证（`POST /api/topology/path-verify`）

### 1. 接口描述
- **功能说明**：在证据拓扑图谱上验证源端与目的端之间的可达路径、跳数与 VRF/地址族一致性。
- **鉴权与权限**：需 `Viewer` 及以上角色，且必须具备 `topology` 许可证模块授权；受租户、站点与设备组范围约束。
- **限额与约束**：`source` 与 `destination` 必填且非空白（`1..256` 字符）；`address_family` 枚举 `auto|ipv4|ipv6`（默认 `auto`）；`max_hops` 范围 `1..32`（默认 `16`）；`time_window_minutes` 范围 `1..525600`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/topology/path-verify`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source` | Body | 是 | `string` | 源节点/设备/IP 标识（长度 `1..256`） |
| `destination` | Body | 是 | `string` | 目的节点/设备/IP 标识（长度 `1..256`） |
| `vrf` | Body | 否 | `string \| null` | VRF 名称（最大 128 字符） |
| `address_family` | Body | 否 | `string` | 地址族，默认 `"auto"`，枚举：`auto`、`ipv4`、`ipv6` |
| `time_window_minutes` | Body | 否 | `integer \| null` | 证据有效时间窗口（分钟），范围 `1..525600` |
| `site_id` | Body | 否 | `string \| null` | 站点 ID（最大 128 字符） |
| `tenant_id` | Body | 否 | `string \| null` | 租户 ID（最大 128 字符） |
| `max_hops` | Body | 否 | `integer` | 最大搜索跳数，默认 `16`，范围 `1..32` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：路径验证结果对象（`object`，含可达性结论、逐跳路径与证据依据）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/topology/path-verify" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "source": "198.51.100.11",
    "destination": "198.51.100.22",
    "address_family": "ipv4",
    "max_hops": 16
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/topology/path-verify",
    json_body={
        'source': "198.51.100.11",
        'destination': "198.51.100.22",
        'address_family': "ipv4",
        'max_hops': 16,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "reachable": true,
  "source": "198.51.100.11",
  "destination": "198.51.100.22",
  "hops": []
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "path_endpoints_required",
    "message": "Both source and destination are required."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `topology_license_denied` | 当前许可证未授权 `topology` 模块（或跨租户/站点越权） |
| `422` | `path_endpoints_required` | 源或目的标识为空白 |

---

## 查询拓扑设备图标目录（`GET /api/topology/icons`）

### 1. 接口描述
- **功能说明**：获取可复用拓扑设备图标清单、各设备类型默认图标映射、设备级自定义图标映射、支持的 `device_types` 枚举及当前用户管理权限标志。
- **鉴权与权限**：路由级需 `Viewer` 及以上角色；`Operator` / `Administrator` 返回 `can_manage: true`。
- **限额与约束**：支持的 `device_types` 包括 `firewall`、`generic`、`load_balancer`、`router`、`server`、`switch`、`vpn_gateway`、`waf`、`wireless`、`wireless_ap`、`wireless_controller`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/topology/icons`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `icons` | `object[]` | 已上传图标元数据列表 |
| `defaults` | `object` | 按 `device_type` 映射的默认图标 ID |
| `device_overrides` | `object` | 按 `device_id` 映射的设备级图标 ID |
| `can_manage` | `boolean` | 当前用户是否允许上传与分配图标 |
| `device_types` | `string[]` | 平台支持的设备类型有序列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/topology/icons" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/topology/icons")
print(result)
```
- **成功响应示例**：
```json
{
  "icons": [
    {
      "id": "icon-01j8sw01",
      "device_type": "switch",
      "name": "Core Switch SVG"
    }
  ],
  "defaults": {"switch": "icon-01j8sw01"},
  "device_overrides": {},
  "can_manage": true,
  "device_types": [
    "firewall", "generic", "load_balancer", "router", "server",
    "switch", "vpn_gateway", "waf", "wireless", "wireless_ap", "wireless_controller"
  ]
}
```
- **失败响应示例（503）**：
```json
{
  "detail": "Topology icon metadata is unavailable"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `503` | `Topology icon metadata is unavailable` | 图标元数据存储不可用 |

---

## 上传拓扑设备图标（`POST /api/topology/icons`）

### 1. 接口描述
- **功能说明**：通过 `multipart/form-data` 上传经过严格安全校验的 SVG 或 PNG 拓扑设备图标并落盘到已配置的存储后端。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：文件大小上限 `4 MiB`（`4194304` 字节）；仅允许安全静态 SVG（禁止脚本/外链/DTD/实体、元素数 `<= 10000`、深度 `<= 32`）或合法 PNG（单边 `<= 4096` 像素、总像素 `<= 16MP`、解压后 `<= 80 MiB`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/topology/icons`
- **请求头**：`Content-Type: multipart/form-data`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_type` | Form | 是 | `string` | 目标设备类型（长度 `1..40`，须属于 `DEVICE_TYPES`） |
| `name` | Form | 是 | `string` | 图标名称（长度 `1..80` 可打印字符） |
| `file` | Form | 是 | `string` | 上传的 SVG 或 PNG 二进制文件（最大 `4 MiB`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：新创建的图标元数据对象（`object`，含 `id`、`device_type`、`name`、`content_type`、`sha256`、`created_at` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/topology/icons" \
  -H "Authorization: Bearer <jwt_token>" \
  -F "device_type=switch" \
  -F "name=Core Switch SVG" \
  -F "file=@./switch.svg;type=image/svg+xml"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
with open("./switch.svg", "rb") as fp:
    result = client.post(
        "/api/topology/icons",
        form_fields={'device_type': "switch", 'name': "Core Switch SVG"},
        files={"file": ("switch.svg", fp.read(), "image/svg+xml")},
    )
print(result)
```
- **成功响应示例**：
```json
{
  "id": "icon-01j8sw01",
  "device_type": "switch",
  "name": "Core Switch SVG",
  "content_type": "image/svg+xml",
  "created_at": "2026-12-29T06:25:00+00:00"
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "Icon file must be 4 MiB or smaller"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `422` | `device_type is not supported` / `Icon file must be 4 MiB or smaller` / `Only SVG and PNG icon files are supported` / SVG 或 PNG 安全校验失败 | 类型不支持、超 4 MiB 或未通过 SVG/PNG 完整性与安全校验 |
| `503` | `Topology icon storage is unavailable` / `Topology icon file could not be written to storage` / `Topology icon metadata could not be saved` | 本地/S3 存储或元数据写入不可用 |

---

## 获取拓扑图标文件内容（`GET /api/topology/icons/{icon_id}/content`）

### 1. 接口描述
- **功能说明**：按图标 ID 返回图标原始二进制内容（SVG 或 PNG），附带沙箱 CSP 与私有缓存响应头，返回前校验内容完整性。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：响应头固定携带 `Cache-Control: private, max-age=300`、`X-Content-Type-Options: nosniff`、`Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; sandbox`、`Content-Disposition: inline`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/topology/icons/{icon_id}/content`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `icon_id` | Path | 是 | `string` | 图标 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type`（`image/svg+xml` 或 `image/png`）、`Cache-Control`、`X-Content-Type-Options`、`Content-Security-Policy`、`Content-Disposition`。
- **响应体**：图标二进制流（非 JSON）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/topology/icons/icon-01j8sw01/content" \
  -H "Authorization: Bearer <jwt_token>" \
  -o switch.svg
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/topology/icons/icon-01j8sw01/content")
print(result)  # 二进制响应体（image/svg+xml 或 image/png）
```
- **成功响应示例**：
```text
HTTP/1.1 200 OK
Content-Type: image/svg+xml
Cache-Control: private, max-age=300
X-Content-Type-Options: nosniff
Content-Disposition: inline

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">...</svg>
```
- **失败响应示例（404）**：
```json
{
  "detail": "Topology icon was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `Topology icon was not found` | 图标 ID 不存在 |
| `503` | `Topology icon content is unavailable` / `Topology icon content failed integrity checks` | 图标存储不可用或完整性校验失败 |

---

## 设置设备类型默认拓扑图标（`PUT /api/topology/icons/defaults/{device_type}`）

### 1. 接口描述
- **功能说明**：为指定设备类型设置默认拓扑图标；传 `icon_id: null` 表示恢复为系统内置默认图标。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：`icon_id` 最大 36 字符且必须与目标 `device_type` 匹配。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/topology/icons/defaults/{device_type}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_type` | Path | 是 | `string` | 设备类型（须属于 `DEVICE_TYPES`） |
| `icon_id` | Body | 是 | `string \| null` | 图标 ID（最大 36 字符）；传 `null` 恢复系统默认 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/topology/icons/defaults/switch" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"icon_id": "icon-01j8sw01"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/topology/icons/defaults/switch",
    json_body={'icon_id': "icon-01j8sw01"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "Icon device_type does not match the requested assignment"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `Topology icon was not found` | 指定的 `icon_id` 不存在 |
| `422` | `device_type is not supported` / `Icon device_type does not match the requested assignment` | 设备类型非法或图标归属类型不匹配 |
| `503` | `Could not update the device type icon` | 持久化失败 |

---

## 设置单设备自定义拓扑图标（`PUT /api/topology/icons/devices/{device_id}`）

### 1. 接口描述
- **功能说明**：为单台已纳管设备指定自定义拓扑图标；传 `icon_id: null` 表示清除自定义覆盖并回退到设备类型默认图标。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：`device_type` 必填（长度 `1..40`），`icon_id` 最大 36 字符且须与 `device_type` 一致。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/topology/icons/devices/{device_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |
| `device_type` | Body | 是 | `string` | 设备类型（长度 `1..40`，须属于 `DEVICE_TYPES`） |
| `icon_id` | Body | 是 | `string \| null` | 图标 ID（最大 36 字符）；传 `null` 清除设备级覆盖 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/topology/icons/devices/dev-core-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_type": "switch", "icon_id": "icon-01j8sw01"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/topology/icons/devices/dev-core-01",
    json_body={'device_type': "switch", 'icon_id': "icon-01j8sw01"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Device was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `Device was not found` / `Topology icon was not found` | 设备或图标不存在 |
| `422` | `device_type is not supported` / `Icon device_type does not match the requested assignment` | 设备类型不支持或图标类型不匹配 |
| `503` | `Could not update the device icon` | 持久化失败 |

---

## 获取网络知识图谱（`GET /api/graph`）

### 1. 接口描述
- **功能说明**：获取统一网络知识图谱的节点与边集合，支持按逗号分隔的节点类型筛选（如 `device,interface`）。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：`types` 自动按逗号拆分并转小写过滤。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/graph`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `types` | Query | 否 | `string \| null` | 逗号分隔的节点类型列表（如 `device,interface`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `nodes` | `object[]` | 图谱节点列表（含 `id`、`type`、`name`、`properties`） |
| `edges` | `object[]` | 图谱边列表（含 `source`、`target`、`type`、`properties`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/graph?types=device,interface" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/graph", params={'types': "device,interface"})
print(result)
```
- **成功响应示例**：
```json
{
  "nodes": [
    {
      "id": "device:dev-core-01",
      "type": "device",
      "name": "sh-core-sw01",
      "properties": {"ip_address": "198.51.100.11"}
    }
  ],
  "edges": []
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

## 搜索网络知识图谱节点（`GET /api/graph/search`）

### 1. 接口描述
- **功能说明**：在网络知识图谱全量节点中按关键字不区分大小写匹配节点 `id`、`name` 及 `properties` 值（主机名、IP、MAC、描述等）。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：`q` 必选且长度 `>= 1`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/graph/search`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 是 | `string` | 检索关键字（最小长度 `1`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `query` | `string` | 原始查询关键字 |
| `results_count` | `integer` | 命中的节点总数 |
| `nodes` | `object[]` | 命中的图谱节点列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/graph/search?q=198.51.100.11" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/graph/search", params={'q': "198.51.100.11"})
print(result)
```
- **成功响应示例**：
```json
{
  "query": "198.51.100.11",
  "results_count": 1,
  "nodes": [
    {
      "id": "device:dev-core-01",
      "type": "device",
      "name": "sh-core-sw01",
      "properties": {"ip_address": "198.51.100.11"}
    }
  ]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["query", "q"],
      "msg": "Field required",
      "type": "missing"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询网络知识图谱最短路径（`POST /api/graph/path`）

### 1. 接口描述
- **功能说明**：在网络知识图谱中搜索两个节点 ID 之间的连通路径，并返回节点与边交替的路径序列及跳数。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：若两节点间不可达则返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/graph/path`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source` | Body | 是 | `string` | 源图谱节点 ID（如 `endpoint:00:11:22:33:44:55`） |
| `target` | Body | 是 | `string` | 目标图谱节点 ID（如 `device:dev-core-01`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `source` | `string` | 源节点 ID |
| `target` | `string` | 目标节点 ID |
| `hops_count` | `integer` | 路径节点跳数（`len(path) // 2 + 1`） |
| `path` | `object[]` | 节点与边交替组成的路径序列 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/graph/path" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "source": "endpoint:00:11:22:33:44:55",
    "target": "device:dev-core-01"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/graph/path",
    json_body={'source': "endpoint:00:11:22:33:44:55", 'target': "device:dev-core-01"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "source": "endpoint:00:11:22:33:44:55",
  "target": "device:dev-core-01",
  "hops_count": 2,
  "path": [
    {"id": "endpoint:00:11:22:33:44:55", "type": "endpoint"},
    {"source": "endpoint:00:11:22:33:44:55", "target": "device:dev-core-01", "type": "connected_to"},
    {"id": "device:dev-core-01", "type": "device"}
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "No path found in Network Knowledge Graph between source 'endpoint:00:11:22:33:44:55' and target 'device:dev-core-01'"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `No path found in Network Knowledge Graph between source '...' and target '...'` | 源与目标节点间不存在连通路径或节点不存在 |
