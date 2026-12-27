"""m0393: Add descending created_at index on physical_assets for default list pagination."""
from __future__ import annotations

VERSION = 393
NAME = "physical_assets_created_at_index"


def upgrade(cursor, use_pg: bool = True) -> None:  # noqa: ARG001
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_physical_assets_created_at_desc "
        "ON physical_assets (created_at DESC)"
    )


def downgrade(cursor, use_pg: bool = True) -> None:  # noqa: ARG001
    cursor.execute("DROP INDEX IF EXISTS idx_physical_assets_created_at_desc")
