# 配置漂移、企业级配置搜索与结构化差异分析接口

本文件覆盖配置漂移检测与选择性回滚预览、企业级配置搜索与索引工作台、以及结构化配置差异/风险/合规/黄金基线/变更验证工作流接口，共 **38 个接口**（来自 `backend/api/config_drift.py` 8 个 + `backend/api/config_search.py` 15 个 + `backend/api/config_diff_analysis.py` 15 个）。

- 认证、会话、RBAC 角色与权限模型参见 [authentication.md](../../authentication.md)。
- 公共错误码与响应格式参见 [error-codes.md](../../error-codes.md)。
- **全局鉴权说明**：主应用挂载了全局 `enforce_api_access` 依赖；各接口标注的 `require_role(...)` 或 `require_permission(resource, action)` 为额外细粒度授权要求。
- **配置搜索枚举常量**：
  - `SEARCH_TYPES`：`AUTO`、`TEXT`、`EXACT_TEXT`、`IPV4`、`IPV6`、`CIDR`、`VLAN`、`ASN`、`INTERFACE`、`PROTOCOL`、`REGEX`、`STRUCTURED`。
  - `SEARCH_SCOPES`：`LATEST_VALID_RUNNING`、`LATEST_RUNNING`、`ALL_LATEST`、`HISTORY`、`RUNNING_HISTORY`、`STARTUP_HISTORY`、`BASELINE`、`TIME_RANGE`、`SPECIFIC_VERSION`、`TEMPLATES`。
  - **搜索限额**：`MAX_QUERY_LENGTH=512`，`MAX_REGEX_LENGTH=256`，`MAX_FILE_READS=500`，`MAX_SNAPSHOT_CANDIDATES=2000`，`MAX_MATCHES_PER_DEVICE=200`，索引解析版本 `ncm-search-v1`。
- **差异分析引擎版本**：`NORMALIZATION_VERSION=ncm-normalize-v4`，`PARSER_VERSION=ncm-object-v2`，`RISK_RULE_VERSION=risk-v2`。

---

## 获取配置漂移汇总状态（`GET /api/config-drift/summary`）

### 1. 接口描述
- **功能说明**：仅读取缓存的 `config_drift_results` 最新汇总计数（漂移数、异常数及数据新鲜度），绝不触发后台扫描。
- **鉴权与权限**：要求角色至少为 `Viewer`；强制执行 `asset:view` 资源范围及站点作用域校验。
- **限额与约束**：若最新缓存时间距今超过 `10` 分钟返回 `status: "stale"`；无缓存返回 `status: "unavailable"`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-drift/summary`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 站点 ID；传 `all`（默认）表示所有授权站点 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 状态：`ready`、`stale` 或 `unavailable` |
| `reason` | `string` | 非 `ready` 时的说明文案；`ready` 时为 `""` |
| `drifted` | `integer \| null` | 漂移设备数（仅 `ready` 时非空） |
| `errors` | `integer \| null` | 检测失败设备数（仅 `ready` 时非空） |
| `as_of` | `string \| null` | 最新检测时间（ISO-8601） |
| `scope` | `object` | 统计范围：`site_id`、`kind`（`site` / `all_authorized_sites`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-drift/summary?site_id=all" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-drift/summary", params={'site_id': 'all'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "status": "ready",
  "reason": "",
  "drifted": 2,
  "errors": 0,
  "as_of": "2026-12-29T05:55:00+00:00",
  "scope": {
    "site_id": "all",
    "kind": "all_authorized_sites"
  }
}
```

### 6. 业务错误码
无特有业务错误码；站点越权与公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取全网配置漂移扫描结果并按需触发后台扫描（`GET /api/config-drift/scan`）

### 1. 接口描述
- **功能说明**：立即返回当前缓存的设备最新漂移结果；若 `force=true`、无缓存或结果超过 `600` 秒（10 分钟）未更新，则异步启动后台守护线程刷新漂移结果。
- **鉴权与权限**：要求角色至少为 `Viewer`；强制执行 `asset:view` 及站点作用域校验。
- **限额与约束**：同一时刻最多运行一个后台漂移扫描线程（互斥锁去重）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-drift/scan`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `force` | Query | 否 | `boolean` | 为 `true` 时强制触发后台重新扫描，默认 `false` |
| `site_id` | Query | 否 | `string` | 站点 ID；传 `all`（默认）表示所有授权站点 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `total` | `integer` | 返回设备总数 |
| `drifted` | `integer` | 状态为 `drifted` 的设备数 |
| `compliant` | `integer` | 状态为 `compliant` 的设备数 |
| `no_baseline` | `integer` | 状态为 `no_baseline` 的设备数 |
| `items` | `object[]` | 每设备漂移结果（`device_id`、`hostname`、`ip_address`、`platform`、`device_status`、`drift_status`、`added_lines`、`removed_lines`、`changed_lines`、`last_checked`、`baseline_snapshot_id`、`current_snapshot_id`、`baseline_source`、`diff_mode`） |
| `scan_in_progress` | `boolean` | 当前是否有后台扫描运行中 |
| `scan_started` | `boolean` | 本次请求是否新启动了后台扫描 |
| `last_scan_started_at` | `string \| null` | 最近扫描开始时间（UTC ISO-8601） |
| `last_scan_finished_at` | `string \| null` | 最近扫描结束时间（UTC ISO-8601） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-drift/scan?force=true&site_id=all" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-drift/scan", params={'force': 'true', 'site_id': 'all'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "total": 1,
  "drifted": 1,
  "compliant": 0,
  "no_baseline": 0,
  "items": [
    {
      "device_id": "dev-sw-01",
      "hostname": "sh-core-sw01",
      "ip_address": "198.51.100.11",
      "platform": "h3c_comware",
      "device_status": "online",
      "drift_status": "drifted",
      "added_lines": 2,
      "removed_lines": 1,
      "changed_lines": 1,
      "last_checked": "2026-12-29T05:55:00",
      "baseline_snapshot_id": "snap-base01",
      "current_snapshot_id": "snap-curr02",
      "baseline_source": "designated",
      "diff_mode": "normalized"
    }
  ],
  "scan_in_progress": true,
  "scan_started": true,
  "last_scan_started_at": "2026-12-29T06:00:00",
  "last_scan_finished_at": null
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取单设备快照逐行差异（`GET /api/config-drift/device/{device_id}/diff`）

### 1. 接口描述
- **功能说明**：计算指定设备两份快照之间的结构化差异块；未同时指定 `baseline_id` 与 `current_id` 时，优先使用已指定的运行配置基线与最新快照对比，无指定基线时回退对比最近两份快照。
- **鉴权与权限**：受全局 `enforce_api_access` 保护，无额外 `require_role` 声明。
- **限额与约束**：显式传入 `baseline_id` / `current_id` 时两者必须均属于该 `device_id`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-drift/device/{device_id}/diff`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `baseline_id` | Query | 否 | `string \| null` | 基准快照 ID |
| `current_id` | Query | 否 | `string \| null` | 当前快照 ID |
| `mode` | Query | 否 | `string` | 对比模式：`normalized`（默认）或 `raw` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `device_id` | `string` | 设备 ID |
| `hostname` | `string` | 设备主机名 |
| `mode` | `string` | 对比模式（`normalized` / `raw`） |
| `baseline_source` | `string` | 基线来源：`designated`、`previous` 或 `explicit` |
| `baseline` | `object` | 基准快照摘要：`id`、`timestamp`、`trigger` |
| `current` | `object` | 当前快照摘要：`id`、`timestamp`、`trigger` |
| `added` | `integer` | 新增行数 |
| `removed` | `integer` | 删除行数 |
| `changed` | `integer` | 估算修改行数（`min(added, removed)`） |
| `has_drift` | `boolean` | 是否存在差异 |
| `blocks` | `object[]` | 差异块数组，每项含 `header` 与 `lines`（元素含 `type`: `add`/`remove`/`context` 与 `content`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-drift/device/dev-sw-01/diff?mode=normalized" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-drift/device/dev-sw-01/diff", params={'mode': 'normalized'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "device_id": "dev-sw-01",
  "hostname": "sh-core-sw01",
  "mode": "normalized",
  "baseline_source": "designated",
  "baseline": { "id": "snap-base01", "timestamp": "2026-12-27T18:00:00+00:00", "trigger": "scheduled" },
  "current": { "id": "snap-curr02", "timestamp": "2026-12-28T18:00:00+00:00", "trigger": "manual" },
  "added": 1,
  "removed": 0,
  "changed": 0,
  "has_drift": true,
  "blocks": [
    {
      "header": "@@ -10,1 +10,2 @@",
      "lines": [
        { "type": "context", "content": "vlan 100\n" },
        { "type": "add", "content": "vlan 200\n" }
      ]
    }
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `Snapshots must belong to the requested device` | 显式传入的快照不属于目标设备 |
| `404` | `No snapshots found` | 该设备尚无快照 |
| `404` | `No designated baseline and only one snapshot exists` | 未指定基线且仅存在 1 份快照 |
| `404` | `Snapshot not found` | 显式指定的快照不存在 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取设备用于漂移对比的快照列表（`GET /api/config-drift/device/{device_id}/snapshots`）

### 1. 接口描述
- **功能说明**：列出指定设备的全部配置快照及 `is_baseline` 标记，供漂移对比界面选择基线与目标版本。
- **鉴权与权限**：受全局 `enforce_api_access` 保护，无额外 `require_role` 声明。
- **限额与约束**：按 `timestamp` 倒序返回。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-drift/device/{device_id}/snapshots`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，元素字段含 `id`、`hostname`、`vendor`、`timestamp`、`trigger`、`author`、`tag`、`size`（`integer`）、`integrity_status`、`validation_status`、`validation_message`、`config_type`、`collection_source`、`collection_task_id`、`change_ticket_id`、`line_count`（`integer \| null`）、`is_baseline`（`integer`: `1`/`0`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-drift/device/dev-sw-01/snapshots" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-drift/device/dev-sw-01/snapshots")
print(resp.data)
```
- **成功响应示例**：
```json
[
  {
    "id": "snap-base01",
    "hostname": "sh-core-sw01",
    "vendor": "H3C",
    "timestamp": "2026-12-27T18:00:00+00:00",
    "trigger": "scheduled",
    "author": "system",
    "tag": "",
    "size": 14820,
    "integrity_status": "verified",
    "config_type": "running",
    "is_baseline": 1
  }
]
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 指定设备运行配置漂移基线（`PUT /api/config-drift/device/{device_id}/baseline`）

### 1. 接口描述
- **功能说明**：将指定快照设为该设备 `running` 类型的黄金漂移基线（存在则覆盖更新）。
- **鉴权与权限**：要求角色至少为 `Operator`。
- **限额与约束**：`snapshot_id` 必须属于目标 `device_id`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/config-drift/device/{device_id}/baseline`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `snapshot_id` | Body | 是 | `string` | 作为基线的快照 ID |
| `description` | Body | 否 | `string` | 基线说明，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `device_id` | `string` | 设备 ID |
| `snapshot_id` | `string` | 已绑定的基线快照 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/config-drift/device/dev-sw-01/baseline" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"snapshot_id": "snap-base01", "description": "割接验收后正式基线"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/config-drift/device/dev-sw-01/baseline",
    json_body={'snapshot_id': 'snap-base01', 'description': '割接验收后正式基线'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "device_id": "dev-sw-01",
  "snapshot_id": "snap-base01"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Snapshot not found for device` | 快照不存在或不属于该设备 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 清除设备运行配置漂移基线（`DELETE /api/config-drift/device/{device_id}/baseline`）

### 1. 接口描述
- **功能说明**：删除指定设备在 `config_baselines` 中的 `running` 基线绑定（后续漂移检测回退为与前一份快照对比）。
- **鉴权与权限**：要求角色至少为 `Operator`。
- **限额与约束**：幂等操作，未绑定基线时返回 `deleted: false`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/config-drift/device/{device_id}/baseline`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `deleted` | `boolean` | 是否实际删除了基线记录 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/config-drift/device/dev-sw-01/baseline" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/config-drift/device/dev-sw-01/baseline")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "deleted": true
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 预览配置回滚命令（`POST /api/config-drift/rollback-preview`）

### 1. 接口描述
- **功能说明**：预览将设备配置回滚至指定快照的全量配置（`selected_lines` 为空）或选择性差异行（`selected_lines` 非空），同时执行变更命令安全扫描（`scan_change_commands`）并检查执行前置阻断项。
- **鉴权与权限**：受全局 `enforce_api_access` 保护，无额外 `require_role` 声明。
- **限额与约束**：仅生成只读恢复计划，不会下发设备；全量模式固定 `executable: false`。若快照未通过完整性校验、设备缺管理 IP 或非 `online`/`active`，将写入 `blockers`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-drift/rollback-preview`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 目标设备 ID |
| `snapshot_id` | Body | 是 | `string` | 目标回滚快照 ID |
| `selected_lines` | Body | 否 | `integer[]` | 需选择性恢复的差异新增行序号（从 `1` 开始）；空数组 `[]` 表示全量预览 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `mode` | `string` | `"full"` 或 `"selective"` |
| `plan_id` | `string` | 生成的恢复计划 ID（`recovery-...`） |
| `commands` | `string[]` | 预览命令行列表 |
| `line_count` | `integer` | 命令总行数 |
| `executable` | `boolean` | 是否满足无阻断可执行条件（全量模式恒为 `false`） |
| `requires_change_order` | `boolean` | 恒为 `true` |
| `requires_mfa` | `boolean` | 恒为 `true` |
| `requires_pre_restore_backup` | `boolean` | 恒为 `true` |
| `requires_rollback_timer` | `boolean` | 恒为 `true` |
| `guard` | `object` | 安全扫描结果（`platform`、`scanned_lines`、`max_risk`、`blocked`、`findings`） |
| `blockers` | `string[]` | 前置阻断原因列表 |
| `snapshot_hash` | `string` | 目标快照 `raw_hash` |
| `integrity_status` | `string` | 目标快照完整性状态 |
| `warning` | `string` | （仅全量模式返回）禁止逐行 CLI 直接下发的提示 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-drift/rollback-preview" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_id": "dev-sw-01", "snapshot_id": "snap-base01", "selected_lines": [1]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-drift/rollback-preview",
    json_body={'device_id': 'dev-sw-01', 'snapshot_id': 'snap-base01', 'selected_lines': [1]},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "mode": "selective",
  "plan_id": "recovery-0123456789abcdef",
  "commands": ["vlan 100"],
  "line_count": 1,
  "executable": true,
  "requires_change_order": true,
  "requires_mfa": true,
  "requires_pre_restore_backup": true,
  "requires_rollback_timer": true,
  "guard": {
    "platform": "h3c_comware",
    "scanned_lines": 1,
    "max_risk": "low",
    "blocked": false,
    "findings": []
  },
  "blockers": [],
  "snapshot_hash": "e3b0c442...",
  "integrity_status": "verified"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `Snapshot does not belong to the requested device` | 快照不属于目标设备 |
| `400` | `Cannot read baseline snapshot` | 无法读取基线快照正文 |
| `404` | `Snapshot not found` | 快照不存在 |
| `404` | `Device not found` | 设备不存在 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取配置漂移检测历史（`GET /api/config-drift/history`）

### 1. 接口描述
- **功能说明**：按 `checked_at` 倒序查询 `config_drift_results` 中的历史漂移检测记录，可按设备 ID 过滤。
- **鉴权与权限**：受全局 `enforce_api_access` 保护，无额外 `require_role` 声明。
- **限额与约束**：`limit` 默认 `100`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-drift/history`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Query | 否 | `string \| null` | 按设备 ID 过滤 |
| `limit` | Query | 否 | `integer` | 返回记录上限，默认 `100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，元素为 `config_drift_results` 全部字段附加 `ip_address`（`string \| null`）与 `platform`（`string \| null`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-drift/history?device_id=dev-sw-01&limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-drift/history", params={'device_id': 'dev-sw-01', 'limit': '20'})
print(resp.data)
```
- **成功响应示例**：
```json
[
  {
    "id": "drift-a1b2c3d4e5f6",
    "device_id": "dev-sw-01",
    "hostname": "sh-core-sw01",
    "baseline_snapshot_id": "snap-base01",
    "current_snapshot_id": "snap-curr02",
    "drift_status": "drifted",
    "added_lines": 2,
    "removed_lines": 1,
    "changed_lines": 1,
    "checked_at": "2026-12-29T05:55:00",
    "baseline_source": "designated",
    "diff_mode": "normalized",
    "ip_address": "198.51.100.11",
    "platform": "h3c_comware"
  }
]
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行企业级配置搜索（`POST /api/configs/search/query`）

### 1. 接口描述
- **功能说明**：执行厂商感知的配置搜索（支持 IP/CIDR 语义匹配、VLAN/ASN、接口、协议、安全正则与结构化表达式），自动维护解析对象索引并写入 `config_search_audit` 审计表。
- **鉴权与权限**：要求持有 `configuration:read` 权限；使用 `REGEX` 搜索类型或查看未脱敏敏感原文（须同时传 `include_sensitive=true`、`sensitive_confirmed=true` 与非空 `sensitive_reason`）仅限 `Administrator`。
- **限额与约束**：最多扫描 `500` 份快照（候选池上限 `2000`），每设备最多返回 `200` 条命中；`page` `1..100000`，`page_size` `1..100`，`context_lines` `0..8`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/configs/search/query`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `query` | Body | 是 | `string` | 搜索表达式，长度 `1..512` |
| `search_type` | Body | 否 | `string` | 默认 `"AUTO"`；枚举见文件头 `SEARCH_TYPES` |
| `scope` | Body | 否 | `string` | 默认 `"LATEST_VALID_RUNNING"`；枚举见文件头 `SEARCH_SCOPES` |
| `filters` | Body | 否 | `object` | 过滤对象：`vendors`/`platforms`/`sites`/`roles`（最多 50/50/100/50）、`device_ids`/`snapshot_ids`（最多 500）、`config_types`/`integrity`（最多 10）均为 `string[]`，以及 `from_time`/`to_time`（`string`，最大 64） |
| `page` | Body | 否 | `integer` | 页码，默认 `1`，范围 `1..100000` |
| `page_size` | Body | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `context_lines` | Body | 否 | `integer` | 命中行上下各展示行数，默认 `2`，范围 `0..8` |
| `include_sensitive` | Body | 否 | `boolean` | 是否请求敏感原文，默认 `false` |
| `sensitive_confirmed` | Body | 否 | `boolean` | 敏感查看二次确认，默认 `false` |
| `sensitive_reason` | Body | 否 | `string` | 查看敏感原文原因（最大 300 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `query` | `string` | 原始查询串 |
| `interpretation` | `object` | 自动识别信息：`search_type`、`normalized_query`、`title`、`description`、`warnings`（`string[]`） |
| `scope` | `string` | 生效作用域 |
| `summary` | `object` | 汇总：`devices`、`snapshots`、`matches`、`objects`、`searched_snapshots`、`index_updates`、`duration_ms`（`integer`）、`truncated`（`boolean`） |
| `facets` | `object` | 分面统计（`vendor`、`platform`、`site`、`role`、`integrity_status`、`config_type`、`object_type`） |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `total` | `integer` | 命中快照/模板总数 |
| `total_pages` | `integer` | 总页数 |
| `results` | `object[]` | 命中结果列表（含设备/快照信息、`total_matches`、`matches`、`score`、`first_seen`、`last_seen`、`occurrence_count`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/configs/search/query" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "198.51.100.0/24",
    "search_type": "AUTO",
    "scope": "LATEST_VALID_RUNNING",
    "filters": { "vendors": ["H3C"] },
    "page": 1,
    "page_size": 20,
    "context_lines": 2
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/configs/search/query",
    json_body={'query': '198.51.100.0/24',
     'search_type': 'AUTO',
     'scope': 'LATEST_VALID_RUNNING',
     'filters': {'vendors': ['H3C']},
     'page': 1,
     'page_size': 20,
     'context_lines': 2},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "query": "198.51.100.0/24",
  "interpretation": {
    "search_type": "CIDR",
    "normalized_query": "198.51.100.0/24",
    "title": "已识别为 CIDR",
    "description": "同时判断网段相等、包含与被包含关系。",
    "warnings": []
  },
  "scope": "LATEST_VALID_RUNNING",
  "summary": {
    "devices": 1,
    "snapshots": 1,
    "matches": 1,
    "objects": 1,
    "searched_snapshots": 12,
    "index_updates": 0,
    "duration_ms": 48,
    "truncated": false
  },
  "facets": {},
  "page": 1,
  "page_size": 20,
  "total": 1,
  "total_pages": 1,
  "results": []
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `正则配置搜索仅管理员可用` | 非管理员使用 `REGEX` 类型 |
| `403` | `查看敏感原文需要管理员权限、二次确认和查看原因` | 请求敏感原文但未满足全部条件 |
| `422` | `不支持的搜索类型` / `不支持的搜索作用域` / 安全正则错误 | 枚举非法或正则含不安全结构/超长 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取配置搜索自动补全建议（`GET /api/configs/search/suggestions`）

### 1. 接口描述
- **功能说明**：返回常用配置关键字（如 `vlan`、`ospf`、`bgp`）及匹配的设备主机名、管理 IP 与平台名称建议。
- **鉴权与权限**：要求持有 `configuration:read` 权限。
- **限额与约束**：`q` 最大长度 `120`；`limit` 范围 `1..30`（默认 `12`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/search/suggestions`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 前缀或子串，默认 `""`，最大长度 `120` |
| `limit` | Query | 否 | `integer` | 返回上限，默认 `12`，范围 `1..30` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 建议列表，元素含 `value`（`string`）与 `category`（`string`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/search/suggestions?q=vl&limit=5" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/search/suggestions", params={'q': 'vl', 'limit': '5'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    { "value": "vlan", "category": "协议/对象" }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取配置搜索索引状态（`GET /api/configs/search/index/status`）

### 1. 接口描述
- **功能说明**：返回配置快照总数、已建索引文档数、已解析对象数、索引覆盖率及当前解析器版本。
- **鉴权与权限**：要求持有 `configuration:read` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/search/index/status`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `snapshot_count` | `integer` | 快照总数 |
| `indexed_count` | `integer` | 已建索引文档数 |
| `object_count` | `integer` | 已解析配置对象数 |
| `coverage_percent` | `number` | 索引覆盖百分比（保留 1 位小数） |
| `last_indexed_at` | `string` | 最近索引时间（ISO-8601 或 `""`） |
| `parser_version` | `string` | 解析器版本（`"ncm-search-v1"`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/search/index/status" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/search/index/status")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "snapshot_count": 120,
  "indexed_count": 120,
  "object_count": 8420,
  "coverage_percent": 100.0,
  "last_indexed_at": "2026-12-29T05:30:00+00:00",
  "parser_version": "ncm-search-v1"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 重建配置搜索索引（`POST /api/configs/search/index/rebuild`）

### 1. 接口描述
- **功能说明**：创建索引重建任务记录并同步按范围重新解析快照对象写入索引表。
- **鉴权与权限**：要求持有 `configuration:update` 权限。
- **限额与约束**：`limit` 范围 `1..2000`（默认 `500`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/configs/search/index/rebuild`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 本次重建快照数量上限，默认 `500`，范围 `1..2000` |
| `scope_type` | Query | 否 | `string` | 重建范围类型：`all`（默认）、`device`、`platform`、`parser_version` |
| `scope_value` | Query | 否 | `string` | 范围值（如设备 ID、平台名或目标解析器版本），最大长度 `160` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `job_id` | `string` | 任务 ID（UUID） |
| `status` | `string` | 固定为 `"completed"` |
| `indexed_snapshots` | `integer` | 成功索引快照数 |
| `parsed_objects` | `integer` | 解析对象总数 |
| `failed_snapshots` | `integer` | 读取失败跳过快照数 |
| `parser_version` | `string` | 解析器版本（`"ncm-search-v1"`） |
| `scope_type` | `string` | 生效范围类型 |
| `scope_value` | `string` | 生效范围值 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/configs/search/index/rebuild?limit=200&scope_type=all" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/configs/search/index/rebuild",
    params={'limit': '200', 'scope_type': 'all'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "job_id": "2c1b0a9f-8e7d-4c3b-9a2b-1c0d9e8f7a6b",
  "status": "completed",
  "indexed_snapshots": 120,
  "parsed_objects": 8420,
  "failed_snapshots": 0,
  "parser_version": "ncm-search-v1",
  "scope_type": "all",
  "scope_value": ""
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取搜索索引重建任务列表（`GET /api/configs/search/index/jobs`）

### 1. 接口描述
- **功能说明**：按 `created_at` 倒序查询历史配置搜索索引重建任务记录。
- **鉴权与权限**：要求持有 `configuration:update` 权限。
- **限额与约束**：`limit` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/search/index/jobs`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 返回记录上限，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，元素为 `config_search_index_jobs` 全部字段（含 `id`、`scope_type`、`scope_value`、`parser_version`、`status`、`total_items`、`completed_items`、`failed_items`、`requested_by`、`error_text`、`created_at`、`started_at`、`completed_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/search/index/jobs?limit=10" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/search/index/jobs", params={'limit': '10'})
print(resp.data)
```
- **成功响应示例**：
```json
[
  {
    "id": "2c1b0a9f-8e7d-4c3b-9a2b-1c0d9e8f7a6b",
    "scope_type": "all",
    "scope_value": "",
    "parser_version": "ncm-search-v1",
    "status": "completed",
    "total_items": 120,
    "completed_items": 120,
    "failed_items": 0,
    "requested_by": "ops_admin",
    "created_at": "2026-12-29T05:30:00+00:00",
    "completed_at": "2026-12-29T05:30:04+00:00"
  }
]
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取当前用户最近搜索记录（`GET /api/configs/search/recent`）

### 1. 接口描述
- **功能说明**：从 `config_search_audit` 查询当前登录用户最近的搜索历史记录，并反序列化 `filters`。
- **鉴权与权限**：要求持有 `configuration:read` 权限；严格按当前用户 `username` 隔离。
- **限额与约束**：`limit` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/search/recent`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `limit` | Query | 否 | `integer` | 返回记录上限，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，元素字段含 `id`、`query_text`、`search_type`、`search_scope`、`filters_json`、`filters`（`object`）、`result_count`（`integer`）、`duration_ms`（`integer`）、`created_at`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/search/recent?limit=10" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/search/recent", params={'limit': '10'})
print(resp.data)
```
- **成功响应示例**：
```json
[
  {
    "id": "srch-001",
    "query_text": "198.51.100.0/24",
    "search_type": "CIDR",
    "search_scope": "LATEST_VALID_RUNNING",
    "filters_json": "{\"vendors\":[\"H3C\"]}",
    "filters": { "vendors": ["H3C"] },
    "result_count": 1,
    "duration_ms": 48,
    "created_at": "2026-12-29T05:50:00+00:00"
  }
]
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 清空当前用户最近搜索记录（`DELETE /api/configs/search/recent`）

### 1. 接口描述
- **功能说明**：删除当前登录用户在 `config_search_audit` 中的全部搜索历史记录。
- **鉴权与权限**：要求持有 `configuration:read` 权限；仅删除当前用户自己的记录。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/configs/search/recent`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `deleted` | `integer` | 已删除记录条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/configs/search/recent" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/configs/search/recent")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "deleted": 5
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询指定设备历史配置中的匹配项（`GET /api/configs/search/devices/{device_id}/matches`）

### 1. 接口描述
- **功能说明**：限定在单个设备的快照范围（默认 `HISTORY`）内执行搜索，固定返回前后 3 行上下文且不允许查看敏感原文。
- **鉴权与权限**：要求持有 `configuration:read` 权限。
- **限额与约束**：`page_size` 范围 `1..100`（默认 `20`）；`query` 长度 `1..512`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/search/devices/{device_id}/matches`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |
| `query` | Query | 是 | `string` | 搜索表达式，长度 `1..512` |
| `search_type` | Query | 否 | `string` | 默认 `"AUTO"`；枚举见文件头 `SEARCH_TYPES` |
| `scope` | Query | 否 | `string` | 默认 `"HISTORY"`；枚举见文件头 `SEARCH_SCOPES` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：结构与 `POST /api/configs/search/query` 一致（含 `query`、`interpretation`、`scope`、`summary`、`facets`、`page`、`page_size`、`total`、`total_pages`、`results`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/search/devices/dev-sw-01/matches?query=vlan+100&scope=HISTORY" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/configs/search/devices/dev-sw-01/matches",
    params={'query': 'vlan 100', 'scope': 'HISTORY'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "query": "vlan 100",
  "scope": "HISTORY",
  "summary": { "devices": 1, "snapshots": 3, "matches": 3, "objects": 1, "searched_snapshots": 3, "index_updates": 0, "duration_ms": 15, "truncated": false },
  "page": 1,
  "page_size": 20,
  "total": 3,
  "total_pages": 1,
  "results": []
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `422` | `不支持的搜索类型` / `不支持的搜索作用域` | 枚举值非法 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取搜索命中项的 IPAM 与拓扑关联信息（`GET /api/configs/search/associations`）

### 1. 接口描述
- **功能说明**：根据设备 ID 或 IP 地址反查关联的 IPAM 地址记录与拓扑链路记录，辅助配置搜索下钻定位。
- **鉴权与权限**：要求持有 `configuration:read` 权限。
- **限额与约束**：IPAM 最多返回 `50` 条，拓扑链路最多返回 `100` 条。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/search/associations`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Query | 否 | `string` | 设备 ID（用于查询 `topology_links`），最大长度 `120` |
| `address` | Query | 否 | `string` | IP 地址（用于查询 `ip_addresses`），最大长度 `128` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `ipam` | `object[]` | 关联 IPAM 记录（`id`、`address`、`hostname`、`device_id`、`interface_name`、`status`、`description`、`prefix`、`prefix_name`、`site_id`） |
| `topology` | `object[]` | 关联拓扑链路（`id`、`source_device_id`、`source_hostname`、`source_port`、`target_device_id`、`target_hostname`、`target_port`、`confidence`、`status`、`last_seen`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/search/associations?device_id=dev-sw-01&address=198.51.100.11" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/configs/search/associations",
    params={'device_id': 'dev-sw-01', 'address': '198.51.100.11'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "ipam": [
    {
      "id": "ip-001",
      "address": "198.51.100.11",
      "hostname": "sh-core-sw01",
      "device_id": "dev-sw-01",
      "interface_name": "Vlan-interface100",
      "status": "active",
      "prefix": "198.51.100.0/24",
      "prefix_name": "mgmt-sh",
      "site_id": "site-sh-01"
    }
  ],
  "topology": []
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 由搜索表达式快速创建合规规则（`POST /api/configs/search/compliance-rules`）

### 1. 接口描述
- **功能说明**：将搜索条件一键转化为 `config_compliance_rules` 表中的合规规则（非 `REGEX` 类型会自动对 `query` 执行 `re.escape`）。
- **鉴权与权限**：要求持有 `configuration:update` 权限。
- **限额与约束**：默认 `minimum_count=1` 且 `enabled=true`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/configs/search/compliance-rules`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 规则名称，长度 `1..160` |
| `description` | Body | 否 | `string` | 规则描述，最大长度 `1000` |
| `query` | Body | 是 | `string` | 匹配表达式，长度 `1..512` |
| `rule_type` | Body | 是 | `string` | 规则类型：`"require"` 或 `"forbid"` |
| `search_type` | Body | 否 | `string` | 搜索类型，默认 `"AUTO"`（`REGEX` 时保留原正则，否则转义） |
| `scope` | Body | 否 | `object` | 适用范围过滤对象（支持 `roles`/`vendors`/`platforms`），默认 `{}` |
| `severity` | Body | 否 | `string` | 严重级别：`critical`、`high`、`medium`（默认）、`low` |
| `remediation` | Body | 否 | `string` | 整改建议，最大长度 `2000` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新建规则 ID（UUID） |
| `success` | `boolean` | 固定为 `true` |
| `rule_type` | `string` | 规则类型（`require` / `forbid`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/configs/search/compliance-rules" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "禁止使用默认 SNMP public 团体字",
    "query": "snmp-agent community read public",
    "rule_type": "forbid",
    "severity": "critical",
    "remediation": "请切换为 SNMPv3 认证加密"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/configs/search/compliance-rules",
    json_body={'name': '禁止使用默认 SNMP public 团体字',
     'query': 'snmp-agent community read public',
     'rule_type': 'forbid',
     'severity': 'critical',
     'remediation': '请切换为 SNMPv3 认证加密'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "e1d2c3b4-a5f6-4789-8012-3456789abcde",
  "success": true,
  "rule_type": "forbid"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `422` | `不支持的搜索类型` | `search_type` 不在 `SEARCH_TYPES` 枚举中 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取当前用户已保存的配置搜索列表（`GET /api/configs/search/saved`）

### 1. 接口描述
- **功能说明**：列出当前登录用户保存的常用配置搜索条件，按收藏状态与更新时间倒序排列。
- **鉴权与权限**：要求持有 `configuration:read` 权限；按 `owner_username` 严格隔离。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/search/saved`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，元素含 `id`、`owner_username`、`name`、`query_text`、`search_type`、`search_scope`、`filters_json`、`filters`（`object`）、`is_favorite`（`boolean`）、`created_at`、`updated_at`、`last_used_at`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/search/saved" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/search/saved")
print(resp.data)
```
- **成功响应示例**：
```json
[
  {
    "id": "saved-001",
    "owner_username": "ops_admin",
    "name": "核心 BGP 邻居检查",
    "query_text": "bgp",
    "search_type": "PROTOCOL",
    "search_scope": "LATEST_VALID_RUNNING",
    "filters": { "roles": ["core"] },
    "is_favorite": true,
    "created_at": "2026-12-20T04:00:00+00:00",
    "updated_at": "2026-12-28T09:00:00+00:00"
  }
]
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 保存配置搜索条件（`POST /api/configs/search/saved`）

### 1. 接口描述
- **功能说明**：将常用查询表达式及过滤条件持久化到当前用户名下。
- **鉴权与权限**：要求持有 `configuration:read` 权限。
- **限额与约束**：`search_type` 与 `scope` 须为合法枚举。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/configs/search/saved`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 名称，长度 `1..120` |
| `query` | Body | 是 | `string` | 查询表达式，长度 `1..512` |
| `search_type` | Body | 否 | `string` | 默认 `"AUTO"` |
| `scope` | Body | 否 | `string` | 默认 `"LATEST_VALID_RUNNING"` |
| `filters` | Body | 否 | `object` | 同 `ConfigSearchFilters` 结构 |
| `is_favorite` | Body | 否 | `boolean` | 是否收藏，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新建记录 ID（UUID） |
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/configs/search/saved" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "NTP 服务器核查", "query": "ntp", "search_type": "PROTOCOL", "is_favorite": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/configs/search/saved",
    json_body={'name': 'NTP 服务器核查', 'query': 'ntp', 'search_type': 'PROTOCOL', 'is_favorite': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "a1b2c3d4-e5f6-4789-8012-3456789abcde",
  "success": true
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `422` | `不支持的搜索类型` / `不支持的搜索作用域` | 枚举值非法 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新已保存的配置搜索条件（`PUT /api/configs/search/saved/{saved_id}`）

### 1. 接口描述
- **功能说明**：修改当前用户名下指定已保存搜索条件的名称、查询表达式、过滤条件与收藏状态。
- **鉴权与权限**：要求持有 `configuration:read` 权限；仅能更新本人拥有的记录。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/configs/search/saved/{saved_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `saved_id` | Path | 是 | `string` | 已保存搜索 ID |
| `name` | Body | 是 | `string` | 名称，长度 `1..120` |
| `query` | Body | 是 | `string` | 查询表达式，长度 `1..512` |
| `search_type` | Body | 否 | `string` | 默认 `"AUTO"` |
| `scope` | Body | 否 | `string` | 默认 `"LATEST_VALID_RUNNING"` |
| `filters` | Body | 否 | `object` | 同 `ConfigSearchFilters` 结构 |
| `is_favorite` | Body | 否 | `boolean` | 是否收藏，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/configs/search/saved/saved-001" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"name": "核心 BGP 检查", "query": "bgp", "is_favorite": false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/configs/search/saved/saved-001",
    json_body={'name': '核心 BGP 检查', 'query': 'bgp', 'is_favorite': False},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `保存的搜索条件不存在` | 记录不存在或不属于当前用户 |
| `422` | `不支持的搜索类型` / `不支持的搜索作用域` | 枚举值非法 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除已保存的配置搜索条件（`DELETE /api/configs/search/saved/{saved_id}`）

### 1. 接口描述
- **功能说明**：删除当前用户名下指定的已保存搜索条件。
- **鉴权与权限**：要求持有 `configuration:read` 权限；仅能删除本人记录。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/configs/search/saved/{saved_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `saved_id` | Path | 是 | `string` | 已保存搜索 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/configs/search/saved/saved-001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/configs/search/saved/saved-001")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `保存的搜索条件不存在` | 记录不存在或不属于当前用户 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 导出配置搜索结果（`POST /api/configs/search/export`）

### 1. 接口描述
- **功能说明**：执行一次脱敏的配置搜索（固定 `page=1`, `page_size=100`, `include_sensitive=false`）并按指定格式生成附件下载响应。
- **鉴权与权限**：要求持有 `configuration:export` 权限。
- **限额与约束**：CSV 导出带 UTF-8 BOM；单次最多导出 `100` 台命中设备/快照。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/configs/search/export`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `format` | Query | 否 | `string` | 导出格式：`csv`（默认）、`xlsx`、`json`、`markdown` |
| `query` | Body | 是 | `string` | 同 `POST /api/configs/search/query` 的 `ConfigSearchRequest` |
| `search_type` | Body | 否 | `string` | 默认 `"AUTO"` |
| `scope` | Body | 否 | `string` | 默认 `"LATEST_VALID_RUNNING"` |
| `filters` | Body | 否 | `object` | 同 `ConfigSearchFilters` |
| `context_lines` | Body | 否 | `integer` | 上下文行数，默认 `2`，范围 `0..8` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Disposition: attachment; filename="config_search_<timestamp>.<ext>"`，`Content-Type` 对应为 `text/csv`、`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`、`application/json` 或 `text/markdown`。
- **响应体**：对应格式的二进制或文本文件内容。

### 5. 调用示例
- **请求示例**：
```bash
curl -OJ -sS -X POST "https://<nexora-host>/api/configs/search/export?format=json" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"query": "vlan 100", "search_type": "AUTO", "scope": "LATEST_VALID_RUNNING"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/configs/search/export",
    params={'format': 'json'},
    json_body={'query': 'vlan 100', 'search_type': 'AUTO', 'scope': 'LATEST_VALID_RUNNING'},
)
print(resp.data)
```
- **成功响应示例**：
```text
HTTP/1.1 200 OK
Content-Type: application/json; charset=utf-8
Content-Disposition: attachment; filename="config_search_20261229_140000.json"

{ "query": "vlan 100", "summary": { "devices": 1, "matches": 1 }, "results": [] }
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `422` | `不支持的搜索类型` / `不支持的搜索作用域` / 安全正则错误 | 参数校验失败 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行结构化配置差异分析（`POST /api/config-diff/analysis`）

### 1. 接口描述
- **功能说明**：对同一设备的两份快照执行对象级差异解析、风险评级、合规规则评估以及前后 4 小时变更来源关联（变更工单、自动化任务、审计事件及人工关联），结果写入 `config_diff_cache` 缓存。
- **鉴权与权限**：要求持有 `configuration:read` 权限。
- **限额与约束**：`snapshot_a_id` 与 `snapshot_b_id` 不得相同且均须属于 `device_id`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-diff/analysis`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 设备 ID，长度 `1..120` |
| `snapshot_a_id` | Body | 是 | `string` | 快照 A（基准）ID，长度 `1..120` |
| `snapshot_b_id` | Body | 是 | `string` | 快照 B（对比目标）ID，长度 `1..120` |
| `mode` | Body | 否 | `string` | `"normalized"`（默认）或 `"raw"` |
| `force_refresh` | Body | 否 | `boolean` | 是否忽略缓存强制重算，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `device` | `object` | 设备基础信息 |
| `snapshot_a` | `object` | 快照 A 元数据 |
| `snapshot_b` | `object` | 快照 B 元数据 |
| `direction` | `string` | 固定为 `"A_TO_B"` |
| `direction_reversed` | `boolean` | 快照 A 时间是否晚于 B |
| `validation` | `object` | A/B 两份快照的内容校验结果（`a`、`b`） |
| `config_types` | `object` | A/B 配置类型（`a`、`b`） |
| `running_startup_sync` | `boolean \| null` | 仅当 A/B 分别为 `running` 与 `startup` 时表示是否同步一致，否则为 `null` |
| `compliance` | `object` | 快照 B 的合规评估（`compliant_count`、`noncompliant_count`、`compliance_rate`、`findings`） |
| `source_correlation` | `object` | 变更来源关联：`correlations`（`object[]`）、`out_of_band_suspected`（`boolean`）、`message`（`string`） |
| `summary` | `object` | 差异统计：`added_lines`、`removed_lines`、`changed_objects`、`affected_modules`、`high_risk_changes`、`module_counts`、`object_counts`、`risk_counts` |
| `objects` | `object[]` | 对象级变更列表（含 `before_fields`/`after_fields`/`field_changes`/`risk_level`/`requires_secondary_approval`/`requires_mfa`） |
| `risks` | `object[]` | 命中的风险项（按严重度倒序） |
| `unified_diff` | `string[]` | 统一差异文本行 |
| `normalized_a` | `string` | 标准化后的 A 配置 |
| `normalized_b` | `string` | 标准化后的 B 配置 |
| `has_changes` | `boolean` | 是否存在实质变化 |
| `requires_secondary_approval` | `boolean` | 是否需二级审批 |
| `requires_mfa` | `boolean` | 是否需 MFA |
| `versions` | `object` | 引擎版本（`normalization`、`parser`、`risk_rules`） |
| `cache` | `object` | 缓存命中状态：`hit`（`boolean`）、`key`（`string`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-diff/analysis" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "device_id": "dev-sw-01",
    "snapshot_a_id": "snap-base01",
    "snapshot_b_id": "snap-curr02",
    "mode": "normalized",
    "force_refresh": false
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-diff/analysis",
    json_body={'device_id': 'dev-sw-01',
     'snapshot_a_id': 'snap-base01',
     'snapshot_b_id': 'snap-curr02',
     'mode': 'normalized',
     'force_refresh': False},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "direction": "A_TO_B",
  "direction_reversed": false,
  "has_changes": true,
  "requires_secondary_approval": false,
  "requires_mfa": false,
  "summary": {
    "added_lines": 1,
    "removed_lines": 0,
    "changed_objects": 1,
    "affected_modules": 1,
    "high_risk_changes": 0,
    "risk_counts": { "critical": 0, "high": 0, "medium": 0, "low": 1, "info": 0 }
  },
  "cache": { "hit": false, "key": "d41d8cd9..." }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `设备不存在` | 设备不存在 |
| `404` | `A/B 快照不存在或不属于该设备` | 快照缺失或归属不匹配 |
| `422` | `A/B 不能选择同一份快照` | 两个快照 ID 相同 |
| `422` | `无法读取 A/B 快照内容` | 任一快照正文为空或读取失败 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行内联文本结构化差异分析（`POST /api/config-diff/inline-analysis`）

### 1. 接口描述
- **功能说明**：直接传入两段配置原文进行对象级差异与风险评估，无需事先落库快照，也不写入差异缓存。
- **鉴权与权限**：要求持有 `configuration:read` 权限。
- **限额与约束**：`before_content` 与 `after_content` 最大长度各为 `1000000` 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-diff/inline-analysis`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 否 | `string` | 设备 ID，默认 `""`，最大长度 `120` |
| `before_content` | Body | 是 | `string` | 变更前配置文本，最大长度 `1000000` |
| `after_content` | Body | 是 | `string` | 变更后配置文本，最大长度 `1000000` |
| `vendor` | Body | 否 | `string` | 厂商，最大长度 `80` |
| `platform` | Body | 否 | `string` | 平台，最大长度 `120` |
| `role` | Body | 否 | `string` | 设备角色（影响接口 shutdown 等风险定级），最大长度 `80` |
| `mode` | Body | 否 | `string` | `"normalized"`（默认）或 `"raw"` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：返回 `compare_structured_configs` 结果（包含 `summary`、`objects`、`risks`、`unified_diff`、`normalized_a`、`normalized_b`、`has_changes`、`requires_secondary_approval`、`requires_mfa`、`versions`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-diff/inline-analysis" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "before_content": "interface GigabitEthernet1/0/1\n description uplink\n",
    "after_content": "interface GigabitEthernet1/0/1\n description uplink\n shutdown\n",
    "vendor": "h3c",
    "role": "core",
    "mode": "normalized"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-diff/inline-analysis",
    json_body={'before_content': 'interface GigabitEthernet1/0/1\n description uplink\n',
     'after_content': 'interface GigabitEthernet1/0/1\n description uplink\n shutdown\n',
     'vendor': 'h3c',
     'role': 'core',
     'mode': 'normalized'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "has_changes": true,
  "requires_secondary_approval": true,
  "requires_mfa": true,
  "summary": {
    "added_lines": 1,
    "removed_lines": 0,
    "changed_objects": 1,
    "affected_modules": 1,
    "high_risk_changes": 1,
    "risk_counts": { "critical": 1, "high": 0, "medium": 0, "low": 0, "info": 0 }
  },
  "versions": { "normalization": "ncm-normalize-v4", "parser": "ncm-object-v2", "risk_rules": "risk-v2" }
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 导出结构化配置差异报告（`POST /api/config-diff/export`）

### 1. 接口描述
- **功能说明**：复用差异分析流水线计算结果并导出为 Markdown、HTML 或 JSON 报告附件。
- **鉴权与权限**：要求持有 `configuration:export` 权限。
- **限额与约束**：支持 `markdown`（默认）、`html`、`json` 三种格式；HTML 对文本行执行 `html.escape`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-diff/export`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `format` | Query | 否 | `string` | 导出格式：`markdown`（默认）、`html`、`json` |
| `device_id` | Body | 是 | `string` | 设备 ID |
| `snapshot_a_id` | Body | 是 | `string` | 快照 A ID |
| `snapshot_b_id` | Body | 是 | `string` | 快照 B ID |
| `mode` | Body | 否 | `string` | `"normalized"`（默认）或 `"raw"` |
| `force_refresh` | Body | 否 | `boolean` | 是否忽略缓存，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Disposition: attachment; filename="config-diff-<timestamp>.<ext>"`。
- **响应体**：对应格式的差异报告内容。

### 5. 调用示例
- **请求示例**：
```bash
curl -OJ -sS -X POST "https://<nexora-host>/api/config-diff/export?format=markdown" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_id": "dev-sw-01", "snapshot_a_id": "snap-base01", "snapshot_b_id": "snap-curr02"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-diff/export",
    params={'format': 'markdown'},
    json_body={'device_id': 'dev-sw-01',
     'snapshot_a_id': 'snap-base01',
     'snapshot_b_id': 'snap-curr02'},
)
print(resp.data)
```
- **成功响应示例**：
```text
HTTP/1.1 200 OK
Content-Type: text/markdown; charset=utf-8
Content-Disposition: attachment; filename="config-diff-20261229_140000.md"

# 配置差异分析报告
- 设备：sh-core-sw01 (198.51.100.11)
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `设备不存在` / `A/B 快照不存在或不属于该设备` | 目标设备或快照不存在 |
| `422` | `A/B 不能选择同一份快照` / `无法读取 A/B 快照内容` | 参数或内容无效 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 确认配置差异审核结论（`POST /api/config-diff/confirm`）

### 1. 接口描述
- **功能说明**：对指定设备的一对快照差异记录人工确认结论（已确认、预期变更、风险已接受或误报）。
- **鉴权与权限**：要求持有 `configuration:update` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-diff/confirm`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 设备 ID，长度 `1..120` |
| `snapshot_a_id` | Body | 是 | `string` | 快照 A ID，长度 `1..120` |
| `snapshot_b_id` | Body | 是 | `string` | 快照 B ID，长度 `1..120` |
| `status` | Body | 否 | `string` | 结论：`confirmed`（默认）、`expected`、`accepted_risk`、`false_positive` |
| `note` | Body | 否 | `string` | 备注说明，最大长度 `2000` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 确认记录 ID（UUID） |
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-diff/confirm" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_id": "dev-sw-01", "snapshot_a_id": "snap-base01", "snapshot_b_id": "snap-curr02", "status": "expected", "note": "已对应变更单 CHG-1001"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-diff/confirm",
    json_body={'device_id': 'dev-sw-01',
     'snapshot_a_id': 'snap-base01',
     'snapshot_b_id': 'snap-curr02',
     'status': 'expected',
     'note': '已对应变更单 CHG-1001'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "f0e1d2c3-b4a5-4678-9012-abcdef123456",
  "success": true
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 人工关联差异变更来源（`POST /api/config-diff/source-links`）

### 1. 接口描述
- **功能说明**：为一对快照差异手动关联变更工单、自动化任务、审计事件或外部工单，并自动清除该对快照的 `config_diff_cache` 缓存以便下次分析纳入关联信息。
- **鉴权与权限**：要求持有 `configuration:update` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-diff/source-links`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 设备 ID，长度 `1..120` |
| `snapshot_a_id` | Body | 是 | `string` | 快照 A ID，长度 `1..120` |
| `snapshot_b_id` | Body | 是 | `string` | 快照 B ID，长度 `1..120` |
| `source_type` | Body | 是 | `string` | 来源类型：`change_order`、`automation_task`、`audit_event`、`external_ticket` |
| `source_id` | Body | 是 | `string` | 来源对象 ID，长度 `1..120` |
| `source_label` | Body | 否 | `string` | 展示标签，最大长度 `240` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 关联记录 ID（UUID） |
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-diff/source-links" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "device_id": "dev-sw-01",
    "snapshot_a_id": "snap-base01",
    "snapshot_b_id": "snap-curr02",
    "source_type": "external_ticket",
    "source_id": "ITSM-2026-088",
    "source_label": "VLAN 扩容工单"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-diff/source-links",
    json_body={'device_id': 'dev-sw-01',
     'snapshot_a_id': 'snap-base01',
     'snapshot_b_id': 'snap-curr02',
     'source_type': 'external_ticket',
     'source_id': 'ITSM-2026-088',
     'source_label': 'VLAN 扩容工单'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "12345678-90ab-4cde-8f01-23456789abcd",
  "success": true
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取黄金配置基线列表（`GET /api/config-diff/baselines`）

### 1. 接口描述
- **功能说明**：列出全部黄金配置基线记录，按 `enabled` 降序及 `updated_at` 倒序排列。
- **鉴权与权限**：要求持有 `configuration:read` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-diff/baselines`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，元素为 `config_golden_baselines` 表全部字段（含 `id`、`name`、`description`、`scope_json`、`source_type`、`snapshot_id`、`template_id`、`expected_config`、`enabled`、`created_by`、`created_at`、`updated_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-diff/baselines" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-diff/baselines")
print(resp.data)
```
- **成功响应示例**：
```json
[
  {
    "id": "bl-001",
    "name": "H3C 核心交换机标准基线",
    "description": "标准 AAA/NTP/SNMP 配置",
    "scope_json": "{\"vendors\":[\"h3c\"]}",
    "source_type": "snapshot",
    "snapshot_id": "snap-base01",
    "template_id": "",
    "expected_config": "",
    "enabled": 1,
    "created_by": "ops_admin",
    "created_at": "2026-12-20T04:00:00+00:00",
    "updated_at": "2026-12-20T04:00:00+00:00"
  }
]
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建黄金配置基线（`POST /api/config-diff/baselines`）

### 1. 接口描述
- **功能说明**：创建黄金配置基线，支持来自快照（`snapshot`）、模板（`template`）或内联文本（`inline`）。
- **鉴权与权限**：要求持有 `configuration:update` 权限。
- **限额与约束**：`source_type='snapshot'` 时必传有效 `snapshot_id`；`source_type='inline'` 时 `expected_config` 不可为空白；`expected_config` 最大长度 `1000000`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-diff/baselines`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 基线名称，长度 `1..160` |
| `description` | Body | 否 | `string` | 描述，最大长度 `2000` |
| `scope` | Body | 否 | `object` | 适用范围 JSON 对象，默认 `{}` |
| `source_type` | Body | 否 | `string` | 来源：`snapshot`（默认）、`template`、`inline` |
| `snapshot_id` | Body | 否 | `string` | 来源快照 ID（`snapshot` 类型必填） |
| `template_id` | Body | 否 | `string` | 来源模板 ID |
| `expected_config` | Body | 否 | `string` | 预期配置文本（`inline` 类型必填，最大长度 `1000000`） |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新建黄金基线 ID（UUID） |
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-diff/baselines" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "H3C 核心交换机标准基线",
    "source_type": "snapshot",
    "snapshot_id": "snap-base01",
    "scope": { "vendors": ["h3c"], "roles": ["core"] }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-diff/baselines",
    json_body={'name': 'H3C 核心交换机标准基线',
     'source_type': 'snapshot',
     'snapshot_id': 'snap-base01',
     'scope': {'vendors': ['h3c'], 'roles': ['core']}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "98765432-10fe-4cba-8901-23456789abcd",
  "success": true
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `基线快照不存在` | 指定 `snapshot_id` 不存在 |
| `422` | `快照型基线必须指定 snapshot_id` / `内置文本型基线不能为空` | 来源参数缺失 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除黄金配置基线（`DELETE /api/config-diff/baselines/{baseline_id}`）

### 1. 接口描述
- **功能说明**：删除指定的黄金配置基线记录。
- **鉴权与权限**：要求持有 `configuration:update` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/config-diff/baselines/{baseline_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `baseline_id` | Path | 是 | `string` | 黄金基线 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/config-diff/baselines/bl-001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/config-diff/baselines/bl-001")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `黄金基线不存在` | 指定基线 ID 不存在 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取变更验证工作流列表（`GET /api/config-diff/workflows`）

### 1. 接口描述
- **功能说明**：按 `updated_at` 倒序查询配置变更验证工作流记录，支持按设备 ID 筛选。
- **鉴权与权限**：要求持有 `configuration:read` 权限。
- **限额与约束**：`limit` 范围 `1..200`（默认 `50`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-diff/workflows`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Query | 否 | `string` | 设备 ID，默认 `""`，最大长度 `120` |
| `limit` | Query | 否 | `integer` | 返回上限，默认 `50`，范围 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，元素为 `config_change_validation_workflows` 表全部字段（含 `id`、`change_order_id`、`device_id`、`before_snapshot_id`、`expected_snapshot_id`、`after_snapshot_id`、`stage`、`dry_run_result_json`、`risk_summary_json`、`precheck_result_json`、`postcheck_result_json`、`rollback_plan_json`、`requires_mfa`、`approved_by`、`executed_by`、`status`、`created_at`、`updated_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-diff/workflows?device_id=dev-sw-01&limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-diff/workflows", params={'device_id': 'dev-sw-01', 'limit': '20'})
print(resp.data)
```
- **成功响应示例**：
```json
[
  {
    "id": "wf-001",
    "change_order_id": "chg-1001",
    "device_id": "dev-sw-01",
    "before_snapshot_id": "snap-base01",
    "expected_snapshot_id": "snap-exp02",
    "after_snapshot_id": "",
    "stage": "precheck",
    "requires_mfa": 1,
    "status": "precheck",
    "updated_at": "2026-12-29T05:00:00+00:00"
  }
]
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建变更验证工作流（`POST /api/config-diff/workflows`）

### 1. 接口描述
- **功能说明**：登记一次配置变更验证工作流；当 `dry_run=true` 且同时提供 `before_snapshot_id` 与 `expected_snapshot_id` 时，会自动执行一次结构化差异分析并持久化风险摘要。
- **鉴权与权限**：要求持有 `configuration:execute` 权限。
- **限额与约束**：创建后固定 `requires_mfa=1`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-diff/workflows`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 设备 ID，长度 `1..120` |
| `change_order_id` | Body | 否 | `string` | 关联变更工单 ID，最大长度 `120` |
| `before_snapshot_id` | Body | 否 | `string` | 变更前快照 ID |
| `expected_snapshot_id` | Body | 否 | `string` | 预期配置快照 ID |
| `after_snapshot_id` | Body | 否 | `string` | 变更后快照 ID |
| `stage` | Body | 否 | `string` | 阶段：`precheck`（默认）、`dry_run`、`approval`、`executing`、`postcheck`、`rollback`、`closed` |
| `dry_run` | Body | 否 | `boolean` | 是否执行预演差异分析，默认 `true` |
| `note` | Body | 否 | `string` | 备注，最大长度 `2000` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 工作流 ID（UUID） |
| `success` | `boolean` | 固定为 `true` |
| `stage` | `string` | 当前阶段 |
| `dry_run` | `object` | 预演摘要（`has_changes`、`changed_objects`、`unified_diff_lines`、`requires_mfa`）；未触发预演时为 `{}` |
| `risk_summary` | `object` | 风险级别计数映射（`critical`/`high`/`medium`/`low`/`info`）；未触发预演时为 `{}` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-diff/workflows" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "device_id": "dev-sw-01",
    "change_order_id": "chg-1001",
    "before_snapshot_id": "snap-base01",
    "expected_snapshot_id": "snap-exp02",
    "stage": "precheck",
    "dry_run": true,
    "note": "核心割接前预演"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-diff/workflows",
    json_body={'device_id': 'dev-sw-01',
     'change_order_id': 'chg-1001',
     'before_snapshot_id': 'snap-base01',
     'expected_snapshot_id': 'snap-exp02',
     'stage': 'precheck',
     'dry_run': True,
     'note': '核心割接前预演'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "abcdef01-2345-4678-9abc-def012345678",
  "success": true,
  "stage": "precheck",
  "dry_run": {
    "has_changes": true,
    "changed_objects": 2,
    "unified_diff_lines": 18,
    "requires_mfa": false
  },
  "risk_summary": { "critical": 0, "high": 0, "medium": 1, "low": 1, "info": 0 }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `设备不存在` / `A/B 快照不存在或不属于该设备` | 触发 `dry_run` 时设备或快照无效 |
| `422` | `A/B 不能选择同一份快照` / `无法读取 A/B 快照内容` | 触发 `dry_run` 时快照相同或无法读取 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取配置合规规则列表（`GET /api/config-diff/compliance/rules`）

### 1. 接口描述
- **功能说明**：查询全部配置合规规则（含启用与禁用），按 `severity`、`name` 排序。
- **鉴权与权限**：要求持有 `configuration:read` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/config-diff/compliance/rules`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，元素含 `id`、`name`、`description`、`scope_json`、`scope`（`object`）、`rule_type`（`require` / `forbid`）、`pattern`、`minimum_count`（`integer`）、`severity`、`remediation`、`enabled`（`boolean`）、`created_by`、`created_at`、`updated_at`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/config-diff/compliance/rules" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/config-diff/compliance/rules")
print(resp.data)
```
- **成功响应示例**：
```json
[
  {
    "id": "rule-001",
    "name": "必须配置 NTP 服务器",
    "description": "保证日志时间同步",
    "scope": { "roles": ["core"] },
    "rule_type": "require",
    "pattern": "ntp-service unicast-server",
    "minimum_count": 1,
    "severity": "medium",
    "remediation": "请添加至少一条 NTP 服务器配置",
    "enabled": true
  }
]
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建配置合规规则（`POST /api/config-diff/compliance/rules`）

### 1. 接口描述
- **功能说明**：新增一条基于正则表达式匹配的配置合规规则。
- **鉴权与权限**：要求持有 `configuration:update` 权限。
- **限额与约束**：`minimum_count` 范围 `1..1000`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-diff/compliance/rules`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 规则名称，长度 `1..160` |
| `description` | Body | 否 | `string` | 描述，最大长度 `2000` |
| `scope` | Body | 否 | `object` | 范围筛选对象（支持 `roles`/`vendors`/`platforms`），默认 `{}` |
| `rule_type` | Body | 是 | `string` | `"require"` 或 `"forbid"` |
| `pattern` | Body | 是 | `string` | 正则匹配模式，长度 `1..2000` |
| `minimum_count` | Body | 否 | `integer` | 命中次数阈值（`require` 需 `>= minimum_count`，`forbid` 需 `< minimum_count`），默认 `1`，范围 `1..1000` |
| `severity` | Body | 否 | `string` | `critical`、`high`、`medium`（默认）、`low`、`info` |
| `remediation` | Body | 否 | `string` | 整改建议，最大长度 `2000` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新建规则 ID（UUID） |
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-diff/compliance/rules" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "必须启用 SSH",
    "rule_type": "require",
    "pattern": "ssh server enable|ip ssh version 2",
    "minimum_count": 1,
    "severity": "high",
    "enabled": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/config-diff/compliance/rules",
    json_body={'name': '必须启用 SSH',
     'rule_type': 'require',
     'pattern': 'ssh server enable|ip ssh version 2',
     'minimum_count': 1,
     'severity': 'high',
     'enabled': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "11223344-5566-4777-8888-9999aaaabbbb",
  "success": true
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新配置合规规则（`PUT /api/config-diff/compliance/rules/{rule_id}`）

### 1. 接口描述
- **功能说明**：全量更新指定的配置合规规则定义。
- **鉴权与权限**：要求持有 `configuration:update` 权限。
- **限额与约束**：字段约束与创建接口一致。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/config-diff/compliance/rules/{rule_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rule_id` | Path | 是 | `string` | 合规规则 ID |
| `name` | Body | 是 | `string` | 规则名称，长度 `1..160` |
| `description` | Body | 否 | `string` | 描述，最大长度 `2000` |
| `scope` | Body | 否 | `object` | 范围筛选对象 |
| `rule_type` | Body | 是 | `string` | `"require"` 或 `"forbid"` |
| `pattern` | Body | 是 | `string` | 正则匹配模式，长度 `1..2000` |
| `minimum_count` | Body | 否 | `integer` | 命中阈值，范围 `1..1000` |
| `severity` | Body | 否 | `string` | `critical`、`high`、`medium`、`low`、`info` |
| `remediation` | Body | 否 | `string` | 整改建议，最大长度 `2000` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/config-diff/compliance/rules/rule-001" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "必须配置双 NTP 服务器",
    "rule_type": "require",
    "pattern": "ntp-service unicast-server",
    "minimum_count": 2,
    "severity": "medium",
    "enabled": true
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/config-diff/compliance/rules/rule-001",
    json_body={'name': '必须配置双 NTP 服务器',
     'rule_type': 'require',
     'pattern': 'ntp-service unicast-server',
     'minimum_count': 2,
     'severity': 'medium',
     'enabled': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `合规规则不存在` | 规则 ID 不存在 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除配置合规规则（`DELETE /api/config-diff/compliance/rules/{rule_id}`）

### 1. 接口描述
- **功能说明**：删除指定的配置合规规则。
- **鉴权与权限**：要求持有 `configuration:update` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/config-diff/compliance/rules/{rule_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rule_id` | Path | 是 | `string` | 合规规则 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/config-diff/compliance/rules/rule-001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/config-diff/compliance/rules/rule-001")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `合规规则不存在` | 规则 ID 不存在 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行配置合规扫描（`POST /api/config-diff/compliance/scan`）

### 1. 接口描述
- **功能说明**：取目标设备最新有效的 `running` 配置快照，按全部已启用的合规规则执行评估，并将结果写入 `config_compliance_scan_results`。
- **鉴权与权限**：要求持有 `configuration:execute` 权限。
- **限额与约束**：`device_ids` 最多 `500` 个；传空列表则扫描全部设备；无有效运行配置快照的设备标记为 `no_valid_snapshot`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/config-diff/compliance/scan`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_ids` | Body | 否 | `string[]` | 目标设备 ID 列表（最多 `500` 个）；空列表 `[]` 表示全部设备 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 每设备扫描结果：`device_id`、`hostname`、`status`（`completed` / `no_valid_snapshot`）；完成时附加 `id`、`compliant_count`、`noncompliant_count`、`compliance_rate`（`integer` 0..100）、`findings`（`object[]`） |
| `total` | `integer` | 纳入扫描的设备总数 |
| `completed` | `integer` | 成功完成扫描的设备数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/config-diff/compliance/scan" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_ids": ["dev-sw-01"]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/config-diff/compliance/scan", json_body={'device_ids': ['dev-sw-01']})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "scan-001",
      "device_id": "dev-sw-01",
      "hostname": "sh-core-sw01",
      "status": "completed",
      "compliant_count": 4,
      "noncompliant_count": 1,
      "compliance_rate": 80,
      "findings": [
        {
          "rule_id": "rule-001",
          "name": "必须配置 NTP 服务器",
          "status": "missing",
          "severity": "medium",
          "observed_count": 0,
          "expected_count": 1,
          "remediation": "请添加至少一条 NTP 服务器配置"
        }
      ]
    }
  ],
  "total": 1,
  "completed": 1
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。
