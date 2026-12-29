# 第三方资产同步与监控对接指南

本指南示范如何基于 Nexora Open Platform API v1 构建稳定、安全、零明文凭据泄露的第三方系统同步器（覆盖 Zabbix、Prometheus、ITSM、Ansible 等典型场景，下文以 **Zabbix** 为具体参考示例）。

---

## 1. 推荐客户端权限配置（最小权限）

为第三方同步器创建独立的只读 API Key，仅授予必要权限：
- **Scopes**：`assets:read`、`master_data:read`；如需按凭据 ID 映射监控凭据组，额外授予 `credentials:read`。
- **站点范围（`allowed_site_ids`）**：仅勾选需要同步的机房/站点。
- **网络限制（`allowed_cidrs`）**：限定为同步器所在宿主机或跳板机 IP。
- **可写字段（`writable_fields`）**：留空 `[]`（只读同步器禁止写权限）。

启动同步前调用一次 `GET /api/v1/me` 验证授权配置。

---

## 2. 标准同步架构（增量拉取 + 低频全量对账）

### 2.1 高频增量拉取（例如每 5 分钟）
1. 读取本地保存的水位时间戳 `last_sync_at`（首次同步留空）。
2. 循环分页调用 `GET /api/v1/assets?updated_after=<last_sync_at>&limit=200`（带 `cursor` 翻页直至 `has_more=false`）。
3. 仅当下游需要 `tags`、`snmp_port`、`snmp_credential_id` 等扩展字段时，对本次变更的资产调用 `GET /api/v1/assets/{public_id}`（可缓存 `ETag` 避免重复写下游）。
4. 全部写入成功后，将 `last_sync_at` 推进为**本轮最大 `updated_at` 减去 60 秒安全重叠窗口**（幂等覆盖，防止边界时钟抖动漏数）。

### 2.2 低频全量对账（例如每日凌晨 1 次）
- `updated_after` 能捕获新增、字段变更和软下线（`lifecycle_status` / `status` 变更），但**无法感知物理删除的资产**。
- 每日不带 `updated_after` 完整扫描一次 `GET /api/v1/assets`，汇总全部 `public_id` 集合：
  - 下游存在但 Nexora 集合中已消失的主机，在下游自动**禁用监控**或移入“待清理群组”（不建议自动硬删历史监控数据）。

---

## 3. 字段映射示范（Nexora → Zabbix）

| Nexora 字段 | 来源接口 | Zabbix 目标位置 | 映射建议 |
|---|---|---|---|
| `public_id` | 列表 / 详情 | Host Tag（`nexora_id`）或 Inventory | **唯一稳定锚点**；禁止仅靠 `hostname` 或 `management_ip` 匹配，避免改名/换 IP 导致重复建主机 |
| `hostname` | 列表 | `host` / `name` | 建议清洗非法字符后作为技术名，原值作展示名 |
| `management_ip` + `snmp_port` | 列表 + 详情 | SNMP Interface（默认端口 `161`） | 仅对含有效 `management_ip` 的资产配置监控接口 |
| `site_name` / `asset_type` / `device_role` | 列表 | Host Groups | 如 `Nexora/上海一区机房`、`Nexora/network_device` |
| `vendor` + `platform` + `asset_type` | 列表 | Templates | 由同步器规则表映射至目标 Zabbix 对应厂商模板 |
| `serial_number` / `model` / `rack` / `rack_position` / `department` | 列表 | Host Inventory | 丰富告警上下文与定位信息 |
| `status` / `lifecycle_status` | 列表 | Host `status`（`0` 启用 / `1` 禁用） | `decommissioned`、`retired`、`inactive` 映射为禁用监控 |

---

## 4. SNMP 凭据安全处理方案（核心红线）

Nexora Open API 的 `GET /api/v1/credentials` 与 `GET /api/v1/assets/{asset_id}` **严格脱敏，永不输出明文 SNMP 团体字或 SNMPv3 口令**。下游监控系统必须从以下 3 种安全模式中择一落地：

### 模式 A：凭据 ID/名称 → Zabbix 凭据模板 / Secret Macro（推荐，适用绝大多数环境）
1. 同步器启动时调用 `GET /api/v1/credentials?protocol=snmp` 拉取 `(id, name)` 清单。
2. 运维人员在 Zabbix 中为每套共享凭据（如 `DC1-Core-SNMPv3`、`Branch-SNMPv2c`）建一个空模板，密码以 Zabbix 原生 **Secret text 宏**（如 `{$SNMP_COMMUNITY}`、`{$SNMPV3_AUTHPASS}`）保存。
3. 同步器读取资产详情的 `snmp_credential_id`，查静态映射表给 Zabbix 主机挂上对应凭据模板。
- **优势**：密码全程不离开 Zabbix，不经 Open API 传输、不落同步脚本或日志。

### 模式 B：统一外部密钥库 Vault（推荐用于金融/政企等保环境）
- Nexora 与 Zabbix（5.2+ 原生支持 HashiCorp Vault / CyberArk）共用同一密钥库，仅以 `snmp_credential_id` / `name` 映射为 Zabbix **Vault Secret Macro** 路径。
- 密码轮换只需更新 Vault，两边零同步改密成本。

### 模式 C：严格“一机一密”且必须由 Nexora 统一下发
- 严禁放开 Open API 明文导出接口。应改为在 **Nexora 后端内部**实现受信任推送集成（进程内解密后直连 TLS 写入目标监控系统的 Secret Macro），对外 Open API 继续保持 100% 零明文。

---

## 5. 上游反向写入 Nexora 的最佳实践

若将外部 CMDB / 云管平台资产写入 Nexora，推荐遵循以下顺序：
1. 先按依赖层级依次干跑校验（`dry_run=true`）：**站点**（`/sites/batch-upsert`）→ **机柜**（`/racks/batch-upsert`）→ **标签**（`/tags/batch-upsert`）→ **资产**（`/assets/batch-upsert`）。
2. 每批严格控制在 **≤ 200 条**，为每批生成稳定 `Idempotency-Key`（如 `sync-20261229-assets-p001`），并控制同时活跃作业数不超过 `GET /api/v1/me` 返回的 `max_active_jobs`。
3. 轮询 `GET /api/v1/import-jobs/{batch_id}` 直至终态（`completed` / `partial_failed` / `failed`）；如存在失败项，拉取 `/items?action=failed` 或 `?stage=monitor:failed` 排查，仅对可重试瞬时错误调用 `POST /import-jobs/{batch_id}/retry`。

---

## 6. 官方零依赖 Python SDK 示例

仓库内置零第三方运行时依赖的 Python 3.10+ SDK（[`sdk/python/`](../../../sdk/python/README.md)），可直接用于内网/离线环境：

- 安装：`pip install -e sdk/python`
- 身份与主数据自检：[`sdk/python/examples/open_api_01_me_and_master_data.py`](../../../sdk/python/examples/open_api_01_me_and_master_data.py)
- Zabbix 风格增量同步 + SNMP 凭据零明文映射：[`sdk/python/examples/open_api_02_incremental_asset_sync.py`](../../../sdk/python/examples/open_api_02_incremental_asset_sync.py)
- 单资产 Upsert 与强 `ETag` Merge Patch：[`sdk/python/examples/open_api_03_asset_upsert_and_patch.py`](../../../sdk/python/examples/open_api_03_asset_upsert_and_patch.py)
- gzip 批量导入、状态轮询与失败重试：[`sdk/python/examples/open_api_04_batch_import_and_retry.py`](../../../sdk/python/examples/open_api_04_batch_import_and_retry.py)
- 管理面客户端全生命周期治理：[`sdk/python/examples/admin_client_lifecycle.py`](../../../sdk/python/examples/admin_client_lifecycle.py)
