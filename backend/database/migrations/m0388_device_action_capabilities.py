"""m0388: Per-device runtime action capability observations with TTL for Quick-Ops."""
from __future__ import annotations

VERSION = 388
NAME = "device_action_capabilities"


def upgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("device_action_capabilities requires PostgreSQL")

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS device_action_capabilities (
            device_id      TEXT NOT NULL,
            action_code    TEXT NOT NULL,
            tenant_id      TEXT NOT NULL DEFAULT '',
            status         TEXT NOT NULL
                           CHECK (status IN ('supported', 'unsupported', 'feature_disabled')),
            reason         TEXT NOT NULL DEFAULT '',
            command        TEXT NOT NULL DEFAULT '',
            error_snippet  TEXT NOT NULL DEFAULT '',
            observed_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            expires_at     TIMESTAMPTZ NOT NULL,
            updated_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (device_id, action_code)
        )
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_device_action_capabilities_expires
        ON device_action_capabilities (expires_at)
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_device_action_capabilities_tenant_device
        ON device_action_capabilities (tenant_id, device_id)
        """
    )


def downgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("device_action_capabilities requires PostgreSQL")

    cursor.execute("DROP TABLE IF EXISTS device_action_capabilities")
