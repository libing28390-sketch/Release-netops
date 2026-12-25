# Nexora（Docker Compose）新服务器迁移与数据库还原操作手册

本手册适用于将现有 Nexora Docker 部署迁移到新 Linux 服务器，并从原 PostgreSQL 数据库及配套文件恢复运行。所有命令、服务名、卷名与备份文件名均已按仓库 `scripts/deploy-docker.sh` 与 `docker-compose.yml` 核对。

---

## 0. 迁移前检查清单

- **必须一起迁走**：旧机 `.env` 中的 `CREDENTIAL_ENCRYPTION_KEY`（否则还原后设备、SNMP 与集成凭据全部无法解密）；若旧机配置过 `AI_PROVIDER_KEY_ENCRYPTION_KEYS`、`AI_PROVIDER_KEY_ID`、`AI_HASH_SALT` 也一并迁走。
- **版本要求**：新机统一使用本项目 **PostgreSQL 18** 镜像（已内置 `pgvector` 与 `pg_trgm`）。旧机若是 PG17，**严禁直接拷贝数据卷**，必须使用 `pg_dump` / `pg_restore`。
- **商业授权**：若旧机安装了正式 License，换服务器后机器指纹可能变化，迁移后需核对授权状态，必要时按新机指纹重签。
- **无需迁移**：Redis（仅可重建缓存，不是 IPAM/业务数据依赖）。
- **回滚保险**：新机全部验收通过前，不要关停或清空旧服务器。

---

## 1. 旧服务器：生成全量备份

进入旧机部署目录（以下以 `/data/nexora-automation` 为例）：

```bash
cd /data/nexora-automation
bash scripts/deploy-docker.sh backup-release
```

执行后会在上级目录 `../netops-release-backups/release-<时间戳>/` 生成 4 个文件：

- `database.dump`（PostgreSQL 自定义格式备份，`--format=custom --no-owner`）
- `source-manifest.json`（备份元数据清单）
- `deployment-config.tar.gz`（含 `.env`、`.env.example`、`nginx/ssl`，权限 `600`）
- `config-snapshots.tar.gz`（`/app/backup` 卷中的设备配置快照）

如需同时保留对象存储、录像、本地文件或历史监控曲线，按实际使用情况额外打包：

```bash
BACKUP_DIR="$(ls -dt ../netops-release-backups/release-* | head -n1)"
echo "当前备份目录：$BACKUP_DIR"

# 1) 若 STORAGE_BACKEND=s3（默认内置 SeaweedFS），备份 S3 对象存储（含配置备份/PAM 录像）
docker run --rm -v nexora-seaweedfs-data:/src:ro -v "$PWD/$BACKUP_DIR":/dst alpine \
  tar -czf /dst/seaweedfs-data.tar.gz -C /src .

# 2) 若 STORAGE_BACKEND=local，或存在自定义 TextFSM 模板/本地文件
docker run --rm -v nexora-data:/src:ro -v "$PWD/$BACKUP_DIR":/dst alpine \
  tar -czf /dst/nexora-data.tar.gz -C /src .

# 3) 可选：历史监控时序曲线（VictoriaMetrics）
docker run --rm -v nexora-vmdata:/src:ro -v "$PWD/$BACKUP_DIR":/dst alpine \
  tar -czf /dst/vmdata.tar.gz -C /src .

# 4) 可选：远程桌面录屏（启用了 Guacamole profile 时）
docker run --rm -v nexora-remote-desktop-recordings:/src:ro -v "$PWD/$BACKUP_DIR":/dst alpine \
  tar -czf /dst/rdp-recordings.tar.gz -C /src .
```

将整个 `release-<时间戳>/` 目录通过 `scp` / `rsync` 安全传输到新服务器的 `/tmp/nexora-migrate/`，并限制权限：

```bash
chmod -R go-rwx /tmp/nexora-migrate
```

---

## 2. 新服务器：安装基础环境并同步关键密钥

```bash
# 1) 从 Gitee 公开仓库克隆并首次安装（初始化 PG18、扩展与全部服务）
git clone https://gitee.com/leerbon/nexora.git /data/nexora-automation
cd /data/nexora-automation
bash scripts/deploy-docker.sh install
```

```bash
# 2) 解出旧机 .env 到临时目录查看（不要直接整体覆盖新机 .env！）
mkdir -p /tmp/old-cfg && chmod 700 /tmp/old-cfg
tar -xzf /tmp/nexora-migrate/deployment-config.tar.gz -C /tmp/old-cfg

# 3) 查看旧机必须同步的密钥和存储配置
grep -E '^(CREDENTIAL_ENCRYPTION_KEY|SECRET_KEY|AI_PROVIDER_KEY_ENCRYPTION_KEYS|AI_PROVIDER_KEY_ID|AI_HASH_SALT|STORAGE_BACKEND|S3_ENDPOINT_URL|S3_BUCKET)=' /tmp/old-cfg/.env
```

用编辑器（如 `nano /data/nexora-automation/.env`）将旧机的以下值原样填回新机 `.env`（保留新机自己的 `POSTGRES_PASSWORD`、`DATABASE_URL` 等即可）：

- `CREDENTIAL_ENCRYPTION_KEY`（必迁）
- `AI_PROVIDER_KEY_ENCRYPTION_KEYS` / `AI_PROVIDER_KEY_ID` / `AI_HASH_SALT`（若旧机有配置）
- `SECRET_KEY`（建议迁；不迁仅导致旧登录态失效）
- 若继续连接原外部 S3，同步对应 S3 地址与凭据；若迁到新机内置 SeaweedFS，保留新机生成的 S3 密钥即可。

如需复用旧 HTTPS 证书：

```bash
cp -a /tmp/old-cfg/nginx/ssl/* /data/nexora-automation/nginx/ssl/
```

---

## 3. 新服务器：停止写库服务并还原数据库

```bash
cd /data/nexora-automation

# 1) 停止所有会连接 PostgreSQL 的应用与后台容器（保留 db 运行）
docker compose stop netops netops-scheduler wan-probe-worker alert-notify-worker postgres-exporter

# 2) 仅读取新机 .env 中的用户和库名（避免 source 整个 .env）
PG_USER="$(awk -F= '/^POSTGRES_USER=/{print substr($0,index($0,"=")+1)}' .env | tail -n1)"
PG_DB="$(awk -F= '/^POSTGRES_DB=/{print substr($0,index($0,"=")+1)}' .env | tail -n1)"
PG_USER="${PG_USER:-postgres}"
PG_DB="${PG_DB:-netops}"
echo "即将重建并还原数据库：user=${PG_USER}, db=${PG_DB}"

# 3) 断开残留连接、重建空库
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U "$PG_USER" -d postgres -c \
  "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '${PG_DB}' AND pid <> pg_backend_pid();"
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U "$PG_USER" -d postgres -c \
  "DROP DATABASE IF EXISTS \"${PG_DB}\";"
docker compose exec -T db psql -v ON_ERROR_STOP=1 -U "$PG_USER" -d postgres -c \
  "CREATE DATABASE \"${PG_DB}\";"

# 4) 从 database.dump 还原
docker compose exec -T db pg_restore \
  --username="$PG_USER" \
  --dbname="$PG_DB" \
  --no-owner \
  --no-privileges \
  --verbose \
  < /tmp/nexora-migrate/database.dump 2>&1 | tee /tmp/nexora-pg-restore.log

# 5) 人工确认是否出现 ERROR 行
grep -i 'error' /tmp/nexora-pg-restore.log || echo "未发现 ERROR"
```

---

## 4. 新服务器：还原附件与可选卷数据

```bash
# 1) 必选：还原设备配置快照卷（/app/backup）
docker run --rm -v nexora-backup:/dst -v /tmp/nexora-migrate:/src:ro alpine \
  sh -c 'rm -rf /dst/* && tar -xzf /src/config-snapshots.tar.gz -C /dst'

# 2) 若旧机使用内置 SeaweedFS（STORAGE_BACKEND=s3）且已备份
if [ -f /tmp/nexora-migrate/seaweedfs-data.tar.gz ]; then
  docker compose stop seaweedfs || true
  docker run --rm -v nexora-seaweedfs-data:/dst -v /tmp/nexora-migrate:/src:ro alpine \
    sh -c 'rm -rf /dst/* && tar -xzf /src/seaweedfs-data.tar.gz -C /dst'
fi

# 3) 若旧机备份了本地数据卷（注意：若新机需重签授权，请勿覆盖新的 license.lic）
if [ -f /tmp/nexora-migrate/nexora-data.tar.gz ]; then
  docker run --rm -v nexora-data:/dst -v /tmp/nexora-migrate:/src:ro alpine \
    sh -c 'tar -xzf /src/nexora-data.tar.gz -C /dst'
fi

# 4) 可选：历史监控时序曲线
if [ -f /tmp/nexora-migrate/vmdata.tar.gz ]; then
  docker compose stop victoriametrics || true
  docker run --rm -v nexora-vmdata:/dst -v /tmp/nexora-migrate:/src:ro alpine \
    sh -c 'rm -rf /dst/* && tar -xzf /src/vmdata.tar.gz -C /dst'
fi

# 5) 可选：远程桌面录屏
if [ -f /tmp/nexora-migrate/rdp-recordings.tar.gz ]; then
  docker run --rm -v nexora-remote-desktop-recordings:/dst -v /tmp/nexora-migrate:/src:ro alpine \
    sh -c 'rm -rf /dst/* && tar -xzf /src/rdp-recordings.tar.gz -C /dst'
fi
```

---

## 5. 启动全部服务并逐项验收

```bash
cd /data/nexora-automation
# 重新读取更新后的 .env 并启动服务（启动时会自动补跑新增表结构迁移）
bash scripts/deploy-docker.sh update --skip-db-backup --force
```

验收清单：

1. **服务健康**：
   ```bash
   docker compose ps
   docker compose logs --tail=80 netops
   docker compose exec -T netops python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8003/api/health', timeout=5).read().decode())"
   ```
   确认返回 `"status":"healthy"` 与 `"database":"connected"`。
2. **登录与数据完整性**：访问 `https://<新服务器IP>`，确认原账号、设备、CMDB、IPAM、工单及历史配置快照完整。
3. **密钥解密验证**：选一台旧设备做一次**只读**操作（如测试 SSH/SNMP 连通性或查看配置快照）；若解密失败，检查 `CREDENTIAL_ENCRYPTION_KEY` 是否与旧机完全一致。
4. **授权状态**：进入系统设置查看 License 状态与机器指纹；若新机指纹变化导致授权失效，按新机指纹重签并上传。
5. **清理临时敏感文件**（确认验收全部通过后再执行）：
   ```bash
   rm -rf /tmp/old-cfg /tmp/nexora-migrate /tmp/nexora-pg-restore.log
   ```

---

## 6. 常见故障排查

| 现象 | 原因与处理 |
| :--- | :--- |
| `DROP DATABASE` 报 `being accessed by other users` | 执行 `docker compose ps` 确认已停止 `netops`、`netops-scheduler`、`wan-probe-worker`、`alert-notify-worker`、`postgres-exporter`。 |
| 设备凭据解密失败 | 核对新旧 `.env` 的 `CREDENTIAL_ENCRYPTION_KEY` 是否逐字符一致（无多余空格/引号），修改后执行 `docker compose up -d --force-recreate netops netops-scheduler wan-probe-worker alert-notify-worker`（仅 `restart` 不会重读 `.env`）。 |
| 报缺少 `vector` / `pg_trgm` 扩展 | 确认新机 `db` 使用的是本项目构建的 PG18 镜像，而非裸镜像 `postgres:18`。 |
| 恢复后 License 失效 | 新服务器机器指纹不同；按系统页面显示的新机器指纹重签 License 文件并导入。 |
