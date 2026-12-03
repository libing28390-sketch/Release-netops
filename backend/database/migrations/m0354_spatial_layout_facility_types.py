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


def downgrade(cursor, use_pg: bool) -> None:
    # Never narrow facility constraints on downgrade to avoid breaking persisted items.
    del cursor, use_pg
    return None
