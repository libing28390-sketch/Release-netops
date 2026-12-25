"""Batch sync service for Nexora Open Platform Phase 1 (PR-05 / PR-06).

Implements strict-order async batch job enqueue (idempotency BEFORE active job quota),
In-Batch Reservation Set collision checks (both dry_run and live), master data & asset
batch-upsert, cursor-paginated item queries, and stage-aware in-place attempt retry.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field as dc_field
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import re
from typing import Any, Iterator, Mapping, Sequence
import uuid

from database.core import get_db_connection
from open_api.auth import OpenAPIClientContext, OpenAPIError, client_context_from_record
from open_api.schemas import redact_sensitive_data
from repository.open_api_repository import DEFAULT_IDEMPOTENCY_TTL_SECONDS, OpenApiRepository

MAX_BATCH_ITEMS = 200
DEFAULT_JOB_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days
_IDEMPOTENCY_KEY_RE = re.compile(r"^[\x21-\x7e]{1,128}$")
_U_POSITION_RE = re.compile(r"^[uU]?(\d{1,3})$")

ASSET_PUBLIC_FIELDS: frozenset[str] = frozenset({
    "row", "external_id", "asset_type", "hostname", "management_ip", "business_ip",
    "asset_tag", "serial_number", "vendor", "model", "platform", "device_role",
    "site_id", "site_public_id", "site_external_id", "site_code", "site_name",
    "rack_id", "rack_public_id", "rack_external_id", "rack_code", "rack_name",
    "rack_position", "start_u", "planned_start_u", "u_height", "status",
    "lifecycle_status", "department", "notes", "vlan", "uplink_switch", "uplink_port",
    "snmp_credential_id", "snmp_credential_name", "credential_id", "tag_names",
    "expected_version",
})
SITE_PUBLIC_FIELDS: frozenset[str] = frozenset({
    "row", "external_id", "site_code", "site_name", "country", "state_province",
    "city", "district", "timezone", "address", "status",
})
RACK_PUBLIC_FIELDS: frozenset[str] = frozenset({
    "row", "external_id", "site_id", "site_public_id", "site_external_id",
    "site_code", "site_name", "rack_code", "rack_name", "floor", "room",
    "row_name", "rack_row", "total_u", "status", "description",
})
TAG_PUBLIC_FIELDS: frozenset[str] = frozenset({
    "row", "external_id", "category", "code", "label", "label_zh", "color",
    "description", "is_active",
})
VALID_ASSET_TYPES: frozenset[str] = frozenset({
    "network_device", "server", "storage", "security", "power", "optical", "other",
})
_SITE_UPDATABLE_FIELDS = (
    "site_code", "site_name", "country", "state_province", "city",
    "district", "timezone", "address", "status",
)
_ASSET_OPTIONAL_STR_FIELDS = (
    "vendor", "model", "platform", "device_role", "status",
    "lifecycle_status", "department", "notes", "vlan",
)
_ASSET_IDENTITY_COLS = ("management_ip", "hostname", "asset_tag", "serial_number")
_ACTION_TO_SUMMARY_KEY = {
    "create": "created", "update": "updated", "unchanged": "unchanged",
    "skip": "skipped", "conflict": "conflicts", "invalid": "invalid", "failed": "failed",
}
_TENANT_EXPR = "COALESCE(tenant_id, 'tenant-default')"
_SITE_TENANT_EXPR = "COALESCE(s.tenant_id, 'tenant-default')"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | str | None = None) -> str:
    if isinstance(dt, str):
        return dt
    return (dt or _utc_now()).astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _encode_jsonb(value: Any, default: Any) -> str:
    return json.dumps(default if value is None else value, ensure_ascii=False, separators=(",", ":"))


def _decode_jsonb(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return default
    return value


def empty_summary(total: int = 0) -> dict[str, int]:
    return {
        "total": int(total), "created": 0, "updated": 0, "unchanged": 0,
        "skipped": 0, "conflicts": 0, "invalid": 0, "failed": 0,
    }


def _api_error(status: int, code: str, message: str, *, field: str | None = None, detail_code: str | None = None, detail_msg: str | None = None, headers: dict[str, str] | None = None) -> OpenAPIError:
    details = [{"field": field, "code": detail_code or code, "message": detail_msg or message}] if field else None
    return OpenAPIError(status, code, message, details=details, headers=headers)


@contextmanager
def _tx_conn(conn=None, *, rollback_on_error: bool = False) -> Iterator[Any]:
    owns = conn is None
    db_conn = conn if conn is not None else get_db_connection()
    try:
        yield db_conn, owns
    except Exception:
        if rollback_on_error and owns:
            try:
                db_conn.rollback()
            except Exception:
                pass
        raise
    finally:
        if owns:
            db_conn.close()


def validate_idempotency_key(raw_key: str | None) -> str:
    if raw_key is None or not str(raw_key).strip():
        raise _api_error(
            400, "MISSING_IDEMPOTENCY_KEY",
            "Idempotency-Key header is required for write requests.",
            field="Idempotency-Key", detail_msg="Header is required.",
        )
    key = str(raw_key).strip()
    if not _IDEMPOTENCY_KEY_RE.match(key):
        raise _api_error(
            400, "INVALID_IDEMPOTENCY_KEY",
            "Idempotency-Key must be 1..128 printable ASCII characters without whitespace.",
            field="Idempotency-Key", detail_msg="Invalid header format.",
        )
    return key


def compute_request_hash(operation: str, payload: Mapping[str, Any]) -> str:
    canonical = json.dumps({"op": operation, "payload": payload}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def normalize_ip_address(raw_ip: str | None) -> tuple[str, str | None]:
    """Normalize IPv4/IPv6 address, stripping optional CIDR prefix length."""
    text = str(raw_ip or "").strip()
    if not text:
        return "", None
    try:
        return str(ipaddress.ip_interface(text).ip if "/" in text else ipaddress.ip_address(text)), None
    except ValueError:
        kind = "IP/CIDR" if "/" in text else "IPv4/IPv6"
        return "", f"Invalid {kind} address: {text!r}"


def parse_start_u(item: Mapping[str, Any]) -> tuple[int | None, str | None]:
    """Extract starting U position from start_u / planned_start_u / numeric rack_position."""
    raw = item.get("start_u")
    if raw is None:
        raw = item.get("planned_start_u")
    if raw is None:
        rp = item.get("rack_position")
        if rp is not None and str(rp).strip():
            m = _U_POSITION_RE.match(str(rp).strip())
            if m:
                raw = int(m.group(1))
    if raw is None or str(raw).strip() == "":
        return None, None
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return None, f"Invalid start_u value: {raw!r}"
    return (val, None) if val >= 1 else (None, f"start_u must be >= 1, got {val}")


def compute_u_range(start_u: int | None, u_height: int | None) -> tuple[int, ...]:
    if start_u is None:
        return ()
    return tuple(range(start_u, start_u + max(1, int(u_height or 1))))


@dataclass
class ItemExecutionOutcome:
    action: str  # create | update | unchanged | skip | conflict | invalid | failed
    resource_public_id: str | None = None
    field: str | None = None
    code: str | None = None
    message: str | None = None
    changes: dict[str, Any] = dc_field(default_factory=dict)
    stage_inventory: str = "succeeded"
    retryable: bool = False


def _fail(action: str, field: str, code: str, message: str) -> ItemExecutionOutcome:
    return ItemExecutionOutcome(action=action, field=field, code=code, message=message, stage_inventory="failed")


def _invalid(field: str, code: str, message: str) -> ItemExecutionOutcome:
    return _fail("invalid", field, code, message)


def _conflict(field: str, code: str, message: str) -> ItemExecutionOutcome:
    return _fail("conflict", field, code, message)


def _ok(action: str, public_id: str | None = None, changes: dict[str, Any] | None = None) -> ItemExecutionOutcome:
    return ItemExecutionOutcome(action=action, resource_public_id=public_id, changes=changes or {}, stage_inventory="succeeded")


class InBatchReservationSet:
    """Tracks in-batch uniqueness keys so collisions are caught in BOTH dry_run and live."""

    def __init__(self) -> None:
        self.external_ids: dict[str, list[int]] = {}
        self.management_ips: dict[str, list[int]] = {}
        self.hostnames: dict[str, list[int]] = {}
        self.asset_tags: dict[str, list[int]] = {}
        self.rack_u_slots: dict[tuple[str, int], list[int]] = {}
        self.site_codes: dict[str, list[int]] = {}
        self.rack_codes: dict[str, list[int]] = {}
        self.rack_site_names: dict[tuple[str, str], list[int]] = {}
        self.tag_codes: dict[str, list[int]] = {}

    @staticmethod
    def _add(bucket: dict[Any, list[int]], key: Any, row_index: int) -> None:
        bucket.setdefault(key, []).append(row_index)

    @staticmethod
    def _add_lower(bucket: dict[str, list[int]], value: str, row_index: int) -> None:
        if value:
            bucket.setdefault(value.strip().lower(), []).append(row_index)

    @staticmethod
    def _collect(specs: Sequence[tuple[dict[Any, list[int]], str, Any]]) -> dict[int, tuple[str, str]]:
        collisions: dict[int, tuple[str, str]] = {}
        for bucket, field_name, msg_fn in specs:
            for key, rows in bucket.items():
                if len(rows) > 1:
                    entry = (field_name, msg_fn(key))
                    for r in rows:
                        collisions.setdefault(r, entry)
        return collisions

    def register_external_id(self, row_index: int, external_id: str) -> None:
        key = external_id.strip()
        if key:
            self._add(self.external_ids, key, row_index)

    def duplicate_external_id_rows(self) -> dict[int, str]:
        return {r: ext_id for ext_id, rows in self.external_ids.items() if len(rows) > 1 for r in rows}

    def register_asset_keys(self, row_index: int, *, management_ip: str = "", hostname: str = "", asset_tag: str = "", rack_id: str | None = None, u_slots: tuple[int, ...] = ()) -> None:
        self._add_lower(self.management_ips, management_ip, row_index)
        self._add_lower(self.hostnames, hostname, row_index)
        self._add_lower(self.asset_tags, asset_tag, row_index)
        if rack_id and u_slots:
            for u in u_slots:
                self._add(self.rack_u_slots, (rack_id, u), row_index)

    def asset_collision_map(self) -> dict[int, tuple[str, str]]:
        return self._collect([
            (self.management_ips, "management_ip", lambda ip: f"In-batch management_ip collision on '{ip}'."),
            (self.hostnames, "hostname", lambda h: f"In-batch hostname collision on '{h}'."),
            (self.asset_tags, "asset_tag", lambda t: f"In-batch asset_tag collision on '{t}'."),
            (self.rack_u_slots, "rack_position", lambda k: f"In-batch rack U-slot collision on rack '{k[0]}' U{k[1]}."),
        ])

    def register_site_code(self, row_index: int, site_code: str) -> None:
        self._add_lower(self.site_codes, site_code, row_index)

    def site_collision_map(self) -> dict[int, tuple[str, str]]:
        return self._collect([(self.site_codes, "site_code", lambda c: f"In-batch site_code collision on '{c}'.")])

    def register_rack_keys(self, row_index: int, *, rack_code: str = "", site_id: str = "", rack_name: str = "") -> None:
        self._add_lower(self.rack_codes, rack_code, row_index)
        if site_id and rack_name:
            self._add(self.rack_site_names, (site_id, rack_name.strip().lower()), row_index)

    def rack_collision_map(self) -> dict[int, tuple[str, str]]:
        return self._collect([
            (self.rack_codes, "rack_code", lambda c: f"In-batch rack_code collision on '{c}'."),
            (self.rack_site_names, "rack_name", lambda k: f"In-batch rack_name collision on '{k[1]}' within site '{k[0]}'."),
        ])

    def register_tag_code(self, row_index: int, code: str) -> None:
        self._add_lower(self.tag_codes, code, row_index)

    def tag_collision_map(self) -> dict[int, tuple[str, str]]:
        return self._collect([(self.tag_codes, "code", lambda c: f"In-batch tag code collision on '{c}'.")])


def _serialize_row(row: Any, *, json_defaults: Mapping[str, Any], bool_fields: Sequence[str], ts_fields: Sequence[str]) -> dict[str, Any]:
    data = dict(row)
    for col, default in json_defaults.items():
        data[col] = _decode_jsonb(data.get(col), default)
    for col in bool_fields:
        data[col] = bool(data.get(col, False))
    for col in ts_fields:
        if data.get(col) is not None:
            data[col] = _utc_iso(data[col])
    return data


def _serialize_job_row(row: Any) -> dict[str, Any]:
    return _serialize_row(
        row,
        json_defaults={"summary_json": empty_summary()},
        bool_fields=("dry_run", "auto_create_tags"),
        ts_fields=("created_at", "started_at", "finished_at", "lease_expires_at", "expires_at"),
    )


def _serialize_item_row(row: Any) -> dict[str, Any]:
    return _serialize_row(
        row,
        json_defaults={"payload_json": {}, "changes_json": {}},
        bool_fields=("retryable",),
        ts_fields=("created_at", "updated_at"),
    )


def _accepted_response(batch_id: str, attempt: int, dry_run: bool, created_at: str) -> tuple[int, dict[str, Any], dict[str, str]]:
    body = {
        "batch_id": batch_id, "attempt": attempt, "status": "queued",
        "dry_run": bool(dry_run), "status_url": f"/api/v1/import-jobs/{batch_id}",
        "created_at": created_at,
    }
    return 202, body, {"Location": f"/api/v1/import-jobs/{batch_id}", "Retry-After": "2"}


def _check_active_quota(db_conn, client: OpenAPIClientContext, *, rollback_on_exceed: bool = False) -> None:
    row = db_conn.execute(
        "SELECT COUNT(*) AS cnt FROM open_api_import_jobs WHERE client_id = ? AND status IN ('queued', 'running')",
        (client.id,),
    ).fetchone()
    if int(row["cnt"] if row else 0) >= client.max_active_jobs:
        if rollback_on_exceed:
            db_conn.rollback()
        raise _api_error(
            429, "ACTIVE_JOB_QUOTA_EXCEEDED",
            f"Active import job quota exceeded (max {client.max_active_jobs} active jobs per client).",
            headers={"Retry-After": "5"},
        )


def _check_job_scopes(client: OpenAPIClientContext, resource_type: str, *, enrollment_mode: str, auto_create_tags: bool, for_retry: bool) -> None:
    scopes = client.scopes
    if resource_type == "asset":
        if for_retry and "assets:write" not in scopes:
            raise OpenAPIError(403, "INSUFFICIENT_SCOPE", "Client no longer holds 'assets:write' scope.")
        if not for_retry and auto_create_tags and "tags:create" not in scopes:
            raise OpenAPIError(403, "INSUFFICIENT_SCOPE", "auto_create_tags requires 'tags:create' scope.")
        if enrollment_mode in ("identify", "monitor") and "identify:trigger" not in scopes:
            msg = "Client no longer holds 'identify:trigger' scope." if for_retry else "enrollment_mode requires 'identify:trigger' scope."
            raise OpenAPIError(403, "INSUFFICIENT_SCOPE", msg)
        if enrollment_mode == "monitor" and "monitor:enroll" not in scopes:
            msg = "Client no longer holds 'monitor:enroll' scope." if for_retry else "enrollment_mode='monitor' requires 'monitor:enroll' scope."
            raise OpenAPIError(403, "INSUFFICIENT_SCOPE", msg)
    elif for_retry and resource_type in ("site", "rack") and "master_data:write" not in scopes:
        raise OpenAPIError(403, "INSUFFICIENT_SCOPE", "Client no longer holds 'master_data:write' scope.")
    elif for_retry and resource_type == "tag" and "master_data:write" not in scopes and "tags:create" not in scopes:
        raise OpenAPIError(403, "INSUFFICIENT_SCOPE", "Client lacks tag write scope.")


def _load_authorized_job(db_conn, client: OpenAPIClientContext, batch_id: str, *, for_update: bool = False) -> dict[str, Any]:
    suffix = " FOR UPDATE" if for_update else ""
    row = db_conn.execute(
        f"SELECT * FROM open_api_import_jobs WHERE batch_id = ? AND tenant_id = ?{suffix}",
        (batch_id, client.tenant_id),
    ).fetchone()
    if row is None:
        raise OpenAPIError(404, "IMPORT_JOB_NOT_FOUND", "Import job not found or outside authorized scope.")
    job = _serialize_job_row(row)
    if job["client_id"] != client.id and job["source_code"] != client.source_code:
        raise OpenAPIError(404, "IMPORT_JOB_NOT_FOUND", "Import job not found or outside authorized scope.")
    return job


# ==============================================================================
# 1. Enqueue (Strict Entry Order: Idempotency BEFORE Active Job Quota)
# ==============================================================================


def enqueue_batch_job(
    *,
    client: OpenAPIClientContext,
    resource_type: str,
    operation: str,
    idempotency_key: str,
    items: list[dict[str, Any]],
    dry_run: bool = False,
    on_conflict: str = "update",
    enrollment_mode: str = "inventory_only",
    auto_create_tags: bool = False,
    conn=None,
) -> tuple[int, dict[str, Any], dict[str, str]]:
    """Validate idempotency, enforce active-job quota, and persist job + items atomically."""
    if resource_type not in ("asset", "site", "rack", "tag"):
        raise OpenAPIError(400, "INVALID_RESOURCE_TYPE", f"Unsupported resource_type: {resource_type}")
    if not items or len(items) > MAX_BATCH_ITEMS:
        raise _api_error(
            422, "VALIDATION_ERROR",
            f"items must contain between 1 and {MAX_BATCH_ITEMS} entries.",
            field="items", detail_code="INVALID_BATCH_SIZE", detail_msg=f"Expected 1..{MAX_BATCH_ITEMS} items.",
        )

    _check_job_scopes(client, resource_type, enrollment_mode=enrollment_mode, auto_create_tags=auto_create_tags, for_retry=False)
    clean_key = validate_idempotency_key(idempotency_key)
    request_hash = compute_request_hash(operation, {
        "resource_type": resource_type, "dry_run": bool(dry_run), "on_conflict": on_conflict,
        "enrollment_mode": enrollment_mode, "auto_create_tags": bool(auto_create_tags), "items": items,
    })

    now = _utc_now()
    created_at_iso = _utc_iso(now)
    job_expires_at = now + timedelta(seconds=DEFAULT_JOB_TTL_SECONDS)
    idem_expires_at = now + timedelta(seconds=DEFAULT_IDEMPOTENCY_TTL_SECONDS)

    with _tx_conn(conn, rollback_on_error=True) as (db_conn, owns_conn):
        # Step 1: Idempotency-Key check FIRST (before active job quota!)
        db_conn.execute(
            "DELETE FROM open_api_idempotency_keys WHERE client_id = ? AND operation = ? AND idempotency_key = ? AND expires_at <= ?",
            (client.id, operation, clean_key, now),
        )
        idem_id = f"oik_{uuid.uuid4().hex}"
        inserted = db_conn.execute(
            """
            INSERT INTO open_api_idempotency_keys (
                id, client_id, operation, idempotency_key, request_hash, status, expires_at
            ) VALUES (?, ?, ?, ?, ?, 'in_flight', ?)
            ON CONFLICT (client_id, operation, idempotency_key) DO NOTHING
            RETURNING *
            """,
            (idem_id, client.id, operation, clean_key, request_hash, idem_expires_at),
        ).fetchone()

        if inserted is None:
            existing_row = db_conn.execute(
                "SELECT * FROM open_api_idempotency_keys WHERE client_id = ? AND operation = ? AND idempotency_key = ?",
                (client.id, operation, clean_key),
            ).fetchone()
            if owns_conn:
                db_conn.commit()
            if existing_row is None:
                raise OpenAPIError(409, "IDEMPOTENCY_CONFLICT", "Idempotency key conflict.")
            existing = dict(existing_row)
            if existing["request_hash"] != request_hash:
                raise OpenAPIError(409, "IDEMPOTENCY_KEY_CONFLICT", "Idempotency-Key was already used with a different request payload.")
            if existing["status"] == "completed":
                body = _decode_jsonb(existing.get("response_body_json"), {})
                status_code = int(existing.get("response_status") or 202)
                replay_batch_id = str(body.get("batch_id") or existing.get("batch_id") or "")
                return status_code, body, {
                    "Location": f"/api/v1/import-jobs/{replay_batch_id}",
                    "Retry-After": "2",
                    "Idempotency-Replayed": "true",
                }
            raise OpenAPIError(409, "IDEMPOTENCY_IN_FLIGHT", "A request with this Idempotency-Key is currently being processed.")

        # Step 2: Active job quota check AFTER idempotency replay check
        _check_active_quota(db_conn, client, rollback_on_exceed=owns_conn)

        # Step 3: Persist job + redacted items + completed idempotency key atomically
        batch_id = f"imp_{now.strftime('%Y%m%d')}_{uuid.uuid4().hex[:12]}"
        db_conn.execute(
            """
            INSERT INTO open_api_import_jobs (
                batch_id, tenant_id, client_id, source_code, resource_type,
                dry_run, on_conflict, enrollment_mode, auto_create_tags,
                attempt, status, summary_json, created_at, expires_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'queued', ?::jsonb, ?, ?)
            """,
            (
                batch_id, client.tenant_id, client.id, client.source_code, resource_type,
                bool(dry_run), on_conflict, enrollment_mode, bool(auto_create_tags),
                _encode_jsonb(empty_summary(total=len(items)), {}), now, job_expires_at,
            ),
        )
        is_live_asset = resource_type == "asset" and not dry_run
        init_identify = "pending" if (is_live_asset and enrollment_mode in ("identify", "monitor")) else "skipped"
        init_monitor = "pending" if (is_live_asset and enrollment_mode == "monitor") else "skipped"

        for idx, raw_item in enumerate(items):
            item_dict = dict(raw_item) if isinstance(raw_item, Mapping) else {}
            redacted_payload = redact_sensitive_data(item_dict)
            db_conn.execute(
                """
                INSERT INTO open_api_import_job_items (
                    id, batch_id, attempt, row_index, external_id, payload_json,
                    action, stage_inventory, stage_identify, stage_monitor, retryable,
                    created_at, updated_at
                ) VALUES (?, ?, 1, ?, ?, ?::jsonb, NULL, 'pending', ?, ?, FALSE, ?, ?)
                """,
                (
                    f"iji_{uuid.uuid4().hex}", batch_id, idx,
                    str(item_dict.get("external_id") or "").strip(),
                    _encode_jsonb(redacted_payload, {}), init_identify, init_monitor, now, now,
                ),
            )

        status_code, response_body, headers = _accepted_response(batch_id, 1, dry_run, created_at_iso)
        db_conn.execute(
            "UPDATE open_api_idempotency_keys SET status = 'completed', response_status = 202, response_body_json = ?::jsonb, batch_id = ? WHERE id = ?",
            (_encode_jsonb(response_body, {}), batch_id, idem_id),
        )
        if owns_conn:
            db_conn.commit()
        return status_code, response_body, headers


# ==============================================================================
# 2. Job Query, Cursor-Paginated Items & Stage-Aware Retry
# ==============================================================================


def get_import_job(*, client: OpenAPIClientContext, batch_id: str, conn=None) -> dict[str, Any]:
    with _tx_conn(conn) as (db_conn, _):
        job = _load_authorized_job(db_conn, client, batch_id)
        return {
            "batch_id": job["batch_id"], "attempt": int(job["attempt"]),
            "resource_type": job["resource_type"], "dry_run": job["dry_run"],
            "status": job["status"], "created_at": job["created_at"],
            "started_at": job["started_at"], "finished_at": job["finished_at"],
            "summary": job["summary_json"], "items_url": f"/api/v1/import-jobs/{job['batch_id']}/items",
        }


def list_import_job_items(
    *,
    client: OpenAPIClientContext,
    batch_id: str,
    action: str | None = None,
    stage: str | None = None,
    cursor: tuple[str, str] | None = None,
    limit: int = 50,
    conn=None,
) -> tuple[dict[str, Any], list[dict[str, Any]], bool]:
    with _tx_conn(conn) as (db_conn, _):
        job = _load_authorized_job(db_conn, client, batch_id)
        clauses = ["batch_id = ?"]
        params: list[Any] = [batch_id]

        if action:
            clauses.append("action = ?")
            params.append(action)

        if stage:
            clean_stage = stage.strip().lower()
            if clean_stage in ("inventory", "identify", "monitor"):
                clauses.append(f"stage_{clean_stage} <> 'skipped'")
            elif clean_stage in ("inventory_failed", "inventory:failed"):
                clauses.append("stage_inventory = 'failed'")
            elif clean_stage in ("identify_failed", "identify:failed"):
                clauses.append("stage_identify = 'failed'")
            elif clean_stage in ("monitor_failed", "monitor:failed"):
                clauses.append("stage_monitor = 'failed'")
            elif ":" in clean_stage:
                st_name, st_val = clean_stage.split(":", 1)
                if st_name in ("inventory", "identify", "monitor") and st_val in ("pending", "succeeded", "skipped", "failed"):
                    clauses.append(f"stage_{st_name} = ?")
                    params.append(st_val)
                else:
                    raise OpenAPIError(400, "INVALID_STAGE_FILTER", f"Invalid stage filter: {stage!r}")
            else:
                raise OpenAPIError(400, "INVALID_STAGE_FILTER", f"Invalid stage filter: {stage!r}")

        if cursor is not None:
            try:
                c_row_idx = int(cursor[0])
            except ValueError as exc:
                raise OpenAPIError(400, "INVALID_CURSOR", "Malformed pagination cursor.") from exc
            clauses.append("(row_index > ? OR (row_index = ? AND id > ?))")
            params.extend([c_row_idx, c_row_idx, cursor[1]])

        params.append(int(limit) + 1)
        rows = db_conn.execute(
            f"SELECT * FROM open_api_import_job_items WHERE {' AND '.join(clauses)} ORDER BY row_index ASC, id ASC LIMIT ?",
            tuple(params),
        ).fetchall()
        serialized = [_serialize_item_row(r) for r in rows]
        return job, serialized[:limit], len(serialized) > limit


def retry_import_job(*, client: OpenAPIClientContext, batch_id: str, request_id: str = "", conn=None) -> tuple[int, dict[str, Any], dict[str, str]]:
    """Increment `attempt` in place, re-queue ONLY retryable failed items/stages, re-check current permissions."""
    now = _utc_now()
    with _tx_conn(conn, rollback_on_error=True) as (db_conn, owns_conn):
        job = _load_authorized_job(db_conn, client, batch_id, for_update=True)
        _check_job_scopes(client, job["resource_type"], enrollment_mode=job["enrollment_mode"], auto_create_tags=False, for_retry=True)
        if job["status"] in ("queued", "running"):
            raise OpenAPIError(409, "JOB_ALREADY_ACTIVE", "Import job is currently queued or running.")

        retryable_rows = db_conn.execute(
            """
            SELECT * FROM open_api_import_job_items
            WHERE batch_id = ? AND retryable = TRUE
              AND (stage_inventory = 'failed' OR stage_identify = 'failed' OR stage_monitor = 'failed')
            ORDER BY row_index ASC
            """,
            (batch_id,),
        ).fetchall()
        if not retryable_rows:
            raise OpenAPIError(409, "NO_RETRYABLE_ITEMS", "Import job has no retryable failed items or stages.")
        _check_active_quota(db_conn, client)

        new_attempt = int(job["attempt"]) + 1
        db_conn.execute(
            "UPDATE open_api_import_jobs SET attempt = ?, status = 'queued', finished_at = NULL, lease_owner = NULL, lease_expires_at = NULL WHERE batch_id = ?",
            (new_attempt, batch_id),
        )

        retried_rows_meta: list[dict[str, Any]] = []
        for r in retryable_rows:
            item = _serialize_item_row(r)
            new_inv = "pending" if item["stage_inventory"] == "failed" else item["stage_inventory"]
            new_ident = "pending" if item["stage_identify"] == "failed" else item["stage_identify"]
            new_mon = "pending" if item["stage_monitor"] == "failed" else item["stage_monitor"]
            new_action = None if new_inv == "pending" else item["action"]
            db_conn.execute(
                """
                UPDATE open_api_import_job_items
                SET attempt = ?, action = ?, code = NULL, message = NULL,
                    stage_inventory = ?, stage_identify = ?, stage_monitor = ?,
                    retryable = FALSE, updated_at = ?
                WHERE id = ?
                """,
                (new_attempt, new_action, new_inv, new_ident, new_mon, now, item["id"]),
            )
            retried_rows_meta.append({
                "row_index": item["row_index"],
                "external_id": item["external_id"],
                "stages_reset": [s for s in ("inventory", "identify", "monitor") if item[f"stage_{s}"] == "failed"],
            })

        OpenApiRepository(db_conn).create_audit_log(
            request_id=request_id or f"req_{uuid.uuid4().hex[:12]}",
            client_id=client.id, tenant_id=client.tenant_id, source_code=client.source_code,
            method="POST", path=f"/api/v1/import-jobs/{batch_id}/retry",
            action="import_job:retry", target_type="import_job", target_id=batch_id,
            status_code=202, result="queued",
            diff_json={
                "attempt_from": int(job["attempt"]), "attempt_to": new_attempt,
                "retried_count": len(retried_rows_meta), "retried_items": retried_rows_meta,
            },
        )
        if owns_conn:
            db_conn.commit()
        return _accepted_response(batch_id, new_attempt, job["dry_run"], job["created_at"])


# ==============================================================================
# 3. Master Data Resolution Helpers (Sites, Racks, Tags, Credentials)
# ==============================================================================


def _resolve_site(conn, *, client: OpenAPIClientContext, item: Mapping[str, Any], required: bool = True) -> tuple[dict[str, Any] | None, tuple[str, str, str] | None]:
    """Resolve a site within client's tenant & allowed_site_ids."""
    ext_id, site_id, pub_id, code, name = (
        str(item.get(k) or "").strip()
        for k in ("site_external_id", "site_id", "site_public_id", "site_code", "site_name")
    )
    if not any((ext_id, site_id, pub_id, code, name)):
        return (None, ("site_name", "SITE_REQUIRED", "Site reference is required.")) if required else (None, None)

    site_row = None
    if ext_id:
        mapping = OpenApiRepository(conn).get_mapping(tenant_id=client.tenant_id, resource_type="site", source_code=client.source_code, external_id=ext_id)
        if not mapping:
            return None, ("site_external_id", "SITE_NOT_FOUND", f"Site external_id '{ext_id}' not found.")
        site_row = conn.execute(f"SELECT * FROM sites WHERE CAST(public_id AS TEXT) = ? AND {_TENANT_EXPR} = ?", (mapping["resource_public_id"], client.tenant_id)).fetchone()
        if not site_row:
            return None, ("site_external_id", "SITE_NOT_FOUND", f"Mapped site '{ext_id}' not found.")
    elif pub_id:
        site_row = conn.execute(f"SELECT * FROM sites WHERE CAST(public_id AS TEXT) = ? AND {_TENANT_EXPR} = ?", (pub_id, client.tenant_id)).fetchone()
        if not site_row:
            return None, ("site_public_id", "SITE_NOT_FOUND", f"Site '{pub_id}' not found.")
    elif site_id:
        site_row = conn.execute(f"SELECT * FROM sites WHERE (id = ? OR CAST(public_id AS TEXT) = ?) AND {_TENANT_EXPR} = ?", (site_id, site_id, client.tenant_id)).fetchone()
        if not site_row:
            return None, ("site_id", "SITE_NOT_FOUND", f"Site '{site_id}' not found.")
    elif code:
        site_row = conn.execute(f"SELECT * FROM sites WHERE lower(site_code) = lower(?) AND {_TENANT_EXPR} = ?", (code, client.tenant_id)).fetchone()
        if not site_row:
            return None, ("site_code", "SITE_NOT_FOUND", f"Site code '{code}' not found.")
    else:
        matches = conn.execute(f"SELECT * FROM sites WHERE lower(site_name) = lower(?) AND {_TENANT_EXPR} = ?", (name, client.tenant_id)).fetchall()
        if not matches:
            return None, ("site_name", "SITE_NOT_FOUND", f"Site '{name}' not found.")
        if len(matches) > 1:
            return None, ("site_name", "AMBIGUOUS_SITE_NAME", f"Multiple sites match name '{name}'; specify site_code, site_id, or site_external_id.")
        site_row = matches[0]

    site = dict(site_row)
    if client.allowed_site_ids and str(site["id"]) not in client.allowed_site_ids:
        return None, ("site_id", "SITE_ACCESS_DENIED", "Site is outside the API client's authorized site scope.")
    return site, None


def _resolve_rack(conn, *, client: OpenAPIClientContext, item: Mapping[str, Any], resolved_site: Mapping[str, Any] | None) -> tuple[dict[str, Any] | None, tuple[str, str, str] | None]:
    ext_id, rack_id, pub_id, code, name = (
        str(item.get(k) or "").strip()
        for k in ("rack_external_id", "rack_id", "rack_public_id", "rack_code", "rack_name")
    )
    if not any((ext_id, rack_id, pub_id, code, name)):
        return None, None

    rack_row = None
    if ext_id:
        mapping = OpenApiRepository(conn).get_mapping(tenant_id=client.tenant_id, resource_type="rack", source_code=client.source_code, external_id=ext_id)
        if not mapping:
            return None, ("rack_external_id", "RACK_NOT_FOUND", f"Rack external_id '{ext_id}' not found.")
        rack_row = conn.execute(
            f"SELECT r.* FROM racks r JOIN sites s ON s.id = r.site_id WHERE CAST(r.public_id AS TEXT) = ? AND {_SITE_TENANT_EXPR} = ?",
            (mapping["resource_public_id"], client.tenant_id),
        ).fetchone()
        if not rack_row:
            return None, ("rack_external_id", "RACK_NOT_FOUND", f"Mapped rack '{ext_id}' not found.")
    elif pub_id or rack_id:
        lookup = pub_id or rack_id
        rack_row = conn.execute(
            f"SELECT r.* FROM racks r JOIN sites s ON s.id = r.site_id WHERE (r.id = ? OR CAST(r.public_id AS TEXT) = ?) AND {_SITE_TENANT_EXPR} = ?",
            (lookup, lookup, client.tenant_id),
        ).fetchone()
        if not rack_row:
            return None, ("rack_id", "RACK_NOT_FOUND", f"Rack '{lookup}' not found.")
    elif code:
        if resolved_site:
            rack_row = conn.execute("SELECT * FROM racks WHERE site_id = ? AND lower(rack_code) = lower(?)", (resolved_site["id"], code)).fetchone()
        else:
            rack_row = conn.execute(
                f"SELECT r.* FROM racks r JOIN sites s ON s.id = r.site_id WHERE lower(r.rack_code) = lower(?) AND {_SITE_TENANT_EXPR} = ?",
                (code, client.tenant_id),
            ).fetchone()
        if not rack_row:
            return None, ("rack_code", "RACK_NOT_FOUND", f"Rack code '{code}' not found.")
    else:
        if not resolved_site:
            return None, ("rack_name", "SITE_REQUIRED", "Site is required when resolving rack by rack_name.")
        matches = conn.execute("SELECT * FROM racks WHERE site_id = ? AND lower(rack_name) = lower(?)", (resolved_site["id"], name)).fetchall()
        if not matches:
            return None, ("rack_name", "RACK_NOT_FOUND", f"Rack '{name}' not found in site.")
        if len(matches) > 1:
            return None, ("rack_name", "AMBIGUOUS_RACK_NAME", f"Multiple racks match name '{name}' in site; specify rack_code, rack_id, or rack_external_id.")
        rack_row = matches[0]

    rack = dict(rack_row)
    if resolved_site and str(rack["site_id"]) != str(resolved_site["id"]):
        return None, ("rack_id", "RACK_SITE_MISMATCH", "Resolved rack does not belong to the specified site.")
    if client.allowed_site_ids and str(rack["site_id"]) not in client.allowed_site_ids:
        return None, ("rack_id", "SITE_ACCESS_DENIED", "Rack's site is outside the API client's authorized site scope.")
    return rack, None


def _check_rack_u_occupancy(conn, *, rack_id: str, start_u: int, u_height: int, exclude_asset_id: str | None = None) -> tuple[bool, str | None]:
    """Check if U-slots [start_u, start_u + u_height - 1] are occupied in DB."""
    req_slots = set(compute_u_range(start_u, u_height))
    rows = conn.execute("SELECT id, hostname, planned_start_u, rack_position, u_height FROM physical_assets WHERE rack_id = ?", (rack_id,)).fetchall()
    for r in rows:
        if exclude_asset_id and str(r["id"]) == str(exclude_asset_id):
            continue
        existing_start = r["planned_start_u"]
        if existing_start is None and r["rack_position"]:
            m = _U_POSITION_RE.match(str(r["rack_position"]).strip())
            if m:
                existing_start = int(m.group(1))
        if existing_start is None:
            continue
        overlap = sorted(req_slots & set(compute_u_range(int(existing_start), int(r["u_height"] or 1))))
        if overlap:
            return True, f"Rack U-slot(s) {overlap} already occupied in rack '{rack_id}'."
    return False, None


# ==============================================================================
# 4. Pre-scan In-Batch Reservation for a Job's Items
# ==============================================================================


def prescan_in_batch_conflicts(
    conn, *, client: OpenAPIClientContext, resource_type: str, items: list[dict[str, Any]],
) -> tuple[dict[int, str], dict[int, tuple[str, str]]]:
    """Pre-scan all items in a batch for duplicate external_ids and in-batch field collisions."""
    reservation = InBatchReservationSet()
    for item_row in items:
        ext_id = str(item_row["payload_json"].get("external_id") or "").strip()
        if ext_id:
            reservation.register_external_id(int(item_row["row_index"]), ext_id)
    dup_ext = reservation.duplicate_external_id_rows()

    for item_row in items:
        row_idx = int(item_row["row_index"])
        if row_idx in dup_ext:
            continue
        payload = item_row["payload_json"]
        if resource_type == "site":
            ext_id = str(payload.get("external_id") or "").strip()
            site_code = str(payload.get("site_code") or "").strip()
            if site_code or ext_id:
                reservation.register_site_code(row_idx, site_code or f"site-{ext_id}")
        elif resource_type == "rack":
            site, site_err = _resolve_site(conn, client=client, item=payload, required=False)
            site_id = str(site["id"]) if site and not site_err else ""
            reservation.register_rack_keys(
                row_idx, rack_code=str(payload.get("rack_code") or "").strip(),
                site_id=site_id, rack_name=str(payload.get("rack_name") or "").strip(),
            )
        elif resource_type == "tag":
            reservation.register_tag_code(row_idx, str(payload.get("code") or "").strip())
        elif resource_type == "asset":
            norm_ip, ip_err = normalize_ip_address(payload.get("management_ip"))
            hostname = str(payload.get("hostname") or "").strip()
            asset_type = str(payload.get("asset_type") or "network_device").strip().lower()
            if not hostname and asset_type == "network_device" and norm_ip and not ip_err:
                hostname = norm_ip
            site, site_err = _resolve_site(conn, client=client, item=payload, required=False)
            rack, rack_err = _resolve_rack(conn, client=client, item=payload, resolved_site=site) if not site_err else (None, site_err)
            start_u, u_err = parse_start_u(payload)
            raw_uh = str(payload.get("u_height") or "1")
            u_height = max(1, int(payload.get("u_height") or 1)) if raw_uh.isdigit() else 1
            u_slots = compute_u_range(start_u, u_height) if (rack and not rack_err and not u_err and start_u) else ()
            reservation.register_asset_keys(
                row_idx, management_ip=norm_ip if not ip_err else "", hostname=hostname,
                asset_tag=str(payload.get("asset_tag") or "").strip(),
                rack_id=str(rack["id"]) if rack and not rack_err else None, u_slots=u_slots,
            )

    maps = {
        "site": reservation.site_collision_map,
        "rack": reservation.rack_collision_map,
        "tag": reservation.tag_collision_map,
    }
    return dup_ext, maps.get(resource_type, reservation.asset_collision_map)()


# ==============================================================================
# 5. Per-Item Inventory Execution (Sites, Racks, Tags, Assets)
# ==============================================================================


def _validate_item_preamble(payload: Mapping[str, Any], allowed: frozenset[str], *, require_external_id: bool = True) -> tuple[str, ItemExecutionOutcome | None]:
    unknown = set(payload.keys()) - allowed
    if unknown:
        sorted_unknown = sorted(unknown)
        return "", _invalid(sorted_unknown[0], "FIELD_NOT_ALLOWED", f"Unknown or disallowed fields: {sorted_unknown}")
    if not require_external_id:
        return "", None
    ext_id = str(payload.get("external_id") or "").strip()
    if not ext_id:
        return "", _invalid("external_id", "MISSING_EXTERNAL_ID", "external_id is required.")
    return ext_id, None


def _ensure_tag_category(conn, code: str, label: str, label_zh: str) -> None:
    conn.execute(
        "INSERT INTO tag_categories (code, label, label_zh, is_active) VALUES (?, ?, ?, 1) ON CONFLICT (code) DO NOTHING",
        (code, label, label_zh),
    )


def _sync_mapping_if_live(repo: OpenApiRepository, client: OpenAPIClientContext, resource_type: str, ext_id: str, public_id: str, dry_run: bool) -> None:
    if not dry_run:
        repo.upsert_mapping(
            tenant_id=client.tenant_id, resource_type=resource_type,
            source_code=client.source_code, external_id=ext_id, resource_public_id=public_id,
        )


def _resolve_site_or_rack_err(err: tuple[str, str, str], ambiguous_code: str) -> ItemExecutionOutcome:
    f_name, code, msg = err
    return _fail("conflict" if code == ambiguous_code else "invalid", f_name, code, msg)


def execute_site_item(conn, *, client: OpenAPIClientContext, payload: Mapping[str, Any], dry_run: bool, on_conflict: str) -> ItemExecutionOutcome:
    ext_id, err = _validate_item_preamble(payload, SITE_PUBLIC_FIELDS)
    if err:
        return err
    site_name = str(payload.get("site_name") or "").strip()
    if not site_name:
        return _invalid("site_name", "MISSING_SITE_NAME", "site_name is required.")

    repo = OpenApiRepository(conn)
    mapping = repo.get_mapping(tenant_id=client.tenant_id, resource_type="site", source_code=client.source_code, external_id=ext_id)
    now_iso = _utc_iso()

    if mapping is not None:
        existing_row = conn.execute(f"SELECT * FROM sites WHERE CAST(public_id AS TEXT) = ? AND {_TENANT_EXPR} = ?", (mapping["resource_public_id"], client.tenant_id)).fetchone()
        if existing_row is None:
            return _conflict("external_id", "ORPHAN_EXTERNAL_MAPPING", "External mapping points to a missing site.")
        existing = dict(existing_row)
        pub_id = str(existing["public_id"])
        if client.allowed_site_ids and str(existing["id"]) not in client.allowed_site_ids:
            return _invalid("site_id", "SITE_ACCESS_DENIED", "Mapped site is outside authorized site scope.")
        if on_conflict == "skip":
            return _ok("skip", pub_id)

        changes: dict[str, Any] = {}
        new_values: dict[str, Any] = {}
        for col in _SITE_UPDATABLE_FIELDS:
            if col in payload and payload[col] is not None:
                new_val, old_val = str(payload[col]).strip(), str(existing.get(col) or "")
                if new_val != old_val:
                    changes[col] = {"old": old_val, "new": new_val}
                    new_values[col] = new_val

        if "site_code" in new_values:
            if conn.execute("SELECT id FROM sites WHERE lower(site_code) = lower(?) AND id <> ?", (new_values["site_code"], existing["id"])).fetchone():
                return _conflict("site_code", "SITE_CODE_CONFLICT", f"site_code '{new_values['site_code']}' is already in use.")

        if not changes:
            _sync_mapping_if_live(repo, client, "site", ext_id, pub_id, dry_run)
            return _ok("unchanged", pub_id)

        if not dry_run:
            set_clauses = [f"{col} = ?" for col in new_values] + ["version = version + 1", "updated_at = ?"]
            conn.execute(f"UPDATE sites SET {', '.join(set_clauses)} WHERE id = ?", (*new_values.values(), now_iso, existing["id"]))
            _sync_mapping_if_live(repo, client, "site", ext_id, pub_id, False)
        return _ok("update", pub_id, changes)

    site_code = str(payload.get("site_code") or "").strip() or f"site-{ext_id}"
    existing_code = conn.execute("SELECT id, tenant_id, public_id FROM sites WHERE lower(site_code) = lower(?)", (site_code,)).fetchone()
    if existing_code:
        if str(existing_code["tenant_id"] or "tenant-default") == client.tenant_id and (not client.allowed_site_ids or str(existing_code["id"]) in client.allowed_site_ids):
            return _conflict("site_code", "EXTERNAL_MAPPING_REQUIRED", f"Site with site_code '{site_code}' already exists; confirm external mapping first.")
        return _conflict("site_code", "SITE_CODE_CONFLICT", f"site_code '{site_code}' is already in use.")

    name_matches = conn.execute(f"SELECT id, public_id FROM sites WHERE lower(site_name) = lower(?) AND {_TENANT_EXPR} = ?", (site_name, client.tenant_id)).fetchall()
    if len(name_matches) > 1:
        return _conflict("site_name", "AMBIGUOUS_SITE_NAME", f"Multiple existing sites share site_name '{site_name}'.")
    if len(name_matches) == 1:
        return _conflict("site_name", "EXTERNAL_MAPPING_REQUIRED", f"Site '{site_name}' already exists; confirm external mapping first.")
    if client.allowed_site_ids:
        return _invalid("site_id", "SITE_ACCESS_DENIED", "Site-scoped API client cannot create new sites.")

    create_changes = {"site_code": {"old": None, "new": site_code}, "site_name": {"old": None, "new": site_name}}
    if dry_run:
        return _ok("create", None, create_changes)

    new_site_id, new_public_id = f"site_{uuid.uuid4().hex[:16]}", str(uuid.uuid4())
    conn.execute(
        """
        INSERT INTO sites (
            id, public_id, version, site_code, site_name,
            country, state_province, city, district, timezone, address, status,
            tenant_id, created_at, updated_at
        ) VALUES (?, ?::uuid, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            new_site_id, new_public_id, site_code, site_name,
            str(payload.get("country") or ""), str(payload.get("state_province") or ""),
            str(payload.get("city") or ""), str(payload.get("district") or ""),
            str(payload.get("timezone") or "Asia/Shanghai"), str(payload.get("address") or ""),
            str(payload.get("status") or "active"), client.tenant_id, now_iso, now_iso,
        ),
    )
    repo.create_mapping(tenant_id=client.tenant_id, resource_type="site", source_code=client.source_code, external_id=ext_id, resource_public_id=new_public_id)
    return _ok("create", new_public_id, create_changes)


def execute_rack_item(conn, *, client: OpenAPIClientContext, payload: Mapping[str, Any], dry_run: bool, on_conflict: str) -> ItemExecutionOutcome:
    ext_id, err = _validate_item_preamble(payload, RACK_PUBLIC_FIELDS)
    if err:
        return err
    rack_name = str(payload.get("rack_name") or "").strip()
    if not rack_name:
        return _invalid("rack_name", "MISSING_RACK_NAME", "rack_name is required.")

    try:
        total_u = int(payload.get("total_u", 42))
    except (TypeError, ValueError):
        return _invalid("total_u", "INVALID_TOTAL_U", "total_u must be an integer between 1 and 60.")
    if not 1 <= total_u <= 60:
        return _invalid("total_u", "INVALID_TOTAL_U", "total_u must be between 1 and 60.")

    site, site_err = _resolve_site(conn, client=client, item=payload, required=True)
    if site_err:
        return _resolve_site_or_rack_err(site_err, "AMBIGUOUS_SITE_NAME")
    assert site is not None
    site_id = str(site["id"])

    repo = OpenApiRepository(conn)
    mapping = repo.get_mapping(tenant_id=client.tenant_id, resource_type="rack", source_code=client.source_code, external_id=ext_id)
    if mapping is not None:
        existing_row = conn.execute("SELECT * FROM racks WHERE CAST(public_id AS TEXT) = ?", (mapping["resource_public_id"],)).fetchone()
        if existing_row is None:
            return _conflict("external_id", "ORPHAN_EXTERNAL_MAPPING", "External mapping points to a missing rack.")
        existing = dict(existing_row)
        pub_id = str(existing["public_id"])
        if client.allowed_site_ids and str(existing["site_id"]) not in client.allowed_site_ids:
            return _invalid("site_id", "SITE_ACCESS_DENIED", "Mapped rack's site is outside authorized site scope.")
        if on_conflict == "skip":
            return _ok("skip", pub_id)

        if total_u < int(existing.get("total_u") or 42):
            occ_rows = conn.execute("SELECT planned_start_u, u_height FROM physical_assets WHERE rack_id = ? AND planned_start_u IS NOT NULL", (existing["id"],)).fetchall()
            for occ in occ_rows:
                top_u = int(occ["planned_start_u"]) + max(1, int(occ["u_height"] or 1)) - 1
                if top_u > total_u:
                    return _conflict("total_u", "RACK_POSITION_OCCUPIED", f"Cannot shrink rack total_u to {total_u}; asset occupies up to U{top_u}.")

        desired: dict[str, Any] = {
            "site_id": site_id, "rack_name": rack_name, "total_u": total_u,
            "floor": str(payload.get("floor", existing.get("floor") or "")),
            "room": str(payload.get("room", existing.get("room") or "")),
            "status": str(payload.get("status", existing.get("status") or "active")),
            "description": str(payload.get("description", existing.get("description") or "")),
        }
        if payload.get("rack_code") is not None:
            desired["rack_code"] = str(payload["rack_code"]).strip()
        if payload.get("rack_row") is not None or payload.get("row_name") is not None:
            desired["row"] = str(payload.get("rack_row") or payload.get("row_name") or "").strip()

        changes: dict[str, Any] = {}
        for col, new_val in desired.items():
            old_val = existing.get(col)
            if isinstance(new_val, int):
                if int(old_val or 0) != new_val:
                    changes[col] = {"old": int(old_val or 0), "new": new_val}
            elif str(old_val or "") != str(new_val):
                changes[col] = {"old": str(old_val or ""), "new": str(new_val)}

        if not changes:
            _sync_mapping_if_live(repo, client, "rack", ext_id, pub_id, dry_run)
            return _ok("unchanged", pub_id)

        if not dry_run:
            set_clauses = [f'"{col}" = ?' if col == "row" else f"{col} = ?" for col in changes]
            params = [chg["new"] for chg in changes.values()]
            set_clauses.extend(["name = ?", "datacenter = ?", "version = version + 1", "updated_at = CURRENT_TIMESTAMP"])
            params.extend([desired["rack_name"], site_id, existing["id"]])
            conn.execute(f"UPDATE racks SET {', '.join(set_clauses)} WHERE id = ?", tuple(params))
            _sync_mapping_if_live(repo, client, "rack", ext_id, pub_id, False)
        return _ok("update", pub_id, changes)

    rack_code = str(payload.get("rack_code") or "").strip() or f"rk-{ext_id}"
    existing_code = conn.execute("SELECT id, site_id FROM racks WHERE lower(rack_code) = lower(?)", (rack_code,)).fetchone()
    if existing_code:
        if str(existing_code["site_id"]) == site_id:
            return _conflict("rack_code", "EXTERNAL_MAPPING_REQUIRED", f"Rack with rack_code '{rack_code}' already exists in site; confirm external mapping first.")
        return _conflict("rack_code", "RACK_CODE_CONFLICT", f"rack_code '{rack_code}' is already in use.")
    if conn.execute("SELECT id FROM racks WHERE site_id = ? AND lower(rack_name) = lower(?)", (site_id, rack_name)).fetchall():
        return _conflict("rack_name", "EXTERNAL_MAPPING_REQUIRED", f"Rack '{rack_name}' already exists in site; confirm external mapping first.")

    create_changes = {"rack_code": {"old": None, "new": rack_code}, "rack_name": {"old": None, "new": rack_name}}
    if dry_run:
        return _ok("create", None, create_changes)

    new_rack_id, new_public_id = f"rk_{uuid.uuid4().hex[:16]}", str(uuid.uuid4())
    row_val = str(payload.get("rack_row") or payload.get("row_name") or "").strip()
    conn.execute(
        """
        INSERT INTO racks (
            id, public_id, version, site_id, rack_code, rack_name,
            name, datacenter, floor, room, "row",
            total_u, used_u, available_u, status, description
        ) VALUES (?, ?::uuid, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
        """,
        (
            new_rack_id, new_public_id, site_id, rack_code, rack_name,
            rack_name, site_id, str(payload.get("floor") or ""), str(payload.get("room") or ""),
            row_val, total_u, total_u, str(payload.get("status") or "active"), str(payload.get("description") or ""),
        ),
    )
    repo.create_mapping(tenant_id=client.tenant_id, resource_type="rack", source_code=client.source_code, external_id=ext_id, resource_public_id=new_public_id)
    return _ok("create", new_public_id, create_changes)


def execute_tag_item(conn, *, client: OpenAPIClientContext, payload: Mapping[str, Any], dry_run: bool, on_conflict: str) -> ItemExecutionOutcome:
    _, err = _validate_item_preamble(payload, TAG_PUBLIC_FIELDS, require_external_id=False)
    if err:
        return err
    code = str(payload.get("code") or "").strip()
    if not code:
        return _invalid("code", "MISSING_TAG_CODE", "Tag code is required.")
    label = str(payload.get("label") or code).strip()
    category = str(payload.get("category") or "custom").strip()
    now_iso = _utc_iso()

    existing_row = conn.execute("SELECT * FROM tag_definitions WHERE lower(code) = lower(?)", (code,)).fetchone()
    if existing_row is not None:
        existing = dict(existing_row)
        tag_id = str(existing["id"])
        if on_conflict == "skip":
            return _ok("skip", tag_id)
        desired = {
            "category": category, "label": label,
            "label_zh": str(payload.get("label_zh", existing.get("label_zh") or "")),
            "color": str(payload.get("color", existing.get("color") or "")),
            "description": str(payload.get("description", existing.get("description") or "")),
            "is_active": 1 if bool(payload.get("is_active", bool(existing.get("is_active", 1)))) else 0,
        }
        changes: dict[str, Any] = {}
        for col, val in desired.items():
            old_val = existing.get(col)
            if col == "is_active":
                if int(old_val if old_val is not None else 1) != val:
                    changes[col] = {"old": bool(old_val), "new": bool(val)}
            elif str(old_val or "") != str(val):
                changes[col] = {"old": str(old_val or ""), "new": str(val)}
        if not changes:
            return _ok("unchanged", tag_id)
        if not dry_run:
            _ensure_tag_category(conn, desired["category"], desired["category"].replace("_", " ").title(), desired["category"])
            conn.execute(
                "UPDATE tag_definitions SET category = ?, label = ?, label_zh = ?, color = ?, description = ?, is_active = ?, updated_at = ? WHERE id = ?",
                (desired["category"], desired["label"], desired["label_zh"], desired["color"], desired["description"], desired["is_active"], now_iso, existing["id"]),
            )
        return _ok("update", tag_id, changes)

    create_changes = {"code": {"old": None, "new": code}, "label": {"old": None, "new": label}}
    if dry_run:
        return _ok("create", None, create_changes)

    new_tag_id = f"tag_{uuid.uuid4().hex[:16]}"
    _ensure_tag_category(conn, category, category.replace("_", " ").title(), category)
    conn.execute(
        """
        INSERT INTO tag_definitions (
            id, category, code, label, label_zh, color, description,
            source_type, is_active, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            new_tag_id, category, code, label, str(payload.get("label_zh") or ""),
            str(payload.get("color") or ""), str(payload.get("description") or ""),
            f"open_api:{client.source_code}", 1 if bool(payload.get("is_active", True)) else 0,
            now_iso, now_iso,
        ),
    )
    return _ok("create", new_tag_id, create_changes)


def _resolve_asset_credential(conn, client: OpenAPIClientContext, payload: Mapping[str, Any]) -> tuple[str, ItemExecutionOutcome | None]:
    snmp_cred_id = str(payload.get("snmp_credential_id") or "").strip()
    snmp_cred_name = str(payload.get("snmp_credential_name") or "").strip()
    if not (snmp_cred_id or snmp_cred_name):
        return "", None
    if "credentials:bind" not in client.scopes:
        return "", _invalid("snmp_credential_id", "CREDENTIAL_NOT_ALLOWED", "Client lacks 'credentials:bind' scope.")
    sql = "SELECT id FROM credentials WHERE id = ?" if snmp_cred_id else "SELECT id FROM credentials WHERE credential_name = ? LIMIT 1"
    cred_row = conn.execute(sql, (snmp_cred_id or snmp_cred_name,)).fetchone()
    if not cred_row:
        field_name = "snmp_credential_name" if snmp_cred_name else "snmp_credential_id"
        return "", _invalid(field_name, "CREDENTIAL_NOT_ALLOWED", "Specified SNMP credential does not exist or is not bindable.")
    return str(cred_row["id"]), None


def _resolve_asset_tags(conn, client: OpenAPIClientContext, payload: Mapping[str, Any], auto_create_tags: bool) -> tuple[list[str], list[str], list[str], ItemExecutionOutcome | None]:
    raw_tags = payload.get("tag_names")
    tag_names = [str(t).strip() for t in raw_tags if str(t).strip()] if isinstance(raw_tags, list) else []
    resolved_ids: list[str] = []
    missing_tags: list[str] = []
    for tname in tag_names:
        trow = conn.execute("SELECT id FROM tag_definitions WHERE lower(code) = lower(?) OR lower(label) = lower(?) LIMIT 1", (tname, tname)).fetchone()
        if trow:
            resolved_ids.append(str(trow["id"]))
        else:
            missing_tags.append(tname)
    if missing_tags and not auto_create_tags:
        return [], [], [], _invalid("tag_names", "TAG_NOT_FOUND", f"Unknown tag(s): {missing_tags}. Set auto_create_tags=true with tags:create scope to create.")
    if missing_tags and "tags:create" not in client.scopes:
        return [], [], [], _invalid("tag_names", "INSUFFICIENT_SCOPE", "auto_create_tags requires 'tags:create' scope.")
    return tag_names, resolved_ids, missing_tags, None


def execute_asset_item(
    conn, *, client: OpenAPIClientContext, payload: Mapping[str, Any],
    dry_run: bool, on_conflict: str, auto_create_tags: bool,
) -> ItemExecutionOutcome:
    ext_id, err = _validate_item_preamble(payload, ASSET_PUBLIC_FIELDS)
    if err:
        return err

    asset_type = str(payload.get("asset_type") or "network_device").strip().lower()
    if asset_type not in VALID_ASSET_TYPES:
        return _invalid("asset_type", "INVALID_ASSET_TYPE", f"Unsupported asset_type: {asset_type!r}")

    norm_ip, ip_err = normalize_ip_address(payload.get("management_ip"))
    if ip_err:
        return _invalid("management_ip", "INVALID_IP", ip_err)
    norm_biz_ip, biz_err = normalize_ip_address(payload.get("business_ip"))
    if biz_err:
        return _invalid("business_ip", "INVALID_IP", biz_err)

    hostname = str(payload.get("hostname") or "").strip()
    if not hostname and asset_type == "network_device" and norm_ip:
        hostname = norm_ip
    if not hostname and not norm_ip:
        return _invalid("hostname", "MISSING_IDENTITY", "Either hostname or valid management_ip is required.")

    site, site_err = _resolve_site(conn, client=client, item=payload, required=False)
    if site_err:
        return _resolve_site_or_rack_err(site_err, "AMBIGUOUS_SITE_NAME")
    rack, rack_err = _resolve_rack(conn, client=client, item=payload, resolved_site=site)
    if rack_err:
        return _resolve_site_or_rack_err(rack_err, "AMBIGUOUS_RACK_NAME")
    if rack and not site:
        s_row = conn.execute("SELECT * FROM sites WHERE id = ?", (rack["site_id"],)).fetchone()
        site = dict(s_row) if s_row else None

    start_u, u_err = parse_start_u(payload)
    if u_err:
        return _invalid("rack_position", "INVALID_RACK_POSITION", u_err)
    try:
        u_height = int(payload.get("u_height", 1))
        if not 1 <= u_height <= 60:
            raise ValueError()
    except (TypeError, ValueError):
        return _invalid("u_height", "INVALID_U_HEIGHT", "u_height must be an integer between 1 and 60.")

    if start_u is not None and rack is not None:
        total_u = int(rack.get("total_u") or 42)
        if start_u + u_height - 1 > total_u:
            return _invalid("rack_position", "INVALID_RACK_POSITION", f"U-range {start_u}..{start_u + u_height - 1} exceeds rack total_u ({total_u}).")

    snmp_cred_id, cred_err = _resolve_asset_credential(conn, client, payload)
    if cred_err:
        return cred_err
    tag_names, resolved_tag_ids, missing_tags, tag_err = _resolve_asset_tags(conn, client, payload, auto_create_tags)
    if tag_err:
        return tag_err

    repo = OpenApiRepository(conn)
    mapping = repo.get_mapping(tenant_id=client.tenant_id, resource_type="asset", source_code=client.source_code, external_id=ext_id)
    now_iso = _utc_iso()
    site_id = str(site["id"]) if site else ""
    rack_id = str(rack["id"]) if rack else None
    rack_name_val = str(rack["rack_name"]) if rack else ""
    asset_tag = str(payload.get("asset_tag") or "").strip()
    serial_number = str(payload.get("serial_number") or "").strip()

    if mapping is not None:
        existing_row = conn.execute(
            f"SELECT pa.*, {_SITE_TENANT_EXPR} AS site_tenant_id FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id WHERE CAST(pa.public_id AS TEXT) = ?",
            (mapping["resource_public_id"],),
        ).fetchone()
        if existing_row is None:
            return _conflict("external_id", "ORPHAN_EXTERNAL_MAPPING", "External mapping points to a missing asset.")
        existing = dict(existing_row)
        pub_id = str(existing["public_id"])
        if str(existing["site_tenant_id"]) != client.tenant_id or (client.allowed_site_ids and str(existing["site_id"]) not in client.allowed_site_ids):
            return _invalid("site_id", "SITE_ACCESS_DENIED", "Mapped asset is outside authorized scope.")
        expected_ver = payload.get("expected_version")
        if expected_ver is not None and int(existing.get("version") or 1) != int(expected_ver):
            return _conflict("version", "VERSION_CONFLICT", f"Expected version {expected_ver}, but current asset version is {existing.get('version')}.")
        if on_conflict == "skip":
            return _ok("skip", pub_id)

        field_map: list[tuple[str, str, Any]] = [
            ("hostname", "hostname", hostname if "hostname" in payload else None),
            ("management_ip", "management_ip", norm_ip if "management_ip" in payload else None),
            ("business_ip", "business_ip", norm_biz_ip if "business_ip" in payload else None),
            ("asset_tag", "asset_tag", asset_tag if "asset_tag" in payload else None),
            ("serial_number", "serial_number", serial_number if "serial_number" in payload else None),
            *[(f, f, str(payload[f]).strip() if f in payload and payload[f] is not None else None) for f in _ASSET_OPTIONAL_STR_FIELDS],
        ]
        if site is not None:
            field_map.append(("site_id", "site_id", site_id))
        if rack is not None:
            field_map.extend([("rack_id", "rack_id", rack_id), ("rack", "rack", rack_name_val)])
        if start_u is not None:
            field_map.extend([("planned_start_u", "planned_start_u", start_u), ("rack_position", "rack_position", f"U{start_u}")])
        if "u_height" in payload:
            field_map.append(("u_height", "u_height", u_height))
        if snmp_cred_id:
            field_map.append(("snmp_credential_id", "snmp_credential_id", snmp_cred_id))

        candidate_updates: dict[str, Any] = {}
        changes: dict[str, Any] = {}
        changed_public_fields: set[str] = set()
        for pub_name, col, new_val in field_map:
            if new_val is None:
                continue
            old_val = existing.get(col)
            if isinstance(new_val, int):
                if int(old_val or 0) != new_val:
                    changes[pub_name] = {"old": old_val, "new": new_val}
                    candidate_updates[col] = new_val
                    changed_public_fields.add(pub_name)
            elif str(old_val or "") != str(new_val):
                changes[pub_name] = {"old": str(old_val or ""), "new": str(new_val)}
                candidate_updates[col] = new_val
                changed_public_fields.add(pub_name)

        if changed_public_fields and client.writable_fields:
            wf = client.writable_fields
            disallowed = [
                f for f in sorted(changed_public_fields)
                if f not in wf and not (f == "rack" and "rack_id" in wf) and not (f == "planned_start_u" and "rack_position" in wf)
            ]
            if disallowed:
                return _invalid(disallowed[0], "FIELD_NOT_WRITABLE", f"Field(s) {disallowed} are not in client's writable_fields.")

        for col in _ASSET_IDENTITY_COLS:
            val = candidate_updates.get(col)
            if val and conn.execute(f"SELECT id FROM physical_assets WHERE lower(TRIM({col})) = lower(TRIM(?)) AND id <> ? LIMIT 1", (val, existing["id"])).fetchone():
                return _conflict(col, "ASSET_IDENTITY_CONFLICT", f"Updated {col} conflicts with another existing asset.")

        target_rack_id = candidate_updates.get("rack_id") or existing.get("rack_id")
        target_start_u = candidate_updates.get("planned_start_u") or existing.get("planned_start_u")
        if target_rack_id and target_start_u is not None:
            occupied, occ_msg = _check_rack_u_occupancy(
                conn, rack_id=str(target_rack_id), start_u=int(target_start_u),
                u_height=int(candidate_updates.get("u_height") or existing.get("u_height") or 1),
                exclude_asset_id=str(existing["id"]),
            )
            if occupied:
                return _conflict("rack_position", "RACK_POSITION_OCCUPIED", occ_msg or "Rack U-slot is already occupied.")

        if not changes and not tag_names:
            _sync_mapping_if_live(repo, client, "asset", ext_id, pub_id, dry_run)
            return _ok("unchanged", pub_id)

        if not dry_run:
            if candidate_updates:
                set_clauses = [f"{col} = ?" for col in candidate_updates] + ["version = version + 1", "updated_at = ?"]
                conn.execute(f"UPDATE physical_assets SET {', '.join(set_clauses)} WHERE id = ?", (*candidate_updates.values(), now_iso, existing["id"]))
                dev_updates = [(dev_col, candidate_updates[col]) for col, dev_col in (("management_ip", "ip_address"), ("hostname", "hostname")) if col in candidate_updates]
                if dev_updates:
                    conn.execute(
                        f"UPDATE devices SET {', '.join(f'{c} = ?' for c, _ in dev_updates)} WHERE asset_id = ?",
                        (*[v for _, v in dev_updates], existing["id"]),
                    )
            if tag_names:
                _apply_source_scoped_tags(conn, client=client, asset_id=str(existing["id"]), resolved_tag_ids=resolved_tag_ids, missing_tags=missing_tags, now_iso=now_iso)
            _sync_mapping_if_live(repo, client, "asset", ext_id, pub_id, False)
        return _ok("update" if changes or tag_names else "unchanged", pub_id, changes)

    # Unmapped asset: check existing DB assets for identity match / conflict
    matched_assets: dict[str, dict[str, Any]] = {}
    matched_field: str | None = None
    for col, val in (("management_ip", norm_ip), ("hostname", hostname), ("asset_tag", asset_tag), ("serial_number", serial_number)):
        if not val:
            continue
        row = conn.execute(
            f"SELECT pa.id, pa.public_id, pa.site_id, {_SITE_TENANT_EXPR} AS site_tenant_id FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id WHERE lower(TRIM(pa.{col})) = lower(TRIM(?)) LIMIT 1",
            (val,),
        ).fetchone()
        if row:
            matched_assets[str(row["id"])] = dict(row)
            matched_field = matched_field or col

    if len(matched_assets) > 1:
        return _conflict(matched_field or "management_ip", "ASSET_IDENTITY_CONFLICT", "Identity fields match multiple distinct existing assets; automatic merge rejected.")
    if len(matched_assets) == 1:
        match = next(iter(matched_assets.values()))
        in_scope = str(match["site_tenant_id"]) == client.tenant_id and (not client.allowed_site_ids or str(match["site_id"]) in client.allowed_site_ids)
        if in_scope:
            return _conflict(matched_field or "management_ip", "EXTERNAL_MAPPING_REQUIRED", "Existing asset matched by identity field; confirm external mapping before syncing.")
        return _conflict(matched_field or "management_ip", "ASSET_IDENTITY_CONFLICT", "Asset identity conflicts with an existing record.")

    if client.allowed_site_ids and (not site_id or site_id not in client.allowed_site_ids):
        return _invalid("site_id", "SITE_ACCESS_DENIED", "Site is required and must be within client's authorized site scope.")

    if rack_id and start_u is not None:
        occupied, occ_msg = _check_rack_u_occupancy(conn, rack_id=rack_id, start_u=start_u, u_height=u_height)
        if occupied:
            return _conflict("rack_position", "RACK_POSITION_OCCUPIED", occ_msg or "Rack U-slot is already occupied.")

    create_changes = {"hostname": {"old": None, "new": hostname}, "management_ip": {"old": None, "new": norm_ip}}
    if dry_run:
        return _ok("create", None, create_changes)

    new_asset_id, new_public_id = f"ast_{uuid.uuid4().hex[:16]}", str(uuid.uuid4())
    conn.execute(
        """
        INSERT INTO physical_assets (
            id, public_id, version, asset_type, asset_tag, serial_number,
            vendor, model, hostname, management_ip, business_ip,
            site_id, rack_id, rack, rack_position, planned_start_u, u_height,
            device_role, platform, status, lifecycle_status, department, notes,
            vlan, uplink_switch, uplink_port, snmp_credential_id,
            source_type, source_ref, created_at, updated_at
        ) VALUES (
            ?, ?::uuid, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        """,
        (
            new_asset_id, new_public_id, asset_type, asset_tag, serial_number,
            str(payload.get("vendor") or ""), str(payload.get("model") or ""),
            hostname, norm_ip, norm_biz_ip, site_id, rack_id, rack_name_val,
            f"U{start_u}" if start_u is not None else (str(payload.get("rack_position") or "") or None),
            start_u, u_height, str(payload.get("device_role") or ""), str(payload.get("platform") or ""),
            str(payload.get("status") or "active"), str(payload.get("lifecycle_status") or "staging"),
            str(payload.get("department") or ""), str(payload.get("notes") or ""),
            str(payload.get("vlan") or ""), str(payload.get("uplink_switch") or ""),
            str(payload.get("uplink_port") or ""), snmp_cred_id,
            f"open_api:{client.source_code}", ext_id, now_iso, now_iso,
        ),
    )
    repo.create_mapping(tenant_id=client.tenant_id, resource_type="asset", source_code=client.source_code, external_id=ext_id, resource_public_id=new_public_id)
    if tag_names:
        _apply_source_scoped_tags(conn, client=client, asset_id=new_asset_id, resolved_tag_ids=resolved_tag_ids, missing_tags=missing_tags, now_iso=now_iso)
    return _ok("create", new_public_id, create_changes)


def _apply_source_scoped_tags(conn, *, client: OpenAPIClientContext, asset_id: str, resolved_tag_ids: list[str], missing_tags: list[str], now_iso: str) -> None:
    """Merge tags scoped to this source_code without touching manual or other-source tags."""
    tag_source = f"open_api:{client.source_code}"
    all_tag_ids = list(resolved_tag_ids)
    for tname in missing_tags:
        code = re.sub(r"[^a-zA-Z0-9_-]+", "_", tname).strip("_").lower() or f"tag_{uuid.uuid4().hex[:6]}"
        existing = conn.execute("SELECT id FROM tag_definitions WHERE lower(code) = lower(?)", (code,)).fetchone()
        if existing:
            all_tag_ids.append(str(existing["id"]))
        else:
            new_tid = f"tag_{uuid.uuid4().hex[:16]}"
            _ensure_tag_category(conn, "custom", "Custom", "自定义")
            conn.execute(
                "INSERT INTO tag_definitions (id, category, code, label, source_type, is_active, created_at, updated_at) VALUES (?, 'custom', ?, ?, ?, 1, ?, ?)",
                (new_tid, code, tname, tag_source, now_iso, now_iso),
            )
            all_tag_ids.append(new_tid)

    conn.execute("DELETE FROM tag_assignments WHERE resource_type = 'asset' AND resource_id = ? AND source_type = ?", (asset_id, tag_source))
    for tid in dict.fromkeys(all_tag_ids):
        conn.execute(
            "INSERT INTO tag_assignments (resource_type, resource_id, tag_id, source_type, created_at, created_by) VALUES ('asset', ?, ?, ?, ?, ?) ON CONFLICT (resource_type, resource_id, tag_id) DO NOTHING",
            (asset_id, tid, tag_source, now_iso, client.id),
        )


def recompute_job_summary(conn, batch_id: str) -> tuple[dict[str, int], bool, bool]:
    """Recompute unified summary counts from open_api_import_job_items."""
    rows = conn.execute("SELECT action, stage_inventory, stage_identify, stage_monitor FROM open_api_import_job_items WHERE batch_id = ?", (batch_id,)).fetchall()
    summary = empty_summary(total=len(rows))
    stage_failures = succeeded_count = 0
    for r in rows:
        act = r["action"]
        if key := _ACTION_TO_SUMMARY_KEY.get(act):
            summary[key] += 1
        has_stage_fail = "failed" in (r["stage_inventory"], r["stage_identify"], r["stage_monitor"])
        if has_stage_fail and act not in ("conflict", "invalid"):
            stage_failures += 1
            if act != "failed":
                summary["failed"] += 1
        elif act in ("create", "update", "unchanged", "skip"):
            succeeded_count += 1
    has_any_failure = stage_failures > 0 or summary["failed"] > 0
    return summary, has_any_failure, bool(rows) and succeeded_count == 0 and has_any_failure


def load_client_context_for_job(conn, client_id: str) -> OpenAPIClientContext | None:
    rec = OpenApiRepository(conn).get_client_by_id(client_id)
    return client_context_from_record(rec) if rec else None
