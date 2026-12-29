# 监控控制面 V1 接口（模块、采集器、采集计划与指标查询）

本文件覆盖 `backend/api/monitoring_v1.py` 全部 53 个已挂载路由（模块与变体管理、采集器生命周期与 Fabric 调度、采集计划编排/预检/下发、编译发布与回滚、目标分配与 SNMP 硬件发现、指标查询、采集健康度、监控报表与导出以及 Shadow 对比）。公共鉴权与错误响应格式见 [authentication.md](../../authentication.md) 与 [error-codes.md](../../error-codes.md)。

> **凭据与安全红线**：本模块仅暴露元数据与无敏感信息标签；SNMP 凭据在编译阶段转换为不透明别名（`auth_alias`），绝不在响应中返回明文 Community/口令；采集器 `remote_write_endpoint` 中的凭据及查询参数在读响应中统一脱敏为 `[REDACTED]`。

---

## 查询监控指标后端提供方（`GET /api/monitoring/provider`）

### 1. 接口描述
- **功能说明**：返回当前生效或指定查询的监控指标后端类型及平台支持列表。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：仅支持 `native`、`shadow`、`victoriametrics`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/provider`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider` | Query | 否 | `string \| null` | 可选探测后端名，默认读取环境变量 `MONITORING_METRIC_BACKEND`（默认 `native`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"provider": string, "supported": string[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/provider" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/provider")
print(resp.data)
```
- **成功响应示例**：
```json
{ "provider": "native", "supported": ["native", "shadow", "victoriametrics"] }
```
- **失败响应示例（422）**：
```json
{ "detail": "Unsupported monitoring metric provider" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `422` | `Unsupported monitoring metric provider` | 传入不支持的后端名称 |

---

## 查询 SNMP 采集模块列表（`GET /api/monitoring/modules`）

### 1. 接口描述
- **功能说明**：列出全部 SNMP 采集模块（按 `module_key` 排序）。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/modules`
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
curl -sS "https://<nexora-host>/api/monitoring/modules" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/modules")
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "module-01", "module_key": "if_mib", "display_name": "IF-MIB Interfaces", "enabled": 1, "built_in": 1 }] }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 SNMP 采集模块（`POST /api/monitoring/modules`）

### 1. 接口描述
- **功能说明**：新增自定义 SNMP 采集模块（`built_in` 固定为 `false`），并写入 `MONITORING_MODULE_CREATED` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：`module_key` 唯一，冲突返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/modules`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `module_key` | Body | 是 | `string` | 模块唯一键（`1..160`） |
| `display_name` | Body | 是 | `string` | 展示名称（`1..200`） |
| `vendor` / `cli_platform` / `feature_domain` / `description` / `metric_group` / `walk_fingerprint` | Body | 否 | `string` | 模块元信息（默认 `""`） |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（新模块记录，含 `id`、`built_in: false`、`created_at`、`updated_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/modules" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"module_key": "custom_optical", "display_name": "Optical Sensors", "vendor": "h3c", "enabled": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/modules",
    json_body={'module_key': 'custom_optical',
     'display_name': 'Optical Sensors',
     'vendor': 'h3c',
     'enabled': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "module-a1b2c3d4", "module_key": "custom_optical", "display_name": "Optical Sensors", "built_in": false, "enabled": true }
```
- **失败响应示例（409）**：
```json
{ "detail": "Module already exists or is invalid: duplicate key" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `409` | `Module already exists or is invalid: ...` | 模块键冲突或约束失败 |

---

## 获取单个 SNMP 采集模块（`GET /api/monitoring/modules/{module_id}`）

### 1. 接口描述
- **功能说明**：按模块 ID 查询单个 SNMP 采集模块详情。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/modules/{module_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `module_id` | Path | 是 | `string` | 模块 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（模块详情对象）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/modules/module-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/modules/module-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "module-01", "module_key": "if_mib", "display_name": "IF-MIB Interfaces", "enabled": 1 }
```
- **失败响应示例（404）**：
```json
{ "detail": "Module not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Module not found` | 模块不存在 |

---

## 更新 SNMP 采集模块（`PATCH /api/monitoring/modules/{module_id}`）

### 1. 接口描述
- **功能说明**：局部更新 SNMP 采集模块允许修改的字段，并记录 `MONITORING_MODULE_UPDATED` 审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：仅允许更新 `display_name`、`vendor`、`cli_platform`、`feature_domain`、`description`、`metric_group`、`walk_fingerprint`、`enabled`。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/monitoring/modules/{module_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `module_id` | Path | 是 | `string` | 模块 ID |
| `display_name` / `vendor` / `cli_platform` / `feature_domain` / `description` / `metric_group` / `walk_fingerprint` | Body | 否 | `string` | 待更新的模块元数据 |
| `enabled` | Body | 否 | `boolean` | 是否启用 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（更新后的模块对象）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/monitoring/modules/module-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"display_name": "IF-MIB 标准接口", "enabled": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/monitoring/modules/module-01",
    json_body={'display_name': 'IF-MIB 标准接口', 'enabled': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "module-01", "module_key": "if_mib", "display_name": "IF-MIB 标准接口", "enabled": 1 }
```
- **失败响应示例（422）**：
```json
{ "detail": "No module fields to update" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Module not found` | 模块不存在 |
| `422` | `No module fields to update` | 未传入任何允许更新的字段 |

---

## 删除 SNMP 采集模块（`DELETE /api/monitoring/modules/{module_id}`）

### 1. 接口描述
- **功能说明**：删除指定的非内置 SNMP 采集模块；若仍被采集计划引用或为内置模块则拒绝删除。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：禁止删除 `built_in=true` 或已被采集计划引用的模块。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/monitoring/modules/{module_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `module_id` | Path | 是 | `string` | 模块 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"id": string, "deleted": true}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/monitoring/modules/module-custom-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/monitoring/modules/module-custom-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "module-custom-01", "deleted": true }
```
- **失败响应示例（409）**：
```json
{ "detail": "Built-in modules cannot be deleted" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Module not found` | 模块不存在 |
| `409` | `Built-in modules cannot be deleted` / `Module is used by collection plans: ...` | 内置模块或正被采集计划引用 |

---

## 查询 SNMP 模块变体列表（`GET /api/monitoring/module-variants`）

### 1. 接口描述
- **功能说明**：列出全部 SNMP 模块变体（含已解析的 OID 配置与兼容范围列表），可选按 `module_id` 过滤。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/module-variants`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `module_id` | Query | 否 | `string \| null` | 按所属模块 ID 过滤 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`（含 `oid_config`、`supported_platforms`、`supported_models`、`supported_version_scope` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/module-variants?module_id=module-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/module-variants", params={'module_id': 'module-01'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "variant-01", "module_id": "module-01", "variant_key": "if_mib_generic", "status": "PUBLISHED", "enabled": 1, "oid_config": {} }] }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取单个 SNMP 模块变体（`GET /api/monitoring/module-variants/{variant_id}`）

### 1. 接口描述
- **功能说明**：获取指定 SNMP 模块变体详情及解析后的 OID 配置。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/module-variants/{variant_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `variant_id` | Path | 是 | `string` | 变体 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（变体详情对象）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/module-variants/variant-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/module-variants/variant-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "variant-01", "variant_key": "if_mib_generic", "status": "PUBLISHED", "oid_config": {} }
```
- **失败响应示例（404）**：
```json
{ "detail": "Module variant not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Module variant not found` | 变体不存在 |

---

## 更新 SNMP 模块变体（`PATCH /api/monitoring/module-variants/{variant_id}`）

### 1. 接口描述
- **功能说明**：局部更新 SNMP 模块变体参数、兼容平台/型号/版本范围及 `oid_config`（自动校验并重算 `generator_config_hash` 与 `mib_hash`）。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：`oid_config` 必须为合法 JSON 对象并通过 `validate_oid_config` 校验；范围列表最多 128 项。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/monitoring/module-variants/{variant_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `variant_id` | Path | 是 | `string` | 变体 ID |
| `display_name` / `status` | Body | 否 | `string` | 展示名称或状态（自动大写） |
| `max_repetitions` / `retries` / `request_timeout_ms` / `scrape_timeout_ms` | Body | 否 | `integer` | SNMP 采集与重试超时参数 |
| `enabled` | Body | 否 | `boolean` | 是否启用 |
| `supported_platforms` / `supported_models` / `supported_version_scope` | Body | 否 | `string[]` | 兼容范围列表（也兼容逗号分隔字符串，最多 128 项） |
| `oid_config` | Body | 否 | `object` | OID 采集配置对象 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（更新后的变体详情）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/monitoring/module-variants/variant-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"max_repetitions": 25, "retries": 2, "enabled": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/monitoring/module-variants/variant-01",
    json_body={'max_repetitions': 25, 'retries': 2, 'enabled': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "variant-01", "max_repetitions": 25, "retries": 2, "enabled": 1 }
```
- **失败响应示例（422）**：
```json
{ "detail": "oid_config must be an object" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Module variant not found` | 变体不存在 |
| `422` | `No module variant fields to update` / `oid_config must be an object` / 编译校验错误 | 无更新字段或 OID/超时/重试非法 |

---

## 删除 SNMP 模块变体（`DELETE /api/monitoring/module-variants/{variant_id}`）

### 1. 接口描述
- **功能说明**：删除未被采集计划引用的 SNMP 模块变体，并写入 `MONITORING_VARIANT_DELETED` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：若变体被任一采集计划引用则返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/monitoring/module-variants/{variant_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `variant_id` | Path | 是 | `string` | 变体 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"id": string, "deleted": true}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/monitoring/module-variants/variant-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/monitoring/module-variants/variant-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "variant-01", "deleted": true }
```
- **失败响应示例（409）**：
```json
{ "detail": "Module variant is used by collection plans: SNMP 基线采集计划" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Module variant not found` | 变体不存在 |
| `409` | `Module variant is used by collection plans: ...` | 正被采集计划引用 |

---

## 创建 SNMP 模块变体（`POST /api/monitoring/module-variants`）

### 1. 接口描述
- **功能说明**：在指定 SNMP 模块下创建新的采集变体，校验 `oid_config` 并生成配置与 MIB 哈希，同时写入审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：`max_repetitions` `1..1000`、`retries` `0..10`、`request_timeout_ms` `100..120000`、`scrape_timeout_ms` `1000..300000`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/module-variants`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `module_id` | Body | 是 | `string` | 所属模块 ID（`1..100`） |
| `variant_key` | Body | 是 | `string` | 变体键（`1..160`） |
| `display_name` | Body | 是 | `string` | 展示名称（`1..200`） |
| `max_repetitions` | Body | 否 | `integer` | SNMP bulk 最大重复数，默认 `25`，范围 `1..1000` |
| `retries` | Body | 否 | `integer` | 重试次数，默认 `2`，范围 `0..10` |
| `request_timeout_ms` | Body | 否 | `integer` | 单次请求超时（ms），范围 `100..120000` |
| `scrape_timeout_ms` | Body | 否 | `integer` | 抓取总超时（ms），范围 `1000..300000` |
| `supported_platforms` / `supported_models` / `supported_version_scope` | Body | 否 | `string[]` | 兼容平台/型号/版本范围（各最多 128 项） |
| `oid_config` | Body | 否 | `object` | OID 配置对象（默认 `{}`） |
| `status` | Body | 否 | `string` | 状态，默认 `DRAFT` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（新变体对象）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/module-variants" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"module_id": "module-01", "variant_key": "if_mib_h3c", "display_name": "H3C IF-MIB", "oid_config": {"metrics": []}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/module-variants",
    json_body={'module_id': 'module-01',
     'variant_key': 'if_mib_h3c',
     'display_name': 'H3C IF-MIB',
     'oid_config': {'metrics': []}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "variant-a1b2c3", "module_id": "module-01", "variant_key": "if_mib_h3c", "status": "DRAFT", "enabled": true }
```
- **失败响应示例（422）**：
```json
{ "detail": "Invalid oid_config" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `409` | `Module variant is invalid: ...` | 数据库唯一键或外键冲突 |
| `422` | 编译校验错误 | `oid_config` 或范围列表非法 |

---

## 测试 SNMP 模块变体配置（`POST /api/monitoring/module-variants/{variant_id}/test`）

### 1. 接口描述
- **功能说明**：对指定变体执行静态 OID 合法性、启用状态与指标数检查。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/module-variants/{variant_id}/test`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `variant_id` | Path | 是 | `string` | 变体 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"variant_id": string, "status": "SUCCESS" \| "FAILED", "samples": integer, "duration_seconds": integer, "snmp_retries": integer, "oid_metric_count": integer, "error_code": string \| null}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/module-variants/variant-01/test" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/module-variants/variant-01/test")
print(resp.data)
```
- **成功响应示例**：
```json
{ "variant_id": "variant-01", "status": "SUCCESS", "samples": 0, "duration_seconds": 0, "snmp_retries": 2, "oid_metric_count": 12, "error_code": null }
```
- **失败响应示例（404）**：
```json
{ "detail": "Module variant not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Module variant not found` | 变体不存在 |

---

## 发布 SNMP 模块变体（`POST /api/monitoring/module-variants/{variant_id}/publish`）

### 1. 接口描述
- **功能说明**：校验 OID 配置后将变体状态更新为 `PUBLISHED` 并启用，记录审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：OID 配置校验失败时返回 `422`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/module-variants/{variant_id}/publish`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `variant_id` | Path | 是 | `string` | 变体 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"status": "PUBLISHED", "variant_id": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/module-variants/variant-01/publish" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/module-variants/variant-01/publish")
print(resp.data)
```
- **成功响应示例**：
```json
{ "status": "PUBLISHED", "variant_id": "variant-01" }
```
- **失败响应示例（422）**：
```json
{ "detail": "Invalid oid_config" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Module variant not found` | 变体不存在 |
| `422` | 编译校验错误 | OID 配置不合法 |

---

## 校验 SNMP 模块完整性（`POST /api/monitoring/modules/{module_id}/validate`）

### 1. 接口描述
- **功能说明**：检查指定模块是否至少存在 1 个已启用的变体。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/modules/{module_id}/validate`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `module_id` | Path | 是 | `string` | 模块 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"valid": boolean, "module": object, "variant_count": integer, "errors": string[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/modules/module-01/validate" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/modules/module-01/validate")
print(resp.data)
```
- **成功响应示例**：
```json
{ "valid": true, "module": { "id": "module-01" }, "variant_count": 2, "errors": [] }
```
- **失败响应示例（404）**：
```json
{ "detail": "Module not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Module not found` | 模块不存在 |

---

## 测试 SNMP 模块（`POST /api/monitoring/modules/{module_id}/test`）

### 1. 接口描述
- **功能说明**：基于模块校验结果返回模块测试状态与可用变体数量。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/modules/{module_id}/test`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `module_id` | Path | 是 | `string` | 模块 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"module_id": string, "status": "SUCCESS" \| "FAILED", "variant_count": integer, "samples": integer, "duration_seconds": integer, "error_code": string \| null}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/modules/module-01/test" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/modules/module-01/test")
print(resp.data)
```
- **成功响应示例**：
```json
{ "module_id": "module-01", "status": "SUCCESS", "variant_count": 2, "samples": 0, "duration_seconds": 0, "error_code": null }
```
- **失败响应示例（404）**：
```json
{ "detail": "Module not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Module not found` | 模块不存在 |

---

## 发布 SNMP 模块（`POST /api/monitoring/modules/{module_id}/publish`）

### 1. 接口描述
- **功能说明**：将指定 SNMP 模块置为启用状态并记录 `MONITORING_MODULE_PUBLISHED` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/modules/{module_id}/publish`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `module_id` | Path | 是 | `string` | 模块 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"status": "PUBLISHED", "module_id": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/modules/module-01/publish" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/modules/module-01/publish")
print(resp.data)
```
- **成功响应示例**：
```json
{ "status": "PUBLISHED", "module_id": "module-01" }
```
- **失败响应示例（404）**：
```json
{ "detail": "Module not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Module not found` | 模块不存在 |

---

## 查询监控采集器列表（`GET /api/monitoring/collectors`）

### 1. 接口描述
- **功能说明**：返回当前用户授权范围内的采集器列表；对已启用的主本地采集器附带 `vmagent`/`snmp_exporter` 实时健康探测、目标抓取统计及 Python SNMP 硬件轮询摘要。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 过滤采集器可见范围。
- **限额与约束**：`remote_write_endpoint` 中敏感信息自动脱敏。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/collectors`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`（每项含运行时状态 `status`、`runtime_status`、`runtime_probe`、`runtime_components` 与 `collection_probe`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/collectors" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/collectors")
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "collector-local", "code": "local", "collector_type": "LOCAL", "status": "ONLINE", "runtime_status": "ONLINE" }] }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 配置采集器 Fabric 调度计划（`PUT /api/monitoring/collectors/{collector_id}/fabric/{device_id}/{domain}`）

### 1. 接口描述
- **功能说明**：为主本地采集器配置指定设备与采集域的 SNMP Fabric 调度策略（使用 `expected_epoch` 乐观锁），并写入审计日志。
- **鉴权与权限**：仅限 `Administrator` 角色，且采集器必须为主本地采集器。
- **限额与约束**：`interval_seconds` 范围 `5..86400`；`mode=active` 且采集器被禁用时返回 `409 COLLECTOR_DISABLED`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/monitoring/collectors/{collector_id}/fabric/{device_id}/{domain}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Path | 是 | `string` | 主本地采集器 ID |
| `device_id` | Path | 是 | `string` | 设备 ID |
| `domain` | Path | 是 | `string` | 采集域名称 |
| `mode` | Body | 是 | `string` | 调度模式（如 `active` / `disabled`） |
| `owner` | Body | 否 | `string` | 归属引擎，默认 `native` |
| `interval_seconds` | Body | 否 | `integer \| null` | 调度间隔秒数（`5..86400`） |
| `routing_domain` | Body | 否 | `string` | 路由域（最大 128 字符，默认 `""`） |
| `expected_epoch` | Body | 是 | `integer` | 乐观锁纪元号（`>= 0`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（更新后的 Fabric 调度计划及新 `epoch`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/monitoring/collectors/collector-local/fabric/dev-01/interface" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"mode": "active", "owner": "native", "interval_seconds": 60, "expected_epoch": 0}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/monitoring/collectors/collector-local/fabric/dev-01/interface",
    json_body={'mode': 'active', 'owner': 'native', 'interval_seconds': 60, 'expected_epoch': 0},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "device_id": "dev-01", "domain": "interface", "mode": "active", "owner": "native", "epoch": 1 }
```
- **失败响应示例（409）**：
```json
{ "detail": "COLLECTOR_DISABLED" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `403` | `GLOBAL_COLLECTOR_REQUIRES_UNRESTRICTED_SCOPE` / `COLLECTOR_SCOPE_FORBIDDEN` | 越权操作采集器 |
| `404` | `LOCAL_COLLECTOR_REQUIRED` / `DEVICE_NOT_FOUND` | 非主本地采集器或设备不存在 |
| `409` | `COLLECTOR_DISABLED` 或准入错误码 | 采集器禁用或并发纪元冲突 |
| `422` | 参数校验错误 | `domain`/`mode` 等字段非法 |

---

## 查询采集器 Fabric 调度队列与计划（`GET /api/monitoring/collectors/{collector_id}/fabric`）

### 1. 接口描述
- **功能说明**：读取指定采集器下的 SNMP Fabric 各通道容量、运行/排队负载及授权设备调度计划明细。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 过滤设备。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/collectors/{collector_id}/fabric`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Path | 是 | `string` | 采集器 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"enabled": boolean, "lanes": object, "items": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/collectors/collector-local/fabric" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/collectors/collector-local/fabric")
print(resp.data)
```
- **成功响应示例**：
```json
{ "enabled": true, "lanes": { "interface": { "capacity": 8, "running": 1, "waiting": 0, "oldest_seconds": 0 } }, "items": [] }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取单个采集器详情（`GET /api/monitoring/collectors/{collector_id}`）

### 1. 接口描述
- **功能说明**：读取单个监控采集器配置与脱敏后的运行时状态。
- **鉴权与权限**：需要 `Viewer` 及以上角色，校验采集器可见范围。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/collectors/{collector_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Path | 是 | `string` | 采集器 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（脱敏采集器详情对象）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/collectors/collector-local" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/collectors/collector-local")
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "collector-local", "code": "local", "collector_type": "LOCAL", "status": "ONLINE" }
```
- **失败响应示例（404）**：
```json
{ "detail": "Collector not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `403` | `GLOBAL_COLLECTOR_REQUIRES_UNRESTRICTED_SCOPE` / `COLLECTOR_SCOPE_FORBIDDEN` | 越权访问采集器 |
| `404` | `Collector not found` | 采集器不存在 |

---

## 更新监控采集器（`PATCH /api/monitoring/collectors/{collector_id}`）

### 1. 接口描述
- **功能说明**：局部更新采集器名称、站点、类型、管理地址、`remote_write_endpoint`、并发与磁盘配额及启用状态；当 `enabled` 发生变化时自动触发异步采集配置同步。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验采集器修改范围。
- **限额与约束**：`collector_type` 仅支持 `LOCAL` / `REMOTE` / `EDGE`；`remote_write_endpoint` 须为不含内嵌凭据的 `http(s)` URL（传入 `"[REDACTED]"` 时忽略覆盖）。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/monitoring/collectors/{collector_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Path | 是 | `string` | 采集器 ID |
| `name` | Body | 否 | `string \| null` | 采集器名称（`1..160`，非空白） |
| `site_id` | Body | 否 | `string \| null` | 所属站点 ID（最大 160 字符） |
| `collector_type` | Body | 否 | `string \| null` | `LOCAL` / `REMOTE` / `EDGE` |
| `management_address` | Body | 否 | `string \| null` | 管理地址（最大 255 字符） |
| `remote_write_endpoint` | Body | 否 | `string \| null` | Remote Write 端点（最大 500 字符，无内嵌凭据） |
| `max_concurrency` | Body | 否 | `integer \| null` | 最大并发度（`1..1024`） |
| `queue_disk_limit_mb` | Body | 否 | `integer \| null` | 队列磁盘限额 MB（`128..1048576`） |
| `enabled` | Body | 否 | `boolean \| null` | 是否启用 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（更新后的脱敏采集器视图；启用状态变更时附加 `configuration_sync: "SCHEDULED" | "SCHEDULE_FAILED"`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/monitoring/collectors/collector-edge-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"max_concurrency": 16, "enabled": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/monitoring/collectors/collector-edge-01",
    json_body={'max_concurrency': 16, 'enabled': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "collector-edge-01", "max_concurrency": 16, "enabled": 1, "configuration_sync": "SCHEDULED" }
```
- **失败响应示例（422）**：
```json
{ "detail": "No collector fields to update" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `403` | `GLOBAL_COLLECTOR_REQUIRES_UNRESTRICTED_SCOPE` / `COLLECTOR_SCOPE_FORBIDDEN` | 越权修改采集器 |
| `404` | `Collector not found` | 采集器不存在 |
| `422` | 字段校验错误 | 无更新字段、类型或端点 URL 非法 |

---

## 删除监控采集器（`DELETE /api/monitoring/collectors/{collector_id}`）

### 1. 接口描述
- **功能说明**：删除无活跃任务分配的非主本地采集器及其孤立产物目录，并记录 `MONITORING_COLLECTOR_DELETED` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：禁止删除主本地采集器；有启用分配或存在配置历史且仍启用时返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/monitoring/collectors/{collector_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Path | 是 | `string` | 采集器 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"id": string, "deleted": true}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/monitoring/collectors/collector-edge-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/monitoring/collectors/collector-edge-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "collector-edge-01", "deleted": true }
```
- **失败响应示例（409）**：
```json
{ "detail": "Primary local collector cannot be deleted" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `403` | `COLLECTOR_SCOPE_FORBIDDEN` | 越权操作采集器 |
| `404` | `Collector not found` | 采集器不存在 |
| `409` | `Primary local collector cannot be deleted` / `Collector has active assignments...` / `Disable the collector before deleting...` | 主本地采集器、仍有活跃分配或尚未禁用 |

---

## 创建监控采集器（`POST /api/monitoring/collectors`）

### 1. 接口描述
- **功能说明**：注册新的监控采集器节点，并记录 `MONITORING_COLLECTOR_CREATED` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验目标站点权限范围。
- **限额与约束**：`code` 唯一；`collector_type` 仅支持 `LOCAL` / `REMOTE` / `EDGE`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/collectors`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 采集器名称（`1..160`，非空白） |
| `code` | Body | 是 | `string` | 采集器唯一编码（`1..160`） |
| `site_id` | Body | 否 | `string` | 站点 ID（默认 `""`） |
| `collector_type` | Body | 否 | `string` | 类型：`LOCAL`（默认）/ `REMOTE` / `EDGE` |
| `management_address` | Body | 否 | `string` | 管理地址（默认 `""`） |
| `remote_write_endpoint` | Body | 否 | `string` | Remote Write 地址（默认 `""`，不含凭据） |
| `max_concurrency` | Body | 否 | `integer` | 最大并发，默认 `8`，范围 `1..1024` |
| `queue_disk_limit_mb` | Body | 否 | `integer` | 磁盘队列上限（MB），默认 `2048`，范围 `128..1048576` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（脱敏采集器视图）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/collectors" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "SH Edge Collector", "code": "edge-sh-01", "site_id": "site-dc1", "collector_type": "EDGE", "management_address": "198.51.100.30"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/collectors",
    json_body={'name': 'SH Edge Collector',
     'code': 'edge-sh-01',
     'site_id': 'site-dc1',
     'collector_type': 'EDGE',
     'management_address': '198.51.100.30'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "collector-a1b2", "name": "SH Edge Collector", "code": "edge-sh-01", "collector_type": "EDGE", "status": "UNKNOWN" }
```
- **失败响应示例（409）**：
```json
{ "detail": "Collector already exists or is invalid: duplicate key" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `403` | `GLOBAL_COLLECTOR_REQUIRES_UNRESTRICTED_SCOPE` / `COLLECTOR_SCOPE_FORBIDDEN` | 越权创建采集器 |
| `409` | `Collector already exists or is invalid: ...` | `code` 冲突 |
| `422` | 参数校验错误 | 名称空、`collector_type` 或端点非法 |

---

## 测试采集器连通性（`POST /api/monitoring/collectors/{collector_id}/test`）

### 1. 接口描述
- **功能说明**：对主本地采集器实时探测 `vmagent` 与 `snmp_exporter` 健康状态；对其他采集器返回 `DISABLED` 或 `UNKNOWN` 状态说明。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/collectors/{collector_id}/test`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Path | 是 | `string` | 采集器 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"collector_id": string, "status": "PASS" \| "FAILED" \| "DISABLED" \| "UNKNOWN", "runtime_status": string, "runtime_probe": string, "runtime_checked_at": string \| null, "runtime_components": object, "last_heartbeat_at": string \| null}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/collectors/collector-local/test" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/collectors/collector-local/test")
print(resp.data)
```
- **成功响应示例**：
```json
{ "collector_id": "collector-local", "status": "PASS", "runtime_status": "ONLINE", "runtime_probe": "LOCAL_COMPONENT_HEALTH", "runtime_components": { "vmagent": "ONLINE", "snmp_exporter": "ONLINE" } }
```
- **失败响应示例（404）**：
```json
{ "detail": "Collector not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `403` | `COLLECTOR_SCOPE_FORBIDDEN` | 越权测试采集器 |
| `404` | `Collector not found` | 采集器不存在 |

---

## 校验采集器最新配置产物（`POST /api/monitoring/collectors/{collector_id}/validate`）

### 1. 接口描述
- **功能说明**：校验指定采集器最新版本配置的 Manifest schema、版本一致性与产物文件完整性。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/collectors/{collector_id}/validate`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Path | 是 | `string` | 采集器 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"collector_id": string, "config_version": integer, "valid": boolean, "errors": string[], "status": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/collectors/collector-local/validate" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/collectors/collector-local/validate")
print(resp.data)
```
- **成功响应示例**：
```json
{ "collector_id": "collector-local", "config_version": 5, "valid": true, "errors": [], "status": "APPLIED" }
```
- **失败响应示例（404）**：
```json
{ "detail": "Collector configuration not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Collector not found` / `Collector configuration not found` | 采集器或其配置版本不存在 |

---

## 查询监控采集计划列表（`GET /api/monitoring/collection-plans`）

### 1. 接口描述
- **功能说明**：列出全部监控采集计划（含解析后的 `config` 及 `is_canonical` 基线标识）。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/collection-plans`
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
curl -sS "https://<nexora-host>/api/monitoring/collection-plans" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/collection-plans")
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "plan-generic-ifmib", "name": "SNMP 基线采集计划", "is_canonical": true, "enabled": 1, "config": { "modules": [] } }] }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 预览采集计划设备覆盖范围（`GET /api/monitoring/collection-plans/{plan_id}/preview`）

### 1. 接口描述
- **功能说明**：只读计算指定采集计划在当前用户授权设备范围中的命中数、变体命中分布与未匹配设备数。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 过滤设备。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/collection-plans/{plan_id}/preview`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `plan_id` | Path | 是 | `string` | 采集计划 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"plan": object, "preview": "read-only"}`（`plan.coverage` 含 `target_count`、`variant_hits`、`unmatched_online_devices`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/collection-plans/plan-generic-ifmib/preview" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/collection-plans/plan-generic-ifmib/preview")
print(resp.data)
```
- **成功响应示例**：
```json
{ "plan": { "id": "plan-generic-ifmib", "coverage": { "target_count": 32, "variant_hits": { "if_mib_generic": 32 }, "unmatched_online_devices": 0 } }, "preview": "read-only" }
```
- **失败响应示例（404）**：
```json
{ "detail": "Collection plan not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Collection plan not found` | 采集计划不存在 |

---

## 编译预检监控采集计划（`POST /api/monitoring/collection-plans/{plan_id}/compile-test`）

### 1. 接口描述
- **功能说明**：在不落库也不下发的情况下预检采集计划引用模块/变体状态、抓取间隔与超时预算以及目标设备匹配错误。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/collection-plans/{plan_id}/compile-test`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `plan_id` | Path | 是 | `string` | 采集计划 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"plan_id": string, "valid": boolean, "errors": string[], "warnings": string[], "module_count": integer, "exporter_budgets": object[], "target_count": integer \| null, "targets": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/collection-plans/plan-generic-ifmib/compile-test" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/collection-plans/plan-generic-ifmib/compile-test")
print(resp.data)
```
- **成功响应示例**：
```json
{ "plan_id": "plan-generic-ifmib", "valid": true, "errors": [], "warnings": [], "module_count": 1, "exporter_budgets": [], "target_count": null, "targets": [] }
```
- **失败响应示例（404）**：
```json
{ "detail": "Collection plan not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Collection plan not found` | 采集计划不存在 |

---

## 创建监控采集计划（`POST /api/monitoring/collection-plans`）

### 1. 接口描述
- **功能说明**：创建一条监控采集计划记录，并写入 `MONITORING_PLAN_CREATED` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/collection-plans`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 计划名称（`1..160`） |
| `cli_platform` | Body | 否 | `string` | 目标 CLI 平台（默认 `""`） |
| `description` | Body | 否 | `string` | 描述（默认 `""`） |
| `config` | Body | 否 | `object` | 采集计划 JSON 配置（含 `modules`、`target_scope`、`target_ips`、`device_ids` 等，默认 `{}`） |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `id`、`name`、`cli_platform`、`description`、`config`、`enabled`、`created_at`、`updated_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/collection-plans" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "Core Switch 30s Plan", "cli_platform": "h3c_comware", "config": {"modules": []}, "enabled": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/monitoring/collection-plans",
    json_body={'name': 'Core Switch 30s Plan',
     'cli_platform': 'h3c_comware',
     'config': {'modules': []},
     'enabled': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "plan-a1b2c3", "name": "Core Switch 30s Plan", "cli_platform": "h3c_comware", "enabled": true }
```
- **失败响应示例（409）**：
```json
{ "detail": "Collection plan already exists or is invalid: duplicate key" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `409` | `Collection plan already exists or is invalid: ...` | 名称冲突或数据库约束失败 |

---

## 更新监控采集计划（`PUT /api/monitoring/collection-plans/{plan_id}`）

### 1. 接口描述
- **功能说明**：全量更新指定监控采集计划，并记录 `MONITORING_PLAN_UPDATED` 审计事件。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：请求体复用 `PlanRequest`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/monitoring/collection-plans/{plan_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `plan_id` | Path | 是 | `string` | 采集计划 ID |
| `name` | Body | 是 | `string` | 计划名称（`1..160`） |
| `cli_platform` / `description` / `config` / `enabled` | Body | 否 | `object` | 其余字段与 `POST /api/monitoring/collection-plans` 相同 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（更新后的计划对象）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/monitoring/collection-plans/plan-a1b2c3" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "Core Switch 30s Plan", "cli_platform": "h3c_comware", "config": {"modules": []}, "enabled": false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/monitoring/collection-plans/plan-a1b2c3",
    json_body={'name': 'Core Switch 30s Plan',
     'cli_platform': 'h3c_comware',
     'config': {'modules': []},
     'enabled': False},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "plan-a1b2c3", "name": "Core Switch 30s Plan", "enabled": false }
```
- **失败响应示例（404）**：
```json
{ "detail": "Collection plan not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Collection plan not found` | 计划不存在 |
| `409` | `Collection plan update failed: ...` | 约束冲突 |

---

## 应用并下发监控采集计划（`POST /api/monitoring/collection-plans/{plan_id}/apply`）

### 1. 接口描述
- **功能说明**：对当前用户可见且启用的全部采集器依次执行编译（`compile_collector`）与发布（`publish_collector`），使最新计划生效并写入审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验所涉及采集器修改作用域。
- **限额与约束**：无可用启用采集器时返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/collection-plans/{plan_id}/apply`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `plan_id` | Path | 是 | `string` | 采集计划 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"plan_id": string, "status": "APPLIED", "collectors": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/collection-plans/plan-generic-ifmib/apply" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/collection-plans/plan-generic-ifmib/apply")
print(resp.data)
```
- **成功响应示例**：
```json
{ "plan_id": "plan-generic-ifmib", "status": "APPLIED", "collectors": [{ "collector_id": "collector-local", "config_version": 6, "status": "APPLIED", "assignment_count": 32 }] }
```
- **失败响应示例（409）**：
```json
{ "detail": "No enabled collector is available" }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / Detail | 说明 |
|---|---|---|
| `404` | `Collection plan not found` | 计划不存在 |
| `409` | `No enabled collector is available` | 无可见且启用的采集器 |
| `503` / 其他 | `PLAN_APPLY_FAILED` | 编译或发布某个采集器失败 |

---

## 删除监控采集计划（`DELETE /api/monitoring/collection-plans/{plan_id}`）

### 1. 接口描述
- **功能说明**：删除指定非基线采集计划及其关联的 `PLAN` 类型分配，并自动重编译/重发可见采集器以使受影响设备回退至基线采集。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：禁止删除标准基线计划（`plan-generic-ifmib` / `SNMP 基线采集计划`）。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/monitoring/collection-plans/{plan_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `plan_id` | Path | 是 | `string` | 采集计划 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"id": string, "deleted": true, "removed_assignment_count": integer, "collectors": object[]}`（重发异常时额外含 `republish_error`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/monitoring/collection-plans/plan-custom-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/monitoring/collection-plans/plan-custom-01")
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "plan-custom-01", "deleted": true, "removed_assignment_count": 4, "collectors": [{ "collector_id": "collector-local", "config_version": 7, "status": "APPLIED" }] }
```
- **失败响应示例（409）**：
```json
{ "detail": "The canonical SNMP baseline plan cannot be deleted" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Collection plan not found` | 计划不存在 |
| `409` | `The canonical SNMP baseline plan cannot be deleted` | 不允许删除默认基线计划 |

---

## 查询监控采集分配列表（`GET /api/monitoring/assignments`）

### 1. 接口描述
- **功能说明**：列出授权范围内已编译的设备采集分配记录（不含明文凭据，仅含 `auth_alias`）。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 过滤设备。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/assignments`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Query | 否 | `string \| null` | 按采集器 ID 过滤 |
| `asset_id` | Query | 否 | `string \| null` | 按资产 ID 或设备 ID 过滤 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/assignments?collector_id=collector-local" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/assignments", params={'collector_id': 'collector-local'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "asg-01", "asset_id": "ast-01", "collector_id": "collector-local", "module_variant_id": "variant-01", "interval_seconds": 60, "enabled": 1 }] }
```
- **失败响应示例（401）**：
```json
{ "detail": "Not authenticated" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询单设备采集分配列表（`GET /api/monitoring/devices/{device_id}/assignments`）

### 1. 接口描述
- **功能说明**：按设备 ID 或资产 ID 解析可见性并返回该设备对应的全部采集分配记录。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/devices/{device_id}/assignments`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID 或资产 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/devices/dev-01/assignments" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/devices/dev-01/assignments")
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "asg-01", "asset_id": "ast-01", "collector_id": "collector-local", "enabled": 1 }] }
```
- **失败响应示例（404）**：
```json
{ "detail": "Device not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Device not found` | 设备不存在或超出授权范围 |

---

## 查询设备原生 SNMP 硬件发现状态（`GET /api/monitoring/devices/{device_id}/snmp-discovery`）

### 1. 接口描述
- **功能说明**：返回指定设备的厂商/平台/型号/版本识别信息以及原生 Python SNMP 轮询器的硬件传感器发现历史与活跃传感器数量。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：最近发现记录最多返回 20 条。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/devices/{device_id}/snmp-discovery`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID 或资产 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `device_id`、`status`（`discovered` / `partial` / `failed` / `not_supported` / `not_run`）、`engine`、`reason`、`identity`、`hardware_discovery: {last_run_at, active_sensor_count, component_classes, runs}`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/devices/dev-01/snmp-discovery" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/devices/dev-01/snmp-discovery")
print(resp.data)
```
- **成功响应示例**：
```json
{ "device_id": "dev-01", "status": "discovered", "engine": "nexora_python_snmp_poller", "hardware_discovery": { "active_sensor_count": 8, "component_classes": ["fan", "psu", "temperature"], "runs": [] } }
```
- **失败响应示例（404）**：
```json
{ "detail": "Device not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Device not found` | 设备不存在或超出授权范围 |

---

## 预览单设备采集分配结果（`POST /api/monitoring/devices/{device_id}/preview-assignments`）

### 1. 接口描述
- **功能说明**：只读模拟为指定设备编译生成的采集分配列表（不落库、不触发下发）。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/devices/{device_id}/preview-assignments`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID 或资产 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"device_id": string, "items": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/devices/dev-01/preview-assignments" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/devices/dev-01/preview-assignments")
print(resp.data)
```
- **成功响应示例**：
```json
{ "device_id": "dev-01", "items": [{ "module_variant_id": "variant-01", "interval_seconds": 60 }] }
```
- **失败响应示例（404）**：
```json
{ "detail": "Device not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Device not found` | 设备不存在或越权 |
| `422` | 编译错误消息 | 设备配置或规则编译异常 |

---

## 编译采集器配置产物（`POST /api/monitoring/collectors/{collector_id}/compile`）

### 1. 接口描述
- **功能说明**：汇总指定采集器可见的 SNMP 设备、服务器目标、采集计划与凭据别名，生成校验通过的新版本产物并持久化快照；若校验和与最新版本完全一致则直接返回 `UNCHANGED` 复用。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：已禁用的非主本地采集器禁止编译（`409`）；非法目标会被隔离并自动写入 `skipped_devices` 与触发告警。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/collectors/{collector_id}/compile`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`（可选）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Path | 是 | `string` | 采集器 ID |
| `config_version` | Body | 否 | `integer \| null` | 可选显式指定版本号（`>= 1`，不传则自动递增） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"status": "COMPILED" \| "UNCHANGED", "collector_id": string, "config_version": integer, "assignment_count": integer, "manifest": object, "artifact_path": string, "skipped_devices": object[]}`（`UNCHANGED` 时额外含 `already_applied`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/collectors/collector-local/compile" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/collectors/collector-local/compile", json_body={})
print(resp.data)
```
- **成功响应示例**：
```json
{ "status": "COMPILED", "collector_id": "collector-local", "config_version": 6, "assignment_count": 32, "skipped_devices": [] }
```
- **失败响应示例（422）**：
```json
{ "detail": { "code": "COMPILE_FAILED", "errors": ["MISSING_VARIANT"] } }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / Detail | 说明 |
|---|---|---|
| `404` | `Collector not found` | 采集器不存在 |
| `409` | `Disabled non-primary collectors cannot be compiled` | 非主本地采集器处于禁用状态 |
| `422` | `COMPILE_FAILED` 或 `CompileError` 消息 | 分配或产物校验失败 |
| `500` | `Config compile failed: ...` | 编译异常 |

---

## 回滚采集器配置至上一版本（`POST /api/monitoring/collectors/{collector_id}/rollback`）

### 1. 接口描述
- **功能说明**：原子回滚指定采集器配置产物至上一有效版本（`APPLIED` / `COMPILED`），还原目标分配并重载主本地 `snmp_exporter` 与 `vmagent`，同时写入审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：进程内按 `collector_id` 加互斥锁；至少需要 2 个历史版本且产物文件完备。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/collectors/{collector_id}/rollback`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Path | 是 | `string` | 采集器 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"status": "ROLLED_BACK", "collector_id": string, "config_version": integer, "assignments_restored": boolean, "restored_assignment_count": integer, "snmp_exporter_reload": boolean \| null, "vmagent_reload": boolean \| null, "reload_status": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/collectors/collector-local/rollback" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/collectors/collector-local/rollback")
print(resp.data)
```
- **成功响应示例**：
```json
{ "status": "ROLLED_BACK", "collector_id": "collector-local", "config_version": 5, "assignments_restored": true, "restored_assignment_count": 32, "snmp_exporter_reload": true, "vmagent_reload": true }
```
- **失败响应示例（409）**：
```json
{ "detail": "No previous collector configuration is available" }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / Detail | 说明 |
|---|---|---|
| `404` | `Collector not found` | 采集器不存在 |
| `409` | `No previous collector configuration is available` / `COLLECTOR_ARTIFACT_MISSING_RECOMPILE_REQUIRED` / `COLLECTOR_VERSION_CHANGED_CONCURRENTLY` | 无历史版本、产物缺失或并发版本变更 |
| `503` | `SNMP_EXPORTER_RELOAD_PENDING` / `VMAGENT_RELOAD_PENDING` | 产物已切换但运行组件热重载未完成 |

---

## 查询采集器历史配置版本（`GET /api/monitoring/collectors/{collector_id}/configs`）

### 1. 接口描述
- **功能说明**：按 `config_version` 倒序返回指定采集器的全部编译/发布/回滚版本记录及 `manifest`。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/collectors/{collector_id}/configs`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Path | 是 | `string` | 采集器 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/collectors/collector-local/configs" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/collectors/collector-local/configs")
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "config-01", "collector_id": "collector-local", "config_version": 6, "status": "APPLIED", "manifest": {} }] }
```
- **失败响应示例（404）**：
```json
{ "detail": "Collector not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Collector not found` | 采集器不存在 |

---

## 获取采集器目标快照（`GET /api/monitoring/collectors/{collector_id}/snapshot`）

### 1. 接口描述
- **功能说明**：返回指定采集器最新（优先 Last Known Good）的目标配置快照与校验和。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/collectors/{collector_id}/snapshot`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Path | 是 | `string` | 采集器 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"collector_id": string, "config_version": integer, "checksum": string, "is_last_known_good": integer, "created_at": string, "targets": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/collectors/collector-local/snapshot" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/collectors/collector-local/snapshot")
print(resp.data)
```
- **成功响应示例**：
```json
{ "collector_id": "collector-local", "config_version": 6, "is_last_known_good": 1, "targets": [] }
```
- **失败响应示例（404）**：
```json
{ "detail": "Collector target snapshot not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Collector not found` / `Collector target snapshot not found` | 采集器或其目标快照不存在 |

---

## 发布采集器最新配置版本（`POST /api/monitoring/collectors/{collector_id}/publish`）

### 1. 接口描述
- **功能说明**：将指定采集器最新编译版本发布到运行时目录，对主本地采集器触发 `snmp_exporter` 与 `vmagent` 热重载，并更新 Last Known Good 快照与审计日志。
- **鉴权与权限**：需要 `Operator` 及以上角色。
- **限额与约束**：禁止发布已回滚（`ROLLED_BACK`）的最新版本或未编译状态；热重载失败返回 `503`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/collectors/{collector_id}/publish`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Path | 是 | `string` | 采集器 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"status": "APPLIED", "collector_id": string, "config_version": integer, "snmp_exporter_reload": boolean \| null, "vmagent_reload": boolean \| null, "reload_status": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/collectors/collector-local/publish" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/collectors/collector-local/publish")
print(resp.data)
```
- **成功响应示例**：
```json
{ "status": "APPLIED", "collector_id": "collector-local", "config_version": 6, "snmp_exporter_reload": true, "vmagent_reload": true }
```
- **失败响应示例（409）**：
```json
{ "detail": "Compile a collector configuration before publishing" }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / Detail | 说明 |
|---|---|---|
| `404` | `Collector not found` | 采集器不存在 |
| `409` | `Compile a collector configuration before publishing` / `LATEST_VERSION_ROLLED_BACK` / `COLLECTOR_ARTIFACT_MISSING_RECOMPILE_REQUIRED` / `COLLECTOR_VERSION_CHANGED_CONCURRENTLY` | 未编译、已回滚、产物缺失或并发冲突 |
| `422` | ArtifactStore 错误 | 发布产物校验失败 |
| `503` | `SNMP_EXPORTER_RELOAD_PENDING` / `VMAGENT_RELOAD_PENDING` | 运行组件重载未完成 |

---

## 查询资产最新指标值（`GET /api/monitoring/metrics/latest`）

### 1. 接口描述
- **功能说明**：从当前或指定指标后端查询单个资产指定指标的最新瞬时值。
- **鉴权与权限**：需要 `Viewer` 及以上角色，校验 `asset_id` 可见性。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/metrics/latest`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Query | 是 | `string` | 资产 ID 或设备 ID |
| `metric_key` | Query | 是 | `string` | 指标键（如 `cpu_usage_percent`） |
| `provider` | Query | 否 | `string \| null` | 可选后端覆盖（`native` / `shadow` / `victoriametrics`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（后端返回的标准即时指标响应）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/metrics/latest?asset_id=dev-01&metric_key=cpu_usage_percent" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/monitoring/metrics/latest",
    params={'asset_id': 'dev-01', 'metric_key': 'cpu_usage_percent'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "status": "success", "provider": "native", "data": [] }
```
- **失败响应示例（404）**：
```json
{ "detail": "Device not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Device not found` | 资产/设备不存在或不可见 |
| `422` | 后端校验错误 | 不支持的 `provider` 或参数非法 |

---

## 查询资产区间时序指标（`GET /api/monitoring/metrics/range`）

### 1. 接口描述
- **功能说明**：从指标后端查询单个资产在指定小时数与步长下的历史时间序列。
- **鉴权与权限**：需要 `Viewer` 及以上角色，校验 `asset_id` 可见性。
- **限额与约束**：`hours` 范围 `1..720`（默认 `24`），`step_seconds` 范围 `1..86400`（默认 `60`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/metrics/range`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Query | 是 | `string` | 资产 ID 或设备 ID |
| `metric_key` | Query | 是 | `string` | 指标键 |
| `hours` | Query | 否 | `integer` | 回溯小时数，默认 `24`，范围 `1..720` |
| `step_seconds` | Query | 否 | `integer` | 采样步长（秒），默认 `60`，范围 `1..86400` |
| `provider` | Query | 否 | `string \| null` | 可选指标后端 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（标准区间时序响应）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/metrics/range?asset_id=dev-01&metric_key=interface_rx_bps&hours=24&step_seconds=60" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/monitoring/metrics/range",
    params={'asset_id': 'dev-01', 'metric_key': 'interface_rx_bps', 'hours': 24, 'step_seconds': 60},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "status": "success", "provider": "native", "data": [] }
```
- **失败响应示例（422）**：
```json
{ "detail": [{"loc": ["query", "hours"], "msg": "Input should be less than or equal to 720"}] }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Device not found` | 资产不存在或越权 |
| `422` | 后端校验错误 | 不支持的 `provider` 或参数越界 |

---

## 查询设备级最新指标快捷入口（`GET /api/monitoring/metrics/device`）

### 1. 接口描述
- **功能说明**：`GET /api/monitoring/metrics/latest` 的设备语义快捷封装，`metric_key` 默认 `cpu_usage_percent`。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/metrics/device`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Query | 是 | `string` | 资产 ID 或设备 ID |
| `metric_key` | Query | 否 | `string` | 指标键，默认 `cpu_usage_percent` |
| `provider` | Query | 否 | `string \| null` | 可选指标后端 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（同 `GET /api/monitoring/metrics/latest`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/metrics/device?asset_id=dev-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/metrics/device", params={'asset_id': 'dev-01'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "status": "success", "provider": "native", "data": [] }
```
- **失败响应示例（404）**：
```json
{ "detail": "Device not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Device not found` | 设备不存在或越权 |

---

## 查询接口级历史指标快捷入口（`GET /api/monitoring/metrics/interface`）

### 1. 接口描述
- **功能说明**：`GET /api/monitoring/metrics/range` 的接口语义快捷封装，`metric_key` 默认 `interface_rx_bps`。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`hours` 范围 `1..720`（默认 `24`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/metrics/interface`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Query | 是 | `string` | 资产 ID 或设备 ID |
| `metric_key` | Query | 否 | `string` | 指标键，默认 `interface_rx_bps` |
| `hours` | Query | 否 | `integer` | 回溯小时数，默认 `24`，范围 `1..720` |
| `provider` | Query | 否 | `string \| null` | 可选指标后端 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（同 `GET /api/monitoring/metrics/range`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/metrics/interface?asset_id=dev-01&hours=12" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/metrics/interface", params={'asset_id': 'dev-01', 'hours': 12})
print(resp.data)
```
- **成功响应示例**：
```json
{ "status": "success", "provider": "native", "data": [] }
```
- **失败响应示例（404）**：
```json
{ "detail": "Device not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Device not found` | 设备不存在或越权 |

---

## 查询指标新鲜度与可用性（`GET /api/monitoring/metrics/availability`）

### 1. 接口描述
- **功能说明**：检查指定资产与指标在给定时间窗口内是否存在可用采样数据。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：`window_seconds` 范围 `1..86400`（默认 `300`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/metrics/availability`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Query | 是 | `string` | 资产 ID 或设备 ID |
| `metric_key` | Query | 是 | `string` | 指标键 |
| `provider` | Query | 否 | `string \| null` | 可选指标后端 |
| `window_seconds` | Query | 否 | `integer` | 检测窗口秒数，默认 `300`，范围 `1..86400` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（包含可用性判定与新鲜度明细）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/metrics/availability?asset_id=dev-01&metric_key=cpu_usage_percent&window_seconds=300" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/monitoring/metrics/availability",
    params={'asset_id': 'dev-01', 'metric_key': 'cpu_usage_percent', 'window_seconds': 300},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "asset_id": "dev-01", "metric_key": "cpu_usage_percent", "available": true, "window_seconds": 300 }
```
- **失败响应示例（404）**：
```json
{ "detail": "Device not found" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Device not found` | 资产不存在或越权 |
| `422` | 校验错误 | 不支持的 `provider` 或参数越界 |

---

## 查询采集健康度明细与汇总（`GET /api/monitoring/collection-health`）

### 1. 接口描述
- **功能说明**：融合数据库分配记录、本地 `vmagent` 活跃目标抓取健康以及 Python SNMP 硬件传感器状态，输出分级采集健康度明细和汇总统计。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 过滤设备。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/collection-health`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collector_id` | Query | 否 | `string \| null` | 按采集器 ID 过滤 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[], "summary": object, "provider": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/collection-health?collector_id=collector-local" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/collection-health", params={'collector_id': 'collector-local'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [], "summary": { "total": 0, "healthy": 0 }, "provider": "native" }
```
- **失败响应示例（503）**：
```json
{ "detail": "HARDWARE_STATUS_UNAVAILABLE" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `503` | `HARDWARE_STATUS_UNAVAILABLE` | 硬件采集状态表查询异常 |

---

## 查询监控报表数据（schema v2）（`GET /api/monitoring/reports/data`）

### 1. 接口描述
- **功能说明**：按 `report_type` 查询接口、设备或外网拨测报表数据，附带明确的数据源质量状态（`data_source_status`: `empty_scope` / `no_matching_records` / `no_data` / `stale` / `error` / `partial` / `current`）。
- **鉴权与权限**：需要 `Viewer` 及以上角色，强制按 `asset:view` 作用域过滤。
- **限额与约束**：`report_type` 仅支持 `interfaces`（默认）、`devices`、`outbound`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/reports/data`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `report_type` | Query | 否 | `string` | 报表类型：`interfaces`（默认）/ `devices` / `outbound` |
| `keyword` / `vendor` / `site` / `role` / `status` / `isp` / `target_type` | Query | 否 | `string \| null` | 文本筛选条件 |
| `min_util` | Query | 否 | `number \| null` | 最小带宽利用率筛选 |
| `has_errors` / `high_load_only` | Query | 否 | `boolean \| null` | 布尔筛选标志 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`object`（含 `items`、`summary`、`schema_version: 2`、`queried_at`、`scope_restricted`、`empty_scope`、`no_matching_records`、`telemetry_error`、`data_source_status`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/reports/data?report_type=interfaces&min_util=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/reports/data", params={'report_type': 'interfaces', 'min_util': '50'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "schema_version": 2, "items": [], "summary": { "total_interfaces": 0 }, "scope_restricted": false, "empty_scope": false, "no_matching_records": true, "telemetry_error": false, "data_source_status": "no_matching_records" }
```
- **失败响应示例（422）**：
```json
{ "detail": "Unsupported monitoring report type" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `403` | `Report authorization scope is unavailable` | 授权范围不可用 |
| `422` | `Unsupported monitoring report type` | 不支持的报表类型 |

---

## 导出接口监控报表（`GET /api/monitoring/export/interfaces`）

### 1. 接口描述
- **功能说明**：按筛选条件生成并下载接口监控报表文件（默认 `xlsx` 格式）。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 过滤。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/export/interfaces`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `format` | Query | 否 | `string` | 导出格式，默认 `xlsx` |
| `keyword` / `vendor` / `site` / `role` / `status` | Query | 否 | `string \| null` | 过滤条件 |
| `min_util` | Query | 否 | `number \| null` | 最小利用率 |
| `has_errors` | Query | 否 | `boolean \| null` | 仅含错包接口 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Disposition: attachment; filename="<filename>"` 及对应 `Content-Type`。
- **响应体**：二进制报表文件流。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -OJ "https://<nexora-host>/api/monitoring/export/interfaces?format=xlsx" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/export/interfaces", params={'format': 'xlsx'})
print(resp.status_code, len(resp.raw_body))
```
- **成功响应示例**：返回 `200 OK` 二进制文件内容（`Content-Disposition: attachment; filename="interfaces_report.xlsx"`）。
- **失败响应示例（403）**：
```json
{ "detail": "Report authorization scope is unavailable" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `403` | `Report authorization scope is unavailable` | 授权范围不可用 |

---

## 导出设备监控报表（`GET /api/monitoring/export/devices`）

### 1. 接口描述
- **功能说明**：按筛选条件生成并下载设备监控报表文件（默认 `xlsx`）。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 过滤。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/export/devices`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `format` | Query | 否 | `string` | 导出格式，默认 `xlsx` |
| `keyword` / `vendor` / `site` / `role` / `status` | Query | 否 | `string \| null` | 过滤条件 |
| `high_load_only` | Query | 否 | `boolean \| null` | 仅高负载设备 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Disposition: attachment; filename="<filename>"`。
- **响应体**：二进制报表文件流。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -OJ "https://<nexora-host>/api/monitoring/export/devices?format=xlsx&high_load_only=true" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/export/devices", params={'format': 'xlsx', 'high_load_only': True})
print(resp.status_code, len(resp.raw_body))
```
- **成功响应示例**：返回 `200 OK` 二进制文件内容（`Content-Disposition: attachment; filename="devices_report.xlsx"`）。
- **失败响应示例（403）**：
```json
{ "detail": "Report authorization scope is unavailable" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `403` | `Report authorization scope is unavailable` | 授权范围不可用 |

---

## 导出外网拨测监控报表（`GET /api/monitoring/export/outbound`）

### 1. 接口描述
- **功能说明**：按筛选条件生成并下载外网拨测报表文件（默认 `xlsx`）。
- **鉴权与权限**：需要 `Viewer` 及以上角色。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/export/outbound`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `format` | Query | 否 | `string` | 导出格式，默认 `xlsx` |
| `keyword` / `isp` / `target_type` | Query | 否 | `string \| null` | 过滤条件 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Disposition: attachment; filename="<filename>"`。
- **响应体**：二进制报表文件流。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -OJ "https://<nexora-host>/api/monitoring/export/outbound?format=xlsx" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/export/outbound", params={'format': 'xlsx'})
print(resp.status_code, len(resp.raw_body))
```
- **成功响应示例**：返回 `200 OK` 二进制文件内容（`Content-Disposition: attachment; filename="outbound_report.xlsx"`）。
- **失败响应示例（403）**：
```json
{ "detail": "Report authorization scope is unavailable" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `403` | `Report authorization scope is unavailable` | 授权范围不可用 |

---

## 查询 Native 与 VictoriaMetrics Shadow 对比记录（`GET /api/monitoring/shadow-comparisons`）

### 1. 接口描述
- **功能说明**：按采样时间倒序查询原生指标后端与 VictoriaMetrics 之间的双轨对比偏差记录。
- **鉴权与权限**：需要 `Viewer` 及以上角色，按 `asset:view` 过滤设备。
- **限额与约束**：`limit` 范围 `1..1000`（默认 `100`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/monitoring/shadow-comparisons`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Query | 否 | `string \| null` | 资产 ID 或设备 ID 过滤 |
| `metric_key` | Query | 否 | `string \| null` | 指标键过滤 |
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `100`，范围 `1..1000` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"items": object[]}`（含 `id`、`asset_id`、`metric_key`、`native_value`、`vm_value`、`delta`、`tolerance`、`status`、`sampled_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/monitoring/shadow-comparisons?asset_id=dev-01&limit=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/monitoring/shadow-comparisons", params={'asset_id': 'dev-01', 'limit': 50})
print(resp.data)
```
- **成功响应示例**：
```json
{ "items": [{ "id": "sc-01", "asset_id": "ast-01", "metric_key": "cpu_usage_percent", "native_value": 24.5, "vm_value": 24.5, "delta": 0.0, "tolerance": 0.5, "status": "MATCH" }] }
```
- **失败响应示例（422）**：
```json
{ "detail": [{"loc": ["query", "limit"], "msg": "Input should be less than or equal to 1000"}] }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 手动触发单资产 Shadow 指标对比（`POST /api/monitoring/shadow-comparisons/run`）

### 1. 接口描述
- **功能说明**：对指定资产立即执行一次 Native 与 VictoriaMetrics 指标对比并返回逐项偏差结果。
- **鉴权与权限**：需要 `Operator` 及以上角色，校验 `asset_id` 可见性。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/monitoring/shadow-comparisons/run`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Query | 是 | `string` | 资产 ID 或设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"asset_id": string, "items": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/monitoring/shadow-comparisons/run?asset_id=dev-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/monitoring/shadow-comparisons/run", params={'asset_id': 'dev-01'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "asset_id": "dev-01", "items": [{ "metric_key": "cpu_usage_percent", "status": "MATCH", "delta": 0.0 }] }
```
- **失败响应示例（500）**：
```json
{ "detail": "Shadow provider is unavailable" }
```

### 6. 业务错误码

| HTTP 状态码 | Detail | 说明 |
|---|---|---|
| `404` | `Device not found` | 资产不存在或越权 |
| `500` | `Shadow provider is unavailable` | Shadow 对比后端不可用 |
