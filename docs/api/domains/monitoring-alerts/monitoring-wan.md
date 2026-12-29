# 广域网专线（WAN）、探针、关联分析与逻辑服务接口

本文件覆盖 `backend/api/monitoring.py` 中广域网专线（WAN）选项、线路生命周期与 SLA 策略、Scoped Grafana 查询接口、WAN 告警与维护窗口、报表与导出、探针绑定与路由证据、关联分析与容量建议、线路组以及 WAN 逻辑服务接口（共 55 个展开路由；其中 `/api/monitoring/wan-grafana/api/v1/query` 支持 `GET` 与 `POST` 两种方法，按规范拆为 2 节）。核心监控与外网拨测接口见 [monitoring-core.md](./monitoring-core.md)，公共鉴权与错误响应格式见 [authentication.md](../../authentication.md) 与 [error-codes.md](../../error-codes.md)。

> **作用域与隔离说明**：WAN 接口同时校验 `wan_link` 资源权限与 `asset:view` 设备可见范围。若租户/站点/设备组不匹配，服务端统一以 `404`（`WAN_LINK_NOT_FOUND` / `WAN_RESOURCE_NOT_FOUND` / `WAN_SERVICE_NOT_FOUND`）隐藏越权资源以防信息探测。

---

## 查询 WAN 配置选项（站点/设备/接口）（`GET /api/monitoring/wan-options`）

### 1. 接口描述
- **功能说明**：按 `mode` 分页返回当前授权范围内可用于创建或编辑 WAN 专线的站点、设备或接口候选列表，支持按业务类型过滤与仅看推荐接口。
- **鉴权与权限**：需要 `Viewer` 及以上角色，同时校验 `wan_link:view` 与 `asset:view` 范围一致性。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `50`），`keyword` 最大 160 字符，`service_type` 最大 64 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-options`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 站点 ID 筛选（默认 `""`） |
| `device_id` | Query | 否 | `string` | 设备 ID 筛选（默认 `""`） |
| `mode` | Query | 否 | `string` | 查询模式：`legacy`（默认）/ `sites` / `devices` / `interfaces` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `50`，范围 `1..100` |
| `keyword` | Query | 否 | `string` | 关键词过滤（最大 160 字符，默认 `""`） |
| `service_type` | Query | 否 | `string` | 业务类型筛选（默认 `unknown`，最大 64 字符） |
| `recommended_only` | Query | 否 | `boolean` | 仅返回推荐接口，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含按 `mode` 返回的 `sites` / `devices` / `interfaces` 列表及分页信息）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-options?mode=sites&page=1&page_size=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-options", params={'mode': 'sites', 'page': 1, 'page_size': 50})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "sites": [{ "id": "site-dc1", "site_name": "上海一区" }],
  "devices": [],
  "interfaces": [],
  "page": 1,
  "page_size": 50
}
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_OPTIONS_NOT_FOUND", "message": "Monitoring options not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `WAN_ASSET_SCOPE_MISMATCH` | WAN 授权范围与设备授权范围租户不一致 |
| `404` | `WAN_OPTIONS_NOT_FOUND` | 筛选目标不存在或超出授权范围 |
| `422` | `INVALID_WAN_OPTIONS` | 查询参数值非法 |

---

## 刷新 WAN 候选设备 SNMP 接口清单（`POST /api/monitoring/wan-options/devices/{device_id}/interfaces/refresh`）

### 1. 接口描述
- **功能说明**：对指定设备立即触发 SNMP 接口清单刷新，返回刷新后可用于专线监控的候选接口列表，并记录 `WAN_DEVICE_INTERFACE_REFRESH` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色，按 `action` 参数校验 `wan_link:create` 或 `wan_link:update` 权限与设备可见性。
- **限额与约束**：若设备未配置 SNMP、缺 IP、端口非法返回 `409`；SNMP 未返回可用接口或采集异常返回 `502`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-options/devices/{device_id}/interfaces/refresh`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `action` | Query | 否 | `string` | 权限校验动作：`create`（默认）或 `update` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "device_id": string, "interfaces": object[], "total": integer, "refresh": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-options/devices/dev-01/interfaces/refresh?action=create" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/wan-options/devices/dev-01/interfaces/refresh",
    params={'action': 'create'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "device_id": "dev-01",
  "interfaces": [{ "id": "if-01", "interface_name": "GigabitEthernet0/0/1" }],
  "total": 1,
  "refresh": { "interface_count": 24, "updated_count": 2 }
}
```
- **失败响应示例（502）**：
```json
{ "detail": "SNMP 没有返回可用于专线监控的端口。" }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / Detail | 说明 |
|---|---|---|
| `404` | `Device not found` | 设备不存在或超出授权范围 |
| `409` | `snmp_not_configured` / `device_ip_missing` / `snmp_port_invalid` | 设备缺少有效 SNMP 配置或管理 IP |
| `502` | `SNMP 没有返回可用于专线监控的端口。` 或同步错误码 | SNMP 接口采集失败或无可用端口 |

---

## 获取 WAN 专线汇总统计（`GET /api/monitoring/wan-links/summary`）

### 1. 接口描述
- **功能说明**：按关键词、站点、业务类型和业务用途汇总授权范围内的 WAN 专线健康与数量统计。
- **鉴权与权限**：需要 `Viewer` 及以上角色，校验 `wan_link:view` 与 `asset:view` 范围。
- **限额与约束**：若传入未授权的 `site_id` 返回 `404 WAN_LINK_NOT_FOUND`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-links/summary`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `keyword` | Query | 否 | `string` | 关键词筛选（默认 `""`） |
| `site_id` | Query | 否 | `string` | 站点 ID 筛选（默认 `""`） |
| `service_type` | Query | 否 | `string \| null` | 专线类型：`unknown` / `dia` / `broadband` / `mpls_l3vpn` / `mpls_l2vpn` / `ethernet_private` / `cloud_private` / `dark_fiber` / `other` |
| `business_purpose` | Query | 否 | `string \| null` | 业务用途：`unknown` / `internet_access` / `branch_interconnect` / `dc_interconnect` / `cloud_interconnect` / `other` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"summary": object, "generated_at": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-links/summary?service_type=dia" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-links/summary", params={'service_type': 'dia'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "summary": { "total": 6, "healthy": 5, "degraded": 1, "down": 0 }, "generated_at": "2026-12-29T06:00:00Z" }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_LINK_NOT_FOUND", "message": "WAN link not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `WAN_ASSET_SCOPE_MISMATCH` | 授权范围租户不一致 |
| `404` | `WAN_LINK_NOT_FOUND` | 指定的 `site_id` 超出授权范围 |

---

## Scoped WAN Grafana 即时查询（GET）（`GET /api/monitoring/wan-grafana/api/v1/query`）

### 1. 接口描述
- **功能说明**：面向内嵌 Grafana 面板的受限 Prometheus 即时查询接口（`include_in_schema=False`），仅允许查询预定义 WAN 总览指标、`nexora_wan_circuit_recent_alerts` 以及探活表达式 `1+1` / `vector(1)`，强制按用户租户/站点/设备范围隔离。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：若传 `time` 参数，仅允许 `[now-300s, now+30s]` 快照时间窗口；响应头附带 `Cache-Control: private, no-store`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-grafana/api/v1/query`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `query` | Query | 是 | `string` | 单条预定义指标名或 `1+1` / `vector(1)` |
| `time` | Query | 否 | `number` | 可选 Unix 秒时间戳（仅允许当前快照窗口） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Cache-Control: private, no-store`。
- **响应体**：`{"status": "success", "data": {"resultType": "scalar" \| "vector", "result": object[]}}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-grafana/api/v1/query?query=vector(1)" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-grafana/api/v1/query", params={'query': 'vector(1)'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "status": "success", "data": { "resultType": "vector", "result": [{ "metric": {}, "value": [1767000000.0, "1"] }] } }
```
- **失败响应示例（422）**：
```json
{ "detail": "Only the predefined WAN overview metrics are available" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `422` | `Only the predefined WAN overview metrics are available` / `Expected a Unix timestamp` / `WAN overview supports current snapshots only` | 查询表达式不在白名单内，或时间戳非法/超快照窗口 |

---

## Scoped WAN Grafana 即时查询（POST）（`POST /api/monitoring/wan-grafana/api/v1/query`）

### 1. 接口描述
- **功能说明**：`GET /api/monitoring/wan-grafana/api/v1/query` 的 `application/x-www-form-urlencoded` 表单提交等价端点，用于 Grafana 长表达式 POST 即时查询（`include_in_schema=False`）。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：严格校验 `Content-Type: application/x-www-form-urlencoded`（否则返回 `415`）；其余白名单与快照窗口约束与 `GET` 版本一致。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-grafana/api/v1/query`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/x-www-form-urlencoded`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `query` | Body | 是 | `string` | 表单字段：单条预定义指标名或 `1+1` / `vector(1)` |
| `time` | Body | 否 | `number` | 表单字段：可选 Unix 秒时间戳（`[now-300s, now+30s]`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Cache-Control: private, no-store`。
- **响应体**：`{"status": "success", "data": {"resultType": "scalar" \| "vector", "result": object[]}}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-grafana/api/v1/query" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  --data-urlencode "query=nexora_wan_circuit_recent_alerts"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.request(
    "POST",
    "/api/monitoring/wan-grafana/api/v1/query",
    data='query=nexora_wan_circuit_recent_alerts'.encode("utf-8"),
    headers={"Content-Type": "application/x-www-form-urlencoded"},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "status": "success", "data": { "resultType": "vector", "result": [] } }
```
- **失败响应示例（415）**：
```json
{ "detail": "Expected a URL-encoded query form" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `415` | `Expected a URL-encoded query form` | `Content-Type` 非 `application/x-www-form-urlencoded` |
| `422` | `Only the predefined WAN overview metrics are available` / `Expected a Unix timestamp` / `WAN overview supports current snapshots only` | 查询表达式或时间戳非法 |

---

## Scoped WAN Grafana 探针历史区间查询（`GET /api/monitoring/wan-grafana/api/v1/query_range`）

### 1. 接口描述
- **功能说明**：供内嵌 Grafana 面板查询单条授权 WAN 专线探针（`probe` 或 `nqa`）在最多 24 小时区间内的时延、丢包率或抖动时序（`include_in_schema=False`）。
- **鉴权与权限**：需要 `Viewer` 及以上角色，校验目标 `link_id` 作用域。
- **限额与约束**：`query` 必须严格匹配正则 `nexora_wan_probe_(latency_ms|packet_loss_percent|rtt_jitter_ms){link_id="...",source="(probe|nqa)",series_id="..."}`；时间窗口跨度不超过 24 小时且最早不早于 366 天前。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-grafana/api/v1/query_range`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `query` | Query | 是 | `string` | 受限探针指标选择器（最大 512 字符） |
| `start` | Query | 是 | `number` | 起始 Unix 秒时间戳 |
| `end` | Query | 是 | `number` | 结束 Unix 秒时间戳（`0 < end - start <= 86400`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Cache-Control: private, no-store`。
- **响应体**：`{"status": "success", "data": {"resultType": "matrix", "result": object[]}}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -G "https://<nexora-host>/api/monitoring/wan-grafana/api/v1/query_range" \
  -H "Authorization: Bearer <jwt_token>" \
  --data-urlencode 'query=nexora_wan_probe_latency_ms{link_id="lnk-01",source="probe",series_id="s-01"}' \
  --data-urlencode "start=1766996400" \
  --data-urlencode "end=1767000000"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/monitoring/wan-grafana/api/v1/query_range",
    params={'query': 'nexora_wan_probe_latency_ms{link_id="lnk-01",source="probe",series_id="s-01"}', 'start': '1766996400', 'end': '1767000000'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "status": "success", "data": { "resultType": "matrix", "result": [{ "metric": { "__name__": "nexora_wan_probe_latency_ms", "link_id": "lnk-01", "source": "probe", "series_id": "s-01" }, "values": [[1766996460.0, "14.2"]] }] } }
```
- **失败响应示例（422）**：
```json
{ "detail": "Probe quality requires a time window of at most 24 hours" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Probe series not found` / `WAN_LINK_NOT_FOUND` | 专线不存在、越权或探针序列不存在 |
| `422` | `Expected an explicitly selected WAN probe series and metric` / `Probe quality requires a time window of at most 24 hours` | 选择器格式不合法或时间跨度越界 |

---

## 分页查询 WAN 专线列表（`GET /api/monitoring/wan-links`）

### 1. 接口描述
- **功能说明**：按多维筛选条件分页查询授权范围内的 WAN 专线列表及汇总信息。
- **鉴权与权限**：需要 `Viewer` 及以上角色，校验 `wan_link:view` 与 `asset:view` 范围。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`）；若 `site_id` 超出授权范围返回空页。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-links`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `site_id` | Query | 否 | `string` | 站点 ID |
| `provider` | Query | 否 | `string` | 运营商名称 |
| `health_status` | Query | 否 | `string` | 健康状态过滤 |
| `monitoring_mode` | Query | 否 | `string \| null` | 监控模式：`probe_only` / `single_endpoint` / `dual_endpoint` |
| `endpoint_coverage` | Query | 否 | `string \| null` | 端点覆盖度：`full` / `partial` / `none` |
| `link_role` | Query | 否 | `string` | 线路角色 |
| `group_id` | Query | 否 | `string` | 所属线路组 ID |
| `keyword` | Query | 否 | `string` | 关键词模糊搜索 |
| `service_type` | Query | 否 | `string \| null` | 业务类型枚举（见 `wan-links/summary`） |
| `business_purpose` | Query | 否 | `string \| null` | 业务用途枚举（见 `wan-links/summary`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含分页 `items: object[]`、`total`、`page`、`page_size` 及 `summary`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-links?page=1&page_size=20&health_status=healthy" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/monitoring/wan-links",
    params={'page': 1, 'page_size': 20, 'health_status': 'healthy'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [{ "id": "lnk-01", "link_name": "SH-CT-DIA-01", "provider": "CT", "health_status": "healthy" }],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "summary": { "total": 1 }
}
```
- **失败响应示例（400）**：
```json
{ "detail": { "code": "INVALID_WAN_FILTER", "message": "Invalid filter value" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_WAN_FILTER` | 过滤参数不合法 |
| `403` | `WAN_ASSET_SCOPE_MISMATCH` | 授权范围租户不一致 |

---

## 查询 WAN 专线流量历史（`GET /api/monitoring/wan-links/{link_id}/history`）

### 1. 接口描述
- **功能说明**：获取指定 WAN 专线的上下行速率与利用率历史时序。
- **鉴权与权限**：需要 `Viewer` 及以上角色，校验专线可见性。
- **限额与约束**：`history_minutes`（`5..43200`）优先于 `history_hours`（`1..720`）；两者皆未传时默认 60 分钟。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-links/{link_id}/history`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Path | 是 | `string` | WAN 专线 ID |
| `history_minutes` | Query | 否 | `integer \| null` | 回溯分钟数，范围 `5..43200` |
| `history_hours` | Query | 否 | `integer \| null` | 回溯小时数，范围 `1..720` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含专线元数据及流量历史采样序列）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-links/lnk-01/history?history_minutes=60" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-links/lnk-01/history", params={'history_minutes': 60})
print(resp.data)
```
- **成功响应示例**：
```json
{ "link_id": "lnk-01", "points": [{ "ts": "2026-12-29T05:55:00Z", "rx_mbps": 120.5, "tx_mbps": 68.2 }] }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_LINK_NOT_FOUND", "message": "WAN link not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_LINK_NOT_FOUND` | 专线不存在或超出授权范围 |

---

## 查询 WAN 专线探针质量历史（`GET /api/monitoring/wan-links/{link_id}/probe-history`）

### 1. 接口描述
- **功能说明**：读取指定 WAN 专线在某条 `probe` 或 `nqa` 序列下的历史时延、丢包和抖动数据。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`history_minutes` 范围 `15..1440`（默认 `60`）；`series_id` 必选（长度 `1..128`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-links/{link_id}/probe-history`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Path | 是 | `string` | WAN 专线 ID |
| `source` | Query | 是 | `string` | 数据来源：`probe` 或 `nqa` |
| `series_id` | Query | 是 | `string` | 探针或 NQA 序列 ID（长度 `1..128`） |
| `history_minutes` | Query | 否 | `integer` | 回溯分钟数，默认 `60`，范围 `15..1440` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含序列元信息及质量样本 `points`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-links/lnk-01/probe-history?source=probe&series_id=s-01&history_minutes=60" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/monitoring/wan-links/lnk-01/probe-history",
    params={'source': 'probe', 'series_id': 's-01', 'history_minutes': 60},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "source": "probe", "series_id": "s-01", "points": [{ "bucket_at": "2026-12-29T05:55:00Z", "latency_ms": 14.2, "packet_loss_percent": 0.0 }] }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_PROBE_SERIES_NOT_FOUND", "message": "Probe series not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_LINK_NOT_FOUND` / `WAN_PROBE_SERIES_NOT_FOUND` | 专线或探针序列不存在/越权 |

---

## 查询 WAN 专线证据详情（`GET /api/monitoring/wan-links/{link_id}/evidence`）

### 1. 接口描述
- **功能说明**：读取指定 WAN 专线关联的设备、接口或告警事件证据记录，用于排障与审计溯源。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`kind` 仅支持 `device`、`interface`、`event`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-links/{link_id}/evidence`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Path | 是 | `string` | WAN 专线 ID |
| `kind` | Query | 是 | `string` | 证据类型：`device` / `interface` / `event` |
| `side` | Query | 否 | `string \| null` | 端点侧别：`A` 或 `Z` |
| `event_id` | Query | 否 | `string \| null` | 事件 ID（最大 128 字符，`kind=event` 时使用） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（对应类型证据详情）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-links/lnk-01/evidence?kind=interface&side=A" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-links/lnk-01/evidence", params={'kind': 'interface', 'side': 'A'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "kind": "interface", "side": "A", "interface_name": "GigabitEthernet0/0/1", "oper_status": "up" }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_EVIDENCE_NOT_FOUND", "message": "Circuit evidence not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_LINK_NOT_FOUND` / `WAN_EVIDENCE_NOT_FOUND` | 专线或指定证据不存在 |

---

## 获取单条 WAN 专线详情（`GET /api/monitoring/wan-links/{link_id}`）

### 1. 接口描述
- **功能说明**：获取指定 WAN 专线完整配置、端点信息、SLA 策略及关联探针证据摘要。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-links/{link_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Path | 是 | `string` | WAN 专线 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"item": object}`（含专线完整字段与 `include_probe_evidence=true` 证据）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-links/lnk-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-links/lnk-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "item": { "id": "lnk-01", "link_name": "SH-CT-DIA-01", "provider": "CT", "configuration_version": 2, "endpoints": [] } }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_LINK_NOT_FOUND", "message": "WAN link not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_LINK_NOT_FOUND` | 专线不存在或超出授权范围 |

---

## 查询 WAN 专线 SLA 达标情况（`GET /api/monitoring/wan-links/{link_id}/sla`）

### 1. 接口描述
- **功能说明**：计算指定统计窗口内 WAN 专线的观测可用率、数据覆盖率及 `up`/`down`/`unknown`/`maintenance` 时间槽分布（只读不持久化快照）。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`window` 仅支持 `24h`（默认）、`7d`、`30d`、`90d`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-links/{link_id}/sla`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Path | 是 | `string` | WAN 专线 ID |
| `window` | Query | 否 | `string` | 统计窗口：`24h`（默认）/ `7d` / `30d` / `90d` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `observed_availability` / `availability_pct`、`coverage_percent` / `coverage_pct`、`slots: {up, down, unknown, maintenance}` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-links/lnk-01/sla?window=30d" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-links/lnk-01/sla", params={'window': '30d'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "link_id": "lnk-01", "window": "30d", "availability_pct": 99.95, "coverage_pct": 99.8, "slots": { "up": 8636, "down": 4, "unknown": 0, "maintenance": 0 } }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_LINK_NOT_FOUND", "message": "WAN link not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_LINK_NOT_FOUND` | 专线不存在或超出授权范围 |

---

## 查询 WAN 专线端点变更历史（`GET /api/monitoring/wan-links/{link_id}/endpoint-history`）

### 1. 接口描述
- **功能说明**：列出指定 WAN 专线 A/Z 端点的历史变更版本记录。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-links/{link_id}/endpoint-history`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Path | 是 | `string` | WAN 专线 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[], "total": integer}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-links/lnk-01/endpoint-history" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-links/lnk-01/endpoint-history")
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "version": 1, "side": "A", "endpoint_type": "managed" }], "total": 1 }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_LINK_NOT_FOUND", "message": "WAN link not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_LINK_NOT_FOUND` | 专线不存在或超出授权范围 |

---

## 全量替换 WAN 专线 A/Z 端点（`PUT /api/monitoring/wan-links/{link_id}/endpoints`）

### 1. 接口描述
- **功能说明**：使用 `expected_version` 乐观锁原子替换指定 WAN 专线的 A、Z 双端配置，并记录 `WAN_CIRCUIT_ENDPOINTS_UPDATE` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:update` 与设备范围。
- **限额与约束**：`endpoints` 长度固定为 2（`min_length=2, max_length=2`）；已归档专线不可编辑（`409 WAN_CIRCUIT_ARCHIVED`）。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/monitoring/wan-links/{link_id}/endpoints`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Path | 是 | `string` | WAN 专线 ID |
| `expected_version` | Body | 是 | `integer` | 乐观锁版本号（`>= 1`） |
| `endpoints` | Body | 是 | `object[]` | 恰好 2 项端点对象，每项含 `side`（`A` / `Z`）、`endpoint_type`（`managed` / `unmanaged`，默认 `managed`）、`site_id`、`device_id`（`string \| null`）、`interface_id`（`string \| null`）、`site_name`、`endpoint_name`、`endpoint_role`、`management_domain`、`vrf_name`（`<=128`）、`peer_ip`（`<=45`）、`vlan_id`（`1..4094`）、`counter_orientation`（`normal` / `reversed`）、`measurement_scope`（`dedicated` / `shared_interface`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/monitoring/wan-links/lnk-01/endpoints" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "expected_version": 2,
    "endpoints": [
      { "side": "A", "endpoint_type": "managed", "site_id": "site-dc1", "device_id": "dev-01", "interface_id": "if-01" },
      { "side": "Z", "endpoint_type": "unmanaged", "site_name": "ISP POP", "endpoint_name": "CT-GW" }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/monitoring/wan-links/lnk-01/endpoints",
    json_body={'expected_version': 2,
     'endpoints': [{'side': 'A',
                    'endpoint_type': 'managed',
                    'site_id': 'site-dc1',
                    'device_id': 'dev-01',
                    'interface_id': 'if-01'},
                   {'side': 'Z',
                    'endpoint_type': 'unmanaged',
                    'site_name': 'ISP POP',
                    'endpoint_name': 'CT-GW'}]},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "lnk-01", "configuration_version": 3 } }
```
- **失败响应示例（409）**：
```json
{ "detail": { "code": "WAN_CIRCUIT_UPDATE_CONFLICT", "message": "Circuit version conflict" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_LINK_NOT_FOUND` | 专线不存在或超出授权范围 |
| `409` | `WAN_CIRCUIT_ARCHIVED` / `WAN_CIRCUIT_UPDATE_CONFLICT` | 专线已归档或版本号冲突 |
| `422` | `INVALID_WAN_ENDPOINTS` | 端点配置不合法 |

---

## 更新 WAN 专线 SLA 策略（`PUT /api/monitoring/wan-links/{link_id}/sla-policy`）

### 1. 接口描述
- **功能说明**：创建或更新指定 WAN 专线的 SLA 目标阈值与统计口径策略，使用 `expected_version` 控制并发写入，并记录审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：`availability_target_pct` `(0, 100]`、`latency_target_ms` `(0, 60000]`、`loss_target_pct` `[0, 100]`、`measurement_window_days` `1..366`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/monitoring/wan-links/{link_id}/sla-policy`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Path | 是 | `string` | WAN 专线 ID |
| `expected_version` | Body | 否 | `integer` | 策略乐观锁版本，默认 `0`，`>= 0` |
| `availability_target_pct` | Body | 否 | `number` | 目标可用率百分比，默认 `99.9`，`(0, 100]` |
| `latency_target_ms` | Body | 否 | `number \| null` | 目标时延上限（ms），`(0, 60000]` |
| `loss_target_pct` | Body | 否 | `number \| null` | 目标丢包率上限（%），`0..100` |
| `measurement_window_days` | Body | 否 | `integer` | 考核周期天数，默认 `30`，`1..366` |
| `minimum_coverage_pct` | Body | 否 | `number` | 最小数据覆盖率，默认 `99`，`(0, 100]` |
| `minimum_rtt_samples` | Body | 否 | `integer` | 最小 RTT 样本数，默认 `100`，`1..10000000` |
| `minimum_loss_packets` | Body | 否 | `integer` | 最小丢包统计包数，默认 `1000`，`1..100000000` |
| `availability_rule` | Body | 否 | `string` | 可用判定规则：`any_success`（默认）/ `all_success` |
| `timezone` | Body | 否 | `string` | 时区，默认 `Asia/Shanghai`（`1..64`） |
| `maintenance_excluded` | Body | 否 | `boolean` | 是否剔除维护窗口，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/monitoring/wan-links/lnk-01/sla-policy" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"expected_version": 0, "availability_target_pct": 99.95, "latency_target_ms": 30, "loss_target_pct": 0.1}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/monitoring/wan-links/lnk-01/sla-policy",
    json_body={'expected_version': 0,
     'availability_target_pct': 99.95,
     'latency_target_ms': 30,
     'loss_target_pct': 0.1},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "link_id": "lnk-01", "policy_version": 1, "availability_target_pct": 99.95 } }
```
- **失败响应示例（409）**：
```json
{ "detail": { "code": "WAN_CIRCUIT_POLICY_CONFLICT", "message": "SLA policy version conflict" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_LINK_NOT_FOUND` | 专线不存在或越权 |
| `409` | `WAN_CIRCUIT_POLICY_CONFLICT` / `WAN_CIRCUIT_ARCHIVED` | 策略版本冲突或专线已归档 |
| `422` | `INVALID_WAN_SLA_POLICY` | SLA 策略参数不合法 |

---

## 归档 WAN 专线（`POST /api/monitoring/wan-links/{link_id}/archive`）

### 1. 接口描述
- **功能说明**：归档指定 WAN 专线（归档后不再允许编辑），并写入 `WAN_CIRCUIT_ARCHIVE` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:archive` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-links/{link_id}/archive`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Path | 是 | `string` | WAN 专线 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-links/lnk-01/archive" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/wan-links/lnk-01/archive")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "lnk-01", "archived_at": "2026-12-29T06:00:00Z" } }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_LINK_NOT_FOUND", "message": "WAN link not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_LINK_NOT_FOUND` | 专线不存在或超出授权范围 |

---

## 测试未保存的 WAN 专线配置（`POST /api/monitoring/wan-links/test-config`）

### 1. 接口描述
- **功能说明**：在正式创建专线前，对指定的设备与接口执行一次临时 SNMP 采集连通性测试，不落库并记录审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:create` 与 `wan_link:test` 权限。
- **限额与约束**：设备与站点必须匹配（否则返回 `422 WAN_ENDPOINT_SITE_MISMATCH`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-links/test-config`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_name` | Body | 是 | `string` | 专线名称（`1..128`） |
| `device_id` | Body | 是 | `string` | 监控设备 ID |
| `interface_id` | Body | 是 | `string` | 监控接口 ID |
| `contracted_download_mbps` | Body | 是 | `number` | 签约下行带宽（Mbps，`(0, 10000000]`） |
| `contracted_upload_mbps` | Body | 是 | `number` | 签约上行带宽（Mbps，`(0, 10000000]`） |
| `site_id` / `provider` / `circuit_number` / `public_ip` / `service_type` / `business_purpose` / `overlay_type` / `access_medium` / `link_role` / `direction_mode` / `collection_interval_sec` / `timezone` / `enabled` / `endpoints` | Body | 否 | `object` | 其余字段与 `POST /api/monitoring/wan-links` 相同 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（测试结果含 `status`、`error_code` 及实时采集样本）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-links/test-config" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"link_name": "Test-DIA", "device_id": "dev-01", "interface_id": "if-01", "contracted_download_mbps": 1000, "contracted_upload_mbps": 1000}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/wan-links/test-config",
    json_body={'link_name': 'Test-DIA',
     'device_id': 'dev-01',
     'interface_id': 'if-01',
     'contracted_download_mbps': 1000,
     'contracted_upload_mbps': 1000},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "status": "ok", "error_code": null, "rx_mbps": 45.2, "tx_mbps": 18.7 }
```
- **失败响应示例（422）**：
```json
{ "detail": { "code": "WAN_ENDPOINT_SITE_MISMATCH", "message": "Selected device does not belong to the selected site" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / Detail | 说明 |
|---|---|---|
| `404` | `Device not found` / `Interface not found` | 设备或接口不存在/越权 |
| `422` | `WAN_ENDPOINT_SITE_MISMATCH` | 所选设备不属于所选站点 |

---

## 创建 WAN 专线（`POST /api/monitoring/wan-links`）

### 1. 接口描述
- **功能说明**：新建一条 WAN 专线监控对象（支持单端或双端 `endpoints` 定义），并记录 `WAN_LINK_CREATE` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:create` 与站点范围。
- **限额与约束**：同一设备接口不可重复绑定多条专线（冲突返回 `409 WAN_LINK_EXISTS`）；`collection_interval_sec` 范围 `30..3600`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-links`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_name` | Body | 是 | `string` | 专线名称（`1..128`） |
| `device_id` | Body | 是 | `string` | 关联设备 ID |
| `interface_id` | Body | 是 | `string` | 关联接口 ID |
| `contracted_download_mbps` | Body | 是 | `number` | 签约下行带宽（Mbps，`(0, 10000000]`） |
| `contracted_upload_mbps` | Body | 是 | `number` | 签约上行带宽（Mbps，`(0, 10000000]`） |
| `site_id` / `site_name` / `interface_name` / `provider` / `circuit_number` / `public_ip` / `maintenance_window` / `notes` | Body | 否 | `string` | 基础描述信息（默认 `""`） |
| `if_index` | Body | 否 | `integer \| null` | 接口索引（`>= 1`） |
| `link_type` | Body | 否 | `string \| null` | 兼容字段：线路类型（最大 64 字符） |
| `service_type` / `business_purpose` / `overlay_type` / `access_medium` | Body | 否 | `string \| null` | 专线分类枚举 |
| `link_role` | Body | 否 | `string` | `standalone`（默认）/ `primary` / `backup` / `load_balanced` |
| `direction_mode` | Body | 否 | `string` | 方向口径：`normal`（默认）/ `reversed` |
| `collection_interval_sec` | Body | 否 | `integer` | 采集周期秒数，默认 `60`，范围 `30..3600` |
| `timezone` | Body | 否 | `string` | 时区，默认 `Asia/Shanghai` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |
| `endpoints` | Body | 否 | `object[]` | 可选端点定义数组（结构同 `PUT /endpoints`） |
| `expected_version` | Body | 否 | `integer \| null` | 乐观锁版本号（`>= 1`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-links" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "link_name": "SH-CT-DIA-01",
    "site_id": "site-dc1",
    "device_id": "dev-01",
    "interface_id": "if-01",
    "provider": "CT",
    "service_type": "dia",
    "contracted_download_mbps": 1000,
    "contracted_upload_mbps": 1000
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/wan-links",
    json_body={'link_name': 'SH-CT-DIA-01',
     'site_id': 'site-dc1',
     'device_id': 'dev-01',
     'interface_id': 'if-01',
     'provider': 'CT',
     'service_type': 'dia',
     'contracted_download_mbps': 1000,
     'contracted_upload_mbps': 1000},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "lnk-01", "link_name": "SH-CT-DIA-01", "configuration_version": 1 } }
```
- **失败响应示例（409）**：
```json
{ "detail": { "code": "WAN_LINK_EXISTS", "message": "The device interface is already bound to a WAN link" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_WAN_LINK` | 专线参数非法 |
| `409` | `WAN_LINK_EXISTS` | 设备接口已绑定其他专线 |
| `500` | `WAN_LINK_SAVE_FAILED` | 保存专线失败 |

---

## 更新 WAN 专线配置（`PATCH /api/monitoring/wan-links/{link_id}`）

### 1. 接口描述
- **功能说明**：更新指定 WAN 专线属性，支持 `expected_version` 乐观锁保护，并记录 `WAN_LINK_UPDATE` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:update` 权限。
- **限额与约束**：请求体复用 `WanLinkPayload`；已归档专线不可编辑。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/monitoring/wan-links/{link_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Path | 是 | `string` | WAN 专线 ID |
| `link_name` | Body | 是 | `string` | 专线名称（`1..128`） |
| `device_id` | Body | 是 | `string` | 设备 ID |
| `interface_id` | Body | 是 | `string` | 接口 ID |
| `contracted_download_mbps` | Body | 是 | `number` | 签约下行带宽（Mbps） |
| `contracted_upload_mbps` | Body | 是 | `number` | 签约上行带宽（Mbps） |
| `expected_version` / 其他可选字段 | Body | 否 | `object` | 与 `POST /api/monitoring/wan-links` 相同 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/monitoring/wan-links/lnk-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"link_name": "SH-CT-DIA-01", "device_id": "dev-01", "interface_id": "if-01", "contracted_download_mbps": 2000, "contracted_upload_mbps": 2000, "expected_version": 1}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/monitoring/wan-links/lnk-01",
    json_body={'link_name': 'SH-CT-DIA-01',
     'device_id': 'dev-01',
     'interface_id': 'if-01',
     'contracted_download_mbps': 2000,
     'contracted_upload_mbps': 2000,
     'expected_version': 1},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "lnk-01", "configuration_version": 2, "contracted_download_mbps": 2000 } }
```
- **失败响应示例（409）**：
```json
{ "detail": { "code": "WAN_CIRCUIT_UPDATE_CONFLICT", "message": "Circuit version conflict" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_WAN_LINK` | 参数非法 |
| `404` | `WAN_LINK_NOT_FOUND` | 专线不存在或越权 |
| `409` | `WAN_CIRCUIT_ARCHIVED` / `WAN_CIRCUIT_UPDATE_CONFLICT` / `WAN_LINK_EXISTS` | 已归档、版本冲突或接口重复绑定 |
| `500` | `WAN_LINK_SAVE_FAILED` | 更新失败 |

---

## 删除（归档）WAN 专线（`DELETE /api/monitoring/wan-links/{link_id}`）

### 1. 接口描述
- **功能说明**：软删除（底层执行 `archive_wan_circuit` 归档）指定 WAN 专线，并写入 `WAN_LINK_ARCHIVE` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:archive` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/monitoring/wan-links/{link_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Path | 是 | `string` | WAN 专线 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "id": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/monitoring/wan-links/lnk-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/monitoring/wan-links/lnk-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "id": "lnk-01" }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_LINK_NOT_FOUND", "message": "WAN link not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_LINK_NOT_FOUND` | 专线不存在或超出授权范围 |

---

## 手动触发全局 WAN 专线采集（`POST /api/monitoring/wan-trigger`）

### 1. 接口描述
- **功能说明**：立即触发一次全局 WAN 专线数据采集任务，并记录 `WAN_COLLECTION_TRIGGER` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色，且必须拥有无限制全局 WAN 作用域（否则返回 `403 WAN_GLOBAL_SCOPE_REQUIRED`）。
- **限额与约束**：5 秒冷却防抖（`429`）及全局互斥锁（`409`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-trigger`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（采集执行汇总结果）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-trigger" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/wan-trigger")
print(resp.data)
```
- **成功响应示例**：
```json
{ "collected": 12, "failed": 0 }
```
- **失败响应示例（403）**：
```json
{ "detail": { "code": "WAN_GLOBAL_SCOPE_REQUIRED", "message": "This operation requires an unrestricted cross-tenant WAN resource scope" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `WAN_GLOBAL_SCOPE_REQUIRED` | 非无限制全局 WAN 作用域 |
| `409` | `WAN_COLLECTION_ALREADY_RUNNING` | 采集任务已在运行 |
| `429` | `WAN_RATE_LIMITED` | 距上次触发不足 5 秒 |
| `500` | `WAN_COLLECTION_FAILED` | 执行失败 |

---

## 测试单条 WAN 专线实时采集（`POST /api/monitoring/wan-links/{link_id}/test`）

### 1. 接口描述
- **功能说明**：对指定已保存的 WAN 专线立即执行一次采集测试，并记录 `WAN_LINK_TEST` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:test` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-links/{link_id}/test`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Path | 是 | `string` | WAN 专线 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（采集测试结果含 `status`、`error_code` 及实时指标）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-links/lnk-01/test" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/wan-links/lnk-01/test")
print(resp.data)
```
- **成功响应示例**：
```json
{ "link_id": "lnk-01", "status": "ok", "error_code": null }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_LINK_NOT_FOUND", "message": "WAN link not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_LINK_NOT_FOUND` | 专线不存在或超出授权范围 |

---

## 分页查询 WAN 告警事件（`GET /api/monitoring/wan-alert-events`）

### 1. 接口描述
- **功能说明**：按状态、级别、站点、运营商、专线、时间区间与关键词分页查询 WAN 专线告警事件。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-alert-events`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `status` / `severity` / `site_id` / `provider` / `link_id` / `keyword` / `start_at` / `end_at` | Query | 否 | `string` | 可选筛选条件（均默认 `""`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含分页 `items: object[]`、`total`、`page`、`page_size`、`pages`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-alert-events?status=open&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-alert-events", params={'status': 'open', 'page': 1, 'page_size': 20})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "wev-01", "link_id": "lnk-01", "severity": "major", "status": "open" }], "total": 1, "page": 1, "page_size": 20, "pages": 1 }
```
- **失败响应示例（400）**：
```json
{ "detail": { "code": "INVALID_ALERT_FILTER", "message": "Invalid status filter" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_ALERT_FILTER` | 过滤参数不合法 |

---

## 处置 WAN 告警事件（确认/关闭）（`PATCH /api/monitoring/wan-alert-events/{event_id}`）

### 1. 接口描述
- **功能说明**：对指定 WAN 告警事件执行确认（`acknowledge`）或关闭（`close`）动作并附带处置备注，同时写入审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:update` 权限。
- **限额与约束**：`note` 最大 1000 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/monitoring/wan-alert-events/{event_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `event_id` | Path | 是 | `string` | WAN 告警事件 ID |
| `action` | Body | 是 | `string` | 处置动作：`acknowledge` 或 `close` |
| `note` | Body | 否 | `string` | 处置备注（默认 `""`，最大 1000 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/monitoring/wan-alert-events/wev-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"action": "acknowledge", "note": "已联系运营商排查"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/monitoring/wan-alert-events/wev-01",
    json_body={'action': 'acknowledge', 'note': '已联系运营商排查'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "wev-01", "status": "acknowledged" } }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_ALERT_NOT_FOUND", "message": "WAN alert event not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_ALERT_ACTION` | 非法动作或状态流转 |
| `404` | `WAN_ALERT_NOT_FOUND` / `WAN_RESOURCE_NOT_FOUND` | 告警事件不存在或超出授权范围 |

---

## 查询 WAN 维护窗口列表（`GET /api/monitoring/wan-maintenance-windows`）

### 1. 接口描述
- **功能说明**：列出授权范围内的 WAN 专线维护窗口配置。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-maintenance-windows`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-maintenance-windows" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-maintenance-windows")
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "wmw-01", "name": "ISP Cutover", "starts_at": "2026-12-30T00:00:00Z", "ends_at": "2026-12-30T02:00:00Z", "recurrence": "once" }] }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 WAN 维护窗口（`POST /api/monitoring/wan-maintenance-windows`）

### 1. 接口描述
- **功能说明**：创建一条 WAN 维护窗口（可按站点、专线、设备或线路组生效，支持一次性或周期重复），并写入 `WAN_MAINTENANCE_CREATE` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:create` 权限。
- **限额与约束**：`recurrence` 仅支持 `once` / `daily` / `weekly` / `monthly`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-maintenance-windows`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 维护窗口名称（`1..160`） |
| `starts_at` | Body | 是 | `string` | 开始时间（ISO-8601） |
| `ends_at` | Body | 是 | `string` | 结束时间（ISO-8601） |
| `id` | Body | 否 | `string \| null` | 可选 ID |
| `site_id` / `link_id` / `device_id` / `link_group_id` / `reason` | Body | 否 | `string` | 作用目标与原因（默认 `""`） |
| `timezone` | Body | 否 | `string` | 时区，默认 `Asia/Shanghai` |
| `recurrence` | Body | 否 | `string` | 重复策略：`once`（默认）/ `daily` / `weekly` / `monthly` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-maintenance-windows" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "ISP Cutover", "link_id": "lnk-01", "starts_at": "2026-12-30T00:00:00Z", "ends_at": "2026-12-30T02:00:00Z", "recurrence": "once"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/wan-maintenance-windows",
    json_body={'name': 'ISP Cutover',
     'link_id': 'lnk-01',
     'starts_at': '2026-12-30T00:00:00Z',
     'ends_at': '2026-12-30T02:00:00Z',
     'recurrence': 'once'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "wmw-01", "name": "ISP Cutover", "enabled": true } }
```
- **失败响应示例（400）**：
```json
{ "detail": { "code": "INVALID_MAINTENANCE_WINDOW", "message": "ends_at must be later than starts_at" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_MAINTENANCE_WINDOW` | 维护窗口时间或目标不合法 |
| `404` | `WAN_RESOURCE_NOT_FOUND` | 关联资源不存在或超出授权范围 |

---

## 删除 WAN 维护窗口（`DELETE /api/monitoring/wan-maintenance-windows/{window_id}`）

### 1. 接口描述
- **功能说明**：删除指定的 WAN 维护窗口，并写入 `WAN_MAINTENANCE_DELETE` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:archive` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/monitoring/wan-maintenance-windows/{window_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `window_id` | Path | 是 | `string` | WAN 维护窗口 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "id": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/monitoring/wan-maintenance-windows/wmw-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/monitoring/wan-maintenance-windows/wmw-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "id": "wmw-01" }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_MAINTENANCE_NOT_FOUND", "message": "WAN maintenance window not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_MAINTENANCE_NOT_FOUND` / `WAN_RESOURCE_NOT_FOUND` | 维护窗口不存在或越权 |

---

## 更新 WAN 维护窗口（`PATCH /api/monitoring/wan-maintenance-windows/{window_id}`）

### 1. 接口描述
- **功能说明**：修改指定的 WAN 维护窗口配置，并写入 `WAN_MAINTENANCE_UPDATE` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:update` 权限。
- **限额与约束**：请求体复用 `WanMaintenancePayload`。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/monitoring/wan-maintenance-windows/{window_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `window_id` | Path | 是 | `string` | WAN 维护窗口 ID |
| `name` | Body | 是 | `string` | 维护窗口名称 |
| `starts_at` | Body | 是 | `string` | 开始时间（ISO-8601） |
| `ends_at` | Body | 是 | `string` | 结束时间（ISO-8601） |
| `site_id` / `link_id` / `device_id` / `link_group_id` / `timezone` / `recurrence` / `reason` / `enabled` | Body | 否 | `object` | 其余字段与 `POST /api/monitoring/wan-maintenance-windows` 相同 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/monitoring/wan-maintenance-windows/wmw-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "ISP Cutover", "starts_at": "2026-12-30T01:00:00Z", "ends_at": "2026-12-30T03:00:00Z", "enabled": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/monitoring/wan-maintenance-windows/wmw-01",
    json_body={'name': 'ISP Cutover',
     'starts_at': '2026-12-30T01:00:00Z',
     'ends_at': '2026-12-30T03:00:00Z',
     'enabled': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "wmw-01", "name": "ISP Cutover" } }
```
- **失败响应示例（400）**：
```json
{ "detail": { "code": "INVALID_MAINTENANCE_WINDOW", "message": "Invalid time window" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_MAINTENANCE_WINDOW` | 参数不合法 |
| `404` | `WAN_RESOURCE_NOT_FOUND` | 维护窗口不存在或越权 |

---

## 生成 WAN 周期报表（`POST /api/monitoring/wan-reports`）

### 1. 接口描述
- **功能说明**：按日报/周报/月报类型和统计周期生成授权范围内的 WAN 专线运行报表，并写入 `WAN_REPORT_GENERATE` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:create` 权限。
- **限额与约束**：`report_type` 仅支持 `daily`、`weekly`、`monthly`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-reports`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `report_type` | Body | 是 | `string` | 报表类型：`daily` / `weekly` / `monthly` |
| `period_start` | Body | 是 | `string` | 统计起始日期/时间 |
| `period_end` | Body | 是 | `string` | 统计结束日期/时间 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`（含 `report_id` 及报表摘要）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-reports" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"report_type": "weekly", "period_start": "2026-12-22", "period_end": "2026-12-28"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/wan-reports",
    json_body={'report_type': 'weekly', 'period_start': '2026-12-22', 'period_end': '2026-12-28'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "report_id": "wrpt-01", "report_type": "weekly", "status": "completed" } }
```
- **失败响应示例（400）**：
```json
{ "detail": { "code": "INVALID_WAN_REPORT", "message": "Invalid report period" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_WAN_REPORT` | 报表类型或周期不合法 |

---

## 查询 WAN 周期报表列表（`GET /api/monitoring/wan-reports`）

### 1. 接口描述
- **功能说明**：列出授权范围内已生成的 WAN 报表记录。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`limit` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-reports`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `report_type` | Query | 否 | `string` | 按类型筛选：`daily` / `weekly` / `monthly`（默认 `""`） |
| `limit` | Query | 否 | `integer` | 返回上限，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-reports?report_type=weekly&limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-reports", params={'report_type': 'weekly', 'limit': 20})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "report_id": "wrpt-01", "report_type": "weekly", "status": "completed" }] }
```
- **失败响应示例（422）**：
```json
{ "detail": [{"loc": ["query", "limit"], "msg": "Input should be less than or equal to 100"}] }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取单个 WAN 报表详情（`GET /api/monitoring/wan-reports/{report_id}`）

### 1. 接口描述
- **功能说明**：获取指定 WAN 报表的完整指标明细与摘要。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-reports/{report_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `report_id` | Path | 是 | `string` | WAN 报表 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-reports/wrpt-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-reports/wrpt-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "item": { "report_id": "wrpt-01", "report_type": "weekly", "status": "completed" } }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_REPORT_NOT_FOUND", "message": "WAN report not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_REPORT_NOT_FOUND` | 报表不存在或超出授权范围 |

---

## 标记导出 WAN 报表（`POST /api/monitoring/wan-reports/{report_id}/export`）

### 1. 接口描述
- **功能说明**：将指定已完成的 WAN 报表标记为已导出状态并记录 `WAN_REPORT_EXPORT` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:update` 权限。
- **限额与约束**：仅已完成报表可标记导出。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-reports/{report_id}/export`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `report_id` | Path | 是 | `string` | WAN 报表 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-reports/wrpt-01/export" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/wan-reports/wrpt-01/export")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "report_id": "wrpt-01", "exported": true } }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_REPORT_NOT_FOUND", "message": "Completed WAN report not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_REPORT_NOT_FOUND` | 报表不存在、未完成或越权 |

---

## 查询 WAN 专线探针绑定列表（`GET /api/monitoring/wan-probe-bindings`）

### 1. 接口描述
- **功能说明**：查询授权范围内 WAN 专线与拨测目标的绑定关系，自动过滤掉绑定至不可见专线的记录。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-probe-bindings`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Query | 否 | `string` | 按专线 ID 过滤（默认 `""`） |
| `target_id` | Query | 否 | `string` | 按拨测目标 ID 过滤（默认 `""`） |
| `purpose` | Query | 否 | `string` | 按探针用途过滤（默认 `""`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-probe-bindings?link_id=lnk-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-probe-bindings", params={'link_id': 'lnk-01'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "wpb-01", "link_id": "lnk-01", "target_id": "tgt-01", "purpose": "availability", "version": 1 }] }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_LINK_NOT_FOUND", "message": "WAN link not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_LINK_NOT_FOUND` | 指定的 `link_id` 不存在或超出授权范围 |

---

## 查询 WAN 专线探针执行能力（`GET /api/monitoring/wan-probe-capabilities`）

### 1. 接口描述
- **功能说明**：检查指定 WAN 专线支持的探针执行器类型（`platform` / `device_native` / `agent`）、路由模式及端点源地址能力。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`link_id` 必选（最小长度 `1`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-probe-capabilities`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Query | 是 | `string` | WAN 专线 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含专线支持的探测能力清单）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-probe-capabilities?link_id=lnk-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-probe-capabilities", params={'link_id': 'lnk-01'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "link_id": "lnk-01", "executors": ["platform"], "route_modes": ["default", "source_ip"] }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_LINK_NOT_FOUND", "message": "WAN link not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_LINK_NOT_FOUND` | 专线不存在或超出授权范围 |

---

## 创建 WAN 专线探针绑定（`POST /api/monitoring/wan-probe-bindings`）

### 1. 接口描述
- **功能说明**：将外网拨测目标绑定至指定 WAN 专线以评估端到端可用性、质量或应用可达性，并记录 `WAN_PROBE_BINDING_CREATE` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:create` 权限。
- **限额与约束**：同专线与同目标不可重复绑定（冲突返回 `409 WAN_BINDING_EXISTS`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-probe-bindings`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Body | 是 | `string` | WAN 专线 ID |
| `target_id` | Body | 是 | `string` | 拨测目标 ID |
| `id` | Body | 否 | `string \| null` | 可选绑定 ID |
| `purpose` | Body | 否 | `string \| null` | 用途：`availability` / `quality` / `application` |
| `route_mode` | Body | 否 | `string \| null` | 路由模式：`default` / `source_ip` / `source_interface` / `vrf` |
| `source_ip` / `executor_id` / `source_interface_id` / `vrf_name` | Body | 否 | `string \| null` | 可选源地址、执行器、源接口与 VRF |
| `priority` | Body | 否 | `integer \| null` | 优先级（`1..10000`） |
| `enabled` | Body | 否 | `boolean \| null` | 是否启用 |
| `probe_scope` | Body | 否 | `string \| null` | 探测范围：`access_segment` / `end_to_end_service` / `application` |
| `endpoint_side` | Body | 否 | `string \| null` | 端点侧别：`A` 或 `Z` |
| `executor_type` | Body | 否 | `string \| null` | 执行器类型：`platform` / `device_native` / `agent` |
| `expected_version` | Body | 否 | `integer \| null` | 乐观锁版本（`>= 1`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-probe-bindings" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"link_id": "lnk-01", "target_id": "tgt-01", "purpose": "availability", "route_mode": "default", "priority": 10, "enabled": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/wan-probe-bindings",
    json_body={'link_id': 'lnk-01',
     'target_id': 'tgt-01',
     'purpose': 'availability',
     'route_mode': 'default',
     'priority': 10,
     'enabled': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "wpb-01", "link_id": "lnk-01", "target_id": "tgt-01", "version": 1 } }
```
- **失败响应示例（409）**：
```json
{ "detail": { "code": "WAN_BINDING_EXISTS", "message": "This probe target is already bound to the link" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_WAN_BINDING` | 绑定参数不合法 |
| `404` | `WAN_LINK_NOT_FOUND` | 目标专线不存在或越权 |
| `409` | `WAN_BINDING_EXISTS` | 同一拨测目标已绑定该专线 |
| `500` | `WAN_BINDING_SAVE_FAILED` | 保存失败 |

---

## 更新 WAN 专线探针绑定（`PATCH /api/monitoring/wan-probe-bindings/{binding_id}`）

### 1. 接口描述
- **功能说明**：使用必填 `expected_version` 乐观锁更新指定探针绑定配置，不允许变更所属 `link_id`，并写入审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:update` 权限。
- **限额与约束**：`expected_version` 必选且 `>= 1`；若修改 `link_id` 返回 `400 WAN_BINDING_LINK_IMMUTABLE`。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/monitoring/wan-probe-bindings/{binding_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `binding_id` | Path | 是 | `string` | 探针绑定 ID |
| `link_id` | Body | 是 | `string` | 原所属 WAN 专线 ID（不可变更） |
| `target_id` | Body | 是 | `string` | 拨测目标 ID |
| `expected_version` | Body | 是 | `integer` | 乐观锁版本号（`>= 1`） |
| `purpose` / `route_mode` / `source_ip` / `priority` / `enabled` / `probe_scope` / `endpoint_side` / `executor_type` / `executor_id` / `source_interface_id` / `vrf_name` | Body | 否 | `object` | 其余字段与 `POST /api/monitoring/wan-probe-bindings` 相同 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/monitoring/wan-probe-bindings/wpb-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"link_id": "lnk-01", "target_id": "tgt-01", "expected_version": 1, "enabled": false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/monitoring/wan-probe-bindings/wpb-01",
    json_body={'link_id': 'lnk-01', 'target_id': 'tgt-01', 'expected_version': 1, 'enabled': False},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "wpb-01", "version": 2, "enabled": false } }
```
- **失败响应示例（409）**：
```json
{ "detail": { "code": "WAN_BINDING_VERSION_CONFLICT", "message": "Probe binding changed since it was loaded" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `WAN_BINDING_LINK_IMMUTABLE` / `INVALID_WAN_BINDING` | 尝试更换所属专线或参数非法 |
| `404` | `WAN_BINDING_NOT_FOUND` | 绑定记录不存在或越权 |
| `409` | `WAN_BINDING_VERSION_CONFLICT` | 版本冲突 |

---

## 删除 WAN 专线探针绑定（`DELETE /api/monitoring/wan-probe-bindings/{binding_id}`）

### 1. 接口描述
- **功能说明**：删除指定的 WAN 专线探针绑定记录，并写入 `WAN_PROBE_BINDING_DELETE` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:archive` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/monitoring/wan-probe-bindings/{binding_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `binding_id` | Path | 是 | `string` | 探针绑定 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "id": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/monitoring/wan-probe-bindings/wpb-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/monitoring/wan-probe-bindings/wpb-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "id": "wpb-01" }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_BINDING_NOT_FOUND", "message": "WAN probe binding not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_BINDING_NOT_FOUND` | 绑定记录不存在或越权 |

---

## 刷新探针绑定路由证据（`POST /api/monitoring/wan-probe-bindings/{binding_id}/refresh-evidence`）

### 1. 接口描述
- **功能说明**：重新核验并刷新指定探针绑定的实际路由路径证据（`route_evidence`），并记录 `WAN_PROBE_EVIDENCE_REFRESH` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:test` 权限。
- **限额与约束**：若并发修改冲突返回 `409 WAN_BINDING_VERSION_CONFLICT`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-probe-bindings/{binding_id}/refresh-evidence`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `binding_id` | Path | 是 | `string` | 探针绑定 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-probe-bindings/wpb-01/refresh-evidence" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/wan-probe-bindings/wpb-01/refresh-evidence")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "wpb-01", "route_evidence": { "evidence_status": "verified" } } }
```
- **失败响应示例（409）**：
```json
{ "detail": { "code": "WAN_BINDING_VERSION_CONFLICT", "message": "Probe binding changed since it was loaded" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_BINDING_NOT_FOUND` | 绑定不存在或越权 |
| `409` | `WAN_BINDING_VERSION_CONFLICT` | 版本冲突 |

---

## 分页查询 WAN 关联分析事件（`GET /api/monitoring/wan-correlations`）

### 1. 接口描述
- **功能说明**：按状态、事件码、级别、站点、运营商、时间窗口与关键词分页查询 WAN 关联根因事件。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-correlations`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `status` / `code` / `severity` / `site_id` / `provider` / `keyword` / `start_at` / `end_at` | Query | 否 | `string` | 可选筛选条件（默认 `""`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含分页 `items: object[]`、`total`、`page`、`page_size`、`pages`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-correlations?page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-correlations", params={'page': 1, 'page_size': 20})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "wcor-01", "code": "ISP_PACKET_LOSS", "severity": "major", "status": "open" }], "total": 1, "page": 1, "page_size": 20, "pages": 1 }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取单个 WAN 关联分析事件详情（`GET /api/monitoring/wan-correlations/{event_id}`）

### 1. 接口描述
- **功能说明**：获取指定 WAN 关联分析事件的证据、受影响专线与诊断结论。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-correlations/{event_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `event_id` | Path | 是 | `string` | 关联事件 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-correlations/wcor-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-correlations/wcor-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "item": { "id": "wcor-01", "code": "ISP_PACKET_LOSS", "status": "open" } }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_CORRELATION_NOT_FOUND", "message": "WAN correlation event not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_CORRELATION_NOT_FOUND` | 关联事件不存在或越权 |

---

## 查询 WAN 容量扩容建议列表（`GET /api/monitoring/wan-capacity-recommendations`）

### 1. 接口描述
- **功能说明**：查询基于带宽利用率趋势生成的 WAN 专线容量建议列表，可选按 `link_id` 过滤。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-capacity-recommendations`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `link_id` | Query | 否 | `string` | 按专线 ID 过滤（默认 `""`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-capacity-recommendations?link_id=lnk-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-capacity-recommendations", params={'link_id': 'lnk-01'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "wcap-01", "link_id": "lnk-01", "status": "observing", "recommended_mbps": 2000 }] }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 评审更新 WAN 容量建议状态（`PATCH /api/monitoring/wan-capacity-recommendations/{recommendation_id}`）

### 1. 接口描述
- **功能说明**：将指定 WAN 容量建议的状态更新为观察中/待评审/已处理/不适用并记录备注，同时写入审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:update` 权限。
- **限额与约束**：`note` 最大 1000 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/monitoring/wan-capacity-recommendations/{recommendation_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `recommendation_id` | Path | 是 | `string` | 容量建议 ID |
| `status` | Body | 是 | `string` | 目标状态：`observing` / `review` / `handled` / `not_applicable` |
| `note` | Body | 否 | `string` | 评审说明（默认 `""`，最大 1000 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/monitoring/wan-capacity-recommendations/wcap-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"status": "review", "note": "纳入下季度扩容计划"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/monitoring/wan-capacity-recommendations/wcap-01",
    json_body={'status': 'review', 'note': '纳入下季度扩容计划'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "wcap-01", "status": "review" } }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_CAPACITY_NOT_FOUND", "message": "WAN capacity recommendation not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_WAN_CAPACITY_STATUS` | 状态值非法 |
| `404` | `WAN_CAPACITY_NOT_FOUND` | 建议记录不存在或越权 |

---

## 获取 WAN 运营驾驶舱数据（`GET /api/monitoring/wan-cockpit`）

### 1. 接口描述
- **功能说明**：聚合授权范围内的 WAN 专线健康、SLA 概览、活跃关联事件、容量风险与运营商对比数据。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-cockpit`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（WAN 驾驶舱综合视图数据）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-cockpit" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-cockpit")
print(resp.data)
```
- **成功响应示例**：
```json
{ "summary": { "total_links": 12, "healthy_links": 11 }, "correlations": [], "capacity_risks": [] }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 手动重算全局 WAN 关联事件（`POST /api/monitoring/wan-correlation-recompute`）

### 1. 接口描述
- **功能说明**：立即触发全局 WAN 关联分析事件重算，并写入 `WAN_CORRELATION_RECOMPUTE` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，且必须具备无限制全局 WAN 作用域。
- **限额与约束**：非全局作用域返回 `403 WAN_GLOBAL_SCOPE_REQUIRED`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-correlation-recompute`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（重算结果统计）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-correlation-recompute" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/wan-correlation-recompute")
print(resp.data)
```
- **成功响应示例**：
```json
{ "recomputed": true, "event_count": 3 }
```
- **失败响应示例（403）**：
```json
{ "detail": { "code": "WAN_GLOBAL_SCOPE_REQUIRED", "message": "This operation requires an unrestricted cross-tenant WAN resource scope" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `WAN_GLOBAL_SCOPE_REQUIRED` | 非全局 WAN 作用域 |

---

## 手动重算全局 WAN 容量建议（`POST /api/monitoring/wan-capacity-recompute`）

### 1. 接口描述
- **功能说明**：立即触发全局 WAN 容量扩容建议重算，并写入 `WAN_CAPACITY_RECOMPUTE` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，且必须具备无限制全局 WAN 作用域。
- **限额与约束**：非全局作用域返回 `403 WAN_GLOBAL_SCOPE_REQUIRED`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-capacity-recompute`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（容量建议重算结果）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-capacity-recompute" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/wan-capacity-recompute")
print(resp.data)
```
- **成功响应示例**：
```json
{ "generated": 2 }
```
- **失败响应示例（403）**：
```json
{ "detail": { "code": "WAN_GLOBAL_SCOPE_REQUIRED", "message": "This operation requires an unrestricted cross-tenant WAN resource scope" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `WAN_GLOBAL_SCOPE_REQUIRED` | 非全局 WAN 作用域 |

---

## 查询 WAN 线路组列表（`GET /api/monitoring/wan-link-groups`）

### 1. 接口描述
- **功能说明**：列出授权范围内的 WAN 主备/负载均衡线路组及其成员列表。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-link-groups`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-link-groups" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-link-groups")
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "wgrp-01", "group_name": "SH-HQ-Egress", "mode": "primary_backup", "members": [] }] }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 WAN 线路组（`POST /api/monitoring/wan-link-groups`）

### 1. 接口描述
- **功能说明**：创建 WAN 主备（`primary_backup`）或负载均衡（`load_balanced`）线路组并绑定成员专线，同时写入审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:create` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-link-groups`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_name` | Body | 是 | `string` | 线路组名称（`1..128`） |
| `id` | Body | 否 | `string \| null` | 可选 ID |
| `mode` | Body | 否 | `string` | 组模式：`primary_backup`（默认）/ `load_balanced` |
| `site_id` / `provider` | Body | 否 | `string` | 站点与运营商（默认 `""`） |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |
| `members` | Body | 否 | `object[]` | 成员列表（默认 `[]`），每项含 `link_id`（必填）、`role`（`primary` / `backup` / `load_balanced`）、`priority`（`1..10000`，默认 `100`）、`weight`（`1..1000`，默认 `1`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-link-groups" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"group_name": "SH-HQ-Egress", "mode": "primary_backup", "site_id": "site-dc1", "members": [{"link_id": "lnk-01", "role": "primary", "priority": 100}]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/wan-link-groups",
    json_body={'group_name': 'SH-HQ-Egress',
     'mode': 'primary_backup',
     'site_id': 'site-dc1',
     'members': [{'link_id': 'lnk-01', 'role': 'primary', 'priority': 100}]},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "wgrp-01", "group_name": "SH-HQ-Egress", "mode": "primary_backup" } }
```
- **失败响应示例（400）**：
```json
{ "detail": { "code": "INVALID_WAN_GROUP", "message": "Invalid link group member" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_WAN_GROUP` | 线路组配置或成员非法 |
| `404` | `WAN_RESOURCE_NOT_FOUND` | 成员专线不存在或越权 |

---

## 更新 WAN 线路组（`PATCH /api/monitoring/wan-link-groups/{group_id}`）

### 1. 接口描述
- **功能说明**：更新指定 WAN 线路组及其成员配置，并记录 `WAN_GROUP_UPDATE` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:update` 权限。
- **限额与约束**：请求体复用 `WanLinkGroupPayload`。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/monitoring/wan-link-groups/{group_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | 线路组 ID |
| `group_name` | Body | 是 | `string` | 线路组名称（`1..128`） |
| `mode` / `site_id` / `provider` / `enabled` / `members` | Body | 否 | `object` | 与 `POST /api/monitoring/wan-link-groups` 相同 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/monitoring/wan-link-groups/wgrp-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"group_name": "SH-HQ-Egress", "mode": "load_balanced", "enabled": true, "members": []}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/monitoring/wan-link-groups/wgrp-01",
    json_body={'group_name': 'SH-HQ-Egress', 'mode': 'load_balanced', 'enabled': True, 'members': []},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "wgrp-01", "mode": "load_balanced" } }
```
- **失败响应示例（400）**：
```json
{ "detail": { "code": "INVALID_WAN_GROUP", "message": "Invalid link group" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_WAN_GROUP` | 线路组参数非法 |
| `404` | `WAN_RESOURCE_NOT_FOUND` | 线路组或成员越权/不存在 |

---

## 获取 WAN 逻辑服务概览统计（`GET /api/monitoring/wan-services/overview`）

### 1. 接口描述
- **功能说明**：统计授权范围内 WAN 逻辑服务的生命周期数量（`active` / `inactive` / `retired`）与端到端路径健康状态分布（`healthy` / `degraded` / `unhealthy` / `unknown`）。
- **鉴权与权限**：需要 `Viewer` 及以上角色；仅计入全部端点与成员线路均可见的逻辑服务。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-services/overview`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `total_services`、`active_services`、`inactive_services`、`retired_services`、`path_healthy_services`、`path_degraded_services`、`path_unhealthy_services`、`path_unknown_services`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-services/overview" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-services/overview")
print(resp.data)
```
- **成功响应示例**：
```json
{ "total_services": 4, "active_services": 4, "inactive_services": 0, "retired_services": 0, "path_healthy_services": 3, "path_degraded_services": 1, "path_unhealthy_services": 0, "path_unknown_services": 0 }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分页查询 WAN 逻辑服务列表（`GET /api/monitoring/wan-services`）

### 1. 接口描述
- **功能说明**：分页查询当前用户授权范围内全部端点与成员线路均可见的 WAN 逻辑服务列表，同时附带 `summary` 概览统计。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`），`keyword` 最大 160 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-services`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `keyword` | Query | 否 | `string` | 关键词搜索（最大 160 字符，默认 `""`） |
| `service_type` | Query | 否 | `string \| null` | `unknown` / `l3vpn` / `l2vpn` / `sdwan_overlay` / `ipsec_vpn` / `cloud_private` / `other` |
| `status` | Query | 否 | `string \| null` | `active` / `inactive` / `retired` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `items: object[]`、`total`、`page`、`page_size`、`pages`、`summary`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-services?status=active&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-services", params={'status': 'active', 'page': 1, 'page_size': 20})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "wsvc-01", "name": "SH-BJ MPLS", "service_type": "l3vpn", "status": "active" }], "total": 1, "page": 1, "page_size": 20, "pages": 1, "summary": { "total_services": 1 } }
```
- **失败响应示例（422）**：
```json
{ "detail": [{"loc": ["query", "page_size"], "msg": "Input should be less than or equal to 100"}] }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 WAN 逻辑服务路径 SLA（`GET /api/monitoring/wan-services/{service_id}/sla`）

### 1. 接口描述
- **功能说明**：读取指定 WAN 逻辑服务在给定小时窗口与路径维度下的观测样本及最新路径健康状态（当前版本策略与覆盖率未落库时 `sla_status` 显式返回 `insufficient_data`）。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`hours` 范围 `1..8760`（默认 `24`）；`path_scope` 仅支持 `""`、`ce_pe`、`ce_ce`、`end_to_end`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-services/{service_id}/sla`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `service_id` | Path | 是 | `string` | WAN 逻辑服务 ID |
| `hours` | Query | 否 | `integer` | 回溯小时数，默认 `24`，范围 `1..8760` |
| `path_scope` | Query | 否 | `string` | 路径范围：`""`（默认）/ `ce_pe` / `ce_ce` / `end_to_end` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `service_id`、`configuration_version`、`path_scope`、`last_observed_at`、`evidence_count`、`window_hours`、`sla_status`、`sla_reason`、`latest_path_status`、`latest_path_reason`、`samples: object[]`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-services/wsvc-01/sla?hours=24&path_scope=end_to_end" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/monitoring/wan-services/wsvc-01/sla",
    params={'hours': 24, 'path_scope': 'end_to_end'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "service_id": "wsvc-01", "sla_status": "insufficient_data", "sla_reason": "policy_and_coverage_unavailable", "latest_path_status": "unknown", "latest_path_reason": "insufficient_data", "samples": [] }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_SERVICE_NOT_FOUND", "message": "WAN service not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_SERVICE_NOT_FOUND` | 逻辑服务不存在或超出授权范围 |
| `422` | `INVALID_WAN_SERVICE` | 参数不合法 |

---

## 查询 WAN 逻辑服务关联事件（`GET /api/monitoring/wan-services/{service_id}/correlations`）

### 1. 接口描述
- **功能说明**：聚合指定 WAN 逻辑服务所有可见成员专线上的关联分析事件并分页返回（标注 `association_type: "service_member"` 与 `service_health_evidence: false`）。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-services/{service_id}/correlations`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `service_id` | Path | 是 | `string` | WAN 逻辑服务 ID |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含分页 `items: object[]`、`total`、`page`、`page_size`、`pages`、`resource_type`、`resource_id`、`service_id`、`association_type`、`association_label`、`service_health_evidence`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-services/wsvc-01/correlations?page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-services/wsvc-01/correlations", params={'page': 1, 'page_size': 20})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [], "total": 0, "page": 1, "page_size": 20, "pages": 1, "resource_type": "wan_service", "resource_id": "wsvc-01", "service_id": "wsvc-01", "association_type": "service_member", "service_health_evidence": false }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_SERVICE_NOT_FOUND", "message": "WAN service not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_SERVICE_NOT_FOUND` | 逻辑服务不存在或越权 |

---

## 获取单个 WAN 逻辑服务详情（`GET /api/monitoring/wan-services/{service_id}`）

### 1. 接口描述
- **功能说明**：获取指定 WAN 逻辑服务的全部端点、成员线路与配置版本信息。
- **鉴权与权限**：需要 `Viewer` 及以上角色，要求服务全部端点与成员专线均在授权范围内。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/wan-services/{service_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `service_id` | Path | 是 | `string` | WAN 逻辑服务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/wan-services/wsvc-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/wan-services/wsvc-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "item": { "id": "wsvc-01", "name": "SH-BJ MPLS", "service_type": "l3vpn", "configuration_version": 1, "endpoints": [], "members": [] } }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "WAN_SERVICE_NOT_FOUND", "message": "WAN service not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `WAN_SERVICE_NOT_FOUND` | 逻辑服务不存在或超出授权范围 |

---

## 创建 WAN 逻辑服务（`POST /api/monitoring/wan-services`）

### 1. 接口描述
- **功能说明**：创建一个跨多端点、多承载专线的 WAN 逻辑服务，严格校验全部端点与成员专线均在当前用户授权范围内，并写入 `WAN_SERVICE_CREATE` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:create` 与 `wan_link:view` 交集作用域。
- **限额与约束**：`endpoints` 数量必须为 `2..100` 且 `endpoint_key` 唯一；同租户内 `service_code` 不可重复。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/wan-services`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 服务名称（`1..160`） |
| `endpoints` | Body | 是 | `object[]` | 端点数组（`2..100` 项，`endpoint_key` 唯一），含 `endpoint_key`（必填）、`site_id`（必填）、`endpoint_role`、`endpoint_type`（`managed` / `unmanaged`）、`device_id`、`interface_id`、`if_index`、`endpoint_name` |
| `service_code` | Body | 否 | `string \| null` | 租户内唯一服务编码（最大 128 字符） |
| `service_type` | Body | 否 | `string` | 默认 `unknown`；支持 `l3vpn` / `l2vpn` / `sdwan_overlay` / `ipsec_vpn` / `cloud_private` / `other` |
| `description` | Body | 否 | `string` | 描述（默认 `""`，最大 2000 字符） |
| `status` | Body | 否 | `string` | `active`（默认）/ `inactive` / `retired` |
| `members` | Body | 否 | `object[]` | 成员专线数组（默认 `[]`），含 `circuit_id`（必填）、`membership_role`（`transport` / `access` / `primary` / `backup` / `other`）、`sort_order`（`>= 0`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/wan-services" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "SH-BJ MPLS",
    "service_code": "SVC-MPLS-01",
    "service_type": "l3vpn",
    "endpoints": [
      { "endpoint_key": "ep-sh", "site_id": "site-dc1", "endpoint_type": "unmanaged", "endpoint_name": "SH CE" },
      { "endpoint_key": "ep-bj", "site_id": "site-dc2", "endpoint_type": "unmanaged", "endpoint_name": "BJ CE" }
    ],
    "members": [{ "circuit_id": "lnk-01", "membership_role": "primary", "sort_order": 0 }]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/wan-services",
    json_body={'name': 'SH-BJ MPLS',
     'service_code': 'SVC-MPLS-01',
     'service_type': 'l3vpn',
     'endpoints': [{'endpoint_key': 'ep-sh',
                    'site_id': 'site-dc1',
                    'endpoint_type': 'unmanaged',
                    'endpoint_name': 'SH CE'},
                   {'endpoint_key': 'ep-bj',
                    'site_id': 'site-dc2',
                    'endpoint_type': 'unmanaged',
                    'endpoint_name': 'BJ CE'}],
     'members': [{'circuit_id': 'lnk-01', 'membership_role': 'primary', 'sort_order': 0}]},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "wsvc-01", "name": "SH-BJ MPLS", "configuration_version": 1 } }
```
- **失败响应示例（409）**：
```json
{ "detail": { "code": "WAN_SERVICE_EXISTS", "message": "A service with this code already exists in the tenant" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `WAN_SERVICE_SCOPE_MISMATCH` | 读写授权租户范围不一致 |
| `404` | `WAN_SERVICE_SCOPE_DENIED` / `WAN_SERVICE_NOT_FOUND` | 端点或成员专线超出授权范围 |
| `409` | `WAN_SERVICE_EXISTS` | 租户内 `service_code` 重复 |
| `422` | `INVALID_WAN_SERVICE` | 服务定义不合法 |

---

## 更新 WAN 逻辑服务（`PATCH /api/monitoring/wan-services/{service_id}`）

### 1. 接口描述
- **功能说明**：使用必填 `expected_version` 乐观锁局部更新指定 WAN 逻辑服务（至少提供一个待更新字段），校验端点与成员可见性后写入审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `wan_link:update` 与 `wan_link:view` 交集作用域。
- **限额与约束**：若未提供任何可更新字段返回 `422 INVALID_WAN_SERVICE`；版本冲突返回 `409 WAN_SERVICE_VERSION_CONFLICT`。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/monitoring/wan-services/{service_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `service_id` | Path | 是 | `string` | WAN 逻辑服务 ID |
| `expected_version` | Body | 是 | `integer` | 乐观锁版本号（`>= 1`） |
| `name` | Body | 否 | `string \| null` | 服务名称（`1..160`） |
| `service_code` | Body | 否 | `string \| null` | 服务编码（最大 128 字符） |
| `service_type` | Body | 否 | `string \| null` | 服务类型枚举 |
| `description` | Body | 否 | `string \| null` | 描述（最大 2000 字符） |
| `status` | Body | 否 | `string \| null` | `active` / `inactive` / `retired` |
| `endpoints` | Body | 否 | `object[] \| null` | 替换端点数组（`2..100` 项且 `endpoint_key` 唯一） |
| `members` | Body | 否 | `object[] \| null` | 替换成员专线数组 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/monitoring/wan-services/wsvc-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"expected_version": 1, "description": "上海至北京主干 MPLS"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/monitoring/wan-services/wsvc-01",
    json_body={'expected_version': 1, 'description': '上海至北京主干 MPLS'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "wsvc-01", "configuration_version": 2, "description": "上海至北京主干 MPLS" } }
```
- **失败响应示例（409）**：
```json
{ "detail": { "code": "WAN_SERVICE_VERSION_CONFLICT", "message": "WAN service changed since it was loaded" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `WAN_SERVICE_SCOPE_MISMATCH` | 读写授权租户范围不一致 |
| `404` | `WAN_SERVICE_NOT_FOUND` / `WAN_SERVICE_SCOPE_DENIED` | 服务、端点或成员专线不存在/越权 |
| `409` | `WAN_SERVICE_VERSION_CONFLICT` / `WAN_SERVICE_EXISTS` | 乐观锁冲突或 `service_code` 重复 |
| `422` | `INVALID_WAN_SERVICE` | 无有效更新字段或参数非法 |
