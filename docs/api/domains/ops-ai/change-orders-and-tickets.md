# 变更工单与统一工单接口文档

本文件覆盖 Nexora 内部平台 **变更工单（Change Orders）**（25 个接口）与 **故障工单 / 统一工单 / 服务目录 / 服务申请 / SLA（Tickets & Service Requests）**（24 个接口），共 **49 个**挂载在 `/api` 前缀下的接口。

公共鉴权方式（用户会话 / JWT Bearer Token、租户与 RBAC 资源范围校验）、分页与响应约定见 [authentication.md](../../authentication.md)；公共 HTTP 错误码与错误处理约定见 [error-codes.md](../../error-codes.md)。

> **模块分组**：
> 1. [变更工单核心管理（11 个接口）](#一变更工单核心管理)
> 2. [变更工单流转、责任分配、验证与复核（4 个接口）](#二变更工单流转责任分配验证与复核)
> 3. [变更工单附件与控制表（4 个接口）](#三变更工单附件与控制表)
> 4. [变更工单模板与收藏（6 个接口）](#四变更工单模板与收藏)
> 5. [故障工单（4 个接口）](#五故障工单)
> 6. [工单责任组与成员管理（7 个接口）](#六工单责任组与成员管理)
> 7. [统一工单查询与统计（2 个接口）](#七统一工单查询与统计)
> 8. [服务目录、工作日历与 SLA 策略（7 个接口）](#八服务目录工作日历与-sla-策略)
> 9. [服务申请与关联变更单（4 个接口）](#九服务申请与关联变更单)

> **关键业务约定**：
> - 变更工单号格式：`BG` + `YYYYMMDD` + 4 位顺序号（例如 `BG202603280001`）。
> - 变更工单合法状态集合：`draft`、`initial_review`、`final_review`、`approved`、`implementing`、`completed`、`implementation_review`、`implementation_result_review`、`rollback_in_progress`、`rolled_back`、`rejected`、`failed`、`cancelled`、`pending`、`executing`。
> - 变更窗口无显式时区时按 `Asia/Shanghai` 解析；审批快照版本 `APPROVAL_SNAPSHOT_VERSION = 2`。
> - 故障工单号格式：`INC-YYYYMMDD-<8位UUID大写>`；服务申请号格式：`SR-YYYYMMDD-<8位UUID大写>`。

---

## 一、变更工单核心管理

## 获取变更工单统计汇总（`GET /api/change-orders/summary`）

### 1. 接口描述
- **功能说明**：统计当前用户在授权租户及可见范围内的变更工单总数、按状态/优先级/类型分布、个人待办数、组待办数与收藏数。
- **鉴权与权限**：最低角色 `Viewer`；要求租户分配（全局管理员除外，租户隔离启用时）以及 `pam:view` 与 `change_order:view` 资源范围权限。`role_profile == "Change Requester"` 时仅统计本人作为申请人的工单（`group_todo_count` 恒为 `0`）。
- **限额与约束**：无分页；`my_todo_count` 与列表接口使用同一套待办谓词。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/change-orders/summary`
- **请求头**：无特有请求头（认证头见 [authentication.md](../../authentication.md)）。

### 3. 输入参数
无路径、查询或请求体参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 统计汇总对象，见下表 |
| `data.total` | `integer` | 可见工单总数 |
| `data.by_status` | `object` | 按 `status` 分组的计数映射（键为状态名，值为整数） |
| `data.by_priority` | `object` | 按 `priority` 分组的计数映射 |
| `data.by_type` | `object` | 按 `order_type` 分组的计数映射 |
| `data.my_todo_count` | `integer` | 当前用户个人待办工单数 |
| `data.group_todo_count` | `integer` | 当前用户所属审核组未指派待办工单数（`Change Requester` 为 `0`） |
| `data.bookmarked_count` | `integer` | 当前用户收藏的可见工单数 |
| `scope` | `object` | 统计范围说明，固定 `{"kind": "authorized_change_orders"}` |
| `as_of` | `string` | 统计生成时间（ISO-8601 UTC，精确到秒） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/change-orders/summary" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/change-orders/summary")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "total": 42,
    "by_status": { "draft": 5, "initial_review": 4, "approved": 8, "completed": 25 },
    "by_priority": { "low": 10, "medium": 22, "high": 8, "critical": 2 },
    "by_type": { "config_change": 38, "emergency": 4 },
    "my_todo_count": 3,
    "group_todo_count": 2,
    "bookmarked_count": 6
  },
  "scope": { "kind": "authorized_change_orders" },
  "as_of": "2026-12-29T06:00:00+00:00"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "A tenant assignment is required"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `A tenant assignment is required` | 启用租户隔离时非全局管理员账号未绑定租户 |

---

## 获取变更工单可选指派人员（`GET /api/change-orders/assignment-options`）

### 1. 接口描述
- **功能说明**：查询当前租户下状态为 `active` 的用户列表及其变更审核组信息，用于前端指派初审人、终审人、实施人或复核人。
- **鉴权与权限**：最低角色 `Viewer`；要求具备 `change_order:create` 或 `change_order:view` 权限。全局管理员可跨租户查看，其余用户仅返回本租户（空租户回落 `tenant-default`）用户。
- **限额与约束**：按 `username` 升序返回全部启用账号，不分页。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/change-orders/assignment-options`
- **请求头**：无特有请求头。

### 3. 输入参数
无路径、查询或请求体参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object[]` | 启用用户列表，元素结构如下 |
| `data[].id` | `string` | 用户 ID |
| `data[].username` | `string` | 用户名 |
| `data[].role` | `string` | 角色（如 `Administrator`、`Operator`、`Viewer`） |
| `data[].role_profile` | `string` | 角色画像（如 `Change Requester`、`System Administrator` 等） |
| `data[].status` | `string` | 账号状态（固定过滤 `active`） |
| `data[].group_name` | `string` | 所属用户组名称 |
| `data[].display_name` | `string` | 展示名称 |
| `data[].change_groups` | `string[]` | 所属变更审核组集合（如 `initial_reviewer`、`final_approver`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/change-orders/assignment-options" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/change-orders/assignment-options")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "usr_01",
      "username": "alice",
      "role": "Administrator",
      "role_profile": "System Administrator",
      "status": "active",
      "group_name": "NetOps",
      "display_name": "Alice",
      "change_groups": ["initial_reviewer", "final_approver"]
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permission to view change order assignees"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `A tenant assignment is required` | 启用租户隔离时非全局管理员账号未绑定租户 |
| `403` | `Insufficient permission to view change order assignees` | 既无 `change_order:create` 也无 `change_order:view` 权限 |

---

## 查询变更工单列表（`GET /api/change-orders`）

### 1. 接口描述
- **功能说明**：按状态、优先级、类型、关键词、时间窗口、待办视图、审核组待办、收藏及参与关系分页查询变更工单列表；支持 `mode=summary` 紧凑载荷。
- **鉴权与权限**：最低角色 `Viewer`；要求租户分配（全局管理员除外）以及 `pam:view` 与 `change_order:view` 权限。`Change Requester` 仅可查看本人申请的工单，或在查询个人待办/业务验证待办（且未传 `my_drafts`/`my_participated`/`group_todo`）时自动收敛为本人个人待办视角。
- **限额与约束**：`page >= 1`（默认 `1`），`page_size` 范围 `1..100`（默认 `20`）。`my_drafts` 优先级高于 `my_participated`，后者高于 `my_todo`。时间范围过滤不支持非法日期/时间格式。`mode=summary` 时 `description`、`rollback_plan`、`target_devices`、`commands`、`command_template`、`result_detail`、`control_sheet_attachments` 返回空值/空集合以减小载荷。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/change-orders`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小值 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `status` | Query | 否 | `string` | 按工单状态筛选，默认 `""` |
| `priority` | Query | 否 | `string` | 按优先级筛选，默认 `""` |
| `search` | Query | 否 | `string` | 模糊搜索 `order_number`、`title` 或 `description`（默认 `""`） |
| `requester` | Query | 否 | `string` | 按申请人用户名筛选，默认 `""` |
| `assignee` | Query | 否 | `string` | 按初审人、终审人、实施人或业务确认人筛选，默认 `""` |
| `bookmarked` | Query | 否 | `string` | 按收藏用户 `user_id` 筛选，默认 `""` |
| `my_todo` | Query | 否 | `string` | 按用户名筛选个人待办（默认 `""`）；匹配行附带 `todo_kind` 字段 |
| `group_todo` | Query | 否 | `string` | 按逗号分隔的审核组（`initial_reviewer`/`final_approver`）筛选未指派组待办，自动排除本人申请 |
| `my_participated` | Query | 否 | `string` | 按用户名筛选本人参与的工单，默认 `""` |
| `my_drafts` | Query | 否 | `string` | 按申请人用户名严格筛选 `status='draft'` 的草稿（不含 `rejected`），默认 `""` |
| `order_type` | Query | 否 | `string` | 按工单类型筛选（如 `config_change`、`emergency`），默认 `""` |
| `created_from` | Query | 否 | `string` | `created_at >=` 过滤下界（日期或 ISO 时间，默认 UTC） |
| `created_to` | Query | 否 | `string` | `created_at <=` 过滤上界（日期按 `23:59:59` 补齐） |
| `completed_from` | Query | 否 | `string` | `actual_end >=` 过滤下界 |
| `completed_to` | Query | 否 | `string` | `actual_end <=` 过滤上界 |
| `scheduled_from` | Query | 否 | `string` | `scheduled_start >=` 过滤下界（无时区默认 `Asia/Shanghai`） |
| `scheduled_to` | Query | 否 | `string` | `scheduled_end <=` 过滤上界（无时区默认 `Asia/Shanghai`） |
| `my_todo_kind` | Query | 否 | `string` | 细分 `my_todo` 桶：`review`、`implement`、`business_verification`、`modify`、`personal` 或空 |
| `mode` | Query | 否 | `string` | 传 `summary` 时返回紧凑列表字段 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object[]` | 变更工单对象数组（按 `created_at DESC, id DESC` 排序）；含 `id`、`order_number`、`title`、`description`、`incident_id`、`order_type`、`priority`、`status`、`requester_id`、`requester_username`、`approver_id`、`approver_username`、`initial_reviewer_id`、`initial_reviewer_username`、`final_approver_id`、`final_approver_username`、`assigned_initial_reviewer_id`、`assigned_initial_reviewer_username`、`assigned_final_approver_id`、`assigned_final_approver_username`、`command_template`、`target_devices`、`commands`、`rollback_plan`、`risk_level`、`scheduled_start`、`scheduled_end`、`actual_start`、`actual_end`、`authorization_exempt`、`control_sheet`、`control_sheet_attachments`、`result_detail`、`tenant_id`、`created_at`、`updated_at` 等；命中 `my_todo`/`group_todo` 时附带 `todo_kind` |
| `total` | `integer` | 满足条件的总记录数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/change-orders?page=1&page_size=20&status=initial_review&mode=summary" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/change-orders",
    params={"page": "1", "page_size": "20", "status": "initial_review", "mode": "summary"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "co_01",
      "order_number": "BG202612290001",
      "title": "核心交换机 BGP 描述更新",
      "order_type": "config_change",
      "priority": "medium",
      "status": "initial_review",
      "requester_id": "usr_02",
      "requester_username": "bob",
      "risk_level": "low",
      "scheduled_start": "2026-12-29T18:00:00Z",
      "scheduled_end": "2026-12-29T20:00:00Z",
      "authorization_exempt": false,
      "control_sheet": {},
      "control_sheet_attachments": [],
      "created_at": "2026-12-29T05:00:00Z",
      "updated_at": "2026-12-29T05:10:00Z"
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
  "detail": "Invalid datetime filter: not-a-date"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `400` | `Invalid datetime filter: ...` | 时间范围查询参数格式非法 |
| `403` | `A tenant assignment is required` | 启用租户隔离时非全局管理员账号未绑定租户 |

---

## 校验变更工单号可执行性（`GET /api/change-orders/validate-ticket/{order_number}`）

### 1. 接口描述
- **功能说明**：按工单编号 `order_number` 检查工单是否存在、是否处于可执行状态（`approved` 或 `implementing`）以及当前 UTC 时间是否在计划变更窗口内。
- **鉴权与权限**：最低角色 `Viewer`；找到工单时需通过变更工单 `view` 范围校验（未授权或跨租户返回 `404`）。
- **限额与约束**：未找到工单、状态不符或窗口未开始/已超时均返回 HTTP `200`，通过 `data.valid` 与 `data.reason` 表达结论。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/change-orders/validate-ticket/{order_number}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_number` | Path | 是 | `string` | 变更工单编号（服务端会执行 `.strip()`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 校验结果对象 |
| `data.found` | `boolean` | 是否找到该工单 |
| `data.valid` | `boolean` | 当前是否允许执行 |
| `data.reason` | `string` | 原因码：`ok`、`not_found`、`invalid_status`、`invalid_schedule`、`not_started`、`expired` |
| `data.message` | `string` | 中文提示信息 |
| `data.order_number` | `string` | 工单编号（仅 `found=true` 时返回） |
| `data.title` | `string` | 工单标题（仅 `found=true` 时返回） |
| `data.status` | `string` | 当前工单状态（仅 `found=true` 时返回） |
| `data.scheduled_start` | `string` | 计划开始时间（状态合法时返回） |
| `data.scheduled_end` | `string` | 计划结束时间（状态合法时返回） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/change-orders/validate-ticket/BG202612290001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/change-orders/validate-ticket/BG202612290001")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "found": true,
    "status": "approved",
    "title": "核心交换机 BGP 描述更新",
    "order_number": "BG202612290001",
    "valid": true,
    "reason": "ok",
    "scheduled_start": "2026-12-29T05:00:00Z",
    "scheduled_end": "2026-12-29T12:00:00Z",
    "message": "工单有效，可以执行"
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Change order not found"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `404` | `Change order not found` | 工单位于当前用户租户/可见范围之外 |

---

## 获取变更工单详情（`GET /api/change-orders/{order_id}`）

### 1. 接口描述
- **功能说明**：按工单 ID 查询变更工单完整详情，包含控制表、控制表附件列表（附带 `sha256` 校验摘要）及 `control_sheet_missing` 提示标志。
- **鉴权与权限**：最低角色 `Viewer`；通过 `change_order:view` 校验。指定业务确认人、结果复核人或原初审人在 `view` 操作下可放行；`Change Requester` 仅可查看本人申请或本人任业务确认人/结果复核参与人的工单。
- **限额与约束**：跨租户或无权访问统一返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/change-orders/{order_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Path | 是 | `string` | 变更工单 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 完整变更工单对象，含主表字段及 `command_template`、`target_devices`、`commands`、`control_sheet`、`result_detail`、`authorization_exempt`（`boolean`） |
| `data.control_sheet_attachments` | `object[]` | 附件列表，每项含 `id`、`file_name`、`file_size`、`created_at`、`sha256` |
| `data.control_sheet_missing` | `boolean` | 终态工单（`completed`/`rolled_back`/`cancelled`/`failed`）既无控制表数据也无附件时为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/change-orders/co_01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/change-orders/co_01")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "co_01",
    "order_number": "BG202612290001",
    "title": "核心交换机 BGP 描述更新",
    "status": "approved",
    "order_type": "config_change",
    "priority": "medium",
    "risk_level": "low",
    "authorization_exempt": false,
    "target_devices": [{ "id": "dev_01", "hostname": "core-sw01", "ip": "198.51.100.11" }],
    "commands": ["interface GigabitEthernet0/1", "description uplink-peer"],
    "control_sheet": {},
    "control_sheet_attachments": [
      { "id": "cs-a1b2c3d4e5f6", "file_name": "control-sheet.pdf", "file_size": 102400, "created_at": "2026-12-29T05:05:00Z", "sha256": "e3b0c442..." }
    ],
    "control_sheet_missing": false
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Change order not found"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `404` | `Change order not found` | 工单不存在、跨租户或无权查看 |

---

## 获取变更工单时间线（`GET /api/change-orders/{order_id}/timeline`）

### 1. 接口描述
- **功能说明**：从审计事件表查询指定变更工单的历史事件时间线，按 `created_at ASC, id ASC` 升序排列。
- **鉴权与权限**：最低角色 `Viewer`；复用变更工单 `view` 权限校验（不计算附件哈希）。
- **限额与约束**：无分页。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/change-orders/{order_id}/timeline`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Path | 是 | `string` | 变更工单 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object[]` | 时间线事件数组 |
| `data[].id` | `string` | 审计事件 ID |
| `data[].event_type` | `string` | 事件类型（如 `change_order.created`、`change_order.approved`） |
| `data[].summary` | `string` | 事件摘要 |
| `data[].actor_username` | `string` | 操作人用户名 |
| `data[].created_at` | `string` | 事件时间（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/change-orders/co_01/timeline" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/change-orders/co_01/timeline")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "evt_01",
      "event_type": "change_order.created",
      "summary": "变更工单 BG202612290001 已创建: 核心交换机 BGP 描述更新",
      "actor_username": "bob",
      "created_at": "2026-12-29T05:00:00Z"
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Change order not found"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `404` | `Change order not found` | 工单不存在、跨租户或无权查看 |

---

## 校验场景化命令模板并预览（`POST /api/change-orders/validate`）

### 1. 接口描述
- **功能说明**：校验变更场景（或配置模板）参数合法性、Jinja2 沙箱渲染语法及目标设备平台兼容性；校验通过时返回各阶段命令渲染预览。
- **鉴权与权限**：最低角色 `Viewer`。
- **限额与约束**：仅做无副作用校验与预览，不落库；参数错误通过 HTTP `200` + `valid: false` + `errors` 数组返回。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/change-orders/validate`
- **请求头**：无特有请求头。

### 3. 输入参数

请求体为 JSON 对象（`TemplateValidateRequest`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `scenario_id` | Body | 是 | `string` | 变更场景 ID 或配置模板 ID |
| `source_kind` | Body | 否 | `string` | 模板来源类型，默认 `scenario`；支持 `scenario`、`config_template` |
| `platform` | Body | 是 | `string` | 目标平台标识（如 `cisco_ios`、`huawei_vrp`） |
| `variables` | Body | 否 | `object` | 模板变量键值对，默认 `{}` |
| `target_devices` | Body | 否 | `object[]` | 目标设备列表（校验平台兼容性），默认 `[]` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `valid` | `boolean` | 参数与渲染校验是否全部通过 |
| `errors` | `string[]` | 校验或渲染预览错误列表 |
| `preview` | `object` | 校验通过时的分阶段渲染结果，含 `pre_check`、`execute`、`post_check`、`rollback`（均为 `string[]`）；失败时为 `{}` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/change-orders/validate" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "scenario_id": "tpl_01",
    "source_kind": "config_template",
    "platform": "huawei_vrp",
    "variables": { "vlan_id": "100" },
    "target_devices": [{ "hostname": "core-sw01", "platform": "huawei_vrp" }]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/change-orders/validate",
    json_body={
        "scenario_id": "tpl_01",
        "source_kind": "config_template",
        "platform": "huawei_vrp",
        "variables": {"vlan_id": "100"},
        "target_devices": [{"hostname": "core-sw01", "platform": "huawei_vrp"}],
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "valid": true,
  "errors": [],
  "preview": {
    "pre_check": ["display vlan"],
    "execute": ["vlan 100"],
    "post_check": ["display vlan"],
    "rollback": ["undo vlan 100"]
  }
}
```
- **失败响应示例（校验未通过，200）**：
```json
{
  "success": true,
  "valid": false,
  "errors": ["配置模板 'missing_tpl' 不存在"],
  "preview": {}
}
```

### 6. 业务错误码
无特有 `HTTPException` 业务错误码；校验错误在 `200` 响应的 `errors` 数组中返回。公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建变更工单（`POST /api/change-orders`）

### 1. 接口描述
- **功能说明**：创建新变更工单（初始状态仅允许 `draft` 或 `initial_review`），自动生成 `BGYYYYMMDDNNNN` 工单号、运行命令守卫扫描、写审计事件，并可选关联故障事件与故障工单。
- **鉴权与权限**：通过 `require_change_requester` 校验；启用租户隔离时非全局管理员必须有租户归属；强制校验 `pam:create_change` 与 `change_order:create` 权限。
- **限额与约束**：
  - 提交 `status="initial_review"` 时必须指定初审人且满足控制表必填项（`change_time`、`implementer`、`device_ips`、`pre_check`、`execution`、`post_verify`、`business_verify`、`rollback_plan`）。
  - 启用 `FEATURE_TEMPLATE_REQUIRED=1` 时提交初审须携带已渲染的场景化模板。
  - `order_type="emergency"` 直接提交初审时必须填写紧急原因、事后复核人（须与申请人、实施人分离且同租户）及晚于当前时间的事后复核期限。
  - 传入 `incident_ticket_id` 时必须同时提供 `incident_id`，且目标设备须属于关联故障影响设备。
  - 命令守卫命中高危不可逆命令（如 `write erase`、`factory-reset`、`rm -rf /`）时拒绝创建。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/change-orders`
- **请求头**：无特有请求头。

### 3. 输入参数

请求体为 JSON 对象（`ChangeOrderCreate`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `title` | Body | 是 | `string` | 工单标题 |
| `incident_id` | Body | 否 | `string` | 关联故障事件 ID，默认 `""` |
| `incident_ticket_id` | Body | 否 | `string` | 关联故障工单 ID（需同时传 `incident_id`），默认 `""` |
| `description` | Body | 否 | `string` | 变更描述，默认 `""` |
| `order_type` | Body | 否 | `string` | 工单类型，默认 `config_change`（如 `emergency`） |
| `priority` | Body | 否 | `string` | 优先级，默认 `medium` |
| `status` | Body | 否 | `string` | 初始状态，仅允许 `draft`（默认）或 `initial_review` |
| `assigned_initial_reviewer_id` | Body | 否 | `string` | 指定初审人 ID（须为 `initial_reviewer` 组管理员） |
| `assigned_initial_reviewer_username` | Body | 否 | `string` | 指定初审人用户名（后端会按 ID 规范化） |
| `assigned_final_approver_id` | Body | 否 | `string` | 指定终审人 ID（须为 `final_approver` 组管理员） |
| `assigned_final_approver_username` | Body | 否 | `string` | 指定终审人用户名（后端会按 ID 规范化） |
| `command_template` | Body | 否 | `object` | 场景化命令模板配置，默认 `{}` |
| `target_devices` | Body | 否 | `object[]` | 目标设备列表，默认 `[]` |
| `commands` | Body | 否 | `string[]` | 变更命令列表，默认 `[]` |
| `rollback_plan` | Body | 否 | `string` | 回退方案说明，默认 `""` |
| `risk_level` | Body | 否 | `string` | 风险等级，默认 `low`（可能被命令守卫自动抬升） |
| `scheduled_start` | Body | 否 | `string` | 计划变更开始时间（ISO-8601，无时区按 `Asia/Shanghai`） |
| `scheduled_end` | Body | 否 | `string` | 计划变更结束时间（ISO-8601，无时区按 `Asia/Shanghai`） |
| `authorization_exempt` | Body | 否 | `boolean` | 是否豁免授权，默认 `false` |
| `control_sheet` | Body | 否 | `object` | 变更控制表对象，默认 `{}` |
| `emergency_reason` | Body | 否 | `string` | 紧急变更原因，默认 `""` |
| `emergency_review_owner_id` | Body | 否 | `string` | 紧急变更事后复核人用户 ID，默认 `""` |
| `emergency_review_due_at` | Body | 否 | `string` | 紧急变更事后复核期限（ISO-8601），默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 新建的完整变更工单对象（结构同详情接口） |
| `message` | `string` | 提示信息，如 `工单 BG202612290001 创建成功` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/change-orders" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "title": "接入交换机新增 VLAN 100",
    "order_type": "config_change",
    "priority": "medium",
    "status": "draft",
    "target_devices": [{ "id": "dev_01", "hostname": "acc-sw01", "ip": "198.51.100.21" }],
    "commands": ["vlan 100"],
    "rollback_plan": "undo vlan 100",
    "scheduled_start": "2026-12-30T02:00:00+08:00",
    "scheduled_end": "2026-12-30T04:00:00+08:00"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/change-orders",
    json_body={
        "title": "接入交换机新增 VLAN 100",
        "order_type": "config_change",
        "priority": "medium",
        "status": "draft",
        "target_devices": [{"id": "dev_01", "hostname": "acc-sw01", "ip": "198.51.100.21"}],
        "commands": ["vlan 100"],
        "rollback_plan": "undo vlan 100",
        "scheduled_start": "2026-12-30T02:00:00+08:00",
        "scheduled_end": "2026-12-30T04:00:00+08:00",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "co_02",
    "order_number": "BG202612290002",
    "title": "接入交换机新增 VLAN 100",
    "status": "draft",
    "order_type": "config_change",
    "priority": "medium",
    "risk_level": "low",
    "authorization_exempt": false
  },
  "message": "工单 BG202612290002 创建成功"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "New change orders must start as draft or initial_review"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `400` | `New change orders must start as draft or initial_review` | 初始状态非法 |
| `400` | `提交初审时必须指定初审人` | `status=initial_review` 未指定初审人 |
| `400` | `提交初审前必须填写完整的变更控制表：...` | 控制表缺少必填项 |
| `400` | `提交初审前必须选择场景化命令模板并渲染出可执行命令` | 开启模板强约束时未渲染模板 |
| `400` | `命令守卫阻断了不可逆高危命令` | 命中阻断级高危命令（`detail` 为含 `message` 与 `guard` 的对象） |
| `400` | 申请人/实施人与审核人冲突等指派规则错误 | 违反职责分离（SoD）或评审组成员校验 |
| `403` | `A tenant assignment is required to create a change order` | 启用租户隔离时非全局管理员无租户归属 |
| `422` | `incident_ticket_id requires incident_id` | 关联故障工单但未传 `incident_id` |
| `422` | 紧急变更字段校验失败或目标设备不属于关联故障 | 紧急原因/复核人/期限或关联校验未通过 |

---

## 更新变更工单（`PUT /api/change-orders/{order_id}`）

### 1. 接口描述
- **功能说明**：修改处于 `draft` 或 `rejected` 状态的变更工单。若已驳回工单重新置为 `draft` 或 `initial_review`，将自动清空既有初/终审人及驳回元数据；若从非紧急改为或切出 `emergency`，相应校验或清空紧急变更字段。
- **鉴权与权限**：最低角色 `Viewer`；须通过 `change_order:update` 范围校验，且仅工单申请人或 `Administrator` 可编辑。
- **限额与约束**：
  - 至少传入一个非 `null` 字段。
  - 禁止直接修改服务端托管字段：`approver_id`、`approver_username`、`actual_start`、`actual_end`、`result_summary`、`result_detail`、`rejected_reason`。
  - 已关联故障工单时，`incident_id` 须与关联工单来源故障一致。
  - PostgreSQL 上对工单行加 `FOR UPDATE` 锁。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/change-orders/{order_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

路径参数：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Path | 是 | `string` | 变更工单 ID |

请求体为 JSON 对象（`ChangeOrderUpdate`，所有字段均可选）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `title` | Body | 否 | `string \| null` | 工单标题 |
| `incident_id` | Body | 否 | `string \| null` | 关联故障事件 ID |
| `description` | Body | 否 | `string \| null` | 变更描述 |
| `order_type` | Body | 否 | `string \| null` | 工单类型 |
| `priority` | Body | 否 | `string \| null` | 优先级 |
| `status` | Body | 否 | `string \| null` | 目标状态：`draft`、`initial_review`（原状态为 `rejected` 时还允许 `rejected`） |
| `assigned_initial_reviewer_id` | Body | 否 | `string \| null` | 指定初审人 ID |
| `assigned_initial_reviewer_username` | Body | 否 | `string \| null` | 指定初审人用户名 |
| `assigned_final_approver_id` | Body | 否 | `string \| null` | 指定终审人 ID |
| `assigned_final_approver_username` | Body | 否 | `string \| null` | 指定终审人用户名 |
| `command_template` | Body | 否 | `object \| null` | 场景化命令模板配置 |
| `target_devices` | Body | 否 | `object[] \| null` | 目标设备列表 |
| `commands` | Body | 否 | `string[] \| null` | 变更命令列表 |
| `rollback_plan` | Body | 否 | `string \| null` | 回退方案说明 |
| `risk_level` | Body | 否 | `string \| null` | 风险等级 |
| `scheduled_start` | Body | 否 | `string \| null` | 计划变更开始时间 |
| `scheduled_end` | Body | 否 | `string \| null` | 计划变更结束时间 |
| `authorization_exempt` | Body | 否 | `boolean \| null` | 是否豁免授权 |
| `emergency_reason` | Body | 否 | `string \| null` | 紧急变更原因 |
| `emergency_review_owner_id` | Body | 否 | `string \| null` | 紧急变更事后复核人 ID |
| `emergency_review_due_at` | Body | 否 | `string \| null` | 紧急变更事后复核期限 |
| `control_sheet` | Body | 否 | `object \| null` | 变更控制表对象 |
| `approver_id` | Body | 否 | `string \| null` | 服务端托管字段，传入即返回 `400` |
| `approver_username` | Body | 否 | `string \| null` | 服务端托管字段，传入即返回 `400` |
| `actual_start` | Body | 否 | `string \| null` | 服务端托管字段，传入即返回 `400` |
| `actual_end` | Body | 否 | `string \| null` | 服务端托管字段，传入即返回 `400` |
| `result_summary` | Body | 否 | `string \| null` | 服务端托管字段，传入即返回 `400` |
| `result_detail` | Body | 否 | `object \| null` | 服务端托管字段，传入即返回 `400` |
| `rejected_reason` | Body | 否 | `string \| null` | 服务端托管字段，传入即返回 `400` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 更新后的完整变更工单对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/change-orders/co_02" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "title": "接入交换机新增 VLAN 100（更新描述）", "priority": "high" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/change-orders/co_02",
    json_body={"title": "接入交换机新增 VLAN 100（更新描述）", "priority": "high"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "co_02",
    "order_number": "BG202612290002",
    "title": "接入交换机新增 VLAN 100（更新描述）",
    "priority": "high",
    "status": "draft"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Only draft or rejected change orders can be edited"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `400` | `No fields to update` | 请求体无任何非 `null` 字段 |
| `400` | `Server-managed fields cannot be updated directly: ...` | 尝试修改服务端托管字段 |
| `400` | `Invalid edit status: ...` | 目标状态超出允许编辑范围 |
| `400` | `An initial reviewer is required before submission` | 提交初审未指定初审人 |
| `403` | `Only the requester or an administrator can edit this change order` | 非申请人且非管理员 |
| `404` | `Change order not found` | 工单不存在、跨租户或无权访问 |
| `409` | `Only draft or rejected change orders can be edited` | 当前状态非草稿或已驳回 |
| `409` | `实施结果审核中，不能修改工单或附件` | 处于结果复核状态禁止修改 |
| `422` | `A linked incident ticket must remain aligned with incident_id` | 修改后的 `incident_id` 与已关联故障工单不一致 |

---

## 登记紧急变更事后复核结论（`POST /api/change-orders/{order_id}/emergency-review`）

### 1. 接口描述
- **功能说明**：对已完成（`completed`）或已回退（`rolled_back`）且具备 `actual_end` 的紧急变更工单登记事后复核结论，同时写入 `result_detail.emergency_post_review` 与审计日志。
- **鉴权与权限**：最低角色 `Operator`；通过 `change_order:update` 校验；仅 `emergency_review_owner_id` 指定的复核人可提交，且严格禁止申请人或实施人复核自己的工单。
- **限额与约束**：`outcome` 仅允许 `accepted` 或 `follow_up_required`；`note` 去除首尾空白后必填且长度不超过 `4000`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/change-orders/{order_id}/emergency-review`
- **请求头**：无特有请求头。

### 3. 输入参数

路径参数：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Path | 是 | `string` | 变更工单 ID |

请求体为 JSON 对象（`EmergencyReviewRequest`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `outcome` | Body | 是 | `string` | 复核结论：`accepted` 或 `follow_up_required` |
| `note` | Body | 是 | `string` | 复核说明（必填，最多 `4000` 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `order` | `object` | 更新后的变更工单对象（注意键名为 `order` 而非 `data`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/change-orders/co_em_01/emergency-review" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "outcome": "accepted", "note": "故障已消除，配置符合基线要求。" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/change-orders/co_em_01/emergency-review",
    json_body={"outcome": "accepted", "note": "故障已消除，配置符合基线要求。"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "order": {
    "id": "co_em_01",
    "order_number": "BG202612290003",
    "order_type": "emergency",
    "status": "completed",
    "emergency_review_status": "accepted",
    "emergency_review_note": "故障已消除，配置符合基线要求。"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "该工单不是紧急变更"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `只有指定的事后复核人可以登记复核结论` | 操作人非 `emergency_review_owner_id` |
| `403` | `申请人不能复核自己的紧急变更` | 复核人与申请人相同 |
| `403` | `实施人不能复核自己的紧急变更` | 复核人与实施人相同 |
| `404` | `Change order not found` | 工单不存在、跨租户或无权访问 |
| `409` | `该工单不是紧急变更` | `order_type != "emergency"` |
| `409` | `该紧急变更已完成事后复核` | `emergency_review_status != "pending"` |
| `409` | `实施结果完成或已回退后，才能进行事后复核` | 状态非 `completed`/`rolled_back` 或缺 `actual_end` |
| `422` | `事后复核结论无效` | `outcome` 非法 |
| `422` | `事后复核说明必填且不能超过 4000 字` | `note` 为空或超长 |

---

## 删除变更工单（`DELETE /api/change-orders/{order_id}`）

### 1. 接口描述
- **功能说明**：删除指定变更工单及其关联收藏记录与磁盘上的控制表/普通附件文件，并记录高危审计事件 `change_order.deleted`。
- **鉴权与权限**：最低角色 `Administrator`；通过 `change_order:delete` 范围校验。
- **限额与约束**：不可逆物理删除。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/change-orders/{order_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Path | 是 | `string` | 变更工单 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `message` | `string` | 提示信息，如 `工单 BG202612290001 已删除` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/change-orders/co_02" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/change-orders/co_02")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "工单 BG202612290002 已删除"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Change order not found"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `404` | `Change order not found` | 工单不存在、跨租户或无权访问 |
| `409` | `实施结果审核中，不能修改工单或附件` | 处于结果复核状态禁止删除 |

---

## 二、变更工单流转、责任分配、验证与复核

## 执行变更工单状态流转（`POST /api/change-orders/{order_id}/transition`）

### 1. 接口描述
- **功能说明**：驱动变更工单状态机流转（提交初审、初审通过/驳回、终审批准/驳回、开始实施、标记失败、开始回退、完成/已回退、取消），同时执行审批快照签发/校验、变更窗口校验、设备级 `command:execute` 权限校验与（PostgreSQL 生产环境下的）MFA 动态口令核验。
- **鉴权与权限**：最低角色 `Operator`；根据流转动作校验 `pam:approve` / `pam:create_change` / `pam:request_approval` / `pam:intervene`。申请人禁止审核/审批自己的工单；终审批准/驳回须为 `Administrator` 且匹配指定终审人或 `final_approver` 组；实施阶段仅指定实施人可操作且须与终审人分离。
- **限额与约束**：
  - 合法状态迁移受 `ALLOWED_TRANSITIONS` 严格约束。
  - 禁止通过本接口进入或离开 `implementation_review`/`implementation_result_review`，且已指定复核人时禁止直接流转至 `completed`。
  - 进入 `implementing` 须满足：审批快照存在且版本为 `2` 且哈希一致、变更窗口已开始未结束、目标设备存在且具执行权限、PostgreSQL 环境下提供有效 `mfa_code`（若启用 `FEATURE_CONTROL_SHEET=1`，须已上传至少 1 个附件）。
  - 流转至 `completed`/`rolled_back` 前须存在通过的技术验证记录（配置业务确认人时还须有通过的业务验证记录）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/change-orders/{order_id}/transition`
- **请求头**：无特有请求头。

### 3. 输入参数

路径参数：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Path | 是 | `string` | 变更工单 ID |

请求体为自由 JSON 对象（服务端按目标状态读取相关字段）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `status` | Body | 是 | `string` | 目标状态（必须位于 `ALLOWED_STATUSES` 且符合状态迁移表） |
| `assigned_final_approver_id` | Body | 否 | `string` | 流转至 `final_review` 时可选指定终审人 ID（工单未预置终审人时必填） |
| `rejected_reason` | Body | 否 | `string` | 驳回或退回原因（写入 `rejected_reason`） |
| `approval_comment` | Body | 否 | `string` | 终审批准备注（流转至 `approved` 时记录） |
| `mfa_code` | Body | 否 | `string` | 进入 `implementing` 时在 PostgreSQL 环境下必填的 TOTP 动态验证码 |
| `result_summary` | Body | 否 | `string` | 流转至 `completed`、`rolled_back`、`failed` 时的结果摘要 |
| `rollback_reason` | Body | 否 | `string` | 流转至 `rollback_in_progress` 时的回退原因 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 更新后的完整变更工单对象 |
| `message` | `string` | 提示信息，如 `工单状态已更新为 审批完成` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/change-orders/co_01/transition" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "status": "approved", "approval_comment": "窗口与回退方案均已确认" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/change-orders/co_01/transition",
    json_body={"status": "approved", "approval_comment": "窗口与回退方案均已确认"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "co_01",
    "order_number": "BG202612290001",
    "status": "approved",
    "approver_username": "alice",
    "final_approver_username": "alice"
  },
  "message": "工单状态已更新为 审批完成"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "审批后的设备、参数、命令或 Playbook 快照已变化，必须重新审批"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `400` | `Invalid status: ...` / `Invalid transition: ... -> ...` | 目标状态或状态迁移非法 |
| `400` | `An initial reviewer is required before submission` / `提交终审时必须指定终审人` | 缺少必须的评审人 |
| `400` | `配置变更实施前必须输入 MFA 动态验证码` | PostgreSQL 环境下实施缺少 `mfa_code` |
| `400` | `进入实施阶段前必须上传至少一个附件（变更控制表扫描件/截图）` | 启用控制表强约束时缺少附件 |
| `403` | 角色/评审组/申请人/实施人/终审人职责分离校验失败或 MFA 无效 | 权限或身份不满足当前流转阶段 |
| `404` | `Change order not found` | 工单不存在或跨租户 |
| `409` | `请通过实施复核操作提交结果` / `已指定复核人，请先提交实施复核` | 应调用 `/result-review` 接口 |
| `409` | 变更窗口未开始/已结束/缺失、审批快照失效或缺少验证记录 | 审批一致性或前置验证未通过 |

---

## 指派、认领或转派实施人（`POST /api/change-orders/{order_id}/assignment`）

### 1. 接口描述
- **功能说明**：变更工单实施人的指派（`assign`）、认领（`claim`）与转派（`transfer`）。若工单处于 `final_review`、`approved`、`implementing`、`failed` 或已存在审批快照，变更实施人将自动作废既有审批授权并退回 `initial_review` 重新审批。
- **鉴权与权限**：最低角色 `Viewer`；通过 `change_order:update` 校验且操作人账号须为 `active`；`assign` 限申请人或管理员，`transfer` 限申请人、当前实施人或管理员，`claim` 限申请人、管理员或 `Operator`；目标实施人须同租户、未担任终审人、具备明确执行权限配置及所有目标设备的 `command:execute` 权限。
- **限额与约束**：终态或复核中工单禁止变更实施人；设备操作已开始（`execution_started_at` 非空）时禁止转派；`transfer` 必填 `reason`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/change-orders/{order_id}/assignment`
- **请求头**：无特有请求头。

### 3. 输入参数

路径参数：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Path | 是 | `string` | 变更工单 ID |

请求体为 JSON 对象（`ChangeOrderAssignmentRequest`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `action` | Body | 是 | `string` | 操作类型：`assign`、`claim`、`transfer` |
| `implementer_id` | Body | 否 | `string \| null` | 目标实施人用户 ID（`assign` 与 `transfer` 时必填，`claim` 时忽略） |
| `reason` | Body | 否 | `string \| null` | 操作原因（最大 `2000` 字符，`transfer` 时必填） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 更新后的完整变更工单对象（`control_sheet.implementer` 与 `result_detail.assignment_events` 已更新） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/change-orders/co_01/assignment" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "action": "transfer", "implementer_id": "usr_03", "reason": "原实施人值班交接" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/change-orders/co_01/assignment",
    json_body={"action": "transfer", "implementer_id": "usr_03", "reason": "原实施人值班交接"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "co_01",
    "order_number": "BG202612290001",
    "status": "initial_review",
    "control_sheet": { "implementer": { "id": "usr_03", "username": "charlie" } }
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "工单已指定实施人，请使用转派操作"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `400` | `implementer_id is required` / `转派时必须填写原因` | 必填参数缺失 |
| `400` | 实施人不存在/停用/跨租户/为终审人/无设备执行权限 | 目标实施人不满足准入条件 |
| `403` | 当前账号停用或无权执行 `assign`/`claim`/`transfer` | 身份或权限不足 |
| `404` | `Change order not found` | 工单不存在或跨租户 |
| `409` | `工单已指定实施人，请使用转派操作` / `该账号已是工单实施人` | 重复指派或操作冲突 |
| `409` | `终态工单不能更改实施人` / `设备操作已经开始，不能在执行中转派` | 状态不允许变更实施人 |

---

## 提交变更技术或业务验证记录（`POST /api/change-orders/{order_id}/verification`）

### 1. 接口描述
- **功能说明**：为处于 `implementing`、`failed`、`rollback_in_progress` 或 `rolled_back` 状态且持有有效审批快照（版本 `2` 且哈希未变）的变更工单登记技术验证或业务验证记录。
- **鉴权与权限**：最低角色 `Viewer`；`technical` 验证须独立于实施人并具备 `pam:intervene` 权限；`business` 验证仅限控制表指定的业务确认人（未配置时为申请人）。
- **限额与约束**：`summary` 去除首尾空白后必填（`1..4000` 字符）；记录绑定当前 `approval_snapshot_hash`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/change-orders/{order_id}/verification`
- **请求头**：无特有请求头。

### 3. 输入参数

路径参数：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Path | 是 | `string` | 变更工单 ID |

请求体为 JSON 对象（`ChangeOrderVerificationRequest`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `kind` | Body | 是 | `string` | 验证类型：`technical` 或 `business` |
| `result` | Body | 是 | `string` | 验证结果：`passed` 或 `failed` |
| `summary` | Body | 是 | `string` | 验证结论摘要（`1..4000` 字符，不得全为空白） |
| `evidence` | Body | 否 | `object \| null` | 验证证据（代码接受任意 JSON 值，如文本、对象或数组） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 更新后的完整变更工单对象（`result_detail.verification_records` 已追加新记录） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/change-orders/co_01/verification" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "kind": "technical",
    "result": "passed",
    "summary": "BGP 邻居处于 Established 状态，路由表收敛正常。",
    "evidence": { "peer_ip": "198.51.100.1", "state": "Established" }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/change-orders/co_01/verification",
    json_body={
        "kind": "technical",
        "result": "passed",
        "summary": "BGP 邻居处于 Established 状态，路由表收敛正常。",
        "evidence": {"peer_ip": "198.51.100.1", "state": "Established"},
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "co_01",
    "order_number": "BG202612290001",
    "status": "implementing"
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "技术验证人必须独立于实施人"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `400` | `summary must not be blank` | `summary` 去除空白后为空 |
| `403` | `技术验证人必须独立于实施人` / `只有申请人或工单指定的业务确认人可以提交业务验证` | 违反独立性或验证人约束 |
| `404` | `Change order not found` | 工单不存在或跨租户 |
| `409` | `工单尚未实施或已处于终态，不能记录验证` | 工单状态不支持登记验证 |
| `409` | `工单缺少有效审批快照，不能记录验证` / `工单审批快照已变化，不能记录验证` | 审批快照不一致 |
| `409` | `业务确认人账号不可用` | 配置的业务确认人不存在或已停用 |

---

## 提交变更实施结果复核（`POST /api/change-orders/{order_id}/result-review`）

### 1. 接口描述
- **功能说明**：独立于执行前审批的实施后复核流程：`submit`（实施人提交复核 → `implementation_review`）、`pass`/`fail`（复核人结论 → `completed` / `implementation_result_review`）、`accept`/`reject`（原初审人最终裁决 → `completed` / `failed`）。
- **鉴权与权限**：最低角色 `Viewer`；账号须为 `active` 且与工单同租户；严格校验阶段指定处理人且复核/裁决操作人不能与实施人相同。
- **限额与约束**：复核人须与实施人分离；审批快照必须与版本 `2` 一致；`submit`/`pass`/`accept` 要求验证记录完备；非 `submit` 动作要求 `result_review_snapshot_hash` 与当前审批快照一致。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/change-orders/{order_id}/result-review`
- **请求头**：无特有请求头。

### 3. 输入参数

路径参数：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Path | 是 | `string` | 变更工单 ID |

请求体为 JSON 对象（`ResultReviewRequest`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `action` | Body | 是 | `string` | 复核动作：`submit`、`pass`、`fail`、`accept`、`reject` |
| `summary` | Body | 是 | `string` | 实施结果或复核意见（`1..4000` 字符，不得全为空白） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 更新后的完整变更工单对象（`result_detail.result_reviews` 已追加记录） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/change-orders/co_01/result-review" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "action": "pass", "summary": "配置与验证记录核对无误，复核通过。" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/change-orders/co_01/result-review",
    json_body={"action": "pass", "summary": "配置与验证记录核对无误，复核通过。"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "co_01",
    "order_number": "BG202612290001",
    "status": "completed",
    "result_summary": "配置与验证记录核对无误，复核通过。"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "工单状态已变化，请刷新后重试"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `400` | `请填写实施结果或复核意见` | `summary` 去除空白后为空 |
| `403` | `当前账号不可用` / `只有该阶段指定的处理人可以提交结果` | 账号不可用或非阶段指定处理人 |
| `404` | `Change order not found` | 工单不存在或跨租户 |
| `409` | `复核人不能与实施人相同` / `工单状态已变化，请刷新后重试` | 职责分离或并发状态冲突 |
| `409` | `审批内容已变化，不能提交实施复核` / `实施复核内容已变化，请重新提交` | 快照哈希不一致 |

---

## 三、变更工单附件与控制表

## 上传变更控制表附件（`POST /api/change-orders/{order_id}/control-sheet`）

### 1. 接口描述
- **功能说明**：上传变更控制表附件（仅允许 PDF、Word `.doc/.docx`、Excel `.xls/.xlsx`），并写入审计事件。若工单已审批或存在审批快照，上传后将自动作废既有审批授权并退回 `initial_review` 重新审批。
- **鉴权与权限**：最低角色 `Viewer`；通过 `change_order:update` 校验，且仅工单申请人或 `Administrator` 可上传。
- **限额与约束**：仅允许状态 `draft`、`initial_review`、`final_review`、`approved`、`implementing`；设备操作已开始时禁止上传；文件非空且不超过 `20 MiB`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/change-orders/{order_id}/control-sheet`
- **请求头**：`Content-Type: multipart/form-data`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Path | 是 | `string` | 变更工单 ID |
| `file` | Body | 是 | `string` | 上传文件二进制（`multipart/form-data`，支持 PDF/doc/docx/xls/xlsx，最大 `20 MiB`） |
| `note` | Body | 否 | `string \| null` | 附件备注说明（Form 字段） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 附件元数据对象 |
| `data.id` | `string` | 附件 ID（前缀 `cs-`） |
| `data.filename` | `string` | 原始文件名 |
| `data.mime_type` | `string` | 解析后的 MIME 类型 |
| `data.size_bytes` | `integer` | 文件字节大小 |
| `data.uploaded_at` | `string` | 上传时间（ISO-8601 UTC） |
| `data.note` | `string` | 备注说明 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/change-orders/co_01/control-sheet" \
  -H "Authorization: Bearer <jwt_token>" \
  -F "file=@./control-sheet.pdf" \
  -F "note=审批签字扫描件"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
files = {
    "file": ("control-sheet.pdf", open("./control-sheet.pdf", "rb")),
}
try:
    resp = client.post("/api/change-orders/co_01/control-sheet", form_fields={"note": "审批签字扫描件"}, files=files)
finally:
    for _, fobj in files.values():
        fobj.close()
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "cs-a1b2c3d4e5f6",
    "filename": "control-sheet.pdf",
    "mime_type": "application/pdf",
    "size_bytes": 102400,
    "uploaded_at": "2026-12-29T05:05:00Z",
    "note": "审批签字扫描件"
  }
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "不支持的文件类型 \"text/plain\"；仅允许上传 PDF、Word（.doc/.docx）、Excel（.xls/.xlsx）文件"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `400` | 当前状态不允许上传 / 不支持的文件类型 / 文件超 `20 MiB` / 文件为空 | 状态或文件校验失败 |
| `403` | `只有工单申请人（实施人）或管理员才能上传变更控制表附件` | 操作人非申请人或管理员 |
| `404` | `Change order not found` | 工单不存在或跨租户 |
| `409` | `实施结果审核中，不能修改工单或附件` / `设备操作已经开始，不能更改控制表附件` | 锁定状态下禁止变更附件 |

---

## 上传变更工单通用附件（`POST /api/change-orders/{order_id}/attachments`）

### 1. 接口描述
- **功能说明**：上传变更工单通用附件。若工单处于已审批相关状态或存在审批快照，上传后将自动作废审批授权并退回 `initial_review` 重新审批。
- **鉴权与权限**：最低角色 `Operator`；通过 `change_order:update` 校验。
- **限额与约束**：终态工单（`completed`/`rolled_back`/`cancelled`）或复核中/设备操作已开始时禁止上传；文件名非空、内容非空且不超过 `20 MiB`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/change-orders/{order_id}/attachments`
- **请求头**：`Content-Type: multipart/form-data`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Path | 是 | `string` | 变更工单 ID |
| `file` | Body | 是 | `string` | 上传文件二进制（`multipart/form-data`，最大 `20 MiB`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 附件元数据对象 |
| `data.id` | `string` | 附件 ID（前缀 `att-`） |
| `data.file_name` | `string` | 原始文件名（去除目录路径） |
| `data.file_size` | `integer` | 文件字节大小 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/change-orders/co_01/attachments" \
  -H "Authorization: Bearer <jwt_token>" \
  -F "file=@./topology-check.png"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
files = {
    "file": ("topology-check.png", open("./topology-check.png", "rb")),
}
try:
    resp = client.post("/api/change-orders/co_01/attachments", files=files)
finally:
    for _, fobj in files.values():
        fobj.close()
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "att-123456abcdef",
    "file_name": "topology-check.png",
    "file_size": 48210
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "终态工单不能更改附件"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `400` | `文件名不能为空` / `文件大小超过限制（最大 20 MiB）` / `上传的文件不能为空` | 文件校验未通过 |
| `404` | `Change order not found` | 工单不存在或跨租户 |
| `409` | `终态工单不能更改附件` / `设备操作已经开始，不能更改附件` / `实施结果审核中，不能修改工单或附件` | 当前状态不允许变更附件 |

---

## 下载变更工单附件（`GET /api/change-orders/{order_id}/attachments/{attachment_id}`）

### 1. 接口描述
- **功能说明**：以文件流下载指定变更工单的控制表或通用附件。
- **鉴权与权限**：最低角色 `Viewer`；通过变更工单 `view` 范围校验。
- **限额与约束**：仅允许下载属于该 `order_id` 的附件。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/change-orders/{order_id}/attachments/{attachment_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Path | 是 | `string` | 变更工单 ID |
| `attachment_id` | Path | 是 | `string` | 附件 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Disposition: attachment; filename="..."` 及文件对应 `Content-Type`。
- **响应体**：文件二进制流（`FileResponse`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sSL -o control-sheet.pdf \
  "https://<nexora-host>/api/change-orders/co_01/attachments/cs-a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/change-orders/co_01/attachments/cs-a1b2c3d4e5f6")
print(resp)
```
- **成功响应示例**：返回附件原始二进制内容。
- **失败响应示例（404）**：
```json
{
  "detail": "Attachment not found"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `404` | `Change order not found` | 工单不存在或无权查看 |
| `404` | `Attachment not found` | 附件不存在或不属于该工单 |

---

## 删除变更工单附件（`DELETE /api/change-orders/{order_id}/attachments/{attachment_id}`）

### 1. 接口描述
- **功能说明**：删除指定变更工单的附件记录与磁盘文件；若工单已审批或存在审批快照，将自动作废既有审批授权并退回 `initial_review` 重新审批。
- **鉴权与权限**：最低角色 `Operator`；通过 `change_order:update` 校验。
- **限额与约束**：终态工单、结果复核中或设备操作已开始时禁止删除附件。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/change-orders/{order_id}/attachments/{attachment_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Path | 是 | `string` | 变更工单 ID |
| `attachment_id` | Path | 是 | `string` | 附件 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `message` | `string` | 提示信息，固定 `附件已删除` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/change-orders/co_01/attachments/att-123456abcdef" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/change-orders/co_01/attachments/att-123456abcdef")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "附件已删除"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Attachment not found"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `404` | `Change order not found` | 工单不存在或跨租户 |
| `404` | `Attachment not found` | 附件不存在或不属于该工单 |
| `409` | `终态工单不能更改附件` / `设备操作已经开始，不能更改附件` / `实施结果审核中，不能修改工单或附件` | 当前状态不允许删除附件 |

---

## 四、变更工单模板与收藏

## 将变更工单保存为模板（`POST /api/change-order-templates`）

### 1. 接口描述
- **功能说明**：提取指定变更工单的类型、优先级、目标设备、命令、回退方案与风险等级，另存为可复用的变更工单模板。
- **鉴权与权限**：最低角色 `Operator`。
- **限额与约束**：`order_id` 与 `name`（去除首尾空白后）均必填。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/change-order-templates`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Body | 是 | `string` | 源变更工单 ID |
| `name` | Body | 是 | `string` | 模板名称 |
| `description` | Body | 否 | `string` | 模板描述，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 新建模板摘要 |
| `data.id` | `string` | 模板 ID |
| `data.name` | `string` | 模板名称 |
| `data.created_at` | `string` | 创建时间（ISO-8601 UTC） |
| `message` | `string` | 提示信息，固定 `模板保存成功` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/change-order-templates" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "order_id": "co_01", "name": "BGP 描述更新模板", "description": "标准端口描述修改" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/change-order-templates",
    json_body={"order_id": "co_01", "name": "BGP 描述更新模板", "description": "标准端口描述修改"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "id": "cot_01", "name": "BGP 描述更新模板", "created_at": "2026-12-29T05:30:00Z" },
  "message": "模板保存成功"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "order_id and name are required"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `400` | `order_id and name are required` | 缺少必填字段 |
| `404` | `Change order not found` | 源工单不存在 |

---

## 查询变更工单模板列表（`GET /api/change-order-templates`）

### 1. 接口描述
- **功能说明**：查询变更工单模板列表，按 `created_at DESC` 排序；支持 `mine=1` 仅查看当前用户创建的模板。
- **鉴权与权限**：最低角色 `Viewer`。
- **限额与约束**：无分页。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/change-order-templates`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `mine` | Query | 否 | `string` | 传 `"1"` 时仅返回当前用户创建的模板，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object[]` | 模板对象数组（含 `id`、`name`、`description`、`order_type`、`priority`、`target_devices`、`commands`、`rollback_plan`、`risk_level`、`creator_id`、`creator_username`、`source_order_id`、`created_at`、`updated_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/change-order-templates?mine=1" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/change-order-templates", params={"mine": "1"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "cot_01",
      "name": "BGP 描述更新模板",
      "order_type": "config_change",
      "priority": "medium",
      "target_devices": [],
      "commands": ["interface GigabitEthernet0/1", "description uplink-peer"],
      "risk_level": "low",
      "creator_username": "bob",
      "created_at": "2026-12-29T05:30:00Z"
    }
  ]
}
```
- **失败响应示例（401）**：
```json
{
  "detail": "Not authenticated"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取变更工单模板详情（`GET /api/change-order-templates/{template_id}`）

### 1. 接口描述
- **功能说明**：按模板 ID 查询单个变更工单模板详情。
- **鉴权与权限**：最低角色 `Viewer`。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/change-order-templates/{template_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 变更工单模板 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 模板详情对象（结构同模板列表项） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/change-order-templates/cot_01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/change-order-templates/cot_01")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "cot_01",
    "name": "BGP 描述更新模板",
    "order_type": "config_change",
    "priority": "medium",
    "target_devices": [],
    "commands": ["interface GigabitEthernet0/1", "description uplink-peer"],
    "risk_level": "low"
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Template not found"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `404` | `Template not found` | 模板不存在 |

---

## 删除变更工单模板（`DELETE /api/change-order-templates/{template_id}`）

### 1. 接口描述
- **功能说明**：按模板 ID 物理删除变更工单模板。
- **鉴权与权限**：最低角色 `Operator`。
- **限额与约束**：不可逆删除。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/change-order-templates/{template_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `template_id` | Path | 是 | `string` | 变更工单模板 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `message` | `string` | 提示信息，固定 `模板已删除` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/change-order-templates/cot_01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/change-order-templates/cot_01")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "模板已删除"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Template not found"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `404` | `Template not found` | 模板不存在 |

---

## 切换变更工单收藏状态（`POST /api/change-orders/{order_id}/bookmark`）

### 1. 接口描述
- **功能说明**：切换当前用户对指定变更工单的收藏状态（已收藏则取消，未收藏则添加）。
- **鉴权与权限**：最低角色 `Viewer`；通过 `change_order:view` 校验及租户隔离；`Change Requester` 仅可收藏本人申请的工单。
- **限额与约束**：幂等反转开关。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/change-orders/{order_id}/bookmark`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `order_id` | Path | 是 | `string` | 变更工单 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 收藏结果对象 |
| `data.bookmarked` | `boolean` | 切换后的最新收藏状态（`true` 已收藏，`false` 已取消） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/change-orders/co_01/bookmark" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/change-orders/co_01/bookmark")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "bookmarked": true }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Change order not found"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `404` | `Change order not found` | 工单不存在、跨租户或无权访问 |

---

## 获取我的变更工单收藏列表（`GET /api/change-orders-bookmarks`）

### 1. 接口描述
- **功能说明**：返回当前用户已收藏且仍存在的变更工单 ID 列表。
- **鉴权与权限**：最低角色 `Viewer`。
- **限额与约束**：无分页。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/change-orders-bookmarks`
- **请求头**：无特有请求头。

### 3. 输入参数
无路径、查询或请求体参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `string[]` | 已收藏的变更工单 ID 数组 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/change-orders-bookmarks" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/change-orders-bookmarks")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": ["co_01", "co_03"]
}
```
- **失败响应示例（401）**：
```json
{
  "detail": "Not authenticated"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 五、故障工单

## 查询故障工单列表（`GET /api/tickets/incidents`）

### 1. 接口描述
- **功能说明**：按状态、关键词与个人待办过滤条件分页查询当前用户设备范围内的故障工单列表。
- **鉴权与权限**：最低角色 `Viewer`；要求同时具备 `incident_ticket:view` 与 `asset:view` 有效设备范围（两者任一为空集合则返回 `403`）；启用租户隔离时按用户租户过滤。
- **限额与约束**：`page >= 1`（默认 `1`），`page_size` 范围 `1..200`（默认 `10`）；`status="active"` 排除 `closed`/`cancelled`/`merged` 终态；排序优先级 `open` → `in_progress` → `pending_confirmation` → 其他，再按 `updated_at DESC, id`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/tickets/incidents`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小值 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `10`，范围 `1..200` |
| `status` | Query | 否 | `string` | 状态筛选（最大 `40` 字符；传 `active` 过滤非终态），默认 `""` |
| `search` | Query | 否 | `string` | 模糊搜索标题、描述、ID、工单号及关联设备主机名/IP（最大 `200` 字符），默认 `""` |
| `my_todo` | Query | 否 | `boolean` | 为 `true` 时仅返回本人待办故障工单（已指派本人、待本人确认或本人所属组未认领 `open` 工单），默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object[]` | 故障工单对象数组，含 `id`、`ticket_number`、`source_incident_id`、`incident_id`、`tenant_id`、`title`、`description`、`severity`、`priority`、`priority_label`、`status`、`primary_device_id`、`site_id`、`device_group_id`、`assigned_group_id`、`assignment_group_id`、`assigned_group_name`、`assignee_id`、`assignee_username`、`current_owner_username`、`created_by_id`、`created_by_username`、`requester_id`、`requester_username`、`source_status`、`created_at`、`updated_at` 等 |
| `total` | `integer` | 满足条件的总记录数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/tickets/incidents?page=1&page_size=10&status=active&my_todo=true" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/tickets/incidents",
    params={"page": "1", "page_size": "10", "status": "active", "my_todo": "true"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "it_01",
      "ticket_number": "INC-20261229-A1B2C3D4",
      "incident_id": "inc_01",
      "title": "核心交换机 BGP 会话中断",
      "severity": "critical",
      "priority": "P1",
      "priority_label": "high",
      "status": "open",
      "assigned_group_name": "网络值班组",
      "assignee_username": "bob",
      "current_owner_username": "bob"
    }
  ],
  "total": 1
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permission for incident tickets"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Insufficient permission for incident tickets` | `incident_ticket:view` 或 `asset:view` 有效范围为空 |

---

## 从监控故障开具故障工单（`POST /api/tickets/from-incident/{incident_id}`）

### 1. 接口描述
- **功能说明**：基于监控故障 `incident_id` 幂等创建故障响应工单并初始化 SLA 计时器。若该故障已关联工单，直接返回既有工单且 `created=false`。
- **鉴权与权限**：最低角色 `Viewer`；要求对来源故障的全部受影响设备具备 `incident_ticket:create` 与 `asset:view` 范围权限（越权统一按 `404` 返回）。
- **限额与约束**：使用 `SELECT ... FOR UPDATE` 与唯一约束保证并发幂等；优先级由故障严重度映射：`critical→P1`、`major→P2`、`warning→P3`、其他 `→P4`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/tickets/from-incident/{incident_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `incident_id` | Path | 是 | `string` | 来源监控故障 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 故障工单对象（含 `id`、`ticket_number`、`priority`、`status`、`source_incident_id` 等） |
| `created` | `boolean` | 本次是否新建（`true` 新建，`false` 命中幂等返回既有工单） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/tickets/from-incident/inc_01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/tickets/from-incident/inc_01")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "it_01",
    "ticket_number": "INC-20261229-A1B2C3D4",
    "source_incident_id": "inc_01",
    "priority": "P1",
    "status": "open"
  },
  "created": true
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Incident not found"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `404` | `Incident not found` | 故障不存在、缺少主设备或不在用户授权范围内 |

---

## 获取故障工单详情（`GET /api/tickets/incidents/{ticket_id}`）

### 1. 接口描述
- **功能说明**：获取故障工单详情、操作事件时间线、最新恢复确认信息、允许的下一步动作集合 `allowed_actions`、SLA 计时明细以及当前用户可见的关联变更工单摘要。
- **鉴权与权限**：最低角色 `Viewer`；要求通过 `incident_ticket:view` 与来源故障全设备范围校验（越权返回 `404`）。关联变更工单会按变更单与设备范围二次过滤，防止信息泄露。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/tickets/incidents/{ticket_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `ticket_id` | Path | 是 | `string` | 故障工单 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 详情对象 |
| `data.ticket` | `object` | 故障工单主对象，附带 `allowed_actions`（`string[]`）、`sla`（`object`）及可选 `recovery_summary`/`recovery_evidence`/`evidence`/`recovery_requested_at` |
| `data.events` | `object[]` | 工单事件流（按 `created_at, id` 升序），每项含 `id`、`ticket_id`、`event_type`、`actor_id`、`actor_username`、`details`、`source_status`、`created_at` |
| `data.linked_change_orders` | `object[]` | 当前用户可见的关联变更工单摘要数组（`id`、`order_number`、`title`、`status`、`priority`、`incident_id`、`created_at`） |
| `data.latest_recovery` | `object \| null` | 最新一次 `request_confirmation` 恢复说明与证据，无则为 `null` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/tickets/incidents/it_01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/tickets/incidents/it_01")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "ticket": {
      "id": "it_01",
      "ticket_number": "INC-20261229-A1B2C3D4",
      "status": "in_progress",
      "priority": "P1",
      "allowed_actions": ["request_confirmation", "assign", "merge"],
      "sla": {
        "configured": true,
        "clocks": [
          { "kind": "response", "status": "met", "configured": true, "remaining_seconds": 600 },
          { "kind": "restore", "status": "running", "configured": true, "remaining_seconds": 3200 }
        ]
      }
    },
    "events": [],
    "linked_change_orders": [],
    "latest_recovery": null
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Incident ticket not found"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `404` | `Incident ticket not found` | 工单不存在、跨租户或无权查看 |

---

## 执行故障工单流转动作（`POST /api/tickets/incidents/{ticket_id}/actions`）

### 1. 接口描述
- **功能说明**：对故障工单执行指派、认领、开始处理、提交恢复确认、确认关闭、取消或合并操作，同步记录事件、驱动 SLA 计时器与通知发件箱。
- **鉴权与权限**：最低角色 `Viewer`；按动作校验 `incident_ticket:<action>` 资源权限及设备范围；`claim`/`start`/`request_confirmation` 校验责任组成员与处理人身份；`confirm_close` 限创建人或 `System Administrator`；`cancel` 限创建人或 `Administrator`。
- **限额与约束**：
  - 合法 `action`：`assign`、`claim`、`start`、`request_confirmation`、`confirm_close`、`cancel`、`merge`。
  - `assign` 至少指定责任组或受理人；若同时指定则受理人须为责任组有效成员，且组内全部成员须能查看工单设备范围。
  - `request_confirmation` 必填非空 `summary` 与可 JSON 序列化的非空 `evidence`。
  - `merge` 须提供不同且同租户非 `cancelled`/`merged` 的 `target_ticket_id`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/tickets/incidents/{ticket_id}/actions`
- **请求头**：无特有请求头。

### 3. 输入参数

路径参数：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `ticket_id` | Path | 是 | `string` | 故障工单 ID |

请求体为 JSON 对象（`IncidentTicketAction`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `action` | Body | 是 | `string` | 动作：`assign`、`claim`、`start`、`request_confirmation`、`confirm_close`、`cancel`、`merge` |
| `assignment_group_id` | Body | 否 | `string` | 指派责任组 ID（`assign` 时可选），默认 `""` |
| `assignee_id` | Body | 否 | `string` | 指派处理人用户 ID（`assign` 时可选），默认 `""` |
| `target_ticket_id` | Body | 否 | `string` | 目标工单 ID（`merge` 时必填），默认 `""` |
| `reason` | Body | 否 | `string` | 操作原因，默认 `""` |
| `summary` | Body | 否 | `string` | 恢复或关闭摘要（最大 `2000` 字符，`request_confirmation` 时必填），默认 `""` |
| `evidence` | Body | 否 | `object \| null` | 恢复证据（`request_confirmation` 时必填，支持非空对象、数组或字符串），默认 `null` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 更新后的故障工单对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/tickets/incidents/it_01/actions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "action": "request_confirmation",
    "summary": "光模块更换完成，BGP 会话已恢复。",
    "evidence": { "peer_ip": "198.51.100.1", "uptime": "00:15:20" }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/tickets/incidents/it_01/actions",
    json_body={
        "action": "request_confirmation",
        "summary": "光模块更换完成，BGP 会话已恢复。",
        "evidence": {"peer_ip": "198.51.100.1", "uptime": "00:15:20"},
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "it_01",
    "ticket_number": "INC-20261229-A1B2C3D4",
    "status": "pending_confirmation",
    "assignee_username": "bob"
  }
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "Recovery evidence is required"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | 认领人/处理人/创建人/责任组成员身份校验失败 | 无权执行当前工单动作 |
| `404` | `Incident ticket not found` | 工单不存在或不在用户授权范围内 |
| `409` | 终态工单不可操作 / 已被他人认领 / 当前状态不允许该动作 | 状态机冲突 |
| `422` | `Unsupported ticket action` / 缺少责任组或受理人 / 成员越权 / 缺少恢复摘要或证据 / 目标合并工单非法 | 参数或业务约束校验失败 |

---

## 六、工单责任组与成员管理

## 查询工单责任组列表（`GET /api/ticket-assignment-groups`）

### 1. 接口描述
- **功能说明**：查询可见工单责任组列表及其有效（`active`）成员计数 `member_count`。
- **鉴权与权限**：最低角色 `Viewer`；要求具备 `incident_ticket:assign` 权限。`System Administrator` 可查看全部租户，其余用户仅返回本租户责任组。
- **限额与约束**：无分页。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ticket-assignment-groups`
- **请求头**：无特有请求头。

### 3. 输入参数
无路径、查询或请求体参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object[]` | 责任组数组，含 `id`、`tenant_id`、`name`、`description`、`created_by_id`、`created_by_username`、`created_at`、`updated_at`、`member_count`（`integer`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ticket-assignment-groups" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ticket-assignment-groups")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "grp_01",
      "tenant_id": "tenant-default",
      "name": "网络值班组",
      "description": "负责核心与接入网络故障响应",
      "member_count": 4
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permission to view assignment groups"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Insufficient permission to view assignment groups` | 缺少 `incident_ticket:assign` 权限 |

---

## 创建工单责任组（`POST /api/ticket-assignment-groups`）

### 1. 接口描述
- **功能说明**：在当前租户下新建工单责任组。
- **鉴权与权限**：最低角色 `Administrator`；要求具备 `incident_ticket:manage_groups` 权限。租户隔离启用时非 `System Administrator` 必须绑定租户。
- **限额与约束**：同一租户下责任组名称唯一（数据库唯一键冲突返回 `409`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ticket-assignment-groups`
- **请求头**：无特有请求头。

### 3. 输入参数

请求体为 JSON 对象（`AssignmentGroupCreate`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 责任组名称（`1..120` 字符） |
| `description` | Body | 否 | `string` | 责任组说明（最大 `1000` 字符），默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 新建的责任组对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ticket-assignment-groups" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "name": "安全运营组", "description": "处理防火墙与安全告警工单" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ticket-assignment-groups",
    json_body={"name": "安全运营组", "description": "处理防火墙与安全告警工单"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "grp_02",
    "tenant_id": "tenant-default",
    "name": "安全运营组",
    "description": "处理防火墙与安全告警工单"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Assignment group name already exists"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Only administrators can manage assignment groups` / `Administrator must have a tenant assignment` | 缺少管理权限或租户归属 |
| `409` | `Assignment group name already exists` | 责任组名称重复（PostgreSQL `23505`） |
| `422` | `Group name is required` | `name` 去除空白后为空 |

---

## 更新工单责任组（`PUT /api/ticket-assignment-groups/{group_id}`）

### 1. 接口描述
- **功能说明**：更新指定工单责任组的名称与/或描述。
- **鉴权与权限**：最低角色 `Administrator`；要求具备 `incident_ticket:manage_groups` 权限；跨租户（非 `System Administrator`）返回 `404`。
- **限额与约束**：同一租户下责任组名称唯一。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/ticket-assignment-groups/{group_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

路径参数：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | 责任组 ID |

请求体为 JSON 对象（`AssignmentGroupUpdate`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 否 | `string \| null` | 责任组新名称（若传入须为 `1..120` 字符且非全空白） |
| `description` | Body | 否 | `string \| null` | 责任组新说明（最大 `1000` 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 更新后的责任组对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/ticket-assignment-groups/grp_02" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "description": "负责防火墙、VPN 与安全告警响应" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/ticket-assignment-groups/grp_02", json_body={"description": "负责防火墙、VPN 与安全告警响应"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "grp_02",
    "tenant_id": "tenant-default",
    "name": "安全运营组",
    "description": "负责防火墙、VPN 与安全告警响应"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Assignment group name already exists"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Only administrators can manage assignment groups` | 缺少管理权限 |
| `404` | `Assignment group not found` | 责任组不存在或跨租户 |
| `409` | `Assignment group name already exists` | 责任组名称重复（PostgreSQL `23505`） |
| `422` | `Group name is required` | `name` 去除空白后为空 |

---

## 删除工单责任组（`DELETE /api/ticket-assignment-groups/{group_id}`）

### 1. 接口描述
- **功能说明**：删除未被已发布服务目录版本、服务申请历史或活跃故障工单引用的责任组。
- **鉴权与权限**：最低角色 `Administrator`；要求具备 `incident_ticket:manage_groups` 权限。
- **限额与约束**：存在引用时拒绝删除并返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ticket-assignment-groups/{group_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | 责任组 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 删除结果对象 |
| `data.id` | `string` | 被删除的责任组 ID |
| `data.deleted` | `boolean` | 固定 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/ticket-assignment-groups/grp_02" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/ticket-assignment-groups/grp_02")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "id": "grp_02", "deleted": true }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Reassign active incident tickets before deleting this group"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Only administrators can manage assignment groups` | 缺少管理权限 |
| `404` | `Assignment group not found` | 责任组不存在或跨租户 |
| `409` | 被服务目录版本、服务申请或活跃故障工单引用 | 请先解除关联或转派工单 |

---

## 查询责任组成员列表（`GET /api/ticket-assignment-groups/{group_id}/members`）

### 1. 接口描述
- **功能说明**：两种模式：
  1. 未传 `ticket_id`：管理模式，返回组内全部成员记录（含状态、租户、添加人信息）；
  2. 传入 `ticket_id`：候选过滤模式，仅返回同租户、`active` 且对目标故障工单设备范围可见的成员精简列表。
- **鉴权与权限**：最低角色 `Viewer`；未传 `ticket_id` 时要求 `incident_ticket:manage_groups` 管理权限；传入 `ticket_id` 时要求 `incident_ticket:assign` 权限及该工单的 `assign` 范围。
- **限额与约束**：无分页。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ticket-assignment-groups/{group_id}/members`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | 责任组 ID |
| `ticket_id` | Query | 否 | `string \| null` | 故障工单 ID（`1..120` 字符）；传入后按工单可见性筛选可指派成员 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object[]` | 管理模式含 `id`、`group_id`、`user_id`、`username`、`added_by_id`、`added_by_username`、`created_at`、`status`、`tenant_id`、`role`、`role_profile`；候选过滤模式含 `id`、`username`、`role`、`role_profile` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ticket-assignment-groups/grp_01/members?ticket_id=it_01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ticket-assignment-groups/grp_01/members", params={"ticket_id": "it_01"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    { "id": "usr_02", "username": "bob", "role": "Operator", "role_profile": "Network Operator" }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Only actors with assignment permission can view eligible members"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Only administrators can manage assignment groups` / `Only actors with assignment permission can view eligible members` | 缺少对应管理或指派权限 |
| `404` | `Assignment group not found` / `Incident ticket not found` | 责任组或工单不存在/跨租户 |

---

## 添加责任组成员（`POST /api/ticket-assignment-groups/{group_id}/members`）

### 1. 接口描述
- **功能说明**：将指定用户幂等加入工单责任组；添加前校验用户为同租户 `active` 账号，且必须能够查看该组当前名下所有活跃故障工单的设备范围。
- **鉴权与权限**：最低角色 `Administrator`；要求具备 `incident_ticket:manage_groups` 权限。
- **限额与约束**：冲突 `(group_id, user_id)` 时 `DO NOTHING` 并返回既有成员记录。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ticket-assignment-groups/{group_id}/members`
- **请求头**：无特有请求头。

### 3. 输入参数

路径参数：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | 责任组 ID |

请求体为 JSON 对象（`AssignmentGroupMemberCreate`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `user_id` | Body | 是 | `string` | 用户 ID（`1..120` 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 成员记录对象（含 `id`、`group_id`、`user_id`、`username`、`added_by_id`、`added_by_username`、`created_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ticket-assignment-groups/grp_01/members" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "user_id": "usr_03" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/ticket-assignment-groups/grp_01/members", json_body={"user_id": "usr_03"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "gm_01",
    "group_id": "grp_01",
    "user_id": "usr_03",
    "username": "charlie",
    "added_by_id": "usr_01",
    "added_by_username": "alice",
    "created_at": "2026-12-29T06:00:00+00:00"
  }
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "Every assigned group member must be able to view the ticket device scope"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Only administrators can manage assignment groups` | 缺少管理权限 |
| `404` | `Assignment group not found` | 责任组不存在或跨租户 |
| `422` | 用户停用/缺租户/跨租户或无权查看组内活跃故障工单设备范围 | 不满足成员准入校验 |

---

## 移除责任组成员（`DELETE /api/ticket-assignment-groups/{group_id}/members/{user_id}`）

### 1. 接口描述
- **功能说明**：从工单责任组移除指定成员。
- **鉴权与权限**：最低角色 `Administrator`；要求具备 `incident_ticket:manage_groups` 权限。
- **限额与约束**：若该成员名下在该组仍有活跃故障工单，或该组存在待处理服务申请/待审批服务申请，则拒绝移除并返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ticket-assignment-groups/{group_id}/members/{user_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `group_id` | Path | 是 | `string` | 责任组 ID |
| `user_id` | Path | 是 | `string` | 待移除的用户 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 移除结果对象 |
| `data.group_id` | `string` | 责任组 ID |
| `data.user_id` | `string` | 用户 ID |
| `data.removed` | `boolean` | 固定 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/ticket-assignment-groups/grp_01/members/usr_03" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/ticket-assignment-groups/grp_01/members/usr_03")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "group_id": "grp_01", "user_id": "usr_03", "removed": true }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Reassign or clear the user's active tickets before removing this group member"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Only administrators can manage assignment groups` | 缺少管理权限 |
| `404` | `Assignment group not found` | 责任组不存在或跨租户 |
| `409` | 该成员仍有活跃故障工单或活跃/待审批服务申请 | 需先转派后再移除 |

---

## 七、统一工单查询与统计

## 查询统一工单列表（`GET /api/tickets`）

### 1. 接口描述
- **功能说明**：聚合查询故障工单与服务申请的统一工单视图，支持按类型（`all`/`incident`/`service_request`）、状态、关键词及 `my_todo` 分页筛选，并为每条记录计算 `allowed_actions` 与 `next_step`。
- **鉴权与权限**：最低角色 `Viewer`；故障工单按 `incident_ticket:view` + `asset:view` 范围过滤，服务申请按 `service_request:view`（普通用户仅见本人/负责/所在组申请）过滤；两类均无权时返回空列表。
- **限额与约束**：`page >= 1`（默认 `1`），`page_size` 范围 `1..200`（默认 `10`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/tickets`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小值 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `10`，范围 `1..200` |
| `type` | Query | 否 | `string` | 工单类型：`all`（默认）、`incident`、`service_request`（最大 `40` 字符） |
| `status` | Query | 否 | `string` | 精确匹配工单状态（最大 `40` 字符），默认 `""` |
| `search` | Query | 否 | `string` | 模糊搜索标题、单号、描述/申请人（最大 `200` 字符），默认 `""` |
| `my_todo` | Query | 否 | `boolean` | 为 `true` 时仅返回本人待办工单，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object[]` | 统一工单对象数组，含 `source_type`、`source_id`、`ticket_key`、`title`、`status`、`priority`、`requester_username`、`current_owner_username`、`assignment_group_name`、`assignee_username`、`created_at`、`updated_at`、`tenant_id`、`incident_ticket_id`、`service_request_id`、`allowed_actions`（`string[]`）、`next_step`（`string`） |
| `total` | `integer` | 满足条件的总记录数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/tickets?page=1&page_size=10&type=all&my_todo=false" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/tickets",
    params={"page": "1", "page_size": "10", "type": "all", "my_todo": "false"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "source_type": "service_request",
      "source_id": "sr_01",
      "ticket_key": "SR-20261229-9F8E7D6C",
      "title": "申请开通堡垒机临时权限",
      "status": "pending_approval",
      "priority": "P3",
      "requester_username": "bob",
      "current_owner_username": "网络值班组",
      "allowed_actions": ["approve", "reject"],
      "next_step": "等待审批"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 10
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "工单类型无效"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `422` | `工单类型无效` | `type` 不属于 `all`/`incident`/`service_request` |

---

## 获取统一工单统计汇总（`GET /api/tickets/summary`）

### 1. 接口描述
- **功能说明**：按起止日期统计当前用户可见范围内故障工单与服务申请的总量、优先级分布、责任组分布及平均响应/恢复/履约/关闭耗时（基于 UTC 工单事件流）。
- **鉴权与权限**：最低角色 `Viewer`；统计范围严格受 `incident_ticket:view` / `asset:view` 与 `service_request:view` 权限收敛。
- **限额与约束**：`from` 与 `to` 均为必填 ISO 日期（`YYYY-MM-DD`）；`to >= from` 且区间含首尾最多 `366` 天。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/tickets/summary`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `from` | Query | 是 | `string` | 统计起始日期（`YYYY-MM-DD`） |
| `to` | Query | 是 | `string` | 统计结束日期（`YYYY-MM-DD`，含当天） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 统计对象 |
| `data.from` | `string` | 起始日期 |
| `data.to` | `string` | 结束日期 |
| `data.totals` | `object` | 计数汇总：`all`、`incident`、`service_request`、`active`、`closed`（均为 `integer`） |
| `data.by_priority` | `object[]` | 固定 `P1`..`P4` 数组，每项含 `priority`、`count` |
| `data.by_assignment_group` | `object[]` | 按责任组统计，每项含 `id`（`string \| null`）、`name`、`count` |
| `data.durations_seconds` | `object` | 平均耗时（秒，无样本为 `null`）：`first_response_avg`、`incident_restore_avg`、`service_fulfillment_avg`、`close_avg`（均为 `number \| null`） |
| `data.sample_counts` | `object` | 上述 4 项耗时的有效样本数（均为 `integer`） |
| `data.duration_basis` | `string` | 耗时口径说明，固定 `elapsed_utc_ticket_events` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/tickets/summary?from=2026-12-01&to=2026-12-29" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/tickets/summary", params={"from": "2026-12-01", "to": "2026-12-29"})
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "from": "2026-12-01",
    "to": "2026-12-29",
    "totals": { "all": 18, "incident": 10, "service_request": 8, "active": 5, "closed": 12 },
    "by_priority": [
      { "priority": "P1", "count": 2 },
      { "priority": "P2", "count": 4 },
      { "priority": "P3", "count": 10 },
      { "priority": "P4", "count": 2 }
    ],
    "by_assignment_group": [
      { "id": "grp_01", "name": "网络值班组", "count": 12 }
    ],
    "durations_seconds": {
      "first_response_avg": 420.5,
      "incident_restore_avg": 3600.0,
      "service_fulfillment_avg": 7200.25,
      "close_avg": 5400.0
    },
    "sample_counts": {
      "first_response_avg": 15,
      "incident_restore_avg": 8,
      "service_fulfillment_avg": 6,
      "close_avg": 12
    },
    "duration_basis": "elapsed_utc_ticket_events"
  }
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "统计范围最多为 366 天"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `422` | `结束日期不能早于开始日期` / `统计范围最多为 366 天` / `日期范围超出可统计边界` | 日期范围非法 |

---

## 八、服务目录、工作日历与 SLA 策略

## 查询服务目录列表（`GET /api/service-catalog`）

### 1. 接口描述
- **功能说明**：查询当前租户的服务目录项及其当前发布版本信息。管理员默认同时返回未发布/未启用目录项；非管理员仅返回 `active=true` 的已发布项。
- **鉴权与权限**：最低角色 `Viewer`；要求具备 `service_catalog:view` 权限。
- **限额与约束**：按 `name, item_key` 升序返回，不分页。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/service-catalog`
- **请求头**：无特有请求头。

### 3. 输入参数
无路径、查询或请求体参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object[]` | 服务目录项数组，每项含 `id`、`key`、`name`、`description`、`current_version`、`version`、`request_schema`、`requires_approval`、`assignment_group_id`、`approval_group_id`、`fulfillment_instructions`、`acceptance_criteria`、`sla_policy_version_id`、`active` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/service-catalog" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/service-catalog")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "cat_01",
      "key": "vpn-access",
      "name": "VPN 权限开通",
      "description": "申请远程办公 VPN 访问",
      "current_version": 1,
      "version": 1,
      "request_schema": { "fields": [{ "key": "reason", "label": "申请理由", "type": "textarea", "required": true }] },
      "requires_approval": true,
      "assignment_group_id": "grp_01",
      "approval_group_id": "grp_02",
      "active": true
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permission"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Insufficient permission` | 缺少 `service_catalog:view` 权限 |

---

## 创建服务目录项（`POST /api/service-catalog`）

### 1. 接口描述
- **功能说明**：创建服务目录草稿项（初始 `current_version=0`），需再调用发布版本接口后方可对外受理服务申请。
- **鉴权与权限**：最低角色 `Administrator`；要求具备 `service_catalog:create` 权限。
- **限额与约束**：`key` 转小写后须匹配 `[a-z0-9][a-z0-9_-]{0,79}`，同租户内唯一。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/service-catalog`
- **请求头**：无特有请求头。

### 3. 输入参数

请求体为 JSON 对象（`ServiceCatalogItemCreate`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `key` | Body | 是 | `string` | 目录唯一标识（`1..80` 字符，小写字母/数字/下划线/连字符） |
| `name` | Body | 是 | `string` | 目录名称（`1..160` 字符） |
| `description` | Body | 否 | `string` | 目录描述（最大 `2000` 字符），默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 新建的服务目录项对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/service-catalog" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "key": "vlan-assign", "name": "VLAN 分配申请", "description": "办公/业务接入 VLAN 分配" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/service-catalog",
    json_body={"key": "vlan-assign", "name": "VLAN 分配申请", "description": "办公/业务接入 VLAN 分配"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "cat_02",
    "key": "vlan-assign",
    "name": "VLAN 分配申请",
    "description": "办公/业务接入 VLAN 分配",
    "current_version": 0,
    "version": 0,
    "active": false
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "目录标识已存在"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Insufficient permission` | 缺少 `service_catalog:create` 权限 |
| `409` | `目录标识已存在` | 同一租户 `key` 重复 |
| `422` | `目录标识只允许小写字母、数字、下划线和连字符` / `目录名称不能为空` | 参数格式非法 |

---

## 发布服务目录新版本（`POST /api/service-catalog/{item_id}/versions`）

### 1. 接口描述
- **功能说明**：为指定服务目录项发布递增的新版本并激活目录项（`active=true`），固化表单字段定义、审批流开关、责任组与可选 SLA 策略版本。
- **鉴权与权限**：最低角色 `Administrator`；要求具备 `service_catalog:publish` 权限。
- **限额与约束**：
  - 必须指定受理责任组 `assignment_group_id`；`requires_approval=true` 时必须指定 `approval_group_id`；所选责任组须同租户且至少含 1 名有效成员。
  - `request_schema` 格式为 `{"fields": [...]}`，字段支持 `text`/`textarea`/`number`/`select`/`boolean`（`select` 须配 `1..100` 个选项），`key` 须符合 `[A-Za-z][A-Za-z0-9_]{0,63}` 且不重复。
  - 若指定 `sla_policy_version_id`，其必须属于当前租户且 `source_type='service_request'`、`priority='P3'`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/service-catalog/{item_id}/versions`
- **请求头**：无特有请求头。

### 3. 输入参数

路径参数：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `item_id` | Path | 是 | `string` | 服务目录项 ID |

请求体为 JSON 对象（`ServiceCatalogVersionCreate`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `request_schema` | Body | 否 | `object` | 申请表单定义，默认 `{"fields": []}` |
| `requires_approval` | Body | 否 | `boolean` | 是否需要审批，默认 `false` |
| `assignment_group_id` | Body | 否 | `string \| null` | 受理责任组 ID（业务上必填，最大 `120` 字符） |
| `approval_group_id` | Body | 否 | `string \| null` | 审批责任组 ID（`requires_approval=true` 时必填，最大 `120` 字符） |
| `fulfillment_instructions` | Body | 否 | `string` | 办理说明（最大 `4000` 字符），默认 `""` |
| `acceptance_criteria` | Body | 否 | `string` | 验收标准（最大 `4000` 字符），默认 `""` |
| `sla_policy_version_id` | Body | 否 | `string \| null` | 绑定的 SLA 策略版本 ID（最大 `120` 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 发布后的最新服务目录项与版本对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/service-catalog/cat_02/versions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "request_schema": {
      "fields": [{ "key": "vlan_id", "label": "期望 VLAN", "type": "number", "required": true }]
    },
    "requires_approval": true,
    "assignment_group_id": "grp_01",
    "approval_group_id": "grp_02",
    "fulfillment_instructions": "在接入交换机上核查可用 VLAN 并配置。"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/service-catalog/cat_02/versions",
    json_body={
        "request_schema": {"fields": [{"key": "vlan_id", "label": "期望 VLAN", "type": "number", "required": True}]},
        "requires_approval": True,
        "assignment_group_id": "grp_01",
        "approval_group_id": "grp_02",
        "fulfillment_instructions": "在接入交换机上核查可用 VLAN 并配置。",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "cat_02",
    "key": "vlan-assign",
    "current_version": 1,
    "version": 1,
    "requires_approval": true,
    "assignment_group_id": "grp_01",
    "approval_group_id": "grp_02",
    "active": true
  }
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "启用审批时必须指定审批责任组"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Insufficient permission` | 缺少 `service_catalog:publish` 权限 |
| `404` | `服务目录项不存在` | 目录项不存在或跨租户 |
| `422` | 责任组缺失/跨租户/无有效成员 / SLA 策略不匹配 / `request_schema` 非法 | 发布校验失败 |

---

## 查询工单工作日历列表（`GET /api/ticket-work-calendars`）

### 1. 接口描述
- **功能说明**：查询当前租户全部工单工作日历及其当前最新版本的工作时段与节假日配置。
- **鉴权与权限**：最低角色 `Viewer`；要求具备 `service_catalog:view` 权限。
- **限额与约束**：按 `name, id` 排序，不分页。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ticket-work-calendars`
- **请求头**：无特有请求头。

### 3. 输入参数
无路径、查询或请求体参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object[]` | 工作日历数组 |
| `data[].id` | `string` | 工作日历 ID |
| `data[].version_id` | `string` | 当前版本 ID |
| `data[].name` | `string` | 日历名称 |
| `data[].version` | `integer` | 当前版本号 |
| `data[].timezone` | `string` | IANA 时区名称 |
| `data[].schedule` | `object` | 周一至周日（`monday`..`sunday`）工作区间映射，每项为 `{start, end}` 对象数组 |
| `data[].holidays` | `string[]` | 节假日日期数组（`YYYY-MM-DD`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ticket-work-calendars" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ticket-work-calendars")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "cal_01",
      "version_id": "calv_01",
      "name": "标准工作时间",
      "version": 1,
      "timezone": "Asia/Shanghai",
      "schedule": { "monday": [{ "start": "09:00", "end": "18:00" }] },
      "holidays": ["2026-10-01"]
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permission"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Insufficient permission` | 缺少 `service_catalog:view` 权限 |

---

## 创建或升级工单工作日历（`POST /api/ticket-work-calendars`）

### 1. 接口描述
- **功能说明**：未传 `id` 时创建新工作日历（版本 `1`）；传入已有 `id` 时为该日历发布递增新版本，避免影响已绑定旧版本的 SLA 计时。
- **鉴权与权限**：最低角色 `Administrator`；要求具备 `service_catalog:manage_calendar` 权限。
- **限额与约束**：`timezone` 须为合法 IANA 时区名；`schedule` 键仅允许 `monday`..`sunday`，每段为 `HH:MM` 同日非重叠区间（`end` 可为 `24:00`）；`holidays` 最多 `5000` 个 `YYYY-MM-DD` 日期。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ticket-work-calendars`
- **请求头**：无特有请求头。

### 3. 输入参数

请求体为 JSON 对象（`TicketWorkCalendarCreate`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `id` | Body | 否 | `string \| null` | 既有工作日历 ID（传入则发布新版本，最大 `120` 字符） |
| `name` | Body | 是 | `string` | 工作日历名称（`1..160` 字符） |
| `timezone` | Body | 是 | `string` | IANA 时区名称（如 `Asia/Shanghai`，`1..80` 字符） |
| `schedule` | Body | 是 | `object` | 周一至周日工作时段映射（`{"monday": [{"start": "09:00", "end": "18:00"}]}`） |
| `holidays` | Body | 否 | `string[]` | 节假日日期列表（`YYYY-MM-DD`），默认 `[]` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 新建或新版本的工作日历对象（结构同列表项） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ticket-work-calendars" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "7x24 值班日历",
    "timezone": "Asia/Shanghai",
    "schedule": {
      "monday": [{ "start": "00:00", "end": "24:00" }],
      "tuesday": [{ "start": "00:00", "end": "24:00" }]
    },
    "holidays": []
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ticket-work-calendars",
    json_body={
        "name": "7x24 值班日历",
        "timezone": "Asia/Shanghai",
        "schedule": {"monday": [{"start": "00:00", "end": "24:00"}], "tuesday": [{"start": "00:00", "end": "24:00"}]},
        "holidays": [],
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "cal_02",
    "version_id": "calv_02",
    "name": "7x24 值班日历",
    "version": 1,
    "timezone": "Asia/Shanghai",
    "schedule": {
      "monday": [{ "start": "00:00", "end": "24:00" }],
      "tuesday": [{ "start": "00:00", "end": "24:00" }],
      "wednesday": [], "thursday": [], "friday": [], "saturday": [], "sunday": []
    },
    "holidays": []
  }
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "时区须使用有效的 IANA 名称"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Insufficient permission` | 缺少 `service_catalog:manage_calendar` 权限 |
| `404` | `工作日历不存在` | 升级版本时指定的 `id` 不存在或跨租户 |
| `422` | 时区、时段重叠/格式或节假日格式非法 | 参数校验失败 |

---

## 查询工单 SLA 策略列表（`GET /api/ticket-sla-policies`）

### 1. 接口描述
- **功能说明**：查询当前租户全部 SLA 策略历史版本及当前生效状态（`active`）。
- **鉴权与权限**：最低角色 `Viewer`；要求具备 `service_catalog:view` 权限。
- **限额与约束**：按 `name, version DESC` 排序，不分页。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ticket-sla-policies`
- **请求头**：无特有请求头。

### 3. 输入参数
无路径、查询或请求体参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object[]` | SLA 策略版本数组 |
| `data[].id` | `string` | 策略 ID |
| `data[].version_id` | `string` | 策略版本 ID |
| `data[].name` | `string` | 策略名称 |
| `data[].version` | `integer` | 版本号 |
| `data[].source_type` | `string` | 工单类型：`incident` 或 `service_request` |
| `data[].priority` | `string` | 优先级：`P1`、`P2`、`P3`、`P4` |
| `data[].response_target_minutes` | `integer \| null` | 响应目标时限（分钟） |
| `data[].restore_target_minutes` | `integer \| null` | 恢复目标时限（分钟，仅故障工单） |
| `data[].fulfillment_target_minutes` | `integer \| null` | 履约目标时限（分钟，仅服务申请） |
| `data[].warning_before_minutes` | `integer \| null` | 超时前预警分钟数 |
| `data[].calendar_version_id` | `string` | 绑定的工作日历版本 ID |
| `data[].active` | `boolean` | 是否为当前 `(tenant, source_type, priority)` 生效版本 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ticket-sla-policies" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ticket-sla-policies")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "sla_01",
      "version_id": "slav_01",
      "name": "P1 故障 SLA",
      "version": 1,
      "source_type": "incident",
      "priority": "P1",
      "response_target_minutes": 15,
      "restore_target_minutes": 120,
      "fulfillment_target_minutes": null,
      "warning_before_minutes": 15,
      "calendar_version_id": "calv_02",
      "active": true
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permission"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Insufficient permission` | 缺少 `service_catalog:view` 权限 |

---

## 创建或升级工单 SLA 策略（`POST /api/ticket-sla-policies`）

### 1. 接口描述
- **功能说明**：未传 `id` 时创建新 SLA 策略（版本 `1`）；传入已有 `id` 时生成递增新版本，并自动将其设为当前租户 `(source_type, priority)` 的生效策略。
- **鉴权与权限**：最低角色 `Administrator`；要求具备 `service_catalog:manage_sla` 权限。
- **限额与约束**：
  - 响应/恢复/履约三项时限至少设置一项，范围 `1..525600` 分钟（一年）。
  - `incident` 不允许设置 `fulfillment_target_minutes`；`service_request` 不允许设置 `restore_target_minutes`。
  - `calendar_version_id` 必须存在且属于当前租户。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ticket-sla-policies`
- **请求头**：无特有请求头。

### 3. 输入参数

请求体为 JSON 对象（`TicketSlaPolicyCreate`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `id` | Body | 否 | `string \| null` | 既有 SLA 策略 ID（传入则升级版本，最大 `120` 字符） |
| `name` | Body | 是 | `string` | 策略名称（`1..160` 字符） |
| `source_type` | Body | 是 | `string` | 适用类型：`incident` 或 `service_request` |
| `priority` | Body | 是 | `string` | 适用优先级：`P1`、`P2`、`P3`、`P4` |
| `response_target_minutes` | Body | 否 | `integer \| null` | 响应目标时限（分钟，`1..525600`） |
| `restore_target_minutes` | Body | 否 | `integer \| null` | 恢复目标时限（分钟，`1..525600`，仅 `incident`） |
| `fulfillment_target_minutes` | Body | 否 | `integer \| null` | 履约目标时限（分钟，`1..525600`，仅 `service_request`） |
| `warning_before_minutes` | Body | 否 | `integer \| null` | 预警提前分钟数（`1..525600`） |
| `calendar_version_id` | Body | 是 | `string` | 绑定的工作日历版本 ID（`1..120` 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 新建或新版本的 SLA 策略对象（`active` 固定 `true`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ticket-sla-policies" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "P1 故障 SLA",
    "source_type": "incident",
    "priority": "P1",
    "response_target_minutes": 15,
    "restore_target_minutes": 120,
    "warning_before_minutes": 15,
    "calendar_version_id": "calv_02"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ticket-sla-policies",
    json_body={
        "name": "P1 故障 SLA",
        "source_type": "incident",
        "priority": "P1",
        "response_target_minutes": 15,
        "restore_target_minutes": 120,
        "warning_before_minutes": 15,
        "calendar_version_id": "calv_02",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "sla_01",
    "version_id": "slav_01",
    "name": "P1 故障 SLA",
    "version": 1,
    "source_type": "incident",
    "priority": "P1",
    "response_target_minutes": 15,
    "restore_target_minutes": 120,
    "fulfillment_target_minutes": null,
    "warning_before_minutes": 15,
    "calendar_version_id": "calv_02",
    "active": true
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "策略名称或版本已存在"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Insufficient permission` | 缺少 `service_catalog:manage_sla` 权限 |
| `404` | `SLA 策略不存在` | 升级版本时指定的 `id` 不存在或跨租户 |
| `409` | `策略名称或版本已存在` | 唯一键冲突（PostgreSQL `23505`） |
| `422` | 未设置时限 / 类型与时限不匹配 / 工作日历版本无效 | 业务约束校验失败 |

---

## 九、服务申请与关联变更单

## 提交服务申请（`POST /api/service-requests`）

### 1. 接口描述
- **功能说明**：按已发布的服务目录项及指定版本号提交服务申请，固化目录快照、校验动态表单 `details`、初始化 SLA 计时器并投递组通知。若目录开启审批则初始状态为 `pending_approval`，否则直接为 `accepted`。
- **鉴权与权限**：最低角色 `Viewer`；要求具备 `service_request:create` 权限。
- **限额与约束**：传入的 `version` 必须与目录当前激活版本严格一致，否则返回 `409`；`details` 仅允许目录 `request_schema` 中定义的字段（文本上限 `8000` 字符）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/service-requests`
- **请求头**：无特有请求头。

### 3. 输入参数

请求体为 JSON 对象（`ServiceRequestCreate`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `catalog_item_id` | Body | 是 | `string` | 服务目录项 ID（`1..120` 字符） |
| `version` | Body | 是 | `integer` | 期望提交的服务目录版本号（最小值 `1`） |
| `title` | Body | 是 | `string` | 申请标题（`1..240` 字符） |
| `details` | Body | 否 | `object` | 表单明细键值（须严格匹配目录 `request_schema`），默认 `{}` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 新建的服务申请对象（含 `id`、`request_number`、`ticket_key`、`source_type`、`status`、`priority`、`details`、`catalog_snapshot`、`current_owner_username` 等） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/service-requests" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "catalog_item_id": "cat_02",
    "version": 1,
    "title": "三层办公区新增 VLAN",
    "details": { "vlan_id": 120 }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/service-requests",
    json_body={
        "catalog_item_id": "cat_02",
        "version": 1,
        "title": "三层办公区新增 VLAN",
        "details": {"vlan_id": 120},
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "sr_02",
    "request_number": "SR-20261229-11223344",
    "ticket_key": "SR-20261229-11223344",
    "source_type": "service_request",
    "title": "三层办公区新增 VLAN",
    "priority": "P3",
    "status": "pending_approval",
    "details": { "vlan_id": 120 }
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "服务目录版本已变化，请刷新后重新提交"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Insufficient permission` | 缺少 `service_request:create` 权限 |
| `409` | `服务目录版本已变化，请刷新后重新提交` / `服务目录引用了其他租户或已失效的责任组` | 目录版本或引用状态变更 |
| `422` | 标题为空或 `details` 字段/类型/必填校验失败 | 表单校验未通过 |

---

## 获取服务申请详情（`GET /api/service-requests/{request_id}`）

### 1. 接口描述
- **功能说明**：获取服务申请主信息、事件时间线、SLA 计时状态、当前用户可见的关联变更单列表以及计算后的 `allowed_actions` 与 `next_step`。
- **鉴权与权限**：最低角色 `Viewer`；要求具备 `service_request:view` 权限；非管理员/服务台经理/普通 `Operator` 仅可查看本人申请或本人所属受理/审批组的申请（否则返回 `404`）。无权查看的关联变更单在事件中仅脱敏展示 `"关联了变更单"`。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/service-requests/{request_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `request_id` | Path | 是 | `string` | 服务申请 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 详情对象 |
| `data.request` | `object` | 服务申请对象（含 `allowed_actions` 与 `next_step`） |
| `data.events` | `object[]` | 事件流（含 `id`、`event_type`、`actor_id`、`actor_username`、`summary`、`evidence`、`details`、`created_at`） |
| `data.sla` | `object` | SLA 明细（`configured` 及 `clocks` 数组：`response`/`fulfillment`） |
| `data.linked_change_orders` | `object[]` | 可见的关联变更单摘要数组（`id`、`order_number`、`title`、`status`、`priority`、`created_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/service-requests/sr_02" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/service-requests/sr_02")
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "request": {
      "id": "sr_02",
      "request_number": "SR-20261229-11223344",
      "status": "pending_approval",
      "allowed_actions": ["approve", "reject"],
      "next_step": "等待审批"
    },
    "events": [],
    "sla": { "configured": false, "clocks": [] },
    "linked_change_orders": []
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Service request not found"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Insufficient permission` | 缺少 `service_request:view` 权限 |
| `404` | `Service request not found` | 服务申请不存在、跨租户或无权访问 |

---

## 执行服务申请流转动作（`POST /api/service-requests/{request_id}/actions`）

### 1. 接口描述
- **功能说明**：对传统服务申请（`business_kind == "legacy"`）执行审批、拒绝、指派、认领、响应、开始、等待外部、恢复、交付、确认完成、退回、取消或关联变更单等动作，同步推进 SLA 计时器与通知发件箱。
- **鉴权与权限**：最低角色 `Viewer`；按动作实时计算 `_allowed_request_actions`，不在允许集合内的统一返回 `403`。申请人不可审批自己的申请；`confirm_complete`/`return`/`cancel` 允许申请人或管理员操作。
- **限额与约束**：
  - 合法 `action`：`approve`、`reject`、`assign`、`claim`、`acknowledge`、`start`、`wait_external`、`resume`、`deliver`、`confirm_complete`、`return`、`cancel`、`link_change_order`。
  - `reject` / `return` 必填 `reason`；`deliver` 必填 `summary`；`assign` 必填 `assignment_group_id`；`link_change_order` 必填 `change_order_number`。
  - 业务工作流申请（`business_kind != "legacy"`）返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/service-requests/{request_id}/actions`
- **请求头**：无特有请求头。

### 3. 输入参数

路径参数：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `request_id` | Path | 是 | `string` | 服务申请 ID |

请求体为 JSON 对象（`ServiceRequestAction`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `action` | Body | 是 | `string` | 动作：`approve`、`reject`、`assign`、`claim`、`acknowledge`、`start`、`wait_external`、`resume`、`deliver`、`confirm_complete`、`return`、`cancel`、`link_change_order` |
| `assignment_group_id` | Body | 否 | `string \| null` | 受理责任组 ID（`assign` 时必填，最大 `120` 字符） |
| `assignee_id` | Body | 否 | `string \| null` | 受理人用户 ID（`assign` 时可选，须为该组有效成员，最大 `120` 字符） |
| `reason` | Body | 否 | `string` | 原因说明（最大 `1000` 字符，`reject`/`return` 时必填），默认 `""` |
| `summary` | Body | 否 | `string` | 交付或处理摘要（最大 `2000` 字符，`deliver` 时必填），默认 `""` |
| `evidence` | Body | 否 | `object \| null` | 交付证据（任意 JSON 值），默认 `null` |
| `change_order_number` | Body | 否 | `string \| null` | 关联变更单号（`link_change_order` 时必填，最大 `80` 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 更新后的服务申请对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/service-requests/sr_02/actions" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "action": "approve", "summary": "同意分配 VLAN 120" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/service-requests/sr_02/actions",
    json_body={"action": "approve", "summary": "同意分配 VLAN 120"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "sr_02",
    "request_number": "SR-20261229-11223344",
    "status": "accepted"
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "当前账号不能执行此操作"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `当前账号不能执行此操作` | 动作不在当前用户可执行集合内 |
| `404` | `Service request not found` / `Change order not found` | 申请或关联变更单不存在/越权 |
| `409` | `{"code": "BUSINESS_WORKFLOW_REQUEST", "message": "..."}` | 业务工作流申请需走专用接口 |
| `422` | 拒绝/退回原因缺失、交付结果缺失、责任组/成员非法或缺少变更单号 | 动作参数校验失败 |

---

## 关联变更单到服务申请（`POST /api/service-requests/{request_id}/change-orders`）

### 1. 接口描述
- **功能说明**：按变更单编号 `change_order_number` 将变更单幂等关联至指定未结束的服务申请。并发唯一键冲突（PostgreSQL `23505`）会自动重试并按幂等返回既有结果。
- **鉴权与权限**：最低角色 `Viewer`；要求具备 `service_request:link_change_order` 权限，且为管理员、申请人、受理人或所属受理/审批组成员；目标变更单须同租户且通过 `change_order:view` 与设备范围校验。
- **限额与约束**：已结束状态（`completed`/`rejected`/`cancelled`）的服务申请禁止关联变更单。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/service-requests/{request_id}/change-orders`
- **请求头**：无特有请求头。

### 3. 输入参数

路径参数：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `request_id` | Path | 是 | `string` | 服务申请 ID |

请求体为 JSON 对象（`ServiceRequestChangeOrderLink`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `change_order_number` | Body | 是 | `string` | 变更工单编号（如 `BG202612290001`，`1..80` 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 请求是否成功，固定 `true` |
| `data` | `object` | 关联结果对象 |
| `data.created` | `boolean` | 是否本次新建关联（已存在则返回 `false`） |
| `data.linked_change_order` | `object` | 关联变更单摘要（`id`、`order_number`、`title`、`status`、`priority`、`created_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/service-requests/sr_02/change-orders" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "change_order_number": "BG202612290001" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/service-requests/sr_02/change-orders",
    json_body={"change_order_number": "BG202612290001"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "created": true,
    "linked_change_order": {
      "id": "co_01",
      "order_number": "BG202612290001",
      "title": "核心交换机 BGP 描述更新",
      "status": "approved",
      "priority": "medium",
      "created_at": "2026-12-29T05:00:00Z"
    }
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "已结束的服务申请不能关联变更单"
}
```

### 6. 业务错误码
> 公共错误码统一参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误说明（`detail`） | 说明 |
|---|---|---|
| `403` | `Insufficient permission` | 缺少 `service_request:link_change_order` 权限 |
| `404` | `Service request not found` / `Change order not found` | 服务申请或变更单不存在、跨租户或无权查看 |
| `409` | `已结束的服务申请不能关联变更单` | 服务申请已处于 `completed`/`rejected`/`cancelled` |
