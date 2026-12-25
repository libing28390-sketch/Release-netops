# Nexora 开放平台 v1 资产迁移工具（中文快速指南）

本目录提供 Nexora 开放平台 API v1（`/api/v1/...`）的公共 Python SDK 与三套官方资产迁移 CLI 适配器。完整操作与接口集成手册见 [open_platform_v1_manual.md](../../docs/guides/open_platform_v1_manual.md)。

## 目录结构

- `common/client.py`：`NexoraOpenAPIClient`（支持 `Bearer nxk_live_*` 鉴权、UUIDv4 `Idempotency-Key`、`X-Request-Id`、`Content-Encoding: gzip`、`429/5xx` `Retry-After` 退避重试、`/me` 预检、游标分页及 `/import-jobs/{batch_id}` 轮询与 `/retry`）。
- `common/checkpoint.py`：本地原子 JSON 断点文件，记录 `(batch_id, external_id, idempotency_key)` 支持中断续跑。
- `common/reporting.py`：脱敏汇总与逐行错误报告导出（JSON/CSV），绝不记录 API Key 或凭据明文。
- `zabbix/migrate.py`：Zabbix JSON-RPC（`host.get`）→ `/api/v1/assets/batch-upsert`。
- `netbox/migrate.py`：NetBox REST API 按依赖顺序同步（`sites` → `racks` → `devices`）。
- `excel/migrate.py`：`.csv` / `.xlsx` 读取，自动清理空格与 CIDR 掩码、保留前导零、支持 `--writeback-ids` 回写稳定 `external_id` 并按原行号导出错误 CSV。

## 推荐操作流程（先预检，再正式写入）

先设置密钥环境变量：

```powershell
# Windows PowerShell
$env:NEXORA_API_KEY = "nxk_live_你的密钥"
```

1. **Zabbix 迁移（默认 `--dry-run` 预检，确认无误后换 `--apply`）**
   ```bash
   python tools/migrations/zabbix/migrate.py \
     --nexora-url http://127.0.0.1:15310 \
     --zabbix-url https://zabbix.example.com/api_jsonrpc.php \
     --zabbix-token "$ZABBIX_API_TOKEN" \
     --site-group-map site_groups.json \
     --dry-run --report-json report_dry.json --errors-csv errors_dry.csv
   ```

2. **NetBox 迁移（按站点 → 机柜 → 设备顺序写入，支持断点续跑）**
   ```bash
   python tools/migrations/netbox/migrate.py \
     --nexora-url http://127.0.0.1:15310 \
     --netbox-url https://netbox.example.com \
     --netbox-token "$NETBOX_API_TOKEN" \
     --apply --checkpoint netbox_checkpoint.json \
     --report-json netbox_apply.json --errors-csv netbox_errors.csv
   ```

3. **Excel / CSV 迁移（自动回写稳定 `external_id` 并预检）**
   ```bash
   python tools/migrations/excel/migrate.py \
     --input assets.xlsx --writeback-ids --output-file assets_with_ids.xlsx \
     --nexora-url http://127.0.0.1:15310 \
     --dry-run --errors-csv excel_errors.csv
   ```
