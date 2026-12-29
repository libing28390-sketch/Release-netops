# 作业调度、计划任务与自动化执行接口

本文件覆盖以下 3 个模块的 **30** 条挂载路由（均在 `backend/core/app_bootstrap.py` 下以 `prefix="/api"` 挂载）：
- `backend/api/jobs.py`（`jobs_router`，8 条）
- `backend/api/scheduled_jobs.py`（`scheduled_jobs_router`，11 条）
- `backend/api/automation.py`（`automation_router`，11 条）

> 公共鉴权、RBAC、租户隔离、错误响应信封与脱敏规范见 [authentication.md](../../authentication.md) 与 [error-codes.md](../../error-codes.md)。

---

## 查询统一作业列表（`GET /api/jobs`）

### 1. 接口描述
- **功能说明**：查询统一作业列表，支持按状态和时间范围过滤；未传 `page`/`page_size` 时返回数组（最多 500 条），同时传入时返回分页对象。所有敏感字段（密码、Vault URI、凭据 ID 等）在返回前自动脱敏。
- **鉴权与权限**：需持有 `job:read` 权限。非全局管理员仅能看到其资产可见范围内的 `interface_collection` 作业及其他类型作业。
- **限额与约束**：不分页时固定 `LIMIT 500`；分页时 `page >= 1`，`page_size` 范围 `1..200`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/jobs`
- **请求头**：无特有请求头（携带 `Authorization: Bearer <jwt_token>`）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `status` | Query | 否 | `string \| null` | 作业状态过滤；传 `all` 或省略表示不过滤 |
| `time_range` | Query | 否 | `string \| null` | 时间窗口，支持 `24h`（1 天）、`7d`（7 天）、`30d`（30 天）；其他值忽略 |
| `page` | Query | 否 | `integer \| null` | 页码，`>= 1`；需与 `page_size` 同时传入才启用分页 |
| `page_size` | Query | 否 | `integer \| null` | 每页条数，范围 `1..200`；需与 `page` 同时传入才启用分页 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：
  - 未分页模式：脱敏作业对象数组 `object[]`。
  - 分页模式：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 作业记录列表，含 `id`、`device_id`、`task_name`、`status`、`output`、`created_at`、`job_type`、`created_by`、`started_at`、`finished_at`、`updated_at`、`progress`、`total_targets`、`success_count`、`failed_count`、`cancel_requested`、`error_summary`、`concurrency_limit`、`retry_limit`、`timeout_seconds`、`scope_json` |
| `total` | `integer` | 符合筛选条件的总记录数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 当前每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/jobs?status=running&time_range=24h&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/jobs",
    params={'status': 'running', 'time_range': '24h', 'page': '1', 'page_size': '20'},
)
print(resp.data)
```
- **成功响应示例（200，分页模式）**：
```json
{
  "items": [
    {
      "id": "job-a1b2c3d4e5f6",
      "device_id": "dev-01",
      "task_name": "核心交换机批量采集",
      "status": "running",
      "output": "",
      "created_at": "2026-12-29T06:00:00+00:00",
      "job_type": "command",
      "created_by": "ops_user",
      "started_at": "2026-12-29T06:00:02+00:00",
      "finished_at": null,
      "updated_at": "2026-12-29T06:00:10+00:00",
      "progress": 50,
      "total_targets": 2,
      "success_count": 1,
      "failed_count": 0,
      "cancel_requested": 0,
      "error_summary": "",
      "concurrency_limit": 5,
      "retry_limit": 0,
      "timeout_seconds": 300,
      "scope_json": "{}"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "loc": ["query", "page_size"],
      "msg": "Input should be less than or equal to 200",
      "type": "less_than_equal"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共认证与参数校验错误参见 [error-codes.md](../../error-codes.md)。

---

## 查询作业详情（`GET /api/jobs/{job_id}`）

### 1. 接口描述
- **功能说明**：按 `job_id` 查询单个作业详情（含脱敏后的 `targets`、`steps`、`events` 等子结构）。
- **鉴权与权限**：需持有 `job:read` 权限；若 `job_type == "interface_collection"`，额外校验 CMDB 接口作业数据范围。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/jobs/{job_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 作业 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object`，作业完整脱敏载荷（由 `job_service.get_job` 返回，含作业主字段及 `targets`、`steps`、`events`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/jobs/job-a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/jobs/job-a1b2c3d4e5f6")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "id": "job-a1b2c3d4e5f6",
  "task_name": "核心交换机批量采集",
  "job_type": "command",
  "status": "succeeded",
  "progress": 100,
  "total_targets": 1,
  "success_count": 1,
  "failed_count": 0,
  "targets": [],
  "steps": [],
  "events": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Job not found: job-missing"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `JOB_NOT_FOUND` | 作业不存在（`ValueError` 映射为 404） |
| `403` | `FORBIDDEN` | `interface_collection` 作业超出当前用户资产可见范围 |

---

## 创建统一作业（`POST /api/jobs`）

### 1. 接口描述
- **功能说明**：创建一条新的统一作业记录（初始为 `queued` 状态），写入创建人 `created_by`（取当前登录用户名，缺失回退 `"system"`）。
- **鉴权与权限**：需持有 `job:execute` 权限。
- **限额与约束**：`targets` 不能为空；`concurrency_limit` 范围 `1..200`；`retry_limit` 范围 `0..10`；`timeout_seconds` 范围 `1..86400`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/jobs`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_type` | Body | 是 | `string` | 作业类型标识 |
| `task_name` | Body | 是 | `string` | 作业名称 |
| `targets` | Body | 是 | `object[]` | 目标列表（至少 1 项） |
| `steps` | Body | 否 | `string[]` | 执行步骤列表，默认 `["execute"]` |
| `concurrency_limit` | Body | 否 | `integer` | 并发上限，默认 `5`，范围 `1..200` |
| `retry_limit` | Body | 否 | `integer` | 重试次数上限，默认 `0`，范围 `0..10` |
| `timeout_seconds` | Body | 否 | `integer` | 超时秒数，默认 `300`，范围 `1..86400` |
| `scope` | Body | 否 | `object` | 作用域元数据对象，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：`object`，创建后的脱敏作业对象（含生成的 `id`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/jobs" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "job_type": "command",
    "task_name": "查看接口摘要",
    "targets": [{"target_type": "device", "target_id": "dev-01"}],
    "steps": ["execute"],
    "concurrency_limit": 5,
    "retry_limit": 1,
    "timeout_seconds": 300,
    "scope": {}
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/jobs",
    json_body={'job_type': 'command',
     'task_name': '查看接口摘要',
     'targets': [{'target_type': 'device', 'target_id': 'dev-01'}],
     'steps': ['execute'],
     'concurrency_limit': 5,
     'retry_limit': 1,
     'timeout_seconds': 300,
     'scope': {}},
)
print(resp.data)
```
- **成功响应示例（201）**：
```json
{
  "id": "job-112233445566",
  "job_type": "command",
  "task_name": "查看接口摘要",
  "status": "queued",
  "progress": 0,
  "total_targets": 1,
  "success_count": 0,
  "failed_count": 0
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "At least one job target is required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `422` | `INVALID_JOB_INPUT` | `targets` 为空、目标不存在或参数不满足 `job_service.create_job` 校验（`ValueError` 映射为 422） |

---

## 申请取消作业（`POST /api/jobs/{job_id}/cancel`）

### 1. 接口描述
- **功能说明**：对指定作业发起取消请求，记录请求人 `requested_by`。
- **鉴权与权限**：需持有 `job:execute` 权限。
- **限额与约束**：仅允许对未处于终态或可取消的作业发起取消；否则返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/jobs/{job_id}/cancel`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 作业 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object`，更新后的脱敏作业对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/jobs/job-112233445566/cancel" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/jobs/job-112233445566/cancel")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "id": "job-112233445566",
  "status": "cancelled",
  "cancel_requested": 1
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Job is already in terminal state"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `409` | `JOB_STATE_CONFLICT` | 作业不存在或当前状态不允许取消（`ValueError` 映射为 409） |

---

## 认领作业目标（`POST /api/jobs/{job_id}/claim-targets`）

### 1. 接口描述
- **功能说明**：供执行器按并发限制认领作业下待执行的 `queued` 目标项。
- **鉴权与权限**：需持有 `job:execute` 权限。
- **限额与约束**：`limit` 若传入，范围 `1..200`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/jobs/{job_id}/claim-targets`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 作业 ID |
| `limit` | Query | 否 | `integer \| null` | 本次最多认领目标数，范围 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 成功认领的目标记录列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/jobs/job-112233445566/claim-targets?limit=5" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/jobs/job-112233445566/claim-targets", params={'limit': '5'})
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "items": [
    {
      "id": "jt-001",
      "job_id": "job-112233445566",
      "target_type": "device",
      "target_id": "dev-01",
      "status": "running",
      "attempt_count": 1
    }
  ]
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Job not found: job-missing"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `409` | `JOB_STATE_CONFLICT` | 作业不存在或当前状态不允许认领目标（`ValueError` 映射为 409） |

---

## 回写作业目标完成结果（`POST /api/jobs/targets/{target_id}/complete`）

### 1. 接口描述
- **功能说明**：上报单个作业目标的执行终态、结果载荷与错误信息，并自动推进作业整体进度与状态。
- **鉴权与权限**：需持有 `job:execute` 权限。
- **限额与约束**：`status` 须为合法目标终态（`succeeded`、`failed`、`cancelled`、`timeout`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/jobs/targets/{target_id}/complete`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `target_id` | Path | 是 | `string` | 作业目标 ID |
| `status` | Body | 是 | `string` | 目标执行状态 |
| `result` | Body | 否 | `object` | 目标结构化结果对象，默认 `{}` |
| `error_message` | Body | 否 | `string` | 错误摘要文本，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object`，更新后的目标及作业状态对象（敏感字段自动脱敏）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/jobs/targets/jt-001/complete" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "status": "succeeded",
    "result": {"lines": 42},
    "error_message": ""
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/jobs/targets/jt-001/complete",
    json_body={'status': 'succeeded', 'result': {'lines': 42}, 'error_message': ''},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "id": "jt-001",
  "job_id": "job-112233445566",
  "status": "succeeded",
  "error_message": ""
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Invalid target status"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `409` | `TARGET_COMPLETE_CONFLICT` | 目标不存在、状态非法或不允许重复完成（`ValueError` 映射为 409） |

---

## 重试作业失败目标（`POST /api/jobs/{job_id}/retry`）

### 1. 接口描述
- **功能说明**：将作业中失败/超时的目标项重新置为待执行状态并记录操作人 `requested_by`。
- **鉴权与权限**：需持有 `job:execute` 权限。
- **限额与约束**：仅当作业存在可重试目标且状态允许时成功。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/jobs/{job_id}/retry`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 作业 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object`，重试后的脱敏作业对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/jobs/job-112233445566/retry" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/jobs/job-112233445566/retry")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "id": "job-112233445566",
  "status": "queued",
  "failed_count": 0
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "No failed targets available for retry"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `409` | `JOB_RETRY_CONFLICT` | 作业不存在或无失败目标可重试（`ValueError` 映射为 409） |

---

## 启动队列中作业（`POST /api/jobs/{job_id}/run`）

### 1. 接口描述
- **功能说明**：校验作业存在后，将作业异步加入 FastAPI `BackgroundTasks` 执行队列；若 `job_type == "credential_password_sync"` 则派发至 `run_credential_password_sync_job`，否则派发至通用 `run_job`。
- **鉴权与权限**：需持有 `job:execute` 权限。
- **限额与约束**：异步触发，立即返回入队确认。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/jobs/{job_id}/run`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 作业 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `job_id` | `string` | 已入队的作业 ID |
| `status` | `string` | 固定返回 `"queued"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/jobs/job-112233445566/run" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/jobs/job-112233445566/run")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "job_id": "job-112233445566",
  "status": "queued"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Job not found: job-missing"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `JOB_NOT_FOUND` | 作业不存在（`ValueError` 映射为 404） |

---

## 预览 Cron 表达式触发时间（`POST /api/scheduled-jobs/cron-preview`）

### 1. 接口描述
- **功能说明**：使用调度器本地时区解析 5 字段 Cron 表达式，返回接下来最多 10 次触发时间，不创建任何作业。
- **鉴权与权限**：要求角色 >= `Viewer`，且具备 `scheduled_job:view` 租户资源权限。
- **限额与约束**：`cron_expr` 长度 `1..120`，去除多余空白后必须恰好包含 5 个字段。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/scheduled-jobs/cron-preview`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `cron_expr` | Body | 是 | `string` | 5 字段标准 Cron 表达式，长度 `1..120` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 预览结果对象 |
| `data.occurrences` | `string[]` | 未来最多 10 次触发时间的 ISO-8601 字符串列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/scheduled-jobs/cron-preview" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"cron_expr": "0 2 * * *"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/scheduled-jobs/cron-preview", json_body={'cron_expr': '0 2 * * *'})
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "occurrences": [
      "2026-12-30T02:00:00+08:00",
      "2026-12-31T02:00:00+08:00"
    ]
  }
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "Cron 表达式必须包含 5 个字段"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_CRON` | Cron 表达式字段数不为 5、语法无效或无法计算 |
| `403` | `FORBIDDEN` | 未分配租户或缺少 `scheduled_job:view` 权限 |

---

## 查询计划作业列表（`GET /api/scheduled-jobs`）

### 1. 接口描述
- **功能说明**：分页查询当前用户可见且未软删除的计划作业（含定时任务与一次性执行计划），同时返回按 `action_type` 聚合的计数 `action_counts`。
- **鉴权与权限**：要求角色 >= `Viewer`，且具备 `scheduled_job:view` 权限。非管理员仅可见本人创建的作业及 `authorization_mode='system'` 作业；开启租户隔离时按 `tenant_id` 过滤。
- **限额与约束**：默认 `page=1`、`page_size=20`；`keyword` 最大长度 200；`action_type` 长度 `1..64`；`enabled` 仅支持 `0` 或 `1`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/scheduled-jobs`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_type` | Query | 否 | `string \| null` | 作业类型（如 `cron`、`once`） |
| `status` | Query | 否 | `string \| null` | 作业状态过滤 |
| `action_type` | Query | 否 | `string \| null` | 动作类型过滤，长度 `1..64` |
| `keyword` | Query | 否 | `string` | 关键字模糊匹配（名称/脚本 ID/命令/设备过滤），默认 `""`，最大长度 200 |
| `enabled` | Query | 否 | `integer \| null` | 启停状态过滤，`0`（停用）或 `1`（启用） |
| `page` | Query | 否 | `integer` | 页码，默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 分页数据对象 |
| `data.items` | `object[]` | 格式化后的作业记录列表（含 `check_items` 数组） |
| `data.total` | `integer` | 总记录数 |
| `data.page` | `integer` | 当前页码 |
| `data.page_size` | `integer` | 当前每页条数 |
| `data.action_counts` | `object` | 应用 `action_type` 过滤前的各动作类型计数映射 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/scheduled-jobs?job_type=cron&enabled=1&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/scheduled-jobs",
    params={'job_type': 'cron', 'enabled': '1', 'page': '1', 'page_size': '20'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": "sj-001",
        "name": "每日配置备份",
        "job_type": "cron",
        "action_type": "backup",
        "cron_expr": "0 2 * * *",
        "enabled": 1,
        "status": "approved",
        "check_items": []
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 20,
    "action_counts": {"backup": 1}
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "当前账号没有计划作业资源权限"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `FORBIDDEN` | 未分配租户或缺少 `scheduled_job:view` 权限 |

---

## 查询系统内置定时作业（`GET /api/scheduled-jobs/system`）

### 1. 接口描述
- **功能说明**：从 APScheduler 列出正在运行的系统内置任务（排除 `dyn_` 前缀的动态用户任务），目前登记于目录的任务包括 `daily_backup`、`inspection_scheduler`、`password_rotation_sweep`。
- **鉴权与权限**：要求角色 >= `Viewer`，且具备 `scheduled_job:view` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/scheduled-jobs/system`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 数据对象 |
| `data.items` | `object[]` | 系统任务列表（含 `id`、`name_zh`、`name_en`、`description_zh`、`description_en`、`category`、`action_type`、`deep_link`、`trigger`、`next_run_at`） |
| `data.total` | `integer` | 系统任务总数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/scheduled-jobs/system" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/scheduled-jobs/system")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": "daily_backup",
        "name_zh": "配置自动备份",
        "name_en": "Scheduled Config Backup",
        "category": "collection",
        "action_type": "backup",
        "deep_link": "/config/schedule",
        "trigger": "cron[hour='2', minute='0']",
        "next_run_at": "2026-12-30T02:00:00+08:00"
      }
    ],
    "total": 1
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "当前账号没有计划作业资源权限"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `FORBIDDEN` | 未分配租户或缺少 `scheduled_job:view` 权限 |

---

## 查询未来执行计划（`GET /api/scheduled-jobs/future`）

### 1. 接口描述
- **功能说明**：展开当前启用（`enabled = 1`）的一次性计划与 Cron 作业在指定时间窗口内的未来触发点（单个 Cron 作业最多展开 100 次），结果带短时读缓存（`scheduled_jobs_future`）。
- **鉴权与权限**：要求角色 >= `Viewer`，且具备 `scheduled_job:view` 权限。
- **限额与约束**：`time_range` 支持 `1h`、`4h`、`12h`、`1d`（默认）、`3d`、`custom`（配合 `start_time`/`end_time`）。传递 `page` 或 `page_size` 时返回分页对象，否则兼容返回数组。`page >= 1`，`page_size` 范围 `1..100`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/scheduled-jobs/future`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `time_range` | Query | 否 | `string` | 时间范围：`1h`、`4h`、`12h`、`1d`、`3d`、`custom`，默认 `"1d"` |
| `start_time` | Query | 否 | `string \| null` | 起始时间 ISO-8601 字符串；省略取当前时间 |
| `end_time` | Query | 否 | `string \| null` | 结束时间 ISO-8601 字符串（仅 `time_range="custom"` 生效） |
| `query` | Query | 否 | `string \| null` | 按作业名称模糊筛选 |
| `page` | Query | 否 | `integer \| null` | 页码，`>= 1` |
| `page_size` | Query | 否 | `integer \| null` | 每页条数，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object \| object[]` | 分页模式下为 `{items, total, page, page_size}`；否则为未来触发项数组（每项含原作业字段及 `job_id`、`run_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/scheduled-jobs/future?time_range=1d&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/scheduled-jobs/future",
    params={'time_range': '1d', 'page': '1', 'page_size': '20'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": "sj-001",
        "job_id": "sj-001",
        "name": "每日配置备份",
        "action_type": "backup",
        "run_at": "2026-12-30T02:00:00"
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 20
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "当前账号没有计划作业资源权限"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `FORBIDDEN` | 未分配租户或缺少 `scheduled_job:view` 权限 |

---

## 创建计划作业（`POST /api/scheduled-jobs`）

### 1. 接口描述
- **功能说明**：创建一个新的定时作业或一次性执行计划。创建前强制校验授权条款（`authorization_grant`）关联工单、脚本发布快照、执行快照哈希一致以及已验证且未消费的审批凭据（禁止跳过审批），并写入审计日志与刷新 APScheduler。
- **鉴权与权限**：要求角色 >= `Operator`，且具备 `scheduled_job:create` 权限；使用管理凭据（`use_admin_creds=true`）需额外具备 `credential:use` 权限。
- **限额与约束**：`job_type="cron"` 仅支持 `backup`、`command`、`inspection`、`script_run`、`server_check`、`health_check`、`bgp_neighbors`、`ospf_neighbors`；禁止 `nsot`、`arp_sweep`；`is_config=true` 必须填 `config_reason`；禁止传 `skip_approval`/`skip_approval_verification`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/scheduled-jobs`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 作业名称，不能为空 |
| `job_type` | Body | 否 | `string` | 作业类型：`cron`（默认）或 `once` |
| `action_type` | Body | 否 | `string` | 动作类型（别名 `action`），默认 `"backup"` |
| `cron_expr` | Body | 条件必选 | `string` | `job_type="cron"` 时必选 |
| `scheduled_at` | Body | 条件必选 | `string` | `job_type="once"` 时必选 |
| `device_scope` | Body | 否 | `string` | 设备范围类型，默认 `"all"`（也可通过 `scope.type` 传入） |
| `device_filter` | Body | 否 | `string` | 设备过滤表达式（也可通过 `scope.filter` 传入） |
| `commands` | Body | 否 | `string` | 直接命令文本；与 `script_id` 互斥 |
| `check_items` | Body | 否 | `string[]` | `action_type="inspection"` 时的巡检项列表，会拼接至 `commands` |
| `script_id` | Body | 否 | `string` | 已发布脚本 ID；仅限 `command`/`script_run` |
| `is_config` | Body | 否 | `boolean` | 是否配置变更模式（仅限 `command`/`script_run`），默认 `false` |
| `config_reason` | Body | 条件必选 | `string` | `is_config=true` 时必选 |
| `use_admin_creds` | Body | 否 | `boolean` | 是否使用管理凭据，默认 `false` |
| `enabled` | Body | 否 | `boolean` | 创建后是否启用，默认 `true` |
| `authorization_grant` | Body | 是 | `object` | 授权条款对象（含关联工单、有效期、最大次数等） |
| `approval_token` | Body | 是 | `string` | 已批准的审批令牌 |
| `approval_code` | Body | 是 | `string` | 审批验证码 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | `{"id": "<job_id>"}` |
| `message` | `string` | `"作业已创建并通过审批"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/scheduled-jobs" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "核心交换机每日备份",
    "job_type": "cron",
    "action_type": "backup",
    "cron_expr": "0 2 * * *",
    "device_scope": "all",
    "authorization_grant": {
      "ticket_source_type": "change_order",
      "ticket_id": "co-001",
      "valid_until": "2027-01-31T00:00:00Z",
      "max_runs": 30,
      "max_targets": 50
    },
    "approval_token": "<approval_token>",
    "approval_code": "<approval_code>"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/scheduled-jobs",
    json_body={'name': '核心交换机每日备份',
     'job_type': 'cron',
     'action_type': 'backup',
     'cron_expr': '0 2 * * *',
     'device_scope': 'all',
     'authorization_grant': {'ticket_source_type': 'change_order',
                             'ticket_id': 'co-001',
                             'valid_until': '2027-01-31T00:00:00Z',
                             'max_runs': 30,
                             'max_targets': 50},
     'approval_token': '<approval_token>',
     'approval_code': '<approval_code>'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {"id": "sj-002"},
  "message": "作业已创建并通过审批"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "创建计划作业必须提供已验证的审批凭据"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_JOB_PAYLOAD` | 名称为空、动作/参数校验失败、试图跳过审批或缺少审批凭据 |
| `403` | `APPROVAL_OR_SCOPE_DENIED` | 缺少 `scheduled_job:create`/`credential:use` 权限，或审批校验/消费失败 |
| `409` | `MANIFEST_MISMATCH` | 审批内容与计划作业执行快照哈希不一致 |

---

## 启停计划作业（`PUT /api/scheduled-jobs/{job_id}/toggle`）

### 1. 接口描述
- **功能说明**：启用或停用指定计划作业。操作需携带针对 `ENABLE`/`DISABLE` 清单的审批凭据；重新启用时额外校验当前授权 Grant 是否仍有效、快照哈希一致、未到期且有剩余执行次数；停用时自动撤销当前活跃 Grant。
- **鉴权与权限**：要求角色 >= `Operator`，且通过 `authorize_job_resource(user, current, "enable" | "disable")` 校验。
- **限额与约束**：禁止跳过审批；授权到期/用尽/撤销时拒绝直接启用，须编辑并重新审批。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/scheduled-jobs/{job_id}/toggle`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 计划作业 ID |
| `enabled` | Body | 否 | `boolean` | 目标启停状态，默认 `true` |
| `approval_token` | Body | 是 | `string` | 审批令牌 |
| `approval_code` | Body | 是 | `string` | 审批验证码 |
| `authorization_grant` | Body | 条件必选 | `object` | 启用时校验的授权条款 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `message` | `string` | `"已更新"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/scheduled-jobs/sj-002/toggle" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "enabled": false,
    "approval_token": "<approval_token>",
    "approval_code": "<approval_code>"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/scheduled-jobs/sj-002/toggle",
    json_body={'enabled': False,
     'approval_token': '<approval_token>',
     'approval_code': '<approval_code>'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "message": "已更新"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "作业授权已撤销、到期或用尽，请编辑作业并重新审批"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_APPROVAL_INPUT` | 缺少审批凭据、清单无效或试图跳过审批 |
| `403` | `FORBIDDEN` | 无启停权限或审批校验失败 |
| `404` | `JOB_NOT_FOUND` | 作业不存在或已删除 |
| `409` | `GRANT_INVALID` | 启用时授权已撤销、哈希不一致、已到期或剩余次数耗尽 |

---

## 删除计划作业（`DELETE /api/scheduled-jobs/{job_id}`）

### 1. 接口描述
- **功能说明**：软删除指定计划作业（置 `enabled=0`、`status='deleted'`、`deleted_at=NOW()`），同时撤销活跃授权 Grant 并刷新调度器。审批凭据可通过 Body 或 Query 传入。
- **鉴权与权限**：要求角色 >= `Operator`，且通过 `authorize_job_resource(user, current, "delete")` 校验。
- **限额与约束**：禁止跳过审批；必须提供对应 `DELETE` 清单的已验证审批凭据。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/scheduled-jobs/{job_id}`
- **请求头**：可选 `Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 计划作业 ID |
| `approval_token` | Query | 否 | `string \| null` | 审批令牌（也可在 Body 中传入） |
| `approval_code` | Query | 否 | `string \| null` | 审批验证码（也可在 Body 中以 `approval_code` 或 `code` 传入） |
| `approval_token` | Body | 否 | `string` | 审批令牌（优先级高于 Query） |
| `approval_code` | Body | 否 | `string` | 审批验证码（兼容别名 `code`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `message` | `string` | `"已删除"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/scheduled-jobs/sj-002" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "approval_token": "<approval_token>",
    "approval_code": "<approval_code>"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete(
    "/api/scheduled-jobs/sj-002",
    json_body={'approval_token': '<approval_token>', 'approval_code': '<approval_code>'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "message": "已删除"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "作业不存在"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_APPROVAL_INPUT` | 缺少审批凭据或试图跳过审批 |
| `403` | `FORBIDDEN` | 无删除权限或审批校验失败 |
| `404` | `JOB_NOT_FOUND` | 作业不存在或已删除 |

---

## 查询单个计划作业详情（`GET /api/scheduled-jobs/{job_id}`）

### 1. 接口描述
- **功能说明**：查询指定计划作业详情（包含已软删除作业的历史记录），对非系统作业附加当前 `authorization_grant` 与 `allowed_actions`（`view` / `update`）。
- **鉴权与权限**：要求角色 >= `Viewer`，且通过 `authorize_job_resource(user, job, "view")` 校验。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/scheduled-jobs/{job_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 计划作业 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 作业详情对象（含 `check_items` 及可选 `authorization_grant`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/scheduled-jobs/sj-001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/scheduled-jobs/sj-001")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "id": "sj-001",
    "name": "每日配置备份",
    "job_type": "cron",
    "action_type": "backup",
    "enabled": 1,
    "status": "approved",
    "check_items": [],
    "authorization_grant": {
      "grant_id": "grant-001",
      "status": "active",
      "allowed_actions": ["view", "update"]
    }
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "作业不存在"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `FORBIDDEN` | 无查看该作业的权限 |
| `404` | `JOB_NOT_FOUND` | 作业不存在 |

---

## 查询计划作业运行记录（`GET /api/scheduled-jobs/{job_id}/runs`）

### 1. 接口描述
- **功能说明**：分页查询指定计划作业（含已软删除作业）的历史运行记录；当用户具备更新权限且记录状态为 `unknown` 时，`allowed_actions` 包含 `"resolve"`。
- **鉴权与权限**：要求角色 >= `Viewer`，且通过 `authorize_job_resource(user, job, "view")` 校验。
- **限额与约束**：`page >= 1`（默认 `1`）；`per_page` 范围 `1..100`（默认 `10`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/scheduled-jobs/{job_id}/runs`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 计划作业 ID |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `per_page` | Query | 否 | `integer` | 每页条数，默认 `10`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | `list_scheduled_job_runs` 返回的分页结果（`items` 每项附带 `allowed_actions: string[]`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/scheduled-jobs/sj-001/runs?page=1&per_page=10" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/scheduled-jobs/sj-001/runs", params={'page': '1', 'per_page': '10'})
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": "run-001",
        "job_id": "sj-001",
        "status": "succeeded",
        "allowed_actions": []
      }
    ],
    "total": 1,
    "page": 1,
    "per_page": 10
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "作业不存在"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `FORBIDDEN` | 无查看该作业的权限 |
| `404` | `JOB_NOT_FOUND` | 作业不存在 |

---

## 人工裁定未知状态运行记录（`POST /api/scheduled-jobs/{job_id}/runs/{run_id}/resolve`）

### 1. 接口描述
- **功能说明**：对状态为 `unknown` 的计划作业运行记录登记人工核验结果（`outcome` 与 `note`），并写入 `SCHEDULED_JOB_RUN_RESOLVED` 审计事件。
- **鉴权与权限**：要求角色 >= `Operator`，且通过 `authorize_job_resource(user, job, "update")` 校验。
- **限额与约束**：已删除作业不允许修改运行记录。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/scheduled-jobs/{job_id}/runs/{run_id}/resolve`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 计划作业 ID |
| `run_id` | Path | 是 | `string` | 运行记录 ID |
| `outcome` | Body | 是 | `string` | 人工裁定结果 |
| `note` | Body | 否 | `string` | 核验备注说明 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `run` | `object` | 序列化后的运行记录对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/scheduled-jobs/sj-001/runs/run-001/resolve" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"outcome": "succeeded", "note": "已核对设备侧备份文件存在"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/scheduled-jobs/sj-001/runs/run-001/resolve",
    json_body={'outcome': 'succeeded', 'note': '已核对设备侧备份文件存在'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "run": {
    "id": "run-001",
    "job_id": "sj-001",
    "status": "succeeded"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "作业已删除，不能再修改运行记录"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `FORBIDDEN` | 无修改该作业的权限 |
| `404` | `JOB_NOT_FOUND` | 作业不存在 |
| `409` | `RUN_RESOLVE_CONFLICT` | 作业已删除，或运行记录状态/参数不满足裁定要求（`ValueError` 映射为 409） |

---

## 更新计划作业（`PUT /api/scheduled-jobs/{job_id}`）

### 1. 接口描述
- **功能说明**：仅在拟修改操作清单通过独立审批校验后更新计划作业，重新生成 `authorization_manifest_hash` 与新授权 Grant，写入 `SCHEDULED_JOB_UPDATED` 审计日志并刷新调度器。
- **鉴权与权限**：要求角色 >= `Operator`，且通过 `authorize_job_resource(user, current, "update")` 校验；若启用 `use_admin_creds`，额外校验 `credential:use`。
- **限额与约束**：禁止跳过审批；动作/脚本/配置原因约束同创建接口。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/scheduled-jobs/{job_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 计划作业 ID |
| `approval_token` | Body | 是 | `string` | 对应 `UPDATE` 清单的审批令牌 |
| `approval_code` | Body | 是 | `string` | 审批验证码 |
| `authorization_grant` | Body | 是 | `object` | 授权条款对象 |
| `name` | Body | 否 | `string` | 作业名称 |
| `job_type` | Body | 否 | `string` | 作业类型（`cron` / `once`） |
| `action_type` | Body | 否 | `string` | 动作类型 |
| `cron_expr` | Body | 否 | `string` | Cron 表达式 |
| `scheduled_at` | Body | 否 | `string` | 一次性执行时间 |
| `device_scope` | Body | 否 | `string` | 设备范围类型 |
| `device_filter` | Body | 否 | `string` | 设备过滤表达式 |
| `commands` | Body | 否 | `string` | 直接命令文本 |
| `script_id` | Body | 否 | `string` | 已发布脚本 ID |
| `is_config` | Body | 否 | `boolean` | 是否配置变更模式 |
| `config_reason` | Body | 否 | `string` | 配置变更原因 |
| `use_admin_creds` | Body | 否 | `boolean` | 是否使用管理凭据 |
| `enabled` | Body | 否 | `boolean` | 是否启用 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `message` | `string` | `"作业已成功更新（工单审批已校验）"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/scheduled-jobs/sj-002" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "cron_expr": "0 3 * * *",
    "authorization_grant": {
      "ticket_source_type": "change_order",
      "ticket_id": "co-002",
      "valid_until": "2027-02-28T00:00:00Z",
      "max_runs": 30,
      "max_targets": 50
    },
    "approval_token": "<approval_token>",
    "approval_code": "<approval_code>"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/scheduled-jobs/sj-002",
    json_body={'cron_expr': '0 3 * * *',
     'authorization_grant': {'ticket_source_type': 'change_order',
                             'ticket_id': 'co-002',
                             'valid_until': '2027-02-28T00:00:00Z',
                             'max_runs': 30,
                             'max_targets': 50},
     'approval_token': '<approval_token>',
     'approval_code': '<approval_code>'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "message": "作业已成功更新（工单审批已校验）"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "修改计划作业必须提供已验证的审批凭据"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_JOB_UPDATE` | 试图跳过审批、缺少审批凭据或清单/动作校验失败 |
| `403` | `FORBIDDEN` | 无修改权限或审批校验失败 |
| `404` | `JOB_NOT_FOUND` | 作业不存在或已删除 |

---

## 校验脚本语法、风险与输出契约（`POST /api/scripts/validate`）

### 1. 接口描述
- **功能说明**：对 Python/Shell/CLI 脚本执行静态语法检查、高/中危命令风险扫描（`rm -rf`、`mkfs`、`dd of=/dev/`、`reboot`、`reset saved-configuration` 等），并可选根据 `output_contract` 校验样例输出（`json`、`key_value`、`numeric`、关键字与正则）。
- **鉴权与权限**：要求角色 >= `Operator` 且具备有效 `automation` 模块许可证（Fail Closed）。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/scripts/validate`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `content` | Body | 是 | `string` | 脚本内容 |
| `script_type` | Body | 否 | `string` | 脚本类型：`shell`（默认）、`python`、`cli` |
| `sample_output` | Body | 否 | `string \| null` | 样例输出文本（与 `output_contract` 同时传入时触发输出契约校验） |
| `output_contract` | Body | 否 | `object \| null` | 输出契约：`format`（`any`/`json`/`key_value`/`numeric`）、`must_contain`、`must_not_contain`、`regex` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `valid` | `boolean` | 语法及输出契约（若启用）是否全部通过 |
| `syntax_errors` | `string[]` | 语法错误列表 |
| `syntax_warnings` | `string[]` | 语法建议/告警列表 |
| `risk_level` | `string` | 风险等级：`low`、`medium`、`high` |
| `risk_findings` | `string[]` | 命中的风险项描述列表 |
| `output_validation` | `object \| null` | 输出契约校验结果 `{passed: boolean, checks: object[]}`，未启用时为 `null` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/scripts/validate" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "script_type": "shell",
    "content": "#!/bin/bash\necho \"CPU:42.5\"",
    "sample_output": "CPU:42.5",
    "output_contract": {"format": "numeric"}
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/scripts/validate",
    json_body={'script_type': 'shell',
     'content': '#!/bin/bash\necho "CPU:42.5"',
     'sample_output': 'CPU:42.5',
     'output_contract': {'format': 'numeric'}},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "valid": true,
  "syntax_errors": [],
  "syntax_warnings": [],
  "risk_level": "low",
  "risk_findings": [],
  "output_validation": {
    "passed": true,
    "checks": [{"rule": "纯数值指标校验", "passed": true, "detail": "提取到数值：42.5"}]
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "LICENSE_MODULE_DISABLED",
    "module": "automation",
    "reason": "license_revoked",
    "policy_revision": 12,
    "message": "Automation entitlement is not active or does not permit this operation"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | 自动化模块许可证未激活或校验失败 |
| `403` | `DEVICE_PROTOCOL_DENIED` | 当前许可证策略不允许该协议/操作 |

---

## 查询脚本列表（`GET /api/scripts`）

### 1. 接口描述
- **功能说明**：按关键字、平台/平台组、分类、类型、状态和目标域筛选脚本库，每条记录自动附带 `risk_level` 与 `risk_findings` 风险扫描结果。
- **鉴权与权限**：要求角色 >= `Viewer`，具备 `automation` 许可证及 `script:view` 租户资源权限。
- **限额与约束**：未传 `page` 时返回数组；传入 `page` 时返回分页对象，`page >= 1`，`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/scripts`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 按 ID、名称或描述模糊搜索，默认 `""` |
| `platform` | Query | 否 | `string` | 平台名或平台组（`linux`/`cisco`/`huawei`/`h3c`/`juniper`/`arista`/`ruijie`），默认 `""` |
| `category` | Query | 否 | `string` | 脚本分类（支持 `inspection`、`system` 等），默认 `""` |
| `script_type` | Query | 否 | `string` | 脚本类型（如 `shell`、`python`、`cli`），默认 `""` |
| `status` | Query | 否 | `string` | 脚本状态（`draft`/`pending_audit`/`released`/`rejected`），默认 `""` |
| `domain` | Query | 否 | `string` | 目标域：`network` 或 `server`，默认 `""` |
| `page` | Query | 否 | `integer \| null` | 页码，`>= 1`；省略则返回全量数组 |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：
  - 未分页：脚本对象数组 `object[]`（每项含 `risk_level`、`risk_findings`）。
  - 分页模式：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 脚本记录列表（含风险扫描字段） |
| `total` | `integer` | 总记录数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数（至少为 1） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/scripts?platform=h3c&status=released&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/scripts",
    params={'platform': 'h3c', 'status': 'released', 'page': '1', 'page_size': '20'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "items": [
    {
      "id": "h3c_iface_check",
      "name": "H3C 接口检查",
      "platform": "h3c_comware",
      "script_type": "cli",
      "status": "released",
      "risk_level": "low",
      "risk_findings": []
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
  "detail": {
    "code": "LICENSE_MODULE_DISABLED",
    "module": "automation",
    "reason": "license_revoked",
    "policy_revision": 12,
    "message": "Automation entitlement is not active or does not permit this operation"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | 自动化模块许可证未激活 |
| `403` | `FORBIDDEN` | 缺少 `script:view` 权限或未绑定租户 |

---

## 查询脚本审批人列表（`GET /api/scripts/approvers`）

### 1. 接口描述
- **功能说明**：查询当前租户内所有状态为 `active` 且同时具备 `script:approve` 与 `script:publish` 权限的候选脚本审批人。
- **鉴权与权限**：要求角色 >= `Operator`，具备 `automation` 许可证及 `script:submit` 租户资源权限。
- **限额与约束**：租户隔离启用时仅返回同租户账号。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/scripts/approvers`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 候选审批人列表，每项含 `id`、`username`、`role` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/scripts/approvers" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/scripts/approvers")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "items": [
    {"id": "u-reviewer-1", "username": "net_reviewer", "role": "Administrator"}
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "当前账号未绑定租户"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | 自动化模块许可证未激活 |
| `403` | `FORBIDDEN` | 未绑定租户或缺少 `script:submit` 权限 |

---

## 创建脚本（`POST /api/scripts`）

### 1. 接口描述
- **功能说明**：新建脚本草稿（`draft`）或直接提交独立审批（`pending_audit`）。禁止直接创建为 `released`；提交审批时强制验证审批人非本人、脚本非空且语法无错误，并锁定 `content_sha256` 快照。
- **鉴权与权限**：要求角色 >= `Operator`，具备写权限的 `automation` 许可证及 `script:create`（提交审批时另需 `script:submit`）。
- **限额与约束**：`id` 仅允许 `^[a-zA-Z0-9_\-]+$`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/scripts`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `id` | Body | 是 | `string` | 脚本标识码，仅限字母、数字、下划线和连字符 |
| `name` | Body | 是 | `string` | 脚本名称 |
| `platform` | Body | 否 | `string \| null` | 适用平台 |
| `description` | Body | 否 | `string \| null` | 描述信息 |
| `content` | Body | 条件必选 | `string` | 脚本内容（提交审批时不能为空） |
| `script_type` | Body | 否 | `string` | 脚本类型，默认 `"shell"` |
| `category` | Body | 否 | `string` | 脚本分类，默认 `"custom"` |
| `version` | Body | 否 | `string` | 版本号，默认 `"v1.0.0"` |
| `status` | Body | 否 | `string` | 初始状态：`draft`（默认）或 `pending_audit` |
| `approver_username` | Body | 条件必选 | `string` | `status="pending_audit"` 时必选，不能为提单人本人 |
| `parent_script_id` | Body | 否 | `string` | 父脚本 ID（衍生新版本时可选） |
| `tenant_id` | Body | 否 | `string` | 租户 ID（仅全局管理员可指定他租户） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `id` | `string` | 新建脚本 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/scripts" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "id": "linux_uptime_check",
    "name": "Linux 运行时长检查",
    "platform": "linux",
    "script_type": "shell",
    "content": "#!/bin/bash\nuptime",
    "status": "draft"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/scripts",
    json_body={'id': 'linux_uptime_check',
     'name': 'Linux 运行时长检查',
     'platform': 'linux',
     'script_type': 'shell',
     'content': '#!/bin/bash\nuptime',
     'status': 'draft'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "id": "linux_uptime_check"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "标识码(Code ID)仅支持英文、数字和下划线"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_SCRIPT` | 标识码非法、缺少审批人、内容为空或语法错误 |
| `403` | `FORBIDDEN` | 许可证未激活、直接设 `released`、自审回避或权限不足 |
| `409` | `SCRIPT_EXISTS` | 脚本 ID 唯一键冲突 |
| `500` | `CREATE_FAILED` | 数据库写入异常 |

---

## 更新或审批脚本（`PUT /api/scripts/{script_id}`）

### 1. 接口描述
- **功能说明**：承担草稿/驳回脚本编辑、提交审批（`draft`/`rejected` → `pending_audit`）以及指定审批人批准/驳回（`pending_audit` → `released`/`rejected`）。已发布脚本（`released`）不可修改；待审批期间内容不可篡改且校验 `content_sha256`。
- **鉴权与权限**：要求角色 >= `Operator` 且具备写权限 `automation` 许可证。草稿阶段需为提交人或租户管理员（`script:edit_draft`）；审批阶段必须为指定 `approver_id`（`script:approve`，批准发布另需 `script:publish`）。
- **限额与约束**：`rejected_reason` 截断为最大 2000 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/scripts/{script_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `script_id` | Path | 是 | `string` | 脚本 ID |
| `status` | Body | 否 | `string` | 目标状态（草稿阶段：`draft`/`pending_audit`；待审阶段：`released`/`rejected`） |
| `name` | Body | 否 | `string` | 脚本名称（仅草稿/驳回阶段） |
| `platform` | Body | 否 | `string` | 适用平台 |
| `description` | Body | 否 | `string` | 描述信息 |
| `content` | Body | 否 | `string` | 脚本内容（待审阶段不可变更） |
| `script_type` | Body | 否 | `string` | 脚本类型 |
| `category` | Body | 否 | `string` | 脚本分类 |
| `version` | Body | 否 | `string` | 版本号 |
| `approver_username` | Body | 条件必选 | `string` | 提交审批时必选 |
| `rejected_reason` | Body | 否 | `string` | 驳回原因（最长 2000 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/scripts/linux_uptime_check" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "status": "released"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/scripts/linux_uptime_check", json_body={'status': 'released'})
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "已发布脚本不可修改；请以新脚本 ID 提交新版本"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_SCRIPT` | 提交审批缺少审批人、内容为空或语法错误 |
| `403` | `FORBIDDEN` | 非提交人/管理员编辑草稿、非指定审批人审批或试图跳过审批直接发布 |
| `404` | `SCRIPT_NOT_FOUND` | 脚本不存在或超出租户范围 |
| `409` | `SCRIPT_STATE_CONFLICT` | 已发布不可修改、待审内容与快照哈希不符或状态流转非法 |
| `500` | `UPDATE_FAILED` | 数据库更新异常 |

---

## 删除脚本（`DELETE /api/scripts/{script_id}`）

### 1. 接口描述
- **功能说明**：物理删除指定脚本记录并写入 `SCRIPT_DELETE` 高危审计日志。
- **鉴权与权限**：要求角色 >= `Administrator`，具备写权限 `automation` 许可证及 `script:delete` 租户资源权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/scripts/{script_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `script_id` | Path | 是 | `string` | 脚本 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/scripts/linux_uptime_check" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/scripts/linux_uptime_check")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Script not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `FORBIDDEN` | 非管理员、许可证未激活或缺少 `script:delete` 权限 |
| `404` | `SCRIPT_NOT_FOUND` | 脚本不存在或超出租户范围 |

---

## 执行受控命令或已审批变更工单（`POST /api/execute`）

### 1. 接口描述
- **功能说明**：双模式受控执行接口：
  1. **只读平台动作查询模式**（未传 `change_ticket`/`order_number`）：拒绝 `isConfig=true`、`approval_token`、`script_id` 与 `#!` Shell 脚本，仅允许执行已绑定至平台注册表已发布只读动作的命令。
  2. **变更工单实施模式**（传入 `change_ticket` 或 `order_number` 且 `isConfig=true`）：严格校验工单处于 `implementing` 状态、实施人身份、终审回避、审批快照哈希、单次执行令牌、MFA、时间窗口与设备/命令精确匹配，批内实时检测许可证（撤销则暂停剩余设备并返回 `paused_license`）。
- **鉴权与权限**：要求角色 >= `Operator` 且具备 `automation` 许可证。配置变更模式另需 `pam:intervene`、`command:execute` 及显式执行 profile；`auth_role="admin"` 需管理员角色与 `credential:use`。
- **限额与约束**：单次最多 **200** 台去重设备；`auth_role` 仅允许 `normal` 或 `admin`（禁用自动凭据降级）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/execute`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 条件必选 | `string` | 单设备 ID（会合并到 `device_ids` 首位） |
| `device_ids` | Body | 条件必选 | `string[]` | 目标设备 ID 数组（去重后 `1..200` 台；兼容 JSON 字符串数组） |
| `command` | Body | 是 | `string \| string[]` | 命令文本（多行字符串）或命令字符串数组 |
| `auth_role` | Body | 否 | `string` | 凭据角色：`normal`（默认）或 `admin`（别名 `role`） |
| `isConfig` | Body | 否 | `boolean` | 是否为配置变更，默认 `false`（工单模式必须为 `true`） |
| `change_ticket` | Body | 否 | `string` | 变更工单号（别名 `order_number`） |
| `task_name` | Body | 否 | `string` | 任务展示名称（只读模式），默认 `"Published Platform Action Query"` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：
  - 单设备只读模式：`{status, output, commands, policy_revision?}`
  - 多设备只读模式或变更工单模式：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | `completed`、`partial_failure` 或 `paused_license` |
| `results` | `object` | 以 `device_id` 为键的结果映射，含 `status`、`output`、`commands`（中断时含 `reason`、`policy_revision`） |
| `policy_revision` | `integer` | 仅批内许可证撤销中断时返回 |

### 5. 调用示例
- **请求示例（只读平台动作）**：
```bash
curl -sS -X POST "https://<nexora-host>/api/execute" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "device_ids": ["dev-01"],
    "command": "display version",
    "auth_role": "normal"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/execute",
    json_body={'device_ids': ['dev-01'], 'command': 'display version', 'auth_role': 'normal'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "status": "success",
  "output": "H3C Comware Software...",
  "commands": [
    {
      "command": "display version",
      "action_code": "system.version",
      "success": true,
      "output": "H3C Comware Software...",
      "records": [],
      "parse_status": "parsed",
      "error": ""
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "配置变更必须通过已批准并进入实施阶段的变更工单执行"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_EXECUTE_PAYLOAD` | 设备列表为空/重复/超 200 台、无命令、`auth_role` 非法或工单模式未声明 `isConfig` |
| `403` | `EXECUTION_FORBIDDEN` | 许可证未激活/协议不允许、禁止直接跑脚本/变更、命令未绑定已发布动作或无权操作 |
| `404` | `NOT_FOUND` | 目标设备或变更工单不存在 |
| `409` | `CHANGE_ORDER_CONFLICT` | 工单状态非 `implementing`、快照失配/过期、令牌已消费、命令或设备范围不一致 |

---

## 查询配置审批人及验证方式（`GET /api/config-approval/approvers`）

### 1. 接口描述
- **功能说明**：列出当前租户内可用于配置/计划作业/告警规则审批的候选审批人及其支持的验证渠道（排除申请人本人）。
- **鉴权与权限**：要求角色 >= `Operator`，具备 `automation` 许可证及有效用户 ID。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-approval/approvers`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object[]` | `list_approvers_with_methods` 返回的审批人及验证方式列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-approval/approvers" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-approval/approvers")
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "data": [
    {"username": "sec_approver", "methods": ["feishu"]}
  ]
}
```
- **失败响应示例（401）**：
```json
{
  "detail": "Authenticated user ID is unavailable"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `401` | `UNAUTHENTICATED` | 当前会话缺少有效用户 ID |
| `403` | `LICENSE_MODULE_DISABLED` | 自动化模块许可证未激活 |

---

## 发起配置/作业/告警规则审批请求（`POST /api/config-approval/request`）

### 1. 接口描述
- **功能说明**：构建并绑定待批准操作清单（`operation_manifest`），向指定审批人发送审批验证码（默认渠道 `feishu`），返回一次性 `approval_token` 与审批序号。
- **鉴权与权限**：要求角色 >= `Operator`，具备写权限 `automation` 许可证；涉及计划作业时校验对应资源操作权限与工单关联权限。
- **限额与约束**：`approval_type` 仅支持 `config`、`scheduled_job`、`scheduled_job_delete`、`execution_plan`、`alert_rule`、`alert_rule_delete`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-approval/request`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `approval_type` | Body | 否 | `string` | 审批业务类型，默认 `"config"` |
| `approver_username` | Body | 是 | `string` | 审批人用户名 |
| `operation_manifest` | Body | 是 | `object` | 非空的待批准操作清单对象 |
| `authorization_grant` | Body | 条件必选 | `object` | 计划作业 `CREATE`/`UPDATE`/`ENABLE` 操作时必选，须与清单内一致 |
| `config_reason` | Body | 否 | `string` | 变更/申请原因 |
| `device_hostname` | Body | 否 | `string` | 目标设备主机名摘要 |
| `command_preview` | Body | 否 | `string` | 命令预览摘要 |
| `extra_fields` | Body | 否 | `object \| null` | 附加展示字段 |
| `verification_method` | Body | 否 | `string` | 验证渠道，默认 `"feishu"` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `approval_token` | `string` | 审批令牌 |
| `approval_type` | `string` | 审批业务类型 |
| `approval_seq` | `string \| integer \| null` | 审批序号 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-approval/request" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "approval_type": "config",
    "approver_username": "sec_approver",
    "config_reason": "调整端口描述",
    "operation_manifest": {"operation": "CONFIG_CHANGE", "target": "198.51.100.11"},
    "verification_method": "feishu"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-approval/request",
    json_body={'approval_type': 'config',
     'approver_username': 'sec_approver',
     'config_reason': '调整端口描述',
     'operation_manifest': {'operation': 'CONFIG_CHANGE', 'target': '198.51.100.11'},
     'verification_method': 'feishu'},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true,
  "approval_token": "<approval_token>",
  "approval_type": "config",
  "approval_seq": 1001
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "审批申请必须包含待批准操作清单"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_APPROVAL_REQUEST` | 业务类型不支持、清单缺失/非法、授权条款不一致或发送审批失败 |
| `403` | `FORBIDDEN` | 许可证未激活或对目标计划作业无操作权限 |
| `404` | `JOB_NOT_FOUND` | 计划作业审批所引用的作业不存在 |
| `409` | `SCRIPT_SNAPSHOT_INVALID` | 关联脚本未发布或快照校验失败 |

---

## 校验配置审批验证码（`POST /api/config-approval/verify`）

### 1. 接口描述
- **功能说明**：根据 `approval_type` 与 `operation_manifest` 重新计算绑定哈希，校验 `approval_token` 与 `code` 是否有效且与操作清单精确匹配（不消费令牌）。
- **鉴权与权限**：要求角色 >= `Operator` 且具备写权限 `automation` 许可证。
- **限额与约束**：`approval_type` 不能为空。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-approval/verify`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `approval_type` | Body | 是 | `string` | 审批业务类型 |
| `approval_token` | Body | 是 | `string` | 审批令牌 |
| `code` | Body | 是 | `string` | 审批验证码 |
| `operation_manifest` | Body | 是 | `object` | 待批准操作清单对象 |
| `authorization_grant` | Body | 条件必选 | `object` | 计划作业 `CREATE`/`UPDATE`/`ENABLE` 操作时必选 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 校验通过返回 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-approval/verify" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "approval_type": "config",
    "approval_token": "<approval_token>",
    "code": "<approval_code>",
    "operation_manifest": {"operation": "CONFIG_CHANGE", "target": "198.51.100.11"}
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-approval/verify",
    json_body={'approval_type': 'config',
     'approval_token': '<approval_token>',
     'code': '<approval_code>',
     'operation_manifest': {'operation': 'CONFIG_CHANGE', 'target': '198.51.100.11'}},
)
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "success": true
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "审批类型不能为空"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `VERIFICATION_FAILED` | 审批类型为空、清单非法、令牌/验证码无效或哈希不匹配 |
| `403` | `FORBIDDEN` | 许可证未激活或无目标作业权限 |
| `404` | `JOB_NOT_FOUND` | 关联计划作业不存在 |
| `409` | `SCRIPT_SNAPSHOT_INVALID` | 关联脚本快照校验失败 |

---

## ICMP Ping 探测设备（`POST /api/devices/ping`）

### 1. 接口描述
- **功能说明**：使用 `ping3` 对指定 IPv4/IPv6 地址执行一次 2 秒超时的 ICMP Ping 探测，返回往返耗时毫秒值。
- **鉴权与权限**：要求角色 >= `Operator`，且具备 `monitoring` 或 `automation` 模块任一有效许可证（Fail Closed）。
- **限额与约束**：仅接受经 `ipaddress.ip_address` 校验的合法 IP 字面量，不接受域名；超时固定 `2` 秒。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/ping`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `ip_address` | Body | 是 | `string` | 合法 IPv4 或 IPv6 地址字面量 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 成功时为 `"success"`，探测无响应/失败时 HTTP `500` 且为 `"error"` |
| `output` | `string` | 仅成功时返回，格式 `"Time: <ms>ms"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/ping" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"ip_address": "198.51.100.11"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/devices/ping", json_body={'ip_address': '198.51.100.11'})
print(resp.data)
```
- **成功响应示例（200）**：
```json
{
  "status": "success",
  "output": "Time: 1.42ms"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "Valid IP address is required"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `INVALID_IP` | 缺少或非法的 IP 地址 |
| `403` | `LICENSE_MODULE_DISABLED` | 缺少 `monitoring` 与 `automation` 任一有效许可证 |
| `500` | `PING_FAILED` | ICMP Ping 无响应或超时（返回 `{"status": "error"}`） |
