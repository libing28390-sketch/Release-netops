"""Keep at most one open alert lifecycle per dedupe key (code review #33)."""

from __future__ import annotations

from datetime import datetime, timezone

VERSION = 371
NAME = "alert_events_single_open_lifecycle"
_INDEX = "ux_alert_events_open_dedupe_key"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("alert_events_single_open_lifecycle requires PostgreSQL")
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    # Resolve duplicate open rows created by concurrent writers, keeping the
    # oldest open event of every dedupe key as the authoritative lifecycle.
    cursor.execute(
        """
        UPDATE alert_events
           SET resolved_at = ?, workflow_status = 'resolved', updated_at = ?
         WHERE id IN (
               SELECT id FROM (
                   SELECT id,
                          ROW_NUMBER() OVER (
                              PARTITION BY dedupe_key ORDER BY created_at ASC, id ASC
                          ) AS rn
                     FROM alert_events
                    WHERE resolved_at IS NULL AND dedupe_key IS NOT NULL
               ) ranked
                WHERE ranked.rn > 1
         )
        """,
        (now, now),
    )
    cursor.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {_INDEX} "
        "ON alert_events (dedupe_key) WHERE resolved_at IS NULL"
    )


def downgrade(cursor, use_pg: bool) -> None:  # noqa: ARG001
    cursor.execute(f"DROP INDEX IF EXISTS {_INDEX}")


__all__ = ["VERSION", "NAME", "upgrade", "downgrade"]
