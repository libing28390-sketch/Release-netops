"""Store the asset authorization scope used to generate each assistant reply."""

from __future__ import annotations


VERSION = 349
NAME = "ai_message_scope_fingerprint"


def upgrade(cursor, use_pg: bool) -> None:
    if use_pg:
        cursor.execute(
            "ALTER TABLE ai_messages ADD COLUMN IF NOT EXISTS authorization_scope_hash TEXT NOT NULL DEFAULT ''"
        )
        return

    cursor.execute("PRAGMA table_info(ai_messages)")
    columns = {str(row[1]) for row in cursor.fetchall()}
    if "authorization_scope_hash" not in columns:
        cursor.execute(
            "ALTER TABLE ai_messages ADD COLUMN authorization_scope_hash TEXT NOT NULL DEFAULT ''"
        )


def downgrade(cursor, use_pg: bool) -> None:
    del cursor, use_pg
    return None
