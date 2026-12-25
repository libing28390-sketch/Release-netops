"""Offline tests for tools/migrations/common (client, checkpoint, reporting, normalize)."""
from __future__ import annotations

import csv
import gzip
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from tools.migrations.common.checkpoint import CheckpointStore
from tools.migrations.common.client import NexoraAPIError, NexoraOpenAPIClient, chunk_items
from tools.migrations.common.normalize import normalize_asset_type, normalize_u_position, strip_cidr_ip
from tools.migrations.common.reporting import MigrationReport, redact_string, redact_value


def test_client_headers_gzip_and_retry_after() -> None:
    seen_requests: list[dict[str, Any]] = []
    sleeps: list[float] = []
    calls = {"batch": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(
            {
                "method": request.method,
                "path": request.url.path,
                "headers": dict(request.headers),
                "content": request.content,
            }
        )
        if request.url.path == "/api/v1/me":
            return httpx.Response(
                200,
                json={
                    "client_id": "cli_1",
                    "public_id": "pub_1",
                    "name": "test-client",
                    "tenant_id": "tenant-default",
                    "source_code": "zabbix-bj",
                    "scopes": ["assets:write", "import_jobs:read", "import_jobs:write"],
                    "allowed_site_ids": [],
                    "writable_fields": [],
                    "rate_limit_rpm": 120,
                    "max_active_jobs": 2,
                },
            )
        if request.url.path == "/api/v1/assets/batch-upsert":
            calls["batch"] += 1
            if calls["batch"] == 1:
                return httpx.Response(
                    429,
                    headers={"Retry-After": "3", "X-Request-Id": "req_429"},
                    json={"code": "RATE_LIMIT_EXCEEDED", "message": "Slow down", "request_id": "req_429", "details": []},
                )
            if calls["batch"] == 2:
                return httpx.Response(
                    503,
                    headers={"Retry-After": "1"},
                    json={"code": "SERVICE_UNAVAILABLE", "message": "Try again", "request_id": "req_503", "details": []},
                )
            return httpx.Response(
                202,
                headers={"Location": "/api/v1/import-jobs/imp_001", "Retry-After": "2"},
                json={
                    "batch_id": "imp_001",
                    "attempt": 1,
                    "status": "queued",
                    "dry_run": True,
                    "status_url": "/api/v1/import-jobs/imp_001",
                    "created_at": "2026-12-15T04:00:00Z",
                },
            )
        return httpx.Response(404, json={"code": "NOT_FOUND", "message": "not found", "request_id": "req_404"})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    with NexoraOpenAPIClient(
        "http://nexora.local",
        "nxk_live_secret_token_123456789",
        use_gzip=True,
        http_client=http_client,
        sleep_fn=sleeps.append,
    ) as client:
        me = client.check_scopes(["assets:write", "import_jobs:read"])
        assert me["source_code"] == "zabbix-bj"

        accepted = client.batch_upsert_assets(
            [{"row": 1, "external_id": "1001", "hostname": "sw-01", "management_ip": "10.1.1.1"}],
            dry_run=True,
            idempotency_key="11111111-1111-4111-8111-111111111111",
        )
        assert accepted["batch_id"] == "imp_001"
        assert accepted["_retry_after"] == 2.0

    # Retried on 429 (Retry-After=3) and 503 (Retry-After=1)
    assert sleeps == [3.0, 1.0]
    batch_reqs = [r for r in seen_requests if r["path"] == "/api/v1/assets/batch-upsert"]
    assert len(batch_reqs) == 3
    for req in batch_reqs:
        assert req["headers"]["authorization"] == "Bearer nxk_live_secret_token_123456789"
        assert req["headers"]["idempotency-key"] == "11111111-1111-4111-8111-111111111111"
        assert req["headers"]["x-request-id"].startswith("req_")
        assert req["headers"]["content-encoding"] == "gzip"
        decompressed = json.loads(gzip.decompress(req["content"]).decode("utf-8"))
        assert decompressed["dry_run"] is True
        assert decompressed["items"][0]["external_id"] == "1001"


def test_client_fail_closed_and_redacts_api_key_in_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            headers={"X-Request-Id": "req_auth_fail"},
            json={
                "code": "UNAUTHORIZED",
                "message": "Invalid key nxk_live_supersecret99999",
                "request_id": "req_auth_fail",
                "details": [],
            },
        )

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    with NexoraOpenAPIClient("http://nexora.local/api/v1", "nxk_live_supersecret99999", http_client=http_client) as client:
        with pytest.raises(NexoraAPIError) as exc_info:
            client.get_me()
    err = exc_info.value
    assert err.status_code == 401
    assert err.code == "UNAUTHORIZED"
    assert "nxk_live_supersecret99999" not in str(err)
    assert "nxk_***REDACTED***" in str(err)


def test_client_cursor_pagination_and_job_poll_and_retry() -> None:
    poll_count = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/import-jobs/imp_99":
            poll_count["n"] += 1
            status = "running" if poll_count["n"] == 1 else "partial_failed"
            return httpx.Response(
                200,
                json={
                    "batch_id": "imp_99",
                    "attempt": 1,
                    "resource_type": "asset",
                    "dry_run": False,
                    "status": status,
                    "summary": {"total": 2, "created": 1, "updated": 0, "unchanged": 0, "skipped": 0, "conflicts": 0, "invalid": 0, "failed": 1},
                    "items_url": "/api/v1/import-jobs/imp_99/items",
                },
            )
        if request.url.path == "/api/v1/import-jobs/imp_99/items":
            cursor = request.url.params.get("cursor")
            if not cursor:
                return httpx.Response(
                    200,
                    json={
                        "batch_id": "imp_99",
                        "attempt": 1,
                        "dry_run": False,
                        "items": [{"row": 1, "row_index": 0, "external_id": "a1", "action": "create", "stage_inventory": "succeeded", "stage_identify": "skipped", "stage_monitor": "skipped", "retryable": False}],
                        "has_more": True,
                        "next_cursor": "cur_page_2",
                    },
                )
            return httpx.Response(
                200,
                json={
                    "batch_id": "imp_99",
                    "attempt": 1,
                    "dry_run": False,
                    "items": [{"row": 2, "row_index": 1, "external_id": "a2", "action": "failed", "code": "SNMP_TIMEOUT", "message": "timeout", "stage_inventory": "succeeded", "stage_identify": "failed", "stage_monitor": "skipped", "retryable": True}],
                    "has_more": False,
                    "next_cursor": None,
                },
            )
        if request.url.path == "/api/v1/import-jobs/imp_99/retry":
            return httpx.Response(
                202,
                headers={"Retry-After": "1"},
                json={
                    "batch_id": "imp_99",
                    "attempt": 2,
                    "status": "queued",
                    "dry_run": False,
                    "status_url": "/api/v1/import-jobs/imp_99",
                    "created_at": "2026-12-15T04:01:00Z",
                },
            )
        return httpx.Response(404)

    sleeps: list[float] = []
    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    with NexoraOpenAPIClient("http://nexora.local", "nxk_test_validkey1234", http_client=http_client, sleep_fn=sleeps.append) as client:
        detail = client.wait_for_import_job("imp_99", poll_interval=0.2, timeout=10.0)
        assert detail["status"] == "partial_failed"
        assert poll_count["n"] == 2

        items = list(client.iter_import_job_items("imp_99", limit=1))
        assert [i["external_id"] for i in items] == ["a1", "a2"]

        retried = client.retry_import_job("imp_99")
        assert retried["attempt"] == 2
        assert retried["_retry_after"] == 1.0


def test_checkpoint_store_persists_idempotency_and_resumes(tmp_path: Path) -> None:
    ckpt_path = tmp_path / "ckpt.json"
    store = CheckpointStore(ckpt_path, source="zabbix")
    prep1 = store.prepare_batch(resource_type="asset", external_ids=["001", "002"], dry_run=False)
    # Reloading from disk must return the exact same Idempotency-Key for safe retry
    reloaded = CheckpointStore(ckpt_path, source="zabbix")
    prep2 = reloaded.prepare_batch(resource_type="asset", external_ids=["001", "002"], dry_run=False)
    assert prep1["idempotency_key"] == prep2["idempotency_key"]

    reloaded.record_batch_submitted(batch_key=prep2["batch_key"], batch_id="imp_100")
    reloaded.record_batch_completed(
        batch_key=prep2["batch_key"],
        batch_id="imp_100",
        status="partial_failed",
        attempt=1,
        items=[
            {"external_id": "001", "action": "create", "stage_inventory": "succeeded", "asset_id": "ast_1"},
            {"external_id": "002", "action": "failed", "stage_inventory": "failed"},
        ],
    )

    resumed = CheckpointStore(ckpt_path, source="zabbix")
    pending = resumed.filter_pending_items(
        "asset",
        [{"external_id": "001"}, {"external_id": "002"}, {"external_id": "003"}],
        dry_run=False,
    )
    assert [p["external_id"] for p in pending] == ["002", "003"]


def test_reporting_redacts_secrets_in_json_and_csv(tmp_path: Path) -> None:
    assert "secret123456" not in redact_string("Authorization: Bearer secret123456 and nxk_live_abcd12345678")
    redacted = redact_value({"api_key": "nxk_live_abcd12345678", "snmp_community": "private", "hostname": "sw-1"})
    assert redacted["api_key"] == "***REDACTED***"
    assert redacted["snmp_community"] == "***REDACTED***"
    assert redacted["hostname"] == "sw-1"

    report = MigrationReport(source="test", dry_run=True, metadata={"token": "raw_secret_tok"})
    report.add_batch_result(
        resource_type="asset",
        job_detail={
            "batch_id": "imp_1",
            "attempt": 1,
            "dry_run": True,
            "status": "partial_failed",
            "summary": {"total": 2, "created": 1, "updated": 0, "unchanged": 0, "skipped": 0, "conflicts": 1, "invalid": 0, "failed": 0},
        },
        items=[
            {"row": 5, "external_id": "005", "action": "conflict", "field": "management_ip", "code": "EXTERNAL_MAPPING_REQUIRED", "message": "leaked nxk_live_1234567890", "stage_inventory": "failed", "stage_identify": "skipped", "stage_monitor": "skipped", "retryable": False},
        ],
    )

    json_out = report.export_json(tmp_path / "summary.json")
    csv_out = report.export_errors_csv(tmp_path / "errors.csv")
    json_text = json_out.read_text(encoding="utf-8")
    csv_text = csv_out.read_text(encoding="utf-8-sig")
    assert "raw_secret_tok" not in json_text
    assert "nxk_live_1234567890" not in json_text
    assert "nxk_live_1234567890" not in csv_text
    with csv_out.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 1
    assert rows[0]["row"] == "5"
    assert rows[0]["external_id"] == "005"


def test_normalize_helpers() -> None:
    assert strip_cidr_ip(" 10.1.1.2/24 ") == ("10.1.1.2", None)
    assert strip_cidr_ip("2001:db8::1/64") == ("2001:db8::1", None)
    assert strip_cidr_ip("not-an-ip")[1] is not None
    assert normalize_asset_type("switch") == ("network_device", None)
    assert normalize_asset_type("firewall") == ("security", None)
    assert normalize_u_position("U12") == 12
    assert len(chunk_items([{"id": i} for i in range(450)], batch_size=200)) == 3
