# 异步批量同步与导入作业接口

本文件覆盖站点、机柜、标签、物理资产的异步批量写入/干跑接口以及导入作业查询与原地重试接口（共 7 个接口）。

> **通用异步契约**：
> - 所有 `batch-upsert` 均要求 `Idempotency-Key` 请求头；单次 `items` 限 **1–200 条**；受理返回 `202 Accepted`；作业明细保留 **7 天**。
> - **严格入口顺序**：先校验幂等键，再校验并发活跃作业配额（默认 `max_active_jobs = 2`），保证同 Key 幂等重放不会误触发 `429 ACTIVE_JOB_QUOTA_EXCEEDED`。
> - **批内预留碰撞检测**：无论 `dry_run=true` 还是正式写入，服务端均在批次内维护预留集合（In-Batch Reservation Set），同一批次内重复的 `external_id`、标识字段（IP/主机名/资产标签/SN）或重叠机柜 U 位会直接标为 `conflict`。
> - **租约自动恢复与安全脱敏**：后台 Worker 采用 `60` 秒租约（Lease）机制，异常崩溃后超时租约会自动被接管恢复；所有持久化的作业明细均强制敏感字段脱敏。
> - 各资源行级允许字段清单见 [data-types.md](../data-types.md#53-批处理各资源允许字段白名单超出返回行级-field_not_allowed)。

---

## 站点异步批量写入（`POST /api/v1/sites/batch-upsert`）

### 1. 接口描述
- **功能说明**：异步提交站点批量干跑（`dry_run=true`）或写入（`dry_run=false`）作业，自动执行批内与库内 `external_id` / `site_code` 碰撞检测。
- **鉴权与权限**：需持有 `master_data:write` Scope；受 `allowed_site_ids` 站点范围约束。
- **限额与约束**：必须携带 `Idempotency-Key`；`items` 长度 `1..200`；每行必须提供 `external_id`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/v1/sites/batch-upsert`
- **请求头**：`Idempotency-Key`（必选）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `Idempotency-Key` | Header | 是 | `string` | 幂等键（1–128 位无空白可见 ASCII） |
| Request Body | Body | 是 | [`BatchUpsertRequest`](../data-types.md#batchupsertrequest) | 批量请求体；每行字段须在 `site` 白名单内 |

### 4. 输出参数
- **成功状态码**：`202 Accepted`
- **响应头**：`Location`（作业状态地址）、幂等重放时含 `X-Idempotency-Replayed: true` 及公共响应头。
- **响应体**：[`BatchJobAcceptedResponse`](../data-types.md#batchjobacceptedresponse)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/v1/sites/batch-upsert" \
  -H "Authorization: Bearer nxk_live_example_token" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: batch-sites-20261229-01" \
  -d '{
    "dry_run": true,
    "on_conflict": "update",
    "items": [
      {
        "row": 1,
        "external_id": "cmdb-site-1002",
        "site_code": "DC-BJ-01",
        "site_name": "北京一区机房",
        "city": "Beijing",
        "timezone": "Asia/Shanghai"
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
job = client.batch_upsert_sites(
    [
        {
            "row": 1,
            "external_id": "cmdb-site-1002",
            "site_code": "DC-BJ-01",
            "site_name": "北京一区机房",
            "city": "Beijing",
            "timezone": "Asia/Shanghai",
        }
    ],
    dry_run=True,
    on_conflict="update",
    idempotency_key="batch-sites-20261229-01",
)
print(job["batch_id"], job["status"])
```
- **成功响应示例（202）**：
```json
{
  "batch_id": "job_01j8site001",
  "attempt": 1,
  "status": "queued",
  "dry_run": true,
  "status_url": "/api/v1/import-jobs/job_01j8site001",
  "created_at": "2026-12-29T05:30:00Z"
}
```
- **失败响应示例（429）**：
```json
{
  "code": "ACTIVE_JOB_QUOTA_EXCEEDED",
  "message": "Active import job quota exceeded (max 2 active jobs per client).",
  "request_id": "req_01j8bs01",
  "details": []
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `409` | `IDEMPOTENCY_KEY_CONFLICT` / `IDEMPOTENCY_IN_FLIGHT` | 同 Key 异载荷冲突或同 Key 正在受理中 |
| `429` | `ACTIVE_JOB_QUOTA_EXCEEDED` | 客户端活跃导入作业数已达上限 |

---

## 机柜异步批量写入（`POST /api/v1/racks/batch-upsert`）

### 1. 接口描述
- **功能说明**：异步提交机柜批量干跑或写入作业；支持按 `site_id` / `site_public_id` / `site_external_id` / `site_code` / `site_name` 解析所属站点，并校验 `total_u`（`1..60`）及缩容时的已上架设备占用冲突。
- **鉴权与权限**：需持有 `master_data:write` Scope；归属站点须在 `allowed_site_ids` 内。
- **限额与约束**：必须携带 `Idempotency-Key`；`items` 长度 `1..200`；每行必须提供 `external_id`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/v1/racks/batch-upsert`
- **请求头**：`Idempotency-Key`（必选）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `Idempotency-Key` | Header | 是 | `string` | 幂等键 |
| Request Body | Body | 是 | [`BatchUpsertRequest`](../data-types.md#batchupsertrequest) | 批量请求体；每行字段须在 `rack` 白名单内 |

### 4. 输出参数
- **成功状态码**：`202 Accepted`
- **响应头**：`Location` 及公共响应头。
- **响应体**：[`BatchJobAcceptedResponse`](../data-types.md#batchjobacceptedresponse)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/v1/racks/batch-upsert" \
  -H "Authorization: Bearer nxk_live_example_token" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: batch-racks-20261229-01" \
  -d '{
    "dry_run": false,
    "on_conflict": "update",
    "items": [
      {
        "row": 1,
        "external_id": "cmdb-rack-b01",
        "site_code": "DC-SH-01",
        "rack_code": "B-01",
        "rack_name": "接入柜 B01",
        "total_u": 42
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
job = client.batch_upsert_racks(
    [
        {
            "row": 1,
            "external_id": "cmdb-rack-b01",
            "site_code": "DC-SH-01",
            "rack_code": "B-01",
            "rack_name": "接入柜 B01",
            "total_u": 42,
        }
    ],
    dry_run=False,
    on_conflict="update",
    idempotency_key="batch-racks-20261229-01",
)
print(job["batch_id"], job["status"])
```
- **成功响应示例（202）**：
```json
{
  "batch_id": "job_01j8rack001",
  "attempt": 1,
  "status": "queued",
  "dry_run": false,
  "status_url": "/api/v1/import-jobs/job_01j8rack001",
  "created_at": "2026-12-29T05:31:00Z"
}
```
- **失败响应示例（409）**：
```json
{
  "code": "IDEMPOTENCY_KEY_CONFLICT",
  "message": "Idempotency-Key was already used with a different request payload.",
  "request_id": "req_01j8br01",
  "details": []
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `409` | `IDEMPOTENCY_KEY_CONFLICT` / `IDEMPOTENCY_IN_FLIGHT` | 同 Key 异载荷冲突或同 Key 正在受理中 |
| `429` | `ACTIVE_JOB_QUOTA_EXCEEDED` | 客户端活跃导入作业数已达上限 |

---

## 标签异步批量写入（`POST /api/v1/tags/batch-upsert`）

### 1. 接口描述
- **功能说明**：异步提交标签定义批量干跑或写入作业（行内 `external_id` 为可选）。
- **鉴权与权限**：持有 `master_data:write` **或** `tags:create` 任一 Scope 即可调用。
- **限额与约束**：必须携带 `Idempotency-Key`；`items` 长度 `1..200`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/v1/tags/batch-upsert`
- **请求头**：`Idempotency-Key`（必选）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `Idempotency-Key` | Header | 是 | `string` | 幂等键 |
| Request Body | Body | 是 | [`BatchUpsertRequest`](../data-types.md#batchupsertrequest) | 批量请求体；每行字段须在 `tag` 白名单内 |

### 4. 输出参数
- **成功状态码**：`202 Accepted`
- **响应头**：`Location` 及公共响应头。
- **响应体**：[`BatchJobAcceptedResponse`](../data-types.md#batchjobacceptedresponse)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/v1/tags/batch-upsert" \
  -H "Authorization: Bearer nxk_live_example_token" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: batch-tags-20261229-01" \
  -d '{
    "dry_run": false,
    "on_conflict": "update",
    "items": [
      {
        "row": 1,
        "category": "monitor",
        "code": "zabbix-synced",
        "label": "Zabbix Synced",
        "label_zh": "已同步至Zabbix",
        "color": "#3b82f6"
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
job = client.batch_upsert_tags(
    [
        {
            "row": 1,
            "category": "monitor",
            "code": "zabbix-synced",
            "label": "Zabbix Synced",
            "label_zh": "已同步至Zabbix",
            "color": "#3b82f6",
        }
    ],
    dry_run=False,
    on_conflict="update",
    idempotency_key="batch-tags-20261229-01",
)
print(job["batch_id"], job["status"])
```
- **成功响应示例（202）**：
```json
{
  "batch_id": "job_01j8tag001",
  "attempt": 1,
  "status": "queued",
  "dry_run": false,
  "status_url": "/api/v1/import-jobs/job_01j8tag001",
  "created_at": "2026-12-29T05:32:00Z"
}
```
- **失败响应示例（403）**：
```json
{
  "code": "INSUFFICIENT_SCOPE",
  "message": "API client lacks required scope ('master_data:write' or 'tags:create').",
  "request_id": "req_01j8bt01",
  "details": [
    {
      "field": "scopes",
      "code": "MISSING_SCOPE",
      "message": "Requires 'master_data:write' or 'tags:create'."
    }
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `409` | `IDEMPOTENCY_KEY_CONFLICT` / `IDEMPOTENCY_IN_FLIGHT` | 同 Key 异载荷冲突或同 Key 正在受理中 |
| `429` | `ACTIVE_JOB_QUOTA_EXCEEDED` | 客户端活跃导入作业数已达上限 |

---

## 物理资产异步批量写入与纳管（`POST /api/v1/assets/batch-upsert`）

### 1. 接口描述
- **功能说明**：异步提交物理资产批量干跑、入库、设备识别与监控纳管作业，按三阶段流水线执行（`stage_inventory` → `stage_identify` → `stage_monitor`）。
- **鉴权与权限**：
  - 基础要求：`assets:write`；
  - `auto_create_tags=true`：附加要求 `tags:create`；
  - 行内包含凭据绑定字段：附加要求 `credentials:bind`；
  - `enrollment_mode="identify"`：附加要求 `identify:trigger`；
  - `enrollment_mode="monitor"`：附加要求 `identify:trigger` + `monitor:enroll`。
- **限额与约束**：必须携带 `Idempotency-Key`；`items` 长度 `1..200`；每行必须提供 `external_id` 以及 `hostname` 或合法 `management_ip` 之一；支持在行内传 `expected_version` 做行级乐观锁。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/v1/assets/batch-upsert`
- **请求头**：`Idempotency-Key`（必选）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `Idempotency-Key` | Header | 是 | `string` | 幂等键 |
| Request Body | Body | 是 | [`AssetBatchUpsertRequest`](../data-types.md#assetbatchupsertrequest) | 资产批量请求体；每行字段须在 `asset` 白名单内 |

### 4. 输出参数
- **成功状态码**：`202 Accepted`
- **响应头**：`Location` 及公共响应头。
- **响应体**：[`BatchJobAcceptedResponse`](../data-types.md#batchjobacceptedresponse)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/v1/assets/batch-upsert" \
  -H "Authorization: Bearer nxk_live_example_token" \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: batch-assets-20261229-01" \
  -d '{
    "dry_run": false,
    "on_conflict": "update",
    "enrollment_mode": "inventory_only",
    "auto_create_tags": false,
    "items": [
      {
        "row": 1,
        "external_id": "cmdb-net-2001",
        "asset_type": "network_device",
        "hostname": "sh-dc1-tor-sw03",
        "management_ip": "198.51.100.21",
        "vendor": "huawei",
        "model": "CE6865-48S8CQ-EI",
        "site_code": "DC-SH-01",
        "rack_code": "B-01",
        "rack_position": "U20",
        "u_height": 1
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
job = client.batch_upsert_assets(
    [
        {
            "row": 1,
            "external_id": "cmdb-net-2001",
            "asset_type": "network_device",
            "hostname": "sh-dc1-tor-sw03",
            "management_ip": "198.51.100.21",
            "vendor": "huawei",
            "model": "CE6865-48S8CQ-EI",
            "site_code": "DC-SH-01",
            "rack_code": "B-01",
            "rack_position": "U20",
            "u_height": 1,
        }
    ],
    dry_run=False,
    on_conflict="update",
    enrollment_mode="inventory_only",
    auto_create_tags=False,
    idempotency_key="batch-assets-20261229-01",
)
print(job["batch_id"], job["status"])
```
- **成功响应示例（202）**：
```json
{
  "batch_id": "job_01j8ast001",
  "attempt": 1,
  "status": "queued",
  "dry_run": false,
  "status_url": "/api/v1/import-jobs/job_01j8ast001",
  "created_at": "2026-12-29T05:35:00Z"
}
```
- **失败响应示例（422）**：
```json
{
  "code": "VALIDATION_ERROR",
  "message": "Request validation failed.",
  "request_id": "req_01j8ba01",
  "details": [
    {
      "field": "items",
      "code": "TOO_LONG",
      "message": "List should have at most 200 items after validation, not 201"
    }
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `409` | `IDEMPOTENCY_KEY_CONFLICT` / `IDEMPOTENCY_IN_FLIGHT` | 同 Key 异载荷冲突或同 Key 正在受理中 |
| `429` | `ACTIVE_JOB_QUOTA_EXCEEDED` | 客户端活跃导入作业数已达上限 |

---

## 查询导入作业状态与汇总（`GET /api/v1/import-jobs/{batch_id}`）

### 1. 接口描述
- **功能说明**：查询指定异步导入作业的执行状态、时间戳、各结果分类统计汇总及明细列表入口。
- **鉴权与权限**：需持有 `import_jobs:read` Scope；仅允许查询当前客户端自身创建的作业。
- **限额与约束**：作业记录保留 7 天，过期后返回 `404 IMPORT_JOB_NOT_FOUND`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/import-jobs/{batch_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `batch_id` | Path | 是 | `string` | 批量接口返回的作业 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：[`ImportJobDetailResponse`](../data-types.md#importjobdetailresponse)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/v1/import-jobs/job_01j8ast001" \
  -H "Authorization: Bearer nxk_live_example_token"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
job = client.get_import_job("job_01j8ast001")
print(job["status"], job["summary"])
```
- **成功响应示例（200）**：
```json
{
  "batch_id": "job_01j8ast001",
  "attempt": 1,
  "resource_type": "asset",
  "dry_run": false,
  "status": "completed",
  "created_at": "2026-12-29T05:35:00Z",
  "started_at": "2026-12-29T05:35:01Z",
  "finished_at": "2026-12-29T05:35:03Z",
  "summary": {
    "total": 1,
    "created": 1,
    "updated": 0,
    "unchanged": 0,
    "skipped": 0,
    "conflicts": 0,
    "invalid": 0,
    "failed": 0
  },
  "items_url": "/api/v1/import-jobs/job_01j8ast001/items"
}
```
- **失败响应示例（404）**：
```json
{
  "code": "IMPORT_JOB_NOT_FOUND",
  "message": "Import job not found or outside authorized scope.",
  "request_id": "req_01j8job01",
  "details": []
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `IMPORT_JOB_NOT_FOUND` | 作业不存在、已过期或不属于当前客户端 |

---

## 查询导入作业逐行明细（`GET /api/v1/import-jobs/{batch_id}/items`）

### 1. 接口描述
- **功能说明**：游标分页查询导入作业中每一行的处理结果、变更字段、三阶段状态及错误码，支持按 `action` 与 `stage` 过滤。
- **鉴权与权限**：需持有 `import_jobs:read` Scope；仅允许查询当前客户端创建的作业。
- **限额与约束**：`limit` 范围 `1..200`，默认 `50`。`stage` 合法格式：`inventory`、`identify`、`monitor`、`inventory_failed`、`identify_failed`、`monitor_failed`，或 `<stage>:<state>`（其中 `<state>` 为 `pending` / `succeeded` / `skipped` / `failed`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/import-jobs/{batch_id}/items`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `batch_id` | Path | 是 | `string` | 作业 ID |
| `limit` | Query | 否 | `integer` | 每页条数，默认 `50`，范围 `1..200` |
| `cursor` | Query | 否 | `string` | 上一页返回的 `next_cursor` |
| `action` | Query | 否 | `string` | 按行动作过滤：`create` / `update` / `unchanged` / `skip` / `conflict` / `invalid` / `failed` |
| `stage` | Query | 否 | `string` | 按阶段状态过滤，如 `monitor:failed`、`inventory_failed` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：[`ImportJobItemsPageResponse`](../data-types.md#importjobitemspageresponse)

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/v1/import-jobs/job_01j8ast001/items?action=conflict&limit=50" \
  -H "Authorization: Bearer nxk_live_example_token"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
page = client.list_import_job_items("job_01j8ast001", action="conflict", limit=50)
print(page["items"])
```
- **成功响应示例（200）**：
```json
{
  "batch_id": "job_01j8ast001",
  "attempt": 1,
  "dry_run": false,
  "items": [
    {
      "row": 2,
      "row_index": 1,
      "external_id": "cmdb-net-2002",
      "action": "conflict",
      "resource_public_id": null,
      "asset_id": null,
      "field": "management_ip",
      "code": "EXTERNAL_MAPPING_REQUIRED",
      "message": "Existing asset matched by identity field; confirm external mapping before syncing.",
      "changes": {},
      "stage_inventory": "failed",
      "stage_identify": "skipped",
      "stage_monitor": "skipped",
      "retryable": false
    }
  ],
  "has_more": false,
  "next_cursor": null
}
```
- **失败响应示例（400）**：
```json
{
  "code": "INVALID_STAGE_FILTER",
  "message": "Invalid stage filter: 'unknown:failed'",
  "request_id": "req_01j8itm01",
  "details": []
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_STAGE_FILTER` | `stage` 过滤语法或阶段状态名非法 |
| `404` | `IMPORT_JOB_NOT_FOUND` | 作业不存在、已过期或不属于当前客户端 |

---

## 原地重试导入作业失败项（`POST /api/v1/import-jobs/{batch_id}/retry`）

### 1. 接口描述
- **功能说明**：仅将作业中 `retryable=true` 且处于失败状态的阶段重置为 `pending` 并重新入队执行，同时原地递增 `attempt` 计数，已成功行与不可重试行保持不变；重试前会重新校验客户端当前权限与活跃作业配额。
- **鉴权与权限**：需持有 `import_jobs:write` Scope，且仍需持有原作业资源类型对应的写/纳管 Scope。
- **限额与约束**：受客户端 `max_active_jobs` 并发配额限制；作业仍在运行或无可重试项时返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/v1/import-jobs/{batch_id}/retry`
- **请求头**：无特有请求头（无需 `Idempotency-Key`）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `batch_id` | Path | 是 | `string` | 作业 ID |

### 4. 输出参数
- **成功状态码**：`202 Accepted`
- **响应头**：`Location`（指向作业状态地址）及公共响应头。
- **响应体**：[`BatchJobAcceptedResponse`](../data-types.md#batchjobacceptedresponse)（`attempt` 为递增后的值）

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/v1/import-jobs/job_01j8ast001/retry" \
  -H "Authorization: Bearer nxk_live_example_token"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://198.51.100.10", api_key="nxk_live_example_token")
retried = client.retry_import_job("job_01j8ast001")
print(retried["batch_id"], retried["attempt"])
```
- **成功响应示例（202）**：
```json
{
  "batch_id": "job_01j8ast001",
  "attempt": 2,
  "status": "queued",
  "dry_run": false,
  "status_url": "/api/v1/import-jobs/job_01j8ast001",
  "created_at": "2026-12-29T05:35:00Z"
}
```
- **失败响应示例（409）**：
```json
{
  "code": "NO_RETRYABLE_ITEMS",
  "message": "Import job has no retryable failed items or stages.",
  "request_id": "req_01j8rty01",
  "details": []
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `IMPORT_JOB_NOT_FOUND` | 作业不存在、已过期或不属于当前客户端 |
| `409` | `JOB_ALREADY_ACTIVE` | 作业仍在 `queued` 或 `running` 状态，不能重叠重试 |
| `409` | `NO_RETRYABLE_ITEMS` | 无可重试的失败行或失败阶段 |
| `429` | `ACTIVE_JOB_QUOTA_EXCEEDED` | 超过客户端 `max_active_jobs` 并发配额 |
