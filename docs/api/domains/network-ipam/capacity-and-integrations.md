# 容量规划、Windows WinRM 管理与原生 LibreNMS 集成接口

本文件覆盖容量规划（`backend/api/capacity.py`，3 个接口）、Windows WinRM HTTPS 主机管理（`backend/api/windows_management.py`，4 个接口）以及原生 LibreNMS 实例与设备绑定管理（`backend/api/librenms_native.py`，8 个接口），共 15 个接口。公共认证与会话约定参见 [authentication.md](../../authentication.md)，公共 HTTP 错误响应格式参见 [error-codes.md](../../error-codes.md)。

---

## 查询全网容量概览（`GET /api/capacity/overview`）

### 1. 接口描述
- **功能说明**：聚合当前在线设备的 CPU/内存平均利用率、高负载设备 Top 10（`>= 80%`）以及最近 1 小时平均利用率超过 `50%` 的热点接口 Top 20。
- **鉴权与权限**：需持有有效平台会话（无路由级角色限制，受全局会话中间件保护）。
- **限额与约束**：热点接口窗口固定为最近 1 小时且上限 20 条；高 CPU/高内存设备列表各截断为 10 条。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/capacity/overview`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `total_devices` | `integer` | 当前在线设备总数 |
| `avg_cpu` | `number` | 在线设备平均 CPU 利用率（保留 1 位小数） |
| `avg_memory` | `number` | 在线设备平均内存利用率（保留 1 位小数） |
| `high_cpu_count` | `integer` | CPU 利用率 `>= 80%` 的设备数 |
| `high_memory_count` | `integer` | 内存利用率 `>= 80%` 的设备数 |
| `high_cpu_devices` | `object[]` | 高 CPU 设备列表（最多 10 台，含 `interface_data`） |
| `high_memory_devices` | `object[]` | 高内存设备列表（最多 10 台，含 `interface_data`） |
| `hot_interfaces` | `object[]` | 最近 1 小时平均入/出利用率 `> 50%` 的热点接口（最多 20 条） |
| `all_devices` | `object[]` | 所有在线设备基础信息与接口快照 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/capacity/overview" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/capacity/overview")
print(result)
```
- **成功响应示例**：
```json
{
  "total_devices": 42,
  "avg_cpu": 31.4,
  "avg_memory": 48.2,
  "high_cpu_count": 1,
  "high_memory_count": 2,
  "high_cpu_devices": [
    {
      "id": "dev-core-01",
      "hostname": "sh-core-sw01",
      "ip_address": "198.51.100.11",
      "platform": "h3c_comware",
      "status": "online",
      "cpu_usage": 84.5,
      "memory_usage": 62.0,
      "uptime": "120d 4h",
      "model": "S6850-56HF",
      "interface_data": []
    }
  ],
  "high_memory_devices": [],
  "hot_interfaces": [
    {
      "device_id": "dev-core-01",
      "hostname": "sh-core-sw01",
      "interface_name": "HundredGigE1/0/49",
      "avg_in_util": 61.2,
      "avg_out_util": 58.4,
      "peak_in_util": 74.1,
      "peak_out_util": 69.5,
      "bandwidth_mbps": 100000
    }
  ],
  "all_devices": []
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

## 查询单设备容量趋势与预测（`GET /api/capacity/device/{device_id}/trend`）

### 1. 接口描述
- **功能说明**：计算指定设备整机接口容量（`Chassis-Level Capacity`）及最繁忙 Top N 接口的日级 P95 利用率趋势、30 天容量预测、超额收敛天数（`days_to_80`/`days_to_95`）与容量评分。
- **鉴权与权限**：需持有有效平台会话。
- **限额与约束**：`days` 范围 `1..365`（默认 `30`），`top_n` 范围 `1..20`（默认 `5`）；预测窗口固定为未来 30 天。当设备不存在时返回 `200 OK` 与 `{"error": "Device not found"}`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/capacity/device/{device_id}/trend`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `days` | Query | 否 | `integer` | 历史回看天数，默认 `30`，范围 `1..365` |
| `top_n` | Query | 否 | `integer` | 返回最繁忙接口数量，默认 `5`，范围 `1..20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `device_id` | `string` | 设备 ID |
| `hostname` | `string` | 设备主机名 |
| `cpu_usage` | `number` | 当前 CPU 利用率 |
| `memory_usage` | `number` | 当前内存利用率 |
| `chassis_spec` | `object` | 整机规格（`ports_count`、`ports_bandwidth_gbps`、`switching_capacity_gbps`、`oversubscription_ratio`、`max_forwarding_capacity_gbps`、`is_blocking`、`bottleneck_type`） |
| `interfaces` | `object[]` | 整机及 Top N 接口预测条目（含 `interface_name`、`current_p95_util`、`trends`、`forecast_30d`、`slope`、`r2`、`trend_confidence`、`days_to_80`、`days_to_95`、`risk_level`、`capacity_score`、`packet_loss_rate`、`error_count`、`discard_count`） |
| `error` | `string \| null` | 仅当设备不存在时返回 `"Device not found"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/capacity/device/dev-core-01/trend?days=30&top_n=5" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/capacity/device/dev-core-01/trend", params={'days': 30, 'top_n': 5})
print(result)
```
- **成功响应示例**：
```json
{
  "device_id": "dev-core-01",
  "hostname": "sh-core-sw01",
  "cpu_usage": 42.0,
  "memory_usage": 51.5,
  "chassis_spec": {
    "ports_count": 48,
    "ports_bandwidth_gbps": 480.0,
    "switching_capacity_gbps": 960.0,
    "oversubscription_ratio": 1.0,
    "max_forwarding_capacity_gbps": 480.0,
    "is_blocking": false,
    "bottleneck_type": "Ports Speed"
  },
  "interfaces": [
    {
      "interface_name": "Chassis-Level Capacity (整机接口容量)",
      "current_p95_util": 34.25,
      "trends": [
        {
          "date": "2026-12-28",
          "avg_in_util": 34.25,
          "avg_out_util": 33.8,
          "peak_in_util": 34.25,
          "peak_out_util": 33.8
        }
      ],
      "forecast_30d": [
        {
          "date": "2026-12-30",
          "predicted_util": 34.9
        }
      ],
      "slope": 0.12,
      "r2": 0.87,
      "trend_confidence": "high",
      "days_to_80": 380,
      "days_to_95": 505,
      "risk_level": "healthy",
      "capacity_score": 92,
      "packet_loss_rate": 0.0012,
      "error_count": 0,
      "discard_count": 3
    }
  ]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["query", "days"],
      "msg": "Input should be less than or equal to 365",
      "type": "less_than_equal"
    }
  ]
}
```

### 6. 业务错误码
无特有 HTTP 业务错误码（设备不存在时在响应体中返回 `{"error": "Device not found"}`）；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询全网容量风险预测汇总（`GET /api/capacity/forecast`）

### 1. 接口描述
- **功能说明**：基于近 24 小时接口 P95 利用率、近 7 天错包/丢包统计及当前 CPU/内存利用率，对所有在线设备进行容量评分，返回 `capacity_score < 90` 的预警设备列表。
- **鉴权与权限**：需持有有效平台会话。
- **限额与约束**：结果按风险等级（`critical` → `high` → `warning`）和 `capacity_score` 升序排列。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/capacity/forecast`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `total_warnings` | `integer` | 触发容量预警的设备总数 |
| `critical_count` | `integer` | `risk_level="critical"` 的设备数 |
| `warning_count` | `integer` | `risk_level` 为 `"warning"` 或 `"high"` 的设备数 |
| `items` | `object[]` | 预警设备明细（含 `device_id`、`hostname`、`ip_address`、`platform`、`cpu`、`memory`、`peak_link_util`、`avg_link_util`、`risk_level`、`capacity_score`、`reasons`、`worst_interface`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/capacity/forecast" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/capacity/forecast")
print(result)
```
- **成功响应示例**：
```json
{
  "total_warnings": 1,
  "critical_count": 0,
  "warning_count": 1,
  "items": [
    {
      "device_id": "dev-edge-02",
      "hostname": "sh-edge-rtr02",
      "ip_address": "198.51.100.22",
      "platform": "cisco_iosxe",
      "cpu": 82.0,
      "memory": 64.0,
      "peak_link_util": 78.4,
      "avg_link_util": 52.1,
      "risk_level": "warning",
      "capacity_score": 76,
      "reasons": [
        "CPU usage is 82.0%",
        "Interface GigabitEthernet0/0/1 P95 is 78.4%"
      ],
      "worst_interface": "GigabitEthernet0/0/1"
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

## 测试 Windows 资产 WinRM 连通性（`POST /api/windows/assets/{asset_id}/test`）

### 1. 接口描述
- **功能说明**：通过 WinRM HTTPS 探测目标 Windows 资产的网络连通性、TLS 配置及凭据可用性。
- **鉴权与权限**：需具备 `pam:view` 权限（`require_permission("pam", "view")`），并受租户隔离与资产资源范围校验约束。
- **限额与约束**：仅适用于已启用 WinRM HTTPS 且配置了有效 Windows 凭据的 Windows 物理资产。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/windows/assets/{asset_id}/test`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | Windows 资产 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：返回 WinRM 连通性测试结果对象（`object`，包含连接状态、目标地址、端口与探测结果明细）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/windows/assets/ast-win-01/test" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/windows/assets/ast-win-01/test")
print(result)
```
- **成功响应示例**：
```json
{
  "asset_id": "ast-win-01",
  "hostname": "win-app-01",
  "reachable": true,
  "protocol": "winrm_https",
  "port": 5986
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "WINRM_DISABLED",
    "message": "WinRM HTTPS is disabled for this asset"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `TENANT_SCOPE_DENIED` | 资产不属于当前用户所在租户 |
| `403` | `RESOURCE_SCOPE_DENIED` | 当前用户无权访问该资产 |
| `404` | `ASSET_NOT_FOUND` | 目标资产不存在 |
| `409` | `NOT_WINDOWS_ASSET` | 目标资产不是 Windows 主机 |
| `409` | `WINRM_DISABLED` | 目标资产未启用 WinRM HTTPS |
| `422` | `MISSING_MANAGEMENT_IP` / `INVALID_WINRM_PORT` / `INVALID_WINRM_AUTH` / `INVALID_WINRM_TLS` / `MISSING_WINDOWS_CREDENTIALS` | 管理 IP、端口、认证/TLS 配置或凭据缺失/非法 |
| `502` | `CREDENTIAL_RESOLUTION_FAILED` / `WINRM_OPERATION_FAILED` | 凭据解析失败或 WinRM 远端执行失败 |

---

## 获取 Windows 资产主机摘要（`GET /api/windows/assets/{asset_id}/summary`）

### 1. 接口描述
- **功能说明**：通过 WinRM HTTPS 实时采集目标 Windows 资产的系统摘要信息（操作系统、主机名、资源状态等）。
- **鉴权与权限**：需具备 `pam:view` 权限，并执行租户与资产范围校验。
- **限额与约束**：实时调用远端 WinRM，受目标主机网络延迟影响。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/windows/assets/{asset_id}/summary`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | Windows 资产 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `asset_id` | `string` | 资产 ID |
| `hostname` | `string` | 资产主机名 |
| `summary` | `object` | WinRM 实时返回的系统摘要信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/windows/assets/ast-win-01/summary" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/windows/assets/ast-win-01/summary")
print(result)
```
- **成功响应示例**：
```json
{
  "asset_id": "ast-win-01",
  "hostname": "win-app-01",
  "summary": {
    "os_name": "Microsoft Windows Server 2022 Standard",
    "uptime_seconds": 864200,
    "cpu_load_percent": 18.5,
    "memory_used_percent": 54.2
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "ASSET_NOT_FOUND",
    "message": "Asset not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `TENANT_SCOPE_DENIED` / `RESOURCE_SCOPE_DENIED` | 租户或资产范围越权 |
| `404` | `ASSET_NOT_FOUND` | 资产不存在 |
| `409` | `NOT_WINDOWS_ASSET` / `WINRM_DISABLED` | 非 Windows 资产或未启用 WinRM HTTPS |
| `422` | `MISSING_MANAGEMENT_IP` / `INVALID_WINRM_PORT` / `INVALID_WINRM_AUTH` / `INVALID_WINRM_TLS` / `MISSING_WINDOWS_CREDENTIALS` | WinRM 连接配置或凭据缺失/非法 |
| `502` | `CREDENTIAL_RESOLUTION_FAILED` / `WINRM_OPERATION_FAILED` | 凭据解析或 WinRM 执行失败 |

---

## 查询 Windows 资产服务列表（`GET /api/windows/assets/{asset_id}/services`）

### 1. 接口描述
- **功能说明**：通过 WinRM HTTPS 分页查询目标 Windows 主机上的系统服务列表，支持关键字检索与状态筛选。
- **鉴权与权限**：需具备 `pam:view` 权限，并执行租户与资产范围校验。
- **限额与约束**：`page >= 1`（默认 `1`），`page_size` 范围 `1..200`（默认 `20`），`search` 最长 200 字符，`status` 最长 40 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/windows/assets/{asset_id}/services`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | Windows 资产 ID |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..200` |
| `search` | Query | 否 | `string` | 服务名或显示名过滤关键字（最大 200 字符） |
| `status` | Query | 否 | `string` | 服务运行状态过滤（最大 40 字符，如 `Running`、`Stopped`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `asset_id` | `string` | 资产 ID |
| `items` | `object[]` | 当前页 Windows 服务条目列表 |
| `total` | `integer` | 符合条件的服务总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/windows/assets/ast-win-01/services?page=1&page_size=20&search=WinRM&status=Running" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/windows/assets/ast-win-01/services",
    params={'page': 1, 'page_size': 20, 'search': "WinRM", 'status': "Running"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "asset_id": "ast-win-01",
  "items": [
    {
      "name": "WinRM",
      "display_name": "Windows Remote Management (WS-Management)",
      "status": "Running",
      "start_type": "Automatic"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```
- **失败响应示例（502）**：
```json
{
  "detail": {
    "code": "WINRM_OPERATION_FAILED",
    "message": "Windows WinRM operation failed"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `TENANT_SCOPE_DENIED` / `RESOURCE_SCOPE_DENIED` | 租户或资产范围越权 |
| `404` | `ASSET_NOT_FOUND` | 资产不存在 |
| `409` | `NOT_WINDOWS_ASSET` / `WINRM_DISABLED` | 非 Windows 资产或未启用 WinRM HTTPS |
| `422` | `MISSING_MANAGEMENT_IP` / `INVALID_WINRM_PORT` / `INVALID_WINRM_AUTH` / `INVALID_WINRM_TLS` / `MISSING_WINDOWS_CREDENTIALS` | WinRM 连接配置或凭据缺失/非法 |
| `502` | `CREDENTIAL_RESOLUTION_FAILED` / `WINRM_OPERATION_FAILED` | 凭据解析或 WinRM 执行失败 |

---

## 执行 Windows 服务控制操作（`POST /api/windows/assets/{asset_id}/services/{service_name}/actions`）

### 1. 接口描述
- **功能说明**：对目标 Windows 资产的指定服务执行启动（`start`）、停止（`stop`）或重启（`restart`）操作，并返回变更前后的服务状态快照。
- **鉴权与权限**：需具备 `pam:create_change` 权限（`require_permission("pam", "create_change")`），并执行租户与资产范围校验。
- **限额与约束**：必须显式传入 `confirm: true` 与非空 `reason`（最大 2000 字符）；关键受保护系统服务禁止 `stop` 或 `restart`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/windows/assets/{asset_id}/services/{service_name}/actions`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | Windows 资产 ID |
| `service_name` | Path | 是 | `string` | Windows 服务名称 |
| `action` | Body | 是 | `string` | 操作类型，枚举：`start`、`stop`、`restart` |
| `confirm` | Body | 否 | `boolean` | 显式变更确认标志，默认 `false`（服务端要求为 `true`） |
| `reason` | Body | 否 | `string` | 变更原因，最大 2000 字符（服务端要求非空） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `asset_id` | `string` | 资产 ID |
| `service_name` | `string` | 服务名称 |
| `action` | `string` | 规范化后的执行动作 |
| `before` | `object` | 执行前服务状态快照 |
| `after` | `object` | 执行后服务状态快照 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/windows/assets/ast-win-01/services/Spooler/actions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "action": "restart",
    "confirm": true,
    "reason": "CHG-20261229 恢复打印队列异常"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/windows/assets/ast-win-01/services/Spooler/actions",
    json_body={
        'action': "restart",
        'confirm': True,
        'reason': "CHG-20261229 恢复打印队列异常",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "asset_id": "ast-win-01",
  "service_name": "Spooler",
  "action": "restart",
  "before": {
    "name": "Spooler",
    "status": "Running"
  },
  "after": {
    "name": "Spooler",
    "status": "Running"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "CRITICAL_SERVICE_PROTECTED",
    "message": "Stopping or restarting a critical Windows service is not allowed"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `TENANT_SCOPE_DENIED` / `RESOURCE_SCOPE_DENIED` | 租户或资产范围越权 |
| `404` | `ASSET_NOT_FOUND` / `SERVICE_NOT_FOUND` | 资产或目标服务不存在 |
| `409` | `NOT_WINDOWS_ASSET` / `WINRM_DISABLED` / `CRITICAL_SERVICE_PROTECTED` | 非 Windows 资产、未启用 WinRM 或禁止停止/重启关键受保护服务 |
| `422` | `INVALID_SERVICE_ACTION` / `CONFIRMATION_REQUIRED` / `REASON_REQUIRED` | 非法操作、缺少 `confirm=true` 或缺少变更原因 |
| `502` | `CREDENTIAL_RESOLUTION_FAILED` / `WINRM_OPERATION_FAILED` | 凭据解析或 WinRM 执行失败 |

---

## 查询 LibreNMS 实例列表（`GET /api/librenms-native/instances`）

### 1. 接口描述
- **功能说明**：列出平台已配置的全部原生 LibreNMS 实例及其健康状态与脱敏凭据引用摘要（永不返回明文 API Token）。
- **鉴权与权限**：需 `Administrator` 角色（`require_role("Administrator")`）。
- **限额与约束**：按 `display_name, id` 升序返回全部实例。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/librenms-native/instances`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 实例列表，每项含 `id`、`display_name`、`base_url`、`token_credential_id`、`has_token`、`engine_version`、`engine_commit`、`enabled`、`health_state`、`health_checked_at`、`health_error_code`、`created_at`、`updated_at` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/librenms-native/instances" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/librenms-native/instances")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "lnms-a1b2c3d4e5f60708",
      "display_name": "DC1 LibreNMS",
      "base_url": "https://198.51.100.50",
      "token_credential_id": "cred-lnms-token-01",
      "has_token": true,
      "engine_version": "24.10.0",
      "engine_commit": "abcdef12",
      "enabled": true,
      "health_state": "healthy",
      "health_checked_at": "2026-12-29T05:00:00+00:00",
      "health_error_code": "",
      "created_at": "2026-12-01T08:00:00+00:00",
      "updated_at": "2026-12-29T05:00:00+00:00"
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

## 创建 LibreNMS 实例（`POST /api/librenms-native/instances`）

### 1. 接口描述
- **功能说明**：注册一个新的原生 LibreNMS 实例并关联类型为 `api_token` 的凭据记录；创建时强制 `enabled=false`，须先通过健康检查后方可启用，并写入审计日志。
- **鉴权与权限**：需 `Administrator` 角色。
- **限额与约束**：请求体开启严格校验（`extra="forbid"`）；`base_url` 须通过安全规范化校验；若请求 `enabled=true` 直接返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/librenms-native/instances`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `display_name` | Body | 是 | `string` | 实例展示名称（去首尾空白后非空，长度 `1..128`） |
| `base_url` | Body | 是 | `string` | LibreNMS 服务基址（长度 `1..512`，须符合安全 URL 规范） |
| `token_credential_id` | Body | 是 | `string` | 关联凭据 ID（长度 `1..128`，须存在、类型为 `api_token` 且含密文） |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `false`（创建时传 `true` 返回 `409`） |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 新建实例的脱敏对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/librenms-native/instances" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "display_name": "DC1 LibreNMS",
    "base_url": "https://198.51.100.50",
    "token_credential_id": "cred-lnms-token-01",
    "enabled": false
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/librenms-native/instances",
    json_body={
        'display_name': "DC1 LibreNMS",
        'base_url': "https://198.51.100.50",
        'token_credential_id': "cred-lnms-token-01",
        'enabled': False,
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "lnms-a1b2c3d4e5f60708",
    "display_name": "DC1 LibreNMS",
    "base_url": "https://198.51.100.50",
    "token_credential_id": "cred-lnms-token-01",
    "has_token": true,
    "engine_version": "",
    "engine_commit": "",
    "enabled": false,
    "health_state": "unknown",
    "health_checked_at": null,
    "health_error_code": "",
    "created_at": "2026-12-29T06:00:00+00:00",
    "updated_at": "2026-12-29T06:00:00+00:00"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Health-check the LibreNMS instance before enabling it"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `400` | `LibreNMS base URL is not allowed` / 凭据校验错误 | `base_url` 非法或关联凭据不存在、非 `api_token` 或无密文 |
| `409` | `Health-check the LibreNMS instance before enabling it` | 创建时传 `enabled=true` |
| `409` | `LibreNMS instance could not be created` | 唯一键冲突或写入失败 |

---

## 更新 LibreNMS 实例（`PATCH /api/librenms-native/instances/{instance_id}`）

### 1. 接口描述
- **功能说明**：部分更新原生 LibreNMS 实例的名称、地址、凭据或启用状态；若修改 `base_url` 或 `token_credential_id`，服务端会自动将 `health_state` 重置为 `unknown` 并强制 `enabled=false`。
- **鉴权与权限**：需 `Administrator` 角色。
- **限额与约束**：请求体严格校验（`extra="forbid"`），至少提供一个字段；仅当实例当前 `health_state == "healthy"` 时允许将 `enabled` 置为 `true`。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/librenms-native/instances/{instance_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `instance_id` | Path | 是 | `string` | LibreNMS 实例 ID（长度 `1..128`） |
| `display_name` | Body | 否 | `string \| null` | 实例名称（长度 `1..128`，非空白） |
| `base_url` | Body | 否 | `string \| null` | 实例基址（长度 `1..512`） |
| `token_credential_id` | Body | 否 | `string \| null` | 关联 `api_token` 凭据 ID（长度 `1..128`） |
| `enabled` | Body | 否 | `boolean \| null` | 启用开关（设为 `true` 前须健康检查通过） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 更新后的实例脱敏对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/librenms-native/instances/lnms-a1b2c3d4e5f60708" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"enabled": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.patch(
    "/api/librenms-native/instances/lnms-a1b2c3d4e5f60708",
    json_body={'enabled': True},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "lnms-a1b2c3d4e5f60708",
    "display_name": "DC1 LibreNMS",
    "base_url": "https://198.51.100.50",
    "token_credential_id": "cred-lnms-token-01",
    "has_token": true,
    "engine_version": "24.10.0",
    "engine_commit": "abcdef12",
    "enabled": true,
    "health_state": "healthy",
    "health_checked_at": "2026-12-29T05:00:00+00:00",
    "health_error_code": "",
    "created_at": "2026-12-01T08:00:00+00:00",
    "updated_at": "2026-12-29T06:05:00+00:00"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Health-check the LibreNMS instance before enabling it"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `400` | `No instance fields were supplied` / `display_name is required` / URL 或凭据错误 | 未提供更新字段、名称为空白、`base_url` 非法或凭据非法 |
| `404` | `LibreNMS instance not found` | 实例不存在 |
| `409` | `Health-check the LibreNMS instance before enabling it` | 实例未处于 `healthy` 状态时尝试启用 |

---

## 执行 LibreNMS 实例健康检查（`POST /api/librenms-native/instances/{instance_id}/health-check`）

### 1. 接口描述
- **功能说明**：使用关联 API Token 调用远端 LibreNMS 系统信息接口，回写 `health_state`（`healthy`/`unavailable`/`error`）、`engine_version`、`engine_commit` 与 `health_error_code`；若检查失败则自动禁用实例。
- **鉴权与权限**：需 `Administrator` 角色。
- **限额与约束**：即使远端探测失败仍返回 `200 OK`（`success: false`）并持久化错误状态码，仅当实例不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/librenms-native/instances/{instance_id}/health-check`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `instance_id` | Path | 是 | `string` | LibreNMS 实例 ID（长度 `1..128`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 健康检查通过（`health_state == "healthy"`）时为 `true`，否则 `false` |
| `data` | `object` | 更新健康状态后的实例脱敏对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/librenms-native/instances/lnms-a1b2c3d4e5f60708/health-check" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/librenms-native/instances/lnms-a1b2c3d4e5f60708/health-check")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "lnms-a1b2c3d4e5f60708",
    "display_name": "DC1 LibreNMS",
    "base_url": "https://198.51.100.50",
    "token_credential_id": "cred-lnms-token-01",
    "has_token": true,
    "engine_version": "24.10.0",
    "engine_commit": "abcdef12",
    "enabled": false,
    "health_state": "healthy",
    "health_checked_at": "2026-12-29T06:10:00+00:00",
    "health_error_code": "",
    "created_at": "2026-12-01T08:00:00+00:00",
    "updated_at": "2026-12-29T06:10:00+00:00"
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "LibreNMS instance not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `LibreNMS instance not found` | 目标实例不存在 |

---

## 拉取 LibreNMS 实例原生设备列表（`GET /api/librenms-native/instances/{instance_id}/devices`）

### 1. 接口描述
- **功能说明**：实时代理查询指定 LibreNMS 实例中已纳管的原生设备清单，用于辅助设备绑定。
- **鉴权与权限**：需 `Administrator` 角色。
- **限额与约束**：实时请求远端 LibreNMS API，凭据不可解密时返回 `409`，上游 API 异常返回 `502`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/librenms-native/instances/{instance_id}/devices`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `instance_id` | Path | 是 | `string` | LibreNMS 实例 ID（长度 `1..128`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | LibreNMS 上游返回的原生设备对象列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/librenms-native/instances/lnms-a1b2c3d4e5f60708/devices" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/librenms-native/instances/lnms-a1b2c3d4e5f60708/devices")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "device_id": 101,
      "hostname": "198.51.100.11",
      "sysName": "sh-core-sw01",
      "os": "comware"
    }
  ]
}
```
- **失败响应示例（502）**：
```json
{
  "detail": {
    "code": "upstream_error",
    "message": "Unable to list LibreNMS devices"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `LibreNMS instance not found` | 实例不存在 |
| `409` | `LibreNMS API token credential is unavailable` | 关联 API Token 凭据缺失或解密失败 |
| `502` | `Unable to list LibreNMS devices` | 上游 LibreNMS 接口调用失败 |

---

## 绑定或更新设备与 LibreNMS 原生设备映射（`PUT /api/librenms-native/devices/{device_id}/binding`）

### 1. 接口描述
- **功能说明**：将 Nexora 已纳管网络设备绑定（幂等 Upsert）至健康且已启用的 LibreNMS 实例中的原生设备；绑定前会实时校验远端原生设备存在且 ID 一致，并写入审计日志。
- **鉴权与权限**：需 `Operator` 及以上角色，且对目标设备关联资产具备 `asset:update` 权限（受租户与站点/设备组范围限制）。
- **限额与约束**：请求体严格校验（`extra="forbid"`）；`desired_state` 仅允许 `enabled` 或 `disabled`；重新绑定会重置 `last_sync_at`、`last_discovery_at` 与 `last_poll_at`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/librenms-native/devices/{device_id}/binding`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | Nexora 设备 ID（长度 `1..128`） |
| `instance_id` | Body | 是 | `string` | 目标 LibreNMS 实例 ID（长度 `1..128`，须已启用且 `healthy`） |
| `native_device_id` | Body | 是 | `string` | LibreNMS 侧原生设备 ID（长度 `1..128`） |
| `native_hostname` | Body | 否 | `string` | LibreNMS 侧主机名（默认取远端返回的 `hostname`，最大 255 字符） |
| `collector_id` | Body | 否 | `string` | 指定采集器 ID（最大 128 字符） |
| `poller_group` | Body | 否 | `string` | Poller 分组标识（最大 128 字符） |
| `desired_state` | Body | 否 | `string` | 期望同步状态，默认 `enabled`，枚举：`enabled`、`disabled` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 绑定记录（含 `id`、`tenant_id`、`asset_id`、`device_id`、`instance_id`、`librenms_device_id`、`librenms_hostname`、`collector_id`、`poller_group`、`desired_state`、`sync_status`、`last_sync_at`、`last_error_code`、`created_at`、`updated_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/librenms-native/devices/dev-core-01/binding" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "instance_id": "lnms-a1b2c3d4e5f60708",
    "native_device_id": "101",
    "desired_state": "enabled"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/librenms-native/devices/dev-core-01/binding",
    json_body={
        'instance_id': "lnms-a1b2c3d4e5f60708",
        'native_device_id': "101",
        'desired_state': "enabled",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "lnmb-1122334455667788",
    "tenant_id": "tenant-default",
    "asset_id": "ast-core-01",
    "device_id": "dev-core-01",
    "instance_id": "lnms-a1b2c3d4e5f60708",
    "librenms_device_id": "101",
    "librenms_hostname": "198.51.100.11",
    "collector_id": "",
    "poller_group": "",
    "desired_state": "enabled",
    "sync_status": "pending",
    "last_sync_at": null,
    "last_error_code": "",
    "created_at": "2026-12-29T06:15:00+00:00",
    "updated_at": "2026-12-29T06:15:00+00:00"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "A healthy, enabled LibreNMS instance is required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `403` | `Insufficient permission for this asset` | 缺少目标资产 `asset:update` 权限 |
| `404` | `Managed network device asset not found` / `LibreNMS device not found` | 设备/关联资产不存在（或跨租户）或远端 LibreNMS 设备不存在 |
| `409` | `A healthy, enabled LibreNMS instance is required` / `LibreNMS returned a different native device ID` / `LibreNMS device binding could not be saved` | 实例未健康启用、远端返回 ID 不一致、凭据不可用或保存冲突 |
| `502` | `LibreNMS device could not be verified` | 上游 LibreNMS 校验失败 |

---

## 禁用设备 LibreNMS 绑定（`DELETE /api/librenms-native/devices/{device_id}/binding`）

### 1. 接口描述
- **功能说明**：逻辑禁用指定设备的 LibreNMS 绑定（将 `desired_state` 与 `sync_status` 更新为 `disabled`），并记录审计日志。
- **鉴权与权限**：需 `Operator` 及以上角色，且对目标设备关联资产具备 `asset:update` 权限。
- **限额与约束**：若该设备尚无绑定记录则返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/librenms-native/devices/{device_id}/binding`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | Nexora 设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 禁用结果（`device_id`、`desired_state: "disabled"`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/librenms-native/devices/dev-core-01/binding" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/librenms-native/devices/dev-core-01/binding")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "device_id": "dev-core-01",
    "desired_state": "disabled"
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "LibreNMS device binding not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `403` | `Insufficient permission for this asset` | 缺少目标资产更新权限 |
| `404` | `Managed network device asset not found` / `LibreNMS device binding not found` | 设备不存在、越租户或绑定记录不存在 |

---

## 查询 LibreNMS 设备绑定列表（`GET /api/librenms-native/bindings`）

### 1. 接口描述
- **功能说明**：按当前用户的租户与资产可见范围查询全部 LibreNMS 设备绑定记录及其同步状态。
- **鉴权与权限**：需 `Viewer` 及以上角色，按 `asset:view` 资源范围自动过滤。
- **限额与约束**：按 `updated_at DESC, id` 排序返回。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/librenms-native/bindings`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 绑定记录列表（含 `id`、`tenant_id`、`asset_id`、`device_id`、`instance_id`、`librenms_device_id`、`librenms_hostname`、`collector_id`、`poller_group`、`desired_state`、`sync_status`、`last_sync_at`、`last_discovery_at`、`last_poll_at`、`last_error_code`、`instance_name`、`hostname`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/librenms-native/bindings" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/librenms-native/bindings")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "lnmb-1122334455667788",
      "tenant_id": "tenant-default",
      "asset_id": "ast-core-01",
      "device_id": "dev-core-01",
      "instance_id": "lnms-a1b2c3d4e5f60708",
      "librenms_device_id": "101",
      "librenms_hostname": "198.51.100.11",
      "collector_id": "",
      "poller_group": "",
      "desired_state": "enabled",
      "sync_status": "synced",
      "last_sync_at": "2026-12-29T06:20:00+00:00",
      "last_discovery_at": "2026-12-29T06:18:00+00:00",
      "last_poll_at": "2026-12-29T06:20:00+00:00",
      "last_error_code": "",
      "instance_name": "DC1 LibreNMS",
      "hostname": "sh-core-sw01"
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
