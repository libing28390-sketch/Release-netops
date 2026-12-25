"""m0390: Versioned monitoring assignment snapshots and per-protocol Fabric backoff."""
from __future__ import annotations

VERSION = 390
NAME = "monitoring_assignment_versions_and_protocol_backoff"


def upgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("monitoring_assignment_versions_and_protocol_backoff requires PostgreSQL")

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS monitoring_collection_assignment_versions (
            collector_id TEXT NOT NULL,
            config_version INTEGER NOT NULL,
            assignment_id TEXT NOT NULL,
            asset_id TEXT NOT NULL,
            module_variant_id TEXT NOT NULL,
            credential_id TEXT NOT NULL DEFAULT '',
            auth_alias TEXT NOT NULL DEFAULT '',
            interval_seconds INTEGER NOT NULL,
            scrape_timeout_seconds INTEGER NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            source_type TEXT NOT NULL DEFAULT 'PLAN',
            source_plan_id TEXT NOT NULL DEFAULT '',
            assignment_hash TEXT NOT NULL,
            compiled_at TEXT NOT NULL,
            PRIMARY KEY (collector_id, config_version, assignment_id)
        )
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS snmp_fabric_protocol_state (
            device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
            protocol TEXT NOT NULL CHECK (protocol IN ('bgp', 'ospf', 'bfd')),
            failures INTEGER NOT NULL DEFAULT 0,
            next_due_at TIMESTAMPTZ NOT NULL,
            last_status TEXT,
            last_finished_at TIMESTAMPTZ,
            PRIMARY KEY (device_id, protocol)
        )
        """
    )


def downgrade(cursor, use_pg: bool = True) -> None:
    if not use_pg:
        raise RuntimeError("monitoring_assignment_versions_and_protocol_backoff requires PostgreSQL")

    cursor.execute("DROP TABLE IF EXISTS snmp_fabric_protocol_state")
    cursor.execute("DROP TABLE IF EXISTS monitoring_collection_assignment_versions")
