"""Offline tests for tools/migrations/netbox/migrate.py."""
from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

import httpx

from tools.migrations.common.client import NexoraOpenAPIClient
from tools.migrations.netbox.migrate import (
    NetBoxClient,
    map_netbox_device,
    map_netbox_rack,
    map_netbox_site,
    migrate_netbox,
)

FIXTURES = Path(__file__).parent / "fixtures"


def test_netbox_client_pagination_and_mappers() -> None:
    bundle = json.loads((FIXTURES / "netbox_export.json").read_text(encoding="utf-8"))

    def nb_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Token nb_secret_token"
        if request.url.path == "/api/dcim/sites/":
            if request.url.params.get("offset") == "1":
                return httpx.Response(200, json={"count": 2, "next": None, "results": [{"id": 102, "name": "Shanghai DC2", "slug": "sh-dc2", "status": {"value": "active"}}]})
            return httpx.Response(
                200,
                json={"count": 2, "next": "https://netbox.local/api/dcim/sites/?offset=1", "results": bundle["sites"]},
            )
        if request.url.path == "/api/dcim/racks/":
            return httpx.Response(200, json={"count": 1, "next": None, "results": bundle["racks"]})
        if request.url.path == "/api/dcim/devices/":
            return httpx.Response(200, json={"count": 1, "next": None, "results": bundle["devices"]})
        return httpx.Response(404)

    with NetBoxClient("https://netbox.local", "nb_secret_token", http_client=httpx.Client(transport=httpx.MockTransport(nb_handler))) as nb:
        sites = nb.fetch_sites()
        racks = nb.fetch_racks()
        devices = nb.fetch_devices()

    assert len(sites) == 2
    s0 = map_netbox_site(sites[0], row=1)
    assert s0["external_id"] == "101"
    assert s0["site_code"] == "bj-dc1"
    assert s0["site_name"] == "Beijing DC1"

    r0 = map_netbox_rack(racks[0], row=1)
    assert r0["external_id"] == "201"
    assert r0["site_external_id"] == "101"
    assert r0["total_u"] == 42
    assert r0["room"] == "Room-A"

    d0 = map_netbox_device(devices[0], row=1)
    assert d0["external_id"] == "301"
    assert d0["hostname"] == "BJ-Core-SW01"
    assert d0["management_ip"] == "10.10.1.1"
    assert d0["site_external_id"] == "101"
    assert d0["rack_external_id"] == "201"
    assert d0["start_u"] == 40
    assert d0["u_height"] == 1
    assert d0["vendor"] == "H3C"
    assert d0["model"] == "S6850-56HF"
    assert d0["serial_number"] == "00H3C998877"
    assert d0["asset_tag"] == "001001"
    assert d0["tag_names"] == ["core", "netbox-sync"]


def test_netbox_ordered_sync_waits_for_each_dependency_stage() -> None:
    bundle = json.loads((FIXTURES / "netbox_export.json").read_text(encoding="utf-8"))
    event_log: list[str] = []
    job_polls: dict[str, int] = {}

    def nexora_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/me":
            return httpx.Response(
                200,
                json={
                    "client_id": "cli_nb",
                    "public_id": "pub_nb",
                    "name": "netbox-sync",
                    "tenant_id": "tenant-default",
                    "source_code": "netbox-prod",
                    "scopes": ["master_data:write", "assets:write", "import_jobs:read"],
                    "allowed_site_ids": [],
                    "writable_fields": [],
                    "rate_limit_rpm": 120,
                    "max_active_jobs": 2,
                },
            )
        if path in ("/api/v1/sites/batch-upsert", "/api/v1/racks/batch-upsert", "/api/v1/assets/batch-upsert"):
            stage = path.split("/")[3]  # sites | racks | assets
            event_log.append(f"submit:{stage}")
            batch_id = f"imp_{stage}_1"
            job_polls[batch_id] = 0
            return httpx.Response(
                202,
                json={
                    "batch_id": batch_id,
                    "attempt": 1,
                    "status": "queued",
                    "dry_run": False,
                    "status_url": f"/api/v1/import-jobs/{batch_id}",
                    "created_at": "2026-12-15T04:00:00Z",
                },
            )
        if path.startswith("/api/v1/import-jobs/") and not path.endswith("/items"):
            batch_id = path.rsplit("/", 1)[-1]
            job_polls[batch_id] += 1
            stage = batch_id.split("_")[1]
            status = "running" if job_polls[batch_id] == 1 else "completed"
            if status == "completed":
                event_log.append(f"completed:{stage}")
            return httpx.Response(
                200,
                json={
                    "batch_id": batch_id,
                    "attempt": 1,
                    "resource_type": stage.rstrip("s"),
                    "dry_run": False,
                    "status": status,
                    "summary": {"total": 1, "created": 1, "updated": 0, "unchanged": 0, "skipped": 0, "conflicts": 0, "invalid": 0, "failed": 0},
                    "items_url": f"/api/v1/import-jobs/{batch_id}/items",
                },
            )
        if path.endswith("/items"):
            batch_id = path.split("/")[-2]
            return httpx.Response(
                200,
                json={"batch_id": batch_id, "attempt": 1, "dry_run": False, "items": [], "has_more": False, "next_cursor": None},
            )
        return httpx.Response(404)

    with NexoraOpenAPIClient("http://nexora.local", "nxk_test_nb123456", http_client=httpx.Client(transport=httpx.MockTransport(nexora_handler)), sleep_fn=lambda _: None) as client:
        report = migrate_netbox(
            nexora_client=client,
            sites=bundle["sites"],
            racks=bundle["racks"],
            devices=bundle["devices"],
            dry_run=False,
        )

    assert event_log == [
        "submit:sites",
        "completed:sites",
        "submit:racks",
        "completed:racks",
        "submit:assets",
        "completed:assets",
    ]
    assert report.total_summary()["created"] == 3


def test_netbox_aborts_downstream_when_sites_fail_completely() -> None:
    bundle = json.loads((FIXTURES / "netbox_export.json").read_text(encoding="utf-8"))
    submitted_paths: list[str] = []

    def nexora_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/v1/me":
            return httpx.Response(
                200,
                json={
                    "client_id": "cli_nb",
                    "public_id": "pub_nb",
                    "name": "netbox-sync",
                    "tenant_id": "tenant-default",
                    "source_code": "netbox-prod",
                    "scopes": ["master_data:write", "assets:write", "import_jobs:read"],
                    "allowed_site_ids": [],
                    "writable_fields": [],
                    "rate_limit_rpm": 120,
                    "max_active_jobs": 2,
                },
            )
        if path.endswith("/batch-upsert"):
            submitted_paths.append(path)
            return httpx.Response(
                202,
                json={"batch_id": "imp_site_fail", "attempt": 1, "status": "queued", "dry_run": False, "status_url": "/api/v1/import-jobs/imp_site_fail", "created_at": "2026-12-15T04:00:00Z"},
            )
        if path == "/api/v1/import-jobs/imp_site_fail":
            return httpx.Response(
                200,
                json={
                    "batch_id": "imp_site_fail",
                    "attempt": 1,
                    "resource_type": "site",
                    "dry_run": False,
                    "status": "failed",
                    "summary": {"total": 1, "created": 0, "updated": 0, "unchanged": 0, "skipped": 0, "conflicts": 0, "invalid": 0, "failed": 1},
                    "items_url": "/api/v1/import-jobs/imp_site_fail/items",
                },
            )
        if path == "/api/v1/import-jobs/imp_site_fail/items":
            return httpx.Response(
                200,
                json={"batch_id": "imp_site_fail", "attempt": 1, "dry_run": False, "items": [{"row": 1, "row_index": 0, "external_id": "101", "action": "failed", "code": "DB_ERROR", "message": "boom", "stage_inventory": "failed", "stage_identify": "skipped", "stage_monitor": "skipped", "retryable": True}], "has_more": False, "next_cursor": None},
            )
        return httpx.Response(404)

    with NexoraOpenAPIClient("http://nexora.local", "nxk_test_nb123456", http_client=httpx.Client(transport=httpx.MockTransport(nexora_handler)), sleep_fn=lambda _: None) as client:
        report = migrate_netbox(
            nexora_client=client,
            sites=bundle["sites"],
            racks=bundle["racks"],
            devices=bundle["devices"],
            dry_run=False,
        )

    assert submitted_paths == ["/api/v1/sites/batch-upsert"]
    assert report.metadata["aborted_after"] == "site"
    assert report.total_summary()["failed"] == 1
