# 数据结构（Data Types）

本文件集中定义 Nexora Open Platform API v1 的全部请求与响应数据结构、枚举值及字段约束。各接口文档通过锚点引用此处的类型定义，不重复展开。

> **通用约定**：所有带 `extra="forbid"` 的请求体拒绝未知字段；时间字段为 ISO-8601 UTC 字符串；标注为 **可空（Nullable）** 的字段在 `PATCH` 中传 `null` 表示清空。

---

## 1. 通用结构

### `ErrorEnvelope`
统一错误响应外壳。

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `code` | `string` | 是 | 稳定错误码，见 [error-codes.md](./error-codes.md) |
| `message` | `string` | 是 | 脱敏后的错误描述 |
| `request_id` | `string` | 是 | 全链路请求 ID |
| `details` | [`ErrorDetailItem`](#errordetailitem)[] | 是 | 字段/子项明细数组，默认 `[]` |

### `ErrorDetailItem`

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `field` | `string \| null` | 否 | 关联字段名或请求头名 |
| `code` | `string` | 是 | 明细错误码 |
| `message` | `string` | 是 | 明细说明 |

### `CursorPage<T>`
游标分页响应包装器。

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `items` | `T[]` | 是 | 当前页记录列表 |
| `has_more` | `boolean` | 是 | 是否存在下一页 |
| `next_cursor` | `string \| null` | 否 | 下一页游标（仅 `has_more=true` 时非空） |

---

## 2. 身份与基础主数据结构

### `MeResponse`

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `client_id` | `string` | 是 | 客户端内部 ID |
| `public_id` | `string` | 是 | 客户端公开 ID |
| `name` | `string` | 是 | 客户端名称 |
| `tenant_id` | `string` | 是 | 所属租户 ID |
| `source_code` | `string` | 是 | 外部来源编码（用于隔离 `external_id` 映射命名空间） |
| `scopes` | `string[]` | 是 | 已授予的 Scope 列表（已排序） |
| `allowed_site_ids` | `string[]` | 是 | 授权站点 ID 白名单；空数组表示不限站点 |
| `writable_fields` | `string[]` | 是 | 允许写入的资产字段白名单 |
| `rate_limit_rpm` | `integer` | 是 | 每分钟请求配额（默认 `120`） |
| `max_active_jobs` | `integer` | 是 | 并发活跃导入作业配额（默认 `2`） |
| `expires_at` | `string \| null` | 否 | API Key 过期时间（ISO-8601 UTC），`null` 表示永不过期 |

### `SiteSummary`

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `id` | `string` | 是 | 站点 ID |
| `public_id` | `string` | 是 | 站点公开稳定 ID |
| `version` | `integer` | 是 | 版本号（默认 `1`） |
| `site_code` | `string` | 是 | 站点编码 |
| `site_name` | `string` | 是 | 站点名称 |
| `country` | `string` | 是 | 国家/地区 |
| `state_province` | `string` | 是 | 省/州 |
| `city` | `string` | 是 | 城市 |
| `district` | `string` | 是 | 区/县 |
| `timezone` | `string` | 是 | 时区（默认 `Asia/Shanghai`） |
| `address` | `string` | 是 | 详细地址 |
| `status` | `string` | 是 | 状态（默认 `active`） |
| `external_id` | `string \| null` | 否 | 当前客户端 `source_code` 对应的外部映射 ID |
| `created_at` | `string` | 是 | 创建时间 |
| `updated_at` | `string` | 是 | 更新时间 |

### `RackSummary`

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `id` | `string` | 是 | 机柜 ID |
| `public_id` | `string` | 是 | 机柜公开稳定 ID |
| `version` | `integer` | 是 | 版本号（默认 `1`） |
| `site_id` | `string` | 是 | 所属站点 ID |
| `rack_code` | `string` | 是 | 机柜编码 |
| `rack_name` | `string` | 是 | 机柜名称 |
| `floor` | `string` | 是 | 楼层 |
| `room` | `string` | 是 | 机房/房间 |
| `row` | `string` | 是 | 列/排 |
| `total_u` | `integer` | 是 | 总 U 数（默认 `42`，允许范围 `1..60`） |
| `used_u` | `integer` | 是 | 已用 U 数 |
| `available_u` | `integer` | 是 | 可用 U 数 |
| `status` | `string` | 是 | 状态（默认 `active`） |
| `description` | `string` | 是 | 备注说明 |
| `external_id` | `string \| null` | 否 | 当前客户端 `source_code` 对应的外部映射 ID |
| `created_at` | `string` | 是 | 创建时间 |
| `updated_at` | `string` | 是 | 更新时间 |

### `TagSummary`

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `id` | `string` | 是 | 标签 ID |
| `category` | `string` | 是 | 标签分类 |
| `code` | `string` | 是 | 标签编码 |
| `label` | `string` | 是 | 英文/主展示名 |
| `label_zh` | `string` | 是 | 中文展示名 |
| `color` | `string` | 是 | 标签颜色 |
| `description` | `string` | 是 | 说明 |
| `source_type` | `string` | 是 | 来源类型（默认 `manual`；系统标签不可手工绑定） |
| `is_active` | `boolean` | 是 | 是否启用（默认 `true`） |
| `created_at` | `string` | 是 | 创建时间 |
| `updated_at` | `string` | 是 | 更新时间 |

### `VendorSummary`

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `code` | `string` | 是 | 标准厂商编码 |
| `name` | `string` | 是 | 厂商名称 |

### `PlatformSummary`

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `platform_code` | `string` | 是 | 平台编码 |
| `name_en` | `string` | 是 | 英文名称 |
| `name_zh` | `string` | 是 | 中文名称 |
| `vendor` | `string` | 是 | 所属厂商 |
| `connection_driver` | `string` | 是 | 连接驱动标识 |
| `status` | `string` | 是 | 状态（默认 `ACTIVE`） |

### `AssetTypeSummary`

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `code` | `string` | 是 | 资产类型编码 |
| `name` | `string` | 是 | 类型名称 |
| `description` | `string` | 是 | 类型说明 |

### `CredentialSummary`
> **安全约束**：严格脱敏摘要，**永不包含**密码、私钥、SNMP Community 或认证/加密口令。

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `id` | `string` | 是 | 凭据 ID（可用于资产绑定） |
| `name` | `string` | 是 | 凭据名称 |
| `protocol` | `string` | 是 | 协议类型（如 `ssh`、`snmp` 等） |
| `account_role` | `string` | 是 | 账号角色（默认 `unbound`） |
| `created_at` | `string` | 是 | 创建时间 |

---

## 3. 物理资产数据结构

### `AssetSummary`
`GET /api/v1/assets` 列表项结构。

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `id` | `string` | 是 | 内部资产 ID |
| `public_id` | `string` | 是 | 公开稳定 ID（推荐作为跨系统唯一锚点） |
| `version` | `integer` | 是 | 乐观锁版本号（默认 `1`） |
| `asset_type` | `string` | 是 | 资产类型，见 [资产枚举字典](#5-枚举与字段策略字典) |
| `asset_tag` | `string` | 是 | 资产标签号 |
| `serial_number` | `string` | 是 | 设备序列号（SN） |
| `vendor` | `string` | 是 | 厂商 |
| `model` | `string` | 是 | 型号 |
| `hostname` | `string` | 是 | 主机名 |
| `management_ip` | `string` | 是 | 管理 IP |
| `business_ip` | `string` | 是 | 业务 IP |
| `site_id` | `string` | 是 | 站点 ID |
| `site_name` | `string` | 是 | 站点名称 |
| `rack_id` | `string \| null` | 否 | 机柜 ID |
| `rack` | `string` | 是 | 机柜名称/编码 |
| `rack_position` | `string \| null` | 否 | 机柜起始 U 位（如 `U10` 或 `10`） |
| `u_height` | `integer` | 是 | 占用 U 高（默认 `1`） |
| `device_role` | `string` | 是 | 设备角色（如核心交换机、汇聚交换机） |
| `platform` | `string` | 是 | 平台编码 |
| `status` | `string` | 是 | 运行状态，见 [资产枚举字典](#5-枚举与字段策略字典) |
| `lifecycle_status` | `string` | 是 | 生命周期状态，见 [资产枚举字典](#5-枚举与字段策略字典) |
| `department` | `string` | 是 | 归属部门 |
| `notes` | `string` | 是 | 备注 |
| `external_id` | `string \| null` | 否 | 当前客户端 `source_code` 映射的外部 ID |
| `created_at` | `string` | 是 | 创建时间 |
| `updated_at` | `string` | 是 | 更新时间 |

### `AssetDetail`
继承 [`AssetSummary`](#assetsummary) 全部字段，额外包含以下扩展字段（`GET /api/v1/assets/{asset_id}` 及单资产写响应返回）：

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `vlan` | `string` | 是 | 所属 VLAN |
| `uplink_switch` | `string` | 是 | 上联交换机 |
| `uplink_port` | `string` | 是 | 上联端口 |
| `purchase_date` | `string` | 是 | 采购日期 |
| `warranty_expiry` | `string` | 是 | 维保到期日 |
| `connection_method` | `string` | 是 | 连接方式 |
| `management_port` | `integer \| null` | 否 | 管理端口（如 SSH 22） |
| `snmp_port` | `integer \| null` | 否 | SNMP 端口（如 161） |
| `device_category` | `string` | 是 | 设备分类 |
| `function` | `string` | 是 | 功能定位 |
| `zone` | `string` | 是 | 安全域/区域 |
| `power_watts` | `integer` | 是 | 额定功耗（瓦，默认 `0`） |
| `is_managed` | `boolean` | 是 | 是否已纳管（系统只读） |
| `credential_id` | `string` | 是 | 绑定的普通登录凭据 ID |
| `admin_credential_id` | `string` | 是 | 绑定的特权登录凭据 ID |
| `snmp_credential_id` | `string` | 是 | 绑定的 SNMP 凭据 ID（仅 ID，无明文密码） |
| `tags` | `string[]` | 是 | 关联标签列表 |

### `AssetWritePayloadBase`
单资产创建与 Upsert 共用的可写字段集合（`extra="forbid"`，均可选，创建时至少提供 `hostname`、`management_ip`、`asset_tag` 之一）：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `asset_type` | `string \| null` | 资产类型（单资产允许值见第 5 节） |
| `asset_tag` | `string \| null` | 资产标签号（Nullable） |
| `serial_number` | `string \| null` | 序列号（Nullable） |
| `vendor` | `string \| null` | 厂商（Nullable） |
| `model` | `string \| null` | 型号（Nullable） |
| `hostname` | `string \| null` | 主机名 |
| `management_ip` | `string \| null` | 管理 IPv4/IPv6 |
| `business_ip` | `string \| null` | 业务 IPv4/IPv6（Nullable） |
| `site_id` | `string \| null` | 站点 ID |
| `site_name` | `string \| null` | 站点名称（重名时须改传 `site_id`） |
| `rack_id` | `string \| null` | 机柜 ID（Nullable，需 `dcim` 许可） |
| `rack` | `string \| null` | 机柜名称/编码（Nullable，需 `dcim` 许可） |
| `rack_position` | `string \| null` | 起始 U 位，如 `U10` 或 `10`（Nullable，需 `dcim` 许可） |
| `u_height` | `integer \| null` | 占用 U 高（默认 `1`） |
| `device_role` | `string \| null` | 设备角色（Nullable） |
| `platform` | `string \| null` | 平台编码（Nullable） |
| `status` | `string \| null` | 运行状态 |
| `lifecycle_status` | `string \| null` | 生命周期状态 |
| `department` | `string \| null` | 归属部门（Nullable） |
| `notes` | `string \| null` | 备注（Nullable） |
| `vlan` | `string \| null` | VLAN（Nullable） |
| `uplink_switch` | `string \| null` | 上联交换机（Nullable） |
| `uplink_port` | `string \| null` | 上联端口（Nullable） |
| `purchase_date` | `string \| null` | 采购日期（Nullable） |
| `warranty_expiry` | `string \| null` | 维保到期日（Nullable） |
| `connection_method` | `string \| null` | 连接方式（Nullable） |
| `management_port` | `integer \| null` | 管理端口（Nullable） |
| `snmp_port` | `integer \| null` | SNMP 端口（Nullable，需设备访问许可） |
| `device_category` | `string \| null` | 设备分类（Nullable） |
| `function` | `string \| null` | 功能定位（Nullable） |
| `zone` | `string \| null` | 安全域（Nullable） |
| `power_watts` | `integer \| null` | 功耗（瓦） |
| `credential_id` | `string \| null` | 普通凭据 ID（Nullable，需 `credentials:bind` 与设备访问许可） |
| `admin_credential_id` | `string \| null` | 特权凭据 ID（Nullable，需 `credentials:bind` 与设备访问许可） |
| `snmp_credential_id` | `string \| null` | SNMP 凭据 ID（Nullable，需 `credentials:bind` 与设备访问许可） |
| `snmp_credential_name` | `string \| null` | SNMP 凭据名称别名（Nullable，需 `credentials:bind` 与设备访问许可） |
| `tags` | `string[] \| null` | 标签列表 |
| `tag_names` | `string[] \| null` | 标签名列表别名 |

### `AssetCreateRequest`
继承 [`AssetWritePayloadBase`](#assetwritepayloadbase)，附加控制字段：

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `external_id` | `string \| null` | 否 | 外部系统主键（最大 256 字符）；若已存在将返回 `409 ASSET_IDENTITY_CONFLICT` |
| `source_updated_at` | `string \| null` | 否 | 来源侧更新时间（最大 64 字符） |
| `auto_create_tags` | `boolean` | 否 | 是否自动创建不存在的标签（默认 `false`，为 `true` 需 `tags:create` Scope） |

### `AssetUpsertRequest`
继承 [`AssetWritePayloadBase`](#assetwritepayloadbase)，附加控制字段：

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `external_id` | `string` | 是 | 外部系统主键（`1..256` 字符） |
| `on_conflict` | `string` | 否 | 已绑定时的冲突策略：`update`（默认）或 `skip` |
| `source_updated_at` | `string \| null` | 否 | 来源侧更新时间（最大 64 字符） |
| `auto_create_tags` | `boolean` | 否 | 是否自动创建不存在的标签（默认 `false`，为 `true` 需 `tags:create` Scope） |

### `AssetWriteResponse`

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `action` | `string` | 是 | 实际执行动作：`create` / `update` / `unchanged` / `skip` |
| `asset` | [`AssetDetail`](#assetdetail) | 是 | 写入后的完整资产详情 |
| `changes` | `object` | 是 | 变更字段字典（`{field: {"old": ..., "new": ...}}`），默认 `{}` |

---

## 4. 异步批处理与导入作业数据结构

### `BatchUpsertRequest`
用于站点、机柜、标签批量同步（`extra="forbid"`）。

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `dry_run` | `boolean` | 否 | 干跑预检开关（默认 `false`）；为 `true` 时不落库但完整输出校验/冲突明细 |
| `on_conflict` | `string` | 否 | 冲突策略：`update`（默认）或 `skip` |
| `items` | `object[]` | 是 | 批量条目数组，长度 **`1..200`**；允许字段见第 5.3 节 |

### `AssetBatchUpsertRequest`
继承 [`BatchUpsertRequest`](#batchupsertrequest)，附加资产特有控制字段：

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `enrollment_mode` | `string` | 否 | 纳管模式：`inventory_only`（默认）、`identify`（需 `identify:trigger`）、`monitor`（需 `identify:trigger` + `monitor:enroll`） |
| `auto_create_tags` | `boolean` | 否 | 是否自动创建不存在的标签（默认 `false`，为 `true` 需 `tags:create`） |

### `BatchJobAcceptedResponse`

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `batch_id` | `string` | 是 | 导入作业唯一 ID |
| `attempt` | `integer` | 是 | 当前执行尝试次数（首次为 `1`，每次 `/retry` 递增） |
| `status` | `string` | 是 | 受理后初始状态，通常为 `queued` |
| `dry_run` | `boolean` | 是 | 是否为干跑作业 |
| `status_url` | `string` | 是 | 作业状态查询相对路径（`/api/v1/import-jobs/{batch_id}`） |
| `created_at` | `string` | 是 | 作业创建时间（ISO-8601 UTC） |

### `ImportJobSummaryCounts`

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `total` | `integer` | 是 | 总条目数 |
| `created` | `integer` | 是 | 新建条目数 |
| `updated` | `integer` | 是 | 更新条目数 |
| `unchanged` | `integer` | 是 | 无变化条目数 |
| `skipped` | `integer` | 是 | 跳过条目数 |
| `conflicts` | `integer` | 是 | 冲突条目数 |
| `invalid` | `integer` | 是 | 校验不合法条目数 |
| `failed` | `integer` | 是 | 失败条目数（含阶段失败） |

### `ImportJobDetailResponse`

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `batch_id` | `string` | 是 | 作业 ID |
| `attempt` | `integer` | 是 | 当前尝试次数 |
| `resource_type` | `string` | 是 | 资源类型：`site`、`rack`、`tag`、`asset` |
| `dry_run` | `boolean` | 是 | 是否干跑 |
| `status` | `string` | 是 | 作业状态：`queued`、`running`、`completed`、`partial_failed`、`failed` |
| `created_at` | `string \| null` | 否 | 创建时间 |
| `started_at` | `string \| null` | 否 | 开始执行时间 |
| `finished_at` | `string \| null` | 否 | 结束时间 |
| `summary` | [`ImportJobSummaryCounts`](#importjobsummarycounts) | 是 | 统计汇总 |
| `items_url` | `string` | 是 | 逐行明细查询相对路径（`/api/v1/import-jobs/{batch_id}/items`） |

### `ImportJobItemResponse`

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `row` | `integer` | 是 | 调用方传入的行号（未传时默认为 `row_index + 1`） |
| `row_index` | `integer` | 是 | 0 起始批内序号 |
| `external_id` | `string` | 是 | 该行外部主键 |
| `action` | `string \| null` | 否 | 执行结果：`create`、`update`、`unchanged`、`skip`、`conflict`、`invalid`、`failed` |
| `resource_public_id` | `string \| null` | 否 | 对应资源 `public_id` |
| `asset_id` | `string \| null` | 否 | 仅 `resource_type="asset"` 时返回（等同于 `resource_public_id`） |
| `field` | `string \| null` | 否 | 出错或冲突字段名 |
| `code` | `string \| null` | 否 | 行级错误码（见 [error-codes.md](./error-codes.md#4-批处理逐行明细错误码importjobitemresponsecode)） |
| `message` | `string \| null` | 否 | 行级错误/冲突说明 |
| `changes` | `object` | 是 | 变更字段记录 |
| `stage_inventory` | `string` | 是 | 资产入库阶段状态：`pending` / `succeeded` / `skipped` / `failed` |
| `stage_identify` | `string` | 是 | 设备识别阶段状态：`pending` / `succeeded` / `skipped` / `failed` |
| `stage_monitor` | `string` | 是 | 监控纳管阶段状态：`pending` / `succeeded` / `skipped` / `failed` |
| `retryable` | `boolean` | 是 | 该行是否可通过 `POST /import-jobs/{batch_id}/retry` 重试 |

### `ImportJobItemsPageResponse`

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `batch_id` | `string` | 是 | 作业 ID |
| `attempt` | `integer` | 是 | 当前尝试次数 |
| `dry_run` | `boolean` | 是 | 是否干跑 |
| `items` | [`ImportJobItemResponse`](#importjobitemresponse)[] | 是 | 当前页逐行明细 |
| `has_more` | `boolean` | 是 | 是否存在下一页 |
| `next_cursor` | `string \| null` | 否 | 下一页游标 |

---

## 5. 枚举与字段策略字典

### 5.1 物理资产枚举值
- **`asset_type`**：
  - 单资产接口（`POST /assets`、`/assets/upsert`、`PATCH /assets/{asset_id}`）：`network_device`、`server`、`storage`、`security`、`power`、`optical`、`dumb_device`、`other`
  - 批量接口（`POST /assets/batch-upsert`）：`network_device`、`server`、`storage`、`security`、`power`、`optical`、`other`（当前批处理暂不含 `dumb_device`）
- **`status`**：`active`、`inactive`、`maintenance`、`decommissioned`、`planned`
- **`lifecycle_status`**：`staging`、`production`、`maintenance`、`decommissioned`、`retired`、`planned`

### 5.2 资产字段修改策略（单资产写与 `PATCH`）
- **标识字段（冲突检测依据）**：`management_ip`、`hostname`、`asset_tag`、`serial_number`
- **默认受保护字段（更新存量资产时须在客户端 `writable_fields` 显式授权）**：`asset_type`、`asset_tag`、`vendor`、`model`、`hostname`、`management_ip`、`u_height`
- **可空字段（`PATCH` 允许传 `null` 清空）**：`asset_tag`、`serial_number`、`vendor`、`model`、`business_ip`、`rack_id`、`rack`、`rack_position`、`device_role`、`platform`、`department`、`notes`、`vlan`、`uplink_switch`、`uplink_port`、`purchase_date`、`warranty_expiry`、`connection_method`、`management_port`、`snmp_port`、`device_category`、`function`、`zone`、`credential_id`、`admin_credential_id`、`snmp_credential_id`、`snmp_credential_name`

### 5.3 批处理各资源允许字段白名单（超出返回行级 `FIELD_NOT_ALLOWED`）
- **站点（`site`）**：`row`、`external_id`（必选）、`site_code`、`site_name`、`country`、`state_province`、`city`、`district`、`timezone`、`address`、`status`
- **机柜（`rack`）**：`row`、`external_id`（必选）、`site_id`、`site_public_id`、`site_external_id`、`site_code`、`site_name`、`rack_code`、`rack_name`、`floor`、`room`、`row_name`、`rack_row`、`total_u`（`1..60`）、`status`、`description`
- **标签（`tag`）**：`row`、`external_id`、`category`、`code`、`label`、`label_zh`、`color`、`description`、`is_active`
- **资产（`asset`）**：`row`、`external_id`（必选）、`asset_type`、`hostname`、`management_ip`、`business_ip`、`asset_tag`、`serial_number`、`vendor`、`model`、`platform`、`device_role`、`site_id`、`site_public_id`、`site_external_id`、`site_code`、`site_name`、`rack_id`、`rack_public_id`、`rack_external_id`、`rack_code`、`rack_name`、`rack_position`、`start_u`、`planned_start_u`、`u_height`（`1..60`）、`status`、`lifecycle_status`、`department`、`notes`、`vlan`、`uplink_switch`、`uplink_port`、`snmp_credential_id`、`snmp_credential_name`、`credential_id`、`tag_names`、`expected_version`

---

## 6. 管理面数据结构（`/api/open-api/*`）

以下结构用于管理员操作客户端、密钥、审计日志、外部映射及导入作业排查（详见 [client-management.md](./endpoints/client-management.md)）。

### `OpenAPIClientCreateRequest`
创建开放平台 API 客户端请求体（`extra="forbid"`）。

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `name` | `string` | 是 | 客户端展示名称（`1..128` 字符） |
| `tenant_id` | `string` | 否 | 租户 ID（默认 `"tenant-default"`，`1..128` 字符） |
| `source_code` | `string` | 是 | 外部来源编码（`1..64` 字符，正则 `^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$`） |
| `scopes` | `string[]` | 否 | 授权 Scope 列表（默认 `["assets:read", "master_data:read"]`；自动去重排序，非法值报 `422`） |
| `allowed_site_ids` | `string[]` | 否 | 授权站点 ID 白名单（默认 `[]`，空数组表示不限站点） |
| `writable_fields` | `string[]` | 否 | 可写资产字段白名单（默认 `[]`） |
| `rate_limit_rpm` | `integer` | 否 | 每分钟限流配额（默认 `120`，范围 `1..10000`） |
| `max_active_jobs` | `integer` | 否 | 并发活跃导入作业上限（默认 `2`，范围 `1..50`） |
| `allowed_cidrs` | `string[]` | 否 | 允许访问的 IPv4/IPv6 CIDR 白名单（默认 `[]`，自动校验合法网段） |
| `expires_at` | `string \| null` | 否 | 过期时间（ISO-8601 UTC，最大 64 字符；`null` 表示永不过期） |

### `OpenAPIClient`
客户端安全视图（永不含 `api_key` 明文与 `key_hash`）。

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `id` | `string` | 是 | 客户端内部 ID（用于 `/clients/{client_id}/*` 管理路径） |
| `public_id` | `string` | 是 | 客户端公开 ID |
| `name` | `string` | 是 | 客户端名称 |
| `tenant_id` | `string` | 是 | 所属租户 ID |
| `source_code` | `string` | 是 | 来源编码 |
| `key_prefix` | `string` | 是 | 当前有效密钥展示前缀（如 `nxk_live_Ab12Cd34`） |
| `scopes` | `string[]` | 是 | 已授予 Scope 列表 |
| `allowed_site_ids` | `string[]` | 是 | 授权站点 ID 列表 |
| `writable_fields` | `string[]` | 是 | 可写字段白名单 |
| `rate_limit_rpm` | `integer` | 是 | 每分钟请求配额 |
| `max_active_jobs` | `integer` | 是 | 并发活跃导入作业上限 |
| `allowed_cidrs` | `string[]` | 是 | 允许访问的 CIDR 列表 |
| `is_active` | `boolean` | 是 | 是否处于启用状态 |
| `expires_at` | `string \| null` | 否 | 过期时间 |
| `revoked_at` | `string \| null` | 否 | 吊销时间（未吊销为 `null`） |
| `last_used_at` | `string \| null` | 否 | 最近一次调用时间 |
| `created_by` | `string` | 是 | 创建该客户端的管理员用户名 |
| `created_at` | `string` | 是 | 创建时间 |
| `updated_at` | `string` | 是 | 更新时间 |

### `OpenAPIClientKeyResult`
仅在创建客户端或轮换密钥时返回的一次性密钥载荷。

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `client` | [`OpenAPIClient`](#openapiclient) | 是 | 客户端安全视图 |
| `api_key` | `string` | 是 | 完整明文 API Key（`nxk_live_*`），**仅此一次返回，调用方须立即安全保存** |

### `ExternalResourceMapping`
外部主键映射记录（租户 + 资源类型 + 来源编码 + 外部 ID 四元组唯一）。

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `id` | `string` | 是 | 映射记录 ID |
| `tenant_id` | `string` | 是 | 租户 ID |
| `resource_type` | `string` | 是 | 资源类型：`asset`、`site`、`rack` |
| `resource_public_id` | `string` | 是 | Nexora 侧资源 `public_id` |
| `source_code` | `string` | 是 | 来源系统编码 |
| `external_id` | `string` | 是 | 外部系统主键 |
| `created_at` | `string \| null` | 否 | 创建时间 |
| `last_synced_at` | `string \| null` | 否 | 最近同步时间 |
| `source_updated_at` | `string \| null` | 否 | 来源侧声明的更新时间 |

### `OpenAPIAuditLog`
已脱敏的 Open API 调用审计记录。

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `id` | `string` | 否 | 审计日志 ID |
| `request_id` | `string` | 是 | 关联的 `X-Request-Id` |
| `client_id` | `string \| null` | 否 | 关联客户端 ID（未通过认证时可为 `null`） |
| `tenant_id` | `string \| null` | 否 | 租户 ID |
| `source_code` | `string \| null` | 否 | 来源编码 |
| `method` | `string` | 否 | HTTP 方法 |
| `path` | `string` | 否 | 请求路径 |
| `action` | `string` | 否 | 操作标识（如 `post:/assets`） |
| `target_type` | `string \| null` | 否 | 目标资源类型 |
| `target_id` | `string \| null` | 否 | 目标资源 ID |
| `status_code` | `integer` | 否 | HTTP 响应状态码 |
| `result` | `string` | 否 | `success`（`2xx`/`3xx`）或 `error` |
| `ip_address` | `string \| null` | 否 | 来源客户端 IP |
| `diff_json` | `object \| null` | 否 | 已脱敏的变更摘要 |
| `created_at` | `string \| null` | 否 | 记录时间 |

### `OpenAPIImportJobAdmin`
管理面视角的导入作业概要（含客户端、租户与纳管配置）。

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `batch_id` | `string` | 是 | 作业 ID |
| `client_id` | `string` | 是 | 提交客户端 ID |
| `tenant_id` | `string` | 是 | 租户 ID |
| `source_code` | `string` | 是 | 来源编码 |
| `resource_type` | `string` | 是 | `asset`、`site`、`rack`、`tag` |
| `operation` | `string` | 是 | 原始操作标识（如 `POST:/api/v1/assets/batch-upsert`） |
| `dry_run` | `boolean` | 是 | 是否干跑 |
| `status` | `string` | 是 | `queued`、`running`、`completed`、`partial_failed`、`failed` |
| `attempt` | `integer` | 是 | 当前尝试次数 |
| `on_conflict` | `string` | 是 | `update` 或 `skip` |
| `enrollment_mode` | `string` | 是 | `inventory_only`、`identify`、`monitor` |
| `summary` | [`ImportJobSummaryCounts`](#importjobsummarycounts) | 是 | 统计汇总 |
| `created_at` | `string \| null` | 否 | 创建时间 |
| `started_at` | `string \| null` | 否 | 开始时间 |
| `finished_at` | `string \| null` | 否 | 结束时间 |

### `OpenAPIImportJobItemAdmin`
管理面视角的导入作业逐行明细（`changes` 字段已强制脱敏）。

| 字段名 | 类型 | 必选 | 描述 |
|---|---|---|---|
| `id` | `string` | 是 | 明细行 ID |
| `batch_id` | `string` | 是 | 所属作业 ID |
| `row` | `integer` | 是 | 调用方行号 |
| `row_index` | `integer` | 是 | 0 起始序号 |
| `external_id` | `string` | 是 | 外部主键 |
| `action` | `string \| null` | 否 | 行级执行动作 |
| `resource_public_id` | `string \| null` | 否 | 目标资源 `public_id` |
| `field` | `string \| null` | 否 | 关联出错字段 |
| `code` | `string \| null` | 否 | 行级错误码 |
| `message` | `string \| null` | 否 | 行级说明 |
| `changes` | `object` | 是 | 已脱敏的字段变更记录 |
| `stage_inventory` | `string` | 是 | 入库阶段状态 |
| `stage_identify` | `string` | 是 | 识别阶段状态 |
| `stage_monitor` | `string` | 是 | 纳管阶段状态 |
| `retryable` | `boolean` | 是 | 是否可重试 |
