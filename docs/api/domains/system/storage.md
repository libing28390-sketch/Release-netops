# 对象存储与路由配置接口

覆盖 `storage_router`（`backend/api/storage.py`，前缀 `/api/storage`，3 个路由）、`storage_usages_router`（`backend/api/storage_usages.py`，前缀 `/api/storage/usages`，3 个路由）与 `storage_providers_router`（`backend/api/storage_providers.py`，前缀 `/api/storage/providers`，6 个路由），共 **12** 个接口。

---

## 获取存储状态与对象计数（`GET /api/storage/status`）

### 1. 接口描述
- **功能说明**：检查 `config_backup` 用途当前解析到的存储后端健康状况，并汇总 `config_snapshots` 与 `pam_sessions` 的对象生命周期计数与最近错误。
- **鉴权与权限**：显式要求 `Viewer` 角色。
- **限额与约束**：最多返回最近 `5` 条 `storage_status = 'ERROR'` 错误记录。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/storage/status`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `backend` | 是 | `string` | 后端类型（如 `s3`、`local`、`unknown`） |
| `provider` | 是 | `string` | 可读描述：`S3-compatible` 或 `Local filesystem` |
| `endpoint` | 是 | `string` | S3 终端地址（脱敏；本地存储为空） |
| `bucket` | 是 | `string` | S3 桶名称（本地存储为空） |
| `status` | 是 | `string` | `ready` 或 `degraded`（不健康或存在 `pending`/`error` 对象时降级） |
| `health_ok` | 是 | `boolean` | 健康检查是否通过 |
| `health_message` | 是 | `string` | 健康检查说明 |
| `checked_at` | 是 | `string` | 检查时间（ISO-8601 UTC） |
| `counts` | 是 | `object` | 生命周期计数：`ready`、`pending`、`error`、`legacy`、`spool` |
| `recent_errors` | 是 | `object[]` | 最近错误列表（每项含 `kind`、`id`、`message`、`updated_at`） |
| `configuration_source` | 是 | `string` | 配置来源（如 `database`、`environment`、`unavailable`） |
| `effective_default_id` | 是 | `string \| null` | 生效的供应商 ID |
| `purpose` | 是 | `string` | 固定为 `"config_backup"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/storage/status" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/storage/status")
print(resp)
```
- **成功响应示例**：
```json
{
  "backend": "s3",
  "provider": "S3-compatible",
  "endpoint": "https://s3.example.invalid",
  "bucket": "nexora-backups",
  "status": "ready",
  "health_ok": true,
  "health_message": "OK",
  "checked_at": "2026-12-29T06:00:00+00:00",
  "counts": { "ready": 120, "pending": 0, "error": 0, "legacy": 0, "spool": 0 },
  "recent_errors": [],
  "configuration_source": "database",
  "effective_default_id": "prov-01",
  "purpose": "config_backup"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [../../error-codes.md](../../error-codes.md)。

---

## 浏览 S3 对象列表（`GET /api/storage/objects`）

### 1. 接口描述
- **功能说明**：分页列出指定 S3 存储供应商配置（或当前生效默认供应商）下的对象路径和目录前缀。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：`page_size` 范围 `1..1000`，默认 `100`；仅支持 `backend == "s3"`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/storage/objects`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Query | 否 | `string \| null` | 存储供应商 ID（最长 128；省略时使用生效默认供应商） |
| `prefix` | Query | 否 | `string` | 对象前缀，默认 `""`（最长 512，禁止空字符） |
| `delimiter` | Query | 否 | `string` | 分隔符，仅允许 `"/"`（默认）或 `""` |
| `continuation_token` | Query | 否 | `string \| null` | 分页续传令牌（最长 4096） |
| `page_size` | Query | 否 | `integer` | 每页对象数，默认 `100`，范围 `1..1000` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `provider_id` | 是 | `string` | 供应商 ID 或 `"environment"` |
| `provider_name` | 是 | `string` | 供应商名称 |
| `endpoint_url` | 是 | `string` | S3 Endpoint URL |
| `bucket` | 是 | `string` | S3 Bucket 名称 |
| `items` | 是 | `object[]` | 对象项数组，每项含 `object_key`、`s3_uri`、`size`、`last_modified` |
| `folders` | 是 | `string[]` | 公共前缀（模拟目录）列表 |
| `next_continuation_token` | 是 | `string \| null` | 下一页续传令牌 |
| `is_truncated` | 是 | `boolean` | 是否还有更多对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/storage/objects?prefix=configs/&page_size=50" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/storage/objects", params={'prefix': 'configs/', 'page_size': 50})
print(resp)
```
- **成功响应示例**：
```json
{
  "provider_id": "environment",
  "provider_name": "Environment",
  "endpoint_url": "https://s3.example.invalid",
  "bucket": "nexora-backups",
  "items": [
    {
      "object_key": "configs/sw01.cfg.gz",
      "s3_uri": "s3://nexora-backups/configs/sw01.cfg.gz",
      "size": 4096,
      "last_modified": "2026-12-29T05:00:00Z"
    }
  ],
  "folders": [],
  "next_continuation_token": null,
  "is_truncated": false
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "Selected storage provider is not S3"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | `Selected storage provider is not S3` | 所选供应商后端不是 S3 |
| `422` | `prefix is invalid` / `delimiter must be '/' or empty` | 查询参数非法 |
| `503` | `S3 listing failed ...` / `S3 object listing is unavailable` | S3 连接、凭据或列举权限异常 |

---

## 读取或下载配置快照对象内容（`GET /api/storage/objects/content`）

### 1. 接口描述
- **功能说明**：从 S3 读取并反序列化配置快照对象（仅限文件名匹配 `*.cfg`、`*.cfg.gz`、`*.cfg.enc`），以纯文本返回或触发附件下载。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：禁止读取非配置快照对象；响应头固定包含 `Cache-Control: no-store` 与 `X-Content-Type-Options: nosniff`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/storage/objects/content`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Query | 否 | `string \| null` | 存储供应商 ID（最长 128） |
| `object_key` | Query | 是 | `string` | 对象键（1..1024 字符，必须为 `.cfg`/`.cfg.gz`/`.cfg.enc`） |
| `download` | Query | 否 | `boolean` | 为 `true` 时添加附件下载头，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: text/plain`、`Cache-Control: no-store`、`X-Content-Type-Options: nosniff`（`download=true` 时额外包含 `Content-Disposition: attachment; filename="<name>.cfg"`）。
- **响应体**：解压/解密后的配置文本（`string`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/storage/objects/content?object_key=configs/sw01.cfg.gz" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/storage/objects/content", params={'object_key': 'configs/sw01.cfg.gz'})
print(resp)
```
- **成功响应示例**：
```text
hostname sh-dc1-core-sw01
```
- **失败响应示例（404）**：
```json
{
  "detail": "Configuration object not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | `Selected storage provider is not S3` | 所选供应商后端不是 S3 |
| `404` | `Configuration object not found` | 指定对象不存在 |
| `422` | `object_key is invalid` / `Only configuration snapshot objects can be read` / `Configuration object content is invalid` | 对象键或内容不合法 |
| `503` | `Configuration object is unavailable` | S3 存储不可用 |

---

## 获取存储用途路由列表（`GET /api/storage/usages`）

### 1. 接口描述
- **功能说明**：查询各业务用途（如 `config_backup`、`pam_recording`）的存储路由绑定及实际解析生效的供应商信息。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/storage/usages`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `items` | 是 | `object[]` | 用途绑定列表，每项含 `purpose`、`label`、`provider_mode`、`provider_id`、`bucket_override`、`key_prefix`、`effective_provider_id`、`effective_provider_name`、`effective_source`、`effective_bucket`、`effective_endpoint_url` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/storage/usages" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/storage/usages")
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "purpose": "config_backup",
      "label": "Config backups",
      "provider_mode": "default",
      "provider_id": null,
      "bucket_override": null,
      "key_prefix": "configs/",
      "effective_provider_id": "environment",
      "effective_provider_name": "Environment",
      "effective_source": "environment",
      "effective_bucket": "nexora-backups",
      "effective_endpoint_url": "https://s3.example.invalid"
    }
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `503` | `Storage usage configuration is unavailable` | 存储用途配置读取失败 |

---

## 更新存储用途路由绑定（`PUT /api/storage/usages/{purpose}`）

### 1. 接口描述
- **功能说明**：修改指定用途（`config_backup` 或 `pam_recording`）的存储路由模式、目标供应商、桶覆盖与对象前缀，并记录 `STORAGE_USAGE_UPDATE` 审计事件。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：`provider_mode` 仅支持 `default`、`environment`、`profile`；为 `profile` 时 `provider_id` 必选且不能为 `environment`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/storage/usages/{purpose}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `purpose` | Path | 是 | `string` | 用途标识（在 `USAGE_PURPOSES` 内，如 `config_backup`、`pam_recording`） |
| `provider_mode` | Body | 否 | `string` | 路由模式：`default`（默认）、`environment` 或 `profile` |
| `provider_id` | Body | 否 | `string \| null` | 目标供应商 ID（`provider_mode="profile"` 时必选） |
| `bucket_override` | Body | 否 | `string \| null` | 覆盖桶名（最多 255 字符，合法 S3 桶名字符） |
| `key_prefix` | Body | 否 | `string` | 安全相对路径前缀（最多 512 字符），默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的单条用途路由对象（字段同 `GET /api/storage/usages` 中 `items[]` 元素）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/storage/usages/config_backup" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"provider_mode":"default","bucket_override":null,"key_prefix":"configs"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/storage/usages/config_backup", json_body={'provider_mode': 'default', 'bucket_override': None, 'key_prefix': 'configs'})
print(resp)
```
- **成功响应示例**：
```json
{
  "purpose": "config_backup",
  "label": "Config backups",
  "provider_mode": "default",
  "provider_id": null,
  "bucket_override": null,
  "key_prefix": "configs",
  "effective_provider_id": "environment",
  "effective_provider_name": "Environment",
  "effective_source": "environment",
  "effective_bucket": "nexora-backups",
  "effective_endpoint_url": "https://s3.example.invalid"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Unsupported storage usage purpose"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | `Storage usage configuration could not be saved` | 数据库保存失败 |
| `404` | `Unsupported storage usage purpose` / `Storage usage purpose not found` | 用途不存在 |
| `409` | `Storage provider is not available` | 外键约束冲突 |
| `422` | `provider_mode ...` / `provider_id ...` / `bucket_override is invalid` / `key_prefix ...` | 参数校验失败或所选供应商不可用 |
| `503` | `Storage usage configuration is unavailable` | 无法解析更新后的路由配置 |

---

## 测试存储用途路由草稿（`POST /api/storage/usages/{purpose}/test`）

### 1. 接口描述
- **功能说明**：在不持久化变更的前提下，测试指定用途路由草稿的连通性与健康检查。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：参数校验规则同 `PUT /api/storage/usages/{purpose}`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/storage/usages/{purpose}/test`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `purpose` | Path | 是 | `string` | 用途标识（`config_backup`、`pam_recording` 等） |
| `provider_mode` | Body | 否 | `string` | 路由模式：`default`、`environment` 或 `profile` |
| `provider_id` | Body | 否 | `string \| null` | 供应商 ID（`profile` 模式必选） |
| `bucket_override` | Body | 否 | `string \| null` | 覆盖桶名 |
| `key_prefix` | Body | 否 | `string` | 相对路径前缀 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `ok` | 是 | `boolean` | 健康检查是否通过 |
| `success` | 是 | `boolean` | 同 `ok` |
| `message` | 是 | `string` | 健康检查结果说明 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/storage/usages/config_backup/test" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"provider_mode":"environment","key_prefix":"configs"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/storage/usages/config_backup/test", json_body={'provider_mode': 'environment', 'key_prefix': 'configs'})
print(resp)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "success": true,
  "message": "OK"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `404` | `Unsupported storage usage purpose` | 不支持的用途 |
| `422` | `provider_mode ...` / `provider_id ...` / `bucket_override is invalid` / `key_prefix ...` | 草稿参数不合法 |

---

## 获取存储供应商列表（`GET /api/storage/providers`）

### 1. 接口描述
- **功能说明**：列出所有已配置的 S3 存储供应商（含环境变量虚拟项）及当前生效的默认供应商信息；Access Key 脱敏返回，Secret Key 永不回显。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/storage/providers`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `items` | 是 | `object[]` | 供应商脱敏对象数组（含 `id`、`name`、`backend`、`endpoint_url`、`bucket`、`region`、`force_path_style`、`verify_tls`、`is_default`、`notes`、`source`、`access_key_id_masked`、`has_access_key`、`has_secret_key`、`created_at`、`updated_at`） |
| `effective_default_id` | 是 | `string \| null` | 当前生效默认供应商 ID |
| `default_source` | 是 | `string` | 默认配置来源 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/storage/providers" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/storage/providers")
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "prov-01",
      "name": "Primary MinIO",
      "backend": "s3",
      "endpoint_url": "https://s3.example.invalid",
      "bucket": "nexora-backups",
      "region": "us-east-1",
      "force_path_style": true,
      "verify_tls": true,
      "is_default": true,
      "notes": "",
      "source": "database",
      "access_key_id_masked": "AKIA••••EXAMPLE",
      "has_access_key": true,
      "has_secret_key": true,
      "created_at": "2026-12-01T00:00:00+00:00",
      "updated_at": "2026-12-01T00:00:00+00:00"
    }
  ],
  "effective_default_id": "prov-01",
  "default_source": "database"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `503` | `Storage provider configuration is unavailable` | 供应商配置读取失败 |

---

## 创建 S3 存储供应商配置（`POST /api/storage/providers`）

### 1. 接口描述
- **功能说明**：新增数据库托管的 S3 存储供应商配置（凭据加密存储），若 `is_default=true` 则自动切换默认供应商并记录审计日志。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：当前仅支持 `backend="s3"`；`endpoint_url` 必须为不含内嵌凭据的 HTTP(S) URL；`access_key_id` 与 `secret_access_key` 不能为空。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/storage/providers`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 供应商名称，长度 `1..128` |
| `backend` | Body | 否 | `string` | 后端类型，固定 `"s3"`（默认） |
| `endpoint_url` | Body | 是 | `string` | HTTP(S) URL，长度 `1..2048`，禁止内嵌账号密码 |
| `bucket` | Body | 是 | `string` | 合法 S3 Bucket 名称，长度 `1..255` |
| `region` | Body | 否 | `string` | 区域，默认 `"us-east-1"`（最长 128） |
| `access_key_id` | Body | 是 | `string` | Access Key ID（最长 512，非空） |
| `secret_access_key` | Body | 是 | `string` | Secret Access Key（最长 4096，非空） |
| `force_path_style` | Body | 否 | `boolean` | 是否强制路径风格，默认 `true` |
| `verify_tls` | Body | 否 | `boolean` | 是否校验证书，默认 `true` |
| `is_default` | Body | 否 | `boolean` | 是否设为默认供应商，默认 `false` |
| `notes` | Body | 否 | `string` | 备注，默认 `""`（最长 2000） |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：创建后的脱敏供应商对象（字段同 `GET /api/storage/providers` 中 `items[]` 元素）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/storage/providers" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"name":"Archive S3","endpoint_url":"https://s3.example.invalid","bucket":"nexora-archive","access_key_id":"<access_key>","secret_access_key":"<secret_key>"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/storage/providers", json_body={'name': 'Archive S3', 'endpoint_url': 'https://s3.example.invalid', 'bucket': 'nexora-archive', 'access_key_id': '<access_key>', 'secret_access_key': '<secret_key>'})
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "prov-02",
  "name": "Archive S3",
  "backend": "s3",
  "endpoint_url": "https://s3.example.invalid",
  "bucket": "nexora-archive",
  "region": "us-east-1",
  "force_path_style": true,
  "verify_tls": true,
  "is_default": false,
  "notes": "",
  "source": "database",
  "access_key_id_masked": "••••••••",
  "has_access_key": true,
  "has_secret_key": true
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Storage provider name or default already exists"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | `Storage provider could not be saved` | 写入失败 |
| `409` | `Storage provider name or default already exists` | 名称或默认约束冲突 |
| `422` | `S3 credentials are required` / `Only the s3 backend is supported` / `endpoint_url ...` / `bucket is invalid` | 校验失败 |
| `503` | `Storage provider configuration is unavailable` | 创建后回读失败 |

---

## 更新 S3 存储供应商配置（`PUT /api/storage/providers/{provider_id}`）

### 1. 接口描述
- **功能说明**：部分更新指定供应商配置（未传字段沿用原值，密钥为空串时保留原密文）；若供应商已被存储对象引用，禁止修改连接参数（endpoint/bucket/region/backend/force_path_style/verify_tls/密钥）。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：参数规则同创建接口。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/storage/providers/{provider_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Path | 是 | `string` | 供应商 ID |
| `name` | Body | 否 | `string \| null` | 名称，长度 `1..128` |
| `backend` | Body | 否 | `string \| null` | 后端类型（仅支持 `s3`） |
| `endpoint_url` | Body | 否 | `string \| null` | Endpoint URL（最长 2048） |
| `bucket` | Body | 否 | `string \| null` | Bucket 名称（最长 255） |
| `region` | Body | 否 | `string \| null` | 区域（最长 128） |
| `access_key_id` | Body | 否 | `string \| null` | 新 Access Key ID（留空保留原值） |
| `secret_access_key` | Body | 否 | `string \| null` | 新 Secret Access Key（留空保留原值） |
| `force_path_style` | Body | 否 | `boolean \| null` | 路径风格开关 |
| `verify_tls` | Body | 否 | `boolean \| null` | TLS 校验开关 |
| `is_default` | Body | 否 | `boolean \| null` | 是否默认 |
| `notes` | Body | 否 | `string \| null` | 备注（最长 2000） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的脱敏供应商对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/storage/providers/prov-02" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"notes":"cold archive"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/storage/providers/prov-02", json_body={'notes': 'cold archive'})
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "prov-02",
  "name": "Archive S3",
  "notes": "cold archive",
  "is_default": false
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Referenced objects are bound to this provider; create a new profile before changing connection settings"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | `Storage provider could not be updated` | 更新失败 |
| `404` | `Storage provider not found` | 供应商不存在 |
| `409` | `Referenced objects are bound to this provider...` / `Storage provider name or default already exists` | 已被对象引用或名称冲突 |
| `422` | `S3 credentials are required` / 字段格式错误 | 校验失败 |
| `503` | `Storage provider configuration is unavailable` | 配置不可用 |

---

## 删除 S3 存储供应商配置（`DELETE /api/storage/providers/{provider_id}`）

### 1. 接口描述
- **功能说明**：删除未被 `config_snapshots`、`pam_sessions` 或 `storage_usage_bindings` 引用的数据库供应商配置。虚拟项 `environment` 不可删除。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/storage/providers/{provider_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Path | 是 | `string` | 待删除供应商 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `ok` | 是 | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/storage/providers/prov-02" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/storage/providers/prov-02")
print(resp)
```
- **成功响应示例**：
```json
{
  "ok": true
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Storage provider is referenced by stored objects"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `400` | `The environment profile cannot be deleted` / `Storage provider could not be deleted` | 不允许删除环境虚拟配置或删除失败 |
| `404` | `Storage provider not found` | 供应商不存在 |
| `409` | `Storage provider is referenced by stored objects` / `Storage provider is referenced by a usage binding` | 仍存在对象或用途引用 |

---

## 测试未保存的 S3 供应商配置（`POST /api/storage/providers/test`）

### 1. 接口描述
- **功能说明**：使用临时传入的 S3 参数与凭据执行连通性健康检查，不落库。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：`access_key_id` 与 `secret_access_key` 必传且非空。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/storage/providers/test`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `backend` | Body | 否 | `string` | 默认 `"s3"` |
| `endpoint_url` | Body | 是 | `string` | HTTP(S) URL（1..2048） |
| `bucket` | Body | 是 | `string` | Bucket 名称（1..255） |
| `region` | Body | 否 | `string` | 区域，默认 `"us-east-1"` |
| `access_key_id` | Body | 是 | `string` | Access Key ID（最长 512） |
| `secret_access_key` | Body | 是 | `string` | Secret Access Key（最长 4096） |
| `force_path_style` | Body | 否 | `boolean` | 默认 `true` |
| `verify_tls` | Body | 否 | `boolean` | 默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `ok` | 是 | `boolean` | 是否通过测试 |
| `success` | 是 | `boolean` | 同 `ok` |
| `message` | 是 | `string` | 测试说明 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/storage/providers/test" \
  -H "Authorization: Bearer <session_token>" \
  -H "Content-Type: application/json" \
  -d '{"endpoint_url":"https://s3.example.invalid","bucket":"nexora-backups","access_key_id":"<access_key>","secret_access_key":"<secret_key>"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/storage/providers/test", json_body={'endpoint_url': 'https://s3.example.invalid', 'bucket': 'nexora-backups', 'access_key_id': '<access_key>', 'secret_access_key': '<secret_key>'})
print(resp)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "success": true,
  "message": "OK"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `422` | `S3 credentials are required` / 字段格式错误 | 参数校验失败 |

---

## 测试已保存的 S3 供应商配置（`POST /api/storage/providers/{provider_id}/test`）

### 1. 接口描述
- **功能说明**：对已保存的供应商配置（或虚拟 `environment` 项）执行连通性健康检查。
- **鉴权与权限**：显式要求 `Administrator` 角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/storage/providers/{provider_id}/test`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Path | 是 | `string` | 供应商 ID 或 `"environment"` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"ok": boolean, "success": boolean, "message": string}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/storage/providers/environment/test" \
  -H "Authorization: Bearer <session_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/storage/providers/environment/test")
print(resp)
```
- **成功响应示例**：
```json
{
  "ok": true,
  "success": true,
  "message": "OK"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误说明 | 说明 |
|---|---|---|
| `404` | `Storage provider not found` | 供应商不存在 |
| `503` | `Storage provider configuration is unavailable` | 供应商配置读取或解密失败 |
