# 特权访问管理（PAM）与远程桌面接口

本文件覆盖 Nexora 堡垒机与受控访问域的全部接口（共 **47** 个接口，含 44 个 HTTP 接口与 3 个 WebSocket 隧道接口）：
- **PAM 会话、审计、审批与终端隧道**（`backend/api/pam.py`，36 个接口：34 HTTP + 2 WS）
- **PAM Web 管理代理控制面**（`backend/api/pam_web.py`，4 个接口）
- **远程桌面配置与 Guacamole 隧道**（`backend/api/remote_desktop.py`，7 个接口：6 HTTP + 1 WS）

公共认证机制、RBAC 权限模型、租户/站点范围隔离与通用错误响应见 [authentication.md](../../authentication.md) 与 [error-codes.md](../../error-codes.md)；文档格式与类型规范遵循 [SPEC.md](../../../open-api/SPEC.md)。

> **安全与许可证红线**：
> - 所有 PAM / 远程桌面接口绝不在响应体或错误详情中返回设备明文密码或私钥；
> - 特权访问（`access_level="admin"`）、托管/强制 PAM 目标（`is_managed=1` 或 `credential_governance_mode` 为 `pam_mandatory`/`strict_pam`/`pam_required`）以及远程桌面均要求有效 `pam` 许可证模块，且不会降级为 `terminal_basic`；
> - 活跃 SSH 与 Guacamole WebSocket 会话每 `12` 秒进行一次实时许可证复检，授权吊销或过期时主动以关闭码 `4403` 断开。

---

## 查询资产可访问入口列表（`GET /api/pam/access-endpoints`）

### 1. 接口描述
- **功能说明**：批量查询指定资产集合的 SSH / Web / 远程桌面可访问入口摘要（已按当前用户范围与启停状态过滤）。
- **鉴权与权限**：需登录且具备 `asset:view` 权限；按用户租户、站点及设备组范围过滤。
- **限额与约束**：Query 参数 `asset_ids` 最大长度 `12000` 字符（逗号分隔去重）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/pam/access-endpoints`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_ids` | Query | 否 | `string` | 逗号分隔的资产 ID 列表，默认空串，最大 `12000` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 可访问入口对象数组，按请求资产及协议汇总 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/pam/access-endpoints?asset_ids=ast_01,ast_02" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/pam/access-endpoints", params={"asset_ids": "ast_01,ast_02"})
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "asset_id": "ast_01",
      "endpoint_id": "primary-ssh:ast_01",
      "protocol": "ssh",
      "target_host": "198.51.100.11",
      "port": 22,
      "enabled": true
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Permission denied"
}
```

### 6. 业务错误码
无特有业务错误码；公共认证与权限错误见 [error-codes.md](../../error-codes.md)。

---

## 创建 PAM SSH 会话（`POST /api/pam/sessions`）

### 1. 接口描述
- **功能说明**：为指定物理资产创建受控 SSH 终端会话并签发一次性短期 `session_token`（有效期 `20` 分钟）；支持 `request_id` 幂等重放。
- **鉴权与权限**：需有效 Bearer 会话令牌，角色至少为 `Operator`，且需同时具备目标资产的 `pam:view` 与 `asset:view` 资源范围权限；`access_level="admin"` 时必须提供 `fixed_pin` 与 `mfa_code` 完成 6 位固定安全码 + TOTP 二次校验；受 `pam` / `terminal_basic` 许可证模块校验约束。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；受控 PAM 操作审计写入失败时 fail-closed 返回 `503`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/sessions`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Body | 是 | `string` | 目标物理资产 ID |
| `ssh_profile_id` | Body | 否 | `string` | 指定 SSH 访问配置 ID，默认 `""`，最大 `200` 字符 |
| `request_id` | Body | 否 | `string` | 客户端幂等请求 ID，默认 `""`，最大 `160` 字符 |
| `access_level` | Body | 否 | `string` | 访问级别：`normal`（默认）或 `admin` |
| `connect_method` | Body | 否 | `string` | 连接方式，默认 `web`（支持 `web`、`local`） |
| `reason` | Body | 否 | `string` | 访问原因，默认 `""` |
| `mfa_code` | Body | 否 | `string \| null` | 6 位数字 TOTP 验证码（`admin` 级别必选） |
| `fixed_pin` | Body | 否 | `string \| null` | 6 位数字固定安全码（`admin` 级别必选） |
| `mfa_nonce` | Body | 否 | `string \| null` | MFA 随机索引号（预留字段） |
| `requester_username` | Body | 否 | `string` | 兼容字段，默认 `Admin`（实际以令牌用户为准） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**（当 `access_level="admin"` 且未传 `mfa_code`/`fixed_pin` 时返回 MFA 挑战对象）：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `session_id` | `string` | 会话 ID（如 `session-...`）；触发 MFA 挑战时不返回 |
| `session_token` | `string` | 一次性 WebSocket 会话令牌（有效期 `1200` 秒） |
| `requires_mfa` | `boolean` | 是否需要补充 MFA 验证 |
| `connect` | `object` | 连接信息：`{"ws_url": "/api/pam/ws/<token>", "expires_in_seconds": 1200}` |
| `access_level` | `string` | 生效访问级别（`normal` / `admin`） |
| `asset` | `object` | 目标资产摘要：`id`、`hostname`、`management_ip` |
| `message` | `string` | 仅当 `requires_mfa=true` 时返回提示文本 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/sessions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"asset_id":"ast_01","access_level":"normal","connect_method":"web","reason":"巡检接口状态"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/sessions",
    json_body={
        "asset_id": "ast_01",
        "access_level": "normal",
        "connect_method": "web",
        "reason": "巡检接口状态",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "session_id": "session-a1b2c3d4e5f6",
  "session_token": "pam-sess-example-token",
  "requires_mfa": false,
  "connect": {
    "ws_url": "/api/pam/ws/pam-sess-example-token",
    "expires_in_seconds": 1200
  },
  "access_level": "normal",
  "asset": {
    "id": "ast_01",
    "hostname": "sh-dc1-core-sw01",
    "management_ip": "198.51.100.11"
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "LICENSE_MODULE_DISABLED",
    "module": "pam",
    "message": "Privileged access requires the PAM module"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `Invalid access_level` | `access_level` 不是 `normal` 或 `admin` |
| `401` | `Not authenticated` | 缺少或无效的 Bearer 会话令牌 |
| `403` | `LICENSE_MODULE_DISABLED` | 缺少 `pam` 或 `terminal_basic` 许可证模块或设备访问受限 |
| `403` | `Insufficient permissions` / MFA 校验失败文本 | 角色低于 `Operator` 或固定安全码 / TOTP 校验失败 |
| `404` | `Asset not found` / `No linked device found for this asset` / `SSH profile not found` | 资产、关联设备或 SSH 配置不存在（或跨租户不可见） |
| `409` | `SSH profile is disabled` | 指定的 SSH 访问配置已禁用 |
| `422` | `Invalid SSH endpoint port` / `No usable ... credentials configured` | 端口越界或未配置可用凭据 |
| `503` | `PAM_AUDIT_UNAVAILABLE` / `POLICY_STATE_UNAVAILABLE` | 受控 PAM 审计不可用或许可证状态不可用 |

---

## 查询 PAM 会话列表（`GET /api/pam/sessions`）

### 1. 接口描述
- **功能说明**：分页查询 PAM 会话记录（含 SSH、Web 与远程桌面会话），支持按状态、发起人、访问级别、连接方式、风险级别与关键字筛选。
- **鉴权与权限**：需 `pam:view` 权限；受许可证校验（仅持 `terminal_basic` 时只允许查看本人 `ssh_terminal` 会话；持 `pam` 且非管理员时禁止查询其他用户的 `requester_username`）。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..200`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/pam/sessions`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `status` | Query | 否 | `string` | 状态过滤：`active`（含 `connecting`）、`history`（已结束）或精确状态值 |
| `requester_username` | Query | 否 | `string` | 按发起用户名筛选（非管理员仅可查本人） |
| `search` | Query | 否 | `string` | 模糊匹配主机名、目标 IP、发起人或登录账号 |
| `access_level` | Query | 否 | `string` | 访问级别：`normal` 或 `admin` |
| `connect_method` | Query | 否 | `string` | 连接方式：`web` 或 `local` |
| `risk_level` | Query | 否 | `string` | 风险筛选：`risky` 或 `safe` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 会话记录数组，含 `id`、`asset_id`、`asset_hostname`、`session_kind`、`status`、`target_ip`、`target_port`、`requester_username`、`login_username`、`access_level`、`risk_level`、`risk_summary`、`duration_seconds`、`command_count`、`recording_available`、`created_at` 等 |
| `total` | `integer` | 匹配总条数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/pam/sessions?status=history&risk_level=risky&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/pam/sessions",
    params={"status": "history", "risk_level": "risky", "page": "1", "page_size": "20"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "session-a1b2c3d4e5f6",
      "asset_id": "ast_01",
      "asset_hostname": "sh-dc1-core-sw01",
      "session_kind": "ssh_terminal",
      "status": "closed",
      "target_ip": "198.51.100.11",
      "target_port": 22,
      "requester_username": "ops_alice",
      "access_level": "normal",
      "risk_level": 1,
      "recording_available": true
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "Invalid risk_level filter"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `Invalid access_level filter` / `Invalid connect_method filter` / `Invalid risk_level filter` | 过滤枚举值非法 |
| `403` | `PAM_REQUESTER_SCOPE_DENIED` / `LICENSE_MODULE_DISABLED` | 非管理员查询他人会话或缺少许可证模块 |
| `503` | `POLICY_STATE_UNAVAILABLE` / `LICENSE_STATUS_UNAVAILABLE` | 许可证状态不可用 |

---

## 导出 PAM 会话列表 CSV（`GET /api/pam/sessions/export.csv`）

### 1. 接口描述
- **功能说明**：按筛选条件流式导出 PAM 会话审计 CSV 文件（带 UTF-8 BOM）。
- **鉴权与权限**：需 `pam:view` 权限；复用 `GET /api/pam/sessions` 全部许可证与范围过滤规则。
- **限额与约束**：单次最多导出 `10000` 条记录（内部按每页 `200` 条循环拉取）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/pam/sessions/export.csv`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `status` | Query | 否 | `string` | 会话状态过滤（同 `GET /api/pam/sessions`） |
| `requester_username` | Query | 否 | `string` | 发起用户名过滤 |
| `search` | Query | 否 | `string` | 关键字模糊匹配 |
| `access_level` | Query | 否 | `string` | `normal` 或 `admin` |
| `connect_method` | Query | 否 | `string` | `web` 或 `local` |
| `risk_level` | Query | 否 | `string` | `risky` 或 `safe` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: text/csv; charset=utf-8`、`Content-Disposition: attachment; filename="pam_sessions.csv"`
- **响应体**：UTF-8 BOM CSV 文本，包含列：`session_id,session_kind,status,device,target_ip,requester,login_account,access_level,connect_method,risk_level,risk_summary,connected_at,closed_at,duration_seconds,command_count,close_reason,recording_available`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/pam/sessions/export.csv?status=history" \
  -H "Authorization: Bearer <jwt_token>" -o pam_sessions.csv
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/pam/sessions/export.csv", params={"status": "history"})
print(resp)
```
- **成功响应示例**：
```text
session_id,session_kind,status,device,target_ip,requester,login_account,access_level,connect_method,risk_level,risk_summary,connected_at,closed_at,duration_seconds,command_count,close_reason,recording_available
session-a1b2c3d4e5f6,ssh_terminal,closed,sh-dc1-core-sw01,198.51.100.11,ops_alice,netops,normal,web,0,,2026-12-29T06:00:00+00:00,2026-12-29T06:05:00+00:00,300,12,user_disconnect,yes
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "PAM_REQUESTER_SCOPE_DENIED",
    "message": "Only administrators can query another requester"
  }
}
```

### 6. 业务错误码
同 `GET /api/pam/sessions`；公共错误码见 [error-codes.md](../../error-codes.md)。

---

## 强制终止 PAM 会话（`POST /api/pam/sessions/{session_id}/kill`）

### 1. 接口描述
- **功能说明**：管理员强制断开指定活跃 PAM 会话，关闭底层 WebSocket 隧道并记录 `pam.session.killed` 审计事件；若会话已关闭则幂等返回成功。
- **鉴权与权限**：需 `pam:intervene` 权限；校验租户隔离范围。
- **限额与约束**：无请求体。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/sessions/{session_id}/kill`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Path | 是 | `string` | PAM 会话 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定为 `true` |
| `message` | `string` | 仅当会话已处于 `closed`/`error` 状态时返回 `"Session already closed"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/sessions/session-a1b2c3d4e5f6/kill" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/pam/sessions/session-a1b2c3d4e5f6/kill")
print(resp)
```
- **成功响应示例**：
```json
{
  "ok": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Session not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Session not found` | 会话不存在或不在当前租户范围内 |

---

## 下载 PAM 会话录屏文件（`GET /api/pam/sessions/{session_id}/recording`）

### 1. 接口描述
- **功能说明**：下载指定会话的录屏文件（支持 `.cast`、`.guac`、`.gif`、`.apng`、`.mp4`、`.zip`）；优先从已就绪的对象存储流式读取，否则回退读取本地暂存/历史文件。
- **鉴权与权限**：需 `pam:view` 权限；校验租户隔离范围，远程桌面会话额外校验资产 `view` 范围。
- **限额与约束**：远程桌面录屏必须已关闭且 `.guac` 文件写入稳定后方可下载，否则返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/pam/sessions/{session_id}/recording`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Path | 是 | `string` | PAM 会话 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type` 按扩展名匹配（如 `application/octet-stream`、`video/mp4`、`image/gif`），`Content-Disposition: attachment; filename="recording_<safe_id><ext>"`。
- **响应体**：二进制录屏文件流。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/pam/sessions/session-a1b2c3d4e5f6/recording" \
  -H "Authorization: Bearer <jwt_token>" -o recording.cast
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/pam/sessions/session-a1b2c3d4e5f6/recording")
print(resp)
```
- **成功响应示例**：
```text
HTTP/1.1 200 OK
Content-Type: application/octet-stream
Content-Disposition: attachment; filename="recording_session-a1b2c3d4e5f6.cast"
<binary stream>
```
- **失败响应示例（409）**：
```json
{
  "detail": "Recording is not complete"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Recording not found` | 会话不存在、跨范围不可见或录屏文件缺失 |
| `409` | `Recording is not complete` / `Recording is still being finalized` | 远程桌面录屏尚未结束或仍在落盘 |
| `503` | `Recording storage unavailable` | 底层对象存储读取失败 |

---

## 获取 PAM 会话命令清单（`GET /api/pam/sessions/{session_id}/commands`）

### 1. 接口描述
- **功能说明**：提取指定会话执行的命令时间轴与风险等级摘要；优先读取结构化 `pam_command_events` 表，缺失时自动从 `.cast` 录屏重建。
- **鉴权与权限**：需 `pam:view` 权限；校验租户隔离范围。
- **限额与约束**：录屏对象存储回退最大读取 `16 MiB`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/pam/sessions/{session_id}/commands`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Path | 是 | `string` | PAM 会话 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `commands` | `object[]` | 命令项数组，每项含 `time`（`number`，相对秒数）、`text`（`string`）、`risk_level`（`integer`：`0` 低 / `1` 中 / `2` 高） |
| `risk_level` | `integer \| string` | 会话综合风险等级 |
| `risk_summary` | `string` | 风险摘要说明 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/pam/sessions/session-a1b2c3d4e5f6/commands" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/pam/sessions/session-a1b2c3d4e5f6/commands")
print(resp)
```
- **成功响应示例**：
```json
{
  "commands": [
    {"time": 4.2, "text": "display interface brief", "risk_level": 0}
  ],
  "risk_level": 0,
  "risk_summary": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Session not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Session not found` | 会话不在当前租户范围内 |

---

## 分页查询会话结构化命令事件（`GET /api/pam/sessions/{session_id}/command-events`）

### 1. 接口描述
- **功能说明**：分页查询指定 PAM 会话的结构化命令审计事件（含策略判定、风险维度、确认要求与执行状态）。
- **鉴权与权限**：需 `pam:view` 权限；校验租户隔离范围。
- **限额与约束**：`limit` 范围 `1..500`（默认 `100`），`offset >= 0`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/pam/sessions/{session_id}/command-events`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Path | 是 | `string` | PAM 会话 ID |
| `limit` | Query | 否 | `integer` | 每页条数，默认 `100`，范围 `1..500` |
| `offset` | Query | 否 | `integer` | 偏移量，默认 `0`，最小 `0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 命令事件列表，含 `id`、`command_index`、`command_safe`、`canonical_action`、`vendor_platform`、`cli_mode`、`risk_level`、`risk_dimensions`（`object`）、`policy_decision`、`confirmation_required`、`accepted_state`、`execution_status`、`started_at`、`finished_at`、`created_at` |
| `total` | `integer` | 总事件数 |
| `limit` | `integer` | 本次分页上限 |
| `offset` | `integer` | 本次偏移量 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/pam/sessions/session-a1b2c3d4e5f6/command-events?limit=50&offset=0" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/pam/sessions/session-a1b2c3d4e5f6/command-events",
    params={"limit": "50", "offset": "0"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "cmd-01",
      "command_index": 1,
      "command_safe": "show running-config",
      "canonical_action": "READ_CONFIG",
      "vendor_platform": "cisco_ios",
      "risk_level": "L1",
      "risk_dimensions": {},
      "policy_decision": "ALLOW",
      "execution_status": "completed"
    }
  ],
  "total": 1,
  "limit": 50,
  "offset": 0
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Session not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Session not found` | 会话不存在或跨租户不可见 |

---

## 发起高危命令审批请求（`POST /api/pam/approvals`）

### 1. 接口描述
- **功能说明**：针对策略判定为 `CONFIRM` 的受控命令事件创建在线审批请求。
- **鉴权与权限**：需 `pam:request_approval` 权限；租户与申请人自动取自当前登录用户。
- **限额与约束**：`ttl_seconds` 默认 `900` 秒。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/approvals`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Body | 是 | `string` | 关联 PAM 会话 ID |
| `command_event_id` | Body | 是 | `string` | 关联命令事件 ID（须为 `CONFIRM` 策略） |
| `reason` | Body | 否 | `string` | 申请理由，默认 `""` |
| `ttl_seconds` | Body | 否 | `integer` | 审批有效秒数，默认 `900` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 审批单 ID |
| `tenant_id` | `string` | 租户 ID |
| `session_id` | `string` | 会话 ID |
| `command_event_id` | `string` | 命令事件 ID |
| `state` | `string` | 初始状态 `pending` |
| `expires_at` | `string` | 过期时间（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/approvals" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"session_id":"session-a1b2c3","command_event_id":"cmd-02","reason":"割接清理缓存","ttl_seconds":900}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/approvals",
    json_body={
        "session_id": "session-a1b2c3",
        "command_event_id": "cmd-02",
        "reason": "割接清理缓存",
        "ttl_seconds": 900,
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "appr-01",
  "tenant_id": "tenant-default",
  "session_id": "session-a1b2c3",
  "command_event_id": "cmd-02",
  "state": "pending",
  "expires_at": "2026-12-29T06:30:00+00:00"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "only CONFIRM commands may request approval"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `session is required` / `command event not found` / `only CONFIRM commands may request approval` | 会话缺失、命令事件不存在或该命令无需审批 |

---

## 审批高危命令请求（`POST /api/pam/approvals/{approval_id}/decision`）

### 1. 接口描述
- **功能说明**：审批通过或拒绝指定的高危命令审批请求。
- **鉴权与权限**：需 `pam:approve` 权限；校验同租户隔离与审批单状态。
- **限额与约束**：仅 `pending` 状态审批单可执行决策。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/approvals/{approval_id}/decision`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `approval_id` | Path | 是 | `string` | 审批单 ID |
| `approved` | Body | 是 | `boolean` | `true` 通过，`false` 拒绝 |
| `mfa_verified` | Body | 否 | `boolean` | 审批人是否完成 MFA 校验，默认 `false` |
| `decision_note` | Body | 否 | `string` | 审批备注，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 审批单 ID |
| `state` | `string` | 终态（`approved` / `rejected`） |
| `approver_id` | `string` | 审批人标识 |
| `mfa_verified` | `boolean` | MFA 校验标志 |
| `command_event_id` | `string` | 关联命令事件 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/approvals/appr-01/decision" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"approved":true,"mfa_verified":true,"decision_note":"变更窗口内允许执行"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/approvals/appr-01/decision",
    json_body={"approved": True, "mfa_verified": True, "decision_note": "变更窗口内允许执行"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "appr-01",
  "state": "approved",
  "approver_id": "sec_bob",
  "mfa_verified": true,
  "command_event_id": "cmd-02"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "approval request is no longer pending"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `approval request not found` / `approval request is not bound to its command event` / `approval request is no longer pending` | 审批单不存在、绑定异常或已结束 |

---

## 创建 PAM 变更事务（`POST /api/pam/change-transactions`）

### 1. 接口描述
- **功能说明**：在 PAM 审计链路中登记一次设备配置变更事务，绑定会话、工单、差异与回滚计划。
- **鉴权与权限**：需 `pam:create_change` 权限。
- **限额与约束**：`risk_level` 默认 `L3`，`target_type` 默认 `device`，`commit_model` 默认 `direct`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/change-transactions`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Body | 否 | `string \| null` | 关联 PAM 会话 ID |
| `device_id` | Body | 否 | `string \| null` | 目标设备 ID |
| `ticket_id` | Body | 否 | `string \| null` | 关联变更单/工单 ID |
| `risk_level` | Body | 否 | `string` | 风险级别，默认 `L3` |
| `diff` | Body | 否 | `object` | 配置差异结构，默认 `{}` |
| `rollback_plan` | Body | 否 | `object` | 回滚方案结构，默认 `{}` |
| `target_type` | Body | 否 | `string` | 目标类型，默认 `device` |
| `target_name` | Body | 否 | `string` | 目标名称，默认 `""` |
| `config_diff_id` | Body | 否 | `string \| null` | 关联配置差异记录 ID |
| `commit_model` | Body | 否 | `string` | 提交模型，默认 `direct` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：返回创建的变更事务对象（含 `id`、`tenant_id`、`state`、`risk_level`、`created_at` 等字段）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/change-transactions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"session_id":"session-a1b2c3","device_id":"dev-01","risk_level":"L3","target_name":"sh-dc1-core-sw01","rollback_plan":{"steps":["undo acl 3001"]}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/change-transactions",
    json_body={
        "session_id": "session-a1b2c3",
        "device_id": "dev-01",
        "risk_level": "L3",
        "target_name": "sh-dc1-core-sw01",
        "rollback_plan": {"steps": ["undo acl 3001"]},
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "chg-tx-01",
  "tenant_id": "tenant-default",
  "session_id": "session-a1b2c3",
  "device_id": "dev-01",
  "risk_level": "L3",
  "state": "created"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "Invalid change transaction parameters"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | 业务校验失败文本 | 变更事务参数或状态校验不通过 |

---

## 记录 PAM 会话干预操作（`POST /api/pam/sessions/{session_id}/interventions`）

### 1. 接口描述
- **功能说明**：对运行中的 PAM 会话记录安全干预动作（如告警、只读冻结、强制断连等审计记录）。
- **鉴权与权限**：需 `pam:intervene` 权限。
- **限额与约束**：`action` 须为服务层支持的干预动作枚举，非法动作返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/sessions/{session_id}/interventions`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Path | 是 | `string` | PAM 会话 ID |
| `action` | Body | 是 | `string` | 干预动作代码 |
| `reason` | Body | 否 | `string` | 干预原因说明，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：返回干预审计记录对象（含 `id`、`session_id`、`action`、`actor_id`、`created_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/sessions/session-a1b2c3/interventions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"action":"terminate","reason":"检测到异常批量删配置"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/sessions/session-a1b2c3/interventions",
    json_body={"action": "terminate", "reason": "检测到异常批量删配置"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "intv-01",
  "session_id": "session-a1b2c3",
  "action": "terminate",
  "actor_id": "sec_bob"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "unsupported intervention"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `unsupported intervention` | 不支持的干预动作或会话无效 |

---

## 创建即时特权授权（JIT Grant）（`POST /api/pam/jit-grants`）

### 1. 接口描述
- **功能说明**：创建限时即时特权授权（JIT Grant）或应急破窗（Break-Glass）授权。
- **鉴权与权限**：需 `pam:create_change` 权限；仅 `Administrator` 可为他人指定 `subject_user_id`，其他角色强制绑定为当前用户本人。
- **限额与约束**：时间窗须在允许范围内；`break_glass=true` 时必须满足 `mfa_verified=true` 且填写应急 `reason`；同一动作不能同时出现在 `allowed_actions` 与 `denied_actions`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/jit-grants`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `subject_user_id` | Body | 否 | `string` | 被授权主体用户（仅管理员可指定他人，默认当前用户） |
| `scope` | Body | 否 | `object` | 授权范围约束（如站点/设备列表），默认 `{}` |
| `allowed_actions` | Body | 否 | `string[]` | 允许执行的动作列表，默认 `[]` |
| `denied_actions` | Body | 否 | `string[]` | 显式拒绝的动作列表，默认 `[]` |
| `reason` | Body | 否 | `string` | 授权原因（破窗时必选），默认 `""` |
| `starts_at` | Body | 否 | `string \| null` | 生效时间（ISO-8601 UTC） |
| `ends_at` | Body | 否 | `string \| null` | 过期时间（ISO-8601 UTC） |
| `break_glass` | Body | 否 | `boolean` | 是否应急破窗授权，默认 `false` |
| `mfa_verified` | Body | 否 | `boolean` | 是否已通过 MFA 校验，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：返回新建的 JIT 授权对象（含 `id`、`tenant_id`、`subject_user_id`、`state`、`starts_at`、`ends_at`、`break_glass`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/jit-grants" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"scope":{"device_ids":["dev-01"]},"allowed_actions":["READ_CONFIG","INTERFACE_ADMIN"],"reason":"故障排障","break_glass":false,"mfa_verified":true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/jit-grants",
    json_body={
        "scope": {"device_ids": ["dev-01"]},
        "allowed_actions": ["READ_CONFIG", "INTERFACE_ADMIN"],
        "reason": "故障排障",
        "break_glass": False,
        "mfa_verified": True,
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "jit-01",
  "tenant_id": "tenant-default",
  "subject_user_id": "ops_alice",
  "state": "active",
  "break_glass": false
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "break-glass grants require MFA and an incident reason"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `JIT grant duration is outside the allowed window` / `break-glass grants require MFA and an incident reason` / `an action cannot be both allowed and denied` | 有效期越界、破窗缺少 MFA/理由或动作集合冲突 |

---

## 吊销即时特权授权（`POST /api/pam/jit-grants/{grant_id}/revoke`）

### 1. 接口描述
- **功能说明**：立即吊销处于激活状态的 JIT 特权授权。
- **鉴权与权限**：需 `pam:create_change` 权限；校验同租户归属。
- **限额与约束**：仅 `active` 状态授权可被吊销。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/jit-grants/{grant_id}/revoke`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `grant_id` | Path | 是 | `string` | JIT 授权 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | JIT 授权 ID |
| `tenant_id` | `string` | 租户 ID |
| `state` | `string` | 固定为 `revoked` |
| `revoked_by` | `string` | 吊销操作人 |
| `revoked_at` | `string` | 吊销时间（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/jit-grants/jit-01/revoke" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/pam/jit-grants/jit-01/revoke")
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "jit-01",
  "tenant_id": "tenant-default",
  "state": "revoked",
  "revoked_by": "ops_alice",
  "revoked_at": "2026-12-29T06:20:00+00:00"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "JIT grant not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `JIT grant not found` / `JIT grant is not active` / `JIT grant is no longer active` | 授权不存在或已失效/吊销 |

---

## 校验即时特权授权动作（`POST /api/pam/jit-grants/{grant_id}/check`）

### 1. 接口描述
- **功能说明**：校验当前用户在指定时间点是否可通过该 JIT 授权执行目标动作。
- **鉴权与权限**：需 `pam:view` 权限；主体自动取当前登录用户。
- **限额与约束**：授权不存在或未命中时正常返回 `200 OK` 与 `allowed: false`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/jit-grants/{grant_id}/check`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `grant_id` | Path | 是 | `string` | JIT 授权 ID |
| `action` | Body | 是 | `string` | 待校验的动作代码 |
| `at` | Body | 否 | `string \| null` | 校验时间点（ISO-8601 UTC，默认当前时间） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `allowed` | `boolean` | 是否允许执行 |
| `reason` | `string` | 判定原因（如 `allowed`、`action_not_granted`、`grant_not_found`） |
| `grant_id` | `string` | 授权 ID（命中时返回） |
| `scope` | `object` | 授权范围对象（命中时返回） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/jit-grants/jit-01/check" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"action":"READ_CONFIG"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/pam/jit-grants/jit-01/check", json_body={"action": "READ_CONFIG"})
print(resp)
```
- **成功响应示例**：
```json
{
  "allowed": true,
  "reason": "allowed",
  "grant_id": "jit-01",
  "scope": {"device_ids": ["dev-01"]}
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Permission denied"
}
```

### 6. 业务错误码
无特有业务错误码；校验未通过通过响应体 `allowed: false` 表达，公共错误码见 [error-codes.md](../../error-codes.md)。

---

## 事后复核应急破窗授权（`POST /api/pam/break-glass/{grant_id}/review`）

### 1. 接口描述
- **功能说明**：对已使用的应急破窗（Break-Glass）授权提交事后安全审计复核结论。
- **鉴权与权限**：需 `pam:approve` 权限；校验同租户隔离。
- **限额与约束**：仅已登记的破窗事件允许复核。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/break-glass/{grant_id}/review`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `grant_id` | Path | 是 | `string` | 破窗授权 ID |
| `accepted` | Body | 是 | `boolean` | 复核是否认可（`true` 合规 / `false` 异常） |
| `note` | Body | 否 | `string` | 复核意见，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `grant_id` | `string` | 破窗授权 ID |
| `tenant_id` | `string` | 租户 ID |
| `post_review_state` | `string` | 事后复核状态 |
| `reviewed_by` | `string` | 复核人 |
| `reviewed_at` | `string` | 复核时间（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/break-glass/jit-bg-01/review" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"accepted":true,"note":"P1 故障恢复已核实"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/break-glass/jit-bg-01/review",
    json_body={"accepted": True, "note": "P1 故障恢复已核实"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "grant_id": "jit-bg-01",
  "tenant_id": "tenant-default",
  "post_review_state": "accepted",
  "reviewed_by": "sec_bob",
  "reviewed_at": "2026-12-29T07:00:00+00:00"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "break-glass event not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `break-glass event not found` / `break-glass event subject binding is invalid` | 破窗事件不存在或主体绑定异常 |

---

## 记录 PAM 文件传输审计（`POST /api/pam/file-transfers`）

### 1. 接口描述
- **功能说明**：评估并记录 PAM 会话中的文件上传/下载审计事件（含敏感文件名策略与 MFA/审批标记）。
- **鉴权与权限**：需 `pam:create_change` 权限。
- **限额与约束**：`direction` 须为合法传输方向（如 `upload` / `download`），否则返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/file-transfers`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Body | 否 | `string \| null` | 关联 PAM 会话 ID |
| `file_name` | Body | 是 | `string` | 文件名 |
| `direction` | Body | 是 | `string` | 传输方向（`upload` / `download`） |
| `content_hash` | Body | 否 | `string` | 文件内容哈希（如 SHA-256），默认 `""` |
| `size_bytes` | Body | 否 | `integer` | 文件字节数，默认 `0` |
| `approved` | Body | 否 | `boolean` | 是否已获审批，默认 `false` |
| `mfa_verified` | Body | 否 | `boolean` | 是否已通过 MFA，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：返回文件传输策略评估与审计记录对象（含 `file_name_safe`、`direction`、`policy_decision`、`sensitive` 等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/file-transfers" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"session_id":"session-a1b2c3","file_name":"patch.bin","direction":"upload","size_bytes":20480,"approved":true,"mfa_verified":true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/file-transfers",
    json_body={
        "session_id": "session-a1b2c3",
        "file_name": "patch.bin",
        "direction": "upload",
        "size_bytes": 20480,
        "approved": True,
        "mfa_verified": True,
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "ft-01",
  "file_name_safe": "patch.bin",
  "direction": "upload",
  "policy_decision": "ALLOW",
  "sensitive": false
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "unsupported file transfer direction"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `unsupported file transfer direction` | 传输方向非法 |

---

## 创建 PAM 批量受控作业（`POST /api/pam/batch-operations`）

### 1. 接口描述
- **功能说明**：登记受控批量操作并计算综合批量风险评分（基于命令风险分、目标数、资产重要性、拓扑影响与并发度）。
- **鉴权与权限**：需 `pam:create_change` 权限。
- **限额与约束**：`command_risk_score` 默认 `70`，`concurrency` 默认 `1`，`canary_count` 默认 `1`，`failure_threshold` 默认 `0.1`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/batch-operations`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `target_ids` | Body | 是 | `string[]` | 目标设备/资产 ID 列表 |
| `command_risk_score` | Body | 否 | `integer` | 命令基础风险分，默认 `70` |
| `asset_criticality` | Body | 否 | `string` | 资产重要级别，默认 `normal` |
| `topology_impact` | Body | 否 | `integer` | 拓扑影响度分值，默认 `0` |
| `concurrency` | Body | 否 | `integer` | 并发执行数，默认 `1` |
| `canary_count` | Body | 否 | `integer` | 灰度探测节点数，默认 `1` |
| `failure_threshold` | Body | 否 | `number` | 熔断失败率阈值，默认 `0.1` |
| `change_transaction_id` | Body | 否 | `string \| null` | 关联变更事务 ID |
| `scheduled_at` | Body | 否 | `string \| null` | 计划执行时间（ISO-8601 UTC） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：返回批量作业对象（含 `id`、`risk_score`、`risk_level`、`state`、`target_count`、`canary_count`、`failure_threshold`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/batch-operations" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"target_ids":["dev-01","dev-02"],"command_risk_score":50,"concurrency":1,"canary_count":1,"failure_threshold":0.1}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/batch-operations",
    json_body={
        "target_ids": ["dev-01", "dev-02"],
        "command_risk_score": 50,
        "concurrency": 1,
        "canary_count": 1,
        "failure_threshold": 0.1,
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "batch-01",
  "risk_score": 58,
  "risk_level": "L2",
  "state": "planned",
  "target_count": 2
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "target_ids must not be empty"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | 数值/参数校验失败文本 | `target_ids` 为空或数值参数类型/范围非法 |

---

## 上报 PAM 批量作业进度（`POST /api/pam/batch-operations/{operation_id}/progress`）

### 1. 接口描述
- **功能说明**：更新指定批量作业的已完成与失败计数，并在触发失败率阈值时自动标记熔断/暂停状态。
- **鉴权与权限**：需 `pam:create_change` 权限；校验租户隔离。
- **限额与约束**：`completed_count` 与 `failed_count` 须为非负整数。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/batch-operations/{operation_id}/progress`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `operation_id` | Path | 是 | `string` | 批量作业 ID |
| `completed_count` | Body | 否 | `integer` | 已完成数量，默认 `0` |
| `failed_count` | Body | 否 | `integer` | 失败数量，默认 `0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：返回更新后的批量作业状态对象（含 `id`、`completed_count`、`failed_count`、`state`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/batch-operations/batch-01/progress" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"completed_count":2,"failed_count":0}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/batch-operations/batch-01/progress",
    json_body={"completed_count": 2, "failed_count": 0},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "batch-01",
  "completed_count": 2,
  "failed_count": 0,
  "state": "completed"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "batch operation not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `batch operation not found` / 计数非法文本 | 批量作业不存在或计数参数非法 |

---

## 创建 PAM 延迟执行动作（`POST /api/pam/deferred-actions`）

### 1. 接口描述
- **功能说明**：预约一个未来时间点执行的受控动作；禁止延迟执行凭据类或破坏性动作。
- **鉴权与权限**：需 `pam:create_change` 权限。
- **限额与约束**：`execute_at` 必须晚于当前 UTC 时间。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/deferred-actions`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Body | 否 | `string \| null` | 关联会话 ID |
| `command_event_id` | Body | 否 | `string \| null` | 关联命令事件 ID |
| `action_code` | Body | 是 | `string` | 动作代码 |
| `execute_at` | Body | 是 | `string` | 计划执行时间（未来 ISO-8601 UTC） |
| `risk_level` | Body | 否 | `string` | 风险级别，默认 `L3` |
| `reason` | Body | 否 | `string` | 预约原因，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：返回延迟动作对象（含 `id`、`action_code`、`execute_at`、`state`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/deferred-actions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"session_id":"session-a1b2c3","action_code":"CONFIG_SAVE","execute_at":"2026-12-30T02:00:00Z","reason":"变更窗口保存配置"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/deferred-actions",
    json_body={
        "session_id": "session-a1b2c3",
        "action_code": "CONFIG_SAVE",
        "execute_at": "2026-12-30T02:00:00Z",
        "reason": "变更窗口保存配置",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "def-01",
  "action_code": "CONFIG_SAVE",
  "execute_at": "2026-12-30T02:00:00+00:00",
  "state": "scheduled"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "credential and destructive actions cannot be deferred"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `deferred action must be scheduled in the future` / `credential and destructive actions cannot be deferred` | 计划时间非未来时间或动作不允许延迟执行 |

---

## 检测 PAM 行为异常风险（`POST /api/pam/behavior-risk`）

### 1. 接口描述
- **功能说明**：根据会话或用户行为指标计算行为风险评分并输出异常标签。
- **鉴权与权限**：需 `pam:view` 权限。
- **限额与约束**：`metrics` 为指标键值对象。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/behavior-risk`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Body | 否 | `string \| null` | 关联 PAM 会话 ID |
| `metrics` | Body | 否 | `object` | 行为指标对象（如命令速率、异常时间段、敏感操作次数），默认 `{}` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：返回风险评估结果对象（含风险分、风险等级与触发信号列表）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/behavior-risk" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"session_id":"session-a1b2c3","metrics":{"commands_per_minute":45,"off_hours":true}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/behavior-risk",
    json_body={
        "session_id": "session-a1b2c3",
        "metrics": {"commands_per_minute": 45, "off_hours": True},
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "session_id": "session-a1b2c3",
  "risk_score": 65,
  "risk_level": "L3",
  "signals": ["off_hours", "high_command_rate"]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Permission denied"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码见 [error-codes.md](../../error-codes.md)。

---

## 对账 TACACS+ 外部审计事件（`POST /api/pam/tacacs/reconcile`）

### 1. 接口描述
- **功能说明**：将 Nexora PAM 内部记录的操作动作与外部 TACACS+ 会计/授权事件进行一致性对账。
- **鉴权与权限**：需 `pam:view` 权限。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/tacacs/reconcile`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Body | 否 | `string \| null` | PAM 会话 ID |
| `command_event_id` | Body | 否 | `string \| null` | 命令事件 ID |
| `nexora_action` | Body | 否 | `string` | Nexora 侧规范化动作，默认 `""` |
| `external_action` | Body | 否 | `string` | TACACS+ 侧外部记录动作，默认 `""` |
| `metadata` | Body | 否 | `object` | 外部事件附加元数据，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：返回对账结果对象（含 `matched` / 对账状态与差异明细）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/tacacs/reconcile" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"session_id":"session-a1b2c3","nexora_action":"READ_CONFIG","external_action":"READ_CONFIG","metadata":{"tacacs_server":"198.51.100.50"}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/tacacs/reconcile",
    json_body={
        "session_id": "session-a1b2c3",
        "nexora_action": "READ_CONFIG",
        "external_action": "READ_CONFIG",
        "metadata": {"tacacs_server": "198.51.100.50"},
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "rec-01",
  "session_id": "session-a1b2c3",
  "reconcile_state": "matched"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Permission denied"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码见 [error-codes.md](../../error-codes.md)。

---

## 创建 PAM 回滚检查点（`POST /api/pam/rollback-checkpoints`）

### 1. 接口描述
- **功能说明**：为变更事务创建变更前/变更后配置回滚检查点并关联快照。
- **鉴权与权限**：需 `pam:create_change` 权限。
- **限额与约束**：`checkpoint_type` 默认 `pre_change`，不支持的类型返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/rollback-checkpoints`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `change_transaction_id` | Body | 是 | `string` | 关联变更事务 ID |
| `device_id` | Body | 否 | `string \| null` | 目标设备 ID |
| `checkpoint_type` | Body | 否 | `string` | 检查点类型，默认 `pre_change` |
| `snapshot_id` | Body | 否 | `string \| null` | 关联配置快照 ID |
| `details` | Body | 否 | `object` | 检查点附加信息，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：返回新建的回滚检查点对象（含 `id`、`change_transaction_id`、`checkpoint_type`、`snapshot_id`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/rollback-checkpoints" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"change_transaction_id":"chg-tx-01","device_id":"dev-01","checkpoint_type":"pre_change","snapshot_id":"snap-101"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/rollback-checkpoints",
    json_body={
        "change_transaction_id": "chg-tx-01",
        "device_id": "dev-01",
        "checkpoint_type": "pre_change",
        "snapshot_id": "snap-101",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "ckpt-01",
  "change_transaction_id": "chg-tx-01",
  "checkpoint_type": "pre_change",
  "snapshot_id": "snap-101"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "unsupported checkpoint type"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `unsupported checkpoint type` | 不支持的检查点类型或变更事务无效 |

---

## 验证 PAM 回滚检查点健康状态（`POST /api/pam/rollback-checkpoints/{checkpoint_id}/verify`）

### 1. 接口描述
- **功能说明**：登记回滚检查点的变更后健康验证结果，驱动回滚状态机判定。
- **鉴权与权限**：需 `pam:create_change` 权限；校验同租户隔离。
- **限额与约束**：`health_state` 须为受支持的健康枚举值（默认 `UNKNOWN`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/rollback-checkpoints/{checkpoint_id}/verify`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `checkpoint_id` | Path | 是 | `string` | 回滚检查点 ID |
| `health_state` | Body | 否 | `string` | 健康状态枚举，默认 `UNKNOWN` |
| `passed` | Body | 是 | `boolean` | 验证是否通过 |
| `details` | Body | 否 | `object` | 验证明细对象，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 检查点 ID |
| `tenant_id` | `string` | 租户 ID |
| `health_state` | `string` | 归一化健康状态 |
| `verification_state` | `string` | 验证结果状态 |
| `rollback_state` | `string` | 回滚判定状态 |
| `rollback_execution` | `string` | 回滚执行状态 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/rollback-checkpoints/ckpt-01/verify" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"health_state":"HEALTHY","passed":true,"details":{"bgp_peers":"up"}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/rollback-checkpoints/ckpt-01/verify",
    json_body={"health_state": "HEALTHY", "passed": True, "details": {"bgp_peers": "up"}},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "ckpt-01",
  "tenant_id": "tenant-default",
  "health_state": "HEALTHY",
  "verification_state": "passed",
  "rollback_state": "not_required",
  "rollback_execution": "not_started"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "rollback checkpoint not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `unsupported health state` / `rollback checkpoint not found` / `rollback checkpoint binding changed` | 健康状态非法、检查点不存在或绑定关系变化 |

---

## 生成 PAM 会话审计摘要（`POST /api/pam/sessions/{session_id}/summary`）

### 1. 接口描述
- **功能说明**：聚合指定会话的命令事件、风险分布与关键操作，生成并持久化会话审计摘要。
- **鉴权与权限**：需 `pam:view` 权限；校验同租户隔离。
- **限额与约束**：无请求体。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/sessions/{session_id}/summary`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Path | 是 | `string` | PAM 会话 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：返回含 `id`、`tenant_id` 及统计摘要字段（如命令总数、风险等级分布、摘要文本）的对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/sessions/session-a1b2c3/summary" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/pam/sessions/session-a1b2c3/summary")
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "sum-01",
  "tenant_id": "tenant-default",
  "session_id": "session-a1b2c3",
  "command_count": 12,
  "highest_risk_level": "L1"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "session not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `session not found` 等校验文本 | 会话不存在或无法生成摘要 |

---

## 查询命令事件风险解释（`GET /api/pam/command-events/{command_event_id}/risk-explanation`）

### 1. 接口描述
- **功能说明**：返回指定命令事件的风险分级、策略判定、是否需确认以及触发该判定的可解释原因列表。
- **鉴权与权限**：需 `pam:view` 权限；校验租户隔离。
- **限额与约束**：命令事件不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/pam/command-events/{command_event_id}/risk-explanation`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `command_event_id` | Path | 是 | `string` | 命令事件 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `command_event_id` | `string` | 命令事件 ID |
| `tenant_id` | `string` | 租户 ID |
| `risk_level` | `string` | 风险级别（如 `L1`–`L4`） |
| `policy_decision` | `string` | 策略结果（`ALLOW` / `CONFIRM` / `BLOCK`） |
| `confirmation_required` | `boolean` | 是否要求确认 |
| `reasons` | `string[]` | 风险触发原因代码列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/pam/command-events/cmd-02/risk-explanation" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/pam/command-events/cmd-02/risk-explanation")
print(resp)
```
- **成功响应示例**：
```json
{
  "command_event_id": "cmd-02",
  "tenant_id": "tenant-default",
  "risk_level": "L3",
  "policy_decision": "CONFIRM",
  "confirmation_required": true,
  "reasons": ["destructive_command_pattern"]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "command event not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `command event not found` | 命令事件不存在或不在当前租户范围内 |

---

## 投递 PAM 外部审计事件队列（`POST /api/pam/external-events`）

### 1. 接口描述
- **功能说明**：将脱敏后的 PAM 审计事件入队，用于向外部 SIEM/Webhook/JSON 消费端异步投递。
- **鉴权与权限**：需 `pam:view` 权限。
- **限额与约束**：`destination_type` 默认 `json`，不支持的目标类型返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/external-events`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Body | 否 | `string \| null` | 关联 PAM 会话 ID |
| `event_type` | Body | 否 | `string` | 事件类型，默认 `pam.audit` |
| `destination_type` | Body | 否 | `string` | 目标格式/通道类型，默认 `json` |
| `payload` | Body | 否 | `object` | 附加负载对象，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 队列事件 ID |
| `tenant_id` | `string` | 租户 ID |
| `session_id` | `string \| null` | 关联会话 ID |
| `destination_type` | `string` | 目标通道类型 |
| `state` | `string` | 固定为 `queued` |
| `metadata_keys` | `string[]` | 脱敏后保留的载荷键名列表 |
| `created_at` | `string` | 入队时间（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/external-events" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"session_id":"session-a1b2c3","event_type":"pam.audit","destination_type":"json","payload":{"severity":"warning"}}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/external-events",
    json_body={
        "session_id": "session-a1b2c3",
        "event_type": "pam.audit",
        "destination_type": "json",
        "payload": {"severity": "warning"},
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "ext-01",
  "tenant_id": "tenant-default",
  "session_id": "session-a1b2c3",
  "destination_type": "json",
  "state": "queued",
  "metadata_keys": ["severity"],
  "created_at": "2026-12-29T06:25:00+00:00"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "unsupported external event destination"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `unsupported external event destination` | 不支持的外部目标通道类型 |

---

## 提交 PAM 访问申请单（`POST /api/pam/access-request`）

### 1. 接口描述
- **功能说明**：为指定物理资产提交 PAM 访问申请；`normal` 级别自动批准，`admin` 级别进入 `pending` 待审批状态，初始有效期 `5` 分钟。
- **鉴权与权限**：需 `pam:request_approval` 权限；申请人自动取当前用户。
- **限额与约束**：`access_level` 仅允许 `normal` 或 `admin`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/access-request`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Body | 是 | `string` | 目标物理资产 ID |
| `access_level` | Body | 否 | `string` | `normal`（默认）或 `admin` |
| `reason` | Body | 否 | `string` | 申请理由，默认 `""` |
| `requester_username` | Body | 否 | `string` | 兼容字段（实际以登录用户为准） |
| `requester_user_id` | Body | 否 | `string` | 兼容字段（实际以登录用户为准） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `request_id` | `string` | 申请单 ID（`pam-req-...`） |
| `access_level` | `string` | 申请访问级别 |
| `status` | `string` | `approved`（普通）或 `pending`（特权） |
| `expires_at` | `string` | 申请单过期时间（ISO-8601 UTC） |
| `asset` | `object` | 资产摘要：`id`、`hostname`、`management_ip` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/access-request" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"asset_id":"ast_01","access_level":"admin","reason":"紧急修改核心路由策略"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/access-request",
    json_body={"asset_id": "ast_01", "access_level": "admin", "reason": "紧急修改核心路由策略"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "request_id": "pam-req-1a2b3c4d5e6f",
  "access_level": "admin",
  "status": "pending",
  "expires_at": "2026-12-29T06:15:00+00:00",
  "asset": {"id": "ast_01", "hostname": "sh-dc1-core-sw01", "management_ip": "198.51.100.11"}
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Asset not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `Invalid access_level` | `access_level` 非法 |
| `404` | `Asset not found` | 目标资产不存在 |

---

## 查询 PAM 访问申请列表（`GET /api/pam/access-requests`）

### 1. 接口描述
- **功能说明**：按状态与申请人倒序查询 PAM 访问申请单列表。
- **鉴权与权限**：需 `pam:view` 权限；非 `Administrator` 角色仅允许查看本人提交的申请。
- **限额与约束**：`limit` 默认 `50`，服务端裁剪至闭区间 `1..200`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/pam/access-requests`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `status` | Query | 否 | `string` | 状态过滤（如 `pending`、`approved`、`rejected`） |
| `requester_username` | Query | 否 | `string` | 发起用户名（非管理员仅可查本人） |
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `50`，范围 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 访问申请单记录数组 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/pam/access-requests?status=pending&limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/pam/access-requests", params={"status": "pending", "limit": "20"})
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "pam-req-1a2b3c4d5e6f",
      "asset_id": "ast_01",
      "requester_username": "ops_alice",
      "access_level": "admin",
      "status": "pending"
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "PAM_REQUESTER_SCOPE_DENIED",
    "message": "Only administrators can query another requester"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `PAM_REQUESTER_SCOPE_DENIED` | 非管理员试图查询他人的访问申请 |

---

## 批准 PAM 访问申请单（`POST /api/pam/access-requests/{request_id}/approve`）

### 1. 接口描述
- **功能说明**：审批通过处于 `pending` 状态的访问申请单并刷新有效截止时间；强制禁止自审批。
- **鉴权与权限**：需 `pam:approve` 权限；若审批人与申请人相同则返回 `403`。
- **限额与约束**：`ttl_minutes` 默认 `5`，服务端限制在 `1..30` 分钟；已终态的申请单幂等返回当前状态。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/access-requests/{request_id}/approve`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `request_id` | Path | 是 | `string` | 访问申请单 ID |
| `reviewer_username` | Body | 否 | `string` | 兼容字段（实际以登录用户为准） |
| `comment` | Body | 否 | `string` | 审批意见，默认 `""` |
| `ttl_minutes` | Body | 否 | `integer` | 批准后的有效分钟数，默认 `5`，范围 `1..30` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定为 `true` |
| `status` | `string` | 审批后状态（`approved` 或原终态） |
| `request_id` | `string` | 申请单 ID |
| `expires_at` | `string` | 新的过期时间（ISO-8601 UTC） |
| `message` | `string` | 已终态时返回 `"Already finalized"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/access-requests/pam-req-1a2b3c4d5e6f/approve" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"comment":"同意 10 分钟临时特权","ttl_minutes":10}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/access-requests/pam-req-1a2b3c4d5e6f/approve",
    json_body={"comment": "同意 10 分钟临时特权", "ttl_minutes": 10},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "status": "approved",
  "request_id": "pam-req-1a2b3c4d5e6f",
  "expires_at": "2026-12-29T06:25:00+00:00"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Cannot approve your own access request"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `Cannot approve your own access request` | 禁止申请人审批自己的申请单 |
| `404` | `Request not found` | 申请单不存在 |

---

## 拒绝 PAM 访问申请单（`POST /api/pam/access-requests/{request_id}/reject`）

### 1. 接口描述
- **功能说明**：拒绝处于 `pending` 状态的访问申请单；若申请单已终态则幂等返回原状态。
- **鉴权与权限**：需 `pam:approve` 权限。
- **限额与约束**：使用行锁（`FOR UPDATE`）防止并发重复审批。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/access-requests/{request_id}/reject`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `request_id` | Path | 是 | `string` | 访问申请单 ID |
| `reviewer_username` | Body | 否 | `string` | 兼容字段（实际以登录用户为准） |
| `comment` | Body | 否 | `string` | 拒绝理由，默认 `""` |
| `ttl_minutes` | Body | 否 | `integer` | 忽略字段，默认 `5` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定为 `true` |
| `status` | `string` | `rejected` 或原终态 |
| `request_id` | `string` | 申请单 ID |
| `message` | `string` | 已终态时返回 `"Already finalized"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/access-requests/pam-req-1a2b3c4d5e6f/reject" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"comment":"缺少关联变更单号"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/access-requests/pam-req-1a2b3c4d5e6f/reject",
    json_body={"comment": "缺少关联变更单号"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "status": "rejected",
  "request_id": "pam-req-1a2b3c4d5e6f"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Request not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Request not found` | 申请单不存在 |

---

## 发送飞书 MFA 审批验证码（`POST /api/pam/mfa/request`）

### 1. 接口描述
- **功能说明**：生成 6 位随机动态验证码与 2 位索引号（有效期 `300` 秒），通过飞书 Webhook 推送给指定审批人（优先取审批人个人配置，回退至全局飞书配置）。
- **鉴权与权限**：受平台全局登录态中间件保护（`Authorization: Bearer <jwt_token>`）。
- **限额与约束**：同一 `username` 发送冷却时间为 `60` 秒；业务失败以 `200 OK` 返回 `{"success": false, "error": "..."}`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/mfa/request`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `username` | Body | 否 | `string` | 申请访问的用户名，默认 `Admin` |
| `approver_id` | Body | 是 | `string` | 审批人用户 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否推送成功 |
| `index` | `string` | 2 位数字验证码索引号（成功时返回） |
| `message` | `string` | 推送成功说明 |
| `error` | `string` | 失败原因（仅 `success=false` 时返回） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/mfa/request" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"username":"ops_alice","approver_id":"usr-approver-01"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/mfa/request",
    json_body={"username": "ops_alice", "approver_id": "usr-approver-01"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "index": "07",
  "message": "验证码 [索引 #07] 已成功发送至审批人 sec_bob 的飞书"
}
```
- **失败响应示例（200 业务失败）**：
```json
{
  "success": false,
  "error": "请先选择审批人"
}
```

### 6. 业务错误码
本接口业务校验失败通过 `200 OK` + `success: false` 返回（缺少审批人、60 秒频控、缺少飞书 Webhook 或推送失败）；公共鉴权错误见 [error-codes.md](../../error-codes.md)。

---

## 导出 PAM 会话视频（`POST /api/pam/sessions/{session_id}/export`）

### 1. 接口描述
- **功能说明**：会话录屏视频导出入口；当前版本处于维护/依赖检测状态，提示下载原始 `.cast` 文件或在服务端安装 `agg` 渲染引擎。
- **鉴权与权限**：受平台全局登录态中间件保护（`Authorization: Bearer <jwt_token>`）。
- **限额与约束**：当前恒返回 `{"success": false, "error": "..."}`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/sessions/{session_id}/export`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Path | 是 | `string` | PAM 会话 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 当前固定返回 `false` |
| `error` | `string` | 缺失 `agg` 或维护提示文案 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/sessions/session-a1b2c3/export" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/pam/sessions/session-a1b2c3/export")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": false,
  "error": "导出功能暂处于维护状态，请下载 .cast 文件使用本地播放器查看。"
}
```
- **失败响应示例（401）**：
```json
{
  "detail": "Not authenticated"
}
```

### 6. 业务错误码
无特有 HTTP 业务错误码；公共错误码见 [error-codes.md](../../error-codes.md)。

---

## 校验固定安全码与 TOTP MFA（`POST /api/pam/mfa/verify`）

### 1. 接口描述
- **功能说明**：校验指定用户的 6 位固定安全码（bcrypt 校验）与 6 位 TOTP 动态验证码（时间窗口 `±1`）。
- **鉴权与权限**：受平台全局登录态中间件保护（`Authorization: Bearer <jwt_token>`）。
- **限额与约束**：固定安全码与 MFA 码均须为 6 位数字；校验失败返回 `200 OK` 与 `{"success": false, "error": "..."}`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/mfa/verify`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `current_username` | Body | 是 | `string` | 待校验的用户名 |
| `fixed_password` | Body | 是 | `string` | 6 位数字固定安全码 |
| `mfa_code` | Body | 是 | `string` | 6 位数字 TOTP 验证码 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 校验是否通过 |
| `error` | `string` | 失败原因（仅 `success=false` 时返回） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/mfa/verify" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"current_username":"ops_alice","fixed_password":"<6_digit_pin>","mfa_code":"<6_digit_totp>"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/mfa/verify",
    json_body={
        "current_username": "ops_alice",
        "fixed_password": "<6_digit_pin>",
        "mfa_code": "<6_digit_totp>",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true
}
```
- **失败响应示例（200 校验失败）**：
```json
{
  "success": false,
  "error": "MFA 验证码错误或已过期"
}
```

### 6. 业务错误码
本接口校验失败通过 `200 OK` + `success: false` 返回（格式错误、未配置安全码/MFA、校验不通过）；公共错误码见 [error-codes.md](../../error-codes.md)。

---

## 本地终端代理 WebSocket 隧道（`WS /api/pam/ws/local-terminal`）

### 1. 接口描述
- **功能说明**：建立本地终端客户端（Local Terminal Relay）与 Nexora 平台之间的实时中继 WebSocket 连接，用于本地终端接入与审计采集。
- **鉴权与权限**：握手前执行 WebSocket 许可证准入校验（要求 `terminal_basic` 或 `pam` 有效模块），连接后由 `local_terminal_relay` 完成会话令牌握手认证。
- **限额与约束**：会话受平台活跃 WebSocket 许可证注册表实时管控，授权失效时断开。

### 2. 请求说明
- **协议与路径**：`WS /api/pam/ws/local-terminal`（生产环境使用 `wss://`）
- **请求头**：标准 WebSocket 升级头。

### 3. 输入参数
无 URL Path/Query 必选参数；中继认证令牌与终端帧通过建连后的 WebSocket 文本消息协商。

### 4. 输出参数
- **成功状态码**：`101 Switching Protocols`
- **消息流**：双向 JSON 文本消息（状态通知、终端输入/输出与心跳帧）。

### 5. 调用示例
- **请求示例**：
```text
wss://<nexora-host>/api/pam/ws/local-terminal
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
ws_url = client.ws_url("/api/pam/ws/local-terminal")
print(ws_url)
# 使用标准 WebSocket 客户端连接 ws_url 进行双向 JSON 终端帧交互
```
- **成功响应示例（服务端消息帧）**：
```json
{
  "type": "notice",
  "level": "info",
  "message": "Local terminal relay connected"
}
```
- **失败响应示例（WS 关闭帧）**：
```text
Close Code: 4403, Reason: LICENSE_DENIED
```

### 6. 业务错误码

| WS 关闭码 | Reason / 说明 | 说明 |
|---|---|---|
| `4403` | `LICENSE_DENIED` | 许可证模块未启用或已吊销 |
| `1011` | 服务端异常文本 | 许可证校验内部异常或中继故障 |

---

## PAM SSH 交互终端 WebSocket 隧道（`WS /api/pam/ws/{session_token}`）

### 1. 接口描述
- **功能说明**：消费 `POST /api/pam/sessions` 签发的一次性 `session_token`，通过 `asyncssh` 建立目标设备 PTY 交互终端，同时执行实时命令组装、风险评估、输出脱敏、`.cast` 录屏与空闲/许可证看门狗监控。
- **鉴权与权限**：握手前验证 WebSocket 许可证准入，建连后校验一次性未消费且未过期（`20` 分钟内）的 `session_token` 及实时模块授权（特权或强制 PAM 目标仅允许 `pam` 模块）。
- **限额与约束**：默认终端大小 `80x24`；空闲 `240` 秒告警、`300` 秒自动断开（`idle_timeout`）；每 `12` 秒复检许可证状态；受控 PAM 连接审计写入失败时 fail-closed 断开（`1011`）。

### 2. 请求说明
- **协议与路径**：`WS /api/pam/ws/{session_token}`（生产环境使用 `wss://`）
- **请求头**：标准 WebSocket 升级头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_token` | Path | 是 | `string` | `POST /api/pam/sessions` 返回的一次性会话令牌 |

> **客户端上行 JSON 帧**：
> - 终端输入：`{"type": "input", "data": "<utf8_text>"}`
> - 窗口调整：`{"type": "resize", "cols": 120, "rows": 40}`

### 4. 输出参数
- **成功状态码**：`101 Switching Protocols`
- **服务端下行 JSON 帧**：
  - 终端输出（已脱敏）：`{"type": "output", "data": "<ansi_text>"}`
  - 系统提示：`{"type": "notice", "level": "warning|error", "message": "...", "code": "LICENSE_REVOKED"}`
  - 错误帧：`{"type": "error", "code": "...", "message": "..."}`

### 5. 调用示例
- **请求示例**：
```text
wss://<nexora-host>/api/pam/ws/pam-sess-example-token
-> {"type": "input", "data": "display version\r"}
-> {"type": "resize", "cols": 120, "rows": 36}
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
ws_url = client.ws_url("/api/pam/ws/pam-sess-example-token")
print(ws_url)
# 使用标准 WebSocket 客户端连接 ws_url 进行双向 JSON 终端帧交互
```
- **成功响应示例（服务端消息帧）**：
```json
{
  "type": "output",
  "data": "<sh-dc1-core-sw01>display version\r\n"
}
```
- **失败响应示例（令牌无效，随后关闭码 `1008`）**：
```json
{
  "type": "error",
  "message": "Invalid or expired session token"
}
```

### 6. 业务错误码

| WS 关闭码 | Reason / Error Code | 说明 |
|---|---|---|
| `1008` | `Invalid or expired session token` | 会话令牌无效、已消费或已过期 |
| `4403` | `license_revoked` / `LICENSE_DENIED` | 许可证过期、被吊销或强制 PAM 目标缺少 `pam` 模块 |
| `1011` | `Device not found` / `Missing SSH credentials` / `ssh_connection_failed` / `audit_unavailable` | 设备不存在、缺少凭据、SSH 建连失败或受控审计服务不可用 |
| `1000` | `user_disconnect` / `idle_timeout` / `Session terminated by administrator` | 正常断开、5 分钟空闲超时或管理员强踢 |

---

## 创建 PAM Web 管理会话（`POST /api/pam/web-sessions`）

### 1. 接口描述
- **功能说明**：为已配置 Web 管理入口的物理资产签发一次性短期 `session_token`（有效期 `10` 分钟），交由本机可信工作站 Agent 换取受控浏览器访问；接口不解析也不返回任何设备凭据；支持 `request_id` 幂等重放。
- **鉴权与权限**：需有效 Bearer 会话令牌，且满足 `_authorize_pam_session_create`（角色至少 `Operator`，具备目标资产 `pam:view` 与 `asset:view` 范围权限）；当前拒绝 `access_level="admin"`（返回 `403`）。
- **限额与约束**：请求体严格模式（`extra="forbid"`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/web-sessions`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Body | 是 | `string` | 目标物理资产 ID |
| `web_profile_id` | Body | 是 | `string` | 资产关联的 Web 访问配置 ID |
| `access_level` | Body | 否 | `string` | 访问级别：`normal`（默认）或 `admin`（当前流程拒绝 `admin`） |
| `reason` | Body | 否 | `string` | 访问理由，默认 `""` |
| `request_id` | Body | 否 | `string` | 客户端幂等请求 ID，默认 `""`，最大 `160` 字符 |
| `requester_username` | Body | 否 | `string` | 兼容字段，默认 `unknown`（实际以令牌用户为准） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `session_id` | `string` | Web 会话 ID（`pam-web-...`） |
| `request_id` | `string` | 内部访问申请单 ID（`pam-web-req-...`） |
| `session_token` | `string` | 一次性 Agent 换票令牌（有效期 `10` 分钟） |
| `expires_at` | `string` | 令牌过期时间（ISO-8601 UTC） |
| `access_level` | `string` | 生效访问级别（`normal`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/web-sessions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"asset_id":"ast_01","web_profile_id":"wp-01","access_level":"normal","reason":"查看 BMC 硬件告警"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/web-sessions",
    json_body={
        "asset_id": "ast_01",
        "web_profile_id": "wp-01",
        "access_level": "normal",
        "reason": "查看 BMC 硬件告警",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "session_id": "pam-web-9f8e7d6c5b4a",
  "request_id": "pam-web-req-1a2b3c4d5e6f",
  "session_token": "pam-web-token-example",
  "expires_at": "2026-12-29T06:20:00+00:00",
  "access_level": "normal"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Asset Web profile is disabled"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `401` | `Not authenticated` | 缺少或无效的 Bearer 令牌 |
| `403` | `Privileged Web sessions require PAM PIN and MFA step-up...` / `Insufficient permissions` | 不支持特权 Web 会话或权限不足 |
| `404` | `Asset Web profile not found` | 资产或 Web 访问配置不存在 |
| `409` | `Asset Web profile is disabled` | 目标 Web 访问配置已停用 |
| `422` | `Web scheme must be http or https` / `Invalid Web port` / `Invalid Web path` / `Invalid asset management address` | Web 入口协议、端口、路径或主机非法 |

---

## 工作站 Agent 换取 Web 会话目标（`POST /api/pam/web-sessions/exchange`）

### 1. 接口描述
- **功能说明**：由本地工作站 Agent 原子消费一次性 `session_token`，换取脱敏后的 `target_url` 与后续状态/录屏回传专用的 `callback_token`（服务端仅存储其 SHA-256 哈希）。
- **鉴权与权限**：基于一次性 `session_token` 鉴权（无需用户 JWT）。
- **限额与约束**：令牌仅可消费一次（并发更新通过 `WHERE token_consumed = 0` 保证原子性），`agent_id` 截断为最大 `128` 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/web-sessions/exchange`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_token` | Body | 是 | `string` | `POST /api/pam/web-sessions` 返回的一次性令牌 |
| `agent_id` | Body | 否 | `string` | 工作站 Agent 标识，默认 `""`（最大 `128` 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `session_id` | `string` | Web 会话 ID |
| `callback_token` | `string` | Agent 回调凭据（用于后续状态上报与录屏上传） |
| `target_url` | `string` | 目标 Web 管理地址（如 `https://198.51.100.11:8443/`） |
| `display_name` | `string` | 展示名称 |
| `profile_name` | `string` | Web 配置名称 |
| `asset_type` | `string` | 资产类型 |
| `access_level` | `string` | 访问级别 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/web-sessions/exchange" \
  -H "Content-Type: application/json" \
  -d '{"session_token":"pam-web-token-example","agent_id":"ws-agent-01"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.post(
    "/api/pam/web-sessions/exchange",
    json_body={"session_token": "pam-web-token-example", "agent_id": "ws-agent-01"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "session_id": "pam-web-9f8e7d6c5b4a",
  "callback_token": "<callback_token>",
  "target_url": "https://198.51.100.11/",
  "display_name": "sh-dc1-bmc-01",
  "profile_name": "iDRAC Web",
  "asset_type": "server",
  "access_level": "normal"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Web session token already consumed"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `401` | `Invalid Web session token` / `Web session token expired` | 令牌格式异常或已过期 |
| `404` | `Web session token not found` | 令牌不存在 |
| `409` | `Web session token already consumed` / `Asset Web profile is disabled` | 令牌已被消费或关联配置已禁用 |

---

## 上报 PAM Web 会话状态与心跳（`POST /api/pam/web-sessions/{session_id}/status`）

### 1. 接口描述
- **功能说明**：由本地工作站 Agent 上报 Web 会话的激活、关闭、中断或错误状态以及录屏进度，并自动维护会话持续时长与心跳时间。
- **鉴权与权限**：基于 `callback_token`（SHA-256 恒时比对）与绑定 `agent_id` 鉴权。
- **限额与约束**：已处于 `closed` 或 `interrupted` 的会话不可重新置为 `active`（返回 `409`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/web-sessions/{session_id}/status`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Path | 是 | `string` | Web 会话 ID |
| `callback_token` | Body | 是 | `string` | 换票时返回的回调令牌 |
| `agent_id` | Body | 否 | `string` | 工作站 Agent 标识（若会话已绑定则须匹配） |
| `status` | Body | 是 | `string` | 目标状态：`active`、`closed`、`interrupted`、`error` |
| `reason` | Body | 否 | `string` | 关闭或错误原因，默认 `""`（截断至 `200` 字符） |
| `recording_status` | Body | 否 | `string` | 录屏状态标签，默认 `not_started`（截断至 `40` 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 固定为 `true` |
| `session_id` | `string` | Web 会话 ID |
| `status` | `string` | 更新后的状态 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/web-sessions/pam-web-9f8e7d6c5b4a/status" \
  -H "Content-Type: application/json" \
  -d '{"callback_token":"<callback_token>","agent_id":"ws-agent-01","status":"closed","reason":"browser_closed","recording_status":"captured"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
resp = client.post(
    "/api/pam/web-sessions/pam-web-9f8e7d6c5b4a/status",
    json_body={
        "callback_token": "<callback_token>",
        "agent_id": "ws-agent-01",
        "status": "closed",
        "reason": "browser_closed",
        "recording_status": "captured",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "session_id": "pam-web-9f8e7d6c5b4a",
  "status": "closed"
}
```
- **失败响应示例（401）**：
```json
{
  "detail": "Invalid Agent callback token"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `401` | `Invalid Agent callback token` / `Invalid Agent identity` | 回调令牌无效或 Agent ID 不匹配 |
| `404` | `Web session not found` | Web 会话不存在 |
| `409` | `Web session is already closed` | 已结束会话不可重新激活 |

---

## 上传 PAM Web 会话录屏（`POST /api/pam/web-sessions/{session_id}/recording`）

### 1. 接口描述
- **功能说明**：接收本地工作站 Agent 上传的浏览器窗口录屏文件，经本地临时暂存并计算 SHA-256 后异步/同步归档至统一存储服务（`StorageService`）。
- **鉴权与权限**：仅接受表单字段 `callback_token` 与 `agent_id` 鉴权（禁止浏览器前端直接调用）。
- **限额与约束**：仅支持 `.gif`、`.apng`、`.mp4`、`.zip` 四种扩展名；单文件上限 `50 MiB`（`52428800` 字节）；服务端忽略上传文件名以防路径穿越。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/web-sessions/{session_id}/recording`
- **请求头**：`Content-Type: multipart/form-data`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `session_id` | Path | 是 | `string` | Web 会话 ID |
| `callback_token` | Form | 是 | `string` | Agent 回调令牌 |
| `agent_id` | Form | 否 | `string` | Agent 标识，默认 `""` |
| `file` | Form | 是 | `string` | 录屏二进制文件（`multipart/form-data`，支持 `.gif`/`.apng`/`.mp4`/`.zip`，≤ `50 MiB`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `session_id` | `string` | Web 会话 ID |
| `recording_status` | `string` | 固定为 `uploaded` |
| `storage_status` | `string` | 归档状态：`READY` 或 `ERROR` |
| `size` | `integer` | 文件字节数 |
| `sha256` | `string` | 文件内容 SHA-256 十六进制摘要 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/web-sessions/pam-web-9f8e7d6c5b4a/recording" \
  -F "callback_token=<callback_token>" \
  -F "agent_id=ws-agent-01" \
  -F "file=@session.mp4"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>")
files = {
    "file": ("session.mp4", open("session.mp4", "rb")),
}
try:
    resp = client.post("/api/pam/web-sessions/pam-web-9f8e7d6c5b4a/recording", form_fields={"callback_token": "<callback_token>", "agent_id": "ws-agent-01"}, files=files)
finally:
    for _, fobj in files.values():
        fobj.close()
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "session_id": "pam-web-9f8e7d6c5b4a",
  "recording_status": "uploaded",
  "storage_status": "READY",
  "size": 1048576,
  "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
}
```
- **失败响应示例（415）**：
```json
{
  "detail": "Unsupported Web recording format"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `401` | `Invalid Agent callback token` / `Invalid Agent identity` | 回调凭据或 Agent 标识不匹配 |
| `404` | `Web session not found` | Web 会话不存在 |
| `413` | `Web recording exceeds the 50 MB limit` | 录屏文件超过 `50 MiB` 上限 |
| `415` | `Unsupported Web recording format` | 文件扩展名不在允许列表内 |
| `422` | `Invalid Web session id` | 会话 ID 含非法路径字符 |

---

## 查询资产远程桌面配置列表（`GET /api/assets/{asset_id}/remote-desktop-profiles`）

### 1. 接口描述
- **功能说明**：获取指定物理资产下的所有 RDP / VNC 远程桌面访问配置（脱敏返回，不含明文密码）。
- **鉴权与权限**：需 `asset:view` 权限；校验资产租户/站点范围，越权或不存在统一返回 `404`。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/assets/{asset_id}/remote-desktop-profiles`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 物理资产 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 远程桌面配置列表，含 `id`、`asset_id`、`protocol`（`rdp`/`vnc`）、`profile_name`、`target_host`、`enabled`、`port`、`normal_credential_id`、`admin_credential_id`、`rdp_domain`、`rdp_security_mode`、`rdp_cert_fingerprint`、`clipboard_enabled` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/assets/ast_win01/remote-desktop-profiles" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/assets/ast_win01/remote-desktop-profiles")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "rdp-prof-01",
      "asset_id": "ast_win01",
      "protocol": "rdp",
      "profile_name": "Windows RDP",
      "target_host": "198.51.100.25",
      "enabled": true,
      "port": 3389,
      "rdp_security_mode": "nla",
      "clipboard_enabled": false
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Asset not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Asset not found` | 资产不存在或不在当前用户授权范围内 |

---

## 更新或按协议保存资产远程桌面配置（`PUT /api/assets/{asset_id}/remote-desktop-profiles/{profile_key}`）

### 1. 接口描述
- **功能说明**：按配置 ID 更新已有远程桌面配置，或按协议键（`rdp`/`vnc`）幂等保存该资产对应协议的远程桌面配置，并写入 `asset.remote_desktop_profile.updated` 审计事件。
- **鉴权与权限**：需 `asset:update` 权限；校验资产更新范围。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；`port` 范围 `1..65535`；`rdp_security_mode` 枚举为 `any`、`nla`（默认）、`tls`、`rdp`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/assets/{asset_id}/remote-desktop-profiles/{profile_key}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 物理资产 ID |
| `profile_key` | Path | 是 | `string` | 协议名（`rdp` / `vnc`）或已有配置 ID |
| `profile_name` | Body | 否 | `string` | 配置名称，默认 `""`，最大 `120` 字符 |
| `target_host` | Body | 否 | `string` | 目标主机/IP（留空回退资产管理 IP），最大 `253` 字符 |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |
| `port` | Body | 否 | `integer \| null` | 端口号，`1..65535`（为空采用协议默认端口） |
| `normal_credential_id` | Body | 否 | `string \| null` | 普通访问凭据 ID，最大 `200` 字符 |
| `admin_credential_id` | Body | 否 | `string \| null` | 特权访问凭据 ID，最大 `200` 字符 |
| `rdp_domain` | Body | 否 | `string` | RDP 域名，默认 `""`，最大 `255` 字符 |
| `rdp_security_mode` | Body | 否 | `string` | RDP 安全模式：`any`、`nla`（默认）、`tls`、`rdp` |
| `rdp_cert_fingerprint` | Body | 否 | `string` | RDP 证书指纹固定值，默认 `""`，最大 `64` 字符 |
| `clipboard_enabled` | Body | 否 | `boolean` | 是否允许剪贴板，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 保存后的远程桌面配置对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/assets/ast_win01/remote-desktop-profiles/rdp" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"profile_name":"Windows RDP","target_host":"198.51.100.25","enabled":true,"port":3389,"rdp_security_mode":"nla","clipboard_enabled":false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/assets/ast_win01/remote-desktop-profiles/rdp",
    json_body={
        "profile_name": "Windows RDP",
        "target_host": "198.51.100.25",
        "enabled": True,
        "port": 3389,
        "rdp_security_mode": "nla",
        "clipboard_enabled": False,
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rdp-prof-01",
    "asset_id": "ast_win01",
    "protocol": "rdp",
    "profile_name": "Windows RDP",
    "port": 3389,
    "enabled": true,
    "rdp_security_mode": "nla"
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Remote desktop profile not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Asset not found` / `Remote desktop profile not found` | 资产或指定 `profile_key` 配置不存在 |
| `422` | `Credential reference is invalid` / `Remote desktop port must be between 1 and 65535` / `Unsupported RDP security mode` | 凭据引用不匹配、端口或 RDP 安全模式非法 |

---

## 新增资产远程桌面配置（`POST /api/assets/{asset_id}/remote-desktop-profiles`）

### 1. 接口描述
- **功能说明**：为指定物理资产新建一条独立的 RDP 或 VNC 远程桌面访问配置（支持同资产配置多入口）。
- **鉴权与权限**：需 `asset:update` 权限；校验资产更新范围。
- **限额与约束**：请求体严格模式（`extra="forbid"`），必须显式指定 `protocol`（`rdp` 或 `vnc`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/assets/{asset_id}/remote-desktop-profiles`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 物理资产 ID |
| `protocol` | Body | 是 | `string` | 协议类型：`rdp` 或 `vnc` |
| `profile_name` | Body | 否 | `string` | 配置名称，最大 `120` 字符 |
| `target_host` | Body | 否 | `string` | 目标主机/IP，最大 `253` 字符 |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |
| `port` | Body | 否 | `integer \| null` | 端口号，`1..65535` |
| `normal_credential_id` | Body | 否 | `string \| null` | 普通凭据 ID |
| `admin_credential_id` | Body | 否 | `string \| null` | 特权凭据 ID |
| `rdp_domain` | Body | 否 | `string` | RDP 域名，最大 `255` 字符 |
| `rdp_security_mode` | Body | 否 | `string` | `any`、`nla`（默认）、`tls`、`rdp` |
| `rdp_cert_fingerprint` | Body | 否 | `string` | RDP 证书指纹，最大 `64` 字符 |
| `clipboard_enabled` | Body | 否 | `boolean` | 是否启用剪贴板，默认 `false` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 新建的远程桌面配置对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/assets/ast_win01/remote-desktop-profiles" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"protocol":"vnc","profile_name":"KVM VNC","port":5901,"enabled":true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/assets/ast_win01/remote-desktop-profiles",
    json_body={"protocol": "vnc", "profile_name": "KVM VNC", "port": 5901, "enabled": True},
)
print(resp)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "vnc-prof-02",
    "asset_id": "ast_win01",
    "protocol": "vnc",
    "profile_name": "KVM VNC",
    "port": 5901,
    "enabled": true
  }
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "Credential type is not valid for remote desktop"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Asset not found` | 资产不存在或越权 |
| `422` | `Protocol must be rdp or vnc` / `Credential reference is invalid` / `Credential account role does not match access level` | 协议或凭据校验失败 |

---

## 删除资产远程桌面配置（`DELETE /api/assets/{asset_id}/remote-desktop-profiles/{profile_id}`）

### 1. 接口描述
- **功能说明**：删除指定物理资产下的单条远程桌面配置。
- **鉴权与权限**：需 `asset:update` 权限；校验资产更新范围。
- **限额与约束**：无请求体。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/assets/{asset_id}/remote-desktop-profiles/{profile_id}`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Path | 是 | `string` | 物理资产 ID |
| `profile_id` | Path | 是 | `string` | 远程桌面配置 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | `{"ok": true}` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/assets/ast_win01/remote-desktop-profiles/vnc-prof-02" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/assets/ast_win01/remote-desktop-profiles/vnc-prof-02")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {"ok": true}
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Remote desktop profile not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Asset not found` / `Remote desktop profile not found` | 资产或远程桌面配置不存在 |

---

## 批量查询远程桌面配置（`GET /api/pam/remote-desktop-profiles`）

### 1. 接口描述
- **功能说明**：按逗号分隔的 `asset_ids` 批量查询当前用户授权范围内的远程桌面配置列表。
- **鉴权与权限**：需 `asset:view` 权限；服务端按用户资源范围过滤资产。
- **限额与约束**：单次最多请求 `200` 个去重资产 ID（超过返回 `422`），`asset_ids` 参数最大 `12000` 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/pam/remote-desktop-profiles`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_ids` | Query | 否 | `string` | 逗号分隔资产 ID，默认 `""`，最大 `12000` 字符，最多 `200` 个资产 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 授权范围内的远程桌面配置数组 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/pam/remote-desktop-profiles?asset_ids=ast_win01,ast_win02" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/pam/remote-desktop-profiles", params={"asset_ids": "ast_win01,ast_win02"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {"id": "rdp-prof-01", "asset_id": "ast_win01", "protocol": "rdp", "port": 3389, "enabled": true}
  ]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "At most 200 assets may be requested"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `422` | `At most 200 assets may be requested` | 请求资产数超过 `200` 上限 |

---

## 创建 PAM 远程桌面会话（`POST /api/pam/remote-desktop-sessions`）

### 1. 接口描述
- **功能说明**：为指定物理资产的 RDP/VNC 配置签发一次性短期远程桌面票据（`session_token`），并写入受控审计日志；支持 `request_id` 幂等重放。
- **鉴权与权限**：需 `asset:view` 权限且满足 `_authorize_pam_session_create`（至少 `Operator` 角色及资产/PAM 范围权限）；强制要求 `pam` 许可证模块；`access_level="admin"` 时必须提供 `fixed_pin` 与 `mfa_code`。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；`reason` 长度 `3..1000` 字符（去空白非空）；审计写入失败时 fail-closed 返回 `503`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/pam/remote-desktop-sessions`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`、`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_id` | Body | 是 | `string` | 目标物理资产 ID（`1..200` 字符） |
| `profile_id` | Body | 否 | `string` | 远程桌面配置 ID（多配置时必选），最大 `200` 字符 |
| `protocol` | Body | 否 | `string \| null` | 协议：`rdp` 或 `vnc`（未传 `profile_id` 时必选） |
| `access_level` | Body | 否 | `string` | 访问级别：`normal`（默认）或 `admin` |
| `reason` | Body | 是 | `string` | 访问原因（`3..1000` 字符） |
| `request_id` | Body | 否 | `string` | 客户端幂等请求 ID，默认 `""`，最大 `160` 字符 |
| `fixed_pin` | Body | 否 | `string \| null` | 6 位数字固定安全码（`admin` 级别必选，最大 `16` 字符） |
| `mfa_code` | Body | 否 | `string \| null` | 6 位数字 TOTP 验证码（`admin` 级别必选，最大 `16` 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `session_id` | `string` | 远程桌面会话 ID（`pam-rdp-...` / `pam-vnc-...`） |
| `session_token` | `string` | 一次性 Guacamole WebSocket 票据 |
| `expires_at` | `string` | 票据过期时间（ISO-8601 UTC） |
| `protocol` | `string` | 生效协议（`rdp` / `vnc`） |
| `connect` | `object` | 连接信息：`{"ws_url": "/api/pam/remote-desktop-ws/<ticket>"}` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/pam/remote-desktop-sessions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"asset_id":"ast_win01","profile_id":"rdp-prof-01","access_level":"normal","reason":"排查域控服务状态"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/pam/remote-desktop-sessions",
    json_body={
        "asset_id": "ast_win01",
        "profile_id": "rdp-prof-01",
        "access_level": "normal",
        "reason": "排查域控服务状态",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "session_id": "pam-rdp-01a2b3c4d5e6",
  "session_token": "<rdp_ticket>",
  "expires_at": "2026-12-29T06:02:00+00:00",
  "protocol": "rdp",
  "connect": {
    "ws_url": "/api/pam/remote-desktop-ws/<rdp_ticket>"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Multiple remote desktop profiles match; profile_id is required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `401` | `Not authenticated` | 缺少有效用户会话 |
| `403` | `LICENSE_MODULE_DISABLED` / `Privileged remote desktop access requires MFA` | 缺少 `pam` 模块或特权访问未通过 MFA |
| `404` | `Asset not found` / `Remote desktop profile not found` | 资产或配置不存在（或协议不匹配） |
| `409` | `Remote desktop profile is disabled` / `Multiple remote desktop profiles match; profile_id is required` | 配置已禁用或同协议存在多个配置需显式传 `profile_id` |
| `422` | `A session reason is required` / `profile_id is required` / 凭据或主机非法 | 参数校验或凭据解析失败 |
| `503` | `PAM_AUDIT_UNAVAILABLE` | 审计写入失败，拒绝签发会话 |

---

## PAM 远程桌面 Guacamole WebSocket 隧道（`WS /api/pam/remote-desktop-ws/{ticket}`）

### 1. 接口描述
- **功能说明**：消费 `POST /api/pam/remote-desktop-sessions` 签发的一次性 `ticket`，建立经过 Guacamole 网关代理的加密 RDP/VNC WebSocket 隧道，并自动启用 `.guac` 录屏、租约续期与每 `12` 秒一次的实时许可证复检。
- **鉴权与权限**：握手前验证 WebSocket `pam` 许可证准入与浏览器同源/CORS `Origin` 白名单；以行锁原子消费一次性 `ticket` 并复核用户状态、资产范围、配置启用状态与 `pam` 模块授权。
- **限额与约束**：
  - 客户端必须携带子协议头 `Sec-WebSocket-Protocol: guacamole`；
  - 单帧最大 `16 MiB`（`16777216` 字节）；
  - 单会话最长持续 `8` 小时（`28800` 秒）；租约 TTL `60` 秒、每 `10` 秒续期一次。

### 2. 请求说明
- **协议与路径**：`WS /api/pam/remote-desktop-ws/{ticket}`（生产环境使用 `wss://`）
- **请求头**：
  - `Origin`（必选）：必须与当前服务同源或命中非通配的 `CORS_ORIGINS` 白名单；
  - `Sec-WebSocket-Protocol`（必选）：必须包含 `guacamole`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `ticket` | Path | 是 | `string` | 一次性远程桌面票据（`32..100` 位字母数字及 `_-`） |

### 4. 输出参数
- **成功状态码**：`101 Switching Protocols`（响应头回传 `Sec-WebSocket-Protocol: guacamole`）
- **消息流**：双向透传 Apache Guacamole 协议指令帧；错误时下发 JSON 控制帧 `{"type": "error", "status": <integer>, "message": "..."}` 后关闭连接。

### 5. 调用示例
- **请求示例**：
```text
wss://<nexora-host>/api/pam/remote-desktop-ws/<rdp_ticket>
Origin: https://<nexora-host>
Sec-WebSocket-Protocol: guacamole
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
ws_url = client.ws_url("/api/pam/remote-desktop-ws/rdp-ticket-example")
print(ws_url)
# 使用标准 WebSocket 客户端连接，并携带子协议 Sec-WebSocket-Protocol: guacamole
```
- **成功响应示例（Guacamole 指令帧）**：
```text
5.ready,36.$c0a80101-0000-0000-0000-000000000001;
4.sync,13.1735452000000;
```
- **失败响应示例（许可证吊销）**：
```json
{
  "type": "error",
  "status": 4403,
  "message": "Remote desktop license revoked; session disconnected"
}
```

### 6. 业务错误码

| WS 关闭码 | Reason / 说明 | 说明 |
|---|---|---|
| `1008` | `Invalid remote desktop session` / `Remote desktop ticket is invalid or expired` | Origin 校验失败、票据格式非法、已消费或已过期 |
| `4403` | `license_revoked` / `LICENSE_DENIED` | 缺少或吊销 `pam` 模块授权 |
| `1011` | `Remote desktop gateway could not establish the session` / `Remote desktop connection timed out` / `Remote desktop message exceeded the allowed size` | Guacamole 网关连接失败、20 秒握手超时、超 16 MiB 帧或缺少 `guacamole` 子协议 |
| `1000` | `client_disconnect` / `upstream_closed` / `maximum_duration` / `session_revoked` | 正常断开、达到 8 小时上限或管理员强踢 |
