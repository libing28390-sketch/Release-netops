"""Expand spatial_layout_items.item_type CHECK constraint to include battery, fire, and console."""

from __future__ import annotations

VERSION = 354
NAME = "spatial_layout_facility_types"

ALLOWED_ITEM_TYPES = (
    "rack",
    "odf",
    "crac",
    "pdu",
    "ups",
    "battery",
    "column",
    "door",
    "wall",
    "fire",
    "console",
    "hotspot",
    "asset",
)


def upgrade(cursor, use_pg: bool) -> None:
    allowed_sql = ", ".join(f"'{t}'" for t in ALLOWED_ITEM_TYPES)

    if use_pg:
        cursor.execute(
            """
            SELECT conname
              FROM pg_constraint
             WHERE conrelid = 'spatial_layout_items'::regclass
               AND contype = 'c'
               AND pg_get_constraintdef(oid) LIKE '%item_type%'
            """
        )
        rows = cursor.fetchall() or []
        for row in rows:
            conname = row["conname"] if hasattr(row, "keys") else row[0]
            if conname:
                safe_name = str(conname).replace('"', '""')
                cursor.execute(
                    f'ALTER TABLE spatial_layout_items DROP CONSTRAINT IF EXISTS "{safe_name}"'
                )
        cursor.execute(
            f"""
            ALTER TABLE spatial_layout_items
            ADD CONSTRAINT ck_spatial_layout_items_item_type
            CHECK (item_type IN ({allowed_sql}))
            """
        )
        return

    # SQLite: inspect existing table DDL; rebuild table if any of the 3 new facility types is missing.
    cursor.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'spatial_layout_items'"
    )
    row = cursor.fetchone()
    if not row:
        return
    table_sql = str(row["sql"] if hasattr(row, "keys") else row[0] or "")
    if all(f"'{t}'" in table_sql for t in ("battery", "fire", "console")):
        return

    cursor.execute(
        f"""
        CREATE TABLE spatial_layout_items__v354 (
            id TEXT PRIMARY KEY,
            plan_id TEXT NOT NULL REFERENCES spatial_plans(id) ON DELETE CASCADE,
            item_type TEXT NOT NULL CHECK (
                item_type IN ({allowed_sql})
            ),
            label TEXT NOT NULL DEFAULT '',
            rack_id TEXT NULL REFERENCES racks(id) ON DELETE RESTRICT,
            asset_id TEXT NULL,
            odf_frame_id TEXT NULL,
            anchor_location_id TEXT NULL REFERENCES locations(id) ON DELETE RESTRICT,
            x_m DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            y_m DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            z_m DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            width_m DOUBLE PRECISION NOT NULL CHECK (width_m > 0),
            depth_m DOUBLE PRECISION NOT NULL CHECK (depth_m > 0),
            height_m DOUBLE PRECISION NOT NULL CHECK (height_m > 0),
            rotation_deg DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            mount_surface TEXT NOT NULL DEFAULT 'floor' CHECK (
                mount_surface IN ('floor', 'wall', 'pillar', 'ceiling', 'rack_mounted')
            ),
            is_authoritative INTEGER NOT NULL DEFAULT 1 CHECK (is_authoritative IN (0, 1)),
            metadata_json TEXT NOT NULL DEFAULT '{{}}',
            revision INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cursor.execute(
        """
        INSERT INTO spatial_layout_items__v354 (
            id, plan_id, item_type, label, rack_id, asset_id, odf_frame_id,
            anchor_location_id, x_m, y_m, z_m, width_m, depth_m, height_m,
            rotation_deg, mount_surface, is_authoritative, metadata_json,
            revision, created_at, updated_at
        )
        SELECT
            id, plan_id, item_type, label, rack_id, asset_id, odf_frame_id,
            anchor_location_id, x_m, y_m, z_m, width_m, depth_m, height_m,
            rotation_deg, mount_surface, is_authoritative, metadata_json,
            revision, created_at, updated_at
        FROM spatial_layout_items
        """
    )
    cursor.execute("DROP TABLE spatial_layout_items")
    cursor.execute("ALTER TABLE spatial_layout_items__v354 RENAME TO spatial_layout_items")
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_spatial_layout_items_plan ON spatial_layout_items(plan_id)"
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_spatial_layout_items_rack ON spatial_layout_items(rack_id)"
    )
    cursor.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_spatial_layout_items_auth_rack
        ON spatial_layout_items(rack_id)
        WHERE rack_id IS NOT NULL AND TRIM(rack_id) <> '' AND is_authoritative = 1
        """
    )


def downgrade(cursor, use_pg: bool) -> None:
    # Never narrow facility constraints on downgrade to avoid breaking persisted items.
    del cursor, use_pg
    return None
