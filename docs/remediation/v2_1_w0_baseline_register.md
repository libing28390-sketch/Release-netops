# Nexora V2.1 整改基线与进度登记表（W0–W6 活文档）

- **最后更新**：2026-11-30
- **当前实施分支**：`cabinet_odf_auth_pr01`（工作区：`C:\Users\NINGMEI\.gemini\antigravity\worktrees\netsops-main\cabinet_odf_auth_pr01`）
- **固定基线 SHA**：`c283b7089d86984eef40c1b5004ea8d163da0171`（对齐 `main` / `remotes/release/main`）
- **基线修正记录**：该 worktree 初始检出点为 `f8aa1d17`（`IPAM-DEV` 分支，缺少 `backend/api/odf.py` 等 166 个 `main` 提交），无独有提交，已无损重置至 `c283b7089d86984eef40c1b5004ea8d163da0171`。
- **数据库与迁移基线**：
  - PostgreSQL：`PostgreSQL 18.4 on x86_64-windows`（`127.0.0.1:5432`）
  - 隔离测试机制：`backend/tests/conftest.py`（会话级无数据模板库 `nexora_pytest_schema_template_*`，单用例独立克隆 `nexora_pytest_case_*`，退出自动销毁；运行测试时使用独立测试源库 `nexora_ci_contract`，不触碰业务库 `netops`）
  - 隔离测试源库 `nexora_ci_contract`（PostgreSQL 18.4）在本轮实测迁移账本为 347 条、最大版本 `347`，与固定代码基线最新迁移 `m0347` 一致。此前记载的 350 来源不明，不能代表此测试库或部署目标库。
  - `m0210` 安装部分唯一索引：`uq_rack_devices_nonempty_asset` 存在，定义为 `CREATE UNIQUE INDEX uq_rack_devices_nonempty_asset ON public.rack_devices USING btree (asset_id) WHERE ((asset_id IS NOT NULL) AND (TRIM(BOTH FROM asset_id) <> ''::text))`
  - 隔离测试源库 `uq_rack_devices_nonempty_asset` 实测 `indisvalid=true`、`indisready=true`，定义与 `m0210` 一致。部署目标库尚未核实。
  - `m0298` CMDB 事务版本表：`cmdb_read_versions`、`cmdb_collection_snapshots`、`cmdb_device_vlan_observations`
- **W0 / W1 测试资产与复现命令**：
  - 复用夹具：[w1_p0_fixtures.py](../../backend/tests/rackvision/w1_p0_fixtures.py)
  - 基线与 P0 回归套件：[test_w0_p0_harness.py](../../backend/tests/rackvision/test_w0_p0_harness.py)（9 passed, 0 xfailed）
  - PR-01 负向与正向权限矩阵：[test_pr01_rack_odf_write_auth.py](../../backend/tests/rackvision/test_pr01_rack_odf_write_auth.py)（4 passed）
  - PR-02 CMDB 脱敏与作用域矩阵：[test_pr02_cmdb_auth_and_sanitization.py](../../backend/tests/rackvision/test_pr02_cmdb_auth_and_sanitization.py)（3 passed）
  - PR-03 并发事务、锁协议、全深冲突与 R-07 型号修订传播矩阵：[test_pr03_placement_transactions.py](../../backend/tests/rackvision/test_pr03_placement_transactions.py)（6 passed）
  - PR-06 前端公共轮询、资产树计数与 3D 纹理有界 LRU 缓存套件：`src/hooks/useJobPolling.test.tsx`、`src/pages/cmdbAssetTree.test.ts`、`src/pages/RackManagement/Rack3D/utils/textures.test.ts`（3 files / 7 passed）
  - 复现前提与命令（worktree 无本地 `.env`，需指向独立测试源库 `nexora_ci_contract` 并设置 `PYTHONPATH=.;backend`）：
    ```powershell
    $env:PYTHONPATH = ".;backend"
    $env:DATABASE_URL = "postgresql://<user>:<pass>@127.0.0.1:5432/nexora_ci_contract"
    # PR-01 回归（历史登记 19 passed, 1 xfailed。当前工作树收集到 20 项）
    python -m pytest backend/tests/rackvision/test_w0_p0_harness.py backend/tests/rackvision/test_pr01_rack_odf_write_auth.py backend/tests/rackvision/test_placement_api.py backend/tests/rackvision/test_asset_scope_contract.py backend/tests/rackvision/test_layout_contract.py -v
    # PR-02 回归（历史登记 8 passed。当前工作树收集到 8 项）
    python -m pytest backend/tests/rackvision/test_pr02_cmdb_auth_and_sanitization.py backend/tests/vendor_audit/test_cmdb_snmp_refresh_scope.py backend/tests/vendor_audit/test_cmdb_device_counts.py backend/tests/vendor_audit/test_cmdb_cli_collection.py::test_cmdb_sync_reuses_only_an_active_cmdb_cli_job -v
    ```

---

## 0. 整改进度总览

**W0–W6 核心工程交付与“机房管理 2D/3D + 光纤资源”前端联动已在 `cabinet_odf_auth_pr01` 合入并完成本地提交固定，且通过隔离 PostgreSQL 18.4（`nexora_ci_contract`）、Vitest 与真实浏览器端到端验证。** 最新合入提交包括 W4–W5 空间布局后端（`4f718f65`）、W4–W5 2D/3D 前端坐标与编辑器（`7c53fbf7`）、W6 光纤资源与正反向光路追踪（`f686bc13`）、路由挂载（`07d25c75`）以及机房管理前端总集成与联调修复（`1888c02a`）。本机未部署 Redis（`127.0.0.1:6379` 未启用），`C-04` 真实 Redis 停启/多 Worker 与部分 W2 P2/大样本基准仍待预发环境补齐。

| 批次 / PR | 当前分支 | 状态 | 实测证据与进展摘要 |
|---|---|---|---|
| **W0 · PR-00（开工准备）** | `cabinet_odf_auth_pr01` | **夹具已就绪，测试库账本已核实** | 固定代码基线 `c283b708`；隔离源库 `nexora_ci_contract` 迁移账本 347 条、`uq_rack_devices_nonempty_asset` 有效；`test_w0_p0_harness.py` **9 passed, 0 xfailed**。部署目标库仍待核实。 |
| **W1 · PR-01（机柜与 ODF 写入授权）** | `cabinet_odf_auth_pr01`（已提交 `06822b43`） | **已完成（PG 回归通过）** | 关闭 `R-01`、`R-03`、`R-05`、`ODF-01`，顺带修复 `R-X03`（`POST /api/racks` 403→500 吞并、`validate-placement` 404 映射）、`R-07`（批量建柜缓存失效）与 `R-X02`（`rbac.py` 透传外层 `conn` 真正单连接复用 + `authorized_cache` 同站点鉴权去重，单测断言 0 次嵌套建连），并修复更新接口 `site_id: null` / ODF `rack_id: null` 跨站点绕过。 |
| **W1 · PR-02（CMDB 资产、采集任务授权及脱敏）** | `cabinet_odf_auth_pr01`（`4e356591` + `a7377bd9`） | **已提交并通过 PG 回归** | worker 执行时重授权、通用任务列表范围过滤、任务结果递归脱敏以及资产列表/详情安全 DTO 均已固定提交并通过 PG 回归。 |
| **W1 · PR-03（上下架/移柜/换绑事务）** | `cabinet_odf_auth_pr01`（已提交 `6468b23d`） | **已提交并通过 15 项 PG 回归** | 关闭 `R-02`、`R-06`、`R-10` 与 `R-07`（型号变更仅推进受影响机柜 `layout_revision`）。`test_pr03_placement_transactions.py`（6 项）+ `test_w0_p0_harness.py`（9 项）在 `nexora_ci_contract` **15 passed, 0 failed（329.00s）**。 |
| **W2 · PR-04（原子导入、Redis 冷却恢复与 PG 异常事务）** | `cabinet_odf_auth_pr01`（已提交 `a7377bd9`） | **已提交，26 项联合回归通过；真实 Redis 待验** | 真实 PG 唯一约束失败回滚、并发防重、查询异常与连接池复用均通过。Redis 测试使用故障替身，真实 Redis 停启及多 worker 待验；`F-09`/`C-09`/`C-06`/`R-04` 待关闭。 |
| **W2 · PR-05（CMDB 查询优化与质量汇总去截断）** | `cabinet_odf_auth_pr01`（已提交 `a7377bd9`） | **已提交，样本性能及兼容回归通过；剩余项待查** | VLAN SQL 次数不随条目线性增长、接口别名与 520 条质量汇总测试通过。`R-09`、`C-10`、`C-08` 与剩余追踪项仍待验证。 |
| **W2 · PR-06（终态轮询与 UI/3D 稳态）** | `cabinet_odf_auth_pr01`（已提交 `dcd4a3aa`） | **`F-01/02/03/06` 已验收；剩余 UI 项待做** | 完成 `useJobPolling`、`CmdbManagementTab`/`CmdbAssetManagementTab` 迁移与序号/Signal 防护、`buildCmdbAssetTree` 根计数修复、以及 `textures.ts` 有界 LRU 缓存（默认上限 128 + `dispose()`）。Vitest **3 files / 7 passed**，`tsc --noEmit` 在 PR-06 文件中 **0 错误**（整体 `npm run lint` 因基准 7 处历史错误退出 1）。`F-04`/`F-05`/`F-07`/`F-08`/`F-10` 待验证。 |
| **W3 · PR-07 / PR-08（空间数据底座）** | `cabinet_odf_auth_pr01`（已提交 `deababeb`） | **已提交并通过 18 项 PG 回归** | 新增迁移 `m0348_spatial_locations_foundation`（`locations`、`spatial_change_log`、`rack_location_backfill_records`、`racks.location_id`/`mount_form`/`ip_rating`）、`location_service`（同站点树/防成环/`expected_revision`/只读预审/幂等回填）、`racks.location_id` 单向兼容投影与 `/api/locations` 鉴权端点。W3 + W0 + PR-01 PG 实测 **18 passed, 0 failed（344.90s）**。 |
| **W4–W5 · PR-09–PR-11（空间总览、2D/3D 共用布局与底图）** | `cabinet_odf_auth_pr01`（已提交 `4f718f65`、`7c53fbf7` + `main.py`） | **已合入并通过 PG + Vitest 验收** | 新增迁移 `m0349_spatial_plans_and_layouts`（`spatial_plans`、`spatial_layout_items`、`uq_spatial_layout_items_auth_rack`）、`spatial_layout_service`（2D/3D `z_m` 映射、旋转 AABB + 垂直叠放碰撞、`expected_revision` 409、受控 PNG/WebP 重编码上传与站点隔离下载）、`/api/spatial/*` 路由，及前端共享坐标模块 `spatialCoordinates.ts` + 2D 编辑器 `SpatialRoom2DEditor.tsx`。合入后 PG 实测 **5/5 passed**，Vitest **12/12 passed**，W4–W5 前端文件 **0 TS 错误**。 |
| **W6 · PR-12–PR-14（光纤台账与正反向光路追踪）** | `cabinet_odf_auth_pr01`（已提交 `f686bc13` + `main.py`） | **已合入并通过 PG 验收** | 新增迁移 `m0350_fiber_resources_and_tracing`（`fiber_cables`/`cores`/`endpoints`/`connections`/`enclosures`/`route_segments`/`circuits`/`measurements`/`fiber_graph_meta`）、`fiber_service`（排他占位 `409 ENDPOINT_OCCUPIED`、事务版本号、有界正反向追踪、跨权限同构截断防泄露、业务影响与只读 LLDP 比对）及 `/api/fiber/*` 路由；保留旧 `odf_service.trace_odf_links` 语义不变。合入后 PG 实测 **5/5 passed**。 |

---

## 1. P0 发布阻断项（W1：PR-01 / PR-02 / PR-03）

| 编号 | 级别 | 当前状态 | 源码证据（待关闭项标 `c283b708` 行号 / 已关闭项标实现符号） | 关闭条件 | 拟归属 PR |
|---|---|---|---|---|---|
| R-01 | P0 | **PR-01 已关闭（PG 测试通过）** | `backend/api/racks.py:api_create_rack,api_batch_create_racks`；`backend/services/rack_scope_service.py:resolve_and_enforce_site`；`backend/services/rack_service.py:resolve_site_record` | 单建/批量建柜先解析唯一站点再鉴权、后写入提交；空值/重名/未授权站点拒绝且零写库；批量不遗漏缓存失效 | PR-01 |
| R-05 | P0 | **PR-01 已关闭（PG 测试通过）** | `backend/api/racks.py:api_update_rack`；`backend/services/rack_service.py:update_rack` | `PUT /api/racks/{id}` 对源机柜与目标站点统一解析与授权，禁止空值回退或重名歧义导致的跨站点未授权迁移（显式 `null` 保持原站点），失败零写库 | PR-01 |
| ODF-01 | P0 | **PR-01 已关闭（PG 测试通过）** | `backend/api/odf.py:api_create_odf_frame,api_update_odf_frame,_enforce_bound_rack_for_odf`；`backend/services/odf_service.py:update_odf_frame` | ODF 建档先解析目标站点与绑定机柜并授权再写库提交；更新同时校验原 ODF 架、目标站点、目标绑定机柜权限与站点一致性（含阻断 `rack_id: null` 绕过），拒绝后 `odf_frames`/`odf_trays` 零写入 | PR-01 |
| R-03 | P0 | **PR-01 已关闭（PG 测试通过）** | `backend/api/racks.py:api_create_rack_placement,api_validate_rack_placement,api_update_rack_placement,api_create_rack_device,api_update_rack_device`；`backend/services/rack_scope_service.py:enforce_asset_scope` | 上架/换绑/校验强制校验目标 `asset_id` 作用域，拒绝跨租户/跨站点绑定；冲突错误不泄露越权资产身份 | PR-01 |
| C-01 | P0 | **适用出口已核查并通过回归** | `backend/api/cmdb.py:_CMDB_PUBLIC_ASSET_FIELDS,_sanitize_cmdb_asset_item,api_cmdb_assets`；通用 `/api/assets` `_sanitize_asset_item`；`job_service.sanitize_job_payload` | CMDB 树只返汇总字段，没有 CMDB 资产详情/导出路由，资产列表不使用缓存。CMDB 资产列表、通用资产列表和详情、采集任务结果及事件均检查敏感字段和哨兵值。 | PR-02 |
| C-05 | P0 | **API、worker 和通用任务列表均通过回归** | `backend/api/cmdb.py` 采集范围/复用/详情；`backend/services/job_worker.py:_authorize_interface_collection_target`；`backend/api/jobs.py:_job_list_scope_filter` | 入队后撤权、停用或设备移出授权站点时 worker 不调用采集器。通用任务列表只返回所有目标均处于当前查看范围的 CMDB 任务；详情及目标明细仍按当前范围检查。 | PR-02 |
| R-02 | P0 | **PR-03 (`6468b23d`) 已关闭（PG 回归通过）** | `backend/services/rack_placement_service.py:_lock_resources_in_order,install,move,uninstall,_clear_asset_projection_if_uninstalled`；`backend/tests/rackvision/test_pr03_placement_transactions.py` | 统一锁协议（确定候选集→全局有序加锁→锁内重读校验→单事务提交）；换绑清理旧资产投影；真实 PG 并发测试（双上架/U位竞争/双向移柜/移柜+下架/换绑/缩容/删柜）全部通过且不变量成立 | PR-03 |

---

## 2. W2 稳定性、性能与可维护性条目（PR-04 / PR-05 / PR-06）

| 编号 | 级别 | 当前状态 | 源码证据 / 关注点 | 关闭条件 | 拟归属 PR |
|---|---|---|---|---|---|
| C-02 | P1 | **真实 PG 约束失败、批次回滚与并发防重通过** | `backend/api/cmdb.py:api_import_sites`；`backend/services/cmdb_service.py:create_site(commit=False)`；`backend/tests/configuration/test_pr04_atomic_import_cache_and_pg_errors.py` | 真实唯一约束失败与第五行注入失败均回滚整批；并发导入按租户串行且不生成重复站点。 | PR-04 |
| F-09 | P1 | 待验证 | 站点基础资源创建编排 | 站点/VRF 等基础资源创建收口至后端单事务编排服务，重试无重复资源 | PR-04 |
| C-09 | P1 | 待验证 | 跨模块直接写表与权威字段更新 | 跨模块写操作收口至权威服务，单一提交边界 | PR-04 |
| C-04 | P1 | **Redis 替身恢复已验证，真实 Redis 多 Worker 待验** | `backend/api/cmdb.py:_cached_cmdb_projection`；`backend/services/cmdb_cache_service.py` | 移除调用方阻断 Redis 冷却恢复探测的 `last_failure_kind` 提前返回，改用 `is_cooling_down`；待真实 Redis 停启及多 Worker 验证 | PR-04 |
| C-06 | P1 | 待验证 | IPAM 索引与缓存提交顺序、跨进程旧快照重建 | 事务内推进 `cmdb_read_versions`、提交后失效，旧构建者不覆盖新一代快照 | PR-04 |
| R-07 | P1 | **PR-01 已关闭批量建柜缓存失效（PG 测试通过）；PR-03 (`6468b23d`) 已关闭型号变更 `layout_revision` 传播专测（PG 通过）** | `backend/api/racks.py:api_batch_create_racks`；`backend/services/rack_service.py:update_device_type`；`test_pr03_r07_update_device_type_bumps_affected_rack_layout_revision` | 批量建柜及型号修改均正确失效/推进缓存版本 | PR-01 / PR-03 |
| C-07 | P1 | **真实 PG 查询异常与连接池复用通过** | `backend/services/cmdb_service.py:_table_column_exists,_safe_count_reference,_raise_if_referenced,delete_site,delete_vlan` | 元数据探测兼容缺失旧表/列；真实 SQL 错误上抛并阻断删除，失败事务归还连接后可再次查询。 | PR-04 |
| C-03 | P1 | **PG 样本 SQL 次数、查询范围和别名归一化通过** | `backend/services/cmdb_service.py:_distinct_interface_counts,list_cmdb_devices,list_resource_search,list_vlans,_expand_vlan_rows_by_device`；`backend/tests/vendor_audit/test_pr05_query_performance_and_quality_summary.py` | 5 与 25 个 VLAN 的 SQL 次数一致，接口名别名统计保持不变。 | PR-05 |
| R-08 | P1 | **520 条 PostgreSQL 汇总回归通过** | `backend/services/rack_data_quality_service.py:summarize` | SQL `GROUP BY` 不再受 500 条分页上限影响，总计、开放数、按码和按级别汇总通过。 | PR-05 |
| R-09 | P1 | **已完成 SQL 作用域下推并固定提交 `fbd2bae5`（PG 通过）；全量压测待做** | `backend/services/rack_data_quality_service.py:_rack_scope_sql,list_issues,summarize`；`backend/api/racks.py:api_list_quality_issues`；`test_r09_quality_issues_sql_scope_pushdown_without_list_racks` | 作用域与分页下推 SQL（禁用 `rack_service.list_racks` 全量预拉取），跨站点/租户实测隔离通过；大数据量性能基准待压测确认 | PR-05 |
| C-10 | P2 | 部分核对 | 站点内存分页已见；探针及序列化开销待量化 | 分页下推数据库，量化探针与序列化耗时 | PR-05 |
| F-01 | P1 | **PR-06 (`dcd4a3aa`) 已验收（Vitest 3/3 通过，PR-06 文件 0 TS 错误）** | `src/hooks/useJobPolling.ts`、`src/hooks/useJobPolling.test.tsx`；凭据同步与接口采集轮询已迁移 | 公共 `useJobPolling` 5 种终态立即停止，单在途请求 + AbortController + 假定时器测试通过 | PR-06 |
| F-02 | P1 | **PR-06 (`dcd4a3aa`) 已完成统一客户端与 AbortSignal 接入（PR-06 文件 0 TS 错误）；实测联调待端到端确认** | `src/pages/CmdbManagementTab.tsx` 使用 `apiRequest`，支持 AbortSignal | 统一复用项目 HTTP 客户端，401/502/超时/切页行为一致 | PR-06 |
| F-03 | P2 | **PR-06 (`dcd4a3aa`) 已验收（Vitest 通过，修复 `loadAssets(signal?)` 可选签名）** | `src/pages/cmdbAssetTree.ts`、`src/pages/cmdbAssetTree.test.ts`；`src/pages/CmdbAssetManagementTab.tsx` | 修正资产树根计数未累加；搜索乱序/取消防护与可选 `signal` 调用通过 | PR-06 |
| F-04 | P1 | 待验证 | 机柜自动滚动、双面空槽安装、PNG 导出 | 复现验证后修复并补回归测试 | PR-06 |
| F-05 | P2 | 待验证 | 详情抽屉异步竞态与依赖项 | 请求序号/取消防护，乱序不覆盖当前选中项 | PR-06 |
| F-06 | P1 | **PR-06 (`dcd4a3aa`) 已完成 `utils/textures.ts` 有界 LRU 缓存与单测（Vitest 3/3 通过）** | `src/pages/RackManagement/Rack3D/utils/textures.ts`（`DEFAULT_TEXTURE_CACHE_LIMIT=128` + 驱逐 `dispose()` + `clearTextureCache`）；`src/pages/RackManagement/Rack3D/utils/textures.test.ts` | 有界纹理缓存 + 驱逐/清理释放 `dispose()` 单测通过；`roomTextures.ts` 等其余场景模块待排查 | PR-06 |
| F-07 | P2 | 待验证 | 布线层 Draw Calls、动画调度及重渲染 | 采集 `renderer.info` 与 FPS，按实测决定优化级别 | PR-06 |
| F-08 | P1（若越权泄露升 P0） | **PR-06 后续 (`fbd2bae5`) 已关闭竞态、30s 自动遮蔽与切页/卸载清理（Vitest 3/3 通过，0 TS 错误）** | `src/hooks/useCredentialSecretReveal.ts`、`src/hooks/useCredentialSecretReveal.test.tsx`、`src/pages/CmdbManagementTab.tsx` | 请求序号+AbortController 防乱序、30s 自动遮蔽、切页/卸载立即清理并通过假定时器 Vitest；后端权限边界复用管理员控制 | PR-02 / PR-06 |
| R-04 | P1 | **已关闭共享目录写授权并固定提交 `fbd2bae5`（PG 负向通过）** | `backend/services/rack_scope_service.py:enforce_catalog_write`；`backend/api/racks.py:api_create_rack_type,api_update_rack_type,api_create_device_type,api_update_device_type`；`test_r04_catalog_writes_block_scoped_and_no_rack_operators` | 禁止租户/站点受限操作员及无 rack 权限角色创建/更新共享目录（403 + 零写库），全局管理员放行 | PR-01 / PR-04 |
| R-06 | P1 | **PR-03 (`6468b23d`) 已关闭（PG 测试通过）** | `backend/services/rack_service.py`（`update_rack`/`delete_rack`/`update_device_type`）；`backend/services/rack_placement_service.py`（`validate` 默认 `lock_asset=False`） | 缩容/删柜/改型号纳入统一锁协议，只读预检不持写锁 | PR-03 |
| R-10 | P1 | **PR-03 (`6468b23d`) 已关闭（PG 测试通过）** | `backend/services/rack_placement_service.py`（`_placement_conflicts` 检查 `depth_class='full'`）；`backend/services/rack_service.py`（`mount_policy` ↔ `allow_front_rear_mount` 归一化） | 统一前后/全深占位冲突校验并补并发测试 | PR-03 |
| C-08 | P2 | 待验证 | CMDB Service 按领域职责拆分 | 无循环依赖，全量回归通过 | PR-05 / PR-06 |
| F-10 | P2 | 待验证 | 前端巨型组件按业务职责拆分 | 无行为退化，组件测试通过 | PR-06 |

---

## 3. 原文补充追踪条目（初始待验证，随对应批次复现关闭）

| 追踪 ID | 原文章节 | 核查对象 | 验证状态 | 关闭条件 | 拟归属批次/PR |
|---|---|---|---|---|---|
| R-X01 | §2.3 | 更新参数范围、计算列写入、批量上限 | 待验证 | 复现后补充参数边界与批量上限校验，禁止客户端直写计算列 | W1/W2（PR-01/PR-03） |
| R-X02 | §2.3 | 批量授权连接复用、连接池耗尽、同站点鉴权去重 | **PR-01 已实现真正批量单连接复用+同站点鉴权去重**（`core/rbac.py` 透传外层 `conn` + `authorized_cache`，单测断言 0 次额外嵌套建连）；压测待 W2 | 批量接口复用单连接并按站点去重鉴权，压测无连接泄漏 | W1（PR-01） |
| R-X03 | §2.3 | 异常到 HTTP 状态映射、LIKE 通配符语义 | **PR-01 已关闭 `POST /api/racks` 403→500 吞并及 `validate-placement` 404 映射（PG 测试通过）**；LIKE 转义待 PR-05 | 400/403/404/409/422 映射一致，LIKE 特殊字符转义测试通过 | W1/W2（PR-01/PR-05） |
| R-X04 | §2.3 | 型号规格继承、功耗与 U 位统计、孤儿质量告警关闭和重开 | 待验证 | 复现核对后补单元与集成测试 | W2（PR-05） |
| R-X05 | §2.3 | 设备聚合和重复标量查询的实际开销 | 待验证 | 实测 SQL 次数与耗时，按需合并聚合 | W2（PR-05） |
| C-X01 | §3.3 | 动态 SQL 标识符白名单、站点和 VLAN CSV 单元格安全 | 待验证 | 标识符白名单化，CSV 公式注入转义测试通过 | W2（PR-04/PR-05） |
| C-X02 | §3.3 | 采集任务并发防重、旧表 VRF 外键与表级锁 | 待验证 | PG 并发防重与迁移锁影响测试通过 | W1/W2（PR-02/PR-04） |
| F-X01 | §4.3 | 拖拽失败时清理状态 | **已修复（`fbd2bae5`，TS 检查 0 错误）；组件端到端拖拽故障模拟待补** | `finally` 清理拖拽态，异常场景不卡死 | W2（PR-06） |
| F-X02 | §4.3 | StrictMode 下模型释放和状态更新 | 待验证 | StrictMode 双挂载不误释放共享资源或报状态告警 | W2（PR-06） |
| F-X03 | §4.3 | 设备索引请求长度和动态路径参数编码 | 待验证 | 长列表改用 POST/分页，路径参数统一 `encodeURIComponent` | W2（PR-06） |
| F-X04 | §4.3 | WebGL 上下文丢失降级、光标还原 | 待验证 | WebGL 丢失可降级 2D，光标状态正确恢复 | W2（PR-06） |

---

## 4. W3–W6 演进批次登记（底座、空间界面与光纤）

| 批次 | 拟归属 PR | 核心范围 | 关键证据与前置依赖 |
|---|---|---|---|
| W3 | PR-07 / PR-08 | 可嵌套 `locations` 位置树、存量机柜位置幂等回填、权威位置与旧 API 单向兼容投影 | 依赖 W1/W2 闭环；执行只读预审报告后再迁移 |
| W4 | PR-09 / PR-10 | 空间总览、机房 2D 布局编辑、`expected_revision` 并发保存、同布局 3D 消费（复用 `RackFleetOverview.tsx` E17） | 2D/3D 共用统一米制坐标转换与布局读模型 |
| W5 | PR-11 | 楼层/园区底图受控上传、比例尺校准、房间/建筑热区、立柱与壁挂机柜 | PNG/WebP 服务端重编码与站点权限下载 |
| W6 | PR-12 / PR-13 / PR-14 | `fiber_cables`/`cores`/`endpoints`/`connections`、有界正反向光路追踪（不改旧 `trace_odf_links` E12 语义）、监控/LLDP 关联 | 固定数据集验证正反向边序列、占用冲突、缺失端接与权限截断 |
## 5. 上轮状态复核（2026-11-30）

本轮完成代码与测试入口只读核查，未改生产代码，也未执行集成测试。

- **C-05 后台执行授权仍未关闭。** `POST /api/cmdb/interfaces/sync` 建立任务时保存发起范围；现有权限测试把 `run_job` 替换为空操作，因此没有覆盖 worker 实际执行。当前 `services.job_worker._execute_target` 对 CMDB CLI 任务直接按 `target_id` 调用采集服务；采集服务确认设备仍在线，但没有重新读取发起人身份和当前资源范围。排队期间权限撤销、账号停用或设备迁移的情形尚未防护或验收。实现要求是把稳定的发起人 ID 随任务保存，执行每个目标前重查用户状态、角色、目标设备归属并授权，失败时不得调用采集器。证据见 `backend/services/job_worker.py:_execute_target`、`backend/api/cmdb.py:api_trigger_cmdb_interface_sync`、`backend/tests/rackvision/test_pr02_cmdb_auth_and_sanitization.py:test_pr02_c05_cmdb_interface_sync_scope_isolation_and_job_reuse`。
- **C-01 出口核查范围已明确，任务结果仍待验。** `/api/cmdb/assets` 是 CMDB 资产明细列表，逐项经安全 DTO 投影，现有回归递归检查了响应密钥。CMDB 资产树仅返回汇总项。当前 CMDB router 没有资产详情或资产导出路由，资产列表不使用缓存。通用 `/api/assets` 列表和详情使用 `_sanitize_asset_item`。接口采集任务详情包含持久化目标结果，仍需对含哨兵凭据字段的任务结果响应做递归检查，才能关闭该项的任务结果范围。
- **PR-03 到 PR-05 状态未改变。** PR-03、PR-04、PR-05 仍有未提交修改，现有历史测试数字来自混合工作树。PR-03 尚未固定独立版本，也未重跑 W1 联合回归。PR-04 的真实 Redis、多 Worker 与真实 PostgreSQL 语句失败验收未执行。
- **测试运行情况。** 本轮使用隔离测试配置对应的收集命令成功收集 28 项测试。收集不执行测试体，未连接或验证 PostgreSQL。先前直接调用系统 Python 因未安装 pytest 失败，随后改用项目虚拟环境成功收集。
- **下一项工作。** 先完成 C-05 的 worker 执行时授权及撤权/归属变更负向测试，再补 C-01 任务结果递归脱敏证据；随后将 PR-03 固定成可审查版本并运行 W1 联合 PG 回归。所有结果按具体 SHA、命令和测试输出更新本表。

## 6. 本轮执行进展（2026-11-30）

本轮继续完成 C-05、C-01 的剩余验收，并推进 PR-04/05。测试使用 PostgreSQL 18.4 专用源库 `nexora_ci_contract`；每个用例由现有夹具创建独立数据库克隆。

- **W0 数据基线核实**：测试源库迁移账本为 347 条、最大版本 347，与当前固定代码中的 `m0347` 一致。安装部分唯一索引的 `indisvalid` 与 `indisready` 均为 true。此前记录的迁移版本 350 来源不明，不能代表这个测试库或部署目标。
- **W1 联合 PG 回归**：基线为 `c283b708`，当前工作树基准提交为 `4e356591`，另含未提交 PR-02 后续和 PR-03/04/05 改动。W0 harness、PR-01/02、PR-03 placement、资产/布局兼容和相关 vendor audit 共 **36 passed，0 failed，0 xfailed，584.74 秒**。这是合并工作树验证，PR-03 仍需独立固定提交后进行 PR 级验收。
- **C-05 补齐**：采集 worker 执行每个目标前重新读取发起人状态、角色、授权和目标设备归属。入队后撤权、停用或移出站点均确认没有调用采集器。通用 `/api/jobs` 列表也过滤不在当前查看范围内的 CMDB 任务。
- **C-01 补齐**：CMDB 资产列表、通用资产列表/详情及接口采集任务结果递归脱敏通过。CMDB 树只返回汇总，没有 CMDB 资产详情或导出路由，资产列表也不使用缓存。任务结果和事件的敏感字段/哨兵测试通过。
- **PR-04/05 兼容回归**：真实 PG 导入唯一约束失败回滚、并发防重、缓存服务、站点导入导出、真实 PG 查询异常后连接池复用、VLAN 查询 SQL 次数、接口别名、520 条质量汇总及相关兼容测试共 **26 passed，0 failed，292.12 秒**。Redis 冷却恢复仍用故障替身，真实 Redis 停启及多 worker 待验。
- **回归用例修正**：首轮发现 C-07 测试在异常注入后没有恢复替身，导致后续真实 SQL 错误断言被替身截获。已修复测试隔离，并重跑整组 26 项通过。

W1/W2 结果来自当前未提交工作树。PR-03/04/05 仍需拆分固定提交。PR-06 已开始修改公共轮询 Hook、CMDB 任务轮询和资产树加载。新增了轮询与资产树计数测试，但尚未运行前端测试或构建。当前改动只代表实现进度，不能据此关闭 F-01、F-02、F-03。

## 7. 本轮提交固定与 PR-06 / PR-03 闭环验收（2026-11-30）

- **本地提交固定（分支 `cabinet_odf_auth_pr01`，均未推送）**：
  - `6468b23d` — `fix(rack): unify placement lock protocol, rebind cleanup, and full-depth conflict checks (PR-03)`
  - `a7377bd9` — `fix(cmdb,jobs): enforce worker re-auth, job redaction, atomic site import, and query optimizations (PR-02/04/05)`
  - `dcd4a3aa` — `fix(frontend): add terminal-aware job polling, fix asset tree root count, and bound 3D texture cache (PR-06)`
- **PR-03 补测与 W0/PR-03 PG 验证**：
  - 在 [test_pr03_placement_transactions.py](../../backend/tests/rackvision/test_pr03_placement_transactions.py) 新增 `test_pr03_r07_update_device_type_bumps_affected_rack_layout_revision`（验证 `rack_service.update_device_type(power_watts=350)` 仅推进使用该型号机柜的 `layout_revision`）。
  - 执行命令：`PYTHONPATH=.;backend` + `DATABASE_URL=.../nexora_ci_contract` + `D:\netops\netsops-main\.venv\Scripts\python.exe -m pytest backend/tests/rackvision/test_pr03_placement_transactions.py backend/tests/rackvision/test_w0_p0_harness.py -v`
  - 实测结果：**15 passed，0 failed，0 xfailed（329.00 秒）**。
- **PR-06 实现与前端验证**：
  - 完成 `F-06`：[textures.ts](../../src/pages/RackManagement/Rack3D/utils/textures.ts) 将无界 `textureCache` 替换为有界 LRU（`DEFAULT_TEXTURE_CACHE_LIMIT=128`、命中刷新最近使用顺序、超限驱逐并调用 `dispose()`、导出 `clearTextureCache` / `getTextureCacheStats` / `setTextureCacheLimit`），新增 [textures.test.ts](../../src/pages/RackManagement/Rack3D/utils/textures.test.ts)。
  - 修正 [useJobPolling.test.tsx](../../src/hooks/useJobPolling.test.tsx) 在 `vi.useFakeTimers()` 下调用 `waitFor` 导致超时的测试写法（改用 `vi.advanceTimersByTimeAsync(0)`），并修复 [CmdbAssetManagementTab.tsx](../../src/pages/CmdbAssetManagementTab.tsx) 中 `loadAssets(signal?: AbortSignal)` 导致第 330 行无参刷新编译报错的缺陷。
  - 执行命令：`npx vitest run --config vitest.config.ts src/hooks/useJobPolling.test.tsx src/pages/cmdbAssetTree.test.ts src/pages/RackManagement/Rack3D/utils/textures.test.ts`（工作区 `node_modules` 以 gitignore 目录联接复用 `D:\netops\netsops-main\node_modules`，`package.json` 校验一致）。
  - Vitest 实测结果：**Test Files 3 passed (3)，Tests 7 passed (7)（1.91 秒）**。
  - TypeScript 检查（`npm run lint` / `tsc --noEmit`）：**PR-06 涉及文件 0 错误**；命令整体退出 1 仅因基线 `c283b708` 上 7 处与 PR-06 无关的历史类型错误（`src/pages/IPVlan/DeviceRoutingContextTab.tsx(473,47)`、`src/pages/RackManagement/components/DraggableDevice.tsx(71,30),(255,91)`、`src/pages/RackManagement/index.tsx(1091,15),(1975,31)`、`src/pages/RackManagement/Rack3D/gpuProfile.test.ts(6,67)`、`src/pages/RackManagement/Rack3D/roomSerialization.test.ts(139,22)`）。
- **尚未验证 / 待继续项**：
  - `C-04` 真实 Redis 服务停启及多 Worker 环境恢复测试；
  - W2 其余未验证项：`F-09`、`C-09`、`C-06`、`R-04`、`R-09`、`C-10`、`C-08`、`F-04`、`F-05`、`F-07`、`F-08`、`F-10` 及第 3 节补充追踪条目；
  - 下一演化批次 **W3 · 空间数据底座**（`PR-07` / `PR-08`：位置树 `locations` 与存量机柜只读预审/回填）。

## 8. W3 空间数据底座（PR-07 / PR-08）验收记录（2026-11-30）

- **本地提交固定**：`deababeb` — `feat(spatial): add nestable locations tree, idempotent rack backfill, and authoritative location_id API (W3 PR-07/08)`（未推送）。
- **交付范围**：
  - 迁移 [m0348_spatial_locations_foundation.py](../../backend/database/migrations/m0348_spatial_locations_foundation.py)：创建 `locations`（同站点唯一编码、`location_type` / `status` 约束、`ON DELETE RESTRICT`）、`spatial_change_log`、`rack_location_backfill_records`，并在 `racks` 幂等扩展 `location_id`、`mount_form`、`ip_rating`。
  - 服务 [location_service.py](../../backend/services/location_service.py)：实现树形查询、祖先/子孙遍历、`expected_revision` 409 冲突防护、防成环/防跨站点 `move_location`、引用限制删除、单向兼容字段投影（`floor`/`room`/`room_name`）、子孙汇总概览、只读预审及幂等回填（`dry_run=True` 基于 Savepoint 回滚）。
  - 兼容与路由：[rack_service.py](../../backend/services/rack_service.py)、[schemas.py](../../backend/schemas/schemas.py)、[racks.py](../../backend/api/racks.py)、[locations.py](../../backend/api/locations.py)、[main.py](../../backend/main.py)。
- **PostgreSQL 实测（`nexora_ci_contract`）**：
  - 执行命令：`PYTHONPATH=.;backend` + `DATABASE_URL=.../nexora_ci_contract` + `D:\netops\netsops-main\.venv\Scripts\python.exe -m pytest backend/tests/rackvision/test_w3_locations_and_backfill.py backend/tests/rackvision/test_w0_p0_harness.py backend/tests/rackvision/test_pr01_rack_odf_write_auth.py -v`
  - 首轮暴露并修复 `audit_rack_location_readiness` 在无 `odf_frames` 表时吞并 SQL 异常导致 PG 会话 `InFailedSqlTransaction` 的缺陷（改为先通过 `to_regclass('odf_frames')` / `sqlite_master` 探测）。
  - 重跑结果：**18 passed，0 failed，0 xfailed（344.90 秒）**。
- **下一步待执行**：
  - W4–W5 空间界面（`PR-09` / `PR-10` / `PR-11`：空间总览、`spatial_plans` 与 `spatial_layout_items`、2D/3D 同源坐标读模型与受控底图上传）；
  - W6 光纤台账与正反向光路追踪（`PR-12` / `PR-13` / `PR-14`）；
  - 以及 W2 剩余未验证条目（真实 Redis 停启/多 Worker 与其余 UI/性能优化项）。

## 9. W2 剩余高优 P1 收口验收（R-04 / R-09 / F-08 / F-X01，2026-11-30）

- **本地提交固定**：`fbd2bae5` — `fix(rack,cmdb): enforce catalog write scope (R-04), push quality scope to SQL (R-09), and harden credential reveal (F-08)`（未推送）。
- **关闭项与实现**：
  - `R-04`：[rack_scope_service.py](../../backend/services/rack_scope_service.py) 新增 `enforce_catalog_write`，并在 [racks.py](../../backend/api/racks.py) 的 `POST/PUT /api/rack-types` 与 `POST/PUT /api/device-types` 写入前调用（显式先透传 `HTTPException`），禁止租户/站点级受限操作员及无 rack 权限角色修改共享目录。
  - `R-09`：[rack_data_quality_service.py](../../backend/services/rack_data_quality_service.py) 将 `tenant_id` / `allowed_site_ids` 下推至 `_rack_scope_sql`（`EXISTS` 关联 `racks` + `sites`），[racks.py](../../backend/api/racks.py) `api_list_quality_issues` 不再调用 `rack_service.list_racks` 构造全量 `rack_ids` 列表。
  - `F-08`：新增 [useCredentialSecretReveal.ts](../../src/hooks/useCredentialSecretReveal.ts) 并接入 [CmdbManagementTab.tsx](../../src/pages/CmdbManagementTab.tsx)（请求序号校验 + `AbortController`、30s 自动遮蔽、切页/卸载立即清理）。
  - `F-X01`：[RackElevation.tsx](../../src/pages/RackManagement/components/RackElevation.tsx) 将 `handleDragEnd` 状态恢复纳入 `try / finally`。
- **实测结果**：
  - **PostgreSQL 实测（`nexora_ci_contract`）**：`D:\netops\netsops-main\.venv\Scripts\python.exe -m pytest backend/tests/rackvision/test_w2_p1_r04_r09_closure.py backend/tests/vendor_audit/test_pr05_query_performance_and_quality_summary.py -v` → **5 passed，0 failed（109.83 秒）**。
  - **Vitest 实测**：`npx vitest run --config vitest.config.ts src/hooks/useCredentialSecretReveal.test.tsx src/hooks/useJobPolling.test.tsx src/pages/cmdbAssetTree.test.ts src/pages/RackManagement/Rack3D/utils/textures.test.ts` → **Test Files 4 passed (4)，Tests 10 passed (10)（2.30 秒）**。
  - **TypeScript 检查（`npm run lint` / `tsc --noEmit`）**：本轮修改的 `useCredentialSecretReveal.*`、`CmdbManagementTab.tsx`、`RackElevation.tsx` 均 **0 错误**；命令退出 1 仍仅来自基线 7 处历史类型错误。
- **环境说明**：本机 `127.0.0.1:6379` 未运行 Redis 服务，故 `C-04` 真实 Redis 停启/多 Worker 验证留待预发环境补测；现已具备条件连续推进 **W4–W5（空间总览与 2D/3D 共用布局）→ W6（光纤与正反向光路追踪）**。

## 10. W4–W6 并行加速交付与合入验证（2026-11-30）

通过原生 Swarm 并行拆分为 3 个独立作者工作区 + 独立审核 `verifier` 后无冲突合入 `cabinet_odf_auth_pr01`（均未推送）：

- **合入提交**：
  - `4f718f65` — `feat(spatial): add W4-W5 spatial plans, 2D/3D layout engine, and background upload`（[m0349_spatial_plans_and_layouts.py](../../backend/database/migrations/m0349_spatial_plans_and_layouts.py)、[spatial_layout_service.py](../../backend/services/spatial_layout_service.py)、[spatial.py](../../backend/api/spatial.py)、[test_w4_w5_spatial_plans_and_backgrounds.py](../../backend/tests/rackvision/test_w4_w5_spatial_plans_and_backgrounds.py)）
  - `7c53fbf7` — `feat(rack): add W4-W5 shared 2D/3D spatial coordinates and 2D room editor`（[spatialCoordinates.ts](../../src/pages/RackManagement/spatialCoordinates.ts)、[spatialCoordinates.test.ts](../../src/pages/RackManagement/spatialCoordinates.test.ts)、[SpatialRoom2DEditor.tsx](../../src/pages/RackManagement/components/SpatialRoom2DEditor.tsx)）
  - `f686bc13` — `feat(fiber): implement W6 fiber resources, endpoint topology, and bidirectional optical tracing`（[m0350_fiber_resources_and_tracing.py](../../backend/database/migrations/m0350_fiber_resources_and_tracing.py)、[fiber_service.py](../../backend/services/fiber_service.py)、[fiber.py](../../backend/api/fiber.py)、[test_w6_fiber_and_optical_trace.py](../../backend/tests/rackvision/test_w6_fiber_and_optical_trace.py)）
  - 路由挂载：在 [main.py](../../backend/main.py) 正式挂载 `spatial_router` 与 `fiber_router`（`/api` 前缀）。
- **合入后联合实测**：
  - **PostgreSQL 实测（`nexora_ci_contract`）**：`D:\netops\netsops-main\.venv\Scripts\python.exe -m pytest backend/tests/rackvision/test_w4_w5_spatial_plans_and_backgrounds.py backend/tests/rackvision/test_w6_fiber_and_optical_trace.py backend/tests/rackvision/test_w0_p0_harness.py -v` → **19 passed，0 failed，0 xfailed（135.35 秒）**。
  - **Vitest 实测**：`npx vitest run --config vitest.config.ts src/pages/RackManagement/spatialCoordinates.test.ts src/hooks/useCredentialSecretReveal.test.tsx src/hooks/useJobPolling.test.tsx src/pages/cmdbAssetTree.test.ts src/pages/RackManagement/Rack3D/utils/textures.test.ts` → **Test Files 5 passed (5)，Tests 22 passed (22)（3.81 秒）**。
  - **TypeScript 检查（`npm run lint` / `tsc --noEmit`）**：所有 W2 / W4–W5 改动文件均 **0 错误**（整体命令退出 1 仅因基线 7 处历史类型错误）。
- **后续环境/扩展待补项**：
  - 预发真实 PostgreSQL 部署库迁移演练与账本核对（第 9 节）；
  - `C-04` 真实 Redis 停启/多 Worker 压测（本机未部署 Redis，用户已确认可忽略）；
  - 大样本性能基线测试（§10.1 50 柜 3D FPS、P95 延迟与剩余 W2 P2 拆分项）。

## 11. 机房管理 2D/3D 空间布局与光纤资源前端集成及浏览器端到端验证（2026-11-30）

- **本地提交固定**：`1888c02a` — `feat(rack,fiber): integrate Room Management 2D/3D spatial layout and fiber UI`（未推送）。
- **交付范围**：
  - 导航与标题：[navConfig.ts](../../src/components/AppSidebar/navConfig.ts)、[usePageTitle.ts](../../src/hooks/usePageTitle.ts) 将 `机柜管理` 统一更名为 `机房管理`（Room Management）。
  - 机房布局总控与新建流程：[index.tsx](../../src/pages/RackManagement/index.tsx) 接入 `机房布局(2D)`、`3D 机房`、`机柜布局(2D)`、`单机柜 3D`、`光纤资源` 模式切换；新增 `新增机房` 弹窗联动创建 `POST /api/locations` + `POST /api/spatial/plans` 并直达 2D 编辑器；`新增机柜` 支持 `location_id`、`mount_form`（`floor_standing`/`wall_mount`/`pillar_mount`/`outdoor_cabinet`）与 `ip_rating`。
  - 2D 空间编辑器与双击跳转：[SpatialRoom2DEditor.tsx](../../src/pages/RackManagement/components/SpatialRoom2DEditor.tsx) 新增 `+机柜`、`+空调`、`+电柜`、`+立柱` 一键放置，支持自动/手动绑定机柜实体并支持双击画布机柜跳转 `机柜布局(2D)`。
  - 3D 机房消费 2D 布局：[spatialCoordinates.ts](../../src/pages/RackManagement/spatialCoordinates.ts) 新增 `buildSpatial3DOverrides`，[RackFleetOverview.tsx](../../src/pages/RackManagement/Rack3D/RackFleetOverview.tsx) 根据已保存 2D 布局生成机柜姿态与 `crac`/`pdu`/`ups`/`odf` 设施，头部显示 `同步自 2D 布局`。
  - 机房/园区光纤管理：[FiberResourcePanel.tsx](../../src/pages/RackManagement/components/FiberResourcePanel.tsx) 接入 `/api/fiber/cables`、`/api/fiber/cables/{id}/cores`、`/api/fiber/endpoints`、`/api/fiber/connections` 与 `/api/fiber/trace`。
- **联调定位与修复**：
  - 浏览器 E2E 首轮暴露 `createRoomAndPlan` 调用 `POST /api/spatial/plans` 缺少 `site_id` 导致 HTTP 422（且异常提前中断 `loadSpatialCatalog()` 刷新）；已在 [index.tsx](../../src/pages/RackManagement/index.tsx) 补齐 `site_id` 与目录刷新保障并重测通过。
- **自动化与浏览器实测结果**：
  - **Vitest 实测（最终代码后）**：`npx vitest run --config vitest.config.ts src/pages/RackManagement/spatialCoordinates.test.ts src/hooks/useCredentialSecretReveal.test.tsx src/hooks/useJobPolling.test.tsx src/pages/cmdbAssetTree.test.ts src/pages/RackManagement/Rack3D/utils/textures.test.ts` → **Test Files 5 passed (5)，Tests 23 passed (23)**（`VITEST_EXIT=0`，含 `buildSpatial3DOverrides` 单测）。
  - **TypeScript 检查（`tsc --noEmit`，最终代码后）**：本次修改与新增的 8 个前端文件均 **0 新增错误**；整体仍仅剩基线 `c283b708` 上 7 处历史类型错误。
  - **真实浏览器 E2E（独立 Vite `5401` + FastAPI `15311` 对接隔离库 `nexora_ci_contract`）**：
    - 验证侧边栏 `机房管理` 与 `/cmdb/racks` 入口加载；
    - 验证 `新增机房`（`测试设备间-E2E-02`，`server_room`，`12×8m`）返回双 HTTP 200 并进入 2D 布局；
    - 验证 `新增机柜`（选中 `测试设备间-E2E-02`、`车间抱柱机柜 pillar_mount`、`IP54`）返回 HTTP 200；
    - 验证 2D 布局 `+机柜`/`+空调`/`+电柜`/`+立柱` 放置、绑定机柜实体、保存（HTTP 200，`rev v2`）及刷新页面后全部 4 类图元持久化；
    - 验证双击画布机柜跳转 `机柜布局(2D)` 并选中目标机柜；
    - 验证 `3D 机房` WebGL 渲染正常并显示 `同步自 2D 布局: 测试设备间-E2E-02`；
    - 验证 `光纤资源`（创建 `E2E-FIBER-01` 12 芯光缆、查看纤芯列表、新建双端物理点与跳纤连接、执行正向光路追踪返回 HTTP 200）。
    - 上述 E2E 流程期间 0 console/WebGL 报错，0 异常 4xx/5xx 请求（临时测试服务已在验证结束后关闭，未触碰 `netops` 业务库）。
