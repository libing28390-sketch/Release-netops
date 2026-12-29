# Playbook 编排与执行接口

本文件覆盖 `backend/api/playbooks/routes.py`（`playbooks_router`，在 `backend/core/app_bootstrap.py` 中以 `prefix="/api"` 挂载）的全部 **28** 条路由（27 条 HTTP + 1 条 WebSocket）。

> 公共鉴权、RBAC、租户隔离、错误响应信封与脱敏规范见 [authentication.md](../../authentication.md) 与 [error-codes.md](../../error-codes.md)。
>
> **关键运行限额（`routes.py`）**：
> - `MAX_EXECUTION_DEVICES = 200`
> - `MAX_EXECUTION_CONCURRENCY = 20`
> - `MAX_EXECUTION_VARIABLES = 64`
> - `MAX_COMMIT_CONFIRMED_TTL = 3600`（秒）

---

## 查询 Playbook 支持平台列表（`GET /api/playbooks/platforms`）

### 1. 接口描述
- **功能说明**：返回 Playbook 编排引擎支持的设备平台字典/列表（`PLATFORMS`）。
- **鉴权与权限**：需持有 `playbook:view` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/playbooks/platforms`
- **请求头**：无特有请求头（携带 `Authorization: Bearer <jwt_token>`）。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object[]`，平台定义列表（来源 `builtin_scenarios.PLATFORMS`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/playbooks/platforms" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/playbooks/platforms")
print(resp.data)
```
- **成功响应示例（200）**：
```json
[
  {"id": "cisco_ios", "label": "Cisco IOS"},
  {"id": "h3c_comware", "label": "H3C Comware"}
]
```
- **失败响应示例（403）**：
```json
{
  "detail": "Forbidden"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 Playbook 场景列表（`GET /api/playbooks/scenarios`）

### 1. 接口描述
- **功能说明**：返回内置场景与当前租户（全局管理员可见全部租户）的自定义场景合并列表。
- **鉴权与权限**：需持有 `playbook:view` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/playbooks/scenarios`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object[]`，场景对象数组（含 `id`、`name`、`name_zh`、`description`、`category`、`risk`、`supported_platforms`、`default_platform`、`variables`、`platform_phases` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/playbooks/scenarios" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/playbooks/scenarios")
print(resp.data)
```
- **成功响应示例（200）**：
```json
[
  {
    "id": "vlan-setup",
    "name": "VLAN Provisioning",
    "risk": "medium",
    "supported_platforms": ["h3c_comware", "cisco_ios"],
    "default_platform": "h3c_comware"
  }
]
```
- **失败响应示例（403）**：
```json
{
  "detail": "Forbidden"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建自定义 Playbook 场景（`POST /api/playbooks/scenarios`）

### 1. 接口描述
- **功能说明**：创建自定义 Playbook 场景。所有阶段步骤必须通过受控动作校验（启用平台注册表时禁止原始未绑定命令），写入 `SCENARIO_CREATE` 审计事件。
- **鉴权与权限**：需持有 `playbook:create` 权限。
- **限额与约束**：`name` 与 `supported_platforms` 不能为空；`platform_phases` 必须包含 `default_platform`；`id` 不能与现有场景重复。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/playbooks/scenarios`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `id` | Body | 否 | `string` | 场景 ID，省略时自动生成 `custom-<10位hex>` |
| `name` | Body | 是 | `string` | 场景英文/主名称 |
| `name_zh` | Body | 否 | `string` | 中文名称，默认同 `name` |
| `description` | Body | 否 | `string` | 描述，默认 `""` |
| `description_zh` | Body | 否 | `string` | 中文描述，默认同 `description` |
| `category` | Body | 否 | `string` | 分类，默认 `"Custom"` |
| `icon` | Body | 否 | `string` | 图标字符，默认 `"🧩"` |
| `risk` | Body | 否 | `string` | 风险等级，默认 `"medium"` |
| `supported_platforms` | Body | 是 | `string[]` | 支持的平台列表（至少 1 项） |
| `default_platform` | Body | 否 | `string` | 默认平台，默认取 `supported_platforms[0]` |
| `variables` | Body | 否 | `object[]` | 变量定义列表，默认 `[]` |
| `platform_phases` | Body | 是 | `object` | 各平台阶段步骤定义映射（须包含 `default_platform`） |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：`object`，创建后的场景文档（含 `is_custom: true`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/playbooks/scenarios" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "id": "custom-port-check",
    "name": "Port Status Check",
    "risk": "low",
    "supported_platforms": ["h3c_comware"],
    "default_platform": "h3c_comware",
    "platform_phases": {
      "h3c_comware": {
        "execute": [{"action_code": "interface.brief"}]
      }
    }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/playbooks/scenarios",
    json_body={'id': 'custom-port-check',
     'name': 'Port Status Check',
     'risk': 'low',
     'supported_platforms': ['h3c_comware'],
     'default_platform': 'h3c_comware',
     'platform_phases': {'h3c_comware': {'execute': [{'action_code': 'interface.brief'}]}}},
)
print(resp.data)
```
- **成功响应示例（201）**：
```json
{
  "id": "custom-port-check",
  "name": "Port Status Check",
  "name_zh": "Port Status Check",
  "category": "Custom",
  "risk": "low",
  "supported_platforms": ["h3c_comware"],
  "default_platform": "h3c_comware",
  "is_custom": true
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Scenario id already exists"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_PLAYBOOK_DEFINITION` | 缺名称/平台/默认平台阶段，或包含非法原始命令（含 `errors` 详情） |
| `409` | `SCENARIO_EXISTS` | 场景 ID 已存在 |

---

## 查询近 24 小时 Playbook 失败摘要（`GET /api/playbooks/summary`）

### 1. 接口描述
- **功能说明**：统计近 24 小时内授权范围内的 Playbook 执行失败次数及最近失败时间（自动排除配置备份即时任务 `instant` / `Config Backup · %`）。
- **鉴权与权限**：需持有 `playbook:view` 与 `asset:view` 权限；指定具体 `site_id` 时额外校验站点范围。
- **限额与约束**：仅统计 `window_hours = 24` 内记录。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/playbooks/summary`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 站点 ID，默认 `"all"`（全部授权站点） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 固定 `"ready"` |
| `failed_count` | `integer` | 近 24 小时失败执行数 |
| `latest_failure_at` | `string \| null` | 最近一次失败时间（ISO-8601） |
| `window_hours` | `integer` | 统计窗口小时数（`24`） |
| `as_of` | `string` | 统计截止时间（UTC ISO-8601） |
| `scope` | `object` | `{site_id, kind}`（`kind` 为 `"site"` 或 `"all_authorized_sites"`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/playbooks/summary?site_id=all" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/playbooks/summary", params={'site_id': 'all'})
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "status": "ready",
  "failed_count": 2,
  "latest_failure_at": "2026-12-29T05:10:00+00:00",
  "window_hours": 24,
  "as_of": "2026-12-29T06:00:00+00:00",
  "scope": {"site_id": "all", "kind": "all_authorized_sites"}
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "A tenant assignment is required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `FORBIDDEN` | 缺少租户分配或超出站点/资产查看范围 |

---

## 查询 Playbook 执行记录列表（`GET /api/playbooks`）

### 1. 接口描述
- **功能说明**：分页查询当前用户授权可见的 Playbook 执行记录，结果按时间倒序排列并接入短时读缓存（`playbooks`）。
- **鉴权与权限**：需持有 `playbook:view` 权限；逐条校验租户及全部目标设备的 `playbook:view` 范围。
- **限额与约束**：`page >= 1`（默认 `1`）；`page_size` 范围 `1..500`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/playbooks`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..500` |
| `status` | Query | 否 | `string` | 状态过滤，默认 `"all"` |
| `scenario` | Query | 否 | `string` | 按场景名称模糊筛选，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 执行记录列表（含 `id`、`scenario_id`、`scenario_name`、`platform`、`device_ids`、`variables`、`status`、`dry_run`、`author`、`concurrency`、`playbook_version_id`、`total_devices`、`success_count`、`failed_count`、`partial_count`、`created_at`、`updated_at`） |
| `total` | `integer` | 授权可见总记录数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/playbooks?page=1&page_size=20&status=completed" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/playbooks", params={'page': '1', 'page_size': '20', 'status': 'completed'})
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "items": [
    {
      "id": "exec-001",
      "scenario_id": "vlan-setup",
      "scenario_name": "VLAN Provisioning",
      "platform": "h3c_comware",
      "status": "completed",
      "total_devices": 2,
      "success_count": 2,
      "failed_count": 0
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
  "detail": "Forbidden"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 Playbook 版本列表（`GET /api/playbooks/{playbook_id}/versions`）

### 1. 接口描述
- **功能说明**：查询指定 `playbook_id` 下的全部版本记录（按 `version_number` 倒序），默认排除执行快照（`status='SNAPSHOT'`）。
- **鉴权与权限**：需持有 `playbook:view` 权限；租户隔离启用时非管理员仅可见本租户及公共（`tenant_id IS NULL`）版本。
- **限额与约束**：`playbook_id` 须匹配 `^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/playbooks/{playbook_id}/versions`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `playbook_id` | Path | 是 | `string` | Playbook 标识 ID |
| `include_snapshots` | Query | 否 | `boolean` | 是否包含执行快照记录，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object[]` | 版本列表（每项已解析 `definition` 与 `validation_result`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/playbooks/vlan-setup/versions?include_snapshots=false" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/playbooks/vlan-setup/versions", params={'include_snapshots': 'false'})
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": [
    {
      "id": "pv-001",
      "playbook_id": "vlan-setup",
      "version_number": 1,
      "status": "PUBLISHED",
      "name": "VLAN Provisioning",
      "definition": {},
      "validation_result": {"valid": true, "errors": []}
    }
  ]
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {"code": "INVALID_PLAYBOOK_ID", "message": "Invalid playbook id"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_PLAYBOOK_ID` | `playbook_id` 格式非法 |
| `403` | `PLAYBOOK_SCOPE_DENIED` | 非管理员缺少租户范围 |

---

## 创建 Playbook 新版本草稿（`POST /api/playbooks/{playbook_id}/versions`）

### 1. 接口描述
- **功能说明**：为指定 `playbook_id` 创建新的不可变递增版本草稿（状态 `DRAFT`），自动计算 `checksum` 并记录 `CREATE` 发布审计日志。
- **鉴权与权限**：需持有 `playbook:create` 权限。
- **限额与约束**：`playbook_id` 须匹配 `^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$`；`name` 最长 200 字符；阶段步骤须通过受控动作校验。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/playbooks/{playbook_id}/versions`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `playbook_id` | Path | 是 | `string` | Playbook 标识 ID |
| `name` | Body | 否 | `string` | 版本名称（最长 200 字符），默认取 `definition.name` 或 `playbook_id` |
| `definition` | Body | 条件必选 | `object` | Playbook 定义对象（须含 `phases` 或 `platform_phases`）；也可直接作为顶层 Body 传入 |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 创建后的版本详情对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/playbooks/custom-port-check/versions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Port Check v1",
    "definition": {
      "platform": "h3c_comware",
      "phases": {"execute": [{"action_code": "interface.brief"}]}
    }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/playbooks/custom-port-check/versions",
    json_body={'name': 'Port Check v1',
     'definition': {'platform': 'h3c_comware',
                    'phases': {'execute': [{'action_code': 'interface.brief'}]}}},
)
print(resp.data)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "pv-002",
    "playbook_id": "custom-port-check",
    "version_number": 1,
    "status": "DRAFT",
    "name": "Port Check v1"
  }
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {"code": "INVALID_PLAYBOOK_DEFINITION", "message": "Playbook definition must include phases"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_PLAYBOOK_ID` | `playbook_id` 格式非法 |
| `400` | `INVALID_PLAYBOOK_DEFINITION` | 缺少 `phases` 或含未受控步骤 |
| `400` | `INVALID_PLAYBOOK_NAME` | 版本名称为空 |
| `403` | `PLAYBOOK_SCOPE_DENIED` | 租户隔离下缺少租户范围 |

---

## 查询 Playbook 版本详情（`GET /api/playbook-versions/{version_id}`）

### 1. 接口描述
- **功能说明**：按 `version_id` 获取单个 Playbook 版本详情（含解析后的 `definition` 与 `validation_result`）。
- **鉴权与权限**：需持有 `playbook:view` 权限且满足租户范围校验。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/playbook-versions/{version_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `version_id` | Path | 是 | `string` | 版本 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 版本详情对象（含 `definition`、`validation_result`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/playbook-versions/pv-002" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/playbook-versions/pv-002")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "id": "pv-002",
    "playbook_id": "custom-port-check",
    "version_number": 1,
    "status": "DRAFT",
    "checksum": "<sha256>",
    "definition": {"platform": "h3c_comware", "phases": {}},
    "validation_result": {}
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {"code": "PLAYBOOK_VERSION_NOT_FOUND", "message": "Playbook version not found"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `PLAYBOOK_SCOPE_DENIED` | 版本超出当前租户范围 |
| `404` | `PLAYBOOK_VERSION_NOT_FOUND` | 版本不存在 |

---

## 更新 Playbook 草稿版本（`PUT /api/playbook-versions/{version_id}`）

### 1. 接口描述
- **功能说明**：原位更新处于 `DRAFT` 状态的 Playbook 版本，使用 `lock_version` 乐观锁防并发覆盖，并将既有 `validation_status` 重置为 `PENDING`。
- **鉴权与权限**：需持有 `playbook:edit_draft` 权限且满足租户范围校验。
- **限额与约束**：仅允许编辑 `DRAFT` 状态版本。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/playbook-versions/{version_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `version_id` | Path | 是 | `string` | 版本 ID |
| `name` | Body | 否 | `string` | 新版本名称（最长 200 字符） |
| `definition` | Body | 条件必选 | `object` | 新定义对象；省略时以顶层 Body 作为定义对象 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 更新后的版本详情对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/playbook-versions/pv-002" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Port Check v1 (updated)",
    "definition": {
      "platform": "h3c_comware",
      "phases": {"execute": [{"action_code": "interface.brief"}]}
    }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/playbook-versions/pv-002",
    json_body={'name': 'Port Check v1 (updated)',
     'definition': {'platform': 'h3c_comware',
                    'phases': {'execute': [{'action_code': 'interface.brief'}]}}},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "id": "pv-002",
    "status": "DRAFT",
    "validation_status": "PENDING",
    "name": "Port Check v1 (updated)"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {"code": "PLAYBOOK_VERSION_IMMUTABLE", "message": "Only DRAFT Playbook versions can be edited"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_PLAYBOOK_DEFINITION` | 定义格式非法或含未受控步骤 |
| `400` | `INVALID_PLAYBOOK_NAME` | 版本名称为空 |
| `403` | `PLAYBOOK_SCOPE_DENIED` | 超出租户范围 |
| `404` | `PLAYBOOK_VERSION_NOT_FOUND` | 版本不存在 |
| `409` | `PLAYBOOK_VERSION_IMMUTABLE` | 版本不是 `DRAFT` 状态 |
| `409` | `PLAYBOOK_VERSION_CONFLICT` | `lock_version` 乐观锁冲突 |

---

## 查询 Playbook 执行审批单列表（`GET /api/playbooks/{execution_id}/approvals`）

### 1. 接口描述
- **功能说明**：查询指定 Playbook 执行实例下的全部执行期审批节点记录（按创建时间和 `step_path` 排序）。
- **鉴权与权限**：需持有 `playbook:view` 权限且满足执行范围校验。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/playbooks/{execution_id}/approvals`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `execution_id` | Path | 是 | `string` | Playbook 执行 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object[]` | 审批单列表（含 `id`、`execution_id`、`step_path`、`title`、`message`、`required_role`、`status`、`requested_by`、`decided_by`、`decision_reason`、`created_at`、`decided_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/playbooks/exec-001/approvals" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/playbooks/exec-001/approvals")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": [
    {
      "id": "appr-001",
      "execution_id": "exec-001",
      "step_path": "execute[0]",
      "title": "变更确认",
      "required_role": "Administrator",
      "status": "PENDING"
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Execution not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 超出租户或目标设备范围 |
| `404` | `EXECUTION_NOT_FOUND` | 执行记录不存在 |

---

## 批准 Playbook 执行审批单（`POST /api/playbooks/{execution_id}/approvals/{approval_id}/approve`）

### 1. 接口描述
- **功能说明**：批准指定执行期审批节点。严格禁止执行申请人自审；若该节点是最后一个待审节点且无驳回，服务端自动校验执行快照与变更工单授权并拉起异步执行。
- **鉴权与权限**：需持有 `playbook:approve` 权限且满足审批节点 `required_role`（或为 `Administrator`）；强制执行自审回避。
- **限额与约束**：`reason` 长度 `<= 1000` 字符且不含 `\x00`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/playbooks/{execution_id}/approvals/{approval_id}/approve`
- **请求头**：可选 `Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `execution_id` | Path | 是 | `string` | Playbook 执行 ID |
| `approval_id` | Path | 是 | `string` | 审批单 ID |
| `reason` | Body | 否 | `string` | 审批意见（最长 1000 字符），默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 含 `approval`、`execution_id`、`execution_status`、`execution_started`、`execution_start_error` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/playbooks/exec-001/approvals/appr-001/approve" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"reason": "已复核变更范围与窗口"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/playbooks/exec-001/approvals/appr-001/approve",
    json_body={'reason': '已复核变更范围与窗口'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "approval": {"id": "appr-001", "status": "APPROVED"},
    "execution_id": "exec-001",
    "execution_status": "running",
    "execution_started": true,
    "execution_start_error": null
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {"code": "SELF_APPROVAL_FORBIDDEN", "message": "The execution requester cannot approve their own Playbook"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_APPROVAL_REASON` | 审批意见包含非法空字节或超 1000 字符 |
| `403` | `SELF_APPROVAL_FORBIDDEN` | 禁止申请人批准自己发起的执行 |
| `403` | `APPROVAL_ROLE_REQUIRED` | 当前用户角色不满足节点 `required_role` |
| `403` | `RESOURCE_SCOPE_DENIED` | 超出执行范围 |
| `404` | `APPROVAL_NOT_FOUND` | 审批单不存在 |
| `409` | `APPROVAL_ALREADY_DECIDED` | 审批单已处理 |
| `409` | `EXECUTION_OPERATOR_UNAVAILABLE` | 原执行申请人账号不可用 |

---

## 驳回 Playbook 执行审批单（`POST /api/playbooks/{execution_id}/approvals/{approval_id}/reject`）

### 1. 接口描述
- **功能说明**：驳回指定执行期审批节点，同时将对应执行状态置为 `approval_rejected` 并写入 `PLAYBOOK_EXECUTION_APPROVAL` 审计事件。
- **鉴权与权限**：需持有 `playbook:approve` 权限且满足审批节点 `required_role`（或为 `Administrator`）。
- **限额与约束**：`reason` 长度 `<= 1000` 字符且不含 `\x00`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/playbooks/{execution_id}/approvals/{approval_id}/reject`
- **请求头**：可选 `Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `execution_id` | Path | 是 | `string` | Playbook 执行 ID |
| `approval_id` | Path | 是 | `string` | 审批单 ID |
| `reason` | Body | 否 | `string` | 驳回理由（最长 1000 字符），默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 含 `approval`、`execution_id`、`execution_status`（`approval_rejected`）、`execution_started`（`false`）、`execution_start_error` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/playbooks/exec-001/approvals/appr-001/reject" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"reason": "缺少回退步骤说明"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/playbooks/exec-001/approvals/appr-001/reject",
    json_body={'reason': '缺少回退步骤说明'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "approval": {"id": "appr-001", "status": "REJECTED"},
    "execution_id": "exec-001",
    "execution_status": "approval_rejected",
    "execution_started": false,
    "execution_start_error": null
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {"code": "APPROVAL_ALREADY_DECIDED", "message": "Approval request has already been decided"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_APPROVAL_REASON` | 驳回理由包含非法空字节或超 1000 字符 |
| `403` | `APPROVAL_ROLE_REQUIRED` | 角色不满足节点 `required_role` |
| `403` | `RESOURCE_SCOPE_DENIED` | 超出执行范围 |
| `404` | `APPROVAL_NOT_FOUND` | 审批单不存在 |
| `409` | `APPROVAL_ALREADY_DECIDED` | 审批单已处理 |

---

## 校验 Playbook 版本定义（`POST /api/playbook-versions/{version_id}/validate`）

### 1. 接口描述
- **功能说明**：对非 `SNAPSHOT` 状态的 Playbook 版本执行受控步骤校验，更新 `validation_status` 为 `PASSED` 或 `FAILED` 并记录审计。
- **鉴权与权限**：需持有 `playbook:test` 权限且满足租户范围校验。
- **限额与约束**：执行快照（`SNAPSHOT`）不可校验。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/playbook-versions/{version_id}/validate`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `version_id` | Path | 是 | `string` | 版本 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | `{version_id, valid: boolean, errors: object[], checksum: string}` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/playbook-versions/pv-002/validate" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/playbook-versions/pv-002/validate")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "version_id": "pv-002",
    "valid": true,
    "errors": [],
    "checksum": "<sha256>"
  }
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {"code": "PLAYBOOK_VERSION_IMMUTABLE", "message": "Execution snapshots cannot be validated"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `PLAYBOOK_VERSION_IMMUTABLE` | 执行快照不可校验 |
| `403` | `PLAYBOOK_SCOPE_DENIED` | 超出租户范围 |
| `404` | `PLAYBOOK_VERSION_NOT_FOUND` | 版本不存在 |

---

## 提交 Playbook 版本审核（`POST /api/playbook-versions/{version_id}/submit`）

### 1. 接口描述
- **功能说明**：将校验通过（`validation_status='PASSED'`）的 `DRAFT` 版本提交至审核状态（`IN_REVIEW`）。
- **鉴权与权限**：需持有 `playbook:submit` 权限且满足租户范围校验。
- **限额与约束**：仅 `DRAFT` 且已通过 `validate` 的版本可提交。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/playbook-versions/{version_id}/submit`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `version_id` | Path | 是 | `string` | 版本 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 更新后的版本详情（`status: "IN_REVIEW"`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/playbook-versions/pv-002/submit" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/playbook-versions/pv-002/submit")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {"id": "pv-002", "status": "IN_REVIEW"}
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {"code": "PLAYBOOK_VALIDATION_REQUIRED", "message": "Playbook version must pass validation before submit"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `PLAYBOOK_VERSION_IMMUTABLE` | 执行快照不可变更状态 |
| `400` | `INVALID_PLAYBOOK_STATE` | 当前状态不是 `DRAFT` |
| `400` | `PLAYBOOK_VALIDATION_REQUIRED` | 尚未通过校验 |
| `403` | `PLAYBOOK_SCOPE_DENIED` | 超出租户范围 |
| `404` | `PLAYBOOK_VERSION_NOT_FOUND` | 版本不存在 |

---

## 批准 Playbook 版本（`POST /api/playbook-versions/{version_id}/approve`）

### 1. 接口描述
- **功能说明**：将 `IN_REVIEW` 状态的 Playbook 版本流转为 `APPROVED`。强制自审回避：版本创建人不能批准自己的版本。
- **鉴权与权限**：需持有 `playbook:approve` 权限且满足租户范围校验。
- **限额与约束**：禁止创建人自审。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/playbook-versions/{version_id}/approve`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `version_id` | Path | 是 | `string` | 版本 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 更新后的版本详情（`status: "APPROVED"`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/playbook-versions/pv-002/approve" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/playbook-versions/pv-002/approve")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {"id": "pv-002", "status": "APPROVED"}
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {"code": "SELF_APPROVAL_FORBIDDEN", "message": "The creator cannot approve their own Playbook version"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `PLAYBOOK_VERSION_IMMUTABLE` | 执行快照不可变更状态 |
| `400` | `INVALID_PLAYBOOK_STATE` | 当前状态不是 `IN_REVIEW` |
| `403` | `SELF_APPROVAL_FORBIDDEN` | 创建人不能批准自己的版本 |
| `403` | `PLAYBOOK_SCOPE_DENIED` | 超出租户范围 |
| `404` | `PLAYBOOK_VERSION_NOT_FOUND` | 版本不存在 |

---

## 发布 Playbook 版本（`POST /api/playbook-versions/{version_id}/publish`）

### 1. 接口描述
- **功能说明**：将 `APPROVED` 状态的 Playbook 版本发布为 `PUBLISHED`，并自动将同一租户下同 `playbook_id` 原先已发布的版本置为 `DEPRECATED`。
- **鉴权与权限**：需持有 `playbook:publish` 权限且满足租户范围校验。
- **限额与约束**：仅 `APPROVED` 状态版本可发布。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/playbook-versions/{version_id}/publish`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `version_id` | Path | 是 | `string` | 版本 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 更新后的版本详情（`status: "PUBLISHED"`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/playbook-versions/pv-002/publish" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/playbook-versions/pv-002/publish")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {"id": "pv-002", "status": "PUBLISHED"}
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {"code": "INVALID_PLAYBOOK_STATE", "message": "Version must be APPROVED before publish"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `PLAYBOOK_VERSION_IMMUTABLE` | 执行快照不可变更状态 |
| `400` | `INVALID_PLAYBOOK_STATE` | 当前状态不是 `APPROVED` |
| `403` | `PLAYBOOK_SCOPE_DENIED` | 超出租户范围 |
| `404` | `PLAYBOOK_VERSION_NOT_FOUND` | 版本不存在 |

---

## 回滚 Playbook 发布版本（`POST /api/playbooks/{playbook_id}/rollback`）

### 1. 接口描述
- **功能说明**：将指定 `playbook_id` 的历史已发布/已废弃版本（`PUBLISHED` 或 `DEPRECATED`）重新设为 `PUBLISHED`，同时将当前活跃版本置为 `DEPRECATED` 并记录 `ROLLBACK` 审计。
- **鉴权与权限**：需持有 `playbook:rollback` 权限且满足租户范围校验。
- **限额与约束**：目标版本必须归属该 `playbook_id` 且状态为 `PUBLISHED` 或 `DEPRECATED`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/playbooks/{playbook_id}/rollback`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `playbook_id` | Path | 是 | `string` | Playbook 标识 ID |
| `version_id` | Body | 是 | `string` | 目标回滚版本 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 回滚后激活的版本详情对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/playbooks/custom-port-check/rollback" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"version_id": "pv-001"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/playbooks/custom-port-check/rollback", json_body={'version_id': 'pv-001'})
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {"id": "pv-001", "playbook_id": "custom-port-check", "status": "PUBLISHED"}
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {"code": "INVALID_ROLLBACK_REQUEST", "message": "version_id is required"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_ROLLBACK_REQUEST` | 缺少 `version_id` |
| `400` | `INVALID_PLAYBOOK_ID` | `playbook_id` 格式非法 |
| `400` | `INVALID_ROLLBACK_TARGET` | 目标版本不属于该 Playbook 或状态非 `PUBLISHED`/`DEPRECATED` |
| `403` | `PLAYBOOK_SCOPE_DENIED` | 超出租户范围 |
| `404` | `PLAYBOOK_VERSION_NOT_FOUND` | 目标版本不存在 |

---

## 查询 Playbook 执行记录详情（`GET /api/playbooks/{playbook_id}`）

### 1. 接口描述
- **功能说明**：按执行 ID 查询完整 `playbook_executions` 记录（路径参数命名为 `{playbook_id}`），自动解密 `results_encrypted` 到 `results_json` 并写入 `PLAYBOOK_OUTPUT_READ` 审计日志。
- **鉴权与权限**：需持有 `playbook:view` 权限且满足执行范围校验。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/playbooks/{playbook_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `playbook_id` | Path | 是 | `string` | Playbook 执行记录 ID（`playbook_executions.id`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object`，执行记录全字段对象（`results_encrypted` 已解密替换至 `results_json`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/playbooks/exec-001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/playbooks/exec-001")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "id": "exec-001",
  "scenario_id": "vlan-setup",
  "scenario_name": "VLAN Provisioning",
  "platform": "h3c_comware",
  "status": "completed",
  "results_json": "{}"
}
```
- **失败响应示例（503）**：
```json
{
  "detail": {"code": "PLAYBOOK_OUTPUT_UNAVAILABLE", "message": "Unable to decrypt execution output"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 超出租户或目标设备范围 |
| `404` | `EXECUTION_NOT_FOUND` | 执行记录不存在 |
| `503` | `PLAYBOOK_OUTPUT_UNAVAILABLE` | 加密输出解密失败或不可用 |

---

## 删除 Playbook 执行记录（`DELETE /api/playbooks/{execution_id}`）

### 1. 接口描述
- **功能说明**：物理删除指定 Playbook 执行记录及其关联的 `execution_device_results`，并失效 `playbooks` 读缓存。
- **鉴权与权限**：要求角色 >= `Administrator`。
- **限额与约束**：不可恢复操作。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/playbooks/{execution_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `execution_id` | Path | 是 | `string` | Playbook 执行记录 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/playbooks/exec-001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/playbooks/exec-001")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "ok": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Execution not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `FORBIDDEN` | 仅限管理员操作 |
| `404` | `EXECUTION_NOT_FOUND` | 执行记录不存在 |

---

## 查询 Playbook 执行汇总（`GET /api/playbooks/{execution_id}/summary`）

### 1. 接口描述
- **功能说明**：返回轻量级执行汇总（设备总数、成功/失败/部分成功计数与总耗时 `duration_ms`）；若主表计数为空，则自动从 `execution_device_results` 或旧版 `results_json`/`results_encrypted` 统计补齐。
- **鉴权与权限**：需持有 `playbook:view` 权限且满足执行范围校验。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/playbooks/{execution_id}/summary`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `execution_id` | Path | 是 | `string` | Playbook 执行记录 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object`，含 `id`、`scenario_name`、`platform`、`device_ids`、`status`、`dry_run`、`author`、`playbook_version_id`、`total_devices`、`success_count`、`failed_count`、`partial_count`、`created_at`、`updated_at`、`duration_ms`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/playbooks/exec-001/summary" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/playbooks/exec-001/summary")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "id": "exec-001",
  "scenario_name": "VLAN Provisioning",
  "platform": "h3c_comware",
  "status": "completed",
  "total_devices": 2,
  "success_count": 2,
  "failed_count": 0,
  "partial_count": 0,
  "duration_ms": 4200
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Execution not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 超出执行范围 |
| `404` | `EXECUTION_NOT_FOUND` | 执行记录不存在 |

---

## 查询 Playbook 执行完整配置（`GET /api/playbooks/{execution_id}/full`）

### 1. 接口描述
- **功能说明**：获取执行记录完整定义（解析 `device_ids`、`variables` 及解密后的 `phases`），并写入 `PLAYBOOK_OUTPUT_READ` 审计日志。
- **鉴权与权限**：需持有 `playbook:view` 权限且满足执行范围校验。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/playbooks/{execution_id}/full`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `execution_id` | Path | 是 | `string` | Playbook 执行记录 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object`，含执行基础字段以及反序列化后的 `device_ids`、`variables`、`phases`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/playbooks/exec-001/full" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/playbooks/exec-001/full")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "id": "exec-001",
  "scenario_id": "vlan-setup",
  "platform": "h3c_comware",
  "device_ids": ["dev-01"],
  "variables": {"vlan_id": "100"},
  "phases": {"execute": []}
}
```
- **失败响应示例（503）**：
```json
{
  "detail": {"code": "PLAYBOOK_OUTPUT_UNAVAILABLE", "message": "Unable to decrypt execution output"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 超出执行范围 |
| `404` | `EXECUTION_NOT_FOUND` | 执行记录不存在 |
| `503` | `PLAYBOOK_OUTPUT_UNAVAILABLE` | 加密阶段输出解密失败 |

---

## 分页查询执行目标设备结果（`GET /api/playbooks/{execution_id}/devices`）

### 1. 接口描述
- **功能说明**：分页查询指定 Playbook 执行下各设备的状态摘要（按失败优先、再部分失败、最后成功排序）；自动兼容新版 `execution_device_results` 表与旧版内嵌 `results_json`。
- **鉴权与权限**：需持有 `playbook:view` 权限且满足执行范围校验。
- **限额与约束**：`page >= 1`（默认 `1`）；`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/playbooks/{execution_id}/devices`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `execution_id` | Path | 是 | `string` | Playbook 执行记录 ID |
| `status` | Query | 否 | `string` | 状态过滤，默认 `"all"` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `search` | Query | 否 | `string` | 按主机名或 IP 模糊搜索，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 设备结果摘要（含 `device_id`、`hostname`、`ip_address`、`status`、`error_message`、`started_at`、`completed_at`、`duration_ms`） |
| `total` | `integer` | 匹配总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/playbooks/exec-001/devices?status=all&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/playbooks/exec-001/devices",
    params={'status': 'all', 'page': '1', 'page_size': '20'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "items": [
    {
      "device_id": "dev-01",
      "hostname": "sh-dc1-sw01",
      "ip_address": "198.51.100.11",
      "status": "success",
      "error_message": "",
      "duration_ms": 1850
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
  "detail": "Execution not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 超出执行范围 |
| `404` | `EXECUTION_NOT_FOUND` | 执行记录不存在 |

---

## 查询单设备执行详情（`GET /api/playbooks/{execution_id}/devices/{device_id}`）

### 1. 接口描述
- **功能说明**：获取执行中某台设备（支持 `device_id` 或 `ip_address`）的完整阶段输出。对尚未加密的旧版 `phases_json` 自动执行延迟加密迁移，并写入 `PLAYBOOK_OUTPUT_READ` 审计日志。
- **鉴权与权限**：需持有 `playbook:view` 权限且满足执行范围校验。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/playbooks/{execution_id}/devices/{device_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `execution_id` | Path | 是 | `string` | Playbook 执行记录 ID |
| `device_id` | Path | 是 | `string` | 设备 ID 或 IP 地址 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object`，单设备执行记录及解密后的 `phases` 对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/playbooks/exec-001/devices/dev-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/playbooks/exec-001/devices/dev-01")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "device_id": "dev-01",
  "hostname": "sh-dc1-sw01",
  "ip_address": "198.51.100.11",
  "status": "success",
  "error_message": "",
  "phases": {"execute": {"output": "ok"}}
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Device result not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 超出执行范围 |
| `404` | `NOT_FOUND` | 执行记录或设备结果不存在 |
| `503` | `PLAYBOOK_OUTPUT_UNAVAILABLE` | 加密输出解密或旧数据重加密失败 |

---

## 使用 TextFSM 解析设备执行输出（`POST /api/playbooks/{execution_id}/devices/{device_id}/parse`）

### 1. 接口描述
- **功能说明**：使用设备真实平台对应的 TextFSM 模板解析指定文本输出（或省略 `output` 自动从该设备 `execute` 阶段读取并写入读审计日志）。
- **鉴权与权限**：需持有 `playbook:test` 权限且满足执行范围校验。
- **限额与约束**：若传入 `platform`，必须与设备真实归一化平台匹配，否则返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/playbooks/{execution_id}/devices/{device_id}/parse`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `execution_id` | Path | 是 | `string` | Playbook 执行记录 ID |
| `device_id` | Path | 是 | `string` | 设备 ID 或 IP 地址 |
| `platform` | Body | 否 | `string` | 解析平台覆盖校验值（须与设备平台兼容） |
| `command` | Body | 否 | `string` | 对应 CLI 命令；省略时尝试取 `execute.commands[0]` |
| `output` | Body | 否 | `string \| null` | 待解析原始输出；省略时自动读取设备执行结果 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `message` | `string` | 中文结果说明 |
| `has_template` | `boolean` | 是否存在对应 TextFSM 模板（仅检索模板后返回） |
| `data` | `object \| null` | `{records: object[], count: integer, fields: string[]}` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/playbooks/exec-001/devices/dev-01/parse" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"command": "display ip interface brief"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/playbooks/exec-001/devices/dev-01/parse",
    json_body={'command': 'display ip interface brief'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "message": "解析成功，共 1 条记录",
  "has_template": true,
  "data": {
    "records": [{"intf": "Vlan100", "ip": "198.51.100.1"}],
    "count": 1,
    "fields": ["intf", "ip"]
  }
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "Parser platform 'cisco_ios' does not match device platform 'h3c_comware'"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `PLATFORM_MISMATCH` | 指定解析平台与设备真实平台不兼容 |
| `403` | `RESOURCE_SCOPE_DENIED` | 超出执行范围 |
| `404` | `NOT_FOUND` | 设备或设备执行结果不存在 |

---

## 预览 Playbook 渲染结果（`POST /api/playbooks/preview`）

### 1. 接口描述
- **功能说明**：根据场景 ID、目标平台和变量值渲染 `pre_check`、`execute`、`post_check`、`rollback` 四个阶段的命令与受控动作编码预览（不下发设备）。
- **鉴权与权限**：需持有 `playbook:test` 权限。
- **限额与约束**：目标平台必须被所选场景支持，且阶段步骤须通过受控动作校验。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/playbooks/preview`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `scenario_id` | Body | 是 | `string` | 场景 ID |
| `platform` | Body | 否 | `string` | 目标平台，默认 `"cisco_ios"` |
| `variables` | Body | 否 | `object` | 渲染变量键值对，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `platform` | `string` | 实际解析匹配的平台 |
| `requested_platform` | `string` | 调用方原始请求平台 |
| `pre_check` | `string[]` | 预检阶段渲染命令 |
| `execute` | `string[]` | 执行阶段渲染命令 |
| `post_check` | `string[]` | 后检阶段渲染命令 |
| `rollback` | `string[]` | 回退阶段渲染命令 |
| `action_codes` | `object` | 四阶段各自的受控 `action_code` 列表 |
| `registry_actions_enabled` | `boolean` | 固定 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/playbooks/preview" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "scenario_id": "custom-port-check",
    "platform": "h3c_comware",
    "variables": {}
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/playbooks/preview",
    json_body={'scenario_id': 'custom-port-check', 'platform': 'h3c_comware', 'variables': {}},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "platform": "h3c_comware",
  "requested_platform": "h3c_comware",
  "pre_check": [],
  "execute": ["display interface brief"],
  "post_check": [],
  "rollback": [],
  "action_codes": {"pre_check": [], "execute": ["interface.brief"], "post_check": [], "rollback": []},
  "registry_actions_enabled": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Scenario not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `PLATFORM_UNSUPPORTED` | 当前场景不支持目标平台或步骤未受控 |
| `404` | `SCENARIO_NOT_FOUND` | 场景不存在 |

---

## 执行 Playbook（`POST /api/playbooks/execute`）

### 1. 接口描述
- **功能说明**：创建不可变执行快照并启动 Playbook 执行。若阶段定义含审批门禁步骤，则状态置为 `awaiting_approval` 并生成审批单等待人工批准；否则立即校验快照并异步拉起执行。非 `low` 风险等级必须绑定已进入 `implementing` 阶段的变更工单号。
- **鉴权与权限**：需持有 `playbook:execute` 权限，全部目标设备的 `playbook:execute` 与 `command:execute` 权限及显式执行 profile；绑定工单时另校验 `pam:intervene`、实施人身份、终审回避、MFA、时间窗口与单次授权。
- **限额与约束**：`device_ids` 去重后 `1..200` 台；`concurrency` 整数 `1..20`；`variables` 最多 `64` 项；`commit_confirmed_ttl` 整数 `0..3600` 秒；使用 `playbook_version_id` 时仅允许 `PUBLISHED` 版本。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/playbooks/execute`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `scenario_id` | Body | 条件必选 | `string` | 场景 ID（与 `playbook_version_id` / `phases` 至少提供其一） |
| `playbook_version_id` | Body | 否 | `string` | 已发布的 Playbook 版本 ID |
| `phases` | Body | 否 | `object` | 自定义阶段定义（无 `scenario_id`/`playbook_version_id` 时必选） |
| `name` | Body | 否 | `string` | 自定义执行名称，默认 `"Custom Playbook"` |
| `platform` | Body | 否 | `string` | 目标平台，默认取版本平台或 `"cisco_ios"` |
| `device_ids` | Body | 是 | `string[]` | 目标设备 ID 列表（`1..200`，去重） |
| `variables` | Body | 否 | `object` | 变量键值对（最多 64 项），默认 `{}` |
| `concurrency` | Body | 否 | `integer` | 并发数，默认 `1`，范围 `1..20` |
| `dry_run` | Body | 否 | `boolean` | 演练模式标志，默认 `false` |
| `commit_confirmed_ttl` | Body | 否 | `integer` | 自动回滚确认超时秒数，默认 `0`，范围 `0..3600` |
| `change_ticket` | Body | 条件必选 | `string` | 关联变更工单号（风险等级非 `low` 时必选） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `execution_id` | `string` | 执行记录 ID |
| `status` | `string` | `awaiting_approval`、`pending` 或启动校验失败时的 `failed` |
| `approval_ids` | `string[]` | 生成的审批单 ID 列表 |
| `playbook_version_id` | `string` | 本次执行冻结快照版本 ID |
| `playbook_version_number` | `integer` | 快照版本号 |
| `playbook_version_checksum` | `string` | 快照 SHA-256 校验和 |
| `change_order_number` | `string \| null` | 绑定的变更工单号 |
| `change_order_auto_matched` | `boolean` | 固定 `false` |
| `execution_start_error` | `object \| string \| null` | 启动前置校验失败时的错误详情 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/playbooks/execute" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "scenario_id": "custom-port-check",
    "platform": "h3c_comware",
    "device_ids": ["dev-01"],
    "variables": {},
    "concurrency": 1,
    "dry_run": true,
    "commit_confirmed_ttl": 0
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/playbooks/execute",
    json_body={'scenario_id': 'custom-port-check',
     'platform': 'h3c_comware',
     'device_ids': ['dev-01'],
     'variables': {},
     'concurrency': 1,
     'dry_run': True,
     'commit_confirmed_ttl': 0},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "execution_id": "exec-002",
  "status": "pending",
  "approval_ids": [],
  "playbook_version_id": "pv-snap-001",
  "playbook_version_number": 2,
  "playbook_version_checksum": "<sha256>",
  "change_order_number": null,
  "change_order_auto_matched": false,
  "execution_start_error": null
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {"code": "DEVICE_LIMIT_EXCEEDED", "message": "At most 200 devices may be executed at once"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `DEVICE_TARGETS_REQUIRED` | 未选择设备 |
| `400` | `INVALID_DEVICE_TARGET` | `device_ids` 含空元素 |
| `400` | `DUPLICATE_DEVICE_TARGET` | `device_ids` 含重复 ID |
| `400` | `DEVICE_LIMIT_EXCEEDED` | 设备数超过 200 |
| `400` | `CONCURRENCY_LIMIT_EXCEEDED` | `concurrency` 不在 `1..20` |
| `400` | `VARIABLE_LIMIT_EXCEEDED` | `variables` 非对象或超过 64 项 |
| `400` | `INVALID_DRY_RUN` | `dry_run` 非布尔值 |
| `400` | `COMMIT_TTL_LIMIT_EXCEEDED` | `commit_confirmed_ttl` 不在 `0..3600` |
| `400` | `PLAYBOOK_VERSION_NOT_PUBLISHED` | 指定版本不是 `PUBLISHED` |
| `400` | `INVALID_PLAYBOOK_DEFINITION` | 步骤未受控或风险非 `low` 但未填工单号 |
| `403` | `RESOURCE_SCOPE_DENIED` | 租户/设备/执行权限不足 |
| `404` | `DEVICE_NOT_FOUND` | 场景或部分设备不存在 |
| `409` | `CHANGE_ORDER_CONFLICT` | 工单状态、平台、设备、命令快照或单次授权不匹配 |

---

## 订阅 Playbook 实时执行日志流（`WS /api/ws/playbook/{execution_id}`）

### 1. 接口描述
- **功能说明**：建立 WebSocket 连接实时推送指定 Playbook 执行的日志与进度事件；每 20 秒超时周期复核会话令牌与执行访问权限，收到文本 `"ping"` 返回 `{"type": "pong"}`。
- **鉴权与权限**：通过 Query 参数 `?token=<jwt_token>` 认证；需有效 `automation` 模块许可证、非业务用户画像（`is_business_profile_user`），且具备该执行的 `playbook:view` 范围。
- **限额与约束**：无令牌/会话失效/权限撤销时以关闭码 `1008` 断开；许可证拒绝时以 `4403`（服务异常 `1011`）断开。

### 2. 请求说明
- **HTTP 方法与路径**：`WS /api/ws/playbook/{execution_id}`
- **请求头**：标准 WebSocket 升级头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `execution_id` | Path | 是 | `string` | Playbook 执行记录 ID |
| `token` | Query | 是 | `string` | 会话访问令牌 |

### 4. 输出参数
- **成功状态码**：`101 Switching Protocols`
- **响应头**：标准 WebSocket 升级响应头。
- **响应体**：服务端推送 JSON 消息帧；心跳 `"ping"` 回复 `{"type": "pong"}`。

### 5. 调用示例
- **请求示例**：
```text
wss://<nexora-host>/api/ws/playbook/exec-002?token=<jwt_token>
-> ping
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
ws_url = client.ws_url("/api/ws/playbook/exec-002", params={'token': '<jwt_token>'})
# 使用标准 WebSocket 客户端连接 ws_url（发送 'ping' 可收到 {'type': 'pong'}）
print(ws_url)
```
- **成功响应示例**：
```json
{"type": "pong"}
```
- **失败响应示例（关闭帧）**：
```text
Close code=1008 reason="Missing authentication token"
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `1008` | `POLICY_VIOLATION` | 缺少令牌、会话失效/过期、业务用户禁止访问或无执行查看权限 |
| `4403` | `LICENSE_DENIED` | 自动化模块许可证校验未通过 |
| `1011` | `INTERNAL_ERROR` | 许可证校验系统异常 |

---

## 确认 Commit 取消自动回滚（`POST /api/playbooks/executions/{execution_id}/confirm-commit`）

### 1. 接口描述
- **功能说明**：对于启用 `commit_confirmed_ttl` 的 Playbook 执行，人工确认提交成功并取消内存中的自动回滚定时任务。
- **鉴权与权限**：需持有 `playbook:execute` 权限且满足执行范围校验。
- **限额与约束**：若自动回滚任务已确认或超时，则返回 `no_pending`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/playbooks/executions/{execution_id}/confirm-commit`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `execution_id` | Path | 是 | `string` | Playbook 执行记录 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | `"confirmed"` 或 `"no_pending"` |
| `execution_id` | `string` | 执行记录 ID |
| `message` | `string` | 操作结果说明 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/playbooks/executions/exec-002/confirm-commit" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/playbooks/executions/exec-002/confirm-commit")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "status": "confirmed",
  "execution_id": "exec-002",
  "message": "Commit confirmed. Auto-rollback cancelled."
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Execution not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 超出执行范围 |
| `404` | `EXECUTION_NOT_FOUND` | 执行记录不存在 |
