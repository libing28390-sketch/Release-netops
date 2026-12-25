"""Repository layer for Nexora Open Platform Phase 1 (PR-01 / PR-02).

Provides CRUD and lookup helpers for:
- ``open_api_clients``
- ``open_api_audit_logs``
- ``external_resource_mappings``
- ``open_api_idempotency_keys``
- ``public_id`` / ``version`` lookups on ``physical_assets``, ``sites``, and ``racks``
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from database.core import get_db_connection

DEFAULT_IDEMPOTENCY_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days per v1.1 plan

_RESOURCE_TABLE_MAP: dict[str, str] = {
    "asset": "physical_assets",
    "site": "sites",
    "rack": "racks",
}

_CLIENT_UPDATABLE_FIELDS = frozenset(
    {
        "name",
        "scopes",
        "allowed_site_ids",
        "writable_fields",
        "rate_limit_rpm",
        "max_active_jobs",
        "allowed_cidrs",
        "is_active",
        "expires_at",
    }
)

_CLIENT_JSONB_FIELDS = frozenset(
    {"scopes", "allowed_site_ids", "writable_fields", "allowed_cidrs"}
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_uuid(value: str | uuid.UUID) -> str:
    return str(uuid.UUID(str(value)))


def _encode_jsonb(value: Any, default: Any) -> str:
    payload = default if value is None else value
    if isinstance(payload, str):
        # Validate JSON string before casting to jsonb.
        json.loads(payload)
        return payload
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _decode_jsonb(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return default
    return value


def _serialize_client_row(row: Any) -> dict[str, Any]:
    data = dict(row)
    if data.get("public_id") is not None:
        data["public_id"] = str(data["public_id"])
    for field in _CLIENT_JSONB_FIELDS:
        data[field] = _decode_jsonb(data.get(field), [])
    data["is_active"] = bool(data.get("is_active", False))
    return data


def _serialize_audit_row(row: Any) -> dict[str, Any]:
    data = dict(row)
    data["diff_json"] = _decode_jsonb(data.get("diff_json"), {})
    return data


def _serialize_mapping_row(row: Any) -> dict[str, Any]:
    data = dict(row)
    if data.get("resource_public_id") is not None:
        data["resource_public_id"] = str(data["resource_public_id"])
    return data


def _serialize_idempotency_row(row: Any) -> dict[str, Any]:
    data = dict(row)
    if data.get("response_body_json") is not None:
        data["response_body_json"] = _decode_jsonb(data.get("response_body_json"), None)
    return data


def _validate_resource_type(resource_type: str) -> str:
    table = _RESOURCE_TABLE_MAP.get(resource_type)
    if not table:
        raise ValueError(
            f"Unsupported resource_type {resource_type!r}; expected one of {sorted(_RESOURCE_TABLE_MAP)}"
        )
    return table


class OpenApiRepository:
    """Data access layer for Open Platform tables.

    When ``conn`` is supplied, operations participate in the caller's transaction
    (the repository will not commit or close ``conn``). When ``conn`` is ``None``,
    each method acquires a connection from the pool, commits writes, rolls back on
    failure, and closes the connection.
    """

    def __init__(self, conn=None):
        self._conn = conn
        self._owns_conn = conn is None

    def _get_conn(self):
        if self._conn is not None:
            return self._conn
        return get_db_connection()

    def _finish(self, conn, *, commit: bool = False) -> None:
        if commit and self._owns_conn:
            conn.commit()

    def _rollback_if_owned(self, conn) -> None:
        if self._owns_conn:
            try:
                conn.rollback()
            except Exception:
                pass

    def _close_if_owned(self, conn) -> None:
        if self._owns_conn and conn is not None:
            conn.close()

    # ------------------------------------------------------------------
    # open_api_clients
    # ------------------------------------------------------------------

    def create_client(
        self,
        *,
        name: str,
        tenant_id: str,
        source_code: str,
        key_prefix: str,
        key_hash: str,
        scopes: list[str] | None = None,
        allowed_site_ids: list[str] | None = None,
        writable_fields: list[str] | None = None,
        rate_limit_rpm: int = 120,
        max_active_jobs: int = 2,
        allowed_cidrs: list[str] | None = None,
        is_active: bool = True,
        expires_at: datetime | str | None = None,
        created_by: str = "",
        client_id: str | None = None,
        public_id: str | uuid.UUID | None = None,
    ) -> dict[str, Any]:
        cid = client_id or f"oac_{uuid.uuid4().hex}"
        pub_id = _normalize_uuid(public_id) if public_id is not None else str(uuid.uuid4())
        conn = self._get_conn()
        try:
            row = conn.execute(
                """
                INSERT INTO open_api_clients (
                    id, public_id, name, tenant_id, source_code, key_prefix, key_hash,
                    scopes, allowed_site_ids, writable_fields,
                    rate_limit_rpm, max_active_jobs, allowed_cidrs,
                    is_active, expires_at, created_by
                ) VALUES (
                    ?, ?::uuid, ?, ?, ?, ?, ?,
                    ?::jsonb, ?::jsonb, ?::jsonb,
                    ?, ?, ?::jsonb,
                    ?, ?, ?
                )
                RETURNING *
                """,
                (
                    cid,
                    pub_id,
                    name,
                    tenant_id,
                    source_code,
                    key_prefix,
                    key_hash,
                    _encode_jsonb(scopes, []),
                    _encode_jsonb(allowed_site_ids, []),
                    _encode_jsonb(writable_fields, []),
                    int(rate_limit_rpm),
                    int(max_active_jobs),
                    _encode_jsonb(allowed_cidrs, []),
                    bool(is_active),
                    expires_at,
                    created_by,
                ),
            ).fetchone()
            self._finish(conn, commit=True)
            return _serialize_client_row(row)
        except Exception:
            self._rollback_if_owned(conn)
            raise
        finally:
            self._close_if_owned(conn)

    def get_client_by_id(self, client_id: str) -> dict[str, Any] | None:
        conn = self._get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM open_api_clients WHERE id = ?",
                (client_id,),
            ).fetchone()
            return _serialize_client_row(row) if row else None
        finally:
            self._close_if_owned(conn)

    def get_client_by_public_id(self, public_id: str | uuid.UUID) -> dict[str, Any] | None:
        pub_id = _normalize_uuid(public_id)
        conn = self._get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM open_api_clients WHERE public_id = ?::uuid",
                (pub_id,),
            ).fetchone()
            return _serialize_client_row(row) if row else None
        finally:
            self._close_if_owned(conn)

    def get_client_by_key_hash(self, key_hash: str) -> dict[str, Any] | None:
        conn = self._get_conn()
        try:
            row = conn.execute(
                "SELECT * FROM open_api_clients WHERE key_hash = ?",
                (key_hash,),
            ).fetchone()
            return _serialize_client_row(row) if row else None
        finally:
            self._close_if_owned(conn)

    def list_clients(
        self,
        *,
        tenant_id: str | None = None,
        source_code: str | None = None,
        include_revoked: bool = True,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if tenant_id is not None:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)
        if source_code is not None:
            clauses.append("source_code = ?")
            params.append(source_code)
        if not include_revoked:
            clauses.append("revoked_at IS NULL")
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([int(limit), int(offset)])
        conn = self._get_conn()
        try:
            rows = conn.execute(
                f"SELECT * FROM open_api_clients{where_sql} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                tuple(params),
            ).fetchall()
            return [_serialize_client_row(r) for r in rows]
        finally:
            self._close_if_owned(conn)

    def update_client(self, client_id: str, **fields: Any) -> dict[str, Any] | None:
        unknown = set(fields) - _CLIENT_UPDATABLE_FIELDS
        if unknown:
            raise ValueError(f"Unsupported open_api_clients update fields: {sorted(unknown)}")
        if not fields:
            return self.get_client_by_id(client_id)

        assignments: list[str] = []
        params: list[Any] = []
        for col, val in fields.items():
            if col in _CLIENT_JSONB_FIELDS:
                assignments.append(f"{col} = ?::jsonb")
                params.append(_encode_jsonb(val, []))
            else:
                assignments.append(f"{col} = ?")
                params.append(val)
        assignments.append("updated_at = NOW()")
        params.append(client_id)

        conn = self._get_conn()
        try:
            row = conn.execute(
                f"UPDATE open_api_clients SET {', '.join(assignments)} WHERE id = ? RETURNING *",
                tuple(params),
            ).fetchone()
            self._finish(conn, commit=True)
            return _serialize_client_row(row) if row else None
        except Exception:
            self._rollback_if_owned(conn)
            raise
        finally:
            self._close_if_owned(conn)

    def rotate_client_key(
        self,
        client_id: str,
        *,
        key_prefix: str,
        key_hash: str,
        expires_at: datetime | str | None = None,
    ) -> dict[str, Any] | None:
        conn = self._get_conn()
        try:
            row = conn.execute(
                """
                UPDATE open_api_clients
                SET key_prefix = ?,
                    key_hash = ?,
                    expires_at = ?,
                    revoked_at = NULL,
                    is_active = TRUE,
                    updated_at = NOW()
                WHERE id = ?
                RETURNING *
                """,
                (key_prefix, key_hash, expires_at, client_id),
            ).fetchone()
            self._finish(conn, commit=True)
            return _serialize_client_row(row) if row else None
        except Exception:
            self._rollback_if_owned(conn)
            raise
        finally:
            self._close_if_owned(conn)

    def revoke_client(
        self,
        client_id: str,
        *,
        revoked_at: datetime | str | None = None,
    ) -> dict[str, Any] | None:
        ts = revoked_at or _utc_now()
        conn = self._get_conn()
        try:
            row = conn.execute(
                """
                UPDATE open_api_clients
                SET is_active = FALSE,
                    revoked_at = COALESCE(revoked_at, ?),
                    updated_at = NOW()
                WHERE id = ?
                RETURNING *
                """,
                (ts, client_id),
            ).fetchone()
            self._finish(conn, commit=True)
            return _serialize_client_row(row) if row else None
        except Exception:
            self._rollback_if_owned(conn)
            raise
        finally:
            self._close_if_owned(conn)

    def touch_client_last_used(
        self,
        client_id: str,
        *,
        used_at: datetime | str | None = None,
    ) -> bool:
        ts = used_at or _utc_now()
        conn = self._get_conn()
        try:
            cur = conn.execute(
                "UPDATE open_api_clients SET last_used_at = ? WHERE id = ?",
                (ts, client_id),
            )
            self._finish(conn, commit=True)
            return bool(cur.rowcount)
        except Exception:
            self._rollback_if_owned(conn)
            raise
        finally:
            self._close_if_owned(conn)

    # ------------------------------------------------------------------
    # open_api_audit_logs
    # ------------------------------------------------------------------

    def create_audit_log(
        self,
        *,
        request_id: str,
        method: str,
        path: str,
        status_code: int,
        client_id: str | None = None,
        tenant_id: str = "",
        source_code: str = "",
        action: str = "",
        target_type: str = "",
        target_id: str = "",
        result: str = "",
        diff_json: dict[str, Any] | list[Any] | None = None,
        ip_address: str = "",
        log_id: str | None = None,
    ) -> dict[str, Any]:
        lid = log_id or f"oal_{uuid.uuid4().hex}"
        conn = self._get_conn()
        try:
            row = conn.execute(
                """
                INSERT INTO open_api_audit_logs (
                    id, request_id, client_id, tenant_id, source_code,
                    method, path, action, target_type, target_id,
                    status_code, result, diff_json, ip_address
                ) VALUES (
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?::jsonb, ?
                )
                RETURNING *
                """,
                (
                    lid,
                    request_id,
                    client_id,
                    tenant_id,
                    source_code,
                    method,
                    path,
                    action,
                    target_type,
                    target_id,
                    int(status_code),
                    result,
                    _encode_jsonb(diff_json, {}),
                    ip_address,
                ),
            ).fetchone()
            self._finish(conn, commit=True)
            return _serialize_audit_row(row)
        except Exception:
            self._rollback_if_owned(conn)
            raise
        finally:
            self._close_if_owned(conn)

    def list_audit_logs(
        self,
        *,
        tenant_id: str | None = None,
        client_id: str | None = None,
        request_id: str | None = None,
        action: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if tenant_id is not None:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)
        if client_id is not None:
            clauses.append("client_id = ?")
            params.append(client_id)
        if request_id is not None:
            clauses.append("request_id = ?")
            params.append(request_id)
        if action is not None:
            clauses.append("action = ?")
            params.append(action)
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([int(limit), int(offset)])
        conn = self._get_conn()
        try:
            rows = conn.execute(
                f"SELECT * FROM open_api_audit_logs{where_sql} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                tuple(params),
            ).fetchall()
            return [_serialize_audit_row(r) for r in rows]
        finally:
            self._close_if_owned(conn)

    # ------------------------------------------------------------------
    # external_resource_mappings
    # ------------------------------------------------------------------

    def create_mapping(
        self,
        *,
        tenant_id: str,
        resource_type: str,
        source_code: str,
        external_id: str,
        resource_public_id: str | uuid.UUID,
        source_updated_at: datetime | str | None = None,
        mapping_id: str | None = None,
    ) -> dict[str, Any]:
        _validate_resource_type(resource_type)
        mid = mapping_id or f"erm_{uuid.uuid4().hex}"
        pub_id = _normalize_uuid(resource_public_id)
        conn = self._get_conn()
        try:
            row = conn.execute(
                """
                INSERT INTO external_resource_mappings (
                    id, tenant_id, resource_type, source_code, external_id,
                    resource_public_id, source_updated_at
                ) VALUES (?, ?, ?, ?, ?, ?::uuid, ?)
                RETURNING *
                """,
                (mid, tenant_id, resource_type, source_code, external_id, pub_id, source_updated_at),
            ).fetchone()
            self._finish(conn, commit=True)
            return _serialize_mapping_row(row)
        except Exception:
            self._rollback_if_owned(conn)
            raise
        finally:
            self._close_if_owned(conn)

    def upsert_mapping(
        self,
        *,
        tenant_id: str,
        resource_type: str,
        source_code: str,
        external_id: str,
        resource_public_id: str | uuid.UUID,
        source_updated_at: datetime | str | None = None,
        mapping_id: str | None = None,
    ) -> dict[str, Any]:
        _validate_resource_type(resource_type)
        mid = mapping_id or f"erm_{uuid.uuid4().hex}"
        pub_id = _normalize_uuid(resource_public_id)
        conn = self._get_conn()
        try:
            row = conn.execute(
                """
                INSERT INTO external_resource_mappings (
                    id, tenant_id, resource_type, source_code, external_id,
                    resource_public_id, source_updated_at
                ) VALUES (?, ?, ?, ?, ?, ?::uuid, ?)
                ON CONFLICT (tenant_id, resource_type, source_code, external_id)
                DO UPDATE SET
                    resource_public_id = EXCLUDED.resource_public_id,
                    last_synced_at = NOW(),
                    source_updated_at = COALESCE(
                        EXCLUDED.source_updated_at,
                        external_resource_mappings.source_updated_at
                    )
                RETURNING *
                """,
                (mid, tenant_id, resource_type, source_code, external_id, pub_id, source_updated_at),
            ).fetchone()
            self._finish(conn, commit=True)
            return _serialize_mapping_row(row)
        except Exception:
            self._rollback_if_owned(conn)
            raise
        finally:
            self._close_if_owned(conn)

    def get_mapping(
        self,
        *,
        tenant_id: str,
        resource_type: str,
        source_code: str,
        external_id: str,
    ) -> dict[str, Any] | None:
        _validate_resource_type(resource_type)
        conn = self._get_conn()
        try:
            row = conn.execute(
                """
                SELECT * FROM external_resource_mappings
                WHERE tenant_id = ?
                  AND resource_type = ?
                  AND source_code = ?
                  AND external_id = ?
                """,
                (tenant_id, resource_type, source_code, external_id),
            ).fetchone()
            return _serialize_mapping_row(row) if row else None
        finally:
            self._close_if_owned(conn)

    def list_mappings_for_resource(
        self,
        *,
        tenant_id: str,
        resource_type: str,
        resource_public_id: str | uuid.UUID,
    ) -> list[dict[str, Any]]:
        _validate_resource_type(resource_type)
        pub_id = _normalize_uuid(resource_public_id)
        conn = self._get_conn()
        try:
            rows = conn.execute(
                """
                SELECT * FROM external_resource_mappings
                WHERE tenant_id = ?
                  AND resource_type = ?
                  AND resource_public_id = ?::uuid
                ORDER BY created_at ASC, id ASC
                """,
                (tenant_id, resource_type, pub_id),
            ).fetchall()
            return [_serialize_mapping_row(r) for r in rows]
        finally:
            self._close_if_owned(conn)

    def list_mappings(
        self,
        *,
        tenant_id: str | None = None,
        resource_type: str | None = None,
        source_code: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if tenant_id is not None:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)
        if resource_type is not None:
            _validate_resource_type(resource_type)
            clauses.append("resource_type = ?")
            params.append(resource_type)
        if source_code is not None:
            clauses.append("source_code = ?")
            params.append(source_code)
        where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.extend([int(limit), int(offset)])
        conn = self._get_conn()
        try:
            rows = conn.execute(
                f"SELECT * FROM external_resource_mappings{where_sql} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
                tuple(params),
            ).fetchall()
            return [_serialize_mapping_row(r) for r in rows]
        finally:
            self._close_if_owned(conn)

    def delete_mapping(self, mapping_id: str) -> bool:
        conn = self._get_conn()
        try:
            cur = conn.execute(
                "DELETE FROM external_resource_mappings WHERE id = ?",
                (mapping_id,),
            )
            self._finish(conn, commit=True)
            return bool(cur.rowcount)
        except Exception:
            self._rollback_if_owned(conn)
            raise
        finally:
            self._close_if_owned(conn)

    # ------------------------------------------------------------------
    # open_api_idempotency_keys
    # ------------------------------------------------------------------

    def acquire_idempotency_key(
        self,
        *,
        client_id: str,
        operation: str,
        idempotency_key: str,
        request_hash: str,
        expires_at: datetime | None = None,
        ttl_seconds: int = DEFAULT_IDEMPOTENCY_TTL_SECONDS,
        batch_id: str | None = None,
        key_id: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Atomically acquire an idempotency slot.

        Returns ``(outcome, record)`` where ``outcome`` is one of:
        - ``"acquired"``: new ``in_flight`` row inserted; caller should execute work.
        - ``"replay"``: completed row exists with matching ``request_hash``.
        - ``"in_flight"``: active ``in_flight`` row exists with matching ``request_hash``.
        - ``"payload_mismatch"``: active row exists with a different ``request_hash``.
        """
        now = _utc_now()
        exp = expires_at or (now + timedelta(seconds=int(ttl_seconds)))
        kid = key_id or f"oik_{uuid.uuid4().hex}"
        conn = self._get_conn()
        try:
            # Remove an expired row for the exact key before attempting insert.
            conn.execute(
                """
                DELETE FROM open_api_idempotency_keys
                WHERE client_id = ?
                  AND operation = ?
                  AND idempotency_key = ?
                  AND expires_at <= ?
                """,
                (client_id, operation, idempotency_key, now),
            )
            inserted = conn.execute(
                """
                INSERT INTO open_api_idempotency_keys (
                    id, client_id, operation, idempotency_key,
                    request_hash, status, batch_id, expires_at
                ) VALUES (?, ?, ?, ?, ?, 'in_flight', ?, ?)
                ON CONFLICT (client_id, operation, idempotency_key) DO NOTHING
                RETURNING *
                """,
                (kid, client_id, operation, idempotency_key, request_hash, batch_id, exp),
            ).fetchone()
            if inserted is not None:
                self._finish(conn, commit=True)
                return "acquired", _serialize_idempotency_row(inserted)

            existing_row = conn.execute(
                """
                SELECT * FROM open_api_idempotency_keys
                WHERE client_id = ?
                  AND operation = ?
                  AND idempotency_key = ?
                """,
                (client_id, operation, idempotency_key),
            ).fetchone()
            self._finish(conn, commit=True)
            if existing_row is None:
                raise RuntimeError("Idempotency key conflict detected but existing record disappeared")
            existing = _serialize_idempotency_row(existing_row)
            if existing["request_hash"] != request_hash:
                return "payload_mismatch", existing
            if existing["status"] == "completed":
                return "replay", existing
            return "in_flight", existing
        except Exception:
            self._rollback_if_owned(conn)
            raise
        finally:
            self._close_if_owned(conn)

    def get_idempotency_key(
        self,
        *,
        client_id: str,
        operation: str,
        idempotency_key: str,
    ) -> dict[str, Any] | None:
        conn = self._get_conn()
        try:
            row = conn.execute(
                """
                SELECT * FROM open_api_idempotency_keys
                WHERE client_id = ?
                  AND operation = ?
                  AND idempotency_key = ?
                """,
                (client_id, operation, idempotency_key),
            ).fetchone()
            return _serialize_idempotency_row(row) if row else None
        finally:
            self._close_if_owned(conn)

    def complete_idempotency_key(
        self,
        *,
        client_id: str,
        operation: str,
        idempotency_key: str,
        response_status: int,
        response_body_json: dict[str, Any] | list[Any] | None = None,
        batch_id: str | None = None,
    ) -> dict[str, Any] | None:
        body_encoded = (
            _encode_jsonb(response_body_json, {})
            if response_body_json is not None
            else None
        )
        conn = self._get_conn()
        try:
            row = conn.execute(
                """
                UPDATE open_api_idempotency_keys
                SET status = 'completed',
                    response_status = ?,
                    response_body_json = CASE WHEN ? IS NULL THEN response_body_json ELSE ?::jsonb END,
                    batch_id = COALESCE(?, batch_id)
                WHERE client_id = ?
                  AND operation = ?
                  AND idempotency_key = ?
                RETURNING *
                """,
                (
                    int(response_status),
                    body_encoded,
                    body_encoded,
                    batch_id,
                    client_id,
                    operation,
                    idempotency_key,
                ),
            ).fetchone()
            self._finish(conn, commit=True)
            return _serialize_idempotency_row(row) if row else None
        except Exception:
            self._rollback_if_owned(conn)
            raise
        finally:
            self._close_if_owned(conn)

    def release_idempotency_key(
        self,
        *,
        client_id: str,
        operation: str,
        idempotency_key: str,
    ) -> bool:
        """Delete an ``in_flight`` key (e.g. when validation/dispatch fails before commit)."""
        conn = self._get_conn()
        try:
            cur = conn.execute(
                """
                DELETE FROM open_api_idempotency_keys
                WHERE client_id = ?
                  AND operation = ?
                  AND idempotency_key = ?
                  AND status = 'in_flight'
                """,
                (client_id, operation, idempotency_key),
            )
            self._finish(conn, commit=True)
            return bool(cur.rowcount)
        except Exception:
            self._rollback_if_owned(conn)
            raise
        finally:
            self._close_if_owned(conn)

    def purge_expired_idempotency_keys(self, *, now: datetime | None = None) -> int:
        cutoff = now or _utc_now()
        conn = self._get_conn()
        try:
            cur = conn.execute(
                "DELETE FROM open_api_idempotency_keys WHERE expires_at <= ?",
                (cutoff,),
            )
            self._finish(conn, commit=True)
            return int(cur.rowcount or 0)
        except Exception:
            self._rollback_if_owned(conn)
            raise
        finally:
            self._close_if_owned(conn)

    # ------------------------------------------------------------------
    # Resource public_id / version helpers (physical_assets, sites, racks)
    # ------------------------------------------------------------------

    def get_resource_identity(
        self,
        resource_type: str,
        *,
        internal_id: str | None = None,
        public_id: str | uuid.UUID | None = None,
    ) -> dict[str, Any] | None:
        table = _validate_resource_type(resource_type)
        if (internal_id is None) == (public_id is None):
            raise ValueError("Provide exactly one of internal_id or public_id")
        conn = self._get_conn()
        try:
            if internal_id is not None:
                row = conn.execute(
                    f"SELECT id, public_id, version FROM {table} WHERE id = ?",
                    (internal_id,),
                ).fetchone()
            else:
                pub_id = _normalize_uuid(public_id)  # type: ignore[arg-type]
                row = conn.execute(
                    f"SELECT id, public_id, version FROM {table} WHERE public_id = ?::uuid",
                    (pub_id,),
                ).fetchone()
            if not row:
                return None
            return {
                "id": str(row["id"]),
                "public_id": str(row["public_id"]),
                "version": int(row["version"]),
            }
        finally:
            self._close_if_owned(conn)

    def bump_resource_version(
        self,
        resource_type: str,
        *,
        public_id: str | uuid.UUID,
        expected_version: int,
    ) -> int | None:
        """Atomically increment ``version`` if ``version == expected_version``.

        Returns the new version integer on success, or ``None`` if not found or
        version mismatched (optimistic concurrency conflict).
        """
        table = _validate_resource_type(resource_type)
        pub_id = _normalize_uuid(public_id)
        conn = self._get_conn()
        try:
            row = conn.execute(
                f"""
                UPDATE {table}
                SET version = version + 1
                WHERE public_id = ?::uuid AND version = ?
                RETURNING version
                """,
                (pub_id, int(expected_version)),
            ).fetchone()
            self._finish(conn, commit=True)
            return int(row["version"]) if row else None
        except Exception:
            self._rollback_if_owned(conn)
            raise
        finally:
            self._close_if_owned(conn)


__all__ = [
    "DEFAULT_IDEMPOTENCY_TTL_SECONDS",
    "OpenApiRepository",
]
