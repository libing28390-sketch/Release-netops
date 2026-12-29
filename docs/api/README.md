# Nexora 平台内部 API 参考文档

本文档为 Nexora 网络运维平台**主应用内部 API**（挂载于主 FastAPI 实例，版本 `2.0.0`）的统一接口参考，覆盖系统核心、资产与 DCIM、网络与 IPAM、监控与告警、自动化与配置管理、特权访问与 AI 中心共 **6 大业务域、1,242 个已挂载接口**。

> **文档与校验规范**：所有接口均遵循 [../open-api/SPEC.md](../open-api/SPEC.md) 的 TCE API 3.0 风格 6 段式模板与 JSON/OpenAPI 标准类型体系，并由 [`scripts/check_api_docs.py`](../../scripts/check_api_docs.py) 基于 `backend/core/app_bootstrap.py` 执行 AST 级防漂移校验。

---

## 1. 服务地址与接口平面边界

| 平面 | 挂载前缀 | 调用方与认证 | 说明 |
|---|---|---|---|
| **主平台内部 API（本文档）** | `/api/*`（含少数根路径 Prometheus 指标及 `/api/v1/ai/*`） | Nexora Web 控制台与授权内部客户端；使用用户会话令牌 `Authorization: Bearer <session_token>` | 覆盖全部 6 大业务域共 **1,242** 个路由（含 HTTP 与 WebSocket） |
| **开放平台数据面 API v1** | `/api/v1/*`（不含 `/api/v1/ai/*`） | 外部机器客户端；仅接受机器 API Key `nxk_live_*` | 独立子应用挂载，接口契约与规范见 [../open-api/README.md](../open-api/README.md)（本文档**不重复**列示其 29 个开放接口） |
| **开放平台管理面 API** | `/api/open-api/*` | 管理员控制台（`Administrator`） | 归属开放平台文档统一维护，见 [../open-api/endpoints/client-management.md](../open-api/endpoints/client-management.md) |

### 默认运行地址
- **开发环境**：
  - Linux：`http://<host>:5310`
  - Windows：`http://<host>:15310`（可通过环境变量 `BACKEND_PORT` 覆盖）
- **交互式调试与 Schema**：
  - Swagger UI：`/api/docs`（`/docs` 自动重定向至此）
  - ReDoc：`/api/redoc`（`/redoc` 自动重定向至此）
  - OpenAPI JSON：`/api/openapi.json`

---

## 2. 公共约定文档

| 文档 | 内容摘要 |
|---|---|
| [authentication.md](./authentication.md) | 会话认证、RBAC 角色与资源级权限模型、业务受限账号、License 门禁、WebSocket 鉴权、公开路由清单、分页与脱敏规则 |
| [error-codes.md](./error-codes.md) | HTTP 状态码使用规则、标准错误体与传统错误体双格式说明、`RequestValidationError` 清洗机制与常见业务错误场景 |
| [../open-api/SPEC.md](../open-api/SPEC.md) | 接口文档 6 段式模板、标准数据类型写法（`string`/`integer`/`number`/`boolean`/`T[]`/`object`/`T \| null`）与写作红线 |
| [../open-api/README.md](../open-api/README.md) | 外部开放平台 API v1（`/api/v1/*`）与管理面（`/api/open-api/*`）完整文档入口 |
| [../../sdk/python/README.md](../../sdk/python/README.md) | 零依赖 Python 3.10+ SDK（`nexora_sdk`）安装、快速上手、重试/幂等/ETag/SSE/WebSocket 用法与可运行示例 |

### Python SDK 快速上手
```bash
pip install -e sdk/python
```
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
health = client.get("/api/health")
print(health)
```

---

## 3. 业务域导航

| 业务域 | 目录 | 路由数 | 覆盖模块 |
|---|---|---|---|
| **系统与核心** | [domains/system/](./domains/system/README.md) | 80 | 健康检查与主机资源、Prometheus 指标、用户/登录/MFA/密码找回、初始化向导、系统信息与许可证、终端中继、对象存储与路由、通知、标签、审计事件、资源权限范围 |
| **资产与 DCIM** | [domains/assets-dcim/](./domains/assets-dcim/README.md) | 240 | 物理资产、机柜、站点与位置、空间拓扑、光纤与 ODF、DCIM、CMDB、业务服务、凭据金库、平台与设备注册表 |
| **网络与 IPAM** | [domains/network-ipam/](./domains/network-ipam/README.md) | 217 | 设备管理与健康度、接口管理、IP 定位、IPAM、拓扑与图标、自动发现、网络图谱、容量规划、Windows 管理、LibreNMS 原生接口 |
| **监控与告警** | [domains/monitoring-alerts/](./domains/monitoring-alerts/README.md) | 217 | 监控指标与 v1 监控接口、遥测采集、监控存储、告警规则与事件、报表、采集计划 |
| **自动化与配置** | [domains/automation-config/](./domains/automation-config/README.md) | 210 | 作业与定时任务、自动化编排、Playbook（含 WebSocket）、命令与配置模板、配置备份与策略、配置漂移/检索/差异分析、合规与巡检、TextFSM 模板 |
| **特权访问与 AI** | [domains/ops-ai/](./domains/ops-ai/README.md) | 278 | PAM 堡垒机与 Web 会话（含 WebSocket）、远程桌面（含 WebSocket）、变更单、事件工单与服务请求、知识库引擎（9 模块）、AI Center 与 `/api/v1/ai/*` |

> **合计**：`80 + 240 + 217 + 217 + 210 + 278 = 1,242` 个已挂载路由（不含开放平台 29 个路由）。

---

## 4. 防漂移校验命令

修改后端路由或接口文档后，请运行以下命令确认文档与代码严格同步：

```bash
# 校验全平台 1,242 个内部接口文档
python scripts/check_api_docs.py

# 仅校验单个业务域
python scripts/check_api_docs.py --domain system

# 查看从 app_bootstrap.py 自动发现的全部已挂载路由
python scripts/check_api_docs.py --list-routes --domain system

# 校验开放平台 API v1 及管理面文档
python scripts/check_open_api_docs.py
```
