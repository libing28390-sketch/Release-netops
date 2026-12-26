# Asset / DCIM 试点私有化部署与降配运维手册

本手册面向实施与运维人员，说明如何在同一套统一 Nexora 发行镜像下，使用 `docker-compose.pilot.yml` 和 `nginx/nginx.pilot.conf` 部署无监控栈、无 AI、无远程桌面、无设备管理网出口的最小化资产 / DCIM 试点实例。

## 1. 试点依赖图

```text
Client (HTTPS :443 / HTTP :80)
  └── nginx (default + pilot_internal)  [nginx/nginx.pilot.conf]
        └── netops:8003 (pilot_internal)
              ├── db:5432 (PostgreSQL, nexora-pgdata)
              ├── redis:6379 (internal ACL cache, nexora-redis-data)
              ├── [optional profile: split-scheduler] netops-scheduler:8004 (RUN_SCHEDULER=1)
              └── [optional profile: object-storage]  seaweedfs:8333 (nexora-seaweedfs-data)
```

- **核心常驻服务（无 profile）**：`db`、`redis`、`netops`、`nginx`。
- **可选扩展（按需启用）**：
  - `--profile split-scheduler`：独立调度容器 `netops-scheduler`（`netops` 置 `NETOPS_WEB_RUN_SCHEDULER=0`）。
  - `--profile object-storage`：单节点对象存储 `seaweedfs`（仅当 `STORAGE_BACKEND=s3` 时启用）。
- **明确不启动的服务**：监控/时序（`victoriametrics`、`snmp-exporter`、`postgres-exporter`、`vmagent`、`cadvisor`、`docker-socket-proxy`、`grafana`）、采集与探活（`telemetry-vmagent`、`telemetry-collector`、`wan-probe-worker`）、告警异步 Worker（`alert-notify-worker`）、AI/向量边车（`embedding-sidecar`）、远程桌面（`guacamole`、`guacd`）及 `librenms*`。

## 2. 最小网络与离线出口策略

- `db`、`redis`、`netops`、`netops-scheduler`、`seaweedfs` 仅接入 `pilot_internal`（`internal: true`），无默认外网路由，也不发布宿主机数据库或 Redis 端口。
- 仅 `nginx` 同时接入 `default` 与 `pilot_internal`，对外暴露 `80` / `443`。
- 试点容器强制注入：`NEXORA_DEPLOY_MODE=pilot`、`NEXORA_OFFLINE_MODE=1`、`NEXORA_LICENSE_PATH=/app/data/license.lic`、`AI_ENABLED=0`、`EXTERNAL_AI_ENABLED=0`、`AI_KILL_SWITCH=1`、`AI_SEMANTIC_EMBEDDING_PROVIDER=none`、`TELEMETRY_EMBEDDED_RECEIVER=0`、`ALERT_NOTIFICATION_CELERY_ENABLED=0`、`MONITORING_METRIC_BACKEND=native`。
- **禁止配置**：不挂载设备管理网段、不配置外部 LLM 提供方地址或出站代理；`nginx/nginx.pilot.conf` 仅反向代理 `/api/` 到 `netops:8003`，对 `/grafana/`、`/guacamole/`、`/librenms/`、`/metrics` 直接返回 `404`。
- 地图底图与 3D 机柜/设备模型（`.glb` / `.gltf` / `.ktx2` / `.basis`）均由本地 `/usr/share/nginx/html`（`nexora-dist` 卷）提供，不依赖公网 CDN。
- `scripts/sync-frontend-dist.sh` 在 `NEXORA_DEPLOY_MODE=pilot` 或 `NEXORA_OFFLINE_MODE=1` 下跳过监控默认配置初始化、SNMP 运行时规范化及嵌入式 Telemetry gRPC 接收器，无需挂载任何监控或采集卷。

## 3. 全新空库安装与授权激活

### 3.1 联网构建或离线启动

```bash
# 联网环境（构建统一镜像并以试点模式启动）
bash scripts/deploy-docker.sh install --mode pilot [deployment-dir]

# 离线环境（导入镜像包后直接启动，不拉取、不构建）
bash scripts/deploy-docker.sh load-images --mode pilot nexora-pilot-images.tar.gz
bash scripts/deploy-docker.sh start-offline --mode pilot
```

也可以通过环境变量切换模式：`NEXORA_DEPLOY_MODE=pilot`。脚本会在启动前后自动拒绝监控/AI/远程桌面等非试点 sidecar，且不执行 PostgreSQL exporter 角色初始化、`vmagent` 补启动或 Grafana 旧看板清理。

### 3.2 空库激活流程（`minimal_recovery`）

1. 所有全新空库安装默认进入 `minimal_recovery` 状态，不会自动开放 30 天全功能试用。
2. 管理员登录系统后，前往 **设置 → License**（或调用需管理员鉴权的 `GET /api/system/license`）获取自动派生的机器码并提交给厂商签发匹配证书。
3. 导入证书（二选一）：
   - **在线/界面或 API 激活**：调用 `POST /api/system/license/activate`（管理员鉴权），请求体为 `{"license_content": "<signed license content>"}`（可选 `enable_modules` 列表）。
   - **文件部署**：将签发文件写入宿主机挂载的 `/app/data/license.lic`（由 `NEXORA_LICENSE_PATH=/app/data/license.lic` 指定），并在界面刷新或重启 `netops` 完成校验。
4. 生产受保护发行包严格忽略宿主机环境变量注入的机器码覆盖或试用锚点旁路开关，请勿尝试通过 `.env` 改写授权校验结果。

## 4. 独立调度模式（Split-Scheduler）

高并发场景或需要将平台维护任务与 Web API 隔离时启用 `split-scheduler`：

```bash
# 通过部署脚本
bash scripts/deploy-docker.sh start-offline --mode pilot --split-scheduler
# 或等价环境变量
NEXORA_DEPLOY_MODE=pilot NEXORA_SPLIT_SCHEDULER=1 bash scripts/deploy-docker.sh update [deployment-dir]

# 直接使用 Compose
NETOPS_WEB_RUN_SCHEDULER=0 docker compose -f docker-compose.pilot.yml --profile split-scheduler up -d
```

- `netops`：`RUN_SCHEDULER=0`（经 `NETOPS_WEB_RUN_SCHEDULER=0` 注入），仅处理 HTTP `/api/` 请求（端口 `8003`）。
- `netops-scheduler`：`RUN_SCHEDULER=1`、`WORKERS=1`、`PORT=8004`（仅内部健康检查 `http://127.0.0.1:8004/api/health/live`）。
- 切换前先确认只有一个进程持有调度租约；不得在 `netops` 与 `netops-scheduler` 之间同时保留冲突的任务状态。

## 5. v1 升级与存量降配（Collector Drain）

### 5.1 升级边界

- 含历史 v1 试用锚点或 v1 证书的存量库升级后保留既有 v1 语义；**一旦实例确认进入 v2，策略版本单调持久化，不会因重启、环境变量变化或证书丢失退回 v1**。
- `docker-compose.pilot.yml` 与 `docker-compose.yml` 复用相同的命名卷（`nexora-pgdata`、`nexora-data`、`nexora-backup`、`nexora-dist`、`nexora-redis-data`、`nexora-seaweedfs-data`），切换部署文件不会删除历史数据。

### 5.2 存量全量实例降配至试点模式

仅修改 Compose 清单不能证明旧采集目标已失效，必须按顺序执行：

1. **阻断新派发与非试点网络**：先在应用侧确认试点授权已生效（`policy_revision` 更新），收紧宿主防火墙或撤销设备管理网段路由与外部 AI 出口。
2. **排空并撤销旧采集目标/队列**：停止向旧 `vmagent`、`snmp-exporter`、`telemetry-collector`、`alert-notify-worker` 及 `librenms-dispatcher` 下发新目标，等待在途任务收口或按策略标记暂停。
3. **停止非试点容器（保留数据卷）**：严禁使用 `-v` 删除卷；仅停止并移除非试点容器：
   ```bash
   docker compose -f docker-compose.yml stop \
     victoriametrics snmp-exporter postgres-exporter vmagent \
     docker-socket-proxy cadvisor grafana alert-notify-worker \
     wan-probe-worker embedding-sidecar telemetry-vmagent \
     telemetry-collector guacamole guacd \
     librenms-dispatcher librenms librenms-redis librenms-db
   ```
4. **校验运行时策略执行状态**：在 `netops`（以及启用时的 `netops-scheduler`）中执行只读检查，确认每个执行器均已收敛：
   ```bash
   docker compose -f docker-compose.pilot.yml exec -T netops \
     python -c "import json; from core.app_bootstrap import get_runtime_policy_enforcement_status; print(json.dumps(get_runtime_policy_enforcement_status(), ensure_ascii=False, indent=2))"
   ```
   核对输出中的 `observed_policy_revision`、`effective_state`、`active_modules`、`paused_tasks` 与 `telemetry_loops_running`（试点下必须为 `false`）。若启用了 `netops-scheduler`，对 `netops-scheduler` 重复上述命令。
5. **以试点栈重启并复验**：
   ```bash
   bash scripts/deploy-docker.sh start-offline --mode pilot
   ```
   重启后再次核对 `get_runtime_policy_enforcement_status()`、运行容器清单及 `/grafana/`、`/guacamole/`、`/librenms/`、`/metrics` 返回 `404`。

## 6. 回滚与故障恢复规则

- **授权故障禁止回滚数据库**：遇到证书过期、损坏、机器码不匹配或策略异常时，系统会收敛到 `minimal_recovery`（保留登录、审计和授权导入），**切勿用旧数据库备份覆盖当前库以图绕过授权**。排查后通过 `POST /api/system/license/activate` 或更新 `/app/data/license.lic` 恢复。
- **已进入 v2 的实例禁止退回旧全量监控模式**：不要在 v2 试点实例上改用 `docker-compose.yml` 强行拉起监控/AI/远程桌面容器，以免重新暴露未授权采集入口。
- **升级失败或配置损坏恢复**：先备份 `nexora-pgdata`、`nexora-data`、`nexora-backup` 与 `.env`，仅在确认存在 schema/迁移故障时使用 `backup-release` 生成的 `database.dump` 按“数据库 → 数据卷 → 镜像标签”顺序恢复，并在启动后复验 `get_runtime_policy_enforcement_status()`。

## 7. 快速验收命令

```bash
# 仅核心试点服务运行（无监控/AI/远程桌面/LibreNMS）
docker compose -f docker-compose.pilot.yml ps

# Nginx 屏蔽非试点路径（均应返回 404）
for p in /grafana/ /guacamole/ /librenms/ /metrics; do
  curl -sk -o /dev/null -w "%{http_code} %s\n" "https://127.0.0.1${p}"
done

# 校验应用存活与网络隔离（仅允许 pilot_internal，无外网路由）
curl -sk https://127.0.0.1/api/health
docker inspect --format '{{json .NetworkSettings.Networks}}' nexora-netops
```
