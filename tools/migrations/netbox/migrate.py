"""NetBox -> Nexora Open Platform v1 ordered migration CLI.

Extracts `sites` -> `racks` -> `devices` from NetBox REST API (or local JSON export)
and submits them in strict dependency order, waiting for each dependency stage to reach
a terminal status before submitting the next stage.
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
    RACK_PUBLIC_FIELDS,
    SITE_PUBLIC_FIELDS,
    clean_str,
    normalize_asset_type,
    normalize_u_position,
    sanitize_item_fields,
    strip_cidr_ip,
)
from tools.migrations.common.reporting import MigrationReport
from tools.migrations.common.runner import execute_batches


class NetBoxClient:
    """Minimal NetBox REST API v3/v4 paginated client."""

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 30.0,
        page_size: int = 200,
        http_client: httpx.Client | None = None,
    ) -> None:
        if not base_url or not base_url.strip():
            raise ValueError("NetBox base URL is required")
        if not token or not token.strip():
            raise ValueError("NetBox API token is required")
        self.base_url = base_url.strip().rstrip("/")
        self._token = token.strip()
        self.page_size = max(1, int(page_size))
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=timeout)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "NetBoxClient":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _list_paginated(self, path: str, params: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        url: str | None = f"{self.base_url}{path}"
        query: dict[str, Any] | None = {"limit": self.page_size, **(dict(params or {}))}
        headers = {
            "Authorization": f"Token {self._token}",
            "Accept": "application/json",
        }
        results: list[dict[str, Any]] = []
        while url:
            resp = self._client.get(url, params=query, headers=headers)
            resp.raise_for_status()
            payload = resp.json()
            if isinstance(payload, list):
                results.extend(payload)
                break
            results.extend(payload.get("results") or [])
            url = payload.get("next")
            query = None  # `next` URL already includes query params
        return results

    def fetch_sites(self) -> list[dict[str, Any]]:
        return self._list_paginated("/api/dcim/sites/")

    def fetch_racks(self) -> list[dict[str, Any]]:
        return self._list_paginated("/api/dcim/racks/")

    def fetch_devices(self) -> list[dict[str, Any]]:
        return self._list_paginated("/api/dcim/devices/")


def _extract_status_value(raw_status: Any, default: str = "active") -> str:
    if isinstance(raw_status, Mapping):
        val = clean_str(raw_status.get("value"))
    else:
        val = clean_str(raw_status)
    return val.lower() or default


def map_netbox_site(site: Mapping[str, Any], *, row: int) -> dict[str, Any]:
    raw_item: dict[str, Any] = {
        "row": int(row),
        "external_id": clean_str(site.get("id")),
        "site_code": clean_str(site.get("slug")),
        "site_name": clean_str(site.get("name")),
        "address": clean_str(site.get("physical_address") or site.get("address")),
        "timezone": clean_str(site.get("time_zone") or site.get("timezone")) or "Asia/Shanghai",
        "status": _extract_status_value(site.get("status"), default="active"),
    }
    return sanitize_item_fields(raw_item, SITE_PUBLIC_FIELDS)


def map_netbox_rack(rack: Mapping[str, Any], *, row: int) -> dict[str, Any]:
    site_obj = rack.get("site")
    site_ext_id = ""
    site_name = ""
    if isinstance(site_obj, Mapping):
        site_ext_id = clean_str(site_obj.get("id"))
        site_name = clean_str(site_obj.get("name"))
    elif site_obj is not None:
        site_ext_id = clean_str(site_obj)

    location_obj = rack.get("location")
    room = clean_str(location_obj.get("name")) if isinstance(location_obj, Mapping) else ""

    raw_u = rack.get("u_height")
    total_u = int(raw_u) if isinstance(raw_u, (int, float)) and int(raw_u) >= 1 else 42

    raw_item: dict[str, Any] = {
        "row": int(row),
        "external_id": clean_str(rack.get("id")),
        "site_external_id": site_ext_id,
        "site_name": site_name if not site_ext_id else "",
        "rack_code": clean_str(rack.get("facility_id")) or clean_str(rack.get("name")),
        "rack_name": clean_str(rack.get("name")),
        "room": room,
        "total_u": total_u,
        "status": _extract_status_value(rack.get("status"), default="active"),
        "description": clean_str(rack.get("description") or rack.get("comments")),
    }
    return sanitize_item_fields(raw_item, RACK_PUBLIC_FIELDS)


def _extract_netbox_ip(device: Mapping[str, Any]) -> str:
    for key in ("primary_ip4", "primary_ip", "primary_ip6"):
        ip_obj = device.get(key)
        raw = clean_str(ip_obj.get("address")) if isinstance(ip_obj, Mapping) else clean_str(ip_obj)
        if not raw:
            continue
        ip, err = strip_cidr_ip(raw)
        if not err and ip:
            return ip
    return ""


def map_netbox_device(
    device: Mapping[str, Any],
    *,
    row: int,
    snmp_credential_name: str | None = None,
) -> dict[str, Any]:
    site_obj = device.get("site")
    site_ext_id = clean_str(site_obj.get("id")) if isinstance(site_obj, Mapping) else clean_str(site_obj)
    site_name = clean_str(site_obj.get("name")) if isinstance(site_obj, Mapping) else ""

    rack_obj = device.get("rack")
    rack_ext_id = clean_str(rack_obj.get("id")) if isinstance(rack_obj, Mapping) else clean_str(rack_obj)

    dev_type = device.get("device_type") if isinstance(device.get("device_type"), Mapping) else {}
    mfr = dev_type.get("manufacturer") if isinstance(dev_type.get("manufacturer"), Mapping) else {}
    vendor = clean_str(mfr.get("name"))
    model = clean_str(dev_type.get("model"))
    raw_u_height = dev_type.get("u_height")
    u_height = int(raw_u_height) if isinstance(raw_u_height, (int, float)) and int(raw_u_height) >= 1 else 1

    role_obj = device.get("role") or device.get("device_role")
    role_name = clean_str(role_obj.get("name")) if isinstance(role_obj, Mapping) else clean_str(role_obj)
    role_slug = clean_str(role_obj.get("slug")) if isinstance(role_obj, Mapping) else role_name

    platform_obj = device.get("platform")
    platform_name = clean_str(platform_obj.get("slug") or platform_obj.get("name")) if isinstance(platform_obj, Mapping) else clean_str(platform_obj)

    asset_type, err = normalize_asset_type(role_slug or role_name, default="network_device")
    if err:
        asset_type = "network_device"

    start_u = normalize_u_position(device.get("position"))

    tag_names: list[str] = []
    for tag in device.get("tags") or []:
        t_name = clean_str(tag.get("name") or tag.get("slug")) if isinstance(tag, Mapping) else clean_str(tag)
        if t_name and t_name not in tag_names:
            tag_names.append(t_name)

    raw_item: dict[str, Any] = {
        "row": int(row),
        "external_id": clean_str(device.get("id")),
        "asset_type": asset_type,
        "hostname": clean_str(device.get("name")),
        "management_ip": _extract_netbox_ip(device),
        "serial_number": clean_str(device.get("serial")),
        "asset_tag": clean_str(device.get("asset_tag")),
        "vendor": vendor,
        "model": model,
        "platform": platform_name,
        "device_role": role_name,
        "site_external_id": site_ext_id,
        "site_name": site_name if not site_ext_id else "",
        "rack_external_id": rack_ext_id,
        "start_u": start_u,
        "u_height": u_height,
        "status": _extract_status_value(device.get("status"), default="active"),
        "notes": clean_str(device.get("comments") or device.get("description")),
        "snmp_credential_name": clean_str(snmp_credential_name) if snmp_credential_name else "",
        "tag_names": tag_names,
    }
    return sanitize_item_fields(raw_item, ASSET_PUBLIC_FIELDS)


def _stage_completely_failed(jobs: Sequence[Mapping[str, Any]]) -> bool:
    return any(str(j.get("status") or "").lower() == "failed" for j in jobs)


def migrate_netbox(
    *,
    nexora_client: NexoraOpenAPIClient,
    sites: Sequence[Mapping[str, Any]] = (),
    racks: Sequence[Mapping[str, Any]] = (),
    devices: Sequence[Mapping[str, Any]] = (),
    dry_run: bool = True,
    on_conflict: str = "update",
    enrollment_mode: str = "inventory_only",
    auto_create_tags: bool = False,
    snmp_credential_name: str | None = None,
    skip_sites: bool = False,
    skip_racks: bool = False,
    batch_size: int = MAX_BATCH_ITEMS,
    poll_interval: float = 1.0,
    poll_timeout: float = 300.0,
    checkpoint: CheckpointStore | None = None,
) -> MigrationReport:
    """Ordered NetBox sync: sites -> wait -> racks -> wait -> devices -> wait."""
    required_scopes = ["import_jobs:read"]
    if (sites and not skip_sites) or (racks and not skip_racks):
        required_scopes.append("master_data:write")
    if devices:
        required_scopes.append("assets:write")

    me = nexora_client.check_scopes(required_scopes)
    report = MigrationReport(
        source="netbox",
        dry_run=dry_run,
        metadata={
            "source_code": me.get("source_code"),
            "input_counts": {"sites": len(sites), "racks": len(racks), "devices": len(devices)},
        },
    )

    # Stage 1: Sites (must complete before racks/devices)
    if sites and not skip_sites:
        site_items = [map_netbox_site(s, row=idx) for idx, s in enumerate(sites, start=1)]
        site_jobs = execute_batches(
            client=nexora_client,
            resource_type="site",
            items=site_items,
            dry_run=dry_run,
            on_conflict=on_conflict,
            batch_size=batch_size,
            poll_interval=poll_interval,
            poll_timeout=poll_timeout,
            checkpoint=checkpoint,
            report=report,
        )
        if _stage_completely_failed(site_jobs):
            report.metadata["aborted_after"] = "site"
            return report

    # Stage 2: Racks (must complete before devices)
    if racks and not skip_racks:
        rack_items = [map_netbox_rack(r, row=idx) for idx, r in enumerate(racks, start=1)]
        rack_jobs = execute_batches(
            client=nexora_client,
            resource_type="rack",
            items=rack_items,
            dry_run=dry_run,
            on_conflict=on_conflict,
            batch_size=batch_size,
            poll_interval=poll_interval,
            poll_timeout=poll_timeout,
            checkpoint=checkpoint,
            report=report,
        )
        if _stage_completely_failed(rack_jobs):
            report.metadata["aborted_after"] = "rack"
            return report

    # Stage 3: Devices -> Assets
    if devices:
        device_items = [
            map_netbox_device(d, row=idx, snmp_credential_name=snmp_credential_name)
            for idx, d in enumerate(devices, start=1)
        ]
        execute_batches(
            client=nexora_client,
            resource_type="asset",
            items=device_items,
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
    parser = argparse.ArgumentParser(description="Migrate NetBox sites, racks, and devices to Nexora Open Platform v1.")
    parser.add_argument("--nexora-url", required=True, help="Nexora base URL")
    parser.add_argument("--nexora-api-key", default=os.environ.get("NEXORA_API_KEY", ""), help="Nexora API Key (or NEXORA_API_KEY env)")
    parser.add_argument("--netbox-url", default=os.environ.get("NETBOX_URL", ""), help="NetBox base URL")
    parser.add_argument("--netbox-token", default=os.environ.get("NETBOX_API_TOKEN", ""), help="NetBox API token (or NETBOX_API_TOKEN env)")
    parser.add_argument("--netbox-json", help="Path to local JSON bundle with {sites, racks, devices} for offline testing")
    parser.add_argument("--snmp-credential-name", default=None, help="Authorized Nexora SNMP credential name to bind")

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", dest="dry_run", action="store_true", default=True)
    mode.add_argument("--apply", dest="dry_run", action="store_false")

    parser.add_argument("--on-conflict", choices=("update", "skip"), default="update")
    parser.add_argument("--enrollment-mode", choices=("inventory_only", "identify", "monitor"), default="inventory_only")
    parser.add_argument("--auto-create-tags", action="store_true", default=False)
    parser.add_argument("--skip-sites", action="store_true", default=False)
    parser.add_argument("--skip-racks", action="store_true", default=False)
    parser.add_argument("--batch-size", type=int, default=MAX_BATCH_ITEMS)
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--poll-timeout", type=float, default=300.0)
    parser.add_argument("--no-gzip", action="store_true", default=False)
    parser.add_argument("--checkpoint", help="Path to JSON checkpoint file")
    parser.add_argument("--report-json", help="Path to write redacted JSON summary report")
    parser.add_argument("--errors-csv", help="Path to write row-level errors CSV")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    if not args.nexora_api_key:
        parser.error("--nexora-api-key or NEXORA_API_KEY env is required")

    if args.netbox_json:
        bundle = json.loads(Path(args.netbox_json).read_text(encoding="utf-8"))
        sites = list(bundle.get("sites") or [])
        racks = list(bundle.get("racks") or [])
        devices = list(bundle.get("devices") or [])
    else:
        if not args.netbox_url or not args.netbox_token:
            parser.error("--netbox-url and --netbox-token (or --netbox-json) are required")
        with NetBoxClient(args.netbox_url, args.netbox_token) as nb:
            sites = [] if args.skip_sites else nb.fetch_sites()
            racks = [] if args.skip_racks else nb.fetch_racks()
            devices = nb.fetch_devices()

    checkpoint = CheckpointStore(args.checkpoint, source="netbox") if args.checkpoint else None
    with NexoraOpenAPIClient(args.nexora_url, args.nexora_api_key, use_gzip=not args.no_gzip) as nexora:
        report = migrate_netbox(
            nexora_client=nexora,
            sites=sites,
            racks=racks,
            devices=devices,
            dry_run=args.dry_run,
            on_conflict=args.on_conflict,
            enrollment_mode=args.enrollment_mode,
            auto_create_tags=args.auto_create_tags,
            snmp_credential_name=args.snmp_credential_name,
            skip_sites=args.skip_sites,
            skip_racks=args.skip_racks,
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
    return 1 if (totals["failed"] > 0 or totals["invalid"] > 0 or report.metadata.get("aborted_after")) else 0


if __name__ == "__main__":
    raise SystemExit(main())
