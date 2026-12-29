# AI 中心平台与治理接口

本文件覆盖 Nexora AI 中心平台、模型路由、提示词中心、运维分析、审计用量、只读 Agent、变更治理、安全网关与只读诊断共 9 个子路由、**67** 个已挂载接口（统一挂载于 `/api/ai` 前缀下）。

公共 JWT 会话认证、RBAC 角色权限约定参见 [authentication.md](../../authentication.md)；公共 HTTP 状态码与错误响应约定参见 [error-codes.md](../../error-codes.md)。

> **AI 权限点与默认角色矩阵**（源定义见 `backend/ai/security/permissions.py`）：
> - `Administrator`：拥有全部 `ai.*` 权限（含 `ai.provider.manage`、`ai.model.manage`、`ai.prompt.manage`、`ai.usage.view`、`ai.security.manage`、`ai.security.events`、`ai.security.incident`）。
> - `Operator`：默认拥有 `ai.view`、`ai.use`、`ai.command_explain`、`ai.config_analyze`、`ai.diff_analyze`、`ai.alarm_analyze`、`ai.assistant`、`ai.copilot.use`、`ai.audit.view`、`ai.agent.use`、`ai.copilot.feedback`、`ai.diagnostics.run`。
> - `Viewer`：默认拥有 `ai.view`、`ai.command_explain`、`ai.config_analyze`、`ai.diff_analyze`、`ai.alarm_analyze`；仅当账号显式启用 `ai_copilot_enabled=true` 时额外授予 `ai.copilot.use` 与 `ai.copilot.feedback`。
> - 所有示例中的 Bearer Token 均使用占位符 `<jwt_token>`，IP 使用 RFC 5737 文档网段（`198.51.100.x`）。

## 路由分组总览

| 子模块 | 挂载前缀 | 接口数 | 主要职责 |
|---|---|---:|---|
| `providers.py` | `/api/ai/providers` | 10 | 供应商 CRUD、密钥轮换/吊销/历史、健康状态与连通性探针 |
| `models.py` | `/api/ai/models` | 16 | 模型目录发现与导入、模型 CRUD、SLA 健康聚合、ACL 与场景路由 |
| `prompts.py` | `/api/ai/prompts` | 8 | 提示词模板管理、不可变版本历史、差异对比、回滚与审计日志 |
| `analyze.py` | `/api/ai/analyze` | 4 | 命令解释、配置分析、配置 Diff 分析与告警关联分析 |
| `usage.py` | `/api/ai` | 3 | 全员 AI 请求审计日志、Token/费用汇总与低基数运行指标 |
| `agents.py` | `/api/ai/agents` | 5 | Agent 与只读工具注册表、多步执行、取消与轨迹追踪 |
| `governance.py` | `/api/ai/governance` | 3 | AI 配置生成（签发 `plan_token`）、提交变更草稿与已下线审批捷径 |
| `security.py` | `/api/ai/security` | 15 | 安全策略、临时测试透传模式、Dry-run 检测、Kill Switch、事件与事故管理、适配器审计、附件预检 |
| `diagnostics.py` | `/api/ai/diagnostics` | 3 | 只读网络诊断计划生成、授权执行与粘贴 CLI 输出解析 |

---

# 一、AI 供应商管理（`/api/ai/providers`）

## 查询供应商列表（`GET /api/ai/providers`）

### 1. 接口描述
- **功能说明**：查询已配置的 AI 供应商列表。未传 `page` 且未传任何筛选条件时直接返回数组（兼容旧版读取方）；传入 `page` 或任意筛选参数时返回分页信封与分面统计 `facets`。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.provider.manage`（默认仅 `Administrator`）。
- **限额与约束**：`page_size` 默认 `20`，范围 `1..100`；`search` 最大 256 字符；`api_key` 原文永不返回，仅返回脱敏字段 `api_key_masked`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/providers`
- **请求头**：无特有请求头（认证头参见公共规范）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `search` | Query | 否 | `string` | 按名称、类型、`base_url`、数据区域、健康状态或标签模糊搜索（默认 `""`，最大 256 字符） |
| `data_region` | Query | 否 | `string` | 按数据区域精确过滤（忽略大小写，最大 64 字符） |
| `health_status` | Query | 否 | `string` | 按健康状态精确过滤（忽略大小写，最大 32 字符） |
| `enabled` | Query | 否 | `boolean \| null` | 按启用状态过滤（默认 `null` 不过滤） |
| `provider_type` | Query | 否 | `string` | 按供应商类型精确过滤（忽略大小写，最大 64 字符） |
| `tag` | Query | 否 | `string` | 按标签值筛选（忽略大小写，最大 64 字符） |
| `page` | Query | 否 | `integer \| null` | 页码，从 `1` 开始；传入该参数或任意筛选条件时启用分页响应 |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：非分页模式下返回供应商对象数组 `object[]`；分页模式下返回分页对象（字段如下）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 当前页供应商记录列表，元素结构同 `POST /api/ai/providers` 响应体 |
| `total` | `integer` | 符合筛选条件的总记录数 |
| `page` | `integer` | 实际返回页码（超过总页数时自动钳制为 `total_pages`） |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数（至少为 `1`） |
| `facets` | `object` | 全部供应商的分面值集合，包含 `data_regions`、`health_statuses`、`provider_types`、`tags`（均为 `string[]`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/providers?page=1&page_size=20&enabled=true" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/providers", params={"page": "1", "page_size": "20", "enabled": "true"})
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "prov_a1b2c3d4e5f6",
      "name": "DeepSeek Prod",
      "provider_type": "deepseek",
      "base_url": "https://api.deepseek.com",
      "api_key_masked": "sk-****9f2a",
      "timeout": 30,
      "max_retries": 3,
      "proxy_url": null,
      "enabled": true,
      "tags": ["prod"],
      "data_region": "cn",
      "allowed_data_classification": "INTERNAL",
      "no_training_confirmed": true,
      "retention_days": 30,
      "data_processing_agreement_ref": "DPA-2026-001",
      "agreement_reviewed_at": "2026-10-01",
      "approved_endpoint_patterns": ["https://api.deepseek.com"],
      "created_by": "admin",
      "created_at": "2026-10-01T08:00:00+00:00",
      "updated_at": "2026-10-01T08:00:00+00:00",
      "health_status": "healthy",
      "last_health_check_at": "2026-12-29T05:00:00+00:00",
      "last_success_at": "2026-12-29T05:00:00+00:00",
      "last_error_code": null
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "total_pages": 1,
  "facets": {
    "data_regions": ["cn"],
    "health_statuses": ["healthy"],
    "provider_types": ["deepseek"],
    "tags": ["prod"]
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.provider.manage' (role 'Viewer')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建供应商（`POST /api/ai/providers`）

### 1. 接口描述
- **功能说明**：创建 AI 供应商记录，对 `api_key` 与 `proxy_url` 进行加密存储并校验外发策略及白名单；若指定 `default_model_code`，会同时创建初始 `chat` 模型并为缺失的默认场景补齐路由。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.provider.manage`。
- **限额与约束**：非本地回环 Ollama/Local 端点强制要求 HTTPS，且主机须满足部署级白名单 `AI_PROVIDER_ENDPOINT_ALLOWLIST`；DeepSeek 仅允许官方 HTTPS 地址 `https://api.deepseek.com` 或 `https://api.deepseek.com/v1`。传入 `api_key` 时必须已配置主密钥。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/providers`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 供应商显示名称（全局唯一） |
| `provider_type` | Body | 是 | `string` | 支持值：`anthropic`、`deepseek`、`openai`、`openai_compatible`、`azure_openai`、`ollama`、`local`、`qwen`（自动转小写并把 `-` 转为 `_`） |
| `base_url` | Body | 否 | `string \| null` | API 基础地址；运行时必填以校验外发策略 |
| `api_key` | Body | 否 | `string \| null` | 明文 API Key，服务端加密存储并记录密钥版本 `v1` |
| `default_model_code` | Body | 否 | `string \| null` | 初始模型编码（单行，最大 256 字符） |
| `timeout` | Body | 否 | `integer` | 请求超时秒数，默认 `30`，范围 `1..600` |
| `max_retries` | Body | 否 | `integer` | 最大重试次数，默认 `3`，范围 `0..10` |
| `proxy_url` | Body | 否 | `string \| null` | 出站代理 URL（主机须在部署级白名单内，加密存储） |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |
| `tags` | Body | 否 | `string[]` | 标签列表，默认 `[]`，最多 32 项 |
| `data_region` | Body | 否 | `string` | 数据驻留区域，默认 `"unknown"`，最大 64 字符 |
| `allowed_data_classification` | Body | 否 | `string` | 允许外发的最高数据分类：`PUBLIC`、`INTERNAL`、`CONFIDENTIAL`，默认 `"PUBLIC"` |
| `no_training_confirmed` | Body | 否 | `boolean` | 是否已确认供应商不用于训练，默认 `false` |
| `retention_days` | Body | 否 | `integer \| null` | 数据保留天数，范围 `0..3650` |
| `data_processing_agreement_ref` | Body | 否 | `string \| null` | DPA 协议编号/引用，最大 256 字符 |
| `agreement_reviewed_at` | Body | 否 | `string \| null` | 协议审核日期/时间，最大 64 字符 |
| `approved_endpoint_patterns` | Body | 否 | `string[]` | 批准的 HTTPS 外发端点模式列表，最多 32 项；留空自动填充当前 `base_url` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：供应商详情对象（`AIProviderResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 供应商 ID（格式 `prov_<12位hex>`） |
| `name` | `string` | 供应商显示名称 |
| `provider_type` | `string` | 归一化后的供应商类型 |
| `base_url` | `string \| null` | API 基础地址 |
| `api_key_masked` | `string \| null` | 脱敏后的 API Key（未配置为 `null`） |
| `timeout` | `integer` | 超时秒数 |
| `max_retries` | `integer` | 最大重试次数 |
| `proxy_url` | `string \| null` | 脱敏代理摘要（无效或含凭据时脱敏为 `"(set)"`） |
| `enabled` | `boolean` | 是否启用 |
| `tags` | `string[]` | 标签列表 |
| `data_region` | `string` | 数据区域 |
| `allowed_data_classification` | `string` | 允许外发的最高数据分类 |
| `no_training_confirmed` | `boolean` | 不用于训练确认标志 |
| `retention_days` | `integer \| null` | 数据保留天数 |
| `data_processing_agreement_ref` | `string \| null` | DPA 引用 |
| `agreement_reviewed_at` | `string \| null` | 协议审核时间 |
| `approved_endpoint_patterns` | `string[]` | 已批准的端点模式列表 |
| `created_by` | `string \| null` | 创建人用户名 |
| `created_at` | `string` | 创建时间（ISO-8601 UTC） |
| `updated_at` | `string` | 更新时间（ISO-8601 UTC） |
| `health_status` | `string` | 健康状态，创建时为 `"unknown"` |
| `last_health_check_at` | `string \| null` | 最近一次健康检查时间 |
| `last_success_at` | `string \| null` | 最近一次成功调用时间 |
| `last_error_code` | `string \| null` | 最近一次错误码 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/providers" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "DeepSeek Prod",
    "provider_type": "deepseek",
    "base_url": "https://api.deepseek.com",
    "api_key": "sk-example-placeholder",
    "default_model_code": "deepseek-chat",
    "data_region": "cn",
    "allowed_data_classification": "INTERNAL",
    "no_training_confirmed": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/providers",
    json_body={
        "name": "DeepSeek Prod",
        "provider_type": "deepseek",
        "base_url": "https://api.deepseek.com",
        "api_key": "sk-example-placeholder",
        "default_model_code": "deepseek-chat",
        "data_region": "cn",
        "allowed_data_classification": "INTERNAL",
        "no_training_confirmed": True,
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "prov_a1b2c3d4e5f6",
  "name": "DeepSeek Prod",
  "provider_type": "deepseek",
  "base_url": "https://api.deepseek.com",
  "api_key_masked": "sk-****lder",
  "timeout": 30,
  "max_retries": 3,
  "proxy_url": null,
  "enabled": true,
  "tags": [],
  "data_region": "cn",
  "allowed_data_classification": "INTERNAL",
  "no_training_confirmed": true,
  "retention_days": null,
  "data_processing_agreement_ref": null,
  "agreement_reviewed_at": null,
  "approved_endpoint_patterns": ["https://api.deepseek.com"],
  "created_by": "admin",
  "created_at": "2026-12-29T06:00:00+00:00",
  "updated_at": "2026-12-29T06:00:00+00:00",
  "health_status": "unknown",
  "last_health_check_at": null,
  "last_success_at": null,
  "last_error_code": null
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "AI_PROVIDER_ALLOWLIST_EXCEEDS_DEPLOYMENT",
    "message": "外发白名单超出了部署级白名单的范围：https://evil.example.com。",
    "details": {
      "rejected_patterns": ["https://evil.example.com"],
      "deployment_allowlist_configured": true
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `AI_PROVIDER_ALLOWLIST_EXCEEDS_DEPLOYMENT` | `approved_endpoint_patterns` 超出部署级 `AI_PROVIDER_ENDPOINT_ALLOWLIST` 范围 |
| `400` | `HTTP_400` | 缺少 `base_url`、非 HTTPS、代理 URL 非法或未在白名单、DeepSeek 非官方端点或模式未覆盖 `base_url` |
| `409` | `HTTP_409` | 供应商名称 `name` 已存在 |
| `503` | `HTTP_503` | 未配置主密钥导致密钥或代理无法加密存储 |

---

## 更新供应商（`PUT /api/ai/providers/{provider_id}`）

### 1. 接口描述
- **功能说明**：局部更新供应商配置、代理、外发白名单与密钥。若 `base_url` 主机或 `provider_type` 发生变更且未同时提交新 `api_key`，服务端会自动清空旧密钥并记录失效审计；密钥或端点变更会重置健康状态与限流器/熔断状态。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.provider.manage`。
- **限额与约束**：显式传 `proxy_url: null` 或空串可清空代理；显式传 `api_key: ""` 会清空已有密钥并标记旧密钥失效；变更涉及高危字段时记录 `high` 级别审计事件。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/ai/providers/{provider_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Path | 是 | `string` | 供应商 ID |
| `name` | Body | 否 | `string \| null` | 供应商名称（须唯一） |
| `provider_type` | Body | 否 | `string \| null` | 供应商类型（允许值同创建接口） |
| `base_url` | Body | 否 | `string \| null` | API 基础地址 |
| `api_key` | Body | 否 | `string \| null` | 新明文 API Key；传空串可清除旧密钥 |
| `timeout` | Body | 否 | `integer \| null` | 超时秒数，范围 `1..600` |
| `max_retries` | Body | 否 | `integer \| null` | 最大重试次数，范围 `0..10` |
| `proxy_url` | Body | 否 | `string \| null` | 出站代理 URL；显式传 `null` 或 `""` 可清除 |
| `enabled` | Body | 否 | `boolean \| null` | 是否启用 |
| `tags` | Body | 否 | `string[] \| null` | 标签列表，最多 32 项 |
| `data_region` | Body | 否 | `string \| null` | 数据区域，最大 64 字符 |
| `allowed_data_classification` | Body | 否 | `string \| null` | `PUBLIC`、`INTERNAL`、`CONFIDENTIAL` |
| `no_training_confirmed` | Body | 否 | `boolean \| null` | 不用于训练确认标志 |
| `retention_days` | Body | 否 | `integer \| null` | 数据保留天数，范围 `0..3650` |
| `data_processing_agreement_ref` | Body | 否 | `string \| null` | DPA 引用，最大 256 字符 |
| `agreement_reviewed_at` | Body | 否 | `string \| null` | 协议审核日期/时间，最大 64 字符 |
| `approved_endpoint_patterns` | Body | 否 | `string[] \| null` | 已批准外发端点模式，最多 32 项 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的供应商详情对象，字段同 `POST /api/ai/providers` 响应体。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/ai/providers/prov_a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"timeout": 60, "enabled": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/ai/providers/prov_a1b2c3d4e5f6", json_body={"timeout": 60, "enabled": True})
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "prov_a1b2c3d4e5f6",
  "name": "DeepSeek Prod",
  "provider_type": "deepseek",
  "base_url": "https://api.deepseek.com",
  "api_key_masked": "sk-****lder",
  "timeout": 60,
  "max_retries": 3,
  "proxy_url": null,
  "enabled": true,
  "tags": [],
  "data_region": "cn",
  "allowed_data_classification": "INTERNAL",
  "no_training_confirmed": true,
  "retention_days": null,
  "data_processing_agreement_ref": null,
  "agreement_reviewed_at": null,
  "approved_endpoint_patterns": ["https://api.deepseek.com"],
  "created_by": "admin",
  "created_at": "2026-12-29T06:00:00+00:00",
  "updated_at": "2026-12-29T06:05:00+00:00",
  "health_status": "healthy",
  "last_health_check_at": "2026-12-29T06:01:00+00:00",
  "last_success_at": "2026-12-29T06:01:00+00:00",
  "last_error_code": null
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Provider 'prov_missing' not found."
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `AI_PROVIDER_ALLOWLIST_EXCEEDS_DEPLOYMENT` | 外发端点模式超出部署级白名单 |
| `400` | `HTTP_400` | 端点、代理或外发策略校验失败 |
| `404` | `HTTP_404` | 供应商不存在 |
| `409` | `HTTP_409` | 供应商名称与已有记录冲突 |
| `503` | `HTTP_503` | 主密钥未配置或已存储代理配置不可解密 |

---

## 删除供应商（`DELETE /api/ai/providers/{provider_id}`）

### 1. 接口描述
- **功能说明**：物理删除指定供应商记录并写入高危删除审计日志；若仍关联任何模型则拒绝删除。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.provider.manage`。
- **限额与约束**：删除前建议先调用 `GET /api/ai/providers/{provider_id}/delete-preview` 检查关联模型与路由。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ai/providers/{provider_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Path | 是 | `string` | 供应商 ID |

### 4. 输出参数
- **成功状态码**：`204 No Content`
- **响应头**：公共响应头。
- **响应体**：空。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/ai/providers/prov_a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/ai/providers/prov_a1b2c3d4e5f6")
print(resp)
```
- **成功响应示例**：
```text
HTTP/1.1 204 No Content
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "AI_PROVIDER_HAS_MODELS",
    "message": "该 Provider 仍关联模型，暂时不能删除。请先处理关联模型；如果只是暂时不用，可以直接停用 Provider。",
    "details": {
      "model_count": 2,
      "next_action": "disable_provider_or_remove_models"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 供应商不存在 |
| `409` | `AI_PROVIDER_HAS_MODELS` | 供应商仍关联模型，禁止物理删除 |

---

## 预览供应商删除影响（`GET /api/ai/providers/{provider_id}/delete-preview`）

### 1. 接口描述
- **功能说明**：只读预览删除某供应商前受影响的关联模型与业务场景路由列表，并返回 `can_delete` 标志。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.provider.manage`。
- **限额与约束**：无破坏性操作。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/providers/{provider_id}/delete-preview`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Path | 是 | `string` | 供应商 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：删除影响评估对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `provider_id` | `string` | 供应商 ID |
| `provider_name` | `string` | 供应商名称 |
| `enabled` | `boolean` | 是否启用 |
| `model_count` | `integer` | 关联模型数量 |
| `models` | `object[]` | 模型摘要列表（含 `id`、`name`、`enabled`） |
| `route_count` | `integer` | 关联场景路由数量 |
| `routes` | `object[]` | 场景路由列表（含 `scene`、`model_id`、`fallback_model_id`） |
| `can_delete` | `boolean` | 当且仅当 `model_count == 0` 且 `route_count == 0` 时为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/providers/prov_a1b2c3d4e5f6/delete-preview" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/providers/prov_a1b2c3d4e5f6/delete-preview")
print(resp)
```
- **成功响应示例**：
```json
{
  "provider_id": "prov_a1b2c3d4e5f6",
  "provider_name": "DeepSeek Prod",
  "enabled": true,
  "model_count": 1,
  "models": [{"id": "model_01", "name": "DeepSeek Chat", "enabled": true}],
  "route_count": 1,
  "routes": [{"scene": "chat", "model_id": "model_01", "fallback_model_id": null}],
  "can_delete": false
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Provider not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 供应商不存在 |

---

## 轮换供应商密钥（`POST /api/ai/providers/{provider_id}/rotate-key`）

### 1. 接口描述
- **功能说明**：为供应商加密写入新版本 API Key，将上一活跃版本标记为 `retired`，清除禁用原因与旧健康状态，重置限流器并按保留期清理过期密文。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.provider.manage`。
- **限额与约束**：请求模型启用 `extra="forbid"`（拒绝未知字段）；`api_key` 长度 `1..4096` 且禁止换行符；要求已配置主密钥。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/providers/{provider_id}/rotate-key`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Path | 是 | `string` | 供应商 ID |
| `api_key` | Body | 是 | `string` | 新明文 API Key（1–4096 字符，单行，不含 `\r`/`\n`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的供应商详情对象，字段同 `POST /api/ai/providers` 响应体（含新的 `api_key_masked`，`health_status` 重置为 `"unknown"`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/providers/prov_a1b2c3d4e5f6/rotate-key" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"api_key": "sk-example-rotated-key"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/providers/prov_a1b2c3d4e5f6/rotate-key",
    json_body={"api_key": "sk-example-rotated-key"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "prov_a1b2c3d4e5f6",
  "name": "DeepSeek Prod",
  "provider_type": "deepseek",
  "base_url": "https://api.deepseek.com",
  "api_key_masked": "sk-****-key",
  "timeout": 30,
  "max_retries": 3,
  "proxy_url": null,
  "enabled": true,
  "tags": [],
  "data_region": "cn",
  "allowed_data_classification": "INTERNAL",
  "no_training_confirmed": true,
  "retention_days": null,
  "data_processing_agreement_ref": null,
  "agreement_reviewed_at": null,
  "approved_endpoint_patterns": ["https://api.deepseek.com"],
  "created_by": "admin",
  "created_at": "2026-12-29T06:00:00+00:00",
  "updated_at": "2026-12-29T06:10:00+00:00",
  "health_status": "unknown",
  "last_health_check_at": null,
  "last_success_at": null,
  "last_error_code": null
}
```
- **失败响应示例（503）**：
```json
{
  "detail": "Provider key storage is unavailable until the master key is configured"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `HTTP_400` | `api_key` 为空、超长或包含换行符 |
| `404` | `HTTP_404` | 供应商不存在 |
| `503` | `HTTP_503` | 未配置主密钥，密钥存储不可用 |

---

## 吊销供应商密钥（`POST /api/ai/providers/{provider_id}/invalidate-key`）

### 1. 接口描述
- **功能说明**：立即清除供应商当前密文与掩码，将活跃轮换版本标记为 `invalidated` 并抹除历史密文，同时把供应商 `health_status` 置为 `disabled` 且 `last_error_code` 设为 `AI_KEY_INVALIDATED`。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.provider.manage`。
- **限额与约束**：请求体可选；启用 `extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/providers/{provider_id}/invalidate-key`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Path | 是 | `string` | 供应商 ID |
| `reason` | Body | 否 | `string` | 吊销原因码/说明，默认 `"manual_invalidation"`，最大 80 字符，不含换行符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的供应商详情对象，字段同 `POST /api/ai/providers` 响应体（`api_key_masked` 为 `null`，`health_status` 为 `"disabled"`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/providers/prov_a1b2c3d4e5f6/invalidate-key" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"reason": "key_compromised"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/providers/prov_a1b2c3d4e5f6/invalidate-key",
    json_body={"reason": "key_compromised"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "prov_a1b2c3d4e5f6",
  "name": "DeepSeek Prod",
  "provider_type": "deepseek",
  "base_url": "https://api.deepseek.com",
  "api_key_masked": null,
  "timeout": 30,
  "max_retries": 3,
  "proxy_url": null,
  "enabled": true,
  "tags": [],
  "data_region": "cn",
  "allowed_data_classification": "INTERNAL",
  "no_training_confirmed": true,
  "retention_days": null,
  "data_processing_agreement_ref": null,
  "agreement_reviewed_at": null,
  "approved_endpoint_patterns": ["https://api.deepseek.com"],
  "created_by": "admin",
  "created_at": "2026-12-29T06:00:00+00:00",
  "updated_at": "2026-12-29T06:12:00+00:00",
  "health_status": "disabled",
  "last_health_check_at": null,
  "last_success_at": null,
  "last_error_code": "AI_KEY_INVALIDATED"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Provider not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 供应商不存在 |

---

## 查询供应商密钥轮换历史（`GET /api/ai/providers/{provider_id}/key-history`）

### 1. 接口描述
- **功能说明**：查询指定供应商的密钥版本轮换记录（最多最近 50 条）与密钥操作审计日志（最多最近 100 条），不返回任何密钥原文或密文。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.provider.manage`。
- **限额与约束**：仅返回脱敏掩码与 `ciphertext_retained` 布尔标记。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/providers/{provider_id}/key-history`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Path | 是 | `string` | 供应商 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：密钥历史与审计摘要对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `provider_id` | `string` | 供应商 ID |
| `retention_days` | `integer` | 历史密文保留天数（来自 `AI_PROVIDER_KEY_HISTORY_RETENTION_DAYS`，默认 `30`） |
| `versions` | `object[]` | 密钥版本记录（最多 50 条），含 `key_version`、`status`、`api_key_masked`、`created_by`、`created_at`、`retired_at`、`invalidated_at`、`ciphertext_retained` |
| `audit` | `object[]` | 密钥审计记录（最多 100 条），含 `key_version`、`action`、`actor`、`reason_code`、`created_at` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/providers/prov_a1b2c3d4e5f6/key-history" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/providers/prov_a1b2c3d4e5f6/key-history")
print(resp)
```
- **成功响应示例**：
```json
{
  "provider_id": "prov_a1b2c3d4e5f6",
  "retention_days": 30,
  "versions": [
    {
      "key_version": 2,
      "status": "active",
      "api_key_masked": "sk-****-key",
      "created_by": "admin",
      "created_at": "2026-12-29T06:10:00+00:00",
      "retired_at": null,
      "invalidated_at": null,
      "ciphertext_retained": true
    }
  ],
  "audit": [
    {
      "key_version": 2,
      "action": "rotate",
      "actor": "admin",
      "reason_code": "manual_rotation",
      "created_at": "2026-12-29T06:10:00+00:00"
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Provider not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 供应商不存在 |

---

## 查询供应商健康状态（`GET /api/ai/providers/{provider_id}/health`）

### 1. 接口描述
- **功能说明**：读取供应商最近一次持久化的健康检查快照，不触发外部网络探测。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.view`（`Administrator`/`Operator`/`Viewer` 默认均具备）。
- **限额与约束**：仅返回健康元数据。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/providers/{provider_id}/health`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Path | 是 | `string` | 供应商 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：供应商健康快照对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `provider_id` | `string` | 供应商 ID |
| `provider_name` | `string` | 供应商名称 |
| `health_status` | `string` | 健康状态（如 `unknown`、`healthy`、`unhealthy`、`disabled`） |
| `last_health_check_at` | `string \| null` | 最近一次健康检查时间 |
| `last_success_at` | `string \| null` | 最近一次成功时间 |
| `last_error_code` | `string \| null` | 最近一次错误码 |
| `last_error_at` | `string \| null` | 最近一次错误时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/providers/prov_a1b2c3d4e5f6/health" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/providers/prov_a1b2c3d4e5f6/health")
print(resp)
```
- **成功响应示例**：
```json
{
  "provider_id": "prov_a1b2c3d4e5f6",
  "provider_name": "DeepSeek Prod",
  "health_status": "healthy",
  "last_health_check_at": "2026-12-29T06:00:00+00:00",
  "last_success_at": "2026-12-29T06:00:00+00:00",
  "last_error_code": null,
  "last_error_at": null
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Provider not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 供应商不存在 |

---

## 测试供应商连通性（`POST /api/ai/providers/{provider_id}/test`）

### 1. 接口描述
- **功能说明**：选取该供应商下优先级最高的一个已启用模型，通过 AI 安全网关执行一次显式健康探测（若模型为 `embedding` 则走向量探针），并回写供应商健康状态。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.provider.manage`。
- **限额与约束**：受 `AI_HEALTH_BACKOFF_SECONDS`（默认 `30` 秒）退避保护；供应商禁用或退避期内返回 HTTP `200` 且 `success: false` 与对应 `error_code`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/providers/{provider_id}/test`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Path | 是 | `string` | 供应商 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：连通性探测结果对象（`AIProviderTestResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 探测是否成功 |
| `latency_ms` | `integer` | 端到端探测耗时（毫秒） |
| `message` | `string` | 结果说明 |
| `model_tested` | `string \| null` | 实际用于探测的 `model_code` |
| `sample_response` | `string \| null` | 截断后的简短样例响应（最多 150 字符） |
| `error_code` | `string \| null` | 失败/阻断错误码（如 `AI_PROVIDER_DISABLED`、`AI_HEALTH_BACKOFF`、`AI_EMBEDDING_PROBE_FAILED`） |
| `provider_id` | `string \| null` | 供应商 ID |
| `route_reason` | `string \| null` | 路由原因（固定为 `"explicit_provider_health_probe"`，embedding 探针时可为 `null`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/providers/prov_a1b2c3d4e5f6/test" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/ai/providers/prov_a1b2c3d4e5f6/test")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "latency_ms": 420,
  "message": "provider connection succeeded through security gateway",
  "model_tested": "deepseek-chat",
  "sample_response": "ok",
  "error_code": null,
  "provider_id": "prov_a1b2c3d4e5f6",
  "route_reason": "explicit_provider_health_probe"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "AI_PROVIDER_NO_ENABLED_MODEL",
    "message": "Add or enable a model for this provider before testing connectivity."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `AI_PROVIDER_NO_ENABLED_MODEL` | 该供应商下无已启用的模型可供探测 |
| `404` | `HTTP_404` | 供应商不存在 |

---

# 二、AI 模型与场景路由（`/api/ai/models`）

## 查询模型列表（`GET /api/ai/models`）

### 1. 接口描述
- **功能说明**：列出当前租户与用户 ACL 可见的全部已配置 AI 模型，附带近 24 小时健康检查 SLA 统计指标。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.view`；按 `ai_model_acl`（`role`/`user`/`tenant`）过滤，无 ACL 记录的模型默认对租户内可见。
- **限额与约束**：按 `priority DESC, created_at DESC` 排序。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/models`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：模型对象数组 `object[]`，元素结构（`AIModelResponse`）如下。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 模型 ID（格式 `model_<12位hex>`） |
| `provider_id` | `string` | 所属供应商 ID |
| `name` | `string` | 模型名称 |
| `model_code` | `string` | 发送给供应商 API 的模型标识 |
| `model_type` | `string` | 模型类型：`chat`、`reasoning`、`embedding`、`rerank` |
| `thinking_supported` | `boolean` | 是否支持思考模式 |
| `tool_call_supported` | `boolean` | 是否支持工具调用 |
| `json_supported` | `boolean` | 是否支持 JSON 输出 |
| `context_length` | `integer` | 上下文窗口长度 |
| `max_output_tokens` | `integer` | 最大输出 Token 数 |
| `default_temperature` | `number` | 默认温度（`0.0..2.0`） |
| `default_max_tokens` | `integer` | 默认最大生成 Token 数 |
| `enabled` | `boolean` | 是否启用 |
| `is_default` | `boolean` | 是否为全局默认模型 |
| `priority` | `integer` | 优先级（越大越优先） |
| `stream_supported` | `boolean` | 是否支持流式输出 |
| `display_name` | `string \| null` | 界面显示名 |
| `cost_input_per_1k` | `number` | 每 1K 输入 Token 单价（USD） |
| `cost_output_per_1k` | `number` | 每 1K 输出 Token 单价（USD） |
| `health_status` | `string` | 当前健康状态 |
| `last_health_check_at` | `string \| null` | 最近一次健康检查时间 |
| `last_latency_ms` | `integer \| null` | 最近一次延迟（毫秒） |
| `last_success_at` | `string \| null` | 最近一次成功时间 |
| `last_error_code` | `string \| null` | 最近一次错误码 |
| `sla_window_hours` | `integer` | SLA 统计窗口小时数，固定 `24` |
| `sla_check_count` | `integer` | 窗口内检查总次数 |
| `sla_success_count` | `integer` | 窗口内成功次数 |
| `sla_failure_count` | `integer` | 窗口内失败次数 |
| `sla_availability_percent` | `number \| null` | 窗口可用率百分比（无检查时为 `null`） |
| `sla_avg_latency_ms` | `integer \| null` | 窗口成功请求平均延迟（毫秒） |
| `created_at` | `string` | 创建时间 |
| `updated_at` | `string` | 更新时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/models" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/models")
print(resp)
```
- **成功响应示例**：
```json
[
  {
    "id": "model_0123456789ab",
    "provider_id": "prov_a1b2c3d4e5f6",
    "name": "DeepSeek Chat",
    "model_code": "deepseek-chat",
    "model_type": "chat",
    "thinking_supported": false,
    "tool_call_supported": true,
    "json_supported": true,
    "context_length": 131072,
    "max_output_tokens": 16384,
    "default_temperature": 0.7,
    "default_max_tokens": 4096,
    "enabled": true,
    "is_default": true,
    "priority": 10,
    "stream_supported": true,
    "display_name": "DeepSeek Chat",
    "cost_input_per_1k": 0.00014,
    "cost_output_per_1k": 0.00028,
    "health_status": "healthy",
    "last_health_check_at": "2026-12-29T05:00:00+00:00",
    "last_latency_ms": 420,
    "last_success_at": "2026-12-29T05:00:00+00:00",
    "last_error_code": null,
    "sla_window_hours": 24,
    "sla_check_count": 24,
    "sla_success_count": 24,
    "sla_failure_count": 0,
    "sla_availability_percent": 100.0,
    "sla_avg_latency_ms": 410,
    "created_at": "2026-10-01T08:00:00+00:00",
    "updated_at": "2026-10-01T08:00:00+00:00"
  }
]
```
- **失败响应示例（401）**：
```json
{
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 发现供应商模型目录（`GET /api/ai/models/catalog/{provider_id}`）

### 1. 接口描述
- **功能说明**：通过供应商已保存的账号凭据与白名单端点只读拉取可用模型目录（或返回预置公开目录），并标记本地是否已注册。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.model.manage`。
- **限额与约束**：仅支持 HTTPS 端点，单页响应不超过 2 MiB，最多翻页 30 页、最多返回 2000 条模型；禁止重定向；严格遵循外发安全策略与代理白名单。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/models/catalog/{provider_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Path | 是 | `string` | 供应商 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：模型目录发现响应（`AIModelCatalogResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 模型目录条目列表，每项包含 `model_code`、`name`、`model_type`（`chat`/`embedding`/`rerank`/`unknown`）、`already_registered`（`boolean`）、`source`（`account`/`public`） |
| `source` | `string` | 目录来源：`account` 或 `public` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/models/catalog/prov_a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/models/catalog/prov_a1b2c3d4e5f6")
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "model_code": "deepseek-chat",
      "name": "deepseek-chat",
      "model_type": "chat",
      "already_registered": true,
      "source": "account"
    },
    {
      "model_code": "deepseek-reasoner",
      "name": "deepseek-reasoner",
      "model_type": "unknown",
      "already_registered": false,
      "source": "account"
    }
  ],
  "source": "account"
}
```
- **失败响应示例（502）**：
```json
{
  "detail": {
    "code": "AI_MODEL_CATALOG_UPSTREAM_ERROR",
    "message": "Provider model catalog request failed",
    "details": {"upstream_status": 500}
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `HTTP_400` | 供应商 `base_url` 非合法纯 HTTPS 地址 |
| `403` | `HTTP_403` | 被 AI 外发策略、端点白名单或代理白名单阻断 |
| `404` | `HTTP_404` | 供应商不存在 |
| `409` | `HTTP_409` | 供应商已禁用或未配置 API Key |
| `501` | `HTTP_501` | 该供应商类型不支持模型目录发现接口 |
| `502` | `AI_MODEL_CATALOG_UPSTREAM_ERROR` | 上游目录接口返回非 2xx（含被阻止的重定向） |
| `502` | `HTTP_502` | 上游不可达、响应体超 2 MiB、格式非法、分页或结果数超限 |
| `503` | `HTTP_503` | 供应商 API Key 解密失败或不可用 |

---

## 批量导入目录模型（`POST /api/ai/models/catalog/{provider_id}/import`）

### 1. 接口描述
- **功能说明**：原子性注册选定的目录模型到指定供应商下（自动跳过重复 `model_code`），不会修改现有业务场景路由。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.model.manage`。
- **限额与约束**：单次 `items` 范围 `1..500` 条；新导入模型默认使用 `context_length=32768`、`max_output_tokens=4096`、`default_temperature=0.7`、`default_max_tokens=2048`、`enabled=true`、`priority=10`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/models/catalog/{provider_id}/import`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Path | 是 | `string` | 供应商 ID |
| `items` | Body | 是 | `object[]` | 待导入模型条目（1–500 条），每项含 `model_code`（非空且 `<=256` 字符）、`name`（非空单行且 `<=256` 字符）、`model_type`（`chat`/`embedding`/`reasoning`/`rerank`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：导入结果统计对象（`AIModelCatalogImportResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `created` | `integer` | 新建注册的模型数量 |
| `skipped` | `integer` | 因请求内重复或数据库已存在而跳过的数量 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/models/catalog/prov_a1b2c3d4e5f6/import" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "items": [
      {"model_code": "deepseek-reasoner", "name": "DeepSeek R1", "model_type": "reasoning"}
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/models/catalog/prov_a1b2c3d4e5f6/import",
    json_body={
        "items": [{"model_code": "deepseek-reasoner", "name": "DeepSeek R1", "model_type": "reasoning"}],
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "created": 1,
  "skipped": 0
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Cannot add a model to a disabled provider"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 供应商不存在 |
| `409` | `HTTP_409` | 供应商处于禁用状态，禁止添加模型 |

---

## 创建模型（`POST /api/ai/models`）

### 1. 接口描述
- **功能说明**：在已启用供应商下手动注册一个 AI 模型；若 `is_default=true`，会同时将其他模型的 `is_default` 清零。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.model.manage`。
- **限额与约束**：同一供应商下 `model_code` 必须唯一。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/models`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `provider_id` | Body | 是 | `string` | 所属供应商 ID |
| `name` | Body | 是 | `string` | 模型名称 |
| `model_code` | Body | 是 | `string` | API 模型标识（非空且 `<=256` 字符） |
| `model_type` | Body | 否 | `string` | `chat`、`reasoning`、`embedding`、`rerank`，默认 `"chat"` |
| `thinking_supported` | Body | 否 | `boolean` | 是否支持思考模式，默认 `false` |
| `tool_call_supported` | Body | 否 | `boolean` | 是否支持工具调用，默认 `true` |
| `json_supported` | Body | 否 | `boolean` | 是否支持 JSON 输出，默认 `true` |
| `context_length` | Body | 否 | `integer` | 上下文窗口长度，默认 `131072`，最小 `1024` |
| `max_output_tokens` | Body | 否 | `integer` | 最大输出 Token 数，默认 `16384`，最小 `128` |
| `default_temperature` | Body | 否 | `number` | 默认温度，默认 `0.7`，范围 `0.0..2.0` |
| `default_max_tokens` | Body | 否 | `integer` | 默认最大生成 Token 数，默认 `4096`，最小 `1` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |
| `is_default` | Body | 否 | `boolean` | 是否设为全局默认，默认 `false` |
| `priority` | Body | 否 | `integer` | 优先级，默认 `10`，最小 `1` |
| `stream_supported` | Body | 否 | `boolean` | 是否支持流式输出，默认 `true` |
| `display_name` | Body | 否 | `string \| null` | 界面显示名（未传时回落为 `name`） |
| `cost_input_per_1k` | Body | 否 | `number` | 每 1K 输入 Token 单价，默认 `0`，`>= 0` |
| `cost_output_per_1k` | Body | 否 | `number` | 每 1K 输出 Token 单价，默认 `0`，`>= 0` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的模型对象（`AIModelResponse`），字段同 `GET /api/ai/models` 列表项。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/models" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "provider_id": "prov_a1b2c3d4e5f6",
    "name": "DeepSeek Chat",
    "model_code": "deepseek-chat",
    "model_type": "chat",
    "context_length": 131072,
    "is_default": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/models",
    json_body={
        "provider_id": "prov_a1b2c3d4e5f6",
        "name": "DeepSeek Chat",
        "model_code": "deepseek-chat",
        "model_type": "chat",
        "context_length": 131072,
        "is_default": True,
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "model_0123456789ab",
  "provider_id": "prov_a1b2c3d4e5f6",
  "name": "DeepSeek Chat",
  "model_code": "deepseek-chat",
  "model_type": "chat",
  "thinking_supported": false,
  "tool_call_supported": true,
  "json_supported": true,
  "context_length": 131072,
  "max_output_tokens": 16384,
  "default_temperature": 0.7,
  "default_max_tokens": 4096,
  "enabled": true,
  "is_default": true,
  "priority": 10,
  "stream_supported": true,
  "display_name": null,
  "cost_input_per_1k": 0.0,
  "cost_output_per_1k": 0.0,
  "health_status": "unknown",
  "last_health_check_at": null,
  "last_latency_ms": null,
  "last_success_at": null,
  "last_error_code": null,
  "sla_window_hours": 24,
  "sla_check_count": 0,
  "sla_success_count": 0,
  "sla_failure_count": 0,
  "sla_availability_percent": null,
  "sla_avg_latency_ms": null,
  "created_at": "2026-12-29T06:00:00+00:00",
  "updated_at": "2026-12-29T06:00:00+00:00"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "model_code already exists for this provider"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 所属供应商不存在 |
| `409` | `HTTP_409` | 供应商已禁用，或同一供应商下 `model_code` 重复 |

---

## 查询语义向量引擎状态（`GET /api/ai/models/semantic-embedding/status`）

### 1. 接口描述
- **功能说明**：返回当前语义 Embedding 引擎状态、数据库已配置的 `embedding` 模型列表，以及活跃知识文档切片的向量覆盖率统计。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.view`。
- **限额与约束**：只读查询；若统计 SQL 异常会返回零值统计但仍保持基础引擎状态可读。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/models/semantic-embedding/status`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：语义 Embedding 状态对象（基础字段随 `AI_SEMANTIC_EMBEDDING_PROVIDER` 模式不同而变化：`none`/`sidecar`/`auto`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `provider` | `string` | 引擎类型（如 `none`、`invalid`、`sidecar`、`db_openai_compatible`） |
| `status` | `string` | 状态（如 `disabled`、`misconfigured`、`ready`、`unavailable`、`unknown`） |
| `configured_embedding_models` | `object[]` | 已配置 `embedding` 模型列表（含 `id`、`name`、`model_code`、`provider_name`、`enabled`） |
| `chunk_stats` | `object` | 活跃文档切片统计，含 `total_chunks`、`semantic_v2_chunks`、`local_v1_chunks`（均为 `integer`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/models/semantic-embedding/status" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/models/semantic-embedding/status")
print(resp)
```
- **成功响应示例**：
```json
{
  "provider": "db_openai_compatible",
  "provider_name": "OpenAI Prod",
  "model": "text-embedding-3-small",
  "dimensions": 1024,
  "available": true,
  "status": "ready",
  "configured_embedding_models": [
    {
      "id": "model_emb01",
      "name": "Embedding Small",
      "model_code": "text-embedding-3-small",
      "provider_name": "OpenAI Prod",
      "enabled": true
    }
  ],
  "chunk_stats": {
    "total_chunks": 1200,
    "semantic_v2_chunks": 1180,
    "local_v1_chunks": 1200
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.view' (role 'Viewer')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询模型健康状态摘要（`GET /api/ai/models/health-summary`）

### 1. 接口描述
- **功能说明**：按天聚合指定时间窗口内的模型健康检查结果，返回状态页所需的总体可用率、平均延迟以及每个可见模型的每日时间线柱状数据。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.view`；遵循 `ai_model_acl` 可见性过滤。
- **限额与约束**：`window_days` 范围 `7..90`，默认 `90`；仅 `chat`、`reasoning`、`embedding` 且模型与供应商均启用的服务纳入监控状态判定。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/models/health-summary`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `window_days` | Query | 否 | `integer` | 统计天数窗口，默认 `90`，范围 `7..90` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：健康状态聚合响应（`AIModelHealthSummaryResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `window_days` | `integer` | 实际统计天数 |
| `window_start` | `string` | 窗口起始时间戳（ISO-8601 UTC） |
| `generated_at` | `string` | 报告生成时间戳（ISO-8601 UTC） |
| `overall_status` | `string` | 全局状态：`healthy`、`degraded`、`unhealthy`、`unknown` |
| `service_count` | `integer` | 可见模型总数 |
| `monitored_service_count` | `integer` | 纳入健康监控的模型数 |
| `checked_service_count` | `integer` | 窗口内有检查记录的模型数 |
| `total_check_count` | `integer` | 窗口总检查次数 |
| `total_success_count` | `integer` | 窗口总成功次数 |
| `total_failure_count` | `integer` | 窗口总失败次数 |
| `availability_percent` | `number \| null` | 全局可用率百分比 |
| `avg_latency_ms` | `integer \| null` | 加权平均成功延迟（毫秒） |
| `services` | `object[]` | 各模型健康详情及每日 `timeline` 数组（每项含 `model_id`、`provider_id`、`provider_name`、`model_name`、`model_code`、`model_type`、`enabled`、`health_status`、`last_health_check_at`、`window_*` 及 `timeline`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/models/health-summary?window_days=30" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/models/health-summary", params={"window_days": "30"})
print(resp)
```
- **成功响应示例**：
```json
{
  "window_days": 30,
  "window_start": "2026-11-30T00:00:00+00:00",
  "generated_at": "2026-12-29T06:00:00+00:00",
  "overall_status": "healthy",
  "service_count": 1,
  "monitored_service_count": 1,
  "checked_service_count": 1,
  "total_check_count": 30,
  "total_success_count": 30,
  "total_failure_count": 0,
  "availability_percent": 100.0,
  "avg_latency_ms": 380,
  "services": [
    {
      "model_id": "model_0123456789ab",
      "provider_id": "prov_a1b2c3d4e5f6",
      "provider_name": "DeepSeek Prod",
      "model_name": "DeepSeek Chat",
      "model_code": "deepseek-chat",
      "model_type": "chat",
      "enabled": true,
      "health_status": "healthy",
      "last_health_check_at": "2026-12-29T05:00:00+00:00",
      "window_check_count": 30,
      "window_success_count": 30,
      "window_failure_count": 0,
      "window_availability_percent": 100.0,
      "window_avg_latency_ms": 380,
      "timeline": [
        {
          "bucket_date": "2026-12-29",
          "status": "healthy",
          "check_count": 1,
          "success_count": 1,
          "failure_count": 0,
          "availability_percent": 100.0,
          "avg_latency_ms": 380
        }
      ]
    }
  ]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [{"loc": ["query", "window_days"], "msg": "Input should be greater than or equal to 7"}]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 批量探测全部启用模型（`POST /api/ai/models/health-check-all`）

### 1. 接口描述
- **功能说明**：以有界并发探测所有供应商与模型均启用的 `chat`、`reasoning`、`embedding` 模型，并清理超过保留期的历史探针记录。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.model.manage`。
- **限额与约束**：若 `AI_MODEL_HEALTH_MONITOR_ENABLED` 为 `false`，或 `AI_ENABLED`/`EXTERNAL_AI_ENABLED` 均关闭，则直接跳过并返回全 0 计数。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/models/health-check-all`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：批量探测汇总对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `checked` | `integer` | 本次检查的模型总数 |
| `healthy` | `integer` | 探测健康的模型数 |
| `unhealthy` | `integer` | 探测失败或异常的模型数 |
| `skipped` | `integer` | 跳过数量 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/models/health-check-all" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/ai/models/health-check-all")
print(resp)
```
- **成功响应示例**：
```json
{
  "checked": 3,
  "healthy": 3,
  "unhealthy": 0,
  "skipped": 0
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.model.manage' (role 'Operator')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行单模型健康检查（`POST /api/ai/models/{model_id}/health-check`）

### 1. 接口描述
- **功能说明**：通过生产 AI 安全网关对指定模型执行一次健康探测并持久化结果，返回最新状态与 24 小时 SLA 统计；模型不存在、禁用或退避中仍返回 HTTP `200` 及对应 `error_code`。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.model.manage`。
- **限额与约束**：仅支持 `chat`、`reasoning`、`embedding` 类型；受 `AI_HEALTH_BACKOFF_SECONDS` 退避限制。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/models/{model_id}/health-check`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `model_id` | Path | 是 | `string` | 模型 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：单模型健康检查结果（`AIModelHealthCheckResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `model_id` | `string` | 模型 ID |
| `model_name` | `string \| null` | 模型名称 |
| `model_code` | `string \| null` | 模型编码 |
| `success` | `boolean` | 本次探测是否成功 |
| `health_status` | `string` | 健康状态（`healthy`/`unhealthy`/`disabled`/`not_supported`/`unknown`） |
| `latency_ms` | `integer` | 耗时（毫秒） |
| `last_health_check_at` | `string \| null` | 本次检查时间 |
| `error_code` | `string \| null` | 错误码（如 `AI_MODEL_NOT_FOUND`、`AI_MODEL_DISABLED`、`AI_PROVIDER_DISABLED`、`AI_MODEL_HEALTH_UNSUPPORTED_TYPE`、`AI_EMBEDDING_PROBE_FAILED`） |
| `message` | `string` | 探测结果说明 |
| `sla_window_hours` | `integer` | SLA 窗口小时数（`24`） |
| `sla_check_count` | `integer` | 窗口检查总数 |
| `sla_success_count` | `integer` | 窗口成功次数 |
| `sla_failure_count` | `integer` | 窗口失败次数 |
| `sla_availability_percent` | `number \| null` | 窗口可用率百分比 |
| `sla_avg_latency_ms` | `integer \| null` | 窗口平均成功延迟（毫秒） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/models/model_0123456789ab/health-check" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/ai/models/model_0123456789ab/health-check")
print(resp)
```
- **成功响应示例**：
```json
{
  "model_id": "model_0123456789ab",
  "model_name": "DeepSeek Chat",
  "model_code": "deepseek-chat",
  "success": true,
  "health_status": "healthy",
  "latency_ms": 395,
  "last_health_check_at": "2026-12-29T06:05:00+00:00",
  "error_code": null,
  "message": "model health check succeeded through security gateway",
  "sla_window_hours": 24,
  "sla_check_count": 25,
  "sla_success_count": 25,
  "sla_failure_count": 0,
  "sla_availability_percent": 100.0,
  "sla_avg_latency_ms": 409
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.model.manage' (role 'Viewer')"
}
```

### 6. 业务错误码
无 HTTP 业务错误码；模型未找到/禁用/退避等情况通过响应体 `success: false` 与 `error_code` 返回。公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新模型（`PUT /api/ai/models/{model_id}`）

### 1. 接口描述
- **功能说明**：局部更新指定模型配置；若传入 `is_default=true`，会自动取消其他模型的默认标记。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.model.manage`。
- **限额与约束**：仅更新请求中非 `null` 字段；修改 `model_code` 时需保证所属供应商内唯一。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/ai/models/{model_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `model_id` | Path | 是 | `string` | 模型 ID |
| `provider_id` | Body | 否 | `string \| null` | 目标供应商 ID |
| `name` | Body | 否 | `string \| null` | 模型名称 |
| `model_code` | Body | 否 | `string \| null` | API 模型编码（非空且 `<=256` 字符） |
| `model_type` | Body | 否 | `string \| null` | `chat`、`reasoning`、`embedding`、`rerank` |
| `thinking_supported` | Body | 否 | `boolean \| null` | 是否支持思考模式 |
| `tool_call_supported` | Body | 否 | `boolean \| null` | 是否支持工具调用 |
| `json_supported` | Body | 否 | `boolean \| null` | 是否支持 JSON 输出 |
| `context_length` | Body | 否 | `integer \| null` | 上下文长度 |
| `max_output_tokens` | Body | 否 | `integer \| null` | 最大输出 Token 数 |
| `default_temperature` | Body | 否 | `number \| null` | 默认温度 |
| `default_max_tokens` | Body | 否 | `integer \| null` | 默认最大生成 Token 数 |
| `enabled` | Body | 否 | `boolean \| null` | 是否启用 |
| `is_default` | Body | 否 | `boolean \| null` | 是否设为全局默认 |
| `priority` | Body | 否 | `integer \| null` | 优先级 |
| `stream_supported` | Body | 否 | `boolean \| null` | 是否支持流式输出 |
| `display_name` | Body | 否 | `string \| null` | 显示名 |
| `cost_input_per_1k` | Body | 否 | `number \| null` | 每 1K 输入 Token 单价（`>= 0`） |
| `cost_output_per_1k` | Body | 否 | `number \| null` | 每 1K 输出 Token 单价（`>= 0`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的完整模型对象（`AIModelResponse`），字段同 `GET /api/ai/models` 列表项。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/ai/models/model_0123456789ab" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"priority": 50, "default_temperature": 0.3}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/ai/models/model_0123456789ab",
    json_body={"priority": 50, "default_temperature": 0.3},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "model_0123456789ab",
  "provider_id": "prov_a1b2c3d4e5f6",
  "name": "DeepSeek Chat",
  "model_code": "deepseek-chat",
  "model_type": "chat",
  "thinking_supported": false,
  "tool_call_supported": true,
  "json_supported": true,
  "context_length": 131072,
  "max_output_tokens": 16384,
  "default_temperature": 0.3,
  "default_max_tokens": 4096,
  "enabled": true,
  "is_default": true,
  "priority": 50,
  "stream_supported": true,
  "display_name": "DeepSeek Chat",
  "cost_input_per_1k": 0.00014,
  "cost_output_per_1k": 0.00028,
  "health_status": "healthy",
  "last_health_check_at": "2026-12-29T05:00:00+00:00",
  "last_latency_ms": 420,
  "last_success_at": "2026-12-29T05:00:00+00:00",
  "last_error_code": null,
  "sla_window_hours": 24,
  "sla_check_count": 24,
  "sla_success_count": 24,
  "sla_failure_count": 0,
  "sla_availability_percent": 100.0,
  "sla_avg_latency_ms": 410,
  "created_at": "2026-10-01T08:00:00+00:00",
  "updated_at": "2026-12-29T06:08:00+00:00"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Model not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 模型或目标供应商不存在 |
| `409` | `HTTP_409` | 目标供应商下 `model_code` 已存在 |

---

## 设置模型访问控制（`POST /api/ai/models/{model_id}/access`）

### 1. 接口描述
- **功能说明**：按 `(model_id, tenant_id, subject_type, subject_id)` 幂等新增或更新模型 ACL 授权规则。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.model.manage`。
- **限额与约束**：请求模型启用 `extra="forbid"`；一旦某模型配置了 ACL 记录，仅显式命中的主体可看到或选用该模型。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/models/{model_id}/access`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `model_id` | Path | 是 | `string` | 模型 ID |
| `subject_type` | Body | 否 | `string` | 主体类型：`role`、`user`、`tenant`，默认 `"role"` |
| `subject_id` | Body | 否 | `string` | 主体标识（1–256 字符），默认 `"Operator"` |
| `allow_access` | Body | 否 | `boolean` | 是否允许访问，默认 `true` |
| `tenant_id` | Body | 否 | `string \| null` | 可选兼容字段（1–128 字符）；未传时取当前用户租户 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：生效的模型 ACL 记录。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `model_id` | `string` | 模型 ID |
| `tenant_id` | `string` | 租户 ID |
| `subject_type` | `string` | 主体类型 |
| `subject_id` | `string` | 主体标识 |
| `allow_access` | `boolean` | 是否允许访问 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/models/model_0123456789ab/access" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"subject_type": "role", "subject_id": "Operator", "allow_access": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/models/model_0123456789ab/access",
    json_body={"subject_type": "role", "subject_id": "Operator", "allow_access": True},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "model_id": "model_0123456789ab",
  "tenant_id": "tenant-default",
  "subject_type": "role",
  "subject_id": "Operator",
  "allow_access": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Model not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `HTTP_400` | `subject_type` 非法 |
| `404` | `HTTP_404` | 模型不存在 |

---

## 设置用户默认偏好模型（`POST /api/ai/models/preferences/default`）

### 1. 接口描述
- **功能说明**：保存当前用户在当前租户下的默认偏好模型（使用不透明用户 ID `user_id_opaque` 存储），仅允许选择已启用且当前用户有权访问的模型。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.assistant`（默认 `Administrator`、`Operator`）。
- **限额与约束**：请求模型启用 `extra="forbid"`；若目标模型配置了 ACL 且未授权给当前用户则返回 `403`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/models/preferences/default`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `model_id` | Body | 是 | `string` | 目标模型 ID（1–128 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：偏好保存结果对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `model_id` | `string` | 已保存的默认模型 ID |
| `tenant_id` | `string` | 当前租户 ID |
| `updated_at` | `string` | 更新时间戳（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/models/preferences/default" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"model_id": "model_0123456789ab"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/ai/models/preferences/default", json_body={"model_id": "model_0123456789ab"})
print(resp)
```
- **成功响应示例**：
```json
{
  "model_id": "model_0123456789ab",
  "tenant_id": "tenant-default",
  "updated_at": "2026-12-29T06:10:00+00:00"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Model is not authorized for this user"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `HTTP_400` | 缺少 `model_id` |
| `403` | `HTTP_403` | 目标模型 ACL 未授权给当前用户 |
| `404` | `HTTP_404` | 模型不存在、模型或所属供应商已禁用 |

---

## 预览模型删除影响（`GET /api/ai/models/{model_id}/delete-preview`）

### 1. 接口描述
- **功能说明**：只读返回引用指定模型的场景路由列表与历史对话消息引用数，用于判断是否可物理删除。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.model.manage`。
- **限额与约束**：无破坏性操作。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/models/{model_id}/delete-preview`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `model_id` | Path | 是 | `string` | 模型 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：删除影响评估对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `model_id` | `string` | 模型 ID |
| `model_name` | `string` | 模型名称 |
| `model_code` | `string` | 模型编码 |
| `route_count` | `integer` | 引用该模型的路由数量（主或备） |
| `routes` | `object[]` | 路由列表（含 `scene`、`model_id`、`fallback_model_id`） |
| `message_count` | `integer` | 历史对话 `ai_messages` 引用数 |
| `can_delete` | `boolean` | 当且仅当 `route_count == 0` 且 `message_count == 0` 时为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/models/model_0123456789ab/delete-preview" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/models/model_0123456789ab/delete-preview")
print(resp)
```
- **成功响应示例**：
```json
{
  "model_id": "model_0123456789ab",
  "model_name": "DeepSeek Chat",
  "model_code": "deepseek-chat",
  "route_count": 1,
  "routes": [{"scene": "chat", "model_id": "model_0123456789ab", "fallback_model_id": null}],
  "message_count": 42,
  "can_delete": false
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Model not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 模型不存在 |

---

## 删除模型（`DELETE /api/ai/models/{model_id}`）

### 1. 接口描述
- **功能说明**：物理删除指定模型；若仍被场景路由引用或被历史对话消息引用（溯源保护），则拒绝删除。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.model.manage`。
- **限额与约束**：仅在无路由引用且无历史消息引用时允许删除；否则应禁用模型。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ai/models/{model_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `model_id` | Path | 是 | `string` | 模型 ID |

### 4. 输出参数
- **成功状态码**：`204 No Content`
- **响应头**：公共响应头。
- **响应体**：空。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/ai/models/model_0123456789ab" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/ai/models/model_0123456789ab")
print(resp)
```
- **成功响应示例**：
```text
HTTP/1.1 204 No Content
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "AI_MODEL_HAS_ROUTES",
    "message": "该模型仍被业务场景路由使用，暂时不能删除。请先修改或移除这些路由；如果只是暂时不用，可以直接禁用模型。",
    "details": {
      "route_count": 1,
      "next_action": "update_or_remove_model_routes"
    }
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 模型不存在 |
| `409` | `AI_MODEL_HAS_ROUTES` | 模型仍被业务场景路由引用（主或备） |
| `409` | `AI_MODEL_HAS_PROVENANCE` | 模型已被历史对话引用，需保留溯源禁止删除 |

---

## 查询场景模型路由列表（`GET /api/ai/models/routes`）

### 1. 接口描述
- **功能说明**：查询所有 AI 业务场景与主/备模型的路由映射规则。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.view`。
- **限额与约束**：按 `scene, priority DESC` 排序。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/models/routes`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：路由对象数组 `object[]`（`AIModelRouteResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 路由 ID（格式 `route_<12位hex>`） |
| `scene` | `string` | 业务场景名（如 `chat`、`command_explain`、`config_explain`、`config_diff`、`alarm_analysis`、`natural_query`、`troubleshooting`、`agent`） |
| `model_id` | `string` | 主模型 ID |
| `fallback_model_id` | `string \| null` | 备用回退模型 ID |
| `enabled` | `boolean` | 是否启用 |
| `priority` | `integer` | 优先级（`1..10000`） |
| `data_classification` | `string` | 场景默认数据分类：`PUBLIC`、`INTERNAL`、`CONFIDENTIAL` |
| `created_at` | `string` | 创建时间 |
| `updated_at` | `string` | 更新时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/models/routes" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/models/routes")
print(resp)
```
- **成功响应示例**：
```json
[
  {
    "id": "route_0123456789ab",
    "scene": "chat",
    "model_id": "model_0123456789ab",
    "fallback_model_id": null,
    "enabled": true,
    "priority": 10,
    "data_classification": "PUBLIC",
    "created_at": "2026-10-01T08:00:00+00:00",
    "updated_at": "2026-10-01T08:00:00+00:00"
  }
]
```
- **失败响应示例（401）**：
```json
{
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 新增或更新场景路由（`POST /api/ai/models/routes`）

### 1. 接口描述
- **功能说明**：按 `scene` 幂等创建或覆盖场景的模型路由（支持主模型与可选回退模型），主/备模型均须存在且已启用。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.model.manage`。
- **限额与约束**：`priority` 范围 `1..10000`；`data_classification` 仅允许 `PUBLIC`、`INTERNAL`、`CONFIDENTIAL`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/models/routes`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `scene` | Body | 是 | `string` | 业务场景名（如 `chat`、`agent`、`alarm_analysis` 等） |
| `model_id` | Body | 是 | `string` | 主模型 ID（须已启用） |
| `fallback_model_id` | Body | 否 | `string \| null` | 回退模型 ID（若传入须已启用） |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |
| `priority` | Body | 否 | `integer` | 优先级，默认 `10`，范围 `1..10000` |
| `data_classification` | Body | 否 | `string` | `PUBLIC`、`INTERNAL`、`CONFIDENTIAL`，默认 `"PUBLIC"` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：生效的路由对象（`AIModelRouteResponse`），字段同 `GET /api/ai/models/routes` 列表项。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/models/routes" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "scene": "alarm_analysis",
    "model_id": "model_0123456789ab",
    "fallback_model_id": null,
    "priority": 20,
    "data_classification": "INTERNAL"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/models/routes",
    json_body={
        "scene": "alarm_analysis",
        "model_id": "model_0123456789ab",
        "fallback_model_id": None,
        "priority": 20,
        "data_classification": "INTERNAL",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "route_aa11bb22cc33",
  "scene": "alarm_analysis",
  "model_id": "model_0123456789ab",
  "fallback_model_id": null,
  "enabled": true,
  "priority": 20,
  "data_classification": "INTERNAL",
  "created_at": "2026-12-29T06:10:00+00:00",
  "updated_at": "2026-12-29T06:10:00+00:00"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "Primary model is not enabled"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `HTTP_400` | 主模型或备用回退模型不存在/未启用 |

---

## 删除场景路由（`DELETE /api/ai/models/routes/{scene}`）

### 1. 接口描述
- **功能说明**：删除指定业务场景的自定义路由，使其回落至全局默认模型；场景不存在时幂等返回 `204`。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.model.manage`。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ai/models/routes/{scene}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `scene` | Path | 是 | `string` | 业务场景名 |

### 4. 输出参数
- **成功状态码**：`204 No Content`
- **响应头**：公共响应头。
- **响应体**：空。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/ai/models/routes/alarm_analysis" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/ai/models/routes/alarm_analysis")
print(resp)
```
- **成功响应示例**：
```text
HTTP/1.1 204 No Content
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.model.manage' (role 'Operator')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

# 三、提示词中心（`/api/ai/prompts`）

## 查询提示词列表（`GET /api/ai/prompts`）

### 1. 接口描述
- **功能说明**：查询提示词模板列表。未传 `page`、`search`、`scene`、`enabled` 时返回数组（兼容旧客户端）；否则返回包含 `filters` 与 `facets` 的分页信封。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.view`。
- **限额与约束**：`page_size` 默认 `20`，范围 `1..100`；`search` 最大 256 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/prompts`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `search` | Query | 否 | `string` | 跨 `code`、`name`、`scene`、`vendor`、`platform`、`system_prompt`、`user_prompt_template`、`output_schema` 模糊匹配（最大 256 字符） |
| `scene` | Query | 否 | `string` | 按场景精确过滤（最大 80 字符） |
| `enabled` | Query | 否 | `boolean \| null` | 按启用状态过滤 |
| `page` | Query | 否 | `integer \| null` | 页码（`>=1`）；传入即启用分页信封 |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：非分页模式下返回 `AIPromptResponse` 数组；分页模式下返回 `AIPromptPageResponse`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 当前页提示词模板列表，元素结构同 `POST /api/ai/prompts` 响应体 |
| `total` | `integer` | 匹配总数 |
| `page` | `integer` | 实际返回页码 |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数 |
| `filters` | `object` | 回显筛选条件（`search`、`scene`、`enabled`） |
| `facets` | `object` | 全局统计：`total_all`、`enabled_count`、`max_version`、`scene_counts` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/prompts?scene=alarm_analysis&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/prompts", params={"scene": "alarm_analysis", "page": "1", "page_size": "20"})
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "prompt_0123456789ab",
      "code": "alarm_analysis.default",
      "name": "默认告警分析模板",
      "scene": "alarm_analysis",
      "vendor": "all",
      "platform": "all",
      "system_prompt": "你是网络运维专家。",
      "user_prompt_template": "分析告警：{{alarm_title}}",
      "output_schema": "{}",
      "temperature": 0.2,
      "max_tokens": 2048,
      "version": 1,
      "enabled": true,
      "created_by": "admin",
      "created_at": "2026-10-01T08:00:00+00:00",
      "updated_at": "2026-10-01T08:00:00+00:00"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "total_pages": 1,
  "filters": {"search": "", "scene": "alarm_analysis", "enabled": null},
  "facets": {"total_all": 8, "enabled_count": 8, "max_version": 3, "scene_counts": {"alarm_analysis": 1}}
}
```
- **失败响应示例（401）**：
```json
{
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建提示词模板（`POST /api/ai/prompts`）

### 1. 接口描述
- **功能说明**：创建新提示词模板，同时生成不可变版本 `v1`（`change_type='create'`）并写入审计事件。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.prompt.manage`。
- **限额与约束**：`output_schema` 必须是合法 JSON 对象字符串；`code` 必须全局唯一且仅允许 `[A-Za-z0-9_.-]`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/prompts`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `code` | Body | 是 | `string` | 唯一提示词编码（1–100 字符，匹配 `^[A-Za-z0-9_.-]+$`） |
| `name` | Body | 是 | `string` | 模板名称（1–160 字符） |
| `scene` | Body | 是 | `string` | 适用场景（1–80 字符） |
| `vendor` | Body | 否 | `string` | 适用厂商，默认 `"all"`，最大 80 字符 |
| `platform` | Body | 否 | `string` | 适用平台，默认 `"all"`，最大 80 字符 |
| `system_prompt` | Body | 是 | `string` | 系统提示词（1–30000 字符） |
| `user_prompt_template` | Body | 是 | `string` | 用户提示词模板（1–30000 字符） |
| `output_schema` | Body | 否 | `string` | JSON 对象字符串，默认 `"{}"`，最大 12000 字符 |
| `temperature` | Body | 否 | `number` | 采样温度，默认 `0.2`，范围 `0.0..2.0` |
| `max_tokens` | Body | 否 | `integer` | 最大输出 Token，默认 `2048`，范围 `1..131072` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |
| `change_reason` | Body | 否 | `string` | 变更原因，默认 `"Initial prompt template"`，最大 500 字符 |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：提示词详情对象（`AIPromptResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 模板 ID（格式 `prompt_<12位hex>`） |
| `code` | `string` | 唯一编码 |
| `name` | `string` | 名称 |
| `scene` | `string` | 场景 |
| `vendor` | `string` | 厂商 |
| `platform` | `string` | 平台 |
| `system_prompt` | `string` | 系统提示词 |
| `user_prompt_template` | `string` | 用户提示词模板 |
| `output_schema` | `string` | 输出 Schema JSON 字符串 |
| `temperature` | `number` | 温度 |
| `max_tokens` | `integer` | 最大输出 Token |
| `version` | `integer` | 当前版本号（创建时为 `1`） |
| `enabled` | `boolean` | 是否启用 |
| `created_by` | `string \| null` | 创建人 |
| `created_at` | `string` | 创建时间 |
| `updated_at` | `string` | 更新时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/prompts" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "code": "command_explain.huawei",
    "name": "华为命令解释",
    "scene": "command_explain",
    "vendor": "huawei",
    "platform": "huawei_vrp",
    "system_prompt": "你是华为 VRP 网络专家。",
    "user_prompt_template": "解释命令：{{command}}\n输出：{{output}}"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/prompts",
    json_body={
        "code": "command_explain.huawei",
        "name": "华为命令解释",
        "scene": "command_explain",
        "vendor": "huawei",
        "platform": "huawei_vrp",
        "system_prompt": "你是华为 VRP 网络专家。",
        "user_prompt_template": "解释命令：{{command}}\n输出：{{output}}",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "prompt_a1b2c3d4e5f6",
  "code": "command_explain.huawei",
  "name": "华为命令解释",
  "scene": "command_explain",
  "vendor": "huawei",
  "platform": "huawei_vrp",
  "system_prompt": "你是华为 VRP 网络专家。",
  "user_prompt_template": "解释命令：{{command}}\n输出：{{output}}",
  "output_schema": "{}",
  "temperature": 0.2,
  "max_tokens": 2048,
  "version": 1,
  "enabled": true,
  "created_by": "admin",
  "created_at": "2026-12-29T06:00:00+00:00",
  "updated_at": "2026-12-29T06:00:00+00:00"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "Prompt code 'command_explain.huawei' already exists."
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `HTTP_400` | `code` 编码已存在 |
| `422` | `HTTP_422` | `output_schema` 不是合法 JSON 对象 |

---

## 复制提示词模板（`POST /api/ai/prompts/{prompt_id}/copy`）

### 1. 接口描述
- **功能说明**：从现有模板克隆一份新编码的提示词模板（初始版本 `v1`，`change_type='copy'`），并写入审计日志（记录 `source_prompt_id` 与 `source_version`）。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.prompt.manage`。
- **限额与约束**：新 `code` 不得与已有模板冲突；未指定 `name` 时默认为 `<原名称> (Copy)`（截断至 160 字符）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/prompts/{prompt_id}/copy`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `prompt_id` | Path | 是 | `string` | 源提示词 ID |
| `code` | Body | 是 | `string` | 新模板唯一编码（1–100 字符，匹配 `^[A-Za-z0-9_.-]+$`） |
| `name` | Body | 否 | `string \| null` | 新模板名称（1–160 字符） |
| `change_reason` | Body | 否 | `string` | 复制原因，默认 `"Copied from an existing prompt"`，最大 500 字符 |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：新创建的提示词对象（`AIPromptResponse`），字段同 `POST /api/ai/prompts` 响应体。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/prompts/prompt_a1b2c3d4e5f6/copy" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"code": "command_explain.h3c", "name": "H3C 命令解释"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/prompts/prompt_a1b2c3d4e5f6/copy",
    json_body={"code": "command_explain.h3c", "name": "H3C 命令解释"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "prompt_ff00ee11dd22",
  "code": "command_explain.h3c",
  "name": "H3C 命令解释",
  "scene": "command_explain",
  "vendor": "huawei",
  "platform": "huawei_vrp",
  "system_prompt": "你是华为 VRP 网络专家。",
  "user_prompt_template": "解释命令：{{command}}\n输出：{{output}}",
  "output_schema": "{}",
  "temperature": 0.2,
  "max_tokens": 2048,
  "version": 1,
  "enabled": true,
  "created_by": "admin",
  "created_at": "2026-12-29T06:05:00+00:00",
  "updated_at": "2026-12-29T06:05:00+00:00"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Prompt code 'command_explain.h3c' already exists."
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 源提示词不存在 |
| `409` | `HTTP_409` | 新 `code` 已存在 |

---

## 更新提示词模板（`PUT /api/ai/prompts/{prompt_id}`）

### 1. 接口描述
- **功能说明**：局部更新提示词模板，支持 `expected_version` 乐观锁并发校验。仅当内容字段（`system_prompt`、`user_prompt_template`、`output_schema`、`temperature`、`max_tokens`）发生变化时递增 `version` 并写入新不可变版本记录。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.prompt.manage`。
- **限额与约束**：无任何字段变更时直接返回当前记录且不生成审计事件。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/ai/prompts/{prompt_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `prompt_id` | Path | 是 | `string` | 提示词 ID |
| `name` | Body | 否 | `string \| null` | 模板名称（1–160 字符） |
| `scene` | Body | 否 | `string \| null` | 适用场景（1–80 字符） |
| `vendor` | Body | 否 | `string \| null` | 适用厂商（最大 80 字符） |
| `platform` | Body | 否 | `string \| null` | 适用平台（最大 80 字符） |
| `system_prompt` | Body | 否 | `string \| null` | 系统提示词（1–30000 字符） |
| `user_prompt_template` | Body | 否 | `string \| null` | 用户提示词模板（1–30000 字符） |
| `output_schema` | Body | 否 | `string \| null` | 合法 JSON 对象字符串（最大 12000 字符） |
| `temperature` | Body | 否 | `number \| null` | 温度（`0.0..2.0`） |
| `max_tokens` | Body | 否 | `integer \| null` | 最大输出 Token（`1..131072`） |
| `enabled` | Body | 否 | `boolean \| null` | 是否启用 |
| `expected_version` | Body | 否 | `integer \| null` | 乐观锁期望版本号（`>=1`） |
| `change_reason` | Body | 否 | `string` | 变更原因，默认空串（回落为 `"Prompt metadata updated"`），最大 500 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的提示词对象（`AIPromptResponse`），字段同 `POST /api/ai/prompts` 响应体。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/ai/prompts/prompt_a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "expected_version": 1,
    "temperature": 0.1,
    "change_reason": "降低输出随机性"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/ai/prompts/prompt_a1b2c3d4e5f6",
    json_body={"expected_version": 1, "temperature": 0.1, "change_reason": "降低输出随机性"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "prompt_a1b2c3d4e5f6",
  "code": "command_explain.huawei",
  "name": "华为命令解释",
  "scene": "command_explain",
  "vendor": "huawei",
  "platform": "huawei_vrp",
  "system_prompt": "你是华为 VRP 网络专家。",
  "user_prompt_template": "解释命令：{{command}}\n输出：{{output}}",
  "output_schema": "{}",
  "temperature": 0.1,
  "max_tokens": 2048,
  "version": 2,
  "enabled": true,
  "created_by": "admin",
  "created_at": "2026-12-29T06:00:00+00:00",
  "updated_at": "2026-12-29T06:10:00+00:00"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "PROMPT_VERSION_CONFLICT",
    "message": "Prompt changed since it was loaded",
    "current_version": 3
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 提示词不存在 |
| `409` | `PROMPT_VERSION_CONFLICT` | `expected_version` 与数据库当前版本不一致 |
| `422` | `HTTP_422` | `output_schema` 不是合法 JSON 对象 |

---

## 查询提示词版本历史（`GET /api/ai/prompts/{prompt_id}/versions`）

### 1. 接口描述
- **功能说明**：按版本号倒序返回指定提示词模板的全部不可变历史版本记录。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.view`。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/prompts/{prompt_id}/versions`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `prompt_id` | Path | 是 | `string` | 提示词 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：版本对象数组 `object[]`（`AIPromptVersionResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 版本记录 ID（格式 `pv_<12位hex>`） |
| `prompt_id` | `string` | 所属提示词 ID |
| `version` | `integer` | 版本号 |
| `system_prompt` | `string` | 系统提示词快照 |
| `user_prompt_template` | `string` | 用户提示词模板快照 |
| `output_schema` | `string` | 输出 Schema 快照 |
| `temperature` | `number` | 温度快照 |
| `max_tokens` | `integer` | 最大 Token 快照 |
| `created_by` | `string \| null` | 创建人 |
| `created_at` | `string` | 创建时间 |
| `change_reason` | `string \| null` | 变更原因 |
| `change_type` | `string \| null` | 变更类型：`create`、`copy`、`update`、`restore` |
| `restored_from_version` | `integer \| null` | 若为回滚生成，记录源版本号 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/prompts/prompt_a1b2c3d4e5f6/versions" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/prompts/prompt_a1b2c3d4e5f6/versions")
print(resp)
```
- **成功响应示例**：
```json
[
  {
    "id": "pv_222222222222",
    "prompt_id": "prompt_a1b2c3d4e5f6",
    "version": 2,
    "system_prompt": "你是华为 VRP 网络专家。",
    "user_prompt_template": "解释命令：{{command}}\n输出：{{output}}",
    "output_schema": "{}",
    "temperature": 0.1,
    "max_tokens": 2048,
    "created_by": "admin",
    "created_at": "2026-12-29T06:10:00+00:00",
    "change_reason": "降低输出随机性",
    "change_type": "update",
    "restored_from_version": null
  }
]
```
- **失败响应示例（404）**：
```json
{
  "detail": "Prompt not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 提示词不存在 |

---

## 对比提示词版本差异（`GET /api/ai/prompts/{prompt_id}/versions/compare`）

### 1. 接口描述
- **功能说明**：对比同一提示词两个历史版本的内容字段差异，并返回文本字段的 unified diff（每个字段最多 600 行）。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.view`。
- **限额与约束**：diff 仅对 `system_prompt`、`user_prompt_template`、`output_schema` 生成；`changed_fields` 另包含 `temperature` 与 `max_tokens`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/prompts/{prompt_id}/versions/compare`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `prompt_id` | Path | 是 | `string` | 提示词 ID |
| `left_version` | Query | 是 | `integer` | 左侧基线版本号（`>=1`） |
| `right_version` | Query | 是 | `integer` | 右侧目标版本号（`>=1`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：版本差异对比对象（`AIPromptVersionCompareResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `prompt_id` | `string` | 提示词 ID |
| `left` | `object` | 左侧版本完整对象（结构同 `GET /api/ai/prompts/{prompt_id}/versions` 列表项） |
| `right` | `object` | 右侧版本完整对象 |
| `changed_fields` | `string[]` | 发生变更的字段名列表 |
| `diff` | `object` | 键值映射：字段名 -> unified diff 行数组（`string[]`，最多 600 行） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/prompts/prompt_a1b2c3d4e5f6/versions/compare?left_version=1&right_version=2" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/ai/prompts/prompt_a1b2c3d4e5f6/versions/compare",
    params={"left_version": "1", "right_version": "2"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "prompt_id": "prompt_a1b2c3d4e5f6",
  "left": {"id": "pv_111111111111", "prompt_id": "prompt_a1b2c3d4e5f6", "version": 1, "temperature": 0.2},
  "right": {"id": "pv_222222222222", "prompt_id": "prompt_a1b2c3d4e5f6", "version": 2, "temperature": 0.1},
  "changed_fields": ["temperature"],
  "diff": {}
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "One or both prompt versions were not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 任一或两个版本不存在 |

---

## 回滚恢复提示词版本（`POST /api/ai/prompts/{prompt_id}/versions/{version}/restore`）

### 1. 接口描述
- **功能说明**：将指定历史版本内容恢复为最新活跃版本（以追加新版本 `current_version + 1`、`change_type='restore'` 的方式实现不可变溯源），支持乐观锁校验并写入审计日志。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.prompt.manage`。
- **限额与约束**：禁止恢复当前已生效的版本号。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/prompts/{prompt_id}/versions/{version}/restore`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `prompt_id` | Path | 是 | `string` | 提示词 ID |
| `version` | Path | 是 | `integer` | 要恢复的历史版本号（`>=1`） |
| `change_reason` | Body | 否 | `string` | 恢复原因，默认 `"Restored from an earlier version"`，最大 500 字符 |
| `expected_current_version` | Body | 否 | `integer \| null` | 乐观锁期望当前版本号（`>=1`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：恢复后生成的新版本提示词对象（`AIPromptResponse`），字段同 `POST /api/ai/prompts` 响应体。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/prompts/prompt_a1b2c3d4e5f6/versions/1/restore" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"expected_current_version": 2, "change_reason": "回滚至已验证版本 v1"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/prompts/prompt_a1b2c3d4e5f6/versions/1/restore",
    json_body={"expected_current_version": 2, "change_reason": "回滚至已验证版本 v1"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "prompt_a1b2c3d4e5f6",
  "code": "command_explain.huawei",
  "name": "华为命令解释",
  "scene": "command_explain",
  "vendor": "huawei",
  "platform": "huawei_vrp",
  "system_prompt": "你是华为 VRP 网络专家。",
  "user_prompt_template": "解释命令：{{command}}\n输出：{{output}}",
  "output_schema": "{}",
  "temperature": 0.2,
  "max_tokens": 2048,
  "version": 3,
  "enabled": true,
  "created_by": "admin",
  "created_at": "2026-12-29T06:00:00+00:00",
  "updated_at": "2026-12-29T06:15:00+00:00"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "The current version is already active"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 提示词或指定历史版本不存在 |
| `409` | `PROMPT_VERSION_CONFLICT` | `expected_current_version` 与当前版本不匹配 |
| `409` | `HTTP_409` | 指定版本即为当前活跃版本 |

---

## 查询提示词审计日志（`GET /api/ai/prompts/{prompt_id}/audit`）

### 1. 接口描述
- **功能说明**：分页查询指定提示词模板的操作审计事件（创建、复制、更新、回滚），`before`/`after` 快照仅包含 SHA-256 摘要与长度元数据而不重复存放大段正文。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.view`。
- **限额与约束**：`page_size` 默认 `20`，范围 `1..100`；`search` 最大 128 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/prompts/{prompt_id}/audit`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `prompt_id` | Path | 是 | `string` | 提示词 ID |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>=1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `search` | Query | 否 | `string` | 按 `event_type`、`summary`、`actor_username` 模糊搜索（最大 128 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：审计分页响应（`AIPromptAuditPageResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 审计事件数组，含 `id`、`event_type`、`category`、`severity`、`status`、`actor_username`、`actor_role`、`target_type`、`target_id`、`target_name`、`summary`、`details`、`before`、`after`、`created_at` |
| `total` | `integer` | 总记录数 |
| `page` | `integer` | 实际返回页码 |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/prompts/prompt_a1b2c3d4e5f6/audit?page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/prompts/prompt_a1b2c3d4e5f6/audit", params={"page": "1", "page_size": "20"})
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "aud_0123456789ab",
      "event_type": "ai_prompt_update",
      "category": "ai_prompt",
      "severity": "info",
      "status": "success",
      "actor_username": "admin",
      "actor_role": "Administrator",
      "target_type": "ai_prompt",
      "target_id": "prompt_a1b2c3d4e5f6",
      "target_name": "华为命令解释",
      "summary": "AI prompt update",
      "details": {"change_reason": "降低输出随机性", "changed_fields": ["temperature"], "content_changed": true, "version_created": true},
      "before": {"version": 1},
      "after": {"version": 2},
      "created_at": "2026-12-29T06:10:00+00:00"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "total_pages": 1
}
```
- **失败响应示例（401）**：
```json
{
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

# 四、AI 运维分析（`/api/ai/analyze`）

## AI 命令解释与输出分析（`POST /api/ai/analyze/command`）

### 1. 接口描述
- **功能说明**：对设备 CLI 命令及原始回显进行结构化解释、关键字段提取、异常识别与处理建议生成。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.command_explain`（`Administrator`/`Operator`/`Viewer` 默认均具备）。
- **限额与约束**：受每日调用频率限制（`command_explain`），超限返回 `429`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/analyze/command`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `command` | Body | 是 | `string` | CLI 命令字符串 |
| `output` | Body | 是 | `string` | 原始 CLI 回显文本 |
| `device_id` | Body | 否 | `string \| integer \| null` | 关联设备 ID |
| `vendor` | Body | 否 | `string \| null` | 设备厂商 |
| `platform` | Body | 否 | `string \| null` | 设备平台 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：命令分析结果（`CommandAnalysisResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `request_id` | `string` | 全链路请求追踪 ID |
| `command_purpose` | `string` | 命令用途说明 |
| `summary` | `string` | 回显摘要 |
| `important_fields` | `object[]` | 提取的关键字段列表 |
| `abnormalities` | `string[]` | 识别的异常项列表 |
| `recommendations` | `string[]` | 建议动作列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/analyze/command" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "command": "display interface brief",
    "output": "GE0/0/1 up up 10% 0%",
    "vendor": "huawei",
    "platform": "huawei_vrp"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/analyze/command",
    json_body={
        "command": "display interface brief",
        "output": "GE0/0/1 up up 10% 0%",
        "vendor": "huawei",
        "platform": "huawei_vrp",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "request_id": "req_01j8cmd01",
  "command_purpose": "查看设备接口简要状态",
  "summary": "GE0/0/1 物理与协议状态均为 up，无丢包。",
  "important_fields": [{"interface": "GE0/0/1", "phy": "up", "protocol": "up"}],
  "abnormalities": [],
  "recommendations": []
}
```
- **失败响应示例（429）**：
```json
{
  "detail": "Daily rate limit exceeded for command analysis."
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `429` | `HTTP_429` | 超出当前用户每日命令分析配额 |

---

## AI 设备配置分析（`POST /api/ai/analyze/config`）

### 1. 接口描述
- **功能说明**：对设备配置文本进行结构化审计分析，提取路由协议、网络与管理服务、安全风险及加固建议。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.config_analyze`（`Administrator`/`Operator`/`Viewer` 默认均具备）。
- **限额与约束**：受每日调用频率限制（`config_explain`），超限返回 `429`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/analyze/config`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `config_text` | Body | 是 | `string` | 设备配置文本 |
| `device_id` | Body | 否 | `string \| integer \| null` | 关联设备 ID |
| `vendor` | Body | 否 | `string \| null` | 设备厂商 |
| `platform` | Body | 否 | `string \| null` | 设备平台 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：配置分析结果（`ConfigAnalysisResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `request_id` | `string` | 请求追踪 ID |
| `summary` | `string` | 配置总体摘要 |
| `routing_protocols` | `string[]` | 检测到的路由协议 |
| `security_risks` | `object[]` | 安全风险项列表 |
| `network_services` | `string[]` | 网络服务列表 |
| `management_services` | `string[]` | 管理服务列表 |
| `risk_items` | `object[]` | 综合风险条目列表 |
| `recommendations` | `string[]` | 加固与改进建议 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/analyze/config" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "config_text": "sysname SW-EDGE-01\ntelnet server enable",
    "vendor": "huawei",
    "platform": "huawei_vrp"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/analyze/config",
    json_body={
        "config_text": "sysname SW-EDGE-01\ntelnet server enable",
        "vendor": "huawei",
        "platform": "huawei_vrp",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "request_id": "req_01j8cfg01",
  "summary": "设备启用了明文 Telnet 管理服务，存在凭据泄露风险。",
  "routing_protocols": [],
  "security_risks": [{"item": "telnet", "severity": "high"}],
  "network_services": [],
  "management_services": ["telnet"],
  "risk_items": [{"title": "明文管理协议", "risk": "HIGH"}],
  "recommendations": ["关闭 Telnet 并改用 SSHv2"]
}
```
- **失败响应示例（429）**：
```json
{
  "detail": "Daily rate limit exceeded for config analysis."
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `429` | `HTTP_429` | 超出当前用户每日配置分析配额 |

---

## AI 配置差异分析（`POST /api/ai/analyze/diff`）

### 1. 接口描述
- **功能说明**：消费 Nexora Diff 引擎生成的原始配置差异文本，评估风险等级、变更影响、验证命令与回滚建议。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.diff_analyze`（`Administrator`/`Operator`/`Viewer` 默认均具备）。
- **限额与约束**：受每日调用频率限制（`config_diff`），超限返回 `429`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/analyze/diff`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `diff_text` | Body | 是 | `string` | 原始配置 Diff 文本 |
| `config_before_id` | Body | 否 | `string \| integer \| null` | 变更前配置快照 ID |
| `config_after_id` | Body | 否 | `string \| integer \| null` | 变更后配置快照 ID |
| `device_id` | Body | 否 | `string \| integer \| null` | 关联设备 ID |
| `vendor` | Body | 否 | `string \| null` | 设备厂商 |
| `platform` | Body | 否 | `string \| null` | 设备平台 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：配置差异分析结果（`DiffAnalysisResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `request_id` | `string` | 请求追踪 ID |
| `summary` | `string` | 差异摘要 |
| `risk_level` | `string` | 总体风险等级，默认 `"LOW"` |
| `changes` | `object[]` | 变更条目列表，每项含 `type`、`risk`、`description`、`possible_impact`（`string[]`） |
| `affected_services` | `string[]` | 受影响业务/协议列表 |
| `verification_commands` | `string[]` | 建议验证命令 |
| `rollback_recommendation` | `string[]` | 建议回滚命令 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/analyze/diff" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "diff_text": "- vlan 100\n+ vlan 200",
    "vendor": "h3c",
    "platform": "h3c_comware"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/analyze/diff",
    json_body={
        "diff_text": "- vlan 100\n+ vlan 200",
        "vendor": "h3c",
        "platform": "h3c_comware",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "request_id": "req_01j8dif01",
  "summary": "移除了 VLAN 100 并新增 VLAN 200。",
  "risk_level": "MEDIUM",
  "changes": [
    {
      "type": "vlan",
      "risk": "MEDIUM",
      "description": "VLAN 100 变更为 VLAN 200",
      "possible_impact": ["依赖 VLAN 100 的接入端口中断"]
    }
  ],
  "affected_services": ["layer2_access"],
  "verification_commands": ["display vlan 200"],
  "rollback_recommendation": ["vlan 100"]
}
```
- **失败响应示例（429）**：
```json
{
  "detail": "Daily rate limit exceeded for diff analysis."
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `429` | `HTTP_429` | 超出当前用户每日配置 Diff 分析配额 |

---

## AI 告警关联分析（`POST /api/ai/analyze/alarm`）

### 1. 接口描述
- **功能说明**：对告警标题、级别、原始内容及上下文进行根因推断、证据汇总与处置建议生成。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.alarm_analyze`（`Administrator`/`Operator`/`Viewer` 默认均具备）。
- **限额与约束**：受每日调用频率限制（`alarm_analysis`），超限返回 `429`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/analyze/alarm`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `alarm_title` | Body | 是 | `string` | 告警标题 |
| `severity` | Body | 是 | `string` | 告警级别 |
| `alarm_id` | Body | 否 | `string \| integer \| null` | 告警 ID |
| `device_id` | Body | 否 | `string \| integer \| null` | 关联设备 ID |
| `fingerprint` | Body | 否 | `string \| null` | 告警指纹 |
| `raw_content` | Body | 否 | `string \| null` | 原始告警内容 |
| `context_data` | Body | 否 | `object \| null` | 附加上下文键值对象 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：告警分析结果（`AlarmAnalysisResponse`）。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `request_id` | `string` | 请求追踪 ID |
| `incident_summary` | `string` | 事件摘要 |
| `suspected_root_cause` | `string` | 疑似根因 |
| `confidence` | `number` | 置信度，默认 `0.8`，范围 `0.0..1.0` |
| `evidence` | `string[]` | 支撑证据列表 |
| `affected_scope` | `string[]` | 影响范围列表 |
| `recommended_actions` | `string[]` | 推荐处置步骤 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/analyze/alarm" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "alarm_title": "BGP Peer Down",
    "severity": "critical",
    "raw_content": "Peer 198.51.100.2 down due to hold timer expired"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/analyze/alarm",
    json_body={
        "alarm_title": "BGP Peer Down",
        "severity": "critical",
        "raw_content": "Peer 198.51.100.2 down due to hold timer expired",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "request_id": "req_01j8alm01",
  "incident_summary": "与对端 198.51.100.2 的 BGP 邻居因 Keepalive 超时中断。",
  "suspected_root_cause": "链路丢包或对端控制面繁忙导致 Hold Timer 超时",
  "confidence": 0.78,
  "evidence": ["hold timer expired"],
  "affected_scope": ["198.51.100.2"],
  "recommended_actions": ["检查互联接口丢包与光功率", "核查对端 BGP 状态"]
}
```
- **失败响应示例（429）**：
```json
{
  "detail": "Daily rate limit exceeded for alarm analysis."
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `429` | `HTTP_429` | 超出当前用户每日告警分析配额 |

---

# 五、AI 审计、用量与指标（`/api/ai`）

## 查询 AI 请求审计日志（`GET /api/ai/audit`）

### 1. 接口描述
- **功能说明**：倒序查询全员 AI 请求元数据日志（不含提示词正文与模型输出内容），并自动将供应商/模型内部 ID 解析为可读显示名。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.usage.view`（覆盖全员日志，默认仅 `Administrator`）。
- **限额与约束**：`limit` 默认 `50`，范围 `1..500`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/audit`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `50`，范围 `1..500` |
| `scene` | Query | 否 | `string \| null` | 按业务场景精确过滤 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：审计日志对象数组 `object[]`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string \| integer` | 日志记录 ID |
| `request_id` | `string \| null` | 请求追踪 ID |
| `user_id` | `string \| null` | 触发用户标识 |
| `scene` | `string \| null` | 业务场景 |
| `provider_id` | `string \| null` | 供应商 ID |
| `provider_name` | `string` | 供应商显示名（已删除返回 `"历史供应商 (已删除)"`，空值返回 `"未知供应商"`） |
| `model_id` | `string \| null` | 模型 ID |
| `model_name` | `string` | 模型显示名（已删除返回 `"历史模型 (已删除)"`） |
| `model_code` | `string` | 模型编码 |
| `prompt_id` | `string \| null` | 提示词 ID |
| `input_tokens` | `integer \| null` | 输入 Token 数 |
| `output_tokens` | `integer \| null` | 输出 Token 数 |
| `latency_ms` | `integer \| null` | 延迟（毫秒） |
| `status` | `string \| null` | 请求状态 |
| `error_code` | `string \| null` | 错误码 |
| `error_message` | `string \| null` | 错误摘要 |
| `created_at` | `string` | 记录创建时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/audit?limit=10&scene=chat" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/audit", params={"limit": "10", "scene": "chat"})
print(resp)
```
- **成功响应示例**：
```json
[
  {
    "id": "log_0123456789ab",
    "request_id": "req_01j8chat01",
    "user_id": "operator1",
    "scene": "chat",
    "provider_id": "prov_a1b2c3d4e5f6",
    "provider_name": "DeepSeek Prod",
    "model_id": "model_0123456789ab",
    "model_name": "DeepSeek Chat",
    "model_code": "deepseek-chat",
    "prompt_id": null,
    "input_tokens": 512,
    "output_tokens": 128,
    "latency_ms": 840,
    "status": "success",
    "error_code": null,
    "error_message": null,
    "created_at": "2026-12-29T06:00:00+00:00"
  }
]
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.usage.view' (role 'Operator')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 Token 用量与费用汇总（`GET /api/ai/usage/summary`）

### 1. 接口描述
- **功能说明**：聚合全部 AI 请求的 Token 用量、平均延迟、场景分布、按供应商/模型拆分的估算费用与当日预算告警标志。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.usage.view`（默认仅 `Administrator`）。
- **限额与约束**：当 `AI_DAILY_BUDGET_USD > 0` 且当日费用达到预算的 `80%` 时 `budget_alert` 为 `true`；若 `ai_usage_daily` 细分表查询异常则保留总量并记录告警日志。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/usage/summary`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：用量与费用汇总对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `total_requests` | `integer` | 总请求数 |
| `total_input_tokens` | `integer` | 总输入 Token 数 |
| `total_output_tokens` | `integer` | 总输出 Token 数 |
| `total_tokens` | `integer` | 总 Token 数（输入 + 输出） |
| `avg_latency_ms` | `number` | 平均延迟（毫秒，保留 2 位小数） |
| `scene_breakdown` | `object` | 各场景请求计数映射（场景名 -> `integer`） |
| `estimated_cost_usd` | `number` | 累计估算总费用（USD，保留 6 位小数） |
| `daily_estimated_cost_usd` | `number` | 当日（UTC）估算费用（USD） |
| `budget_usd` | `number` | 当日预算上限（来自 `AI_DAILY_BUDGET_USD`） |
| `budget_percent` | `number` | 当日预算使用百分比 |
| `budget_alert` | `boolean` | 当日费用是否达到预算 80% 告警阈值 |
| `provider_breakdown` | `object` | 键值映射（`<provider_id>:<model_id>` -> 统计对象，含 `provider_id`、`provider_name`、`model_id`、`model_name`、`model_code`、`requests`、`success`、`errors`、`error_rate`、`input_tokens`、`output_tokens`、`estimated_cost_usd`、`avg_latency_ms`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/usage/summary" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/usage/summary")
print(resp)
```
- **成功响应示例**：
```json
{
  "total_requests": 120,
  "total_input_tokens": 64000,
  "total_output_tokens": 18000,
  "total_tokens": 82000,
  "avg_latency_ms": 790.5,
  "scene_breakdown": {"chat": 90, "alarm_analysis": 30},
  "estimated_cost_usd": 0.014,
  "daily_estimated_cost_usd": 0.0025,
  "budget_usd": 10.0,
  "budget_percent": 0.03,
  "budget_alert": false,
  "provider_breakdown": {
    "prov_a1b2c3d4e5f6:model_0123456789ab": {
      "provider_id": "prov_a1b2c3d4e5f6",
      "provider_name": "DeepSeek Prod",
      "model_id": "model_0123456789ab",
      "model_name": "DeepSeek Chat",
      "model_code": "deepseek-chat",
      "requests": 120,
      "success": 119,
      "errors": 1,
      "error_rate": 0.0083,
      "input_tokens": 64000,
      "output_tokens": 18000,
      "estimated_cost_usd": 0.014,
      "avg_latency_ms": 790.5
    }
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.usage.view' (role 'Viewer')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 AI 低基数运行指标（`GET /api/ai/metrics`）

### 1. 接口描述
- **功能说明**：返回进程内低基数运行指标快照（请求/延迟/供应商/限流/回退/意图/检索/工具/Agent），并附加导入/重索引队列可观测快照（`jobs.observability`）与只读 PostgreSQL 遥测快照（`database`）。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.usage.view`（默认仅 `Administrator`）。
- **限额与约束**：绝不包含提示词正文、SQL 文本、租户标识、凭据或工具载荷。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/metrics`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：运行指标快照对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `requests` | `object` | 请求状态计数器 |
| `by_scene` | `object` | 按场景统计的 `requests`、`avg_latency_ms`、`p95_latency_ms` |
| `providers` | `object` | 按 `<provider_id>:<model_id>` 统计的请求、成功率、延迟、Token 与费用 |
| `limits` | `object` | 供应商限流/配额/熔断计数器 |
| `fallbacks` | `object` | 路由回退计数器 |
| `intent` | `object` | 意图解析结果计数器 |
| `retrieval` | `object` | 检索质量指标（`queries`、`no_match`、`no_match_rate`、`wrong_vendor`、`version_conflict`、`low_confidence`、`errors`） |
| `clarification` | `object` | 范围澄清拦截计数器 |
| `jobs` | `object` | 含 `events`、`queues` 及实时 `observability`（`observed_at`、`sources`、`queues`、`alerts`、`alert_thresholds`） |
| `tools` | `object` | 工具调用结果计数器 |
| `agents` | `object` | Agent 终态计数器 |
| `cache` | `object` | 缓存命中/未命中说明 |
| `database` | `object` | PostgreSQL 只读遥测快照（`backend`、`status`、`read_only`、`production_authority`、`relation_stats`、`cache`、`slow_queries`、`capacity`、`redaction`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/metrics" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/metrics")
print(resp)
```
- **成功响应示例**：
```json
{
  "requests": {"started": 10, "success": 10},
  "by_scene": {"chat": {"requests": 10, "avg_latency_ms": 620.0, "p95_latency_ms": 980}},
  "providers": {},
  "limits": {},
  "fallbacks": {},
  "intent": {},
  "retrieval": {"queries": 4, "no_match": 0, "no_match_rate": 0.0, "wrong_vendor": 0, "version_conflict": 0, "low_confidence": 0, "errors": 0},
  "clarification": {},
  "jobs": {"events": {}, "queues": {}, "observability": {"observed_at": "2026-12-29T06:00:00+00:00", "alerts": []}},
  "tools": {"search_ip:success": 2},
  "agents": {"finished": 1},
  "cache": {"hits": 0, "misses": 0, "note": "No provider-side prompt cache is enabled by default."},
  "database": {"backend": "postgresql", "status": "PASS", "read_only": true, "production_authority": "postgresql"}
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.usage.view' (role 'Operator')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

# 六、AI Agent 与只读工具（`/api/ai/agents`）

## 查询已注册 Agent 列表（`GET /api/ai/agents`）

### 1. 接口描述
- **功能说明**：查询系统中已注册的全部 AI Agent 配置（按 `enabled DESC, name ASC` 排序）。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.view`。
- **限额与约束**：只读查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/agents`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：Agent 配置对象数组 `object[]`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | Agent ID |
| `code` | `string` | 唯一 Agent 编码（如 `troubleshooting_agent`） |
| `name` | `string` | 显示名称 |
| `description` | `string` | 描述 |
| `system_prompt` | `string` | 系统提示词 |
| `allowed_tools` | `string[]` | 允许调用的只读工具名列表 |
| `max_steps` | `integer` | 最大推理步数（默认 `6`） |
| `timeout` | `integer` | 超时秒数（默认 `180`） |
| `enabled` | `boolean` | 是否启用 |
| `created_at` | `string` | 创建时间 |
| `updated_at` | `string` | 更新时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/agents" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/agents")
print(resp)
```
- **成功响应示例**：
```json
[
  {
    "id": "agent_troubleshoot",
    "code": "troubleshooting_agent",
    "name": "网络排障 Agent",
    "description": "多步只读排障推理",
    "system_prompt": "",
    "allowed_tools": ["search_ip", "get_active_alarms", "get_lldp_neighbors"],
    "max_steps": 6,
    "timeout": 180,
    "enabled": true,
    "created_at": "2026-10-01T08:00:00+00:00",
    "updated_at": "2026-10-01T08:00:00+00:00"
  }
]
```
- **失败响应示例（401）**：
```json
{
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询已注册工具列表（`GET /api/ai/agents/tools`）

### 1. 接口描述
- **功能说明**：列出 Nexora Tool Registry 中全部已注册工具的元数据与输入 JSON Schema（内置工具均为 `read_only: true`、`risk_level: "R0"`）。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.view`。
- **限额与约束**：只读查询。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/agents/tools`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：工具描述符数组 `object[]`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `name` | `string` | 工具名（如 `search_ip`、`find_ip_location`） |
| `display_name` | `string` | 中文显示名 |
| `description` | `string` | 工具描述 |
| `category` | `string` | 分类（如 `Asset`、`Topology`、`Alarm`、`Config`、`IPAM`、`Health`） |
| `risk_level` | `string` | 风险等级：`R0`..`R4` |
| `read_only` | `boolean` | 是否只读 |
| `require_confirmation` | `boolean` | 是否需人工确认 |
| `permission_code` | `string` | 执行所需权限码（内置默认 `ai.assistant`） |
| `input_schema` | `object` | Pydantic 导出的输入参数 JSON Schema |
| `timeout_seconds` | `number` | 单次工具超时秒数（默认 `8.0`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/agents/tools" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/agents/tools")
print(resp)
```
- **成功响应示例**：
```json
[
  {
    "name": "search_ip",
    "display_name": "查询 IP 地址",
    "description": "Search an IP in the tenant CMDB and ARP evidence.",
    "category": "Asset",
    "risk_level": "R0",
    "read_only": true,
    "require_confirmation": false,
    "permission_code": "ai.assistant",
    "input_schema": {
      "type": "object",
      "properties": {"ip": {"type": "string"}},
      "required": ["ip"],
      "additionalProperties": false
    },
    "timeout_seconds": 8.0
  }
]
```
- **失败响应示例（401）**：
```json
{
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行只读 Agent 推理任务（`POST /api/ai/agents/run`）

### 1. 接口描述
- **功能说明**：执行多步只读自主推理循环（仅向模型暴露只读工具），将问题脱敏与令牌化后经安全网关调用 LLM，并持久化每步执行记录与工具证据投影。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.agent.use`（默认 `Administrator`、`Operator`）。
- **限额与约束**：`max_steps` 范围 `1..20`（默认 `6`，且不超过 Agent 配置上限）；`max_tool_calls` 范围 `1..50`（默认 `12`）；`timeout_seconds` 范围 `5..900`（默认 `180`，整次任务墙钟预算）；输入含 L3/L4 敏感或禁止数据时返回 HTTP `200` 且 `status: "blocked"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/agents/run`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `question` | Body | 是 | `string` | 排障问题描述 |
| `agent_code` | Body | 否 | `string` | Agent 编码，默认 `"troubleshooting_agent"` |
| `max_steps` | Body | 否 | `integer` | 最大推理步数，默认 `6`，范围 `1..20` |
| `max_tool_calls` | Body | 否 | `integer` | 最大工具调用次数，默认 `12`，范围 `1..50` |
| `timeout_seconds` | Body | 否 | `integer` | 墙钟总超时秒数，默认 `180`，范围 `5..900` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：Agent 执行结果对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `run_id` | `string` | 运行 ID（格式 `run_<12位hex>`） |
| `agent_code` | `string` | Agent 编码 |
| `question` | `string` | 还原后的问题（若被策略阻断则为空串） |
| `status` | `string` | 终态（如 `finished`、`blocked`、`cancelled`、`timeout`、`budget_exceeded`、`step_limit`、`error`） |
| `steps` | `object[]` | 执行步骤列表 |
| `final_result` | `string` | 最终结论文本 |
| `error_code` | `string \| null` | 错误码（如 `AI_SECURITY_POLICY_BLOCKED`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/agents/run" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "agent_code": "troubleshooting_agent",
    "question": "定位 198.51.100.20 的接入位置并检查活动告警",
    "max_steps": 6,
    "max_tool_calls": 10,
    "timeout_seconds": 120
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/agents/run",
    json_body={
        "agent_code": "troubleshooting_agent",
        "question": "定位 198.51.100.20 的接入位置并检查活动告警",
        "max_steps": 6,
        "max_tool_calls": 10,
        "timeout_seconds": 120,
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "run_id": "run_0123456789ab",
  "agent_code": "troubleshooting_agent",
  "question": "定位 198.51.100.20 的接入位置并检查活动告警",
  "status": "finished",
  "steps": [],
  "final_result": "已完成只读排查，当前无活动告警。",
  "error_code": null
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Agent 'unknown_agent' is not registered"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 目标 `agent_code` 未注册或已禁用 |

---

## 取消 Agent 执行（`POST /api/ai/agents/runs/{run_id}/cancel`）

### 1. 接口描述
- **功能说明**：对本人名下且处于运行中的 Agent 任务设置协作式取消标记；执行器会在下一个步骤或工具边界响应取消。若任务已处于终态，则直接返回当前状态且 `cancel_requested: false`。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.agent.use`；严格按 `(tenant_id, user_id_opaque)` 归属隔离。
- **限额与约束**：跨租户或非本人运行 ID 一律返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/agents/runs/{run_id}/cancel`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | Agent 运行 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：取消响应对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `run_id` | `string` | 运行 ID |
| `status` | `string` | `"cancelling"` 或既有终态（`finished`/`error`/`cancelled`/`timeout`/`budget_exceeded`/`step_limit`） |
| `cancel_requested` | `boolean` | 是否成功写入取消请求 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/agents/runs/run_0123456789ab/cancel" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/ai/agents/runs/run_0123456789ab/cancel")
print(resp)
```
- **成功响应示例**：
```json
{
  "run_id": "run_0123456789ab",
  "status": "cancelling",
  "cancel_requested": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Agent run 'run_missing' not found."
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 运行记录不存在或不属于当前租户/用户 |

---

## 查询 Agent 执行轨迹（`GET /api/ai/agents/runs/{run_id}/trace`）

### 1. 接口描述
- **功能说明**：获取本人指定 Agent 运行记录的逐步推理轨迹、工具调用审计投影（`tool_calls`）及证据投影（`evidence`）。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.view`；严格按 `(tenant_id, user_id_opaque)` 隔离。
- **限额与约束**：旧版表结构缺失时 `tool_calls` 与 `evidence` 返回空数组 `[]`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/agents/runs/{run_id}/trace`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | Agent 运行 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：执行轨迹对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `run_id` | `string` | 运行 ID |
| `agent_id` | `string` | Agent ID |
| `question` | `string` | 运行问题（脱敏/令牌化快照） |
| `status` | `string` | 当前或终态 |
| `started_at` | `string` | 开始时间 |
| `finished_at` | `string \| null` | 结束时间 |
| `final_result` | `string \| null` | 最终结论 |
| `steps` | `object[]` | 步骤列表，每项含 `step_no`、`step_type`、`tool_name`、`tool_input`、`tool_output`、`status`、`started_at`、`finished_at` |
| `tool_calls` | `object[]` | 工具调用审计投影（含 `id`、`step_no`、`tool_name`、`status`、`policy_decision`、`source`、`freshness`） |
| `evidence` | `object[]` | 证据投影（含 `id`、`tool_call_id`、`source_type`、`source_id`、`citation`、`confidence`、`collected_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/agents/runs/run_0123456789ab/trace" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/agents/runs/run_0123456789ab/trace")
print(resp)
```
- **成功响应示例**：
```json
{
  "run_id": "run_0123456789ab",
  "agent_id": "agent_troubleshoot",
  "question": "定位 IP 接入位置",
  "status": "finished",
  "started_at": "2026-12-29T06:00:00+00:00",
  "finished_at": "2026-12-29T06:00:05+00:00",
  "final_result": "已完成只读排查。",
  "steps": [
    {
      "step_no": 1,
      "step_type": "tool_call",
      "tool_name": "search_ip",
      "tool_input": {"ip": "198.51.100.20"},
      "tool_output": {"success": true},
      "status": "success",
      "started_at": "2026-12-29T06:00:01+00:00",
      "finished_at": "2026-12-29T06:00:02+00:00"
    }
  ],
  "tool_calls": [],
  "evidence": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Agent run 'run_missing' not found."
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 运行记录不存在或不属于当前租户/用户 |

---

# 七、AI 变更治理（`/api/ai/governance`）

## 生成配置变更方案（`POST /api/ai/governance/generate-config`）

### 1. 接口描述
- **功能说明**：根据变更意图生成厂商感知的 CLI 配置命令、验证命令与回滚命令，执行高危命令拦截检测；当生成了非空 `commands` 时签发绑定当前用户、租户与命令摘要的 `plan_token`（有效期 30 分钟）。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.use`（默认 `Administrator`、`Operator`）。
- **限额与约束**：受每日调用频率限制（`change_plan`）；`plan_token` 用于后续提交 `POST /api/ai/governance/create-draft`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/governance/generate-config`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `intent` | Body | 是 | `string` | 配置变更意图描述 |
| `vendor` | Body | 否 | `string` | 设备厂商，默认 `"Huawei"` |
| `platform` | Body | 否 | `string` | 设备平台，默认 `"huawei_vrp"` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：配置变更方案对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `intent` | `string` | 原始意图描述 |
| `vendor` | `string` | 厂商 |
| `platform` | `string` | 平台 |
| `commands` | `string[]` | 生成的变更命令列表 |
| `verification_commands` | `string[]` | 验证命令列表 |
| `rollback_commands` | `string[]` | 回滚命令列表 |
| `summary` | `string` | 方案摘要 |
| `safety_warnings` | `object[]` | 高危命令告警列表，每项含 `command`、`risk`（`"HIGH"`）、`reason` |
| `requires_approval` | `boolean` | 是否需人工审批 |
| `request_id` | `string \| null` | 请求追踪 ID |
| `plan_token` | `string \| null` | 当 `commands` 非空时签发的 HMAC 签名令牌（TTL `1800` 秒） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/governance/generate-config" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"intent": "创建 VLAN 200 并添加描述 OFFICE", "vendor": "Huawei", "platform": "huawei_vrp"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/governance/generate-config",
    json_body={
        "intent": "创建 VLAN 200 并添加描述 OFFICE",
        "vendor": "Huawei",
        "platform": "huawei_vrp",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "intent": "创建 VLAN 200 并添加描述 OFFICE",
  "vendor": "Huawei",
  "platform": "huawei_vrp",
  "commands": ["vlan 200", "description OFFICE"],
  "verification_commands": ["display vlan 200"],
  "rollback_commands": ["undo vlan 200"],
  "summary": "新建 VLAN 200 并设置描述",
  "safety_warnings": [{"command": "undo vlan 200", "risk": "HIGH", "reason": "Dangerous command detected (shutdown/reboot/erase/reset/routing-removal)."}],
  "requires_approval": true,
  "request_id": "req_01j8gov01",
  "plan_token": "<plan_token_placeholder>"
}
```
- **失败响应示例（429）**：
```json
{
  "detail": "Daily rate limit exceeded for configuration generation."
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `429` | `HTTP_429` | 超出当前用户每日配置生成配额 |

---

## 提交 AI 配置变更工单草稿（`POST /api/ai/governance/create-draft`）

### 1. 接口描述
- **功能说明**：验证由 `/generate-config` 签发的 `plan_token`（校验签名、过期时间、用户/租户及三组命令摘要一致性），在标准 ITSM 变更工单表中创建 `draft` 状态草稿；若方案含高危告警，须显式传 `risk_acknowledged: true`。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.use` 且含有效用户身份。
- **限额与约束**：草稿须通过标准变更工作流（`POST /api/change-orders/{id}/transition`）完成初审与终审。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/governance/create-draft`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `title` | Body | 是 | `string` | 工单标题（1–200 字符） |
| `device_id` | Body | 是 | `string` | 目标设备 ID（1–128 字符） |
| `commands` | Body | 是 | `string[]` | 变更命令列表（最多 500 条，须与 `plan_token` 摘要一致） |
| `verification_commands` | Body | 否 | `string[]` | 验证命令列表（默认 `[]`，最多 200 条） |
| `rollback_commands` | Body | 否 | `string[]` | 回滚命令列表（默认 `[]`，最多 500 条） |
| `plan_token` | Body | 是 | `string` | `/generate-config` 签发的签名令牌（16–4096 字符） |
| `risk_acknowledged` | Body | 否 | `boolean` | 高危命令风险确认标志，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：创建的变更工单草稿对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `change_id` | `string` | 变更工单 ID |
| `order_number` | `string \| null` | 工单编号 |
| `title` | `string` | 工单标题 |
| `device_id` | `string` | 目标设备 ID |
| `commands` | `string[]` | 变更命令列表 |
| `verification_commands` | `string[]` | 验证命令列表 |
| `rollback_commands` | `string[]` | 回滚命令列表 |
| `status` | `string` | 工单状态（`"draft"`） |
| `requires_human_approval` | `boolean` | 恒为 `true` |
| `created_at` | `string` | 创建时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/governance/create-draft" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "title": "新增 VLAN 200",
    "device_id": "dev_01",
    "commands": ["vlan 200", "description OFFICE"],
    "verification_commands": ["display vlan 200"],
    "rollback_commands": ["undo vlan 200"],
    "plan_token": "<plan_token_placeholder>",
    "risk_acknowledged": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/governance/create-draft",
    json_body={
        "title": "新增 VLAN 200",
        "device_id": "dev_01",
        "commands": ["vlan 200", "description OFFICE"],
        "verification_commands": ["display vlan 200"],
        "rollback_commands": ["undo vlan 200"],
        "plan_token": "<plan_token_placeholder>",
        "risk_acknowledged": True,
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "change_id": "chg_0123456789ab",
  "order_number": "CHG-20261229-001",
  "title": "新增 VLAN 200",
  "device_id": "dev_01",
  "commands": ["vlan 200", "description OFFICE"],
  "verification_commands": ["display vlan 200"],
  "rollback_commands": ["undo vlan 200"],
  "status": "draft",
  "requires_human_approval": true,
  "created_at": "2026-12-29T06:00:00+00:00"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "AI_PLAN_RISK_NOT_ACKNOWLEDGED",
    "message": "该方案包含高危命令告警，请确认风险后再提交。"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `401` | `HTTP_401` | 缺少已认证用户身份 |
| `403` | `AI_PLAN_TOKEN_INVALID` | 令牌格式非法、签名错误或与当前用户/租户不匹配 |
| `403` | `AI_PLAN_TOKEN_EXPIRED` | `plan_token` 已超过 30 分钟有效期 |
| `403` | `AI_PLAN_TOKEN_MISMATCH` | 提交的命令/验证/回滚列表与服务端生成方案不一致 |
| `409` | `AI_PLAN_RISK_NOT_ACKNOWLEDGED` | 方案含高危命令告警但 `risk_acknowledged` 为 `false` |

---

## 审批变更草稿（已下线）（`POST /api/ai/governance/approve/{change_id}`）

### 1. 接口描述
- **功能说明**：**已下线（固定返回 `410 Gone`）**。原直接审批捷径已被废弃，AI 生成的变更草稿必须通过标准 ITSM 变更工单接口 `POST /api/change-orders/{id}/transition` 完成初审与终审。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.view`。
- **限额与约束**：无条件返回 `410 Gone`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/governance/approve/{change_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `change_id` | Path | 是 | `string` | 变更工单 ID |

### 4. 输出参数
- **成功状态码**：无（该接口已永久下线，固定返回 `410 Gone`）。
- **响应头**：公共响应头。
- **响应体**：结构化错误对象（参见调用示例）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/governance/approve/chg_0123456789ab" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/ai/governance/approve/chg_0123456789ab")
print(resp)
```
- **成功响应示例**：
```text
不适用：该接口已永久下线（HTTP 410 Gone）。
```
- **失败响应示例（410）**：
```json
{
  "detail": {
    "code": "AI_APPROVAL_USE_CHANGE_WORKFLOW",
    "message": "AI 生成的变更草稿请在“ITSM 变更工单”中按初审、终审流程审批。",
    "change_id": "chg_0123456789ab"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `410` | `AI_APPROVAL_USE_CHANGE_WORKFLOW` | 接口已下线，须改用标准 ITSM 变更工单审批流程 |

---

# 八、AI 安全网关（`/api/ai/security`）

## 查询 AI 安全策略（`GET /api/ai/security/policy`）

### 1. 接口描述
- **功能说明**：获取当前内存态安全网关策略、临时测试透传模式状态、部署级环境变量硬上限（`deployment`）以及叠加部署上限后的最终生效开关（`effective`）。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.audit.view`（默认 `Administrator`、`Operator`）。
- **限额与约束**：环境变量硬上限始终优先于数据库策略，界面无法突破部署级限制。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/security/policy`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：安全策略详情对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `external_ai_enabled` | `boolean` | 数据库策略中的外部 AI 开关 |
| `kill_switch` | `boolean` | 全局 Kill Switch 开关 |
| `max_payload_bytes` | `integer` | 最大外发载荷字节数 |
| `identifiers_must_be_tokenized` | `boolean` | 是否强制对标识符令牌化 |
| `allow_sensitive_minimization` | `boolean` | 是否允许对 L3 敏感信息最小化脱敏后放行 |
| `allowed_provider_types` | `string[]` | 允许的供应商类型列表 |
| `policy_version` | `string` | 策略版本号 |
| `allowed_classifications` | `string[]` | 允许外发的数据分类（永不含 `SECRET`） |
| `allowed_data_regions` | `string[]` | 允许的数据驻留区域 |
| `provider_kill_switches` | `object` | 供应商级 Kill Switch 映射（ID -> `boolean`） |
| `tenant_kill_switches` | `object` | 租户级 Kill Switch 映射（租户 ID -> `boolean`） |
| `scope_rules` | `object` | 扩展数据范围规则 |
| `dev_passthrough` | `object` | 临时测试透传模式状态（含 `supported`、`configured`、`enabled`、`expires_at`、`remaining_seconds`、`max_minutes`、`environment`、`mode`） |
| `deployment` | `object` | 部署级环境变量硬上限状态（`ai_enabled`、`external_ai_enabled`、`kill_switch`、`egress_allowed`、`network_write_enabled`、`production_credentials_allowed` 等） |
| `effective` | `object` | 最终生效值（`external_ai_enabled`、`kill_switch`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/security/policy" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/security/policy")
print(resp)
```
- **成功响应示例**：
```json
{
  "external_ai_enabled": true,
  "kill_switch": false,
  "max_payload_bytes": 256000,
  "identifiers_must_be_tokenized": true,
  "allow_sensitive_minimization": true,
  "allowed_provider_types": ["deepseek", "openai"],
  "policy_version": "sec-v2.0",
  "allowed_classifications": ["PUBLIC", "INTERNAL", "CONFIDENTIAL"],
  "allowed_data_regions": ["cn", "global"],
  "provider_kill_switches": {},
  "tenant_kill_switches": {},
  "scope_rules": {},
  "dev_passthrough": {"supported": true, "configured": true, "enabled": false, "expires_at": null, "remaining_seconds": 0, "max_minutes": 15, "environment": "production", "mode": "blacklist"},
  "deployment": {"ai_enabled": true, "external_ai_enabled": true, "kill_switch": false, "egress_allowed": true, "network_write_enabled": false, "production_credentials_allowed": false},
  "effective": {"external_ai_enabled": true, "kill_switch": false}
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.audit.view' (role 'Viewer')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新 AI 安全策略（`PUT /api/ai/security/policy`）

### 1. 接口描述
- **功能说明**：持久化新版本租户安全策略并将旧活跃版本置为 `superseded`，同步更新全局 `ai_kill_switch`，数据库提交成功后安装到内存态并刷新策略指纹供其他 Worker 同步，同时写入高危平台审计日志。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.security.manage`（默认仅 `Administrator`）。
- **限额与约束**：请求模型启用 `extra="forbid"`；严禁将 `SECRET` 加入 `allowed_classifications`；`allowed_provider_types` 必须全部属于 `SUPPORTED_PROVIDER_TYPES`；`identifiers_must_be_tokenized` 在策略落库时强制为 `true`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/ai/security/policy`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `external_ai_enabled` | Body | 否 | `boolean` | 是否允许外部 AI，默认 `false` |
| `kill_switch` | Body | 否 | `boolean` | 是否启用全局 Kill Switch，默认 `false` |
| `max_payload_bytes` | Body | 否 | `integer` | 最大载荷字节数，默认 `256000`，范围 `1024..2000000` |
| `identifiers_must_be_tokenized` | Body | 否 | `boolean` | 兼容字段，默认 `true`（服务端强制设为 `true`） |
| `allow_sensitive_minimization` | Body | 否 | `boolean` | 是否允许敏感数据最小化脱敏，默认 `true` |
| `allowed_provider_types` | Body | 是 | `string[]` | 至少 1 项、最多 32 项；须在受支持供应商类型集合内 |
| `allowed_classifications` | Body | 否 | `string[]` | 1–8 项，默认 `["PUBLIC", "INTERNAL", "CONFIDENTIAL"]`；禁止 `SECRET` |
| `allowed_data_regions` | Body | 否 | `string[]` | 1–32 项，默认 `["unknown", "global", "cn", "us", "eu"]` |
| `provider_kill_switches` | Body | 否 | `object` | 供应商级 Kill Switch 映射（最多 64 项） |
| `tenant_kill_switches` | Body | 否 | `object` | 租户级 Kill Switch 映射（最多 256 项） |
| `scope_rules` | Body | 否 | `object` | 数据范围规则（最多 64 项） |
| `policy_version` | Body | 否 | `string \| null` | 自定义策略版本号（最大 64 字符，未传自动生成 `sec-<8位hex>`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的完整安全策略对象，字段同 `GET /api/ai/security/policy` 响应体。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/ai/security/policy" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "external_ai_enabled": true,
    "kill_switch": false,
    "allowed_provider_types": ["deepseek"],
    "allowed_classifications": ["PUBLIC", "INTERNAL"],
    "allowed_data_regions": ["cn"]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/ai/security/policy",
    json_body={
        "external_ai_enabled": True,
        "kill_switch": False,
        "allowed_provider_types": ["deepseek"],
        "allowed_classifications": ["PUBLIC", "INTERNAL"],
        "allowed_data_regions": ["cn"],
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "external_ai_enabled": true,
  "kill_switch": false,
  "max_payload_bytes": 256000,
  "identifiers_must_be_tokenized": true,
  "allow_sensitive_minimization": true,
  "allowed_provider_types": ["deepseek"],
  "policy_version": "sec-a1b2c3d4",
  "allowed_classifications": ["PUBLIC", "INTERNAL"],
  "allowed_data_regions": ["cn"],
  "provider_kill_switches": {},
  "tenant_kill_switches": {},
  "scope_rules": {},
  "dev_passthrough": {"supported": true, "enabled": false, "max_minutes": 15},
  "deployment": {"egress_allowed": true, "kill_switch": false},
  "effective": {"external_ai_enabled": true, "kill_switch": false}
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "SECRET cannot be enabled for external egress"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `HTTP_400` | 供应商类型不在适配器白名单、包含 `SECRET` 分类或 `allowed_data_regions` 非法 |

---

## 控制临时测试透传模式（`POST /api/ai/security/dev-passthrough`）

### 1. 接口描述
- **功能说明**：启用或关闭仅驻留内存的短期 AI 黑名单测试模式（进程重启自动失效）。启用期间仅放宽普通分类/最小化/标识符令牌化，仍强制执行供应商/区域/租户权限、Kill Switch、载荷大小、危险工具/写操作拦截及硬凭据 DLP。
- **鉴权与权限**：需携带有效会话 Token，具备 `ai.security.manage` 且二次核验角色必须为 `Administrator`/`admin`。
- **限额与约束**：请求模型允许 `duration_minutes` 为 `1..120`，但控制器硬上限为 `15` 分钟（传入 `>15` 将返回 `422`）；启用前外部 AI 必须已开启且全局 Kill Switch 为关闭状态。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/security/dev-passthrough`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `enabled` | Body | 否 | `boolean` | `true` 开启，`false` 关闭，默认 `false` |
| `duration_minutes` | Body | 否 | `integer` | 持续分钟数，默认 `15`；Schema 范围 `1..120`，运行态硬上限 `15` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：临时透传模式状态对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `supported` | `boolean` | 当前部署是否支持该模式 |
| `configured` | `boolean` | 与 `supported` 一致 |
| `enabled` | `boolean` | 当前是否处于激活状态 |
| `expires_at` | `string \| null` | 到期时间（ISO-8601 UTC） |
| `remaining_seconds` | `integer` | 剩余秒数 |
| `max_minutes` | `integer` | 最大允许分钟数（`15`） |
| `environment` | `string` | 运行环境标识 |
| `mode` | `string` | 策略模式（固定 `"blacklist"`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/security/dev-passthrough" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"enabled": true, "duration_minutes": 10}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/security/dev-passthrough",
    json_body={"enabled": True, "duration_minutes": 10},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "supported": true,
  "configured": true,
  "enabled": true,
  "expires_at": "2026-12-29T06:20:00+00:00",
  "remaining_seconds": 600,
  "max_minutes": 15,
  "environment": "staging",
  "mode": "blacklist"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Enable external AI and disable the global Kill Switch before starting temporary test mode"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `401` | `HTTP_401` | 二次会话校验失败 |
| `403` | `HTTP_403` | 非 `Administrator` 角色，或未启用 AI/外部 AI |
| `409` | `HTTP_409` | 外部 AI 未开启或全局 Kill Switch 仍处于开启状态 |
| `422` | `HTTP_422` | `duration_minutes` 超出控制器 `1..15` 分钟限制 |

---

## 安全网关 Dry-run 检测（`POST /api/ai/security/test-payload`）

### 1. 接口描述
- **功能说明**：在不发起任何外部模型调用的前提下，对模拟消息与工具定义运行完整 AI 安全网关管道，返回处置决策、最高数据等级与命中的敏感类别。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.audit.view`（默认 `Administrator`、`Operator`）。
- **限额与约束**：请求体中的 `tenant_id` 仅作兼容字段，服务端始终强制使用当前登录用户的租户防止跨租户探测；被安全策略阻断时仍返回 HTTP `200` 且 `decision: "BLOCK"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/security/test-payload`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `messages` | Body | 是 | `object[]` | 消息数组（1–1000 条），每项含 `role`（1–32 字符）、`content`（1–200000 字符） |
| `tenant_id` | Body | 否 | `string \| null` | 忽略，服务端强制取当前用户租户 |
| `task_id` | Body | 否 | `string` | 任务标识，默认 `"dry-run"`，最大 128 字符 |
| `tools` | Body | 否 | `object[] \| null` | 模拟工具定义列表（最多 100 项） |
| `provider_type` | Body | 否 | `string` | 目标供应商类型，默认 `"deepseek"`，最大 64 字符 |
| `data_classification` | Body | 否 | `string \| null` | 数据分类（如 `PUBLIC`/`INTERNAL`/`CONFIDENTIAL`/`SECRET`） |
| `data_region` | Body | 否 | `string \| null` | 目标数据区域（最大 64 字符） |
| `workspace_id` | Body | 否 | `string \| null` | 工作区 ID |
| `site_id` | Body | 否 | `string \| null` | 站点 ID |
| `document_scope` | Body | 否 | `object \| null` | 文档范围对象（最多 64 项） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：检测决策对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `decision` | `string` | 决策：`ALLOW`、`MINIMIZE` 或 `BLOCK` |
| `max_data_level` | `string` | 最高数据敏感等级（如 `L1`..`L4` 或 `unknown`） |
| `finding_categories` | `string[]` | 命中的敏感类别列表 |
| `payload_bytes` | `integer \| null` | 通过/最小化后的载荷字节数（阻断时省略） |
| `external_call_made` | `boolean` | 恒为 `false` |
| `policy_version` | `string \| null` | 生效策略版本（通过时返回） |
| `classification` | `string \| null` | 判定数据分类（通过时返回） |
| `security_mode` | `string \| null` | 安全模式（`classification` 或 `blacklist`） |
| `reason` | `string \| null` | 阻断原因说明（仅 `BLOCK` 时返回） |
| `reason_code` | `string \| null` | 稳定阻断码（仅 `BLOCK` 时返回） |
| `user_message` | `string \| null` | 面向用户的中文阻断提示（仅 `BLOCK` 时返回） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/security/test-payload" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "messages": [{"role": "user", "content": "请检查 198.51.100.10 的端口状态"}],
    "provider_type": "deepseek",
    "data_classification": "INTERNAL",
    "data_region": "cn"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/security/test-payload",
    json_body={
        "messages": [{"role": "user", "content": "请检查 198.51.100.10 的端口状态"}],
        "provider_type": "deepseek",
        "data_classification": "INTERNAL",
        "data_region": "cn",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "decision": "MINIMIZE",
  "max_data_level": "L2",
  "finding_categories": ["ip_address"],
  "payload_bytes": 168,
  "external_call_made": false,
  "policy_version": "sec-v2.0",
  "classification": "INTERNAL",
  "security_mode": "classification"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.audit.view' (role 'Viewer')"
}
```

### 6. 业务错误码
无特有业务错误码；策略阻断以 HTTP `200` + `decision: "BLOCK"` 返回。公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 设置全局 Kill Switch（`POST /api/ai/security/kill-switch`）

### 1. 接口描述
- **功能说明**：立即开启或关闭全局 AI 外部调用熔断开关并持久化到 `ai_kill_switch`，同时刷新内存策略指纹并写入审计日志（开启时为 `critical` 级别）。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.security.manage`。
- **限额与约束**：请求模型启用 `extra="forbid"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/security/kill-switch`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `enabled` | Body | 否 | `boolean` | `true` 开启熔断，`false` 关闭熔断，默认 `true` |
| `reason` | Body | 否 | `string` | 操作原因，默认 `"operator change"`，最大 512 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：开关状态对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `enabled` | `boolean` | 最新全局 Kill Switch 状态 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/security/kill-switch" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"enabled": true, "reason": "emergency maintenance"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/security/kill-switch",
    json_body={"enabled": True, "reason": "emergency maintenance"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "enabled": true
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.security.manage' (role 'Operator')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 设置租户级 Kill Switch（`POST /api/ai/security/tenant-kill-switch`）

### 1. 接口描述
- **功能说明**：按租户开启或关闭 AI 外部调用熔断开关并持久化到 `ai_tenant_security_controls`，同步更新内存策略与平台审计日志。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.security.manage`。
- **限额与约束**：请求模型启用 `extra="forbid"`；未传 `tenant_id` 时取当前用户租户。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/security/tenant-kill-switch`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tenant_id` | Body | 否 | `string \| null` | 目标租户 ID（最大 128 字符） |
| `enabled` | Body | 否 | `boolean` | 是否开启熔断，默认 `true` |
| `reason` | Body | 否 | `string` | 操作原因，默认 `"operator change"`，最大 512 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：租户熔断开关状态对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `tenant_id` | `string` | 目标租户 ID |
| `enabled` | `boolean` | 最新租户 Kill Switch 状态 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/security/tenant-kill-switch" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"tenant_id": "tenant-default", "enabled": true, "reason": "tenant incident"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/security/tenant-kill-switch",
    json_body={"tenant_id": "tenant-default", "enabled": True, "reason": "tenant incident"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "tenant_id": "tenant-default",
  "enabled": true
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.security.manage' (role 'Operator')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 AI 安全事件列表（`GET /api/ai/security/events`）

### 1. 接口描述
- **功能说明**：按当前租户倒序查询仅含元数据的 AI 安全网关决策事件列表。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.security.events`（默认仅 `Administrator`）。
- **限额与约束**：服务端将 `limit` 钳制至 `1..500`，`offset >= 0`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/security/events`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 返回上限，默认 `100`（服务端钳制 `1..500`） |
| `offset` | Query | 否 | `integer` | 偏移量，默认 `0`（服务端钳制 `>=0`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：安全事件对象数组 `object[]`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 事件 ID（格式 `sec_evt_<20位hex>`） |
| `request_id` | `string` | 请求追踪 ID |
| `policy_version` | `string` | 策略版本 |
| `classification` | `string` | 数据分类 |
| `data_region` | `string` | 数据区域 |
| `decision` | `string` | 决策（如 `ALLOW`/`MINIMIZE`/`BLOCK`） |
| `disposition` | `string` | 处置状态（如 `sent`/`blocked`） |
| `provider_id` | `string \| null` | 供应商 ID |
| `model_id` | `string \| null` | 模型 ID |
| `finding_categories` | `string[]` | 敏感特征类别列表 |
| `payload_bytes` | `integer` | 载荷字节数 |
| `error_code` | `string \| null` | 阻断或错误码 |
| `created_at` | `string` | 记录创建时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/security/events?limit=20&offset=0" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/security/events", params={"limit": "20", "offset": "0"})
print(resp)
```
- **成功响应示例**：
```json
[
  {
    "id": "sec_evt_0123456789abcdef0123",
    "request_id": "req_01j8sec01",
    "policy_version": "sec-v2.0",
    "classification": "INTERNAL",
    "data_region": "cn",
    "decision": "BLOCK",
    "disposition": "blocked",
    "provider_id": "prov_a1b2c3d4e5f6",
    "model_id": "model_0123456789ab",
    "finding_categories": ["credential"],
    "payload_bytes": 512,
    "error_code": "AI_SECURITY_SENSITIVE_DATA",
    "created_at": "2026-12-29T06:00:00+00:00"
  }
]
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.security.events' (role 'Operator')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分页查询 AI 安全事件（`GET /api/ai/security/events/page`）

### 1. 接口描述
- **功能说明**：按页码分页并支持关键词、决策与数据分类筛选当前租户的 AI 安全事件。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.security.events`。
- **限额与约束**：`page_size` 默认 `20`，范围 `1..100`；超出最大页码自动钳制至 `total_pages`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/security/events/page`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>=1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `search` | Query | 否 | `string` | 按 `request_id`、`provider_id`、`model_id`、`error_code` 模糊匹配（最大 256 字符） |
| `decision` | Query | 否 | `string` | 按决策过滤（最大 32 字符） |
| `classification` | Query | 否 | `string` | 按数据分类过滤（最大 32 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：分页安全事件对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 安全事件列表，元素结构同 `GET /api/ai/security/events` |
| `total` | `integer` | 总记录数 |
| `page` | `integer` | 实际返回页码 |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/security/events/page?page=1&page_size=20&decision=BLOCK" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/ai/security/events/page",
    params={"page": "1", "page_size": "20", "decision": "BLOCK"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "sec_evt_0123456789abcdef0123",
      "request_id": "req_01j8sec01",
      "policy_version": "sec-v2.0",
      "classification": "INTERNAL",
      "data_region": "cn",
      "decision": "BLOCK",
      "disposition": "blocked",
      "provider_id": "prov_a1b2c3d4e5f6",
      "model_id": "model_0123456789ab",
      "finding_categories": ["credential"],
      "payload_bytes": 512,
      "error_code": "AI_SECURITY_SENSITIVE_DATA",
      "created_at": "2026-12-29T06:00:00+00:00"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "total_pages": 1
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.security.events' (role 'Viewer')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 导出 AI 安全事件日志（`GET /api/ai/security/events/export`）

### 1. 接口描述
- **功能说明**：导出当前租户最近 500 条脱敏 AI 安全事件元数据为 CSV 文本（不含任何原始内容与凭据）。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.security.events`。
- **限额与约束**：响应 `Content-Type` 为 `text/csv`；最多导出 500 条。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/security/events/export`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: text/csv; charset=utf-8`。
- **响应体**：CSV 文本（表头：`id,request_id,policy_version,classification,data_region,decision,disposition,provider_id,model_id,finding_categories,payload_bytes,error_code,created_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/security/events/export" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/security/events/export")
print(resp)
```
- **成功响应示例**：
```text
id,request_id,policy_version,classification,data_region,decision,disposition,provider_id,model_id,finding_categories,payload_bytes,error_code,created_at
sec_evt_0123456789abcdef0123,req_01j8sec01,sec-v2.0,INTERNAL,cn,BLOCK,blocked,prov_a1b2c3d4e5f6,model_0123456789ab,"[""credential""]",512,AI_SECURITY_SENSITIVE_DATA,2026-12-29T06:00:00+00:00
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.security.events' (role 'Operator')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 AI 安全事故列表（`GET /api/ai/security/incidents`）

### 1. 接口描述
- **功能说明**：按当前租户倒序查询 AI 安全事故列表，支持按状态过滤。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.security.incident`（默认仅 `Administrator`）。
- **限额与约束**：`status` 允许值：`open`、`investigating`、`resolved`；`limit` 钳制 `1..500`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/security/incidents`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `status` | Query | 否 | `string \| null` | 状态筛选：`open`、`investigating`、`resolved` |
| `limit` | Query | 否 | `integer` | 返回上限，默认 `100`（服务端钳制 `1..500`） |
| `offset` | Query | 否 | `integer` | 偏移量，默认 `0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：安全事故对象数组 `object[]`。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 事故 ID（格式 `sec_inc_<20位hex>`） |
| `task_id` | `string \| null` | 关联任务 ID |
| `request_id` | `string \| null` | 关联请求 ID |
| `incident_type` | `string` | 事故类型 |
| `severity` | `string` | 严重级别：`low`/`medium`/`high`/`critical` |
| `category` | `string` | 分类 |
| `status` | `string` | 状态：`open`/`investigating`/`resolved` |
| `created_at` | `string` | 创建时间 |
| `resolved_at` | `string \| null` | 解决时间 |
| `resolved_by` | `string \| null` | 解决人 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/security/incidents?status=open&limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/security/incidents", params={"status": "open", "limit": "20"})
print(resp)
```
- **成功响应示例**：
```json
[
  {
    "id": "sec_inc_0123456789abcdef0123",
    "task_id": "run_01",
    "request_id": "req_01j8sec01",
    "incident_type": "policy_violation",
    "severity": "high",
    "category": "policy",
    "status": "open",
    "created_at": "2026-12-29T06:00:00+00:00",
    "resolved_at": null,
    "resolved_by": null
  }
]
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "SECURITY_INCIDENT_QUERY_INVALID",
    "message": "Security incident query is invalid"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `SECURITY_INCIDENT_QUERY_INVALID` | 查询参数 `status` 等值非法 |

---

## 分页查询 AI 安全事故（`GET /api/ai/security/incidents/page`）

### 1. 接口描述
- **功能说明**：按页码分页并支持按状态、严重级别与关键词筛选当前租户的安全事故。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.security.incident`。
- **限额与约束**：`page_size` 默认 `20`，范围 `1..100`；超出总页数自动钳制至 `total_pages`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/security/incidents/page`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>=1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `status` | Query | 否 | `string \| null` | `open`、`investigating`、`resolved` |
| `severity` | Query | 否 | `string` | `low`、`medium`、`high`、`critical` |
| `search` | Query | 否 | `string` | 按 `request_id`、`task_id`、`incident_type`、`category` 模糊搜索（最大 256 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：分页安全事故对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 安全事故列表，元素结构同 `GET /api/ai/security/incidents` |
| `total` | `integer` | 总记录数 |
| `page` | `integer` | 实际返回页码 |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/security/incidents/page?page=1&page_size=20&severity=high" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/ai/security/incidents/page",
    params={"page": "1", "page_size": "20", "severity": "high"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "sec_inc_0123456789abcdef0123",
      "task_id": "run_01",
      "request_id": "req_01j8sec01",
      "incident_type": "policy_violation",
      "severity": "high",
      "category": "policy",
      "status": "open",
      "created_at": "2026-12-29T06:00:00+00:00",
      "resolved_at": null,
      "resolved_by": null
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "total_pages": 1
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "SECURITY_INCIDENT_QUERY_INVALID",
    "message": "Security incident query is invalid"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `SECURITY_INCIDENT_QUERY_INVALID` | `status` 或 `severity` 值非法 |

---

## 创建 AI 安全事故（`POST /api/ai/security/incidents`）

### 1. 接口描述
- **功能说明**：登记一条仅保留白名单元数据证据（自动过滤正文/终端输出/凭据）的 AI 安全事故，初始状态为 `open`。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.security.incident`。
- **限额与约束**：请求模型启用 `extra="forbid"`；`incident_type` 仅允许 `policy_violation`、`secret_egress`、`adapter_bypass`、`cross_tenant`、`provider_compromise`、`attachment`、`prompt_injection`、`diagnostic`；`evidence` 仅保存白名单标量/列表键。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/security/incidents`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `incident_type` | Body | 否 | `string` | 事故类型，默认 `"policy_violation"`，最大 64 字符 |
| `severity` | Body | 否 | `string` | 严重级别：`low`/`medium`/`high`/`critical`，默认 `"high"` |
| `category` | Body | 否 | `string` | 分类，默认 `"policy"`，最大 64 字符 |
| `task_id` | Body | 否 | `string \| null` | 关联任务 ID（最大 128 字符） |
| `request_id` | Body | 否 | `string \| null` | 关联请求 ID（最大 256 字符） |
| `evidence` | Body | 否 | `object` | 证据对象（最多 64 项，仅持久化白名单元数据键） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：已创建事故摘要对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 事故 ID（格式 `sec_inc_<20位hex>`） |
| `tenant_id` | `string` | 租户 ID |
| `incident_type` | `string` | 事故类型 |
| `severity` | `string` | 严重级别 |
| `category` | `string` | 分类 |
| `status` | `string` | 初始状态（`"open"`） |
| `evidence_keys` | `string[]` | 实际落库的白名单证据键名列表 |
| `created_at` | `string` | 创建时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/security/incidents" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "incident_type": "policy_violation",
    "severity": "high",
    "request_id": "req_01j8sec01",
    "evidence": {"error_code": "AI_SECURITY_SENSITIVE_DATA", "decision": "BLOCK"}
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/security/incidents",
    json_body={
        "incident_type": "policy_violation",
        "severity": "high",
        "request_id": "req_01j8sec01",
        "evidence": {"error_code": "AI_SECURITY_SENSITIVE_DATA", "decision": "BLOCK"},
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "sec_inc_0123456789abcdef0123",
  "tenant_id": "tenant-default",
  "incident_type": "policy_violation",
  "severity": "high",
  "category": "policy",
  "status": "open",
  "evidence_keys": ["decision", "error_code"],
  "created_at": "2026-12-29T06:00:00+00:00"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "SECURITY_INCIDENT_INVALID",
    "message": "Security incident fields are invalid"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `SECURITY_INCIDENT_INVALID` | `incident_type` 或 `severity` 不受支持 |

---

## 关闭并解决 AI 安全事故（`POST /api/ai/security/incidents/{incident_id}/resolve`）

### 1. 接口描述
- **功能说明**：将当前租户下的指定安全事故标记为 `resolved`，并记录解决人与时间戳。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.security.incident`。
- **限额与约束**：仅限当前租户内存在的事故 ID；已解决记录再次调用幂等返回 `resolved`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/security/incidents/{incident_id}/resolve`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `incident_id` | Path | 是 | `string` | 安全事故 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：更新后的事故状态对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 事故 ID |
| `tenant_id` | `string` | 租户 ID |
| `status` | `string` | `"resolved"` |
| `resolved_at` | `string` | 解决时间戳（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/security/incidents/sec_inc_0123456789abcdef0123/resolve" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/ai/security/incidents/sec_inc_0123456789abcdef0123/resolve")
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "sec_inc_0123456789abcdef0123",
  "tenant_id": "tenant-default",
  "status": "resolved",
  "resolved_at": "2026-12-29T06:15:00+00:00"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "security incident not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | 事故不存在或不属于当前租户 |

---

## 执行供应商适配器绕过静态审计（`GET /api/ai/security/adapter-audit`）

### 1. 接口描述
- **功能说明**：扫描 `backend/ai/` 源码目录，仅返回未通过标准安全网关边界（`llm_gateway.py`、`embedding.py`、`openai_compatible.py`）而直接发起外部 HTTP 调用的可疑文件路径与计数，不暴露源码内容。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.security.incident`。
- **限额与约束**：`bypass_paths` 最多返回 100 条相对路径。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/security/adapter-audit`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：静态审计报告对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `audit_version` | `string` | 审计规则版本（`"sec-adapter-audit.v1"`） |
| `checked_root` | `string` | 检查根目录（`"backend/ai"`） |
| `bypass_count` | `integer` | 发现的可疑绕过文件数 |
| `bypass_paths` | `string[]` | 可疑文件相对路径列表（最多 100 条） |
| `gateway_boundaries` | `string[]` | 允许直连的网关边界文件路径列表 |
| `decision` | `string` | 审计结论：`"PASS"`（0 绕过）或 `"REVIEW"` |
| `generated_at` | `string` | 生成时间戳（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/security/adapter-audit" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/security/adapter-audit")
print(resp)
```
- **成功响应示例**：
```json
{
  "audit_version": "sec-adapter-audit.v1",
  "checked_root": "backend/ai",
  "bypass_count": 0,
  "bypass_paths": [],
  "gateway_boundaries": [
    "backend/ai/gateway/llm_gateway.py",
    "backend/ai/providers/embedding.py",
    "backend/ai/providers/openai_compatible.py"
  ],
  "decision": "PASS",
  "generated_at": "2026-12-29T06:00:00+00:00"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.security.incident' (role 'Operator')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## Copilot 附件安全预检（`POST /api/ai/security/attachment-check`）

### 1. 接口描述
- **功能说明**：在将附件文本注入 Copilot 上下文前执行只读安全扫描（Fail-Closed）；超出 2 MiB 或扫描异常均返回 `decision: "BLOCK"`。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.copilot.use`（默认 `Administrator`、`Operator`，或开启 `ai_copilot_enabled` 的 `Viewer`）。该权限校验要求新鲜 Bearer 会话验证。
- **限额与约束**：请求模型启用 `extra="forbid"`；`text` UTF-8 字节数不超过 `2000000`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/security/attachment-check`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `text` | Body | 否 | `string` | 附件文本内容，默认 `""`，最大 2000000 字符（且 UTF-8 `<=2000000` 字节） |
| `format` | Body | 否 | `string` | 文本格式标识，默认 `"txt"`（1–32 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：附件预检结果对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `decision` | `string` | `"ALLOW"`、`"MINIMIZE"` 或 `"BLOCK"` |
| `classification` | `string \| null` | `"SECRET"`（阻断时）或 `"INTERNAL"`（超大小早退时省略） |
| `reason_code` | `string \| null` | 超大小早退时为 `"ATTACHMENT_TOO_LARGE"` |
| `reason_codes` | `string[] \| null` | 命中的扫描原因码列表 |
| `user_message` | `string` | 面向用户的中文预检结论 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/security/attachment-check" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"text": "display version\nVRP Version 8.191", "format": "txt"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/security/attachment-check",
    json_body={"text": "display version\nVRP Version 8.191", "format": "txt"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "decision": "ALLOW",
  "classification": "INTERNAL",
  "reason_codes": [],
  "user_message": "附件已通过安全检查。"
}
```
- **失败响应示例（401）**：
```json
{
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有 HTTP 业务错误码；超大小或扫描失败以 HTTP `200` + `decision: "BLOCK"` 返回。公共错误码参见 [error-codes.md](../../error-codes.md)。

---

# 九、AI 只读网络诊断（`/api/ai/diagnostics`）

## 生成只读诊断计划（`POST /api/ai/diagnostics/plan`）

### 1. 接口描述
- **功能说明**：根据故障症状、诊断剧本（playbook）与设备平台生成严格只读的诊断步骤计划；若传入 `device_id`，会从当前租户 CMDB 查询权威设备平台信息且不允许用户上下文覆盖。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.diagnostics.run`（默认 `Administrator`、`Operator`）。
- **限额与约束**：支持剧本：`unreachable`、`interface_down`、`interface_flap`、`ospf`、`bgp`、`packet_loss`、`cpu`、`memory`；支持厂商/平台命令映射包括 `cisco`（`ios`/`ios_xe`）、`huawei`（`vrp`）、`h3c`（`comware`）；绝不启用写操作。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/diagnostics/plan`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `symptom` | Body | 是 | `string` | 故障症状描述（1–1000 字符） |
| `playbook` | Body | 否 | `string` | 诊断剧本名，默认 `"unreachable"`，最大 64 字符 |
| `vendor` | Body | 否 | `string \| null` | 厂商（未关联 `device_id` 时使用，最大 64 字符） |
| `platform` | Body | 否 | `string \| null` | 平台（最大 64 字符） |
| `target` | Body | 是 | `string` | 诊断目标地址或主机名（1–160 字符） |
| `device_id` | Body | 否 | `string \| null` | CMDB 设备 ID（最大 120 字符，须属当前租户） |
| `context` | Body | 否 | `object` | 可选诊断上下文（`DiagnosticContext`，含 `device_id`、`site_id`、`vendor`、`platform`、`model`、`version`、`interface`、`time_range`、`case_id`、`alert_ids`、`topology_neighbors`、`recent_changes`；严格 `extra="forbid"`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：只读诊断计划对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `run_id` | `string` | 诊断计划 ID（格式 `dia_<16位hex>`） |
| `state` | `string` | 初始状态（`"symptom"`） |
| `symptom` | `string` | 脱敏截断后的症状描述 |
| `playbook` | `string` | 诊断剧本 |
| `vendor` | `string \| null` | 归一化厂商 |
| `platform` | `string \| null` | 归一化平台 |
| `device_id` | `string \| null` | 设备 ID |
| `read_only` | `boolean` | 恒为 `true` |
| `write_operations_enabled` | `boolean` | 恒为 `false` |
| `steps` | `object[]` | 计划步骤列表（含 `step_no`、`purpose`、`command`、`target`、`status`、`evidence`、`duration_ms`、`error_code`、`authorization_required`、`evidence_hash`） |
| `context_sources` | `string[]` | 合并的上下文来源标签（如 `cmdb`、`alerts`、`topology`、`changes`） |
| `scope` | `object` | 权威范围摘要（`device_id`、`site_id`、`model`、`version`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/diagnostics/plan" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "symptom": "核心交换机 BGP 邻居震荡",
    "playbook": "bgp",
    "vendor": "huawei",
    "platform": "vrp",
    "target": "198.51.100.1"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/diagnostics/plan",
    json_body={
        "symptom": "核心交换机 BGP 邻居震荡",
        "playbook": "bgp",
        "vendor": "huawei",
        "platform": "vrp",
        "target": "198.51.100.1",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "run_id": "dia_0123456789abcdef",
  "state": "symptom",
  "symptom": "核心交换机 BGP 邻居震荡",
  "playbook": "bgp",
  "vendor": "huawei",
  "platform": "vrp",
  "device_id": null,
  "read_only": true,
  "write_operations_enabled": false,
  "steps": [
    {"step_no": 1, "purpose": "interface_status", "command": "display ip interface brief", "target": "198.51.100.1", "status": "planned", "evidence": [], "duration_ms": 0, "error_code": null, "authorization_required": true, "evidence_hash": null},
    {"step_no": 2, "purpose": "bgp_summary", "command": "display bgp peer", "target": "198.51.100.1", "status": "planned", "evidence": [], "duration_ms": 0, "error_code": null, "authorization_required": true, "evidence_hash": null}
  ],
  "context_sources": [],
  "scope": {}
}
```
- **失败响应示例（422）**：
```json
{
  "detail": {
    "code": "DIA_PLATFORM_REQUIRED",
    "message": "缺少明确的设备平台，未回退到其他厂商命令。"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | `device_id` 不存在或不属于当前租户 |
| `422` | `DIA_PLATFORM_REQUIRED` | 缺少明确设备厂商或平台 |
| `422` | `DIA_COMMAND_UNSUPPORTED` | 当前厂商/平台不支持该检查命令 |
| `422` | `HTTP_422` | 不支持的 `playbook` |

---

## 执行只读诊断计划（`POST /api/ai/diagnostics/run`）

### 1. 接口描述
- **功能说明**：仅执行 `authorized_steps` 中显式授权的只读步骤（未授权步骤标记为 `skipped` / `DIA_NOT_AUTHORIZED`），去重无信息增益步骤，脱敏收集证据并尝试持久化诊断记录。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.diagnostics.run`；若 `context.case_id` 非空，须先通过当前租户与用户的诊断病例访问校验。
- **限额与约束**：请求模型启用 `extra="forbid"`，并强制校验 `plan.read_only == true` 且 `plan.write_operations_enabled == false`；`authorized_steps` 最多 20 项；持久化失败时接口仍返回结果并置 `persisted: false`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/diagnostics/run`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `plan` | Body | 是 | `object` | 诊断计划载荷（`DiagnosticPlanPayload`：含 `run_id`、`state`、`symptom`、`playbook`、`vendor`、`platform`、`device_id`、`read_only`、`steps`、`write_operations_enabled`、`context_sources`、`scope`） |
| `authorized_steps` | Body | 否 | `integer[]` | 本次授权执行的步骤号列表，默认 `[]`，最多 20 项 |
| `context` | Body | 否 | `object` | 可选诊断上下文（`DiagnosticContext`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：诊断执行结果对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `run_id` | `string` | 诊断计划 ID |
| `state` | `string` | 终态（`"conclusion"` 或 `"failed"`） |
| `symptom` | `string` | 症状描述 |
| `hypotheses` | `object[]` | 候选假设列表（含 `hypothesis`、`confidence`、`status`、`supporting_steps`） |
| `steps` | `object[]` | 各步骤执行结果（`passed`/`failed`/`skipped`） |
| `evidence` | `object[]` | 汇总证据（最多 100 条） |
| `conclusion` | `string` | 诊断结论摘要 |
| `next_checks` | `string[]` | 后续建议检查项 |
| `read_only` | `boolean` | 恒为 `true` |
| `write_operations_enabled` | `boolean` | 恒为 `false` |
| `persisted` | `boolean` | 执行结果是否已成功落库 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/diagnostics/run" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "plan": {
      "run_id": "dia_0123456789abcdef",
      "symptom": "核心交换机 BGP 邻居震荡",
      "playbook": "bgp",
      "vendor": "huawei",
      "platform": "vrp",
      "read_only": true,
      "write_operations_enabled": false,
      "steps": [
        {"step_no": 1, "purpose": "interface_status", "command": "display ip interface brief", "target": "198.51.100.1"}
      ]
    },
    "authorized_steps": [1]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/diagnostics/run",
    json_body={
        "plan": {"run_id": "dia_0123456789abcdef", "symptom": "核心交换机 BGP 邻居震荡", "playbook": "bgp", "vendor": "huawei", "platform": "vrp", "read_only": True, "write_operations_enabled": False, "steps": [{"step_no": 1, "purpose": "interface_status", "command": "display ip interface brief", "target": "198.51.100.1"}]},
        "authorized_steps": [1],
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "run_id": "dia_0123456789abcdef",
  "state": "failed",
  "symptom": "核心交换机 BGP 邻居震荡",
  "hypotheses": [{"hypothesis": "当前证据不足", "confidence": 0.2, "status": "unconfirmed"}],
  "steps": [
    {"step_no": 1, "purpose": "interface_status", "command": "display ip interface brief", "target": "198.51.100.1", "status": "failed", "evidence": [], "duration_ms": 0, "error_code": "DIA_UNREACHABLE", "authorization_required": true, "evidence_hash": null}
  ],
  "evidence": [],
  "conclusion": "未获得足够只读证据",
  "next_checks": ["复核失败步骤的稳定错误码", "补充平台/版本或粘贴 CLI 输出", "确认影响范围后再进行变更审批"],
  "read_only": true,
  "write_operations_enabled": false,
  "persisted": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "diagnostic case not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `HTTP_404` | `context.case_id` 不存在或当前用户无权访问 |
| `422` | `HTTP_422` | 计划未满足只读约束（`read_only=false` 或 `write_operations_enabled=true`）或字段校验失败 |

---

## 解析粘贴的 CLI 输出（`POST /api/ai/diagnostics/paste`）

### 1. 接口描述
- **功能说明**：离线只读解析用户粘贴的原始设备 CLI 回显（不连接设备、不调用外部模型），按指定平台与检查目的提取结构化证据。
- **鉴权与权限**：需携带有效会话 Token，并具备权限 `ai.diagnostics.run`。
- **限额与约束**：`output` 长度 `1..200000` 字符；缺失 `platform` 或解析失败时仍返回 HTTP `200` 且 `status: "failed"` 与稳定 `error_code`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/diagnostics/paste`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `output` | Body | 是 | `string` | 粘贴的原始 CLI 输出（1–200000 字符） |
| `vendor` | Body | 否 | `string \| null` | 设备厂商（最大 64 字符） |
| `platform` | Body | 否 | `string \| null` | 设备平台（必填于解析语义，最大 64 字符） |
| `purpose` | Body | 否 | `string` | 解析目的，默认 `"interface_status"`（如 `interface_status`/`ospf_neighbors`/`bgp_summary`/`cpu`/`memory`），最大 64 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：解析结果对象。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | `"parsed"` 或 `"failed"` |
| `read_only` | `boolean \| null` | 解析成功时恒为 `true` |
| `evidence` | `object[] \| null` | 结构化证据条目列表（解析成功时返回） |
| `error_code` | `string \| null` | 解析失败时返回稳定错误码（如 `DIA_PLATFORM_REQUIRED`、`DIA_PARSE_FAILED`） |
| `user_message` | `string \| null` | 解析失败时的中文提示 |
| `external_call` | `boolean` | 恒为 `false` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/diagnostics/paste" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "output": "GigabitEthernet0/0/1 198.51.100.1 up up",
    "vendor": "huawei",
    "platform": "vrp",
    "purpose": "interface_status"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/diagnostics/paste",
    json_body={
        "output": "GigabitEthernet0/0/1 198.51.100.1 up up",
        "vendor": "huawei",
        "platform": "vrp",
        "purpose": "interface_status",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "status": "parsed",
  "read_only": true,
  "evidence": [{"interface": "GigabitEthernet0/0/1", "status": "up/up"}],
  "external_call": false
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "AI permission denied. Required permission: 'ai.diagnostics.run' (role 'Viewer')"
}
```

### 6. 业务错误码
无特有 HTTP 业务错误码；缺少平台或无法解析时以 HTTP `200` + `status: "failed"`、`error_code` 返回。公共错误码参见 [error-codes.md](../../error-codes.md)。
