# IP 定位、路径诊断与设备发现接口

本文件覆盖实时 IP/MAC 定位、异步定位任务、网络表项资产库、连通性探测与路径诊断（`backend/api/ip_locator.py`，21 个接口）以及设备主动发现与批量发现作业（`backend/api/discovery.py`，2 个接口），共 23 个接口。公共认证与会话约定参见 [authentication.md](../../authentication.md)，公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 实时追踪 IP 所在端口（`POST /api/ip-locator/trace`）

### 1. 接口描述
- **功能说明**：通过有界四阶段 SSH CLI 定位引擎，在当前授权设备范围内实时追踪目标 IP 对应的接入交换机、端口、MAC 与转发路径，并写入审计日志。
- **鉴权与权限**：需 `Viewer` 及以上角色，仅在用户有 `asset:read` 权限的在线设备范围内执行；支持租户与站点隔离。
- **限额与约束**：当前 CMDB 尚不支持 `network_domain_id` 过滤（传入非空值将返回 `422 NETWORK_DOMAIN_SCOPE_UNSUPPORTED`）；路由缓存保鲜期与任务超时由系统配置控制（默认 300s / 180s）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ip-locator/trace`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `ip` | Body | 是 | `string` | 待追踪的目标 IPv4/IPv6 地址 |
| `start_device_id` | Body | 否 | `string` | 指定起始核心/网关设备 ID，默认 `""`（须在授权在线设备范围内） |
| `site_id` | Body | 否 | `string` | 限定追踪站点 ID，默认 `""` |
| `network_domain_id` | Body | 否 | `string` | 网络域 ID，默认 `""`（当前版本传非空值返回 `422`） |
| `vrf` | Body | 否 | `string` | VRF 名称，默认 `"default"` |
| `force_refresh` | Body | 否 | `boolean` | 是否忽略缓存强制实时采集，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：定位追踪结果对象（`object`，含 `status`、`conclusion`、`target_ip`、定位路径跳数与接入端口证据等字段）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ip-locator/trace" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "ip": "198.51.100.88",
    "site_id": "site-dc1",
    "vrf": "default",
    "force_refresh": false
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ip-locator/trace",
    json_body={
        'ip': "198.51.100.88",
        'site_id': "site-dc1",
        'vrf': "default",
        'force_refresh': False,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "status": "found",
  "conclusion": "located_access_port",
  "target_ip": "198.51.100.88",
  "mac_address": "00:11:22:33:44:55",
  "access_device_id": "dev-acc-03",
  "access_port": "GigabitEthernet1/0/12",
  "vlan": "100"
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "NETWORK_DOMAIN_SCOPE_UNSUPPORTED",
    "message": "当前 CMDB 尚无可核验的网络域绑定，请先按站点和 VRF 查询"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `当前授权/站点范围内没有可访问的在线网络设备` / `指定起始设备不存在或超出当前授权范围` | 无可用在线设备或起始设备越权/不存在 |
| `422` | `NETWORK_DOMAIN_SCOPE_UNSUPPORTED` | 传入了当前版本尚未支持的 `network_domain_id` |
| `500` | `IP 定位查询失败` | 实时定位执行发生未预期异常 |

---

## 按 MAC 地址定位交换机端口（`POST /api/ip-locator/locate-mac`）

### 1. 接口描述
- **功能说明**：在用户授权设备范围内按 MAC 地址追踪其所在交换机、接口、VLAN 及上下行路径，并记录审计日志。
- **鉴权与权限**：需 `Viewer` 及以上角色，受租户与资产 `read` 范围约束（含离线历史表项设备）。
- **限额与约束**：`mac` 长度 `12..32` 字符（支持常见冒号/连字符/点分格式）；`site_id` 最大 128 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ip-locator/locate-mac`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `mac` | Body | 是 | `string` | 目标 MAC 地址（长度 `12..32`） |
| `site_id` | Body | 否 | `string` | 站点 ID 过滤，默认 `""`（最大 128 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：MAC 定位结果对象（`object`，含 `found`、`mac_display`、`locations` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ip-locator/locate-mac" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"mac": "00:11:22:33:44:55", "site_id": "site-dc1"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ip-locator/locate-mac",
    json_body={'mac': "00:11:22:33:44:55", 'site_id': "site-dc1"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "found": true,
  "mac_display": "00:11:22:33:44:55",
  "locations": [
    {
      "device_id": "dev-acc-03",
      "hostname": "sh-acc-sw03",
      "interface": "GigabitEthernet1/0/12",
      "vlan": "100"
    }
  ]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "Invalid MAC address format"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `422` | 业务校验错误详情 | MAC 地址格式非法 |

---

## 获取设备全息端口与 ARP/MAC 全景（`GET /api/ip-locator/device-panorama/{device_id}`）

### 1. 接口描述
- **功能说明**：获取指定设备的全息面板视图，聚合端口状态、高亮端口定位以及分页 ARP/MAC 转发表信息。
- **鉴权与权限**：需 `Viewer` 及以上角色，且目标设备必须在当前用户授权设备范围内。
- **限额与约束**：`limit` 范围 `1..200`（默认 `50`）；`arp_page_size` 与 `mac_page_size` 范围 `1..100`（默认 `10`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ip-locator/device-panorama/{device_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `highlight_port` | Query | 否 | `string` | 需要高亮显示的接口名称（最大 128 字符） |
| `q` | Query | 否 | `string` | ARP/MAC 过滤关键字（最大 128 字符） |
| `limit` | Query | 否 | `integer` | 端口/表项上限，默认 `50`，范围 `1..200` |
| `arp_page` | Query | 否 | `integer` | ARP 表页码，默认 `1`，最小 `1` |
| `arp_page_size` | Query | 否 | `integer` | ARP 表每页条数，默认 `10`，范围 `1..100` |
| `mac_page` | Query | 否 | `integer` | MAC 表页码，默认 `1`，最小 `1` |
| `mac_page_size` | Query | 否 | `integer` | MAC 表每页条数，默认 `10`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：设备全息全景对象（`object`，包含设备基础信息、接口列表、分页 ARP 表与分页 MAC 表）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ip-locator/device-panorama/dev-acc-03?highlight_port=GigabitEthernet1/0/12&arp_page=1&arp_page_size=10" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/ip-locator/device-panorama/dev-acc-03",
    params={
        'highlight_port': "GigabitEthernet1/0/12",
        'arp_page': 1,
        'arp_page_size': 10,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "device_id": "dev-acc-03",
  "hostname": "sh-acc-sw03",
  "highlight_port": "GigabitEthernet1/0/12",
  "arp_entries": [],
  "mac_entries": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "设备不存在或超出当前授权范围"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `设备不存在或超出当前授权范围` / `未找到设备全息信息` | 设备不存在、越权或无全息数据 |

---

## 查询 IP 定位引擎健康状态（`GET /api/ip-locator/health`）

### 1. 接口描述
- **功能说明**：检查 IP 定位引擎运行模式（纯 SSH CLI，不使用 SNMP）、Redis 缓存后端探活摘要以及 SSH 会话池实时快照。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：若 Redis 或会话池不可用时自动降级返回摘要字段，不抛出 5xx。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ip-locator/health`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `feature_enabled` | `boolean` | 定位功能是否启用（固定 `true`） |
| `transport` | `string` | 采集通道类型（固定 `"ssh_cli_only"`） |
| `snmp_used` | `boolean` | 是否使用 SNMP（固定 `false`） |
| `redis` | `object` | Redis 缓存健康摘要（含 `backend`、`configured`、`available`、`degraded`、`status`） |
| `ssh_session_pool` | `object` | SSH CLI 会话池快照（含 `active_sessions`、`active_commands`、`idle_timeout_seconds`、`max_sessions`） |
| `timestamp` | `string` | UTC ISO-8601 时间戳 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ip-locator/health" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ip-locator/health")
print(result)
```
- **成功响应示例**：
```json
{
  "feature_enabled": true,
  "transport": "ssh_cli_only",
  "snmp_used": false,
  "redis": {
    "backend": "redis",
    "configured": true,
    "available": true,
    "degraded": false,
    "status": "ok"
  },
  "ssh_session_pool": {
    "active_sessions": 1,
    "active_commands": 0,
    "idle_timeout_seconds": 15,
    "max_sessions": 5
  },
  "timestamp": "2026-12-29T06:00:00+00:00"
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

## 创建异步 IP 定位任务（`POST /api/ip-locator/runs`）

### 1. 接口描述
- **功能说明**：异步提交一个有界四阶段 IP 定位后台任务，立即返回任务对象与 `run_id`，后续可通过轮询或取消接口管理任务生命周期。
- **鉴权与权限**：需 `Viewer` 及以上角色，任务绑定创建者 `owner_id` 及创建时的授权设备快照。
- **限额与约束**：受理成功返回 `202 Accepted`；传入非空 `network_domain_id` 返回 `422`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ip-locator/runs`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `ip` | Body | 是 | `string` | 目标 IPv4/IPv6 地址 |
| `start_device_id` | Body | 否 | `string` | 起始设备 ID，默认 `""` |
| `site_id` | Body | 否 | `string` | 站点 ID，默认 `""` |
| `network_domain_id` | Body | 否 | `string` | 网络域 ID，默认 `""`（当前版本非空返回 `422`） |
| `vrf` | Body | 否 | `string` | VRF 名称，默认 `"default"` |
| `force_refresh` | Body | 否 | `boolean` | 是否忽略缓存强制刷新，默认 `false` |

### 4. 输出参数
- **成功状态码**：`202 Accepted`
- **响应头**：公共响应头。
- **响应体**：异步定位任务对象（`object`，含 `id`、`status`、`target_ip`、`site_id`、`vrf_name`、`created_at` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ip-locator/runs" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"ip": "198.51.100.88", "site_id": "site-dc1", "vrf": "default"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ip-locator/runs",
    json_body={'ip': "198.51.100.88", 'site_id': "site-dc1", 'vrf': "default"},
)
print(result)
```
- **成功响应示例（202）**：
```json
{
  "id": "locrun-01j8abc123",
  "status": "pending",
  "target_ip": "198.51.100.88",
  "site_id": "site-dc1",
  "vrf_name": "default"
}
```
- **失败响应示例（503）**：
```json
{
  "detail": "IP 定位任务暂不可用"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `当前授权/站点范围内没有可访问的在线网络设备` / `指定起始设备不存在或超出当前授权范围` | 无可访问在线设备或起始设备非法 |
| `422` | `NETWORK_DOMAIN_SCOPE_UNSUPPORTED` | 传入了不支持的 `network_domain_id` |
| `503` | `IP 定位任务暂不可用` | 后台任务存储或调度不可用 |

---

## 查询异步 IP 定位任务状态（`GET /api/ip-locator/runs/{run_id}`）

### 1. 接口描述
- **功能说明**：查询指定异步 IP 定位任务的实时执行进度、阶段明细与最终定位结论。
- **鉴权与权限**：需 `Viewer` 及以上角色，且仅允许任务所属 `owner_id` 且当前仍具备原任务全部设备授权的用户访问（越权统一返回 `404` 防探测）。
- **限额与约束**：无特有分页参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ip-locator/runs/{run_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | 定位任务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：定位任务详情对象（`object`，含 `id`、`status`、`target_ip`、`result`、`stats` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ip-locator/runs/locrun-01j8abc123" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ip-locator/runs/locrun-01j8abc123")
print(result)
```
- **成功响应示例**：
```json
{
  "id": "locrun-01j8abc123",
  "status": "completed",
  "target_ip": "198.51.100.88",
  "result": {
    "status": "found",
    "access_device_id": "dev-acc-03",
    "access_port": "GigabitEthernet1/0/12"
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "定位任务不存在或无权访问"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `定位任务不存在或无权访问` | 任务不存在、不属于当前用户或当前授权范围已缩小 |

---

## 取消异步 IP 定位任务（`POST /api/ip-locator/runs/{run_id}/cancel`）

### 1. 接口描述
- **功能说明**：请求取消正在排队或运行中的异步 IP 定位任务，返回更新后的任务对象。
- **鉴权与权限**：需 `Viewer` 及以上角色，且仅限任务所有者且仍满足原授权范围的用户操作。
- **限额与约束**：任务不存在或无权访问统一返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ip-locator/runs/{run_id}/cancel`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | 定位任务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：取消后的任务详情对象（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ip-locator/runs/locrun-01j8abc123/cancel" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/ip-locator/runs/locrun-01j8abc123/cancel")
print(result)
```
- **成功响应示例**：
```json
{
  "id": "locrun-01j8abc123",
  "status": "cancelled",
  "target_ip": "198.51.100.88"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "定位任务不存在或无权访问"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `定位任务不存在或无权访问` | 任务不存在或无权取消 |

---

## 兼容版实时 IP 定位（`POST /api/ip-locator/locate`）

### 1. 接口描述
- **功能说明**：执行实时 IP 追踪并经 `add_legacy_compatibility` 包装返回兼容旧前端结构（含 `found` 等字段）的定位响应，同时写入审计日志。
- **鉴权与权限**：需 `Viewer` 及以上角色，限定于当前用户授权的在线设备集合。
- **限额与约束**：新集成推荐优先使用 `POST /api/ip-locator/trace` 或异步 `POST /api/ip-locator/runs`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ip-locator/locate`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `ip` | Body | 是 | `string` | 目标 IPv4/IPv6 地址 |
| `force_refresh` | Body | 否 | `boolean` | 是否忽略缓存强制刷新，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：兼容版定位结果对象（`object`，含 `found`、追踪路径及接入交换机端口信息）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ip-locator/locate" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"ip": "198.51.100.88", "force_refresh": false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ip-locator/locate",
    json_body={'ip': "198.51.100.88", 'force_refresh': False},
)
print(result)
```
- **成功响应示例**：
```json
{
  "found": true,
  "status": "found",
  "target_ip": "198.51.100.88",
  "mac_address": "00:11:22:33:44:55",
  "access_port": "GigabitEthernet1/0/12"
}
```
- **失败响应示例（500）**：
```json
{
  "detail": "IP 定位查询失败: timeout"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `500` | `IP 定位查询失败: ...` | 定位执行发生未预期异常 |

---

## 查询全网 ARP 缓存表（`GET /api/ip-locator/arp-table`）

### 1. 接口描述
- **功能说明**：获取当前用户租户与授权设备范围内的全网 ARP 表项快照与总数统计。
- **鉴权与权限**：需 `Viewer` 及以上角色，按租户和授权设备 ID 过滤。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ip-locator/arp-table`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：ARP 表响应对象（`object`，含 `total`、`entries` 等字段）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ip-locator/arp-table" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ip-locator/arp-table")
print(result)
```
- **成功响应示例**：
```json
{
  "total": 1,
  "entries": [
    {
      "ip_address": "198.51.100.88",
      "mac_address": "00:11:22:33:44:55",
      "interface": "Vlan100",
      "device_id": "dev-core-01"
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

## 手动触发 ARP 采集扫描（`POST /api/ip-locator/arp-sweep`）

### 1. 接口描述
- **功能说明**：同步触发授权设备集合上的 ARP 表采集；采集未跳过时自动刷新终端证据投影，并返回中文摘要消息、最新 ARP 表数据与逐设备采集详情。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：若已有 ARP 采集任务持有锁，本次触发将返回 `sweep.skipped=true` 而非报错。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ip-locator/arp-sweep`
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
| `message` | `string` | 本轮采集结果中文说明（含采集数、失败/无条目/退避提示） |
| `data` | `object` | 采集后最新 ARP 表数据 |
| `sweep` | `object` | 本轮扫描明细（含 `collected_entries`、`eligible_devices`、`skipped`、`device_results` 等） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ip-locator/arp-sweep" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/ip-locator/arp-sweep")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "本次从 12 台设备采集到 480 条 ARP 记录，当前共 1240 条。",
  "data": {
    "total": 1240,
    "entries": []
  },
  "sweep": {
    "collected_entries": 480,
    "eligible_devices": 12,
    "skipped": false,
    "device_results": []
  }
}
```
- **失败响应示例（500）**：
```json
{
  "detail": "ARP 采集失败: connection timeout"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `500` | `ARP 采集失败: ...` | 采集执行发生异常 |

---

## 触发统一 NSoT 后台同步（`POST /api/ip-locator/nsot-sweep`）

### 1. 接口描述
- **功能说明**：在后台异步启动统一 NSoT（网络单一事实源）数据采集同步任务，立即返回受理提示。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：任务异步执行，预计耗时 1–2 分钟。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ip-locator/nsot-sweep`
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
| `message` | `string` | 后台任务已启动提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ip-locator/nsot-sweep" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/ip-locator/nsot-sweep")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "数据采集任务已在后台启动，同步过程可能需要 1~2 分钟，请稍后刷新查看。"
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

## 查询 MAC 地址漂移与变更记录（`GET /api/ip-locator/mac-changes`）

### 1. 接口描述
- **功能说明**：分页查询当前授权设备范围内检测到的 MAC 地址端口变更或漂移历史记录。
- **鉴权与权限**：需 `Viewer` 及以上角色，按租户与授权设备过滤。
- **限额与约束**：`limit` 范围 `1..1000`（默认 `200`），`offset >= 0`（默认 `0`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ip-locator/mac-changes`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `200`，范围 `1..1000` |
| `offset` | Query | 否 | `integer` | 分页偏移量，默认 `0`，最小 `0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：MAC 变更分页对象（`object`，含变更记录列表与总数）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ip-locator/mac-changes?limit=50&offset=0" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ip-locator/mac-changes", params={'limit': 50, 'offset': 0})
print(result)
```
- **成功响应示例**：
```json
{
  "total": 1,
  "items": [
    {
      "mac_address": "00:11:22:33:44:55",
      "old_interface": "GigabitEthernet1/0/10",
      "new_interface": "GigabitEthernet1/0/12",
      "device_id": "dev-acc-03",
      "changed_at": "2026-12-29T05:30:00Z"
    }
  ]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["query", "limit"],
      "msg": "Input should be less than or equal to 1000",
      "type": "less_than_equal"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行网络连通性探测（`POST /api/ip-locator/probe`）

### 1. 接口描述
- **功能说明**：从平台管理面或指定授权源网络设备发起 Ping、TCP 端口连通性及 Traceroute 探测，并记录审计日志。
- **鉴权与权限**：需 `Viewer` 及以上角色；若指定 `source_device_id`，该设备必须处于用户授权范围内。
- **限额与约束**：`tests` 自动过滤仅保留 `ping`/`tcp`/`traceroute`；`tcp_ports` 仅保留 `1..65535` 范围内前 10 个端口；`ping_count` 自动钳制在 `1..10`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ip-locator/probe`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `target` | Body | 是 | `string` | 探测目标 IPv4/IPv6 地址 |
| `tests` | Body | 否 | `string[]` | 探测项列表，默认 `["ping", "tcp", "traceroute"]`，合法值：`ping`、`tcp`、`traceroute` |
| `tcp_ports` | Body | 否 | `integer[]` | TCP 探测端口列表，默认 `[22, 80, 443]`（每项 `1..65535`，最多 10 个） |
| `source_device_id` | Body | 否 | `integer \| null` | 可选源网络设备 ID（为空时从管理面发起） |
| `source_interface` | Body | 否 | `string` | 可选源出接口名，默认 `""` |
| `ping_count` | Body | 否 | `integer` | Ping 发包次数，默认 `4`，范围 `1..10` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：探测结果对象（`object`，含各测试项明细、RTT、丢包率与端口开放状态）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ip-locator/probe" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "target": "198.51.100.11",
    "tests": ["ping", "tcp"],
    "tcp_ports": [22, 443],
    "ping_count": 4
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ip-locator/probe",
    json_body={
        'target': "198.51.100.11",
        'tests': ["ping", "tcp"],
        'tcp_ports': [22, 443],
        'ping_count': 4,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "target": "198.51.100.11",
  "ping": {
    "reachable": true,
    "loss_pct": 0.0,
    "avg_ms": 1.2
  },
  "tcp": [
    {"port": 22, "open": true, "latency_ms": 2.1},
    {"port": 443, "open": true, "latency_ms": 2.4}
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "源设备不存在或超出当前授权范围"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `源设备不存在或超出当前授权范围` | `source_device_id` 不存在或越权 |
| `500` | `连通性探测失败: ...` | 底层探测执行异常 |

---

## 执行端到端路径诊断（`POST /api/ip-locator/diagnose`）

### 1. 接口描述
- **功能说明**：模拟并诊断从 `source_ip` 到 `target_ip` 指定协议与端口的逐跳转发及策略路径，记录审计日志。
- **鉴权与权限**：需 `Viewer` 及以上角色；若源或目标 IP 命中已纳管设备且该设备不在当前用户授权范围内，返回 `404`。
- **限额与约束**：`port` 范围 `1..65535`（默认 `443`）；`protocol` 仅允许 `TCP`、`UDP`、`ICMP`（大小写不敏感，默认 `TCP`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ip-locator/diagnose`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_ip` | Body | 是 | `string` | 源 IPv4/IPv6 地址 |
| `target_ip` | Body | 是 | `string` | 目标 IPv4/IPv6 地址 |
| `port` | Body | 否 | `integer` | 目标端口，默认 `443`，范围 `1..65535` |
| `protocol` | Body | 否 | `string` | 传输协议，默认 `"TCP"`，枚举：`TCP`、`UDP`、`ICMP` |
| `vrf` | Body | 否 | `string \| null` | 目标侧 VRF 名称 |
| `src_vrf` | Body | 否 | `string \| null` | 源侧 VRF 名称 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：路径诊断结果对象（`object`，含逐跳路由、策略检查与综合结论）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ip-locator/diagnose" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "source_ip": "198.51.100.88",
    "target_ip": "203.0.113.10",
    "port": 443,
    "protocol": "TCP"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/ip-locator/diagnose",
    json_body={
        'source_ip': "198.51.100.88",
        'target_ip': "203.0.113.10",
        'port': 443,
        'protocol': "TCP",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "source_ip": "198.51.100.88",
  "target_ip": "203.0.113.10",
  "protocol": "TCP",
  "port": 443,
  "reachable": true,
  "hops": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "诊断目标或源设备超出当前授权范围"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `404` | `当前授权范围内没有可访问的设备` / `诊断目标或源设备超出当前授权范围` | 无可访问设备或源/目标命中越权设备 |
| `500` | `路径诊断失败，请检查目标和管理面连通性` | 路径诊断执行失败 |

---

## 查询网络终端资产视图（`GET /api/ip-locator/network-endpoints`）

### 1. 接口描述
- **功能说明**：获取授权设备范围内经 ARP/MAC/拓扑投影生成的全网终端（Endpoint）清单及按类型/站点的统计分布。
- **鉴权与权限**：需 `Viewer` 及以上角色，按租户与授权设备过滤。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ip-locator/network-endpoints`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：终端视图对象（`object`，含 `total`、`entries`、`type_stats`、`site_stats` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ip-locator/network-endpoints" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ip-locator/network-endpoints")
print(result)
```
- **成功响应示例**：
```json
{
  "total": 1,
  "entries": [
    {
      "ip_address": "198.51.100.88",
      "mac_address": "00:11:22:33:44:55",
      "access_device": "sh-acc-sw03",
      "access_port": "GigabitEthernet1/0/12"
    }
  ],
  "type_stats": {"host": 1},
  "site_stats": {"site-dc1": 1}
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

## 查询全网 IP 资产清单（`GET /api/ip-locator/ip-inventory`）

### 1. 接口描述
- **功能说明**：获取授权设备范围内聚合的 IP 资产清单及按类型与站点的统计数据。
- **鉴权与权限**：需 `Viewer` 及以上角色，按租户与授权设备过滤。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ip-locator/ip-inventory`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：IP 清单对象（`object`，含 `total`、`entries`、`type_stats`、`site_stats` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ip-locator/ip-inventory" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ip-locator/ip-inventory")
print(result)
```
- **成功响应示例**：
```json
{
  "total": 1,
  "entries": [
    {
      "ip_address": "198.51.100.1",
      "device_id": "dev-core-01",
      "interface": "Vlan100"
    }
  ],
  "type_stats": {},
  "site_stats": {}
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

## 查询路由缓存表（`GET /api/ip-locator/route-cache`）

### 1. 接口描述
- **功能说明**：获取授权设备范围内已采集的路由转发表缓存条目及协议统计信息。
- **鉴权与权限**：需 `Viewer` 及以上角色，按租户与授权设备过滤。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ip-locator/route-cache`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：路由表缓存结果对象（`object`，含 `total`、`entries`、按协议/设备分布统计）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ip-locator/route-cache" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ip-locator/route-cache")
print(result)
```
- **成功响应示例**：
```json
{
  "total": 1,
  "entries": [
    {
      "device_id": "dev-core-01",
      "prefix": "198.51.100.0/24",
      "next_hop": "192.0.2.1",
      "protocol": "ospf"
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

## 查询动态路由邻居表（`GET /api/ip-locator/routing-neighbors`）

### 1. 接口描述
- **功能说明**：获取授权设备范围内的动态路由协议（OSPF/BGP/IS-IS 等）邻居状态快照与统计。
- **鉴权与权限**：需 `Viewer` 及以上角色，按租户与授权设备过滤。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ip-locator/routing-neighbors`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：路由邻居表对象（`object`，含 `total`、`entries` 与协议统计）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ip-locator/routing-neighbors" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ip-locator/routing-neighbors")
print(result)
```
- **成功响应示例**：
```json
{
  "total": 1,
  "entries": [
    {
      "device_id": "dev-core-01",
      "protocol": "bgp",
      "neighbor_ip": "192.0.2.2",
      "state": "Established"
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

## 查询 BFD 会话表（`GET /api/ip-locator/bfd-sessions`）

### 1. 接口描述
- **功能说明**：获取授权设备范围内采集到的 BFD（双向转发检测）会话列表及状态汇总。
- **鉴权与权限**：需 `Viewer` 及以上角色，按租户与授权设备过滤。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ip-locator/bfd-sessions`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：BFD 会话结果对象（`object`，含 `total`、`entries` 与状态统计）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ip-locator/bfd-sessions" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ip-locator/bfd-sessions")
print(result)
```
- **成功响应示例**：
```json
{
  "total": 1,
  "entries": [
    {
      "device_id": "dev-core-01",
      "peer_ip": "192.0.2.2",
      "interface": "HundredGigE1/0/49",
      "state": "Up"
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

## 查询 BGP 路由表（`GET /api/ip-locator/bgp-routes`）

### 1. 接口描述
- **功能说明**：获取授权设备范围内采集到的 BGP 路由表条目列表。
- **鉴权与权限**：需 `Viewer` 及以上角色，按租户与授权设备过滤。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ip-locator/bgp-routes`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：BGP 路由表对象（`object`，含 `total`、`entries` 等字段）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ip-locator/bgp-routes" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ip-locator/bgp-routes")
print(result)
```
- **成功响应示例**：
```json
{
  "total": 1,
  "entries": [
    {
      "device_id": "dev-edge-01",
      "prefix": "203.0.113.0/24",
      "next_hop": "192.0.2.254",
      "as_path": "65001 65002"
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

## 查询 BGP 路由统计摘要（`GET /api/ip-locator/bgp-route-stats`）

### 1. 接口描述
- **功能说明**：汇总授权设备范围内各设备的 BGP 路由条目数与地址族统计指标。
- **鉴权与权限**：需 `Viewer` 及以上角色，按租户与授权设备过滤。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ip-locator/bgp-route-stats`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：BGP 路由统计对象（`object`，含总路由数与按设备/VRF 统计明细）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ip-locator/bgp-route-stats" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/ip-locator/bgp-route-stats")
print(result)
```
- **成功响应示例**：
```json
{
  "total": 120,
  "devices": [
    {
      "device_id": "dev-edge-01",
      "route_count": 120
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

## 触发单设备主动发现（`POST /api/discovery/device/{device_id}`）

### 1. 接口描述
- **功能说明**：对指定设备同步执行一次主动发现流程（连接、采集、标准化与对账），并返回发现执行结果。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：同步执行；当 `DiscoveryService.discover_device` 返回 `success: false` 时抛出 `500`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/discovery/device/{device_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：单设备发现结果对象（`object`，含 `success`、`device_id`、`discovery_run_id` 与采集对账摘要）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/discovery/device/dev-core-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/discovery/device/dev-core-01")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "device_id": "dev-core-01",
  "discovery_run_id": "disc-01j8xyz01",
  "interfaces_synced": 48
}
```
- **失败响应示例（500）**：
```json
{
  "detail": "Discovery run failed"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `500` | `Discovery run failed` 或具体采集错误消息 | 单设备主动发现执行失败 |

---

## 创建批量设备发现作业（`POST /api/discovery/start`）

### 1. 接口描述
- **功能说明**：在统一作业生命周期中创建一个批量设备发现作业（`job_type="discovery"`，步骤固定为 `connect` → `collect` → `normalize` → `reconcile`）。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：`device_ids` 不能为空列表；并发上限自动设为 `min(10, max(1, len(device_ids)))`，重试次数 `1`，超时 `600` 秒。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/discovery/start`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_ids` | Body | 是 | `string[]` | 待发现的设备 ID 列表（非空数组） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：统一作业记录对象（`object`，含 `id`、`job_type`、`status`、`targets`、`steps` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/discovery/start" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_ids": ["dev-core-01", "dev-acc-03"]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/discovery/start",
    json_body={
        'device_ids': ["dev-core-01", "dev-acc-03"],
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "job-disc-01j8001",
  "job_type": "discovery",
  "task_name": "Network device discovery",
  "status": "pending",
  "concurrency_limit": 2,
  "retry_limit": 1,
  "timeout_seconds": 600
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "device_ids must not be empty"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 详情 | 说明 |
|---|---|---|
| `422` | `device_ids must not be empty` | 传入了空的设备 ID 列表 |
