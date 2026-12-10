"""Persist asset-import background enrichment jobs (code review #28).

The import endpoints commit the asset rows first and then continue SNMP
identification, hostname back-fill and LibreNMS enrollment in a FastAPI
background task.  ``asset_import_jobs`` records the lifecycle and progress of
that task so the UI can poll ``GET /api/assets/import-jobs/{batch_id}``.
"""

from __future__ import annotations

VERSION = 372
NAME = "asset_import_jobs"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("asset_import_jobs requires PostgreSQL")
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS asset_import_jobs (
            batch_id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant-default',
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending', 'running', 'completed', 'failed', 'interrupted')),
            total INTEGER NOT NULL DEFAULT 0,
            processed INTEGER NOT NULL DEFAULT 0,
            succeeded INTEGER NOT NULL DEFAULT 0,
            failed INTEGER NOT NULL DEFAULT 0,
            summary_json TEXT NOT NULL DEFAULT '{}',
            error TEXT,
            created_by TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            finished_at TIMESTAMPTZ
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS ix_asset_import_jobs_tenant_created "
        "ON asset_import_jobs (tenant_id, created_at DESC)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS ix_asset_import_jobs_active "
        "ON asset_import_jobs (status) WHERE status IN ('pending', 'running')"
    )


def downgrade(cursor, use_pg: bool) -> None:  # noqa: ARG001
    cursor.execute("DROP INDEX IF EXISTS ix_asset_import_jobs_active")
    cursor.execute("DROP INDEX IF EXISTS ix_asset_import_jobs_tenant_created")
    cursor.execute("DROP TABLE IF EXISTS asset_import_jobs")


__all__ = ["VERSION", "NAME", "upgrade", "downgrade"]
