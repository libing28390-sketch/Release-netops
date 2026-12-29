# 网络设备、IPAM、拓扑与集成接口（`network-ipam`）

本目录覆盖 Nexora 平台网络设备、接口、设备健康、IPAM、IP 定位、主动发现、网络拓扑、知识图谱、容量规划、Windows WinRM 管理与原生 LibreNMS 集成共 **12 个路由模块、217 个已挂载接口**。

公共认证、会话、RBAC 角色与权限约定参见 [authentication.md](../../authentication.md)；公共 HTTP 状态码与错误响应格式参见 [error-codes.md](../../error-codes.md)。

## 文档索引

| 文档 | 覆盖模块 | 路由数 | 核心能力 |
|---|---|---|---|
| [devices-and-interfaces.md](./devices-and-interfaces.md) | `devices.py`（50）、`device_health.py`（4）、`interfaces.py`（8） | 62 | 设备纳管 CRUD、密码轮换与查看、批量导入、快捷运维能力、MIB 与 SNMP 诊断（含已退役兼容路径）、设备健康评分与趋势、接口清单与时间线 |
| [ipam-prefixes-and-addresses.md](./ipam-prefixes-and-addresses.md) | `ipam.py`（前缀与地址部分） | 47 | IPAM 概览统计、分析、树形视图、地址空间、子网/前缀 CRUD 与批量迁移、可用地址分配/释放、网关候选、设备接口、部门建议、地址池、VIP 与 DHCP 租约 |
| [ipam-vlans-and-governance.md](./ipam-vlans-and-governance.md) | `ipam.py`（VLAN 与治理部分） | 44 | 路由上下文、接口前缀候选/预览/生成、范围完整性审计、批量导入、冲突检测、对账校准、终端观测、FHRP 高可用组、VLAN 组、路由目标与 VRF 绑定、RIR、聚合段、ASN 与事件摄取 |
| [ip-locator-and-discovery.md](./ip-locator-and-discovery.md) | `ip_locator.py`（21）、`discovery.py`（2） | 23 | 有界四阶段 SSH CLI IP 追踪、MAC 定位、异步定位任务、全息设备视图、ARP/MAC 变更、路由/BGP/BFD 表、连通性探测、路径诊断与设备发现 |
| [topology-and-graph.md](./topology-and-graph.md) | `topology.py`（18）、`topology_icons.py`（5）、`graph.py`（3） | 26 | 拓扑发现运行、链路集合、证据拓扑图谱、人工关系/布局覆写、故障影响面分析、路径可达性验证、拓扑图标库管理与网络知识图谱 |
| [capacity-and-integrations.md](./capacity-and-integrations.md) | `capacity.py`（3）、`windows_management.py`（4）、`librenms_native.py`（8） | 15 | 容量概览与 30 天预测、Windows WinRM HTTPS 主机与服务管理、原生 LibreNMS 实例与设备绑定控制面 |

## 校验方式

```bash
python scripts/check_api_docs.py --domain network-ipam
```
