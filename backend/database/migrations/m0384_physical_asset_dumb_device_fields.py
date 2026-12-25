"""m0384: Add mac_address and physical_location columns to physical_assets for dumb/peripheral devices."""
from __future__ import annotations

VERSION = 384
NAME = "physical_asset_dumb_device_fields"


def upgrade(cursor, use_pg: bool = True) -> None:
    if use_pg:
        cursor.execute(
            "ALTER TABLE physical_assets ADD COLUMN IF NOT EXISTS mac_address TEXT NOT NULL DEFAULT ''"
        )
        cursor.execute(
            "ALTER TABLE physical_assets ADD COLUMN IF NOT EXISTS physical_location TEXT NOT NULL DEFAULT ''"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_physical_assets_mac ON physical_assets (mac_address) WHERE mac_address != ''"
        )
        return

    cols = {row[1] for row in cursor.execute("PRAGMA table_info(physical_assets)").fetchall()}
    if "mac_address" not in cols:
        cursor.execute("ALTER TABLE physical_assets ADD COLUMN mac_address TEXT NOT NULL DEFAULT ''")
    if "physical_location" not in cols:
        cursor.execute("ALTER TABLE physical_assets ADD COLUMN physical_location TEXT NOT NULL DEFAULT ''")
