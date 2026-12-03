"""Store the asset authorization scope used to generate each assistant reply."""

from __future__ import annotations


VERSION = 349
NAME = "ai_message_scope_fingerprint"


def upgrade(cursor, use_pg: bool) -> None:
    cursor.execute(
        "ALTER TABLE ai_messages ADD COLUMN IF NOT EXISTS authorization_scope_hash TEXT NOT NULL DEFAULT ''"
    )


def downgrade(cursor, use_pg: bool) -> None:
    del cursor, use_pg
    return None
