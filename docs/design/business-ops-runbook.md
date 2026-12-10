# 业务运营（销售开通）上线与操作手册

适用：本次整改（PR00~PR09），依据《Nexora 销售业务开通实施任务书 v1.1》。所有接口前缀 `/api`。

## 1. 新增迁移（按顺序，均只扩展、不删列）

| 版本 | 内容 |
|---|---|
| m0373 | 审计事件：tenant_id、ip_source、user_agent、actor_original_id、occurred_at 及索引 |
| m0374 | 登录票据表 `auth_login_tickets`（MFA 临时令牌、验证码，跨 worker 共享） |
| m0375 | 客户表、`wan_services` 客户/签约带宽/交付状态、销售归属表（只追加） |
| m0376 | 探测目标用途与绑定、私网探测策略表、默认目标一次性补齐 |
| m0377 | 业务路径证据来源登记、证据幂等键 |
| m0378 | 服务请求多阶段流程（模板、步骤、关联、幂等、编号） |
| m0379 | 资源核查结果、资源预留台账 |
| m0380 | 开通单 → 交付业务映射 |

上线前：备份数据库并做一次恢复演练；在测试库上跑一遍迁移。回滚优先回退应用版本并关闭销售入口（见 2），新表保留，不 drop。

## 2. 开关与账号

1. 管理员在"平台管理 → 业务归属"勾选"开放销售入口"（`PUT /business/settings {"enabled": true}`）。关闭时销售接口返回 403，管理员接口不受影响。
2. "用户管理"新建账号，账号类型选"销售人员"或"业务人员（核查/审核）"。这两类账号只能进入业务运营门户，访问其他任何接口都返回 403。
3. 网络资源、工程、商务、领导、网络实施、验收人员可以是运维账号（Operator）或业务人员账号；把他们加入对应的工单责任组（`ticket_assignment_groups`）。

## 3. 发布流程模板（管理员）

`POST /business/workflow-templates`，发布后不可修改，改动请再发布新版本（已提交的工单保持原版本）。

资源核查示例：

```json
{"template_key": "resource_check", "name": "资源核查", "business_kind": "resource_check", "steps": [
  {"step_key": "network_check", "ordinal": 1, "action_kind": "check", "group_id": "<网络资源组>"},
  {"step_key": "engineering_check", "ordinal": 2, "action_kind": "check", "group_id": "<工程组>", "allowed_return_step": "network_check"},
  {"step_key": "leader_approval", "ordinal": 3, "action_kind": "approve", "group_id": "<领导组>"}
]}
```

开通实施示例（步骤键 `network_config` 与验收类步骤有业务校验）：

```json
{"template_key": "activation", "name": "开通实施", "business_kind": "activation", "steps": [
  {"step_key": "commercial_review", "ordinal": 1, "action_kind": "approve", "group_id": "<商务组>"},
  {"step_key": "engineering_build", "ordinal": 2, "action_kind": "execute", "group_id": "<工程组>"},
  {"step_key": "network_config", "ordinal": 3, "action_kind": "execute", "group_id": "<网络实施组>"},
  {"step_key": "acceptance", "ordinal": 4, "action_kind": "accept", "group_id": "<验收组>", "allowed_return_step": "network_config"},
  {"step_key": "commercial_archive", "ordinal": 5, "action_kind": "archive", "group_id": "<商务组>", "required_fields": ["archive_no"]}
]}
```

规则：申请人不能处理自己的单；同一人不能既实施又验收；退回、拒绝、撤回必须写原因。

## 4. 日常流程

1. 销售在门户"业务工单 → 新建资源核查"提交。
2. 各组在"业务待办"（控制台）或门户处理。领导最后一步可填 `decision: conditional` 与 `conditions`，有条件通过需审批组确认（`POST /business/resource-checks/{id}/conditions-met`）后才可开通。默认有效期 30 天，可在领导步骤结果里填 `valid_days`。
3. 核查组可登记预留（`POST /business/resource-checks/{id}/reservations`）。IP 地址自动在 IPAM 预留；其他资源为"人工待确认"，不代表已锁定。
4. 销售在已通过的核查详情点"发起开通"。
5. 网络配置步骤：关联正式变更单（`POST /business/activations/{id}/change-orders`），变更单全部完成后才能通过；纯运营商交付填写 `no_device_change: true` 与 `manual_evidence`。可在结果里填 `link_ids` 指定承载线路。
6. 验收步骤结果必须有 `test_report_ref`。
7. 商务归档通过后自动发布到专线中心，销售在"我的线路"看到该业务。监控初始为"监控未配置"。

## 5. 线路质量（销售可见）

管理员为业务登记证据来源：`POST /business/services/{id}/evidence-sources`，`source_kind` 为 `line_probe`（平台线路探测的 context_id）或 `nqa`（设备 NQA 绑定 ID），并声明 `path_scope`（ce_pe / ce_ce / end_to_end）。只能登记属于该业务成员线路的来源。定时任务每分钟投影一次；业务配置版本变化后需重新登记。

## 6. 私网探测目标

环境变量 `OUTBOUND_PROBE_ALLOW_PRIVATE_NETWORKS=true` 是总开关；开关内还需管理员批准网段：`POST /monitoring/probe-destination-policies`（IPv4 至少 /16，可设到期）。云元数据、环回、链路本地、组播永远拒绝。

## 7. 可信来源 IP

后端只在直连方是可信代理时才读取 `X-Forwarded-For`。默认信任环回和 Compose 中的 `nginx` / `nexora-nginx` 服务；其他代理通过 `NEXORA_TRUSTED_PROXY_CIDRS`（逗号分隔 CIDR）配置，不支持 `*`。上线后请在审计日志里确认来源 IP 显示的是真实客户端地址。

## 8. 定时任务

| 任务 | 周期 | 作用 |
|---|---|---|
| `wan_service_evidence_projection` | 1 分钟 | 把已登记来源的新样本投影为业务路径证据 |
| `business_reservation_expiry` | 5 分钟 | 过期的未使用预留置为 expired，并补偿释放 IPAM 预留 |
