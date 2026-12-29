# 监控、遥测、告警与报表接口（monitoring-alerts）

本目录收录 Nexora 监控告警域全部 7 个后端路由模块的 API 参考文档，所有路由均挂载于 `backend/core/app_bootstrap.py`（`prefix="/api"`），共 **217 个**展开路由。

公共鉴权、RBAC 角色与响应/错误约定参见：
- [平台接口总览](../../README.md)
- [鉴权与权限说明](../../authentication.md)
- [公共错误码与异常格式](../../error-codes.md)

## 文档索引

| 文档 | 源模块 | 路由器前缀（挂载后） | 接口数 | 覆盖范围 |
|---|---|---|---|---|
| [monitoring-core.md](./monitoring-core.md) | `backend/api/monitoring.py`（前 30 个） | `/api` | 30 | 采集状态与诊断、监控设备检索、监控总览、设备实时/趋势遥测、监控告警、健康设备、事件（Incidents）处置与只读剧本推荐/执行、外网拨测与放行策略 |
| [monitoring-wan.md](./monitoring-wan.md) | `backend/api/monitoring.py`（后 55 个展开） | `/api` | 55 | WAN 选项与接口刷新、Scoped Grafana 查询（`GET`/`POST`）、专线生命周期与 SLA 策略、WAN 告警/维护窗口/报表、探针绑定与路由证据、关联分析与容量建议、线路组与逻辑服务 |
| [monitoring-v1.md](./monitoring-v1.md) | `backend/api/monitoring_v1.py` | `/api/monitoring` | 53 | 指标后端查询、SNMP 模块与变体 CRUD/测试/发布、采集器生命周期与 Fabric 调度、采集计划编排/预检/下发、编译发布与回滚、目标分配与硬件发现、指标查询、采集健康、监控报表与导出、Shadow 对比 |
| [telemetry-and-storage.md](./telemetry-and-storage.md) | `backend/api/telemetry.py`、`backend/api/monitoring_storage.py` | `/api/monitoring/telemetry`、`/api/monitoring` | 26 | Telemetry 协议画像、采集器端点校验、订阅模板、TLS 引用配置、设备配置与订阅全生命周期、异步下发作业、接收器内部状态上报；VictoriaMetrics 磁盘保护阈值 |
| [alerts.md](./alerts.md) | `backend/api/alerts.py` | `/api` | 51 | 告警活动/投递/关联/风暴、离线规则演练与健康评估、静默策略、维护窗口、告警规则 CRUD 与审批、SMTP Profile 与默认邮件通道、批量处置、Grafana Webhook |
| [reports-and-collection.md](./reports-and-collection.md) | `backend/api/reports.py`、`backend/api/collection_plans.py` | `/api`、`/api/collection-plans` | 2 | 运维总览看板报表、批量采集计划可选项 |
| **合计** | **7 个模块** | — | **217** | **100% 路由覆盖** |

## 域级关键说明
- **多方法展开**：`GET`/`POST /api/monitoring/wan-grafana/api/v1/query` 在源码中通过 `@router.api_route(..., methods=['GET', 'POST'])` 定义，文档中按 `GET` 与 `POST` 拆分为两个独立章节（且标明 `include_in_schema=False`）。
- **未绑定函数**：`backend/api/collection_plans.py` 中除 `GET /api/collection-plans/bulk-options` 外的辅助函数未挂载至路由表，未纳入接口文档。
- **零明文凭据**：SNMP 凭据、TLS 私钥引用及 SMTP 口令均不通过本域接口以明文返回；所有示例统一使用 `<jwt_token>`、`<telemetry_token>` 及 RFC 5737 文档网段（`198.51.100.x`）。
