# 资产与 DCIM 域接口文档（Assets & DCIM）

本目录覆盖 Nexora 内部平台 API 中与物理资产台账、CMDB 主数据、DCIM 机柜与空间位置、光纤与 ODF 配线架、业务服务/客户运营、凭据中心以及设备平台/型号注册表相关的全部 **240 个**已挂载接口（均挂载于 `/api` 前缀下）。

> **通用约定与外部接口说明**：
> - 内部认证、JWT/Session 会话机制、RBAC 角色体系及租户/站点范围隔离见 [authentication.md](../../authentication.md)。
> - 公共 HTTP 状态码与通用错误响应体见 [error-codes.md](../../error-codes.md)。
> - 文档编写规范与标准类型约束见 [SPEC.md](../../../open-api/SPEC.md)。
> - 面向外部第三方系统的机器 API Key 资产接口（`/api/v1/*`）见 [docs/open-api/README.md](../../../open-api/README.md)。

---

## 模块导航与接口统计

| 文档 | 覆盖后端路由模块 | 挂载前缀 | 接口数量 | 核心能力 |
|---|---|---|---:|---|
| [assets.md](./assets.md) | `backend/api/assets.py` | `/api` | 30 | 物理资产 CRUD、汇总/树、模板与批量导入、连通性校验、批量删除/SNMP 同步/口令上收、SSH/Web 访问入口、堆叠成员管理 |
| [cmdb.md](./cmdb.md) | `backend/api/cmdb.py` | `/api` | 37 | CMDB 资产/资源/设备/接口视图、SNMP 接口刷新与同步作业、字段权威度质量回填、租户/站点/VRF/VLAN 及业务绑定管理 |
| [dcim-racks-locations.md](./dcim-racks-locations.md) | `backend/api/racks.py`、`locations.py`、`spatial.py`、`dcim.py` | `/api`、`/api/dcim` | 63 | 机柜与机柜类型、U 位校验与设备上架/规划/克隆、位置树（站点/楼宇/楼层/机房/行）、空间平面图与地图注册表、DCIM 总览 |
| [fiber-and-odf.md](./fiber-and-odf.md) | `backend/api/fiber.py`、`odf.py` | `/api` | 37 | 光纤骨干/跳线/电路/拓扑与影响分析、光功率测量与 LLDP 失配检测；ODF 配线架/熔接盘/端口、光路追踪与静态端口导入 |
| [business-services.md](./business-services.md) | `backend/api/business_services.py` | `/api` | 34 | 客户档案、业务服务、销售归属、客户-设备/端口/资源关联、业务视角“我的服务”与运行态查询 |
| [credentials-and-registry.md](./credentials-and-registry.md) | `backend/api/credentials.py`、`platform_registry.py` | `/api`、`/api/platform-registry` | 39 | 凭据库 CRUD 与加密脱敏管理、批量同步与凭据引用校验；平台能力档（Platform Registry）与设备型号/OID 注册表（Device Registry） |
| **合计** | **11 个路由模块（12 个 Router）** | — | **240** | — |
