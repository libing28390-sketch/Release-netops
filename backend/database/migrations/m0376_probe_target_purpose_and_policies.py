"""Probe target purpose, controlled private destinations, one-time default seed (PR04).

* ``outbound_probe_targets.purpose``: ``platform_egress`` (counts toward the
  platform's egress health), ``customer_reachability`` or ``wan_path`` (shown
  per target only).  Existing rows stay ``platform_egress`` so current health
  behaviour does not change; optional customer/service/link bindings added.
* ``probe_destination_policies``: private networks an administrator approved
  for probing, with purpose, approver and expiry.  The environment variables
  remain the outer limit.
* Default public DNS targets used to be re-created on every list call.  They
  are now seeded exactly once, only on an install that has no targets yet;
  ``system_settings['outbound_default_targets_seeded']`` records that.
"""
from __future__ import annotations

from datetime import datetime, timezone

VERSION = 376
NAME = "probe_target_purpose_and_policies"

_DEFAULTS = (
    ("default-aliyun-ping", "Aliyun Ping", "223.5.5.5", "domestic"),
    ("default-tencent-ping", "Tencent Ping", "119.29.29.29", "domestic"),
    ("default-google-ping", "Google DNS Ping", "8.8.8.8", "international"),
)


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("probe target policies require PostgreSQL")

    cursor.execute(
        "ALTER TABLE outbound_probe_targets ADD COLUMN IF NOT EXISTS purpose TEXT NOT NULL DEFAULT 'platform_egress'"
    )
    for column in ("customer_id", "service_id", "link_id"):
        cursor.execute(f"ALTER TABLE outbound_probe_targets ADD COLUMN IF NOT EXISTS {column} TEXT")
    cursor.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_outbound_target_purpose_m0376') THEN
                ALTER TABLE outbound_probe_targets ADD CONSTRAINT ck_outbound_target_purpose_m0376
                    CHECK (purpose IN ('platform_egress', 'customer_reachability', 'wan_path'));
            END IF;
        END $$;
        """
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS probe_destination_policies (
            id TEXT PRIMARY KEY,
            tenant_id TEXT NOT NULL DEFAULT 'tenant-default',
            network CIDR NOT NULL,
            purpose TEXT NOT NULL CHECK (purpose IN ('platform_egress', 'customer_reachability', 'wan_path')),
            description TEXT NOT NULL DEFAULT '',
            approved_by TEXT NOT NULL,
            approved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            expires_at TIMESTAMPTZ,
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            CONSTRAINT ck_probe_policy_prefix CHECK (
                (family(network) = 4 AND masklen(network) >= 16) OR (family(network) = 6 AND masklen(network) >= 48)
            )
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS ix_probe_destination_policies_active "
        "ON probe_destination_policies (tenant_id, purpose) WHERE enabled"
    )

    cursor.execute("SELECT value FROM system_settings WHERE key = 'outbound_default_targets_seeded'")
    if cursor.fetchone():
        return
    now = datetime.now(timezone.utc).isoformat()
    # Before this migration the list call re-created these on every read, so
    # seeding the missing ones exactly once preserves prior behaviour; the
    # marker guarantees a later deletion is never undone.
    for target_id, name, host, group_name in _DEFAULTS:
        cursor.execute(
            """
            INSERT INTO outbound_probe_targets (
                id, target_name, host, port, probe_type, enabled, created_at, group_name,
                url, expected_status_code, expected_keyword, timeout_ms, is_active, updated_at, purpose
            ) VALUES (?, ?, ?, 0, 'ICMP_PING', TRUE, ?, ?, '', 200, '', 2500, TRUE, ?, 'platform_egress')
            ON CONFLICT DO NOTHING
            """,
            (target_id, name, host, now, group_name, now),
        )
    cursor.execute(
        "INSERT INTO system_settings (key, value, updated_at) VALUES ('outbound_default_targets_seeded', ?, ?) "
        "ON CONFLICT (key) DO NOTHING",
        ('{"seeded": true}', now),
    )
