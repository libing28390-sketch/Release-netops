# 运维治理与 AI 域 API 参考（`ops-ai`）

本目录覆盖 Nexora 内部平台 **运维受控访问（PAM / 远程桌面）**、**变更单与事件/服务工单**、**知识引擎（RAG 知识库与评测）** 以及 **AI Copilot 智能运维中心** 全部 **278** 个已挂载接口（含 3 个 WebSocket 隧道接口与 8 个知识引擎尾部斜杠兼容别名）。

公共认证与 RBAC 规则见 [authentication.md](../../authentication.md)，公共错误响应与状态码见 [error-codes.md](../../error-codes.md)，接口契约与文档规范见 [SPEC.md](../../../open-api/SPEC.md)。

> **挂载前缀说明**（以 `backend/core/app_bootstrap.py` 为单一事实源）：
> - 除 `ai_v1_chat_router`（`backend/ai/api/chat_v1.py`，无额外前缀，自身前缀 `/api/v1/ai`）外，本域其余路由全部挂载在主应用 `/api` 前缀下。
> - `/api/v1/ai/*` 路由挂载在主应用上，使用用户 JWT/Session 认证，与独立挂载的机器密钥子应用 `/api/v1/*`（见 [Open Platform API](../../../open-api/README.md)）严格隔离。

---

## 子文档导航

| 文档 | 覆盖后端模块 | 挂载前缀 | 路由数 | 核心能力 |
|---|---|---|---:|---|
| [pam-and-remote-desktop.md](./pam-and-remote-desktop.md) | `backend/api/pam.py`（HTTP + WS）、`pam_web.py`、`remote_desktop.py`（HTTP + WS） | `/api` | 47 | SSH/Web/RDP/VNC 受控会话、审批、JIT/破窗授权、录屏、行为风险与 Guacamole/SSH WebSocket 隧道 |
| [change-orders-and-tickets.md](./change-orders-and-tickets.md) | `backend/api/change_orders/`（7 个子路由）、`backend/api/tickets/`（事件工单 + 服务工单） | `/api` | 49 | 变更单全生命周期、状态流转、模板/收藏/附件/责任矩阵/结果评审、事件工单与服务台工单 |
| [knowledge-engine.md](./knowledge-engine.md) | `backend/api/knowledge_{sources,contract,evaluation,uat,traces,documents,catalog,collections,ingestion}.py` | `/api/knowledge*` | 59 | 知识源注册、契约探针、文档生命周期、产品目录、自定义集合、摄取管线、检索追踪、评测与浏览器 UAT |
| [ai-copilot-assistant.md](./ai-copilot-assistant.md) | `backend/ai/api/assistant.py`、`backend/ai/api/chat_v1.py` | `/api/ai/assistant`、`/api/v1/ai` | 56 | AI Copilot 对话/SSE 流式问答、会话管理、工具调用、上下文诊断与 V1 版本化对话契约 |
| [ai-copilot-platform.md](./ai-copilot-platform.md) | `backend/ai/api/{providers,models,prompts,analyze,usage,agents,governance,security,diagnostics}.py` | `/api/ai/*` | 67 | 模型供应商、路由与模型管理、提示词中心、智能分析、用量审计、Agent 工具、变更治理、安全网关与只读诊断 |
| **合计** | **29 个路由源文件** | — | **278** | — |

---

## 安全与校验基线

1. **零明文凭据**：本域所有接口均禁止返回设备密码、私钥、SNMP 凭据或大模型供应商 API Key 原文；文档示例统一使用 `<jwt_token>` 与 RFC 5737 示例 IP（`198.51.100.x`）。
2. **标准数据类型**：所有参数与响应表的 `类型` 列严格使用标准 JSON/OpenAPI 类型（`string`、`integer`、`number`、`boolean`、`T[]`、`object`、`T \| null`）。
3. **自动化漂移校验**：可执行 `python scripts/check_api_docs.py --domain ops-ai` 验证 100% 路由覆盖度、6 段固定模板、类型规范与相对链接完整性。
