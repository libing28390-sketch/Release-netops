# 配置模板、全局变量与 TextFSM 模板接口

本文件覆盖基础配置模板与全局变量（`backend/api/templates.py`，13 个已挂载路由，含 4 对 `/templates` 与 `/config-templates` 双路径别名）、配置模板中心（`backend/api/config_templates.py`，26 个路由）及 TextFSM 解析模板管理（`backend/api/textfsm_templates.py`，14 个路由），共 **53 个已挂载接口**。公共鉴权与公共错误码参见 [authentication.md](../../authentication.md) 与 [error-codes.md](../../error-codes.md)。

> **说明**：`backend/api/templates.py` 中 `GET /api/templates` 及 4 个 `/api/vars*` 路由未在函数上显式声明 `require_permission` / `require_role` 依赖，其余路由均通过 `require_permission(...)` 或 `require_role(...)` 显式授权。

---

## 校验配置模板语法（`POST /api/templates/validate`）

### 1. 接口描述
- **功能说明**：在沙箱化 Jinja2 环境中校验模板主内容与回滚模板语法、提取必填/缺失变量、执行试渲染并评估命令风险等级与厂商命令族告警。与 `POST /api/config-templates/validate` 共享同一处理函数。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：`content`、`rollback` 最长 `200000` 字符；`vendor` 最长 `80`；`platform`/`software_version` 最长 `120`；渲染结果上限 `500000` 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/templates/validate`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `content` | Body | 是 | `string` | Jinja2 模板内容，最长 `200000` 字符 |
| `variables` | Body | 否 | `object` | 试渲染变量键值对，默认 `{}` |
| `vendor` | Body | 否 | `string` | 厂商名称，默认 `""`，最长 `80` |
| `platform` | Body | 否 | `string` | 平台名称，默认 `""`，最长 `120` |
| `software_version` | Body | 否 | `string` | 软件版本，默认 `""`，最长 `120` |
| `rollback` | Body | 否 | `string` | 回滚模板内容，默认 `""`，最长 `200000` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 接口调用是否成功 |
| `data.valid` | `boolean` | 整体是否无错误 |
| `data.syntax_valid` | `boolean` | 语法是否合法 |
| `data.render_valid` | `boolean` | 试渲染是否成功 |
| `data.required_variables` | `string[]` | 模板引用变量列表 |
| `data.missing_variables` | `string[]` | 缺失且无默认值的变量列表 |
| `data.issues` | `object[]` | 错误项列表（含 `code`、`severity`、`message` 及可选 `line`/`variables`） |
| `data.warnings` | `object[]` | 告警项列表（含 `code`、`severity`、`message`） |
| `data.rendered` | `string` | 试渲染输出 |
| `data.rendered_rollback` | `string` | 回滚模板试渲染输出 |
| `data.risk_level` | `string` | 风险等级（`none`/`high`/`critical`） |
| `data.risk_items` | `object[]` | 命中的高危命令（含 `severity`、`line`、`command`、`message`） |
| `data.command_count` | `integer` | 有效命令行数 |
| `data.vendor` | `string` | 传入厂商 |
| `data.platform` | `string` | 传入平台 |
| `data.software_version` | `string` | 传入软件版本 |
| `data.official_references` | `object[]` | 官方文档参考条目 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/templates/validate" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"content":"vlan {{ vlan_id }}","variables":{"vlan_id":100},"vendor":"Cisco","platform":"cisco_ios"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/templates/validate",
    json_body={'content': 'vlan {{ vlan_id }}',
     'variables': {'vlan_id': 100},
     'vendor': 'Cisco',
     'platform': 'cisco_ios'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "valid": true, "syntax_valid": true, "render_valid": true, "required_variables": ["vlan_id"], "missing_variables": [], "issues": [], "warnings": [], "rendered": "vlan 100", "rendered_rollback": "", "risk_level": "none", "risk_items": [], "command_count": 1 }
}
```

### 6. 业务错误码
无特有业务错误码；校验失败通过 `data.valid=false` 与 `data.issues` 返回。公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 校验配置模板语法（别名）（`POST /api/config-templates/validate`）

### 1. 接口描述
- **功能说明**：`POST /api/templates/validate` 的双路径别名，与主路径共用同一个处理函数 `validate_configuration_template`。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：与 `POST /api/templates/validate` 完全一致。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-templates/validate`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `content` | Body | 是 | `string` | Jinja2 模板内容，最长 `200000` 字符 |
| `variables` | Body | 否 | `object` | 试渲染变量键值对，默认 `{}` |
| `vendor` | Body | 否 | `string` | 厂商名称，默认 `""` |
| `platform` | Body | 否 | `string` | 平台名称，默认 `""` |
| `software_version` | Body | 否 | `string` | 软件版本，默认 `""` |
| `rollback` | Body | 否 | `string` | 回滚模板内容，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：结构与 `POST /api/templates/validate` 完全一致（含 `success` 与 `data`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-templates/validate" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"content":"hostname {{ host }}","variables":{"host":"sw-01"}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-templates/validate",
    json_body={'content': 'hostname {{ host }}', 'variables': {'host': 'sw-01'}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "valid": true, "syntax_valid": true, "render_valid": true, "required_variables": ["host"], "missing_variables": [], "rendered": "hostname sw-01", "risk_level": "none", "command_count": 1 }
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取本地或外部模板列表（`GET /api/templates`）

### 1. 接口描述
- **功能说明**：若配置了 `CONFIG_MANAGEMENT_URL`，优先拉取外部配置管理接口数据；否则（或外部不可用时）读取带短 TTL 内存缓存的本地模板列表（自动过滤 `status='archived'`）。
- **鉴权与权限**：路由未显式绑定 `require_permission` / `require_role`（参见 [authentication.md](../../authentication.md)）。
- **限额与约束**：缓存 TTL 由 `TEMPLATES_CACHE_TTL_SECONDS` 控制（默认 `2` 秒）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/templates`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`（外部接口异常透传除外），本地元素包含基础列 `id`、`name`、`type`、`category`、`vendor`、`content`、`rollback`、`description`、`platform_family`、`software_version`、`official_reference`、`validation_status`、`lastUsed`；启用模板中心列时额外返回 `code`、`source_type`、`risk_level`、`status`、`current_version`、`is_official`、`created_by`、`created_at`、`updated_at`、`variable_schema_json`、`example_values_json`、`usage_notes`、`risk_notes`、`tags_json`、`favorite_count`、`use_count`、`quality_score`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/templates" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/templates")
print(resp.data)
```
- **成功响应示例**：
```json
[
  { "id": "tpl-001", "name": "VLAN 基础配置", "type": "Jinja2", "category": "custom", "vendor": "Cisco", "platform_family": "cisco_ios", "current_version": "1.0", "status": "draft" }
]
```

### 6. 业务错误码
无特有业务错误码；外部接口异常时自动回退至本地缓存。公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建自定义配置模板（`POST /api/templates`）

### 1. 接口描述
- **功能说明**：规范化厂商/平台与变量 Schema，校验语法通过后创建自定义模板（初始状态 `draft`，版本 `1.0`）并写入版本表与审计日志 `TEMPLATE_CREATE`。与 `POST /api/config-templates` 共享同一处理函数。
- **鉴权与权限**：需具备 `configuration:update` 权限。
- **限额与约束**：模板语法无效或厂商/平台不合法时返回 `422`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/templates`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `id` | Body | 否 | `string` | 自定义模板 ID，省略时生成 UUID |
| `name` | Body | 否 | `string` | 模板名称 |
| `type` | Body | 否 | `string` | 模板类型，默认 `"Jinja2"` |
| `category` | Body | 否 | `string` | 分类，默认 `"custom"` |
| `vendor` | Body | 否 | `string` | 厂商名称 |
| `platform_family` | Body | 否 | `string` | 平台族代码 |
| `software_version` | Body | 否 | `string` | 适用软件版本 |
| `content` | Body | 否 | `string` | Jinja2 模板正文 |
| `rollback` | Body | 否 | `string` | 回滚模板正文 |
| `description` | Body | 否 | `string` | 模板描述 |
| `code` | Body | 否 | `string` | 模板编码，默认 `custom-<id前8位>` |
| `variable_schema` | Body | 否 | `object[]` | 显式变量元数据列表 |
| `example_values` | Body | 否 | `object` | 示例参数值 |
| `usage_notes` | Body | 否 | `string` | 使用说明 |
| `risk_notes` | Body | 否 | `string` | 风险说明 |
| `tags` | Body | 否 | `string[]` | 标签列表 |
| `lastUsed` | Body | 否 | `string \| null` | 最近使用时间 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `id` | `string` | 模板 ID |
| `version` | `string` | 初始版本号（`"1.0"`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/templates" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name":"新建VLAN","vendor":"Cisco","platform_family":"cisco_ios","content":"vlan {{ vlan_id }}","example_values":{"vlan_id":100}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/templates",
    json_body={'name': '新建VLAN',
     'vendor': 'Cisco',
     'platform_family': 'cisco_ios',
     'content': 'vlan {{ vlan_id }}',
     'example_values': {'vlan_id': 100}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "id": "tpl-002", "version": "1.0" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `422` | 校验问题数组或错误文本 | 语法校验失败或厂商/平台不合法 |
| `500` | 异常详情 | 数据库写入失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建自定义配置模板（别名）（`POST /api/config-templates`）

### 1. 接口描述
- **功能说明**：`POST /api/templates` 的双路径别名，与主路径共用同一个处理函数 `create_template`。
- **鉴权与权限**：需具备 `configuration:update` 权限。
- **限额与约束**：与 `POST /api/templates` 完全一致。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-templates`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 否 | `string` | 模板名称 |
| `type` | Body | 否 | `string` | 模板类型，默认 `"Jinja2"` |
| `category` | Body | 否 | `string` | 分类，默认 `"custom"` |
| `vendor` | Body | 否 | `string` | 厂商名称 |
| `platform_family` | Body | 否 | `string` | 平台族代码 |
| `content` | Body | 否 | `string` | Jinja2 模板正文 |
| `rollback` | Body | 否 | `string` | 回滚模板正文 |
| `variable_schema` | Body | 否 | `object[]` | 变量元数据列表 |
| `example_values` | Body | 否 | `object` | 示例参数值 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `id` | `string` | 模板 ID |
| `version` | `string` | 初始版本号（`"1.0"`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-templates" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name":"新建VLAN","vendor":"Cisco","platform_family":"cisco_ios","content":"vlan {{ vlan_id }}","example_values":{"vlan_id":100}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-templates",
    json_body={'name': '新建VLAN',
     'vendor': 'Cisco',
     'platform_family': 'cisco_ios',
     'content': 'vlan {{ vlan_id }}',
     'example_values': {'vlan_id': 100}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "id": "tpl-003", "version": "1.0" }
```

### 6. 业务错误码
同 `POST /api/templates`（`422`、`500`）。公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新自定义配置模板（`PUT /api/templates/{template_id}`）

### 1. 接口描述
- **功能说明**：更新指定自定义模板；若受审字段或变量定义发生变更，自动递增版本号、重置 `validation_status`/`status` 为 `draft` 并写入新版本记录与审计日志 `TEMPLATE_UPDATE`。与 `PUT /api/config-templates/{template_id}` 共享同一处理函数。
- **鉴权与权限**：需具备 `configuration:update` 权限。
- **限额与约束**：官方模板只读，尝试修改返回 `403`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/templates/{template_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `name` | Body | 否 | `string` | 模板名称 |
| `type` | Body | 否 | `string` | 模板类型 |
| `category` | Body | 否 | `string` | 分类 |
| `vendor` | Body | 否 | `string` | 厂商名称 |
| `platform_family` | Body | 否 | `string` | 平台族代码 |
| `software_version` | Body | 否 | `string` | 软件版本 |
| `content` | Body | 否 | `string` | 模板正文 |
| `rollback` | Body | 否 | `string` | 回滚模板正文 |
| `description` | Body | 否 | `string` | 描述 |
| `variable_schema` | Body | 否 | `object[]` | 变量元数据列表 |
| `example_values` | Body | 否 | `object` | 示例参数值 |
| `usage_notes` | Body | 否 | `string` | 使用说明 |
| `risk_notes` | Body | 否 | `string` | 风险说明 |
| `tags` | Body | 否 | `string[]` | 标签列表 |
| `lastUsed` | Body | 否 | `string \| null` | 最近使用时间 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `id` | `string` | 模板 ID |
| `version` | `string` | 更新后的版本号 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/templates/tpl-002" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"content":"vlan {{ vlan_id }}\n name {{ vlan_name }}","example_values":{"vlan_id":100,"vlan_name":"USERS"}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/templates/tpl-002",
    json_body={'content': 'vlan {{ vlan_id }}\n name {{ vlan_name }}',
     'example_values': {'vlan_id': 100, 'vlan_name': 'USERS'}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "id": "tpl-002", "version": "1.1" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `403` | `Official templates are read-only; copy it before editing` | 官方模板禁止直接修改 |
| `404` | `Template not found` | 模板不存在 |
| `422` | 校验问题数组或错误文本 | 语法或厂商/平台校验失败 |
| `500` | 异常详情 | 数据库更新失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新自定义配置模板（别名）（`PUT /api/config-templates/{template_id}`）

### 1. 接口描述
- **功能说明**：`PUT /api/templates/{template_id}` 的双路径别名，与主路径共用处理函数 `update_template`。
- **鉴权与权限**：需具备 `configuration:update` 权限。
- **限额与约束**：与 `PUT /api/templates/{template_id}` 完全一致。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/config-templates/{template_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `name` | Body | 否 | `string` | 模板名称 |
| `content` | Body | 否 | `string` | 模板正文 |
| `rollback` | Body | 否 | `string` | 回滚模板正文 |
| `variable_schema` | Body | 否 | `object[]` | 变量元数据列表 |
| `example_values` | Body | 否 | `object` | 示例参数值 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `id` | `string` | 模板 ID |
| `version` | `string` | 更新后的版本号 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/config-templates/tpl-002" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"description":"补充说明"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/config-templates/tpl-002", json_body={'description': '补充说明'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "id": "tpl-002", "version": "1.1" }
```

### 6. 业务错误码
同 `PUT /api/templates/{template_id}`（`403`、`404`、`422`、`500`）。公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 归档自定义配置模板（`DELETE /api/templates/{template_id}`）

### 1. 接口描述
- **功能说明**：软删除自定义模板（将 `status` 置为 `archived`、`validation_status` 置为 `draft`），写入审计事件 `TEMPLATE_DELETE`。与 `DELETE /api/config-templates/{template_id}` 共享同一处理函数。
- **鉴权与权限**：需具备 `configuration:update` 权限。
- **限额与约束**：官方模板不可归档（返回 `403`）；重复归档幂等返回 `already_archived: true`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/templates/{template_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `archived` | `boolean` | 固定为 `true` |
| `already_archived` | `boolean` | 调用前是否已处于归档状态 |
| `id` | `string` | 模板 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/templates/tpl-002" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/templates/tpl-002")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "archived": true, "already_archived": false, "id": "tpl-002" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `403` | `Official templates are read-only; archive a custom copy instead` | 官方模板禁止归档 |
| `404` | `Template not found` | 模板不存在 |
| `500` | 异常详情 | 数据库写入失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 归档自定义配置模板（别名）（`DELETE /api/config-templates/{template_id}`）

### 1. 接口描述
- **功能说明**：`DELETE /api/templates/{template_id}` 的双路径别名，与主路径共用处理函数 `delete_template`。
- **鉴权与权限**：需具备 `configuration:update` 权限。
- **限额与约束**：与 `DELETE /api/templates/{template_id}` 完全一致。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/config-templates/{template_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `archived` | `boolean` | 固定为 `true` |
| `already_archived` | `boolean` | 调用前是否已归档 |
| `id` | `string` | 模板 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/config-templates/tpl-002" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/config-templates/tpl-002")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "archived": true, "already_archived": true, "id": "tpl-002" }
```

### 6. 业务错误码
同 `DELETE /api/templates/{template_id}`（`403`、`404`、`500`）。公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取全局变量列表（`GET /api/vars`）

### 1. 接口描述
- **功能说明**：读取 `global_vars` 表中的全部全局变量键值对。
- **鉴权与权限**：路由未显式绑定 `require_permission` / `require_role`（参见 [authentication.md](../../authentication.md)）。
- **限额与约束**：无分页参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/vars`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，元素字段如下：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 变量 ID |
| `key` | `string` | 变量键名 |
| `value` | `string` | 变量值 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/vars" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/vars")
print(resp.data)
```
- **成功响应示例**：
```json
[{ "id": "var-001", "key": "ntp_server", "value": "198.51.100.123" }]
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建全局变量（`POST /api/vars`）

### 1. 接口描述
- **功能说明**：新增一条全局变量并写入审计日志 `GLOBAL_VAR_CREATE`。
- **鉴权与权限**：路由未显式绑定 `require_permission` / `require_role`（参见 [authentication.md](../../authentication.md)）。
- **限额与约束**：无特有约束。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/vars`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `key` | Body | 否 | `string` | 变量键名 |
| `value` | Body | 否 | `string` | 变量值 |
| `actor_username` | Body | 否 | `string` | 审计操作人用户名，默认 `"admin"` |
| `actor_role` | Body | 否 | `string` | 审计操作人角色，默认 `"Administrator"` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 生成的变量 UUID |
| `key` | `string \| null` | 变量键名 |
| `value` | `string \| null` | 变量值 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/vars" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"key":"dns_primary","value":"198.51.100.53"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/vars", json_body={'key': 'dns_primary', 'value': '198.51.100.53'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "var-002", "key": "dns_primary", "value": "198.51.100.53" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `500` | 异常详情 | 数据库写入失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新全局变量（`PUT /api/vars/{var_id}`）

### 1. 接口描述
- **功能说明**：更新指定 ID 的全局变量键值并写入审计日志 `GLOBAL_VAR_UPDATE`。
- **鉴权与权限**：路由未显式绑定 `require_permission` / `require_role`（参见 [authentication.md](../../authentication.md)）。
- **限额与约束**：无特有约束。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/vars/{var_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `var_id` | Path | 是 | `string` | 全局变量 ID |
| `key` | Body | 否 | `string` | 变量键名 |
| `value` | Body | 否 | `string` | 变量值 |
| `actor_username` | Body | 否 | `string` | 审计操作人用户名，默认 `"admin"` |
| `actor_role` | Body | 否 | `string` | 审计操作人角色，默认 `"Administrator"` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/vars/var-002" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"key":"dns_primary","value":"198.51.100.54"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/vars/var-002", json_body={'key': 'dns_primary', 'value': '198.51.100.54'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `500` | 异常详情 | 数据库更新失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除全局变量（`DELETE /api/vars/{var_id}`）

### 1. 接口描述
- **功能说明**：物理删除指定 ID 的全局变量并写入审计日志 `GLOBAL_VAR_DELETE`。
- **鉴权与权限**：路由未显式绑定 `require_permission` / `require_role`（参见 [authentication.md](../../authentication.md)）。
- **限额与约束**：无特有约束。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/vars/{var_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `var_id` | Path | 是 | `string` | 全局变量 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/vars/var-002" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/vars/var-002")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `500` | 异常详情 | 数据库删除失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分页检索配置模板中心（`GET /api/config-templates`）

### 1. 接口描述
- **功能说明**：按关键字、厂商、平台、分类、来源、状态、风险等级与排序规则分页检索配置模板中心资产；未传 `status` 时默认排除 `archived`。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：`page >= 1`；`page_size` 范围 `1..200`，默认 `50`；`sort` 仅允许 `name`/`updated`/`usage`/`quality`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-templates`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `keyword` | Query | 否 | `string` | 关键字（匹配名称、描述、厂商、平台、分类、编码、正文、标签），最长 `200` |
| `vendor` | Query | 否 | `string` | 厂商精确过滤（忽略大小写），最长 `80` |
| `platform` | Query | 否 | `string` | 平台精确过滤（忽略大小写），最长 `120` |
| `category` | Query | 否 | `string` | 分类过滤，最长 `80` |
| `source_type` | Query | 否 | `string` | 来源过滤（`official`/`custom`），最长 `40` |
| `status` | Query | 否 | `string` | 状态过滤，最长 `40` |
| `risk_level` | Query | 否 | `string` | 风险等级过滤，最长 `40` |
| `sort` | Query | 否 | `string` | 排序（`name`/`updated`/`usage`/`quality`），默认 `"updated"` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `50`，范围 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 序列化后的模板摘要列表（含 `variable_count`、`is_official`、`is_favorite`、`quality`、`quality_score`、`tags`、`current_version` 等） |
| `total` | `integer` | 匹配总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数（至少为 `1`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-templates?vendor=Cisco&sort=quality&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/config-templates",
    params={'vendor': 'Cisco', 'sort': 'quality', 'page': '1', 'page_size': '20'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [{ "id": "tpl-001", "name": "VLAN 基础配置", "vendor": "Cisco", "variable_count": 2, "is_official": false, "is_favorite": true, "quality_score": 80, "tags": [] }],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "total_pages": 1
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取配置模板详情（`GET /api/config-templates/{template_id}`）

### 1. 接口描述
- **功能说明**：获取指定模板详情，包括当前（或指定）版本源码、变量 Schema、示例值、历史版本列表及兼容性清单。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：模板不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-templates/{template_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `version` | Query | 否 | `string` | 指定版本号，默认取 `current_version`，最长 `40` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 模板 ID |
| `name` | `string` | 模板名称 |
| `current_version` | `string` | 选定版本号 |
| `source_type` | `string` | 来源（`official`/`custom`） |
| `is_official` | `boolean` | 是否官方模板 |
| `is_favorite` | `boolean` | 当前用户是否收藏 |
| `quality` | `object` | 质量评估明细（含 `score` 与 `checks`） |
| `quality_score` | `integer` | 质量分（0–100） |
| `tags` | `string[]` | 标签列表 |
| `version` | `object` | 当前版本详情（含 `source`、`rollback_source`、`variable_schema`、`example_values`、`render_options`） |
| `variable_schema` | `object[]` | 规范化变量元数据列表 |
| `example_values` | `object` | 示例变量值 |
| `versions` | `object[]` | 历史版本列表 |
| `compatibility` | `object[]` | 兼容性记录列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-templates/tpl-001?version=1.0" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-templates/tpl-001", params={'version': '1.0'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "tpl-001",
  "name": "VLAN 基础配置",
  "current_version": "1.0",
  "is_official": false,
  "is_favorite": true,
  "quality_score": 80,
  "variable_schema": [{ "name": "vlan_id", "type": "vlan_id", "required": true }],
  "versions": [],
  "compatibility": []
}
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 校验模板参数值（`POST /api/config-templates/{template_id}/validate-parameters`）

### 1. 接口描述
- **功能说明**：按模板指定版本的变量 Schema 对输入参数进行强类型校验与规范化（VLAN/IPv4/IPv6/掩码/ASN/MAC/接口名/枚举/危险字符检查）。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：模板不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-templates/{template_id}/validate-parameters`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `version` | Body | 否 | `string` | 模板版本号，默认 `""`，最长 `40` |
| `parameters` | Body | 否 | `object` | 待校验的参数键值对，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `valid` | `boolean` | 参数校验是否通过 |
| `errors` | `object[]` | 错误列表（含 `field`、`code`、`message`） |
| `warnings` | `object[]` | 告警列表 |
| `normalized_values` | `object` | 规范化后的参数值 |
| `sources` | `object` | 参数值来源（`user`/`template_default`） |
| `used_variables` | `string[]` | 实际使用变量列表 |
| `defaulted_variables` | `string[]` | 采用默认值的变量列表 |
| `vendor` | `string` | 模板厂商 |
| `platform` | `string` | 模板平台 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-templates/tpl-001/validate-parameters" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"version":"1.0","parameters":{"vlan_id":100}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-templates/tpl-001/validate-parameters",
    json_body={'version': '1.0', 'parameters': {'vlan_id': 100}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "valid": true,
  "errors": [],
  "warnings": [],
  "normalized_values": { "vlan_id": 100 },
  "sources": { "vlan_id": "user" },
  "used_variables": ["vlan_id"],
  "defaulted_variables": []
}
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 渲染配置模板（`POST /api/config-templates/{template_id}/render`）

### 1. 接口描述
- **功能说明**：校验参数并渲染指定版本模板与回滚模板，对敏感字段执行脱敏后写入 `config_template_render_history`，同时递增模板 `use_count` 并刷新 `quality_score`。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：`options` 默认 `{strict: true, trim_blank_lines: true, include_source_map: true}`；`source_map` 最多返回 `2000` 条。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-templates/{template_id}/render`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `version` | Body | 否 | `string` | 模板版本号，最长 `40` |
| `parameters` | Body | 否 | `object` | 渲染参数键值对 |
| `parameter_profile_id` | Body | 否 | `string` | 关联参数方案 ID，最长 `100` |
| `options` | Body | 否 | `object` | 渲染选项（`strict`、`trim_blank_lines`、`include_source_map`） |
| `device_ids` | Body | 否 | `string[]` | 预留设备 ID 列表（最多 `100`） |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 渲染是否成功 |
| `render_status` | `string` | 状态（`success`/`parameter_error`/`render_error`） |
| `rendered_output` | `string` | 脱敏后的渲染结果 |
| `rendered_rollback` | `string` | 脱敏后的回滚配置（渲染成功时返回） |
| `line_count` | `integer` | 输出行数 |
| `command_count` | `integer` | 有效命令数 |
| `used_variables` | `string[]` | 已使用变量 |
| `defaulted_variables` | `string[]` | 使用默认值的变量 |
| `warnings` | `object[]` | 告警列表 |
| `errors` | `object[]` | 错误列表 |
| `risk_level` | `string` | 风险等级 |
| `risk_items` | `object[]` | 高危命令明细 |
| `source_map` | `object[]` | 行号与变量溯源映射 |
| `parameter_validation` | `object` | 参数校验与脱敏结果 |
| `official_references` | `object[]` | 官方文档参考 |
| `template_id` | `string` | 模板 ID |
| `template_version` | `string` | 实际渲染版本 |
| `quality_score` | `integer` | 模板质量分 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-templates/tpl-001/render" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"parameters":{"vlan_id":100},"options":{"strict":true,"trim_blank_lines":true,"include_source_map":true}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-templates/tpl-001/render",
    json_body={'parameters': {'vlan_id': 100},
     'options': {'strict': True, 'trim_blank_lines': True, 'include_source_map': True}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "render_status": "success",
  "rendered_output": "vlan 100\n",
  "line_count": 1,
  "command_count": 1,
  "risk_level": "none",
  "template_id": "tpl-001",
  "template_version": "1.0",
  "quality_score": 80
}
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 按设备批量渲染模板（`POST /api/config-templates/{template_id}/render-per-device`）

### 1. 接口描述
- **功能说明**：为 `device_ids` 中的每台设备自动注入 `device` 对象及 `device.hostname`/`device.ip_address`/`device.model`/`device.version` 上下文后逐台渲染。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：`device_ids` 不能为空且最多 `100` 台；为空时返回 `422`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-templates/{template_id}/render-per-device`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `device_ids` | Body | 是 | `string[]` | 目标设备 ID 列表（1–100 台） |
| `version` | Body | 否 | `string` | 模板版本号 |
| `parameters` | Body | 否 | `object` | 公共渲染参数 |
| `parameter_profile_id` | Body | 否 | `string` | 参数方案 ID |
| `options` | Body | 否 | `object` | 渲染选项 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 每台设备的渲染结果（含 `device_id`、`hostname`、`success`、`render_status`、`rendered_output`、`warnings`、`errors`、`template_version`） |
| `total` | `integer` | 实际匹配到的设备数 |
| `success_count` | `integer` | 成功渲染设备数 |
| `failed_count` | `integer` | 失败渲染设备数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-templates/tpl-001/render-per-device" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_ids":["dev-001"],"parameters":{"vlan_id":100}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-templates/tpl-001/render-per-device",
    json_body={'device_ids': ['dev-001'], 'parameters': {'vlan_id': 100}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [{ "device_id": "dev-001", "hostname": "core-sw-01", "success": true, "render_status": "success", "rendered_output": "vlan 100\n", "warnings": [], "errors": [], "template_version": "1.0" }],
  "total": 1,
  "success_count": 1,
  "failed_count": 0
}
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |
| `422` | `至少选择一台设备` | `device_ids` 为空 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取模板参数方案列表（`GET /api/config-templates/{template_id}/parameter-profiles`）

### 1. 接口描述
- **功能说明**：获取指定模板的全局参数方案（`global`/`official_example`）及当前用户创建的参数方案。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：按 `is_default DESC, updated_at DESC` 排序。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-templates/{template_id}/parameter-profiles`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，含 `id`、`template_id`、`template_version`、`name`、`description`、`values`（`object`）、`value_sources`（`object`）、`scope`、`is_default`（`boolean`）、`created_by`、`created_at`、`updated_at`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-templates/tpl-001/parameter-profiles" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-templates/tpl-001/parameter-profiles")
print(resp.data)
```
- **成功响应示例**：
```json
[{ "id": "prf-001", "template_id": "tpl-001", "template_version": "1.0", "name": "办公网标准VLAN", "values": { "vlan_id": 100 }, "scope": "private", "is_default": true }]
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建模板参数方案（`POST /api/config-templates/{template_id}/parameter-profiles`）

### 1. 接口描述
- **功能说明**：校验参数值并保存为参数方案（敏感字段值落库前自动脱敏）。若 `is_default=true`，取消当前用户在该模板下的其他默认方案。
- **鉴权与权限**：需具备 `configuration:read` 权限；`Viewer` 角色禁止创建 `team`/`global`/`official_example` 共享方案。
- **限额与约束**：参数校验不通过返回 `422`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-templates/{template_id}/parameter-profiles`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `name` | Body | 是 | `string` | 方案名称，长度 `1..120` |
| `description` | Body | 否 | `string` | 描述，最长 `1000` |
| `version` | Body | 否 | `string` | 模板版本号，最长 `40` |
| `values` | Body | 否 | `object` | 参数键值对 |
| `value_sources` | Body | 否 | `object` | 参数来源映射 |
| `scope` | Body | 否 | `string` | 可见范围（`private`/`team`/`global`/`official_example`），默认 `"private"` |
| `is_default` | Body | 否 | `boolean` | 是否设为默认，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新建参数方案 ID |
| `success` | `boolean` | 是否成功 |
| `compatibility` | `string` | 固定返回 `"compatible"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-templates/tpl-001/parameter-profiles" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name":"办公网标准VLAN","values":{"vlan_id":100},"scope":"private","is_default":true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-templates/tpl-001/parameter-profiles",
    json_body={'name': '办公网标准VLAN',
     'values': {'vlan_id': 100},
     'scope': 'private',
     'is_default': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "prf-002", "success": true, "compatibility": "compatible" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `403` | `无权创建共享参数方案` | `Viewer` 尝试创建共享范围方案 |
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |
| `422` | 参数错误列表 | 参数值未通过 Schema 校验 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新模板参数方案（`PUT /api/config-templates/{template_id}/parameter-profiles/{profile_id}`）

### 1. 接口描述
- **功能说明**：校验并更新当前用户创建的指定参数方案。
- **鉴权与权限**：需具备 `configuration:read` 权限；仅允许修改本人创建的方案。
- **限额与约束**：参数无效返回 `422`；不存在或非本人创建返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/config-templates/{template_id}/parameter-profiles/{profile_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `profile_id` | Path | 是 | `string` | 参数方案 ID |
| `name` | Body | 是 | `string` | 方案名称，长度 `1..120` |
| `description` | Body | 否 | `string` | 描述，最长 `1000` |
| `version` | Body | 否 | `string` | 模板版本号，最长 `40` |
| `values` | Body | 否 | `object` | 参数键值对 |
| `value_sources` | Body | 否 | `object` | 参数来源映射 |
| `scope` | Body | 否 | `string` | 可见范围（`private`/`team`/`global`/`official_example`） |
| `is_default` | Body | 否 | `boolean` | 是否设为默认 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/config-templates/tpl-001/parameter-profiles/prf-002" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name":"办公网标准VLAN-v2","values":{"vlan_id":200},"scope":"private","is_default":false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/config-templates/tpl-001/parameter-profiles/prf-002",
    json_body={'name': '办公网标准VLAN-v2',
     'values': {'vlan_id': 200},
     'scope': 'private',
     'is_default': False},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` / `参数方案不存在或无权修改` | 模板不存在、方案不存在或非创建人 |
| `422` | 参数错误列表 | 参数未通过校验 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除模板参数方案（`DELETE /api/config-templates/{template_id}/parameter-profiles/{profile_id}`）

### 1. 接口描述
- **功能说明**：删除当前用户创建的指定参数方案。
- **鉴权与权限**：需具备 `configuration:read` 权限；仅创建人可删。
- **限额与约束**：不存在或无权删除时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/config-templates/{template_id}/parameter-profiles/{profile_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `profile_id` | Path | 是 | `string` | 参数方案 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/config-templates/tpl-001/parameter-profiles/prf-002" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/config-templates/tpl-001/parameter-profiles/prf-002")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `参数方案不存在或无权删除` | 方案不存在或非本人创建 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 导出模板参数方案（`GET /api/config-templates/{template_id}/parameter-profiles/{profile_id}/export`）

### 1. 接口描述
- **功能说明**：将全局或本人创建的参数方案导出为 JSON 下载文件（`format: "nexora-template-profile"`）。
- **鉴权与权限**：需具备 `configuration:export` 权限。
- **限额与约束**：不存在或无权导出时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-templates/{template_id}/parameter-profiles/{profile_id}/export`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `profile_id` | Path | 是 | `string` | 参数方案 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：JSON 附件下载（`template-profile-<profile_id>.json`），结构包含 `format`（`"nexora-template-profile"`）与 `profile`（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -OJ "https://<nexora-host>/api/config-templates/tpl-001/parameter-profiles/prf-001/export" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-templates/tpl-001/parameter-profiles/prf-001/export")
print(resp.data)
```
- **成功响应示例**：
```json
{ "format": "nexora-template-profile", "profile": { "id": "prf-001", "name": "办公网标准VLAN", "values": { "vlan_id": 100 }, "is_default": true } }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `参数方案不存在或无权导出` | 方案不存在或无访问权限 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 导入模板参数方案（`POST /api/config-templates/{template_id}/parameter-profiles/import`）

### 1. 接口描述
- **功能说明**：导入 JSON 格式的参数方案并强制设为 `scope="private"`、`is_default=false`。
- **鉴权与权限**：需具备 `configuration:create` 权限。
- **限额与约束**：复用创建参数方案的参数 Schema 校验逻辑。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-templates/{template_id}/parameter-profiles/import`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `profile` | Body | 是 | `object` | 导出的方案对象（读取 `name`、`description`、`template_version`/`version`、`values`、`value_sources`） |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新建参数方案 ID |
| `success` | `boolean` | 是否成功 |
| `compatibility` | `string` | 固定为 `"compatible"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-templates/tpl-001/parameter-profiles/import" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"profile":{"name":"导入方案","template_version":"1.0","values":{"vlan_id":100}}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-templates/tpl-001/parameter-profiles/import",
    json_body={'profile': {'name': '导入方案', 'template_version': '1.0', 'values': {'vlan_id': 100}}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "prf-003", "success": true, "compatibility": "compatible" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |
| `422` | 参数错误列表 | 参数未通过 Schema 校验 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取模板渲染统计（`GET /api/config-templates/{template_id}/statistics`）

### 1. 接口描述
- **功能说明**：统计指定模板的渲染次数、成功/失败数、成功率与最近渲染时间（非管理员仅统计本人记录）。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：`render_status` 为 `success` 或 `warning` 计为成功。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-templates/{template_id}/statistics`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `total_renders` | `integer` | 总渲染次数 |
| `success_count` | `integer` | 成功次数 |
| `failure_count` | `integer` | 失败次数 |
| `success_rate` | `number \| null` | 成功率百分比（保留 1 位小数，无记录时为 `null`） |
| `last_rendered_at` | `string` | 最近渲染时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-templates/tpl-001/statistics" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-templates/tpl-001/statistics")
print(resp.data)
```
- **成功响应示例**：
```json
{ "total_renders": 10, "success_count": 9, "failure_count": 1, "success_rate": 90.0, "last_rendered_at": "2026-12-29T05:00:00+00:00" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取模板测试用例列表（`GET /api/config-templates/{template_id}/tests`）

### 1. 接口描述
- **功能说明**：获取指定模板的全部测试用例（按 `created_at DESC` 排序）。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：模板不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-templates/{template_id}/tests`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，每项含 `id`、`template_id`、`template_version`、`name`、`parameters`（`object`）、`expected_contains`（`string[]`）、`expected_not_contains`（`string[]`）、`expected_risk_level`、`last_status`、`last_result`（`object`）、`last_run_at`、`created_by`、`created_at`、`updated_at`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-templates/tpl-001/tests" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-templates/tpl-001/tests")
print(resp.data)
```
- **成功响应示例**：
```json
[{ "id": "tst-001", "template_id": "tpl-001", "name": "基础VLAN用例", "parameters": { "vlan_id": 100 }, "expected_contains": ["vlan 100"], "expected_not_contains": ["shutdown"], "last_status": "passed" }]
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建模板测试用例（`POST /api/config-templates/{template_id}/tests`）

### 1. 接口描述
- **功能说明**：为指定配置模板新增一条回归断言测试用例。
- **鉴权与权限**：需具备 `configuration:create` 权限。
- **限额与约束**：`expected_contains` 与 `expected_not_contains` 各最多 `100` 项。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-templates/{template_id}/tests`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `name` | Body | 是 | `string` | 用例名称，长度 `1..160` |
| `version` | Body | 否 | `string` | 模板版本，默认 `"1.0"`，最长 `40` |
| `parameters` | Body | 否 | `object` | 测试参数键值对 |
| `expected_contains` | Body | 否 | `string[]` | 期望包含的子串列表，最多 `100` |
| `expected_not_contains` | Body | 否 | `string[]` | 期望不包含的子串列表，最多 `100` |
| `expected_risk_level` | Body | 否 | `string` | 期望风险等级，最长 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 用例 ID |
| `success` | `boolean` | 是否成功 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-templates/tpl-001/tests" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name":"基础VLAN用例","parameters":{"vlan_id":100},"expected_contains":["vlan 100"],"expected_risk_level":"none"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-templates/tpl-001/tests",
    json_body={'name': '基础VLAN用例',
     'parameters': {'vlan_id': 100},
     'expected_contains': ['vlan 100'],
     'expected_risk_level': 'none'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "tst-002", "success": true }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 运行模板测试用例（`POST /api/config-templates/{template_id}/tests/{test_id}/run`）

### 1. 接口描述
- **功能说明**：执行指定测试用例的渲染并校验期望包含/排除文本与期望风险等级，落库更新 `last_status` 与 `last_result_json`。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：模板或测试用例不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-templates/{template_id}/tests/{test_id}/run`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `test_id` | Path | 是 | `string` | 测试用例 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 用例 ID |
| `success` | `boolean` | 渲染及全部断言是否通过 |
| `failures` | `string[]` | 未通过断言原因列表 |
| `render_status` | `string` | 渲染状态 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-templates/tpl-001/tests/tst-002/run" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/config-templates/tpl-001/tests/tst-002/run")
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "tst-002", "success": true, "failures": [], "render_status": "success" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` / `模板测试用例不存在` | 模板或用例不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取模板审核记录（`GET /api/config-templates/{template_id}/reviews`）

### 1. 接口描述
- **功能说明**：获取指定模板的审核流转记录列表（按 `reviewed_at DESC` 排序）。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：模板不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-templates/{template_id}/reviews`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，含 `id`、`template_id`、`template_version`、`action`、`note`、`reviewer`、`reviewed_at`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-templates/tpl-001/reviews" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-templates/tpl-001/reviews")
print(resp.data)
```
- **成功响应示例**：
```json
[{ "id": "rev-001", "template_id": "tpl-001", "template_version": "1.0", "action": "publish", "note": "审核通过", "reviewer": "admin", "reviewed_at": "2026-12-29T05:00:00+00:00" }]
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 提交模板审核动作（`POST /api/config-templates/{template_id}/reviews`）

### 1. 接口描述
- **功能说明**：对指定模板版本执行状态流转动作（`submit`/`approve`/`reject`/`publish`/`archive`），同步更新 `templates` 与 `config_template_versions` 状态。
- **鉴权与权限**：需具备 `configuration:update` 权限；执行 `approve`/`publish`/`archive` 时额外要求角色为 `Administrator` 或 `Operator`。
- **限额与约束**：`note` 最长 `2000` 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-templates/{template_id}/reviews`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `version` | Body | 否 | `string` | 模板版本，默认取当前版本，最长 `40` |
| `action` | Body | 是 | `string` | 审核动作（`submit`/`approve`/`reject`/`publish`/`archive`） |
| `note` | Body | 否 | `string` | 审核备注，最长 `2000` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `status` | `string` | 转换后状态（`review`/`draft`/`published`/`archived`） |
| `version` | `string` | 操作的目标版本号 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-templates/tpl-001/reviews" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"version":"1.0","action":"publish","note":"核验无误"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-templates/tpl-001/reviews",
    json_body={'version': '1.0', 'action': 'publish', 'note': '核验无误'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "status": "published", "version": "1.0" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `403` | `当前角色不能完成模板审核或发布` | 角色无权执行 `approve`/`publish`/`archive` |
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 新增模板版本（`POST /api/config-templates/{template_id}/versions`）

### 1. 接口描述
- **功能说明**：为指定模板写入新的版本快照。若 `status="published"`，同时把主模板的当前内容与 `current_version` 切换至该版本。
- **鉴权与权限**：需具备 `configuration:update` 权限。
- **限额与约束**：`source`/`rollback_source` 最长 `200000`；版本号冲突返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-templates/{template_id}/versions`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `version` | Body | 是 | `string` | 新版本号，长度 `1..40` |
| `source` | Body | 是 | `string` | 模板正文，长度 `1..200000` |
| `rollback_source` | Body | 否 | `string` | 回滚模板正文，最长 `200000` |
| `variable_schema` | Body | 否 | `object[]` | 变量 Schema，空时自动推断 |
| `example_values` | Body | 否 | `object` | 示例参数值 |
| `render_options` | Body | 否 | `object` | 默认渲染选项 |
| `change_summary` | Body | 否 | `string` | 变更摘要，最长 `2000` |
| `status` | Body | 否 | `string` | 状态（`draft`/`review`/`published`/`archived`），默认 `"draft"` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新建版本记录 ID |
| `success` | `boolean` | 是否成功 |
| `template_name` | `string \| null` | 模板名称 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-templates/tpl-001/versions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"version":"2.0","source":"vlan {{ vlan_id }}\n name {{ vlan_name }}","change_summary":"支持命名","status":"published"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-templates/tpl-001/versions",
    json_body={'version': '2.0',
     'source': 'vlan {{ vlan_id }}\n name {{ vlan_name }}',
     'change_summary': '支持命名',
     'status': 'published'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "ver-002", "success": true, "template_name": "VLAN 基础配置" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |
| `409` | `模板版本已存在或数据无效: ...` | 版本号重复或数据库约束冲突 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 对比模板版本差异（`GET /api/config-templates/{template_id}/versions/diff`）

### 1. 接口描述
- **功能说明**：对同一模板的两个版本源码计算 Unified Diff 并统计增删行数。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：`from_version` 与 `to_version` 长度 `1..40`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-templates/{template_id}/versions/diff`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `from_version` | Query | 是 | `string` | 起始版本号，长度 `1..40` |
| `to_version` | Query | 是 | `string` | 目标版本号，长度 `1..40` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `from_version` | `string` | 起始版本号 |
| `to_version` | `string` | 目标版本号 |
| `diff` | `string[]` | Unified Diff 行数组 |
| `summary` | `object` | 增删统计（`added`: `integer`，`removed`: `integer`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-templates/tpl-001/versions/diff?from_version=1.0&to_version=2.0" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/config-templates/tpl-001/versions/diff",
    params={'from_version': '1.0', 'to_version': '2.0'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "from_version": "1.0", "to_version": "2.0", "diff": ["--- 1.0", "+++ 2.0", "@@ -1 +1,2 @@", " vlan {{ vlan_id }}", "+ name {{ vlan_name }}"], "summary": { "added": 1, "removed": 0 } }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取模板渲染历史（`GET /api/config-templates/{template_id}/render-history`）

### 1. 接口描述
- **功能说明**：获取指定模板最近的渲染执行记录（非管理员仅可见本人记录，按 `created_at DESC` 排序）。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：`limit` 范围 `1..100`，默认 `20`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-templates/{template_id}/render-history`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，每项含 `id`、`template_version`、`parameter_profile_id`、`render_status`、`validation_result_json`、`validation_result`（`object`）、`created_by`、`created_at`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-templates/tpl-001/render-history?limit=10" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-templates/tpl-001/render-history", params={'limit': '10'})
print(resp.data)
```
- **成功响应示例**：
```json
[{ "id": "rh-001", "template_version": "1.0", "parameter_profile_id": "", "render_status": "success", "validation_result": { "warnings": [], "errors": [], "risk_level": "none" }, "created_by": "admin", "created_at": "2026-12-29T05:00:00+00:00" }]
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 收藏或取消收藏模板（`PUT /api/config-templates/{template_id}/favorite`）

### 1. 接口描述
- **功能说明**：维护当前用户对指定模板的收藏状态，并同步更新模板 `favorite_count`。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：模板不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/config-templates/{template_id}/favorite`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |
| `favorite` | Query | 否 | `boolean` | `true` 收藏，`false` 取消收藏，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `favorite` | `boolean` | 操作后的收藏状态 |
| `favorite_count` | `integer` | 模板最新总收藏数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/config-templates/tpl-001/favorite?favorite=true" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/config-templates/tpl-001/favorite", params={'favorite': 'true'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "favorite": true, "favorite_count": 3 }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 复制配置模板（`POST /api/config-templates/{template_id}/copy`）

### 1. 接口描述
- **功能说明**：基于源模板（包括官方模板）创建一份 `custom` / `draft` 状态副本（名称追加 `" - 副本"`，版本重置 `"1.0"`），同时复制当前版本与兼容性记录。
- **鉴权与权限**：需具备 `configuration:create` 权限。
- **限额与约束**：源模板不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-templates/{template_id}/copy`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 源模板 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新建副本模板 ID |
| `success` | `boolean` | 是否成功 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-templates/tpl-001/copy" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/config-templates/tpl-001/copy")
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "tpl-copy-001", "success": true }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 源模板不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 导出配置模板（`GET /api/config-templates/{template_id}/export`）

### 1. 接口描述
- **功能说明**：导出指定模板完整详情与当前版本源码的 SHA-256 校验和为 JSON 附件文件。
- **鉴权与权限**：需具备 `configuration:export` 权限。
- **限额与约束**：模板不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-templates/{template_id}/export`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 模板 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：JSON 下载附件（`template-<template_id>.json`），包含 `format`（`"nexora-config-template"`）、`format_version`（`1`）、`exported_at`、`template`（`object`）、`checksum`（SHA-256）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -OJ "https://<nexora-host>/api/config-templates/tpl-001/export" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-templates/tpl-001/export")
print(resp.data)
```
- **成功响应示例**：
```json
{ "format": "nexora-config-template", "format_version": 1, "exported_at": "2026-12-29T05:00:00+00:00", "template": { "id": "tpl-001", "name": "VLAN 基础配置" }, "checksum": "e3b0c442..." }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 导入配置模板（`POST /api/config-templates/import`）

### 1. 接口描述
- **功能说明**：导入导出的配置模板 JSON 包，执行源码非空、SHA-256 校验和、签名及厂商/平台校验，写入新 `custom`/`draft` 模板及 `config_template_import_audit` 审计记录。
- **鉴权与权限**：需具备 `configuration:create` 权限；非管理员禁止导入 `is_official=true` 的模板。
- **限额与约束**：`expected_checksum` 最长 `128`；`signature` 最长 `512`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-templates/import`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template` | Body | 是 | `object` | 模板元数据对象（含 `name`、`content`、`vendor`、`platform_family` 等） |
| `version` | Body | 否 | `object` | 版本对象（可提供 `source`、`rollback_source`、`variable_schema`、`example_values`） |
| `expected_checksum` | Body | 否 | `string` | 期望 SHA-256 校验和，最长 `128` |
| `signature` | Body | 否 | `string` | 模板签名校验值，最长 `512` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新导入模板 ID |
| `success` | `boolean` | 是否成功 |
| `checksum` | `string` | 实际计算的 SHA-256 校验和 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-templates/import" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"template":{"name":"导入VLAN模板","vendor":"Cisco","platform_family":"cisco_ios","content":"vlan {{ vlan_id }}"}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-templates/import",
    json_body={'template': {'name': '导入VLAN模板',
                  'vendor': 'Cisco',
                  'platform_family': 'cisco_ios',
                  'content': 'vlan {{ vlan_id }}'}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "tpl-imp-001", "success": true, "checksum": "a1b2c3d4..." }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `403` | `非管理员不能导入为官方模板` | 非管理员试图导入官方标识模板 |
| `422` | `导入文件缺少模板源码` / `导入文件校验和不匹配` / `模板签名校验失败...` / 厂商平台校验错误 | 校验失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 多厂商模板渲染对比（`POST /api/config-templates/render-comparison`）

### 1. 接口描述
- **功能说明**：使用同一组业务参数并发/顺序渲染 2–5 个不同厂商的配置模板，便于横向比对输出差异。
- **鉴权与权限**：需具备 `configuration:read` 权限。
- **限额与约束**：`template_ids` 数量须为 `2..5`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-templates/render-comparison`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_ids` | Body | 是 | `string[]` | 待对比模板 ID 列表（2–5 项） |
| `parameters` | Body | 否 | `object` | 统一渲染参数键值对 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 各模板渲染结果（含 `template_id`、`name`、`vendor`、`platform`、`version` 及标准渲染输出字段） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-templates/render-comparison" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"template_ids":["tpl-cisco","tpl-h3c"],"parameters":{"vlan_id":100}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-templates/render-comparison",
    json_body={'template_ids': ['tpl-cisco', 'tpl-h3c'], 'parameters': {'vlan_id': 100}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    { "template_id": "tpl-cisco", "name": "Cisco VLAN", "vendor": "Cisco", "platform": "cisco_ios", "version": "1.0", "success": true, "rendered_output": "vlan 100\n" },
    { "template_id": "tpl-h3c", "name": "H3C VLAN", "vendor": "H3C", "platform": "h3c_comware", "version": "1.0", "success": true, "rendered_output": "vlan 100\n" }
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 列表中存在不存在的模板 ID |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 基于模板创建自动化任务草稿（`POST /api/automation/tasks/from-template`）

### 1. 接口描述
- **功能说明**：渲染并校验指定配置模板后，将脱敏后的渲染结果与风险摘要写入 `config_template_task_drafts` 表，返回草稿 ID 与前端跳转路径（不直接下发设备）。
- **鉴权与权限**：需具备 `job:create` 权限。
- **限额与约束**：模板渲染或参数校验失败时返回 `422`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/automation/tasks/from-template`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Body | 是 | `string` | 模板 ID，长度 `1..120` |
| `version` | Body | 否 | `string` | 模板版本号 |
| `parameters` | Body | 否 | `object` | 渲染参数键值对 |
| `parameter_profile_id` | Body | 否 | `string` | 参数方案 ID |
| `options` | Body | 否 | `object` | 渲染选项 |
| `device_ids` | Body | 否 | `string[]` | 预留设备 ID 列表（最多 `100`） |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 任务草稿 ID |
| `status` | `string` | 固定 `"draft"` |
| `success` | `boolean` | 是否成功 |
| `redirect_path` | `string` | 前端跳转路径（`/automation/tasks?template_draft=<id>`） |
| `message` | `string` | 提示信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/automation/tasks/from-template" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"template_id":"tpl-001","parameters":{"vlan_id":100}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/automation/tasks/from-template",
    json_body={'template_id': 'tpl-001', 'parameters': {'vlan_id': 100}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "id": "dft-001", "status": "draft", "success": true, "redirect_path": "/automation/tasks?template_draft=dft-001", "message": "任务草稿已创建；尚未选择设备、审批或执行。" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `配置模板不存在` | 指定的模板 ID 不存在 |
| `422` | `模板渲染或参数校验未通过，不能创建任务草稿` | 渲染失败或参数校验失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 TextFSM 模板列表（`GET /api/textfsm/templates`）

### 1. 接口描述
- **功能说明**：按平台、厂商、平台族、版本、来源与关键字分页查询内置与自定义 TextFSM 解析模板，并返回当前用户的 `textfsm` 操作权限摘要。
- **鉴权与权限**：需具备 `textfsm:view` 权限。
- **限额与约束**：`page >= 1`；`page_size` 范围 `1..200`，默认 `10`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/textfsm/templates`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `platform` | Query | 否 | `string` | 平台过滤 |
| `vendor` | Query | 否 | `string` | 厂商过滤 |
| `platform_family` | Query | 否 | `string` | 平台族过滤（如 `h3c_comware`） |
| `version` | Query | 否 | `string` | 模板版本过滤（如 `v3`/`v5`/`v7`/`v9`/`common`） |
| `exact_platform` | Query | 否 | `boolean` | 是否仅精确匹配平台值，默认 `false` |
| `search` | Query | 否 | `string` | 关键字（匹配文件名或命令） |
| `source` | Query | 否 | `string` | 来源过滤（`builtin`/`custom`） |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `10`，范围 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data.total` | `integer` | 匹配总数 |
| `data.items` | `object[]` | 模板摘要数组 |
| `data.permissions` | `object` | 当前用户权限（`can_create`、`can_edit`、`can_test`、`can_delete`） |
| `data.page` | `integer` | 当前页码 |
| `data.page_size` | `integer` | 每页条数 |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/textfsm/templates?platform=cisco_ios&page=1&page_size=10" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/textfsm/templates",
    params={'platform': 'cisco_ios', 'page': '1', 'page_size': '10'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "total": 1, "items": [{ "filename": "cisco_ios_show_version.textfsm", "platform": "cisco_ios", "source": "builtin" }], "permissions": { "can_create": true, "can_edit": true, "can_test": true, "can_delete": true }, "page": 1, "page_size": 10 },
  "message": ""
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取支持的 TextFSM 平台列表（`GET /api/textfsm/platforms`）

### 1. 接口描述
- **功能说明**：从当前模板目录汇总并排序返回所有已支持的 TextFSM 平台标识。
- **鉴权与权限**：需具备 `textfsm:view` 权限。
- **限额与约束**：无额外参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/textfsm/platforms`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `string[]` | 排序去重后的平台名称列表 |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/textfsm/platforms" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/textfsm/platforms")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "data": ["arista_eos", "cisco_ios", "h3c_comware", "huawei_vrp"], "message": "" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取 TextFSM 动作选项（`GET /api/textfsm/action-options`）

### 1. 接口描述
- **功能说明**：返回可用于绑定 TextFSM 模板的平台标准动作定义（自动排除 `get_running_config`、`get_startup_config`），并按传入 `platform` 填充对应命令与可用标记。
- **鉴权与权限**：需具备 `textfsm:view` 权限。
- **限额与约束**：自动映射 H3C Comware 版本别名与 `huawei_vrpv8 -> huawei_vrp`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/textfsm/action-options`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `platform` | Query | 否 | `string` | 目标解析平台（如 `h3c_comware_v7`） |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object[]` | 动作选项列表（含 `action_code`、`name_zh`、`name_en`、`purpose`、`risk`、`command`、`group_zh`、`group_en`、`available`） |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/textfsm/action-options?platform=h3c_comware_v7" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/textfsm/action-options", params={'platform': 'h3c_comware_v7'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "data": [{ "action_code": "get_version", "name_zh": "设备版本", "name_en": "Version", "risk": "low", "command": "display version", "group_zh": "系统状态监控", "group_en": "System status monitoring", "available": true }], "message": "" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取命令自动补全建议（`GET /api/textfsm/command-suggestions`）

### 1. 接口描述
- **功能说明**：根据平台与关键字模糊匹配已有 TextFSM 模板中的命令，返回按相关性排序的建议列表。
- **鉴权与权限**：需具备 `textfsm:view` 权限。
- **限额与约束**：`query` 长度 `< 2` 时返回空列表；`limit` 范围 `1..20`，默认 `8`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/textfsm/command-suggestions`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `platform` | Query | 否 | `string` | 资产平台名称 |
| `query` | Query | 否 | `string` | 命令模糊查询关键字 |
| `limit` | Query | 否 | `integer` | 返回上限，默认 `8`，范围 `1..20` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object[]` | 建议条目（含 `platform`、`command`、`filename`、`source`、`version`、`score`） |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/textfsm/command-suggestions?platform=cisco_ios&query=show%20ip&limit=5" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/textfsm/command-suggestions",
    params={'platform': 'cisco_ios', 'query': 'show ip', 'limit': '5'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "data": [{ "platform": "cisco_ios", "command": "show ip interface brief", "filename": "cisco_ios_show_ip_interface_brief.textfsm", "source": "builtin", "version": "common", "score": 95 }], "message": "" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取单个 TextFSM 模板内容（`GET /api/textfsm/templates/{filename}`）

### 1. 接口描述
- **功能说明**：读取指定 TextFSM 模板源码、来源、默认样本、绑定动作码及内容 SHA-256 哈希（可用于乐观锁更新）。
- **鉴权与权限**：需具备 `textfsm:view` 权限。
- **限额与约束**：模板不存在返回 `404`，非法文件名返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/textfsm/templates/{filename}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `filename` | Path | 是 | `string` | TextFSM 模板文件名 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data.filename` | `string` | 规范化文件名 |
| `data.content` | `string` | 模板源码内容 |
| `data.source` | `string` | 来源（`builtin`/`custom`） |
| `data.editable` | `boolean` | 是否为自定义可编辑模板 |
| `data.default_sample` | `string` | 默认示例输出 |
| `data.action_code` | `string \| null` | 绑定的标准动作码 |
| `data.content_hash` | `string` | 模板内容 SHA-256 十六进制哈希 |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/textfsm/templates/cisco_ios_show_version.textfsm" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/textfsm/templates/cisco_ios_show_version.textfsm")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "data": { "filename": "cisco_ios_show_version.textfsm", "content": "Value VERSION (\\S+)\n\nStart\n  ^Version ${VERSION} -> Record\n", "source": "builtin", "editable": false, "default_sample": "", "action_code": "get_version", "content_hash": "0123abcd..." }, "message": "" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `400` | 非法文件名说明 | 文件名不合法 |
| `404` | `模板不存在: <filename>` | 未找到目标模板 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建自定义 TextFSM 模板（`POST /api/textfsm/templates`）

### 1. 接口描述
- **功能说明**：校验 TextFSM 语法后创建新的自定义模板文件（`create_only=True`，同名冲突返回 `409`）。
- **鉴权与权限**：需具备 `textfsm:create` 权限。
- **限额与约束**：必须提供 `filename` 或 `platform + command`；`content` 不能为空。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/textfsm/templates`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `filename` | Body | 否 | `string` | 模板文件名（自动补 `.textfsm` 后缀） |
| `platform` | Body | 否 | `string` | 平台名称（未传 `filename` 时必填） |
| `platform_family` | Body | 否 | `string` | 平台族（辅助推导命名空间） |
| `version` | Body | 否 | `string` | 版本标签 |
| `command` | Body | 否 | `string` | 命令文本（未传 `filename` 时必填） |
| `action_code` | Body | 否 | `string \| null` | 绑定的标准动作码 |
| `content` | Body | 是 | `string` | TextFSM 模板源码 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 模板元数据（`filename`、`platform`、`platform_family`、`vendor`、`version`、`template_variant`、`command`、`action_code`、`source`、`size`） |
| `message` | `string` | `"模板已保存"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/textfsm/templates" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"platform":"cisco_ios","command":"show custom status","content":"Value STATE (\\S+)\n\nStart\n  ^State: ${STATE} -> Record\n"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/textfsm/templates",
    json_body={'platform': 'cisco_ios',
     'command': 'show custom status',
     'content': 'Value STATE (\\S+)\n\nStart\n  ^State: ${STATE} -> Record\n'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "data": { "filename": "cisco_ios_show_custom_status.textfsm", "platform": "cisco_ios", "vendor": "cisco", "source": "custom", "size": 58 }, "message": "模板已保存" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `400` | `模板内容不能为空` / `必须提供 filename 或 (platform + command)` / `模板语法错误: ...` | 参数或语法错误 |
| `409` | `同名自定义模板已存在，请刷新后再编辑` | 同名文件冲突 |
| `500` | 异常详情 | 文件保存异常 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新自定义 TextFSM 模板（`PUT /api/textfsm/templates/{filename}`）

### 1. 接口描述
- **功能说明**：保存自定义模板更新（或创建覆盖内置模板的同名自定义模板），支持 `expected_hash` / `expected_source` 乐观锁校验。
- **鉴权与权限**：需具备 `textfsm:edit_draft` 权限。
- **限额与约束**：`expected_hash` 传入时须为 64 位 SHA-256 十六进制字符串；未传 `action_code` 时保留原模板动作绑定。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/textfsm/templates/{filename}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `filename` | Path | 是 | `string` | 目标模板文件名 |
| `content` | Body | 是 | `string` | 新的 TextFSM 模板源码 |
| `action_code` | Body | 否 | `string` | 标准动作码（传入空串表示清除） |
| `expected_hash` | Body | 否 | `string` | 乐观锁期望内容 SHA-256 哈希 |
| `expected_source` | Body | 否 | `string` | 乐观锁期望来源（`custom`/`builtin`，须与 `expected_hash` 同传） |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 保存后的模板元数据（同创建接口） |
| `message` | `string` | `"模板已更新"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/textfsm/templates/cisco_ios_show_custom_status.textfsm" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"content":"Value STATE (\\S+)\n\nStart\n  ^Status: ${STATE} -> Record\n"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/textfsm/templates/cisco_ios_show_custom_status.textfsm",
    json_body={'content': 'Value STATE (\\S+)\n\nStart\n  ^Status: ${STATE} -> Record\n'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "data": { "filename": "cisco_ios_show_custom_status.textfsm", "platform": "cisco_ios", "source": "custom", "size": 59 }, "message": "模板已更新" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `400` | `模板内容不能为空` / `expected_hash 必须是 SHA-256 十六进制值` / 语法错误 | 参数或语法错误 |
| `409` | 并发冲突提示消息 | `expected_hash`/`expected_source` 不匹配或模板已被删除 |
| `500` | 异常详情 | 文件写入异常 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除自定义 TextFSM 模板（`DELETE /api/textfsm/templates/{filename}`）

### 1. 接口描述
- **功能说明**：删除指定的自定义 TextFSM 模板文件。
- **鉴权与权限**：需具备 `Administrator` 角色。
- **限额与约束**：内置模板禁止删除（返回 `403`）；自定义模板不存在返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/textfsm/templates/{filename}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `filename` | Path | 是 | `string` | 自定义模板文件名 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `message` | `string` | `"模板已删除"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/textfsm/templates/cisco_ios_show_custom_status.textfsm" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/textfsm/templates/cisco_ios_show_custom_status.textfsm")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "message": "模板已删除" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `403` | `内置模板不可删除，只能通过上传同名自定义模板进行覆盖` | 尝试删除内置模板 |
| `404` | `自定义模板不存在: <filename>` | 文件不存在 |
| `500` | 异常详情 | 删除失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 沙箱测试 TextFSM 模板（`POST /api/textfsm/test`）

### 1. 接口描述
- **功能说明**：在隔离沙箱中执行模板解析（超时 `30s`、模板上限 `256000` 字节、输出上限 `2000000` 字节、最大 `1000` 条记录 / `128` 字段），可选按 `action_code` 执行字段契约校验。
- **鉴权与权限**：需具备 `textfsm:test` 权限。
- **限额与约束**：沙箱报错时返回 HTTP `200` 且 `success: false`，附带 `error_code`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/textfsm/test`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `content` | Body | 是 | `string` | TextFSM 模板源码 |
| `sample_output` | Body | 是 | `string` | 样本 CLI 输出文本 |
| `action_code` | Body | 否 | `string` | 可选标准动作码（用于字段契约校验） |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 沙箱执行是否成功 |
| `data` | `object \| null` | 成功时含 `records`、`count`、`fields` 及可选 `contract_validation` |
| `error_code` | `string` | 仅沙箱失败时出现 |
| `message` | `string` | 执行说明 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/textfsm/test" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"content":"Value STATE (\\S+)\n\nStart\n  ^State: ${STATE} -> Record\n","sample_output":"State: UP"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/textfsm/test",
    json_body={'content': 'Value STATE (\\S+)\n\nStart\n  ^State: ${STATE} -> Record\n',
     'sample_output': 'State: UP'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "data": { "records": [{ "STATE": "UP" }], "count": 1, "fields": ["STATE"] }, "message": "解析成功" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `400` | `模板内容不能为空` / `样本输出不能为空` | 必填内容缺失 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 规则自动生成 TextFSM 模板（`POST /api/textfsm/auto-generate`）

### 1. 接口描述
- **功能说明**：基于启发式表格/键值规则引擎从 CLI 样本输出自动生成 TextFSM 模板骨架并自检解析统计，可选按 `action_code` 校验字段契约。
- **鉴权与权限**：需具备 `textfsm:test` 权限。
- **限额与约束**：`sample_output` 不能为空。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/textfsm/auto-generate`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `sample_output` | Body | 是 | `string` | CLI 样本输出文本 |
| `action_code` | Body | 否 | `string` | 可选标准动作码 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 含 `content`、`template`、`columns`、`records`、`candidate_rows`、`matched_rows`、`match_rate`、`warnings` 及可选 `contract_validation` |
| `message` | `string` | `"模板生成成功"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/textfsm/auto-generate" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"sample_output":"Interface  Status\n-----------------\nGi0/1      up"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/textfsm/auto-generate",
    json_body={'sample_output': 'Interface  Status\n-----------------\nGi0/1      up'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "data": { "content": "Value INTERFACE (\\S+)\nValue STATUS (.+?)\n...", "columns": ["INTERFACE", "STATUS"], "matched_rows": 1, "candidate_rows": 1, "match_rate": 1.0 }, "message": "模板生成成功" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `400` | `样本输出内容不能为空` | 样本为空 |
| `500` | 异常详情 | 自动生成异常 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## AI 辅助生成 TextFSM 模板（`POST /api/textfsm/ai-generate`）

### 1. 接口描述
- **功能说明**：先运行规则引擎生成基线模板并经过沙箱验证；当 `use_ai=true` 时通过受控 `LLMGateway`（场景 `textfsm_template_generate`）生成候选模板并在沙箱与契约校验更优时采纳，否则自动回退至规则引擎结果并记录 `ai_fallback_reason`。
- **鉴权与权限**：需具备 `textfsm:test` 权限。
- **限额与约束**：送入 LLM 的样本截断至前 `8000` 字符；沙箱超时 `15s`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/textfsm/ai-generate`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `sample_output` | Body | 是 | `string` | CLI 样本输出文本 |
| `platform` | Body | 否 | `string` | 平台名称 |
| `command` | Body | 否 | `string` | 采集命令 |
| `action_code` | Body | 否 | `string` | 标准动作码（用于契约引导与校验） |
| `use_ai` | Body | 否 | `boolean` | 是否尝试调用 AI 生成，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data.content` | `string` | 最终选用的模板源码 |
| `data.generator_mode` | `string` | 生成模式（`ai`/`heuristic`） |
| `data.ai_fallback_reason` | `string \| null` | 回退至规则引擎原因 |
| `data.records` | `object[]` | 沙箱解析记录 |
| `data.count` | `integer` | 匹配条数 |
| `data.fields` | `string[]` | 字段名列表 |
| `data.candidate_rows` | `integer` | 候选行数 |
| `data.matched_rows` | `integer` | 匹配行数 |
| `data.match_rate` | `number` | 匹配率（0.0–1.0） |
| `data.sandbox_valid` | `boolean` | 沙箱校验是否通过 |
| `data.sandbox_error` | `string \| null` | 沙箱错误信息 |
| `data.contract_validation` | `object \| null` | 动作字段契约校验结果 |
| `data.warnings` | `string[]` | 告警列表 |
| `message` | `string` | 生成方式说明 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/textfsm/ai-generate" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"platform":"cisco_ios","command":"show ip interface brief","sample_output":"Interface  Status\n-----------------\nGi0/1      up","use_ai":false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/textfsm/ai-generate",
    json_body={'platform': 'cisco_ios',
     'command': 'show ip interface brief',
     'sample_output': 'Interface  Status\n-----------------\nGi0/1      up',
     'use_ai': False},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "data": { "content": "Value INTERFACE (\\S+)\n...", "generator_mode": "heuristic", "ai_fallback_reason": null, "count": 1, "match_rate": 1.0, "sandbox_valid": true, "sandbox_error": null, "warnings": [] }, "message": "已使用规则引擎生成并通过沙箱验证" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `400` | `样本输出内容不能为空` | 样本为空 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询解析缺口聚合列表（`GET /api/textfsm/parse-gaps`）

### 1. 接口描述
- **功能说明**：从最近 `days` 天的 `platform_action_runs`（最多扫描 `2000` 条解析阶段失败记录，自动排除原始输出敏感动作）聚合统计缺失或失配的模板缺口并按频次与受影响设备数降序排名。
- **鉴权与权限**：需具备 `textfsm:view` 权限；启用租户隔离时非全局管理员仅见本租户数据。
- **限额与约束**：`days` 范围 `1..365`，默认 `30`；`limit` 范围 `1..100`，默认 `20`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/textfsm/parse-gaps`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `days` | Query | 否 | `integer` | 统计天数窗口，默认 `30`，范围 `1..365` |
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data.items` | `object[]` | 缺口桶列表（含 `platform_code`、`parser_platform`、`vendor`、`action_code`、`action_name_zh`、`action_name_en`、`required_fields`、`optional_fields`、`command`、`gap_count`、`affected_device_count`、`sample_devices`、`error_codes`、`last_seen_at`、`latest_sample_run_id`、`has_sample_output`、`has_template`） |
| `data.total` | `integer` | 聚合桶总数 |
| `data.days` | `integer` | 统计天数 |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/textfsm/parse-gaps?days=30&limit=10" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/textfsm/parse-gaps", params={'days': '30', 'limit': '10'})
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "data": { "items": [{ "platform_code": "h3c_comware_v7", "action_code": "get_arp_table", "gap_count": 5, "affected_device_count": 2, "error_codes": ["TEMPLATE_NOT_MATCHED"], "has_sample_output": true, "has_template": false }], "total": 1, "days": 30 }, "message": "" }
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取解析缺口脱敏回显样本（`GET /api/textfsm/parse-gaps/sample/{run_id}`）

### 1. 接口描述
- **功能说明**：按执行记录 ID 解密并脱敏返回对应的原始 CLI 回显样本，用于模板编写与回归调试。
- **鉴权与权限**：需具备 `textfsm:test` 权限；严格执行租户隔离校验与敏感动作拦截。
- **限额与约束**：禁止导出 `RAW_OUTPUT_ACTION_CODES`（敏感配置动作）回显；样本过期返回 `410`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/textfsm/parse-gaps/sample/{run_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | `platform_action_runs` 记录 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data.run_id` | `string` | 执行记录 ID |
| `data.platform_code` | `string` | 平台编码 |
| `data.parser_platform` | `string` | 解析器平台 |
| `data.action_code` | `string` | 动作码 |
| `data.command` | `string` | 执行命令 |
| `data.device_hostname` | `string` | 设备主机名 |
| `data.created_at` | `string` | 记录创建时间 |
| `data.sample_output` | `string` | 脱敏后的原始回显文本 |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/textfsm/parse-gaps/sample/par-001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/textfsm/parse-gaps/sample/par-001")
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "data": { "run_id": "par-001", "platform_code": "h3c_comware_v7", "parser_platform": "h3c_comware", "action_code": "get_arp_table", "command": "display arp", "device_hostname": "sh-sw-01", "created_at": "2026-12-29T05:00:00+00:00", "sample_output": "IP Address MAC Address..." }, "message": "" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `403` | `无权访问该租户的执行样本` / `敏感配置动作不允许导出原始回显样本` | 越权或敏感动作 |
| `404` | `执行样本记录不存在` / `该执行记录未保存原始回显样本` | 记录或样本缺失 |
| `410` | `该执行样本已过期并被清理` | 样本已过期 |
| `503` | 输出加载异常说明 | 加密输出解密或存储不可用 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 智能解析 CLI 回显（`POST /api/textfsm/smart-parse`）

### 1. 接口描述
- **功能说明**：根据设备输出、命令与平台自动选择原生解析器（Junos XML / NX-OS & EOS JSON）或候选 TextFSM 模板在沙箱中解析，返回结构化记录与置信度。
- **鉴权与权限**：需具备 `textfsm:test` 权限。
- **限额与约束**：`output` 与 `command` 不能为空。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/textfsm/smart-parse`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `output` | Body | 是 | `string` | 设备 CLI 原始输出 |
| `command` | Body | 是 | `string` | 执行的查询命令 |
| `platform` | Body | 否 | `string \| null` | 平台标识 |
| `version` | Body | 否 | `string \| null` | 软件版本 |
| `model` | Body | 否 | `string \| null` | 设备型号 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否解析成功 |
| `platform` | `string \| null` | 平台标识 |
| `command` | `string` | 规范化命令 |
| `template` | `string \| null` | 命中的模板名或原生解析器名 |
| `template_source` | `string \| null` | 模板来源（如 `junos_xml`/`cisco_json`/`builtin`/`custom`） |
| `confidence` | `number` | 置信度（0.0–1.0） |
| `candidate_rows` | `integer` | 候选行数 |
| `matched_rows` | `integer` | 匹配行数 |
| `data` | `object[]` | 解析出的结构化记录数组 |
| `message` | `string` | 解析说明 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/textfsm/smart-parse" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"platform":"cisco_ios","command":"show ip interface brief","output":"Interface IP-Address OK? Method Status Protocol\nGi0/1 198.51.100.1 YES manual up up"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/textfsm/smart-parse",
    json_body={'platform': 'cisco_ios',
     'command': 'show ip interface brief',
     'output': 'Interface IP-Address OK? Method Status Protocol\n'
               'Gi0/1 198.51.100.1 YES manual up up'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{ "success": true, "platform": "cisco_ios", "command": "show ip interface brief", "template": "cisco_ios_show_ip_interface_brief.textfsm", "template_source": "builtin", "confidence": 1.0, "candidate_rows": 1, "matched_rows": 1, "data": [{ "intf": "Gi0/1", "ipaddr": "198.51.100.1" }], "message": "解析成功" }
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `400` | `设备输出内容不能为空` / `查询命令不能为空` | 必填字段为空 |
| `500` | 异常详情 | 解析流程异常 |

公共错误码参见 [error-codes.md](../../error-codes.md)。
