"""m0385: Core Open API Phase 1 tables (clients, audit logs, idempotency keys)."""
from __future__ import annotations

VERSION = 385
NAME = "open_api_core"


def upgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("open_api_core requires PostgreSQL")

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS open_api_clients (
            id                TEXT PRIMARY KEY,
            public_id         UUID NOT NULL DEFAULT gen_random_uuid(),
            name              TEXT NOT NULL,
            tenant_id         TEXT NOT NULL DEFAULT 'tenant-default',
            source_code       TEXT NOT NULL,
            key_prefix        TEXT NOT NULL,
            key_hash          TEXT NOT NULL,
            scopes            JSONB NOT NULL DEFAULT '[]'::jsonb,
            allowed_site_ids  JSONB NOT NULL DEFAULT '[]'::jsonb,
            writable_fields   JSONB NOT NULL DEFAULT '[]'::jsonb,
            rate_limit_rpm    INTEGER NOT NULL DEFAULT 120 CHECK (rate_limit_rpm > 0),
            max_active_jobs   INTEGER NOT NULL DEFAULT 2 CHECK (max_active_jobs > 0),
            allowed_cidrs     JSONB NOT NULL DEFAULT '[]'::jsonb,
            is_active         BOOLEAN NOT NULL DEFAULT TRUE,
            expires_at        TIMESTAMPTZ,
            revoked_at        TIMESTAMPTZ,
            last_used_at      TIMESTAMPTZ,
            created_by        TEXT NOT NULL DEFAULT '',
            created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_open_api_clients_public_id UNIQUE (public_id),
            CONSTRAINT uq_open_api_clients_key_hash UNIQUE (key_hash)
        )
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_open_api_clients_tenant_source
        ON open_api_clients (tenant_id, source_code)
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_open_api_clients_key_prefix
        ON open_api_clients (key_prefix)
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS open_api_audit_logs (
            id          TEXT PRIMARY KEY,
            request_id  TEXT NOT NULL,
            client_id   TEXT,
            tenant_id   TEXT NOT NULL DEFAULT '',
            source_code TEXT NOT NULL DEFAULT '',
            method      TEXT NOT NULL,
            path        TEXT NOT NULL,
            action      TEXT NOT NULL DEFAULT '',
            target_type TEXT NOT NULL DEFAULT '',
            target_id   TEXT NOT NULL DEFAULT '',
            status_code INTEGER NOT NULL,
            result      TEXT NOT NULL DEFAULT '',
            diff_json   JSONB NOT NULL DEFAULT '{}'::jsonb,
            ip_address  TEXT NOT NULL DEFAULT '',
            created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_open_api_audit_logs_client_created
        ON open_api_audit_logs (client_id, created_at DESC)
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_open_api_audit_logs_tenant_created
        ON open_api_audit_logs (tenant_id, created_at DESC)
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_open_api_audit_logs_request_id
        ON open_api_audit_logs (request_id)
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS open_api_idempotency_keys (
            id                 TEXT PRIMARY KEY,
            client_id          TEXT NOT NULL REFERENCES open_api_clients(id) ON DELETE CASCADE,
            operation          TEXT NOT NULL,
            idempotency_key    TEXT NOT NULL,
            request_hash       TEXT NOT NULL,
            status             TEXT NOT NULL DEFAULT 'in_flight'
                               CHECK (status IN ('in_flight', 'completed')),
            response_status    INTEGER,
            response_body_json JSONB,
            batch_id           TEXT,
            created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            expires_at         TIMESTAMPTZ NOT NULL,
            CONSTRAINT uq_open_api_idempotency_client_op_key
                UNIQUE (client_id, operation, idempotency_key)
        )
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_open_api_idempotency_expires_at
        ON open_api_idempotency_keys (expires_at)
        """
    )


def downgrade(cursor, use_pg: bool = True) -> None:  # noqa: ARG001
    cursor.execute("DROP TABLE IF EXISTS open_api_idempotency_keys")
    cursor.execute("DROP TABLE IF EXISTS open_api_audit_logs")
    cursor.execute("DROP TABLE IF EXISTS open_api_clients")


__all__ = ["VERSION", "NAME", "upgrade", "downgrade"]
