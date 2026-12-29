# Nexora 与 Zabbix 资产对接指南

本指南说明如何通过 **Nexora 开放平台 API v1** 与零依赖 Python SDK（`nexora_sdk`），将 Nexora 中的物理资产、站点、机柜与监控信息自动同步至第三方 **Zabbix**（支持 Zabbix 6.0 / 6.4 / 7.0 JSON-RPC API）。

---

## 1. 对接架构与安全原则

- **单向主数据同步（推荐）**：以 Nexora 作为物理资产与站点/机柜的主数据源，外部同步脚本定时从 Nexora 增量拉取资产，通过 Zabbix `host.create` / `host.update` 写入 Zabbix。
- **零明文凭据原则**：Nexora Open API **永不返回任何 SNMP 团体字、SSH 密码或私钥明文**。
  - 在 Zabbix 侧通过 **Host Macro**（如 `{$SNMP_COMMUNITY}`）或 **Zabbix Vault / 模板宏**管理 SNMP 凭据；
  - Nexora 返回的 `snmp_credential_id` / `snmp_port` / `vendor` / `site_name` 用于自动匹配 Zabbix 主机组、模板与宏名。

---

## 2. 第一步：在 Nexora 创建 Zabbix 专用 API 客户端

1. 使用管理员账号登录 Nexora，进入 **平台管理 → 开放平台 → API 客户端**。
2. 点击 **「+ 新建客户端」**，按最小权限原则配置：
   - **客户端名称**：`Zabbix Asset Sync`
   - **来源标识（`source_code`）**：`zabbix_sync`
   - **权限范围（Scopes）**：仅勾选 `assets:read`、`master_data:read`、`credentials:read`
   - **授权站点**：按需限定需同步的机房站点（留空表示全部站点）
   - **限流配额（`rate_limit_rpm`）**：默认 `120` 次/分钟（资产规模 > 5,000 台可调至 `300`）
3. 点击 **「创建并生成密钥」**，立即复制保存一次性展示的 `API ID` 与完整 `API Key（nxk_live_...）`（服务端仅存哈希，关闭弹窗后不可再次查看；遗忘可通过「轮换密钥」重新生成）。

---

## 3. 第二步：安装 Python SDK 并验证连通性

```bash
pip install -e sdk/python
```

设置环境变量（避免把密钥硬编码到脚本中）：

```bash
export NEXORA_BASE_URL="http://192.168.56.1:5400"
export NEXORA_API_KEY="nxk_live_你的密钥"
export ZABBIX_URL="http://192.168.56.20/api_jsonrpc.php"
export ZABBIX_API_TOKEN="你的_Zabbix_API_Token"
```

快速验证 Nexora 连通性与核心字段查询：

```python
import os
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(
    base_url=os.environ["NEXORA_BASE_URL"],
    api_key=os.environ["NEXORA_API_KEY"],
)

print("当前客户端:", client.me()["name"])

# 仅拉取在用网络设备的核心字段（自动过滤空值）
page = client.list_assets(
    limit=20,
    filter="asset_type:network_device,status:active",
    fields="id,public_id,hostname,management_ip,vendor,model,site_name,status",
)
print(f"获取到 {len(page['items'])} 台设备:", page["items"][:2])
```

---

## 4. 第三步：增量同步至 Zabbix 完整脚本

保存为 `sync_nexora_to_zabbix.py`。该脚本具备以下特性：
- 使用 `updated_after` + 游标分页（`iter_assets`）实现**增量同步**，并持久化同步水位线文件；
- 自动跳过无 `management_ip` 或无 `hostname` 的资产，软下线资产（`status=decommissioned`）自动在 Zabbix 中禁用（`status=1`）；
- 按 `vendor` 自动绑定对应 Zabbix SNMP 模板，不传输明文 SNMP 密码；
- 内置 `--dry-run` 预检模式，首次上线前可先演练不写 Zabbix。

```python
#!/usr/bin/env python3
"""Sync physical assets from Nexora Open API v1 to Zabbix via JSON-RPC."""
from __future__ import annotations

import argparse
import json
import os
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from nexora_sdk import NexoraOpenClient

STATE_FILE = Path(os.environ.get("NEXORA_ZABBIX_STATE", ".nexora_zabbix_cursor.json"))

# 按厂商映射到 Zabbix 模板 ID（请替换为实际 Zabbix 中的 templateid）
VENDOR_TEMPLATE_MAP: dict[str, list[str]] = {
    "huawei": ["10564"],   # Huawei VRP by SNMP
    "h3c": ["10565"],      # H3C Comware by SNMP
    "cisco": ["10566"],    # Cisco IOS by SNMP
    "ruijie": ["10567"],   # Generic SNMP
}
DEFAULT_TEMPLATE_IDS = ["10567"]  # Generic by SNMP


class ZabbixClient:
    def __init__(self, url: str, token: str, timeout: float = 15.0) -> None:
        self.url = url
        self.token = token
        self.timeout = timeout
        self._req_id = 0

    def call(self, method: str, params: Any) -> Any:
        self._req_id += 1
        payload = json.dumps(
            {"jsonrpc": "2.0", "method": method, "params": params, "id": self._req_id}
        ).encode("utf-8")
        req = urllib.request.Request(
            self.url,
            data=payload,
            headers={
                "Content-Type": "application/json-rpc",
                "Authorization": f"Bearer {self.token}",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        if "error" in body:
            raise RuntimeError(f"Zabbix RPC {method} failed: {body['error']}")
        return body["result"]

    def ensure_host_group(self, group_name: str, dry_run: bool) -> str:
        found = self.call("hostgroup.get", {"filter": {"name": [group_name]}, "output": ["groupid"]})
        if found:
            return str(found[0]["groupid"])
        if dry_run:
            return "dry-run-group"
        created = self.call("hostgroup.create", {"name": group_name})
        return str(created["groupids"][0])

    def find_host(self, host_key: str) -> dict[str, Any] | None:
        rows = self.call(
            "host.get",
            {
                "filter": {"host": [host_key]},
                "output": ["hostid", "host", "name", "status"],
                "selectInterfaces": ["interfaceid", "ip", "port", "type"],
            },
        )
        return rows[0] if rows else None


def load_last_sync() -> str | None:
    if not STATE_FILE.is_file():
        return None
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8")).get("updated_after")
    except Exception:
        return None


def save_last_sync(iso_ts: str) -> None:
    STATE_FILE.write_text(json.dumps({"updated_after": iso_ts}, indent=2), encoding="utf-8")


def sync(dry_run: bool, full: bool) -> None:
    nexora = NexoraOpenClient(
        base_url=os.environ["NEXORA_BASE_URL"],
        api_key=os.environ["NEXORA_API_KEY"],
    )
    zabbix = ZabbixClient(
        url=os.environ["ZABBIX_URL"],
        token=os.environ["ZABBIX_API_TOKEN"],
    )

    started_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    updated_after = None if full else load_last_sync()
    print(f"[SYNC] mode={'FULL' if full else 'INCREMENTAL'} updated_after={updated_after} dry_run={dry_run}")

    stats = {"created": 0, "updated": 0, "skipped": 0}
    for asset in nexora.iter_assets(
        page_size=200,
        updated_after=updated_after,
        filter="asset_type:network_device",
    ):
        hostname = (asset.get("hostname") or "").strip()
        mgmt_ip = (asset.get("management_ip") or "").strip()
        if not hostname or not mgmt_ip:
            stats["skipped"] += 1
            continue

        site_name = (asset.get("site_name") or "Nexora-Default").strip()
        vendor = (asset.get("vendor") or "").strip().lower()
        is_decommissioned = asset.get("status") == "decommissioned"
        zabbix_status = 1 if is_decommissioned else 0  # 0=启用监控, 1=停用监控

        group_id = zabbix.ensure_host_group(f"Nexora/{site_name}", dry_run=dry_run)
        template_ids = VENDOR_TEMPLATE_MAP.get(vendor, DEFAULT_TEMPLATE_IDS)
        existing = zabbix.find_host(hostname)

        if existing:
            print(f"  [UPDATE] {hostname} ({mgmt_ip}) -> status={zabbix_status}")
            if not dry_run:
                zabbix.call(
                    "host.update",
                    {
                        "hostid": existing["hostid"],
                        "name": f"{hostname} [{site_name}]",
                        "status": zabbix_status,
                        "groups": [{"groupid": group_id}],
                        "tags": [
                            {"tag": "nexora_id", "value": str(asset.get("public_id") or asset.get("id"))},
                            {"tag": "vendor", "value": vendor or "unknown"},
                        ],
                    },
                )
            stats["updated"] += 1
        else:
            if is_decommissioned:
                stats["skipped"] += 1
                continue
            print(f"  [CREATE] {hostname} ({mgmt_ip}) group=Nexora/{site_name}")
            if not dry_run:
                zabbix.call(
                    "host.create",
                    {
                        "host": hostname,
                        "name": f"{hostname} [{site_name}]",
                        "groups": [{"groupid": group_id}],
                        "templates": [{"templateid": tid} for tid in template_ids],
                        "interfaces": [
                            {
                                "type": 2,  # SNMP
                                "main": 1,
                                "useip": 1,
                                "ip": mgmt_ip,
                                "dns": "",
                                "port": "161",
                                "details": {
                                    "version": 2,
                                    "bulk": 1,
                                    "community": "{$SNMP_COMMUNITY}",
                                },
                            }
                        ],
                        "tags": [
                            {"tag": "nexora_id", "value": str(asset.get("public_id") or asset.get("id"))},
                            {"tag": "vendor", "value": vendor or "unknown"},
                        ],
                    },
                )
            stats["created"] += 1

    if not dry_run:
        save_last_sync(started_at)
    print(f"[DONE] {stats}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sync Nexora assets to Zabbix")
    parser.add_argument("--dry-run", action="store_true", help="仅预检打印变更，不写入 Zabbix")
    parser.add_argument("--full", action="store_true", help="忽略水位线执行全量同步")
    args = parser.parse_args()
    sync(dry_run=args.dry_run, full=args.full)
```

---

## 5. 第四步：定时任务与生产运维建议

### 5.1 首次演练与定时调度（Linux Crontab）

```bash
# 1. 先干跑预检，确认匹配数量与主机组
python3 sync_nexora_to_zabbix.py --full --dry-run

# 2. 首次全量同步
python3 sync_nexora_to_zabbix.py --full

# 3. 配置 crontab 每 5 分钟增量同步一次
*/5 * * * * . /etc/nexora-zabbix.env && /usr/bin/python3 /opt/nexora/sync_nexora_to_zabbix.py >> /var/log/nexora-zabbix-sync.log 2>&1
```

### 5.2 限流与容错说明

- **限流保护**：Nexora 按 API 客户端独立限流（默认 `120 次/分钟`），响应头返回 `X-RateLimit-Limit` / `X-RateLimit-Remaining` / `X-RateLimit-Reset`；`nexora_sdk` 已内置对 `429 RATE_LIMIT_EXCEEDED` 按 `Retry-After` 自动退避重试，无需业务代码手动 sleep。
- **排查定位**：任意报错均返回标准 `ErrorEnvelope` 与 `request_id`，可直接在 Nexora 审计日志按 `request_id` 追溯请求链路。
- **双向扩展（可选）**：如需将 Zabbix 侧补充的主机信息回写 Nexora，只需为客户端增加 `assets:write` Scope 与 `writable_fields` 白名单，调用 `client.batch_upsert_assets(..., dry_run=True)` 预检后再落库即可。
