# 凭据中心与平台/设备注册表接口（Credentials & Platform/Device Registry）

本文件覆盖 Nexora 资产与 DCIM 域中的凭据金库与双阶段密码同步（`backend/api/credentials.py`，10 个接口）以及平台驱动注册表与设备平台识别/绑定（`backend/api/platform_registry.py`：`router` 25 个接口 + `device_registry_router` 4 个接口 = 29 个接口），共 **39** 个接口，均挂载于 `/api` 前缀下。

- **公共鉴权与权限**：参见 [authentication.md](../../authentication.md)。本组接口统一采用用户 JWT 鉴权（`Authorization: Bearer <jwt_token>`）：
  - 凭据接口按 `require_role` 控制（`Operator` 或 `Administrator`）；
  - 平台注册表与设备平台绑定接口按细粒度 `require_permission("platform" | "command", action)` 控制，并结合租户与设备资源范围隔离。
- **公共响应外壳**：除文件下载接口（`GET /api/credentials/import-template`）外，成功响应遵循 `{"success": true, "data": ..., "message": "..."}`；错误响应参见 [error-codes.md](../../error-codes.md)。
- **关键安全与脱敏红线**：
  - 所有凭据敏感字段（`password`、`enable_password`、`private_key`、`snmp_community`、`snmp_auth_password`、`snmp_priv_password`）落库前均使用 AES-256-GCM 加密。
  - 列表与详情查询接口（`GET /api/credentials`、`GET /api/credentials/{cred_id}`）**永不返回明文凭据**，仅返回 `has_password`、`has_enable_password`、`has_private_key`、`has_snmp_community`、`has_snmp_auth_password`、`has_snmp_priv_password` 等布尔存在标志。
  - 仅管理员（`Administrator`）可调用 `GET /api/credentials/{cred_id}/secret` 查看明文密码或 `enable_password`，且每次查看与复制均写入高危安全审计日志（`credential.secret.view` / `credential.secret.copy`）。
  - 平台动作执行接口在日志与回溯样本落库前会对敏感关键字执行 `<redacted>` 脱敏；本文档示例中的所有密码、密钥及 SNMP 团体字均使用 `<redacted>` 占位符。

---

## 下载凭据批量导入模板（`GET /api/credentials/import-template`）

### 1. 接口描述
- **功能说明**：动态生成并下载 Excel（`.xlsx`）凭据批量导入模板（含 `SSH` 与 `SNMP` 两个工作表及下拉数据校验规则）。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：响应头携带 `Cache-Control: no-store` 与 `X-Credential-Template-Version: 2`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/credentials/import-template`
- **请求头**：无特有请求头（认证头参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：
  - `Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`
  - `Content-Disposition: attachment; filename="credential_import_template.xlsx"`
  - `Cache-Control: no-store`
  - `X-Credential-Template-Version: 2`
- **响应体**：二进制 `.xlsx` 文件流（`SSH` 表列：凭据名称、类型、用户名、账号角色、密码、Enable 密码；`SNMP` 表列：凭据名称、类型、SNMP 团体字、SNMP 服务器地址）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -D - -o credential_import_template.xlsx \
  "https://<nexora-host>/api/credentials/import-template" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.request("GET", "/api/credentials/import-template")
with open("credential_import_template.xlsx", "wb") as fp:
    fp.write(resp.raw_body)
```
- **成功响应示例**：
```text
HTTP/1.1 200 OK
Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet
Content-Disposition: attachment; filename="credential_import_template.xlsx"
Cache-Control: no-store
X-Credential-Template-Version: 2

<binary xlsx stream>
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permission"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询凭据列表（`GET /api/credentials`）

### 1. 接口描述
- **功能说明**：按 `credential_name` 排序返回凭据金库列表及脱敏后的存在性标志、推断的 `account_role`、绑定设备计数和前 5 台关联设备摘要。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：无分页参数；**永不返回明文凭据**（仅返回 `has_*` 布尔标志）；每个凭据的 `devices` 数组最多返回 `5` 条，超出时 `devices_truncated: true`（完整设备清单请调用 `GET /api/credentials/{cred_id}/devices`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/credentials`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 脱敏凭据视图列表，每项含 `id`、`credential_name`、`credential_type`、`username`、`account_role`、`account_role_label`、`created_at`、`has_password`（`boolean`）、`has_enable_password`（`boolean`）、`has_private_key`（`boolean`）、`has_snmp_community`（`boolean`）、`snmp_security_level`、`snmp_auth_protocol`、`snmp_priv_protocol`、`snmp_context_name`、`has_snmp_auth_password`（`boolean`）、`has_snmp_priv_password`（`boolean`）、`snmp_server`、`device_count`（`integer`）、`devices`（`object[]`，最多 5 条）、`devices_truncated`（`boolean`）、`enable_password_supported`（`boolean`） |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/credentials" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/credentials")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "cred-a1b2c3d4e5f6",
      "credential_name": "dc1-ssh-ops",
      "credential_type": "ssh_password",
      "username": "netops",
      "account_role": "normal",
      "account_role_label": "普通账号",
      "created_at": "2026-12-20T06:00:00+00:00",
      "has_password": true,
      "has_enable_password": false,
      "has_private_key": false,
      "has_snmp_community": false,
      "snmp_security_level": "authPriv",
      "snmp_auth_protocol": "SHA",
      "snmp_priv_protocol": "AES",
      "snmp_context_name": "",
      "has_snmp_auth_password": false,
      "has_snmp_priv_password": false,
      "snmp_server": "",
      "device_count": 12,
      "devices": [
        {
          "id": "dev-sw01",
          "hostname": "sh-core-sw01",
          "ip_address": "198.51.100.11",
          "binding_role": "normal"
        }
      ],
      "devices_truncated": true,
      "enable_password_supported": false
    }
  ],
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permission"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询单个凭据详情（`GET /api/credentials/{cred_id}`）

### 1. 接口描述
- **功能说明**：获取指定凭据的脱敏元数据详情及其全部关联设备摘要列表。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：**永不返回明文凭据**，仅返回 `has_*` 布尔标志；与列表接口不同，`devices` 返回全量关联设备引用（无 `devices_truncated` 字段）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/credentials/{cred_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `cred_id` | Path | 是 | `string` | 凭据 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 脱敏凭据详情对象（含 `has_*` 标志、`device_count`、完整 `devices` 引用数组、`enable_password_supported`、`account_role`、`account_role_label`） |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/credentials/cred-a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/credentials/cred-a1b2c3d4e5f6")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "cred-a1b2c3d4e5f6",
    "credential_name": "dc1-ssh-ops",
    "credential_type": "ssh_password",
    "username": "netops",
    "account_role": "normal",
    "account_role_label": "普通账号",
    "created_at": "2026-12-20T06:00:00+00:00",
    "has_password": true,
    "has_enable_password": false,
    "has_private_key": false,
    "has_snmp_community": false,
    "snmp_security_level": "authPriv",
    "snmp_auth_protocol": "SHA",
    "snmp_priv_protocol": "AES",
    "snmp_context_name": "",
    "has_snmp_auth_password": false,
    "has_snmp_priv_password": false,
    "snmp_server": "",
    "device_count": 1,
    "devices": [
      {
        "id": "dev-sw01",
        "hostname": "sh-core-sw01",
        "ip_address": "198.51.100.11",
        "binding_role": "normal"
      }
    ],
    "enable_password_supported": false
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Credential not found: cred-missing"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `NOT_FOUND` | 凭据不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分页查询凭据关联设备（`GET /api/credentials/{cred_id}/devices`）

### 1. 接口描述
- **功能说明**：服务端分页检索绑定至指定凭据的设备或未纳管物理资产列表，支持按主机名或 IP 模糊搜索。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：`page` 最小为 `1`（默认 `1`），`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/credentials/{cred_id}/devices`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `cred_id` | Path | 是 | `string` | 凭据 ID |
| `q` | Query | 否 | `string` | 按主机名或 IP 模糊搜索，默认 `""`，最大长度 `200` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，须 `>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.items` | `object[]` | 设备引用列表，每项含 `id`、`hostname`、`ip_address`、`binding_role`（`normal`/`admin`/`snmp`） |
| `data.total` | `integer` | 匹配总条数 |
| `data.page` | `integer` | 当前页码 |
| `data.page_size` | `integer` | 每页条数 |
| `data.total_pages` | `integer` | 总页数（至少 `1`） |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/credentials/cred-a1b2c3d4e5f6/devices?q=core&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/credentials/cred-a1b2c3d4e5f6/devices",
    params={"q": "core", "page": "1", "page_size": "20"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": "dev-sw01",
        "hostname": "sh-core-sw01",
        "ip_address": "198.51.100.11",
        "binding_role": "normal"
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 20,
    "total_pages": 1
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Credential not found: cred-missing"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `NOT_FOUND` | 凭据不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查看凭据明文密钥（`GET /api/credentials/{cred_id}/secret`）

### 1. 接口描述
- **功能说明**：仅限管理员解密并查看凭据金库中的登录密码或 Enable 密码；每次调用均同步记录高危安全审计日志（`credential.secret.view`）。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：Query 参数 `type` 仅允许 `password` 或 `enable_password`（不支持查看私钥或 SNMP 密钥）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/credentials/{cred_id}/secret`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `cred_id` | Path | 是 | `string` | 凭据 ID |
| `type` | Query | 否 | `string` | 密钥类型，默认 `"password"`，仅允许 `"password"` 或 `"enable_password"` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.secret` | `string` | 解密后的密钥内容（高敏数据，严禁落日志或缓存） |
| `data.secret_type` | `string` | 请求的密钥类型（`password` 或 `enable_password`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/credentials/cred-a1b2c3d4e5f6/secret?type=password" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/credentials/cred-a1b2c3d4e5f6/secret", params={"type": "password"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "secret": "<redacted>",
    "secret_type": "password"
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permission"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | 不支持的 `type` 值 |
| `404` | `NOT_FOUND` | 凭据不存在或对应密钥未配置 |
| `500` | `INTERNAL_ERROR` | 凭据密文解密失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 审计凭据密钥复制行为（`POST /api/credentials/{cred_id}/secret/copy`）

### 1. 接口描述
- **功能说明**：记录管理员在控制台复制已查看凭据密钥的行为，写入高危安全审计日志（`credential.secret.copy`），不返回密钥明文。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：Query 参数 `type` 仅允许 `password` 或 `enable_password`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/credentials/{cred_id}/secret/copy`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `cred_id` | Path | 是 | `string` | 凭据 ID |
| `type` | Query | 否 | `string` | 密钥类型，默认 `"password"`，仅允许 `"password"` 或 `"enable_password"` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object \| null` | 固定为 `null` |
| `message` | `string` | `"Secret copy audited"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/credentials/cred-a1b2c3d4e5f6/secret/copy?type=password" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/credentials/cred-a1b2c3d4e5f6/secret/copy",
    params={"type": "password"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": null,
  "message": "Secret copy audited"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Credential secret is not configured"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | 不支持的 `type` 值 |
| `404` | `NOT_FOUND` | 凭据不存在或对应密钥未配置 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 替换或解绑设备凭据绑定（`POST /api/credentials/{cred_id}/bindings/{device_id}`）

### 1. 接口描述
- **功能说明**：在不删除凭据本身的情况下，替换或解除某台设备（及其关联 `physical_assets` 记录）与指定凭据在 `normal`、`admin`、`snmp` 槽位上的绑定关系，并写入高危审计日志。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：
  - 若该凭据正在执行双阶段硬件密码同步（存在 `credential_password_sync_locks` 锁），返回 `409`；
  - `action="replace"` 时校验凭据类型与角色兼容性（SNMP 槽位仅可换 SNMP 凭据，SSH 槽位不可换 SNMP 凭据，`admin` 槽位不可换 `normal` 凭据，`normal` 槽位不可换 `admin` 凭据）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/credentials/{cred_id}/bindings/{device_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `cred_id` | Path | 是 | `string` | 当前绑定的源凭据 ID |
| `device_id` | Path | 是 | `string` | 目标设备 ID |
| `action` | Body | 是 | `string` | 操作动作：`"replace"` 或 `"unbind"` |
| `binding_role` | Body | 否 | `string` | 指定要操作的绑定槽位：`normal`、`admin`、`snmp`；省略时操作该凭据在该设备上命中的全部槽位 |
| `replacement_credential_id` | Body | 否 | `string` | `action="replace"` 时必填，须不同于 `cred_id` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.device_id` | `string` | 设备 ID |
| `data.action` | `string` | 执行动作（`replace` 或 `unbind`） |
| `data.binding_role` | `string` | 单个槽位名或 `"multiple"` |
| `data.binding_roles` | `string[]` | 实际变更的槽位集合 |
| `data.replacement_credential_id` | `string \| null` | 替换后的凭据 ID，解绑时为 `null` |
| `message` | `string` | `"Credential binding updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/credentials/cred-a1b2c3d4e5f6/bindings/dev-sw01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "action": "replace",
    "binding_role": "normal",
    "replacement_credential_id": "cred-998877665544"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/credentials/cred-a1b2c3d4e5f6/bindings/dev-sw01",
    json_body={
        "action": "replace",
        "binding_role": "normal",
        "replacement_credential_id": "cred-998877665544",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "device_id": "dev-sw01",
    "action": "replace",
    "binding_role": "normal",
    "binding_roles": ["normal"],
    "replacement_credential_id": "cred-998877665544"
  },
  "message": "Credential binding updated"
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "An SSH/login device binding cannot use an SNMP credential"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | `action` 非法、`binding_role` 非法或缺少有效的 `replacement_credential_id` |
| `404` | `NOT_FOUND` | 设备或替换凭据不存在 |
| `409` | `CONFLICT` | 凭据未绑定该设备/槽位、存在运行中密码同步锁或数据库外键/唯一键冲突 |
| `422` | `UNPROCESSABLE_ENTITY` | 替换凭据类型或 `account_role` 与目标绑定槽位不兼容 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建凭据（`POST /api/credentials`）

### 1. 接口描述
- **功能说明**：在凭据金库中新建 SSH/API Token/SNMP 凭据，所有敏感字段以 AES-256-GCM 加密存储，返回脱敏视图并记录审计日志（`credential.create`）。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：
  - `credential_name` 全局唯一，最大长度 `100`；
  - `snmpv2` 必须提供 `snmp_community`；
  - `snmpv3` 需合法 `snmp_security_level`（`noAuthNoPriv`/`authNoPriv`/`authPriv`），非 `noAuthNoPriv` 必传 `snmp_auth_password`，`authPriv` 必传 `snmp_priv_password`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/credentials`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `credential_name` | Body | 是 | `string` | 凭据唯一名称，最大长度 `100` |
| `credential_type` | Body | 否 | `string` | 凭据类型，默认 `"ssh_password"`，可选 `ssh_password`、`ssh_key`、`snmpv2`、`snmpv3`、`api_token` |
| `username` | Body | 否 | `string` | 登录用户名或 SNMPv3 安全名，默认 `""` |
| `account_role` | Body | 否 | `string` | 账号角色，默认 `"normal"`，可选 `normal`、`admin`、`shared`、`unbound` |
| `password` | Body | 否 | `string` | SSH 登录密码或 API Token（加密存储，响应中脱敏），默认 `""` |
| `enable_password` | Body | 否 | `string` | Enable 特权密码（加密存储，响应中脱敏），默认 `""` |
| `private_key` | Body | 否 | `string` | SSH 私钥 PEM 内容（加密存储，响应中脱敏），默认 `""` |
| `snmp_community` | Body | 否 | `string` | SNMPv2 团体字（加密存储，响应中脱敏），默认 `""` |
| `snmp_server` | Body | 否 | `string` | 可选指定 SNMP 目标地址，默认 `""` |
| `snmp_security_level` | Body | 否 | `string` | SNMPv3 安全级别，默认 `"authPriv"` |
| `snmp_auth_protocol` | Body | 否 | `string` | SNMPv3 认证协议，默认 `"SHA"` |
| `snmp_auth_password` | Body | 否 | `string` | SNMPv3 认证口令（加密存储，响应中脱敏），默认 `""` |
| `snmp_priv_protocol` | Body | 否 | `string` | SNMPv3 加密协议，默认 `"AES"` |
| `snmp_priv_password` | Body | 否 | `string` | SNMPv3 加密口令（加密存储，响应中脱敏），默认 `""` |
| `snmp_context_name` | Body | 否 | `string` | SNMPv3 上下文名称，默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 新建凭据的脱敏视图（仅含 `has_*` 布尔标志，绝不含明文密钥） |
| `message` | `string` | `"Credential created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/credentials" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "credential_name": "dc1-ssh-ops",
    "credential_type": "ssh_password",
    "username": "netops",
    "account_role": "normal",
    "password": "<redacted>"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/credentials",
    json_body={
        "credential_name": "dc1-ssh-ops",
        "credential_type": "ssh_password",
        "username": "netops",
        "account_role": "normal",
        "password": "<redacted>",
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "cred-a1b2c3d4e5f6",
    "credential_name": "dc1-ssh-ops",
    "credential_type": "ssh_password",
    "username": "netops",
    "account_role": "normal",
    "account_role_label": "普通账号",
    "has_password": true,
    "has_enable_password": false,
    "has_private_key": false,
    "has_snmp_community": false,
    "device_count": 0,
    "devices": []
  },
  "message": "Credential created"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Credential name already exists: dc1-ssh-ops"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | SNMPv2 缺少团体字或 SNMPv3 安全级别/口令缺失 |
| `409` | `CONFLICT` | `credential_name` 已存在或记录冲突 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新凭据（含双阶段密码同步）（`PUT /api/credentials/{cred_id}`）

### 1. 接口描述
- **功能说明**：部分更新凭据元数据或密钥字段（未传字段保持不变）。当修改 `password` 或 `enable_password` 时，强制要求提供对应的 `old_password` / `old_enable_password` 进行服务端核验；若该凭据已绑定设备，则受理为异步双阶段硬件密码同步作业并返回 `202 Accepted`（先下发硬件验证，再提交金库更新）；无绑定设备时直接更新金库并返回 `200 OK`。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：
  - 不允许通过传空串清空 `password` 或 `enable_password`；
  - 修改密码时不得同时变更 `username` 或 `account_role`（需拆分请求提交）；
  - 同一凭据存在运行中密码同步作业时返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/credentials/{cred_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `cred_id` | Path | 是 | `string` | 凭据 ID |
| `credential_name` | Body | 否 | `string \| null` | 凭据名称，最大长度 `100` |
| `credential_type` | Body | 否 | `string \| null` | 凭据类型（`ssh_password`、`ssh_key`、`snmpv2`、`snmpv3`、`api_token`） |
| `username` | Body | 否 | `string \| null` | 登录用户名 |
| `account_role` | Body | 否 | `string \| null` | 账号角色（`normal`、`admin`、`shared`、`unbound`） |
| `password` | Body | 否 | `string \| null` | 新登录密码（非空；传入时必传 `old_password`） |
| `old_password` | Body | 否 | `string \| null` | 当前登录密码（修改 `password` 时必选） |
| `enable_password` | Body | 否 | `string \| null` | 新 Enable 密码（非空；传入时必传 `old_enable_password`） |
| `old_enable_password` | Body | 否 | `string \| null` | 当前 Enable 密码（修改 `enable_password` 时必选） |
| `private_key` | Body | 否 | `string \| null` | 新 SSH 私钥（空串表示清空） |
| `snmp_community` | Body | 否 | `string \| null` | 新 SNMPv2 团体字 |
| `snmp_server` | Body | 否 | `string \| null` | SNMP 目标地址 |
| `snmp_security_level` | Body | 否 | `string \| null` | SNMPv3 安全级别 |
| `snmp_auth_protocol` | Body | 否 | `string \| null` | SNMPv3 认证协议 |
| `snmp_auth_password` | Body | 否 | `string \| null` | SNMPv3 认证口令 |
| `snmp_priv_protocol` | Body | 否 | `string \| null` | SNMPv3 加密协议 |
| `snmp_priv_password` | Body | 否 | `string \| null` | SNMPv3 加密口令 |
| `snmp_context_name` | Body | 否 | `string \| null` | SNMPv3 上下文名称 |

### 4. 输出参数
- **成功状态码**：`200 OK`（仅改元数据或无绑定设备） / `202 Accepted`（修改密码且存在已绑定设备，已入队异步硬件同步）
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 脱敏凭据视图（绝不含明文密钥） |
| `job_id` | `string` | 仅 `202 Accepted` 返回，异步双阶段密码同步作业 ID |
| `device_count` | `integer` | 仅 `202 Accepted` 返回，纳入本次同步的绑定设备数 |
| `message` | `string` | `"Credential updated"` 或 `"Credential change accepted; hardware synchronization is running"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/credentials/cred-a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "old_password": "<redacted>",
    "password": "<redacted>"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/credentials/cred-a1b2c3d4e5f6",
    json_body={"old_password": "<redacted>", "password": "<redacted>"},
)
print(result)
```
- **成功响应示例（202）**：
```json
{
  "success": true,
  "data": {
    "id": "cred-a1b2c3d4e5f6",
    "credential_name": "dc1-ssh-ops",
    "credential_type": "ssh_password",
    "username": "netops",
    "account_role": "normal",
    "has_password": true
  },
  "job_id": "job-112233445566",
  "device_count": 3,
  "message": "Credential change accepted; hardware synchronization is running"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "old_password is incorrect"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | 旧密码校验失败、改密时同时修改用户名/角色、SNMP 参数不完整或目标设备缺乏完整管理凭据 |
| `404` | `NOT_FOUND` | 凭据不存在 |
| `409` | `CONFLICT` | 凭据名称重复或已存在运行中的密码同步作业 |
| `422` | `UNPROCESSABLE_ENTITY` | 试图传空串清空密码或缺少 `old_password`/`old_enable_password` |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除凭据（`DELETE /api/credentials/{cred_id}`）

### 1. 接口描述
- **功能说明**：删除指定凭据；若该凭据仍被任何设备或未纳管物理资产引用，拒绝删除并要求先替换或解绑。
- **鉴权与权限**：仅限 `Administrator` 角色。
- **限额与约束**：删除成功后写入审计日志（`credential.delete`）。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/credentials/{cred_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `cred_id` | Path | 是 | `string` | 凭据 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object \| null` | 固定为 `null` |
| `message` | `string` | `"Credential deleted"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/credentials/cred-a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/credentials/cred-a1b2c3d4e5f6")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": null,
  "message": "Credential deleted"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Cannot delete credential: it is still referenced by 3 device(s). Reassign or clear those devices first."
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `NOT_FOUND` | 凭据不存在 |
| `409` | `CONFLICT` | 凭据仍被设备或资产引用 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询平台档案列表（`GET /api/platform-registry/profiles`）

### 1. 接口描述
- **功能说明**：查询当前用户可见的所有未归档平台档案（含系统内置与租户自定义），附带当前发布版本摘要、绑定设备统计与目录元数据（`catalog_vendor`、`platform_family`、`version`）。
- **鉴权与权限**：需具备 `platform:read` 权限，并按租户及设备资源范围过滤可见档案与设备计数。
- **限额与约束**：无分页参数；仅返回 `status != 'ARCHIVED'` 的档案。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/profiles`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 平台档案列表，含 `id`、`tenant_id`（`string \| null`）、`platform_code`、`name_zh`、`name_en`、`vendor`、`connection_driver`、`parser_platform`、`source`（`SYSTEM`/`CUSTOM`）、`status`、`current_release_id`、`current_release_number`、`current_release_checksum`、`current_release_status`、`current_release_validation_status`、`current_action_count`、`bound_device_count`、`online_device_count`、`catalog_vendor`、`platform_family`、`version` |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/profiles" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/platform-registry/profiles")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "system-profile-h3c-comware-v7",
      "tenant_id": null,
      "platform_code": "h3c_comware_v7",
      "name_zh": "华三 Comware V7",
      "name_en": "H3C Comware V7",
      "vendor": "H3C",
      "connection_driver": "hp_comware",
      "parser_platform": "h3c_comware",
      "source": "SYSTEM",
      "status": "ACTIVE",
      "current_release_number": 1,
      "current_action_count": 30,
      "bound_device_count": 24,
      "online_device_count": 23,
      "catalog_vendor": "h3c",
      "platform_family": "h3c_comware",
      "version": "v7"
    }
  ],
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permission"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询平台注册表能力配置（`GET /api/platform-registry/capabilities`）

### 1. 接口描述
- **功能说明**：返回平台注册表支持的连接驱动白名单及遗留回退开关状态。
- **鉴权与权限**：需具备 `platform:read` 权限。
- **限额与约束**：`write_enabled` 为兼容旧客户端保留字段，固定返回 `true`（写控制仅由 RBAC 与生命周期约束决定）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/capabilities`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.write_enabled` | `boolean` | 固定为 `true`（历史兼容字段） |
| `data.allowed_connection_drivers` | `string[]` | 排序后的合法 `connection_driver` 白名单 |
| `data.legacy_textfsm_fallback_enabled` | `boolean` | 是否开启遗留 TextFSM 文件回退 |
| `data.legacy_command_catalog_enabled` | `boolean` | 是否开启遗留命令目录 |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/capabilities" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/platform-registry/capabilities")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "write_enabled": true,
    "allowed_connection_drivers": ["arista_eos", "cisco_ios", "dptech_ios", "hillstone_stoneos", "hp_comware", "huawei_vrp", "juniper_junos", "maipu", "mock", "netmiko", "raisecom_ros", "ruijie_os", "scrapli", "zte_zxros"],
    "legacy_textfsm_fallback_enabled": true,
    "legacy_command_catalog_enabled": true
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permission"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 预览遗留平台迁移冲突（`GET /api/platform-registry/migration/preview`）

### 1. 接口描述
- **功能说明**：只读扫描授权范围内的存量设备平台字段及本地 TextFSM 模板文件，报告未知平台值或缺失档案引用的迁移冲突。
- **鉴权与权限**：需具备 `platform:read` 权限，且受租户及设备 `asset:view` 范围过滤。
- **限额与约束**：只读预览接口，不修改任何数据库记录。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/migration/preview`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.read_only` | `boolean` | 固定为 `true` |
| `data.legacy_compatibility_unchanged` | `boolean` | 固定为 `true` |
| `data.canonical_platform` | `string` | 标准平台示例值（`"h3c_comware"`） |
| `data.devices` | `object` | 统计对象（`total`、`bound`、`unbound`、`legacy_platform_values`、`unknown_platform_values`、`locked`） |
| `data.device_conflicts` | `object[]` | 设备侧冲突清单（`UNKNOWN_PLATFORM`、`MISSING_PROFILE`） |
| `data.file_templates` | `object` | 本地模板统计（`count`、`conflicts`） |
| `data.summary` | `object` | 汇总（`conflict_count`、`safe_to_review`） |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/migration/preview" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/platform-registry/migration/preview")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "read_only": true,
    "legacy_compatibility_unchanged": true,
    "canonical_platform": "h3c_comware",
    "devices": {
      "total": 40,
      "bound": 38,
      "unbound": 2,
      "legacy_platform_values": 40,
      "unknown_platform_values": 0,
      "locked": 38
    },
    "device_conflicts": [],
    "file_templates": {
      "count": 120,
      "conflicts": []
    },
    "summary": {
      "conflict_count": 0,
      "safe_to_review": true
    }
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "PLATFORM_SCOPE_DENIED",
    "message": "Platform view permission is required"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `PLATFORM_SCOPE_DENIED` | 缺少当前租户 `platform:view` 权限 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询平台档案健康度与故障队列（`GET /api/platform-registry/profiles/{profile_id}/health`）

### 1. 接口描述
- **功能说明**：统计指定时间窗口内某平台档案的命令覆盖率、动作执行成功率、解析失败率、耗时均值/P95、健康分、受影响剧本数、按小时趋势与最近 50 条失败/未知输出队列。
- **鉴权与权限**：需具备 `platform:read` 权限，且要求有权访问目标 `profile_id`（租户隔离）。
- **限额与约束**：`range_hours` 默认 `168`（7 天），范围 `1..720`；失败队列最多返回 `50` 条。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/profiles/{profile_id}/health`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `profile_id` | Path | 是 | `string` | 平台档案 ID，最小长度 `1` |
| `range_hours` | Query | 否 | `integer` | 统计回溯小时数，默认 `168`，范围 `1..720` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.profile_id` | `string` | 平台档案 ID |
| `data.platform_code` | `string` | 平台编码 |
| `data.current_release_id` | `string \| null` | 当前发布版本 ID |
| `data.range_hours` | `integer` | 实际统计窗口（小时） |
| `data.command_coverage_pct` | `number \| null` | 命令覆盖率百分比 |
| `data.recent_run_count` | `integer` | 窗口内动作执行次数 |
| `data.recent_success_rate_pct` | `number \| null` | 执行成功率百分比 |
| `data.recent_parse_failure_count` | `integer` | 解析失败次数 |
| `data.recent_parse_failure_rate_pct` | `number \| null` | 解析失败率百分比 |
| `data.last_run_at` | `string \| null` | 最近执行时间（ISO-8601 UTC） |
| `data.last_failure_at` | `string \| null` | 最近失败时间（ISO-8601 UTC） |
| `data.last_run_age_hours` | `number \| null` | 距最近执行经过小时数 |
| `data.avg_duration_ms` | `number \| null` | 平均耗时（ms） |
| `data.p95_duration_ms` | `number \| null` | P95 耗时（ms） |
| `data.health_score` | `integer \| null` | 综合健康分（0..100），无运行记录时为 `null` |
| `data.health_score_available` | `boolean` | 是否有足够样本计算健康分 |
| `data.health_status` | `string` | `healthy`、`warning`、`critical` 或 `unknown` |
| `data.bound_device_count` | `integer` | 绑定设备总数 |
| `data.online_device_count` | `integer` | 在线绑定设备数 |
| `data.affected_playbook_count` | `integer` | 引用该发布版本的剧本数 |
| `data.failure_queue` | `object[]` | 最近失败记录（最多 50 条） |
| `data.unknown_output_queue` | `object[]` | 解析失败子队列 |
| `data.performance_trend` | `object[]` | 按小时聚合趋势数组 |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/profiles/system-profile-h3c-comware-v7/health?range_hours=168" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/platform-registry/profiles/system-profile-h3c-comware-v7/health",
    params={"range_hours": "168"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "profile_id": "system-profile-h3c-comware-v7",
    "platform_code": "h3c_comware_v7",
    "current_release_id": "rel-001",
    "range_hours": 168,
    "command_coverage_pct": 85.71,
    "recent_run_count": 200,
    "recent_success_rate_pct": 98.5,
    "recent_parse_failure_count": 1,
    "recent_parse_failure_rate_pct": 0.5,
    "health_score": 93,
    "health_score_available": true,
    "health_status": "healthy",
    "bound_device_count": 24,
    "online_device_count": 23,
    "affected_playbook_count": 4,
    "failure_queue": [],
    "unknown_output_queue": [],
    "performance_trend": []
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "PLATFORM_NOT_FOUND",
    "message": "Platform profile not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `PLATFORM_SCOPE_DENIED` | 无权访问目标平台档案 |
| `404` | `PLATFORM_NOT_FOUND` | 平台档案不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询平台识别冲突列表（`GET /api/platform-registry/identification-conflicts`）

### 1. 接口描述
- **功能说明**：列出设备平台识别过程中产生的候选平台平分冲突记录（仅保存候选档案指纹与命令名，**不保存原始设备输出**）。
- **鉴权与权限**：需具备 `platform:view` 权限；非管理员仅返回其有权查看的设备冲突记录。
- **限额与约束**：`status` 仅允许 `OPEN`、`RESOLVED`、`IGNORED`（默认 `OPEN`）；`limit` 默认 `100`，范围 `1..500`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/identification-conflicts`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `status` | Query | 否 | `string` | 状态过滤，默认 `"OPEN"`，可选 `OPEN`、`RESOLVED`、`IGNORED`，长度 `3..16` |
| `limit` | Query | 否 | `integer` | 返回上限，默认 `100`，范围 `1..500` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 冲突记录数组，含 `id`、`tenant_id`、`device_id`、`status`、`conflict_fingerprint`、`platform_candidates`（`object[]`）、`observation_commands`（`string[]`）、`resolved_profile_id`、`resolved_by`、`resolution_reason`、`hostname`、`ip_address`、`created_at`、`updated_at`、`resolved_at` |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/identification-conflicts?status=OPEN&limit=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/platform-registry/identification-conflicts",
    params={"status": "OPEN", "limit": "50"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "identification-conflict-dev-sw01-abcdef",
      "tenant_id": "tenant-default",
      "device_id": "dev-sw01",
      "status": "OPEN",
      "conflict_fingerprint": "abcdef123456",
      "platform_candidates": [
        {
          "platform_profile_id": "prof-a",
          "platform_code": "h3c_comware_v5",
          "score": 1.0,
          "matched_rule_count": 1
        }
      ],
      "observation_commands": ["display version"],
      "hostname": "sh-core-sw01",
      "ip_address": "198.51.100.11"
    }
  ],
  "message": ""
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "INVALID_CONFLICT_STATUS",
    "message": "Invalid identification conflict status"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_CONFLICT_STATUS` | `status` 不在 `OPEN`/`RESOLVED`/`IGNORED` 范围内 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建自定义平台档案（`POST /api/platform-registry/profiles`）

### 1. 接口描述
- **功能说明**：在当前用户所属租户下新建一个自定义（`source="CUSTOM"`、`status="ACTIVE"`）平台档案。
- **鉴权与权限**：需具备 `platform:create` 权限。
- **限额与约束**：请求体严格校验未知字段（`extra="forbid"`）；`platform_code` 须匹配 `^[a-z][a-z0-9_]{2,63}$`；`connection_driver` 必须在 `GET /api/platform-registry/capabilities` 返回的白名单内。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/profiles`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `platform_code` | Body | 是 | `string` | 平台编码，匹配 `^[a-z][a-z0-9_]{2,63}$` |
| `name_zh` | Body | 否 | `string` | 中文名称，默认 `""`（缺省取 `platform_code`），最大长度 `128` |
| `name_en` | Body | 否 | `string` | 英文名称，默认 `""`（缺省取 `platform_code`），最大长度 `128` |
| `vendor` | Body | 否 | `string` | 厂商名称，默认 `""`，最大长度 `128` |
| `connection_driver` | Body | 是 | `string` | 连接驱动（须在系统白名单内），长度 `1..64` |
| `parser_platform` | Body | 是 | `string` | 解析器平台标识，长度 `1..64` |
| `description` | Body | 否 | `string` | 档案说明，默认 `""`，最大长度 `2000` |
| `tenant_id` | Body | 否 | `string \| null` | 可选字段（实际写入租户以服务端 `tenant_id_for_write(user)` 为准），最大长度 `128` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 新建平台档案详情（含空 `releases` 与 `identification_rules` 数组） |
| `message` | `string` | `"Platform profile created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/profiles" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "platform_code": "custom_acme_os",
    "name_zh": "Acme 自定义网络OS",
    "name_en": "Acme Custom OS",
    "vendor": "Acme",
    "connection_driver": "cisco_ios",
    "parser_platform": "cisco_ios",
    "description": "内部实验室定制平台"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/platform-registry/profiles",
    json_body={
        "platform_code": "custom_acme_os",
        "name_zh": "Acme 自定义网络OS",
        "name_en": "Acme Custom OS",
        "vendor": "Acme",
        "connection_driver": "cisco_ios",
        "parser_platform": "cisco_ios",
        "description": "内部实验室定制平台",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "prof-11223344",
    "platform_code": "custom_acme_os",
    "name_zh": "Acme 自定义网络OS",
    "name_en": "Acme Custom OS",
    "vendor": "Acme",
    "connection_driver": "cisco_ios",
    "parser_platform": "cisco_ios",
    "source": "CUSTOM",
    "status": "ACTIVE",
    "lock_version": 1,
    "releases": [],
    "identification_rules": []
  },
  "message": "Platform profile created"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "INVALID_CONNECTION_DRIVER",
    "message": "connection_driver is not in the system allowlist"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_PLATFORM_CODE` / `INVALID_CONNECTION_DRIVER` | 平台编码正则不符或驱动不在白名单 |
| `403` | `PLATFORM_SCOPE_DENIED` | 缺少目标租户 `platform:create` 权限 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新自定义平台档案（`PUT /api/platform-registry/profiles/{profile_id}`）

### 1. 接口描述
- **功能说明**：部分更新自定义平台档案信息；禁止修改系统内置（`SYSTEM`）或已归档（`ARCHIVED`）档案；当该档案已绑定设备时，锁定 `platform_code`、`connection_driver` 与 `parser_platform` 不允许变更。
- **鉴权与权限**：需具备 `platform:update` 权限，且要求有权访问目标档案。
- **限额与约束**：请求体开启 `extra="forbid"`；更新成功后自动失效平台动作映射缓存。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/platform-registry/profiles/{profile_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `profile_id` | Path | 是 | `string` | 平台档案 ID，长度 `1..128` |
| `platform_code` | Body | 否 | `string \| null` | 平台编码，匹配 `^[a-z][a-z0-9_]{2,63}$`（已绑设备时锁定） |
| `name_zh` | Body | 否 | `string \| null` | 中文名称，最大长度 `128` |
| `name_en` | Body | 否 | `string \| null` | 英文名称，最大长度 `128` |
| `vendor` | Body | 否 | `string \| null` | 厂商名称，最大长度 `128` |
| `connection_driver` | Body | 否 | `string \| null` | 连接驱动（须在白名单内，已绑设备时锁定） |
| `parser_platform` | Body | 否 | `string \| null` | 解析器平台标识（已绑设备时锁定） |
| `description` | Body | 否 | `string \| null` | 档案说明，最大长度 `2000` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 更新后的平台档案详情 |
| `message` | `string` | `"Platform profile updated"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/platform-registry/profiles/prof-11223344" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "description": "更新后的平台说明"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/platform-registry/profiles/prof-11223344",
    json_body={"description": "更新后的平台说明"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "prof-11223344",
    "platform_code": "custom_acme_os",
    "description": "更新后的平台说明",
    "lock_version": 2
  },
  "message": "Platform profile updated"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "PLATFORM_IDENTITY_LOCKED",
    "message": "Platform identity cannot change while 2 device(s) are bound"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_PLATFORM_CODE` / `INVALID_CONNECTION_DRIVER` / `INVALID_PARSER_PLATFORM` | 字段校验失败 |
| `403` | `PLATFORM_SCOPE_DENIED` / `SYSTEM_PROFILE_READ_ONLY` | 越权或试图修改系统内置只读档案 |
| `404` | `PLATFORM_NOT_FOUND` | 平台档案不存在 |
| `409` | `PROFILE_ARCHIVED` / `PLATFORM_IDENTITY_LOCKED` / `PLATFORM_CODE_CONFLICT` | 档案已归档、已绑设备锁定身份字段或编码冲突 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 归档自定义平台档案（`DELETE /api/platform-registry/profiles/{profile_id}`）

### 1. 接口描述
- **功能说明**：软删除（将 `status` 置为 `ARCHIVED`）自定义平台档案；系统内置档案或仍存在绑定设备的档案禁止归档。
- **鉴权与权限**：需具备 `platform:delete` 权限，且要求有权访问目标档案。
- **限额与约束**：仅当 `bound_device_count == 0` 时允许归档。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/platform-registry/profiles/{profile_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `profile_id` | Path | 是 | `string` | 平台档案 ID，长度 `1..128` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | `{"id": "<profile_id>", "status": "ARCHIVED", "deleted": true, "bound_device_count": 0}` |
| `message` | `string` | `"Platform profile archived"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/platform-registry/profiles/prof-11223344" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/platform-registry/profiles/prof-11223344")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "prof-11223344",
    "status": "ARCHIVED",
    "deleted": true,
    "bound_device_count": 0
  },
  "message": "Platform profile archived"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "PLATFORM_BOUND_DEVICES",
    "message": "Platform has 3 bound device(s) and cannot be deleted"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `PLATFORM_SCOPE_DENIED` / `SYSTEM_PROFILE_READ_ONLY` | 越权或试图归档系统档案 |
| `404` | `PLATFORM_NOT_FOUND` | 平台档案不存在 |
| `409` | `PROFILE_ARCHIVED` / `PLATFORM_BOUND_DEVICES` | 档案已归档或仍有绑定设备 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询平台档案详情（`GET /api/platform-registry/profiles/{profile_id}`）

### 1. 接口描述
- **功能说明**：获取指定平台档案的完整详情，包括设备绑定统计、全部历史发布版本（`releases`，按版本号倒序）及识别规则（`identification_rules`）。
- **鉴权与权限**：需具备 `platform:read` 权限，且受租户隔离校验。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/profiles/{profile_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `profile_id` | Path | 是 | `string` | 平台档案 ID，最小长度 `1` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 档案基础字段、`bound_device_count`、`online_device_count`、`releases`（`object[]`）、`identification_rules`（`object[]`） |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/profiles/prof-11223344" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/platform-registry/profiles/prof-11223344")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "prof-11223344",
    "platform_code": "custom_acme_os",
    "name_zh": "Acme 自定义网络OS",
    "connection_driver": "cisco_ios",
    "parser_platform": "cisco_ios",
    "source": "CUSTOM",
    "status": "ACTIVE",
    "releases": [],
    "identification_rules": []
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "PLATFORM_NOT_FOUND",
    "message": "Platform profile not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `PLATFORM_SCOPE_DENIED` | 平台档案不在当前租户范围内 |
| `404` | `PLATFORM_NOT_FOUND` | 平台档案不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建平台草稿版本（`POST /api/platform-registry/profiles/{profile_id}/releases`）

### 1. 接口描述
- **功能说明**：为自定义平台档案创建草稿发布版本（`DRAFT`），并自动从当前已发布版本复制既有动作命令映射；若已存在 `DRAFT` 版本，则幂等返回现有草稿（若为空则补齐复制）。
- **鉴权与权限**：需具备 `platform:edit_draft` 权限；禁止操作 `SYSTEM` 或 `ARCHIVED` 档案。
- **限额与约束**：请求体可选，开启 `extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/profiles/{profile_id}/releases`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `profile_id` | Path | 是 | `string` | 平台档案 ID |
| `safety_policy` | Body | 否 | `object` | 安全策略对象，默认 `{"read_only": true}` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 草稿版本对象（`id`、`profile_id`、`release_number`、`status`、`connection_driver`、`parser_platform`、`safety_policy_json`、`checksum`、`created_by`、`created_at`、`updated_at`、`lock_version`） |
| `message` | `string` | `"Draft release created"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/profiles/prof-11223344/releases" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "safety_policy": {"read_only": true}
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/platform-registry/profiles/prof-11223344/releases",
    json_body={
        "safety_policy": {"read_only": True},
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rel-draft-001",
    "profile_id": "prof-11223344",
    "release_number": 1,
    "status": "DRAFT",
    "connection_driver": "cisco_ios",
    "parser_platform": "cisco_ios",
    "checksum": "e3b0c442...",
    "lock_version": 1
  },
  "message": "Draft release created"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "SYSTEM_PROFILE_READ_ONLY",
    "message": "System platform profiles are read-only"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `PLATFORM_SCOPE_DENIED` / `SYSTEM_PROFILE_READ_ONLY` | 无权访问或试图对系统档案创建草稿 |
| `404` | `PLATFORM_NOT_FOUND` | 平台档案不存在 |
| `409` | `PROFILE_ARCHIVED` | 档案已归档 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询平台版本动作映射列表（`GET /api/platform-registry/profiles/{profile_id}/actions`）

### 1. 接口描述
- **功能说明**：列出全量标准动作定义（`action_definitions`），并左连接指定发布版本（默认当前已发布版本）的 CLI 命令映射与字段契约。
- **鉴权与权限**：需具备 `command:view` 权限，且受平台档案访问范围限制。
- **限额与约束**：若传入 `release_id`，必须归属于当前 `profile_id`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/profiles/{profile_id}/actions`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `profile_id` | Path | 是 | `string` | 平台档案 ID |
| `release_id` | Query | 否 | `string \| null` | 指定发布版本 ID（省略时取当前发布版本），长度 `1..128` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 动作定义及映射列表（含 `action_code`、`command`、`field_contract_json`、`command_checksum` 等） |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/profiles/system-profile-h3c-comware-v7/actions" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/platform-registry/profiles/system-profile-h3c-comware-v7/actions")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "action_code": "get_version",
      "command": "display version",
      "command_checksum": "9f86d081..."
    }
  ],
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "RELEASE_NOT_FOUND",
    "message": "Platform release not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `PLATFORM_SCOPE_DENIED` | 无权访问目标平台档案 |
| `404` | `PLATFORM_NOT_FOUND` / `RELEASE_NOT_FOUND` | 档案不存在或版本不属于该档案 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除平台草稿版本（`DELETE /api/platform-registry/releases/{release_id}`）

### 1. 接口描述
- **功能说明**：删除处于 `DRAFT` 状态的自定义平台发布版本。
- **鉴权与权限**：需具备 `platform:edit_draft` 权限；禁止删除系统档案或非 `DRAFT` 状态的版本。
- **限额与约束**：不可删除当前正在生效的 `current_release_id`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/platform-registry/releases/{release_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `release_id` | Path | 是 | `string` | 发布版本 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | `{"id": "<release_id>", "profile_id": "<profile_id>", "deleted": true}` |
| `message` | `string` | `"Draft release deleted"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/platform-registry/releases/rel-draft-001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/platform-registry/releases/rel-draft-001")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rel-draft-001",
    "profile_id": "prof-11223344",
    "deleted": true
  },
  "message": "Draft release deleted"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "RELEASE_IMMUTABLE",
    "message": "Only draft releases can be deleted"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `RELEASE_IMMUTABLE` | 仅允许删除 `DRAFT` 状态版本 |
| `403` | `PLATFORM_SCOPE_DENIED` / `SYSTEM_PROFILE_READ_ONLY` | 越权或试图操作只读系统档案 |
| `404` | `RELEASE_NOT_FOUND` | 发布版本不存在 |
| `409` | `RELEASE_DELETE_CURRENT` / `PROFILE_ARCHIVED` | 试图删除当前线上版本或档案已归档 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新草稿版本动作命令映射（`PUT /api/platform-registry/releases/{release_id}/actions/{action_code}`）

### 1. 接口描述
- **功能说明**：在 `DRAFT` 状态的自定义平台版本中新增或更新指定 `action_code` 的只读 CLI 命令映射及字段契约，并重算版本 `checksum`。
- **鉴权与权限**：需具备 `command:edit_draft` 权限；禁止修改系统档案或非 `DRAFT` 版本。
- **限额与约束**：仅允许单条只读命令（禁止 `\n`/`\r`/`;`/`&&`/`||`/`|`/`<`/`>`/`` ` ``/`$`），命令首词须符合驱动允许的只读前缀（如 `show`/`display`/`get`）；占位符参数（如 `{{vrf}}`）必须在动作白名单内。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/platform-registry/releases/{release_id}/actions/{action_code}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `release_id` | Path | 是 | `string` | 草稿发布版本 ID |
| `action_code` | Path | 是 | `string` | 标准动作编码（须存在于 `action_definitions`） |
| `command` | Body | 是 | `string` | 单条只读 CLI 命令模板，长度 `1..512` |
| `field_contract` | Body | 否 | `object` | 可选字段契约对象（缺省从动作定义自动继承 `required`/`optional`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 已保存的动作映射记录（`id`、`release_id`、`action_code`、`command`、`field_contract_json`、`command_checksum`、`created_at`、`updated_at`） |
| `message` | `string` | `"Action mapping saved"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/platform-registry/releases/rel-draft-001/actions/get_version" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "command": "show version"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/platform-registry/releases/rel-draft-001/actions/get_version",
    json_body={"command": "show version"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "act-001",
    "release_id": "rel-draft-001",
    "action_code": "get_version",
    "command": "show version",
    "field_contract_json": "{\"optional\": [\"vendor\", \"model\"], \"required\": [\"version\"]}",
    "command_checksum": "9f86d081..."
  },
  "message": "Action mapping saved"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "UNSAFE_COMMAND",
    "message": "Only one read-only show/display command is allowed"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `RELEASE_IMMUTABLE` / `UNSUPPORTED_ACTION` / `UNSAFE_COMMAND` / `UNSUPPORTED_ACTION_PARAMETERS` | 版本非草稿、未知动作、命令不安全或参数占位符不受支持 |
| `403` | `PLATFORM_SCOPE_DENIED` / `SYSTEM_PROFILE_READ_ONLY` | 越权或试图修改系统档案 |
| `404` | `RELEASE_NOT_FOUND` | 发布版本不存在 |
| `409` | `PROFILE_ARCHIVED` | 档案已归档 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 校验平台草稿版本（`POST /api/platform-registry/releases/{release_id}/validate`）

### 1. 接口描述
- **功能说明**：对指定发布版本的所有动作命令执行安全性与完整性校验（至少包含 1 个动作且所有命令符合只读规则），并将结果写入 `validation_status`（`PASSED`/`FAILED`）。
- **鉴权与权限**：需具备 `platform:edit_draft` 权限；禁止校验 `SYSTEM` 或 `ARCHIVED` 档案。
- **限额与约束**：无请求体。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/releases/{release_id}/validate`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `release_id` | Path | 是 | `string` | 发布版本 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.valid` | `boolean` | 是否校验通过 |
| `data.errors` | `object[]` | 错误列表（含 `NO_ACTIONS`、`UNSAFE_COMMAND`） |
| `data.action_count` | `integer` | 已配置动作数 |
| `data.regression` | `object[]` | 回归项列表 |
| `data.checksum` | `string` | 当前版本校验和 |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/releases/rel-draft-001/validate" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/platform-registry/releases/rel-draft-001/validate")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "valid": true,
    "errors": [],
    "action_count": 1,
    "regression": [],
    "checksum": "a1b2c3d4..."
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "RELEASE_NOT_FOUND",
    "message": "Platform release not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `PLATFORM_SCOPE_DENIED` / `SYSTEM_PROFILE_READ_ONLY` | 越权或系统档案只读 |
| `404` | `RELEASE_NOT_FOUND` | 发布版本不存在 |
| `409` | `PROFILE_ARCHIVED` | 档案已归档 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 提交平台版本审批（`POST /api/platform-registry/releases/{release_id}/submit`）

### 1. 接口描述
- **功能说明**：执行校验并将 `DRAFT` 状态版本流转为 `IN_REVIEW`，同时记录审计事件（`SUBMIT`）。
- **鉴权与权限**：需具备 `platform:submit` 权限；禁止操作 `SYSTEM` 或 `ARCHIVED` 档案。
- **限额与约束**：仅允许从 `DRAFT` 发起，且必须通过动作安全校验。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/releases/{release_id}/submit`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `release_id` | Path | 是 | `string` | 草稿发布版本 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 更新后的发布版本记录（`status: "IN_REVIEW"`） |
| `message` | `string` | `"Release submitted"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/releases/rel-draft-001/submit" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/platform-registry/releases/rel-draft-001/submit")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rel-draft-001",
    "status": "IN_REVIEW",
    "validation_status": "PASSED",
    "submitted_by": "ops_user"
  },
  "message": "Release submitted"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "RELEASE_VALIDATION_FAILED",
    "message": "Release validation failed"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_RELEASE_STATE` / `RELEASE_VALIDATION_FAILED` | 当前状态非 `DRAFT` 或校验未通过 |
| `403` | `PLATFORM_SCOPE_DENIED` / `SYSTEM_PROFILE_READ_ONLY` | 越权或系统档案只读 |
| `404` | `RELEASE_NOT_FOUND` | 发布版本不存在 |
| `409` | `PROFILE_ARCHIVED` | 档案已归档 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 撤回待审批平台版本（`POST /api/platform-registry/releases/{release_id}/withdraw`）

### 1. 接口描述
- **功能说明**：由原提交人或创建人将处于 `IN_REVIEW` 的版本撤回至 `DRAFT` 状态，重置校验与审批字段并写入审计日志（`WITHDRAW`）。
- **鉴权与权限**：需具备 `platform:submit` 权限，且操作者必须为原 `submitted_by` 或 `created_by`。
- **限额与约束**：仅允许从 `IN_REVIEW` 发起。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/releases/{release_id}/withdraw`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `release_id` | Path | 是 | `string` | 待审批发布版本 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 更新后的发布版本记录（`status: "DRAFT"`） |
| `message` | `string` | `"Release withdrawn"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/releases/rel-draft-001/withdraw" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/platform-registry/releases/rel-draft-001/withdraw")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rel-draft-001",
    "status": "DRAFT",
    "validation_status": "PENDING"
  },
  "message": "Release withdrawn"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "RELEASE_WITHDRAW_FORBIDDEN",
    "message": "Only the release submitter can withdraw an in-review release"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_RELEASE_STATE` | 当前状态非 `IN_REVIEW` |
| `403` | `RELEASE_WITHDRAW_FORBIDDEN` / `RELEASE_ROLE_FORBIDDEN` / `SYSTEM_PROFILE_READ_ONLY` | 非原提交/创建人、缺权限或系统档案只读 |
| `404` | `RELEASE_NOT_FOUND` | 发布版本不存在 |
| `409` | `PROFILE_ARCHIVED` | 档案已归档 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 审批通过平台版本（`POST /api/platform-registry/releases/{release_id}/approve`）

### 1. 接口描述
- **功能说明**：复核校验并将 `IN_REVIEW` 状态的平台版本审批通过为 `APPROVED`，强制执行职责分离（禁止创建人自审）。
- **鉴权与权限**：需具备 `platform:approve` 权限（如 `Release Manager` 或 `Administrator`）；`created_by` 本人调用返回 `403 SELF_APPROVAL_FORBIDDEN`。
- **限额与约束**：仅允许从 `IN_REVIEW` 发起。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/releases/{release_id}/approve`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `release_id` | Path | 是 | `string` | 待审批发布版本 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 更新后的发布版本记录（`status: "APPROVED"`） |
| `message` | `string` | `"Release approved"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/releases/rel-draft-001/approve" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/platform-registry/releases/rel-draft-001/approve")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rel-draft-001",
    "status": "APPROVED",
    "validation_status": "PASSED",
    "approved_by": "release_mgr"
  },
  "message": "Release approved"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "SELF_APPROVAL_FORBIDDEN",
    "message": "The creator cannot approve their own release"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_RELEASE_STATE` / `RELEASE_VALIDATION_FAILED` | 当前状态非 `IN_REVIEW` 或校验失败 |
| `403` | `SELF_APPROVAL_FORBIDDEN` / `RELEASE_ROLE_FORBIDDEN` / `SYSTEM_PROFILE_READ_ONLY` | 禁止自审、缺审批权限或系统档案只读 |
| `404` | `RELEASE_NOT_FOUND` | 发布版本不存在 |
| `409` | `PROFILE_ARCHIVED` | 档案已归档 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 驳回平台版本审批（`POST /api/platform-registry/releases/{release_id}/reject`）

### 1. 接口描述
- **功能说明**：将 `IN_REVIEW` 状态的平台版本驳回为 `DRAFT`，可选记录驳回原因 `reason` 至审计日志；禁止创建人自行驳回。
- **鉴权与权限**：需具备 `platform:approve` 权限；`created_by` 本人调用返回 `403 SELF_REVIEW_FORBIDDEN`。
- **限额与约束**：请求体可选，开启 `extra="forbid"`；`reason` 最大长度 `2000`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/releases/{release_id}/reject`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `release_id` | Path | 是 | `string` | 待审批发布版本 ID |
| `reason` | Body | 否 | `string` | 驳回原因说明，默认 `""`，最大长度 `2000` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 更新后的发布版本记录（`status: "DRAFT"`） |
| `message` | `string` | `"Release rejected"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/releases/rel-draft-001/reject" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "reason": "get_version 命令与目标型号不匹配"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/platform-registry/releases/rel-draft-001/reject",
    json_body={"reason": "get_version 命令与目标型号不匹配"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rel-draft-001",
    "status": "DRAFT",
    "validation_status": "PENDING"
  },
  "message": "Release rejected"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "SELF_REVIEW_FORBIDDEN",
    "message": "The creator cannot reject their own release"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_RELEASE_STATE` | 当前状态非 `IN_REVIEW` |
| `403` | `SELF_REVIEW_FORBIDDEN` / `RELEASE_ROLE_FORBIDDEN` / `SYSTEM_PROFILE_READ_ONLY` | 禁止自审、缺权限或系统档案只读 |
| `404` | `RELEASE_NOT_FOUND` | 发布版本不存在 |
| `409` | `PROFILE_ARCHIVED` | 档案已归档 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 发布平台版本（`POST /api/platform-registry/releases/{release_id}/publish`）

### 1. 接口描述
- **功能说明**：复核校验并将 `APPROVED` 状态版本发布为 `PUBLISHED`，将原 `PUBLISHED` 版本标记为 `DEPRECATED`，更新档案的 `current_release_id` 并清空动作映射缓存。
- **鉴权与权限**：需具备 `platform:publish` 权限；禁止发布 `SYSTEM` 或 `ARCHIVED` 档案。
- **限额与约束**：仅允许从 `APPROVED` 发起。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/releases/{release_id}/publish`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `release_id` | Path | 是 | `string` | 已审批通过的发布版本 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 更新后的发布版本记录（`status: "PUBLISHED"`） |
| `message` | `string` | `"Release published"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/releases/rel-draft-001/publish" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/platform-registry/releases/rel-draft-001/publish")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rel-draft-001",
    "status": "PUBLISHED",
    "published_by": "release_mgr"
  },
  "message": "Release published"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "INVALID_RELEASE_STATE",
    "message": "Release must be APPROVED before publish"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_RELEASE_STATE` / `RELEASE_VALIDATION_FAILED` | 当前状态非 `APPROVED` 或校验失败 |
| `403` | `RELEASE_ROLE_FORBIDDEN` / `SYSTEM_PROFILE_READ_ONLY` | 缺发布权限或系统档案只读 |
| `404` | `RELEASE_NOT_FOUND` | 发布版本不存在 |
| `409` | `PROFILE_ARCHIVED` | 档案已归档 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 回滚平台档案发布版本（`POST /api/platform-registry/profiles/{profile_id}/rollback`）

### 1. 接口描述
- **功能说明**：将指定自定义平台档案回滚至指定的历史 `DEPRECATED`/`PUBLISHED` 版本（缺省回滚至最近一次 `DEPRECATED` 版本），并清空动作映射缓存、记录 `ROLLBACK` 审计日志。
- **鉴权与权限**：需具备 `platform:rollback` 权限；禁止回滚 `SYSTEM` 或 `ARCHIVED` 档案。
- **限额与约束**：请求体可选，开启 `extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/profiles/{profile_id}/rollback`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `profile_id` | Path | 是 | `string` | 平台档案 ID |
| `release_id` | Body | 否 | `string \| null` | 目标回滚版本 ID（省略时自动选取最近一个 `DEPRECATED` 版本），最大长度 `128` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 回滚后恢复为 `PUBLISHED` 状态的目标版本记录 |
| `message` | `string` | `"Platform rolled back"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/profiles/prof-11223344/rollback" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "release_id": "rel-prev-001"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/platform-registry/profiles/prof-11223344/rollback",
    json_body={"release_id": "rel-prev-001"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "rel-prev-001",
    "profile_id": "prof-11223344",
    "status": "PUBLISHED"
  },
  "message": "Platform rolled back"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "NO_ROLLBACK_TARGET",
    "message": "No previously published release is available"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `NO_ROLLBACK_TARGET` / `INVALID_ROLLBACK_TARGET` | 无可回滚历史版本或目标不属于当前档案/非历史发布版本 |
| `403` | `RELEASE_ROLE_FORBIDDEN` / `SYSTEM_PROFILE_READ_ONLY` | 缺回滚权限或系统档案只读 |
| `404` | `PLATFORM_NOT_FOUND` | 平台档案不存在 |
| `409` | `PROFILE_ARCHIVED` | 档案已归档 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行平台只读动作（`POST /api/platform-registry/actions/execute`）

### 1. 接口描述
- **功能说明**：通过受控平台注册表边界在目标设备上执行已发布的只读动作（`action_code`），自动渲染白名单参数、执行结构化解析与字段类型归一化，并记录遥测与审计日志；其中 `get_transceivers` 自动路由至 SNMP 采集路径。
- **鉴权与权限**：需具备 `command:execute` 权限及目标设备租户/资源作用域；敏感动作（如 `get_running_config`、`get_startup_config`）仅限 `Administrator` 角色执行。
- **限额与约束**：请求体开启 `extra="forbid"`；`action_code` 须匹配 `^[a-z][a-z0-9_]{2,63}$`；失败留存样本经 `<redacted>` 脱敏；默认不返回原始 CLI 输出（`raw_output: null`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/actions/execute`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 目标设备 ID，长度 `1..128` |
| `action_code` | Body | 是 | `string` | 动作编码，匹配 `^[a-z][a-z0-9_]{2,63}$` |
| `parameters` | Body | 否 | `object` | 命令模板参数字典（如 `{"vrf": "mgmt"}`），最多 16 项，值须为安全标量字符串 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 接口调用包裹标志（实际动作成败以 `data.success` 为准） |
| `data.success` | `boolean` | 动作执行是否成功 |
| `data.error_code` | `string \| null` | 动作级错误码（如 `CONNECTION_OR_COMMAND_FAILED`、`OUTPUT_LIMIT_EXCEEDED`） |
| `data.action_code` | `string` | 执行的动作编码 |
| `data.platform_release_id` | `string \| null` | 使用的发布版本 ID |
| `data.release_number` | `integer \| null` | 使用的版本号 |
| `data.command` | `string \| null` | 实际下发的只读命令（SNMP 动作时为 `null`） |
| `data.parser` | `string` | 解析器标识 |
| `data.parse_status` | `string` | 解析状态（如 `matched`、`no_data`、`unmatched`、`failed`、`device_error`） |
| `data.records` | `object[]` | 结构化解析结果数组 |
| `data.raw_output` | `string \| null` | HTTP 入口默认不返回，固定为 `null` |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/actions/execute" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "device_id": "dev-sw01",
    "action_code": "get_arp_table_vrf",
    "parameters": {
      "vrf": "prod"
    }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/platform-registry/actions/execute",
    json_body={
        "device_id": "dev-sw01",
        "action_code": "get_arp_table_vrf",
        "parameters": {"vrf": "prod"},
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "success": true,
    "error_code": null,
    "action_code": "get_arp_table_vrf",
    "platform_release_id": "rel-001",
    "release_number": 1,
    "command": "display arp vpn-instance prod",
    "parser": "textfsm",
    "parse_status": "matched",
    "records": [
      {
        "ip": "198.51.100.20",
        "mac": "0011-2233-4455",
        "interface": "Vlan-interface100"
      }
    ],
    "raw_output": null
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "SENSITIVE_ACTION_FORBIDDEN",
    "message": "get_running_config requires Administrator permission"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_ACTION_CODE` / `NO_PUBLISHED_RELEASE` / `UNSUPPORTED_ACTION` / `UNSAFE_COMMAND` / `INVALID_ACTION_PARAMETERS` / `UNSUPPORTED_ACTION_PARAMETERS` / `MISSING_ACTION_PARAMETERS` | 动作或参数校验失败 |
| `403` | `DEVICE_SCOPE_DENIED` / `SENSITIVE_ACTION_FORBIDDEN` | 无设备权限或非管理员执行敏感动作 |
| `404` | `DEVICE_NOT_FOUND` | 设备不存在 |
| `409` | `PLATFORM_VENDOR_MISMATCH` / `PLATFORM_PROFILE_MISMATCH` | 设备厂商/平台与绑定档案不一致 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 预览平台只读动作命令（`POST /api/platform-registry/actions/preview`）

### 1. 接口描述
- **功能说明**：解析目标设备已发布平台版本对应的只读 CLI 命令与参数校验和，**不建立任何 SSH/SNMP 设备连接**。
- **鉴权与权限**：需具备 `command:execute` 权限及目标设备租户/资源作用域；敏感动作仅限 `Administrator` 预览。
- **限额与约束**：请求体开启 `extra="forbid"`；`get_transceivers` 返回 `execution_mode: "snmp"` 且 `command: null`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/actions/preview`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 目标设备 ID，长度 `1..128` |
| `action_code` | Body | 是 | `string` | 动作编码，匹配 `^[a-z][a-z0-9_]{2,63}$` |
| `parameters` | Body | 否 | `object` | 命令模板参数字典，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.success` | `boolean` | 固定为 `true` |
| `data.action_code` | `string` | 动作编码 |
| `data.platform_release_id` | `string` | 发布版本 ID（非 SNMP 动作） |
| `data.release_number` | `integer` | 发布版本号 |
| `data.release_checksum` | `string` | 版本校验和 |
| `data.command` | `string \| null` | 渲染后的只读 CLI 命令 |
| `data.command_checksum` | `string` | 模板命令校验和 |
| `data.resolved_command_checksum` | `string` | 渲染后命令校验和 |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/actions/preview" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "device_id": "dev-sw01",
    "action_code": "get_route_table_vrf",
    "parameters": {
      "vrf": "mgmt"
    }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/platform-registry/actions/preview",
    json_body={
        "device_id": "dev-sw01",
        "action_code": "get_route_table_vrf",
        "parameters": {"vrf": "mgmt"},
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "success": true,
    "action_code": "get_route_table_vrf",
    "platform_release_id": "rel-001",
    "release_number": 1,
    "release_checksum": "a1b2c3d4...",
    "command": "display ip routing-table vpn-instance mgmt",
    "command_checksum": "e5f60718...",
    "resolved_command_checksum": "11223344..."
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "DEVICE_NOT_FOUND",
    "message": "Device not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_ACTION_CODE` / `NO_PUBLISHED_RELEASE` / `UNSUPPORTED_ACTION` / `UNSAFE_COMMAND` / `INVALID_ACTION_PARAMETERS` / `UNSUPPORTED_ACTION_PARAMETERS` / `MISSING_ACTION_PARAMETERS` | 动作或参数校验失败 |
| `403` | `DEVICE_SCOPE_DENIED` / `SENSITIVE_ACTION_FORBIDDEN` | 越权或非管理员预览敏感动作 |
| `404` | `DEVICE_NOT_FOUND` | 设备不存在 |
| `409` | `PLATFORM_VENDOR_MISMATCH` / `PLATFORM_PROFILE_MISMATCH` | 设备与绑定档案不匹配 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 基于命令回显离线识别设备平台（`POST /api/platform-registry/devices/{device_id}/identify`）

### 1. 接口描述
- **功能说明**：根据调用方提供的命令回显字典（如 `{"display version": "..."}`）匹配启用的声明式平台识别规则，返回候选档案评分排名；不修改设备记录也不留存原始回显。若多平台最高分相同则持久化一条 `OPEN` 冲突记录（仅存候选指纹与命令名）。
- **鉴权与权限**：需具备 `platform:view` 权限及目标设备查看权限。
- **限额与约束**：请求体开启 `extra="forbid"`；`observations` 至少 1 项、最多 16 项，单命令名不超过 128 字符，单输出不超过 2,000,000 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/devices/{device_id}/identify`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `observations` | Body | 是 | `object` | 命令到回显文本的映射（1..16 条） |
| `platform_code` | Body | 否 | `string` | 可选限定目标平台编码，默认 `""`，最大长度 `64` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 外层固定为 `true`（是否存在平分冲突看 `data.success` 与 `data.status`） |
| `data.success` | `boolean` | 无冲突时为 `true` |
| `data.status` | `string` | `MATCHED`、`NO_MATCH` 或 `IDENTIFICATION_CONFLICT` |
| `data.suggestions` | `object[]` | 按得分降序排列的候选平台档案数组 |
| `data.selected` | `object \| null` | 唯一胜出候选对象（无匹配或冲突时为 `null`） |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/devices/dev-sw01/identify" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "observations": {
      "display version": "H3C Comware Software, Version 7.1.070, Release 6616P01"
    }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/platform-registry/devices/dev-sw01/identify",
    json_body={
        "observations": {"display version": "H3C Comware Software, Version 7.1.070, Release 6616P01"},
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "success": true,
    "status": "MATCHED",
    "suggestions": [
      {
        "platform_profile_id": "system-profile-h3c-comware-v7",
        "platform_code": "h3c_comware_v7",
        "name_zh": "华三 Comware V7",
        "name_en": "H3C Comware V7",
        "matched_rules": [
          {
            "rule_id": "rule-001",
            "command": "display version",
            "confidence": 1.0,
            "rule_order": 10
          }
        ],
        "score": 1.0,
        "matched_rule_count": 1
      }
    ],
    "selected": {
      "platform_profile_id": "system-profile-h3c-comware-v7",
      "platform_code": "h3c_comware_v7",
      "score": 1.0
    }
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "DEVICE_SCOPE_DENIED",
    "message": "Device or platform is outside the current resource scope"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `IDENTIFICATION_OUTPUT_REQUIRED` | 未提供有效命令回显 |
| `403` | `DEVICE_SCOPE_DENIED` | 设备超出当前用户作用域 |
| `404` | `DEVICE_NOT_FOUND` | 设备不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 绑定设备平台档案（`POST /api/platform-registry/devices/{device_id}/binding`）

### 1. 接口描述
- **功能说明**：将指定设备绑定至目标平台档案（首次绑定后默认锁定防误改）；绑定成功后自动将该设备的 `OPEN` 识别冲突记录标记为 `RESOLVED`。
- **鉴权与权限**：需具备 `platform:bind_device` 权限及设备/档案作用域；`force=true`（强制改绑）与 `allow_version_mismatch=true`（跳过软件主版本校验）均仅限 `Administrator` 角色使用。
- **限额与约束**：请求体开启 `extra="forbid"`；校验设备与档案的厂商、平台族及主版本（如 V5/V7/V9）一致性。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/devices/{device_id}/binding`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |
| `platform_profile_id` | Body | 是 | `string` | 目标平台档案 ID，长度 `1..128` |
| `lock` | Body | 否 | `boolean` | 是否锁定绑定（首次绑定恒锁定），默认 `false` |
| `force` | Body | 否 | `boolean` | 强制改绑已有绑定（仅管理员），默认 `false` |
| `allow_version_mismatch` | Body | 否 | `boolean` | 允许软件大版本不一致强绑（仅管理员），默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 更新后的设备绑定记录，附带 `compatibility`（`status`、`warnings`、`high_risk_execution_blocked`）、`platform_profile`（`id`、`platform_code`、`source`）及幂等未变时的 `binding_unchanged: true` |
| `message` | `string` | `"Device platform binding saved"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/devices/dev-sw01/binding" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "platform_profile_id": "system-profile-h3c-comware-v7",
    "lock": true,
    "force": false,
    "allow_version_mismatch": false
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/platform-registry/devices/dev-sw01/binding",
    json_body={
        "platform_profile_id": "system-profile-h3c-comware-v7",
        "lock": True,
        "force": False,
        "allow_version_mismatch": False,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "dev-sw01",
    "hostname": "sh-core-sw01",
    "platform": "h3c_comware",
    "platform_profile_id": "system-profile-h3c-comware-v7",
    "platform_source": "MANUAL",
    "platform_locked": 1,
    "compatibility": {
      "status": "PASSED",
      "warnings": [],
      "high_risk_execution_blocked": false
    },
    "platform_profile": {
      "id": "system-profile-h3c-comware-v7",
      "platform_code": "h3c_comware_v7",
      "source": "SYSTEM"
    }
  },
  "message": "Device platform binding saved"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "PLATFORM_BINDING_LOCKED",
    "message": "Device platform binding is immutable after first assignment; administrator force is required to change it"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `PLATFORM_REQUIRED` / `INVALID_BINDING_SOURCE` / `PLATFORM_BIND_FAILED` | 参数缺失或绑定失败 |
| `403` | `DEVICE_SCOPE_DENIED` / `PLATFORM_SCOPE_DENIED` / `PLATFORM_BIND_FORCE_FORBIDDEN` / `PLATFORM_VERSION_OVERRIDE_FORBIDDEN` | 越权或非管理员使用 `force`/`allow_version_mismatch` |
| `404` | `DEVICE_NOT_FOUND` / `PLATFORM_NOT_FOUND` | 设备或档案不存在 |
| `409` | `PROFILE_ARCHIVED` / `PLATFORM_BINDING_LOCKED` / `PLATFORM_PROFILE_MISMATCH` / `PLATFORM_VENDOR_MISMATCH` / `PLATFORM_VERSION_MISMATCH` | 已锁定、厂商/平台/软件大版本不匹配或档案已归档 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 实时 CLI 探测识别设备平台（`POST /api/platform-registry/devices/{device_id}/identify-live`）

### 1. 接口描述
- **功能说明**：登录目标设备在内存中执行该驱动白名单内获批的版本探测命令（如 `show version` / `display version`），匹配识别规则并仅在设备无 `version` 字段时回填版本号；**原始命令输出永不返回或落库**。
- **鉴权与权限**：需具备 `platform:view` 权限及目标设备查看权限。
- **限额与约束**：仅执行只读白名单探测命令；若设备驱动无已批准探测命令返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/devices/{device_id}/identify-live`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 外层固定为 `true` |
| `data.device_id` | `string` | 设备 ID |
| `data.connection_driver` | `string` | 使用的只读探测驱动名 |
| `data.commands` | `string[]` | 获批执行的探测命令列表 |
| `data.source` | `string` | 若解析出版本号则为 `"cli"` |
| `data.version` | `string` | 可选，识别到的软件版本号 |
| `data.success` | `boolean` | 识别是否无冲突 |
| `data.status` | `string` | `MATCHED`、`NO_MATCH` 或 `IDENTIFICATION_CONFLICT` |
| `data.suggestions` | `object[]` | 候选平台档案排名列表 |
| `data.selected` | `object \| null` | 唯一推荐候选对象 |
| `message` | `string` | `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/devices/dev-sw01/identify-live" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/platform-registry/devices/dev-sw01/identify-live")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "device_id": "dev-sw01",
    "connection_driver": "hp_comware",
    "commands": ["display version"],
    "source": "cli",
    "version": "7.1.070",
    "success": true,
    "status": "MATCHED",
    "suggestions": [
      {
        "platform_profile_id": "system-profile-h3c-comware-v7",
        "platform_code": "h3c_comware_v7",
        "score": 1.0
      }
    ],
    "selected": {
      "platform_profile_id": "system-profile-h3c-comware-v7",
      "platform_code": "h3c_comware_v7",
      "score": 1.0
    }
  },
  "message": ""
}
```
- **失败响应示例（502）**：
```json
{
  "detail": {
    "code": "IDENTIFICATION_COMMAND_FAILED",
    "message": "Device identification command failed"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `DEVICE_SCOPE_DENIED` | 设备超出当前用户作用域 |
| `404` | `DEVICE_NOT_FOUND` | 设备不存在 |
| `409` | `IDENTIFICATION_DRIVER_UNSUPPORTED` | 基础连接驱动无已批准探测命令 |
| `502` | `IDENTIFICATION_COMMAND_FAILED` / `IDENTIFICATION_OUTPUT_EMPTY` | 设备探测命令执行失败或返回空输出 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 自动探测设备平台（兼容入口）（`POST /api/devices/{device_id}/platform-detect`）

### 1. 接口描述
- **功能说明**：面向设备侧消费方的统一平台探测入口。若传入 `observations` 则直接走离线规则识别；否则依次尝试实时 SNMP 身份探测（`snmp_live`）→ 已有资产台账版本（`snmp_inventory`）→ 实时 CLI 探测（`cli`）。**不会自动覆写设备厂商或平台绑定**。
- **鉴权与权限**：需具备 `platform:view` 权限及目标设备查看权限。
- **限额与约束**：请求体可选，开启 `extra="forbid"`；`observations` 上限 16 项。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/{device_id}/platform-detect`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `observations` | Body | 否 | `object` | 可选命令回显字典（0..16 项），提供时跳过 SNMP/CLI 探测 |
| `platform_code` | Body | 否 | `string` | 可选限定平台编码，默认 `""`，最大长度 `64` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 外层固定为 `true`（识别结论在 `data.status` 中） |
| `data` | `object` | 识别结果对象（含 `status`、`source`、`version`、`vendor`、`suggestions`、`selected` 等） |
| `message` | `string` | `"Live SNMP identity used; CLI probe skipped"`、`"SNMP inventory version used; CLI probe skipped"` 或 `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/dev-sw01/platform-detect" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/devices/dev-sw01/platform-detect", json_body={})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "device_id": "dev-sw01",
    "source": "snmp_live",
    "source_detail": "live",
    "version": "7.1.070",
    "vendor": "H3C",
    "detected_vendor": "H3C",
    "parser_platform": "h3c_comware_v7",
    "commands": [],
    "success": true,
    "status": "MATCHED",
    "suggestions": [
      {
        "platform_profile_id": "system-profile-h3c-comware-v7",
        "platform_code": "h3c_comware_v7",
        "score": 1.0
      }
    ],
    "selected": {
      "platform_profile_id": "system-profile-h3c-comware-v7",
      "platform_code": "h3c_comware_v7",
      "score": 1.0
    }
  },
  "message": "Live SNMP identity used; CLI probe skipped"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": {
    "code": "DEVICE_NOT_FOUND",
    "message": "Device not found"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `DEVICE_SCOPE_DENIED` | 设备超出当前用户作用域 |
| `404` | `DEVICE_NOT_FOUND` | 设备不存在 |
| `409` | `IDENTIFICATION_DRIVER_UNSUPPORTED` | 回退至 CLI 探测时驱动无获批探测命令 |
| `502` | `IDENTIFICATION_COMMAND_FAILED` / `IDENTIFICATION_OUTPUT_EMPTY` | CLI 探测失败或返回空输出 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新设备平台绑定（兼容入口）（`PUT /api/devices/{device_id}/platform-binding`）

### 1. 接口描述
- **功能说明**：设备域兼容绑定入口，语义与 `POST /api/platform-registry/devices/{device_id}/binding` 完全一致，用于保存或管理员强制变更设备的平台档案绑定。
- **鉴权与权限**：需具备 `platform:bind_device` 权限；`force=true` 与 `allow_version_mismatch=true` 均仅限 `Administrator`。
- **限额与约束**：请求体开启 `extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/devices/{device_id}/platform-binding`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |
| `platform_profile_id` | Body | 是 | `string` | 目标平台档案 ID，长度 `1..128` |
| `lock` | Body | 否 | `boolean` | 是否锁定绑定，默认 `false` |
| `force` | Body | 否 | `boolean` | 强制改绑（仅管理员），默认 `false` |
| `allow_version_mismatch` | Body | 否 | `boolean` | 允许大版本不匹配强绑（仅管理员），默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 更新后的设备绑定记录，含 `compatibility` 与 `platform_profile` |
| `message` | `string` | `"Device platform binding saved"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/devices/dev-sw01/platform-binding" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "platform_profile_id": "system-profile-h3c-comware-v7",
    "lock": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/devices/dev-sw01/platform-binding",
    json_body={"platform_profile_id": "system-profile-h3c-comware-v7", "lock": True},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "dev-sw01",
    "platform_profile_id": "system-profile-h3c-comware-v7",
    "platform": "h3c_comware",
    "platform_locked": 1,
    "compatibility": {
      "status": "PASSED",
      "warnings": [],
      "high_risk_execution_blocked": false
    }
  },
  "message": "Device platform binding saved"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "PLATFORM_VENDOR_MISMATCH",
    "message": "设备厂商与目标平台注册表厂商不一致，请选择同一厂商的平台"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `PLATFORM_REQUIRED` / `PLATFORM_BIND_FAILED` | 缺少档案 ID 或绑定失败 |
| `403` | `DEVICE_SCOPE_DENIED` / `PLATFORM_SCOPE_DENIED` / `PLATFORM_BIND_FORCE_FORBIDDEN` / `PLATFORM_VERSION_OVERRIDE_FORBIDDEN` | 越权或非管理员使用特权参数 |
| `404` | `DEVICE_NOT_FOUND` / `PLATFORM_NOT_FOUND` | 设备或档案不存在 |
| `409` | `PROFILE_ARCHIVED` / `PLATFORM_BINDING_LOCKED` / `PLATFORM_PROFILE_MISMATCH` / `PLATFORM_VENDOR_MISMATCH` / `PLATFORM_VERSION_MISMATCH` | 锁定或厂商/平台/版本不匹配 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 批量绑定设备平台档案（`POST /api/devices/platform-binding/batch`）

### 1. 接口描述
- **功能说明**：原子事务内将 1–200 台设备统一绑定到同一平台档案；任一台设备鉴权失败、已锁定或兼容性不通过则整批回滚，并自动将已绑定设备的 `OPEN` 冲突置为 `RESOLVED`。
- **鉴权与权限**：需具备 `platform:bind_device` 权限及全部目标设备与档案的作用域；`force=true` 与 `allow_version_mismatch=true` 仅限 `Administrator`。
- **限额与约束**：请求体开启 `extra="forbid"`；`device_ids` 数量 `1..200`，禁止空值或重复项。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/platform-binding/batch`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_ids` | Body | 是 | `string[]` | 非空且去重的设备 ID 数组，数量 `1..200` |
| `platform_profile_id` | Body | 是 | `string` | 目标平台档案 ID，长度 `1..128` |
| `lock` | Body | 否 | `boolean` | 是否锁定绑定，默认 `false` |
| `force` | Body | 否 | `boolean` | 强制改绑（仅管理员），默认 `false` |
| `allow_version_mismatch` | Body | 否 | `boolean` | 允许大版本不匹配强绑（仅管理员），默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.success` | `boolean` | 固定为 `true` |
| `data.atomic` | `boolean` | 固定为 `true` |
| `data.device_count` | `integer` | 实际绑定设备数 |
| `data.platform_profile_id` | `string` | 绑定的平台档案 ID |
| `data.platform_code` | `string` | 绑定的平台编码 |
| `data.locked` | `boolean` | 是否全部处于锁定状态 |
| `data.items` | `object[]` | 逐台设备变更明细（`device_id`、`hostname`、`old_platform`、`new_platform`、`old_platform_profile_id`、`compatibility`） |
| `message` | `string` | `"Batch device platform binding saved"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/platform-binding/batch" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "device_ids": ["dev-sw01", "dev-sw02"],
    "platform_profile_id": "system-profile-h3c-comware-v7",
    "lock": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/devices/platform-binding/batch",
    json_body={
        "device_ids": ["dev-sw01", "dev-sw02"],
        "platform_profile_id": "system-profile-h3c-comware-v7",
        "lock": True,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "success": true,
    "atomic": true,
    "device_count": 2,
    "platform_profile_id": "system-profile-h3c-comware-v7",
    "platform_code": "h3c_comware_v7",
    "locked": true,
    "items": [
      {
        "device_id": "dev-sw01",
        "hostname": "sh-core-sw01",
        "old_platform": "h3c_comware",
        "new_platform": "h3c_comware_v7",
        "old_platform_profile_id": null,
        "compatibility": {
          "status": "PASSED",
          "warnings": [],
          "high_risk_execution_blocked": false
        }
      }
    ]
  },
  "message": "Batch device platform binding saved"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "PLATFORM_BINDING_LOCKED",
    "message": "Device dev-sw01 platform binding is immutable after first assignment"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_DEVICE_BATCH` / `DUPLICATE_DEVICE_BATCH` / `PLATFORM_BATCH_BIND_FAILED` | 批次为空/超 200/重复或批量绑定失败 |
| `403` | `DEVICE_SCOPE_DENIED` / `PLATFORM_SCOPE_DENIED` / `PLATFORM_BIND_FORCE_FORBIDDEN` / `PLATFORM_VERSION_OVERRIDE_FORBIDDEN` | 越权或非管理员使用特权参数 |
| `404` | `DEVICE_NOT_FOUND` / `PLATFORM_NOT_FOUND` | 批次中存在不存在的设备或档案 |
| `409` | `PROFILE_ARCHIVED` / `PLATFORM_BINDING_LOCKED` / `PLATFORM_PROFILE_MISMATCH` / `PLATFORM_VENDOR_MISMATCH` / `PLATFORM_VERSION_MISMATCH` | 任一设备锁定或兼容性不通过（整批回滚） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 批量解除设备平台绑定（`POST /api/devices/platform-binding/batch/unbind`）

### 1. 接口描述
- **功能说明**：原子事务内移除 1–200 台设备的显式平台档案绑定（清空 `platform_profile_id`、重置 `platform_source='LEGACY'` 与 `platform_locked=0`），但保留原 `devices.platform` 兼容字段以便恢复连接后重绑。
- **鉴权与权限**：需具备 `platform:bind_device` 权限；解绑已存在绑定属于身份变更，必须由 `Administrator` 传入 `force=true`。
- **限额与约束**：请求体开启 `extra="forbid"`；`device_ids` 数量 `1..200`，禁止空值或重复项。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/platform-binding/batch/unbind`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_ids` | Body | 是 | `string[]` | 非空且去重的设备 ID 数组，数量 `1..200` |
| `force` | Body | 否 | `boolean` | 强制解除已有绑定（仅管理员），默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: application/json`
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.success` | `boolean` | 固定为 `true` |
| `data.atomic` | `boolean` | 固定为 `true` |
| `data.device_count` | `integer` | 解除绑定设备数 |
| `data.unbound` | `boolean` | 固定为 `true` |
| `data.items` | `object[]` | 逐台设备解绑前信息（`device_id`、`hostname`、`old_platform`、`old_platform_profile_id`） |
| `message` | `string` | `"Batch device platform binding removed"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/platform-binding/batch/unbind" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "device_ids": ["dev-sw01", "dev-sw02"],
    "force": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/devices/platform-binding/batch/unbind",
    json_body={
        "device_ids": ["dev-sw01", "dev-sw02"],
        "force": True,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "success": true,
    "atomic": true,
    "device_count": 2,
    "unbound": true,
    "items": [
      {
        "device_id": "dev-sw01",
        "hostname": "sh-core-sw01",
        "old_platform": "h3c_comware",
        "old_platform_profile_id": "system-profile-h3c-comware-v7"
      }
    ]
  },
  "message": "Batch device platform binding removed"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "PLATFORM_BINDING_LOCKED",
    "message": "Device dev-sw01 platform binding requires Administrator force to remove"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_DEVICE_BATCH` / `DUPLICATE_DEVICE_BATCH` / `PLATFORM_BATCH_UNBIND_FAILED` | 批次为空/超 200/重复或批量解绑失败 |
| `403` | `DEVICE_SCOPE_DENIED` / `PLATFORM_BIND_FORCE_FORBIDDEN` | 越权或非管理员传入 `force=true` |
| `404` | `DEVICE_NOT_FOUND` | 批次中存在不存在的设备 |
| `409` | `PLATFORM_BINDING_LOCKED` | 目标设备存在已有绑定且未传 `force=true` |

公共错误码参见 [error-codes.md](../../error-codes.md)。
