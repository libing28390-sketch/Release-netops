"""Durable per-circuit WAN probe ownership, slot manifests, and task leases."""

VERSION = 367
NAME = "wan_probe_queue"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("WAN probe queue requires PostgreSQL")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS wan_probe_queue_budget (
            singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
            global_limit INTEGER NOT NULL CHECK (global_limit BETWEEN 1 AND 160),
            site_limit INTEGER NOT NULL CHECK (site_limit BETWEEN 1 AND global_limit),
            tenant_limit INTEGER NOT NULL CHECK (tenant_limit BETWEEN 1 AND global_limit),
            target_limit INTEGER NOT NULL CHECK (target_limit BETWEEN 1 AND global_limit)
        )
    """)
    cursor.execute("""
        INSERT INTO wan_probe_queue_budget VALUES (TRUE, 16, 8, 8, 1)
        ON CONFLICT DO NOTHING
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS wan_probe_schedule_owners (
            link_id TEXT NOT NULL REFERENCES wan_links(id) ON DELETE CASCADE,
            effective_at TIMESTAMPTZ NOT NULL,
            owner TEXT NOT NULL CHECK (owner IN ('legacy', 'queue')),
            PRIMARY KEY (link_id, effective_at)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS wan_probe_queue_slots (
            link_id TEXT NOT NULL REFERENCES wan_links(id) ON DELETE CASCADE,
            scheduled_at TIMESTAMPTZ NOT NULL,
            deadline_at TIMESTAMPTZ NOT NULL,
            sealed_at TIMESTAMPTZ,
            PRIMARY KEY (link_id, scheduled_at)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS wan_probe_queue_tasks (
            link_id TEXT NOT NULL,
            scheduled_at TIMESTAMPTZ NOT NULL,
            context_id TEXT NOT NULL,
            tenant_id TEXT NOT NULL,
            site_key TEXT NOT NULL,
            target_key TEXT NOT NULL,
            context JSONB NOT NULL,
            ready_at TIMESTAMPTZ NOT NULL,
            deadline_at TIMESTAMPTZ NOT NULL,
            state TEXT NOT NULL DEFAULT 'pending'
                CHECK (state IN ('pending', 'running', 'completed', 'expired')),
            claim_token TEXT,
            lease_until TIMESTAMPTZ,
            attempts INTEGER NOT NULL DEFAULT 0,
            started_at TIMESTAMPTZ,
            finished_at TIMESTAMPTZ,
            error_code TEXT,
            sample_id TEXT,
            PRIMARY KEY (link_id, scheduled_at, context_id),
            FOREIGN KEY (link_id, scheduled_at) REFERENCES wan_probe_queue_slots(link_id, scheduled_at)
                ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS ix_wan_probe_queue_ready
            ON wan_probe_queue_tasks (ready_at, deadline_at, tenant_id)
            WHERE state IN ('pending', 'running')
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS ix_wan_probe_queue_unsealed
            ON wan_probe_queue_slots (deadline_at)
            WHERE sealed_at IS NULL
    """)
