---
name: netops-ai-copilot
description: >-
  Use when designing, modifying, or debugging Nexora AI Copilot, 13-module
  zero-token routing, scope/RBAC isolation, outage investigation, conversation
  entity memory, RAG/semantic cache, MCP slash tools, prompt caching, or AI
  Center usage/health/security egress flows.
---

# Nexora AI Copilot & 13-Module Architecture Skill

## 1. 十三大功能模块跨模块零 Token 架构
- Nexora 平台包含 13 个一级功能模块（`src/components/AppSidebar/navConfig.ts`：实时监控、终端接入、告警处置、资产与配置、基础设施管理 DCIM、CMDB 基础数据、IPAM、配置管理、自动化、工单管理、容量与报表、AI 中心、平台管理）。Copilot 是跨模块的统一智能入口，路由遵循 **「四向定性分流 → 实体解析/继承 → 只读能力总线（`module_bus.py`，17 个 handler） → 问啥答啥渲染」**：
  1. **四向定性**：区分 `FACT_QUERY`（查事实 → 0 Token 本地总线）、`HOW_TO`（问配法/命令/规格 → 知识库/语义缓存）、`ACTION_EXEC`（写操作/代登 → 0 Token 只读拦截+模块跳转）、`REASONING`（为什么/有关联吗/根因分析 → 携带精简本地事实进 LLM）。
  2. **会话实体工作记忆（`backend/ai/services/entity_context.py`）**：随会话持久化焦点对象（`entity_context_json`：`device_id/hostname/ip/vendor/site/prefix/rack`），支持跨模块零 Token 串联追问。
  3. **六道边界护栏**：
     - 防焦点串台：仅在出现指代词或省略主语的属性追问时继承焦点；含全网词或独立统计句默认查全网并首行回显范围。
     - 防多目标歧义：候选实体 >1 时 0 Token 本地澄清，不瞎猜。
     - 服务端权限与范围隔离（`backend/ai/services/copilot_scope.py`）：请求级 `ContextVar` 绑定 `RackScope` / 租户与资产视图范围，强制约束 PostgreSQL 本地查询与 SSE 指纹；复用 `core.rbac` 校验只读权限，物理级禁止查询密码、私钥、Community、Token 列。
     - 共享记忆与类脑三层记忆网络（`memory_graph.py`）：短期滚动摘要（超出 12 轮蒸馏）+ 情景记忆（90 天半衰期衰减 + 赫布强化）+ 长期语义/突触图谱（`ai_memory_nodes`/`ai_memory_edges`，2-hop 扩散激活，365 天半衰期）；严禁存凭据或实时易变遥测；普通调查分支拒绝 `remember`，写/强化/删统一校验 `ai.memory.manage`，受限查询不得跨权限复用记忆或缓存。
     - 自主推理安全边界（`backend/ai/agents/runner.py`）：单次运行硬上限 20 步 / 50 次只读工具调用 / 900s；工具输出强制包裹在 `<tool_result trust="untrusted">` 并截断至 8,000 字符，防提示词注入。
     - 问啥答啥：问告警先给“有/无 + 未恢复明细”；单设备给精简档案卡；禁止问 A 吐 8 节 B 报表。
     - 平滑移交：因果推理自动附带前序本地精简事实与明确缺口交给 LLM。

## 2. 失败显式暴露与掉线调查契约（Fail-Closed）
- **禁止从异常伪造健康结论**：`module_bus.py`、`copilot_tools.py` 及所有本地查询在 DB/数据源/采集失败时，必须显式返回“无法核实”且不附虚假事实引用；严禁吞掉异常后输出“配置与基线一致”“合规通过”或空健康结论。读取成功但无记录时，仅说明“该范围内未发现记录”。
- **时间边界掉线调查（`backend/ai/services/outage_investigation.py`）**：
  - `is_outage_question` 识别“为何掉线/昨晚怎么断了”类问题，不劫持普通在线/离线状态查询。
  - `investigate_outage` 按当前授权范围重新解析目标设备，按上海时区解析窗口（`昨晚`=前日 18:00–当日 06:00、`凌晨`=00:00–06:00、`早上`=06:00–12:00，进行中窗口截至当前时刻），读取告警、接口指标、变更单与配置备份，输出必须明确区分“已确认事实+来源”与“超时/缺失的未验证项”。

## 3. 零 Token 本地执行、MCP 指令与语义向量
- 本地操作意图（`asset_analysis`、`device_search`、`alarm_search`、`ip_location`、`mac_location`、`local_ops`）必须直接返回 `execution_mode="local_operation"`, `token_source="local_zero"`（0 LLM 调用，禁止落入 `chat_stream`）。
- 显式 `/` 指令由 `backend/ai/mcp/registry.py` 统一注册并经 `GET /api/ai/assistant/tools` 动态下发至前端 `/` 菜单（当前共 14 个：`/ip`、`/mac`、`/neighbors`、`/alarms`、`/ipam`、`/interfaces`、`/changes`、`/pam`、`/racks`、`/tickets`、`/sop`、`/config`、`/troubleshoot`、`/web`），执行时 0 Token 跳过 LLM 意图解析。
- 知识库高分命中（默认 `score >= 0.85` 且非对比/深度解释）直接本地渲染原文+出处；重复单轮知识问答优先命中 `ai_semantic_qa_cache`；送入 LLM 的 `context_facts` 用紧凑 Markdown 而非冗长 `json.dumps()`。
- **语义向量默认关闭（`semantic_vectors.py`）**：环境变量未设置、空值或 `none` 均关闭语义向量；仅显式设为 `auto` 时才查询数据库启用的 embedding Provider。
- 后台轻量场景（`natural_query`、`model_health_probe`）无显式路由时优先选本地/最低成本/Flash 模型；定时健康探测优先使用 0 Token `GET /models`。

## 4. AI 安全网关与外发门禁（`backend/ai/security/`）
- **部署硬上限与白名单**：Provider 类型受 `AI_PROVIDER_ALLOWLIST` 约束；空 endpoint allowlist 对远端 Provider 必须 fail-closed；本地/Ollama 配置远端 HTTPS endpoint 时同样须通过部署与 Provider endpoint pattern 检查。
- **Web 外发与代理隔离**：所有 Web 查询入口（含 `/web` 直接 MCP 路径）共用 AI Web egress 权限判断；HTTPX Provider 请求及 Langfuse sidecar 禁止继承环境变量 ambient proxy。
- **远端 `INTERNAL` 外发门禁**：聊天、候选模型切换、embedding、rerank 共用统一校验——要求供应商确认不用于训练、留存天数在 `0–3650`（`0` 表示零留存）、具备 DPA 引用及有效且不晚于当前时间的审核日期。

## 5. Prompt Cache（KV Cache）稳定性清单
- `messages[0]`（System Prompt）在普通多轮会话中保持 100% 静态字节一致；每轮动态状态（`knowledge_no_match`、`web_search`）一律下沉到最后一条 `user` 消息的 `Turn Guidance`。
- 长技术会话建立后锁定统一历史预算，禁止在 `48k` 与 `96k/110k` 间逐轮震荡；历史中的大报表须经确定性纯函数压缩后再进入 LLM `history`。
- `cached_tokens` 兼容提取 `prompt_cache_hit_tokens`、`prompt_tokens_details.cached_tokens`、`cache_read_input_tokens`、`cached_tokens`，并持久化到 `ai_messages.cached_tokens`。

## 6. 变更验证（Zero-Token 窄回归）
- 后端改动优先跑定向测试：`npm run verify -- --backend backend/tests/ai/<target>.py`（需配置隔离的 `nexora_pytest_*` 测试库，严禁触发真实模型计费外呼或连接真实网络设备）。
- 前端改动（`src/pages/ai/`）优先跑对应单测：`npm run verify -- src/pages/ai/<path>.test.tsx`。
