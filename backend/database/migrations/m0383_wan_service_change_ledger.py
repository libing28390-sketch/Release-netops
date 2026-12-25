"""m0383: Add wan_service_change_ledger for circuit upgrade/downgrade and lifecycle history."""
from __future__ import annotations

VERSION = 383
NAME = "wan_service_change_ledger"


def upgrade(cursor, use_pg: bool = True) -> None:
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS wan_service_change_ledger (
            id              TEXT PRIMARY KEY,
            tenant_id       TEXT NOT NULL,
            service_id      TEXT NOT NULL,
            change_type     TEXT NOT NULL,
            before_down_bps BIGINT,
            before_up_bps   BIGINT,
            after_down_bps  BIGINT,
            after_up_bps    BIGINT,
            effective_date  TEXT NOT NULL DEFAULT '',
            reason          TEXT NOT NULL DEFAULT '',
            ticket_ref      TEXT NOT NULL DEFAULT '',
            actor_user_id   TEXT NOT NULL DEFAULT '',
            actor_username  TEXT NOT NULL DEFAULT '',
            created_at      TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_wan_service_change_ledger_svc
        ON wan_service_change_ledger (tenant_id, service_id, created_at DESC)
        """
    )
