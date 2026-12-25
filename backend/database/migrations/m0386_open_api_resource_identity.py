"""m0386: Public UUIDs, optimistic version columns, and unified external resource mappings."""
from __future__ import annotations

VERSION = 386
NAME = "open_api_resource_identity"

_RESOURCE_TABLES = (
    ("physical_assets", "uq_physical_assets_public_id", "ck_physical_assets_version_m0386"),
    ("sites", "uq_sites_public_id", "ck_sites_version_m0386"),
    ("racks", "uq_racks_public_id", "ck_racks_version_m0386"),
)


def upgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("open_api_resource_identity requires PostgreSQL")

    for table_name, uq_index_name, ck_version_name in _RESOURCE_TABLES:
        cursor.execute(
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS public_id UUID DEFAULT gen_random_uuid()"
        )
        cursor.execute(
            f"UPDATE {table_name} SET public_id = gen_random_uuid() WHERE public_id IS NULL"
        )
        cursor.execute(
            f"ALTER TABLE {table_name} ALTER COLUMN public_id SET DEFAULT gen_random_uuid()"
        )
        cursor.execute(
            f"ALTER TABLE {table_name} ALTER COLUMN public_id SET NOT NULL"
        )
        cursor.execute(
            f"CREATE UNIQUE INDEX IF NOT EXISTS {uq_index_name} ON {table_name} (public_id)"
        )

        cursor.execute(
            f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS version INTEGER NOT NULL DEFAULT 1"
        )
        cursor.execute(
            f"""
            DO $$
            BEGIN
                IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = '{ck_version_name}') THEN
                    ALTER TABLE {table_name}
                    ADD CONSTRAINT {ck_version_name} CHECK (version >= 1);
                END IF;
            END $$;
            """
        )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS external_resource_mappings (
            id                 TEXT PRIMARY KEY,
            tenant_id          TEXT NOT NULL,
            resource_type      TEXT NOT NULL
                               CHECK (resource_type IN ('asset', 'site', 'rack')),
            source_code        TEXT NOT NULL,
            external_id        TEXT NOT NULL,
            resource_public_id UUID NOT NULL,
            created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_synced_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            source_updated_at  TIMESTAMPTZ,
            CONSTRAINT uq_external_resource_mappings_key
                UNIQUE (tenant_id, resource_type, source_code, external_id)
        )
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_external_resource_mappings_resource
        ON external_resource_mappings (tenant_id, resource_type, resource_public_id)
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_external_resource_mappings_source
        ON external_resource_mappings (tenant_id, source_code, resource_type)
        """
    )


def downgrade(cursor, use_pg: bool = True) -> None:  # noqa: ARG001
    cursor.execute("DROP TABLE IF EXISTS external_resource_mappings")
    for table_name, uq_index_name, ck_version_name in _RESOURCE_TABLES:
        cursor.execute(f"DROP INDEX IF EXISTS {uq_index_name}")
        cursor.execute(f"ALTER TABLE {table_name} DROP CONSTRAINT IF EXISTS {ck_version_name}")
        cursor.execute(f"ALTER TABLE {table_name} DROP COLUMN IF EXISTS version")
        cursor.execute(f"ALTER TABLE {table_name} DROP COLUMN IF EXISTS public_id")


__all__ = ["VERSION", "NAME", "upgrade", "downgrade"]
