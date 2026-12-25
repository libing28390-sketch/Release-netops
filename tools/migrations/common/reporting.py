"""Redacted summary and row-level error reporting for Nexora migration tools."""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Any, Mapping, Sequence

_API_KEY_TOKEN_RE = re.compile(r"nxk_(?:live|test)_[A-Za-z0-9_-]{8,}")
_BEARER_TOKEN_RE = re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}")
_TOKEN_AUTH_RE = re.compile(r"(?i)(Token\s+)[A-Za-z0-9._~+/=-]{8,}")

_SENSITIVE_KEY_NAMES = frozenset(
    {
        "password",
        "encrypted_password",
        "normal_password",
        "admin_password",
        "enable_password",
        "private_key",
        "snmp_community",
        "snmp_auth_password",
        "snmp_priv_password",
        "api_key",
        "apikey",
        "key_hash",
        "secret",
        "token",
        "auth",
        "authorization",
        "x-api-key",
    }
)

SUMMARY_COUNTER_KEYS: tuple[str, ...] = (
    "total",
    "created",
    "updated",
    "unchanged",
    "skipped",
    "conflicts",
    "invalid",
    "failed",
)

ERROR_CSV_COLUMNS: tuple[str, ...] = (
    "resource_type",
    "batch_id",
    "row",
    "external_id",
    "action",
    "field",
    "code",
    "message",
    "stage_inventory",
    "stage_identify",
    "stage_monitor",
    "retryable",
)


def redact_string(value: str) -> str:
    """Mask Nexora API keys, Bearer tokens, and NetBox Token headers in free text."""
    text = _API_KEY_TOKEN_RE.sub("nxk_***REDACTED***", value)
    text = _BEARER_TOKEN_RE.sub(r"\1***REDACTED***", text)
    text = _TOKEN_AUTH_RE.sub(r"\1***REDACTED***", text)
    return text


def redact_value(value: Any) -> Any:
    """Recursively redact secret keys and token patterns before logging or exporting."""
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            key_lower = key_str.strip().lower()
            if (
                key_lower in _SENSITIVE_KEY_NAMES
                or "password" in key_lower
                or "secret" in key_lower
                or "private_key" in key_lower
                or "community" in key_lower
                or "api_key" in key_lower
            ):
                sanitized[key_str] = "***REDACTED***"
            else:
                sanitized[key_str] = redact_value(v)
        return sanitized
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        return redact_string(value)
    return value


@dataclass
class MigrationReport:
    """Aggregates batch summaries and row-level errors/conflicts with strict redaction."""

    source: str
    dry_run: bool
    batches: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    summary_by_resource: dict[str, dict[str, int]] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    def _ensure_resource_bucket(self, resource_type: str) -> dict[str, int]:
        bucket = self.summary_by_resource.get(resource_type)
        if bucket is None:
            bucket = {k: 0 for k in SUMMARY_COUNTER_KEYS}
            self.summary_by_resource[resource_type] = bucket
        return bucket

    def add_batch_result(
        self,
        *,
        resource_type: str,
        job_detail: Mapping[str, Any],
        items: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        batch_id = str(job_detail.get("batch_id") or "")
        summary = job_detail.get("summary") or {}
        bucket = self._ensure_resource_bucket(resource_type)
        for key in SUMMARY_COUNTER_KEYS:
            bucket[key] += int(summary.get(key) or 0)

        self.batches.append(
            redact_value(
                {
                    "resource_type": resource_type,
                    "batch_id": batch_id,
                    "attempt": int(job_detail.get("attempt") or 1),
                    "dry_run": bool(job_detail.get("dry_run", self.dry_run)),
                    "status": str(job_detail.get("status") or ""),
                    "summary": {k: int(summary.get(k) or 0) for k in SUMMARY_COUNTER_KEYS},
                }
            )
        )

        for item in items:
            action = str(item.get("action") or "")
            is_error = action in ("conflict", "invalid", "failed") or any(
                str(item.get(st) or "") == "failed"
                for st in ("stage_inventory", "stage_identify", "stage_monitor")
            )
            if is_error:
                self.add_error_row(
                    resource_type=resource_type,
                    batch_id=batch_id,
                    row=item.get("row"),
                    external_id=str(item.get("external_id") or ""),
                    action=action,
                    field_name=item.get("field"),
                    code=item.get("code"),
                    message=item.get("message"),
                    stage_inventory=str(item.get("stage_inventory") or ""),
                    stage_identify=str(item.get("stage_identify") or ""),
                    stage_monitor=str(item.get("stage_monitor") or ""),
                    retryable=bool(item.get("retryable", False)),
                )

    def add_local_error(
        self,
        *,
        resource_type: str,
        row: int | None,
        external_id: str,
        field_name: str,
        code: str,
        message: str,
    ) -> None:
        bucket = self._ensure_resource_bucket(resource_type)
        bucket["total"] += 1
        bucket["invalid"] += 1
        self.add_error_row(
            resource_type=resource_type,
            batch_id="local_validation",
            row=row,
            external_id=external_id,
            action="invalid",
            field_name=field_name,
            code=code,
            message=message,
            stage_inventory="failed",
            stage_identify="skipped",
            stage_monitor="skipped",
            retryable=False,
        )

    def add_error_row(
        self,
        *,
        resource_type: str,
        batch_id: str,
        row: int | None,
        external_id: str,
        action: str,
        field_name: str | None,
        code: str | None,
        message: str | None,
        stage_inventory: str = "",
        stage_identify: str = "",
        stage_monitor: str = "",
        retryable: bool = False,
    ) -> None:
        self.errors.append(
            redact_value(
                {
                    "resource_type": resource_type,
                    "batch_id": batch_id,
                    "row": row if row is not None else "",
                    "external_id": external_id,
                    "action": action,
                    "field": field_name or "",
                    "code": code or "",
                    "message": message or "",
                    "stage_inventory": stage_inventory,
                    "stage_identify": stage_identify,
                    "stage_monitor": stage_monitor,
                    "retryable": bool(retryable),
                }
            )
        )

    def total_summary(self) -> dict[str, int]:
        totals = {k: 0 for k in SUMMARY_COUNTER_KEYS}
        for bucket in self.summary_by_resource.values():
            for key in SUMMARY_COUNTER_KEYS:
                totals[key] += int(bucket.get(key) or 0)
        return totals

    def to_dict(self) -> dict[str, Any]:
        return redact_value(
            {
                "source": self.source,
                "dry_run": self.dry_run,
                "summary": self.total_summary(),
                "summary_by_resource": self.summary_by_resource,
                "batches": self.batches,
                "error_count": len(self.errors),
                "errors": self.errors,
                "metadata": self.metadata,
            }
        )

    def export_json(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = self.to_dict()
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return target

    def export_errors_csv(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8-sig", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(ERROR_CSV_COLUMNS))
            writer.writeheader()
            for row in self.errors:
                redacted = redact_value(row)
                writer.writerow({col: redacted.get(col, "") for col in ERROR_CSV_COLUMNS})
        return target

    def format_summary_text(self) -> str:
        mode_label = "DRY-RUN" if self.dry_run else "APPLY"
        totals = self.total_summary()
        lines = [
            f"[{self.source}] {mode_label} summary: "
            f"total={totals['total']} created={totals['created']} updated={totals['updated']} "
            f"unchanged={totals['unchanged']} skipped={totals['skipped']} "
            f"conflicts={totals['conflicts']} invalid={totals['invalid']} failed={totals['failed']}"
        ]
        for res_type, bucket in self.summary_by_resource.items():
            lines.append(
                f"  - {res_type}: total={bucket['total']} created={bucket['created']} "
                f"updated={bucket['updated']} unchanged={bucket['unchanged']} "
                f"skipped={bucket['skipped']} conflicts={bucket['conflicts']} "
                f"invalid={bucket['invalid']} failed={bucket['failed']}"
            )
        return "\n".join(lines)
