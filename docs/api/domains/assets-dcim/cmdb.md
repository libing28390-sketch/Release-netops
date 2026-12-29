# CMDB 核心台账接口

本文件覆盖 Nexora CMDB 核心台账、网络接口与采集同步、字段权威数据质量、租户/站点/VRF/VLAN 及 VLAN 业务归属绑定的全部接口（共 37 个接口，对应源码 `backend/api/cmdb.py`，统一挂载于 `/api` 前缀下）。

公共 JWT 鉴权、RBAC 角色与数据范围（Tenant / Site / Device Group）隔离规则见 [authentication.md](../../authentication.md)；公共 HTTP 错误码见 [error-codes.md](../../error-codes.md)。

> **通用契约说明**：
> - **响应包裹格式**：除 CSV 导出接口（`text/csv; charset=utf-8`）及明确返回 `410 Gone` 的多租户禁用写接口外，本组接口统一返回内部管理面标准包裹：`{"success": true, "data": ..., "message": "..."}`。
> - **零明文凭据红线**：资产查询接口（如 `GET /api/cmdb/assets`）绝不返回设备密码或 SNMP 团体字原文，仅返回布尔标记（`password_set`、`normal_password_set`、`admin_password_set`、`enable_password_set`、`snmp_community_set`、`credential_bound`、`admin_credential_bound`、`snmp_credential_bound`）。
> - **查询缓存与快照头**：部分高扇出只读投影接口（`/api/cmdb/interfaces`、`/api/cmdb/vlans`、`/api/cmdb/vlans/{vlan_pk}/details`、`/api/cmdb/vlan-business-bindings`）会在响应头返回 `X-CMDB-Cache`（取值为 `hit`、`miss` 或 `bypass`），并在分页/字典结构的 `data.meta` 中提供快照元数据。

---

## 查询 CMDB 资产统计树（`GET /api/cmdb/assets/tree`）

### 1. 接口描述
- **功能说明**：按站点、资产类型、设备分类、设备角色与在线状态多维聚合统计物理资产数量，用于 CMDB 资产导航树展示。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；服务端按调用方 `asset:view` 资源范围（租户、站点、设备组）过滤统计数据。
- **限额与约束**：无分页参数，返回当前授权范围内全部非空分组聚合行。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/assets/tree`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹 `{"success": true, "data": {...}, "message": ""}`，`data` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 聚合分组列表 |
| `items[].site_id` | `string` | 站点 ID，未分配站点时为 `"unassigned"` |
| `items[].site_name` | `string` | 站点名称，缺失时回退为 `site_code` 或 `"Unassigned site"` |
| `items[].site_code` | `string` | 站点编码，未分配时为空串 `""` |
| `items[].asset_type` | `string` | 资产类型，缺失时为 `"other"` |
| `items[].device_category` | `string` | 设备分类，缺失时为 `"other"` |
| `items[].device_role` | `string` | 设备角色，缺失时为 `"unassigned"` |
| `items[].online_status` | `string` | 关联设备在线状态，缺失时为 `"pending"` |
| `items[].asset_count` | `integer` | 该维度组合下的资产数量 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/assets/tree" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/cmdb/assets/tree")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "site_id": "site-sh01",
        "site_name": "上海一区机房",
        "site_code": "SITE-SH01",
        "asset_type": "network_device",
        "device_category": "switch",
        "device_role": "core_switch",
        "online_status": "online",
        "asset_count": 12
      }
    ]
  },
  "message": ""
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

## 查询 CMDB 资产列表（`GET /api/cmdb/assets`）

### 1. 接口描述
- **功能说明**：分页查询 CMDB 物理资产列表，支持按站点、资产类型、设备分类/角色、在线状态、生命周期状态、厂商、平台、标签组合及精确/模糊关键词检索，并可附带关联设备的接口数与拓扑链路数。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；自动按调用方 `asset:view` 资源范围过滤，密码与 SNMP 团体字仅以布尔设置标记返回。
- **限额与约束**：`page >= 1`（默认 `1`），`page_size` 范围 `1..1000`（默认 `50`）；`tag_ids` 最多取前 `100` 个标签 ID。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/assets`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按站点 ID 筛选，传 `"unassigned"` 筛选未分配站点资产，默认 `""` |
| `asset_type` | Query | 否 | `string` | 按资产类型筛选，默认 `"all"`（不筛选） |
| `device_category` | Query | 否 | `string` | 按设备分类筛选，默认 `""` |
| `device_role` | Query | 否 | `string` | 按设备角色筛选，传 `"unassigned"` 筛选未分配角色，默认 `""` |
| `status` | Query | 否 | `string` | 按关联设备在线状态（`online_status`）筛选，默认 `"all"` |
| `tag_ids` | Query | 否 | `string` | 逗号分隔的标签 ID 列表（最多取前 100 个），默认 `""` |
| `tag_match_all` | Query | 否 | `boolean` | 多标签匹配模式：`true` 为全部匹配（AND），`false` 为任一匹配（OR），默认 `true` |
| `q` | Query | 否 | `string` | 搜索关键词，默认 `""` |
| `search_field` | Query | 否 | `string` | 搜索字段：`all`、`ip`（匹配管理/业务 IP）、`hostname`、`asset_tag`、`serial_number`、`vendor`、`model`、`management_ip`、`business_ip`、`platform`，默认 `"all"` |
| `search_mode` | Query | 否 | `string` | 匹配模式：`fuzzy`（模糊 `ILIKE`）或 `exact`（大小写不敏感精确匹配），默认 `"fuzzy"` |
| `vendor` | Query | 否 | `string` | 按厂商筛选（大小写不敏感），默认 `""` |
| `platform` | Query | 否 | `string` | 按平台筛选（大小写不敏感），默认 `""` |
| `lifecycle_status` | Query | 否 | `string` | 按生命周期状态筛选，默认 `"all"` |
| `include_counts` | Query | 否 | `boolean` | 是否附加 `interface_count` 与 `link_count` 统计，默认 `false` |
| `page` | Query | 否 | `integer` | 页码，范围 `>= 1`，默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..1000`，默认 `50` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹 `data` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 物理资产记录列表 |
| `items[].id` | `string` | 资产 ID |
| `items[].device_id` | `string \| null` | 关联设备 ID（未纳管时为 `null`） |
| `items[].asset_type` | `string` | 资产类型 |
| `items[].asset_tag` | `string \| null` | 资产标签号 |
| `items[].serial_number` | `string \| null` | 序列号 |
| `items[].serial_number_source` | `string \| null` | 序列号来源 |
| `items[].vendor` | `string \| null` | 厂商 |
| `items[].model` | `string \| null` | 型号 |
| `items[].hostname` | `string \| null` | 主机名 |
| `items[].site_id` | `string \| null` | 站点 ID |
| `items[].site_code` | `string \| null` | 站点编码 |
| `items[].site_name` | `string \| null` | 站点名称 |
| `items[].rack` | `string \| null` | 机柜名称/编码 |
| `items[].rack_unit` | `string \| null` | 机柜 U 位（旧字段） |
| `items[].rack_id` | `string \| null` | 机柜 ID |
| `items[].rack_position` | `string \| null` | 机柜位置 |
| `items[].rack_mount_kind` | `string \| null` | 安装方式 |
| `items[].u_height` | `integer \| null` | 占用 U 高 |
| `items[].planned_start_u` | `integer \| null` | 规划起始 U 位 |
| `items[].management_ip` | `string \| null` | 管理 IP |
| `items[].business_ip` | `string \| null` | 业务 IP |
| `items[].device_role` | `string \| null` | 设备角色 |
| `items[].device_category` | `string \| null` | 设备分类 |
| `items[].platform` | `string \| null` | 设备平台 |
| `items[].vlan` | `string \| null` | 所属 VLAN |
| `items[].uplink_switch` | `string \| null` | 上联交换机 |
| `items[].uplink_port` | `string \| null` | 上联端口 |
| `items[].status` | `string \| null` | 资产状态 |
| `items[].lifecycle_status` | `string \| null` | 生命周期状态 |
| `items[].asset_origin` | `string \| null` | 资产来源 |
| `items[].online_status` | `string` | 关联设备在线状态 |
| `items[].connection_method` | `string \| null` | 连接方式 |
| `items[].ssh_algorithm_profile` | `string \| null` | SSH 算法配置档 |
| `items[].management_port` | `integer \| null` | 管理端口 |
| `items[].snmp_port` | `integer \| null` | SNMP 端口 |
| `items[].power_watts` | `integer \| null` | 额定功耗（W） |
| `items[].is_managed` | `boolean \| null` | 是否已纳管 |
| `items[].takeover_error` | `string \| null` | 纳管接管错误信息 |
| `items[].purchase_date` | `string \| null` | 采购日期 |
| `items[].warranty_expiry` | `string \| null` | 维保到期日期 |
| `items[].department` | `string \| null` | 所属部门 |
| `items[].function` | `string \| null` | 功能定位 |
| `items[].zone` | `string \| null` | 安全区域 |
| `items[].notes` | `string \| null` | 备注 |
| `items[].username` | `string` | 登录用户名（脱敏回退） |
| `items[].normal_username` | `string` | 普通用户名 |
| `items[].admin_username` | `string` | 管理员用户名 |
| `items[].password_set` | `boolean` | 是否已设置登录密码 |
| `items[].normal_password_set` | `boolean` | 是否已设置普通密码 |
| `items[].admin_password_set` | `boolean` | 是否已设置管理员密码 |
| `items[].enable_password_set` | `boolean` | 是否已设置 Enable 密码 |
| `items[].snmp_community_set` | `boolean` | 是否已设置 SNMP 团体字或凭据 |
| `items[].credential_bound` | `boolean` | 是否已绑定普通凭据 |
| `items[].admin_credential_bound` | `boolean` | 是否已绑定管理员凭据 |
| `items[].snmp_credential_bound` | `boolean` | 是否已绑定 SNMP 凭据 |
| `items[].interface_count` | `integer` | 关联接口数量（仅 `include_counts=true` 返回） |
| `items[].link_count` | `integer` | 关联拓扑链路数（仅 `include_counts=true` 返回） |
| `items[].tags` | `object[]` | 关联设备的标签定义列表 |
| `items[].created_at` | `string \| null` | 创建时间 |
| `items[].updated_at` | `string \| null` | 更新时间 |
| `total` | `integer` | 匹配总条数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数（最小为 `1`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/assets?site_id=site-sh01&asset_type=network_device&include_counts=true&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/cmdb/assets",
    params={
        "site_id": "site-sh01",
        "asset_type": "network_device",
        "include_counts": "true",
        "page": "1",
        "page_size": "20",
    },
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
        "id": "ast-001",
        "device_id": "dev-001",
        "asset_type": "network_device",
        "asset_tag": "NET-SH-0001",
        "serial_number": "2102351GTR000001",
        "vendor": "H3C",
        "model": "S6850-56HF",
        "hostname": "sh-dc1-core-sw01",
        "site_id": "site-sh01",
        "site_code": "SITE-SH01",
        "site_name": "上海一区机房",
        "management_ip": "198.51.100.11",
        "business_ip": "",
        "device_role": "core_switch",
        "online_status": "online",
        "password_set": true,
        "snmp_community_set": true,
        "credential_bound": true,
        "interface_count": 56,
        "link_count": 8,
        "tags": []
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 20,
    "total_pages": 1
  },
  "message": ""
}
```
- **失败响应示例（422）**：
```json
{
  "detail": [
    {
      "type": "less_than_equal",
      "loc": ["query", "page_size"],
      "msg": "Input should be less than or equal to 1000"
    }
  ]
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 综合检索 CMDB 设备与资产资源（`GET /api/cmdb/resources`）

### 1. 接口描述
- **功能说明**：以纳管设备表为主体关联物理资产、站点、接口数、拓扑链路数与标签，提供统一分页资源搜索视图。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；按调用方 `asset:view` 资源范围自动隔离。
- **限额与约束**：`page >= 1`（默认 `1`），`page_size` 范围 `1..1000`（默认 `50`）；`tag_ids` 支持英文逗号、中文逗号与分号分隔，最多取前 `100` 个标签 ID。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/resources`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `q` | Query | 否 | `string` | 搜索关键词，默认 `""` |
| `search_field` | Query | 否 | `string` | 搜索字段：`all`、`ip`、`hostname`、`asset_tag`、`serial_number`、`management_ip`、`business_ip`、`vendor`、`model`、`platform`，默认 `"all"` |
| `search_mode` | Query | 否 | `string` | 匹配模式：`fuzzy` 或 `exact`，默认 `"fuzzy"` |
| `site_id` | Query | 否 | `string` | 按站点 ID 筛选，支持 `"unassigned"`，默认 `""` |
| `asset_type` | Query | 否 | `string` | 按资产类型筛选，默认 `"all"` |
| `device_category` | Query | 否 | `string` | 按设备分类筛选，默认 `""` |
| `device_role` | Query | 否 | `string` | 按设备角色筛选，支持 `"unassigned"`，默认 `""` |
| `vendor` | Query | 否 | `string` | 按厂商筛选（大小写不敏感），默认 `""` |
| `platform` | Query | 否 | `string` | 按平台筛选（大小写不敏感），默认 `""` |
| `status` | Query | 否 | `string` | 按在线状态筛选，默认 `"all"` |
| `lifecycle_status` | Query | 否 | `string` | 按生命周期状态筛选，默认 `"all"` |
| `tag_ids` | Query | 否 | `string` | 分隔符（`,`/`，`/`;`）分隔的标签 ID 列表，默认 `""` |
| `tag_match_all` | Query | 否 | `boolean` | 多标签匹配模式：`true` 为 AND，`false` 为 OR，默认 `true` |
| `page` | Query | 否 | `integer` | 页码，范围 `>= 1`，默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..1000`，默认 `50` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹 `data` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 资源记录列表 |
| `items[].device_id` | `string` | 设备 ID |
| `items[].asset_id` | `string \| null` | 关联物理资产 ID |
| `items[].hostname` | `string` | 主机名（优先资产主机名，回退设备主机名） |
| `items[].asset_tag` | `string` | 资产标签号 |
| `items[].serial_number` | `string` | 序列号 |
| `items[].asset_type` | `string` | 资产类型（缺省为 `"other"`） |
| `items[].device_category` | `string` | 设备分类 |
| `items[].device_role` | `string` | 设备角色 |
| `items[].vendor` | `string` | 厂商 |
| `items[].model` | `string` | 型号 |
| `items[].platform` | `string` | 平台 |
| `items[].management_ip` | `string` | 管理 IP |
| `items[].business_ip` | `string` | 业务 IP |
| `items[].online_status` | `string` | 在线状态 |
| `items[].lifecycle_status` | `string` | 生命周期状态 |
| `items[].site_id` | `string` | 站点 ID |
| `items[].site_code` | `string` | 站点编码 |
| `items[].site_name` | `string` | 站点名称 |
| `items[].device_status` | `string \| null` | 原始设备状态字段 |
| `items[].interface_count` | `integer` | 去重接口数 |
| `items[].link_count` | `integer` | 关联拓扑链路数 |
| `items[].tags` | `object[]` | 关联标签列表 |
| `total` | `integer` | 总记录数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/resources?q=198.51.100.11&search_field=ip&search_mode=exact" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/cmdb/resources",
    params={"q": "198.51.100.11", "search_field": "ip", "search_mode": "exact"},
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
        "device_id": "dev-001",
        "asset_id": "ast-001",
        "hostname": "sh-dc1-core-sw01",
        "asset_tag": "NET-SH-0001",
        "serial_number": "2102351GTR000001",
        "asset_type": "network_device",
        "device_category": "switch",
        "device_role": "core_switch",
        "vendor": "H3C",
        "model": "S6850-56HF",
        "platform": "h3c_comware",
        "management_ip": "198.51.100.11",
        "business_ip": "",
        "online_status": "online",
        "lifecycle_status": "production",
        "site_id": "site-sh01",
        "site_code": "SITE-SH01",
        "site_name": "上海一区机房",
        "device_status": "online",
        "interface_count": 56,
        "link_count": 8,
        "tags": []
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 50,
    "total_pages": 1
  },
  "message": ""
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

## 查询 CMDB 网络设备列表（`GET /api/cmdb/devices`）

### 1. 接口描述
- **功能说明**：获取 CMDB 网络骨架中的全部网络设备列表（自动排除非 `network_device` 资产及服务器类设备），附带站点、机柜位置、接口数、IP 数与链路数汇总。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；按调用方 `asset:view` 资源范围自动过滤。
- **限额与约束**：无分页参数，按 `hostname`、`ip_address` 升序返回全部授权网络设备。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/devices`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`data` 为 `object[]`，每项包含以下字段：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 设备 ID |
| `hostname` | `string \| null` | 设备主机名 |
| `ip_address` | `string \| null` | 设备管理 IP |
| `platform` | `string \| null` | 设备平台 |
| `status` | `string \| null` | 在线状态 |
| `role` | `string \| null` | 设备角色 |
| `site` | `string \| null` | 站点展示文本（旧字段） |
| `vendor` | `string \| null` | 厂商 |
| `lifecycle_status` | `string \| null` | 设备生命周期状态 |
| `asset_id` | `string \| null` | 关联物理资产 ID |
| `asset_tag` | `string \| null` | 资产标签号 |
| `serial_number` | `string \| null` | 序列号 |
| `site_id` | `string` | 站点 ID |
| `site_code` | `string \| null` | 站点编码 |
| `site_name` | `string \| null` | 站点名称 |
| `site_country` | `string \| null` | 站点国家 |
| `site_state_province` | `string \| null` | 站点省份/州 |
| `site_city` | `string \| null` | 站点城市 |
| `site_district` | `string \| null` | 站点区县 |
| `cmdb_rack_id` | `string` | 解析后的 CMDB 机柜 ID |
| `rack_code` | `string` | 机柜编码 |
| `rack_name` | `string` | 机柜名称 |
| `rack_floor` | `string` | 楼层 |
| `rack_room` | `string` | 房间 |
| `rack_row` | `string` | 列号 |
| `rack` | `string \| null` | 资产机柜文本 |
| `rack_unit` | `string \| null` | 资产 U 位 |
| `management_ip` | `string \| null` | 资产管理 IP |
| `business_ip` | `string \| null` | 资产业务 IP |
| `asset_lifecycle_status` | `string \| null` | 资产生命周期状态 |
| `interface_count` | `integer` | 去重接口数 |
| `ip_count` | `integer` | IP 地址数量 |
| `link_count` | `integer` | 拓扑链路数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/devices" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/cmdb/devices")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "dev-001",
      "hostname": "sh-dc1-core-sw01",
      "ip_address": "198.51.100.11",
      "platform": "h3c_comware",
      "status": "online",
      "role": "core_switch",
      "vendor": "H3C",
      "site_id": "site-sh01",
      "site_code": "SITE-SH01",
      "site_name": "上海一区机房",
      "cmdb_rack_id": "rack-a01",
      "rack_code": "A-01",
      "interface_count": 56,
      "ip_count": 14,
      "link_count": 8
    }
  ],
  "message": ""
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

## 查询 CMDB 网络接口列表（`GET /api/cmdb/interfaces`）

### 1. 接口描述
- **功能说明**：分页查询 CMDB 网络接口台账（合并共享接口表、CMDB CLI 采集快照与 `ip_inventory` 补全），返回接口列表、汇总计数、设备筛选选项及快照元数据。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；按 `asset:view` 范围过滤，若调用方既无授权站点又无授权设备组则返回 `403 RESOURCE_SCOPE_DENIED`。
- **限额与约束**：`page >= 1`（默认 `1`），`page_size` 范围 `1..100`（默认 `20`）；执行于 PostgreSQL `REPEATABLE READ READ ONLY` 快照事务。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/interfaces`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `has_ip` | Query | 否 | `boolean \| null` | 按接口是否配置 IP 过滤：`true` 仅含 IP 接口，`false` 仅无 IP 接口，省略则不过滤 |
| `device_id` | Query | 否 | `string \| null` | 按设备 ID 筛选 |
| `search` | Query | 否 | `string \| null` | 按设备名、设备 IP、接口名、接口 IP 或描述搜索 |
| `page` | Query | 否 | `integer` | 页码，范围 `>= 1`，默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`X-CMDB-Cache`（`hit` / `miss` / `bypass`）及公共响应头。
- **响应体**：标准包裹 `data` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 接口明细列表 |
| `items[].id` | `string` | 接口 ID（仅快照/IP 台账推导项可能为 `cmdb-interface-observed:...` 或 `ipinv-...`） |
| `items[].device_id` | `string` | 所属设备 ID |
| `items[].device_hostname` | `string` | 所属设备主机名 |
| `items[].device_ip` | `string` | 所属设备管理 IP |
| `items[].device_platform` | `string` | 设备平台 |
| `items[].device_status` | `string` | 设备状态 |
| `items[].interface_name` | `string` | 接口名称 |
| `items[].description` | `string \| null` | 接口描述 |
| `items[].interface_ip` | `string \| null` | 主接口 IP |
| `items[].admin_status` | `string \| null` | 管理状态 |
| `items[].oper_status` | `string \| null` | 运行状态 |
| `items[].mac_address` | `string \| null` | MAC 地址 |
| `items[].speed` | `integer \| string \| null` | 接口速率 |
| `items[].bandwidth` | `integer \| string \| null` | 接口带宽 |
| `items[].interface_type` | `string \| null` | 接口类型 |
| `items[].switchport_mode` | `string \| null` | 交换端口模式 |
| `items[].access_vlan` | `string \| integer \| null` | Access VLAN |
| `items[].native_vlan` | `string \| integer \| null` | Native VLAN |
| `items[].allowed_vlans` | `string \| null` | 允许通过的 VLAN 列表 |
| `items[].vrf_id` | `string \| null` | 绑定 VRF ID |
| `items[].vrf_name` | `string \| null` | 绑定 VRF 名称 |
| `items[].ip_count` | `integer` | 关联 IP 地址数量 |
| `items[].link_count` | `integer` | 关联拓扑链路数 |
| `items[].interface_source` | `string` | 数据来源：`shared_interface`、`cmdb_cli_snapshot` 或 `ip_inventory` |
| `items[].profile_editable` | `boolean` | 是否允许修改监控画像（需存在持久化接口行） |
| `items[].interface_role` | `string` | 接口角色枚举：`uplink`、`wan`、`transit`、`server`、`storage`、`management`、`access`、`loopback`、`other`、`unclassified` |
| `items[].utilization_warn_pct` | `number` | 利用率预警阈值（默认 `60.0`） |
| `items[].utilization_high_pct` | `number` | 利用率高告警阈值（默认 `75.0`） |
| `items[].utilization_critical_pct` | `number` | 利用率严重告警阈值（默认 `90.0`） |
| `total` | `integer` | 匹配总条数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `total_pages` | `integer` | 总页数 |
| `summary` | `object` | 汇总统计：`total`、`with_ip`、`oper_up`、`with_links`（均为 `integer`） |
| `device_options` | `object[]` | 可筛选设备选项列表，每项含 `value`（设备 ID）与 `label`（设备主机名） |
| `meta` | `object` | 快照元数据：`inventory_revision`（`object`）、`dependency_watermark`（`null`）、`snapshot_at`（`string`）、`last_success_at`（`object`）、`cache_state`（`string`）、`stale_domains`（`string[]`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/interfaces?has_ip=true&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/cmdb/interfaces",
    params={"has_ip": "true", "page": "1", "page_size": "20"},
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
        "id": "intf-001",
        "device_id": "dev-001",
        "device_hostname": "sh-dc1-core-sw01",
        "device_ip": "198.51.100.11",
        "interface_name": "Vlan-interface100",
        "description": "Prod-GW",
        "interface_ip": "198.51.100.1",
        "admin_status": "up",
        "oper_status": "up",
        "interface_source": "shared_interface",
        "profile_editable": true,
        "interface_role": "uplink",
        "utilization_warn_pct": 60.0,
        "utilization_high_pct": 75.0,
        "utilization_critical_pct": 90.0,
        "ip_count": 1,
        "link_count": 0
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 20,
    "total_pages": 1,
    "summary": {
      "total": 1,
      "with_ip": 1,
      "oper_up": 1,
      "with_links": 0
    },
    "device_options": [
      { "value": "dev-001", "label": "sh-dc1-core-sw01" }
    ],
    "meta": {
      "inventory_revision": { "interfaces": 42 },
      "dependency_watermark": null,
      "snapshot_at": "2026-12-29T06:00:00+00:00",
      "last_success_at": { "interface_inventory": "2026-12-29T05:50:00Z" },
      "cache_state": "bypass",
      "stale_domains": []
    }
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "RESOURCE_SCOPE_DENIED",
    "message": "Insufficient permission for the interface scope"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 调用方无权访问任何站点或设备组的接口范围 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新接口监控画像（`PATCH /api/cmdb/interfaces/{interface_id}/monitoring-profile`）

### 1. 接口描述
- **功能说明**：更新指定持久化接口的监控角色分类与利用率三级告警阈值（预警/高/严重），并递增 `interfaces` 版本号及记录审计日志。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；校验调用方对目标接口所属设备的 `asset:update` 资源范围。
- **限额与约束**：请求体严格拒绝未知字段（`extra="forbid"`）；至少需提供 1 个非空字段；三档阈值合并现值后必须满足严格递增约束 `0 <= utilization_warn_pct < utilization_high_pct < utilization_critical_pct <= 100`。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/cmdb/interfaces/{interface_id}/monitoring-profile`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `interface_id` | Path | 是 | `string` | 接口 ID |
| `interface_role` | Body | 否 | `string \| null` | 接口角色，长度 `1..32`，枚举：`uplink`、`wan`、`transit`、`server`、`storage`、`management`、`access`、`loopback`、`other`、`unclassified` |
| `utilization_warn_pct` | Body | 否 | `number \| null` | 利用率预警阈值，有限数值，范围 `0..100` |
| `utilization_high_pct` | Body | 否 | `number \| null` | 利用率高告警阈值，有限数值，范围 `0..100` |
| `utilization_critical_pct` | Body | 否 | `number \| null` | 利用率严重告警阈值，有限数值，范围 `0..100` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`message` 为 `"Interface monitoring profile updated"`，`data` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 接口 ID |
| `device_id` | `string` | 所属设备 ID |
| `interface_name` | `string` | 接口名称 |
| `interface_role` | `string` | 更新后的接口角色 |
| `utilization_warn_pct` | `number` | 更新后的预警阈值 |
| `utilization_high_pct` | `number` | 更新后的高告警阈值 |
| `utilization_critical_pct` | `number` | 更新后的严重告警阈值 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/cmdb/interfaces/intf-001/monitoring-profile" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "interface_role": "wan",
    "utilization_warn_pct": 55,
    "utilization_high_pct": 75,
    "utilization_critical_pct": 90
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.patch(
    "/api/cmdb/interfaces/intf-001/monitoring-profile",
    json_body={
        "interface_role": "wan",
        "utilization_warn_pct": 55,
        "utilization_high_pct": 75,
        "utilization_critical_pct": 90,
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "intf-001",
    "device_id": "dev-001",
    "interface_name": "GigabitEthernet0/0/1",
    "interface_role": "wan",
    "utilization_warn_pct": 55.0,
    "utilization_high_pct": 75.0,
    "utilization_critical_pct": 90.0
  },
  "message": "Interface monitoring profile updated"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "utilization thresholds must satisfy 0 <= utilization_warn_pct < utilization_high_pct < utilization_critical_pct <= 100"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `VALUE_ERROR`（`detail` 字符串） | 未传任何更新字段、阈值不满足严格递增、或目标接口在授权范围内不存在 |
| `403` | `RESOURCE_SCOPE_DENIED` | 调用方无接口更新范围权限 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 单设备 SNMP 刷新接口表（`POST /api/cmdb/devices/{device_id}/interfaces/snmp-refresh`）

### 1. 接口描述
- **功能说明**：对单台网络设备同步触发 SNMP 实时采集，刷新接口状态、MAC、MTU 及承载容量信息，并写入 `CMDB_INTERFACE_SNMP_REFRESH` 审计日志。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；服务端按 `asset:update` 校验调用方对该设备的资源范围权限。
- **限额与约束**：同步执行实时 SNMP 采集；设备必须启用 SNMP 采集策略并已配置可用 SNMP 只读凭据及有效管理 IP。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/cmdb/devices/{device_id}/interfaces/snmp-refresh`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_id` | Path | 是 | `string` | 目标设备 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`{"success": true, "data": {...}}`（不含 `message` 字段），`data` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `device_id` | `string` | 设备 ID |
| `interface_count` | `integer` | 本次 SNMP 采集到的接口总数 |
| `updated_count` | `integer` | 写入/更新成功的接口数量 |
| `mac_available` | `boolean` | 接口 MAC 信息是否完整可用 |
| `mtu_available` | `boolean` | 接口 MTU 信息是否完整可用 |
| `skipped_interfaces` | `string[] \| integer` | 因名称异常被跳过的接口列表或统计 |
| `carrier_capacity` | `object \| null` | 采集到的承载容量信息 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/cmdb/devices/dev-001/interfaces/snmp-refresh" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/cmdb/devices/dev-001/interfaces/snmp-refresh")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "device_id": "dev-001",
    "interface_count": 56,
    "updated_count": 56,
    "mac_available": true,
    "mtu_available": true,
    "skipped_interfaces": [],
    "carrier_capacity": null
  }
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "该设备尚未配置可用的 SNMP 只读凭据。"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `DEVICE_NOT_FOUND`（`detail`: `"设备不存在"`） | 指定设备不存在 |
| `409` | `SNMP_PRECONDITION_FAILED`（`detail` 中文说明） | 设备关闭 SNMP 采集、缺少管理 IP 或未配置可用 SNMP 只读凭据 |
| `502` | `SNMP_READ_FAILED`（`detail` 中文说明） | 读取设备 SNMP 接口状态失败（网络不通或只读权限不足） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 触发 CMDB 接口状态异步采集（`POST /api/cmdb/interfaces/sync`）

### 1. 接口描述
- **功能说明**：异步创建并启动 CMDB CLI 接口状态采集任务（`job_type="interface_collection"`），同时在后台同步触发目标设备的 VRF 自动发现。未指定 `device_ids` 时采集授权范围内全部在线网络设备；若同授权范围已有在途任务则复用该任务并返回 `reused: true`。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；校验 `asset:update` 范围，无站点/设备组权限时返回 `403 RESOURCE_SCOPE_DENIED`。
- **限额与约束**：`device_ids` 数组上限 `200` 台；单作业超时 `180` 秒，站点并发 `6`、厂商并发 `10`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/cmdb/interfaces/sync`
- **请求头**：`Content-Type: application/json`（传入请求体时）及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `device_ids` | Body | 否 | `string[]` | 指定采集的目标设备 ID 列表，最多 `200` 个；省略或传空数组表示采集授权范围内全部在线网络设备 |

### 4. 输出参数
- **成功状态码**：`202 Accepted`
- **响应头**：公共响应头。
- **响应体**：标准包裹 `data` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `started` | `boolean` | 新建任务时为 `true`（复用在途任务时不返回该字段） |
| `reused` | `boolean` | 复用同范围在途任务时返回 `true` |
| `job_id` | `string` | 异步采集任务 ID |
| `collector` | `string` | 采集器标识，新建任务时为 `"cmdb_cli_snapshot_v1"` |
| `job` | `object` | 紧凑作业详情对象（仅返回 `queued`/`running`/`failed`/`timeout` 目标，最多 100 条） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/cmdb/interfaces/sync" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "device_ids": ["dev-001", "dev-002"]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/cmdb/interfaces/sync",
    json_body={
        "device_ids": ["dev-001", "dev-002"],
    },
)
print(result)
```
- **成功响应示例（202）**：
```json
{
  "success": true,
  "data": {
    "started": true,
    "job_id": "job-intf-01j8001",
    "collector": "cmdb_cli_snapshot_v1",
    "job": {
      "id": "job-intf-01j8001",
      "job_type": "interface_collection",
      "status": "queued",
      "task_name": "CMDB接口状态采集"
    }
  },
  "message": "接口状态采集任务已启动"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": "当前没有在线网络设备可采集接口状态"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 调用方无接口采集范围权限 |
| `409` | `NO_SYNC_TARGETS`（`detail` 中文说明） | 未找到可采集接口的目标设备，或当前无在线网络设备 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 CMDB 接口采集任务状态（`GET /api/cmdb/interfaces/sync/{job_id}`）

### 1. 接口描述
- **功能说明**：按任务 ID 查询 CMDB 接口采集任务执行进度与失败/超时目标明细。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；非全局管理员必须具备任务关联的全部目标及 `auth_scope` 的 `asset:view` 可见范围，否则返回 `403 RESOURCE_SCOPE_DENIED`。
- **限额与约束**：仅允许查询 `job_type="interface_collection"` 的任务；目标明细仅返回处于 `queued`/`running`/`failed`/`timeout` 状态的最多 100 条记录。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/interfaces/sync/{job_id}`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 接口采集任务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`data` 为紧凑作业对象，主要字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 任务 ID |
| `job_type` | `string` | 固定为 `"interface_collection"` |
| `task_name` | `string` | 任务名称 |
| `status` | `string` | 任务状态（如 `queued`、`running`、`completed`、`failed`） |
| `created_by` | `string` | 发起人用户名 |
| `targets` | `object[]` | 未成功/在途目标明细（最多 100 条） |
| `created_at` | `string \| null` | 创建时间 |
| `updated_at` | `string \| null` | 更新时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/interfaces/sync/job-intf-01j8001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/cmdb/interfaces/sync/job-intf-01j8001")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "job-intf-01j8001",
    "job_type": "interface_collection",
    "task_name": "CMDB接口状态采集",
    "status": "completed",
    "created_by": "ops_admin",
    "targets": []
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "接口采集任务不存在"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 任务包含超出调用方授权范围的目标设备 |
| `404` | `JOB_NOT_FOUND`（`detail` 字符串） | 任务不存在或任务类型不是 `interface_collection` |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 CMDB 字段权威数据质量报告（`GET /api/cmdb/data-quality/field-authority`）

### 1. 接口描述
- **功能说明**：统计 CMDB 与 IPAM 核心外键/引用字段的权威一致性问题（共 13 项检查指标）并返回整改建议。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色。
- **限额与约束**：只读聚合统计接口，无分页参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/data-quality/field-authority`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹 `data` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `scope` | `string` | 固定为 `"cmdb_ipam_field_authority"` |
| `summary` | `object` | 总体基数与问题总数：`devices`、`interfaces`、`ip_addresses`、`topology_links`、`issue_count`（均为 `integer`） |
| `issues` | `object` | 13 项分项问题计数（均为 `integer`）：`site_id_missing`、`site_id_orphaned`、`site_name_mismatch`、`asset_id_orphaned`、`asset_device_ip_mismatch`、`duplicate_asset_links`、`ip_missing_interface_id`、`ip_orphaned_interface_id`、`topology_missing_interface_id`、`topology_orphaned_interface_id`、`duplicate_vrf_names`、`duplicate_site_vlans`、`prefix_scope_missing` |
| `recommendations` | `string[]` | 建议执行的数据修复步骤列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/data-quality/field-authority" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/cmdb/data-quality/field-authority")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "scope": "cmdb_ipam_field_authority",
    "summary": {
      "devices": 120,
      "interfaces": 4800,
      "ip_addresses": 960,
      "topology_links": 310,
      "issue_count": 3
    },
    "issues": {
      "site_id_missing": 2,
      "site_id_orphaned": 0,
      "site_name_mismatch": 0,
      "asset_id_orphaned": 0,
      "asset_device_ip_mismatch": 0,
      "duplicate_asset_links": 0,
      "ip_missing_interface_id": 1,
      "ip_orphaned_interface_id": 0,
      "topology_missing_interface_id": 0,
      "topology_orphaned_interface_id": 0,
      "duplicate_vrf_names": 0,
      "duplicate_site_vlans": 0,
      "prefix_scope_missing": 0
    },
    "recommendations": [
      "Backfill devices.site_id before freezing devices.site."
    ]
  },
  "message": ""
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

## 回填 CMDB 确定性权威引用字段（`POST /api/cmdb/data-quality/backfill-authority`）

### 1. 接口描述
- **功能说明**：对存在唯一确定映射的历史记录执行外键回填（`devices.site_id`、`ip_addresses.interface_id`、`topology_links.source_interface_id` 与 `target_interface_id`），更新 CMDB 缓存版本、记录审计事件并返回回填后最新质量报告。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：仅当名称/编码匹配结果唯一（命中数等于 1）时才执行回填，避免歧义误写。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/cmdb/data-quality/backfill-authority`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`message` 为 `"Authority references backfilled"`，`data` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `updated` | `object` | 各字段回填数量：`devices_site_id`、`ip_addresses_interface_id`、`topology_source_interface_id`、`topology_target_interface_id`（均为 `integer`） |
| `quality` | `object` | 回填完成后最新的字段权威数据质量报告（结构同 `GET /api/cmdb/data-quality/field-authority`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/cmdb/data-quality/backfill-authority" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/cmdb/data-quality/backfill-authority")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "updated": {
      "devices_site_id": 2,
      "ip_addresses_interface_id": 1,
      "topology_source_interface_id": 0,
      "topology_target_interface_id": 0
    },
    "quality": {
      "scope": "cmdb_ipam_field_authority",
      "summary": {
        "devices": 120,
        "interfaces": 4800,
        "ip_addresses": 960,
        "topology_links": 310,
        "issue_count": 0
      },
      "issues": {
        "site_id_missing": 0
      },
      "recommendations": []
    }
  },
  "message": "Authority references backfilled"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询租户列表（`GET /api/cmdb/tenants`）

### 1. 接口描述
- **功能说明**：获取当前单组织模式下的默认租户记录（`tenant-default`）。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色。
- **限额与约束**：单组织模式下仅返回默认租户（最多 1 条记录）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/tenants`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`data` 为 `object[]`（`tenants` 表行记录，含 `id`、名称与元数据字段）。

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 租户 ID（固定返回 `"tenant-default"`） |
| `name` | `string \| null` | 租户名称 |
| `description` | `string \| null` | 租户描述 |
| `created_at` | `string \| null` | 创建时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/tenants" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/cmdb/tenants")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": [
    {
      "id": "tenant-default",
      "name": "Default Organization",
      "description": "Default single-organization tenant"
    }
  ],
  "message": ""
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

## 创建租户（已下线）（`POST /api/cmdb/tenants`）

### 1. 接口描述
- **功能说明**：多租户创建入口；单组织模式下该接口已永久禁用，调用后恒返回 `410 Gone`。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：路由声明默认状态码 `410`，直接抛出 `MULTI_TENANCY_DISABLED`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/cmdb/tenants`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：无成功返回（恒返回 `410 Gone`）
- **响应头**：公共响应头。
- **响应体**：错误对象 `detail` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `detail.code` | `string` | 固定为 `"MULTI_TENANCY_DISABLED"` |
| `detail.message` | `string` | `"Tenant management is disabled in single-organization mode"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/cmdb/tenants" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/cmdb/tenants")
print(result)
```
- **成功响应示例**：
> 本接口在单组织模式下已下线，无 `2xx` 成功响应，始终返回如下 `410 Gone` 响应：
```json
{
  "detail": {
    "code": "MULTI_TENANCY_DISABLED",
    "message": "Tenant management is disabled in single-organization mode"
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permissions"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `410` | `MULTI_TENANCY_DISABLED` | 单组织模式下已禁用租户管理 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新租户（已下线）（`PUT /api/cmdb/tenants/{tenant_id}`）

### 1. 接口描述
- **功能说明**：多租户更新入口；单组织模式下该接口已永久禁用，调用后恒返回 `410 Gone`。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：单组织模式下直接抛出 `MULTI_TENANCY_DISABLED`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/cmdb/tenants/{tenant_id}`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tenant_id` | Path | 是 | `string` | 租户 ID |

### 4. 输出参数
- **成功状态码**：无成功返回（恒返回 `410 Gone`）
- **响应头**：公共响应头。
- **响应体**：错误对象 `detail` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `detail.code` | `string` | 固定为 `"MULTI_TENANCY_DISABLED"` |
| `detail.message` | `string` | `"Tenant management is disabled in single-organization mode"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/cmdb/tenants/tenant-default" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put("/api/cmdb/tenants/tenant-default")
print(result)
```
- **成功响应示例**：
> 本接口在单组织模式下已下线，无 `2xx` 成功响应，始终返回如下 `410 Gone` 响应：
```json
{
  "detail": {
    "code": "MULTI_TENANCY_DISABLED",
    "message": "Tenant management is disabled in single-organization mode"
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permissions"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `410` | `MULTI_TENANCY_DISABLED` | 单组织模式下已禁用租户管理 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除租户（已下线）（`DELETE /api/cmdb/tenants/{tenant_id}`）

### 1. 接口描述
- **功能说明**：多租户删除入口；单组织模式下该接口已永久禁用，调用后恒返回 `410 Gone`。
- **鉴权与权限**：需登录且具备 `Administrator` 角色。
- **限额与约束**：单组织模式下直接抛出 `MULTI_TENANCY_DISABLED`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/cmdb/tenants/{tenant_id}`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tenant_id` | Path | 是 | `string` | 租户 ID |

### 4. 输出参数
- **成功状态码**：`410 Gone`（本接口无 `2xx` 返回）
- **响应头**：公共响应头。
- **响应体**：错误对象 `detail` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `detail.code` | `string` | 固定为 `"MULTI_TENANCY_DISABLED"` |
| `detail.message` | `string` | `"Tenant management is disabled in single-organization mode"` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/cmdb/tenants/tenant-default" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/cmdb/tenants/tenant-default")
print(result)
```
- **成功响应示例**：
> 本接口在单组织模式下已下线，无 `2xx` 成功响应，始终返回如下 `410 Gone` 响应：
```json
{
  "detail": {
    "code": "MULTI_TENANCY_DISABLED",
    "message": "Tenant management is disabled in single-organization mode"
  }
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permissions"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `410` | `MULTI_TENANCY_DISABLED` | 单组织模式下已禁用租户管理 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询站点列表（`GET /api/cmdb/sites`）

### 1. 接口描述
- **功能说明**：查询授权范围内的 CMDB 站点列表；支持按站点编码/名称模糊检索，传 `page` 时返回去重分页包裹，省略 `page` 时走参考读缓存并返回去重全量数组。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；按 `asset:view` 范围隔离，越权指定 `tenant_id` 返回 `403 RESOURCE_SCOPE_DENIED`。
- **限额与约束**：`page` 可选且 `>= 1`；`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/sites`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tenant_id` | Query | 否 | `string` | 按租户 ID 筛选，默认 `""` |
| `q` | Query | 否 | `string` | 按 `site_code` 或 `site_name` 模糊搜索，默认 `""` |
| `page` | Query | 否 | `integer \| null` | 页码（`>= 1`）；省略时返回全量数组，传入时返回分页对象 |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20`（仅传 `page` 时生效） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹；未传 `page` 时 `data` 为站点对象数组 `object[]`，传入 `page` 时 `data` 为分页对象 `{items, total, page, page_size, total_pages}`。站点对象字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 站点 ID |
| `site_code` | `string` | 站点编码 |
| `site_name` | `string` | 站点名称 |
| `country` | `string \| null` | 国家 |
| `state_province` | `string \| null` | 省份/州 |
| `city` | `string \| null` | 城市 |
| `district` | `string \| null` | 区县 |
| `contact_name` | `string \| null` | 联系人 |
| `contact_phone` | `string \| null` | 联系电话 |
| `contact_email` | `string \| null` | 联系邮箱 |
| `timezone` | `string \| null` | 时区（默认 `"Asia/Shanghai"`） |
| `address` | `string \| null` | 详细地址 |
| `status` | `string` | 状态：`active`、`planned`、`staging`、`decommissioned`、`offline` |
| `tenant_id` | `string` | 所属租户 ID |
| `created_at` | `string \| null` | 创建时间 |
| `updated_at` | `string \| null` | 更新时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/sites?q=上海&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/cmdb/sites", params={"q": "上海", "page": "1", "page_size": "20"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": "site-sh01",
        "site_code": "SITE-SH01",
        "site_name": "上海一区机房",
        "country": "中国",
        "state_province": "上海市",
        "city": "上海市",
        "district": "浦东新区",
        "contact_name": "张运维",
        "contact_phone": "+86-13800138000",
        "contact_email": "ops@example.com",
        "timezone": "Asia/Shanghai",
        "address": "张江高科技园区 100 号",
        "status": "active",
        "tenant_id": "tenant-default",
        "created_at": "2026-10-01T00:00:00+00:00",
        "updated_at": "2026-10-01T00:00:00+00:00"
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 20,
    "total_pages": 1
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "RESOURCE_SCOPE_DENIED",
    "message": "Requested tenant is outside your scope"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 请求的 `tenant_id` 超出调用方授权范围 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 导出站点列表 CSV（`GET /api/cmdb/sites/export`）

### 1. 接口描述
- **功能说明**：将授权范围内匹配条件的站点数据导出为带 UTF-8 BOM 的 CSV 文件（`sites_export.csv`）。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；按 `asset:view` 范围隔离。
- **限额与约束**：导出固定 15 列中文表头（站点编码、站点名称、国家、省份 / 州、城市、区县、联系人、联系电话、联系邮箱、时区、详细地址、状态、租户、创建时间、更新时间）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/sites/export`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tenant_id` | Query | 否 | `string` | 按租户 ID 筛选，默认 `""` |
| `q` | Query | 否 | `string` | 按站点编码或名称模糊搜索，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：
  - `Content-Type: text/csv; charset=utf-8`
  - `Content-Disposition: attachment; filename="sites_export.csv"`
- **响应体**：UTF-8 BOM 编码的 CSV 文本流。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/sites/export?q=上海" \
  -H "Authorization: Bearer <jwt_token>" \
  -o sites_export.csv
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.request("GET", "/api/cmdb/sites/export", params={"q": "上海"})
with open("sites_export.csv", "wb") as fp:
    fp.write(resp.raw_body)
```
- **成功响应示例**：
```csv
站点编码,站点名称,国家,省份 / 州,城市,区县,联系人,联系电话,联系邮箱,时区,详细地址,状态,租户,创建时间,更新时间
SITE-SH01,上海一区机房,中国,上海市,上海市,浦东新区,张运维,+86-13800138000,ops@example.com,Asia/Shanghai,张江高科技园区 100 号,active,tenant-default,2026-10-01T00:00:00+00:00,2026-10-01T00:00:00+00:00
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "RESOURCE_SCOPE_DENIED",
    "message": "Requested tenant is outside your scope"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 请求的 `tenant_id` 超出调用方授权范围 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 批量导入站点（`POST /api/cmdb/sites/import`）

### 1. 接口描述
- **功能说明**：批量导入站点记录；采用事务级原子预检（同批次重名与库内重名检测，PostgreSQL 下加租户级咨询锁），任一行预检或入库失败将整体回滚并返回行级错误列表（行号从 `2` 开始对应电子表格数据行）。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；受许可证 `max_sites` 配额约束，成功导入后记录 `site.import` 审计并刷新参考/机柜缓存。
- **限额与约束**：`rows` 数组长度范围 `1..1000`；`site_code` 由服务端自动生成（`SITE-<12位十六进制>`），入参即使传值也会被服务端生成的编码覆盖；当 `country` 为中国时 `contact_phone` 需满足中国号段/国际号码格式。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/cmdb/sites/import`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `rows` | Body | 是 | `object[]` | 待导入站点行列表，长度 `1..1000` |
| `rows[].site_name` | Body | 是 | `string` | 站点名称，长度 `1..100` |
| `rows[].site_code` | Body | 否 | `string \| null` | 可选站点编码（服务端入库时统一自动生成） |
| `rows[].country` | Body | 否 | `string` | 国家，默认 `""` |
| `rows[].state_province` | Body | 否 | `string` | 省份/州，默认 `""` |
| `rows[].city` | Body | 否 | `string` | 城市，默认 `""` |
| `rows[].district` | Body | 否 | `string` | 区县，默认 `""` |
| `rows[].contact_name` | Body | 否 | `string` | 联系人，默认 `""` |
| `rows[].contact_phone` | Body | 否 | `string` | 联系电话，默认 `""` |
| `rows[].contact_email` | Body | 否 | `string` | 联系邮箱，默认 `""` |
| `rows[].timezone` | Body | 否 | `string` | 时区，默认 `"Asia/Shanghai"` |
| `rows[].address` | Body | 否 | `string` | 详细地址，默认 `""` |
| `rows[].status` | Body | 否 | `string` | 状态：`active`、`planned`、`staging`、`decommissioned`、`offline`，默认 `"active"` |
| `rows[].tenant_id` | Body | 否 | `string` | 租户 ID（受租户写入策略覆盖），默认 `"tenant-default"` |

### 4. 输出参数
- **成功状态码**：`200 OK`（预检或行错误回滚也返回 `200 OK`，通过 `failed` 与 `errors` 体现结果）
- **响应头**：公共响应头。
- **响应体**：标准包裹 `data` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `imported` | `integer` | 成功导入的站点数量（任一行失败回滚时为 `0`） |
| `failed` | `integer` | 失败行数量 |
| `errors` | `object[]` | 行级错误明细，每项含 `row`（`integer`，从 2 起）与 `message`（`string`） |
| `items` | `object[]` | 已创建的站点记录列表（回滚时为空数组 `[]`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/cmdb/sites/import" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "rows": [
      {
        "site_name": "北京二区机房",
        "country": "中国",
        "city": "北京市",
        "status": "active"
      }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/cmdb/sites/import",
    json_body={
        "rows": [
            {
                "site_name": "北京二区机房",
                "country": "中国",
                "city": "北京市",
                "status": "active",
            },
        ],
    },
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "imported": 1,
    "failed": 0,
    "errors": [],
    "items": [
      {
        "id": "site-a1b2c3d4e5f6",
        "site_code": "SITE-A1B2C3D4E5F6",
        "site_name": "北京二区机房",
        "country": "中国",
        "city": "北京市",
        "timezone": "Asia/Shanghai",
        "status": "active",
        "tenant_id": "tenant-default"
      }
    ]
  },
  "message": "Site import processed"
}
```
- **失败响应示例（预检失败回滚，200）**：
```json
{
  "success": true,
  "data": {
    "imported": 0,
    "failed": 1,
    "errors": [
      {
        "row": 2,
        "message": "站点名称已存在：北京二区机房"
      }
    ],
    "items": []
  },
  "message": "Site import preflight failed"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `LICENSE_QUOTA_EXCEEDED` | 超出许可证允许的最大站点数（`max_sites`） |
| `422` | `VALIDATION_ERROR` | `rows` 超出 `1..1000` 或字段校验（如电话/邮箱/状态枚举）不通过 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询单个站点详情（`GET /api/cmdb/sites/{site_id}`）

### 1. 接口描述
- **功能说明**：按站点 ID 获取单个站点的完整信息。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；服务端按 `asset:view` 校验目标站点访问范围。
- **限额与约束**：站点不存在返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/sites/{site_id}`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Path | 是 | `string` | 站点 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`data` 为站点对象（字段同 `GET /api/cmdb/sites` 单项）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/sites/site-sh01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/cmdb/sites/site-sh01")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "site-sh01",
    "site_code": "SITE-SH01",
    "site_name": "上海一区机房",
    "country": "中国",
    "city": "上海市",
    "timezone": "Asia/Shanghai",
    "status": "active",
    "tenant_id": "tenant-default"
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "Site not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 无权访问目标站点 |
| `404` | `SITE_NOT_FOUND`（`detail`: `"Site not found"`） | 指定站点不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建站点（`POST /api/cmdb/sites`）

### 1. 接口描述
- **功能说明**：新建 CMDB 站点记录，自动生成站点编码（`SITE-<12位十六进制>`），刷新参考与机柜读缓存并记录 `site.create` 审计事件。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；受许可证 `max_sites` 配额限制。
- **限额与约束**：`site_code` 由服务端自动生成并覆盖入参；当 `country` 属于中国取值集合时，`contact_phone` 须满足中国手机/固话或国际号码正则。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/cmdb/sites`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_name` | Body | 是 | `string` | 站点名称，长度 `1..100` |
| `site_code` | Body | 否 | `string \| null` | 可选站点编码（服务端自动生成） |
| `country` | Body | 否 | `string` | 国家，默认 `""` |
| `state_province` | Body | 否 | `string` | 省份/州，默认 `""` |
| `city` | Body | 否 | `string` | 城市，默认 `""` |
| `district` | Body | 否 | `string` | 区县，默认 `""` |
| `contact_name` | Body | 否 | `string` | 联系人姓名，默认 `""` |
| `contact_phone` | Body | 否 | `string` | 联系电话，默认 `""` |
| `contact_email` | Body | 否 | `string` | 联系邮箱，默认 `""` |
| `timezone` | Body | 否 | `string` | 时区，默认 `"Asia/Shanghai"` |
| `address` | Body | 否 | `string` | 详细地址，默认 `""` |
| `status` | Body | 否 | `string` | 站点状态：`active`、`planned`、`staging`、`decommissioned`、`offline`，默认 `"active"` |
| `tenant_id` | Body | 否 | `string` | 租户 ID（受租户写入策略覆盖），默认 `"tenant-default"` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`message` 为 `"Site created"`，`data` 为新建站点对象（字段同 `GET /api/cmdb/sites` 单项）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/cmdb/sites" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "site_name": "广州三区机房",
    "country": "中国",
    "state_province": "广东省",
    "city": "广州市",
    "status": "active"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/cmdb/sites",
    json_body={
        "site_name": "广州三区机房",
        "country": "中国",
        "state_province": "广东省",
        "city": "广州市",
        "status": "active",
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "site-1234567890ab",
    "site_code": "SITE-1234567890AB",
    "site_name": "广州三区机房",
    "country": "中国",
    "state_province": "广东省",
    "city": "广州市",
    "timezone": "Asia/Shanghai",
    "status": "active",
    "tenant_id": "tenant-default",
    "created_at": "2026-12-29T06:00:00+00:00",
    "updated_at": "2026-12-29T06:00:00+00:00"
  },
  "message": "Site created"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "Site code already exists: SITE-1234567890AB"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `VALUE_ERROR`（`detail` 字符串） | 站点编码冲突 |
| `403` | `LICENSE_QUOTA_EXCEEDED` | 超出许可证 `max_sites` 配额 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新站点（`PUT /api/cmdb/sites/{site_id}`）

### 1. 接口描述
- **功能说明**：部分更新指定站点字段（忽略 `tenant_id`），更新 CMDB 参考版本并刷新参考与机柜读缓存，记录 `site.update` 审计事件。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；服务端按 `asset:update` 校验目标站点权限范围。
- **限额与约束**：系统保留默认站点禁止改名或修改 `site_code`；修改后的 `site_code` 不得与其他站点重复。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/cmdb/sites/{site_id}`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Path | 是 | `string` | 站点 ID |
| `site_code` | Body | 否 | `string \| null` | 站点编码（系统保留站点不可修改） |
| `site_name` | Body | 否 | `string \| null` | 站点名称（系统保留站点不可修改） |
| `country` | Body | 否 | `string \| null` | 国家（可清空） |
| `state_province` | Body | 否 | `string \| null` | 省份/州（可清空） |
| `city` | Body | 否 | `string \| null` | 城市（可清空） |
| `district` | Body | 否 | `string \| null` | 区县（可清空） |
| `contact_name` | Body | 否 | `string \| null` | 联系人姓名（可清空） |
| `contact_phone` | Body | 否 | `string \| null` | 联系电话（可清空） |
| `contact_email` | Body | 否 | `string \| null` | 联系邮箱（可清空） |
| `timezone` | Body | 否 | `string \| null` | 时区 |
| `address` | Body | 否 | `string \| null` | 详细地址（可清空） |
| `status` | Body | 否 | `string \| null` | 站点状态：`active`、`planned`、`staging`、`decommissioned`、`offline` |
| `tenant_id` | Body | 否 | `string \| null` | 仅作 schema 兼容，服务端会忽略该字段 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`message` 为 `"Site updated"`，`data` 为更新后的站点对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/cmdb/sites/site-1234567890ab" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "address": "天河区科韵路 88 号",
    "status": "active"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/cmdb/sites/site-1234567890ab",
    json_body={"address": "天河区科韵路 88 号", "status": "active"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "site-1234567890ab",
    "site_code": "SITE-1234567890AB",
    "site_name": "广州三区机房",
    "address": "天河区科韵路 88 号",
    "status": "active",
    "tenant_id": "tenant-default"
  },
  "message": "Site updated"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "系统默认站点不能改名或修改编码，请新建普通站点。"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `VALUE_ERROR`（`detail` 字符串） | 尝试修改系统保留站点名称/编码，或 `site_code` 重复 |
| `403` | `RESOURCE_SCOPE_DENIED` | 无权更新目标站点 |
| `404` | `SITE_NOT_FOUND`（`detail`: `"Site not found"`） | 站点不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除站点（`DELETE /api/cmdb/sites/{site_id}`）

### 1. 接口描述
- **功能说明**：删除指定站点；如站点仍被其他 CMDB/DCIM 对象引用，可通过 `replacement_site_id` 先将引用迁移到目标站点再删除。仅存在空站点系统默认 VLAN 或历史拓扑发现任务残留时会自动清理。
- **鉴权与权限**：需登录且具备 `Administrator` 角色；同时校验待删除站点的 `asset:delete` 范围及替换站点的 `asset:update` 范围。
- **限额与约束**：存在受保护引用（资产、设备、机柜、ODF、光纤、空间规划等）且未指定替换站点（或未启用 `dcim` 模块但仍存在 DCIM 引用）时返回 `409 SITE_PROTECTED_REFERENCES`；替换站点不可等于待删除站点。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/cmdb/sites/{site_id}`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Path | 是 | `string` | 待删除站点 ID |
| `replacement_site_id` | Query | 否 | `string` | 删除前用于承接全部引用关系的替换站点 ID，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`message` 为 `"Site deleted"`，`data` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `deleted_site_id` | `string` | 已删除的站点 ID |
| `replacement_site_id` | `string \| null` | 承接引用的替换站点 ID |
| `replacement_site_code` | `string \| null` | 替换站点编码 |
| `migrated_references` | `object` | 迁移引用表名与计数映射（键为 `<table.column>`，值为 `integer`） |
| `cleaned_references` | `object` | 自动清理的空站点残留计数映射（如 `vlans`、`topology_discovery_runs`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/cmdb/sites/site-old01?replacement_site_id=site-sh01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete(
    "/api/cmdb/sites/site-old01",
    params={"replacement_site_id": "site-sh01"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "deleted_site_id": "site-old01",
    "replacement_site_id": "site-sh01",
    "replacement_site_code": "SITE-SH01",
    "migrated_references": {
      "devices.site_id": 2
    },
    "cleaned_references": {}
  },
  "message": "Site deleted"
}
```
- **失败响应示例（409）**：
```json
{
  "detail": {
    "code": "SITE_PROTECTED_REFERENCES",
    "message": "Site still has protected references and cannot be deleted",
    "reference_count": 3
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `VALUE_ERROR`（`detail` 字符串） | 替换站点与自身相同，或仍存在未清理的非受保护引用（如网段/VLAN/绑定） |
| `403` | `RESOURCE_SCOPE_DENIED` | 无权删除目标站点或无权更新替换站点 |
| `404` | `SITE_NOT_FOUND`（`detail`: `"Site not found"`） | 目标站点或替换站点不存在 |
| `409` | `SITE_PROTECTED_REFERENCES` | 站点仍有关联设备、资产或 DCIM 对象引用（`detail` 含 `reference_count`） |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 VRF 列表（`GET /api/cmdb/vrfs`）

### 1. 接口描述
- **功能说明**：查询授权租户范围的 VRF（虚拟路由转发实例）列表，支持按名称、RD 或描述模糊搜索与可选分页。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；按 `asset:view` 校验 `tenant_id` 范围。
- **限额与约束**：`page` 可选且 `>= 1`；`page_size` 范围 `1..100`（默认 `20`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/vrfs`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `tenant_id` | Query | 否 | `string` | 按租户 ID 筛选，默认 `""` |
| `q` | Query | 否 | `string` | 按 `vrf_name`、`rd` 或 `description` 模糊搜索，默认 `""` |
| `page` | Query | 否 | `integer \| null` | 页码（`>= 1`）；省略时返回全量数组 |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹；未传 `page` 时 `data` 为 `object[]`，传入 `page` 时 `data` 为分页对象 `{items, total, page, page_size, total_pages}`。VRF 对象字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | VRF ID |
| `vrf_name` | `string` | VRF 名称 |
| `rd` | `string \| null` | Route Distinguisher |
| `description` | `string \| null` | 描述 |
| `tenant_id` | `string` | 所属租户 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/vrfs?q=PROD&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/cmdb/vrfs", params={"q": "PROD", "page": "1", "page_size": "20"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "items": [
      {
        "id": "vrf-001",
        "vrf_name": "VRF-PROD",
        "rd": "65001:100",
        "description": "生产业务路由域",
        "tenant_id": "tenant-default"
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 20,
    "total_pages": 1
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "RESOURCE_SCOPE_DENIED",
    "message": "Requested tenant is outside your scope"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 请求的 `tenant_id` 超出授权范围 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 从在线设备自动发现并同步 VRF（`POST /api/cmdb/vrfs/sync`）

### 1. 接口描述
- **功能说明**：并发通过 CLI 扫描当前租户所有在线网络设备的 VRF 配置（含 RD、Import/Export RT 与接口绑定），去重后写入/更新 CMDB `vrfs` 表、同步 IPAM 地址空间与接口 `vrf_id`，并记录 `vrf.sync` 审计事件。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色。
- **限额与约束**：同步等待线程池扫描完成（最多 16 并发工作线程）；若无在线设备则返回全零统计。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/cmdb/vrfs/sync`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`message` 为 `"VRF sync completed"`，`data` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `target_devices` | `integer` | 纳入扫描的在线目标设备数 |
| `scanned_devices` | `integer` | 成功完成采集的设备数 |
| `discovered_vrfs` | `integer` | 去重后发现的 VRF 数量 |
| `created` | `integer` | 新建 VRF 数量 |
| `updated` | `integer` | 更新 VRF 数量 |
| `skipped_existing` | `integer` | 无变更跳过的已存在 VRF 数量 |
| `interfaces_bound` | `integer` | 自动绑定 `vrf_id` 的接口数量 |
| `failed_devices` | `object[]` | 采集失败设备明细（含 `device_id`、`hostname`、`status`、`error`） |
| `errors` | `object[]` | 错误摘要列表（含 `device_id`、`status`、`error`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/cmdb/vrfs/sync" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post("/api/cmdb/vrfs/sync")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "target_devices": 5,
    "scanned_devices": 5,
    "discovered_vrfs": 3,
    "created": 1,
    "updated": 1,
    "skipped_existing": 1,
    "interfaces_bound": 8,
    "failed_devices": [],
    "errors": []
  },
  "message": "VRF sync completed"
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permissions"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 VRF（`POST /api/cmdb/vrfs`）

### 1. 接口描述
- **功能说明**：新建 VRF 记录并自动创建对应的 IPAM 地址空间映射，递增 `vrfs` 缓存版本并记录 `vrf.create` 审计事件。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色。
- **限额与约束**：同租户内 `vrf_name` 必须唯一。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/cmdb/vrfs`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vrf_name` | Body | 是 | `string` | VRF 名称，长度 `1..100` |
| `rd` | Body | 否 | `string` | Route Distinguisher，默认 `""` |
| `description` | Body | 否 | `string` | 描述信息，默认 `""` |
| `tenant_id` | Body | 否 | `string` | 租户 ID（受租户写入策略覆盖），默认 `"tenant-default"` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`message` 为 `"VRF created"`，`data` 为新建 VRF 对象（字段同 `GET /api/cmdb/vrfs` 单项）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/cmdb/vrfs" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "vrf_name": "VRF-OFFICE",
    "rd": "65001:200",
    "description": "办公网路由域"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/cmdb/vrfs",
    json_body={"vrf_name": "VRF-OFFICE", "rd": "65001:200", "description": "办公网路由域"},
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "vrf-a1b2c3d4e5f6",
    "vrf_name": "VRF-OFFICE",
    "rd": "65001:200",
    "description": "办公网路由域",
    "tenant_id": "tenant-default"
  },
  "message": "VRF created"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "VRF name already exists: VRF-OFFICE"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `VALUE_ERROR`（`detail` 字符串） | 同租户下 `vrf_name` 已存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新 VRF（`PUT /api/cmdb/vrfs/{vrf_id}`）

### 1. 接口描述
- **功能说明**：部分更新指定 VRF（忽略 `tenant_id`），如有关联 IPAM 地址空间则同步更新其名称；记录 `vrf.update` 审计事件。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；按 `asset:update` 校验 VRF 所属租户范围。
- **限额与约束**：同租户内 `vrf_name` 与关联 IPAM 地址空间名称均不得重名；存在锁争用时返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/cmdb/vrfs/{vrf_id}`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vrf_id` | Path | 是 | `string` | VRF ID |
| `vrf_name` | Body | 否 | `string \| null` | VRF 名称，长度 `1..100` |
| `rd` | Body | 否 | `string \| null` | Route Distinguisher（可清空） |
| `description` | Body | 否 | `string \| null` | 描述信息（可清空） |
| `tenant_id` | Body | 否 | `string \| null` | 仅作 schema 兼容，服务端忽略 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`message` 为 `"VRF updated"`，`data` 为更新后的 VRF 对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/cmdb/vrfs/vrf-a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "description": "总部办公网隔离路由域"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put("/api/cmdb/vrfs/vrf-a1b2c3d4e5f6", json_body={"description": "总部办公网隔离路由域"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "vrf-a1b2c3d4e5f6",
    "vrf_name": "VRF-OFFICE",
    "rd": "65001:200",
    "description": "总部办公网隔离路由域",
    "tenant_id": "tenant-default"
  },
  "message": "VRF updated"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "VRF not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `VALUE_ERROR`（`detail` 字符串） | VRF 名称冲突、IPAM 地址空间名称冲突或锁等待超时 |
| `403` | `RESOURCE_SCOPE_DENIED` | 无权更新目标租户的 VRF |
| `404` | `VRF_NOT_FOUND`（`detail`: `"VRF not found"`） | VRF 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除 VRF（`DELETE /api/cmdb/vrfs/{vrf_id}`）

### 1. 接口描述
- **功能说明**：删除指定 VRF 及其自动创建的空 IPAM 地址空间映射，并记录 `vrf.delete` 审计事件。
- **鉴权与权限**：需登录且具备 `Administrator` 角色；按 `asset:delete` 校验 VRF 所属租户范围。
- **限额与约束**：若 VRF 或其关联 IPAM 地址空间仍被任何业务表引用，则拒绝删除并返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/cmdb/vrfs/{vrf_id}`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vrf_id` | Path | 是 | `string` | VRF ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`data` 为 `null`，`message` 为 `"VRF deleted"`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/cmdb/vrfs/vrf-a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/cmdb/vrfs/vrf-a1b2c3d4e5f6")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": null,
  "message": "VRF deleted"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "VRF cannot be deleted while resources or contexts still reference it: VRF references: interfaces.vrf_id"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `VALUE_ERROR`（`detail` 字符串） | 仍存在引用资源或维护锁超时 |
| `403` | `RESOURCE_SCOPE_DENIED` | 无权删除目标租户 VRF |
| `404` | `VRF_NOT_FOUND`（`detail`: `"VRF not found"`） | VRF 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 VLAN 列表（`GET /api/cmdb/vlans`）

### 1. 接口描述
- **功能说明**：查询授权范围内的 VLAN 台账（融合手工/发现记录与 CLI 采集快照观测），支持多维度筛选、关键字搜索、树形汇总与可选明细加载。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；按 `asset:view` 校验 `tenant_id` 与 `site_id` 范围。
- **限额与约束**：`q` 最长 `128` 字符；`page` 可选且 `>= 1`；`page_size` 范围 `1..100`（默认 `20`）；运行于 `REPEATABLE READ READ ONLY` 快照事务。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/vlans`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按站点 ID 筛选，默认 `""` |
| `tenant_id` | Query | 否 | `string` | 按租户 ID 筛选，默认 `""` |
| `q` | Query | 否 | `string` | 搜索 VLAN ID、前缀、网关、设备或业务名称，最大长度 `128`，默认 `""` |
| `status` | Query | 否 | `string` | 按状态筛选，默认 `"all"` |
| `asset_type` | Query | 否 | `string` | 按关联设备资产类型筛选，默认 `""` |
| `device_category` | Query | 否 | `string` | 按设备分类筛选，默认 `""` |
| `device_role` | Query | 否 | `string` | 按设备角色筛选，默认 `""` |
| `page` | Query | 否 | `integer \| null` | 页码（`>= 1`）；省略时返回全量数组 |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |
| `include_details` | Query | 否 | `boolean` | 是否在列表中内联完整端口/终端明细（导出场景使用），默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`X-CMDB-Cache`（`hit` / `miss` / `bypass`）及公共响应头。
- **响应体**：标准包裹；未传 `page` 时 `data` 为 `object[]`；传入 `page` 时 `data` 包含以下字段：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | VLAN 记录列表（含 `id`、`vlan_id`、`name`、`site_id`、`status`、`device_count`、`device_names`、`port_count`、`svi_count`、`svi_interfaces`、`description`、`gateway`、`gateway_device`、`gateway_interface`、`undocumented_port_count`、`arp_count`、`mac_count`、`endpoint_last_seen_at`，及 `include_details=true` 时的 `port_details`/`port_detail_rows`/`endpoint_details`） |
| `total` | `integer` | 匹配总条数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `site_summary` | `object[]` | 站点维度 VLAN 计数汇总 |
| `tree` | `object[]` | VLAN 作用域聚合树 |
| `summary` | `object` | 当前筛选集统计摘要 |
| `meta` | `object` | 快照元数据（`inventory_revision`、`dependency_watermark`、`snapshot_at`、`last_success_at`、`cache_state`、`stale_domains`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/vlans?site_id=site-sh01&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/cmdb/vlans",
    params={"site_id": "site-sh01", "page": "1", "page_size": "20"},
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
        "id": "vlan-001",
        "vlan_id": 100,
        "name": "PROD-APP",
        "site_id": "site-sh01",
        "status": "active",
        "device_count": 4,
        "port_count": 24,
        "svi_count": 2,
        "gateway": "198.51.100.1",
        "arp_count": 18,
        "mac_count": 20
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 20,
    "site_summary": [],
    "tree": [],
    "summary": {},
    "meta": {
      "inventory_revision": { "vlans": 10, "bindings": 4, "interfaces": 42 },
      "dependency_watermark": null,
      "snapshot_at": "2026-12-29T06:00:00+00:00",
      "last_success_at": { "vlan_inventory": "2026-12-29T05:50:00Z" },
      "cache_state": "bypass",
      "stale_domains": []
    }
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "RESOURCE_SCOPE_DENIED",
    "message": "Requested site is outside your scope"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 请求的 `tenant_id` 或 `site_id` 超出调用方授权范围 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询单个 VLAN 端口与终端详情（`GET /api/cmdb/vlans/{vlan_pk}/details`）

### 1. 接口描述
- **功能说明**：获取指定 VLAN（支持持久化主键或 `cmdb-vlan-observed:<site_or_unassigned>:<vlan_id>` 观测键）在站点/设备维度下的接入端口、ARP/MAC 终端明细及采集时间元数据。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；校验 `site_id`、目标 VLAN 及可选 `device_id` 的 `asset:view` 范围。
- **限额与约束**：`site_id` 与 `device_id` 最长 `128` 字符；传入的 `site_id` 须与该 VLAN 所属站点一致（否则返回 `404`）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/vlans/{vlan_pk}/details`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vlan_pk` | Path | 是 | `string` | VLAN 主键 ID 或 `cmdb-vlan-observed:<site>:<vlan_id>` |
| `site_id` | Query | 否 | `string` | 站点 ID 过滤（未分配站点传 `"unassigned"`），最大长度 `128`，默认 `""` |
| `device_id` | Query | 否 | `string` | 按单台设备 ID 过滤明细，最大长度 `128`，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`X-CMDB-Cache`（`hit` / `miss` / `bypass`）及公共响应头。
- **响应体**：标准包裹 `data` 字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `cmdb_observed_only` | `boolean` | 是否为仅来自 CLI 快照观测的 VLAN |
| `port_detail_rows` | `object[]` | 接入端口列表（含 `device_id`、`device_hostname`、`device_ip`、`interface_name`、`description`、`port_mode`、`tagging`、`source`） |
| `endpoint_details` | `object[]` | 关联 ARP/MAC 终端明细列表 |
| `meta` | `object` | 统计与采集时间元数据：`port_count`、`undocumented_port_count`、`arp_count`、`mac_count`（`integer`），`endpoint_last_seen_at`、`interface_collected_at`、`arp_collected_at`、`mac_collected_at`（`string`），`cache_state`（`string`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/vlans/vlan-001/details?site_id=site-sh01" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get("/api/cmdb/vlans/vlan-001/details", params={"site_id": "site-sh01"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "cmdb_observed_only": false,
    "port_detail_rows": [
      {
        "device_id": "dev-001",
        "device_hostname": "sh-dc1-acc-sw01",
        "device_ip": "198.51.100.12",
        "interface_name": "GigabitEthernet1/0/1",
        "description": "App-Server-01",
        "port_mode": "access",
        "tagging": "untagged",
        "source": "cmdb_cli_snapshot"
      }
    ],
    "endpoint_details": [],
    "meta": {
      "port_count": 1,
      "undocumented_port_count": 0,
      "arp_count": 0,
      "mac_count": 0,
      "endpoint_last_seen_at": "",
      "interface_collected_at": "2026-12-29T05:50:00Z",
      "arp_collected_at": "",
      "mac_collected_at": "",
      "cache_state": "bypass"
    }
  },
  "message": ""
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "VLAN not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 无权访问目标站点、VLAN 或设备 |
| `404` | `VLAN_NOT_FOUND`（`detail` 字符串） | VLAN 不存在或不在请求的 `site_id`/`device_id` 范围内 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 VLAN（`POST /api/cmdb/vlans`）

### 1. 接口描述
- **功能说明**：在指定站点（或全局）新建 VLAN 记录，递增 `vlans`、`bindings` 版本号并记录 `vlan.create` 审计事件。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；按 `asset:update` 校验目标 `site_id` 范围。
- **限额与约束**：`vlan_id` 范围 `1..4094`；同站点内 `vlan_id` 不得重复。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/cmdb/vlans`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vlan_id` | Body | 是 | `integer` | VLAN ID，范围 `1..4094` |
| `name` | Body | 是 | `string` | VLAN 名称，长度 `1..100` |
| `site_id` | Body | 否 | `string \| null` | 所属站点 ID，省略或 `null` 表示全局 |
| `status` | Body | 否 | `string` | 状态，默认 `"active"` |
| `tenant_id` | Body | 否 | `string` | 租户 ID（受租户写入策略覆盖），默认 `"tenant-default"` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`message` 为 `"VLAN created"`，`data` 为新建 VLAN 记录对象（`id`、`vlan_id`、`name`、`site_id`、`status`、`tenant_id`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/cmdb/vlans" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "vlan_id": 120,
    "name": "CORP-WIFI",
    "site_id": "site-sh01",
    "status": "active"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/cmdb/vlans",
    json_body={
        "vlan_id": 120,
        "name": "CORP-WIFI",
        "site_id": "site-sh01",
        "status": "active",
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "vlan-a1b2c3d4e5f6",
    "vlan_id": 120,
    "name": "CORP-WIFI",
    "site_id": "site-sh01",
    "status": "active",
    "tenant_id": "tenant-default"
  },
  "message": "VLAN created"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "VLAN 120 already exists in this site"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `VALUE_ERROR`（`detail` 字符串） | VLAN ID 越界或同站点内已存在 |
| `403` | `RESOURCE_SCOPE_DENIED` | 无权在目标站点创建 VLAN |
| `404` | `SITE_NOT_FOUND`（`detail`: `"Site not found"`） | 指定的 `site_id` 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新 VLAN（`PUT /api/cmdb/vlans/{vlan_pk}`）

### 1. 接口描述
- **功能说明**：部分更新指定 VLAN 记录（忽略 `tenant_id`），校验同站点内 `vlan_id` 唯一性并记录 `vlan.update` 审计事件。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；校验原 VLAN 及新 `site_id` 的 `asset:update` 范围。
- **限额与约束**：`vlan_id` 范围 `1..4094`；同站点内不得重复。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/cmdb/vlans/{vlan_pk}`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vlan_pk` | Path | 是 | `string` | VLAN 主键 ID |
| `vlan_id` | Body | 否 | `integer \| null` | VLAN ID，范围 `1..4094` |
| `name` | Body | 否 | `string \| null` | VLAN 名称 |
| `site_id` | Body | 否 | `string \| null` | 所属站点 ID（传 `null` 可清空为全局） |
| `status` | Body | 否 | `string \| null` | 状态 |
| `tenant_id` | Body | 否 | `string \| null` | 仅作 schema 兼容，服务端忽略 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`message` 为 `"VLAN updated"`，`data` 为更新后的 VLAN 对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/cmdb/vlans/vlan-a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "CORP-WIFI-PROD"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put("/api/cmdb/vlans/vlan-a1b2c3d4e5f6", json_body={"name": "CORP-WIFI-PROD"})
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "vlan-a1b2c3d4e5f6",
    "vlan_id": 120,
    "name": "CORP-WIFI-PROD",
    "site_id": "site-sh01",
    "status": "active",
    "tenant_id": "tenant-default"
  },
  "message": "VLAN updated"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "VLAN not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `VALUE_ERROR`（`detail` 字符串） | VLAN ID 越界或同站点内已存在 |
| `403` | `RESOURCE_SCOPE_DENIED` | 无权更新原 VLAN 或目标站点 |
| `404` | `VLAN_NOT_FOUND`（`detail`: `"VLAN not found"`） | VLAN 或新站点不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除 VLAN（`DELETE /api/cmdb/vlans/{vlan_pk}`）

### 1. 接口描述
- **功能说明**：删除指定 VLAN 记录，递增 `vlans`、`bindings` 版本号并记录 `vlan.delete` 审计事件。
- **鉴权与权限**：需登录且具备 `Administrator` 角色；校验 `asset:delete` 范围。
- **限额与约束**：若仍被 `vlan_business_bindings`、`interfaces.access_vlan`、手工 `prefixes` 引用，或发现型 VLAN 仍存在活跃设备观测，均拒绝删除并返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/cmdb/vlans/{vlan_pk}`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vlan_pk` | Path | 是 | `string` | VLAN 主键 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`data` 为 `null`，`message` 为 `"VLAN deleted"`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/cmdb/vlans/vlan-a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/cmdb/vlans/vlan-a1b2c3d4e5f6")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": null,
  "message": "VLAN deleted"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "Cannot delete VLAN: vlan_business_bindings.site_id=site-sh01,vlan_id=120 (1)"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `VALUE_ERROR`（`detail` 字符串） | VLAN 仍被业务绑定、接入端口、网段或活跃观测引用 |
| `403` | `RESOURCE_SCOPE_DENIED` | 无权删除目标 VLAN |
| `404` | `VLAN_NOT_FOUND`（`detail`: `"VLAN not found"`） | VLAN 不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 导出 VLAN 台账 CSV（`GET /api/cmdb/vlans/export`）

### 1. 接口描述
- **功能说明**：导出授权范围内 VLAN 及接入接口、网关、ARP/MAC 摘要、采集时间与业务归属信息为带 UTF-8 BOM 的 CSV 文件（`vlan_inventory.csv`）。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；按 `asset:view` 校验 `tenant_id` 与 `site_id` 范围。
- **限额与约束**：导出固定 16 列中文表头（站点、设备名称、设备IP、VLAN ID、VLAN描述、网关、网段、接入接口、接口描述、ARP/MAC信息、接口采集时间、ARP采集时间、MAC采集时间、业务系统、业务部门、负责人）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/vlans/export`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按站点 ID 筛选，默认 `""` |
| `tenant_id` | Query | 否 | `string` | 按租户 ID 筛选，默认 `""` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：
  - `Content-Type: text/csv; charset=utf-8`
  - `Content-Disposition: attachment; filename="vlan_inventory.csv"`
- **响应体**：UTF-8 BOM 编码的 CSV 文本流。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/vlans/export?site_id=site-sh01" \
  -H "Authorization: Bearer <jwt_token>" \
  -o vlan_inventory.csv
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.request("GET", "/api/cmdb/vlans/export", params={"site_id": "site-sh01"})
with open("vlan_inventory.csv", "wb") as fp:
    fp.write(resp.raw_body)
```
- **成功响应示例**：
```csv
站点,设备名称,设备IP,VLAN ID,VLAN描述,网关,网段,接入接口,接口描述,ARP/MAC信息,接口采集时间,ARP采集时间,MAC采集时间,业务系统,业务部门,负责人
上海一区机房,sh-dc1-acc-sw01,198.51.100.12,100,PROD-APP,198.51.100.1,198.51.100.0/24,GigabitEthernet1/0/1,App-Server-01,,2026-12-29T05:50:00Z,,,核心交易系统,基础架构部,张运维
```
- **失败响应示例（403）**：
```json
{
  "detail": {
    "code": "RESOURCE_SCOPE_DENIED",
    "message": "Requested site is outside your scope"
  }
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 请求的 `tenant_id` 或 `site_id` 超出调用方授权范围 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询 VLAN 业务归属绑定列表（`GET /api/cmdb/vlan-business-bindings`）

### 1. 接口描述
- **功能说明**：查询 VLAN 与业务系统/部门/负责人之间的归属绑定记录，支持按站点、VRF、VLAN ID、状态与关键词筛选及可选分页。
- **鉴权与权限**：需登录且具备 `Viewer` 及以上角色；按 `asset:view` 校验 `site_id` 范围。
- **限额与约束**：`vlan_id` 范围 `1..4094`；`status` 仅允许 `""`、`active`、`planned`、`retired`（否则返回 `422`）；运行于 `REPEATABLE READ READ ONLY` 快照事务。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/cmdb/vlan-business-bindings`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Query | 否 | `string` | 按站点 ID 筛选，默认 `""` |
| `vrf_id` | Query | 否 | `string` | 按 VRF ID 筛选，默认 `""` |
| `vlan_id` | Query | 否 | `integer \| null` | 按 VLAN ID 筛选，范围 `1..4094` |
| `q` | Query | 否 | `string` | 搜索业务系统、部门、负责人、描述或 VLAN ID，最大长度 `100`，默认 `""` |
| `status` | Query | 否 | `string` | 状态筛选：`""`、`active`、`planned`、`retired`，最大长度 `16`，默认 `""` |
| `page` | Query | 否 | `integer \| null` | 页码（`>= 1`）；省略时返回全量数组 |
| `page_size` | Query | 否 | `integer` | 每页条数，范围 `1..100`，默认 `20` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`X-CMDB-Cache`（`hit` / `miss` / `bypass`）及公共响应头。
- **响应体**：标准包裹；未传 `page` 时 `data` 为 `object[]`，传入 `page` 时 `data` 为分页对象 `{items, total, page, page_size, total_pages, meta}`。绑定对象字段如下：

| 参数名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 绑定 ID |
| `site_id` | `string` | 站点 ID（全局为空串 `""`） |
| `vrf_id` | `string` | VRF ID（未指定为空串 `""`） |
| `vlan_id` | `integer` | VLAN ID |
| `business_system` | `string` | 业务系统名称 |
| `department` | `string` | 归属部门 |
| `owner` | `string` | 负责人 |
| `business_level` | `string` | 业务等级：`P1`、`P2`、`P3`、`P4` |
| `status` | `string` | 状态：`active`、`planned`、`retired` |
| `description` | `string` | 说明 |
| `site_name` | `string \| null` | 站点名称 |
| `site_code` | `string \| null` | 站点编码 |
| `vrf_name` | `string \| null` | VRF 名称 |
| `vlan_name` | `string \| null` | VLAN 名称 |
| `vlan_status` | `string \| null` | VLAN 状态 |
| `created_at` | `string \| null` | 创建时间 |
| `updated_at` | `string \| null` | 更新时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/cmdb/vlan-business-bindings?site_id=site-sh01&status=active&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.get(
    "/api/cmdb/vlan-business-bindings",
    params={
        "site_id": "site-sh01",
        "status": "active",
        "page": "1",
        "page_size": "20",
    },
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
        "id": "vlan-biz-01",
        "site_id": "site-sh01",
        "vrf_id": "vrf-001",
        "vlan_id": 100,
        "business_system": "核心交易系统",
        "department": "基础架构部",
        "owner": "张运维",
        "business_level": "P1",
        "status": "active",
        "description": "生产核心区 VLAN",
        "site_name": "上海一区机房",
        "site_code": "SITE-SH01",
        "vrf_name": "VRF-PROD",
        "vlan_name": "PROD-APP",
        "vlan_status": "active"
      }
    ],
    "total": 1,
    "page": 1,
    "page_size": 20,
    "total_pages": 1,
    "meta": {
      "inventory_revision": { "bindings": 4 },
      "dependency_watermark": null,
      "snapshot_at": "2026-12-29T06:00:00+00:00",
      "last_success_at": {},
      "cache_state": "bypass",
      "stale_domains": []
    }
  },
  "message": ""
}
```
- **失败响应示例（422）**：
```json
{
  "detail": "status must be active, planned, retired, or empty"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 请求的 `site_id` 超出授权范围 |
| `422` | `INVALID_STATUS`（`detail` 字符串） | `status` 非 `active`/`planned`/`retired` 或空串 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建 VLAN 业务归属绑定（`POST /api/cmdb/vlan-business-bindings`）

### 1. 接口描述
- **功能说明**：为指定站点/VRF 范围下的已有 VLAN 创建业务系统归属绑定，递增 `bindings` 版本号并记录 `vlan_business_binding.create` 审计事件。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；按 `asset:update` 校验目标 `site_id` 范围。
- **限额与约束**：目标 VLAN 必须已存在于对应 `site_id`（或全局）作用域内；同 `(site_id, vrf_id, vlan_id, LOWER(business_system))` 不得重复。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/cmdb/vlan-business-bindings`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `site_id` | Body | 否 | `string` | 站点 ID，空串表示全局作用域，默认 `""` |
| `vrf_id` | Body | 否 | `string` | VRF ID，默认 `""` |
| `vlan_id` | Body | 是 | `integer` | VLAN ID，范围 `1..4094` |
| `business_system` | Body | 是 | `string` | 业务系统名称，长度 `1..160` |
| `department` | Body | 否 | `string` | 归属部门，默认 `""` |
| `owner` | Body | 否 | `string` | 负责人，默认 `""` |
| `business_level` | Body | 否 | `string` | 业务等级：`P1`、`P2`、`P3`、`P4`，默认 `"P3"` |
| `status` | Body | 否 | `string` | 状态：`active`、`planned`、`retired`，默认 `"active"` |
| `description` | Body | 否 | `string` | 描述说明，默认 `""` |

### 4. 输出参数
- **成功状态码**：`201 Created`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`message` 为 `"VLAN business binding created"`，`data` 为新建绑定记录对象（`id`、`site_id`、`vrf_id`、`vlan_id`、`business_system`、`department`、`owner`、`business_level`、`status`、`description`、`created_at`、`updated_at`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/cmdb/vlan-business-bindings" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "site_id": "site-sh01",
    "vrf_id": "vrf-001",
    "vlan_id": 100,
    "business_system": "核心交易系统",
    "department": "基础架构部",
    "owner": "张运维",
    "business_level": "P1",
    "status": "active"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.post(
    "/api/cmdb/vlan-business-bindings",
    json_body={
        "site_id": "site-sh01",
        "vrf_id": "vrf-001",
        "vlan_id": 100,
        "business_system": "核心交易系统",
        "department": "基础架构部",
        "owner": "张运维",
        "business_level": "P1",
        "status": "active",
    },
)
print(result)
```
- **成功响应示例（201）**：
```json
{
  "success": true,
  "data": {
    "id": "vlan-biz-a1b2c3d4e5f6",
    "site_id": "site-sh01",
    "vrf_id": "vrf-001",
    "vlan_id": 100,
    "business_system": "核心交易系统",
    "department": "基础架构部",
    "owner": "张运维",
    "business_level": "P1",
    "status": "active",
    "description": "",
    "created_at": "2026-12-29T06:00:00+00:00",
    "updated_at": "2026-12-29T06:00:00+00:00"
  },
  "message": "VLAN business binding created"
}
```
- **失败响应示例（400）**：
```json
{
  "detail": "The VLAN business binding already exists in this site/VRF scope"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `VALUE_ERROR`（`detail` 字符串） | 站点/VRF/VLAN 不存在或重复绑定 |
| `403` | `RESOURCE_SCOPE_DENIED` | 无权修改目标站点绑定 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 更新 VLAN 业务归属绑定（`PUT /api/cmdb/vlan-business-bindings/{binding_id}`）

### 1. 接口描述
- **功能说明**：部分更新指定 VLAN 业务归属绑定记录，重新校验站点/VRF/VLAN 存在性与唯一性约束，并记录 `vlan_business_binding.update` 审计事件。
- **鉴权与权限**：需登录且具备 `Operator` 及以上角色；校验原绑定与目标 `site_id` 的 `asset:update` 范围。
- **限额与约束**：`site_id`、`vrf_id`、`description`、`department`、`owner` 支持传入空值/null 清空；合并后仍须满足目标 VLAN 存在且同范围不重名。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/cmdb/vlan-business-bindings/{binding_id}`
- **请求头**：`Content-Type: application/json` 及公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `binding_id` | Path | 是 | `string` | 绑定记录 ID |
| `site_id` | Body | 否 | `string \| null` | 站点 ID（可清空） |
| `vrf_id` | Body | 否 | `string \| null` | VRF ID（可清空） |
| `vlan_id` | Body | 否 | `integer \| null` | VLAN ID，范围 `1..4094` |
| `business_system` | Body | 否 | `string \| null` | 业务系统名称，长度 `1..160` |
| `department` | Body | 否 | `string \| null` | 归属部门（可清空） |
| `owner` | Body | 否 | `string \| null` | 负责人（可清空） |
| `business_level` | Body | 否 | `string \| null` | 业务等级：`P1`、`P2`、`P3`、`P4` |
| `status` | Body | 否 | `string \| null` | 状态：`active`、`planned`、`retired` |
| `description` | Body | 否 | `string \| null` | 描述（可清空） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`message` 为 `"VLAN business binding updated"`，`data` 为更新后的绑定记录对象。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/cmdb/vlan-business-bindings/vlan-biz-a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "business_level": "P2",
    "owner": "李架构"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.put(
    "/api/cmdb/vlan-business-bindings/vlan-biz-a1b2c3d4e5f6",
    json_body={"business_level": "P2", "owner": "李架构"},
)
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "id": "vlan-biz-a1b2c3d4e5f6",
    "site_id": "site-sh01",
    "vrf_id": "vrf-001",
    "vlan_id": 100,
    "business_system": "核心交易系统",
    "department": "基础架构部",
    "owner": "李架构",
    "business_level": "P2",
    "status": "active",
    "description": ""
  },
  "message": "VLAN business binding updated"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "VLAN business binding not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `VALUE_ERROR`（`detail` 字符串） | 站点/VRF/VLAN 不存在或重复绑定 |
| `403` | `RESOURCE_SCOPE_DENIED` | 无权更新原绑定或目标站点 |
| `404` | `BINDING_NOT_FOUND`（`detail`: `"VLAN business binding not found"`） | 绑定记录或目标站点不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 删除 VLAN 业务归属绑定（`DELETE /api/cmdb/vlan-business-bindings/{binding_id}`）

### 1. 接口描述
- **功能说明**：删除指定 VLAN 业务归属绑定记录，递增 `bindings` 版本号并记录 `vlan_business_binding.delete` 审计事件。
- **鉴权与权限**：需登录且具备 `Administrator` 角色；校验 `asset:delete` 范围。
- **限额与约束**：记录不存在时返回 `404`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/cmdb/vlan-business-bindings/{binding_id}`
- **请求头**：仅需公共鉴权头，参见 [authentication.md](../../authentication.md)。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `binding_id` | Path | 是 | `string` | 绑定记录 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准包裹，`data` 为 `null`，`message` 为 `"VLAN business binding deleted"`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/cmdb/vlan-business-bindings/vlan-biz-a1b2c3d4e5f6" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
result = client.delete("/api/cmdb/vlan-business-bindings/vlan-biz-a1b2c3d4e5f6")
print(result)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": null,
  "message": "VLAN business binding deleted"
}
```
- **失败响应示例（404）**：
```json
{
  "detail": "VLAN business binding not found"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `403` | `RESOURCE_SCOPE_DENIED` | 无权删除目标站点绑定 |
| `404` | `BINDING_NOT_FOUND`（`detail`: `"VLAN business binding not found"`） | 绑定记录不存在 |

公共错误码参见 [error-codes.md](../../error-codes.md)。
