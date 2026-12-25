"""Excel/CSV -> Nexora Open Platform v1 migration CLI.

Features:
- Supports `.csv` (stdlib `csv`) and `.xlsx` (optional `openpyxl`).
- Preserves leading zeros on IDs/asset tags/serial numbers and original 1-based row numbers.
- Cleans whitespace and strips CIDR suffixes from IP addresses.
- Generates stable `external_id` when missing and optionally writes it back to the source
  (or output) file so subsequent runs never re-number rows by position.
- Supports dry-run preflight, live apply, checkpoint resume, and row-numbered error CSV export.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import os
from pathlib import Path
import sys
from typing import Any, Mapping, Sequence
import uuid

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tools.migrations.common.checkpoint import CheckpointStore
from tools.migrations.common.client import MAX_BATCH_ITEMS, NexoraOpenAPIClient
from tools.migrations.common.normalize import (
    ASSET_PUBLIC_FIELDS,
    clean_str,
    normalize_asset_type,
    normalize_u_position,
    sanitize_item_fields,
    strip_cidr_ip,
)
from tools.migrations.common.reporting import MigrationReport
from tools.migrations.common.runner import execute_batches

# Common Chinese/English column header aliases mapped to canonical Open API v1 keys
COLUMN_ALIASES: dict[str, str] = {
    "external_id": "external_id",
    "外部编号": "external_id",
    "资产编号": "asset_tag",
    "asset_tag": "asset_tag",
    "asset_type": "asset_type",
    "资产类型": "asset_type",
    "hostname": "hostname",
    "主机名": "hostname",
    "设备名称": "hostname",
    "management_ip": "management_ip",
    "管理ip": "management_ip",
    "管理地址": "management_ip",
    "business_ip": "business_ip",
    "业务ip": "business_ip",
    "serial_number": "serial_number",
    "序列号": "serial_number",
    "sn": "serial_number",
    "vendor": "vendor",
    "厂商": "vendor",
    "model": "model",
    "型号": "model",
    "platform": "platform",
    "平台": "platform",
    "device_role": "device_role",
    "设备角色": "device_role",
    "site_name": "site_name",
    "站点": "site_name",
    "站点名称": "site_name",
    "site_code": "site_code",
    "rack_name": "rack_name",
    "机柜": "rack_name",
    "机柜名称": "rack_name",
    "rack_code": "rack_code",
    "rack_position": "rack_position",
    "start_u": "start_u",
    "u位": "start_u",
    "u_height": "u_height",
    "高度": "u_height",
    "status": "status",
    "状态": "status",
    "department": "department",
    "部门": "department",
    "notes": "notes",
    "备注": "notes",
    "snmp_credential_name": "snmp_credential_name",
    "snmp凭据": "snmp_credential_name",
    "tag_names": "tag_names",
    "tags": "tag_names",
    "标签": "tag_names",
}


def _normalize_header(raw_header: Any) -> str:
    key = clean_str(raw_header).lower().replace(" ", "_")
    return COLUMN_ALIASES.get(key, key)


def _cell_to_preserved_str(value: Any) -> str:
    """Convert a CSV/XLSX cell to string without losing leading zeros or adding '.0' to integers."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return str(value).strip()
    return str(value).strip()


def generate_stable_external_id(row_data: Mapping[str, Any]) -> str:
    """Generate a stable external_id from natural immutable hints or fallback to random UUID.

    Never derives from row position so inserting/deleting rows cannot re-number existing assets.
    """
    hints = [
        clean_str(row_data.get("asset_tag")),
        clean_str(row_data.get("serial_number")),
        clean_str(row_data.get("hostname")),
        clean_str(row_data.get("management_ip")),
    ]
    non_empty = [h for h in hints if h]
    if non_empty:
        digest = hashlib.sha256("|".join(non_empty).encode("utf-8")).hexdigest()[:16]
        return f"xls_{digest}"
    return f"xls_{uuid.uuid4().hex[:16]}"


def read_tabular_file(
    path: str | Path,
    *,
    sheet_name: str | None = None,
) -> tuple[list[str], list[tuple[int, dict[str, str]]]]:
    """Read CSV or XLSX into `(raw_headers, [(excel_row_num, raw_row_dict), ...])`.

    Header is row 1; first data row is row 2.
    """
    src = Path(path)
    suffix = src.suffix.lower()
    if suffix == ".csv":
        with src.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.reader(fh)
            try:
                raw_headers = [clean_str(h) for h in next(reader)]
            except StopIteration:
                return [], []
            rows: list[tuple[int, dict[str, str]]] = []
            for row_num, values in enumerate(reader, start=2):
                if not any(clean_str(v) for v in values):
                    continue
                row_dict = {
                    raw_headers[i]: _cell_to_preserved_str(values[i]) if i < len(values) else ""
                    for i in range(len(raw_headers))
                    if raw_headers[i]
                }
                rows.append((row_num, row_dict))
            return raw_headers, rows

    if suffix in (".xlsx", ".xlsm"):
        try:
            import openpyxl
        except ImportError as exc:
            raise RuntimeError(
                "openpyxl is required to read .xlsx files. Install openpyxl or export as .csv."
            ) from exc

        wb = openpyxl.load_workbook(src, data_only=True)
        try:
            ws = wb[sheet_name] if sheet_name else wb.active
            iter_rows = ws.iter_rows(values_only=True)
            try:
                header_cells = next(iter_rows)
            except StopIteration:
                return [], []
            raw_headers = [clean_str(h) for h in header_cells]
            rows = []
            for row_num, values in enumerate(iter_rows, start=2):
                if not any(_cell_to_preserved_str(v) for v in values):
                    continue
                row_dict = {
                    raw_headers[i]: _cell_to_preserved_str(values[i]) if i < len(values) else ""
                    for i in range(len(raw_headers))
                    if raw_headers[i]
                }
                rows.append((row_num, row_dict))
            return raw_headers, rows
        finally:
            wb.close()

    raise ValueError(f"Unsupported file format: {src.suffix!r} (expected .csv or .xlsx)")


def writeback_external_ids(
    input_path: str | Path,
    *,
    output_path: str | Path,
    assigned_ids: Mapping[int, str],
    sheet_name: str | None = None,
) -> Path:
    """Write newly generated external_ids back to CSV or XLSX, preserving leading zeros as text."""
    src = Path(input_path)
    dst = Path(output_path)
    dst.parent.mkdir(parents=True, exist_ok=True)
    suffix = src.suffix.lower()

    if suffix == ".csv":
        with src.open("r", encoding="utf-8-sig", newline="") as fh:
            all_rows = list(csv.reader(fh))
        if not all_rows:
            return dst
        headers = [clean_str(h) for h in all_rows[0]]
        ext_col = next((i for i, h in enumerate(headers) if _normalize_header(h) == "external_id"), None)
        if ext_col is None:
            headers.insert(0, "external_id")
            ext_col = 0
            all_rows[0] = headers
            for r_idx in range(1, len(all_rows)):
                all_rows[r_idx].insert(0, "")

        for row_num, new_ext_id in assigned_ids.items():
            idx = row_num - 1
            if 1 <= idx < len(all_rows):
                while len(all_rows[idx]) <= ext_col:
                    all_rows[idx].append("")
                if not clean_str(all_rows[idx][ext_col]):
                    all_rows[idx][ext_col] = new_ext_id

        with dst.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerows(all_rows)
        return dst

    if suffix in (".xlsx", ".xlsm"):
        import openpyxl

        wb = openpyxl.load_workbook(src)
        try:
            ws = wb[sheet_name] if sheet_name else wb.active
            headers = [clean_str(ws.cell(row=1, column=c).value) for c in range(1, ws.max_column + 1)]
            ext_col_1based = next(
                (i + 1 for i, h in enumerate(headers) if _normalize_header(h) == "external_id"),
                None,
            )
            if ext_col_1based is None:
                ws.insert_cols(1)
                ext_col_1based = 1
                ws.cell(row=1, column=1, value="external_id")

            for row_num, new_ext_id in assigned_ids.items():
                cell = ws.cell(row=row_num, column=ext_col_1based)
                if not _cell_to_preserved_str(cell.value):
                    cell.value = str(new_ext_id)
                    cell.number_format = "@"
            wb.save(dst)
        finally:
            wb.close()
        return dst

    raise ValueError(f"Unsupported writeback format: {src.suffix!r}")


def parse_excel_row(
    row_num: int,
    raw_row: Mapping[str, str],
    *,
    default_asset_type: str = "network_device",
) -> tuple[dict[str, Any] | None, list[tuple[str, str, str]], str | None]:
    """Normalize and validate one spreadsheet row.

    Returns `(mapped_item_or_none, local_errors[(field, code, message)], generated_external_id_or_none)`.
    """
    canonical: dict[str, str] = {}
    for k, v in raw_row.items():
        norm_k = _normalize_header(k)
        if norm_k:
            canonical[norm_k] = clean_str(v)

    errors: list[tuple[str, str, str]] = []

    mgmt_ip, mgmt_err = strip_cidr_ip(canonical.get("management_ip"))
    if mgmt_err:
        errors.append(("management_ip", "INVALID_IP", mgmt_err))

    biz_ip, biz_err = strip_cidr_ip(canonical.get("business_ip"))
    if biz_err:
        errors.append(("business_ip", "INVALID_IP", biz_err))

    asset_type, type_err = normalize_asset_type(canonical.get("asset_type"), default=default_asset_type)
    if type_err:
        errors.append(("asset_type", "INVALID_ASSET_TYPE", type_err))

    hostname = clean_str(canonical.get("hostname"))
    if not hostname and asset_type == "network_device" and mgmt_ip:
        hostname = mgmt_ip
    if not hostname and not mgmt_ip:
        errors.append(("hostname", "MISSING_IDENTITY", "Either hostname or valid management_ip is required."))

    ext_id = clean_str(canonical.get("external_id"))
    generated_id: str | None = None
    if not ext_id:
        ext_id = generate_stable_external_id(
            {
                "asset_tag": canonical.get("asset_tag"),
                "serial_number": canonical.get("serial_number"),
                "hostname": hostname,
                "management_ip": mgmt_ip,
            }
        )
        generated_id = ext_id

    if errors:
        return None, errors, generated_id

    raw_tags = canonical.get("tag_names", "")
    tag_names = [t.strip() for t in raw_tags.replace(";", ",").split(",") if t.strip()] if raw_tags else []

    start_u = normalize_u_position(canonical.get("start_u") or canonical.get("rack_position"))
    raw_u_height = canonical.get("u_height")
    u_height: int | None = None
    if raw_u_height:
        try:
            u_height = int(float(raw_u_height))
        except ValueError:
            errors.append(("u_height", "INVALID_U_HEIGHT", f"Invalid u_height: {raw_u_height!r}"))
            return None, errors, generated_id

    raw_item: dict[str, Any] = {
        "row": int(row_num),
        "external_id": ext_id,
        "asset_type": asset_type,
        "hostname": hostname,
        "management_ip": mgmt_ip,
        "business_ip": biz_ip,
        "asset_tag": canonical.get("asset_tag", ""),
        "serial_number": canonical.get("serial_number", ""),
        "vendor": canonical.get("vendor", ""),
        "model": canonical.get("model", ""),
        "platform": canonical.get("platform", ""),
        "device_role": canonical.get("device_role", ""),
        "site_name": canonical.get("site_name", ""),
        "site_code": canonical.get("site_code", ""),
        "rack_name": canonical.get("rack_name", ""),
        "rack_code": canonical.get("rack_code", ""),
        "start_u": start_u,
        "u_height": u_height,
        "status": canonical.get("status", ""),
        "department": canonical.get("department", ""),
        "notes": canonical.get("notes", ""),
        "snmp_credential_name": canonical.get("snmp_credential_name", ""),
        "tag_names": tag_names,
    }
    return sanitize_item_fields(raw_item, ASSET_PUBLIC_FIELDS), [], generated_id


def migrate_excel(
    *,
    nexora_client: NexoraOpenAPIClient,
    input_path: str | Path,
    sheet_name: str | None = None,
    dry_run: bool = True,
    on_conflict: str = "update",
    enrollment_mode: str = "inventory_only",
    auto_create_tags: bool = False,
    default_asset_type: str = "network_device",
    writeback_ids: bool = False,
    output_path: str | Path | None = None,
    batch_size: int = MAX_BATCH_ITEMS,
    poll_interval: float = 1.0,
    poll_timeout: float = 300.0,
    checkpoint: CheckpointStore | None = None,
) -> MigrationReport:
    """Read CSV/XLSX, validate & clean rows, optionally write back external_ids, and batch-sync."""
    me = nexora_client.check_scopes(["assets:write", "import_jobs:read"])
    _, raw_rows = read_tabular_file(input_path, sheet_name=sheet_name)

    report = MigrationReport(
        source="excel",
        dry_run=dry_run,
        metadata={
            "source_code": me.get("source_code"),
            "input_file": str(input_path),
            "input_rows": len(raw_rows),
        },
    )

    valid_items: list[dict[str, Any]] = []
    assigned_ids: dict[int, str] = {}

    for row_num, raw_row in raw_rows:
        item, row_errors, gen_id = parse_excel_row(
            row_num,
            raw_row,
            default_asset_type=default_asset_type,
        )
        if gen_id is not None:
            assigned_ids[row_num] = gen_id
        if row_errors:
            ext_id = clean_str(raw_row.get("external_id")) or (gen_id or "")
            for field_name, code, message in row_errors:
                report.add_local_error(
                    resource_type="asset",
                    row=row_num,
                    external_id=ext_id,
                    field_name=field_name,
                    code=code,
                    message=message,
                )
            continue
        assert item is not None
        valid_items.append(item)

    if writeback_ids and assigned_ids:
        target_out = output_path or input_path
        written = writeback_external_ids(
            input_path,
            output_path=target_out,
            assigned_ids=assigned_ids,
            sheet_name=sheet_name,
        )
        report.metadata["writeback_file"] = str(written)
        report.metadata["generated_external_ids"] = len(assigned_ids)

    execute_batches(
        client=nexora_client,
        resource_type="asset",
        items=valid_items,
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
    parser = argparse.ArgumentParser(description="Migrate Excel/CSV asset sheets to Nexora Open Platform v1.")
    parser.add_argument("--input", required=True, help="Path to input .csv or .xlsx file")
    parser.add_argument("--sheet", default=None, help="Worksheet name for .xlsx files")
    parser.add_argument("--nexora-url", required=True, help="Nexora base URL")
    parser.add_argument("--nexora-api-key", default=os.environ.get("NEXORA_API_KEY", ""), help="Nexora API Key (or NEXORA_API_KEY env)")
    parser.add_argument("--default-asset-type", default="network_device")

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", dest="dry_run", action="store_true", default=True)
    mode.add_argument("--apply", dest="dry_run", action="store_false")

    parser.add_argument("--on-conflict", choices=("update", "skip"), default="update")
    parser.add_argument("--enrollment-mode", choices=("inventory_only", "identify", "monitor"), default="inventory_only")
    parser.add_argument("--auto-create-tags", action="store_true", default=False)
    parser.add_argument("--writeback-ids", action="store_true", default=False, help="Write generated external_id values back to CSV/XLSX")
    parser.add_argument("--output-file", default=None, help="Optional target path for --writeback-ids (defaults to in-place)")
    parser.add_argument("--batch-size", type=int, default=MAX_BATCH_ITEMS)
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--poll-timeout", type=float, default=300.0)
    parser.add_argument("--no-gzip", action="store_true", default=False)
    parser.add_argument("--checkpoint", help="Path to JSON checkpoint file")
    parser.add_argument("--report-json", help="Path to write redacted JSON summary report")
    parser.add_argument("--errors-csv", help="Path to write row-numbered errors CSV")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    if not args.nexora_api_key:
        parser.error("--nexora-api-key or NEXORA_API_KEY env is required")

    checkpoint = CheckpointStore(args.checkpoint, source="excel") if args.checkpoint else None
    with NexoraOpenAPIClient(args.nexora_url, args.nexora_api_key, use_gzip=not args.no_gzip) as nexora:
        report = migrate_excel(
            nexora_client=nexora,
            input_path=args.input,
            sheet_name=args.sheet,
            dry_run=args.dry_run,
            on_conflict=args.on_conflict,
            enrollment_mode=args.enrollment_mode,
            auto_create_tags=args.auto_create_tags,
            default_asset_type=args.default_asset_type,
            writeback_ids=args.writeback_ids,
            output_path=args.output_file,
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
