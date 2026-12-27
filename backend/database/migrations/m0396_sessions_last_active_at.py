"""m0396: Add last_active_at column to sessions for idle timeout tracking."""
from __future__ import annotations

VERSION = 396
NAME = "sessions_last_active_at"


def upgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("sessions_last_active_at requires PostgreSQL")

    cursor.execute("ALTER TABLE sessions ADD COLUMN IF NOT EXISTS last_active_at double precision")
    cursor.execute("UPDATE sessions SET last_active_at = created_at WHERE last_active_at IS NULL")


def downgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("sessions_last_active_at requires PostgreSQL")

    cursor.execute("ALTER TABLE sessions DROP COLUMN IF EXISTS last_active_at")
