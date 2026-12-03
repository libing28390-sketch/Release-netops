# Nexora 监控厂商与规则覆盖清单

本清单按 2026-12-03 工作区解析结果生成。采集链路、公共 OID、采集器控制面、零新增容器 Telemetry 架构与验收顺序见 [监控采集全流程与代码索引](./SNMP采集全流程与代码索引.md)。固定 LibreNMS 版本为 `6c26b4fe4a40f7b392c19c36a44257212736e38c`。

## 核对口径

- 资产目录现有 **33 个网络/数通/动环/带外厂商**、**17 个安全/ADC 厂商**（共 **50 家资产厂商**，其中 44 家有上游 OS profile、6 家无上游 OS profile）。
- 当前包内 **166 个 OS profile**（144 个网络类 + 22 个安全类，共 317 个规则文件）与 **2,428 个固定 MIB 文件**（39 个本地顶层目录，对应 51 个上游 `mibs/` 子目录）均与 [source-manifest.json](../../backend/vendor/librenms/source-manifest.json) 对齐并通过 SHA-256 与来源校验。**119 个 profile** 至少解析出一个结构化硬件定义（共 **1,533 条**：72 处理器 / 67 内存池 / 1,394 传感器，全部 0% OID 解析失败率；含 171 条带动态阈值 OID 的传感器定义）。
- 表内 CPU、内存、传感器为 YAML 定义条数。Python 重点 OS 适配器（12 个 `os_key`）与 4 套标准 MIB 通用兜底（`standard_mib_fallback`）补充的硬件能力另列。定义条数不代表设备样本数，也不代表全部定义均进入 60s 周期轮询或 Grafana。
- MIB 列按 `platform_vendor_scope` 选出索引示例（网络、安全与新增厂商 MIB 均已由 `ensure_rules_available()` 全量入库索引）。完整 MIB 文件、原始上游路径和 SHA-256 以 [source-manifest.json](../../backend/vendor/librenms/source-manifest.json) 为准；共享目录和标准 MIB 可被跨厂商规则引用。
- **Profile 后缀图例（逐项核对自 `backend/vendor/librenms/` 与 `librenms_rule_service.py`）**：
  - `†` 表示固定包中存在 `os_discovery` YAML，但当前解析器从中得到 **0 条** CPU、内存或传感器定义（共 **32** 个网络 profile）。
  - `‡` 表示固定包中**无** `os_discovery` YAML（仅含 `os_detection` YAML，共 **15** 个网络 profile）。
  - 具体 OID、索引、单位与滤除条件以对应 [os_discovery YAML](../../backend/vendor/librenms/resources/definitions/os_discovery/) 为准。

## 逐厂商 SNMP 规则覆盖

### 网络 / 数通 / 动环 / 带外设备（33 家）

| 厂商 | 本地 OS profile | CPU / 内存 / 传感器 | 本地 MIB 索引示例 |
| --- | --- | ---: | --- |
| Alcatel-Lucent Enterprise | `aos`, `aos6`, `aos7`, `omnipcx`, `stellar`† | 3 / 2 / 29 | `A4400-CPU-MIB`, `A4400-RTM-MIB`, `ALCATEL-IND1-AAA-MIB` |
| Allied Telesis | `allied`‡, `allied-tq`†, `awplus`, `radlan` | 2 / 0 / 12 | `AT-ALMMON-MIB`, `AT-ATMF-MIB`, `AT-BOARDS-MIB` |
| APC | `apc` | 0 / 0 / 153 | `PowerNet-MIB` |
| Arista | `arista-mos`†, `arista_eos`† | 0 / 0 / 0 | — |
| Aruba | `aruba-instant`, `arubaos`, `arubaos-cx`, `clearpass`†, `procurve` | 2 / 4 / 29 | `AI-AP-MIB`, `ARUBA-MGMT-MIB`, `ARUBA-MIB` |
| BDCOM | `bdcom` | 1 / 1 / 26 | `NMS-CHASSIS`, `NMS-EPON-OLT-PON`, `NMS-FAN-TRAP` |
| Brocade | `fabos`, `ironware`, `nos`, `serveriron` | 2 / 5 / 25 | `BGP4V2-MIB`, `BROCADE-IEEE8021-PAE-CAPABILITY-MIB`, `BROCADE-IEEE8023-LAG-CAPABILITY-MIB` |
| Ciena | `ciena-rls`, `ciena-saos`, `ciena-sds`, `ciena-waveserver`, `cyan`‡ | 4 / 0 / 92 | `CIENA-6500R-INVENTORY-AMPS-MIB`, `CIENA-6500R-INVENTORY-MIB`, `CIENA-6500R-SLOTS-MIB` |
| Cisco | `acano`†, `acs`†, `acsw`‡, `apic`†, `asa`, `asyncos`†, `broadworks`, `cat1900`†, `catos`†, `cimc`, `cips`†, `ciscoepc`†, `ciscome1200`‡, `ciscosat`, `ciscosb`, `ciscosce`†, `ciscospa`‡, `ciscosrp`†, `ciscowap`†, `ciscowlc`, `exalink-fusion`, `ftd`, `fxos`†, `ios`, `iosxe`, `iosxr`, `ise`†, `nxos`†, `ons`, `pixos`‡, `primeinfrastructure`†, `sanos`‡, `ucos`, `viptela`, `waas` | 2 / 2 / 104 | `AIRESPACE-REF-MIB`, `AIRESPACE-SWITCHING-MIB`, `AIRESPACE-WIRELESS-MIB` |
| D-Link | `dlink`, `dlink-dgs1250`, `dlinkap`‡ | 3 / 3 / 19 | `AGENT-GENERAL-MIB`, `DLINK-ID-REC-MIB`, `DLINKSW-AAA-ACCOUNTING-MIB` |
| DCN | `dcn-software` | 1 / 1 / 0 | `DCN-MIB` |
| Dell | `dell-compellent`, `dell-laser`†, `dell-ome-m`, `dell-os10`, `dell-powervault`†, `dell-rcs`†, `dell-rpdu`, `dell-sonic`‡, `dell-ups`, `dnos`, `drac`, `equallogic`‡, `fluidfs`, `powerconnect`, `powervault`† | 2 / 2 / 142 | `BROADCOM-POWER-ETHERNET-MIB`, `BROADCOM-REF-MIB`, `DELL-MM-MIB` |
| DPtech | 无 | 0 / 0 / 0 | — |
| Eaton | `eatonups` | 0 / 0 / 17 | `EATON-EMP-MIB`, `EATON-OIDS`, `XUPS-MIB` |
| Edgecore | `edgecos`‡ | 0 / 0 / 0 | — |
| Extreme Networks | `boss`, `ewc`, `exos`, `extremeware`†, `slxos`, `voss`, `xos` | 4 / 4 / 12 | `BROCADE-ACL-MIB`, `BROCADE-CONTEXT-MAPPING-MIB`, `BROCADE-INTERFACE-STATS-MIB` |
| FiberHome | `fiberhome`, `fiberhome-switch` | 2 / 2 / 8 | `FAN-MIB`, `GEPON-OLT-COMMON-MIB`, `WRI-CPU-MIB` |
| H3C | `comware` | 0 / 0 / 3 | `HH3C-3GMODEM-MIB`, `HH3C-8021PAE-MIB`, `HH3C-8021X-EXT2-MIB` |
| HPE | `hpe-ilo` | 0 / 2 / 14 | — |
| Huawei | `huawei-optixrtn`, `huawei-smu`, `huaweiups`†, `ibmc`, `oceanstor`, `smartax`, `smartax-mdu`‡, `vrp`, `yunshan` | 3 / 1 / 140 | `HUAWEI-AAA-MIB`, `HUAWEI-ACL-MIB`, `HUAWEI-ALARM-MIB` |
| Juniper | `juniper-mss`, `juniperex2500os`‡, `junos`, `junose`, `jwos`†, `screenos` | 5 / 4 / 26 | `APS-MIB-JUNI`, `BGP4-V2-MIB-JUNIPER`, `DVMRP-STD-MIB-JUNI` |
| Maipu | `mypoweros` | 1 / 1 / 0 | `MAIPU-SMI`, `MPIOS-MIB` |
| MikroTik | `routeros`, `swos` | 0 / 0 / 60 | `MIKROTIK-MIB` |
| Nokia | `nokia-1830`, `nokia-isam`, `srlinux`, `timos`, `wavence` | 3 / 3 / 114 | `ALU-MICROWAVE-MIB`, `ALU-SAR-GLOBAL-MIB`, `ASAM-ALARM-MIB` |
| NVIDIA | `cumulus`‡, `mellanox`† | 0 / 0 / 0 | — |
| Raisecom | `raisecom`, `raisecom-ros` | 2 / 2 / 14 | `RAISECOM-BASE-MIB`, `RAISECOM-COMMON-MANAGEMENT-MIB`, `RAISECOM-FANMONITOR-MIB` |
| Raritan | `raritan-pdu` | 0 / 0 / 20 | `PDU2-MIB` |
| Ruckus | `ruckuswireless`, `ruckuswireless-hotzone`, `ruckuswireless-sz`‡, `ruckuswireless-unleashed` | 3 / 3 / 0 | `RUCKUS-CTRL-MIB`, `RUCKUS-DEVICE-MIB`, `RUCKUS-HWINFO-MIB` |
| Ruijie | `fs-ruijie`, `ruijie` | 2 / 2 / 18 | `ADMIN-MASTER-MIB`, `BDCOM-MEMORY-POOL-MIB`, `BDCOM-PROCESS-MIB` |
| TP-Link | `jetstream`, `tplink`† | 1 / 1 / 13 | `TPLINK-DDMBIASCURTHRESHOLD-MIB`, `TPLINK-DDMMANAGE-MIB`, `TPLINK-DDMRXPOWTHRESHOLD-MIB` |
| Ubiquiti | `airos`, `airos-af`, `airos-af-ltu`, `airos-af60`, `edgeos`†, `edgeos-ep`, `edgeosolt`, `edgeswitch`, `unifi`, `unifi-usp`† | 5 / 2 / 43 | `EdgeSwitch-BOXSERVICES-PRIVATE-MIB`, `EdgeSwitch-INVENTORY-MIB`, `EdgeSwitch-LOGGING-MIB` |
| Vertiv | `liebert` | 0 / 0 / 55 | `LIEBERT-GP-AGENT-MIB`, `LIEBERT-GP-CONDITIONS-MIB`, `LIEBERT-GP-ENVIRONMENTAL-MIB` |
| ZTE | `zxa10`, `zxdsl`†, `zxr10` | 2 / 2 / 9 | `ZTE-AN-CHASSIS-MIB`, `ZTE-AN-ENVMON-MIB`, `ZTE-AN-OPTICAL-MODULE-MIB` |

### 网络安全 / 应用交付设备（17 家）

| 厂商 | 本地 OS profile | CPU / 内存 / 传感器 | 本地 MIB 索引示例 |
| --- | --- | ---: | --- |
| A10 Networks | `acos` | 1 / 1 / 15 | `A10-AX-MIB`, `A10-COMMON-MIB` |
| Barracuda | `barracudaspamfirewall` | 0 / 0 / 1 | — |
| Check Point | `gaia`, `secureplatform` | 2 / 0 / 48 | `CHECKPOINT-MIB` |
| Citrix | `netscaler` | 1 / 1 / 8 | `NS-ROOT-MIB` |
| F5 | `f5`, `f5os` | 1 / 4 / 31 | `F5-BIGIP-COMMON-MIB`, `F5-BIGIP-SYSTEM-MIB`, `F5-COMMON-SMI-MIB` |
| Fortinet | `fortiadc`, `fortiap`, `fortiauthenticator`, `fortigate`, `fortimail`, `fortios`, `fortisandbox`, `fortiswitch`, `fortiweb`, `fortiwlc` | 10 / 8 / 47 | `FORTINET-CORE-MIB`, `FORTINET-FORTIADC-MIB`, `FORTINET-FORTIAP-MIB` |
| Hillstone | `stoneos` | 1 / 1 / 2 | `HILLSTONE-POWER-MIB`, `HILLSTONE-SMI`, `HILLSTONE-SYSTEM-MIB` |
| NSFOCUS | 无 | 0 / 0 / 0 | — |
| Palo Alto | `panos` | 0 / 0 / 22 | `PAN-COMMON-MIB`, `PAN-GLOBAL-REG`, `PAN-GLOBAL-TC` |
| Qi An Xin | 无 | 0 / 0 / 0 | — |
| Radware | `alteonos` | 1 / 1 / 0 | `ALTEON-CHEETAH-SWITCH-MIB`, `ALTEON-ROOT-MIB` |
| Sangfor | 无 | 0 / 0 / 0 | — |
| SonicWall | `sonicwall` | 0 / 2 / 2 | `SNWL-COMMON-MIB`, `SNWL-SSLVPN-MIB`, `SONICWALL-FIREWALL-IP-STATISTICS-MIB` |
| Sophos | `sophos-xg` | 0 / 0 / 21 | `SFOS-FIREWALL-MIB` |
| Topsec | 无 | 0 / 0 / 0 | — |
| Venustech | 无 | 0 / 0 / 0 | — |
| WatchGuard | 无 | 0 / 0 / 0 | — |

> 注：`DPtech` 及安全厂商 `Sangfor`、`Venustech`、`NSFOCUS`、`Topsec`、`Qi An Xin` 在固定上游 commit 中没有对应 OS detection profile；`WatchGuard` 有上游身份定义但无结构化硬件 YAML，未选入硬件规则包。以上设备以及表中 YAML 为 `0/0/0` 或缺少 CPU/内存定义的旗舰 OS，现已纳入下方 **4 套标准 MIB 通用兜底** 与 **重点 OS 适配器** 覆盖。`hpe-ilo` 与 `barracudaspamfirewall` 的 YAML 定义通过标准 MIB / 规范数字 `num_oid` 解析，均达到 0% OID 失败率。

## 私有 OID / 重点 OS 执行适配（12 个 `os_key`）

实现位于 [硬件 Probe](../../backend/services/snmp_hardware_probe_service.py)（`FOCUSED_OS_ADAPTER_KEYS`），来源登记于 [来源策略](../../backend/services/librenms_source_policy.py)（`source_type="librenms_os_rule"`）：

| OS 适配器（`os_key`） | 固定上游来源 | 当前适配范围 |
| --- | --- | --- |
| Cisco 全家族：`ios`, `iosxe`, `iosxr`, `nxos`, `asa`, `ftd`, `ciscowlc` | `LibreNMS/OS/Ios.php`、`Iosxe.php`、`Ciscowlc.php`、`LibreNMS/OS/Shared/Cisco.php` 及 `CISCO-PROCESS/MEMORY-POOL/ENHANCED-MEMPOOL/ENTITY-QFP-MIB` | 覆盖 7 个 Cisco 主力 OS 的处理器、核心 CPU、QFP 与多种内存池（CEMP → CMP → CPM）OID 优先级与备用分支；配合下方 `CISCO-ENTITY-SENSOR-MIB` 补齐板卡温度、风扇、电源与光模块 dBm。 |
| H3C Comware：`comware` | `LibreNMS/OS/Comware.php`、`includes/discovery/sensors/*/comware.inc.php` | CPU、内存、板卡温度、光模块（含 dBm 阈值换算）及电气读数的索引过滤、单位转换与无效值过滤；风扇/电源状态等继续走 YAML。 |
| Huawei VRP：`vrp` | `LibreNMS/OS/Vrp.php`、`HUAWEI-ENTITY-EXTENT-MIB` | 内存容量优先读取 `hwEntityMemSizeMega` 并转换为字节；CPU 先执行 YAML，缺少有效 CPU 时自动走板卡规则回退。 |
| Huawei YunShan：`yunshan` | `os_detection/yunshan.yaml`、`os_discovery/yunshan.yaml`、`LibreNMS/OS/Vrp.php`、`HUAWEI-ENTITY-EXTENT-MIB` | 独立身份匹配（已与 `vrp` 对齐 LibreNMS 优先级，不再误抢 VRP S 系列）；YAML 之外已接入 `HUAWEI-ENTITY-EXTENT-MIB` 内存池兜底适配。 |
| F5 BIG-IP：`f5` | `mibs/f5/F5-BIGIP-SYSTEM-MIB` | 补齐 YAML 缺失的多主机（`sysMultiHostCpu`）处理器利用率采集，与 YAML 内存池及传感器协同工作。 |
| Extreme EXOS：`exos` | `mibs/extreme/EXTREME-SOFTWARE-MONITOR-MIB` | 补齐 YAML 缺失的 EXOS 处理器利用率与内存池采集。 |

Huawei VRP / YunShan 的 `HUAWEI-ENTITY-EXTENT-MIB::hwEntityFanSpeed`（`1.3.6.1.4.1.2011.5.25.31.1.1.10.1.5`）按固定规则的百分比口径处理，在 Nexora 中导出为独立时序 `nexora_hw_fan_speed_percent`，与 RPM 分离出图。

## 4 套标准 MIB 通用硬件兜底矩阵（`standard_mib_fallback`）

实现位于 [标准 MIB 硬件兜底服务](../../backend/services/snmp_standard_hardware_service.py)，来源标记为 `source_type="standard_mib_fallback"`，已接入 `librenms_source_policy.py` 与 `grafana_metrics.py`。**仅在 YAML 与重点 OS 适配器未发现对应硬件大类时按需触发**，严防重复传感器：

| 标准 MIB | 覆盖硬件大类与口径 | 典型受益厂商与设备（含国产 Linux 安全设备） |
| --- | --- | --- |
| **`HOST-RESOURCES-MIB`**（RFC 2790） | CPU（`hrProcessorLoad`）+ 物理内存（严格限定 `hrStorageRam`，排除虚拟内存/Flash/挂载盘） | Arista EOS（`arista_eos`）、Palo Alto（`panos`）、MikroTik（`routeros`）、ArubaOS-CX（`arubaos-cx`）、Dell OS10（`dell-os10`）、Check Point Gaia（`gaia`）、WatchGuard、Edgecore（`edgecos`）及各类开启标准 Host Resources MIB 的网络/安全设备。 |
| **`UCD-SNMP-MIB`**（Net-SNMP） | CPU（`100 - ssCpuIdle`）+ Linux 物理内存（自动扣除 `memBuffer` 与 `memCached` Page Cache，仅在 `HOST-RESOURCES-MIB` 未产出对应大类时回退） | Sophos（`sophos-xg`）、Dell/开源 SONiC（`dell-sonic`）、NVIDIA Cumulus（`cumulus`）、Ubiquiti（`unifi`、`edgeos`），以及**深信服（Sangfor）、绿盟（NSFOCUS）、天融信（Topsec）、启明星辰（Venustech）、奇安信（Qi An Xin）、迪普（DPtech）等 Linux 内核国产安全与网络设备**（前提是设备端 SNMP 视图开放 Net-SNMP/UCD 子树）。 |
| **`ENTITY-SENSOR-MIB`**（RFC 3433） | 通用环境与光模块传感器（温度、风扇、功率、电压、电流、光功率；过滤 `operStatus == ok(1)` 并按 `10^(scale - precision)` 精确缩放，关联 `ENTITY-MIB` 实体名称） | Arista、Dell、NVIDIA/Cumulus、Ciena、白盒交换机及支持 RFC 3433 的通用数通硬件。 |
| **`CISCO-ENTITY-SENSOR-MIB`** | Cisco 专属实体传感器（仅对 Cisco 设备触发；支持 `dBm(14)` 光衰、板卡温度、风扇、电源及阈值映射，关联 `ENTITY-MIB`） | Cisco 全家族（IOS / IOS-XE / IOS-XR / NX-OS / ASA / FTD / WLC），补齐光模块收发光功率与板卡环境传感。 |

## 无线移植范围

上游调度器是 `LibreNMS/Modules/Wireless.php`。Nexora 以固定版本 OS 类和 MIB 作为证据，按规则键分派到 [无线采集实现](../../backend/services/librenms_wireless_rule_service.py) 和 [AP/射频适配器](../../backend/services/librenms_wireless_detail_adapters.py)。

| 厂商 | 适配范围和差异 |
| --- | --- |
| Huawei | VRP AP 数、SSID/BSS 客户端、AP 实体及射频；YunShan YAML 的 WLAN 冗余状态不代表 AP/客户端计数。 |
| Cisco | IOS/WLC 无线分支；IOS-XE 复用 WLC 逻辑并另有蜂窝规则，Satellite 为链路/无线射频数据。 |
| Aruba | ArubaOS 控制器与 Aruba Instant 分支；部分 AP/射频明细来自独立的固定上游 poller/OS 来源。 |
| Extreme | EWC AP、客户端及射频详情。 |
| Ruckus | ZoneDirector、SmartZone、Unleashed、Hotzone 分别对应独立规则，保留各自索引和统计口径。 |
| Ubiquiti | UniFi、AirOS、AirFiber、AirFiber 60、AirFiber LTU；点对点频率、距离和信号指标不同于 AP 资产清单。 |
| MikroTik、Nokia | RouterOS 无线/蜂窝及 TiMOS 蜂窝数据；区分信号质量与 AP/客户端数。 |
| Alcatel-Lucent Enterprise | Stellar 适配处理专用 AP 客户端表并汇总 SSID 和总数，不能仅靠标准 OID 规则替代。 |
| H3C | 使用固定 `HH3C-DOT11` MIB 的 Nexora 适配器，来源与其余移植规则分开登记。 |

固定上游登记的 20 个无线规则键：
`wireless_aruba_instant`, `wireless_arubaos`, `wireless_cisco_ios`, `wireless_cisco_iosxe_cellular`, `wireless_cisco_satellite`, `wireless_cisco_wlc`, `wireless_extreme_ewc`, `wireless_huawei_vrp`, `wireless_mikrotik`, `wireless_nokia_timos`, `wireless_stellar`, `wireless_ruckus_hotzone`, `wireless_ruckus_sz`, `wireless_ruckus_unleashed`, `wireless_ruckus_zd`, `wireless_ubiquiti_airfiber`, `wireless_ubiquiti_airfiber_60`, `wireless_ubiquiti_airfiber_ltu`, `wireless_ubiquiti_airos`, `wireless_ubiquiti_unifi`。

## Telemetry 三厂商覆盖清单（华为 / 华三 / 思科）

`/monitor/telemetry-management/` 默认以零新增容器模式运行（`netops` 同容器独立子进程 `collectors.telemetry.server` 监听 `10051` + 复用主 `vmagent`），内置 **3 家厂商、12 套官方协议档**（定义于 [telemetry_config_service.py](../../backend/services/telemetry_config_service.py)，看板位于 [nexora-telemetry-realtime.json](../../monitoring/grafana/dashboards/nexora-telemetry-realtime.json)）：

| 厂商 | 官方协议档 (`profile_key`) | 适用型号与系统版本范围 | gRPC Dial-out RPC 与编码 | 覆盖指标域与支持边界 |
| --- | --- | --- | --- | --- |
| **华为 (Huawei)** | `huawei_grpc_dialout_json`<br/>`huawei_ce6800_v200r005c10_grpc_json`<br/>`huawei_v600_campus_grpc_json` | **VRP8 / V200 / V300 / V800**：CloudEngine CE5800–CE16800、S 系列、NetEngine AR/NE、USG6000E、AirEngine AC；<br/>**V600 (YANG 2.0)**：S5700/S6700/S7700/S8700/S12700E/S16700 V600R021–R024 | `/huawei_dialout.gRPCDataservice/dataPublish`<br/>编码：`json+gpb`（支持 VRP8 驼峰 JSON、V600 短横线 JSON 及纯 Python 线级 GPB 二进制，含 CE6800 V200R005C10 兼容） | CPU、内存、板卡温度、风扇转速、接口收发字节/错包/丢包、光模块收发光功率、PFC/QoS 队列丢包；CLI 显式输出 `encoding json`/`encoding gpb` 与 `commit`（前端对不支持 `commit` 的老 VRPv5 园区版本给出提示）。 |
| **华三 (H3C)** | `h3c_grpc_dialout_json_v2`<br/>`h3c_grpc_dialout_json_v3`<br/>`h3c_grpc_dialout_json_v2_s6850_r6717`<br/>`h3c_grpc_dialout_json_v3_s6850_r6717`<br/>`h3c_grpc_dialout_json_v2_campus_s5135s`<br/>`h3c_grpc_dialout_json_v2_sec_wlan` | **Comware V7 (7.1.x / CMW710)**：数据中心 S6800/S6850/S9820/S9855/S12500、园区 S5130S/S5135S/S5560X/S6520X/S7500E/S10500X、安全与无线 F1000/F5000/M9000/WX3500H/WX5500H/SR6600/MSR | v2：`/grpc_dialout.GRPCDialout/Dialout`（`json`）<br/>v3：`/grpc_dialout_v3.gRPCDialoutV3/DialoutV3`（`json+telemetry-header`） | CPU、内存、板卡温度、接口统计、光模块功率、PFC/QoS 缓存与丢包、Syslog 缓冲、防火墙活跃会话、WLAN 在线 AP；支持 Comware 多形态嵌套 JSON、RFC 7951 字符串数值及 v3 `encoding json` / 可选 `vpn-instance` CLI。 |
| **思科 (Cisco)** | `cisco_iosxe_mdt_grpc`<br/>`cisco_nxos_mdt_grpc`<br/>`cisco_iosxr_mdt_grpc` | **IOS-XE 16.12+/17.x**：Catalyst 9200–9600、C3850/C3650、ASR1000、ISR4000、C8200/8300/8500；<br/>**NX-OS 9.3+/10.x**：Nexus 3000/9000/9200/9300/9500；<br/>**IOS-XR 6.5+/7.x/24.x**：NCS500/540/5500、ASR9000、Cisco 8000、XRv9000 | `/mdt_grpc_dialout.gRPCMdtDialout/MdtDialout`<br/>编码：`kvgpb+json`（自描述递归 `encode-kvgpb` + `encode-json`） | 7 项合同指标：`cisco_cpu_usage_percent`、`cisco_memory_usage_percent`、`cisco_board_temperature_celsius`、`cisco_interface_in_octets`、`cisco_interface_out_octets`、`cisco_interface_in_errors`、`cisco_interface_out_discards`；支持三平台官方 CLI 生成。**传统 Cisco IOS 12/15 不支持 gRPC MDT**，前端在设备列表中显式灰标禁用提示。 |

> 说明：三厂商仿真演练默认关闭（`autoSimulate=false`），手动演练数据均打标 `simulated="true"` 且不写入生产运行态，不参与 `telemetry_alert_service.py` 告警评估。

## 怎样追溯私有 OID 与标准兜底

1. 在表内找到设备实测命中的 OS profile，到固定包对应的 `os_detection` / `os_discovery` YAML 对照字段；MIB 模块和原路径按 `source-manifest.json` 反查。身份匹配始终以设备实测 SNMP 返回（5 项 `sys*` 及按需 live 探测）为依据。
2. YAML 的 `value` 是采样对象，`oid` 可能只是表入口，`num_oid` 是带索引模板（在符号查表未命中时可按规范数字回退）；`limits` 中的动态阈值 OID 在发现阶段自动 WALK 并复用主传感器 `divisor`/`user_func` 换算。比较数值前需核对 `divisor`、`user_func` 和关联 `skip_values`。
3. 重点 OS 适配器、无线 MIB 适配器与 4 套标准 MIB 兜底均以 [来源策略](../../backend/services/librenms_source_policy.py) 的允许集合及 manifest 为准，执行入口位于 [硬件 Probe](../../backend/services/snmp_hardware_probe_service.py)、[标准 MIB 兜底](../../backend/services/snmp_standard_hardware_service.py) 与 [无线规则服务](../../backend/services/librenms_wireless_rule_service.py)。

覆盖检查仅核对源文件、可解析定义与代码接线。对设备兼容性作结论前，仍需验证现场 SNMP/gRPC 视图、返回实例、采样质量与最终时序。
