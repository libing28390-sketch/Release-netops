"""DCIM MapComplianceRegistry release gate and authoritative overview aggregation service."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from services import odf_service, rack_service
from services.audit_service import log_audit_event

logger = logging.getLogger(__name__)

MAP_REGISTRY_SETTING_KEY = "dcim_map_compliance_registry"
WORLD_GLOBE_MAP_ID = "world-globe"

VALID_REVIEW_STATUSES = frozenset({"pending", "approved", "exempt_recorded", "rejected"})
VALID_RELEASE_STATUSES = frozenset({"disabled", "enabled"})
MATERIAL_CHANGE_FIELDS = (
    "version",
    "source_url",
    "source_approval_number",
    "coordinate_system",
    "projection",
    "sha256",
)
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_MAP_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_ROOM_LOCATION_TYPES = frozenset(
    {"server_room", "telecom_closet", "workshop", "zone", "outdoor"}
)

DEFAULT_WORLD_GLOBE_ENTRY: dict[str, Any] = {
    "map_id": WORLD_GLOBE_MAP_ID,
    "version": "1.0.0",
    "source_url": None,
    "source_approval_number": None,
    "product_approval_number": None,
    "review_status": "pending",
    "review_basis_ref": None,
    "license_evidence_ref": None,
    "allowed_use_scopes": [],
    "coordinate_system": None,
    "projection": None,
    "sha256": None,
    "valid_until": None,
    "release_status": "disabled",
}


class DcimComplianceError(ValueError):
    """Structured domain error for MapComplianceRegistry operations."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 422,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


def _utc_now(now_utc: datetime | None = None) -> datetime:
    if now_utc is None:
        return datetime.now(timezone.utc)
    if now_utc.tzinfo is None:
        return now_utc.replace(tzinfo=timezone.utc)
    return now_utc.astimezone(timezone.utc)


def _utc_now_iso(now_utc: datetime | None = None) -> str:
    return _utc_now(now_utc).replace(microsecond=0).isoformat()


def _row_to_dict(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    if hasattr(row, "keys"):
        values = {k: row[k] for k in row.keys()}
    elif isinstance(row, dict):
        values = dict(row)
    else:
        return {}
    return {
        key: float(value) if isinstance(value, Decimal) else value
        for key, value in values.items()
    }


def _clean_optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _clean_string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if text and text not in seen:
            seen.add(text)
            cleaned.append(text)
    return cleaned


def _parse_valid_until_utc(raw: Any) -> tuple[datetime | None, bool]:
    """Parse ISO-8601 date or datetime into UTC. Returns (dt, is_valid)."""
    text = _clean_optional_str(raw)
    if text is None:
        return None, True
    candidate = text
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", candidate):
        candidate = f"{candidate}T23:59:59+00:00"
    elif candidate.endswith(("Z", "z")):
        candidate = f"{candidate[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None, False
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    else:
        parsed = parsed.astimezone(timezone.utc)
    return parsed, True


def normalize_registry_entry(map_id: str, raw: dict[str, Any] | None = None) -> dict[str, Any]:
    """Normalize a MapComplianceRegistry entry onto the canonical schema."""
    base = dict(DEFAULT_WORLD_GLOBE_ENTRY) if map_id == WORLD_GLOBE_MAP_ID else {
        "map_id": map_id,
        "version": "1.0.0",
        "source_url": None,
        "source_approval_number": None,
        "product_approval_number": None,
        "review_status": "pending",
        "review_basis_ref": None,
        "license_evidence_ref": None,
        "allowed_use_scopes": [],
        "coordinate_system": None,
        "projection": None,
        "sha256": None,
        "valid_until": None,
        "release_status": "disabled",
    }
    if isinstance(raw, dict):
        for key in (
            "version",
            "source_url",
            "source_approval_number",
            "product_approval_number",
            "review_basis_ref",
            "license_evidence_ref",
            "coordinate_system",
            "projection",
            "valid_until",
            "updated_at",
            "updated_by",
        ):
            if key in raw:
                base[key] = _clean_optional_str(raw.get(key))
        if "version" in base and not base["version"]:
            base["version"] = "1.0.0"
        if "sha256" in raw:
            sha = _clean_optional_str(raw.get("sha256"))
            base["sha256"] = sha.lower() if sha else None
        if "allowed_use_scopes" in raw:
            base["allowed_use_scopes"] = _clean_string_list(raw.get("allowed_use_scopes"))
        if "review_status" in raw:
            rs = str(raw.get("review_status") or "pending").strip().lower()
            base["review_status"] = rs if rs in VALID_REVIEW_STATUSES else "pending"
        if "release_status" in raw:
            rel = str(raw.get("release_status") or "disabled").strip().lower()
            base["release_status"] = rel if rel in VALID_RELEASE_STATUSES else "disabled"
    base["map_id"] = map_id
    return base


def evaluate_map_compliance_gate(
    entry: dict[str, Any] | None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Fail-closed server-side release gate for map/globe assets (DCIM-012).

    Returns ``{"allowed": bool, "blocked_reasons": list[str], "reason_code": str}``.
    """
    if not isinstance(entry, dict):
        return {
            "allowed": False,
            "blocked_reasons": ["REGISTRY_ENTRY_MISSING"],
            "reason_code": "REGISTRY_ENTRY_MISSING",
        }

    blocked: list[str] = []

    release_status = str(entry.get("release_status") or "disabled").strip().lower()
    if release_status != "enabled":
        blocked.append("RELEASE_DISABLED")

    review_status = str(entry.get("review_status") or "pending").strip().lower()
    if review_status not in ("approved", "exempt_recorded"):
        blocked.append("REVIEW_NOT_APPROVED")

    review_basis_ref = _clean_optional_str(entry.get("review_basis_ref"))
    product_approval = _clean_optional_str(entry.get("product_approval_number"))
    if review_status == "approved":
        if not review_basis_ref and not product_approval:
            blocked.append("MISSING_REVIEW_BASIS")
    else:
        if not review_basis_ref:
            blocked.append("MISSING_REVIEW_BASIS")

    license_evidence_ref = _clean_optional_str(entry.get("license_evidence_ref"))
    if not license_evidence_ref:
        blocked.append("MISSING_LICENSE_EVIDENCE")

    sha256 = _clean_optional_str(entry.get("sha256"))
    if not sha256 or not _SHA256_RE.fullmatch(sha256):
        blocked.append("INVALID_OR_MISSING_SHA256")

    scopes = _clean_string_list(entry.get("allowed_use_scopes"))
    if not scopes:
        blocked.append("MISSING_ALLOWED_USE_SCOPES")

    if not _clean_optional_str(entry.get("coordinate_system")):
        blocked.append("MISSING_COORDINATE_SYSTEM")

    if not _clean_optional_str(entry.get("projection")):
        blocked.append("MISSING_PROJECTION")

    valid_until_dt, valid_until_ok = _parse_valid_until_utc(entry.get("valid_until"))
    if not valid_until_ok:
        blocked.append("INVALID_VALID_UNTIL")
    elif valid_until_dt is not None and valid_until_dt <= _utc_now(now_utc):
        blocked.append("COMPLIANCE_EXPIRED")

    return {
        "allowed": len(blocked) == 0,
        "blocked_reasons": blocked,
        "reason_code": "OK" if not blocked else blocked[0],
    }


def verify_map_asset_integrity(
    expected_sha256: str | None,
    *,
    file_path: str | Path | None = None,
    content: bytes | None = None,
) -> dict[str, Any]:
    """Verify local map asset bytes or file SHA-256 against registered checksum."""
    expected = _clean_optional_str(expected_sha256)
    if not expected or not _SHA256_RE.fullmatch(expected):
        return {
            "valid": False,
            "expected_sha256": expected,
            "actual_sha256": None,
            "reason": "INVALID_EXPECTED_SHA256",
        }
    expected_norm = expected.lower()

    if content is not None:
        actual = hashlib.sha256(content).hexdigest().lower()
    elif file_path is not None:
        path = Path(file_path)
        if not path.is_file():
            return {
                "valid": False,
                "expected_sha256": expected_norm,
                "actual_sha256": None,
                "reason": "ASSET_FILE_MISSING",
            }
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
        actual = digest.hexdigest().lower()
    else:
        return {
            "valid": False,
            "expected_sha256": expected_norm,
            "actual_sha256": None,
            "reason": "NO_ASSET_CONTENT_PROVIDED",
        }

    matched = hmac.compare_digest(actual, expected_norm)
    return {
        "valid": matched,
        "expected_sha256": expected_norm,
        "actual_sha256": actual,
        "reason": "OK" if matched else "SHA256_MISMATCH",
    }


def format_approval_display(entry: dict[str, Any]) -> str | None:
    """Return factual approval display string strictly from persisted registry."""
    product_no = _clean_optional_str(entry.get("product_approval_number"))
    source_no = _clean_optional_str(entry.get("source_approval_number"))
    if product_no and source_no and product_no != source_no:
        return f"{product_no} (源底图: {source_no})"
    if product_no:
        return product_no
    if source_no:
        return source_no
    if str(entry.get("review_status") or "").strip().lower() == "exempt_recorded":
        return "已备案免审底图"
    return None


def sanitize_registry_entry(
    entry: dict[str, Any],
    *,
    include_internal_evidence: bool = False,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Build API representation; strip internal evidence refs for non-admin callers."""
    gate = evaluate_map_compliance_gate(entry, now_utc=now_utc)
    payload: dict[str, Any] = {
        "map_id": entry["map_id"],
        "version": entry.get("version") or "1.0.0",
        "source_approval_number": entry.get("source_approval_number"),
        "product_approval_number": entry.get("product_approval_number"),
        "approval_display": format_approval_display(entry),
        "review_status": entry.get("review_status") or "pending",
        "allowed_use_scopes": list(entry.get("allowed_use_scopes") or []),
        "coordinate_system": entry.get("coordinate_system"),
        "projection": entry.get("projection"),
        "valid_until": entry.get("valid_until"),
        "release_status": entry.get("release_status") or "disabled",
        "gate": gate,
        "updated_at": entry.get("updated_at"),
    }
    if include_internal_evidence:
        payload["source_url"] = entry.get("source_url")
        payload["review_basis_ref"] = entry.get("review_basis_ref")
        payload["license_evidence_ref"] = entry.get("license_evidence_ref")
        payload["sha256"] = entry.get("sha256")
        payload["updated_by"] = entry.get("updated_by")
    return payload


def _load_registry_map(conn) -> dict[str, dict[str, Any]]:
    row = conn.execute(
        "SELECT value FROM system_settings WHERE key = ?",
        (MAP_REGISTRY_SETTING_KEY,),
    ).fetchone()
    raw_map: dict[str, Any] = {}
    if row:
        raw_val = row["value"] if hasattr(row, "keys") else row[0]
        try:
            parsed = json.loads(raw_val or "{}")
            if isinstance(parsed, dict):
                raw_map = parsed
        except (TypeError, ValueError, json.JSONDecodeError):
            logger.warning("[DCIM] Corrupt map compliance registry JSON; failing closed to defaults")
            raw_map = {}

    registry: dict[str, dict[str, Any]] = {}
    for map_id, raw_entry in raw_map.items():
        clean_id = str(map_id or "").strip().lower()
        if clean_id and _MAP_ID_RE.fullmatch(clean_id):
            registry[clean_id] = normalize_registry_entry(clean_id, raw_entry if isinstance(raw_entry, dict) else {})

    if WORLD_GLOBE_MAP_ID not in registry:
        registry[WORLD_GLOBE_MAP_ID] = normalize_registry_entry(WORLD_GLOBE_MAP_ID, DEFAULT_WORLD_GLOBE_ENTRY)
    return registry


def _save_registry_map(conn, registry: dict[str, dict[str, Any]], *, now_iso: str) -> None:
    serialized = json.dumps(registry, ensure_ascii=False, sort_keys=True)
    conn.execute(
        """INSERT INTO system_settings (key, value, updated_at)
           VALUES (?, ?, ?)
           ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value,
                                           updated_at = EXCLUDED.updated_at""",
        (MAP_REGISTRY_SETTING_KEY, serialized, now_iso),
    )


def list_map_registry(
    conn,
    *,
    include_internal_evidence: bool = False,
    now_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    registry = _load_registry_map(conn)
    return [
        sanitize_registry_entry(
            registry[map_id],
            include_internal_evidence=include_internal_evidence,
            now_utc=now_utc,
        )
        for map_id in sorted(registry.keys())
    ]


def get_map_registry_entry(conn, map_id: str) -> dict[str, Any]:
    clean_id = str(map_id or "").strip().lower()
    if not clean_id or not _MAP_ID_RE.fullmatch(clean_id):
        raise DcimComplianceError(
            "INVALID_MAP_ID",
            f"Invalid map_id: {map_id}",
            status_code=422,
        )
    registry = _load_registry_map(conn)
    if clean_id not in registry:
        raise DcimComplianceError(
            "MAP_NOT_FOUND",
            f"Map compliance entry not found: {clean_id}",
            status_code=404,
        )
    return registry[clean_id]


def get_globe_status(conn, *, now_utc: datetime | None = None) -> dict[str, Any]:
    entry = get_map_registry_entry(conn, WORLD_GLOBE_MAP_ID)
    gate = evaluate_map_compliance_gate(entry, now_utc=now_utc)
    return {
        "enabled": bool(gate["allowed"]),
        "reason_code": gate["reason_code"],
        "blocked_reasons": gate["blocked_reasons"],
        "map_id": entry["map_id"],
        "version": entry.get("version") or "1.0.0",
        "approval_display": format_approval_display(entry),
        "coordinate_system": entry.get("coordinate_system"),
        "projection": entry.get("projection"),
    }


def get_globe_asset(
    conn,
    *,
    now_utc: datetime | None = None,
    asset_file_path: str | Path | None = None,
    asset_content: bytes | None = None,
) -> dict[str, Any]:
    entry = get_map_registry_entry(conn, WORLD_GLOBE_MAP_ID)
    gate = evaluate_map_compliance_gate(entry, now_utc=now_utc)
    if not gate["allowed"]:
        raise DcimComplianceError(
            "GLOBE_COMPLIANCE_BLOCKED",
            "3D Globe asset is blocked by MapComplianceRegistry release gate",
            status_code=403,
            details={
                "map_id": entry["map_id"],
                "reason_code": gate["reason_code"],
                "blocked_reasons": gate["blocked_reasons"],
            },
        )

    if asset_content is not None or asset_file_path is not None:
        integrity = verify_map_asset_integrity(
            entry.get("sha256"),
            file_path=asset_file_path,
            content=asset_content,
        )
        if not integrity["valid"]:
            raise DcimComplianceError(
                "GLOBE_COMPLIANCE_BLOCKED",
                "3D Globe asset failed SHA-256 integrity verification",
                status_code=403,
                details={
                    "map_id": entry["map_id"],
                    "reason_code": integrity["reason"],
                    "blocked_reasons": [integrity["reason"]],
                },
            )

    return {
        "map_id": entry["map_id"],
        "version": entry.get("version") or "1.0.0",
        "approval_display": format_approval_display(entry),
        "coordinate_system": entry.get("coordinate_system"),
        "projection": entry.get("projection"),
        "sha256": entry.get("sha256"),
        "allowed_use_scopes": list(entry.get("allowed_use_scopes") or []),
        "valid_until": entry.get("valid_until"),
        "verified": True,
    }


def update_map_registry_entry(
    conn,
    map_id: str,
    updates: dict[str, Any],
    *,
    actor: dict[str, Any] | None = None,
    source_ip: str | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Validate, persist, and audit-log an admin update to MapComplianceRegistry.

    Enforces:
    - T56: Changing version/projection/source/coordinate_system/sha256 on a previously
      approved/exempt/enabled map automatically resets review_status='pending' and
      release_status='disabled'.
    - DCIM-012: Refuses setting release_status='enabled' unless every compliance gate
      requirement passes (HTTP 422), keeping release_status='disabled' persisted.
    """
    clean_id = str(map_id or "").strip().lower()
    if not clean_id or not _MAP_ID_RE.fullmatch(clean_id):
        raise DcimComplianceError(
            "INVALID_MAP_ID",
            f"Invalid map_id: {map_id}",
            status_code=422,
        )

    registry = _load_registry_map(conn)
    existing = registry.get(clean_id)
    before_snapshot = dict(existing) if existing else normalize_registry_entry(clean_id)

    if "review_status" in updates and updates["review_status"] is not None:
        rs = str(updates["review_status"]).strip().lower()
        if rs not in VALID_REVIEW_STATUSES:
            raise DcimComplianceError(
                "INVALID_REVIEW_STATUS",
                f"review_status must be one of {sorted(VALID_REVIEW_STATUSES)}",
                status_code=422,
            )

    if "release_status" in updates and updates["release_status"] is not None:
        rel = str(updates["release_status"]).strip().lower()
        if rel not in VALID_RELEASE_STATUSES:
            raise DcimComplianceError(
                "INVALID_RELEASE_STATUS",
                f"release_status must be one of {sorted(VALID_RELEASE_STATUSES)}",
                status_code=422,
            )

    if "valid_until" in updates and updates["valid_until"] is not None:
        _, valid_ok = _parse_valid_until_utc(updates["valid_until"])
        if not valid_ok:
            raise DcimComplianceError(
                "INVALID_VALID_UNTIL",
                "valid_until must be a valid ISO-8601 date or timestamp",
                status_code=422,
            )

    if "sha256" in updates and updates["sha256"] is not None:
        sha_candidate = _clean_optional_str(updates["sha256"])
        if sha_candidate is not None and not _SHA256_RE.fullmatch(sha_candidate):
            raise DcimComplianceError(
                "INVALID_SHA256",
                "sha256 must be a 64-character hexadecimal string",
                status_code=422,
            )

    merged_raw = dict(before_snapshot)
    for key, val in updates.items():
        if key == "map_id":
            continue
        merged_raw[key] = val

    candidate = normalize_registry_entry(clean_id, merged_raw)

    # T56: Detect material change on an already reviewed/enabled entry -> force re-review & disable
    was_reviewed_or_enabled = (
        before_snapshot.get("review_status") in ("approved", "exempt_recorded")
        or before_snapshot.get("release_status") == "enabled"
    )
    changed_material_fields = [
        field
        for field in MATERIAL_CHANGE_FIELDS
        if candidate.get(field) != before_snapshot.get(field)
    ]
    review_reset = False
    if was_reviewed_or_enabled and changed_material_fields:
        candidate["review_status"] = "pending"
        candidate["release_status"] = "disabled"
        review_reset = True

    # DCIM-012: Refuse enabling unless ALL compliance conditions pass
    if candidate.get("release_status") == "enabled":
        gate = evaluate_map_compliance_gate(candidate, now_utc=now_utc)
        if not gate["allowed"]:
            raise DcimComplianceError(
                "MAP_COMPLIANCE_GATE_BLOCKED",
                "Cannot enable map release until all compliance evidence is complete and valid",
                status_code=422,
                details={
                    "map_id": clean_id,
                    "reason_code": gate["reason_code"],
                    "blocked_reasons": gate["blocked_reasons"],
                },
            )

    now_iso = _utc_now_iso(now_utc)
    actor_username = str((actor or {}).get("username") or "system").strip()
    actor_id = str((actor or {}).get("id") or (actor or {}).get("user_id") or "").strip() or None
    actor_role = str((actor or {}).get("role") or "Administrator").strip()

    candidate["updated_at"] = now_iso
    candidate["updated_by"] = actor_username
    registry[clean_id] = candidate
    _save_registry_map(conn, registry, now_iso=now_iso)

    try:
        log_audit_event(
            event_type="dcim.map_registry.review_reset" if review_reset else "dcim.map_registry.updated",
            category="compliance",
            severity="warning" if review_reset else "info",
            status="closed",
            summary=(
                f"Map registry {clean_id} review reset to pending/disabled after material change "
                f"({', '.join(changed_material_fields)})"
                if review_reset
                else f"Map registry {clean_id} updated (review={candidate['review_status']}, release={candidate['release_status']})"
            ),
            actor_id=actor_id,
            actor_username=actor_username,
            actor_role=actor_role,
            source_ip=source_ip,
            target_type="dcim_map_registry",
            target_id=clean_id,
            target_name=clean_id,
            before=before_snapshot,
            after=candidate,
            details={
                "review_reset": review_reset,
                "changed_material_fields": changed_material_fields,
            },
            conn=conn,
        )
    except Exception:
        logger.warning("[DCIM] Failed to write map registry audit event", exc_info=True)

    conn.commit()
    result = sanitize_registry_entry(
        candidate,
        include_internal_evidence=True,
        now_utc=now_utc,
    )
    result["review_reset"] = review_reset
    result["changed_material_fields"] = changed_material_fields
    return result


# ═══════════════════════════════════════════════════════════════════════════════
# Authoritative DCIM Overview Aggregation (DCIM-003, DCIM-007)
# ═══════════════════════════════════════════════════════════════════════════════


def _build_site_scope_clauses(
    *,
    site_col: str,
    tenant_col: str,
    requested_site_id: str = "",
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
) -> tuple[list[str], list[Any], bool]:
    """Return (clauses, params, empty_short_circuit)."""
    clauses: list[str] = []
    params: list[Any] = []
    if requested_site_id:
        clauses.append(f"{site_col} = ?")
        params.append(requested_site_id)
    if tenant_id is not None:
        clauses.append(f"COALESCE({tenant_col}, 'tenant-default') = ?")
        params.append(tenant_id)
    if allowed_site_ids is not None:
        if not allowed_site_ids:
            return ["1 = 0"], [], True
        placeholders = ",".join("?" for _ in allowed_site_ids)
        clauses.append(f"{site_col} IN ({placeholders})")
        params.extend(allowed_site_ids)
    return clauses, params, False


def get_dcim_overview_summary(
    conn,
    *,
    site_id: str = "",
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Compute authoritative PostgreSQL-aggregated DCIM overview metrics."""
    observed_at = _utc_now_iso(now_utc)
    requested_site_id = str(site_id or "").strip()

    # Empty scope short-circuit (restricted user with 0 allowed sites)
    if allowed_site_ids is not None and len(allowed_site_ids) == 0:
        return {
            "scope": {"site_id": requested_site_id or None},
            "counts": {
                "sites": 0,
                "buildings": 0,
                "floors": 0,
                "rooms": 0,
                "racks": 0,
                "located_racks": 0,
                "unlocated_racks": 0,
                "mounted_devices": 0,
            },
            "logical_mounted_devices": 0,
            "u_capacity": {
                "used_u": 0,
                "total_u": 0,
                "free_u": 0,
                "utilization_pct": None,
            },
            "odf": {
                "frames": 0,
                "trays": 0,
                "total_ports": 0,
                "occupied_ports": 0,
                "faulty_ports": 0,
                "occupancy_pct": None,
            },
            "power": {
                "rated_watts": 0,
                "measured_watts": None,
                "capacity_watts": 0,
                "rated_source": "cmdb_calc",
                "measured_source": "no_data",
                "observed_at": observed_at,
            },
            "action_items": {
                "unlocated_racks": [],
                "faulty_odf_ports": [],
            },
            "site_breakdown": [],
        }

    # 1. Scoped Sites
    site_clauses, site_params, _ = _build_site_scope_clauses(
        site_col="s.id",
        tenant_col="s.tenant_id",
        requested_site_id=requested_site_id,
        tenant_id=tenant_id,
        allowed_site_ids=allowed_site_ids,
    )
    site_where = f" WHERE {' AND '.join(site_clauses)}" if site_clauses else ""
    site_rows = conn.execute(
        f"""SELECT s.id, s.site_code, s.site_name, s.country, s.state_province,
                   s.city, s.address, s.status, s.tenant_id
              FROM sites s
              {site_where}
             ORDER BY COALESCE(s.site_code, ''), s.site_name, s.id""",
        tuple(site_params),
    ).fetchall()
    sites_by_id: dict[str, dict[str, Any]] = {}
    site_order: list[str] = []
    for raw in site_rows:
        item = _row_to_dict(raw)
        sid = str(item.get("id") or "").strip()
        if sid and sid not in sites_by_id:
            sites_by_id[sid] = item
            site_order.append(sid)

    # 2. Scoped Locations (buildings, floors, rooms)
    loc_clauses, loc_params, _ = _build_site_scope_clauses(
        site_col="l.site_id",
        tenant_col="s.tenant_id",
        requested_site_id=requested_site_id,
        tenant_id=tenant_id,
        allowed_site_ids=allowed_site_ids,
    )
    loc_where = f" WHERE {' AND '.join(loc_clauses)}" if loc_clauses else ""
    loc_rows = conn.execute(
        f"""SELECT l.site_id, LOWER(COALESCE(l.location_type, '')) AS location_type,
                   COUNT(DISTINCT l.id) AS loc_count
              FROM locations l
              JOIN sites s ON s.id = l.site_id
              {loc_where}
             GROUP BY l.site_id, LOWER(COALESCE(l.location_type, ''))""",
        tuple(loc_params),
    ).fetchall()

    buildings_count = 0
    floors_count = 0
    rooms_count = 0
    site_loc_counts: dict[str, dict[str, int]] = {}
    for raw in loc_rows:
        item = _row_to_dict(raw)
        sid = str(item.get("site_id") or "").strip()
        ltype = str(item.get("location_type") or "").strip().lower()
        cnt = max(0, int(item.get("loc_count") or 0))
        bucket = site_loc_counts.setdefault(sid, {"buildings": 0, "floors": 0, "rooms": 0})
        if ltype == "building":
            buildings_count += cnt
            bucket["buildings"] += cnt
        elif ltype == "floor":
            floors_count += cnt
            bucket["floors"] += cnt
        elif ltype in _ROOM_LOCATION_TYPES:
            rooms_count += cnt
            bucket["rooms"] += cnt

    # 3. Scoped Racks + Spatial Placement Check + Mounted Devices + U Capacity + Rated Power
    rack_clauses, rack_params, _ = _build_site_scope_clauses(
        site_col="r.site_id",
        tenant_col="s.tenant_id",
        requested_site_id=requested_site_id,
        tenant_id=tenant_id,
        allowed_site_ids=allowed_site_ids,
    )
    rack_where = f" WHERE {' AND '.join(rack_clauses)}" if rack_clauses else ""
    rack_rows = conn.execute(
        f"""SELECT r.id, r.name, r.rack_name, r.rack_code, r.site_id,
                   r.location_id, r.room, r.total_u,
                   r.power_capacity_watts, r.power_capacity_w,
                   COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), r.site_id, '') AS site_name
              FROM racks r
              LEFT JOIN sites s ON s.id = r.site_id
              {rack_where}
             ORDER BY COALESCE(s.site_name, ''), COALESCE(r.name, r.rack_name, ''), r.id""",
        tuple(rack_params),
    ).fetchall()

    racks_by_id: dict[str, dict[str, Any]] = {}
    rack_order: list[str] = []
    for raw in rack_rows:
        item = _row_to_dict(raw)
        rid = str(item.get("id") or "").strip()
        if rid and rid not in racks_by_id:
            racks_by_id[rid] = item
            rack_order.append(rid)

    located_rack_ids: set[str] = set()
    devices_by_rack: dict[str, list[dict[str, Any]]] = {}
    mounted_device_ids: set[str] = set()

    if rack_order:
        ph = ",".join("?" for _ in rack_order)
        located_rows = conn.execute(
            f"""SELECT DISTINCT sli.rack_id
                  FROM spatial_layout_items sli
                 WHERE sli.item_type = 'rack'
                   AND sli.is_authoritative = 1
                   AND sli.rack_id IN ({ph})""",
            tuple(rack_order),
        ).fetchall()
        for raw in located_rows:
            rid = str(_row_to_dict(raw).get("rack_id") or "").strip()
            if rid:
                located_rack_ids.add(rid)

        dev_rows = conn.execute(
            f"""SELECT rd.id, rd.rack_id, rd.asset_id, rd.stack_member_id,
                       rd.start_u, rd.position, rd.mount_kind,
                       rd.height_u, rd.location_note,
                       dt.u_height, dt.power_watts
                  FROM rack_devices rd
                  LEFT JOIN device_types dt ON dt.id = rd.device_type_id
                 WHERE rd.rack_id IN ({ph})""",
            tuple(rack_order),
        ).fetchall()
        for raw in dev_rows:
            dev = _row_to_dict(raw)
            did = str(dev.get("id") or "").strip()
            rid = str(dev.get("rack_id") or "").strip()
            if did and did not in mounted_device_ids:
                mounted_device_ids.add(did)
                devices_by_rack.setdefault(rid, []).append(dev)

    total_u = 0
    used_u = 0
    rated_watts = 0
    capacity_watts = 0
    unlocated_rack_items: list[dict[str, Any]] = []
    site_rack_stats: dict[str, dict[str, int]] = {}
    logical_mounted_keys: set[str] = set()
    site_logical_mounted_keys: dict[str, set[str]] = {}

    for rid in rack_order:
        rack = racks_by_id[rid]
        sid = str(rack.get("site_id") or "").strip()
        sb = site_rack_stats.setdefault(
            sid,
            {
                "racks": 0,
                "located_racks": 0,
                "unlocated_racks": 0,
                "mounted_devices": 0,
                "logical_mounted_devices": 0,
                "total_u": 0,
                "used_u": 0,
                "rated_watts": 0,
                "capacity_watts": 0,
            },
        )
        site_logical_set = site_logical_mounted_keys.setdefault(sid, set())
        rack_total_u = max(0, int(rack.get("total_u") or 0))
        rack_cap_w = max(0, int(rack.get("power_capacity_watts") or rack.get("power_capacity_w") or 0))
        is_located = rid in located_rack_ids

        sb["racks"] += 1
        if is_located:
            sb["located_racks"] += 1
        else:
            sb["unlocated_racks"] += 1
            if len(unlocated_rack_items) < 20:
                loc_id = _clean_optional_str(rack.get("location_id"))
                unlocated_rack_items.append(
                    {
                        "id": rid,
                        "name": str(rack.get("name") or rack.get("rack_name") or rid),
                        "rack_code": str(rack.get("rack_code") or ""),
                        "site_id": sid,
                        "site_name": str(rack.get("site_name") or sid),
                        "location_id": loc_id,
                        "room": str(rack.get("room") or ""),
                    }
                )

        rack_devs = devices_by_rack.get(rid, [])
        occupied_slots: set[int] = set()
        rack_rated_w = 0
        for dev in rack_devs:
            front, rear, _mount_kind, _valid = rack_service._placement_occupancy(dev, rack_total_u)
            occupied_slots |= front | rear
            raw_power = dev.get("power_watts")
            if raw_power not in (None, ""):
                rack_rated_w += max(0, int(raw_power))
            dev_asset_id = str(dev.get("asset_id") or "").strip()
            logical_key = f"asset:{dev_asset_id}" if dev_asset_id else f"placement:{dev.get('id')}"
            logical_mounted_keys.add(logical_key)
            site_logical_set.add(logical_key)

        rack_used_u = len(occupied_slots)
        total_u += rack_total_u
        used_u += rack_used_u
        rated_watts += rack_rated_w
        capacity_watts += rack_cap_w

        sb["mounted_devices"] += len(rack_devs)
        sb["logical_mounted_devices"] = len(site_logical_set)
        sb["total_u"] += rack_total_u
        sb["used_u"] += rack_used_u
        sb["rated_watts"] += rack_rated_w
        sb["capacity_watts"] += rack_cap_w

    total_racks = len(rack_order)
    located_racks = len(located_rack_ids)
    unlocated_racks = max(0, total_racks - located_racks)
    free_u = max(0, total_u - used_u)
    u_utilization_pct = round((used_u / total_u) * 100, 1) if total_u > 0 else None

    # 4. Scoped ODF (unique installed channel semantics matching odf_service)
    odf_service.ensure_odf_tables(conn)
    odf_frames = odf_service.list_odf_frames(
        conn,
        site_id=requested_site_id,
        tenant_id=tenant_id,
        allowed_site_ids=allowed_site_ids,
    )
    odf_frame_count = len(odf_frames)
    odf_tray_count = sum(len(f.get("trays") or []) for f in odf_frames)
    odf_total_ports = sum(int(f.get("installed_cores") or 0) for f in odf_frames)
    odf_occupied_ports = sum(int(f.get("occupied_cores") or 0) for f in odf_frames)
    odf_faulty_ports = sum(int(f.get("fault_cores") or 0) for f in odf_frames)
    odf_occupancy_pct = (
        round((odf_occupied_ports / odf_total_ports) * 100, 1)
        if odf_total_ports > 0
        else None
    )

    site_odf_stats: dict[str, dict[str, int]] = {}
    frame_lookup: dict[str, dict[str, Any]] = {}
    for frame in odf_frames:
        fid = str(frame.get("id") or "").strip()
        sid = str(frame.get("site_id") or "").strip()
        frame_lookup[fid] = frame
        ob = site_odf_stats.setdefault(
            sid,
            {"frames": 0, "total_ports": 0, "occupied_ports": 0, "faulty_ports": 0},
        )
        ob["frames"] += 1
        ob["total_ports"] += int(frame.get("installed_cores") or 0)
        ob["occupied_ports"] += int(frame.get("occupied_cores") or 0)
        ob["faulty_ports"] += int(frame.get("fault_cores") or 0)

    faulty_odf_items: list[dict[str, Any]] = []
    if frame_lookup:
        fids = sorted(frame_lookup.keys())
        fph = ",".join("?" for _ in fids)
        fault_rows = conn.execute(
            f"""SELECT p.frame_id, p.tray_no, p.port_no, p.port_code, p.status,
                       p.fault_flag, p.fault_reason,
                       f.name AS frame_name, f.site_id,
                       t.port_count AS tray_port_count,
                       COALESCE(NULLIF(s.site_name, ''), NULLIF(s.site_code, ''), f.site_id, '') AS site_name
                  FROM odf_ports p
                  JOIN odf_frames f ON f.id = p.frame_id
                  JOIN odf_trays t ON t.id = p.tray_id
                  LEFT JOIN sites s ON s.id = f.site_id
                 WHERE p.frame_id IN ({fph})
                   AND (p.fault_flag = 1 OR LOWER(COALESCE(p.status, '')) = 'fault')
                 ORDER BY f.name, p.tray_no, p.port_no
                 LIMIT 60""",
            tuple(fids),
        ).fetchall()
        seen_fault_ports: set[tuple[str, int, int]] = set()
        for raw in fault_rows:
            fp = _row_to_dict(raw)
            fid = str(fp.get("frame_id") or "").strip()
            tno = int(fp.get("tray_no") or 0)
            pno = int(fp.get("port_no") or 0)
            tlimit = max(0, int(fp.get("tray_port_count") or 0))
            if pno < 1 or pno > tlimit:
                continue
            pkey = (fid, tno, pno)
            if pkey in seen_fault_ports:
                continue
            seen_fault_ports.add(pkey)
            faulty_odf_items.append(
                {
                    "frame_id": fid,
                    "frame_name": str(fp.get("frame_name") or fid),
                    "tray_no": tno,
                    "port_no": pno,
                    "port_code": str(fp.get("port_code") or f"A{tno:02d}-{pno:02d}"),
                    "site_id": str(fp.get("site_id") or ""),
                    "site_name": str(fp.get("site_name") or ""),
                    "fault_reason": str(fp.get("fault_reason") or ""),
                }
            )
            if len(faulty_odf_items) >= 20:
                break

    # 5. Per-site breakdown
    site_breakdown: list[dict[str, Any]] = []
    for sid in site_order:
        s = sites_by_id[sid]
        lc = site_loc_counts.get(sid, {"buildings": 0, "floors": 0, "rooms": 0})
        rc = site_rack_stats.get(
            sid,
            {
                "racks": 0,
                "located_racks": 0,
                "unlocated_racks": 0,
                "mounted_devices": 0,
                "total_u": 0,
                "used_u": 0,
                "rated_watts": 0,
                "capacity_watts": 0,
            },
        )
        oc = site_odf_stats.get(
            sid,
            {"frames": 0, "total_ports": 0, "occupied_ports": 0, "faulty_ports": 0},
        )
        s_total_u = rc["total_u"]
        s_used_u = rc["used_u"]
        site_breakdown.append(
            {
                "site_id": sid,
                "site_code": str(s.get("site_code") or ""),
                "site_name": str(s.get("site_name") or s.get("site_code") or sid),
                "country": str(s.get("country") or ""),
                "state_province": str(s.get("state_province") or ""),
                "city": str(s.get("city") or ""),
                "address": str(s.get("address") or ""),
                "buildings": lc["buildings"],
                "floors": lc["floors"],
                "rooms": lc["rooms"],
                "racks": rc["racks"],
                "located_racks": rc["located_racks"],
                "unlocated_racks": rc["unlocated_racks"],
                "mounted_devices": rc["mounted_devices"],
                "logical_mounted_devices": rc.get("logical_mounted_devices", 0),
                "used_u": s_used_u,
                "total_u": s_total_u,
                "free_u": max(0, s_total_u - s_used_u),
                "u_utilization_pct": round((s_used_u / s_total_u) * 100, 1) if s_total_u > 0 else None,
                "odf_frames": oc["frames"],
                "odf_total_ports": oc["total_ports"],
                "odf_occupied_ports": oc["occupied_ports"],
                "odf_faulty_ports": oc["faulty_ports"],
                "rated_watts": rc["rated_watts"],
                "capacity_watts": rc["capacity_watts"],
            }
        )

    return {
        "scope": {"site_id": requested_site_id or None},
        "counts": {
            "sites": len(site_order),
            "buildings": buildings_count,
            "floors": floors_count,
            "rooms": rooms_count,
            "racks": total_racks,
            "located_racks": located_racks,
            "unlocated_racks": unlocated_racks,
            "mounted_devices": len(mounted_device_ids),
        },
        "logical_mounted_devices": len(logical_mounted_keys),
        "u_capacity": {
            "used_u": used_u,
            "total_u": total_u,
            "free_u": free_u,
            "utilization_pct": u_utilization_pct,
        },
        "odf": {
            "frames": odf_frame_count,
            "trays": odf_tray_count,
            "total_ports": odf_total_ports,
            "occupied_ports": odf_occupied_ports,
            "faulty_ports": odf_faulty_ports,
            "occupancy_pct": odf_occupancy_pct,
        },
        "power": {
            "rated_watts": rated_watts,
            "measured_watts": None,
            "capacity_watts": capacity_watts,
            "rated_source": "cmdb_calc",
            "measured_source": "no_data",
            "observed_at": observed_at,
        },
        "action_items": {
            "unlocated_racks": unlocated_rack_items,
            "faulty_odf_ports": faulty_odf_items,
        },
        "site_breakdown": site_breakdown,
    }
