# 错误码字典

Nexora Open Platform API v1 遵循 RFC 9457 对齐的统一错误响应体 `ErrorEnvelope`，并将错误码划分为 **公共错误码**、**单接口业务错误码** 与 **批处理逐行错误码** 三层。

---

## 1. 统一错误响应结构

所有 `4xx` / `5xx` 响应均返回如下 JSON 结构，并在响应头中附带 `X-Request-Id`：

```json
{
  "code": "VALIDATION_ERROR",
  "message": "Request validation failed.",
  "request_id": "req_01j8example",
  "details": [
    {
      "field": "management_ip",
      "code": "INVALID_IP",
      "message": "Invalid IPv4/IPv6 address: 999.0.0.1"
    }
  ]
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `code` | `string` | 稳定机器可读错误码（`SCREAMING_SNAKE_CASE`） |
| `message` | `string` | 人类可读错误摘要（已自动脱敏，不含密钥/密码） |
| `request_id` | `string` | 全链路追踪 ID，与响应头 `X-Request-Id` 一致 |
| `details` | `ErrorDetailItem[]` | 可选的字段级或子项级明细数组，无明细时为空数组 `[]` |

---

## 2. 公共错误码（Common Error Codes）

适用于全部或大部分 Open API v1 接口：

| HTTP 状态码 | 错误码 | 触发场景与处理建议 |
|---|---|---|
| `400` | `BAD_REQUEST` | 通用非法请求（例如 `PATCH` 请求体非 JSON Object） |
| `400` | `INVALID_CURSOR` | 分页 `cursor` 格式非法或被篡改；请原样透传上页 `next_cursor` |
| `400` | `INVALID_GZIP_BODY` | `Content-Encoding: gzip` 请求体损坏或截断 |
| `400` | `MISSING_IDEMPOTENCY_KEY` | 写 `POST` 接口缺少必需的 `Idempotency-Key` 请求头 |
| `400` | `INVALID_IDEMPOTENCY_KEY` | `Idempotency-Key` 长度超过 128 或含空白/非可见 ASCII 字符 |
| `401` | `UNAUTHORIZED` | 缺少 `Authorization: Bearer ...` 请求头 |
| `401` | `INVALID_API_KEY` | API Key 格式非 `nxk_live_*`（如误传用户 JWT）或密钥无效 |
| `401` | `API_KEY_REVOKED` | API Key 已被禁用或吊销 |
| `401` | `API_KEY_EXPIRED` | API Key 已超过 `expires_at` 有效期 |
| `403` | `FORBIDDEN` | 通用无权限或许可证拦截 |
| `403` | `IP_NOT_ALLOWED` | 来源 IP 不在客户端 `allowed_cidrs` 白名单内 |
| `403` | `INSUFFICIENT_SCOPE` | 客户端缺少接口或选项所需的 Scope（具体缺失项见 `details`） |
| `403` | `SITE_ACCESS_DENIED` | 目标站点或绑定资源超出客户端 `allowed_site_ids` 授权范围 |
| `403` | `LICENSE_MODULE_DISABLED` | 所请求功能/字段依赖的许可证模块（如 `dcim`）未启用 |
| `404` | `NOT_FOUND` | 通用路由或资源不存在 |
| `405` | `METHOD_NOT_ALLOWED` | HTTP 方法不被目标路径支持 |
| `409` | `CONFLICT` | 通用资源状态冲突 |
| `409` | `IDEMPOTENCY_KEY_REUSED` | **单资产 POST**：同一 `Idempotency-Key` 被用于不同请求载荷 |
| `409` | `IDEMPOTENCY_CONFLICT` | **单资产 POST**：同 `Idempotency-Key` 并发处理中；**批量 POST**：通用幂等冲突 |
| `409` | `IDEMPOTENCY_KEY_CONFLICT` | **批量 POST**：同一 `Idempotency-Key` 被用于不同请求载荷 |
| `409` | `IDEMPOTENCY_IN_FLIGHT` | **批量 POST**：同 `Idempotency-Key` 请求正在并发受理中 |
| `412` | `PRECONDITION_FAILED` | 通用前置条件失败 |
| `413` | `REQUEST_BODY_TOO_LARGE` | 原始请求体或 gzip 解压后超过 `2 MiB` 上限 |
| `415` | `UNSUPPORTED_CONTENT_ENCODING` | `Content-Encoding` 非 `identity` / `gzip` |
| `422` | `VALIDATION_ERROR` | 请求 Schema、字段类型、枚举值、IP 格式或 RFC 7396 空值规则校验失败（明细见 `details`） |
| `422` | `FIELD_NOT_WRITABLE` | 请求包含不在客户端 `writable_fields` 白名单或系统只读/受保护字段（明细见 `details`） |
| `422` | `FIELD_NOT_ALLOWED_IN_LICENSE_MODE` | 当前许可证模式不允许写入该字段（如未启用设备访问模块时写 `snmp_port` 或凭据绑定字段） |
| `429` | `RATE_LIMIT_EXCEEDED` | 超出客户端 `rate_limit_rpm` 分钟级配额；按响应头 `Retry-After` 退避重试 |
| `500` | `INTERNAL_ERROR` | 服务端未预期异常；请携带 `request_id` 联系管理员排查 |
| `503` | `SERVICE_UNAVAILABLE` | 服务暂不可用或许可证校验拒绝服务 |
| `503` | `RUNTIME_INTEGRITY_FAILED` | 受保护运行时完整性校验失败 |
| `4xx/5xx` | `HTTP_ERROR` | 未归入上述映射的其他 HTTP 异常兜底码 |

---

## 3. 单接口业务错误码（Domain / Action Error Codes）

### 3.1 物理资产读写（`/assets*`）

| HTTP 状态码 | 错误码 | 适用接口 | 说明 |
|---|---|---|---|
| `403` | `CREDENTIAL_NOT_ALLOWED` | `POST /assets`、`/assets/upsert`、`PATCH /assets/{asset_id}` | 缺少 `credentials:bind` Scope，或引用的凭据不存在/不可绑定 |
| `404` | `ASSET_NOT_FOUND` | `GET /assets/{asset_id}`、`PATCH /assets/{asset_id}` | 资产不存在，或位于客户端授权站点范围之外 |
| `409` | `ASSET_IDENTITY_CONFLICT` | `POST /assets`、`/assets/upsert`、`PATCH /assets/{asset_id}` | `external_id` 已存在（应改用 upsert），或标识字段（`management_ip`/`hostname`/`asset_tag`/`serial_number`）与现有资产冲突 |
| `409` | `EXTERNAL_MAPPING_REQUIRED` | `POST /assets/upsert` | 通过标识字段命中已有存量资产但尚未建立 `external_id` 映射，需人工确认映射后再同步 |
| `409` | `RACK_POSITION_OCCUPIED` | `POST /assets`、`/assets/upsert`、`PATCH /assets/{asset_id}` | 目标机柜 U 位区间与已有资产重叠 |
| `409` | `SITE_IN_USE` | `DELETE /sites/{site_id}` | 站点下仍存在机柜或资产，禁止直接删除 |
| `409` | `RACK_IN_USE` | `DELETE /racks/{rack_id}` | 机柜下仍存在资产，禁止直接删除 |
| `412` | `VERSION_CONFLICT` | `PATCH /assets/{asset_id}` | 缺少 `If-Match`、传入弱/通配 ETag、或资产已被并发修改导致 ETag 不一致（需重新 `GET` 后重试） |
| `422` | `SITE_NOT_FOUND` | `POST /assets`、`/assets/upsert`、`PATCH /assets/{asset_id}` | 指定的 `site_id` 或 `site_name` 不存在 |
| `422` | `SITE_AMBIGUOUS` | `POST /assets`、`/assets/upsert`、`PATCH /assets/{asset_id}` | 多个站点同名，必须显式传 `site_id` |
| `422` | `RACK_NOT_FOUND` | `POST /assets`、`/assets/upsert`、`PATCH /assets/{asset_id}` | 指定的 `rack_id` 或机柜名称不存在 |
| `422` | `RACK_AMBIGUOUS` | `POST /assets`、`/assets/upsert`、`PATCH /assets/{asset_id}` | 目标站点下多个机柜同名，必须显式传 `rack_id` |
| `422` | `RACK_SITE_MISMATCH` | `POST /assets`、`/assets/upsert`、`PATCH /assets/{asset_id}` | 指定机柜不属于目标站点 |
| `422` | `RACK_POSITION_OUT_OF_RANGE` | `POST /assets`、`/assets/upsert`、`PATCH /assets/{asset_id}` | 起始 U 位 + `u_height` 超出机柜 `total_u` |
| `422` | `TAG_NOT_FOUND` | `POST /assets`、`/assets/upsert`、`PATCH /assets/{asset_id}` | 标签不存在且未启用 `auto_create_tags=true` |

### 3.2 批量同步与导入作业（`/*/batch-upsert`、`/import-jobs/*`）

| HTTP 状态码 | 错误码 | 适用接口 | 说明 |
|---|---|---|---|
| `400` | `INVALID_RESOURCE_TYPE` | 批处理入口 | 不支持的资源类型（内部防护） |
| `400` | `INVALID_STAGE_FILTER` | `GET /import-jobs/{batch_id}/items` | `stage` 过滤参数非法（合法值见接口文档） |
| `404` | `IMPORT_JOB_NOT_FOUND` | `GET /import-jobs/{batch_id}`、`/items`、`POST /retry` | 导入作业不存在、已过期（>7 天）或不属于当前客户端 |
| `409` | `JOB_ALREADY_ACTIVE` | `POST /import-jobs/{batch_id}/retry` | 作业当前仍处于 `queued` 或 `running` 状态，禁止重复触发重试 |
| `409` | `NO_RETRYABLE_ITEMS` | `POST /import-jobs/{batch_id}/retry` | 作业下没有 `retryable=true` 的失败行或失败阶段 |
| `429` | `ACTIVE_JOB_QUOTA_EXCEEDED` | `POST /*/batch-upsert`、`POST /import-jobs/{batch_id}/retry` | 超过客户端 `max_active_jobs` 活跃作业并发上限 |

---

## 4. 批处理逐行明细错误码（`ImportJobItemResponse.code`）

异步导入作业执行过程中，单行校验失败（`action="invalid"`）、冲突（`action="conflict"`）或执行失败（`action="failed"`）不会中断整个批次，而是记录在 `GET /api/v1/import-jobs/{batch_id}/items` 的单行 `code` / `field` / `message` 中：

| 行级错误码 | 典型 `action` | 说明 |
|---|---|---|
| `FIELD_NOT_ALLOWED` | `invalid` | 该行包含不在该资源公开字段白名单中的未知或禁用字段 |
| `MISSING_EXTERNAL_ID` | `invalid` | 站点/机柜/资产批处理行缺少必需的 `external_id` |
| `MISSING_SITE_NAME` | `invalid` | 站点批处理行缺少必需的 `site_name` |
| `MISSING_RACK_NAME` | `invalid` | 机柜批处理行缺少必需的 `rack_name` |
| `MISSING_TAG_CODE` | `invalid` | 标签批处理行缺少必需的 `code` |
| `MISSING_IDENTITY` | `invalid` | 资产行同时缺少 `hostname` 和合法 `management_ip` |
| `INVALID_ASSET_TYPE` | `invalid` | `asset_type` 不在批处理合法枚举集合内 |
| `INVALID_IP` | `invalid` | `management_ip` 或 `business_ip` 非合法 IPv4/IPv6（或 CIDR）地址 |
| `INVALID_TOTAL_U` | `invalid` | 机柜 `total_u` 非 `1..60` 整数 |
| `INVALID_U_HEIGHT` | `invalid` | 资产 `u_height` 非 `1..60` 整数 |
| `INVALID_RACK_POSITION` | `invalid` | `rack_position` 格式非法或 `U` 区间超出机柜 `total_u` |
| `FIELD_NOT_WRITABLE` | `invalid` | 该行尝试修改不在客户端 `writable_fields` 中的字段 |
| `SITE_ACCESS_DENIED` | `invalid` | 该行归属站点或已映射资源超出客户端授权站点范围 |
| `CREDENTIAL_NOT_ALLOWED` | `invalid` | 缺少 `credentials:bind` 或指定 SNMP 凭据不存在/不可绑定 |
| `TAG_NOT_FOUND` | `invalid` | 标签不存在且未设置 `auto_create_tags=true` |
| `INSUFFICIENT_SCOPE` | `invalid` | 开启 `auto_create_tags=true` 但缺少 `tags:create` Scope |
| `SITE_CODE_CONFLICT` | `conflict` | 更新后的 `site_code` 已被其他站点占用 |
| `AMBIGUOUS_SITE_NAME` | `conflict` | 多个存量站点同名，须改用 `site_code`、`site_id` 或 `site_external_id` 显式指定 |
| `RACK_CODE_CONFLICT` | `conflict` | 机柜 `rack_code` 在目标站点内已被占用 |
| `ORPHAN_EXTERNAL_MAPPING` | `conflict` | `external_id` 历史映射指向的资源已不存在 |
| `EXTERNAL_MAPPING_REQUIRED` | `conflict` | 按 `site_code`/`rack_code` 或资产标识命中存量记录但未确认外部映射 |
| `ASSET_IDENTITY_CONFLICT` | `conflict` | 标识字段命中多个存量资产，或与批内/库内其他资产冲突 |
| `RACK_POSITION_OCCUPIED` | `conflict` | 机柜 U 位重叠，或缩小机柜 `total_u` 时与已上架资产冲突 |
| `VERSION_CONFLICT` | `conflict` | 行内指定的 `expected_version` 与当前资产 `version` 不一致 |

> **说明**：`ErrorEnvelope.details[].code` 中还会出现 Pydantic 校验明细码（如 `INVALID_IP`、`INVALID_TYPE`、`INVALID_VALUE`、`INVALID_BATCH_SIZE`、`MISSING_SCOPE`、`INVALID_ASSET_TYPE`、`INVALID_STATUS`、`INVALID_LIFECYCLE_STATUS` 等），均随对应字段名一并返回。
