"""Offline tests for tools/migrations/excel/migrate.py (CSV & XLSX)."""
from __future__ import annotations

import csv
import gzip
import json
from pathlib import Path
from typing import Any

import httpx
import openpyxl

from tools.migrations.common.client import NexoraOpenAPIClient
from tools.migrations.excel.migrate import migrate_excel, read_tabular_file

FIXTURES = Path(__file__).parent / "fixtures"


def _mock_nexora_handler(submitted: list[dict[str, Any]]):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/me":
            return httpx.Response(
                200,
                json={
                    "client_id": "cli_xls",
                    "public_id": "pub_xls",
                    "name": "excel-migrator",
                    "tenant_id": "tenant-default",
                    "source_code": "excel-cmdb",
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
            submitted.append(payload)
            return httpx.Response(
                202,
                json={
                    "batch_id": "imp_xls_1",
                    "attempt": 1,
                    "status": "queued",
                    "dry_run": payload["dry_run"],
                    "status_url": "/api/v1/import-jobs/imp_xls_1",
                    "created_at": "2026-12-15T04:00:00Z",
                },
            )
        if request.url.path == "/api/v1/import-jobs/imp_xls_1":
            count = len(submitted[-1]["items"])
            return httpx.Response(
                200,
                json={
                    "batch_id": "imp_xls_1",
                    "attempt": 1,
                    "resource_type": "asset",
                    "dry_run": submitted[-1]["dry_run"],
                    "status": "completed",
                    "summary": {"total": count, "created": count, "updated": 0, "unchanged": 0, "skipped": 0, "conflicts": 0, "invalid": 0, "failed": 0},
                    "items_url": "/api/v1/import-jobs/imp_xls_1/items",
                },
            )
        if request.url.path == "/api/v1/import-jobs/imp_xls_1/items":
            items = [
                {
                    "row": item["row"],
                    "row_index": idx,
                    "external_id": item["external_id"],
                    "action": "create",
                    "asset_id": f"ast_{idx}",
                    "stage_inventory": "succeeded",
                    "stage_identify": "skipped",
                    "stage_monitor": "skipped",
                    "retryable": False,
                }
                for idx, item in enumerate(submitted[-1]["items"])
            ]
            return httpx.Response(
                200,
                json={"batch_id": "imp_xls_1", "attempt": 1, "dry_run": submitted[-1]["dry_run"], "items": items, "has_more": False, "next_cursor": None},
            )
        return httpx.Response(404)

    return handler


def test_excel_csv_cleaning_leading_zeros_writeback_and_row_errors(tmp_path: Path) -> None:
    src_csv = tmp_path / "assets.csv"
    src_csv.write_text((FIXTURES / "assets_sample.csv").read_text(encoding="utf-8"), encoding="utf-8")
    out_csv = tmp_path / "assets_written.csv"
    err_csv = tmp_path / "errors.csv"

    submitted: list[dict[str, Any]] = []
    with NexoraOpenAPIClient("http://nexora.local", "nxk_test_xls123456", http_client=httpx.Client(transport=httpx.MockTransport(_mock_nexora_handler(submitted))), sleep_fn=lambda _: None) as client:
        report = migrate_excel(
            nexora_client=client,
            input_path=src_csv,
            dry_run=True,
            writeback_ids=True,
            output_path=out_csv,
        )

    assert len(submitted) == 1
    items = submitted[0]["items"]
    assert len(items) == 2

    # Row 2: leading zeros preserved, whitespace & CIDR cleaned, tags split
    assert items[0]["row"] == 2
    assert items[0]["external_id"] == "000123"
    assert items[0]["hostname"] == "BJ-SW-01"
    assert items[0]["management_ip"] == "10.1.1.2"
    assert items[0]["asset_tag"] == "000999"
    assert items[0]["serial_number"] == "00SN001"
    assert items[0]["start_u"] == 12
    assert items[0]["u_height"] == 2
    assert items[0]["tag_names"] == ["core", "prod"]

    # Row 3: generated stable external_id written back to output CSV
    assert items[1]["row"] == 3
    gen_ext_id = items[1]["external_id"]
    assert gen_ext_id.startswith("xls_")

    _, written_rows = read_tabular_file(out_csv)
    assert written_rows[0][1]["external_id"] == "000123"
    assert written_rows[1][1]["external_id"] == gen_ext_id

    # Row 4: local validation errors preserve original spreadsheet row number (row 4)
    report.export_errors_csv(err_csv)
    with err_csv.open("r", encoding="utf-8-sig", newline="") as fh:
        err_rows = list(csv.DictReader(fh))
    assert len(err_rows) == 2
    assert all(r["row"] == "4" for r in err_rows)
    assert {r["code"] for r in err_rows} == {"INVALID_IP", "INVALID_ASSET_TYPE"}


def test_excel_xlsx_leading_zero_preservation_and_writeback(tmp_path: Path) -> None:
    xlsx_in = tmp_path / "assets.xlsx"
    xlsx_out = tmp_path / "assets_out.xlsx"

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["主机名", "管理IP", "资产编号", "资产类型"])
    ws.append(["SH-SW-01", "10.20.1.5/24", "000777", "switch"])
    ws["C2"].number_format = "@"
    wb.save(xlsx_in)
    wb.close()

    submitted: list[dict[str, Any]] = []
    with NexoraOpenAPIClient("http://nexora.local", "nxk_test_xls123456", http_client=httpx.Client(transport=httpx.MockTransport(_mock_nexora_handler(submitted))), sleep_fn=lambda _: None) as client:
        migrate_excel(
            nexora_client=client,
            input_path=xlsx_in,
            dry_run=True,
            writeback_ids=True,
            output_path=xlsx_out,
        )

    assert len(submitted) == 1
    item = submitted[0]["items"][0]
    assert item["row"] == 2
    assert item["hostname"] == "SH-SW-01"
    assert item["management_ip"] == "10.20.1.5"
    assert item["asset_tag"] == "000777"
    assert item["asset_type"] == "network_device"
    assert item["external_id"].startswith("xls_")

    # Verify writeback added external_id column cleanly to .xlsx
    headers, rows = read_tabular_file(xlsx_out)
    assert headers[0] == "external_id"
    assert rows[0][1]["external_id"] == item["external_id"]
    assert rows[0][1]["资产编号"] == "000777"
