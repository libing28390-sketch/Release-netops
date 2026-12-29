# 设备管理、健康评估、SNMP MIB 与接口接口

本文件覆盖 Nexora 平台网络设备全生命周期管理、连通性探测、快捷运维与实时采集、密码轮换与高敏审计、SNMP MIB 仓库与诊断、设备健康度评估及接口库存时间线共 **62** 个已挂载接口，源码对应：

- `backend/api/devices.py`（挂载前缀 `/api`，共 50 个路由：含 48 个装饰器路由展开与 2 个 `router.add_api_route` 退役兼容路由）
- `backend/api/device_health.py`（挂载前缀 `/api`，共 4 个路由）
- `backend/api/interfaces.py`（挂载前缀 `/api`，共 8 个路由）

> **公共约定**：
> - 认证方式、JWT 会话传递与 RBAC 角色层级（`Viewer` / `Operator` / `Administrator`）及租户/站点数据范围隔离，统一参见 [authentication.md](../../authentication.md)。
> - 公共 HTTP 状态码、FastAPI 参数校验错误（`422`）及通用错误体结构，统一参见 [error-codes.md](../../error-codes.md)。
> - **凭据脱敏红线**：除受高危审计保护的 `GET /api/devices/{device_id}/reveal-password`（仅 `Administrator`）外，设备查询与创建响应中的 `password`、`enable_password`、`snmp_community` 一律置空串脱敏返回。

---

## 查询设备列表（`GET /api/devices`）

### 1. 接口描述
- **功能说明**：按租户、站点、设备组、搜索关键字、平台、角色、状态、生命周期、标签及快捷健康筛选条件查询纳管设备列表；支持不分页快速返回（最多 200 条）与分页聚合返回（含状态统计、健康计数与筛选项 Facets）。
- **鉴权与权限**：需 `Viewer` 及以上角色；按 `asset:view` 范围过滤可见设备。显式传入非 `all` 的 `site_id` 时校验目标站点视图权限。
- **限额与约束**：未同时提供 `page` 与 `page_size` 时最多返回 `200` 条；分页时 `page >= 1`、`page_size` 范围 `1..1000`；`mode=light` 仅查询核心轻量列且不加载 `interface_data`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/devices`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `search` | Query | 否 | `string \| null` | 模糊搜索（匹配主机名、管理 IP、业务 IP、序列号、资产标签、站点 ID、厂商、型号） |
| `platform` | Query | 否 | `string \| null` | 平台代码过滤；`all` 表示不限 |
| `role` | Query | 否 | `string \| null` | 设备角色过滤；`all` 不限；`unassigned`/`未分配`/`__unassigned__` 匹配空角色 |
| `role_exact` | Query | 否 | `boolean` | 角色是否精确匹配（忽略大小写），默认 `false` |
| `status` | Query | 否 | `string \| null` | 在线状态过滤；`all` 不限，`not_online` 匹配非 `online` 设备 |
| `site` | Query | 否 | `string \| null` | 按站点展示名称/编码过滤；支持 `Unassigned`/`未分组`/`未分配`/`__unassigned__` |
| `site_id` | Query | 否 | `string` | 按站点 ID 过滤，默认 `"all"` |
| `vendor` | Query | 否 | `string \| null` | 按厂商过滤（兼容从平台推断厂商），`all` 表示不限 |
| `device_category` | Query | 否 | `string \| null` | 设备大类，仅允许 `network` 或 `server` |
| `mode` | Query | 否 | `string \| null` | 返回字段模式，默认 `"full"`；可选 `full`、`light`、`topology` |
| `sort_key` | Query | 否 | `string \| null` | 排序字段，支持 `hostname`、`model`、`platform`、`site`、`connection_method`、`status`、`ip_address`、`role` |
| `sort_direction` | Query | 否 | `string \| null` | 排序方向，默认 `"asc"`；可选 `asc`、`desc` |
| `page` | Query | 否 | `integer \| null` | 页码，`>= 1`；需与 `page_size` 同时传入才启用分页 |
| `page_size` | Query | 否 | `integer \| null` | 每页条数，范围 `1..1000` |
| `include_facets` | Query | 否 | `boolean` | 分页模式下是否返回站点/角色/厂商聚合 `facets`，默认 `false` |
| `asset_type` | Query | 否 | `string \| null` | 资产类型过滤，默认 `"all"`（传入 `network_device` 且 `include_counts=true` 时额外返回 `health_counts`） |
| `lifecycle_status` | Query | 否 | `string` | 生命周期过滤，默认 `"all"` |
| `tag_ids` | Query | 否 | `string` | 逗号分隔的标签 ID 列表，默认 `""` |
| `quick_filter` | Query | 否 | `string` | 快捷筛选，默认 `"all"`；枚举：`all`、`offline`、`staging_maintenance`、`healthy`、`warning` |
| `include_counts` | Query | 否 | `boolean` | 分页模式下是否计算 `status_counts` / `health_counts`，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：
  - **非分页模式**（未同时提供 `page` 与 `page_size`）：直接返回设备对象数组 `object[]`，每项含设备基础列、关联资产列、标签（`tags`、`tag_ids`）、平台绑定摘要（`platform_binding`）、健康评估字段及接口遥测（`mode != "light"` 时返回 `interface_data`）；敏感凭据字段已置空。
  - **分页模式**（同时提供 `page` 与 `page_size`）：返回分页对象：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 当前页脱敏并附加标签、平台绑定与健康信息的设备列表 |
| `total` | `integer` | 符合当前筛选条件的设备总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `status_counts` | `object` | 各状态设备数映射（如 `{"online": 12, "offline": 1}`）；`include_counts=false` 时为 `{}` |
| `health_counts` | `object \| null` | 仅当 `include_counts=true` 且 `asset_type="network_device"` 时返回，含 `healthy`、`warning`、`staging_maintenance`、`all_count`、`offline` |
| `facets` | `object \| null` | 仅当 `include_facets=true` 时返回，含 `sites`、`site_roles`、`vendors` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/devices?asset_type=network_device&mode=light&page=1&page_size=20&include_facets=true" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/devices",
    params={
        'asset_type': "network_device",
        'mode': "light",
        'page': 1,
        'page_size': 20,
        'include_facets': True,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "dev-01",
      "hostname": "sh-dc1-core-sw01",
      "ip_address": "198.51.100.11",
      "platform": "h3c_comware",
      "status": "online",
      "vendor": "H3C",
      "model": "S6850-56HF",
      "role": "core",
      "site_id": "site-dc1",
      "site": "上海一区机房",
      "lifecycle_status": "production",
      "ssh_algorithm_profile": "default",
      "tags": [],
      "tag_ids": [],
      "platform_binding": null,
      "health_status": "healthy",
      "health_score": 100
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "status_counts": {
    "online": 1
  },
  "health_counts": {
    "healthy": 1,
    "warning": 0,
    "staging_maintenance": 0,
    "all_count": 1,
    "offline": 0
  },
  "facets": {
    "sites": [{"site": "上海一区机房", "count": 1, "online_count": 1}],
    "site_roles": [{"site": "上海一区机房", "role": "core", "count": 1, "online_count": 1}],
    "vendors": ["H3C"]
  }
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "Invalid inventory filter"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `403` | `Site scope requires an authenticated user` / 范围越权 | 传入非 `all` 的 `site_id` 但用户无该站点 `asset:view` 权限 |
| `422` | `Invalid inventory filter` | `quick_filter` 不在允许枚举内，或 `device_category` / `page` / `page_size` 校验失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取设备汇总统计（`GET /api/devices/summary`）

### 1. 接口描述
- **功能说明**：按状态与平台统计当前授权范围内的设备总数，同时返回可见站点列表及各站点设备计数。
- **鉴权与权限**：需 `Viewer` 及以上角色；严格遵循 `asset:view` 站点与租户隔离。
- **限额与约束**：指定非 `all` 的 `site_id` 时，该站点必须存在且位于用户可见设备范围内。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/devices/summary`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `asset_type` | Query | 否 | `string \| null` | 资产类型过滤，默认 `"network_device"`；传 `all` 表示不过滤 |
| `site_id` | Query | 否 | `string` | 站点 ID，默认 `"all"` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `total` | `integer` | 设备总数 |
| `online` | `integer` | 在线设备数 |
| `offline` | `integer` | 离线设备数 |
| `pending` | `integer` | 待纳管/待验证设备数 |
| `unknown` | `integer` | 其他未知状态设备数 |
| `by_platform` | `object[]` | 平台分布列表，每项含 `platform`（`string`）、`count`（`integer`） |
| `sites` | `object[]` | 可见站点选项，每项含 `site_id`、`site_name`、`device_count` |
| `scope` | `object` | 当前统计范围，含 `site_id`（`string`）与 `kind`（`site` 或 `all_authorized_sites`） |
| `as_of` | `string` | 统计生成时间（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/devices/summary?asset_type=network_device&site_id=all" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/devices/summary",
    params={'asset_type': "network_device", 'site_id': "all"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "total": 24,
  "online": 22,
  "offline": 1,
  "pending": 1,
  "unknown": 0,
  "by_platform": [
    {"platform": "h3c_comware", "count": 14},
    {"platform": "huawei_vrp", "count": 10}
  ],
  "sites": [
    {"site_id": "site-dc1", "site_name": "上海一区机房", "device_count": 24}
  ],
  "scope": {"site_id": "all", "kind": "all_authorized_sites"},
  "as_of": "2026-12-29T06:00:00+00:00"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Site is outside the visible device scope"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `403` | `Site is outside the visible device scope` | 请求的 `site_id` 不在当前用户可见范围内 |
| `404` | `Site not found` | 指定的 `site_id` 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建设备（`POST /api/devices`）

### 1. 接口描述
- **功能说明**：创建新纳管设备记录，加密存储或写入 Vault 凭据，自动创建关联物理资产（`physical_assets`）、同步状态标签、刷新监控采集目标并写入 `DEVICE_CREATE` 审计日志。
- **鉴权与权限**：需 `Operator` 及以上角色；要求许可证启用 `cmdb` 模块且未超出 `max_devices` 配额。
- **限额与约束**：若指定 `platform_profile_id`，目标平台 Profile 必须存在、未归档且厂商与设备厂商一致。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `id` | Body | 否 | `string` | 自定义设备 ID，未传时服务端生成 UUID |
| `hostname` | Body | 否 | `string` | 设备主机名 |
| `ip_address` | Body | 否 | `string` | 设备管理 IP |
| `platform` | Body | 否 | `string` | 平台代码（如 `h3c_comware`、`huawei_vrp`、`cisco_ios`），未绑定 Profile 时默认 `cisco_ios` |
| `platform_profile_id` | Body | 否 | `string \| null` | 绑定的平台 Profile ID |
| `vendor` | Body | 否 | `string` | 设备厂商 |
| `status` | Body | 否 | `string` | 设备状态，默认 `"pending"` |
| `compliance` | Body | 否 | `string` | 合规状态，默认 `"unknown"` |
| `username` | Body | 否 | `string` | 主登录用户名 |
| `password` | Body | 否 | `string` | 主登录密码（加密落库或写入 Vault，响应中脱敏） |
| `enable_password` | Body | 否 | `string` | 特权模式密码（加密存储） |
| `priv_username` | Body | 否 | `string` | 特权用户名 |
| `normal_username` | Body | 否 | `string` | 普通账号用户名 |
| `normal_password` | Body | 否 | `string` | 普通账号密码（加密存储） |
| `admin_username` | Body | 否 | `string` | 管理员账号用户名 |
| `admin_password` | Body | 否 | `string` | 管理员账号密码（加密存储） |
| `auth_model` | Body | 否 | `string` | 认证模型，默认 `"single"`（支持 `"dual"`） |
| `credential_source` | Body | 否 | `string` | 凭据来源，默认 `"local"`（支持 `"vault"`） |
| `vault_path` | Body | 否 | `string` | Vault 路径（`credential_source="vault"` 时使用） |
| `snmp_community` | Body | 否 | `string` | SNMP 团体字（加密存储，响应脱敏） |
| `snmp_port` | Body | 否 | `integer` | SNMP 端口，默认 `161` |
| `management_port` | Body | 否 | `integer` | 管理连接端口，默认 `22` |
| `connection_method` | Body | 否 | `string` | 连接方式，默认 `"ssh"` |
| `ssh_algorithm_profile` | Body | 否 | `string` | SSH 算法兼容配置档案 |
| `sn` | Body | 否 | `string` | 设备序列号 |
| `model` | Body | 否 | `string` | 设备型号 |
| `version` | Body | 否 | `string` | 软件版本 |
| `role` | Body | 否 | `string` | 设备角色 |
| `site` | Body | 否 | `string` | 站点名称/编码 |
| `site_id` | Body | 否 | `string` | 站点 ID |
| `lifecycle_status` | Body | 否 | `string` | 生命周期状态，默认 `"staging"` |
| `device_category` | Body | 否 | `string` | 设备分类 |
| `function` | Body | 否 | `string` | 功能定位 |
| `zone` | Body | 否 | `string` | 安全区域，默认 `"Unknown"` |
| `power_watts` | Body | 否 | `integer` | 额定功耗（瓦），默认 `0` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：返回新建并脱敏后的完整设备对象（`password`、`enable_password`、`snmp_community` 为 `""`，`ssh_algorithm_profile`、`site`、`datacenter` 等字段已归一化）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "hostname": "sh-dc1-acc-sw02",
    "ip_address": "198.51.100.22",
    "vendor": "H3C",
    "platform": "h3c_comware",
    "role": "access",
    "site_id": "site-dc1",
    "username": "netops",
    "password": "<redacted>",
    "snmp_port": 161,
    "lifecycle_status": "staging"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/devices",
    json_body={
        'hostname': "sh-dc1-acc-sw02",
        'ip_address': "198.51.100.22",
        'vendor': "H3C",
        'platform': "h3c_comware",
        'role': "access",
        'site_id': "site-dc1",
        'username': "netops",
        'password': "<redacted>",
        'snmp_port': 161,
        'lifecycle_status': "staging",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "id": "a7f2c9d1-4e6b-4a8e-9b1c-1234567890ab",
  "hostname": "sh-dc1-acc-sw02",
  "ip_address": "198.51.100.22",
  "vendor": "H3C",
  "platform": "h3c_comware",
  "status": "pending",
  "site_id": "site-dc1",
  "site": "site-dc1",
  "lifecycle_status": "staging",
  "password": "",
  "enable_password": "",
  "snmp_community": "",
  "credential_id": "cred-88ab12cd34ef",
  "asset_id": "asset-12ab34cd56ef"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Device vendor and target platform vendor must match"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `400` | `Platform profile not found` / `Archived platform profiles cannot be assigned to devices` | 指定的平台 Profile 不存在或已归档 |
| `403` | 许可证模块或配额限制 | 未启用 `cmdb` 模块或超出 `max_devices` 配额 |
| `409` | `Device vendor and target platform vendor must match` | 设备厂商与平台 Profile 厂商不一致 |
| `500` | `{"status": "error", "error": "..."}` | 数据库写入异常 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新设备（`PUT /api/devices/{device_id}`）

### 1. 接口描述
- **功能说明**：更新指定纳管设备基础属性、凭据绑定、SSH 算法配置与生命周期状态；同步更新关联物理资产的生命周期与分类字段，刷新监控目标并写入 `DEVICE_UPDATE` 审计日志（进入 `production` 时审计级别为 `high`）。
- **鉴权与权限**：需 `Operator` 及以上角色，并满足目标设备及迁移后目标站点的 `asset:update` 数据范围。
- **限额与约束**：已绑定 `platform_profile_id` 的设备禁止通过本接口清空或替换平台绑定（返回 `409 PLATFORM_BINDING_LOCKED`，须使用管理员平台解绑/重绑接口）；已关联资产的设备以资产侧 `hostname` 为主锚点。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/devices/{device_id}`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |
| `hostname` | Body | 否 | `string` | 主机名（若已关联物理资产且资产存在主机名，以资产主机名为准） |
| `ip_address` | Body | 否 | `string` | 管理 IP 地址 |
| `platform` | Body | 否 | `string` | 平台代码 |
| `platform_profile_id` | Body | 否 | `string \| null` | 平台 Profile ID（已有绑定不可直接替换或清空） |
| `platform_source` | Body | 否 | `string` | 平台来源标识（传 `LEGACY` 且 `platform_profile_id` 为空时触发解绑拦截校验） |
| `vendor` | Body | 否 | `string` | 厂商名称 |
| `sn` | Body | 否 | `string` | 序列号 |
| `model` | Body | 否 | `string` | 型号 |
| `version` | Body | 否 | `string` | 版本 |
| `role` | Body | 否 | `string` | 角色，默认 `"Unknown"` |
| `site` | Body | 否 | `string` | 站点名称/编码 |
| `site_id` | Body | 否 | `string` | 站点 ID |
| `connection_method` | Body | 否 | `string` | 连接方式，默认 `"ssh"` |
| `username` | Body | 否 | `string` | 登录用户名 |
| `password` | Body | 否 | `string` | 登录密码（留空保留原加密凭据） |
| `enable_password` | Body | 否 | `string` | 特权密码（留空保留原值） |
| `priv_username` | Body | 否 | `string` | 特权用户名 |
| `normal_username` | Body | 否 | `string` | 普通用户名 |
| `normal_password` | Body | 否 | `string` | 普通密码 |
| `admin_username` | Body | 否 | `string` | 管理员用户名 |
| `admin_password` | Body | 否 | `string` | 管理员密码 |
| `auth_model` | Body | 否 | `string` | 认证模型，默认 `"single"` |
| `credential_source` | Body | 否 | `string` | 凭据来源（`local` / `vault`） |
| `vault_path` | Body | 否 | `string` | Vault 路径 |
| `current_config` | Body | 否 | `string` | 当前配置文本 |
| `config_history` | Body | 否 | `object[]` | 配置历史数组 |
| `snmp_community` | Body | 否 | `string` | SNMP 团体字（留空保留原值） |
| `snmp_port` | Body | 否 | `integer` | SNMP 端口，默认 `161` |
| `lifecycle_status` | Body | 否 | `string` | 生命周期状态（如 `staging`、`production`、`maintenance`） |
| `device_category` | Body | 否 | `string` | 设备分类 |
| `function` | Body | 否 | `string` | 功能定位 |
| `zone` | Body | 否 | `string` | 安全区域，默认 `"Unknown"` |
| `power_watts` | Body | 否 | `integer` | 功耗（瓦），默认 `0` |
| `ssh_algorithm_profile` | Body | 否 | `string` | SSH 算法兼容配置（同步写入关联资产） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 固定返回 `"success"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/devices/dev-01" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "hostname": "sh-dc1-core-sw01",
    "ip_address": "198.51.100.11",
    "platform": "h3c_comware",
    "role": "core",
    "site_id": "site-dc1",
    "lifecycle_status": "production",
    "snmp_port": 161
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/devices/dev-01",
    json_body={
        'hostname': "sh-dc1-core-sw01",
        'ip_address': "198.51.100.11",
        'platform': "h3c_comware",
        'role': "core",
        'site_id': "site-dc1",
        'lifecycle_status': "production",
        'snmp_port': 161,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "status": "success"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "PLATFORM_BINDING_LOCKED",
    "message": "Existing device platform binding cannot be replaced through ordinary device update; use the administrator platform binding endpoint."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `400` | `Platform profile not found` / `Archived platform profiles cannot be assigned to devices` | 平台 Profile 不存在或已归档 |
| `403` | 资源范围拒绝 | 无当前设备或迁移目标站点的 `asset:update` 权限 |
| `404` | `Device not found` | 设备不存在 |
| `409` | `PLATFORM_BINDING_LOCKED` / 厂商不匹配 | 试图通过普通更新清空/替换已有平台绑定，或设备厂商与平台厂商不匹配 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除设备（`DELETE /api/devices/{device_id}`）

### 1. 接口描述
- **功能说明**：删除指定纳管设备及其关联物理资产记录，级联清理外键引用、归档关联 PAM 会话并吊销会话令牌、卸载机柜上架记录、重算站点观测 VLAN、失效 SNMP 结果缓存并刷新监控目标，同时写入高危 `DEVICE_DELETE` 审计日志。
- **鉴权与权限**：仅 `Administrator` 角色可调用，并校验 `asset:delete` 资源范围。
- **限额与约束**：删除为不可逆物理删除操作；若有关联 `asset_id` 会一并删除对应 `physical_assets` 与 `rack_devices`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/devices/{device_id}`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 固定返回 `"success"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/devices/dev-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/devices/dev-01")
print(result)
```
- **成功响应示例**：
```json
{
  "status": "success"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Device not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `403` | 角色不足或范围越权 | 非 `Administrator` 或无目标设备 `asset:delete` 权限 |
| `404` | `Device not found` | 目标设备不存在 |
| `500` | `{"status": "error", "error": "..."}` | 级联清理或删除失败并回滚 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行设备纳管状态流转（`POST /api/devices/{device_id}/onboard`）

### 1. 接口描述
- **功能说明**：推进设备纳管状态机：配置凭据（`set_credentials`）、连通性验证（`verify`）、激活上线（`activate`，同时将设备状态置为 `online` 并同步标签）或重置回待配凭据（`reset`），并记录 `DEVICE_ONBOARD` 审计日志。
- **鉴权与权限**：需 `Operator` 及以上角色，并满足目标设备的 `asset:update` 数据范围。
- **限额与约束**：严格校验状态机流转：`pending_credentials → credentials_set → verified → active`，以及 `credentials_set / verified / active → pending_credentials`；非法流转返回 `409`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/{device_id}/onboard`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |
| `action` | Body | 是 | `string` | 纳管动作：`set_credentials`、`verify`、`activate`、`reset` |
| `username` | Body | 否 | `string` | 仅 `action="set_credentials"` 时使用：登录用户名 |
| `password` | Body | 否 | `string` | 仅 `action="set_credentials"` 时使用：登录密码（加密存储） |
| `enable_password` | Body | 否 | `string` | 仅 `action="set_credentials"` 时使用：特权密码（加密存储） |
| `priv_username` | Body | 否 | `string` | 仅 `action="set_credentials"` 时使用：特权用户名 |
| `credential_source` | Body | 否 | `string` | 凭据来源（`local` / `vault`） |
| `vault_path` | Body | 否 | `string` | Vault 凭据路径 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 固定返回 `"success"` |
| `onboarding_status` | `string` | 流转后的纳管状态：`credentials_set`、`verified`、`active` 或 `pending_credentials` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/dev-01/onboard" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"action": "verify"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/devices/dev-01/onboard", json_body={'action': "verify"})
print(result)
```
- **成功响应示例**：
```json
{
  "status": "success",
  "onboarding_status": "verified"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "Cannot transition from 'pending_credentials' → 'verified'. Allowed: ['credentials_set']"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `400` | `Unknown onboarding action: ...` | 传入了未知的 `action` |
| `404` | `Device not found` | 设备不存在 |
| `409` | `Cannot transition from ...` | 当前状态不允许执行目标流转 |
| `422` | `Connectivity verification failed` | `verify` 阶段设备连通性校验失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 批量导入设备（`POST /api/devices/import`）

### 1. 接口描述
- **功能说明**：批量写入设备基础记录、同步状态标签、刷新监控采集目标并写入 `DEVICE_IMPORT` 审计日志。
- **鉴权与权限**：需 `Operator` 及以上角色；要求许可证启用 `cmdb` 模块且批量增量不超出 `max_devices` 配额。
- **限额与约束**：请求体中 `devices` 必须为 JSON 数组；写入在单事务内执行，失败自动回滚。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/import`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `devices` | Body | 是 | `object[]` | 待导入设备对象数组；每项支持 `id`、`hostname`、`ip_address`、`platform`（默认 `"unknown"`）、`status`（默认 `"pending"`）、`compliance`（默认 `"unknown"`）、`sn`、`model`、`version`、`role`、`site`、`uptime`（默认 `"0d 0h"`）、`connection_method`（默认 `"ssh"`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 固定返回 `"success"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/import" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "devices": [
      {
        "hostname": "sh-dc1-acc-sw03",
        "ip_address": "198.51.100.23",
        "platform": "h3c_comware",
        "role": "access",
        "site": "上海一区机房"
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/devices/import",
    json_body={
        'devices': [
            {
                'hostname': "sh-dc1-acc-sw03",
                'ip_address': "198.51.100.23",
                'platform': "h3c_comware",
                'role': "access",
                'site': "上海一区机房",
            },
        ],
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "status": "success"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "Invalid data format"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `400` | `Invalid data format` | `devices` 字段不是数组 |
| `403` | 许可证模块或配额限制 | 未启用 `cmdb` 模块或导入数量超出 `max_devices` 配额 |
| `500` | `{"status": "error", "error": "..."}` | 批量入库异常并已回滚 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 测试设备连通性（`POST /api/devices/connect`）

### 1. 接口描述
- **功能说明**：对目标设备执行分级连通性探测：`quick` 模式依次检测 ICMP 与管理端口 TCP 连通性；`deep` 模式在 TCP 可达基础上进一步执行 SSH/Telnet 登录认证测试，并对常见 SSH 算法、认证、超时与 Host Key 错误返回结构化诊断指引。
- **鉴权与权限**：需 `Operator` 及以上角色；当传入 `device_id` 时校验目标设备的 `asset:update` 数据范围并自动解析存储凭据。
- **限额与约束**：ICMP 探测超时 `1.5s`，TCP 探测超时 `1.5s`；`port` 默认对 `telnet` 取 `23`、其他取 `22`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/connect`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 否 | `string` | 已纳管设备 ID；传入时自动补齐未传的 IP、端口、平台与解密后的凭据 |
| `hostname` | Body | 否 | `string` | 设备主机名（用于输出展示） |
| `ip_address` | Body | 否 | `string` | 目标管理 IP（未传 `device_id` 时必选） |
| `username` | Body | 否 | `string` | 登录用户名（`deep` 模式需有效用户名） |
| `password` | Body | 否 | `string` | 登录密码（支持密文或明文，`deep` 模式需有效密码） |
| `method` | Body | 否 | `string` | 连接协议，默认 `"ssh"`；支持 `"telnet"` |
| `platform` | Body | 否 | `string` | 平台代码，默认 `"cisco_ios"` |
| `ssh_algorithm_profile` | Body | 否 | `string` | SSH 算法兼容档案 |
| `check_mode` | Body | 否 | `string` | 检测模式，默认 `"quick"`；可选 `"quick"` 或 `"deep"` |
| `port` | Body | 否 | `integer` | 管理端口（别名 `management_port`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 成功时为 `"success"` |
| `message` | `string` | 人类可读的探测结论 |
| `output` | `string` | 多行探测日志输出 |
| `check_mode` | `string` | 实际执行的模式（`quick` / `deep`） |
| `stages` | `object[]` | 分阶段结果列表，每项含 `stage`（`icmp`/`tcp`/`ssh`）、`ok`（`boolean`）、`summary`（`string`）、`detail`（`string`）、`latency_ms`（`number \| null`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/connect" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "device_id": "dev-01",
    "check_mode": "deep"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/devices/connect",
    json_body={'device_id': "dev-01", 'check_mode': "deep"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "status": "success",
  "message": "Successfully connected to sh-dc1-core-sw01",
  "output": "ICMP: reachable in 2.1 ms\nTCP/22: reachable in 3.4 ms\nSSH login: success",
  "check_mode": "deep",
  "stages": [
    {"stage": "icmp", "ok": true, "summary": "ICMP reachable", "detail": "Replied from 198.51.100.11", "latency_ms": 2.1},
    {"stage": "tcp", "ok": true, "summary": "TCP/22 reachable", "detail": "Port 22 accepted a connection", "latency_ms": 3.4},
    {"stage": "ssh", "ok": true, "summary": "SSH login successful", "detail": "Authenticated to sh-dc1-core-sw01", "latency_ms": null}
  ]
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "设备可达，但 SSH 认证被拒绝。请核对账号密码或 AAA/VTY 配置。",
  "raw_error": "身份验证失败 (Authentication failed)",
  "error_code": "ssh_authentication_failed",
  "guidance": {"title": "SSH 认证失败", "suggestions": ["核对设备本地或 AAA 用户名与密码"]},
  "check_mode": "deep",
  "stages": [
    {"stage": "icmp", "ok": true, "summary": "ICMP reachable", "detail": "Replied from 198.51.100.11", "latency_ms": 2.0},
    {"stage": "tcp", "ok": true, "summary": "TCP/22 reachable", "detail": "Port 22 accepted a connection", "latency_ms": 3.1},
    {"stage": "ssh", "ok": false, "summary": "SSH login failed", "detail": "TCP/22 已通，认证请求已到达设备，但用户名或密码被拒绝。", "latency_ms": null}
  ]
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `400` | `IP address is required` | 无法解析目标管理 IP |
| `400` | `legacy_ssh_algorithms` / `ssh_authentication_failed` / `ssh_transport_timeout` / `ssh_transport_unreachable` / `ssh_host_key_untrusted` | 探测失败或 SSH 认证/协商/主机密钥校验失败，附带 `stages` 与排查 `guidance` |
| `404` | `Device not found` | 传入的 `device_id` 不存在 |
| `500` | 内部连接异常 | 底层连接执行抛出未预期异常 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 评估设备快捷运维能力矩阵（`POST /api/devices/quick-ops-capabilities`）

### 1. 接口描述
- **功能说明**：综合设备类型、角色策略、已发布平台动作、SNMP 光模块能力以及运行时学习到的不支持/未启用缓存，评估多台设备支持的快捷只读运维动作与可用命令列表。
- **鉴权与权限**：需 `Operator` 及以上角色；逐台校验 `command:execute` 资源范围与租户隔离。
- **限额与约束**：`device_ids` 必须为列表，单次上限 `200` 台；非 `Administrator` 不会在 `published_commands` 中看到敏感配置读取动作（`get_running_config`、`get_startup_config`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/quick-ops-capabilities`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_ids` | Body | 是 | `string[]` | 目标设备 ID 列表（最多 200 台） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 能力矩阵主体 |
| `data.devices` | `object[]` | 参与评估的设备摘要列表 |
| `data.actions` | `object[]` | 快捷运维动作评估结果，每项含 `operational_category`、`action_code`、`group`（`net`/`route`/`sys`）、`label_zh`、`label_en`、`channel`（`cli`/`snmp`）、`support_status`（`all`/`partial`/`none`）、`supported_count`、`total_count`、`supported_device_ids`、`unsupported_devices`、`sample_command`、`commands_by_device`、`sources`、`runtime_detected` |
| `data.published_commands` | `object[]` | 聚合的已发布只读命令补全列表 |
| `data.runtime_capability_count` | `integer` | 命中运行时阻断缓存的条目数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/quick-ops-capabilities" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_ids": ["dev-01"]}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/devices/quick-ops-capabilities",
    json_body={
        'device_ids': ["dev-01"],
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "devices": [{"device_id": "dev-01", "hostname": "sh-dc1-core-sw01", "platform": "h3c_comware"}],
    "actions": [
      {
        "operational_category": "interfaces",
        "action_code": "get_interface_brief",
        "group": "net",
        "label_zh": "接口状态",
        "label_en": "Interfaces",
        "channel": "cli",
        "support_status": "all",
        "supported_count": 1,
        "total_count": 1,
        "supported_device_ids": ["dev-01"],
        "unsupported_devices": [],
        "sample_command": "display interface brief",
        "commands_by_device": {"dev-01": "display interface brief"},
        "sources": ["platform_registry"],
        "runtime_detected": false
      }
    ],
    "published_commands": [
      {"command": "display interface brief", "action_code": "get_interface_brief", "name_zh": "接口状态", "name_en": "Interfaces", "supported_device_ids": ["dev-01"], "supported_count": 1, "total_count": 1}
    ],
    "runtime_capability_count": 0
  }
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "device_ids must be a list"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `400` | `device_ids must be a list` | `device_ids` 参数类型或数量不合法 |
| `403` | `RESOURCE_SCOPE_DENIED` | 对列表中某台设备缺少 `command:execute` 权限或跨租户 |
| `500` | `Capability evaluation failed: ...` | 能力评估执行失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 重置并重测快捷运维能力缓存（`POST /api/devices/quick-ops-capabilities/reprobe`）

### 1. 接口描述
- **功能说明**：清除指定设备的运行时快捷运维能力缓存（`device_action_capabilities`，可限定单个 `action_code`），并立即重新计算返回最新能力矩阵。
- **鉴权与权限**：需 `Operator` 及以上角色；逐台校验 `command:execute` 数据范围。
- **限额与约束**：`device_ids` 为非空列表且有效 ID 数量须在 `1..200` 之间。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/quick-ops-capabilities/reprobe`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_ids` | Body | 是 | `string[]` | 目标设备 ID 列表，须包含 `1..200` 个非空 ID |
| `action_code` | Body | 否 | `string \| null` | 可选，仅清除指定动作代码的运行时缓存；为空则清除所选设备全部缓存 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `cleared` | `integer` | 实际清除的运行时能力缓存记录条数 |
| `data` | `object` | 清除后重新计算的能力矩阵（结构同 `POST /api/devices/quick-ops-capabilities` 的 `data`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/quick-ops-capabilities/reprobe" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_ids": ["dev-01"], "action_code": "get_bgp_neighbors"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/devices/quick-ops-capabilities/reprobe",
    json_body={
        'device_ids': ["dev-01"],
        'action_code': "get_bgp_neighbors",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "cleared": 1,
  "data": {
    "devices": [{"device_id": "dev-01", "hostname": "sh-dc1-core-sw01", "platform": "h3c_comware"}],
    "actions": [],
    "published_commands": [],
    "runtime_capability_count": 0
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "No matching devices found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `400` | `device_ids must be a non-empty list` / `device_ids must contain between 1 and 200 IDs` | 设备 ID 列表为空或超出 200 上限 |
| `403` | `RESOURCE_SCOPE_DENIED` | 对目标设备无 `command:execute` 权限 |
| `404` | `No matching devices found` | 数据库中无任何匹配设备 |
| `500` | `Failed to reset cached device capabilities` | 清理缓存表失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 实时采集设备运行态数据（`POST /api/devices/{device_id}/operational-data`）

### 1. 接口描述
- **功能说明**：对目标设备按指定运行态分类执行实时只读采集（CLI 走已发布平台动作或安全解析目录，`transceiver` 走 SNMP 光模块采集），并自动将执行过程脱敏写入即时执行记录（`playbook_executions` / `execution_device_results`）。
- **鉴权与权限**：需 `Operator` 及以上角色，并满足目标设备 `command:execute` 资源范围与租户隔离。
- **限额与约束**：支持 28 个运行态分类：`interfaces`、`neighbors`、`arp`、`mac_table`、`vlan`、`routing_table`、`bgp`、`ospf`、`eigrp`、`isis`、`stp`、`rip`、`bfd`、`bgp_routes`、`ntp`、`environment`、`fan`、`power`、`stack`、`transceiver`、`eth_trunk`、`version`、`logs`、`interface_description`、`uptime`、`clock`、`cpu`、`memory`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/{device_id}/operational-data`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |
| `categories` | Body | 否 | `string[] \| null` | 要采集的分类列表；省略时按设备角色与采集策略解析默认分类 |
| `auth_role` | Body | 否 | `string` | 设备登录账号角色，默认 `"auto"` |
| `name` | Body | 否 | `string \| null` | 即时执行记录名称，默认 `"Quick Query: <categories>"` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `device` | `object` | 设备标识摘要，含 `id`、`hostname`、`ip_address`、`platform` |
| `collected_at` | `string` | 采集时间（ISO-8601 UTC） |
| `categories` | `object[]` | 各分类采集结果列表，每项含 `key`、`success`、`commands`、`count`、`records`、`raw_outputs`、`parser`、`parse_status`、`error`（失败时） |
| `summary` | `object` | 汇总统计，含 `requested_categories`、`successful_categories`、`failed_categories`、`total_records` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/dev-01/operational-data" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "categories": ["interfaces", "bgp"],
    "auth_role": "auto"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/devices/dev-01/operational-data",
    json_body={
        'categories': ["interfaces", "bgp"],
        'auth_role': "auto",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "device": {
    "id": "dev-01",
    "hostname": "sh-dc1-core-sw01",
    "ip_address": "198.51.100.11",
    "platform": "h3c_comware"
  },
  "collected_at": "2026-12-29T06:10:00Z",
  "categories": [
    {
      "key": "interfaces",
      "success": true,
      "commands": ["display interface brief"],
      "count": 2,
      "records": [{"interface": "GE1/0/1", "status": "UP"}],
      "raw_outputs": [{"command": "display interface brief", "output": "Interface Link Speed..."}],
      "parser": "platform-registry",
      "parse_status": "matched"
    }
  ],
  "summary": {
    "requested_categories": ["interfaces", "bgp"],
    "successful_categories": 2,
    "failed_categories": 0,
    "total_records": 2
  }
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "sh-dc1-core-sw01 可达，但 SSH 认证被拒绝。请检查账号密码或 AAA/VTY 配置。",
  "error_code": "ssh_authentication_failed",
  "guidance": {"title": "SSH 认证失败", "suggestions": ["检查设备 AAA/VTY 与绑定凭据"]},
  "raw_error": "Authentication failed",
  "operation": "operational-data",
  "device": {"id": "dev-01", "hostname": "sh-dc1-core-sw01", "ip_address": "198.51.100.11"}
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `400` | 参数错误或 SSH 错误码（如 `ssh_authentication_failed`、`ssh_transport_timeout`） | 分类参数非法，或实时 SSH 登录/协商失败返回结构化指引 |
| `403` | `RESOURCE_SCOPE_DENIED` | 缺少目标设备 `command:execute` 权限或跨租户 |
| `404` | `Device not found` | 设备不存在 |
| `500` | `Operational data collection failed: ...` | 采集执行发生未预期错误 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行已发布只读平台命令并解析（`POST /api/devices/{device_id}/parsed-command`）

### 1. 接口描述
- **功能说明**：按行提交 1 至 20 条只读查询命令，强制校验每条命令均已绑定到该设备当前已发布的平台动作（`platform_registry`），依次执行结构化解析并记录即时执行审计。
- **鉴权与权限**：需 `Operator` 及以上角色，满足 `command:execute` 资源范围；强制限制 `auth_role` 仅允许 `normal` 或 `auto`（禁止使用特权管理员账号执行查询）。
- **限额与约束**：单次请求命令条数限制 `1..20` 条；未绑定已发布只读平台动作的任意命令直接返回 `403` 拒绝执行。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/{device_id}/parsed-command`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |
| `command` | Body | 是 | `string` | 待执行命令文本，多条命令以换行符分隔，有效行数 `1..20` |
| `auth_role` | Body | 否 | `string` | 登录账号角色，默认 `"normal"`；仅允许 `"normal"` 或 `"auto"` |
| `name` | Body | 否 | `string \| null` | 本次查询名称，默认 `"Published Platform Action Query"` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 全部命令是否执行成功 |
| `device` | `object` | 设备摘要（`id`、`hostname`、`ip_address`、`platform`） |
| `categories` | `object[]` | 单项封装结果（含 `key`、`success`、`commands`、`records`、`count`、`raw_outputs`、`parser`、`parser_platform`、`parse_status`、`command_source`、`error`） |
| `records` | `object[]` | 解析后的结构化记录合集 |
| `count` | `integer` | 结构化记录总数 |
| `raw_output` | `string` | 原始回显拼接文本 |
| `error` | `string` | 失败时的错误汇总字符串，成功时为 `""` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/dev-01/parsed-command" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "command": "display version",
    "auth_role": "normal",
    "name": "Version Check"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/devices/dev-01/parsed-command",
    json_body={
        'command': "display version",
        'auth_role': "normal",
        'name': "Version Check",
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "device": {
    "id": "dev-01",
    "hostname": "sh-dc1-core-sw01",
    "ip_address": "198.51.100.11",
    "platform": "h3c_comware"
  },
  "categories": [
    {
      "key": "Version Check",
      "success": true,
      "commands": ["display version"],
      "records": [{"version": "7.1.070"}],
      "count": 1,
      "raw_outputs": [{"command": "display version", "output": "H3C Comware Software, Version 7.1.070"}],
      "parser": "platform-registry",
      "parser_platform": "h3c_comware",
      "parse_status": "matched",
      "command_source": "platform_registry",
      "error": ""
    }
  ],
  "records": [{"version": "7.1.070"}],
  "count": 1,
  "raw_output": "H3C Comware Software, Version 7.1.070",
  "error": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "命令未绑定到当前已发布平台动作，只能执行已发布的只读操作"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `400` | `Command is required` / `A query may contain between 1 and 20 commands` / SSH 错误码 | 命令为空、超过 20 条，或 SSH 连接失败 |
| `403` | `查询操作只能使用普通设备账号` / `命令未绑定到当前已发布平台动作，只能执行已发布的只读操作` / `RESOURCE_SCOPE_DENIED` | 非法 `auth_role`、未授权命令或设备范围拒绝 |
| `404` | `Device not found` | 设备不存在 |
| `500` | `Published platform action failed` | 平台动作执行发生内部错误 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询设备密码轮换状态概览（`GET /api/devices/rotation/status`）

### 1. 接口描述
- **功能说明**：获取全部非退役设备的密码轮换状态概览，包括普通账号、管理员账号与特权（`enable`）账号的最近轮换时间、到期时间、剩余天数、是否过期以及关联凭据中心元数据。
- **鉴权与权限**：仅 `Administrator` 角色可调用。
- **限额与约束**：自动排除 `status = 'decommissioned'` 的设备；返回元数据不含任何明文或密文密码。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/devices/rotation/status`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 设备轮换状态列表，每项含 `id`、`hostname`、`ip_address`、`platform`、`auth_model`、`credential_id`、`admin_credential_id`、`credential_name`、`credential_username`、`credential_account_role`、`admin_credential_name`、`admin_credential_username`、`admin_credential_account_role`、`normal_username`、`admin_username` 及三类角色的 `*_last_rotated`、`*_expires_at`、`*_days_remaining`（`integer \| null`）、`*_expired`（`boolean`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/devices/rotation/status" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/devices/rotation/status")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "dev-01",
      "hostname": "sh-dc1-core-sw01",
      "ip_address": "198.51.100.11",
      "platform": "h3c_comware",
      "auth_model": "dual",
      "credential_id": "cred-normal-01",
      "admin_credential_id": "cred-admin-01",
      "admin_password_last_rotated": "2026-10-15T02:00:00+00:00",
      "admin_password_expires_at": "2027-01-13T02:00:00+00:00",
      "admin_password_days_remaining": 15,
      "admin_password_expired": false
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient role permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分页查询凭据绑定的设备列表（`GET /api/devices/rotation/credentials/{credential_id}/devices`）

### 1. 接口描述
- **功能说明**：按凭据 ID 分页查询绑定了该凭据（作为 `credential_id` 或 `admin_credential_id`）的非退役设备列表，支持主机名/IP 关键字与平台过滤。
- **鉴权与权限**：仅 `Administrator` 角色可调用。
- **限额与约束**：`page >= 1`，`page_size` 范围 `1..100`（默认 `20`），`keyword` 最长 `200` 字符，`platform` 最长 `100` 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/devices/rotation/credentials/{credential_id}/devices`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `credential_id` | Path | 是 | `string` | 凭据 ID |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `keyword` | Query | 否 | `string` | 主机名或管理 IP 模糊关键字，默认 `""`，最大 `200` 字符 |
| `platform` | Query | 否 | `string` | 平台代码精确过滤（忽略大小写），默认 `""`，最大 `100` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 分页结果，含 `items`（`object[]`，每项含 `id`、`hostname`、`ip_address`、`platform`）、`total`（`integer`）、`page`（`integer`）、`page_size`（`integer`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/devices/rotation/credentials/cred-admin-01/devices?page=1&page_size=20&platform=h3c_comware" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/devices/rotation/credentials/cred-admin-01/devices",
    params={'page': 1, 'page_size': 20, 'platform': "h3c_comware"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": "dev-01",
        "hostname": "sh-dc1-core-sw01",
        "ip_address": "198.51.100.11",
        "platform": "h3c_comware"
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 20
  }
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {"loc": ["query", "page_size"], "msg": "Input should be less than or equal to 100", "type": "less_than_equal"}
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取密码轮换策略（`GET /api/devices/rotation/policy`）

### 1. 接口描述
- **功能说明**：获取当前生效的持久化密码轮换策略，包含自动轮换开关、轮换周期、提前提醒天数、每日调度窗口、覆盖账号角色及部署默认参数。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：只读查询接口；若策略表尚未初始化会自动补齐默认记录。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/devices/rotation/policy`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.auto_rotate_enabled` | `boolean` | 是否启用自动轮换 |
| `data.interval_days` | `integer` | 密码轮换周期（天） |
| `data.notify_days` | `integer` | 到期提前通知天数 |
| `data.schedule_hour` | `integer` | 每日定时调度小时（UTC，默认 `2`） |
| `data.schedule_minute` | `integer` | 每日定时调度分钟（UTC，默认 `0`） |
| `data.included_roles` | `string[]` | 纳入轮换的角色列表（`normal` / `admin` / `enable`） |
| `data.updated_by` | `string` | 最近修改人 |
| `data.updated_at` | `string \| null` | 最近修改时间（ISO-8601 UTC） |
| `data.next_scheduled_run_at` | `string \| null` | 下一次计划执行时间（关闭自动轮换时为 `null`） |
| `data.deployment_defaults` | `object` | 环境变量级部署默认值（`auto_rotate_enabled`、`interval_days`、`notify_days`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/devices/rotation/policy" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/devices/rotation/policy")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "auto_rotate_enabled": false,
    "interval_days": 90,
    "notify_days": 14,
    "schedule_hour": 2,
    "schedule_minute": 0,
    "included_roles": ["admin"],
    "updated_by": "admin",
    "updated_at": "2026-12-01T08:00:00+00:00",
    "next_scheduled_run_at": null,
    "deployment_defaults": {
      "auto_rotate_enabled": false,
      "interval_days": 90,
      "notify_days": 14
    }
  }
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

## 预览密码轮换策略影响范围（`GET /api/devices/rotation/policy/impact`）

### 1. 接口描述
- **功能说明**：统计按当前策略或指定角色列表启用自动轮换时将受影响的设备总数、已过期账号数、即将过期账号数与未配置到期时间的账号数。
- **鉴权与权限**：仅 `Administrator` 角色可调用。
- **限额与约束**：纯只读预览，不修改策略配置且不触发真实改密。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/devices/rotation/policy/impact`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `roles` | Query | 否 | `string \| null` | 逗号分隔的角色列表（如 `admin,normal`）；省略时使用当前生效策略的 `included_roles` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.total_devices` | `integer` | 非退役设备总数 |
| `data.included_roles` | `string[]` | 参与评估的账号角色列表 |
| `data.expired_accounts_count` | `integer` | 已过期账号数 |
| `data.expiring_soon_accounts_count` | `integer` | 即将过期账号数 |
| `data.unconfigured_accounts_count` | `integer` | 未记录到期时间的账号数 |
| `data.schedule_window` | `string` | 每日自动调度窗口（如 `"02:00 UTC"`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/devices/rotation/policy/impact?roles=admin,normal" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/devices/rotation/policy/impact", params={'roles': "admin,normal"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "total_devices": 24,
    "included_roles": ["admin", "normal"],
    "expired_accounts_count": 2,
    "expiring_soon_accounts_count": 5,
    "unconfigured_accounts_count": 10,
    "schedule_window": "02:00 UTC"
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient role permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新密码轮换策略（`PUT /api/devices/rotation/policy`）

### 1. 接口描述
- **功能说明**：持久化更新全局密码轮换策略（支持部分字段更新），并记录高危安全审计日志 `PASSWORD_ROTATION_POLICY_UPDATE`（含 `before` / `after` 快照）。
- **鉴权与权限**：仅 `Administrator` 角色可调用。
- **限额与约束**：`interval_days` 范围 `1..3650`；`notify_days` 范围 `1..365`；`included_roles` 非空时仅允许 `normal`、`admin`、`enable`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/devices/rotation/policy`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `auto_rotate_enabled` | Body | 否 | `boolean \| null` | 是否启用自动轮换 |
| `interval_days` | Body | 否 | `integer \| null` | 轮换周期（天），范围 `1..3650` |
| `notify_days` | Body | 否 | `integer \| null` | 到期提前通知天数，范围 `1..365` |
| `included_roles` | Body | 否 | `string[] \| null` | 纳入轮换的角色列表，仅允许 `normal`、`admin`、`enable` 且至少包含一个角色 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 更新后生效的完整策略对象（结构同 `GET /api/devices/rotation/policy` 的 `data`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/devices/rotation/policy" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "auto_rotate_enabled": true,
    "interval_days": 90,
    "notify_days": 14,
    "included_roles": ["admin", "normal"]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/devices/rotation/policy",
    json_body={
        'auto_rotate_enabled': True,
        'interval_days': 90,
        'notify_days': 14,
        'included_roles': ["admin", "normal"],
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "auto_rotate_enabled": true,
    "interval_days": 90,
    "notify_days": 14,
    "schedule_hour": 2,
    "schedule_minute": 0,
    "included_roles": ["admin", "normal"],
    "updated_by": "admin",
    "updated_at": "2026-12-29T06:15:00+00:00",
    "next_scheduled_run_at": "2026-12-30T02:00:00+00:00",
    "deployment_defaults": {
      "auto_rotate_enabled": false,
      "interval_days": 90,
      "notify_days": 14
    }
  }
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "Unsupported rotation role(s): superadmin"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `422` | `Unsupported rotation role(s): ...` / `included_roles must contain at least one role` / Pydantic 范围校验错误 | 周期、通知天数越界或角色列表无效 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询即将过期或已过期的设备密码（`GET /api/devices/rotation/expiring`）

### 1. 接口描述
- **功能说明**：扫描全部非退役设备中在指定天数窗口内即将过期或已经过期的账号密码列表，按剩余天数升序排列。
- **鉴权与权限**：仅 `Administrator` 角色可调用。
- **限额与约束**：未传 `days` 时默认采用当前生效策略的 `notify_days`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/devices/rotation/expiring`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `days` | Query | 否 | `integer \| null` | 提前扫描天数窗口；省略时使用生效策略中的 `notify_days` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 到期账号列表，每项含 `id`、`device_id`、`hostname`、`ip_address`、`role`、`password_expires_at`（ISO-8601）、`days_remaining`（`integer`）、`is_expired`（`boolean`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/devices/rotation/expiring?days=30" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/devices/rotation/expiring", params={'days': 30})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "dev-01",
      "device_id": "dev-01",
      "hostname": "sh-dc1-core-sw01",
      "ip_address": "198.51.100.11",
      "role": "admin",
      "password_expires_at": "2027-01-05T02:00:00+00:00",
      "days_remaining": 7,
      "is_expired": false
    }
  ]
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient role permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 单台设备执行密码轮换（`POST /api/devices/{device_id}/rotate-password`）

### 1. 接口描述
- **功能说明**：对指定设备的目标角色账号（`normal` / `admin` / `enable`）自动生成 20 位高强度 CLI 安全随机密码，通过 SSH 执行下发、校验与保存，成功后更新设备/资产密文与凭据库，并记录高危安全审计日志 `PASSWORD_ROTATE`。
- **鉴权与权限**：仅 `Administrator` 角色可调用。
- **限额与约束**：若设备绑定了共享凭据（多台设备共用同一凭据中心条目），本接口会拒绝单机改密并返回 `success: false`（需通过凭据中心同步任务统一改密）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/{device_id}/rotate-password`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |
| `role` | Query | 否 | `string` | 轮换目标账号角色，默认 `"admin"`；可选 `normal`、`admin`、`enable` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：
  - 成功时：`{"success": true, "data": {"success": true, "message": "...", "rotated_at": "...", "expires_at": "..."}}`
  - 业务失败时（HTTP 仍返回 `200 OK`）：`{"success": false, "message": "..."}`

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 轮换是否成功 |
| `data` | `object \| null` | 仅成功时返回，含 `success`、`message`、`rotated_at`（ISO-8601 UTC）、`expires_at`（ISO-8601 UTC） |
| `message` | `string \| null` | 仅失败时返回失败原因（如设备不存在、绑定共享凭据或平台不支持） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/dev-01/rotate-password?role=admin" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/devices/dev-01/rotate-password", params={'role': "admin"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "success": true,
    "message": "Password rotated for sh-dc1-core-sw01",
    "rotated_at": "2026-12-29T06:20:00+00:00",
    "expires_at": "2027-03-29T06:20:00+00:00"
  }
}
```
- **失败响应示例（200 业务失败）**：
```json
{
  "success": false,
  "message": "Device is bound to a credential; change the password from the credential center so all bound devices stay consistent"
}
```

### 6. 业务错误码

| HTTP 状态码 | 响应字段 / 错误说明 | 说明 |
|---|---|---|
| `200` | `success: false`（`Device not found` / 共享凭据限制 / 平台不支持 / SSH 改密失败） | 业务级失败通过响应体 `success: false` 与 `message` 返回并记失败审计 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 启动全量设备批量密码轮换（`POST /api/devices/rotation/rotate-all`）

### 1. 接口描述
- **功能说明**：启动后台多线程批量密码轮换任务（默认并发 5 线程），对全部非退役设备执行指定角色密码轮换，立即返回 `run_id` 供轮询进度，并记录高危安全审计日志 `PASSWORD_ROTATE_ALL`。
- **鉴权与权限**：仅 `Administrator` 角色可调用。
- **限额与约束**：异步执行，进度保存在进程内存中，需通过 `GET /api/devices/rotation/rotate-all/{run_id}/progress` 查询。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/rotation/rotate-all`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `role` | Query | 否 | `string` | 批量轮换目标账号角色，默认 `"admin"`；可选 `normal`、`admin`、`enable` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.run_id` | `string` | 批量轮换任务运行 ID（32 位十六进制 UUID） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/rotation/rotate-all?role=admin" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/devices/rotation/rotate-all", params={'role': "admin"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "run_id": "9f86d081884c7d659a2feaa0c55ad015"
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient role permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询批量密码轮换进度（`GET /api/devices/rotation/rotate-all/{run_id}/progress`）

### 1. 接口描述
- **功能说明**：查询由 `POST /api/devices/rotation/rotate-all` 启动的批量密码轮换任务的实时进度与逐台设备结果。
- **鉴权与权限**：仅 `Administrator` 角色可调用。
- **限额与约束**：任务状态存于进程内存中；若 `run_id` 不存在或服务已重启，返回 `{"success": false, "message": "run not found"}`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/devices/rotation/rotate-all/{run_id}/progress`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `run_id` | Path | 是 | `string` | 批量轮换任务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 找到任务时为 `true`，未找到为 `false` |
| `data` | `object \| null` | 进度快照，含 `run_id`、`role`、`total`（`integer \| null`）、`done`（`integer`）、`rotated`（`integer`）、`failed`（`integer`）、`status`（`starting`/`running`/`completed`）、`started_at`、`finished_at`（完成后）、`results`（`object[]`，每项含 `device_id`、`hostname`、`success`、`message`） |
| `message` | `string \| null` | 未找到任务时返回 `"run not found"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/devices/rotation/rotate-all/9f86d081884c7d659a2feaa0c55ad015/progress" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/devices/rotation/rotate-all/9f86d081884c7d659a2feaa0c55ad015/progress")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "run_id": "9f86d081884c7d659a2feaa0c55ad015",
    "role": "admin",
    "total": 2,
    "done": 2,
    "rotated": 2,
    "failed": 0,
    "status": "completed",
    "started_at": "2026-12-29T06:21:00+00:00",
    "finished_at": "2026-12-29T06:21:18+00:00",
    "results": [
      {"device_id": "dev-01", "hostname": "sh-dc1-core-sw01", "success": true, "message": "Password rotated for sh-dc1-core-sw01"}
    ]
  }
}
```
- **失败响应示例（200 未找到）**：
```json
{
  "success": false,
  "message": "run not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 响应字段 / 错误说明 | 说明 |
|---|---|---|
| `200` | `success: false`, `message: "run not found"` | 指定的 `run_id` 不存在或已随进程重启失效 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 解密查看设备本地账号密码（`GET /api/devices/{device_id}/reveal-password`）

### 1. 接口描述
- **功能说明**：高敏安全接口，供管理员解密查看设备本地存储的指定角色密码（若设备表为空则回退读取关联 `physical_assets` 对应列），并强制写入高危安全审计日志 `PASSWORD_REVEAL`。
- **鉴权与权限**：仅 `Administrator` 角色可调用。
- **限额与约束**：仅支持角色 `normal`、`admin`、`enable`；调用方禁止将返回密码写入前端日志或第三方监控系统。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/devices/{device_id}/reveal-password`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |
| `role` | Query | 否 | `string` | 账号角色，默认 `"admin"`；仅允许 `normal`、`admin`、`enable` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否解密成功 |
| `data` | `object \| null` | 成功时返回 `{"password": "<decrypted_secret>", "role": "<role>"}` |
| `message` | `string \| null` | 失败时返回中文错误说明（非法角色、设备不存在、尚未设置密码或解密失败） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/devices/dev-01/reveal-password?role=admin" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/devices/dev-01/reveal-password", params={'role': "admin"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "password": "<redacted_device_password>",
    "role": "admin"
  }
}
```
- **失败响应示例（200 业务失败）**：
```json
{
  "success": false,
  "message": "该角色 (enable) 尚未设置或轮换密码"
}
```

### 6. 业务错误码

| HTTP 状态码 | 响应字段 / 错误说明 | 说明 |
|---|---|---|
| `200` | `success: false`（`无效的角色类型` / `设备不存在` / `尚未设置或轮换密码` / `密码解密失败，可能密钥不匹配`） | 参数或密文状态异常时通过业务失败体返回 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 记录设备密码复制审计（`POST /api/devices/{device_id}/reveal-password/copy`）

### 1. 接口描述
- **功能说明**：当管理员在控制台复制设备本地密码到剪贴板时，显式写入高危安全审计事件 `PASSWORD_COPY`。
- **鉴权与权限**：仅 `Administrator` 角色可调用。
- **限额与约束**：仅允许角色 `normal`、`admin`、`enable`，且目标设备及对应角色密文必须存在。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/{device_id}/reveal-password/copy`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |
| `role` | Query | 否 | `string` | 复制的账号角色，默认 `"admin"`；仅允许 `normal`、`admin`、`enable` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 审计记录是否写入成功 |
| `message` | `string` | 成功时返回 `"已记录设备本地密码复制审计"`，失败时返回错误说明 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/dev-01/reveal-password/copy?role=admin" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/devices/dev-01/reveal-password/copy", params={'role': "admin"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "已记录设备本地密码复制审计"
}
```
- **失败响应示例（200 业务失败）**：
```json
{
  "success": false,
  "message": "无效的角色类型: guest"
}
```

### 6. 业务错误码

| HTTP 状态码 | 响应字段 / 错误说明 | 说明 |
|---|---|---|
| `200` | `success: false`（`无效的角色类型` / `设备不存在` / `尚未设置或轮换密码`） | 目标角色非法或无可用密文记录 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分页查询 SNMP MIB 模块列表（`GET /api/platform-registry/mibs`）

### 1. 接口描述
- **功能说明**：分页检索本地 SNMP MIB 仓库中的活跃 MIB 模块列表，同时返回解析健康统计与最近一次导入记录；若仓库为空会自动初始化内置标准 MIB。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：`page` 范围 `1..100000`，`page_size` 范围 `10..100`（默认 `40`）；列表自动按已注册平台厂商 + 安全设备厂商 + `Standard` 白名单过滤 LibreNMS 来源模块。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/mibs`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `search` | Query | 否 | `string` | 按 MIB 模块名或文件名模糊匹配，默认 `""`，最大 `128` 字符 |
| `vendor` | Query | 否 | `string` | 按厂商模糊过滤，默认 `""`，最大 `64` 字符 |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，范围 `1..100000` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `40`，范围 `10..100` |
| `status` | Query | 否 | `string` | 解析状态过滤，默认 `""`，最大 `32` 字符；支持 `parsed`、`zero_node`、`failed`、`unresolved_oid` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | MIB 模块摘要列表，每项含 `id`、`name`、`vendor`、`filename`、`file_size`、`node_count`、`source_type`、`source_id`、`source_commit`、`relative_path`、`sha256`、`parse_status`、`parse_error`、`parser_version`、`import_run_id`、`is_active`、`created_at`、`updated_at` |
| `total` | `integer` | 筛选后的模块总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `stats` | `object` | 仓库健康统计，含 `module_count`、`status_counts`、`vendor_counts`、`parsed_module_count`、`zero_node_module_count`、`failed_module_count`、`unresolved_oid_node_count`、`latest_import` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/mibs?vendor=H3C&page=1&page_size=20&status=parsed" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/platform-registry/mibs",
    params={'vendor': "H3C", 'page': 1, 'page_size': 20, 'status': "parsed"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "mib-hh3c-entity-ext",
      "name": "HH3C-ENTITY-EXT-MIB",
      "vendor": "H3C",
      "filename": "HH3C-ENTITY-EXT-MIB",
      "file_size": 142800,
      "node_count": 185,
      "source_type": "librenms",
      "parse_status": "parsed",
      "is_active": 1
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "stats": {
    "module_count": 1,
    "status_counts": {"parsed": 1},
    "vendor_counts": {"H3C": 42, "Standard": 18},
    "parsed_module_count": 1,
    "zero_node_module_count": 0,
    "failed_module_count": 0,
    "unresolved_oid_node_count": 0,
    "latest_import": null
  }
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {"loc": ["query", "page_size"], "msg": "Input should be greater than or equal to 10", "type": "greater_than_equal"}
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 按关键字或 OID 搜索 MIB 符号节点（`GET /api/platform-registry/mibs/nodes/search`）

### 1. 接口描述
- **功能说明**：按符号名称关键字、点分数字 OID 前缀或描述信息快速搜索 MIB OID 节点，并附带基于 ASN.1 `SYNTAX` 推断的推荐采集模式。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：`query` 必选且长度 `1..128`；`limit` 范围 `1..200`（默认 `50`）；厂商范围限定在网络设备厂商、安全设备厂商与 `Standard`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/mibs/nodes/search`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `query` | Query | 是 | `string` | 搜索关键字或数字 OID 前缀（如 `cpu` 或 `1.3.6.1.4.1.25506`），长度 `1..128` |
| `vendor` | Query | 否 | `string` | 精确厂商过滤，默认 `""`，最大 `64` 字符 |
| `mib_id` | Query | 否 | `string` | 限定在单个 MIB 模块 ID 内搜索，默认 `""`，最大 `64` 字符 |
| `limit` | Query | 否 | `integer` | 最大返回条数，默认 `50`，范围 `1..200` |
| `scope` | Query | 否 | `string` | 搜索范围，默认 `"all"`（匹配节点名、描述与模块名）；传 `"node"` 仅匹配节点名或 OID 前缀，最大 `16` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 匹配的节点列表，每项含 `id`、`mib_id`、`mib_name`、`vendor`、`source_type`、`node_name`、`oid`、`syntax_type`、`access_type`、`status`、`description`、`recommended_mode`、`recommended_counter_bits`（仅 Counter 类） |
| `total` | `integer` | 本次返回的节点数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/mibs/nodes/search?query=hh3cEntityExtCpuUsage&vendor=H3C&limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/platform-registry/mibs/nodes/search",
    params={'query': "hh3cEntityExtCpuUsage", 'vendor': "H3C", 'limit': 20},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "node-1001",
      "mib_id": "mib-hh3c-entity-ext",
      "mib_name": "HH3C-ENTITY-EXT-MIB",
      "vendor": "H3C",
      "source_type": "librenms",
      "node_name": "hh3cEntityExtCpuUsage",
      "oid": "1.3.6.1.4.1.25506.2.6.1.1.1.1.6",
      "syntax_type": "Integer32",
      "access_type": "read-only",
      "status": "current",
      "description": "The CPU usage for this entity.",
      "recommended_mode": "direct_value"
    }
  ],
  "total": 1
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {"loc": ["query", "query"], "msg": "Field required", "type": "missing"}
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 分页浏览公共/私有 MIB 符号节点（`GET /api/platform-registry/mibs/nodes`）

### 1. 接口描述
- **功能说明**：按 `public`（RFC/Standard 公共标准 MIB）或 `private`（厂商私有企业 MIB）分类分页浏览 OID 符号节点，并返回当前分类下可用的厂商列表。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：`category` 仅允许 `public` 或 `private`（默认 `public`）；`page` 范围 `1..100000`，`page_size` 范围 `10..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/mibs/nodes`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 搜索关键字或 OID 前缀，默认 `""`，最大 `128` 字符 |
| `category` | Query | 否 | `string` | 节点分类，默认 `"public"`；枚举：`public`、`private` |
| `vendor` | Query | 否 | `string` | 厂商过滤（通常在 `category=private` 时使用），默认 `""`，最大 `64` 字符 |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，范围 `1..100000` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `10..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object[]` | 当前页 MIB 节点列表 |
| `total` | `integer` | 符合筛选条件的总节点数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `category` | `string` | 请求的分类（`public` / `private`） |
| `vendor` | `string` | 当前厂商过滤值 |
| `vendors` | `string[]` | 当前分类下可选厂商列表 |
| `query` | `string` | 归一化后的查询关键字 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/mibs/nodes?category=private&vendor=Huawei&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/platform-registry/mibs/nodes",
    params={'category': "private", 'vendor': "Huawei", 'page': 1, 'page_size': 20},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "node-2001",
      "mib_id": "mib-huawei-entity-extent",
      "mib_name": "HUAWEI-ENTITY-EXTENT-MIB",
      "vendor": "Huawei",
      "node_name": "hwEntityCpuUsage",
      "oid": "1.3.6.1.4.1.2011.5.25.31.1.1.1.1.5",
      "syntax_type": "Integer32",
      "recommended_mode": "direct_value"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "category": "private",
  "vendor": "Huawei",
  "vendors": ["Cisco", "H3C", "Huawei"],
  "query": ""
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {"loc": ["query", "category"], "msg": "Input should be 'public' or 'private'", "type": "literal_error"}
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 触发本地 LibreNMS MIB 与规则同步（`POST /api/platform-registry/mibs/sync-librenms`）

### 1. 接口描述
- **功能说明**：在后台异步解析并导入项目内置 LibreNMS 绑定包中的 MIB 定义与 OS 采集规则到本地数据库；若已有同步任务正在运行，则直接返回当前运行状态而不重复启动。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：仅接受已在平台注册的厂商名称（自动追加 `Standard`）；不传 `vendors` 时同步全部已注册平台厂商并退役范围外旧 LibreNMS 模块。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/mibs/sync-librenms`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vendors` | Query | 否 | `string` | 逗号分隔的已注册平台厂商列表，默认 `""`（空表示全量已注册厂商 + `Standard`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `message` | `string` | 启动提示或已在运行提示 |
| `vendor_scope` | `string[] \| null` | 本次同步的目标厂商范围（已在运行时省略） |
| `state` | `object` | 当前后台同步状态，含 `running`（`boolean`）、`progress`（`string`）、`run_id`（`string \| null`）、`started_at`（`number \| null`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/mibs/sync-librenms?vendors=H3C,Huawei" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/platform-registry/mibs/sync-librenms",
    params={'vendors': "H3C,Huawei"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "Project-local LibreNMS MIB indexing started for registered platform vendors",
  "vendor_scope": ["H3C", "Huawei", "Standard"],
  "state": {
    "running": false,
    "progress": "idle",
    "run_id": null,
    "started_at": null
  }
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "LibreNMS MIB sync only accepts vendors registered in the platform"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `400` | `LibreNMS MIB sync only accepts vendors registered in the platform` | `vendors` 包含未在平台注册的厂商 |
| `409` | `No platform vendors are registered for LibreNMS MIB synchronization` | 平台尚未注册任何可同步的厂商 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 LibreNMS MIB 同步状态（`GET /api/platform-registry/mibs/sync-librenms/status`）

### 1. 接口描述
- **功能说明**：获取后台 LibreNMS MIB 同步任务的实时状态、最近执行结果、MIB 仓库健康统计与已导入 LibreNMS OS 规则总数。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/mibs/sync-librenms/status`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.running` | `boolean` | 同步任务是否正在运行 |
| `data.progress` | `string` | 当前阶段或完成摘要文本 |
| `data.run_id` | `string \| null` | 最近一次运行 ID |
| `data.started_at` | `number \| null` | 启动时间戳（Unix 秒） |
| `data.last_result` | `object \| null` | 最近一次完成结果（含导入 MIB/节点/规则统计或错误） |
| `data.repository` | `object` | 当前 MIB 仓库统计摘要 |
| `data.librenms_rule_count` | `integer` | 数据库中 `snmp_librenms_rules` 规则总数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/mibs/sync-librenms/status" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/platform-registry/mibs/sync-librenms/status")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "running": false,
    "progress": "Finished: 120 MIBs imported, 18450 OID nodes, 64 LibreNMS OS rules",
    "run_id": "run-20261229-01",
    "started_at": 1798524000.0,
    "repository": {
      "module_count": 120,
      "parsed_module_count": 118,
      "zero_node_module_count": 2,
      "failed_module_count": 0,
      "unresolved_oid_node_count": 0
    },
    "librenms_rule_count": 64
  }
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

## 重置内置标准 SNMP MIB 模块（`POST /api/platform-registry/mibs/reset-builtin`）

### 1. 接口描述
- **功能说明**：重新加载并覆盖恢复平台内置的标准 SNMP MIB 模块及其 OID 符号节点。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：同步执行并返回重新加载的内置 MIB 数量。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/mibs/reset-builtin`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `message` | `string` | 成功提示文本 |
| `count` | `integer` | 重新加载的内置 MIB 模块数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/mibs/reset-builtin" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/platform-registry/mibs/reset-builtin")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "Successfully reloaded 12 built-in MIB modules",
  "count": 12
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient role permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取单个 SNMP MIB 模块详情（`GET /api/platform-registry/mibs/{mib_id}`）

### 1. 接口描述
- **功能说明**：按 MIB ID 获取单个活跃 MIB 模块的完整元数据、模块描述以及其包含的全部 OID 符号节点清单和已解析/未解析节点计数。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：仅返回 `is_active = 1` 的模块，不存在返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/mibs/{mib_id}`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `mib_id` | Path | 是 | `string` | MIB 模块 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 模块详情，含 `id`、`name`、`vendor`、`filename`、`file_size`、`node_count`、`source_type`、`description`、`source_id`、`source_commit`、`relative_path`、`sha256`、`parse_status`、`parse_error`、`parser_version`、`import_run_id`、`module_oid`、`is_active`、`created_at`、`updated_at`、`resolved_node_count`、`unresolved_node_count` 及 `nodes`（`object[]`，每项含 `id`、`node_name`、`oid`、`parent_oid`、`syntax_type`、`access_type`、`status`、`description`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/mibs/mib-hh3c-entity-ext" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/platform-registry/mibs/mib-hh3c-entity-ext")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "mib-hh3c-entity-ext",
    "name": "HH3C-ENTITY-EXT-MIB",
    "vendor": "H3C",
    "filename": "HH3C-ENTITY-EXT-MIB",
    "node_count": 2,
    "resolved_node_count": 2,
    "unresolved_node_count": 0,
    "nodes": [
      {
        "id": "node-1001",
        "node_name": "hh3cEntityExtCpuUsage",
        "oid": "1.3.6.1.4.1.25506.2.6.1.1.1.1.6",
        "parent_oid": "1.3.6.1.4.1.25506.2.6.1.1.1.1",
        "syntax_type": "Integer32",
        "access_type": "read-only",
        "status": "current",
        "description": "The CPU usage for this entity."
      }
    ]
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "MIB module not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `404` | `MIB module not found` | 指定 MIB 模块不存在或未激活 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除 SNMP MIB 模块（`DELETE /api/platform-registry/mibs/{mib_id}`）

### 1. 接口描述
- **功能说明**：从本地 MIB 仓库永久删除指定的 MIB 模块记录。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：模块不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/platform-registry/mibs/{mib_id}`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `mib_id` | Path | 是 | `string` | 待删除的 MIB 模块 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `message` | `string` | 固定返回 `"MIB module deleted"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/platform-registry/mibs/mib-custom-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/platform-registry/mibs/mib-custom-01")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "MIB module deleted"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "MIB module not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `404` | `MIB module not found` | 指定 MIB 模块不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行单设备 SNMP 连通性与规则探测（`POST /api/devices/{device_id}/snmp-test`）

### 1. 接口描述
- **功能说明**：使用已纳管设备绑定的 SNMP 凭据执行受控的 LibreNMS 固定规则集实时探测，返回设备 SNMP 系统标识（`sys_name` / `sys_descr` / `sys_object_id`）、匹配的绑定规则元数据及可信硬件传感器列表。
- **鉴权与权限**：需 `Operator` 及以上角色，并满足目标设备 `asset:view` 租户/站点/设备组数据范围（`Administrator` 跳过范围限制）。
- **限额与约束**：仅采用内置固定 LibreNMS 规则集（`collection_mode="pinned_librenms_rule_diagnostic"`），不接受自定义 OID 或临时明文凭据。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/devices/{device_id}/snmp-test`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标已纳管设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功读取到任一 SNMP 系统标识字段 |
| `ip` | `string` | 设备管理 IP |
| `sys_name` | `string` | SNMP `sysName` |
| `sys_descr` | `string` | SNMP `sysDescr` |
| `sys_object_id` | `string` | SNMP `sysObjectID` |
| `response_ms` | `number \| null` | 响应耗时毫秒（当前固定返回 `null`） |
| `error` | `string \| null` | 不可达时返回 `"No SNMP system identity was returned"`，否则 `null` |
| `hardware_metrics` | `object` | 兼容保留字段，当前为 `{}` |
| `metric_details` | `object` | 兼容保留字段，当前为 `{}` |
| `hardware_collection_status` | `string` | 规则探测状态 |
| `snmp_discovery_status` | `string` | 规则匹配状态：`matched` 或 `unsupported` |
| `collection_mode` | `string` | 固定为 `"pinned_librenms_rule_diagnostic"` |
| `rule` | `object \| null` | 匹配并校验通过的 LibreNMS 绑定规则对象 |
| `rule_source_path` | `string` | 规则源文件路径 |
| `rule_source_commit` | `string` | 规则源提交 SHA |
| `sensor_count` | `integer` | 可信硬件传感器数量 |
| `sensors` | `object[]` | 可信硬件传感器列表 |
| `category_results` | `object[]` | 分类探测结果明细 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/devices/dev-01/snmp-test" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/devices/dev-01/snmp-test")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "ip": "198.51.100.11",
  "sys_name": "sh-dc1-core-sw01",
  "sys_descr": "H3C Comware Platform Software",
  "sys_object_id": "1.3.6.1.4.1.25506.1.1234",
  "response_ms": null,
  "error": null,
  "hardware_metrics": {},
  "metric_details": {},
  "hardware_collection_status": "matched",
  "snmp_discovery_status": "matched",
  "collection_mode": "pinned_librenms_rule_diagnostic",
  "rule": {"os": "comware", "source_path": "includes/definitions/comware.yaml", "source_commit": "abc1234"},
  "rule_source_path": "includes/definitions/comware.yaml",
  "rule_source_commit": "abc1234",
  "sensor_count": 4,
  "sensors": [],
  "category_results": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Device not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 缺少目标设备 `asset:view` 权限或跨租户 |
| `404` | `Device not found` | 目标设备不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 按管理 IP 解析 SNMP 诊断目标设备（`GET /api/platform-registry/snmp-walk-target`）

### 1. 接口描述
- **功能说明**：根据管理 IP 精确查找唯一的已纳管设备，返回 `device_id`、`hostname` 与归一化 `ip`，供后续受控 SNMP 诊断接口使用。
- **鉴权与权限**：需 `Operator` 及以上角色，并校验匹配设备的 `asset:view` 数据范围。
- **限额与约束**：仅当 IP 唯一匹配 1 台纳管设备时成功；匹配多台设备返回 `409 DEVICE_IP_AMBIGUOUS`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/snmp-walk-target`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `ip` | Query | 是 | `string` | 目标设备管理 IP 地址，长度 `1..128` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.ip` | `string` | 设备管理 IP |
| `data.device_id` | `string` | 唯一匹配的纳管设备 ID |
| `data.hostname` | `string` | 设备主机名 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/snmp-walk-target?ip=198.51.100.11" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/platform-registry/snmp-walk-target", params={'ip': "198.51.100.11"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "ip": "198.51.100.11",
    "device_id": "dev-01",
    "hostname": "sh-dc1-core-sw01"
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "DEVICE_IP_AMBIGUOUS",
    "message": "IP resolves to more than one managed device"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 匹配设备超出当前用户授权范围 |
| `404` | `DEVICE_NOT_FOUND` | 该 IP 未关联任何已纳管设备 |
| `409` | `DEVICE_IP_AMBIGUOUS` | 该 IP 命中了多台纳管设备，存在歧义 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行 LibreNMS 固定规则实时诊断（`POST /api/platform-registry/snmp-librenms-rule-test`）

### 1. 接口描述
- **功能说明**：对已纳管设备运行内置 LibreNMS 规则集探测，返回匹配状态、系统标识、规则来源路径/提交版本及可信硬件传感器明细。
- **鉴权与权限**：需 `Operator` 及以上角色，并校验目标设备 `asset:view` 范围。
- **限额与约束**：请求体严格仅允许唯一字段 `device_id`；携带任何自定义 OID、目标 IP 或临时凭据字段均直接返回 `400 MANUAL_OID_PROBE_DISABLED`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/snmp-librenms-rule-test`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 已纳管设备 ID（请求体不得包含其他字段） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 是否成功匹配可信 LibreNMS 规则 |
| `data.status` | `string` | 探测状态 |
| `data.message` | `string` | 诊断原因或说明 |
| `data.identity` | `object` | SNMP 系统标识字典（`sys_name`、`sys_descr`、`sys_object_id` 等） |
| `data.rule` | `object \| null` | 匹配的规则详情 |
| `data.rule_source_path` | `string` | 规则源文件路径 |
| `data.rule_source_commit` | `string` | 规则源提交 SHA |
| `data.sensor_count` | `integer` | 可信传感器数量 |
| `data.sensors` | `object[]` | 可信传感器列表 |
| `data.category_results` | `object[]` | 分类探测结果 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/snmp-librenms-rule-test" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_id": "dev-01"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/platform-registry/snmp-librenms-rule-test",
    json_body={'device_id': "dev-01"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "status": "matched",
    "message": "",
    "identity": {"sys_name": "sh-dc1-core-sw01", "sys_object_id": "1.3.6.1.4.1.25506.1.1234"},
    "rule": {"os": "comware", "source_path": "includes/definitions/comware.yaml", "source_commit": "abc1234"},
    "rule_source_path": "includes/definitions/comware.yaml",
    "rule_source_commit": "abc1234",
    "sensor_count": 2,
    "sensors": [],
    "category_results": []
  }
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "MANUAL_OID_PROBE_DISABLED",
    "message": "Only a managed device_id is accepted; custom OIDs and target credentials are disabled."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `400` | `MANUAL_OID_PROBE_DISABLED` | 请求体未仅提供有效 `device_id` 或夹带自定义 OID/凭据参数 |
| `403` | `RESOURCE_SCOPE_DENIED` | 设备越权 |
| `404` | `DEVICE_NOT_FOUND` | 纳管设备不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 诊断本地 SNMP 硬件发现库存（`POST /api/platform-registry/snmp-hardware-discovery-test`）

### 1. 接口描述
- **功能说明**：只读诊断 Nexora 本地已持久化的 SNMP 硬件发现能力与传感器库存（不联系外部实例，不触发即时网络抓取），返回硬件传感器、处理器、内存池、无线传感器、采集新鲜度及指标分组汇总。
- **鉴权与权限**：需 `Operator` 及以上角色，并校验目标设备 `asset:view` 范围。
- **限额与约束**：请求体严格仅允许唯一字段 `device_id`；单次最多展开 `2000` 条传感器记录（超出部分在 `omitted_sensor_count` 中体现）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/snmp-hardware-discovery-test`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 已纳管设备 ID（请求体不得包含其他字段） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.source` | `string` | 固定为 `"nexora_snmp"` |
| `data.state` | `string` | 库存状态：`available`、`metadata_only`、`pending`、`no_native_hardware_data`、`unavailable` |
| `data.message` | `string` | 中文状态说明 |
| `data.generated_at` | `string` | 诊断生成时间（ISO-8601 UTC） |
| `data.matched_device_id` | `string` | 匹配的设备 ID |
| `data.matched_hostname` | `string` | 匹配的主机名 |
| `data.binding` | `object \| null` | 兼容字段，本地采集固定为 `null` |
| `data.engine` | `object` | 本地采集引擎元数据（`name`、`version`、`health_state` 等） |
| `data.identity` | `object` | 设备标识信息（`hostname`、`display`、`os`、`version`、`hardware`、`sysObjectID`） |
| `data.collection` | `object` | 采集状态与周期（`engine_status`、`sample_status`、`last_discovered`、`last_polled`、`poll_interval_seconds`、`stale_after_seconds` 等） |
| `data.capabilities` | `object[]` | 硬件发现能力记录列表 |
| `data.hardware_sensors` | `object[]` | 非 CPU/内存类硬件传感器列表 |
| `data.processor_sensors` | `object[]` | 处理器利用率传感器列表 |
| `data.memory_pools` | `object[]` | 内存池传感器列表 |
| `data.wireless_sensors` | `object[]` | 无线相关传感器列表 |
| `data.sensor_count` | `integer` | 返回的传感器总数 |
| `data.active_sensor_count` | `integer` | 活跃且当前存在的传感器数 |
| `data.omitted_sensor_count` | `integer` | 因 2000 行截断而省略的传感器数 |
| `data.metric_summary` | `object[]` | 按 `(source_type, component_class)` 分组的指标可用性汇总 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/snmp-hardware-discovery-test" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_id": "dev-01"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/platform-registry/snmp-hardware-discovery-test",
    json_body={'device_id': "dev-01"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "source": "nexora_snmp",
    "state": "available",
    "message": "已读取 Nexora 本地 LibreNMS 规则驱动的 SNMP 硬件库存",
    "generated_at": "2026-12-29T06:25:00+00:00",
    "matched_device_id": "dev-01",
    "matched_hostname": "sh-dc1-core-sw01",
    "binding": null,
    "sensor_count": 6,
    "active_sensor_count": 6,
    "omitted_sensor_count": 0,
    "capabilities": [],
    "hardware_sensors": [],
    "processor_sensors": [],
    "memory_pools": [],
    "wireless_sensors": [],
    "metric_summary": []
  }
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "DEVICE_ID_REQUIRED",
    "message": "A managed device_id is required"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `400` | `DEVICE_ID_REQUIRED` | 请求体缺少有效 `device_id` 或包含多余字段 |
| `403` | `RESOURCE_SCOPE_DENIED` | 设备越权 |
| `404` | `DEVICE_NOT_FOUND` | 纳管设备不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 诊断设备 4 阶段 SNMP 采集健康度（`POST /api/platform-registry/snmp-scrape-health-diagnostic`）

### 1. 接口描述
- **功能说明**：从时序库 VictoriaMetrics 查询指定设备的 `network_snmp` 抓取指标，输出 4 个阶段（网络与认证连通、单包响应与链路、整表采集与数据量、采集器引擎压力）的中文瓶颈诊断结论与可操作排查建议。
- **鉴权与权限**：需 `Operator` 及以上角色，并校验目标设备 `asset:view` 范围。
- **限额与约束**：请求体严格仅允许字符串类型字段 `device_id`；若 VictoriaMetrics 不可用或设备尚未下发采集计划，分别返回 `status="unavailable"` 或 `status="not_scheduled"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/snmp-scrape-health-diagnostic`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 已纳管设备 ID（必须为非空字符串且不得包含其他字段） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.device_id` | `string` | 设备 ID |
| `data.hostname` | `string` | 主机名 |
| `data.ip_address` | `string` | 管理 IP |
| `data.status` | `string` | 综合级别：`ok`、`warn`、`error`、`not_scheduled`、`unavailable` |
| `data.message` | `string` | 一句话诊断摘要 |
| `data.stages` | `object[]` | 4 阶段明细，每项含 `stage_no`（`1..4`）、`key`、`title`、`status`、`summary`、`metric_text` |
| `data.verdict` | `object \| null` | 瓶颈定位与排查步骤，含 `level`、`bottleneck_stage`（`integer \| null`）、`headline`、`plain_reason`、`steps`（`string[]`） |
| `data.modules` | `object[]` | 各 SNMP 采集模块指标（`module`、`module_label`、`up`、`duration_s`、`timeout_s`、`timeout_ratio_pct`、`samples`、`response_bytes`、`availability_1h_pct`） |
| `data.engine` | `object` | 采集引擎全局指标（`packet_rtt_p95_s`、`collection_p95_s`、`udp_retry_pct`、`in_flight`、`max_scrape_size_errors_1h`、`walk_fallbacks_1h`、`walk_truncated_1h`） |
| `data.evaluated_at` | `string` | 评估时间（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/snmp-scrape-health-diagnostic" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_id": "dev-01"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/platform-registry/snmp-scrape-health-diagnostic",
    json_body={'device_id': "dev-01"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "device_id": "dev-01",
    "hostname": "sh-dc1-core-sw01",
    "ip_address": "198.51.100.11",
    "status": "ok",
    "message": "全部 4 个阶段均健康，采集速度正常（最慢 0.84s）",
    "stages": [
      {"stage_no": 1, "key": "connectivity", "title": "网络与认证连通", "status": "ok", "summary": "全部 2 个采集模块均正常连通并通过 SNMP 认证。", "metric_text": "在线 2 / 2 模块"}
    ],
    "verdict": {
      "level": "ok",
      "bottleneck_stage": null,
      "headline": "全部 4 个阶段均健康，采集速度正常（最慢 0.84s）",
      "plain_reason": "该设备下 2 个 SNMP 采集模块全部在线，耗时远低于超时上限，近 1 小时可用率 100.0%。",
      "steps": ["当前无需额外排查；如需查看更长周期趋势，可打开「监控大盘 → 05 SNMP 采集健康」并按站点/设备名筛选。"]
    },
    "modules": [
      {"module": "generic_ifmib_interface_core", "module_label": "通用接口高频核心 (IF-MIB Core)", "up": 1, "duration_s": 0.84, "timeout_s": 30.0, "timeout_ratio_pct": 2.8, "samples": 420, "response_bytes": 38400, "availability_1h_pct": 100.0}
    ],
    "engine": {"packet_rtt_p95_s": 0.012, "collection_p95_s": 0.9, "udp_retry_pct": 0.0, "in_flight": 4.0, "max_scrape_size_errors_1h": 0.0, "walk_fallbacks_1h": 0.0, "walk_truncated_1h": 0.0},
    "evaluated_at": "2026-12-29T06:28:00+00:00"
  }
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "DEVICE_ID_REQUIRED",
    "message": "Only a managed device_id is accepted for this diagnostic."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `400` | `DEVICE_ID_REQUIRED` | 请求体未仅提供字符串类型的 `device_id` |
| `403` | `RESOURCE_SCOPE_DENIED` | 设备越权 |
| `404` | `DEVICE_NOT_FOUND` | 纳管设备不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行 SNMP 系统信息与 LLDP 邻居实时探测（`POST /api/platform-registry/snmp-system-lldp-test`）

### 1. 接口描述
- **功能说明**：使用已纳管设备绑定的 SNMP 凭据，实时并行读取标准 `MIB-2 system` 标量（`sysName`、`sysDescr`、`sysObjectID`、`sysUpTime`、`sysLocation`、`sysContact`）与 LLDP 邻居表，返回综合探测状态与明细。
- **鉴权与权限**：需 `Operator` 及以上角色，并校验目标设备 `asset:view` 范围。
- **限额与约束**：请求体严格仅允许字符串类型字段 `device_id`；每次标量读取与 LLDP Walk 受 `SNMP_COLLECTION_TIMEOUT_SECONDS` 超时保护；未绑定可用 SNMP 凭据时返回 `data.status="unsupported"`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/snmp-system-lldp-test`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 已纳管设备 ID（必须为非空字符串且不得包含其他字段） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data.device_id` | `string` | 设备 ID |
| `data.hostname` | `string` | 主机名 |
| `data.host` | `string` | 实际探测的 SNMP 主机 IP |
| `data.version` | `string \| null` | SNMP 版本（`1` / `2c` / `3` / `null`） |
| `data.status` | `string` | 综合探测状态：`success`、`partial`、`unsupported`、`failed` |
| `data.system_info` | `object` | 系统标量字段：`sys_name`、`sys_descr`、`sys_object_id`、`sys_uptime`、`uptime`、`uptime_seconds`、`sys_location`、`sys_contact`（未取到为 `null`） |
| `data.lldp` | `object` | LLDP 结果，含 `status`（`success`/`partial`/`unsupported`/`failed`）、`neighbors`（`object[]`）、`truncated_oids`（`string[]`）、`max_rows`（`integer \| null`）、`message`（`string`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/snmp-system-lldp-test" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_id": "dev-01"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/platform-registry/snmp-system-lldp-test",
    json_body={'device_id': "dev-01"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "device_id": "dev-01",
    "hostname": "sh-dc1-core-sw01",
    "host": "198.51.100.11",
    "version": "2c",
    "status": "success",
    "system_info": {
      "sys_name": "sh-dc1-core-sw01",
      "sys_descr": "H3C Comware Platform Software",
      "sys_object_id": "1.3.6.1.4.1.25506.1.1234",
      "sys_uptime": "12345600",
      "uptime": "1d 10h 17m 36s",
      "uptime_seconds": 123456,
      "sys_location": "SH-DC1-A01",
      "sys_contact": "netops@example.com"
    },
    "lldp": {
      "status": "success",
      "neighbors": [{"local_port": "GE1/0/1", "remote_sys_name": "sh-dc1-agg-sw01", "remote_port": "GE1/0/48"}],
      "truncated_oids": [],
      "max_rows": null,
      "message": ""
    }
  }
}
```
- **失败响应示例（400）**：
```json
{
  "detail": {
    "code": "DEVICE_ID_REQUIRED",
    "message": "Only a managed device_id is accepted for this diagnostic."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `400` | `DEVICE_ID_REQUIRED` | 请求体未仅提供字符串类型的 `device_id` |
| `403` | `RESOURCE_SCOPE_DENIED` | 设备越权 |
| `404` | `DEVICE_NOT_FOUND` | 纳管设备不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询自定义 SNMP 指标配置（已下线）（`GET /api/platform-registry/snmp-metric-profiles`）

### 1. 接口描述
- **功能说明**：历史自定义 SNMP 指标配置查询入口，已永久退役；当前采集仅使用固定绑定 LibreNMS 规则集，调用本接口恒返回 `410 Gone`。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：已下线接口；请改用 `POST /api/platform-registry/snmp-librenms-rule-test` 进行规则诊断。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/snmp-metric-profiles`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：无（本接口恒返回 `410 Gone`）。
- **响应头**：标准 JSON 响应头。
- **响应体**：错误详情 `{"detail": {"code": "LIBRENMS_RULES_ONLY", "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."}}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/snmp-metric-profiles" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/platform-registry/snmp-metric-profiles")
print(result)
```
- **成功响应示例**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```
- **失败响应示例（410）**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `410` | `LIBRENMS_RULES_ONLY` | 自定义 SNMP 指标配置能力已下线，仅支持内置 LibreNMS 规则集 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建自定义 SNMP 指标配置（已下线）（`POST /api/platform-registry/snmp-metric-profiles`）

### 1. 接口描述
- **功能说明**：历史自定义 SNMP 指标配置创建入口，已永久退役，恒返回 `410 Gone`。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：已下线接口；采集仅使用内置 LibreNMS 规则集。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/snmp-metric-profiles`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数
无有效输入参数（接口已下线）。

### 4. 输出参数
- **成功状态码**：无（恒返回 `410 Gone`）。
- **响应头**：标准 JSON 响应头。
- **响应体**：返回 `410` `LIBRENMS_RULES_ONLY` 退役响应。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/snmp-metric-profiles" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/platform-registry/snmp-metric-profiles")
print(result)
```
- **成功响应示例**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```
- **失败响应示例（410）**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `410` | `LIBRENMS_RULES_ONLY` | 自定义 SNMP 指标配置能力已下线 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新自定义 SNMP 指标配置（已下线）（`PUT /api/platform-registry/snmp-metric-profiles`）

### 1. 接口描述
- **功能说明**：历史自定义 SNMP 指标配置更新入口，已永久退役，恒返回 `410 Gone`。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：已下线接口；采集仅使用内置 LibreNMS 规则集。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/platform-registry/snmp-metric-profiles`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数
无有效输入参数（接口已下线）。

### 4. 输出参数
- **成功状态码**：无（恒返回 `410 Gone`）。
- **响应头**：标准 JSON 响应头。
- **响应体**：返回 `410` `LIBRENMS_RULES_ONLY` 退役响应。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/platform-registry/snmp-metric-profiles" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put("/api/platform-registry/snmp-metric-profiles")
print(result)
```
- **成功响应示例**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```
- **失败响应示例（410）**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `410` | `LIBRENMS_RULES_ONLY` | 自定义 SNMP 指标配置能力已下线 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除自定义 SNMP 指标配置（已下线）（`DELETE /api/platform-registry/snmp-metric-profiles`）

### 1. 接口描述
- **功能说明**：历史自定义 SNMP 指标配置删除入口，已永久退役，恒返回 `410 Gone`。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：已下线接口；采集仅使用内置 LibreNMS 规则集。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/platform-registry/snmp-metric-profiles`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数
无有效输入参数（接口已下线）。

### 4. 输出参数
- **成功状态码**：无（恒返回 `410 Gone`）。
- **响应头**：标准 JSON 响应头。
- **响应体**：返回 `410` `LIBRENMS_RULES_ONLY` 退役响应。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/platform-registry/snmp-metric-profiles" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/platform-registry/snmp-metric-profiles")
print(result)
```
- **成功响应示例**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```
- **失败响应示例（410）**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `410` | `LIBRENMS_RULES_ONLY` | 自定义 SNMP 指标配置能力已下线 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询自定义 SNMP 指标配置子路径（已下线）（`GET /api/platform-registry/snmp-metric-profiles/{legacy_path:path}`）

### 1. 接口描述
- **功能说明**：拦截所有旧版自定义 SNMP 指标配置子路径的 `GET` 请求，已永久退役并恒返回 `410 Gone`。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：已下线接口；请改用内置 LibreNMS 规则集。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/snmp-metric-profiles/{legacy_path:path}`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `legacy_path` | Path | 是 | `string` | 旧版子路径（可含 `/` 分隔符） |

### 4. 输出参数
- **成功状态码**：无（恒返回 `410 Gone`）。
- **响应头**：标准 JSON 响应头。
- **响应体**：返回 `410` `LIBRENMS_RULES_ONLY` 退役响应。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/snmp-metric-profiles/prof-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/platform-registry/snmp-metric-profiles/prof-01")
print(result)
```
- **成功响应示例**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```
- **失败响应示例（410）**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `410` | `LIBRENMS_RULES_ONLY` | 自定义 SNMP 指标配置子路径已下线 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 提交自定义 SNMP 指标配置子路径（已下线）（`POST /api/platform-registry/snmp-metric-profiles/{legacy_path:path}`）

### 1. 接口描述
- **功能说明**：拦截所有旧版自定义 SNMP 指标配置子路径的 `POST` 请求，已永久退役并恒返回 `410 Gone`。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：已下线接口；请改用内置 LibreNMS 规则集。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/snmp-metric-profiles/{legacy_path:path}`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `legacy_path` | Path | 是 | `string` | 旧版子路径（可含 `/` 分隔符） |

### 4. 输出参数
- **成功状态码**：无（恒返回 `410 Gone`）。
- **响应头**：标准 JSON 响应头。
- **响应体**：返回 `410` `LIBRENMS_RULES_ONLY` 退役响应。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/snmp-metric-profiles/prof-01/apply" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/platform-registry/snmp-metric-profiles/prof-01/apply")
print(result)
```
- **成功响应示例**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```
- **失败响应示例（410）**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `410` | `LIBRENMS_RULES_ONLY` | 自定义 SNMP 指标配置子路径已下线 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新自定义 SNMP 指标配置子路径（已下线）（`PUT /api/platform-registry/snmp-metric-profiles/{legacy_path:path}`）

### 1. 接口描述
- **功能说明**：拦截所有旧版自定义 SNMP 指标配置子路径的 `PUT` 请求，已永久退役并恒返回 `410 Gone`。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：已下线接口；请改用内置 LibreNMS 规则集。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/platform-registry/snmp-metric-profiles/{legacy_path:path}`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `legacy_path` | Path | 是 | `string` | 旧版子路径（可含 `/` 分隔符） |

### 4. 输出参数
- **成功状态码**：无（恒返回 `410 Gone`）。
- **响应头**：标准 JSON 响应头。
- **响应体**：返回 `410` `LIBRENMS_RULES_ONLY` 退役响应。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/platform-registry/snmp-metric-profiles/prof-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put("/api/platform-registry/snmp-metric-profiles/prof-01")
print(result)
```
- **成功响应示例**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```
- **失败响应示例（410）**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `410` | `LIBRENMS_RULES_ONLY` | 自定义 SNMP 指标配置子路径已下线 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除自定义 SNMP 指标配置子路径（已下线）（`DELETE /api/platform-registry/snmp-metric-profiles/{legacy_path:path}`）

### 1. 接口描述
- **功能说明**：拦截所有旧版自定义 SNMP 指标配置子路径的 `DELETE` 请求，已永久退役并恒返回 `410 Gone`。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：已下线接口；请改用内置 LibreNMS 规则集。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/platform-registry/snmp-metric-profiles/{legacy_path:path}`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `legacy_path` | Path | 是 | `string` | 旧版子路径（可含 `/` 分隔符） |

### 4. 输出参数
- **成功状态码**：无（恒返回 `410 Gone`）。
- **响应头**：标准 JSON 响应头。
- **响应体**：返回 `410` `LIBRENMS_RULES_ONLY` 退役响应。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/platform-registry/snmp-metric-profiles/prof-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/platform-registry/snmp-metric-profiles/prof-01")
print(result)
```
- **成功响应示例**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```
- **失败响应示例（410）**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP metric profiles are retired; collection uses only the pinned LibreNMS rule bundle."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `410` | `LIBRENMS_RULES_ONLY` | 自定义 SNMP 指标配置子路径已下线 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取本地 SNMP 型号预设列表（已下线）（`GET /api/platform-registry/mibs/presets/models`）

### 1. 接口描述
- **功能说明**：历史本地 SNMP 型号预设查询入口，已永久退役并恒返回 `410 Gone`。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：已下线接口；请改用 `POST /api/platform-registry/snmp-librenms-rule-test`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/mibs/presets/models`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：无（恒返回 `410 Gone`）。
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"detail": {"code": "LIBRENMS_RULES_ONLY", "message": "Local SNMP model presets are retired; use the pinned LibreNMS rule diagnostic."}}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/mibs/presets/models" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/platform-registry/mibs/presets/models")
print(result)
```
- **成功响应示例**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Local SNMP model presets are retired; use the pinned LibreNMS rule diagnostic."
  }
}
```
- **失败响应示例（410）**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Local SNMP model presets are retired; use the pinned LibreNMS rule diagnostic."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `410` | `LIBRENMS_RULES_ONLY` | 本地 SNMP 型号预设能力已下线 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 本地 MIB 自动匹配（已下线）（`GET /api/platform-registry/mibs/auto-match`）

### 1. 接口描述
- **功能说明**：历史本地 SNMP 型号自动匹配入口，已永久退役并恒返回 `410 Gone`。
- **鉴权与权限**：需 `Viewer` 及以上角色。
- **限额与约束**：已下线接口；请改用 `POST /api/platform-registry/snmp-librenms-rule-test`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/platform-registry/mibs/auto-match`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：无（恒返回 `410 Gone`）。
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"detail": {"code": "LIBRENMS_RULES_ONLY", "message": "Local SNMP model presets are retired; use the pinned LibreNMS rule diagnostic."}}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/platform-registry/mibs/auto-match" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/platform-registry/mibs/auto-match")
print(result)
```
- **成功响应示例**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Local SNMP model presets are retired; use the pinned LibreNMS rule diagnostic."
  }
}
```
- **失败响应示例（410）**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Local SNMP model presets are retired; use the pinned LibreNMS rule diagnostic."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `410` | `LIBRENMS_RULES_ONLY` | 本地 SNMP 自动匹配能力已下线 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 手动任意 OID Walk 测试（已下线）（`POST /api/platform-registry/snmp-walk-test`）

### 1. 接口描述
- **功能说明**：历史任意 OID Walk 诊断入口，因安全与规则治理策略已永久退役，恒返回 `410 Gone`。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：已下线接口；请改用 `POST /api/platform-registry/snmp-librenms-rule-test` 或 `POST /api/platform-registry/snmp-system-lldp-test`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/snmp-walk-test`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `payload` | Body | 否 | `object` | 任意占位 JSON 对象（默认 `{}`，服务端忽略并直接返回 `410`） |

### 4. 输出参数
- **成功状态码**：无（恒返回 `410 Gone`）。
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"detail": {"code": "MANUAL_OID_WALK_REMOVED", "message": "Arbitrary OID walks are retired; use the pinned LibreNMS rule diagnostic."}}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/snmp-walk-test" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/platform-registry/snmp-walk-test", json_body={})
print(result)
```
- **成功响应示例**：
```json
{
  "detail": {
    "code": "MANUAL_OID_WALK_REMOVED",
    "message": "Arbitrary OID walks are retired; use the pinned LibreNMS rule diagnostic."
  }
}
```
- **失败响应示例（410）**：
```json
{
  "detail": {
    "code": "MANUAL_OID_WALK_REMOVED",
    "message": "Arbitrary OID walks are retired; use the pinned LibreNMS rule diagnostic."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `410` | `MANUAL_OID_WALK_REMOVED` | 任意手工 OID Walk 能力已移除 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 自定义 SNMP 硬件指标测试（已下线）（`POST /api/platform-registry/snmp-hardware-test`）

### 1. 接口描述
- **功能说明**：历史自定义 SNMP 硬件 OID 探测入口（通过 `router.add_api_route` 注册），已永久退役并恒返回 `410 Gone`。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：已下线接口；请改用 `POST /api/platform-registry/snmp-hardware-discovery-test` 或 `POST /api/platform-registry/snmp-librenms-rule-test`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/snmp-hardware-test`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `payload` | Body | 否 | `object` | 任意占位 JSON 对象（默认 `{}`，服务端直接返回 `410`） |

### 4. 输出参数
- **成功状态码**：无（恒返回 `410 Gone`）。
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"detail": {"code": "LIBRENMS_RULES_ONLY", "message": "Custom SNMP OID definitions are retired."}}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/snmp-hardware-test" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/platform-registry/snmp-hardware-test", json_body={})
print(result)
```
- **成功响应示例**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP OID definitions are retired."
  }
}
```
- **失败响应示例（410）**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "Custom SNMP OID definitions are retired."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `410` | `LIBRENMS_RULES_ONLY` | 自定义 SNMP OID 硬件测试能力已下线 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 自定义 SNMP 系统信息测试（已下线）（`POST /api/platform-registry/snmp-system-info-test`）

### 1. 接口描述
- **功能说明**：历史自定义 SNMP 系统信息测试入口（通过 `router.add_api_route` 注册），已永久退役并恒返回 `410 Gone`。
- **鉴权与权限**：需 `Operator` 及以上角色。
- **限额与约束**：已下线接口；请改用 `POST /api/platform-registry/snmp-system-lldp-test` 或 `POST /api/platform-registry/snmp-librenms-rule-test`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/platform-registry/snmp-system-info-test`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `payload` | Body | 否 | `object` | 任意占位 JSON 对象（默认 `{}`，服务端直接返回 `410`） |

### 4. 输出参数
- **成功状态码**：无（恒返回 `410 Gone`）。
- **响应头**：标准 JSON 响应头。
- **响应体**：`{"detail": {"code": "LIBRENMS_RULES_ONLY", "message": "System information is read through the pinned LibreNMS rule diagnostic."}}`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/platform-registry/snmp-system-info-test" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/platform-registry/snmp-system-info-test", json_body={})
print(result)
```
- **成功响应示例**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "System information is read through the pinned LibreNMS rule diagnostic."
  }
}
```
- **失败响应示例（410）**：
```json
{
  "detail": {
    "code": "LIBRENMS_RULES_ONLY",
    "message": "System information is read through the pinned LibreNMS rule diagnostic."
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `410` | `LIBRENMS_RULES_ONLY` | 自定义系统信息测试能力已下线 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取设备健康度总览（`GET /api/device-health/overview`）

### 1. 接口描述
- **功能说明**：聚合当前授权范围内（或指定机柜内）设备的健康状态分布（健康/告警/严重/未知）、平均健康分、在线率、采集状态分布、数据置信度均值与风险最高的 Top N 设备（默认 Top 8）；传入 `rack_id` 时结果按范围缓存键写入 `rack_page` 读缓存。
- **鉴权与权限**：需 `Viewer` 及以上角色（路由级与端点级双重校验）；按 `asset:view` 范围隔离租户与站点。传入 `rack_id` 时额外校验对应机柜（按 `r.id` 或 `r.rack_code` 匹配）的 `view` 权限。
- **限额与约束**：`rack_id` 最长 `128` 字符。传入 `rack_id` 时为兼容旧调用方，响应顶层除 `success`/`data`/`message`/`meta` 外还会平铺 `overview` 全部字段并在 `overview.items` 中返回该机柜下完整健康标注后的设备列表。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/device-health/overview`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rack_id` | Query | 否 | `string` | 可选，机柜 ID 或机柜编码（`rack_code`），默认 `""`，最大 `128` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 健康度总览对象，见下表字段 |
| `data.total_devices` | `integer` | 统计设备总数 |
| `data.average_score` | `number \| null` | 可评估设备的平均健康分（保留 1 位小数；无样本时为 `null`） |
| `data.healthy` | `integer` | `healthy` 设备数 |
| `data.warning` | `integer` | `warning` 设备数 |
| `data.critical` | `integer` | `critical` 设备数 |
| `data.unknown` | `integer` | `unknown` 设备数 |
| `data.top_risky_devices` | `object[]` | 风险排名前 8 的设备列表，含 `id`、`hostname`、`ip_address`、`platform`、`role`、`site`、`status`、`availability_status`、`collection_status`、`collection_last_success_at`、`data_confidence`、`health_score_available`、`health_status`、`health_score`、`health_summary`、`open_alert_count`、`critical_open_alerts`、`major_open_alerts`、`warning_open_alerts`、`collection_failures`、`impact_priority`、`impact_role_weight`、`health_reasons` |
| `data.health_evaluable_count` | `integer` | 具备有效健康评分的设备数 |
| `data.health_score_available` | `boolean` | 是否存在任一可评估设备 |
| `data.availability` | `object` | 可用性分布：`online`、`offline`、`unknown` |
| `data.online_devices` | `integer` | 在线设备数 |
| `data.offline_devices` | `integer` | 离线设备数 |
| `data.unknown_availability_devices` | `integer` | 可用性未知设备数 |
| `data.collection` | `object` | 各采集状态设备数映射 |
| `data.collection_anomaly_devices` | `integer` | 采集异常设备数（`failed` + `stale` + `partial_failed`） |
| `data.last_collection_at` | `string \| null` | 最近一次采集成功时间（ISO-8601 UTC） |
| `data.data_confidence_avg` | `number \| null` | 平均数据置信度（`0..100`，保留 1 位小数） |
| `data.items` | `object[] \| null` | 仅在传入 `rack_id` 时存在，返回该机柜下经健康标注的设备列表 |
| `message` | `string` | 固定为 `""` |
| `meta` | `object` | 响应元信息，含 `schema_version`（`"device-health-v1"`）、`generated_at`（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/device-health/overview?rack_id=rack-a01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/device-health/overview", params={'rack_id': "rack-a01"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "total_devices": 2,
    "average_score": 93.0,
    "healthy": 1,
    "warning": 1,
    "critical": 0,
    "unknown": 0,
    "top_risky_devices": [
      {
        "id": "dev-02",
        "hostname": "sh-dc1-acc-sw01",
        "ip_address": "198.51.100.12",
        "platform": "h3c_comware",
        "role": "access",
        "site": "上海一区机房",
        "status": "online",
        "availability_status": "online",
        "collection_status": "healthy",
        "collection_last_success_at": "2026-12-29T06:00:00+00:00",
        "data_confidence": 100,
        "health_score_available": true,
        "health_status": "warning",
        "health_score": 86,
        "health_summary": "CPU usage is elevated at 82%",
        "open_alert_count": 0,
        "critical_open_alerts": 0,
        "major_open_alerts": 0,
        "warning_open_alerts": 0,
        "collection_failures": [],
        "impact_priority": 20,
        "impact_role_weight": 1,
        "health_reasons": ["CPU usage is elevated at 82%"]
      }
    ],
    "health_evaluable_count": 2,
    "health_score_available": true,
    "availability": {"online": 2, "offline": 0, "unknown": 0},
    "online_devices": 2,
    "offline_devices": 0,
    "unknown_availability_devices": 0,
    "collection": {"healthy": 2},
    "collection_anomaly_devices": 0,
    "last_collection_at": "2026-12-29T06:00:00+00:00",
    "data_confidence_avg": 100.0,
    "items": []
  },
  "message": "",
  "meta": {
    "schema_version": "device-health-v1",
    "generated_at": "2026-12-29T06:30:00+00:00"
  }
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Rack not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `403` | 范围越权 | 传入的 `rack_id` 不在当前用户 `view` 授权范围内 |
| `404` | `Rack not found` | 指定的 `rack_id`（匹配 `r.id` 或 `r.rack_code`）不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询全局设备健康度历史趋势（`GET /api/device-health/history`）

### 1. 接口描述
- **功能说明**：查询指定时间窗口内授权范围设备的健康度聚合采样时序、新增/恢复告警数与平均恢复时长（MTTR，分钟）；若当前窗口内无任何历史采样记录（`sample_count == 0`），服务端会立即按当前范围补录一条实时健康快照并重新查询返回。
- **鉴权与权限**：需 `Viewer` 及以上角色；按 `asset:view` 范围隔离租户与站点。
- **限额与约束**：`range_hours` 默认 `24`，合法范围 `1..720`（最长 30 天，对应快照保留期 `DEVICE_HEALTH_RETENTION_DAYS = 30`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/device-health/history`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `range_hours` | Query | 否 | `integer` | 回溯时间窗口（小时），默认 `24`，范围 `1..720` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `range_hours` | `integer` | 请求的回溯小时数 |
| `sample_count` | `integer` | 返回的采样时间点数量 |
| `new_alerts` | `integer` | 时间窗口内新增告警数 |
| `recovered_alerts` | `integer` | 时间窗口内已恢复告警数 |
| `avg_mttr_minutes` | `number \| null` | 窗口内恢复告警的平均恢复耗时（分钟，保留 1 位小数；无恢复样本时为 `null`） |
| `series` | `object[]` | 按 `ts` 升序排列的聚合时序点，每项含 `ts`、`average_score`（`number \| null`）、`total_devices`、`healthy`、`warning`、`critical`、`unknown`、`online_devices`、`collection_healthy_devices`、`collection_anomaly_devices`、`open_alerts`、`critical_open_alerts`、`online_rate`（`number`）、`collection_success_rate`（`number`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/device-health/history?range_hours=24" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/device-health/history", params={'range_hours': 24})
print(result)
```
- **成功响应示例**：
```json
{
  "range_hours": 24,
  "sample_count": 1,
  "new_alerts": 2,
  "recovered_alerts": 1,
  "avg_mttr_minutes": 18.5,
  "series": [
    {
      "ts": "2026-12-29T06:00:00+00:00",
      "average_score": 95.0,
      "total_devices": 10,
      "healthy": 9,
      "warning": 1,
      "critical": 0,
      "unknown": 0,
      "online_devices": 10,
      "collection_healthy_devices": 10,
      "collection_anomaly_devices": 0,
      "open_alerts": 1,
      "critical_open_alerts": 0,
      "online_rate": 100.0,
      "collection_success_rate": 100.0
    }
  ]
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {"loc": ["query", "range_hours"], "msg": "Input should be less than or equal to 720", "type": "less_than_equal"}
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取单台设备健康度详情（`GET /api/device-health/device/{device_id}`）

### 1. 接口描述
- **功能说明**：获取指定设备的实时健康评估详情（含可用性、采集健康与置信度、评分及扣分原因清单、接口异常计数、平台绑定元数据）以及最多 10 条未恢复且未静默的最近告警事件。
- **鉴权与权限**：需 `Viewer` 及以上角色，并校验目标设备的 `asset:view` 租户与站点范围。
- **限额与约束**：`recent_open_alerts` 固定按 `created_at DESC` 最多返回 `10` 条。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/device-health/device/{device_id}`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `device` | `object` | 设备记录及附加字段：`site`（归一化站点名）、`platform_binding`（`object \| null`，含 `id`、`platform_code`、`name_zh`、`name_en`、`vendor`、`parser_platform`、`source`、`adaptation_version`）、`availability_status`、`collection_status`、`collection_last_success_at`、`collection_failures`、`data_confidence`、`health_score_available`、`health_status`、`health_score`（`integer \| null`）、`health_summary`、`health_reasons`（`string[]`）、`health_findings`（`object[]`）、`open_alert_count`、`critical_open_alerts`、`major_open_alerts`、`warning_open_alerts`、`interface_down_count`、`interface_flap_count`、`high_util_interface_count`、`interface_error_count` |
| `recent_open_alerts` | `object[]` | 最近未恢复未静默告警（最多 10 条），每项含 `id`、`severity`、`title`、`message`、`interface_name`、`created_at` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/device-health/device/dev-01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/device-health/device/dev-01")
print(result)
```
- **成功响应示例**：
```json
{
  "device": {
    "id": "dev-01",
    "hostname": "sh-dc1-core-sw01",
    "ip_address": "198.51.100.11",
    "site": "上海一区机房",
    "platform_binding": null,
    "availability_status": "online",
    "collection_status": "healthy",
    "collection_last_success_at": "2026-12-29T06:00:00+00:00",
    "collection_failures": [],
    "data_confidence": 100,
    "health_score_available": true,
    "health_status": "healthy",
    "health_score": 100,
    "health_summary": "No active health issues detected",
    "health_reasons": [],
    "health_findings": [],
    "open_alert_count": 0,
    "critical_open_alerts": 0,
    "major_open_alerts": 0,
    "warning_open_alerts": 0,
    "interface_down_count": 0,
    "interface_flap_count": 0,
    "high_util_interface_count": 0,
    "interface_error_count": 0
  },
  "recent_open_alerts": []
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Device not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `403` | 范围越权 | 当前用户无权查看该设备（`asset:view`） |
| `404` | `Device not found` | 目标设备不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询单台设备健康度趋势（`GET /api/device-health/device/{device_id}/trend`）

### 1. 接口描述
- **功能说明**：获取指定设备在回溯时间窗口内的健康度采样序列；若设备存在但窗口内无采样记录（`sample_count == 0`），自动按当前范围记录一次快照后重新查询返回。
- **鉴权与权限**：需 `Viewer` 及以上角色；设备查询严格限定在 `asset:view` 租户与站点范围内（越权设备按不存在处理返回 `404`）。
- **限额与约束**：`range_hours` 默认 `24`，合法范围 `1..720`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/device-health/device/{device_id}/trend`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |
| `range_hours` | Query | 否 | `integer` | 回溯时间窗口（小时），默认 `24`，范围 `1..720` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `device` | `object` | 设备基础摘要（`id`、`asset_id`、`sn`、`hostname`、`serial_number`、`ip_address`、`platform`、`role`、`site`） |
| `range_hours` | `integer` | 请求的回溯小时数 |
| `sample_count` | `integer` | 返回的采样点数 |
| `series` | `object[]` | 按 `ts` 升序排列的单设备健康时序，每项含 `ts`、`status`、`availability_status`、`collection_status`、`data_confidence`、`health_score_available`、`health_status`、`health_score`、`open_alert_count`、`critical_open_alerts`、`major_open_alerts`、`warning_open_alerts`、`interface_down_count`、`interface_flap_count`、`high_util_interface_count`、`interface_error_count`、`health_summary`、`health_reasons`（`string[]`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/device-health/device/dev-01/trend?range_hours=24" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/device-health/device/dev-01/trend", params={'range_hours': 24})
print(result)
```
- **成功响应示例**：
```json
{
  "device": {
    "id": "dev-01",
    "asset_id": "asset-01",
    "sn": "2102351GTR000001",
    "hostname": "sh-dc1-core-sw01",
    "serial_number": "2102351GTR000001",
    "ip_address": "198.51.100.11",
    "platform": "h3c_comware",
    "role": "core",
    "site": "上海一区机房"
  },
  "range_hours": 24,
  "sample_count": 1,
  "series": [
    {
      "ts": "2026-12-29T06:00:00+00:00",
      "status": "online",
      "availability_status": "online",
      "collection_status": "healthy",
      "data_confidence": 100,
      "health_score_available": 1,
      "health_status": "healthy",
      "health_score": 100,
      "open_alert_count": 0,
      "critical_open_alerts": 0,
      "major_open_alerts": 0,
      "warning_open_alerts": 0,
      "interface_down_count": 0,
      "interface_flap_count": 0,
      "high_util_interface_count": 0,
      "interface_error_count": 0,
      "health_summary": "No active health issues detected",
      "health_reasons": []
    }
  ]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Device not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `404` | `Device not found` | 设备不存在或超出当前用户可见范围 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询接口列表（`GET /api/interfaces`）

### 1. 接口描述
- **功能说明**：查询授权范围内网络设备的接口库存列表，支持按 `device_id` 筛选以及可选分页模式（未传 `page` 时直接返回完整数组，传入 `page` 时返回标准分页信封）。
- **鉴权与权限**：需 `Viewer` 及以上角色，按 `asset:view` 租户/站点范围过滤；显式传入 `device_id` 时若设备存在则校验其访问范围，若设备不存在则按空结果返回（不报 `404`）。
- **限额与约束**：`page >= 1`（可选）；`page_size` 默认 `50`，范围 `1..500`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/interfaces`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Query | 否 | `string \| null` | 可选，按设备 ID 过滤 |
| `page` | Query | 否 | `integer \| null` | 页码，`>= 1`；省略时不分页直接返回数组 |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `50`，范围 `1..500` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：
  - **非分页模式**（`page` 未传）：返回接口对象数组 `object[]`，每个接口对象字段如下：`device_id`、`name_raw`、`name_display`、`interface_type`、`description`、`speed`（`integer \| null`）、`bandwidth`（`integer \| null`）、`mtu`（`integer`）、`mac`（`string \| null`）、`admin_status`、`oper_status`、`last_change`（`string \| null`）、`is_l3`（`boolean`）、`vrf_id`（`string \| null`）、`primary_ip`（`string \| null`）、`parent_interface_id`（`string \| null`）、`lag_id`（`string \| null`）、`vlan_mode`、`access_vlan`（`integer \| null`）、`native_vlan`（`integer \| null`）、`allowed_vlans`（`integer[]`）。
  - **分页模式**（传入 `page`）：返回分页对象：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 当前页接口对象列表（字段同上） |
| `total` | `integer` | 匹配接口总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数（最小为 `1`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/interfaces?device_id=dev-01&page=1&page_size=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/interfaces",
    params={'device_id': "dev-01", 'page': 1, 'page_size': 50},
)
print(result)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "device_id": "dev-01",
      "name_raw": "GigabitEthernet1/0/1",
      "name_display": "GigabitEthernet1/0/1",
      "interface_type": "physical",
      "description": "Uplink to agg-sw01",
      "speed": 1000000000,
      "bandwidth": 1000000000,
      "mtu": 1500,
      "mac": "00:1a:2b:3c:4d:01",
      "admin_status": "up",
      "oper_status": "up",
      "last_change": null,
      "is_l3": false,
      "vrf_id": null,
      "primary_ip": null,
      "parent_interface_id": null,
      "lag_id": null,
      "vlan_mode": "trunk",
      "access_vlan": null,
      "native_vlan": 1,
      "allowed_vlans": [10, 20, 100]
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 50,
  "total_pages": 1
}
```
- **失败响应示例（500）**：
```json
{
  "detail": "Database lookup failed"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `401` | `Authentication required` | 缺少有效认证用户上下文 |
| `403` | 范围越权 | 指定的 `device_id` 存在但不在当前用户 `asset:view` 范围内 |
| `500` | `Database lookup failed` | 接口库存数据库查询失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取指定设备的全部接口（`GET /api/devices/{device_id}/interfaces`）

### 1. 接口描述
- **功能说明**：获取指定设备名下的全部接口库存记录，按 `name_display` 升序排列。
- **鉴权与权限**：需 `Viewer` 及以上角色，并校验目标设备 `asset:view` 范围。
- **限额与约束**：无分页参数，返回该设备下完整接口数组。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/devices/{device_id}/interfaces`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：返回接口对象数组 `object[]`（单元素结构同 `GET /api/interfaces`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/devices/dev-01/interfaces" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/devices/dev-01/interfaces")
print(result)
```
- **成功响应示例**：
```json
[
  {
    "device_id": "dev-01",
    "name_raw": "GigabitEthernet1/0/1",
    "name_display": "GigabitEthernet1/0/1",
    "interface_type": "physical",
    "description": "Uplink to agg-sw01",
    "speed": 1000000000,
    "bandwidth": 1000000000,
    "mtu": 1500,
    "mac": "00:1a:2b:3c:4d:01",
    "admin_status": "up",
    "oper_status": "up",
    "last_change": null,
    "is_l3": false,
    "vrf_id": null,
    "primary_ip": null,
    "parent_interface_id": null,
    "lag_id": null,
    "vlan_mode": "trunk",
    "access_vlan": null,
    "native_vlan": 1,
    "allowed_vlans": [10, 20, 100]
  }
]
```
- **失败响应示例（404）**：
```json
{
  "detail": "Device not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `401` | `Authentication required` | 缺少有效认证用户上下文 |
| `403` | 范围越权 | 无权访问目标设备 |
| `404` | `Device not found` | 目标设备不存在 |
| `500` | `Database lookup failed` | 数据库查询失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取库存摘要统计（`GET /api/inventory/summary`）

### 1. 接口描述
- **功能说明**：统计当前授权范围内的设备总数、接口总数、Up/Down 接口数量及累计 CRC 错误数（若 `interfaces` 表存在 `crc_errors` 列）。
- **鉴权与权限**：需 `Viewer` 及以上角色，按 `asset:view` 租户与站点范围隔离。
- **限额与约束**：无特殊限额。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/inventory/summary`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `devices_count` | `integer` | 授权范围内设备总数 |
| `interfaces_count` | `integer` | 授权范围内接口总数 |
| `interfaces_up_count` | `integer` | `oper_status = 'up'` 的接口数 |
| `interfaces_down_count` | `integer` | 非 `up` 的接口数（`interfaces_count - interfaces_up_count`） |
| `total_crc_errors` | `integer` | 累计 CRC 错误数（表无 `crc_errors` 列时返回 `0`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/inventory/summary" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/inventory/summary")
print(result)
```
- **成功响应示例**：
```json
{
  "devices_count": 24,
  "interfaces_count": 1152,
  "interfaces_up_count": 864,
  "interfaces_down_count": 288,
  "total_crc_errors": 0
}
```
- **失败响应示例（500）**：
```json
{
  "detail": "Database lookup failed"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `401` | `Authentication required` | 缺少有效认证用户上下文 |
| `500` | `Database lookup failed` | 数据库查询失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 触发设备基线库存重同步（`POST /api/inventory/resync`）

### 1. 接口描述
- **功能说明**：针对目标设备触发基线库存同步请求（当前实现为占位桩接口：仅校验设备存在与操作权限、记录日志并立即返回受理响应，尚未调度真实后台同步作业）。
- **鉴权与权限**：需 `Operator` 及以上角色，并校验目标设备 `asset:update` 范围。
- **限额与约束**：请求体通过 `embed=True` 传入 `device_id`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/inventory/resync`
- **请求头**：`Content-Type: application/json`，公共认证头参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Body | 是 | `string` | 目标设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `message` | `string` | 受理提示信息 |
| `device_id` | `string` | 目标设备 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/inventory/resync" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{"device_id": "dev-01"}'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/inventory/resync", json_body={'device_id': "dev-01"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "message": "Inventory baseline resync scheduled/started for device: dev-01",
  "device_id": "dev-01"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Device not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `401` | `Authentication required` | 缺少有效认证用户上下文 |
| `403` | 角色不足或范围越权 | 非 `Operator` 及以上角色或无目标设备 `asset:update` 权限 |
| `404` | `Device not found` | 目标设备不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询接口状态变更时间线（`GET /api/interfaces/{interface_id:path}/timelines/status`）

### 1. 接口描述
- **功能说明**：获取指定接口的状态变更历史时间线记录（读取 `interface_status_history` 表，按 `ts DESC` 排序）。
- **鉴权与权限**：需 `Viewer` 及以上角色，并按接口所属设备校验 `asset:view` 范围。
- **限额与约束**：`interface_id` 使用 `:path` 转换器以兼容含 `/` 的接口名（如 `dev-01:GigabitEthernet1/0/1`）；`limit` 默认 `50`，范围 `1..500`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/interfaces/{interface_id:path}/timelines/status`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `interface_id` | Path | 是 | `string` | 接口主键 ID（支持含 `/` 字符） |
| `limit` | Query | 否 | `integer` | 返回记录上限，默认 `50`，范围 `1..500` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：返回状态历史对象数组 `object[]`（透传 `interface_status_history` 行记录，写入字段为 `interface_id`、`old_status`、`new_status`、`reason` 及表内 `id`/`ts`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/interfaces/dev-01:GigabitEthernet1/0/1/timelines/status?limit=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/interfaces/dev-01:GigabitEthernet1/0/1/timelines/status",
    params={'limit': 50},
)
print(result)
```
- **成功响应示例**：
```json
[
  {
    "id": 101,
    "interface_id": "dev-01:GigabitEthernet1/0/1",
    "old_status": "down",
    "new_status": "up",
    "reason": "link restored",
    "ts": "2026-12-29T05:40:00+00:00"
  }
]
```
- **失败响应示例（404）**：
```json
{
  "detail": "Interface not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `401` | `Authentication required` | 缺少有效认证用户上下文 |
| `403` | 范围越权 | 接口所属设备超出用户 `asset:view` 范围 |
| `404` | `Interface not found` | 指定接口不存在 |
| `500` | `Database lookup failed` | 数据库查询失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询接口流量与错包统计时间线（`GET /api/interfaces/{interface_id:path}/timelines/statistics`）

### 1. 接口描述
- **功能说明**：获取指定接口的历史带宽、利用率与错包/丢包统计时间线（读取 `interface_statistics_history` 表，按 `ts DESC` 排序）。
- **鉴权与权限**：需 `Viewer` 及以上角色，并按接口所属设备校验 `asset:view` 范围。
- **限额与约束**：`interface_id` 支持含 `/` 路径；`limit` 默认 `50`，范围 `1..500`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/interfaces/{interface_id:path}/timelines/statistics`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `interface_id` | Path | 是 | `string` | 接口主键 ID（支持含 `/` 字符） |
| `limit` | Query | 否 | `integer` | 返回记录上限，默认 `50`，范围 `1..500` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：返回统计历史对象数组 `object[]`（透传 `interface_statistics_history` 行记录，写入字段为 `interface_id`、`rx_bps`、`tx_bps`、`rx_utilization`、`tx_utilization`、`input_errors`、`output_errors`、`crc_errors`、`drops` 及时间戳 `ts`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/interfaces/dev-01:GigabitEthernet1/0/1/timelines/statistics?limit=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/interfaces/dev-01:GigabitEthernet1/0/1/timelines/statistics",
    params={'limit': 50},
)
print(result)
```
- **成功响应示例**：
```json
[
  {
    "interface_id": "dev-01:GigabitEthernet1/0/1",
    "rx_bps": 125000000,
    "tx_bps": 98000000,
    "rx_utilization": 12.5,
    "tx_utilization": 9.8,
    "input_errors": 0,
    "output_errors": 0,
    "crc_errors": 0,
    "drops": 0,
    "ts": "2026-12-29T06:00:00+00:00"
  }
]
```
- **失败响应示例（404）**：
```json
{
  "detail": "Interface not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `401` | `Authentication required` | 缺少有效认证用户上下文 |
| `403` | 范围越权 | 接口所属设备超出用户 `asset:view` 范围 |
| `404` | `Interface not found` | 指定接口不存在 |
| `500` | `Database lookup failed` | 数据库查询失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询接口光模块诊断时间线（`GET /api/interfaces/{interface_id:path}/timelines/optical`）

### 1. 接口描述
- **功能说明**：获取指定接口光模块收发光功率、温度、电压与偏置电流的历史诊断时间线（读取 `interface_optical_history` 表，按 `ts DESC` 排序）。
- **鉴权与权限**：需 `Viewer` 及以上角色，并按接口所属设备校验 `asset:view` 范围。
- **限额与约束**：`interface_id` 支持含 `/` 路径；`limit` 默认 `50`，范围 `1..500`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/interfaces/{interface_id:path}/timelines/optical`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `interface_id` | Path | 是 | `string` | 接口主键 ID（支持含 `/` 字符） |
| `limit` | Query | 否 | `integer` | 返回记录上限，默认 `50`，范围 `1..500` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：返回光功率历史对象数组 `object[]`（透传 `interface_optical_history` 行记录，写入字段为 `interface_id`、`rx_dbm`、`tx_dbm`、`temperature`、`voltage`、`bias_current` 及时间戳 `ts`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/interfaces/dev-01:TenGigE1/0/49/timelines/optical?limit=50" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/interfaces/dev-01:TenGigE1/0/49/timelines/optical",
    params={'limit': 50},
)
print(result)
```
- **成功响应示例**：
```json
[
  {
    "interface_id": "dev-01:TenGigE1/0/49",
    "rx_dbm": -3.2,
    "tx_dbm": -1.8,
    "temperature": 38.5,
    "voltage": 3.3,
    "bias_current": 6.4,
    "ts": "2026-12-29T06:00:00+00:00"
  }
]
```
- **失败响应示例（404）**：
```json
{
  "detail": "Interface not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `401` | `Authentication required` | 缺少有效认证用户上下文 |
| `403` | 范围越权 | 接口所属设备超出用户 `asset:view` 范围 |
| `404` | `Interface not found` | 指定接口不存在 |
| `500` | `Database lookup failed` | 数据库查询失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取单个接口详情（`GET /api/interfaces/{interface_id:path}`）

### 1. 接口描述
- **功能说明**：按接口主键 ID 获取单个接口的完整属性详情（速率、MTU、MAC、管理/运行状态、L3/VRF/IP、LAG 与 VLAN 配置）。
- **鉴权与权限**：需 `Viewer` 及以上角色，并按接口所属设备校验 `asset:view` 范围。
- **限额与约束**：`interface_id` 使用 `:path` 转换器以兼容含 `/` 的接口名称；路由定义位于 `/timelines/*` 之后避免匹配冲突。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/interfaces/{interface_id:path}`
- **请求头**：公共认证头（参见 [authentication.md](../../authentication.md)）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `interface_id` | Path | 是 | `string` | 接口主键 ID（支持含 `/` 字符） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：返回单个接口对象（字段同 `GET /api/interfaces` 列表项）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/interfaces/dev-01:GigabitEthernet1/0/1" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/interfaces/dev-01:GigabitEthernet1/0/1")
print(result)
```
- **成功响应示例**：
```json
{
  "device_id": "dev-01",
  "name_raw": "GigabitEthernet1/0/1",
  "name_display": "GigabitEthernet1/0/1",
  "interface_type": "physical",
  "description": "Uplink to agg-sw01",
  "speed": 1000000000,
  "bandwidth": 1000000000,
  "mtu": 1500,
  "mac": "00:1a:2b:3c:4d:01",
  "admin_status": "up",
  "oper_status": "up",
  "last_change": null,
  "is_l3": false,
  "vrf_id": null,
  "primary_ip": null,
  "parent_interface_id": null,
  "lag_id": null,
  "vlan_mode": "trunk",
  "access_vlan": null,
  "native_vlan": 1,
  "allowed_vlans": [10, 20, 100]
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Interface not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误详情 / 错误码 | 说明 |
|---|---|---|
| `401` | `Authentication required` | 缺少有效认证用户上下文 |
| `403` | 范围越权 | 接口所属设备超出用户 `asset:view` 范围 |
| `404` | `Interface not found` | 指定接口不存在 |
| `500` | `Database lookup failed` | 数据库查询失败 |

公共错误码参见 [error-codes.md](../../error-codes.md)。
