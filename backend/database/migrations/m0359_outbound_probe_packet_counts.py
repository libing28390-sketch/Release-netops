"""Persist measured ICMP packets sent and received for probe results."""

from __future__ import annotations


VERSION = 359
NAME = "outbound_probe_packet_counts"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("Outbound probe packet-count migration requires PostgreSQL")

    cursor.execute(
        "ALTER TABLE outbound_probe_results "
        "ADD COLUMN IF NOT EXISTS packets_sent BIGINT"
    )
    cursor.execute(
        "ALTER TABLE outbound_probe_results "
        "ADD COLUMN IF NOT EXISTS packets_received BIGINT"
    )

    constraint_name = "ck_outbound_probe_results_packet_counts"
    existing = cursor.execute(
        "SELECT 1 FROM information_schema.table_constraints "
        "WHERE table_schema = current_schema() AND table_name = ? AND constraint_name = ?",
        ("outbound_probe_results", constraint_name),
    ).fetchone()
    if not existing:
        cursor.execute(
            f"""ALTER TABLE outbound_probe_results
                ADD CONSTRAINT {constraint_name} CHECK (
                    (packets_sent IS NULL AND packets_received IS NULL)
                    OR (
                        packets_sent IS NOT NULL
                        AND packets_received IS NOT NULL
                        AND packets_sent > 0
                        AND packets_received >= 0
                        AND packets_received <= packets_sent
                    )
                )"""
        )


def downgrade(cursor, use_pg: bool) -> None:  # noqa: ARG001
    # Keep durable packet measurements when application code is rolled back.
    return None


__all__ = ["VERSION", "NAME", "upgrade", "downgrade"]
