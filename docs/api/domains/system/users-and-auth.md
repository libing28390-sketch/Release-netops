# 用户认证、MFA、用户管理与资源作用域接口

覆盖 `users_router`（`backend/api/users.py`，前缀 `/api`，24 个路由）与 `access_scopes_router`（`backend/api/access_scopes.py`，前缀 `/api`，2 个路由），共 **26** 个接口。

---

## 生成图形验证码（`GET /api/captcha/generate`）

### 1. 接口描述
- **功能说明**：生成 4 位字符的 SVG Base64 图形验证码及一次性 `captcha_id`，用于登录连续失败 3 次后的人机校验。
- **鉴权与权限**：免认证公开端点（`PUBLIC_ROUTES`）。
- **限额与约束**：按客户端 IP 限流 `60/minute`；有效期 `300` 秒，单次核销即失效。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/captcha/generate`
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
| `captcha_id` | 是 | `string` | 验证码票据 ID |
| `image` | 是 | `string` | `data:image/svg+xml;base64,...` 图片数据 |
| `expires_in` | 是 | `integer` | 过期秒数，固定 `300` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/captcha/generate"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.get("/api/captcha/generate")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "captcha_id": "cap_01j8example",
  "image": "data:image/svg+xml;base64,PHN2Zy8+",
  "expires_in": 300
}
```

### 6. 业务错误码
无特有业务错误码；限流返回 `429`，公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 用户名密码登录（`POST /api/login`）

### 1. 接口描述
- **功能说明**：校验用户名与密码；若账号启用了 MFA，返回临时 `temp_token`（有效期 300 秒）要求继续调用 `POST /api/mfa/verify`；否则直接签发会话令牌并设置 `nexora_grafana_session` Cookie。
- **鉴权与权限**：免认证公开端点（`PUBLIC_ROUTES`）。
- **限额与约束**：按 IP 限流 `20/minute`；连续失败 **3 次**强制验证码（响应头 `X-Captcha-Required: true`）；连续失败 **10 次**锁定账号（基础 `900` 秒，最高 4 倍）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/login`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `username` | Body | 是 | `string` | 登录用户名（按前 64 字符记录失败计数） |
| `password` | Body | 是 | `string` | 登录密码 |
| `captcha_id` | Body | 否 | `string` | 连续失败 `>= 3` 次后必传 |
| `captcha_code` | Body | 否 | `string` | 连续失败 `>= 3` 次后必传的 4 位验证码 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：免 MFA 成功时通过 `Set-Cookie` 下发 HttpOnly `nexora_grafana_session`（`Path=/grafana`）。
- **响应体**：
  - 需 MFA 时：`{"success": true, "mfa_required": true, "temp_token": string}`
  - 登录成功时：`{"success": true, "token": string, "user": object}`（用户资料中的通知渠道已脱敏）

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/login" \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"<password>"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.post("/api/login", json_body={'username': 'admin', 'password': '<password>'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "token": "<session_token>",
  "user": {
    "id": "u-01",
    "username": "admin",
    "role": "Administrator",
    "role_profile": "System Administrator",
    "mfa_enabled": 0
  }
}
```
- **失败响应示例（401）**：
```json
{
  "detail": "用户名或密码错误，请重新输入"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | 图形验证码缺失/错误 | 连续失败 `>= 3` 次（附带 `X-Captcha-Required: true`） |
| `401` | 用户名或密码错误 | 凭据不匹配（达到 3 次附带 `X-Captcha-Required: true`） |
| `403` | `Account is disabled` | 账号已停用 |
| `429` | 账号已被锁定 | 连续失败达到 10 次 |
| `500` | `Internal server error` | 登录处理异常 |

---

## 校验当前会话（`GET /api/session`）

### 1. 接口描述
- **功能说明**：校验 Bearer 会话令牌并返回当前登录用户的脱敏资料；携带 `X-Nexora-Activity: 1` 时按 30 秒节流刷新会话活跃时间 `last_active_at`。
- **鉴权与权限**：需有效会话（业务受限账号可访问）。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/session`
- **请求头**：可选 `X-Nexora-Activity: 1`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "user": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/session" \
  -H "Authorization: Bearer <session_token>" \
  -H "X-Nexora-Activity: 1"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/session")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "user": {
    "id": "u-01",
    "username": "admin",
    "role": "Administrator",
    "role_profile": "System Administrator"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `401` | `Not authenticated` / `Session user not found` | 会话缺失、过期或用户不存在 |

---

## 退出登录（`POST /api/logout`）

### 1. 接口描述
- **功能说明**：删除服务端当前会话记录、失效内存缓存并清除 `nexora_grafana_session` Cookie。
- **鉴权与权限**：显式要求 `Viewer` 角色（业务受限账号可访问）。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/logout`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Set-Cookie` 清除 `nexora_grafana_session`。
- **响应体**：`{"success": true}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/logout" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/logout")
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

## 创建 Grafana 代理会话 Cookie（`POST /api/grafana/session`）

### 1. 接口描述
- **功能说明**：在校验全局 Grafana 数据源访问范围与 `asset:view` 权限后，将当前 Bearer 会话令牌写入 `nexora_grafana_session` HttpOnly Cookie（`Path=/grafana`）。
- **鉴权与权限**：显式要求 `Viewer` 角色 + `asset:view` 作用域；启用租户隔离时要求全局管理员。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/grafana/session`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Set-Cookie: nexora_grafana_session=...; Path=/grafana; HttpOnly; SameSite=Lax`。
- **响应体**：`{"success": true}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/grafana/session" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/grafana/session")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 说明 | 说明 |
|---|---|---|
| `401` | `Authentication required` | 缺失 Bearer 令牌 |
| `403` | `GRAFANA_GLOBAL_SCOPE_REQUIRED` | 启用租户隔离时非全局管理员无权访问共享 Grafana 数据源 |

---

## Grafana 反向代理身份校验（`GET /api/grafana/auth`）

### 1. 接口描述
- **功能说明**：供 Nginx/反向代理 `auth_request` 调用，校验会话并回传 `X-Grafana-User` 与 `X-Grafana-Role`（`Admin` 或 `Viewer`）响应头。
- **鉴权与权限**：显式要求 `Viewer` 角色 + `asset:view` 作用域；启用租户隔离时要求全局管理员。
- **限额与约束**：成功返回 `204 No Content`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/grafana/auth`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`204 No Content`
- **响应头**：`X-Grafana-User`、`X-Grafana-Role`（`Admin` 或 `Viewer`）。
- **响应体**：无响应体。

### 5. 调用示例
- **请求示例**：
```bash
curl -i -sS "https://<nexora-host>/api/grafana/auth" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/grafana/auth")
print(resp)
```
- **成功响应示例**：
```http
HTTP/1.1 204 No Content
x-grafana-user: admin
x-grafana-role: Admin
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / 说明 | 说明 |
|---|---|---|
| `401` | `Grafana identity is unavailable` | 无法映射合法 Grafana 用户名 |
| `403` | `GRAFANA_GLOBAL_SCOPE_REQUIRED` | 启用租户隔离时非全局管理员无权访问 |

---

## 管理员切换用户身份（`POST /api/switch-user`）

### 1. 接口描述
- **功能说明**：允许管理员在同租户（或全局管理员跨租户）内切换为目标活跃用户并签发新会话令牌（仅超级管理员可切换至 `System Administrator`）。
- **鉴权与权限**：仅限 `Administrator`（且操作 `System Administrator` 目标时必须为 `System Administrator`）。
- **限额与约束**：目标账号必须为 `status='active'`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/switch-user`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `username` | Body | 是 | `string` | 目标活跃用户名 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：更新 `nexora_grafana_session` Cookie。
- **响应体**：`{"success": true, "token": string, "user": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/switch-user" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"username":"viewer01"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/switch-user", json_body={'username': 'viewer01'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "token": "<session_token>",
  "user": { "id": "u-02", "username": "viewer01", "role": "Viewer" }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `403` | `Only administrators can switch users` / `Only a System Administrator...` | 权限不足 |
| `404` | `Target user not found` | 目标用户不存在、未激活或不在管理员租户内 |

---

## 发送密码找回验证码（`POST /api/forgot-password/send-code`）

### 1. 接口描述
- **功能说明**：生成 6 位数字验证码（有效期 `5` 分钟）并通过用户已启用的飞书/钉钉/企业微信通知渠道发送；用户不存在时返回模糊成功提示防枚举。
- **鉴权与权限**：免认证公开端点（`PUBLIC_ROUTES`）。
- **限额与约束**：按 IP 限流 `3/minute`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/forgot-password/send-code`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `username` | Body | 是 | `string` | 用户名 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `success` | 是 | `boolean` | 是否成功或按防枚举策略返回 |
| `message` | 是 | `string` | 提示消息 |
| `channels` | 否 | `object[]` | 发送明细数组（含 `platform`、`success`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/forgot-password/send-code" \
  -H "Content-Type: application/json" \
  -d '{"username":"ops01"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.post("/api/forgot-password/send-code", json_body={'username': 'ops01'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "验证码已成功发送到您的通知渠道。",
  "channels": [{ "platform": "feishu", "success": true }]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | `请输入用户名 / Username is required` | 用户名为空 |
| `500` | `服务器内部错误，请稍后重试` | 发送处理异常 |

---

## 核验通知验证码并获取重置票据（`POST /api/forgot-password/verify-code`）

### 1. 接口描述
- **功能说明**：核销一次性 6 位通知验证码，签发 HMAC 签名的 `reset_ticket`（有效期 `600` 秒）。
- **鉴权与权限**：免认证公开端点（`PUBLIC_ROUTES`）。
- **限额与约束**：按 IP 限流 `10/minute`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/forgot-password/verify-code`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `username` | Body | 是 | `string` | 用户名 |
| `code` | Body | 是 | `string` | 6 位数字验证码 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "message": string, "reset_ticket": string, "username": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/forgot-password/verify-code" \
  -H "Content-Type: application/json" \
  -d '{"username":"ops01","code":"123456"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.post("/api/forgot-password/verify-code", json_body={'username': 'ops01', 'code': '123456'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "验证码核验通过",
  "reset_ticket": "<reset_ticket>",
  "username": "ops01"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | 验证码缺失/无效/已过期/错误 | 核验失败 |

---

## 核验 MFA 动态码并获取重置票据（`POST /api/forgot-password/verify-mfa`）

### 1. 接口描述
- **功能说明**：校验已开启 MFA 用户的 6 位 TOTP 动态码，签发 `reset_ticket`（有效期 `600` 秒）。
- **鉴权与权限**：免认证公开端点（`PUBLIC_ROUTES`）。
- **限额与约束**：按 IP 限流 `10/minute`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/forgot-password/verify-mfa`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `username` | Body | 是 | `string` | 用户名 |
| `code` | Body | 是 | `string` | 6 位 TOTP 动态码 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "message": string, "reset_ticket": string, "username": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/forgot-password/verify-mfa" \
  -H "Content-Type: application/json" \
  -d '{"username":"ops01","code":"654321"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.post("/api/forgot-password/verify-mfa", json_body={'username': 'ops01', 'code': '654321'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "MFA 动态验证码校验成功",
  "reset_ticket": "<reset_ticket>",
  "username": "ops01"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | 缺少参数 / 未开启 MFA / 动态码错误 | 校验失败 |
| `404` | `账户不存在，请核对用户名` | 用户不存在 |

---

## 使用通知验证码或票据重置密码（`POST /api/forgot-password/reset`）

### 1. 接口描述
- **功能说明**：凭 `reset_ticket` 或通知验证码 `code` 重置密码（bcrypt 存储），清除登录失败锁定记录并吊销该用户全部既有会话。
- **鉴权与权限**：免认证公开端点（`PUBLIC_ROUTES`）。
- **限额与约束**：按 IP 限流 `5/minute`；新密码须符合强度规则（`>= 10` 位、大小写+数字+特殊字符、无弱口令片段）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/forgot-password/reset`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `username` | Body | 是 | `string` | 用户名 |
| `new_password` | Body | 是 | `string` | 符合复杂度要求的新密码 |
| `reset_ticket` | Body | 否 | `string` | 核验接口签发的重置票据（与 `code` 二选一） |
| `code` | Body | 否 | `string` | 6 位通知验证码（与 `reset_ticket` 二选一） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "message": "密码重置成功，请使用新密码重新登录。"}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/forgot-password/reset" \
  -H "Content-Type: application/json" \
  -d '{"username":"ops01","new_password":"<new_strong_password>","reset_ticket":"<reset_ticket>"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.post("/api/forgot-password/reset", json_body={'username': 'ops01', 'new_password': '<new_strong_password>', 'reset_ticket': '<reset_ticket>'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "密码重置成功，请使用新密码重新登录。"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | 参数缺失 / 密码过弱 / 票据或验证码无效过期 | 重置失败 |
| `500` | `密码重置发生异常，请稍后重试` | 服务端异常 |

---

## 使用 MFA 动态码或票据重置密码（`POST /api/forgot-password/mfa-reset`）

### 1. 接口描述
- **功能说明**：与 `/api/forgot-password/reset` 共享重置流程，但校验路径为 MFA 动态码 `code` 或 `reset_ticket`，完成后吊销全部既有会话。
- **鉴权与权限**：免认证公开端点（`PUBLIC_ROUTES`）。
- **限额与约束**：按 IP 限流 `5/minute`；新密码须符合强度规则。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/forgot-password/mfa-reset`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `username` | Body | 是 | `string` | 用户名 |
| `new_password` | Body | 是 | `string` | 符合复杂度要求的新密码 |
| `reset_ticket` | Body | 否 | `string` | 核验接口签发的重置票据（与 `code` 二选一） |
| `code` | Body | 否 | `string` | 6 位 TOTP 动态码（与 `reset_ticket` 二选一） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "message": "密码重置成功，请使用新密码重新登录。"}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/forgot-password/mfa-reset" \
  -H "Content-Type: application/json" \
  -d '{"username":"ops01","new_password":"<new_strong_password>","code":"654321"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.post("/api/forgot-password/mfa-reset", json_body={'username': 'ops01', 'new_password': '<new_strong_password>', 'code': '654321'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "密码重置成功，请使用新密码重新登录。"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | 参数缺失 / 密码过弱 / 未开启 MFA / 票据或动态码无效 | 重置失败 |
| `404` | `账户不存在，请核对用户名` | 用户不存在 |
| `500` | `MFA 密码重置发生异常，请稍后重试` | 服务端异常 |

---

## 获取 MFA 绑定信息（`POST /api/mfa/setup`）

### 1. 接口描述
- **功能说明**：为尚未启用 MFA 的当前用户生成（或复用未激活的）TOTP 密钥及 `otpauth://` 二维码 URI。
- **鉴权与权限**：需有效登录会话（自助路由，业务受限账号可访问）。
- **限额与约束**：已启用 MFA 时返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/mfa/setup`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "secret": string, "qr_code_uri": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/mfa/setup" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/mfa/setup")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "secret": "<base32_totp_secret>",
  "qr_code_uri": "otpauth://totp/Nexora:ops01?secret=<base32_totp_secret>&issuer=Nexora"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `404` | `User not found` | 当前会话用户不存在 |
| `409` | `MFA is already enabled; disable it before enrolling again` | MFA 已开启 |

---

## 启用当前用户 MFA（`POST /api/mfa/enable`）

### 1. 接口描述
- **功能说明**：校验传入的 TOTP `secret` 与动态码 `code` 匹配后，原子开启当前用户的 MFA。
- **鉴权与权限**：需有效登录会话（自助路由，业务受限账号可访问）。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/mfa/enable`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `secret` | Body | 是 | `string` | Base32 TOTP 密钥 |
| `code` | Body | 是 | `string` | 6 位 TOTP 动态码 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "message": "MFA 开启成功"}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/mfa/enable" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"secret":"<base32_totp_secret>","code":"123456"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/mfa/enable", json_body={'secret': '<base32_totp_secret>', 'code': '123456'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "MFA 开启成功"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | `code and secret are required` / `验证码错误，请重新输入` | 参数缺失或动态码不匹配 |
| `409` | `MFA is already enabled or user is unavailable` | MFA 已启用或用户不可用 |

---

## 关闭当前用户 MFA（`POST /api/mfa/disable`）

### 1. 接口描述
- **功能说明**：验证当前用户登录密码后清空 `mfa_secret` 并将 `mfa_enabled` 置为 `0`。
- **鉴权与权限**：需有效登录会话（自助路由，业务受限账号可访问）。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/mfa/disable`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `password` | Body | 是 | `string` | 当前账户登录密码 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "message": "MFA 关闭成功"}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/mfa/disable" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"password":"<current_password>"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/mfa/disable", json_body={'password': '<current_password>'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "MFA 关闭成功"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | `password is required` / `当前密码错误，无法关闭 MFA` | 密码缺失或校验失败 |

---

## 登录 MFA 二次校验（`POST /api/mfa/verify`）

### 1. 接口描述
- **功能说明**：核验 `POST /api/login` 返回的 `temp_token` 与 6 位 TOTP 动态码，通过后签发正式会话令牌并设置 `nexora_grafana_session` Cookie。
- **鉴权与权限**：免认证公开端点（`PUBLIC_ROUTES`）。
- **限额与约束**：单张 `temp_token` 最多允许尝试 `5` 次（达到即销毁）；失败计入账号锁定计数。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/mfa/verify`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `temp_token` | Body | 是 | `string` | 登录阶段签发的临时 MFA 令牌 |
| `code` | Body | 是 | `string` | 6 位 TOTP 动态码 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Set-Cookie` 下发 `nexora_grafana_session`。
- **响应体**：`{"success": true, "token": string, "user": object}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/mfa/verify" \
  -H "Content-Type: application/json" \
  -d '{"temp_token":"<temp_token>","code":"123456"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.post("/api/mfa/verify", json_body={'temp_token': '<temp_token>', 'code': '123456'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "token": "<session_token>",
  "user": { "id": "u-01", "username": "admin", "role": "Administrator", "mfa_enabled": 1 }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | 参数缺失 / 临时令牌过期或失效 / 未启用 MFA | 请求无效 |
| `401` | `二次验证码错误` | TOTP 校验失败 |
| `429` | 账号已被锁定 | 触发防爆破锁定 |

---

## 查询用户列表（`GET /api/users`）

### 1. 接口描述
- **功能说明**：列出授权范围内的所有用户及已脱敏的通知渠道、变更组与 Copilot 开关信息。
- **鉴权与权限**：要求 `Administrator` + `user:view` 资源作用域；租户管理员仅可见本租户用户。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/users`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object[]`（包含 `id`、`username`、`role`、`role_profile`、`status`、`lastLogin`、`avatar_url`、`group_name`、`change_groups`、`notification_channels`、`preferred_language`、`display_name`、`phone`、`email`、`mfa_enabled`、`ai_copilot_enabled`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/users" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/users")
print(resp)
```
- **成功响应示例**：
```json
[
  {
    "id": "u-01",
    "username": "admin",
    "role": "Administrator",
    "role_profile": "System Administrator",
    "status": "active",
    "change_groups": [],
    "ai_copilot_enabled": false
  }
]
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `403` | `Administrator permission required` / `RESOURCE_SCOPE_DENIED` | 非管理员或缺乏范围权限 |

---

## 创建用户（`POST /api/users`）

### 1. 接口描述
- **功能说明**：创建新的管理员或普通用户（`Viewer`），新 `Viewer` 账号自动设为 `scope_mode='restricted'` 并写入对应 `role_profile` 默认资源范围。
- **鉴权与权限**：要求 `Administrator` + `user:create` 资源作用域；创建 `Administrator` / `System Administrator` 账号必须由 `System Administrator` 执行。
- **限额与约束**：`role` 仅允许 `Administrator` 或 `Viewer`；`username` 3..32 位字母开头；密码 `>= 10` 位且含大小写/数字/特殊字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/users`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `username` | Body | 是 | `string` | 用户名（匹配 `^[A-Za-z][A-Za-z0-9._-]{2,31}$`） |
| `password` | Body | 是 | `string` | 初始密码（符合复杂度规则） |
| `display_name` | Body | 是 | `string` | 姓名/显示名（2..50 字符） |
| `phone` | Body | 是 | `string` | 联系电话（7..15 位数字） |
| `email` | Body | 是 | `string` | 邮箱地址（最长 254） |
| `role` | Body | 是 | `string` | 账户类型：`Administrator` 或 `Viewer` |
| `role_profile` | Body | 否 | `string` | 角色画像（`Viewer` 默认 `Change Requester`） |
| `group_name` | Body | 否 | `string` | 分组名称（最长 100） |
| `change_groups` | Body | 否 | `string[]` | 变更角色组：`requester`、`initial_reviewer`、`final_approver`、`implementer` |
| `tenant_id` | Body | 否 | `string` | 租户 ID（非全局管理员不可跨租户） |
| `avatar_url` | Body | 否 | `string \| null` | 头像 URL |
| `ai_copilot_enabled` | Body | 否 | `boolean` | 仅对只读画像 `Viewer` 生效，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：新建用户脱敏对象（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/users" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"username":"netview01","password":"<strong_password>","display_name":"张三","phone":"13800000000","email":"netview01@example.invalid","role":"Viewer","role_profile":"Platform Viewer"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/users", json_body={'username': 'netview01', 'password': '<strong_password>', 'display_name': '张三', 'phone': '13800000000', 'email': 'netview01@example.invalid', 'role': 'Viewer', 'role_profile': 'Platform Viewer'})
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "u-03",
  "username": "netview01",
  "role": "Viewer",
  "role_profile": "Platform Viewer",
  "status": "active",
  "ai_copilot_enabled": false
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | 账号类型/画像不支持或字段校验失败 | 输入不合法 |
| `403` | 越租户或非超级管理员创建管理员 | 权限不足 |
| `409` | `Username already exists` | 用户名冲突 |
| `500` | 错误说明 | 创建失败 |

---

## 更新当前用户个人资料（`PUT /api/users/me/profile`）

### 1. 接口描述
- **功能说明**：更新当前登录用户的个人资料（姓名、电话、邮箱、头像、语言、通知渠道、固定 PIN 或修改本人密码）；不允许自行提权修改 `role` 或 `role_profile`。
- **鉴权与权限**：需有效登录会话（仅操作本人，业务受限账号可访问）。
- **限额与约束**：修改密码必须校验 `old_password`；修改后自动吊销除当前会话外的其他会话；`fixedPin` 仅管理员可配置且须为 6 位数字。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/users/me/profile`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `display_name` | Body | 否 | `string` | 显示名 |
| `phone` | Body | 否 | `string` | 手机号 |
| `email` | Body | 否 | `string` | 邮箱 |
| `avatar_url` | Body | 否 | `string \| null` | 头像 URL |
| `preferred_language` | Body | 否 | `string` | 语言偏好：`zh` 或 `en` |
| `notification_channels` | Body | 否 | `object` | 通知渠道配置对象（同步更新全局渠道） |
| `fixedPin` | Body | 否 | `string` | 6 位数字固定 PIN（仅管理员可设置） |
| `old_password` | Body | 否 | `string` | 修改密码时必传的原密码（兼容 `oldPassword`） |
| `password` | Body | 否 | `string` | 新密码（符合复杂度规则） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的脱敏用户对象（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/users/me/profile" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"preferred_language":"zh","display_name":"运维工程师"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/users/me/profile", json_body={'preferred_language': 'zh', 'display_name': '运维工程师'})
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "u-02",
  "username": "viewer01",
  "preferred_language": "zh",
  "display_name": "运维工程师"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | 原密码错误 / 新密码过弱 / 固定 PIN 非 6 位数字 | 校验失败 |
| `401` | `Authenticated user ID is unavailable` | 会话缺少用户 ID |
| `403` | 非管理员配置 `fixedPin` | 权限不足 |
| `404` | `User not found` | 用户不存在 |
| `500` | 错误说明 | 更新失败 |

---

## 更新指定用户信息（`PUT /api/users/{user_id}`）

### 1. 接口描述
- **功能说明**：本人修改个人资料，或管理员修改目标用户的用户名、角色、画像、分组、变更组、Copilot 开关及通知渠道；角色/画像变更时重置并按新画像重新授予默认资源范围。
- **鉴权与权限**：自助路由（本人或 `Administrator`）；管理员修改他人需 `user:update` 作用域，禁止降级最后一个活跃的 `System Administrator`。
- **限额与约束**：参数规则同 `PUT /api/users/me/profile` 与 `POST /api/users`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/users/{user_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `user_id` | Path | 是 | `string` | 目标用户 ID |
| `username` | Body | 否 | `string` | 新用户名（仅管理员改他人时生效） |
| `role` | Body | 否 | `string` | 角色（仅管理员改他人时生效） |
| `role_profile` | Body | 否 | `string` | 角色画像（仅管理员改他人时生效） |
| `group_name` | Body | 否 | `string` | 分组名称（仅管理员改他人时生效） |
| `change_groups` | Body | 否 | `string[]` | 变更角色组（仅管理员改他人时生效） |
| `ai_copilot_enabled` | Body | 否 | `boolean` | Copilot 开关（仅管理员改他人时生效） |
| `display_name` | Body | 否 | `string` | 显示名 |
| `phone` | Body | 否 | `string` | 电话 |
| `email` | Body | 否 | `string` | 邮箱 |
| `avatar_url` | Body | 否 | `string \| null` | 头像 URL |
| `preferred_language` | Body | 否 | `string` | `zh` 或 `en` |
| `notification_channels` | Body | 否 | `object` | 通知渠道配置 |
| `fixedPin` | Body | 否 | `string` | 6 位数字固定 PIN（仅管理员账号） |
| `old_password` | Body | 否 | `string` | 改密时原密码 |
| `password` | Body | 否 | `string` | 新密码 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的脱敏用户对象（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/users/u-03" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"group_name":"NOC"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/users/u-03", json_body={'group_name': 'NOC'})
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "u-03",
  "username": "netview01",
  "group_name": "NOC"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | 原密码错误 / 密码过弱 / 角色或画像不支持 / PIN 非法 | 校验失败 |
| `403` | 非本人且非管理员 / 非超管改超管 | 权限不足 |
| `404` | `User not found` | 用户不存在或不在租户范围内 |
| `409` | `Cannot demote the last active System Administrator` | 不能降级最后一个活跃超级管理员 |
| `500` | 错误说明 | 更新失败 |

---

## 启用或停用用户账号（`POST /api/users/{user_id}/status`）

### 1. 接口描述
- **功能说明**：将目标账号状态置为 `active` 或 `disabled`；停用时立即删除该用户全部活跃会话并失效缓存。
- **鉴权与权限**：显式要求 `Administrator` + `user:update` 作用域（操作 `System Administrator` 需超级管理员）。
- **限额与约束**：禁止停用本人或最后一个活跃的 `System Administrator`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/users/{user_id}/status`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `user_id` | Path | 是 | `string` | 目标用户 ID |
| `status` | Body | 是 | `string` | 目标状态：`active` 或 `disabled` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的脱敏用户对象（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/users/u-03/status" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"status":"disabled"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/users/u-03/status", json_body={'status': 'disabled'})
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "u-03",
  "username": "netview01",
  "status": "disabled"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | `status must be 'active' or 'disabled'` / 不能停用本人 | 请求非法 |
| `403` | 权限不足 | 非超管操作超管 |
| `404` | `User not found` | 目标不存在 |
| `409` | 不能停用最后一个活跃的超级管理员 | 保护规则拦截 |

---

## 管理员重置用户密码（`POST /api/users/{user_id}/reset-password`）

### 1. 接口描述
- **功能说明**：仅允许超级管理员（`System Administrator`）免原密码重置他人密码，并立即踢出目标用户全部会话。
- **鉴权与权限**：显式要求 `Administrator` 且 `is_system_administrator == True`。
- **限额与约束**：禁止用于修改本人密码；新密码须符合强度规则。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/users/{user_id}/reset-password`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `user_id` | Path | 是 | `string` | 目标用户 ID |
| `new_password` | Body | 是 | `string` | 符合复杂度规则的新密码 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "user_id": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/users/u-03/reset-password" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"new_password":"<new_strong_password>"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/users/u-03/reset-password", json_body={'new_password': '<new_strong_password>'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "user_id": "u-03"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | 不能重置本人密码 / 新密码过弱 | 请求非法 |
| `403` | 仅超级管理员可执行 | 权限不足 |
| `404` | `User not found` | 目标不存在 |

---

## 删除无历史记录用户（`DELETE /api/users/{user_id}`）

### 1. 接口描述
- **功能说明**：物理删除未产生任何审计/变更单/工单/服务请求/PAM/脚本/定时任务历史记录的用户，并同步清理会话、作用域与通知已读等附属记录。
- **鉴权与权限**：显式要求 `Administrator` + `user:delete` 作用域。
- **限额与约束**：禁止删除本人、最后一个活跃的 `System Administrator` 或存在历史关联记录的账号（应改用停用）。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/users/{user_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `user_id` | Path | 是 | `string` | 目标用户 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "deleted_id": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/users/u-03" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/users/u-03")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "deleted_id": "u-03"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | 不能删除当前登录账号 | 请求非法 |
| `403` | 权限不足 | 非超管删除管理员 |
| `404` | `User not found` | 目标不存在 |
| `409` | 最后一个超级管理员 / 存在业务或审计历史记录 | 无法物理删除 |

---

## 测试用户通知渠道连通性（`POST /api/users/{user_id}/notify-test`）

### 1. 接口描述
- **功能说明**：向指定用户的飞书、钉钉或企业微信 Webhook 发送一条连通性测试消息（未传 `webhook_url` 时读取该用户已保存的配置）。
- **鉴权与权限**：显式要求 `Viewer` 角色（自助路由，非管理员仅可测试本人渠道）。
- **限额与约束**：`platform` 仅支持 `feishu`、`dingtalk`、`wechat`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/users/{user_id}/notify-test`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `user_id` | Path | 是 | `string` | 目标用户 ID |
| `platform` | Body | 是 | `string` | `feishu`、`dingtalk` 或 `wechat` |
| `webhook_url` | Body | 否 | `string` | 待测试的 Webhook URL（为空则使用已保存配置） |
| `secret` | Body | 否 | `string` | 加签密钥（仅 `dingtalk` 使用） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "platform": string, "message": "Test message sent successfully"}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/users/u-01/notify-test" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"platform":"feishu","webhook_url":"https://open.example.invalid/hook/test"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/users/u-01/notify-test", json_body={'platform': 'feishu', 'webhook_url': 'https://open.example.invalid/hook/test'})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "platform": "feishu",
  "message": "Test message sent successfully"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | `platform must be feishu \| dingtalk \| wechat` / Webhook 未配置 | 参数非法 |
| `403` | `You may only test your own notification channel` | 越权测试他人渠道 |
| `404` | `User not found` | 目标用户不存在 |
| `502` | `Send failed: ...` | 通知发送失败 |

---

## 查询用户资源权限范围（`GET /api/users/{user_id}/resource-scopes`）

### 1. 接口描述
- **功能说明**：读取指定用户的资源级作用域上下文（`id`、`username`、`tenant_id`、`scope_mode`）及全部 `user_resource_scopes` 条目。
- **鉴权与权限**：显式要求 `Administrator` + `user:manage_scopes` 作用域（租户管理员仅可访问本租户用户）。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/users/{user_id}/resource-scopes`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `user_id` | Path | 是 | `string` | 目标用户 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `target` | 是 | `object` | 目标用户上下文：`id`、`username`、`tenant_id`、`scope_mode` |
| `items` | 是 | `object[]` | 作用域条目数组（含 `id`、`user_id`、`resource_type`、`scope_type`、`scope_id`、`actions`、`created_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/users/u-03/resource-scopes" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/users/u-03/resource-scopes")
print(resp)
```
- **成功响应示例**：
```json
{
  "target": { "id": "u-03", "username": "netview01", "tenant_id": "tenant-default", "scope_mode": "restricted" },
  "items": [
    { "id": "scope-01", "resource_type": "asset", "scope_type": "tenant", "scope_id": "tenant-default", "actions": ["view"] }
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `403` | 越租户或缺少 `user:manage_scopes` 权限 | 权限不足 |
| `404` | `User not found` | 目标用户不存在 |

---

## 全量替换用户资源权限范围（`PUT /api/users/{user_id}/resource-scopes`）

### 1. 接口描述
- **功能说明**：全量替换目标用户的 `user_resource_scopes` 行，并将用户 `scope_mode` 切换为 `restricted`，同时记录 `rbac.scope.replace` 审计事件。
- **鉴权与权限**：显式要求 `Administrator` + `user:manage_scopes` 作用域；非全局管理员禁止分配 `global` 范围或跨租户 `tenant`/`site`/`device_group` 范围。
- **限额与约束**：`scope_type` 仅支持 `global`、`tenant`、`site`、`device_group`（`global` 时 `scope_id` 必须为空，其他必非空）。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/users/{user_id}/resource-scopes`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `user_id` | Path | 是 | `string` | 目标用户 ID |
| `scopes` | Body | 否 | `object[]` | 作用域对象数组，每项含 `resource_type` (`string`)、`scope_type` (`string`)、`scope_id` (`string`，默认 `""`)、`actions` (`string[]`) |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"items": object[]}`（替换后的作用域列表，每项含 `id`、`user_id`、`resource_type`、`scope_type`、`scope_id`、`actions`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/users/u-03/resource-scopes" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"scopes":[{"resource_type":"asset","scope_type":"tenant","scope_id":"tenant-default","actions":["view"]}]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/users/u-03/resource-scopes", json_body={'scopes': [{'resource_type': 'asset', 'scope_type': 'tenant', 'scope_id': 'tenant-default', 'actions': ['view']}]})
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    { "id": "scope-02", "user_id": "u-03", "resource_type": "asset", "scope_type": "tenant", "scope_id": "tenant-default", "actions": ["view"] }
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `403` | 越租户或缺少 `user:manage_scopes` 权限 | 权限不足 |
| `422` | 不支持的 `scope_type` / `resource_type` / `actions` 或越权分配范围 | 校验失败 |
