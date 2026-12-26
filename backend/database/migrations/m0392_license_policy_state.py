"""m0392: Persistent license policy state singleton and sanitized lifecycle audit events."""
from __future__ import annotations

VERSION = 392
NAME = "license_policy_state"


def upgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("license_policy_state requires PostgreSQL")

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS license_policy_state (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            policy_version INTEGER NOT NULL DEFAULT 1,
            policy_revision BIGINT NOT NULL DEFAULT 0,
            deployment_id TEXT NOT NULL DEFAULT '',
            active_license_id TEXT NOT NULL DEFAULT '',
            active_license_sha256 TEXT NOT NULL DEFAULT '',
            last_issue_seq BIGINT NOT NULL DEFAULT 0,
            purchased_modules_json TEXT NOT NULL DEFAULT '[]',
            admin_enabled_modules_json TEXT NOT NULL DEFAULT '[]',
            admin_paused_modules_json TEXT NOT NULL DEFAULT '[]',
            revoked_license_ids_json TEXT NOT NULL DEFAULT '[]',
            effective_state TEXT NOT NULL DEFAULT 'minimal_recovery',
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    cursor.execute(
        "INSERT INTO license_policy_state (id) VALUES (1) ON CONFLICT (id) DO NOTHING"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS license_policy_events (
            id BIGSERIAL PRIMARY KEY,
            policy_revision BIGINT NOT NULL,
            event_type TEXT NOT NULL,
            actor TEXT NOT NULL,
            deployment_id TEXT NOT NULL DEFAULT '',
            license_id TEXT NOT NULL DEFAULT '',
            decision TEXT NOT NULL,
            scope_summary TEXT NOT NULL DEFAULT '',
            correlation_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_license_policy_events_revision
        ON license_policy_events (policy_revision)
        """
    )


def downgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("license_policy_state requires PostgreSQL")

    cursor.execute("DROP TABLE IF EXISTS license_policy_events")
    cursor.execute("DROP TABLE IF EXISTS license_policy_state")
