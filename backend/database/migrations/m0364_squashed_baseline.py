"""Consolidated squashed baseline marker (supersedes historical m0002..m0364)."""
from __future__ import annotations
VERSION = 364
NAME = "squashed_baseline"
LEGACY_NAMES = ("wan_service_schema_repair",)
SQUASHED_UP_TO = 364

def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("Schema migrations require PostgreSQL")
    from ..schema import ensure_schema_columns, ensure_schema_indexes
    ensure_schema_columns(cursor)
    ensure_schema_indexes(cursor)
