# 初始化向导与系统管理接口

覆盖 `setup_router`（`backend/api/setup.py`，前缀 `/api`，5 个路由）与 `system_router`（`backend/api/system.py`，前缀 `/api/system`，9 个路由），共 **14** 个接口。

---

## 获取初始化状态（`GET /api/setup/status`）

### 1. 接口描述
- **功能说明**：查询平台初始配置向导是否已完成及已保存的平台基础设置（读取 `references` 缓存）。
- **鉴权与权限**：显式要求 `Viewer` 角色（**不在**免认证 `PUBLIC_ROUTES` 中）。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/setup/status`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `setup_completed` | 是 | `boolean` | `system_settings.setup_completed == "true"` 时为 `true` |
| `platform_settings` | 是 | `object` | 已保存的平台基础设置 JSON（如 `system_name`、`timezone`、`preferred_language`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/setup/status" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/setup/status")
print(resp)
```
- **成功响应示例**：
```json
{
  "setup_completed": true,
  "platform_settings": {
    "system_name": "Nexora",
    "timezone": "Asia/Shanghai",
    "preferred_language": "zh"
  }
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 标记初始化向导已完成（`POST /api/setup/complete`）

### 1. 接口描述
- **功能说明**：将 `system_settings.setup_completed` 置为 `"true"` 并失效 `references` 缓存。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/setup/complete`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `success` | 是 | `boolean` | 固定为 `true` |
| `message` | 是 | `string` | `Setup completed` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/setup/complete" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/setup/complete")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "Setup completed"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 初始化向导修改当前用户密码（`POST /api/setup/change-password`）

### 1. 接口描述
- **功能说明**：校验当前登录用户原密码后更新为新密码（bcrypt 加密存储），并吊销除当前会话外的其余会话与会话缓存。
- **鉴权与权限**：显式要求 `Viewer` 角色（仅修改当前会话用户）。
- **限额与约束**：`new_password` 至少 10 位，且必须同时包含大写字母、小写字母、数字和特殊字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/setup/change-password`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `current_password` | Body | 是 | `string` | 当前密码 |
| `new_password` | Body | 是 | `string` | 新密码，最少 10 位且满足四类字符强度要求 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `success` | 是 | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/setup/change-password" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"current_password":"<old_password>","new_password":"<new_strong_password>"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/setup/change-password", json_body={'current_password': '<old_password>', 'new_password': '<new_strong_password>'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "Current password is incorrect"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | `Current password is incorrect` | 原密码验证失败 |
| `400` | `Password too weak. Missing: ...` | 新密码不满足复杂度要求 |
| `404` | `User not found` | 当前会话对应用户不存在 |

---

## 保存平台基础设置（`POST /api/setup/platform`）

### 1. 接口描述
- **功能说明**：持久化平台名称、时区与默认语言到 `system_settings.platform_settings`；若传入 `preferred_language`，同步更新当前管理员的个人语言偏好。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/setup/platform`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `system_name` | Body | 否 | `string` | 系统显示名称，默认 `""` |
| `timezone` | Body | 否 | `string` | 时区字符串，默认 `""` |
| `preferred_language` | Body | 否 | `string` | 偏好语言，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `success` | 是 | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/setup/platform" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"system_name":"Nexora","timezone":"Asia/Shanghai","preferred_language":"zh"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/setup/platform", json_body={'system_name': 'Nexora', 'timezone': 'Asia/Shanghai', 'preferred_language': 'zh'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 测试初始化通知 Webhook（`POST /api/setup/notification-test`）

### 1. 接口描述
- **功能说明**：向指定的飞书、钉钉或企业微信 Webhook 发送一条初始化向导测试通知。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：`platform` 仅支持 `feishu`、`dingtalk`、`wechat`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/setup/notification-test`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `platform` | Body | 是 | `string` | 通知平台：`feishu`、`dingtalk` 或 `wechat` |
| `webhook_url` | Body | 是 | `string` | 目标 Webhook URL |
| `secret` | Body | 否 | `string` | 加签密钥（仅 `dingtalk` 使用），默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `success` | 是 | `boolean` | 固定为 `true` |
| `platform` | 是 | `string` | 测试的平台名称 |
| `message` | 是 | `string` | `Test message sent` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/setup/notification-test" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"platform":"feishu","webhook_url":"https://open.example.invalid/hook/test","secret":""}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/setup/notification-test", json_body={'platform': 'feishu', 'webhook_url': 'https://open.example.invalid/hook/test', 'secret': ''})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "platform": "feishu",
  "message": "Test message sent"
}
```
- **失败响应示例（502）**：
```json
{
  "detail": "Send failed: connection timeout"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | `Unsupported platform: ...` | 传入了不支持的 `platform` |
| `502` | `Send failed: ...` | 向目标 Webhook 发送失败 |

---

## 获取系统基础信息（`GET /api/system/info`）

### 1. 接口描述
- **功能说明**：返回系统版本、构建日期、项目名称、显示名称及许可证摘要。未认证时仅返回匿名摘要（`to_anonymous_dict()`）；携带有效令牌时额外返回纳管设备数、环境标识与更完整的许可信息（`Administrator` 可见管理字段）。
- **鉴权与权限**：免认证公开端点（`PUBLIC_ROUTES`）；可选携带 `Authorization: Bearer <session_token>` 获取完整视图。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/system/info`
- **请求头**：可选 `Authorization: Bearer <session_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `version` | 是 | `string` | 平台版本号 |
| `edition` | 是 | `string` | 许可证版本标识 |
| `build_date` | 是 | `string` | 构建日期 |
| `project_name` | 是 | `string` | 项目名称 |
| `system_name` | 是 | `string` | 自定义系统显示名称 |
| `requires_activation` | 否 | `boolean` | 仅未认证响应返回，是否需要激活 |
| `managed_devices` | 否 | `integer \| null` | 仅已认证响应返回，已纳管设备数（采集失败时为 `null`） |
| `usage_error` | 否 | `boolean` | 仅已认证响应返回，用量采集是否失败 |
| `sla` | 否 | `string` | 仅已认证响应返回，固定 `"99.99%"` |
| `inspection_coverage` | 否 | `string` | 仅已认证响应返回，固定 `"100%"` |
| `environment` | 否 | `string` | 仅已认证响应返回，运行环境 |
| `license` | 是 | `object` | 许可证摘要（匿名视图 / 公开视图 / 管理员视图） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/system/info"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.get("/api/system/info")
print(resp)
```
- **成功响应示例（未认证）**：
```json
{
  "version": "2.0.0",
  "edition": "enterprise",
  "build_date": "2026-12-01",
  "project_name": "Nexora",
  "system_name": "Nexora",
  "requires_activation": false,
  "license": { "valid": true, "requires_activation": false }
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 获取许可证详情与用量（`GET /api/system/license`）

### 1. 接口描述
- **功能说明**：强制刷新并读取当前许可证状态及资源用量（`Administrator` 返回管理字段）。
- **鉴权与权限**：显式要求 `Viewer` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/system/license`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `success` | 是 | `boolean` | 固定为 `true` |
| `data` | 是 | `object` | `lic_status.to_public_dict(...)` 许可证详情与用量 |
| `message` | 是 | `string` | 空字符串 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/system/license" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/system/license")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "valid": true, "edition": "enterprise", "modules": [] },
  "message": ""
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 预览许可证文件（`POST /api/system/license/preview`）

### 1. 接口描述
- **功能说明**：解析并预览待激活许可证文件内容，不修改当前生效许可证。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：`license_content` 长度 `16..65536` 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/system/license/preview`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `license_content` | Body | 是 | `string` | 许可证全文，长度 `16..65536` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `success` | 是 | `boolean` | 固定为 `true` |
| `data` | 是 | `object` | 许可证解析预览结果，含 `mfa_required: false` |
| `message` | 是 | `string` | 空字符串 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/system/license/preview" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"license_content":"<license_document_placeholder>"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/system/license/preview", json_body={'license_content': '<license_document_placeholder>'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "valid": true, "edition": "enterprise", "mfa_required": false },
  "message": ""
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 切换许可证模块启停状态（`POST /api/system/license/modules`）

### 1. 接口描述
- **功能说明**：启用或暂停指定许可证功能模块，需通过管理员当前密码二次校验（`_verify_admin_reauth`）。
- **鉴权与权限**：显式要求 `Administrator` 角色 + 管理员密码二次认证（`require_on_db_user=True`）。
- **限额与约束**：`module` 长度 `1..64`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/system/license/modules`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `module` | Body | 是 | `string` | 模块名称，长度 `1..64` |
| `enabled` | Body | 是 | `boolean` | `true` 为启用，`false` 为暂停 |
| `current_password` | Body | 否 | `string` | 管理员当前密码（最长 256，存在密码记录时必传校验） |
| `mfa_code` | Body | 否 | `string` | 预留 MFA 验证码（最长 16） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `success` | 是 | `boolean` | 固定为 `true` |
| `data` | 是 | `object` | 更新后的许可证详情（含管理员字段与用量） |
| `message` | 是 | `string` | 如 `"Module 'pam' enabled"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/system/license/modules" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"module":"pam","enabled":true,"current_password":"<admin_password>"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/system/license/modules", json_body={'module': 'pam', 'enabled': True, 'current_password': '<admin_password>'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "valid": true, "modules": ["pam"] },
  "message": "Module 'pam' enabled"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "REAUTH_REQUIRED",
    "message": "Administrator password re-authentication required"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `REAUTH_REQUIRED` | 管理员密码二次认证缺失或不正确 |
| `503` | `REAUTH_UNAVAILABLE` | 认证存储不可用，无法执行管理员二次校验 |

---

## 激活许可证（`POST /api/system/license/activate`）

### 1. 接口描述
- **功能说明**：校验并激活许可证文档，可选同时指定初始启用的模块列表；需通过管理员密码二次认证。
- **鉴权与权限**：显式要求 `Administrator` 角色 + 管理员密码二次认证（`require_on_db_user=False`）。
- **限额与约束**：`license_content` 长度 `16..65536`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/system/license/activate`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `license_content` | Body | 是 | `string` | 许可证全文，长度 `16..65536` |
| `enable_modules` | Body | 否 | `string[] \| null` | 激活时一并启用的模块名列表 |
| `current_password` | Body | 否 | `string` | 管理员当前密码（最长 256） |
| `mfa_code` | Body | 否 | `string` | 预留 MFA 验证码（最长 16） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `success` | 是 | `boolean` | 固定为 `true` |
| `data` | 是 | `object` | 激活后的许可证详情（含管理员字段与用量） |
| `message` | 是 | `string` | `License activated` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/system/license/activate" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"license_content":"<license_document_placeholder>","enable_modules":["pam"],"current_password":"<admin_password>"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/system/license/activate", json_body={'license_content': '<license_document_placeholder>', 'enable_modules': ['pam'], 'current_password': '<admin_password>'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "valid": true, "edition": "enterprise" },
  "message": "License activated"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `REAUTH_REQUIRED` | 管理员密码二次认证缺失或不正确 |
| `503` | `REAUTH_UNAVAILABLE` | 认证存储不可用，无法执行管理员二次校验 |

---

## 检查平台更新（`GET /api/system/check-update`）

### 1. 接口描述
- **功能说明**：返回当前版本与最新可用版本对比信息及更新日志（当前实现为本地版本检查）。
- **鉴权与权限**：需有效登录会话，最低角色 `Viewer`（由全局 `enforce_api_access` 默认映射）。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/system/check-update`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `current_version` | 是 | `string` | 当前运行版本号 |
| `latest_version` | 是 | `string` | 最新版本号 |
| `update_available` | 是 | `boolean` | 是否有可用更新 |
| `changelog` | 是 | `string[]` | 更新日志条目 |
| `severity` | 是 | `string` | 严重级别，固定 `"important"` |
| `release_date` | 是 | `string` | 发布日期 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/system/check-update" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/system/check-update")
print(resp)
```
- **成功响应示例**：
```json
{
  "current_version": "2.0.0",
  "latest_version": "2.0.0",
  "update_available": false,
  "changelog": [],
  "severity": "important",
  "release_date": "2026-05-10"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 下载工作站终端代理（`GET /api/system/download-terminal-agent`）

### 1. 接口描述
- **功能说明**：按操作员工作站操作系统返回 Linux 安装脚本（`install-terminal-agent.sh`）或 Windows 可执行文件（`NexoraTerminalAgent.exe`，优先本地制品，否则从 `TERMINAL_AGENT_WINDOWS_URL` 或默认发行地址流式代理下载）。
- **鉴权与权限**：免认证公开端点（`PUBLIC_ROUTES`）。
- **限额与约束**：`platform` 支持 `windows`、`win`、`ubuntu`、`linux`、`unix`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/system/download-terminal-agent`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `platform` | Query | 否 | `string` | 目标平台，默认 `"windows"` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：下载时包含 `Content-Disposition: attachment; filename="..."`；远端代理流附带 `Cache-Control: no-store`。
- **响应体**：文件流（`text/x-shellscript` 或 `application/vnd.microsoft.portable-executable`）；不支持的平台或资源不可用时返回 JSON `{"success": false, "error": "..."}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -OJ "https://<nexora-host>/api/system/download-terminal-agent?platform=linux"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.get("/api/system/download-terminal-agent", params={'platform': 'linux'})
print(resp)
```
- **成功响应示例**：返回附件 `install-terminal-agent.sh` 文件内容。

### 6. 业务错误码
无特有 HTTP 业务错误码（文件缺失或平台不支持时在 `200` 响应中返回 `{"success": false, "error": "..."}`）。

---

## 兑换一次性终端令牌（`GET /api/system/exchange-token`）

### 1. 接口描述
- **功能说明**：供旧版工作站终端代理凭一次性 `session_token` 兑换目标设备 IP、SSH 端口、用户名与解密口令并立即消费令牌。`local-relay-*` 前缀的新版中继票据会被拒绝（应改用 `WS /api/pam/ws/local-terminal`）。
- **鉴权与权限**：免认证公开端点（`PUBLIC_ROUTES`），内部校验令牌未消费且未过期。
- **限额与约束**：每张令牌仅允许成功兑换一次。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/system/exchange-token`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `token` | Query | 是 | `string` | 一次性 `pam_sessions.session_token` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `success` | 是 | `boolean` | 兑换是否成功 |
| `ip` | 否 | `string` | 成功时返回目标 IP |
| `port` | 否 | `integer` | 成功时返回 SSH 端口 |
| `user` | 否 | `string` | 成功时返回登录用户名 |
| `password` | 否 | `string` | 成功时返回解密后的目标设备口令（供本地终端代理直连） |
| `error` | 否 | `string` | 失败时的错误原因 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/system/exchange-token?token=<one_time_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.get("/api/system/exchange-token", params={'token': '<one_time_token>'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "ip": "198.51.100.20",
  "port": 22,
  "user": "netops",
  "password": "<redacted>"
}
```
- **失败响应示例**：
```json
{
  "success": false,
  "error": "Token already consumed"
}
```

### 6. 业务错误码
本接口校验失败时返回 HTTP `200` 与 `{"success": false, "error": "..."}`（常见原因：`Terminal Agent upgrade required for SSH relay`、`Invalid session token`、`Token already consumed`、`Token expired`）。

---

## 发起本地终端 SSH 中继会话（`POST /api/system/launch-terminal`）

### 1. 接口描述
- **功能说明**：校验会话权限、资源作用域、许可证模块与（`admin` 级别的）MFA 后，在 `pam_sessions` 创建本地 SSH 中继记录并签发 TTL 为 `20` 分钟的一次性 `local-relay-*` 票据，供工作站代理连接 `WS /api/pam/ws/local-terminal`。服务端绝不在宿主机执行客户端传入的 `path`。
- **鉴权与权限**：需要有效会话且角色为 `Operator` 或 `Administrator`；校验目标资源的 `command:execute`（及关联资产 `asset:view`）权限；`access_level="admin"` 时必须通过 `pam` 模块许可与 MFA（`mfa_code` + `fixed_pin`）；受强制 PAM 托管目标同样需要 `pam` 模块。
- **限额与约束**：`access_level` 仅支持 `normal` / `admin`；`app_type` 仅支持 `standard` / `xshell` / `putty` / `securecrt` / `mobaxterm`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/system/launch-terminal`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `app_type` | Body | 是 | `string` | 终端客户端类型：`standard`、`xshell`、`putty`、`securecrt` 或 `mobaxterm` |
| `host` | Body | 是 | `string` | 目标设备或资产管理 IP |
| `access_level` | Body | 否 | `string` | 访问级别：`normal`（默认）或 `admin` |
| `user` | Body | 否 | `string` | 兼容旧客户端字段（服务端以资产对应角色凭据为准） |
| `path` | Body | 否 | `string` | 兼容字段，非空时响应标记 `path_unavailable: true` |
| `mfa_code` | Body | 否 | `string` | `access_level="admin"` 必传的 TOTP 动态码 |
| `fixed_pin` | Body | 否 | `string` | `access_level="admin"` 必传的 6 位固定 PIN |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `success` | 是 | `boolean` | 是否成功签发中继票据 |
| `session_id` | 否 | `string` | PAM 会话 ID |
| `client_side` | 否 | `boolean` | 固定为 `true` |
| `terminal_mode` | 否 | `string` | 固定为 `"relay"` |
| `session_token` | 否 | `string` | 一次性 `local-relay-*` 中继票据 |
| `port` | 否 | `integer` | 目标 SSH 端口 |
| `path_unavailable` | 否 | `boolean` | 是否忽略了客户端传入的 `path` |
| `requires_mfa` | 否 | `boolean` | 缺少 MFA 凭证时返回 `true` |
| `error` | 否 | `string` | 业务失败说明 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/system/launch-terminal" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"app_type":"xshell","host":"198.51.100.20","access_level":"normal"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/system/launch-terminal", json_body={'app_type': 'xshell', 'host': '198.51.100.20', 'access_level': 'normal'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "session_id": "session-a1b2c3d4e5f6",
  "client_side": true,
  "terminal_mode": "relay",
  "session_token": "local-relay-<redacted>",
  "port": 22,
  "path_unavailable": false
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Terminal execution permission required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 说明 | 说明 |
|---|---|---|
| `400` | `Invalid terminal access level` | `access_level` 非 `normal`/`admin` |
| `400` | `Unsupported terminal client` | `app_type` 不在支持列表中 |
| `403` | `Terminal execution permission required` | 当前会话角色为只读 `Viewer` |
| `403` | `RESOURCE_SCOPE_DENIED` | 缺少目标资源的 `command:execute` 或 `asset:view` 权限 |
| `503` | `PAM_AUDIT_UNAVAILABLE` | 强制 PAM 场景审计服务不可用，操作已回滚 |
| `503` | `Unable to create SSH relay session` | 会话记录写入数据库失败 |
