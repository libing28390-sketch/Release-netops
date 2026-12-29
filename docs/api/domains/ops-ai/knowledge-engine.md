# 知识引擎 API（Knowledge Engine）

本文件覆盖 Nexora 知识引擎 V1 的全部 **59 个唯一挂载路由**（9 个子路由模块，统一挂载于 `/api` 前缀下）。

- 认证、会话、RBAC 权限与租户隔离约定参见 [authentication.md](../../authentication.md)。
- 公共 HTTP 状态码、统一错误信封（`{"success": false, "error": {"code": ..., "message": ..., "request_id": ...}, "detail": ...}`）参见 [error-codes.md](../../error-codes.md)。
- 知识引擎边界说明：契约标识为 `nxa.kb.v1`，唯一支持前缀为 `/api/knowledge`；多处写接口启用 `extra="forbid"` 严格字段校验，拒绝未知字段；涉及斜杠别名的列表/创建接口在对应 `### 2. 请求说明` 中标注。

> **模块概览**：
> - 契约清单：`GET /api/knowledge`（1 个）
> - 知识源注册表：`/api/knowledge/sources/*`（14 个）
> - 知识评估与观测：`/api/knowledge/evaluation/*`（4 个）
> - 浏览器 UAT 签核：`/api/knowledge/uat/*`（3 个）
> - 检索追踪：`/api/knowledge/retrieval-traces/*`（2 个）
> - 文档生命周期与版本：`/api/knowledge/documents/*`（7 个）
> - 产品目录与别名：`/api/knowledge/catalog/*`（10 个）
> - 自定义集合：`/api/knowledge/collections/*`（5 个）
> - 摄取与导入作业：`/api/knowledge/ingestion/*`（13 个）

---

## 获取知识引擎契约清单（`GET /api/knowledge`）

### 1. 接口描述
- **功能说明**：返回知识引擎 V1 对外契约清单与资源组列表，用于客户端能力发现与边界确认。
- **鉴权与权限**：无额外 RBAC 权限校验（受全局 API 网关/中间件策略约束）。
- **限额与约束**：只读幂等接口，无分页或请求体。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：直出契约 JSON 对象（无 `success` 外壳）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `contract` | `string` | 契约标识，固定为 `"nxa.kb.v1"` |
| `version` | `string` | 契约版本，固定为 `"1.0"` |
| `canonical_prefix` | `string` | 规范挂载前缀，固定为 `"/api/knowledge"` |
| `compatibility_prefix` | `string \| null` | 兼容前缀，当前固定为 `null` |
| `compatibility_policy` | `string` | 兼容策略，固定为 `"single_supported_boundary"` |
| `v1_ai_prefix` | `string` | 关联 AI V1 前缀，固定为 `"/api/v1/ai"` |
| `v1_ai_contract` | `string` | 关联 AI 契约标识，固定为 `"nxa.ai.v1"` |
| `resource_groups` | `string[]` | 支持的资源组：`sources`、`documents`、`catalog`、`collections`、`ingestion`、`evaluation`、`retrieval-traces` |
| `request_id_header` | `string` | 链路追踪请求头名，固定为 `"X-Request-ID"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge")
print(resp)
```
- **成功响应示例**：
```json
{
  "contract": "nxa.kb.v1",
  "version": "1.0",
  "canonical_prefix": "/api/knowledge",
  "compatibility_prefix": null,
  "compatibility_policy": "single_supported_boundary",
  "v1_ai_prefix": "/api/v1/ai",
  "v1_ai_contract": "nxa.ai.v1",
  "resource_groups": [
    "sources",
    "documents",
    "catalog",
    "collections",
    "ingestion",
    "evaluation",
    "retrieval-traces"
  ],
  "request_id_header": "X-Request-ID"
}
```
- **失败响应示例（500）**：
```json
{
  "success": false,
  "error": {
    "code": "API_ERROR",
    "message": "请求失败",
    "request_id": "req_kb_contract_01"
  },
  "detail": "请求失败"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询知识源列表（`GET /api/knowledge/sources`）

### 1. 接口描述
- **功能说明**：分页查询当前租户可见的知识源注册表摘要记录，支持状态过滤与白名单排序。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限；跨租户指定未授权 `tenant_id` 会被阻断。
- **限额与约束**：`page_size` 范围 `1..100`；列表项仅返回 `SOURCE_SUMMARY_FIELDS` 投影字段，不含完整 `metadata` 与 `collection_policy`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/sources`（同时注册尾斜杠别名 `GET /api/knowledge/sources/`）
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `status` | Query | 否 | `string` | 状态过滤，默认 `"all"`，最大 32 字符 |
| `tenant_id` | Query | 否 | `string \| null` | 指定租户 ID 过滤，最大 128 字符 |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小值 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `sort_by` | Query | 否 | `string` | 排序字段，默认 `"updated_at"`，允许值：`updated_at`、`created_at`、`name`、`status`、`source_type`、`trust_level` |
| `sort_order` | Query | 否 | `string` | 排序方向，默认 `"desc"`，匹配 `asc` / `desc`（忽略大小写） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object[], "message": "", "meta": object}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object[]` | 知识源摘要数组，字段包含 `id`、`tenant_id`、`source_type`、`source_kind`、`name`、`description`、`canonical_url`、`allowed_host`、`trust_level`、`status`、`fetch_enabled`、`validation_status`、`created_at`、`updated_at` |
| `message` | `string` | 提示信息，默认为空串 |
| `meta` | `object` | 含 `pagination`（`page`、`page_size`、`total`、`total_pages`、`sort_by`、`sort_order`）与生效 `filters` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/sources?status=active&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/sources", params={"status": "active", "page": "1", "page_size": "20"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "src_01",
      "tenant_id": "tenant-default",
      "source_type": "official_vendor",
      "source_kind": "product_page",
      "name": "H3C S6850 文档",
      "description": "官方产品命令参考",
      "canonical_url": "https://docs.example.com/s6850",
      "allowed_host": "docs.example.com",
      "trust_level": "official",
      "status": "active",
      "fetch_enabled": true,
      "validation_status": "valid",
      "created_at": "2026-12-01T08:00:00Z",
      "updated_at": "2026-12-20T09:00:00Z"
    }
  ],
  "message": "",
  "meta": {
    "pagination": {
      "page": 1,
      "page_size": 20,
      "total": 1,
      "total_pages": 1,
      "sort_by": "updated_at",
      "sort_order": "desc"
    },
    "filters": { "status": "active" }
  }
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "TENANT_SCOPE_DENIED",
    "message": "Request tenant is outside the authenticated tenant scope",
    "request_id": "req_src_list_01"
  },
  "detail": "Request tenant is outside the authenticated tenant scope"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `TENANT_SCOPE_DENIED` | 请求的 `tenant_id` 超出认证用户租户范围 |
| `403` | `SOURCE_PERMISSION_DENIED` | 缺乏知识源读取权限 |
| `500` | `SOURCE_REGISTRY_ERROR` | 知识源注册表操作发生未预期内部错误 |

---

## 创建知识源（`POST /api/knowledge/sources`）

### 1. 接口描述
- **功能说明**：在知识源注册表中创建一条新的知识源记录，校验 URL 规范性（仅限 HTTPS 443）、来源分类与防敏感字段规则。
- **鉴权与权限**：需登录并拥有 `knowledge_source:create` 权限。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；`metadata` 上限 256 KiB；禁止携带密码/Token/Cookie 等敏感键名或凭据值。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/sources`（同时注册尾斜杠别名 `POST /api/knowledge/sources/`）
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_type` | Body | 是 | `string` | 来源类型（1..64 字符），如 `official_vendor`、`official_product`、`enterprise`、`internal`、`user_upload`、`api` |
| `source_kind` | Body | 否 | `string \| null` | 来源子类（1..64 字符），须与 `source_type` 兼容 |
| `canonical_url` | Body | 是 | `string` | 规范 HTTPS URL（8..4096 字符），禁含 userinfo、query、fragment、非 443 端口及通配域名 |
| `allowed_host` | Body | 否 | `string \| null` | 允许抓取主机名（1..255 字符） |
| `name` | Body | 否 | `string` | 显示名称，默认 `""`，最大 256 字符 |
| `description` | Body | 否 | `string` | 描述信息，默认 `""`，最大 4000 字符 |
| `trust_level` | Body | 否 | `string \| null` | 信任级别（最大 32 字符），如 `official`、`reviewed`、`internal`、`untrusted` |
| `collection_policy` | Body | 否 | `object \| null` | 采集策略对象（`http_methods` 仅限 `GET`/`HEAD`、`user_agent`、`robots_policy`、`retry_policy` 等） |
| `metadata` | Body | 否 | `object` | 扩展元数据对象，默认 `{}`，序列化后上限 256 KiB，禁止敏感字段 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Source registry record created"}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 知识源 ID |
| `tenant_id` | `string` | 归属租户 ID |
| `source_type` | `string` | 来源类型 |
| `source_kind` | `string` | 来源子类 |
| `canonical_url` | `string` | 规范 URL |
| `allowed_host` | `string` | 允许主机名 |
| `allowed_scheme` | `string` | 固定为 `"https"` |
| `allowed_port` | `integer` | 固定为 `443` |
| `host_match_mode` | `string` | 固定为 `"exact"` |
| `trust_level` | `string` | 信任级别 |
| `collection_policy` | `object` | 归一化采集策略 |
| `metadata` | `object` | 元数据对象 |
| `validation` | `object` | 最近校验详情 |
| `validation_status` | `string` | 校验状态（初始 `"unvalidated"`） |
| `fetch_enabled` | `boolean` | 是否允许抓取 |
| `policy_version` | `integer` | 策略版本号 |
| `policy_hash` | `string` | 策略哈希 |
| `status` | `string` | 注册状态（初始 `"draft"`） |
| `source_document_id` | `string` | 关联源文档 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/sources" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "source_type": "official_vendor",
    "source_kind": "product_page",
    "canonical_url": "https://docs.example.com/s6850",
    "name": "H3C S6850 文档",
    "trust_level": "official"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/sources",
    json_body={
        "source_type": "official_vendor",
        "source_kind": "product_page",
        "canonical_url": "https://docs.example.com/s6850",
        "name": "H3C S6850 文档",
        "trust_level": "official",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "src_01",
    "tenant_id": "tenant-default",
    "source_type": "official_vendor",
    "source_kind": "product_page",
    "canonical_url": "https://docs.example.com/s6850",
    "allowed_host": "docs.example.com",
    "allowed_scheme": "https",
    "allowed_port": 443,
    "host_match_mode": "exact",
    "trust_level": "official",
    "collection_policy": {},
    "metadata": {},
    "validation": {},
    "validation_status": "unvalidated",
    "fetch_enabled": false,
    "policy_version": 1,
    "policy_hash": "a1b2c3d4",
    "status": "draft",
    "source_document_id": "src_01"
  },
  "message": "Source registry record created"
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "SOURCE_URL_CONFLICT",
    "message": "A source with this canonical URL already exists",
    "request_id": "req_src_create_01"
  },
  "detail": "A source with this canonical URL already exists"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_URL` | URL 缺失主机名、非法端口或非法 IDNA |
| `400` | `URL_SCHEME_FORBIDDEN` / `URL_PORT_FORBIDDEN` | 仅允许 `https` 与端口 `443` |
| `400` | `URL_USERINFO_FORBIDDEN` / `URL_QUERY_FORBIDDEN` / `URL_FRAGMENT_FORBIDDEN` | 规范源 URL 禁含 userinfo、query 或 fragment |
| `400` | `WILDCARD_HOST_FORBIDDEN` / `URL_PATH_ENCODING_FORBIDDEN` | 禁止通配主机与编码路径分隔符 |
| `400` | `UNKNOWN_SOURCE_TYPE` / `UNKNOWN_SOURCE_KIND` / `SOURCE_TYPE_KIND_MISMATCH` | 来源类型或子类不在白名单或不兼容 |
| `400` | `INVALID_METADATA` / `METADATA_TOO_LARGE` / `SECRET_FIELD_FORBIDDEN` / `SECRET_VALUE_FORBIDDEN` | 元数据非法、超 256 KiB 或含敏感内容 |
| `400` | `INVALID_COLLECTION_POLICY` / `HTTP_METHOD_FORBIDDEN` / `HTTP_METHOD_DUPLICATE` / `INVALID_USER_AGENT` / `PARSER_PIN_REQUIRED` / `INVALID_ROBOTS_POLICY` / `INVALID_RETRY_POLICY` / `RETRY_POLICY_FORBIDDEN` | 采集策略字段不合法 |
| `403` | `SOURCE_PERMISSION_DENIED` | 缺乏创建权限 |
| `409` | `SOURCE_URL_CONFLICT` | 同一 `canonical_url` 已存在 |
| `503` | `ALLOWLIST_UNAVAILABLE` | 官方来源白名单暂不可用 |
| `500` | `SOURCE_REGISTRY_ERROR` | 注册表内部异常 |

---

## 获取知识源详情（`GET /api/knowledge/sources/{source_id}`）

### 1. 接口描述
- **功能说明**：按知识源 ID 返回完整知识源记录（含 `collection_policy`、`metadata`、`validation` 等）。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限，且受租户范围校验。
- **限额与约束**：`source_id` 长度 `1..128`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/sources/{source_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_id` | Path | 是 | `string` | 知识源 ID，长度 `1..128` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`，其中 `data` 字段同 `POST /api/knowledge/sources` 返回对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/sources/src_01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/sources/src_01")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "src_01",
    "tenant_id": "tenant-default",
    "source_type": "official_vendor",
    "source_kind": "product_page",
    "canonical_url": "https://docs.example.com/s6850",
    "allowed_host": "docs.example.com",
    "trust_level": "official",
    "status": "active",
    "validation_status": "valid",
    "fetch_enabled": true
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "SOURCE_NOT_FOUND",
    "message": "Source was not found",
    "request_id": "req_src_get_01"
  },
  "detail": "Source was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `SOURCE_PERMISSION_DENIED` / `TENANT_SCOPE_DENIED` | 权限或租户范围不足 |
| `404` | `SOURCE_NOT_FOUND` | 知识源不存在或不在当前租户范围内 |
| `500` | `SOURCE_REGISTRY_ERROR` | 注册表内部异常 |

---

## 部分更新知识源（`PATCH /api/knowledge/sources/{source_id}`）

### 1. 接口描述
- **功能说明**：更新指定知识源的 URL、名称、描述、信任等级、采集策略或元数据，支持 `expected_updated_at` 乐观并发检查。
- **鉴权与权限**：需登录并拥有 `knowledge_source:update` 权限。
- **限额与约束**：仅提交传入字段（`exclude_unset=True`）；启用 `extra="forbid"`；变更字段同样执行 URL 与敏感内容校验。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/knowledge/sources/{source_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_id` | Path | 是 | `string` | 知识源 ID，长度 `1..128` |
| `canonical_url` | Body | 否 | `string \| null` | 规范 HTTPS URL，长度 `8..4096` |
| `name` | Body | 否 | `string \| null` | 知识源名称，最大 256 字符 |
| `description` | Body | 否 | `string \| null` | 描述信息，最大 4000 字符 |
| `trust_level` | Body | 否 | `string \| null` | 信任等级，最大 32 字符 |
| `collection_policy` | Body | 否 | `object \| null` | 采集策略对象 |
| `metadata` | Body | 否 | `object \| null` | 元数据对象，上限 256 KiB |
| `expected_updated_at` | Body | 否 | `string \| null` | 乐观锁期望更新时间，最大 128 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Source registry record updated"}`，`data` 为更新后的知识源完整对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://198.51.100.10/api/knowledge/sources/src_01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "H3C S6850 V2 文档", "description": "补充 V2 版本参考"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/knowledge/sources/src_01",
    json_body={"name": "H3C S6850 V2 文档", "description": "补充 V2 版本参考"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "src_01",
    "name": "H3C S6850 V2 文档",
    "description": "补充 V2 版本参考",
    "status": "active",
    "validation_status": "valid",
    "fetch_enabled": true
  },
  "message": "Source registry record updated"
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "SOURCE_URL_CONFLICT",
    "message": "A source with this canonical URL already exists",
    "request_id": "req_src_patch_01"
  },
  "detail": "A source with this canonical URL already exists"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_URL` / `INVALID_COLLECTION_POLICY` / `SECRET_FIELD_FORBIDDEN` / `METADATA_TOO_LARGE` | 字段校验未通过（完整列表同创建接口） |
| `403` | `SOURCE_PERMISSION_DENIED` | 无更新权限 |
| `404` | `SOURCE_NOT_FOUND` | 知识源不存在 |
| `409` | `SOURCE_URL_CONFLICT` | 目标 `canonical_url` 与其他记录冲突 |
| `500` | `SOURCE_REGISTRY_ERROR` | 注册表内部异常 |

---

## 更新知识源（PUT 别名）（`PUT /api/knowledge/sources/{source_id}`）

### 1. 接口描述
- **功能说明**：与 `PATCH /api/knowledge/sources/{source_id}` 共享同一处理函数与请求体模型，用于兼容使用 `PUT` 方法的调用方。
- **鉴权与权限**：需登录并拥有 `knowledge_source:update` 权限。
- **限额与约束**：语义与参数约束同 `PATCH /api/knowledge/sources/{source_id}`（仍按 `exclude_unset=True` 更新）。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/knowledge/sources/{source_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_id` | Path | 是 | `string` | 知识源 ID，长度 `1..128` |
| `canonical_url` | Body | 否 | `string \| null` | 规范 HTTPS URL，长度 `8..4096` |
| `name` | Body | 否 | `string \| null` | 知识源名称，最大 256 字符 |
| `description` | Body | 否 | `string \| null` | 描述信息，最大 4000 字符 |
| `trust_level` | Body | 否 | `string \| null` | 信任等级，最大 32 字符 |
| `collection_policy` | Body | 否 | `object \| null` | 采集策略对象 |
| `metadata` | Body | 否 | `object \| null` | 元数据对象，上限 256 KiB |
| `expected_updated_at` | Body | 否 | `string \| null` | 乐观锁期望更新时间，最大 128 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Source registry record updated"}`，`data` 为更新后的知识源完整对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://198.51.100.10/api/knowledge/sources/src_01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "H3C S6850 V2 文档"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/knowledge/sources/src_01", json_body={"name": "H3C S6850 V2 文档"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "src_01",
    "name": "H3C S6850 V2 文档",
    "status": "active",
    "validation_status": "valid"
  },
  "message": "Source registry record updated"
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "SOURCE_NOT_FOUND",
    "message": "Source was not found",
    "request_id": "req_src_put_01"
  },
  "detail": "Source was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_URL` / `INVALID_COLLECTION_POLICY` / `SECRET_FIELD_FORBIDDEN` | 字段校验未通过 |
| `403` | `SOURCE_PERMISSION_DENIED` | 无更新权限 |
| `404` | `SOURCE_NOT_FOUND` | 知识源不存在 |
| `409` | `SOURCE_URL_CONFLICT` | 目标 URL 冲突 |
| `500` | `SOURCE_REGISTRY_ERROR` | 注册表内部异常 |

---

## 校验知识源（`POST /api/knowledge/sources/{source_id}/validate`）

### 1. 接口描述
- **功能说明**：对指定知识源执行官方白名单及合规性校验，并将结果写回 `source_validation_status` 与 `metadata.validation`。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限。
- **限额与约束**：无请求体；官方来源类（`_OFFICIAL_KINDS`）必须命中官方白名单，否则返回 `valid: false`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/sources/{source_id}/validate`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_id` | Path | 是 | `string` | 知识源 ID，长度 `1..128` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Source validation completed"}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `valid` | `boolean` | 校验是否通过 |
| `canonical_url` | `string` | 被校验的规范 URL |
| `source_kind` | `string` | 来源子类 |
| `matched_catalog` | `object` | 命中的官方目录/白名单信息 |
| `reasons` | `string[]` | 未通过原因列表 |
| `error_code` | `string` | 失败时为 `"OFFICIAL_SOURCE_NOT_ALLOWLISTED"`，通过时为 `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/sources/src_01/validate" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/knowledge/sources/src_01/validate")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "valid": true,
    "canonical_url": "https://docs.example.com/s6850",
    "source_kind": "product_page",
    "matched_catalog": { "host": "docs.example.com" },
    "reasons": [],
    "error_code": ""
  },
  "message": "Source validation completed"
}
```
- **失败响应示例（503）**：
```json
{
  "success": false,
  "error": {
    "code": "ALLOWLIST_UNAVAILABLE",
    "message": "Official source allowlist is unavailable",
    "request_id": "req_src_val_01"
  },
  "detail": "Official source allowlist is unavailable"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `SOURCE_PERMISSION_DENIED` | 权限不足 |
| `404` | `SOURCE_NOT_FOUND` | 知识源不存在 |
| `503` | `ALLOWLIST_UNAVAILABLE` | 官方白名单不可用 |
| `500` | `SOURCE_REGISTRY_ERROR` | 注册表内部异常 |

---

## 启用知识源（`POST /api/knowledge/sources/{source_id}/enable`）

### 1. 接口描述
- **功能说明**：先执行一次知识源校验，校验通过后将其状态置为 `active`、生命周期状态置为 `published`。
- **鉴权与权限**：需登录并拥有 `knowledge_source:update` 权限。
- **限额与约束**：无请求体；若校验未通过将拒绝启用并返回 `409 SOURCE_VALIDATION_FAILED`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/sources/{source_id}/enable`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_id` | Path | 是 | `string` | 知识源 ID，长度 `1..128` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Source enabled"}`，`data` 为启用后的知识源完整对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/sources/src_01/enable" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/knowledge/sources/src_01/enable")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "src_01",
    "status": "active",
    "lifecycle_status": "published",
    "validation_status": "valid",
    "fetch_enabled": true
  },
  "message": "Source enabled"
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "SOURCE_VALIDATION_FAILED",
    "message": "Source validation failed",
    "request_id": "req_src_en_01"
  },
  "detail": "Source validation failed"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `SOURCE_PERMISSION_DENIED` | 无更新权限 |
| `404` | `SOURCE_NOT_FOUND` | 知识源不存在 |
| `409` | `SOURCE_VALIDATION_FAILED` | 启用前校验未通过，详情见 `error.details` |
| `500` | `SOURCE_REGISTRY_ERROR` | 注册表内部异常 |

---

## 禁用知识源（`POST /api/knowledge/sources/{source_id}/disable`）

### 1. 接口描述
- **功能说明**：将指定知识源状态与生命周期状态置为 `disabled`，停止后续抓取采集。
- **鉴权与权限**：需登录并拥有 `knowledge_source:update` 权限。
- **限额与约束**：请求体可选；`reason` 最大 2000 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/sources/{source_id}/disable`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_id` | Path | 是 | `string` | 知识源 ID，长度 `1..128` |
| `reason` | Body | 否 | `string` | 禁用原因，默认 `""`，最大 2000 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Source disabled"}`，`data` 为禁用后的知识源完整对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/sources/src_01/disable" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"reason": "官方链接已迁移"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/knowledge/sources/src_01/disable", json_body={"reason": "官方链接已迁移"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "src_01",
    "status": "disabled",
    "lifecycle_status": "disabled",
    "fetch_enabled": false
  },
  "message": "Source disabled"
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "SOURCE_NOT_FOUND",
    "message": "Source was not found",
    "request_id": "req_src_dis_01"
  },
  "detail": "Source was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `SOURCE_PERMISSION_DENIED` | 无更新权限 |
| `404` | `SOURCE_NOT_FOUND` | 知识源不存在 |
| `500` | `SOURCE_REGISTRY_ERROR` | 注册表内部异常 |

---

## 删除（归档）知识源（`DELETE /api/knowledge/sources/{source_id}`）

### 1. 接口描述
- **功能说明**：软删除指定知识源，底层复用禁用逻辑将状态置为 `disabled` 并记录原因（默认 `"deleted"`）。
- **鉴权与权限**：需登录并拥有 `knowledge_source:delete` 权限。
- **限额与约束**：请求体可选；`reason` 最大 2000 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/knowledge/sources/{source_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_id` | Path | 是 | `string` | 知识源 ID，长度 `1..128` |
| `reason` | Body | 否 | `string` | 删除/归档原因，默认 `""`，最大 2000 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Source archived as deleted"}`，`data` 为归档后的知识源完整对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://198.51.100.10/api/knowledge/sources/src_01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"reason": "不再维护"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/knowledge/sources/src_01", json_body={"reason": "不再维护"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "src_01",
    "status": "disabled",
    "lifecycle_status": "disabled",
    "fetch_enabled": false
  },
  "message": "Source archived as deleted"
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "SOURCE_NOT_FOUND",
    "message": "Source was not found",
    "request_id": "req_src_del_01"
  },
  "detail": "Source was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `SOURCE_PERMISSION_DENIED` | 无删除权限 |
| `404` | `SOURCE_NOT_FOUND` | 知识源不存在 |
| `500` | `SOURCE_REGISTRY_ERROR` | 注册表内部异常 |

---

## 查询知识源版本列表（`GET /api/knowledge/sources/{source_id}/versions`）

### 1. 接口描述
- **功能说明**：分页查询指定知识源的采集版本摘要列表（`SOURCE_VERSION_SUMMARY_FIELDS`）。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限。
- **限额与约束**：`page_size` 范围 `1..100`；不返回原始内容正文。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/sources/{source_id}/versions`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_id` | Path | 是 | `string` | 知识源 ID，长度 `1..128` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小值 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `sort_by` | Query | 否 | `string` | 排序字段，默认 `"fetched_at"`，允许值：`fetched_at`、`created_at`、`status`、`byte_size`、`id` |
| `sort_order` | Query | 否 | `string` | 排序方向，默认 `"desc"`，匹配 `asc` / `desc` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object[], "message": "", "meta": object}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `data` | `object[]` | 版本摘要数组，含 `id`、`tenant_id`、`source_registry_id`、`fetched_at`、`content_hash`、`byte_size`、`parser_name`、`parser_version`、`source_etag`、`source_last_modified`、`fetch_url`、`response_content_type`、`http_status`、`verification_method`、`error_code`、`status`、`created_at`、`updated_at` |
| `meta` | `object` | 分页元数据（`pagination`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/sources/src_01/versions?page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/sources/src_01/versions", params={"page": "1", "page_size": "20"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "srcv_01",
      "tenant_id": "tenant-default",
      "source_registry_id": "src_01",
      "fetched_at": "2026-12-20T09:00:00Z",
      "content_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
      "byte_size": 1024,
      "parser_name": "html",
      "parser_version": "1.0",
      "http_status": 200,
      "status": "fetched"
    }
  ],
  "message": "",
  "meta": {
    "pagination": {
      "page": 1,
      "page_size": 20,
      "total": 1,
      "total_pages": 1,
      "sort_by": "fetched_at",
      "sort_order": "desc"
    },
    "filters": {}
  }
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "SOURCE_NOT_FOUND",
    "message": "Source was not found",
    "request_id": "req_src_vers_01"
  },
  "detail": "Source was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `SOURCE_PERMISSION_DENIED` | 权限不足 |
| `404` | `SOURCE_NOT_FOUND` | 知识源不存在 |
| `500` | `SOURCE_REGISTRY_ERROR` | 注册表内部异常 |

---

## 查询知识源刷新观测记录（`GET /api/knowledge/sources/{source_id}/refresh-observations`）

### 1. 接口描述
- **功能说明**：分页查询指定知识源的刷新探测观测摘要（`REFRESH_OBSERVATION_SUMMARY_FIELDS`）。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限。
- **限额与约束**：`limit` 与 `page_size` 范围均为 `1..200`，实际页大小取 `min(page_size, limit)`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/sources/{source_id}/refresh-observations`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_id` | Path | 是 | `string` | 知识源 ID，长度 `1..128` |
| `limit` | Query | 否 | `integer` | 拉取上限，默认 `50`，范围 `1..200` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小值 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `50`，范围 `1..200` |
| `sort_by` | Query | 否 | `string` | 排序字段，默认 `"checked_at"`，允许值：`checked_at`、`created_at`、`outcome`、`detection_type`、`http_status` |
| `sort_order` | Query | 否 | `string` | 排序方向，默认 `"desc"`，匹配 `asc` / `desc` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object[], "message": "", "meta": object}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `data` | `object[]` | 观测摘要数组，含 `id`、`tenant_id`、`source_registry_id`、`source_version_id`、`checked_at`、`request_method`、`http_status`、`outcome`、`content_hash`、`byte_size`、`source_etag`、`source_last_modified`、`fetch_url`、`response_content_type`、`error_code`、`detection_type`、`replacement_url`、`version_signal` |
| `meta` | `object` | 分页元数据（`pagination`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/sources/src_01/refresh-observations?limit=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/sources/src_01/refresh-observations", params={"limit": "50"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "obs_01",
      "tenant_id": "tenant-default",
      "source_registry_id": "src_01",
      "checked_at": "2026-12-20T09:00:00Z",
      "request_method": "HEAD",
      "http_status": 304,
      "outcome": "unchanged",
      "detection_type": "etag"
    }
  ],
  "message": "",
  "meta": {
    "pagination": {
      "page": 1,
      "page_size": 50,
      "total": 1,
      "total_pages": 1,
      "sort_by": "checked_at",
      "sort_order": "desc"
    },
    "filters": {}
  }
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "SOURCE_NOT_FOUND",
    "message": "Source was not found",
    "request_id": "req_src_obs_01"
  },
  "detail": "Source was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `SOURCE_PERMISSION_DENIED` | 权限不足 |
| `404` | `SOURCE_NOT_FOUND` | 知识源不存在 |
| `500` | `SOURCE_REGISTRY_ERROR` | 注册表内部异常 |

---

## 获取知识源刷新状态（`GET /api/knowledge/sources/{source_id}/refresh-status`）

### 1. 接口描述
- **功能说明**：汇总返回指定知识源的新鲜度状态、最近检查结果、观测统计计数与最新版本摘要。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/sources/{source_id}/refresh-status`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_id` | Path | 是 | `string` | 知识源 ID，长度 `1..128` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `source_id` | `string` | 知识源 ID |
| `tenant_id` | `string` | 租户 ID |
| `registry_status` | `string` | 注册状态 |
| `validation_status` | `string` | 校验状态 |
| `fetch_enabled` | `boolean` | 是否允许抓取 |
| `freshness_status` | `string` | 新鲜度状态 |
| `last_checked_at` | `string \| null` | 最近检查时间 |
| `last_outcome` | `string \| null` | 最近检测结果 |
| `last_detection_type` | `string \| null` | 最近检测类型 |
| `last_error_code` | `string \| null` | 最近错误码 |
| `last_content_hash` | `string \| null` | 最近内容哈希 |
| `last_source_version_id` | `string \| null` | 最近源版本 ID |
| `last_http_status` | `integer \| null` | 最近 HTTP 状态码 |
| `observation_count` | `integer` | 观测总次数 |
| `counts` | `object` | 各结果维度计数 |
| `latest_version` | `object \| null` | 最新源版本摘要 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/sources/src_01/refresh-status" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/sources/src_01/refresh-status")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "source_id": "src_01",
    "tenant_id": "tenant-default",
    "registry_status": "active",
    "validation_status": "valid",
    "fetch_enabled": true,
    "freshness_status": "fresh",
    "last_checked_at": "2026-12-20T09:00:00Z",
    "last_outcome": "unchanged",
    "last_detection_type": "etag",
    "last_error_code": "",
    "last_content_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "last_source_version_id": "srcv_01",
    "last_http_status": 304,
    "observation_count": 3,
    "counts": { "unchanged": 2, "changed": 1 },
    "latest_version": { "id": "srcv_01", "status": "fetched" }
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "SOURCE_NOT_FOUND",
    "message": "Source was not found",
    "request_id": "req_src_rs_01"
  },
  "detail": "Source was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `SOURCE_PERMISSION_DENIED` | 权限不足 |
| `404` | `SOURCE_NOT_FOUND` | 知识源不存在 |
| `500` | `SOURCE_REGISTRY_ERROR` | 注册表内部异常 |

---

## 记录知识源版本（`POST /api/knowledge/sources/{source_id}/versions`）

### 1. 接口描述
- **功能说明**：为已激活且校验通过的知识源手工/回调登记一条版本事实记录，校验内容哈希与字节大小一致性。
- **鉴权与权限**：需登录并拥有 `knowledge_source:create` 权限。
- **限额与约束**：知识源必须处于 `active` 且通过校验；`content` 与 `byte_size` 上限 `100,000,000`；`content_hash` 必须为 64 位十六进制 SHA-256。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/sources/{source_id}/versions`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_id` | Path | 是 | `string` | 知识源 ID，长度 `1..128` |
| `content_hash` | Body | 否 | `string \| null` | 64 位 SHA-256 摘要（正则 `^[0-9a-fA-F]{64}$`） |
| `content` | Body | 否 | `string \| null` | 原始内容，最大 100,000,000 字符 |
| `byte_size` | Body | 否 | `integer \| null` | 字节大小，范围 `0..100000000` |
| `fetched_at` | Body | 否 | `string \| null` | 抓取时间，最大 128 字符 |
| `parser_name` | Body | 是 | `string` | 解析器名称，长度 `1..128` |
| `parser_version` | Body | 是 | `string` | 解析器版本，长度 `1..64` |
| `source_etag` | Body | 否 | `string` | 源站 ETag，默认 `""`，最大 512 字符 |
| `source_last_modified` | Body | 否 | `string` | 源站 Last-Modified，默认 `""`，最大 256 字符 |
| `fetch_url` | Body | 否 | `string \| null` | 实际抓取 URL，最大 4096 字符 |
| `response_content_type` | Body | 否 | `string` | 响应 Content-Type，默认 `""`，最大 256 字符 |
| `http_status` | Body | 否 | `integer \| null` | HTTP 状态码，范围 `100..599` |
| `raw_content_ref` | Body | 否 | `string` | 原始内容引用，默认 `""`，最大 2048 字符 |
| `raw_content_storage` | Body | 否 | `string` | 原始存储标识，默认 `""`，最大 128 字符 |
| `verification_method` | Body | 否 | `string` | 校验方式，默认 `""`，最大 128 字符 |
| `error_code` | Body | 否 | `string` | 错误码，默认 `""`，最大 128 字符 |
| `error` | Body | 否 | `object` | 错误详情对象，默认 `{}` |
| `metadata` | Body | 否 | `object` | 元数据对象，默认 `{}` |
| `status` | Body | 否 | `string` | 版本状态，默认 `"fetched"`，最大 32 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Source version recorded"}`，`data` 为新登记或复用的版本记录对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/sources/src_01/versions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "content_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "byte_size": 0,
    "parser_name": "html",
    "parser_version": "1.0",
    "http_status": 200
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/sources/src_01/versions",
    json_body={
        "content_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "byte_size": 0,
        "parser_name": "html",
        "parser_version": "1.0",
        "http_status": 200,
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "srcv_01",
    "source_registry_id": "src_01",
    "content_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "byte_size": 0,
    "parser_name": "html",
    "parser_version": "1.0",
    "status": "fetched"
  },
  "message": "Source version recorded"
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "SOURCE_NOT_ACTIVE",
    "message": "Source must be active before recording a version",
    "request_id": "req_src_rec_01"
  },
  "detail": "Source must be active before recording a version"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_CONTENT_HASH` / `CONTENT_HASH_MISMATCH` | 哈希格式非法或与内容不匹配 |
| `400` | `INVALID_BYTE_SIZE` / `CONTENT_SIZE_MISMATCH` | 字节大小越界或与内容长度不符 |
| `403` | `SOURCE_PERMISSION_DENIED` | 无创建权限 |
| `404` | `SOURCE_NOT_FOUND` | 知识源不存在 |
| `409` | `SOURCE_NOT_ACTIVE` / `SOURCE_NOT_VALIDATED` | 知识源尚未启用或尚未通过校验 |
| `500` | `SOURCE_REGISTRY_ERROR` | 注册表内部异常 |

---

## 触发知识源采集（`POST /api/knowledge/sources/{source_id}/fetch`）

### 1. 接口描述
- **功能说明**：按知识源注册策略与 robots 规则发起受控 HTTP 采集（仅允许 `GET` 或 `HEAD`），记录版本与刷新观测结果。
- **鉴权与权限**：需登录并拥有 `knowledge_source:create` 权限。
- **限额与约束**：请求体可选；`method` 仅限 `GET`/`HEAD`（默认 `"GET"`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/sources/{source_id}/fetch`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_id` | Path | 是 | `string` | 知识源 ID，长度 `1..128` |
| `method` | Body | 否 | `string` | 请求方法，默认 `"GET"`，匹配 `^(?i:get\|head)$` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Source collection completed"}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `source_id` | `string` | 知识源 ID |
| `fetch` | `object` | 采集请求/响应摘要 |
| `version` | `object \| null` | 产生的源版本对象（HEAD 或未变更时可能为 `null`） |
| `policy` | `object` | 本次生效采集策略与 robots 判定 |
| `refresh` | `object \| null` | 刷新检测结果与观测记录 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/sources/src_01/fetch" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"method": "GET"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/knowledge/sources/src_01/fetch", json_body={"method": "GET"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "source_id": "src_01",
    "fetch": { "method": "GET", "http_status": 200 },
    "version": { "id": "srcv_02", "status": "fetched" },
    "policy": { "robots_outcome": "allowed" },
    "refresh": { "outcome": "changed" }
  },
  "message": "Source collection completed"
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "ROBOTS_DENIED",
    "message": "Source collection was denied by the registered robots policy",
    "request_id": "req_src_fetch_01"
  },
  "detail": "Source collection was denied by the registered robots policy"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `SOURCE_PERMISSION_DENIED` | 权限不足 |
| `403` | `SOURCE_VALIDATION_FAILED` | 未通过注册表校验门禁 |
| `403` | `ROBOTS_DENIED` | 被注册 robots 策略拒绝采集（具体代码取决于服务策略判定） |
| `404` | `SOURCE_NOT_FOUND` | 知识源不存在 |
| `409` | `SOURCE_NOT_ACTIVE` / `SOURCE_NOT_VALIDATED` | 当前状态不允许采集 |
| `500` | `SOURCE_REGISTRY_ERROR` | 注册表内部异常 |

---

## 获取 RAG 评估报告（`GET /api/knowledge/evaluation`）

### 1. 接口描述
- **功能说明**：读取 PostgreSQL RAG 基线评估报告及指标阈值与门禁状态。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限。
- **限额与约束**：无写入副作用；通过 `include_cases=false` 可省略明细用例。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/evaluation`（同时注册尾斜杠别名 `GET /api/knowledge/evaluation/`）
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `include_cases` | Query | 否 | `boolean` | 是否返回评估用例明细，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `contract_version` | `string` | 固定为 `"kui-016-v1"` |
| `suite` | `string` | 评估套件 ID（`"v1_baseline_postgresql"`） |
| `status` | `string` | 报告状态 |
| `tenant_id` | `string` | 租户 ID |
| `baseline_id` | `string` | 基线标识 |
| `system_under_test` | `object` | 被测系统信息 |
| `database` | `string` | 数据库类型 |
| `execution_mode` | `string` | 执行模式 |
| `production_database_write` | `boolean` | 是否写入生产库（固定 `false`） |
| `external_network_call` | `boolean` | 是否外网调用（固定 `false`） |
| `rollback` | `object` | 回滚说明 |
| `case_count` | `integer` | 用例总数（上限 200） |
| `dataset` | `object` | 数据集元数据 |
| `thresholds` | `object` | 阈值配置 |
| `metrics` | `object` | 评估指标 |
| `gates` | `object` | 门禁判定 |
| `cases` | `object[]` | 用例列表（`include_cases=false` 时为空或省略） |
| `last_run` | `object \| null` | 最近运行记录 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/evaluation?include_cases=false" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/evaluation", params={"include_cases": "false"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "contract_version": "kui-016-v1",
    "suite": "v1_baseline_postgresql",
    "status": "ready",
    "tenant_id": "tenant-default",
    "case_count": 50,
    "production_database_write": false,
    "external_network_call": false,
    "metrics": {},
    "gates": {},
    "cases": []
  },
  "message": ""
}
```
- **失败响应示例（503）**：
```json
{
  "success": false,
  "error": {
    "code": "EVAL_DATASET_NOT_CONFIGURED",
    "message": "Evaluation dataset is not configured",
    "request_id": "req_eval_get_01"
  },
  "detail": "Evaluation dataset is not configured"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `503` | `EVAL_DATASET_NOT_CONFIGURED` / `EVAL_DATASET_UNAVAILABLE` / `EVAL_DATASET_INVALID` / `EVAL_DATASET_TOO_LARGE` | 评估数据集未配置、不可用、非法或超上限 |
| `500` | `EVAL_API_ERROR` | 评估接口未预期错误 |

---

## 执行 RAG 基线评估（`POST /api/knowledge/evaluation/run`）

### 1. 接口描述
- **功能说明**：触发 PostgreSQL RAG 基线评估套件运行并返回结果报告。
- **鉴权与权限**：需登录并拥有 `knowledge_source:update` 权限。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；当前仅支持 `suite="v1_baseline_postgresql"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/evaluation/run`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `suite` | Body | 否 | `string` | 评估套件名，默认 `"v1_baseline_postgresql"`，长度 `1..64`（目前仅允许该值） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "PostgreSQL evaluation completed"}`，`data` 结构同 `GET /api/knowledge/evaluation`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/evaluation/run" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"suite": "v1_baseline_postgresql"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/knowledge/evaluation/run", json_body={"suite": "v1_baseline_postgresql"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "contract_version": "kui-016-v1",
    "suite": "v1_baseline_postgresql",
    "status": "completed",
    "case_count": 50,
    "metrics": {},
    "gates": {}
  },
  "message": "PostgreSQL evaluation completed"
}
```
- **失败响应示例（422）**：
```json
{
  "success": false,
  "error": {
    "code": "EVAL_SUITE_NOT_SUPPORTED",
    "message": "Evaluation suite is not supported",
    "request_id": "req_eval_run_01"
  },
  "detail": "Evaluation suite is not supported"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `422` | `EVAL_SUITE_NOT_SUPPORTED` | `suite` 非 `"v1_baseline_postgresql"` |
| `503` | `EVAL_RUNNER_UNAVAILABLE` / `EVAL_POSTGRES_REQUIRED` / `EVAL_RUN_FAILED` | PostgreSQL 评估执行器不可用或运行失败 |
| `500` | `EVAL_API_ERROR` | 评估接口未预期错误 |

---

## 获取 Gold-400 评估集摘要（`GET /api/knowledge/evaluation/fixtures/gold-400`）

### 1. 接口描述
- **功能说明**：仅暴露 400 用例评估夹具的聚合元数据与策略标志，不返回评估题目或答案正文。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限。
- **限额与约束**：严格脱敏（`contains_case_content: false`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/evaluation/fixtures/gold-400`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `dataset_id` | `string` | 数据集 ID |
| `status` | `string` | 状态 |
| `purpose` | `string` | 用途 |
| `test_only` | `boolean` | 是否仅测试使用 |
| `synthetic_data` | `boolean` | 是否含合成数据 |
| `production_eligible` | `boolean` | 是否可用于生产 |
| `production_gate` | `object` | 生产门禁配置 |
| `case_count` | `integer` | 用例数（固定校验为 `400`） |
| `database` | `string` | 目标数据库 |
| `collection` | `string` | 集合名称 |
| `source_policy` | `object` | 来源策略元数据 |
| `coverage` | `object` | 覆盖度统计 |
| `review` | `object` | 评审信息 |
| `redacted` | `boolean` | 是否已脱敏 |
| `contains_case_content` | `boolean` | 是否包含用例正文（固定 `false`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/evaluation/fixtures/gold-400" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/evaluation/fixtures/gold-400")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "dataset_id": "eval-golden-400",
    "status": "ready",
    "case_count": 400,
    "redacted": true,
    "contains_case_content": false
  },
  "message": ""
}
```
- **失败响应示例（503）**：
```json
{
  "success": false,
  "error": {
    "code": "EVAL_GOLD_400_NOT_CONFIGURED",
    "message": "400-case evaluation fixture is not configured",
    "request_id": "req_eval_g400_01"
  },
  "detail": "400-case evaluation fixture is not configured"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `503` | `EVAL_GOLD_400_NOT_CONFIGURED` / `EVAL_GOLD_400_TOO_LARGE` / `EVAL_GOLD_400_UNAVAILABLE` / `EVAL_GOLD_400_INVALID` / `EVAL_GOLD_400_POLICY_INVALID` | 400 用例夹具缺失、超 2 MiB、不可用、条数/元数据非法或违反来源策略 |
| `500` | `EVAL_API_ERROR` | 评估接口未预期错误 |

---

## 获取实验可观测性数据（`GET /api/knowledge/evaluation/observability`）

### 1. 接口描述
- **功能说明**：按租户查询脱敏后的 AI 实验运行记录、灰度 rollout 状态及 Shadow 观测记录（不含 Prompt、答案及文档/分块标识）。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限，自动按认证用户租户隔离。
- **限额与约束**：`limit` 范围 `1..100`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/evaluation/observability`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `50`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `schema_version` | `string` | 结构版本 |
| `tenant_id` | `string \| null` | 租户 ID |
| `database` | `string` | 持久化数据库类型 |
| `redacted` | `boolean` | 是否已脱敏 |
| `contains_prompt_or_answer` | `boolean` | 是否包含 Prompt/答案（固定 `false`） |
| `contains_document_or_chunk_identity` | `boolean` | 是否包含文档/分块标识（固定 `false`） |
| `runs` | `object[]` | 实验运行列表 |
| `rollouts` | `object[]` | 灰度发布配置列表 |
| `shadow_observations` | `object[]` | Shadow 观测列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/evaluation/observability?limit=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/evaluation/observability", params={"limit": "50"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "schema_version": "1.0",
    "tenant_id": "tenant-default",
    "database": "postgresql",
    "redacted": true,
    "contains_prompt_or_answer": false,
    "contains_document_or_chunk_identity": false,
    "runs": [],
    "rollouts": [],
    "shadow_observations": []
  },
  "message": ""
}
```
- **失败响应示例（503）**：
```json
{
  "success": false,
  "error": {
    "code": "EVAL_OBSERVABILITY_UNAVAILABLE",
    "message": "Experiment observability is unavailable",
    "request_id": "req_eval_obs_01"
  },
  "detail": "Experiment observability is unavailable"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `EVAL_OBSERVABILITY_NOT_FOUND` | 未找到实验观测记录 |
| `503` | `EVAL_OBSERVABILITY_UNAVAILABLE` | 实验观测持久化服务不可用（需要 PostgreSQL） |
| `500` | `EVAL_API_ERROR` | 评估接口未预期错误 |

---

## 查询 UAT 验收用例列表（`GET /api/knowledge/uat`）

### 1. 接口描述
- **功能说明**：查询指定浏览器 UAT 活动的用例列表、汇总统计及当前评审人的签核权限标志。
- **鉴权与权限**：需登录并拥有 `knowledge_uat:read` 权限；返回 `can_sign` 标识是否具备 `knowledge_uat:sign` 权限。
- **限额与约束**：仅支持已定义的 `campaign_id`（默认 `browser-uat-20260906`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/uat`（同时注册尾斜杠别名 `GET /api/knowledge/uat/`）
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `campaign_id` | Query | 否 | `string` | UAT 活动 ID，默认 `"browser-uat-20260906"`，长度 `1..128` |
| `suite` | Query | 否 | `string` | 按套件过滤，默认 `""`，最大 32 字符 |
| `vendor` | Query | 否 | `string` | 按厂商过滤，默认 `""`，最大 64 字符 |
| `status` | Query | 否 | `string` | 按状态过滤，默认 `"all"`，最大 32 字符 |
| `search` | Query | 否 | `string` | 关键词搜索，默认 `""`，最大 256 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `campaign_id` | `string` | 活动 ID |
| `campaign_label` | `string` | 活动名称 |
| `evidence_ref` | `string` | 证据文档路径 |
| `items` | `object[]` | 过滤后的 UAT 用例列表 |
| `summary` | `object` | 当前过滤结果汇总 |
| `campaign_summary` | `object` | 全量活动汇总 |
| `suites` | `string[]` | 套件枚举 |
| `vendors` | `string[]` | 厂商枚举 |
| `total` | `integer` | 匹配用例总数 |
| `can_sign` | `boolean` | 当前用户是否可执行签核 |
| `current_reviewer` | `object` | 含 `id`、`name` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/uat?status=all" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/uat", params={"status": "all"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "campaign_id": "browser-uat-20260906",
    "campaign_label": "浏览器 UAT-001（2026-09-06）",
    "evidence_ref": "docs/knowledge-engine/eval/eval-browser-uat-live-20260906.md",
    "items": [],
    "summary": {},
    "campaign_summary": {},
    "suites": [],
    "vendors": [],
    "total": 0,
    "can_sign": true,
    "current_reviewer": { "id": "u_01", "name": "Admin" }
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "UAT_CAMPAIGN_NOT_FOUND",
    "message": "The requested UAT campaign was not found",
    "request_id": "req_uat_list_01"
  },
  "detail": "The requested UAT campaign was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `UAT_STATUS_INVALID` | 非法 `status` 过滤值 |
| `404` | `UAT_CAMPAIGN_NOT_FOUND` | 指定的 `campaign_id` 不存在 |
| `500` | `UAT_API_ERROR` | UAT 服务内部异常 |

---

## 签核 UAT 验收用例（`POST /api/knowledge/uat/{campaign_id}/cases/{case_id}/signoff`）

### 1. 接口描述
- **功能说明**：对指定 UAT 用例提交评审结论并记录审计事件。
- **鉴权与权限**：需登录并拥有 `knowledge_uat:sign` 权限。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；当 `decision` 为 `partial` 或 `rejected` 时，`comment` 为必填。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/uat/{campaign_id}/cases/{case_id}/signoff`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `campaign_id` | Path | 是 | `string` | UAT 活动 ID，长度 `1..128` |
| `case_id` | Path | 是 | `string` | UAT 用例 ID，长度 `1..128` |
| `decision` | Body | 是 | `string` | 评审结论：`approved`、`partial`、`rejected` |
| `comment` | Body | 否 | `string` | 评审备注，默认 `""`，最大 4000 字符（`partial`/`rejected` 必填） |
| `evidence_ref` | Body | 否 | `string` | 证据引用，默认 `""`，最大 1024 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "UAT case sign-off saved"}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `item` | `object` | 更新后的用例签核状态 |
| `summary` | `object` | 过滤汇总 |
| `campaign_summary` | `object` | 活动全量汇总 |
| `audit_event_id` | `string` | 写入的审计事件 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/uat/browser-uat-20260906/cases/uat-001/signoff" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"decision": "approved", "comment": "验证通过"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/uat/browser-uat-20260906/cases/uat-001/signoff",
    json_body={"decision": "approved", "comment": "验证通过"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "item": { "case_id": "uat-001", "decision": "approved" },
    "summary": {},
    "campaign_summary": {},
    "audit_event_id": "aud_uat_01"
  },
  "message": "UAT case sign-off saved"
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "UAT_COMMENT_REQUIRED",
    "message": "A comment is required for a partial or rejected sign-off",
    "request_id": "req_uat_sign_01"
  },
  "detail": "A comment is required for a partial or rejected sign-off"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `UAT_DECISION_INVALID` | `decision` 不在合法枚举内 |
| `400` | `UAT_COMMENT_REQUIRED` | `partial` 或 `rejected` 未填写 `comment` |
| `401` | `UAT_REVIEWER_UNAVAILABLE` | 无法识别当前认证评审人 |
| `404` | `UAT_CAMPAIGN_NOT_FOUND` / `UAT_CASE_NOT_FOUND` | 活动或用例不存在 |
| `500` | `UAT_API_ERROR` | UAT 服务内部异常 |

---

## 查询 UAT 用例签核历史（`GET /api/knowledge/uat/{campaign_id}/cases/{case_id}/history`）

### 1. 接口描述
- **功能说明**：按租户查询指定 UAT 用例的历次签核记录。
- **鉴权与权限**：需登录并拥有 `knowledge_uat:read` 权限。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/uat/{campaign_id}/cases/{case_id}/history`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `campaign_id` | Path | 是 | `string` | UAT 活动 ID，长度 `1..128` |
| `case_id` | Path | 是 | `string` | UAT 用例 ID，长度 `1..128` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object[], "message": ""}`，`data` 为签核历史记录数组。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/uat/browser-uat-20260906/cases/uat-001/history" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/uat/browser-uat-20260906/cases/uat-001/history")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "case_id": "uat-001",
      "decision": "approved",
      "comment": "验证通过",
      "reviewer_name": "Admin"
    }
  ],
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "UAT_CASE_NOT_FOUND",
    "message": "The requested UAT case was not found",
    "request_id": "req_uat_hist_01"
  },
  "detail": "The requested UAT case was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `UAT_CAMPAIGN_NOT_FOUND` / `UAT_CASE_NOT_FOUND` | 活动或用例不存在 |
| `500` | `UAT_API_ERROR` | UAT 服务内部异常 |

---

## 查询检索追踪列表（`GET /api/knowledge/retrieval-traces`）

### 1. 接口描述
- **功能说明**：按租户查询脱敏后的 RAG 检索追踪记录列表（查询词与用户 ID 均做哈希脱敏）。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限。
- **限额与约束**：`limit` 范围 `1..200`；存储上限 `MAX_TRACES=200`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/retrieval-traces`（同时注册尾斜杠别名 `GET /api/knowledge/retrieval-traces/`）
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 返回上限，默认 `50`，范围 `1..200` |
| `status` | Query | 否 | `string` | 状态过滤，默认 `"all"`，最大 32 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 追踪记录摘要数组（含 `trace_id`、`request_id`、`tenant_id`、`actor_hash`、`query_hash`、`created_at`、`source`、`status`、`candidate_count`、`final_document_count` 等） |
| `limit` | `integer` | 本次请求上限 |
| `status` | `string` | 本次状态过滤值 |
| `redacted` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/retrieval-traces?limit=50&status=all" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/retrieval-traces", params={"limit": "50", "status": "all"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "trace_id": "trc_01",
        "tenant_id": "tenant-default",
        "source": "local_rag",
        "status": "ok",
        "candidate_count": 12,
        "final_document_count": 4,
        "created_at": "2026-12-20T09:00:00Z"
      }
    ],
    "limit": 50,
    "status": "all",
    "redacted": true
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "PERMISSION_DENIED",
    "message": "权限不足",
    "request_id": "req_trc_list_01"
  },
  "detail": "权限不足"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取检索追踪详情（`GET /api/knowledge/retrieval-traces/{trace_id}`）

### 1. 接口描述
- **功能说明**：按追踪 ID 获取单条脱敏检索追踪详情，包含候选计数、解析元数据与引用摘要。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限，仅可访问本租户记录。
- **限额与约束**：`trace_id` 长度 `3..64`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/retrieval-traces/{trace_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `trace_id` | Path | 是 | `string` | 检索追踪 ID，长度 `3..64` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `trace_id` | `string` | 追踪 ID |
| `request_id` | `string \| null` | 关联请求 ID |
| `tenant_id` | `string` | 租户 ID |
| `actor_hash` | `string \| null` | 脱敏操作者哈希前缀 |
| `query_hash` | `string` | 脱敏查询哈希 |
| `created_at` | `string` | 创建时间 |
| `source` | `string` | 检索来源（如 `"local_rag"`） |
| `status` | `string` | 状态 |
| `metadata_candidate_documents` | `integer` | 元数据候选文档数 |
| `candidate_count` | `integer` | 召回候选数 |
| `dedup_document_count` | `integer` | 去重后文档数 |
| `final_document_count` | `integer` | 最终文档数 |
| `vector_top_n` | `integer` | 向量召回 Top N |
| `clarification_required` | `boolean` | 是否需要澄清 |
| `cross_platform_search` | `boolean` | 是否跨平台检索 |
| `request` | `object` | 脱敏请求投影字段 |
| `resolution` | `object` | 产品/意图解析结果 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/retrieval-traces/trc_01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/retrieval-traces/trc_01")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "trace_id": "trc_01",
    "request_id": "req_01",
    "tenant_id": "tenant-default",
    "actor_hash": "a1b2c3d4e5f60708",
    "query_hash": "e3b0c44298fc1c149afbf4c8996fb924",
    "created_at": "2026-12-20T09:00:00Z",
    "source": "local_rag",
    "status": "ok",
    "metadata_candidate_documents": 20,
    "candidate_count": 12,
    "dedup_document_count": 6,
    "final_document_count": 4,
    "vector_top_n": 10,
    "clarification_required": false,
    "cross_platform_search": false,
    "request": {},
    "resolution": {}
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RETRIEVAL_TRACE_NOT_FOUND",
    "message": "Retrieval trace not found",
    "request_id": "req_trc_get_01"
  },
  "detail": "Retrieval trace not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RETRIEVAL_TRACE_NOT_FOUND` | 追踪记录不存在或不属于当前租户 |

---

## 获取文档生命周期状态（`GET /api/knowledge/documents/{document_id}/lifecycle`）

### 1. 接口描述
- **功能说明**：查询指定文档当前生命周期状态、关联文档版本及流转事件列表。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限。
- **限额与约束**：`document_id` 长度 `1..256`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/documents/{document_id}/lifecycle`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `document_id` | Path | 是 | `string` | 文档 ID，长度 `1..256` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `document` | `object` | 文档主记录与当前状态 |
| `document_version` | `object \| null` | 当前关联版本对象 |
| `events` | `object[]` | 生命周期流转事件列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/documents/doc_01/lifecycle" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/documents/doc_01/lifecycle")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "document": { "id": "doc_01", "status": "published" },
    "document_version": { "id": "docv_01", "lifecycle_status": "published" },
    "events": []
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "DOCUMENT_NOT_FOUND",
    "message": "document was not found",
    "request_id": "req_doc_lc_01"
  },
  "detail": "document was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `DOCUMENT_LIFECYCLE_PERMISSION_DENIED` | 权限不足 |
| `404` | `DOCUMENT_NOT_FOUND` | 文档不存在 |

---

## 执行文档生命周期流转（`POST /api/knowledge/documents/{document_id}/lifecycle`）

### 1. 接口描述
- **功能说明**：对指定文档或文档版本执行状态机流转（如 `draft`、`published`、`quarantined`、`superseded`、`disabled`、`active`、`archived`、`deleted`、`purged`），支持乐观锁与幂等键。
- **鉴权与权限**：需登录并拥有 `knowledge_source:update` 权限。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；流转至 `superseded` 时必须提供 `replacement_version_id`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/documents/{document_id}/lifecycle`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `document_id` | Path | 是 | `string` | 文档 ID，长度 `1..256` |
| `target_status` | Body | 是 | `string` | 目标生命周期状态，长度 `1..32` |
| `document_version_id` | Body | 否 | `string \| null` | 目标文档版本 ID，最大 256 字符 |
| `replacement_version_id` | Body | 否 | `string \| null` | 替代版本 ID（`superseded` 必填），最大 256 字符 |
| `expected_status` | Body | 否 | `string \| null` | 乐观锁期望当前状态，最大 32 字符 |
| `expected_updated_at` | Body | 否 | `string \| null` | 乐观锁期望更新时间，最大 128 字符 |
| `request_id` | Body | 否 | `string \| null` | 幂等/追踪请求 ID，最大 256 字符 |
| `reason` | Body | 否 | `string` | 变更原因，默认 `""`，最大 2000 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Document lifecycle transition recorded"}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `document` | `object` | 更新后文档对象 |
| `document_version` | `object \| null` | 更新后文档版本对象 |
| `event` | `object` | 本次流转事件记录 |
| `idempotent` | `boolean` | 是否命中幂等重放 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/documents/doc_01/lifecycle" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"target_status": "published", "expected_status": "draft", "reason": "审阅通过"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/documents/doc_01/lifecycle",
    json_body={"target_status": "published", "expected_status": "draft", "reason": "审阅通过"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "document": { "id": "doc_01", "status": "published" },
    "document_version": { "id": "docv_01", "lifecycle_status": "published" },
    "event": { "id": "evt_01", "to_status": "published" },
    "idempotent": false
  },
  "message": "Document lifecycle transition recorded"
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "DOCUMENT_LIFECYCLE_TRANSITION_INVALID",
    "message": "requested lifecycle transition is not allowed",
    "request_id": "req_doc_tr_01"
  },
  "detail": "requested lifecycle transition is not allowed"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `DOCUMENT_ACTOR_INVALID` / `DOCUMENT_LIFECYCLE_FIELD_REQUIRED` / `DOCUMENT_LIFECYCLE_FIELD_INVALID` / `DOCUMENT_LIFECYCLE_STATUS_INVALID` | 字段缺失、非法或目标状态不在白名单 |
| `403` | `DOCUMENT_LIFECYCLE_PERMISSION_DENIED` | 无更新权限 |
| `404` | `DOCUMENT_NOT_FOUND` / `DOCUMENT_VERSION_NOT_FOUND` | 文档或版本不存在 |
| `409` | `DOCUMENT_LIFECYCLE_STALE` / `DOCUMENT_REPLACEMENT_REQUIRED` / `DOCUMENT_REPLACEMENT_INVALID` / `DOCUMENT_LIFECYCLE_TRANSITION_INVALID` / `DOCUMENT_LIFECYCLE_NOOP` | 乐观锁冲突、缺替代版本、非法状态迁移或无变化操作 |

---

## 查询文档版本列表（`GET /api/knowledge/documents/{document_id}/versions`）

### 1. 接口描述
- **功能说明**：返回指定文档的全部版本修订记录，包含哈希、解析器信息与元数据。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限。
- **限额与约束**：`document_id` 长度 `1..256`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/documents/{document_id}/versions`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `document_id` | Path | 是 | `string` | 文档 ID，长度 `1..256` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object[], "message": ""}`，每项包含 `id`、`document_version_id`、`version_no`、`lifecycle_status`、`source_version_id`、`source_registry_id`、`metadata`、`source_metadata`、`fetch_metadata` 及可选 `original_content_ref`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/documents/doc_01/versions" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/documents/doc_01/versions")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "docv_01",
      "document_version_id": "docv_01",
      "version_no": 1,
      "lifecycle_status": "published",
      "source_version_id": "srcv_01",
      "source_registry_id": "src_01",
      "metadata": {}
    }
  ],
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "DOCUMENT_NOT_FOUND",
    "message": "document was not found",
    "request_id": "req_doc_vers_01"
  },
  "detail": "document was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `DOCUMENT_ID_REQUIRED` | `document_id` 为空 |
| `403` | `DOCUMENT_PERMISSION_DENIED` | 权限不足 |
| `404` | `DOCUMENT_NOT_FOUND` | 文档不存在 |

---

## 对比文档版本差异（`GET /api/knowledge/documents/{document_id}/versions/compare`）

### 1. 接口描述
- **功能说明**：对比同一文档下两个不同版本的元数据与内容摘要差异，输出行级 diff 摘要。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限。
- **限额与约束**：`left_version_id` 与 `right_version_id` 必须不同。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/documents/{document_id}/versions/compare`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `document_id` | Path | 是 | `string` | 文档 ID，长度 `1..256` |
| `left_version_id` | Query | 是 | `string` | 基准版本 ID，长度 `1..256` |
| `right_version_id` | Query | 是 | `string` | 目标版本 ID，长度 `1..256` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `document_id` | `string` | 文档 ID |
| `left` | `object` | 左侧版本摘要（含 `id`、`version_no`、`status`、`lifecycle_status`、`content_hash`、`metadata_hash`、`byte_size`、`parser_name`、`parser_version`、`trust_level`、`metadata_keys`、`created_at`） |
| `right` | `object` | 右侧版本摘要（同 `left`） |
| `changed_fields` | `string[]` | 发生变化的字段列表 |
| `content_changed` | `boolean` | 正文是否变化 |
| `metadata_changed` | `boolean` | 元数据是否变化 |
| `line_diff` | `object` | 差异行摘要 |
| `raw_content_included` | `boolean` | 是否包含全文原文 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/documents/doc_01/versions/compare?left_version_id=docv_01&right_version_id=docv_02" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/knowledge/documents/doc_01/versions/compare",
    params={"left_version_id": "docv_01", "right_version_id": "docv_02"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "document_id": "doc_01",
    "left": { "id": "docv_01", "version_no": 1, "lifecycle_status": "superseded" },
    "right": { "id": "docv_02", "version_no": 2, "lifecycle_status": "published" },
    "changed_fields": ["content_hash", "byte_size"],
    "content_changed": true,
    "metadata_changed": false,
    "line_diff": {},
    "raw_content_included": false
  },
  "message": ""
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "DOCUMENT_COMPARE_SAME_VERSION",
    "message": "two different versions are required",
    "request_id": "req_doc_cmp_01"
  },
  "detail": "two different versions are required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `DOCUMENT_COMPARE_INPUT_INVALID` / `DOCUMENT_COMPARE_SAME_VERSION` | 参数缺失或两版本 ID 相同 |
| `403` | `DOCUMENT_PERMISSION_DENIED` | 权限不足 |
| `404` | `DOCUMENT_NOT_FOUND` / `DOCUMENT_VERSION_NOT_FOUND` | 文档或指定版本不存在 |

---

## 发布文档版本（`POST /api/knowledge/documents/{document_id}/versions/{version_id}/publish`）

### 1. 接口描述
- **功能说明**：将指定文档版本流转至 `published` 状态，需显式二次确认（`confirm: true`）。
- **鉴权与权限**：需登录并拥有 `knowledge_source:update` 权限。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；未传 `confirm: true` 直接返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/documents/{document_id}/versions/{version_id}/publish`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `document_id` | Path | 是 | `string` | 文档 ID，长度 `1..256` |
| `version_id` | Path | 是 | `string` | 版本 ID，长度 `1..256` |
| `confirm` | Body | 是 | `boolean` | 二次确认标志，必须为 `true` |
| `replacement_version_id` | Body | 否 | `string \| null` | 通用模型可选字段（发布场景忽略），最大 256 字符 |
| `request_id` | Body | 否 | `string \| null` | 幂等/追踪 ID，最大 256 字符 |
| `reason` | Body | 否 | `string` | 操作原因，默认 `""`（空时填充默认发布说明），最大 2000 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Document version published"}`，`data` 结构同 `POST /api/knowledge/documents/{document_id}/lifecycle`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/documents/doc_01/versions/docv_02/publish" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"confirm": true, "reason": "审阅完成发布"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/documents/doc_01/versions/docv_02/publish",
    json_body={"confirm": True, "reason": "审阅完成发布"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "document": { "id": "doc_01", "status": "published" },
    "document_version": { "id": "docv_02", "lifecycle_status": "published" },
    "event": { "id": "evt_02", "to_status": "published" },
    "idempotent": false
  },
  "message": "Document version published"
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "DOCUMENT_VERSION_CONFIRMATION_REQUIRED",
    "message": "请明确确认版本操作",
    "request_id": "req_doc_pub_01"
  },
  "detail": "请明确确认版本操作"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `DOCUMENT_VERSION_CONFIRMATION_REQUIRED` | `confirm` 未设为 `true` |
| `403` | `DOCUMENT_LIFECYCLE_PERMISSION_DENIED` | 权限不足 |
| `404` | `DOCUMENT_NOT_FOUND` / `DOCUMENT_VERSION_NOT_FOUND` | 文档或版本不存在 |
| `409` | `DOCUMENT_LIFECYCLE_TRANSITION_INVALID` / `DOCUMENT_LIFECYCLE_NOOP` | 状态迁移非法或无变化 |

---

## 替代文档版本（`POST /api/knowledge/documents/{document_id}/versions/{version_id}/supersede`）

### 1. 接口描述
- **功能说明**：将指定文档版本标记为 `superseded`，并绑定已发布的 `replacement_version_id`。
- **鉴权与权限**：需登录并拥有 `knowledge_source:update` 权限。
- **限额与约束**：必须传 `confirm: true` 且 `replacement_version_id` 不能为空。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/documents/{document_id}/versions/{version_id}/supersede`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `document_id` | Path | 是 | `string` | 文档 ID，长度 `1..256` |
| `version_id` | Path | 是 | `string` | 被替代版本 ID，长度 `1..256` |
| `confirm` | Body | 是 | `boolean` | 二次确认标志，必须为 `true` |
| `replacement_version_id` | Body | 是 | `string \| null` | 已发布的替代版本 ID，最大 256 字符 |
| `request_id` | Body | 否 | `string \| null` | 幂等/追踪 ID，最大 256 字符 |
| `reason` | Body | 否 | `string` | 操作原因，默认 `""`，最大 2000 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Document version superseded"}`，`data` 结构同 `POST /api/knowledge/documents/{document_id}/lifecycle`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/documents/doc_01/versions/docv_01/supersede" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"confirm": true, "replacement_version_id": "docv_02", "reason": "由新版替代"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/documents/doc_01/versions/docv_01/supersede",
    json_body={"confirm": True, "replacement_version_id": "docv_02", "reason": "由新版替代"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "document": { "id": "doc_01", "status": "published" },
    "document_version": { "id": "docv_01", "lifecycle_status": "superseded" },
    "event": { "id": "evt_03", "to_status": "superseded" },
    "idempotent": false
  },
  "message": "Document version superseded"
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "DOCUMENT_REPLACEMENT_REQUIRED",
    "message": "replacement_version_id is required",
    "request_id": "req_doc_sup_01"
  },
  "detail": "replacement_version_id is required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `DOCUMENT_VERSION_CONFIRMATION_REQUIRED` | `confirm` 未设为 `true` |
| `400` | `DOCUMENT_REPLACEMENT_REQUIRED` | 缺失 `replacement_version_id` |
| `403` | `DOCUMENT_LIFECYCLE_PERMISSION_DENIED` | 权限不足 |
| `404` | `DOCUMENT_NOT_FOUND` / `DOCUMENT_VERSION_NOT_FOUND` | 文档或版本不存在 |
| `409` | `DOCUMENT_REPLACEMENT_INVALID` / `DOCUMENT_LIFECYCLE_TRANSITION_INVALID` | 替代版本未发布/非法或状态迁移不允许 |

---

## 回滚文档版本（`POST /api/knowledge/documents/{document_id}/versions/{version_id}/rollback`）

### 1. 接口描述
- **功能说明**：将文档活动版本回滚至指定可发布历史版本，并记录回滚事件。
- **鉴权与权限**：需登录并拥有 `knowledge_source:update` 权限。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；必须传 `confirm: true`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/documents/{document_id}/versions/{version_id}/rollback`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `document_id` | Path | 是 | `string` | 文档 ID，长度 `1..256` |
| `version_id` | Path | 是 | `string` | 目标回滚版本 ID，长度 `1..256` |
| `confirm` | Body | 是 | `boolean` | 二次确认标志，必须为 `true` |
| `replacement_version_id` | Body | 否 | `string \| null` | 通用模型可选字段（回滚场景忽略），最大 256 字符 |
| `request_id` | Body | 否 | `string \| null` | 幂等/追踪 ID，最大 256 字符 |
| `reason` | Body | 否 | `string` | 操作原因，默认 `""`，最大 2000 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Document version rolled back"}`，`data` 结构同 `POST /api/knowledge/documents/{document_id}/lifecycle`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/documents/doc_01/versions/docv_01/rollback" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"confirm": true, "reason": "新版内容异常回滚"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/documents/doc_01/versions/docv_01/rollback",
    json_body={"confirm": True, "reason": "新版内容异常回滚"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "document": { "id": "doc_01", "status": "published" },
    "document_version": { "id": "docv_01", "lifecycle_status": "published" },
    "event": { "id": "evt_04", "to_status": "published" },
    "idempotent": false
  },
  "message": "Document version rolled back"
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "DOCUMENT_ROLLBACK_TARGET_INVALID",
    "message": "rollback target is not publishable",
    "request_id": "req_doc_rb_01"
  },
  "detail": "rollback target is not publishable"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `DOCUMENT_VERSION_CONFIRMATION_REQUIRED` | `confirm` 未设为 `true` |
| `403` | `DOCUMENT_LIFECYCLE_PERMISSION_DENIED` | 权限不足 |
| `404` | `DOCUMENT_NOT_FOUND` / `DOCUMENT_VERSION_NOT_FOUND` | 文档或版本不存在 |
| `409` | `DOCUMENT_ROLLBACK_TARGET_INVALID` | 目标版本不可用于回滚发布 |

---

## 查询产品目录列表（`GET /api/knowledge/catalog`）

### 1. 接口描述
- **功能说明**：分页查询官方与租户自定义产品型号目录，支持按厂商、产品族、系列、型号、软件版本与状态筛选。
- **鉴权与权限**：需登录并拥有 `knowledge_catalog:read` 权限。
- **限额与约束**：`page_size` 范围 `1..100`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/catalog`（同时注册尾斜杠别名 `GET /api/knowledge/catalog/`）
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `search` | Query | 否 | `string` | 模糊搜索关键词，默认 `""`，最大 256 字符 |
| `vendor_id` | Query | 否 | `string` | 厂商 ID 过滤，默认 `""`，最大 64 字符 |
| `family_code` | Query | 否 | `string` | 产品族编码，默认 `""`，最大 64 字符 |
| `series_code` | Query | 否 | `string` | 产品系列编码，默认 `""`，最大 64 字符 |
| `model` | Query | 否 | `string` | 型号编码/名称，默认 `""`，最大 128 字符 |
| `software_version` | Query | 否 | `string` | 软件版本筛选，默认 `""`，最大 128 字符 |
| `status` | Query | 否 | `string` | 状态筛选，默认 `"all"`，最大 32 字符 |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小值 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `sort_by` | Query | 否 | `string` | 排序字段，默认 `"created_at"`，允许值：`created_at`、`vendor_id`、`family_code`、`series_code`、`model_code`、`display_name`、`status` |
| `sort_order` | Query | 否 | `string` | 排序方向，默认 `"desc"`，匹配 `asc` / `desc` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `persistence_status` | `string` | 持久化状态说明 |
| `tenant_id` | `string` | 租户 ID |
| `items` | `object[]` | 当前页产品型号列表 |
| `total` | `integer` | 匹配总数 |
| `read_only` | `boolean` | 目录只读标志 |
| `collection_kind` | `string` | 集合类型（如 `"official_catalog"`） |
| `mutable` | `boolean` | 是否可变 |
| `boundary` | `object` | 边界说明 |
| `source_artifacts` | `string[]` | 来源制品列表 |
| `facets` | `object` | 分面聚合统计 |
| `meta` | `object` | 含 `pagination` 与 `filters` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/catalog?vendor_id=h3c&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/catalog", params={"vendor_id": "h3c", "page": "1", "page_size": "20"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "persistence_status": "contract_only_read_only_seed",
    "tenant_id": "tenant-default",
    "items": [],
    "total": 0,
    "read_only": true,
    "collection_kind": "official_catalog",
    "mutable": false,
    "meta": {
      "pagination": {
        "page": 1,
        "page_size": 20,
        "total": 0,
        "total_pages": 1,
        "sort_by": "created_at",
        "sort_order": "desc"
      },
      "filters": { "vendor_id": "h3c" }
    }
  },
  "message": ""
}
```
- **失败响应示例（503）**：
```json
{
  "success": false,
  "error": {
    "code": "CATALOG_SEED_UNAVAILABLE",
    "message": "Reviewed catalog seed is unavailable",
    "request_id": "req_cat_list_01"
  },
  "detail": "Reviewed catalog seed is unavailable"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `CATALOG_FILTER_INVALID` / `CATALOG_STATUS_INVALID` | 筛选或状态参数非法 |
| `403` | `CATALOG_PERMISSION_DENIED` | 权限不足 |
| `503` | `CATALOG_SEED_UNAVAILABLE` / `CATALOG_SEED_INVALID` | 官方目录种子不可用或损坏 |
| `500` | `CATALOG_ERROR` | 目录服务内部异常 |

---

## 创建自定义产品型号（`POST /api/knowledge/catalog/custom/models`）

### 1. 接口描述
- **功能说明**：在租户自定义产品目录中新增一条产品型号记录（官方目录只读，不受影响）。
- **鉴权与权限**：需登录并拥有 `knowledge_catalog:create` 权限。
- **限额与约束**：请求体启用 `extra="forbid"` 与 `str_strip_whitespace=True`；`source_refs` 最多 32 项。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/catalog/custom/models`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vendor_code` | Body | 是 | `string` | 厂商编码，长度 `1..64` |
| `vendor_name` | Body | 是 | `string` | 厂商名称，长度 `1..256` |
| `family_code` | Body | 是 | `string` | 产品族编码，长度 `1..64` |
| `family_name` | Body | 是 | `string` | 产品族名称，长度 `1..256` |
| `series_code` | Body | 是 | `string` | 系列编码，长度 `1..64` |
| `series_name` | Body | 是 | `string` | 系列名称，长度 `1..256` |
| `model_code` | Body | 是 | `string` | 型号编码，长度 `1..128` |
| `display_name` | Body | 是 | `string` | 显示名称，长度 `1..256` |
| `status` | Body | 否 | `string` | 状态，默认 `"draft"`，枚举：`draft`、`active`、`disabled`、`archived` |
| `description` | Body | 否 | `string` | 描述，默认 `""`，最大 4000 字符 |
| `source_refs` | Body | 否 | `string[]` | 来源引用列表，默认 `[]`，最多 32 项 |
| `software_scope` | Body | 否 | `object` | 软件版本范围对象（`primary_version`、`compatibility_version`、`os_family`、`software_train`、`rule`、`unknown_version`） |
| `platform_binding_advisory` | Body | 否 | `object` | 平台绑定建议对象（`driver_authority` 与 `execution_write_authority` 必须为 `false`） |
| `change_reason` | Body | 否 | `string` | 变更原因，默认 `"Catalog model created"`，最大 500 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Catalog model created"}`，`data` 为新创建的自定义型号对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/catalog/custom/models" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "vendor_code": "h3c",
    "vendor_name": "H3C",
    "family_code": "switch",
    "family_name": "交换机",
    "series_code": "s6850",
    "series_name": "S6850 系列",
    "model_code": "S6850-56HF-Custom",
    "display_name": "H3C S6850-56HF (自定义)"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/catalog/custom/models",
    json_body={
        "vendor_code": "h3c",
        "vendor_name": "H3C",
        "family_code": "switch",
        "family_name": "交换机",
        "series_code": "s6850",
        "series_name": "S6850 系列",
        "model_code": "S6850-56HF-Custom",
        "display_name": "H3C S6850-56HF (自定义)",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "product_model_id": "custom_model_01",
    "model_code": "S6850-56HF-Custom",
    "status": "draft"
  },
  "message": "Catalog model created"
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "CATALOG_MODEL_DUPLICATE",
    "message": "A model with the same hierarchy and code already exists",
    "request_id": "req_cat_cm_01"
  },
  "detail": "A model with the same hierarchy and code already exists"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `CATALOG_CODE_INVALID` / `CATALOG_PAYLOAD_INVALID` / `CATALOG_STATUS_INVALID` | 编码或载荷字段校验失败 |
| `403` | `CATALOG_PERMISSION_DENIED` | 权限不足 |
| `409` | `CATALOG_PARENT_DELETED` / `CATALOG_PARENT_NAME_CONFLICT` / `CATALOG_MODEL_DUPLICATE` | 父级已删、名称冲突或型号重复 |
| `500` | `CATALOG_ERROR` | 目录服务内部异常 |

---

## 更新自定义产品型号（`PATCH /api/knowledge/catalog/custom/models/{model_id}`）

### 1. 接口描述
- **功能说明**：部分更新租户自定义产品型号，禁止修改官方目录型号，支持 `expected_updated_at` 乐观锁。
- **鉴权与权限**：需登录并拥有 `knowledge_catalog:update` 权限。
- **限额与约束**：启用 `extra="forbid"`；仅更新非 `null` 字段。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/knowledge/catalog/custom/models/{model_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `model_id` | Path | 是 | `string` | 自定义型号 ID，长度 `1..256` |
| `display_name` | Body | 否 | `string \| null` | 显示名称，长度 `1..256` |
| `status` | Body | 否 | `string \| null` | 状态，枚举：`draft`、`active`、`disabled`、`archived`、`deleted` |
| `description` | Body | 否 | `string \| null` | 描述，最大 4000 字符 |
| `source_refs` | Body | 否 | `string[] \| null` | 来源引用列表，最多 32 项 |
| `software_scope` | Body | 否 | `object \| null` | 软件版本范围对象 |
| `platform_binding_advisory` | Body | 否 | `object \| null` | 平台绑定建议对象 |
| `expected_updated_at` | Body | 否 | `string \| null` | 乐观锁期望更新时间，最大 80 字符 |
| `change_reason` | Body | 否 | `string` | 变更原因，默认 `"Catalog model updated"`，最大 500 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Catalog model updated"}`，`data` 为更新后的自定义型号对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://198.51.100.10/api/knowledge/catalog/custom/models/custom_model_01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"status": "active", "change_reason": "内部审阅通过"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/knowledge/catalog/custom/models/custom_model_01",
    json_body={"status": "active", "change_reason": "内部审阅通过"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "product_model_id": "custom_model_01",
    "status": "active"
  },
  "message": "Catalog model updated"
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "CATALOG_OFFICIAL_READ_ONLY",
    "message": "Official catalog models cannot be edited",
    "request_id": "req_cat_up_01"
  },
  "detail": "Official catalog models cannot be edited"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `CATALOG_PAYLOAD_INVALID` / `CATALOG_STATUS_INVALID` | 载荷或状态值非法 |
| `403` | `CATALOG_PERMISSION_DENIED` / `CATALOG_OFFICIAL_READ_ONLY` | 权限不足或试图修改官方只读型号 |
| `404` | `CATALOG_MODEL_NOT_FOUND` | 自定义型号不存在 |
| `409` | `CATALOG_VERSION_CONFLICT` | `expected_updated_at` 不匹配 |
| `500` | `CATALOG_ERROR` | 目录服务内部异常 |

---

## 删除（归档）自定义产品型号（`DELETE /api/knowledge/catalog/custom/models/{model_id}`）

### 1. 接口描述
- **功能说明**：归档删除租户自定义产品型号，禁止删除官方目录型号。
- **鉴权与权限**：需登录并拥有 `knowledge_catalog:delete` 权限。
- **限额与约束**：`reason` 长度 `1..500`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/knowledge/catalog/custom/models/{model_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `model_id` | Path | 是 | `string` | 自定义型号 ID，长度 `1..256` |
| `reason` | Query | 否 | `string` | 删除/归档原因，默认 `"Catalog model archived"`，长度 `1..500` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Catalog model archived"}`，`data` 为归档后的自定义型号对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://198.51.100.10/api/knowledge/catalog/custom/models/custom_model_01?reason=deprecated" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete(
    "/api/knowledge/catalog/custom/models/custom_model_01",
    params={"reason": "deprecated"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "product_model_id": "custom_model_01",
    "status": "deleted"
  },
  "message": "Catalog model archived"
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "CATALOG_OFFICIAL_READ_ONLY",
    "message": "Official catalog models cannot be deleted",
    "request_id": "req_cat_del_01"
  },
  "detail": "Official catalog models cannot be deleted"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `CATALOG_PERMISSION_DENIED` / `CATALOG_OFFICIAL_READ_ONLY` | 权限不足或试图删除官方只读型号 |
| `404` | `CATALOG_MODEL_NOT_FOUND` | 自定义型号不存在 |
| `500` | `CATALOG_ERROR` | 目录服务内部异常 |

---

## 查询产品别名列表（`GET /api/knowledge/catalog/aliases`）

### 1. 接口描述
- **功能说明**：分页查询产品别名及冲突状态，用于目录映射治理。
- **鉴权与权限**：需登录并拥有 `knowledge_catalog:read` 权限。
- **限额与约束**：`page_size` 范围 `1..100`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/catalog/aliases`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alias` | Query | 否 | `string` | 别名筛选，默认 `""`，最大 256 字符 |
| `alias_kind` | Query | 否 | `string` | 别名类型（`exact`、`canonical`、`prefix`、`trigram`），默认 `""`，最大 32 字符 |
| `conflict_status` | Query | 否 | `string` | 冲突状态筛选，默认 `"all"`，最大 64 字符 |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小值 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `sort_by` | Query | 否 | `string` | 排序字段，默认 `"alias"`，允许值：`alias`、`normalized_alias`、`alias_kind`、`conflict_status`、`status`、`product_model_id` |
| `sort_order` | Query | 否 | `string` | 排序方向，默认 `"asc"`，匹配 `asc` / `desc` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `persistence_status` | `string` | 持久化状态说明 |
| `tenant_id` | `string` | 租户 ID |
| `items` | `object[]` | 当前页别名列表 |
| `conflicts` | `object[]` | 冲突别名详情 |
| `total` | `integer` | 匹配总数 |
| `read_only` | `boolean` | 只读标志 |
| `collection_kind` | `string` | 集合类型 |
| `mutable` | `boolean` | 是否可变 |
| `boundary` | `object` | 边界说明 |
| `source_artifact` | `string` | 来源制品 |
| `meta` | `object` | 含 `pagination` 与 `filters` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/catalog/aliases?alias=S6850&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/knowledge/catalog/aliases",
    params={"alias": "S6850", "page": "1", "page_size": "20"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "persistence_status": "contract_only_read_only_seed",
    "tenant_id": "tenant-default",
    "items": [],
    "conflicts": [],
    "total": 0,
    "read_only": true,
    "meta": {
      "pagination": {
        "page": 1,
        "page_size": 20,
        "total": 0,
        "total_pages": 1,
        "sort_by": "alias",
        "sort_order": "asc"
      },
      "filters": { "alias": "S6850" }
    }
  },
  "message": ""
}
```
- **失败响应示例（503）**：
```json
{
  "success": false,
  "error": {
    "code": "CATALOG_SEED_UNAVAILABLE",
    "message": "Reviewed catalog seed is unavailable",
    "request_id": "req_cat_alias_01"
  },
  "detail": "Reviewed catalog seed is unavailable"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `CATALOG_FILTER_INVALID` | 筛选参数非法 |
| `403` | `CATALOG_PERMISSION_DENIED` | 权限不足 |
| `503` | `CATALOG_SEED_UNAVAILABLE` / `CATALOG_SEED_INVALID` | 种子不可用或畸形 |
| `500` | `CATALOG_ERROR` | 目录服务内部异常 |

---

## 别名解析演练（`POST /api/knowledge/catalog/resolve`）

### 1. 接口描述
- **功能说明**：对输入型号/别名字符串执行只读 dry-run 候选匹配（明确禁止用于驱动选择 `driver_selection_allowed: false`）。
- **鉴权与权限**：需登录并拥有 `knowledge_catalog:resolve` 权限。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；`limit` 范围 `1..50`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/catalog/resolve`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `query` | Body | 是 | `string` | 待解析的型号/别名文本，长度 `1..256` |
| `limit` | Body | 否 | `integer` | 返回候选上限，默认 `20`，范围 `1..50` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Alias dry-run completed"}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `candidates` | `object[]` | 候选别名项（每项附带匹配到的 `model` 对象或 `null`） |
| `persistence_status` | `string` | 持久化状态 |
| `tenant_id` | `string` | 租户 ID |
| `dry_run` | `boolean` | 固定为 `true` |
| `read_only` | `boolean` | 固定为 `true` |
| `collection_kind` | `string` | 固定为 `"official_catalog"` |
| `mutable` | `boolean` | 固定为 `false` |
| `boundary` | `object` | 边界说明 |
| `driver_selection_allowed` | `boolean` | 固定为 `false` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/catalog/resolve" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"query": "S6850", "limit": 10}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/knowledge/catalog/resolve", json_body={"query": "S6850", "limit": 10})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "candidates": [],
    "tenant_id": "tenant-default",
    "dry_run": true,
    "read_only": true,
    "collection_kind": "official_catalog",
    "mutable": false,
    "driver_selection_allowed": false
  },
  "message": "Alias dry-run completed"
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "CATALOG_QUERY_REQUIRED",
    "message": "query is required",
    "request_id": "req_cat_res_01"
  },
  "detail": "query is required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `CATALOG_QUERY_REQUIRED` | `query` 为空 |
| `403` | `CATALOG_PERMISSION_DENIED` | 权限不足 |
| `503` | `CATALOG_SEED_UNAVAILABLE` | 种子不可用 |
| `500` | `CATALOG_ERROR` | 目录服务内部异常 |

---

## 查询目录版本列表（`GET /api/knowledge/catalog/versions`）

### 1. 接口描述
- **功能说明**：查询当前租户的产品目录版本注册记录、当前激活版本与审计事件。
- **鉴权与权限**：需登录并拥有 `knowledge_catalog:read` 权限。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/catalog/versions`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `persistence_status` | `string` | 固定为 `"contract_only_ephemeral_version_registry"` |
| `tenant_id` | `string` | 租户 ID |
| `active_version_id` | `string \| null` | 当前激活版本 ID |
| `active_version_ids` | `string[]` | 历史/当前激活版本 ID 列表 |
| `versions` | `object[]` | 版本记录数组 |
| `audit_events` | `object[]` | 关联审计事件 |
| `rollback_supported` | `boolean` | 是否支持回滚 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/catalog/versions" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/catalog/versions")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "persistence_status": "contract_only_ephemeral_version_registry",
    "tenant_id": "tenant-default",
    "active_version_id": null,
    "active_version_ids": [],
    "versions": [],
    "audit_events": [],
    "rollback_supported": false
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "CATALOG_PERMISSION_DENIED",
    "message": "Catalog master-data permission is required",
    "request_id": "req_cat_ver_01"
  },
  "detail": "Catalog master-data permission is required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `CATALOG_PERMISSION_DENIED` | 权限不足 |
| `500` | `CATALOG_ERROR` | 目录服务内部异常 |

---

## 预览目录版本导入差异（`POST /api/knowledge/catalog/versions/preview`）

### 1. 接口描述
- **功能说明**：对提交的产品与别名版本包执行 dry-run 校验与差异预览，不修改激活目录。
- **鉴权与权限**：需登录并拥有 `knowledge_catalog:review` 权限。
- **限额与约束**：`models` 范围 `1..5000`，`aliases` 范围 `0..10000`；禁止携带敏感字段或授予驱动/写权限。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/catalog/versions/preview`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `version` | Body | 是 | `string` | 版本标签（匹配 `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`） |
| `models` | Body | 是 | `object[]` | 产品型号列表（1..5000 项），每项需含 `product_model_id`、`vendor_id`、`vendor_name`、`family_code`、`family_name`、`series_code`、`series_name`、`model_code`、`display_name` 等 |
| `aliases` | Body | 否 | `object[]` | 别名列表（0..10000 项），每项含 `product_model_id`、`alias`、`alias_kind`（`exact`/`canonical`/`prefix`/`trigram`）、`status` 等 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Catalog version diff preview completed"}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `persistence_status` | `string` | 持久化状态 |
| `tenant_id` | `string` | 租户 ID |
| `dry_run` | `boolean` | 固定为 `true` |
| `valid` | `boolean` | 版本包是否合法 |
| `can_import` | `boolean` | 是否可执行导入 |
| `baseline` | `object` | 基线版本摘要（仅合法时返回） |
| `candidate` | `object` | 候选版本摘要（仅合法时返回） |
| `validation` | `object` | 校验详情 |
| `diff` | `object` | 差异统计（单维上限 200 条） |
| `rollback_target_version_id` | `string \| null` | 建议回滚目标版本 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/catalog/versions/preview" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "version": "2026.12.1",
    "models": [
      {
        "product_model_id": "h3c:s6850-56hf",
        "vendor_id": "h3c",
        "vendor_name": "H3C",
        "family_code": "switch",
        "family_name": "交换机",
        "series_code": "s6850",
        "series_name": "S6850",
        "model_code": "S6850-56HF",
        "display_name": "H3C S6850-56HF"
      }
    ],
    "aliases": []
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/catalog/versions/preview",
    json_body={
        "version": "2026.12.1",
        "models": [{"product_model_id": "h3c:s6850-56hf", "vendor_id": "h3c", "vendor_name": "H3C", "family_code": "switch", "family_name": "交换机", "series_code": "s6850", "series_name": "S6850", "model_code": "S6850-56HF", "display_name": "H3C S6850-56HF"}],
        "aliases": [],
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "persistence_status": "contract_only_ephemeral_version_registry",
    "tenant_id": "tenant-default",
    "dry_run": true,
    "valid": true,
    "can_import": true,
    "validation": {},
    "diff": {}
  },
  "message": "Catalog version diff preview completed"
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "VERSION_INVALID",
    "message": "version must use bounded letters, numbers, dot, underscore, or dash",
    "request_id": "req_cat_prev_01"
  },
  "detail": "version must use bounded letters, numbers, dot, underscore, or dash"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `VERSION_INVALID` / `MODEL_COUNT_INVALID` / `MODEL_DUPLICATE` / `ALIAS_COUNT_INVALID` / `ALIAS_MODEL_NOT_FOUND` / `ALIAS_TENANT_MISMATCH` / `ALIAS_KIND_INVALID` / `ALIAS_DUPLICATE_ACTIVE` / `DRIVER_AUTHORITY_FORBIDDEN` / `SECRET_FIELD_FORBIDDEN` / `SECRET_VALUE_FORBIDDEN` / `CONTROL_CHARACTER_FORBIDDEN` | 版本包结构、引用完整性或安全约束校验失败 |
| `403` | `TENANT_SCOPE_DENIED` | 跨租户导入被拒绝 |
| `503` | `CATALOG_SEED_UNAVAILABLE` / `CATALOG_SEED_INVALID` | 基线种子不可用 |
| `500` | `CATALOG_ERROR` | 目录服务内部异常 |

---

## 导入目录版本（`POST /api/knowledge/catalog/versions/import`）

### 1. 接口描述
- **功能说明**：受控导入新的产品目录与别名版本包，执行乐观并发校验、写审计事件并切换当前激活版本。
- **鉴权与权限**：需登录并拥有 `knowledge_catalog:import` 权限。
- **限额与约束**：必须显式传 `confirm: true`；若传入 `expected_active_version_id` 与当前不符返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/catalog/versions/import`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `version` | Body | 是 | `string` | 版本标签，长度 `1..64` |
| `models` | Body | 是 | `object[]` | 产品型号列表（1..5000 项） |
| `aliases` | Body | 否 | `object[]` | 别名列表（0..10000 项） |
| `expected_active_version_id` | Body | 否 | `string` | 乐观锁期望当前激活版本 ID，默认 `""`，最大 128 字符 |
| `confirm` | Body | 是 | `boolean` | 二次确认标志，必须为 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Catalog version imported"}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `persistence_status` | `string` | 持久化状态 |
| `tenant_id` | `string` | 租户 ID |
| `imported` | `boolean` | 是否已导入 |
| `active_version_id` | `string` | 新的激活版本 ID |
| `rollback_target_version_id` | `string \| null` | 回滚目标版本 ID |
| `diff` | `object` | 变更差异 |
| `audit_event_id` | `string` | 审计事件 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/catalog/versions/import" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "version": "2026.12.1",
    "models": [
      {
        "product_model_id": "h3c:s6850-56hf",
        "vendor_id": "h3c",
        "vendor_name": "H3C",
        "family_code": "switch",
        "family_name": "交换机",
        "series_code": "s6850",
        "series_name": "S6850",
        "model_code": "S6850-56HF",
        "display_name": "H3C S6850-56HF"
      }
    ],
    "aliases": [],
    "expected_active_version_id": "",
    "confirm": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/catalog/versions/import",
    json_body={
        "version": "2026.12.1",
        "models": [{"product_model_id": "h3c:s6850-56hf", "vendor_id": "h3c", "vendor_name": "H3C", "family_code": "switch", "family_name": "交换机", "series_code": "s6850", "series_name": "S6850", "model_code": "S6850-56HF", "display_name": "H3C S6850-56HF"}],
        "aliases": [],
        "expected_active_version_id": "",
        "confirm": True,
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "persistence_status": "contract_only_ephemeral_version_registry",
    "tenant_id": "tenant-default",
    "imported": true,
    "active_version_id": "2026.12.1",
    "rollback_target_version_id": null,
    "diff": {},
    "audit_event_id": "aud_cat_imp_01"
  },
  "message": "Catalog version imported"
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "IMPORT_CONFIRMATION_REQUIRED",
    "message": "Import requires explicit confirm=true",
    "request_id": "req_cat_imp_01"
  },
  "detail": "Import requires explicit confirm=true"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `IMPORT_CONFIRMATION_REQUIRED` | 未传入 `confirm=true` |
| `403` | `TENANT_SCOPE_DENIED` | 跨租户导入被拒绝 |
| `409` | `STALE_ACTIVE_VERSION` / `CATALOG_VERSION_NOOP` / `CATALOG_VERSION_CONFLICT` | 激活版本已变更、重复/无变化或版本标签内容冲突 |
| `500` | `CATALOG_ERROR` | 目录服务内部异常 |

---

## 回滚目录版本（`POST /api/knowledge/catalog/versions/{version_id}/rollback`）

### 1. 接口描述
- **功能说明**：将当前激活产品目录回滚到指定历史版本并记录审计事件。
- **鉴权与权限**：需登录并拥有 `knowledge_catalog:rollback` 权限。
- **限额与约束**：必须显式传 `confirm: true`；校验 `expected_active_version_id`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/catalog/versions/{version_id}/rollback`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `version_id` | Path | 是 | `string` | 回滚目标版本 ID，长度 `1..128` |
| `expected_active_version_id` | Body | 否 | `string` | 乐观锁期望当前激活版本 ID，默认 `""`，最大 128 字符 |
| `confirm` | Body | 是 | `boolean` | 二次确认标志，必须为 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Catalog version rolled back"}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `persistence_status` | `string` | 持久化状态 |
| `tenant_id` | `string` | 租户 ID |
| `rolled_back` | `boolean` | 是否已回滚 |
| `active_version_id` | `string` | 回滚后激活版本 ID |
| `previous_active_version_id` | `string \| null` | 回滚前激活版本 ID |
| `diff` | `object` | 变更差异 |
| `audit_event_id` | `string` | 审计事件 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/catalog/versions/2026.11.1/rollback" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"expected_active_version_id": "2026.12.1", "confirm": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/catalog/versions/2026.11.1/rollback",
    json_body={"expected_active_version_id": "2026.12.1", "confirm": True},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "persistence_status": "contract_only_ephemeral_version_registry",
    "tenant_id": "tenant-default",
    "rolled_back": true,
    "active_version_id": "2026.11.1",
    "previous_active_version_id": "2026.12.1",
    "diff": {},
    "audit_event_id": "aud_cat_rb_01"
  },
  "message": "Catalog version rolled back"
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "CATALOG_VERSION_NOT_FOUND",
    "message": "Rollback target was not found",
    "request_id": "req_cat_rb_01"
  },
  "detail": "Rollback target was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `ROLLBACK_CONFIRMATION_REQUIRED` | 未传入 `confirm=true` |
| `404` | `CATALOG_VERSION_NOT_FOUND` | 回滚目标版本不存在 |
| `409` | `STALE_ACTIVE_VERSION` / `ROLLBACK_NOOP` | 激活版本已变更或目标即当前版本 |
| `500` | `CATALOG_ERROR` | 目录服务内部异常 |

---

## 获取自定义集合边界说明（`GET /api/knowledge/collections/boundary`）

### 1. 接口描述
- **功能说明**：返回官方产品目录与租户自定义集合之间的读写隔离边界元数据。
- **鉴权与权限**：需登录并拥有 `knowledge_collection:read` 权限。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/collections/boundary`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `persistence_status` | `string` | 持久化状态（`"contract_only_ephemeral_custom_collection_registry"`） |
| `official_catalog` | `object` | 官方目录边界（`read_only: true`、`mutable: false`、`mutation_routes: []` 等） |
| `custom_collection` | `object` | 自定义集合边界（`read_only: false`、`mutable: true`、`tenant_scoped: true`、`official_rows_are_references_only: true`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/collections/boundary" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/collections/boundary")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "persistence_status": "contract_only_ephemeral_custom_collection_registry",
    "official_catalog": {
      "collection_kind": "official_catalog",
      "read_only": true,
      "mutable": false,
      "mutation_routes": []
    },
    "custom_collection": {
      "collection_kind": "custom",
      "read_only": false,
      "mutable": true,
      "tenant_scoped": true,
      "official_rows_are_references_only": true
    }
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "PERMISSION_DENIED",
    "message": "权限不足",
    "request_id": "req_col_bnd_01"
  },
  "detail": "权限不足"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询自定义集合列表（`GET /api/knowledge/collections`）

### 1. 接口描述
- **功能说明**：按租户查询自定义集合列表（与官方目录严格隔离）。
- **鉴权与权限**：需登录并拥有 `knowledge_collection:read` 权限。
- **限额与约束**：合法状态集合：`all`、`draft`、`active`、`disabled`、`archived`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/collections`（同时注册尾斜杠别名 `GET /api/knowledge/collections/`）
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `status` | Query | 否 | `string` | 状态筛选，默认 `"all"`，最大 32 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": ""}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `persistence_status` | `string` | 持久化状态 |
| `tenant_id` | `string` | 租户 ID |
| `collection_kind` | `string` | 固定为 `"custom"` |
| `read_only` | `boolean` | 固定为 `false` |
| `items` | `object[]` | 自定义集合数组 |
| `total` | `integer` | 总数 |
| `boundary` | `object` | 边界说明 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/collections?status=all" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/collections", params={"status": "all"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "persistence_status": "contract_only_ephemeral_custom_collection_registry",
    "tenant_id": "tenant-default",
    "collection_kind": "custom",
    "read_only": false,
    "items": [],
    "total": 0,
    "boundary": {}
  },
  "message": ""
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "COLLECTION_STATUS_INVALID",
    "message": "status filter is invalid",
    "request_id": "req_col_list_01"
  },
  "detail": "status filter is invalid"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `COLLECTION_STATUS_INVALID` | 非法状态过滤值 |
| `403` | `COLLECTION_PERMISSION_DENIED` | 权限不足 |
| `500` | `COLLECTION_ERROR` | 集合服务内部异常 |

---

## 创建自定义集合（`POST /api/knowledge/collections`）

### 1. 接口描述
- **功能说明**：在当前租户下创建一个自定义集合，引用官方产品目录型号时仅保存引用 ID，不影响官方目录。
- **鉴权与权限**：需登录并拥有 `knowledge_collection:create` 权限。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；`code` 必须为小写 slug；`catalog_model_refs` 上限 500 项；写审计事件后提交。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/collections`（同时注册尾斜杠别名 `POST /api/knowledge/collections/`）
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `code` | Body | 是 | `string` | 小写唯一编码 slug，长度 `3..64` |
| `name` | Body | 是 | `string` | 集合名称，长度 `1..128` |
| `description` | Body | 否 | `string` | 描述信息，默认 `""`，最大 1024 字符 |
| `acl` | Body | 否 | `object` | 键为字符串、值为 `string[]` 的 ACL 策略对象，默认 `{}` |
| `catalog_model_refs` | Body | 否 | `string[]` | 引用的官方产品型号 ID 列表，默认 `[]`，上限 500 项 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Custom collection created"}`，`data` 含 `id`、`tenant_id`、`code`、`name`、`description`、`collection_kind`、`status`、`acl`、`catalog_model_refs`、`official`（固定 `false`）及 `audit_events`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/collections" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "code": "core-switch-ops",
    "name": "核心交换机运维集合",
    "description": "仅包含核心层常用机型",
    "catalog_model_refs": ["h3c:s6850-56hf"]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/collections",
    json_body={
        "code": "core-switch-ops",
        "name": "核心交换机运维集合",
        "description": "仅包含核心层常用机型",
        "catalog_model_refs": ["h3c:s6850-56hf"],
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "custom:tenant-default:01a2b3",
    "tenant_id": "tenant-default",
    "code": "core-switch-ops",
    "name": "核心交换机运维集合",
    "collection_kind": "custom",
    "status": "draft",
    "official": false,
    "catalog_model_refs": ["h3c:s6850-56hf"]
  },
  "message": "Custom collection created"
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "COLLECTION_CODE_CONFLICT",
    "message": "A custom collection with this code already exists",
    "request_id": "req_col_cr_01"
  },
  "detail": "A custom collection with this code already exists"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `COLLECTION_CODE_INVALID` / `COLLECTION_FIELD_INVALID` / `COLLECTION_ACL_INVALID` / `COLLECTION_ACL_FIELD_FORBIDDEN` / `COLLECTION_MODEL_REFS_INVALID` / `COLLECTION_KIND_SERVER_AUTHORITY` / `COLLECTION_FIELD_FORBIDDEN` | 编码、ACL 或字段校验失败 |
| `403` | `COLLECTION_PERMISSION_DENIED` | 权限不足 |
| `409` | `COLLECTION_CODE_CONFLICT` | 同租户下 `code` 已存在 |
| `500` | `COLLECTION_ERROR` | 集合服务内部异常 |

---

## 更新自定义集合（`PATCH /api/knowledge/collections/{collection_id}`）

### 1. 接口描述
- **功能说明**：部分更新指定自定义集合的名称、描述、ACL、型号引用或状态，禁止修改官方目录集合及已归档集合。
- **鉴权与权限**：需登录并拥有 `knowledge_collection:update` 权限。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；仅更新非 `null` 字段；支持 `expected_updated_at` 乐观锁。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/knowledge/collections/{collection_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collection_id` | Path | 是 | `string` | 集合 ID，长度 `1..256` |
| `name` | Body | 否 | `string \| null` | 集合名称，长度 `1..128` |
| `description` | Body | 否 | `string \| null` | 描述，最大 1024 字符 |
| `acl` | Body | 否 | `object \| null` | ACL 策略对象（值为 `string[]`） |
| `catalog_model_refs` | Body | 否 | `string[] \| null` | 官方型号引用列表，上限 500 项 |
| `status` | Body | 否 | `string \| null` | 状态，最大 32 字符 |
| `expected_updated_at` | Body | 否 | `string` | 乐观锁期望更新时间，默认 `""`，最大 64 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Custom collection updated"}`，`data` 为更新后的自定义集合对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://198.51.100.10/api/knowledge/collections/custom:tenant-default:01a2b3" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "核心交换机集合 V2", "status": "active"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch(
    "/api/knowledge/collections/custom:tenant-default:01a2b3",
    json_body={"name": "核心交换机集合 V2", "status": "active"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "custom:tenant-default:01a2b3",
    "name": "核心交换机集合 V2",
    "status": "active"
  },
  "message": "Custom collection updated"
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "COLLECTION_STALE",
    "message": "Collection changed since it was read",
    "request_id": "req_col_up_01"
  },
  "detail": "Collection changed since it was read"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `COLLECTION_FIELD_INVALID` / `COLLECTION_ACL_INVALID` / `COLLECTION_MODEL_REFS_INVALID` / `COLLECTION_STATUS_INVALID` / `COLLECTION_FIELD_FORBIDDEN` | 字段校验未通过 |
| `403` | `COLLECTION_PERMISSION_DENIED` / `COLLECTION_OFFICIAL_READ_ONLY` | 权限不足或试图修改官方只读集合 |
| `404` | `COLLECTION_NOT_FOUND` | 集合不存在 |
| `409` | `COLLECTION_ARCHIVED` / `COLLECTION_STALE` | 集合已归档不可改或乐观锁冲突 |
| `500` | `COLLECTION_ERROR` | 集合服务内部异常 |

---

## 归档自定义集合（`POST /api/knowledge/collections/{collection_id}/archive`）

### 1. 接口描述
- **功能说明**：归档指定自定义集合（不可再编辑），需显式确认并记录审计事件。
- **鉴权与权限**：需登录并拥有 `knowledge_collection:archive` 权限。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；必须传 `confirm: true`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/collections/{collection_id}/archive`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `collection_id` | Path | 是 | `string` | 集合 ID，长度 `1..256` |
| `expected_updated_at` | Body | 否 | `string` | 乐观锁期望更新时间，默认 `""`，最大 64 字符 |
| `confirm` | Body | 是 | `boolean` | 二次确认标志，必须为 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Custom collection archived"}`，`data` 为归档后的自定义集合对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/collections/custom:tenant-default:01a2b3/archive" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"confirm": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/collections/custom:tenant-default:01a2b3/archive",
    json_body={"confirm": True},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "custom:tenant-default:01a2b3",
    "status": "archived"
  },
  "message": "Custom collection archived"
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "COLLECTION_CONFIRM_REQUIRED",
    "message": "confirm must be true to archive a collection",
    "request_id": "req_col_ar_01"
  },
  "detail": "confirm must be true to archive a collection"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `COLLECTION_CONFIRM_REQUIRED` | 未传入 `confirm=true` |
| `403` | `COLLECTION_PERMISSION_DENIED` / `COLLECTION_OFFICIAL_READ_ONLY` | 权限不足或试图归档官方集合 |
| `404` | `COLLECTION_NOT_FOUND` | 集合不存在 |
| `409` | `COLLECTION_STALE` | 乐观锁冲突 |
| `500` | `COLLECTION_ERROR` | 集合服务内部异常 |

---

## 查询官方源补充建议列表（`GET /api/knowledge/ingestion/official-source-suggestions`）

### 1. 接口描述
- **功能说明**：按租户分页查询检索/运维过程中沉淀的官方源补充建议。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限。
- **限额与约束**：`page_size` 范围 `1..100`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/ingestion/official-source-suggestions`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `status` | Query | 否 | `string` | 状态过滤，默认 `"pending"`，最大 32 字符 |
| `search` | Query | 否 | `string` | 关键词搜索，默认 `""`，最大 128 字符 |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小值 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 补充建议记录列表 |
| `total` | `integer` | 总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/ingestion/official-source-suggestions?status=pending&page=1" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/knowledge/ingestion/official-source-suggestions",
    params={"status": "pending", "page": "1"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "items": [],
    "total": 0,
    "page": 1,
    "page_size": 20,
    "total_pages": 1
  }
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "PERMISSION_DENIED",
    "message": "权限不足",
    "request_id": "req_ing_sug_01"
  },
  "detail": "权限不足"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 审核官方源补充建议（`POST /api/knowledge/ingestion/official-source-suggestions/{suggestion_id}/review`）

### 1. 接口描述
- **功能说明**：批准或驳回一条官方源补充建议；批准时要求厂商、型号、软件版本、特性与官方 URL 全部确认完整。
- **鉴权与权限**：需登录并拥有 `knowledge_source:update` 权限。
- **限额与约束**：请求体严格模式（`extra="forbid"`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/ingestion/official-source-suggestions/{suggestion_id}/review`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `suggestion_id` | Path | 是 | `string` | 补充建议 ID |
| `decision` | Body | 是 | `string` | 审核结论，匹配 `^(approve\|reject)$` |
| `vendor` | Body | 否 | `string` | 确认的厂商，默认 `""`，最大 128 字符 |
| `product_model` | Body | 否 | `string` | 确认的产品型号，默认 `""`，最大 256 字符 |
| `software_release` | Body | 否 | `string` | 确认的软件版本，默认 `""`，最大 128 字符 |
| `feature` | Body | 否 | `string` | 确认的特性名，默认 `""`，最大 128 字符 |
| `url` | Body | 否 | `string` | 确认的官方 URL，默认 `""`，最大 4096 字符 |
| `source_kind` | Body | 否 | `string` | 来源子类，默认 `""`，最大 64 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Official source suggestion reviewed"}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 审核后状态 |
| `reviewer_id` | `string` | 审核人 ID |
| `reviewed_at` | `string` | 审核时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/ingestion/official-source-suggestions/sug_01/review" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "decision": "approve",
    "vendor": "h3c",
    "product_model": "S6850-56HF",
    "software_release": "R6616",
    "feature": "bgp",
    "url": "https://docs.example.com/s6850/bgp"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/ingestion/official-source-suggestions/sug_01/review",
    json_body={
        "decision": "approve",
        "vendor": "h3c",
        "product_model": "S6850-56HF",
        "software_release": "R6616",
        "feature": "bgp",
        "url": "https://docs.example.com/s6850/bgp",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "status": "approved",
    "reviewer_id": "u_01",
    "reviewed_at": "2026-12-20T10:00:00Z"
  },
  "message": "Official source suggestion reviewed"
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "OFFICIAL_SUGGESTION_ALREADY_REVIEWED",
    "message": "Official source suggestion has already been reviewed",
    "request_id": "req_ing_rev_01"
  },
  "detail": "Official source suggestion has already been reviewed"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `OFFICIAL_SUGGESTION_DECISION_INVALID` / `OFFICIAL_SUGGESTION_SCOPE_INCOMPLETE` | 决策非法或批准时信息不完整 |
| `404` | `OFFICIAL_SUGGESTION_NOT_FOUND` | 建议不存在 |
| `409` | `OFFICIAL_SUGGESTION_ALREADY_REVIEWED` | 已被审核，禁止重复提交 |

---

## 查询摄取作业列表（`GET /api/knowledge/ingestion/jobs`）

### 1. 接口描述
- **功能说明**：分页查询当前租户/可见范围内的知识摄取作业摘要快照（隐藏 worker `fencing_token` 与 `lease_owner`）。
- **鉴权与权限**：需登录并拥有 `knowledge_import:read` 权限；无 `knowledge_import:manage` 时仅可见本人创建的作业。
- **限额与约束**：`page_size` 范围 `1..100`；错误历史与审计事件仅在详情/错误接口返回。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/ingestion/jobs`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `execution_state` | Query | 否 | `string` | 执行状态筛选，默认 `""`，最大 32 字符 |
| `phase` | Query | 否 | `string` | 阶段筛选，默认 `""`，最大 32 字符 |
| `job_kind` | Query | 否 | `string` | 作业类型筛选，默认 `""`，最大 64 字符 |
| `search` | Query | 否 | `string` | 关键词搜索，默认 `""`，最大 128 字符 |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小值 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：含 `success`、`data`、`items`、`count`、`total`、`page`、`page_size`、`total_pages`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object[]` | 作业摘要列表（字段含 `id`、`job_kind`、`status`、`lifecycle_status`、`execution_state`、`phase`、`total_count`、`processed_count`、`parsed_count`、`failed_count`、`succeeded_count`、`skipped_count`、`retryable_failed_count`、`error_count`、`progress_percent`、`retry_count`、`max_retries`、`attempt_no`、`lease_held`、`lease_owner` 等） |
| `items` | `object[]` | 同 `data` |
| `count` | `integer` | 匹配总数 |
| `total` | `integer` | 同 `count` |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/ingestion/jobs?page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/ingestion/jobs", params={"page": "1", "page_size": "20"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "job_01",
      "job_kind": "official_url",
      "execution_state": "succeeded",
      "phase": "completed",
      "total_count": 1,
      "processed_count": 1,
      "succeeded_count": 1,
      "failed_count": 0,
      "progress_percent": 100.0,
      "lease_held": false,
      "lease_owner": ""
    }
  ],
  "items": [
    {
      "id": "job_01",
      "job_kind": "official_url",
      "execution_state": "succeeded",
      "phase": "completed",
      "total_count": 1,
      "processed_count": 1,
      "succeeded_count": 1,
      "failed_count": 0,
      "progress_percent": 100.0,
      "lease_held": false,
      "lease_owner": ""
    }
  ],
  "count": 1,
  "total": 1,
  "page": 1,
  "page_size": 20,
  "total_pages": 1
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "INVALID_PIPELINE_INPUT",
    "message": "page must be >= 1 and page_size must be between 1 and 100",
    "request_id": "req_ing_jobs_01"
  },
  "detail": "page must be >= 1 and page_size must be between 1 and 100"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_PIPELINE_INPUT` | 分页或筛选参数非法 |
| `500` | `INGESTION_JOB_ERROR` | 作业查询内部异常 |

---

## 获取摄取作业详情（`GET /api/knowledge/ingestion/jobs/{job_id}`）

### 1. 接口描述
- **功能说明**：获取指定摄取作业的完整脱敏快照（移除 `fencing_token`，清空 `lease_owner`）。
- **鉴权与权限**：需登录并拥有 `knowledge_import:read` 权限，且受租户与归属人隔离约束。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/ingestion/jobs/{job_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 摄取作业 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object}`，`data` 为公开作业快照（含 `id`、`tenant_id`、`job_kind`、`idempotency_key`、`scope_fingerprint`、`dry_run`、`status`、`lifecycle_status`、`execution_state`、`phase`、时间戳、计数、错误与审计事件等）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/ingestion/jobs/job_01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/ingestion/jobs/job_01")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "job_01",
    "tenant_id": "tenant-default",
    "job_kind": "official_url",
    "execution_state": "succeeded",
    "phase": "completed",
    "progress_percent": 100.0,
    "lease_held": false,
    "lease_owner": ""
  }
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "JOB_NOT_FOUND",
    "message": "The ingestion job was not found",
    "request_id": "req_ing_job_01"
  },
  "detail": "The ingestion job was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `JOB_NOT_FOUND` | 作业不存在或无权查看 |

---

## 获取摄取作业错误列表（`GET /api/knowledge/ingestion/jobs/{job_id}/errors`）

### 1. 接口描述
- **功能说明**：获取指定摄取作业的最近错误摘要与结构化错误列表。
- **鉴权与权限**：需登录并拥有 `knowledge_import:read` 权限，且受租户与归属人隔离约束。
- **限额与约束**：无查询参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/ingestion/jobs/{job_id}/errors`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 摄取作业 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `job_id` | `string` | 作业 ID |
| `phase` | `string` | 当前阶段 |
| `execution_state` | `string` | 执行状态 |
| `last_error_code` | `string` | 最近错误码 |
| `last_error_at` | `string \| null` | 最近错误时间 |
| `error_count` | `integer` | 错误总数 |
| `errors` | `object[]` | 结构化错误对象数组（含 `code`、`safe_message`、`phase`、`item_id`、`source_id`、`attempt_no`、`retryable`、`occurred_at`、`correlation_id`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/ingestion/jobs/job_01/errors" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/knowledge/ingestion/jobs/job_01/errors")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "job_id": "job_01",
    "phase": "failed",
    "execution_state": "failed",
    "last_error_code": "SOURCE_TIMEOUT",
    "last_error_at": "2026-12-20T10:00:00Z",
    "error_count": 1,
    "errors": [
      {
        "code": "SOURCE_TIMEOUT",
        "safe_message": "Source fetch timed out",
        "phase": "fetching",
        "retryable": true
      }
    ]
  }
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "JOB_NOT_FOUND",
    "message": "The ingestion job was not found",
    "request_id": "req_ing_err_01"
  },
  "detail": "The ingestion job was not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `JOB_NOT_FOUND` | 作业不存在或无权查看 |

---

## 取消摄取作业（`POST /api/knowledge/ingestion/jobs/{job_id}/cancel`）

### 1. 接口描述
- **功能说明**：对非终态摄取作业提交取消请求。
- **鉴权与权限**：需登录并拥有 `knowledge_import:cancel` 权限，且受租户与归属人隔离约束。
- **限额与约束**：请求体可选，启用 `extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/ingestion/jobs/{job_id}/cancel`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 摄取作业 ID |
| `reason` | Body | 否 | `string` | 取消原因，默认 `""`，最大 1024 字符 |
| `request_id` | Body | 否 | `string` | 追踪请求 ID，默认 `""`，最大 256 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Ingestion cancellation accepted"}`，`data` 为公开作业快照。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/ingestion/jobs/job_01/cancel" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"reason": "人工中止"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/knowledge/ingestion/jobs/job_01/cancel", json_body={"reason": "人工中止"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "job_01",
    "execution_state": "cancelled",
    "lease_held": false,
    "lease_owner": ""
  },
  "message": "Ingestion cancellation accepted"
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "CANCEL_NOT_ALLOWED",
    "message": "A terminal job cannot be cancelled",
    "request_id": "req_ing_can_01"
  },
  "detail": "A terminal job cannot be cancelled"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `JOB_NOT_FOUND` | 作业不存在或无权操作 |
| `409` | `CANCEL_NOT_ALLOWED` | 终态或当前状态不允许取消 |
| `500` | `INGESTION_JOB_ERROR` | 作业控制内部异常 |

---

## 重试摄取作业（`POST /api/knowledge/ingestion/jobs/{job_id}/retry`）

### 1. 接口描述
- **功能说明**：对失败状态的摄取作业创建新的重试作业尝试（不会原地覆盖原终态作业）。
- **鉴权与权限**：需登录并拥有 `knowledge_import:retry` 权限，且受租户与归属人隔离约束。
- **限额与约束**：仅允许重试处于失败态且仍有重试预算的作业；请求体可选，启用 `extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/ingestion/jobs/{job_id}/retry`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 待重试的失败作业 ID |
| `request_id` | Body | 否 | `string` | 追踪请求 ID，默认 `""`，最大 256 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Ingestion retry accepted"}`，`data` 为新创建的重试作业公开快照（含 `retry_of_job_id`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/ingestion/jobs/job_01/retry" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/knowledge/ingestion/jobs/job_01/retry", json_body={})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "job_02",
    "retry_of_job_id": "job_01",
    "execution_state": "queued",
    "phase": "accepted"
  },
  "message": "Ingestion retry accepted"
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "RETRY_NOT_ALLOWED",
    "message": "Only a failed ingestion job can be retried",
    "request_id": "req_ing_ret_01"
  },
  "detail": "Only a failed ingestion job can be retried"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `JOB_NOT_FOUND` | 作业不存在或无权操作 |
| `409` | `RETRY_NOT_ALLOWED` / `RETRY_ALREADY_SCHEDULED` / `RETRY_BUDGET_EXHAUSTED` | 非失败作业、已在等待重试或重试预算耗尽 |
| `500` | `INGESTION_JOB_ERROR` | 作业控制内部异常 |

---

## 导入单个官方 URL（`POST /api/knowledge/ingestion/official-url`）

### 1. 接口描述
- **功能说明**：受控抓取单个经过条款审阅的官方 URL，生成源版本/文档记录；当 `publish_to_knowledge_base=true` 时可续跑解析入库。
- **鉴权与权限**：需登录并拥有 `knowledge_source:create` 权限。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；`terms_review_status` 必须为 `approved`、`waived` 或 `not_required`；`max_retries` 范围 `0..5`；需后续续跑时返回 `202`，直接成功返回 `200`，有界源失败返回 `502`（响应体保留作业错误供观测）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/ingestion/official-url`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `url` | Body | 是 | `string` | 官方 HTTPS URL，长度 `8..4096` |
| `source_kind` | Body | 否 | `string` | 官方来源子类，默认 `"product_page"`，长度 `1..64` |
| `vendor` | Body | 是 | `string` | 厂商名称，长度 `1..128` |
| `product_family` | Body | 是 | `string` | 产品族名称，长度 `1..256` |
| `version_scope` | Body | 是 | `object` | 版本范围对象，仅允许 `primary` 与 `compatibility` 字符串键 |
| `terms_review_status` | Body | 是 | `string` | 条款审阅状态（`approved`、`waived`、`not_required`），长度 `1..32` |
| `reviewer` | Body | 否 | `string` | 审阅人，默认 `""`，最大 256 字符 |
| `reviewed_at` | Body | 否 | `string` | 审阅时间，默认 `""`，最大 128 字符 |
| `name` | Body | 否 | `string` | 名称，默认 `""`，最大 256 字符 |
| `description` | Body | 否 | `string` | 描述，默认 `""`，最大 4000 字符 |
| `feature` | Body | 否 | `string` | 可选特性绑定，默认 `""`，最大 128 字符 |
| `feature_domain` | Body | 否 | `string` | 可选特性域，默认 `""`，最大 128 字符 |
| `idempotency_key` | Body | 否 | `string` | 幂等键，默认 `""`，最大 256 字符 |
| `request_id` | Body | 否 | `string` | 追踪请求 ID，默认 `""`，最大 256 字符 |
| `max_retries` | Body | 否 | `integer` | 最大重试次数，默认 `1`，范围 `0..5` |
| `publish_to_knowledge_base` | Body | 否 | `boolean` | 是否续跑解析并发布到知识库，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK` / `202 Accepted`（源侧失败时返回 `502 Bad Gateway`）
- **响应体**：标准包裹 `{"success": boolean, "data": object, "message": string}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 导入是否成功 |
| `job` | `object` | 脱敏摄取作业快照 |
| `source` | `object` | 关联知识源对象 |
| `version` | `object \| null` | 源版本记录 |
| `document` | `object \| null` | 文档记录 |
| `document_version` | `object \| null` | 文档版本记录 |
| `document_version_decision` | `string \| null` | 版本决策结果 |
| `source_observation` | `object \| null` | 刷新观测记录 |
| `merged` | `boolean` | 是否合并到已有版本 |
| `fetch` | `object \| null` | 抓取摘要 |
| `replayed` | `boolean` | 是否命中幂等重放 |
| `idempotency` | `object \| null` | 幂等信息 |
| `continuation_required` | `boolean` | 是否需要异步续跑（为 `true` 时返回 `202`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/ingestion/official-url" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "url": "https://docs.example.com/s6850/bgp",
    "vendor": "h3c",
    "product_family": "S6850",
    "version_scope": {"primary": "R6616", "compatibility": ""},
    "terms_review_status": "approved",
    "publish_to_knowledge_base": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/ingestion/official-url",
    json_body={
        "url": "https://docs.example.com/s6850/bgp",
        "vendor": "h3c",
        "product_family": "S6850",
        "version_scope": {"primary": "R6616", "compatibility": ""},
        "terms_review_status": "approved",
        "publish_to_knowledge_base": True,
    },
)
print(resp)
```
- **成功响应示例（202）**：
```json
{
  "success": true,
  "data": {
    "success": true,
    "job": { "id": "job_url_01", "execution_state": "queued" },
    "continuation_required": true,
    "replayed": false
  },
  "message": "Official URL import accepted"
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "IMPORT_TERMS_REVIEW_REQUIRED",
    "message": "terms_review_status must be approved, waived, or not_required",
    "request_id": "req_ing_url_01"
  },
  "detail": "terms_review_status must be approved, waived, or not_required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `IMPORT_INPUT_INVALID` / `IMPORT_VERSION_SCOPE_INVALID` / `IMPORT_SOURCE_KIND_INVALID` / `IMPORT_RETRY_INVALID` / `PUBLISH_CONTENT_EMPTY` | 输入载荷、版本范围、来源类型或内容非法 |
| `403` | `IMPORT_TERMS_REVIEW_REQUIRED` / `SOURCE_VALIDATION_FAILED` | 条款未审阅或未通过源校验门禁 |
| `409` | `SOURCE_NOT_COLLECTABLE` | 当前生命周期状态不允许采集 |
| `502` | — | 有界源站抓取失败，详情见响应体 `data.job` |
| `500` | `INGESTION_IMPORT_ERROR` | 导入服务内部异常 |

---

## 批量导入官方 Seed URL（`POST /api/knowledge/ingestion/official-seed-batch`）

### 1. 接口描述
- **功能说明**：按服务端控速策略（RPM、并发、退避）批量采集一组已审阅的官方 Seed URL。
- **鉴权与权限**：需登录并拥有 `knowledge_source:create` 权限。
- **限额与约束**：请求体严格模式（`extra="forbid"`）；`items` 上限 `20` 条；`rate_limit_per_minute` 范围 `1..30`；`concurrency` 范围 `1..4`；`backoff_base_seconds` 范围 `0..5.0`；规范化后 URL 必须唯一。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/ingestion/official-seed-batch`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `items` | Body | 是 | `object[]` | `OfficialUrlImportRequest` 对象数组，数量 `1..20` |
| `rate_limit_per_minute` | Body | 否 | `integer` | 每分钟限速，默认 `6`，范围 `1..30` |
| `concurrency` | Body | 否 | `integer` | 并发数，默认 `2`，范围 `1..4` |
| `backoff_base_seconds` | Body | 否 | `number` | 退避基准秒数，默认 `0.25`，范围 `0..5.0` |
| `request_id` | Body | 否 | `string` | 追踪请求 ID，默认 `""`，最大 256 字符 |

### 4. 输出参数
- **成功状态码**：`202 Accepted`
- **响应体**：标准包裹 `{"success": true, "data": object, "message": "Official Seed batch accepted"}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `batch_id` | `string` | 批次 ID |
| `tenant_id` | `string` | 租户 ID |
| `item_count` | `integer` | 总项数 |
| `succeeded_count` | `integer` | 成功项数 |
| `failed_count` | `integer` | 失败项数 |
| `rate_limit_per_minute` | `integer` | 生效限速 |
| `concurrency` | `integer` | 生效并发 |
| `backoff_base_seconds` | `number` | 生效退避基数 |
| `elapsed_ms` | `number` | 执行耗时（毫秒） |
| `items` | `object[]` | 逐项结果 |
| `alerts` | `object[]` | 触发的站点异常告警 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/ingestion/official-seed-batch" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "items": [
      {
        "url": "https://docs.example.com/s6850/bgp",
        "vendor": "h3c",
        "product_family": "S6850",
        "version_scope": {"primary": "R6616"},
        "terms_review_status": "approved"
      }
    ],
    "rate_limit_per_minute": 6,
    "concurrency": 2
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/knowledge/ingestion/official-seed-batch",
    json_body={
        "items": [{"url": "https://docs.example.com/s6850/bgp", "vendor": "h3c", "product_family": "S6850", "version_scope": {"primary": "R6616"}, "terms_review_status": "approved"}],
        "rate_limit_per_minute": 6,
        "concurrency": 2,
    },
)
print(resp)
```
- **成功响应示例（202）**：
```json
{
  "success": true,
  "data": {
    "batch_id": "seed_01",
    "tenant_id": "tenant-default",
    "item_count": 1,
    "succeeded_count": 1,
    "failed_count": 0,
    "rate_limit_per_minute": 6,
    "concurrency": 2,
    "backoff_base_seconds": 0.25,
    "elapsed_ms": 120.5,
    "items": [],
    "alerts": []
  },
  "message": "Official Seed batch accepted"
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "SEED_DUPLICATE_URL",
    "message": "Seed URLs must be unique after canonicalization",
    "request_id": "req_ing_seed_01"
  },
  "detail": "Seed URLs must be unique after canonicalization"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `SEED_ITEMS_INVALID` / `SEED_BATCH_SIZE_INVALID` / `SEED_RATE_LIMIT_INVALID` / `SEED_CONCURRENCY_INVALID` / `SEED_BACKOFF_INVALID` / `SEED_ITEM_INVALID` | 批次参数或单条项不合法 |
| `409` | `SEED_DUPLICATE_URL` | 规范化后存在重复 URL |
| `500` | `SEED_BATCH_ERROR` | 批量采集内部异常 |

---

## 查询官方站点异常告警（`GET /api/knowledge/ingestion/official-site-alerts`）

### 1. 接口描述
- **功能说明**：查询官方 Seed 采集期间产生的站点异常告警记录（如限流、连续失败等）。
- **鉴权与权限**：需登录并拥有 `knowledge_source:read` 权限。
- **限额与约束**：`limit` 范围 `1..200`；`status` 允许 `open` 或 `resolved`（空串表示全部）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/knowledge/ingestion/official-site-alerts`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `host` | Query | 否 | `string` | 主机名过滤，默认 `""`，最大 255 字符 |
| `status` | Query | 否 | `string` | 状态过滤（`open` / `resolved`），默认 `""`，最大 16 字符 |
| `limit` | Query | 否 | `integer` | 返回上限，默认 `50`，范围 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：含 `success`、`data`、`items`、`count`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功 |
| `data` | `object[]` | 站点异常告警数组 |
| `items` | `object[]` | 同 `data` |
| `count` | `integer` | 返回条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://198.51.100.10/api/knowledge/ingestion/official-site-alerts?status=open&limit=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/knowledge/ingestion/official-site-alerts",
    params={"status": "open", "limit": "50"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [],
  "items": [],
  "count": 0
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "SITE_ALERT_STATUS_INVALID",
    "message": "status must be open or resolved",
    "request_id": "req_ing_alert_01"
  },
  "detail": "status must be open or resolved"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `SITE_ALERT_LIMIT_INVALID` / `SITE_ALERT_STATUS_INVALID` | 参数非法 |
| `500` | `SITE_ALERT_READ_ERROR` | 告警读取内部异常 |

---

## 导入本地官方文件（`POST /api/knowledge/ingestion/official-file`）

### 1. 接口描述
- **功能说明**：通过 `multipart/form-data` 上传单个已审阅的本地官方文件（支持 PDF、DOCX、HTML、Markdown、TXT、JSON、YAML、CSV、XML），校验文件魔数/UTF-8 编码与来源 URL 证据一致性；响应绝不回传文件字节。
- **鉴权与权限**：需登录并拥有 `knowledge_source:create` 权限。
- **限额与约束**：单文件硬上限 `20 MB`（`20,000,000` 字节）；禁止空文件及文本文件包含二进制控制字节。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/ingestion/official-file`
- **请求头**：`Content-Type: multipart/form-data`

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `file` | Form | 是 | `object` | 上传文件（`UploadFile`），上限 20 MB |
| `source_url` | Form | 是 | `string` | 官方来源 URL |
| `vendor` | Form | 是 | `string` | 厂商名称 |
| `product_family` | Form | 是 | `string` | 产品族名称 |
| `terms_review_status` | Form | 是 | `string` | 条款审阅状态（`approved`、`waived`、`not_required`） |
| `version_scope_primary` | Form | 否 | `string` | 主版本范围，默认 `""` |
| `version_scope_compatibility` | Form | 否 | `string` | 兼容版本范围，默认 `""` |
| `version_scope` | Form | 否 | `string` | JSON 字符串形式的完整版本范围（优先于分开字段），默认 `""` |
| `source_kind` | Form | 否 | `string` | 官方来源子类，默认 `"product_page"` |
| `reviewer` | Form | 否 | `string` | 审阅人，默认 `""` |
| `reviewed_at` | Form | 否 | `string` | 审阅时间，默认 `""` |
| `evidence_url` | Form | 否 | `string` | 溯源证据 URL（若传入须等于官方 `source_url`），默认 `""` |
| `name` | Form | 否 | `string` | 名称，默认 `""` |
| `description` | Form | 否 | `string` | 描述，默认 `""` |
| `idempotency_key` | Form | 否 | `string` | 幂等键，默认 `""` |
| `request_id` | Form | 否 | `string` | 追踪请求 ID，默认 `""` |
| `max_retries` | Form | 否 | `integer` | 最大重试次数，默认 `1`，范围 `0..5` |

### 4. 输出参数
- **成功状态码**：`200 OK` / `202 Accepted`（失败时返回 `502 Bad Gateway`）
- **响应体**：标准包裹 `{"success": boolean, "data": object, "message": string}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 导入是否成功 |
| `job` | `object` | 脱敏作业快照 |
| `source` | `object` | 知识源对象 |
| `version` | `object \| null` | 源版本对象 |
| `provenance` | `object` | 溯源信息 |
| `replayed` | `boolean` | 是否命中幂等重放 |
| `continuation_required` | `boolean` | 是否需要异步续跑（为 `true` 时返回 `202`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/ingestion/official-file" \
  -H "Authorization: Bearer <jwt_token>" \
  -F "file=@./s6850-guide.pdf" \
  -F "source_url=https://docs.example.com/s6850-guide.pdf" \
  -F "vendor=h3c" \
  -F "product_family=S6850" \
  -F "terms_review_status=approved" \
  -F "version_scope_primary=R6616"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
files = {
    "file": ("s6850-guide.pdf", open("./s6850-guide.pdf", "rb")),
}
try:
    resp = client.post("/api/knowledge/ingestion/official-file", form_fields={"source_url": "https://docs.example.com/s6850-guide.pdf", "vendor": "h3c", "product_family": "S6850", "terms_review_status": "approved", "version_scope_primary": "R6616"}, files=files)
finally:
    for _, fobj in files.values():
        fobj.close()
print(resp)
```
- **成功响应示例（202）**：
```json
{
  "success": true,
  "data": {
    "success": true,
    "job": { "id": "job_file_01", "execution_state": "queued" },
    "replayed": false,
    "continuation_required": true
  },
  "message": "Official file import accepted"
}
```
- **失败响应示例（413）**：
```json
{
  "success": false,
  "error": {
    "code": "LOCAL_FILE_TOO_LARGE",
    "message": "Local official file exceeds the 20 MB limit",
    "request_id": "req_ing_file_01"
  },
  "detail": "Local official file exceeds the 20 MB limit"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `IMPORT_VERSION_SCOPE_INVALID` / `LOCAL_FILE_EMPTY` / `LOCAL_FILE_NAME_INVALID` / `LOCAL_FILE_TYPE_FORBIDDEN` / `LOCAL_FILE_CONTENT_TYPE_MISMATCH` / `LOCAL_FILE_MAGIC_MISMATCH` / `LOCAL_FILE_BINARY_FORBIDDEN` / `LOCAL_FILE_ENCODING_INVALID` / `IMPORT_SOURCE_KIND_INVALID` / `IMPORT_RETRY_INVALID` | 文件类型/魔数/编码或表单参数非法 |
| `403` | `IMPORT_TERMS_REVIEW_REQUIRED` / `SOURCE_PERMISSION_DENIED` / `PROVENANCE_EVIDENCE_URL_MISMATCH` | 条款未审阅、权限不足或证据 URL 不一致 |
| `413` | `LOCAL_FILE_TOO_LARGE` | 超过 20 MB 上限 |
| `502` | — | 有界导入失败，详情见响应体 `data.job` |
| `500` | `INGESTION_LOCAL_FILE_ERROR` | 本地文件导入内部异常 |

---

## 导入企业 SOP 文件（`POST /api/knowledge/ingestion/enterprise-sop`）

### 1. 接口描述
- **功能说明**：上传单个租户私有企业 SOP 文档；密级由服务端强制锁定为 `INTERNAL`，拒绝绑定外部源 URL。
- **鉴权与权限**：需登录并拥有 `knowledge_source:create` 权限。
- **限额与约束**：单文件硬上限 `20 MB`（`20,000,000` 字节）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/ingestion/enterprise-sop`
- **请求头**：`Content-Type: multipart/form-data`

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `file` | Form | 是 | `object` | 上传文件（`UploadFile`），上限 20 MB |
| `title` | Form | 否 | `string` | 文档标题，默认 `""` |
| `owner` | Form | 否 | `string` | 责任人，默认 `""` |
| `department` | Form | 否 | `string` | 归属部门，默认 `""` |
| `classification` | Form | 否 | `string` | 密级，默认 `"INTERNAL"`（服务端强制校验为 `INTERNAL`） |
| `description` | Form | 否 | `string` | 描述，默认 `""` |
| `idempotency_key` | Form | 否 | `string` | 幂等键，默认 `""` |
| `request_id` | Form | 否 | `string` | 追踪请求 ID，默认 `""` |
| `max_retries` | Form | 否 | `integer` | 最大重试次数，默认 `1`，范围 `0..5` |

### 4. 输出参数
- **成功状态码**：`200 OK` / `202 Accepted`（失败时返回 `502 Bad Gateway`）
- **响应体**：标准包裹 `{"success": boolean, "data": object, "message": string}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 导入是否成功 |
| `job` | `object` | 脱敏作业快照 |
| `source` | `object` | 知识源对象 |
| `version` | `object \| null` | 源版本对象 |
| `provenance` | `object` | 溯源信息 |
| `classification` | `string` | 固定为 `"INTERNAL"` |
| `replayed` | `boolean` | 是否命中幂等重放 |
| `continuation_required` | `boolean` | 是否需要异步续跑 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/ingestion/enterprise-sop" \
  -H "Authorization: Bearer <jwt_token>" \
  -F "file=@./bgp-cutover-sop.pdf" \
  -F "title=BGP 割接 SOP" \
  -F "department=network-operations" \
  -F "classification=INTERNAL"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
files = {
    "file": ("bgp-cutover-sop.pdf", open("./bgp-cutover-sop.pdf", "rb")),
}
try:
    resp = client.post("/api/knowledge/ingestion/enterprise-sop", form_fields={"title": "BGP 割接 SOP", "department": "network-operations", "classification": "INTERNAL"}, files=files)
finally:
    for _, fobj in files.values():
        fobj.close()
print(resp)
```
- **成功响应示例（202）**：
```json
{
  "success": true,
  "data": {
    "success": true,
    "job": { "id": "job_sop_01", "execution_state": "queued" },
    "classification": "INTERNAL",
    "replayed": false,
    "continuation_required": true
  },
  "message": "Enterprise SOP import accepted"
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "SOP_CLASSIFICATION_FORBIDDEN",
    "message": "Enterprise SOP imports are forced to INTERNAL classification",
    "request_id": "req_ing_sop_01"
  },
  "detail": "Enterprise SOP imports are forced to INTERNAL classification"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `IMPORT_INPUT_INVALID` / `IMPORT_RETRY_INVALID` / `LOCAL_FILE_EMPTY` / `LOCAL_FILE_TYPE_FORBIDDEN` | 参数或文件格式非法 |
| `403` | `SOURCE_PERMISSION_DENIED` / `SOP_EXTERNAL_SOURCE_FORBIDDEN` / `SOP_CLASSIFICATION_FORBIDDEN` / `SOURCE_VALIDATION_FAILED` | 权限不足、携带外部 URL 或密级非 `INTERNAL` |
| `409` | `SOURCE_NOT_COLLECTABLE` | 当前生命周期状态不允许采集 |
| `413` | `LOCAL_FILE_TOO_LARGE` | 超过 20 MB 上限 |
| `502` | — | 有界导入失败，详情见响应体 `data.job` |
| `500` | `INGESTION_SOP_ERROR` | 企业 SOP 导入内部异常 |

---

## 批量导入企业 SOP 文件（`POST /api/knowledge/ingestion/enterprise-sop/batch`）

### 1. 接口描述
- **功能说明**：批量上传多个 PDF/DOCX 企业 SOP 文件，采用文件级提交策略（`file_level_commit`），为每个文件创建独立受控摄取作业。
- **鉴权与权限**：需登录并拥有 `knowledge_source:create` 权限。
- **限额与约束**：文件数 `1..20` 个；单文件上限 `20 MB`，批次总字节上限 `50 MB`（`50,000,000` 字节）；密级强制 `INTERNAL`；至少成功受理 1 个返回 `202`，全部失败返回 `422`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/knowledge/ingestion/enterprise-sop/batch`
- **请求头**：`Content-Type: multipart/form-data`

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `files` | Form | 是 | `object[]` | 上传文件列表（`UploadFile[]`），数量 `1..20`，总大小上限 50 MB |
| `owner` | Form | 否 | `string` | 责任人，默认 `""` |
| `department` | Form | 否 | `string` | 归属部门，默认 `"network-operations"` |
| `description` | Form | 否 | `string` | 描述，默认 `"Batch enterprise SOP import"` |
| `request_id` | Form | 否 | `string` | 追踪请求 ID 前缀（自动追加 `:1`..`:n`），默认 `""` |
| `max_retries` | Form | 否 | `integer` | 单文件最大重试次数，默认 `1`，范围 `0..5` |

### 4. 输出参数
- **成功状态码**：`202 Accepted`（全部失败时返回 `422 Unprocessable Entity`）
- **响应体**：标准包裹 `{"success": boolean, "data": object, "message": string}`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `strategy` | `string` | 固定为 `"file_level_commit"` |
| `total` | `integer` | 提交文件总数 |
| `accepted` | `integer` | 成功受理文件数 |
| `failed` | `integer` | 失败文件数 |
| `items` | `object[]` | 逐文件结果（含 `filename`、`status`、`success`、`job`、`error`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://198.51.100.10/api/knowledge/ingestion/enterprise-sop/batch" \
  -H "Authorization: Bearer <jwt_token>" \
  -F "files=@./sop-1.pdf" \
  -F "files=@./sop-2.docx" \
  -F "department=network-operations"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
files = {
    "files": ("sop-2.docx", open("./sop-2.docx", "rb")),
}
try:
    resp = client.post("/api/knowledge/ingestion/enterprise-sop/batch", form_fields={"department": "network-operations"}, files=files)
finally:
    for _, fobj in files.values():
        fobj.close()
print(resp)
```
- **成功响应示例（202）**：
```json
{
  "success": true,
  "data": {
    "strategy": "file_level_commit",
    "total": 2,
    "accepted": 2,
    "failed": 0,
    "items": [
      { "filename": "sop-1.pdf", "status": "queued", "success": true, "job": { "id": "job_b1" }, "error": null },
      { "filename": "sop-2.docx", "status": "queued", "success": true, "job": { "id": "job_b2" }, "error": null }
    ]
  },
  "message": "Accepted 2 of 2 enterprise SOP files"
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "SOP_BATCH_COUNT_INVALID",
    "message": "Batch must contain between 1 and 20 files",
    "request_id": "req_ing_sopb_01"
  },
  "detail": "Batch must contain between 1 and 20 files"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `SOP_BATCH_COUNT_INVALID` | 文件数量不在 `1..20` 范围内 |
| `413` | `SOP_BATCH_TOO_LARGE` / `LOCAL_FILE_TOO_LARGE` | 批次总大小超过 50 MB 或单文件超过 20 MB |
| `422` | — | 所有文件均未能受理，逐文件错误见 `data.items[].error` |
