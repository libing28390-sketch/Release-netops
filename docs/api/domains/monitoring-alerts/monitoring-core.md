# 核心监控、设备遥测、事件与外网拨测接口

本文件覆盖 `backend/api/monitoring.py` 中的核心监控采集状态、设备实时与趋势遥测、设备健康与异常事件（Incidents）处置以及外网拨测（Outbound Probe）与拨测目标策略接口（共 30 个接口）。广域网专线（WAN）与逻辑服务接口见 [monitoring-wan.md](./monitoring-wan.md)，公共鉴权与错误响应格式见 [authentication.md](../../authentication.md) 与 [error-codes.md](../../error-codes.md)。

---

## 查询全局采集状态与汇总（`GET /api/monitoring/collection-status`）

### 1. 接口描述
- **功能说明**：按租户与资产授权范围查询设备采集器状态明细及按状态/采集器维度的汇总信息。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 资源范围过滤；若指定不可见 `device_id` 返回 `404`。
- **限额与约束**：只读查询，可选按 `device_id`、`site_id`、`collector` 筛选。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/collection-status`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Query | 否 | `string \| null` | 按设备 ID 过滤（需在授权范围内） |
| `site_id` | Query | 否 | `string \| null` | 按站点 ID 过滤 |
| `collector` | Query | 否 | `string \| null` | 按采集器类型过滤 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 设备采集状态列表 |
| `summary` | `object` | 采集状态聚合汇总（含 `by_status`、`by_collector`、`queues`、`sweeps`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/collection-status?site_id=site-dc1" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/collection-status", params={'site_id': 'site-dc1'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    { "device_id": "dev-01", "collector": "snmp_interface", "status": "ok", "last_success_at": "2026-12-29T06:00:00Z" }
  ],
  "summary": { "by_status": { "ok": 24, "failed": 0 }, "by_collector": { "snmp_interface": 24 } }
}
```
- **失败响应示例（404）**：
```json
{ "detail": "Device not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Device not found` | 指定的 `device_id` 不存在或超出当前用户授权范围 |

---

## 查询单设备采集状态（`GET /api/monitoring/device/{device_id}/collection-status`）

### 1. 接口描述
- **功能说明**：获取指定设备在所有采集维度（SNMP、SSH、ICMP 等）上的最新采集状态记录。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 校验设备可见性。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/device/{device_id}/collection-status`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"device_id": string, "items": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/device/dev-01/collection-status" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/device/dev-01/collection-status")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "device_id": "dev-01",
  "items": [
    { "collector": "snmp_interface", "status": "ok", "consecutive_failures": 0 }
  ]
}
```
- **失败响应示例（404）**：
```json
{ "detail": "Device not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Device not found` | 设备不存在或不在当前用户授权范围内 |

---

## 触发单设备采集诊断（`POST /api/monitoring/device/{device_id}/diagnostics`）

### 1. 接口描述
- **功能说明**：异步执行指定设备的采集连通性与协议诊断；若附带 `incident_id`，自动将诊断结论追加写入该监控事件的时间线。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验设备与可选事件的可见性。
- **限额与约束**：同步等待诊断完成后返回结果。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/device/{device_id}/diagnostics`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |
| `incident_id` | Query | 否 | `string \| null` | 关联监控事件 ID（传入后会将诊断结果记录至事件时间线） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（包含设备标识、`status` 与各协议检查项 `checks`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/device/dev-01/diagnostics?incident_id=inc-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/device/dev-01/diagnostics", params={'incident_id': 'inc-01'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "device_id": "dev-01",
  "hostname": "core-sw01",
  "status": "ok",
  "checks": { "icmp": "ok", "snmp": "ok" }
}
```
- **失败响应示例（404）**：
```json
{ "detail": "Device not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `401` | `Not authenticated` | 缺少有效会话令牌 |
| `404` | `Device not found` / `Incident not found` | 目标设备或关联事件不存在/超出授权范围 |

---

## 搜索在线监控设备（`GET /api/monitoring/search-devices`）

### 1. 接口描述
- **功能说明**：按主机名或 IP 子串快速检索当前授权范围内状态为 `online` 的设备列表。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 过滤。
- **限额与约束**：`q` 为空时直接返回空数组；`limit` 范围 `1..50`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/search-devices`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 主机名或 IP 模糊匹配关键词（默认 `""`） |
| `limit` | Query | 否 | `integer` | 返回上限，默认 `20`，范围 `1..50` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[], "query": string}`，每项包含 `id`、`hostname`、`ip_address`、`platform`、`role`、`site`、`status`、`device_category`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/search-devices?q=core&limit=10" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/search-devices", params={'q': 'core', 'limit': 10})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    { "id": "dev-01", "hostname": "core-sw01", "ip_address": "198.51.100.11", "platform": "h3c_comware", "role": "core", "site": "上海一区", "status": "online", "device_category": "switch" }
  ],
  "query": "core"
}
```
- **失败响应示例（422）**：
```json
{ "detail": [{"loc": ["query", "limit"], "msg": "Input should be less than or equal to 50"}] }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分页查询监控网络设备列表（`GET /api/monitoring/network-devices`）

### 1. 接口描述
- **功能说明**：分页查询授权范围内的网络设备（自动排除服务器类资产），同时返回站点筛选项和在线/离线数量统计。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 过滤。
- **限额与约束**：`page` 范围 `1..100000`（默认 `1`），`page_size` 范围 `10..100`（默认 `30`），`q` 最大 120 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/network-devices`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 主机名/IP 关键词（最大 120 字符，默认 `""`） |
| `site_id` | Query | 否 | `string` | 站点 ID，默认 `all`（最大 120 字符） |
| `status` | Query | 否 | `string` | 在线状态：`all`（默认）/ `online` / `offline` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，范围 `1..100000` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `30`，范围 `10..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 网络设备列表（含 `id`、`hostname`、`ip_address`、`platform`、`status`、`compliance`、`role`、`device_category`、`model`、`version`、`sys_name`、`site_id`、`site`） |
| `total` | `integer` | 当前筛选条件总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页大小 |
| `pages` | `integer` | 总页数 |
| `query` | `string` | 归一化搜索词 |
| `site_id` | `string` | 当前站点筛选值 |
| `status` | `string` | 当前状态筛选值 |
| `site_options` | `object[]` | 可用站点选项（`id`、`name`、`device_count`） |
| `status_counts` | `object` | 在线/离线统计（`online`、`offline`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/network-devices?status=online&page=1&page_size=30" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/network-devices", params={'status': 'online', 'page': 1, 'page_size': 30})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    { "id": "dev-01", "hostname": "core-sw01", "ip_address": "198.51.100.11", "platform": "h3c_comware", "status": "online", "site_id": "site-dc1", "site": "上海一区" }
  ],
  "total": 1,
  "page": 1,
  "page_size": 30,
  "pages": 1,
  "query": "",
  "site_id": "all",
  "status": "online",
  "site_options": [{ "id": "site-dc1", "name": "上海一区", "device_count": 1 }],
  "status_counts": { "online": 1, "offline": 0 }
}
```
- **失败响应示例（422）**：
```json
{ "detail": [{"loc": ["query", "status"], "msg": "Input should be 'all', 'online' or 'offline'"}] }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 关键词检索网络设备（`GET /api/monitoring/network-device-search`）

### 1. 接口描述
- **功能说明**：按必填关键词快速检索授权范围内的网络设备（在线设备优先排序），用于下拉选择器与自动补全。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 过滤。
- **限额与约束**：`q` 必选（长度 `1..120`）；`limit` 范围 `10..200`（默认 `100`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/network-device-search`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 是 | `string` | 主机名或 IP 关键词（长度 `1..120`） |
| `limit` | Query | 否 | `integer` | 返回上限，默认 `100`，范围 `10..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[], "query": string, "limit": integer, "has_more": boolean}`，每项包含 `id`、`hostname`、`ip_address`、`platform`、`status`、`model`、`version`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/network-device-search?q=198.51.100&limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/network-device-search", params={'q': '198.51.100', 'limit': 20})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    { "id": "dev-01", "hostname": "core-sw01", "ip_address": "198.51.100.11", "platform": "h3c_comware", "status": "online", "model": "S6850", "version": "7.1" }
  ],
  "query": "198.51.100",
  "limit": 20,
  "has_more": false
}
```
- **失败响应示例（422）**：
```json
{ "detail": [{"loc": ["query", "q"], "msg": "Field required"}] }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取监控总览仪表盘数据（`GET /api/monitoring/overview`）

### 1. 接口描述
- **功能说明**：聚合设备在线/健康统计、接口状态与 Top 24 热点接口、近 60 分钟流量/错包/丢包汇总、未恢复告警统计、平台自身运行健康（数据库、采集器、队列、WebSocket、Redis）以及活跃事件概览。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 范围隔离缓存键。
- **限额与约束**：服务端内置 30 秒进程内缓存与并发合流保护（single-flight），可通过 `force_refresh=true` 强制刷新。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/overview`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `force_refresh` | Query | 否 | `boolean` | 是否绕过 30 秒缓存强制重算，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `online_devices` / `offline_devices` / `unknown_devices` / `total_devices` | `integer` | 设备在线、离线、未知及总数 |
| `interfaces_up` / `interfaces_down` / `high_util_interfaces` | `integer` | UP、DOWN 及利用率 `>= 85%` 的高负载接口数 |
| `in_pkts_window` / `out_pkts_window` / `errors_window` / `drops_window` | `integer` | 近 `stats_window_minutes`（固定 60 分钟）内汇总报文/错误/丢包数 |
| `stats_window_minutes` | `integer` | 统计窗口分钟数（固定 `60`） |
| `open_alerts` / `alerts_24h` | `integer` | 当前未抑制未恢复告警数与近 24 小时告警总数 |
| `open_alert_severity_counts` | `object` | 级别计数（`critical`、`major`、`warning`） |
| `top_hot_interfaces` | `object[]` | 最多 24 条热点/异常接口列表 |
| `recent_open_alerts` | `object[]` | 最近 8 条未恢复告警 |
| `device_health_summary` / `top_risky_devices` / `collection_anomaly_devices` | `object` | 设备健康评估汇总、高风险设备与采集异常设备 |
| `data_confidence_avg` | `number \| null` | 平均数据可信度 |
| `last_collection_at` / `updated_at` | `string \| null` | 最近采集时间与总览更新时间 |
| `platform_health` | `object` | 平台自身健康（`database`、`collectors`、`queue`、`workers`、`websocket`、`redis`、`sweeps`、`updated_at`） |
| `active_incidents` / `critical_incidents` | `integer` | 活跃事件数与严重事件数 |
| `top_incidents` | `object[]` | 前 5 条活跃监控事件 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/overview?force_refresh=false" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/overview", params={'force_refresh': False})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "online_devices": 42,
  "offline_devices": 1,
  "unknown_devices": 0,
  "total_devices": 43,
  "interfaces_up": 620,
  "interfaces_down": 14,
  "high_util_interfaces": 3,
  "stats_window_minutes": 60,
  "open_alerts": 5,
  "open_alert_severity_counts": { "critical": 1, "major": 2, "warning": 2 },
  "alerts_24h": 18,
  "active_incidents": 2,
  "critical_incidents": 1,
  "updated_at": "2026-12-29T06:00:00+00:00"
}
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取单设备实时监控指标与接口遥测（`GET /api/monitoring/device/{device_id}/realtime`）

### 1. 接口描述
- **功能说明**：读取指定设备在近窗口内的实时遥测数据。对服务器类设备返回 `device_telemetry_samples` 时序；对网络设备返回过滤虚拟接口后的最新物理 UP 接口快照（最多 200 条，附带原始 SNMP 计数器及质量标志）、聚合摘要与实时时间序列，并融合 VictoriaMetrics 硬件指标（CPU、内存、温度、运行时间）。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 校验设备可见性。
- **限额与约束**：`window_minutes` 范围 `1..180`（默认 `15`）；`limit` 范围 `50..2000`（默认 `600`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/device/{device_id}/realtime`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `window_minutes` | Query | 否 | `integer` | 实时回溯窗口分钟数，默认 `15`，范围 `1..180` |
| `limit` | Query | 否 | `integer` | 原始遥测采样读取上限，默认 `600`，范围 `50..2000` |
| `provider` | Query | 否 | `string \| null` | 硬件指标后端覆盖（`native` / `victoriametrics` / `shadow`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：
  - 网络设备返回：`device`（`object`，含硬件状态与 `sys_name`）、`latest_interfaces`（`object[]`，最多 200 条）、`summary`（`object`，含 `in_bps`、`out_bps`、`in_pkts`、`out_pkts`、`errors`、`drops`、`crc_errors`）、`series`（`object[]`）、`window_minutes`（`integer`）、`updated_at`（`string`）。
  - 服务器设备返回：`device`（`object`）、`is_server: true`、`series`（`object[]`）、`window_minutes`（`integer`）、`updated_at`（`string`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/device/dev-01/realtime?window_minutes=15&limit=600" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/device/dev-01/realtime", params={'window_minutes': 15, 'limit': 600})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "device": { "id": "dev-01", "hostname": "core-sw01", "ip_address": "198.51.100.11", "platform": "h3c_comware", "status": "online", "cpu_usage": 24.5, "memory_usage": 48.2, "temp": 38.0 },
  "latest_interfaces": [
    { "interface_name": "Ten-GigabitEthernet1/0/1", "status": "up", "in_bps": 125000000.0, "out_bps": 98000000.0, "counter_quality": "available" }
  ],
  "summary": { "in_bps": 125000000.0, "out_bps": 98000000.0, "in_pkts": 102400, "out_pkts": 98300, "errors": 0, "drops": 0, "crc_errors": 0 },
  "series": [],
  "window_minutes": 15,
  "updated_at": "2026-12-29T06:00:00+00:00"
}
```
- **失败响应示例（404）**：
```json
{ "detail": "Device not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Device not found` | 设备不存在或不在当前用户授权范围内 |

---

## 获取单设备历史趋势时序（`GET /api/monitoring/device/{device_id}/trend`）

### 1. 接口描述
- **功能说明**：查询指定设备（可选指定单个接口）在历史时间区间内的流量、带宽峰值、报文、错包、丢包或服务器性能趋势；支持自动/手动分辨率（`auto` / `5s` / `1m` / `5m`）及切换 `victoriametrics` / `shadow` 指标后端。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 校验设备可见性。
- **限额与约束**：`range_hours` 范围 `1..720`（默认 `24`）；`start_time` 必须早于 `end_time`；`provider` 仅支持 `native`、`shadow`、`victoriametrics`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/device/{device_id}/trend`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `range_hours` | Query | 否 | `integer` | 回溯小时数，默认 `24`，范围 `1..720` |
| `interface_name` | Query | 否 | `string \| null` | 可选接口名称过滤 |
| `resolution` | Query | 否 | `string` | 聚合粒度：`auto`（默认）/ `5s` / `1m` / `5m` |
| `start_time` | Query | 否 | `string \| null` | 自定义起始时间（ISO-8601） |
| `end_time` | Query | 否 | `string \| null` | 自定义结束时间（ISO-8601） |
| `provider` | Query | 否 | `string \| null` | 指标后端：`native` / `shadow` / `victoriametrics` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `device`、`range_hours`、`resolution`、`start_time`、`end_time`、`interface_name`、`series: object[]`；使用非 `native` 后端时额外包含 `provider`、`status`、`error`、`shadow`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/device/dev-01/trend?range_hours=24&resolution=5m" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/device/dev-01/trend", params={'range_hours': 24, 'resolution': '5m'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "device": { "id": "dev-01", "hostname": "core-sw01", "status": "online" },
  "range_hours": 24,
  "resolution": "5m",
  "start_time": "2026-12-28T06:00:00+00:00",
  "end_time": "2026-12-29T06:00:00+00:00",
  "interface_name": null,
  "series": [
    { "ts_minute": "2026-12-29T05:55:00+00:00", "total_in_bps": 118000000.0, "total_out_bps": 92000000.0, "peak_bw_in_pct": 12.4, "peak_bw_out_pct": 9.8, "total_errors": 0, "total_drops": 0, "total_crc_errors": 0 }
  ]
}
```
- **失败响应示例（400）**：
```json
{ "detail": "start_time must be earlier than end_time" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `Invalid timestamp: ...` / `start_time must be earlier than end_time` | 时间格式错误或起止倒挂 |
| `404` | `Device not found` | 设备不存在或不可见 |
| `422` | `Unsupported monitoring metric provider` | `provider` 不在支持枚举内 |

---

## 查询监控告警事件列表（`GET /api/monitoring/alerts`）

### 1. 接口描述
- **功能说明**：分页查询非抑制状态的监控告警事件列表，支持按设备 ID、告警级别和生命周期阶段（`active` / `recovered`）筛选。
- **鉴权与权限**：无显式 `require_role` 依赖（受平台认证中间件保护）。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/alerts`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Query | 否 | `string \| null` | 按设备 ID 筛选 |
| `severity` | Query | 否 | `string \| null` | 级别过滤（默认 `all`） |
| `phase` | Query | 否 | `string \| null` | 阶段过滤：`all`（默认）/ `active`（未恢复）/ `recovered`（已恢复） |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[], "total": integer, "page": integer, "page_size": integer}`，每项含 `id`、`dedupe_key`、`source`、`severity`、`title`、`message`、`device_id`、`interface_name`、`created_at`、`resolved_at`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/alerts?phase=active&severity=critical&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/monitoring/alerts",
    params={'phase': 'active', 'severity': 'critical', 'page': 1, 'page_size': 20},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    { "id": "alt-01", "dedupe_key": "if_down:dev-01:Gi1/0/1", "source": "snmp", "severity": "critical", "title": "Interface Down", "device_id": "dev-01", "interface_name": "Gi1/0/1", "created_at": "2026-12-29T05:40:00Z", "resolved_at": null }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```
- **失败响应示例（422）**：
```json
{ "detail": [{"loc": ["query", "page_size"], "msg": "Input should be less than or equal to 100"}] }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询设备健康度评估列表（`GET /api/monitoring/health-devices`）

### 1. 接口描述
- **功能说明**：对授权范围内的设备执行多维健康度评估（可用性、采集健康、未恢复告警与数据可信度），按健康风险严重程度排序并支持多条件筛选与偏移分页。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 过滤。
- **限额与约束**：`limit` 范围 `1..500`（默认 `100`），`offset >= 0`（默认 `0`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/health-devices`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `health_status` | Query | 否 | `string` | 健康状态过滤（如 `critical`、`warning`、`unknown`、`healthy`），默认 `all` |
| `availability_status` | Query | 否 | `string` | 可用性状态过滤，默认 `all` |
| `collection_status` | Query | 否 | `string` | 采集状态过滤，默认 `all` |
| `site` | Query | 否 | `string` | 站点过滤，默认 `all` |
| `role` | Query | 否 | `string` | 设备角色过滤，默认 `all` |
| `severity` | Query | 否 | `string` | 按存在未恢复告警级别过滤（`critical` / `major` / `warning`），默认 `all` |
| `problem_type` | Query | 否 | `string` | 问题类型子串过滤，默认 `all` |
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `100`，范围 `1..500` |
| `offset` | Query | 否 | `integer` | 偏移量，默认 `0`，`>= 0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[], "total": integer, "limit": integer, "offset": integer, "filters": object}`，每项包含 `id`、`hostname`、`ip_address`、`platform`、`role`、`site`、`status`、`availability_status`、`collection_status`、`collection_last_success_at`、`data_confidence`、`health_status`、`health_score`、`health_score_available`、`health_summary`、`health_reasons`、`open_alert_count`、`critical_open_alerts`、`major_open_alerts`、`warning_open_alerts`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/health-devices?health_status=critical&limit=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/health-devices", params={'health_status': 'critical', 'limit': 50})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    { "id": "dev-01", "hostname": "core-sw01", "ip_address": "198.51.100.11", "health_status": "critical", "health_score": 45, "open_alert_count": 2, "critical_open_alerts": 1 }
  ],
  "total": 1,
  "limit": 50,
  "offset": 0,
  "filters": { "health_status": "critical" }
}
```
- **失败响应示例（422）**：
```json
{ "detail": [{"loc": ["query", "limit"], "msg": "Input should be less than or equal to 500"}] }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询监控事件列表（`GET /api/monitoring/incidents`）

### 1. 接口描述
- **功能说明**：分页查询聚合后的监控事件（Incidents），支持按状态、级别、站点和设备 ID 过滤。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 范围过滤。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/incidents`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `status` | Query | 否 | `string` | 事件状态过滤，默认 `active` |
| `severity` | Query | 否 | `string` | 严重级别过滤，默认 `all` |
| `site` | Query | 否 | `string` | 站点过滤，默认 `all` |
| `device_id` | Query | 否 | `string \| null` | 关联主设备 ID 过滤 |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（包含分页 `items: object[]`、`total`、`page`、`page_size` 等事件列表结构）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/incidents?status=active&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/incidents", params={'status': 'active', 'page': 1, 'page_size': 20})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    { "id": "inc-01", "title": "Core Switch Uplink Degraded", "severity": "critical", "status": "open", "primary_device_id": "dev-01" }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取监控事件详情（`GET /api/monitoring/incidents/{incident_id}`）

### 1. 接口描述
- **功能说明**：获取单个监控事件的完整详情、关联告警集合及操作时间线。
- **鉴权与权限**：需要 `Viewer` 及以上角色；要求主设备及事件全部关联告警设备均在用户 `asset:view` 范围内，否则返回 `404`。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/incidents/{incident_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `incident_id` | Path | 是 | `string` | 监控事件 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"item": object}`（监控事件完整对象）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/incidents/inc-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/incidents/inc-01")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "item": { "id": "inc-01", "title": "Core Switch Uplink Degraded", "severity": "critical", "status": "acknowledged", "assignee": "netops1" }
}
```
- **失败响应示例（404）**：
```json
{ "detail": "Incident not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Incident not found` | 事件不存在或超出当前用户设备授权范围 |

---

## 获取监控事件影响面分析（`GET /api/monitoring/incidents/{incident_id}/impact`）

### 1. 接口描述
- **功能说明**：分析指定监控事件的拓扑影响节点、关联链路、根因候选推理及业务影响摘要；当用户受站点/设备组范围限制时，服务端自动裁剪越权节点、链路与联系人。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 校验事件与影响面节点可见性。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/incidents/{incident_id}/impact`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `incident_id` | Path | 是 | `string` | 监控事件 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（包含 `nodes`、`links`、`summary`、`inference`、`business_impact` 等影响面分析结构）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/incidents/inc-01/impact" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/incidents/inc-01/impact")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "nodes": [{ "id": "dev-01", "hostname": "core-sw01" }],
  "links": [],
  "summary": { "topology_nodes": 1, "related_links": 0, "topology_available": false }
}
```
- **失败响应示例（404）**：
```json
{ "detail": "Incident not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Incident not found` | 事件不存在或超出当前用户授权范围 |

---

## 获取监控事件推荐只读剧本（`GET /api/monitoring/incidents/{incident_id}/playbook-recommendations`）

### 1. 接口描述
- **功能说明**：根据事件主设备平台与告警特征，返回可安全手动触发的平台感知只读排障剧本（Playbook）推荐列表，并在事件时间线写入一条查看记录。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：仅推荐只读诊断类剧本。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/incidents/{incident_id}/playbook-recommendations`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `incident_id` | Path | 是 | `string` | 监控事件 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含事件主设备 `device` 及推荐剧本列表 `items: object[]`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/incidents/inc-01/playbook-recommendations" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/incidents/inc-01/playbook-recommendations")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "device": { "id": "dev-01", "platform": "h3c_comware" },
  "items": [
    { "scenario_id": "diag-interface-flap", "name": "接口震荡诊断", "device_id": "dev-01", "manual_execution_allowed": true }
  ]
}
```
- **失败响应示例（404）**：
```json
{ "detail": "Incident not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Incident not found` | 事件不存在或超出授权范围 |

---

## 执行监控事件推荐的只读剧本（`POST /api/monitoring/incidents/{incident_id}/playbooks/execute`）

### 1. 接口描述
- **功能说明**：在事件主设备上异步启动一条推荐列表中的只读排障剧本（严格禁止执行含配置变更 `execute` 阶段的剧本），并记录事件时间线与审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：仅允许执行当前事件推荐且 `manual_execution_allowed=true` 的只读剧本。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/incidents/{incident_id}/playbooks/execute`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `incident_id` | Path | 是 | `string` | 监控事件 ID |
| `scenario_id` | Body | 是 | `string` | 推荐剧本场景 ID（长度 `1..160`） |
| `variables` | Body | 否 | `object` | 剧本运行变量键值对（默认 `{}`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"execution_id": string, "status": "pending", "scenario_id": string, "platform": string, "read_only": true}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/incidents/inc-01/playbooks/execute" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"scenario_id": "diag-interface-flap", "variables": {"interface": "Gi1/0/1"}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/incidents/inc-01/playbooks/execute",
    json_body={'scenario_id': 'diag-interface-flap', 'variables': {'interface': 'Gi1/0/1'}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "execution_id": "exec-01",
  "status": "pending",
  "scenario_id": "diag-interface-flap",
  "platform": "h3c_comware",
  "read_only": true
}
```
- **失败响应示例（400）**：
```json
{ "detail": "Configuration Playbooks cannot be executed from monitoring incidents" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `Only a recommended read-only Playbook can be started from an incident` / `Incident has no primary device` / `Configuration Playbooks cannot be executed from monitoring incidents` | 剧本不在推荐只读列表、缺少主设备、平台不匹配或包含配置写入阶段 |
| `404` | `Incident not found` / `Playbook scenario not found` / `Incident device not found` | 事件、剧本场景或设备不存在 |

---

## 确认或转入调查监控事件（`POST /api/monitoring/incidents/{incident_id}/acknowledge`）

### 1. 接口描述
- **功能说明**：将指定监控事件状态更新为 `acknowledged`（已确认）或 `investigating`（调查中），并写入审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：`status` 仅接受 `acknowledged` 或 `investigating`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/incidents/{incident_id}/acknowledge`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `incident_id` | Path | 是 | `string` | 监控事件 ID |
| `status` | Body | 否 | `string` | 目标状态：`acknowledged`（默认）或 `investigating` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/incidents/inc-01/acknowledge" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"status": "acknowledged"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/incidents/inc-01/acknowledge", json_body={'status': 'acknowledged'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "inc-01", "status": "acknowledged" } }
```
- **失败响应示例（404）**：
```json
{ "detail": "Incident not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | 服务层校验错误消息 | 非法状态流转 |
| `404` | `Incident not found` | 事件不存在或超出授权范围 |

---

## 指派监控事件责任人（`POST /api/monitoring/incidents/{incident_id}/assign`）

### 1. 接口描述
- **功能说明**：为指定监控事件分配处理责任人，并写入审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：`assignee` 去空白后非空，长度 `1..120`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/incidents/{incident_id}/assign`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `incident_id` | Path | 是 | `string` | 监控事件 ID |
| `assignee` | Body | 是 | `string` | 责任人用户名（长度 `1..120`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/incidents/inc-01/assign" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"assignee": "netops1"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/incidents/inc-01/assign", json_body={'assignee': 'netops1'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "inc-01", "assignee": "netops1" } }
```
- **失败响应示例（400）**：
```json
{ "detail": "assignee is required" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `assignee is required` | `assignee` 为空白字符串 |
| `404` | `Incident not found` | 事件不存在或超出授权范围 |

---

## 解决监控事件（`POST /api/monitoring/incidents/{incident_id}/resolve`）

### 1. 接口描述
- **功能说明**：将指定监控事件标记为 `resolved`（已解决），并记录审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：请求体可选，无需额外参数。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/incidents/{incident_id}/resolve`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `incident_id` | Path | 是 | `string` | 监控事件 ID |
| `status` | Body | 否 | `string \| null` | 兼容可选字段（服务端固定写入 `resolved`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/incidents/inc-01/resolve" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/incidents/inc-01/resolve")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "inc-01", "status": "resolved" } }
```
- **失败响应示例（404）**：
```json
{ "detail": "Incident not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Incident not found` | 事件不存在或超出授权范围 |

---

## 获取外网拨测整体状态（`GET /api/monitoring/outbound-status`）

### 1. 接口描述
- **功能说明**：查询当前租户的外网拨测综合健康状态、当前出口公网 IP 及指定回溯小时内的拨测摘要。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`history_hours` 范围 `1..168`（默认 `24`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/outbound-status`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `history_hours` | Query | 否 | `integer` | 历史回溯小时数，默认 `24`，范围 `1..168` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含拨测整体健康状态、各目标最新延迟/丢包、出口 IP 信息及时间线摘要）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/outbound-status?history_hours=24" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/outbound-status", params={'history_hours': 24})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "overall_status": "healthy",
  "egress_ip": "198.51.100.1",
  "targets": []
}
```
- **失败响应示例（422）**：
```json
{ "detail": [{"loc": ["query", "history_hours"], "msg": "Input should be less than or equal to 168"}] }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询外网拨测目标列表（`GET /api/monitoring/outbound-targets`）

### 1. 接口描述
- **功能说明**：列出当前租户已配置的全部外网拨测目标。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：只读列表。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/outbound-targets`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[], "total": integer}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/outbound-targets" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/outbound-targets")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    { "id": "tgt-01", "target_name": "Public DNS", "host": "198.51.100.53", "port": 443, "probe_type": "TCP_CONNECT", "enabled": true }
  ],
  "total": 1
}
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询私网拨测目标放行策略列表（`GET /api/monitoring/probe-destination-policies`）

### 1. 接口描述
- **功能说明**：列出管理员批准的允许拨测的私网/保留地址网段放行策略（SSRF 防护白名单）。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：只读列表。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/probe-destination-policies`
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
curl -sS "https://<nexora-host>/api/monitoring/probe-destination-policies" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/probe-destination-policies")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    { "id": "pol-01", "network": "198.51.100.0/24", "purpose": "wan_path", "enabled": true }
  ]
}
```
- **失败响应示例（403）**：
```json
{ "detail": "Insufficient permissions" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建私网拨测目标放行策略（`POST /api/monitoring/probe-destination-policies`）

### 1. 接口描述
- **功能说明**：批准一条拨测目标网段放行策略，并记录 `PROBE_POLICY_CREATE` 审计事件。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：`network` 必须为合法 CIDR/IP（长度 `3..64`）；`purpose` 仅支持 `platform_egress`、`customer_reachability`、`wan_path`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/probe-destination-policies`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `network` | Body | 是 | `string` | 允许拨测的网段或地址（长度 `3..64`） |
| `purpose` | Body | 是 | `string` | 用途：`platform_egress` / `customer_reachability` / `wan_path` |
| `description` | Body | 否 | `string` | 备注说明（最大 200 字符，默认 `""`） |
| `expires_at` | Body | 否 | `string \| null` | 可选策略过期时间（ISO-8601，最大 40 字符） |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（新创建的放行策略对象）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/probe-destination-policies" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"network": "198.51.100.0/24", "purpose": "wan_path", "description": "RFC 5737 test range"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/probe-destination-policies",
    json_body={'network': '198.51.100.0/24', 'purpose': 'wan_path', 'description': 'RFC 5737 test range'},
)
print(resp.data)
```
- **成功响应示例（201）**：
```json
{ "id": "pol-01", "network": "198.51.100.0/24", "purpose": "wan_path", "description": "RFC 5737 test range", "expires_at": null }
```
- **失败响应示例（422）**：
```json
{ "detail": { "code": "INVALID_POLICY", "message": "Invalid network CIDR" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `422` | `INVALID_POLICY` | 网段、用途或过期时间不合法 |

---

## 停用私网拨测目标放行策略（`DELETE /api/monitoring/probe-destination-policies/{policy_id}`）

### 1. 接口描述
- **功能说明**：停用指定的拨测目标放行策略，并记录 `PROBE_POLICY_DISABLE` 审计事件。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：策略不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/monitoring/probe-destination-policies/{policy_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `policy_id` | Path | 是 | `string` | 放行策略 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "id": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/monitoring/probe-destination-policies/pol-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/monitoring/probe-destination-policies/pol-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "id": "pol-01" }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "POLICY_NOT_FOUND", "message": "Policy not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `POLICY_NOT_FOUND` | 放行策略不存在 |

---

## 查询外网拨测目标历史记录（`GET /api/monitoring/outbound-targets/{target_id}/history`）

### 1. 接口描述
- **功能说明**：查询单个外网拨测目标在指定小时窗口或自定义起止时间内的历史延迟、成功率与状态样本。
- **鉴权与权限**：需要 `Viewer` 及以上角色（按租户隔离）。
- **限额与约束**：`history_hours` 范围 `1..168`（默认 `24`）；传入 `start_time` 与 `end_time` 时跨度不得超过 7 天且结束时间不得早于开始时间。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/outbound-targets/{target_id}/history`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `target_id` | Path | 是 | `string` | 拨测目标 ID |
| `history_hours` | Query | 否 | `integer` | 回溯小时数，默认 `24`，范围 `1..168` |
| `start_time` | Query | 否 | `string \| null` | 自定义起始时间（ISO-8601） |
| `end_time` | Query | 否 | `string \| null` | 自定义结束时间（ISO-8601，与 `start_time` 跨度 `<= 7` 天） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含目标元数据、统计摘要与时间序列样本点）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/outbound-targets/tgt-01/history?history_hours=24" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/outbound-targets/tgt-01/history", params={'history_hours': 24})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "target": { "id": "tgt-01", "target_name": "Public DNS", "host": "198.51.100.53" },
  "points": [{ "ts": "2026-12-29T05:55:00Z", "latency_ms": 12.4, "success": true }]
}
```
- **失败响应示例（400）**：
```json
{ "detail": { "code": "TIME_SPAN_EXCEEDED", "message": "Query span cannot exceed 7 days" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_TIME_RANGE` / `TIME_SPAN_EXCEEDED` / `INVALID_TIME_FORMAT` | 时间倒挂、跨度超过 7 天或非 ISO-8601 格式 |
| `404` | `TARGET_NOT_FOUND` | 拨测目标不存在 |

---

## 新增或更新外网拨测目标（`POST /api/monitoring/outbound-targets`）

### 1. 接口描述
- **功能说明**：创建新的外网拨测目标；若请求体包含已有 `id` 则执行 Upsert 更新，并写入 `OUTBOUND_TARGET_UPSERT` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：目标名称在租户内唯一；私网目标受放行策略限制。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/outbound-targets`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `id` | Body | 否 | `string \| null` | 可选目标 ID（传入时更新对应目标） |
| `target_name` | Body | 是 | `string` | 目标名称（长度 `1..100`，租户内唯一） |
| `host` | Body | 是 | `string` | 目标主机名或 IP（长度 `1..253`） |
| `port` | Body | 否 | `integer` | 端口，默认 `443`，范围 `0..65535` |
| `probe_type` | Body | 否 | `string` | 拨测协议类型，默认 `TCP_CONNECT`（最大 32 字符） |
| `group_name` | Body | 否 | `string` | 分组名称，默认 `business`（最大 32 字符） |
| `purpose` | Body | 否 | `string \| null` | 拨测用途：`platform_egress` / `customer_reachability` / `wan_path` |
| `customer_id` / `service_id` / `link_id` | Body | 否 | `string \| null` | 可选关联客户、服务或链路 ID（各最大 64 字符） |
| `url` | Body | 否 | `string` | HTTP(S) 拨测完整 URL（最大 2048 字符，默认 `""`） |
| `expected_status_code` | Body | 否 | `integer` | 期望 HTTP 状态码，默认 `200`，范围 `100..599` |
| `expected_keyword` | Body | 否 | `string` | 期望响应体关键词（最大 128 字符，默认 `""`） |
| `timeout_ms` | Body | 否 | `integer` | 超时毫秒数，默认 `2000`，范围 `100..10000` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/outbound-targets" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"target_name": "Edge Health", "host": "198.51.100.53", "port": 443, "probe_type": "TCP_CONNECT", "timeout_ms": 2000}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/outbound-targets",
    json_body={'target_name': 'Edge Health',
     'host': '198.51.100.53',
     'port': 443,
     'probe_type': 'TCP_CONNECT',
     'timeout_ms': 2000},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "tgt-01", "target_name": "Edge Health", "host": "198.51.100.53", "port": 443, "enabled": true } }
```
- **失败响应示例（409）**：
```json
{ "detail": { "code": "TARGET_NAME_EXISTS", "message": "Target name must be unique" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_TARGET` | 目标地址、协议或策略校验不通过 |
| `409` | `TARGET_NAME_EXISTS` | 目标名称重复 |

---

## 更新指定外网拨测目标（`PATCH /api/monitoring/outbound-targets/{target_id}`）

### 1. 接口描述
- **功能说明**：按路径 `target_id` 更新外网拨测目标配置，并记录 `OUTBOUND_TARGET_UPDATE` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：请求体复用 `OutboundTargetPayload` 结构。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/monitoring/outbound-targets/{target_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `target_id` | Path | 是 | `string` | 拨测目标 ID |
| `target_name` | Body | 是 | `string` | 目标名称（长度 `1..100`） |
| `host` | Body | 是 | `string` | 目标主机或 IP（长度 `1..253`） |
| `port` / `probe_type` / `group_name` / `purpose` / `url` / `expected_status_code` / `expected_keyword` / `timeout_ms` / `enabled` | Body | 否 | `object` | 其余字段与 `POST /api/monitoring/outbound-targets` 相同 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "item": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/monitoring/outbound-targets/tgt-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"target_name": "Edge Health", "host": "198.51.100.53", "port": 443, "enabled": false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/monitoring/outbound-targets/tgt-01",
    json_body={'target_name': 'Edge Health', 'host': '198.51.100.53', 'port': 443, 'enabled': False},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "item": { "id": "tgt-01", "target_name": "Edge Health", "enabled": false } }
```
- **失败响应示例（400）**：
```json
{ "detail": { "code": "INVALID_TARGET", "message": "Destination is blocked by probe policy" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_TARGET` | 目标配置非法或被拨测策略拒绝 |
| `409` | `TARGET_NAME_EXISTS` | 目标名称与已有记录冲突 |

---

## 删除外网拨测目标（`DELETE /api/monitoring/outbound-targets/{target_id}`）

### 1. 接口描述
- **功能说明**：删除当前租户下的指定外网拨测目标，并记录 `OUTBOUND_TARGET_DELETE` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：目标不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/monitoring/outbound-targets/{target_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `target_id` | Path | 是 | `string` | 拨测目标 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "id": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/monitoring/outbound-targets/tgt-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/monitoring/outbound-targets/tgt-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "id": "tgt-01" }
```
- **失败响应示例（404）**：
```json
{ "detail": { "code": "TARGET_NOT_FOUND", "message": "Target not found" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `TARGET_NOT_FOUND` | 拨测目标不存在 |

---

## 查询外网出口公网 IP 变更事件（`GET /api/monitoring/outbound-egress-events`）

### 1. 接口描述
- **功能说明**：按观测时间倒序查询平台外网出口公网 IP 变化事件记录。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`limit` 范围 `1..200`（默认 `50`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/outbound-egress-events`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `50`，范围 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[], "total": integer}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/outbound-egress-events?limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/outbound-egress-events", params={'limit': 20})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    { "id": "eg-01", "previous_ip": "198.51.100.1", "current_ip": "198.51.100.2", "observed_at": "2026-12-29T05:00:00Z" }
  ],
  "total": 1
}
```
- **失败响应示例（422）**：
```json
{ "detail": [{"loc": ["query", "limit"], "msg": "Input should be less than or equal to 200"}] }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 手动触发一次外网拨测（`POST /api/monitoring/outbound-trigger`）

### 1. 接口描述
- **功能说明**：立即执行一次全量外网拨测及出口 IP 检测，并记录 `OUTBOUND_PROBE_TRIGGER` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：同调用者冷却时间 5 秒（超频返回 `429`）；全局并发互斥，已有拨测在途时返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/outbound-trigger`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（包含 `run_id` 与本次拨测汇总结果）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/outbound-trigger" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/outbound-trigger")
print(resp.data)
```
- **成功响应示例**：
```json
{ "run_id": "probe-20261229-01", "probed_targets": 4, "egress_ip": "198.51.100.1" }
```
- **失败响应示例（429）**：
```json
{ "detail": { "code": "PROBE_RATE_LIMITED", "message": "Please wait before triggering another probe" } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `PROBE_INVALID` | 拨测参数或目标校验异常 |
| `409` | `PROBE_ALREADY_RUNNING` | 已有外网拨测正在执行 |
| `429` | `PROBE_RATE_LIMITED` | 距离上次手动触发不足 5 秒 |
| `500` | `PROBE_FAILED` | 拨测执行失败 |
