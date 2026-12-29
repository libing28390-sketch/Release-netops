# Nexora API 设计与文档编写规范

> **定位**：面向 Nexora 内部 API 研发与外部集成方的统一契约规范。  
> **设计策略**：**协议层坚持 RESTful + OpenAPI 3.1，文档架构与契约治理借鉴腾讯云 TCE API 3.0 标准**（全局公共约定解耦、单接口 6 段固定模板、独立 `Data Types` 目录、公共/业务错误码分层、全链路 `request_id` 追踪与零明文凭据红线）。

---

## 1. 适用范围与核心约束

### 1.1 适用范围与双平面边界
Nexora 开放平台由两个严格隔离的平面组成，本规范明确界定二者边界：

| 平面 | 挂载前缀 | 调用方与认证 | 响应风格与分页 | 适用约束 |
|---|---|---|---|---|
| **数据面（Open Platform API v1）** | `/api/v1/*` | 外部机器客户端；仅允许 `Authorization: Bearer nxk_live_*`（拒绝用户 JWT） | 成功直出 JSON 对象 / `CursorPage<T>`（游标分页）；失败统一 `ErrorEnvelope` | **强制严格遵循本规范全部条款** |
| **管理面（Open Platform Admin）** | `/api/open-api/*` | Nexora 管理员（后台控制台）；要求管理员会话 + `Administrator` 角色 | 沿用内部后台 `{"success": true, "data": ...}` 包裹与 `limit`/`offset` 分页 | 遵循文档 6 段模板、字段类型规范、安全脱敏与防漂移校验 |

- **Schema 严格隔离**：数据面子应用 `/api/v1/openapi.json` 独立挂载，必须**零暴露**内部路由（包括 `/api/open-api/*` 以及挂载在主应用的 `/api/v1/ai/*` 等接口）。
- **内部模块复用**：`backend/api/` 下其他内部路由新增对外能力时，推荐按本规范的命名、类型、脱敏与文档模板编写。

### 1.2 明确约束（禁止项）
1. **不照搬 RPC 协议与 TC3 签名**：保持标准 HTTP Method + REST 资源路径 + `Authorization: Bearer <API Key>` + OpenAPI 3.1，不引入 `POST /` + `X-TC-Action`、`{"Response": ...}` 外壳或 `TC3-HMAC-SHA256` 签名。
2. **严禁暴露明文凭据**：任何 Open API 响应、错误详情或审计日志中**不得**返回密码、SNMP Community、SNMPv3 认证/加密口令、私钥、API Key 原文或哈希（只允许返回脱敏摘要如 `id` / `name` / `protocol`）。
3. **禁止脱离代码虚构文档**：所有路径、字段名、类型、默认值、限额和错误码必须以 `backend/open_api/` 真实代码为单一事实源，未实现字段与错误码不得写入文档。
4. **禁止静默吞错或返回伪健康结果**：鉴权、范围校验、版本冲突、资源缺失或底层故障必须显式返回对应 HTTP 状态码与结构化 `ErrorEnvelope`。

---

## 2. REST 接口设计规范

### 2.1 URL、版本、兼容性与废弃策略
- **主版本路径**：对外开放平台统一前缀 `/api/v1`，通过主版本路径隔离破坏性变更。
- **路径命名**：资源路径使用小写复数名词 + `kebab-case`（如 `/assets`、`/asset-types`、`/import-jobs/{batch_id}`）；非标准 CRUD 动作使用动词子路径（如 `POST /assets/upsert`、`POST /assets/batch-upsert`、`POST /import-jobs/{batch_id}/retry`）。
- **向后兼容变更（允许在 `/api/v1` 内直接发布）**：
  - 新增接口路径或新增可选 Query/Body 请求参数；
  - 响应体新增字段（**集成方必须遵守健壮性约定：反序列化响应时忽略未知字段**）；
  - 放宽字段长度上限或新增枚举值（新增只读响应枚举值须在 [CHANGELOG.md](./CHANGELOG.md) 提前说明）。
- **破坏性变更（严禁在 `/api/v1` 直接修改，必须升 `/api/v2`）**：
  - 删除/重命名已有路径、请求字段或响应字段；
  - 变更字段类型（如 `string` 改为 `integer`）或将可选输入改为必选；
  - 收紧数值范围/枚举集合，或改变既有成功/错误状态码与错误码语义。
- **废弃（Deprecation）策略**：
  - 计划下线的接口或字段须在 [CHANGELOG.md](./CHANGELOG.md) 登记并标注替代方案；
  - 废弃期接口应在响应头返回标准 `Deprecation: true` 与 `Sunset: <HTTP-date>`（RFC 8594），至少保留一个完整小版本或 90 天过渡窗口后再在下一主版本移除。

### 2.1.1 HTTP 方法与状态码选用判据
研发新增数据面接口时，必须按以下判据统一选用方法与状态码，禁止混用：

| 类别 | 状态码 | 适用判据 |
|---|---|---|
| **成功** | `200 OK` | 查询、同步更新（`PATCH`、`POST /upsert` 命中更新/跳过/无变化） |
| **成功** | `201 Created` | 同步创建新资源（`POST /assets` 或 `POST /assets/upsert` 新建）；必须附带 `Location` 与强 `ETag` |
| **成功** | `202 Accepted` | 异步批处理或重试受理；必须返回 `batch_id`、`status_url` 及 `Location` |
| **成功** | `204 No Content` | 同步删除且无响应体时使用（v1 当前未开放删除接口） |
| **客户端错误** | `400 Bad Request` | 协议层或控制头语法错误（如缺/非法 `Idempotency-Key`、损坏 gzip、非法 `cursor`、非法 `stage` 过滤语法、非 JSON Object） |
| **客户端错误** | `401 Unauthorized` | 认证失败（缺 Token、非 `nxk_live_*` 密钥、密钥无效/已吊销/已过期） |
| **客户端错误** | `403 Forbidden` | 认证通过但无权访问（IP 不在白名单、缺 Scope、越权站点、凭据不可绑定、许可证模块未启用） |
| **客户端错误** | `404 Not Found` | 资源不存在或位于客户端授权站点范围之外（防越权探测） |
| **客户端错误** | `409 Conflict` | 资源状态或唯一键冲突（幂等键异载荷/并发在途、标识字段冲突、需确认外部映射、机柜 U 位被占、作业运行中/无可重试项） |
| **客户端错误** | `412 Precondition Failed` | 仅用于 `PATCH` 强 `If-Match` 缺失、弱/通配 ETag 或乐观锁版本不匹配（`VERSION_CONFLICT`） |
| **客户端错误** | `413` / `415` | 请求体（原始或 gzip 解压后）超 2 MiB / 不支持的 `Content-Encoding` |
| **客户端错误** | `422 Unprocessable Entity` | JSON 语法合法但 Schema、类型、枚举、IP、关联实体不存在、可写字段白名单或 RFC 7396 空值规则校验失败 |
| **客户端错误** | `429 Too Many Requests` | 分钟级 RPM 限流或活跃作业数超配额；必须返回 `Retry-After`（RPM 限流时） |
| **服务端错误** | `500` / `503` | 未预期内部异常 / 许可证或运行时完整性拒绝服务 |

### 2.2 编码、压缩与请求体上限
- 请求与响应统一使用 `application/json; charset=utf-8`。
- `Content-Encoding` 仅支持 `identity`（默认）与 `gzip`；其他编码返回 `415 UNSUPPORTED_CONTENT_ENCODING`。
- 请求体**原始大小与 gzip 解压后大小均不得超过 `2 MiB`（`2097152` 字节）**，超出返回 `413 REQUEST_BODY_TOO_LARGE`。

### 2.3 字段命名、类型与格式规范

#### 2.3.1 命名与严格校验
- JSON 字段统一使用 `snake_case`（如 `management_ip`、`site_id`、`updated_at`）；布尔字段优先使用 `is_`、`has_`、`auto_` 前缀。
- 请求 Schema 启用严格校验（`extra="forbid"`），拒绝未知字段以防静默丢弃调用方数据。
- 外部系统主键统一字段为 `external_id`（`string`，最大 256 字符），在 `(tenant_id, source_code, resource_type)` 命名空间内唯一。
- 资源公开稳定标识为 `public_id`（`string`），跨系统集成与对账应以 `public_id`（而非易变的 `hostname` 或 `management_ip`）作为 Nexora 侧唯一锚点。

#### 2.3.2 标准数据类型体系（文档与 OpenAPI 统一写法）
对外 API 文档参数表**仅允许**使用以下标准 JSON / OpenAPI 类型写法，禁止直接暴露编程语言内部类型（如 `str`、`int`、`bool`、`dict`、`list`、`Optional[str]`）：

| 标准类型 | JSON 表现 | 适用场景与约束 |
|---|---|---|
| `string` | 字符串 | ID、编码、名称、IP、日期时间、枚举、备注等；UTF-8 编码，文档须注明最大长度或格式正则 |
| `integer` | 整数 | 计数、版本号、端口号、U 高、功耗、配额、行号等；有符号整数且文档须标明合法闭区间（如 `1..200`） |
| `number` | 浮点数 | 仅用于带小数的度量/百分比/比率（如温度、利用率）；**禁止**用于 ID、端口、版本号或精确计数 |
| `boolean` | `true` / `false` | 开关与状态标志；**禁止**用 `0`/`1` 或 `"true"`/`"false"` 字符串代替 |
| `T[]` | JSON 数组 | 集合与列表（如 `string[]`、`AssetSummary[]`）；空集合一律返回 `[]`，**禁止**返回 `null` |
| `object` | JSON 对象 | 具名嵌套结构须拆到 `data-types.md` 引用；仅允许对明确的动态键值对（如 `changes`、`PATCH` Merge Patch）直接写 `object` |
| `T \| null` | 可空类型 | 显式允许为 `null` 的字段（如 `next_cursor: string \| null`、`snmp_port: integer \| null`）；未标 `\| null` 的字段不得传/返 `null` |

#### 2.3.3 常见业务字段类型与格式选型规则（何时用 `string` vs `integer`）

| 字段类别 | 强制类型 | 格式与边界约束 | 禁止做法 |
|---|---|---|---|
| **ID / 编码 / 序列号 / 标签号 / VLAN**（`id`、`public_id`、`site_code`、`serial_number`、`asset_tag`、`vlan`） | `string` | 保持原样字符串（如 `ast_pub_01j8...`、`DC-SH-01`） | 禁止用 `integer`（避免前导零丢失、64 位整数在 JS `> 2^53-1` 溢出或切 UUID 破坏兼容） |
| **版本号 / 计数 / 配额 / 端口 / U 高 / 功耗**（`version`、`limit`、`management_port`、`snmp_port`、`u_height`、`total_u`、`power_watts`） | `integer` | 明确边界：`limit` `1..200`、`total_u`/`u_height` `1..60`、端口 `1..65535`、`version >= 1`、`power_watts >= 0` | 禁止用字符串数字（如 `"22"`、`"42"`） |
| **机柜 U 位**（`rack_position` vs `start_u`） | 展示/兼容字段用 `string`；纯数值字段用 `integer` | `rack_position` 兼容 `"U10"` / `"10"`；批处理 `start_u` 为 `1..60` 整数 | 同一字段不得混用不明确的单位 |
| **时间戳**（`created_at`、`updated_at`、`expires_at`、`updated_after`） | `string` | **ISO-8601 UTC**（`YYYY-MM-DDTHH:MM:SSZ`） | 禁止在 JSON 体中返回无时区本地时间或 Unix 毫秒数（仅 HTTP 响应头 `X-RateLimit-Reset` 遵循惯例用 Unix 秒整数） |
| **纯日期**（`purchase_date`、`warranty_expiry`） | `string` | **`YYYY-MM-DD`** | 禁止混用 `YYYY/MM/DD` 或带时分秒 |
| **IP 与网段**（`management_ip`、`business_ip`、`allowed_cidrs`） | `string` / `string[]` | 合法 IPv4/IPv6（RFC 5952）；网段用 CIDR（如 `198.51.100.0/24`） | 禁止未校验的任意自由文本 |
| **枚举状态**（`asset_type`、`status`、`lifecycle_status`、`action`） | `string` | 全小写 `snake_case` 稳定词项，文档必须穷举全部合法值（少数历史字典状态如 `ACTIVE` 除外） | 禁止使用无语义魔法数字（如 `status: 1`） |
| **空值与缺失语义** | 按字段声明 | `PATCH` 省略=不变、`null`=清空（仅限 Nullable 字段）；列表/集合空值返回 `[]`；响应中文本字段保持既有空串 `""` 或 `null` 约定，新增字段优先区分 `null`（未设置）与有效非空值 | 禁止对不可空字段接受 `null` 或对集合字段返回 `null` |

### 2.4 公共请求头与响应头

| 头名称 | 方向 | 必选 | 说明 |
|---|---|---|---|
| `Authorization` | 请求 | 是 | 仅接受机器 API Key：`Bearer nxk_live_<token>`，显式拒绝用户 JWT/Session |
| `X-Request-Id` | 请求/响应 | 否（响应必返） | 调用方可透传链路 ID；未传时服务端自动生成 `req_...` 并在所有成功/失败响应中原样回传 |
| `Content-Encoding` | 请求 | 否 | 仅支持 `identity` 或 `gzip` |
| `Idempotency-Key` | 请求 | 写 `POST` 必选 | 1–128 位无空白可见 ASCII 字符（`0x21..0x7E`）；有效期 7 天；同 Key 同载荷重放返回 `X-Idempotency-Replayed: true`，异载荷返回 `409` |
| `If-Match` | 请求 | `PATCH` 必选 | 必须传入最近一次读取返回的精确强 `ETag`（禁止弱 `W/` 或通配符 `*`） |
| `ETag` | 响应 | 单资产读/写必返 | 强 ETag，格式 `"v<version>-<24位SHA256前缀>"` |
| `Location` | 响应 | 创建 `201` / 批处理 `202` | 指向新创建资源或异步导入作业状态查询地址 |
| `X-RateLimit-Limit` | 响应 | 鉴权后必返 | 当前客户端每分钟（60 秒滑动窗口）请求配额 |
| `X-RateLimit-Remaining` | 响应 | 鉴权后必返 | 当前窗口剩余可用请求次数 |
| `X-RateLimit-Reset` | 响应 | 鉴权后必返 | 窗口重置时间戳（Unix 秒） |
| `Retry-After` | 响应 | `429` 必返 | 建议退避等待秒数（整数 `>= 1`） |

### 2.5 分页、增量同步与并发控制
- **游标分页（Cursor Pagination）**：所有列表接口统一返回 `CursorPage<T>`（`items`、`has_more`、`next_cursor`），`limit` 默认 `50`、范围 `1..200`。`cursor` 为不透明字符串，调用方不得自行拼接或解析。
- **增量拉取**：支持 `updated_after` 的列表接口用于第三方增量同步；需配合定期低频全量对账以感知物理删除。
- **乐观锁与部分更新（RFC 7396）**：
  - `PATCH /assets/{asset_id}` 必须携带强 `If-Match`；版本不匹配返回 `412 VERSION_CONFLICT`。
  - 省略字段表示“不修改”；传 `null` 仅对显式声明为可空（Nullable）的字段有效，表示清空该字段；对不可空字段传 `null` 返回 `422 VALIDATION_ERROR`。
- **异步批处理约定**：
  - 所有 `batch-upsert` 接口单次 `items` 上限为 `200` 条，受理返回 `202 Accepted` 与 `batch_id`；作业保留期 `7` 天。
  - **严格入口校验顺序**：`auth → rate_limit → scope → schema → Idempotency-Key → active_job_quota / write`。确保参数错误不污染幂等键、幂等重放不误扣 `max_active_jobs`。
  - 支持 `dry_run=true` 预检，不落库但完整执行字段校验与**批内预留碰撞检测**（In-Batch Reservation Set）。

### 2.6 客户端超时、重试与退避规范
外部集成方调用 Open API v1 必须遵循以下重试策略，避免放大故障或产生重复写入：

| 场景 / 状态码 | 是否允许自动重试 | 标准处理策略 |
|---|---|---|
| `429 RATE_LIMIT_EXCEEDED` | **允许** | 严格等待响应头 `Retry-After`（或至 `X-RateLimit-Reset`）后重试 |
| `429 ACTIVE_JOB_QUOTA_EXCEEDED` | **允许** | 轮询已有导入作业至终态后再提交新批次 |
| `500` / `503` / 连接或读取超时 | **允许** | 指数退避 + 随机抖动（如 `1s → 2s → 4s`，上限 `30s`，最多 3–5 次）；**写 `POST` 必须复用原 `Idempotency-Key`** |
| `409 IDEMPOTENCY_CONFLICT` / `IDEMPOTENCY_IN_FLIGHT` | **仅限短退避** | 原同 Key 请求仍在执行中，等待 `1–3s` 后携带**同一 `Idempotency-Key` 与同一请求体**重试以获取重放结果 |
| `412 VERSION_CONFLICT` | **禁止原样重试** | 必须先重新 `GET /api/v1/assets/{asset_id}` 拉取最新状态与强 `ETag`，合并变更后再 `PATCH` |
| `400` / `401` / `403` / `404` / `413` / `415` / `422` / 其他 `409` | **严禁自动重试** | 属于调用方凭据、权限、参数或业务冲突错误，直接记录 `request_id` 并告警/修正请求 |

> 建议客户端超时基线：连接超时 `5s`，常规读写请求超时 `15s–30s`，`batch-upsert` 受理超时 `30s`。

---

## 3. 错误响应与错误码治理规范

### 3.1 统一错误响应体（RFC 9457 对齐）
所有 `4xx` / `5xx` 响应统一返回 `ErrorEnvelope`（且经过敏感信息脱敏）：

```json
{
  "code": "INSUFFICIENT_SCOPE",
  "message": "API client lacks required scope.",
  "request_id": "req_01j...",
  "details": [
    {
      "field": "scopes",
      "code": "MISSING_SCOPE",
      "message": "Missing scope: assets:write"
    }
  ]
}
```

### 3.2 错误码分层与演进规则
借鉴 TCE API 3.0 将错误码划分为两层（完整字典见 [error-codes.md](./error-codes.md)）：
1. **公共错误码（Common Error Codes）**：鉴权、权限、限流、传输、通用参数校验、幂等、系统故障等，集中在公共错误码文档维护，单接口文档只链接不重复展开。
2. **业务错误码（Domain / Action Error Codes）**：单个资源或操作特有的冲突与约束错误（如 `ASSET_NOT_FOUND`、`RACK_POSITION_OCCUPIED`、`NO_RETRYABLE_ITEMS`），在对应接口的“业务错误码”小节显式列出。
3. **命名与收敛规则**：
   - 统一采用全大写下划线 `SCREAMING_SNAKE_CASE`。
   - **新接口约束**：不得为同一语义新增不同名称的错误码。历史遗留的细微差异（如单资产 POST 使用 `IDEMPOTENCY_KEY_REUSED` / `IDEMPOTENCY_CONFLICT`，而批量 POST 使用 `IDEMPOTENCY_KEY_CONFLICT` / `IDEMPOTENCY_IN_FLIGHT`）在 v1 保持向后兼容并如实标注，后续新增写接口统一采用单资产或批量标准中的收敛命名并在 v2 合并。

---

## 4. 安全与凭据隔离规范

1. **认证与网络边界**：仅接受 `nxk_live_*` 机器密钥，后端只存储不可逆摘要（SHA-256 或带 `OPEN_API_KEY_PEPPER` 的 HMAC-SHA256）；支持 `allowed_cidrs` IP 白名单、有效期与即时吊销。
2. **四维最小权限**：客户端同时受 `scopes`（能力）、`allowed_site_ids`（站点数据范围）、`writable_fields`（资产可写字段白名单）、`rate_limit_rpm` & `max_active_jobs`（配额）约束。
3. **凭据绑定与零明文输出**：
   - 绑定凭据（如 `credential_id`、`admin_credential_id`、`snmp_credential_id`、`snmp_credential_name`）需要额外持有 `credentials:bind` Scope。
   - 下游第三方监控系统（如 Zabbix）**不得**依赖 Open API 获取明文 SNMP/SSH 密码，必须采用“凭据 ID/名称 → 下游 Secret Macro 模板映射”或统一 Vault 引用（详见 [third-party-sync.md](./guides/third-party-sync.md)）。

---

## 5. 文档目录架构与编写模板（TCE API 3.0 风格）

### 5.1 固定目录结构
```text
docs/open-api/
├── SPEC.md                       # 本文件：API 设计与文档编写规范
├── README.md                     # 开放平台总览、双平面接入地址、接口总表与快速开始
├── CHANGELOG.md                  # 对外契约版本变更记录与废弃通告
├── authentication.md             # API ID/Key 生命周期、鉴权、Scope 矩阵与公共约定
├── error-codes.md                # 公共错误码、单接口业务错误码与批处理逐行错误码
├── data-types.md                 # 数据面与管理面全部数据结构（Data Types）集中定义
├── endpoints/                    # 按业务域分组的接口参考
│   ├── client-management.md      # 管理面：客户端与密钥全生命周期、审计、映射、作业排查
│   ├── identity-and-master-data.md
│   ├── assets.md
│   └── batch-and-import-jobs.md
└── guides/                       # 端到端集成最佳实践
    └── third-party-sync.md
```

### 5.2 单接口 6 段式强制模板
每个接口文档**必须**按以下固定顺序与栏目编写，缺项视为审查不通过：

```markdown
## <接口中文名称>（`<METHOD> /api/v1/...`）

### 1. 接口描述
- **功能说明**：一句话讲清接口用途及幂等/异步特性。
- **鉴权与权限**：所需 Scope、站点隔离规则及特殊前置条件（如许可证模块、可写字段白名单）。
- **限额与约束**：分页上限、批量上限、特殊请求头（`Idempotency-Key` / `If-Match`）。

### 2. 请求说明
- **HTTP 方法与路径**：`<METHOD> /api/v1/...`
- **请求头**：仅列除 `Authorization` 外的特有头（其余引用公共规范）。

### 3. 输入参数
> 按 Path / Query / Body 分表；复杂对象直接链接到 `data-types.md`，不重复粘贴字段定义。

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|

### 4. 输出参数
- **成功状态码**：`200 OK` / `201 Created` / `202 Accepted`
- **响应头**：特有响应头（如 `ETag`、`Location`）。
- **响应体**：参数表或链接到 `data-types.md` 对应类型。

### 5. 调用示例
- **请求示例**（`curl` 或完整 HTTP 请求，使用占位 Token `nxk_live_***`）
- **Python SDK 示例**（至少 1 个合法 ```` ```python ```` 代码块，使用 `NexoraOpenClient` 或 `NexoraClient`，须通过 `ast.parse()` 语法检查）
- **成功响应示例**（脱敏后的真实结构 JSON）
- **失败响应示例**（至少 1 个代表性 `ErrorEnvelope` 示例）

### 6. 业务错误码
> 仅列本接口特有错误码；公共错误码统一参见 `../error-codes.md`。

| HTTP 状态码 | 错误码 | 说明 |
|---|---|---|
```

### 5.3 文档写作风格细则
- **关键事实只说一次**：鉴权头、限流头、游标分页原理、公共错误码全部在公共章节写清，单接口只做引用，禁止复制粘贴长段公共说明。
- **示例安全**：所有示例中的 API Key 必须使用 `nxk_live_example_token` 占位符，IP 使用 RFC 5737 文档网段（`192.0.2.x`、`198.51.100.x`、`203.0.113.x`）或内网示例段（`10.x.x.x`）。
- **字段约束透明**：枚举值、数值范围（如 `1..200`、`1..60`）、可空性、默认值和只读/受保护字段必须在表中标明。

---

## 6. 单一事实源与防漂移门禁

每次修改 `backend/open_api/`、`backend/api/open_api_admin.py`、`backend/services/open_api_*.py` 或 `docs/open-api/` 时，必须在同一提交中同步更新文档并执行校验（已集成至 `npm run verify`）：

```bash
python scripts/check_open_api_docs.py
```

校验门禁覆盖：
1. **双平面路由覆盖度**：数据面 `backend/open_api/routes_*.py`（`/api/v1/*`）与管理面 `backend/api/open_api_admin.py`（`/api/open-api/*`）中全部路由在 `docs/open-api/endpoints/*.md` 中均有对应章节，且无已删除的孤儿文档路由。
2. **Scope 覆盖度**：`VALID_SCOPES` 全部权限在 `authentication.md` 中有记录。
3. **数据结构覆盖度**：`backend/open_api/schemas.py`、`routes_batch.py` 与 `open_api_admin.py` 中所有对外 Pydantic 模型在 `data-types.md` 中均有定义且关键字段同步。
4. **错误码覆盖度**：代码显式抛出的全部 `OpenAPIError` 错误码在 `error-codes.md` 中均有登记。
5. **模板完整性**：`endpoints/*.md` 中每个接口（含数据面与管理面）均包含 6 段必需小节。
6. **类型写法一致性**：参数表与数据结构表的“类型”列仅使用标准 JSON/OpenAPI 类型名（`string`/`integer`/`number`/`boolean`/`object`/`T[]`/`T | null`），禁止混入 `str`/`int`/`bool`/`dict`/`list` 等编程语言类型名。
7. **变更日志存在性**：`docs/open-api/CHANGELOG.md` 存在且可维护版本演进记录。
8. **Python SDK 示例覆盖与语法校验**：`endpoints/*.md` 中每个接口的 `### 5. 调用示例` 均须包含至少 1 个 ```` ```python ```` 代码块，且所有 ```` ```python ```` 代码块均通过 `ast.parse()` 语法解析（SDK 包见 `sdk/python/`）。
