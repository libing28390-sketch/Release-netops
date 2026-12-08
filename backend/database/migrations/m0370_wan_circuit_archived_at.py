"""Separate removed circuits from temporarily disabled circuits."""

VERSION = 370
NAME = "wan_circuit_archived_at"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("WAN circuits require PostgreSQL")
    cursor.execute("ALTER TABLE wan_links ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ")
