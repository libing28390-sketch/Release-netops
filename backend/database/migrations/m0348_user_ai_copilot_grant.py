"""Add an explicit per-user grant for the read-only Copilot experience."""

from __future__ import annotations


VERSION = 348
NAME = "user_ai_copilot_grant"


def upgrade(cursor, use_pg: bool) -> None:
    if use_pg:
        cursor.execute(
            "ALTER TABLE users ADD COLUMN IF NOT EXISTS ai_copilot_enabled INTEGER NOT NULL DEFAULT 0"
        )
        return

    cursor.execute("PRAGMA table_info(users)")
    columns = {str(row[1]) for row in cursor.fetchall()}
    if "ai_copilot_enabled" not in columns:
        cursor.execute(
            "ALTER TABLE users ADD COLUMN ai_copilot_enabled INTEGER NOT NULL DEFAULT 0"
        )


def downgrade(cursor, use_pg: bool) -> None:
    del cursor, use_pg
    return None
