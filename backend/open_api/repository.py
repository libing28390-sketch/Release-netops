"""Repository protocol and database adapter for Nexora Open Platform v1."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable
import uuid

from .schemas import redact_sensitive_data

logger = logging.getLogger(__name__)

ASSET_FILTER_FIELDS: dict[str, tuple[str, bool]] = {
    "hostname": ("pa.hostname", False),
    "management_ip": ("pa.management_ip", False),
    "business_ip": ("pa.business_ip", False),
    "asset_tag": ("pa.asset_tag", False),
    "serial_number": ("pa.serial_number", False),
    "vendor": ("pa.vendor", True),
    "model": ("pa.model", False),
    "platform": ("pa.platform", True),
    "asset_type": ("pa.asset_type", True),
    "status": ("pa.status", True),
    "lifecycle_status": ("pa.lifecycle_status", True),
    "department": ("pa.department", False),
    "site_id": ("pa.site_id", True),
    "rack_id": ("pa.rack_id", True),
    "device_role": ("pa.device_role", False),
}
ASSET_KEYWORD_COLS: tuple[str, ...] = (
    "pa.hostname", "pa.management_ip", "pa.asset_tag", "pa.serial_number",
    "pa.vendor", "pa.model", "pa.department",
)

SITE_FILTER_FIELDS: dict[str, tuple[str, bool]] = {
    "site_code": ("s.site_code", False),
    "site_name": ("s.site_name", False),
    "city": ("s.city", False),
    "status": ("s.status", True),
}
SITE_KEYWORD_COLS: tuple[str, ...] = ("s.site_code", "s.site_name", "s.city")

RACK_FILTER_FIELDS: dict[str, tuple[str, bool]] = {
    "rack_code": ("r.rack_code", False),
    "rack_name": ("r.rack_name", False),
    "floor": ("r.floor", False),
    "room": ("r.room", False),
    "status": ("r.status", True),
}
RACK_KEYWORD_COLS: tuple[str, ...] = ("r.rack_code", "r.rack_name", "r.room", "r.floor")

TAG_FILTER_FIELDS: dict[str, tuple[str, bool]] = {
    "category": ("category", True),
    "code": ("code", False),
    "label": ("label", False),
    "label_zh": ("label_zh", False),
}
TAG_KEYWORD_COLS: tuple[str, ...] = ("code", "label", "label_zh", "category")

CREDENTIAL_FILTER_FIELDS: dict[str, tuple[str, bool]] = {
    "name": ("credential_name", False),
    "protocol": ("credential_type", True),
    "account_role": ("account_role", True),
}
CREDENTIAL_KEYWORD_COLS: tuple[str, ...] = ("credential_name", "credential_type", "account_role")


def parse_filter_terms(
    filter_expr: str | None,
    allowed_fields: Mapping[str, tuple[str, bool]],
) -> list[tuple[str | None, str]]:
    """Parse ``filter`` query into [(field_or_None, value), ...].

    Supports keyword search (``sw01``) and comma-separated ``field:value`` / ``field=value`` pairs
    (e.g. ``vendor:huawei,status:active``). Raises ValueError on unknown field names.
    """
    if not filter_expr or not filter_expr.strip():
        return []
    terms: list[tuple[str | None, str]] = []
    for raw_part in filter_expr.split(","):
        part = raw_part.strip()
        if not part:
            continue
        sep_idx = -1
        for sep in (":", "="):
            idx = part.find(sep)
            if idx > 0 and (sep_idx == -1 or idx < sep_idx):
                sep_idx = idx
        if sep_idx > 0:
            key = part[:sep_idx].strip().lower()
            val = part[sep_idx + 1:].strip()
            # Avoid mis-parsing IPv6 literals like 2001:db8::1 as field:value
            if key in allowed_fields:
                if val:
                    terms.append((key, val))
                continue
            if all(ch.isalnum() or ch == "_" for ch in key) and not key.isdigit() and ":" not in val:
                allowed_list = ", ".join(sorted(allowed_fields.keys()))
                raise ValueError(f"Unsupported filter field '{key}'. Allowed fields: {allowed_list}")
        terms.append((None, part))
    return terms


def _build_filter_sql(
    filter_expr: str | None,
    allowed_fields: Mapping[str, tuple[str, bool]],
    keyword_cols: Sequence[str],
) -> tuple[list[str], list[Any]]:
    terms = parse_filter_terms(filter_expr, allowed_fields)
    clauses: list[str] = []
    params: list[Any] = []
    for field, val in terms:
        val_lower = val.lower()
        if field is not None:
            col, exact = allowed_fields[field]
            if exact:
                clauses.append(f"LOWER(COALESCE(CAST({col} AS TEXT), '')) = ?")
                params.append(val_lower)
            else:
                clauses.append(f"LOWER(COALESCE(CAST({col} AS TEXT), '')) LIKE ?")
                params.append(f"%{val_lower}%")
        else:
            or_parts = [f"LOWER(COALESCE(CAST({col} AS TEXT), '')) LIKE ?" for col in keyword_cols]
            clauses.append(f"({' OR '.join(or_parts)})")
            params.extend([f"%{val_lower}%"] * len(keyword_cols))
    return clauses, params

STANDARD_ASSET_TYPES: tuple[dict[str, str], ...] = (
    {"code": "network_device", "name": "Network Device", "description": "Switch, router, firewall, wireless controller, load balancer"},
    {"code": "server", "name": "Server", "description": "Physical or virtualization host server"},
    {"code": "storage", "name": "Storage", "description": "SAN, NAS, or storage array"},
    {"code": "security", "name": "Security Appliance", "description": "Dedicated firewall, IPS/IDS, WAF, bastion"},
    {"code": "power", "name": "Power / UPS", "description": "UPS, PDU, or power distribution equipment"},
    {"code": "optical", "name": "Optical / ODF", "description": "Optical distribution frame or transmission unit"},
    {"code": "other", "name": "Other", "description": "Other physical datacenter asset"},
)

STANDARD_VENDORS: tuple[dict[str, str], ...] = (
    {"code": "cisco", "name": "Cisco"},
    {"code": "huawei", "name": "Huawei"},
    {"code": "h3c", "name": "H3C"},
    {"code": "ruijie", "name": "Ruijie"},
    {"code": "juniper", "name": "Juniper"},
    {"code": "arista", "name": "Arista"},
    {"code": "fortinet", "name": "Fortinet"},
    {"code": "paloalto", "name": "Palo Alto"},
    {"code": "hillstone", "name": "Hillstone"},
    {"code": "sangfor", "name": "Sangfor"},
    {"code": "dell", "name": "Dell"},
    {"code": "hpe", "name": "HPE"},
    {"code": "lenovo", "name": "Lenovo"},
    {"code": "inspur", "name": "Inspur"},
    {"code": "generic", "name": "Generic"},
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _row_to_dict(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    if isinstance(row, dict):
        return dict(row)
    if hasattr(row, "keys"):
        return {k: row[k] for k in row.keys()}
    return dict(row)


@runtime_checkable
class OpenAPIRepositoryProtocol(Protocol):
    def get_client_by_key_hash(self, key_hash: str) -> dict[str, Any] | None: ...
    def touch_client_last_used(self, client_id: str) -> None: ...
    def record_audit_log(self, entry: Mapping[str, Any]) -> None: ...
    def create_client(self, data: Mapping[str, Any]) -> dict[str, Any]: ...
    def list_clients(self, *, tenant_id: str | None = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]: ...
    def get_client_by_id(self, client_id: str) -> dict[str, Any] | None: ...
    def rotate_client_key(self, client_id: str, *, key_prefix: str, key_hash: str) -> dict[str, Any] | None: ...
    def revoke_client(self, client_id: str) -> dict[str, Any] | None: ...
    def list_audit_logs(
        self,
        *,
        client_id: str | None = None,
        source_code: str | None = None,
        request_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]: ...
    def list_mappings(
        self,
        *,
        tenant_id: str | None = None,
        resource_type: str | None = None,
        source_code: str | None = None,
        external_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]: ...

    def list_assets(
        self,
        *,
        tenant_id: str,
        source_code: str,
        allowed_site_ids: tuple[str, ...] | None,
        external_id: str | None,
        updated_after: str | None,
        asset_type: str | None,
        cursor: tuple[str, str] | None,
        limit: int,
        filter_expr: str | None = None,
    ) -> tuple[list[dict[str, Any]], bool]: ...

    def get_asset(
        self,
        *,
        tenant_id: str,
        source_code: str,
        asset_id: str,
        allowed_site_ids: tuple[str, ...] | None,
    ) -> dict[str, Any] | None: ...

    def list_sites(
        self,
        *,
        tenant_id: str,
        source_code: str,
        allowed_site_ids: tuple[str, ...] | None,
        external_id: str | None,
        updated_after: str | None,
        cursor: tuple[str, str] | None,
        limit: int,
        filter_expr: str | None = None,
    ) -> tuple[list[dict[str, Any]], bool]: ...

    def list_racks(
        self,
        *,
        tenant_id: str,
        source_code: str,
        allowed_site_ids: tuple[str, ...] | None,
        external_id: str | None,
        updated_after: str | None,
        cursor: tuple[str, str] | None,
        limit: int,
        filter_expr: str | None = None,
    ) -> tuple[list[dict[str, Any]], bool]: ...

    def list_tags(
        self,
        *,
        category: str | None,
        cursor: tuple[str, str] | None,
        limit: int,
        filter_expr: str | None = None,
    ) -> tuple[list[dict[str, Any]], bool]: ...

    def list_vendors(self) -> list[dict[str, Any]]: ...
    def list_platforms(self, *, tenant_id: str) -> list[dict[str, Any]]: ...
    def list_asset_types(self) -> list[dict[str, Any]]: ...

    def list_credentials(
        self,
        *,
        protocol: str | None,
        cursor: tuple[str, str] | None,
        limit: int,
        filter_expr: str | None = None,
    ) -> tuple[list[dict[str, Any]], bool]: ...


def _load_db_repo_module():
    """Load @db-schema's backend/repository/open_api_repository.py when available."""
    try:
        from repository import open_api_repository  # type: ignore

        return open_api_repository
    except Exception:
        return None


def _get_open_api_repo_instance(conn):
    """Instantiate @db-schema's OpenApiRepository(conn) when available."""
    mod = _load_db_repo_module()
    if mod is not None and hasattr(mod, "OpenApiRepository"):
        return mod.OpenApiRepository(conn)
    return None


class DatabaseOpenAPIRepository:
    """PostgreSQL-backed adapter that delegates client/audit/mapping calls to OpenApiRepository when present."""

    def _get_conn(self):
        from database import get_db_connection

        return get_db_connection()

    def get_client_by_key_hash(self, key_hash: str) -> dict[str, Any] | None:
        conn = self._get_conn()
        try:
            repo = _get_open_api_repo_instance(conn)
            if repo is not None:
                return repo.get_client_by_key_hash(key_hash)
            row = conn.execute(
                "SELECT * FROM open_api_clients WHERE key_hash = ? LIMIT 1",
                (key_hash,),
            ).fetchone()
            return _row_to_dict(row) if row else None
        finally:
            conn.close()

    def touch_client_last_used(self, client_id: str) -> None:
        conn = self._get_conn()
        try:
            repo = _get_open_api_repo_instance(conn)
            if repo is not None:
                repo.touch_client_last_used(client_id)
                conn.commit()
                return
            conn.execute(
                "UPDATE open_api_clients SET last_used_at = ? WHERE id = ?",
                (_utc_now_iso(), client_id),
            )
            conn.commit()
        finally:
            conn.close()

    def record_audit_log(self, entry: Mapping[str, Any]) -> None:
        sanitized_diff = redact_sensitive_data(entry.get("diff_json") or {})
        conn = self._get_conn()
        try:
            repo = _get_open_api_repo_instance(conn)
            if repo is not None:
                repo.create_audit_log(
                    request_id=str(entry.get("request_id") or ""),
                    client_id=entry.get("client_id"),
                    tenant_id=str(entry.get("tenant_id") or ""),
                    source_code=str(entry.get("source_code") or ""),
                    method=str(entry.get("method") or ""),
                    path=str(entry.get("path") or ""),
                    action=str(entry.get("action") or ""),
                    target_type=str(entry.get("target_type") or ""),
                    target_id=str(entry.get("target_id") or ""),
                    status_code=int(entry.get("status_code") or 0),
                    result=str(entry.get("result") or ""),
                    diff_json=sanitized_diff,
                    ip_address=str(entry.get("ip_address") or ""),
                )
                conn.commit()
                return
            conn.execute(
                """
                INSERT INTO open_api_audit_logs (
                    id, request_id, client_id, tenant_id, source_code, method, path,
                    action, target_type, target_id, status_code, result, diff_json,
                    ip_address, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    str(entry.get("request_id") or ""),
                    entry.get("client_id"),
                    entry.get("tenant_id"),
                    entry.get("source_code"),
                    str(entry.get("method") or ""),
                    str(entry.get("path") or ""),
                    str(entry.get("action") or ""),
                    entry.get("target_type"),
                    entry.get("target_id"),
                    int(entry.get("status_code") or 0),
                    str(entry.get("result") or ""),
                    json.dumps(sanitized_diff, ensure_ascii=False),
                    str(entry.get("ip_address") or ""),
                    _utc_now_iso(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def create_client(self, data: Mapping[str, Any]) -> dict[str, Any]:
        now = _utc_now_iso()
        client_id = str(data.get("id") or uuid.uuid4())
        public_id = str(data.get("public_id") or uuid.uuid4())
        conn = self._get_conn()
        try:
            repo = _get_open_api_repo_instance(conn)
            if repo is not None:
                created = repo.create_client(
                    name=str(data["name"]),
                    tenant_id=str(data.get("tenant_id") or "tenant-default"),
                    source_code=str(data["source_code"]),
                    key_prefix=str(data["key_prefix"]),
                    key_hash=str(data["key_hash"]),
                    scopes=list(data.get("scopes") or []),
                    allowed_site_ids=list(data.get("allowed_site_ids") or []),
                    writable_fields=list(data.get("writable_fields") or []),
                    rate_limit_rpm=int(data.get("rate_limit_rpm") or 120),
                    max_active_jobs=int(data.get("max_active_jobs") or 2),
                    allowed_cidrs=list(data.get("allowed_cidrs") or []),
                    expires_at=data.get("expires_at"),
                    created_by=str(data.get("created_by") or ""),
                )
                conn.commit()
                return created
            conn.execute(
                """
                INSERT INTO open_api_clients (
                    id, public_id, name, tenant_id, source_code, key_prefix, key_hash,
                    scopes, allowed_site_ids, writable_fields, rate_limit_rpm,
                    max_active_jobs, allowed_cidrs, is_active, expires_at, revoked_at,
                    last_used_at, created_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    client_id,
                    public_id,
                    str(data["name"]),
                    str(data.get("tenant_id") or "tenant-default"),
                    str(data["source_code"]),
                    str(data["key_prefix"]),
                    str(data["key_hash"]),
                    json.dumps(list(data.get("scopes") or [])),
                    json.dumps(list(data.get("allowed_site_ids") or [])),
                    json.dumps(list(data.get("writable_fields") or [])),
                    int(data.get("rate_limit_rpm") or 120),
                    int(data.get("max_active_jobs") or 2),
                    json.dumps(list(data.get("allowed_cidrs") or [])),
                    True,
                    data.get("expires_at"),
                    None,
                    None,
                    str(data.get("created_by") or ""),
                    now,
                    now,
                ),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM open_api_clients WHERE id = ? LIMIT 1", (client_id,)).fetchone()
            return _row_to_dict(row)
        finally:
            conn.close()

    def list_clients(self, *, tenant_id: str | None = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        conn = self._get_conn()
        try:
            repo = _get_open_api_repo_instance(conn)
            if repo is not None:
                return repo.list_clients(tenant_id=tenant_id, limit=limit, offset=offset)
            clauses: list[str] = []
            params: list[Any] = []
            if tenant_id:
                clauses.append("tenant_id = ?")
                params.append(tenant_id)
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.extend([int(limit), int(offset)])
            rows = conn.execute(
                f"SELECT * FROM open_api_clients {where_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                tuple(params),
            ).fetchall()
            return [_row_to_dict(r) for r in rows]
        finally:
            conn.close()

    def get_client_by_id(self, client_id: str) -> dict[str, Any] | None:
        conn = self._get_conn()
        try:
            repo = _get_open_api_repo_instance(conn)
            if repo is not None:
                found = repo.get_client_by_id(client_id)
                if found is None and hasattr(repo, "get_client_by_public_id"):
                    try:
                        found = repo.get_client_by_public_id(client_id)
                    except ValueError:
                        found = None
                return found
            row = conn.execute(
                "SELECT * FROM open_api_clients WHERE id = ? OR CAST(public_id AS TEXT) = ? LIMIT 1",
                (client_id, client_id),
            ).fetchone()
            return _row_to_dict(row) if row else None
        finally:
            conn.close()

    def rotate_client_key(self, client_id: str, *, key_prefix: str, key_hash: str) -> dict[str, Any] | None:
        now = _utc_now_iso()
        conn = self._get_conn()
        try:
            repo = _get_open_api_repo_instance(conn)
            if repo is not None:
                target = repo.get_client_by_id(client_id)
                if target is None and hasattr(repo, "get_client_by_public_id"):
                    try:
                        target = repo.get_client_by_public_id(client_id)
                    except ValueError:
                        target = None
                if target is None:
                    return None
                updated = repo.rotate_client_key(
                    str(target["id"]),
                    key_prefix=key_prefix,
                    key_hash=key_hash,
                    expires_at=target.get("expires_at"),
                )
                conn.commit()
                return updated
            conn.execute(
                "UPDATE open_api_clients SET key_prefix = ?, key_hash = ?, updated_at = ? WHERE id = ? OR CAST(public_id AS TEXT) = ?",
                (key_prefix, key_hash, now, client_id, client_id),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM open_api_clients WHERE id = ? OR CAST(public_id AS TEXT) = ? LIMIT 1",
                (client_id, client_id),
            ).fetchone()
            return _row_to_dict(row) if row else None
        finally:
            conn.close()

    def revoke_client(self, client_id: str) -> dict[str, Any] | None:
        now = _utc_now_iso()
        conn = self._get_conn()
        try:
            repo = _get_open_api_repo_instance(conn)
            if repo is not None:
                target = repo.get_client_by_id(client_id)
                if target is None and hasattr(repo, "get_client_by_public_id"):
                    try:
                        target = repo.get_client_by_public_id(client_id)
                    except ValueError:
                        target = None
                if target is None:
                    return None
                updated = repo.revoke_client(str(target["id"]))
                conn.commit()
                return updated
            conn.execute(
                "UPDATE open_api_clients SET is_active = FALSE, revoked_at = ?, updated_at = ? WHERE id = ? OR CAST(public_id AS TEXT) = ?",
                (now, now, client_id, client_id),
            )
            conn.commit()
            row = conn.execute(
                "SELECT * FROM open_api_clients WHERE id = ? OR CAST(public_id AS TEXT) = ? LIMIT 1",
                (client_id, client_id),
            ).fetchone()
            return _row_to_dict(row) if row else None
        finally:
            conn.close()

    def list_audit_logs(
        self,
        *,
        client_id: str | None = None,
        source_code: str | None = None,
        request_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        conn = self._get_conn()
        try:
            repo = _get_open_api_repo_instance(conn)
            if repo is not None:
                rows = repo.list_audit_logs(
                    client_id=client_id,
                    request_id=request_id,
                    limit=limit,
                    offset=offset,
                )
                if source_code:
                    rows = [r for r in rows if r.get("source_code") == source_code]
                return rows
            clauses: list[str] = []
            params: list[Any] = []
            if client_id:
                clauses.append("client_id = ?")
                params.append(client_id)
            if source_code:
                clauses.append("source_code = ?")
                params.append(source_code)
            if request_id:
                clauses.append("request_id = ?")
                params.append(request_id)
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.extend([int(limit), int(offset)])
            rows = conn.execute(
                f"SELECT * FROM open_api_audit_logs {where_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                tuple(params),
            ).fetchall()
            return [_row_to_dict(r) for r in rows]
        finally:
            conn.close()

    def list_mappings(
        self,
        *,
        tenant_id: str | None = None,
        resource_type: str | None = None,
        source_code: str | None = None,
        external_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        conn = self._get_conn()
        try:
            repo = _get_open_api_repo_instance(conn)
            if repo is not None:
                rows = repo.list_mappings(
                    tenant_id=tenant_id,
                    resource_type=resource_type,
                    source_code=source_code,
                    limit=limit,
                    offset=offset,
                )
                if external_id:
                    rows = [r for r in rows if r.get("external_id") == external_id]
                return rows
            clauses: list[str] = []
            params: list[Any] = []
            if tenant_id:
                clauses.append("tenant_id = ?")
                params.append(tenant_id)
            if resource_type:
                clauses.append("resource_type = ?")
                params.append(resource_type)
            if source_code:
                clauses.append("source_code = ?")
                params.append(source_code)
            if external_id:
                clauses.append("external_id = ?")
                params.append(external_id)
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.extend([int(limit), int(offset)])
            rows = conn.execute(
                f"SELECT * FROM external_resource_mappings {where_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                tuple(params),
            ).fetchall()
            return [_row_to_dict(r) for r in rows]
        finally:
            conn.close()

    def list_assets(
        self,
        *,
        tenant_id: str,
        source_code: str,
        allowed_site_ids: tuple[str, ...] | None,
        external_id: str | None,
        updated_after: str | None,
        asset_type: str | None,
        cursor: tuple[str, str] | None,
        limit: int,
        filter_expr: str | None = None,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], bool]:
        conn = self._get_conn()
        try:
            clauses = ["COALESCE(s.tenant_id, 'tenant-default') = ?"]
            params: list[Any] = [tenant_id]
            if allowed_site_ids is not None:
                placeholders = ",".join("?" for _ in allowed_site_ids)
                clauses.append(f"pa.site_id IN ({placeholders})")
                params.extend(allowed_site_ids)
            if asset_type:
                clauses.append("pa.asset_type = ?")
                params.append(asset_type)
            if updated_after:
                clauses.append("pa.updated_at >= ?")
                params.append(updated_after)
            if external_id:
                clauses.append("erm.external_id = ?")
                params.append(external_id)
            if filter_expr:
                f_clauses, f_params = _build_filter_sql(filter_expr, ASSET_FILTER_FIELDS, ASSET_KEYWORD_COLS)
                clauses.extend(f_clauses)
                params.extend(f_params)
            if cursor is not None:
                c_updated, c_id = cursor
                clauses.append("(pa.updated_at > ? OR (pa.updated_at = ? AND COALESCE(CAST(pa.public_id AS TEXT), pa.id) > ?))")
                params.extend([c_updated, c_updated, c_id])
            where_sql = " AND ".join(clauses)
            offset_sql = " OFFSET ?" if (offset > 0 and cursor is None) else ""
            params.append(int(limit) + 1)
            if offset > 0 and cursor is None:
                params.append(int(offset))
            sql = f"""
                SELECT
                    pa.id, COALESCE(CAST(pa.public_id AS TEXT), pa.id) AS public_id,
                    COALESCE(pa.version, 1) AS version,
                    pa.asset_type, pa.asset_tag, pa.serial_number, pa.vendor, pa.model,
                    pa.hostname, pa.management_ip, pa.business_ip, pa.site_id,
                    COALESCE(s.site_name, '') AS site_name,
                    pa.rack_id, pa.rack, pa.rack_position, pa.u_height,
                    pa.device_role, pa.platform, pa.status, pa.lifecycle_status,
                    pa.department, pa.notes, pa.created_at, pa.updated_at,
                    erm.external_id
                FROM physical_assets pa
                LEFT JOIN sites s ON s.id = pa.site_id
                LEFT JOIN external_resource_mappings erm
                    ON erm.resource_type = 'asset'
                    AND erm.tenant_id = ?
                    AND erm.source_code = ?
                    AND CAST(erm.resource_public_id AS TEXT) = COALESCE(CAST(pa.public_id AS TEXT), pa.id)
                WHERE {where_sql}
                ORDER BY pa.updated_at ASC, COALESCE(CAST(pa.public_id AS TEXT), pa.id) ASC
                LIMIT ?{offset_sql}
            """
            rows = conn.execute(sql, tuple([tenant_id, source_code, *params])).fetchall()
            items = [_row_to_dict(r) for r in rows]
            has_more = len(items) > limit
            return items[:limit], has_more
        finally:
            conn.close()

    def get_asset(
        self,
        *,
        tenant_id: str,
        source_code: str,
        asset_id: str,
        allowed_site_ids: tuple[str, ...] | None,
    ) -> dict[str, Any] | None:
        conn = self._get_conn()
        try:
            clauses = [
                "COALESCE(s.tenant_id, 'tenant-default') = ?",
                "(CAST(pa.public_id AS TEXT) = ? OR pa.id = ? OR pa.hostname = ? OR pa.management_ip = ? OR pa.asset_tag = ? OR pa.serial_number = ?)",
            ]
            params: list[Any] = [tenant_id, asset_id, asset_id, asset_id, asset_id, asset_id, asset_id]
            if allowed_site_ids is not None:
                placeholders = ",".join("?" for _ in allowed_site_ids)
                clauses.append(f"pa.site_id IN ({placeholders})")
                params.extend(allowed_site_ids)
            where_sql = " AND ".join(clauses)
            sql = f"""
                SELECT
                    pa.id, COALESCE(CAST(pa.public_id AS TEXT), pa.id) AS public_id,
                    COALESCE(pa.version, 1) AS version,
                    pa.asset_type, pa.asset_tag, pa.serial_number, pa.vendor, pa.model,
                    pa.hostname, pa.management_ip, pa.business_ip, pa.site_id,
                    COALESCE(s.site_name, '') AS site_name,
                    pa.rack_id, pa.rack, pa.rack_position, pa.u_height,
                    pa.device_role, pa.platform, pa.status, pa.lifecycle_status,
                    pa.department, pa.notes, pa.vlan, pa.uplink_switch, pa.uplink_port,
                    pa.purchase_date, pa.warranty_expiry, pa.connection_method,
                    pa.management_port, pa.snmp_port, pa.device_category, pa.function,
                    pa.zone, pa.power_watts, pa.is_managed,
                    pa.credential_id, pa.admin_credential_id, pa.snmp_credential_id,
                    pa.created_at, pa.updated_at,
                    erm.external_id
                FROM physical_assets pa
                LEFT JOIN sites s ON s.id = pa.site_id
                LEFT JOIN external_resource_mappings erm
                    ON erm.resource_type = 'asset'
                    AND erm.tenant_id = ?
                    AND erm.source_code = ?
                    AND CAST(erm.resource_public_id AS TEXT) = COALESCE(CAST(pa.public_id AS TEXT), pa.id)
                WHERE {where_sql}
                LIMIT 1
            """
            row = conn.execute(sql, tuple([tenant_id, source_code, *params])).fetchone()
            if not row:
                return None
            data = _row_to_dict(row)
            dev_row = conn.execute("SELECT id FROM devices WHERE asset_id = ? LIMIT 1", (data["id"],)).fetchone()
            if dev_row:
                tag_rows = conn.execute(
                    """
                    SELECT td.code, td.label
                    FROM tag_assignments ta
                    JOIN tag_definitions td ON td.id = ta.tag_id
                    WHERE ta.resource_type = 'device' AND ta.resource_id = ? AND td.is_active = 1
                    ORDER BY td.category, td.sort_order, td.code
                    """,
                    (str(dev_row["id"]),),
                ).fetchall()
                data["tags"] = [str(tr["code"] or tr["label"]) for tr in tag_rows]
            else:
                data["tags"] = []
            return data
        finally:
            conn.close()

    def list_sites(
        self,
        *,
        tenant_id: str,
        source_code: str,
        allowed_site_ids: tuple[str, ...] | None,
        external_id: str | None,
        updated_after: str | None,
        cursor: tuple[str, str] | None,
        limit: int,
        filter_expr: str | None = None,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], bool]:
        conn = self._get_conn()
        try:
            clauses = ["COALESCE(s.tenant_id, 'tenant-default') = ?"]
            params: list[Any] = [tenant_id]
            if allowed_site_ids is not None:
                placeholders = ",".join("?" for _ in allowed_site_ids)
                clauses.append(f"s.id IN ({placeholders})")
                params.extend(allowed_site_ids)
            if updated_after:
                clauses.append("s.updated_at >= ?")
                params.append(updated_after)
            if external_id:
                clauses.append("erm.external_id = ?")
                params.append(external_id)
            if filter_expr:
                f_clauses, f_params = _build_filter_sql(filter_expr, SITE_FILTER_FIELDS, SITE_KEYWORD_COLS)
                clauses.extend(f_clauses)
                params.extend(f_params)
            if cursor is not None:
                c_updated, c_id = cursor
                clauses.append("(s.updated_at > ? OR (s.updated_at = ? AND COALESCE(CAST(s.public_id AS TEXT), s.id) > ?))")
                params.extend([c_updated, c_updated, c_id])
            where_sql = " AND ".join(clauses)
            offset_sql = " OFFSET ?" if (offset > 0 and cursor is None) else ""
            params.append(int(limit) + 1)
            if offset > 0 and cursor is None:
                params.append(int(offset))
            sql = f"""
                SELECT
                    s.id, COALESCE(CAST(s.public_id AS TEXT), s.id) AS public_id,
                    COALESCE(s.version, 1) AS version,
                    s.site_code, s.site_name, s.country, s.state_province, s.city,
                    s.district, s.timezone, s.address, s.status,
                    s.created_at, s.updated_at, erm.external_id
                FROM sites s
                LEFT JOIN external_resource_mappings erm
                    ON erm.resource_type = 'site'
                    AND erm.tenant_id = ?
                    AND erm.source_code = ?
                    AND CAST(erm.resource_public_id AS TEXT) = COALESCE(CAST(s.public_id AS TEXT), s.id)
                WHERE {where_sql}
                ORDER BY s.updated_at ASC, COALESCE(CAST(s.public_id AS TEXT), s.id) ASC
                LIMIT ?{offset_sql}
            """
            rows = conn.execute(sql, tuple([tenant_id, source_code, *params])).fetchall()
            items = [_row_to_dict(r) for r in rows]
            has_more = len(items) > limit
            return items[:limit], has_more
        finally:
            conn.close()

    def list_racks(
        self,
        *,
        tenant_id: str,
        source_code: str,
        allowed_site_ids: tuple[str, ...] | None,
        external_id: str | None,
        updated_after: str | None,
        cursor: tuple[str, str] | None,
        limit: int,
        filter_expr: str | None = None,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], bool]:
        conn = self._get_conn()
        try:
            clauses = ["COALESCE(s.tenant_id, 'tenant-default') = ?"]
            params: list[Any] = [tenant_id]
            if allowed_site_ids is not None:
                placeholders = ",".join("?" for _ in allowed_site_ids)
                clauses.append(f"r.site_id IN ({placeholders})")
                params.extend(allowed_site_ids)
            if updated_after:
                clauses.append("CAST(r.updated_at AS TEXT) >= ?")
                params.append(updated_after)
            if external_id:
                clauses.append("erm.external_id = ?")
                params.append(external_id)
            if filter_expr:
                f_clauses, f_params = _build_filter_sql(filter_expr, RACK_FILTER_FIELDS, RACK_KEYWORD_COLS)
                clauses.extend(f_clauses)
                params.extend(f_params)
            if cursor is not None:
                c_updated, c_id = cursor
                clauses.append(
                    "(CAST(r.updated_at AS TEXT) > ? OR (CAST(r.updated_at AS TEXT) = ? AND COALESCE(CAST(r.public_id AS TEXT), r.id) > ?))"
                )
                params.extend([c_updated, c_updated, c_id])
            where_sql = " AND ".join(clauses)
            offset_sql = " OFFSET ?" if (offset > 0 and cursor is None) else ""
            params.append(int(limit) + 1)
            if offset > 0 and cursor is None:
                params.append(int(offset))
            sql = f"""
                SELECT
                    r.id, COALESCE(CAST(r.public_id AS TEXT), r.id) AS public_id,
                    COALESCE(r.version, 1) AS version,
                    r.site_id, r.rack_code, r.rack_name, r.floor, r.room, r."row" AS row,
                    r.total_u, r.used_u, r.available_u, r.status, r.description,
                    CAST(r.created_at AS TEXT) AS created_at,
                    CAST(r.updated_at AS TEXT) AS updated_at,
                    erm.external_id
                FROM racks r
                JOIN sites s ON s.id = r.site_id
                LEFT JOIN external_resource_mappings erm
                    ON erm.resource_type = 'rack'
                    AND erm.tenant_id = ?
                    AND erm.source_code = ?
                    AND CAST(erm.resource_public_id AS TEXT) = COALESCE(CAST(r.public_id AS TEXT), r.id)
                WHERE {where_sql}
                ORDER BY CAST(r.updated_at AS TEXT) ASC, COALESCE(CAST(r.public_id AS TEXT), r.id) ASC
                LIMIT ?{offset_sql}
            """
            rows = conn.execute(sql, tuple([tenant_id, source_code, *params])).fetchall()
            items = [_row_to_dict(r) for r in rows]
            has_more = len(items) > limit
            return items[:limit], has_more
        finally:
            conn.close()

    def list_tags(
        self,
        *,
        category: str | None,
        cursor: tuple[str, str] | None,
        limit: int,
        filter_expr: str | None = None,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], bool]:
        conn = self._get_conn()
        try:
            clauses = ["COALESCE(is_active, 1) = 1"]
            params: list[Any] = []
            if category:
                clauses.append("category = ?")
                params.append(category)
            if filter_expr:
                f_clauses, f_params = _build_filter_sql(filter_expr, TAG_FILTER_FIELDS, TAG_KEYWORD_COLS)
                clauses.extend(f_clauses)
                params.extend(f_params)
            if cursor is not None:
                c_updated, c_id = cursor
                clauses.append("(COALESCE(updated_at, '') > ? OR (COALESCE(updated_at, '') = ? AND id > ?))")
                params.extend([c_updated, c_updated, c_id])
            where_sql = " AND ".join(clauses)
            offset_sql = " OFFSET ?" if (offset > 0 and cursor is None) else ""
            params.append(int(limit) + 1)
            if offset > 0 and cursor is None:
                params.append(int(offset))
            rows = conn.execute(
                f"""
                SELECT id, category, code, label, label_zh, color, description,
                       source_type, is_active, created_at, updated_at
                FROM tag_definitions
                WHERE {where_sql}
                ORDER BY COALESCE(updated_at, '') ASC, id ASC
                LIMIT ?{offset_sql}
                """,
                tuple(params),
            ).fetchall()
            items = [_row_to_dict(r) for r in rows]
            has_more = len(items) > limit
            return items[:limit], has_more
        finally:
            conn.close()

    def list_vendors(self) -> list[dict[str, Any]]:
        return [dict(item) for item in STANDARD_VENDORS]

    def list_platforms(self, *, tenant_id: str) -> list[dict[str, Any]]:
        conn = self._get_conn()
        try:
            rows = conn.execute(
                """
                SELECT platform_code, name_en, name_zh, vendor, connection_driver, status
                FROM platform_profiles
                WHERE (tenant_id IS NULL OR tenant_id = ?) AND status = 'ACTIVE'
                ORDER BY platform_code ASC
                """,
                (tenant_id,),
            ).fetchall()
            return [_row_to_dict(r) for r in rows]
        finally:
            conn.close()

    def list_asset_types(self) -> list[dict[str, Any]]:
        return [dict(item) for item in STANDARD_ASSET_TYPES]

    def list_credentials(
        self,
        *,
        protocol: str | None,
        cursor: tuple[str, str] | None,
        limit: int,
        filter_expr: str | None = None,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], bool]:
        conn = self._get_conn()
        try:
            clauses: list[str] = []
            params: list[Any] = []
            if protocol:
                clauses.append("LOWER(credential_type) = ?")
                params.append(protocol.strip().lower())
            if filter_expr:
                f_clauses, f_params = _build_filter_sql(filter_expr, CREDENTIAL_FILTER_FIELDS, CREDENTIAL_KEYWORD_COLS)
                clauses.extend(f_clauses)
                params.extend(f_params)
            if cursor is not None:
                c_created, c_id = cursor
                clauses.append("(COALESCE(created_at, '') > ? OR (COALESCE(created_at, '') = ? AND id > ?))")
                params.extend([c_created, c_created, c_id])
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            offset_sql = " OFFSET ?" if (offset > 0 and cursor is None) else ""
            params.append(int(limit) + 1)
            if offset > 0 and cursor is None:
                params.append(int(offset))
            # Explicitly select ONLY non-secret columns from credentials table.
            rows = conn.execute(
                f"""
                SELECT id, credential_name, credential_type, account_role, created_at
                FROM credentials
                {where_sql}
                ORDER BY COALESCE(created_at, '') ASC, id ASC
                LIMIT ?{offset_sql}
                """,
                tuple(params),
            ).fetchall()
            items = [_row_to_dict(r) for r in rows]
            has_more = len(items) > limit
            return items[:limit], has_more
        finally:
            conn.close()

    def delete_asset(
        self,
        *,
        tenant_id: str,
        asset_id: str,
        allowed_site_ids: tuple[str, ...] | None,
        hard: bool = False,
    ) -> dict[str, Any] | None:
        conn = self._get_conn()
        try:
            clauses = [
                "COALESCE(s.tenant_id, 'tenant-default') = ?",
                "(CAST(pa.public_id AS TEXT) = ? OR pa.id = ? OR pa.hostname = ? OR pa.management_ip = ? OR pa.asset_tag = ? OR pa.serial_number = ?)",
            ]
            params: list[Any] = [tenant_id, asset_id, asset_id, asset_id, asset_id, asset_id, asset_id]
            if allowed_site_ids is not None:
                placeholders = ",".join("?" for _ in allowed_site_ids)
                clauses.append(f"pa.site_id IN ({placeholders})")
                params.extend(allowed_site_ids)
            row = conn.execute(
                f"""
                SELECT pa.id, COALESCE(CAST(pa.public_id AS TEXT), pa.id) AS public_id, pa.site_id
                FROM physical_assets pa
                LEFT JOIN sites s ON s.id = pa.site_id
                WHERE {' AND '.join(clauses)}
                LIMIT 1
                """,
                tuple(params),
            ).fetchone()
            if not row:
                return None
            rec = _row_to_dict(row)
            now = _utc_now_iso()
            if hard:
                conn.execute(
                    "DELETE FROM external_resource_mappings WHERE resource_type = 'asset' AND CAST(resource_public_id AS TEXT) = ?",
                    (str(rec["public_id"]),),
                )
                conn.execute("DELETE FROM physical_assets WHERE id = ?", (str(rec["id"]),))
            else:
                conn.execute(
                    "UPDATE physical_assets SET status = 'decommissioned', lifecycle_status = 'retired', updated_at = ? WHERE id = ?",
                    (now, str(rec["id"])),
                )
            conn.commit()
            return {"deleted": True, "mode": "hard" if hard else "soft", "id": str(rec["id"]), "public_id": str(rec["public_id"])}
        finally:
            conn.close()

    def resolve_site_id(self, *, tenant_id: str, site_ref: str) -> str:
        """Resolve human-readable site_code / site_name / public_id to internal sites.id."""
        conn = self._get_conn()
        try:
            row = conn.execute(
                """
                SELECT id FROM sites
                WHERE COALESCE(tenant_id, 'tenant-default') = ?
                  AND (id = ? OR CAST(public_id AS TEXT) = ? OR site_code = ? OR site_name = ?)
                LIMIT 1
                """,
                (tenant_id, site_ref, site_ref, site_ref, site_ref),
            ).fetchone()
            return str(_row_to_dict(row)["id"]) if row else site_ref
        finally:
            conn.close()

    def delete_site(
        self,
        *,
        tenant_id: str,
        site_id: str,
        allowed_site_ids: tuple[str, ...] | None,
    ) -> tuple[str, dict[str, Any] | None]:
        conn = self._get_conn()
        try:
            clauses = [
                "COALESCE(tenant_id, 'tenant-default') = ?",
                "(CAST(public_id AS TEXT) = ? OR id = ? OR site_code = ? OR site_name = ?)",
            ]
            params: list[Any] = [tenant_id, site_id, site_id, site_id, site_id]
            if allowed_site_ids is not None:
                placeholders = ",".join("?" for _ in allowed_site_ids)
                clauses.append(f"id IN ({placeholders})")
                params.extend(allowed_site_ids)
            row = conn.execute(
                f"SELECT id, COALESCE(CAST(public_id AS TEXT), id) AS public_id FROM sites WHERE {' AND '.join(clauses)} LIMIT 1",
                tuple(params),
            ).fetchone()
            if not row:
                return "not_found", None
            rec = _row_to_dict(row)
            sid = str(rec["id"])
            rack_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM racks WHERE site_id = ?", (sid,)).fetchone()
            asset_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM physical_assets WHERE site_id = ?", (sid,)).fetchone()
            if int((_row_to_dict(rack_cnt).get("cnt") or 0)) > 0 or int((_row_to_dict(asset_cnt).get("cnt") or 0)) > 0:
                return "in_use", {"id": sid}
            conn.execute(
                "DELETE FROM external_resource_mappings WHERE resource_type = 'site' AND CAST(resource_public_id AS TEXT) = ?",
                (str(rec["public_id"]),),
            )
            conn.execute("DELETE FROM sites WHERE id = ?", (sid,))
            conn.commit()
            return "deleted", {"deleted": True, "id": sid, "public_id": str(rec["public_id"])}
        finally:
            conn.close()

    def delete_rack(
        self,
        *,
        tenant_id: str,
        rack_id: str,
        allowed_site_ids: tuple[str, ...] | None,
    ) -> tuple[str, dict[str, Any] | None]:
        conn = self._get_conn()
        try:
            clauses = [
                "COALESCE(s.tenant_id, 'tenant-default') = ?",
                "(CAST(r.public_id AS TEXT) = ? OR r.id = ? OR r.rack_code = ? OR r.rack_name = ?)",
            ]
            params: list[Any] = [tenant_id, rack_id, rack_id, rack_id, rack_id]
            if allowed_site_ids is not None:
                placeholders = ",".join("?" for _ in allowed_site_ids)
                clauses.append(f"r.site_id IN ({placeholders})")
                params.extend(allowed_site_ids)
            row = conn.execute(
                f"""
                SELECT r.id, COALESCE(CAST(r.public_id AS TEXT), r.id) AS public_id
                FROM racks r
                JOIN sites s ON s.id = r.site_id
                WHERE {' AND '.join(clauses)}
                LIMIT 1
                """,
                tuple(params),
            ).fetchone()
            if not row:
                return "not_found", None
            rec = _row_to_dict(row)
            rid = str(rec["id"])
            asset_cnt = conn.execute("SELECT COUNT(*) AS cnt FROM physical_assets WHERE rack_id = ?", (rid,)).fetchone()
            if int((_row_to_dict(asset_cnt).get("cnt") or 0)) > 0:
                return "in_use", {"id": rid}
            conn.execute(
                "DELETE FROM external_resource_mappings WHERE resource_type = 'rack' AND CAST(resource_public_id AS TEXT) = ?",
                (str(rec["public_id"]),),
            )
            conn.execute("DELETE FROM racks WHERE id = ?", (rid,))
            conn.commit()
            return "deleted", {"deleted": True, "id": rid, "public_id": str(rec["public_id"])}
        finally:
            conn.close()

    def delete_tag(self, *, tag_id: str) -> dict[str, Any] | None:
        conn = self._get_conn()
        try:
            row = conn.execute(
                "SELECT id, code FROM tag_definitions WHERE id = ? OR code = ? OR label = ? OR label_zh = ? LIMIT 1",
                (tag_id, tag_id, tag_id, tag_id),
            ).fetchone()
            if not row:
                return None
            rec = _row_to_dict(row)
            tid = str(rec["id"])
            conn.execute("DELETE FROM tag_assignments WHERE tag_id = ?", (tid,))
            conn.execute("DELETE FROM tag_definitions WHERE id = ?", (tid,))
            conn.commit()
            return {"deleted": True, "id": tid, "code": str(rec.get("code") or "")}
        finally:
            conn.close()
