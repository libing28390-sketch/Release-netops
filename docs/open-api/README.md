# Nexora Open Platform API v1 文档总览

Nexora Open Platform API v1 是面向系统集成、资产迁移、第三方监控（如 Zabbix/Prometheus）与自动化编排的机器对机器（M2M）开放接口，采用 **RESTful HTTP + JSON + OpenAPI 3.1**，文档组织遵循 [Nexora API 设计与文档编写规范（SPEC.md）](./SPEC.md)。

---

## 1. 接入地址与双平面架构

| 平面 | Base URL | 认证方式 | 适用角色 |
|---|---|---|---|
| **数据面（Open API v1）** | `https://<nexora-host>/api/v1`（开发：Windows `http://127.0.0.1:15310/api/v1`，Linux `http://127.0.0.1:5310/api/v1`） | 机器 API Key：`Authorization: Bearer nxk_live_<token>`（拒绝用户 JWT） | 外部集成方 / 同步程序 |
| **管理面（Open Platform Admin）** | `https://<nexora-host>/api/open-api` | 管理员会话（`Administrator` 角色） | Nexora 平台管理员 |

| 公共特性 | 说明 |
|---|---|
| **在线调试与 Schema（数据面隔离）** | 控制台原生调试：**开放平台 → API Explorer**（纯中文三栏 + 在线调用 + 实时 `nexora_sdk` Python 代码生成）；Schema：`GET /api/v1/openapi.json`；ReDoc：`GET /api/v1/redoc`（零暴露内部管理路由与 `/api/v1/ai/*`） |
| **协议与编码** | 生产环境强制 HTTPS；请求与响应均为 `application/json; charset=utf-8` |
| **请求压缩与大小上限** | 支持 `Content-Encoding: identity` 或 `gzip`；原始与解压后请求体均不得超过 **2 MiB（2,097,152 字节）** |

---

## 2. 文档导航

- [API 设计与文档编写规范](./SPEC.md) — 双平面架构、字段类型规范、状态码判据、兼容性/废弃规则、重试退避与单接口 6 段模板
- [版本变更日志](./CHANGELOG.md) — 契约演进记录、已知 v1 约定与废弃通告
- [鉴权、权限与公共约定](./authentication.md) — API ID/Key 生命周期、Scope 矩阵、站点与可写字段隔离、限流、游标分页、幂等与强 ETag
- [错误码字典](./error-codes.md) — 统一错误响应体、公共错误码、业务错误码与批处理逐行错误码
- [数据结构（Data Types）](./data-types.md) — 数据面与管理面全部请求/响应模型、可空字段、枚举值与批处理字段白名单
- **接口参考（按业务域分组，共 29 个接口）**：
  - [管理面：客户端、密钥与运维治理](./endpoints/client-management.md)（9 个接口）
  - [数据面：身份与基础主数据](./endpoints/identity-and-master-data.md)（8 个接口）
  - [数据面：物理资产读写](./endpoints/assets.md)（5 个接口）
  - [数据面：异步批量同步与导入作业](./endpoints/batch-and-import-jobs.md)（7 个接口）
- **集成实践指南与官方 SDK**：
  - [第三方资产同步与监控对接指南（含 Zabbix 与 SNMP 凭据隔离）](./guides/third-party-sync.md)
  - [零依赖 Python SDK（`sdk/python/`）](../../sdk/python/README.md) — 同时覆盖数据面 `NexoraOpenClient`（`/api/v1/*`）与平台/管理面 `NexoraClient`（`/api/*`、`/api/open-api/*`）

---

## 3. 接口总览（数据面 20 个 + 管理面 9 个）

### 3.1 身份与基础主数据（[查看详情](./endpoints/identity-and-master-data.md)）

| 方法与路径 | 接口说明 | 所需 Scope |
|---|---|---|
| `GET /api/v1/me` | 查询当前 API 客户端身份、权限与配额 | 仅需有效 API Key |
| `GET /api/v1/sites` | 游标分页查询授权站点列表（支持 `updated_after`） | `master_data:read` |
| `GET /api/v1/racks` | 游标分页查询授权机柜列表（支持 `site_id`、`updated_after`） | `master_data:read` |
| `GET /api/v1/tags` | 游标分页查询标签定义列表 | `master_data:read` |
| `GET /api/v1/vendors` | 查询标准厂商字典 | `master_data:read` |
| `GET /api/v1/platforms` | 查询标准平台与驱动字典 | `master_data:read` |
| `GET /api/v1/asset-types` | 查询标准资产类型字典 | `master_data:read` |
| `GET /api/v1/credentials` | 游标分页查询可绑定凭据摘要（严格无明文） | `credentials:read` |

### 3.2 物理资产读写（[查看详情](./endpoints/assets.md)）

| 方法与路径 | 接口说明 | 所需 Scope | 特殊请求头 |
|---|---|---|---|
| `GET /api/v1/assets` | 游标分页查询物理资产列表（支持增量同步） | `assets:read` | 无 |
| `GET /api/v1/assets/{asset_id}` | 查询单个资产详情（返回强 `ETag`） | `assets:read` | 无 |
| `POST /api/v1/assets` | 创建单个资产 | `assets:write` | `Idempotency-Key` |
| `POST /api/v1/assets/upsert` | 按 `external_id` 创建或更新单个资产 | `assets:write` | `Idempotency-Key` |
| `PATCH /api/v1/assets/{asset_id}` | RFC 7396 JSON Merge Patch 部分更新资产 | `assets:write` | `If-Match`（强 ETag） |

### 3.3 异步批量同步与导入作业（[查看详情](./endpoints/batch-and-import-jobs.md)）

| 方法与路径 | 接口说明 | 所需 Scope | 特殊请求头 |
|---|---|---|---|
| `POST /api/v1/sites/batch-upsert` | 站点异步批量干跑或写入（单次 1–200 条） | `master_data:write` | `Idempotency-Key` |
| `POST /api/v1/racks/batch-upsert` | 机柜异步批量干跑或写入（单次 1–200 条） | `master_data:write` | `Idempotency-Key` |
| `POST /api/v1/tags/batch-upsert` | 标签异步批量干跑或写入（单次 1–200 条） | `master_data:write` 或 `tags:create` | `Idempotency-Key` |
| `POST /api/v1/assets/batch-upsert` | 资产异步批量干跑、写入与自动识别/纳管（单次 1–200 条） | `assets:write`（按模式附加 Scope） | `Idempotency-Key` |
| `GET /api/v1/import-jobs/{batch_id}` | 查询异步导入作业状态与统计汇总 | `import_jobs:read` | 无 |
| `GET /api/v1/import-jobs/{batch_id}/items` | 游标分页查询导入作业逐行明细与阶段状态 | `import_jobs:read` | 无 |
| `POST /api/v1/import-jobs/{batch_id}/retry` | 原地重试可重试失败行或失败阶段（`attempt` 递增） | `import_jobs:write` | 无 |

### 3.4 管理面：客户端、密钥与运维治理（[查看详情](./endpoints/client-management.md)）

| 方法与路径 | 接口说明 | 权限要求 |
|---|---|---|
| `POST /api/open-api/clients` | 创建 API 客户端并一次性返回明文 `api_key` | `Administrator` |
| `GET /api/open-api/clients` | 分页查询 API 客户端脱敏列表 | `Administrator` |
| `GET /api/open-api/clients/{client_id}` | 查询单个 API 客户端详情 | `Administrator` |
| `POST /api/open-api/clients/{client_id}/rotate` | 轮换客户端密钥（旧 Key 立即失效） | `Administrator` |
| `POST /api/open-api/clients/{client_id}/revoke` | 立即吊销客户端 | `Administrator` |
| `GET /api/open-api/audit-logs` | 查询已脱敏的 Open API 审计日志 | `Administrator` |
| `GET /api/open-api/mappings` | 查询外部主键映射记录 | `Administrator` |
| `GET /api/open-api/import-jobs` | 全局查询异步导入作业列表 | `Administrator` |
| `GET /api/open-api/import-jobs/{batch_id}/items` | 查询指定导入作业概要与脱敏明细 | `Administrator` |

---

## 4. 快速开始

1. 由 Nexora 管理员在后台（`/api/open-api` 管理端）创建 API 客户端，获取 `nxk_live_*` 密钥并配置最小权限 Scope、站点范围与 IP 白名单。
2. 调用 `GET /api/v1/me` 验证密钥连通性与权限配置：

```bash
curl -sS "https://<nexora-host>/api/v1/me" \
  -H "Authorization: Bearer nxk_live_example_token" \
  -H "X-Request-Id: req-quickstart-001"
```

3. 拉取第一页资产（或带 `updated_after` 增量同步）：

```bash
curl -sS "https://<nexora-host>/api/v1/assets?limit=50&updated_after=2026-12-01T00:00:00Z" \
  -H "Authorization: Bearer nxk_live_example_token"
```
