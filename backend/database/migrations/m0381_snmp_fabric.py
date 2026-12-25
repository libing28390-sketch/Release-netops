"""Bounded native schedules and shared SNMP execution permits."""
VERSION = 381
NAME = "snmp_fabric"

def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("SNMP fabric requires PostgreSQL")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS snmp_fabric_plans (
            tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, domain TEXT NOT NULL,
            device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
            collector_id TEXT NOT NULL, routing_domain TEXT NOT NULL DEFAULT '',
            mode TEXT NOT NULL CHECK (mode IN ('legacy','active','shadow')),
            owner TEXT NOT NULL CHECK (owner IN ('native','external','exporter','telemetry')),
            epoch BIGINT NOT NULL DEFAULT 1, plan_version TEXT NOT NULL,
            interval_seconds INTEGER NOT NULL CHECK (interval_seconds BETWEEN 5 AND 86400),
            priority INTEGER NOT NULL CHECK (priority BETWEEN 0 AND 3),
            next_due_at TIMESTAMPTZ NOT NULL,
            attempt_id TEXT, lease_until TIMESTAMPTZ,
            failures INTEGER NOT NULL DEFAULT 0, missed BIGINT NOT NULL DEFAULT 0,
            last_status TEXT, last_finished_at TIMESTAMPTZ,
            PRIMARY KEY (tenant_id, asset_id, domain),
            UNIQUE (device_id, domain)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS ix_snmp_fabric_due
        ON snmp_fabric_plans (priority, next_due_at)
        WHERE mode = 'active' AND owner = 'native'
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS snmp_fabric_aliases (
            routing_domain TEXT NOT NULL, host TEXT NOT NULL, port INTEGER NOT NULL,
            agent_id TEXT NOT NULL CHECK (agent_id <> ''),
            PRIMARY KEY (routing_domain, host, port)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS snmp_fabric_permits (
            endpoint_key TEXT PRIMARY KEY, site_key TEXT NOT NULL, token TEXT NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL, acquired_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
        )
    """)
