"""m0387: Persistent async import jobs and item-level stage tracking for Nexora Open API v1."""
from __future__ import annotations

VERSION = 387
NAME = "open_api_import_jobs"


def upgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("open_api_import_jobs requires PostgreSQL")

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS open_api_import_jobs (
            batch_id         TEXT PRIMARY KEY,
            tenant_id        TEXT NOT NULL,
            client_id        TEXT NOT NULL REFERENCES open_api_clients(id) ON DELETE CASCADE,
            source_code      TEXT NOT NULL,
            resource_type    TEXT NOT NULL
                             CHECK (resource_type IN ('asset', 'site', 'rack', 'tag')),
            dry_run          BOOLEAN NOT NULL DEFAULT FALSE,
            on_conflict      TEXT NOT NULL DEFAULT 'update'
                             CHECK (on_conflict IN ('update', 'skip')),
            enrollment_mode  TEXT NOT NULL DEFAULT 'inventory_only'
                             CHECK (enrollment_mode IN ('inventory_only', 'identify', 'monitor')),
            auto_create_tags BOOLEAN NOT NULL DEFAULT FALSE,
            attempt          INTEGER NOT NULL DEFAULT 1 CHECK (attempt >= 1),
            status           TEXT NOT NULL DEFAULT 'queued'
                             CHECK (status IN ('queued', 'running', 'completed', 'partial_failed', 'failed')),
            summary_json     JSONB NOT NULL DEFAULT '{"total":0,"created":0,"updated":0,"unchanged":0,"skipped":0,"conflicts":0,"invalid":0,"failed":0}'::jsonb,
            created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            started_at       TIMESTAMPTZ,
            finished_at      TIMESTAMPTZ,
            lease_owner      TEXT,
            lease_expires_at TIMESTAMPTZ,
            expires_at       TIMESTAMPTZ NOT NULL
        )
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_open_api_import_jobs_client_status
        ON open_api_import_jobs (client_id, status)
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_open_api_import_jobs_status_lease
        ON open_api_import_jobs (status, lease_expires_at, created_at)
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_open_api_import_jobs_tenant_created
        ON open_api_import_jobs (tenant_id, created_at DESC)
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_open_api_import_jobs_expires_at
        ON open_api_import_jobs (expires_at)
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS open_api_import_job_items (
            id                 TEXT PRIMARY KEY,
            batch_id           TEXT NOT NULL REFERENCES open_api_import_jobs(batch_id) ON DELETE CASCADE,
            attempt            INTEGER NOT NULL DEFAULT 1 CHECK (attempt >= 1),
            row_index          INTEGER NOT NULL CHECK (row_index >= 0),
            external_id        TEXT NOT NULL DEFAULT '',
            payload_json       JSONB NOT NULL DEFAULT '{}'::jsonb,
            action             TEXT
                               CHECK (action IS NULL OR action IN ('create', 'update', 'unchanged', 'skip', 'conflict', 'invalid', 'failed')),
            resource_public_id TEXT,
            field              TEXT,
            code               TEXT,
            message            TEXT,
            changes_json       JSONB NOT NULL DEFAULT '{}'::jsonb,
            stage_inventory    TEXT NOT NULL DEFAULT 'pending'
                               CHECK (stage_inventory IN ('pending', 'succeeded', 'skipped', 'failed')),
            stage_identify     TEXT NOT NULL DEFAULT 'skipped'
                               CHECK (stage_identify IN ('pending', 'succeeded', 'skipped', 'failed')),
            stage_monitor      TEXT NOT NULL DEFAULT 'skipped'
                               CHECK (stage_monitor IN ('pending', 'succeeded', 'skipped', 'failed')),
            retryable          BOOLEAN NOT NULL DEFAULT FALSE,
            created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            CONSTRAINT uq_open_api_import_job_items_batch_row
                UNIQUE (batch_id, row_index)
        )
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_open_api_import_job_items_batch_row
        ON open_api_import_job_items (batch_id, row_index)
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_open_api_import_job_items_batch_action
        ON open_api_import_job_items (batch_id, action, row_index)
        """
    )


def downgrade(cursor, use_pg: bool = True) -> None:  # noqa: ARG001
    cursor.execute("DROP TABLE IF EXISTS open_api_import_job_items")
    cursor.execute("DROP TABLE IF EXISTS open_api_import_jobs")


__all__ = ["VERSION", "NAME", "upgrade", "downgrade"]
