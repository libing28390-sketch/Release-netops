# Nexora 专线主动探测、NQA 采集与并发调度整改任务计划书

- **项目：** Nexora / Release-netops
- **日期：** 2026-12-08
- **审查基线：** `main @ 24b2f853bfd9bcb7bec1887ec8f82491a15bfea4`
- **目标规模：** 300 条起步，逐步扩展至 1,000 / 3,000 条专线
- **建议执行方式：** 分阶段实施，先修复 ICMP 运行环境，再改造调度、NQA 和健康判定
- **重要边界：** 本计划不要求修改 `.env`，不要求把非 Nexora 纳管的 Z 端设备强行纳入 CMDB

---

## 1. 项目背景与本次已确认的问题

### 1.1 现场验证结果

在生产后端容器 `nexora-netops` 中执行：

```bash
docker exec nexora-netops sh -lc '
command -v ping || echo "PING NOT FOUND"
id
ping -n -c 3 -W 1 127.0.0.1
'
```

实际结果：

- `command -v ping` 返回 `PING NOT FOUND`。
- 运行用户为 `uid=1000(netops) gid=1000(netops)`。
- 执行 Ping 返回 `ping: not found`。

因此，当前容器内的服务器侧 ICMP 探测缺少系统运行依赖。此时不能把 ICMP 探测结果解释为目标不可达，也不能把“探测命令不存在”归类成线路故障。

### 1.2 当前代码审查发现

审查基线中已确认：

1. 根目录 `Dockerfile` 使用 `python:3.11-slim` 作为后端运行镜像，APT 系统依赖列表没有安装 `iputils-ping`。
2. 镜像最后以非 root 用户 `netops` 运行。
3. `backend/services/outbound_probe_service.py` 的 `_probe_icmp()` 通过参数数组调用系统 `ping`，Linux 路径发送 5 个 Echo 请求，间隔 0.2 秒；配置源地址时使用 `-I`。
4. `backend/services/wan_line_probe_service.py` 当前默认采样周期为 60 秒，默认并发上限为 16，使用线程池执行探测上下文。
5. 公网出口探测服务当前使用最多 10 个线程；与 WAN 专线探测是独立并发池。
6. SNMP WAN 采集使用设备级快照复用，并通过 `asyncio.Semaphore(8)` 限制同时采集的设备数。
7. `backend/main.py` 中 WAN 探测、WAN SNMP 采集均按 60 秒调度，并使用单实例、合并错过任务及跨实例调度锁。
8. 这些限制并不等于全系统统一并发预算；不同任务池叠加后，主机、设备管理面和网络出口仍可能承受突发压力。
9. 当前 WAN 路径观察默认执行器存在 `unsupported` 情况。服务器 Ping 即使成功，也不能仅凭指定源 IP 就宣称探测经过了指定专线。
10. Playbook 中已有部分厂商 NQA / IP SLA 配置模板，但配置模板本身不代表已经具备完整的持续结果采集、批量轮询和 SLA 证据入库链路。

### 1.3 本次提交的已实施范围

本分支只实施最小且明确的运行依赖修复：

- 在后端运行镜像中安装 `iputils-ping`。
- 在 Docker 构建阶段增加 `command -v ping` 检查，避免未来镜像构建时漏装。
- 不修改 `.env`。
- 不直接给整个 Nexora Web 后端增加 `privileged: true` 或 `NET_RAW`。
- 不把后续分布式 Worker、NQA 结果采集等尚未开发的能力描述为已完成。

安装系统包不等于已经验证非 root 用户具备发包权限。镜像重建后仍必须执行本文的容器运行验证。

---

## 2. 总体目标与设计原则

### 2.1 监控职责分离

| 技术 | 主要职责 | 主要证据 | 不应单独证明 |
|---|---|---|---|
| SNMP | 纳管设备接口和流量 | Admin/Oper、入出速率、错误、丢弃、计数器 | 端到端业务可用 |
| NQA / IP SLA | 从指定网络设备发起链路质量测试 | RTT、丢包、抖动、测试成功率 | 未验证路径上的指定专线质量 |
| ICMP Ping | 验证探测执行点到目标的 IP 可达性 | Echo 成功数、丢包、RTT | 目标应用可用或必然经过指定 WAN |
| TCP / HTTP | 验证业务端口或应用层服务 | TCP 建连、HTTP 状态、应用响应 | 未验证路径上的专线 SLA |

### 2.2 双端与单端纳管原则

**双端纳管：**

- A、Z 两端均可通过 SNMP 获取接口状态及流量。
- A/Z 两端对应方向的流量需要在时间窗口一致的前提下相互印证。
- 单端采集失败、时间不同步、接口绑定失效时，不得宣称完成双端流量验证。

**单端纳管：**

- A 端通过 SNMP 采集本端设备和接口。
- A 端设备可执行 NQA 时，优先由 A 端发起到 Z 端 CE、远端网关或业务目标的探测。
- 若设备不支持或不能配置 NQA，可使用网络路径明确的独立探针执行 ICMP / TCP。
- Z 端不纳管时，不创建虚假的 Z 端 SNMP 样本。
- 只有 A 端 SNMP、没有有效远端探测时，只能报告 A 端接口状态；端到端状态为 `unknown`。

**路径证据原则：**

- Linux `ping -I <source-ip>` 只能说明请求绑定了源地址，不能自动证明流量经过指定接口、VRF 或专线。
- 服务器侧探测必须验证路由、出口接口和必要的网络命名空间 / VRF 约束。
- 无法验证路径时，结果标记为“探测成功，路径未验证”，不能作为指定线路 SLA 达标证据。
- 对需要严格指定路径的专线，优先使用 A 端设备原生 NQA / IP SLA，或部署在确定路由域中的专用 Probe Worker。

### 2.3 数据可信原则

- 探测工具不存在、权限不足、路由不明确，属于监控能力问题，不是线路 DOWN。
- 超时、目标拒绝、无路由、ACL 阻断等要使用不同错误码。
- 不把未执行的探测写成 100% 丢包。
- 不把历史成功值冒充实时成功值。
- 不把采集失败填充为零。
- 只有证据足够时才产生 `healthy` / `unavailable`；证据不足时使用 `unknown` / `partial`。

---

## 3. 总体目标架构

### 3.1 逻辑架构

```text
                     Nexora 控制面
                           |
                  统一探测任务调度器
                           |
               PostgreSQL 任务队列 / 租约
                           |
          +----------------+----------------+
          |                |                |
      Probe Worker 1  Probe Worker 2   Probe Worker N
          |                |                |
      ICMP / TCP       ICMP / TCP       ICMP / TCP
          |                |                |
          +----------------+----------------+
                           |
                     结果异步入库
                           |
              线路健康分析 / SLA / 告警
                           |
                  Grafana / Nexora UI

  A 端设备：SNMP 接口采集 + 原生 NQA / IP SLA
  Z 端设备：可纳管则 SNMP；不可纳管则仅作为远端探测目标
```

### 3.2 工作负载分离

| 工作负载 | 执行主体 | 并发控制边界 |
|---|---|---|
| SNMP 设备快照 | WAN SNMP Collector | 设备级并发、设备超时、设备复用 |
| 服务器侧 ICMP | Probe Worker | 全局、站点、租户、目标限流 |
| TCP / HTTP | Probe Worker | 全局及目标级限流 |
| NQA 测试执行 | A 端网络设备 | 设备实例数、测试频率、厂商能力 |
| NQA 结果读取 | NQA Collector | 每设备批量读取、会话并发上限 |
| 结果持久化 | Result Writer | 批量写入、幂等键、事务边界 |

---

## 4. 阶段 P0：修复 ICMP 运行依赖并完成容器验证

**优先级：P0；这是本次提交已经实施的代码变更及部署验收项。**

### 4.1 Docker 镜像依赖

文件：`Dockerfile`

任务：

1. 在 APT 系统依赖中增加 `iputils-ping`。
2. 保留 `--no-install-recommends`，不安装不必要的推荐包。
3. 在同一构建步骤中执行 `command -v ping`，构建阶段缺少命令时直接失败。
4. 不增加不必要的网络工具包；路径验证需要的 `iproute2` 应在对应阶段单独评估。
5. 不修改 Python requirements，因为 Ping 是操作系统二进制依赖，不是 Python 包。

### 4.2 非 root 权限验证

重建镜像后，以实际运行用户 `netops` 验证：

```bash
docker exec nexora-netops sh -lc '
set -eu
echo "===== ping binary ====="
command -v ping
ping -V

echo "===== runtime user ====="
id

echo "===== loopback ICMP ====="
ping -n -c 3 -W 1 127.0.0.1

echo "===== ping file capability ====="
getcap "$(command -v ping)" 2>/dev/null || true

echo "===== ping group range ====="
cat /proc/sys/net/ipv4/ping_group_range 2>/dev/null || true

echo "===== effective capabilities ====="
grep CapEff /proc/self/status
'
```

验收：

- Ping 命令存在。
- `ping -V` 可执行。
- 运行身份仍然是 `netops`，不得通过改为 root 绕过问题。
- Loopback Ping 成功。
- 若出现 `Operation not permitted`，进入权限专项排查；不得直接把整个后端改为 privileged。
- 在确认必要性后，优先为独立 Probe Worker 配置最小权限；只有确实需要时才增加 `NET_RAW`。
- 容器运行权限修复必须同时检查 Docker Engine、宿主机内核的 ICMP ping socket 策略以及镜像内 Ping 文件能力。

### 4.3 Docker 部署操作

普通 Docker Compose 部署：

```bash
docker compose build netops
docker compose up -d --no-deps --force-recreate netops
```

若启用了独立调度容器：

```bash
docker compose --profile split-scheduler up -d --no-deps --force-recreate netops-scheduler
```

说明：

- `netops-scheduler` 使用相同的 `nexora-netops` 镜像；镜像重建后需要重建运行中的调度容器。
- 如果部署中没有启用 `split-scheduler`，不要为了验证 Ping 而额外启用它。
- 不清理 PostgreSQL 数据卷，不执行数据清空操作。
- 不修改 `.env`。

### 4.4 探测错误分类

文件：`backend/services/outbound_probe_service.py`

建议增加或确认以下错误类型：

| 错误码 | 含义 | 对线路状态的影响 |
|---|---|---|
| `ICMP_TOOL_MISSING` | Ping 二进制不存在 | 监控能力不可用，不判线路故障 |
| `ICMP_PERMISSION_DENIED` | ICMP socket / raw socket 权限不足 | 监控能力不可用 |
| `SOURCE_BIND_UNSUPPORTED` | 源地址绑定不支持 | 本次路径探测无效 |
| `NETWORK_UNREACHABLE` | 执行点无路由 | 需判断探测执行点路由，不直接等同专线故障 |
| `CONNECT_TIMEOUT` | 目标无响应或超时 | 按连续失败和路径证据判断 |
| `PING_FAILED` | Ping 执行失败 | 保留具体退出码和 stderr |

增加单元测试，确保 `FileNotFoundError`、权限异常、超时、目标无响应不会全部落入同一个模糊错误。

---

## 5. 阶段 P1：统一探测任务模型与路径约束

**优先级：P1；P0 通过后实施。**

### 5.1 探测任务身份

每个探测任务至少要能唯一确定：

- tenant_id
- link_id
- probe_binding_id / context_id
- probe_type（ICMP / TCP / HTTP / NQA）
- source_endpoint / source_device
- source_ip
- source_interface（若适用）
- vrf / routing_domain（若适用）
- destination_ip
- route_mode
- interval_seconds
- timeout_ms
- packet_count
- enabled
- scheduled_at

先审查并复用现有 `wan_probe_bindings`、探测上下文和结果表；只有当前 schema 无法表达上述信息时才新增迁移，避免重复造表。

### 5.2 探测执行位置选择

按以下优先级选择执行位置：

1. **A 端设备原生 NQA / IP SLA：** 对指定 WAN 路径质量要求最高的线路优先采用。
2. **固定路由域的 Probe Worker：** Worker 位于正确的 VRF、网络命名空间或专用出口。
3. **Nexora 后端服务器：** 仅用于默认路由或已验证路由的普通可达性探测。

不能因为服务器能 Ping 通客户地址，就把结果归属到某条专线。

### 5.3 路径验证

文件重点：

- `backend/services/wan_line_probe_service.py`
- `backend/services/outbound_probe_service.py`

任务：

1. 完成当前路径观察执行器的真实能力检测。
2. 验证目标地址解析结果。
3. 验证配置源 IP 确实被执行器使用。
4. 验证路由选择和出口接口。
5. 对 VRF / 网络命名空间场景，验证执行上下文属于指定路由域。
6. 路径证据保存版本、时间和失效原因。
7. 设备路由变更、绑定变更、源地址变更后，使旧路径证据失效。
8. 无法证明路径时，结果只能标记为路径未验证。

注意：源 IP 绑定、路由查询和真实报文出口是三个不同层次；不能用其中一个代替全部验证。

---

## 6. 阶段 P1：探测调度、并发限流和任务队列

**优先级：P1；这是支持 1,000 / 3,000 条线路的核心工程任务。**

### 6.1 先修正容量统计口径

不能只统计线路条数，应统计启用的探测上下文数：

`N = enabled probe contexts`

一条线路可能有多个目标，例如：

- Z 端 CE 地址；
- 客户业务网关；
- 客户业务服务器；
- TCP 业务端口。

因此 3,000 条线路如果每条配置两个探测目标，实际就是 6,000 个探测上下文。

### 6.2 容量估算

平均所需并发：

```text
C_avg = N × T_p95 / I
```

其中：

- `N`：一个采样周期内需要执行的探测上下文数量；
- `T_p95`：实测单任务 P95 执行耗时（秒）；
- `I`：采样周期（秒）。

按 60 秒周期、一个目标/线路估算：

| 探测上下文 | P95 耗时 | 平均理论并发 | 建议初始全局并发 |
|---:|---:|---:|---:|
| 300 | 1.5 秒 | 8 | 16 |
| 1,000 | 1.5 秒 | 25 | 48 |
| 3,000 | 1.5 秒 | 75 | 128 |
| 3,000 | 2 秒 | 100 | 160 |

以上只是容量规划起点，不是承诺值。最终必须以实际 P95 / P99、超时分布、容器 CPU、宿主机网络能力和目标设备承载能力校准。

如果每条线路配置两个目标，任务数翻倍，容量也要重新计算。

当前 Ping 每个上下文发送 5 个 Echo 包。若 3,000 个上下文每 60 秒执行一次，平均约为：

`3,000 × 5 ÷ 60 = 250 Echo packets/second`

这还没有计入重试、多个目标及 NQA 流量。必须通过时间抖动均匀分布，不能让所有目标在每分钟边界同时发包。

### 6.3 任务队列设计

优先使用 PostgreSQL 作为持久化任务队列，利用 `FOR UPDATE SKIP LOCKED` 避免多个 Worker 重复领取任务。

任务记录建议包含：

- task_id（唯一 ID）
- idempotency_key
- tenant_id / site_id / link_id
- probe_binding_id
- scheduled_at
- priority
- status
- worker_id
- lease_until
- attempt_count
- started_at / finished_at
- timeout_ms
- error_code
- result_ref / result_payload

任务状态：

`pending → running → success / failed / expired`

必须实现：

1. Worker 领取任务时写入租约。
2. Worker 崩溃或租约超时后，任务可安全重新领取。
3. 同一个采样槽位使用幂等键，避免重复写入。
4. 任务超时后释放并发槽位。
5. 失败任务不能无限立即重试。
6. 结果写入失败时可重试，但不得重复生成多条有效样本。
7. 任务积压超过采样周期时，优先丢弃过期的旧槽位或合并策略，不允许无限积压追赶历史任务。

### 6.4 全局并发预算

建议设置四级限流：

| 层级 | 目的 |
|---|---|
| 全局 | 限制所有 Worker 的总并发 |
| 站点 | 防止单个机房出口被打满 |
| 租户 | 避免一个客户占满探测资源 |
| 目标 / 设备 | 防止单个目标或设备承受过密探测 |

不能简单地给每个 Worker 配置 128 并发。若运行 4 个 Worker，每个 128 并发，实际就变成 512 并发。

建议首期部署：

- 1 个 Probe Worker；
- 全局并发 16～32；
- 观察队列积压和 P95；
- 逐步扩展到 2～4 个 Worker；
- 目标总并发 128～160 时，必须由全局预算统一控制。

### 6.5 时间分散与优先级

1. 将 60 秒窗口切分成多个调度桶。
2. 对每个 probe_binding_id 使用确定性偏移，避免每分钟同时触发。
3. 高优先级线路可以更快进入队列，但不能绕过全局限流。
4. 同一个目标的探测间隔不得短于配置下限。
5. 对同一设备的 NQA 结果读取进行合并。
6. 设备离线或目标连续失败时采用退避，防止故障时产生探测风暴。

### 6.6 结果异步入库

- Worker 执行完成立即返回结果。
- Result Writer 批量持久化。
- 探测执行不等待其他线路全部结束。
- 采集执行时间与数据库入库时间分开记录。
- 保存 scheduled_at、started_at、finished_at、sampled_at、persisted_at。
- 数据库失败不允许悄悄丢弃样本。

---

## 7. 阶段 P1：NQA / IP SLA 设备原生探测与结果采集

**优先级：P1。**

### 7.1 基本原则

NQA / IP SLA 优先在 A 端纳管设备上创建持续运行的测试实例。

不建议每个采样周期都：

1. SSH 登录设备；
2. 临时创建一次测试；
3. 执行 Ping；
4. 删除测试；
5. 再登录下一台设备。

建议采用：

- 首次配置或配置变更时创建测试实例；
- 设备持续执行探测；
- Nexora 按设备批量读取结果；
- 统一将结果映射到线路及探测绑定；
- 设备配置变更时校验实例状态和绑定版本。

### 7.2 厂商适配层

按厂商、OS 版本、设备型号定义能力矩阵：

| 能力 | Huawei | Cisco |
|---|---|---|
| ICMP NQA / IP SLA | 按型号和版本验证 | 按型号和版本验证 |
| RTT | 需验证 | 需验证 |
| 丢包 | 需验证 | 需验证 |
| Jitter | 按测试类型验证 | 按测试类型验证 |
| SNMP MIB 读取 | 按 MIB 支持情况验证 | 按 MIB 支持情况验证 |
| CLI 批量读取 | 适配器实现 | 适配器实现 |

不能把某个型号支持的命令直接视为全系列支持。

华为 CloudEngine V300 的配置适配需要遵循 candidate / active 区分，配置提交后执行 `commit`，并读取 active 状态验证生效；不能只检查 candidate 配置。

### 7.3 结果采集

优先级：

1. 支持的 NQA / IP SLA SNMP MIB：优先批量采集。
2. 不支持 MIB 的设备：每台设备复用一个 SSH 会话，批量读取多个测试实例。
3. 不得按每条线路单独创建 SSH 会话。
4. 读取失败记录为 NQA 采集失败，不得解释成 100% 丢包。
5. 保存测试实例 ID、设备 ID、目标地址、测试类型、配置版本、采样时间和结果来源。

### 7.4 NQA 资源保护

- 每台设备设置最大测试实例数。
- 每种测试类型设置最小周期。
- 配置变更采用幂等操作。
- 测试实例异常时先诊断，不无限重复创建。
- 删除实例前确认其绑定关系和引用线路。
- 不支持的设备明确显示“不支持”，不伪造 NQA 指标。

---

## 8. 阶段 P1：与 SNMP 双端同步采样及线路健康判定关联

**优先级：P1；与专线监控数据可信度直接相关。**

### 8.1 SNMP A/Z 双端时间

每个线路采样窗口需要区分：

- scheduled_at：计划采样时间；
- collection_started_at：真实采集开始；
- collection_finished_at：真实采集结束；
- sampled_at：估算采样时刻；
- persisted_at：实际入库时间。

A、Z 两端分别记录真实时间，不能在所有设备采集完成后统一赋值同一个时间戳。

### 8.2 速率计算窗口

流量速率是两个 Counter 样本差值计算出来的，不仅要比较当前采样时间，还要比较：

- 本次窗口起点；
- 本次窗口终点；
- A/Z 对应方向；
- 计数器是否重置；
- ifIndex / 接口绑定是否变化。

建议初始时间偏差：

| A/Z 采样偏差 | 处理 |
|---|---|
| ≤2 秒 | 理想同步 |
| 2～5 秒 | 可记录并谨慎比较 |
| ＞5 秒 | 不参与双端同步流量判定 |

阈值需通过现场采集耗时压测调整。

### 8.3 双端流量方向

必须明确：

- A 出 → Z 入；
- Z 出 → A 入。

不能把 A 上行与 Z 上行简单比较。

不要求两个方向都必须有流量。单方向业务正常时，只要对应方向的两端证据能相互印证即可。

### 8.4 健康状态分离

至少分别输出：

- interface_health
- traffic_health
- link_quality
- connectivity_health
- service_health
- monitoring_coverage
- data_quality
- path_verified

当 Z 端不纳管时，不生成双端 SNMP 健康结论；通过 A 端 NQA / ICMP 获得的结果应标明探测执行点、目标及路径验证状态。

---

## 9. 阶段 P2：可观测性、Grafana 与前端

**优先级：P2。**

### 9.1 Worker 与队列指标

建议增加：

- probe_queue_pending
- probe_queue_running
- probe_queue_expired
- probe_queue_oldest_age_seconds
- probe_worker_active
- probe_tasks_scheduled_total
- probe_tasks_completed_total
- probe_tasks_failed_total
- probe_execution_duration_seconds（直方图）
- probe_schedule_lag_seconds
- probe_persist_failures_total

### 9.2 ICMP 能力指标

建议增加：

- icmp_binary_available
- icmp_execution_permission
- icmp_probe_success_total
- icmp_probe_timeout_total
- icmp_probe_error_total
- icmp_probe_duration_seconds

### 9.3 NQA 指标

建议增加：

- nqa_instance_configured
- nqa_instance_running
- nqa_result_collection_success
- nqa_result_age_seconds
- nqa_result_latency_ms
- nqa_packet_loss_percent
- nqa_jitter_ms
- nqa_unsupported_total

### 9.4 标签和基数控制

- Prometheus / VictoriaMetrics 指标不得默认把每个目标 IP、每条线路 ID 作为无限增长的高基数标签。
- 线路级明细放在 PostgreSQL 和 Nexora 详情页。
- 聚合指标按状态、探测类型、站点等有限维度汇总。
- 告警必须区分“线路异常”和“监控系统自身异常”。

### 9.5 页面展示

线路详情页分为：

1. 接口与流量；
2. NQA 链路质量；
3. ICMP 连通性；
4. 业务 TCP / HTTP；
5. 采集质量与时间同步；
6. 监控覆盖率；
7. 最近故障及证据。

展示“探测成功，路径未验证”时，不显示为“专线 SLA 正常”。

---

## 10. 测试计划与验收标准

### 10.1 单元测试

| 测试 | 预期 |
|---|---|
| Ping 二进制缺失 | 返回明确工具缺失错误 |
| Ping 权限不足 | 返回权限错误，不判线路 DOWN |
| Ping 超时 | 保留真实超时和已发送包数 |
| Ping 成功 | 解析 RTT、发送数、接收数、丢包 |
| 非法包计数 | 不接受接收数大于发送数 |
| 指定源地址 | 只有实际确认使用源地址才算绑定成功 |
| 不支持路由模式 | 返回 unsupported，不降级为默认路由 |
| 任务重复领取 | 幂等键阻止重复有效样本 |
| Worker 租约过期 | 任务可重新领取 |
| 多租户并发 | 不发生跨租户任务或结果串用 |

### 10.2 容器集成测试

在真实 Docker 镜像中执行：

- `command -v ping`；
- `ping -V`；
- `id`；
- `ping 127.0.0.1`；
- 到受控测试目标的 Ping；
- 指定源地址测试；
- 权限不足场景；
- 网络不可达场景。

必须以 UID 1000 的 `netops` 用户验证，不能只在 Docker build 的 root 阶段验证。

### 10.3 NQA 实验室测试

至少覆盖：

- Huawei CE；
- Cisco 路由器；
- A/Z 双端纳管；
- A 端纳管、Z 端非纳管；
- 目标允许 ICMP；
- 目标禁止 ICMP；
- 专线接口断开；
- 路由切换；
- NQA 实例停止；
- NQA 结果读取失败；
- 配置提交后实例实际运行状态。

### 10.4 并发压力测试

按探测上下文数执行：

| 规模 | 目标 |
|---|---|
| 300 | 基线性能及功能验证 |
| 1,000 | 验证队列、限流和数据完整性 |
| 3,000 | 验证扩展能力和采样周期稳定性 |
| 6,000 | 模拟每条线路两个探测目标的扩展场景 |

必须记录：

- 实际完成任务数；
- P50 / P95 / P99 执行耗时；
- 调度延迟；
- 队列最大积压；
- 超时率；
- 重试率；
- CPU / 内存；
- ICMP 每秒发包量；
- 数据库写入耗时；
- 结果完整率；
- 是否出现重复或跨租户结果。

### 10.5 建议验收门槛

以 3,000 个启用探测上下文、60 秒周期、一个目标/上下文作为首轮目标：

1. 在实测 P95 耗时满足容量假设的前提下，至少 99% 的任务在采样窗口内完成。
2. 不允许队列连续多个周期无界积压。
3. 不允许同一个任务槽位产生重复有效样本。
4. 任务执行失败与线路故障必须区分。
5. Worker 退出后任务能够在租约超时后恢复。
6. 任一租户不得独占全部探测并发。
7. 探测流量不能形成明显的分钟边界突发。
8. NQA 和 ICMP 结果必须带有来源、目标和采样时间。
9. 未验证路径的结果不能进入指定专线 SLA 达标计算。
10. PostgreSQL 迁移、回滚和数据保留策略必须通过测试。

以上门槛是建议验收目标，必须在测试环境中测量后确认，不是对当前服务器性能的保证。

---

## 11. 部署与灰度实施顺序

### 第一步：合并本次 ICMP 依赖修复

- 合并本分支 Dockerfile 修改。
- CI 构建镜像。
- 先在测试环境重建后端容器。
- 以 netops 用户执行 Ping。
- 验证权限、源地址绑定及实际目标路由。

### 第二步：小规模启用

- 选择 10～30 条测试线路。
- 每条线路先配置一个明确的远端目标。
- 对比 A 端 NQA 与服务器侧 ICMP。
- 检查路径是否一致。
- 观察 24 小时结果完整性。

### 第三步：扩展至 300 条

- 初始全局并发 16～32。
- 打开队列和 Worker 指标。
- 验证采样窗口和任务完成率。
- 调整超时、周期和时间抖动。

### 第四步：扩展至 1,000 条

- 启用独立 Probe Worker。
- 全局并发建议从 48 开始压测。
- 检查站点、租户公平性。
- 评估数据库批量写入。

### 第五步：扩展至 3,000 条

- 根据实测 P95 逐步扩展至 128～160 全局并发。
- 增加 Worker 数量，而不是无限增加单容器线程。
- 验证多目标场景。
- 验证 NQA 设备实例上限和读取开销。
- 通过压力测试后再正式启用。

---

## 12. 回滚与故障保护

### 12.1 Ping 依赖回滚

若新镜像引入意外问题：

- 回滚 Dockerfile 对应提交；
- 重新构建并部署上一个已验证镜像；
- 服务器侧 ICMP 标记为能力不可用；
- 不把工具缺失解释为线路故障。

### 12.2 Worker 回滚

- 停止新增 Worker；
- 保留任务结果；
- 暂停新任务分配；
- 允许运行中任务完成或租约超时；
- 恢复单 Worker 模式；
- 不删除历史探测样本。

### 12.3 NQA 回滚

- 暂停新的 NQA 配置下发；
- 不自动批量删除现有设备实例；
- 逐设备核对配置与线路绑定；
- 保留最近有效结果，并明确数据年龄；
- 必要时将 NQA 状态标记为未知。

---

## 13. 本次交付清单

| 交付物 | 内容 | 状态 |
|---|---|---|
| Dockerfile | 安装 `iputils-ping` 并在构建时检查命令存在 | 本分支实施 |
| 容器运行验证 | netops 非 root 用户真实执行 Ping | 待部署验证 |
| ICMP 能力诊断 | 缺少工具、权限、路由分别报错 | 待开发 |
| 路径验证 | 源地址、出口、VRF / 路由域证据 | 待开发 |
| 探测任务队列 | PostgreSQL 任务、租约、幂等 | 待开发 |
| Probe Worker | 独立部署、全局并发预算 | 待开发 |
| NQA Collector | 设备原生实例、批量读取、结果入库 | 待开发 |
| 双端同步采样 | A/Z 实际采样时间和速率窗口 | 待开发 |
| 健康判定 | 单端 / 双端、路径、覆盖率和数据质量 | 待开发 |
| Grafana | 队列、执行耗时、成功率、NQA 指标 | 待开发 |
| 压力测试报告 | 300 / 1,000 / 3,000 / 6,000 上下文 | 待测试 |

---

## 14. 最终实施原则

1. **先保证每次探测真的执行了，再讨论并发规模。**
2. **先验证探测走哪条路，再把结果归属到哪条专线。**
3. **SNMP、NQA、ICMP 各自提供证据，不互相冒充。**
4. **NQA 尽量由 A 端设备持续执行，Nexora 批量读取结果。**
5. **服务器 Ping 采用独立 Worker、任务队列和全局限流。**
6. **双端 SNMP 数据必须保留真实采样时间和可比较的速率窗口。**
7. **非纳管 Z 端不伪造 SNMP 数据；缺少远端证据时端到端状态为未知。**
8. **监控系统自身异常不得触发线路故障误报。**
9. **所有改造以 PostgreSQL 为目标数据库，不引入 SQLite 运行路径。**
10. **不修改 `.env`，不使用 privileged 容器作为默认解决方案。**

最终交付目标不是单纯让 Ping 命令能够运行，而是让 Nexora 在 3,000 条以上专线规模下，能够稳定、可解释、可追溯地执行主动探测，并且不因监控系统自身的资源瓶颈误判线路健康状态。
