# AI Copilot 助手与 V1 稳定对话接口

本文件覆盖 Nexora AI Copilot 助手、知识库治理、MCP 工具、附件解析、运维记忆图谱以及 AI V1 稳定对话契约接口，共 **56 个接口**，对应两个后端路由文件：

- `backend/ai/api/assistant.py`（43 个接口）：经 `ai_router`（前缀 `/api/ai`）叠加子路由前缀 `/assistant` 挂载至 `/api/ai/assistant/*`。
- `backend/ai/api/chat_v1.py`（13 个接口）：直接挂载在主应用上（无额外前缀），子路由前缀 `/api/v1/ai`。

> **重要边界说明**：本文件中的所有 `/api/v1/ai/*` 接口均挂载在 **Nexora 主应用**上，使用用户 JWT/Session 认证与 AI 权限码（`ai.*`）鉴权，**与独立隔离的开放平台 `/api/v1/*` 子应用（仅接受机器 API Key `nxk_live_*`）完全分离**，不会出现在 `/api/v1/openapi.json` 中。

公共认证、会话、RBAC 权限模型与全局响应约定见 [authentication.md](../../authentication.md)；公共 HTTP/平台错误码见 [error-codes.md](../../error-codes.md)。

> **稳定错误响应信封**：`/api/ai/*` 与 `/api/v1/ai/*` 均属于 `is_stable_api_path` 范围。失败响应统一返回：
> ```json
> {
>   "success": false,
>   "error": { "code": "ERROR_CODE", "message": "可读错误描述", "request_id": "req_..." },
>   "detail": "可读错误描述"
> }
> ```
> 当后端抛出包含 `details` 的结构化错误时，`error` 对象内会附带 `details` 字段。

> **鉴权与实时会话校验说明**：
> - 权限码为 `ai.copilot.use` 或 `ai.copilot.feedback` 的接口会额外提取 `Authorization: Bearer <jwt_token>` 并执行 `validate_session_token_fresh` 实时会话校验；缺失或失效返回 `401 AUTHENTICATION_REQUIRED`。
> - 权限码为 `ai.assistant`、`ai.use`、`ai.view`、`ai.knowledge.manage`、`ai.memory.manage` 的接口通过 `require_ai_permission` 校验当前会话与角色权限（`Administrator` 拥有全部 `ai.*` 权限；`Operator` 拥有 `ai.view`、`ai.use`、`ai.assistant`、`ai.copilot.use`、`ai.copilot.feedback` 等；`Viewer` 默认仅拥有 `ai.view`，仅当账号 `ai_copilot_enabled=true` 时额外获授 `ai.copilot.use` 与 `ai.copilot.feedback`）。

---

## 一、AI Copilot 对话、反馈与诊断案件（`assistant.py`）

## 发起 Copilot 同步对话（`POST /api/ai/assistant/chat`）

### 1. 接口描述
- **功能说明**：向 AI Copilot 发起一次非流式问答请求，支持多轮历史、持久会话关联、指定模型、上下文注入及澄清问答（`clarification`）提交或取消。
- **鉴权与权限**：需要 `ai.copilot.use` 权限（强制校验实时 `Authorization: Bearer <jwt_token>`）。请求按 `copilot_scope` 严格限定租户、站点与设备组数据范围。
- **限额与约束**：请求体禁用未知字段（`extra="forbid"`）。每日调用次数受 `AI_COPILOT_DAILY_REQUEST_LIMIT`（默认 `1000`，`<=0` 不限）限制。若命中安全策略预检，将记录安全事件与高危事件单，并以 `200 OK` 返回本地拦截结果（`security_result: "blocked"`，`external_egress: false`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/chat`
- **请求头**：无特有请求头（使用公共 `Authorization: Bearer <jwt_token>` 与 `Content-Type: application/json`）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `message` | Body | 是 | `string` | 用户提问或指令内容 |
| `history` | Body | 否 | `object[] \| null` | 历史消息列表；每项含 `role`（`string`，1–32 字符）和 `content`（`string`，1–200000 字符）；传入 `conversation_id` 时以服务端会话历史为准 |
| `conversation_id` | Body | 否 | `string \| null` | 持久会话 ID；传入时自动加载会话历史并持久化用户消息与助手回复 |
| `model_id` | Body | 否 | `string \| null` | 显式指定模型 ID；传入且存在 `conversation_id` 时会锁定为会话模型 |
| `context` | Body | 否 | `object` | 运维上下文（`CopilotContext`），默认 `{}`，禁用未知字段；含 `device_id`、`interface`、`site_id`、`time_range`、`vendor`、`platform`、`model`、`product_model`、`version`、`software_version`、`os`、`os_family`、`workspace_id`、`department`、`impact_scope`、`scope`、`case_id`、`alert_ids`（`string[]`，上限 100）、`topology_neighbors`（`string[]`，上限 100）、`recent_changes`（`string[]`，上限 100）、`metrics`（`object`）、`document_scope`（`object`）、`web_search`（`boolean \| null`） |
| `clarification` | Body | 否 | `object \| null` | 澄清问答响应对象（`ClarificationAnswer`），禁用未知字段：`state_id`（`string \| null`，最大 80）、`revision`（`integer \| null`，0..100000）、`values`（`object`，键值对字符串映射，最多 12 项）、`action`（`string`，枚举 `submit` / `cancel`，默认 `submit`） |
| `stream_id` | Body | 否 | `string \| null` | 流标识，匹配 `^[A-Za-z0-9_-]{8,128}$`（非流式接口兼容保留字段） |
| `last_event_id` | Body | 否 | `integer \| null` | 上次事件序号，范围 `0..10000000`（非流式接口兼容保留字段） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：核心字段如下（服务层按意图与执行路径附带扩展字段，如 `copilot`、`plan` 等）：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `answer` | `string` | 助手回复正文（安全拦截时为固定提示文案） |
| `intent` | `string` | 识别意图；安全拦截时为 `security_violation` |
| `facts_retrieved` | `boolean` | 是否检索到事实或知识库证据 |
| `citations` | `object[]` | 引用来源列表 |
| `request_id` | `string` | 请求追踪 ID |
| `security_result` | `string` | 安全判定结果（拦截时为 `blocked`） |
| `security` | `object` | 安全策略详情（拦截时含 `decision: "block"`、`result_code`） |
| `error_code` | `string \| null` | 安全拦截或异常时的错误码（如 `AI_SECURITY_SENSITIVE_DATA`） |
| `execution_mode` | `string` | 执行模式（拦截时为 `local_security_block`） |
| `external_egress` | `boolean` | 是否发生外部模型出站调用 |
| `input_tokens` | `integer` | 输入 Token 数 |
| `output_tokens` | `integer` | 输出 Token 数 |
| `token_source` | `string` | Token 统计来源（拦截时为 `local_zero`） |
| `fallback_used` | `boolean` | 是否触发模型降级回退 |
| `clarification` | `object \| null` | 需要用户进一步澄清时返回的持久化澄清状态 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/chat" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "message": "核心交换机 198.51.100.10 最近 1 小时有哪些告警？",
    "context": { "site_id": "site_dc1", "time_range": "1h" }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/chat",
    json_body={
        "message": "核心交换机 198.51.100.10 最近 1 小时有哪些告警？",
        "context": {"site_id": "site_dc1", "time_range": "1h"},
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "answer": "核心交换机 198.51.100.10 在最近 1 小时内无新增严重告警。",
  "intent": "alert_query",
  "facts_retrieved": true,
  "citations": [],
  "request_id": "req_01j9ai001",
  "execution_mode": "local_grounded",
  "external_egress": false,
  "input_tokens": 320,
  "output_tokens": 48,
  "token_source": "gateway",
  "fallback_used": false
}
```
- **失败响应示例（429）**：
```json
{
  "success": false,
  "error": {
    "code": "AI_QUOTA_EXCEEDED",
    "message": "今日 Copilot 使用次数已达上限，请明天再试。",
    "request_id": "req_01j9ai002"
  },
  "detail": "今日 Copilot 使用次数已达上限，请明天再试。"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | 会话消息无法安全落库（`message cannot be stored safely`） |
| `404` | `RESOURCE_NOT_FOUND` | 指定的 `conversation_id` 不存在或不属于当前用户/租户（`conversation not found`） |
| `429` | `AI_QUOTA_EXCEEDED` | 超出用户每日 Copilot 调用次数上限 |

---

## 发起 Copilot 流式对话（`POST /api/ai/assistant/chat-stream`）

### 1. 接口描述
- **功能说明**：以 SSE（Server-Sent Events）流式返回 AI Copilot 回答过程、路由元数据与最终完成事件；支持通过 `stream_id` 与 `last_event_id` 在有界内存窗口内断线重连与幂等重放。
- **鉴权与权限**：需要 `ai.copilot.use` 权限（强制校验实时 `Authorization: Bearer <jwt_token>`）。
- **限额与约束**：请求体同同步对话；受 `AI_COPILOT_DAILY_REQUEST_LIMIT` 限制（重放已完成流或带 `last_event_id` 续传时不重复扣减）。`sse_stream_registry` 窗口上限为 `MAX_STREAMS=256`、`MAX_EVENTS=4096`、单事件 `MAX_EVENT_BYTES=2 MiB`。命中安全策略预检时返回 SSE `error` + `done`（`finish_reason: "security_blocked"`）事件流。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/chat-stream`
- **请求头**：无特有请求头（使用公共 `Authorization: Bearer <jwt_token>` 与 `Content-Type: application/json`）。

### 3. 输入参数
请求体与 `POST /api/ai/assistant/chat` 完全一致（`ChatRequest`），其中断线续传相关字段说明如下：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `message` | Body | 是 | `string` | 用户提问或指令内容 |
| `history` | Body | 否 | `object[] \| null` | 历史消息列表（传入 `conversation_id` 时以服务端为准） |
| `conversation_id` | Body | 否 | `string \| null` | 持久会话 ID；流结束且有正文时自动落库并追加 `persisted` SSE 事件 |
| `model_id` | Body | 否 | `string \| null` | 显式指定模型 ID |
| `context` | Body | 否 | `object` | 运维上下文（`CopilotContext`），默认 `{}` |
| `clarification` | Body | 否 | `object \| null` | 澄清问答响应（`ClarificationAnswer`） |
| `stream_id` | Body | 否 | `string \| null` | 客户端指定流 ID（`^[A-Za-z0-9_-]{8,128}$`）；用于幂等重放与断线续传 |
| `last_event_id` | Body | 否 | `integer \| null` | 重连时已收到的最后事件序号（`0..10000000`），服务端仅重放其后的事件 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: text/event-stream`、`Cache-Control: no-cache, no-transform`、`X-Accel-Buffering: no`、`X-Stream-ID: <stream_id>`。
- **响应体**：SSE 事件流（每条以空行分隔），关键事件如下：

| 事件类型 | 类型 | 描述 |
|---|---|---|
| `error` | `object` | 安全拦截或运行异常事件，含 `code`（`string`）、`message`（`string`）、`retryable`（`boolean`） |
| `done` | `object` | 流结束事件；安全拦截时含 `finish_reason: "security_blocked"`、`security_result: "blocked"`、`external_egress: false`、`execution_mode`、`input_tokens`、`output_tokens`、`token_source` |
| `persisted` | `object` | 传入 `conversation_id` 且助手消息成功持久化后发出：`type: "persisted"`、`assistant_message_id`（`string`）、`conversation_id`（`string`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -N -X POST "https://<nexora-host>/api/ai/assistant/chat-stream" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "message": "分析 198.51.100.12 接口丢包原因",
    "conversation_id": "conv_demo001",
    "stream_id": "stream_demo_0001"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
for event in client.stream_sse(
    "POST",
    "/api/ai/assistant/chat-stream",
    json_body={
        "message": "分析 198.51.100.12 接口丢包原因",
        "conversation_id": "conv_demo001",
        "stream_id": "stream_demo_0001",
    },
):
    print(event)
```
- **成功响应示例（SSE 片段）**：
```text
data: {"type":"persisted","assistant_message_id":"msg_01j9ai009","conversation_id":"conv_demo001"}

```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "SSE_STREAM_CONFLICT",
    "message": "stream 已被其他请求占用或请求范围不一致",
    "request_id": "req_01j9ai003"
  },
  "detail": "stream 已被其他请求占用或请求范围不一致"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | 会话消息无法安全落库（`message cannot be stored safely`） |
| `404` | `RESOURCE_NOT_FOUND` | 指定的 `conversation_id` 不存在（`conversation not found`） |
| `409` | `SSE_STREAM_CONFLICT` | `stream_id` 已被其他租户/用户或不同请求指纹占用 |
| `409` | `SSE_REPLAY_WINDOW_EXPIRED` | `last_event_id` 已超出服务端有界重放窗口 |
| `429` | `AI_QUOTA_EXCEEDED` | 超出用户每日 Copilot 调用次数上限 |

---

## 提交 Copilot 回答反馈（`POST /api/ai/assistant/feedback`）

### 1. 接口描述
- **功能说明**：对指定会话中的某条助手消息提交赞/踩反馈及原因标签、备注，用于质量评估。
- **鉴权与权限**：需要 `ai.copilot.feedback` 权限（强制校验实时 `Authorization: Bearer <jwt_token>`）。
- **限额与约束**：目标消息必须归属当前租户与指定会话；`reasons` 最多 8 项，`comment` 最长 500 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/feedback`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `conversation_id` | Body | 是 | `string` | 会话 ID（长度 `1..120`） |
| `message_id` | Body | 是 | `string` | 目标消息 ID（长度 `1..120`） |
| `rating` | Body | 是 | `string` | 评价极性，枚举 `positive` / `negative` |
| `reasons` | Body | 否 | `string[]` | 反馈原因标签列表，默认 `[]`，最多 `8` 项 |
| `comment` | Body | 否 | `string` | 补充文字说明，默认 `""`，最长 `500` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 生成的反馈记录 ID |
| `rating` | `string` | 归一化后的评价极性（`positive` / `negative`） |
| `reasons` | `string[]` | 生效的原因标签列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/feedback" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "conversation_id": "conv_demo001",
    "message_id": "msg_01j9ai009",
    "rating": "positive",
    "reasons": ["accurate"],
    "comment": "定位步骤清晰"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/feedback",
    json_body={
        "conversation_id": "conv_demo001",
        "message_id": "msg_01j9ai009",
        "rating": "positive",
        "reasons": ["accurate"],
        "comment": "定位步骤清晰",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "fb_01j9ai010",
  "rating": "positive",
  "reasons": ["accurate"]
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "conversation message not found",
    "request_id": "req_01j9ai011"
  },
  "detail": "conversation message not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 指定会话或消息不存在（`conversation message not found`） |

---

## 创建 Copilot 诊断案件（`POST /api/ai/assistant/cases`）

### 1. 接口描述
- **功能说明**：基于故障现象、可选会话上下文与只读排查计划创建一条 Copilot 诊断案件（Diagnostic Case）。
- **鉴权与权限**：需要 `ai.assistant` 权限。
- **限额与约束**：请求体禁用未知字段（`extra="forbid"`）。`plan` 最多 20 步。若传入 `conversation_id`，该会话必须存在。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/cases`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `title` | Body | 是 | `string` | 案件标题（长度 `1..160`） |
| `symptom` | Body | 否 | `string` | 故障现象描述，默认 `""`，最长 `2000` 字符 |
| `conversation_id` | Body | 否 | `string \| null` | 关联会话 ID，最长 `120` 字符 |
| `context` | Body | 否 | `object` | 诊断范围上下文（`CopilotContext`），默认 `{}` |
| `plan` | Body | 否 | `object[]` | 排查计划列表（`CopilotPlanItem[]`），默认 `[]`，最多 `20` 项；每项含 `purpose`（必填 `string`，1..256）、`status`（`string`，默认 `planned`）、`read_only`（`boolean`，默认 `true`）、`step_no`（`integer \| null`，1..100）、`command`（`string \| null`，最大 512） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新创建的诊断案件 ID |
| `tenant_id` | `string` | 所属租户 ID |
| `title` | `string` | 安全处理后的案件标题 |
| `status` | `string` | 初始状态（固定 `open`） |
| `created_at` | `string` | 创建时间（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/cases" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "title": "核心链路抖动排查",
    "symptom": "198.51.100.10 到 198.51.100.20 丢包",
    "conversation_id": "conv_demo001",
    "plan": [{ "purpose": "检查接口错包计数", "step_no": 1, "read_only": true }]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/cases",
    json_body={
        "title": "核心链路抖动排查",
        "symptom": "198.51.100.10 到 198.51.100.20 丢包",
        "conversation_id": "conv_demo001",
        "plan": [{"purpose": "检查接口错包计数", "step_no": 1, "read_only": True}],
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "case_01j9ai012",
  "tenant_id": "tenant-default",
  "title": "核心链路抖动排查",
  "status": "open",
  "created_at": "2026-12-29T06:00:00Z"
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "conversation not found",
    "request_id": "req_01j9ai013"
  },
  "detail": "conversation not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 关联的 `conversation_id` 不存在（`conversation not found`） |

---

## 交接 Copilot 诊断案件（`POST /api/ai/assistant/cases/{case_id}/handoff`）

### 1. 接口描述
- **功能说明**：将指定诊断案件交接给处理人，附加摘要与工单草稿，并将案件状态流转为 `investigating`。
- **鉴权与权限**：需要 `ai.assistant` 权限。
- **限额与约束**：仅允许操作当前租户内的案件。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/cases/{case_id}/handoff`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `case_id` | Path | 是 | `string` | 诊断案件 ID |
| `summary` | Body | 否 | `string` | 交接摘要，默认 `""`，最长 `2000` 字符 |
| `assignee` | Body | 否 | `string` | 接手人标识，默认 `""`，最长 `120` 字符 |
| `ticket_draft` | Body | 否 | `string` | 工单草稿内容，默认 `""`，最长 `3000` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `case_id` | `string` | 诊断案件 ID |
| `status` | `string` | 更新后的状态（固定 `investigating`） |
| `handoff` | `object` | 经安全过滤后的交接载荷 |
| `updated_at` | `string` | 更新时间（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/cases/case_01j9ai012/handoff" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "summary": "已完成初查，建议核验光功率",
    "assignee": "netops-oncall",
    "ticket_draft": "请检查 198.51.100.10 万兆上联口光模块"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/cases/case_01j9ai012/handoff",
    json_body={
        "summary": "已完成初查，建议核验光功率",
        "assignee": "netops-oncall",
        "ticket_draft": "请检查 198.51.100.10 万兆上联口光模块",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "case_id": "case_01j9ai012",
  "status": "investigating",
  "handoff": {
    "summary": "已完成初查，建议核验光功率",
    "assignee": "netops-oncall",
    "ticket_draft": "请检查 198.51.100.10 万兆上联口光模块"
  },
  "updated_at": "2026-12-29T06:05:00Z"
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "diagnostic case not found",
    "request_id": "req_01j9ai014"
  },
  "detail": "diagnostic case not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 指定的诊断案件不存在（`diagnostic case not found`） |

---

## 执行知识检索调试测试（`POST /api/ai/assistant/knowledge-retrieval-test`）

### 1. 接口描述
- **功能说明**：按管理端检索契约执行一次 RAG 知识检索测试，返回归一化查询、实体解析结果、歧义判定、最终分块及解释/调试信息。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：请求体继承严格契约 `SearchContract`（`extra="forbid"`）；`filters` 仅生效白名单内的 19 个检索过滤键；返回 `final_chunks` 最多 `20` 条，单条正文经脱敏后截断至 `12000` 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/knowledge-retrieval-test`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `query` | Body | 是 | `string` | 检索测试语句（长度 `1..2000`） |
| `top_k` | Body | 否 | `integer` | 期望返回 Top-K 数量，默认 `5`，范围 `1..20` |
| `filters` | Body | 否 | `object` | 过滤条件对象（`RetrievalFilters`），默认 `{}`，支持白名单键：`knowledge_scope`（`all`/`official`/`enterprise`）、`directory_path`、`vendor`、`product_family`、`product_series`、`product_model`、`os_family`、`os_generation`、`software_train`、`software_release`、`cli_platform`、`document_category`、`feature_domain`、`feature`、`subfeature`、`risk_level`、`verification_level`、`rag_priority`、`applicability` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `contract_version` | `string` | 固定值 `ret-admin-test-v1` |
| `normalized_query` | `string \| null` | 归一化后的查询文本 |
| `entities` | `object` | 解析出的知识元数据与实体 |
| `filters` | `object` | 实际生效的过滤条件 |
| `resolution` | `object` | 匹配解析摘要，含 `outcome`、`ambiguous`（`boolean`）、`candidates`、`platform_candidates`、`match_method`、`match_score` |
| `final_chunks` | `object[]` | 最终命中分块（最多 20 条）；每项含 `chunk_id`、`document_id`、`document_name`、`source`、`knowledge_source_type`、`vendor`、`product_series`、`section`、`platform`、`score`、`score_components`、`version_evidence`、`content`（脱敏且 ≤12000 字符）、`context_chunk_ids` |
| `explanation` | `object` | 检索排序与过滤解释 |
| `debug` | `object` | 调试诊断信息 |
| `request_id` | `string` | 请求追踪 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/knowledge-retrieval-test" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "S6850 BGP 邻居震荡排查命令",
    "top_k": 5,
    "filters": { "vendor": "h3c", "knowledge_scope": "official" }
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/knowledge-retrieval-test",
    json_body={
        "query": "S6850 BGP 邻居震荡排查命令",
        "top_k": 5,
        "filters": {"vendor": "h3c", "knowledge_scope": "official"},
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "contract_version": "ret-admin-test-v1",
  "normalized_query": "s6850 bgp 邻居震荡排查命令",
  "entities": { "vendor": "h3c", "knowledge_scope": "official" },
  "filters": { "vendor": "h3c", "knowledge_scope": "official" },
  "resolution": {
    "outcome": "matched",
    "ambiguous": false,
    "candidates": [],
    "platform_candidates": [],
    "match_method": "hybrid",
    "match_score": 0.91
  },
  "final_chunks": [],
  "explanation": {},
  "debug": {},
  "request_id": "req_01j9ai015"
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "PERMISSION_DENIED",
    "message": "AI permission denied. Required permission: 'ai.knowledge.manage' (role 'Operator')",
    "request_id": "req_01j9ai016"
  },
  "detail": "AI permission denied. Required permission: 'ai.knowledge.manage' (role 'Operator')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行 IP 定位排障（`POST /api/ai/assistant/ip-location`）

### 1. 接口描述
- **功能说明**：对目标 IP 执行纯本地确定性定位与排障分析，不调用外部大模型（`external_egress: false`）。
- **鉴权与权限**：需要 `ai.use` 权限。
- **限额与约束**：仅返回脱敏后的定位事实（`sanitize_data`）与本地规则分析结论。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/ip-location`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `ip` | Body | 是 | `string` | 目标追踪 IP 地址 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `target_ip` | `string` | 输入的目标 IP 地址 |
| `facts` | `object` | 经脱敏的本地定位事实 |
| `analysis` | `object` | 本地确定性分析结果，含 `status_summary`、`root_cause_analysis`、`recommendations`、`analysis_source`、`external_egress` |
| `analysis_source` | `string` | 固定值 `local_deterministic` |
| `execution_mode` | `string` | 固定值 `local_sensitive_identifier` |
| `external_egress` | `boolean` | 固定值 `false` |
| `request_id` | `string \| null` | 固定值 `null` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/ip-location" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "ip": "198.51.100.25" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/ai/assistant/ip-location", json_body={"ip": "198.51.100.25"})
print(resp)
```
- **成功响应示例**：
```json
{
  "target_ip": "198.51.100.25",
  "facts": {},
  "analysis": {
    "status_summary": "completed",
    "root_cause_analysis": [],
    "recommendations": [],
    "analysis_source": "local_deterministic",
    "external_egress": false
  },
  "analysis_source": "local_deterministic",
  "execution_mode": "local_sensitive_identifier",
  "external_egress": false,
  "request_id": null
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "PERMISSION_DENIED",
    "message": "AI permission denied. Required permission: 'ai.use' (role 'Viewer')",
    "request_id": "req_01j9ai017"
  },
  "detail": "AI permission denied. Required permission: 'ai.use' (role 'Viewer')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 执行 MAC 定位排障（`POST /api/ai/assistant/mac-location`）

### 1. 接口描述
- **功能说明**：对目标 MAC 地址执行纯本地确定性追踪与排障分析，不调用外部大模型（`external_egress: false`）。
- **鉴权与权限**：需要 `ai.use` 权限。
- **限额与约束**：事实对象经过 `sanitize_data` 脱敏。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/mac-location`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `mac` | Body | 是 | `string` | 目标追踪 MAC 地址 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `mac` | `string` | 输入的原始 MAC 地址 |
| `facts` | `object` | 经脱敏的本地定位事实 |
| `analysis` | `object` | 本地确定性分析结果，含 `path_summary`、`recommendations`、`analysis_source`、`external_egress` |
| `analysis_source` | `string` | 固定值 `local_deterministic` |
| `execution_mode` | `string` | 固定值 `local_sensitive_identifier` |
| `external_egress` | `boolean` | 固定值 `false` |
| `request_id` | `string \| null` | 固定值 `null` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/mac-location" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "mac": "00:1A:2B:3C:4D:5E" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/ai/assistant/mac-location", json_body={"mac": "00:1A:2B:3C:4D:5E"})
print(resp)
```
- **成功响应示例**：
```json
{
  "mac": "00:1A:2B:3C:4D:5E",
  "facts": {},
  "analysis": {
    "path_summary": "local trace",
    "recommendations": [],
    "analysis_source": "local_deterministic",
    "external_egress": false
  },
  "analysis_source": "local_deterministic",
  "execution_mode": "local_sensitive_identifier",
  "external_egress": false,
  "request_id": null
}
```
- **失败响应示例（401）**：
```json
{
  "success": false,
  "error": {
    "code": "AUTHENTICATION_REQUIRED",
    "message": "Authentication required",
    "request_id": "req_01j9ai018"
  },
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 二、知识库、目录与重建索引（`assistant.py`）

## 查询知识库列表（`GET /api/ai/assistant/knowledge-bases`）

### 1. 接口描述
- **功能说明**：列出当前可见的全部 AI 知识库定义。
- **鉴权与权限**：需要 `ai.view` 权限。
- **限额与约束**：无分页参数；内部调用 `tenant_id=None`（兼容旧版全局/默认租户查询）。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/assistant/knowledge-bases`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：`object[]`，数组项字段如下：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 知识库 ID |
| `name` | `string` | 知识库名称 |
| `description` | `string \| null` | 描述信息 |
| `enabled` | `boolean` | 是否启用 |
| `created_by` | `string \| null` | 创建者用户名 |
| `tenant_id` | `string \| null` | 所属租户 ID |
| `acl` | `object` | 访问控制配置 |
| `created_at` | `string` | 创建时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/assistant/knowledge-bases" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/assistant/knowledge-bases")
print(resp)
```
- **成功响应示例**：
```json
[
  {
    "id": "kb_default",
    "name": "Default KB",
    "description": "默认运维知识库",
    "enabled": true,
    "created_by": "admin",
    "tenant_id": "tenant-default",
    "acl": {},
    "created_at": "2026-12-01T00:00:00Z"
  }
]
```
- **失败响应示例（401）**：
```json
{
  "success": false,
  "error": {
    "code": "AUTHENTICATION_REQUIRED",
    "message": "Authentication required",
    "request_id": "req_01j9ai019"
  },
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建知识库（`POST /api/ai/assistant/knowledge-bases`）

### 1. 接口描述
- **功能说明**：新建一个 AI 知识库，写入时按当前用户租户策略绑定 `tenant_id`。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：请求体禁用未知字段（`extra="forbid"`，自动去除首尾空白）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/knowledge-bases`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 否 | `string` | 知识库名称，默认 `Default KB`，长度 `1..256` |
| `description` | Body | 否 | `string \| null` | 知识库描述，最长 `4000` 字符 |
| `acl` | Body | 否 | `object` | 访问控制策略对象，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新知识库 ID |
| `name` | `string` | 知识库名称 |
| `description` | `string \| null` | 知识库描述 |
| `tenant_id` | `string` | 所属租户 ID |
| `acl` | `object` | 访问控制配置 |
| `created_at` | `string` | 创建时间（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/knowledge-bases" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "name": "H3C 官方文档库", "description": "网络设备排查手册" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/knowledge-bases",
    json_body={"name": "H3C 官方文档库", "description": "网络设备排查手册"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "kb_01j9ai020",
  "name": "H3C 官方文档库",
  "description": "网络设备排查手册",
  "tenant_id": "tenant-default",
  "acl": {},
  "created_at": "2026-12-29T06:10:00Z"
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "PERMISSION_DENIED",
    "message": "AI permission denied. Required permission: 'ai.knowledge.manage' (role 'Operator')",
    "request_id": "req_01j9ai021"
  },
  "detail": "AI permission denied. Required permission: 'ai.knowledge.manage' (role 'Operator')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询知识库统计（`GET /api/ai/assistant/knowledge-stats`）

### 1. 接口描述
- **功能说明**：统计当前启用（`status='active'`）的知识文档总数、分块总数、厂商数及就绪索引数。
- **鉴权与权限**：需要 `ai.view` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/assistant/knowledge-stats`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `total_documents` | `integer` | 启用状态文档总数 |
| `total_chunks` | `integer` | 关联分块总数 |
| `total_vendors` | `integer` | 覆盖的非 `all` 厂商去重数量 |
| `ready_indexes` | `integer` | 就绪索引数（等于 `total_documents`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/assistant/knowledge-stats" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/assistant/knowledge-stats")
print(resp)
```
- **成功响应示例**：
```json
{
  "total_documents": 42,
  "total_chunks": 1860,
  "total_vendors": 5,
  "ready_indexes": 42
}
```
- **失败响应示例（401）**：
```json
{
  "success": false,
  "error": {
    "code": "AUTHENTICATION_REQUIRED",
    "message": "Authentication required",
    "request_id": "req_01j9ai022"
  },
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询资产厂商与平台选项（`GET /api/ai/assistant/knowledge-options`）

### 1. 接口描述
- **功能说明**：从 `physical_assets`（`asset_type='network_device'`）聚合可用厂商与平台下拉选项及设备计数，供知识导入与筛选使用。
- **鉴权与权限**：需要 `ai.view` 权限。
- **限额与约束**：仅返回 `vendor` 和 `platform` 均非空的网络设备资产聚合结果。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/assistant/knowledge-options`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `source` | `string` | 固定值 `physical_assets` |
| `asset_count` | `integer` | 参与聚合的网络设备资产总数 |
| `vendors` | `object[]` | 厂商选项列表；每项含 `value`（`string`）、`label`（`string`）、`platforms`（`object[]`，含 `value`、`label`、`asset_count`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/assistant/knowledge-options" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/assistant/knowledge-options")
print(resp)
```
- **成功响应示例**：
```json
{
  "source": "physical_assets",
  "asset_count": 28,
  "vendors": [
    {
      "value": "h3c",
      "label": "h3c",
      "platforms": [{ "value": "h3c_comware", "label": "h3c_comware", "asset_count": 28 }]
    }
  ]
}
```
- **失败响应示例（401）**：
```json
{
  "success": false,
  "error": {
    "code": "AUTHENTICATION_REQUIRED",
    "message": "Authentication required",
    "request_id": "req_01j9ai023"
  },
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 启动知识库重建索引任务（`POST /api/ai/assistant/knowledge-reindex`）

### 1. 接口描述
- **功能说明**：创建知识文档重建索引（reindex）任务，支持按厂商、目录或单个文档限定范围，以及干跑预检与异步执行。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：请求体可省略（全部使用默认值），禁用未知字段；`batch_size` 范围 `1..1000`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/knowledge-reindex`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `vendor` | Body | 否 | `string \| null` | 按厂商限定范围，最长 `128` 字符 |
| `directory_path` | Body | 否 | `string \| null` | 按目录路径限定范围，最长 `500` 字符 |
| `document_id` | Body | 否 | `string \| null` | 指定单个文档 ID，最长 `256` 字符 |
| `dry_run` | Body | 否 | `boolean` | 是否仅预检不写入，默认 `false` |
| `run_async` | Body | 否 | `boolean` | 是否异步后台执行，默认 `true` |
| `batch_size` | Body | 否 | `integer` | 批处理大小，默认 `250`，范围 `1..1000` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：返回新建任务状态对象，核心字段如下：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 重建任务 ID |
| `status` | `string` | 任务状态（初始如 `queued`） |
| `total` | `integer` | 待处理文档总数 |
| `batch_size` | `integer` | 实际批处理大小 |
| `operation` | `string` | 操作类型（如 `reindex`） |
| `action_id` | `string \| null` | 关联动作 ID（如存在） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/knowledge-reindex" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "vendor": "h3c", "dry_run": false, "run_async": true, "batch_size": 250 }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/knowledge-reindex",
    json_body={"vendor": "h3c", "dry_run": False, "run_async": True, "batch_size": 250},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "job_reindex_001",
  "status": "queued",
  "total": 12,
  "batch_size": 250,
  "operation": "reindex",
  "action_id": null
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "PERMISSION_DENIED",
    "message": "AI permission denied. Required permission: 'ai.knowledge.manage' (role 'Operator')",
    "request_id": "req_01j9ai024"
  },
  "detail": "AI permission denied. Required permission: 'ai.knowledge.manage' (role 'Operator')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询重建索引任务状态（`GET /api/ai/assistant/knowledge-reindex/{job_id}`）

### 1. 接口描述
- **功能说明**：按任务 ID 查询知识重建索引任务的当前执行进度与状态详情。
- **鉴权与权限**：需要 `ai.view` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/assistant/knowledge-reindex/{job_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 重建索引任务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：返回 `knowledge_reindex_service.get_status(job_id)` 对应的任务状态字典对象（`object`），含 `id`、`status`、`total`、`batch_size`、`operation` 等进度与失败信息。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/assistant/knowledge-reindex/job_reindex_001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/assistant/knowledge-reindex/job_reindex_001")
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "job_reindex_001",
  "status": "completed",
  "total": 12,
  "batch_size": 250,
  "operation": "reindex"
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "reindex job not found",
    "request_id": "req_01j9ai025"
  },
  "detail": "reindex job not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 指定的任务 ID 不存在（`reindex job not found`） |

---

## 重试重建索引任务（`POST /api/ai/assistant/knowledge-reindex/{job_id}/retry`）

### 1. 接口描述
- **功能说明**：对已存在的知识重建索引任务发起异步重试（内部固定 `run_async=True`）。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：仅当原 `job_id` 存在时可重试。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/knowledge-reindex/{job_id}/retry`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `job_id` | Path | 是 | `string` | 原重建索引任务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：返回新创建的异步重建任务状态对象（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/knowledge-reindex/job_reindex_001/retry" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/ai/assistant/knowledge-reindex/job_reindex_001/retry")
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "job_reindex_002",
  "status": "queued",
  "total": 3,
  "batch_size": 250,
  "operation": "reindex"
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "reindex job not found",
    "request_id": "req_01j9ai026"
  },
  "detail": "reindex job not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 指定的任务 ID 不存在（`reindex job not found`） |

---

## 查询知识目录树（`GET /api/ai/assistant/knowledge-directories`）

### 1. 接口描述
- **功能说明**：获取默认知识库下的完整知识目录树形结构（不存在默认知识库时会自动初始化）。
- **鉴权与权限**：需要 `ai.view` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/assistant/knowledge-directories`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 根目录节点列表（含递归子节点） |
| `total` | `integer` | 目录节点总数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/assistant/knowledge-directories" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/assistant/knowledge-directories")
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    { "id": "dir_001", "name": "厂商手册", "path": "厂商手册", "children": [] }
  ],
  "total": 1
}
```
- **失败响应示例（401）**：
```json
{
  "success": false,
  "error": {
    "code": "AUTHENTICATION_REQUIRED",
    "message": "Authentication required",
    "request_id": "req_01j9ai027"
  },
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 创建知识目录（`POST /api/ai/assistant/knowledge-directories`）

### 1. 接口描述
- **功能说明**：在默认知识库下创建新目录，可选挂在已有父目录 `parent_id` 下。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：同级目录禁止重名；请求体禁用未知字段。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/knowledge-directories`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 是 | `string` | 目录名称（长度 `1..256`） |
| `parent_id` | Body | 否 | `string \| null` | 父目录 ID，最长 `256` 字符；为空时创建根目录 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：返回新建的目录节点对象（`object`，含 `id`、`name`、`path`、`parent_id`、`depth` 等字段）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/knowledge-directories" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "name": "H3C", "parent_id": "dir_001" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/knowledge-directories",
    json_body={"name": "H3C", "parent_id": "dir_001"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "dir_002",
  "name": "H3C",
  "parent_id": "dir_001",
  "path": "厂商手册/H3C"
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "KNOWLEDGE_DIRECTORY_INVALID",
    "message": "Knowledge directory name or parent is invalid",
    "request_id": "req_01j9ai028"
  },
  "detail": "Knowledge directory name or parent is invalid"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `KNOWLEDGE_DIRECTORY_INVALID` | 目录名称非法、父目录不存在或同级目录重名 |

---

## 重命名知识目录（`PATCH /api/ai/assistant/knowledge-directories/{directory_id}`）

### 1. 接口描述
- **功能说明**：重命名指定知识目录，并级联更新其所有子目录路径及关联文档的 `knowledge_directory_path` 元数据。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：同级目录禁止重名；请求体禁用未知字段。

### 2. 请求说明
- **HTTP 方法与路径**：`PATCH /api/ai/assistant/knowledge-directories/{directory_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `directory_id` | Path | 是 | `string` | 目标目录 ID |
| `name` | Body | 是 | `string` | 新目录名称（长度 `1..256`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：返回更新后的目录节点对象（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PATCH "https://<nexora-host>/api/ai/assistant/knowledge-directories/dir_002" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "name": "H3C-Comware" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.patch("/api/ai/assistant/knowledge-directories/dir_002", json_body={"name": "H3C-Comware"})
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "dir_002",
  "name": "H3C-Comware",
  "parent_id": "dir_001",
  "path": "厂商手册/H3C-Comware"
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "KNOWLEDGE_DIRECTORY_INVALID",
    "message": "Knowledge directory name or scope is invalid",
    "request_id": "req_01j9ai029"
  },
  "detail": "Knowledge directory name or scope is invalid"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `KNOWLEDGE_DIRECTORY_INVALID` | 目录不存在、同级重名或路径冲突 |

---

## 删除知识目录（`DELETE /api/ai/assistant/knowledge-directories/{directory_id}`）

### 1. 接口描述
- **功能说明**：删除指定非系统内置知识目录及其全部子目录。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：系统内置目录（`is_system=true`）不可删除。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ai/assistant/knowledge-directories/{directory_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `directory_id` | Path | 是 | `string` | 目标目录 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `deleted_count` | `integer` | 实际删除的目录数量（含子目录） |
| `directory_id` | `string` | 被删除的目标目录 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/ai/assistant/knowledge-directories/dir_002" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/ai/assistant/knowledge-directories/dir_002")
print(resp)
```
- **成功响应示例**：
```json
{
  "deleted_count": 1,
  "directory_id": "dir_002"
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "KNOWLEDGE_DIRECTORY_NOT_FOUND",
    "message": "Knowledge directory was not found",
    "request_id": "req_01j9ai030"
  },
  "detail": "Knowledge directory was not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `KNOWLEDGE_DIRECTORY_NOT_FOUND` | 目录不存在或属于不可删除的系统内置目录 |

---

## 三、知识文档治理、导入导出与操作（`assistant.py`）

## 查询知识文档列表（`GET /api/ai/assistant/documents`）

### 1. 接口描述
- **功能说明**：按多维语义与治理筛选条件分页查询知识文档摘要列表（不返回文档正文与分块内容），并附加标准 `meta.pagination` 与 `meta.filters` 元数据。
- **鉴权与权限**：需要 `ai.view` 权限。自动注入当前用户的 `acl_user_id`、`acl_roles` 与 `acl_site_ids` 执行文档级 ACL 过滤。
- **限额与约束**：`page_size` 范围 `1..100`，默认 `20`。`sort_by` 仅允许 `created_at`、`name`、`vendor`、`platform`、`status`、`chunk_count`（其他值归一化为 `created_at`）。列表项严格投影自 `DOCUMENT_SUMMARY_FIELDS`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/assistant/documents`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_type` | Query | 否 | `string \| null` | 文档来源类型，最长 `64` 字符 |
| `search` | Query | 否 | `string` | 关键词搜索，默认 `""`，最长 `200` 字符 |
| `directory_path` | Query | 否 | `string \| null` | 目录路径筛选，最长 `500` 字符 |
| `knowledge_scope` | Query | 否 | `string \| null` | 知识域（如 `official` / `enterprise`），最长 `32` 字符 |
| `vendor` | Query | 否 | `string` | 厂商筛选，默认 `""`，最长 `128` 字符 |
| `product_family` | Query | 否 | `string` | 产品族，默认 `""`，最长 `256` 字符 |
| `product_series` | Query | 否 | `string` | 产品系列，默认 `""`，最长 `256` 字符 |
| `product_model` | Query | 否 | `string` | 产品型号，默认 `""`，最长 `256` 字符 |
| `os_family` | Query | 否 | `string` | 操作系统家族，默认 `""`，最长 `128` 字符 |
| `os_generation` | Query | 否 | `string` | 操作系统代次，默认 `""`，最长 `128` 字符 |
| `software_train` | Query | 否 | `string` | 软件分支，默认 `""`，最长 `128` 字符 |
| `software_release` | Query | 否 | `string` | 软件版本，默认 `""`，最长 `128` 字符 |
| `cli_platform` | Query | 否 | `string` | CLI 平台，默认 `""`，最长 `128` 字符 |
| `document_category` | Query | 否 | `string` | 文档分类，默认 `""`，最长 `128` 字符 |
| `feature_domain` | Query | 否 | `string` | 特性域，默认 `""`，最长 `128` 字符 |
| `status` | Query | 否 | `string` | 状态筛选，默认 `active`，最长 `32` 字符 |
| `source_trust_level` | Query | 否 | `string` | 来源可信等级，默认 `""`，最长 `32` 字符 |
| `metadata_governance_status` | Query | 否 | `string` | 元数据治理状态，默认 `""`，最长 `32` 字符 |
| `page` | Query | 否 | `integer` | 页码，默认 `1`，`>= 1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20`，范围 `1..100` |
| `sort_by` | Query | 否 | `string` | 排序字段，默认 `created_at`，最长 `64` 字符 |
| `sort_order` | Query | 否 | `string` | 排序方向，默认 `desc`，忽略大小写匹配 `asc` / `desc` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 摘要列表（仅包含 `DOCUMENT_SUMMARY_FIELDS` 投影字段：`id`、`knowledge_base_id`、`name`、`source`、`vendor`、`platform`、`cli_platform`、`document_id`、`document_category`、`product_family`、`product_series`、`product_model`、`os_family`、`os_generation`、`software_train`、`software_release`、`feature_domain`、`feature`、`subfeature`、`risk_level`、`verification_level`、`rag_priority`、`metadata_parse_status`、`metadata_governance_status`、`metadata_governance_reason`、`exclude_from_rag`、`status`、`knowledge_source_type`、`tenant_id`、`acl`、`source_trust_level`、`created_at`、`chunk_count`） |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `total` | `integer` | 总文档数 |
| `total_pages` | `integer` | 总页数 |
| `meta` | `object` | 附加元数据，含 `pagination`（`page`、`page_size`、`total`、`total_pages`、`sort_by`、`sort_order`）与 `filters`（非空筛选条件） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/assistant/documents?vendor=h3c&page=1&page_size=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/ai/assistant/documents",
    params={"vendor": "h3c", "page": "1", "page_size": "20"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "doc_001",
      "knowledge_base_id": "kb_default",
      "name": "H3C S6850 运维手册",
      "vendor": "h3c",
      "status": "active",
      "chunk_count": 42
    }
  ],
  "page": 1,
  "page_size": 20,
  "total": 1,
  "total_pages": 1,
  "meta": {
    "pagination": { "page": 1, "page_size": 20, "total": 1, "total_pages": 1, "sort_by": "created_at", "sort_order": "desc" },
    "filters": { "vendor": "h3c", "status": "active" }
  }
}
```
- **失败响应示例（401）**：
```json
{
  "success": false,
  "error": {
    "code": "AUTHENTICATION_REQUIRED",
    "message": "Authentication required",
    "request_id": "req_01j9ai031"
  },
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 导出知识文档压缩包（`GET /api/ai/assistant/knowledge-export`）

### 1. 接口描述
- **功能说明**：按与文档列表相同的筛选条件与 ACL 规则，将源 Markdown 与规范化元数据打包为可移植 ZIP 导出（`schema_version: knowledge-export-v1`），**不包含**向量 Embedding、ACL、租户 ID 或敏感凭据。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：单次最多导出 `MAX_DOCUMENTS=500` 篇文档、总内容上限 `MAX_CONTENT_BYTES=50 MiB`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/assistant/knowledge-export`
- **请求头**：无特有请求头。

### 3. 输入参数
与 `GET /api/ai/assistant/documents` 的筛选参数组完全一致（不含 `page`、`page_size`、`sort_by`、`sort_order`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_type` | Query | 否 | `string \| null` | 文档来源类型，最长 `64` 字符 |
| `search` | Query | 否 | `string` | 关键词搜索，默认 `""`，最长 `200` 字符 |
| `directory_path` | Query | 否 | `string \| null` | 目录路径，最长 `500` 字符 |
| `knowledge_scope` | Query | 否 | `string \| null` | 知识域，最长 `32` 字符 |
| `vendor` | Query | 否 | `string` | 厂商，默认 `""`，最长 `128` 字符 |
| `product_family` | Query | 否 | `string` | 产品族，默认 `""`，最长 `256` 字符 |
| `product_series` | Query | 否 | `string` | 产品系列，默认 `""`，最长 `256` 字符 |
| `product_model` | Query | 否 | `string` | 产品型号，默认 `""`，最长 `256` 字符 |
| `os_family` | Query | 否 | `string` | 操作系统家族，默认 `""`，最长 `128` 字符 |
| `os_generation` | Query | 否 | `string` | 操作系统代次，默认 `""`，最长 `128` 字符 |
| `software_train` | Query | 否 | `string` | 软件分支，默认 `""`，最长 `128` 字符 |
| `software_release` | Query | 否 | `string` | 软件版本，默认 `""`，最长 `128` 字符 |
| `cli_platform` | Query | 否 | `string` | CLI 平台，默认 `""`，最长 `128` 字符 |
| `document_category` | Query | 否 | `string` | 文档分类，默认 `""`，最长 `128` 字符 |
| `feature_domain` | Query | 否 | `string` | 特性域，默认 `""`，最长 `128` 字符 |
| `status` | Query | 否 | `string` | 状态筛选，默认 `active`，最长 `32` 字符 |
| `source_trust_level` | Query | 否 | `string` | 来源可信等级，默认 `""`，最长 `32` 字符 |
| `metadata_governance_status` | Query | 否 | `string` | 元数据治理状态，默认 `""`，最长 `32` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：
  - `Content-Type: application/zip`
  - `Content-Disposition: attachment; filename="<bundle_filename>"`
  - `Content-Length: <bytes>`
  - `X-Knowledge-Export-Documents: <document_count>`
  - `X-Knowledge-Export-Content-Bytes: <content_bytes>`
  - `X-Knowledge-Export-Embeddings: false`
- **响应体**：二进制 ZIP 文件流。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -o knowledge-export.zip \
  "https://<nexora-host>/api/ai/assistant/knowledge-export?vendor=h3c" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/assistant/knowledge-export", params={"vendor": "h3c"})
print(resp)
```
- **成功响应示例**：返回 HTTP `200 OK` 与 `application/zip` 二进制流，响应头含 `X-Knowledge-Export-Embeddings: false`。
- **失败响应示例（413）**：
```json
{
  "success": false,
  "error": {
    "code": "KNOWLEDGE_EXPORT_LIMIT_EXCEEDED",
    "message": "导出文档数为 620，超过单次上限 500；请缩小厂商、目录或搜索筛选范围",
    "request_id": "req_01j9ai032"
  },
  "detail": "导出文档数为 620，超过单次上限 500；请缩小厂商、目录或搜索筛选范围"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `KNOWLEDGE_EXPORT_FAILED` | 不支持的 `knowledge_scope` 或 `status` 等导出参数错误 |
| `413` | `KNOWLEDGE_EXPORT_LIMIT_EXCEEDED` | 导出文档数超过 `500` 或总内容超过 `50 MiB` |

---

## 查询知识文档分面统计（`GET /api/ai/assistant/documents/facets`）

### 1. 接口描述
- **功能说明**：返回当前 ACL 范围内知识文档的厂商（`vendors`）、产品族（`families`）、产品系列（`series`）分面聚合计数及未知数量。
- **鉴权与权限**：需要 `ai.view` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/assistant/documents/facets`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `source_type` | Query | 否 | `string \| null` | 文档来源类型，最长 `64` 字符 |
| `directory_path` | Query | 否 | `string \| null` | 目录路径，最长 `500` 字符 |
| `knowledge_scope` | Query | 否 | `string \| null` | 知识域，最长 `32` 字符 |
| `status` | Query | 否 | `string` | 状态筛选，默认 `active`，最长 `32` 字符 |
| `vendor` | Query | 否 | `string \| null` | 厂商，最长 `128` 字符 |
| `product_family` | Query | 否 | `string \| null` | 产品族，最长 `128` 字符 |
| `product_series` | Query | 否 | `string \| null` | 产品系列，最长 `128` 字符 |
| `metadata_governance_status` | Query | 否 | `string` | 元数据治理状态，默认 `""`，最长 `32` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `vendors` | `object[]` | 厂商分面统计列表 |
| `families` | `object[]` | 产品族分面统计列表 |
| `series` | `object[]` | 产品系列分面统计列表 |
| `unknown_count` | `integer` | 缺失分类维度的文档计数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/assistant/documents/facets?vendor=h3c" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/assistant/documents/facets", params={"vendor": "h3c"})
print(resp)
```
- **成功响应示例**：
```json
{
  "vendors": [{ "value": "h3c", "count": 12 }],
  "families": [{ "value": "campus_switch", "count": 8 }],
  "series": [{ "value": "S6850", "count": 5 }],
  "unknown_count": 0
}
```
- **失败响应示例（401）**：
```json
{
  "success": false,
  "error": {
    "code": "AUTHENTICATION_REQUIRED",
    "message": "Authentication required",
    "request_id": "req_01j9ai033"
  },
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 新增并分块入库知识文档（`POST /api/ai/assistant/documents`）

### 1. 接口描述
- **功能说明**：向默认知识库（不存在时自动创建 `Default KB`）导入一篇文档，自动执行解析、v2 分块、元数据与向量索引入库。支持可选的元数据预览确认令牌校验边界。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：请求体禁用未知字段（`extra="forbid"`）。`content` 上限 `20,000,000` 字符；`chunk_size` 范围 `128..4096`（默认 `800`）。当传入 `metadata_confirmation_token` 或 `metadata_confirmed=true` 时，强制校验预览令牌有效期（15 分钟）、用户/租户归属及内容摘要一致性。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/documents`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 否 | `string` | 文档名称，默认 `Untitled Document`，长度 `1..512` |
| `content` | Body | 是 | `string` | 文档正文内容，长度 `1..20000000` |
| `vendor` | Body | 否 | `string` | 厂商标识，默认 `all`，最长 `128` 字符 |
| `platform` | Body | 否 | `string \| null` | 平台标识，最长 `128` 字符 |
| `knowledge_source_type` | Body | 否 | `string` | 知识来源类型，默认 `user_document`，最长 `64` 字符 |
| `source_trust_level` | Body | 否 | `string` | 来源可信等级，默认 `internal`，最长 `32` 字符 |
| `chunk_size` | Body | 否 | `integer` | 分块目标大小，默认 `800`，范围 `128..4096` |
| `acl` | Body | 否 | `object` | 文档级访问控制配置，默认 `{}` |
| `metadata` | Body | 否 | `object` | 扩展元数据，默认 `{}` |
| `metadata_confirmation_token` | Body | 否 | `string \| null` | 由 `/documents/metadata-preview` 签发的短期 HMAC 确认令牌，最长 `8192` 字符 |
| `metadata_confirmed` | Body | 否 | `boolean` | 显式确认标志，默认 `false` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `document_id` | `string` | 新入库文档 ID |
| `name` | `string` | 文档名称 |
| `chunk_count` | `integer` | 生成的分块数量 |
| `knowledge_source_type` | `string` | 知识来源类型 |
| `tenant_id` | `string` | 所属租户 ID |
| `source_trust_level` | `string` | 来源可信等级 |
| `chunking_version` | `string` | 分块版本（固定 `v2`） |
| `content_hash` | `string` | 内容哈希摘要 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/documents" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "BGP 故障排查 SOP",
    "content": "# BGP 邻居震荡\n1. 检查物理链路错包与光功率。",
    "vendor": "h3c",
    "platform": "h3c_comware",
    "chunk_size": 800
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/documents",
    json_body={
        "name": "BGP 故障排查 SOP",
        "content": "# BGP 邻居震荡\n1. 检查物理链路错包与光功率。",
        "vendor": "h3c",
        "platform": "h3c_comware",
        "chunk_size": 800,
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "document_id": "doc_01j9ai034",
  "name": "BGP 故障排查 SOP",
  "chunk_count": 1,
  "knowledge_source_type": "user_document",
  "tenant_id": "tenant-default",
  "source_trust_level": "internal",
  "chunking_version": "v2",
  "content_hash": "a1b2c3d4e5f6"
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "METADATA_CONFIRMATION_STALE",
    "message": "The document or metadata changed after preview; request a new preview",
    "request_id": "req_01j9ai035"
  },
  "detail": "The document or metadata changed after preview; request a new preview"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `METADATA_CONFIRMATION_REQUIRED` | 开启确认边界但未提供确认或令牌无效 |
| `403` | `METADATA_CONFIRMATION_SCOPE_MISMATCH` | 确认令牌归属其他用户或租户 |
| `409` | `METADATA_CONFIRMATION_EXPIRED` | 确认令牌已过期（超过 15 分钟），需重新预览 |
| `409` | `METADATA_CONFIRMATION_STALE` | 预览后文档正文或元数据发生变化 |

---

## 原子导入知识库导出包（`POST /api/ai/assistant/documents/import-bundle`）

### 1. 接口描述
- **功能说明**：上传由知识库导出接口生成的 ZIP 包，在单个数据库事务内执行完整性校验、源文档解析、重新分块与向量化并原子提交；失败时全量回滚。官方声明会被降级为 `user_document`。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：上传 ZIP 文件大小上限 `64 MiB`。校验 Manifest、Schema 版本、条目数、解压上限、哈希、编码、特殊文件及禁止携带 Embedding。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/documents/import-bundle`
- **请求头**：`Content-Type: multipart/form-data`（外加公共 `Authorization: Bearer <jwt_token>`）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `file` | Form（File） | 是 | `string` | 知识库导出 ZIP 包二进制文件，上限 `64 MiB` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定值 `true` |
| `data` | `object` | 导入结果：`success`（`boolean`）、`schema_version`（`string`）、`document_count`（`integer`）、`documents`（`object[]`）、`atomic`（`boolean`）、`official_claims`（`string`，固定 `downgraded_to_user_document`）、`reindex_required`（`boolean`）、`reconciliation`（`object`） |
| `message` | `string` | 固定提示 `知识库导出包已原子导入` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/documents/import-bundle" \
  -H "Authorization: Bearer <jwt_token>" \
  -F "file=@knowledge-export.zip"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
files = {
    "file": ("knowledge-export.zip", open("knowledge-export.zip", "rb")),
}
try:
    resp = client.post("/api/ai/assistant/documents/import-bundle", files=files)
finally:
    for _, fobj in files.values():
        fobj.close()
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "success": true,
    "schema_version": "knowledge-export-v1",
    "document_count": 3,
    "documents": [],
    "atomic": true,
    "official_claims": "downgraded_to_user_document",
    "reindex_required": false,
    "reconciliation": {}
  },
  "message": "知识库导出包已原子导入"
}
```
- **失败响应示例（413）**：
```json
{
  "success": false,
  "error": {
    "code": "KNOWLEDGE_BUNDLE_TOO_LARGE",
    "message": "知识库导出包超过 64 MB 限制",
    "request_id": "req_01j9ai036"
  },
  "detail": "知识库导出包超过 64 MB 限制"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `413` | `KNOWLEDGE_BUNDLE_TOO_LARGE` | 上传 ZIP 包超过 `64 MiB` |
| `400` / `413` / `422` | `KNOWLEDGE_BUNDLE_*` | 导出包校验失败（如 `KNOWLEDGE_BUNDLE_INVALID`、`KNOWLEDGE_BUNDLE_MANIFEST_MISSING`、`KNOWLEDGE_BUNDLE_SCHEMA_UNSUPPORTED`、`KNOWLEDGE_BUNDLE_HASH_MISMATCH`、`KNOWLEDGE_BUNDLE_EMBEDDING_POLICY`、`KNOWLEDGE_BUNDLE_ENTRY_LIMIT`、`KNOWLEDGE_BUNDLE_UNCOMPRESSED_LIMIT` 等） |
| `500` | `KNOWLEDGE_BUNDLE_IMPORT_FAILED` | 导入过程发生异常，已回滚全部变更 |

---

## 预览知识文档元数据并签发确认令牌（`POST /api/ai/assistant/documents/metadata-preview`）

### 1. 接口描述
- **功能说明**：对即将导入的知识文档执行服务端元数据解析、规范化与告警检测，签发有效期 `15 分钟`、绑定当前用户/租户及输入内容摘要的 HMAC 确认令牌，用于后续 `POST /api/ai/assistant/documents` 确认入库。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：请求体禁用未知字段；令牌与日志中绝不写入原始文档正文。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/documents/metadata-preview`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `name` | Body | 否 | `string` | 文档名称，默认 `Untitled Document`，长度 `1..512` |
| `content` | Body | 是 | `string` | 文档正文，长度 `1..20000000` |
| `vendor` | Body | 否 | `string` | 厂商，默认 `all`，最长 `128` 字符 |
| `platform` | Body | 否 | `string \| null` | 平台，最长 `128` 字符 |
| `knowledge_source_type` | Body | 否 | `string` | 知识来源类型，默认 `user_document`，最长 `64` 字符 |
| `source_trust_level` | Body | 否 | `string` | 来源可信等级，默认 `internal`，最长 `32` 字符 |
| `chunk_size` | Body | 否 | `integer` | 分块大小，默认 `800`，范围 `128..4096` |
| `metadata` | Body | 否 | `object` | 扩展元数据，默认 `{}` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定值 `true` |
| `data` | `object` | 预览结果，含 `preview_id`（`string`）、`confirmation_token`（`string`）、`expires_at`（`integer`，Unix 秒）、`metadata_parse_status`（`string`）、`normalized`（`object`）、`warnings`（`string[]`）、`requires_confirmation`（`boolean`） |
| `message` | `string` | 固定值 `Metadata preview ready for confirmation` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/documents/metadata-preview" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "name": "BGP 故障排查 SOP",
    "content": "# BGP 排查\n检查 neighbor 状态。",
    "vendor": "h3c"
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/documents/metadata-preview",
    json_body={
        "name": "BGP 故障排查 SOP",
        "content": "# BGP 排查\n检查 neighbor 状态。",
        "vendor": "h3c",
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "preview_id": "mdp_0123456789abcdef",
    "confirmation_token": "<preview_token>",
    "expires_at": 1798525500,
    "metadata_parse_status": "parsed",
    "normalized": { "vendor": "h3c" },
    "warnings": [],
    "requires_confirmation": true
  },
  "message": "Metadata preview ready for confirmation"
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "PERMISSION_DENIED",
    "message": "AI permission denied. Required permission: 'ai.knowledge.manage' (role 'Operator')",
    "request_id": "req_01j9ai037"
  },
  "detail": "AI permission denied. Required permission: 'ai.knowledge.manage' (role 'Operator')"
}
```

### 6. 业务错误码
无特有固定错误码；若元数据解析或校验触发 `MetadataConfirmationError`，按服务层返回对应 `code` 与 `status_code`。公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 清理示例知识文档（`POST /api/ai/assistant/clear-sample-knowledge`）

### 1. 接口描述
- **功能说明**：批量清理内置示例知识文档并返回删除计数。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：无请求体。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/clear-sample-knowledge`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `deleted_count` | `integer` | 已删除的示例文档数量 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/clear-sample-knowledge" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/ai/assistant/clear-sample-knowledge")
print(resp)
```
- **成功响应示例**：
```json
{
  "deleted_count": 5
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "PERMISSION_DENIED",
    "message": "AI permission denied. Required permission: 'ai.knowledge.manage' (role 'Viewer')",
    "request_id": "req_01j9ai038"
  },
  "detail": "AI permission denied. Required permission: 'ai.knowledge.manage' (role 'Viewer')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询知识文档详情（`GET /api/ai/assistant/documents/{doc_id}`）

### 1. 接口描述
- **功能说明**：获取指定知识文档的完整详情，包括原文、规范化正文、元数据、版本信息、来源历史及分块列表。
- **鉴权与权限**：需要 `ai.view` 权限。强制校验文档级 ACL；无权查看时与不存在统一返回 `404`。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/assistant/documents/{doc_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `doc_id` | Path | 是 | `string` | 知识文档 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 文档记录 ID |
| `knowledge_base_id` | `string` | 所属知识库 ID |
| `name` | `string` | 文档名称 |
| `source` | `string \| null` | 来源标识 |
| `vendor` | `string` | 厂商 |
| `platform` | `string \| null` | 平台 |
| `status` | `string` | 当前状态 |
| `created_at` | `string` | 创建时间 |
| `updated_at` | `string \| null` | 更新时间 |
| `knowledge_source_type` | `string` | 来源类型（默认 `user_document`） |
| `tenant_id` | `string` | 所属租户 ID |
| `acl` | `object` | 文档 ACL |
| `source_trust_level` | `string` | 来源可信等级 |
| `document_id` | `string \| null` | 业务文档标识 |
| `original_content` | `string` | 原始正文 |
| `normalized_content` | `string` | 规范化正文 |
| `metadata` | `object` | 安全过滤后的元数据 |
| `document_version` | `string \| null` | 文档版本号 |
| `index_version` | `string \| null` | 索引版本号 |
| `parser_version` | `string \| null` | 解析器版本号 |
| `metadata_parse_status` | `string \| null` | 元数据解析状态 |
| `metadata_governance_status` | `string` | 元数据治理状态 |
| `metadata_governance_reason` | `string` | 治理状态原因说明 |
| `raw_source` | `object` | 原始来源摘要（含 `source` 与 `references`） |
| `source_version_history` | `object[]` | 来源版本历史列表 |
| `chunk_count` | `integer` | 分块数量 |
| `chunks` | `object[]` | 分块详情列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/assistant/documents/doc_001" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/assistant/documents/doc_001")
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "doc_001",
  "knowledge_base_id": "kb_default",
  "name": "H3C S6850 运维手册",
  "vendor": "h3c",
  "status": "active",
  "original_content": "# 概述\n...",
  "normalized_content": "# 概述\n...",
  "chunk_count": 1,
  "chunks": []
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "文档不存在或无权查看",
    "request_id": "req_01j9ai039"
  },
  "detail": "文档不存在或无权查看"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 文档不存在或不在当前用户 ACL 范围内 |

---

## 预评估文档治理动作影响（`GET /api/ai/assistant/documents/{doc_id}/actions/impact`）

### 1. 接口描述
- **功能说明**：在执行删除、禁用、重解析、重分块或重建索引等操作前，预评估目标文档的关联影响面与恢复策略。
- **鉴权与权限**：需要 `ai.view` 权限。强制校验文档级 ACL。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/assistant/documents/{doc_id}/actions/impact`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `doc_id` | Path | 是 | `string` | 知识文档 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `document_id` | `string` | 文档 ID |
| `name` | `string` | 文档名称 |
| `current_status` | `string` | 当前文档状态 |
| `impact` | `object` | 影响范围统计 |
| `recovery` | `object` | 动作对应的可恢复性说明 |
| `safe_to_confirm` | `boolean` | 是否允许直接确认执行 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/assistant/documents/doc_001/actions/impact" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/assistant/documents/doc_001/actions/impact")
print(resp)
```
- **成功响应示例**：
```json
{
  "document_id": "doc_001",
  "name": "H3C S6850 运维手册",
  "current_status": "active",
  "impact": { "chunk_count": 42 },
  "recovery": {},
  "safe_to_confirm": true
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "KNOWLEDGE_DOCUMENT_NOT_FOUND",
    "message": "document was not found",
    "request_id": "req_01j9ai040"
  },
  "detail": "document was not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `KNOWLEDGE_DOCUMENT_NOT_FOUND` | 文档不存在或无权访问 |

---

## 执行文档删除动作（`POST /api/ai/assistant/documents/{doc_id}/actions/delete`）

### 1. 接口描述
- **功能说明**：对指定知识文档执行显式确认的删除动作，并记录操作者与原因审计信息。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：请求体禁用未知字段；必须传入 `confirm: true`，否则返回 `409 KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/documents/{doc_id}/actions/delete`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `doc_id` | Path | 是 | `string` | 目标知识文档 ID |
| `confirm` | Body | 否 | `boolean` | 显式确认标志，默认 `false`；必须传 `true` 方可执行 |
| `reason` | Body | 否 | `string` | 操作原因说明，默认 `""`，最长 `1024` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `action_id` | `string` | 动作审计 ID |
| `action` | `string` | 固定值 `delete` |
| `document_id` | `string` | 文档 ID |
| `status` | `string` | 执行状态（`succeeded`） |
| `impact` | `object` | 影响范围快照 |
| `recovery` | `object` | 恢复说明（含 `recovery` 子键） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/documents/doc_001/actions/delete" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "confirm": true, "reason": "文档已过期" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/documents/doc_001/actions/delete",
    json_body={"confirm": True, "reason": "文档已过期"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "action_id": "act_001",
  "action": "delete",
  "document_id": "doc_001",
  "status": "succeeded",
  "impact": { "chunk_count": 42 },
  "recovery": { "recovery": "soft_deleted" }
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED",
    "message": "explicit confirmation is required for this document action",
    "request_id": "req_01j9ai041"
  },
  "detail": "explicit confirmation is required for this document action"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `KNOWLEDGE_DOCUMENT_NOT_FOUND` | 文档不存在 |
| `409` | `KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED` | 未传入 `confirm: true` |
| `503` | `KNOWLEDGE_ACTION_JOB_CREATE_FAILED` | 动作队列化失败 |

---

## 执行文档禁用动作（`POST /api/ai/assistant/documents/{doc_id}/actions/disable`）

### 1. 接口描述
- **功能说明**：禁用指定知识文档，使其不再参与 RAG 检索召回。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：请求体禁用未知字段；必须传入 `confirm: true`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/documents/{doc_id}/actions/disable`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `doc_id` | Path | 是 | `string` | 目标知识文档 ID |
| `confirm` | Body | 否 | `boolean` | 显式确认标志，默认 `false`；必须传 `true` |
| `reason` | Body | 否 | `string` | 操作原因，默认 `""`，最长 `1024` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：含 `action_id`、`action`（`disable`）、`document_id`、`status`（`succeeded`）、`impact`、`recovery`（结构同 `actions/delete`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/documents/doc_001/actions/disable" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "confirm": true, "reason": "临时停用复核" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/documents/doc_001/actions/disable",
    json_body={"confirm": True, "reason": "临时停用复核"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "action_id": "act_002",
  "action": "disable",
  "document_id": "doc_001",
  "status": "succeeded",
  "impact": { "chunk_count": 42 },
  "recovery": { "recovery": "reversible" }
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED",
    "message": "explicit confirmation is required for this document action",
    "request_id": "req_01j9ai042"
  },
  "detail": "explicit confirmation is required for this document action"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `KNOWLEDGE_DOCUMENT_NOT_FOUND` | 文档不存在 |
| `409` | `KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED` | 未传入 `confirm: true` |

---

## 执行文档启用动作（`POST /api/ai/assistant/documents/{doc_id}/actions/enable`）

### 1. 接口描述
- **功能说明**：重新启用已禁用的知识文档，恢复其参与 RAG 检索。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：请求体禁用未知字段；必须传入 `confirm: true`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/documents/{doc_id}/actions/enable`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `doc_id` | Path | 是 | `string` | 目标知识文档 ID |
| `confirm` | Body | 否 | `boolean` | 显式确认标志，默认 `false`；必须传 `true` |
| `reason` | Body | 否 | `string` | 操作原因，默认 `""`，最长 `1024` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：含 `action_id`、`action`（`enable`）、`document_id`、`status`（`succeeded`）、`impact`、`recovery`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/documents/doc_001/actions/enable" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "confirm": true, "reason": "复核通过" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/documents/doc_001/actions/enable",
    json_body={"confirm": True, "reason": "复核通过"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "action_id": "act_003",
  "action": "enable",
  "document_id": "doc_001",
  "status": "succeeded",
  "impact": { "chunk_count": 42 },
  "recovery": { "recovery": "reversible" }
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "KNOWLEDGE_DOCUMENT_NOT_FOUND",
    "message": "document was not found",
    "request_id": "req_01j9ai043"
  },
  "detail": "document was not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `KNOWLEDGE_DOCUMENT_NOT_FOUND` | 文档不存在 |
| `409` | `KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED` | 未传入 `confirm: true` |

---

## 执行文档重解析动作（`POST /api/ai/assistant/documents/{doc_id}/actions/reparse`）

### 1. 接口描述
- **功能说明**：对指定知识文档发起重新解析（reparse）异步重建任务。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：请求体禁用未知字段；必须传入 `confirm: true`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/documents/{doc_id}/actions/reparse`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `doc_id` | Path | 是 | `string` | 目标知识文档 ID |
| `confirm` | Body | 否 | `boolean` | 显式确认标志，默认 `false`；必须传 `true` |
| `reason` | Body | 否 | `string` | 操作原因，默认 `""`，最长 `1024` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：含 `action_id`（`string`）、`action`（`reparse`）、`document_id`（`string`）、`status`（`queued`）、`job_id`（`string`）、`impact`（`object`）、`recovery`（`object`）、`job`（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/documents/doc_001/actions/reparse" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "confirm": true, "reason": "解析器升级" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/documents/doc_001/actions/reparse",
    json_body={"confirm": True, "reason": "解析器升级"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "action_id": "act_004",
  "action": "reparse",
  "document_id": "doc_001",
  "status": "queued",
  "job_id": "job_reparse_001",
  "impact": { "chunk_count": 42 },
  "recovery": { "recovery": "async_job" },
  "job": { "id": "job_reparse_001", "status": "queued" }
}
```
- **失败响应示例（503）**：
```json
{
  "success": false,
  "error": {
    "code": "KNOWLEDGE_ACTION_JOB_CREATE_FAILED",
    "message": "document action could not be queued",
    "request_id": "req_01j9ai044"
  },
  "detail": "document action could not be queued"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `KNOWLEDGE_DOCUMENT_NOT_FOUND` | 文档不存在 |
| `409` | `KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED` | 未传入 `confirm: true` |
| `503` | `KNOWLEDGE_ACTION_JOB_CREATE_FAILED` | 异步任务创建失败 |

---

## 执行文档重分块动作（`POST /api/ai/assistant/documents/{doc_id}/actions/rechunk`）

### 1. 接口描述
- **功能说明**：对指定知识文档发起重新分块（rechunk）异步任务。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：请求体禁用未知字段；必须传入 `confirm: true`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/documents/{doc_id}/actions/rechunk`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `doc_id` | Path | 是 | `string` | 目标知识文档 ID |
| `confirm` | Body | 否 | `boolean` | 显式确认标志，默认 `false`；必须传 `true` |
| `reason` | Body | 否 | `string` | 操作原因，默认 `""`，最长 `1024` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：含 `action_id`、`action`（`rechunk`）、`document_id`、`status`（`queued`）、`job_id`、`impact`、`recovery`、`job`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/documents/doc_001/actions/rechunk" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "confirm": true, "reason": "调整分块策略" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/documents/doc_001/actions/rechunk",
    json_body={"confirm": True, "reason": "调整分块策略"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "action_id": "act_005",
  "action": "rechunk",
  "document_id": "doc_001",
  "status": "queued",
  "job_id": "job_rechunk_001",
  "impact": { "chunk_count": 42 },
  "recovery": { "recovery": "async_job" },
  "job": { "id": "job_rechunk_001", "status": "queued" }
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED",
    "message": "explicit confirmation is required for this document action",
    "request_id": "req_01j9ai045"
  },
  "detail": "explicit confirmation is required for this document action"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `KNOWLEDGE_DOCUMENT_NOT_FOUND` | 文档不存在 |
| `409` | `KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED` | 未传入 `confirm: true` |
| `503` | `KNOWLEDGE_ACTION_JOB_CREATE_FAILED` | 异步任务创建失败 |

---

## 执行文档重建索引动作（`POST /api/ai/assistant/documents/{doc_id}/actions/reindex`）

### 1. 接口描述
- **功能说明**：对指定知识文档发起重新向量化与索引重建（reindex）异步任务。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：请求体禁用未知字段；必须传入 `confirm: true`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/documents/{doc_id}/actions/reindex`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `doc_id` | Path | 是 | `string` | 目标知识文档 ID |
| `confirm` | Body | 否 | `boolean` | 显式确认标志，默认 `false`；必须传 `true` |
| `reason` | Body | 否 | `string` | 操作原因，默认 `""`，最长 `1024` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：含 `action_id`、`action`（`reindex`）、`document_id`、`status`（`queued`）、`job_id`、`impact`、`recovery`、`job`。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/documents/doc_001/actions/reindex" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "confirm": true, "reason": "切换 Embedding 模型" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/documents/doc_001/actions/reindex",
    json_body={"confirm": True, "reason": "切换 Embedding 模型"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "action_id": "act_006",
  "action": "reindex",
  "document_id": "doc_001",
  "status": "queued",
  "job_id": "job_reindex_003",
  "impact": { "chunk_count": 42 },
  "recovery": { "recovery": "async_job" },
  "job": { "id": "job_reindex_003", "status": "queued" }
}
```
- **失败响应示例（503）**：
```json
{
  "success": false,
  "error": {
    "code": "KNOWLEDGE_ACTION_JOB_CREATE_FAILED",
    "message": "document action could not be queued",
    "request_id": "req_01j9ai046"
  },
  "detail": "document action could not be queued"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `KNOWLEDGE_DOCUMENT_NOT_FOUND` | 文档不存在 |
| `409` | `KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED` | 未传入 `confirm: true` |
| `503` | `KNOWLEDGE_ACTION_JOB_CREATE_FAILED` | 异步任务创建失败 |

---

## 删除知识文档（兼容入口）（`DELETE /api/ai/assistant/documents/{doc_id}`）

### 1. 接口描述
- **功能说明**：兼容旧客户端的文档删除接口；必须显式携带含 `confirm: true` 的请求体，否则拒绝并提示改用 `POST /documents/{id}/actions/delete`。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：请求体为空或 `confirm=false` 时统一返回 `409 KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED`。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ai/assistant/documents/{doc_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `doc_id` | Path | 是 | `string` | 目标知识文档 ID |
| `confirm` | Body | 否 | `boolean` | 显式确认标志；未传请求体或非 `true` 将返回 `409` |
| `reason` | Body | 否 | `string` | 删除原因说明，默认 `""`，最长 `1024` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：与 `POST /api/ai/assistant/documents/{doc_id}/actions/delete` 完全一致。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/ai/assistant/documents/doc_001" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "confirm": true, "reason": "移除重复文档" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete(
    "/api/ai/assistant/documents/doc_001",
    json_body={"confirm": True, "reason": "移除重复文档"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "action_id": "act_007",
  "action": "delete",
  "document_id": "doc_001",
  "status": "succeeded",
  "impact": { "chunk_count": 42 },
  "recovery": { "recovery": "soft_deleted" }
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED",
    "message": "use POST /documents/{id}/actions/delete with confirm=true",
    "request_id": "req_01j9ai047"
  },
  "detail": "use POST /documents/{id}/actions/delete with confirm=true"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `KNOWLEDGE_DOCUMENT_NOT_FOUND` | 文档不存在 |
| `409` | `KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED` | 缺失请求体或未传 `confirm: true` |

---

## 批量删除知识文档（`POST /api/ai/assistant/documents/batch-delete`）

### 1. 接口描述
- **功能说明**：显式确认后批量删除最多 `100` 篇知识文档。不存在的文档 ID 会被静默跳过，其余错误立即中断抛出。
- **鉴权与权限**：需要 `ai.knowledge.manage` 权限。
- **限额与约束**：请求体禁用未知字段；`doc_ids` 数量 `1..100`；必须传入 `confirm: true`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/documents/batch-delete`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `doc_ids` | Body | 是 | `string[]` | 待删除文档 ID 列表，长度 `1..100` |
| `confirm` | Body | 否 | `boolean` | 显式确认标志，默认 `false`；必须传 `true` |
| `reason` | Body | 否 | `string` | 批量删除原因，默认 `""`（空时记为 `confirmed batch delete`），最长 `1024` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `deleted_count` | `integer` | 实际成功删除的文档数 |
| `requested` | `integer` | 请求传入的 `doc_ids` 总数 |
| `actions` | `object[]` | 每篇成功删除文档对应的动作结果对象列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/documents/batch-delete" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "doc_ids": ["doc_001", "doc_002"], "confirm": true, "reason": "清理历史版本" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/documents/batch-delete",
    json_body={"doc_ids": ["doc_001", "doc_002"], "confirm": True, "reason": "清理历史版本"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "deleted_count": 2,
  "requested": 2,
  "actions": []
}
```
- **失败响应示例（409）**：
```json
{
  "success": false,
  "error": {
    "code": "KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED",
    "message": "explicit confirmation is required for batch deletion",
    "request_id": "req_01j9ai048"
  },
  "detail": "explicit confirmation is required for batch deletion"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `409` | `KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED` | 未传入 `confirm: true` |

---

## 四、Copilot 工具、MCP、附件解析与长期记忆（`assistant.py`）

## 查询 Copilot 可用工具列表（`GET /api/ai/assistant/tools`）

### 1. 接口描述
- **功能说明**：列出当前 Copilot 内置注册工具及对应 MCP 端点地址（对 `Viewer` 角色隐藏 `mcp_endpoint`）。
- **鉴权与权限**：需要 `ai.copilot.use` 权限（强制校验实时 `Authorization: Bearer <jwt_token>`）。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/assistant/tools`
- **请求头**：无特有请求头。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `tools` | `object[]` | 已注册的 Copilot 工具定义列表 |
| `mcp_endpoint` | `string \| null` | `Viewer` 角色返回 `null`，其他角色返回 `/api/ai/assistant/mcp` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/assistant/tools" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/assistant/tools")
print(resp)
```
- **成功响应示例**：
```json
{
  "tools": [
    { "name": "device_lookup", "description": "查询设备基础信息" }
  ],
  "mcp_endpoint": "/api/ai/assistant/mcp"
}
```
- **失败响应示例（401）**：
```json
{
  "success": false,
  "error": {
    "code": "AUTHENTICATION_REQUIRED",
    "message": "Authentication required",
    "request_id": "req_01j9ai049"
  },
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 调用内置 MCP JSON-RPC 接口（`POST /api/ai/assistant/mcp`）

### 1. 接口描述
- **功能说明**：暴露内置 MCP（Model Context Protocol）JSON-RPC 2.0 端点，支持 `initialize`、`tools/list`、`tools/call` 三个方法。
- **鉴权与权限**：需要 `ai.assistant` 权限。
- **限额与约束**：不支持的方法或未知工具以 HTTP `200 OK` 搭配标准 JSON-RPC error（`code: -32601`）返回。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/mcp`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `jsonrpc` | Body | 否 | `string` | 协议版本，默认 `2.0` |
| `id` | Body | 否 | `object \| string \| integer \| null` | JSON-RPC 请求 ID（原样回传） |
| `method` | Body | 是 | `string` | 调用方法（长度 `1..64`），支持 `initialize` / `tools/list` / `tools/call` |
| `params` | Body | 否 | `object` | 方法参数，默认 `{}`；调用 `tools/call` 时需传入 `name`（`string`）与可选 `arguments`（`object`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：标准 JSON-RPC 2.0 响应：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `jsonrpc` | `string` | 固定值 `2.0` |
| `id` | `object \| string \| integer \| null` | 对应请求 ID |
| `result` | `object \| null` | 成功时返回：`initialize` 含 `protocolVersion`（`2024-11-05`）、`serverInfo`、`capabilities`；`tools/list` 含 `tools`；`tools/call` 含 `content`（`object[]`）与 `isError: false` |
| `error` | `object \| null` | 失败时返回（如 `{ "code": -32601, "message": "..." }`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/mcp" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {} }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/mcp",
    json_body={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": { "tools": [] }
}
```
- **失败响应示例（JSON-RPC -32601）**：
```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "error": { "code": -32601, "message": "Unsupported MCP method: resources/list" }
}
```

### 6. 业务错误码
无 HTTP 业务错误码（方法不支持与未知工具通过 JSON-RPC `error.code = -32601` 返回）；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 解析并安检 Copilot 附件（`POST /api/ai/assistant/attachments/parse`）

### 1. 接口描述
- **功能说明**：在本地解析上传的附件文件（不产生外部网络调用），并执行安全预检：含私钥或高敏凭据直接拦截（`403`），其余可疑敏感内容自动脱敏（`decision: "MINIMIZE"`）。
- **鉴权与权限**：需要 `ai.copilot.use` 权限（强制校验实时 `Authorization: Bearer <jwt_token>`）。
- **限额与约束**：仅支持扩展名 `.docx`、`.xlsx`、`.pdf`、`.txt`、`.md`、`.csv`、`.log`、`.json`。文件大小上限 `MAX_ATTACHMENT_BYTES=10 MiB`，提取文本截断上限 `MAX_EXTRACTED_CHARS=24000` 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/attachments/parse`
- **请求头**：`Content-Type: multipart/form-data`（外加公共 `Authorization: Bearer <jwt_token>`）。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `file` | Form（File） | 是 | `string` | 待解析附件文件（上限 `10 MiB`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `filename` | `string` | 安全处理后的文件名 |
| `extension` | `string` | 文件扩展名（小写含点） |
| `size_bytes` | `integer` | 原始文件字节数 |
| `char_count` | `integer` | 最终安全文本字符数 |
| `truncated` | `boolean` | 是否超过 `24000` 字符被截断 |
| `decision` | `string` | 安全决策：`ALLOW` 或 `MINIMIZE`（已脱敏） |
| `user_message` | `string` | 面向用户的安检结果说明 |
| `text` | `string` | 解析（及必要时脱敏）后的文本内容 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/attachments/parse" \
  -H "Authorization: Bearer <jwt_token>" \
  -F "file=@bgp-log.txt"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
files = {
    "file": ("bgp-log.txt", open("bgp-log.txt", "rb")),
}
try:
    resp = client.post("/api/ai/assistant/attachments/parse", files=files)
finally:
    for _, fobj in files.values():
        fobj.close()
print(resp)
```
- **成功响应示例**：
```json
{
  "filename": "bgp-log.txt",
  "extension": ".txt",
  "size_bytes": 1024,
  "char_count": 512,
  "truncated": false,
  "decision": "ALLOW",
  "user_message": "附件已解析并通过安全预检",
  "text": "2026-12-29 BGP peer 198.51.100.2 Established"
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "AI_ATTACHMENT_BLOCKED",
    "message": "附件包含私钥或高敏凭据（PRIVATE_KEY），已被安全策略拦截。请移除私钥/明文密码后重试。",
    "request_id": "req_01j9ai050"
  },
  "detail": "附件包含私钥或高敏凭据（PRIVATE_KEY），已被安全策略拦截。请移除私钥/明文密码后重试。"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `ATTACHMENT_PARSE_ERROR` | 不支持的扩展名、文件为空、超过 `10 MiB` 或解析损坏 |
| `403` | `AI_ATTACHMENT_BLOCKED` | 安全扫描异常或检出私钥/高敏凭据，拒绝进入 AI 上下文 |

---

## 查询运维记忆列表（`GET /api/ai/assistant/memories`）

### 1. 接口描述
- **功能说明**：按租户查询共享长期运维记忆节点（支持按 `memory_type` 过滤），按权重降序与更新时间降序排列。
- **鉴权与权限**：需要 `ai.assistant` 权限。
- **限额与约束**：`limit` 范围 `1..200`，默认 `50`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/ai/assistant/memories`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `memory_type` | Query | 否 | `string \| null` | 记忆类型过滤（如 `semantic` / `episodic`） |
| `limit` | Query | 否 | `integer` | 返回条数上限，默认 `50`，范围 `1..200` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 记忆节点列表；每项含 `id`、`memory_type`、`entity_key`、`title`、`content`、`tags`（`string[]`）、`weight`（`number`）、`hit_count`（`integer`）、`created_by`、`created_at`、`last_activated_at` |
| `total` | `integer` | 当前返回的记忆节点数量 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/ai/assistant/memories?memory_type=semantic&limit=20" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/ai/assistant/memories", params={"memory_type": "semantic", "limit": "20"})
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "mem_001",
      "memory_type": "semantic",
      "entity_key": "core-sw01",
      "title": "上联光模块告警阈值",
      "content": "rx 光功率低于 -12 dBm 需提前排查",
      "tags": ["optical"],
      "weight": 1.0,
      "hit_count": 3,
      "created_by": "admin",
      "created_at": "2026-12-20T00:00:00Z",
      "last_activated_at": null
    }
  ],
  "total": 1
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "PERMISSION_DENIED",
    "message": "AI permission denied. Required permission: 'ai.assistant' (role 'Viewer')",
    "request_id": "req_01j9ai051"
  },
  "detail": "AI permission denied. Required permission: 'ai.assistant' (role 'Viewer')"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 新增运维记忆节点（`POST /api/ai/assistant/memories`）

### 1. 接口描述
- **功能说明**：创建一条共享运维语义或情景记忆节点，并可选同步建立一条指向 `related_entity` 的关系边。
- **鉴权与权限**：需要 `ai.memory.manage` 权限。
- **限额与约束**：请求体禁用未知字段（`extra="forbid"`）。严禁在记忆内容中写入秘密或凭据材料，违者返回 `400`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/memories`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `title` | Body | 是 | `string` | 记忆标题（长度 `1..140`） |
| `content` | Body | 是 | `string` | 记忆正文（长度 `1..1000`） |
| `memory_type` | Body | 否 | `string` | 记忆类型，默认 `semantic`，枚举 `semantic` / `episodic` |
| `entity_key` | Body | 否 | `string` | 关联实体键，默认 `global`，最长 `120` 字符 |
| `tags` | Body | 否 | `string[]` | 标签列表，默认 `[]`，最多 `10` 项 |
| `related_entity` | Body | 否 | `string \| null` | 可选关联目标实体键，最长 `120` 字符 |
| `relation` | Body | 否 | `string \| null` | 与 `related_entity` 的关系名，默认 `related_to`，最长 `40` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 新记忆节点 ID |
| `tenant_id` | `string` | 所属租户 ID |
| `memory_type` | `string` | 记忆类型 |
| `entity_key` | `string` | 归一化实体键 |
| `title` | `string` | 记忆标题 |
| `content` | `string` | 记忆正文 |
| `tags` | `string[]` | 安全过滤后的标签列表 |
| `weight` | `number` | 初始权重 |
| `hit_count` | `integer` | 命中次数（初始 `0`） |
| `created_at` | `string` | 创建时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/memories" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "title": "DC1 割接窗口规范",
    "content": "核心设备变更须在周三 02:00-04:00 窗口执行",
    "memory_type": "semantic",
    "entity_key": "site_dc1",
    "tags": ["maintenance"]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/ai/assistant/memories",
    json_body={
        "title": "DC1 割接窗口规范",
        "content": "核心设备变更须在周三 02:00-04:00 窗口执行",
        "memory_type": "semantic",
        "entity_key": "site_dc1",
        "tags": ["maintenance"],
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "mem_002",
  "tenant_id": "tenant-default",
  "memory_type": "semantic",
  "entity_key": "site_dc1",
  "title": "DC1 割接窗口规范",
  "content": "核心设备变更须在周三 02:00-04:00 窗口执行",
  "tags": ["maintenance"],
  "weight": 1.0,
  "hit_count": 0,
  "created_at": "2026-12-29T06:15:00Z"
}
```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "BAD_REQUEST",
    "message": "memory content contains prohibited secret or credential material",
    "request_id": "req_01j9ai052"
  },
  "detail": "memory content contains prohibited secret or credential material"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `BAD_REQUEST` | 标题/内容为空或包含被禁止的凭据/秘密内容 |

---

## 强化运维记忆权重（`POST /api/ai/assistant/memories/{memory_id}/reinforce`）

### 1. 接口描述
- **功能说明**：对指定共享运维记忆节点执行权重强化（默认增量 `delta=0.35`）。
- **鉴权与权限**：需要 `ai.memory.manage` 权限。
- **限额与约束**：仅允许操作当前租户内的记忆节点。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/ai/assistant/memories/{memory_id}/reinforce`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `memory_id` | Path | 是 | `string` | 目标记忆节点 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 固定值 `reinforced` |
| `id` | `string` | 目标记忆节点 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/ai/assistant/memories/mem_002/reinforce" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/ai/assistant/memories/mem_002/reinforce")
print(resp)
```
- **成功响应示例**：
```json
{
  "status": "reinforced",
  "id": "mem_002"
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "memory not found",
    "request_id": "req_01j9ai053"
  },
  "detail": "memory not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 指定记忆节点不存在（`memory not found`） |

---

## 删除运维记忆节点（`DELETE /api/ai/assistant/memories/{memory_id}`）

### 1. 接口描述
- **功能说明**：删除当前租户下指定的运维记忆节点。
- **鉴权与权限**：需要 `ai.memory.manage` 权限。
- **限额与约束**：仅允许操作当前租户内的记忆节点。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/ai/assistant/memories/{memory_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `memory_id` | Path | 是 | `string` | 目标记忆节点 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `status` | `string` | 固定值 `deleted` |
| `id` | `string` | 被删除的记忆节点 ID |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/ai/assistant/memories/mem_002" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/ai/assistant/memories/mem_002")
print(resp)
```
- **成功响应示例**：
```json
{
  "status": "deleted",
  "id": "mem_002"
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "memory not found",
    "request_id": "req_01j9ai054"
  },
  "detail": "memory not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 指定记忆节点不存在（`memory not found`） |

---

## 五、AI V1 稳定对话契约、会话与任务（`chat_v1.py`）

> 本节接口挂载在主应用 `/api/v1/ai/*` 路径下（契约版本 `nxa.ai.v1`），使用用户 JWT/Session 鉴权与 `ai.*` 权限码，**与独立隔离的开放平台 `/api/v1/*` 子应用（API Key `nxk_live_*`）完全分离**。客户端仅允许发送 `user` / `assistant` 消息角色，系统提示词由服务端强制前置注入。

## 发起 V1 流式 AI 对话（`POST /api/v1/ai/chat/stream`）

### 1. 接口描述
- **功能说明**：以归一化 SSE 事件（`meta`、`token`、`warning`、`error`、`done`）流式调用 LLM 网关对话接口；支持绑定持久会话自动裁剪历史预算与持久化回复，仅允许引用平台已注册的只读工具名。
- **鉴权与权限**：需要 `ai.assistant` 权限。引用 `tools` 时还会逐个校验 `spec.permission_code`。
- **限额与约束**：`messages` 数量 `1..50`、单条 `content` 上限 `32000` 字符（仅允许 `role` 为 `user` / `assistant`）；`tools` 最多 `8` 个（必须是已注册只读工具）；`max_tokens` 服务端会被钳制至 `AI_CHAT_MAX_OUTPUT_TOKENS`（默认 `8192`）；每日调用受 `AI_CHAT_DAILY_REQUEST_LIMIT`（默认 `500`）限制。命中安全策略预检时返回 SSE `error` + `done`（`finish_reason: "security_blocked"`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/v1/ai/chat/stream`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `messages` | Body | 是 | `object[]` | 对话轮次列表（`1..50` 条）；每项含 `role`（`string`，枚举 `user` / `assistant`）与 `content`（`string`，默认 `""`，最长 `32000` 字符） |
| `model` | Body | 否 | `string \| null` | 指定模型 ID |
| `temperature` | Body | 否 | `number \| null` | 采样温度，范围 `0..2` |
| `max_tokens` | Body | 否 | `integer \| null` | 最大输出 Token 数，范围 `1..131072`（服务端按 `AI_CHAT_MAX_OUTPUT_TOKENS` 上限钳制） |
| `tools` | Body | 否 | `string[] \| null` | 已注册的平台只读工具名列表，最多 `8` 项（禁止自定义工具定义） |
| `thinking` | Body | 否 | `boolean` | 是否启用深度思考模式，默认 `false` |
| `reasoning_effort` | Body | 否 | `string \| null` | 推理力度，枚举 `low` / `medium` / `high` |
| `response_format` | Body | 否 | `object \| null` | 结构化输出格式参数对象 |
| `conversation_id` | Body | 否 | `string \| null` | 持久会话 ID；传入时按 `context_budget` 裁剪历史并追加消息 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：`Content-Type: text/event-stream`、`Cache-Control: no-cache`、`X-Accel-Buffering: no`。
- **响应体**：归一化 SSE 事件流（`event: <name>\ndata: <json>\n\n`）：

| 事件名称 | 类型 | 描述 |
|---|---|---|
| `meta` | `object` | 初始发送 `{"contract":"nxa.ai.v1","model":...,"stream":true,"request_id":...}`；结束前如存在路由元数据会再发一次 `meta` |
| `token` | `object` | 增量文本块 `{"content":"..."}` |
| `warning` | `object` | 非致命告警（如会话消息持久化失败时发送 `{"code":"CONVERSATION_PERSIST_FAILED"}`） |
| `error` | `object` | 错误事件，含 `code`、`request_id`（预检拦截时含 `message` 与 `retryable: false`） |
| `done` | `object` | 终止事件，`finish_reason` 为 `stop`、`security_blocked` 或 `error` |

### 5. 调用示例
- **请求示例**：
```bash
curl -N -X POST "https://<nexora-host>/api/v1/ai/chat/stream" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "messages": [{ "role": "user", "content": "解释 OSPF Full 与 2-Way 状态区别" }],
    "temperature": 0.2
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
for event in client.stream_sse(
    "POST",
    "/api/v1/ai/chat/stream",
    json_body={
        "messages": [{"role": "user", "content": "解释 OSPF Full 与 2-Way 状态区别"}],
        "temperature": 0.2,
    },
):
    print(event)
```
- **成功响应示例（SSE 片段）**：
```text
event: meta
data: {"contract":"nxa.ai.v1","model":null,"stream":true,"request_id":"req_01j9v1001"}

event: token
data: {"content":"2-Way 表示邻居已双向发现，Full 表示 LSDB 已完成同步。"}

event: done
data: {"finish_reason":"stop"}

```
- **失败响应示例（400）**：
```json
{
  "success": false,
  "error": {
    "code": "AI_TOOL_NOT_ALLOWED",
    "message": "请求失败",
    "request_id": "req_01j9v1002"
  },
  "detail": "请求失败"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `AI_TOOL_NOT_ALLOWED` | 引用了未注册或非只读的平台工具 |
| `400` | `BAD_REQUEST` | 关联的 `conversation_id` 上下文不可用 |
| `403` | `AI_TOOL_PERMISSION_DENIED` | 当前用户缺少引用工具所需的权限码 |
| `403` | `AI_SECURITY_SENSITIVE_DATA` | 关联会话触发安全策略拦截 |
| `429` | `AI_QUOTA_EXCEEDED` | 超出用户每日 AI 对话次数上限（`AI_CHAT_DAILY_REQUEST_LIMIT`） |

---

## 发起 V1 同步 AI 对话（`POST /api/v1/ai/chat`）

### 1. 接口描述
- **功能说明**：非流式调用 LLM 网关完成一次 AI 对话并返回标准化 `nxa.ai.v1` 响应结构（含 `usage`、实际命中模型与降级信息）。
- **鉴权与权限**：需要 `ai.assistant` 权限。引用 `tools` 时逐项校验工具权限码。
- **限额与约束**：请求体与限额同 `POST /api/v1/ai/chat/stream`。同步模式下命中安全策略预检或网关拦截时直接返回 HTTP `403`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/v1/ai/chat`
- **请求头**：无特有请求头。

### 3. 输入参数
请求体与 `POST /api/v1/ai/chat/stream` 完全一致（`ChatRequest`）：

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `messages` | Body | 是 | `object[]` | 对话轮次列表（`1..50` 条），每项 `role` 仅允许 `user` / `assistant`，`content` 上限 `32000` 字符 |
| `model` | Body | 否 | `string \| null` | 指定模型 ID |
| `temperature` | Body | 否 | `number \| null` | 采样温度，范围 `0..2` |
| `max_tokens` | Body | 否 | `integer \| null` | 最大输出 Token 数，范围 `1..131072`（服务端按上限钳制） |
| `tools` | Body | 否 | `string[] \| null` | 已注册的只读平台工具名列表，最多 `8` 项 |
| `thinking` | Body | 否 | `boolean` | 是否启用深度思考模式，默认 `false` |
| `reasoning_effort` | Body | 否 | `string \| null` | 推理力度，枚举 `low` / `medium` / `high` |
| `response_format` | Body | 否 | `object \| null` | 结构化输出格式参数对象 |
| `conversation_id` | Body | 否 | `string \| null` | 持久会话 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `contract` | `string` | 固定值 `nxa.ai.v1` |
| `content` | `string` | 模型回复文本 |
| `tool_calls` | `object[]` | 模型请求的工具调用列表 |
| `finish_reason` | `string \| null` | 结束原因 |
| `usage` | `object` | Token 统计：`input_tokens`（`integer`）、`output_tokens`（`integer`） |
| `request_id` | `string \| null` | 请求追踪 ID |
| `requested_model_id` | `string \| null` | 请求指定模型 ID |
| `actual_model_id` | `string \| null` | 实际执行模型 ID |
| `provider_id` | `string \| null` | 实际执行模型供应商 ID |
| `route_reason` | `string \| null` | 路由原因 |
| `fallback_used` | `boolean` | 是否触发回退降级 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/v1/ai/chat" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "messages": [{ "role": "user", "content": "简述 SNMPv3 authPriv 的安全优势" }],
    "max_tokens": 512
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/v1/ai/chat",
    json_body={
        "messages": [{"role": "user", "content": "简述 SNMPv3 authPriv 的安全优势"}],
        "max_tokens": 512,
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "contract": "nxa.ai.v1",
  "content": "SNMPv3 authPriv 同时提供身份鉴别与消息加密保护。",
  "tool_calls": [],
  "finish_reason": "stop",
  "usage": { "input_tokens": 64, "output_tokens": 22 },
  "request_id": "req_01j9v1003",
  "requested_model_id": null,
  "actual_model_id": "gpt-4o-mini",
  "provider_id": "prov_default",
  "route_reason": "default",
  "fallback_used": false
}
```
- **失败响应示例（403）**：
```json
{
  "success": false,
  "error": {
    "code": "AI_SECURITY_SENSITIVE_DATA",
    "message": "请求被安全策略拦截，未执行任何设备操作。请减少敏感内容后重试。",
    "request_id": "req_01j9v1004"
  },
  "detail": "请求被安全策略拦截，未执行任何设备操作。请减少敏感内容后重试。"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `400` | `AI_TOOL_NOT_ALLOWED` | 引用了未注册或非只读的平台工具 |
| `400` | `BAD_REQUEST` | 关联的 `conversation_id` 上下文不可用 |
| `403` | `AI_SECURITY_SENSITIVE_DATA` | 预检或网关安全策略拦截敏感内容 |
| `403` | `AI_TOOL_PERMISSION_DENIED` | 当前用户缺少引用工具所需的权限码 |
| `429` | `AI_QUOTA_EXCEEDED` | 超出用户每日 AI 对话次数上限 |

---

## 创建持久会话（`POST /api/v1/ai/conversations`）

### 1. 接口描述
- **功能说明**：为当前租户与用户创建一个新的持久 AI 会话。
- **鉴权与权限**：需要 `ai.copilot.use` 权限（强制校验实时 `Authorization: Bearer <jwt_token>`）。
- **限额与约束**：`context_budget` 范围 `4096..131072`，默认 `8192`。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/v1/ai/conversations`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `title` | Body | 否 | `string \| null` | 会话标题，最长 `200` 字符 |
| `context_budget` | Body | 否 | `integer` | 上下文 Token 预算，默认 `8192`，范围 `4096..131072` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 会话 ID（前缀 `conv_`） |
| `tenant_id` | `string` | 租户 ID |
| `title` | `string` | 安全处理后的会话标题 |
| `status` | `string` | 会话状态（初始 `active`） |
| `context_budget` | `integer` | 上下文预算 |
| `selected_model_id` | `string \| null` | 绑定模型 ID |
| `model_locked` | `boolean` | 模型是否已锁定 |
| `created_at` | `string` | 创建时间 |
| `updated_at` | `string` | 更新时间 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/v1/ai/conversations" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "title": "DC1 故障复盘", "context_budget": 16384 }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/v1/ai/conversations", json_body={"title": "DC1 故障复盘", "context_budget": 16384})
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "conv_0123456789abcdef0123",
  "tenant_id": "tenant-default",
  "title": "DC1 故障复盘",
  "status": "active",
  "context_budget": 16384,
  "selected_model_id": null,
  "model_locked": false,
  "created_at": "2026-12-29T06:20:00Z",
  "updated_at": "2026-12-29T06:20:00Z"
}
```
- **失败响应示例（401）**：
```json
{
  "success": false,
  "error": {
    "code": "AUTHENTICATION_REQUIRED",
    "message": "Authentication required",
    "request_id": "req_01j9v1005"
  },
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 查询持久会话列表（`GET /api/v1/ai/conversations`）

### 1. 接口描述
- **功能说明**：分页列出当前用户在当前租户下的 AI 会话，支持关键词搜索与是否包含已归档会话。
- **鉴权与权限**：需要 `ai.copilot.use` 权限（强制校验实时 `Authorization: Bearer <jwt_token>`）。
- **限额与约束**：默认 `page=1`、`page_size=20`。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/ai/conversations`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `page` | Query | 否 | `integer` | 页码，默认 `1` |
| `page_size` | Query | 否 | `integer` | 每页条数，默认 `20` |
| `include_archived` | Query | 否 | `boolean` | 是否包含已归档会话，默认 `false` |
| `search` | Query | 否 | `string` | 标题搜索关键词，默认 `""`，最长 `200` 字符 |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `items` | `object[]` | 会话摘要列表 |
| `total` | `integer` | 匹配会话总数 |
| `page` | `integer` | 当前页码 |
| `page_size` | `integer` | 每页条数 |
| `search` | `string` | 归一化搜索词 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/v1/ai/conversations?page=1&page_size=20&include_archived=false" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get(
    "/api/v1/ai/conversations",
    params={"page": "1", "page_size": "20", "include_archived": "false"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "items": [
    {
      "id": "conv_0123456789abcdef0123",
      "tenant_id": "tenant-default",
      "title": "DC1 故障复盘",
      "status": "active",
      "context_budget": 16384
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 20,
  "search": ""
}
```
- **失败响应示例（401）**：
```json
{
  "success": false,
  "error": {
    "code": "AUTHENTICATION_REQUIRED",
    "message": "Authentication required",
    "request_id": "req_01j9v1006"
  },
  "detail": "Authentication required"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取会话详情与上下文消息（`GET /api/v1/ai/conversations/{conversation_id}`）

### 1. 接口描述
- **功能说明**：获取指定会话元数据及其可见历史消息；对数据范围受限的用户自动隐藏越权范围产生的助手消息（`hide_out_of_scope_assistant`）。
- **鉴权与权限**：需要 `ai.copilot.use` 权限（强制校验实时 `Authorization: Bearer <jwt_token>`）。
- **限额与约束**：仅限会话所属租户与用户本人访问；服务层默认读取最多 `40` 条消息。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/ai/conversations/{conversation_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `conversation_id` | Path | 是 | `string` | 会话 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `conversation` | `object` | 会话元数据（含 `id`、`tenant_id`、`title`、`status`、`context_budget`、`created_at`、`updated_at`、`selected_model_id`、`model_locked`、`pending_clarification`、`clarification_state_version`） |
| `messages` | `object[]` | 消息列表 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/v1/ai/conversations/conv_0123456789abcdef0123" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/v1/ai/conversations/conv_0123456789abcdef0123")
print(resp)
```
- **成功响应示例**：
```json
{
  "conversation": {
    "id": "conv_0123456789abcdef0123",
    "tenant_id": "tenant-default",
    "title": "DC1 故障复盘",
    "status": "active",
    "context_budget": 16384,
    "pending_clarification": null
  },
  "messages": []
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "conversation not found",
    "request_id": "req_01j9v1007"
  },
  "detail": "conversation not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 会话不存在或不属于当前用户/租户 |

---

## 重命名会话（`PUT /api/v1/ai/conversations/{conversation_id}`）

### 1. 接口描述
- **功能说明**：更新指定会话的标题。
- **鉴权与权限**：需要 `ai.copilot.use` 权限（强制校验实时 `Authorization: Bearer <jwt_token>`）。
- **限额与约束**：标题长度 `1..200` 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`PUT /api/v1/ai/conversations/{conversation_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `conversation_id` | Path | 是 | `string` | 会话 ID |
| `title` | Body | 是 | `string` | 新会话标题（长度 `1..200`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：返回更新后的会话元数据对象（`object`，字段同 `_conversation_result`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X PUT "https://<nexora-host>/api/v1/ai/conversations/conv_0123456789abcdef0123" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "title": "DC1 光链路排查记录" }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.put(
    "/api/v1/ai/conversations/conv_0123456789abcdef0123",
    json_body={"title": "DC1 光链路排查记录"},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "conv_0123456789abcdef0123",
  "tenant_id": "tenant-default",
  "title": "DC1 光链路排查记录",
  "status": "active",
  "context_budget": 16384
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "conversation not found",
    "request_id": "req_01j9v1008"
  },
  "detail": "conversation not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 会话不存在 |

---

## 归档或恢复会话（`POST /api/v1/ai/conversations/{conversation_id}/archive`）

### 1. 接口描述
- **功能说明**：将指定会话归档（`archived: true`）或恢复为活跃（`archived: false`），并清空挂起的澄清状态。
- **鉴权与权限**：需要 `ai.copilot.use` 权限（强制校验实时 `Authorization: Bearer <jwt_token>`）。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/v1/ai/conversations/{conversation_id}/archive`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `conversation_id` | Path | 是 | `string` | 会话 ID |
| `archived` | Body | 否 | `boolean` | `true` 归档，`false` 恢复，默认 `true` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：返回更新后的会话元数据对象（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/v1/ai/conversations/conv_0123456789abcdef0123/archive" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "archived": true }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/v1/ai/conversations/conv_0123456789abcdef0123/archive",
    json_body={"archived": True},
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "conv_0123456789abcdef0123",
  "tenant_id": "tenant-default",
  "title": "DC1 光链路排查记录",
  "status": "archived",
  "context_budget": 16384
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "conversation not found",
    "request_id": "req_01j9v1009"
  },
  "detail": "conversation not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 会话不存在 |

---

## 删除会话（`DELETE /api/v1/ai/conversations/{conversation_id}`）

### 1. 接口描述
- **功能说明**：删除当前租户与用户下的指定持久会话。
- **鉴权与权限**：需要 `ai.copilot.use` 权限（强制校验实时 `Authorization: Bearer <jwt_token>`）。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/v1/ai/conversations/{conversation_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `conversation_id` | Path | 是 | `string` | 会话 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 被删除的会话 ID |
| `deleted` | `boolean` | 固定值 `true` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/v1/ai/conversations/conv_0123456789abcdef0123" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/v1/ai/conversations/conv_0123456789abcdef0123")
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "conv_0123456789abcdef0123",
  "deleted": true
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "conversation not found",
    "request_id": "req_01j9v1010"
  },
  "detail": "conversation not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 会话不存在 |

---

## 清空会话消息（`DELETE /api/v1/ai/conversations/{conversation_id}/messages`）

### 1. 接口描述
- **功能说明**：删除指定会话下的全部消息记录，保留会话本身并重置澄清状态。
- **鉴权与权限**：需要 `ai.copilot.use` 权限（强制校验实时 `Authorization: Bearer <jwt_token>`）。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`DELETE /api/v1/ai/conversations/{conversation_id}/messages`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `conversation_id` | Path | 是 | `string` | 会话 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：返回更新后的会话元数据对象（`object`）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X DELETE "https://<nexora-host>/api/v1/ai/conversations/conv_0123456789abcdef0123/messages" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.delete("/api/v1/ai/conversations/conv_0123456789abcdef0123/messages")
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "conv_0123456789abcdef0123",
  "tenant_id": "tenant-default",
  "title": "DC1 光链路排查记录",
  "status": "active",
  "context_budget": 16384
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "conversation not found",
    "request_id": "req_01j9v1011"
  },
  "detail": "conversation not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 会话不存在 |

---

## 批量导入会话历史消息（`POST /api/v1/ai/conversations/{conversation_id}/messages/import`）

### 1. 接口描述
- **功能说明**：向已有会话批量导入历史消息（兼容 `system` / `user` / `assistant` / `tool` 角色）。
- **鉴权与权限**：需要 `ai.copilot.use` 权限（强制校验实时 `Authorization: Bearer <jwt_token>`）。
- **限额与约束**：单次 `messages` 数量 `1..200`，单条 `content` 上限 `200000` 字符。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/v1/ai/conversations/{conversation_id}/messages/import`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `conversation_id` | Path | 是 | `string` | 目标会话 ID |
| `messages` | Body | 是 | `object[]` | 待导入消息列表（`1..200` 条）；每项含 `role`（`string`，枚举 `system` / `user` / `assistant` / `tool`）、`content`（`string`，默认 `""`，最长 `200000`）、`name`（`string \| null`）、`tool_call_id`（`string \| null`） |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `conversation` | `object` | 更新后的会话元数据对象 |
| `imported` | `integer` | 成功导入的消息数 |
| `skipped` | `integer` | 被跳过的消息数 |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/v1/ai/conversations/conv_0123456789abcdef0123/messages/import" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "messages": [
      { "role": "user", "content": "请检查 198.51.100.10 端口状态" },
      { "role": "assistant", "content": "全部上联端口当前为 UP 状态。" }
    ]
  }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/v1/ai/conversations/conv_0123456789abcdef0123/messages/import",
    json_body={
        "messages": [{"role": "user", "content": "请检查 198.51.100.10 端口状态"}, {"role": "assistant", "content": "全部上联端口当前为 UP 状态。"}],
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "conversation": { "id": "conv_0123456789abcdef0123", "status": "active" },
  "imported": 2,
  "skipped": 0
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "conversation not found",
    "request_id": "req_01j9v1012"
  },
  "detail": "conversation not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 目标会话不存在 |

---

## 创建 AI 执行任务（`POST /api/v1/ai/tasks`）

### 1. 接口描述
- **功能说明**：登记一个受步数、工具调用次数与超时护栏约束的 AI 任务记录。
- **鉴权与权限**：需要 `ai.assistant` 权限。
- **限额与约束**：`max_steps` 范围 `1..100`（默认 `8`）、`max_tool_calls` 范围 `1..200`（默认 `12`）、`timeout_seconds` 范围 `1..86400`（默认 `300`）。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/v1/ai/tasks`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `scene` | Body | 是 | `string` | 任务场景标识（长度 `1..80`） |
| `conversation_id` | Body | 否 | `string \| null` | 可选关联会话 ID |
| `max_steps` | Body | 否 | `integer` | 最大推理步数，默认 `8`，范围 `1..100` |
| `max_tool_calls` | Body | 否 | `integer` | 最大工具调用次数，默认 `12`，范围 `1..200` |
| `timeout_seconds` | Body | 否 | `integer` | 超时秒数，默认 `300`，范围 `1..86400` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 任务 ID |
| `state` | `string` | 初始状态（固定 `queued`） |
| `scene` | `string` | 安全处理后的场景名称 |
| `max_steps` | `integer` | 生效的最大步数 |
| `max_tool_calls` | `integer` | 生效的最大工具调用次数 |
| `deadline_at` | `string` | 任务截止时间（ISO-8601 UTC） |
| `created_at` | `string` | 创建时间（ISO-8601 UTC） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/v1/ai/tasks" \
  -H "Authorization: Bearer <jwt_token>" \
  -H "Content-Type: application/json" \
  -d '{ "scene": "bgp_diagnostics", "max_steps": 8, "max_tool_calls": 12, "timeout_seconds": 300 }'
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post(
    "/api/v1/ai/tasks",
    json_body={
        "scene": "bgp_diagnostics",
        "max_steps": 8,
        "max_tool_calls": 12,
        "timeout_seconds": 300,
    },
)
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "task_01j9v1013",
  "state": "queued",
  "scene": "bgp_diagnostics",
  "max_steps": 8,
  "max_tool_calls": 12,
  "deadline_at": "2026-12-29T06:25:00Z",
  "created_at": "2026-12-29T06:20:00Z"
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "conversation not found",
    "request_id": "req_01j9v1014"
  },
  "detail": "conversation not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 关联的 `conversation_id` 不存在 |

---

## 查询 AI 执行任务详情（`GET /api/v1/ai/tasks/{task_id}`）

### 1. 接口描述
- **功能说明**：按任务 ID 查询当前租户与用户所属 AI 任务的状态与执行计数。
- **鉴权与权限**：需要 `ai.assistant` 权限。
- **限额与约束**：无。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/v1/ai/tasks/{task_id}`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `task_id` | Path | 是 | `string` | 任务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：返回任务记录字典对象（`object`，含 `id`、`state`、`scene`、`max_steps`、`max_tool_calls`、`deadline_at`、`created_at` 等字段）。

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/v1/ai/tasks/task_01j9v1013" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/v1/ai/tasks/task_01j9v1013")
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "task_01j9v1013",
  "state": "queued",
  "scene": "bgp_diagnostics",
  "max_steps": 8,
  "max_tool_calls": 12
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "task not found",
    "request_id": "req_01j9v1015"
  },
  "detail": "task not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 指定任务不存在 |

---

## 请求取消 AI 执行任务（`POST /api/v1/ai/tasks/{task_id}/cancel`）

### 1. 接口描述
- **功能说明**：向指定 AI 任务发送取消请求，将其状态标记为 `cancelling`。
- **鉴权与权限**：需要 `ai.assistant` 权限。
- **限额与约束**：仅限任务所属租户与用户本人调用。

### 2. 请求说明
- **HTTP 方法与路径**：`POST /api/v1/ai/tasks/{task_id}/cancel`
- **请求头**：无特有请求头。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `task_id` | Path | 是 | `string` | 任务 ID |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：公共响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `id` | `string` | 目标任务 ID |
| `state` | `string` | 固定值 `cancelling` |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS -X POST "https://<nexora-host>/api/v1/ai/tasks/task_01j9v1013/cancel" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.post("/api/v1/ai/tasks/task_01j9v1013/cancel")
print(resp)
```
- **成功响应示例**：
```json
{
  "id": "task_01j9v1013",
  "state": "cancelling"
}
```
- **失败响应示例（404）**：
```json
{
  "success": false,
  "error": {
    "code": "RESOURCE_NOT_FOUND",
    "message": "task not found",
    "request_id": "req_01j9v1016"
  },
  "detail": "task not found"
}
```

### 6. 业务错误码
公共错误码参见 [error-codes.md](../../error-codes.md)。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
| `404` | `RESOURCE_NOT_FOUND` | 指定任务不存在或当前状态无法取消 |
