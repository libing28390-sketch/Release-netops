"""Bind existing device probes to A endpoints and record observed runs."""

VERSION = 368
NAME = "wan_nqa_results"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("WAN NQA results require PostgreSQL")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS wan_nqa_bindings (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL,
            link_id TEXT NOT NULL REFERENCES wan_links(id) ON DELETE CASCADE,
            endpoint_id TEXT NOT NULL REFERENCES wan_link_endpoints(id) ON DELETE CASCADE,
            endpoint_version INTEGER NOT NULL,
            device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
            adapter TEXT NOT NULL CHECK (adapter IN ('huawei_icmp', 'cisco_echo')),
            instance_id TEXT NOT NULL,
            target_ip INET NOT NULL,
            poll_status TEXT NOT NULL DEFAULT 'unknown',
            polled_at TIMESTAMPTZ,
            device_uptime DOUBLE PRECISION,
            last_sequence TEXT,
            sample_generation INTEGER NOT NULL DEFAULT 1,
            UNIQUE (device_id, adapter, instance_id)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS wan_nqa_samples (
            binding_id TEXT NOT NULL REFERENCES wan_nqa_bindings(id) ON DELETE CASCADE,
            generation INTEGER NOT NULL,
            sequence TEXT NOT NULL,
            sampled_at TIMESTAMPTZ NOT NULL,
            observed_at TIMESTAMPTZ NOT NULL,
            sample_time_source TEXT NOT NULL,
            outcome TEXT NOT NULL,
            rtt_ms DOUBLE PRECISION,
            packet_loss_percent DOUBLE PRECISION,
            PRIMARY KEY (binding_id, generation, sequence)
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS ix_wan_nqa_samples_recent
            ON wan_nqa_samples (binding_id, generation, sampled_at DESC)
    """)
