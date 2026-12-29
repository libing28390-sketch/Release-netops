# 流式遥测（Telemetry）与监控存储保护接口

本文件覆盖 PostgreSQL 控制面驱动的流式遥测管理接口（`backend/api/telemetry.py`，24 个接口）及 VictoriaMetrics 磁盘空间安全阈值保护接口（`backend/api/monitoring_storage.py`，2 个接口），共 26 个接口。公共鉴权与错误响应约定参见 [authentication.md](../../authentication.md) 与 [error-codes.md](../../error-codes.md)。

> **安全与凭据红线**：Telemetry 全部接口均仅接受密钥库引用（`credential_id`、`ca_certificate_ref`、`client_certificate_ref`、`encrypted_private_key_ref`），拒绝在请求体中直接提交 PEM 私钥内容（包含 `-----BEGIN` 时校验失败），且所有响应不返回明文凭据。Telemetry 业务异常统一以 `{"detail": {"code": "<CODE>", "message": "<MESSAGE>"}}` 形式返回。

---

## 查询 Telemetry 协议画像列表（`GET /api/monitoring/telemetry/profiles`）

### 1. 接口描述
- **功能说明**：查询平台内置及支持的 Telemetry 协议画像列表（厂商、平台、型号/版本范围、编码与最小采样间隔等）。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：只读列表，无分页参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/telemetry/profiles`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `items: object[]`，每项对应 `TelemetryProtocolProfileRead`，包含 `id`、`profile_key`、`vendor`、`platform`、`model_scope`、`version_scope`、`adapter_key`、`encoding`、`auth_mode`、`required_proto_version`、`min_interval_seconds`（`integer \| null`）、`official_sources`（`string[]`）、`support_status`（`DOCUMENTED` / `SAMPLE_VERIFIED` / `DEVICE_VERIFIED` / `UNSUPPORTED` / `UNKNOWN`）、`is_system`（`boolean`）、`created_at`、`updated_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/telemetry/profiles" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/telemetry/profiles")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "prof-cisco-gnmi",
      "profile_key": "cisco_nxos_gnmi",
      "vendor": "cisco",
      "platform": "cisco_nxos",
      "adapter_key": "gnmi",
      "encoding": "proto",
      "min_interval_seconds": 10,
      "support_status": "DOCUMENTED",
      "is_system": true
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

## 查询 Telemetry 采集器列表（`GET /api/monitoring/telemetry/collectors`）

### 1. 接口描述
- **功能说明**：列出当前用户授权范围内可用于 Telemetry 接收的采集器及其端到端接收端点配置状态。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：仅返回非敏感配置摘要与端点可达状态。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/telemetry/collectors`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `items: object[]`，包含采集器 ID、类型、端点地址/端口与就绪状态等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/telemetry/collectors" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/telemetry/collectors")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "collector-local",
      "name": "Local Telemetry Receiver",
      "enabled": true,
      "endpoint_ready": true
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

## 校验 Telemetry 采集器接收端点（`POST /api/monitoring/telemetry/collectors/{collector_id}/endpoint/validate`）

### 1. 接口描述
- **功能说明**：校验指定 Telemetry 采集器由环境变量驱动的 gRPC 绑定与设备可达目标地址配置；API 调用不会修改宿主机 `.env` 文件。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：当前版本仅支持本地专用 Telemetry 接收器。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/telemetry/collectors/{collector_id}/endpoint/validate`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Path | 是 | `string` | Telemetry 采集器 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含校验结论、绑定/目标地址配置状态及告警项）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/telemetry/collectors/collector-local/endpoint/validate" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/telemetry/collectors/collector-local/endpoint/validate")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "collector_id": "collector-local",
  "valid": true,
  "target_address": "198.51.100.10:57500"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "TELEMETRY_COLLECTOR_ENDPOINT_UNCONFIGURED",
    "message": "Bind gRPC to a device-reachable interface or 0.0.0.0, publish/map that port, and set a reachable TELEMETRY_DEVICE_TARGET_ADDRESS plus TELEMETRY_GRPC_BIND_PORT before enabling Telemetry"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `TELEMETRY_COLLECTOR_NOT_FOUND` | 指定采集器不存在 |
| `409` | `TELEMETRY_COLLECTOR_UNAVAILABLE` | 非本地接收器或采集器已禁用 |
| `409` | `TELEMETRY_COLLECTOR_ENDPOINT_UNCONFIGURED` | 缺少可达 gRPC 绑定或目标地址/端口配置 |

---

## 查询 Telemetry 订阅模板列表（`GET /api/monitoring/telemetry/templates`）

### 1. 接口描述
- **功能说明**：分页查询当前租户下的 Telemetry 订阅模板版本列表。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `50`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/telemetry/templates`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `50`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含分页元信息及 `items: object[]`，每项包含 `id`、`tenant_id`、`profile_id`、`template_key`、`version`、`metric_mappings`、`estimated_series`、`default_interval_seconds`、`status`、`created_at`、`updated_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/telemetry/templates?page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/telemetry/templates", params={'page': 1, 'page_size': 20})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "tpl-01",
      "profile_id": "prof-cisco-gnmi",
      "template_key": "if_counters",
      "version": 1,
      "default_interval_seconds": 30,
      "status": "PUBLISHED"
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
  "detail": [{"loc": ["query", "page_size"], "msg": "Input should be less than or equal to 100"}]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 Telemetry 订阅模板（`POST /api/monitoring/telemetry/templates`）

### 1. 接口描述
- **功能说明**：基于指定协议画像创建一个带版本号的 Telemetry 订阅模板（通常以 `DRAFT` 状态创建，经发布后方可分配给订阅）。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：请求体开启 `extra="forbid"`；`metric_mappings` 内 `metric_key` 不得重复。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/telemetry/templates`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `profile_id` | Body | 是 | `string` | 协议画像 ID（最小长度 `1`） |
| `template_key` | Body | 是 | `string` | 模板标识键（长度 `1..160`） |
| `version` | Body | 是 | `integer` | 模板版本号（严格整数 `> 0`） |
| `metric_mappings` | Body | 否 | `object[]` | 指标映射数组（默认 `[]`），元素含 `metric_key`、`source_path`、`source_field`、`value_type`（`counter` / `gauge` / `state` / `untyped`）、`unit`、`counter_bits`（`integer \| null`，`1..64`）、`transform`、`primary_key_mapping`（`object`）、`min_interval_seconds`（`integer \| null`）、`source_timestamp_semantics`（`sample` / `collection` / `unknown`）、`support_status`、`evidence`（`string[]`） |
| `estimated_series` | Body | 否 | `integer` | 预估时间序列数，默认 `0`，`>= 0` |
| `default_interval_seconds` | Body | 是 | `integer` | 默认推送间隔秒数（严格整数 `> 0`） |
| `status` | Body | 否 | `string` | 初始状态：`DRAFT`（默认）/ `PUBLISHED` / `RETIRED` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（`TelemetrySubscriptionTemplateRead` 对象）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/telemetry/templates" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "profile_id": "prof-cisco-gnmi",
    "template_key": "if_counters",
    "version": 1,
    "default_interval_seconds": 30,
    "estimated_series": 120,
    "metric_mappings": [
      {
        "metric_key": "interface_rx_bytes",
        "source_path": "/interfaces/interface/state/counters",
        "source_field": "in-octets",
        "value_type": "counter",
        "counter_bits": 64,
        "support_status": "DOCUMENTED",
        "evidence": ["vendor-doc-v1"]
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/telemetry/templates",
    json_body={'profile_id': 'prof-cisco-gnmi',
     'template_key': 'if_counters',
     'version': 1,
     'default_interval_seconds': 30,
     'estimated_series': 120,
     'metric_mappings': [{'metric_key': 'interface_rx_bytes',
                          'source_path': '/interfaces/interface/state/counters',
                          'source_field': 'in-octets',
                          'value_type': 'counter',
                          'counter_bits': 64,
                          'support_status': 'DOCUMENTED',
                          'evidence': ['vendor-doc-v1']}]},
)
print(resp.data)
```
- **成功响应示例（201）**：
```json
{
  "id": "tpl-01",
  "tenant_id": "tenant-default",
  "profile_id": "prof-cisco-gnmi",
  "template_key": "if_counters",
  "version": 1,
  "estimated_series": 120,
  "default_interval_seconds": 30,
  "status": "DRAFT"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "TELEMETRY_TEMPLATE_CONFLICT",
    "message": "Template key and version already exist"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` / `422` | `TELEMETRY_TEMPLATE_INVALID` | 指标映射格式非法、数量超限或 `metric_key` 重复 |
| `404` | `TELEMETRY_PROFILE_UNSUPPORTED` | 协议画像不存在或不支持 |
| `409` | `TELEMETRY_TEMPLATE_CONFLICT` | 同 `template_key` 与 `version` 已存在 |

---

## 获取 Telemetry 订阅模板详情（`GET /api/monitoring/telemetry/templates/{template_id}`）

### 1. 接口描述
- **功能说明**：按模板 ID 获取单个 Telemetry 订阅模板及其全部指标映射详情。
- **鉴权与权限**：需要 `Viewer` 及以上角色（按租户隔离）。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/telemetry/templates/{template_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | Telemetry 订阅模板 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（`TelemetrySubscriptionTemplateRead`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/telemetry/templates/tpl-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/telemetry/templates/tpl-01")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "tpl-01",
  "profile_id": "prof-cisco-gnmi",
  "template_key": "if_counters",
  "version": 1,
  "status": "DRAFT",
  "default_interval_seconds": 30,
  "metric_mappings": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "TELEMETRY_TEMPLATE_NOT_FOUND",
    "message": "Telemetry template not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `TELEMETRY_TEMPLATE_NOT_FOUND` | 模板不存在或不属于当前租户 |

---

## 更新 Telemetry 订阅模板草稿（`PATCH /api/monitoring/telemetry/templates/{template_id}`）

### 1. 接口描述
- **功能说明**：局部更新处于 `DRAFT` 状态的 Telemetry 订阅模板；已发布（`PUBLISHED`）版本不可变，必须创建新版本。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：请求体开启 `extra="forbid"`；禁止通过该接口直接将状态改为 `PUBLISHED`（请使用发布接口）。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/monitoring/telemetry/templates/{template_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | Telemetry 订阅模板 ID |
| `metric_mappings` | Body | 否 | `object[] \| null` | 替换指标映射列表（`metric_key` 不可重复） |
| `estimated_series` | Body | 否 | `integer \| null` | 预估时间序列数（`>= 0`） |
| `default_interval_seconds` | Body | 否 | `integer \| null` | 默认推送间隔秒数（`> 0`） |
| `status` | Body | 否 | `string \| null` | 模板状态（`DRAFT` / `PUBLISHED` / `RETIRED`，但发布需走 `/publish`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（更新后的 `TelemetrySubscriptionTemplateRead`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/monitoring/telemetry/templates/tpl-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"default_interval_seconds": 60, "estimated_series": 150}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/monitoring/telemetry/templates/tpl-01",
    json_body={'default_interval_seconds': 60, 'estimated_series': 150},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "tpl-01",
  "default_interval_seconds": 60,
  "estimated_series": 150,
  "status": "DRAFT"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "TELEMETRY_TEMPLATE_IMMUTABLE",
    "message": "Published template versions are immutable"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` / `422` | `TELEMETRY_TEMPLATE_INVALID` | 指标映射或间隔/序列估算非法 |
| `404` | `TELEMETRY_TEMPLATE_NOT_FOUND` | 模板不存在 |
| `409` | `TELEMETRY_TEMPLATE_IMMUTABLE` | 已发布版本不可修改，或尝试跳过 `/publish` 直接发布 |

---

## 发布 Telemetry 订阅模板（`POST /api/monitoring/telemetry/templates/{template_id}/publish`）

### 1. 接口描述
- **功能说明**：校验并发布处于 `DRAFT` 状态的 Telemetry 订阅模板，使其可被设备订阅引用。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：模板至少需包含 1 条指标映射，且每条映射必须具备证据与已文档化的支持状态。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/telemetry/templates/{template_id}/publish`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 待发布的模板 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（发布后的 `TelemetrySubscriptionTemplateRead`，`status` 为 `PUBLISHED`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/telemetry/templates/tpl-01/publish" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/telemetry/templates/tpl-01/publish")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "tpl-01",
  "template_key": "if_counters",
  "version": 1,
  "status": "PUBLISHED"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "TELEMETRY_TEMPLATE_IMMUTABLE",
    "message": "Only a draft template can be published"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` / `422` | `TELEMETRY_TEMPLATE_INVALID` | 模板缺少指标映射 |
| `400` / `422` | `TELEMETRY_PATH_UNVERIFIED` | 存在缺少证据或未文档化支持状态的指标映射 |
| `404` | `TELEMETRY_TEMPLATE_NOT_FOUND` | 模板不存在 |
| `409` | `TELEMETRY_TEMPLATE_IMMUTABLE` | 非 `DRAFT` 模板不可重复发布 |

---

## 查询 Telemetry TLS 配置列表（`GET /api/monitoring/telemetry/tls-profiles`）

### 1. 接口描述
- **功能说明**：查询当前租户下的 Telemetry TLS 认证配置摘要列表（仅含指纹、有效期与状态，不暴露私钥或证书引用详情）。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：只读列表。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/telemetry/tls-profiles`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `items: object[]`，每项为 `TelemetryTLSProfileRead`：`id`、`tenant_id`、`name`、`fingerprint`、`valid_from`（`string \| null`）、`valid_until`（`string \| null`）、`version`（`integer`）、`status`（`ACTIVE` / `ROTATION_PENDING` / `EXPIRED` / `REVOKED`）、`created_at`、`updated_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/telemetry/tls-profiles" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/telemetry/tls-profiles")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "tls-01",
      "tenant_id": "tenant-default",
      "name": "dc1-gnmi-mtls",
      "fingerprint": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
      "version": 1,
      "status": "ACTIVE"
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

## 创建 Telemetry TLS 配置（`POST /api/monitoring/telemetry/tls-profiles`）

### 1. 接口描述
- **功能说明**：创建一条 Telemetry TLS 认证配置，通过密钥库引用关联 CA 证书、客户端证书和私钥，并记录 64 位 SHA-256 证书指纹。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：`encrypted_private_key_ref` 禁止包含 `-----BEGIN` PEM 明文内容；`extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/telemetry/tls-profiles`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | TLS 配置名称（去首尾空白非空，长度 `1..160`） |
| `ca_certificate_ref` | Body | 否 | `string` | CA 证书密钥库引用（默认 `""`） |
| `client_certificate_ref` | Body | 否 | `string` | 客户端证书密钥库引用（默认 `""`） |
| `encrypted_private_key_ref` | Body | 否 | `string` | 加密私钥密钥库引用（禁止 PEM 原文，默认 `""`） |
| `fingerprint` | Body | 否 | `string` | 客户端证书 64 位 SHA-256 十六进制指纹（默认 `""`） |
| `valid_from` | Body | 否 | `string \| null` | 生效时间（ISO-8601） |
| `valid_until` | Body | 否 | `string \| null` | 失效时间（ISO-8601） |
| `version` | Body | 否 | `integer` | 配置版本，默认 `1`，`> 0` |
| `status` | Body | 否 | `string` | 状态：`ACTIVE`（默认）/ `ROTATION_PENDING` / `EXPIRED` / `REVOKED` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（`TelemetryTLSProfileRead`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/telemetry/tls-profiles" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "dc1-gnmi-mtls",
    "ca_certificate_ref": "vault://pki/dc1-ca",
    "client_certificate_ref": "vault://pki/dc1-client",
    "encrypted_private_key_ref": "vault://pki/dc1-client-key",
    "fingerprint": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/telemetry/tls-profiles",
    json_body={'name': 'dc1-gnmi-mtls',
     'ca_certificate_ref': 'vault://pki/dc1-ca',
     'client_certificate_ref': 'vault://pki/dc1-client',
     'encrypted_private_key_ref': 'vault://pki/dc1-client-key',
     'fingerprint': '0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef'},
)
print(resp.data)
```
- **成功响应示例（201）**：
```json
{
  "id": "tls-01",
  "tenant_id": "tenant-default",
  "name": "dc1-gnmi-mtls",
  "fingerprint": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "version": 1,
  "status": "ACTIVE"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "TELEMETRY_TLS_INVALID",
    "message": "Client certificate fingerprint must be a 64-character SHA-256 value"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` / `422` | `TELEMETRY_TLS_INVALID` | 证书引用不合法、包含私钥原文或指纹非 64 位 SHA-256 |

---

## 获取设备 Telemetry 配置（`GET /api/monitoring/telemetry/devices/{device_id}/config`）

### 1. 接口描述
- **功能说明**：获取指定设备的 Telemetry 接入配置、协议画像匹配结果及乐观锁版本号（`revision`）。
- **鉴权与权限**：需要 `Viewer` 及以上角色，并受设备资产范围隔离。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/telemetry/devices/{device_id}/config`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（`TelemetryDeviceConfigRead` 或未配置状态对象，含 `id`、`asset_id`、`device_id`、`collector_id`、`profile_id`、`device_source_address`（`string \| null`）、`credential_id`（`string \| null`）、`tls_profile_id`（`string \| null`）、`allowed_sources`（`string[]`）、`enabled`（`boolean`）、`revision`（`integer`）、`profile_match_state`（`MATCHED` / `IDENTIFICATION_PENDING` / `MISMATCH` / `null`）、`profile_match_fields`（`string[]`）、`version_confirmation_required`（`boolean`）、`profile_match_message`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/telemetry/devices/dev-01/config" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/telemetry/devices/dev-01/config")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "tcfg-01",
  "device_id": "dev-01",
  "collector_id": "collector-local",
  "profile_id": "prof-cisco-gnmi",
  "device_source_address": "198.51.100.21",
  "allowed_sources": ["198.51.100.21"],
  "enabled": true,
  "revision": 2,
  "profile_match_state": "MATCHED"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "TELEMETRY_DEVICE_NOT_FOUND",
    "message": "Device not found in the permitted asset scope"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `TELEMETRY_DEVICE_NOT_FOUND` | 设备不存在或不在当前用户授权范围内 |

---

## 创建或更新设备 Telemetry 配置（`PUT /api/monitoring/telemetry/devices/{device_id}/config`）

### 1. 接口描述
- **功能说明**：保存设备级 Telemetry 接入配置（使用 `revision` 乐观锁防并发覆盖）；若返回包含 `publish_job`，将在后台异步执行配置下发任务。
- **鉴权与权限**：需要 `Operator` 及以上角色，并受设备资产范围约束。
- **限额与约束**：新建配置必须从 `revision=1` 开始；`allowed_sources` 最多 32 个合法 IP；`extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/monitoring/telemetry/devices/{device_id}/config`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `profile_id` | Body | 是 | `string` | 协议画像 ID（最小长度 `1`） |
| `collector_id` | Body | 是 | `string` | Telemetry 采集器 ID（最小长度 `1`） |
| `device_source_address` | Body | 否 | `string \| null` | 设备流期望源 IP（NAT 场景可与 `allowed_sources` 不同） |
| `credential_id` | Body | 否 | `string \| null` | 认证凭据引用 ID |
| `tls_profile_id` | Body | 否 | `string \| null` | TLS 配置 ID |
| `allowed_sources` | Body | 否 | `string[]` | 接收器侧源 IP 白名单（默认 `[]`，最多 32 个 IP） |
| `enabled` | Body | 否 | `boolean` | 是否启用设备 Telemetry，默认 `false` |
| `revision` | Body | 否 | `integer` | 乐观锁修订号，默认 `1`，`> 0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（包含保存后的设备配置及可选的异步 `publish_job` 对象）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/monitoring/telemetry/devices/dev-01/config" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "profile_id": "prof-cisco-gnmi",
    "collector_id": "collector-local",
    "device_source_address": "198.51.100.21",
    "tls_profile_id": "tls-01",
    "allowed_sources": ["198.51.100.21"],
    "enabled": true,
    "revision": 1
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/monitoring/telemetry/devices/dev-01/config",
    json_body={'profile_id': 'prof-cisco-gnmi',
     'collector_id': 'collector-local',
     'device_source_address': '198.51.100.21',
     'tls_profile_id': 'tls-01',
     'allowed_sources': ['198.51.100.21'],
     'enabled': True,
     'revision': 1},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "config": {
    "id": "tcfg-01",
    "device_id": "dev-01",
    "enabled": true,
    "revision": 2
  },
  "publish_job": {
    "job_id": "tjob-01",
    "state": "QUEUED"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "TELEMETRY_CONFIG_CONFLICT",
    "message": "Device Telemetry configuration changed; reload before saving"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` / `422` | `TELEMETRY_SOURCE_INVALID` / `TELEMETRY_TLS_INVALID` / `TELEMETRY_VERSION_UNVERIFIED` | 源 IP/白名单非法、TLS 配置缺失或设备版本未在画像范围内 |
| `404` | `TELEMETRY_DEVICE_NOT_FOUND` / `TELEMETRY_COLLECTOR_NOT_FOUND` / `TELEMETRY_CREDENTIAL_NOT_FOUND` / `TELEMETRY_PROFILE_UNSUPPORTED` | 设备、采集器、凭据或画像不存在/不匹配 |
| `409` | `TELEMETRY_CONFIG_CONFLICT` / `TELEMETRY_COLLECTOR_UNAVAILABLE` / `TELEMETRY_COLLECTOR_ENDPOINT_UNCONFIGURED` | 修订号冲突或采集器/端点不可用 |

---

## 预校验设备 Telemetry 配置（`POST /api/monitoring/telemetry/devices/{device_id}/validate`）

### 1. 接口描述
- **功能说明**：对设备 Telemetry 配置载荷执行只读预检（画像兼容性、源 IP 合法性、TLS 与采集器端点检查），不落库也不触发下发。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：请求体与 `PUT /api/monitoring/telemetry/devices/{device_id}/config` 相同（`TelemetryDeviceConfigUpsert`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/telemetry/devices/{device_id}/validate`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `profile_id` | Body | 是 | `string` | 协议画像 ID |
| `collector_id` | Body | 是 | `string` | 采集器 ID |
| `device_source_address` | Body | 否 | `string \| null` | 设备流期望源 IP |
| `credential_id` | Body | 否 | `string \| null` | 凭据引用 ID |
| `tls_profile_id` | Body | 否 | `string \| null` | TLS 配置 ID |
| `allowed_sources` | Body | 否 | `string[]` | 源 IP 白名单 |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `false` |
| `revision` | Body | 否 | `integer` | 修订号，默认 `1` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含校验通过状态、画像匹配状态及告警/错误项列表）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/telemetry/devices/dev-01/validate" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"profile_id": "prof-cisco-gnmi", "collector_id": "collector-local", "allowed_sources": ["198.51.100.21"], "enabled": true, "revision": 1}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/telemetry/devices/dev-01/validate",
    json_body={'profile_id': 'prof-cisco-gnmi',
     'collector_id': 'collector-local',
     'allowed_sources': ['198.51.100.21'],
     'enabled': True,
     'revision': 1},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "valid": true,
  "profile_match_state": "MATCHED",
  "warnings": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "TELEMETRY_DEVICE_NOT_FOUND",
    "message": "Device not found in the permitted asset scope"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` / `422` | `TELEMETRY_PROFILE_UNSUPPORTED` / `TELEMETRY_SOURCE_INVALID` / `TELEMETRY_TLS_INVALID` | 画像不匹配、源地址或 TLS 配置非法 |
| `404` | `TELEMETRY_DEVICE_NOT_FOUND` / `TELEMETRY_COLLECTOR_NOT_FOUND` | 设备或采集器不存在 |
| `409` | `TELEMETRY_COLLECTOR_UNAVAILABLE` / `TELEMETRY_COLLECTOR_ENDPOINT_UNCONFIGURED` | 采集器不可用或端点未就绪 |

---

## 为设备创建 Telemetry 订阅（`POST /api/monitoring/telemetry/devices/{device_id}/subscriptions`）

### 1. 接口描述
- **功能说明**：在已保存 Telemetry 配置的设备上绑定一个已发布的订阅模板版本，创建新的 Telemetry 订阅。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：仅允许引用 `PUBLISHED` 状态的模板；`interval_seconds` 不得低于画像与指标允许的最小采样间隔；同设备下 `name` 不可重复；`extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/telemetry/devices/{device_id}/subscriptions`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `name` | Body | 是 | `string` | 订阅名称（非空，长度 `1..160`） |
| `template_id` | Body | 是 | `string` | 已发布的订阅模板 ID |
| `template_version` | Body | 是 | `integer` | 模板版本号（`> 0`） |
| `interval_seconds` | Body | 是 | `integer` | 推送采样间隔秒数（`> 0`） |
| `path_filters` | Body | 否 | `string[]` | 可选路径过滤列表（默认 `[]`） |
| `reserved_series` | Body | 否 | `integer` | 预留序列配额（默认 `0`，`>= 0`） |
| `reserved_sample_rate` | Body | 否 | `number` | 预留采样速率（默认 `0`，`>= 0`） |
| `desired_enabled` | Body | 否 | `boolean` | 期望启用状态，默认 `false` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（`TelemetrySubscriptionRead`，含 `id`、`tenant_id`、`config_id`、`name`、`template_id`、`template_version`、`interval_seconds`、`path_filters`、`reserved_series`、`reserved_sample_rate`、`desired_enabled`、`revision`、`created_at`、`updated_at`、`deleted_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/telemetry/devices/dev-01/subscriptions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "sub-if-counters",
    "template_id": "tpl-01",
    "template_version": 1,
    "interval_seconds": 30,
    "reserved_series": 120,
    "desired_enabled": false
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/telemetry/devices/dev-01/subscriptions",
    json_body={'name': 'sub-if-counters',
     'template_id': 'tpl-01',
     'template_version': 1,
     'interval_seconds': 30,
     'reserved_series': 120,
     'desired_enabled': False},
)
print(resp.data)
```
- **成功响应示例（201）**：
```json
{
  "id": "sub-01",
  "config_id": "tcfg-01",
  "name": "sub-if-counters",
  "template_id": "tpl-01",
  "template_version": 1,
  "interval_seconds": 30,
  "desired_enabled": false,
  "revision": 1
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "TELEMETRY_SUBSCRIPTION_EXISTS",
    "message": "A subscription with this name already exists on the device"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` / `422` | `TELEMETRY_INTERVAL_TOO_SHORT` / `TELEMETRY_PROFILE_UNSUPPORTED` | 间隔小于协议/指标下限，或模板画像与设备不匹配 |
| `404` | `TELEMETRY_DEVICE_NOT_FOUND` / `TELEMETRY_TEMPLATE_NOT_FOUND` | 设备或已发布模板版本不存在 |
| `409` | `TELEMETRY_CONFIG_NOT_FOUND` / `TELEMETRY_TEMPLATE_NOT_PUBLISHED` / `TELEMETRY_SUBSCRIPTION_EXISTS` | 尚未保存设备 Telemetry 配置、模板未发布或订阅重名 |

---

## 查询 Telemetry 订阅列表（`GET /api/monitoring/telemetry/subscriptions`）

### 1. 接口描述
- **功能说明**：分页查询授权范围内的 Telemetry 订阅及其最新运行时状态，支持关键词与连接/数据状态筛选。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/telemetry/subscriptions`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `q` | Query | 否 | `string \| null` | 关键词搜索（最大 160 字符） |
| `state` | Query | 否 | `string \| null` | 状态筛选（最大 32 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `items: object[]`、`total`、`page`、`page_size`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/telemetry/subscriptions?page=1&page_size=20&state=CONNECTED" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/monitoring/telemetry/subscriptions",
    params={'page': 1, 'page_size': 20, 'state': 'CONNECTED'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "sub-01",
      "name": "sub-if-counters",
      "desired_enabled": true,
      "runtime": {
        "connection_state": "CONNECTED",
        "data_state": "FRESH",
        "active_series": 96
      }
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
  "detail": [{"loc": ["query", "page_size"], "msg": "Input should be less than or equal to 100"}]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取 Telemetry 订阅运行时状态（`GET /api/monitoring/telemetry/subscriptions/{subscription_id}/status`）

### 1. 接口描述
- **功能说明**：获取单个 Telemetry 订阅的实时接收器运行时状态（连接状态、数据新鲜度、活跃序列数、采样率、丢包与错误码）。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：若尚无运行时上报记录，返回空对象 `{}`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/telemetry/subscriptions/{subscription_id}/status`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subscription_id` | Path | 是 | `string` | Telemetry 订阅 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（`TelemetrySubscriptionRuntimeRead`，含 `subscription_id`、`owner_id`、`owner_epoch`、`lease_expires_at`、`applied_version`、`connection_state`（`DISABLED` / `AWAITING_DEVICE` / `CONNECTING` / `CONNECTED` / `ERROR`）、`data_state`（`NO_DATA` / `FRESH` / `PARTIAL` / `STALE` / `INVALID`）、`last_received_at`、`last_valid_at`、`clock_skew_ms`、`active_series`、`sample_rate`、`queue_depth`、`dropped_samples`、`reconnect_count`、`error_code`、`updated_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/telemetry/subscriptions/sub-01/status" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/telemetry/subscriptions/sub-01/status")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "subscription_id": "sub-01",
  "connection_state": "CONNECTED",
  "data_state": "FRESH",
  "active_series": 96,
  "sample_rate": 3.2,
  "dropped_samples": 0,
  "error_code": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "TELEMETRY_SUBSCRIPTION_NOT_FOUND",
    "message": "Telemetry subscription not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `TELEMETRY_SUBSCRIPTION_NOT_FOUND` | 订阅不存在或无权访问 |

---

## 启用 Telemetry 订阅（`POST /api/monitoring/telemetry/subscriptions/{subscription_id}/enable`）

### 1. 接口描述
- **功能说明**：将指定订阅的期望状态置为启用，并创建异步下发作业将订阅配置推送至采集器。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：异步受理返回 `202 Accepted` 及 `job_id`，可通过 `GET /api/monitoring/telemetry/jobs/{job_id}` 轮询结果。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/telemetry/subscriptions/{subscription_id}/enable`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subscription_id` | Path | 是 | `string` | Telemetry 订阅 ID |

### 4. 输出参数
- **成功状态码**：`202 Accepted`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `job_id`、`subscription_id`、`action`、`state` 等异步作业受理信息）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/telemetry/subscriptions/sub-01/enable" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/telemetry/subscriptions/sub-01/enable")
print(resp.data)
```
- **成功响应示例（202）**：
```json
{
  "job_id": "tjob-enable-01",
  "subscription_id": "sub-01",
  "action": "ENABLE",
  "state": "QUEUED"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "TELEMETRY_SUBSCRIPTION_NOT_FOUND",
    "message": "Telemetry subscription not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `TELEMETRY_SUBSCRIPTION_NOT_FOUND` | 订阅不存在 |
| `409` | `TELEMETRY_COLLECTOR_UNAVAILABLE` / `TELEMETRY_COLLECTOR_ENDPOINT_UNCONFIGURED` | 采集器不可用或端点未就绪 |

---

## 停用 Telemetry 订阅（`POST /api/monitoring/telemetry/subscriptions/{subscription_id}/disable`）

### 1. 接口描述
- **功能说明**：将指定订阅的期望状态置为停用，并创建异步下发作业通知采集器停止该订阅。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：异步受理返回 `202 Accepted`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/telemetry/subscriptions/{subscription_id}/disable`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subscription_id` | Path | 是 | `string` | Telemetry 订阅 ID |

### 4. 输出参数
- **成功状态码**：`202 Accepted`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `job_id`、`subscription_id`、`action`、`state`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/telemetry/subscriptions/sub-01/disable" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/telemetry/subscriptions/sub-01/disable")
print(resp.data)
```
- **成功响应示例（202）**：
```json
{
  "job_id": "tjob-disable-01",
  "subscription_id": "sub-01",
  "action": "DISABLE",
  "state": "QUEUED"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "TELEMETRY_SUBSCRIPTION_NOT_FOUND",
    "message": "Telemetry subscription not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `TELEMETRY_SUBSCRIPTION_NOT_FOUND` | 订阅不存在 |

---

## 重试 Telemetry 订阅下发（`POST /api/monitoring/telemetry/subscriptions/{subscription_id}/retry`）

### 1. 接口描述
- **功能说明**：对失败或待同步的 Telemetry 订阅重新创建下发作业并在后台重试执行。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：异步受理返回 `202 Accepted`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/telemetry/subscriptions/{subscription_id}/retry`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subscription_id` | Path | 是 | `string` | Telemetry 订阅 ID |

### 4. 输出参数
- **成功状态码**：`202 Accepted`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `job_id`、`subscription_id`、`action`、`state`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/telemetry/subscriptions/sub-01/retry" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/telemetry/subscriptions/sub-01/retry")
print(resp.data)
```
- **成功响应示例（202）**：
```json
{
  "job_id": "tjob-retry-01",
  "subscription_id": "sub-01",
  "action": "RETRY",
  "state": "QUEUED"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "TELEMETRY_SUBSCRIPTION_NOT_FOUND",
    "message": "Telemetry subscription not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `TELEMETRY_SUBSCRIPTION_NOT_FOUND` | 订阅不存在 |

---

## 模拟 Telemetry 订阅推送（`POST /api/monitoring/telemetry/subscriptions/{subscription_id}/simulate`）

### 1. 接口描述
- **功能说明**：在不依赖真实网络设备推流的情况下，模拟该订阅的一次遥测推送用于链路联调与指标映射验证。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：同步返回模拟结果。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/telemetry/subscriptions/{subscription_id}/simulate`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subscription_id` | Path | 是 | `string` | Telemetry 订阅 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含模拟推送摘要与样本映射结果）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/telemetry/subscriptions/sub-01/simulate" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/telemetry/subscriptions/sub-01/simulate")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "subscription_id": "sub-01",
  "simulated": true,
  "sample_count": 4
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "TELEMETRY_SUBSCRIPTION_NOT_FOUND",
    "message": "Telemetry subscription not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `TELEMETRY_SUBSCRIPTION_NOT_FOUND` | 订阅不存在 |

---

## 删除 Telemetry 订阅（`DELETE /api/monitoring/telemetry/subscriptions/{subscription_id}`）

### 1. 接口描述
- **功能说明**：软删除指定 Telemetry 订阅，并创建异步 `DELETE` 作业从采集器移除订阅配置。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：异步受理返回 `202 Accepted`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/monitoring/telemetry/subscriptions/{subscription_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subscription_id` | Path | 是 | `string` | Telemetry 订阅 ID |

### 4. 输出参数
- **成功状态码**：`202 Accepted`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `job_id`、`subscription_id`、`action`、`state`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/monitoring/telemetry/subscriptions/sub-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/monitoring/telemetry/subscriptions/sub-01")
print(resp.data)
```
- **成功响应示例（202）**：
```json
{
  "job_id": "tjob-delete-01",
  "subscription_id": "sub-01",
  "action": "DELETE",
  "state": "QUEUED"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "TELEMETRY_SUBSCRIPTION_NOT_FOUND",
    "message": "Telemetry subscription not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `TELEMETRY_SUBSCRIPTION_NOT_FOUND` | 订阅不存在 |

---

## 查询 Telemetry 采集器容量与配额（`GET /api/monitoring/telemetry/collectors/{collector_id}/capacity`）

### 1. 接口描述
- **功能说明**：查询指定 Telemetry 采集器当前的预留/活跃时间序列数、采样速率与容量余量。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：只读查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/telemetry/collectors/{collector_id}/capacity`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Path | 是 | `string` | Telemetry 采集器 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（包含采集器序列/采样率配额、已预留量与当前活跃量）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/telemetry/collectors/collector-local/capacity" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/telemetry/collectors/collector-local/capacity")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "collector_id": "collector-local",
  "reserved_series": 1200,
  "active_series": 980,
  "max_series": 50000
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "TELEMETRY_COLLECTOR_NOT_FOUND",
    "message": "Telemetry collector not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `TELEMETRY_COLLECTOR_NOT_FOUND` | 采集器不存在 |

---

## 查询 Telemetry 配置下发作业状态（`GET /api/monitoring/telemetry/jobs/{job_id}`）

### 1. 接口描述
- **功能说明**：查询异步 Telemetry 配置发布、启停、重试或删除作业的执行进度与错误码。
- **鉴权与权限**：需要 `Viewer` 及以上角色（按租户隔离）。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/telemetry/jobs/{job_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | Telemetry 配置作业 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（`TelemetryConfigJobRead`，含 `id`、`tenant_id`、`collector_id`、`device_config_id`（`string \| null`）、`subscription_id`（`string \| null`）、`action`（`PUBLISH` / `ENABLE` / `DISABLE` / `DELETE` / `RETRY` / `ROLLBACK`）、`desired_version`、`idempotency_key`、`state`（`QUEUED` / `RUNNING` / `SUCCEEDED` / `FAILED` / `CANCELLED`）、`attempt`、`lease_owner`、`lease_expires_at`、`next_retry_at`、`error_code`、`created_at`、`updated_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/telemetry/jobs/tjob-enable-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/telemetry/jobs/tjob-enable-01")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "tjob-enable-01",
  "collector_id": "collector-local",
  "subscription_id": "sub-01",
  "action": "ENABLE",
  "desired_version": 2,
  "state": "SUCCEEDED",
  "attempt": 1,
  "error_code": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "TELEMETRY_JOB_NOT_FOUND",
    "message": "Telemetry job not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `TELEMETRY_JOB_NOT_FOUND` | 作业不存在或不属于当前租户 |

---

## 接收器上报 Telemetry 运行态（内部接口）（`POST /api/monitoring/telemetry/internal/status`）

### 1. 接口描述
- **功能说明**：供 Telemetry 接收器组件批量上报各订阅的连接态、数据新鲜度、活跃序列数、采样率、丢包与时钟偏移等运行时指标。
- **鉴权与权限**：使用独立共享令牌请求头 `X-Telemetry-Token` 校验（不依赖用户 RBAC 会话）。
- **限额与约束**：单次 `items` 最多 `500` 条；请求体开启 `extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/telemetry/internal/status`
- **请求头**：
  - `X-Telemetry-Token`（必选）：接收器状态上报专用鉴权令牌。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `X-Telemetry-Token` | Header | 是 | `string` | 接收器内部鉴权令牌 |
| `collector_id` | Body | 是 | `string` | 上报来源采集器 ID（长度 `1..160`） |
| `items` | Body | 否 | `object[]` | 运行态数组（最多 `500` 项），每项含 `subscription_id`（必填，`1..160`）、`last_received_at`（`string \| null`）、`last_valid_at`（`string \| null`）、`active_series`（`integer`，`>= 0`，默认 `0`）、`sample_rate`（`number`，`>= 0`，默认 `0`）、`dropped_samples`（`integer`，`>= 0`，默认 `0`）、`clock_skew_ms`（`integer \| null`）、`error_code`（`string`，最大 120）、`connection_state`（默认 `CONNECTED`，最大 32）、`data_state`（默认 `NO_DATA`，最大 32） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（上报入库计数与确认结果）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/telemetry/internal/status" \
  -H "X-Telemetry-Token: <telemetry_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "collector_id": "collector-local",
    "items": [
      {
        "subscription_id": "sub-01",
        "active_series": 96,
        "sample_rate": 3.2,
        "dropped_samples": 0,
        "connection_state": "CONNECTED",
        "data_state": "FRESH"
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.post(
    "/api/monitoring/telemetry/internal/status",
    json_body={'collector_id': 'collector-local',
     'items': [{'subscription_id': 'sub-01',
                'active_series': 96,
                'sample_rate': 3.2,
                'dropped_samples': 0,
                'connection_state': 'CONNECTED',
                'data_state': 'FRESH'}]},
    headers={'X-Telemetry-Token': '<telemetry_token>'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "collector_id": "collector-local",
  "updated": 1
}
```
- **失败响应示例（401）**：
```json
{
  "detail": {
    "code": "TELEMETRY_STATUS_UNAUTHORIZED",
    "message": "Receiver status authentication failed"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `401` | `TELEMETRY_STATUS_UNAUTHORIZED` | `X-Telemetry-Token` 缺失或校验失败 |

---

## 获取监控存储空间保护配置（`GET /api/monitoring/storage-protection`）

### 1. 接口描述
- **功能说明**：读取 VictoriaMetrics 磁盘剩余空间保护阈值（`min_free_disk_space_bytes`）、生效值、运行时状态以及宿主机 `.env` 同步状态。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：非托管部署（未配置 `MONITORING_VM_RUNTIME_DIR`）返回 `managed: false`、`runtime_state: "UNMANAGED"`，阈值回退至 `VM_MIN_FREE_DISK_SPACE_BYTES` 或默认 `10 GiB`（`10737418240` 字节）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/storage-protection`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `managed` | `boolean` | 是否启用运行时目录托管 |
| `min_free_disk_space_bytes` | `integer` | 当前期望保护阈值（字节，范围 `512 MiB .. 16 TiB`） |
| `active_min_free_disk_space_bytes` | `integer \| null` | VictoriaMetrics 进程当前已生效的阈值（字节） |
| `runtime_state` | `string` | 运行时状态（如 `STARTING`、`RUNNING`、`RESTART_REQUESTED`、`UNMANAGED`） |
| `runtime_error_code` | `string \| null` | 运行时错误码 |
| `last_restart_at` | `string \| null` | 最近一次重启时间 |
| `env_sync_ready` | `boolean` | 宿主机 `.env` 同步守护是否就绪 |
| `env_sync_state` | `string` | 同步状态：`UNAVAILABLE` / `SYNCED` / `PENDING` / `FAILED` |
| `env_sync_request_id` | `string \| null` | 最近一次同步请求 ID（24 位十六进制） |
| `env_sync_error_code` | `string \| null` | 同步失败错误码 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/storage-protection" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/storage-protection")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "managed": true,
  "min_free_disk_space_bytes": 10737418240,
  "active_min_free_disk_space_bytes": 10737418240,
  "runtime_state": "RUNNING",
  "runtime_error_code": null,
  "last_restart_at": "2026-12-28T03:00:00Z",
  "env_sync_ready": true,
  "env_sync_state": "SYNCED",
  "env_sync_request_id": "a1b2c3d4e5f6a1b2c3d4e5f6",
  "env_sync_error_code": null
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

## 更新监控存储空间保护阈值（`PUT /api/monitoring/storage-protection`）

### 1. 接口描述
- **功能说明**：修改 VictoriaMetrics 最小剩余磁盘保护阈值，通过宿主机 `.env` 同步机制原子提交并触发运行时重启生效，同时写入审计日志。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：
  - `min_free_disk_space_bytes` 合法闭区间为 `536870912`（`512 MiB`）至 `17592186044416`（`16 TiB`）；
  - 通过进程内互斥锁与文件锁串行化并发修改（并发请求返回 `409`）；
  - 等待宿主机 `.env` 同步完成超时时间为 `15s`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/monitoring/storage-protection`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `min_free_disk_space_bytes` | Body | 是 | `integer` | VictoriaMetrics 最小剩余磁盘空间字节数，范围 `536870912..17592186044416` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：在 `GET /api/monitoring/storage-protection` 字段基础上附加 `request_id`（`string`，24 位十六进制），且 `runtime_state` 返回 `"RESTART_REQUESTED"`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/monitoring/storage-protection" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"min_free_disk_space_bytes": 21474836480}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/monitoring/storage-protection", json_body={'min_free_disk_space_bytes': 21474836480})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "managed": true,
  "min_free_disk_space_bytes": 21474836480,
  "active_min_free_disk_space_bytes": 10737418240,
  "runtime_state": "RESTART_REQUESTED",
  "runtime_error_code": null,
  "env_sync_ready": true,
  "env_sync_state": "SYNCED",
  "request_id": "f0e1d2c3b4a5f0e1d2c3b4a5"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "STORAGE_PROTECTION_UPDATE_IN_PROGRESS"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / Detail | 说明 |
|---|---|---|
| `409` | `STORAGE_PROTECTION_UPDATE_IN_PROGRESS` | 已有并发的存储保护阈值更新操作正在执行 |
| `503` | `VictoriaMetrics runtime configuration is unavailable in this deployment` | 未配置 `MONITORING_VM_RUNTIME_DIR` |
| `503` | `Host .env synchronization is not installed; ...` | 宿主机 `.env` 同步组件未就绪 |
| `503` | `The host .env synchronization request could not be submitted` / `Host .env synchronization failed (...)` / `Host .env synchronization did not complete` / `The host updated .env but could not confirm the runtime configuration commit.` | 同步提交失败、同步执行报错、15 秒超时或运行时提交未确认 |
