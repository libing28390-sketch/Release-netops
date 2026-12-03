# Nexora 监控采集全流程与代码索引（SNMP + 采集器控制面 + Telemetry）

本文依据 2026-12-03 工作区代码梳理 Nexora 监控采集全链路，涵盖 **SNMP 硬件与接口采集**、**`/monitor/collectors` 采集器控制面** 以及 **`/monitor/telemetry-management/` 零新增容器三厂商（华为 / 华三 / 思科）Telemetry 架构**。厂商、OS profile、标准 MIB 兜底、无线适配与 Telemetry 协议档的逐项清单见 [厂商与规则覆盖清单](./Nexora监控厂商与规则覆盖清单.md)。覆盖清单描述代码能力，现场设备、固件及 SNMP/gRPC 视图仍需逐项验收。

## 总体流程图

```mermaid
flowchart TD
  A[资产导入 /api/assets/import] --> B[写入 physical_assets 与 devices<br/>关联 SNMP 凭据，设备初始 pending]
  B --> C[提交 CMDB 事务]
  C --> D[单次 multiget 读全 5 项 sys*<br/>必要时 8s 预算执行 live snmpget/walk]
  D --> E[LibreNMS 对齐优先级识别 vendor / platform / model / version<br/>同步 hostname、ENTITY-MIB 整机 SN 与 platform_profile_id]
  E --> F[回写设备、资产与 asset_chassis_members]
  G[A-loop 通用探活 每15秒] --> H[更新 online / offline 状态<br/>SNMPv2c/v3 系统信息刷新 + 硬件告警评估]
  H --> I[硬件发现调度 每60秒检查]
  I --> J[核对固定版本 YAML / 适配器 / 标准 MIB 来源与哈希]
  J --> K[执行 YAML 规则 + 12 个重点 OS 适配器<br/>缺大类按需触发 4 套标准 MIB 兜底 + 动态阈值 WALK]
  K --> L[写入 discovery_runs / sensors / capabilities]
  H --> M[硬件样本调度 每10秒检查 默认60s采样<br/>含白名单 sensor_value 与 10m 热插拔在位重探]
  M --> N[SNMPv2c / SNMPv3 AES-128/192/256 精确 GET/WALK]
  N --> O[更新 sensors 当前值、质量和采样时间]
  L --> P[vmagent 每60秒抓取 /hardware-metrics]
  O --> P
  W[采集器控制面 /monitor/collectors] --> X[全局权限守卫 + asset_id 统一关联<br/>collector_id 隔离编译 + 两段式原子切换 + 版本 GC]
  X --> Y[snmp-exporter + vmagent 双重载]
  Y --> S[VictoriaMetrics 时序存储]
  P --> S
  T1[华为 / 华三 / 思科 gRPC Dial-out :10051] --> T2[netops 同容器独立子进程 collectors.telemetry.server<br/>JSON / GPB / kvGPB 解码 + 仿真隔离]
  T2 --> T3[复用主 vmagent /api/v1/import/prometheus]
  T3 --> S
  S --> U[Grafana 看板 · 监控报告 · SNMP/Telemetry 告警闭环]
```

## 1. 导入与身份识别

网络资产导入入口是 `POST /api/assets/import`，实现位于 `backend/api/assets.py` 的 `import_assets`。它先提交 `physical_assets`、`devices` 和凭据关联；新建设备初始状态是 `pending`。提交后可选的 LibreNMS 纳管是单独的外部 API 路径，与本地硬件采集不同。

导入后的本地身份探测由 `backend/services/snmp_import_identification_service.py` 的 `identify_imported_device`（内部调度 `_identify_imported_device_core` 与 `_sync_import_chassis_serials`）执行，最多并发 5 台。实际行为如下：

1. **完整 5 项 `sys*` 读取与实时探测**：通过 `_snmp_get_many_versioned()` 单次 multiget 读取 `IDENTITY_OIDS` 中的全部 5 个字段（`sysObjectID`、`sysDescr`、`sysName`、`sysContact`、`sysLocation`）。当候选规则包含 `snmpget`/`snmpwalk` 谓词时，按需调用 `backend/services/snmp_discovery_service.py` 的 `_resolve_live_librenms_rule()`，单次实时探测受 `LIVE_RULE_PROBE_BUDGET_SECONDS = 8.0`（8 秒）预算上限保护，从而激活 11 个依赖实时 SNMP 探测的 OS 规则（`raisecom`、`raisecom-ros`、`ruckuswireless`、`secureplatform`、`huaweiups`、`airos`、`airos-af`、`airos-af60`、`airos-af-ltu`、`edgeos`、`edgeos-ep`）。
2. **设备与资产字段回写**：
   - 回写 `devices`（`vendor`、`platform`、`model`、`version`）与 `physical_assets`（`vendor`、`platform`、`model`）；
   - 当读取到 `sysName.0` 时，通过 `backend/services/hostname_sync_service.py` 的 `sync_device_hostname_metadata()` 回写 `hostname` 并按需触发 `schedule_monitoring_target_sync_if_hostname_changed()`；
   - 当 `auto_bind_platform=True` 且设备未锁定平台时，调用 `_auto_bind_imported_platform()` 自动匹配并绑定 `platform_profile_id`；
   - 独立阶段 `_sync_import_chassis_serials()` 调用 `backend/services/asset_chassis_serial_service.py` 的 `read_chassis_serials()` / `sync_asset_chassis_members()`，基于 `ENTITY-MIB` 读取已确认的整机/机箱序列号并写入 `asset_chassis_members`（不跨 I/O 持有数据库事务）。
3. **非破坏性失败边界**：凭据缺失、SNMP 失败、识别冲突或规则歧义不会回滚已经提交的资产。该阶段不做硬件传感器发现，也不绑定自定义 OID 指标 Profile。

不要把轻量 `POST /api/devices/import` 与资产导入混为一条链路：前者只创建 `devices`，没有上述资产导入后的 SNMP 身份识别、主机名同步与整机序列号同步步骤。

## 2. 规则引擎、标准 MIB 兜底与统计口径

固定上游版本（commit `6c26b4fe4a40f7b392c19c36a44257212736e38c`）、文件哈希和本地路径记录在 `backend/vendor/librenms/source-manifest.json`。规则解析、MIB 索引与来源校验的关键模块如下：

- `backend/services/librenms_rule_service.py`：解析 `resources/definitions/os_detection/*.yaml` 与 `resources/definitions/os_discovery/*.yaml`。启动自动同步 `ensure_rules_available()` 将 `target_vendors` 设为 `[*ASSET_NETWORK_VENDORS, *ASSET_SECURITY_VENDORS, "Standard"]`，确保全部网络、安全及新增动环/带外/ADC 厂商 MIB 均入库建立符号索引。
- **LibreNMS 对齐的 OS 识别优先级**：`librenms_rule_service.py` 使用分层 `_clause_match_score()` 裁决（实时 SNMP 探测 `1200` > OID+文本组合 `950` > 正向 `sysDescr`/`sysName`/`sysContact`/`sysLocation` 匹配 `900` > 纯 `sysObjectID` 前缀 `700 + 弧段数` > 否定条件 `500`），避免宽泛根 OID（如 `yunshan`、`ftd`、`fiberhome-switch`、`nos`、`zxa10`）抢占明确指纹规则（`vrp`、`asa`、`fiberhome`、`ironware`、`zxr10`）；同厂商同分按 LibreNMS 官方字母序 `os_key` 择优，跨厂商同分仍显式返回冲突。`_predicate_matches()` 同时归一化 `sysObjectID_regex` 前导点以兼容 `puresnmp` 无前导点 OID。
- `backend/services/librenms_mib_service.py`：补齐全部安全、连字符及 Phase 3A 新增厂商目录映射（`VENDOR_DIR_MAP`），登记 `LIBRENMS_EXTRA_ROOT_OIDS["nortel"] = "1.3.6.1.4.1.562"` 并支持跨目录 `IMPORTS ... FROM <MODULE>` 符号解析（修复 Ciena `NORTEL-OPTICAL-PM-MIB` 断链）。`snmp_hardware_probe_service.py` 的 `_resolve_mib_symbol()` 支持按厂商作用域消歧（保障 `BDCOM` 与 `Ruijie`/`fs-ruijie` 共用 `NMS-CHASSIS` 时各自解析到独立企业 OID 树）。
- **规范数字 `num_oid` 安全回退**：`snmp_hardware_probe_service.py` 通过 `_canonical_num_oid()` 与 `_resolve_definition_oid()` 允许已通过 manifest 来源校验的 YAML 定义在符号查表未命中时回退至规范数字 `num_oid`（严禁回退至 `table_oid`），全包 1,533 条结构化硬件定义（含 Phase 3A 新增 301 条）OID 解析失败率为 **0%**。
- `backend/services/librenms_source_policy.py`：严格校验发现结果对应的 YAML、OS 适配器、MIB 适配器及标准 MIB 兜底来源是否在固定上游 commit 与 manifest 白名单内；未通过校验的结果不作为可信传感器保存或导出。

### 执行端四种来源标记

| 来源标记 | 怎样执行 | 项目适配与覆盖范围 |
| --- | --- | --- |
| `librenms_rule` | Python 执行固定版本 YAML | 解析 `processors`、`mempools`、`sensors`，解析符号 OID 并支持规范 `num_oid` 回退。保留表索引、依赖列、跳过条件、状态枚举、精度、白名单 `user_func` 及动态阈值 `limits` OID WALK（当前全包覆盖 **171** 条带动态阈值 OID 的传感器定义、485 个阈值 OID 项；Phase 3A 扩包前为 134 条，按传感器缩放与 `user_func` 换算落库至 `thresholds_json`）。 |
| `librenms_os_rule` | Python 移植固定上游 OS 适配器（`FOCUSED_OS_ADAPTER_KEYS`，共 12 个 `os_key`） | 覆盖 Cisco 全家族 `{"ios", "iosxe", "iosxr", "nxos", "asa", "ftd", "ciscowlc"}`（`Shared/Cisco` 处理器/Core/QFP/CEMP/CMP/CPM 内存）、H3C `comware`（CPU/内存/温度/光模块/电气）、Huawei `vrp`（内存 Mega 优先 + CPU 板卡回退）与 `yunshan`（`HUAWEI-ENTITY-EXTENT-MIB` 内存池兜底）、`f5`（`F5-BIGIP-SYSTEM-MIB` 多主机 CPU）、`exos`（`EXTREME-SOFTWARE-MONITOR-MIB` CPU/内存）。运行时不执行 PHP。 |
| `librenms_mib_rule` | Python 执行明确登记的 MIB 适配器 | 无线采集规则主要在此，区分固定上游无线类移植与固定 MIB 适配（如 H3C `HH3C-DOT11`）。 |
| `standard_mib_fallback` | `backend/services/snmp_standard_hardware_service.py` 静态审核 4 套标准 MIB 兜底 | 按缺失硬件大类（CPU、内存、温度/风扇/电源/光模块）按需触发、零重复传感器：`HOST-RESOURCES-MIB`（`hrProcessorLoad` + 仅 `hrStorageRam` 内存）、`UCD-SNMP-MIB`（`100 - ssCpuIdle` + 排除 buffer/page cache 物理内存，覆盖 Linux 内核国产安全设备与白盒系统）、`ENTITY-SENSOR-MIB` (RFC 3433，按 `operStatus==ok(1)` 与 `10^(scale-prec)` 缩放)、`CISCO-ENTITY-SENSOR-MIB`（仅 Cisco，含 `dBm(14)` 与阈值）。在 `librenms_source_policy.py` 与 `grafana_metrics.py` 登记放行。 |

### 传输协议与传感器白名单增强

- **SNMPv3 AES-192 / AES-256 零依赖支持**：`backend/services/snmp_v3_aes_ext.py` 基于仓库既有 `puresnmp` 与 `cryptography` 注册 `aes192`/`aes256`（Blumenthal）与 `aes192c`/`aes256c`（Cisco/Reeder）至 `puresnmp.plugins.priv` 与 USM `localise_key`，贯通 `snmp_service.py`、`snmp_import_identification_service.py` 与 Monitoring V1 编译器 `render_auth_aliases()`。
- **关键 `sensor_value` 与电气参数白名单**：`backend/services/snmp_hardware_inventory_service.py` 的 `is_sensor_poll_and_export_allowed()` 显式放行 `sensor_value` 下的 `count`（防火墙/LB 会话与连接数）、`charge`/`runtime`（UPS 电量与续航）、`humidity`，以及 `transceiver`/`power_supply`（含 `ent_physical_index_measured="ports"`）相关的 `voltage_volts` / `current_amperes` 进入 60s 定期轮询与 Prometheus 导出；其余无界高基数 `sensor_value` 仍保持排除。
- **空槽位热插拔 10 分钟在位重探**：`snmp_hardware_poller_service.py` 定义 `PRESENCE_REPROBE_INTERVAL_SECONDS = 10 * 60`（600 秒），定期复测 `not_present` 的风扇、电源与光模块槽位；热插拔后一旦恢复 `present`，自动将 `enabled` 翻转为 `TRUE`（仍为 `not_present` 时维持 `enabled = FALSE`）。

### manifest 的厂商与规则数量怎么读

`backend/vendor/librenms/source-manifest.json`（Phase 3A 扩包后）各维度统计如下，不同口径不能互换：

| 清单维度 | 当前数量 | 含义 |
| --- | ---: | --- |
| Nexora 网络/数通/动环/带外资产厂商 (`asset_network_vendors`) | 33 | 原 26 家 + Phase 3A 新增 `BDCOM`、`NVIDIA`、`HPE`、`APC`、`Eaton`、`Vertiv`、`Raritan`；含 `DPtech` |
| Nexora 网络安全/ADC 资产厂商 (`asset_security_vendors`) | 17 | 原 15 家 + Phase 3A 新增 `Citrix`、`Radware` |
| 有固定上游 OS profile 的网络资产厂商 | 32 | 33 家网络资产厂商中除 `DPtech` 外的全部厂商 |
| 有固定上游 OS profile 的安全资产厂商 | 12 | 含 `WatchGuard`；其中 **11** 家有结构化硬件规则入选 bundle |
| 资产厂商总计 | 50 | 44 家有上游 OS profile，6 家无上游 OS profile（`DPtech` + 5 家国产安全厂商） |
| 固定包 OS profile（`os_detection` YAML） | 166 | 144 个网络/数通/动环/带外 profile + 22 个安全硬件 profile；不是厂商数 |
| 有 `os_discovery` YAML 的 bundled profile | 151 | 15 个网络 profile 在固定 commit 中无 discovery YAML（标记 `‡`）；manifest `rule_files` 共 317 个 |
| 有 discovery YAML 但未解析出硬件定义的 profile | 32 | 未解析出处理器/内存池/传感器的网络 YAML（标记 `†`） |
| 当前解析器至少识别一个结构化硬件定义的 profile | 119 | 共解析 **1,533** 条定义（72 处理器 / 67 内存池 / 1,394 传感器，含 171 条动态阈值 OID 定义） |
| 固定本地 MIB 文件总数 | 2,428 | 全部通过 SHA-256 校验，缺失上游依赖数 `0` |
| 本地 MIB 顶层目录 | 39 | 38 个厂商作用域目录 + `standard` |
| MIB 上游来源子目录 | 51 | LibreNMS `mibs/` 下游路径名称；多目录可归入同一 Nexora 厂商分组 |

例如 `mibs/hp` 中的 ProCurve 文件归入本地 `mibs/aruba/_upstream/hp`，`mibs/fs` 归入 `mibs/ruijie/_upstream/fs`，`mibs/alteonos` 映射到 `Radware`，`mibs/liebert` 映射到 `Vertiv`。安全设备硬件规则覆盖 22 个上游 OS profile、11 个资产安全厂商。`DPtech` 及 `Sangfor`、`Venustech`、`NSFOCUS`、`Topsec`、`Qi An Xin` 在固定上游无 OS detection profile，`WatchGuard` 有上游身份定义但无结构化硬件 YAML；这些设备在现网纳管后可由第 3 层 `standard_mib_fallback`（`HOST-RESOURCES-MIB` / `UCD-SNMP-MIB` / `ENTITY-SENSOR-MIB`）提供基础 CPU、内存与环境监控兜底。

## 3. 后台发现与采样周期

后台启动由 `backend/main.py` 调用 `backend/engine/orchestrator.py` 的 `start_loops`。普通探活流程每 15 秒运行，将设备状态从 `pending` 更新为 `online` 或 `offline`；硬件调度仅处理 `online` 且有管理 IP 的网络设备。

硬件发现和采样是两个独立循环（主实现位于 `backend/services/snmp_hardware_poller_service.py` 与 `backend/services/snmp_hardware_probe_service.py`）：

- **discovery loop**：每 60 秒检查一次。首次发现或规则版本变化时立即发现；成功或 `not_found` 默认 24 小时后重试，`partial` 默认 1 小时，`failed`/`unsupported` 默认 15 分钟。发现前读取全部 5 项 `sys*` 并按需在 8 秒预算内调用 `_resolve_live_librenms_rule()`；发现与轮询共用一致的越界数值归一化；Bulk Walk 遇到合法空表时不再无条件回退执行冗余 GETNEXT。
- **sample loop**：每 10 秒检查一次 due 状态，默认最短实际采样间隔 60 秒（`SNMP_HARDWARE_SAMPLE_INTERVAL_SECONDS` 钳制在 15–3600 秒）。按已发现计划批量 GET 精确实例或 WALK 依赖列（45 秒超时、每列最多 2,000 行）；构造 `complete_oids` 时按实例隔离 `NoSuchInstance`，避免单槽位拔出连坐同表其余正常传感器；每 10 分钟（`PRESENCE_REPROBE_INTERVAL_SECONDS = 600`）复测 `not_present` 槽位以感知热插拔。
- **无线刷新**：已发现无线 AP 的独立刷新通常每 3 分钟到期。
- **Prometheus 抓取**：`vmagent` 的 `platform_hardware_inventory` 抓取间隔为 60 秒，与设备端 SNMP 采样周期相互独立。

## 4. 数据写到哪里、如何显示

关系数据库保存设备/凭据、规则缓存与当前硬件库存：

- `devices`、`physical_assets`、`asset_chassis_members` 保存设备身份、资产属性与整机/堆叠成员序列号；SNMP 凭据不进入 Prometheus 标签。
- `snmp_librenms_rules` 缓存已解析的 OS 检测与 discovery 定义；`snmp_mibs` / `snmp_mib_nodes` 保存网络、安全及标准 MIB 的符号解析索引。
- `snmp_hardware_discovery_runs` 记录发现尝试，`snmp_hardware_sensors` 保存传感器身份、动态阈值（`thresholds_json`）与最近一次采样值/质量/时间，`snmp_hardware_capabilities` 保存发现能力汇总。
- 本地采集器仅更新 sensor 当前行，不向关系库逐点写历史；`vmagent` 每分钟抓取 `/hardware-metrics` 后由 VictoriaMetrics 保存时间序列，Grafana 与监控报告 API 从 VictoriaMetrics 读取趋势。

硬件指标导出位于 `backend/api/grafana_metrics.py` 与 `backend/services/snmp_hardware_inventory_service.py`，放行 `librenms_rule`、`librenms_os_rule`、`librenms_mib_rule` 与 `standard_mib_fallback` 四类可信来源。定期硬件采样的默认过期门槛为 180 秒（且至少为当前/记录中较长采样周期的 3 倍）。`is_sensor_poll_and_export_allowed()` 在保留核心硬件指标的同时，按显式白名单导出 `count`/`charge`/`runtime`/`humidity` 与光模块/电源电压电流，仍拦截未归类高基数 `sensor_value`。

外部 LibreNMS 实例/API binding 路径中的 `sync_bound_device_hardware` 仍为独立路径，目前仅有定义与测试调用，未接入后台定时调度。

## 5. 通用接口 SNMP 采集当前状态

| 公共来源 | 代表对象或 OID | 使用位置 |
| --- | --- | --- |
| SNMPv2-MIB / RFC 3418 | `sysDescr.0`、`sysObjectID.0`、`sysUpTime.0`、`sysContact.0`、`sysName.0`、`sysLocation.0`（`1.3.6.1.2.1.1`） | 直接 multiget 识别设备；Monitoring V1 的 `generic_system_std` 通过 `snmp_exporter` 产出独立时序。 |
| IF-MIB / RFC 2863 | `ifOperStatus`（`.2.2.1.8`）、`ifHCInOctets` / `ifHCOutOctets`（`.31.1.1.1.6` / `.10`） | `generic_ifmib_interface_std` 按 `ifIndex` 导出接口状态、速率、64/32 位字节及错误/丢包计数。 |
| ENTITY-MIB 及接口元数据 | `entPhysicalName`、`entPhysicalClass`、`entPhysicalSerialNum`、`ifName` | 整机序列号同步、部件标签、物理索引与接口关联，并为标准 MIB 与私有规则提供实体映射。 |
| LLDP-MIB、IP-MIB、BRIDGE/Q-BRIDGE-MIB | 邻居、地址/ARP、桥端口与 VLAN/FDB | 供拓扑、诊断、IPAM 与库存读路径使用。 |

编译器 `backend/services/monitoring_compiler.py` 在有启用 assignment 时生成标准 exporter module（含归一化 SNMPv3 鉴权 `MD5`/`SHA`/`SHA224..512` 与加密 `DES`/`AES`/`AES192`/`AES256`/`AES192C`/`AES256C` 凭据别名），输出目标、采集配置与来源 manifest。仓库内 `monitoring/snmp-exporter/snmp.yml` 仅作空安全回退，正式配置以采集器发布产物为准。

## 6. SNMP 诊断页做什么

`src/components/SnmpMib/components/LiveWalkInspector.tsx` 将 IP 解析为 Nexora 已登记设备后提供三类独立诊断视图：

- **LibreNMS 规则实时诊断**（`POST /api/platform-registry/snmp-librenms-rule-test`）：以 `persist=False` 执行与定时采集一致的硬件发现路径（含 YAML、重点 OS 适配器及标准 MIB 兜底），结果不写入正式库存。
- **硬件发现结果**（`POST /api/platform-registry/snmp-hardware-discovery-test`）：读取数据库已保存的发现/传感器结果，不触发实时 SNMP 采集。
- **系统信息页**：直接读取标准系统 OID；通用任意 OID walk 接口 `snmp-walk-test` 已退役并返回 410。

## 7. 已知限制与排查顺序

1. 固定版 LibreNMS YAML 在 Nexora Python 执行器中运行，而非 LibreNMS PHP 运行时；特殊固件字段偏差仍需真机核验。
2. 15 个 OS profile 在固定 commit 中无 discovery YAML（`‡`），32 个网络 profile 的 discovery YAML 未解析出结构化硬件定义（`†`）；其中主流旗舰设备可由 4 套标准 MIB 兜底或 12 个重点 OS 适配器补齐，仍禁止通过自定义裸 OID 绕过来源校验。
3. 在线状态不代表 SNMP 凭据可用。排查顺序：设备状态/IP → SNMPv2c/v3 凭据与加密算法 → 五项 `sys*` 与 live 探测 → OS 规则匹配（同厂商按字母序、跨厂商冲突报 `rule_ambiguous`）→ 来源 commit/hash → 发现记录与标准 MIB 兜底状态 → 活动 sensor/最近采样时间 → `/hardware-metrics` → VictoriaMetrics 抓取 → Grafana 查询。
4. 排查标准接口时序时，需结合 `/monitor/collectors` 实际发布版本、设备 assignment、`vmagent` 活跃目标状态与最近样本时间判断。

## 8. 无线规则如何移植

Nexora 依据固定 LibreNMS `LibreNMS/Modules/Wireless.php` 调度器与厂商 OS 类追踪来源，经 `backend/services/librenms_wireless_rule_service.py` 与 `backend/services/librenms_wireless_detail_adapters.py` 分发执行（共 20 个上游无线规则键，另含基于固定 `HH3C-DOT11` MIB 的 H3C Comware 独立适配）。因 OS 识别已修复华为 VRP S 系列误判与实时探测死代码，华为 VRP AC、Ruckus ZoneDirector 与 Ubiquiti AirOS 均可正常命中对应无线分支。无线采集不自动等同于无线断开告警，需结合控制器上报口径判读。

## 9. 硬件告警闭环与审查验收

### 告警闭环现状

1. **SNMP 硬件阈值告警（已打通闭环）**：
   - `backend/services/snmp_hardware_status_service.py` 的 `summarize_hardware_component_statuses()` / `current_hardware_component_statuses()` 聚合新鲜可信（`last_quality='good'`）的 `cpu_usage_max`、`memory_usage_max`、`temperature_max`（同时保留风扇/电源状态），并通过 `_is_optical_transceiver_temperature()` 排除光模块/SFP/DOM/端口温度，防止光模块正常工作高温触发整机板卡高温误报。
   - `backend/services/background_monitor_service.py` 将上述极值回填至 `cpu_usage`、`memory_usage`、`temp`，驱动 `cpu_high:{dev_id}`、`mem_high:{dev_id}`、`temp_high:{dev_id}` 阈值告警触发与恢复闭环；同时修复 `collect_device_info()` 调用门控，向 SNMPv3 设备透传完整凭据与版本号以恢复定期系统信息刷新。
2. **Telemetry 指标告警（已打通闭环）**：
   - `backend/services/telemetry_alert_service.py`（`evaluate_telemetry_alerts()`）由 `backend/engine/orchestrator.py` 的 `telemetry_control_loop()` 在后台线程定期执行，从 VictoriaMetrics（`VICTORIAMETRICS_URL`）查询 5 分钟窗口内最新且**非仿真**（`simulated!="true"`）的华为/华三/思科 `nexora_telemetry_*` CPU、内存、板卡温度指标，经统一平台告警规则评估并写入 `cpu_high:telemetry:{id}`、`mem_high:telemetry:{id}`、`temp_high:telemetry:{id}`（`source="telemetry_monitor"`），VictoriaMetrics 不可达时静默降级不阻断主循环。

### 现场审查与验收检查点

| 检查点 | 看什么 | 常见错误判断 |
| --- | --- | --- |
| 身份与规则 | 实测 5 项 `sys*`、live 探测、OS 命中（含 VRP vs YunShan、ASA vs FTD）与固定版本 | 资产型号正确就能匹配任意同厂商设备 |
| 规则与兜底 | YAML 定义、12 个 OS 适配器与 4 套标准 MIB 兜底（`standard_mib_fallback`）是否生效、动态阈值是否解析 | YAML 0 定义就以为完全无 CPU/内存监控 |
| 活动计划与库存 | 发现状态、部件分类、白名单 `sensor_value`、10m 热插拔在位状态与最近采样时间 | 读取到 0 是数据缺失；空槽位永远不会恢复采集 |
| 指标、图表与告警 | `/hardware-metrics`、`nexora_telemetry_*`（不含 `simulated="true"`）、PromQL 与告警事件表 | Grafana 有仿真曲线就代表真机已入流或告警已生效 |
| 真机矩阵 | 各 OS 选代表型号与固件，区分 SNMPv2c/v3（含 AES-192/256）、堆叠与单机、SNMP 与 Telemetry | 一台设备通过就能推广到同厂商所有固件版本 |

## 10. `/monitor/collectors` 采集器控制面架构与代码索引

采集器控制面负责标准系统/接口 SNMP（`snmp_exporter` + `vmagent`）与主机监控目标的编译、校验、原子发布、回滚和存储保护，核心实现位于 `backend/api/monitoring_v1.py`、`backend/services/collector_artifact_service.py`、`backend/services/monitoring_compiler.py`、`backend/api/monitoring_storage.py` 与前端 `src/components/MonitoringManagementPage.tsx` / `MonitoringManagementPage.export.ts`。

| 能力域 | 关键文件与符号 | 架构机制与安全边界 |
| --- | --- | --- |
| **全局权限守卫** | `backend/api/monitoring_v1.py`: `_is_global_collector()`, `_scope_is_unrestricted()`, `_assert_collector_mutation_scope()` | 在 `compile`、`publish`、`rollback` 与 `collection-plans/{id}/apply` 上强制校验：全局采集器（`collector-local` 或空 `site_id`）仅允许无站点/分组限制的全局权限操作（否则返回 403 `GLOBAL_COLLECTOR_REQUIRES_UNRESTRICTED_SCOPE`），越权站点采集器返回 403 `COLLECTOR_SCOPE_FORBIDDEN`；编译输入按采集器作用域加载，不再被调用方 `RackScope` 裁剪。 |
| **`asset_id` 统一关联与健壮输入** | `backend/api/monitoring_v1.py`: `CompileInputs`, `CollectorUpdateRequest`, `_safe_collector_view()`, `_load_hardware_poller_summary()` | `/assignments`、`/devices/{id}/assignments`、`/shadow-comparisons`、`/collection-health` 统一以 `COALESCE(NULLIF(d.asset_id, ''), d.id)` 关联资产，剔除遗留退役状态码并融合 `vmagent` 实时活跃目标与原生硬件轮询器摘要；`CompileInputs` dataclass 修复 `/devices/{id}/preview-assignments` 参数错位；`PATCH` 走 `CollectorUpdateRequest` 强校验；编译凭据仅过滤 `credential_type LIKE 'snmp%'`；`/devices/{id}/snmp-discovery` 返回原生 `nexora_python_snmp_poller` 实时发现状态。 |
| **多采集器隔离与两段式原子切换** | `backend/services/collector_artifact_service.py`: `PRIMARY_LOCAL_COLLECTOR_ID`, `safe_collector_dir_name()`, `collector_artifact_root()`, `_copy_tree_atomic()` | 主本地采集器 `collector-local` 独占根目录与共享 `runtime/`；其余非主采集器隔离落盘至 `collectors/<safe_id>/`，禁止 `REMOTE`/`EDGE` 写共享 `runtime/`、抢占未绑定设备或重载本地组件。`_copy_tree_atomic()` 使用 `.old-<id>` 两段式原子切换并在异常时自动回滚，消除 `ENOENT` 空窗；支持安全删除已停用且无活动分配的非主采集器。 |
| **双组件热重载与版本留存 GC** | `backend/api/monitoring_v1.py`: `MONITORING_VMAGENT_URL`, `MONITORING_SNMP_EXPORTER_URL`, `_reload_vmagent_config()`, `_prune_collector_retention()`；`CollectorArtifactStore.prune()` | 发布与回滚同步触发 `snmp-exporter` 与 `vmagent /-/reload` 双重载，返回结构化 `reload_status`（重载失败返回 503 `VMAGENT_RELOAD_PENDING` 并标明 `artifact_written: true`）。编译与发布自动执行版本 GC（`MONITORING_ARTIFACT_RETENTION_COUNT` 默认保留最近 20 版 + 当前/上一/最近应用版）并清理 `.tmp-*`/`.old-*` 残留。 |
| **存储保护锁、审计与运维 UI** | `backend/api/monitoring_storage.py`: `_storage_update_guard`, `STORAGE_PROTECTION_UPDATE_IN_PROGRESS`, `MONITORING_STORAGE_PROTECTION_UPDATED`；`monitoring/victoriametrics/supervisor.sh`；`MonitoringManagementPage.tsx` / `.export.ts` | 存储保护配置更新加线程 + 跨进程文件锁（并发冲突返回 409）并记录审计事件；`supervisor.sh` 重启 VictoriaMetrics 后轮询 `http://127.0.0.1:8428/health`（最长 10s）确认就绪再标 `RUNNING`。前端编辑表单按 `collector_type` 稳定展示并支持 `[REDACTED]` 覆写，运维弹窗完整接入 `/configs`、`/compile`、`/publish`、`/rollback`、`/validate`、`/test` 及 `hardware_poller` 摘要，导出使用 `summarizeCollector()` 真实状态。 |

## 11. `/monitor/telemetry-management/` 零新增容器三厂商架构与代码索引

Telemetry 链路遵循**零新增容器、零新增第三方依赖、零新增数据库表**原则，覆盖 **华为（Huawei）、华三（H3C）、思科（Cisco）** 三家厂商的 gRPC Dial-out 实时采集、控制面编排、可视化与告警。

### 零新增容器部署与传输模式

- **嵌入式独立子进程（默认）**：`scripts/sync-frontend-dist.sh` 在 `RUN_SCHEDULER=1` 且 `TELEMETRY_EMBEDDED_RECEIVER=${TELEMETRY_EMBEDDED_RECEIVER:-1}` 时，于 `netops` 容器内以独立子进程启动 `python -m collectors.telemetry.server`（与 FastAPI Web 进程隔离，不争抢事件循环与 GIL，退出时转发 `TERM`/`INT`），直接将归一化指标写入主 `vmagent`（`http://vmagent:8429/api/v1/import/prometheus`）。`docker-compose.yml` 在 `netops` 映射 `${TELEMETRY_GRPC_BIND_IP:-127.0.0.1}:${TELEMETRY_GRPC_BIND_PORT:-10051}:10051`，并将主 `vmagent` 默认缓冲上限调至 `VMAGENT_MAX_DISK_USAGE:-4GB`、`VMAGENT_MEM_LIMIT:-384m`。仍保留 `TELEMETRY_EMBEDDED_RECEIVER=0` 切换原独立 `profiles: ["telemetry"]` 容器的向后兼容开关。
- **TLS / 明文按需解耦**：`backend/collectors/telemetry/server.py` 的 `_load_server_credentials()` 仅在 `TELEMETRY_TLS_ENABLED=1` 且服务端证书、私钥与客户端 CA 三文件均存在时启用 mTLS；默认 `TELEMETRY_TLS_ENABLED=0` 允许按 IP 白名单明文（`no-tls`）正常监听。移除所有硬编码开发机 IP，目标推流地址由 `TELEMETRY_DEVICE_TARGET_ADDRESS` 控制。

### 三厂商解码与通用数据面

| 模块文件 | 核心能力 |
| --- | --- |
| `backend/collectors/telemetry/server.py` | 注册 4 个 gRPC Dial-out 服务：`/huawei_dialout.gRPCDataservice/dataPublish`（双向流）、`/grpc_dialout.GRPCDialout/Dialout`（H3C v2）、`/grpc_dialout_v3.gRPCDialoutV3/DialoutV3`（H3C v3 双向流）、`/mdt_grpc_dialout.gRPCMdtDialout/MdtDialout`（Cisco MDT 双向流）。配置宽松 HTTP/2 Keepalive（`min_recv_ping_interval_without_data_ms=5000`、`max_pings_without_data=0`、`keepalive_permit_without_calls=1`）杜绝 `ENHANCE_YOUR_CALM` 断流；复用全局 `httpx.AsyncClient` 连接池；容忍同时间戳样本；0 样本时记录结构化诊断码 `NO_MATCHING_FIELDS` 与脱敏键路径摘要；在 `0.0.0.0:10052` 暴露 `/health` 与 `/metrics`。 |
| `backend/collectors/telemetry/wire.py` & `proto/cisco_mdt_dialout.proto` | 华为：回填 `ReqId`，支持 JSON 拆包（`data_str`、`data_gpb.row[*].content`、YANG 模块前缀）与纯 Python 线级 GPB 二进制解码（`decode_huawei_gpb_payload` 解析 `serviceArgs.data` / `packed_data` 中的 `huawei-telemetry.proto` 及核心业务字段映射，兼容 CE6800 V200R005C10 等老版纯 GPB 机型）；华三：修复 `encode_h3c_v2_response()` varint 编码；思科：实现 `decode_cisco_mdt_dialout_args()`、`encode_cisco_mdt_response()` 及递归自描述 `decode_cisco_telemetry_gpbkv()`，通吃 IOS-XE / NX-OS / IOS-XR 的 `encode-kvgpb` 与 `encode-json`。 |
| `backend/collectors/telemetry/normalizer.py` | 支持 RFC 7951 字符串数值自动转浮点；修复空 `primary_key_mapping: {}` 覆盖 `labels` 缺陷；支持大小写不敏感、YANG 本地名与多候选路径查找及 Comware `dict->list` 容器穿透；20 标签上限裁剪时优先保留核心标识与业务主键标签。 |

### 控制面可靠性、仿真隔离与前端闭环

- **实时健康探测**：`backend/services/telemetry_config_service.py` 的 `_probe_receiver_runtime_health()` 实时探活 `TELEMETRY_HEALTH_URL`（默认 `http://127.0.0.1:10052`）的 `/health` 与 `/metrics`，将 `runtime_health`（`listener_online`、`accepted_messages`、`rejected_messages`、`forwarded_samples`、`uptime_seconds`）返回前端容量页，彻底消除静态假绿标。
- **严格仿真隔离**：前端 `TelemetryControlSetupPanel.tsx` 默认 `autoSimulate = false`；手动触发 `simulate_subscription_push()` 时，所有模拟样本统一附加 `simulated="true"` 标签并返回 `simulated_only: true`，绝不修改数据库中的生产订阅运行态，且 `telemetry_alert_service.py` 严格过滤 `simulated!="true"`。
- **任务补偿、全量分页与完整 UI**：`recover_pending_publish_jobs()` 在 `orchestrator.py` 的 `telemetry_control_loop()` 中巡检补偿重启遗留的 `QUEUED`/`RUNNING` 发布任务；`GET /api/monitoring/telemetry/subscriptions` 支持服务端全量 `q` / `state` 筛选与完整 `summary` 聚合；`list_profiles()`/`list_templates()` 种子初始化每 `(db, tenant)` 仅执行一次且不再静默提升未核验草稿；前端提供三厂商设备筛选（传统 Cisco IOS 12/15 显式灰标禁用提示）、7 种 CLI 脚本生成、可折叠 TLS 客户端证书登记与自定义模板管理面板，以及覆盖三厂商指标的 22 面板 Grafana 看板 `monitoring/grafana/dashboards/nexora-telemetry-realtime.json`。
