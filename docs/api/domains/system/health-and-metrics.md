# 健康检查与 Prometheus 指标接口

覆盖 `health_router`（`backend/api/health.py`，前缀 `/api`，6 个路由）与 `grafana_metrics_router`（`backend/api/grafana_metrics.py`，无前缀，3 个路由），共 **9** 个接口。

---

## 综合健康检查（`GET /api/health`）

### 1. 接口描述
- **功能说明**：检查数据库、磁盘可用空间、APScheduler 调度器与 Worker 编排器状态，返回系统总体健康状况、公开设备计数、主机资源摘要与运行时指标快照。
- **鉴权与权限**：免认证公开端点（`PUBLIC_ROUTES`）。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/health`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头（`X-Request-ID`）。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `status` | 是 | `string` | 综合状态：`healthy` 或 `degraded`（任一核心组件异常或可用磁盘 `< 1.0 GB` 时降级） |
| `environment` | 是 | `string` | 当前运行环境标识 |
| `project` | 是 | `string` | 项目名称 |
| `database` | 是 | `string` | 数据库健康状态文本 |
| `scheduler` | 是 | `string` | 调度器状态：`running` 或 `stopped` |
| `worker` | 是 | `string` | Worker 状态：`active`、`uninitialized` 或 `error` |
| `disk_free_gb` | 是 | `number` | 磁盘剩余空间（GB） |
| `disk_warning` | 是 | `boolean` | 磁盘剩余空间是否低于 `1.0 GB` |
| `device_total` | 是 | `integer` | 纳管设备总数 |
| `device_online` | 是 | `integer` | 在线设备数（`status='online'`） |
| `resources` | 是 | `object` | 主机资源摘要（`status`、`cpu_percent`、`memory_percent`、`disk_percent`、`updated_at`） |
| `metrics` | 是 | `object` | 运行时指标对象（含连接池、队列长度、任务状态统计、对账发现数、`network_access`、`ssh_pool`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/health"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.get("/api/health")
print(resp)
```
- **成功响应示例**：
```json
{
  "status": "healthy",
  "environment": "production",
  "project": "Nexora",
  "database": "connected",
  "scheduler": "running",
  "worker": "active",
  "disk_free_gb": 48.2,
  "disk_warning": false,
  "device_total": 120,
  "device_online": 118,
  "resources": {
    "status": "healthy",
    "cpu_percent": 18.4,
    "memory_percent": 42.1,
    "disk_percent": 31.5,
    "updated_at": "2026-12-29T06:00:00+00:00"
  },
  "metrics": {
    "db_connections_active": 2,
    "db_connections_max": 20,
    "worker_queue_length": 0
  }
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 综合健康检查探测（`HEAD /api/health`）

### 1. 接口描述
- **功能说明**：与 `GET /api/health` 共享同一处理函数，仅返回 HTTP 响应状态码与响应头，不传输响应体，适用于轻量健康探针。
- **鉴权与权限**：免认证公开端点（`PUBLIC_ROUTES`）。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`HEAD /api/health`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头（`X-Request-ID`）。
- **响应体**：无响应体。

### 5. 调用示例
- **请求示例**：
```bash
curl -I -sS "https://<nexora-host>/api/health"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.head("/api/health")
print(resp.status_code)
```
- **成功响应示例**：
```http
HTTP/1.1 200 OK
x-request-id: req_01j8health01
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 进程存活探针（`GET /api/health/live`）

### 1. 接口描述
- **功能说明**：无数据库依赖的轻量级进程存活检查，供 Docker 健康检查与反向代理探活使用。
- **鉴权与权限**：免认证公开端点（`PUBLIC_ROUTES`）。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/health/live`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `status` | 是 | `string` | 固定为 `alive` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/health/live"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.get("/api/health/live")
print(resp)
```
- **成功响应示例**：
```json
{
  "status": "alive"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 获取运行时指标快照（`GET /api/health/metrics`）

### 1. 接口描述
- **功能说明**：返回应用内存指标注册表内容，并补充数据库连接池、溢出连接、任务队列长度、作业状态分布、未决对账项、`network_access` 与 `ssh_pool` 快照。
- **鉴权与权限**：需有效登录会话，最低角色 `Viewer`（由全局 `enforce_api_access` 默认映射）。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/health/metrics`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `db_connections_active` | 是 | `integer` | 当前活跃数据库连接数 |
| `db_connections_max` | 是 | `integer` | 连接池最大连接数 |
| `db_overflow_connections_active` | 是 | `integer` | 当前活跃溢出连接数 |
| `db_overflow_connections_max` | 是 | `integer` | 最大允许溢出连接数 |
| `worker_queue_length` | 是 | `integer` | 状态为 `queued` 的 `job_targets` 数量 |
| `jobs_by_status` | 是 | `object` | 按 `status` 分组的作业计数映射 |
| `reconciliation_findings_open` | 是 | `integer` | 状态为 `open` 的对账发现数量 |
| `network_access` | 是 | `object` | 网络访问限流器快照 |
| `ssh_pool` | 是 | `object` | SSH 连接池快照 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/health/metrics" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/health/metrics")
print(resp)
```
- **成功响应示例**：
```json
{
  "db_connections_active": 2,
  "db_connections_max": 20,
  "db_overflow_connections_active": 0,
  "db_overflow_connections_max": 10,
  "worker_queue_length": 0,
  "jobs_by_status": { "success": 42, "failed": 1 },
  "reconciliation_findings_open": 0,
  "network_access": {},
  "ssh_pool": {}
}
```
- **失败响应示例（401）**：
```json
{
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 获取最新主机资源快照（`GET /api/health/resources`）

### 1. 接口描述
- **功能说明**：返回最近一次采集的宿主机 CPU、内存、磁盘、负载及数据库状态快照。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/health/resources`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object`，最新一条主机资源采样记录（包含 `ts`、`status`、`cpu_percent`、`memory_percent`、`disk_percent`、`load_1m`、`process_memory_mb`、`process_cpu_percent`、`memory_used_gb`、`memory_total_gb`、`disk_used_gb`、`disk_total_gb`、`disk_free_gb`、`uptime_hours`、`database_ok`、`database_status` 等字段）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/health/resources" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/health/resources")
print(resp)
```
- **成功响应示例**：
```json
{
  "ts": "2026-12-29T06:00:00+00:00",
  "status": "healthy",
  "cpu_percent": 18.4,
  "memory_percent": 42.1,
  "disk_percent": 31.5,
  "disk_free_gb": 48.2,
  "database_ok": 1,
  "database_status": "connected"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 查询主机资源历史趋势（`GET /api/health/resources/history`）

### 1. 接口描述
- **功能说明**：按时间窗口查询 `host_resource_samples` 采样记录并自动降采样（1h 目标 60 点，24h 目标 180 点，更长目标 240 点），附带当前快照、近期主机告警及告警阈值规则。
- **鉴权与权限**：需有效登录会话，最低角色 `Viewer`（由全局 `enforce_api_access` 默认映射）。
- **限额与约束**：`range_hours` 范围 `1..168`（最多 7 天），默认 `24`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/health/resources/history`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `range_hours` | Query | 否 | `integer` | 回溯小时数，默认 `24`，范围 `1..168` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `current` | 是 | `object` | 最新主机资源快照 |
| `series` | 是 | `object[]` | 降采样后的时序数据点数组 |
| `alerts` | 是 | `object[]` | 时间窗口内的主机资源告警记录 |
| `range_hours` | 是 | `integer` | 实际查询的小时跨度 |
| `resolution_hint` | 是 | `string` | 建议采样粒度：`1m`（`<=1h`）、`5m`（`<=24h`）或 `30m`（`>24h`） |
| `sample_count` | 是 | `integer` | 返回的 `series` 点数 |
| `thresholds` | 是 | `object` | 当前主机告警阈值规则 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/health/resources/history?range_hours=24" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/health/resources/history", params={'range_hours': 24})
print(resp)
```
- **成功响应示例**：
```json
{
  "current": { "status": "healthy", "cpu_percent": 18.4, "memory_percent": 42.1 },
  "series": [
    {
      "ts": "2026-12-29T05:55:00+00:00",
      "status": "healthy",
      "database_ok": 1,
      "database_status": "connected",
      "cpu_percent": 17.8,
      "memory_percent": 41.9,
      "disk_percent": 31.5
    }
  ],
  "alerts": [],
  "range_hours": 24,
  "resolution_hint": "5m",
  "sample_count": 1,
  "thresholds": {}
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 导出 Prometheus 监控指标（`GET /metrics`）

### 1. 接口描述
- **功能说明**：导出 Nexora 核心运行、数据库可用性、出站探测、WAN 链路与端点、告警、投递、接口容量及 SNMP 可观测性指标（Prometheus 文本暴露格式，带抓取缓存，`include_in_schema=False`）。
- **鉴权与权限**：非 `/api/` 前缀的内部端点；由部署网络隔离控制，并经过 `enforce_license_for_request` 检查。
- **限额与约束**：输出 `Content-Type: text/plain; version=0.0.4; charset=utf-8`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /metrics`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: text/plain; version=0.0.4; charset=utf-8`。
- **响应体**：Prometheus 0.0.4 纯文本指标（`string`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "http://<nexora-host>:5310/metrics"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.get("/metrics")
print(resp)
```
- **成功响应示例**：
```text
# HELP nexora_monitoring_database_available Whether the application can execute a simple database query.
# TYPE nexora_monitoring_database_available gauge
nexora_monitoring_database_available 1
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 导出采集进程本地指标（`GET /internal/collector-metrics`）

### 1. 接口描述
- **功能说明**：无数据库、无缓存地实时导出当前进程角色（`scheduler` 或 `web`）及进程本地网络限流器/SNMP 可观测性指标（`include_in_schema=False`）。
- **鉴权与权限**：非 `/api/` 前缀的内部端点；由部署网络隔离控制，并经过 `enforce_license_for_request` 检查。
- **限额与约束**：输出 `Content-Type: text/plain; version=0.0.4; charset=utf-8`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /internal/collector-metrics`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: text/plain; version=0.0.4; charset=utf-8`。
- **响应体**：Prometheus 0.0.4 纯文本指标（`string`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "http://<nexora-host>:5310/internal/collector-metrics"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.get("/internal/collector-metrics")
print(resp)
```
- **成功响应示例**：
```text
# HELP nexora_collector_process_info Role of the process exporting local collector metrics.
# TYPE nexora_collector_process_info gauge
nexora_collector_process_info{role="scheduler"} 1
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 导出硬件传感器 Prometheus 指标（`GET /hardware-metrics`）

### 1. 接口描述
- **功能说明**：导出设备硬件传感器与发现能力状态相关 Prometheus 指标（带抓取缓存，`include_in_schema=False`）。
- **鉴权与权限**：非 `/api/` 前缀的内部端点；由部署网络隔离控制，并经过 `enforce_license_for_request` 检查。
- **限额与约束**：数据库不可用时返回 `503 Service Unavailable` 与纯文本提示 `hardware metrics temporarily unavailable`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /hardware-metrics`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: text/plain; version=0.0.4; charset=utf-8`。
- **响应体**：Prometheus 0.0.4 纯文本指标（`string`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "http://<nexora-host>:5310/hardware-metrics"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.get("/hardware-metrics")
print(resp)
```
- **成功响应示例**：
```text
# HELP nexora_hw_capability_status Last discovery status for one hardware source and component category.
# TYPE nexora_hw_capability_status gauge
nexora_hw_capability_status{tenant_id="tenant-default",asset_id="ast_01",status="success"} 1
```
- **失败响应示例（503）**：
```text
hardware metrics temporarily unavailable
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 响应 | 说明 |
|---|---|---|
| `503` | `hardware metrics temporarily unavailable` | 数据库暂时不可用导致无法生成硬件指标 |
