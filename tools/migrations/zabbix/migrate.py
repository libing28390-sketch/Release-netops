"""Zabbix -> Nexora Open Platform v1 migration CLI.

Extracts hosts via Zabbix JSON-RPC (`host.get` with interfaces, groups, tags, inventory),
maps host groups to tags (and only explicitly configured geographic groups to sites),
and submits batches to `POST /api/v1/assets/batch-upsert`.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Mapping, Sequence

import httpx

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tools.migrations.common.checkpoint import CheckpointStore
from tools.migrations.common.client import MAX_BATCH_ITEMS, NexoraOpenAPIClient
from tools.migrations.common.normalize import (
    ASSET_PUBLIC_FIELDS,
    clean_str,
    normalize_asset_type,
    sanitize_item_fields,
    strip_cidr_ip,
)
from tools.migrations.common.reporting import MigrationReport
from tools.migrations.common.runner import execute_batches

# Zabbix interface type preference for management IP: SNMP(2) > Agent(1) > IPMI(3) > JMX(4)
_ZABBIX_IFACE_PRIORITY = {"2": 0, "1": 1, "3": 2, "4": 3}


class ZabbixClient:
    """Minimal Zabbix JSON-RPC 2.0 client for `host.get` extraction."""

    def __init__(
        self,
        url: str,
        token: str,
        *,
        use_bearer: bool = True,
        timeout: float = 30.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        if not url or not url.strip():
            raise ValueError("Zabbix URL is required")
        if not token or not token.strip():
            raise ValueError("Zabbix API token is required")
        self.url = url.strip()
        self._token = token.strip()
        self.use_bearer = bool(use_bearer)
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=timeout)
        self._req_seq = 0

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "ZabbixClient":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def call(self, method: str, params: Mapping[str, Any]) -> Any:
        self._req_seq += 1
        body: dict[str, Any] = {
            "jsonrpc": "2.0",
            "method": method,
            "params": dict(params),
            "id": self._req_seq,
        }
        headers = {"Content-Type": "application/json-rpc"}
        if self.use_bearer:
            headers["Authorization"] = f"Bearer {self._token}"
        else:
            body["auth"] = self._token

        resp = self._client.post(self.url, json=body, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        if "error" in data and data["error"]:
            err = data["error"]
            raise RuntimeError(f"Zabbix RPC error ({err.get('code')}): {err.get('message')} {err.get('data') or ''}".strip())
        return data.get("result")

    def fetch_hosts(self, *, group_ids: Sequence[str] | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "output": ["hostid", "host", "name", "status", "description"],
            "selectInterfaces": ["interfaceid", "type", "main", "useip", "ip", "dns", "port"],
            "selectGroups": ["groupid", "name"],
            "selectHostGroups": ["groupid", "name"],
            "selectTags": ["tag", "value"],
            "selectInventory": ["vendor", "model", "serialno_a", "asset_tag", "location"],
        }
        if group_ids:
            params["groupids"] = list(group_ids)
        result = self.call("host.get", params)
        return list(result or [])


def _pick_management_ip(interfaces: Sequence[Mapping[str, Any]]) -> str:
    candidates: list[tuple[int, int, str]] = []
    for iface in interfaces:
        raw_ip = clean_str(iface.get("ip"))
        ip, err = strip_cidr_ip(raw_ip)
        if err or not ip or ip in ("0.0.0.0", "::", "127.0.0.1"):
            continue
        is_main = 0 if str(iface.get("main") or "0") == "1" else 1
        type_rank = _ZABBIX_IFACE_PRIORITY.get(str(iface.get("type") or ""), 9)
        candidates.append((is_main, type_rank, ip))
    if not candidates:
        return ""
    candidates.sort(key=lambda entry: (entry[0], entry[1]))
    return candidates[0][2]


def map_zabbix_host_to_asset(
    host: Mapping[str, Any],
    *,
    row: int,
    site_group_map: Mapping[str, str] | None = None,
    default_site_name: str | None = None,
    snmp_credential_name: str | None = None,
    default_asset_type: str = "network_device",
) -> dict[str, Any]:
    """Convert one Zabbix host object into an Open API v1 asset batch-upsert item."""
    ext_id = clean_str(host.get("hostid"))
    hostname = clean_str(host.get("name")) or clean_str(host.get("host"))
    mgmt_ip = _pick_management_ip(host.get("interfaces") or [])

    groups = host.get("hostgroups") or host.get("groups") or []
    site_map = dict(site_group_map or {})
    site_name = ""
    tag_names: list[str] = []

    for grp in groups:
        gname = clean_str(grp.get("name")) if isinstance(grp, Mapping) else clean_str(grp)
        if not gname:
            continue
        if gname in site_map:
            if not site_name:
                site_name = clean_str(site_map[gname])
        elif gname not in tag_names:
            tag_names.append(gname)

    if not site_name and default_site_name:
        site_name = clean_str(default_site_name)

    for tag_obj in host.get("tags") or []:
        if not isinstance(tag_obj, Mapping):
            continue
        t_key = clean_str(tag_obj.get("tag"))
        t_val = clean_str(tag_obj.get("value"))
        if not t_key:
            continue
        tag_str = f"{t_key}:{t_val}" if t_val else t_key
        if tag_str not in tag_names:
            tag_names.append(tag_str)

    inv = host.get("inventory")
    inv_map = inv if isinstance(inv, Mapping) else {}
    asset_type, _ = normalize_asset_type(
        host.get("asset_type") or inv_map.get("type") or default_asset_type,
        default=default_asset_type,
    )

    status = "active" if str(host.get("status") or "0") == "0" else "inactive"

    raw_item: dict[str, Any] = {
        "row": int(row),
        "external_id": ext_id,
        "asset_type": asset_type,
        "hostname": hostname,
        "management_ip": mgmt_ip,
        "site_name": site_name,
        "vendor": clean_str(inv_map.get("vendor")),
        "model": clean_str(inv_map.get("model")),
        "serial_number": clean_str(inv_map.get("serialno_a")),
        "asset_tag": clean_str(inv_map.get("asset_tag")),
        "status": status,
        "notes": clean_str(host.get("description")),
        "snmp_credential_name": clean_str(snmp_credential_name) if snmp_credential_name else "",
        "tag_names": tag_names,
    }
    return sanitize_item_fields(raw_item, ASSET_PUBLIC_FIELDS)


def migrate_zabbix(
    *,
    nexora_client: NexoraOpenAPIClient,
    hosts: Sequence[Mapping[str, Any]],
    dry_run: bool = True,
    on_conflict: str = "update",
    enrollment_mode: str = "inventory_only",
    auto_create_tags: bool = False,
    site_group_map: Mapping[str, str] | None = None,
    default_site_name: str | None = None,
    snmp_credential_name: str | None = None,
    default_asset_type: str = "network_device",
    batch_size: int = MAX_BATCH_ITEMS,
    poll_interval: float = 1.0,
    poll_timeout: float = 300.0,
    checkpoint: CheckpointStore | None = None,
) -> MigrationReport:
    """Preflight, transform, and batch-sync Zabbix hosts to Nexora Open API v1."""
    required_scopes = ["assets:write", "import_jobs:read"]
    me = nexora_client.check_scopes(required_scopes)

    report = MigrationReport(
        source="zabbix",
        dry_run=dry_run,
        metadata={
            "source_code": me.get("source_code"),
            "enrollment_mode": enrollment_mode,
            "input_hosts": len(hosts),
        },
    )

    items: list[dict[str, Any]] = []
    for idx, host in enumerate(hosts, start=1):
        mapped = map_zabbix_host_to_asset(
            host,
            row=idx,
            site_group_map=site_group_map,
            default_site_name=default_site_name,
            snmp_credential_name=snmp_credential_name,
            default_asset_type=default_asset_type,
        )
        if not mapped.get("external_id"):
            report.add_local_error(
                resource_type="asset",
                row=idx,
                external_id="",
                field_name="external_id",
                code="MISSING_EXTERNAL_ID",
                message="Zabbix host is missing hostid.",
            )
            continue
        items.append(mapped)

    execute_batches(
        client=nexora_client,
        resource_type="asset",
        items=items,
        dry_run=dry_run,
        on_conflict=on_conflict,
        enrollment_mode=enrollment_mode,
        auto_create_tags=auto_create_tags,
        batch_size=batch_size,
        poll_interval=poll_interval,
        poll_timeout=poll_timeout,
        checkpoint=checkpoint,
        report=report,
    )
    return report


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Migrate Zabbix hosts to Nexora Open Platform v1.")
    parser.add_argument("--nexora-url", required=True, help="Nexora base URL (e.g. http://127.0.0.1:15310)")
    parser.add_argument("--nexora-api-key", default=os.environ.get("NEXORA_API_KEY", ""), help="Nexora API Key (or NEXORA_API_KEY env)")
    parser.add_argument("--zabbix-url", default=os.environ.get("ZABBIX_URL", ""), help="Zabbix JSON-RPC endpoint URL")
    parser.add_argument("--zabbix-token", default=os.environ.get("ZABBIX_API_TOKEN", ""), help="Zabbix API token (or ZABBIX_API_TOKEN env)")
    parser.add_argument("--zabbix-legacy-auth", action="store_true", help="Send Zabbix token in JSON-RPC 'auth' field instead of Bearer header")
    parser.add_argument("--zabbix-json", help="Load Zabbix host.get JSON export from local file instead of live RPC")
    parser.add_argument("--site-group-map", help="Path to JSON file mapping Zabbix hostgroup name -> Nexora site_name")
    parser.add_argument("--default-site", default=None, help="Fallback Nexora site_name when no site group matches")
    parser.add_argument("--snmp-credential-name", default=None, help="Authorized Nexora SNMP credential name to bind")
    parser.add_argument("--default-asset-type", default="network_device", help="Default Nexora asset_type")

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", dest="dry_run", action="store_true", default=True, help="Run preflight dry-run (default)")
    mode.add_argument("--apply", dest="dry_run", action="store_false", help="Execute live migration writes")

    parser.add_argument("--on-conflict", choices=("update", "skip"), default="update")
    parser.add_argument("--enrollment-mode", choices=("inventory_only", "identify", "monitor"), default="inventory_only")
    parser.add_argument("--auto-create-tags", action="store_true", default=False)
    parser.add_argument("--batch-size", type=int, default=MAX_BATCH_ITEMS)
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--poll-timeout", type=float, default=300.0)
    parser.add_argument("--no-gzip", action="store_true", default=False)
    parser.add_argument("--checkpoint", help="Path to JSON checkpoint file for resume")
    parser.add_argument("--report-json", help="Path to write redacted JSON summary report")
    parser.add_argument("--errors-csv", help="Path to write row-level errors CSV")
    parser.add_argument("--retry-batch", help="Retry an existing import job batch_id instead of extracting Zabbix")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    if not args.nexora_api_key:
        parser.error("--nexora-api-key or NEXORA_API_KEY env is required")

    with NexoraOpenAPIClient(args.nexora_url, args.nexora_api_key, use_gzip=not args.no_gzip) as nexora:
        if args.retry_batch:
            nexora.check_scopes(["import_jobs:write", "import_jobs:read"])
            accepted = nexora.retry_import_job(args.retry_batch)
            job = nexora.wait_for_import_job(
                args.retry_batch,
                poll_interval=args.poll_interval,
                timeout=args.poll_timeout,
                initial_delay=accepted.get("_retry_after"),
            )
            items = list(nexora.iter_import_job_items(args.retry_batch))
            report = MigrationReport(source="zabbix-retry", dry_run=bool(job.get("dry_run", False)))
            report.add_batch_result(resource_type=str(job.get("resource_type") or "asset"), job_detail=job, items=items)
        else:
            if args.zabbix_json:
                raw = json.loads(Path(args.zabbix_json).read_text(encoding="utf-8"))
                hosts = raw.get("result", raw) if isinstance(raw, Mapping) else raw
            else:
                if not args.zabbix_url or not args.zabbix_token:
                    parser.error("--zabbix-url and --zabbix-token (or --zabbix-json) are required")
                with ZabbixClient(args.zabbix_url, args.zabbix_token, use_bearer=not args.zabbix_legacy_auth) as zbx:
                    hosts = zbx.fetch_hosts()

            site_group_map: dict[str, str] = {}
            if args.site_group_map:
                site_group_map = json.loads(Path(args.site_group_map).read_text(encoding="utf-8"))

            checkpoint = CheckpointStore(args.checkpoint, source="zabbix") if args.checkpoint else None
            report = migrate_zabbix(
                nexora_client=nexora,
                hosts=hosts,
                dry_run=args.dry_run,
                on_conflict=args.on_conflict,
                enrollment_mode=args.enrollment_mode,
                auto_create_tags=args.auto_create_tags,
                site_group_map=site_group_map,
                default_site_name=args.default_site,
                snmp_credential_name=args.snmp_credential_name,
                default_asset_type=args.default_asset_type,
                batch_size=args.batch_size,
                poll_interval=args.poll_interval,
                poll_timeout=args.poll_timeout,
                checkpoint=checkpoint,
            )

    if args.report_json:
        report.export_json(args.report_json)
    if args.errors_csv:
        report.export_errors_csv(args.errors_csv)
    print(report.format_summary_text())
    totals = report.total_summary()
    return 1 if (totals["failed"] > 0 or totals["invalid"] > 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
