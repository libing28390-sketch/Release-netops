"""Contract compatibility tests verifying migration SDK payloads against live backend Open API v1 schemas."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

# Allow offline import of backend modules without a live PostgreSQL connection.
os.environ.setdefault("DATABASE_URL", "postgresql://offline:offline@127.0.0.1:5432/nexora_pytest_offline")

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from open_api.app import create_open_api_app
from open_api.auth import hash_api_key
from open_api.routes_batch import AssetBatchUpsertRequest, BatchUpsertRequest
from services.open_api_batch_service import (
    ASSET_PUBLIC_FIELDS as BACKEND_ASSET_FIELDS,
    RACK_PUBLIC_FIELDS as BACKEND_RACK_FIELDS,
    SITE_PUBLIC_FIELDS as BACKEND_SITE_FIELDS,
    TAG_PUBLIC_FIELDS as BACKEND_TAG_FIELDS,
    VALID_ASSET_TYPES as BACKEND_VALID_ASSET_TYPES,
)

from tools.migrations.common.client import NexoraOpenAPIClient
from tools.migrations.common.normalize import (
    ASSET_PUBLIC_FIELDS,
    RACK_PUBLIC_FIELDS,
    SITE_PUBLIC_FIELDS,
    TAG_PUBLIC_FIELDS,
    VALID_ASSET_TYPES,
)
from tools.migrations.excel.migrate import parse_excel_row, read_tabular_file
from tools.migrations.netbox.migrate import map_netbox_device, map_netbox_rack, map_netbox_site
from tools.migrations.zabbix.migrate import map_zabbix_host_to_asset

FIXTURES = Path(__file__).parent / "fixtures"


class _StubOpenAPIRepo:
    """Minimal in-memory repository for testing Open API v1 sub-app without a live DB."""

    def __init__(self, api_key: str) -> None:
        self._key_hash = hash_api_key(api_key)
        self.audit_logs: list[dict[str, Any]] = []

    def get_client_by_key_hash(self, key_hash: str) -> dict[str, Any] | None:
        if key_hash != self._key_hash:
            return None
        return {
            "id": "cli_contract_1",
            "public_id": "pub_contract_1",
            "name": "contract-test-client",
            "tenant_id": "tenant-default",
            "source_code": "contract-test",
            "key_hash": self._key_hash,
            "is_active": True,
            "revoked_at": None,
            "scopes": ["assets:read", "assets:write", "master_data:write", "import_jobs:read"],
            "allowed_site_ids": [],
            "writable_fields": [],
            "rate_limit_rpm": 120,
            "max_active_jobs": 2,
            "ip_allowlist": [],
            "status": "active",
            "expires_at": None,
        }

    def touch_client_last_used(self, client_id: str) -> None:
        return None

    def record_audit_log(self, entry: dict[str, Any]) -> None:
        self.audit_logs.append(entry)


def test_field_allowlists_match_backend_batch_service() -> None:
    assert SITE_PUBLIC_FIELDS == BACKEND_SITE_FIELDS
    assert RACK_PUBLIC_FIELDS == BACKEND_RACK_FIELDS
    assert TAG_PUBLIC_FIELDS == BACKEND_TAG_FIELDS
    assert ASSET_PUBLIC_FIELDS == BACKEND_ASSET_FIELDS
    assert VALID_ASSET_TYPES == BACKEND_VALID_ASSET_TYPES


def test_all_adapter_payloads_validate_against_backend_pydantic_models() -> None:
    # 1. Zabbix payloads
    zbx_hosts = json.loads((FIXTURES / "zabbix_hosts.json").read_text(encoding="utf-8"))
    zbx_items = [
        map_zabbix_host_to_asset(h, row=idx, site_group_map={"Location/Beijing-DC": "Beijing DC1"})
        for idx, h in enumerate(zbx_hosts, start=1)
    ]
    zbx_req = AssetBatchUpsertRequest(dry_run=True, on_conflict="update", enrollment_mode="identify", items=zbx_items)
    assert len(zbx_req.items) == 2
    for item in zbx_req.items:
        assert set(item.keys()) <= BACKEND_ASSET_FIELDS

    # 2. NetBox payloads (sites, racks, devices)
    nb_bundle = json.loads((FIXTURES / "netbox_export.json").read_text(encoding="utf-8"))
    site_items = [map_netbox_site(s, row=i) for i, s in enumerate(nb_bundle["sites"], start=1)]
    rack_items = [map_netbox_rack(r, row=i) for i, r in enumerate(nb_bundle["racks"], start=1)]
    dev_items = [map_netbox_device(d, row=i) for i, d in enumerate(nb_bundle["devices"], start=1)]

    BatchUpsertRequest(dry_run=True, items=site_items)
    BatchUpsertRequest(dry_run=True, items=rack_items)
    AssetBatchUpsertRequest(dry_run=True, items=dev_items)
    for item in site_items:
        assert set(item.keys()) <= BACKEND_SITE_FIELDS
    for item in rack_items:
        assert set(item.keys()) <= BACKEND_RACK_FIELDS
    for item in dev_items:
        assert set(item.keys()) <= BACKEND_ASSET_FIELDS

    # 3. Excel/CSV payloads
    _, rows = read_tabular_file(FIXTURES / "assets_sample.csv")
    xls_items = []
    for row_num, raw_row in rows:
        item, errs, _ = parse_excel_row(row_num, raw_row)
        if not errs and item is not None:
            xls_items.append(item)
    AssetBatchUpsertRequest(dry_run=True, items=xls_items)
    for item in xls_items:
        assert set(item.keys()) <= BACKEND_ASSET_FIELDS


def test_sdk_preflight_and_gzip_against_live_fastapi_sub_app() -> None:
    api_key = "nxk_live_contract_key_1234567890abcdef"
    stub_repo = _StubOpenAPIRepo(api_key)
    sub_app = create_open_api_app(repo=stub_repo)

    # Register a test-only echo endpoint on the sub_app to verify real GzipAndBodyCapMiddleware decompression
    @sub_app.post("/_test_gzip_echo")
    def _echo(payload: AssetBatchUpsertRequest) -> dict[str, Any]:
        return {"count": len(payload.items), "dry_run": payload.dry_run, "enrollment_mode": payload.enrollment_mode}

    root_app = FastAPI()
    root_app.mount("/api/v1", sub_app)

    with TestClient(root_app) as test_http:
        with NexoraOpenAPIClient("http://testserver", api_key, use_gzip=True, http_client=test_http) as client:
            me = client.check_scopes(["assets:write", "master_data:write", "import_jobs:read"])
            assert me["client_id"] == "cli_contract_1"
            assert me["source_code"] == "contract-test"
            assert "assets:write" in me["scopes"]

            resp = client._request(
                "POST",
                "/_test_gzip_echo",
                json_body={
                    "dry_run": True,
                    "on_conflict": "update",
                    "enrollment_mode": "identify",
                    "auto_create_tags": False,
                    "items": [{"row": 1, "external_id": "001", "hostname": "sw-01", "management_ip": "10.1.1.1"}],
                },
                idempotency_key="22222222-2222-4222-8222-222222222222",
                compress_gzip=True,
            )
            assert resp.status_code == 200
            assert resp.json() == {"count": 1, "dry_run": True, "enrollment_mode": "identify"}
