# 配置备份、快照与备份策略接口

本文件覆盖 Nexora 内部管理面配置快照、配置对比、手动/定时备份、保留策略及多范围备份策略的全部接口，共 **33 个接口**（来自 `backend/api/configs.py` 25 个 + `backend/api/config_backup_policies.py` 8 个）。

- 认证、会话、RBAC 角色与全局访问策略参见 [authentication.md](../../authentication.md)。
- 公共错误码与响应格式参见 [error-codes.md](../../error-codes.md)。
- **全局鉴权说明**：主应用挂载了全局 `enforce_api_access` 依赖；除各接口显式标注的 `require_role(...)` 最低角色外，调用方均需携带合法会话凭据（`Authorization: Bearer <jwt_token>`）。
- **许可证门控说明**：配置快照读/写、手动备份与轻量差异/搜索校验 `config_basic` 模块授权（部分读接口允许 `automation` 授权替代）；全局计划、保留策略、立即执行与失败重试（定时通道）要求实时 `automation` 模块授权。未授权或策略版本不一致时按 `403`（`LICENSE_MODULE_DISABLED`）快速失败。
- **非管理员脱敏**：查看或下载快照内容、差异原文及搜索结果时，非 `Administrator` 角色返回经 `redact_config_line` 脱敏后的配置文本（`redacted: true`）。

---

## 获取含备份信息的网络设备列表（`GET /api/configs/devices-with-backups`）

### 1. 接口描述
- **功能说明**：分页查询符合配置备份候选条件的非服务器网络设备列表及其快照统计，并返回按站点、资产类型、设备分类与角色聚合的范围树。
- **鉴权与权限**：受全局 `enforce_api_access` 保护，无额外 `require_role` 声明。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `10`）；仅返回满足 `is_config_backup_candidate` 且资产类型不属于 `server` / `host` / `physical_server` 的设备。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/devices-with-backups`
- **请求头**：无特有请求头（认证参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `search` | Query | 否 | `string` | 按主机名、管理 IP 或站点名称模糊匹配，默认 `""` |
| `site_id` | Query | 否 | `string` | 按站点 ID 筛选；传 `unassigned` 匹配未分配站点，默认 `""` |
| `asset_type` | Query | 否 | `string` | 按资产类型筛选（如 `network_device`），默认 `""` |
| `device_category` | Query | 否 | `string` | 按设备分类筛选（如 `switch`、`router`），默认 `""` |
| `device_role` | Query | 否 | `string` | 按设备角色筛选（如 `core`、`access`），默认 `""` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `10`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 当前页候选设备列表，元素含 `id`、`hostname`、`ip_address`、`platform`、`status`、`site_id`、`site_name`、`site_code`、`asset_type`、`device_category`、`device_role`、`backup_count`（`integer`）、`latest_backup`（`string \| null`） |
| `total` | `integer` | 满足条件的候选设备总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `tree` | `object[]` | 单根节点设备范围树（`id`、`kind`、`label`、`count`、`branch`、`children`），层级为 `root -> site -> type -> category -> role` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/devices-with-backups?site_id=site-sh-01&page=1&page_size=10" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/configs/devices-with-backups",
    params={'site_id': 'site-sh-01', 'page': '1', 'page_size': '10'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "dev-sw-01",
      "hostname": "sh-core-sw01",
      "ip_address": "198.51.100.11",
      "platform": "h3c_comware",
      "status": "online",
      "site_id": "site-sh-01",
      "site_name": "上海一区机房",
      "site_code": "SH-DC1",
      "asset_type": "network_device",
      "device_category": "switch",
      "device_role": "core",
      "backup_count": 12,
      "latest_backup": "2026-12-28T18:00:00+00:00"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 10,
  "tree": [
    {
      "id": "root",
      "kind": "root",
      "label": "All assets",
      "count": 1,
      "branch": {},
      "children": []
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取配置快照列表（`GET /api/configs/snapshots`）

### 1. 接口描述
- **功能说明**：按设备、主机名、IP、配置类型或关键字查询授权范围内的配置快照元数据列表，按 `timestamp` 倒序返回。
- **鉴权与权限**：要求角色至少为 `Viewer`；校验 `config_basic`（或 `automation`）实时许可证；按资产 `view` 范围过滤设备与租户。
- **限额与约束**：`config_type` 传 `all` 或空值时不按配置类型过滤。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/snapshots`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Query | 否 | `string \| null` | 按设备 ID 精确过滤 |
| `hostname` | Query | 否 | `string \| null` | 按快照主机名模糊匹配 |
| `ip_address` | Query | 否 | `string \| null` | 按设备管理 IP 模糊匹配 |
| `config_type` | Query | 否 | `string \| null` | 按配置类型过滤：`running`、`startup` 或 `all` |
| `q` | Query | 否 | `string \| null` | 同时模糊匹配主机名或设备管理 IP |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，元素为 `config_snapshots` 表全部列并附加设备表 `ip_address`（`string \| null`）。常见核心字段如下：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 快照 ID（如 `snap-...`） |
| `device_id` | `string` | 设备 ID |
| `hostname` | `string` | 主机名 |
| `ip_address` | `string \| null` | 关联设备管理 IP |
| `vendor` | `string` | 厂商名称 |
| `timestamp` | `string` | 快照时间戳（ISO-8601） |
| `trigger` | `string` | 触发方式（如 `manual`、`scheduled`、`retry`） |
| `author` | `string` | 操作者或系统名 |
| `tag` | `string` | 快照标签 |
| `size` | `integer` | 原始配置字节数 |
| `raw_hash` | `string \| null` | 原始内容 SHA-256 |
| `normalized_hash` | `string \| null` | 标准化内容 SHA-256 |
| `line_count` | `integer \| null` | 配置行数 |
| `section_count` | `integer \| null` | 顶层配置段数量 |
| `integrity_status` | `string \| null` | 完整性状态（如 `verified`、`invalid`） |
| `lifecycle_status` | `string \| null` | 生命周期状态（如 `fingerprinted`、`stored_raw`） |
| `config_type` | `string \| null` | 配置类型（`running` / `startup`） |
| `storage_backend` | `string \| null` | 存储后端（如 `local`、`s3`） |
| `storage_status` | `string \| null` | 存储状态（如 `READY`、`ERROR`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/snapshots?device_id=dev-sw-01&config_type=running" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/configs/snapshots",
    params={'device_id': 'dev-sw-01', 'config_type': 'running'},
)
print(resp.data)
```
- **成功响应示例**：
```json
[
  {
    "id": "snap-a1b2c3d4e5f6",
    "device_id": "dev-sw-01",
    "hostname": "sh-core-sw01",
    "ip_address": "198.51.100.11",
    "vendor": "H3C",
    "timestamp": "2026-12-28T18:00:00+00:00",
    "trigger": "scheduled",
    "author": "system",
    "tag": "",
    "size": 14820,
    "integrity_status": "verified",
    "config_type": "running",
    "storage_status": "READY"
  }
]
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `config_basic` 与 `automation` 均未激活或实时策略校验失败 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取指定设备的差异对比快照列表（`GET /api/configs/devices/{device_id}/snapshots`）

### 1. 接口描述
- **功能说明**：列出指定设备的全部配置快照摘要并标记是否为当前运行配置基线（`is_baseline`），不依赖漂移或自动化模块授权。
- **鉴权与权限**：要求角色至少为 `Viewer`；校验 `config_basic`（或 `automation`）实时许可证；校验设备处于当前用户 `asset:view` 范围内。
- **限额与约束**：无分页，按 `timestamp` 倒序返回该设备全部快照。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/devices/{device_id}/snapshots`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，元素字段如下：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 快照 ID |
| `device_id` | `string` | 设备 ID |
| `hostname` | `string` | 主机名 |
| `vendor` | `string` | 厂商 |
| `timestamp` | `string` | 快照时间戳 |
| `trigger` | `string` | 触发来源 |
| `author` | `string` | 创建人 |
| `tag` | `string` | 快照标签 |
| `size` | `integer` | 配置字节数 |
| `integrity_status` | `string \| null` | 完整性状态 |
| `validation_status` | `string \| null` | 内容校验状态 |
| `validation_message` | `string \| null` | 内容校验说明 |
| `config_type` | `string \| null` | 配置类型（`running` / `startup`） |
| `collection_source` | `string \| null` | 采集来源 |
| `collection_task_id` | `string \| null` | 采集任务 ID |
| `change_ticket_id` | `string \| null` | 关联变更单 ID |
| `line_count` | `integer \| null` | 配置行数 |
| `is_baseline` | `integer` | 是否为运行配置基线（`1` 是，`0` 否） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/devices/dev-sw-01/snapshots" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/devices/dev-sw-01/snapshots")
print(resp.data)
```
- **成功响应示例**：
```json
[
  {
    "id": "snap-a1b2c3d4e5f6",
    "device_id": "dev-sw-01",
    "hostname": "sh-core-sw01",
    "vendor": "H3C",
    "timestamp": "2026-12-28T18:00:00+00:00",
    "trigger": "scheduled",
    "author": "system",
    "tag": "",
    "size": 14820,
    "integrity_status": "verified",
    "validation_status": "valid",
    "validation_message": "",
    "config_type": "running",
    "collection_source": null,
    "collection_task_id": null,
    "change_ticket_id": null,
    "line_count": 412,
    "is_baseline": 1
  }
]
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `config_basic` 与 `automation` 授权均未激活 |
| `404` | `Device not found` | 设备不存在或不在当前用户授权范围内 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 只读对比两份配置快照（`GET /api/configs/diff`）

### 1. 接口描述
- **功能说明**：以只读方式生成两份快照的统一差异（unified diff），支持标准化对比或原文对比，并按角色执行敏感行脱敏。
- **鉴权与权限**：要求角色至少为 `Viewer`；校验 `config_basic`（或 `automation`）实时许可证；两份快照均须在当前用户 `asset:view` 范围内。
- **限额与约束**：禁止将同一快照与其自身对比；`mode` 为 `normalized` 时一律经过标准化与脱敏处理，`mode` 为 `raw` 时仅管理员可见未脱敏原文。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/diff`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `left_id` | Query | 是 | `string` | 左侧（基准）快照 ID，最小长度 `1` |
| `right_id` | Query | 是 | `string` | 右侧（目标）快照 ID，最小长度 `1` |
| `mode` | Query | 否 | `string` | 对比模式：`normalized`（默认）或 `raw` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `left` | `object` | 左侧快照元数据（`id`、`device_id`、`hostname`、`vendor`、`timestamp`、`trigger`、`config_type`） |
| `right` | `object` | 右侧快照元数据（字段同 `left`） |
| `mode` | `string` | 实际采用的对比模式（`normalized` / `raw`） |
| `redacted` | `boolean` | 是否执行角色脱敏（非 `Administrator` 为 `true`） |
| `read_only` | `boolean` | 固定为 `true` |
| `added_lines` | `integer` | 新增行数（不含 `+++` 头行） |
| `removed_lines` | `integer` | 删除行数（不含 `---` 头行） |
| `lines` | `string[]` | `difflib.unified_diff` 输出行数组 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/diff?left_id=snap-old01&right_id=snap-new02&mode=normalized" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/configs/diff",
    params={'left_id': 'snap-old01', 'right_id': 'snap-new02', 'mode': 'normalized'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "left": {
    "id": "snap-old01",
    "device_id": "dev-sw-01",
    "hostname": "sh-core-sw01",
    "vendor": "H3C",
    "timestamp": "2026-12-27T18:00:00+00:00",
    "trigger": "scheduled",
    "config_type": "running"
  },
  "right": {
    "id": "snap-new02",
    "device_id": "dev-sw-01",
    "hostname": "sh-core-sw01",
    "vendor": "H3C",
    "timestamp": "2026-12-28T18:00:00+00:00",
    "trigger": "manual",
    "config_type": "running"
  },
  "mode": "normalized",
  "redacted": true,
  "read_only": true,
  "added_lines": 1,
  "removed_lines": 0,
  "lines": [
    "--- sh-core-sw01:snap-old01",
    "+++ sh-core-sw01:snap-new02",
    "@@ -10,2 +10,3 @@",
    " vlan 100",
    "+vlan 200"
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `config_basic` 与 `automation` 授权均未激活 |
| `404` | `Snapshot not found` / `Snapshot object not found` | 快照元数据或对象存储文件不存在 |
| `422` | `mode must be normalized or raw` | `mode` 非法 |
| `422` | `Cannot diff a snapshot against itself` | `left_id` 与 `right_id` 相同 |
| `503` | `Snapshot storage unavailable` | 对象存储服务不可用 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取每台设备的最新配置备份（`GET /api/configs/latest-backups`）

### 1. 接口描述
- **功能说明**：分页返回每台设备最近一次配置快照摘要与存储状态；尚无备份的设备排在末尾且快照字段为空串或 `0`。
- **鉴权与权限**：受全局 `enforce_api_access` 保护，无额外 `require_role` 声明。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/latest-backups`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `search` | Query | 否 | `string` | 按设备主机名或管理 IP 模糊匹配，默认 `""` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 设备最新备份列表，字段含 `id`、`device_id`、`hostname`、`ip_address`、`vendor`、`platform`、`device_status`、`trigger`、`timestamp`、`size`（`integer`）、`raw_hash`、`normalized_hash`、`line_count`（`integer`）、`section_count`（`integer`）、`integrity_status`、`lifecycle_status`、`storage_backend`、`storage_bucket`、`object_key`、`object_size`（`integer`）、`object_sha256`、`content_type`、`storage_status` |
| `total` | `integer` | 匹配设备总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/latest-backups?search=core&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/configs/latest-backups",
    params={'search': 'core', 'page': '1', 'page_size': '20'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "snap-a1b2c3d4e5f6",
      "device_id": "dev-sw-01",
      "hostname": "sh-core-sw01",
      "ip_address": "198.51.100.11",
      "vendor": "H3C",
      "platform": "h3c_comware",
      "device_status": "online",
      "trigger": "scheduled",
      "timestamp": "2026-12-28T18:00:00+00:00",
      "size": 14820,
      "raw_hash": "e3b0c442...",
      "normalized_hash": "9f86d081...",
      "line_count": 412,
      "section_count": 38,
      "integrity_status": "verified",
      "lifecycle_status": "fingerprinted",
      "storage_backend": "local",
      "storage_bucket": "",
      "object_key": "configs/2026/12/28/snap-a1b2c3d4e5f6.cfg.enc",
      "object_size": 14900,
      "object_sha256": "a591a6d4...",
      "content_type": "text/plain; charset=utf-8",
      "storage_status": "READY"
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

## 获取配置备份批次列表（`GET /api/configs/backup-runs`）

### 1. 接口描述
- **功能说明**：分页查询配置备份执行批次（`config_backup_runs`），支持按设备 ID 和日期区间筛选，并按站点汇总非服务器网络设备的执行结果计数。
- **鉴权与权限**：要求角色至少为 `Viewer`；非管理员按 `asset:view` 设备范围过滤可见批次与聚合计数。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`）；筛选日期必须是 `YYYY-MM-DD` 且不得晚于当前 UTC 日期，`start_date <= end_date`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/backup-runs`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Query | 否 | `string` | 仅返回包含该设备的批次，默认 `""` |
| `date` | Query | 否 | `string` | 单日筛选（`YYYY-MM-DD`），在未传 `start_date`/`end_date` 时生效 |
| `start_date` | Query | 否 | `string` | 起始日期（含，`YYYY-MM-DD`） |
| `end_date` | Query | 否 | `string` | 结束日期（含，`YYYY-MM-DD`） |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 批次列表，元素含 `id`、`trigger`、`author`、`status`、`started_at`、`finished_at`、`total_devices`、`success_count`、`failed_count`、`skipped_count`、`policy_id`、`policy_snapshot`、`error_message` 及 `site_summary`（`object[]`，含 `site`/`total`/`success`/`failed`/`skipped`/`unknown`） |
| `total` | `integer` | 批次总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/backup-runs?start_date=2026-12-20&end_date=2026-12-28&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/configs/backup-runs",
    params={'start_date': '2026-12-20', 'end_date': '2026-12-28', 'page': '1', 'page_size': '20'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "run-01a2b3c4d5e6",
      "trigger": "scheduled",
      "author": "system",
      "status": "completed",
      "started_at": "2026-12-28T18:00:00+00:00",
      "finished_at": "2026-12-28T18:01:15+00:00",
      "total_devices": 12,
      "success_count": 12,
      "failed_count": 0,
      "skipped_count": 0,
      "policy_id": "backup-policy-default",
      "policy_snapshot": "{\"policy_id\":\"backup-policy-default\"}",
      "error_message": "",
      "site_summary": [
        {
          "site": "上海一区机房",
          "total": 12,
          "success": 12,
          "failed": 0,
          "skipped": 0,
          "unknown": 0
        }
      ]
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `date must use YYYY-MM-DD` | 日期格式非法 |
| `400` | `backup date cannot be in the future` | 日期晚于当前 UTC 日期 |
| `400` | `start_date must be before or equal to end_date` | 日期区间倒置 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取单个备份批次详情与设备明细（`GET /api/configs/backup-runs/{run_id}`）

### 1. 接口描述
- **功能说明**：获取指定备份批次的汇总信息（含按站点统计）以及分页后的非服务器设备执行明细列表。
- **鉴权与权限**：要求角色至少为 `Viewer`；非管理员按 `asset:view` 范围过滤，若批次下无任何可见设备则返回 `404`。
- **限额与约束**：`page_size` 范围 `1..100`（默认 `25`）；响应自动移除历史遗留字段 `tftp_status`、`tftp_server`、`tftp_log`、`tftp_uploaded_count`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/backup-runs/{run_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | 备份批次 ID |
| `site` | Query | 否 | `string` | 按站点名称筛选；传 `all`、`*` 或空串表示不筛选 |
| `status` | Query | 否 | `string` | 按执行状态筛选：`all`（默认）、`success`、`failed`、`skipped`、`unknown`、`abnormal`、`attention` |
| `search` | Query | 否 | `string` | 按主机名、IP 或平台模糊匹配 |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `25`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `run` | `object` | 批次详情（不含已剔除的 TFTP 历史字段），含重算后的 `total_devices`、`success_count`、`failed_count`、`skipped_count` 及 `site_summary`（`object[]`） |
| `devices` | `object[]` | 设备执行明细，含 `id`、`device_id`、`hostname`、`ip_address`、`platform`、`status`、`reason`、`detail`、`snapshot_id`、`started_at`、`finished_at`、`duration_ms`、`site` |
| `total` | `integer` | 筛选后的设备明细总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/backup-runs/run-01a2b3c4d5e6?status=failed&page=1&page_size=25" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/configs/backup-runs/run-01a2b3c4d5e6",
    params={'status': 'failed', 'page': '1', 'page_size': '25'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "run": {
    "id": "run-01a2b3c4d5e6",
    "trigger": "scheduled",
    "author": "system",
    "status": "partial",
    "total_devices": 12,
    "success_count": 11,
    "failed_count": 1,
    "skipped_count": 0,
    "site_summary": [
      { "site": "上海一区机房", "total": 12, "success": 11, "failed": 1, "skipped": 0, "unknown": 0 }
    ]
  },
  "devices": [
    {
      "id": "run-device-001",
      "device_id": "dev-sw-09",
      "hostname": "sh-acc-sw09",
      "ip_address": "198.51.100.19",
      "platform": "cisco_ios",
      "status": "failed",
      "reason": "认证失败",
      "detail": "SSH authentication failed",
      "snapshot_id": null,
      "started_at": "2026-12-28T18:00:05+00:00",
      "finished_at": "2026-12-28T18:00:12+00:00",
      "duration_ms": 7000,
      "site": "上海一区机房"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 25
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Backup run not found` | 批次不存在或当前用户无权查看该批次内任何设备 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建配置快照（`POST /api/configs/snapshots`）

### 1. 接口描述
- **功能说明**：上传并校验一条设备配置内容，写入对象存储及 `config_snapshots` 元数据表，并记录 `CONFIG_SNAPSHOT_CREATE` 审计事件。
- **鉴权与权限**：要求角色至少为 `Operator`；校验 `config_basic`（或 `automation`）实时许可证；非管理员须拥有目标设备的 `asset:update` 范围权限。
- **限额与约束**：配置内容须通过完整性校验（非空、无命令报错特征、字节数 >= 64 且非空行数 >= 3）；对象存储上传失败时写入本地 spool 并返回 `503`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/configs/snapshots`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 目标设备 ID |
| `hostname` | Body | 是 | `string` | 设备主机名 |
| `vendor` | Body | 是 | `string` | 设备厂商 |
| `content` | Body | 是 | `string` | 原始配置文本 |
| `trigger` | Body | 否 | `string` | 触发类型，默认 `"manual"` |
| `author` | Body | 否 | `string` | 默认 `"admin"`（实际优先取当前登录用户名） |
| `tag` | Body | 否 | `string` | 快照标签，默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 生成的快照 ID（`snap-...`） |
| `device_id` | `string` | 设备 ID |
| `hostname` | `string` | 主机名 |
| `vendor` | `string` | 厂商 |
| `timestamp` | `string` | 创建时间（ISO-8601 UTC） |
| `trigger` | `string` | 触发来源 |
| `author` | `string` | 操作人用户名 |
| `tag` | `string` | 标签 |
| `size` | `integer` | 配置 UTF-8 字节数 |
| `raw_hash` | `string` | 原始内容 SHA-256 |
| `normalized_hash` | `string` | 标准化内容 SHA-256 |
| `line_count` | `integer` | 行数 |
| `section_count` | `integer` | 配置段数 |
| `integrity_status` | `string` | 固定为 `"verified"` |
| `lifecycle_status` | `string` | 固定为 `"fingerprinted"` |
| `normalizer_version` | `string` | 标准化版本（`"ncm-v3"`） |
| `truncation_reason` | `string` | 截断原因，成功时为 `""` |
| `file_path` | `string` | 兼容占位字段，固定为 `""` |
| `storage_backend` | `string` | 存储后端名称 |
| `storage_config_id` | `string` | 存储配置 ID |
| `storage_bucket` | `string` | 存储桶名称 |
| `object_key` | `string` | 对象键 |
| `object_version_id` | `string` | 对象版本 ID |
| `object_size` | `integer` | 存储对象字节数 |
| `object_sha256` | `string` | 存储对象 SHA-256 |
| `content_type` | `string` | 内容类型 |
| `storage_status` | `string` | 固定为 `"READY"` |
| `storage_spool_path` | `string` | 失败补偿路径，成功时为 `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/configs/snapshots" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "device_id": "dev-sw-01",
    "hostname": "sh-core-sw01",
    "vendor": "H3C",
    "content": "sysname sh-core-sw01\nvlan 100\ninterface GigabitEthernet1/0/1\n port access vlan 100\n",
    "trigger": "manual",
    "tag": "pre-change"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/configs/snapshots",
    json_body={'device_id': 'dev-sw-01',
     'hostname': 'sh-core-sw01',
     'vendor': 'H3C',
     'content': 'sysname sh-core-sw01\n'
                'vlan 100\n'
                'interface GigabitEthernet1/0/1\n'
                ' port access vlan 100\n',
     'trigger': 'manual',
     'tag': 'pre-change'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "snap-9f8e7d6c5b4a",
  "device_id": "dev-sw-01",
  "hostname": "sh-core-sw01",
  "vendor": "H3C",
  "timestamp": "2026-12-29T06:00:00+00:00",
  "trigger": "manual",
  "author": "ops_admin",
  "tag": "pre-change",
  "storage_status": "READY",
  "integrity_status": "verified",
  "lifecycle_status": "fingerprinted",
  "normalizer_version": "ncm-v3",
  "size": 86,
  "line_count": 4
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `config_basic` 与 `automation` 授权均未激活 |
| `403` | `Device is outside your authorized scope` | 目标设备不在当前非管理员用户可编辑范围内 |
| `422` | `配置内容未通过完整性校验，未创建有效版本` | 内容为空、行数/大小不足或含命令报错输出 |
| `503` | `CONFIG_SNAPSHOT_STORAGE_ERROR` | 对象存储不可用，已尝试写入本地 spool |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 读取配置快照内容（`GET /api/configs/snapshots/{snap_id}/content`）

### 1. 接口描述
- **功能说明**：从对象存储读取指定快照的配置正文并实时核验 `raw_hash` 完整性；非管理员自动脱敏返回。
- **鉴权与权限**：要求角色至少为 `Viewer`；校验 `config_basic`（或 `automation`）实时许可证；校验快照属于当前用户 `asset:view` 范围。
- **限额与约束**：若存储对象缺失返回 `404`；存储不可用返回 `503`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/snapshots/{snap_id}/content`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `snap_id` | Path | 是 | `string` | 快照 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 快照 ID |
| `content` | `string` | 配置文本（非管理员返回脱敏文本） |
| `redacted` | `boolean` | 是否已脱敏 |
| `hostname` | `string` | 主机名 |
| `vendor` | `string` | 厂商 |
| `timestamp` | `string` | 快照时间戳 |
| `trigger` | `string` | 触发来源 |
| `device_id` | `string` | 设备 ID |
| `size` | `integer` | 字节数 |
| `raw_hash` | `string` | 已存储原始 SHA-256 |
| `normalized_hash` | `string` | 已存储标准化 SHA-256 |
| `line_count` | `integer` | 行数 |
| `section_count` | `integer` | 配置段数 |
| `integrity_status` | `string` | 实时核验结果：`verified`、`legacy_unverified` 或 `hash_mismatch` |
| `lifecycle_status` | `string` | 生命周期状态 |
| `normalizer_version` | `string` | 标准化版本 |
| `storage_backend` | `string` | 存储后端 |
| `storage_config_id` | `string` | 存储配置 ID |
| `storage_bucket` | `string` | 存储桶 |
| `object_key` | `string` | 对象键 |
| `storage_status` | `string` | 存储状态 |
| `object_size` | `integer` | 对象字节数 |
| `object_sha256` | `string` | 对象 SHA-256 |
| `content_type` | `string` | 内容类型 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/snapshots/snap-a1b2c3d4e5f6/content" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/snapshots/snap-a1b2c3d4e5f6/content")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "id": "snap-a1b2c3d4e5f6",
  "content": "sysname sh-core-sw01\nsnmp-agent community read ***\n",
  "redacted": true,
  "hostname": "sh-core-sw01",
  "vendor": "H3C",
  "timestamp": "2026-12-28T18:00:00+00:00",
  "trigger": "scheduled",
  "device_id": "dev-sw-01",
  "size": 14820,
  "integrity_status": "verified",
  "storage_status": "READY"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `config_basic` 与 `automation` 授权均未激活 |
| `404` | `Snapshot not found` / `Snapshot object not found` | 快照或底层对象不存在 |
| `503` | `Snapshot storage unavailable` | 对象存储服务不可用 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 下载配置快照文件（`GET /api/configs/snapshots/{snap_id}/download`）

### 1. 接口描述
- **功能说明**：以纯文本附件形式下载指定快照文件并写入 `CONFIG_SNAPSHOT_DOWNLOAD` 审计事件；非管理员下载经脱敏的配置内容。
- **鉴权与权限**：要求角色至少为 `Viewer`；校验 `config_basic`（或 `automation`）实时许可证；校验快照属于当前用户 `asset:view` 范围。
- **限额与约束**：文件名由清洗后的主机名与紧凑时间戳组成，扩展名为 `.cfg`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/snapshots/{snap_id}/download`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `snap_id` | Path | 是 | `string` | 快照 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: text/plain`，`Content-Disposition: attachment; filename="<safe_host>_<ts>.cfg"`。
- **响应体**：纯文本配置内容（非管理员已脱敏）。

### 5. 调用示例
- **请求示例**：
```bash
curl -OJ -sS "https://<nexora-host>/api/configs/snapshots/snap-a1b2c3d4e5f6/download" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/snapshots/snap-a1b2c3d4e5f6/download")
print(resp.data)
```
- **成功响应示例**：
```text
HTTP/1.1 200 OK
Content-Type: text/plain; charset=utf-8
Content-Disposition: attachment; filename="sh-core-sw01_20261228_180000.cfg"

sysname sh-core-sw01
vlan 100
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `config_basic` 与 `automation` 授权均未激活 |
| `404` | `Snapshot not found` / `Snapshot object not found` | 快照或底层对象不存在 |
| `503` | `Snapshot storage unavailable` | 对象存储服务不可用 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除配置快照（`DELETE /api/configs/snapshots/{snap_id}`）

### 1. 接口描述
- **功能说明**：先删除对象存储中的快照文件，再删除数据库元数据并记录 `CONFIG_SNAPSHOT_DELETE` 审计事件。
- **鉴权与权限**：要求角色至少为 `Administrator`；按快照作用域过滤记录。
- **限额与约束**：若对象存储删除失败，将拒绝删除元数据并返回 `503`（Fail Closed）。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/configs/snapshots/{snap_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `snap_id` | Path | 是 | `string` | 快照 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `ok` | `boolean` | 删除成功时固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/configs/snapshots/snap-a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/configs/snapshots/snap-a1b2c3d4e5f6")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "ok": true
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Snapshot not found` | 快照不存在或不在授权范围 |
| `503` | `对象存储删除失败，未删除快照元数据` | 底层存储删除失败 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取近 24 小时备份失败汇总（`GET /api/configs/backup-failures-summary`）

### 1. 接口描述
- **功能说明**：统计近 24 小时内最近一个含失败非服务器设备的备份批次中失败设备数，供仪表盘摘要卡片使用。
- **鉴权与权限**：要求角色至少为 `Viewer`；强制执行 `asset:view` 资源范围及站点作用域校验。
- **限额与约束**：统计窗口固定为 `24` 小时。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/backup-failures-summary`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 站点 ID；传 `all`（默认）表示所有授权站点 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 固定为 `"ready"` |
| `failed_devices` | `integer` | 最近失败批次中去重后的失败设备数 |
| `run_id` | `string \| null` | 对应批次 ID；无失败批次时为 `null` |
| `run_started_at` | `string \| null` | 对应批次开始时间；无失败批次时为 `null` |
| `window_hours` | `integer` | 统计窗口小时数，固定 `24` |
| `as_of` | `string` | 计算时间戳（ISO-8601 UTC） |
| `scope` | `object` | 范围描述，含 `site_id` 与 `kind`（`site` / `all_authorized_sites`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/backup-failures-summary?site_id=all" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/backup-failures-summary", params={'site_id': 'all'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "status": "ready",
  "failed_devices": 1,
  "run_id": "run-01a2b3c4d5e6",
  "run_started_at": "2026-12-28T18:00:00+00:00",
  "window_hours": 24,
  "as_of": "2026-12-29T06:00:00+00:00",
  "scope": {
    "site_id": "all",
    "kind": "all_authorized_sites"
  }
}
```

### 6. 业务错误码
无特有业务错误码；站点越权或公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取配置备份统计看板数据（`GET /api/configs/backup-stats`）

### 1. 接口描述
- **功能说明**：聚合今日备份执行情况（优先取台账表 `config_backup_run_devices`，无台账时回退快照统计）、近 7 天趋势、全网快照/存储总量、每设备统计及最近 20 条快照记录。
- **鉴权与权限**：受全局 `enforce_api_access` 保护，无额外 `require_role` 声明。
- **限额与约束**：仅统计非服务器资产（排除 `server`、`host`、`physical_server`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/backup-stats`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 统计负载对象，详见下表 |
| `data.today` | `object` | 今日计数：`total`、`scheduled`、`manual`、`success`、`failed`、`skipped`、`unobserved`（均为 `integer`） |
| `data.daily_history` | `object[]` | 近 7 天每日统计：`date`、`scheduled`、`manual`、`total` |
| `data.total_snapshots` | `integer` | 快照总数 |
| `data.total_devices_backed` | `integer` | 已存在备份的设备去重数 |
| `data.storage_bytes` | `integer` | 快照累计字节数 |
| `data.device_stats` | `object[]` | 每设备摘要：`id`、`hostname`、`ip_address`、`platform`、`status`、`backup_count`、`latest_backup`、`last_trigger` |
| `data.recent_backups` | `object[]` | 最近 20 条快照摘要 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/backup-stats" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/backup-stats")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "today": {
      "total": 12,
      "scheduled": 10,
      "manual": 2,
      "success": 12,
      "failed": 0,
      "skipped": 0,
      "unobserved": 0
    },
    "daily_history": [
      { "date": "2026-12-28", "scheduled": 10, "manual": 2, "total": 12 }
    ],
    "total_snapshots": 120,
    "total_devices_backed": 12,
    "storage_bytes": 1784320,
    "device_stats": [],
    "recent_backups": []
  }
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 快速全文检索最新配置（`GET /api/configs/search`）

### 1. 接口描述
- **功能说明**：在授权范围内每台设备的最新配置快照中执行不区分大小写的子串搜索，返回命中行及前后 1 行上下文；高级结构化搜索请使用 `POST /api/configs/search/query`。
- **鉴权与权限**：要求角色至少为 `Viewer`；校验 `config_basic`（或 `automation`）实时许可证；非管理员命中内容经 `redact_config_line` 脱敏。
- **限额与约束**：关键字去空白后长度 `< 2` 直接返回 `[]`；最多读取 `200` 份最新快照；每设备最多返回 `30` 条命中行，总结果按命中数倒序截断至 `limit`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/search`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 搜索关键字，默认 `""`（有效长度至少 2 字符） |
| `limit` | Query | 否 | `integer` | 最大返回设备数，默认 `50` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：`object[]`，元素字段如下：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `device_id` | `string` | 设备 ID |
| `hostname` | `string` | 主机名 |
| `ip_address` | `string` | 管理 IP |
| `platform` | `string` | 平台 |
| `vendor` | `string` | 厂商 |
| `snapshot_id` | `string` | 命中的最新快照 ID |
| `snapshot_time` | `string` | 快照时间 |
| `redacted` | `boolean` | 是否已脱敏 |
| `total_matches` | `integer` | 总命中行数 |
| `matches` | `object[]` | 最多 30 条命中记录（`line`、`content`、`context`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/search?q=ntp-service&limit=10" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/search", params={'q': 'ntp-service', 'limit': '10'})
print(resp.data)
```
- **成功响应示例**：
```json
[
  {
    "device_id": "dev-sw-01",
    "hostname": "sh-core-sw01",
    "ip_address": "198.51.100.11",
    "platform": "h3c_comware",
    "vendor": "H3C",
    "snapshot_id": "snap-a1b2c3d4e5f6",
    "snapshot_time": "2026-12-28T18:00:00+00:00",
    "redacted": true,
    "total_matches": 1,
    "matches": [
      {
        "line": 22,
        "content": "ntp-service unicast-server 198.51.100.200",
        "context": [
          { "line": 21, "content": "!" },
          { "line": 22, "content": "ntp-service unicast-server 198.51.100.200" },
          { "line": 23, "content": "!" }
        ]
      }
    ]
  }
]
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `config_basic` 与 `automation` 授权均未激活 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取全局配置备份计划（`GET /api/configs/schedule`）

### 1. 接口描述
- **功能说明**：读取 `global_vars` 中保存的兼容全局定时备份计划（默认 `enabled: true`, `cron: "0 2 * * *"`）。
- **鉴权与权限**：受全局 `enforce_api_access` 保护；校验 `automation` 实时只读许可证。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/schedule`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `enabled` | `boolean` | 是否启用全局定时备份 |
| `cron` | `string` | 标准 5 位 Cron 表达式（默认 `"0 2 * * *"`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/schedule" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/schedule")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "enabled": true,
  "cron": "0 2 * * *"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `automation` 授权未激活或策略校验失败 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新全局配置备份计划（`PUT /api/configs/schedule`）

### 1. 接口描述
- **功能说明**：校验并更新兼容全局定时备份计划，同步至默认备份策略（`backup-policy-default`）并重排 APScheduler 任务。
- **鉴权与权限**：受全局 `enforce_api_access` 保护；校验 `automation` 实时写许可证。
- **限额与约束**：`cron` 必须通过 `croniter.is_valid` 校验。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/configs/schedule`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `enabled` | Body | 是 | `boolean` | 是否启用定时备份 |
| `cron` | Body | 否 | `string` | Cron 表达式，默认 `"0 2 * * *"` |
| `hour` | Body | 否 | `integer \| null` | 兼容保留字段（当前逻辑直接采用 `cron`） |
| `minute` | Body | 否 | `integer \| null` | 兼容保留字段（当前逻辑直接采用 `cron`） |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `enabled` | `boolean` | 更新后的启用状态 |
| `cron` | `string` | 更新后的 Cron 表达式 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/configs/schedule" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"enabled": true, "cron": "0 3 * * *"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/configs/schedule", json_body={'enabled': True, 'cron': '0 3 * * *'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "enabled": true,
  "cron": "0 3 * * *"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `Invalid cron expression: <cron>` | Cron 表达式语法无效 |
| `403` | `LICENSE_MODULE_DISABLED` | `automation` 写授权未激活 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 立即触发全局配置备份（`POST /api/configs/run-now`）

### 1. 接口描述
- **功能说明**：异步创建全网定时通道配置备份任务（`trigger='scheduled'`），返回 `run_id` 供轮询进度。
- **鉴权与权限**：要求角色至少为 `Administrator`；校验 `automation` 实时写许可证。
- **限额与约束**：任务异步执行，完成后进度缓存保留 `600` 秒。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/configs/run-now`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 固定为 `"started"` |
| `run_id` | `string` | 32 位十六进制任务 ID |
| `message` | `string` | 轮询指引说明 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/configs/run-now" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/configs/run-now")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "status": "started",
  "run_id": "4f8e1a2b3c4d5e6f7a8b9c0d1e2f3a4b",
  "message": "Config backup triggered. Poll /configs/run-now/{run_id}/progress for status."
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `automation` 写授权未激活 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 重试指定备份批次中的失败设备（`POST /api/configs/backup-runs/{run_id}/retry-failed`）

### 1. 接口描述
- **功能说明**：基于指定历史批次筛选失败或异常状态的非服务器设备，异步启动新的自动化重试批次（`trigger='retry'`）。
- **鉴权与权限**：要求角色至少为 `Administrator`；校验 `automation` 实时写许可证。
- **限额与约束**：若原批次中无失败/未知设备，返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/configs/backup-runs/{run_id}/retry-failed`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | 原始备份批次 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 固定为 `"started"` |
| `run_id` | `string` | 新生成的重试批次 ID |
| `device_count` | `integer` | 纳入重试的设备数量 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/configs/backup-runs/run-01a2b3c4d5e6/retry-failed" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/configs/backup-runs/run-01a2b3c4d5e6/retry-failed")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "status": "started",
  "run_id": "9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d",
  "device_count": 2
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `No failed or unknown devices to retry in this batch` | 该批次无待重试的失败或未知状态设备 |
| `403` | `LICENSE_MODULE_DISABLED` | `automation` 写授权未激活 |
| `404` | `Backup run not found` | 原始批次不存在 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询备份任务实时进度（`GET /api/configs/run-now/{run_id}/progress`）

### 1. 接口描述
- **功能说明**：从进程内 `_backup_runs` 缓存读取指定 `run_id` 的实时执行进度与设备结果列表。
- **鉴权与权限**：受全局 `enforce_api_access` 保护；校验 `automation` 实时只读许可证。
- **限额与约束**：已完成任务在内存中保留 `600` 秒后过期清理；历史持久化记录请查询 `GET /api/configs/backup-runs/{run_id}`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/run-now/{run_id}/progress`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | 异步任务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `run_id` | `string` | 任务 ID |
| `total` | `integer` | 纳入执行的设备总数 |
| `skipped` | `integer` | 跳过的设备数 |
| `done` | `integer` | 已完成设备数 |
| `success` | `integer` | 成功数 |
| `failed` | `integer` | 失败数 |
| `finished` | `boolean` | 是否已全部完成 |
| `started_at` | `number` | 开始时间戳（Unix 秒） |
| `finished_at` | `number \| null` | 结束时间戳（Unix 秒），进行中为 `null` |
| `devices` | `object[]` | 每设备执行结果摘要 |
| `paused` | `boolean` | （可选）因授权撤销暂停时为 `true` |
| `reason` | `string` | （可选）暂停原因 |
| `policy_revision` | `integer` | （可选）暂停时的策略版本号 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/run-now/4f8e1a2b3c4d5e6f7a8b9c0d1e2f3a4b/progress" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/run-now/4f8e1a2b3c4d5e6f7a8b9c0d1e2f3a4b/progress")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "run_id": "4f8e1a2b3c4d5e6f7a8b9c0d1e2f3a4b",
  "total": 12,
  "skipped": 0,
  "done": 12,
  "success": 12,
  "failed": 0,
  "finished": true,
  "started_at": 1766988000.12,
  "finished_at": 1766988062.45,
  "devices": []
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `automation` 只读授权未激活 |
| `404` | `Run not found or already expired` | 任务不存在或已完成超过 600 秒被清理 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 预览全局备份计划未来触发时间与目标设备（`GET /api/configs/schedule/preview`）

### 1. 接口描述
- **功能说明**：根据当前全局计划计算未来 `n` 次 UTC 触发时间，并返回当前在线且满足候选条件的非模拟 IP 设备列表。
- **鉴权与权限**：受全局 `enforce_api_access` 保护；校验 `automation` 实时只读许可证。
- **限额与约束**：`n` 范围 `1..50`（默认 `10`）；计划禁用时 `upcoming` 返回空数组 `[]`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/schedule/preview`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `n` | Query | 否 | `integer` | 预览未来执行次数，默认 `10`，范围 `1..50` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `enabled` | `boolean` | 计划是否启用 |
| `cron` | `string` | 当前 Cron 表达式 |
| `upcoming` | `string[]` | 未来 `n` 次触发时间（ISO-8601 UTC） |
| `devices` | `object[]` | 目标在线设备（`id`、`hostname`、`ip_address`、`platform`、`status`） |
| `device_count` | `integer` | 目标在线设备数量 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/schedule/preview?n=3" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/schedule/preview", params={'n': '3'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "enabled": true,
  "cron": "0 2 * * *",
  "upcoming": [
    "2026-12-30T02:00:00+00:00",
    "2026-12-31T02:00:00+00:00",
    "2027-01-01T02:00:00+00:00"
  ],
  "devices": [
    {
      "id": "dev-sw-01",
      "hostname": "sh-core-sw01",
      "ip_address": "198.51.100.11",
      "platform": "h3c_comware",
      "status": "online"
    }
  ],
  "device_count": 1
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `automation` 只读授权未激活 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取全局快照保留策略（`GET /api/configs/retention`）

### 1. 接口描述
- **功能说明**：读取 `global_vars` 中保存的兼容全局快照保留天数与单设备最大版本数。
- **鉴权与权限**：受全局 `enforce_api_access` 保护；校验 `automation` 实时只读许可证。
- **限额与约束**：返回值自动裁剪至合法区间：`max_days` `1..3650`，`max_per_device` `1..5000`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/retention`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `max_days` | `integer` | 快照保留最长天数（默认 `90`，范围 `1..3650`） |
| `max_per_device` | `integer` | 单设备最多保留版本数（默认 `30`，范围 `1..5000`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/retention" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/retention")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "max_days": 90,
  "max_per_device": 30
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `automation` 只读授权未激活 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新全局快照保留策略（`PUT /api/configs/retention`）

### 1. 接口描述
- **功能说明**：更新兼容全局快照保留策略，供无策略归属的清理任务使用。
- **鉴权与权限**：受全局 `enforce_api_access` 保护；校验 `automation` 实时写许可证。
- **限额与约束**：`max_days` `1..3650`，`max_per_device` `1..5000`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/configs/retention`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `max_days` | Body | 否 | `integer` | 保留天数，默认 `90`，范围 `1..3650` |
| `max_per_device` | Body | 否 | `integer` | 单设备最大版本数，默认 `30`，范围 `1..5000` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `max_days` | `integer` | 保存后的保留天数 |
| `max_per_device` | `integer` | 保存后的单设备最大版本数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/configs/retention" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"max_days": 180, "max_per_device": 60}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put("/api/configs/retention", json_body={'max_days': 180, 'max_per_device': 60})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "max_days": 180,
  "max_per_device": 60
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `automation` 写授权未激活 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 批量手动只读配置备份（`POST /api/configs/manual-backup`）

### 1. 接口描述
- **功能说明**：在仅依赖 `config_basic` 授权（不依赖 `automation` / `monitoring` / `pam`）的前提下，对指定或全部授权非服务器网络设备同步执行 SSH/Telnet 只读配置备份。
- **鉴权与权限**：要求角色至少为 `Operator`；校验 `config_basic` 实时许可证（`allow_automation=False`）；非管理员按 `asset:update` 范围校验目标设备。
- **限额与约束**：`device_ids` 最多 `200` 个（为空则备份全部授权非服务器设备）；`trigger` 仅允许 `manual` 或 `retry`；单次并发上限为 `min(BACKUP_CONCURRENCY, 10)`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/configs/manual-backup`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_ids` | Body | 否 | `string[]` | 目标设备 ID 列表（最多 `200` 条），默认 `[]`（表示全部授权非服务器设备） |
| `trigger` | Body | 否 | `string` | 触发标记，默认 `"manual"`，仅允许 `"manual"` 或 `"retry"`，最大长度 `32` |
| `collect_startup_config` | Body | 否 | `boolean` | 是否同时采集启动配置并比对未保存差异，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `run_id` | `string` | 生成的批次 ID（`run-...`） |
| `status` | `string` | 批次状态：`completed`、`partial` 或 `failed` |
| `total` | `integer` | 目标设备总数 |
| `success` | `integer` | 成功设备数 |
| `failed` | `integer` | 失败设备数 |
| `skipped` | `integer` | 跳过设备数 |
| `devices` | `object[]` | 每设备结果明细（`device_id`、`hostname`、`status`、`reason`、`detail`、`size`、`snapshot_id`、`startup_snapshot_id`、`raw_hash`、`normalized_hash`、`integrity_status`、`storage_status`） |
| `snapshots` | `object` | 以 `device_id` 为键的成功快照对象映射（非管理员 `content` 已脱敏） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/configs/manual-backup" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_ids": ["dev-sw-01"], "trigger": "manual", "collect_startup_config": true}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/configs/manual-backup",
    json_body={'device_ids': ['dev-sw-01'], 'trigger': 'manual', 'collect_startup_config': True},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "run_id": "run-7c8d9e0f1a2b",
  "status": "completed",
  "total": 1,
  "success": 1,
  "failed": 0,
  "skipped": 0,
  "devices": [
    {
      "device_id": "dev-sw-01",
      "hostname": "sh-core-sw01",
      "status": "success",
      "reason": "",
      "detail": "",
      "size": 14820,
      "snapshot_id": "snap-112233445566",
      "startup_snapshot_id": "snap-665544332211",
      "integrity_status": "verified",
      "storage_status": "READY"
    }
  ],
  "snapshots": {}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `config_basic` 授权未激活 |
| `404` | `Device not found` | 指定 `device_ids` 中存在不存在或越权的设备 |
| `422` | `Manual backup trigger must be manual or retry` | `trigger` 值不在允许集合内 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 单设备手动只读配置备份（`POST /api/configs/devices/{device_id}/backup`）

### 1. 接口描述
- **功能说明**：对单个已授权网络设备执行只读配置备份，直接返回该设备执行状态与新快照内容。
- **鉴权与权限**：要求角色至少为 `Operator`；校验 `config_basic` 实时许可证及目标设备协议是否允许只读接入（`allow_automation=False`）；非管理员校验 `asset:update` 范围。
- **限额与约束**：请求体可省略（缺省 `trigger="manual"`, `collect_startup_config=false`）；`trigger` 仅允许 `manual` 或 `retry`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/configs/devices/{device_id}/backup`
- **请求头**：`Content-Type: application/json`（传入请求体时）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |
| `trigger` | Body | 否 | `string` | 触发标记，默认 `"manual"`，仅允许 `"manual"` 或 `"retry"`，最大长度 `32` |
| `collect_startup_config` | Body | 否 | `boolean` | 是否同时采集启动配置，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `run_id` | `string` | 批次 ID |
| `device_id` | `string` | 设备 ID |
| `status` | `string` | 设备执行状态：`success`、`failed` 或 `skipped` |
| `reason` | `string` | 失败或跳过原因摘要 |
| `detail` | `string` | 失败或跳过详情 |
| `snapshot_id` | `string \| null` | 成功时返回的快照 ID |
| `snapshot` | `object \| null` | 成功时返回的快照完整负载（非管理员 `content` 脱敏） |
| `result` | `object` | 单设备执行结果对象（同批量接口 `devices` 元素） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/configs/devices/dev-sw-01/backup" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"trigger": "manual", "collect_startup_config": false}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/configs/devices/dev-sw-01/backup",
    json_body={'trigger': 'manual', 'collect_startup_config': False},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "run_id": "run-5a6b7c8d9e0f",
  "device_id": "dev-sw-01",
  "status": "success",
  "reason": "",
  "detail": "",
  "snapshot_id": "snap-223344556677",
  "snapshot": {
    "id": "snap-223344556677",
    "device_id": "dev-sw-01",
    "hostname": "sh-core-sw01",
    "redacted": true,
    "storage_status": "READY"
  },
  "result": {
    "device_id": "dev-sw-01",
    "hostname": "sh-core-sw01",
    "status": "success",
    "snapshot_id": "snap-223344556677"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `403` | `LICENSE_MODULE_DISABLED` | `config_basic` 授权未激活或无法核验 |
| `403` | `DEVICE_PROTOCOL_DENIED` | 当前设备接入协议不允许只读配置备份 |
| `404` | `Device not found` | 设备不存在或不在当前用户授权范围内 |
| `422` | `Manual backup trigger must be manual or retry` | `trigger` 值非法 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 手动备份批次失败设备重试（`POST /api/configs/manual-backup/{run_id}/retry-failed`）

### 1. 接口描述
- **功能说明**：在 `config_basic` 授权下，同步重试指定历史备份批次中失败或未知状态的非服务器设备（`trigger='retry'`）。
- **鉴权与权限**：要求角色至少为 `Operator`；校验 `config_basic` 实时许可证（`allow_automation=False`）；非管理员按 `asset:update` 范围过滤批次与设备。
- **限额与约束**：仅重试 `status` 为 `failed` 或非 `success`/`skipped` 的非服务器设备；无可重试设备时返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/configs/manual-backup/{run_id}/retry-failed`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | 原始备份批次 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应体**：结构与 `POST /api/configs/manual-backup` 完全一致（含 `run_id`、`status`、`total`、`success`、`failed`、`skipped`、`devices`、`snapshots`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/configs/manual-backup/run-7c8d9e0f1a2b/retry-failed" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/configs/manual-backup/run-7c8d9e0f1a2b/retry-failed")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "run_id": "run-retry001122",
  "status": "completed",
  "total": 1,
  "success": 1,
  "failed": 0,
  "skipped": 0,
  "devices": [
    {
      "device_id": "dev-sw-09",
      "hostname": "sh-acc-sw09",
      "status": "success",
      "snapshot_id": "snap-334455667788"
    }
  ],
  "snapshots": {}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `400` | `No failed or unknown devices to retry in this batch` | 批次下无失败或未知状态的非服务器设备 |
| `403` | `LICENSE_MODULE_DISABLED` | `config_basic` 授权未激活 |
| `404` | `Backup run not found` | 批次不存在或非管理员对批次下设备无编辑权限 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取配置备份策略列表（`GET /api/configs/backup-policies`）

### 1. 接口描述
- **功能说明**：分页查询配置备份策略列表（按 `priority`、`name` 升序排列）；首次查询会自动确保默认策略 `backup-policy-default` 存在。
- **鉴权与权限**：要求角色至少为 `Viewer`。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/backup-policies`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `search` | Query | 否 | `string` | 按策略名称或描述模糊搜索，默认 `""` |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 分页数据：`items`（`object[]` 策略列表）、`total`（`integer`）、`page`（`integer`）、`page_size`（`integer`） |

策略对象主要字段：`id`、`name`、`description`、`enabled`（`boolean`）、`cron_expr`、`timezone`、`priority`（`integer`）、`scope`（`object`，含 `site_ids`/`roles`/`platforms`/`vendors`/`device_ids`/`exclude_device_ids` 与 `tag_expression: object \| null`）、`config_types`（`string[]`）、`change_only`（`boolean`）、`retention_days`（`integer`）、`max_versions_per_device`（`integer`）、`concurrency`（`integer`）、`retry_count`（`integer`）、`timeout_seconds`（`integer`）、`collect_startup_config`（`boolean`）、`created_by`、`updated_by`、`created_at`、`updated_at`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/backup-policies?page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/backup-policies", params={'page': '1', 'page_size': '20'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": "backup-policy-default",
        "name": "默认全网备份",
        "description": "由原全局备份计划自动迁移，可继续通过兼容设置维护。",
        "enabled": true,
        "cron_expr": "0 2 * * *",
        "timezone": "Asia/Shanghai",
        "priority": 100,
        "scope": {
          "site_ids": [],
          "roles": [],
          "platforms": [],
          "vendors": [],
          "device_ids": [],
          "exclude_device_ids": [],
          "tag_expression": null
        },
        "config_types": ["running"],
        "change_only": true,
        "retention_days": 90,
        "max_versions_per_device": 30,
        "concurrency": 10,
        "retry_count": 1,
        "timeout_seconds": 30,
        "collect_startup_config": false
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 20
  }
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 预览未保存备份策略的匹配设备（`POST /api/configs/backup-policies/preview`）

### 1. 接口描述
- **功能说明**：根据提交的策略草稿载荷（不落库）计算 `scope` 命中的设备清单及在线/离线数量统计。
- **鉴权与权限**：要求角色至少为 `Viewer`。
- **限额与约束**：仅匹配 `config_backup_enabled` 不为 `0` 的设备；`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/configs/backup-policies/preview`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `search` | Query | 否 | `string` | 对匹配结果按主机名、IP 或平台二次模糊筛选 |
| `name` | Body | 是 | `string` | 策略名称，长度 `1..120` |
| `description` | Body | 否 | `string` | 策略描述，默认 `""`，最大长度 `500` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |
| `cron_expr` | Body | 否 | `string` | 合法 Cron 表达式，默认 `"0 2 * * *"` |
| `timezone` | Body | 否 | `string` | 合法 IANA 时区，默认 `"Asia/Shanghai"` |
| `priority` | Body | 否 | `integer` | 优先级，默认 `100`，范围 `1..1000` |
| `scope` | Body | 否 | `object` | 范围筛选：`site_ids`、`roles`、`platforms`、`vendors`、`device_ids`、`exclude_device_ids`（均为 `string[]`）、`tag_expression`（`object \| null`） |
| `config_types` | Body | 否 | `string[]` | 仅支持 `"running"` 与 `"startup"`，默认 `["running"]` |
| `change_only` | Body | 否 | `boolean` | 仅在标准化配置变化时保存新版本，默认 `true` |
| `retention_days` | Body | 否 | `integer` | 保留天数，默认 `90`，范围 `1..3650` |
| `max_versions_per_device` | Body | 否 | `integer` | 单设备最大版本数，默认 `30`，范围 `1..5000` |
| `concurrency` | Body | 否 | `integer` | 并发度，默认 `10`，范围 `1..50` |
| `retry_count` | Body | 否 | `integer` | 重试次数，默认 `1`，范围 `0..5` |
| `timeout_seconds` | Body | 否 | `integer` | 超时秒数，默认 `30`，范围 `5..300` |
| `collect_startup_config` | Body | 否 | `boolean` | 是否额外采集启动配置，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 预览结果：`items`（`object[]`）、`total`（`integer`）、`online`（`integer`）、`offline`（`integer`）、`page`（`integer`）、`page_size`（`integer`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/configs/backup-policies/preview?page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "核心交换机策略草稿",
    "scope": { "roles": ["core"], "vendors": ["h3c"] }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/configs/backup-policies/preview",
    params={'page': '1', 'page_size': '20'},
    json_body={'name': '核心交换机策略草稿', 'scope': {'roles': ['core'], 'vendors': ['h3c']}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": "dev-sw-01",
        "hostname": "sh-core-sw01",
        "ip_address": "198.51.100.11",
        "platform": "h3c_comware",
        "vendor": "H3C",
        "role": "core",
        "site": "SH-DC1",
        "site_id": "site-sh-01",
        "status": "online",
        "config_backup_enabled": 1
      }
    ],
    "total": 1,
    "online": 1,
    "offline": 0,
    "page": 1,
    "page_size": 20
  }
}
```

### 6. 业务错误码
无特有业务错误码；Cron / 时区 / `config_types` 校验失败返回 `422`，其余参见 [error-codes.md](../../error-codes.md)。

---

## 创建配置备份策略（`POST /api/configs/backup-policies`）

### 1. 接口描述
- **功能说明**：创建新的配置备份策略，记录 `CONFIG_BACKUP_POLICY_CREATE` 审计事件并刷新 APScheduler 调度任务。
- **鉴权与权限**：要求角色至少为 `Operator`。
- **限额与约束**：策略名称全局唯一；`cron_expr`、`timezone`、`config_types` 均须通过模型校验。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/configs/backup-policies`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数
请求体字段与 `POST /api/configs/backup-policies/preview` 中的 `BackupPolicyPayload` 完全一致（必填 `name`，其余字段具默认值）。

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 策略名称，长度 `1..120`，全局唯一 |
| `description` | Body | 否 | `string` | 描述，最大长度 `500` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |
| `cron_expr` | Body | 否 | `string` | Cron 表达式，默认 `"0 2 * * *"` |
| `timezone` | Body | 否 | `string` | IANA 时区，默认 `"Asia/Shanghai"` |
| `priority` | Body | 否 | `integer` | 优先级，默认 `100`，范围 `1..1000` |
| `scope` | Body | 否 | `object` | 范围筛选对象 |
| `config_types` | Body | 否 | `string[]` | 仅支持 `running` / `startup`，默认 `["running"]` |
| `change_only` | Body | 否 | `boolean` | 仅变更保存，默认 `true` |
| `retention_days` | Body | 否 | `integer` | 保留天数，默认 `90`，范围 `1..3650` |
| `max_versions_per_device` | Body | 否 | `integer` | 单设备最大版本数，默认 `30`，范围 `1..5000` |
| `concurrency` | Body | 否 | `integer` | 并发数，默认 `10`，范围 `1..50` |
| `retry_count` | Body | 否 | `integer` | 重试次数，默认 `1`，范围 `0..5` |
| `timeout_seconds` | Body | 否 | `integer` | 超时秒数，默认 `30`，范围 `5..300` |
| `collect_startup_config` | Body | 否 | `boolean` | 是否同时采集启动配置，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 新建的策略完整对象（含生成的 `id`、`created_by`、`created_at`、`updated_at`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/configs/backup-policies" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "核心网络每日双配备份",
    "cron_expr": "0 1 * * *",
    "timezone": "Asia/Shanghai",
    "config_types": ["running", "startup"],
    "collect_startup_config": true,
    "scope": { "roles": ["core"] }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/configs/backup-policies",
    json_body={'name': '核心网络每日双配备份',
     'cron_expr': '0 1 * * *',
     'timezone': 'Asia/Shanghai',
     'config_types': ['running', 'startup'],
     'collect_startup_config': True,
     'scope': {'roles': ['core']}},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "backup-policy-a1b2c3d4e5f60708",
    "name": "核心网络每日双配备份",
    "enabled": true,
    "cron_expr": "0 1 * * *",
    "timezone": "Asia/Shanghai",
    "priority": 100,
    "config_types": ["running", "startup"],
    "collect_startup_config": true
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `409` | `备份策略名称已存在` | 触发唯一约束冲突 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取单个配置备份策略详情（`GET /api/configs/backup-policies/{policy_id}`）

### 1. 接口描述
- **功能说明**：按策略 ID 获取单个配置备份策略详情。
- **鉴权与权限**：要求角色至少为 `Viewer`。
- **限额与约束**：响应自动剥离历史 TFTP 字段。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/backup-policies/{policy_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `policy_id` | Path | 是 | `string` | 备份策略 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 策略详情对象（字段同列表接口 `data.items` 元素） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/backup-policies/backup-policy-default" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/configs/backup-policies/backup-policy-default")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "backup-policy-default",
    "name": "默认全网备份",
    "enabled": true,
    "cron_expr": "0 2 * * *",
    "timezone": "Asia/Shanghai",
    "priority": 100,
    "config_types": ["running"],
    "change_only": true
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Backup policy not found` | 策略不存在 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 预览已保存备份策略的匹配设备（`GET /api/configs/backup-policies/{policy_id}/preview`）

### 1. 接口描述
- **功能说明**：分页预览指定已保存备份策略当前命中的设备清单及在线/离线统计。
- **鉴权与权限**：要求角色至少为 `Viewer`。
- **限额与约束**：`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/configs/backup-policies/{policy_id}/preview`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `policy_id` | Path | 是 | `string` | 备份策略 ID |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，最小 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `search` | Query | 否 | `string` | 按主机名、IP 或平台模糊筛选 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 预览结果：`items`（`object[]`）、`total`（`integer`）、`online`（`integer`）、`offline`（`integer`）、`page`（`integer`）、`page_size`（`integer`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/configs/backup-policies/backup-policy-default/preview?page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/configs/backup-policies/backup-policy-default/preview",
    params={'page': '1', 'page_size': '20'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "items": [],
    "total": 12,
    "online": 11,
    "offline": 1,
    "page": 1,
    "page_size": 20
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Backup policy not found` | 策略不存在 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新配置备份策略（`PUT /api/configs/backup-policies/{policy_id}`）

### 1. 接口描述
- **功能说明**：全量更新指定备份策略配置，记录 `CONFIG_BACKUP_POLICY_UPDATE` 审计事件并刷新调度器。
- **鉴权与权限**：要求角色至少为 `Operator`。
- **限额与约束**：请求体复用 `BackupPolicyPayload` 完整校验规则（`name` 必传）。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/configs/backup-policies/{policy_id}`
- **请求头**：`Content-Type: application/json`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `policy_id` | Path | 是 | `string` | 备份策略 ID |
| `name` | Body | 是 | `string` | 策略名称，长度 `1..120` |
| `description` | Body | 否 | `string` | 描述，最大长度 `500` |
| `enabled` | Body | 否 | `boolean` | 是否启用，默认 `true` |
| `cron_expr` | Body | 否 | `string` | Cron 表达式，默认 `"0 2 * * *"` |
| `timezone` | Body | 否 | `string` | IANA 时区，默认 `"Asia/Shanghai"` |
| `priority` | Body | 否 | `integer` | 优先级，范围 `1..1000` |
| `scope` | Body | 否 | `object` | 范围筛选对象 |
| `config_types` | Body | 否 | `string[]` | 仅支持 `running` / `startup` |
| `change_only` | Body | 否 | `boolean` | 仅变更保存 |
| `retention_days` | Body | 否 | `integer` | 保留天数，范围 `1..3650` |
| `max_versions_per_device` | Body | 否 | `integer` | 单设备最大版本数，范围 `1..5000` |
| `concurrency` | Body | 否 | `integer` | 并发数，范围 `1..50` |
| `retry_count` | Body | 否 | `integer` | 重试次数，范围 `0..5` |
| `timeout_seconds` | Body | 否 | `integer` | 超时秒数，范围 `5..300` |
| `collect_startup_config` | Body | 否 | `boolean` | 是否额外采集启动配置 |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 更新后的策略完整对象 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/configs/backup-policies/backup-policy-a1b2c3d4e5f60708" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "核心网络每日双配备份",
    "enabled": false,
    "cron_expr": "0 1 * * *"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/configs/backup-policies/backup-policy-a1b2c3d4e5f60708",
    json_body={'name': '核心网络每日双配备份', 'enabled': False, 'cron_expr': '0 1 * * *'},
)
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "backup-policy-a1b2c3d4e5f60708",
    "name": "核心网络每日双配备份",
    "enabled": false,
    "cron_expr": "0 1 * * *"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Backup policy not found` | 策略不存在 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除配置备份策略（`DELETE /api/configs/backup-policies/{policy_id}`）

### 1. 接口描述
- **功能说明**：删除指定配置备份策略，记录 `CONFIG_BACKUP_POLICY_DELETE` 审计事件并刷新调度器；默认策略禁止删除。
- **鉴权与权限**：要求角色至少为 `Administrator`。
- **限额与约束**：`policy_id` 为 `backup-policy-default` 时返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/configs/backup-policies/{policy_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `policy_id` | Path | 是 | `string` | 备份策略 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/configs/backup-policies/backup-policy-a1b2c3d4e5f60708" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/configs/backup-policies/backup-policy-a1b2c3d4e5f60708")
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
| `404` | `Backup policy not found` | 策略不存在 |
| `409` | `默认备份策略不能删除，可以停用` | 尝试删除 `backup-policy-default` |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 立即执行指定配置备份策略（`POST /api/configs/backup-policies/{policy_id}/run`）

### 1. 接口描述
- **功能说明**：异步触发指定备份策略立即执行一次，返回任务 `run_id` 供通过 `/api/configs/run-now/{run_id}/progress` 或 `/api/configs/backup-runs/{run_id}` 追踪。
- **鉴权与权限**：要求角色至少为 `Operator`。
- **限额与约束**：后台任务内部会再次校验 `automation` 实时授权，若未激活则直接标记 `paused`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/configs/backup-policies/{policy_id}/run`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `policy_id` | Path | 是 | `string` | 备份策略 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 触发结果：`run_id`（`string`）、`status`（固定 `"started"`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/configs/backup-policies/backup-policy-default/run" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/configs/backup-policies/backup-policy-default/run")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "run_id": "1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d",
    "status": "started"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / detail | 说明 |
|---|---|---|
| `404` | `Backup policy not found` | 策略不存在 |

其余公共错误码参见 [error-codes.md](../../error-codes.md)。
