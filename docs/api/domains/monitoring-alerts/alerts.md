# 告警事件、静默、维护窗口、告警规则与通知通道接口

本文件覆盖 `backend/api/alerts.py` 全部 51 个已挂载路由（告警查询/详情/活动/投递/关联/风暴、离线规则演练与健康评估、静默策略、维护窗口、告警规则 CRUD 与审批、邮件通知配置与 SMTP Profile 全生命周期、批量处置以及 Grafana 告警 Webhook 接入）。公共鉴权与错误响应格式见 [authentication.md](../../authentication.md) 与 [error-codes.md](../../error-codes.md)。

> **安全与审批约束**：
> - 所有 SMTP Profile 与主邮件通道读接口均**永不返回**密码原文或密文，仅返回 `has_password: boolean`；
> - 非 `Administrator` 角色（如 `Operator`）创建、修改、启停告警规则时，必须携带有效的 `approval_token` 与 `approval_code` 审批凭证；
> - 批量操作（`batch-resolve` / `batch-ack` / `batch-assign` / `rules/batch-toggle` / `rules/batch-delete`）单次最多 `200` 个 ID。

---

## 查询告警活动时间线（`GET /api/alerts/{alert_id}/activity`）

### 1. 接口描述
- **功能说明**：分页读取指定告警的状态流转、人工确认/解决等活动记录（按时间倒序）。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 校验告警可见性。
- **限额与约束**：`limit` 范围 `1..500`（默认 `100`），`offset >= 0`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/{alert_id}/activity`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alert_id` | Path | 是 | `string` | 告警 ID |
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `100`，范围 `1..500` |
| `offset` | Query | 否 | `integer` | 偏移量，默认 `0`，`>= 0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[], "alert_id": string, "limit": integer, "offset": integer}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/alt-01/activity?limit=50&offset=0" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/alt-01/activity", params={'limit': 50, 'offset': 0})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "act-01", "event_type": "ACKNOWLEDGED", "from_state": "open", "to_state": "acknowledged", "actor_id": "netops1", "metadata": {} }], "alert_id": "alt-01", "limit": 50, "offset": 0 }
```
- **失败响应示例（404）**：
```json
{ "detail": "Alert not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Alert not found` | 告警不存在或超出授权范围 |
| `503` | `Alert activity is unavailable` | 活动记录存储不可用 |

---

## 查询告警通知投递历史（`GET /api/alerts/{alert_id}/deliveries`）

### 1. 接口描述
- **功能说明**：获取指定告警向各通知通道投递的历史尝试记录及按通道汇总的最新状态。
- **鉴权与权限**：需要 `Viewer` 及以上角色，校验告警可见性。
- **限额与约束**：`limit` 范围 `1..500`（默认 `100`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/{alert_id}/deliveries`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alert_id` | Path | 是 | `string` | 告警 ID |
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `100`，范围 `1..500` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"alert_id": string, "items": object[], "summary": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/alt-01/deliveries" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/alt-01/deliveries")
print(resp.data)
```
- **成功响应示例**：
```json
{ "alert_id": "alt-01", "items": [], "summary": { "email": { "status": "succeeded", "event_kind": "active", "attempt_no": 1, "error_code": "", "recipient_count": 2 } } }
```
- **失败响应示例（404）**：
```json
{ "detail": "Alert not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Alert not found` | 告警不存在或越权 |
| `503` | `Delivery history is unavailable` | 投递历史表不可用 |

---

## 查询告警关联根因关系（`GET /api/alerts/{alert_id}/correlations`）

### 1. 接口描述
- **功能说明**：获取与指定告警关联的根因告警及置信度证据（自动过滤超出当前用户授权范围的根告警）。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`limit` 范围 `1..500`（默认 `100`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/{alert_id}/correlations`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alert_id` | Path | 是 | `string` | 告警 ID |
| `limit` | Query | 否 | `integer` | 返回上限，默认 `100`，范围 `1..500` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[], "alert_id": string}`（每项含 `root_alert_id`、`correlation_type`、`confidence`、`evidence`、`created_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/alt-01/correlations" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/alt-01/correlations")
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "cor-01", "alert_id": "alt-01", "root_alert_id": "alt-root-01", "correlation_type": "topology_downstream", "confidence": 0.92, "evidence": [] }], "alert_id": "alt-01" }
```
- **失败响应示例（404）**：
```json
{ "detail": "Alert not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Alert not found` | 告警不存在或越权 |
| `503` | `Alert correlations are unavailable` | 关联数据表不可用 |

---

## 查询告警风暴事件列表（`GET /api/alerts/storms`）

### 1. 接口描述
- **功能说明**：按租户与状态查询检测到的告警风暴聚合窗口。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`limit` 范围 `1..200`（默认 `50`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/storms`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 返回上限，默认 `50`，范围 `1..200` |
| `status` | Query | 否 | `string` | 风暴状态，默认 `open` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/storms?status=open&limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/storms", params={'status': 'open', 'limit': 20})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "stm-01", "fingerprint": "site-dc1:if_down", "alert_count": 32, "site_count": 1, "status": "open" }] }
```
- **失败响应示例（503）**：
```json
{ "detail": "Alert storms are unavailable" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `503` | `Alert storms are unavailable` | 告警风暴表不可用 |

---

## 离线演练告警规则状态机（`POST /api/alerts/dry-run`）

### 1. 接口描述
- **功能说明**：纯内存模拟一次告警状态机迁移（`OK` / `PENDING` / `FIRING` / 恢复计数器），零数据库写入、零外部调用。
- **鉴权与权限**：无显式 `require_role` 依赖（受平台全局认证中间件保护）。
- **限额与约束**：无副作用（`side_effects: []`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/dry-run`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `state` | Body | 否 | `string` | 当前状态，默认 `OK` |
| `breached` | Body | 否 | `boolean` | 本次采样是否越限，默认 `false` |
| `for_seconds` | Body | 否 | `integer` | 持续越限触发秒数，默认 `0` |
| `recovery_threshold` | Body | 否 | `integer` | 连续恢复次数阈值，默认 `1` |
| `recovery_seconds` | Body | 否 | `integer` | 持续恢复秒数，默认 `0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"state": string, "emit": boolean, "event": string \| null, "reason": string, "counters": {"breach_count": integer, "recovery_count": integer}, "side_effects": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/dry-run" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"state": "OK", "breached": true, "for_seconds": 0}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/alerts/dry-run", json_body={'state': 'OK', 'breached': True, 'for_seconds': 0})
print(resp.data)
```
- **成功响应示例**：
```json
{ "state": "FIRING", "emit": true, "event": "active", "reason": "threshold_breached", "counters": { "breach_count": 1, "recovery_count": 0 }, "side_effects": [] }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 离线批量分析告警抑制与关联（`POST /api/alerts/analyze-batch`）

### 1. 接口描述
- **功能说明**：对传入的告警数组与拓扑边执行纯内存依赖抑制、关联聚合及风暴检测（`external_calls: 0`）。
- **鉴权与权限**：无显式 `require_role` 依赖（受平台全局认证中间件保护）。
- **限额与约束**：`storm_threshold` 默认 `20`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/analyze-batch`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alerts` | Body | 否 | `object[]` | 待分析告警对象数组（默认 `[]`） |
| `edges` | Body | 否 | `object[]` | 拓扑依赖边数组（默认 `[]`） |
| `storm_threshold` | Body | 否 | `integer` | 风暴判定告警数量阈值，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"alerts": object[], "correlations": object[], "storm": object, "external_calls": 0}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/analyze-batch" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"alerts": [], "edges": [], "storm_threshold": 20}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/alerts/analyze-batch", json_body={'alerts': [], 'edges': [], 'storm_threshold': 20})
print(resp.data)
```
- **成功响应示例**：
```json
{ "alerts": [], "correlations": [], "storm": { "detected": false }, "external_calls": 0 }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 离线评估设备健康与 No-Data 状态（`POST /api/alerts/health/evaluate`）

### 1. 接口描述
- **功能说明**：根据传入的 ICMP/SNMP/SSH 探测标志和最后采样时间戳纯内存评估健康状态及是否触发 No-Data。
- **鉴权与权限**：无显式 `require_role` 依赖（受平台全局认证中间件保护）。
- **限额与约束**：`no_data_seconds` 默认 `300`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/health/evaluate`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `icmp` / `snmp` / `ssh` | Body | 否 | `boolean \| null` | 各协议可达性状态 |
| `last_sample_at` | Body | 否 | `string \| null` | 最近采样 ISO-8601 时间戳 |
| `no_data_seconds` | Body | 否 | `integer` | 判定 No-Data 的超时秒数，默认 `300` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"health": object, "no_data": object, "external_calls": 0}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/health/evaluate" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"icmp": true, "snmp": true, "ssh": false, "last_sample_at": "2026-12-29T06:00:00Z", "no_data_seconds": 300}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/alerts/health/evaluate",
    json_body={'icmp': True,
     'snmp': True,
     'ssh': False,
     'last_sample_at': '2026-12-29T06:00:00Z',
     'no_data_seconds': 300},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "health": { "status": "degraded" }, "no_data": { "is_no_data": false }, "external_calls": 0 }
```
- **失败响应示例（422）**：
```json
{ "detail": "last_sample_at must be an ISO timestamp" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `422` | `last_sample_at must be an ISO timestamp` | 时间戳格式非法 |

---

## 查询告警静默规则列表（`GET /api/alerts/silences`）

### 1. 接口描述
- **功能说明**：列出当前租户的告警静默规则，查询前会自动将已过期的 `active` 规则更新为 `expired`。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`limit` 范围 `1..500`（默认 `100`）；`status` 传 `all` 时返回全部状态。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/silences`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `status` | Query | 否 | `string` | 状态过滤：`active`（默认）/ `expired` / `all` |
| `limit` | Query | 否 | `integer` | 返回上限，默认 `100`，范围 `1..500` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`（含 `id`、`tenant_id`、`scope`、`reason`、`starts_at`、`ends_at`、`created_by`、`status`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/silences?status=active" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/silences", params={'status': 'active'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "silence_01", "scope": { "device_id": "dev-01" }, "reason": "Scheduled reboot", "status": "active" }] }
```
- **失败响应示例（503）**：
```json
{ "detail": "Alert silence storage is not available" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `503` | `Alert silence storage is not available` | 静默表不可用 |

---

## 创建告警静默规则（`POST /api/alerts/silences`）

### 1. 接口描述
- **功能说明**：在当前租户下创建一条定时告警静默规则。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：`reason` 与 `ends_at` 必选；`ends_at` 必须晚于 `starts_at`（省略 `starts_at` 时取当前 UTC 时间）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/silences`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `reason` | Body | 是 | `string` | 静默原因（去空白非空） |
| `ends_at` | Body | 是 | `string` | 结束时间（ISO-8601，须晚于 `starts_at`） |
| `starts_at` | Body | 否 | `string` | 开始时间（ISO-8601，默认当前 UTC 时间） |
| `scope` | Body | 否 | `object` | 静默匹配范围 JSON 对象（默认 `{}`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（新创建的静默规则对象）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/silences" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"reason": "Firmware upgrade", "scope": {"device_id": "dev-01"}, "ends_at": "2026-12-30T02:00:00Z"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/alerts/silences",
    json_body={'reason': 'Firmware upgrade', 'scope': {'device_id': 'dev-01'}, 'ends_at': '2026-12-30T02:00:00Z'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "silence_a1b2c3", "tenant_id": "tenant-default", "scope": { "device_id": "dev-01" }, "reason": "Firmware upgrade", "status": "active" }
```
- **失败响应示例（422）**：
```json
{ "detail": "ends_at must be later than starts_at" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `reason is required` / `ends_at is required` | 缺少必填字段 |
| `422` | `ends_at must be later than starts_at` | 起止时间非法 |
| `503` | `Alert silence storage is not available` | 静默表不可用 |

---

## 手动提前结束告警静默规则（`POST /api/alerts/silences/{silence_id}/expire`）

### 1. 接口描述
- **功能说明**：将处于 `active` 状态的告警静默规则立即置为 `expired`。
- **鉴权与权限**：需要 `Operator` 及以上角色（按租户隔离）。
- **限额与约束**：规则不存在或已过期时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/silences/{silence_id}/expire`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `silence_id` | Path | 是 | `string` | 静默规则 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "id": string, "status": "expired", "actor": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/silences/silence_a1b2c3/expire" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/alerts/silences/silence_a1b2c3/expire")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "id": "silence_a1b2c3", "status": "expired", "actor": "netops1" }
```
- **失败响应示例（404）**：
```json
{ "detail": "Active silence not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Active silence not found` | 活动静默规则不存在或不属于当前租户 |

---

## 获取告警统计汇总（`GET /api/alerts/summary`）

### 1. 接口描述
- **功能说明**：返回授权范围内（或指定站点）当前未恢复、各级严重度、已确认、已抑制、已指派、近 24 小时新增/恢复数量以及平均 MTTR/MTTA。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 及可选 `site_id` 校验作用域。
- **限额与约束**：MTTR/MTTA 仅基于最近 200 条样本计算。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/summary`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 站点 ID，默认 `all`（全部授权站点） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：含 `open_count`、`critical_open`、`major_open`、`warning_open`、`acknowledged_open`、`suppressed_open`、`assigned_open`、`alerts_24h`、`resolved_24h`（均为 `integer`）、`avg_mttr_minutes`、`avg_mtta_minutes`（均为 `number \| null`）、`scope`（`object`）、`as_of`（`string`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/summary?site_id=all" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/summary", params={'site_id': 'all'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "open_count": 5, "critical_open": 1, "major_open": 2, "warning_open": 2, "acknowledged_open": 1, "suppressed_open": 0, "assigned_open": 2, "alerts_24h": 14, "resolved_24h": 9, "avg_mttr_minutes": 18.4, "avg_mtta_minutes": 5.2, "scope": { "site_id": "all", "kind": "all_authorized_sites" }, "as_of": "2026-12-29T06:00:00+00:00" }
```
- **失败响应示例（403）**：
```json
{ "detail": "Site access denied" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `403` | 站点越权错误 | 指定了未授权的 `site_id` |

---

## 分页查询告警列表（`GET /api/alerts`）

### 1. 接口描述
- **功能说明**：多条件分页查询授权范围内的告警事件，同时返回各工作流状态计数 `status_counts` 以及可选的站点/处理人筛选项。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 与站点作用域过滤。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `status` | Query | 否 | `string` | `open`（默认）/ `unresolved` / `acknowledged` / `investigating` / `suppressed` / `resolved` / `all_active` / `all` |
| `severity` | Query | 否 | `string` | 严重度过滤，默认 `all` |
| `notification_status` | Query | 否 | `string` | `all`（默认）/ `queued` / `succeeded` / `retrying` / `failed` / `skipped` / `sending` |
| `search` | Query | 否 | `string` | 标题、消息、去重键、接口、主机名、IP 模糊检索 |
| `site` | Query | 否 | `string` | 站点名过滤，默认 `all` |
| `site_id` | Query | 否 | `string` | 站点 ID 过滤（优先于 `site`），默认 `all` |
| `assignee` | Query | 否 | `string` | 指派人过滤（`__unassigned__` 表示未指派），默认 `all` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `created_from` / `created_to` | Query | 否 | `string` | 创建时间下界/上界（ISO-8601） |
| `include_filters` | Query | 否 | `boolean` | 是否返回 `filters` 下拉集合，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[], "total": integer, "page": integer, "page_size": integer, "filters": {"sites": string[], "assignees": string[]}, "status_counts": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts?status=unresolved&severity=critical&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/alerts",
    params={'status': 'unresolved', 'severity': 'critical', 'page': 1, 'page_size': 20},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "alt-01", "severity": "critical", "title": "Interface Down", "workflow_status": "open", "metric_type": "interface_down", "collector_source": "snmp", "notification_status": "succeeded", "occurrence_count": 1, "is_open": true }], "total": 1, "page": 1, "page_size": 20, "filters": { "sites": ["dc-sh-01"], "assignees": ["netops1"] }, "status_counts": { "open": 1, "unresolved": 1, "all": 1 } }
```
- **失败响应示例（400）**：
```json
{ "detail": "Unsupported alert status" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `Unsupported alert status` / `Unsupported notification_status` | 非法状态或通知状态参数 |
| `403` | 站点越权错误 | `site_id` 未授权 |

---

## 分页查询告警维护窗口列表（`GET /api/alerts/maintenance-windows`）

### 1. 接口描述
- **功能说明**：分页查询当前用户可见范围内的告警维护窗口列表。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/maintenance-windows`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `status` | Query | 否 | `string` | 状态过滤，默认 `all` |
| `search` | Query | 否 | `string` | 搜索关键词，默认 `""` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含分页 `items: object[]`、`total`、`page`、`page_size`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/maintenance-windows?status=all&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/maintenance-windows", params={'status': 'all', 'page': 1, 'page_size': 20})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "mw-01", "name": "Core Upgrade", "starts_at": "2026-12-30T00:00:00Z", "ends_at": "2026-12-30T02:00:00Z" }], "total": 1, "page": 1, "page_size": 20 }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询维护窗口抑制的告警列表（`GET /api/alerts/maintenance-windows/{window_id}/suppressed-alerts`）

### 1. 接口描述
- **功能说明**：列出指定告警维护窗口命中的被抑制告警列表（按用户可见范围过滤）。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`limit` 范围 `1..200`（默认 `50`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/maintenance-windows/{window_id}/suppressed-alerts`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `window_id` | Path | 是 | `string` | 维护窗口 ID |
| `limit` | Query | 否 | `integer` | 返回上限，默认 `50`，范围 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含被抑制告警明细）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/maintenance-windows/mw-01/suppressed-alerts?limit=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/maintenance-windows/mw-01/suppressed-alerts", params={'limit': 50})
print(resp.data)
```
- **成功响应示例**：
```json
{ "window_id": "mw-01", "items": [] }
```
- **失败响应示例（404）**：
```json
{ "detail": "Maintenance window not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | 服务校验错误消息 | 维护窗口不存在 |

---

## 预览维护窗口匹配告警（`POST /api/alerts/maintenance-windows/preview`）

### 1. 接口描述
- **功能说明**：在创建维护窗口前，按给定匹配条件预览授权范围内将受影响的告警数量与样本。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：只读预检，不创建窗口。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/maintenance-windows/preview`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` / `reason` / `title_pattern` / `message_pattern` / `selection_mode` | Body | 否 | `string` | 名称、原因、正则/文本匹配模式与选择模式 |
| `target_ip` | Body | 否 | `string` | 目标单 IP |
| `target_ips` | Body | 否 | `string[]` | 目标 IP 列表 |
| `match_conditions` | Body | 否 | `object[]` | 组合匹配条件列表 |
| `starts_at` / `ends_at` | Body | 否 | `string` | 时间窗口起止 ISO-8601 字符串 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含匹配告警计数与预览列表）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/maintenance-windows/preview" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"target_ips": ["198.51.100.11"], "selection_mode": "resources"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/alerts/maintenance-windows/preview",
    json_body={'target_ips': ['198.51.100.11'], 'selection_mode': 'resources'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "match_count": 2, "items": [] }
```
- **失败响应示例（400）**：
```json
{ "detail": "Invalid match pattern" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | 服务校验错误消息 | 匹配条件或时间参数非法 |

---

## 创建告警维护窗口（`POST /api/alerts/maintenance-windows`）

### 1. 接口描述
- **功能说明**：创建告警维护窗口，若指定 `notify_user_ids` 则通知相关联系人，并记录 `ALERT_MAINTENANCE_CREATE` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：参数校验失败返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/maintenance-windows`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 维护窗口名称 |
| `starts_at` / `ends_at` | Body | 是 | `string` | 起止时间（ISO-8601） |
| `target_ip` | Body | 否 | `string` | 单目标 IP |
| `target_ips` | Body | 否 | `string[]` | 目标 IP 列表 |
| `selection_mode` | Body | 否 | `string` | 选择模式（默认 `resources`） |
| `match_conditions` | Body | 否 | `object[]` | 组合匹配条件 |
| `title_pattern` / `message_pattern` / `reason` | Body | 否 | `string` | 标题/消息匹配模式及原因 |
| `notify_user_ids` | Body | 否 | `string[]` | 待通知用户 ID 列表 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（创建的维护窗口完整记录）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/maintenance-windows" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "Core Upgrade", "target_ips": ["198.51.100.11"], "starts_at": "2026-12-30T00:00:00Z", "ends_at": "2026-12-30T02:00:00Z", "reason": "OS upgrade"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/alerts/maintenance-windows",
    json_body={'name': 'Core Upgrade',
     'target_ips': ['198.51.100.11'],
     'starts_at': '2026-12-30T00:00:00Z',
     'ends_at': '2026-12-30T02:00:00Z',
     'reason': 'OS upgrade'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "mw-01", "name": "Core Upgrade", "starts_at": "2026-12-30T00:00:00Z", "ends_at": "2026-12-30T02:00:00Z", "status": "scheduled" }
```
- **失败响应示例（400）**：
```json
{ "detail": "ends_at must be later than starts_at" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | 服务校验错误消息 | 必填字段缺失或时间/模式非法 |

---

## 取消告警维护窗口（`POST /api/alerts/maintenance-windows/{window_id}/cancel`）

### 1. 接口描述
- **功能说明**：取消指定的告警维护窗口，并写入 `ALERT_MAINTENANCE_CANCEL` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/maintenance-windows/{window_id}/cancel`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `window_id` | Path | 是 | `string` | 维护窗口 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/maintenance-windows/mw-01/cancel" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/alerts/maintenance-windows/mw-01/cancel")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true }
```
- **失败响应示例（404）**：
```json
{ "detail": "Maintenance window not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | 服务校验错误消息 | 维护窗口不存在 |

---

## 删除告警维护窗口（`DELETE /api/alerts/maintenance-windows/{window_id}`）

### 1. 接口描述
- **功能说明**：删除指定的告警维护窗口，并写入 `ALERT_MAINTENANCE_DELETE` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：审计操作人优先取当前会话用户。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/alerts/maintenance-windows/{window_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `window_id` | Path | 是 | `string` | 维护窗口 ID |
| `actor_username` | Query | 否 | `string` | 兼容保留参数，默认 `system`（实际审计记录当前登录用户） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/alerts/maintenance-windows/mw-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/alerts/maintenance-windows/mw-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true }
```
- **失败响应示例（404）**：
```json
{ "detail": "Maintenance window not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | 服务校验错误消息 | 维护窗口不存在 |

---

## 分页查询告警规则列表（`GET /api/alerts/rules`）

### 1. 接口描述
- **功能说明**：按关键词、启用状态、指标类型与分类分页查询当前租户的告警规则。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/rules`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `search` | Query | 否 | `string` | 关键词搜索，默认 `""` |
| `enabled` | Query | 否 | `string` | 启用筛选，默认 `all` |
| `metric_type` | Query | 否 | `string` | 指标类型筛选，默认 `all` |
| `category` | Query | 否 | `string` | 分类筛选，默认 `all` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含分页 `items: object[]`、`total`、`page`、`page_size`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/rules?enabled=all&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/rules", params={'enabled': 'all', 'page': 1, 'page_size': 20})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "rule-01", "name": "CPU High", "metric_type": "cpu", "threshold": 85, "severity": "major", "enabled": true }], "total": 1, "page": 1, "page_size": 20 }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询告警规则指标目录（`GET /api/alerts/rules/catalog`）

### 1. 接口描述
- **功能说明**：列出平台告警执行器支持的指标集合目录。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/rules/catalog`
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
curl -sS "https://<nexora-host>/api/alerts/rules/catalog" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/rules/catalog")
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "metric_type": "cpu", "label": "CPU 使用率" }] }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询告警规则可选通知组列表（`GET /api/alerts/rules/notification-groups`）

### 1. 接口描述
- **功能说明**：返回当前租户下可绑定至告警规则的用户通知组列表。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/rules/notification-groups`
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
curl -sS "https://<nexora-host>/api/alerts/rules/notification-groups" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/rules/notification-groups")
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "name": "netops-oncall", "member_count": 4 }] }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询告警规则作用范围目录（`GET /api/alerts/rules/scope-catalog`）

### 1. 接口描述
- **功能说明**：返回当前用户授权范围内可用于配置告警规则作用对象的站点、设备组与设备候选列表。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 过滤。
- **限额与约束**：`search` 最大 128 字符；`device_ids` 为逗号分隔字符串，最大 8192 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/rules/scope-catalog`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `search` | Query | 否 | `string \| null` | 关键词搜索（最大 128 字符） |
| `device_ids` | Query | 否 | `string \| null` | 逗号分隔的已选设备 ID 列表（最大 8192 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（站点、设备组及设备范围选项）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/rules/scope-catalog?search=core" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/rules/scope-catalog", params={'search': 'core'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "sites": [], "device_groups": [], "devices": [{ "id": "dev-01", "hostname": "core-sw01" }] }
```
- **失败响应示例（400）**：
```json
{ "detail": "Invalid scope catalog query" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | 服务校验错误消息 | 查询参数非法 |

---

## 查询 SMTP 邮件通道 Profile 列表（`GET /api/alerts/notification-channels/email/profiles`）

### 1. 接口描述
- **功能说明**：列出当前租户有效的 SMTP 邮件通道 Profile；若当前租户未覆盖则继承 `tenant-default` 共享配置（标注 `inherited: true` 且只读）。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：仅返回 `has_password` 布尔值，绝不返回密码。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/notification-channels/email/profiles`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`（每项含 `id`、`display_name`、`enabled`、`host`、`port`、`security`、`username`、`from_address`、`from_name`、`reply_to`、`connect_timeout_seconds`、`send_timeout_seconds`、`rate_limit_per_minute`、`has_password`、`configured`、`recipient_targets`、`inherited`、`legacy_primary`、`updated_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/notification-channels/email/profiles" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/notification-channels/email/profiles")
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "smtp_01", "display_name": "默认邮件通道", "enabled": true, "host": "smtp.example.invalid", "port": 587, "security": "starttls", "from_address": "alerts@example.invalid", "has_password": true, "configured": true, "recipient_targets": [], "inherited": false }] }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询邮件通知可选接收人（用户与组）（`GET /api/alerts/notification-channels/email/recipients`）

### 1. 接口描述
- **功能说明**：列出当前租户下活跃用户及用户组聚合统计，供配置 SMTP Profile 的 `recipient_targets`。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/notification-channels/email/recipients`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"groups": object[], "users": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/notification-channels/email/recipients" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/notification-channels/email/recipients")
print(resp.data)
```
- **成功响应示例**：
```json
{ "groups": [{ "name": "netops", "member_count": 2 }], "users": [{ "id": "u-01", "username": "admin", "display_name": "Admin", "email": "admin@example.invalid", "group_name": "netops" }] }
```
- **失败响应示例（403）**：
```json
{ "detail": "Insufficient permissions" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 SMTP 邮件通道 Profile（`POST /api/alerts/notification-channels/email/profiles`）

### 1. 接口描述
- **功能说明**：在当前租户新建 SMTP 邮件通道 Profile，口令经加密后存储，并写入 `ALERT_EMAIL_PROFILE_CREATE` 审计事件。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：`port` `1..65535`、`connect_timeout_seconds`/`send_timeout_seconds` `1..120`、`rate_limit_per_minute` `1..10000`；`security` 为 `ssl` / `starttls` / `none`；创建时至少包含 1 个有效 `recipient_targets`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/notification-channels/email/profiles`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `host` | Body | 是 | `string` | SMTP 服务器地址 |
| `from_address` | Body | 是 | `string` | 发件人邮箱地址 |
| `recipient_targets` | Body | 是 | `object[]` | 接收目标列表（至少 1 项），每项含 `kind`（`group` / `user`）及 `group_name` 或 `user_id` |
| `name` | Body | 否 | `string` | 唯一标识名（仅 `[A-Za-z0-9_.-]{1,80}`） |
| `display_name` | Body | 否 | `string` | 显示名称（最大 120 字符） |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `false` |
| `security` | Body | 否 | `string` | `starttls`（默认）/ `ssl` / `none` |
| `port` | Body | 否 | `integer` | 端口（`ssl` 默认 `465`，其余默认 `587`，范围 `1..65535`） |
| `username` / `password` | Body | 否 | `string` | SMTP 认证账号与口令（口令加密存储，不回显） |
| `from_name` / `reply_to` | Body | 否 | `string` | 发件人名称（默认 `Nexora`）与回复邮箱 |
| `connect_timeout_seconds` / `send_timeout_seconds` | Body | 否 | `integer` | 连接/发送超时秒数（默认 `10` / `20`，范围 `1..120`） |
| `rate_limit_per_minute` | Body | 否 | `integer` | 每分钟限流（默认 `60`，范围 `1..10000`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（脱敏后的 SMTP Profile 对象，不含密码）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/notification-channels/email/profiles" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"display_name": "值班邮件组", "host": "smtp.example.invalid", "port": 587, "security": "starttls", "from_address": "alerts@example.invalid", "recipient_targets": [{"kind": "group", "group_name": "netops"}], "enabled": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/alerts/notification-channels/email/profiles",
    json_body={'display_name': '值班邮件组',
     'host': 'smtp.example.invalid',
     'port': 587,
     'security': 'starttls',
     'from_address': 'alerts@example.invalid',
     'recipient_targets': [{'kind': 'group', 'group_name': 'netops'}],
     'enabled': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "smtp_a1b2c3", "display_name": "值班邮件组", "enabled": true, "has_password": false, "configured": true, "inherited": false }
```
- **失败响应示例（400）**：
```json
{ "detail": "recipient_targets must contain at least one target" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `SMTP host is required` / `security must be ssl, starttls, or none` / `from_address must be a valid email address` / `recipient_targets must contain at least one target` 等 | 字段格式或范围校验失败 |
| `500` | `SMTP password encryption is unavailable` | 凭据加密组件不可用 |

---

## 更新 SMTP 邮件通道 Profile（`PUT /api/alerts/notification-channels/email/profiles/{profile_id}`）

### 1. 接口描述
- **功能说明**：更新当前租户下指定的 SMTP Profile（继承自 `tenant-default` 的只读 Profile 禁止修改），支持 `clear_password: true` 清空已保存口令。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：参数校验规则与创建接口一致。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/alerts/notification-channels/email/profiles/{profile_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `profile_id` | Path | 是 | `string` | SMTP Profile ID |
| `clear_password` | Body | 否 | `boolean` | 为 `true` 且未传新 `password` 时清空已存口令 |
| `host` / `port` / `security` / `from_address` / `from_name` / `reply_to` / `username` / `password` / `display_name` / `enabled` / `recipient_targets` / 超时与限流字段 | Body | 否 | `object` | 缺省字段沿用当前 Profile 原值 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（更新后的脱敏 SMTP Profile）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/alerts/notification-channels/email/profiles/smtp_a1b2c3" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"host": "smtp.example.invalid", "from_address": "alerts@example.invalid", "rate_limit_per_minute": 30}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/alerts/notification-channels/email/profiles/smtp_a1b2c3",
    json_body={'host': 'smtp.example.invalid',
     'from_address': 'alerts@example.invalid',
     'rate_limit_per_minute': 30},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "smtp_a1b2c3", "rate_limit_per_minute": 30, "has_password": false, "configured": true }
```
- **失败响应示例（403）**：
```json
{ "detail": "Inherited SMTP profiles are read-only" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | SMTP 字段校验错误 | 参数格式或取值非法 |
| `403` | `Inherited SMTP profiles are read-only` | 尝试修改共享继承配置 |
| `404` | `SMTP profile not found` | Profile 不存在 |
| `500` | `SMTP password encryption is unavailable` | 加密服务不可用 |

---

## 启停 SMTP 邮件通道 Profile（`PATCH /api/alerts/notification-channels/email/profiles/{profile_id}/enabled`）

### 1. 接口描述
- **功能说明**：快捷切换指定租户 SMTP Profile 的启用状态，并写入 `ALERT_EMAIL_PROFILE_ENABLED` 审计事件。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：`enabled` 必须为布尔值。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/alerts/notification-channels/email/profiles/{profile_id}/enabled`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `profile_id` | Path | 是 | `string` | SMTP Profile ID |
| `enabled` | Body | 是 | `boolean` | 启用标志 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（更新后的脱敏 SMTP Profile）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/alerts/notification-channels/email/profiles/smtp_a1b2c3/enabled" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"enabled": false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/alerts/notification-channels/email/profiles/smtp_a1b2c3/enabled",
    json_body={'enabled': False},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "smtp_a1b2c3", "enabled": false }
```
- **失败响应示例（400）**：
```json
{ "detail": "enabled must be boolean" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `enabled must be boolean` | `enabled` 非布尔类型 |
| `403` | `Inherited SMTP profiles are read-only` | 共享继承配置只读 |
| `404` | `SMTP profile not found` | Profile 不存在 |

---

## 删除 SMTP 邮件通道 Profile（`DELETE /api/alerts/notification-channels/email/profiles/{profile_id}`）

### 1. 接口描述
- **功能说明**：删除当前租户的指定 SMTP Profile；若存在全局共享配置且删除后本租户已无配置，自动写入一条禁用的空 `primary` 覆盖记录以避免意外回退。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：禁止删除共享继承 Profile。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/alerts/notification-channels/email/profiles/{profile_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `profile_id` | Path | 是 | `string` | SMTP Profile ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"deleted": true, "id": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/alerts/notification-channels/email/profiles/smtp_a1b2c3" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/alerts/notification-channels/email/profiles/smtp_a1b2c3")
print(resp.data)
```
- **成功响应示例**：
```json
{ "deleted": true, "id": "smtp_a1b2c3" }
```
- **失败响应示例（403）**：
```json
{ "detail": "Inherited SMTP profiles are read-only" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `403` | `Inherited SMTP profiles are read-only` | 共享继承配置只读 |
| `404` | `SMTP profile not found` | Profile 不存在 |

---

## 测试 SMTP Profile 连接与认证（`POST /api/alerts/notification-channels/email/profiles/{profile_id}/test-connection`）

### 1. 接口描述
- **功能说明**：向指定 SMTP Profile 配置的服务器发起握手与登录认证测试，不发送测试邮件。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：上游 SMTP 失败返回 `502`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/notification-channels/email/profiles/{profile_id}/test-connection`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `profile_id` | Path | 是 | `string` | SMTP Profile ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "connected": boolean, "authenticated": boolean}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/notification-channels/email/profiles/smtp_a1b2c3/test-connection" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/alerts/notification-channels/email/profiles/smtp_a1b2c3/test-connection")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "connected": true, "authenticated": true }
```
- **失败响应示例（502）**：
```json
{ "detail": "smtp_auth_failed" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `SMTP profile not found` | Profile 不存在 |
| `502` | `smtp_provider_error` 或具体 SMTP 错误码 | 远端连接或认证失败 |

---

## 发送 SMTP Profile 测试邮件（`POST /api/alerts/notification-channels/email/profiles/{profile_id}/test`）

### 1. 接口描述
- **功能说明**：使用指定 SMTP Profile 发送一封测试邮件至指定 `recipient`（未传时回退至当前管理员邮箱）。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：`recipient` 必须为合法邮箱格式。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/notification-channels/email/profiles/{profile_id}/test`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `profile_id` | Path | 是 | `string` | SMTP Profile ID |
| `recipient` | Body | 否 | `string` | 测试收件邮箱（默认使用当前管理员账户邮箱） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "recipient_count": integer}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/notification-channels/email/profiles/smtp_a1b2c3/test" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"recipient": "ops@example.invalid"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/alerts/notification-channels/email/profiles/smtp_a1b2c3/test",
    json_body={'recipient': 'ops@example.invalid'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "recipient_count": 1 }
```
- **失败响应示例（400）**：
```json
{ "detail": "recipient must be a valid email address" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `recipient must be a valid email address` / `Administrator email is not configured` | 收件邮箱非法或管理员未配置邮箱 |
| `404` | `SMTP profile not found` | Profile 不存在 |
| `502` | `smtp_provider_error` 或具体错误码 | 邮件发送失败 |

---

## 查询告警通知通道概览（`GET /api/alerts/notification-channels`）

### 1. 接口描述
- **功能说明**：列出全部可用通知通道（个人设置、飞书、钉钉、企业微信、邮件、全局 Webhook）的配置/启用状态及脱敏的主 SMTP 配置。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：SMTP 口令仅以 `has_password` 布尔标志表示。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/notification-channels`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"channels": object[], "smtp": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/notification-channels" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/notification-channels")
print(resp.data)
```
- **成功响应示例**：
```json
{ "channels": [{ "id": "workspace", "label": "跟随个人设置", "configured": true, "enabled": true }, { "id": "email", "label": "邮件", "configured": true, "enabled": true }], "smtp": { "configured": true, "enabled": true, "host": "smtp.example.invalid", "has_password": true } }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 保存默认邮件通知通道配置（`PUT /api/alerts/notification-channels/email`）

### 1. 接口描述
- **功能说明**：创建或更新当前租户的 `primary` 默认 SMTP 邮件通道配置（兼容旧版单邮件通道接口）。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：校验规则同 SMTP Profile 创建（但允许空 `reply_to`）。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/alerts/notification-channels/email`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `host` | Body | 是 | `string` | SMTP 主机 |
| `from_address` | Body | 是 | `string` | 发件人邮箱 |
| `enabled` / `security` / `port` / `username` / `password` / `clear_password` / `from_name` / `reply_to` / `connect_timeout_seconds` / `send_timeout_seconds` / `rate_limit_per_minute` | Body | 否 | `object` | 字段约束同 `POST /api/alerts/notification-channels/email/profiles` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（脱敏 `_safe_smtp_config` 对象）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/alerts/notification-channels/email" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"enabled": true, "host": "smtp.example.invalid", "port": 587, "security": "starttls", "from_address": "alerts@example.invalid"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/alerts/notification-channels/email",
    json_body={'enabled': True,
     'host': 'smtp.example.invalid',
     'port': 587,
     'security': 'starttls',
     'from_address': 'alerts@example.invalid'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "configured": true, "enabled": true, "host": "smtp.example.invalid", "port": 587, "security": "starttls", "from_address": "alerts@example.invalid", "has_password": false }
```
- **失败响应示例（400）**：
```json
{ "detail": "SMTP host is required" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | SMTP 校验错误 | 参数格式或取值非法 |
| `500` | `SMTP password encryption is unavailable` | 加密服务不可用 |

---

## 清除默认邮件通知通道配置（`DELETE /api/alerts/notification-channels/email`）

### 1. 接口描述
- **功能说明**：将当前租户的 `primary` 邮件通道重置为空禁用覆盖记录。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/alerts/notification-channels/email`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（重置后的 `_safe_smtp_config`，`configured: false`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/alerts/notification-channels/email" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/alerts/notification-channels/email")
print(resp.data)
```
- **成功响应示例**：
```json
{ "configured": false, "enabled": false, "host": "", "port": 587, "has_password": false }
```
- **失败响应示例（403）**：
```json
{ "detail": "Insufficient permissions" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 测试默认邮件通道连接（`POST /api/alerts/notification-channels/email/test-connection`）

### 1. 接口描述
- **功能说明**：测试当前租户 `primary` SMTP 通道的连接与认证。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：未配置时返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/notification-channels/email/test-connection`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "connected": boolean, "authenticated": boolean}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/notification-channels/email/test-connection" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/alerts/notification-channels/email/test-connection")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "connected": true, "authenticated": true }
```
- **失败响应示例（400）**：
```json
{ "detail": "SMTP is not configured" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `SMTP is not configured` | 尚未配置默认 SMTP 通道 |
| `502` | `smtp_provider_error` 或具体错误码 | 连接或认证失败 |

---

## 发送默认邮件通道测试邮件（`POST /api/alerts/notification-channels/email/test`）

### 1. 接口描述
- **功能说明**：使用当前租户 `primary` SMTP 配置发送测试邮件至 `recipient` 或当前管理员邮箱。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/notification-channels/email/test`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `recipient` | Body | 否 | `string` | 测试收件邮箱（默认取当前登录管理员邮箱） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "recipient_count": integer}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/notification-channels/email/test" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"recipient": "ops@example.invalid"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/alerts/notification-channels/email/test",
    json_body={'recipient': 'ops@example.invalid'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "recipient_count": 1 }
```
- **失败响应示例（400）**：
```json
{ "detail": "SMTP is not configured" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `SMTP is not configured` | 尚未配置默认邮件通道 |
| `502` | `smtp_provider_error` 或具体错误码 | 邮件发送失败 |

---

## 创建告警规则（`POST /api/alerts/rules`）

### 1. 接口描述
- **功能说明**：在当前租户下创建一条新的告警规则，并记录 `ALERT_RULE_CREATE` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色；非 `Administrator` 角色必须提供有效 `approval_token` 与 `approval_code` 审批凭证。
- **限额与约束**：`metric_type` 必须在执行器支持列表中。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/rules`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 规则名称 |
| `metric_type` | Body | 是 | `string` | 告警指标类型 |
| `threshold` | Body | 是 | `number` | 触发阈值 |
| `severity` | Body | 否 | `string` | 严重度 |
| `enabled` | Body | 否 | `boolean` | 是否启用 |
| `for_duration_seconds` / `notification_repeat_window_seconds` | Body | 否 | `integer` | 持续触发秒数与重复通知窗口 |
| `aggregation_mode` / `scope_type` / `scope_value` / `scope_match_mode` | Body | 否 | `string` | 聚合与作用范围配置 |
| `notification_channels` / `notification_group_names` | Body | 否 | `string[]` | 通知通道与通知组列表 |
| `notify_on_active` / `notify_on_recovery` / `notify_on_reopen_after_maintenance` | Body | 否 | `boolean` | 各生命周期通知开关 |
| `approval_token` / `approval_code` | Body | 条件必选 | `string` | 非管理员角色必选审批凭证 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（创建的告警规则完整记录）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/rules" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "CPU High 85%", "metric_type": "cpu", "threshold": 85, "severity": "major", "enabled": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/alerts/rules",
    json_body={'name': 'CPU High 85%',
     'metric_type': 'cpu',
     'threshold': 85,
     'severity': 'major',
     'enabled': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "rule-01", "name": "CPU High 85%", "metric_type": "cpu", "threshold": 85, "severity": "major", "enabled": true }
```
- **失败响应示例（400）**：
```json
{ "detail": "此规则变更必须提供有效审批凭证" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `此规则变更必须提供有效审批凭证` / `{message, metric_type, supported_metric_types}` | 缺审批凭证或指标类型不支持 |
| `403` | 审批校验失败原因 | 审批码无效、不匹配或已消耗 |

---

## 获取告警规则预览汇总（`GET /api/alerts/rules/preview`）

### 1. 接口描述
- **功能说明**：获取当前告警规则评估引擎的预览信息。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/rules/preview`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（规则预览数据）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/rules/preview" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/rules/preview")
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [], "generated_at": "2026-12-29T06:00:00Z" }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询告警规则变更历史（`GET /api/alerts/rules/history`）

### 1. 接口描述
- **功能说明**：查询当前租户的告警规则历史变更记录，可选按 `rule_id` 筛选。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`limit` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/rules/history`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 返回上限，默认 `20`，范围 `1..100` |
| `rule_id` | Query | 否 | `string \| null` | 可选规则 ID 过滤 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/rules/history?rule_id=rule-01&limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/rules/history", params={'rule_id': 'rule-01', 'limit': 20})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "rule_id": "rule-01", "action": "UPDATE", "actor": "admin" }] }
```
- **失败响应示例（422）**：
```json
{ "detail": [{"loc": ["query", "limit"], "msg": "Input should be less than or equal to 100"}] }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新告警规则（`PUT /api/alerts/rules/{rule_id}`）

### 1. 接口描述
- **功能说明**：更新指定告警规则，并记录 `ALERT_RULE_UPDATE` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色；非 `Administrator` 需提供有效审批凭证。
- **限额与约束**：规则不存在返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/alerts/rules/{rule_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rule_id` | Path | 是 | `string` | 告警规则 ID |
| 规则字段与审批凭证 | Body | 否 | `object` | 字段同 `POST /api/alerts/rules` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（更新后的告警规则对象）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/alerts/rules/rule-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "CPU High 90%", "metric_type": "cpu", "threshold": 90, "severity": "critical"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/alerts/rules/rule-01",
    json_body={'name': 'CPU High 90%', 'metric_type': 'cpu', 'threshold': 90, 'severity': 'critical'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "rule-01", "name": "CPU High 90%", "threshold": 90, "severity": "critical" }
```
- **失败响应示例（404）**：
```json
{ "detail": "Alert rule not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | 审批缺失或指标不支持 | 缺审批凭证或参数非法 |
| `403` | 审批失败原因 | 审批无效/不匹配 |
| `404` | 服务校验错误消息 | 规则不存在 |

---

## 删除告警规则（`DELETE /api/alerts/rules/{rule_id}`）

### 1. 接口描述
- **功能说明**：删除指定告警规则，并记录 `ALERT_RULE_DELETE` 审计事件。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：支持通过 Query 参数传递 `approval_token` 与 `approval_code`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/alerts/rules/{rule_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rule_id` | Path | 是 | `string` | 告警规则 ID |
| `approval_token` | Query | 否 | `string \| null` | 可选审批令牌 |
| `approval_code` | Query | 否 | `string \| null` | 可选审批验证码 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/alerts/rules/rule-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/alerts/rules/rule-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true }
```
- **失败响应示例（404）**：
```json
{ "detail": "Alert rule not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | 服务校验错误消息 | 规则不存在 |

---

## 批量启停告警规则（`POST /api/alerts/rules/batch-toggle`）

### 1. 接口描述
- **功能说明**：批量启用或停用最多 200 条告警规则，启用时拒绝包含无执行器（`srv_%`）的规则，并记录审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色；非管理员须携带有效审批凭证。
- **限额与约束**：`rule_ids` 最多 200 条。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/rules/batch-toggle`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rule_ids` | Body | 是 | `string[]` | 目标规则 ID 列表（最多 `200` 条） |
| `enabled` | Body | 是 | `boolean` | 目标启用状态 |
| `approval_token` / `approval_code` | Body | 条件必选 | `string` | 非管理员必选审批凭证 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "updated_count": integer}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/rules/batch-toggle" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"rule_ids": ["rule-01", "rule-02"], "enabled": false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/alerts/rules/batch-toggle",
    json_body={'rule_ids': ['rule-01', 'rule-02'], 'enabled': False},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "updated_count": 2 }
```
- **失败响应示例（400）**：
```json
{ "detail": "Rules without an alert executor cannot be enabled: srv_http" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `enabled is required` / `rule_ids is required` / `Too many rule IDs (max 200)` / 无执行器规则限制 | 参数缺失、超限或包含不支持启用的 `srv_*` 规则 |
| `403` | 审批失败原因 | 非管理员审批凭证无效 |

---

## 批量删除告警规则（`POST /api/alerts/rules/batch-delete`）

### 1. 接口描述
- **功能说明**：批量删除当前租户下最多 200 条告警规则，并写入 `ALERT_RULE_DELETE` 审计日志。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：`rule_ids` 最多 200 条。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/rules/batch-delete`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rule_ids` | Body | 是 | `string[]` | 待删除规则 ID 列表（最多 `200` 条） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "deleted_count": integer}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/rules/batch-delete" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"rule_ids": ["rule-01", "rule-02"]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/alerts/rules/batch-delete", json_body={'rule_ids': ['rule-01', 'rule-02']})
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "deleted_count": 2 }
```
- **失败响应示例（400）**：
```json
{ "detail": "Too many rule IDs (max 200)" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `rule_ids is required` / `Too many rule IDs (max 200)` | 列表为空或超过 200 条 |

---

## 批量解决告警（`POST /api/alerts/batch-resolve`）

### 1. 接口描述
- **功能说明**：批量将未恢复的授权告警置为 `resolved`，可选统一写入备注并批量记录审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色；要求列表内全部告警均在用户可见范围内，否则整体返回 `404`。
- **限额与约束**：`alert_ids` 最多 200 条。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/batch-resolve`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alert_ids` | Body | 是 | `string[]` | 目标告警 ID 列表（最多 `200` 条） |
| `note` | Body | 否 | `string` | 统一解决备注（默认 `""`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "updated_count": integer}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/batch-resolve" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"alert_ids": ["alt-01", "alt-02"], "note": "已恢复"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/alerts/batch-resolve", json_body={'alert_ids': ['alt-01', 'alt-02'], 'note': '已恢复'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "updated_count": 2 }
```
- **失败响应示例（404）**：
```json
{ "detail": "Alert not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `alert_ids is required` / `Too many alert IDs (max 200)` | 列表为空或超限 |
| `404` | `Alert not found` | 存在不可见或不存在的告警 ID |

---

## 批量确认或调查告警（`POST /api/alerts/batch-ack`）

### 1. 接口描述
- **功能说明**：批量将未恢复且未抑制的告警状态更新为 `acknowledged` 或 `investigating`。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验全量告警可见性。
- **限额与约束**：`alert_ids` 最多 200 条。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/batch-ack`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alert_ids` | Body | 是 | `string[]` | 目标告警 ID 列表（最多 `200` 条） |
| `status` | Body | 否 | `string` | `acknowledged`（默认）或 `investigating` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "updated_count": integer}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/batch-ack" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"alert_ids": ["alt-01"], "status": "acknowledged"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/alerts/batch-ack", json_body={'alert_ids': ['alt-01'], 'status': 'acknowledged'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "updated_count": 1 }
```
- **失败响应示例（400）**：
```json
{ "detail": "Unsupported status" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `Unsupported status` / `alert_ids is required` / `Too many alert IDs (max 200)` | 非法状态或列表超限 |
| `404` | `Alert not found` | 存在不可见或不存在的告警 |

---

## 批量指派告警处理人（`POST /api/alerts/batch-assign`）

### 1. 接口描述
- **功能说明**：批量将最多 200 条授权告警指派给当前租户内某位活跃用户，并写入审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：`assignee` 必须是当前租户 `status='active'` 的用户。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/batch-assign`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alert_ids` | Body | 是 | `string[]` | 目标告警 ID 列表（最多 `200` 条） |
| `assignee` | Body | 是 | `string` | 目标处理人用户名（须为活跃租户用户） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true, "updated_count": integer}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/batch-assign" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"alert_ids": ["alt-01", "alt-02"], "assignee": "netops1"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/alerts/batch-assign",
    json_body={'alert_ids': ['alt-01', 'alt-02'], 'assignee': 'netops1'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "updated_count": 2 }
```
- **失败响应示例（400）**：
```json
{ "detail": "Assignee is not an active user in this tenant" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `assignee is required` / `Assignee is not an active user in this tenant` / `alert_ids` 错误 | 指派人缺失/非活跃或列表非法 |
| `404` | `Alert not found` | 存在不可见告警 |

---

## 获取单条告警详情（`GET /api/alerts/{alert_id}`）

### 1. 接口描述
- **功能说明**：获取指定告警完整字段、同 `dedupe_key` 最近 30 条历史触发时间线以及通知投递记录。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 校验可见性。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/alerts/{alert_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alert_id` | Path | 是 | `string` | 告警 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"item": object, "timeline": object[], "deliveries": {"items": object[], "summary": object}}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/alerts/alt-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/alerts/alt-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "item": { "id": "alt-01", "severity": "critical", "title": "Interface Down", "workflow_status": "open", "is_open": true }, "timeline": [], "deliveries": { "items": [], "summary": {} } }
```
- **失败响应示例（404）**：
```json
{ "detail": "Alert not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Alert not found` | 告警不存在或越权 |

---

## 解决单条告警（`POST /api/alerts/{alert_id}/resolve`）

### 1. 接口描述
- **功能说明**：手动解决指定告警并写入活动时间线与审计日志；若告警已处于解决态则返回 `already_resolved: true`（幂等）。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：行锁（`FOR UPDATE`）防止并发冲突。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/{alert_id}/resolve`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alert_id` | Path | 是 | `string` | 告警 ID |
| `note` | Body | 否 | `string` | 解决备注（默认 `""`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true}`（已解决过时附带 `"already_resolved": true`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/alt-01/resolve" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"note": "已更换光模块恢复"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/alerts/alt-01/resolve", json_body={'note': '已更换光模块恢复'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true }
```
- **失败响应示例（404）**：
```json
{ "detail": "Alert not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Alert not found` | 告警不存在或越权 |

---

## 确认或转入调查单条告警（`POST /api/alerts/{alert_id}/ack`）

### 1. 接口描述
- **功能说明**：将未恢复且未抑制的告警标记为 `acknowledged` 或 `investigating`，并写入活动记录与审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：已解决或被抑制的告警不可确认（`400`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/{alert_id}/ack`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alert_id` | Path | 是 | `string` | 告警 ID |
| `status` | Body | 否 | `string` | `acknowledged`（默认）或 `investigating` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/alt-01/ack" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"status": "investigating"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/alerts/alt-01/ack", json_body={'status': 'investigating'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true }
```
- **失败响应示例（400）**：
```json
{ "detail": "Resolved or suppressed alerts cannot be acknowledged" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `Unsupported status` / `Resolved or suppressed alerts cannot be acknowledged` | 非法目标状态或告警不可确认 |
| `404` | `Alert not found` | 告警不存在或越权 |

---

## 指派单条告警处理人（`POST /api/alerts/{alert_id}/assign`）

### 1. 接口描述
- **功能说明**：将指定告警指派给当前租户内一名活跃用户并写入审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：`assignee` 必选且为活跃租户用户。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/{alert_id}/assign`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alert_id` | Path | 是 | `string` | 告警 ID |
| `assignee` | Body | 是 | `string` | 目标处理人用户名 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/alt-01/assign" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"assignee": "netops1"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/alerts/alt-01/assign", json_body={'assignee': 'netops1'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true }
```
- **失败响应示例（400）**：
```json
{ "detail": "Assignee is not an active user in this tenant" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `400` | `assignee is required` / `Assignee is not an active user in this tenant` | 缺失或非活跃用户 |
| `404` | `Alert not found` | 告警不存在或越权 |

---

## 更新单条告警备注（`POST /api/alerts/{alert_id}/note`）

### 1. 接口描述
- **功能说明**：覆写指定告警的处理备注并写入 `ALERT_NOTE` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/{alert_id}/note`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alert_id` | Path | 是 | `string` | 告警 ID |
| `note` | Body | 否 | `string` | 备注内容（默认 `""`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"success": true}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/alt-01/note" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"note": "正在联系 IDC 现场排查"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/alerts/alt-01/note", json_body={'note': '正在联系 IDC 现场排查'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true }
```
- **失败响应示例（404）**：
```json
{ "detail": "Alert not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Alert not found` | 告警不存在或越权 |

---

## 接收 Grafana 告警 Webhook（`POST /api/alerts/webhook/grafana`）

### 1. 接口描述
- **功能说明**：接收 Grafana Alerting 批量或单条 Webhook 载荷，按 `fingerprint`（或 `alertname|object|ip`）生成去重键并关联本地设备，自动创建/更新/恢复 `alert_events`、记录活动时间线并将通知任务入队（`workspace` 及可选 `grafana_feishu`）。
- **鉴权与权限**：无显式 `require_role` 依赖（供 Grafana 告警回调使用，部署时须受网络边界或网关鉴权保护）。
- **限额与约束**：服务端按每批 500 条分批事务入库。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/alerts/webhook/grafana`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alerts` | Body | 否 | `object[]` | Grafana 标准告警数组（每项含 `status`、`fingerprint`、`labels`、`annotations`、`startsAt`） |
| `status` / `title` / `ruleName` | Body | 否 | `string` | 单条告警兼容字段 |
| `commonLabels` / `commonAnnotations` | Body | 否 | `object` | 公共标签与注解回退对象 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"status": "ok", "received_count": integer, "processed": object[]}`（每项含 `title`、`dedupe_key`、`status`、`alert_id`、`queued_channels`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/alerts/webhook/grafana" \
  -H "Content-Type: application/json" \
  -d '{
    "status": "firing",
    "alerts": [
      {
        "status": "firing",
        "fingerprint": "abc123def456",
        "labels": { "alertname": "HighLatency", "severity": "critical", "instance": "198.51.100.11:9100" },
        "annotations": { "summary": "核心链路时延过高", "description": "RTT > 80ms" },
        "startsAt": "2026-12-29T06:00:00Z"
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.post(
    "/api/alerts/webhook/grafana",
    json_body={'status': 'firing',
     'alerts': [{'status': 'firing',
                 'fingerprint': 'abc123def456',
                 'labels': {'alertname': 'HighLatency',
                            'severity': 'critical',
                            'instance': '198.51.100.11:9100'},
                 'annotations': {'summary': '核心链路时延过高', 'description': 'RTT > 80ms'},
                 'startsAt': '2026-12-29T06:00:00Z'}]},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "status": "ok", "received_count": 1, "processed": [{ "title": "核心链路时延过高", "dedupe_key": "grafana:...", "status": "active", "alert_id": "alt-01", "queued_channels": ["workspace"] }] }
```
- **失败响应示例（500）**：
```json
{ "detail": "Internal server error" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。
