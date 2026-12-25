"""Offline tests for tools/migrations/zabbix/migrate.py."""
from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import httpx

from tools.migrations.common.checkpoint import CheckpointStore
from tools.migrations.common.client import NexoraOpenAPIClient
from tools.migrations.zabbix.migrate import ZabbixClient, map_zabbix_host_to_asset, migrate_zabbix

FIXTURES = Path(__file__).parent / "fixtures"


def test_zabbix_rpc_client_and_host_mapping() -> None:
    sample_hosts = json.loads((FIXTURES / "zabbix_hosts.json").read_text(encoding="utf-8"))
    captured_rpc: list[dict[str, Any]] = []

    def zbx_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_rpc.append({"headers": dict(request.headers), "body": body})
        return httpx.Response(200, json={"jsonrpc": "2.0", "result": sample_hosts, "id": body["id"]})

    with ZabbixClient(
        "https://zabbix.example.local/api_jsonrpc.php",
        "zbx_secret_token_999",
        http_client=httpx.Client(transport=httpx.MockTransport(zbx_handler)),
    ) as zbx:
        hosts = zbx.fetch_hosts()

    assert len(hosts) == 2
    assert captured_rpc[0]["body"]["method"] == "host.get"
    assert captured_rpc[0]["headers"]["authorization"] == "Bearer zbx_secret_token_999"

    site_map = {"Location/Beijing-DC": "Beijing DC1", "Location/Shanghai-DC": "Shanghai DC1"}
    item0 = map_zabbix_host_to_asset(
        hosts[0],
        row=1,
        site_group_map=site_map,
        snmp_credential_name="prod-snmp-v2c",
    )
    # Leading zeros preserved, SNMP interface preferred over Agent, CIDR stripped
    assert item0["external_id"] == "010587"
    assert item0["hostname"] == "BJ-Core-SW01"
    assert item0["management_ip"] == "10.1.1.2"
    assert item0["site_name"] == "Beijing DC1"
    assert item0["snmp_credential_name"] == "prod-snmp-v2c"
    assert item0["serial_number"] == "00SN123456"
    assert item0["asset_tag"] == "00042"
    assert "Core Switches" in item0["tag_names"]
    assert "Location/Beijing-DC" not in item0["tag_names"]
    assert "tier:core" in item0["tag_names"]
    assert "monitored" in item0["tag_names"]

    item1 = map_zabbix_host_to_asset(hosts[1], row=2, site_group_map=site_map)
    assert item1["external_id"] == "010588"
    assert item1["asset_type"] == "security"
    assert item1["status"] == "inactive"
    assert item1["site_name"] == "Shanghai DC1"


def test_zabbix_migrate_dry_run_and_apply_with_checkpoint(tmp_path: Path) -> None:
    sample_hosts = json.loads((FIXTURES / "zabbix_hosts.json").read_text(encoding="utf-8"))
    submitted_payloads: list[dict[str, Any]] = []

    def nexora_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/me":
            return httpx.Response(
                200,
                json={
                    "client_id": "cli_zbx",
                    "public_id": "pub_zbx",
                    "name": "zabbix-migrator",
                    "tenant_id": "tenant-default",
                    "source_code": "zabbix-bj",
                    "scopes": ["assets:write", "import_jobs:read"],
                    "allowed_site_ids": [],
                    "writable_fields": [],
                    "rate_limit_rpm": 120,
                    "max_active_jobs": 2,
                },
            )
        if request.url.path == "/api/v1/assets/batch-upsert":
            raw = gzip.decompress(request.content) if request.headers.get("content-encoding") == "gzip" else request.content
            payload = json.loads(raw.decode("utf-8"))
            submitted_payloads.append(payload)
            return httpx.Response(
                202,
                json={
                    "batch_id": f"imp_zbx_{len(submitted_payloads)}",
                    "attempt": 1,
                    "status": "queued",
                    "dry_run": payload["dry_run"],
                    "status_url": f"/api/v1/import-jobs/imp_zbx_{len(submitted_payloads)}",
                    "created_at": "2026-12-15T04:00:00Z",
                },
            )
        if request.url.path.startswith("/api/v1/import-jobs/") and not request.url.path.endswith("/items"):
            batch_id = request.url.path.rsplit("/", 1)[-1]
            dry = submitted_payloads[-1]["dry_run"]
            return httpx.Response(
                200,
                json={
                    "batch_id": batch_id,
                    "attempt": 1,
                    "resource_type": "asset",
                    "dry_run": dry,
                    "status": "completed",
                    "summary": {"total": 2, "created": 2, "updated": 0, "unchanged": 0, "skipped": 0, "conflicts": 0, "invalid": 0, "failed": 0},
                    "items_url": f"/api/v1/import-jobs/{batch_id}/items",
                },
            )
        if request.url.path.endswith("/items"):
            batch_id = request.url.path.split("/")[-2]
            return httpx.Response(
                200,
                json={
                    "batch_id": batch_id,
                    "attempt": 1,
                    "dry_run": submitted_payloads[-1]["dry_run"],
                    "items": [
                        {"row": 1, "row_index": 0, "external_id": "010587", "action": "create", "asset_id": "ast_1", "stage_inventory": "succeeded", "stage_identify": "skipped", "stage_monitor": "skipped", "retryable": False},
                        {"row": 2, "row_index": 1, "external_id": "010588", "action": "create", "asset_id": "ast_2", "stage_inventory": "succeeded", "stage_identify": "skipped", "stage_monitor": "skipped", "retryable": False},
                    ],
                    "has_more": False,
                    "next_cursor": None,
                },
            )
        return httpx.Response(404)

    ckpt = CheckpointStore(tmp_path / "zbx_ckpt.json", source="zabbix")
    with NexoraOpenAPIClient("http://nexora.local", "nxk_test_zbx123456", http_client=httpx.Client(transport=httpx.MockTransport(nexora_handler)), sleep_fn=lambda _: None) as client:
        dry_report = migrate_zabbix(
            nexora_client=client,
            hosts=sample_hosts,
            dry_run=True,
            enrollment_mode="identify",
            site_group_map={"Location/Beijing-DC": "Beijing DC1"},
            checkpoint=ckpt,
        )
        assert dry_report.total_summary()["created"] == 2
        assert submitted_payloads[0]["dry_run"] is True
        assert submitted_payloads[0]["enrollment_mode"] == "identify"

        # Apply run submits all 2 items (dry_run does not mark items as applied)
        apply_report = migrate_zabbix(
            nexora_client=client,
            hosts=sample_hosts,
            dry_run=False,
            enrollment_mode="monitor",
            site_group_map={"Location/Beijing-DC": "Beijing DC1"},
            checkpoint=ckpt,
        )
        assert apply_report.total_summary()["created"] == 2
        assert submitted_payloads[1]["dry_run"] is False
        assert submitted_payloads[1]["enrollment_mode"] == "monitor"

        # Re-running apply with same checkpoint skips already-succeeded items
        rerun_report = migrate_zabbix(
            nexora_client=client,
            hosts=sample_hosts,
            dry_run=False,
            checkpoint=ckpt,
        )
        assert rerun_report.total_summary()["total"] == 0
        assert len(submitted_payloads) == 2
