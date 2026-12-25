"""Serialize legacy work with per-asset ownership changes."""
VERSION = 382
NAME = "snmp_fabric_handoff"

def upgrade(cursor, use_pg: bool) -> None:
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS snmp_fabric_handoff (
            tenant_id TEXT NOT NULL, asset_id TEXT NOT NULL, domain TEXT NOT NULL,
            token TEXT, started_at TIMESTAMPTZ, finished_at TIMESTAMPTZ,
            PRIMARY KEY (tenant_id, asset_id, domain)
        )
    """)
