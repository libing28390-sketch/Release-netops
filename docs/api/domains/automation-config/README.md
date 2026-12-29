# 自动化与配置管理 API 文档（automation-config）

本目录覆盖 Nexora 平台**作业调度、自动化执行、Playbook 编排、配置模板与 TextFSM 解析、配置备份与策略、配置漂移/检索/差异分析、合规与巡检**域的全部挂载路由（共 **14** 个路由模块、**210** 条挂载路由，含 209 条 HTTP 路由与 1 条 WebSocket 路由）。

> 公共鉴权、RBAC 权限模型、租户/站点隔离、分页约定、错误响应信封与安全脱敏规则见：
> - 平台认证与公共约定：[authentication.md](../../authentication.md)
> - 平台错误码与异常格式：[error-codes.md](../../error-codes.md)
> - API 总索引：[README.md](../../README.md)

---

## 文档索引与路由分布

| 文档文件 | 覆盖后端模块 | 路由器 | 路由数 | 主要能力 |
|---|---|---|---|---|
| [jobs-and-automation.md](./jobs-and-automation.md) | `backend/api/jobs.py` | `jobs_router` | 8 | 统一作业生命周期、目标级认领/回写、取消、重试与异步入队执行 |
| [jobs-and-automation.md](./jobs-and-automation.md) | `backend/api/scheduled_jobs.py` | `scheduled_jobs_router` | 11 | 定时作业/执行计划 CRUD、审批校验、启停、Cron 预览、运行历史与人工裁定 |
| [jobs-and-automation.md](./jobs-and-automation.md) | `backend/api/automation.py` | `automation_router` | 11 | 脚本库语法/风险校验与审批流、受控命令执行、配置审批流、ICMP Ping |
| [playbooks.md](./playbooks.md) | `backend/api/playbooks/routes.py` | `playbooks_router` | 28 | Playbook 平台与场景、版本发布流、执行审批门禁、预览/执行、输出解析、确认提交与实时 WebSocket |
| [templates-and-textfsm.md](./templates-and-textfsm.md) | `backend/api/templates.py` | `templates_router` | 13 | 传统配置模板双路径（`/templates` & `/config-templates`）与全局变量 CRUD |
| [templates-and-textfsm.md](./templates-and-textfsm.md) | `backend/api/config_templates.py` | `config_templates_router` | 26 | 企业级配置模板详情、参数校验与渲染、参数档案、测试、评审、版本对比、导入导出及转自动化任务 |
| [templates-and-textfsm.md](./templates-and-textfsm.md) | `backend/api/textfsm_templates.py` | `textfsm_templates_router` | 14 | TextFSM 模板 CRUD、测试、自动/AI 生成、解析缺口诊断与智能解析 |
| [config-backups-and-policies.md](./config-backups-and-policies.md) | `backend/api/configs.py` | `configs_router` | 25 | 配置快照 CRUD/下载/对比、备份运行记录/统计/重试、全局调度与保留策略、手动备份 |
| [config-backups-and-policies.md](./config-backups-and-policies.md) | `backend/api/config_backup_policies.py` | `config_backup_policies_router` | 8 | 配置备份策略 CRUD、范围预览与立即执行（前缀 `/api/configs/backup-policies`） |
| [config-drift-search-diff.md](./config-drift-search-diff.md) | `backend/api/config_drift.py` | `config_drift_router` | 8 | 配置漂移摘要、全量扫描、设备差异/基线管理、回滚预览与漂移历史 |
| [config-drift-search-diff.md](./config-drift-search-diff.md) | `backend/api/config_search.py` | `config_search_router` | 15 | 配置全文检索、索引重建与状态、最近/保存搜索、关联分析、导出与一键转合规规则 |
| [config-drift-search-diff.md](./config-drift-search-diff.md) | `backend/api/config_diff_analysis.py` | `config_diff_analysis_router` | 15 | 差异分析与内联分析、导出/确认/来源关联、黄金基线、变更验证工作流、配置合规规则与扫描 |
| [compliance-and-inspections.md](./compliance-and-inspections.md) | `backend/api/compliance.py` | `compliance_router` | 6 | 平台合规概览、规则查询、发现项列表/详情/状态更新与合规扫描触发 |
| [compliance-and-inspections.md](./compliance-and-inspections.md) | `backend/api/inspections.py` | `inspections_router` | 22 | 巡检计划、巡检执行与对比、巡检项 CRUD、趋势分析、关联规则、报告导出与输出解析 |

**合计**：**210** 条挂载路由（209 HTTP + 1 WS）。

---

## 挂载与约定说明

- 全部 14 个路由器在 `backend/core/app_bootstrap.py` 中统一以 `prefix="/api"` 挂载。
- 除 `config_backup_policies_router` 在模块内声明 `APIRouter(prefix="/configs/backup-policies")` 外，其余路由器模块内前缀均为 `""`。
- `backend/api/playbooks/` 包中仅 `routes.py` 定义路由；`__init__.py`、`scenarios.py`、`builtin_scenarios.py`、`engine.py`、`manager.py` 无直接挂载路由。
- `backend/api/templates.py` 中 4 个处理器存在双装饰器（同时挂载 `/api/templates*` 与 `/api/config-templates*`），文档中均按实际挂载路由逐条列出。
- 本域全部示例均使用占位令牌 `<jwt_token>` 与 RFC 5737 示例 IP（`198.51.100.x`），不包含任何真实凭据或密钥。

## 本地校验命令

```bash
python scripts/check_api_docs.py --domain automation-config
```
