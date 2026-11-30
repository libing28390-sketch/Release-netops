"""Add spatial_plans and spatial_layout_items tables for 2D/3D shared layouts."""

from __future__ import annotations

VERSION = 352
NAME = "spatial_plans_and_layouts"


def upgrade(cursor, use_pg: bool) -> None:
    del use_pg
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS spatial_plans (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant-default',
            site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
            location_id TEXT NULL UNIQUE REFERENCES locations(id) ON DELETE RESTRICT,
            plan_kind TEXT NOT NULL DEFAULT 'room' CHECK (
                plan_kind IN ('room', 'floor', 'campus')
            ),
            name TEXT NOT NULL,
            width_m DOUBLE PRECISION NOT NULL CHECK (width_m > 0),
            depth_m DOUBLE PRECISION NOT NULL CHECK (depth_m > 0),
            origin_x_m DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            origin_y_m DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            axis_convention TEXT NOT NULL DEFAULT 'right_forward_up',
            meters_per_px DOUBLE PRECISION NULL CHECK (
                meters_per_px IS NULL OR meters_per_px > 0
            ),
            rotation_deg DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            background_storage_key TEXT NOT NULL DEFAULT '',
            background_width_px INTEGER NULL CHECK (
                background_width_px IS NULL OR background_width_px > 0
            ),
            background_height_px INTEGER NULL CHECK (
                background_height_px IS NULL OR background_height_px > 0
            ),
            calibration_revision INTEGER NOT NULL DEFAULT 1,
            revision INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_spatial_plans_site ON spatial_plans(site_id, plan_kind)"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS spatial_layout_items (
            id TEXT PRIMARY KEY,
            plan_id TEXT NOT NULL REFERENCES spatial_plans(id) ON DELETE CASCADE,
            item_type TEXT NOT NULL CHECK (
                item_type IN (
                    'rack',
                    'odf',
                    'crac',
                    'pdu',
                    'ups',
                    'column',
                    'door',
                    'wall',
                    'hotspot',
                    'asset'
                )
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
            metadata_json TEXT NOT NULL DEFAULT '{}',
            revision INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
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
    # Never drop persisted spatial plans or layout tables on downgrade.
    del cursor, use_pg
    return None
