# 资源预留机制调研（PR07a）

- 依据：《Nexora 销售业务开通实施任务书 v1.1》第 10 节
- 基准：HEAD `4cc53f49`；静态阅读代码，未在运行库上验证
- 日期：2026-12-10
- 结论用途：决定 PR07 中每类资源采用 **自动预留 / 人工待确认 / 本期不支持** 哪种模式

## 1. 结论一览

| 资源 | 权威数据 | 已有预留/分配/释放接口 | 并发控制 | 过期语义 | PR07 采用模式 |
|---|---|---|---|---|---|
| IP 地址 | IPAM 地址表（m0003、m0008/m0009、m0308~m0311） | ✅ `allocate_next_address`、`reserve_address`（状态 `reserved`，支持 `expires_at`、幂等键）、`release_address`（状态 `released`，24 小时后可再分配，要求 `expected_revision`） | ✅ 修订号乐观锁 + 幂等键 | ✅ `expires_at`；释放后冷却 24 小时 | **自动预留** |
| DHCP 租约 | IPAM leases | ✅ 创建/更新 | 待确认 | ✅ 租约本身 | 本期不支持（专线开通不涉及） |
| 光纤芯 | `fiber_cores.status`（m0353：free / in_use / reserved / fault） | ⚠️ 有状态字段，但未发现"按工单预留/释放"的服务函数；现有接口是资源建档（cables、endpoints、connections、circuits） | 未发现行锁或修订号 | ❌ 无 | **人工待确认** |
| ODF 端口 | `odf_service`：`status` / `allocation_state`（occupied / reserved） | ⚠️ 只有按端口直接改状态的 PUT 和故障 PATCH，无预留语义 | 未确认 | ❌ 无 | **人工待确认** |
| 机柜 / U 位 | `rack_service` | ❌ 未发现预留接口 | 有父级锁（布局写入） | ❌ 无 | **人工待确认** |
| 设备端口 | 接口表（SNMP 发现） | ❌ 无"分配给业务"的状态 | — | — | **人工待确认**（工程核查填写，施工后由监控发现核实） |
| 骨干带宽 | ❌ 未发现容量表（无 `capacity_bps` 等字段） | ❌ | — | — | **本期不支持自动扣减**；网络核查只记录"人工评估 + 证据" |

## 2. 对 PR07 的具体要求

1. **IP 地址自动预留**：RC 通过领导审核后，按核查快照中的地址需求调用 `reserve_address`（带 `expires_at = 核查有效期`、幂等键 = `rc:{request_id}:{revision}:{seq}`），在 `business_resource_reservations` 记录 `reservation_ref = 地址 ID` 和修订号；取消、过期、核查失效时调用 `release_address(expected_revision=…)`；ACT 发布时把状态改为分配（`allocated`）。
2. **跨事务问题**：`reserve_address` 等函数自己开连接并提交，不能放进工单的同一个 PG 事务。按任务书 11.3 使用"持久化操作键 + 补偿记录"：先在工单事务内写 `business_resource_reservations(state='pending')`，提交后调用 IPAM，成功回写 `held`，失败回写 `failed` 并提示人工处理；清理任务按幂等键重试或释放。
3. **人工待确认类资源**（光纤芯、ODF 端口、机柜 U 位、设备端口）：核查步骤只记录候选资源和证据，UI 统一标"待确认（未锁定）"，不得显示为已预留；开工前由工程在系统外完成实际占用并在 `engineering_build` 阶段填写实际资源。
4. **骨干带宽**：不做自动扣减；网络核查表单必须填写评估结论和依据，SLA/容量承诺只按人工评估展示。

## 3. 后续可扩展（不在本期）

- 光纤芯 / ODF 端口已有 `reserved` 状态值，后续可补"按工单预留 + 修订号 + 过期"的服务函数，再切到自动预留。
- 骨干容量需要先建立容量权威表（链路容量、已分配、预留），再做原子扣减。

## 4. 待确认

- IPAM `expires_at` 到期后是否有后台任务自动回收（代码中看到字段，未确认清理任务），PR07 实施前需确认；若没有，由业务侧清理任务负责调用 `release_address`。
- ODF `status` 与 `allocation_state` 两个字段的关系，需要与维护 ODF 模块的同事确认。
