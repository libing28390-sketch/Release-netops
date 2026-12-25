"""Internal Admin API for managing Nexora Open Platform API clients, audit logs, and external mappings."""
from __future__ import annotations

import ipaddress
import json
import logging
from typing import Any, Mapping

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.rbac import require_role
from open_api.auth import DEFAULT_MAX_ACTIVE_JOBS, DEFAULT_RATE_LIMIT_RPM, VALID_SCOPES, generate_api_key
from open_api.repository import DatabaseOpenAPIRepository, OpenAPIRepositoryProtocol
from open_api.schemas import redact_sensitive_data

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/open-api",
    tags=["Open Platform Admin"],
    dependencies=[require_role("Administrator")],
)

_default_repo: OpenAPIRepositoryProtocol = DatabaseOpenAPIRepository()


def get_admin_open_api_repo() -> OpenAPIRepositoryProtocol:
    return _default_repo


def set_admin_open_api_repo(repo: OpenAPIRepositoryProtocol) -> None:
    global _default_repo
    _default_repo = repo


def _parse_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except Exception:
            return [raw]
        value = parsed
    if isinstance(value, (list, tuple, set)):
        return [str(v) for v in value if str(v).strip()]
    return []


def _client_public_view(row: Mapping[str, Any]) -> dict[str, Any]:
    """Return safe client metadata — NEVER includes key_hash or plaintext key."""
    return {
        "id": str(row.get("id") or ""),
        "public_id": str(row.get("public_id") or row.get("id") or ""),
        "name": str(row.get("name") or ""),
        "tenant_id": str(row.get("tenant_id") or "tenant-default"),
        "source_code": str(row.get("source_code") or ""),
        "key_prefix": str(row.get("key_prefix") or ""),
        "scopes": _parse_list(row.get("scopes")),
        "allowed_site_ids": _parse_list(row.get("allowed_site_ids")),
        "writable_fields": _parse_list(row.get("writable_fields")),
        "rate_limit_rpm": int(row.get("rate_limit_rpm") or DEFAULT_RATE_LIMIT_RPM),
        "max_active_jobs": int(row.get("max_active_jobs") or DEFAULT_MAX_ACTIVE_JOBS),
        "allowed_cidrs": _parse_list(row.get("allowed_cidrs")),
        "is_active": bool(row.get("is_active", True)),
        "expires_at": row.get("expires_at"),
        "revoked_at": row.get("revoked_at"),
        "last_used_at": row.get("last_used_at"),
        "created_by": str(row.get("created_by") or ""),
        "created_at": str(row.get("created_at") or ""),
        "updated_at": str(row.get("updated_at") or ""),
    }


class OpenAPIClientCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=128)
    tenant_id: str = Field(default="tenant-default", min_length=1, max_length=128)
    source_code: str = Field(..., min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
    scopes: list[str] = Field(default_factory=lambda: ["assets:read", "master_data:read"])
    allowed_site_ids: list[str] = Field(default_factory=list)
    writable_fields: list[str] = Field(default_factory=list)
    rate_limit_rpm: int = Field(default=DEFAULT_RATE_LIMIT_RPM, ge=1, le=10000)
    max_active_jobs: int = Field(default=DEFAULT_MAX_ACTIVE_JOBS, ge=1, le=50)
    allowed_cidrs: list[str] = Field(default_factory=list)
    expires_at: str | None = Field(default=None, max_length=64)

    @field_validator("scopes")
    @classmethod
    def _validate_scopes(cls, value: list[str]) -> list[str]:
        invalid = [s for s in value if s not in VALID_SCOPES]
        if invalid:
            raise ValueError(f"Unsupported scope(s): {', '.join(invalid)}")
        return sorted(set(value))

    @field_validator("allowed_cidrs")
    @classmethod
    def _validate_cidrs(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for item in value:
            cidr = str(item).strip()
            if not cidr:
                continue
            try:
                ipaddress.ip_network(cidr, strict=False)
            except ValueError as exc:
                raise ValueError(f"Invalid CIDR: {cidr}") from exc
            cleaned.append(cidr)
        return cleaned


@router.post("/clients", status_code=201)
def create_open_api_client(
    req: OpenAPIClientCreateRequest,
    current_user=require_role("Administrator"),
):
    repo = get_admin_open_api_repo()
    raw_key, key_prefix, key_hash = generate_api_key()
    created = repo.create_client(
        {
            "name": req.name,
            "tenant_id": req.tenant_id,
            "source_code": req.source_code,
            "key_prefix": key_prefix,
            "key_hash": key_hash,
            "scopes": req.scopes,
            "allowed_site_ids": req.allowed_site_ids,
            "writable_fields": req.writable_fields,
            "rate_limit_rpm": req.rate_limit_rpm,
            "max_active_jobs": req.max_active_jobs,
            "allowed_cidrs": req.allowed_cidrs,
            "expires_at": req.expires_at,
            "created_by": str((current_user or {}).get("username") or "admin"),
        }
    )
    # Plaintext api_key is returned ONCE on creation and never persisted.
    return {
        "success": True,
        "data": {
            "client": _client_public_view(created),
            "api_key": raw_key,
        },
    }


@router.get("/clients")
def list_open_api_clients(
    tenant_id: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _current_user=require_role("Administrator"),
):
    repo = get_admin_open_api_repo()
    rows = repo.list_clients(tenant_id=tenant_id, limit=limit, offset=offset)
    return {"success": True, "data": [_client_public_view(r) for r in rows]}


@router.get("/clients/{client_id}")
def get_open_api_client(
    client_id: str,
    _current_user=require_role("Administrator"),
):
    repo = get_admin_open_api_repo()
    row = repo.get_client_by_id(client_id)
    if not row:
        raise HTTPException(status_code=404, detail="Open API client not found")
    return {"success": True, "data": _client_public_view(row)}


@router.post("/clients/{client_id}/rotate")
def rotate_open_api_client_key(
    client_id: str,
    _current_user=require_role("Administrator"),
):
    repo = get_admin_open_api_repo()
    existing = repo.get_client_by_id(client_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Open API client not found")
    raw_key, key_prefix, key_hash = generate_api_key()
    updated = repo.rotate_client_key(client_id, key_prefix=key_prefix, key_hash=key_hash)
    if not updated:
        raise HTTPException(status_code=404, detail="Open API client not found")
    return {
        "success": True,
        "data": {
            "client": _client_public_view(updated),
            "api_key": raw_key,
        },
    }


@router.post("/clients/{client_id}/revoke")
def revoke_open_api_client(
    client_id: str,
    _current_user=require_role("Administrator"),
):
    repo = get_admin_open_api_repo()
    updated = repo.revoke_client(client_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Open API client not found")
    return {"success": True, "data": _client_public_view(updated)}


@router.get("/audit-logs")
def list_open_api_audit_logs(
    client_id: str | None = Query(default=None, max_length=128),
    source_code: str | None = Query(default=None, max_length=64),
    request_id: str | None = Query(default=None, max_length=128),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _current_user=require_role("Administrator"),
):
    repo = get_admin_open_api_repo()
    rows = repo.list_audit_logs(
        client_id=client_id,
        source_code=source_code,
        request_id=request_id,
        limit=limit,
        offset=offset,
    )
    sanitized = [redact_sensitive_data(r) for r in rows]
    return {"success": True, "data": sanitized}


@router.get("/mappings")
def list_open_api_mappings(
    tenant_id: str | None = Query(default=None, max_length=128),
    resource_type: str | None = Query(default=None, pattern="^(asset|site|rack)$"),
    source_code: str | None = Query(default=None, max_length=64),
    external_id: str | None = Query(default=None, max_length=256),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _current_user=require_role("Administrator"),
):
    repo = get_admin_open_api_repo()
    rows = repo.list_mappings(
        tenant_id=tenant_id,
        resource_type=resource_type,
        source_code=source_code,
        external_id=external_id,
        limit=limit,
        offset=offset,
    )
    return {"success": True, "data": rows}


def _decode_json_object(value: Any, default: dict[str, Any]) -> dict[str, Any]:
    if value is None:
        return dict(default)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return dict(default)
        try:
            parsed = json.loads(raw)
        except Exception:
            return dict(default)
        return dict(parsed) if isinstance(parsed, Mapping) else dict(default)
    if isinstance(value, Mapping):
        return dict(value)
    return dict(default)


def _format_ts(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return str(value.isoformat())
    text = str(value).strip()
    return text or None


def _default_import_summary() -> dict[str, int]:
    return {
        "total": 0,
        "created": 0,
        "updated": 0,
        "unchanged": 0,
        "skipped": 0,
        "conflicts": 0,
        "invalid": 0,
        "failed": 0,
    }


def _import_job_admin_view(row: Any) -> dict[str, Any]:
    data = dict(row) if not isinstance(row, dict) else row
    summary = _decode_json_object(data.get("summary_json"), _default_import_summary())
    return {
        "batch_id": str(data.get("batch_id") or ""),
        "client_id": str(data.get("client_id") or ""),
        "tenant_id": str(data.get("tenant_id") or "tenant-default"),
        "source_code": str(data.get("source_code") or ""),
        "resource_type": str(data.get("resource_type") or ""),
        "operation": str(data.get("operation") or ""),
        "dry_run": bool(data.get("dry_run", False)),
        "status": str(data.get("status") or ""),
        "attempt": int(data.get("attempt") or 1),
        "on_conflict": str(data.get("on_conflict") or "update"),
        "enrollment_mode": str(data.get("enrollment_mode") or "inventory_only"),
        "summary": {k: int(summary.get(k) or 0) for k in _default_import_summary()},
        "created_at": _format_ts(data.get("created_at")),
        "started_at": _format_ts(data.get("started_at")),
        "finished_at": _format_ts(data.get("finished_at")),
    }


def _import_job_item_admin_view(row: Any) -> dict[str, Any]:
    data = dict(row) if not isinstance(row, dict) else row
    changes = _decode_json_object(data.get("changes_json"), {})
    return {
        "id": str(data.get("id") or ""),
        "batch_id": str(data.get("batch_id") or ""),
        "row": int(data.get("row_number") or data.get("row_index") or 0),
        "row_index": int(data.get("row_index") or 0),
        "external_id": str(data.get("external_id") or ""),
        "action": data.get("action"),
        "resource_public_id": data.get("resource_public_id"),
        "field": data.get("field"),
        "code": data.get("code"),
        "message": data.get("message"),
        "changes": redact_sensitive_data(changes),
        "stage_inventory": str(data.get("stage_inventory") or "pending"),
        "stage_identify": str(data.get("stage_identify") or "skipped"),
        "stage_monitor": str(data.get("stage_monitor") or "skipped"),
        "retryable": bool(data.get("retryable", False)),
    }


def _get_db_connection():
    from database.core import get_db_connection
    return get_db_connection()


@router.get("/import-jobs")
def list_open_api_import_jobs(
    tenant_id: str | None = Query(default=None, max_length=128),
    source_code: str | None = Query(default=None, max_length=64),
    resource_type: str | None = Query(default=None, pattern="^(asset|site|rack|tag)$"),
    status: str | None = Query(default=None, max_length=32),
    dry_run: bool | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _current_user=require_role("Administrator"),
):
    clauses: list[str] = ["1=1"]
    params: list[Any] = []
    if tenant_id:
        clauses.append("tenant_id = ?")
        params.append(tenant_id)
    if source_code:
        clauses.append("source_code = ?")
        params.append(source_code)
    if resource_type:
        clauses.append("resource_type = ?")
        params.append(resource_type)
    if status:
        clauses.append("status = ?")
        params.append(status)
    if dry_run is not None:
        clauses.append("dry_run = ?")
        params.append(bool(dry_run))
    where_sql = " AND ".join(clauses)
    params.extend([limit, offset])

    conn = _get_db_connection()
    try:
        rows = conn.execute(
            f"""
            SELECT * FROM open_api_import_jobs
            WHERE {where_sql}
            ORDER BY created_at DESC, batch_id DESC
            LIMIT ? OFFSET ?
            """,
            tuple(params),
        ).fetchall()
    finally:
        conn.close()
    return {"success": True, "data": [_import_job_admin_view(r) for r in rows]}


@router.get("/import-jobs/{batch_id}/items")
def list_open_api_import_job_items_admin(
    batch_id: str,
    action: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _current_user=require_role("Administrator"),
):
    conn = _get_db_connection()
    try:
        job_row = conn.execute(
            "SELECT * FROM open_api_import_jobs WHERE batch_id = ?",
            (batch_id,),
        ).fetchone()
        if job_row is None:
            raise HTTPException(status_code=404, detail="Open API import job not found")

        clauses = ["batch_id = ?"]
        params: list[Any] = [batch_id]
        if action:
            clauses.append("action = ?")
            params.append(action)
        where_sql = " AND ".join(clauses)
        params.extend([limit, offset])

        item_rows = conn.execute(
            f"""
            SELECT * FROM open_api_import_job_items
            WHERE {where_sql}
            ORDER BY row_index ASC, id ASC
            LIMIT ? OFFSET ?
            """,
            tuple(params),
        ).fetchall()
    finally:
        conn.close()

    return {
        "success": True,
        "data": {
            "job": _import_job_admin_view(job_row),
            "items": [_import_job_item_admin_view(r) for r in item_rows],
        },
    }
