"""Shared Asset Write Service for Nexora Open Platform Phase 1 (PR-04).

Centralizes immutable-field reconciliation, identity matching & conflict detection,
tenant/site-isolated resource resolution, RFC 7396 JSON Merge Patch semantics,
strong ETag / If-Match enforcement, source-scoped tag merging, and linked device sync.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
import ipaddress
import logging
import re
from typing import Any, Callable, Iterable, Iterator, Mapping
import uuid

from database.core import get_db_connection
from open_api.auth import OpenAPIClientContext, OpenAPIError, ensure_site_allowed
from open_api.schemas import compute_strong_etag, project_asset_detail
from repository.open_api_repository import OpenApiRepository
from services import tag_service

logger = logging.getLogger(__name__)

# Reconciled with backend/api/assets.py `_ASSET_IMMUTABLE_AFTER_CREATE_FIELDS`.
DEFAULT_PROTECTED_ASSET_FIELDS: frozenset[str] = frozenset({
    "asset_type", "asset_tag", "vendor", "model", "hostname", "management_ip", "u_height",
})
ASSET_IDENTITY_FIELDS: tuple[str, ...] = ("management_ip", "hostname", "asset_tag", "serial_number")
ASSET_READONLY_FIELDS: frozenset[str] = frozenset({
    "id", "public_id", "version", "created_at", "updated_at", "external_id",
    "is_managed", "takeover_error", "online_status", "onboarding_status",
    "password", "normal_password", "admin_password", "enable_password",
    "snmp_community", "username", "normal_username", "admin_username",
    "credential_governance_mode", "takeover_exempt_reason", "takeover_exempt_at",
    "source_type", "source_ref",
})
ASSET_MUTABLE_FIELDS: frozenset[str] = frozenset({
    "asset_type", "asset_tag", "serial_number", "vendor", "model", "hostname",
    "management_ip", "business_ip", "site_id", "site_name", "rack_id", "rack",
    "rack_position", "u_height", "device_role", "platform", "status",
    "lifecycle_status", "department", "notes", "vlan", "uplink_switch",
    "uplink_port", "purchase_date", "warranty_expiry", "connection_method",
    "management_port", "snmp_port", "device_category", "function", "zone",
    "power_watts", "credential_id", "admin_credential_id", "snmp_credential_id",
    "snmp_credential_name", "tags", "tag_names",
})
ASSET_NULLABLE_FIELDS: frozenset[str] = frozenset({
    "asset_tag", "serial_number", "vendor", "model", "business_ip", "rack_id",
    "rack", "rack_position", "device_role", "platform", "department", "notes",
    "vlan", "uplink_switch", "uplink_port", "purchase_date", "warranty_expiry",
    "connection_method", "management_port", "snmp_port", "device_category",
    "function", "zone", "credential_id", "admin_credential_id",
    "snmp_credential_id", "snmp_credential_name",
})
_SQL_TRUE_NULL_COLUMNS: frozenset[str] = frozenset({"rack_id", "rack_position", "management_port", "snmp_port"})
VALID_ASSET_TYPES: frozenset[str] = frozenset({
    "network_device", "server", "storage", "security", "power", "optical", "dumb_device", "other",
})
VALID_ASSET_STATUSES: frozenset[str] = frozenset({"active", "inactive", "maintenance", "decommissioned", "planned"})
VALID_LIFECYCLE_STATUSES: frozenset[str] = frozenset({
    "staging", "production", "maintenance", "decommissioned", "retired", "planned",
})
_DEVICE_SYNC_COLUMNS: tuple[tuple[str, str], ...] = (
    ("hostname", "hostname"), ("management_ip", "ip_address"), ("serial_number", "sn"),
    ("serial_number", "serial_number"), ("asset_tag", "asset_tag"), ("model", "model"),
    ("device_role", "role"), ("site_id", "site"), ("site_id", "site_id"),
    ("rack_id", "rack_id"), ("vendor", "vendor"), ("platform", "platform"),
    ("connection_method", "connection_method"), ("snmp_port", "snmp_port"),
    ("management_port", "management_port"), ("snmp_credential_id", "snmp_credential_id"),
    ("credential_id", "credential_id"), ("admin_credential_id", "admin_credential_id"),
    ("device_category", "device_category"), ("function", "function"), ("zone", "zone"),
    ("power_watts", "power_watts"), ("lifecycle_status", "lifecycle_status"),
)
_MONITORING_TRIGGER_FIELDS: frozenset[str] = frozenset({
    "hostname", "management_ip", "status", "lifecycle_status", "vendor", "platform",
    "connection_method", "management_port", "snmp_port", "snmp_credential_id",
    "credential_id", "admin_credential_id",
})
_ENUM_FIELD_SPECS: tuple[tuple[str, frozenset[str], str, str], ...] = (
    ("asset_type", VALID_ASSET_TYPES, "INVALID_ASSET_TYPE", "network_device"),
    ("status", VALID_ASSET_STATUSES, "INVALID_STATUS", "active"),
    ("lifecycle_status", VALID_LIFECYCLE_STATUSES, "INVALID_LIFECYCLE_STATUS", "staging"),
)
_SIMPLE_STR_FIELDS: tuple[str, ...] = (
    "asset_tag", "serial_number", "vendor", "model", "hostname", "device_role",
    "platform", "department", "notes", "vlan", "uplink_switch", "uplink_port",
    "purchase_date", "warranty_expiry", "connection_method", "device_category",
    "function", "zone",
)
_FIELD_DB_ALIAS = {"site_name": "site_id", "snmp_credential_name": "snmp_credential_id"}
_ASSET_WITH_SITE_SELECT = (
    "SELECT pa.*, COALESCE(CAST(pa.public_id AS TEXT), pa.id) AS public_id_text, "
    "COALESCE(s.tenant_id, 'tenant-default') AS site_tenant_id, COALESCE(s.site_name, '') AS site_name "
    "FROM physical_assets pa LEFT JOIN sites s ON s.id = pa.site_id "
)
_TAG_CODE_SANITIZE_RE = re.compile(r"[^a-z0-9._-]+")
_RACK_U_RE = re.compile(r"^[Uu]?(\d+)$")

_monitoring_sync_hook: Callable[[dict[str, Any]], None] | None = None


def set_monitoring_sync_hook(hook: Callable[[dict[str, Any]], None] | None) -> None:
    """Register or clear a hook called whenever monitoring targets must be refreshed."""
    global _monitoring_sync_hook
    _monitoring_sync_hook = hook


def trigger_monitoring_target_sync(
    *, asset_id: str, device_id: str | None, changed_fields: Iterable[str],
    management_ip: str = "", hostname: str = "",
) -> bool:
    """Notify monitoring / LibreNMS / collector sync when target-relevant fields change."""
    changed = frozenset(changed_fields)
    if not (changed & _MONITORING_TRIGGER_FIELDS):
        return False
    from core.license import get_license_status
    if not get_license_status().has_module("monitoring"):
        return False
    if _monitoring_sync_hook is not None:
        _monitoring_sync_hook({
            "asset_id": asset_id, "device_id": device_id, "changed_fields": sorted(changed),
            "management_ip": management_ip, "hostname": hostname,
        })
        return True
    try:
        from services.collector_sync_service import trigger_async_monitoring_sync
        trigger_async_monitoring_sync()
        return True
    except Exception:
        logger.debug("Monitoring target sync hook unavailable; skipped", exc_info=True)
        return False


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _row_to_dict(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    if isinstance(row, dict):
        return dict(row)
    return {k: row[k] for k in row.keys()} if hasattr(row, "keys") else dict(row)


def _detail(field_name: str | None, code: str, message: str) -> dict[str, Any]:
    return {"field": field_name, "code": code, "message": message}


def _err(status: int, code: str, message: str, *, field_name: str | None = None, detail_code: str | None = None, detail_msg: str | None = None) -> OpenAPIError:
    details = [_detail(field_name, detail_code or code, detail_msg or message)] if field_name else None
    return OpenAPIError(status, code, message, details=details)


@contextmanager
def _managed_conn(conn=None) -> Iterator[tuple[Any, bool]]:
    owns = conn is None
    db = conn if conn is not None else get_db_connection()
    try:
        yield db, owns
    except Exception:
        if owns:
            db.rollback()
        raise
    finally:
        if owns:
            db.close()


def _parse_u_start(rack_position: str | None) -> int | None:
    text = str(rack_position or "").strip()
    match = _RACK_U_RE.fullmatch(text) if text else None
    val = int(match.group(1)) if match else 0
    return val if val >= 1 else None


# ---------------------------------------------------------------------------
# 1. Immutable-Field Policy Reconciliation
# ---------------------------------------------------------------------------


def evaluate_asset_field_write_policy(
    *,
    requested_fields: Iterable[str],
    writable_fields: Iterable[str] | None,
    manual_locked_fields: Iterable[str] | None = None,
    is_create: bool = False,
) -> list[dict[str, str]]:
    """Evaluate which requested fields violate write/immutability policy."""
    allowed_set = frozenset(str(f).strip() for f in (writable_fields or ()) if str(f).strip())
    locked_set = frozenset(str(f).strip() for f in (manual_locked_fields or ()) if str(f).strip())
    details: list[dict[str, str]] = []

    for raw_field in requested_fields:
        fld = str(raw_field).strip()
        if fld in ASSET_READONLY_FIELDS or fld not in ASSET_MUTABLE_FIELDS:
            details.append(_detail(fld, "FIELD_NOT_WRITABLE", f"Field '{fld}' is unknown or read-only."))
            continue
        if not is_create and fld in locked_set:
            details.append(_detail(fld, "FIELD_NOT_WRITABLE", f"Field '{fld}' is manually locked and cannot be overwritten."))
            continue
        candidates = {fld}
        if fld in _FIELD_DB_ALIAS:
            candidates.add(_FIELD_DB_ALIAS[fld])
        elif fld == "tag_names":
            candidates.add("tags")
        elif fld == "tags":
            candidates.add("tag_names")

        if not is_create:
            if not (candidates & allowed_set):
                msg = (
                    f"Protected field '{fld}' requires explicit authorization in writable_fields."
                    if fld in DEFAULT_PROTECTED_ASSET_FIELDS
                    else f"Field '{fld}' is not in client writable_fields."
                )
                details.append(_detail(fld, "FIELD_NOT_WRITABLE", msg))
        elif allowed_set and not (candidates & allowed_set):
            details.append(_detail(fld, "FIELD_NOT_WRITABLE", f"Field '{fld}' is not in client writable_fields."))
    return details


def _extract_manual_locked_fields(asset_row: Mapping[str, Any], extra_locks: Iterable[str] | None = None) -> set[str]:
    locks = {str(f).strip() for f in (extra_locks or ()) if str(f).strip()}
    raw_locked = asset_row.get("locked_fields")
    if isinstance(raw_locked, (list, tuple, set, frozenset)):
        locks.update(str(f).strip() for f in raw_locked if str(f).strip())
    elif isinstance(raw_locked, str) and raw_locked.strip():
        locks.update(part.strip() for part in raw_locked.split(",") if part.strip())
    return locks


# ---------------------------------------------------------------------------
# 2. Validation, Site / Rack / Credential Resolution
# ---------------------------------------------------------------------------


def _validate_ip_field(field_name: str, value: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        return str(ipaddress.ip_address(text))
    except ValueError as exc:
        raise _err(422, "VALIDATION_ERROR", f"Invalid IP address for '{field_name}'.", field_name=field_name, detail_code="INVALID_IP", detail_msg=f"Invalid IPv4/IPv6 address: {text}") from exc


def _resolve_site(conn, client: OpenAPIClientContext, *, site_id: str | None = None, site_name: str | None = None) -> tuple[str, str]:
    """Resolve (site_id, site_name) within client tenant & enforce site scope."""
    raw_id, raw_name = str(site_id or "").strip(), str(site_name or "").strip()
    if not raw_id and not raw_name:
        if client.allowed_site_ids:
            raise OpenAPIError(403, "SITE_ACCESS_DENIED", "API client is restricted to specific sites; site_id or site_name is required.")
        return "", ""

    if raw_id:
        row = conn.execute(
            "SELECT id, site_name, COALESCE(tenant_id, 'tenant-default') AS tenant_id FROM sites "
            "WHERE (id = ? OR CAST(public_id AS TEXT) = ? OR LOWER(site_code) = LOWER(?)) "
            "AND COALESCE(tenant_id, 'tenant-default') = ? LIMIT 1",
            (raw_id, raw_id, raw_id, client.tenant_id),
        ).fetchone()
        if not row:
            raise _err(422, "SITE_NOT_FOUND", f"Site '{raw_id}' was not found.", field_name="site_id", detail_msg=f"Site '{raw_id}' does not exist.")
    else:
        rows = conn.execute(
            "SELECT id, site_name FROM sites WHERE LOWER(TRIM(site_name)) = LOWER(TRIM(?)) AND COALESCE(tenant_id, 'tenant-default') = ?",
            (raw_name, client.tenant_id),
        ).fetchall()
        if not rows:
            raise _err(422, "SITE_NOT_FOUND", f"Site '{raw_name}' was not found.", field_name="site_name", detail_msg=f"Site '{raw_name}' does not exist.")
        if len(rows) > 1:
            raise _err(422, "SITE_AMBIGUOUS", f"Multiple sites match name '{raw_name}'; specify site_id explicitly.", field_name="site_name", detail_msg=f"Ambiguous site name '{raw_name}'.")
        row = rows[0]

    resolved_id = str(row["id"])
    ensure_site_allowed(client, resolved_id)
    return resolved_id, str(row["site_name"] or "")


def _resolve_rack_and_check_u_slot(
    conn, *, site_id: str, rack_id: str | None, rack_name: str | None,
    rack_position: str | None, u_height: int, exclude_asset_id: str | None = None,
) -> tuple[str | None, str]:
    """Resolve rack within site and verify U-slot capacity/occupancy."""
    raw_rack_id, raw_rack_name = str(rack_id or "").strip(), str(rack_name or "").strip()
    if not raw_rack_id and not raw_rack_name:
        return None, ""

    if raw_rack_id:
        row = conn.execute("SELECT id, site_id, rack_name, COALESCE(total_u, 42) AS total_u FROM racks WHERE id = ? OR CAST(public_id AS TEXT) = ? LIMIT 1", (raw_rack_id, raw_rack_id)).fetchone()
        if not row:
            raise _err(422, "RACK_NOT_FOUND", f"Rack '{raw_rack_id}' was not found.", field_name="rack_id", detail_msg=f"Rack '{raw_rack_id}' does not exist.")
        if site_id and str(row["site_id"] or "") != site_id:
            raise _err(422, "RACK_SITE_MISMATCH", "Rack does not belong to the target site.", field_name="rack_id", detail_msg="Rack belongs to a different site.")
    else:
        clauses = ["(LOWER(TRIM(rack_name)) = LOWER(TRIM(?)) OR LOWER(TRIM(rack_code)) = LOWER(TRIM(?)))"]
        params: list[Any] = [raw_rack_name, raw_rack_name]
        if site_id:
            clauses.append("site_id = ?")
            params.append(site_id)
        rows = conn.execute(f"SELECT id, site_id, rack_name, COALESCE(total_u, 42) AS total_u FROM racks WHERE {' AND '.join(clauses)}", tuple(params)).fetchall()
        if not rows:
            raise _err(422, "RACK_NOT_FOUND", f"Rack '{raw_rack_name}' was not found in the target site.", field_name="rack", detail_msg=f"Rack '{raw_rack_name}' does not exist.")
        if len(rows) > 1:
            raise _err(422, "RACK_AMBIGUOUS", f"Multiple racks match '{raw_rack_name}'; specify rack_id explicitly.", field_name="rack", detail_msg=f"Ambiguous rack '{raw_rack_name}'.")
        row = rows[0]

    resolved_rack_id, resolved_rack_name, total_u = str(row["id"]), str(row["rack_name"] or ""), int(row["total_u"] or 42)
    u_start = _parse_u_start(rack_position)
    if u_start is not None:
        u_end = u_start + max(1, int(u_height or 1)) - 1
        if u_end > total_u:
            raise _err(422, "RACK_POSITION_OUT_OF_RANGE", f"Rack position U{u_start}..U{u_end} exceeds rack height ({total_u}U).", field_name="rack_position", detail_msg=f"Exceeds rack height {total_u}U.")
        query = "SELECT id, rack_position, COALESCE(u_height, 1) AS u_height FROM physical_assets WHERE rack_id = ? AND rack_position IS NOT NULL AND TRIM(rack_position) <> ''"
        q_params: list[Any] = [resolved_rack_id]
        if exclude_asset_id:
            query += " AND id != ?"
            q_params.append(exclude_asset_id)
        for occ in conn.execute(query, tuple(q_params)).fetchall():
            occ_start = _parse_u_start(occ["rack_position"])
            if occ_start is None:
                continue
            occ_end = occ_start + max(1, int(occ["u_height"] or 1)) - 1
            if not (u_end < occ_start or u_start > occ_end):
                raise _err(409, "RACK_POSITION_OCCUPIED", f"Rack position U{u_start}..U{u_end} overlaps an existing asset.", field_name="rack_position", detail_msg=f"U{u_start}..U{u_end} is already occupied.")
    return resolved_rack_id, resolved_rack_name


def _resolve_credential_binding(conn, client: OpenAPIClientContext, *, field_name: str, credential_ref: str | None) -> str:
    """Validate credentials:bind scope and resolve credential ID (never leaking secrets)."""
    ref = str(credential_ref or "").strip()
    if not ref:
        return ""
    if "credentials:bind" not in client.scopes:
        raise _err(403, "CREDENTIAL_NOT_ALLOWED", "API client lacks 'credentials:bind' scope to bind credentials.", field_name=field_name, detail_msg="Missing credentials:bind scope.")
    row = conn.execute("SELECT id FROM credentials WHERE id = ? OR credential_name = ? LIMIT 1", (ref, ref)).fetchone()
    if not row:
        raise _err(403, "CREDENTIAL_NOT_ALLOWED", f"Referenced credential '{ref}' is not found or not bindable.", field_name=field_name, detail_msg="Credential not found or not allowed.")
    return str(row["id"])


# ---------------------------------------------------------------------------
# 3. Identity Matching & Conflict Rules
# ---------------------------------------------------------------------------


@dataclass
class IdentityMatchResult:
    status: str  # "bound" | "create" | "mapping_required" | "conflict"
    bound_asset: dict[str, Any] | None = None
    bound_mapping: dict[str, Any] | None = None
    matched_field: str | None = None
    authorized_candidates: list[dict[str, Any]] = field(default_factory=list)
    conflict_reason: str = ""


def _is_asset_authorized(client: OpenAPIClientContext, asset_row: Mapping[str, Any]) -> bool:
    if str(asset_row.get("site_tenant_id") or "tenant-default") != client.tenant_id:
        return False
    return not client.allowed_site_ids or str(asset_row.get("site_id") or "") in client.allowed_site_ids


def _find_assets_by_identity(conn, values: Mapping[str, Any], *, exclude_asset_id: str | None = None) -> list[tuple[str, dict[str, Any]]]:
    hits: list[tuple[str, dict[str, Any]]] = []
    for fld in ASSET_IDENTITY_FIELDS:
        val = str(values.get(fld) or "").strip()
        if not val:
            continue
        sql = f"{_ASSET_WITH_SITE_SELECT}WHERE LOWER(TRIM(pa.{fld})) = LOWER(TRIM(?)) AND TRIM(COALESCE(pa.{fld}, '')) <> ''"
        params: list[Any] = [val]
        if exclude_asset_id:
            sql += " AND pa.id != ?"
            params.append(exclude_asset_id)
        hits.extend((fld, _row_to_dict(r)) for r in conn.execute(sql, tuple(params)).fetchall())
    return hits


def match_asset_identity(conn, client: OpenAPIClientContext, *, external_id: str | None, identity_values: Mapping[str, Any]) -> IdentityMatchResult:
    """Apply Section 3.2 identity matching & conflict rules."""
    clean_ext_id = str(external_id).strip() if external_id is not None and str(external_id).strip() else None
    if clean_ext_id is not None:
        mapping = OpenApiRepository(conn).get_mapping(tenant_id=client.tenant_id, resource_type="asset", source_code=client.source_code, external_id=clean_ext_id)
        if mapping is not None:
            row = conn.execute(f"{_ASSET_WITH_SITE_SELECT}WHERE CAST(pa.public_id AS TEXT) = ? LIMIT 1", (str(mapping["resource_public_id"]),)).fetchone()
            if not row:
                return IdentityMatchResult(status="conflict", bound_mapping=mapping, conflict_reason="External mapping points to a missing asset.")
            asset_dict = _row_to_dict(row)
            if not _is_asset_authorized(client, asset_dict):
                raise OpenAPIError(403, "SITE_ACCESS_DENIED", "Bound asset is outside the API client's authorized tenant or site scope.")
            other_hits = _find_assets_by_identity(conn, identity_values, exclude_asset_id=str(asset_dict["id"]))
            if other_hits:
                return IdentityMatchResult(
                    status="conflict", bound_asset=asset_dict, bound_mapping=mapping,
                    matched_field=other_hits[0][0],
                    conflict_reason=f"Identity field '{other_hits[0][0]}' conflicts with another existing asset.",
                )
            return IdentityMatchResult(status="bound", bound_asset=asset_dict, bound_mapping=mapping)

    hits = _find_assets_by_identity(conn, identity_values)
    if not hits:
        return IdentityMatchResult(status="create")
    distinct_assets = {str(asset_dict["id"]): asset_dict for _fld, asset_dict in hits}
    first_field = hits[0][0]
    if len(distinct_assets) > 1:
        return IdentityMatchResult(status="conflict", matched_field=first_field, conflict_reason="Identity fields match multiple different existing assets.")

    single_asset = next(iter(distinct_assets.values()))
    candidates = [{
        "public_id": str(single_asset.get("public_id_text") or single_asset.get("public_id") or single_asset["id"]),
        "hostname": str(single_asset.get("hostname") or ""),
        "management_ip": str(single_asset.get("management_ip") or ""),
        "asset_tag": str(single_asset.get("asset_tag") or ""),
        "serial_number": str(single_asset.get("serial_number") or ""),
        "site_id": str(single_asset.get("site_id") or ""),
    }] if _is_asset_authorized(client, single_asset) else []
    return IdentityMatchResult(
        status="mapping_required", matched_field=first_field, authorized_candidates=candidates,
        conflict_reason=f"Existing asset matched by '{first_field}'; confirm external mapping before overwriting.",
    )


def _raise_match_conflict_or_mapping(match: IdentityMatchResult, mapping_message: str) -> None:
    if match.status == "conflict":
        raise _err(
            409, "ASSET_IDENTITY_CONFLICT",
            match.conflict_reason or "Asset identity conflicts with existing inventory.",
            field_name=match.matched_field, detail_msg=match.conflict_reason,
        )
    if match.status == "mapping_required":
        details = [_detail(match.matched_field, "EXTERNAL_MAPPING_REQUIRED", match.conflict_reason)]
        for cand in match.authorized_candidates:
            details.append(_detail("candidate", "AUTHORIZED_CANDIDATE", f"public_id={cand['public_id']} hostname={cand['hostname']} management_ip={cand['management_ip']}"))
        raise OpenAPIError(409, "EXTERNAL_MAPPING_REQUIRED", mapping_message, details=details)


# ---------------------------------------------------------------------------
# 4. Source-Scoped Tag Merging
# ---------------------------------------------------------------------------


def _slugify_tag_code(raw: str) -> str:
    cleaned = _TAG_CODE_SANITIZE_RE.sub("-", raw.strip().lower()).strip("._-")
    if not cleaned or not cleaned[0].isalpha():
        cleaned = f"tag-{cleaned}" if cleaned else f"tag-{uuid.uuid4().hex[:8]}"
    return cleaned[:96]


def _resolve_or_create_tag_ids(conn, client: OpenAPIClientContext, raw_tags: Iterable[str], *, auto_create_tags: bool = False) -> list[str]:
    """Resolve tag tokens (id, code, label, label_zh) to tag_definitions.id."""
    resolved_ids: list[str] = []
    for token in (str(t).strip() for t in raw_tags if str(t).strip()):
        row = conn.execute(
            "SELECT id, is_system FROM tag_definitions WHERE is_active = 1 AND (id = ? OR LOWER(code) = LOWER(?) OR LOWER(label) = LOWER(?) OR LOWER(label_zh) = LOWER(?)) LIMIT 1",
            (token, token, token, token),
        ).fetchone()
        if row:
            if row["is_system"]:
                raise _err(422, "VALIDATION_ERROR", f"System tag '{token}' cannot be assigned manually.", field_name="tags", detail_code="SYSTEM_TAG_FORBIDDEN", detail_msg=f"Tag '{token}' is system-managed.")
            resolved_ids.append(str(row["id"]))
            continue
        if not auto_create_tags:
            raise _err(422, "TAG_NOT_FOUND", f"Tag '{token}' does not exist and auto_create_tags is disabled.", field_name="tags", detail_msg=f"Tag '{token}' not found.")
        if "tags:create" not in client.scopes:
            raise _err(403, "INSUFFICIENT_SCOPE", "API client lacks 'tags:create' scope to auto-create tags.", field_name="tags", detail_code="MISSING_SCOPE", detail_msg="Missing scope: tags:create")
        tag_id, code, now = f"tag-{uuid.uuid4().hex[:12]}", _slugify_tag_code(token), _utc_now_iso()
        if conn.execute("SELECT 1 FROM tag_definitions WHERE code = ?", (code,)).fetchone():
            code = f"{code[:87]}-{uuid.uuid4().hex[:8]}"
        conn.execute(
            "INSERT INTO tag_categories (code, label, label_zh, description, exclusive, sort_order, is_system, is_active) "
            "VALUES ('business', 'Business', '业务属性', '业务用途和归属', 0, 10, 0, 1) ON CONFLICT (code) DO NOTHING"
        )
        conn.execute(
            "INSERT INTO tag_definitions (id, category, code, label, label_zh, color, icon, description, resource_types, exclusive_group, priority, source_type, is_system, is_active, sort_order, built_in, created_at, updated_at) "
            "VALUES (?, 'business', ?, ?, ?, '#64748b', '', '', '[\"device\"]', '', 0, ?, 0, 1, 100, 0, ?, ?)",
            (tag_id, code, token, token, f"open_api:{client.source_code}", now, now),
        )
        resolved_ids.append(tag_id)
    return list(dict.fromkeys(resolved_ids))


def merge_source_scoped_tags(conn, client: OpenAPIClientContext, *, asset_id: str, raw_tags: Iterable[str], auto_create_tags: bool = False) -> bool:
    """Merge tags scoped strictly to ``open_api:{client.source_code}``."""
    device_row = conn.execute("SELECT id FROM devices WHERE asset_id = ? LIMIT 1", (asset_id,)).fetchone()
    if not device_row:
        return False
    device_id = str(device_row["id"])
    desired_set = set(_resolve_or_create_tag_ids(conn, client, raw_tags, auto_create_tags=auto_create_tags))
    source_marker = f"open_api:{client.source_code}"
    current_source_set = {str(r["tag_id"]) for r in conn.execute("SELECT tag_id FROM tag_assignments WHERE resource_type = 'device' AND resource_id = ? AND source_type = ?", (device_id, source_marker)).fetchall()}
    all_current_set = {str(r["tag_id"]) for r in conn.execute("SELECT tag_id, source_type FROM tag_assignments WHERE resource_type = 'device' AND resource_id = ?", (device_id,)).fetchall()}
    to_remove, to_add = current_source_set - desired_set, desired_set - all_current_set
    if not to_remove and not to_add:
        return False
    now = _utc_now_iso()
    for tid in to_remove:
        conn.execute("DELETE FROM tag_assignments WHERE resource_type = 'device' AND resource_id = ? AND tag_id = ? AND source_type = ?", (device_id, tid, source_marker))
    for tid in to_add:
        conn.execute(
            "INSERT INTO tag_assignments (resource_type, resource_id, tag_id, source_type, created_at, created_by) VALUES ('device', ?, ?, ?, ?, ?) ON CONFLICT (resource_type, resource_id, tag_id) DO NOTHING",
            (device_id, tid, source_marker, now, f"open_api:{client.id}"),
        )
    return True


def _load_asset_tags(conn, asset_id: str) -> list[str]:
    device_row = conn.execute("SELECT id FROM devices WHERE asset_id = ? LIMIT 1", (asset_id,)).fetchone()
    if not device_row:
        return []
    rows = conn.execute(
        "SELECT td.code, td.label FROM tag_assignments ta JOIN tag_definitions td ON td.id = ta.tag_id "
        "WHERE ta.resource_type = 'device' AND ta.resource_id = ? AND td.is_active = 1 ORDER BY td.category, td.sort_order, td.code",
        (str(device_row["id"]),),
    ).fetchall()
    return [str(r["code"] or r["label"]) for r in rows]


# ---------------------------------------------------------------------------
# 5. Linked Device Creation & Synchronization
# ---------------------------------------------------------------------------


def _create_linked_device_for_open_api(conn, *, asset_id: str, tenant_id: str, source_code: str, asset_data: Mapping[str, Any]) -> str:
    """Create a linked `devices` row for network_device / server assets."""
    from core.license import enforce_quota, get_license_status
    has_monitoring = get_license_status().has_module("monitoring")
    enforce_quota(conn, "max_devices", increment=1, require_module="cmdb")
    device_id = str(uuid.uuid4())
    sn = str(asset_data.get("serial_number") or "")
    site_id = str(asset_data.get("site_id") or "")
    dev_status = "pending" if has_monitoring else "unmonitored"
    conn.execute(
        """
        INSERT INTO devices (
            id, tenant_id, asset_id, hostname, ip_address, platform, status, compliance,
            username, password, sn, serial_number, asset_tag, model, version, role,
            site, site_id, rack_id, uptime, connection_method, vendor, snmp_community,
            snmp_port, snmp_credential_id, management_port, lifecycle_status,
            device_category, function, zone, power_watts, onboarding_status,
            credential_id, admin_credential_id, source_type, source_ref
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, 'unknown', '', '', ?, ?, ?, ?, '', ?,
            ?, ?, ?, '0d 0h', ?, ?, '', ?, ?, ?, ?, ?, ?, ?, ?, 'pending_credentials',
            ?, ?, 'open_api', ?
        )
        """,
        (
            device_id, tenant_id, asset_id, str(asset_data.get("hostname") or ""),
            str(asset_data.get("management_ip") or ""), str(asset_data.get("platform") or ""),
            dev_status,
            sn, sn, str(asset_data.get("asset_tag") or ""), str(asset_data.get("model") or ""),
            str(asset_data.get("device_role") or ""), site_id, site_id, str(asset_data.get("rack_id") or ""),
            str(asset_data.get("connection_method") or "ssh"), str(asset_data.get("vendor") or ""),
            int(asset_data.get("snmp_port") or 161), str(asset_data.get("snmp_credential_id") or ""),
            int(asset_data.get("management_port") or 22), str(asset_data.get("lifecycle_status") or "staging"),
            str(asset_data.get("device_category") or ""), str(asset_data.get("function") or ""),
            str(asset_data.get("zone") or "Unknown"), int(asset_data.get("power_watts") or 0),
            str(asset_data.get("credential_id") or ""), str(asset_data.get("admin_credential_id") or ""), source_code,
        ),
    )
    try:
        tag_service.sync_device_status_tag(conn, device_id, dev_status, commit=False)
    except Exception:
        logger.debug("Skipping initial device status tag sync for %s", device_id, exc_info=True)
    return device_id


def sync_linked_device_and_monitoring(conn, *, asset_id: str, asset_row: Mapping[str, Any], changed_fields: set[str]) -> tuple[str | None, bool]:
    """Sync changed fields to the linked `devices` row and trigger monitoring refresh if needed."""
    dev_row = conn.execute("SELECT id FROM devices WHERE asset_id = ? LIMIT 1", (asset_id,)).fetchone()
    if not dev_row:
        return None, False
    device_id = str(dev_row["id"])

    assignments: list[str] = []
    params: list[Any] = []
    for asset_col, dev_col in _DEVICE_SYNC_COLUMNS:
        if asset_col not in changed_fields:
            continue
        val = asset_row.get(asset_col)
        if val is None:
            val = 161 if dev_col == "snmp_port" else (22 if dev_col == "management_port" else (0 if dev_col == "power_watts" else ""))
        assignments.append(f"{dev_col} = ?")
        params.append(val)
    if assignments:
        conn.execute(f"UPDATE devices SET {', '.join(assignments)} WHERE id = ?", (*params, device_id))

    return device_id, trigger_monitoring_target_sync(
        asset_id=asset_id, device_id=device_id, changed_fields=changed_fields,
        management_ip=str(asset_row.get("management_ip") or ""), hostname=str(asset_row.get("hostname") or ""),
    )


# ---------------------------------------------------------------------------
# 6. Asset Fetch & Result Helper
# ---------------------------------------------------------------------------


def _fetch_asset_detail_dict(conn, *, asset_id: str, tenant_id: str, source_code: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT pa.id, COALESCE(CAST(pa.public_id AS TEXT), pa.id) AS public_id,
               COALESCE(pa.version, 1) AS version, pa.asset_type, pa.asset_tag,
               pa.serial_number, pa.vendor, pa.model, pa.hostname, pa.management_ip,
               pa.business_ip, pa.site_id, COALESCE(s.site_name, '') AS site_name,
               pa.rack_id, pa.rack, pa.rack_position, pa.u_height, pa.device_role,
               pa.platform, pa.status, pa.lifecycle_status, pa.department, pa.notes,
               pa.vlan, pa.uplink_switch, pa.uplink_port, pa.purchase_date,
               pa.warranty_expiry, pa.connection_method, pa.management_port,
               pa.snmp_port, pa.device_category, pa.function, pa.zone,
               pa.power_watts, pa.is_managed, pa.credential_id,
               pa.admin_credential_id, pa.snmp_credential_id, pa.created_at,
               pa.updated_at, erm.external_id
        FROM physical_assets pa
        LEFT JOIN sites s ON s.id = pa.site_id
        LEFT JOIN external_resource_mappings erm
            ON erm.resource_type = 'asset' AND erm.tenant_id = ? AND erm.source_code = ?
            AND CAST(erm.resource_public_id AS TEXT) = COALESCE(CAST(pa.public_id AS TEXT), pa.id)
        WHERE pa.id = ? LIMIT 1
        """,
        (tenant_id, source_code, asset_id),
    ).fetchone()
    if not row:
        raise RuntimeError(f"Asset {asset_id} disappeared after write")
    data = _row_to_dict(row)
    data["tags"] = _load_asset_tags(conn, asset_id)
    return data


@dataclass
class AssetWriteResult:
    action: str  # "create" | "update" | "unchanged" | "skip"
    http_status: int
    asset: dict[str, Any]
    etag: str
    changes: dict[str, dict[str, Any]] = field(default_factory=dict)
    monitoring_synced: bool = False


def _build_write_result(conn, client: OpenAPIClientContext, asset_id: str, action: str, http_status: int, *, changes: dict[str, dict[str, Any]] | None = None, monitoring_synced: bool = False) -> AssetWriteResult:
    detail = project_asset_detail(_fetch_asset_detail_dict(conn, asset_id=asset_id, tenant_id=client.tenant_id, source_code=client.source_code))
    return AssetWriteResult(
        action=action, http_status=http_status, asset=detail.model_dump(),
        etag=compute_strong_etag(detail.public_id, detail.version, detail.updated_at),
        changes=changes or {}, monitoring_synced=monitoring_synced,
    )


def _parse_int_range(field_name: str, raw: Any, lo: int, hi: int | None, range_msg: str) -> int:
    try:
        val = int(raw)
    except (TypeError, ValueError) as exc:
        raise _err(422, "VALIDATION_ERROR", f"{field_name} must be an integer.", field_name=field_name, detail_code="INVALID_TYPE", detail_msg=f"Expected integer {range_msg}.") from exc
    if val < lo or (hi is not None and val > hi):
        raise _err(422, "VALIDATION_ERROR", f"{field_name} must be {range_msg}.", field_name=field_name, detail_code="OUT_OF_RANGE", detail_msg=f"{field_name} must be {range_msg}.")
    return val


# ---------------------------------------------------------------------------
# 7. Public Write Operations (Create / Upsert / RFC 7396 PATCH)
# ---------------------------------------------------------------------------


def _validate_and_prepare_fields(
    conn, client: OpenAPIClientContext, payload: Mapping[str, Any], *,
    is_create: bool, existing_asset: Mapping[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str] | None]:
    """Validate incoming field values and resolve site/rack/credentials."""
    data: dict[str, Any] = {}
    raw_tags: list[str] | None = None

    if "tags" in payload or "tag_names" in payload:
        tag_val = payload.get("tags") if "tags" in payload else payload.get("tag_names")
        if tag_val is None:
            raw_tags = []
        elif isinstance(tag_val, list):
            raw_tags = [str(t).strip() for t in tag_val if str(t).strip()]
        else:
            raise _err(422, "VALIDATION_ERROR", "Field 'tags' must be a list of strings.", field_name="tags", detail_code="INVALID_TYPE", detail_msg="Expected array of strings.")

    for fld, valid_vals, err_code, default_val in _ENUM_FIELD_SPECS:
        if fld in payload and payload[fld] is not None:
            val = str(payload[fld]).strip()
            if val not in valid_vals:
                raise _err(422, "VALIDATION_ERROR", f"Unsupported {fld} '{val}'.", field_name=fld, detail_code=err_code, detail_msg=f"Invalid {fld} '{val}'.")
            data[fld] = val
        elif is_create:
            data[fld] = default_val

    for ip_col in ("management_ip", "business_ip"):
        if ip_col in payload:
            data[ip_col] = "" if payload[ip_col] is None else _validate_ip_field(ip_col, str(payload[ip_col]))

    if "u_height" in payload and payload["u_height"] is not None:
        data["u_height"] = _parse_int_range("u_height", payload["u_height"], 1, 64, "between 1 and 64")
    elif is_create:
        data["u_height"] = 1
    if "power_watts" in payload and payload["power_watts"] is not None:
        data["power_watts"] = _parse_int_range("power_watts", payload["power_watts"], 0, None, ">= 0")
    for port_col in ("management_port", "snmp_port"):
        if port_col in payload:
            data[port_col] = None if payload[port_col] is None else _parse_int_range(port_col, payload[port_col], 1, 65535, "between 1 and 65535")

    for col in _SIMPLE_STR_FIELDS:
        if col in payload:
            data[col] = "" if payload[col] is None else str(payload[col]).strip()

    if "site_id" in payload or "site_name" in payload:
        data["site_id"], _ = _resolve_site(conn, client, site_id=payload.get("site_id"), site_name=payload.get("site_name"))
    elif is_create:
        data["site_id"], _ = _resolve_site(conn, client, site_id=None, site_name=None)

    eff_site_id = data.get("site_id", str((existing_asset or {}).get("site_id") or ""))
    eff_u_height = int(data.get("u_height", (existing_asset or {}).get("u_height") or 1))
    from core.device_access_policy import has_any_device_access_module
    from core.license import get_license_status
    lic = get_license_status()
    has_dcim = lic.has_module("dcim")
    is_ledger_only = not has_any_device_access_module(lic)
    if not has_dcim:
        for rack_field in ("rack_id", "rack", "rack_position"):
            if rack_field in payload and payload[rack_field] is not None and str(payload[rack_field]).strip() != "":
                if existing_asset is None or payload[rack_field] != existing_asset.get(rack_field):
                    raise _err(
                        403, "LICENSE_MODULE_DISABLED",
                        f"Field '{rack_field}' requires the 'dcim' license module.",
                        field_name=rack_field, detail_code="LICENSE_MODULE_DISABLED",
                        detail_msg=f"Module 'dcim' is required to set '{rack_field}'.",
                    )
    if is_ledger_only:
        for cred_field in ("credential_id", "admin_credential_id", "snmp_credential_id", "snmp_credential_name"):
            if cred_field in payload and payload[cred_field] is not None and str(payload[cred_field]).strip() != "":
                if existing_asset is None or payload[cred_field] != existing_asset.get(_FIELD_DB_ALIAS.get(cred_field, cred_field)):
                    raise _err(
                        422, "FIELD_NOT_ALLOWED_IN_LICENSE_MODE",
                        f"Field '{cred_field}' is not allowed without an enabled device-access license module.",
                        field_name=cred_field, detail_code="FIELD_NOT_ALLOWED_IN_LICENSE_MODE",
                        detail_msg=f"Field '{cred_field}' is disallowed in standalone CMDB mode.",
                    )
        if "snmp_port" in payload and payload["snmp_port"] not in (None, 161):
            if existing_asset is None or payload["snmp_port"] != existing_asset.get("snmp_port"):
                raise _err(
                    422, "FIELD_NOT_ALLOWED_IN_LICENSE_MODE",
                    "Field 'snmp_port' is not allowed without an enabled device-access license module.",
                    field_name="snmp_port", detail_code="FIELD_NOT_ALLOWED_IN_LICENSE_MODE",
                    detail_msg="Field 'snmp_port' is disallowed in standalone CMDB mode.",
                )
    if has_dcim and ("rack_id" in payload or "rack" in payload or "rack_position" in payload or (not is_create and "u_height" in data)):
        req_rack_id = payload.get("rack_id") if "rack_id" in payload else (existing_asset or {}).get("rack_id")
        req_rack_name = payload.get("rack") if "rack" in payload else (None if "rack_id" in payload else (existing_asset or {}).get("rack"))
        req_rack_pos = payload.get("rack_position") if "rack_position" in payload else (existing_asset or {}).get("rack_position")
        if "rack_id" in payload and payload["rack_id"] is None and not payload.get("rack"):
            data["rack_id"], data["rack"] = None, ""
            if "rack_position" in payload and payload["rack_position"] is None:
                data["rack_position"] = None
        elif req_rack_id or req_rack_name:
            data["rack_id"], data["rack"] = _resolve_rack_and_check_u_slot(
                conn, site_id=eff_site_id, rack_id=req_rack_id, rack_name=req_rack_name,
                rack_position=req_rack_pos, u_height=eff_u_height,
                exclude_asset_id=str(existing_asset["id"]) if existing_asset else None,
            )
            if "rack_position" in payload:
                data["rack_position"] = None if payload["rack_position"] is None else str(payload["rack_position"]).strip() or None
        elif "rack_position" in payload:
            data["rack_position"] = None if payload["rack_position"] is None else str(payload["rack_position"]).strip() or None

    for cred_col in ("credential_id", "admin_credential_id"):
        if cred_col in payload:
            data[cred_col] = _resolve_credential_binding(conn, client, field_name=cred_col, credential_ref=payload[cred_col])
    if "snmp_credential_id" in payload or "snmp_credential_name" in payload:
        ref_field = "snmp_credential_id" if "snmp_credential_id" in payload else "snmp_credential_name"
        data["snmp_credential_id"] = _resolve_credential_binding(conn, client, field_name=ref_field, credential_ref=payload.get(ref_field))

    if is_create:
        if not data.get("hostname") and data.get("asset_type", "network_device") == "network_device" and data.get("management_ip"):
            data["hostname"] = data["management_ip"]
        if not data.get("hostname") and not data.get("management_ip") and not data.get("asset_tag"):
            raise _err(422, "VALIDATION_ERROR", "At least one of hostname, management_ip, or asset_tag is required.", field_name="hostname", detail_code="REQUIRED_IDENTITY", detail_msg="Provide hostname, management_ip, or asset_tag.")
    return data, raw_tags


def _insert_new_asset_in_tx(
    conn, client: OpenAPIClientContext, *, data: dict[str, Any], raw_tags: list[str] | None,
    external_id: str | None, source_updated_at: str | None, auto_create_tags: bool,
) -> AssetWriteResult:
    asset_id, public_id, now = f"asset-{uuid.uuid4().hex[:12]}", str(uuid.uuid4()), _utc_now_iso()
    row_values: dict[str, Any] = {
        "id": asset_id, "public_id": public_id, "version": 1,
        "asset_type": data.get("asset_type", "network_device"),
        "asset_tag": data.get("asset_tag", ""), "serial_number": data.get("serial_number", ""),
        "vendor": data.get("vendor", ""), "model": data.get("model", ""),
        "hostname": data.get("hostname", ""), "site_id": data.get("site_id", ""),
        "rack_id": data.get("rack_id"), "rack": data.get("rack", ""),
        "rack_position": data.get("rack_position"), "u_height": int(data.get("u_height", 1)),
        "management_ip": data.get("management_ip", ""), "business_ip": data.get("business_ip", ""),
        "device_role": data.get("device_role", ""), "vlan": data.get("vlan", ""),
        "uplink_switch": data.get("uplink_switch", ""), "uplink_port": data.get("uplink_port", ""),
        "status": data.get("status", "active"), "lifecycle_status": data.get("lifecycle_status", "staging"),
        "purchase_date": data.get("purchase_date", ""), "warranty_expiry": data.get("warranty_expiry", ""),
        "department": data.get("department", ""), "notes": data.get("notes", ""),
        "platform": data.get("platform", ""), "connection_method": data.get("connection_method") or "ssh",
        "management_port": data["management_port"] if data.get("management_port") is not None else 22,
        "snmp_port": data["snmp_port"] if data.get("snmp_port") is not None else 161,
        "device_category": data.get("device_category", ""), "function": data.get("function", ""),
        "zone": data.get("zone") or "Unknown", "power_watts": int(data.get("power_watts", 0)),
        "credential_id": data.get("credential_id", ""), "admin_credential_id": data.get("admin_credential_id", ""),
        "snmp_credential_id": data.get("snmp_credential_id", ""),
        "source_type": "open_api", "source_ref": client.source_code, "created_at": now, "updated_at": now,
    }
    cols = list(row_values.keys())
    placeholders = ["?::uuid" if c == "public_id" else "?" for c in cols]
    conn.execute(f"INSERT INTO physical_assets ({', '.join(cols)}) VALUES ({', '.join(placeholders)})", tuple(row_values[c] for c in cols))

    if row_values["asset_type"] in ("network_device", "server"):
        _create_linked_device_for_open_api(conn, asset_id=asset_id, tenant_id=client.tenant_id, source_code=client.source_code, asset_data=row_values)
    if raw_tags is not None:
        merge_source_scoped_tags(conn, client, asset_id=asset_id, raw_tags=raw_tags, auto_create_tags=auto_create_tags)
    if external_id is not None and str(external_id).strip():
        OpenApiRepository(conn).create_mapping(
            tenant_id=client.tenant_id, resource_type="asset", source_code=client.source_code,
            external_id=str(external_id).strip(), resource_public_id=public_id, source_updated_at=source_updated_at,
        )
    return _build_write_result(conn, client, asset_id, "create", 201)


def _apply_update_in_tx(
    conn, client: OpenAPIClientContext, *, existing_asset: dict[str, Any],
    data: dict[str, Any], raw_tags: list[str] | None, auto_create_tags: bool,
    expected_version: int | None = None, external_id: str | None = None,
    source_updated_at: str | None = None,
) -> AssetWriteResult:
    asset_id = str(existing_asset["id"])
    current_version = int(existing_asset.get("version") or 1)
    updates: list[str] = []
    params: list[Any] = []
    changes: dict[str, dict[str, Any]] = {}
    changed_fields: set[str] = set()

    for col, new_val in data.items():
        old_val = existing_asset.get(col)
        norm_old = old_val if col in _SQL_TRUE_NULL_COLUMNS else ("" if old_val is None else old_val)
        norm_new = new_val if col in _SQL_TRUE_NULL_COLUMNS else ("" if new_val is None else new_val)
        if norm_old == norm_new:
            continue
        updates.append(f"{col} = ?")
        params.append(new_val)
        changes[col] = {"old": norm_old, "new": norm_new}
        changed_fields.add(col)

    tags_changed = False
    if raw_tags is not None:
        tags_changed = merge_source_scoped_tags(conn, client, asset_id=asset_id, raw_tags=raw_tags, auto_create_tags=auto_create_tags)
        if tags_changed:
            changes["tags"] = {"old": "previous", "new": list(raw_tags)}
            changed_fields.add("tags")

    if not updates and not tags_changed:
        return _build_write_result(conn, client, asset_id, "unchanged", 200)

    updates.extend(["version = COALESCE(version, 1) + 1", "updated_at = ?"])
    where_ver = expected_version if expected_version is not None else current_version
    cur = conn.execute(
        f"UPDATE physical_assets SET {', '.join(updates)} WHERE id = ? AND COALESCE(version, 1) = ?",
        (*params, _utc_now_iso(), asset_id, int(where_ver)),
    )
    if not cur.rowcount:
        raise OpenAPIError(412, "VERSION_CONFLICT", "Asset was concurrently modified; refresh ETag and retry.")

    _device_id, monitoring_synced = sync_linked_device_and_monitoring(
        conn, asset_id=asset_id, asset_row={**existing_asset, **data}, changed_fields=changed_fields,
    )
    if external_id is not None and str(external_id).strip():
        OpenApiRepository(conn).upsert_mapping(
            tenant_id=client.tenant_id, resource_type="asset", source_code=client.source_code,
            external_id=str(external_id).strip(),
            resource_public_id=str(existing_asset.get("public_id_text") or existing_asset["public_id"]),
            source_updated_at=source_updated_at,
        )
    return _build_write_result(conn, client, asset_id, "update", 200, changes=changes, monitoring_synced=monitoring_synced)


def _check_policy_or_raise(fields: Iterable[str], client: OpenAPIClientContext, *, is_create: bool, message: str, locked: Iterable[str] | None = None) -> None:
    field_errors = evaluate_asset_field_write_policy(
        requested_fields=fields, writable_fields=client.writable_fields, manual_locked_fields=locked, is_create=is_create,
    )
    if field_errors:
        raise OpenAPIError(422, "FIELD_NOT_WRITABLE", message, details=field_errors)


def _check_other_identity_conflicts(db, data: Mapping[str, Any], exclude_asset_id: str) -> None:
    other_hits = _find_assets_by_identity(db, data, exclude_asset_id=exclude_asset_id)
    if other_hits:
        raise _err(409, "ASSET_IDENTITY_CONFLICT", f"Identity field '{other_hits[0][0]}' conflicts with another existing asset.", field_name=other_hits[0][0], detail_msg="Duplicate asset identity.")


def create_single_asset(
    client: OpenAPIClientContext, payload: Mapping[str, Any], *,
    external_id: str | None = None, source_updated_at: str | None = None,
    auto_create_tags: bool = False, conn=None,
) -> AssetWriteResult:
    """Create a single asset via ``POST /assets``."""
    _check_policy_or_raise(payload.keys(), client, is_create=True, message="One or more fields are not writable by this API client.")
    with _managed_conn(conn) as (db, owns_conn):
        data, raw_tags = _validate_and_prepare_fields(db, client, payload, is_create=True)
        match = match_asset_identity(db, client, external_id=external_id, identity_values=data)
        if match.status == "bound":
            raise OpenAPIError(409, "ASSET_IDENTITY_CONFLICT", "An asset with this external_id already exists; use POST /assets/upsert to update.")
        _raise_match_conflict_or_mapping(match, "Existing asset matched; confirm external mapping or use upsert after binding.")
        result = _insert_new_asset_in_tx(db, client, data=data, raw_tags=raw_tags, external_id=external_id, source_updated_at=source_updated_at, auto_create_tags=auto_create_tags)
        if owns_conn:
            db.commit()
        return result


def upsert_single_asset(
    client: OpenAPIClientContext, payload: Mapping[str, Any], *,
    external_id: str, on_conflict: str = "update", source_updated_at: str | None = None,
    auto_create_tags: bool = False, manual_locked_fields: Iterable[str] | None = None, conn=None,
) -> AssetWriteResult:
    """Upsert a single asset by ``external_id`` via ``POST /assets/upsert``."""
    clean_ext = str(external_id or "").strip()
    if not clean_ext:
        raise _err(422, "VALIDATION_ERROR", "external_id is required for upsert.", field_name="external_id", detail_code="REQUIRED", detail_msg="external_id is required.")
    if on_conflict not in ("update", "skip"):
        raise _err(422, "VALIDATION_ERROR", "on_conflict must be 'update' or 'skip'.", field_name="on_conflict", detail_code="INVALID_VALUE", detail_msg="Expected 'update' or 'skip'.")

    with _managed_conn(conn) as (db, owns_conn):
        existing_mapping = OpenApiRepository(db).get_mapping(tenant_id=client.tenant_id, resource_type="asset", source_code=client.source_code, external_id=clean_ext)
        if existing_mapping is None:
            _check_policy_or_raise(payload.keys(), client, is_create=True, message="One or more fields are not writable by this API client.")
            data, raw_tags = _validate_and_prepare_fields(db, client, payload, is_create=True)
            match = match_asset_identity(db, client, external_id=clean_ext, identity_values=data)
            _raise_match_conflict_or_mapping(match, "Existing asset matched without external mapping; confirm mapping before overwriting.")
            result = _insert_new_asset_in_tx(db, client, data=data, raw_tags=raw_tags, external_id=clean_ext, source_updated_at=source_updated_at, auto_create_tags=auto_create_tags)
            if owns_conn:
                db.commit()
            return result

        match = match_asset_identity(db, client, external_id=clean_ext, identity_values=payload)
        if match.status == "conflict" or match.bound_asset is None:
            raise _err(409, "ASSET_IDENTITY_CONFLICT", match.conflict_reason or "Bound asset conflicts with existing inventory.", field_name=match.matched_field, detail_msg=match.conflict_reason)

        bound_asset = match.bound_asset
        if on_conflict == "skip":
            return _build_write_result(db, client, str(bound_asset["id"]), "skip", 200)

        data, raw_tags = _validate_and_prepare_fields(db, client, payload, is_create=False, existing_asset=bound_asset)
        _check_other_identity_conflicts(db, data, str(bound_asset["id"]))

        mutating_fields: list[str] = []
        for raw_key in payload.keys():
            if raw_key in ASSET_READONLY_FIELDS or raw_key not in ASSET_MUTABLE_FIELDS or raw_key in ("tags", "tag_names"):
                mutating_fields.append(raw_key)
                continue
            db_col = _FIELD_DB_ALIAS.get(raw_key, raw_key)
            if db_col in data:
                old_val, new_val = bound_asset.get(db_col), data[db_col]
                norm_old = "" if (old_val is None and db_col not in _SQL_TRUE_NULL_COLUMNS) else old_val
                norm_new = "" if (new_val is None and db_col not in _SQL_TRUE_NULL_COLUMNS) else new_val
                if norm_old != norm_new:
                    mutating_fields.append(raw_key)

        if mutating_fields:
            _check_policy_or_raise(
                mutating_fields, client, is_create=False,
                message="One or more modified fields are not writable by this API client.",
                locked=_extract_manual_locked_fields(bound_asset, manual_locked_fields),
            )

        result = _apply_update_in_tx(
            db, client, existing_asset=bound_asset, data=data, raw_tags=raw_tags,
            auto_create_tags=auto_create_tags, external_id=clean_ext, source_updated_at=source_updated_at,
        )
        if owns_conn:
            db.commit()
        return result


def _parse_and_verify_if_match(if_match: str | None, current_etag: str) -> None:
    """Enforce strong ETag matching on ``PATCH /assets/{asset_id}`` (RFC 7232)."""
    raw = str(if_match or "").strip()
    if not raw:
        raise _err(412, "VERSION_CONFLICT", "Missing required If-Match header with strong ETag.", field_name="If-Match", detail_msg="Strong ETag in If-Match header is required.")
    if raw == "*" or raw.startswith(("W/", "w/")):
        raise _err(412, "VERSION_CONFLICT", "Weak or wildcard ETag is not permitted; provide the exact strong ETag.", field_name="If-Match", detail_msg="Strong ETag required.")
    if current_etag not in [part.strip() for part in raw.split(",") if part.strip()]:
        raise _err(412, "VERSION_CONFLICT", "If-Match ETag does not match current asset version.", field_name="If-Match", detail_msg="ETag mismatch; refresh asset and retry.")


def patch_single_asset(
    client: OpenAPIClientContext, *, asset_id: str, patch_body: Mapping[str, Any],
    if_match: str | None, auto_create_tags: bool = False,
    manual_locked_fields: Iterable[str] | None = None, conn=None,
) -> AssetWriteResult:
    """Apply RFC 7396 JSON Merge Patch to an existing asset with strong ETag enforcement."""
    if not isinstance(patch_body, Mapping):
        raise OpenAPIError(400, "BAD_REQUEST", "PATCH body must be a JSON object.")

    with _managed_conn(conn) as (db, owns_conn):
        row = db.execute(f"{_ASSET_WITH_SITE_SELECT}WHERE CAST(pa.public_id AS TEXT) = ? OR pa.id = ? LIMIT 1", (asset_id, asset_id)).fetchone()
        if not row:
            raise OpenAPIError(404, "ASSET_NOT_FOUND", "Asset not found or outside authorized scope.")
        existing = _row_to_dict(row)
        if not _is_asset_authorized(client, existing):
            raise OpenAPIError(404, "ASSET_NOT_FOUND", "Asset not found or outside authorized scope.")

        current_version = int(existing.get("version") or 1)
        current_etag = compute_strong_etag(str(existing.get("public_id_text") or existing["id"]), current_version, str(existing.get("updated_at") or ""))
        _parse_and_verify_if_match(if_match, current_etag)
        _check_policy_or_raise(
            patch_body.keys(), client, is_create=False,
            message="One or more fields in PATCH payload are unknown, read-only, locked, or not writable.",
            locked=_extract_manual_locked_fields(existing, manual_locked_fields),
        )

        semantic_errors: list[dict[str, str]] = []
        for fld, val in patch_body.items():
            if val is None and fld not in ASSET_NULLABLE_FIELDS:
                semantic_errors.append(_detail(fld, "FIELD_NOT_NULLABLE", f"Field '{fld}' cannot be cleared with null."))
            elif isinstance(val, str) and val.strip() == "" and str(existing.get(_FIELD_DB_ALIAS.get(fld, fld)) or "").strip():
                semantic_errors.append(_detail(fld, "BLANK_STRING_NOT_ALLOWED", f"Blank string cannot overwrite non-empty field '{fld}'; send explicit null for nullable fields."))
        if semantic_errors:
            raise OpenAPIError(422, "VALIDATION_ERROR", "PATCH payload violates RFC 7396 null/blank-string rules.", details=semantic_errors)

        data, raw_tags = _validate_and_prepare_fields(db, client, patch_body, is_create=False, existing_asset=existing)
        _check_other_identity_conflicts(db, data, str(existing["id"]))
        result = _apply_update_in_tx(
            db, client, existing_asset=existing, data=data, raw_tags=raw_tags,
            auto_create_tags=auto_create_tags, expected_version=current_version,
        )
        if owns_conn:
            db.commit()
        return result


__all__ = [
    "ASSET_IDENTITY_FIELDS", "ASSET_MUTABLE_FIELDS", "ASSET_NULLABLE_FIELDS",
    "ASSET_READONLY_FIELDS", "AssetWriteResult", "DEFAULT_PROTECTED_ASSET_FIELDS",
    "IdentityMatchResult", "create_single_asset", "evaluate_asset_field_write_policy",
    "match_asset_identity", "merge_source_scoped_tags", "patch_single_asset",
    "set_monitoring_sync_hook", "sync_linked_device_and_monitoring",
    "trigger_monitoring_target_sync", "upsert_single_asset",
]
