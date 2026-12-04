"""Add versioned probe context and durable packet-loss quality labels."""

from __future__ import annotations


VERSION = 362
NAME = "wan_probe_executor_context"


def _ensure_column(cursor, table: str, column: str, definition: str) -> None:
    cursor.execute(
        """SELECT 1 FROM information_schema.columns
             WHERE table_schema = current_schema() AND table_name = ? AND column_name = ?""",
        (table, column),
    )
    if cursor.fetchone() is None:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _ensure_check(cursor, table: str, constraint: str, expression: str) -> None:
    cursor.execute(
        """SELECT 1 FROM information_schema.table_constraints
             WHERE table_schema = current_schema() AND table_name = ? AND constraint_name = ?""",
        (table, constraint),
    )
    if cursor.fetchone() is None:
        cursor.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {constraint} CHECK ({expression}) NOT VALID"
        )
    cursor.execute(f"ALTER TABLE {table} VALIDATE CONSTRAINT {constraint}")


def _backfill_loss_quality(
    cursor,
    table: str,
    sent_column: str,
    received_column: str,
    protocol_column: str,
) -> None:
    # Column names are fixed by this migration's two supported schemas.
    is_icmp = f"UPPER(COALESCE({protocol_column}, '')) IN ('ICMP_PING', 'ICMP', 'PING')"
    counts_present = f"{sent_column} IS NOT NULL OR {received_column} IS NOT NULL"
    counts_valid = (
        f"{is_icmp} AND "
        f"{sent_column} IS NOT NULL AND {received_column} IS NOT NULL "
        f"AND {sent_column} > 0 AND {received_column} BETWEEN 0 AND {sent_column}"
    )
    cursor.execute(
        f"""UPDATE {table}
               SET packet_loss_source = CASE
                     WHEN {counts_valid} THEN 'packet_counts'
                     WHEN {counts_present} THEN 'invalid_counts'
                     WHEN {is_icmp} AND packet_loss_percent IS NOT NULL THEN 'summary_percentage'
                     ELSE 'unknown'
                   END,
                   packet_loss_quality = CASE
                     WHEN {counts_valid} THEN 'measured'
                     WHEN {counts_present} THEN 'invalid'
                     WHEN {is_icmp} AND packet_loss_percent IS NOT NULL THEN 'unweighted_legacy'
                     ELSE 'unknown'
                   END,
                   packet_loss_percent = CASE
                     WHEN {counts_valid} THEN ROUND(({sent_column} - {received_column}) * 100.0 / {sent_column}, 2)
                     WHEN {counts_present} OR NOT ({is_icmp}) THEN NULL
                     ELSE packet_loss_percent
                   END,
                   {sent_column} = CASE
                     WHEN {counts_present} AND NOT ({counts_valid}) THEN NULL
                     ELSE {sent_column}
                   END,
                   {received_column} = CASE
                     WHEN {counts_present} AND NOT ({counts_valid}) THEN NULL
                     ELSE {received_column}
                   END
             WHERE packet_loss_source = 'unknown' AND packet_loss_quality = 'unknown'"""
    )


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("WAN probe executor context requires PostgreSQL")

    for name, definition in (
        ("endpoint_id", "TEXT NOT NULL DEFAULT ''"),
        ("endpoint_version", "INTEGER NOT NULL DEFAULT 1"),
        ("measurement_binding_version", "INTEGER NOT NULL DEFAULT 1"),
        ("probe_scope", "TEXT NOT NULL DEFAULT 'access_segment'"),
        ("endpoint_side", "TEXT NOT NULL DEFAULT 'A'"),
        ("executor_type", "TEXT NOT NULL DEFAULT 'platform'"),
        ("executor_id", "TEXT NOT NULL DEFAULT ''"),
        ("source_interface_id", "TEXT NOT NULL DEFAULT ''"),
        ("vrf_name", "TEXT NOT NULL DEFAULT ''"),
        ("binding_configuration_version", "INTEGER NOT NULL DEFAULT 1"),
        ("evidence_updated_at", "TIMESTAMPTZ"),
    ):
        _ensure_column(cursor, "wan_probe_bindings", name, definition)

    # Bind legacy rows to the actual registered executor and current endpoint
    # identity once.  Later endpoint changes must leave these snapshots stale
    # until an operator saves/revalidates the binding.
    cursor.execute(
        """UPDATE wan_probe_bindings b
              SET executor_id = n.id
             FROM outbound_probe_nodes n
            WHERE b.executor_type = 'platform'
              AND COALESCE(b.executor_id, '') = ''
              AND n.node_name = 'platform-server'"""
    )
    cursor.execute(
        """UPDATE wan_probe_bindings b
              SET endpoint_id = e.id,
                  endpoint_version = COALESCE(e.binding_version, 1),
                  measurement_binding_version = COALESCE(e.measurement_binding_version, 1)
             FROM wan_link_endpoints e
             JOIN wan_links l ON l.id = e.link_id
            WHERE b.link_id = e.link_id
              AND b.endpoint_side = e.side
              AND COALESCE(NULLIF(e.tenant_id, ''), 'tenant-default') = COALESCE(NULLIF(l.tenant_id, ''), 'tenant-default')
              AND COALESCE(b.endpoint_id, '') = ''"""
    )

    _ensure_column(cursor, "outbound_probe_nodes", "capabilities_json", "JSONB NOT NULL DEFAULT '{}'::jsonb")
    _ensure_column(cursor, "outbound_probe_nodes", "registry_version", "TEXT NOT NULL DEFAULT '1'")
    cursor.execute(
        """UPDATE outbound_probe_nodes
              SET capabilities_json = CASE
                    WHEN COALESCE(node_type, '') = 'platform-server' THEN
                      '{"probe_types":["ICMP_PING","TCP_CONNECT","HTTP_GET","HTTPS_GET","DNS_RESOLVE"],"route_modes":["default","source_ip"],"path_verification":false}'::jsonb
                    ELSE '{}'::jsonb
                  END
            WHERE capabilities_json = '{}'::jsonb"""
    )

    for name, definition in (
        ("endpoint_id", "TEXT NOT NULL DEFAULT ''"),
        ("endpoint_version", "INTEGER NOT NULL DEFAULT 1"),
        ("measurement_binding_version", "INTEGER NOT NULL DEFAULT 1"),
        ("probe_scope", "TEXT NOT NULL DEFAULT 'access_segment'"),
        ("endpoint_side", "TEXT NOT NULL DEFAULT 'A'"),
        ("executor_type", "TEXT NOT NULL DEFAULT 'platform'"),
        ("source_interface_id", "TEXT NOT NULL DEFAULT ''"),
        ("vrf_name", "TEXT NOT NULL DEFAULT ''"),
        ("binding_configuration_version", "INTEGER NOT NULL DEFAULT 1"),
        ("executor_registry_version", "TEXT NOT NULL DEFAULT '1'"),
        ("target_address_family", "TEXT NOT NULL DEFAULT 'unknown'"),
        ("packet_loss_source", "TEXT NOT NULL DEFAULT 'unknown'"),
        ("packet_loss_quality", "TEXT NOT NULL DEFAULT 'unknown'"),
    ):
        _ensure_column(cursor, "wan_line_probe_samples", name, definition)

    _ensure_column(cursor, "outbound_probe_results", "packet_loss_source", "TEXT NOT NULL DEFAULT 'unknown'")
    _ensure_column(cursor, "outbound_probe_results", "packet_loss_quality", "TEXT NOT NULL DEFAULT 'unknown'")
    _backfill_loss_quality(cursor, "wan_line_probe_samples", "sent_count", "received_count", "protocol")
    _backfill_loss_quality(cursor, "outbound_probe_results", "packets_sent", "packets_received", "probe_type")

    constraints = (
        ("wan_probe_bindings", "ck_wan_probe_bindings_scope_m0362", "probe_scope IN ('access_segment', 'end_to_end_service', 'application')"),
        ("wan_probe_bindings", "ck_wan_probe_bindings_endpoint_side_m0362", "endpoint_side IN ('A', 'Z')"),
        ("wan_probe_bindings", "ck_wan_probe_bindings_executor_type_m0362", "executor_type IN ('platform', 'device_native', 'agent')"),
        ("wan_probe_bindings", "ck_wan_probe_bindings_route_mode_m0362", "route_mode IN ('default', 'source_ip', 'source_interface', 'vrf')"),
        ("wan_probe_bindings", "ck_wan_probe_bindings_configuration_version_m0362", "binding_configuration_version >= 1"),
        ("wan_line_probe_samples", "ck_wan_line_probe_sample_scope_m0362", "probe_scope IN ('access_segment', 'end_to_end_service', 'application')"),
        ("wan_line_probe_samples", "ck_wan_line_probe_sample_endpoint_side_m0362", "endpoint_side IN ('A', 'Z')"),
        ("wan_line_probe_samples", "ck_wan_line_probe_sample_executor_type_m0362", "executor_type IN ('platform', 'device_native', 'agent')"),
        ("wan_line_probe_samples", "ck_wan_line_probe_sample_loss_quality_m0362", "packet_loss_quality IN ('measured', 'unweighted_legacy', 'invalid', 'unknown')"),
        ("wan_line_probe_samples", "ck_wan_line_probe_sample_packet_counts_m0362", "(sent_count IS NULL AND received_count IS NULL) OR (sent_count IS NOT NULL AND received_count IS NOT NULL AND sent_count > 0 AND received_count >= 0 AND received_count <= sent_count)"),
        ("outbound_probe_results", "ck_outbound_probe_results_packet_loss_quality_m0362", "packet_loss_quality IN ('measured', 'unweighted_legacy', 'invalid', 'unknown')"),
    )
    for table, constraint, expression in constraints:
        _ensure_check(cursor, table, constraint, expression)

    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_wan_probe_bindings_executor_m0362 "
        "ON wan_probe_bindings(executor_type, executor_id, enabled)"
    )


def downgrade(cursor, use_pg: bool) -> None:  # noqa: ARG001
    # Preserve probe evidence and packet-quality provenance during rollback.
    return None


__all__ = ["VERSION", "NAME", "upgrade", "downgrade"]
