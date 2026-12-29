# 通知、标签与审计接口

覆盖 `notifications_router`（`backend/api/notifications.py`，前缀 `/api`，2 个路由）、`tags_router`（`backend/api/tags.py`，前缀 `/api/tags`，15 个路由）与 `audit_router`（`backend/api/audit.py`，前缀 `/api`，2 个路由），共 **19** 个接口。

---

## 获取个人通知流（`GET /api/notifications`）

### 1. 接口描述
- **功能说明**：聚合近期自动化作业（`jobs`）、Playbook 执行（`playbook_executions`）和告警事件（`alert_events`），按时间倒序合并并结合 `notification_reads` 标记当前用户的已读状态。
- **鉴权与权限**：显式要求 `Viewer` 角色；不允许查询其他用户的通知状态（业务受限账号可访问）。
- **限额与约束**：`limit` 范围 `1..200`，默认 `30`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/notifications`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `30`，范围 `1..200` |
| `user_id` | Query | 否 | `string \| null` | 可选校验参数，传入时必须等于当前登录用户 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object[]`，通知条目数组：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `id` | 是 | `string` | 格式为 `job-<id>`、`playbook-<id>` 或 `alert-<id>` |
| `source` | 是 | `string` | 来源（`job`、`playbook` 或告警来源） |
| `title` | 是 | `string` | 通知标题 |
| `message` | 是 | `string` | 通知正文 |
| `severity` | 是 | `string` | 严重级别（`low`、`medium`、`high` 等） |
| `time` | 是 | `string` | 创建时间 |
| `read` | 是 | `boolean` | 当前用户是否已读 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/notifications?limit=20" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/notifications", params={'limit': 20})
print(resp)
```
- **成功响应示例**：
```json
[
  {
    "id": "alert-101",
    "source": "snmp",
    "title": "Interface Down",
    "message": "Gi0/1 down on sh-dc1-core-sw01",
    "severity": "high",
    "time": "2026-12-29T05:55:00+00:00",
    "read": false
  }
]
```
- **失败响应示例（403）**：
```json
{
  "detail": "Cannot read another user notification state"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `403` | `Cannot read another user notification state` | `user_id` 与当前会话用户不一致 |

---

## 标记通知为已读（`POST /api/notifications/read`）

### 1. 接口描述
- **功能说明**：批量将当前用户的通知 ID 写入 `notification_reads`（存在时更新 `read_at`）。
- **鉴权与权限**：显式要求 `Viewer` 角色（自助路由，业务受限账号可访问；禁止修改其他用户已读状态）。
- **限额与约束**：`notification_ids` 必须为非空数组。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/notifications/read`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `notification_ids` | Body | 是 | `string[]` | 非空通知 ID 数组 |
| `user_id` | Body | 否 | `string` | 若传入必须等于当前登录用户 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `success` | 是 | `boolean` | 固定为 `true` |
| `updated` | 是 | `integer` | 提交标记的通知条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/notifications/read" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"notification_ids":["alert-101","job-12"]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/notifications/read", json_body={'notification_ids': ['alert-101', 'job-12']})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "updated": 2
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | `user_id is required` / `notification_ids must be a non-empty array` | 必填参数缺失或格式错误 |
| `403` | `Cannot update another user notification state` | `user_id` 与当前会话用户不一致 |

---

## 获取标签分类列表（`GET /api/tags/categories`）

### 1. 接口描述
- **功能说明**：返回系统支持的全部标签分类元数据（`business`、`environment`、`network_zone`、`operations`、`security`、`project`、`lifecycle`、`technology`、`system_auto` 等）。
- **鉴权与权限**：显式要求 `Viewer` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/tags/categories`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": boolean, "data": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/tags/categories" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/tags/categories")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    { "code": "environment", "label": "Environment", "label_zh": "环境", "exclusive": 1 }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 获取标签定义列表（`GET /api/tags/definitions`）

### 1. 接口描述
- **功能说明**：查询所有标签定义（含未启用项），支持按分类筛选。
- **鉴权与权限**：显式要求 `Viewer` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/tags/definitions`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `category` | Query | 否 | `string \| null` | 按标签分类过滤 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": boolean, "data": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/tags/definitions?category=environment" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/tags/definitions", params={'category': 'environment'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    { "id": "tag-prod", "category": "environment", "code": "env.production", "label": "Production", "label_zh": "生产" }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 获取单个标签定义（`GET /api/tags/definitions/{tag_id}`）

### 1. 接口描述
- **功能说明**：按标签 ID 获取标签定义详情。
- **鉴权与权限**：显式要求 `Viewer` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/tags/definitions/{tag_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tag_id` | Path | 是 | `string` | 标签定义 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": boolean, "data": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/tags/definitions/tag-prod" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/tags/definitions/tag-prod")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "id": "tag-prod", "category": "environment", "code": "env.production", "label": "Production" }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `404` | `Tag definition not found` | 标签定义不存在 |

---

## 创建自定义标签定义（`POST /api/tags/definitions`）

### 1. 接口描述
- **功能说明**：新增自定义标签定义，记录审计事件并失效 `references` 缓存。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：`category` 限 `business`、`environment`、`network_zone`、`operations`、`security`、`project`、`lifecycle`、`technology`；`code` 须匹配 `^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$`（1..96 字符）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/tags/definitions`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `category` | Body | 是 | `string` | 分类枚举（不含 `system_auto`） |
| `code` | Body | 是 | `string` | 稳定编码（1..96 字符，小写字母开头） |
| `label` | Body | 是 | `string` | 英文/默认显示名 |
| `label_zh` | Body | 否 | `string` | 中文显示名，默认 `""` |
| `color` | Body | 否 | `string` | 颜色值，默认 `""` |
| `icon` | Body | 否 | `string` | 图标名，默认 `""` |
| `description` | Body | 否 | `string` | 描述，默认 `""` |
| `resource_types` | Body | 否 | `string[]` | 适用资源类型，默认 `["device"]` |
| `exclusive_group` | Body | 否 | `string` | 互斥组标识，默认 `""` |
| `priority` | Body | 否 | `integer` | 优先级，默认 `0` |
| `sort_order` | Body | 否 | `integer` | 排序权重，默认 `0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "data": object, "message": "Tag created"}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/tags/definitions" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"category":"project","code":"proj.core-refresh","label":"Core Refresh","label_zh":"核心网改造"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/tags/definitions", json_body={'category': 'project', 'code': 'proj.core-refresh', 'label': 'Core Refresh', 'label_zh': '核心网改造'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "id": "tag-01", "category": "project", "code": "proj.core-refresh", "label": "Core Refresh" },
  "message": "Tag created"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Tag already exists"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `409` | 标签冲突说明 | 标签编码重复或违反约束 |
| `500` | `Internal error` | 创建失败 |

---

## 更新标签定义（`PUT /api/tags/definitions/{tag_id}`）

### 1. 接口描述
- **功能说明**：局部更新标签显示名、颜色、图标、描述、排序、互斥组、优先级或启停状态；系统标签禁止修改。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/tags/definitions/{tag_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tag_id` | Path | 是 | `string` | 标签定义 ID |
| `label` | Body | 否 | `string \| null` | 默认显示名 |
| `label_zh` | Body | 否 | `string \| null` | 中文显示名 |
| `color` | Body | 否 | `string \| null` | 颜色值 |
| `icon` | Body | 否 | `string \| null` | 图标名 |
| `description` | Body | 否 | `string \| null` | 描述 |
| `sort_order` | Body | 否 | `integer \| null` | 排序权重 |
| `exclusive_group` | Body | 否 | `string \| null` | 互斥组标识 |
| `priority` | Body | 否 | `integer \| null` | 优先级 |
| `is_active` | Body | 否 | `integer \| null` | 启用状态（`1`/`0`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "data": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/tags/definitions/tag-01" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"color":"#2563eb"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/tags/definitions/tag-01", json_body={'color': '#2563eb'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "id": "tag-01", "color": "#2563eb" }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | 校验错误说明 | 更新值非法 |
| `403` | 系统标签禁止修改 | 目标为 `system` 标签 |
| `404` | `Tag definition not found` | 标签定义不存在 |
| `500` | `Internal error` | 更新失败 |

---

## 删除自定义标签定义（`DELETE /api/tags/definitions/{tag_id}`）

### 1. 接口描述
- **功能说明**：删除自定义标签定义并记录审计事件；系统内置标签不可删除。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/tags/definitions/{tag_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tag_id` | Path | 是 | `string` | 标签定义 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "message": "Tag deleted"}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/tags/definitions/tag-01" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/tags/definitions/tag-01")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "Tag deleted"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `403` | 系统标签禁止删除 | 目标为 `system` 标签 |
| `404` | `Tag definition not found` | 标签定义不存在 |
| `409` | 业务冲突说明 | 标签存在冲突或不可删除 |
| `500` | `Internal error` | 删除失败 |

---

## 获取标签使用统计（`GET /api/tags/statistics`）

### 1. 接口描述
- **功能说明**：统计各标签及分类的使用计数。
- **鉴权与权限**：显式要求 `Viewer` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/tags/statistics`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "data": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/tags/statistics" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/tags/statistics")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "total_tags": 60, "total_assignments": 240 }
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 获取设备已绑定的标签（`GET /api/tags/devices/{device_id}`）

### 1. 接口描述
- **功能说明**：校验用户对目标设备的 `asset:view` 资源作用域后，返回该设备关联的全部标签（设备不存在时返回空数组 `[]`）。
- **鉴权与权限**：显式要求 `Viewer` 角色 + 目标设备 `asset:view` 作用域。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/tags/devices/{device_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "data": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/tags/devices/dev-01" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/tags/devices/dev-01")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    { "id": "tag-prod", "category": "environment", "code": "env.production", "label_zh": "生产" }
  ]
}
```

### 6. 业务错误码
无特有业务错误码（无权限时返回 `403 RESOURCE_SCOPE_DENIED`）；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 全量替换设备标签（`PUT /api/tags/devices/{device_id}`）

### 1. 接口描述
- **功能说明**：全量替换指定设备的标签绑定集合并记录审计日志。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/tags/devices/{device_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `tag_ids` | Body | 是 | `string[]` | 目标标签 ID 全量列表 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "data": object[]}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/tags/devices/dev-01" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"tag_ids":["tag-prod","tag-core"]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/tags/devices/dev-01", json_body={'tag_ids': ['tag-prod', 'tag-core']})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    { "id": "tag-prod", "code": "env.production" }
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `422` | 业务校验错误 | 包含无效或受保护标签 ID |

---

## 批量给设备追加标签（`POST /api/tags/devices/batch`）

### 1. 接口描述
- **功能说明**：批量为多台设备绑定指定的标签集合并记录审计日志。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/tags/devices/batch`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_ids` | Body | 是 | `string[]` | 目标设备 ID 列表 |
| `tag_ids` | Body | 是 | `string[]` | 待绑定标签 ID 列表 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "data": {"assigned": integer}, "message": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/tags/devices/batch" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_ids":["dev-01","dev-02"],"tag_ids":["tag-prod"]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/tags/devices/batch", json_body={'device_ids': ['dev-01', 'dev-02'], 'tag_ids': ['tag-prod']})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "assigned": 2 },
  "message": "Assigned 2 tag(s)"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `422` | 业务校验错误 | 标签或设备参数非法 |

---

## 为设备添加单个标签（`POST /api/tags/devices/{device_id}/{tag_id}`）

### 1. 接口描述
- **功能说明**：为指定设备绑定单个标签（已绑定时幂等返回 `"Tag already assigned"`）。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/tags/devices/{device_id}/{tag_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `tag_id` | Path | 是 | `string` | 标签定义 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "message": "Tag added" | "Tag already assigned"}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/tags/devices/dev-01/tag-prod" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/tags/devices/dev-01/tag-prod")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "Tag added"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `422` | 业务校验错误 | 标签或互斥组约束失败 |

---

## 移除设备的单个标签（`DELETE /api/tags/devices/{device_id}/{tag_id}`）

### 1. 接口描述
- **功能说明**：解除指定设备与单个标签的绑定关系并记录审计日志。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/tags/devices/{device_id}/{tag_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `tag_id` | Path | 是 | `string` | 标签定义 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "message": "Tag removed"}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/tags/devices/dev-01/tag-prod" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/tags/devices/dev-01/tag-prod")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "Tag removed"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `404` | `Tag not assigned to device` | 该设备未绑定此标签 |
| `422` | 业务校验错误 | 系统标签禁止移除等约束错误 |

---

## 按标签查询设备 ID 列表（`GET /api/tags/query`）

### 1. 接口描述
- **功能说明**：根据逗号分隔的标签 ID 集合执行 AND/OR 匹配及排除过滤，并按用户 `asset:view` 作用域返回命中的设备 ID 列表。
- **鉴权与权限**：显式要求 `Viewer` 角色 + `asset:view` 资源作用域过滤。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/tags/query`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tag_ids` | Query | 是 | `string` | 逗号分隔的标签 ID |
| `match_all` | Query | 否 | `boolean` | `true` 为 AND（默认），`false` 为 OR |
| `exclude_tag_ids` | Query | 否 | `string` | 逗号分隔的排除标签 ID，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "data": string[]}`（设备 ID 数组）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/tags/query?tag_ids=tag-prod,tag-core&match_all=true" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/tags/query", params={'tag_ids': 'tag-prod,tag-core', 'match_all': True})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": ["dev-01", "dev-02"]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 使用组合表达式解析目标设备（`POST /api/tags/resolve-devices`）

### 1. 接口描述
- **功能说明**：支持 `expression` 布尔表达式或 `include_groups`/`exclude_tag_ids` 组合条件解析目标设备 ID 集合（按 `asset:view` 作用域过滤）。
- **鉴权与权限**：显式要求 `Viewer` 角色 + `asset:view` 资源作用域过滤。
- **限额与约束**：若 `expression` 非空，优先使用表达式求值。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/tags/resolve-devices`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `include_groups` | Body | 否 | `string[][]` | 组间 AND、组内 OR 的标签 ID 二维数组，默认 `[]` |
| `exclude_tag_ids` | Body | 否 | `string[]` | 排除标签 ID 列表，默认 `[]` |
| `expression` | Body | 否 | `object \| null` | 标签布尔表达式 AST 对象 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "data": {"device_ids": string[], "count": integer}}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/tags/resolve-devices" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"include_groups":[["tag-prod"],["tag-core","tag-agg"]],"exclude_tag_ids":[]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/tags/resolve-devices", json_body={'include_groups': [['tag-prod'], ['tag-core', 'tag-agg']], 'exclude_tag_ids': []})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "device_ids": ["dev-01"], "count": 1 }
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 重新播种内置标签（`POST /api/tags/seed`）

### 1. 接口描述
- **功能说明**：幂等补充系统内置分类与标签定义，并失效 `references` 缓存。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/tags/seed`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "data": {"inserted": integer}, "message": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/tags/seed" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/tags/seed")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "inserted": 0 },
  "message": "Seeded 0 new tag(s)"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 查询审计事件列表（`GET /api/audit/events`）

### 1. 接口描述
- **功能说明**：分页检索系统审计事件（仅返回列表摘要字段，不含 `details`、`before`/`after` 差异和 `user_agent`）。全局管理员可见全部（含系统/未知租户），租户管理员仅可见本租户记录。
- **鉴权与权限**：显式要求 `Administrator` 角色 + 租户范围隔离。
- **限额与约束**：`page_size` 范围 `1..200`，默认 `20`；`category="auth"` 与 `"identity"` 自动合并查询；`time_range` 支持 `24h`、`7d`、`30d` 或 `all`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/audit/events`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `category` | Query | 否 | `string` | 分类过滤，默认 `"all"`（最长 32） |
| `severity` | Query | 否 | `string` | 严重级别过滤，默认 `"all"`（最长 16） |
| `status` | Query | 否 | `string` | 状态过滤，默认 `"all"`（最长 16） |
| `time_range` | Query | 否 | `string` | 时间范围：`all`（默认）、`24h`、`7d`、`30d`（最长 8） |
| `search` | Query | 否 | `string` | 模糊搜索（匹配摘要、目标名、操作者、事件类型、源 IP，最长 200） |
| `source_ip` | Query | 否 | `string` | 按源 IP 精确筛选（最长 64） |
| `actor` | Query | 否 | `string` | 按操作用户名精确筛选（最长 128） |
| `event_type` | Query | 否 | `string` | 按事件类型精确筛选（最长 64） |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `items` | 是 | `object[]` | 摘要字段含 `id`、`event_type`、`category`、`severity`、`status`、`actor_id`、`actor_username`、`actor_role`、`source_ip`、`ip_source`、`target_type`、`target_id`、`target_name`、`summary`、`request_id`、`tenant_id`、`created_at` |
| `total` | 是 | `integer` | 总记录数 |
| `page` | 是 | `integer` | 当前页码 |
| `page_size` | 是 | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/audit/events?category=identity&time_range=24h&page=1&page_size=20" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/audit/events", params={'category': 'identity', 'time_range': '24h', 'page': 1, 'page_size': 20})
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "evt-01",
      "event_type": "LOGIN_SUCCESS",
      "category": "identity",
      "severity": "low",
      "status": "success",
      "actor_username": "admin",
      "actor_role": "Administrator",
      "source_ip": "198.51.100.10",
      "summary": "User admin logged in",
      "created_at": "2026-12-29T05:50:00Z"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 获取单个审计事件详情（`GET /api/audit/events/{event_id}`）

### 1. 接口描述
- **功能说明**：按事件 ID 获取完整审计记录，包含已反序列化且经脱敏写入的 `details`、`before`、`after` 对象。
- **鉴权与权限**：显式要求 `Administrator` 角色 + 租户范围隔离。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/audit/events/{event_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `event_id` | Path | 是 | `string` | 审计事件 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：完整审计事件 `object`（含全部表字段及 `details`、`before`、`after` JSON 对象）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/audit/events/evt-01" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/audit/events/evt-01")
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "evt-01",
  "event_type": "LOGIN_SUCCESS",
  "category": "identity",
  "severity": "low",
  "status": "success",
  "actor_username": "admin",
  "details": {},
  "before": {},
  "after": {}
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Audit event not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `404` | `Audit event not found` | 审计事件不存在或不在当前租户范围内 |
