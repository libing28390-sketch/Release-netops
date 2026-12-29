# 合规审计与网络巡检接口

本文件覆盖配置合规审计（`backend/api/compliance.py`，6 个接口）与网络巡检管理（`backend/api/inspections.py`，22 个接口），共 **28 个已挂载接口**。公共鉴权、令牌格式与公共错误码分别参见 [authentication.md](../../authentication.md) 与 [error-codes.md](../../error-codes.md)。

> **说明**：`backend/api/compliance.py` 中 6 个路由未在路由函数上显式声明 `require_role` / `require_permission` 依赖（实际访问控制由全局中间件或上游鉴权层决定）；`backend/api/inspections.py` 中全部 22 个路由均通过 `require_role(...)` 显式声明最低角色。

---

## 获取合规概览（`GET /api/compliance/overview`）

### 1. 接口描述
- **功能说明**：确保内置合规规则存在后，返回当前合规评分、未解决发现项统计、Top 问题设备、最近 8 次审计趋势及最近 8 条未解决发现项。
- **鉴权与权限**：路由未显式绑定 `require_role` / `require_permission`（受全局认证策略约束，见 [authentication.md](../../authentication.md)）。
- **限额与约束**：`top_devices` 最多返回 5 台设备；`recent_runs` 最多返回最近 8 次（按 `started_at` 正序排列）；`recent_findings` 最多返回 8 条未解决发现项。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/compliance/overview`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `score` | `integer` | 最新审计综合评分；若无审计记录则无发现项为 `100`，否则按 `max(0, 100 - open_findings * 3)` 计算 |
| `open_findings` | `integer` | 当前未解决（`status != 'resolved'`）发现项总数 |
| `critical_findings` | `integer` | `critical` 级别未解决发现项数 |
| `high_findings` | `integer` | `high` 级别未解决发现项数 |
| `severity_counts` | `object` | 各严重级别（键为严重级别）的计数映射 |
| `category_counts` | `object` | 各规则分类（键为分类名）的计数映射 |
| `top_devices` | `object[]` | 问题最多的前 5 台设备，含 `device_id`、`hostname`、`site`、`platform`、`open_findings` |
| `recent_runs` | `object[]` | 最近 8 次审计趋势，含 `run_id`、`started_at`、`score`、`open_findings`、`total_devices` |
| `recent_findings` | `object[]` | 最近 8 条未解决发现项详情（含关联设备字段 `hostname`、`ip_address`、`site`、`role`、`platform`） |
| `total_devices` | `integer` | 纳管设备总数 |
| `non_compliant_devices` | `integer` | `compliance == "non-compliant"` 的设备数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/compliance/overview" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/compliance/overview")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "score": 88,
  "open_findings": 4,
  "critical_findings": 1,
  "high_findings": 1,
  "severity_counts": { "critical": 1, "high": 1, "medium": 2 },
  "category_counts": { "Management Plane": 2, "Logging and Time": 2 },
  "top_devices": [
    {
      "device_id": "dev-001",
      "hostname": "core-sw-01",
      "site": "DC-SH-01",
      "platform": "cisco_ios",
      "open_findings": 2
    }
  ],
  "recent_runs": [
    {
      "run_id": "run-001",
      "started_at": "2026-12-29T05:00:00Z",
      "score": 88,
      "open_findings": 4,
      "total_devices": 12
    }
  ],
  "recent_findings": [],
  "total_devices": 12,
  "non_compliant_devices": 3
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取合规规则列表（`GET /api/compliance/rules`）

### 1. 接口描述
- **功能说明**：确保 8 条内置基线规则已写入（如 `MGMT-001`、`MGMT-002`、`SNMP-001`、`LOG-001`、`TIME-001`、`AAA-001`、`L2-001`、`CFG-001`），并返回全部启用状态（`enabled = 1`）的合规规则列表。
- **鉴权与权限**：路由未显式绑定 `require_role` / `require_permission`（参见 [authentication.md](../../authentication.md)）。
- **限额与约束**：按 `severity DESC, category, name` 排序返回。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/compliance/rules`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，数组元素字段如下：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 规则 ID（如 `MGMT-001`） |
| `name` | `string` | 规则名称 |
| `description` | `string` | 规则说明 |
| `category` | `string` | 规则分类 |
| `severity` | `string` | 严重级别（如 `critical`、`high`、`medium`） |
| `platforms_json` | `string` | 适用平台原始 JSON 字符串 |
| `platforms` | `string[]` | 解析后的适用平台列表（`["*"]` 表示全部平台） |
| `logic_json` | `string` | 判定逻辑原始 JSON 字符串 |
| `logic` | `object` | 解析后的判定逻辑对象（含 `type` 与可选 `patterns`） |
| `remediation` | `string` | 修复建议 |
| `reference` | `string` | 合规基线参考 |
| `enabled` | `integer` | 是否启用（`1` 表示启用） |
| `is_builtin` | `integer` | 是否内置规则（`1` 表示内置） |
| `created_at` | `string` | 创建时间（ISO-8601 UTC） |
| `updated_at` | `string` | 更新时间（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/compliance/rules" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/compliance/rules")
print(resp.data)
```
- **成功响应示例**：
```json
[
  {
    "id": "MGMT-001",
    "name": "Disable Telnet",
    "description": "Management access must not allow Telnet.",
    "category": "Management Plane",
    "severity": "critical",
    "platforms": ["cisco_ios", "huawei_vrp", "h3c_comware"],
    "logic": { "type": "config_absent_any", "patterns": ["transport input telnet"] },
    "remediation": "Disable Telnet and restrict management access to SSH only.",
    "reference": "Internal Network Device Baseline / Management Plane Hardening",
    "enabled": 1,
    "is_builtin": 1
  }
]
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分页查询合规发现项（`GET /api/compliance/findings`）

### 1. 接口描述
- **功能说明**：按严重级别、状态、分类与关键字分页查询合规审计发现项列表（关联设备基本信息）。
- **鉴权与权限**：路由未显式绑定 `require_role` / `require_permission`（参见 [authentication.md](../../authentication.md)）。
- **限额与约束**：`page >= 1`；`page_size` 范围 `1..200`，默认 `20`。关键字匹配 `cf.title`、`d.hostname`、`d.ip_address`、`cf.rule_id`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/compliance/findings`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `severity` | Query | 否 | `string` | 严重级别过滤，默认 `"all"` |
| `status` | Query | 否 | `string` | 状态过滤，默认 `"all"`（如 `open`、`accepted`、`resolved`） |
| `category` | Query | 否 | `string` | 规则分类过滤，默认 `"all"` |
| `search` | Query | 否 | `string` | 关键字模糊匹配，默认 `""` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 发现项记录列表，含 `compliance_findings` 全部列及 `hostname`、`ip_address`、`site`、`role`、`platform` |
| `total` | `integer` | 匹配总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/compliance/findings?severity=critical&status=open&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/compliance/findings",
    params={'severity': 'critical', 'status': 'open', 'page': '1', 'page_size': '20'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "fnd-001",
      "fingerprint": "dev-001::MGMT-001",
      "rule_id": "MGMT-001",
      "device_id": "dev-001",
      "run_id": "run-001",
      "severity": "critical",
      "category": "Management Plane",
      "title": "Disable Telnet",
      "status": "open",
      "observed_value": "telnet server enable",
      "hostname": "core-sw-01",
      "ip_address": "198.51.100.10",
      "site": "DC-SH-01",
      "role": "core",
      "platform": "huawei_vrp"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取单个合规发现项详情（`GET /api/compliance/findings/{finding_id}`）

### 1. 接口描述
- **功能说明**：按发现项 ID 查询单条合规发现项及关联设备字段详情。
- **鉴权与权限**：路由未显式绑定 `require_role` / `require_permission`（参见 [authentication.md](../../authentication.md)）。
- **限额与约束**：记录不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/compliance/findings/{finding_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `finding_id` | Path | 是 | `string` | 合规发现项 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 发现项 ID |
| `fingerprint` | `string` | 唯一指纹（`<device_id>::<rule_id>`） |
| `rule_id` | `string` | 关联规则 ID |
| `device_id` | `string` | 关联设备 ID |
| `run_id` | `string` | 最近命中的审计运行 ID |
| `severity` | `string` | 严重级别 |
| `category` | `string` | 规则分类 |
| `title` | `string` | 发现项标题 |
| `description` | `string` | 规则描述 |
| `status` | `string` | 状态（如 `open`、`accepted`、`resolved`） |
| `observed_value` | `string` | 实测值/命中关键字 |
| `evidence` | `string` | 命中配置片段或证据文本 |
| `remediation` | `string` | 修复建议 |
| `owner` | `string` | 责任人 |
| `note` | `string` | 处理备注 |
| `first_seen_at` | `string` | 首次发现时间 |
| `last_seen_at` | `string` | 最近发现时间 |
| `resolved_at` | `string \| null` | 解决时间 |
| `hostname` | `string \| null` | 设备主机名 |
| `ip_address` | `string \| null` | 设备 IP 地址 |
| `site` | `string \| null` | 站点 |
| `role` | `string \| null` | 设备角色 |
| `platform` | `string \| null` | 设备平台 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/compliance/findings/fnd-001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/compliance/findings/fnd-001")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "fnd-001",
  "fingerprint": "dev-001::MGMT-001",
  "rule_id": "MGMT-001",
  "device_id": "dev-001",
  "status": "open",
  "severity": "critical",
  "title": "Disable Telnet",
  "observed_value": "telnet server enable",
  "owner": "",
  "note": "",
  "resolved_at": null,
  "hostname": "core-sw-01",
  "ip_address": "198.51.100.10"
}
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `Finding not found` | 指定的发现项不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新合规发现项（`PUT /api/compliance/findings/{finding_id}`）

### 1. 接口描述
- **功能说明**：更新指定合规发现项的处置状态、责任人与备注。当 `status` 设为 `"resolved"` 时自动写入 `resolved_at` 时间戳，否则置为 `null`。
- **鉴权与权限**：路由未显式绑定 `require_role` / `require_permission`（参见 [authentication.md](../../authentication.md)）。
- **限额与约束**：未传字段保持原值不变；记录不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/compliance/findings/{finding_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `finding_id` | Path | 是 | `string` | 合规发现项 ID |
| `status` | Body | 否 | `string \| null` | 新状态（如 `open`、`accepted`、`resolved`） |
| `owner` | Body | 否 | `string \| null` | 处置责任人 |
| `note` | Body | 否 | `string \| null` | 处置备注 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：返回更新后的完整发现项对象，结构与 `GET /api/compliance/findings/{finding_id}` 相同。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/compliance/findings/fnd-001" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"status":"accepted","owner":"netops","note":"迁移窗口前豁免"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/compliance/findings/fnd-001",
    json_body={'status': 'accepted', 'owner': 'netops', 'note': '迁移窗口前豁免'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "fnd-001",
  "rule_id": "MGMT-001",
  "status": "accepted",
  "owner": "netops",
  "note": "迁移窗口前豁免",
  "resolved_at": null
}
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `Finding not found` | 指定的发现项不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行合规审计（`POST /api/compliance/run`）

### 1. 接口描述
- **功能说明**：对指定设备集合（或全部纳管设备）执行启用中的全部合规规则评估，同步更新设备 `compliance` 状态、发现项生命周期（新增/刷新/自动关闭）并记录审计事件 `COMPLIANCE_RUN`。
- **鉴权与权限**：路由未显式绑定 `require_role` / `require_permission`（参见 [authentication.md](../../authentication.md)）。
- **限额与约束**：请求体可为空对象 `{}`；不传 `device_ids` 时扫描全部设备。已处于 `accepted` 状态的发现项再次命中时保持 `accepted`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/compliance/run`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_ids` | Body | 否 | `string[] \| null` | 指定待审计设备 ID 列表；省略或为空时审计全部设备 |
| `author` | Body | 否 | `string` | 发起用户名（优先级高于 `actor_username`，默认 `"admin"`） |
| `actor_username` | Body | 否 | `string` | 备用发起用户名 |
| `actor_id` | Body | 否 | `string \| null` | 发起人 ID |
| `actor_role` | Body | 否 | `string` | 发起人角色，默认 `"Administrator"` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `run_id` | `string` | 本次合规审计运行 ID |
| `total_devices` | `integer` | 参与审计的设备数 |
| `total_rules` | `integer` | 启用中的规则总数 |
| `total_checks` | `integer` | 执行的“设备 × 规则”检查总次数 |
| `passed_checks` | `integer` | 通过检查次数 |
| `failed_checks` | `integer` | 未通过检查次数 |
| `score` | `integer` | 综合得分（0–100，无检查项时为 `100`） |
| `open_findings` | `integer` | 本次审计命中的未合规发现项总数 |
| `severity_counts` | `object` | 本次审计按严重级别汇总计数 |
| `category_counts` | `object` | 本次审计按规则分类汇总计数 |
| `device_issue_counts` | `object` | 本次审计按设备 ID 汇总问题数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/compliance/run" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_ids":["dev-001"],"author":"admin"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/compliance/run", json_body={'device_ids': ['dev-001'], 'author': 'admin'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "run_id": "run-002",
  "total_devices": 1,
  "total_rules": 8,
  "total_checks": 8,
  "passed_checks": 7,
  "failed_checks": 1,
  "score": 88,
  "open_findings": 1,
  "severity_counts": { "critical": 1 },
  "category_counts": { "Management Plane": 1 },
  "device_issue_counts": { "dev-001": 1 }
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询巡检计划列表（`GET /api/inspections/schedules`）

### 1. 接口描述
- **功能说明**：分页获取自动巡检计划列表（按 `created_at DESC` 排序）。
- **鉴权与权限**：需具备 `Viewer` 及以上角色。
- **限额与约束**：`limit` 范围 `1..100`，默认 `20`；`offset >= 0`，默认 `0`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/inspections/schedules`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `20`，范围 `1..100` |
| `offset` | Query | 否 | `integer` | 偏移量，默认 `0`，最小 `0` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 分页结果，含 `total`（`integer`）与 `items`（`object[]`） |
| `data.items[].id` | `string` | 计划 ID |
| `data.items[].name` | `string` | 计划名称 |
| `data.items[].cron_expr` | `string` | Cron 表达式 |
| `data.items[].scope_type` | `string` | 设备范围类型 |
| `data.items[].scope_filter` | `string` | 设备范围筛选值 |
| `data.items[].enabled` | `integer` | 启用标记 |
| `data.items[].last_run_at` | `string \| null` | 上次执行时间 |
| `data.items[].created_by` | `string` | 创建人 |
| `data.items[].created_at` | `string` | 创建时间 |
| `data.items[].updated_at` | `string` | 更新时间 |
| `data.items[].scheduled_at` | `string` | 计划执行时间 |
| `data.items[].expires_at` | `string` | 过期时间 |
| `data.items[].description` | `string` | 计划描述 |
| `data.items[].check_items` | `string` | 巡检指标 JSON 字符串 |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/inspections/schedules?limit=20&offset=0" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/inspections/schedules", params={'limit': '20', 'offset': '0'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "total": 1, "items": [{ "id": "sch-001", "name": "每日核心巡检", "cron_expr": "0 8 * * *", "scope_type": "all", "scope_filter": "", "enabled": 1 }] },
  "message": ""
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建巡检计划（`POST /api/inspections/schedules`）

### 1. 接口描述
- **功能说明**：创建一条启用中的自动巡检计划记录（请求体校验模型 `InspectionScheduleCreate`）。
- **鉴权与权限**：需具备 `Operator` 及以上角色。
- **限额与约束**：`scope_type` 必须属于 `all`、`site`、`role`、`device`、`devices`、`ip`、`tags`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/inspections/schedules`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 计划名称 |
| `scheduled_at` | Body | 是 | `string` | 计划执行时间 |
| `expires_at` | Body | 否 | `string` | 计划过期时间，默认 `""` |
| `cron_expr` | Body | 否 | `string` | Cron 表达式，默认 `""` |
| `scope_type` | Body | 否 | `string` | 范围类型（`all`/`site`/`role`/`device`/`devices`/`ip`/`tags`），默认 `"all"` |
| `scope_filter` | Body | 否 | `string` | 范围筛选值，默认 `""` |
| `description` | Body | 否 | `string` | 计划描述，默认 `""` |
| `check_items` | Body | 否 | `string[]` | 校验模型接受的指标列表，默认 `[]`（注：路由层当前未将该字段透传至 `create_schedule`） |
| `use_admin_creds` | Body | 否 | `boolean` | 是否使用管理员凭据，默认 `false`（注：路由层当前未透传该字段） |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 新建计划对象（含 `id`、`name`、`cron_expr`、`scheduled_at`、`expires_at`、`scope_type`、`scope_filter`、`enabled`、`description`、`check_items`） |
| `message` | `string` | `"巡检计划已创建"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/inspections/schedules" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name":"每日核心巡检","scheduled_at":"2026-12-30T08:00:00+08:00","cron_expr":"0 8 * * *","scope_type":"all"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/inspections/schedules",
    json_body={'name': '每日核心巡检',
     'scheduled_at': '2026-12-30T08:00:00+08:00',
     'cron_expr': '0 8 * * *',
     'scope_type': 'all'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "id": "sch-002", "name": "每日核心巡检", "cron_expr": "0 8 * * *", "scope_type": "all", "scope_filter": "", "enabled": true, "check_items": [] },
  "message": "巡检计划已创建"
}
```

### 6. 业务错误码
无特有业务错误码；校验失败返回 `422`，公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新巡检计划（`PUT /api/inspections/schedules/{schedule_id}`）

### 1. 接口描述
- **功能说明**：按需更新指定巡检计划的属性（使用 `InspectionScheduleUpdate` 并排除值为 `null` 的字段）。
- **鉴权与权限**：需具备 `Operator` 及以上角色。
- **限额与约束**：计划不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/inspections/schedules/{schedule_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `schedule_id` | Path | 是 | `string` | 巡检计划 ID |
| `name` | Body | 否 | `string \| null` | 计划名称 |
| `scheduled_at` | Body | 否 | `string \| null` | 计划执行时间 |
| `expires_at` | Body | 否 | `string \| null` | 过期时间 |
| `cron_expr` | Body | 否 | `string \| null` | Cron 表达式 |
| `scope_type` | Body | 否 | `string \| null` | 设备范围类型 |
| `scope_filter` | Body | 否 | `string \| null` | 设备范围筛选值 |
| `enabled` | Body | 否 | `boolean \| null` | 是否启用 |
| `use_admin_creds` | Body | 否 | `boolean \| null` | 校验模型接受字段（服务层 `allowed` 未包含该列） |
| `description` | Body | 否 | `string \| null` | 描述 |
| `check_items` | Body | 否 | `string[] \| null` | 巡检指标列表 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 更新后的巡检计划记录 |
| `message` | `string` | `"巡检计划已更新"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/inspections/schedules/sch-002" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"enabled":false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/inspections/schedules/sch-002", json_body={'enabled': False})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "id": "sch-002", "name": "每日核心巡检", "enabled": 0 },
  "message": "巡检计划已更新"
}
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `计划不存在` | 指定的巡检计划 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除巡检计划（`DELETE /api/inspections/schedules/{schedule_id}`）

### 1. 接口描述
- **功能说明**：删除指定的巡检计划记录。
- **鉴权与权限**：需具备 `Administrator` 角色。
- **限额与约束**：计划不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/inspections/schedules/{schedule_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `schedule_id` | Path | 是 | `string` | 巡检计划 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object \| null` | 固定返回 `null` |
| `message` | `string` | `"巡检计划已删除"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/inspections/schedules/sch-002" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/inspections/schedules/sch-002")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": null,
  "message": "巡检计划已删除"
}
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `计划不存在` | 指定的巡检计划 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 手动触发巡检（`POST /api/inspections/run`）

### 1. 接口描述
- **功能说明**：按设备范围同步执行一次手动巡检（`trigger_type="manual"`），并发采集指标与评估健康评分后写入 `inspection_runs` 与 `inspection_results`。
- **鉴权与权限**：需具备 `Operator` 及以上角色。
- **限额与约束**：`scope_type` 必须属于 `all`、`site`、`role`、`device`、`devices`、`ip`、`tags`。未匹配到设备或运行失败时返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/inspections/run`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `scope_type` | Body | 否 | `string` | 设备范围类型，默认 `"all"` |
| `scope_filter` | Body | 否 | `string` | 范围筛选值（逗号分隔设备 ID/IP/标签或站点/角色名），默认 `""` |
| `use_admin_creds` | Body | 否 | `boolean` | 是否使用管理员凭据执行采集，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 巡检结果汇总，含 `success`、`run_id`、`total_devices`、`success_count`、`unreachable_count`、`healthy_count`、`warning_count`、`critical_count`、`avg_health_score` |
| `message` | `string` | `"巡检完成"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/inspections/run" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"scope_type":"site","scope_filter":"DC-SH-01","use_admin_creds":false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/inspections/run",
    json_body={'scope_type': 'site', 'scope_filter': 'DC-SH-01', 'use_admin_creds': False},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "success": true,
    "run_id": "ins-run-001",
    "total_devices": 5,
    "success_count": 5,
    "unreachable_count": 0,
    "healthy_count": 4,
    "warning_count": 1,
    "critical_count": 0,
    "avg_health_score": 92.4
  },
  "message": "巡检完成"
}
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `400` | `未找到匹配的设备` / `巡检失败`（动态消息） | 范围未匹配设备或巡检执行异常 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询巡检记录列表（`GET /api/inspections`）

### 1. 接口描述
- **功能说明**：分页获取巡检运行历史记录（按 `started_at DESC` 排序，并补充关联计划/定时任务名称）。
- **鉴权与权限**：需具备 `Viewer` 及以上角色。
- **限额与约束**：`limit` 范围 `1..500`，默认 `20`；`offset >= 0`，默认 `0`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/inspections`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `20`，范围 `1..500` |
| `offset` | Query | 否 | `integer` | 偏移量，默认 `0`，最小 `0` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 分页结果，含 `total`（`integer`）与 `items`（`object[]`） |
| `data.items[].id` | `string` | 巡检运行 ID |
| `data.items[].schedule_id` | `string \| null` | 关联计划 ID |
| `data.items[].trigger_type` | `string` | 触发类型 |
| `data.items[].scope_type` | `string` | 范围类型 |
| `data.items[].scope_filter` | `string` | 范围筛选值 |
| `data.items[].status` | `string` | 状态（`running`/`completed`/`failed`） |
| `data.items[].started_at` | `string` | 开始时间 |
| `data.items[].completed_at` | `string \| null` | 结束时间 |
| `data.items[].total_devices` | `integer` | 设备总数 |
| `data.items[].success_count` | `integer` | 成功设备数 |
| `data.items[].failed_count` | `integer` | 失败设备数 |
| `data.items[].unreachable_count` | `integer` | 不可达设备数 |
| `data.items[].healthy_count` | `integer` | 健康设备数 |
| `data.items[].warning_count` | `integer` | 警告设备数 |
| `data.items[].critical_count` | `integer` | 严重设备数 |
| `data.items[].avg_health_score` | `number \| null` | 平均健康分 |
| `data.items[].created_by` | `string` | 发起人 |
| `data.items[].error_message` | `string \| null` | 错误信息 |
| `data.items[].analysis_summary_json` | `string \| null` | 分析汇总 JSON 字符串 |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/inspections?limit=20&offset=0" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/inspections", params={'limit': '20', 'offset': '0'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "total": 1, "items": [{ "id": "ins-run-001", "trigger_type": "manual", "status": "completed", "total_devices": 5, "avg_health_score": 92.4 }] },
  "message": ""
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询统一执行历史（`GET /api/inspections/execution-history`）

### 1. 接口描述
- **功能说明**：跨巡检、Playbook（需同时具备 `playbook:view` 与 `asset:view` 权限且受租户/资产范围过滤）和配置备份（仅 `Administrator` 可见）统一分页查询执行历史。
- **鉴权与权限**：需具备 `Viewer` 及以上角色。
- **限额与约束**：`page >= 1`；`page_size` 范围 `1..100`；`window_hours` 范围 `0..168`（`0` 表示不限制时间窗）；`query` 最长 200 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/inspections/execution-history`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `10`，范围 `1..100` |
| `trigger_type` | Query | 否 | `string` | 触发类型过滤（`all`/`manual`/`plan`/`job`），默认 `"all"` |
| `source` | Query | 否 | `string` | 来源过滤（`all`/`inspection`/`playbook`/`config_backup`），默认 `"all"` |
| `status` | Query | 否 | `string` | 状态过滤（`all`/`failed`/`partial_failure`/`success`/`running`/`pending`/`awaiting_approval`），默认 `"all"` |
| `window_hours` | Query | 否 | `integer` | 最近小时数时间窗，默认 `0`，范围 `0..168` |
| `query` | Query | 否 | `string` | 关键字（匹配名称、创建人或状态），最长 200 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 分页对象，含 `items`（`object[]`）、`total`、`page`、`page_size` |
| `data.items[].id` | `string` | 执行记录 ID |
| `data.items[].source` | `string` | 来源（`inspection`/`playbook`/`config_backup`） |
| `data.items[].started_at` | `string` | 开始时间 |
| `data.items[].ended_at` | `string \| null` | 结束时间 |
| `data.items[].trigger_type` | `string` | 触发类型（`manual`/`plan`/`job`） |
| `data.items[].status` | `string` | 执行状态 |
| `data.items[].total_devices` | `integer` | 目标设备总数 |
| `data.items[].success_count` | `integer` | 成功数 |
| `data.items[].failed_count` | `integer` | 失败数 |
| `data.items[].partial_count` | `integer` | 部分成功数 |
| `data.items[].skipped_count` | `integer` | 跳过数 |
| `data.items[].created_by` | `string` | 发起人 |
| `data.items[].name` | `string \| null` | 任务/计划名称 |
| `data.items[].duration_ms` | `integer \| null` | 持续时长（毫秒） |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/inspections/execution-history?page=1&page_size=10&source=inspection&window_hours=24" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/inspections/execution-history",
    params={'page': '1', 'page_size': '10', 'source': 'inspection', 'window_hours': '24'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "items": [{ "id": "ins-run-001", "source": "inspection", "trigger_type": "manual", "status": "completed", "total_devices": 5, "duration_ms": 4200 }], "total": 1, "page": 1, "page_size": 10 },
  "message": ""
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取近期执行状态汇总（`GET /api/inspections/execution-summary`）

### 1. 接口描述
- **功能说明**：按最近 24 小时窗口统计当前用户可见执行记录的状态分布（巡检、有权限时的 Playbook、管理员可见的配置备份）。
- **鉴权与权限**：需具备 `Viewer` 及以上角色。
- **限额与约束**：时间窗固定为 `24` 小时。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/inspections/execution-summary`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data.pending` | `integer` | 待执行/待审批数 |
| `data.running` | `integer` | 执行中数 |
| `data.success` | `integer` | 成功/已完成数 |
| `data.abnormal` | `integer` | 异常/失败/跳过数 |
| `data.total` | `integer` | 汇总总数 |
| `data.window_hours` | `integer` | 统计时间窗（固定 `24`） |
| `data.window_started_at` | `string` | 统计起点 UTC 时间 |
| `data.generated_at` | `string` | 生成时间 UTC |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/inspections/execution-summary" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/inspections/execution-summary")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "pending": 0, "running": 1, "success": 12, "abnormal": 1, "total": 14, "window_hours": 24, "window_started_at": "2026-12-28T06:00:00+00:00", "generated_at": "2026-12-29T06:00:00+00:00" },
  "message": ""
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询单设备巡检历史（`GET /api/inspections/device/{device_id}/history`）

### 1. 接口描述
- **功能说明**：获取指定设备最近的巡检结果记录列表（按 `checked_at DESC` 排序）。
- **鉴权与权限**：需具备 `Viewer` 及以上角色。
- **限额与约束**：`limit` 范围 `1..50`，默认 `10`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/inspections/device/{device_id}/history`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `10`，范围 `1..50` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object[]` | `inspection_results` 记录数组（含 `id`、`run_id`、`device_id`、`hostname`、`ip_address`、`platform`、`ping_ok`、`ssh_ok`、`health_score`、`health_status`、`cpu_usage`、`memory_usage`、`temperature`、`compliance_status`、`findings_json`、`metrics_json`、`raw_outputs_json`、`analysis_json`、`checked_at` 等） |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/inspections/device/dev-001/history?limit=10" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/inspections/device/dev-001/history", params={'limit': '10'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [{ "id": "res-001", "run_id": "ins-run-001", "device_id": "dev-001", "hostname": "core-sw-01", "health_score": 95, "health_status": "healthy", "checked_at": "2026-12-29T08:00:00+08:00" }],
  "message": ""
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 对比两次巡检结果（`GET /api/inspections/compare`）

### 1. 接口描述
- **功能说明**：对比两次巡检运行的设备增删与状态变化（健康状态变更、健康评分波动 `>= 10` 或 Ping 可达性变更）。
- **鉴权与权限**：需具备 `Viewer` 及以上角色。
- **限额与约束**：`run_a` 与 `run_b` 均为必选参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/inspections/compare`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_a` | Query | 是 | `string` | 第一次巡检运行 ID |
| `run_b` | Query | 是 | `string` | 第二次巡检运行 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data.run_a` | `string` | 第一次巡检 ID |
| `data.run_b` | `string` | 第二次巡检 ID |
| `data.total_devices_a` | `integer` | 第一次巡检设备数 |
| `data.total_devices_b` | `integer` | 第二次巡检设备数 |
| `data.changes` | `object[]` | 变更列表，含 `device_id`、`hostname`、`change`（`added`/`removed`/`changed`）及可选 `details`（`string[]`） |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/inspections/compare?run_a=ins-run-001&run_b=ins-run-002" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/inspections/compare",
    params={'run_a': 'ins-run-001', 'run_b': 'ins-run-002'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "run_a": "ins-run-001", "run_b": "ins-run-002", "total_devices_a": 5, "total_devices_b": 5, "changes": [{ "device_id": "dev-001", "hostname": "core-sw-01", "change": "changed", "details": ["健康评分: 95 → 75"] }] },
  "message": ""
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询巡检指标定义（`GET /api/inspections/items/all`）

### 1. 接口描述
- **功能说明**：检索巡检指标库。不传 `page` 时返回完整数组；传入 `page` 时返回带 `facets` 分面统计的分页对象。
- **鉴权与权限**：需具备 `Viewer` 及以上角色。
- **限额与约束**：`page >= 1`；`page_size` 范围 `1..100`，默认 `20`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/inspections/items/all`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 关键字（匹配 `name`/`name_zh`/`check_key`/`command`/`description`/`vendor`） |
| `category` | Query | 否 | `string` | 按分类过滤 |
| `method` | Query | 否 | `string` | 按采集方式过滤（如 `SNMP`/`SSH`/`SHELL`） |
| `vendor` | Query | 否 | `string` | 按厂商模糊过滤 |
| `page` | Query | 否 | `integer \| null` | 页码，不传则返回全量数组 |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object \| object[]` | 未传 `page` 时为指标数组；传 `page` 时为含 `items`、`total`、`page`、`page_size`、`total_pages`、`facets`（`all`/`categories`/`methods`/`vendors`）的分页对象 |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/inspections/items/all?category=performance&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/inspections/items/all",
    params={'category': 'performance', 'page': '1', 'page_size': '20'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "items": [{ "id": "itm-001", "name": "CPU Usage", "name_zh": "CPU 利用率", "category": "performance", "check_key": "cisco_cpu", "method": "SNMP", "parse_type": "numeric", "threshold_direction": "above" }], "total": 1, "page": 1, "page_size": 20, "total_pages": 1, "facets": { "all": 1, "categories": { "performance": 1 }, "methods": { "SNMP": 1 }, "vendors": { "cisco_ios": 1 } } },
  "message": ""
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建巡检指标（`POST /api/inspections/items`）

### 1. 接口描述
- **功能说明**：新增一条巡检指标定义（请求体模型 `InspectionItemCreate`）。
- **鉴权与权限**：需具备 `Operator` 及以上角色。
- **限额与约束**：`parse_type` 仅允许 `numeric`/`count`/`diff`/`status`；`threshold_direction` 仅允许 `above`/`below`；阈值须为有限数值。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/inspections/items`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 英文名称 |
| `name_zh` | Body | 是 | `string` | 中文名称 |
| `category` | Body | 是 | `string` | 指标分类 |
| `check_key` | Body | 是 | `string` | 指标唯一标识键 |
| `description` | Body | 否 | `string` | 描述，默认 `""` |
| `method` | Body | 否 | `string` | 采集方式，默认 `"SNMP"` |
| `command` | Body | 否 | `string` | CLI 采集命令，默认 `""` |
| `script_id` | Body | 否 | `string` | 脚本 ID，默认 `""` |
| `warning_threshold` | Body | 否 | `number \| null` | 告警阈值 |
| `critical_threshold` | Body | 否 | `number \| null` | 严重阈值 |
| `parse_type` | Body | 否 | `string` | 解析类型（`numeric`/`count`/`diff`/`status`），默认 `"numeric"` |
| `expected_value` | Body | 否 | `string` | 期望值（用于状态/合规类指标），默认 `""` |
| `unit` | Body | 否 | `string` | 单位，默认 `""` |
| `threshold_direction` | Body | 否 | `string` | 阈值比较方向（`above`/`below`），默认 `"above"` |
| `vendor` | Body | 否 | `string` | 适用厂商/平台，默认 `""` |
| `oid` | Body | 否 | `string` | SNMP OID，默认 `""` |
| `use_admin_creds` | Body | 否 | `boolean` | 是否使用管理员凭据，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 新建的巡检指标对象（含生成 `id`、`created_at`、`updated_at`） |
| `message` | `string` | `"巡检指标已创建"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/inspections/items" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name":"CPU Usage","name_zh":"CPU 利用率","category":"performance","check_key":"custom_cpu","method":"SNMP","warning_threshold":75,"critical_threshold":90}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/inspections/items",
    json_body={'name': 'CPU Usage',
     'name_zh': 'CPU 利用率',
     'category': 'performance',
     'check_key': 'custom_cpu',
     'method': 'SNMP',
     'warning_threshold': 75,
     'critical_threshold': 90},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "id": "itm-002", "name": "CPU Usage", "name_zh": "CPU 利用率", "category": "performance", "check_key": "custom_cpu", "method": "SNMP", "warning_threshold": 75, "critical_threshold": 90, "use_admin_creds": false },
  "message": "巡检指标已创建"
}
```

### 6. 业务错误码
无特有业务错误码；校验失败返回 `422`，公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新巡检指标（`PUT /api/inspections/items/{item_id}`）

### 1. 接口描述
- **功能说明**：局部更新指定巡检指标定义（`exclude_unset=True`）。
- **鉴权与权限**：需具备 `Operator` 及以上角色。
- **限额与约束**：无有效更新字段或指标不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/inspections/items/{item_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `item_id` | Path | 是 | `string` | 巡检指标 ID |
| `name` | Body | 否 | `string \| null` | 英文名称 |
| `name_zh` | Body | 否 | `string \| null` | 中文名称 |
| `category` | Body | 否 | `string \| null` | 分类 |
| `check_key` | Body | 否 | `string \| null` | 指标键 |
| `description` | Body | 否 | `string \| null` | 描述 |
| `method` | Body | 否 | `string \| null` | 采集方式 |
| `command` | Body | 否 | `string \| null` | 采集命令 |
| `script_id` | Body | 否 | `string \| null` | 脚本 ID |
| `warning_threshold` | Body | 否 | `number \| null` | 告警阈值 |
| `critical_threshold` | Body | 否 | `number \| null` | 严重阈值 |
| `parse_type` | Body | 否 | `string \| null` | 解析类型（`numeric`/`count`/`diff`/`status`） |
| `expected_value` | Body | 否 | `string \| null` | 期望值 |
| `unit` | Body | 否 | `string \| null` | 单位 |
| `threshold_direction` | Body | 否 | `string \| null` | 阈值方向（`above`/`below`） |
| `vendor` | Body | 否 | `string \| null` | 厂商/平台 |
| `oid` | Body | 否 | `string \| null` | SNMP OID |
| `use_admin_creds` | Body | 否 | `boolean \| null` | 是否使用管理员凭据 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 更新后的巡检指标记录 |
| `message` | `string` | `"指标已更新"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/inspections/items/itm-002" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"warning_threshold":80}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/inspections/items/itm-002", json_body={'warning_threshold': 80})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "id": "itm-002", "check_key": "custom_cpu", "warning_threshold": 80 },
  "message": "指标已更新"
}
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `指标不存在` | 指定的指标 ID 不存在或请求体无有效可更新字段 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除巡检指标（`DELETE /api/inspections/items/{item_id}`）

### 1. 接口描述
- **功能说明**：删除指定的巡检指标定义。
- **鉴权与权限**：需具备 `Operator` 及以上角色。
- **限额与约束**：删除结果通过 `success` 布尔值返回（不存在时返回 `success: false`）。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/inspections/items/{item_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `item_id` | Path | 是 | `string` | 巡检指标 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否删除成功 |
| `message` | `string` | `"指标已删除"` 或 `"删除失败"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/inspections/items/itm-002" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/inspections/items/itm-002")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "指标已删除"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取设备指标趋势（`GET /api/inspections/device/{device_id}/trend`）

### 1. 接口描述
- **功能说明**：提取指定设备在最近 `days` 天内某巡检指标 `check_key` 的历史数值序列，并根据指标中文名推断单位（`%`、`°C`、`个` 或 `""`）。
- **鉴权与权限**：需具备 `Viewer` 及以上角色。
- **限额与约束**：`days` 范围 `1..90`，默认 `30`；`run_limit` 范围 `1..500`，默认 `100`。非数值或对象值点会被跳过。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/inspections/device/{device_id}/trend`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `metric` | Query | 是 | `string` | 指标 `check_key` |
| `days` | Query | 否 | `integer` | 查询天数窗口，默认 `30`，范围 `1..90` |
| `run_limit` | Query | 否 | `integer` | 最大读取历史巡检条数，默认 `100`，范围 `1..500` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `device_id` | `string` | 设备 ID |
| `metric` | `string` | 查询的指标 `check_key` |
| `unit` | `string` | 推断的单位（`%`/`°C`/`个`/`""`） |
| `first_inspection` | `boolean` | 该时间窗内是否无任何巡检记录 |
| `series` | `object[]` | 时序数据点列表，每项含 `ts`（`string`）与 `value`（`number`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/inspections/device/dev-001/trend?metric=cisco_cpu&days=30&run_limit=100" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/inspections/device/dev-001/trend",
    params={'metric': 'cisco_cpu', 'days': '30', 'run_limit': '100'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "device_id": "dev-001",
  "metric": "cisco_cpu",
  "unit": "%",
  "first_inspection": false,
  "series": [{ "ts": "2026-12-28T08:00:00+08:00", "value": 24.5 }, { "ts": "2026-12-29T08:00:00+08:00", "value": 28.0 }]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询巡检关联规则列表（`GET /api/inspections/correlation-rules`）

### 1. 接口描述
- **功能说明**：获取全部巡检风险关联规则（按 `created_at DESC` 排序）。
- **鉴权与权限**：需具备 `Viewer` 及以上角色。
- **限额与约束**：无额外参数限制。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/inspections/correlation-rules`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object[]` | 关联规则数组，每项含 `id`、`name`、`name_zh`、`description`、`severity`、`suggestion`、`conditions_json`、`enabled`、`created_at`、`updated_at` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/inspections/correlation-rules" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/inspections/correlation-rules")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [{ "id": "cor-001", "name": "High CPU + Memory", "name_zh": "CPU与内存双高", "severity": "warning", "suggestion": "排查异常进程", "conditions_json": "[]", "enabled": 1 }]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建巡检关联规则（`POST /api/inspections/correlation-rules`）

### 1. 接口描述
- **功能说明**：新增一条巡检风险关联规则。
- **鉴权与权限**：需具备 `Operator` 及以上角色。
- **限额与约束**：`conditions` 会序列化写入 `conditions_json`；`enabled` 布尔值落库为 `1`/`0`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/inspections/correlation-rules`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 否 | `string` | 英文规则名，默认 `""` |
| `name_zh` | Body | 否 | `string` | 中文规则名，默认 `""` |
| `description` | Body | 否 | `string` | 规则描述，默认 `""` |
| `severity` | Body | 否 | `string` | 严重级别，默认 `"warning"` |
| `suggestion` | Body | 否 | `string` | 处置建议，默认 `""` |
| `conditions` | Body | 否 | `object[]` | 匹配条件列表，默认 `[]` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 含新建规则 `id`（`string`） |
| `message` | `string` | `"关联规则已创建"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/inspections/correlation-rules" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name":"High CPU + Memory","name_zh":"CPU与内存双高","severity":"warning","conditions":[],"enabled":true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/inspections/correlation-rules",
    json_body={'name': 'High CPU + Memory',
     'name_zh': 'CPU与内存双高',
     'severity': 'warning',
     'conditions': [],
     'enabled': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "id": "cor-002" },
  "message": "关联规则已创建"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新巡检关联规则（`PUT /api/inspections/correlation-rules/{rule_id}`）

### 1. 接口描述
- **功能说明**：局部更新指定的巡检风险关联规则（白名单字段：`name`、`name_zh`、`description`、`severity`、`suggestion`、`conditions`、`enabled`）。
- **鉴权与权限**：需具备 `Operator` 及以上角色。
- **限额与约束**：规则不存在时返回 `404`；请求体无白名单字段时原样返回且提示 `"无变更"`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/inspections/correlation-rules/{rule_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rule_id` | Path | 是 | `string` | 关联规则 ID |
| `name` | Body | 否 | `string` | 英文规则名 |
| `name_zh` | Body | 否 | `string` | 中文规则名 |
| `description` | Body | 否 | `string` | 描述 |
| `severity` | Body | 否 | `string` | 严重级别 |
| `suggestion` | Body | 否 | `string` | 处置建议 |
| `conditions` | Body | 否 | `object[]` | 匹配条件列表 |
| `enabled` | Body | 否 | `boolean` | 是否启用 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 更新后的关联规则对象 |
| `message` | `string` | `"规则已更新"` 或 `"无变更"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/inspections/correlation-rules/cor-002" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"enabled":false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/inspections/correlation-rules/cor-002", json_body={'enabled': False})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "id": "cor-002", "name": "High CPU + Memory", "enabled": 0 },
  "message": "规则已更新"
}
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `规则不存在` | 指定的关联规则 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除巡检关联规则（`DELETE /api/inspections/correlation-rules/{rule_id}`）

### 1. 接口描述
- **功能说明**：删除指定的巡检风险关联规则。
- **鉴权与权限**：需具备 `Operator` 及以上角色。
- **限额与约束**：规则不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/inspections/correlation-rules/{rule_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rule_id` | Path | 是 | `string` | 关联规则 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `message` | `string` | `"规则已删除"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/inspections/correlation-rules/cor-002" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/inspections/correlation-rules/cor-002")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "规则已删除"
}
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `规则不存在` | 指定的关联规则 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 导出巡检或作业报表（`GET /api/inspections/{run_id}/export`）

### 1. 接口描述
- **功能说明**：将指定巡检运行记录（`source=inspection`）或 Playbook 作业执行记录（`source=playbook`，会执行作用域校验与输出读取审计）导出为 `xlsx`、`html`、`json` 或 `pdf` 文件流。
- **鉴权与权限**：需具备 `Viewer` 及以上角色；当 `source=playbook` 时额外执行 `_assert_execution_scope(..., action='view')`。
- **限额与约束**：`format` 仅支持 `xlsx`、`html`、`json`、`pdf`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/inspections/{run_id}/export`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | 巡检运行 ID 或 Playbook 执行 ID |
| `format` | Query | 否 | `string` | 导出格式（`xlsx`/`html`/`json`/`pdf`），默认 `"xlsx"` |
| `source` | Query | 否 | `string` | 数据源（`inspection`/`playbook`），默认 `"inspection"` |
| `customer_name` | Query | 否 | `string` | 客户名称（用于 HTML/PDF 报表），默认 `""` |
| `engineer_name` | Query | 否 | `string` | 工程师名称（用于 HTML/PDF 报表），默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：二进制或文本文件下载流（`Content-Disposition: attachment`），`Content-Type` 按 `format` 为：
  - `xlsx`: `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`
  - `html`: `text/html`
  - `json`: `application/json`
  - `pdf`: `application/pdf`
- 文件名格式：`<system_name>_Inspection_<run_id>_<YYYYMMDD>.<format>`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -OJ "https://<nexora-host>/api/inspections/ins-run-001/export?format=pdf&source=inspection&customer_name=ACME" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/inspections/ins-run-001/export",
    params={'format': 'pdf', 'source': 'inspection', 'customer_name': 'ACME'},
)
print(resp.data)
```
- **成功响应示例**：
```text
HTTP/1.1 200 OK
Content-Type: application/pdf
Content-Disposition: attachment; filename="Nexora_Inspection_ins-run-001_20261229.pdf"
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `400` | `不支持的导出格式` | `format` 不在支持集合中 |
| `404` | `巡检记录不存在` / `Playbook 记录不存在` | 目标运行记录不存在 |
| `500` | `报表生成失败 (<format>): ...` | 报表生成异常 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取巡检运行详情（`GET /api/inspections/{run_id}`）

### 1. 接口描述
- **功能说明**：获取单次巡检运行的汇总信息及其关联的全部设备级巡检结果明细（`results` 按 `health_score ASC, hostname ASC` 排序）。
- **鉴权与权限**：需具备 `Viewer` 及以上角色。
- **限额与约束**：巡检记录不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/inspections/{run_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | 巡检运行 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `data` | `object` | 巡检运行主记录（同 `GET /api/inspections` 单项）及 `results`（`object[]`，设备级巡检结果列表） |
| `message` | `string` | 提示信息（空串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/inspections/ins-run-001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/inspections/ins-run-001")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": { "id": "ins-run-001", "status": "completed", "total_devices": 1, "results": [{ "device_id": "dev-001", "hostname": "core-sw-01", "health_score": 95, "health_status": "healthy" }] },
  "message": ""
}
```

### 6. 业务错误码

| HTTP 状态码 | 详情消息 | 说明 |
|---|---|---|
| `404` | `巡检记录不存在` | 指定的巡检运行 ID 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 解析巡检命令原始输出（`POST /api/inspections/parse-output`）

### 1. 接口描述
- **功能说明**：使用匹配的 TextFSM 模板解析单条设备命令的原始回显文本，返回结构化记录及字段列表。
- **鉴权与权限**：需具备 `Viewer` 及以上角色。
- **限额与约束**：缺少参数、输出为空或未找到对应模板时返回 HTTP `200` 且 `success: false`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/inspections/parse-output`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `platform` | Body | 是 | `string` | 设备解析平台（如 `cisco_ios`） |
| `command` | Body | 是 | `string` | 执行的 CLI 命令 |
| `output` | Body | 是 | `string` | 设备原始输出文本 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功 |
| `message` | `string` | 结果说明 |
| `has_template` | `boolean` | 仅未找到解析模板时出现，固定为 `false` |
| `data` | `object \| null` | 成功时含 `records`（`object[]`）、`count`（`integer`）、`fields`（`string[]`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/inspections/parse-output" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"platform":"cisco_ios","command":"show ip interface brief","output":"Interface IP-Address OK? Method Status Protocol\nGi0/1 198.51.100.1 YES manual up up"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/inspections/parse-output",
    json_body={'platform': 'cisco_ios',
     'command': 'show ip interface brief',
     'output': 'Interface IP-Address OK? Method Status Protocol\n'
               'Gi0/1 198.51.100.1 YES manual up up'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "解析成功，共 1 条记录",
  "data": { "records": [{ "intf": "Gi0/1", "ipaddr": "198.51.100.1", "status": "up", "proto": "up" }], "count": 1, "fields": ["intf", "ipaddr", "status", "proto"] }
}
```

### 6. 业务错误码
无 HTTP 错误码；参数缺失、输出为空或无模板时均返回 HTTP `200` 且 `success: false`。公共错误码参见 [error-codes.md](../../error-codes.md)。
