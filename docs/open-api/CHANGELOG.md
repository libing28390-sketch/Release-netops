# Nexora Open Platform API 变更日志（Changelog）

本文件记录 Nexora Open Platform API（数据面 `/api/v1/*` 与管理面 `/api/open-api/*`）的契约演进、新增能力、兼容性提醒与废弃（Deprecation）通告。

> 兼容性与破坏性变更界定见 [SPEC.md](./SPEC.md#21-url版本兼容性与废弃策略)。

---

## v1.0.0（2026-12-29）

### 新增与基线确立
- **建立 TCE API 3.0 风格文档与契约治理规范**（[SPEC.md](./SPEC.md)）：
  - 明确数据面 `/api/v1/*`（REST + OpenAPI 3.1、`ErrorEnvelope`、游标分页、`nxk_live_*`）与管理面 `/api/open-api/*`（管理员鉴权、`{success, data}`、偏移分页）的双平面契约边界；
  - 固化字段数据类型与格式选型规则（`string`/`integer`/`number`/`boolean`/`T[]`/`object`/`T | null`）、HTTP 状态码判据、客户端重试退避规范与零明文凭据红线；
  - 接入自动防漂移校验脚本 `scripts/check_open_api_docs.py` 至 `npm run verify`。
- **完整文档化 29 个已上线接口**：
  - 数据面（20 个）：客户端身份与基础主数据（8 个）、物理资产单条读写与 RFC 7396 Patch（5 个）、站点/机柜/标签/资产异步批量写入与导入作业查询/重试（7 个）；
  - 管理面（9 个）：API 客户端创建/列表/详情/密钥轮换/吊销（5 个）、审计日志/外部映射/全局导入作业与明细排查（4 个）。
- **新增集成实践指南**：第三方资产同步与监控对接指南（增量拉取 + 低频全量对账 + Zabbix 映射与 SNMP 凭据零明文隔离方案）。
- **新增零依赖 Python SDK（`sdk/python/`）并补齐 29/29 Python 调用示例**：
  - 提供 `NexoraOpenClient`（全部 20 条 `/api/v1/*` 路由）与 `NexoraClient`（`/api/*` 通用动词、全部 9 条 `/api/open-api/*` 管理路由、multipart、SSE、`ws_url()`）；
  - 全部 29 个接口文档的 `### 5. 调用示例` 新增 ```` ```python ```` 示例，`scripts/check_open_api_docs.py` 强制校验覆盖度与 `ast.parse()` 语法合法性；
  - `scripts/verify.mjs` 集成 `scripts/check_api_docs.py` 与 `sdk/python` 单测/`py_compile` 门禁。

### 已知 v1 兼容约定与 v2 收敛计划（非破坏性备注）
1. **幂等冲突码命名差异**：单资产写 `POST` 返回 `IDEMPOTENCY_KEY_REUSED` / `IDEMPOTENCY_CONFLICT`，批量写 `POST` 返回 `IDEMPOTENCY_KEY_CONFLICT` / `IDEMPOTENCY_IN_FLIGHT`。v1 保持原样向后兼容，计划在 v2 统一收敛。
2. **`asset_type` 枚举差异**：单资产接口允许 `dumb_device`，当前批量写入接口暂不包含 `dumb_device`。
3. **客户端在线编辑限制**：当前管理面支持创建、轮换与吊销，暂不提供 `PATCH /api/open-api/clients/{client_id}`。

### 废弃通告（Deprecations）
- 当前无计划废弃接口或字段。
