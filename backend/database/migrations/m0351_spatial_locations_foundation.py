"""Add nestable spatial locations tree, backfill tracking, and rack location_id."""

from __future__ import annotations

VERSION = 351
NAME = "spatial_locations_foundation"


def _add_sqlite_column_if_missing(cursor, table: str, column: str, definition: str) -> None:
    cols = {str(row[1]) for row in cursor.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def upgrade(cursor, use_pg: bool) -> None:
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS locations (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant-default',
            site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
            parent_id TEXT NULL REFERENCES locations(id) ON DELETE RESTRICT,
            location_type TEXT NOT NULL CHECK (
                location_type IN (
                    'building',
                    'floor',
                    'server_room',
                    'telecom_closet',
                    'workshop',
                    'zone',
                    'column',
                    'outdoor',
                    'shaft',
                    'manhole'
                )
            ),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active' CHECK (
                status IN ('active', 'planned', 'decommissioned')
            ),
            revision INTEGER NOT NULL DEFAULT 1,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (site_id, code)
        )
        """
    )
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_locations_site_parent ON locations(site_id, parent_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_locations_tenant_site ON locations(tenant_id, site_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_locations_site_type ON locations(site_id, location_type)")

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS spatial_change_log (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant-default',
            site_id TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            actor_id TEXT NOT NULL DEFAULT '',
            action TEXT NOT NULL,
            before_json TEXT NOT NULL DEFAULT '{}',
            after_json TEXT NOT NULL DEFAULT '{}',
            revision INTEGER NOT NULL DEFAULT 1,
            occurred_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_spatial_change_log_entity "
        "ON spatial_change_log(entity_type, entity_id, occurred_at)"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS rack_location_backfill_records (
            rack_id TEXT PRIMARY KEY,
            site_id TEXT NOT NULL,
            status TEXT NOT NULL CHECK (
                status IN ('mapped', 'unassigned', 'ambiguous', 'manual_review')
            ),
            location_id TEXT NULL REFERENCES locations(id) ON DELETE SET NULL,
            source_datacenter TEXT NOT NULL DEFAULT '',
            source_floor TEXT NOT NULL DEFAULT '',
            source_room TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    if use_pg:
        cursor.execute(
            "ALTER TABLE racks ADD COLUMN IF NOT EXISTS location_id TEXT REFERENCES locations(id) ON DELETE RESTRICT"
        )
        cursor.execute(
            "ALTER TABLE racks ADD COLUMN IF NOT EXISTS mount_form TEXT NOT NULL DEFAULT 'floor_standing'"
        )
        cursor.execute(
            "ALTER TABLE racks ADD COLUMN IF NOT EXISTS ip_rating TEXT NOT NULL DEFAULT ''"
        )
    else:
        _add_sqlite_column_if_missing(cursor, "racks", "location_id", "TEXT")
        _add_sqlite_column_if_missing(cursor, "racks", "mount_form", "TEXT NOT NULL DEFAULT 'floor_standing'")
        _add_sqlite_column_if_missing(cursor, "racks", "ip_rating", "TEXT NOT NULL DEFAULT ''")

    cursor.execute("CREATE INDEX IF NOT EXISTS idx_racks_location_id ON racks(location_id)")


def downgrade(cursor, use_pg: bool) -> None:
    # Never drop persisted spatial location tables or racks extensions on downgrade.
    del cursor, use_pg
    return None
